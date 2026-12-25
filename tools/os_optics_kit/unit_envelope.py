"""Keep a compound unit's derived envelope around its members when an edit moves or reshapes one.

An imported lens and an os-optics-lens record state an envelope that ends exactly at the outer vertices, marked
``DERIVED``: it follows from the members. The Engine refuses a member that reaches outside it
(``MEMBER_OUTSIDE_ENVELOPE``), so without this a wider air gap or a thicker element could never be tried. An envelope
the document states itself (any other status) is a boundary and stays.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
import math
from typing import Any, Iterator

from . import geometry3d as g

QUANTUM = Decimal("0.000001")  # mm, the Engine's own step for a derived envelope
SAG_SAMPLES = 33
TILTED_SAMPLES = 2049  # a tilted profile reaches furthest between its vertex and its rim: found to the quantum


def _sag(surface: dict, r: float) -> float:
    c = 1.0 / float(surface["radius_mm"]) if surface.get("radius_mm") is not None else 0.0
    root = 1.0 - (1.0 + float(surface.get("conic") or 0.0)) * (c * r) ** 2
    base = c * r * r / (1.0 + math.sqrt(root)) if root > 0.0 else 1.0 / c  # past the profile the Engine refuses it
    return base + sum(float(a) * r ** (2 * i + 4) for i, a in enumerate(surface.get("aspheric_coefficients") or []))


def _rings(model: dict, samples: int = SAG_SAMPLES) -> Iterator[tuple[float, float]] | None:
    """``(radius, z)`` of circles that bound the member's body in its own frame, or None for a kind not described."""
    if model.get("model_kind") == "APERTURE_STOP":
        return iter([(float(model["edge_radius_mm"]), float(model.get("plane_z_mm") or 0.0))])
    if model.get("model_kind") != "SURFACE_SEQUENCE" or model.get("edge_radius_mm") is None:
        return None
    edge = float(model["edge_radius_mm"])
    radii = [edge * i / (samples - 1) for i in range(samples)]
    return ((r, float(s["vertex_z_mm"]) + _sag(s, r)) for s in model["surfaces"] for r in radii)


def _extent(unit: dict, models: dict[str, dict]) -> tuple[float, float, float] | None:
    """``(radius, z_min, z_max)`` (mm) of the cylinder about the unit's axis that holds every member, or None when a
    member is an array or of a kind ``_rings`` does not describe."""
    radius, low, high = 0.0, math.inf, -math.inf
    for member in unit["members"]:
        axis = g.rotate(member["pose"]["quaternion_wxyz"], (0.0, 0.0, 1.0))
        tilt = math.hypot(axis[0], axis[1])
        rings = _rings(models.get(member["model_id"]) or {}, TILTED_SAMPLES if tilt else SAG_SAMPLES)
        if rings is None or member.get("array"):
            return None
        x, y, z = (float(v) for v in member["pose"]["position_mm"])
        for r, along in rings:
            centre = z + along * axis[2]
            low, high = min(low, centre - r * tilt), max(high, centre + r * tilt)
            radius = max(radius, math.hypot(x + along * axis[0], y + along * axis[1]) + r)
    return radius, low, high


def _moved(old: Any, before: float, after: float, outward: int) -> str | None:
    """The envelope limit grown to ``after`` (None: it holds): only where the edit itself moved the members outward."""
    if outward * (after - before) <= 1e-9 or outward * (after - float(old)) <= 0.0:
        return None
    limit = Decimal(repr(after)).quantize(QUANTUM, rounding=ROUND_CEILING if outward > 0 else ROUND_FLOOR)
    return format(limit.normalize(), "f")


def follow(before: dict, after: dict, model_id: str) -> list[dict]:
    """The Engine operations that grow the derived envelopes of the units using ``model_id`` (a unit or a member's
    model), given the document before and after its edit."""
    ops = []
    old_models = {m["model_id"]: m.get("model") or {} for m in before.get("optical_models") or []}
    models = {m["model_id"]: m.get("model") or {} for m in after.get("optical_models") or []}
    for unit_id, unit in models.items():
        envelope = unit.get("envelope") or {}
        if (unit.get("model_kind") != "COMPOUND" or envelope.get("status") != "DERIVED"
                or envelope.get("kind") != "CYLINDER" or envelope != old_models.get(unit_id, {}).get("envelope")
                or model_id not in (unit_id, *(m["model_id"] for m in unit["members"]))):
            continue
        old, new = _extent(old_models[unit_id], old_models), _extent(unit, models)
        if old is None or new is None:
            continue
        limits = {"diameter_mm": _moved(envelope["diameter_mm"], 2 * old[0], 2 * new[0], 1),
                  "z_min_mm": _moved(envelope["z_min_mm"], old[1], new[1], -1),
                  "z_max_mm": _moved(envelope["z_max_mm"], old[2], new[2], 1)}
        grown = {key: value for key, value in limits.items() if value is not None}
        if not grown:
            continue
        ports = [{**port, "point_mm": [*port["point_mm"][:2], next(
            (grown[key] for key in ("z_min_mm", "z_max_mm") if key in grown
             and float(port["point_mm"][2]) == float(envelope[key])), port["point_mm"][2])]}
            if port.get("status") == "DERIVED" else port for port in unit.get("ports") or []]
        ops.append({"op": "update_optical_model", "model_id": unit_id, "changes": {"model": {
            **unit, "envelope": {**envelope, **grown}, **({"ports": ports} if ports else {})}}})
    return ops


__all__ = ["follow"]
