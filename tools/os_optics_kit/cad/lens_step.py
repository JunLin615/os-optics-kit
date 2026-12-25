"""The STEP solid of a lens part (``os-optics-kit cad export``) and its read-back check, through Open CASCADE.

``build_step`` turns a ``lens_model.LensPart`` into a millimetre AP214 STEP file of its nominal solid, in the part frame
(+Z along the element's model axis, S1 vertex at the origin), and checks the file it wrote by reading it back.

Construction:

* a rotationally symmetric part (round outline, rotational surfaces, round own edges) is its closed meridian
  half-section (front profile, the flat annulus beyond an own edge, the cylindrical rim, the back profile and the axis)
  turned once about the axis;
* any other part (a rectangular outline, a cylindrical surface) is the outline prism cut by the half-space above the
  front surface and the one below the back surface, each a tool solid: a profile turned about the axis (a rotational
  surface) or swept along a cylindrical surface's straight axis.

Each profile is exact where Open CASCADE has the curve: a plane is a line (``PLANE``), a sphere or a circular cylinder a
circle with the stated centre and radius (``SPHERICAL_SURFACE``, ``CYLINDRICAL_SURFACE``), a pure conic an ellipse,
parabola or hyperbola (``SURFACE_OF_REVOLUTION`` / ``SURFACE_OF_LINEAR_EXTRUSION`` of that curve; a turned hyperbola is
written as its exact rational quadratic B-spline, which Open CASCADE 7.x readers rebuild correctly) and a pure axicon a
line (``CONICAL_SURFACE``). Anything else (aspheric or linear terms on a curved base) is a cubic B-spline interpolating
the exact sag; its distance from the exact sag along the axis is measured by sampling every knot span densely and must
not exceed ``max_deviation_mm`` (the points are doubled until it does not; ``SURFACE_APPROXIMATION_EXCEEDS_LIMIT``
when even ``MAX_POINTS`` do not). Each such surface is stated as an ``Approximation``. Chamfers are not modelled (the
drawing states them). A diffractive structure is not modelled either: the solid has the base surface and its header's
description says so.

The file is written by ``STEPCAFControl_Writer`` (AP214, millimetres) with the product named as asked, the material id
as its XCAF material and a fixed header (file name as given, ``TIME_STAMP``, originating system ``os-optics-kit
<version>``, empty author and organisation), so the same part gives the same bytes in any process.

The check (``check_step``) reads the bytes back with an independent ``STEPControl_Reader`` and states: the header
(file name, product, material, millimetres, ASCII); the number of solids, whether the solid is valid
(``BRepCheck_Analyzer``) and closed (no free edge); its volume against the nominal volume (``nominal_volume_mm3``: the
part's thickness integrated over the outline by Gauss-Legendre quadrature), the solid's volume measured by lines
parallel to the axis at the quadrature's points (their chords inside the solid against the part's thickness there, the
largest difference stated too: Open CASCADE's own volume integration strays by some 1e-6 on some faces); the centre
thickness where the axis line pierces it; the bounding box against the outline (and the rim radius of a round part);
per surface the STEP surface type of its faces (and of a swept face's meridian curve), a sphere's or cylinder's
radius and centre, and the largest distance along the axis between its faces and the exact sag, sampled on the faces
read back (at most ``EXACT_SURFACE_TOLERANCE_MM`` for a surface written exactly). ``ok`` is true when no ``problems``
were found.

Geometry ``build_step`` refuses (``StepUnsupported``, nothing written): an outline other than a circle or rectangle, a
cylinder axis other than X or Y, an own edge whose shape does not fit its surface (a rectangle on a rotational surface,
a circle on a cylindrical one) unless the outline lies inside it, a profile undefined somewhere inside the outline, a
part whose surfaces meet or cross inside the outline or at its rim, and a surface the B-spline cannot hold within the
limit. ``OCP`` is imported inside the functions only.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math
from pathlib import Path
import re
from typing import Any, Callable, Sequence

from .. import _tempdir
from . import lens_model as lm

#: the largest distance (mm, along the axis) between an approximated surface and its exact sag, by default
DEFAULT_MAX_DEVIATION_MM = 1e-4
#: the STEP header's time stamp (fixed: the file depends on its inputs only)
TIME_STAMP = "2026-01-01T00:00:00"
#: the meridian B-spline starts with this many interpolation points and doubles them up to ``MAX_POINTS``
START_POINTS = 33
MAX_POINTS = 4097
#: samples per knot span when the B-spline's deviation is measured
SPAN_SAMPLES = 16
#: lengths the read-back must reproduce exactly (centre thickness, outline, exact radii), mm
LENGTH_TOLERANCE_MM = 1e-6
#: relative tolerance of the read-back volume, plus each approximated surface's deviation times the outline area
VOLUME_RELATIVE_TOLERANCE = 1e-9
#: an exact sphere or cylinder read back keeps its radius to this share of it (at least this many mm)
RADIUS_RELATIVE_TOLERANCE = 1e-9
#: a surface's exact faces read back may differ from its sag by this much (mm)
EXACT_SURFACE_TOLERANCE_MM = 1e-7
#: the least glass thickness inside the outline and at its rim (mm)
MIN_THICKNESS_MM = 1e-6

_STEP_TYPES = {"GeomAbs_Plane": "PLANE", "GeomAbs_Cylinder": "CYLINDRICAL_SURFACE", "GeomAbs_Cone": "CONICAL_SURFACE",
               "GeomAbs_Sphere": "SPHERICAL_SURFACE", "GeomAbs_Torus": "TOROIDAL_SURFACE",
               "GeomAbs_BezierSurface": "BEZIER_SURFACE", "GeomAbs_BSplineSurface": "B_SPLINE_SURFACE_WITH_KNOTS",
               "GeomAbs_SurfaceOfRevolution": "SURFACE_OF_REVOLUTION",
               "GeomAbs_SurfaceOfExtrusion": "SURFACE_OF_LINEAR_EXTRUSION", "GeomAbs_OffsetSurface": "OFFSET_SURFACE"}
_STEP_CURVES = {"GeomAbs_Line": "LINE", "GeomAbs_Circle": "CIRCLE", "GeomAbs_Ellipse": "ELLIPSE",
                "GeomAbs_Hyperbola": "HYPERBOLA", "GeomAbs_Parabola": "PARABOLA",
                "GeomAbs_BezierCurve": "BEZIER_CURVE", "GeomAbs_BSplineCurve": "B_SPLINE_CURVE_WITH_KNOTS"}


class StepUnsupported(Exception):
    """The part's geometry cannot be written as a STEP solid: a stable ``code`` and, when one surface is the cause, its
    ``surface_id``; the message is ``str(exc)``."""

    def __init__(self, code: str, message: str, surface_id: str | None = None):
        super().__init__(message)
        self.code = code
        self.surface_id = surface_id


@dataclass(frozen=True)
class StepResult:
    """The STEP file (``data``), every surface it holds approximately, the STEP surface type written per surface id
    (the type of the face at the surface's vertex) and the read-back ``check``."""

    data: bytes
    approximations: tuple[lm.Approximation, ...]
    surfaces: dict[str, str]
    check: dict[str, Any]


def build_step(part: lm.LensPart, *, product_name: str, file_name: str,
               max_deviation_mm: float = DEFAULT_MAX_DEVIATION_MM) -> StepResult:
    """The STEP file of ``part``'s nominal solid, named ``product_name`` (the XCAF product) and ``file_name`` (the
    header's FILE_NAME), read back and checked. Raises ``StepUnsupported`` for geometry it cannot write and
    ``workflow_common.WorkflowError`` (``CAD_BACKEND_MISSING``) without Open CASCADE."""

    if not (isinstance(max_deviation_mm, (int, float)) and math.isfinite(max_deviation_mm) and max_deviation_mm > 0):
        raise ValueError(f"max_deviation_mm must be a positive number, not {max_deviation_mm!r}")
    from . import occ

    occ.require()
    validate(part)
    with occ._quiet():
        try:
            shape, built = _solid(part, float(max_deviation_mm))
            data = _write(shape, part, product_name, file_name)
        except StepUnsupported:
            raise
        except Exception as exc:  # an Open CASCADE failure (Standard_Failure and its kind) is the part's problem
            if not type(exc).__module__.startswith("OCP"):
                raise
            raise StepUnsupported("SOLID_CONSTRUCTION_FAILED", f"Open CASCADE could not build the part's solid: "
                                  f"{type(exc).__name__}: {exc}") from exc
    approximations = tuple(b.approximation for b in built.values() if b.approximation is not None)
    check = check_step(data, part, product_name=product_name, file_name=file_name,
                       max_deviation_mm=float(max_deviation_mm), approximations=approximations)
    return StepResult(data=data, approximations=approximations,
                      surfaces={s.surface_id: expected_types(s)[0] for s in part.surfaces}, check=check)


# --------------------------------------------------------------------------------------------------
# Geometry in pure Python: validation and the nominal volume


def _edge_rule(surface: lm.LensSurface, outline: lm.Outline) -> tuple[str, float | None]:
    """How ``surface``'s own edge acts inside ``outline``: ``("none", None)`` (no edge, a plane, or an edge the outline
    lies inside), ``("radial", r)`` (a round edge of a rotational surface: flat beyond radius ``r``), ``("profile", w)``
    (a rectangular edge of a cylindrical surface: flat beyond ``w`` across the straight axis); else StepUnsupported."""

    edge = surface.edge
    if edge is None or surface.is_plane:
        return "none", None
    hx, hy = outline.half_widths
    if edge.shape == lm.CIRCLE:
        if edge.half_widths[0] >= outline.radius:
            return "none", None
        if surface.rotational:
            return "radial", edge.half_widths[0]
    elif edge.shape == lm.RECTANGLE:
        ex, ey = edge.half_widths
        if ex >= hx and ey >= hy:  # the outline (a circle's bounding square included) lies inside the rectangle
            return "none", None
        if surface.cylinder_axis == "X":
            return ("none", None) if ey >= hy else ("profile", ey)
        if surface.cylinder_axis == "Y":
            return ("none", None) if ex >= hx else ("profile", ex)
    else:
        raise StepUnsupported("EDGE_SHAPE_UNSUPPORTED", f"surface {surface.surface_id}: own edge shape {edge.shape!r} "
                              "is neither a circle nor a rectangle", surface.surface_id)
    kind = "rotational" if surface.rotational else f"cylindrical (straight along {surface.cylinder_axis})"
    raise StepUnsupported("EDGE_SHAPE_UNSUPPORTED", f"surface {surface.surface_id}: a {edge.shape.lower()} own edge "
                          f"inside the outline of a {kind} surface makes a flat region the STEP writer does not build",
                          surface.surface_id)


def _profile_extent(surface: lm.LensSurface, outline: lm.Outline) -> float:
    """The largest profile coordinate (``rho``) the outline reaches on ``surface``."""

    hx, hy = outline.half_widths
    if surface.cylinder_axis == "X":
        return hy
    if surface.cylinder_axis == "Y":
        return hx
    return outline.radius


def _grid(outline: lm.Outline, n: int) -> list[tuple[float, float]]:
    """Points over the outline (a quarter: every supported part is symmetric in x and y), its boundary included."""

    hx, hy = outline.half_widths
    points = []
    if outline.shape == lm.CIRCLE:
        for i in range(n + 1):
            r = hx * i / n
            for j in range(n + 1):
                phi = 0.5 * math.pi * j / n
                points.append((r * math.cos(phi), r * math.sin(phi)))
    else:
        for i in range(n + 1):
            for j in range(n + 1):
                points.append((hx * i / n, hy * j / n))
    return points


def _boundary(outline: lm.Outline, n: int) -> list[tuple[float, float]]:
    hx, hy = outline.half_widths
    if outline.shape == lm.CIRCLE:
        return [(hx * math.cos(0.5 * math.pi * j / n), hx * math.sin(0.5 * math.pi * j / n)) for j in range(n + 1)]
    return [(hx, hy * j / n) for j in range(n + 1)] + [(hx * i / n, hy) for i in range(n + 1)]


def validate(part: lm.LensPart) -> None:
    """Refuse (``StepUnsupported``) a part ``build_step`` cannot write: see the module docstring. Pure Python."""

    outline = part.outline
    if outline.shape not in (lm.CIRCLE, lm.RECTANGLE):
        raise StepUnsupported("OUTLINE_SHAPE_UNSUPPORTED", f"outline shape {outline.shape!r} is neither a circle nor a "
                              "rectangle")
    if not all(math.isfinite(h) and h > 0 for h in outline.half_widths):
        raise StepUnsupported("OUTLINE_INVALID", f"outline half widths {outline.half_widths} are not positive")
    for surface in part.surfaces:
        if surface.cylinder_axis not in (None, "X", "Y"):
            raise StepUnsupported("CYLINDER_AXIS_UNSUPPORTED", f"surface {surface.surface_id}: cylinder axis "
                                  f"{surface.cylinder_axis!r} is neither X nor Y", surface.surface_id)
        extent = _profile_extent(surface, outline)
        _, edge = _edge_rule(surface, outline)
        reach = extent if edge is None else min(edge, extent)
        if surface.profile_sag(reach) is None:
            raise StepUnsupported("PROFILE_UNDEFINED_INSIDE_OUTLINE", f"surface {surface.surface_id}: its sag is not "
                                  f"defined out to {reach:g} mm (the conic base ends at {surface.domain_rho():g} mm), "
                                  "inside the outline", surface.surface_id)
    if part.rotational:
        radius = outline.half_widths[0]
        breaks = sorted({0.0, radius} | {e for s in part.surfaces for e in [_edge_rule(s, outline)[1]]
                                         if e is not None and e < radius})
        inside = [(r, 0.0) for r in _subdivide(breaks, 400)]
        rim = [(radius, 0.0)]
    else:
        inside = _grid(outline, 100)
        rim = _boundary(outline, 400)
    for x, y in inside + rim:
        t = part.thickness_at(x, y)
        if t is None:
            raise StepUnsupported("PROFILE_UNDEFINED_INSIDE_OUTLINE", f"the part's sag is not defined at x={x:g}, "
                                  f"y={y:g} mm inside the outline")
        if t < MIN_THICKNESS_MM:
            at_rim = (x, y) in rim
            code = "EDGE_THICKNESS_NOT_POSITIVE" if at_rim else "SURFACES_INTERSECT"
            where = "at the rim" if at_rim else "inside the outline"
            raise StepUnsupported(code, f"the glass is {t:.6g} mm thick at x={x:g}, y={y:g} mm {where}: the front and "
                                  "back surfaces meet or cross, so they bound no solid")


def _subdivide(breaks: Sequence[float], n: int) -> list[float]:
    values = []
    for a, b in zip(breaks, breaks[1:]):
        values += [a + (b - a) * i / n for i in range(n)]
    return values + [breaks[-1]]


@lru_cache(maxsize=None)
def _gauss_legendre(n: int) -> tuple[tuple[float, float], ...]:
    """Nodes and weights of the n-point Gauss-Legendre rule on [-1, 1]."""

    nodes = []
    for i in range(1, n + 1):
        x = math.cos(math.pi * (i - 0.25) / (n + 0.5))
        for _ in range(100):
            p0, p1 = 1.0, x
            for k in range(2, n + 1):
                p0, p1 = p1, ((2 * k - 1) * x * p1 - (k - 1) * p0) / k
            dp = n * (x * p1 - p0) / (x * x - 1.0)
            step = p1 / dp
            x -= step
            if abs(step) < 1e-16:
                break
        nodes.append((x, 2.0 / ((1.0 - x * x) * dp * dp)))
    return tuple(nodes)


def _integrate(f: Callable[[float], float], breaks: Sequence[float], panels: int = 32, order: int = 8) -> float:
    """``f`` integrated over [breaks[0], breaks[-1]], composite Gauss-Legendre with ``panels`` panels between
    consecutive breaks (where ``f`` may have a kink)."""

    rule = _gauss_legendre(order)
    total = 0.0
    for a, b in zip(breaks, breaks[1:]):
        h = (b - a) / panels
        for p in range(panels):
            mid = a + (p + 0.5) * h
            total += sum(w * f(mid + 0.5 * h * x) for x, w in rule) * 0.5 * h
    return total


def _sag(surface: lm.LensSurface, x: float, y: float) -> float:
    value = surface.sag(x, y)
    if value is None:
        raise StepUnsupported("PROFILE_UNDEFINED_INSIDE_OUTLINE", f"surface {surface.surface_id}: its sag is not "
                              f"defined at x={x:g}, y={y:g} mm", surface.surface_id)
    return value


def _sag_integral(surface: lm.LensSurface, outline: lm.Outline) -> float:
    """The surface's sag (flat holds included) integrated over the outline (mm^3), split where its own edge makes a
    kink."""

    hx, hy = outline.half_widths
    rule, edge = _edge_rule(surface, outline)
    if surface.cylinder_axis is not None:
        # the sag depends on one coordinate (u, across the straight axis); the other spans the outline
        along_x = surface.cylinder_axis == "X"
        across, along = (hy, hx) if along_x else (hx, hy)
        cut = edge if rule == "profile" else None

        def s(u: float) -> float:
            return _sag(surface, 0.0, u) if along_x else _sag(surface, u, 0.0)

        if outline.shape == lm.RECTANGLE:
            breaks = {0.0, across} | ({cut} if cut is not None and cut < across else set())
            return 4.0 * along * _integrate(s, sorted(breaks))
        # a round outline of radius R: u = R sin(theta), chord 2 R cos(theta)
        radius = hx
        thetas = {0.0, 0.5 * math.pi} | ({math.asin(cut / radius)} if cut is not None and cut < radius else set())
        return 4.0 * radius * radius * _integrate(lambda t: math.cos(t) ** 2 * s(radius * math.sin(t)), sorted(thetas))
    radial = edge if rule == "radial" else None
    if outline.shape == lm.CIRCLE:
        radius = hx
        breaks = {0.0, radius} | ({radial} if radial is not None and radial < radius else set())
        return 2.0 * math.pi * _integrate(lambda r: r * _sag(surface, r, 0.0), sorted(breaks))

    # a rotational surface over a rectangle: 4 times the quarter, split along the edge's circle
    def inner(x: float) -> float:
        breaks = {0.0, hy}
        if radial is not None and x < radial and math.sqrt(radial * radial - x * x) < hy:
            breaks.add(math.sqrt(radial * radial - x * x))
        return _integrate(lambda y: _sag(surface, x, y), sorted(breaks), panels=8)

    x_breaks = {0.0, hx} | ({radial} if radial is not None and radial < hx else set())
    return 4.0 * _integrate(inner, sorted(x_breaks), panels=8)


def nominal_volume_mm3(part: lm.LensPart) -> float:
    """The part's volume: its thickness (``LensPart.thickness_at``: back height minus front height, flat holds
    included) integrated over the outline by composite Gauss-Legendre quadrature split at the own edges. Pure Python."""

    outline = part.outline
    hx, hy = outline.half_widths
    area = math.pi * hx * hx if outline.shape == lm.CIRCLE else 4.0 * hx * hy
    return (area * (part.back.vertex_z_mm - part.front.vertex_z_mm) + _sag_integral(part.back, outline)
            - _sag_integral(part.front, outline))


def _outline_area(outline: lm.Outline) -> float:
    hx, hy = outline.half_widths
    return math.pi * hx * hx if outline.shape == lm.CIRCLE else 4.0 * hx * hy


def _slope(surface: lm.LensSurface, rho: float) -> tuple[float, float]:
    """A tangent (d rho, d sag) of the profile at ``rho >= 0`` (scaled so a vertical tangent stays finite)."""

    c, k = surface.curvature, surface.conic
    root = math.sqrt(max(0.0, 1.0 - (1.0 + k) * c * c * rho * rho))
    poly = surface.linear
    power = rho * rho * rho
    for i, a in enumerate(surface.coefficients):
        poly += (4 + 2 * i) * a * power
        power *= rho * rho
    return root, c * rho + root * poly


# --------------------------------------------------------------------------------------------------
# Construction (Open CASCADE)


@dataclass(frozen=True)
class _Plane:
    """The plane a profile is drawn in: profile coordinate ``t`` along ``tdir`` from ``origin``, height ``z``."""

    origin: tuple[float, float, float]
    tdir: tuple[float, float, float]
    normal: tuple[float, float, float]

    def point(self, t: float, z: float) -> Any:
        from OCP.gp import gp_Pnt

        ox, oy, oz = self.origin
        dx, dy, _ = self.tdir
        return gp_Pnt(ox + t * dx, oy + t * dy, oz + z)

    def coordinate(self, p: Any) -> tuple[float, float]:
        ox, oy, oz = self.origin
        dx, dy, _ = self.tdir
        return (p.X() - ox) * dx + (p.Y() - oy) * dy, p.Z() - oz


@dataclass
class _Built:
    """The approximation a surface was written with (``None``: exact)."""

    approximation: lm.Approximation | None = None


def _dir(v: tuple[float, float, float]) -> Any:
    from OCP.gp import gp_Dir

    return gp_Dir(*v)


def _scaled(v: tuple[float, float, float], s: float) -> tuple[float, float, float]:
    return (v[0] * s, v[1] * s, v[2] * s)


def _trimmed(curve: Any, gp_curve: Any, plane: _Plane, surface: lm.LensSurface, t0: float, t1: float,
             periodic: bool) -> Any:
    """``curve`` (a Geom conic holding ``gp_curve``) trimmed between the profile points at ``t0`` and ``t1``: of the
    two arcs of a closed curve the one whose middle lies between them on the profile."""

    from OCP.ElCLib import ElCLib
    from OCP.Geom import Geom_TrimmedCurve

    p0 = plane.point(t0, surface.vertex_z_mm + _profile(surface, t0))
    p1 = plane.point(t1, surface.vertex_z_mm + _profile(surface, t1))
    u0, u1 = sorted((ElCLib.Parameter_s(gp_curve, p0), ElCLib.Parameter_s(gp_curve, p1)))
    candidates = [(u0, u1)] + ([(u1, u0 + 2.0 * math.pi)] if periodic else [])
    for a, b in candidates:
        trimmed = Geom_TrimmedCurve(curve, a, b, True)
        t, z = plane.coordinate(trimmed.Value(0.5 * (trimmed.FirstParameter() + trimmed.LastParameter())))
        lo, hi = min(t0, t1), max(t0, t1)
        if lo - 1e-9 <= t <= hi + 1e-9 and abs(z - surface.vertex_z_mm - _profile(surface, t)) < 1e-6:
            return trimmed
    raise StepUnsupported("SOLID_CONSTRUCTION_FAILED", f"surface {surface.surface_id}: the exact conic profile could "
                          "not be trimmed to the part", surface.surface_id)


def _profile(surface: lm.LensSurface, t: float) -> float:
    value = surface.profile_sag(abs(t))
    if value is None:
        raise StepUnsupported("PROFILE_UNDEFINED_INSIDE_OUTLINE", f"surface {surface.surface_id}: its sag is not "
                              f"defined at {abs(t):g} mm from its axis", surface.surface_id)
    return value


def _conic_curve(surface: lm.LensSurface, plane: _Plane, t0: float, t1: float) -> tuple[Any, str]:
    """The exact meridian curve of a sphere or pure conic between profile coordinates ``t0`` and ``t1``."""

    from OCP.Geom import Geom_Circle, Geom_Ellipse, Geom_Hyperbola, Geom_Parabola
    from OCP.gp import gp_Ax2, gp_Circ, gp_Elips, gp_Hypr, gp_Parab

    radius, k = float(surface.radius_text), surface.conic  # type: ignore[arg-type]
    vz = surface.vertex_z_mm
    up = (0.0, 0.0, 1.0)
    if k == 0.0:
        centre = plane.point(0.0, vz + radius)
        circle = gp_Circ(gp_Ax2(centre, _dir(plane.normal), _dir(up)), abs(radius))
        return _trimmed(Geom_Circle(circle), circle, plane, surface, t0, t1, True), "CIRCLE"
    m = 1.0 + k
    if m == 0.0:  # parabola z = rho^2 / (2 R): focal length |R| / 2, opening toward the centre of curvature
        axis = gp_Ax2(plane.point(0.0, vz), _dir(plane.normal), _dir(_scaled(up, math.copysign(1.0, radius))))
        parab = gp_Parab(axis, abs(radius) / 2.0)
        return _trimmed(Geom_Parabola(parab), parab, plane, surface, t0, t1, False), "PARABOLA"
    centre = plane.point(0.0, vz + radius / m)
    if m > 0.0:  # an ellipse with semi-axes |R| / m along the axis and |R| / sqrt(m) across
        along, across = abs(radius) / m, abs(radius) / math.sqrt(m)
        if along >= across:  # prolate: the major axis along the optical axis
            axes = gp_Ax2(centre, _dir(plane.normal), _dir(up))
        else:
            # oblate: the major axis across. The frame is chosen so that the vertex lies at parameter 3 pi / 2: with the
            # vertex at pi / 2, Open CASCADE's STEP reader rebuilds the turned face with an empty meridian range.
            tx, ty, _ = plane.tdir
            normal = _scaled((ty, -tx, 0.0), math.copysign(1.0, radius))  # sign(R) (tdir x up)
            axes = gp_Ax2(centre, _dir(normal), _dir(plane.tdir))
        elips = gp_Elips(axes, max(along, across), min(along, across))
        return _trimmed(Geom_Ellipse(elips), elips, plane, surface, t0, t1, True), "ELLIPSE"
    # a hyperbola: transverse semi-axis |R| / |m| along the axis (the branch toward the vertex), conjugate |R| / sqrt|m|
    toward_vertex = _scaled(up, math.copysign(1.0, radius))
    hypr = gp_Hypr(gp_Ax2(centre, _dir(plane.normal), _dir(toward_vertex)), abs(radius) / -m,
                   abs(radius) / math.sqrt(-m))
    return _trimmed(Geom_Hyperbola(hypr), hypr, plane, surface, t0, t1, False), "HYPERBOLA"


def _bspline(surface: lm.LensSurface, plane: _Plane, t0: float, t1: float,
             max_deviation_mm: float) -> tuple[Any, float, int]:
    """A cubic B-spline interpolating the exact profile between ``t0`` and ``t1`` (with its end tangents), with the
    most points needed to keep its axial distance from the sag within ``max_deviation_mm``: (curve, measured largest
    distance, samples)."""

    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.collections import HArray1_gp_Pnt
    from OCP.gp import gp_Vec

    vz = surface.vertex_z_mm

    def tangent(t: float) -> Any:
        dr, dz = _slope(surface, abs(t))
        dt = dr
        dz = dz if t >= 0.0 else -dz
        if t == 0.0 and t1 <= 0.0:  # a left half ending at the axis: the slope on that side
            dz = -_slope(surface, 0.0)[1]
        length = math.hypot(dt, dz)
        dx, dy, _ = plane.tdir
        return gp_Vec(dt / length * dx, dt / length * dy, dz / length)

    count = START_POINTS
    worst, samples = math.inf, 0
    while count <= MAX_POINTS:
        points = HArray1_gp_Pnt(1, count)
        for i in range(count):
            t = t0 + (t1 - t0) * i / (count - 1)
            if i == count - 1:
                t = t1
            points.SetValue(i + 1, plane.point(t, vz + _profile(surface, t)))
        interpolate = GeomAPI_Interpolate(points, False, 1e-12)
        interpolate.Load(tangent(t0), tangent(t1), True)
        interpolate.Perform()
        if not interpolate.IsDone():
            raise StepUnsupported("SOLID_CONSTRUCTION_FAILED", f"surface {surface.surface_id}: the B-spline profile "
                                  "could not be interpolated", surface.surface_id)
        curve = interpolate.Curve()
        worst, samples = _curve_deviation(curve, surface, plane, t0, t1)
        if worst <= max_deviation_mm:
            return curve, worst, samples
        count = 2 * count - 1
    raise StepUnsupported("SURFACE_APPROXIMATION_EXCEEDS_LIMIT", f"surface {surface.surface_id}: a B-spline profile "
                          f"of {MAX_POINTS} points still lies {worst:.3g} mm from the exact sag (limit "
                          f"{max_deviation_mm:g} mm)", surface.surface_id)


def _curve_deviation(curve: Any, surface: lm.LensSurface, plane: _Plane, t0: float, t1: float) -> tuple[float, int]:
    """The largest axial distance between ``curve`` and the exact profile, sampled ``SPAN_SAMPLES`` times per knot
    span (knots included)."""

    lo, hi = min(t0, t1), max(t0, t1)
    worst, samples = 0.0, 0
    knots = [curve.Knot(i) for i in range(1, curve.NbKnots() + 1)]
    for a, b in zip(knots, knots[1:]):
        for j in range(SPAN_SAMPLES + 1):
            t, z = plane.coordinate(curve.Value(a + (b - a) * j / SPAN_SAMPLES))
            samples += 1
            exact = surface.profile_sag(abs(t))
            if t < lo - 1e-9 or t > hi + 1e-9 or exact is None:
                return math.inf, samples
            worst = max(worst, abs(z - surface.vertex_z_mm - exact))
    return worst, samples


def _kind(surface: lm.LensSurface) -> str:
    if surface.is_plane:
        return "PLANE"
    if surface.linear_text is not None and surface.radius_text is None and not surface.coefficients_text:
        return "AXICON"
    if surface.radius_text is not None and not surface.coefficients_text and surface.linear_text is None:
        return "CONIC"  # a sphere when the conic is 0
    return "FREE"


def _curve_edges(surface: lm.LensSurface, plane: _Plane, t0: float, t1: float, max_deviation_mm: float,
                 built: _Built) -> list[Any]:
    """Edges of the exact profile from ``t0`` to ``t1`` (one side of the axis, or across it when the profile is smooth
    there), recording in ``built`` how they hold the surface."""

    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

    vz = surface.vertex_z_mm
    kind = _kind(surface)
    if t0 < 0.0 < t1 and kind in ("AXICON", "FREE") and surface.linear_text is not None:
        # a linear term has a kink on the axis: one piece per side
        return (_curve_edges(surface, plane, t0, 0.0, max_deviation_mm, built)
                + _curve_edges(surface, plane, 0.0, t1, max_deviation_mm, built))
    if kind in ("PLANE", "AXICON"):
        edge = BRepBuilderAPI_MakeEdge(plane.point(t0, vz + _profile(surface, t0)),
                                       plane.point(t1, vz + _profile(surface, t1))).Edge()
        return [edge]
    if kind == "CONIC":
        curve, name = _conic_curve(surface, plane, t0, t1)
        if name == "HYPERBOLA" and surface.rotational:
            # the same arc as its exact rational quadratic B-spline: Open CASCADE 7.x readers (FreeCAD 1.0, gmsh) drop
            # or corrupt a turned HYPERBOLA (a swept one reads well)
            from OCP.GeomConvert import GeomConvert

            curve = GeomConvert.CurveToBSplineCurve_s(curve)
        return [BRepBuilderAPI_MakeEdge(curve).Edge()]
    curve, worst, samples = _bspline(surface, plane, t0, t1, max_deviation_mm)
    method = "BSPLINE_MERIDIAN" if surface.rotational else "BSPLINE_EXTRUSION"
    previous = built.approximation
    if previous is not None:
        worst, samples = max(worst, previous.max_deviation_mm), samples + previous.samples
    built.approximation = lm.Approximation(surface.surface_id, method, worst, samples)
    return [BRepBuilderAPI_MakeEdge(curve).Edge()]


def expected_types(surface: lm.LensSurface) -> tuple[str, str | None]:
    """The STEP surface type ``build_step`` writes for ``surface`` (the face at its vertex) and, for a swept surface
    (``SURFACE_OF_REVOLUTION``, ``SURFACE_OF_LINEAR_EXTRUSION``), the STEP type of its meridian curve. Pure Python."""

    kind = _kind(surface)
    if kind == "PLANE":
        return "PLANE", None
    if kind == "AXICON":
        return ("CONICAL_SURFACE" if surface.rotational else "PLANE"), None
    if kind == "CONIC" and surface.conic == 0.0:
        return ("SPHERICAL_SURFACE" if surface.rotational else "CYLINDRICAL_SURFACE"), None
    swept = "SURFACE_OF_REVOLUTION" if surface.rotational else "SURFACE_OF_LINEAR_EXTRUSION"
    if kind == "CONIC":
        m = 1.0 + surface.conic
        if m < 0.0 and surface.rotational:  # the exact rational B-spline of the hyperbola (``_curve_edges``)
            return swept, "B_SPLINE_CURVE_WITH_KNOTS"
        return swept, "PARABOLA" if m == 0.0 else ("ELLIPSE" if m > 0.0 else "HYPERBOLA")
    return swept, "B_SPLINE_CURVE_WITH_KNOTS"


def _meridian(surface: lm.LensSurface, outline: lm.Outline, plane: _Plane, t_end: float, two_sided: bool,
              max_deviation_mm: float, built: _Built) -> tuple[list[Any], float]:
    """The surface's profile edges from the axis (or from ``-t_end``) to ``t_end``: the exact or approximated curve
    out to its own edge, then flat. Returns the edges and the height at ``t_end``."""

    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

    vz = surface.vertex_z_mm
    _, edge = _edge_rule(surface, outline)
    t_curve = t_end if edge is None else min(edge, t_end)
    if surface.profile_sag(t_curve) is None:  # a tool reaching past the outline: curve to the outline, then flat
        t_curve = _profile_extent(surface, outline)
    z_flat = vz + _profile(surface, t_curve)
    t0 = -t_curve if two_sided else 0.0
    edges = _curve_edges(surface, plane, t0, t_curve, max_deviation_mm, built)
    if t_curve < t_end:
        edges.append(BRepBuilderAPI_MakeEdge(plane.point(t_curve, z_flat), plane.point(t_end, z_flat)).Edge())
        if two_sided:
            edges.insert(0, BRepBuilderAPI_MakeEdge(plane.point(-t_end, z_flat), plane.point(-t_curve, z_flat)).Edge())
    return edges, z_flat


def _wire(edges: Sequence[Any]) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire

    maker = BRepBuilderAPI_MakeWire()
    for edge in edges:
        maker.Add(edge)
        if not maker.IsDone():
            raise StepUnsupported("SOLID_CONSTRUCTION_FAILED", "the part's section does not close")
    return maker.Wire()


def _face(edges: Sequence[Any]) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace

    maker = BRepBuilderAPI_MakeFace(_wire(edges), True)
    if not maker.IsDone():
        raise StepUnsupported("SOLID_CONSTRUCTION_FAILED", "the part's section is not a planar face")
    return maker.Face()


def _line(plane: _Plane, a: tuple[float, float], b: tuple[float, float]) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

    return BRepBuilderAPI_MakeEdge(plane.point(*a), plane.point(*b)).Edge()


def _revolve(face: Any) -> Any:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.gp import gp_Ax1, gp_Pnt

    return BRepPrimAPI_MakeRevol(face, gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), _dir((0.0, 0.0, 1.0))), 2.0 * math.pi).Shape()


def _solids(shape: Any) -> list[Any]:
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    found = []
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    while explorer.More():
        found.append(TopoDS.Solid(explorer.Current()))
        explorer.Next()
    return found


XZ = _Plane((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))


def _solid(part: lm.LensPart, max_deviation_mm: float) -> tuple[Any, dict[str, _Built]]:
    from OCP.BRepCheck import BRepCheck_Analyzer

    built = {surface.surface_id: _Built() for surface in part.surfaces}
    shape = _rotational(part, max_deviation_mm, built) if part.rotational else _cut(part, max_deviation_mm, built)
    solids = _solids(shape)
    if len(solids) != 1 or not BRepCheck_Analyzer(solids[0]).IsValid():
        raise StepUnsupported("SOLID_CONSTRUCTION_FAILED", f"Open CASCADE built {len(solids)} solids, not one valid "
                              "solid, from the part's surfaces")
    return solids[0], built


def _rotational(part: lm.LensPart, max_deviation_mm: float, built: dict[str, _Built]) -> Any:
    """The meridian half-section (x >= 0 in the XZ plane) turned once about Z."""

    radius = part.outline.half_widths[0]
    front, back = part.front, part.back
    front_edges, zf = _meridian(front, part.outline, XZ, radius, False, max_deviation_mm, built[front.surface_id])
    back_edges, zb = _meridian(back, part.outline, XZ, radius, False, max_deviation_mm, built[back.surface_id])
    edges = (front_edges + [_line(XZ, (radius, zf), (radius, zb))] + back_edges[::-1]
             + [_line(XZ, (0.0, back.vertex_z_mm), (0.0, front.vertex_z_mm))])
    return _revolve(_face(edges))


def _cut(part: lm.LensPart, max_deviation_mm: float, built: dict[str, _Built]) -> Any:
    """The outline prism cut by the half-space above the front surface and the one below the back surface."""

    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Pnt

    outline = part.outline
    hx, hy = outline.half_widths
    heights = [z for x, y in _grid(outline, 40) + _boundary(outline, 200)
               for z in (part.front.z(x, y), part.back.z(x, y)) if z is not None]
    span = max(heights) - min(heights)
    z_low, z_high = min(heights) - 1.0 - span, max(heights) + 1.0 + span
    if outline.shape == lm.RECTANGLE:
        prism = BRepPrimAPI_MakeBox(gp_Pnt(-hx, -hy, z_low), gp_Pnt(hx, hy, z_high)).Shape()
    else:
        prism = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, z_low), _dir((0.0, 0.0, 1.0))), hx,
                                         z_high - z_low).Shape()
    margin = max(1.0, 0.05 * outline.radius)
    shape = prism
    for surface, cap in ((part.front, z_high + 1.0), (part.back, z_low - 1.0)):
        tool = _tool(surface, outline, cap, margin, max_deviation_mm, built[surface.surface_id])
        common = BRepAlgoAPI_Common(shape, tool)
        if not common.IsDone():
            raise StepUnsupported("SOLID_CONSTRUCTION_FAILED", f"surface {surface.surface_id}: Open CASCADE could not "
                                  "cut the outline prism with it", surface.surface_id)
        shape = common.Shape()
    return shape


def _tool(surface: lm.LensSurface, outline: lm.Outline, cap: float, margin: float, max_deviation_mm: float,
          built: _Built) -> Any:
    """The solid between ``surface`` (reaching ``margin`` past the outline) and the plane ``z = cap``."""

    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    t_end = _profile_extent(surface, outline) + margin
    if surface.rotational:
        edges, z_end = _meridian(surface, outline, XZ, t_end, False, max_deviation_mm, built)
        edges += [_line(XZ, (t_end, z_end), (t_end, cap)), _line(XZ, (t_end, cap), (0.0, cap)),
                  _line(XZ, (0.0, cap), (0.0, surface.vertex_z_mm))]
        return _revolve(_face(edges))
    hx, hy = outline.half_widths
    if surface.cylinder_axis == "X":  # the profile across Y, in the plane x = -length, swept along +X
        length = hx + margin
        plane = _Plane((-length, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0))
        sweep = gp_Vec(2.0 * length, 0.0, 0.0)
    else:
        length = hy + margin
        plane = _Plane((0.0, -length, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        sweep = gp_Vec(0.0, 2.0 * length, 0.0)
    edges, z_end = _meridian(surface, outline, plane, t_end, True, max_deviation_mm, built)
    edges += [_line(plane, (t_end, z_end), (t_end, cap)), _line(plane, (t_end, cap), (-t_end, cap)),
              _line(plane, (-t_end, cap), (-t_end, z_end))]
    return BRepPrimAPI_MakePrism(_face(edges), sweep).Shape()


# --------------------------------------------------------------------------------------------------
# Writing


def _write(shape: Any, part: lm.LensPart, product_name: str, file_name: str) -> bytes:
    from OCP.APIHeaderSection import APIHeaderSection_MakeHeader
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Controller
    from OCP.TCollection import TCollection_ExtendedString, TCollection_HAsciiString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    from .._version import __version__

    STEPControl_Controller.Init_s()  # defines the write.step.* statics, which a writer reads when it is made
    statics = {"write.step.schema": "AP214IS", "write.step.unit": "MM"}
    saved = {key: Interface_Static.CVal_s(key) for key in statics}
    try:
        for key, value in statics.items():
            Interface_Static.SetCVal_s(key, value)
        doc = TDocStd_Document(TCollection_ExtendedString("XmlXCAF"))
        XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)  # the document's unit, in metres: millimetres
        shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
        label = shapes.AddShape(shape, False)
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(product_name, True))
        text = TCollection_HAsciiString
        XCAFDoc_DocumentTool.MaterialTool_s(doc.Main()).SetMaterial(
            label, text(part.material.material_id), text(""), 0.0, text(""), text(""))
        writer = STEPCAFControl_Writer()
        writer.SetNameMode(True)
        writer.SetMaterialMode(True)
        if not writer.Transfer(doc, STEPControl_AsIs):
            raise StepUnsupported("STEP_WRITE_FAILED", "Open CASCADE could not translate the solid to STEP")
        header = APIHeaderSection_MakeHeader(writer.ChangeWriter().Model())
        header.SetName(text(file_name))
        header.SetTimeStamp(text(TIME_STAMP))
        header.SetAuthorValue(1, text(""))
        header.SetOrganizationValue(1, text(""))
        header.SetOriginatingSystem(text(f"os-optics-kit {__version__}"))
        header.SetAuthorisation(text(""))
        base = [s.surface_id for s in part.surfaces if s.diffractive is not None]
        header.SetDescriptionValue(1, text("nominal lens part, millimetres" + (
            f"; base surface only, without the diffractive structure: {', '.join(base)}" if base else "")))
        with _tempdir.TemporaryDirectory(prefix="os-optics-kit-step-") as folder:
            path = Path(folder) / "part.step"
            if writer.Write(str(path)) != IFSelect_RetDone:
                raise StepUnsupported("STEP_WRITE_FAILED", "Open CASCADE could not write the STEP file")
            written = path.read_bytes()
    finally:
        for key, value in saved.items():
            Interface_Static.SetCVal_s(key, value)
    # Open CASCADE writes the UTF-8 bytes of non-ASCII names as they are; ISO 10303-21 strings are ASCII.
    # It folds the lines at 72 bytes, a long name in the middle, which is no part of the string.
    data = _encode_non_ascii(_STRING.sub(lambda m: m[0].replace(b"\n", b""), written).decode("utf-8"))
    # It leaves the product's description empty.
    return _PRODUCT.sub(lambda m: f"{m[1]}'{_step_string(_description(part))}'", data, count=1).encode("ascii")


_STRING = re.compile(rb"'(?:[^']|'')*'")
#: A PRODUCT entity up to its (empty) description; a line may be folded between any two tokens.
_PRODUCT = re.compile(r"(PRODUCT\(\s*(?:'(?:[^']|'')*'\s*,\s*){2})''")


def _description(part: lm.LensPart) -> str:
    return f"part {part.part_id}, element {part.element_id}"


# --------------------------------------------------------------------------------------------------
# Read-back check


def _r(value: float) -> float:
    return float(f"{value:.12g}")


def _read(data: bytes) -> Any:
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    with _tempdir.TemporaryDirectory(prefix="os-optics-kit-step-") as folder:
        path = Path(folder) / "part.step"
        path.write_bytes(data)
        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone:
            return None
        reader.TransferRoots()
        return reader.OneShape()


def _faces(shape: Any) -> list[Any]:
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    found = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        found.append(TopoDS.Face(explorer.Current()))
        explorer.Next()
    return found


def _face_points(face: Any, adaptor: Any, step_type: str) -> list[tuple[float, float, float]]:
    """Points on ``face`` (inside its boundary) on a grid over its parameter box, dense along a meridian."""

    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    from OCP.gp import gp_Pnt2d

    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    nu, nv = 48, 48
    if step_type == "SURFACE_OF_REVOLUTION":
        nu, nv = 12, 600
    elif step_type == "SURFACE_OF_LINEAR_EXTRUSION":
        nu, nv = 600, 12
    points = []
    for i in range(nu + 1):
        u = umin + (umax - umin) * i / nu
        for j in range(nv + 1):
            v = vmin + (vmax - vmin) * j / nv
            if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1e-9).State() in (TopAbs_IN, TopAbs_ON):
                p = adaptor.Value(u, v)
                points.append((p.X(), p.Y(), p.Z()))
    return points


def _on_rim(outline: lm.Outline, x: float, y: float) -> bool:
    hx, hy = outline.half_widths
    if outline.shape == lm.CIRCLE:
        return abs(math.hypot(x, y) - hx) <= LENGTH_TOLERANCE_MM
    return abs(abs(x) - hx) <= LENGTH_TOLERANCE_MM or abs(abs(y) - hy) <= LENGTH_TOLERANCE_MM


def _deviation(surface: lm.LensSurface, points: Sequence[tuple[float, float, float]]) -> float:
    """The largest distance of ``points`` from the surface, along its normal to first order (the axial distance times
    the cosine of the slope): where the profile turns vertical (a hemisphere's rim) a sub-nanometre radial offset is
    no large axial one."""

    worst = 0.0
    for x, y, z in points:
        exact = surface.z(x, y)
        if exact is None:
            return math.inf
        dr, dz = _slope(surface, surface.rho(x, y))
        length = math.hypot(dr, dz)
        worst = max(worst, abs(z - exact) * (abs(dr) / length if length > 0.0 else 1.0))
    return worst


def _beyond_edge(surface: lm.LensSurface, outline: lm.Outline, points: Sequence[tuple[float, float, float]]) -> bool:
    """Whether every point lies in the flat region beyond the surface's own edge."""

    rule, edge = _edge_rule(surface, outline)
    if edge is None:
        return False
    return all(surface.rho(x, y) >= edge - LENGTH_TOLERANCE_MM for x, y, _ in points)


def check_step(data: bytes, part: lm.LensPart, *, product_name: str, file_name: str,
               max_deviation_mm: float = DEFAULT_MAX_DEVIATION_MM,
               approximations: Sequence[lm.Approximation] = ()) -> dict[str, Any]:
    """Read ``data`` back with an independent ``STEPControl_Reader`` and check it against ``part`` (see the module
    docstring): ``{"ok": bool, "problems": [str, ...], ...facts}``. ``approximations``: the surfaces written
    approximately (their measured deviations widen the volume and thickness tolerances); every other surface must be
    read back exact."""

    from . import occ

    occ.require()
    approximated = {a.surface_id: a for a in approximations}
    with occ._quiet():
        return _check(data, part, approximated, max_deviation_mm, product_name, file_name)


def _check(data: bytes, part: lm.LensPart, approximated: dict[str, lm.Approximation], max_deviation_mm: float,
           product_name: str, file_name: str) -> dict[str, Any]:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepCheck import BRepCheck_Analyzer

    problems: list[str] = []
    check: dict[str, Any] = {"reader": "STEPControl_Reader", "unit": "mm"}
    # without the white space between the tokens, where a line may be folded
    text = re.sub(r"('(?:[^']|'')*')|\s+", lambda m: m[1] or "", data.decode("ascii", errors="replace"))
    check["header"] = {
        "ascii": data.isascii(),
        "file_name": f"FILE_NAME('{_step_string(file_name)}'" in text,
        "product": f"PRODUCT('{_step_string(product_name)}'" in text,
        "unit_mm": "SI_UNIT(.MILLI.,.METRE.)" in text,
        "part": f"'{_step_string(_description(part))}',(" in text,
        "material": f"DESCRIPTIVE_REPRESENTATION_ITEM('{_step_string(part.material.material_id)}'" in text}
    for key, found in check["header"].items():
        if not found:
            problems.append(f"HEADER_MISMATCH: the file does not state the expected {key.replace('_', ' ')}")
    shape = _read(data)
    solids = [] if shape is None else _solids(shape)
    check["solids"] = len(solids)
    if len(solids) != 1:
        problems.append(f"SOLID_COUNT: the file holds {len(solids)} solids, not one")
        return _finish(check, problems)
    solid = solids[0]
    check["valid"] = bool(BRepCheck_Analyzer(solid).IsValid())
    if not check["valid"]:
        problems.append("SOLID_INVALID: BRepCheck_Analyzer finds the solid read back invalid")
    check["closed"] = _closed(solid)
    if not check["closed"]:
        problems.append("SOLID_NOT_CLOSED: the solid read back has free edges")

    # volume and thickness, by rays parallel to the axis through the solid read back
    rays = _Rays(solid)
    nominal = nominal_volume_mm3(part)
    nodes = quadrature_nodes(part)
    difference, worst, odd = 0.0, 0.0, 0
    for x, y, w in nodes:
        chord = rays.chord(x, y)
        thickness = part.thickness_at(x, y)
        if chord is None or thickness is None:
            odd += 1
            continue
        difference += w * (chord - thickness)
        worst = max(worst, abs(chord - thickness))
    volume = nominal + difference
    area = _outline_area(part.outline)
    deviations = sum(a.max_deviation_mm for a in approximated.values())
    allowed = VOLUME_RELATIVE_TOLERANCE + deviations * area / nominal
    relative = abs(difference) / nominal
    check.update(volume_mm3=_r(volume), nominal_volume_mm3=_r(nominal), volume_relative_difference=_r(relative),
                 volume_relative_tolerance=_r(allowed), rays=len(nodes), thickness_max_difference_mm=_r(worst))
    if odd:
        problems.append(f"RAY_PARITY: {odd} of {len(nodes)} rays parallel to the axis do not enter and leave the solid "
                        "read back in pairs")
    if not relative <= allowed:
        problems.append(f"VOLUME_MISMATCH: the solid read back holds {volume:.6f} mm3, the part {nominal:.6f} mm3 "
                        f"(relative difference {relative:.3g}, allowed {allowed:.3g})")
    if not worst <= LENGTH_TOLERANCE_MM + deviations:
        problems.append(f"THICKNESS_MISMATCH: the solid read back is up to {worst:.3g} mm thicker or thinner than the "
                        f"part somewhere inside the outline (allowed {LENGTH_TOLERANCE_MM + deviations:.3g} mm)")

    # centre thickness along the axis
    approx_slack = {s.surface_id: (approximated[s.surface_id].max_deviation_mm if s.surface_id in approximated
                                   else 0.0) for s in part.surfaces}
    hits = rays.hits(0.0, 0.0)
    nominal_ct = part.centre_thickness_mm
    if len(hits) >= 2:
        ct = hits[-1] - hits[0]
        check["centre_thickness_mm"] = _r(ct)
        check["axis_hits_z_mm"] = [_r(z) for z in hits]
        slack = LENGTH_TOLERANCE_MM + approx_slack[part.front.surface_id] + approx_slack[part.back.surface_id]
        if (abs(hits[0] - part.front.vertex_z_mm) > slack or abs(hits[-1] - part.back.vertex_z_mm) > slack
                or abs(ct - nominal_ct) > slack):
            problems.append(f"CENTRE_THICKNESS_MISMATCH: the axis enters the solid at z={hits[0]:.9g} and leaves it "
                            f"at z={hits[-1]:.9g} mm; the part's vertices are at {part.front.vertex_z_mm:g} and "
                            f"{part.back.vertex_z_mm:g} mm, its centre thickness {part.centre_thickness_text} mm")
    else:
        check["centre_thickness_mm"] = None
        problems.append("CENTRE_THICKNESS_MISMATCH: the axis line does not pass through the solid read back")
    check["nominal_centre_thickness_mm"] = _r(nominal_ct)

    # outline
    box = _box(solid)
    check["bounding_box_mm"] = {"x": [_r(box[0]), _r(box[3])], "y": [_r(box[1]), _r(box[4])],
                                "z": [_r(box[2]), _r(box[5])]}
    hx, hy = part.outline.half_widths
    if max(abs(box[0] + hx), abs(box[3] - hx), abs(box[1] + hy), abs(box[4] - hy)) > LENGTH_TOLERANCE_MM:
        problems.append(f"OUTLINE_MISMATCH: the solid read back spans x {box[0]:.9g}..{box[3]:.9g}, y "
                        f"{box[1]:.9g}..{box[4]:.9g} mm; the outline half widths are {hx:g}, {hy:g} mm")

    # faces: the rim, and each surface's faces
    per_surface: dict[str, dict[str, Any]] = {s.surface_id: {"faces": [], "points": []} for s in part.surfaces}
    rim_types, rim_radii, unassigned = [], [], 0
    assign_tolerance = max(10.0 * max_deviation_mm, 1e-5)
    for face in _faces(solid):
        adaptor = BRepAdaptor_Surface(face)
        step_type = _STEP_TYPES.get(adaptor.GetType().name, "OTHER")
        points = _face_points(face, adaptor, step_type)
        if not points:
            unassigned += 1
            continue
        if all(_on_rim(part.outline, x, y) for x, y, _ in points):
            rim_types.append(step_type)
            if step_type == "CYLINDRICAL_SURFACE":
                rim_radii.append(adaptor.Cylinder().Radius())
            continue
        distances = [(_deviation(s, points), s) for s in part.surfaces]
        distance, surface = min(distances, key=lambda item: item[0])
        if distance > assign_tolerance:
            unassigned += 1
            continue
        entry = per_surface[surface.surface_id]
        entry["faces"].append(_face_facts(adaptor, step_type, surface, part.outline, points))
        entry["points"].extend(points)
    check["rim"] = {"types": sorted(set(rim_types))}
    if part.outline.shape == lm.CIRCLE:
        check["rim"]["radius_mm"] = _r(rim_radii[0]) if rim_radii else None
        if not rim_radii or any(abs(r - hx) > LENGTH_TOLERANCE_MM for r in rim_radii):
            problems.append(f"RIM_MISMATCH: the rim read back is {rim_radii or 'missing'}, the outline radius {hx:g} mm")
    if unassigned:
        problems.append(f"FACE_UNASSIGNED: {unassigned} faces read back lie on neither surface nor the rim")
    surfaces: dict[str, Any] = {}
    for surface in part.surfaces:
        surfaces[surface.surface_id] = _surface_check(surface, approximated.get(surface.surface_id),
                                                      per_surface[surface.surface_id], max_deviation_mm, problems)
    check["surfaces"] = surfaces
    return _finish(check, problems)


def _finish(check: dict[str, Any], problems: list[str]) -> dict[str, Any]:
    check["problems"] = problems
    check["ok"] = not problems
    return check


def _step_string(value: str) -> str:
    """A text as the STEP file states it (ISO 10303-21): backslash and apostrophe doubled, characters beyond ASCII
    in ``\\X2\\`` (or ``\\X4\\``) hexadecimal groups."""

    return _encode_non_ascii(value.replace("\\", "\\\\").replace("'", "''"))


def _encode_non_ascii(text: str) -> str:
    """Characters beyond ASCII as ISO 10303-21 control directives: each run as ``\\X2\\`` and four hexadecimal
    digits per character (``\\X4\\`` and eight beyond the Basic Multilingual Plane), closed by ``\\X0\\``."""

    def group(match: Any) -> str:
        run = match.group(0)
        if all(ord(c) <= 0xFFFF for c in run):
            return "\\X2\\" + "".join(f"{ord(c):04X}" for c in run) + "\\X0\\"
        return "\\X4\\" + "".join(f"{ord(c):08X}" for c in run) + "\\X0\\"

    return re.sub(r"[^\x00-\x7f]+", group, text)


def _closed(solid: Any) -> bool:
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer

    bounds = ShapeAnalysis_FreeBounds(solid, 1e-7, False, False)
    for compound in (bounds.GetClosedWires(), bounds.GetOpenWires()):
        if TopExp_Explorer(compound, TopAbs_EDGE).More():
            return False
    return True


class _Rays:
    """Lines parallel to the axis through a solid: where they meet its boundary."""

    def __init__(self, solid: Any):
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

        self.solid = solid
        self.intersector = IntCurvesFace_ShapeIntersector()
        self.intersector.Load(solid, 1e-9)

    def hits(self, x: float, y: float) -> list[float]:
        """The heights where the line through ``(x, y)`` meets the boundary, sorted, a point shared by several faces
        (a pole, an edge) once."""

        from OCP.gp import gp_Lin, gp_Pnt

        intersector = self.intersector
        intersector.Perform(gp_Lin(gp_Pnt(x, y, 0.0), _dir((0.0, 0.0, 1.0))), -1e6, 1e6)
        merged: list[float] = []
        for z in sorted(intersector.Pnt(i).Z() for i in range(1, intersector.NbPnt() + 1)):
            if not merged or z - merged[-1] > 1e-9:
                merged.append(z)
        return merged

    def chord(self, x: float, y: float) -> float | None:
        """The length of the line through ``(x, y)`` inside the solid (``None`` when it does not enter and leave it
        in pairs)."""

        heights = self.hits(x, y)
        if not heights or len(heights) % 2:
            # the classifying intersector can miss a B-spline face at grazing incidence near the rim: ask the
            # face-by-face intersector before calling the line odd
            heights = self.hits_by_face(x, y)
        if not heights or len(heights) % 2:
            return None
        return sum(b - a for a, b in zip(heights[::2], heights[1::2]))

    def hits_by_face(self, x: float, y: float) -> list[float]:
        """``hits`` by ``BRepIntCurveSurface_Inter`` (every face's surface, restricted to the face)."""

        from OCP.BRepIntCurveSurface import BRepIntCurveSurface_Inter
        from OCP.gp import gp_Lin, gp_Pnt

        inter = BRepIntCurveSurface_Inter()
        inter.Init(self.solid, gp_Lin(gp_Pnt(x, y, 0.0), _dir((0.0, 0.0, 1.0))), 1e-9)
        found: list[float] = []
        while inter.More():
            found.append(inter.Pnt().Z())
            inter.Next()
        merged: list[float] = []
        for z in sorted(found):
            if not merged or z - merged[-1] > 1e-9:
                merged.append(z)
        return merged


def quadrature_nodes(part: lm.LensPart) -> list[tuple[float, float, float]]:
    """Points ``(x, y, weight)`` over the outline whose weighted sum integrates a function of the part (a thickness)
    over it: composite Gauss-Legendre split where the surfaces have kinks (own edges, the axis); over a round outline in
    polar form (equally spaced angles), over a rectangle in x and y. Pure Python."""

    outline = part.outline
    hx, hy = outline.half_widths
    gauss = _gauss_legendre(6)

    def line(breaks: Sequence[float], panels: int) -> list[tuple[float, float]]:
        nodes = []
        for a, b in zip(breaks, breaks[1:]):
            h = (b - a) / panels
            for p in range(panels):
                mid = a + (p + 0.5) * h
                nodes += [(mid + 0.5 * h * x, 0.5 * h * w) for x, w in gauss]
        return nodes

    rules = [(s, *_edge_rule(s, outline)) for s in part.surfaces]
    if outline.shape == lm.CIRCLE:
        breaks = sorted({0.0, hx} | {e for _, rule, e in rules if rule == "radial" and e is not None and e < hx})
        count = 8 if part.rotational else 64
        nodes = []
        for r, w in line(breaks, 8):
            for k in range(count):
                phi = 2.0 * math.pi * (k + 0.5) / count
                nodes.append((r * math.cos(phi), r * math.sin(phi), w * r * 2.0 * math.pi / count))
        return nodes
    xs, ys = {-hx, 0.0, hx}, {-hy, 0.0, hy}
    for surface, rule, e in rules:
        if e is None:
            continue
        if (rule == "radial" or surface.cylinder_axis == "Y") and e < hx:
            xs |= {-e, e}
        if (rule == "radial" or surface.cylinder_axis == "X") and e < hy:
            ys |= {-e, e}
    return [(x, y, wx * wy) for x, wx in line(sorted(xs), 8) for y, wy in line(sorted(ys), 8)]


def _box(solid: Any) -> tuple[float, ...]:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(solid, box, False, False)
    low, high = box.CornerMin(), box.CornerMax()
    return low.X(), low.Y(), low.Z(), high.X(), high.Y(), high.Z()


def _face_facts(adaptor: Any, step_type: str, surface: lm.LensSurface, outline: lm.Outline,
                points: Sequence[tuple[float, float, float]]) -> dict[str, Any]:
    facts: dict[str, Any] = {"type": step_type, "flat_annulus": _beyond_edge(surface, outline, points)}
    if step_type == "SPHERICAL_SURFACE":
        sphere = adaptor.Sphere()
        centre = sphere.Location()
        facts.update(radius_mm=sphere.Radius(), centre_mm=(centre.X(), centre.Y(), centre.Z()))
    elif step_type == "CYLINDRICAL_SURFACE":
        cylinder = adaptor.Cylinder()
        axis = cylinder.Axis()
        loc, d = axis.Location(), axis.Direction()
        facts.update(radius_mm=cylinder.Radius(), axis_point_mm=(loc.X(), loc.Y(), loc.Z()),
                     axis_direction=(d.X(), d.Y(), d.Z()))
    elif step_type in ("SURFACE_OF_REVOLUTION", "SURFACE_OF_LINEAR_EXTRUSION"):
        facts["curve"] = _STEP_CURVES.get(adaptor.BasisCurve().GetType().name, "OTHER")
    return facts


def _surface_check(surface: lm.LensSurface, approximation: lm.Approximation | None, entry: dict[str, Any],
                   max_deviation_mm: float, problems: list[str]) -> dict[str, Any]:
    sid = surface.surface_id
    faces = entry["faces"]
    step_type, curve = expected_types(surface)
    result: dict[str, Any] = {"written": step_type, "faces": sorted({f["type"] for f in faces})}
    if not faces:
        problems.append(f"SURFACE_MISSING: no face read back lies on surface {sid}")
        return result
    profile = [f for f in faces if not f["flat_annulus"]]
    annulus = [f for f in faces if f["flat_annulus"]]
    if annulus:
        result["flat_annulus"] = sorted({f["type"] for f in annulus})
        if any(f["type"] != "PLANE" for f in annulus):
            problems.append(f"SURFACE_TYPE_MISMATCH: surface {sid}'s flat annulus is not read back as a PLANE")
    read_types = sorted({f["type"] for f in profile})
    result["type"] = read_types[0] if len(read_types) == 1 else read_types
    if read_types != [step_type]:
        problems.append(f"SURFACE_TYPE_MISMATCH: surface {sid} was written as {step_type} and is read back as "
                        f"{', '.join(read_types) or 'nothing'}")
    curves = sorted({f["curve"] for f in profile if "curve" in f})
    if curves:
        result["curve"] = curves[0] if len(curves) == 1 else curves
        if curve and curves != [curve]:
            problems.append(f"SURFACE_TYPE_MISMATCH: surface {sid}'s meridian was written as {curve} and is read "
                            f"back as {', '.join(curves)}")
    radius = surface.radius_mm
    for f in profile:
        if "radius_mm" not in f or radius is None:
            continue
        result["radius_mm"] = _r(f["radius_mm"])
        expected_centre_z = surface.vertex_z_mm + radius
        if f["type"] == "SPHERICAL_SURFACE":
            cx, cy, cz = f["centre_mm"]
            result["centre_z_mm"] = _r(cz)
            off = max(abs(cx), abs(cy), abs(cz - expected_centre_z))
        else:
            px, py, pz = f["axis_point_mm"]
            dx, dy, _ = f["axis_direction"]
            across = abs(py) if surface.cylinder_axis == "X" else abs(px)
            result["centre_z_mm"] = _r(pz)
            straight = abs(abs(dx) - 1.0) if surface.cylinder_axis == "X" else abs(abs(dy) - 1.0)
            off = max(across, abs(pz - expected_centre_z), straight)
        if abs(f["radius_mm"] - abs(radius)) > RADIUS_RELATIVE_TOLERANCE * max(1.0, abs(radius)) or off > LENGTH_TOLERANCE_MM:
            problems.append(f"RADIUS_MISMATCH: surface {sid} is read back with radius {f['radius_mm']:.12g} mm and "
                            f"centre height {result['centre_z_mm']:.12g} mm; the part states {surface.radius_text} mm "
                            f"(centre at {expected_centre_z:.12g} mm)")
    deviation = _deviation(surface, entry["points"])
    result["max_deviation_mm"] = _r(deviation)
    result["samples"] = len(entry["points"])
    limit = max_deviation_mm if approximation is not None else EXACT_SURFACE_TOLERANCE_MM
    result["deviation_limit_mm"] = limit
    if not deviation <= limit * (1.0 + 1e-6) + 1e-12:
        problems.append(f"SURFACE_DEVIATION: surface {sid} read back lies up to {deviation:.3g} mm from its sag "
                        f"(limit {limit:g} mm)")
    return result
