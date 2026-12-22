"""Paired tolerance outcomes. Call only after verifying physical sample identities."""

from __future__ import annotations

from .. import workflow_common as wc


def transition(left, right):
    """A definite transition requires two definite decisions."""
    if left not in ("PASS", "FAIL") or right not in ("PASS", "FAIL"):
        return "unknown"
    if left == right:
        return "same_pass" if left == "PASS" else "same_fail"
    return "gain" if right == "PASS" else "loss"


def paired_counts(left, right):
    """Count decisions keyed by sample ID. Keep unresolved pairs outside the four definite cells."""
    if not left or left.keys() != right.keys():
        raise wc.WorkflowError("PAIR_MISMATCH", "paired decisions require the same nonempty set of sample IDs")
    counts = dict.fromkeys(("same_pass", "gain", "loss", "same_fail", "unknown"), 0)
    changes: dict[str, list] = {"gain_ids": [], "loss_ids": []}
    for sample_id, before in left.items():
        cell = transition(before, right[sample_id])
        counts[cell] += 1
        if cell in ("gain", "loss"):
            changes[f"{cell}_ids"].append(sample_id)
    return {"n": len(left), **counts, **changes,
            "pass_left": sum(value == "PASS" for value in left.values()),
            "pass_right": sum(value == "PASS" for value in right.values())}
