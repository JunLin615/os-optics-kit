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
    changes = {"gain_ids": [], "loss_ids": []}
    for sample_id, before in left.items():
        cell = transition(before, right[sample_id])
        counts[cell] += 1
        if cell in ("gain", "loss"):
            changes[f"{cell}_ids"].append(sample_id)
    return {"n": len(left), **counts, **changes,
            "pass_left": sum(value == "PASS" for value in left.values()),
            "pass_right": sum(value == "PASS" for value in right.values())}


def _diagnostic(pairs, recheck):
    """Match reviewed outcomes to the original observations and commands. Leave primary decisions intact."""
    import csv
    import io
    from pathlib import Path

    raw = Path(recheck).read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    required = {"sample_id", "physical_sha256", "left_record_sha256", "right_record_sha256",
                "review_left", "review_right"}
    headers = reader.fieldnames or []
    if not required.issubset(headers) or len(set(headers)) != len(headers):
        raise wc.WorkflowError("RECHECK_INVALID", f"recheck CSV needs unique columns including {sorted(required)}")
    reviewed = {}
    for row in reader:
        sid = row["sample_id"]
        if (sid in reviewed or sid not in pairs or None in row
                or any(row[key] != pairs[sid][key] for key in required if not key.startswith("review_"))):
            raise wc.WorkflowError("RECHECK_INVALID", f"{sid}: unknown, repeated or mismatched review identity")
        changes = {side: row[f"review_{side}"] for side in ("left", "right") if row[f"review_{side}"] != ""}
        if not changes or any(value not in ("PASS", "FAIL", "UNKNOWN") for value in changes.values()):
            raise wc.WorkflowError("RECHECK_INVALID", f"{sid}: give PASS, FAIL or UNKNOWN for each reviewed side")
        reviewed[sid] = changes
    if not reviewed:
        raise wc.WorkflowError("RECHECK_INVALID", "no reviewed pieces")
    left, right = ({sid: reviewed.get(sid, {}).get(side, pair[side]) for sid, pair in pairs.items()}
                   for side in ("left", "right"))
    return {"scope": "diagnostic subset only", "sha256": wc.sha256_bytes(raw), "reviewed": reviewed,
            "mixed_counts": paired_counts(left, right)}


def compare_paired(left, right, *, commitment=None, commitment_sha256=None, recheck=None):
    """Compare already evaluated, physically identical draws of two designs, keyed by sample ID."""
    from .. import tolerance_groups
    from .holdout import verify_commitment
    from .tolerance_results import read_results

    a, b = read_results(left), read_results(right)
    seal = verify_commitment([a, b], commitment, commitment_sha256)
    check = tolerance_groups.compare_physical_samples(a["physical"], b["physical"])
    if not check["pairable"]:
        raise wc.WorkflowError("PAIR_MISMATCH", "the two physical sample sets differ", differences=check)
    if any(wc.canonical_json(a[key]) != wc.canonical_json(b[key])
           for key in ("criteria", "engine", "catalog", "evaluator")):
        raise wc.WorkflowError("PAIR_MISMATCH", "sources, targets, compensation, budget, evaluator, Engine or catalog differ")
    decision = a["decision"]
    pairs = {}
    for sid, old in a["pieces"].items():
        new = b["pieces"][sid]
        if old["identity"]["physical_sha256"] != new["identity"]["physical_sha256"]:
            raise wc.WorkflowError("PAIR_MISMATCH", f"{sid}: the realized perturbations differ")
        for stage, sources in old["sources"].items():
            if stage in new["sources"] and new["sources"][stage] != sources:
                raise wc.WorkflowError("PAIR_MISMATCH", f"{sid}: the actual sources differ at {stage}")
        before, after = (item["decisions"][decision] or "UNKNOWN" for item in (old, new))
        pairs[sid] = {"sample_id": sid, "physical_sha256": old["identity"]["physical_sha256"],
                      "left_record_sha256": old["identity"]["record_sha256"],
                      "right_record_sha256": new["identity"]["record_sha256"],
                      "left": before, "right": after, "transition": transition(before, after)}
    primary = paired_counts({sid: row["left"] for sid, row in pairs.items()},
                            {sid: row["right"] for sid, row in pairs.items()})
    return {"status": "COMPLETED", "kind": "opensci-example.tolerance-comparison", "primary": primary,
            "cohort": a["physical"]["cohort"], "seed": a["physical"]["seed"], "commitment_sha256": seal,
            "criteria": a["criteria"], "pairing": check,
            "inputs": [{key: item[key] for key in ("project_sha256", "summary_sha256", "engine", "catalog", "evaluator")}
                       for item in (a, b)],
            "pairs": list(pairs.values()),
            "diagnostic": _diagnostic(pairs, recheck) if recheck is not None else None}
