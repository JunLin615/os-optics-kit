"""The smallest air gap between neighbouring glass bodies (``dfa``'s ``min_air_gap_mm``), pure Python.

A body's neighbour on either side is the nearest other body ahead along its axis that its outline faces
(``lens_source.Selection.bodies``: singlets and cemented groups at their places in the Project). Lenses of one sequence, of
one compound unit and of different components are treated alike. Mirrors, windows modelled as plates and mounts are not
glass bodies here; the Engine's pair check covers them.

**Coaxial faces** (axes parallel and aligned to the Engine's tolerances): the air between them is described as a part of
its own, front face the first body's and back face the second's, and measured by ``thickness.minimum`` over the outline
both share: the same certified search as the glass, on the exact separation of the vertices. A negative value means the
surfaces cross.

**Other placements** (tilted, decentred, cylinders turned against each other, unlike outlines, an array facing
anything but the same array): the distance between the faces is bounded only. From below by two planes across the first
body's axis, one at each face's certified extreme height, tilted over the second's outline; from above by the distance
between the vertices. A lower bound that is not positive decides nothing (``UNRESOLVED``).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction

from ..cad.lens_model import (
    BACK, CIRCLE, FRONT, RECTANGLE, BodyFace, GlassBody, LensPart, LensSurface, Material, Outline, PartSource,
    decimal_text,
)
from . import thickness as th
from .model import to_decimal

#: Lateral offset (mm) and sine of the angle up to which two axes are one: the Engine's own tolerances.
COAXIAL_TOLERANCE_MM = 1e-9
PARALLEL_TOLERANCE = 1e-9
#: Bodies whose axes differ by more than 60 degrees do not face each other.
FACING_COSINE = 0.5

Vector = tuple[float, float, float]


@dataclass(frozen=True)
class AirGap:
    """The gap between two facing bodies. ``space``: the air as a part along the first body's axis when the faces are
    coaxial; else ``reason`` says why there is none. ``ends``: (element id, surface id) of the first and second face."""

    ends: tuple[tuple[str, str], tuple[str, str]]
    bodies: tuple[GlassBody, GlassBody]
    faces: tuple[BodyFace, BodyFace]
    separation_mm: Fraction
    offset_mm: float
    sine: float
    space: LensPart | None = None
    reason: str | None = None

    @property
    def name(self) -> str:
        return " to ".join(f"{element}/{surface}" for element, surface in self.ends)

    @property
    def vertex_distance_mm(self) -> float:
        return math.hypot(float(self.separation_mm), self.offset_mm)


@dataclass(frozen=True)
class Bounds:
    """An air gap known only to lie in ``[lower, upper]`` (mm)."""

    lower: float
    upper: float


# --------------------------------------------------------------------------------------------- vectors

def _dot(a: Vector, b: Vector) -> float:
    return sum(x * y for x, y in zip(a, b))


def _sine(a: Vector, b: Vector) -> float:
    """Between two unit vectors' lines, without the rounding of ``sqrt(1 - cosine^2)``."""

    cosine = _dot(a, b)
    return math.dist(b, tuple(cosine * c for c in a))


def _axes(body: GlassBody) -> tuple[Vector, Vector]:
    """The body's X and Z axes in the design frame."""

    w, x, y, z = body.quaternion_wxyz
    n = math.sqrt(w * w + x * x + y * y + z * z)
    w, x, y, z = w / n, x / n, y / n, z / n
    return ((1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y)),
            (2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)))


def _along(first: GlassBody, second: GlassBody, axis: Vector) -> Fraction:
    """The second model origin's distance from the first along ``axis``: exact decimals when it is a design axis."""

    for i, component in enumerate(axis):
        if abs(component) >= 1 - 1e-15:
            step = Fraction(to_decimal(second.position_mm[i])) - Fraction(to_decimal(first.position_mm[i]))
            return step if component > 0 else -step
    delta = tuple(b - a for a, b in zip(first.position_mm, second.position_mm))
    return Fraction(to_decimal(_dot(delta, axis)))  # type: ignore[arg-type]


# --------------------------------------------------------------------------------------------- neighbours

def between(bodies: Sequence[GlassBody]) -> list[AirGap]:
    """Every gap between facing neighbours, once each, in the order of ``bodies``. An array looks for its neighbours
    from its first cell and is found by others at every cell."""

    axes = [_axes(b)[1] for b in bodies]
    centres = []
    for body, axis in zip(bodies, axes):
        middle = float(body.front.vertex_z_mm + body.back.vertex_z_mm) / 2
        centres.append(tuple(p + middle * a for p, a in zip(body.position_mm, axis)))
    radii = [max(b.front.outline.radius, b.back.outline.radius) for b in bodies]
    found: dict[frozenset, AirGap] = {}
    seen: set[tuple[str, str]] = set()
    for i, body in enumerate(bodies):
        source = (body.element_id, body.front.surface_id)
        if source in seen:
            continue  # another cell of an array
        seen.add(source)
        nearest: dict[int, tuple[tuple[float, float], int]] = {}
        for j, axis in enumerate(axes):
            if j == i or abs(_dot(axes[i], axis)) < FACING_COSINE:
                continue
            delta = tuple(b - a for a, b in zip(centres[i], centres[j]))
            ahead = _dot(delta, axes[i])  # type: ignore[arg-type]
            aside = math.sqrt(max(0.0, sum(d * d for d in delta) - ahead * ahead))
            if abs(ahead) <= COAXIAL_TOLERANCE_MM or aside >= radii[i] + radii[j] - COAXIAL_TOLERANCE_MM:
                continue
            side, rank = (1 if ahead > 0 else -1), (round(abs(ahead), 9), aside)
            if side not in nearest or rank < nearest[side][0]:
                nearest[side] = (rank, j)
        for side, (_, j) in sorted(nearest.items(), reverse=True):
            gap = _gap(body, bodies[j], side)
            found.setdefault(frozenset(gap.ends), gap)
    return list(found.values())


def _turned(face: BodyFace, role: str, *, flip: bool, vertex: Fraction = Fraction()) -> LensSurface:
    """A face's surface in the frame of a gap, whose axis is opposite to the body's when ``flip``."""

    def negated(text: str | None) -> str | None:
        return None if text is None else decimal_text(-Decimal(text)) if flip else text

    s = face.surface
    assert s is not None
    return replace(s, role=role, vertex_z_mm=float(vertex), radius_text=negated(s.radius_text),
                   coefficients_text=tuple(str(negated(a)) for a in s.coefficients_text),
                   linear_text=negated(s.linear_text))


def _quarter_turn(surface: LensSurface, outline: Outline) -> tuple[LensSurface, Outline]:
    """The same surface and outline with X and Y exchanged."""

    def swap(o: Outline | None) -> Outline | None:
        return None if o is None else Outline(o.shape, (o.half_widths[1], o.half_widths[0]),
                                              (o.half_widths_text[1], o.half_widths_text[0]))

    axis = {"X": "Y", "Y": "X"}.get(surface.cylinder_axis or "")
    turned = swap(outline)
    assert turned is not None
    return replace(surface, cylinder_axis=axis, edge=swap(surface.edge)), turned


def _common(a: Outline, b: Outline) -> Outline | None:
    """The region both outlines hold, when it is one of the shapes a part can have."""

    if a.shape == b.shape:
        sides = [min(p, q, key=lambda side: side[0])
                 for p, q in zip(zip(a.half_widths, a.half_widths_text), zip(b.half_widths, b.half_widths_text))]
        return Outline(a.shape, (sides[0][0], sides[1][0]), (sides[0][1], sides[1][1]))
    circle, rectangle = (a, b) if a.shape == CIRCLE else (b, a)
    if rectangle.radius <= circle.radius:
        return rectangle
    return circle if circle.radius <= min(rectangle.half_widths) else None


def _within(surface: LensSurface, outline: Outline) -> LensSurface:
    """Without an own edge the common outline does not reach."""

    edge = surface.edge
    inside = edge is not None and (edge.half_widths[0] < outline.half_widths[0] or
                                   edge.half_widths[1] < outline.half_widths[1])
    return surface if inside or edge is None else replace(surface, edge=None)


def _gap(first: GlassBody, second: GlassBody, side: int) -> AirGap:
    (x1, z1), (x2, z2) = _axes(first), _axes(second)
    axis: Vector = tuple(side * a for a in z1)  # type: ignore[assignment]
    turn = 1 if _dot(axis, z2) > 0 else -1
    a = first.back if side > 0 else first.front
    b = second.front if turn > 0 else second.back
    separation = _along(first, second, axis) + turn * Fraction(b.vertex_z_mm) - side * Fraction(a.vertex_z_mm)
    vertices = [tuple(p + float(face.vertex_z_mm) * c for p, c in zip(body.position_mm, z))
                for body, face, z in ((first, a, z1), (second, b, z2))]
    delta: Vector = tuple(q - p for p, q in zip(*vertices))  # type: ignore[assignment]
    offset = math.dist(delta, tuple(_dot(delta, axis) * c for c in axis))
    ends = ((first.element_id, a.surface_id), (second.element_id, b.surface_id))
    gap = AirGap(ends, (first, second), (a, b), separation, offset, _sine(axis, z2))
    if a.problem or b.problem:
        return replace(gap, reason=a.problem or b.problem)
    if gap.sine > PARALLEL_TOLERANCE or offset > COAXIAL_TOLERANCE_MM:
        return replace(gap, reason="NOT_COAXIAL")
    if first.array != second.array:
        return replace(gap, reason="ARRAY_CELLS_DIFFER")
    front = _turned(a, FRONT, flip=side < 0)
    back, far = _turned(b, BACK, flip=turn < 0, vertex=separation), b.outline
    if not (back.rotational and front.rotational and RECTANGLE not in (a.outline.shape, far.shape)):
        if abs(_dot(x1, x2)) <= PARALLEL_TOLERANCE and first.array is None:
            back, far = _quarter_turn(back, far)
        elif _sine(x1, x2) > PARALLEL_TOLERANCE:
            return replace(gap, reason="TURNED_ABOUT_THE_AXIS")
    outline = _common(a.outline, far)
    if outline is None:
        return replace(gap, reason="OUTLINES_DIFFER")
    return replace(gap, space=LensPart(
        gap.name, PartSource(first.instance_id, first.cell_id, "DECLARED"), Material("AIR"), outline,
        _within(front, outline), _within(back, outline), decimal_text(to_decimal(separation))))


# --------------------------------------------------------------------------------------------- the minimum

def measure(gap: AirGap) -> th.Minimum | Bounds | None:
    """The smallest gap, or its bounds when the faces are not coaxial (``None``: they decide nothing).
    ``surface_metrics.Unsupported`` when a profile is not defined where the faces meet."""

    if gap.space is not None:
        return th.minimum(gap.space)
    if any(face.problem for face in gap.faces):
        return None
    (first, second), (a, b) = gap.bodies, gap.faces
    rear = -_lowest(_turned(a, BACK, flip=a is first.back), a.outline)
    front = _lowest(_turned(b, BACK, flip=b is second.back), b.outline)
    cosine = math.sqrt(max(0.0, 1 - gap.sine ** 2))
    lower = float(gap.separation_mm) + min(front, front * cosine) - b.outline.radius * gap.sine - rear
    lower -= 1e-12 * (abs(float(gap.separation_mm)) + abs(front) + abs(rear) + b.outline.radius)  # rounding
    return Bounds(lower, gap.vertex_distance_mm) if lower > 0 else None


def _lowest(surface: LensSurface, outline: Outline) -> float:
    """A certified lower bound on the surface's height from its vertex over ``outline``."""

    plane = LensSurface("PLANE", FRONT, 0.0)
    return th.minimum(LensPart(surface.surface_id, PartSource("", None, "DECLARED"), Material("AIR"), outline, plane,
                               _within(surface, outline), "0")).bound
