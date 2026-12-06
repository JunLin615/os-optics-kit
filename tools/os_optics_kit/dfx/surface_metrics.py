"""Shape facts of one rotationally symmetric lens surface over a radial domain ``[0, R]``: surface slope, local radii of
curvature, departure from the reference sphere through the vertex and the domain's rim, and inflections.

The profile is the one ``cad.lens_model.LensSurface.profile_sag`` evaluates (part frame, sag along +Z from the
vertex)::

    z(r) = c r^2 / (1 + s(r)) + sum_j A_j r^(4 + 2j),    s(r) = sqrt(1 - (1 + k) c^2 r^2)

Supported: planes, spheres, conics and even aspheres (``SURFACE_SHAPES``). A cylindrical surface or a linear (axicon)
term raises ``Unsupported``, as does a domain the profile is not defined over (``PROFILE_UNDEFINED_IN_DOMAIN``).

Derivatives are analytic. With ``N1 = c r + s P'(r)`` and ``N2 = c + s^3 P''(r)`` (``P`` the polynomial part)::

    z'  = N1 / s = c r / s + P'(r),    z'' = N2 / s^3
    slope angle     atan|z'| = atan2(|N1|, s)                         (finite at a vertical tangent, s = 0)
    tangential      kappa_t = N2 / W^(3/2)
    sagittal        kappa_s = (c + s P'(r) / r) / W^(1/2)              (P'(r) / r a polynomial: defined at r = 0)
    W = s^2 + N1^2 = 1 - k c^2 r^2 + s P'(r) (2 c r + s P'(r))

A curvature is reported convex-positive: multiplied by the material side (+1 for the element's front surface, whose
glass lies on +Z, -1 for its back surface), so a positive value has its centre of curvature inside the glass. The
local radius is its reciprocal.

**Method: certified, not sampled.** Every function above is written once and evaluated three ways (``interval``):
at a float (a point value), on an interval (an enclosure of its range, rounded outward) and on a derivative jet (an
enclosure of its range and derivative). The surface's decimal radius, conic constant and coefficients are enclosed
exactly (``Interval.from_text``); the domain radius and the reference sphere's curvature are the binary floats the
facts state.

* A largest value (slope, curvature, departure, departure slope, sag) is seeded by a sampled search (``SAMPLES``
  equally spaced radii, every sampled local maximum refined by golden-section search; a plateau is located where it
  starts) and then certified by branch and bound (``interval.certified_max``): the attained value is a real point
  evaluation, the bound is an upper bound no value over the domain exceeds. When the two agree within the tolerance
  (``interval.RTOL`` of the value, or the rounding noise of evaluating the function if larger) the fact is exact;
  otherwise it carries the certified bound (``Extremum.bound``; ``SurfaceFacts.sag_range_bound_mm``) and
  ``SurfaceAnalysis.bounded`` names it (``NOT_TIGHT``: the budget ran out first). A smallest value is the largest of
  its negative.
* Inflections are the certified sign changes of ``N2`` inside ``(0, R)`` (``interval.sign_changes``): each reported
  radius holds exactly one sign change, and ``SurfaceFacts.inflection_count`` bounds the number when a sub-interval
  could not be decided (``INFLECTION_UNDECIDED``). Planes, spheres and conics have ``N2 = c``: no inflection.
* A surface is concave (convex) somewhere when the certified largest concave (convex) curvature exceeds
  ``CURVATURE_ZERO`` at a point, nowhere when its bound does not; otherwise the sign is undecided, the radius field
  is unresolved (``CURVATURE_SIGN_UNDECIDED``) and the form is ``None``.
* ``UNRESOLVED`` is kept for a quantity that is not finite (``NON_FINITE_DERIVATIVE``: a vertical tangent) or not
  defined (``REFERENCE_BEYOND_HEMISPHERE``).
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from typing import Any

from ..cad.lens_model import CIRCLE, DOMAIN_MARGIN, FRONT, LensPart, LensSurface, Outline
from . import interval as iv
from .interval import Interval
from .model import BOUNDED, EXACT, UNRESOLVED, Extremum, SurfaceFacts

#: Sampling points of the seed search of a certified extremum (and the first resolution of ``find_max``, whose second
#: uses ``2 * SAMPLES - 1``, every first-resolution point and the midpoints between them).
SAMPLES = 257
#: Golden-section and bisection stop when the bracket is narrower than this fraction of the domain.
REFINE_RTOL = 1e-13
#: ``find_max``: two resolutions agree on an extremum's value within this relative difference.
VALUE_RTOL = 1e-9
#: ... and on its location within this fraction of the domain (unless the values tie).
LOCATION_RTOL = 1e-6
#: Samples of a function whose spread is within this fraction of its magnitude are a constant (rounding noise only).
FLAT_RTOL = 1e-12
#: A curvature (1/mm) at or below this magnitude counts as zero (a radius beyond 10^12 mm) for the surface form.
CURVATURE_ZERO = 1e-12
#: Sub-intervals one certified extremum or sign-change search may evaluate (``interval.BUDGET``).
BUDGET = iv.BUDGET

#: ``SurfaceFacts.region`` values.
VERTEX = "VERTEX"
INTERIOR = "INTERIOR"
RIM = "RIM"
#: Kinds of local radius.
TANGENTIAL = "TANGENTIAL"
SAGITTAL = "SAGITTAL"
#: Reason codes of an unresolved quantity.
SAMPLING_DISAGREES = "SAMPLING_DISAGREES"  # ``find_max`` (the DFM thickness search): two resolutions disagree
NON_FINITE_DERIVATIVE = "NON_FINITE_DERIVATIVE"
#: The vertex-and-rim reference sphere would pass its hemisphere (``|z(R)| > R``): no departure is defined.
REFERENCE_BEYOND_HEMISPHERE = "REFERENCE_BEYOND_HEMISPHERE"
#: Whether the surface is concave (convex) somewhere is not decided: its curvature bound straddles zero.
CURVATURE_SIGN_UNDECIDED = "CURVATURE_SIGN_UNDECIDED"
#: Reason codes of a bounded quantity: the certified bound is not tight to rounding level within the budget ...
NOT_TIGHT = "NOT_TIGHT"
#: ... or a sub-interval may hold a sign change of the tangential curvature that could not be decided.
INFLECTION_UNDECIDED = "INFLECTION_UNDECIDED"

METHOD = (f"analytic derivatives evaluated in outward-rounded interval arithmetic; every extremum seeded by {SAMPLES} "
          "equally spaced samples refined by golden-section search and certified by branch and bound (interval and "
          "mean-value enclosures, monotonicity tests): exact when the certified bound meets the attained value to "
          "rounding level, else bounded; inflections are certified sign changes of the tangential curvature "
          "(enclosures of it and its derivative), their number an interval when one cannot be decided")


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

@dataclass(frozen=True)
class _Constants:
    """The profile's constants as floats (point evaluation) or ``Interval`` records (enclosures): ``c``, ``q = (1 + k)
    c^2``, ``kc2 = k c^2`` and the coefficients of ``H0``, ``H1``, ``H2`` in ``u = r^2`` (``P = u^2 H0``,
    ``P' = r u H1``, ``P'' = u H2``)."""

    c: Any
    q: Any
    kc2: Any
    h0: tuple[Any, ...]
    h1: tuple[Any, ...]
    h2: tuple[Any, ...]


def _horner(coefficients: tuple[Any, ...], u: Any) -> Any:
    h = coefficients[-1]
    for a in reversed(coefficients[:-1]):
        h = h * u + a
    return h


class _Profile:
    """The analytic profile of a supported surface and its derivatives (see the module docstring). Every method takes
    a float (a point value), an ``Interval`` or an ``interval.Jet`` (an enclosure)."""

    def __init__(self, surface: LensSurface) -> None:
        self.surface = surface
        self.c = surface.curvature
        self.k = surface.conic
        self.side = material_side(surface)
        texts = list(surface.coefficients_text)
        while texts and Decimal(texts[-1]) == 0:
            texts.pop()
        self.polynomial = bool(texts)
        floats = [float(a) for a in texts]
        exponents = [4 + 2 * j for j in range(len(texts))]
        c, k = self.c, self.k
        self.point = _Constants(c, (1.0 + k) * c * c, k * c * c, tuple(floats),
                                tuple(n * a for n, a in zip(exponents, floats)),
                                tuple(n * (n - 1) * a for n, a in zip(exponents, floats)))
        ci = iv.ZERO if surface.radius_text is None else 1.0 / Interval.from_text(surface.radius_text)
        ki = iv.ZERO if surface.conic_text is None else Interval.from_text(surface.conic_text)
        c2 = ci ** 2
        exact = [Interval.from_text(a) for a in texts]
        self.enclosure = _Constants(ci, (1.0 + ki) * c2, ki * c2, tuple(exact),
                                    tuple(a * n for n, a in zip(exponents, exact)),
                                    tuple(a * (n * (n - 1)) for n, a in zip(exponents, exact)))

    def _at(self, r: Any) -> _Constants:
        return self.point if isinstance(r, (float, int)) else self.enclosure

    def defined_to(self, radius: float) -> bool:
        return 1.0 - (1.0 + self.k) * self.c * self.c * radius * radius >= -DOMAIN_MARGIN

    def _s(self, k: _Constants, u: Any) -> tuple[Any, Any]:
        """``(s^2, s)`` at ``u = r^2``."""

        root = 1.0 - k.q * u
        return root, iv.sqrt(root, DOMAIN_MARGIN)

    def sag(self, r: Any) -> Any:
        k = self._at(r)
        u = r * r
        _, s = self._s(k, u)
        z = k.c * u / (1.0 + s)
        if self.polynomial:
            z = z + u * u * _horner(k.h0, u)
        return z

    def _n1(self, k: _Constants, r: Any, u: Any, s: Any) -> tuple[Any, Any]:
        """``(N1, P')``."""

        if not self.polynomial:
            return k.c * r, 0.0
        p1 = r * u * _horner(k.h1, u)
        return k.c * r + s * p1, p1

    def slope(self, r: Any) -> Any:
        """``dz/dr`` (a signed infinity at a vertical tangent, for a float)."""

        k = self._at(r)
        u = r * r
        _, s = self._s(k, u)
        z1 = iv.quotient(k.c * r, s)
        if self.polynomial:
            z1 = z1 + r * u * _horner(k.h1, u)
        return z1

    def slope_deg(self, r: Any) -> Any:
        """The angle between the surface normal and the axis, ``atan2(|N1|, s)`` in degrees."""

        k = self._at(r)
        u = r * r
        _, s = self._s(k, u)
        n1, _ = self._n1(k, r, u, s)
        return iv.degrees(iv.atan2(iv.fabs(n1), s))

    def _w(self, k: _Constants, r: Any, u: Any, s: Any) -> Any:
        w = 1.0 - k.kc2 * u
        if self.polynomial:
            p1 = r * u * _horner(k.h1, u)
            w = w + s * p1 * (2.0 * k.c * r + s * p1)
        return w

    def n2(self, r: Any) -> Any:
        """``N2 = c + s^3 P''``: the sign of the tangential curvature (before the material side)."""

        k = self._at(r)
        if not self.polynomial:
            return k.c
        u = r * r
        root, s = self._s(k, u)
        return k.c + root * s * (u * _horner(k.h2, u))

    def tangential(self, r: Any) -> Any:
        """Convex-positive tangential curvature (1/mm)."""

        k = self._at(r)
        u = r * r
        root, s = self._s(k, u)
        w = self._w(k, r, u, s)
        n2 = k.c if not self.polynomial else k.c + root * s * (u * _horner(k.h2, u))
        return self.side * n2 / (w * iv.sqrt(w))

    def sagittal(self, r: Any) -> Any:
        """Convex-positive sagittal curvature (1/mm); at r = 0 the vertex curvature."""

        k = self._at(r)
        u = r * r
        _, s = self._s(k, u)
        w = self._w(k, r, u, s)
        top = k.c if not self.polynomial else k.c + s * (u * _horner(k.h1, u))
        return self.side * top / iv.sqrt(w)


class _Reference:
    """The sphere through the vertex and the profile point ``(R, z(R))``: curvature ``c = 2 z / (R^2 + z^2)`` (zero, a
    plane, when the rim sag is zero), the binary float that defines the reference."""

    def __init__(self, radius: float, sag_at_rim: float) -> None:
        self.c = 2.0 * sag_at_rim / (radius * radius + sag_at_rim * sag_at_rim)
        self._c2_point = self.c * self.c
        self._c2 = Interval(self.c) ** 2

    def _root(self, r: Any) -> Any:
        c2 = self._c2_point if isinstance(r, (float, int)) else self._c2
        return 1.0 - c2 * (r * r)

    def z(self, r: Any) -> Any:
        return self.c * (r * r) / (1.0 + iv.sqrt(self._root(r), DOMAIN_MARGIN))

    def slope(self, r: Any) -> Any:
        return iv.quotient(self.c * r, iv.sqrt(self._root(r), DOMAIN_MARGIN))


# --------------------------------------------------------------------------------------------- numerical search

@dataclass(frozen=True)
class Found:
    """An extremum found by ``find_max`` / ``find_min``: its ``value`` and location ``r`` (the finer resolution's),
    and whether the two sampling resolutions ``agreed``. The surface facts no longer use this sampled search (they
    are certified); the DFM thickness search does."""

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
    """``SurfaceFacts`` plus what the DFM rows report beside them.

    ``unresolved``: fact field -> reason code, for the fields with no usable value (``NON_FINITE_DERIVATIVE``,
    ``REFERENCE_BEYOND_HEMISPHERE``, ``CURVATURE_SIGN_UNDECIDED``); ``bounded``: fact field -> reason code, for the
    fields whose value is not exact but carries a certified bound (``NOT_TIGHT``, ``INFLECTION_UNDECIDED``);
    ``concave_kind`` / ``convex_kind``: the kind (``TANGENTIAL`` / ``SAGITTAL``) of the smallest concave and convex
    radius; ``slope_at_rim_deg``: the slope at the domain's rim; ``reference_curvature``: the reference sphere's
    curvature (``None`` for a plane or sphere); ``inflections_undecided_r_mm``: the radial sub-intervals that may hold
    an inflection not in ``inflections_r_mm``."""

    facts: SurfaceFacts
    unresolved: dict[str, str] = field(default_factory=dict)
    concave_kind: str | None = None
    convex_kind: str | None = None
    slope_at_rim_deg: float = 0.0
    reference_curvature: float | None = None
    bounded: dict[str, str] = field(default_factory=dict)
    inflections_undecided_r_mm: tuple[tuple[float, float], ...] = ()


def _up(x: float) -> float:
    return math.nextafter(x, math.inf)


def _down(x: float) -> float:
    return math.nextafter(x, -math.inf)


class _Facts:
    """The certified searches of one analysis over ``[0, radius]``, recording unresolved and bounded fields."""

    def __init__(self, radius: float, budget: int) -> None:
        self.radius = radius
        self.budget = budget
        self.unresolved: dict[str, str] = {}
        self.bounded: dict[str, str] = {}

    def maximum(self, f: Callable[[Any], Any], name: str) -> iv.Maximum | None:
        """The certified maximum of ``f`` over the domain, seeded by the sampled search; ``None`` (and ``name``
        unresolved) when ``f`` is not finite somewhere on the samples or its bound is not finite."""

        seed = _maximize_once(f, 0.0, self.radius, SAMPLES)
        if seed is None:
            self.unresolved[name] = NON_FINITE_DERIVATIVE
            return None
        value, r, _ = seed
        found = iv.certified_max(f, 0.0, self.radius, seed=(value, r), budget=self.budget)
        if not math.isfinite(found.bound):
            self.unresolved[name] = NON_FINITE_DERIVATIVE
            return None
        return found

    def largest_magnitude(self, g: Callable[[Any], Any], name: str) -> iv.Maximum | None:
        """The certified maximum of ``|g|``: the larger of the certified maxima of ``g`` and ``-g`` (each smooth where
        ``|g|`` has a kink, so the second-order bounds apply)."""

        high = self.maximum(g, name)
        low = self.maximum(lambda r: -g(r), name)
        if high is None or low is None:
            return None
        best = high if high.value >= low.value else low
        bound = max(high.bound, low.bound)
        tolerance = max(high.tolerance, low.tolerance)
        return iv.Maximum(best.value, best.x, bound, bound - best.value <= tolerance, tolerance,
                          high.boxes + low.boxes, high.exhausted or low.exhausted)

    def extremum(self, found: iv.Maximum, name: str, factor: float = 1.0) -> Extremum:
        """``found`` (times ``factor``, a positive unit conversion) as an ``Extremum``: exact when tight, else with
        its bound (``name`` bounded)."""

        bound = None
        if not found.tight:
            self.bounded[name] = NOT_TIGHT
            bound = _up(found.bound * factor)
        return Extremum(found.value * factor, found.r, region(found.r, 0.0, self.radius), bound)


def _curvature_extreme(facts: _Facts, profile: _Profile, sign: int,
                       name: str) -> tuple[Extremum | None, str | None, bool | None]:
    """The smallest local radius where ``sign`` * curvature is positive (sign -1: concave, +1: convex), its kind and
    whether such a point exists (``None``: undecided, the field unresolved)."""

    functions = {TANGENTIAL: profile.tangential, SAGITTAL: profile.sagittal}
    found: list[tuple[iv.Maximum, str]] = []
    for kind, fn in functions.items():
        result = facts.maximum(lambda r, fn=fn: sign * fn(r), name)  # type: ignore[misc]
        if result is None:
            return None, None, None
        found.append((result, kind))
    if all(m.bound <= CURVATURE_ZERO for m, _ in found):
        return None, None, False
    exists = False  # a point where sign * curvature certainly exceeds CURVATURE_ZERO
    for m, kind in found:
        try:
            at = iv.enclose(lambda r, fn=functions[kind]: sign * fn(r), (m.r, m.r))  # type: ignore[misc]
        except ValueError:
            continue
        exists = exists or at.lo > CURVATURE_ZERO
    if not exists:
        facts.unresolved[name] = CURVATURE_SIGN_UNDECIDED
        return None, None, None
    best, kind = max(found, key=lambda item: item[0].value)
    bound = max(m.bound for m, _ in found)
    extremum = Extremum(1.0 / best.value, best.r, region(best.r, 0.0, facts.radius))
    if bound - best.value > max(m.tolerance for m, _ in found):
        facts.bounded[name] = NOT_TIGHT
        extremum = Extremum(extremum.value, extremum.r_mm, extremum.region, _down(1.0 / bound))
    return extremum, kind, True


#: The order in which a fact's reason is chosen for ``SurfaceFacts.reason``.
_FIELD_ORDER = ("max_slope_deg", "min_concave_radius_mm", "min_convex_radius_mm", "max_abs_departure_um",
                "max_abs_departure_slope_um_per_mm", "inflections_r_mm", "sag_range_mm")


def analyse_surface(surface: LensSurface, element_id: str, domain: str, radius_mm: float | Decimal, *,
                    budget: int = BUDGET) -> SurfaceAnalysis:
    """The facts of ``surface`` over ``[0, radius_mm]`` (``SurfaceFacts`` conventions) with the extra DFM details.
    ``budget``: sub-intervals each certified search may evaluate. ``Unsupported`` for a cylindrical surface, an axicon
    term or a profile not defined over the domain; ``ValueError`` for a radius that is not a positive finite number."""

    radius = float(radius_mm)
    if not math.isfinite(radius) or radius <= 0.0:
        raise ValueError(f"the domain radius must be a positive number, got {radius_mm!r}")
    shape = check_supported(surface)
    profile = _Profile(surface)
    if not profile.defined_to(radius):
        limit = surface.domain_rho()
        raise Unsupported("PROFILE_UNDEFINED_IN_DOMAIN", f"surface {surface.surface_id}'s profile is defined to r = "
                          f"{limit:.6g} mm only, inside the {domain} domain (r <= {radius:.6g} mm)")
    facts = _Facts(radius, budget)

    found = facts.maximum(profile.slope_deg, "max_slope_deg")
    assert found is not None  # atan2 is finite everywhere on the domain
    max_slope = facts.extremum(found, "max_slope_deg")
    concave, concave_kind, has_concave = _curvature_extreme(facts, profile, -1, "min_concave_radius_mm")
    convex, convex_kind, has_convex = _curvature_extreme(facts, profile, 1, "min_convex_radius_mm")
    form: str | None
    if has_concave is None or has_convex is None:
        form = None
    elif has_concave and has_convex:
        form = "MIXED"
    elif has_concave:
        form = "CONCAVE"
    elif has_convex:
        form = "CONVEX"
    else:
        form = "PLANO"

    inflections: tuple[float, ...] = ()
    count: tuple[int, int | None] | None = None
    undecided: tuple[tuple[float, float], ...] = ()
    if profile.polynomial:  # planes, spheres and conics: N2 = c, no sign change
        changes = iv.sign_changes(profile.n2, 0.0, radius, budget=budget)
        inflections = changes.roots
        if not changes.exact:
            count, undecided = changes.count, changes.undecided
            facts.bounded["inflections_r_mm"] = INFLECTION_UNDECIDED

    rim_sag = profile.sag(radius)
    top = facts.maximum(profile.sag, "sag_range_mm")
    bottom = facts.maximum(lambda r: -profile.sag(r), "sag_range_mm")
    sag_range: float | None = None
    sag_range_bound: float | None = None
    if top is not None and bottom is not None:
        sag_range = top.value + bottom.value
        if not (top.tight and bottom.tight):
            facts.bounded["sag_range_mm"] = NOT_TIGHT
            sag_range_bound = _up(top.bound + bottom.bound)
    reference_radius: float | None = None
    departure: Extremum | None = None
    departure_slope: Extremum | None = None
    reference_c: float | None = None
    if shape in ("CONIC", "EVEN_ASPHERE") and abs(rim_sag) > radius:
        facts.unresolved["max_abs_departure_um"] = REFERENCE_BEYOND_HEMISPHERE
        facts.unresolved["max_abs_departure_slope_um_per_mm"] = REFERENCE_BEYOND_HEMISPHERE
    elif shape in ("CONIC", "EVEN_ASPHERE"):
        reference = _Reference(radius, rim_sag)
        reference_c = reference.c
        reference_radius = None if reference.c == 0.0 else 1.0 / reference.c
        found = facts.largest_magnitude(lambda r: profile.sag(r) - reference.z(r), "max_abs_departure_um")
        if found is not None:
            departure = facts.extremum(found, "max_abs_departure_um", 1000.0)
        found = facts.largest_magnitude(lambda r: profile.slope(r) - reference.slope(r),
                                        "max_abs_departure_slope_um_per_mm")
        if found is not None:
            departure_slope = facts.extremum(found, "max_abs_departure_slope_um_per_mm", 1000.0)

    unresolved, bounded = facts.unresolved, facts.bounded
    reason = next((unresolved[name] for name in _FIELD_ORDER if name in unresolved),
                  next((bounded[name] for name in _FIELD_ORDER if name in bounded), None))
    state = UNRESOLVED if unresolved else (BOUNDED if bounded else EXACT)
    record = SurfaceFacts(
        element_id=element_id, surface_id=surface.surface_id, domain=domain, domain_radius_mm=radius, shape=shape,
        form=form, material_side=profile.side, vertex_radius_mm=surface.radius_mm, sag_at_rim_mm=rim_sag,
        max_slope_deg=max_slope, min_concave_radius_mm=concave, min_convex_radius_mm=convex,
        reference_radius_mm=reference_radius, max_abs_departure_um=departure,
        max_abs_departure_slope_um_per_mm=departure_slope, inflections_r_mm=inflections,
        state=state, reason=reason, method=METHOD, sag_range_mm=sag_range, inflection_count=count,
        sag_range_bound_mm=sag_range_bound)
    return SurfaceAnalysis(record, unresolved, concave_kind, convex_kind, profile.slope_deg(radius), reference_c,
                           bounded, undecided)


def surface_facts(surface: LensSurface, element_id: str, domain: str, radius_mm: float | Decimal, *,
                  budget: int = BUDGET) -> SurfaceFacts:
    """The ``SurfaceFacts`` of ``surface`` over the radial domain ``[0, radius_mm]`` (named ``domain``: ``CLEAR``,
    ``MACHINED``, ``TEST``, ...). ``Unsupported`` (``code``, ``message``) for a cylindrical surface, an axicon term or
    a profile not defined over the domain.

    ``reference_radius_mm`` is ``None`` for a plane or sphere (no departure fields) and also for an asphere whose rim
    sag is zero: its reference through the vertex and the rim is then the plane z = 0, and the departure fields hold
    the departure from that plane."""

    return analyse_surface(surface, element_id, domain, radius_mm, budget=budget).facts
