"""Optional matching of visits on a branch or along its recorded ancestry in a single trace."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from ..._path_records import index, text
from .statistics import TRACE_FIELDS, source_key


def _index(rows: Sequence[dict], *, group: bool) -> tuple[str | None, dict[tuple, list[int]], list[str | None]]:
    plane = None
    groups: dict[tuple, list[int]] = defaultdict(list)
    reason: list[str | None] = ["no_counterpart"] * len(rows)
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("expected one object per crossing")
        if row.get("observation_id") is None:
            reason[i] = "missing_plane"
            continue
        current = text(row["observation_id"], "observation_id")
        if plane is not None and current != plane:
            raise ValueError("select one observation_id on each side of the join")
        plane = current
        source = source_key(row)
        if source is None or row.get("spectral_index") is None or row.get("sample_index") is None:
            reason[i] = "missing_launch"
            continue
        line, sample = index(row["spectral_index"]), index(row["sample_index"])
        if group:
            groups[source, line, sample].append(i)
    return plane, groups, reason


def _branches(rows: Sequence[dict], indices: list[int]) -> dict[str | None, list[int]]:
    paths: dict[str | None, list[int]] = defaultdict(list)
    for i in indices:
        pid = rows[i].get("path_id")
        paths[None if pid is None else text(pid, "path_id")].append(i)
    return paths


def _conflict(left: dict, right: dict, assumed: bool) -> str | None:
    for name in TRACE_FIELDS:
        if left.get(name) and right.get(name) and left[name] != right[name]:
            return "different_trace"
    for name in ("wavelength_nm", "origin_mm", "launch_direction", "launch_power_W"):
        if left.get(name) is not None and right.get(name) is not None and left[name] != right[name]:
            return "inconsistent_launch"
    if assumed and any(r.get("parent_path_id") is not None and r.get("scatter_surface_id") is None
                       for r in (left, right)):
        return "branch_conflict"
    return None


def _address(row: dict) -> tuple | None:
    source = source_key(row)
    if source is None or any(row.get(k) is None for k in ("spectral_index", "observation_id", "row_index")):
        return None
    return (source, index(row["spectral_index"]), text(row["observation_id"], "observation_id"), index(row["row_index"]))


def _branch_conflict(earlier: dict, later: dict) -> bool:
    """Allow skipped generations. Two distinct siblings or a child preceding its parent cannot form a link."""
    a, b = earlier.get("path_id"), later.get("path_id")
    if a is None or b is None or "parent_path_id" not in earlier or "parent_path_id" not in later:
        return False
    if a == b:
        return earlier["parent_path_id"] != later["parent_path_id"]
    return (later["parent_path_id"] is None or earlier["parent_path_id"] == b
            or earlier["parent_path_id"] == later["parent_path_id"])


def _chain(start: tuple, table: dict, targets: dict) -> tuple[int | None, int, str | None]:
    """Validate the full prefix, even above a matching row. Never infer order from storage order or a path name."""
    origin = table[start]
    key = start
    seen: set[tuple] = set()
    later: dict[str, dict] = {}
    child = None
    match, hops = None, 0
    while True:
        if key in seen:
            return None, 0, "cyclic_predecessor"
        if key not in table:
            return None, 0, "missing_predecessor"
        row = table[key]
        if row is None:
            return None, 0, "duplicate_record"
        if type(row.get("sample_index")) is not int or row["sample_index"] != origin["sample_index"]:
            return None, 0, "inconsistent_launch"
        if reason := _conflict(origin, row, False):
            return None, 0, reason
        if child is not None:
            if _branch_conflict(row, child):
                return None, 0, "branch_conflict"
            if match is None and key in targets:
                match, hops = targets[key], len(seen)
                if match is None:
                    return None, 0, "unresolved_selection"
        plane, ordinal = key[2:]
        order, prior = row.get("crossing_index", 0), row.get("previous_row_index")
        if type(order) is not int or order < 0 or (prior is not None and (type(prior) is not int or prior < 0)):
            return None, 0, "inconsistent_order"
        if plane in later:
            following = later[plane]
            if (following["row_index"] <= ordinal or following.get("previous_row_index", ordinal) != ordinal
                    or ("crossing_index" in following and "crossing_index" in row
                        and following["crossing_index"] != row["crossing_index"] + 1)):
                return None, 0, "inconsistent_order"
        later[plane] = row
        seen.add(key)
        if "preceding_observation_id" not in row or "preceding_row_index" not in row:
            return None, 0, "missing_link"
        oid, previous = row["preceding_observation_id"], row["preceding_row_index"]
        if oid is None and previous is None:
            if any(r.get("previous_row_index") is not None or r.get("crossing_index", 0) != 0 for r in later.values()):
                return None, 0, "inconsistent_order"
            return match, hops, None if match is not None else "no_selected_ancestor"
        if not isinstance(oid, str) or not oid.strip() or type(previous) is not int or previous < 0:
            return None, 0, "invalid_link"
        child = row
        key = (start[0], start[1], oid, previous)


def _bindings(rows: Sequence[dict], reasons: list[str | None], table: dict, metadata: dict) -> dict:
    """Bind filtered rows to their unfiltered evidence, leaving edited or duplicate identities unresolved."""
    bound: dict[tuple, int | None] = {}
    for i, row in enumerate(rows):
        key = _address(row)
        if key is None:
            if reasons[i] == "no_counterpart":
                reasons[i] = "missing_row_index"
            continue
        if key in bound:
            previous = bound[key]
            if previous is not None:
                reasons[previous] = "ambiguous_crossing"
            reasons[i] = "ambiguous_crossing"
        elif key not in table:
            reasons[i] = "missing_record"
        elif table[key] is None:
            reasons[i] = "duplicate_record"
        elif reason := _conflict(row, metadata, False) or _conflict(row, table[key], False):
            reasons[i] = reason
        elif any(k in row and row[k] != table[key].get(k)
                 for k in ("sample_index", "path_id", "parent_path_id", "crossing_index", "counted", "on_area",
                           "accepted", "previous_row_index", "preceding_observation_id", "preceding_row_index")):
            reasons[i] = "inconsistent_record"
        elif reasons[i] == "no_counterpart":
            reasons[i] = "not_linked"
            bound[key] = i
            continue
        bound[key] = None
    return bound


def _linked(left: Sequence[dict], right: Sequence[dict], history: dict | Sequence[dict],
            left_plane: str | None, right_plane: str | None, ar: list[str | None], br: list[str | None]) -> dict:
    metadata = history if isinstance(history, dict) else {}
    records = metadata.get("crossings") if isinstance(history, dict) else history
    if not isinstance(records, (list, tuple)):
        raise ValueError("history requires a complete crossing list or a sample history with crossings")
    table: dict[tuple, dict | None] = {}
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("expected crossing objects in history")
        key = _address(row)
        if key is not None:
            table[key] = row if key not in table else None
    starts = _bindings(left, ar, table, metadata)
    targets = _bindings(right, br, table, metadata)
    matches = []
    for key, i in starts.items():
        if i is None:
            continue
        j, hops, ar[i] = _chain(key, table, targets)
        if j is not None:
            # A raw crossing table may omit identities carried by both selected endpoints.
            if reason := _conflict(left[i], right[j], False):
                ar[i] = reason
                if br[j] == "not_linked":
                    br[j] = reason
                continue
            br[j] = None
            matches.append(dict(left=i, right=j, basis="preceding", hops=hops))

    # When a downstream prefix is unresolved its eligible ancestors cannot be ruled out.
    def launch(row: dict) -> tuple:
        return source_key(row), row.get("spectral_index"), row.get("sample_index")

    uncertain = {launch(left[i]) for i, v in enumerate(ar)
                 if v not in (None, "no_selected_ancestor", "missing_launch", "missing_plane")}
    if uncertain:
        for j, v in enumerate(br):
            if v == "not_linked" and launch(right[j]) in uncertain:
                br[j] = "unresolved_ancestry"

    def unmatched(reasons: list[str | None]) -> list[dict]:
        return [dict(index=i, reason=reason, status="unmatched" if reason in ("no_selected_ancestor", "not_linked")
                     else "unresolved") for i, reason in enumerate(reasons) if reason is not None]

    return dict(left_plane=left_plane, right_plane=right_plane, assume_unbranched=False,
                matches=matches, unmatched_left=unmatched(ar), unmatched_right=unmatched(br))


def join_paths(left: Sequence[dict], right: Sequence[dict], *, assume_unbranched: bool = False,
               history: dict | Sequence[dict] | None = None) -> dict:
    """Match two selections from one trace, preserving their original indices and unmatched reasons.

    By default paths must agree exactly, including the launch and spectral identities. Repeated crossings
    need an explicit selection before joining. Parent and child paths are distinct. Only the caller can
    establish that a legacy record with no path ID has exactly one possible branch per launch and line.
    With history, link each left crossing to its nearest selected right ancestor along the recorded
    chain of visits, even across splits. The raw history must retain every intermediate monitor visit.
    Filter right explicitly for acceptance. A shared ancestor can support several left rows.
    Neither mode sums power or establishes what happened between observations.
    """
    if not isinstance(assume_unbranched, bool):
        raise ValueError("assume_unbranched must be boolean")
    left_plane, a, ar = _index(left, group=history is None)
    right_plane, b, br = _index(right, group=history is None)
    if history is not None:
        if assume_unbranched:
            raise ValueError("use recorded history or an unbranched assumption separately")
        return _linked(left, right, history, left_plane, right_plane, ar, br)
    matched: list[dict | None] = [None] * len(left)

    def pair(xs: list[int], ys: list[int], assumed: bool) -> None:
        reason: str | None
        if not xs or not ys:
            reason = "different_path_id"
        elif len(xs) != 1 or len(ys) != 1:
            reason = "ambiguous_crossing"
        elif assumed and not assume_unbranched:
            reason = "missing_path_id"
        else:
            i, j = xs[0], ys[0]
            reason = _conflict(left[i], right[j], assumed)
            if reason is None:
                matched[i] = dict(left=i, right=j, basis="assumed_unbranched" if assumed else "path_id")
        for i in xs:
            ar[i] = reason
        for j in ys:
            br[j] = reason

    for key, xs in a.items():
        if key not in b:
            continue
        ys = b[key]
        paths_a, paths_b = _branches(left, xs), _branches(right, ys)
        if None in paths_a or None in paths_b:
            # Missing path IDs could denote any of the branches. Require a unique launch on both sides.
            pair(xs, ys, True)
        else:
            for pid in paths_a.keys() | paths_b.keys():
                pair(paths_a.get(pid, []), paths_b.get(pid, []), False)
    return dict(left_plane=left_plane, right_plane=right_plane, assume_unbranched=assume_unbranched,
                matches=[m for m in matched if m is not None],
                unmatched_left=[dict(index=i, reason=v) for i, v in enumerate(ar) if v is not None],
                unmatched_right=[dict(index=i, reason=v) for i, v in enumerate(br) if v is not None])
