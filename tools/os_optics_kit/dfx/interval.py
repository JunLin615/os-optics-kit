"""Validated numerics for the DFX geometry facts: interval arithmetic, derivative enclosures, certified extrema and
certified sign changes. Pure Python, no dependency.

**Intervals.** ``Interval(lo, hi)`` is the closed set of reals between two floats. Every operation encloses the exact
result: a sum is rounded outward by its exact rounding error (``TwoSum``), any other basic operation (``*``, ``/``,
integer powers) and ``sqrt`` (both correctly rounded by IEEE 754) are widened by one unit in the last place each side
with ``math.nextafter``, ``atan`` and ``atan2`` (libm, not guaranteed correctly rounded) by ``LIBM_ULPS`` units. A
result that is exact by construction (a product with 0, a square root of a square) is not widened. An infinite end is
an unbounded side; a division by an interval holding 0 gives a half line or the whole line. ``Interval.from_text``
encloses a decimal text (``"0.1"``) whose binary value is not exact. Plain floats and ints are exact constants.

**Derivative enclosures.** ``Jet(v, d)`` holds a value and its derivative with respect to one variable, each an
``Interval`` or, nested, a ``Jet`` (second derivatives). A function written with ``+ - * / **`` and this module's
``sqrt``, ``atan``, ``atan2``, ``fabs``, ``fmin``, ``fmax``, ``degrees`` and ``quotient`` evaluates three ways: on a
float (a point value), on an ``Interval`` (an enclosure of its range) and on ``variable(X)`` (an enclosure of its
range and of its derivative over ``X``: forward-mode automatic differentiation with intervals). ``fabs`` across zero, and ``fmin`` / ``fmax``
where neither argument is certainly the extreme, use the generalised derivative (the hull of the one-sided ones), for
which the mean-value theorem still holds. An interval square is ``x ** 2`` (tight), not ``x * x`` (which treats the
two factors as independent).

**Certified extrema** (``certified_max`` / ``certified_min`` on ``[a, b]``, ``certified_max_box`` /
``certified_min_box`` on a box of any dimension): branch and bound. The incumbent is the best point value seen (a
seed, such as a sampled search, the box corners and every sub-box centre); a sub-box is discarded once an upper bound
of ``f`` over it is at or below the incumbent plus the tolerance. The upper bound of a sub-box is the smaller of its
interval enclosure, its mean-value (centred) form ``f(m) + f'(X) (X - m)`` and, in one variable, its second-order
Taylor form ``f(m) + f'(m) (X - m) + f''(X) (X - m)^2 / 2`` (which stays tight where ``f`` is a small difference of
large terms, such as a departure from a reference sphere); where a partial derivative enclosure
does not change sign the box collapses to the face the maximum lies on, and a box collapsed to a point is evaluated
exactly. The rest is split (``SPLIT``, slightly off centre so that a split rarely lands on a root) until the budget of
sub-boxes is used or a sub-box is narrower than the minimum width. The result is the incumbent (a real point
evaluation and where), a certified upper bound (no value of ``f`` over the box exceeds it) and whether the two agree
within the tolerance ``max(rtol * |value|, atol, NOISE_FACTOR * rounding noise)``, the rounding noise being the
largest width of an interval enclosure of ``f`` at a single point (what evaluating ``f`` in binary floating point
cannot resolve). Noise that alone exceeds ``NOISE_LIMIT`` (a slope next to a vertical tangent) ends the search but
settles nothing: the result is then not tight. A result that is not tight states certified ends on both sides: its
value is the lower end of the enclosure of ``f`` where the incumbent was attained, not its floating-point value.

**Certified sign changes** (``sign_changes``): ``[a, b]`` is split into sub-intervals until each is classified: the
enclosure of ``g`` excludes 0 (one sign), or touches 0 from one side only (never of the other sign), or ``g'``
excludes 0 (monotonic: at most one sign change; adjacent monotonic sub-intervals of the same direction are merged),
or, at the minimum width or out of budget, ``g''`` excludes 0 (at most two sign changes) or nothing is known. The
number of sign changes is bounded by enumerating the sign sequences every sub-interval allows, so the count is an
interval ``[lower, upper]`` (``upper`` ``None``: no finite bound). A monotonic run whose two ends have strictly
opposite signs holds exactly one sign change, located by bisection: those are the reported roots.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any, Union

_INF = math.inf
#: Units in the last place by which a libm ``atan`` / ``atan2`` result is widened (glibc documents < 1 ulp).
LIBM_ULPS = 2


def _dn(x: float) -> float:
    return math.nextafter(x, -_INF)


def _up(x: float) -> float:
    return math.nextafter(x, _INF)


def _sum(x: float, y: float) -> tuple[float, float]:
    """``(lower, upper)`` floats enclosing the exact ``x + y`` (Knuth's TwoSum: exact error, one-sided widening)."""

    s = x + y
    if not math.isfinite(s):
        if math.isfinite(x) and math.isfinite(y):  # overflow
            return (_dn(s), s) if s > 0 else (s, _up(s))
        return s, s
    bp = s - x
    err = (x - (s - bp)) + (y - bp)
    if err == 0.0:
        return s, s
    return (s, _up(s)) if err > 0.0 else (_dn(s), s)


def _prod(x: float, y: float) -> tuple[float, float]:
    """``(lower, upper)`` floats enclosing the exact ``x * y`` (``0 * inf`` = 0: an infinite end is not a member)."""

    if x == 0.0 or y == 0.0:
        return 0.0, 0.0
    p = x * y
    if x == 1.0 or y == 1.0 or x == -1.0 or y == -1.0:
        return p, p
    return _dn(p), _up(p)


def _quot(x: float, y: float) -> tuple[float, float]:
    if x == 0.0:
        return 0.0, 0.0
    p = x / y
    if p != p:  # inf / inf
        return -_INF, _INF
    if math.isinf(y):  # finite / inf: the limit 0
        return 0.0, 0.0
    if y == 1.0 or y == -1.0:
        return p, p
    return _dn(p), _up(p)


def _sqrt_bounds(x: float) -> tuple[float, float]:
    y = math.sqrt(x)
    if math.isinf(y):
        return y, y
    if y * y == x and Fraction(y) ** 2 == Fraction(x):
        return y, y
    return max(0.0, _dn(y)), _up(y)


def _widen(x: float, ulps: int) -> tuple[float, float]:
    lo = hi = x
    for _ in range(ulps):
        lo, hi = _dn(lo), _up(hi)
    return lo, hi


Number = Union[float, int, "Interval", "Jet"]


class Interval:
    """The closed interval ``[lo, hi]`` of reals (see the module docstring). A NaN end becomes unbounded."""

    __slots__ = ("lo", "hi")

    def __init__(self, lo: float, hi: float | None = None) -> None:
        lo = float(lo)
        hi = lo if hi is None else float(hi)
        if lo != lo:
            lo = -_INF
        if hi != hi:
            hi = _INF
        if lo > hi:
            raise ValueError(f"an interval needs lo <= hi, got [{lo!r}, {hi!r}]")
        self.lo = lo
        self.hi = hi

    @classmethod
    def from_text(cls, text: str) -> Interval:
        """The decimal number ``text`` (``"0.1"``): its float when exact, else the floats on either side of it."""

        value = float(text)
        if Decimal(value) == Decimal(text):
            return cls(value)
        return cls(_dn(value), _up(value))

    def __repr__(self) -> str:
        return f"Interval({self.lo!r}, {self.hi!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Interval) and self.lo == other.lo and self.hi == other.hi

    def __hash__(self) -> int:
        return hash((self.lo, self.hi))

    @property
    def width(self) -> float:
        return _up(self.hi - self.lo) if self.hi > self.lo else 0.0

    @property
    def mid(self) -> float:
        if math.isinf(self.lo) or math.isinf(self.hi):
            return 0.0 if self.lo < 0.0 < self.hi else (self.lo if math.isinf(self.hi) else self.hi)
        return self.lo + 0.5 * (self.hi - self.lo)

    def contains(self, x: float) -> bool:
        return self.lo <= x <= self.hi

    def excludes_zero(self) -> bool:
        return self.lo > 0.0 or self.hi < 0.0

    # arithmetic ---------------------------------------------------------------------------------------------

    def __add__(self, other: Any) -> Any:
        if isinstance(other, (float, int)):
            other = Interval(other)
        elif not isinstance(other, Interval):
            return NotImplemented
        return Interval(_sum(self.lo, other.lo)[0], _sum(self.hi, other.hi)[1])

    __radd__ = __add__

    def __neg__(self) -> Interval:
        return Interval(-self.hi, -self.lo)

    def __sub__(self, other: Any) -> Any:
        if isinstance(other, (float, int)):
            other = Interval(other)
        elif not isinstance(other, Interval):
            return NotImplemented
        return Interval(_sum(self.lo, -other.hi)[0], _sum(self.hi, -other.lo)[1])

    def __rsub__(self, other: Any) -> Any:
        if isinstance(other, (float, int)):
            return Interval(other) - self
        return NotImplemented

    def __mul__(self, other: Any) -> Any:
        if isinstance(other, (float, int)):
            x = float(other)
            a, b = _prod(self.lo, x), _prod(self.hi, x)
            return Interval(min(a[0], b[0]), max(a[1], b[1]))
        if not isinstance(other, Interval):
            return NotImplemented
        if self.lo >= 0.0 and other.lo >= 0.0:
            return Interval(_prod(self.lo, other.lo)[0], _prod(self.hi, other.hi)[1])
        lo, hi = _INF, -_INF
        for x in (self.lo, self.hi):
            for y in (other.lo, other.hi):
                p_lo, p_hi = _prod(x, y)
                lo, hi = min(lo, p_lo), max(hi, p_hi)
        return Interval(lo, hi)

    __rmul__ = __mul__

    def __truediv__(self, other: Any) -> Any:
        if isinstance(other, (float, int)):
            other = Interval(other)
        elif not isinstance(other, Interval):
            return NotImplemented
        if other.lo > 0.0 or other.hi < 0.0:
            lo, hi = _INF, -_INF
            for x in (self.lo, self.hi):
                for y in (other.lo, other.hi):
                    q_lo, q_hi = _quot(x, y)
                    lo, hi = min(lo, q_lo), max(hi, q_hi)
            return Interval(lo, hi)
        if self.lo == 0.0 and self.hi == 0.0 and (other.lo != 0.0 or other.hi != 0.0):
            return Interval(0.0)
        if other.lo == 0.0 and other.hi > 0.0:  # the divisor in (0, hi]
            if self.lo >= 0.0:
                return Interval(_quot(self.lo, other.hi)[0], _INF)
            if self.hi <= 0.0:
                return Interval(-_INF, _quot(self.hi, other.hi)[1])
        if other.hi == 0.0 and other.lo < 0.0:  # the divisor in [lo, 0)
            if self.lo >= 0.0:
                return Interval(-_INF, _quot(self.lo, other.lo)[1])
            if self.hi <= 0.0:
                return Interval(_quot(self.hi, other.lo)[0], _INF)
        return Interval(-_INF, _INF)

    def __rtruediv__(self, other: Any) -> Any:
        if isinstance(other, (float, int)):
            return Interval(other) / self
        return NotImplemented

    def __pow__(self, n: int) -> Interval:
        if not isinstance(n, int) or n < 0:
            raise ValueError("an interval power needs a non-negative integer exponent")
        if n == 0:
            return Interval(1.0)
        if n == 1:
            return self
        if self.lo >= 0.0:
            return Interval(_power(self.lo, n, False), _power(self.hi, n, True))
        if self.hi <= 0.0:
            a, b = _power(-self.hi, n, False), _power(-self.lo, n, True)
            return Interval(a, b) if n % 2 == 0 else Interval(-b, -a)
        top = _power(max(-self.lo, self.hi), n, True)
        if n % 2 == 0:
            return Interval(0.0, top)
        return Interval(-_power(-self.lo, n, True), _power(self.hi, n, True))


def _power(x: float, n: int, upward: bool) -> float:
    """``x ** n`` for ``x >= 0`` rounded down (``upward`` false) or up."""

    if x == 0.0 or x == 1.0 or math.isinf(x):
        return x
    y = x
    for _ in range(n - 1):
        y = _prod(y, x)[1 if upward else 0]
    return y


def hull(a: Interval, b: Interval) -> Interval:
    """The smallest interval holding both."""

    return Interval(min(a.lo, b.lo), max(a.hi, b.hi))


def _inner(x: Any) -> Any:
    while isinstance(x, Jet):
        x = x.v
    return x


class Jet:
    """A value ``v`` and its derivative ``d`` with respect to one variable (see the module docstring). ``v`` and
    ``d`` are ``Interval`` records, or ``Jet`` records for a nested (second-order) jet; a float or ``Interval``
    operand is a constant."""

    __slots__ = ("v", "d")

    def __init__(self, v: Any, d: Any) -> None:
        self.v = v
        self.d = d

    def __repr__(self) -> str:
        return f"Jet({self.v!r}, {self.d!r})"

    def __add__(self, o: Any) -> Jet:
        if isinstance(o, Jet):
            return Jet(self.v + o.v, self.d + o.d)
        return Jet(self.v + o, self.d)

    __radd__ = __add__

    def __neg__(self) -> Jet:
        return Jet(-self.v, -self.d)

    def __sub__(self, o: Any) -> Jet:
        if isinstance(o, Jet):
            return Jet(self.v - o.v, self.d - o.d)
        return Jet(self.v - o, self.d)

    def __rsub__(self, o: Any) -> Jet:
        return Jet(o - self.v, -self.d)

    def __mul__(self, o: Any) -> Jet:
        if isinstance(o, Jet):
            return Jet(self.v * o.v, self.d * o.v + self.v * o.d)
        return Jet(self.v * o, self.d * o)

    __rmul__ = __mul__

    def __truediv__(self, o: Any) -> Jet:
        if isinstance(o, Jet):
            q = self.v / o.v
            return Jet(q, (self.d - q * o.d) / o.v)
        return Jet(self.v / o, self.d / o)

    def __rtruediv__(self, o: Any) -> Jet:
        q = o / self.v
        return Jet(q, -(q * self.d) / self.v)

    def __pow__(self, n: int) -> Jet:
        if n == 0:
            return Jet(self.v ** 0, self.d * 0.0)
        if n == 1:
            return self
        return Jet(self.v ** n, n * (self.v ** (n - 1)) * self.d)


ONE = Interval(1.0)
ZERO = Interval(0.0)
#: ``180 / pi`` enclosed (``math.pi`` and the division each round once).
_DEG = Interval(*_widen(180.0 / math.pi, 2))
_HALF_PI = _widen(math.pi / 2, 2)[1]
_PI = _widen(math.pi, 2)[1]


def variable(lo: float, hi: float | None = None, order: int = 1) -> Jet:
    """The independent variable over ``[lo, hi]`` as a jet: first order (``Jet(X, 1)``) or, with ``order=2``, a
    nested jet whose ``.d.d`` part encloses the second derivative."""

    x = Interval(lo, hi)
    if order == 1:
        return Jet(x, ONE)
    if order == 2:
        return Jet(Jet(x, ONE), Jet(ONE, ZERO))
    raise ValueError("order must be 1 or 2")


def _lift(x: Any, like: Jet) -> Jet:
    if isinstance(x, Jet):
        return x
    if isinstance(like.v, Jet):
        return Jet(_lift(x, like.v), _lift(0.0, like.v))
    return Jet(x, 0.0)


def sqrt(x: Any, margin: float = 0.0) -> Any:
    """``sqrt(x)``; an argument in ``[-margin, 0)`` counts as 0 (a rounding-level overshoot), one below ``-margin``
    raises ``ValueError`` (outside the domain)."""

    if isinstance(x, Jet):
        r = sqrt(x.v, margin)
        return Jet(r, x.d / (2.0 * r))
    if isinstance(x, Interval):
        if x.hi < -margin:
            raise ValueError("outside the square root's domain")
        lo, hi = max(x.lo, 0.0), max(x.hi, 0.0)
        return Interval(_sqrt_bounds(lo)[0], _sqrt_bounds(hi)[1])
    if x < 0.0:
        if x < -margin:
            raise ValueError("outside the square root's domain")
        return 0.0
    return math.sqrt(x)


def atan(x: Any) -> Any:
    if isinstance(x, Jet):
        return Jet(atan(x.v), x.d / (1.0 + x.v * x.v))
    if isinstance(x, Interval):
        lo = -_HALF_PI if x.lo == -_INF else (0.0 if x.lo == 0.0 else _widen(math.atan(x.lo), LIBM_ULPS)[0])
        hi = _HALF_PI if x.hi == _INF else (0.0 if x.hi == 0.0 else _widen(math.atan(x.hi), LIBM_ULPS)[1])
        return Interval(max(lo, -_HALF_PI), min(hi, _HALF_PI))
    return math.atan(x)


def atan2(y: Any, x: Any) -> Any:
    """``atan2(y, x)``. An interval ``x`` must lie in ``x >= 0`` (the right half plane, where ``atan2`` is
    monotonic in each argument); elsewhere the enclosure is ``[-pi, pi]``."""

    if isinstance(y, Jet) or isinstance(x, Jet):
        like = y if isinstance(y, Jet) else x
        yj, xj = _lift(y, like), _lift(x, like)
        return Jet(atan2(yj.v, xj.v), (xj.v * yj.d - yj.v * xj.d) / (xj.v * xj.v + yj.v * yj.v))
    if isinstance(y, Interval) or isinstance(x, Interval):
        yi = y if isinstance(y, Interval) else Interval(y)
        xi = x if isinstance(x, Interval) else Interval(x)
        if xi.lo < 0.0:
            return Interval(-_PI, _PI)
        lo = _atan2_bound(yi.lo, xi.hi if yi.lo >= 0.0 else xi.lo, False)
        hi = _atan2_bound(yi.hi, xi.lo if yi.hi >= 0.0 else xi.hi, True)
        return Interval(max(lo, -_HALF_PI), min(hi, _HALF_PI))
    return math.atan2(y, x)


def _atan2_bound(y: float, x: float, upward: bool) -> float:
    if y == 0.0:
        return 0.0
    value = math.atan2(y, x)
    return _widen(value, LIBM_ULPS)[1 if upward else 0]


def fabs(x: Any) -> Any:
    if isinstance(x, Jet):
        inner = _inner(x.v)
        if inner.lo >= 0.0:
            return x
        if inner.hi <= 0.0:
            return -x
        if isinstance(x.d, Jet):
            raise ValueError("a nested jet of |f| across f = 0 is not supported")
        return Jet(fabs(x.v), hull(x.d, -x.d))
    if isinstance(x, Interval):
        if x.lo >= 0.0:
            return x
        if x.hi <= 0.0:
            return -x
        return Interval(0.0, max(-x.lo, x.hi))
    return abs(x)


def fmin(a: Any, b: Any) -> Any:
    """``min(a, b)``. For jets where neither is certainly the smaller, the derivative is the hull of both (the
    generalised gradient, for which the mean-value theorem holds); a nested jet there raises ``ValueError``."""

    return _extreme(a, b, lower=True)


def fmax(a: Any, b: Any) -> Any:
    """``max(a, b)`` (see ``fmin``)."""

    return _extreme(a, b, lower=False)


def _extreme(a: Any, b: Any, lower: bool) -> Any:
    if isinstance(a, Jet) or isinstance(b, Jet):
        like = a if isinstance(a, Jet) else b
        aj, bj = _lift(a, like), _lift(b, like)
        av, bv = _as_interval(aj.v), _as_interval(bj.v)
        if (av.hi <= bv.lo) if lower else (av.lo >= bv.hi):
            return aj
        if (bv.hi <= av.lo) if lower else (bv.lo >= av.hi):
            return bj
        if isinstance(aj.d, Jet) or isinstance(bj.d, Jet):
            raise ValueError("a nested jet of min / max where neither side is certainly the extreme")
        return Jet(_extreme(aj.v, bj.v, lower), hull(_as_interval(aj.d), _as_interval(bj.d)))
    if isinstance(a, Interval) or isinstance(b, Interval):
        ai = a if isinstance(a, Interval) else Interval(a)
        bi = b if isinstance(b, Interval) else Interval(b)
        if lower:
            return Interval(min(ai.lo, bi.lo), min(ai.hi, bi.hi))
        return Interval(max(ai.lo, bi.lo), max(ai.hi, bi.hi))
    return min(a, b) if lower else max(a, b)


def degrees(x: Any) -> Any:
    """Radians to degrees."""

    if isinstance(x, Jet):
        return Jet(degrees(x.v), degrees(x.d))
    if isinstance(x, Interval):
        return x * _DEG
    return math.degrees(x)


def quotient(a: Any, b: Any) -> Any:
    """``a / b``; for floats, a zero ``b`` gives a signed infinity (a vertical tangent) instead of an error."""

    if isinstance(a, float) and isinstance(b, float) and b == 0.0:
        return math.copysign(_INF, a) if a != 0.0 else math.nan
    return a / b


def enclose(f: Callable[..., Any], *box: tuple[float, float]) -> Interval:
    """The interval enclosure of ``f`` over ``box`` (one ``(lo, hi)`` per argument)."""

    return _as_interval(f(*(Interval(lo, hi) for lo, hi in box)))


def _as_interval(x: Any) -> Interval:
    x = _inner(x)
    if isinstance(x, Interval):
        return x
    return Interval(x)


# --------------------------------------------------------------------------------------------- certified extrema

#: Default relative tolerance of a certified extremum: the bound and the attained value agree to this fraction of
#: the function's scale (rounding level for the 12 significant digits the checker reports).
RTOL = 1e-12
#: The rounding noise (width of a point enclosure) times this factor is the smallest tolerance.
NOISE_FACTOR = 8.0
#: The largest gap between the attained value and the bound a tight result may have, whatever the rounding noise:
#: this fraction of the value (a hemisphere's 90 degrees is certified to 1.5e-8 of it) ...
NOISE_LIMIT = 1e-6
#: ... or, for a value near zero, this much in the function's own unit (mm, mm/mm, degrees).
NOISE_FLOOR = 1e-9
#: Default budget: sub-boxes evaluated by one branch and bound.
BUDGET = 3000
#: Split ratio of a sub-box (off centre, so that a split rarely lands exactly on a root or a nice number).
SPLIT = 0.4990234375
#: The second-order Taylor bound is tried on sub-boxes at most this fraction of the domain wide (on wider ones it
#: rarely discards anything and costs three first-order evaluations).
TAYLOR_WIDTH = 1.0 / 64
#: Default minimum sub-box width, relative to the domain.
MIN_WIDTH_RTOL = 2.0 ** -46


@dataclass(frozen=True)
class Maximum:
    """A certified maximum (``certified_max``; for ``certified_min`` the same with signs reversed: ``value`` the
    smallest value attained, ``bound`` a certified lower bound).

    ``value``: ``f`` evaluated in floating point at ``x`` (a real point of the domain, ``x[0]`` in one variable), or,
    when the result is not tight, a certified lower bound of ``f`` at ``x``, so that the maximum lies in
    ``[value, bound]``; ``bound``: no value of ``f`` over the domain exceeds it (``bound >= value``; ``inf`` when the
    enclosures are not finite); ``tight``: ``bound - value <= tolerance`` (``value`` is the maximum to rounding level);
    ``tolerance``: the largest gap a tight result may have; ``boxes``: the sub-boxes evaluated; ``exhausted``: the
    budget ran out."""

    value: float
    x: tuple[float, ...]
    bound: float
    tight: bool
    tolerance: float
    boxes: int
    exhausted: bool = False

    @property
    def r(self) -> float:
        """The location in one variable."""

        return self.x[0]


def _point_value(f: Callable[..., Any], x: Sequence[float]) -> float:
    try:
        value = float(f(*x))
    except (ValueError, ZeroDivisionError, OverflowError):
        return math.nan
    return value


def certified_max_box(f: Callable[..., Any], box: Sequence[tuple[float, float]], *,
                      seed: tuple[float, Sequence[float]] | None = None, scale: float | None = None,
                      rtol: float = RTOL, atol: float = 0.0, budget: int = BUDGET,
                      min_width: Sequence[float] | None = None, second_order: bool = True) -> Maximum:
    """The certified maximum of ``f`` over ``box`` (``[(lo, hi), ...]``, one pair per argument; see the module
    docstring). ``f`` is evaluated on floats, ``Interval`` and ``Jet`` arguments. ``seed``: ``(value, point)``, a
    known point value (a sampled search's best); a point found later replaces it only when it is larger by more than
    the tolerance, so a seed that reports a tie or a plateau where it starts keeps that place. ``scale``: a magnitude
    the relative tolerance applies to at least (default: the incumbent's own magnitude only).
    ``min_width``: per dimension, sub-boxes narrower than this are not split (default ``MIN_WIDTH_RTOL`` of the box).
    ``second_order``: in one variable, also try the second-order Taylor bound (nested jets) on a sub-box the
    mean-value form does not discard.
    """

    dims = len(box)
    if dims == 0:
        raise ValueError("an empty box")
    widths = [float(hi) - float(lo) for lo, hi in box]
    if any(not w >= 0.0 for w in widths):
        raise ValueError("a box needs lo <= hi in every dimension")
    floor = list(min_width) if min_width is not None else [w * MIN_WIDTH_RTOL for w in widths]
    search = _Search(f, rtol, atol, 0.0 if scale is None else abs(scale), second_order)
    search.width = widths[0] if dims == 1 else 0.0
    if seed is not None:
        search.offer(float(seed[0]), tuple(float(t) for t in seed[1]), force=True)
    corners: list[tuple[float, ...]] = [()]
    for lo, hi in box:
        corners = [c + (t,) for c in corners for t in ((float(lo),) if hi == lo else (float(lo), float(hi)))]
    for corner in corners:
        search.offer(_point_value(f, corner), corner)
    if not search.where:
        search.where = corners[0]

    heap: list[tuple[float, int, tuple[tuple[float, float], ...]]] = []
    counter = 0

    def evaluate(sub: tuple[tuple[float, float], ...]) -> None:
        nonlocal counter
        bounded = search.bound(sub)
        if bounded is None:
            return
        upper, face = bounded
        counter += 1
        heapq.heappush(heap, (-upper, counter, face))

    evaluate(tuple((float(lo), float(hi)) for lo, hi in box))
    exhausted = False
    while heap:
        neg, _, sub = heap[0]
        upper = -neg
        if upper <= search.best + search.tol:
            break
        if search.boxes >= budget:
            exhausted = True
            break
        heapq.heappop(heap)
        free = [i for i in range(dims) if sub[i][1] - sub[i][0] > floor[i]]
        if not free:
            search.seen(upper)
            continue
        axis = max(free, key=lambda i: (sub[i][1] - sub[i][0]) / (widths[i] or 1.0))
        lo, hi = sub[axis]
        cut = lo + SPLIT * (hi - lo)
        if not lo < cut < hi:
            search.seen(upper)
            continue
        for part in ((lo, cut), (cut, hi)):
            child = list(sub)
            child[axis] = part
            evaluate(tuple(child))
    for neg, _, _ in heap:
        search.seen(-neg)
    best = search.best
    bound = max(search.bound_seen, best)
    if math.isnan(best) or best == _INF or best == -_INF:
        bound = _INF
    limit = max(NOISE_FLOOR, NOISE_LIMIT * abs(best)) if math.isfinite(best) else _INF
    tolerance = min(search.tol, limit)
    attained = search.attained()
    tight = math.isfinite(bound) and bound - best <= tolerance and bound - attained <= limit
    return Maximum(best if tight else attained, search.where, bound, tight, tolerance, search.boxes, exhausted)


class _Search:
    """The state of one branch and bound: the incumbent (``best`` at ``where``), the tolerance, the largest upper
    bound of a sub-box set aside (``bound_seen``) and the sub-boxes evaluated."""

    def __init__(self, f: Callable[..., Any], rtol: float, atol: float, scale: float,
                 second_order: bool = True) -> None:
        self.f = f
        self.second_order = second_order
        self.width = 0.0
        self.rtol, self.atol, self.scale = rtol, atol, scale
        self.noise = 0.0
        self.best = -_INF
        self.where: tuple[float, ...] = ()
        self.bound_seen = -_INF
        self.boxes = 0
        self.tol = atol

    def _retol(self) -> None:
        magnitude = abs(self.best) if math.isfinite(self.best) else 0.0
        tol = max(self.rtol * max(self.scale, magnitude), self.atol, NOISE_FACTOR * self.noise)
        self.tol = tol if math.isfinite(tol) else self.atol

    def _noise(self, enclosure: Interval) -> None:
        width = enclosure.width
        if math.isfinite(width):
            self.noise = max(self.noise, width)

    def offer(self, value: float, point: tuple[float, ...], force: bool = False) -> None:
        """A point value: the new incumbent when it beats the old one by more than the tolerance (``force``: always)."""

        if math.isnan(value) or value == -_INF:
            return
        if force or self.best == -_INF or value > self.best + self.tol:
            self.best, self.where = value, point
            try:
                self._noise(enclose(self.f, *((t, t) for t in point)))
            except (ValueError, ZeroDivisionError, OverflowError):
                pass
        self._retol()

    def attained(self) -> float:
        """A certified lower bound of ``f`` at the incumbent's point (its floating-point value where ``f`` cannot be
        enclosed there)."""

        try:
            low = enclose(self.f, *((t, t) for t in self.where)).lo
        except (ValueError, ZeroDivisionError, OverflowError):
            return self.best
        return min(self.best, low) if math.isfinite(low) else self.best

    def _taylor(self, box: tuple[float, float], centre: float) -> float:
        """The second-order Taylor bound ``f(m) + f'(m) (X - m) + f''(X) (X - m)^2 / 2`` over ``box`` (one variable):
        free of the cancellation that widens ``f'(X)`` when ``f`` is a small difference of large terms."""

        try:
            whole = self.f(variable(box[0], box[1], order=2))
            at = self.f(variable(centre, centre, order=2))
            if not (isinstance(whole, Jet) and isinstance(whole.d, Jet) and isinstance(at, Jet)
                    and isinstance(at.v, Jet)):
                return _INF
            h = Interval(box[0], box[1]) - centre
            bound = _as_interval(at.v.v) + _as_interval(at.v.d) * h + 0.5 * (_as_interval(whole.d.d) * h ** 2)
        except (ValueError, ZeroDivisionError, OverflowError):
            return _INF
        return bound.hi

    def seen(self, upper: float) -> None:
        self.bound_seen = max(self.bound_seen, upper)

    def bound(self, sub: tuple[tuple[float, float], ...]) -> tuple[float, tuple[tuple[float, float], ...]] | None:
        """Bound ``f`` over ``sub``: ``None`` when it is resolved (collapsed to a point or below the incumbent plus
        the tolerance; its bound recorded), else its upper bound and the face of ``sub`` the maximum lies on (``sub``
        itself unless a partial derivative does not change sign over it), to be split."""

        self.boxes += 1
        dims = len(sub)
        for _ in range(dims + 1):
            free = [i for i in range(dims) if sub[i][1] > sub[i][0]]
            if not free:
                break
            jets = _gradient(self.f, sub, free)
            if jets is None:
                return _INF, sub
            value, grads = jets
            new = list(sub)
            for i, g in zip(free, grads):  # monotonic along i: the maximum lies on the face it rises to
                if g.lo >= 0.0:
                    new[i] = (sub[i][1], sub[i][1])
                elif g.hi <= 0.0:
                    new[i] = (sub[i][0], sub[i][0])
            if tuple(new) != sub:
                sub = tuple(new)
                continue
            upper = value.hi
            centre = tuple(lo + 0.5 * (hi - lo) for lo, hi in sub)
            try:  # the mean-value form about the centre
                spread = enclose(self.f, *((t, t) for t in centre))
                self._noise(spread)
                for i, g in zip(free, grads):
                    spread = spread + g * (Interval(sub[i][0], sub[i][1]) - centre[i])
                upper = min(upper, spread.hi)
            except (ValueError, ZeroDivisionError, OverflowError):
                pass
            self.offer(_point_value(self.f, centre), centre)
            if (upper > self.best + self.tol and dims == 1 and self.second_order
                    and sub[0][1] - sub[0][0] <= TAYLOR_WIDTH * self.width):
                upper = min(upper, self._taylor(sub[0], centre[0]))
            if upper <= self.best + self.tol:
                self.seen(upper)
                return None
            return upper, sub
        point = tuple(lo for lo, _ in sub)
        try:
            at_point = enclose(self.f, *((t, t) for t in point))
            self._noise(at_point)
            upper = at_point.hi
        except (ValueError, ZeroDivisionError, OverflowError):
            upper = _INF
        self.offer(_point_value(self.f, point), point)
        self.seen(upper)
        return None


def _gradient(f: Callable[..., Any], sub: Sequence[tuple[float, float]],
              free: Sequence[int]) -> tuple[Interval, list[Interval]] | None:
    """The enclosure of ``f`` over ``sub`` and of its partial derivatives along ``free`` (one jet per direction),
    ``None`` when ``f`` cannot be enclosed there."""

    value: Interval | None = None
    grads: list[Interval] = []
    for i in free:
        args = [Jet(Interval(lo, hi), ONE if j == i else ZERO) for j, (lo, hi) in enumerate(sub)]
        try:
            out = f(*args)
        except (ValueError, ZeroDivisionError, OverflowError):
            return None
        if not isinstance(out, Jet):  # f does not depend on its arguments
            v = _as_interval(out)
            return v, [ZERO for _ in free]
        v, d = _as_interval(out.v), _as_interval(out.d)
        value = v if value is None else Interval(max(value.lo, v.lo), min(value.hi, v.hi))
        grads.append(d)
    assert value is not None
    return value, grads


def certified_min_box(f: Callable[..., Any], box: Sequence[tuple[float, float]], *,
                      seed: tuple[float, Sequence[float]] | None = None, **options: Any) -> Maximum:
    """The certified minimum of ``f`` over ``box``: ``value`` the smallest value attained (at ``x``), ``bound`` a
    certified lower bound (``bound <= value``); see ``certified_max_box``."""

    flipped = None if seed is None else (-seed[0], seed[1])
    found = certified_max_box(lambda *x: -f(*x), box, seed=flipped, **options)
    return Maximum(-found.value, found.x, -found.bound, found.tight, found.tolerance, found.boxes, found.exhausted)


def certified_max(f: Callable[[Any], Any], a: float, b: float, *, seed: tuple[float, float] | None = None,
                  **options: Any) -> Maximum:
    """The certified maximum of ``f`` over ``[a, b]`` (see ``certified_max_box``); ``seed`` ``(value, x)``."""

    return certified_max_box(f, [(a, b)], seed=None if seed is None else (seed[0], (seed[1],)), **options)


def certified_min(f: Callable[[Any], Any], a: float, b: float, *, seed: tuple[float, float] | None = None,
                  **options: Any) -> Maximum:
    """The certified minimum of ``f`` over ``[a, b]`` (see ``certified_min_box``); ``seed`` ``(value, x)``."""

    return certified_min_box(f, [(a, b)], seed=None if seed is None else (seed[0], (seed[1],)), **options)


# --------------------------------------------------------------------------------------------- sign changes

@dataclass(frozen=True)
class SignChanges:
    """Certified sign changes of a function inside ``(a, b)`` (``sign_changes``).

    ``roots``: points where the function certainly changes sign exactly once nearby (each a monotonic sub-interval
    with strictly opposite end signs), located by bisection to the location tolerance; ``count``: ``(lower, upper)``
    bounds on the number of sign changes (``upper`` ``None``: no finite bound); ``undecided``: the sub-intervals that
    may hold a sign change not in ``roots`` (empty when ``count`` is exactly ``len(roots)``); ``boxes``: the
    sub-intervals evaluated."""

    roots: tuple[float, ...]
    count: tuple[int, int | None]
    undecided: tuple[tuple[float, float], ...]
    boxes: int

    @property
    def exact(self) -> bool:
        return self.count[0] == self.count[1] == len(self.roots)


# sign patterns: the strict-sign sequences (zeros dropped, repeats merged) a sub-interval allows
_POS = ("+",)
_NEG = ("-",)
_NONNEG = ("", "+")
_NONPOS = ("", "-")
_CONVEX = ("", "+", "-", "+-", "-+", "+-+")   # g'' > 0: at most two sign changes, - only between +
_CONCAVE = ("", "-", "+", "-+", "+-", "-+-")


def _sign(g: Callable[[Any], Any], x: float) -> int:
    try:
        value = _as_interval(g(Interval(x)))
    except (ValueError, ZeroDivisionError, OverflowError):
        return 0
    return 1 if value.lo > 0.0 else (-1 if value.hi < 0.0 else 0)


def _monotone_pattern(direction: int, start: int, end: int) -> tuple[str, ...]:
    """The patterns of a strictly monotonic run (``direction`` +1 increasing) with end signs ``start`` / ``end``
    (0: unknown)."""

    low, high = ("-", "+") if direction > 0 else ("+", "-")
    first = 1 if low == "+" else -1  # the sign of a value at the low (first) part
    if start == -first:
        return (high,)
    if end == first:
        return (low,)
    if start == first and end == -first:
        return (low + high,)
    if start == first:
        return (low, low + high)
    if end == -first:
        return (high, low + high)
    return ("", low, high, low + high)


def _count_bounds(patterns: Sequence[tuple[str, ...] | None]) -> tuple[int, int | None]:
    """Bounds on the number of sign changes of a sequence of sub-intervals, each with its allowed patterns
    (``None``: any sequence)."""

    states: dict[str, tuple[int, float]] = {"": (0, 0)}
    for allowed in patterns:
        nxt: dict[str, tuple[int, float]] = {}

        def put(state: str, low: int, high: float) -> None:
            old = nxt.get(state)
            nxt[state] = (low, high) if old is None else (min(old[0], low), max(old[1], high))

        for last, (low, high) in states.items():
            if allowed is None:
                put(last, low, _INF)
                for sign in "+-":
                    put(sign, low + (1 if last and last != sign else 0), _INF)
                continue
            for word in allowed:
                sequence = last + word
                changes = sum(1 for p, q in zip(sequence, sequence[1:]) if p != q)
                put(sequence[-1] if sequence else "", low + changes, high + changes)
        states = nxt
    low = min(v[0] for v in states.values())
    high = max(v[1] for v in states.values())
    return low, None if math.isinf(high) else int(high)


def sign_changes(g: Callable[[Any], Any], a: float, b: float, *, budget: int = BUDGET,
                 min_width: float | None = None, location_rtol: float = 1e-13,
                 second_order: bool = True) -> SignChanges:
    """The certified sign changes of ``g`` inside ``(a, b)`` (see the module docstring). ``g`` is evaluated on
    floats, ``Interval`` and ``Jet`` arguments (nested jets when ``second_order``). ``min_width``: sub-intervals
    narrower than this are not split (default ``MIN_WIDTH_RTOL`` of the domain); ``location_rtol``: a root is
    located to this fraction of the domain."""

    floor = (b - a) * MIN_WIDTH_RTOL if min_width is None else min_width
    segments: list[tuple[float, float, str, int]] = []  # (lo, hi, kind, direction)
    boxes = 0
    stack = [(a, b)]
    while stack:
        lo, hi = stack.pop()
        if boxes >= budget:
            segments.append((lo, hi, "ANY", 0))
            continue
        boxes += 1
        try:
            out = g(variable(lo, hi))
            if isinstance(out, Jet):
                value, slope = _as_interval(out.v), _as_interval(out.d)
            else:  # g does not depend on its argument
                value, slope = _as_interval(out), ZERO
        except (ValueError, ZeroDivisionError, OverflowError):
            value, slope = Interval(-_INF, _INF), Interval(-_INF, _INF)
        if value.lo > 0.0:
            segments.append((lo, hi, "POS", 0))
        elif value.hi < 0.0:
            segments.append((lo, hi, "NEG", 0))
        elif value.lo >= 0.0:
            segments.append((lo, hi, "NONNEG", 0))
        elif value.hi <= 0.0:
            segments.append((lo, hi, "NONPOS", 0))
        elif slope.lo >= 0.0 or slope.hi <= 0.0:  # monotonic (non-strictly): at most one sign change
            segments.append((lo, hi, "MONO", 1 if slope.lo >= 0.0 else -1))
        else:
            cut = lo + SPLIT * (hi - lo)
            if hi - lo > floor and lo < cut < hi:
                stack.append((cut, hi))
                stack.append((lo, cut))
                continue
            kind = "ANY"
            if second_order:
                try:
                    curvature = _as_interval(g(variable(lo, hi, order=2)).d.d)
                    if curvature.lo > 0.0:
                        kind = "CONVEX"
                    elif curvature.hi < 0.0:
                        kind = "CONCAVE"
                except (ValueError, ZeroDivisionError, AttributeError):
                    pass
            segments.append((lo, hi, kind, 0))

    # merge adjacent sub-intervals that are monotonic in one direction, or convex, or concave, into runs: the
    # property holds over the union
    runs: list[tuple[float, float, str, int]] = []
    for segment in segments:
        if (runs and segment[2] in ("MONO", "CONVEX", "CONCAVE") and runs[-1][2] == segment[2]
                and runs[-1][3] == segment[3]):
            runs[-1] = (runs[-1][0], segment[1], segment[2], segment[3])
        else:
            runs.append(segment)

    patterns: list[tuple[str, ...] | None] = []
    roots: list[float] = []
    located: list[bool] = []
    tol = location_rtol * (b - a)
    for lo, hi, kind, direction in runs:
        is_root = False
        if kind == "POS":
            patterns.append(_POS)
        elif kind == "NEG":
            patterns.append(_NEG)
        elif kind in ("NONNEG", "NONPOS"):
            sign = _sign(g, lo + 0.5 * (hi - lo))
            positive = kind == "NONNEG"
            if sign == (1 if positive else -1):
                patterns.append(_POS if positive else _NEG)
            else:
                patterns.append(_NONNEG if positive else _NONPOS)
        elif kind == "MONO":
            start, end = _sign(g, lo), _sign(g, hi)
            pattern = _monotone_pattern(direction, start, end)
            patterns.append(pattern)
            if len(pattern) == 1 and len(pattern[0]) == 2:
                roots.append(_bisect(g, lo, hi, start, tol))
                is_root = True
        elif kind == "CONVEX":
            patterns.append(_CONVEX)
        elif kind == "CONCAVE":
            patterns.append(_CONCAVE)
        else:
            patterns.append(None)
        located.append(is_root)
    count = _count_bounds(patterns)
    if second_order and not count[0] == count[1]:
        count = _tighten(g, runs, patterns, located, count)
    undecided: list[tuple[float, float]] = []
    if not (count[0] == count[1] == len(roots)):
        for (lo, hi, kind, _), allowed, is_root in zip(runs, patterns, located):
            if is_root or allowed in (_POS, _NEG):
                continue
            if kind == "MONO":
                lo, hi = _narrow(g, lo, hi, tol)
            if undecided and undecided[-1][1] == lo:
                undecided[-1] = (undecided[-1][0], hi)
            else:
                undecided.append((lo, hi))
    return SignChanges(tuple(roots), count, tuple(undecided), boxes)


def _narrow(g: Callable[[Any], Any], lo: float, hi: float, tol: float) -> tuple[float, float]:
    """The part of a monotonic run ``[lo, hi]`` where the sign of ``g`` is not decided: from either end with a
    strict sign, bisected inward while the sign holds."""

    start, end = _sign(g, lo), _sign(g, hi)
    if start != 0:
        a, b = lo, hi
        while b - a > tol:
            mid = a + 0.5 * (b - a)
            if _sign(g, mid) == start:
                a = mid
            else:
                b = mid
        lo = a
    if end != 0:
        a, b = lo, hi
        while b - a > tol:
            mid = a + 0.5 * (b - a)
            if _sign(g, mid) == end:
                b = mid
            else:
                a = mid
        hi = b
    return lo, hi


def _tighten(g: Callable[[Any], Any], runs: Sequence[tuple[float, float, str, int]],
             patterns: Sequence[tuple[str, ...] | None], located: Sequence[bool],
             count: tuple[int, int | None]) -> tuple[int, int | None]:
    """``count`` intersected with the count after replacing each group of two or more adjacent undecided runs by
    one convex (or concave) run, where ``g''`` excludes 0 over the group's hull: both describe ``g``."""

    alternative: list[tuple[str, ...] | None] = []
    changed = False
    i = 0
    while i < len(runs):
        j = i
        while (j < len(runs) and not located[j] and patterns[j] not in (_POS, _NEG)):
            j += 1
        if j - i >= 2:
            try:
                curvature = _as_interval(g(variable(runs[i][0], runs[j - 1][1], order=2)).d.d)
            except (ValueError, ZeroDivisionError, AttributeError):
                curvature = Interval(-_INF, _INF)
            if curvature.lo > 0.0 or curvature.hi < 0.0:
                alternative.append(_CONVEX if curvature.lo > 0.0 else _CONCAVE)
                changed = True
                i = j
                continue
        if j == i:
            alternative.append(patterns[i])
            i += 1
        else:
            alternative.extend(patterns[i:j])
            i = j
    if not changed:
        return count
    low, high = _count_bounds(alternative)
    uppers = [u for u in (count[1], high) if u is not None]
    return max(count[0], low), min(uppers) if uppers else None


def _bisect(g: Callable[[Any], Any], lo: float, hi: float, start: int, tol: float) -> float:
    """The sign change of ``g`` in ``[lo, hi]`` (``start`` the strict sign at ``lo``, the other end strictly
    opposite), bisected until the bracket is narrower than ``tol`` or the sign at its midpoint is not decided."""

    while hi - lo > tol:
        mid = lo + 0.5 * (hi - lo)
        if not lo < mid < hi:
            break
        sign = _sign(g, mid)
        if sign == 0:
            return mid
        if sign == start:
            lo = mid
        else:
            hi = mid
    return lo + 0.5 * (hi - lo)
