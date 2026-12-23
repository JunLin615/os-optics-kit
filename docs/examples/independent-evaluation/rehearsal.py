"""Rehearse an independent evaluation with real native Projects and synthetic readings.

    python docs/examples/independent-evaluation/rehearsal.py --out run-rehearsal [--task wide]

``SyntheticReader`` answers from a table of planned outcomes. It traces nothing: every exported result says
``synthetic``, and its numbers predict nothing about the Projects. It rehearses the queue: repeated submissions, an
interruption, batches of 32, 128 and 128 units, and the checks of the sampling on development and validation units:
4 with 8 focus steps per side, 17 with 37 field directions, and 64 with 128 pupil samples. Each condition has one
pupil density, so no reading claims that two were compared.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict, dataclass
import functools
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
RADII = {17: [0, 0.4, 0.7, 0.85, 1], 37: [0, 0.2, 0.4, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 1]}
AZIMUTHS = [0, 90, 180, 270]


@dataclass(frozen=True)
class Planned:
    """What the synthetic reader says about one Project: ``passed`` units pass, then ``unknown`` stay open."""

    passed: int = 128
    unknown: int = 0
    nominal: str = "PASS"
    target: str = "PASS"


@functools.lru_cache(maxsize=256)
def readings(best: float, travel: tuple[float, int] | None, radii: tuple, density: int, moved: bool,
             limit: float) -> dict:
    """Invented values in every direction at every position, best half way along the positive travel."""
    places = [(r, az) for r in radii for az in (AZIMUTHS if r else [0])]
    half, steps = travel or (0, 1)
    positions = []
    for step in range(-steps, steps + 1) if travel else (0,):
        x = step / steps if travel else 0.5
        level = max(0.01, best * (1 - 4 * abs(x - 0.5) / 3) + (0.0005 if density > 64 else 0))
        if moved and x == 0.375:  # the best position lies between two coarse steps
            level = best + 0.002
        rows = [[round(level + 0.1 * (1 - r) + (0.02 if az != 270 or axis else 0) - (0.006 if r == 0.95 else 0), 6)
                 for axis in (0, 1)] for r, az in places]
        good = min(map(min, rows)) >= limit
        positions.append({"shift_mm": x * half / 1000 if travel else 0.0, "state": "MEASURED",
                          "outcome": "PASS" if good else "FAIL", "reasons": [] if good else ["MTF"],
                          "pupil_samples": density, "mtf": rows,
                          "relative_illumination": [round(1 - 0.4 * r, 6) for r, _ in places],
                          "distortion": [round(0.01 * r, 6) for r, _ in places]})
    return {"directions": [{"field": f"f{i:03d}", "r": r, "azimuth_deg": az,
                            "axes": ["radial", "perpendicular"] if r else ["x", "y"]}
                           for i, (r, az) in enumerate(places)], "positions": positions}


def state(grid: dict, position: dict) -> dict:
    """What a reading says about one position of its grid."""
    i, pair = min(enumerate(position["mtf"]), key=lambda row: min(row[1]))
    place = grid["directions"][i]
    return {"outcome": position["outcome"], "reasons": position["reasons"],
            "values": {"min_mtf": min(pair), "ttl_mm": 95.0 + position["shift_mm"],
                       "min_relative_illumination": min(position["relative_illumination"]),
                       "max_distortion": max(position["distortion"])},
            "worst": {**{k: place[k] for k in ("field", "r", "azimuth_deg")}, "axis": place["axes"][pair.index(min(pair))]}}


class SyntheticReader:
    producer = SYNTHETIC

    def __init__(self, planned: dict[str, Planned]) -> None:
        self.planned = planned  # canonical digest of a Project -> its plan
        self.calls: list[tuple[str, int | None]] = []

    @property
    def configuration(self) -> dict:
        """The plans decide every reading. The calls are only counted."""
        return {"planned": {digest: asdict(plan) for digest, plan in self.planned.items()}}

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
        profile = condition["profile"]
        grid = readings(0.45, None, tuple(profile["field_radii"]), profile["pupil_samples"][-1], False,
                        profile["base_min_mtf"])
        return {"status": "MEASURED", "outcome": "PASS", "target": plan.target, "sample": None, "assembly": digest,
                "original": state(grid, grid["positions"][0]), "numerical": _numerical(1, profile), "reasons": [],
                "detail": None, "evidence": None, "grid": grid}

    def unit(self, project: dict, condition: dict, index: int) -> dict:
        digest, plan = self._plan(project, index)
        table, travel, profile = condition["batch"]["table"], condition["compensation"], condition["profile"]
        sample = wc.canonical_digest([table["name"], table["seed"], index])  # the paired draw, equal for every Project
        assembly = wc.canonical_digest([digest, sample])
        if plan.passed <= index < plan.passed + plan.unknown:
            return blank("UNKNOWN", ["NOT_CONVERGED"], condition, unit=True, sample=sample, assembly=assembly,
                         reached=True)
        half = travel and (travel["half_stroke_um"], travel["steps_per_side"])
        grid = readings(0.30 if index < plan.passed else 0.12, half, tuple(profile["field_radii"]),
                        profile["pupil_samples"][-1], index % 3 == 0, profile["base_min_mtf"])
        states = [state(grid, position) for position in grid["positions"]]
        best = max(range(len(states)), key=lambda i: states[i]["values"]["min_mtf"])
        original, judged, moved = states[len(states) // 2], states[best], None
        if travel:
            mtf, shift = judged["values"]["min_mtf"], grid["positions"][best]["shift_mm"]
            moved = {**judged, "shift_mm": shift, "certainty": "KNOWN", "at_limit": best in (0, len(states) - 1),
                     "best_mtf_bounds": [mtf, mtf]}
        return {"status": "MEASURED", "outcome": judged["outcome"], "sample": sample, "assembly": assembly,
                "original": original, "compensated": moved, "numerical": _numerical(len(states), profile),
                "reasons": judged["reasons"], "detail": None, "evidence": None, "grid": grid}


def _numerical(positions: int, profile: dict) -> dict:
    densities = profile["pupil_samples"]
    return {"converged": True if len(densities) > 1 else None, "pupil_samples": densities, "positions": {
        "planned": positions, "measured": positions, "vetoed": 0, "unknown": 0, "unreached": 0}}


def condition(task: str, namespace: str, steps: int, *, count: int | None = None, fields: int = 17,
              pupil: int = 64) -> dict:
    """One evaluator-owned condition. The profile is a placeholder with the sampling and an invented limit."""
    size = count or BATCHES[namespace]
    return {"task": {"id": task, "revision": "rehearsal-1"},
            "profile": {"schema": "rehearsal-profile", "task": task, "field_radii": RADII[fields],
                        "azimuths_deg": AZIMUTHS, "pupil_samples": [pupil], "base_min_mtf": 0.16},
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
        for namespace in BATCHES:
            made = {"n4": condition(task, namespace, 4)}
            if namespace != "sealed":  # the sampling is settled before a sealed unit is read
                made.update({"n8": condition(task, namespace, 8), "fields": condition(task, namespace, 4, fields=37),
                             "pupil": condition(task, namespace, 4, pupil=128)})
            for suffix, item in made.items():
                conditions[f"{task}-{namespace}-{suffix}"] = item
                queue += [(key, f"{task}-{namespace}-{suffix}") for key in keys] * 2  # every design is submitted twice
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
    checks = {f"{task}-{batch}-{other}": ie.compare(folder, f"{task}-{batch}-n4", f"{task}-{batch}-{other}")["state"]
              for task in tasks for batch in ("development", "validation") for other in ("n8", "fields", "pupil")}
    return {"status": last["status"], "synthetic": True, "first_run": first["steps_done"],
            "second_run": last["steps_done"],
            "reader_calls": len(reader.calls), "queued": last["queued"], "evaluations": last["evaluations"],
            "exported": exported["entries"], "sealed": gates, "sampling_checks": checks}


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
