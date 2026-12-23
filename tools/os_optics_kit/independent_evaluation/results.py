"""One anonymous document per prescription and condition, and paired comparisons of two conditions.

``result`` keeps the nominal reading, every unit of the batch and their counts together for one prescription, so a
nominal success of one design is never joined to the yield of another. It names keys, digests, values and codes only:
no path, no text of a Project, no message of a reader. ``compare`` pairs the units two conditions share.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from ..study.pairing import paired_counts
from .contract import RESULT, number, refuse
from .store import attempts, current, guard, load, pending, separate

SUMMARY = "os-optics-kit.independent-evaluation-summary.v1"
COMPARISON = "os-optics-kit.independent-evaluation-comparison.v1"
#: Agreement of two conditions, unless the evaluator states another rule.
POLICY = {"max_flips": 0, "fraction": 0.95, "mtf_tolerance": 0.005, "illumination_tolerance": 0.01}


def joint(*outcomes: str) -> str:
    """FAIL when one fails, PASS when all pass, else UNKNOWN."""
    return "FAIL" if "FAIL" in outcomes else "PASS" if outcomes and set(outcomes) == {"PASS"} else "UNKNOWN"


def _count(outcomes: list[str], planned: int) -> dict:
    passed, failed = outcomes.count("PASS"), outcomes.count("FAIL")
    return {"planned": planned, "passed": passed, "failed": failed, "unknown": planned - passed - failed}


def _gate(counts: dict, least: int | None) -> str:
    if least is None:
        return "UNKNOWN"
    return "PASS" if counts["passed"] >= least else (
        "FAIL" if counts["passed"] + counts["unknown"] < least else "UNKNOWN")


def _robust(condition: dict, units: list[dict], nominal: dict | None) -> dict:
    planned = condition["batch"]["count"]
    counts = _count([u["outcome"] for u in units], planned)
    unknown = Counter(u["status"] for u in units if u["outcome"] == "UNKNOWN")
    left = planned - len(units)
    if left:
        unknown["NOMINAL_FAILED" if nominal and nominal["outcome"] == "FAIL" else
                "NOMINAL_UNSUPPORTED" if nominal and nominal["status"] == "UNSUPPORTED" else "NOT_MEASURED_YET"] = left
    row = {"counts": counts, "unknown_by": dict(sorted(unknown.items())),
           "pass_bounds": [counts["passed"], counts["passed"] + counts["unknown"]],
           "min_passes": condition["min_passes"], "gate": _gate(counts, condition["min_passes"])}
    if condition["compensation"]:
        row["original_counts"] = _count([u["original"]["outcome"] for u in units], planned)
    return row


def _cost(history: dict[str, list[dict]], imported: dict) -> dict:
    """All finished attempts, repeats included. An attempt that died with its process has no reading of its cost."""
    rows = [record for step in history.values() for record in step if record.get("cost", {}) is not None]
    finished = [r["cost"] for r in rows if r["state"] == "FINISHED"]
    lost = len(rows) - len(finished)
    return {"import": imported, "cpu_us": sum(c["cpu_us"] for c in finished),
            "wall_us": sum(c["wall_us"] for c in finished), "bytes_written": sum(c["bytes_written"] for c in finished),
            "attempts": len(rows), "interrupted_attempts": lost, "complete": lost == 0}


def _public(folder: Path, record: dict) -> dict:
    """The checked reading and the digest of its evidence, which must still be there when it was kept."""
    kept = record["evidence"]
    if kept and kept["kept"]:
        path = folder / "jobs" / record["job"] / "evidence" / f"{record['step']}.{record['attempt']}.json"
        if not path.is_file() or wc.sha256_file(path) != kept["sha256"]:
            raise refuse("EVIDENCE_CHANGED", "kept evidence is missing or was edited", job=record["job"],
                         step=record["step"])
    return {**record["reading"], "evidence_sha256": kept["sha256"] if kept else None}


def _result(evaluation: dict, folder: Path, entry: dict) -> dict:
    m = evaluation["manifest"]
    condition, job = m["conditions"][entry["condition"]], evaluation["jobs"][entry["job"]]
    history = attempts(folder, entry["job"])
    done = current(history)
    nominal = _public(folder, done["nominal"]) if "nominal" in done else None
    units = [{"unit": int(step[1:]), **_public(folder, done[step])} for step in sorted(done, key=lambda s: (len(s), s))
             if step != "nominal"]
    batch = condition["batch"]
    robust = _robust(condition, units, nominal) if batch else None
    positions: Counter[str] = Counter()
    for row in ([nominal] if nominal else []) + units:
        positions.update(row["numerical"]["positions"])
    target = nominal["target"] if nominal else "UNKNOWN"
    gate = robust["gate"] if robust else "UNKNOWN"
    return {"schema": RESULT, "key": entry["key"], "condition": entry["condition"],
            "condition_sha256": wc.canonical_digest(condition), "task": condition["task"], "evaluation": entry["job"],
            "synthetic": m["producer"]["kind"] == "synthetic", "producer": m["producer"], "software": m["software"],
            "reader": evaluation["reader"],
            "materials": condition["materials"], "compensation": condition["compensation"],
            "batch": batch and {"namespace": batch["namespace"], "count": batch["count"],
                                "sha256": wc.canonical_digest(batch["table"])},
            "identity": {"prescription": job["prescription"], "method": job["method"],
                         "physical_key": entry["physical_key"],
                         "project_sha256": entry["project_sha256"], "project_hash": entry["project_hash"],
                         "engine_input_hash": entry["engine_input_hash"], "notices": entry["notices"]},
            "checks": {"key": entry["key_check"], "producer": "DECLARED",
                       "materials": "VERIFIED" if entry["materials_checked"] else "UNCHECKED",
                       "software": "VERIFIED" if None not in m["software"].values() else "UNCHECKED"},
            "state": "INCOMPLETE" if pending(condition, history) else "COMPLETE",
            "nominal": nominal, "robust": robust,
            "joint": {"nominal": nominal["outcome"] if nominal else "UNKNOWN", "nominal_target": target,
                      "robust": gate, "delivery": joint(target, gate)},
            "coverage": {"units_measured": sum(u["status"] == "MEASURED" for u in units),
                         "units_planned": batch["count"] if batch else 0,
                         "positions_measured": positions["measured"], "positions_reached": positions["planned"]},
            "cost": _cost(history, entry["cost"]), "units": units}


def _entry(evaluation: dict, key: str, condition: str) -> dict:
    for entry in evaluation["entries"]:
        if (entry["key"], entry["condition"]) == (key, condition):
            return entry
    raise refuse("ENTRY_UNKNOWN", "this prescription and condition were not queued", key=key, condition=condition)


def result(folder: str | Path, key: str, condition: str) -> dict:
    """The document of one queued prescription under one condition, complete or not."""
    folder = Path(folder)
    guard(folder)
    evaluation = load(folder)
    return _result(evaluation, folder, _entry(evaluation, key, condition))


def export(folder: str | Path, out: str | Path) -> dict:
    """Write ``<condition>/<key>.json`` for every entry and ``summary.json`` to a new folder, for the analyst.

    Shared evaluations cost once in the summary, whatever number of entries reads them.
    """
    folder, out = Path(folder), Path(out)
    guard(folder, out)
    separate(out, folder)
    beside = out.resolve().parent
    if beside.is_dir() and any((item / "project.json").is_file() for item in beside.iterdir()):
        raise refuse("OUTPUT_IS_INPUT", "keep the results outside a folder of submitted prescriptions")
    evaluation = load(folder)
    target = wc.prepare_output(out, False)
    states: Counter[str] = Counter()
    costs: dict[str, dict] = {}
    files = {}
    for entry in evaluation["entries"]:
        document = _result(evaluation, folder, entry)
        states[document["state"]] += 1
        costs[entry["job"]] = document["cost"]
        name = f"{entry['condition']}/{entry['key']}.json"
        files[name] = wc.sha256_file(wc.write_json(target / name, document))
    first = evaluation["import_cost"]
    total = {k: sum(c[k] for c in costs.values()) for k in ("cpu_us", "wall_us", "bytes_written", "attempts",
                                                            "interrupted_attempts")}
    total["complete"] = all(c["complete"] for c in costs.values())
    summary = {"schema": SUMMARY, "manifest_sha256": wc.canonical_digest(evaluation["manifest"]),
               "synthetic": evaluation["manifest"]["producer"]["kind"] == "synthetic", "entries": len(files),
               "evaluations": len(costs), "states": dict(sorted(states.items())),
               "cost": {"import": first, **total}, "files": files}
    wc.write_json(target / "summary.json", summary)
    return {"status": "INCOMPLETE" if states["INCOMPLETE"] else "COMPLETED", "out": target.as_posix(),
            **{k: summary[k] for k in ("synthetic", "entries", "evaluations", "states")}}


# ------------------------------------------------------------------------------------------------- comparison

def _policy(value: dict | None) -> dict:
    policy = {**POLICY, **(value or {})}
    good = (policy.keys() == POLICY.keys() and type(policy["max_flips"]) is int and policy["max_flips"] >= 0
            and all(number(policy[k]) and policy[k] >= 0 for k in policy) and 0 < policy["fraction"] <= 1)
    if not good:
        raise refuse("BAD_ARGUMENT", f"a comparison policy sets {sorted(POLICY)}")
    return policy


def _delta(a: float, b: float) -> Decimal:
    return abs(Decimal(str(a)) - Decimal(str(b)))


def _settled(reading: dict) -> bool:
    return reading["status"] == "MEASURED" and reading["numerical"]["converged"] is not False


def _certainty(unit: dict) -> str:
    """Whether the unit's best MTF is settled, impossible to have, or open."""
    if unit["compensated"]:
        return unit["compensated"]["certainty"]
    if unit["status"] == "PHYSICAL_VETO":
        return "INFEASIBLE"
    return "KNOWN" if _settled(unit) and unit["original"]["values"]["min_mtf"] is not None else "UNKNOWN"


def _pair(left: dict, right: dict, policy: dict) -> dict:
    """Two conditions of one prescription. A difference is certain, agreement needs every pair resolved."""
    differs, open_ = [], []
    a, b = left["nominal"], right["nominal"]
    nominal: dict[str, Any] = {}
    if a is None or b is None:
        open_.append("NOMINAL_MISSING")
    else:
        for name in ("outcome", "target"):
            if "UNKNOWN" in (a[name], b[name]):
                open_.append("NOMINAL_UNRESOLVED")
            elif a[name] != b[name]:
                differs.append("NOMINAL_" + name.upper())
        for name, key in (("min_mtf", "mtf_tolerance"), ("min_relative_illumination", "illumination_tolerance")):
            pair = a["original"]["values"][name], b["original"]["values"][name]
            if None not in pair and _settled(a) and _settled(b):
                delta = _delta(*pair)
                nominal[name] = float(delta)
                if delta > Decimal(str(policy[key])):
                    differs.append("NOMINAL_" + name.upper())
    report: dict = {"nominal": nominal, "units": None}
    if left["robust"] or right["robust"]:
        rows = [{u["sample"]: u for u in side["units"] if u["sample"] is not None} for side in (left, right)]
        shared = sorted(rows[0].keys() & rows[1].keys())
        for sample in shared:
            one, two = (side[sample]["assembly"] for side in rows)
            if one is not None and two is not None and one != two:
                raise refuse("PAIR_MISMATCH", "a shared sample names two assemblies", key=left["key"], sample=sample)
        planned = [side["robust"]["counts"]["planned"] if side["robust"] else 0 for side in (left, right)]
        if planned[0] != planned[1] or len(shared) != planned[0]:
            open_.append("UNITS_MISSING")
        flips = 0
        counts = None
        if shared:
            counts = paired_counts(*({s: side[s]["outcome"] for s in shared} for side in rows))
            flips = counts["gain"] + counts["loss"]
            if counts["unknown"]:
                open_.append("UNITS_UNRESOLVED")
        if flips > policy["max_flips"]:
            differs.append("UNIT_FLIPS")
        gaps, uncertain, infeasible = {}, 0, 0
        for sample in shared:
            both = [side[sample] for side in rows]
            states = [_certainty(unit) for unit in both]
            values = [(unit["compensated"] or unit["original"])["values"]["min_mtf"] for unit in both]
            if "INFEASIBLE" in states:
                infeasible += 1
            elif states != ["KNOWN", "KNOWN"] or None in values:
                uncertain += 1
            else:
                gaps[sample] = _delta(*values)
        within = sum(g <= Decimal(str(policy["mtf_tolerance"])) for g in gaps.values())
        if not gaps:
            open_.append("NO_COMPARABLE_READING")
        # Units still open could all agree. Only a shortfall that survives them is a difference.
        spare = max(planned) - len(shared) + uncertain
        if gaps and within + spare < Decimal(str(policy["fraction"])) * (len(gaps) + spare):
            differs.append("UNIT_MTF")
        if uncertain:
            open_.append("UNITS_UNRESOLVED")
        gates = [side["robust"]["gate"] if side["robust"] else "UNKNOWN" for side in (left, right)]
        if "UNKNOWN" not in gates and gates[0] != gates[1]:
            differs.append("ROBUST_GATE")
        report["units"] = {"paired": len(shared), "planned": planned, "decisions": counts, "comparable": len(gaps),
                           "within": within, "infeasible": infeasible, "unresolved": uncertain,
                           "largest_mtf_difference": float(max(gaps.values())) if gaps else None, "gates": gates}
    elif "min_mtf" not in nominal:
        open_.append("NO_COMPARABLE_READING")
    state = "DIFFERS" if differs else "UNRESOLVED" if open_ else "AGREES"
    return {"state": state, "differs": sorted(set(differs)), "open": sorted(set(open_)), **report}


def compare(folder: str | Path, left: str, right: str, policy: dict | None = None) -> dict:
    """Pair every prescription measured under both conditions, for a field, pupil or focus grid check.

    ``AGREES`` needs no more decision flips than the policy allows, the stated fraction of comparable MTFs within the
    tolerance, equal nominal and yield decisions, and nothing unresolved.
    It is never given without a comparable reading.
    """
    folder = Path(folder)
    guard(folder)
    evaluation = load(folder)
    rule = _policy(policy)
    sides = [{e["key"]: e for e in evaluation["entries"] if e["condition"] == name} for name in (left, right)]
    keys = sorted(sides[0].keys() & sides[1].keys())
    if left == right or not keys:
        raise refuse("PAIR_MISMATCH", "name two conditions that share a prescription")
    rows = {key: _pair(_result(evaluation, folder, sides[0][key]), _result(evaluation, folder, sides[1][key]), rule)
            for key in keys}
    states = {row["state"] for row in rows.values()}
    state = "DIFFERS" if "DIFFERS" in states else "UNRESOLVED" if "UNRESOLVED" in states else "AGREES"
    return {"schema": COMPARISON, "state": state, "left": left, "right": right, "policy": rule,
            "synthetic": evaluation["manifest"]["producer"]["kind"] == "synthetic",
            "unpaired": len(sides[0].keys() ^ sides[1].keys()), "prescriptions": rows}
