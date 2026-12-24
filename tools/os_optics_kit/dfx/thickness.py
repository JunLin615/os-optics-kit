"""Certified glass thickness of a lens part (``dfm``'s ``edge_thickness_mm`` and ``min_thickness_mm``).

The thickness at ``(x, y)`` is the axial distance ``t = z_back - z_front`` between the two surfaces
(``cad.lens_model.LensPart.thickness_at``), each surface's sag the one ``LensSurface.profile_sag`` evaluates::

    z(rho) = c u / (1 + sqrt(1 - (1 + k) c^2 u)) + A4 u^2 + A6 u^3 + ... + a rho,    u = rho^2

with ``rho = sqrt(x^2 + y^2)`` (``|y|`` for a cylindrical surface straight along X, ``|x|`` along Y), held flat beyond
a surface's own edge (``LensSurface.held``). Every function here is written once and evaluated on floats (a point
value), ``interval.Interval`` records (an enclosure) and ``interval.Jet`` records (an enclosure with derivatives); the
decimal radius, conic, coefficients and linear term are enclosed exactly (``Interval.from_text``), the vertex
positions and outline / edge sizes are the binary floats of the part.

**Method.** A smallest thickness is seeded by a sampled search and then certified by branch and bound
(``interval.certified_min`` / ``certified_min_box``): ``value`` is a real point evaluation (where it was attained),
``bound`` a certified lower bound no thickness over the searched set falls below. ``tight`` when the two agree within
the kernel's rounding-level tolerance (``interval.RTOL`` of the value, or the rounding noise of evaluating the
thickness if larger); otherwise the minimum lies in ``[bound, value]``.

* A rotationally symmetric part (rotational surfaces, round or no own edges; any outline) is searched along the
  radius: the domain is split at the own-edge radii, so on each piece every surface is either its own profile or held
  flat (a constant). The seed is ``surface_metrics.SAMPLES`` equally spaced radii refined by golden-section search;
  a minimum held over a flat stretch (the flat annuli beyond both own edges) is reported where the stretch starts.
* A part whose curved surfaces are all cylinders straight along one axis, without own edges (``single_axis``),
  depends on ``|y|`` (or ``|x|``) only: the same one-variable search along it. Every value of it is also reached on
  the outline, so the edge and the minimum thickness agree.
* Any other part (crossed cylinders, a cylinder with a rotational surface, an own edge on a cylinder) is searched in
  two variables over a quarter of the outline (every surface is symmetric in x and y). A rectangular outline: in
  ``(x, y)``. A round outline: a Cartesian core square ``[0, c]^2``, ``c`` half the smallest of the outline and own
  edge radii (the polar form is singular on the axis), then polar pieces ``(rho, s)`` from ``c`` outwards, split at
  the round own-edge radii, with the rational angle ``x = rho (1 - s^2) / (1 + s^2)``, ``y = rho 2 s / (1 + s^2)``,
  ``s`` in ``[0, 1]`` (no trigonometry). The seed is a ``GRID`` x ``GRID`` grid with its best local minima refined by
  a compass search. Beyond the round own edges of every curved surface the thickness depends on the angle only; a
  minimum found there is reported where its ray reaches the last own edge.
* An edge thickness is the minimum along the outline: a rotationally symmetric round part at the outline radius (one
  point evaluation, exact), a rotationally symmetric part on a rectangle along the radius from half the shorter side
  to the half diagonal, any other part along the outline curve (a quarter circle in the rational angle, a
  rectangle's two half sides).

**Chamfers.** A protective chamfer (``cad.lens_model.Chamfer``) is stated by the width ``w`` of its face and its angle
``a`` to the surface. On a round, rotationally symmetric part it is the cone that cuts the corner of the surface and
the cylindrical edge: it leaves the surface at the radius ``p`` at the angle ``a`` to the surface's tangent there and
reaches the outline ``R`` after the length ``w``, so ``R - p = w cos(t(p) + a)`` with ``t`` the surface's tilt (positive
where the face falls away from its vertex toward the glass, as a convex one does; 0 on a flat annulus)
(``chamfer_cut``). The edge thickness is what the chamfers leave of the cylindrical edge; the minimum thickness is
searched over the chamfered section. On any other part the cut varies along the outline and is not modelled.

A profile that is not defined somewhere it is needed (a conic beyond its hemisphere) raises
``surface_metrics.Unsupported`` (``PROFILE_UNDEFINED_IN_DOMAIN``): every held radius of a surface lies in
``[0, rho_max]``, and its profile is checked at ``rho_max``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from ..cad.lens_model import CIRCLE, Chamfer, LensPart, LensSurface, Outline
from . import interval as iv
from . import surface_metrics as sm
from .interval import Interval

#: Grid points per side of the seed of a two-variable search.
GRID = 65
#: Sub-boxes one certified search may evaluate (per piece of the domain).
BUDGET = iv.BUDGET


@dataclass(frozen=True)
class Minimum:
    """A certified smallest thickness (mm).

    ``value``: the thickness evaluated in floating point at ``(x_mm, y_mm)`` (a point of the part, on the +x / +y
    quarter; ``r_mm`` its radius when the search was radial, else ``None``); ``bound``: a certified lower bound
    (``-inf`` when the thickness could not be enclosed); ``tight``: ``value - bound`` is within the rounding-level
    tolerance (``value`` is the minimum); ``region``: ``VERTEX``, ``INTERIOR`` or ``RIM`` (on the outline);
    ``exhausted``: a search ran out of budget."""

    value: float
    bound: float
    tight: bool
    x_mm: float
    y_mm: float
    r_mm: float | None
    region: str
    exhausted: bool = False


def radial(part: LensPart) -> bool:
    """The thickness depends on the radius only: rotational surfaces with round (or no) own edges, any outline."""

    return all(s.rotational and (s.edge is None or s.edge.shape == CIRCLE) for s in part.surfaces)


# --------------------------------------------------------------------------------------------- chamfers

@dataclass(frozen=True)
class ChamferCut:
    """The cone a protective chamfer cuts at the outline radius ``rim_mm`` of one face: ``axial_mm`` of the cylindrical
    edge and the face from ``start_mm`` outwards. ``rim_sag_mm`` is its height at the outline (from the surface vertex,
    along +Z) and ``slope`` its ``dz/dr``."""

    rim_mm: float
    start_mm: float
    axial_mm: float
    rim_sag_mm: float
    slope: float

    def height(self, r: Any) -> Any:
        return self.rim_sag_mm + self.slope * (r - self.rim_mm)


def chamfer_cut(part: LensPart, surface: LensSurface, chamfer: Chamfer) -> ChamferCut | None:
    """The cut of a stated ``chamfer`` on ``surface`` (module docstring); ``None`` where it is not modelled: a part that
    is not round and rotationally symmetric, a surface without an analytic slope at the outline, or a chamfer whose
    cone does not meet both the surface and the edge. ``surface_metrics.Unsupported`` as ``check_defined``."""

    check_defined(part)
    assert chamfer.width_text is not None and chamfer.angle_deg_text is not None
    if part.outline.shape != CIRCLE or not radial(part):
        return None
    width, angle = float(chamfer.width_text), math.radians(float(chamfer.angle_deg_text))
    rim, side = part.outline.radius, sm.material_side(surface)
    hold = math.inf if surface.edge is None else surface.edge.half_widths[0]

    def flank(r: float) -> float:
        """The angle between a chamfer that leaves the surface at ``r`` and the plane across the axis."""

        return angle + (0.0 if hold < r else math.atan(side * sm.slope(surface, r)))

    def short(r: float) -> float:
        """How much farther than the chamfer's face the outline is from ``r``, across the axis."""

        return rim - r - width * math.cos(flank(r))

    lo, hi = rim - width, rim
    try:
        if lo <= 0.0 or flank(rim) >= math.pi / 2:
            return None
        flat = rim - width * math.cos(angle)
        if flat >= hold:  # it ends on the flat annulus
            lo = hi = flat
        while hi - lo > 1e-14 * rim and lo < (mid := 0.5 * (lo + hi)) < hi:
            lo, hi = (mid, hi) if short(mid) > 0.0 else (lo, mid)
        start, steep = lo, flank(lo)
        if abs(short(start)) > 1e-9 * rim:  # it would leave the surface on the corner of a flat annulus
            return None
    except sm.Unsupported:
        return None
    z_start, z_rim = surface.profile_sag(min(start, hold)), surface.profile_sag(min(rim, hold))
    assert z_start is not None and z_rim is not None  # check_defined
    height = z_start + side * width * math.sin(steep)
    axial = side * (height - z_rim)
    return ChamferCut(rim, start, axial, height, side * math.tan(steep)) if axial > 0.0 else None


# --------------------------------------------------------------------------------------------- the sag

def _const(value: float, like: Any) -> Any:
    """A float constant as the operand type of ``like``: itself for a point evaluation, else an exact interval."""

    return value if isinstance(like, (float, int)) else Interval(value)


class _Sag:
    """One surface's profile sag as a function of ``u = rho^2`` (and ``rho`` when it is at hand, for the linear
    term), generic over floats, intervals and jets."""

    def __init__(self, surface: LensSurface) -> None:
        profile = sm._Profile(surface)
        self.point, self.enclosure, self.polynomial = profile.point, profile.enclosure, profile.polynomial
        self.base = surface.radius_text is not None
        self.linear = surface.linear_text is not None and float(surface.linear_text) != 0.0
        self.linear_point = surface.linear
        self.linear_enclosure = (Interval.from_text(surface.linear_text) if surface.linear_text is not None
                                 else iv.ZERO)

    def __call__(self, u: Any, rho: Any = None) -> Any:
        point = isinstance(u, (float, int))
        k = self.point if point else self.enclosure
        z: Any = 0.0 if point else iv.ZERO
        if self.base:
            z = k.c * u / (1.0 + sm._conic_sqrt(1.0 - k.q * u))
        if self.polynomial:
            z = z + u * u * sm._horner(k.h0, u)
        if self.linear:
            if rho is None:
                rho = iv.sqrt(u)
            z = z + (self.linear_point if point else self.linear_enclosure) * rho
        return z


# --------------------------------------------------------------------------------------------- the domain

def _rho_max(surface: LensSurface, outline: Outline) -> float:
    """The largest ``rho`` the surface's profile is evaluated at over the outline: the largest over the outline's
    intersection with its own edge (every held point lies there)."""

    hx, hy = outline.half_widths
    edge = surface.edge
    if surface.cylinder_axis is not None:
        along_x = surface.cylinder_axis == "Y"  # rho = |x|
        reach = hx if outline.shape == CIRCLE else (hx if along_x else hy)
        if edge is not None:
            ex, ey = edge.half_widths
            reach = min(reach, ex if (edge.shape == CIRCLE or along_x) else ey)
        return reach
    if edge is None:
        return outline.radius
    if edge.shape == CIRCLE:
        return min(outline.radius, edge.half_widths[0])
    ex, ey = edge.half_widths
    if outline.shape == CIRCLE:
        return min(hx, math.hypot(ex, ey))
    return math.hypot(min(hx, ex), min(hy, ey))


def check_defined(part: LensPart) -> None:
    """``surface_metrics.Unsupported`` (``PROFILE_UNDEFINED_IN_DOMAIN``) when a surface's profile is not defined at a
    radius the thickness needs."""

    for surface in part.surfaces:
        rho = _rho_max(surface, part.outline)
        if surface.profile_sag(rho) is None:
            raise sm.Unsupported("PROFILE_UNDEFINED_IN_DOMAIN", f"surface {surface.surface_id}'s profile of "
                                 f"{part.element_id} is defined to rho = {surface.domain_rho():.6g} mm only, but the "
                                 f"outline reaches rho = {rho:.6g} mm")


def radial_sag(surface: LensSurface, hi: float, sag: _Sag | None = None) -> Callable[[Any], Any]:
    """Sag on a radial interval ending at ``hi`` and split at the own edge, in point or interval arithmetic."""

    sag = _Sag(surface) if sag is None else sag
    if surface.edge is not None and (e := surface.edge.half_widths[0]) < hi:
        held = (sag(e * e, e), sag(Interval(e) ** 2, Interval(e)))
        return lambda r: held[0] if isinstance(r, (float, int)) else held[1]
    return lambda r: sag(r ** 2 if not isinstance(r, (float, int)) else r * r, r)


class _Thickness:
    """The thickness of a part in the three coordinate forms (radial, polar, Cartesian), generic."""

    def __init__(self, part: LensPart, cuts: Mapping[str, ChamferCut] | None = None) -> None:
        self.part = part
        self.cuts = cuts or {}
        self.front, self.back = _Sag(part.front), _Sag(part.back)
        vf, vb = part.front.vertex_z_mm, part.back.vertex_z_mm
        self.gap_point = vb - vf
        self.gap_enclosure = Interval(vb) - vf

    def _gap(self, like: Any) -> Any:
        return self.gap_point if isinstance(like, (float, int)) else self.gap_enclosure

    # radial ------------------------------------------------------------------------------------------------

    def radial_piece(self, hi: float) -> Callable[[Any], Any]:
        """``t(r)`` on a radial piece that ends at ``hi``: a surface whose own edge radius is below ``hi`` is held
        flat at its rim sag (the piece starts at or beyond that edge), and a chamfer that starts below ``hi`` cuts its
        face."""

        front = self._chamfered(self.part.front, radial_sag(self.part.front, hi, self.front), hi)
        back = self._chamfered(self.part.back, radial_sag(self.part.back, hi, self.back), hi)

        def t(r: Any) -> Any:
            return self._gap(r) + (back(r) - front(r))

        return t

    def _chamfered(self, surface: LensSurface, sag: Callable[[Any], Any], hi: float) -> Callable[[Any], Any]:
        cut = self.cuts.get(surface.surface_id)
        if cut is None or hi <= cut.start_mm:
            return sag
        inner = iv.fmax if sm.material_side(surface) > 0 else iv.fmin
        return lambda r: inner(sag(r), cut.height(r))

    # Cartesian ---------------------------------------------------------------------------------------------

    @staticmethod
    def _held_u(surface: LensSurface, x: Any, y: Any) -> tuple[Any, Any]:
        """``(u, rho or None)`` of a surface at ``(x, y)`` (both >= 0), held flat beyond its own edge."""

        edge = surface.edge
        if edge is not None and edge.shape != CIRCLE:
            ex, ey = edge.half_widths
            scale = iv.fmax(1.0, iv.fmax(x / ex, y / ey))
            x, y = x / scale, y / scale
            edge = None
        axis = surface.cylinder_axis
        if axis is None:
            u = x ** 2 + y ** 2
            if edge is None:
                return u, None
            return iv.fmin(u, _const(edge.half_widths[0], x) ** 2), None
        across = y if axis == "X" else x
        u = across ** 2
        if edge is None:
            return u, across
        e2 = _const(edge.half_widths[0], x) ** 2
        r2 = x ** 2 + y ** 2
        if isinstance(r2, (float, int)):
            return (u if r2 <= e2 else u * e2 / r2), None
        return u * iv.fmin(1.0, e2 / r2), None

    def cartesian(self, x: Any, y: Any) -> Any:
        like = x if not isinstance(x, (float, int)) else y
        if isinstance(x, (float, int)) and not isinstance(y, (float, int)):
            x = Interval(x)
        if isinstance(y, (float, int)) and not isinstance(x, (float, int)):
            y = Interval(y)
        zf = self.front(*self._held_u(self.part.front, x, y))
        zb = self.back(*self._held_u(self.part.back, x, y))
        return self._gap(like) + (zb - zf)

    # polar (a round outline) -------------------------------------------------------------------------------

    def polar_piece(self, hi: float) -> Callable[[Any, Any], Any]:
        """``t(rho, s)`` on a polar piece whose radius ends at ``hi`` (see ``radial_piece``); ``s`` the rational
        angle (module docstring)."""

        surfaces = []
        for surface, sag in ((self.part.front, self.front), (self.part.back, self.back)):
            edge = surface.edge
            held = edge is not None and edge.shape == CIRCLE and edge.half_widths[0] < hi
            surfaces.append((surface, sag, edge.half_widths[0] if held and edge is not None else None))

        def t(rho: Any, s: Any) -> Any:
            point = isinstance(rho, (float, int)) and isinstance(s, (float, int))
            if not point:
                rho = rho if not isinstance(rho, (float, int)) else Interval(rho)
                s = s if not isinstance(s, (float, int)) else Interval(s)
            cos = 2.0 / (1.0 + s ** 2) - 1.0
            sin = 2.0 * s / (1.0 + s ** 2)
            z = []
            for surface, sag, held in surfaces:
                radius = rho if held is None else (held if point else Interval(held))
                if surface.edge is not None and surface.edge.shape != CIRCLE:
                    z.append(sag(*self._held_u(surface, radius * cos, radius * sin)))
                elif surface.cylinder_axis is None:
                    z.append(sag(radius ** 2, radius))
                else:
                    across = radius * (sin if surface.cylinder_axis == "X" else cos)
                    z.append(sag(across ** 2, across))
            return self._gap(rho) + (z[1] - z[0])

        return t


def _point_of(rho: float, s: float) -> tuple[float, float]:
    """The part-frame point of polar coordinates ``(rho, s)`` (``s`` the rational angle)."""

    d = 1.0 + s * s
    return rho * (2.0 / d - 1.0), rho * (2.0 * s / d)


# --------------------------------------------------------------------------------------------- searches

def _grid_minimum(f: Callable[[float, float], float], n: int) -> tuple[float, float, float]:
    """``(value, u, v)`` of the smallest ``f`` over the unit square: an ``n`` x ``n`` grid, its best local minima
    refined by a compass search (steps halved down to 1e-13). A point where ``f`` is not finite counts as +inf."""

    def g(u: float, v: float) -> float:
        try:
            value = float(f(u, v))
        except (ValueError, ZeroDivisionError, OverflowError):
            return math.inf
        return value if value == value else math.inf

    step = 1.0 / (n - 1)
    values = [[g(i * step, j * step) for j in range(n)] for i in range(n)]
    candidates = []
    for i in range(n):
        for j in range(n):
            here = values[i][j]
            neighbours = [values[a][b] for a in (i - 1, i, i + 1) for b in (j - 1, j, j + 1)
                          if 0 <= a < n and 0 <= b < n and (a, b) != (i, j)]
            if all(here <= other for other in neighbours):
                candidates.append((here, i * step, j * step))
    candidates.sort()
    best = candidates[0]
    for value, u, v in candidates[:8]:
        h = step
        while h > 1e-13:
            moved = False
            for du, dv in ((h, 0.0), (-h, 0.0), (0.0, h), (0.0, -h)):
                pu, pv = min(1.0, max(0.0, u + du)), min(1.0, max(0.0, v + dv))
                trial = g(pu, pv)
                if trial < value:
                    value, u, v, moved = trial, pu, pv, True
                    break
            if not moved:
                h /= 2.0
        if value < best[0]:
            best = (value, u, v)
    return best


def _combine(results: Sequence[iv.Maximum]) -> tuple[iv.Maximum, int]:
    """The minimum over the union of the pieces searched by ``results`` (each a ``certified_min`` result) and the
    index of the piece it was attained on: the smallest attained value (an earlier piece wins a tie within the
    tolerance), the smallest lower bound."""

    tolerance = max(r.tolerance for r in results)
    index = 0
    for i, r in enumerate(results[1:], 1):
        if r.value < results[index].value - tolerance:
            index = i
    best = results[index]
    bound = min(r.bound for r in results)
    tight = math.isfinite(bound) and best.value - bound <= tolerance
    return (iv.Maximum(best.value, best.x, bound, tight, tolerance, sum(r.boxes for r in results),
                       any(r.exhausted for r in results)), index)


def _pieces(a: float, b: float, part: LensPart, joins: Sequence[float] = ()) -> list[tuple[float, float]]:
    """``[a, b]`` split at the round own-edge radii (and the other ``joins``) inside it."""

    edges = [s.edge.half_widths[0] for s in part.surfaces if s.edge is not None and s.edge.shape == CIRCLE]
    ends = [a, *sorted({r for r in (*edges, *joins) if a < r < b}), b]
    return list(zip(ends, ends[1:]))


def _seed_1d(f: Callable[[float], float], a: float, b: float) -> tuple[float, float]:
    """``(value, x)`` of the sampled smallest ``f`` on ``[a, b]`` (a flat stretch: where it starts); ``Unsupported``
    when ``f`` is not finite at a sample."""

    def negative(x: float) -> float:
        try:
            return -float(f(x))
        except (ValueError, ZeroDivisionError, OverflowError):
            return math.nan

    found = sm._maximize_once(negative, a, b, sm.SAMPLES)
    if found is None:
        raise sm.Unsupported("PROFILE_UNDEFINED_IN_DOMAIN", "the thickness is not finite at a sampled point")
    return -found[0], found[1]


def _flat(surface: LensSurface) -> bool:
    """A plane: zero sag everywhere (any own edge, any cylinder axis)."""

    return (surface.radius_text is None and all(Decimal(a) == 0 for a in surface.coefficients_text)
            and (surface.linear_text is None or Decimal(surface.linear_text) == 0))


def single_axis(part: LensPart) -> str | None:
    """``"X"`` / ``"Y"`` when the thickness depends on one coordinate only: every curved surface a cylinder straight
    along that axis without an own edge (planes anywhere), so the thickness is a function of ``|y|`` / ``|x|``."""

    axes = set()
    for s in part.surfaces:
        if _flat(s):
            continue
        if s.cylinder_axis is None or s.edge is not None:
            return None
        axes.add(s.cylinder_axis)
    return axes.pop() if len(axes) == 1 else None


def _flat_from(part: LensPart) -> float:
    """The radius beyond which the thickness no longer changes along the radius (a rotationally symmetric part: is
    constant): every surface held flat beyond its round own edge, or a plane; ``inf`` when there is none."""

    starts = []
    for s in part.surfaces:
        if s.edge is not None and s.edge.shape == CIRCLE:
            starts.append(s.edge.half_widths[0])
        elif not _flat(s):
            return math.inf
    return max(starts, default=0.0)


def radial_minimum(pieces: Sequence[tuple[float, float]], functions: Sequence[Callable[[Any], Any]], *,
                   budget: int = BUDGET) -> iv.Maximum:
    """Continuous minimum over adjoining radial pieces, with an attained point and a certified lower bound."""

    a, b = pieces[0][0], pieces[-1][1]

    def point(r: float) -> float:
        for (_, hi), f in zip(pieces, functions):
            if r <= hi:
                return float(f(r))
        return float(functions[-1](r))

    seed = _seed_1d(point, a, b)
    found, _ = _combine([iv.certified_min(f, lo, hi, seed=seed, budget=budget)
                         for (lo, hi), f in zip(pieces, functions)])
    return found


def _radial(part: LensPart, a: float, b: float, budget: int,
            cuts: Mapping[str, ChamferCut] | None = None) -> iv.Maximum:
    thickness = _Thickness(part, cuts)
    starts = [cut.start_mm for cut in thickness.cuts.values()]
    pieces = _pieces(a, b, part, starts)
    functions = [thickness.radial_piece(hi) for _, hi in pieces]

    found = radial_minimum(pieces, functions, budget=budget)
    flat = max(a, _flat_from(part))
    # the thickness is constant from ``flat`` to the first chamfer: report where the flat stretch starts
    if flat < found.r <= min(starts, default=b):
        found = iv.Maximum(found.value, (flat,), found.bound, found.tight, found.tolerance, found.boxes,
                           found.exhausted)
    return found


def _segments(segments: Sequence[tuple[Callable[[Any], Any], Callable[[float], tuple[float, float]]]],
              budget: int) -> tuple[iv.Maximum, tuple[float, float]]:
    """The minimum over several curves ``s -> (x, y)``, ``s`` in ``[0, 1]`` each; ``(found, (x, y))``."""

    results = []
    for f, _ in segments:
        seed = _seed_1d(f, 0.0, 1.0)
        results.append(iv.certified_min(f, 0.0, 1.0, seed=seed, budget=budget))
    found, index = _combine(results)
    return found, segments[index][1](found.r)


def _across(outline: Outline, axis: str) -> float:
    """The largest ``|y|`` (axis ``"X"``) or ``|x|`` (``"Y"``) over the outline."""

    hx, hy = outline.half_widths
    return hx if outline.shape == CIRCLE else (hy if axis == "X" else hx)


def _on_outline(outline: Outline, axis: str, w: float) -> tuple[float, float]:
    """A point of the outline's +x / +y quarter whose ``|y|`` (axis ``"X"``) or ``|x|`` (``"Y"``) is ``w``."""

    hx, hy = outline.half_widths
    if outline.shape == CIRCLE:
        other = math.sqrt(max(hx * hx - w * w, 0.0))
        return (other, w) if axis == "X" else (w, other)
    return (hx, w) if axis == "X" else (w, hy)


def _region_2d(part: LensPart, x: float, y: float) -> str:
    outline = part.outline
    hx, hy = outline.half_widths
    if math.hypot(x, y) <= 1e-9 * outline.radius:
        return sm.VERTEX
    if outline.shape == CIRCLE:
        on_rim = math.hypot(x, y) >= hx * (1.0 - 1e-9)
    else:
        on_rim = x >= hx * (1.0 - 1e-9) or y >= hy * (1.0 - 1e-9)
    return sm.RIM if on_rim else sm.INTERIOR


def _minimum(found: iv.Maximum, x: float, y: float, r: float | None, region: str) -> Minimum:
    return Minimum(found.value, found.bound, found.tight, x, y, r, region, found.exhausted)


def edge(part: LensPart, *, cuts: Mapping[str, ChamferCut] | None = None, budget: int = BUDGET) -> Minimum:
    """The smallest thickness on the part outline (module docstring). ``cuts``: the chamfers of a round, rotationally
    symmetric part by surface id (``chamfer_cut``); below zero they meet and leave no cylindrical edge."""

    check_defined(part)
    outline = part.outline
    hx, hy = outline.half_widths
    if radial(part):
        if outline.shape == CIRCLE:
            value = part.thickness_at(hx, 0.0)
            assert value is not None
            value -= sum(cut.axial_mm for cut in (cuts or {}).values())
            return Minimum(value, value, True, hx, 0.0, hx, sm.RIM)
        found = _radial(part, min(hx, hy), math.hypot(hx, hy), budget)
        r = found.r
        if r >= hx:  # on the side x = hx, else on the side y = hy
            x, y = hx, min(hy, math.sqrt(max(r * r - hx * hx, 0.0)))
        else:
            x, y = min(hx, math.sqrt(max(r * r - hy * hy, 0.0))), hy
        return _minimum(found, x, y, r, sm.RIM)
    axis = single_axis(part)
    if axis is not None:  # every |y| (|x|) of the region also lies on the outline
        found = _radial(part, 0.0, _across(outline, axis), budget)
        x, y = _on_outline(outline, axis, found.r)
        return _minimum(found, x, y, None, sm.RIM)
    thickness = _Thickness(part)
    if outline.shape == CIRCLE:
        curve = thickness.polar_piece(hx)  # a round own edge inside the outline is held
        radius = hx

        def on_circle(s: Any) -> Any:
            return curve(radius if isinstance(s, (float, int)) else Interval(radius), s)

        found, (x, y) = _segments([(on_circle, lambda s: _point_of(radius, s))], budget)
        return _minimum(found, x, y, None, sm.RIM)

    def side(s: Any) -> Any:  # x = hx, y from 0 to hy
        return thickness.cartesian(_const(hx, s), _const(hy, s) * s)

    def top(s: Any) -> Any:  # y = hy, x from hx to 0
        return thickness.cartesian(_const(hx, s) * (1.0 - s), _const(hy, s))

    found, (x, y) = _segments([(side, lambda s: (hx, hy * s)), (top, lambda s: (hx * (1.0 - s), hy))], budget)
    return _minimum(found, x, y, None, sm.RIM)


def minimum(part: LensPart, *, cuts: Mapping[str, ChamferCut] | None = None, budget: int = BUDGET) -> Minimum:
    """The smallest thickness anywhere over the outline region (module docstring); ``cuts`` as for ``edge``."""

    check_defined(part)
    outline = part.outline
    hx, hy = outline.half_widths
    if radial(part):
        end = hx if outline.shape == CIRCLE else math.hypot(hx, hy)
        found = _radial(part, 0.0, end, budget, cuts)
        return _minimum(found, found.r, 0.0, found.r, sm.region(found.r, 0.0, end))
    axis = single_axis(part)
    if axis is not None:
        found = _radial(part, 0.0, _across(outline, axis), budget)
        x, y = (0.0, found.r) if axis == "X" else (found.r, 0.0)
        return _minimum(found, x, y, None, _region_2d(part, x, y))
    thickness = _Thickness(part)
    if outline.shape == CIRCLE:
        # a Cartesian core square [0, c]^2 inside the outline and every round own edge (the polar form is singular at
        # the axis), then polar pieces from c outwards, split at the round own-edge radii
        edges = [s.edge.half_widths[0] for s in part.surfaces if s.edge is not None and s.edge.shape == CIRCLE]
        core = 0.5 * min([hx, *edges])
        pieces = _pieces(core, hx, part)
        functions = [thickness.polar_piece(hi) for _, hi in pieces]

        def point(u: float, v: float) -> float:
            rho = u * hx
            for (_, hi), f in zip(pieces, functions):
                if rho <= hi:
                    return float(f(rho, v))
            return float(functions[-1](rho, v))

        value, u, v = _grid_minimum(point, GRID)
        if not math.isfinite(value):
            raise sm.Unsupported("PROFILE_UNDEFINED_IN_DOMAIN", "the thickness is not finite at a sampled point")
        x, y = _point_of(u * hx, v)
        results = [iv.certified_min_box(thickness.cartesian, [(0.0, core), (0.0, core)], seed=(value, (x, y)),
                                        budget=budget)]
        seed = (value, (u * hx, v))
        results += [iv.certified_min_box(f, [(lo, hi), (0.0, 1.0)], seed=seed, budget=budget)
                    for (lo, hi), f in zip(pieces, functions)]
        found, index = _combine(results)
        x, y = found.x if index == 0 else _point_of(found.x[0], found.x[1])
        r, flat = math.hypot(x, y), _flat_from(part)
        if r > flat:  # beyond ``flat`` the thickness depends on the angle only: report where its ray reaches it
            x, y = x * flat / r, y * flat / r
    else:
        value, u, v = _grid_minimum(lambda u, v: float(thickness.cartesian(u * hx, v * hy)), GRID)
        if not math.isfinite(value):
            raise sm.Unsupported("PROFILE_UNDEFINED_IN_DOMAIN", "the thickness is not finite at a sampled point")
        found = iv.certified_min_box(thickness.cartesian, [(0.0, hx), (0.0, hy)], seed=(value, (u * hx, v * hy)),
                                     budget=budget)
        x, y = found.x
    return _minimum(found, x, y, None, _region_2d(part, x, y))
