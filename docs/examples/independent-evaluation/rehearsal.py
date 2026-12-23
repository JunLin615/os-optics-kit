"""Rehearse an independent evaluation with real native Projects and synthetic readings.

    python docs/examples/independent-evaluation/rehearsal.py --out run-rehearsal [--task wide]

``SyntheticReader`` answers from a table of planned outcomes. It traces nothing: every exported result says
``synthetic``, and its numbers predict nothing about the Projects. It rehearses the queue: repeated submissions, an
interruption, batches of 32, 128 and 128 units, and the comparison of 4 with 8 focus steps per side.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
import sys

from os_optics_kit import independent_evaluation as ie, workflow_common as wc
from os_optics_kit.independent_evaluation.contract import blank

SEED_PROJECT = Path(__file__).resolve().parents[3] / "cases" / "achromatic-imaging" / "project.json"
SYNTHETIC = {"kind": "synthetic", "name": "rehearsal", "revision": "1", "wheel_sha256": None}
UNDECLARED = {"engine_version": None, "engine_build_id": None, "kit_version": None, "kit_source_sha256": None}
#: Travel per side in micrometres, only to scale the synthetic shifts.
TASKS = {"wide": 120, "compact": 12, "tele": 300}
BATCHES = {"development": 32, "validation": 128, "sealed": 128}


@dataclass(frozen=True)
class Planned:
    """What the synthetic reader says about one Project: ``passed`` units pass, then ``unknown`` stay open."""

    passed: int = 128
    unknown: int = 0
    nominal: str = "PASS"
    target: str = "PASS"


class SyntheticReader:
    producer = SYNTHETIC

    def __init__(self, planned: dict[str, Planned]) -> None:
        self.planned = planned  # canonical digest of a Project -> its plan
        self.calls: list[tuple[str, int | None]] = []

    def identify(self, project: dict, condition: dict) -> dict:
        return {"prescription": wc.canonical_digest(project), "method": "PROJECT_BYTES", "physical_key": None,
                "project_hash": None, "engine_input_hash": None, "materials_checked": False}

    def _plan(self, project: dict, index: int | None) -> tuple[str, Planned]:
        digest = wc.canonical_digest(project)
        self.calls.append((digest, index))
        return digest, self.planned.get(digest, Planned())

    def nominal(self, project: dict, condition: dict) -> dict:
        digest, plan = self._plan(project, None)
        if plan.nominal != "PASS":
            status = "PHYSICAL_VETO" if plan.nominal == "FAIL" else "UNKNOWN"
            return blank(status, ["REHEARSED"], condition, unit=False, assembly=digest)
        state = {"outcome": "PASS", "worst": WORST, "reasons": [],
                 "values": {"min_mtf": 0.45, "ttl_mm": 95.0, "min_relative_illumination": 0.6}}
        return {"status": "MEASURED", "outcome": "PASS", "target": plan.target, "sample": None, "assembly": digest,
                "original": state, "numerical": _numerical(1), "reasons": [], "detail": None, "evidence": None}

    def unit(self, project: dict, condition: dict, index: int) -> dict:
        digest, plan = self._plan(project, index)
        table, travel = condition["batch"]["table"], condition["compensation"]
        sample = wc.canonical_digest([table["name"], table["seed"], index])  # the paired draw, equal for every Project
        assembly = wc.canonical_digest([digest, sample])
        if plan.passed <= index < plan.passed + plan.unknown:
            return blank("UNKNOWN", ["NOT_CONVERGED"], condition, unit=True, sample=sample, assembly=assembly)
        good = index < plan.passed
        n = travel["steps_per_side"]
        # The best position lies between two coarse steps, so doubling the steps moves the reading slightly.
        fine = 0.002 if n >= 8 and index % 3 == 0 else 0.0
        moved = {"outcome": "PASS" if good else "FAIL", "worst": WORST, "reasons": [] if good else ["MTF"],
                 "values": {"min_mtf": (0.30 if good else 0.12) + fine,
                            "ttl_mm": 95.0 + travel["half_stroke_um"] / 2000},
                 "shift_mm": travel["half_stroke_um"] / 2000, "certainty": "KNOWN", "at_limit": False}
        mtf = moved["values"]["min_mtf"]
        unmoved = {"outcome": "FAIL", "values": {"min_mtf": 0.10, "ttl_mm": 95.0}, "worst": WORST, "reasons": ["MTF"]}
        return {"status": "MEASURED", "outcome": moved["outcome"], "sample": sample, "assembly": assembly,
                "original": unmoved, "compensated": {**moved, "best_mtf_bounds": [mtf, mtf]},
                "numerical": _numerical(2 * n + 1), "reasons": moved["reasons"], "detail": None, "evidence": None}


WORST = {"field": "f016", "r": 1, "azimuth_deg": 270, "axis": "radial"}


def _numerical(positions: int) -> dict:
    return {"converged": True, "pupil_samples": [64, 128],
            "positions": {"planned": positions, "measured": positions, "vetoed": 0, "unknown": 0}}


def condition(task: str, namespace: str, steps: int, *, count: int | None = None) -> dict:
    """One evaluator-owned condition. The profile is a placeholder that only identifies the rehearsal."""
    size = count or BATCHES[namespace]
    return {"task": {"id": task, "revision": "rehearsal-1"}, "profile": {"schema": "rehearsal-profile", "task": task},
            "materials": None, "batch": {"namespace": namespace, "count": size, "table": {
                "name": f"{task}-{namespace}", "namespace": namespace, "count": size,
                "seed": 100 * sorted(TASKS).index(task) + sorted(BATCHES).index(namespace)}},
            "compensation": {"half_stroke_um": TASKS[task], "steps_per_side": steps},
            "min_passes": 52 if size >= 52 else None}


def manifest(conditions: dict, queue: list[tuple[str, str]]) -> dict:
    return {"schema": ie.MANIFEST, "software": UNDECLARED, "producer": SYNTHETIC, "keys": "OPAQUE",
            "conditions": conditions, "queue": [{"key": key, "condition": name} for key, name in queue]}


def submissions(folder: Path, count: int) -> dict[str, dict]:
    """Different native Projects under opaque keys: a public case with its detector moved a little."""
    seed = json.loads(SEED_PROJECT.read_text(encoding="utf-8"))
    projects = {}
    for i in range(count):
        project = deepcopy(seed)
        project["observations"][0]["pose"]["position_mm"][0] += 0.01 * i
        key = "p" + wc.canonical_digest(["rehearsal", i])[:16]
        wc.write_json(folder / key / "project.json", project)
        projects[key] = project
    return projects


def rehearse(out: Path, tasks: list[str]) -> dict:
    projects = submissions(out / "prescriptions", 3)
    keys = list(projects)
    plans = [Planned(passed=52, unknown=1), Planned(passed=51, unknown=1), Planned(passed=51)]
    reader = SyntheticReader({wc.canonical_digest(projects[k]): p for k, p in zip(keys, plans)})
    conditions, queue = {}, []
    for task in tasks:
        for namespace, steps in (("development", 4), ("development", 8), ("validation", 4), ("validation", 8),
                                 ("sealed", 4)):
            name = f"{task}-{namespace}-n{steps}"
            conditions[name] = condition(task, namespace, steps)
            queue += [(key, name) for key in keys] * 2  # every design is submitted twice
    folder = out / "evaluation"
    ie.create(manifest(conditions, queue), out / "prescriptions", folder, reader)
    first = ie.run(folder, reader, max_steps=100, durable=False)
    last = ie.run(folder, reader, durable=False)
    exported = ie.export(folder, out / "results")
    gates = {}
    for task in tasks:
        rows = [ie.result(folder, key, f"{task}-sealed-n4") for key in keys]
        gates[task] = [{"counts": r["robust"]["counts"], "gate": r["robust"]["gate"],
                        "delivery": r["joint"]["delivery"]} for r in rows]
    checks = {f"{task}-{batch}": ie.compare(folder, f"{task}-{batch}-n4", f"{task}-{batch}-n8")["state"]
              for task in tasks for batch in ("development", "validation")}
    return {"status": last["status"], "synthetic": True, "first_run": first["steps_done"],
            "second_run": last["steps_done"],
            "reader_calls": len(reader.calls), "queued": last["queued"], "evaluations": last["evaluations"],
            "exported": exported["entries"], "sealed": gates, "focus_steps_4_and_8": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True, help="new folder")
    parser.add_argument("--task", choices=sorted(TASKS), action="append", help="default: all three")
    args = parser.parse_args()
    wc.prepare_output(args.out, False)
    json.dump(rehearse(args.out, args.task or sorted(TASKS)), sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
