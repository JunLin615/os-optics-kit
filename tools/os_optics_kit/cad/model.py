"""Records shared by the CAD readers and the importer (pure Python, no third-party imports).

Every length is in millimetres and every point in the CAD frame (the file's own frame, scaled to mm), unless a name
says otherwise. Directions are unit 3-tuples. A face's ``Surface`` states the analytic surface under it and how that was
established (``basis``):

* ``ANALYTIC``: the file stores the face on that analytic surface (a STEP ``SPHERICAL_SURFACE``, an IGES type 192, ...);
* ``RECOGNIZED``: the file stores a free-form surface (B-spline, surface of revolution, offset, ...) that lies within
  ``deviation_mm`` of the stated analytic surface over the face (``deviation_mm`` is the largest distance found);
* ``NONE``: no analytic surface was established (``kind`` ``"other"``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, Sequence

Vec3 = tuple[float, float, float]

#: Surface kinds of ``Surface.kind``.
SURFACE_KINDS = ("plane", "sphere", "cylinder", "cone", "torus", "other")
#: How a face's analytic surface was established (``Surface.basis``).
BASES = ("ANALYTIC", "RECOGNIZED", "NONE")
#: Body kinds (``Body.kind``): a B-Rep solid; a closed shell made a solid by the reader; an open shell (no inside: it
#: cannot be a Project solid); a triangle mesh (STL).
BODY_KINDS = ("SOLID", "CLOSED_SHELL", "OPEN_SHELL", "MESH")


@dataclass(frozen=True)
class Surface:
    """The analytic surface under a face, in the CAD frame.

    ``origin``: plane point, sphere centre, cylinder axis point, cone apex, torus centre (``None`` for ``other``);
    ``axis``: plane normal (the surface's own normal, not oriented to the solid), or cylinder / cone / torus axis
    direction; ``radius``: sphere or cylinder radius, torus major radius; ``minor_radius``: torus minor radius;
    ``semi_angle``: cone half angle between its axis and its generator lines (rad, 0 < a < pi / 2); ``source_type``: what
    the file stores (``"PLANE"``, ``"B_SPLINE"``, ``"REVOLUTION"``, ...)."""

    kind: str
    basis: str
    source_type: str
    origin: Vec3 | None = None
    axis: Vec3 | None = None
    radius: float | None = None
    minor_radius: float | None = None
    semi_angle: float | None = None
    deviation_mm: float = 0.0


@dataclass(frozen=True)
class Face:
    """One face of a body: ``face_id`` (``"F<k>"``, 1-based in the reader's order, stable for one file), its surface, its
    area, a point on it and the body's outward normal there, its boundary sampled as points (every loop, CAD frame), the
    number of boundary loops and the ids of the faces sharing an edge with it."""

    face_id: str
    surface: Surface
    area_mm2: float
    sample_point: Vec3
    sample_normal: Vec3
    boundary: tuple[Vec3, ...]
    loops: int
    neighbours: tuple[str, ...] = ()


@dataclass(frozen=True)
class Mesh:
    """A triangle mesh: vertices (mm) and vertex-index triples, counter-clockwise seen from outside when it bounds a solid."""

    vertices: tuple[Vec3, ...]
    triangles: tuple[tuple[int, int, int], ...]


@dataclass
class Body:
    """One body of a CAD file: ``body_id`` (``"B<k>"``, 1-based in the reader's order), the name the file gives it (product
    or label name, ``None`` when it gives none), the assembly path of names from the root, its kind, faces (empty for a
    mesh), volume, area, axis-aligned box ``(low, high)`` and centroid in the CAD frame, the reader's notes about it, and
    the backend's handle (an OCP shape, or the ``Mesh`` of an STL body)."""

    body_id: str
    name: str | None
    path: tuple[str, ...]
    kind: str
    faces: tuple[Face, ...]
    volume_mm3: float
    area_mm2: float
    box: tuple[Vec3, Vec3]
    centroid: Vec3
    notes: list[str] = field(default_factory=list)
    handle: Any = None

    def face(self, face_id: str) -> Face:
        for f in self.faces:
            if f.face_id == face_id:
                return f
        raise KeyError(face_id)


@dataclass
class CadDocument:
    """A read CAD file: its path, format (``"STEP"``, ``"IGES"``, ``"STL"``), the length unit the file states (``None``:
    the format states none), the factor that took its lengths to mm, whether that unit was assumed (STL), what the file
    says about itself (header fields: schema, originating system, ...), its bodies and the reader's warnings
    (``{"code", "message", ...}``)."""

    source: str
    format: str
    file_unit: str | None
    scale_to_mm: float
    unit_assumed: bool
    header: dict[str, str]
    bodies: list[Body]
    warnings: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class Hit:
    """Where a line meets a body's face: line parameter ``t`` (mm along the unit direction from the origin), the point,
    the face and the body's outward normal there."""

    t: float
    point: Vec3
    face_id: str
    normal: Vec3


@dataclass(frozen=True)
class Tessellation:
    """A body (or several, fused) as one closed triangle mesh: the mesh, the deflection asked of the mesher, the largest
    distance from the facets to the faces measured at sample points (centroids and edge midpoints), the bodies it holds,
    and notes (fusion, sewing)."""

    mesh: Mesh
    deflection_mm: float
    measured_deviation_mm: float
    bodies: tuple[str, ...]
    notes: tuple[str, ...] = ()


class Geometry(Protocol):
    """What the optical recognizer asks of a backend about one body (CAD frame, mm)."""

    def pierce(self, body: Body, origin: Sequence[float], direction: Sequence[float]) -> list[Hit]:
        """Every crossing of the infinite line ``origin + t direction`` (unit direction) with the body's faces, by ``t``."""
        ...

    def meridian(self, body: Body, face_id: str, origin: Sequence[float], axis: Sequence[float], toward: Sequence[float],
                 radii: Sequence[float]) -> list[float | None]:
        """For each radius ``r``: the axial coordinate ``z`` (along the unit ``axis`` from ``origin``) where the line parallel
        to the axis through ``origin + r toward`` meets the face (``None`` where it does not); ``toward`` is a unit vector
        perpendicular to the axis."""
        ...
