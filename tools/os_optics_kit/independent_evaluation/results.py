"""One anonymous document per prescription and condition.

``result`` keeps the nominal reading, every unit of the batch and their counts together for one prescription, so a
nominal success of one design is never joined to the yield of another. It names keys, digests, values and codes only:
no path, no text of a Project, no message of a reader. The value in every direction stays in the evaluation folder.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from .. import workflow_common as wc
from .contract import POSITIONS, RESULT, joint, refuse
from .store import attempts, current, guard, load, pending, record_path, separate

SUMMARY = "os-optics-kit.independent-evaluation-summary.v1"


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


COST = ("cpu_us", "wall_us", "reader_cpu_us", "reader_wall_us", "bytes_written", "attempts", "interrupted_attempts")


def _cost(folder: Path, history: dict[str, list[dict]], imported: dict) -> dict:
    """All finished attempts, repeats included. An attempt that died with its process has no reading of its time.

    Time runs from step to step and ``reader`` is the part spent in the reader. Bytes are those of every record and
    evidence file as it was written.
    """
    records = [record for step in history.values() for record in step]
    rows = [r for r in records if r.get("cost", {}) is not None]
    finished = [r["cost"] for r in rows if r["state"] == "FINISHED"]
    lost = len(rows) - len(finished)
    written = sum(record_path(folder, r["job"], r["step"], r["attempt"]).stat().st_size for r in records)
    return {"import": imported, **{k: sum(c[k] for c in finished) for k in ("cpu_us", "wall_us")},
            **{"reader_" + k: sum(c["reader"][k] for c in finished) for k in ("cpu_us", "wall_us")},
            "bytes_written": written + sum(c["bytes_before_record"] for c in finished),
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


def _positions(condition: dict, rows: list[dict]) -> dict:
    """Sensor positions of the whole evaluation. Those of a step not taken, or cut short, were not reached."""
    travel, batch = condition["compensation"], condition["batch"]
    planned = 1 + (batch["count"] if batch else 0) * (2 * travel["steps_per_side"] + 1 if travel else 1)
    found = {k: sum(row["numerical"]["positions"][k] for row in rows) for k in POSITIONS[1:-1]}
    reached = sum(found.values())
    return {"planned": planned, "reached": reached, **found}


def document(evaluation: dict, folder: Path, entry: dict, *, grid: bool = False) -> dict:
    """``grid``: with the value in every direction, for ``compare``."""
    m = evaluation["manifest"]
    condition, job = m["conditions"][entry["condition"]], evaluation["jobs"][entry["job"]]
    history = attempts(folder, entry["job"])
    done = current(history)
    nominal = _public(folder, done["nominal"]) if "nominal" in done else None
    units = [{"unit": int(step[1:]), **_public(folder, done[step])} for step in sorted(done, key=lambda s: (len(s), s))
             if step != "nominal"]
    batch = condition["batch"]
    robust = _robust(condition, units, nominal) if batch else None
    rows = ([nominal] if nominal else []) + units
    if not grid:
        for row in rows:
            del row["grid"]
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
                         "positions": _positions(condition, rows)},
            "cost": _cost(folder, history, entry["cost"]), "units": units}


def find_entry(evaluation: dict, key: str, condition: str) -> dict:
    for entry in evaluation["entries"]:
        if (entry["key"], entry["condition"]) == (key, condition):
            return entry
    raise refuse("ENTRY_UNKNOWN", "this prescription and condition were not queued", key=key, condition=condition)


def result(folder: str | Path, key: str, condition: str) -> dict:
    """The document of one queued prescription under one condition, complete or not."""
    folder = Path(folder)
    guard(folder)
    evaluation = load(folder)
    return document(evaluation, folder, find_entry(evaluation, key, condition))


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
        made = document(evaluation, folder, entry)
        states[made["state"]] += 1
        costs[entry["job"]] = made["cost"]
        name = f"{entry['condition']}/{entry['key']}.json"
        files[name] = wc.sha256_file(wc.write_json(target / name, made))
    first = evaluation["import_cost"]
    total: dict = {k: sum(c[k] for c in costs.values()) for k in COST}
    total["complete"] = all(c["complete"] for c in costs.values())
    summary = {"schema": SUMMARY, "manifest_sha256": wc.canonical_digest(evaluation["manifest"]),
               "synthetic": evaluation["manifest"]["producer"]["kind"] == "synthetic", "entries": len(files),
               "evaluations": len(costs), "states": dict(sorted(states.items())),
               "cost": {"import": first, **total}, "files": files}
    wc.write_json(target / "summary.json", summary)
    return {"status": "INCOMPLETE" if states["INCOMPLETE"] else "COMPLETED", "out": target.as_posix(),
            **{k: summary[k] for k in ("synthetic", "entries", "evaluations", "states")}}
