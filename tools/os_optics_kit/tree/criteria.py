"""What a delivered node is judged by, against what the requirement was first judged by.

A node keeps the metrics of its run with their bounds, its Project keeps the targets, and its message says why it was
made. So the tree itself knows when a criterion was evaluated, how it reads now and which nodes changed it; nobody has
to have written that down. ``changes`` answers it for one node; the answer of a ``delivery`` mark carries it.

A criterion is a target as the Project states it with the plane it is measured on (aperture, medium, acceptance; the
plane's pose is reported apart, because a plane usually moves with the design), or a metric of a metrics file that
states bounds. It counts from the first node that evaluated it. Nothing is judged here: a tightened criterion is
listed like a loosened one.

A tolerance study judges a design by more than its targets: a yield goal (the spec's ``yield_goal``), the compensation
it solves and its method (the perturbed parameters with their distributions, the samples, the selected targets, the
generator and the value use). Its node archives the study's summary (``study.result``), so these too are compared:
the first tolerance study of the requirement against the newest one on the delivered node's line (``studies``).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from .. import project_diff
from .. import workflow_common as wc
from ..export_tolerance import wilson
from . import solutions as sol
from . import store as st

#: The members of a criterion that say how good is good enough; the others say what is measured, and where.
BOUNDS = frozenset({"target_value", "tolerance", "tolerance_abs", "tolerance_rel", "minimum", "maximum", "min", "max"})
#: A target that only steers a search is named so and stays out of the delivered Project (workflows/design-tree.md).
STEERING_PREFIX = "assumed_"
#: The ``kind`` of a tolerance study's summary, the artifact of role ``STUDY_RESULT`` its node archives.
TOLERANCE_SUMMARY = "opensci-example.tolerance-study-summary"
STUDY_RESULT = "study.result"
#: The parts of a tolerance study's criteria, in the order they are reported.
STUDY_PARTS = ("yield_goal", "compensation", "method")


@dataclass
class _Stated:
    """What a Project states: its targets, the poses of its planes, the light it is judged with."""

    targets: dict[str, dict]
    poses: dict[str, Any]
    conditions: dict


@dataclass(eq=False)
class _Entry:
    """One node of the history. ``items``: the metrics with bounds it recorded; ``criteria``: every criterion;
    ``study``: what its tolerance study judged by (``_study_criteria``) and the yields it found, None for no study."""

    node_id: str
    stated: _Stated
    items: dict[str, dict]
    criteria: dict[str, dict]
    message: str | None
    project: str | None = None
    study: dict | None = None


def _given(document: dict, *without: str) -> dict:
    return {key: value for key, value in document.items() if key not in without and value not in (None, [], {})}


def _stated(payload: dict) -> _Stated:
    planes = {plane["observation_id"]: plane for plane in payload.get("observations") or ()}
    targets = {}
    for target in payload.get("targets") or ():
        plane = planes.get(target.get("observation_id"))
        targets[target["target_id"]] = {**_given(target, "target_id"),
                                        **({"plane": _given(plane, "observation_id", "pose")} if plane else {})}
    sources = [{"source_id": component.get("instance_id"), **_given(component["source_model"])}
               for component in payload.get("components") or () if component.get("source_model")]
    return _Stated(targets, {name: plane.get("pose") for name, plane in planes.items()},
                   {"system_aperture": payload.get("system_aperture"), "sources": sources})


def _items(node: dict) -> dict[str, dict]:
    metrics = (node["identity"].get("metrics") or {}).get("items") or ()
    return {item["id"]: item for item in metrics if sol._limits(item) != (None, None)}


def _by(items: Any, key: str) -> Any:
    """A list of objects keyed by their ``key`` member, so that a change is labelled by name, not by place."""
    if isinstance(items, list) and items and all(isinstance(i, dict) and isinstance(i.get(key), str) for i in items):
        return {i[key]: {k: v for k, v in i.items() if k != key} for i in items}
    return items


def _study_criteria(summary: dict) -> dict:
    """What a tolerance study's ``summary`` judged its samples by: ``yield_goal`` (None: none stated), ``compensation``
    (None: none solved) and ``method``; and ``yields``, what it found (``_yields``). The seed is not a criterion: another
    seed draws other samples of the same distributions."""
    sampling = summary.get("sampling") or {}
    goal = summary.get("yield_goal")
    block = summary.get("compensation") if isinstance(summary.get("compensation"), dict) else None
    compensation = None
    if block is not None:
        compensation = {"mode": block.get("mode", "compensated"), "objective": _by(block.get("objective"), "target"),
                        "compensators": _by(block.get("compensators"), "name"), "solver": block.get("solver")}
        if block.get("conditions") is not None:
            compensation["conditions"] = _by([{k: c.get(k) for k in ("name", "distance_mm")}
                                              for c in block["conditions"]], "name")
    method = {"parameters": {p["name"]: {k: p.get(k) for k in ("unit", "distribution", "binds") if p.get(k) is not None}
                             for p in summary.get("parameters") or () if isinstance(p, dict) and "name" in p},
              "samples": sampling.get("samples"), "generator": sampling.get("generator"),
              "zero_tolerance": bool(sampling.get("zero_tolerance")), "selected_targets": summary.get("selected_targets"),
              "value_use": summary.get("value_use", "exact")}
    for key in ("physical_groups", "cohort"):
        if sampling.get(key) is not None:
            method[key] = sampling[key]
    return {"yield_goal": None if not isinstance(goal, dict) else {k: goal.get(k) for k in ("pass_fraction", "stage")},
            "compensation": compensation, "method": method, "yields": _yields(summary, block)}


def _yields(summary: dict, block: dict | None) -> dict:
    """``{stage: {"passes", "samples"}}`` of the study: ``as_built`` from its counts, ``compensated`` (with
    compensation) the compensated outcome of a solved sample and the as-built one of any other, or a locked-focus
    study's joint (else optical) decisions, of all requested samples. A stage whose decisions are not all known has
    ``unknown`` too. Empty for a study run with zero tolerance: its samples are the nominal design."""
    if (summary.get("sampling") or {}).get("zero_tolerance"):
        return {}
    out: dict[str, dict] = {}
    fraction = (summary.get("counts") or {}).get("pass_fraction") or {}
    if _counts(fraction.get("numerator"), fraction.get("denominator")):
        out["as_built"] = {"passes": fraction["numerator"], "samples": fraction["denominator"]}
    if block is not None and block.get("mode") == "locked_focus":
        checks = block.get("joint_acceptance") or {}
        grades = checks.get("joint") or checks.get("optical") or {}
        if _counts(grades.get("PASS"), block.get("requested")):
            out["compensated"] = {"passes": grades["PASS"], "samples": block["requested"],
                                  **({"unknown": grades["UNKNOWN"]} if grades.get("UNKNOWN") else {})}
    elif block is not None:
        passes = ((block.get("compensated_or_as_built") or {}).get("by_outcome") or {}).get("PASS")
        if _counts(passes, block.get("requested")):
            out["compensated"] = {"passes": passes, "samples": block["requested"]}
    return out


def _counts(passes: Any, samples: Any) -> bool:
    """Whether ``passes`` of ``samples`` are counts a PASS fraction is made of."""
    return all(isinstance(v, int) and not isinstance(v, bool) for v in (passes, samples)) and 0 <= passes <= samples


def _read_study(store: st.TreeStore, node: dict) -> dict | None:
    """The criteria of the tolerance study a node archives, None when it archives none."""
    for ref in node["identity"].get("artifacts") or ():
        if ref.get("role") != STUDY_RESULT:
            continue
        summary = json.loads(store.read_artifact(ref))
        if isinstance(summary, dict) and summary.get("kind") == TOLERANCE_SUMMARY:
            return _study_criteria(summary)
    return None


def _history(store: st.TreeStore, found: sol.Lines, node_ids: list[str]) -> tuple[dict[str, _Entry], int]:
    """The readable nodes among ``node_ids`` (oldest first) and how many could not be read. A Project is opened only
    where the node says it changed something a criterion depends on; else it states what its parent's states."""
    marks, provenance = sol.read_marks(store), store.read_provenance()
    out: dict[str, _Entry] = {}
    unread = 0
    for node_id in node_ids:
        try:
            node = store.read_node(node_id)
            edit, items = node["identity"]["edit"], _items(node)
            parent = out.get(edit.get("base") or "")
            if parent is not None and not any(_concerns(change["pointer"]) for change in edit["changes"]):
                stated = parent.stated
            else:
                stated = _stated(json.loads(store.read_object(node["identity"]["project"])))
        except (wc.WorkflowError, OSError, ValueError, KeyError, TypeError, AttributeError):
            unread += 1
            continue
        try:
            study = _read_study(store, node)
        except (wc.WorkflowError, OSError, ValueError, KeyError, TypeError, AttributeError):
            study, unread = None, unread + 1  # the node's targets still count; its study is not read
        text = edit.get("message")
        if (provenance.get(node_id) or [{}])[0].get("auto") is True:
            # a run recorded it: its label is no reason; a commit that took the node over left one on the milestone
            text = (marks.marks(node_id).get("milestone") or {}).get("message")
        message = next(iter((text or "").strip().splitlines()), None)
        reported = {name: {**_given({key: item.get(key) for key in ("metric", "unit")}), **_given(item["bounds"])}
                    for name, item in items.items()}
        # another node of the same Project: what a metrics file judged there still holds for this one
        kept = parent.criteria if parent is not None and not edit["changes"] else {}
        out[node_id] = _Entry(node_id, stated, items, {**kept, **reported, **stated.targets}, message,
                              (node["identity"].get("project") or {}).get("hash"), study)
    return out, unread


def _concerns(pointer: str) -> bool:
    """Whether a changed member may belong to a target, a plane, the aperture or a source."""
    member, _, rest = pointer[1:].partition("/")
    return (member in ("", "targets", "observations", "system_aperture")
            or member == "components" and ("/" not in rest or rest.split("/")[1] in ("source_model", "instance_id")))


def _changed(before: Any, after: Any) -> list[dict]:
    """The members that differ, by label; an element only one side has is named, not copied."""
    return [{"path": entry["path"], "change": entry["change"]} if "change" in entry else
            {key: entry[key] for key in ("path", "before", "after")} for entry in project_diff.diff(before, after)]


def _result(entry: _Entry, name: str, label: Any, status: str | None = None) -> dict:
    item = entry.items[name]
    return {"value": item.get("value"), "unit": item.get("unit"), "status": status or item.get("status"),
            "node_id": entry.node_id, "label": label(entry.node_id)}


def _under_original(name: str, first: _Entry, delivered: _Entry, earlier: list[_Entry], label: Any) -> dict:
    """The result under the original criterion: the delivered value against the original bounds where both measure the
    same thing, else the newest node (``earlier``, newest first) that was evaluated under it."""
    original, now = first.criteria[name], delivered.criteria.get(name)
    was, item = first.items[name], delivered.items.get(name)
    if now is not None and item is not None and sol._number(item.get("value")) and item.get("unit") == was.get("unit") \
            and _given(now, *BOUNDS) == _given(original, *BOUNDS):
        status = item.get("status")
        if status in (None, "PASS", "FAIL"):
            margin = sol._margin(item, sol._limits(was))
            status = "UNKNOWN" if margin is None or not sol._comparable(item) else "PASS" if margin >= 0 else "FAIL"
        return _result(delivered, name, label, status)
    return next(_result(entry, name, label) for entry in [*earlier, first]
                if name in entry.items and entry.criteria[name] == original)


def _judged(study: dict) -> dict:
    return {part: study[part] for part in STUDY_PARTS}


def _study_result(entry: _Entry, goal: dict | None, label: Any) -> dict:
    """The yield ``entry``'s study found, for the stage of the original ``goal`` (both stages without one), judged
    against the goal: PASS when the Wilson 95 % interval of the PASS fraction lies at or above it, FAIL when it lies
    below, else UNKNOWN (also when some decisions are unknown)."""
    assert entry.study is not None
    stages = [goal["stage"]] if goal else list(entry.study["yields"])
    out: dict[str, Any] = {"node_id": entry.node_id, "label": label(entry.node_id), "yields": {}}
    for stage in stages:
        found = entry.study["yields"].get(stage)
        if found is None:
            out["yields"][stage] = None
            continue
        n, passes = found["samples"], found["passes"]
        interval = None if found.get("unknown") else wilson(passes, n)
        result = {**found, "fraction": passes / n if n else None, "wilson_95": interval}
        if goal:
            low, high = (None, None) if interval is None else (interval["low"], interval["high"])
            result["status"] = ("UNKNOWN" if low is None else "PASS" if low >= goal["pass_fraction"]
                                else "FAIL" if high < goal["pass_fraction"] else "UNKNOWN")
        out["yields"][stage] = result
    if not entry.study["yields"]:
        out["reason"] = "the study ran with zero tolerance: its samples are the nominal design, not a yield"
    return out


def _study_changes(history: dict[str, _Entry], chain: list[_Entry], delivered: _Entry, label: Any) -> list[dict]:
    """``studies``: how the newest tolerance study on the delivered node's line judges otherwise than the first of
    the requirement (``changes``), or that the line has none (``absent``)."""
    studied = [entry for entry in history.values() if entry.study is not None]
    if not studied:
        return []
    first = studied[0]
    original = _judged(first.study)  # type: ignore[arg-type]
    line = [entry for entry in chain if entry.study is not None]
    now = line[-1] if line else None
    if now is not None and _judged(now.study) == original:  # type: ignore[arg-type]
        return []

    def step(entry: _Entry) -> dict:
        return {"node_id": entry.node_id, "label": label(entry.node_id), "message": entry.message}

    nodes, before = [], original
    for entry in line[line.index(first):] if first in line else line:
        judged = _judged(entry.study)  # type: ignore[arg-type]
        if judged != before:
            nodes.append(step(entry))
        before = judged
    row: dict[str, Any] = {"id": "tolerance", "nodes": nodes}
    if now is None:
        row.update(change="absent", criterion=original)
    else:
        judged_now = _judged(now.study)  # type: ignore[arg-type]
        row.update(change="changed", changes=[
            {"path": entry["path"], "change": entry["change"]} if "change" in entry else
            {key: entry[key] for key in ("path", "before", "after")}
            for part in STUDY_PARTS for entry in project_diff.diff(original[part], judged_now[part], path=part)])
        row["study"] = {**step(now), "same_project": now.project == delivered.project}
    # the result under the original: the newest study judged as the first one was, else the first itself
    same = [entry for entry in [*reversed(line), *reversed(studied)]
            if {k: v for k, v in _judged(entry.study).items() if k != "yield_goal"}  # type: ignore[arg-type]
            == {k: v for k, v in original.items() if k != "yield_goal"}]
    row["original_result"] = {**_study_result(same[0], original["yield_goal"], label),
                              "same_project": same[0].project == delivered.project}
    return [row]


def changes(store: st.TreeStore, node_id: str) -> dict:
    """``{"targets", "conditions", "planes"}``: how what ``node_id`` is judged by differs from what was first judged.

    ``targets``: a criterion that reads otherwise (``"change": "changed"``, ``changes`` with ``path``, ``before``,
    ``after``) or that the node does not state any more (``"absent"``, ``criterion``: the original). ``nodes``: where
    that happened on the node's line, each with its message (None: no reason is recorded) and the criteria ``added``
    in the step that dropped this one. ``original_result``: ``_under_original``.
    ``conditions``: the system aperture and the sources; ``planes``: the poses of the planes measured on; both against
    the first evaluation. ``unread``: nodes that could not be read, only when there are any.
    ``studies``: only when the history holds a tolerance study (``_study_changes``): its yield goal, compensation
    or method changed (``changes`` with ``path`` under ``yield_goal``, ``compensation`` or ``method``; ``study``: the
    delivered line's study and whether it studied the delivered Project) or the line has no study (``absent``), with
    the ``nodes`` where that happened and the ``original_result``: the yield of the newest study with the original
    compensation and method, against the original goal (``_study_result``).

    The history is every node of the requirement up to this one, so a criterion loosened by starting over is found
    too; the workspace-wide tree of an earlier kit may hold unrelated designs, so there it is the node's own line."""
    found = sol.lines(store)
    order = list(found.solution_of)
    order = order[:order.index(node_id)] if node_id in found.solution_of else []
    if not store.design:
        line = sol.line_of(store, found, node_id) or set()
        order = [other for other in order if other in line]
    history, unread = _history(store, found, [*order, node_id])
    result: dict = {"targets": [], "conditions": [], "planes": []}
    if unread:
        result["unread"] = unread
    delivered = history.get(node_id)
    if delivered is None:
        return result
    chain, at = [], node_id
    while at in history:
        chain.append(history[at])
        at = sol._first_parent(store, found, at) or ""
    chain.reverse()
    entries = list(history.values())
    first: dict[str, _Entry] = {}
    for entry in entries:
        for name in entry.items:
            first.setdefault(name, entry)

    def step(entry: _Entry) -> dict:
        return {"node_id": entry.node_id, "label": found.label(entry.node_id), "message": entry.message}

    for name, origin in first.items():
        original, now = origin.criteria[name], delivered.criteria.get(name)
        if now == original or (now is None and name.startswith(STEERING_PREFIX)):
            continue
        row: dict[str, Any]
        nodes, before, last = [], original, None
        for entry in chain[chain.index(origin):] if origin in chain else chain:
            if name in entry.criteria:
                if entry.criteria[name] != before:
                    nodes.append(step(entry))
                before, last = entry.criteria[name], entry
        if now is not None:
            row = {"id": name, "change": "changed", "changes": _changed(original, now), "nodes": nodes}
        else:
            if last is not None:
                dropped = chain[chain.index(last) + 1]
                nodes.append({**step(dropped), "added": [
                    {"id": other, **criterion} for other, criterion in dropped.criteria.items()
                    if other not in last.criteria]})
            row = {"id": name, "change": "absent", "criterion": original, "nodes": nodes}
        row["original_result"] = _under_original(name, origin, delivered, [*reversed(chain), *reversed(entries)],
                                                 found.label)
        result["targets"].append(row)
    if first:
        result["conditions"] = _changed(next(iter(first.values())).stated.conditions, delivered.stated.conditions)
    poses: dict[str, tuple[Any, Any]] = {}
    for name, origin in first.items():
        plane = origin.criteria[name].get("observation_id")
        if plane in origin.stated.poses and plane in delivered.stated.poses \
                and (delivered.criteria.get(name) or {}).get("observation_id") == plane:
            poses.setdefault(plane, (origin.stated.poses[plane], delivered.stated.poses[plane]))
    result["planes"] = _changed({plane: pair[0] for plane, pair in poses.items()},
                                {plane: pair[1] for plane, pair in poses.items()})
    if any(entry.study is not None for entry in entries):
        result["studies"] = _study_changes(history, chain, delivered, found.label)
    return result
