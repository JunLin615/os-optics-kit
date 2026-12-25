"""Thin glass and near-contact air of one Project, as findings (``dfx geometry``; ``optimize`` runs it on the candidates
it promotes).

``check(document)`` measures every glass element's smallest wall (``thickness``) and every air gap between neighbouring
lenses and mirrors (``air_gaps``), adds what the Engine's optical-solid check reports, and names each subject that is not
plainly sound. The statuses keep apart what must not be mixed, worst first:

* ``GEOMETRY_ERROR``: surfaces cross, two bodies share volume or a profile is undefined: the body cannot exist (a wall
  or gap that is not positive, or an Engine ERROR);
* ``UNRESOLVED``: not decided: a surface the thickness search does not describe, a certified bound that does not exclude
  contact, a limit that is not decided;
* ``LIMIT_NOT_MET``: the geometry is valid and misses a limit of the given DFX profile (the row's policy is kept);
* ``WARNING``: valid, but the Engine warns (``KNIFE_EDGE``) or two bodies touch;
* ``OK``: none of these. Without a profile it says nothing about manufacture.

Numbers are millimetres. ``minimum_mm`` is attained at ``location``; ``bound_mm`` is the certified lower bound no point
falls below. An air gap also states its ``uncertainty_mm`` (their difference), whether it was ``measured`` along the
common axis or as the shortest distance in space, and ``points_mm``, its two ends in the design frame. Pure function of
the Project (and the profile): it writes nothing.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from ..cad import lens_source
from ..cad.lens_model import LensPart
from . import air_gaps, dfa, dfm
from . import evaluate as ev
from . import profile as pf
from . import surface_metrics as sm
from . import thickness as th
from .model import FAIL, MANUAL_REVIEW, NOT_EVALUATED, Measurement

GEOMETRY_ERROR = "GEOMETRY_ERROR"
UNRESOLVED = "UNRESOLVED"
LIMIT_NOT_MET = "LIMIT_NOT_MET"
WARNING = "WARNING"
OK = "OK"
#: Worst first.
STATUSES = (GEOMETRY_ERROR, UNRESOLVED, LIMIT_NOT_MET, WARNING, OK)
#: The DFX metrics whose rules apply here.
METRICS = ("min_thickness_mm", "edge_thickness_mm", dfa.AIR_GAP)
#: A gap this small (mm) is contact: the rounding of placed positions.
CONTACT_MM = 1e-9

WALL = "GLASS_WALL"
GAP = "AIR_GAP"
#: How an air gap was ``measured``.
ALONG_AXIS = "ALONG_AXIS"
SHORTEST = "SHORTEST_DISTANCE"
ENGINE = "OPTICAL_SOLIDS"


def rules(profile: pf.EffectiveProfile) -> tuple[str, ...]:
    """The enabled rules of ``profile`` that limit a wall or an air gap."""

    return tuple(sorted(str(rule["rule_id"]) for rule in profile.entries("rules")
                        if rule["metric"] in METRICS and rule.get("enabled", True)))


class _Entry:
    """One subject's record while its status can still get worse. ``ends``: its faces as (body id, surface id)."""

    def __init__(self, check: str, subject: str, elements: list[str], surfaces: list[str],
                 ends: Iterable[tuple[str, str | None]] = ()) -> None:
        self.check, self.ends = check, frozenset(ends)
        self.record: dict[str, Any] = {"check": check, "subject": subject, "element_ids": elements,
                                       "surface_ids": surfaces, "status": OK, "reasons": []}

    def note(self, status: str, code: str, message: str, **facts: Any) -> None:
        self.record["reasons"].append({"status": status, "code": code, "message": message, **facts})
        self.record["status"] = min(self.record["status"], status, key=STATUSES.index)

    def minimum(self, found: Any) -> None:
        """Of a ``thickness.Minimum``, or a ``distance.Distance``."""

        if not isinstance(found, th.Minimum):
            location: dict[str, Any] = {"on": list(found.on)}
        elif found.r_mm is not None:
            location = {"r_mm": found.r_mm, "region": found.region}
        else:
            location = {"x_mm": found.x_mm, "y_mm": found.y_mm, "region": found.region}
        self.record.update(unit="mm", minimum_mm=found.value,
                           bound_mm=found.bound if math.isfinite(found.bound) else None, tight=found.tight,
                           location=location)
        contact = 0.0 if isinstance(found, th.Minimum) else CONTACT_MM
        if found.bound <= 0 and found.value > contact and (contact or not found.tight):
            self.note(UNRESOLVED, sm.NOT_TIGHT, "the certified bound does not exclude contact")


def _wall(part: LensPart) -> tuple[_Entry, list[Measurement]]:
    surfaces = [s.surface_id for s in part.surfaces]
    body = dfa.body_id(part.source.component_id, part.source.member_id)
    entry = _Entry(WALL, part.element_id, [part.element_id], surfaces, ((body, s) for s in surfaces))
    try:
        minimum, edge = th.minimum(part), th.edge(part)
    except sm.Unsupported as exc:
        entry.note(GEOMETRY_ERROR if exc.code == "PROFILE_UNDEFINED_IN_DOMAIN" else UNRESOLVED, exc.code, exc.message)
        return entry, []
    entry.minimum(minimum)
    entry.record.update(centre_mm=part.centre_thickness_mm, edge_mm=edge.value)
    if minimum.value <= 0:
        entry.note(GEOMETRY_ERROR, "SURFACES_CROSS", "the surfaces meet or cross inside the outline")
    return entry, dfm.wall_measurements(part, minimum, edge, outer_radius_mm=part.outline.radius, rims={})


def _air(gap: air_gaps.AirGap) -> tuple[_Entry, list[Measurement]]:
    entry = _Entry(GAP, dfa.pair_id(*gap.subjects), [element for element, _ in gap.ends],
                   [surface for _, surface in gap.ends if surface is not None], gap.ends)
    try:
        found = air_gaps.measure(gap)
    except sm.Unsupported as exc:
        entry.note(UNRESOLVED, exc.code, exc.message)
        return entry, []
    entry.minimum(found)
    coaxial = isinstance(found, th.Minimum)
    entry.record.update(uncertainty_mm=found.value - found.bound if math.isfinite(found.bound) else None,
                        measured=ALONG_AXIS if coaxial else SHORTEST,
                        points_mm=[list(point) for point in air_gaps.points(gap, found)])
    if not isinstance(found, th.Minimum) and found.overlap:
        entry.note(GEOMETRY_ERROR, "BODIES_OVERLAP", "the two bodies share volume")
    elif abs(found.value) <= CONTACT_MM:
        entry.note(WARNING, "CONTACT", "the surfaces touch")
    elif found.value < 0:
        entry.note(GEOMETRY_ERROR, "SURFACES_CROSS", "the surfaces cross inside their common outline")
    return entry, [dfa.gap_measurement(gap, found)]


def _engine_status(issue: Mapping[str, Any]) -> str | None:
    if issue.get("code") == dfa.UNDETERMINED and issue.get("severity") != "INFO":
        return UNRESOLVED
    return {"ERROR": GEOMETRY_ERROR, "WARNING": WARNING}.get(str(issue.get("severity")))


def _named(entries: list[_Entry], bodies: list[str], surfaces: list[str]) -> _Entry | None:
    """The wall or gap an Engine issue is about: by its two faces, else the gap between its two bodies, else the wall
    behind its one surface."""

    if len(surfaces) == 2:
        ends = frozenset(zip((bodies[0], bodies[-1]), surfaces))
        for entry in entries:
            if entry.ends == ends:
                return entry
    if len(bodies) == 2:
        pair = frozenset(bodies)
        return next((e for e in entries if e.check == GAP and {body for body, _ in e.ends} == pair), None)
    ends = frozenset((bodies[0], s) for s in surfaces)
    return next((e for e in entries if len(ends) == 1 and e.check == WALL and ends <= e.ends), None)


def _add_engine(selection: lens_source.Selection, entries: list[_Entry]) -> None:
    """The Engine's errors and warnings, on the wall or gap they name or as findings of their own."""

    owner = {dfa.body_id(b.instance_id, b.cell_id): b.element_id for b in (*selection.bodies, *selection.mirrors)}
    for issue in (selection.solids or {}).get("issues") or ():
        status = _engine_status(issue)
        if status is None:
            continue
        own = dfa.body_id(issue.get("instance_id"), issue.get("member_id"))
        bodies = [owner.get(own, own)]
        if issue.get("other_instance_id") is not None:
            other = dfa.body_id(issue["other_instance_id"], issue.get("other_member_id"))
            bodies.append(owner.get(other, other))
        surfaces = [str(issue[k]) for k in ("surface_id", "other_surface_id") if issue.get(k) is not None]
        entry = None if issue.get("other_region") else _named(entries, bodies, surfaces)
        if entry is None:
            subject = bodies[0] if len(bodies) == 1 else dfa.pair_id(*bodies)
            entry = _Entry(ENGINE, subject, bodies, surfaces)
            entries.append(entry)
        entry.note(status, str(issue.get("code")), str(issue.get("message")), source="ENGINE",
                   **{k: issue[k] for k in ("position_mm", "value_mm", "limit_mm") if issue.get(k) is not None})


def _add_limits(entries: dict[str, _Entry], measurements: list[Measurement], profile: pf.EffectiveProfile,
                process: str | None) -> None:
    report = ev.evaluate(measurements, profile, ev.Selection(rules=rules(profile), process=process,
                                                             families=("DFM", "DFA"), families_default=False))
    for row in report["rows"]:
        entry, limit, outcome = entries.get(row["subject"]["id"]), row["limit"], row["outcome"]
        if entry is None:
            continue
        entry.record.setdefault("limits", []).append({
            "rule_id": row["rule_id"], "metric": row["metric"]["id"], "outcome": outcome, "reason": row["reason"],
            "limit": None if limit is None else {k: limit[k] for k in ("limit_id", "comparator", "value", "unit",
                                                                       "policy")}})
        if outcome in (FAIL, "ADVISORY", MANUAL_REVIEW):
            entry.note(LIMIT_NOT_MET, row["rule_id"], row["message"])
        elif outcome == NOT_EVALUATED:
            entry.note(UNRESOLVED, str(row["reason"]), row["message"], rule_id=row["rule_id"])


def _smallest(entries: list[_Entry], check: str) -> dict[str, Any] | None:
    """The limiting subject of one check: the smallest certified bound; at contact or below, the worst status first."""

    found = [e.record for e in entries if e.check == check and e.record.get("bound_mm") is not None]
    if not found:
        return None
    least = min(found, key=lambda r: (max(r["bound_mm"], 0.0), STATUSES.index(r["status"]), r["bound_mm"]))
    return {k: least[k] for k in ("subject", "element_ids", "surface_ids", "minimum_mm", "bound_mm", "tight",
                                  "uncertainty_mm", "measured", "location", "points_mm", "unit", "status") if k in least}


def check(document: dict[str, Any], *, profile: pf.EffectiveProfile | None = None, process: str | None = None,
          catalog: Path | None = None) -> dict[str, Any]:
    """The report of a Project without configurations (or already configured): ``status`` (the worst), ``checked``
    (counts), ``minimum_wall`` and ``minimum_air_gap`` (the limiting subjects), ``findings`` (every subject that is not
    ``OK``, with its reasons), ``cemented`` (contacts by design), ``without_body`` (thin lenses), ``not_measured``
    (optics with a body that take part in no gap here: prisms, stops, surfaces no search describes) and ``profile``."""

    selection = lens_source.read_selection(Path("project.json"), [], all_lenses=True, catalog=catalog,
                                           document=document)
    entries: list[_Entry] = []
    measurements: list[Measurement] = []
    without_body = []
    parts = [*selection.parts, *(p.part for p in selection.problems if p.part is not None)]
    gaps = air_gaps.between(selection.bodies, selection.mirrors)
    measured = [_wall(part) for part in parts] + [_air(gap) for gap in gaps]
    for entry, rows in measured:
        entries.append(entry)
        measurements += rows
    for problem in selection.problems:
        if problem.part is not None:
            continue
        if problem.code in ("THIN_LENS_HAS_NO_BODY", "NOT_A_LENS"):
            without_body.append(problem.element_id)
            continue
        entry = _Entry(WALL, problem.element_id, [problem.element_id],
                       [] if problem.surface_id is None else [problem.surface_id])
        entry.note(UNRESOLVED, problem.code, problem.message)
        entries.append(entry)
    if profile is not None:
        _add_limits({e.record["subject"]: e for e in entries}, measurements, profile, process)
    _add_engine(selection, entries)
    records = [e.record for e in entries]
    cemented = sorted({"+".join(sorted((part.element_id, *part.group))) for part in parts if part.group})
    paired = {element for gap in gaps for element, _ in gap.ends}
    alone = {b.element_id for b in (*selection.bodies, *selection.mirrors)} - paired
    unmeasured = [i for i in selection.other_solids if i not in without_body]
    if len(alone) + len(paired) > 1:
        unmeasured += sorted(alone)
    report = None
    if profile is not None:
        report = {**{k: v for k, v in profile.as_report().items() if k in ("profile_id", "profile_version", "status",
                                                                           "effective_digest")}, "process": process}
    return {
        "status": min((r["status"] for r in records), key=STATUSES.index, default=OK), "unit": "mm",
        "checked": {"walls": sum(r["check"] == WALL for r in records), "air_gaps": sum(r["check"] == GAP for r in records)},
        "minimum_wall": _smallest(entries, WALL), "minimum_air_gap": _smallest(entries, GAP),
        "findings": sorted((r for r in records if r["status"] != OK),
                           key=lambda r: (STATUSES.index(r["status"]), r["check"], r["subject"])),
        "cemented": cemented, "without_body": without_body, "not_measured": unmeasured, "profile": report,
    }
