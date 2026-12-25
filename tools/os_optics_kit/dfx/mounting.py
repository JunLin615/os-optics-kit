"""DFM measurement of each lens surface's clear aperture against what its mount leaves open (``mount_aperture_margin_mm``).

The opening in front of a surface is a fact of the mount, which a Project does not hold. It comes from the requirements
file (``mount_opening_diameter_mm`` of the surface: the bore of its seat, spacer or retaining ring) or, for a catalog
lens in an assembly plan, from the ``holds.clear_aperture_mm`` of the plan's mount in the mechanical document the plan
binds. The Engine's fallback ratio for a mount without that number is never used here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from ..cad.lens_model import CIRCLE, GlassBody, LensPart, LensSurface
from . import requirements as rq
from . import surface_metrics as sm
from .dfa import PlanFacts, other_design
from .dfm import FAMILY, _surface_context, _surface_subject, _text
from .incidence import air_faces, body_id
from .model import EXACT, MISSING_INPUT, SURFACE, Measurement, MetricDef, Subject, to_decimal

MARGIN = "mount_aperture_margin_mm"
NO_MOUNT = "NO_MOUNT_STATED"

METRICS: tuple[MetricDef, ...] = (
    MetricDef(
        MARGIN, FAMILY, SURFACE, "mm", "Mount opening beyond the clear aperture",
        "Half of: the free diameter the mount leaves in front of the surface minus the surface's clear-aperture "
        "diameter (a rectangular clear aperture: its diagonal), mount and lens taken as concentric. Negative when the "
        "mount covers part of the clear aperture. The opening is mount_opening_diameter_mm of the requirements file, "
        "else the clear aperture the assembly plan's mount states for the catalog lens it holds (for both surfaces). "
        "NOT_EVALUATED when neither states one. Surfaces with air on one side only. Context: material, element_shape, "
        "outline_diameter_mm, surface_shape and clear_diameter_mm of the surface.",
        ("surface_shape", "material", "element_shape", "outline_diameter_mm", "clear_diameter_mm")),
)


def plan_openings(facts: PlanFacts | None) -> dict[str, tuple[Decimal | None, dict[str, Any], str, str]]:
    """Per design instance a plan's mount holds: ``(opening, details, reason, message)``; without a number the reason
    and message say why."""

    if facts is None:
        return {}
    refusal = other_design(facts, None)
    out: dict[str, tuple[Decimal | None, dict[str, Any], str, str]] = {}
    for item in facts.items.values():
        mount_id = item.get("support")
        mount = facts.items.get(mount_id or "") or {}
        if item.get("role") != "OPTIC" or mount.get("role") != "MOUNT":
            continue
        named = f"the mount {mount_id} ({mount.get('sku')})"
        details = {"source": f"{facts.subject_id}/{mount_id}", "mount": mount.get("sku")}
        identity = facts.hardware.get(str(mount.get("sku")))
        value = None if identity is None else identity["holds"].get("clear_aperture_mm")
        found: tuple[Decimal | None, dict[str, Any], str, str]
        if refusal is not None:
            found = (None, details, *refusal)
        elif identity is None:
            found = (None, details, "MOUNT_DATA_NOT_AVAILABLE", f"The data of {named} is not available: "
                     f"{facts.hardware_problem or 'no bound mechanical document describes it'}.")
        elif value is None:
            found = (None, details, "MOUNT_APERTURE_NOT_RECORDED", f"The mechanical document records no clear aperture "
                     f"of {named}.")
        else:
            found = (to_decimal(value), details, "", "")
        out[str(item["design_instance_id"])] = found
    return out


def _row(part: LensPart, surface: LensSurface, stated: rq.MountOpeningRequirement | None,
         planned: tuple[Decimal | None, dict[str, Any], str, str] | None) -> Measurement:
    name = f"{part.element_id}/{surface.surface_id}"
    subject, context = _surface_subject(part.element_id, surface.surface_id), _surface_context(part, surface, None)
    if stated is not None:
        opening, details = stated.diameter_mm, {"source": stated.source}
    elif planned is not None and part.source.member_id is None:
        value, details, reason, message = planned
        if value is None:
            return Measurement(MARGIN, subject, MISSING_INPUT, reason=reason, message=f"{name}: {message}",
                               context=context, details=details)
        opening = value
    else:
        return Measurement(MARGIN, subject, MISSING_INPUT, reason=NO_MOUNT, context=context,
                           message=f"The opening of the mount in front of {name} is not stated.")
    clear = sm.clear_radius_mm(surface)
    if clear is None or surface.clear_aperture is None:
        return Measurement(MARGIN, subject, MISSING_INPUT, reason="NO_CLEAR_APERTURE", context=context, details=details,
                           message=f"{name} states no clear aperture.")
    margin = to_decimal((opening - 2 * clear) / 2)
    details = {**details, "opening_diameter_mm": _text(opening), "clear_diameter_mm": _text(2 * clear)}
    if surface.clear_aperture.shape != CIRCLE:
        details["convention"] = "the clear aperture's diagonal"
    return Measurement(MARGIN, subject, EXACT, value=margin, context=context, details=details,
                       message=f"The mount leaves {_text(opening)} mm open in front of {name}, whose clear aperture is "
                               f"{_text(2 * clear)} mm wide: a margin of {_text(margin)} mm per side.")


def measure(parts: Sequence[LensPart], bodies: Sequence[GlassBody], requirements: Mapping[str, rq.PartRequirements] | None,
            plan: PlanFacts | None) -> list[Measurement]:
    """One row per air surface of the selected ``parts``; one row in all when nothing states any of their mounts."""

    planned = plan_openings(plan)
    outer = air_faces(bodies)
    rows = [_row(part, surface, rq.lookup(requirements, part.element_id).surface(surface.surface_id).mount_opening,
                 planned.get(part.source.component_id))
            for part in parts for surface in part.surfaces if (body_id(part), surface.surface_id) in outer]
    if rows and all(row.reason == NO_MOUNT for row in rows):
        return [Measurement(MARGIN, Subject(SURFACE, "surfaces", label="every lens surface"), MISSING_INPUT,
                            reason=NO_MOUNT, message="Nothing states what the mounts leave open in front of the lens "
                            "surfaces: give mount_opening_diameter_mm in the requirements file, or an assembly plan "
                            "whose mounts hold the lenses.")]
    return rows
