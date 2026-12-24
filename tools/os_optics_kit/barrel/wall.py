"""The barrel's wall: the bore as steps along the lens axis, and the closed facet mesh around it.

The Engine traces a tube as flat facets. Each round wall becomes a regular polygon *around* its stated radius: the middle of
every facet touches the circle and the corners lie outside it, so the faceted wall never stands inside the stated bore, and it
stands outside it by at most ``wall_excess_mm`` = ``R (1 / cos(pi / n) - 1)`` (``n`` facets around) and the rounding of the
written vertices. A ray is therefore stopped at the stated radius or at most that much beyond it, never before it."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from .. import workflow_common as wc
from ..cad import mechanics, meshes
from ..cad.model import Mesh

#: The most facets around the axis (a face's outlines hold at most 1024 corners in the Engine: two outlines of ``n``).
MAX_SEGMENTS = 512
MIN_SEGMENTS = 12
#: Added to every radius before it is faceted: the written vertices are rounded, and rounding may move one inward.
ROUNDING_MM = 2.0 * 10.0 ** -meshes.DECIMALS


@dataclass(frozen=True)
class Step:
    """The bore from ``z0`` to ``z1`` (mm along the lens axis, barrel frame) at ``radius``. ``zone``: its name in reports
    (``bore``, ``bore_L2``, ``front_lip``, ``back_lip``, ``baffle_1``)."""

    zone: str
    z0: float
    z1: float
    radius: float


@dataclass(frozen=True)
class Zone:
    """A part of the barrel's surface: the wall at ``radius_mm`` over ``z_mm``, or a flat ring at one ``z_mm`` between two
    radii."""

    name: str
    z_mm: tuple[float, float]
    radius_mm: tuple[float, float]

    def as_dict(self) -> dict:
        return {"zone": self.name, "z_mm": list(self.z_mm), "radius_mm": list(self.radius_mm)}


def excess(radius: float, segments: int) -> float:
    """The largest distance of a faceted wall outside the round wall it stands for."""

    return (radius + ROUNDING_MM) / math.cos(math.pi / segments) - radius + ROUNDING_MM


def segments_for(radius: float, facet_error_mm: float, steps: int, patch_limit: int) -> int:
    """The fewest facets around that keep every wall up to ``radius`` within ``facet_error_mm``; refused when the Engine
    does not take that many faces in one part (``patch_limit``; ``steps`` bores and the outer wall)."""

    ratio = (radius + ROUNDING_MM) / (radius + facet_error_mm - ROUNDING_MM)
    needed = max(MIN_SEGMENTS, math.ceil(math.pi / math.acos(ratio))) if ratio < 1.0 else MAX_SEGMENTS + 1
    limit = min(MAX_SEGMENTS, (patch_limit - steps - 1) // (steps + 1))
    if needed > limit:
        raise wc.WorkflowError(
            "FACET_LIMIT", f"a wall of radius {radius:g} mm within {facet_error_mm:g} mm of round takes {needed} facets around, "
            f"and the Engine takes at most {limit} here (faces per part). Give a larger --facet-error (at least "
            f"{mechanics.round_up(excess(radius, max(limit, 3))):g} mm)", segments=needed, limit=limit)
    return needed


def merged(steps: Sequence[Step]) -> list[Step]:
    """The steps with neighbours of one radius as one: the Engine traces their facets as one face, so no hit on it could be
    told apart (``bore_L1+L2``)."""

    out: list[Step] = []
    for step in steps:
        if out and out[-1].radius == step.radius:
            before = out.pop()
            zone = before.zone if before.zone == step.zone else f"{before.zone}+{step.zone.removeprefix('bore_')}"
            step = Step(zone, before.z0, step.z1, step.radius)
        out.append(step)
    return out


def with_ring(steps: Sequence[Step], ring: Step) -> list[Step]:
    """The bore with ``ring`` (a lip or a baffle) standing in it: the steps it covers give way to it."""

    out = []
    for step in steps:
        if step.z1 <= ring.z0 or step.z0 >= ring.z1:
            out.append(step)
            continue
        if step.z0 < ring.z0:
            out.append(Step(step.zone, step.z0, ring.z0, step.radius))
        if step.z1 > ring.z1:
            out.append(Step(step.zone, ring.z1, step.z1, step.radius))
    return sorted([*out, ring], key=lambda s: s.z0)


def build(steps: Sequence[Step], outer_radius: float, segments: int) -> tuple[Mesh, list[Zone]]:
    """The barrel's closed mesh around ``merged`` steps (barrel frame, vertices rounded as they are written) and its zones,
    zone ``k`` owning the triangles ``2 segments k .. 2 segments (k + 1) - 1`` (``zone_of``)."""

    front, back = steps[0], steps[-1]
    points = [(outer_radius, front.z0), (outer_radius, back.z1)]
    zones = [Zone("outer_wall", (front.z0, back.z1), (outer_radius, outer_radius)),
             Zone("back_face", (back.z1, back.z1), (back.radius, outer_radius))]
    for step, before in zip(reversed(steps), [*reversed(steps[:-1]), None], strict=True):
        points.append((step.radius, step.z1))
        zones.append(Zone(step.zone, (step.z0, step.z1), (step.radius, step.radius)))
        points.append((step.radius, step.z0))
        if before is None:
            zones.append(Zone("front_face", (step.z0, step.z0), (step.radius, outer_radius)))
        else:
            narrow = step if step.radius < before.radius else before
            zones.append(Zone(f"{narrow.zone}_face", (step.z0, step.z0),
                              (narrow.radius, max(step.radius, before.radius))))
    grow = 1.0 / math.cos(math.pi / segments)
    vertices = []
    for radius, z in points:
        corner = (radius + ROUNDING_MM) * grow
        for k in range(segments):
            angle = 2.0 * math.pi * (k + 0.5) / segments
            vertices.append((round(corner * math.cos(angle), meshes.DECIMALS) + 0.0,
                             round(corner * math.sin(angle), meshes.DECIMALS) + 0.0, round(z, meshes.DECIMALS) + 0.0))
    triangles = []
    for i in range(len(points)):
        j = (i + 1) % len(points)
        for k in range(segments):
            m = (k + 1) % segments
            a, b, c, d = i * segments + k, i * segments + m, j * segments + m, j * segments + k
            triangles += [(a, b, c), (a, c, d)]
    mesh = Mesh(tuple(vertices), tuple(triangles))
    problem = meshes.solid_problem(mesh)
    if problem is not None or meshes.volume(mesh) <= 0.0:
        raise wc.WorkflowError("BARREL_NOT_SOLID", f"the barrel's walls do not bound a solid the Engine takes: "
                               f"{problem or 'the enclosed volume is not positive'}. Check the lips, baffles and extensions")
    return mesh, zones


def zone_of(surface_id: str, segments: int) -> int | None:
    """The index of the zone whose facet the Engine names ``surface_id`` (``BARREL/facets.t<triangle>``)."""

    _, _, triangle = surface_id.rpartition("/facets.t")
    return int(triangle) // (2 * segments) if triangle.isdigit() else None
