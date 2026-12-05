"""The STL reader: ASCII and binary STL files as ``MESH`` bodies (pure Python).

An STL file is a list of triangles, each three corners and a stored normal; it states no length unit (millimetres are
assumed unless the caller states the unit) and no shared vertices. The reader merges exactly equal corners into shared
vertices (a binary file stores each corner as the same float32 numbers wherever it recurs), drops the triangles that
collapse to a line or point, and keeps every triangle's winding as written: the stored normals are advisory, and how many
point against their triangle's winding is noted. Orientation repair (``meshes.orient``) is the importer's step.

An ASCII file is one or more ``solid NAME ... endsolid`` blocks: each is a body. A binary file (an 80-byte header, a
32-bit triangle count, 50 bytes per triangle, little-endian float32) is one body; its header may begin with ``solid``
too, so a file is read as ASCII only when it begins with ``solid`` and holds no NUL byte, and as binary when its size
matches its triangle count.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import struct
from typing import Any

from .. import workflow_common as wc
from . import meshes
from .model import Body, CadDocument, Mesh, Vec3

_HEADER = 80
_RECORD = struct.Struct("<12fH")

#: A raw triangle: its stored normal and three corners (mm).
_Facet = tuple[Vec3, Vec3, Vec3, Vec3]


def read_stl(path: str | os.PathLike[str], *, scale_to_mm: float = 1.0, unit: str | None = None) -> CadDocument:
    """The STL file at ``path`` as a document of ``MESH`` bodies (``handle``: the welded ``Mesh``, triangles as written).

    ``scale_to_mm`` takes the file's numbers to mm; ``unit`` names the unit the caller stated for them (``None``: mm
    assumed, ``unit_assumed`` true). Refusals (``WorkflowError``): ``STL_UNREADABLE`` (unreadable, truncated or malformed,
    with the line of an ASCII error), ``STL_EMPTY`` (no triangle with an area)."""
    if not (math.isfinite(scale_to_mm) and scale_to_mm > 0.0):
        raise ValueError(f"scale_to_mm must be a positive number, not {scale_to_mm}")
    source = Path(path)
    try:
        data = source.read_bytes()
    except OSError as exc:
        raise wc.WorkflowError("STL_UNREADABLE", f"{source.name}: {exc.strerror or exc}", source=str(source)) from None
    if not data.strip():
        raise wc.WorkflowError("STL_EMPTY", f"{source.name} is empty", source=str(source))
    warnings: list[dict[str, Any]] = []
    if data[:1024].lstrip()[:5].lower() == b"solid" and b"\0" not in data:
        try:
            solids = _ascii(data, source)
            header = {"encoding": "ASCII"}
        except wc.WorkflowError:
            if not _binary_size_matches(data):
                raise
            solids, header = _binary(data, source, warnings)
    else:
        solids, header = _binary(data, source, warnings)
    bodies: list[Body] = []
    for name, facets in solids:
        body = _body(f"B{len(bodies) + 1}", name, facets, scale_to_mm)
        if body is None:
            warnings.append({"code": "STL_SOLID_EMPTY", "message": f"solid {name or '(unnamed)'} has no triangle with an area: "
                             "not read", "name": name})
        else:
            bodies.append(body)
    if not bodies:
        raise wc.WorkflowError("STL_EMPTY", f"{source.name} holds no triangle with an area", source=str(source))
    return CadDocument(source=str(source), format="STL", file_unit=None, scale_to_mm=scale_to_mm, unit_assumed=unit is None,
                       header=header, bodies=bodies, warnings=warnings)


def _binary_size_matches(data: bytes) -> bool:
    return len(data) >= _HEADER + 4 and len(data) == _HEADER + 4 + _RECORD.size * struct.unpack_from("<I", data, _HEADER)[0]


def _binary(data: bytes, source: Path, warnings: list[dict[str, Any]]) -> tuple[list[tuple[str | None, list[_Facet]]],
                                                                               dict[str, str]]:
    if len(data) < _HEADER + 4:
        raise wc.WorkflowError("STL_UNREADABLE", f"{source.name} is {len(data)} bytes: neither ASCII STL nor a binary STL "
                               f"(which has an {_HEADER}-byte header and a triangle count)", source=str(source))
    count = struct.unpack_from("<I", data, _HEADER)[0]
    expected = _HEADER + 4 + _RECORD.size * count
    if len(data) < expected:
        raise wc.WorkflowError("STL_UNREADABLE", f"{source.name} is truncated: its header counts {count} triangles "
                               f"({expected} bytes) but the file has {len(data)} bytes", source=str(source),
                               triangles=count, expected_bytes=expected, size_bytes=len(data))
    if len(data) > expected:
        warnings.append({"code": "STL_TRAILING_BYTES", "message": f"{len(data) - expected} bytes after the {count} triangles "
                         "the header counts were ignored", "bytes": len(data) - expected})
    facets: list[_Facet] = []
    for k, record in enumerate(_RECORD.iter_unpack(data[_HEADER + 4:expected])):
        if not all(math.isfinite(x) for x in record[3:12]):
            raise wc.WorkflowError("STL_UNREADABLE", f"{source.name}: triangle {k} has a corner that is not a finite number",
                                   source=str(source), triangle=k)
        facets.append((record[0:3], record[3:6], record[6:9], record[9:12]))
    text = "".join(ch for ch in data[:_HEADER].decode("latin-1") if ch.isprintable()).strip()
    return [(None, facets)], {"encoding": "BINARY", "header": text}


def _ascii(data: bytes, source: Path) -> list[tuple[str | None, list[_Facet]]]:
    """The ``(name, facets)`` of each ``solid`` block of an ASCII STL file."""

    def malformed(line: int, message: str) -> wc.WorkflowError:
        return wc.WorkflowError("STL_UNREADABLE", f"{source.name} line {line}: {message}", source=str(source), line=line)

    def point(words: list[str], line: int) -> Vec3:
        try:
            x, y, z = (float(w) for w in words)
        except ValueError:
            raise malformed(line, f"{' '.join(words)!r} is not three numbers") from None
        return (x, y, z)

    solids: list[tuple[str | None, list[_Facet]]] = []
    facets: list[_Facet] | None = None
    normal: Vec3 | None = None
    corners: list[Vec3] = []
    state = "outside"
    number = 0
    for number, raw in enumerate(data.decode("utf-8", errors="replace").splitlines(), start=1):
        words = raw.split()
        if not words:
            continue
        keyword = words[0].lower()
        if state == "outside" and keyword == "solid":
            name = raw.strip()[5:].strip() or None
            facets = []
            solids.append((name, facets))
            state = "solid"
        elif state == "solid" and keyword == "facet":
            if len(words) != 5 or words[1].lower() != "normal":
                raise malformed(number, "expected 'facet normal NX NY NZ'")
            normal = point(words[2:], number)
            state = "facet"
        elif state == "solid" and keyword == "endsolid":
            state = "outside"
        elif state == "facet" and keyword == "outer" and len(words) == 2 and words[1].lower() == "loop":
            corners = []
            state = "loop"
        elif state == "loop" and keyword == "vertex":
            if len(words) != 4:
                raise malformed(number, "expected 'vertex X Y Z'")
            corner = point(words[1:], number)
            if not all(math.isfinite(v) for v in corner):
                raise malformed(number, "a vertex coordinate is not a finite number")
            corners.append(corner)
        elif state == "loop" and keyword == "endloop":
            if len(corners) != 3:
                raise malformed(number, f"a facet has {len(corners)} vertices, not 3")
            state = "endloop"
        elif state == "endloop" and keyword == "endfacet":
            assert facets is not None and normal is not None
            facets.append((normal, corners[0], corners[1], corners[2]))
            state = "solid"
        else:
            expected = {"outside": "'solid'", "solid": "'facet' or 'endsolid'", "facet": "'outer loop'",
                        "loop": "'vertex' or 'endloop'", "endloop": "'endfacet'"}[state]
            raise malformed(number, f"expected {expected}, found {raw.strip()[:40]!r}")
    if state != "outside":
        raise malformed(number, "the file ends inside a solid (no 'endsolid')")
    return solids


def _body(body_id: str, name: str | None, facets: list[_Facet], scale: float) -> Body | None:
    """The body of one solid's facets: welded mesh, measures and notes (``None``: no triangle with an area)."""
    points: list[Vec3] = []
    disagree = 0
    for normal, a, b, c in facets:
        u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        winding = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        if normal[0] * winding[0] + normal[1] * winding[1] + normal[2] * winding[2] < 0.0:  # (False for a NaN normal)
            disagree += 1
        points.extend(((a[0] * scale, a[1] * scale, a[2] * scale), (b[0] * scale, b[1] * scale, b[2] * scale),
                       (c[0] * scale, c[1] * scale, c[2] * scale)))
    mesh: Mesh = meshes.weld(points, [(3 * k, 3 * k + 1, 3 * k + 2) for k in range(len(facets))])
    if not mesh.triangles:
        return None
    notes = [f"{len(facets)} triangles: {len(points)} corners welded into {len(mesh.vertices)} vertices"]
    dropped = len(facets) - len(mesh.triangles)
    if dropped:
        notes.append(f"{dropped} triangles dropped: collapsed to a line or point, or repeating another triangle")
    if disagree:
        notes.append(f"the stored normals of {disagree} triangles point against their winding (the winding is used)")
    groups = meshes.shells(mesh)
    if len(groups) > 1:
        notes.append(f"{len(groups)} separate shells")
    problem = meshes.problems(mesh, closed=True)
    if problem is not None:
        notes.append(f"not a valid closed facet surface as written: {problem}")
    return Body(body_id=body_id, name=name, path=(), kind="MESH", faces=(), volume_mm3=meshes.volume(mesh),
                area_mm2=meshes.area(mesh), box=meshes.box(mesh), centroid=meshes.centroid(mesh), notes=notes, handle=mesh)
