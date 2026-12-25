"""What a delivered node is judged by, against what the requirement was first judged by.

A node keeps the metrics of its run with their bounds, its Project keeps the targets, and its message says why it was
made. So the tree itself knows when a criterion was evaluated, how it reads now and which nodes changed it; nobody has
to have written that down. ``changes`` answers it for one node; the answer of a ``delivery`` mark carries it.

A criterion is a target as the Project states it with the plane it is measured on (aperture, medium, acceptance; the
plane's pose is reported apart, because a plane usually moves with the design), or a metric of a metrics file that
states bounds. It counts from the first node that evaluated it. Nothing is judged here: a tightened criterion is
listed like a loosened one.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from .. import project_diff
from .. import workflow_common as wc
from . import solutions as sol
from . import store as st

#: The members of a criterion that say how good is good enough; the others say what is measured, and where.
BOUNDS = frozenset({"target_value", "tolerance", "tolerance_abs", "tolerance_rel", "minimum", "maximum", "min", "max"})
#: A target that only steers a search is named so and stays out of the delivered Project (workflows/design-tree.md).
STEERING_PREFIX = "assumed_"


@dataclass
class _Stated:
    """What a Project states: its targets, the poses of its planes, the light it is judged with."""

    targets: dict[str, dict]
    poses: dict[str, Any]
    conditions: dict


@dataclass(eq=False)
class _Entry:
    """One node of the history. ``items``: the metrics with bounds it recorded; ``criteria``: every criterion."""

    node_id: str
    stated: _Stated
    items: dict[str, dict]
    criteria: dict[str, dict]
    message: str | None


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
        text = edit.get("message")
        if (provenance.get(node_id) or [{}])[0].get("auto") is True:
            # a run recorded it: its label is no reason; a commit that took the node over left one on the milestone
            text = (marks.marks(node_id).get("milestone") or {}).get("message")
        message = next(iter((text or "").strip().splitlines()), None)
        reported = {name: {**_given({key: item.get(key) for key in ("metric", "unit")}), **_given(item["bounds"])}
                    for name, item in items.items()}
        # another node of the same Project: what a metrics file judged there still holds for this one
        kept = parent.criteria if parent is not None and not edit["changes"] else {}
        out[node_id] = _Entry(node_id, stated, items, {**kept, **reported, **stated.targets}, message)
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


def changes(store: st.TreeStore, node_id: str) -> dict:
    """``{"targets", "conditions", "planes"}``: how what ``node_id`` is judged by differs from what was first judged.

    ``targets``: a criterion that reads otherwise (``"change": "changed"``, ``changes`` with ``path``, ``before``,
    ``after``) or that the node does not state any more (``"absent"``, ``criterion``: the original). ``nodes``: where
    that happened on the node's line, each with its message (None: no reason is recorded) and the criteria ``added``
    in the step that dropped this one. ``original_result``: ``_under_original``.
    ``conditions``: the system aperture and the sources; ``planes``: the poses of the planes measured on; both against
    the first evaluation. ``unread``: nodes that could not be read, only when there are any.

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
    return result
