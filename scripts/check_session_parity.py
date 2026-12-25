"""Compare the session evaluator with run_project on the case study specs, and time the aspheric tolerance study.

Usage:
  python scripts/check_session_parity.py --out DIR [--samples N] [--only NAME ...] [--workers N]
  python scripts/check_session_parity.py --out DIR --aspheric-tolerance [--samples 64] [--workers 1]

Parity (default): every requirement-based study spec in cases/ (CASE_SPECS; the others are listed in EXCLUDED with
the reason) runs once with ``--evaluator run_project`` and once with ``--evaluator session``, plots and report off
(``--samples N`` caps a tolerance study's samples; the first N draws are the same). For each spec it reports the
``table.csv`` columns that differ outside the evaluator-dependent ones (``EVALUATOR_COLUMNS``), every sample record
pair that ``workflow_common.evaluator_differences`` does not find equal (and, for a compensated sample, its solve;
the exhausted budgets are compared here, without those only a capability the session did not compute exhausted),
and the ``summary.json`` paths that differ outside the evaluator-dependent ones (``summary_differences``). Values are
compared with ``==``: no tolerance. ``DIR/parity.json`` holds the report; exit 0 when every spec agrees, 1 otherwise.
The catalog-pinned beam-expander sweep is skipped (and reported) when no catalog release is installed.

``--aspheric-tolerance`` runs tests/data/tolerance_aspheric_64.json on cases/aspheric-lens/project.json with
``--evaluator session`` only (on os-optics 0.15.0 a run_project sample of this lens is a complete run of about six
minutes) and reports the execution seconds, the median per-sample run time, the load average and whether every
sample record has the nine spot targets with EXACT values. ``DIR/aspheric.json`` holds the report.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import importlib.util
import json
import os
from pathlib import Path
import re
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"
ASPHERIC_SPEC = ROOT / "tests" / "data" / "tolerance_aspheric_64.json"
EVALUATORS = ("run_project", "session")

#: name -> (tool, spec path relative to cases/, base). base: None (the spec's own design), "project" (the case's
#: project.json), ("edit", edits path relative to cases/) (the case's project.json with those edits applied), or
#: ("build", "achromatic-perturbed") (the case workflow's build function).
CASE_SPECS = {
    "beam-expander-l2-sweep": ("sweep", "beam-expander/studies/beam_expander_l2_sweep.json",
                               ("edit", "beam-expander/studies/beam_expander_swap_l2.json")),
    "polarization-hwp-wavelength-sweep": ("sweep", "polarization-control/studies/polarization_hwp_wavelength_sweep.json",
                                          ("edit", "polarization-control/studies/polarization_threshold.json")),
    "sensitivity-expander": ("sensitivity", "expansion-focus/studies/sensitivity_expander.json", None),
    "sensitivity-expander-band-edge": ("sensitivity", "expansion-focus/studies/sensitivity_expander_band_edge.json",
                                       None),
    "sensitivity-alignment": ("sensitivity", "mirror-alignment/studies/sensitivity_alignment.json", None),
    "sensitivity-polarization": ("sensitivity", "polarization-control/studies/sensitivity_polarization.json", None),
    "sensitivity-imaging": ("sensitivity", "achromatic-imaging/studies/sensitivity_imaging.json",
                            ("build", "achromatic-perturbed")),
    "tolerance-expander": ("tolerance", "expansion-focus/studies/tolerance_expander.json", None),
    "tolerance-expander-refocus": ("tolerance", "expansion-focus/studies/tolerance_expander_refocus.json", None),
    "tolerance-alignment": ("tolerance", "mirror-alignment/studies/tolerance_alignment.json", None),
    "tolerance-alignment-compensated": ("tolerance", "mirror-alignment/studies/tolerance_alignment_compensated.json",
                                        None),
    "tolerance-polarization": ("tolerance", "polarization-control/studies/tolerance_polarization.json", None),
    "tolerance-imaging": ("tolerance", "achromatic-imaging/studies/tolerance_imaging.json", "project"),
}
#: The other JSON files in cases/*/studies/ and why they are not compared here.
EXCLUDED = {
    "aspheric-lens/studies/full-stop-request.json": "an imaging request, not a study spec",
    "aspheric-lens/studies/optimize-aspheric.json": "an optimize spec (the optimize tool has no --evaluator)",
    "interop-optimization/studies/optimize-expander.json": "an optimize spec",
    "interop-optimization/studies/optimize-expander-infeasible.json": "an optimize spec",
    "three-group-zoom/studies/zoom.json": "a zoom spec (zoom --study has no --evaluator)",
    "three-group-zoom/studies/zoom_constrained.json": "a zoom spec",
    "beam-expander/studies/beam_expander_move_l2.json": "edit ops, not a study spec",
    "beam-expander/studies/beam_expander_swap_l2.json": "edit ops (the base of beam-expander-l2-sweep)",
    "polarization-control/studies/polarization_threshold.json": "edit ops (the base of the polarization sweep)",
    "expansion-focus/studies/compute_budget_default.json": "edit ops (compute budget)",
    "expansion-focus/studies/compute_budget_limited.json": "edit ops (compute budget)",
}
#: table.csv columns that depend on the evaluator (docs/en/studies.md, "Session evaluator"). ``budgets_exhausted``
#: does: a session record lists only the budgets of the parts it computed, so a budget that only a capability in its
#: ``evaluation.not_computed`` exhausted under run_project (the untraced-light probes, say) is not in its cell. The
#: table has no phases to tell those apart, so the column is compared on the records instead: ``record_differences``
#: (``workflow_common.evaluator_differences``) compares the exhausted budgets without those only a not-computed
#: capability exhausted. ``execution_outcome`` is not listed: PARTIAL means the primary trace, which every evaluator
#: computes, exhausted a budget. Plane power can be NOT_COMPUTED in a session. Compare it on the records,
#: where the capabilities that ran are known.
EVALUATOR_COLUMNS = frozenset({"result_hash", "run_dir", "seconds", "execution", "budgets_exhausted",
                               "observation_power_states",
                               "compensated:result_hash", "compensated:run_dir"})
#: summary.json keys (at any depth) that depend on the evaluator or on the run, not on the result.
EVALUATOR_SUMMARY_KEYS = frozenset({"run_dir", "seconds", "power_upper_bound_W", "evaluation", "rows", "paths",
                                    "plots", "report"})


def study_files():
    """Every JSON file in cases/*/studies/, relative to cases/."""
    return sorted(path.relative_to(CASES).as_posix() for path in CASES.glob("*/studies/*.json"))


@contextlib.contextmanager
def _on_path(folder):
    sys.path.insert(0, str(folder))
    try:
        yield
    finally:
        sys.path.remove(str(folder))


def achromatic_build():
    """``build(values)`` of the achromatic-imaging case workflow (cases/achromatic-imaging/workflow.py)."""
    from os_optics_kit import workflow_common as wc

    folder = CASES / "achromatic-imaging"
    with _on_path(folder):
        spec = importlib.util.spec_from_file_location("achromatic_imaging_workflow", folder / "workflow.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # type: ignore[union-attr]
    document = wc.read_json(folder / "project.json")
    return lambda values: module.perturbed(document, values)


def base_of(spec_path, base):
    """``{"base": document}`` / ``{"build": function}`` / ``{}`` for a CASE_SPECS base."""
    from os_optics_kit import workflow_common as wc
    from os_optics_kit.edit_project import apply_edits

    project = CASES / Path(spec_path).parts[0] / "project.json"
    if base is None:
        return {}
    if base == "project":
        return {"base": wc.read_json(project)}
    if base[0] == "edit":
        edits = wc.read_json(CASES / base[1])
        return {"base": apply_edits(wc.read_json(project), edits["ops"], validate=False)["project"]}
    if base == ("build", "achromatic-perturbed"):
        return {"build": achromatic_build()}
    raise ValueError(f"unknown base {base!r}")


def needs_catalog(name):
    return name == "beam-expander-l2-sweep"


def run_study(name, evaluator, out_dir, *, samples=None, workers=1, keep_runs=None):
    """Run one CASE_SPECS entry with ``evaluator`` into ``out_dir`` (replaced); returns the summary."""
    from os_optics_kit import sensitivity_analysis as sa, sweep_parameters as sp, tolerance_study as ts
    from os_optics_kit import workflow_common as wc

    tool, spec_path, base = CASE_SPECS[name]
    spec = wc.read_json(CASES / spec_path)
    common = {"overwrite": True, "workers": workers, "evaluator": evaluator, "keep_runs": keep_runs,
              **base_of(spec_path, base)}
    if tool == "sweep":
        return sp.run_sweep(spec, out_dir, **common)
    if tool == "sensitivity":
        return sa.run_sensitivity(spec, out_dir, spec_dir=(CASES / spec_path).parent, plots=False, report=False,
                                  **common)
    if samples is not None and isinstance(spec.get("samples"), int):
        samples = min(samples, spec["samples"])  # a cap: never more than the spec's own samples
    return ts.run_tolerance(spec, out_dir, spec_dir=(CASES / spec_path).parent, plots=False, report=False,
                            samples=samples, **common)


def _table(folder):
    with open(Path(folder) / "table.csv", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def table_differences(a, b):
    """``{column: [sample ids]}`` of the table.csv cells that differ outside ``EVALUATOR_COLUMNS`` (a column only one
    table has is listed under ``"columns"``)."""
    rows_a, rows_b = _table(a), _table(b)
    out = {}
    if [list(r) for r in rows_a[:1]] != [list(r) for r in rows_b[:1]] or len(rows_a) != len(rows_b):
        out["columns"] = ["the tables have different columns or rows"]
        return out
    for row_a, row_b in zip(rows_a, rows_b):
        for column, value in row_a.items():
            if column not in EVALUATOR_COLUMNS and row_b.get(column) != value:
                out.setdefault(column, []).append(row_a["sample_id"])
    return out


def summary_differences(a, b):
    """Paths of the summary.json values that differ outside ``EVALUATOR_SUMMARY_KEYS``."""
    from os_optics_kit import workflow_common as wc

    out = []

    def walk(path, x, y):
        if isinstance(x, dict) and isinstance(y, dict):
            for key in sorted(set(x) | set(y)):
                if key not in EVALUATOR_SUMMARY_KEYS:
                    walk(f"{path}.{key}", x.get(key), y.get(key))
        elif isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
            for index, (u, v) in enumerate(zip(x, y)):
                walk(f"{path}[{index}]", u, v)
        elif x != y:
            out.append(re.sub(r"\[\d+\]", "[]", path))

    walk("", wc.read_json(Path(a) / "summary.json"), wc.read_json(Path(b) / "summary.json"))
    return sorted(set(out))


def _solve(record):
    block = record.get("compensation") or {}
    compensated = block.get("compensated") or {}
    return {"state": block.get("state"), "reason": (block.get("reason") or {}).get("code"),
            "compensators": block.get("compensators"), "objective": block.get("objective"),
            "evaluations": block.get("evaluations"),
            "compensated": [(t.get("id"), t.get("value"), t.get("assessment")) for t in compensated.get("targets") or []],
            "compensated_outcome": compensated.get("outcome")}


def record_differences(a, b):
    """``{sample_id: [field paths]}`` of the record pairs that ``evaluator_differences`` (and, for a compensated
    sample, the solve) find different."""
    from os_optics_kit import workflow_common as wc
    from os_optics_kit.study import aggregate as agg

    out = {}
    for (entry, record_a), (_entry, record_b) in zip(agg.collect_records(a), agg.collect_records(b)):
        session = record_b if (record_b.get("evaluation") or {}).get("evaluator") == "session" else record_a
        not_computed = (session.get("evaluation") or {}).get("not_computed") or ()
        diffs = wc.evaluator_differences(record_a, record_b, not_computed=not_computed)
        if record_a.get("compensation") is not None or record_b.get("compensation") is not None:
            if _solve(record_a) != _solve(record_b):
                diffs.append("compensation")
        if diffs:
            out[entry["sample_id"]] = diffs
    return out


def compare(name, out, *, samples=None, workers=1):
    """Run both evaluators for one spec and compare them."""
    from os_optics_kit.study import store

    report = {"name": name, "tool": CASE_SPECS[name][0], "spec": CASE_SPECS[name][1]}
    folders = {}
    for evaluator in EVALUATORS:
        folder = Path(out) / f"{name}-{evaluator}"
        load = os.getloadavg()[0] if hasattr(os, "getloadavg") else None
        started = time.perf_counter()
        summary = run_study(name, evaluator, folder, samples=samples, workers=workers)
        study = store.read_study(folder)
        report[evaluator] = {"status": summary.get("status"), "seconds": round(time.perf_counter() - started, 3),
                             "execution_seconds": (study.get("execution") or {}).get("seconds"),
                             "samples": len(store.read_plan(folder)), "load": load}
        folders[evaluator] = folder
    a, b = folders["run_project"], folders["session"]
    report["table"] = table_differences(a, b)
    report["records"] = record_differences(a, b)
    report["summary"] = summary_differences(a, b)
    report["agrees"] = not report["table"] and not report["records"] and not report["summary"]
    return report


def catalog_ok():
    try:
        from os_optics_kit import workflow_common as wc

        return bool(wc.catalog_identity().get("available"))
    except Exception:  # noqa: BLE001
        return False


def parity(out, *, samples=None, only=None, workers=1):
    names = list(only or CASE_SPECS)
    results, skipped = [], []
    for name in names:
        if needs_catalog(name) and not catalog_ok():
            skipped.append({"name": name, "reason": "no catalog release is installed"})
            continue
        results.append(compare(name, out, samples=samples, workers=workers))
    unlisted = [path for path in study_files() if path not in EXCLUDED
                and path not in {spec for _tool, spec, _base in CASE_SPECS.values()}]
    return {"status": "AGREES" if all(r["agrees"] for r in results) and not unlisted else "DIFFERS",
            "samples_cap": samples, "workers": workers, "specs": results, "skipped": skipped,
            "excluded": EXCLUDED, "unlisted": unlisted}


def aspheric(out, *, samples=64, workers=1):
    """The 64-sample aspheric-lens tolerance study with the session evaluator (module docstring)."""
    from os_optics_kit import tolerance_study as ts, workflow_common as wc
    from os_optics_kit.study import aggregate as agg, store

    spec = wc.read_json(ASPHERIC_SPEC)
    folder = Path(out) / f"aspheric-session-w{workers}"
    load_before = os.getloadavg() if hasattr(os, "getloadavg") else None
    started = time.perf_counter()
    summary = ts.run_tolerance(spec, folder, base=wc.read_json(CASES / "aspheric-lens" / "project.json"),
                               overwrite=True, samples=samples, workers=workers, evaluator="session", plots=False,
                               report=False)
    wall = time.perf_counter() - started
    study = store.read_study(folder)
    pairs = agg.collect_records(folder)
    run_s = [float((record.get("timing") or {}).get("run_s") or 0.0) for _entry, record in pairs]
    exact = all(len(record.get("targets") or []) == len(spec["targets"])
                and all(wc.target_value_is_exact(t) for t in record["targets"]) for _entry, record in pairs)
    return {"status": summary.get("status"), "samples": len(pairs), "workers": workers,
            "execution_seconds": (study.get("execution") or {}).get("seconds"), "wall_seconds": round(wall, 3),
            "per_sample_median_s": round(statistics.median(run_s), 4) if run_s else None,
            "counts": summary.get("counts", {}).get("by_outcome"), "every_target_exact": exact,
            "load_before": load_before, "load_after": os.getloadavg() if hasattr(os, "getloadavg") else None,
            "study_dir": folder.as_posix()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True, help="directory for the studies and the report")
    parser.add_argument("--samples", type=int, help="tolerance samples (parity: a cap; aspheric: default 64)")
    parser.add_argument("--only", nargs="+", choices=sorted(CASE_SPECS), help="compare these specs only")
    parser.add_argument("--workers", type=int, default=1, help="worker processes per study (default 1)")
    parser.add_argument("--aspheric-tolerance", action="store_true", help="time the aspheric tolerance study")
    args = parser.parse_args(argv)
    os.environ.setdefault("OPENSCI_CATALOG_CHECK_INTERVAL", "0")
    args.out.mkdir(parents=True, exist_ok=True)
    if args.aspheric_tolerance:
        report = aspheric(args.out, samples=args.samples or 64, workers=args.workers)
        (args.out / "aspheric.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(report))
        return 0 if report["every_target_exact"] else 1
    report = parity(args.out, samples=args.samples, only=args.only, workers=args.workers)
    (args.out / "parity.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "skipped": report["skipped"], "unlisted": report["unlisted"],
                      "specs": [{k: r[k] for k in ("name", "agrees", "table", "records", "summary")}
                                for r in report["specs"]]}))
    return 0 if report["status"] == "AGREES" else 1


if __name__ == "__main__":
    raise SystemExit(main())
