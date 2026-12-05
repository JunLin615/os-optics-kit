"""Optical elements recognized from a body's analytic faces, written as declared Engine models (pure Python).

``recognize(body, geometry)`` says what optic a body's geometry is (``Candidate``) or why it is none (``Unrecognized``);
``build_element(bodies, ...)`` writes the element as a ``ProjectOpticalModelV1`` document with its pose in the CAD frame
(``Element``); ``group_cemented(bodies, geometry)`` finds the coaxial bodies cemented face to face.

Recognized geometry (lengths in mm, CAD frame; tolerances: ``LENGTH_TOLERANCE_MM + RELATIVE_TOLERANCE * size`` for lengths,
``DIRECTION_TOLERANCE_RAD`` for directions, each widened for a recognized face by its deviation from its analytic
surface: the deviation for lengths, the deviation over the face's size for directions):

* rotational element (``LENS``, ``WINDOW``, ``AXICON``): every sphere centre and every cylinder, cone and torus axis lies on
  one line, the optical axis (an edge face, a surface of revolution that is not an optical face, may lie parallel to it
  within ``EDGE_DECENTRE_LIMIT`` of the body's reach: noted ``EDGE_DECENTRED``); the axis crosses the solid through
  exactly two faces, its optical faces, each a plane perpendicular to the axis, a sphere, a cone with its apex on the
  axis (an axicon; a small flat across the apex, at most ``AXICON_TIP_LIMIT`` of the cone's reach, is read as the apex
  and noted ``AXICON_TIP_AS_APEX`` with the flat's distance from the apex as the surface's deviation) or a free-form
  face (an even asphere fitted to the face's meridians, only on request; free-form faces split at seams through the
  vertex are one surface);
* cylindrical element (``CYLINDRICAL_LENS``): a cylinder face and a plane parallel to its axis, or two cylinder faces with
  parallel axes, crossed by one line perpendicular to the cylinder axes through them; a body that is both a window along
  its cylinder's axis and a cylindrical lens across it is the cylindrical lens;
* toroidal lens (``LENS``) and toroidal mirror: a torus face crossed, inside the face, by a line through the torus centre
  perpendicular to the torus axis (the optical axis), that line being fixed by another face (a rim cylinder on it, a plane
  perpendicular to it, a sphere centre or a parallel torus's centre on it); the lens's other optical face is a plane
  perpendicular to that line, a sphere centred on it or a torus with a parallel axis centred on it. The face is the
  Engine's ``TOROIDAL`` sag exactly (local +Y the torus axis, ``radius_y_mm`` the meridian circle, ``radius_of_rotation_mm``
  the distance from the vertex to the torus axis), checked at its boundary and an interior grid: a face off that branch
  (past an equator of the tube), a torus crossed on its own axis, a line the axis meets only at a face edge (a blend such
  as a fillet) or several such lines are no toroidal optic. A torus is never fitted;
* both: the optical faces span the body (the larger reaches at least ``OPTICAL_REACH_MIN`` of the way from the axis to
  the body's edge) and light parallel to the axis halfway across the smaller one crosses those two faces only, so a
  screw's ball tip or a hole through a plate is no optic;
* polyhedron (``PRISM``): every face a plane (a closed solid of at least four faces);
* mirror: one plane or sphere face of a body, the coated face (``MIRROR``);
* cemented group (``CEMENTED``): coaxial transmissive bodies whose facing optical faces lie on one surface and touch.

Element frame: local +Z is the light direction (a mirror: the coated face's outward normal, toward the incoming light),
local +X the straight axis of a cylindrical element, a side face's normal of a rectangular one, else the CAD axis least
aligned with +Z made perpendicular to it. The light direction along an optical axis is the axis sign whose largest
component is positive (ties: x before y before z) unless ``axis_direction`` points the other way. Signed radii follow the
Zemax rule: positive when the centre of curvature lies on the +Z side of the vertex (a concave mirror is positive). A
toroidal element's +X is +Y x +Z, its +Y the torus axis with its canonical sign.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from decimal import Decimal
import math
from typing import Any, Collection, Mapping, Sequence

from .. import workflow_common as wc
from .model import Body, Face, Geometry, Hit, Mesh, Surface, Vec3

#: Length tolerance: this plus ``RELATIVE_TOLERANCE`` times the body's box diagonal (mm).
LENGTH_TOLERANCE_MM = 1e-4
RELATIVE_TOLERANCE = 1e-6
#: Two unit directions are parallel when the sine of their angle is at most this.
DIRECTION_TOLERANCE_RAD = 1e-6
#: Largest distance of a fitted even asphere from the face's meridian samples that is accepted (mm).
ASPHERE_FIT_LIMIT_MM = 1e-4
#: Aspheric terms are added (A4, A6, ...) until the largest residual is at most this (mm): well below a CAD file's own
#: free-form accuracy, so the vertex radius (the paraxial power) is not traded for fewer terms.
ASPHERE_FIT_TARGET_MM = 1e-8
#: Aspheric terms A4 .. A16 at most.
ASPHERE_MAX_TERMS = 7
#: Meridian samples per azimuth (eight azimuths) of a fitted face.
MERIDIAN_SAMPLES = 32
#: The Engine's bound on an axicon's ``linear_sag_coefficient`` (exclusive).
MAX_LINEAR_SAG_COEFFICIENT = 10.0
#: An axicon's flat tip (a plane across the apex of its cone) is modelled as the cone's apex when its radius is at most
#: this fraction of the cone face's reach from the axis (vendor axicons have a tip of about 0.5 mm diameter).
AXICON_TIP_LIMIT = 0.1
#: Edge faces (surfaces of revolution that are not optical faces) may be off the optical axis, parallel to it, by at
#: most this fraction of the body's reach from the axis; the element's outline then holds the body about the axis.
EDGE_DECENTRE_LIMIT = 0.01
#: Optical axes tried per body: the distinct lines of its spheres and surfaces of revolution that every such face is on
#: (or, for an edge face, near), in the order of ``_axis_lines``.
AXIS_CANDIDATES = 4
#: The larger optical face of an optic reaches at least this fraction of the way from its axis to its edge.
OPTICAL_REACH_MIN = 0.75
#: An outline seen along the light is a circle or a rectangle when its points lie within this fraction of its reach of
#: one (translated CAD approximates a round rim by B-splines: vendor rims lie within about 6e-5 of their radius of it).
OUTLINE_RELATIVE_TOLERANCE = 2e-4
#: A rectangle whose corners are chamfered or rounded is still a rectangle when each of its four sides runs straight
#: over at least this share of its length (corner cuts take at most a tenth of a side at either end; a circle touches
#: its box only at four points).
RECTANGLE_SIDE_SHARE = 0.8
#: Decimals of a FACET_SOLID's vertices (mm).
VERTEX_DECIMALS = 6

#: Element kinds (``Element.kind``; ``Candidate.kind`` is one of the first five).
KINDS = ("LENS", "WINDOW", "AXICON", "CYLINDRICAL_LENS", "PRISM", "MIRROR", "CEMENTED")
#: Roles of ``build_element``: a transmissive optic, or a front-surface mirror.
TRANSMISSIVE_ROLES = ("auto", "lens", "window", "prism")
MIRROR_ROLE = "mirror"

#: A cylindrical lens's optical faces are among its largest: its search pairs only the largest cylinder faces with the
#: largest planes (and parallel cylinders), so a mount with hundreds of faces is not pierced hundreds of times.
CYLINDRICAL_SEARCH_FACES = 4

#: Cells across the longer side of the grid of lines along the axis that measures how much of an element's outline
#: (and of each optical face's extent) the CAD part leaves uncovered.
OUTLINE_GRID = 64
#: Largest share of an outline's area the part may leave uncovered (rounded or chamfered corners; warned); more is
#: refused. Shares up to OUTLINE_GAP_NEGLIGIBLE (about one grid cell in a thousand) are not reported.
OUTLINE_GAP_LIMIT = 0.02
OUTLINE_GAP_NEGLIGIBLE = 1e-3
#: Gaps in the corner squares of a rectangular outline (side this share of the smaller half width: protective bevels
#: and rounds) and outside every optical face (the opaque edge zone, e.g. a flat on a flange) are warned, never refused.
OUTLINE_CORNER = 0.25
#: Azimuths (golden-angle steps, none on the eight fitted meridians) at which a fitted asphere is checked.
FIT_CHECK_AZIMUTHS = 24
_SEQUENCE_KINDS = ("LENS", "WINDOW", "AXICON", "CYLINDRICAL_LENS")
_REVOLVED = ("cylinder", "cone", "torus")
_KIND_NAMES = {"LENS": "Lens", "WINDOW": "Window", "AXICON": "Axicon", "CYLINDRICAL_LENS": "Cylindrical lens",
               "PRISM": "Prism", "MIRROR": "Mirror", "CEMENTED": "Cemented group"}
_ROLE_KINDS = {"lens": ("LENS", "AXICON", "CYLINDRICAL_LENS"), "window": ("WINDOW",), "prism": ("PRISM",)}
_SEQUENCE_APPROXIMATIONS = ("EDGE_AS_OPAQUE_RIM", "GHOST_REFLECTIONS_NOT_TRACED", "IDEAL_SURFACE_FIGURE",
                            "NOMINAL_PRESCRIPTION")
_MIRROR_APPROXIMATIONS = ("EDGE_AS_OPAQUE_RIM", "IDEAL_SURFACE_FIGURE", "NOMINAL_PRESCRIPTION",
                          "TRANSMITTED_LIGHT_NOT_TRACED")
_MAX_LISTED_FACES = 16


# --------------------------------------------------------------------------------------------------------------- vectors

def _add(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _mul(a: Sequence[float], s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a: Sequence[float]) -> float:
    return math.sqrt(_dot(a, a))


def _unit(a: Sequence[float]) -> Vec3:
    n = _norm(a)
    if n == 0.0:
        raise ValueError("a direction has zero length")
    return (a[0] / n, a[1] / n, a[2] / n)


def _mean(points: Sequence[Vec3]) -> Vec3:
    n = len(points)
    return (sum(p[0] for p in points) / n, sum(p[1] for p in points) / n, sum(p[2] for p in points) / n)


def _at(s: Surface) -> Vec3:
    """A surface's point (plane point, sphere centre, axis point, cone apex); every analytic kind states one."""
    if s.origin is None:
        raise ValueError(f"a {s.kind} surface states no origin")
    return s.origin


def _dir(s: Surface) -> Vec3:
    """A surface's unit normal (plane) or axis (cylinder, cone, torus)."""
    if s.axis is None:
        raise ValueError(f"a {s.kind} surface states no axis")
    return _unit(s.axis)


def _parallel(a: Vec3, b: Vec3, tol: float = DIRECTION_TOLERANCE_RAD) -> bool:
    return _norm(_cross(a, b)) <= tol


def _perpendicular(a: Vec3, b: Vec3, tol: float = DIRECTION_TOLERANCE_RAD) -> bool:
    return abs(_dot(a, b)) <= tol


def _off_line(point: Vec3, origin: Vec3, direction: Vec3) -> Vec3:
    """The part of ``point - origin`` perpendicular to the unit ``direction``."""
    v = _sub(point, origin)
    return _sub(v, _mul(direction, _dot(v, direction)))


def _on_line(point: Vec3, origin: Vec3, direction: Vec3, tol: float) -> bool:
    return _norm(_off_line(point, origin, direction)) <= tol


def _canonical_sign(v: Vec3) -> Vec3:
    """``v`` or ``-v``: the one whose largest component (ties: x, then y, then z) is positive."""
    top = max(abs(c) for c in v)
    k = next(i for i in range(3) if abs(v[i]) >= top - 1e-12)
    return v if v[k] > 0 else _mul(v, -1.0)


def _default_x(z: Vec3) -> Vec3:
    """The CAD axis least aligned with ``z`` (ties: x, then y, then z), made perpendicular to it."""
    low = min(abs(c) for c in z)
    k = next(i for i in range(3) if abs(z[i]) <= low + 1e-12)
    e = tuple(1.0 if i == k else 0.0 for i in range(3))
    return _unit(_sub(e, _mul(z, z[k])))


def _tolerance(body: Body) -> float:
    low, high = body.box
    return LENGTH_TOLERANCE_MM + RELATIVE_TOLERANCE * _norm(_sub(high, low))


def _face_tolerances(face: Face, tol: float) -> tuple[float, float]:
    """The length and direction tolerances of a face's surface: ``tol`` and ``DIRECTION_TOLERANCE_RAD`` widened by the
    face's recognition deviation ``d`` (a surface recognized within ``d`` of a free-form face has its centre and axis
    known to about ``d``, and its direction to ``d`` over the face's size)."""
    d = face.surface.deviation_mm
    if d <= 0.0 or not face.boundary:
        return tol, DIRECTION_TOLERANCE_RAD
    size = math.sqrt(sum((max(p[i] for p in face.boundary) - min(p[i] for p in face.boundary)) ** 2 for i in range(3)))
    return tol + d, DIRECTION_TOLERANCE_RAD + (d / size if size > 0.0 else 0.0)


@dataclass(frozen=True)
class _Frame:
    """An element frame: origin and unit axes in the CAD frame (right-handed)."""

    origin: Vec3
    x: Vec3
    z: Vec3

    @property
    def y(self) -> Vec3:
        return _cross(self.z, self.x)

    def local(self, p: Sequence[float]) -> Vec3:
        v = _sub(p, self.origin)
        return (_dot(v, self.x), _dot(v, self.y), _dot(v, self.z))

    def pose(self) -> dict[str, list[float]]:
        return {"position_mm": list(self.origin), "quaternion_wxyz": list(_quaternion(self.x, self.y, self.z))}


def _quaternion(x: Vec3, y: Vec3, z: Vec3) -> tuple[float, float, float, float]:
    """Unit quaternion ``(w, x, y, z)`` (Hamilton, active, ``w >= 0``) of the rotation taking the local axes to ``x, y, z``."""
    m00, m01, m02 = x[0], y[0], z[0]
    m10, m11, m12 = x[1], y[1], z[1]
    m20, m21, m22 = x[2], y[2], z[2]
    trace = m00 + m11 + m22
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2
        q = (s / 4, (m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s)
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2
        q = ((m21 - m12) / s, s / 4, (m01 + m10) / s, (m02 + m20) / s)
    elif m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2
        q = ((m02 - m20) / s, (m01 + m10) / s, s / 4, (m12 + m21) / s)
    else:
        s = math.sqrt(1.0 + m22 - m00 - m11) * 2
        q = ((m10 - m01) / s, (m02 + m20) / s, (m12 + m21) / s, s / 4)
    n = math.sqrt(sum(c * c for c in q))
    sign = -1.0 if q[0] < 0 else 1.0
    return (sign * q[0] / n, sign * q[1] / n, sign * q[2] / n, sign * q[3] / n)


# ------------------------------------------------------------------------------------------------------------- decimals

def _number(value: float, digits: int = 12) -> str:
    """``value`` as a plain decimal string with ``digits`` significant digits."""
    text = format(Decimal(format(value, f".{digits}g")), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _length(value: float) -> str:
    """A length or position (mm): 12 significant digits at most, rounded to 1e-9 mm (a CAD kernel's float noise, far
    below every tolerance, is not written)."""
    return _number(round(value, 9))


# -------------------------------------------------------------------------------------------------------------- records

@dataclass(frozen=True)
class OpticalSurface:
    """One optical surface of a recognized element: the faces on it (the face the axis crosses first; an axicon's cone
    before the flat tip the axis crosses), its analytic surface, its vertex on the axis and the body's outward normal
    there (CAD frame), and its profile along the element's light direction: ``profile`` ``plane``, ``sphere``,
    ``cylinder``, ``cone``, ``torus`` or ``fit`` (a free-form face, an even asphere only when fitted), the signed
    ``radius_mm`` (sphere, cylinder; torus: its radius of rotation, the XZ section), a torus's signed meridian
    ``radius_y_mm`` (YZ section) and the axicon ``linear_sag_coefficient`` (cone: sag ``z = L rho`` along +Z from the
    apex), the largest deviation of the faces from that profile and notes on how the faces were read."""

    face_ids: tuple[str, ...]
    surface: Surface
    point: Vec3
    normal: Vec3
    profile: str
    radius_mm: float | None = None
    linear_sag_coefficient: float | None = None
    deviation_mm: float = 0.0
    notes: tuple[dict[str, Any], ...] = ()
    radius_y_mm: float | None = None

    @property
    def face_id(self) -> str:
        return self.face_ids[0]

    def as_dict(self) -> dict[str, Any]:
        row: dict[str, Any] = {"face_ids": list(self.face_ids), "kind": self.surface.kind, "profile": self.profile,
                               "basis": self.surface.basis, "deviation_mm": self.deviation_mm,
                               "point_mm": list(self.point)}
        if self.radius_y_mm is not None:
            row.update(radius_x_mm=self.radius_mm, radius_y_mm=self.radius_y_mm)
        elif self.radius_mm is not None:
            row["radius_mm"] = self.radius_mm
        if self.linear_sag_coefficient is not None:
            row["linear_sag_coefficient"] = self.linear_sag_coefficient
        return row


@dataclass(frozen=True)
class Candidate:
    """A body recognized as an optic: its ``kind`` (``LENS``, ``WINDOW``, ``AXICON``, ``CYLINDRICAL_LENS``, ``PRISM``),
    the element frame (``origin``: the first vertex on the optical axis, a prism's centroid; ``z_axis``: the light
    direction; ``x_axis``), its optical surfaces in light order (a prism: every face), the other faces, the outline shape
    (``ROUND``, ``RECTANGULAR``, ``POLYHEDRON``) and notes (how the light direction was chosen, an axicon tip read as
    the apex, edge faces off the axis)."""

    body_id: str
    kind: str
    origin: Vec3
    z_axis: Vec3
    x_axis: Vec3
    surfaces: tuple[OpticalSurface, ...]
    side_faces: tuple[str, ...]
    outline: str
    notes: tuple[dict[str, Any], ...] = ()
    #: the outline's half widths (round: the radius twice) when measured on the rim faces (``_outline``); ``None``:
    #: measured over every face's boundary
    outline_size: tuple[float, float] | None = None
    #: the convex outline of the body seen along the light (frame X, Y; ``_outline``) when the modelled outline only
    #: approximates it (an ``OUTLINE_APPROXIMATED`` or ``OUTLINE_NOT_CENTRED`` note): the outline's area outside it is
    #: that note's, not another gap (``_outline_gap``)
    outline_ring: tuple[tuple[float, float], ...] | None = None

    @property
    def fit_faces(self) -> tuple[str, ...]:
        """Faces that become an optical surface only through an even-asphere fit."""
        return tuple(s.face_id for s in self.surfaces if s.profile == "fit")

    def frame(self) -> _Frame:
        return _Frame(self.origin, self.x_axis, self.z_axis)

    def as_dict(self) -> dict[str, Any]:
        doc: dict[str, Any] = {"body_id": self.body_id, "kind": self.kind, "outline": self.outline}
        if self.kind != "PRISM":
            doc["axis"] = {"point_mm": list(self.origin), "direction": list(self.z_axis)}
            doc["optical_faces"] = [s.as_dict() for s in self.surfaces]
            doc["side_faces"] = list(self.side_faces)
            doc["requires_fit"] = list(self.fit_faces)
        else:
            doc["faces"] = [s.face_id for s in self.surfaces]
        if self.notes:
            doc["notes"] = list(self.notes)
        return doc


class Unrecognized:
    """Why a body is not recognized as an optic: a refusal ``code`` (``OPTIC_NOT_RECOGNIZED``: the geometry is not a
    supported optic; ``OPTIC_NOT_ANALYTIC``: it has no analytic faces) with a message and JSON-safe details (``faces``:
    the faces at fault)."""

    def __init__(self, body_id: str, code: str, message: str, **details: Any) -> None:
        self.body_id = body_id
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return {"body_id": self.body_id, "code": self.code, "message": self.message, **self.details}

    def error(self) -> wc.WorkflowError:
        return wc.WorkflowError(self.code, f"body {self.body_id}: {self.message}", body=self.body_id, **self.details)


@dataclass(frozen=True)
class AsphereFit:
    """An even asphere fitted to sag samples: vertex radius (``None``: flat base), conic (``None``: 0), A4, A6, ... and
    the RMS and largest distance of the samples from it (mm)."""

    radius_mm: float | None
    conic: float | None
    coefficients: tuple[float, ...]
    rms_mm: float
    max_mm: float
    samples: int

    def sag(self, r: float) -> float:
        return asphere_sag(r, self.radius_mm, self.conic, self.coefficients)

    def as_dict(self) -> dict[str, Any]:
        return {"radius_mm": self.radius_mm, "conic": self.conic, "aspheric_coefficients": list(self.coefficients),
                "rms_mm": self.rms_mm, "max_mm": self.max_mm, "samples": self.samples}


@dataclass
class Element:
    """A built optical element: ``kind``, its bodies and media (light order), the ``ProjectOpticalModelV1`` document
    (``optical_model``), where its frame sits in the CAD frame (``pose_in_cad``: ``position_mm``, ``quaternion_wxyz``),
    one report row per optical surface (a prism: per face), how exactly the faces are represented (``accuracy``:
    ``basis`` ``ANALYTIC`` / ``RECOGNIZED`` / ``FITTED`` / ``FACETED_EXACT`` and ``max_deviation_mm``) and warnings."""

    kind: str
    bodies: tuple[str, ...]
    media: tuple[str, ...]
    optical_model: dict[str, Any]
    pose_in_cad: dict[str, list[float]]
    surfaces: list[dict[str, Any]]
    accuracy: dict[str, Any]
    warnings: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "bodies": list(self.bodies), "media": list(self.media),
                "model_id": self.optical_model["model_id"], "pose_in_cad": self.pose_in_cad,
                "surfaces": self.surfaces, "accuracy": self.accuracy, "warnings": self.warnings}


# ---------------------------------------------------------------------------------------------------------- recognition

def _same_surface(a: Surface, b: Surface, tol: float) -> bool:
    """Whether two analytic surfaces are one (free-form surfaces never compare equal)."""
    if a.kind != b.kind or a.kind == "other":
        return False
    tol += a.deviation_mm + b.deviation_mm
    if a.kind == "sphere":
        return abs((a.radius or 0.0) - (b.radius or 0.0)) <= tol and _norm(_sub(_at(a), _at(b))) <= tol
    axis = _dir(a)
    if not _parallel(axis, _dir(b)):
        return False
    if a.kind == "plane":
        return abs(_dot(_sub(_at(b), _at(a)), axis)) <= tol
    if a.kind == "cylinder":
        return abs((a.radius or 0.0) - (b.radius or 0.0)) <= tol and _on_line(_at(b), _at(a), axis, tol)
    if a.kind == "cone":
        return (_norm(_sub(_at(a), _at(b))) <= tol
                and abs((a.semi_angle or 0.0) - (b.semi_angle or 0.0)) <= DIRECTION_TOLERANCE_RAD)
    return (abs((a.radius or 0.0) - (b.radius or 0.0)) <= tol and _norm(_sub(_at(a), _at(b))) <= tol
            and abs((a.minor_radius or 0.0) - (b.minor_radius or 0.0)) <= tol)


def _surface_faces(body: Body, face: Face, tol: float) -> tuple[str, ...]:
    """``face`` and the faces connected to it (through shared edges) that lie on the same analytic surface (a CAD face
    split at a seam)."""
    ids = [face.face_id]
    queue = [face]
    while queue:
        current = queue.pop()
        for nid in current.neighbours:
            if nid in ids:
                continue
            try:
                other = body.face(nid)
            except KeyError:
                continue
            if _same_surface(face.surface, other.surface, tol):
                ids.append(nid)
                queue.append(other)
    return tuple(ids)


def _points(body: Body, face_ids: Collection[str] | None = None) -> list[Vec3]:
    return [p for f in body.faces if face_ids is None or f.face_id in face_ids for p in f.boundary]


def _crossings(hits: Sequence[Hit], tol: float) -> list[Hit]:
    """Crossings of a line with a body: the hits by ``t``, one per point (an edge shared by two faces counts once)."""
    out: list[Hit] = []
    for hit in sorted(hits, key=lambda h: h.t):
        if out and hit.t - out[-1].t <= tol:
            continue
        out.append(hit)
    return out


def _light_direction(axis: Vec3, hint: Sequence[float] | None) -> tuple[Vec3, list[dict[str, Any]]]:
    """The light direction along a unit ``axis``: the sign ``hint`` points to, else the canonical sign."""
    canonical = _canonical_sign(axis)
    if hint is None:
        return canonical, []
    h = _unit(hint)
    along = _dot(h, canonical)
    if abs(along) <= DIRECTION_TOLERANCE_RAD:
        return canonical, [{"code": "AXIS_DIRECTION_PERPENDICULAR",
                            "message": "the given axis direction is perpendicular to the optical axis; the light "
                                       "travels along the axis sign whose largest component is positive"}]
    return (canonical if along > 0 else _mul(canonical, -1.0)), []


def _largest(faces: Sequence[Face]) -> list[Face]:
    return sorted(faces, key=lambda f: -f.area_mm2)


def _side_x(body: Body, side_ids: Collection[str], z: Vec3) -> Vec3 | None:
    """The +X of a rectangular outline: the normal of a planar side face (perpendicular to ``z``) closest to the default
    +X, with its canonical sign; ``None`` when the side faces are not all such planes."""
    sides = [body.face(i) for i in side_ids]
    if not sides or any(f.surface.kind != "plane" for f in sides):
        return None
    normals = [_dir(f.surface) for f in sides]
    if not all(_perpendicular(n, z) for n in normals):
        return None
    default = _default_x(z)
    best = max(normals, key=lambda n: abs(_dot(n, default)))
    return _canonical_sign(_unit(_off_line(best, (0.0, 0.0, 0.0), z)))


def _convex_hull(points: Collection[tuple[float, float]]) -> list[tuple[float, float]]:
    """The corners of the convex hull of 2-D points, counter-clockwise (collinear points dropped)."""
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def turn(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    chains: list[list[tuple[float, float]]] = [[], []]
    for chain, run in zip(chains, (pts, pts[::-1])):
        for p in run:
            while len(chain) >= 2 and turn(chain[-2], chain[-1], p) <= 0:
                chain.pop()
            chain.append(p)
    return chains[0][:-1] + chains[1][:-1]


def _outside_all(points: Sequence[tuple[float, float]], ring: Sequence[tuple[float, float]]) -> list[float]:
    """``_outside`` for many points: a point is inside the ring when it lies on the inner side of the edge whose
    angular sector about the ring's mean vertex holds it (convex, counter-clockwise); only points outside are measured
    against every edge."""
    n = len(ring)
    if n < 3:
        return [_outside(p, ring) for p in points]
    cx, cy = sum(x for x, _ in ring) / n, sum(y for _, y in ring) / n
    angles = [math.atan2(y - cy, x - cx) for x, y in ring]
    start = min(range(n), key=lambda i: angles[i])
    order = [(start + i) % n for i in range(n)]
    ordered = [angles[i] for i in order]
    out = []
    for p in points:
        k = order[(bisect.bisect_right(ordered, math.atan2(p[1] - cy, p[0] - cx)) - 1) % n]
        a, b = ring[k], ring[(k + 1) % n]
        inside = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= 0
        out.append(0.0 if inside else _outside(p, ring))
    return out


def _outside(p: tuple[float, float], ring: Sequence[tuple[float, float]]) -> float:
    """How far a point lies outside a convex counter-clockwise ring (0: inside or on it)."""
    n = len(ring)
    if all((ring[(i + 1) % n][0] - ring[i][0]) * (p[1] - ring[i][1])
           - (ring[(i + 1) % n][1] - ring[i][1]) * (p[0] - ring[i][0]) >= 0 for i in range(n)):
        return 0.0
    best = math.inf
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        s = min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / max(dx * dx + dy * dy, 1e-300)))
        best = min(best, math.hypot(p[0] - a[0] - s * dx, p[1] - a[1] - s * dy))
    return best


def _circle(ring: Sequence[tuple[float, float]], tol: float) -> tuple[float, float, float] | None:
    """The circle (centre x, y and radius) the hull ``ring`` is, within ``tol``: its corners on the least-squares
    circle and no gap between them wider than a chord ``tol`` from the arc; ``None`` when it is no circle."""
    if len(ring) < 8:
        return None
    sums = [[0.0] * 3 for _ in range(3)]
    rhs = [0.0] * 3
    for x, y in ring:  # x^2 + y^2 = 2 a x + 2 b y + c
        row = (2 * x, 2 * y, 1.0)
        for i in range(3):
            rhs[i] += row[i] * (x * x + y * y)
            for j in range(3):
                sums[i][j] += row[i] * row[j]
    solved = _solve(sums, rhs)
    if solved is None:
        return None
    a, b, c = solved
    radius = math.sqrt(max(c + a * a + b * b, 0.0))
    if max(abs(math.hypot(x - a, y - b) - radius) for x, y in ring) > tol:
        return None
    angles = sorted(math.atan2(y - b, x - a) for x, y in ring)
    gap = max([q - p for p, q in zip(angles, angles[1:])] + [angles[0] + 2 * math.pi - angles[-1]])
    if gap >= math.pi or radius * (1 - math.cos(gap / 2)) > tol:
        return None
    return a, b, radius


def _side_share(ring: Sequence[tuple[float, float]], k: int, at: float, tol: float) -> float:
    """The share of side ``k`` of the box of ``ring`` (0: x = min, 1: x = max, 2: y = min, 3: y = max; ``at`` its
    coordinate) that the ring runs along within ``tol``."""
    on = [p[1 - k // 2] for p in ring if abs(p[k // 2] - at) <= tol]
    across = [p[1 - k // 2] for p in ring]
    length = max(across) - min(across)
    return (max(on) - min(on)) / length if len(on) >= 2 and length > 0 else 0.0


def _corner_cut(ring: Sequence[tuple[float, float]], box: tuple[float, float, float, float], tol: float) -> bool:
    """Whether the convex ``ring`` is its ``box`` (x min, x max, y min, y max) with only its corners cut: every edge runs
    along a side within ``tol`` or lies in one corner square of side ``OUTLINE_CORNER`` times the smaller half width
    (the corners ``_outline_gap`` takes as protective bevels and rounds)."""
    c = OUTLINE_CORNER * min(box[1] - box[0], box[3] - box[2]) / 2

    def square(p: tuple[float, float]) -> tuple[int, int] | None:
        sx = 1 if p[0] >= box[1] - c - tol else (-1 if p[0] <= box[0] + c + tol else 0)
        sy = 1 if p[1] >= box[3] - c - tol else (-1 if p[1] <= box[2] + c + tol else 0)
        return (sx, sy) if sx and sy else None

    def along(a: tuple[float, float], b: tuple[float, float]) -> bool:
        return any(abs(a[k // 2] - box[k]) <= tol and abs(b[k // 2] - box[k]) <= tol for k in range(4))

    edges = zip(ring, list(ring[1:]) + list(ring[:1]))
    return len(ring) >= 4 and all(along(a, b) or (square(a) is not None and square(a) == square(b)) for a, b in edges)


def _outline(body: Body, frame: _Frame, side: Collection[str], tol: float
             ) -> tuple[str, tuple[float, float], tuple[dict[str, Any], ...], tuple[tuple[float, float], ...] | None] | str:
    """The outline of an element seen along its light (``frame``'s Z), from the body itself rather than from the kind
    of its side faces (a rim in a translated file is a B-spline): the convex hull of every face's boundary points in the
    frame's XY plane (a notch or other concave cut in the rim is filled, as the bounding box filled it; a silhouette
    inside a face, such as a barrel rim's widest circle, is not seen) is ``ROUND`` when it is a circle about the axis, ``RECTANGULAR`` when it is a rectangle along the
    frame's X and Y (the element outline holds the body, as an off-centre rectangle does already; with its corners
    chamfered or rounded, each side straight over ``RECTANGLE_SIDE_SHARE`` of its length or every cut within a corner
    square of ``_corner_cut``, noted); a circle off the axis
    by at most ``EDGE_DECENTRE_LIMIT`` of its reach, or another hull that a round or rectangular outline about the
    axis holds reaching at most that much past it, is that outline with a note; otherwise why no outline is (a
    string: the Engine's outlines are a circle or a rectangle centred on the axis). The outline is measured on the
    non-optical faces ``side`` (the rim: a translated file's optical faces end on curves that may pass the rim by the
    edges' stated tolerance) unless the optical faces reach past them by more than the tolerance; with the shape it
    returns its half widths (a circle's radius twice), its notes and, with a note, the hull the outline approximates."""
    def flat(ids: Collection[str] | None) -> list[tuple[float, float]]:
        return [(q[0], q[1]) for q in (frame.local(p) for p in _points(body, ids))]

    every = _convex_hull(flat(None))
    t = max(tol, OUTLINE_RELATIVE_TOLERANCE * max(math.hypot(x, y) for x, y in every))
    rim = _convex_hull(flat(side)) if side else []
    ring = rim if len(rim) >= 3 and max(_outside_all(every, rim)) <= t else every
    reach = max(math.hypot(x, y) for x, y in ring)
    limit = EDGE_DECENTRE_LIMIT * reach
    circle = _circle(ring, t)
    if circle is not None:
        off = math.hypot(circle[0], circle[1])
        if off <= t:
            return "ROUND", (reach, reach), (), None
        if off > limit:
            return (f"the round rim (radius {circle[2]:.6g} mm) is centred {off:.6g} mm off the optical axis (more "
                    f"than {EDGE_DECENTRE_LIMIT:g} of its reach), but an element's outline is centred on its axis: the "
                    "decentred aperture is not modelled")
        note = {"code": "OUTLINE_NOT_CENTRED",
                "message": f"the round rim (radius {circle[2]:.6g} mm) is off the optical axis by {off:.6g} mm; the "
                           "model's round outline is centred on the axis and holds the body"}
        return "ROUND", (reach, reach), (note,), tuple(ring)
    xs, ys = [x for x, _ in ring], [y for _, y in ring]
    box = (min(xs), max(xs), min(ys), max(ys))
    half = (max(-box[0], box[1]), max(-box[2], box[3]))
    on_sides = all(min(abs(x - box[0]), abs(x - box[1]), abs(y - box[2]), abs(y - box[3])) <= t for x, y in ring)
    corners = all(any(abs(x - cx) <= t and abs(y - cy) <= t for x, y in ring) for cx in box[:2] for cy in box[2:])
    if on_sides and corners:
        return "RECTANGULAR", half, (), None
    corner = max(_outside_all([(sx * half[0], sy * half[1]) for sx in (-1, 1) for sy in (-1, 1)], ring))
    if all(_side_share(ring, k, box[k], t) >= RECTANGLE_SIDE_SHARE for k in range(4)) or _corner_cut(ring, box, t):
        note = {"code": "OUTLINE_APPROXIMATED",
                "message": f"the rectangular outline's corners are chamfered or rounded; the model's rectangle holds "
                           f"the body, reaching up to {corner:.6g} mm past it at a corner"}
        return "RECTANGULAR", half, (note,), tuple(ring)
    excess = {"ROUND": max(_outside_all([(reach * math.cos(k * math.pi / 180), reach * math.sin(k * math.pi / 180))
                                         for k in range(360)], ring)),
              "RECTANGULAR": corner}
    shape = min(excess, key=lambda k: excess[k])
    if excess[shape] > limit:
        return (f"seen along the light the body is neither a circle nor a rectangle about the axis, and a round or "
                f"rectangular outline holding it reaches {excess[shape]:.6g} mm past it (more than "
                f"{EDGE_DECENTRE_LIMIT:g} of its reach): its outline is not modelled")
    note = {"code": "OUTLINE_APPROXIMATED",
            "message": f"seen along the light the body is neither a circle nor a rectangle about the axis; the model's "
                       f"{shape.lower()} outline holds it, reaching up to {excess[shape]:.6g} mm past it"}
    return shape, (reach, reach) if shape == "ROUND" else half, (note,), tuple(ring)


def recognize(body: Body, geometry: Geometry, *, axis_direction: Sequence[float] | None = None
              ) -> Candidate | Unrecognized:
    """What optic ``body``'s geometry is (``Candidate``), or why it is none (``Unrecognized``). ``axis_direction``
    (CAD frame) chooses the light direction along the optical axis it is not perpendicular to."""
    if body.kind == "MESH":
        return Unrecognized(body.body_id, "OPTIC_NOT_ANALYTIC",
                            "a triangle mesh has no analytic faces; an optic needs a STEP or IGES solid")
    if body.kind == "OPEN_SHELL" or not body.faces:
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED", "an open shell has no inside, so it bounds no glass")
    if len(body.faces) >= 4 and all(f.surface.kind == "plane" for f in body.faces):
        return _polyhedron(body)
    kinds = {f.surface.kind for f in body.faces}
    if "torus" in kinds and not kinds & {"cylinder", "cone"}:
        # a torus is the body's only surface of revolution: its axis may run across the light (a toroidal lens with a
        # rectangular outline), so it must not first fix a rotational axis through the side faces
        early = _toroidal(body, geometry, axis_direction)
        if isinstance(early, Candidate):
            return early
    rotational = _rotational(body, geometry, axis_direction)
    if isinstance(rotational, Candidate) and rotational.kind != "WINDOW":
        return rotational
    # A plano-cylindrical lens also reads as a window between its end faces along its cylinder's axis: its curved face
    # makes it the cylindrical lens.
    cylindrical = _cylindrical(body, geometry, axis_direction)
    if isinstance(cylindrical, Candidate):
        return cylindrical
    if isinstance(cylindrical, Unrecognized) and "optical_faces" in cylindrical.details:
        return cylindrical  # a cylindrical lens whose outline is not modelled: not the window along its cylinder's axis
    if isinstance(rotational, Candidate):
        return rotational
    toroidal = _toroidal(body, geometry, axis_direction)
    if toroidal is not None:
        return toroidal
    return cylindrical if cylindrical is not None else rotational


def _polyhedron(body: Body) -> Candidate:
    surfaces = tuple(OpticalSurface((f.face_id,), f.surface, f.sample_point, f.sample_normal, "plane",
                                    deviation_mm=f.surface.deviation_mm) for f in body.faces)
    return Candidate(body.body_id, "PRISM", body.centroid, (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), surfaces, (), "POLYHEDRON")


@dataclass(frozen=True)
class _Axis:
    """A line tried as a body's optical axis: a point, the unit direction, what fixed it, and the edge faces parallel to
    it but off it (face id, distance in mm)."""

    origin: Vec3
    direction: Vec3
    what: str
    decentred: tuple[tuple[str, float], ...] = ()


def _axis_offset(face: Face, origin: Vec3, axis: Vec3, tol: float) -> float | None:
    """How far a sphere's centre or a revolved face's axis lies off a line (``0.0``: on it, within the face's
    tolerances); ``None`` for a revolved face whose axis is not parallel to the line."""
    length, direction = _face_tolerances(face, tol)
    s = face.surface
    if s.kind in _REVOLVED and not _parallel(_dir(s), axis, direction):
        return None
    off = _norm(_off_line(_at(s), origin, axis))
    return 0.0 if off <= length else off


def _axis_lines(body: Body, tol: float) -> list[_Axis] | Unrecognized:
    """The optical axes to try, at most ``AXIS_CANDIDATES``: lines on which every sphere centre and every revolved
    face's axis lies, except edge faces (surfaces of revolution) parallel to the line within ``EDGE_DECENTRE_LIMIT`` of
    the body's reach. Lines come from the optical faces before the edge: two sphere centres, a sphere centre and the
    normal of the largest plane, then cone, torus and cylinder axes, larger faces first. When no line qualifies: why
    the edge's axis (the largest cylinder's, else the first line's) does not."""
    revolved = [f for f in body.faces if f.surface.kind in _REVOLVED]
    spheres = [f for f in body.faces if f.surface.kind == "sphere"]
    planes = _largest([f for f in body.faces if f.surface.kind == "plane"])
    sources: list[tuple[Vec3, Vec3, str]] = []
    if spheres:
        c0 = _at(spheres[0].surface)
        for other in spheres[1:]:
            if _norm(_sub(_at(other.surface), c0)) > tol:
                sources.append((c0, _unit(_sub(_at(other.surface), c0)),
                                f"the line through the centres of faces {spheres[0].face_id} and {other.face_id}"))
        if planes:
            sources.append((c0, _dir(planes[0].surface),
                            f"the normal of face {planes[0].face_id} through the centre of face {spheres[0].face_id}"))
    rank = {"cone": 0, "torus": 1, "cylinder": 2}
    ranked = sorted(revolved, key=lambda f: (rank[f.surface.kind], -f.area_mm2))
    sources += [(_at(f.surface), _dir(f.surface), f"the axis of {f.surface.kind} face {f.face_id}") for f in ranked]
    if not sources:
        free = [f.face_id for f in body.faces if f.surface.kind == "other"]
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                            "no optical axis: the body has no surface of revolution and no sphere whose axis is fixed by "
                            "another face" + (f" (faces {', '.join(free[:_MAX_LISTED_FACES])} are free-form: no analytic "
                                              "surface lies under them)" if free else ""), faces=free[:_MAX_LISTED_FACES])
    edge = next((f for f in ranked if f.surface.kind == "cylinder"), None)
    primary = sources[len(sources) - len(ranked) + ranked.index(edge)] if edge is not None else sources[0]
    points = _points(body)
    lines: list[_Axis] = []
    tried: list[tuple[Vec3, Vec3, list[str]]] = []
    for origin, axis, what in sources:
        if any(_parallel(axis, a) and _on_line(origin, o, a, tol) for o, a, _ in tried):
            continue
        reach = max((_norm(_off_line(p, origin, axis)) for p in points), default=0.0)
        bad: list[str] = []
        decentred: list[tuple[str, float]] = []
        for f in revolved + spheres:
            off = _axis_offset(f, origin, axis, tol)
            if off is None or (off and (f.surface.kind == "sphere" or off > EDGE_DECENTRE_LIMIT * reach)):
                bad.append(f.face_id)
            elif off:
                decentred.append((f.face_id, off))
        tried.append((origin, axis, bad))
        if not bad:
            lines.append(_Axis(origin, axis, what, tuple(decentred)))
            if len(lines) == AXIS_CANDIDATES:
                break
    if lines:
        return lines
    origin, axis, what = primary
    bad = next(b for o, a, b in tried if _parallel(axis, a) and _on_line(origin, o, a, tol))
    return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                        f"faces {', '.join(bad)} are not coaxial with {what}: not a rotational optic", faces=bad)


def _rotational(body: Body, geometry: Geometry, hint: Sequence[float] | None) -> Candidate | Unrecognized:
    """A rotational element about the first axis line that makes one, or why the first line does not."""
    tol = _tolerance(body)
    lines = _axis_lines(body, tol)
    if isinstance(lines, Unrecognized):
        return lines
    first: Unrecognized | None = None
    for line in lines:
        result = _rotational_about(body, geometry, hint, line, tol)
        if isinstance(result, Candidate):
            return result
        first = first or result
    assert first is not None
    return first


def _rotational_about(body: Body, geometry: Geometry, hint: Sequence[float] | None, line: _Axis, tol: float
                      ) -> Candidate | Unrecognized:
    origin, axis = line.origin, line.direction
    for f in body.faces:
        s = f.surface
        length, direction = _face_tolerances(f, tol)
        if (s.kind == "plane" and _perpendicular(_dir(s), axis, direction)
                and abs(_dot(_sub(origin, _at(s)), _dir(s))) <= length):
            return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                                f"plane face {f.face_id} contains the optical axis: not a rotational optic",
                                faces=[f.face_id])
    z, notes = _light_direction(axis, hint)
    start = _add(origin, _mul(axis, _dot(_sub(body.centroid, origin), axis)))
    crossings = _crossings(geometry.pierce(body, start, z), tol)
    faces_crossed = [h.face_id for h in crossings]
    if len(crossings) != 2:
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                            f"the optical axis crosses the body at {len(crossings)} points (faces "
                            f"{', '.join(faces_crossed) or 'none'}); a single optic has exactly two optical faces",
                            faces=faces_crossed)
    enter, leave = crossings
    if _dot(enter.normal, z) >= 0 or _dot(leave.normal, z) <= 0:
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                            "the optical axis does not enter and leave the body through its two crossings",
                            faces=faces_crossed)
    surfaces: list[OpticalSurface] = []
    for hit in crossings:
        face = body.face(hit.face_id)
        group = _surface_faces(body, face, tol) if face.surface.kind != "other" else \
            _free_form_faces(body, face, hit.point, tol)
        if surfaces and hit.face_id in surfaces[0].face_ids:
            return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                                f"the optical axis enters and leaves through one surface (face {hit.face_id})",
                                faces=[hit.face_id])
        surface = _axial_surface(body, face, group, hit, z, line, tol)
        if isinstance(surface, Unrecognized):
            return surface
        surfaces.append(surface)
        notes += surface.notes
    optical = {i for s in surfaces for i in s.face_ids}
    off = [(i, d) for i, d in line.decentred if i not in optical]
    if len(off) < len(line.decentred):
        faces = sorted(i for i, _ in line.decentred if i in optical)
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                            f"optical faces {', '.join(faces)} are not coaxial with {line.what}", faces=faces)
    if off:
        notes.append({"code": "EDGE_DECENTRED",
                      "message": f"edge faces {', '.join(i for i, _ in off)} are off the optical axis by up to "
                                 f"{max(d for _, d in off):.3g} mm; the element's outline is the one about the axis "
                                 "that holds the body", "faces": [i for i, _ in off],
                      "offset_mm": max(d for _, d in off)})
    side = tuple(f.face_id for f in body.faces if f.face_id not in optical)
    rim = any(body.face(i).surface.kind in _REVOLVED for i in side)
    x = None if rim else _side_x(body, side, z)
    outline = "RECTANGULAR" if x is not None else "ROUND"
    profiles = {s.profile for s in surfaces}
    kind = "AXICON" if "cone" in profiles else "WINDOW" if profiles == {"plane"} else "LENS"
    candidate = Candidate(body.body_id, kind, surfaces[0].point, z, x or _default_x(z), tuple(surfaces), side, outline,
                          tuple(notes))
    return _not_spanning(body, geometry, candidate, tol) or candidate


def _not_spanning(body: Body, geometry: Geometry, candidate: Candidate, tol: float) -> Unrecognized | None:
    """Why the two optical surfaces found on a line are not an optic's (``None``: they are): an optic's polished faces
    span it (the larger reaches at least ``OPTICAL_REACH_MIN`` of the body's reach from the axis, across both half
    widths of a rectangle; a chamfer or bevel takes the rest), and light parallel to the axis halfway across the smaller
    one meets the two surfaces only. A screw's ball tip, a pin's end, or a notch in a plate seen along its axis are no
    optics."""
    frame = candidate.frame()
    rectangular = candidate.outline == "RECTANGULAR" or candidate.kind == "CYLINDRICAL_LENS"
    outline = _extent(_points(body), frame, rectangular)
    extents = [_extent(_points(body, s.face_ids), frame, rectangular) for s in candidate.surfaces]
    reach = max(min(e[0] / outline[0], e[1] / outline[1]) for e in extents)
    faces = [s.face_id for s in candidate.surfaces]
    if reach < OPTICAL_REACH_MIN:
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                            f"faces {', '.join(faces)}, on a line through the body, reach {reach:.3g} of the way from "
                            f"it to the body's edge (an optic's polished faces reach at least {OPTICAL_REACH_MIN:g}): a "
                            "stem, tip or hole, not an optic", faces=faces)
    half = (min(e[0] for e in extents) / 2, min(e[1] for e in extents) / 2)
    for dx, dy in ((half[0], 0.0), (-half[0], 0.0), (0.0, half[1]), (0.0, -half[1])):
        start = _add(frame.origin, _add(_mul(frame.x, dx), _mul(frame.y, dy)))
        crossed = [h.face_id for h in _crossings(geometry.pierce(body, start, frame.z), tol)]
        if (len(crossed) != 2 or crossed[0] not in candidate.surfaces[0].face_ids
                or crossed[1] not in candidate.surfaces[1].face_ids):
            return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                                f"light parallel to the line through faces {', '.join(faces)} crosses the body at faces "
                                f"{', '.join(crossed) or 'none'}: not an optic", faces=faces + crossed)
    return None


def _free_form_faces(body: Body, face: Face, vertex: Vec3, tol: float) -> tuple[str, ...]:
    """``face`` and the free-form faces connected to it that meet at ``vertex`` (a free-form optical face split at
    seams through its vertex)."""
    ids = [face.face_id]
    queue = [face]
    while queue:
        for nid in queue.pop().neighbours:
            other = next((f for f in body.faces if f.face_id == nid), None)
            if (other is not None and nid not in ids and other.surface.kind == "other"
                    and any(_norm(_sub(p, vertex)) <= tol for p in other.boundary)):
                ids.append(nid)
                queue.append(other)
    return tuple(ids)


def _axial_surface(body: Body, face: Face, group: tuple[str, ...], hit: Hit, z: Vec3, line: _Axis, tol: float
                   ) -> OpticalSurface | Unrecognized:
    """The optical surface a rotational element's axis crosses at ``hit`` (``z``: the light direction)."""
    s = face.surface
    deviation = max(body.face(i).surface.deviation_mm for i in group)
    if s.kind == "plane":
        if not _parallel(_dir(s), z, _face_tolerances(face, tol)[1]):
            tilt = math.degrees(math.asin(min(1.0, _norm(_cross(_dir(s), z)))))
            return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                                f"plane face {face.face_id} is tilted {tilt:.6g} deg from perpendicular to the optical "
                                "axis (a wedge is not a coaxial optic)", faces=[face.face_id])
        return _axicon_tip(body, group, hit, z, line, tol) or \
            OpticalSurface(group, s, hit.point, hit.normal, "plane", deviation_mm=deviation)
    if s.kind == "sphere" and s.radius:
        return OpticalSurface(group, s, hit.point, hit.normal, "sphere",
                              math.copysign(abs(s.radius), _dot(_sub(_at(s), hit.point), z)), deviation_mm=deviation)
    if s.kind == "cone" and s.semi_angle:
        return _cone_surface(body, face, group, hit.point, hit.normal, z, deviation)
    if s.kind == "torus":
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                            f"torus face {face.face_id} is crossed on its own axis of revolution (major radius "
                            f"{s.radius or 0.0:.6g} mm, minor {s.minor_radius or 0.0:.6g} mm): its point there is a cusp, "
                            "not a vertex; no Engine surface is that torus and it is not fitted", faces=[face.face_id])
    if s.kind == "other":
        return OpticalSurface(group, s, hit.point, hit.normal, "fit", deviation_mm=deviation)
    return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                        f"{s.kind} face {face.face_id} on the optical axis is not a supported optical surface",
                        faces=[face.face_id])


def _cone_surface(body: Body, face: Face, group: tuple[str, ...], point: Vec3, normal: Vec3, z: Vec3,
                  deviation: float, notes: tuple[dict[str, Any], ...] = ()) -> OpticalSurface | Unrecognized:
    """An axicon surface on the cone of ``face`` (apex on the axis) with its vertex at ``point``."""
    s = face.surface
    apex = _at(s)
    far = max(_points(body, group), key=lambda p: _norm(_sub(p, apex)), default=face.sample_point)
    slope = 1.0 / math.tan(s.semi_angle or 0.0)
    if slope >= MAX_LINEAR_SAG_COEFFICIENT:
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                            f"cone face {face.face_id} has a half angle of {math.degrees(s.semi_angle or 0.0):.6g} deg: "
                            f"its axicon slope {slope:.6g} is not below {MAX_LINEAR_SAG_COEFFICIENT:g}",
                            faces=[face.face_id])
    return OpticalSurface(group, s, point, normal, "cone", None, math.copysign(slope, _dot(_sub(far, apex), z)),
                          deviation, notes)


def _axicon_tip(body: Body, group: tuple[str, ...], hit: Hit, z: Vec3, line: _Axis, tol: float
                ) -> OpticalSurface | Unrecognized | None:
    """The axicon surface of a cone cut short of its apex by the flat plane ``group`` the axis crosses (the cone's apex
    on the axis beyond the flat, the flat's radius at most ``AXICON_TIP_LIMIT`` of the cone face's reach): the cone up
    to its apex, its deviation the flat's distance from the apex. ``None`` when the plane is no such tip."""
    flat = _points(body, group)
    tip = max((_norm(_off_line(p, hit.point, z)) for p in flat), default=0.0)
    for nid in sorted({n for i in group for n in body.face(i).neighbours} - set(group)):
        cone = body.face(nid)
        if cone.surface.kind != "cone" or _axis_offset(cone, line.origin, line.direction, tol) != 0.0:
            continue
        apex = _at(cone.surface)
        depth = _dot(_sub(apex, hit.point), hit.normal)
        cone_group = _surface_faces(body, cone, tol)
        reach = max(_norm(_off_line(p, hit.point, z)) for p in _points(body, cone_group))
        if depth <= 0.0 or tip > AXICON_TIP_LIMIT * reach:
            continue
        vertex = _add(line.origin, _mul(line.direction, _dot(_sub(apex, line.origin), line.direction)))
        note = {"code": "AXICON_TIP_AS_APEX",
                "message": f"the axis crosses face {group[0]}, a flat {2 * tip:.3g} mm across at the apex of cone face "
                           f"{nid}; the axicon surface is the cone up to its apex, {depth:.3g} mm beyond the flat",
                "faces": [group[0], nid]}
        deviation = max([depth] + [body.face(i).surface.deviation_mm for i in cone_group + group])
        return _cone_surface(body, cone, cone_group + group, vertex, hit.normal, z, deviation, (note,))
    return None


def _cylindrical(body: Body, geometry: Geometry, hint: Sequence[float] | None) -> Candidate | Unrecognized | None:
    """A cylindrical element, or why the face pairs tried are none (``None``: no pair to try)."""
    tol = _tolerance(body)
    cylinders = _largest([f for f in body.faces if f.surface.kind == "cylinder"])[:CYLINDRICAL_SEARCH_FACES]
    planes = _largest([f for f in body.faces if f.surface.kind == "plane"])[:CYLINDRICAL_SEARCH_FACES]
    tried: list[str] = []
    for c in cylinders:
        a = _dir(c.surface)
        c_origin = _at(c.surface)
        partners = [(p, _dir(p.surface)) for p in planes if _perpendicular(_dir(p.surface), a)]
        for other in cylinders:
            if other is c or not _parallel(_dir(other.surface), a):
                continue
            offset = _off_line(_at(other.surface), c_origin, a)
            if _norm(offset) <= tol:
                offset = _off_line(c.sample_point, c_origin, a)
            if _norm(offset) > tol and not _same_surface(c.surface, other.surface, tol):
                partners.append((other, _unit(offset)))
        along = [_dot(_sub(p, c_origin), a) for p in _points(body)]
        start = _add(c_origin, _mul(a, (min(along) + max(along)) / 2)) if along else c_origin
        for partner, normal in partners:
            tried.append(f"{c.face_id}+{partner.face_id}")
            z, notes = _light_direction(normal, hint)
            crossings = _crossings(geometry.pierce(body, start, z), tol)
            if len(crossings) != 2:
                continue
            c_group = _surface_faces(body, c, tol)
            p_group = _surface_faces(body, partner, tol)
            if {crossings[0].face_id in c_group, crossings[1].face_id in c_group} != {True, False}:
                continue
            if not any(h.face_id in p_group for h in crossings):
                continue
            if _dot(crossings[0].normal, z) >= 0 or _dot(crossings[1].normal, z) <= 0:
                continue
            surfaces = []
            for hit in crossings:
                face, group = (c, c_group) if hit.face_id in c_group else (partner, p_group)
                deviation = max(body.face(i).surface.deviation_mm for i in group)
                radius = None
                profile = "plane"
                if face.surface.kind == "cylinder":
                    profile = "cylinder"
                    radius = math.copysign(abs(face.surface.radius or 0.0), _dot(_sub(_at(face.surface), hit.point), z))
                surfaces.append(OpticalSurface(group, face.surface, hit.point, hit.normal, profile, radius,
                                               deviation_mm=deviation))
            optical = {i for s in surfaces for i in s.face_ids}
            side = tuple(f.face_id for f in body.faces if f.face_id not in optical)
            x = _canonical_sign(a)
            outline = _outline(body, _Frame(surfaces[0].point, x, z), side, tol)
            shape, size, more, ring = ("RECTANGULAR", None, (), None) if isinstance(outline, str) else outline
            candidate = Candidate(body.body_id, "CYLINDRICAL_LENS", surfaces[0].point, z, x, tuple(surfaces), side,
                                  shape, tuple(notes) + more, size, ring)
            if _not_spanning(body, geometry, candidate, tol) is None:
                if isinstance(outline, str):
                    return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED", f"cylindrical lens: {outline}",
                                        faces=list(side), optical_faces=sorted(optical))
                return candidate
    if not tried:
        return None
    return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                        "no line perpendicular to a cylinder face crosses the body through that face and one plane or "
                        "parallel cylinder face: not a cylindrical lens", pairs=tried)


# ---------------------------------------------------------------------------------------------------------------- toroids

#: Torus surfaces (largest first) tried as a toroidal element's optical face.
TOROID_SEARCH_SURFACES = 4
#: Meridian samples per azimuth (eight azimuths) checking a torus face against the Engine toroid.
TOROID_CHECK_SAMPLES = 12
#: An ``axis_direction`` selects the one of several toroid axes within this angle of it (rad).
AXIS_HINT_TOLERANCE_RAD = 0.02
#: A torus face is a blend, not an optical surface, where its normal comes within this angle of a neighbouring face's
#: normal on their common edge (a fillet is tangent to the faces it joins) or of perpendicular to the light (the face
#: turns parallel to the light: a rounded edge) (rad).
BLEND_ANGLE_RAD = 0.01


def toroid_sag(radius_y: float, rotation: float, x: float, y: float, slack: float = 0.0) -> float | None:
    """The Engine's ``TOROIDAL`` sag (no conic, no ``y_terms``) at local ``(x, y)``: the circle ``z_y`` of radius
    ``radius_y`` in the YZ plane rotated about the axis parallel to Y through ``z = rotation``; ``None`` where the Engine
    leaves it undefined (``slack``: how far past the domain edge a point is still taken to lie on it, mm)."""
    c = 1.0 / radius_y
    arg_y = 1.0 - c * c * y * y
    if arg_y < 0.0:
        if abs(y) - abs(radius_y) > slack:
            return None
        arg_y = 0.0
    z_y = c * y * y / (1.0 + math.sqrt(arg_y))
    distance = rotation - z_y
    if distance * rotation <= 0.0:
        return None
    p = 1.0 / distance
    arg = 1.0 - p * p * x * x
    if arg < 0.0:
        if abs(x) - abs(distance) > slack:
            return None
        arg = 0.0
    return z_y + p * x * x / (1.0 + math.sqrt(arg))


@dataclass(frozen=True)
class _Toroid:
    """A torus face group reduced to the Engine toroid at ``vertex``: frame axes, signed radii and the largest distance
    of the checked face points from the reduced surface."""

    group: tuple[str, ...]
    vertex: Vec3
    x: Vec3
    z: Vec3
    radius_y: float
    rotation: float
    deviation: float


def _surface_normal(s: Surface, p: Vec3) -> tuple[Vec3, float] | None:
    """The unit normal (either sign) of the analytic surface ``s`` at its point nearest ``p`` and the distance of ``p``
    from ``s`` (``None``: a free-form surface, or ``p`` on an axis where the normal is not defined)."""
    if s.kind == "plane":
        return _dir(s), abs(_dot(_sub(p, _at(s)), _dir(s)))
    if s.kind == "sphere":
        v = _sub(p, _at(s))
        return (_unit(v), abs(_norm(v) - abs(s.radius or 0.0))) if _norm(v) > 0.0 else None
    if s.kind not in ("cylinder", "cone", "torus"):
        return None
    radial = _off_line(p, _at(s), _dir(s))
    r = _norm(radial)
    if r == 0.0:
        return None
    e = _mul(radial, 1.0 / r)
    if s.kind == "cylinder":
        return e, abs(r - (s.radius or 0.0))
    h = _dot(_sub(p, _at(s)), _dir(s))
    if s.kind == "cone":
        a = s.semi_angle or 0.0
        return _add(_mul(_dir(s), -math.sin(a)), _mul(e, math.cos(a))), abs(r * math.cos(a) - h * math.sin(a))
    major, minor = s.radius or 0.0, s.minor_radius or 0.0
    core = min((_add(_at(s), _mul(e, major)), _add(_at(s), _mul(e, -major))),
               key=lambda c: abs(_norm(_sub(p, c)) - minor))
    v = _sub(p, core)
    return (_unit(v), abs(_norm(v) - minor)) if _norm(v) > 0.0 else None


def _tangent_blend(body: Body, group: Collection[str], s: Surface, tol: float) -> bool:
    """Whether the torus face ``group`` is tangent to a neighbouring face along their common edge (checked at its
    boundary points): a blend such as a fillet."""
    limit = math.sin(BLEND_ANGLE_RAD)
    points = _points(body, group)
    normals = [_surface_normal(s, p) for p in points]
    neighbours = {i for g in group for i in body.face(g).neighbours if i not in group}
    for i in sorted(neighbours):
        try:
            other = body.face(i).surface
        except KeyError:
            continue
        for p, n in zip(points, normals):
            m = _surface_normal(other, p)
            if n is not None and m is not None and m[1] <= tol and _norm(_cross(n[0], m[0])) <= limit:
                return True
    return False


def _toroid_lines(body: Body, group: Collection[str], s: Surface, tol: float) -> list[tuple[Vec3, str]]:
    """Directions of the lines through the torus centre perpendicular to its axis that another face of ``body`` fixes: a
    rim cylinder on the line, a plane perpendicular to it, a sphere centre or a parallel torus's centre on it."""
    centre, axis = _at(s), _dir(s)
    found: list[tuple[Vec3, str]] = []
    for f in body.faces:
        o = f.surface
        if f.face_id in group or o.kind not in ("plane", "cylinder", "sphere", "torus"):
            continue
        direction: Vec3 | None = None
        if o.kind == "plane" and _perpendicular(_dir(o), axis):
            direction = _dir(o)
        elif o.kind == "cylinder" and _perpendicular(_dir(o), axis) and _on_line(centre, _at(o), _dir(o), tol):
            direction = _dir(o)
        elif o.kind in ("sphere", "torus") and not _same_surface(o, s, tol):
            offset = _sub(_at(o), centre)
            if (o.kind == "sphere" or _parallel(_dir(o), axis)) and _norm(offset) > tol \
                    and abs(_dot(offset, axis)) <= tol:
                direction = _unit(_off_line(_at(o), centre, axis))
        if direction is not None and not any(_parallel(direction, d) for d, _ in found):
            found.append((_canonical_sign(direction), f"{o.kind} face {f.face_id}"))
    return found


def _reduce_toroid(body: Body, geometry: Geometry, group: tuple[str, ...], hit: Hit, z: Vec3, tol: float
                   ) -> _Toroid | str | None:
    """The torus face ``group`` reduced to the Engine toroid at the axis crossing ``hit`` (``z``: the element's +Z), or
    why it is none: ``None`` when the face is a blend such as a fillet (tangent to a neighbour, or met by the axis only
    on its edge: no optical surface), else a message (off the Engine branch, or turning parallel to the light)."""
    s = body.face(group[0]).surface
    centre, axis = _at(s), _dir(s)
    major, minor = s.radius or 0.0, s.minor_radius or 0.0
    vertex = hit.point
    out = _off_line(vertex, centre, axis)
    if _norm(out) <= tol:
        return f"the optical axis meets torus face {hit.face_id} on the torus axis, where the torus has no vertex"
    u = _unit(out)
    meridian = min((_add(centre, _mul(u, major)), _add(centre, _mul(u, -major))),
                   key=lambda m: abs(_norm(_sub(vertex, m)) - minor))
    y = _canonical_sign(axis)
    x = _unit(_cross(y, z))
    frame = _Frame(vertex, x, z)
    radius_y, rotation = _dot(_sub(meridian, vertex), z), _dot(_sub(centre, vertex), z)
    if _tangent_blend(body, group, s, tol):
        return None
    points = _points(body, group)
    reach = max((math.hypot(*frame.local(p)[:2]) for p in points), default=0.0)
    probe = max(0.01 * reach, 10.0 * tol)
    for toward in (x, _mul(x, -1.0), frame.y, _mul(frame.y, -1.0)):
        if all(geometry.meridian(body, i, vertex, z, toward, [probe])[0] is None for i in group):
            return None
    radii = [reach * (k + 1) / TOROID_CHECK_SAMPLES for k in range(TOROID_CHECK_SAMPLES)]
    samples = [frame.local(p) for p in points]
    for k in range(8):
        toward = _unit(_add(_mul(x, math.cos(k * math.pi / 4)), _mul(frame.y, math.sin(k * math.pi / 4))))
        for i in group:
            for r, h in zip(radii, geometry.meridian(body, i, vertex, z, toward, radii)):
                if h is not None:
                    samples.append((r * _dot(toward, x), r * _dot(toward, frame.y), h))
    worst, where = 0.0, None
    for px, py, pz in samples:
        sag = toroid_sag(radius_y, rotation, px, py, tol)
        # the distance from the surface: the sag difference along the normal (a steep face is not ill-conditioned)
        normal = _surface_normal(s, _add(vertex, _add(_mul(x, px), _add(_mul(frame.y, py), _mul(z, pz)))))
        miss = math.inf if sag is None else abs(sag - pz) * (abs(_dot(normal[0], z)) if normal else 1.0)
        if miss > worst:
            worst, where = miss, (px, py, pz)
    if worst > tol:
        assert where is not None
        return (f"torus face {hit.face_id} (meridian radius {radius_y:.6g} mm, radius of rotation {rotation:.6g} mm about "
                f"the vertex) is not one branch of the Engine's toroid over the face: its point at local ({where[0]:.6g}, "
                f"{where[1]:.6g}, {where[2]:.6g}) mm lies " + ("past the toroid's edge (beyond an equator of the tube)"
                                                               if math.isinf(worst) else f"{worst:.3g} mm off it"))
    steep = next((p for p in points if abs(_dot((_surface_normal(s, p) or (z, 0.0))[0], z))
                  <= math.sin(BLEND_ANGLE_RAD)), None)
    if steep is not None:
        local = frame.local(steep)
        return (f"torus face {hit.face_id} turns parallel to the light at its edge (local ({local[0]:.6g}, "
                f"{local[1]:.6g}) mm, where its normal is perpendicular to the optical axis): a rounded edge, not an "
                "optical surface")
    return _Toroid(group, vertex, x, z, radius_y, rotation, max(worst, max(body.face(i).surface.deviation_mm
                                                                               for i in group)))


def _toroid_outline(body: Body, side: Collection[str], toroid: _Toroid, tol: float) -> tuple[str | None, str]:
    """The outline of a toroidal element from its non-optical faces ``side``: ``ROUND`` with a rim on the optical axis
    (a coaxial cylinder or cone) or without side planes along the light, ``RECTANGULAR`` when those planes lie along the
    toroid's local X / Y (chamfers and corner rounds aside); ``(None, why)`` when they turn against its axes or a round
    rim is off the vertex line (the Engine centres the outline on the vertex)."""
    faces = [body.face(i) for i in side]
    rims = [f for f in faces if f.surface.kind in ("cylinder", "cone") and _parallel(_dir(f.surface), toroid.z)]
    if any(_on_line(_at(f.surface), toroid.vertex, toroid.z, tol) for f in rims):
        return "ROUND", ""
    normals = [_dir(f.surface) for f in faces if f.surface.kind == "plane" and _perpendicular(_dir(f.surface), toroid.z)]
    if normals:
        y = _cross(toroid.z, toroid.x)
        if all(_parallel(n, toroid.x) or _parallel(n, y) for n in normals):
            return "RECTANGULAR", ""
        return None, "its rectangular sides are turned against the torus axis: the toroid's frame holds no rectangle of them"
    if rims:
        d = _sub(_at(rims[0].surface), toroid.vertex)
        off = _norm(_sub(d, _mul(toroid.z, _dot(d, toroid.z))))
        return None, (f"its round rim (face {rims[0].face_id}) is centred {off:.6g} mm off the toroid's vertex line, but a "
                      "toroidal element's outline is centred on its vertex: an off-axis toroidal aperture is not modelled")
    return "ROUND", ""


def _toroid_undefined(body: Body, surface: OpticalSurface, toroid: _Toroid, rectangular: bool) -> str | None:
    """Where the toroid of ``surface`` is undefined on the edge of its face's clear aperture (the Engine refuses such a
    surface), else ``None``."""
    frame = _Frame(toroid.vertex, toroid.x, toroid.z)
    hx, hy = _extent(_points(body, surface.face_ids), frame, rectangular)
    ring = [(hx * i, hy * j) for i in (-1, 0, 1) for j in (-1, 0, 1)] if rectangular else \
        [(hx * math.cos(k * math.pi / 16), hx * math.sin(k * math.pi / 16)) for k in range(32)]
    for px, py in ring:
        if toroid_sag(toroid.radius_y, toroid.rotation, px, py) is None:
            return (f"the toroid of face {surface.face_id} is undefined at local ({px:.6g}, {py:.6g}) mm on the edge of "
                    "its clear aperture: not a toroidal optical surface")
    return None


def _pick_line(options: list[Any], hint: Sequence[float] | None, direction: Any) -> list[Any]:
    """The one option whose line is within ``AXIS_HINT_TOLERANCE_RAD`` of the ``hint`` (all options without a hint)."""
    if hint is None or len(options) < 2:
        return options
    h = _unit(hint)
    near = [o for o in options if _norm(_cross(direction(o), h)) <= math.sin(AXIS_HINT_TOLERANCE_RAD)]
    return near or options


def _toroidal(body: Body, geometry: Geometry, hint: Sequence[float] | None) -> Candidate | Unrecognized | None:
    """A toroidal lens, why the body's torus faces make none, or ``None`` when no torus face is crossed inside it by a
    line another face fixes (the body is no toroidal optic: its tori are blends or absent)."""
    tol = _tolerance(body)
    groups: list[tuple[str, ...]] = []
    for f in _largest([f for f in body.faces if f.surface.kind == "torus"]):
        if not any(f.face_id in g for g in groups):
            groups.append(_surface_faces(body, f, tol))
    found: dict[frozenset[str], Candidate] = {}
    refusals: list[Unrecognized] = []
    for group in groups[:TOROID_SEARCH_SURFACES]:
        s = body.face(group[0]).surface
        for d, what in _toroid_lines(body, group, s, tol):
            z, notes = _light_direction(d, hint)
            crossings = _crossings(geometry.pierce(body, _at(s), z), tol)
            if len(crossings) != 2 or not any(h.face_id in group for h in crossings):
                continue
            if _dot(crossings[0].normal, z) >= 0 or _dot(crossings[1].normal, z) <= 0:
                continue
            result = _toroidal_lens(body, geometry, group, crossings, z, tol, what, notes)
            if isinstance(result, Unrecognized):
                refusals.append(result)
            elif result is not None:
                found.setdefault(frozenset(i for o in result.surfaces for i in o.face_ids), result)
    options = _pick_line(list(found.values()), hint, lambda c: c.z_axis)
    if len(options) == 1:
        return options[0]
    if options:
        lines = "; ".join(f"along {tuple(round(v, 6) for v in c.z_axis)} through faces "
                          f"{', '.join(o.face_id for o in c.surfaces)}" for c in options)
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                            f"the toroidal optical axis is ambiguous: {len(options)} lines through the torus centre make "
                            f"a toroidal lens ({lines}); give --axis-direction along one of them",
                            faces=sorted({o.face_id for c in options for o in c.surfaces}))
    return refusals[0] if refusals else None


def _toroidal_lens(body: Body, geometry: Geometry, group: tuple[str, ...], crossings: list[Hit], z: Vec3, tol: float,
                   what: str, notes: list[dict[str, Any]]) -> Candidate | Unrecognized | None:
    """The toroidal lens whose optical axis (light direction ``z``) crosses ``body`` at ``crossings``, one of them on the
    torus face ``group``."""
    s = body.face(group[0]).surface
    torus_hit = next(h for h in crossings if h.face_id in group)
    other_hit = next(h for h in crossings if h is not torus_hit)
    toroid = _reduce_toroid(body, geometry, group, torus_hit, z, tol)
    if toroid is None:
        return None
    if isinstance(toroid, str):
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED", toroid, faces=list(group))
    surfaces: dict[str, OpticalSurface] = {torus_hit.face_id: OpticalSurface(
        group, s, torus_hit.point, torus_hit.normal, "torus", toroid.rotation, deviation_mm=toroid.deviation,
        radius_y_mm=toroid.radius_y)}
    face = body.face(other_hit.face_id)
    o = face.surface
    other = _surface_faces(body, face, tol)
    toroids = [(surfaces[torus_hit.face_id], toroid)]
    if o.kind == "plane" and _parallel(_dir(o), z):
        surfaces[other_hit.face_id] = OpticalSurface(other, o, other_hit.point, other_hit.normal, "plane",
                                                     deviation_mm=o.deviation_mm)
    elif o.kind == "sphere" and o.radius and _on_line(_at(o), toroid.vertex, z, tol):
        surfaces[other_hit.face_id] = OpticalSurface(
            other, o, other_hit.point, other_hit.normal, "sphere",
            math.copysign(abs(o.radius), _dot(_sub(_at(o), other_hit.point), z)), deviation_mm=o.deviation_mm)
    elif o.kind == "torus" and _parallel(_dir(o), _dir(s)) and _on_line(_at(o), toroid.vertex, z, tol):
        partner = _reduce_toroid(body, geometry, other, other_hit, z, tol)
        if partner is None:
            return None
        if isinstance(partner, str):
            return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED", partner, faces=list(other))
        surfaces[other_hit.face_id] = OpticalSurface(other, o, other_hit.point, other_hit.normal, "torus",
                                                     partner.rotation, deviation_mm=partner.deviation,
                                                     radius_y_mm=partner.radius_y)
        toroids.append((surfaces[other_hit.face_id], partner))
    else:
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                            f"the toroidal optical axis (fixed by {what}) leaves torus face {torus_hit.face_id} through "
                            f"{o.kind} face {other_hit.face_id}, which is not a plane perpendicular to it, a sphere centred "
                            "on it or a torus with a parallel axis centred on it: not a toroidal lens",
                            faces=[torus_hit.face_id, other_hit.face_id])
    ordered = tuple(surfaces[h.face_id] for h in crossings)
    optical = {i for o_ in ordered for i in o_.face_ids}
    side = tuple(f.face_id for f in body.faces if f.face_id not in optical)
    outline, why = _toroid_outline(body, side, toroid, tol)
    if outline is None:
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED", f"toroidal lens body {body.body_id}: {why}",
                            faces=list(side))
    undefined = next((u for u in (_toroid_undefined(body, os_, t_, outline == "RECTANGULAR") for os_, t_ in toroids)
                      if u is not None), None)
    if undefined is not None:
        return Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED", undefined, faces=list(group))
    return Candidate(body.body_id, "LENS", ordered[0].point, z, toroid.x, ordered, side, outline, tuple(notes))


# ---------------------------------------------------------------------------------------------------- cemented groups

def _cemented(a: Candidate, b: Candidate, tol: float) -> bool:
    """Whether ``b`` follows ``a`` along the light, cemented to it: one axis line, one light direction, ``a``'s last
    optical face and ``b``'s first on one surface, touching, with opposite outward normals."""
    if a.kind not in _SEQUENCE_KINDS or b.kind not in _SEQUENCE_KINDS:
        return False
    if (a.kind == "CYLINDRICAL_LENS") != (b.kind == "CYLINDRICAL_LENS") or a.outline != b.outline:
        return False
    if _dot(a.z_axis, b.z_axis) < 0 or not _parallel(a.z_axis, b.z_axis) or not _parallel(a.x_axis, b.x_axis):
        return False
    if not _on_line(b.origin, a.origin, a.z_axis, tol):
        return False
    back, front = a.surfaces[-1], b.surfaces[0]
    return (_same_surface(back.surface, front.surface, tol) and _norm(_sub(back.point, front.point)) <= tol
            and _dot(back.normal, front.normal) < 0)


def group_cemented(bodies: Sequence[Body], geometry: Geometry, *, axis_direction: Sequence[float] | None = None
                   ) -> list[list[Body]]:
    """``bodies`` partitioned into cemented groups (every body in one group, a lone body in its own), each in light
    order, the groups in the order of their first body in ``bodies``."""
    candidates = {b.body_id: recognize(b, geometry, axis_direction=axis_direction) for b in bodies}
    by_id = {b.body_id: b for b in bodies}
    tol = max((_tolerance(b) for b in bodies), default=LENGTH_TOLERANCE_MM)
    successor: dict[str, str] = {}
    predecessor: dict[str, str] = {}
    for a in bodies:
        ca = candidates[a.body_id]
        if not isinstance(ca, Candidate):
            continue
        for b in bodies:
            cb = candidates[b.body_id]
            if (b is a or not isinstance(cb, Candidate) or b.body_id in predecessor or a.body_id in successor
                    or not _cemented(ca, cb, tol)):
                continue
            successor[a.body_id] = b.body_id
            predecessor[b.body_id] = a.body_id
    groups: list[list[Body]] = []
    placed: set[str] = set()
    for body in bodies:
        if body.body_id in placed:
            continue
        head = body.body_id
        while head in predecessor and predecessor[head] != body.body_id:
            head = predecessor[head]
        chain = [head]
        while chain[-1] in successor and successor[chain[-1]] not in chain:
            chain.append(successor[chain[-1]])
        placed.update(chain)
        groups.append([by_id[i] for i in chain])
    return groups


# ---------------------------------------------------------------------------------------------------------- the build

def build_element(bodies: Sequence[Body], *, role: str, materials: Mapping[str, str], model_id: str,
                  geometry: Geometry, band_nm: tuple[float, float], axis_direction: Sequence[float] | None = None,
                  reflect_face: str | None = None, fit_aspheres: bool = False, mesh: Mesh | None = None,
                  catalog_media: Collection[str] = ()) -> Element:
    """The optical element of ``bodies`` (one body, or a cemented group from ``group_cemented``) as a declared model.

    ``role``: ``auto`` / ``lens`` / ``window`` / ``prism`` (a transmissive optic of the materials ``materials[body_id]``,
    in the medium order of the light) or ``mirror`` (a front-surface mirror on ``reflect_face``, or on the body's only
    sphere face). A prism's ``reflect_face`` is a mirrored face reflecting light inside the glass; ``mesh`` is the
    backend's exact tessellation of a prism's planar faces (CAD frame; without it, a convex prism's faces are
    triangulated from their boundaries). ``band_nm``: the model's valid band (vacuum nm, inside every medium's band);
    ``catalog_media``: the media that are catalog glass copies. Refusals (``wc.WorkflowError``): ``OPTIC_NOT_RECOGNIZED``,
    ``OPTIC_NOT_ANALYTIC``, ``MIRROR_FACE_REQUIRED``, ``FACE_NOT_FOUND``, ``MATERIAL_REQUIRED``."""
    if not bodies:
        raise ValueError("build_element needs at least one body")
    if role == MIRROR_ROLE:
        if len(bodies) != 1:
            raise ValueError("a mirror is one body")
        return _mirror(bodies[0], model_id=model_id, reflect_face=reflect_face, band_nm=band_nm, geometry=geometry,
                       hint=axis_direction)
    if role not in TRANSMISSIVE_ROLES:
        raise ValueError(f"unknown optical role {role!r}")
    candidates: list[Candidate] = []
    for body in bodies:
        candidate = recognize(body, geometry, axis_direction=axis_direction)
        if isinstance(candidate, Unrecognized):
            raise candidate.error()
        candidates.append(candidate)
    missing = [b.body_id for b in bodies if not materials.get(b.body_id)]
    if missing:
        raise wc.WorkflowError("MATERIAL_REQUIRED",
                               f"bodies {', '.join(missing)} are recognized as optics but no material is given: give "
                               "one with --material, or import them with --body B=mirror or --body B=mechanical",
                               bodies=missing)
    warnings = []
    if role in _ROLE_KINDS and len(bodies) == 1 and candidates[0].kind not in _ROLE_KINDS[role]:
        warnings.append({"code": "ROLE_KIND_MISMATCH",
                         "message": f"body {bodies[0].body_id} has role {role} but its geometry is a "
                                    f"{_KIND_NAMES[candidates[0].kind].lower()}; it is modelled as its geometry"})
    if any(c.kind == "PRISM" for c in candidates):
        if len(bodies) != 1:
            raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED", "a polyhedral body is not part of a cemented group",
                                   bodies=[b.body_id for b in bodies])
        element = _prism(bodies[0], candidates[0], model_id=model_id, medium=materials[bodies[0].body_id],
                         band_nm=band_nm, reflect_face=reflect_face, mesh=mesh)
    else:
        if reflect_face is not None:
            raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED",
                                   f"a mirrored face inside a {_KIND_NAMES[candidates[0].kind].lower()} is not modelled: "
                                   "import a front-surface mirror with --body B=mirror",
                                   body=bodies[0].body_id, face=reflect_face)
        element = _sequence(bodies, candidates, model_id=model_id, materials=materials, geometry=geometry,
                            band_nm=band_nm, fit_aspheres=fit_aspheres, catalog_media=catalog_media)
    element.warnings[:0] = warnings
    return element


def _band(band_nm: tuple[float, float]) -> dict[str, str]:
    return {"min_nm": _number(band_nm[0]), "max_nm": _number(band_nm[1]), "status": "DERIVED"}


def _display_name(kind: str, bodies: Sequence[Body]) -> str:
    names = ", ".join(b.name or b.body_id for b in bodies)
    return f"{_KIND_NAMES[kind]} from CAD ({names})"[:200]


@dataclass
class _Row:
    """One surface of a SURFACE_SEQUENCE being built."""

    body_id: str
    surface: OpticalSurface
    vertex_z: float
    extent: tuple[float, float]
    partner: tuple[str, OpticalSurface] | None = None
    fit: AsphereFit | None = None

    @property
    def deviation(self) -> float:
        dev = self.surface.deviation_mm
        if self.partner is not None:
            dev = max(dev, self.partner[1].deviation_mm)
        return max(dev, self.fit.max_mm) if self.fit is not None else dev

    @property
    def basis(self) -> str:
        if self.fit is not None:
            return "FITTED"
        bases = {self.surface.surface.basis} | ({self.partner[1].surface.basis} if self.partner else set())
        return "RECOGNIZED" if "RECOGNIZED" in bases else "ANALYTIC"

    def defined_to(self, outline: tuple[float, float], rectangular: bool) -> bool:
        """Whether the surface's profile (not a fitted one) is defined over the whole ``outline`` (half widths)."""
        if self.fit is not None or self.surface.profile == "torus":
            return False  # a torus is not continued past its CAD face
        r = self.surface.radius_mm
        if r is None:
            return True
        if self.surface.profile == "cylinder":
            return abs(r) >= outline[1]
        return abs(r) >= (math.hypot(*outline) if rectangular else outline[0])


def _extent(points: Sequence[Vec3], frame: _Frame, rectangular: bool) -> tuple[float, float]:
    """Half widths of points about the frame's Z axis: ``(|x| max, |y| max)``, or the largest radial distance twice."""
    local = [frame.local(p) for p in points]
    if rectangular:
        return (max(abs(p[0]) for p in local), max(abs(p[1]) for p in local))
    r = max(math.hypot(p[0], p[1]) for p in local)
    return (r, r)


def _edges(rows: list[_Row], outline: tuple[float, float], tol: float, rectangular: bool
           ) -> tuple[tuple[float, float], list[tuple[float, float] | None], list[dict[str, Any]]]:
    """The element outline and each surface's own edge (``None``: it reaches the outline). Face extents within ``tol`` of
    the outline reach it. When none reaches it (a chamfer or bevel on each side), a surface is continued to the outline:
    the largest whose profile is defined there and whose continuation stays within the glass's rim planes (a rim's
    chamfer is filled, never glass added past the rim where a mount seats); without such a surface the largest defined
    one, stated with how far past its rim it reaches (``EDGE_PAST_RIM``); else the outline shrinks to the faces (Engine
    rule: the outline is the largest surface edge; a surface not reaching it continues flat at its rim height)."""
    snapped = [tuple(o if abs(e - o) <= tol or e > o else e for e, o in zip(row.extent, outline)) for row in rows]
    extents: list[tuple[float, float]] = [(e[0], e[1]) for e in snapped]
    warnings: list[dict[str, Any]] = []
    if outline not in extents:
        order = sorted(range(len(rows)), key=lambda i: -extents[i][0] * extents[i][1])
        past = {i: _past_rim(rows, i, extents[i], outline, rectangular)
                for i in order if rows[i].defined_to(outline, rectangular)}
        within = [i for i in past if past[i] <= tol]
        j = order[0]
        if within:
            extents[within[0]] = outline
        elif j in past:
            extents[j] = outline
            warnings.append({"code": "EDGE_PAST_RIM",
                             "message": f"no optical face reaches the glass edge {_describe(outline, rectangular)} (a "
                                        f"chamfer or bevel the model does not have); the model continues surface S{j + 1} "
                                        f"to it, {past[j]:.6g} mm past the glass's rim along the axis, so a part seated "
                                        "on that rim can collide with the model and not with the CAD glass"})
        else:
            body = outline
            outline = (max(e[0] for e in extents), max(e[1] for e in extents))
            warnings.append({"code": "OUTLINE_REDUCED",
                             "message": f"the body reaches {_describe(body, rectangular)} from the axis but its optical "
                                        f"faces only {_describe(outline, rectangular)}; the element outline is the "
                                        "faces' (the rest of the glass is not modelled)"})
    return outline, [None if e == outline else e for e in extents], warnings


def _past_rim(rows: list[_Row], i: int, own: tuple[float, float], outline: tuple[float, float], rectangular: bool
              ) -> float:
    """How far surface ``i`` continued from its own edge ``own`` to ``outline`` reaches past its rim height, away from the
    glass it bounds (the first surface bounds glass on its +Z side, the last on its -Z side; an inner, cemented one glass
    on both): 0 when the continuation turns into the glass or stays flat."""
    if 0 < i < len(rows) - 1 or len(rows) < 2:
        return 0.0
    s = rows[i].surface
    if s.profile == "cylinder":
        a, b = own[1], outline[1]
    else:
        a, b = (math.hypot(*own), math.hypot(*outline)) if rectangular else (own[0], outline[0])
    if s.profile == "cone" and s.linear_sag_coefficient is not None:
        rise = s.linear_sag_coefficient * (b - a)
    elif s.radius_mm is not None and s.profile in ("sphere", "cylinder"):
        r = s.radius_mm

        def sag(x: float) -> float:
            return r - math.copysign(math.sqrt(max(0.0, r * r - x * x)), r)

        rise = sag(b) - sag(a)
    else:
        rise = 0.0
    return max(0.0, -rise if i == 0 else rise)


def _describe(half: tuple[float, float], rectangular: bool) -> str:
    return f"{half[0]:.6g} x {half[1]:.6g} mm (half widths)" if rectangular else f"{half[0]:.6g} mm"


def _grid(half: tuple[float, float], rectangular: bool, inset: float) -> list[tuple[float, float]]:
    """Local (x, y) cell centres of a square grid (``OUTLINE_GRID`` cells across the longer side) inside an outline of
    half widths ``half`` moved ``inset`` inward. Cell centres avoid the axis itself (an axicon's apex is a vertex)."""
    hx, hy = max(half[0] - inset, 0.0), max(half[1] - inset, 0.0)
    step = 2.0 * max(hx, hy) / OUTLINE_GRID
    if step <= 0.0:
        return []
    nx, ny = max(1, math.ceil(2.0 * hx / step)), max(1, math.ceil(2.0 * hy / step))
    points = [(-hx + (i + 0.5) * 2.0 * hx / nx, -hy + (j + 0.5) * 2.0 * hy / ny) for i in range(nx) for j in range(ny)]
    return points if rectangular else [(x, y) for x, y in points if math.hypot(x, y) <= hx]


def _outline_gap(bodies: Sequence[Body], geometry: Geometry, frame: _Frame, outline: tuple[float, float],
                 rectangular: bool, faces: Sequence[tuple[str, tuple[float, float], Collection[tuple[str, str]]]],
                 inset: float, warnings: list[dict[str, Any]], *,
                 approximated: tuple[Sequence[tuple[float, float]], dict[str, Any]] | None = None,
                 reflector: bool = False) -> None:
    """Refuse an element whose model would put glass (or a reflector) where the CAD part has none, and warn where it
    continues a surface past its face. Lines along +Z through a grid of the outline (``_grid``) measure shares of area
    (a share "counted" is of the grid points inside the optical faces' extent):

    - the element ``outline`` (half widths, centred on the axis as the Engine's are) against each body (each medium of
      a cemented group spans the whole outline in the model): more than ``OUTLINE_GAP_LIMIT`` uncovered inside the
      optical faces' extent away from corners (a flat or orientation cut, a polygonal or off-axis outline, a hole or
      slot) is refused; a smaller share above ``OUTLINE_GAP_NEGLIGIBLE`` (rounded or chamfered corners, a small hole)
      is kept, warned ``OUTLINE_PAST_PART``. For glass (not a ``reflector``) a line inside the extent of each optical
      surface of a body that meets each (its own face, or for a cemented surface either body's) and also another face
      of the body (an internal void, a pocket in a cemented face) counts as uncovered: light there does not pass through
      solid glass between the modelled surfaces;
    - each optical face's own extent (``(name, half widths, (body, face) pairs)``) against its faces where the part is
      there: where another face (a land, a bevel, a step) bounds the part, the model continues the surface; warned
      ``SURFACE_PAST_FACE``, or refused for a ``reflector`` (whose coated face is all its model has) beyond
      ``OUTLINE_GAP_LIMIT`` away from the corners of a rectangle (where the part is absent and the outline's statement gives that gap, not again).

    ``approximated``: the convex outline of a lone body (frame X, Y) and the note that states the modelled outline
    approximates it (``OUTLINE_APPROXIMATED``, ``OUTLINE_NOT_CENTRED``). The gap outside that convex outline is the
    note's: its shares are added to the note (``share``, ``share_counted``), and ``OUTLINE_PAST_PART`` states only a gap
    inside it (a notch, a hole), a different fact. The refusal counts the whole gap either way."""
    points = _grid(outline, rectangular, inset)
    if not points:
        return
    starts = [_add(frame.origin, _add(_mul(frame.x, x), _mul(frame.y, y))) for x, y in points]
    crossed: dict[str, list[set[str]]] = {}
    for b in bodies:
        batch = getattr(geometry, "faces_crossed", None)
        crossed[b.body_id] = batch(b, starts, frame.z) if batch is not None else \
            [{h.face_id for h in geometry.pierce(b, s, frame.z)} for s in starts]
    shape = "rectangle" if rectangular else "circle"

    def within(x: float, y: float, half: tuple[float, float]) -> bool:
        hx, hy = max(half[0] - inset, 0.0), max(half[1] - inset, 0.0)
        return abs(x) <= hx and abs(y) <= hy if rectangular else math.hypot(x, y) <= hx

    corner = OUTLINE_CORNER * min(outline) if rectangular else 0.0

    def counts(x: float, y: float) -> bool:
        """Whether a gap at (x, y) counts toward the limit: inside an optical face's extent (light there meets the
        modelled surface) and not in a corner square of a rectangle (a protective bevel)."""
        if corner and abs(x) > outline[0] - corner and abs(y) > outline[1] - corner:
            return False
        return any(within(x, y, half) for _, half, _ in faces)

    in_faces = sum(1 for x, y in points if any(within(x, y, half) for _, half, _ in faces)) or 1
    worst: tuple[float, float, str, tuple[float, float]] | None = None
    uncovered: dict[str, list[tuple[float, float]]] = {}
    for b in bodies:
        rows = [(half, pairs) for _, half, pairs in faces if any(body_id == b.body_id for body_id, _ in pairs)]
        optical = {f for _, pairs in rows for body_id, f in pairs if body_id == b.body_id}

        def void(k: int, hit: set[str]) -> bool:
            # inside every optical surface's extent (a cemented surface's: the smaller face's, so a rim chamfer on one
            # element is CEMENTED_FACES_DIFFER's, not this), the line meets each surface (or its cemented partner's
            # face) and another face of the body
            return not reflector and bool(hit - optical) and all(
                within(*points[k], half) and any(f in crossed[body_id][k] for body_id, f in pairs)
                for half, pairs in rows)

        missed = [p for k, (p, hit) in enumerate(zip(points, crossed[b.body_id])) if not hit or void(k, hit)]
        uncovered[b.body_id] = missed
        share = len(missed) / len(points)
        critical = sum(1 for x, y in missed if counts(x, y)) / in_faces
        if missed and (worst is None or (critical, share) > worst[:2]):
            worst = (critical, share, b.body_id, next((p for p in missed if counts(*p)), missed[0]))
    # grid points where no body is present (absent), and those of them an outline statement below gives (stated):
    # SURFACE_PAST_FACE does not state them again, but does state an absent point no outline statement gives (a gap
    # negligible in the whole outline can be a larger share of one optical face's extent)
    absent = {k for k in range(len(points)) if not any(crossed[b.body_id][k] for b in bodies)}
    stated: set[int] = set()
    if approximated is not None and len(bodies) == 1:
        ring, note = approximated
        gap = uncovered[bodies[0].body_id]
        stated = {k for k in absent if _outside(points[k], ring) > 0.0 or _edge_distance(points[k], ring) <= inset}
        outside = [points[k] for k in sorted(stated)]
        note["share"] = round(len(outside) / len(points), 6)
        note["share_counted"] = round(sum(1 for p in outside if counts(*p)) / in_faces, 6)
        note["message"] += (f"; the modelled outline reaches past the part's convex outline over {note['share']:.2%} "
                            f"of its area ({note['share_counted']:.2%} of the area inside its optical faces' extent, "
                            "away from corners)")
        given = set(outside)
        rest = [p for p in gap if p not in given]  # a notch or hole inside the convex outline, or a void
        critical = sum(1 for p in gap if counts(*p)) / in_faces
        if critical > OUTLINE_GAP_LIMIT:
            pass  # refused below, on the whole gap
        elif rest:
            at = next((p for p in rest if counts(*p)), rest[0])
            worst = (sum(1 for p in rest if counts(*p)) / in_faces, len(rest) / len(points), bodies[0].body_id, at)
        else:
            worst = None
    if worst is not None and worst[1] > OUTLINE_GAP_NEGLIGIBLE:
        stated = absent
        critical, share, body_id, at = worst
        why = (f"the element outline, a {shape} of {_describe(outline, rectangular)} centred on the optical axis (the only "
               f"outline the Engine models), reaches past body {body_id} over {share:.2%} of its area ({critical:.2%} "
               f"of the area inside the optical faces' extent, away from corners; a line along the axis at "
               f"({at[0]:.4g}, {at[1]:.4g}) mm meets none of its faces, or between its optical faces another of its "
               f"faces: a void or pocket; shares measured on a grid of {OUTLINE_GRID} lines across)")
        if critical > OUTLINE_GAP_LIMIT:
            ids = [b.body_id for b in bodies]
            raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED",
                                   f"bod{'y' if len(ids) == 1 else 'ies'} {', '.join(ids)}: {why}. A flat or orientation "
                                   "cut, a polygonal or off-axis outline, a hole, slot, void or pocket is not modelled; "
                                   f"nothing is imported for it rather than {'a reflector' if reflector else 'glass'} "
                                   "where the part has none", body=body_id, bodies=ids)
        warnings.append({"code": "OUTLINE_PAST_PART", "share": round(share, 6), "share_counted": round(critical, 6),
                         "message": f"{why}; the model has glass, a reflector or its opaque edge there (kept: at most "
                                    f"{OUTLINE_GAP_LIMIT:.0%} of the area inside the optical faces' extent, away from "
                                    "corners: rounded or chamfered corners, a flat on a flange, a small hole)"})
    for name, half, wanted in faces:
        inside = [k for k, (x, y) in enumerate(points) if within(x, y, half)]
        gaps = [k for k in inside if not any(f in crossed[b][k] for b, f in wanted) and k not in stated]
        share = len(gaps) / len(inside) if inside else 0.0
        # a rectangle's corner squares (protective bevels and rounds) never refuse, as for the outline
        counted = sum(1 for k in gaps if not (corner and abs(points[k][0]) > outline[0] - corner
                                              and abs(points[k][1]) > outline[1] - corner)) / max(len(inside), 1)
        if share > OUTLINE_GAP_NEGLIGIBLE:
            at = points[gaps[0]]
            why = (f"optical surface {name}, modelled as a {shape} of {_describe(half, rectangular)} centred on the "
                   f"optical axis, reaches past its face over {share:.2%} of that area (a line "
                   f"along the axis at ({at[0]:.4g}, {at[1]:.4g}) mm does not meet faces "
                   f"{', '.join(f'{b}/{f}' for b, f in sorted(wanted))})")
            if reflector and counted > OUTLINE_GAP_LIMIT:
                raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED",
                                       f"{why}. The model's reflector would cover a land, step, pocket or hole that is "
                                       "not the reflecting face; nothing is imported for it (name the reflecting face "
                                       "with --reflect, or import the body as mechanical)",
                                       body=name.split("/")[0], surface=name)
            warnings.append({"code": "SURFACE_PAST_FACE", "surface": name, "share": round(share, 6),
                             "message": f"{why}; the model continues the surface there (over a land, bevel or step of "
                                        "the part, or a hole too small for the outline to state)"})


def _edge_distance(p: tuple[float, float], ring: Sequence[tuple[float, float]]) -> float:
    """The distance of a point from the nearest edge of a closed polygon ``ring``."""
    best = math.inf
    for a, b in zip(ring, list(ring[1:]) + list(ring[:1])):
        dx, dy = b[0] - a[0], b[1] - a[1]
        s = min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / max(dx * dx + dy * dy, 1e-300)))
        best = min(best, math.hypot(p[0] - a[0] - s * dx, p[1] - a[1] - s * dy))
    return best


def _sequence(bodies: Sequence[Body], candidates: list[Candidate], *, model_id: str, materials: Mapping[str, str],
              geometry: Geometry, band_nm: tuple[float, float], fit_aspheres: bool,
              catalog_media: Collection[str]) -> Element:
    tol = max(_tolerance(b) for b in bodies)
    by_id = {b.body_id: b for b in bodies}
    order = sorted(range(len(candidates)), key=lambda i: _dot(candidates[i].origin, candidates[0].z_axis))
    chain = [candidates[i] for i in order]
    for a, b in zip(chain, chain[1:]):
        if not _cemented(a, b, tol):
            raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED",
                                   f"bodies {a.body_id} and {b.body_id} are not cemented: their facing optical faces "
                                   "are not one touching surface on one axis", bodies=[a.body_id, b.body_id])
    first = chain[0]
    fit_faces = [f"{c.body_id}/{f}" for c in chain for f in c.fit_faces]
    if fit_faces and not fit_aspheres:
        raise wc.WorkflowError("OPTIC_NOT_ANALYTIC",
                               f"optical faces {', '.join(fit_faces)} are free-form (no analytic surface): fit even "
                               "aspheres to them with --fit-aspheres, or import the vendor prescription with "
                               "os-optics-kit import-prescription", faces=fit_faces)
    rectangular = first.outline == "RECTANGULAR"
    frame = first.frame()
    rows: list[_Row] = []
    for k, c in enumerate(chain):
        body = by_id[c.body_id]
        for j, s in enumerate(c.surfaces):
            extent = _extent(_points(body, s.face_ids), frame, rectangular)
            if k > 0 and j == 0:
                prior = rows[-1]
                prior.partner = (c.body_id, s)
                prior.extent = (min(prior.extent[0], extent[0]), min(prior.extent[1], extent[1]))
                continue
            rows.append(_Row(c.body_id, s, _dot(_sub(s.point, frame.origin), frame.z), extent))
    warnings: list[dict[str, Any]] = [dict(n) for c in chain for n in c.notes]
    for row in rows:
        if row.partner is not None:
            front = _extent(_points(by_id[row.partner[0]], row.partner[1].face_ids), frame, rectangular)
            back = _extent(_points(by_id[row.body_id], row.surface.face_ids), frame, rectangular)
            if max(abs(a - b) for a, b in zip(front, back)) > tol:
                warnings.append({"code": "CEMENTED_FACES_DIFFER",
                                 "message": f"the cemented faces {row.body_id}/{row.surface.face_id} and "
                                            f"{row.partner[0]}/{row.partner[1].face_id} differ in size; the interface "
                                            "is modelled over the smaller"})
        if row.surface.profile == "fit":
            row.fit = _fit_face(by_id[row.body_id], row, frame, geometry)
    points = [p for b in bodies for p in _points(b)]
    body_extent = _extent(points, frame, rectangular)
    if len(chain) == 1 and first.outline_size is not None:
        body_extent = first.outline_size  # measured on the rim (see ``_outline``)
    outline, edges, edge_warnings = _edges(rows, body_extent, tol, rectangular)
    warnings += edge_warnings
    if geometry is not None:
        inset = 2.0 * tol
        faces = [(f"{row.body_id}/{row.surface.face_id}", row.extent,
                  [(row.body_id, f) for f in row.surface.face_ids]
                  + ([(row.partner[0], f) for f in row.partner[1].face_ids] if row.partner else []))
                 for row in rows]
        approximated = None
        if len(chain) == 1 and first.outline_ring is not None:
            note = next((w for w in warnings if w.get("code") in ("OUTLINE_APPROXIMATED", "OUTLINE_NOT_CENTRED")), None)
            approximated = (first.outline_ring, note) if note is not None else None
        _outline_gap(bodies, geometry, frame, outline, rectangular, faces, inset, warnings, approximated=approximated)
    if rectangular:
        local = [frame.local(p) for p in points]
        skew = max(abs(max(p[i] for p in local) + min(p[i] for p in local)) for i in (0, 1))
        if skew > tol:
            warnings.append({"code": "OUTLINE_NOT_CENTRED",
                             "message": f"the rectangular outline is off the optical axis by up to {skew / 2:.6g} mm; "
                                        "the model's outline is centred on the axis and holds the body"})
    surfaces_doc = []
    report = []
    for i, (row, edge) in enumerate(zip(rows, edges), start=1):
        doc, line = _surface_entry(i, row, edge, outline, rectangular)
        surfaces_doc.append(doc)
        report.append(line)
    media = tuple(materials[c.body_id] for c in chain)
    approximations = set(_SEQUENCE_APPROXIMATIONS)
    if any(m in catalog_media for m in media):
        approximations.add("CATALOG_MATERIAL_DISPERSION")
    kind = first.kind if len(chain) == 1 else "CEMENTED"
    if kind == "CEMENTED":
        approximations.add("CEMENT_LAYER_NOT_MODELLED")
    model: dict[str, Any] = {"model_kind": "SURFACE_SEQUENCE", "model_version": "2", "fidelity": "SURFACE_PRESCRIPTION",
                             "surfaces": surfaces_doc, "media": list(media)}
    if rectangular:
        model["edge_half_widths_mm"] = [_length(outline[0]), _length(outline[1])]
    else:
        model["edge_radius_mm"] = _length(outline[0])
    model.update({"valid_band_nm": _band(band_nm), "approximations": sorted(approximations), "status": "DERIVED"})
    symmetric = not rectangular and all(r.surface.profile not in ("cylinder", "torus") for r in rows)
    optical_model = {"model_id": model_id, "display_name": _display_name(kind, [by_id[c.body_id] for c in chain]),
                     "model": model,
                     "frame": {"origin": "FIRST_SURFACE_VERTEX", "optical_axis": "+Z", "nominal_propagation": "+Z",
                               "symmetry": "ROTATIONAL_ABOUT_LOCAL_Z" if symmetric else "NONE"}}
    basis = "FITTED" if any(r.fit for r in rows) else \
        "RECOGNIZED" if any(r.basis == "RECOGNIZED" for r in rows) else "ANALYTIC"
    return Element(kind, tuple(c.body_id for c in chain), media, optical_model, frame.pose(), report,
                   {"basis": basis, "max_deviation_mm": max(r.deviation for r in rows)}, warnings)


def _surface_entry(index: int, row: _Row, edge: tuple[float, float] | None, outline: tuple[float, float],
                   rectangular: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    """A surface's model entry and its report row."""
    s = row.surface
    doc: dict[str, Any] = {"surface_id": f"S{index}", "vertex_z_mm": _length(row.vertex_z)}
    radius = s.radius_mm
    if row.fit is not None:
        radius = row.fit.radius_mm
        if radius is not None:
            doc["radius_mm"] = _length(radius)
            if row.fit.conic is not None:
                doc["conic"] = _number(row.fit.conic)
        if row.fit.coefficients:
            doc["aspheric_coefficients"] = [_number(a) for a in row.fit.coefficients]
    elif s.profile == "torus":
        doc["sag"] = {"kind": "TOROIDAL", "radius_y_mm": _length(s.radius_y_mm or 0.0),
                      "radius_of_rotation_mm": _length(radius or 0.0)}
        radius = None
    elif radius is not None:
        doc["radius_mm"] = _length(radius)
    if s.linear_sag_coefficient is not None:
        doc["linear_sag_coefficient"] = _number(s.linear_sag_coefficient)
    if s.profile == "cylinder":
        doc["cylinder_axis"] = "X"
    reach = edge or outline
    clear = (min(row.extent[0], reach[0]), min(row.extent[1], reach[1]))
    if s.profile == "sphere" and not rectangular and radius is not None:
        clear = (min(clear[0], abs(radius)), min(clear[1], abs(radius)))
    if rectangular:
        doc["clear_half_widths_mm"] = [_length(clear[0]), _length(clear[1])]
        if edge is not None:
            doc["edge_half_widths_mm"] = [_length(edge[0]), _length(edge[1])]
    else:
        doc["clear_radius_mm"] = _length(clear[0])
        if edge is not None:
            doc["edge_radius_mm"] = _length(edge[0])
    doc.update({"traced": "TRANSMITTED", "status": "DERIVED"})
    clear_doc: dict[str, Any] = {"half_widths_mm": list(clear)} if rectangular else {"radius_mm": clear[0]}
    line: dict[str, Any] = {"surface_id": doc["surface_id"], "body_id": row.body_id, "face_id": s.face_id,
                            "face_ids": list(s.face_ids), "kind": "asphere" if row.fit is not None else s.profile,
                            "basis": row.basis, "deviation_mm": row.deviation, "radius_mm": radius,
                            "vertex_z_mm": row.vertex_z, "clear": clear_doc}
    if s.linear_sag_coefficient is not None:
        line["linear_sag_coefficient"] = s.linear_sag_coefficient
    if s.profile == "torus":
        line.update(radius_x_mm=s.radius_mm, radius_y_mm=s.radius_y_mm)
    if edge is not None:
        line["edge"] = {"half_widths_mm": list(edge)} if rectangular else {"radius_mm": edge[0]}
    if row.partner is not None:
        line["cemented_to"] = {"body_id": row.partner[0], "face_id": row.partner[1].face_id}
    if row.fit is not None:
        line["fit"] = row.fit.as_dict()
    return doc, line


# --------------------------------------------------------------------------------------------------------------- mirror

def _mirror_candidates(body: Body) -> list[dict[str, Any]]:
    faces = _largest([f for f in body.faces if f.surface.kind in ("plane", "sphere", "torus")])
    return [{"face_id": f.face_id, "kind": f.surface.kind, "normal": list(f.sample_normal), "area_mm2": f.area_mm2}
            for f in faces[:_MAX_LISTED_FACES]]


#: Iterations that move a spherical mirror's vertex to the middle of its face's outline.
MIRROR_CENTRING_STEPS = 50


def _middle(local: Sequence[Vec3]) -> tuple[float, float]:
    """The middle of local points' x and y ranges."""
    return ((max(p[0] for p in local) + min(p[0] for p in local)) / 2,
            (max(p[1] for p in local) + min(p[1] for p in local)) / 2)


def _centred_on_sphere(body: Body, face: Face, face_points: Sequence[Vec3], centre: Vec3, size: float, convex: bool,
                       side_x: Any, tol: float) -> tuple[Vec3, Vec3, Vec3 | None]:
    """The vertex, +Z and rectangular +X (``None``: round) of a spherical mirror face without a rim on its axis: the
    point of the sphere at the middle of the face's outline (any point of a sphere is a vertex of the same sphere), found
    by moving the vertex to the middle of the outline seen along the axis through it until it stays put. Refused when it
    does not settle (an aperture measured about a point off the outline's middle would be too large)."""
    u = _unit(_sub(face.sample_point, centre))
    step = float("inf")
    for _ in range(MIRROR_CENTRING_STEPS):
        vertex = _add(centre, _mul(u, size))
        z = u if convex else _mul(u, -1.0)
        x = side_x(z)
        frame = _Frame(vertex, x or _default_x(z), z)
        mid_x, mid_y = _middle([frame.local(p) for p in face_points])
        step = math.hypot(mid_x, mid_y)
        if step <= 1e-6 * tol:
            return vertex, z, x
        u = _unit(_sub(_add(vertex, _add(_mul(frame.x, mid_x), _mul(frame.y, mid_y))), centre))
    raise Unrecognized(body.body_id, "OPTIC_NOT_RECOGNIZED",
                       f"spherical face {face.face_id}: no point of its sphere lies at the middle of its outline (the "
                       f"last step moved the vertex {step:.3g} mm), so its aperture cannot be centred",
                       faces=[face.face_id]).error()


def _mirror_toroid(body: Body, geometry: Geometry, group: tuple[str, ...], tol: float, hint: Sequence[float] | None
                   ) -> _Toroid:
    """A toroidal mirror face reduced to the Engine toroid: its vertex is where a line through the torus centre,
    perpendicular to the torus axis and fixed by another face (a back plane, a rim cylinder), meets it inside the face;
    +Z is the outward normal there."""
    s = body.face(group[0]).surface
    options: list[_Toroid] = []
    refusals: list[str] = []
    for d, _ in _toroid_lines(body, group, s, tol):
        hits = [h for h in _crossings(geometry.pierce(body, _at(s), d), tol) if h.face_id in group]
        if len(hits) != 1:
            continue
        z = d if _dot(hits[0].normal, d) > 0 else _mul(d, -1.0)
        reduced = _reduce_toroid(body, geometry, group, hits[0], z, tol)
        if isinstance(reduced, str):
            refusals.append(reduced)
        elif reduced is not None:
            options.append(reduced)
    options = _pick_line(options, hint, lambda o: o.z)
    if len(options) == 1:
        return options[0]
    if options:
        raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED",
                               f"the toroidal mirror axis of face {group[0]} of body {body.body_id} is ambiguous: "
                               f"{len(options)} lines through the torus centre meet it (normals "
                               f"{'; '.join(str(tuple(round(v, 6) for v in o.z)) for o in options)}); give "
                               "--axis-direction along one of them", body=body.body_id, face=group[0])
    raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED", f"body {body.body_id}: " + (refusals[0] if refusals else (
        f"no line through the centre of torus face {group[0]}, perpendicular to the torus axis and fixed by another face "
        "(a back plane or a rim cylinder), meets the face inside it: the mirror's vertex is not determined (an "
        "off-axis toroidal segment or a blend such as a fillet is not modelled)")), body=body.body_id, face=group[0])


def _mirror(body: Body, *, model_id: str, reflect_face: str | None, band_nm: tuple[float, float],
            geometry: Geometry | None = None, hint: Sequence[float] | None = None) -> Element:
    if body.kind == "MESH" or not body.faces:
        raise Unrecognized(body.body_id, "OPTIC_NOT_ANALYTIC" if body.kind == "MESH" else "OPTIC_NOT_RECOGNIZED",
                           "a mirror needs the analytic coated face of a STEP or IGES solid").error()
    tol = _tolerance(body)
    if reflect_face is not None:
        try:
            face = body.face(reflect_face)
        except KeyError:
            raise wc.WorkflowError("FACE_NOT_FOUND", f"body {body.body_id} has no face {reflect_face}",
                                   body=body.body_id, face=reflect_face,
                                   candidates=_mirror_candidates(body)) from None
    else:
        groups: list[tuple[str, ...]] = []
        for f in body.faces:
            if f.surface.kind == "sphere" and not any(f.face_id in g for g in groups):
                groups.append(_surface_faces(body, f, tol))
        if len(groups) != 1:
            raise wc.WorkflowError("MIRROR_FACE_REQUIRED",
                                   f"body {body.body_id} has {len(groups)} sphere faces: name the coated face with "
                                   f"--reflect {body.body_id}=F<k>", body=body.body_id,
                                   candidates=_mirror_candidates(body))
        face = body.face(groups[0][0])
    s = face.surface
    if s.kind not in ("plane", "sphere", "torus") or (s.kind == "torus" and geometry is None):
        raise wc.WorkflowError("OPTIC_NOT_ANALYTIC" if s.kind == "other" else "OPTIC_NOT_RECOGNIZED",
                               f"face {face.face_id} of body {body.body_id} is a {s.kind} face; a mirror's coated face "
                               "is a plane, a sphere or a torus", body=body.body_id, face=face.face_id)
    group = _surface_faces(body, face, tol)
    face_points = _points(body, group)
    radius: float | None = None
    face_points = face_points or [face.sample_point]

    def rim(on_axis: Any) -> Surface | None:
        """The mirror's rim: a surface of revolution (``on_axis`` of its surface) whose face holds the coated face (its
        own edge is no nearer its axis than the coated face reaches), not a hole or a boss elsewhere in the body."""
        for f in body.faces:
            r = f.surface
            if f.face_id in group or r.kind not in _REVOLVED or not on_axis(r):
                continue
            length, _ = _face_tolerances(f, tol)
            o, d = _at(r), _dir(r)
            reach = max(_norm(_off_line(p, o, d)) for p in face_points)
            own = min((_norm(_off_line(p, o, d)) for p in f.boundary), default=abs(r.radius or 0.0))
            if own >= reach - length:
                return r
        return None

    def side_x(z: Vec3) -> Vec3 | None:
        side = [f.face_id for f in body.faces if f.face_id not in group and f.surface.kind == "plane"
                and _perpendicular(_dir(f.surface), z)]
        return _side_x(body, side, z)

    toroid: _Toroid | None = None
    x: Vec3 | None = None
    if s.kind == "torus":
        assert geometry is not None
        toroid = _mirror_toroid(body, geometry, group, tol, hint)
        vertex, z, radius = toroid.vertex, toroid.z, toroid.rotation
    elif s.kind == "sphere":
        centre = _at(s)
        rim_surface = rim(lambda r: _on_line(centre, _at(r), _dir(r), tol))
        convex = _dot(face.sample_normal, _sub(face.sample_point, centre)) > 0
        size = abs(s.radius or 0.0)
        if rim_surface is not None:
            u = _dir(rim_surface)
            if _dot(u, _sub(face.sample_point, centre)) < 0:
                u = _mul(u, -1.0)
            vertex = _add(centre, _mul(u, size))
            z = u if convex else _mul(u, -1.0)
            x = None
        else:
            vertex, z, x = _centred_on_sphere(body, face, face_points, centre, size, convex, side_x, tol)
        radius = math.copysign(size, _dot(_sub(centre, vertex), z))
    else:
        normal = _dir(s)
        z = normal if _dot(normal, face.sample_normal) > 0 else _mul(normal, -1.0)
        rim_surface = rim(lambda r: _parallel(_dir(r), z))
        x = None if rim_surface is not None else side_x(z)
        if rim_surface is not None:
            o = _at(rim_surface)
            vertex = _add(o, _mul(z, _dot(_sub(_at(s), o), z)))
        else:  # the middle of the face's outline, in the frame the outline is measured in
            probe = _Frame(face.sample_point, x or _default_x(z), z)
            mid_x, mid_y = _middle([probe.local(p) for p in face_points])
            vertex = _add(face.sample_point, _add(_mul(probe.x, mid_x), _mul(probe.y, mid_y)))
    if toroid is not None:
        shape, why = _toroid_outline(body, [f.face_id for f in body.faces if f.face_id not in group], toroid, tol)
        if shape is None:
            raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED", f"toroidal mirror body {body.body_id}: {why}",
                                   body=body.body_id)
        x = toroid.x if shape == "RECTANGULAR" else None
    rectangular = x is not None
    frame = _Frame(vertex, toroid.x if toroid is not None else x or _default_x(z), z)
    surface = OpticalSurface(group, s, vertex, z, s.kind, radius,
                             deviation_mm=toroid.deviation if toroid is not None else
                             max(body.face(i).surface.deviation_mm for i in group),
                             radius_y_mm=toroid.radius_y if toroid is not None else None)
    row = _Row(body.body_id, surface, 0.0, _extent(face_points, frame, rectangular))
    body_points = _points(body)
    outline, edges, warnings = _edges([row], _extent(body_points, frame, rectangular), tol, rectangular)
    if geometry is not None:
        _outline_gap([body], geometry, frame, outline, rectangular,
                     [(f"{body.body_id}/{face.face_id}", row.extent, [(body.body_id, f) for f in group])], 2.0 * tol,
                     warnings, reflector=True)
    if toroid is not None and rectangular:
        local = [frame.local(p) for p in face_points]
        skew = max(abs(max(p[i] for p in local) + min(p[i] for p in local)) for i in (0, 1))
        if skew > tol:
            warnings.append({"code": "OUTLINE_NOT_CENTRED",
                             "message": f"the reflecting face is off the toroid's vertex by up to {skew / 2:.6g} mm; the "
                                        "model's outline is centred on the vertex and holds the face"})
    doc, line = _surface_entry(1, row, edges[0], outline, rectangular)
    doc["traced"] = "REFLECTED"
    line["traced"] = "REFLECTED"
    depth = [frame.local(p)[2] for p in body_points]
    reach = math.hypot(*outline) if rectangular else outline[0]
    rim_sag = [0.0]
    if toroid is not None:
        ring = [(outline[0] * i, outline[1] * j) for i in (-1, 0, 1) for j in (-1, 0, 1)] if rectangular else \
            [(outline[0] * math.cos(k * math.pi / 8), outline[0] * math.sin(k * math.pi / 8)) for k in range(16)]
        rim_sag += [h for h in (toroid_sag(toroid.radius_y, toroid.rotation, px, py) for px, py in ring) if h is not None]
    elif radius is not None:
        rim_sag.append(radius - math.copysign(math.sqrt(max(0.0, radius * radius - reach * reach)), radius))
    z_min, z_max = min(depth + rim_sag), max(depth + rim_sag)
    if rectangular:
        geometry_doc: dict[str, Any] = {"kind": "BOX", "center_mm": ["0", "0", _length((z_min + z_max) / 2)],
                                        "half_extents_mm": [_length(outline[0]), _length(outline[1]),
                                                            _length((z_max - z_min) / 2)], "status": "DERIVED"}
    else:
        geometry_doc = {"kind": "CYLINDER", "diameter_mm": _length(2 * outline[0]), "z_min_mm": _length(z_min),
                        "z_max_mm": _length(z_max), "status": "DERIVED"}
    model: dict[str, Any] = {"model_kind": "SURFACE_SEQUENCE", "model_version": "2", "fidelity": "SURFACE_PRESCRIPTION",
                             "surfaces": [doc], "media": []}
    if rectangular:
        model["edge_half_widths_mm"] = [_length(outline[0]), _length(outline[1])]
    else:
        model["edge_radius_mm"] = _length(outline[0])
    model.update({"valid_band_nm": _band(band_nm), "approximations": list(_MIRROR_APPROXIMATIONS),
                  "status": "DERIVED"})
    optical_model = {"model_id": model_id, "display_name": _display_name("MIRROR", [body]), "model": model,
                     "frame": {"origin": "REFLECTING_FACE_CENTER", "optical_axis": "+Z",
                               "nominal_propagation": "REFLECTED_ABOUT_+Z", "reference_axis": "FACE_NORMAL",
                               "symmetry": "NONE" if rectangular or toroid is not None else "ROTATIONAL_ABOUT_LOCAL_Z"},
                     "design_geometry": geometry_doc}
    warnings.insert(0, {"code": "IDEAL_REFLECTOR",
                        "message": f"no coating is stated for face {face.face_id}: the model reflects all light there "
                                   "(an ideal reflector)"})
    return Element("MIRROR", (body.body_id,), (), optical_model, frame.pose(), [line],
                   {"basis": row.basis, "max_deviation_mm": row.deviation}, warnings)


# ---------------------------------------------------------------------------------------------------------------- prism

def _fixed(value: float) -> str:
    """A vertex coordinate with ``VERTEX_DECIMALS`` decimals (trailing zeros dropped)."""
    text = f"{value:.{VERTEX_DECIMALS}f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _convex_ring(points: Sequence[Vec3], normal: Vec3, tol: float) -> list[Vec3]:
    """The corners of a convex planar face from its boundary points, counter-clockwise seen from the ``normal`` side
    (points on straight edges dropped)."""
    u = _default_x(normal)
    v = _cross(normal, u)
    flat = sorted({(_dot(p, u), _dot(p, v)): p for p in points}.items())

    def turn(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        """How far ``a`` lies right of the chord ``o -> b`` (the path turns left at ``a``; at most ``tol``: ``a`` is on
        or left of the chord and is dropped)."""
        cross = (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
        return cross / max(math.hypot(b[0] - o[0], b[1] - o[1]), 1e-300)

    def chain(items: list[tuple[tuple[float, float], Vec3]]) -> list[tuple[tuple[float, float], Vec3]]:
        out: list[tuple[tuple[float, float], Vec3]] = []
        for item in items:
            while len(out) >= 2 and turn(out[-2][0], out[-1][0], item[0]) <= tol:
                out.pop()
            if out and math.hypot(item[0][0] - out[-1][0][0], item[0][1] - out[-1][0][1]) <= tol:
                continue
            out.append(item)
        return out

    lower = chain(flat)
    upper = chain(flat[::-1])
    return [p for _, p in lower[:-1] + upper[:-1]]


def _triangulate_convex(body: Body, planes: list[tuple[Face, Vec3]], tol: float
                        ) -> tuple[list[Vec3], list[tuple[int, int, int]], list[str]]:
    """A closed mesh of a convex polyhedron: each planar face fanned from its corners; the vertices welded within
    ``tol``. Returns vertices, triangles and the face id of each triangle."""
    points = _points(body)
    for face, normal in planes:
        if any(_dot(_sub(p, _at(face.surface)), normal) > tol for p in points):
            raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED",
                                   f"body {body.body_id} is a non-convex polyhedron (face {face.face_id}); its exact "
                                   "facets need the CAD backend's tessellation", body=body.body_id)
    vertices: list[Vec3] = []
    triangles: list[tuple[int, int, int]] = []
    owners: list[str] = []

    def index(p: Vec3) -> int:
        for i, q in enumerate(vertices):
            if _norm(_sub(p, q)) <= tol:
                return i
        vertices.append(p)
        return len(vertices) - 1

    for face, normal in planes:
        ring = [index(p) for p in _convex_ring(face.boundary, normal, tol)]
        if len(ring) < 3:
            raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED", f"face {face.face_id} of body {body.body_id} has no area",
                                   body=body.body_id, face=face.face_id)
        for k in range(1, len(ring) - 1):
            triangles.append((ring[0], ring[k], ring[k + 1]))
            owners.append(face.face_id)
    return vertices, triangles, owners


def _triangle_faces(body: Body, mesh: Mesh, planes: list[tuple[Face, Vec3]], tol: float) -> list[str]:
    """The planar face each triangle of ``mesh`` lies on (its vertices in the face's plane, its normal outward)."""
    owners = []
    for tri in mesh.triangles:
        a, b, c = (mesh.vertices[i] for i in tri)
        n = _cross(_sub(b, a), _sub(c, a))
        owner = next((f.face_id for f, normal in planes if _dot(n, normal) > 0
                      and all(abs(_dot(_sub(p, _at(f.surface)), normal)) <= tol for p in (a, b, c))),
                     None)
        if owner is None:
            raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED",
                                   f"the tessellation of body {body.body_id} has a triangle off its planar faces",
                                   body=body.body_id, triangle=list(tri))
        owners.append(owner)
    return owners


def _closed_problem(vertices: Sequence[Vec3], triangles: Sequence[tuple[int, int, int]]) -> str | None:
    """Why a triangle mesh does not bound a solid counter-clockwise from outside (``None``: it does)."""
    edges: dict[tuple[int, int], int] = {}
    for a, b, c in triangles:
        for e in ((a, b), (b, c), (c, a)):
            edges[e] = edges.get(e, 0) + 1
    if any(n != 1 or edges.get((e[1], e[0])) != 1 for e, n in edges.items()):
        return "its facets do not close (an edge is not shared by exactly two facets running it both ways)"
    volume = sum(_dot(vertices[a], _cross(vertices[b], vertices[c])) for a, b, c in triangles) / 6
    return None if volume > 0 else "its facets enclose no positive volume"


def _prism(body: Body, candidate: Candidate, *, model_id: str, medium: str, band_nm: tuple[float, float],
           reflect_face: str | None, mesh: Mesh | None) -> Element:
    tol = _tolerance(body)
    planes = []
    for f in body.faces:
        n = _dir(f.surface)
        planes.append((f, n if _dot(n, f.sample_normal) > 0 else _mul(n, -1.0)))
    mirrored: tuple[str, ...] = ()
    if reflect_face is not None:
        try:
            mirrored = _surface_faces(body, body.face(reflect_face), tol)
        except KeyError:
            raise wc.WorkflowError("FACE_NOT_FOUND", f"body {body.body_id} has no face {reflect_face}",
                                   body=body.body_id, face=reflect_face) from None
    if mesh is None:
        vertices, triangles, owners = _triangulate_convex(body, planes, tol)
    else:
        vertices, triangles = list(mesh.vertices), list(mesh.triangles)
        owners = _triangle_faces(body, mesh, planes, tol)
    problem = _closed_problem(vertices, triangles)
    if problem is not None:
        raise wc.WorkflowError("OPTIC_NOT_RECOGNIZED", f"body {body.body_id}: {problem}", body=body.body_id)
    centre = body.centroid
    model: dict[str, Any] = {
        "model_kind": "FACET_SOLID", "model_version": "1",
        "vertices_mm": [[_fixed(v[i] - centre[i]) for i in range(3)] for v in vertices],
        "triangles": [list(t) for t in triangles], "approximation": "FACETED_EXACT",
        "source": f"CAD B-Rep planar faces of body {body.body_id}" + (f" ({body.name})" if body.name else ""),
        "medium": medium, "valid_band_nm": _band(band_nm), "status": "DERIVED"}
    if mirrored:
        model["facet_groups"] = [{"triangles": [i for i, o in enumerate(owners) if o in mirrored],
                                  "traced": "REFLECTED"}]
    rows = []
    for f, _ in planes:
        rows.append({"face_id": f.face_id, "kind": "plane", "basis": f.surface.basis,
                     "deviation_mm": f.surface.deviation_mm,
                     "traced": "REFLECTED" if f.face_id in mirrored else "TRANSMITTED",
                     "triangles": [i for i, o in enumerate(owners) if o == f.face_id]})
    warnings = []
    if mirrored:
        warnings.append({"code": "IDEAL_REFLECTOR",
                         "message": f"no coating is stated for face {reflect_face}: the model reflects all light "
                                    "meeting it from inside the glass (an ideal reflector)"})
    optical_model = {"model_id": model_id, "display_name": _display_name("PRISM", [body]), "model": model}
    return Element("PRISM", (body.body_id,), (medium,), optical_model,
                   {"position_mm": list(centre), "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]}, rows,
                   {"basis": "FACETED_EXACT", "max_deviation_mm": max(f.surface.deviation_mm for f in body.faces)},
                   warnings)


# ------------------------------------------------------------------------------------------------------- asphere fit

def asphere_sag(r: float, radius_mm: float | None, conic: float | None, coefficients: Sequence[float]) -> float:
    """Even-asphere sag at radial distance ``r``: ``c r^2 / (1 + sqrt(1 - (1 + k) c^2 r^2)) + A4 r^4 + A6 r^6 + ...``."""
    z = 0.0
    if radius_mm:
        c = 1.0 / radius_mm
        z = c * r * r / (1.0 + math.sqrt(1.0 - (1.0 + (conic or 0.0)) * c * c * r * r))
    for j, a in enumerate(coefficients):
        z += a * r ** (4 + 2 * j)
    return z


def _solve(matrix: list[list[float]], rhs: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting (``None``: singular)."""
    n = len(rhs)
    m = [row[:] + [b] for row, b in zip(matrix, rhs)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if m[pivot][col] == 0.0:
            return None
        m[col], m[pivot] = m[pivot], m[col]
        for r in range(col + 1, n):
            f = m[r][col] / m[col][col]
            for c in range(col, n + 1):
                m[r][c] -= f * m[col][c]
    out = [0.0] * n
    for r in range(n - 1, -1, -1):
        out[r] = (m[r][n] - sum(m[r][c] * out[c] for c in range(r + 1, n))) / m[r][r]
    return out


class _Asphere:
    """Least squares of the normalized even asphere ``z(u) = s C u^2 / (1 + sqrt(1 - (1 + k) C^2 u^2)) +
    sum_j b_j u^(2j + 4)`` (``u = r / s``, ``s``: the largest sample radius) over parameters ``(C, k, b_0, ...)``."""

    def __init__(self, samples: Sequence[tuple[float, float]]) -> None:
        self.scale = max(r for r, _ in samples)
        self.u = [r / self.scale for r, _ in samples]
        self.z = [z for _, z in samples]
        self.u_max = max(self.u)

    def evaluate(self, p: list[float], free: Sequence[int]) -> tuple[list[float], list[list[float]]] | None:
        c, k = p[0], p[1]
        if (1.0 + k) * c * c * self.u_max ** 2 >= 1.0 - 1e-9:
            return None
        residuals, jacobian = [], []
        for u, z in zip(self.u, self.z):
            u2 = u * u
            s = math.sqrt(1.0 - (1.0 + k) * c * c * u2)
            d = 1.0 + s
            value = self.scale * c * u2 / d
            row = [self.scale * u2 * (1.0 / d + (1.0 + k) * c * c * u2 / (d * d * s)),
                   self.scale * c ** 3 * u2 * u2 / (2.0 * d * d * s)]
            power = u2 * u2
            for j in range(len(p) - 2):
                value += p[2 + j] * power
                row.append(power)
                power *= u2
            residuals.append(value - z)
            jacobian.append([row[i] for i in free])
        return residuals, jacobian

    def minimize(self, p: list[float], free: Sequence[int]) -> list[float]:
        """Levenberg-Marquardt from ``p`` over the ``free`` parameters."""
        current = self.evaluate(p, free)
        if current is None:
            return p
        cost = sum(r * r for r in current[0])
        damping = 1e-3
        for _ in range(200):
            residuals, jac = current
            n = len(free)
            normal = [[sum(row[i] * row[j] for row in jac) for j in range(n)] for i in range(n)]
            gradient = [sum(row[i] * r for row, r in zip(jac, residuals)) for i in range(n)]
            floor = 1e-12 * max(normal[i][i] for i in range(n))
            accepted = None
            while damping < 1e16:
                damped = [[normal[i][j] + (damping * max(normal[i][i], floor) if i == j else 0.0) for j in range(n)]
                          for i in range(n)]
                step = _solve(damped, [-g for g in gradient])
                if step is not None:
                    trial = p[:]
                    for i, index in enumerate(free):
                        trial[index] += step[i]
                    result = self.evaluate(trial, free)
                    if result is not None:
                        trial_cost = sum(r * r for r in result[0])
                        if trial_cost < cost:
                            accepted = (trial, result, trial_cost)
                            break
                damping *= 10
            if accepted is None:
                break
            p, current, previous = accepted[0], accepted[1], cost
            cost = accepted[2]
            damping = max(damping / 10, 1e-15)
            if previous - cost <= 1e-14 * previous:
                break
        return p


def fit_even_asphere(samples: Sequence[tuple[float, float]]) -> AsphereFit:
    """The even asphere (vertex radius, conic, A4 .. A16) through sag samples ``(r, z)`` (mm, ``z`` along +Z from the
    vertex), least squares (Levenberg-Marquardt): a conic first, then A4, A6, ... added one at a time (every parameter
    refitted) until the largest residual is at most ``ASPHERE_FIT_TARGET_MM``; the result with the fewest terms that
    reaches it, else the closest. The vertex radius is determined by the samples; the conic and the aspheric terms trade
    off against each other, so only their sum, the sag, is."""
    if len(samples) < 2 + ASPHERE_MAX_TERMS + 1 or max(r for r, _ in samples) <= 0:
        raise ValueError("an asphere fit needs samples over a radial extent")
    problem = _Asphere(samples)
    # Start from the paraxial curvature and fourth-order term of z = a2 u^2 + a4 u^4.
    s22 = sum(u ** 4 for u in problem.u)
    s24 = sum(u ** 6 for u in problem.u)
    s44 = sum(u ** 8 for u in problem.u)
    b2 = sum(z * u * u for u, z in zip(problem.u, problem.z))
    b4 = sum(z * u ** 4 for u, z in zip(problem.u, problem.z))
    det = s22 * s44 - s24 * s24
    a2 = (b2 * s44 - b4 * s24) / det
    a4 = (s22 * b4 - s24 * b2) / det
    c0 = 2 * a2 / problem.scale
    k0 = 8 * a4 / (problem.scale * c0 ** 3) - 1 if abs(c0) > 1e-9 else 0.0
    if (1 + k0) * c0 * c0 >= 0.9:
        k0 = 0.9 / (c0 * c0) - 1
    p = [c0, k0] + [0.0] * ASPHERE_MAX_TERMS
    best: tuple[float, float, list[float], int] | None = None
    for terms in range(ASPHERE_MAX_TERMS + 1):
        free = list(range(2 + terms))
        p = problem.minimize(p, free)
        result = problem.evaluate(p, free)
        if result is None:
            continue
        residuals = result[0]
        worst = max(abs(r) for r in residuals)
        rms = math.sqrt(sum(r * r for r in residuals) / len(residuals))
        if best is None or worst < best[0]:
            best = (worst, rms, p[:], terms)
        if worst <= ASPHERE_FIT_TARGET_MM:
            break
    if best is None:
        raise ValueError("no even asphere is defined over the samples")
    worst, rms, p, terms = best
    scale = problem.scale
    radius = scale / p[0] if abs(p[0]) > 1e-12 else None
    conic = p[1] if radius is not None and abs(p[1]) > 1e-12 else None
    coefficients = [p[2 + j] / scale ** (4 + 2 * j) for j in range(terms)]
    while coefficients and coefficients[-1] == 0.0:
        coefficients.pop()
    return AsphereFit(radius, conic, tuple(coefficients), rms, worst, len(samples))


def _undefined(fit: AsphereFit, r: float) -> bool:
    """Whether the fitted sag has no value at ``r`` (past the conic's domain)."""
    try:
        fit.sag(r)
    except ValueError:
        return True
    return False


def _fit_face(body: Body, row: _Row, frame: _Frame, geometry: Geometry) -> AsphereFit:
    """An even asphere fitted to a free-form optical face's meridians (eight azimuths, out to the face's reach), and
    checked on ``FIT_CHECK_AZIMUTHS`` meridians between them (a face that is no surface of revolution, such as a
    free-form or a tilted one, matches eight meridians only by chance). The stated largest residual covers both."""
    s = row.surface
    reach = _extent(_points(body, s.face_ids), frame, False)[0]
    radii = [reach * i / (MERIDIAN_SAMPLES - 1) for i in range(MERIDIAN_SAMPLES)]

    def meridians(angles: Sequence[float]) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for angle in angles:
            toward = _unit(_add(_mul(frame.x, math.cos(angle)), _mul(frame.y, math.sin(angle))))
            found: list[float | None] = [None] * len(radii)
            for face_id in s.face_ids:
                values = geometry.meridian(body, face_id, s.point, frame.z, toward, radii)
                found = [f if f is not None else v for f, v in zip(found, values)]
            out += [(r, z) for r, z in zip(radii, found) if z is not None]
        return out

    samples = meridians([k * math.pi / 4 for k in range(8)])
    where = f"face {s.face_id} of body {body.body_id}"
    try:
        fit = fit_even_asphere(samples)
    except ValueError as exc:
        raise wc.WorkflowError("OPTIC_NOT_ANALYTIC", f"{where}: {exc}", body=body.body_id, face=s.face_id) from None
    # golden-angle azimuths: no two coincide with each other or with the fitted ones, so no harmonic vanishes on all
    checks = meridians([(0.5 + k) * math.pi * (3.0 - math.sqrt(5.0)) % (2.0 * math.pi) for k in range(FIT_CHECK_AZIMUTHS)])
    undefined = [r for r, _ in checks if _undefined(fit, r)]
    if undefined:  # a check meridian reaches farther than the fitted ones, past the fitted conic's domain
        raise wc.WorkflowError("OPTIC_NOT_ANALYTIC",
                               f"{where} is no even asphere about the optical axis: the conic fitted to its meridians "
                               f"is undefined at r = {max(undefined):.6g} mm, which the face reaches between them; "
                               "import the vendor prescription with os-optics-kit import-prescription",
                               body=body.body_id, face=s.face_id, fit=fit.as_dict())
    worst = max((abs(z - fit.sag(r)) for r, z in checks), default=0.0)
    if worst > fit.max_mm:
        fit = AsphereFit(fit.radius_mm, fit.conic, fit.coefficients, fit.rms_mm, worst, fit.samples)
    if fit.max_mm > ASPHERE_FIT_LIMIT_MM:
        raise wc.WorkflowError("OPTIC_NOT_ANALYTIC",
                               f"{where} is no even asphere about the optical axis: the best fit (conic and A4 .. "
                               f"A{2 + 2 * ASPHERE_MAX_TERMS}) misses it by up to {fit.max_mm:.3g} mm (limit "
                               f"{ASPHERE_FIT_LIMIT_MM:g} mm); import the vendor prescription with os-optics-kit "
                               "import-prescription", body=body.body_id, face=s.face_id, fit=fit.as_dict())
    return fit
