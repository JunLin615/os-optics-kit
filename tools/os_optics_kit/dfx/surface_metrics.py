"""Shape facts of one rotationally symmetric lens surface over a radial domain ``[0, R]``: surface slope, local radii of
curvature, departure from the reference sphere through the vertex and the domain's rim, and inflections.

The profile is the one ``cad.lens_model.LensSurface.profile_sag`` evaluates (part frame, sag along +Z from the
vertex)::

    z(r) = c r^2 / (1 + s(r)) + sum_j A_j r^(4 + 2j),    s(r) = sqrt(1 - (1 + k) c^2 r^2)

Supported: planes, spheres, conics and even aspheres (``SURFACE_SHAPES``). A cylindrical surface or a linear (axicon)
term raises ``Unsupported``, as does a domain the profile is not defined over (``PROFILE_UNDEFINED_IN_DOMAIN``).

Derivatives are analytic. With ``N1 = c r + s P'(r)`` and ``N2 = c + s^3 P''(r)`` (``P`` the polynomial part)::

    z'  = N1 / s,    z'' = N2 / s^3
    slope angle     atan|z'| = atan2(|N1|, s)                         (finite at a vertical tangent, s = 0)
    tangential      kappa_t = N2 / (s^2 + N1^2)^(3/2)
    sagittal        kappa_s = (c + s P'(r) / r) / sqrt(s^2 + N1^2)    (P'(r) / r a polynomial: defined at r = 0)

A curvature is reported convex-positive: multiplied by the material side (+1 for the element's front surface, whose
glass lies on +Z, -1 for its back surface), so a positive value has its centre of curvature inside the glass. The
local radius is its reciprocal.

Extrema (``find_max`` / ``find_min``) are found by sampling the domain at ``SAMPLES`` equally spaced points (both ends
included), refining every sampled local extremum by golden-section search inside its two neighbouring intervals, and
repeating the whole search at ``2 * SAMPLES - 1`` points: the two results must agree (value within ``VALUE_RTOL``
relative, location within ``LOCATION_RTOL`` of the domain, or the same value at both places: a tie or a plateau),
else the quantity is unresolved. A plateau (a flat-held annulus) is reported at its start, the smallest r.
Inflections (``find_sign_changes``) are the sign changes of ``N2`` between samples, refined by bisection; the two
resolutions must find the same set. A feature narrower than one sampling interval that both resolutions miss is not
seen; one that only the finer resolution sees makes the quantity unresolved, never a silent value.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, localcontext

from ..cad.lens_model import CIRCLE, DOMAIN_MARGIN, FRONT, LensPart, LensSurface, Outline
from .model import EXACT, UNRESOLVED, Extremum, SurfaceFacts

#: Sampling points of the first resolution (the second uses ``2 * SAMPLES - 1``, every first-resolution point and
#: the midpoints between them).
SAMPLES = 257
#: Golden-section and bisection stop when the bracket is narrower than this fraction of the domain.
REFINE_RTOL = 1e-13
#: Two resolutions agree on an extremum's value within this relative difference.
VALUE_RTOL = 1e-9
#: ... and on its location within this fraction of the domain (unless the values tie).
LOCATION_RTOL = 1e-6
#: Samples of a function whose spread is within this fraction of its magnitude are a constant (rounding noise only).
FLAT_RTOL = 1e-12
#: A curvature (1/mm) at or below this magnitude counts as zero (a radius beyond 10^12 mm) for the surface form.
CURVATURE_ZERO = 1e-12

#: ``SurfaceFacts.region`` values.
VERTEX = "VERTEX"
INTERIOR = "INTERIOR"
RIM = "RIM"
#: Kinds of local radius.
TANGENTIAL = "TANGENTIAL"
SAGITTAL = "SAGITTAL"
#: Reason codes of an unresolved quantity.
SAMPLING_DISAGREES = "SAMPLING_DISAGREES"
NON_FINITE_DERIVATIVE = "NON_FINITE_DERIVATIVE"
#: The vertex-and-rim reference sphere would pass its hemisphere (``|z(R)| > R``): no departure is defined.
REFERENCE_BEYOND_HEMISPHERE = "REFERENCE_BEYOND_HEMISPHERE"

METHOD = (f"analytic first and second derivatives; extrema from {SAMPLES} and {2 * SAMPLES - 1} equally spaced samples "
          "with every sampled local extremum refined by golden-section search, the two resolutions required to agree; "
          "inflections from sign changes of the tangential curvature refined by bisection")


class Unsupported(Exception):
    """A surface or domain outside what the metrics are defined for: ``code`` (``CYLINDRICAL_SURFACE_UNSUPPORTED``,
    ``AXICON_TERM_UNSUPPORTED``, ``PROFILE_UNDEFINED_IN_DOMAIN``, ...) and a one-sentence ``message``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# --------------------------------------------------------------------------------------------- shape and domains

def material_side(surface: LensSurface) -> int:
    """+1 for an element's front surface (its glass on the +Z side), -1 for its back surface."""

    return 1 if surface.role == FRONT else -1


def _nonzero_coefficients(surface: LensSurface) -> bool:
    return any(Decimal(a) != 0 for a in surface.coefficients_text)


def shape_of(surface: LensSurface) -> str | None:
    """``PLANE`` | ``SPHERE`` | ``CONIC`` | ``EVEN_ASPHERE`` of a supported surface, ``None`` for a cylindrical
    surface or one with a linear (axicon) term. Zero aspheric coefficients do not make an asphere; a conic constant
    without a radius is a plane."""

    if surface.cylinder_axis is not None or (surface.linear_text is not None and Decimal(surface.linear_text) != 0):
        return None
    if _nonzero_coefficients(surface):
        return "EVEN_ASPHERE"
    if surface.radius_text is None:
        return "PLANE"
    if surface.conic_text is not None and Decimal(surface.conic_text) != 0:
        return "CONIC"
    return "SPHERE"


def check_supported(surface: LensSurface) -> str:
    """The surface's shape (``shape_of``), or ``Unsupported`` for a cylinder or an axicon term."""

    if surface.cylinder_axis is not None:
        raise Unsupported("CYLINDRICAL_SURFACE_UNSUPPORTED", f"surface {surface.surface_id} is cylindrical (straight "
                          f"along {surface.cylinder_axis}): the surface metrics cover rotationally symmetric surfaces")
    if surface.linear_text is not None and Decimal(surface.linear_text) != 0:
        raise Unsupported("AXICON_TERM_UNSUPPORTED", f"surface {surface.surface_id} has a linear (axicon) term: the "
                          "surface metrics cover planes, spheres, conics and even aspheres")
    shape = shape_of(surface)
    assert shape is not None
    return shape


def outline_radius(outline: Outline) -> Decimal:
    """A circle's radius (exact, from the decimal text) or a rectangle's half diagonal (to 17 significant digits)."""

    hx, hy = (Decimal(t) for t in outline.half_widths_text)
    if outline.shape == CIRCLE:
        return hx
    with localcontext() as context:
        context.prec = 17
        return (hx * hx + hy * hy).sqrt()


def clear_radius_mm(surface: LensSurface) -> Decimal | None:
    """The radius of the surface's CLEAR domain: the clear aperture's radius, or a rectangular clear aperture's half
    diagonal (the smallest centred disc holding it); ``None`` without a clear aperture."""

    return None if surface.clear_aperture is None else outline_radius(surface.clear_aperture)


def machined_outline(part: LensPart, surface: LensSurface) -> Outline:
    """The physical extent of a surface's own profile: its own edge when it states one, else the part outline."""

    return surface.edge if surface.edge is not None else part.outline


def machined_radius_mm(part: LensPart, surface: LensSurface) -> Decimal:
    """The radius of the surface's MACHINED domain: its own edge radius, else the outline radius (a rectangular
    outline: its half diagonal). Beyond an own edge the part is a flat annulus out to the outline."""

    return outline_radius(machined_outline(part, surface))


# --------------------------------------------------------------------------------------------- the profile

class _Profile:
    """The analytic profile of a supported surface and its derivatives (see the module docstring)."""

    def __init__(self, surface: LensSurface) -> None:
        self.surface = surface
        self.c = surface.curvature
        self.k = surface.conic
        self.side = material_side(surface)
        # (exponent n, coefficient) of the polynomial part, A4 r^4 first
        self.terms = tuple((4 + 2 * j, a) for j, a in enumerate(surface.coefficients) if a != 0.0)

    def s(self, r: float) -> float:
        root = 1.0 - (1.0 + self.k) * self.c * self.c * r * r
        if root < 0.0:
            if root < -DOMAIN_MARGIN:
                raise ValueError("outside the profile's domain")
            root = 0.0
        return math.sqrt(root)

    def defined_to(self, radius: float) -> bool:
        return 1.0 - (1.0 + self.k) * self.c * self.c * radius * radius >= -DOMAIN_MARGIN

    def p1(self, r: float) -> float:
        return sum(n * a * r ** (n - 1) for n, a in self.terms)

    def p1_over_r(self, r: float) -> float:
        return sum(n * a * r ** (n - 2) for n, a in self.terms)

    def p2(self, r: float) -> float:
        return sum(n * (n - 1) * a * r ** (n - 2) for n, a in self.terms)

    def sag(self, r: float) -> float:
        z = self.surface.profile_sag(r)
        if z is None:
            raise ValueError("outside the profile's domain")
        return z

    def parts(self, r: float) -> tuple[float, float, float]:
        """``(s, N1, N2)`` at ``r``."""

        s = self.s(r)
        return s, self.c * r + s * self.p1(r), self.c + s ** 3 * self.p2(r)

    def slope(self, r: float) -> float:
        s, n1, _ = self.parts(r)
        return n1 / s if s > 0.0 else math.copysign(math.inf, n1)

    def slope_deg(self, r: float) -> float:
        s, n1, _ = self.parts(r)
        return math.degrees(math.atan2(abs(n1), s))

    def tangential(self, r: float) -> float:
        """Convex-positive tangential curvature (1/mm)."""

        s, n1, n2 = self.parts(r)
        return self.side * n2 / (s * s + n1 * n1) ** 1.5

    def sagittal(self, r: float) -> float:
        """Convex-positive sagittal curvature (1/mm); at r = 0 the vertex curvature."""

        s, n1, _ = self.parts(r)
        return self.side * (self.c + s * self.p1_over_r(r)) / math.sqrt(s * s + n1 * n1)

    def n2(self, r: float) -> float:
        return self.parts(r)[2]


class _Reference:
    """The sphere through the vertex and the profile point ``(R, z(R))``: curvature ``2 z / (R^2 + z^2)`` (zero, a
    plane, when the rim sag is zero)."""

    def __init__(self, radius: float, sag_at_rim: float) -> None:
        self.c = 2.0 * sag_at_rim / (radius * radius + sag_at_rim * sag_at_rim)

    def z(self, r: float) -> float:
        c = self.c
        return c * r * r / (1.0 + math.sqrt(max(0.0, 1.0 - c * c * r * r)))

    def slope(self, r: float) -> float:
        c = self.c
        root = 1.0 - c * c * r * r
        return c * r / math.sqrt(root) if root > 0.0 else math.copysign(math.inf, c)


# --------------------------------------------------------------------------------------------- numerical search

@dataclass(frozen=True)
class Found:
    """An extremum found by ``find_max`` / ``find_min``: its ``value`` and location ``r`` (the finer resolution's),
    and whether the two sampling resolutions ``agreed``."""

    value: float
    r: float
    agreed: bool


def _golden(f: Callable[[float], float], a: float, b: float, x0: float, y0: float, tol: float) -> tuple[float, float]:
    """The largest value of ``f`` found by golden-section search on ``[a, b]`` (``(x0, y0)`` a known point inside),
    as ``(y, x)``."""

    best = (y0, x0)
    g = (math.sqrt(5.0) - 1.0) / 2.0
    c, d = b - g * (b - a), a + g * (b - a)
    fc, fd = f(c), f(d)
    for x, y in ((c, fc), (d, fd)):
        if y > best[0]:
            best = (y, x)
    for _ in range(300):
        if b - a <= tol:
            break
        if fc >= fd:
            b, d, fd = d, c, fc
            c = b - g * (b - a)
            fc = f(c)
            if fc > best[0]:
                best = (fc, c)
        else:
            a, c, fc = c, d, fd
            d = a + g * (b - a)
            fd = f(d)
            if fd > best[0]:
                best = (fd, d)
    return best


def _maximize_once(f: Callable[[float], float], a: float, b: float, n: int) -> tuple[float, float, float] | None:
    """``(value, r, scale)`` of the largest ``f`` over ``[a, b]`` from ``n`` samples with every sampled local maximum
    refined; ``scale`` the samples' largest magnitude; ``None`` when ``f`` is not finite somewhere."""

    xs = [a + (b - a) * i / (n - 1) for i in range(n)]
    xs[-1] = b
    ys = [f(x) for x in xs]
    if not all(math.isfinite(y) for y in ys):
        return None
    top = max(ys)
    scale = max(abs(top), abs(min(ys)))
    first = ys.index(top)
    if top - min(ys) <= FLAT_RTOL * scale:  # a constant up to rounding: where it starts, not where rounding peaks
        return top, xs[0], scale
    best = (top, xs[first])
    tol = REFINE_RTOL * (b - a)
    for i in range(1, n - 1):
        if ys[i] >= ys[i - 1] and ys[i] >= ys[i + 1] and (ys[i] > ys[i - 1] or ys[i] > ys[i + 1]):
            y, x = _golden(f, xs[i - 1], xs[i + 1], xs[i], ys[i], tol)
            if not math.isfinite(y):
                return None
            if y > best[0] or (y == best[0] and x < best[1]):
                best = (y, x)
    value, x = best
    # a plateau (a value held flat, as beyond an own edge) holds two or more samples at the extreme value: report
    # where it starts
    flat = FLAT_RTOL * max(scale, abs(value))
    level = [i for i, y in enumerate(ys) if abs(y - value) <= flat]
    if len(level) >= 2:
        start = min(x, xs[level[0]])
        j = bisect_left(xs, start) - 1  # the last sample before the plateau
        if j < 0:
            x = a
        else:
            lo, hi = xs[j], start
            while hi - lo > tol:
                mid = 0.5 * (lo + hi)
                if abs(f(mid) - value) <= flat:
                    hi = mid
                else:
                    lo = mid
            x = hi
    return value, x, scale


def find_max(f: Callable[[float], float], a: float, b: float, samples: int = SAMPLES) -> Found | None:
    """The largest value of ``f`` over ``[a, b]`` and where (the smallest r of a tie), searched at two sampling
    resolutions; ``None`` when ``f`` is not finite somewhere on the samples."""

    coarse = _maximize_once(f, a, b, samples)
    fine = _maximize_once(f, a, b, 2 * samples - 1)
    if coarse is None or fine is None:
        return None
    (v1, r1, s1), (v2, r2, s2) = coarse, fine
    value_tol = VALUE_RTOL * max(abs(v1), abs(v2)) + FLAT_RTOL * max(s1, s2)
    agreed = abs(v1 - v2) <= value_tol  # a different place with the same value is a tie (or a plateau)
    if agreed and abs(r1 - r2) > LOCATION_RTOL * (b - a) and abs(v1 - v2) <= FLAT_RTOL * max(s1, s2, abs(v1)):
        r2 = min(r1, r2)
    return Found(v2, r2, agreed)


def find_min(f: Callable[[float], float], a: float, b: float, samples: int = SAMPLES) -> Found | None:
    """The smallest value of ``f`` over ``[a, b]`` and where (see ``find_max``)."""

    found = find_max(lambda x: -f(x), a, b, samples)
    return None if found is None else Found(-found.value, found.r, found.agreed)


def _sign_changes_once(g: Callable[[float], float], a: float, b: float, n: int) -> list[float]:
    xs = [a + (b - a) * i / (n - 1) for i in range(n)]
    xs[-1] = b
    ys = [g(x) for x in xs]
    zero = FLAT_RTOL * max(abs(y) for y in ys)
    signs = [0 if abs(y) <= zero else (1 if y > 0 else -1) for y in ys]
    tol = REFINE_RTOL * (b - a)
    roots: list[float] = []
    previous: int | None = None
    for i, sign in enumerate(signs):
        if sign == 0:
            continue
        if previous is not None and sign != signs[previous]:
            lo, hi = xs[previous], xs[i]
            while hi - lo > tol:
                mid = 0.5 * (lo + hi)
                value = g(mid)
                if value == 0.0:
                    lo = hi = mid
                    break
                if (value > 0) == (signs[previous] > 0):
                    lo = mid
                else:
                    hi = mid
            roots.append(0.5 * (lo + hi))
        previous = i
    return roots


def find_sign_changes(g: Callable[[float], float], a: float, b: float,
                      samples: int = SAMPLES) -> tuple[tuple[float, ...], bool]:
    """The points inside ``(a, b)`` where ``g`` changes sign (sorted; a zero touched without a sign change is none)
    and whether the two sampling resolutions found the same set."""

    coarse = _sign_changes_once(g, a, b, samples)
    fine = _sign_changes_once(g, a, b, 2 * samples - 1)
    agreed = len(coarse) == len(fine) and all(abs(p - q) <= LOCATION_RTOL * (b - a) for p, q in zip(coarse, fine))
    return tuple(fine), agreed


def region(r: float, a: float, b: float) -> str:
    """``VERTEX`` (r = 0), ``RIM`` (the domain's end) or ``INTERIOR``."""

    tol = 1e-9 * (b - a)
    if a == 0.0 and r <= a + tol:
        return VERTEX
    if r >= b - tol:
        return RIM
    return INTERIOR


# --------------------------------------------------------------------------------------------- public helpers

def _profile(surface: LensSurface) -> _Profile:
    check_supported(surface)
    return _Profile(surface)


def sag(surface: LensSurface, r: float) -> float:
    """The profile's sag at radius ``r`` (mm, no flat hold); ``Unsupported`` outside the profile's domain or for an
    unsupported surface."""

    profile = _profile(surface)
    try:
        return profile.sag(r)
    except ValueError:
        raise Unsupported("PROFILE_UNDEFINED_IN_DOMAIN",
                          f"surface {surface.surface_id} is not defined at r = {r:g} mm") from None


def slope(surface: LensSurface, r: float) -> float:
    """``dz/dr`` of the profile at ``r`` (infinite at a vertical tangent)."""

    profile = _profile(surface)
    try:
        return profile.slope(r)
    except ValueError:
        raise Unsupported("PROFILE_UNDEFINED_IN_DOMAIN",
                          f"surface {surface.surface_id} is not defined at r = {r:g} mm") from None


def curvature(surface: LensSurface, r: float) -> tuple[float, float]:
    """``(tangential, sagittal)`` curvature (1/mm) at ``r``, convex-positive seen from the air side."""

    profile = _profile(surface)
    try:
        return profile.tangential(r), profile.sagittal(r)
    except ValueError:
        raise Unsupported("PROFILE_UNDEFINED_IN_DOMAIN",
                          f"surface {surface.surface_id} is not defined at r = {r:g} mm") from None


# --------------------------------------------------------------------------------------------- surface facts

@dataclass(frozen=True)
class SurfaceAnalysis:
    """``SurfaceFacts`` plus what the DFM rows report beside them: ``unresolved`` (fact field -> reason code, for the
    fields the two resolutions disagree on or that are not finite), the kind (``TANGENTIAL`` / ``SAGITTAL``) of the
    smallest concave and convex radius, the slope at the domain's rim, and the reference sphere's curvature
    (``None`` for a plane or sphere)."""

    facts: SurfaceFacts
    unresolved: dict[str, str] = field(default_factory=dict)
    concave_kind: str | None = None
    convex_kind: str | None = None
    slope_at_rim_deg: float = 0.0
    reference_curvature: float | None = None


def _extremum(found: Found, a: float, b: float, value: float | None = None) -> Extremum:
    return Extremum(found.value if value is None else value, found.r, region(found.r, a, b))


def _curvature_extreme(profile: _Profile, sign: int, radius: float,
                       unresolved: dict[str, str], name: str) -> tuple[Extremum | None, str | None]:
    """The smallest local radius where ``sign`` * curvature is positive (sign -1: concave, +1: convex)."""

    best: tuple[Found, str] | None = None
    for kind, fn in ((TANGENTIAL, profile.tangential), (SAGITTAL, profile.sagittal)):
        found = find_max(lambda r, fn=fn: sign * fn(r), 0.0, radius)  # type: ignore[misc]
        if found is None:
            unresolved[name] = NON_FINITE_DERIVATIVE
            continue
        if not found.agreed:
            unresolved[name] = SAMPLING_DISAGREES
        if best is None or found.value > best[0].value:
            best = (found, kind)
    if best is None or best[0].value <= CURVATURE_ZERO:
        return None, None
    found, kind = best
    return Extremum(1.0 / found.value, found.r, region(found.r, 0.0, radius)), kind


def analyse_surface(surface: LensSurface, element_id: str, domain: str, radius_mm: float | Decimal) -> SurfaceAnalysis:
    """The facts of ``surface`` over ``[0, radius_mm]`` (``SurfaceFacts`` conventions) with the extra DFM details.
    ``Unsupported`` for a cylindrical surface, an axicon term or a profile not defined over the domain; ``ValueError``
    for a radius that is not a positive finite number."""

    radius = float(radius_mm)
    if not math.isfinite(radius) or radius <= 0.0:
        raise ValueError(f"the domain radius must be a positive number, got {radius_mm!r}")
    shape = check_supported(surface)
    profile = _Profile(surface)
    if not profile.defined_to(radius):
        limit = surface.domain_rho()
        raise Unsupported("PROFILE_UNDEFINED_IN_DOMAIN", f"surface {surface.surface_id}'s profile is defined to r = "
                          f"{limit:.6g} mm only, inside the {domain} domain (r <= {radius:.6g} mm)")
    unresolved: dict[str, str] = {}

    slope_found = find_max(profile.slope_deg, 0.0, radius)
    assert slope_found is not None  # atan2 is finite everywhere on the domain
    if not slope_found.agreed:
        unresolved["max_slope_deg"] = SAMPLING_DISAGREES
    concave, concave_kind = _curvature_extreme(profile, -1, radius, unresolved, "min_concave_radius_mm")
    convex, convex_kind = _curvature_extreme(profile, 1, radius, unresolved, "min_convex_radius_mm")
    if concave is not None and convex is not None:
        form = "MIXED"
    elif concave is not None:
        form = "CONCAVE"
    elif convex is not None:
        form = "CONVEX"
    else:
        form = "PLANO"
    inflections, agreed = find_sign_changes(profile.n2, 0.0, radius)
    if not agreed:
        unresolved["inflections_r_mm"] = SAMPLING_DISAGREES

    rim_sag = profile.sag(radius)
    top = find_max(profile.sag, 0.0, radius)
    bottom = find_max(lambda r: -profile.sag(r), 0.0, radius)
    assert top is not None and bottom is not None  # the profile is defined over the domain
    sag_range: float | None = top.value + bottom.value
    if not (top.agreed and bottom.agreed):
        unresolved["sag_range_mm"] = SAMPLING_DISAGREES
        sag_range = None
    reference_radius: float | None = None
    departure: Extremum | None = None
    departure_slope: Extremum | None = None
    reference_c: float | None = None
    if shape in ("CONIC", "EVEN_ASPHERE") and abs(rim_sag) > radius:
        unresolved["max_abs_departure_um"] = REFERENCE_BEYOND_HEMISPHERE
        unresolved["max_abs_departure_slope_um_per_mm"] = REFERENCE_BEYOND_HEMISPHERE
    elif shape in ("CONIC", "EVEN_ASPHERE"):
        reference = _Reference(radius, rim_sag)
        reference_c = reference.c
        reference_radius = None if reference.c == 0.0 else 1.0 / reference.c
        found = find_max(lambda r: abs(profile.sag(r) - reference.z(r)), 0.0, radius)
        assert found is not None
        if not found.agreed:
            unresolved["max_abs_departure_um"] = SAMPLING_DISAGREES
        departure = Extremum(found.value * 1000.0, found.r, region(found.r, 0.0, radius))
        found = find_max(lambda r: abs(profile.slope(r) - reference.slope(r)), 0.0, radius)
        if found is None:
            unresolved["max_abs_departure_slope_um_per_mm"] = NON_FINITE_DERIVATIVE
        else:
            if not found.agreed:
                unresolved["max_abs_departure_slope_um_per_mm"] = SAMPLING_DISAGREES
            departure_slope = Extremum(found.value * 1000.0, found.r, region(found.r, 0.0, radius))

    order = ("max_slope_deg", "min_concave_radius_mm", "min_convex_radius_mm", "max_abs_departure_um",
             "max_abs_departure_slope_um_per_mm", "inflections_r_mm", "sag_range_mm")
    reason = next((unresolved[name] for name in order if name in unresolved), None)
    facts = SurfaceFacts(
        element_id=element_id, surface_id=surface.surface_id, domain=domain, domain_radius_mm=radius, shape=shape,
        form=form, material_side=profile.side, vertex_radius_mm=surface.radius_mm, sag_at_rim_mm=rim_sag,
        max_slope_deg=_extremum(slope_found, 0.0, radius), min_concave_radius_mm=concave, min_convex_radius_mm=convex,
        reference_radius_mm=reference_radius, max_abs_departure_um=departure,
        max_abs_departure_slope_um_per_mm=departure_slope, inflections_r_mm=inflections,
        state=UNRESOLVED if unresolved else EXACT, reason=reason, method=METHOD, sag_range_mm=sag_range)
    return SurfaceAnalysis(facts, unresolved, concave_kind, convex_kind, profile.slope_deg(radius), reference_c)


def surface_facts(surface: LensSurface, element_id: str, domain: str, radius_mm: float | Decimal) -> SurfaceFacts:
    """The ``SurfaceFacts`` of ``surface`` over the radial domain ``[0, radius_mm]`` (named ``domain``: ``CLEAR``,
    ``MACHINED``, ``TEST``, ...). ``Unsupported`` (``code``, ``message``) for a cylindrical surface, an axicon term or
    a profile not defined over the domain.

    ``reference_radius_mm`` is ``None`` for a plane or sphere (no departure fields) and also for an asphere whose rim
    sag is zero: its reference through the vertex and the rim is then the plane z = 0, and the departure fields hold
    the departure from that plane."""

    return analyse_surface(surface, element_id, domain, radius_mm).facts
