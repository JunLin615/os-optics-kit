"""The smallest air gap between neighbouring optics (``dfa``'s ``min_air_gap_mm``).

The optics are the glass bodies (``lens_source.Selection.bodies``: singlets and cemented groups at their places in the
Project) and the mirrors, with the substrate the Project states behind the reflecting surface. Lenses of one sequence, of
one compound unit and of different components are treated alike. Prisms, stops and mounts are not measured here
(``Selection.other_solids``); the Engine's pair check covers their overlaps.

**Neighbours.** On either side of a body: the nearest other body ahead along its axis that its outline faces. Besides, for
each body, the body nearest to it wherever it stands (beside it, in the other arm of a folded path), when that one is
closer than the vertices of the neighbours it faces. The closest two optics of a Project are therefore always among the
pairs: two lenses on one axis whose rims meet around a smaller third are one, too.

**Coaxial faces** (axes parallel and aligned to the Engine's tolerances): the air between them is described as a part of
its own, front face the first body's and back face the second's, and measured along the axis by ``thickness.minimum`` over
the outline both share: the same certified search as the glass, on the exact separation of the vertices. A negative value
means the surfaces cross.

**Other placements** (tilted, decentred, beside each other, cylinders turned against each other, unlike outlines, an array
facing anything but the same array): the shortest distance between the whole bodies in space (``distance``), with the point
on each and its uncertainty; 0 with ``overlap`` when they share volume.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from ..cad.lens_model import (
    BACK, CIRCLE, FRONT, RECTANGLE, BodyFace, GlassBody, LensPart, LensSurface, Material, Outline, PartSource,
    decimal_text,
)
from . import surface_metrics as sm
from . import thickness as th
from .model import to_decimal

if TYPE_CHECKING:
    from .distance import Distance

#: Lateral offset (mm) and sine of the angle up to which two axes are one: the Engine's own tolerances.
COAXIAL_TOLERANCE_MM = 1e-9
PARALLEL_TOLERANCE = 1e-9
#: Bodies whose axes differ by more than 60 degrees do not face each other.
FACING_COSINE = 0.5

Vector = tuple[float, float, float]


@dataclass(frozen=True)
class AirGap:
    """The gap between two optics, each one body or every cell of an array. ``ends``: (element id, surface id) of the
    faces that face each other (no surface: two elements stand near each other without facing). ``space``: the air as a
    part along ``axis``, the first body's, when the faces are coaxial; else ``reason`` says why there is none.
    ``measured``: a distance found already."""

    ends: tuple[tuple[str, str | None], tuple[str, str | None]]
    optics: tuple[tuple[GlassBody, ...], tuple[GlassBody, ...]]
    space: LensPart | None = None
    reason: str | None = None
    axis: Vector = (0.0, 0.0, 1.0)
    vertex_distance_mm: float = math.inf
    measured: Distance | None = None

    @property
    def subjects(self) -> tuple[str, str]:
        """``L1/S2`` for a face, ``L1`` for a body."""

        first, second = (element if surface is None else f"{element}/{surface}" for element, surface in self.ends)
        return first, second

    @property
    def name(self) -> str:
        return " to ".join(self.subjects)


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

def between(bodies: Sequence[GlassBody], mirrors: Sequence[GlassBody] = ()) -> list[AirGap]:
    """Every gap between neighbours, once each: the faces that face each other in the order of ``bodies``, then the
    bodies that stand near each other. An array looks for the neighbours it faces from its first cell and is found by
    others at every cell."""

    bodies = [*bodies, *mirrors]
    optics: dict[tuple[str, str], list[GlassBody]] = {}
    for body in bodies:
        optics.setdefault(_source(body), []).append(body)
    axes = [_axes(b)[1] for b in bodies]
    centres = []
    for body, axis in zip(bodies, axes):
        middle = float(body.front.vertex_z_mm + body.back.vertex_z_mm) / 2
        centres.append(tuple(p + middle * a for p, a in zip(body.position_mm, axis)))
    radii = [max(b.front.outline.radius, b.back.outline.radius) for b in bodies]
    found: dict[frozenset, AirGap] = {}
    for i, body in enumerate(bodies):
        if body is not optics[_source(body)][0]:
            continue  # another cell of an array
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
            gap = replace(_gap(body, bodies[j], side),
                          optics=(tuple(optics[_source(body)]), tuple(optics[_source(bodies[j])])))
            found.setdefault(frozenset(gap.ends), gap)
    return [*found.values(), *_beside([tuple(cells) for cells in optics.values()], list(found.values()))]


def _source(body: GlassBody) -> tuple[str, str]:
    return body.element_id, body.front.surface_id


def _beside(optics: list[tuple[GlassBody, ...]], facing: list[AirGap]) -> list[AirGap]:
    """For each optic, the nearest one it does not face when that is closer than the vertices of those it faces."""

    paired = {frozenset(_source(cells[0]) for cells in gap.optics) for gap in facing}
    reach: dict[tuple[str, str], float] = {}
    for gap in facing:
        for cells in gap.optics:
            source = _source(cells[0])
            reach[source] = min(reach.get(source, math.inf), gap.vertex_distance_mm)
    found: dict[frozenset, AirGap] = {}
    for first in optics:
        limit, nearest = reach.get(_source(first[0]), math.inf), None
        for second in optics:
            pair = frozenset((_source(first[0]), _source(second[0])))
            if first is second or pair in paired or limit <= 0:
                continue
            from . import distance as ds

            if any(ds.undescribed(b) for b in (first[0], second[0])) or ds.apart(first, second) >= limit:
                continue
            ends: Any = (first[0].element_id, None), (second[0].element_id, None)
            if first[0].element_id == second[0].element_id:  # two glasses of one sequence: named by their surfaces
                a, b = first[0], second[0]
                faces = (a.back, b.front) if a.front.vertex_z_mm < b.front.vertex_z_mm else (a.front, b.back)
                ends = tuple((a.element_id, face.surface_id) for face in faces)
            try:
                measured = ds.distance(first, second, limit=limit)
            except sm.Unsupported as exc:  # ``measure`` says so
                found.setdefault(pair, AirGap(ends, (first, second), reason=exc.code))
                continue
            if measured.value < limit:
                limit = measured.value
                nearest = AirGap(ends, (first, second), reason="NOT_FACING", measured=measured)
        if nearest is not None:
            found.setdefault(frozenset(_source(cells[0]) for cells in nearest.optics), nearest)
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
    gap = AirGap(ends, ((first,), (second,)), axis=axis, vertex_distance_mm=math.dist(*vertices))
    if a.problem or b.problem:
        return replace(gap, reason=a.problem or b.problem)
    if _sine(axis, z2) > PARALLEL_TOLERANCE or offset > COAXIAL_TOLERANCE_MM:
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

def measure(gap: AirGap) -> th.Minimum | Distance:
    """The smallest gap: along the axis between coaxial faces, else the shortest distance of the two optics.
    ``surface_metrics.Unsupported`` when a surface has a shape neither search describes, or a profile that is not
    defined where it is needed."""

    if gap.space is not None:
        return th.minimum(gap.space)
    if gap.measured is not None:
        return gap.measured
    from . import distance as ds

    for cells in gap.optics:
        problem = ds.undescribed(cells[0])
        if problem is not None:
            raise sm.Unsupported(problem, f"the distance to {cells[0].element_id} is not measured: a surface of it has a "
                                          "shape this search does not describe")
    return ds.distance(*gap.optics)


def points(gap: AirGap, found: th.Minimum | Distance) -> tuple[Vector, Vector]:
    """Where the smallest gap ends on the first and on the second optic, in the design frame."""

    if not isinstance(found, th.Minimum):
        return found.points
    body = gap.optics[0][0]
    face = next(f for f in (body.front, body.back) if f.surface_id == gap.ends[0][1])
    x_axis, z_axis = _axes(body)
    y_axis = (z_axis[1] * x_axis[2] - z_axis[2] * x_axis[1], z_axis[2] * x_axis[0] - z_axis[0] * x_axis[2],
              z_axis[0] * x_axis[1] - z_axis[1] * x_axis[0])
    assert face.surface is not None
    height = float(face.vertex_z_mm) + (face.surface.sag(found.x_mm, found.y_mm) or 0.0)
    first: Any = tuple(p + found.x_mm * x + found.y_mm * y + height * z
                       for p, x, y, z in zip(body.position_mm, x_axis, y_axis, z_axis))
    second: Any = tuple(p + found.value * a for p, a in zip(first, gap.axis))
    return first, second
