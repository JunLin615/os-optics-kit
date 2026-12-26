"""DFA measurements of whether the parts of an assembly plan can be brought to their places in the plan's own order, and
whether the room a tool, an adjustment or a hand needs stays free.

The plan (what the assembly drawing is made from) states each item's place, its number in the assembly order and its
carrier; the mechanical document it binds states the size of each post, post holder and mount, and the plan itself
states the envelope of a customer part it reserves room for (a light source, a declared envelope, an anchored optic).
That decides whether a part can be lowered straight down to its place past the parts already there
(``plan_insertion_blocked_count``). The final layout can be free of collisions and still fail this, where a mount set
earlier reaches over the place of a later holder.

No Project, plan or mechanical document states where a hand, a hex key or an adjuster needs room. The requirements
file may declare it (``requirements.AccessRegion``): a box in the frame of one plan item, needed while the item is set
or with everything in place. ``plan_access_region_blocked_count`` counts the bodies that reach into each declared box.
The column a customer envelope keeps free below it down to the board (``reserve_column``, as the Engine's layout check
reserves it) is where the customer's own support stands, whose shape no input states: a region reaching into it leaves
its count open (``CUSTOMER_SUPPORT_NOT_KNOWN``). Without a declaration its one row has ``access_purpose`` ``NONE``, which the bundled profile's ``DISABLED`` gap row
covers.

Not modelled, so never counted as feasible: sideways, tilted or threaded insertion (the plan states no path), the
lenses inside a barrel or a compound unit (the plan places the unit as one part), how an optic enters its mount, and
how a customer mounts its own part.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from .dfa import COUNTED, FAMILY, OPEN, PlanFacts, _plan_subject, _Tally, no_plan, other_design
from .model import MISSING_INPUT, NOT_APPLICABLE, PLAN, PLAN_ITEM, Measurement, MetricDef, Subject

INSERTION = "plan_insertion_blocked_count"
ACCESS = "plan_access_region_blocked_count"
#: The roles that are set down from above, each on its carrier.
HARDWARE = ("POST_HOLDER", "POST", "MOUNT")
#: How far (mm) a part is lifted: above any stack an assembly plan builds.
LIFT_MM = 1e4
#: Overlap (mm) up to which two boxes only touch.
TOUCH_MM = 1e-6
#: A quaternion or direction component at most this is zero (the Engine's ``kernel.resolve`` tolerance): the pose turns
#: about the vertical only, an axis lies horizontal.
YAW_ONLY = 1e-9
#: What insertion does not model, in every row's details.
NOT_MODELLED = ("sideways, tilted or threaded insertion: the plan states no path, only the place",
                "the lenses inside a barrel or a compound unit: the plan places the unit as one part",
                "how an optic enters its mount, and how a customer mounts its own part")
#: What an access count does not model, in every row's details.
ACCESS_NOT_MODELLED = ("an optic is taken as inside the box of its mount",
                       "how a customer mounts its own part: the column its envelope keeps free down to the board, "
                       "where the customer's support stands, leaves a count open (CUSTOMER_SUPPORT_NOT_KNOWN)")

METRICS: tuple[MetricDef, ...] = (
    MetricDef(
        INSERTION, FAMILY, PLAN_ITEM, "count", "Parts in the way of straight insertion",
        "For one post holder, post or mount of the plan revision: the number of items earlier in the plan's assembly "
        "order, its own carrier excepted, whose body reaches into the space the part passes when it is lowered straight "
        "down to its place. Bodies are boxes: those the Engine checks layouts with, from the bound mechanical document "
        "(a holder's tube and base, a post's cylinder and a mount's envelope, each as the box around it), and the "
        "envelope the plan reserves for a customer part, a light source or an anchored optic (the box around it; the "
        "column the plan keeps free below it is not a body). 0 means nothing is in the way; a count says that a box "
        "is, which a tilted path, another order or the round part inside the box may still avoid. An optic is taken "
        "as inside its mount. An item whose body is not known leaves the count open. Sideways, tilted and threaded "
        "insertion, lenses inside a barrel or a unit, and how an optic enters its mount are not modelled. One row per "
        "part with a count, else one row for the plan."),
    MetricDef(
        ACCESS, FAMILY, PLAN_ITEM, "count", "Blocked tool and adjustment access",
        "For one access region the requirements file declares (access_regions: a box in the frame of a plan item, the "
        "room a tool, an adjustment or a hand needs there): the number of plan items whose body reaches into it, the "
        "item itself excepted. Needed AT_PLACEMENT, the items set before the item in the plan's order count (its "
        "carrier included); needed ASSEMBLED, every placed item counts. Bodies as for plan_insertion_blocked_count; an "
        "item whose body is not known leaves the count open, and so does a region reaching into the column a "
        "customer envelope keeps free below it down to the board (where the customer's own support stands). A "
        "region turned off the vertical is taken as the box around it. 0 means no body is in the declared box. Without a declared region the one row of the plan is "
        "NOT_EVALUATED (NO_ACCESS_REGION_DECLARED). Context: access_purpose is the region's purpose (TOOL, "
        "ADJUSTMENT, HAND), NONE when no region is declared.", ("access_purpose",)),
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


def _envelope_box(envelope: Mapping[str, Any]) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """The box around a plan item's reserved envelope in its own frame (``COMPONENT_LOCAL``)."""

    if envelope["shape"] == "BOX":
        lo, hi = envelope["min_mm"], envelope["max_mm"]
        return (float(lo[0]), float(lo[1]), float(lo[2])), (float(hi[0]), float(hi[1]), float(hi[2]))
    r = float(envelope["diameter_mm"]) / 2.0
    return (-r, -r, float(envelope["z_min_mm"])), (r, r, float(envelope["z_max_mm"]))


def _turned(owner: str, lo: Sequence[float], hi: Sequence[float], position: Sequence[float],
            rotation: Sequence[float], *, cylinder: bool = False, lift_mm: float = 0.0) -> tuple[Any, bool]:
    """``YawBox`` of a box ``lo``..``hi`` in a frame at ``position`` turned by ``rotation`` (w, x, y, z), reaching
    ``lift_mm`` higher, and whether it is exact. A turn about the vertical only is exact. A cylinder about local +Z whose
    axis lies horizontal becomes the box turned with its axis, exact as well (its section is round). Any other turn gives
    the world-aligned box around the turned corners, which is larger than the body."""

    from os_optics.assembly_plan.kernel import Pose, YawBox
    from os_optics.assembly_plan.kernel.geometry import rotate, yaw_quaternion

    q = (float(rotation[0]), float(rotation[1]), float(rotation[2]), float(rotation[3]))
    centre = (float(position[0]), float(position[1]), float(position[2]))
    if abs(q[1]) <= YAW_ONLY and abs(q[2]) <= YAW_ONLY:
        return YawBox(owner, (lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2] + lift_mm), Pose(centre, q)), True
    axis = rotate(q, (0.0, 0.0, 1.0))
    if cylinder and abs(axis[2]) <= YAW_ONLY:
        r = hi[0]
        frame = yaw_quaternion((axis[0], axis[1]))
        return YawBox(owner, (lo[2], -r, -r), (hi[2], r, r + lift_mm), Pose(centre, frame)), True
    corners = [rotate(q, (x, y, z)) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    low = (min(c[0] for c in corners), min(c[1] for c in corners), min(c[2] for c in corners))
    high = (max(c[0] for c in corners), max(c[1] for c in corners), max(c[2] for c in corners) + lift_mm)
    return YawBox(owner, low, high, Pose(centre, (1.0, 0.0, 0.0, 0.0))), False


def _hardware_box(owner: str, lo: Sequence[float], hi: Sequence[float], position: Sequence[float],
                  rotation: Sequence[float], lift_mm: float = 0.0) -> Any:
    """A box in the frame of a post holder, post or mount, placed as the Engine's layout check places it."""

    from os_optics.assembly_plan.kernel import Pose, YawBox

    return YawBox(owner, (lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2] + lift_mm),
                  Pose((position[0], position[1], position[2]), (rotation[0], rotation[1], rotation[2], rotation[3])))


def _placed(facts: PlanFacts, item_id: str, lift_mm: float = 0.0) -> list[Any] | None:
    """The item's boxes in the lab (reaching ``lift_mm`` higher), ``None`` when its body is not known."""

    item = facts.items[item_id]
    if "position_mm" not in item:
        return None
    position, rotation = item["position_mm"], item["quaternion_wxyz"]
    identity = facts.hardware.get(str(item.get("sku")))
    if item["role"] in HARDWARE and identity is not None:
        return [_hardware_box(item_id, lo, hi, position, rotation, lift_mm) for lo, hi in _boxes(identity)]
    envelope = item.get("envelope")
    if envelope is not None:
        lo, hi = _envelope_box(envelope)
        return [_turned(item_id, lo, hi, position, rotation, cylinder=envelope["shape"] == "CYLINDER",
                        lift_mm=lift_mm)[0]]
    return None


def _column(facts: PlanFacts, item_id: str) -> Any | None:
    """The column an item's reserved envelope keeps free below it down to the board top (lab z = 0), as the Engine's
    ``ReservedEnvelopeV1.reserve_column`` (default true) reserves it (``assembly_plan.interfaces.envelope_box``): the
    world-aligned box around the envelope's turned corners, from the board up to the higher of that box's bottom and
    the bottom of the body the Kit counts for the item (``_placed``). For a turned envelope (a yaw, a tilt) that box is
    larger than the envelope's own footprint, and it is the space the Engine keeps. For a horizontal cylinder rolled
    about its own axis the Engine also reserves the corners of its world box beside the round body, above the column;
    the Kit counts only the round body there, which is the space the part takes. ``None`` without an envelope, with the
    column not reserved or the envelope on the board."""

    from os_optics.assembly_plan.kernel import Pose, YawBox
    from os_optics.assembly_plan.kernel.geometry import rotate

    item = facts.items[item_id]
    envelope = item.get("envelope")
    if envelope is None or "position_mm" not in item or item["role"] in HARDWARE \
            or not envelope.get("reserve_column", True):
        return None
    lo, hi = _envelope_box(envelope)
    w, x, y, z = (float(v) for v in item["quaternion_wxyz"])
    q = (w, x, y, z)
    corners = [rotate(q, (cx, cy, cz)) for cx in (lo[0], hi[0]) for cy in (lo[1], hi[1]) for cz in (lo[2], hi[2])]
    low = [min(c[k] for c in corners) for k in range(3)]
    high = [max(c[k] for c in corners) for k in range(3)]
    px, py, pz = (float(v) for v in item["position_mm"])
    centre, floor = (px, py, pz), -pz
    # The column reaches up to the body the Kit counts (``_placed``), never stopping below it: a horizontal cylinder
    # rolled about its own axis has a box around its turned corners that reaches lower than its exact round body, and
    # the slab between the two is where the customer's support stands. Every ``_turned`` frame keeps local z vertical.
    body = _turned(item_id, lo, hi, item["position_mm"], item["quaternion_wxyz"],
                   cylinder=envelope["shape"] == "CYLINDER")[0]
    top = max(low[2], float(body.lo[2]))
    if top - floor <= TOUCH_MM:
        return None
    return YawBox(f"column:{item_id}", (low[0], low[1], floor), (high[0], high[1], top),
                  Pose(centre, (1.0, 0.0, 0.0, 0.0)))


def _skipped(facts: PlanFacts, other_id: str) -> bool:
    """Items that are never in the way: the board, an optic inside its mount, an item the plan does not place."""

    other = facts.items[other_id]
    return other.get("order") is None or other["role"] == "BREADBOARD" \
        or (other["role"] == "OPTIC" and other.get("support") is not None)


def _tally(facts: PlanFacts, item_id: str) -> _Tally:
    """What stands in the way of lowering ``item_id``."""

    from os_optics.assembly_plan.kernel.geometry import overlap_depth

    item, tally = facts.items[item_id], _Tally(_plan_subject(facts, (item_id,)))
    swept = _placed(facts, item_id, LIFT_MM)
    if swept is None:
        tally.add(OPEN, {"code": "BODY_NOT_KNOWN", "item_ids": [item_id]})
        return tally
    for other_id, other in sorted(facts.items.items()):
        if _skipped(facts, other_id) or other["order"] >= item["order"] or other_id == item["support"]:
            continue
        boxes = _placed(facts, other_id)
        if boxes is None:
            tally.add(OPEN, {"code": "BODY_NOT_KNOWN", "item_ids": [other_id]})
        elif any(overlap_depth(a, b) > TOUCH_MM for a in swept for b in boxes):
            tally.add(COUNTED, {"code": "EARLIER_PART_OVERHEAD", "item_ids": [other_id], "sku": other.get("sku"),
                                "assembly_order": other["order"]})
    return tally


def _not_modelled(facts: PlanFacts) -> list[dict[str, Any]]:
    """The placed items whose own way in is not modelled, and why."""

    out = []
    for item_id, item in sorted(facts.items.items()):
        if item.get("order") is None or item["role"] in (*HARDWARE, "BREADBOARD"):
            continue
        why = ("OPTIC_INTO_MOUNT" if item["role"] == "OPTIC" and item.get("support") is not None
               else "MOUNTED_BY_THE_CUSTOMER")
        out.append({"item_id": item_id, "role": item["role"], "design_instance_id": item.get("design_instance_id"),
                    "reason": why})
    return out


# --------------------------------------------------------------------------------------------- access regions

def _region_subject(facts: PlanFacts | None, region: Any, item_id: str | None) -> Subject:
    prefix = "plan" if facts is None else facts.subject_id
    owner = item_id or region.item or f"the carrier of {region.holding}"
    element = region.holding
    if element is None and facts is not None and item_id is not None:  # the item's own instance, else what it carries
        carried = sorted({str(i["design_instance_id"]) for i in facts.items.values()
                          if i.get("support") == item_id and i.get("design_instance_id")})
        own = (facts.items.get(item_id) or {}).get("design_instance_id")
        element = own or (carried[0] if len(carried) == 1 else None)
    return Subject(PLAN_ITEM, f"{prefix}/access:{region.region_id}", element_id=element,
                   label=f"access region {region.region_id} ({region.purpose}, {region.needed}) of {owner}")


def _region_item(facts: PlanFacts, region: Any) -> tuple[str | None, str | None]:
    """``(item id, None)`` of the item a region belongs to, or ``(None, why not)``."""

    if region.item is not None:
        return (region.item, None) if region.item in facts.items else (None, f"the plan has no item {region.item}")
    carriers = sorted({str(item["support"]) for item in facts.items.values() if item.get("role") == "OPTIC"
                       and item.get("design_instance_id") == region.holding and item.get("support") is not None})
    if len(carriers) == 1:
        return carriers[0], None
    if carriers:
        return None, f"several items carry {region.holding}: {', '.join(carriers)}"
    return None, f"no plan item carries an optic {region.holding}"


def _region(facts: PlanFacts, region: Any) -> Measurement:
    """The count of bodies in one declared region."""

    from os_optics.assembly_plan.kernel.geometry import overlap_depth

    context = {"access_purpose": region.purpose}
    item_id, problem = _region_item(facts, region)
    subject = _region_subject(facts, region, item_id)
    record = region.as_dict()
    if item_id is None:
        return Measurement(ACCESS, subject, MISSING_INPUT, reason="ACCESS_ITEM_NOT_IN_PLAN", context=context,
                           details={"region": record, "not_modelled": list(ACCESS_NOT_MODELLED)},
                           message=f"Access region {region.region_id} names a part this plan revision does not hold: "
                                   f"{problem}.")
    item = facts.items[item_id]
    if "position_mm" not in item or item.get("order") is None:
        return Measurement(ACCESS, subject, MISSING_INPUT, reason="ACCESS_ITEM_NOT_PLACED", context=context,
                           details={"region": record, "not_modelled": list(ACCESS_NOT_MODELLED)},
                           message=f"Access region {region.region_id}: the plan does not place {item_id}.")
    lo, hi = [float(v) for v in region.box_min_mm], [float(v) for v in region.box_max_mm]
    if item["role"] in HARDWARE:  # the frame the item's own body is placed in
        box, exact = _hardware_box(f"access:{region.region_id}", lo, hi, item["position_mm"],
                                   item["quaternion_wxyz"]), True
    else:
        box, exact = _turned(f"access:{region.region_id}", lo, hi, item["position_mm"], item["quaternion_wxyz"])
    tally = _Tally(subject)
    for other_id in sorted(facts.items):
        other = facts.items[other_id]
        if other_id == item_id:  # its own body is not in the way, but the support kept free below it may be
            own = _column(facts, item_id)
            if own is not None and overlap_depth(box, own) > TOUCH_MM:
                tally.add(OPEN, {"code": "CUSTOMER_SUPPORT_NOT_KNOWN", "item_ids": [item_id],
                                 "assembly_order": item["order"]})
            continue
        if _skipped(facts, other_id):
            continue
        if region.needed == "AT_PLACEMENT" and other["order"] >= item["order"]:
            continue
        boxes, column = _placed(facts, other_id), _column(facts, other_id)
        if boxes is None:
            tally.add(OPEN, {"code": "BODY_NOT_KNOWN", "item_ids": [other_id]})
        elif any(overlap_depth(box, b) > TOUCH_MM for b in boxes):
            tally.add(COUNTED, {"code": "BODY_IN_ACCESS_REGION", "item_ids": [other_id], "sku": other.get("sku"),
                                "assembly_order": other["order"]})
        elif column is not None and overlap_depth(box, column) > TOUCH_MM:  # the customer's support stands there
            tally.add(OPEN, {"code": "CUSTOMER_SUPPORT_NOT_KNOWN", "item_ids": [other_id],
                             "assembly_order": other["order"]})
    details = {"region": record, "item_id": item_id, "region_box": "EXACT" if exact else "BOX_AROUND_TURNED_REGION",
               "not_modelled": list(ACCESS_NOT_MODELLED)}
    found = tally.measurement(ACCESS, f"a body in access region {region.region_id}", details)
    return Measurement(ACCESS, subject, found.state, value=found.value, lower=found.lower, upper=found.upper,
                       reason=found.reason, message=found.message, location=found.location, context=context,
                       details=found.details)


def _access(facts: PlanFacts | None, regions: Sequence[Any], refusal: tuple[str, str] | None) -> list[Measurement]:
    """The rows of ``plan_access_region_blocked_count``: one per declared region, else one that says none is."""

    if not regions:
        subject = Subject(PLAN, "plan", label="no assembly plan") if facts is None else _plan_subject(facts, ())
        return [Measurement(ACCESS, subject, MISSING_INPUT, reason="NO_ACCESS_REGION_DECLARED",
                            context={"access_purpose": "NONE"}, details={"not_modelled": list(ACCESS_NOT_MODELLED)},
                            message="No access region is declared (access_regions in the requirements file): the "
                                    "plan and its mechanical documents state no room a tool or an adjustment needs.")]
    if facts is None:
        refusal = ("NO_ASSEMBLY_PLAN", "No assembly plan was given (--plan PLAN_DIR, or an assembly plan directory as "
                   "the source).")
    if facts is None or refusal is not None:
        assert refusal is not None
        return [Measurement(ACCESS, _region_subject(facts, r, None), MISSING_INPUT, reason=refusal[0],
                            message=refusal[1], context={"access_purpose": r.purpose},
                            details={"region": r.as_dict(), "not_modelled": list(ACCESS_NOT_MODELLED)})
                for r in regions]
    return [_region(facts, r) for r in regions]


def measure(facts: PlanFacts | None, *, configuration: str | None = None,
            regions: Sequence[Any] = ()) -> list[Measurement]:
    """Both metrics of one plan revision (``dfa.load_plan``), placeholders without one. ``regions``: the access regions
    the requirements file declares (``requirements.AccessRegion``)."""

    refusal = None if facts is None else other_design(facts, configuration)
    access = _access(facts, regions, refusal)
    if facts is None:
        empty = no_plan(INSERTION)
        return [replace(empty, details={**empty.details, "not_modelled": list(NOT_MODELLED)}), *access]
    whole = _plan_subject(facts, ())
    scope = {"not_modelled": list(NOT_MODELLED), "own_insertion_not_modelled": _not_modelled(facts)}
    if refusal is not None:
        return [Measurement(INSERTION, whole, MISSING_INPUT, reason=refusal[0], message=refusal[1], details=scope),
                *access]
    items = [i for i, item in facts.items.items() if item.get("role") in HARDWARE and item.get("order") is not None]
    if not items:
        return [Measurement(INSERTION, whole, NOT_APPLICABLE, reason="NO_SUPPORT_HARDWARE", details=scope,
                            message="The plan places no post, post holder or mount."), *access]
    if not facts.hardware:
        return [Measurement(INSERTION, whole, MISSING_INPUT, reason="HARDWARE_DATA_NOT_AVAILABLE", details=scope,
                            message=f"The sizes of the plan's posts, holders and mounts are not available: "
                                    f"{facts.hardware_problem or 'no bound mechanical document describes them'}."),
                *access]
    tallies = [_tally(facts, i) for i in items]
    rows = [t for t in tallies if t.counted or t.open] or [_Tally(whole)]
    what = "an earlier part in the way of straight insertion"
    return [*(t.measurement(INSERTION, what, scope) for t in sorted(rows, key=lambda t: t.subject.sort_key())),
            *access]
