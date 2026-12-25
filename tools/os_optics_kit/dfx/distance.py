"""The shortest distance between two placed optical bodies, from their analytic surfaces and rims (``air_gaps`` uses it for
neighbours that share no axis). Millimetres, design frame.

A body is one or more solids (``GlassBody.solids``): front face, back face and the wall between them along the outline.
Every face is a patch of two parameters, ``(r, angle)`` over a round outline (the flat annulus beyond an own edge is a
patch of its own), ``(x, y)`` over a rectangular one, ``(height, position along the outline)`` for the wall.

**Search.** Branch and bound over the pairs of patches of the two bodies. Over a parameter box a patch lies inside a
parallelepiped (its tangent plane, plus the product term of a polar patch) widened, to the side it bends to, by what the
surface curves away from it: ``z''`` and ``z'/r`` of a conic and of each power of r are monotonic, so their values at the
ends of the box bound them. For any direction n the two enclosures are apart by at least their distance along n less what
they reach towards each other; the best of four directions is the lower bound of a pair. The nearest points of the two parallelograms, put back on the
exact surfaces, give attained distances. A pair whose lower bound is within the resolution of the smallest attained
distance is settled; the others are halved.

**Result.** ``value`` is the distance of two points, one on each body; no two points of the bodies are closer than
``bound`` (binary floating point, less an allowance for its rounding). The difference is at most ``RESOLUTION_MM`` or
``RELATIVE`` of the value, whichever is larger, unless the search ran out of budget (``tight`` false). Bodies that share
volume are recognised by a point of one inside the other (``overlap``, distance 0).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..cad.lens_model import CIRCLE, DOMAIN_MARGIN, BodyFace, GlassBody, LensSurface, Outline
from .surface_metrics import Unsupported

RESOLUTION_MM = 1e-6
RELATIVE = 1e-7
#: A point this deep inside the other body proves an overlap; two points this close are in contact (mm).
CONTACT_MM = 1e-9
#: Pairs of patches held at once, and examined in all.
HELD = 200_000
BUDGET = 1_000_000
#: ``Distance.on`` for a point on the wall between the two faces.
EDGE = "EDGE"

Vector = tuple[float, float, float]
Array = Any
Range = tuple[Any, Any]


@dataclass(frozen=True)
class Distance:
    """The shortest distance of two bodies (module docstring). ``points``: where ``value`` is attained, on the first
    and on the second body; ``on``: the surface id there, or ``EDGE``."""

    value: float
    bound: float
    tight: bool
    points: tuple[Vector, Vector]
    on: tuple[str, str]
    overlap: bool = False


# --------------------------------------------------------------------------------------------- heights

class _Height:
    """The height ``z(x, y)`` of one face, and how far it departs from its tangent plane over a parameter box."""

    def __init__(self, face: BodyFace) -> None:
        s = face.surface
        assert s is not None
        self.vertex, self.axis = float(face.vertex_z_mm), s.cylinder_axis
        self.c, self.q = s.curvature, (1.0 + s.conic) * s.curvature ** 2
        self.powers = [(a, 2 * i + 4) for i, a in enumerate(s.coefficients)]
        self.kink = s.linear != 0.0
        if self.kink:
            self.powers.append((s.linear, 1))
        self.hold = s.edge.half_widths[0] if s.edge is not None else math.inf

    def _root(self, r: Array) -> Array:
        argument = 1.0 - self.q * r * r
        return np.sqrt(np.where(np.abs(argument) <= DOMAIN_MARGIN, 0.0, argument))

    def _terms(self, r: Array, order: int) -> list[Array]:
        """The terms of ``z`` (order 0), ``z'/r`` (1) or ``z''`` (2) at r, each monotonic in r."""

        root = self._root(r)
        base = (self.c * r * r / (1.0 + root), self.c / root, self.c / root ** 3)[order]
        factor = (lambda n: 1, lambda n: n, lambda n: n * (n - 1))[order]
        lowered = 0 if order == 0 else 2
        return [base, *(a * factor(n) * r ** float(n - lowered) for a, n in self.powers if factor(n))]

    def _range(self, lo: Array, hi: Array, order: int) -> Range:
        ends = [(np.minimum(a, b), np.maximum(a, b)) for a, b in zip(self._terms(lo, order), self._terms(hi, order))]
        return sum(e[0] for e in ends), sum(e[1] for e in ends)

    def profile(self, r: Array) -> tuple[Array, Array]:
        """``z`` and ``z'`` at r (the slope at a vertical tangent: a large number)."""

        slope = self.c * r / np.maximum(self._root(r), 1e-9)
        for a, n in self.powers:
            slope = slope + a * n * r ** float(n - 1)
        return self.vertex + sum(self._terms(r, 0)), slope

    def _bend(self, lo: Array, hi: Array, step: Array, z: Array, slope: Array, second: Range) -> Range:
        """Bounds on ``z - tangent`` within ``step`` of the centre, r from lo to hi; ``second``: the least and the
        largest second derivative there."""

        half = 0.5 * step * step
        low, high = self._range(lo, hi, 0)
        rise, middle = np.abs(slope) * step, z - self.vertex
        return (np.fmax(half * np.minimum(second[0], 0.0), low - middle - rise),
                np.fmin(half * np.maximum(second[1], 0.0), high - middle + rise))

    def _across(self, r: Array, step: Array, far: Any, z: Array, slope: Array) -> Range:
        """``_bend`` of a cylinder over ``+- step`` of the coordinate of size r (no further out than ``far``)."""

        lo, hi = np.maximum(r - step, 0.0), np.minimum(r + step, far)
        low, high = self._range(lo, hi, 2)
        if self.kink:
            low, high = np.where(lo <= 0.0, -np.inf, low), np.where(lo <= 0.0, np.inf, high)
        return self._bend(lo, hi, step, z, slope, (low, high))

    def at(self, x: Array, y: Array) -> Array:
        rho = np.hypot(x, y)
        if self.axis is None:
            return self.profile(np.minimum(rho, self.hold))[0]
        shrink = np.minimum(1.0, self.hold / np.maximum(rho, 1e-300)) if math.isfinite(self.hold) else 1.0
        return self.profile(np.abs((y if self.axis == "X" else x) * shrink))[0]

    def polar(self, r: Array, t: Array, hr: Array, ht: Array, held: bool) -> tuple[Array, Array, Array, Array, Range]:
        """``(z, change along r, along the angle, their product term, bend)`` over ``r +- hr``, ``t +- ht``.
        ``held``: beyond the own edge, whose height it keeps."""

        if held:
            r, hr = np.full_like(r, self.hold), np.zeros_like(r)
        none = np.zeros_like(r)
        if self.axis is None:
            z, slope = self.profile(r)
            if held:
                return z, none, none, none, (none, none)
            lo, hi = np.maximum(r - hr, 0.0), r + hr
            return z, slope * hr, none, none, self._bend(lo, hi, hr, z, slope, self._range(lo, hi, 2))
        turn, rate = (np.sin(t), np.cos(t)) if self.axis == "X" else (np.cos(t), -np.sin(t))
        w, far = r * turn, r + hr
        z, slope = self.profile(np.abs(w))
        slope = np.copysign(slope, slope * w)
        low, high = self._across(np.abs(w), hr + far * ht, far, z, slope)
        arc = np.abs(slope) * far * ht * ht / 2
        return z, slope * hr * turn, slope * r * ht * rate, slope * hr * ht * rate, (low - arc, high + arc)

    def plane(self, x: Array, y: Array, hx: Array, hy: Array, reach: float) -> tuple[Array, Array, Array, Range]:
        """``(z, change along x, along y, bend)`` over ``x +- hx``, ``y +- hy``."""

        if self.axis is None:
            r, step = np.hypot(x, y), np.hypot(hx, hy)
            z, slope = self.profile(r)
            lo, hi = np.maximum(r - step, 0.0), np.minimum(r + step, reach)
            (low1, high1), (low2, high2) = self._range(lo, hi, 1), self._range(lo, hi, 2)
            bend = self._bend(lo, hi, step, z, slope, (np.minimum(low1, low2), np.maximum(high1, high2)))
            along = slope / np.where(r > 0.0, r, 1.0)
            return z, along * x * hx, along * y * hy, bend
        w, step = (y, hy) if self.axis == "X" else (x, hx)
        r = np.abs(w)
        z, slope = self.profile(r)
        bend = self._across(r, step, reach, z, slope)
        change, none = np.sign(w) * slope * step, np.zeros_like(r)
        return (z, none, change, bend) if self.axis == "X" else (z, change, none, bend)


# --------------------------------------------------------------------------------------------- patches

def _vector(x: Array, y: Array, z: Array) -> Array:
    return np.stack(np.broadcast_arrays(x, y, z), axis=-1).astype(float)


@dataclass
class _Boxes:
    """Enclosures of boxes of parameters, one per row: ``centre`` + a share within +-1 of each of the ``edges`` + a share
    within 0..1 of ``inward`` (the sagitta of an arc) + a step along ``axis`` between the two of ``bend``."""

    centre: Array
    edges: Array
    inward: Array
    bend: Array
    axis: Array

    def reach(self, n: Array) -> Array:
        """How far the box reaches along ``n`` from its centre."""

        along = np.einsum("ni,ni->n", self.axis, n)
        return (np.abs(np.einsum("nki,ni->nk", self.edges, n)).sum(axis=1)
                + np.maximum(np.einsum("ni,ni->n", self.inward, n), 0.0)
                + np.maximum(along * self.bend[:, 0], along * self.bend[:, 1]))


def _arc(cos: Array, sin: Array, r: Array, ht: Array) -> tuple[Array, Array]:
    """What an arc of ``+- ht`` at up to r leaves of its tangent: along the tangent (either way) and inward."""

    none, sagitta, creep = np.zeros_like(cos), r * ht * ht / 2, r * ht ** 3 / 6
    return _vector(-sin * creep, cos * creep, none), _vector(-cos * sagitta, -sin * sagitta, none)


class _Disc:
    """A face over a round outline, from ``inner`` to ``outer``; parameters r and the angle."""

    def __init__(self, label: str, height: _Height, inner: float, outer: float, held: bool = False) -> None:
        self.label, self.height, self.held = label, height, held
        self.domain = ((inner, outer), (-math.pi, math.pi))

    def point(self, r: Array, t: Array) -> Array:
        x, y = r * np.cos(t), r * np.sin(t)
        return _vector(x, y, self.height.at(x, y))

    def enclose(self, r: Array, t: Array, hr: Array, ht: Array) -> tuple[Array, Array, Array, Range]:
        cos, sin = np.cos(t), np.sin(t)
        z, along, around, both, bend = self.height.polar(r, t, hr, ht, self.held)
        creep, inward = _arc(cos, sin, r + hr, ht)
        edges = np.stack([_vector(hr * cos, hr * sin, along), _vector(-r * ht * sin, r * ht * cos, around),
                          _vector(-hr * ht * sin, hr * ht * cos, both), creep], axis=1)
        return _vector(r * cos, r * sin, z), edges, inward, bend


class _Rectangle:
    """A face over a rectangular outline; parameters x and y."""

    def __init__(self, label: str, height: _Height, outline: Outline) -> None:
        self.label, self.height, self.reach = label, height, outline.radius
        hx, hy = outline.half_widths
        self.domain = ((-hx, hx), (-hy, hy))

    def point(self, x: Array, y: Array) -> Array:
        return _vector(x, y, self.height.at(x, y))

    def enclose(self, x: Array, y: Array, hx: Array, hy: Array) -> tuple[Array, Array, Array, Range]:
        z, zx, zy, bend = self.height.plane(x, y, hx, hy, self.reach)
        none = np.zeros_like(z)
        nothing = _vector(none, none, none)
        edges = np.stack([_vector(hx, none, zx), _vector(none, hy, zy), nothing, nothing], axis=1)
        return _vector(x, y, z), edges, nothing, bend


class _Wall:
    """The wall between two faces; parameters: the share of the way from front to back, and the place along the outline
    (the angle, or the coordinate along one ``side`` of a rectangle)."""

    label = EDGE

    def __init__(self, front: _Height, back: _Height, outline: Outline, side: tuple[int, int] | None = None) -> None:
        self.front, self.back, self.outline, self.side = front, back, outline, side
        reach = math.pi if side is None else outline.half_widths[1 - side[0]]
        self.domain = ((0.0, 1.0), (-reach, reach))

    def _place(self, s: Array) -> tuple[Array, Array]:
        if self.side is None:
            return self.outline.radius * np.cos(s), self.outline.radius * np.sin(s)
        axis, sign = self.side
        fixed = np.full_like(s, sign * self.outline.half_widths[axis])
        return (fixed, s) if axis == 0 else (s, fixed)

    def point(self, share: Array, s: Array) -> Array:
        x, y = self._place(s)
        front, back = self.front.at(x, y), self.back.at(x, y)
        return _vector(x, y, front + share * (back - front))

    def _rim(self, height: _Height, x: Array, y: Array, s: Array, hs: Array) -> tuple[Array, Array, Range]:
        none = np.zeros_like(s)
        if self.side is None:
            radius = self.outline.radius
            z, _, change, _, bend = height.polar(np.full_like(s, radius), s, none, hs, height.hold < radius)
            return z, change, bend
        across = (none, hs) if self.side[0] == 0 else (hs, none)
        z, zx, zy, bend = height.plane(x, y, *across, self.outline.radius)
        return z, zx + zy, bend

    def enclose(self, share: Array, s: Array, hw: Array, hs: Array) -> tuple[Array, Array, Array, Range]:
        x, y = self._place(s)
        none = np.zeros_like(x)
        zf, sf, bf = self._rim(self.front, x, y, s, hs)
        zb, sb, bb = self._rim(self.back, x, y, s, hs)
        if self.side is None:
            along = -y * hs, x * hs
            creep, inward = _arc(np.cos(s), np.sin(s), np.full_like(s, self.outline.radius), hs)
        else:
            along = (none, hs) if self.side[0] == 0 else (hs, none)
            creep = inward = _vector(none, none, none)
        edges = np.stack([_vector(none, none, hw * (zb - zf)), _vector(*along, (1.0 - share) * sf + share * sb),
                          _vector(none, none, hw * (sb - sf)), creep], axis=1)
        return (_vector(x, y, zf + share * (zb - zf)), edges, inward,
                (np.minimum(bf[0], bb[0]), np.maximum(bf[1], bb[1])))


class _Solid:
    """One solid of a body: its patches, and how deep a point lies in it."""

    def __init__(self, front: BodyFace, back: BodyFace) -> None:
        self.outline = outline = front.outline
        self.front, self.back = _Height(front), _Height(back)
        self.sheet = front == back
        self.patches: list[Any] = []
        for face, height in ((front, self.front), (back, self.back))[:1 if self.sheet else 2]:
            if outline.shape != CIRCLE:
                self.patches.append(_Rectangle(face.surface_id, height, outline))
                continue
            radius = outline.radius
            self.patches.append(_Disc(face.surface_id, height, 0.0, min(radius, height.hold)))
            if height.hold < radius:
                self.patches.append(_Disc(face.surface_id, height, height.hold, radius, held=True))
        if not self.sheet:
            sides = [None] if outline.shape == CIRCLE else [(0, 1), (0, -1), (1, 1), (1, -1)]
            self.patches += [_Wall(self.front, self.back, outline, side) for side in sides]

    def depth(self, p: Array) -> Array:
        """No more than the distance to the outline and, along the axis, to either face (negative outside)."""

        x, y, z = p[:, 0], p[:, 1], p[:, 2]
        if self.sheet:
            return np.full(len(p), -np.inf)
        hx, hy = self.outline.half_widths
        inside = hx - np.hypot(x, y) if self.outline.shape == CIRCLE else np.minimum(hx - np.abs(x), hy - np.abs(y))
        found = np.minimum(inside, np.minimum(z - self.front.at(x, y), self.back.at(x, y) - z))
        return np.where((inside < 0.0) | np.isnan(found), -np.inf, found)


# --------------------------------------------------------------------------------------------- placed bodies

def _rotation(q: Sequence[float]) -> Array:
    w, x, y, z = np.asarray(q, float) / math.sqrt(sum(c * c for c in q))
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                     [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                     [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


@dataclass
class _Rows:
    """Boxes of patches, one per row: the placed body, the patch, the centre and the half sizes of its parameters."""

    body: Array
    patch: Array
    centre: Array
    half: Array

    def take(self, index: Array) -> _Rows:
        return _Rows(self.body[index], self.patch[index], self.centre[index], self.half[index])


class _Placed:
    """One optic: one body, or every cell of an array."""

    def __init__(self, bodies: Sequence[GlassBody]) -> None:
        self.rotation = np.array([_rotation(b.quaternion_wxyz) for b in bodies])
        self.position = np.array([b.position_mm for b in bodies], float)
        kinds: dict[Any, int] = {}
        self.kind = np.array([kinds.setdefault(b.solids, len(kinds)) for b in bodies])
        self.solids = [[_Solid(*faces) for faces in solids] for solids in kinds]
        self.patches: list[Any] = []
        first, count = [], []  # the patches of each kind of body
        for solids in self.solids:
            own = [p for solid in solids for p in solid.patches]
            first.append(len(self.patches))
            count.append(len(own))
            self.patches += own
        self.first, self.count = np.array(first)[self.kind], np.array(count)[self.kind]
        around = [_cylinder(b) for b in bodies]
        self.middle = np.array([middle for middle, *_ in around])
        self.radius = np.array([math.hypot(half, radius) for *_, half, radius in around])

    def rows(self, body: Array, number: Array) -> _Rows:
        """Whole patches, by the ``number`` of each among those of its ``body``."""

        patch = self.first[body] + number
        domain = np.array([p.domain for p in self.patches], float)[patch]
        return _Rows(body, patch, domain.mean(axis=2), (domain[:, :, 1] - domain[:, :, 0]) / 2)

    def _world(self, body: Array, local: Array) -> Array:
        return self.position[body] + np.einsum("nij,nj->ni", self.rotation[body], local)

    def points(self, rows: _Rows, at: Array) -> Array:
        local = np.empty((len(at), 3))
        for i in np.unique(rows.patch):
            m = rows.patch == i
            local[m] = self.patches[i].point(at[m, 0], at[m, 1])
        return self._world(rows.body, local)

    def enclose(self, rows: _Rows) -> _Boxes:
        n = len(rows.patch)
        centre, edges, inward, bend = np.empty((n, 3)), np.empty((n, 4, 3)), np.empty((n, 3)), np.empty((n, 2))
        for i in np.unique(rows.patch):
            m = rows.patch == i
            centre[m], edges[m], inward[m], (bend[m, 0], bend[m, 1]) = \
                self.patches[i].enclose(*rows.centre[m].T, *rows.half[m].T)
        turn = self.rotation[rows.body]
        return _Boxes(self._world(rows.body, centre), np.einsum("nij,nkj->nki", turn, edges),
                      np.einsum("nij,nj->ni", turn, inward), bend, turn[:, :, 2])

    def depth(self, body: Array, points: Array) -> Array:
        local = np.einsum("nji,nj->ni", self.rotation[body], points - self.position[body])
        out = np.full(len(points), -np.inf)
        for kind, solids in enumerate(self.solids):
            m = self.kind[body] == kind
            if m.any():
                out[m] = np.max([solid.depth(local[m]) for solid in solids], axis=0)
        return out


def _cylinder(body: GlassBody) -> tuple[Vector, Vector, float, float]:
    """The middle of the body's axis (a point of the body), the axis, and the half length and radius of a cylinder
    around them that holds the body."""

    ends = [float(face.vertex_z_mm) for face in (body.front, body.back)]
    middle, reach, radius = sum(ends) / 2, 0.0, 0.0
    for face in (face for faces in body.solids for face in faces):
        surface, outline = face.surface, face.outline
        assert surface is not None
        rho = min(outline.radius, surface.edge.half_widths[0] if surface.edge is not None else math.inf)
        with np.errstate(all="ignore"):
            low, high = _Height(face)._range(np.zeros(1), np.full(1, rho), 0)
        radius = max(radius, outline.radius)
        reach = max(reach, *(abs(float(face.vertex_z_mm) + float(z[0]) - middle) for z in (low, high)))
    u, v, w = (float(c) for c in _rotation(body.quaternion_wxyz)[:, 2])
    x, y, z = body.position_mm
    return (x + middle * u, y + middle * v, z + middle * w), (u, v, w), reach, radius


def apart(first: Sequence[GlassBody], second: Sequence[GlassBody]) -> float:
    """A quick lower bound on the distance of two optics, from the cylinders that hold two bodies or the balls that hold
    the cells of arrays."""

    if len(first) > 1 or len(second) > 1:
        return float(_middles(_Placed(first), _Placed(second))[1].min()) - 1e-9
    (p, a, *_), (q, b, *_) = cylinders = _cylinder(first[0]), _cylinder(second[0])
    delta = [t - s for s, t in zip(p, q)]
    size, best = math.hypot(*delta), -math.inf
    for n in (a, b, [d / size for d in delta] if size else a):
        gap = abs(sum(d * c for d, c in zip(delta, n)))
        for _, axis, half, radius in cylinders:
            along = min(1.0, abs(sum(c * d for c, d in zip(axis, n))))
            gap -= half * along + radius * math.sqrt(1.0 - along * along)
        best = max(best, gap)
    return best - 1e-9


def _middles(a: _Placed, b: _Placed) -> tuple[Array, Array]:
    """For every body of one with every body of the other: the distance of their middles, and a lower bound on that of the
    bodies, from the balls that hold them."""

    apart = np.sqrt(((a.middle[:, None] - b.middle[None]) ** 2).sum(axis=2))
    return apart, apart - a.radius[:, None] - b.radius[None]


# --------------------------------------------------------------------------------------------- the search

def _dot(a: Array, b: Array) -> Array:
    return np.einsum("...i,...i->...", a, b)


def _unit(v: Array) -> Array:
    return v / np.sqrt(_dot(v, v))[..., None]


def _nearest(a: _Boxes, b: _Boxes, low: Array, high: Array, sweeps: int = 8) -> tuple[Array, Array]:
    """The steps (n, 4), each from ``low`` to ``high``, to about the nearest points of two parallelograms, and the
    vector between those points: one step at a time, so it approaches them; any answer is a valid pair of points."""

    edges = np.concatenate([-a.edges[:, :2], b.edges[:, :2]], axis=1)
    size = _dot(edges, edges)
    size = np.where(size > 0.0, size, np.inf)
    steps, apart = np.zeros(size.shape), b.centre - a.centre
    for _ in range(sweeps):
        for j in range(4):
            new = np.clip(steps[:, j] - _dot(apart, edges[:, j]) / size[:, j], low[:, j], high[:, j])
            apart = apart + (new - steps[:, j])[:, None] * edges[:, j]
            steps[:, j] = new
    return steps, apart


def _separation(a: _Boxes, b: _Boxes, directions: Sequence[Array]) -> Array:
    """The best lower bound the ``directions`` give for the distance of each two enclosures."""

    delta = b.centre - a.centre
    best = np.full(len(delta), -np.inf)
    for n in directions:
        apart = _dot(delta, n)
        n = np.where(apart[:, None] < 0.0, -n, n)
        best = np.fmax(best, np.abs(apart) - a.reach(n) - b.reach(-n))
    scale = sum(np.abs(e.centre).sum(axis=1) + np.abs(e.edges).sum(axis=(1, 2)) for e in (a, b))
    return best - 64 * math.ulp(1.0) * scale


class _Search:
    def __init__(self, first: Sequence[GlassBody], second: Sequence[GlassBody], limit: float) -> None:
        self.sides = _Placed(first), _Placed(second)
        self.limit = limit
        self.best = math.inf
        self.overlap = False
        self.at: tuple[_Rows, _Rows] | None = None  # the closest pair: one row a side, centred on the attained points
        self.points: tuple[Array, Array] | None = None

    def _start(self) -> tuple[_Rows, _Rows]:
        """Every patch of one with every patch of the other, for the bodies near enough to matter."""

        a, b = self.sides
        apart, least = _middles(a, b)
        i, j = np.nonzero(least <= min(float(apart.min()), max(self.limit, float(least.min()))))
        pairs = a.count[i] * b.count[j]
        if pairs.sum() > HELD:
            raise Unsupported("TOO_MANY_CELLS", f"{len(i)} pairs of array cells are near each other")
        k = np.repeat(np.arange(len(i)), pairs)
        number = np.arange(len(k)) - np.repeat(np.cumsum(pairs) - pairs, pairs)
        return a.rows(i[k], number // b.count[j[k]]), b.rows(j[k], number % b.count[j[k]])

    def _offer(self, rows: tuple[_Rows, _Rows], at: tuple[Array, Array]) -> None:
        """Take the closest of the point pairs, and note a point of one body inside the other."""

        points = [side.points(r, p) for side, r, p in zip(self.sides, rows, at)]
        apart = np.sqrt(_dot(points[1] - points[0], points[1] - points[0]))
        apart = np.where(np.isfinite(apart), apart, np.inf)
        k = int(np.argmin(apart))
        if apart[k] < self.best and not self.overlap:
            self.best = float(apart[k])
            self._keep(rows, at, points, k)
        for i in (0, 1):
            depth = self.sides[1 - i].depth(rows[1 - i].body, points[i])
            k = int(np.argmax(depth))
            if depth[k] > CONTACT_MM and not self.overlap:
                self.overlap, self.best = True, 0.0
                self._keep(rows, at, [points[i], points[i]], k)

    def _keep(self, rows: tuple[_Rows, _Rows], at: tuple[Array, Array], points: list[Array], k: int) -> None:
        one = np.array([k])
        self.at = tuple(_Rows(r.body[one], r.patch[one], p[one], r.half[one]) for r, p in zip(rows, at))  # type: ignore[assignment]
        self.points = points[0][k], points[1][k]

    def run(self) -> Distance:
        rows, bound, seen, tight = self._start(), self.limit, 0, True
        while len(rows[0].patch) and not self.overlap:
            seen += len(rows[0].patch)
            a, b = (side.enclose(r) for side, r in zip(self.sides, rows))
            unit = np.ones((len(rows[0].patch), 4))
            steps, apart = _nearest(a, b, -unit, unit)
            at = rows[0].centre + steps[:, :2] * rows[0].half, rows[1].centre + steps[:, 2:] * rows[1].half
            self._offer(rows, at)
            self._offer(rows, (rows[0].centre, rows[1].centre))
            if self.overlap:
                break
            directions = [_unit(apart), *(_unit(np.cross(e.edges[:, 0], e.edges[:, 1])) for e in (a, b))]
            if self.points is not None and self.best > 0.0:
                directions.append((self.points[1] - self.points[0]) / self.best)
            least = _separation(a, b, directions)
            goal = min(self.best - max(RESOLUTION_MM, RELATIVE * self.best), self.limit)
            open_ = least < goal
            bound = min(bound, float(least[~open_].min(initial=math.inf)))
            if 2 * open_.sum() > HELD or seen > BUDGET:
                bound, tight = min(bound, float(least[open_].min())), False
                break
            rows = self._halve(rows, (a, b), open_)
        if not self.overlap and self.best < self.limit:
            self._refine()
        if self.overlap:
            bound, tight = 0.0, True
        assert self.at is not None and self.points is not None
        on = tuple(side.patches[int(r.patch[0])].label for side, r in zip(self.sides, self.at))
        points = tuple((float(p[0]), float(p[1]), float(p[2])) for p in self.points)
        return Distance(self.best, min(bound, self.best), tight, points, on, self.overlap)  # type: ignore[arg-type]

    @staticmethod
    def _halve(rows: tuple[_Rows, _Rows], boxes: tuple[_Boxes, _Boxes], open_: Array) -> tuple[_Rows, _Rows]:
        """The two halves of every open pair, cut across the longest of its four edges."""

        rows = rows[0].take(open_), rows[1].take(open_)
        lengths = np.concatenate([_dot(e.edges[open_][:, :2], e.edges[open_][:, :2]) for e in boxes], axis=1)
        longest = np.argmax(np.nan_to_num(lengths, nan=np.inf), axis=1)
        halves = []
        for side, r in enumerate(rows):
            n = np.nonzero(longest // 2 == side)[0]
            k = longest[n] % 2
            half = r.half.copy()
            half[n, k] /= 2
            shift = np.zeros_like(half)
            shift[n, k] = half[n, k]
            halves.append(_Rows(np.concatenate([r.body, r.body]), np.concatenate([r.patch, r.patch]),
                                np.concatenate([r.centre - shift, r.centre + shift]), np.concatenate([half, half])))
        return halves[0], halves[1]

    def _refine(self) -> None:
        """Move the attained points on to where the distance is least; near a contact, further along the valley between
        faces of nearly equal radii, and then around it in search of an overlap."""

        assert self.at is not None
        domains = [np.array(side.patches[int(r.patch[0])].domain) for side, r in zip(self.sides, self.at)]
        size = 1.0
        for _ in range(24):
            before, found = self.best, self.at
            rows = _Rows(found[0].body, found[0].patch, found[0].centre, np.maximum(found[0].half * size, 1e-15)), \
                _Rows(found[1].body, found[1].patch, found[1].centre, np.maximum(found[1].half * size, 1e-15))
            self._offer(rows, self._step(rows, domains, (1.0, 1.0)))
            for new, old in zip(self.at, found):
                new.half = old.half
            if self.best >= before:
                size /= 4
        for _ in range(16):
            if self.overlap or not CONTACT_MM < self.best <= RESOLUTION_MM:
                break
            self._descend(domains)
        if self.overlap or self.best > RESOLUTION_MM:
            return
        angle = np.arange(16) * math.pi / 8
        ring = np.stack([np.cos(angle), np.sin(angle)], axis=1)
        around = np.concatenate([ring * 2.0 ** -k for k in range(30)])
        many = np.zeros(len(around), int)
        rows = self.at[0].take(many), self.at[1].take(many)
        at = [np.clip(r.centre + around * (d[:, 1] - d[:, 0]) / 2, d[:, 0], d[:, 1]) for r, d in zip(rows, domains)]
        self._offer(rows, (at[0], at[1]))

    def _step(self, rows: tuple[_Rows, _Rows], domains: list[Array], reach: tuple[float, float]) -> tuple[Array, Array]:
        """The parameters of about the nearest points of the two tangent planes, within ``reach`` half sizes of the
        centre on either body and inside the patch."""

        a, b = (side.enclose(r) for side, r in zip(self.sides, rows))
        low, high = (np.concatenate([np.clip((d[:, i] - r.centre) / r.half, -far, far)
                                     for d, r, far in zip(domains, rows, reach)], axis=1) for i in (0, 1))
        steps, _ = _nearest(a, b, low, high, 32)
        return rows[0].centre + steps[:, :2] * rows[0].half, rows[1].centre + steps[:, 2:] * rows[1].half

    def _descend(self, domains: list[Array]) -> None:
        """Two faces that almost fit slope towards their closest points so little that a step covers next to nothing of
        the way: take it at all lengths, each time with the nearest point of the other body."""

        assert self.at is not None
        found = self.at
        on, _ = self._step(found, domains, (1.0, 0.0))
        many = np.zeros(48, int)
        first, second = found[0].take(many), found[1].take(many)
        first.centre = np.clip(found[0].centre + 2.0 ** np.arange(48)[:, None] * (on - found[0].centre),
                               domains[0][:, 0], domains[0][:, 1])
        for _ in range(4):
            _, second.centre = self._step((first, second), domains, (0.0, math.inf))
        self._offer((first, second), (first.centre, second.centre))


def undescribed(body: GlassBody) -> str | None:
    """Why the body's boundary is not known here (a code), ``None`` when it is."""

    for face in (face for faces in body.solids for face in faces):
        s, outline = face.surface, face.outline
        if s is None:
            return face.problem or "SURFACE_SHAPE_UNSUPPORTED"
        if s.edge is not None and (s.edge.shape != CIRCLE or outline.shape != CIRCLE):
            return "OWN_EDGE_UNSUPPORTED"
        if s.profile_sag(_reach(s, outline)) is None:
            return "PROFILE_UNDEFINED_IN_DOMAIN"
    return None


def _reach(surface: LensSurface, outline: Outline) -> float:
    """The largest radius the profile is evaluated at over the outline."""

    hx, hy = outline.half_widths
    whole = outline.radius if surface.rotational or outline.shape == CIRCLE else hy if surface.cylinder_axis == "X" else hx
    return whole if surface.edge is None else min(whole, surface.edge.half_widths[0])


def distance(first: Sequence[GlassBody], second: Sequence[GlassBody], *, limit: float = math.inf) -> Distance:
    """The shortest distance between two optics, each one body or every cell of an array (``undescribed`` is ``None``
    for all of them). With a ``limit`` the search ends when nothing is closer: ``bound`` then reaches the limit and
    ``value`` is only some distance beyond it."""

    if len(first) * len(second) > 10 * HELD:
        raise Unsupported("TOO_MANY_CELLS", f"arrays of {len(first)} and {len(second)} cells")
    with np.errstate(all="ignore"):
        return _Search(first, second, limit).run()
