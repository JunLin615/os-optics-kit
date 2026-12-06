"""Opaque mechanical parts: CAD bodies (B-Rep solids or STL meshes) as ``FACET_SOLID`` models whose facets all absorb.

``build`` turns the bodies given the ``mechanical`` role into parts, each a closed facet solid the Engine accepts
(``meshes.problems`` and ``meshes.solid_problem`` hold for it), and lists the bodies it could not make into one with a
code. B-Rep bodies are fused into their union first (touching and overlapping bodies become one solid; when the fusion
fails, or its result is not the bodies' union (``occ.union`` checks it against them), each body is meshed on its own, and
the bodies that then overlap are fused again by themselves) and each solid of it is meshed, again at a finer deflection
when its facets do not
bound a solid and at a coarser one when they exceed the Engine's limits. A mesh is cut into its solids where they meet
along an edge or at a corner (``meshes.unpinch``). Solids whose facets touch go to different parts (the facets of one
part do not touch each other; two parts may), in as few parts as the Engine's limits allow. Solids that may overlap (bodies
not fused, the shells of an STL file, and any whose facets cross: a fusion may leave interfering solids apart) are
measured: two that share more than their facets' chord deviations are not written as two parts (the Engine refuses
overlapping bodies), the smaller body is refused. The facets of a B-Rep solid hold the volume of the bodies it stands
for, within their chord deviation over their area (``_volume_problem``): a part never names a body it does not hold.
Every part states how far its facets may lie from the CAD faces (``max_chord_deviation_mm``)."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from .. import workflow_common as wc
from . import model as m

#: The facets' default largest distance from the CAD faces (mm), how far it may grow to fit the Engine's limits, and
#: how far it may shrink when the facets of a solid cross themselves.
DEFAULT_DEFLECTION_MM = 0.05
MAX_DEFLECTION_GROWTH = 64.0
MAX_DEFLECTION_REFINEMENT = 2.0
#: Angular deflection (rad): small round features keep at least ~18 facets around.
ANGULAR_DEFLECTION_RAD = 0.35
OPAQUE_MATERIAL_ID = "CAD_OPAQUE"
OPEN_BAND_NM = (200.0, 20000.0)
#: The Engine's overlap tolerance between two bodies (mm), beyond their facets' chord deviations.
OVERLAP_TOLERANCE_MM = 1e-6
#: The facets of a B-Rep solid enclose its bodies' volume within this many times their chord deviation times the
#: bodies' area (``_volume_problem``).
VOLUME_CHORD_FACTOR = 2.0


@dataclass
class Part:
    """One opaque part: its ids, the ``ProjectOpticalModelV1`` document, the bodies it holds, its planar patch count and
    report row."""

    instance_id: str
    model: dict[str, Any]
    bodies: list[str]
    patches: int
    report: dict[str, Any]


@dataclass
class Result:
    parts: list[Part] = field(default_factory=list)
    #: body id -> (code, message) for the bodies not imported.
    refused: dict[str, tuple[str, str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Options:
    """``deflection_mm`` (B-Rep tessellation; ``None``: the default), ``chord_deviation_mm`` / ``facets_exact`` (what an
    STL file's facets are), the instance-id ``prefix`` and the file's name and format for the model's ``source``."""

    prefix: str
    source_name: str
    source_format: str
    deflection_mm: float | None = None
    chord_deviation_mm: float | None = None
    facets_exact: bool = False


@dataclass
class _Piece:
    """One solid, alone a valid facet solid: its rounded mesh and planar patch count, the bodies it comes from, its unit
    (a solid of the union, a body or an STL file: what is refused together), whether it may overlap other pieces
    (``loose``: not cut from one union), how far its facets may lie from the part (``chord``; ``None``: they are its faces),
    the mesher's deflection and the measured deviation (B-Rep), and notes."""

    mesh: m.Mesh
    patches: int
    bodies: tuple[str, ...]
    unit: int
    loose: bool
    chord: float | None
    deflection: float | None
    measured: float | None
    fused: bool
    notes: list[str]


@dataclass
class _Failure:
    """Why a unit gives no pieces: a code and message; ``large``: its facets exceed the Engine's limits."""

    code: str
    message: str
    large: bool = False


def build(bodies: Sequence[m.Body], options: Options) -> Result:
    meshed = [b for b in bodies if b.kind == "MESH"]
    solids = [b for b in bodies if b.kind != "MESH"]
    result = Result()
    notes: list[str] = []
    if meshed:
        if not options.facets_exact and options.chord_deviation_mm is None:
            raise wc.WorkflowError(
                "STL_ACCURACY_REQUIRED", "an STL file states no accuracy: give --chord-deviation MM (the largest distance of "
                "its facets from the part, e.g. the export tolerance) or --facets exact (a polyhedral part whose facets are its "
                "faces)")
        pieces = _stl(meshed, options, result)
    else:
        if options.facets_exact or options.chord_deviation_mm is not None:
            raise wc.WorkflowError("BAD_ARGUMENT", "--facets and --chord-deviation describe STL facets; a STEP or IGES part is "
                                   "tessellated at --deflection")
        pieces = _brep(solids, options, result, notes)
    touching, overlapping = _contacts(pieces)
    if overlapping and solids:
        pieces, again = _fuse_overlapping(pieces, overlapping, solids, options, result, notes)
        if again:
            touching, overlapping = _contacts(pieces)
    _refuse_overlaps(pieces, overlapping, result)
    names = {b.body_id: b.name for b in bodies}
    kept = [k for k, p in enumerate(pieces) if not set(p.bodies) & set(result.refused)]
    for number, group in enumerate(_parts(pieces, kept, touching)):
        result.parts.append(_part(group, number, names, options, notes))
    return result


# ------------------------------------------------------------------------------------------------ meshes into pieces


def _stl(meshed: list[m.Body], options: Options, result: Result) -> list[_Piece]:
    """The pieces of the STL bodies (one file: refused together)."""
    ids = tuple(b.body_id for b in meshed)
    outcome = _checked(merged([b.handle for b in meshed]))
    if isinstance(outcome, _Failure):
        fix = {"MESH_TOO_LARGE": "export the STL coarser (a larger chord tolerance, fewer triangles), or import the STEP "
                                 "file, which is tessellated to fit",
               "MECHANICS_NOT_TRACEABLE": "export the STL at another tolerance, or import the STEP file"}.get(
                   outcome.code, "repair the mesh (closed, not crossing itself), or import the STEP file")
        for body_id in ids:
            result.refused[body_id] = (outcome.code, f"{outcome.message}: {fix}")
        return []
    groups, notes = outcome
    pieces = []
    for mesh, moved, patches, own in groups:
        given = None if options.facets_exact else options.chord_deviation_mm
        chord = given if not moved else round_up((given or 0.0) + moved)
        pieces.append(_Piece(mesh, patches, ids, 0, True, chord, None, None, False, notes + own))
    return pieces


def _brep(solids: list[m.Body], options: Options, result: Result, notes: list[str]) -> list[_Piece]:
    """The pieces of the union of B-Rep bodies; a solid of the union that cannot be meshed is tried body by body."""
    from . import occ

    by_id = {b.body_id: b for b in solids}
    units: list[tuple[Any, tuple[str, ...], bool]]
    union, why = occ.union(solids) if len(solids) > 1 else ([(solids[0].handle, (solids[0].body_id,))], "")
    if union is None:
        notes.append(f"the bodies could not be fused ({why}): each is meshed on its own")
        units = [(b.handle, (b.body_id,), True) for b in solids]
    else:
        units = [(handle, ids, False) for handle, ids in union]
        if len(solids) > 1:
            notes.append(f"fused {', '.join(b.body_id for b in solids)} (touching or overlapping bodies merged): "
                         f"{len(union)} {'solid' if len(union) == 1 else 'separate solids'}")
    pieces: list[_Piece] = []
    unit = itertools.count()
    for handle, ids, loose in units:
        outcome = _solid(handle, [by_id[i] for i in ids], next(unit), loose, options)
        if isinstance(outcome, _Failure) and len(ids) > 1:
            notes.append(f"the union of {', '.join(ids)} could not be meshed as one solid ({outcome.message}): each body is "
                         "meshed on its own")
            for body_id in ids:
                alone = _solid(by_id[body_id].handle, [by_id[body_id]], next(unit), True, options)
                if isinstance(alone, _Failure):
                    result.refused[body_id] = (alone.code, alone.message)
                else:
                    pieces += alone
        elif isinstance(outcome, _Failure):
            result.refused[ids[0]] = (outcome.code, outcome.message)
        else:
            pieces += outcome
    return pieces


def _solid(handle: Any, bodies: Sequence[m.Body], unit: int, loose: bool, options: Options) -> list[_Piece] | _Failure:
    """The pieces of one B-Rep solid standing for ``bodies``, meshed at the deflection asked for; again at half of it when
    its facets do not bound a solid, or at twice it (to ``MAX_DEFLECTION_GROWTH`` times) when they exceed the Engine's
    limits. Facets that do not hold the bodies' volume (``_volume_problem``) are a failure."""
    from . import occ

    ids = tuple(b.body_id for b in bodies)
    base = options.deflection_mm or DEFAULT_DEFLECTION_MM
    deflection = base
    notes: list[str] = []
    first: _Failure | None = None
    while True:
        try:
            mesh, measured, mesh_notes = occ.mesh_solid(handle, deflection_mm=deflection, angular_rad=ANGULAR_DEFLECTION_RAD)
        except wc.WorkflowError as exc:
            outcome: Any = _Failure(exc.code, str(exc))
        else:
            outcome = _checked(mesh)
        if not isinstance(outcome, _Failure):
            groups, more = outcome
            notes += mesh_notes + more
            pieces = [_Piece(mesh, patches, ids, unit, loose, round_up(max(deflection, measured) + moved), deflection,
                             measured, len(ids) > 1, notes + own) for mesh, moved, patches, own in groups]
            problem = _volume_problem(pieces, bodies)
            return _Failure("MECHANICS_NOT_SOLID", problem) if problem else pieces
        first = first or outcome
        if outcome.large and base <= deflection < base * MAX_DEFLECTION_GROWTH:
            notes.append(f"the facets at deflection {deflection:g} mm exceed the Engine's facet limits ({outcome.message}); "
                         f"tessellated again at {deflection * 2:g} mm")
            deflection *= 2.0
        elif not outcome.large and base / MAX_DEFLECTION_REFINEMENT < deflection <= base:
            notes.append(f"the facets at deflection {deflection:g} mm do not bound a solid ({outcome.message}); tessellated "
                         f"again at {deflection / 2:g} mm")
            deflection /= 2.0
        else:
            tried = "" if deflection == base else f" (also at deflection {deflection:g} mm: {outcome.message})"
            return _Failure(first.code, f"{first.message}{tried}", first.large)


def _volume_problem(pieces: Sequence[_Piece], bodies: Sequence[m.Body]) -> str:
    """Why the facets of a solid do not stand for ``bodies`` (``""``: they do): the volume they enclose is less than the
    largest body's, or more than the bodies' sum, by more than ``VOLUME_CHORD_FACTOR`` x their chord deviation x the
    bodies' area (the most facets that far from the faces can add or take away)."""
    from . import meshes

    chord = max((p.chord or 0.0) for p in pieces)
    held = sum(meshes.volume(p.mesh) for p in pieces)
    least = max(bodies, key=lambda b: b.volume_mm3 - VOLUME_CHORD_FACTOR * chord * b.area_mm2)
    floor = least.volume_mm3 - VOLUME_CHORD_FACTOR * chord * least.area_mm2
    ceiling = sum(b.volume_mm3 + VOLUME_CHORD_FACTOR * chord * b.area_mm2 for b in bodies)
    names = ", ".join(b.body_id for b in bodies)
    if held < floor:
        return (f"the facets of {names} enclose {held:.6g} mm^3, less than body {least.body_id}'s {least.volume_mm3:.6g} "
                f"mm^3 (at most {VOLUME_CHORD_FACTOR:g} x {chord:.3g} mm x {least.area_mm2:.6g} mm^2 less): they would "
                "leave out part of it")
    if held > ceiling:
        return (f"the facets of {names} enclose {held:.6g} mm^3, more than the bodies' "
                f"{sum(b.volume_mm3 for b in bodies):.6g} mm^3 and their facets' allowance: they would add material")
    return ""


def _checked(mesh: m.Mesh) -> tuple[list[tuple[m.Mesh, float, int, list[str]]], list[str]] | _Failure:
    """The solids of a closed mesh, each alone a valid facet solid: ``(mesh, moved_mm, patches, notes)`` (``moved_mm``:
    how far removing facets the Engine cannot outline moved the surface, ``meshes.traceable``), and notes on the whole
    mesh; or why not."""
    from . import meshes

    mesh, notes = meshes.orient(mesh)
    mesh, more = meshes.quantize(mesh)
    notes += more
    mesh, copies = meshes.unpinch(mesh)
    if copies:
        mesh, more = meshes.orient(mesh)
        notes += [f"{copies} vertices where solids meet along an edge or at a corner given to each solid"] + more
    out = []
    for members in meshes.solids(mesh):
        solid = meshes.subset(mesh, members)
        vertices, triangles = len(solid.vertices), len(solid.triangles)
        if vertices > meshes.MAX_VERTICES or triangles > meshes.MAX_TRIANGLES:
            return _Failure("MESH_TOO_LARGE", f"a solid of {vertices} vertices and {triangles} triangles, more than the "
                            f"{meshes.MAX_VERTICES} vertices and {meshes.MAX_TRIANGLES} triangles a facet solid takes", True)
        problem = meshes.problems(solid, closed=True)
        if problem is not None:
            return _Failure("MECHANICS_NOT_SOLID", f"the mechanical facets are not a valid solid: {problem}")
        try:
            solid, moved, problem = meshes.traceable(solid)
        except ValueError as exc:
            return _Failure("MECHANICS_NOT_TRACEABLE", f"the Engine cannot outline the facets as faces ({exc})")
        if problem is not None:
            return _Failure("MECHANICS_NOT_SOLID", f"the mechanical facets are not a valid solid: {problem}")
        own = [f"{triangles - len(solid.triangles)} thin facets the Engine cannot outline removed by collapsing edges (the "
               f"surface moved by at most {moved:.3g} mm)"] if moved else []
        out.append((solid, moved, meshes.patch_count(solid) or 0, own))
    return out, notes


# ------------------------------------------------------------------------------------------------ pieces into parts


def _contacts(pieces: list[_Piece]) -> tuple[set[tuple[int, int]], list[tuple[int, int, float, float]]]:
    """The pairs of pieces whose facets touch (they go to different parts), and the pairs that share more than their
    chord deviations, ``(i, j, depth, allowance)`` (loose pieces, or any whose facets cross: a fusion may leave
    interfering solids apart)."""
    from . import meshes

    boxes = [meshes.box(p.mesh) for p in pieces]
    touching: set[tuple[int, int]] = set()
    overlapping = []
    for i, a in enumerate(pieces):
        for j in range(i + 1, len(pieces)):
            b = pieces[j]
            if any(boxes[i][0][r] > boxes[j][1][r] or boxes[j][0][r] > boxes[i][1][r] for r in range(3)):
                continue
            crossing = meshes.contact(a.mesh, b.mesh)
            if crossing[0]:
                touching.add((i, j))
            if a.loose or b.loose or crossing[0]:
                allowance = (a.chord or 0.0) + (b.chord or 0.0) + OVERLAP_TOLERANCE_MM
                depth = meshes.shared_depth(a.mesh, b.mesh, crossing, beyond=allowance)
                if depth > allowance:
                    overlapping.append((i, j, depth, allowance))
    return touching, overlapping


def _fuse_overlapping(pieces: list[_Piece], overlapping: list[tuple[int, int, float, float]], solids: list[m.Body],
                      options: Options, result: Result, notes: list[str]) -> tuple[list[_Piece], bool]:
    """Bodies meshed on their own (``loose``: their union failed or was wrong) that overlap, fused again group by group:
    each group of bodies linked by overlaps whose union ``occ.union`` finds right and whose solids mesh replaces its
    bodies' pieces; ``False`` when no group was fused. Only bodies that overlap are fused here, so one wrong fusion of
    the whole file costs no more than its own bodies."""
    from . import occ

    by_id = {b.body_id: b for b in solids}
    link = {body_id: body_id for body_id in by_id}

    def root(body_id: str) -> str:
        while link[body_id] != body_id:
            body_id = link[body_id]
        return body_id

    for i, j, _depth, _allowance in overlapping:
        a, b = pieces[i], pieces[j]
        if not (a.loose and b.loose) or a.unit == b.unit or not set(a.bodies + b.bodies) <= set(by_id):
            continue
        for x in a.bodies:
            for y in b.bodies:
                link[root(x)] = root(y)
    groups: dict[str, list[str]] = {}
    for body_id in by_id:
        groups.setdefault(root(body_id), []).append(body_id)
    whole = set(by_id)
    fused_any = False
    unit = itertools.count(max((p.unit for p in pieces), default=0) + 1)
    for ids in groups.values():
        if len(ids) < 2 or set(ids) == whole:
            continue  # one body, or the very set already fused as one
        if any(body_id in result.refused for body_id in ids):
            continue
        union, why = occ.union([by_id[i] for i in ids])
        if union is None:
            notes.append(f"the overlapping bodies {', '.join(ids)} could not be fused by themselves ({why})")
            continue
        new: list[_Piece] = []
        for handle, held in union:
            outcome = _solid(handle, [by_id[i] for i in held], next(unit), True, options)
            if isinstance(outcome, _Failure):
                notes.append(f"the union of the overlapping bodies {', '.join(held)} could not be meshed "
                             f"({outcome.message})")
                break
            new += outcome
        else:
            notes.append(f"fused the overlapping bodies {', '.join(ids)} by themselves: {len(union)} "
                         f"{'solid' if len(union) == 1 else 'separate solids'}")
            pieces = [p for p in pieces if not set(p.bodies) & set(ids)] + new
            fused_any = True
    return pieces, fused_any


def _refuse_overlaps(pieces: list[_Piece], overlapping: list[tuple[int, int, float, float]], result: Result) -> None:
    """Of two pieces that overlap, the unit of smaller volume is refused (one STL file: the file)."""
    from . import meshes

    volume: dict[int, float] = {}
    for p in pieces:
        volume[p.unit] = volume.get(p.unit, 0.0) + meshes.volume(p.mesh)
    for i, j, depth, allowance in overlapping:
        a, b = pieces[i], pieces[j]
        if set(a.bodies + b.bodies) & set(result.refused):
            continue
        how = "wholly" if math.isinf(depth) else f"by at least {depth:.3g} mm"
        if a.unit == b.unit:
            for body_id in a.bodies:
                result.refused[body_id] = (
                    "MECHANICS_OVERLAP", f"two of the solids of the mesh overlap ({how}, more than the {allowance:.3g} mm their "
                    "facets may lie from the parts): the Engine refuses overlapping bodies; export them as one solid (their "
                    "union) or the solids as separate files")
            continue
        small, large = (a, b) if volume[a.unit] <= volume[b.unit] else (b, a)
        for body_id in small.bodies:
            result.refused[body_id] = (
                "MECHANICS_OVERLAP", f"overlaps {', '.join(large.bodies)} ({how}, more than the {allowance:.3g} mm their facets "
                "may lie from the parts): the Engine refuses overlapping bodies; export the bodies as one solid, or leave this "
                "one out (--body ID=ignore)")


def _parts(pieces: list[_Piece], kept: list[int], touching: set[tuple[int, int]]) -> list[list[_Piece]]:
    """The ``kept`` pieces in parts, largest first: a piece joins the first part it touches no piece of and fits in (the
    Engine's vertex and triangle limits); then each part of several pieces is checked as a whole (``solid_problem``), and
    parts that fail it are left one piece each."""
    from . import meshes

    order = sorted(kept, key=lambda k: -len(pieces[k].mesh.triangles))
    groups: list[list[int]] = []
    for k in order:
        size = (len(pieces[k].mesh.vertices), len(pieces[k].mesh.triangles))
        for group in groups:
            vertices = size[0] + sum(len(pieces[g].mesh.vertices) for g in group)
            triangles = size[1] + sum(len(pieces[g].mesh.triangles) for g in group)
            if (vertices <= meshes.MAX_VERTICES and triangles <= meshes.MAX_TRIANGLES
                    and not any((min(g, k), max(g, k)) in touching for g in group)):
                group.append(k)
                break
        else:
            groups.append([k])
    out = []
    for group in groups:
        members = [pieces[k] for k in group]
        if len(members) > 1:
            try:
                whole = meshes.solid_problem(merged([p.mesh for p in members]))
            except ValueError as exc:
                whole = str(exc)
            if whole is not None:
                out += [[p] for p in members]
                continue
        out.append(members)
    return out


def _part(pieces: list[_Piece], number: int, names: dict[str, str | None], options: Options, notes: list[str]) -> Part:
    from . import meshes

    mesh = pieces[0].mesh if len(pieces) == 1 else merged([p.mesh for p in pieces])
    patches = pieces[0].patches if len(pieces) == 1 else meshes.patch_count(mesh) or 0
    bodies = list(dict.fromkeys(body_id for p in pieces for body_id in p.bodies))
    chords = [p.chord for p in pieces if p.chord is not None]
    chord = max(chords) if chords else None
    approximation = "FACETED_EXACT" if chord is None else "TESSELLATED_FROM_CAD"
    deflections = [p.deflection for p in pieces if p.deflection is not None]
    measured = [p.measured for p in pieces if p.measured is not None]
    suffix = "" if number == 0 else str(number + 1)
    instance_id = f"{options.prefix}_MECH{suffix}"
    model_id = f"{options.prefix}-MECH{suffix}"[:64]
    label = ", ".join(sorted({names.get(b) or "" for b in bodies} - {""})) or "unnamed bodies"
    source = f"{options.source_format} {options.source_name}: {len(bodies)} bodies ({label})"[:500]
    document = meshes.facet_solid_model(model_id, mesh, approximation=approximation, max_chord_deviation_mm=chord, source=source,
                                        medium=OPAQUE_MATERIAL_ID, traced="ABSORBED", band_nm=OPEN_BAND_NM,
                                        display_name=f"Opaque mechanics from {options.source_name}"[:200])
    part_notes = list(dict.fromkeys(notes + [n for p in pieces for n in p.notes]))
    if len(pieces) > 1:
        part_notes.append(f"{len(pieces)} separate solids")
    report = {"instance_id": instance_id, "model_id": model_id, "bodies": bodies, "triangles": len(mesh.triangles),
              "vertices": len(mesh.vertices), "patches": patches, "approximation": approximation,
              "deflection_mm": max(deflections) if deflections else None,
              "measured_deviation_mm": max(measured) if measured else None, "max_chord_deviation_mm": chord,
              "fused": any(p.fused for p in pieces), "notes": part_notes}
    return Part(instance_id, document, bodies, patches, report)


def opaque_material() -> dict[str, Any]:
    from . import meshes

    return meshes.opaque_material(OPAQUE_MATERIAL_ID, band_nm=OPEN_BAND_NM)


def round_up(value: float) -> float:
    """``value`` rounded up to 3 significant digits (a stated bound never below what was measured)."""

    if value <= 0.0:
        return 0.0
    exponent = math.floor(math.log10(value)) - 2
    step = 10.0 ** exponent
    return round(math.ceil(value / step - 1e-9) * step, 12)


def merged(mesh_list: list[m.Mesh]) -> m.Mesh:
    vertices: list[m.Vec3] = []
    triangles: list[tuple[int, int, int]] = []
    for mesh in mesh_list:
        base = len(vertices)
        vertices += list(mesh.vertices)
        triangles += [(a + base, b + base, c + base) for a, b, c in mesh.triangles]
    return m.Mesh(tuple(vertices), tuple(triangles))


def source_name(path: str) -> str:
    return Path(path).name
