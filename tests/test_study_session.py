"""The session evaluator of studies (``--evaluator session``) and kept runs (``--keep-runs``), kit #133.

Engine tests use the catalog-free ``expander`` fixture (ideal thin lenses) unless a case needs more: the
aspheric-lens case gives an invalid optical solid. The parity of every case study spec with ``run_project``
(``SessionParityTests``) runs each spec with both evaluators at a few tolerance samples; the full-size comparison
and the aspheric timing are ``scripts/check_session_parity.py``.
"""

import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from tests.workflow_fixtures import (TempDir, catalog_available, expander, invoke, pinned_catalog, plane,
                                     quiet_environment, requires_engine)

quiet_environment()

from os_optics_kit import result_summary, study_tool, sweep_parameters as sp, tolerance_study as ts  # noqa: E402
from os_optics_kit import sensitivity_analysis as sa, workflow_common as wc  # noqa: E402
from os_optics_kit.edit_project import apply_edits  # noqa: E402
from os_optics_kit.study import aggregate, evaluators, execute, requests as rq, store  # noqa: E402
from scripts import check_session_parity as parity  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SESSION = evaluators.SESSION_EVALUATOR
#: Evaluator-dependent table.csv columns (docs/en/studies.md).
DEPENDENT_COLUMNS = parity.EVALUATOR_COLUMNS


def sweep_spec(values=(-30.0, 0.0, 30.0)):
    """L2 moved along the beam; spot_radius decides; best = smallest spot (the 0 mm sample, s0002)."""
    return {"parameters": [{"name": "l2_shift", "unit": "mm", "values": list(values),
                            "ops": [{"op": "transform", "selector": {"ids": ["L2"]},
                                     "translation_mm": ["$value", 0, 0]}]}],
            "targets": ["spot_radius"], "objective": {"column": "target:spot_radius", "sense": "minimize"}}


def tolerance_spec(samples=3):
    return {"targets": ["spot_radius", "expanded_radius"], "samples": samples, "seed": 7,
            "parameters": [{"name": "l2_axial", "unit": "mm", "nominal": 0,
                            "distribution": {"kind": "uniform", "low": -1.0, "high": 1.0},
                            "ops": [{"op": "transform", "selector": {"ids": ["L2"]},
                                     "translation_mm": ["$value", 0, 0]}]}]}


def run_dirs(study_dir):
    return sorted(path.parent.name for path in Path(study_dir).glob("samples/*/run") if path.is_dir())


def verify(run_dir):
    """``os-optics project verify`` exit code."""
    return subprocess.run([sys.executable, "-m", "os_optics", "project", "verify", str(run_dir)],
                          capture_output=True, text=True).returncode


def table(study_dir):
    import csv

    with open(Path(study_dir) / "table.csv", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def tree_bytes(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(Path(folder).rglob("*"))
            if path.is_file() and path.name != store.OWNER_LOCK}


def unreached_expander():
    """The expander with a fourth plane off the beam: its target is decided by the plane bounds (UNMET,
    OBSERVATION_NOT_REACHED), which the session's scope does not compute."""
    document = expander()
    off = plane("off", 300.0, radius_mm=2.0)
    off["pose"]["position_mm"] = [300.0, 80.0, 0.0]
    document["observations"].append(off)
    document["targets"].append({"target_id": "off_radius", "metric": "beam_radius_mm", "observation_id": "off",
                                "maximum": 1.0, "unit": "mm", "parameters": []})
    return document


def overlapping_aspheric():
    """The aspheric-lens case with L1's second radius at 15 mm: its optical solids overlap."""
    document = wc.read_json(REPO / "cases" / "aspheric-lens" / "project.json")
    return apply_edits(document, [{"op": "set_optical_model_value", "model_id": "AS-L1",
                                   "path": "/surfaces/1/radius_mm", "value": 15.0}], validate=False)["project"]


def budgeted_evaluator(request, sample_dir, limits=None):
    """A run_project stand-in (no Engine): the fake record, with ``max_trace_steps`` exhausted by the phase named in
    the label ``fake.phase`` (default ``untraced_light``: the probes of the untraced-light analysis stopped at their
    budget, as on the aspheric lens; the execution stays COMPLETED)."""
    from tests.test_study import fake_evaluator

    record = fake_evaluator(request, sample_dir, limits)
    phase = (request["labels"].get("fake") or {}).get("phase", "untraced_light")
    record["execution"] = {"outcome": "COMPLETED", "budgets": {"exhausted": ["max_trace_steps"],
                                                               "exhausted_by_phase": {phase: ["max_trace_steps"]}}}
    return record


def skipping_evaluator(request, sample_dir, limits=None):
    """A session stand-in: the fake record, no budget exhausted, and ``evaluation.not_computed`` with
    ``untraced_light`` unless the label ``fake.computed`` says the session computed it."""
    from tests.test_study import fake_evaluator

    record = fake_evaluator(request, sample_dir, limits)
    computed = (request["labels"].get("fake") or {}).get("computed")
    record["execution"] = {"outcome": "COMPLETED", "budgets": {"exhausted": [], "exhausted_by_phase": {}}}
    record["evaluation"] = {"evaluator": "session", "outputs": ["requirements", "solid_check"], "extended": [],
                            "complete": bool(computed),
                            "not_computed": [] if computed else ["power_ledger", "untraced_light", "record", "view"]}
    return record


class ParityBudgetTests(unittest.TestCase):
    """The parity comparison (scripts/check_session_parity.py) of a budget only a capability the session did not
    compute exhausted under run_project: the table cell differs, but the column is evaluator-dependent and the
    records agree; the same budget in a part the session computed is a difference. No Engine needed."""

    def study(self, folder, evaluator, extra=None):
        from tests.test_study import fake_requests, header

        store.plan_study(folder, header(parameters=[{"name": "x", "unit": "mm"}]),
                         fake_requests([1.0, 2.0], extra=extra))
        execute.execute_study(folder, evaluator=evaluator)
        aggregate.aggregate_generic(folder)

    def differences(self, a, b):
        return parity.table_differences(a, b), parity.record_differences(a, b), parity.summary_differences(a, b)

    def test_a_budget_only_a_not_computed_capability_exhausted_is_not_a_difference(self):
        self.assertIn("budgets_exhausted", parity.EVALUATOR_COLUMNS)
        self.assertNotIn("execution_outcome", parity.EVALUATOR_COLUMNS)
        with TempDir() as tmp:
            self.study(tmp / "rp", "tests.test_study_session:budgeted_evaluator")
            self.study(tmp / "se", "tests.test_study_session:skipping_evaluator")
            rows_a, rows_b = table(tmp / "rp"), table(tmp / "se")
            self.assertEqual([(r["budgets_exhausted"], r["execution_outcome"]) for r in rows_a],
                             [("max_trace_steps", "COMPLETED")] * 2)
            self.assertEqual([(r["budgets_exhausted"], r["execution_outcome"]) for r in rows_b],
                             [("", "COMPLETED")] * 2)
            self.assertEqual(self.differences(tmp / "rp", tmp / "se"), ({}, {}, []))
            self.assertEqual(self.differences(tmp / "se", tmp / "rp"), ({}, {}, []))

    def test_a_budget_in_a_computed_part_is_a_difference(self):
        computed = {"s0001": {"computed": True}, "s0002": {"computed": True}}
        primary = {"s0001": {"phase": "primary"}}
        with TempDir() as tmp:
            self.study(tmp / "rp", "tests.test_study_session:budgeted_evaluator")
            self.study(tmp / "se", "tests.test_study_session:skipping_evaluator", extra=computed)
            self.assertEqual(parity.record_differences(tmp / "rp", tmp / "se"),
                             {"s0001": ["execution.budgets.exhausted"], "s0002": ["execution.budgets.exhausted"]})
            self.study(tmp / "rp2", "tests.test_study_session:budgeted_evaluator", extra=primary)
            self.study(tmp / "se2", "tests.test_study_session:skipping_evaluator")
            self.assertEqual(parity.record_differences(tmp / "rp2", tmp / "se2"),
                             {"s0001": ["execution.budgets.exhausted"]})


@requires_engine
class SessionRecordTests(unittest.TestCase):
    """One sample: the session record equals the run_project record on every compared field."""

    def setUp(self):
        evaluators.reset_session()

    def pair(self, tmp, document, targets=None, limits=None):
        request = rq.make_request("s0001", document, selected_targets=targets)
        return (evaluators.run_project(request, tmp / "a", limits), evaluators.run_session(request, tmp / "b", limits))

    def test_a_session_record_agrees_and_writes_no_run(self):
        with TempDir() as tmp:
            a, b = self.pair(tmp, expander(), ["spot_radius"])
            self.assertEqual(wc.evaluator_differences(a, b, not_computed=b["evaluation"]["not_computed"]), [])
            self.assertEqual([(t["id"], t["value"]) for t in a["targets"]], [(t["id"], t["value"]) for t in b["targets"]])
            self.assertIsNone(b["run_dir"])
            self.assertFalse((tmp / "b" / "run").exists())
            self.assertEqual(b["project_file_sha256"], a["project_file_sha256"])
            self.assertEqual(b["evaluation"]["outputs"], ["requirements", "solid_check"])
            self.assertEqual(b["evaluation"]["extended"], [])
            self.assertFalse(b["evaluation"]["complete"])
            self.assertIn("untraced_light", b["evaluation"]["not_computed"])
            self.assertTrue(all(t["observation_power_state"] == "NOT_COMPUTED" for t in b["targets"]))
            self.assertNotEqual(b["identity"]["result_hash"], a["identity"]["result_hash"])  # a selective result
            self.assertEqual(b["identity"]["input_hash"], a["identity"]["input_hash"])
            self.assertGreater(len(b["timing"]["phase_seconds"]), 2)

    def test_status_is_the_validation_status(self):
        with TempDir() as tmp:  # 780 nm outside L3's characterized band: out of model scope, every target met
            a, b = self.pair(tmp, expander(l3_band_nm=(1000.0, 1100.0)))
            self.assertEqual((a["status"], b["status"]), ("OUT_OF_MODEL_SCOPE", "OUT_OF_MODEL_SCOPE"))
            self.assertEqual(b["engine_status"], a["engine_status"])
            self.assertEqual(wc.evaluator_differences(a, b, not_computed=b["evaluation"]["not_computed"]), [])

    def test_escalation_decides_an_unreached_plane(self):
        with TempDir() as tmp:
            a, b = self.pair(tmp, unreached_expander())
            off = next(t for t in b["targets"] if t["id"] == "off_radius")
            self.assertEqual((off["assessment"], off["issue_codes"]), ("UNMET", ["OBSERVATION_NOT_REACHED"]))
            self.assertEqual(b["evaluation"]["extended"], ["plane_bounds"])
            self.assertEqual(wc.evaluator_differences(a, b, not_computed=b["evaluation"]["not_computed"]), [])

    def test_capability_not_computed_escalates_to_a_complete_evaluation(self):
        with TempDir() as tmp:
            request = rq.make_request("s0001", expander())
            real = wc.capability_not_computed
            calls = []

            def undecided(evaluation):  # the Engine keeps reporting a target it cannot decide
                calls.append(real(evaluation))
                return ["spot_radius"]

            with mock.patch.object(wc, "capability_not_computed", undecided):
                b = evaluators.run_session(request, tmp / "b")
            a = evaluators.run_project(request, tmp / "a")
            self.assertEqual(b["evaluation"]["extended"], ["plane_bounds", "complete"])
            self.assertTrue(b["evaluation"]["complete"])
            self.assertEqual(b["evaluation"]["not_computed"], [])
            self.assertEqual(b["identity"]["result_hash"], a["identity"]["result_hash"])  # the complete result
            self.assertEqual(wc.evaluator_differences(a, b), [])

    def test_a_rated_design_computes_its_surface_exposures(self):
        # L1's declared model rated far below the beam: run_project raises POWER_RATING_EXCEEDED; the session must
        # read the rating from the lowered request (not from the Project's components) and compute the exposures
        document = expander()
        document["optical_models"][0]["power_ratings"] = [
            {"regime": "CW", "value": "0.0001", "unit": "W/cm2", "wavelength_nm": "780", "status": "SPECIFIED",
             "beam_diameter_mm": "1", "beam_diameter_definition": "1/E2", "value_definition": "PEAK",
             "polarization_condition": "linear", "basis": "a test rating below the beam's irradiance"}]
        with TempDir() as tmp:
            a, b = self.pair(tmp, document)
            codes = sorted((i["code"], i["status"]) for i in a["issues"])
            self.assertIn(("POWER_RATING_EXCEEDED", "NOT_APPLICABLE"), codes)
            self.assertEqual(sorted((i["code"], i["status"]) for i in b["issues"]), codes)
            self.assertEqual(b["evaluation"]["outputs"], ["requirements", "solid_check", "surface_exposures"])
            self.assertNotIn("surface_exposures", b["evaluation"]["not_computed"])
            self.assertEqual(wc.evaluator_differences(a, b, not_computed=b["evaluation"]["not_computed"]), [])

    def test_invalid_solids_give_the_run_project_refusal(self):
        with TempDir() as tmp:
            a, b = self.pair(tmp, overlapping_aspheric())
            self.assertEqual((a["outcome"], a["error"]["stage"], a["error"]["code"]), ("ERROR", "run", "RUN_REFUSED"))
            self.assertIn("OPTICAL_BODIES_OVERLAP", [p["code"] for p in a["error"]["problems"]])
            self.assertEqual(b["error"], a["error"])
            self.assertEqual(b["outcome"], "ERROR")
            self.assertEqual((b["evaluation"]["fallback"], b["evaluation"]["reason"]),
                             ("run_optical_project", "OPTICAL_SOLIDS_INVALID"))
            self.assertEqual(b["targets"], [])  # no numbers for an invalid design

    def test_refusals_and_stops_have_run_project_shapes(self):
        with TempDir() as tmp:
            bad = expander()
            bad["unknown_field"] = 1
            a, b = self.pair(tmp / "load", bad)
            self.assertEqual((b["error"]["stage"], b["error"]["code"]), ("load", "PROJECT_REFUSED"))
            self.assertEqual(b["error"], a["error"])
            a, b = self.pair(tmp / "time", expander(), limits={"time_limit_s": 1e-6})
            self.assertEqual([p["code"] for p in b["error"]["problems"]], ["TIME_LIMIT"])
            self.assertEqual((b["error"]["code"], a["error"]["code"]), ("RUN_STOPPED", "RUN_STOPPED"))
            self.assertEqual(execute.job_state(b), "CANCELLED")
            evaluators.worker_session()
            b = evaluators.run_session(rq.make_request("s0001", expander()), tmp / "memory",
                                       {"max_memory_mib": 1})
            self.assertEqual([p["code"] for p in b["error"]["problems"]], ["MEMORY_LIMIT"])
            self.assertIsNone(evaluators._SESSION)  # reset after a memory stop
            session = evaluators.worker_session()
            with mock.patch.object(type(session), "evaluate", side_effect=RuntimeError("boom")):
                b = evaluators.run_session(rq.make_request("s0001", expander()), tmp / "boom")
            self.assertEqual((b["error"]["code"], execute.job_state(b)), ("ENGINE_EXCEPTION", "FAILED"))
            self.assertIsNone(evaluators._SESSION)  # reset after an unexpected exception

    def test_a_cancelled_study_stops_the_evaluation(self):
        class Cancelled:
            def is_set(self):
                return True

        with TempDir() as tmp:
            previous = evaluators.set_cancel_event(Cancelled())
            try:
                b = evaluators.run_session(rq.make_request("s0001", expander()), tmp / "b")
            finally:
                evaluators.set_cancel_event(previous)
            self.assertEqual((b["error"]["code"], [p["code"] for p in b["error"]["problems"]]),
                             ("RUN_STOPPED", ["STUDY_CANCELLED"]))

    def test_summarize_results_reads_a_selective_evaluation(self):
        evaluation = evaluators.worker_session().evaluate(expander(l3_band_nm=(1000.0, 1100.0)),
                                                          outputs=evaluators.SESSION_OUTPUTS)
        summary = result_summary.summarize_results(evaluation.results(), status=evaluation.status)
        self.assertEqual(summary["power_budget"], {"available": False, "not_computed": True})
        self.assertEqual(summary["status"], "OUT_OF_MODEL_SCOPE")
        self.assertEqual(result_summary.summarize_results(evaluation.results())["status"], "PASS")


@requires_engine
class SessionStudyTests(unittest.TestCase):
    """Studies with ``--evaluator session``: no run directories, one session per process, same table."""

    def test_session_sweep_writes_no_runs_and_uses_one_session(self):
        with TempDir() as tmp:
            evaluators.reset_session()
            a = sp.run_sweep(sweep_spec(), tmp / "rp", base=expander())
            b = sp.run_sweep(sweep_spec(), tmp / "se", base=expander(), evaluator="session")
            self.assertEqual(run_dirs(tmp / "se"), [])
            self.assertEqual(len(run_dirs(tmp / "rp")), 3)
            statistics = evaluators.worker_session().statistics()
            self.assertEqual((statistics["evaluations"], statistics["prepared"]), (3, 3))
            self.assertEqual(statistics["compiled_elements"], 3)  # compiled at the first sample, then reused
            rows_a, rows_b = table(tmp / "rp"), table(tmp / "se")
            self.assertEqual(list(rows_a[0]), list(rows_b[0]))  # same columns
            for row_a, row_b in zip(rows_a, rows_b):
                self.assertEqual({k: v for k, v in row_a.items() if k not in DEPENDENT_COLUMNS},
                                 {k: v for k, v in row_b.items() if k not in DEPENDENT_COLUMNS})
                self.assertEqual(row_b["run_dir"], "")
            self.assertEqual(parity.summary_differences(tmp / "rp", tmp / "se"), [])
            self.assertEqual(b["best"]["sample_id"], a["best"]["sample_id"])
            self.assertIsNone(b["best"]["run_dir"])
            self.assertNotIn("evaluation", a)
            block = b["evaluation"]
            self.assertEqual((block["evaluator"], block["keep_runs"]["rule"], block["keep_runs"]["kept"]),
                             ("session", "none", []))
            self.assertIn("untraced_light", block["not_computed"])
            study = store.read_study(tmp / "se")
            self.assertEqual((study["evaluator"], study["identity"]["evaluator"], study["keep_runs"]),
                             (SESSION, "session", "none"))
            self.assertEqual(store.read_record(tmp / "se", "s0001")["evaluator"], SESSION)

    def test_session_records_with_workers_equal_serial(self):
        with TempDir() as tmp:
            sp.run_sweep(sweep_spec(), tmp / "serial", base=expander(), evaluator="session")
            sp.run_sweep(sweep_spec(), tmp / "workers", base=expander(), evaluator="session", workers=2)
            for row_a, row_b in zip(table(tmp / "serial"), table(tmp / "workers")):
                self.assertEqual({k: v for k, v in row_a.items() if k != "seconds"},
                                 {k: v for k, v in row_b.items() if k != "seconds"})

    def test_zero_tolerance_session_agrees(self):
        with TempDir() as tmp:
            summary = ts.run_tolerance(tolerance_spec(3), tmp / "zero", base=expander(), zero_tolerance=True,
                                       evaluator="session", plots=False, report=False)
            check = summary["zero_offset_check"]
            self.assertTrue(check["agrees"])
            self.assertEqual(check["same_result_hash"], check["samples"])

    def test_a_run_project_study_keeps_its_bytes(self):
        with TempDir() as tmp:
            sp.run_sweep(sweep_spec(), tmp / "a", base=expander())
            sp.run_sweep(sweep_spec(), tmp / "b", base=expander(), evaluator="run_project", keep_runs="all")
            study_a, study_b = store.read_study(tmp / "a"), store.read_study(tmp / "b")
            for key in ("evaluator", "keep_runs", "kept_runs"):
                self.assertNotIn(key, study_a)
                self.assertNotIn(key, study_b)
            self.assertNotIn("evaluator", study_a["identity"])
            self.assertNotIn("evaluation", wc.read_json(tmp / "a" / "summary.json"))
            self.assertEqual(set(store.read_record(tmp / "a", "s0001")) & {"evaluation", "kept_run"}, set())


@requires_engine
class SessionResumeTests(unittest.TestCase):
    """``--resume`` never mixes evaluators; kept runs are checked again on resume (#37 for session studies)."""

    def sweep(self, out, *extra):
        spec = Path(out).parent / "spec.json"
        base = Path(out).parent / "base.json"
        wc.write_json(spec, sweep_spec())
        wc.write_json(base, expander())
        return invoke(sp.main, [str(spec), "--base", str(base), "--out", str(out), *extra])

    def test_resume_with_session_on_a_run_project_study_is_refused(self):
        with TempDir() as tmp:
            code, _out, _err = self.sweep(tmp / "study")
            self.assertEqual(code, 0)
            before = tree_bytes(tmp / "study")
            code, out, err = self.sweep(tmp / "study", "--resume", "--evaluator", "session")
            self.assertEqual((code, out), (4, None))
            error = json.loads(err)["error"]
            self.assertEqual((error["code"], error["changed"], error["saved_evaluator"], error["given_evaluator"]),
                             ("STUDY_IDENTITY_CHANGED", ["evaluator"], "run_project", "session"))
            for text in ("run_project evaluator", "with session", "--evaluator run_project", "--overwrite"):
                self.assertIn(text, error["message"])
            self.assertEqual(tree_bytes(tmp / "study"), before)
            code, out, err = invoke(study_tool.main, ["run", str(tmp / "study"), "--resume", "--evaluator", "session"])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "STUDY_IDENTITY_CHANGED"))
            self.assertEqual(tree_bytes(tmp / "study"), before)

    def test_resume_with_run_project_on_a_session_study_is_refused(self):
        with TempDir() as tmp:
            self.assertEqual(self.sweep(tmp / "study", "--evaluator", "session")[0], 0)
            before = tree_bytes(tmp / "study")
            code, _out, err = self.sweep(tmp / "study", "--resume", "--evaluator", "run_project")
            error = json.loads(err)["error"]
            self.assertEqual((code, error["code"], error["changed"]), (4, "STUDY_IDENTITY_CHANGED", ["evaluator"]))
            self.assertIn("--evaluator session", error["message"])
            for given in ("run_project", evaluators.DEFAULT_EVALUATOR):
                code, _out, err = invoke(study_tool.main, ["run", str(tmp / "study"), "--resume", "--evaluator", given])
                error = json.loads(err)["error"]
                self.assertEqual((code, error["code"], error["given_evaluator"]),
                                 (4, "STUDY_IDENTITY_CHANGED", "run_project"))
            self.assertEqual(tree_bytes(tmp / "study"), before)

    def test_custom_evaluator_on_a_session_study_is_refused(self):
        with TempDir() as tmp:
            self.assertEqual(self.sweep(tmp / "study", "--evaluator", "session")[0], 0)
            code, _out, err = invoke(study_tool.main, ["run", str(tmp / "study"), "--resume", "--evaluator",
                                                       "tests.test_study:fake_evaluator"])
            error = json.loads(err)["error"]
            self.assertEqual((code, error["code"], error["recorded"]), (4, "EVALUATOR_MISMATCH", SESSION))

    def test_planning_resume_without_evaluator_keeps_the_recorded_one(self):
        with TempDir() as tmp:
            self.assertEqual(self.sweep(tmp / "study", "--evaluator", "session")[0], 0)
            code, out, _err = self.sweep(tmp / "study", "--resume")
            self.assertEqual(code, 0)
            self.assertEqual((out["execution"]["ran"], out["execution"]["reused"]), (0, 3))
            self.assertEqual(store.read_study(tmp / "study")["identity"]["evaluator"], "session")

    def test_study_run_resume_of_a_session_study_uses_the_recorded_evaluator(self):
        with TempDir() as tmp:
            code, out, _err = self.sweep(tmp / "study", "--evaluator", "session", "--plan-only")
            self.assertEqual(code, 0)
            self.assertIn(f"--evaluator {SESSION}", out["next"])
            first = store.read_request(tmp / "study", "s0001")
            execute.run_job({"study_dir": (tmp / "study").as_posix(), "sample_id": "s0001",
                             "request_hash": first["request_hash"], "evaluator": SESSION, "limits": None,
                             "attempt": 1})  # one sample ran before an interruption
            interrupted = store.request_path(tmp / "study", "s0002")
            store.write_attempt(tmp / "study", "s0002", store.read_request(tmp / "study", "s0002")["request_hash"], 1,
                                evaluator=SESSION)  # an attempt marker without a record: runs again
            self.assertTrue(interrupted.is_file())
            code, out, _err = invoke(study_tool.main, ["run", str(tmp / "study"), "--resume"])
            self.assertEqual(code, 0)
            self.assertEqual((out["execution"]["ran"], out["execution"]["reused"],
                              out["execution"]["recovered"]), (2, 1, 0))
            self.assertEqual(store.read_record(tmp / "study", "s0002")["evaluator"], SESSION)

    def test_resume_replaces_a_corrupt_kept_run(self):
        with TempDir() as tmp:
            code, out, _err = self.sweep(tmp / "study", "--evaluator", "session", "--keep-runs", "best")
            self.assertEqual(code, 0)
            run_dir = tmp / "study" / "samples" / "s0002" / "run"
            self.assertEqual(verify(run_dir), 0)
            result = run_dir / "simulation_result.json"
            result.write_text(result.read_text(encoding="utf-8").replace("PASS", "FAIL", 1), encoding="utf-8")
            self.assertNotEqual(verify(run_dir), 0)
            code, out, _err = invoke(study_tool.main, ["run", str(tmp / "study"), "--resume"])
            self.assertEqual(code, 0)
            self.assertEqual((out["execution"]["ran"], out["execution"]["reused"]), (0, 3))
            events = [e["event"] for e in store.read_journal(tmp / "study") if e.get("sample_id") == "s0002"]
            self.assertEqual(events[-1], "kept_run_replaced")
            self.assertEqual(verify(run_dir), 0)
            self.assertTrue(store.read_record(tmp / "study", "s0002")["kept_run"]["agrees"])

    def test_resume_keeps_a_valid_kept_run_without_a_rerun(self):
        with TempDir() as tmp:
            self.assertEqual(self.sweep(tmp / "study", "--evaluator", "session", "--keep-runs", "best")[0], 0)
            before = (tmp / "study" / "samples" / "s0002" / "run" / "simulation_result.json").read_bytes()
            with mock.patch.object(evaluators, "run_project", side_effect=AssertionError("no run expected")):
                code, out, _err = invoke(study_tool.main, ["run", str(tmp / "study"), "--resume"])
            self.assertEqual(code, 0)
            self.assertEqual(out["execution"]["ran"], 0)
            self.assertEqual([e["event"] for e in store.read_journal(tmp / "study")
                              if e.get("sample_id") == "s0002"][-1], "kept_run_reused")
            self.assertEqual((tmp / "study" / "samples" / "s0002" / "run" / "simulation_result.json").read_bytes(),
                             before)


@requires_engine
class KeepRunsTests(unittest.TestCase):
    """``--keep-runs``: complete verified runs for the chosen samples of a session study only."""

    def test_keep_runs_best_leaves_one_verified_run_sweep(self):
        with TempDir() as tmp:
            summary = sp.run_sweep(sweep_spec(), tmp / "study", base=expander(), evaluator="session",
                                   keep_runs="best")
            self.assertEqual(run_dirs(tmp / "study"), ["s0002"])
            self.assertEqual(summary["best"]["sample_id"], "s0002")
            self.assertEqual(summary["best"]["run_dir"], "samples/s0002/run")
            self.assertEqual(verify(tmp / "study" / "samples" / "s0002" / "run"), 0)
            record = store.read_record(tmp / "study", "s0002")
            kept = record["kept_run"]
            self.assertEqual((kept["rule"], kept["state"], kept["verified"], kept["agrees"], kept["differences"]),
                             ("best", "KEPT", True, True, []))
            self.assertEqual(record["run_dir"], "samples/s0002/run")
            self.assertNotEqual(kept["result_hash"], record["identity"]["result_hash"])  # the run's own hash
            self.assertEqual([row["run_dir"] for row in table(tmp / "study")], ["", "samples/s0002/run", ""])
            block = summary["evaluation"]["keep_runs"]
            self.assertEqual((block["rule"], block["best"], block["kept"], block["agree"], block["disagree"]),
                             ("best", "s0002", ["s0002"], 1, []))

    def test_keep_runs_best_is_the_nominal_for_tolerance_and_sensitivity(self):
        with TempDir() as tmp:
            summary = ts.run_tolerance(tolerance_spec(2), tmp / "tolerance", base=expander(), evaluator="session",
                                       keep_runs="best", plots=False, report=False)
            self.assertEqual(run_dirs(tmp / "tolerance"), ["s0000"])
            self.assertEqual(summary["nominal"]["run_dir"], "samples/s0000/run")
            spec = {"targets": ["spot_radius"], "parameters": [
                {"name": "l2_axial", "unit": "mm", "nominal": 0, "steps": [0.5],
                 "ops": [{"op": "transform", "selector": {"ids": ["L2"]}, "translation_mm": ["$value", 0, 0]}]}]}
            summary = sa.run_sensitivity(spec, tmp / "sensitivity", base=expander(), evaluator="session",
                                         keep_runs="best", plots=False, report=False)
            self.assertEqual(run_dirs(tmp / "sensitivity"), ["s0000"])
            self.assertEqual(summary["nominal"]["run_dir"], "samples/s0000/run")
            self.assertEqual(verify(tmp / "sensitivity" / "samples" / "s0000" / "run"), 0)

    def test_keep_runs_none_failed_all(self):
        with TempDir() as tmp:
            sp.run_sweep(sweep_spec(), tmp / "none", base=expander(), evaluator="session", keep_runs="none")
            self.assertEqual(run_dirs(tmp / "none"), [])
            sp.run_sweep(sweep_spec(), tmp / "failed", base=expander(), evaluator="session", keep_runs="failed")
            outcomes = {row["sample_id"]: row["outcome"] for row in table(tmp / "failed")}
            self.assertEqual(outcomes, {"s0001": "FAIL", "s0002": "PASS", "s0003": "FAIL"})
            self.assertEqual(run_dirs(tmp / "failed"), ["s0001", "s0003"])
            summary = sp.run_sweep(sweep_spec(), tmp / "all", base=expander(), evaluator="session", keep_runs="all")
            self.assertEqual(run_dirs(tmp / "all"), ["s0001", "s0002", "s0003"])
            self.assertEqual(summary["evaluation"]["keep_runs"]["agree"], 3)
            for sample_id in ("s0001", "s0003"):
                self.assertEqual(verify(tmp / "all" / "samples" / sample_id / "run"), 0)

    def test_resume_with_a_narrower_keep_rule_prunes_runs(self):
        with TempDir() as tmp:
            sp.run_sweep(sweep_spec(), tmp / "study", base=expander(), evaluator="session", keep_runs="all")
            self.assertEqual(len(run_dirs(tmp / "study")), 3)
            summary = sp.run_sweep(sweep_spec(), tmp / "study", base=expander(), resume=True, keep_runs="best")
            self.assertEqual(run_dirs(tmp / "study"), ["s0002"])
            block = summary["evaluation"]["keep_runs"]
            self.assertEqual((block["reused"], block["removed"], block["made"]), (["s0002"], ["s0001", "s0003"], []))
            self.assertIsNone(store.read_record(tmp / "study", "s0001")["kept_run"])
            self.assertEqual([row["run_dir"] for row in table(tmp / "study")], ["", "samples/s0002/run", ""])

    def test_keep_runs_best_on_candidates_is_refused(self):
        with TempDir() as tmp:
            for name in ("a", "b"):
                wc.write_json(tmp / f"{name}.json", expander())
            code, _out, err = invoke(study_tool.main, ["candidates", str(tmp / "a.json"), str(tmp / "b.json"), "--out",
                                                       str(tmp / "cand"), "--evaluator", "session",
                                                       "--keep-runs", "best"])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "BAD_ARGUMENT"))
            self.assertFalse((tmp / "cand").exists())
            summary = study_tool.run_candidates([tmp / "a.json", tmp / "b.json"], tmp / "cand2",
                                                evaluator="session", keep_runs="all")
            self.assertEqual(run_dirs(tmp / "cand2"), ["s0001", "s0002"])
            self.assertEqual(summary["evaluation"]["keep_runs"]["agree"], 2)

    def test_keep_runs_other_than_all_with_run_project_is_refused(self):
        with TempDir() as tmp:
            for rule in ("none", "failed", "best"):
                with self.assertRaises(wc.WorkflowError) as caught:
                    sp.run_sweep(sweep_spec(), tmp / rule, base=expander(), keep_runs=rule)
                self.assertEqual(caught.exception.code, "BAD_ARGUMENT")
                self.assertFalse((tmp / rule).exists())
            sp.run_sweep(sweep_spec(), tmp / "rp", base=expander())
            code, _out, err = invoke(study_tool.main, ["run", str(tmp / "rp"), "--resume", "--keep-runs", "best"])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "BAD_ARGUMENT"))

    def test_kept_run_disagreement_is_reported(self):
        with TempDir() as tmp:
            sp.run_sweep(sweep_spec(), tmp / "study", base=expander(), evaluator="session")
            path = store.sample_path(tmp / "study", "s0002")
            record = wc.read_json(path)
            spot = next(t for t in record["targets"] if t["id"] == "spot_radius")
            spot["value"] += 1e-9  # a session value the complete run does not reproduce
            store.write_json_atomic(path, record)
            summary = sp.run_sweep(sweep_spec(), tmp / "study", base=expander(), resume=True, keep_runs="best")
            kept = store.read_record(tmp / "study", "s0002")["kept_run"]
            self.assertEqual((kept["verified"], kept["agrees"]), (True, False))
            self.assertIn("targets.spot_radius.value", kept["differences"])
            self.assertEqual(summary["evaluation"]["keep_runs"]["disagree"], ["s0002"])

    def test_compensated_tolerance_with_the_session_evaluator(self):
        spec = {**tolerance_spec(2), "compensation": {
            "compensators": [{"name": "refocus", "unit": "mm", "nominal": 0, "bounds": [-5, 5], "tolerance": 0.05,
                              "ops": [{"op": "transform", "selector": {"ids": ["focus"]}, "frame": "design",
                                       "translation_mm": ["$value", 0, 0]}]}],
            "objective": [{"target": "spot_radius", "goal": 0.0, "scale": 0.01}], "max_evaluations": 12}}
        with TempDir() as tmp:
            a = ts.run_tolerance(spec, tmp / "rp", base=expander(), plots=False, report=False)
            b = ts.run_tolerance(spec, tmp / "se", base=expander(), evaluator="session", keep_runs="best",
                                 plots=False, report=False)
            study = store.read_study(tmp / "se")
            self.assertEqual(study["evaluator"], evaluators.COMPENSATED_EVALUATORS["session"])
            self.assertEqual(parity.record_differences(tmp / "rp", tmp / "se"), {})
            self.assertEqual(a["compensation"]["states"], b["compensation"]["states"])
            self.assertEqual(run_dirs(tmp / "se"), ["s0000"])
            code, _out, err = invoke(study_tool.main, ["run", str(tmp / "se"), "--resume", "--evaluator",
                                                       "run_project"])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "STUDY_IDENTITY_CHANGED"))


@requires_engine
class SessionParityTests(unittest.TestCase):
    """Every requirement-based study spec in cases/ agrees between run_project and session (tolerance specs at two
    samples; ``scripts/check_session_parity.py`` runs them in full)."""

    def test_every_case_study_spec_is_compared_or_excluded(self):
        compared = {spec for _tool, spec, _base in parity.CASE_SPECS.values()}
        self.assertEqual(set(parity.study_files()), compared | set(parity.EXCLUDED))
        self.assertEqual(compared & set(parity.EXCLUDED), set())

    def test_case_spec_agrees(self):
        release = pinned_catalog(REPO / "cases" / "beam-expander" / "project.json")
        catalog = catalog_available(release)
        with TempDir() as tmp:
            for name in parity.CASE_SPECS:
                with self.subTest(name):
                    if parity.needs_catalog(name) and not catalog:
                        self.skipTest(f"catalog release {release}, which the case pins, is not stored here")
                    report = parity.compare(name, tmp, samples=2)
                    self.assertEqual((report["table"], report["records"], report["summary"]), ({}, {}, []))
                    # (two studies whose every run is refused agree as well)
                    self.assertNotEqual(report["session"]["status"], "NO_RESULT")
                    for _entry, record in aggregate.collect_records(tmp / f"{name}-session"):
                        if record.get("error") is None:
                            # selective: the session never builds the run record or the view (what else it skips
                            # depends on what the targets need)
                            not_computed = record["evaluation"]["not_computed"]
                            self.assertTrue({"record", "view"} <= set(not_computed), not_computed)
                            self.assertFalse(record["evaluation"]["complete"])


if __name__ == "__main__":
    unittest.main()
