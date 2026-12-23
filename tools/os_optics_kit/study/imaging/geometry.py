"""Mechanical gates from Engine optical solids and Kit continuous radial bounds."""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from typing import Any

from ... import workflow_common as wc
from ...design_scope import guard_delivery
from ...cad import lens_model, lens_source
from .prescription import dimensions, layout
from .profile import POSITION_LIMITS, UNIT_LIMITS, require


def joint(gates: dict) -> str:
    return "FAIL" if "FAIL" in gates.values() else "PASS" if gates and set(gates.values()) == {"PASS"} else "UNKNOWN"


def verdict(gates: dict, profile: dict, *, made: bool) -> str:
    """The joint outcome of the checks that ran. Without a declared limit on this nominal lens or manufactured unit
    there is nothing to accept."""
    outcome = joint(gates)
    return "NOT_ASSESSED" if outcome == "PASS" and not (UNIT_LIMITS if made else POSITION_LIMITS) & profile.keys() else outcome


def _numbers(data: Any) -> Any:
    if isinstance(data, Fraction):
        return float(data)
    if isinstance(data, dict):
        return {k: _numbers(v) for k, v in data.items()}
    if isinstance(data, list):
        return [_numbers(v) for v in data]
    return data


def _minimum(data: dict, limit: float) -> str:
    """A loose lower bound cannot prove failure. Require a witness for any violation."""
    value, lower = data.get("value_mm"), data.get("lower_mm")
    threshold = Fraction(str(limit))
    if value is not None and Fraction(str(value)) < threshold:
        return "FAIL"
    return "PASS" if lower is not None and Fraction(str(lower)) >= threshold else "UNKNOWN"


def axial_gates(lengths: dict, profile: dict) -> dict:
    """The declared limits on track length and rear gap. An absent limit gives no gate."""
    result = {}
    for name, key, threshold, sign in (("ttl", "ttl_mm", "base_max_ttl_mm", 1),
                                       ("rear", "rear_mm", "min_rear_mm", -1)):
        if threshold not in profile:
            continue
        value = lengths.get(key)
        result[name] = "UNKNOWN" if value is None else (
            "PASS" if sign * Decimal(str(value)) <= sign * Decimal(str(profile[threshold])) else "FAIL")
    return result


def _glass_limit(profile: dict, material: str) -> float | None:
    limit = profile.get("min_glass_mm")
    return limit.get(material, limit["default"]) if isinstance(limit, dict) else limit


def _sections(doc: dict, project: Any, lowered: Any, catalog: Any) -> dict:
    from os_optics import optical_solids as solids
    from ...dfx import sections

    placed, _ = solids.placed_elements(lowered.elements, {c.instance_id: c.nominal_pose for c in project.components})
    index = lens_source._Index(doc, project, lowered, catalog)
    builder = lens_source._Builder(index)
    groups: dict[str, list] = {}
    for item in placed:
        key = item.element.instance_id
        glass = index.elements[key].glass
        if not glass:
            continue
        body = solids.body_of(item.element, design_geometry=item.design_geometry)
        groups[key] = []
        for gid, k in glass:
            part = builder.build(gid)
            require(isinstance(part, lens_model.LensPart), "no resolved glass section", code="IMAGING_UNSUPPORTED")
            assert isinstance(part, lens_model.LensPart)
            # A cemented body has one boundary shared by adjacent sections. Keep the common local frame.
            piece = replace(body, surfaces=body.surfaces[k:k+2], pieces=(body.pieces[k],))
            placed_piece = solids.PlacedBody(piece, item.position_mm, item.quaternion_wxyz)
            groups[key].append((gid, sections.Section(part, placed_piece)))
    return groups


def _clearances(doc: dict, profile: dict, groups: dict, gates: dict, readings: dict, *, made: bool) -> None:
    from ...dfx import sections

    bodies, sensor = layout(doc)
    previous = None
    for component, model in bodies:
        if "surfaces" not in model:
            continue
        key = component["instance_id"]
        pieces = groups[key]
        require(len(pieces) == len(model["media"]), "missing glass section", code="IMAGING_UNSUPPORTED")
        for (gid, section), material in zip(pieces, model["media"], strict=True):
            minimum, edge = section.wall()
            name = "glass/" + gid
            data = sections.evidence(minimum, *section.faces)
            data.update(centre_mm=section.part.thickness_at(0, 0), edge_mm=edge.value)
            readings[name] = data
            limit = _glass_limit(profile, material)
            if limit is not None and not made:
                gates[name] = _minimum(data, limit)
        if previous is not None:
            name = "air/" + key
            data = sections.axial_gap(previous, pieces[0][1], required_mm=profile.get("min_air_mm", 0.0))
            if "min_air_mm" in profile:
                gates[name] = _minimum(data, profile["min_air_mm"])
            readings[name] = _numbers(data)
        previous = pieces[-1][1]
    assert previous is not None
    z = Decimal(str(sensor["pose"]["position_mm"][2]))
    extreme = previous.extreme(-1)
    rear = sections.evidence(extreme, previous.directed[1])
    for k in ("value_mm", "lower_mm"):
        if rear[k] is not None:
            rear[k] = float(z + Decimal(str(rear[k])))
    face = previous.directed[1]
    if (previous.axial and face.rim is None and face.surface.radius_mm is None
            and not any(face.surface.coefficients) and not face.surface.linear_text):
        rear["value_mm"] = rear["lower_mm"] = float(Fraction(z) - previous.datum(face))
    readings["rear_surface"] = rear
    if "min_rear_mm" in profile:
        gates["rear_surface"] = _minimum(rear, profile["min_rear_mm"])


def geometry(doc: dict, profile: dict, *, order: list[str] | None = None, made: bool = False) -> dict:
    """Measure the train, then gate only the limits that ``profile`` declares. Solids must always be valid.

    ``min_glass_mm`` limits what a drawing may ask for, so it decides on the nominal lens. A manufactured unit (``made``)
    keeps the reading without that gate. Otherwise a design exactly at the limit would lose half its units.

    Retain axial quantities even when a solid cannot be lowered or inspected."""
    guard_delivery("geometry")
    from os_optics import optical_solids as solids

    lengths = dimensions(doc, order=order)
    gates = axial_gates(lengths, profile)
    if order is not None:
        # Refracting groups cannot pass each other. A thin stop can lie at a lens vertex, where a small error moves it to
        # either side of the vertex without contact. The solids inspection decides whether it touches the glass.
        actual = [c["instance_id"] for c, m in layout(doc)[0] if "surfaces" in m]
        gates["order"] = "PASS" if actual == [key for key in order if key in actual] else "FAIL"
    readings: dict = {}
    result: dict = {**lengths, "gates": gates, "clearances": readings}
    try:
        project, lowered, catalog = lens_source._lower(doc, None)
        report = solids.inspect_lowered(lowered, project).as_dict()
        result["solids"] = report
        uncertain = any(i["code"] == solids.UNDETERMINED_CONTACT for i in report["issues"])
        if report["status"] == "INVALID":
            gates["solids"] = "FAIL"
        else:
            gates["solids"] = "PASS" if report["status"] == "VALID" and not uncertain else "UNKNOWN"
            _clearances(doc, profile, _sections(doc, project, lowered, catalog), gates, readings,
                        made=made)
    except (wc.WorkflowError, ArithmeticError, ValueError) as exc:
        gates["inspection"] = "UNKNOWN"
        result["error"] = {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}
    return {**result, "outcome": joint(gates)}
