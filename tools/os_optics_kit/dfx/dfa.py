"""DFA (design for assembly) measurements: what the Engine found about how a Project's parts go together, from two
read-only sources.

1. **The Project** (``Selection.solids``: the Engine's optical-solid report of the lowered Project,
   ``OpticalSolidsReport.as_dict()``). The Engine checks every pair of placed optical bodies (members of compound units
   included; a body without a solid, such as a thin element without an outline, takes part in no pair) and every
   compound unit's declared envelope. Metrics per body pair (``L1+L2``, ``OBJ/D2+OBJ/L1``): shared volume
   (``OPTICAL_BODIES_OVERLAP``) and contact where light crosses from one body into the other (``OPTICAL_BODIES_TOUCH``
   ERROR); per compound unit (``OBJ``): members reaching outside its envelope (``MEMBER_OUTSIDE_ENVELOPE``) and other
   bodies inside it (``OPTICAL_BODIES_OVERLAP`` with ``other_region`` ``UNIT_ENVELOPE``). An
   ``OPTICAL_BODIES_CONTACT_UNDETERMINED`` finding (Engines that state it: tessellated facets whose chord deviation
   leaves overlap and clearance open) makes the count an interval ``[n, n + 1]``, never a 0. Within a sequence,
   ``SURFACES_INTERSECT`` on an AIR or VACUUM gap counts as overlap of its bounding faces. Findings about an
   element's own glass belong to DFM. ``min_air_gap_mm`` measures the air itself, between neighbouring lenses and
   mirrors (``air_gaps``).
2. **An assembly plan revision** (``load_plan``; ``os-optics assembly plan``): the findings **recorded** in that
   revision. They are part of the revision document the plan's digest chain and ``verify`` cover, they need no catalog
   and they are deterministic; a fresh ``plan.check`` would depend on the mechanical catalog supplied now and is what
   ``os-optics assembly plan check`` is for. The report states the basis (``findings_basis`` ``RECORDED``) and the
   Engine build that recorded them (``checked_with``). Every finding code maps to one plan metric (``PLAN_METRICS``) in
   one role: ``COUNTED`` (adds 1), ``OPEN`` (a check that was not evaluated for that subject: widens the count to an
   interval ``[n, n + open]``, so a limit of 0 is not met silently) or ``NOTE`` (an INFO finding listed in details, not
   counted). A code this module does not know is never dropped: it goes to ``plan_other_finding_count`` (ERROR and
   WARNING counted, UNKNOWN open, INFO noted).

Plan rows: per metric, one row per item (``plan:r0002/mnt-1``), item pair (``plan:r0002/brd-1+cmp-3``) or the plan as a
whole (``plan:r0002``, a plan-wide finding) that has a counted or open finding of that metric; a metric without any is
one plan row of value 0. No plan given: one ``MISSING_INPUT`` ``NO_ASSEMBLY_PLAN`` row per plan metric (subject
``plan``). A plan whose Project is not the checked Project (``PlanFacts.project_matches``, the Engine's osc1 content
hash of both documents): one ``MISSING_INPUT`` ``PLAN_PROJECT_MISMATCH`` row per metric, its findings still listed in
details (``PLAN_PROJECT_NOT_COMPARED`` when no Project was given to compare).

The Engine's severity is kept in details; the profile's policy decides a row's outcome. Pure functions apart from
``load_plan`` (reads the plan directory, writes nothing) and the Engine import it and ``project_hash`` make lazily.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from ..cad import lens_source
from ..cad.lens_model import GlassBody
from . import air_gaps, dfm
from . import surface_metrics as sm
from . import thickness as th
from .model import (
    BODY_PAIR, BOUNDED, EXACT, MISSING_INPUT, NOT_APPLICABLE, PLAN, PLAN_ITEM, UNIT, UNRESOLVED, Measurement, MetricDef, Subject,
    number_text, to_decimal,
)

FAMILY = "DFA"

#: Roles of a finding in its metric (module docstring).
COUNTED = "COUNTED"
OPEN = "OPEN"
NOTE = "NOTE"

#: How the plan's findings are used: the revision's recorded check (module docstring).
FINDINGS_BASIS = "RECORDED"

# --------------------------------------------------------------------------------------------- the Project's bodies

#: Engine optical-solid codes (``os_optics.optical_solids``).
OVERLAP = "OPTICAL_BODIES_OVERLAP"
TOUCH = "OPTICAL_BODIES_TOUCH"
OUTSIDE_ENVELOPE = "MEMBER_OUTSIDE_ENVELOPE"
UNDETERMINED = "OPTICAL_BODIES_CONTACT_UNDETERMINED"
UNIT_ENVELOPE = "UNIT_ENVELOPE"
#: Element findings. SURFACES_INTERSECT on an internal AIR or VACUUM gap is an assembly finding.
ELEMENT_CODES = frozenset({"SAG_DOMAIN_INSIDE_OUTLINE", "SURFACES_INTERSECT", "KNIFE_EDGE", "EDGE_THICKNESS_IMPLAUSIBLE",
                           "EDGE_FAR_BEYOND_CLEAR_APERTURE", "MEDIUM_BOUNDARY_INCONSISTENT"})

_COUNT = ("count", "the number of the Engine's findings of the listed codes on the subject; 0 when the Engine checked "
                   "the subject and reported none")
_INTERVAL = ("interval", "BOUNDED [n, n + k] when k findings leave the count open (a contact the Engine could not decide, "
                         "a finding code this checker does not know)")

PAIR_OVERLAP = "optical_body_overlap_count"
PAIR_LIGHT_CONTACT = "light_path_contact_count"
UNIT_OUTSIDE = "unit_member_outside_envelope_count"
UNIT_INTRUSION = "unit_envelope_intrusion_count"

SOLID_METRICS: tuple[MetricDef, ...] = (
    MetricDef(
        PAIR_OVERLAP, FAMILY, BODY_PAIR, "count", "Optical bodies sharing volume",
        "Number of OPTICAL_BODIES_OVERLAP findings between placed optical bodies, or SURFACES_INTERSECT errors "
        "on the two faces of an internal AIR or VACUUM gap (the Engine's tolerance is 1e-6 mm). "
        "An OPTICAL_BODIES_CONTACT_UNDETERMINED WARNING (the "
        "bodies may overlap within the chord deviation of tessellated facets) and an unknown finding code naming the "
        "pair make the count BOUNDED [n, n + 1]. Pairs including a body the Engine has no solid for are "
        "NOT_APPLICABLE.",
        (), (_COUNT, _INTERVAL, ("pairs", "placed body pairs and reported internal AIR or VACUUM gaps"))),
    MetricDef(
        PAIR_LIGHT_CONTACT, FAMILY, BODY_PAIR, "count", "Contact on the light path",
        "Number of OPTICAL_BODIES_TOUCH ERROR findings between two placed optical bodies: they meet where light "
        "crosses from one into the other (traced surfaces of both inside their clear apertures) with no air gap, which "
        "the trace cannot pass. A contact elsewhere (rims, stop plates; the Engine's INFO) is listed in details, not "
        "counted.",
        (), (_COUNT, ("pairs", "every pair of placed bodies, members of compound units included"))),
    MetricDef(
        UNIT_OUTSIDE, FAMILY, UNIT, "count", "Unit members outside the unit envelope",
        "Number of MEMBER_OUTSIDE_ENVELOPE findings of a compound unit: a member body reaching outside the unit's "
        "declared envelope by more than the Engine's tolerance (largest distance found by sampling and refinement). "
        "An OPTICAL_BODIES_CONTACT_UNDETERMINED WARNING on the unit's own member makes it BOUNDED [n, n + 1]. A unit "
        "without a declared envelope has nothing to check and counts 0.",
        (), (_COUNT, _INTERVAL)),
    MetricDef(
        UNIT_INTRUSION, FAMILY, UNIT, "count", "Other bodies inside a unit envelope",
        "Number of OPTICAL_BODIES_OVERLAP findings with other_region UNIT_ENVELOPE naming the compound unit: another "
        "component's optical body lies inside the unit's declared envelope (the whole-unit boundary only its members "
        "may occupy; touching it is allowed). An OPTICAL_BODIES_CONTACT_UNDETERMINED WARNING against the envelope makes "
        "it BOUNDED [n, n + 1]. A unit without a declared envelope has nothing to check and counts 0.",
        (), (_COUNT, _INTERVAL)),
)

AIR_GAP = "min_air_gap_mm"
AIR_GAP_DEF = MetricDef(
    AIR_GAP, FAMILY, BODY_PAIR, "mm", "Smallest air gap",
    "Smallest air gap between two neighbouring optics (a singlet, a cemented group or a mirror), within a sequence, a "
    "compound unit or between components. Coaxial faces: the smallest axial distance over the outline both share, flat "
    "annuli beyond own edges included; negative where the surfaces cross. Certified as the glass thickness is: EXACT "
    "when the certified lower bound meets the attained value to rounding level, else BOUNDED (NOT_TIGHT). Other "
    "placements (tilted, decentred, side by side, unlike outlines, differing arrays): the shortest distance between the "
    "whole bodies in space, BOUNDED between a lower bound and an attained distance (about 1e-6 mm apart); at most 0 "
    "when they share volume.", (), (("location", "r_mm, or x_mm/y_mm, from the first body's axis; else the surface at each end"),))

# --------------------------------------------------------------------------------------------- the plan's findings


@dataclass(frozen=True)
class PlanMetric:
    """One plan metric: the finding codes it counts, those that leave it open (a check not evaluated for the subject)
    and those it lists only (INFO). ``INTERFACE_MISMATCH`` is split by its ``details.rule`` (``INTERFACE_RULES``)."""

    metric_id: str
    title: str
    topic: str
    summary: str
    counted: tuple[str, ...]
    open: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


#: ``INTERFACE_MISMATCH`` ``details.rule`` -> (metric, role); any other rule (a future one) is a counted fit mismatch.
INTERFACE_RULES: dict[str, tuple[str, str]] = {
    "CLEAR_APERTURE": ("plan_beam_clearance_count", COUNTED),
    "THICKNESS_RANGE_UNKNOWN": ("plan_interface_mismatch_count", OPEN),
}

PLAN_METRICS: tuple[PlanMetric, ...] = (
    PlanMetric("plan_interface_mismatch_count", "Plan interface (fit) mismatches", "interface fit",
               "two parts that do not fit each other at their interface: INTERFACE_MISMATCH with details.rule SHAPE, "
               "SIZE, THICKNESS_RANGE, TRANSMISSIVE, THREAD, POST_DIAMETER, BOARD_THREAD (or any rule other than "
               "CLEAR_APERTURE and THICKNESS_RANGE_UNKNOWN), a post inserted outside its holder's range, a height chain "
               "that does not add up",
               ("INTERFACE_MISMATCH", "INSERTION_OUT_OF_RANGE", "HEIGHT_CLOSURE_MISMATCH"),
               ("INTERFACE_MISMATCH rule THICKNESS_RANGE_UNKNOWN", "LENS_SEAT_PREVIEW_ASSUMPTION",
                "CUBE_SEAT_PREVIEW_ASSUMPTION", "ROTATION_SEAT_PREVIEW_ASSUMPTION")),
    PlanMetric("plan_beam_clearance_count", "Plan clear-aperture and beam clipping",
               "clear aperture or beam clipping",
               "hardware in the beam: a bore or part blocking or clipping the beam to or from an optic, an interface "
               "whose clear aperture is too small, the nominal beam centre line passing through a part",
               ("BEAM_CLEARANCE", "BEAM_CLIPPED_AT_INCIDENCE", "INTERFACE_MISMATCH rule CLEAR_APERTURE",
                "BEAM_AXIS_OBSTRUCTED"),
               ("BEAM_AXIS_NOT_EVALUATED", "DECLARED_OPTIC_BEAM_PATH_UNDEFINED")),
    PlanMetric("plan_oblique_clearance_unverified_count", "Plan oblique beam clearance not verified",
               "unverified oblique beam clearance",
               "a beam clearance through a mount that rests on assumed bore facts",
               ("OBLIQUE_CLEARANCE_UNVERIFIED",)),
    PlanMetric("plan_collision_count", "Plan part collisions", "part collisions",
               "parts whose geometry interpenetrates: supports colliding, part interference and minor overlap, a part "
               "and its support overlapping outside their interface allowance, a part intruding into space reserved "
               "for a customer component",
               ("SUPPORTS_COLLIDE", "PART_INTERFERENCE", "MINOR_OVERLAP", "RESERVED_SPACE_INTRUSION",
                "ENGAGEMENT_EXCEEDS_INTERFACE", "ENGAGEMENT_MINOR_OVERLAP"),
               ("PAIR_NOT_EVALUATED", "ENGAGEMENT_NOT_BOUNDED", "ENGAGEMENT_NOT_EVALUATED", "LAYOUT_NOT_EVALUATED",
                "GEOMETRY_BUDGET_EXCEEDED")),
    PlanMetric("plan_support_count", "Plan support, attachment and fixing", "support, attachment or fixing",
               "an optic no hardware can hold or bring to height, mates and supports that do not meet, a holder "
               "without a valid fixing hole",
               ("UNSUPPORTED_OPTIC_ORIENTATION", "HEIGHT_NOT_REACHABLE", "NO_COMMON_BEAM_HEIGHT", "OPTIC_TILT_NOT_SUPPORTED",
                "NO_FIXING_HOLE", "FIXATION_HOLE_INVALID", "FIXATION_HOLE_NOT_UNDER_PART", "MATE_MISALIGNED",
                "MATE_SEPARATED", "SUPPORT_GEOMETRY_SEPARATED"),
               ("ATTACHMENT_NOT_EVALUATED", "FIXATION_NOT_EVALUATED")),
    PlanMetric("plan_adjustment_count", "Plan adjustments not delivered", "undelivered adjustments",
               "a retained degree of freedom the hardware does not deliver, a move outside a declared adjustment range",
               ("DOF_NOT_DELIVERED", "RANGE_EXCEEDED"), (), ("DOF_MANUAL_FALLBACK",)),
    PlanMetric("plan_board_placement_count", "Plan board placement", "board placement",
               "the layout or a part outside, overhanging, below or above what the breadboard and its hardware hold",
               ("BOARD_TOO_SMALL", "PART_OUTSIDE_BREADBOARD", "PART_OVERHANGS_BREADBOARD", "PLACEMENT_BELOW_BOARD",
                "PLACEMENT_OUTSIDE_BOARD", "PLACEMENT_ABOVE_HEIGHT_RANGE"),
               ("CONTAINMENT_NOT_EVALUATED",), ("CUSTOMER_SUPPLIED_COMPONENT", "OPTICAL_AXIS_VERTICAL")),
    PlanMetric("plan_unmounted_optic_count", "Plan optics without a mount", "optics without a mount",
               "an optic placed without a mount: no compatible mount found, or supplied unmounted for you to mount",
               ("MOUNT_NOT_FOUND", "OPENSCI_SUPPLIED_UNMOUNTED")),
    PlanMetric("plan_missing_data_count", "Plan mechanical data missing", "missing mechanical data",
               "a fact a check needs that is not recorded, an identity the bound catalogs do not hold, part geometry "
               "that cannot be read or holds no closed volume",
               ("MISSING_MECHANICAL_DATA", "IDENTITY_NOT_IN_CATALOG", "GEOMETRY_UNREADABLE", "GEOMETRY_NOT_CLOSED",
                "GEOMETRY_DEGENERATE")),
    PlanMetric("plan_other_finding_count", "Other plan findings", "other plan matters",
               "plan consistency and supply: the plan and its Project disagreeing, stale optics results, an unselected "
               "configuration, a changed catalog binding, unsupplied items, invalid poses; and every finding code this "
               "checker does not know (ERROR and WARNING counted, UNKNOWN open, INFO listed)",
               ("PLAN_PROJECT_MISMATCH", "OPTICS_RESULTS_STALE", "CONFIGURATION_NOT_SELECTED", "CATALOG_BINDING_CHANGED",
                "UNRESOLVED_SUPPLY", "NON_FINITE_POSE", "NON_UNIT_QUATERNION"),
               ("SEARCH_BUDGET_EXHAUSTED",), ("DERIVE_FELL_BACK", "FASTENING_VARIES")),
)
OTHER_METRIC = "plan_other_finding_count"


def _code_table() -> dict[str, tuple[str, str]]:
    table: dict[str, tuple[str, str]] = {}
    for metric in PLAN_METRICS:
        for role, codes in ((COUNTED, metric.counted), (OPEN, metric.open), (NOTE, metric.notes)):
            for code in codes:
                if " " not in code:  # (the INTERFACE_MISMATCH rule entries are INTERFACE_RULES)
                    assert code not in table, code
                    table[code] = (metric.metric_id, role)
    return table


#: Finding code -> (plan metric, role).
PLAN_CODES: dict[str, tuple[str, str]] = _code_table()


def _plan_definition(metric: PlanMetric) -> str:
    text = (f"Number of the findings recorded in the assembly plan revision (os-optics assembly plan) on the subject "
            f"that concern {metric.summary}. Counted codes: {', '.join(metric.counted)}.")
    if metric.open:
        text += (f" Codes saying a check was not evaluated for the subject leave the count open, BOUNDED [n, n + k]: "
                 f"{', '.join(metric.open)}.")
    if metric.notes:
        text += f" Listed in details, not counted (INFO): {', '.join(metric.notes)}."
    return text + (" Subjects: an item or item pair of the plan with such a finding, the plan revision for a plan-wide "
                   "finding; one plan row of 0 when the revision records none.")


PLAN_METRIC_DEFS: tuple[MetricDef, ...] = tuple(
    MetricDef(m.metric_id, FAMILY, PLAN_ITEM, "count", m.title, _plan_definition(m), (),
              (("source", "the revision's recorded findings (findings_basis RECORDED; details.checked_with)"),
               ("severity", "the Engine's finding severity is kept in details; the profile policy decides")))
    for m in PLAN_METRICS)

#: Every ERROR finding of the plan, whatever its code: the category metrics above keep the Engine's severities only in
#: details, so this metric lets a profile hold the Engine's own errors to a hard limit.
PLAN_ERROR_METRIC = "plan_error_finding_count"
PLAN_ERROR_DEF = MetricDef(
    PLAN_ERROR_METRIC, FAMILY, PLAN_ITEM, "count", "Plan findings of severity ERROR",
    "Number of the findings recorded in the assembly plan revision on the subject whose Engine severity is ERROR, "
    "of any code (known to this checker or not; the category metrics count them too). Subjects: an item or item pair "
    "with such a finding, the plan revision for a plan-wide one; one plan row of 0 when the revision records none.",
    (), (("source", "the revision's recorded findings (findings_basis RECORDED; details.checked_with)"),
         ("severity", "only severity ERROR counts; WARNING, UNKNOWN and INFO findings are in the category metrics")))

METRICS: tuple[MetricDef, ...] = SOLID_METRICS + (AIR_GAP_DEF,) + PLAN_METRIC_DEFS + (PLAN_ERROR_DEF,)


# --------------------------------------------------------------------------------------------- plan facts

@dataclass(frozen=True)
class PlanFacts:
    """One revision of an assembly plan directory, read by ``load_plan``: its identity, bindings, recorded check and
    items, the ``hardware`` its items name (``sku`` -> the identity's payload in the mechanical documents the plan
    binds; ``hardware_problem`` when a document is not on this device), the Project it binds (``project_document``, the
    Engine's payload) and how that Project compares with the Project the DFX checks (``source_project_hash``,
    ``project_matches``: ``None`` until compared)."""

    name: str
    plan_id: str
    revision: int
    head: int
    content_digest: str
    project_hash: str
    design_intent: str
    optical_catalog_version: str
    mechanical: tuple[dict[str, str], ...]
    optics_run: dict[str, str] | None
    checked_with: dict[str, str]
    state: str
    counts: dict[str, int]
    findings: tuple[dict[str, Any], ...]
    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    hardware: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)
    hardware_problem: str | None = None
    project_document: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    source_project_hash: str | None = None
    project_matches: bool | None = None
    findings_basis: str = FINDINGS_BASIS

    @property
    def subject_id(self) -> str:
        """``plan:r0003``: the revision's subject id and the prefix of its items'."""

        return f"plan:r{self.revision:04d}"

    def compared_with(self, document: Mapping[str, Any] | None) -> PlanFacts:
        """These facts with the checked Project ``document`` compared (its Engine content hash against the plan's)."""

        if document is None:
            return replace(self, source_project_hash=None, project_matches=None)
        source = project_hash(document)
        return replace(self, source_project_hash=source, project_matches=source == self.project_hash)

    def as_dict(self) -> dict[str, Any]:
        """The JSON-safe record of the report's ``inputs.plan`` (no Project document, no finding list: the rows carry
        the findings)."""

        codes: dict[str, int] = {}
        for finding in self.findings:
            codes[str(finding.get("code"))] = codes.get(str(finding.get("code")), 0) + 1
        return {
            "name": self.name, "plan_id": self.plan_id, "revision": self.revision, "head": self.head,
            "subject_id": self.subject_id, "content_digest": self.content_digest,
            "project_hash": self.project_hash, "source_project_hash": self.source_project_hash,
            "project_matches": self.project_matches, "design_intent": self.design_intent,
            "optical_catalog_version": self.optical_catalog_version, "mechanical": [dict(m) for m in self.mechanical],
            "optics_run": None if self.optics_run is None else dict(self.optics_run),
            "checked_with": dict(self.checked_with), "state": self.state, "counts": dict(self.counts),
            "findings_basis": self.findings_basis, "finding_codes": dict(sorted(codes.items())),
            "items": len(self.items)}


def project_hash(document: Mapping[str, Any]) -> str | None:
    """The Engine's osc1 content hash of a Project document (``ProjectDocumentV2.content_hash``), the hash an assembly
    plan binds its Project by; ``None`` when the document is not a valid Project."""

    from os_optics.project_document import parse_project_document

    try:
        return str(parse_project_document(dict(document)).content_hash())
    except (ValueError, TypeError):  # (pydantic.ValidationError is a ValueError)
        return None


def load_plan(plan_dir: str | Path, revision: int | None = None, *,
              project: Mapping[str, Any] | None = None) -> PlanFacts:
    """Revision ``revision`` (default: the head) of the assembly plan directory ``plan_dir``, read only (nothing is
    written; the directory is verified first, as ``os-optics assembly plan show`` does). ``project``: the Project
    document the DFX checks (as read, before a configuration is applied), compared with the revision's Project; without
    it ``project_matches`` stays ``None`` and the plan rows say so (``PLAN_PROJECT_NOT_COMPARED``).

    Refusals (``WorkflowError``): ``PLAN_UNREADABLE`` (no plan directory), ``PLAN_INVALID`` (the directory does not
    verify; ``problems``), ``PLAN_REVISION_UNKNOWN`` (no such revision; ``head``), ``BAD_ARGUMENT`` (a revision that is
    not a positive integer)."""

    from os_optics.assembly_plan import AssemblyPlanError
    from os_optics.assembly_plan.directory import PlanDirectory

    path = Path(plan_dir)
    name = path.name
    if revision is not None and (isinstance(revision, bool) or not isinstance(revision, int) or revision < 1):
        raise wc.WorkflowError("BAD_ARGUMENT", f"a plan revision is a positive integer, not {revision!r}")
    directory = PlanDirectory.at(path)
    if not path.is_dir() or not directory.is_plan():
        raise wc.WorkflowError("PLAN_UNREADABLE", f"{name}: not an assembly plan directory (no history.jsonl); give the "
                               "directory os-optics assembly plan derive wrote", plan=name)
    try:
        problems = directory.verify()
        if problems:
            raise wc.WorkflowError("PLAN_INVALID", f"the plan directory {name} is inconsistent (os-optics assembly plan "
                                   "show lists the same problems)", plan=name, problems=list(problems)[:20])
        head = directory.head_number()
        if revision is not None and revision > head:
            raise wc.WorkflowError("PLAN_REVISION_UNKNOWN", f"the plan {name} has revisions 1 to {head}, not {revision}",
                                   plan=name, head=head, revision=revision)
        target = directory.revision(revision)
        document = directory.project(target.bindings.project.project_hash.digest)
    except AssemblyPlanError as exc:
        raise wc.WorkflowError("PLAN_INVALID", f"the plan directory {name} cannot be read: {exc.message}", plan=name,
                               problems=list(getattr(exc, "problems", []) or [])[:20]) from None
    bindings = target.bindings
    items = {item.item_id: {"role": _value(item.role), "design_instance_id": item.design_instance_id,
                            "identity": _value(item.identity.kind), "sku": item.identity.opensci_sku,
                            **_placement(item.placement),
                            **({} if item.envelope is None else {"envelope": item.envelope.model_dump(mode="json")})}
             for item in target.items}
    hardware, hardware_problem = _hardware(directory, target)
    run = bindings.optics_run
    facts = PlanFacts(
        name=name, plan_id=target.plan_id, revision=target.revision, head=head, content_digest=target.content_digest,
        project_hash=bindings.project.project_hash.digest, design_intent=_value(bindings.project.design_intent),
        optical_catalog_version=bindings.optical_catalog.catalog_version,
        mechanical=tuple({"publisher": _value(b.publisher), "mechanical_version": b.mechanical_version,
                          "sha256": b.sha256} for b in bindings.mechanical),
        optics_run=None if run is None else {"local_validation_hash": run.local_validation_hash.digest,
                                             "project_hash": run.project_hash.digest},
        checked_with=target.checked_with.model_dump(mode="json"), state=_value(target.status.state),
        counts=target.status.counts.model_dump(mode="json"),
        findings=tuple(f.model_dump(mode="json", by_alias=True, exclude_none=True) for f in target.findings),
        items=items, hardware=hardware, hardware_problem=hardware_problem, project_document=document.payload())
    return facts.compared_with(project) if project is not None else facts


def _value(item: Any) -> str:
    return str(getattr(item, "value", item))


def _placement(placement: Any) -> dict[str, Any]:
    """Where and when the drawing places an item: its lab pose, its number in the assembly order and its carrier."""

    if placement is None:
        return {}
    pose, support = placement.pose_in_lab, placement.support
    return {"order": placement.assembly_order, "position_mm": pose.position_mm, "quaternion_wxyz": pose.quaternion_wxyz,
            "support": None if support is None else support.parent_item_id}


def _hardware(directory: Any, revision: Any) -> tuple[dict[str, dict[str, Any]], str | None]:
    """The identities of the mechanical documents the revision binds, by SKU, and why some are missing. The documents
    are the ones on this device and the plan's own copies; one with another hash than the plan binds is not read."""

    from os_optics.assembly_plan.mechanical.model import MechanicalCatalogError
    from os_optics.catalog.mechanical import resolve_sources

    bound = {b.sha256 for b in revision.bindings.mechanical}
    try:
        documents = resolve_sources(plan_binding=directory.mechanical_binding(revision)).documents
    except MechanicalCatalogError as exc:
        return {}, exc.message
    found = [d for d in documents if d.sha256 in bound]
    problem = None if len(found) == len(bound) else "a mechanical document the plan binds is not on this device"
    return {i.opensci_sku: i.payload() for d in found for i in d.document.identities}, problem


# --------------------------------------------------------------------------------------------- shared helpers

@dataclass
class _Tally:
    """The findings of one (metric, subject): counted, open and listed."""

    subject: Subject
    counted: list[dict[str, Any]] = field(default_factory=list)
    open: list[dict[str, Any]] = field(default_factory=list)
    notes: list[dict[str, Any]] = field(default_factory=list)
    unmapped: bool = False

    def add(self, role: str, entry: dict[str, Any]) -> None:
        {COUNTED: self.counted, OPEN: self.open, NOTE: self.notes}[role].append({**entry, "role": role})

    def findings(self) -> list[dict[str, Any]]:
        return self.counted + self.open + self.notes

    def measurement(self, metric_id: str, what: str, details: Mapping[str, Any] | None = None) -> Measurement:
        """The count of this tally: EXACT n, or BOUNDED [n, n + open] when some findings leave it open."""

        n, k = len(self.counted), len(self.open)
        extra = {**(details or {}), "findings": self.findings()}
        location = _location(self.counted + self.open)
        name = self.subject.label or self.subject.subject_id
        if k:
            reason = "UNMAPPED_ENGINE_FINDING" if self.unmapped else _open_reason(self.open)
            return Measurement(metric_id, self.subject, BOUNDED, value=Decimal(n), lower=Decimal(n), upper=Decimal(n + k),
                               reason=reason, location=location, details=extra,
                               message=f"{name}: {n} finding(s) of {what}, {k} more not determined "
                                       f"({', '.join(sorted({str(f['code']) for f in self.open}))}).")
        if n:
            codes = ", ".join(sorted({str(f["code"]) for f in self.counted}))
            return Measurement(metric_id, self.subject, EXACT, value=Decimal(n), location=location, details=extra,
                               message=f"{name}: {n} finding(s) of {what} ({codes}).")
        return Measurement(metric_id, self.subject, EXACT, value=Decimal(0), details=extra,
                           message=f"{name}: no finding of {what}.")


def _open_reason(entries: Sequence[Mapping[str, Any]]) -> str:
    codes = {entry.get("code") for entry in entries}
    return "CONTACT_UNDETERMINED" if codes <= {UNDETERMINED} else "CHECK_NOT_EVALUATED"


def _location(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Where the one finding of a row is (``position_mm`` as decimal texts), empty for several or none."""

    if len(entries) != 1:
        return {}
    position = entries[0].get("position_mm")
    if not isinstance(position, (list, tuple)) or not all(isinstance(v, (int, float)) for v in position):
        return {}
    return {"position_mm": [number_text(to_decimal(round(float(v), 6))) for v in position]}


# --------------------------------------------------------------------------------------------- solids measurements

def pose_outcome(outcomes: Sequence[str]) -> str:
    """An unresolved geometry never clears a pose. A witnessed failure takes priority."""

    if "FAIL" in outcomes:
        return "FAIL"
    return "PASS" if outcomes and all(value == "PASS" for value in outcomes) else "UNKNOWN"


def clearance_outcome(facts: Mapping[str, Any]) -> str:
    """Strict clearance. Only a nonpositive attained distance proves failure, never a loose lower bound."""

    if facts.get("value_mm") is not None and facts["value_mm"] <= 0:
        return "FAIL"
    if facts.get("lower_mm") is not None and facts["lower_mm"] > 0:
        return "PASS"
    return "UNKNOWN"


def body_id(instance_id: Any, member_id: Any = None) -> str:
    """``L1`` for a component's body, ``OBJ/D2`` for member ``D2`` of the compound unit ``OBJ``."""

    return str(instance_id) if member_id is None else f"{instance_id}/{member_id}"


def pair_id(a: str, b: str) -> str:
    """``A+B`` with the two body ids sorted."""

    return "+".join(sorted((a, b)))


def _pair_subject(a: str, b: str) -> Subject:
    return Subject(BODY_PAIR, pair_id(a, b), label=" and ".join(sorted((a, b))))


def _issue_entry(issue: Mapping[str, Any]) -> dict[str, Any]:
    keys = ("code", "severity", "message", "instance_id", "member_id", "surface_id", "other_instance_id",
            "other_member_id", "other_surface_id", "other_region", "position_mm", "value_mm", "limit_mm", "zone",
            "reason")
    return {key: issue[key] for key in keys if issue.get(key) is not None}


def _pairs_known(bodies: Sequence[str], pairs_checked: int, named: set[str]) -> tuple[str, set[str]]:
    """Which pairs the Engine checked, from its report (it states the number of checked pairs, not which): ``("ALL",
    _)`` every pair; ``("WITHIN", S)`` exactly the pairs of bodies in ``S`` (the others include a body without a
    solid); ``("UNKNOWN", S)`` the pairs within ``S`` were checked (a finding names them), the rest cannot be told."""

    n = len(bodies)
    if pairs_checked >= n * (n - 1) // 2:
        return "ALL", set(bodies)
    if pairs_checked == 0:
        return "WITHIN", set()
    m = (1 + math.isqrt(1 + 8 * pairs_checked)) // 2
    if m * (m - 1) // 2 == pairs_checked and len(named) == m:
        return "WITHIN", set(named)
    return "UNKNOWN", set(named)


def solid_measurements(report: Mapping[str, Any] | None) -> list[Measurement]:
    """The body-pair and unit-envelope measurements of an optical-solid report (``Selection.solids``); a placeholder
    per metric when there is no report, no pair or no compound unit."""

    if report is None:
        return [Measurement(m.metric_id, Subject(m.subject, "project", label="the Project's optical bodies"),
                            MISSING_INPUT, reason="NO_SOLID_REPORT",
                            message="The Engine stated no optical-solid report for the Project.")
                for m in SOLID_METRICS]
    bodies: list[str] = []
    units: list[str] = []
    for element in report.get("elements") or []:
        body = body_id(element.get("instance_id"), element.get("member_id"))
        if body not in bodies:
            bodies.append(body)
        if element.get("member_id") is not None and str(element.get("instance_id")) not in units:
            units.append(str(element.get("instance_id")))
    # An internal gap has one instance ID. Keep it out of the Engine's placed-body pair count.
    internal = {}
    for key, gap in lens_source.solid_gaps(report).items():
        if gap.get("medium") in lens_source.NON_GLASS_MEDIA:
            instance, member, front, back = key
            name = body_id(instance, member)
            internal[key] = _Tally(_pair_subject(f"{name}/{front}", f"{name}/{back}")), gap
    pairs: dict[str, dict[str, _Tally]] = {PAIR_OVERLAP: {}, PAIR_LIGHT_CONTACT: {}}
    unit_tallies: dict[str, dict[str, _Tally]] = {UNIT_OUTSIDE: {}, UNIT_INTRUSION: {}}
    named: set[str] = set()

    def pair_tally(metric_id: str, a: str, b: str) -> _Tally:
        key = pair_id(a, b)
        tally = pairs[metric_id].get(key)
        if tally is None:
            tally = pairs[metric_id][key] = _Tally(_pair_subject(a, b))
        return tally

    def unit_tally(metric_id: str, unit: str) -> _Tally:
        if unit not in units:
            units.append(unit)
        tally = unit_tallies[metric_id].get(unit)
        if tally is None:
            tally = unit_tallies[metric_id][unit] = _Tally(Subject(UNIT, unit, label=f"compound unit {unit}"))
        return tally

    for issue in report.get("issues") or []:
        code, severity = issue.get("code"), issue.get("severity")
        entry = _issue_entry(issue)
        own = body_id(issue.get("instance_id"), issue.get("member_id"))
        if issue.get("other_region") == UNIT_ENVELOPE or code == OUTSIDE_ENVELOPE:
            if issue.get("other_instance_id") is not None:  # another body inside the unit's envelope
                named.add(own)
                tally = unit_tally(UNIT_INTRUSION, str(issue["other_instance_id"]))
                known = code == OVERLAP
            else:  # the unit's own member outside its envelope
                tally = unit_tally(UNIT_OUTSIDE, str(issue.get("instance_id")))
                known = code == OUTSIDE_ENVELOPE
            role = COUNTED if known else (NOTE if severity == "INFO" else OPEN)
            tally.unmapped |= not known and code != UNDETERMINED and role == OPEN
            tally.add(role, entry)
            continue
        if issue.get("other_instance_id") is None:
            if code == "SURFACES_INTERSECT" and severity == "ERROR":
                key = (str(issue.get("instance_id")), issue.get("member_id"),
                       str(issue.get("surface_id")), str(issue.get("other_surface_id")))
                if key in internal:
                    internal[key][0].add(COUNTED, dict(issue))
            continue
        other = body_id(issue["other_instance_id"], issue.get("other_member_id"))
        named.update((own, other))
        for body in (own, other):
            if body not in bodies:
                bodies.append(body)
        if code == TOUCH:
            pair_tally(PAIR_LIGHT_CONTACT, own, other).add(COUNTED if severity == "ERROR" else NOTE, entry)
        elif code == OVERLAP:
            pair_tally(PAIR_OVERLAP, own, other).add(COUNTED, entry)
        else:  # undetermined (WARNING: may overlap; INFO: cannot overlap) or a code this checker does not know
            role = NOTE if severity == "INFO" else OPEN
            # the Engine does not decide light-path contact for a pair it left undetermined: both counts stay open
            for metric_id in (PAIR_OVERLAP, PAIR_LIGHT_CONTACT):
                tally = pair_tally(metric_id, own, other)
                tally.unmapped |= code != UNDETERMINED and role == OPEN
                tally.add(role, entry)

    out = [tally.measurement(PAIR_OVERLAP, "an internal gap crossing", {"engine_gap": gap})
           for tally, gap in internal.values()]
    pairs_checked = int(report.get("pairs_checked") or 0)
    scope, within = _pairs_known(bodies, pairs_checked, named)
    solid = {"pairs_checked": pairs_checked, "bodies": len(bodies)}
    for metric_id, what in ((PAIR_OVERLAP, "shared volume"), (PAIR_LIGHT_CONTACT, "contact on the light path")):
        if len(bodies) < 2:
            if metric_id == PAIR_OVERLAP and internal:
                continue
            out.append(Measurement(metric_id, Subject(BODY_PAIR, "project", label="the Project's optical bodies"),
                                   NOT_APPLICABLE, reason="NO_BODY_PAIR",
                                   message="The Project has fewer than two optical bodies: no pair to check.",
                                   details=solid))
            continue
        for i, a in enumerate(bodies):
            for b in bodies[i + 1:]:
                found = pairs[metric_id].get(pair_id(a, b))
                if found is None and scope != "ALL" and not (a in within and b in within):
                    out.append(_unchecked(metric_id, a, b, scope, solid))
                    continue
                out.append((found or _Tally(_pair_subject(a, b))).measurement(metric_id, what))
    for metric_id, what in ((UNIT_OUTSIDE, "a member outside the envelope"),
                            (UNIT_INTRUSION, "another body inside the envelope")):
        if not units:
            out.append(Measurement(metric_id, Subject(UNIT, "project", label="the Project's compound units"),
                                   NOT_APPLICABLE, reason="NO_COMPOUND_UNIT",
                                   message="The Project has no compound unit: no envelope to check."))
            continue
        for unit in units:
            tally = unit_tallies[metric_id].get(unit) or _Tally(Subject(UNIT, unit, label=f"compound unit {unit}"))
            out.append(tally.measurement(metric_id, what))
    return out


def _unchecked(metric_id: str, a: str, b: str, scope: str, solid: Mapping[str, Any]) -> Measurement:
    subject = _pair_subject(a, b)
    if scope == "WITHIN":
        return Measurement(metric_id, subject, NOT_APPLICABLE, reason="NO_OPTICAL_SOLID", details=dict(solid),
                           message=f"{subject.label}: the Engine has no solid for one of the two bodies, so the pair "
                                   "is not checked.")
    return Measurement(metric_id, subject, MISSING_INPUT, reason="PAIR_CHECK_NOT_IDENTIFIED", details=dict(solid),
                       message=f"{subject.label}: the Engine's report states how many pairs it checked, not which, and "
                               "names no finding on this one.")


# --------------------------------------------------------------------------------------------- plan measurements

def classify(finding: Mapping[str, Any]) -> tuple[str, str]:
    """``(metric_id, role)`` of one recorded plan finding (module docstring)."""

    code = str(finding.get("code"))
    if code == "INTERFACE_MISMATCH":
        rule = (finding.get("details") or {}).get("rule")
        return INTERFACE_RULES.get(str(rule), ("plan_interface_mismatch_count", COUNTED))
    known = PLAN_CODES.get(code)
    if known is not None:
        return known
    severity = finding.get("severity")
    return OTHER_METRIC, NOTE if severity == "INFO" else OPEN if severity == "UNKNOWN" else COUNTED


def _finding_entry(finding: Mapping[str, Any]) -> dict[str, Any]:
    keys = ("finding_id", "code", "severity", "item_ids", "interface", "check", "basis", "missing_data", "source",
            "details")
    return {key: finding[key] for key in keys if finding.get(key) not in (None, [], ())}


def _plan_subject(facts: PlanFacts, item_ids: Sequence[str]) -> Subject:
    prefix = facts.subject_id
    if not item_ids:
        return Subject(PLAN, prefix, label=f"plan {facts.plan_id} revision {facts.revision}")
    labels = []
    for item_id in item_ids:
        item = facts.items.get(item_id) or {}
        what = " ".join(str(v) for v in (item.get("role"), item.get("sku") or item.get("design_instance_id")) if v)
        labels.append(f"{item_id} ({what})" if what else item_id)
    instances = [str((facts.items.get(i) or {}).get("design_instance_id")) for i in item_ids
                 if (facts.items.get(i) or {}).get("design_instance_id")]
    return Subject(PLAN_ITEM, f"{prefix}/{'+'.join(item_ids)}", element_id=instances[0] if len(instances) == 1 else None,
                   label=" and ".join(labels))


def no_plan(metric_id: str) -> Measurement:
    return Measurement(metric_id, Subject(PLAN, "plan", label="no assembly plan"), MISSING_INPUT,
                       reason="NO_ASSEMBLY_PLAN", message="No assembly plan was given (--plan PLAN_DIR, or an assembly "
                                                          "plan directory as the source).")


def other_design(facts: PlanFacts, configuration: str | None) -> tuple[str, str] | None:
    """``(reason, message)`` when the plan does not describe the geometry checked here."""

    name = f"The plan {facts.name} revision {facts.revision}"
    if facts.project_matches is None:
        return "PLAN_PROJECT_NOT_COMPARED", f"{name} was not compared with the checked Project."
    if facts.project_matches is False:
        return "PLAN_PROJECT_MISMATCH", (f"{name} binds another Project than the one checked: its findings do not "
                                         "describe this design.")
    if configuration is not None:
        return "PLAN_GEOMETRY_NOT_CONFIGURATION", (
            f"{name} mounts the Project's base geometry, not the configuration {configuration} checked here: its "
            "findings do not describe this geometry.")
    return None


def plan_measurements(facts: PlanFacts | None, *, configuration: str | None = None) -> list[Measurement]:
    """The plan metric measurements of one plan revision (``load_plan``), or one ``NO_ASSEMBLY_PLAN`` placeholder per
    plan metric when there is none. ``configuration``: the Project configuration the DFX checks (a plan mounts the
    Project's base geometry), noted in details."""

    metric_ids = [m.metric_id for m in PLAN_METRICS] + [PLAN_ERROR_METRIC]
    if facts is None:
        return [no_plan(metric_id) for metric_id in metric_ids]
    base: dict[str, Any] = {"plan_id": facts.plan_id, "revision": facts.revision, "findings_basis": facts.findings_basis,
                            "checked_with": dict(facts.checked_with)}
    if configuration is not None:
        base.update(configuration=configuration, plan_geometry="BASE")
    tallies: dict[str, dict[tuple[str, ...], _Tally]] = {metric_id: {} for metric_id in metric_ids}
    for finding in facts.findings:
        metric_id, role = classify(finding)
        items = tuple(str(i) for i in finding.get("item_ids") or ())
        if finding.get("severity") == "ERROR":
            errors = tallies[PLAN_ERROR_METRIC]
            if items not in errors:
                errors[items] = _Tally(_plan_subject(facts, items))
            errors[items].add(COUNTED, _finding_entry(finding))
        group = tallies[metric_id]
        tally = group.get(items)
        if tally is None:
            tally = group[items] = _Tally(_plan_subject(facts, items))
        tally.unmapped |= metric_id == OTHER_METRIC and str(finding.get("code")) not in PLAN_CODES and role == OPEN
        tally.add(role, _finding_entry(finding))
    whole = _plan_subject(facts, ())
    refusal = other_design(facts, configuration)
    out: list[Measurement] = []
    topics = {m.metric_id: m.topic for m in PLAN_METRICS}
    topics[PLAN_ERROR_METRIC] = "severity ERROR"
    for metric_id in metric_ids:
        group = tallies[metric_id]
        what = topics[metric_id]
        if refusal is not None:
            findings = [f for tally in group.values() for f in tally.findings()]
            out.append(Measurement(metric_id, whole, MISSING_INPUT, reason=refusal[0], message=refusal[1],
                                   details={**base, "project_hash": facts.project_hash,
                                            "source_project_hash": facts.source_project_hash, "findings": findings}))
            continue
        rows = [tally for tally in group.values() if tally.counted or tally.open]
        notes = [f for tally in group.values() if not (tally.counted or tally.open) for f in tally.notes]
        if not rows or notes:  # the revision's row: 0, listing the INFO findings no counted row carries
            out.append(_Tally(whole, notes=notes).measurement(metric_id, what, base))
        for tally in sorted(rows, key=lambda t: t.subject.sort_key()):
            out.append(tally.measurement(metric_id, what, base))
    return out


# --------------------------------------------------------------------------------------------- air gaps

def gap_measurement(gap: air_gaps.AirGap, found: Any) -> Measurement:
    """``min_air_gap_mm`` of one gap from ``air_gaps.measure``'s result."""

    subject = _pair_subject(*gap.subjects)
    if isinstance(found, th.Minimum):
        assert gap.space is not None
        return dfm.thickness_measurement(AIR_GAP, "Smallest air gap", gap.space, subject, {}, found)
    location: dict[str, Any] = {"on": "+".join(found.on)}
    details = {"points_mm": [list(point) for point in found.points]}
    if found.overlap:
        # no lower bound: how deep is not measured, and a limit of 0 must not pass
        return Measurement(AIR_GAP, subject, BOUNDED, value=Decimal(0), upper=Decimal(0), reason="BODIES_OVERLAP",
                           location=location, details=details,
                           message=f"No air gap {gap.name}: the two bodies share volume.")
    lower, upper = Decimal(repr(found.bound)), Decimal(repr(found.value))
    return Measurement(AIR_GAP, subject, BOUNDED, value=upper, lower=lower, upper=upper, reason=gap.reason,
                       location=location, details=details,
                       message=f"The shortest distance {gap.name} lies between {found.bound:.9g} and {found.value:.9g} "
                               f"mm ({gap.reason}).")


def air_gap_measurements(bodies: Sequence[GlassBody], mirrors: Sequence[GlassBody] = ()) -> list[Measurement]:
    gaps = air_gaps.between(bodies, mirrors)
    if not gaps:
        return [Measurement(AIR_GAP, Subject(BODY_PAIR, "project", label="the Project's lenses and mirrors"),
                            NOT_APPLICABLE, reason="NO_AIR_GAP",
                            message="No two lenses or mirrors of the Project are neighbours.")]
    out = []
    for gap in gaps:
        try:
            out.append(gap_measurement(gap, air_gaps.measure(gap)))
        except sm.Unsupported as exc:
            out.append(Measurement(AIR_GAP, _pair_subject(*gap.subjects), UNRESOLVED, reason=exc.code,
                                   message=exc.message))
    return out


# --------------------------------------------------------------------------------------------- entry point

def measure(selection: Any, plan_facts: PlanFacts | None = None) -> list[Measurement]:
    """Every DFA measurement: the body pairs and unit envelopes of ``selection`` (a ``lens_source.Selection``: its
    ``solids`` report), the air gaps between its ``bodies`` and the plan metrics of ``plan_facts`` (``load_plan``; ``None``: placeholders)."""

    project: Mapping[str, Any] = getattr(selection, "project", None) or {}
    return (solid_measurements(getattr(selection, "solids", None))
            + air_gap_measurements(getattr(selection, "bodies", ()), getattr(selection, "mirrors", ()))
            + plan_measurements(plan_facts, configuration=project.get("configuration")))

