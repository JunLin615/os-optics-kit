"""Optional, one-to-one path correspondence across two observations of the same trace."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from ..._path_records import index, text
from .statistics import source_key


def _index(rows: Sequence[dict]) -> tuple[str | None, dict[tuple, list[int]], list[str | None]]:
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
        groups[source, index(row["spectral_index"]), index(row["sample_index"])].append(i)
    return plane, groups, reason


def _branches(rows: Sequence[dict], indices: list[int]) -> dict[str | None, list[int]]:
    paths: dict[str | None, list[int]] = defaultdict(list)
    for i in indices:
        pid = rows[i].get("path_id")
        paths[None if pid is None else text(pid, "path_id")].append(i)
    return paths


def _conflict(left: dict, right: dict, assumed: bool) -> str | None:
    for name in ("engine_input_hash", "trace_hash", "wavelength_nm", "origin_mm", "launch_direction", "launch_power_W"):
        if left.get(name) is not None and right.get(name) is not None and left[name] != right[name]:
            return "different_trace" if name.endswith("_hash") else "inconsistent_launch"
    if assumed and any(r.get("parent_path_id") is not None and r.get("scatter_surface_id") is None
                       for r in (left, right)):
        return "branch_conflict"
    return None


def join_paths(left: Sequence[dict], right: Sequence[dict], *, assume_unbranched: bool = False) -> dict:
    """Match two selections from one trace, preserving their original indices and unmatched reasons.

    Known paths must agree exactly, including the launch and spectral identities. Repeated crossings
    need an explicit selection before joining. Parent and child paths are distinct. Only the caller can
    establish that a legacy record with no path ID has exactly one possible branch per launch and line.
    The join makes no claim about visit order, interactions between monitors or the sum of their powers.
    """
    if not isinstance(assume_unbranched, bool):
        raise ValueError("assume_unbranched must be boolean")
    left_plane, a, ar = _index(left)
    right_plane, b, br = _index(right)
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
