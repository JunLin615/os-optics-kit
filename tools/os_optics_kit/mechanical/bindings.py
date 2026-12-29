"""Register explicit CAD occurrences to an Engine plan revision in assembly world (mm).

Only the plan's recorded placements and identifiers are used. A matching datum does
not establish the shape, fit, availability or rights of a catalog part.
"""

from __future__ import annotations

import math

from os_optics.assembly_plan import AssemblyPlanRevisionV1

from .._path_records import checked_frame, text
from ..geometry3d import frame as quaternion_axes

# A plan records positions to six decimal mm and quaternion components to twelve
# decimals. Compare world coordinates with absolute tolerances, independent of
# the distance to the origin. Never snap a CAD placement or path to pass a test.
_POSITION_MM = 1e-6
_DIRECTION = 1e-9


def _frames(revision: AssemblyPlanRevisionV1) -> dict:
    yaw = math.radians(revision.frame.yaw_deg)
    design = dict(origin=list(revision.frame.translation_mm), x=[math.cos(yaw), math.sin(yaw), 0], z=[0, 0, 1])
    items = {}
    for item in revision.items:
        if item.placement is not None:
            pose = item.placement.pose_in_lab
            x, _, z = quaternion_axes(pose.unit_quaternion())
            items[item.item_id] = dict(origin=list(pose.position_mm), x=list(x), z=list(z))
    return dict(frame=design, items=items)


def plan_frames(plan: dict) -> dict:
    """Return a DESIGN-to-world path frame and per-item local-to-world CAD frames.

    Pass a saved plan revision (e.g. the JSON in plan.json). Use result["frame"]
    for optical paths and result["items"][item_id] for a top-level CAD instance
    authored at the corresponding plan datum. Unplaced items have no frame.
    """
    return _frames(AssemblyPlanRevisionV1.model_validate(plan))


def _match(actual: object, expected: dict, name: str) -> None:
    measured = checked_frame(actual)
    if (math.dist(measured["origin"], expected["origin"]) > _POSITION_MM
            or any(math.dist(measured[key], expected[key]) > _DIRECTION for key in ("x", "z"))):
        raise ValueError(f"{name} frame does not match the assembly plan in world mm")


def bind_occurrences(spec: dict, *, instances: list[dict], frame: dict, project_hash: str,
                     configuration_id: str | None = None, validation_hash: str | None = None) -> dict:
    """Check a revision, optical run identity and selected *posed* CAD occurrences.

    spec contains "plan" (a complete Engine revision) and "occurrences" (Mech
    instance ID to item ID). The assembly world is the plan lab frame. Always
    supply world instance frames from the Mech summary or observation, never
    parent-relative transforms from assembly inputs. Hashes are Engine osc1.
    """
    if not isinstance(spec, dict) or set(spec) != {"plan", "occurrences"}:
        raise ValueError("bindings require plan and occurrences")
    mapping = spec["occurrences"]
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError("occurrences must map Mech instance IDs to placed plan item IDs")

    revision = AssemblyPlanRevisionV1.model_validate(spec["plan"])
    project = revision.bindings.project
    if project.project_hash.digest != project_hash:
        raise ValueError("assembly plan and optical run refer to different Projects")
    if project.configuration_id != configuration_id:
        raise ValueError("assembly plan and optical run refer to different configurations")
    run = revision.bindings.optics_run
    run_check = "unbound"
    if run is not None:
        if run.project_hash.digest != project_hash:
            raise ValueError("assembly plan has a stale optical run Project binding")
        if validation_hash is not None and run.local_validation_hash.digest != validation_hash:
            raise ValueError("assembly plan has a different local validation record")
        run_check = "matched" if validation_hash is not None else "unchecked"

    expected = _frames(revision)
    _match(frame, expected["frame"], "optical path")
    posed = {}
    for row in instances:
        if not isinstance(row, dict):
            raise ValueError("expected a posed instance")
        key = text(row.get("id"), "instance id")
        if key in posed:
            raise ValueError(f"duplicate posed instance {key}")
        posed[key] = row.get("frame")
    items = {item.item_id: item for item in revision.items}
    used: set[str] = set()
    result = {}
    for key, item_id in mapping.items():
        text(key, "instance id")
        text(item_id, "plan item id")
        if key not in posed:
            raise ValueError(f"unknown Mech instance {key}")
        if item_id not in expected["items"]:
            raise ValueError(f"unknown or unplaced plan item {item_id}")
        if item_id in used:
            raise ValueError(f"repeated plan occurrence {item_id}")
        used.add(item_id)
        _match(posed[key], expected["items"][item_id], f"instance {key} ({item_id})")
        item = items[item_id]
        result[key] = dict(occurrence_id=item_id, sku=item.identity.opensci_sku, role=item.role.value,
                           design_instance_id=item.design_instance_id, custom_part_key=item.identity.custom_part_key)

    return dict(plan_id=revision.plan_id, revision=revision.revision, content_digest=revision.content_digest,
                status=revision.status.state.value, status_basis="recorded", project_hash=project_hash,
                configuration_id=configuration_id, run_binding=run_check,
                mechanical=[binding.model_dump(mode="json") for binding in revision.bindings.mechanical],
                position_tolerance_mm=_POSITION_MM, direction_tolerance=_DIRECTION,
                occurrences=result)
