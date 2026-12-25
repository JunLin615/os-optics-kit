"""DFA measurements of whether the parts of an assembly plan can be brought to their places in the plan's own order.

The plan (what the assembly drawing is made from) states each item's place, its number in the assembly order and its
carrier; the mechanical document it binds states the size of each post, post holder and mount. That decides one thing:
whether a part can be lowered straight down to its place past the parts already there
(``plan_insertion_blocked_count``). The final layout can be free of collisions and still fail this, where a mount set
earlier reaches over the place of a later holder.

Nothing in a Project, a plan or a mechanical document states where a hand, a hex key or an adjuster needs room, so tool
and adjustment access has a definition (``plan_access_region_blocked_count``) and no measurement.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .dfa import COUNTED, FAMILY, OPEN, PlanFacts, _plan_subject, _Tally, no_plan, other_design
from .model import MISSING_INPUT, NOT_APPLICABLE, PLAN, PLAN_ITEM, Measurement, MetricDef

INSERTION = "plan_insertion_blocked_count"
ACCESS = "plan_access_region_blocked_count"
#: The roles that are set down from above, each on its carrier.
HARDWARE = ("POST_HOLDER", "POST", "MOUNT")
#: How far (mm) a part is lifted: above any stack an assembly plan builds.
LIFT_MM = 1e4
#: Overlap (mm) up to which two boxes only touch.
TOUCH_MM = 1e-6

METRICS: tuple[MetricDef, ...] = (
    MetricDef(
        INSERTION, FAMILY, PLAN_ITEM, "count", "Parts in the way of straight insertion",
        "For one post holder, post or mount of the plan revision: the number of items earlier in the plan's assembly "
        "order, its own carrier excepted, whose body reaches into the space the part passes when it is lowered straight "
        "down to its place. Bodies are the boxes the Engine checks layouts with, from the bound mechanical document: a "
        "holder's tube and base, a post's cylinder and a mount's envelope, each as the box around it. 0 means nothing "
        "is in the way; a count says that a box is, which a tilted path, another order or the round part inside the "
        "box may still avoid. An optic is taken as inside its mount. An item whose body is not known leaves the count "
        "open. One row per part with a count, else one row for the plan."),
    MetricDef(
        ACCESS, FAMILY, PLAN, "count", "Blocked tool and adjustment access",
        "The number of declared access regions (the space a hand, a screwdriver or an adjuster needs at a fastener or "
        "adjustment) that a body present at that step reaches into. No Project, plan or mechanical document states "
        "such a region, so every plan is NOT_EVALUATED (NO_ACCESS_REGION_DECLARED)."),
)


def _boxes(identity: Mapping[str, Any]) -> list[tuple[Any, Any]]:
    """The boxes of a post holder, post or mount in its own frame, as the Engine's ``kernel.chain_bodies``."""

    if identity["kind"] == "MOUNT":
        return [(identity["envelope"]["min_mm"], identity["envelope"]["max_mm"])]
    diameter, height = ((identity["diameter_mm"], identity["length_mm"]) if identity["kind"] == "POST"
                        else (identity["tube_diameter_mm"], identity["height_mm"]))
    r = diameter / 2.0
    boxes = [((-r, -r, 0.0), (r, r, height))]
    if identity["kind"] == "POST_HOLDER":
        base = identity["base"]["body"]
        boxes.append((base["min_mm"], base["max_mm"]))
    return boxes


def _placed(facts: PlanFacts, item_id: str, lift_mm: float = 0.0) -> list[Any] | None:
    """The item's boxes in the lab (reaching ``lift_mm`` higher), ``None`` when its body is not known."""

    from os_optics.assembly_plan.kernel import Pose, YawBox

    item = facts.items[item_id]
    identity = facts.hardware.get(str(item.get("sku")))
    if item["role"] not in HARDWARE or identity is None:
        return None
    pose = Pose(tuple(item["position_mm"]), tuple(item["quaternion_wxyz"]))
    return [YawBox(item_id, tuple(lo), (hi[0], hi[1], hi[2] + lift_mm), pose) for lo, hi in _boxes(identity)]


def _tally(facts: PlanFacts, item_id: str) -> _Tally:
    """What stands in the way of lowering ``item_id``."""

    from os_optics.assembly_plan.kernel.geometry import overlap_depth

    item, tally = facts.items[item_id], _Tally(_plan_subject(facts, (item_id,)))
    swept = _placed(facts, item_id, LIFT_MM)
    if swept is None:
        tally.add(OPEN, {"code": "BODY_NOT_KNOWN", "item_ids": [item_id]})
        return tally
    for other_id, other in sorted(facts.items.items()):
        if other.get("order") is None or other["order"] >= item["order"] or other_id == item["support"] \
                or other["role"] == "BREADBOARD" or (other["role"] == "OPTIC" and other["support"] is not None):
            continue
        boxes = _placed(facts, other_id)
        if boxes is None:
            tally.add(OPEN, {"code": "BODY_NOT_KNOWN", "item_ids": [other_id]})
        elif any(overlap_depth(a, b) > TOUCH_MM for a in swept for b in boxes):
            tally.add(COUNTED, {"code": "EARLIER_PART_OVERHEAD", "item_ids": [other_id], "sku": other.get("sku"),
                                "assembly_order": other["order"]})
    return tally


def measure(facts: PlanFacts | None, *, configuration: str | None = None) -> list[Measurement]:
    """Both metrics of one plan revision (``dfa.load_plan``), placeholders without one."""

    if facts is None:
        return [no_plan(m.metric_id) for m in METRICS]
    whole = _plan_subject(facts, ())
    access = Measurement(ACCESS, whole, MISSING_INPUT, reason="NO_ACCESS_REGION_DECLARED",
                         message="The plan and its mechanical documents state no region a tool or an adjustment needs.")
    refusal = other_design(facts, configuration)
    if refusal is not None:
        return [Measurement(INSERTION, whole, MISSING_INPUT, reason=refusal[0], message=refusal[1]), access]
    items = [i for i, item in facts.items.items() if item.get("role") in HARDWARE and item.get("order") is not None]
    if not items:
        return [Measurement(INSERTION, whole, NOT_APPLICABLE, reason="NO_SUPPORT_HARDWARE",
                            message="The plan places no post, post holder or mount."), access]
    if not facts.hardware:
        return [Measurement(INSERTION, whole, MISSING_INPUT, reason="HARDWARE_DATA_NOT_AVAILABLE",
                            message=f"The sizes of the plan's posts, holders and mounts are not available: "
                                    f"{facts.hardware_problem or 'no bound mechanical document describes them'}."), access]
    tallies = [_tally(facts, i) for i in items]
    rows = [t for t in tallies if t.counted or t.open] or [_Tally(whole)]
    what = "an earlier part in the way of straight insertion"
    return [*(t.measurement(INSERTION, what) for t in sorted(rows, key=lambda t: t.subject.sort_key())), access]
