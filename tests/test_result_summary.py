"""Offline regression checks of os_optics_kit.result_summary against the os-optics results API.

Run from the repository root: python -m unittest discover -s tests -v
"""

from contextlib import redirect_stderr, redirect_stdout
import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from os_optics_kit import result_summary
from os_optics_kit.result_summary import emit_cli, summarize_results
from tests.workflow_fixtures import HAS_ENGINE, requires_engine

if HAS_ENGINE:
    from os_optics.contracts import (
        PowerBudget, TargetResult, ValidationIssue, ValidationResult, ValidationSummary,
    )
    from os_optics.results import RunResults, results_from_engine


ROOT = Path(__file__).resolve().parents[1]
# the ideal-lens-focus case script, whose summary output is result_summary's
IDEAL = ROOT / "cases" / "ideal-lens-focus" / "ideal_lens_focus.py"


def engine_result(status="PASS", **kwargs):
    # Current results record completion explicitly. Pass outcome=None for pre-outcome archives.
    kwargs.setdefault("outcome", {"execution": {"outcome": "COMPLETED", "termination": "COMPLETED", "complete": True},
                                  "requirements": {"declared": bool(kwargs.get("targets"))}})
    return ValidationResult(status=status, summary=ValidationSummary(), **kwargs)


def invoke(workflow):
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = emit_cli(workflow)
    return code, stdout.getvalue(), stderr.getvalue()


class ResultSummaryTests(unittest.TestCase):
    @requires_engine
    def test_a_path_without_a_run_is_refused_with_what_it_is_and_how_a_run_is_made(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, folder = Path(tmp) / "project.json", Path(tmp) / "case"
            project.write_text('{"schema": "opensci.project"}', encoding="utf-8")
            folder.mkdir()
            for path, found in ((project, "it is a file"), (folder, "it holds no manifest.json"),
                                (Path(tmp) / "runn", "it does not exist")):
                stdout, stderr = io.StringIO(), io.StringIO()
                with self.subTest(found=found), redirect_stdout(stdout), redirect_stderr(stderr):
                    self.assertEqual(result_summary.main([str(path)]), 4)
                error = json.loads(stderr.getvalue())["error"]
                self.assertEqual(error["code"], "RUN_NOT_READABLE")
                self.assertIn(found, error["message"])
                self.assertIn(f'project run "{path}"' if path == project else "project run PROJECT.json", error["message"])

    def test_a_file_of_a_run_is_answered_with_the_run_folder(self):
        """It was offered to 'os-optics project run' as if it were a Project."""
        from os_optics_kit.workflow_common import not_a_run

        with tempfile.TemporaryDirectory() as tmp:
            run, configurations, other = (Path(tmp) / name for name in ("run", "configurations", "figures"))
            for folder, schema in ((run, "opensci.local_run"), (configurations, "opensci.local_configurations_run"),
                                   (other, "os-optics.figure.manifest")):
                folder.mkdir()
                (folder / "manifest.json").write_text(json.dumps({"schema": schema}), encoding="utf-8")
                (folder / "result.json").write_text("{}", encoding="utf-8")
            for name in ("manifest.json", "result.json"):
                for folder in (run, configurations):
                    self.assertTrue(not_a_run(folder / name).endswith(f'a file of the run "{folder}"; give that folder'))
                self.assertIn("project run PROJECT.json", not_a_run(other / name))

    @requires_engine
    def test_failed_and_cancelled_execution_override_unassessed_requirements(self):
        from os_optics_kit import workflow_common as wc
        results = results_from_engine(engine_result())
        for state in ("FAILED", "CANCELLED"):
            with self.subTest(state=state):
                native = results.targets()
                native["outcome"] = {"execution": {"outcome": state}, "requirements": {}}
                with patch.object(RunResults, "targets", return_value=native):
                    summary = summarize_results(results)
                self.assertEqual(summary["requirement_outcome"], "ERROR")
                self.assertEqual(wc.sample_from_summary(summary)["outcome"], "ERROR")
                code, stdout, stderr = invoke(lambda: summary)
                self.assertEqual((code, stderr), (4, ""))
                self.assertEqual(json.loads(stdout)["outcome"]["execution"]["outcome"], state)

    @requires_engine
    def test_legacy_result_does_not_establish_execution_completion(self):
        from os_optics_kit import workflow_common as wc

        met = TargetResult(target_id="spot", metric="beam_radius_mm", value=0.25, maximum=0.3, unit="mm", status="PASS")
        unmet = TargetResult(target_id="spot", metric="beam_radius_mm", value=0.4, maximum=0.3, unit="mm", status="FAIL")
        for targets, status, expected in (((), "UNKNOWN", "UNKNOWN"), ((met,), "PASS", "UNKNOWN"),
                                          ((unmet,), "FAIL", "FAIL")):
            with self.subTest(status=status):
                result = results_from_engine(engine_result(status, targets=targets, outcome=None))
                summary = summarize_results(result)
                self.assertIsNone(summary["outcome"])
                self.assertEqual(summary["status"], status)
                self.assertEqual(summary["requirement_outcome"], expected)
                self.assertIn("EXECUTION_NOT_RECORDED", [n["code"] for n in summary["notices"]])
                record = wc.sample_from_summary(summary)
                self.assertEqual((record["outcome"], wc.record_outcome(record)), (expected, expected))
                code, stdout, stderr = invoke(lambda: summary)
                self.assertEqual((code, stderr), (3, ""))
                self.assertEqual(json.loads(stdout)["targets"], summary["targets"])

    def test_summary_checks_engine_release_before_reading_a_run(self):
        from os_optics_kit import result_summary
        from tests.workflow_fixtures import invoke as command

        for installed, expected in ((None, "ENGINE_NOT_INSTALLED"), ("0.18.0", "ENGINE_UNSUPPORTED"),
                                    ("0.20.0", "ENGINE_UNSUPPORTED")):
            # A released Kit's metadata: a development build also accepts the one Engine that it was built for.
            with self.subTest(installed=installed), patch("os_optics_kit._engine.engine_version", return_value=installed), \
                    patch("importlib.metadata.requires", return_value=["os-optics>=0.19,<0.20"]), \
                    patch.object(result_summary, "summarize_run", side_effect=AssertionError("read before version check")):
                code, stdout, stderr = command(result_summary.main, ["run"])
                self.assertEqual((code, stdout), (4, None))
                self.assertEqual(json.loads(stderr)["error"]["code"], expected)

    @requires_engine
    def test_partial_execution_is_unknown_and_exits_3(self):
        """A PARTIAL run (a compute budget was reached) did not complete: without targets it is UNKNOWN, not
        NOT_APPLICABLE, and it exits 3, the Engine's ``requirements`` code for an incomplete calculation."""
        results = results_from_engine(engine_result("WARNING"))
        native = results.targets()
        native["outcome"] = {"execution": {"outcome": "PARTIAL", "budgets": {"exhausted": ["max_trace_steps"]}},
                             "requirements": {}}
        with patch.object(RunResults, "targets", return_value=native):
            summary = summarize_results(results)
        self.assertEqual(summary["requirement_outcome"], "UNKNOWN")
        code, stdout, stderr = invoke(lambda: summary)
        self.assertEqual((code, stderr), (3, ""))
        self.assertEqual(json.loads(stdout)["outcome"]["execution"]["outcome"], "PARTIAL")

    def test_exit_code_of_a_partial_run_comes_before_its_class(self):
        for outcome, completed in (("UNKNOWN", 2), ("FAIL", 1), ("OUT_OF_MODEL", 3)):
            for execution, expected in (("COMPLETED", completed), ("PARTIAL", 3)):
                with self.subTest(outcome=outcome, execution=execution):
                    code, _stdout, stderr = invoke(lambda: {"status": "WARNING", "requirement_outcome": outcome,
                                                            "outcome": {"execution": {"outcome": execution}}})
                    self.assertEqual((code, stderr), (expected, ""))

    @requires_engine
    def test_all_scientific_statuses_produce_json_and_matching_exit_codes(self):
        for status, expected in (
            ("PASS", 0), ("WARNING", 0), ("NOT_APPLICABLE", 0),
            ("FAIL", 1), ("UNKNOWN", 2), ("OUT_OF_MODEL_SCOPE", 3),
        ):
            with self.subTest(status=status):
                results = results_from_engine(engine_result(status))
                code, stdout, stderr = invoke(lambda: summarize_results(results))
                summary = json.loads(stdout)
                self.assertEqual((code, stderr), (0, ""))  # no requirements in these synthetic records
                self.assertEqual(summary["requirement_outcome"], "NOT_APPLICABLE")
                self.assertEqual(summary["status"], status)
                self.assertEqual(summary["engine_status"], status)
                self.assertIsNone(summary["validation_status"])

    @requires_engine
    def test_missing_power_and_empty_targets_are_explicit(self):
        summary = summarize_results(results_from_engine(engine_result()))
        self.assertEqual(summary["targets"], [])
        self.assertEqual(summary["power_budget"], {"available": False})
        self.assertNotIn("power_budget_details", summary)
        self.assertEqual(summary["integrity"]["checked"], False)

    @requires_engine
    def test_targets_preserve_units_bounds_zero_values_and_diagnostics(self):
        targets = (
            TargetResult(target_id="upper", metric="beam_radius_mm", value=0,
                         unit="mm", maximum=0, observation_id="focus", status="PASS"),
            TargetResult(target_id="lower", metric="power_W", value=1,
                         unit="W", minimum=0, device_id="detector", status="PASS"),
            TargetResult(target_id="interval", metric="power_W", value=0.5,
                         unit="W", minimum=0, maximum=1, status="PASS"),
            TargetResult(target_id="exact", metric="power_W", value=None,
                         unit="W", target_value=0, tolerance=0, status="UNKNOWN",
                         message="Supply the missing observation", issue_codes=("MONITOR_MISSED",)),
        )
        summary = summarize_results(results_from_engine(engine_result("UNKNOWN", targets=targets)))
        rows = {row["id"]: row for row in summary["targets"]}
        self.assertEqual(rows["upper"]["bounds"], {"maximum": 0})
        self.assertEqual(rows["upper"]["value"], 0)
        self.assertEqual(rows["upper"]["unit"], "mm")
        self.assertEqual(rows["upper"]["observation_id"], "focus")
        self.assertEqual(rows["lower"]["bounds"], {"minimum": 0})
        self.assertEqual(rows["lower"]["device_id"], "detector")
        self.assertEqual(rows["interval"]["bounds"], {"minimum": 0, "maximum": 1})
        self.assertEqual(rows["exact"]["bounds"], {"target_value": 0, "tolerance": 0})
        self.assertIsNone(rows["exact"]["value"])
        self.assertEqual(rows["exact"]["status"], "UNKNOWN")
        self.assertEqual(rows["exact"]["message"], "Supply the missing observation")
        self.assertEqual(rows["exact"]["issue_codes"], ["MONITOR_MISSED"])
        json.dumps(summary, allow_nan=False)

    @requires_engine
    def test_actionable_issue_context_is_not_truncated(self):
        issue = ValidationIssue(
            code="MONITOR_MISSED", status="WARNING", message="Beam missed the detector",
            location="observation:focus", affected_targets=("spot_radius",),
            numerical_context={"offset_mm": 5.0}, suggested_action="Move the detector",
        )
        summary = summarize_results(results_from_engine(engine_result("WARNING", issues=(issue,))))
        self.assertEqual(summary["issues"], [issue.model_dump(mode="json")])

    @requires_engine
    def test_full_power_ledger_is_only_in_explicit_details(self):
        budget = PowerBudget(
            total_input_W=1, total_sinks={"ESCAPED": 1},
            entries=({"kind": "ESCAPED", "power_W": 1, "source_id": "L",
                      "spectral_index": 0, "wavelength_nm": 532, "detail": "End of path"},),
        )
        results = results_from_engine(engine_result(power_budget=budget))
        compact = summarize_results(results)
        detail = summarize_results(results, details=True)
        self.assertEqual(detail["power_budget_details"], results.power_budget())
        self.assertTrue(detail["power_budget_details"]["entries"])
        self.assertTrue(detail["power_budget_details"]["rows"])
        self.assertEqual(compact["power_budget"]["total_sinks"], {"ESCAPED": 1})
        self.assertEqual(compact["power_budget"]["total_input_W"], 1)
        for field in ("entries", "rows", "lines", "by_element"):
            self.assertNotIn(field, compact["power_budget"])
        detail.pop("power_budget_details")
        self.assertEqual(compact, detail)

    @requires_engine
    def test_local_validation_scope_and_element_models_survive(self):
        scope = [{"instance_id": "Lens", "code": "CATALOG_SCOPE", "message": "Select a supported model"}]
        models = [{"instance_id": "Lens", "fidelity": "IDEAL_THIN_ELEMENT",
                   "approximations": ["SUBSTRATE_NOT_MODELLED"]}]
        results = RunResults(engine_result(), manifest={
            "status": {"engine_status": "PASS", "validation_status": "OUT_OF_MODEL_SCOPE",
                       "model_scope_issues": scope}, "element_models": models,
        })
        code, stdout, stderr = invoke(lambda: summarize_results(results))
        summary = json.loads(stdout)
        self.assertEqual((code, stderr), (0, ""))  # unrelated scope, no target requirements
        self.assertEqual(summary["status"], "OUT_OF_MODEL_SCOPE")
        self.assertEqual(summary["engine_status"], "PASS")
        self.assertEqual(summary["validation_status"], "OUT_OF_MODEL_SCOPE")
        self.assertEqual(summary["model_scope_issues"], scope)
        self.assertEqual(summary["element_models"], models)

    @requires_engine
    def test_null_validation_status_falls_back_to_engine(self):
        results = RunResults(engine_result(), manifest={"status": {"validation_status": None}})
        summary = summarize_results(results)
        self.assertEqual(summary["status"], "PASS")
        self.assertIsNone(summary["validation_status"])

    @requires_engine
    def test_integrity_failure_is_summarized_with_its_record(self):
        from os_optics_kit.result_summary import EXIT_CODES

        results = RunResults(engine_result(), integrity_problems=("simulation_result hash mismatch",))
        summary = summarize_results(results)
        self.assertEqual(summary["integrity"], {"checked": True, "consistent": False,
                                                "problems": ["simulation_result hash mismatch"]})
        self.assertEqual(summary["status"], "PASS")
        code, stdout, stderr = invoke(lambda: summarize_results(results))
        self.assertEqual((code, stderr), (EXIT_CODES[summary["requirement_outcome"]], ""))
        self.assertFalse(json.loads(stdout)["integrity"]["consistent"])

    @requires_engine
    def test_unknown_future_status_fails_closed(self):
        results = RunResults(engine_result(), manifest={"status": {"validation_status": "FUTURE_STATUS"}})
        code, stdout, stderr = invoke(lambda: summarize_results(results))
        self.assertEqual((code, stdout), (4, ""))
        self.assertIn("FUTURE_STATUS", json.loads(stderr)["error"]["message"])

    @requires_engine
    def test_in_memory_summary_never_calls_the_simulator(self):
        results = results_from_engine(engine_result())
        with patch("os_optics.validate", side_effect=AssertionError("simulation called")), \
             patch("os_optics.validate_with_ray_paths", side_effect=AssertionError("simulation called")), \
             patch("os_optics.local.run_optical_project", side_effect=AssertionError("simulation called")):
            summary = summarize_results(results, artifacts={"simulation_result": Path("result.json")})
        self.assertEqual(summary["artifacts"], {"simulation_result": "result.json"})

    def test_workflow_logging_is_separate_from_summary(self):
        def workflow():
            print("Simulation diagnostic")
            return {"status": "PASS", "requirement_outcome": "PASS", "message": "光束"}

        code, stdout, stderr = invoke(workflow)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["message"], "光束")
        self.assertEqual(stderr, "Simulation diagnostic\n")

    def test_runtime_and_nonfinite_serialization_errors_leave_stdout_empty(self):
        def broken_workflow():
            raise ValueError("Invalid project")

        for workflow in (broken_workflow, lambda: {"status": "PASS", "value": float("nan")}):
            with self.subTest(workflow=workflow):
                code, stdout, stderr = invoke(workflow)
                self.assertEqual((code, stdout), (4, ""))
                self.assertIn("message", json.loads(stderr)["error"])

    def test_an_error_keeps_its_code_and_message_beside_its_own_details(self):
        class Refused(ValueError):  # like the Engine's LocalRunError, whose document holds only its problems
            def as_dict(self):
                return {"problems": [{"code": "CATALOG_NOT_AVAILABLE"}]}

        def workflow():
            raise Refused("no catalog release")

        code, stdout, stderr = invoke(workflow)
        self.assertEqual((code, stdout), (4, ""))
        self.assertEqual(json.loads(stderr)["error"], {"code": "Refused", "message": "no catalog release",
                                                       "problems": [{"code": "CATALOG_NOT_AVAILABLE"}]})


@requires_engine
class IdealLensCliTests(unittest.TestCase):
    def run_example(self, *args):
        return subprocess.run([sys.executable, str(IDEAL), *map(str, args)],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)

    def test_passing_and_failing_runs_preserve_complete_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, bound, expected_status, expected_exit in (
                ("passing", "0.05", "PASS", 0), ("failing", "0.001", "FAIL", 1),
            ):
                with self.subTest(name=name):
                    output = Path(directory) / name
                    completed = self.run_example("--out", output, "--maximum-radius-mm", bound)
                    self.assertEqual(completed.returncode, expected_exit, completed.stderr)
                    summary = json.loads(completed.stdout)
                    self.assertEqual(summary["status"], expected_status)
                    target = summary["targets"][0]
                    self.assertEqual(target["unit"], "mm")
                    self.assertEqual(target["bounds"], {"maximum": float(bound)})
                    self.assertEqual(target["status"], expected_status)
                    self.assertNotIn("power_budget_details", summary)
                    self.assertNotIn("view_command", summary)
                    self.assertFalse((output / "manifest.json").exists())
                    files = {role: json.loads(Path(summary["artifacts"][role]).read_text(encoding="utf-8"))
                             for role in ("engine_request", "simulation_result", "ray_data")}
                    self.assertEqual(files["simulation_result"]["status"], expected_status)
                    self.assertTrue(files["simulation_result"]["paths"])
                    self.assertTrue(files["simulation_result"]["power_budget"]["entries"])
                    self.assertTrue(files["ray_data"])
                    self.assertEqual(files["engine_request"]["project"]["targets"][0]["maximum"], float(bound))
                    with Path(summary["exports"]["arrivals_csv"]).open(encoding="utf-8", newline="") as stream:
                        self.assertTrue(list(csv.DictReader(stream)))

    def test_details_includes_complete_power_entries_and_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            completed = self.run_example("--out", directory, "--details")
            self.assertEqual(completed.returncode, 0, completed.stderr)
            summary = json.loads(completed.stdout)
            self.assertTrue(summary["power_budget_details"]["entries"])
            self.assertTrue(summary["power_budget_details"]["rows"])

    def test_invalid_input_and_usage_produce_json_errors_without_artifacts(self):
        for args in (("--maximum-radius-mm", "-1"), ("--maximum-radius-mm", "nan"),
                     ("--maximum-radius-mm", "inf"), ("--maximum-radius-mm", "invalid"),
                     ("--unknown-option",)):
            with self.subTest(args=args), tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "must-not-exist"
                completed = self.run_example("--out", output, *args)
                self.assertEqual((completed.returncode, completed.stdout), (4, ""))
                self.assertTrue(json.loads(completed.stderr)["error"]["message"])
                self.assertFalse(output.exists())


class FrameNameTests(unittest.TestCase):
    def test_a_drive_root_is_no_import_root(self):
        """A program started from ``/`` (or ``C:\\``) has the drive root as its current folder, an entry of
        sys.path: relative to it, a frame of the user's would read as its whole path. It is skipped: the frame then
        reads as its bare file name, and a frame under a real root still reads relative to it."""
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            user = Path(tmp) / "home" / "someuser" / "proj"
            user.mkdir(parents=True)
            (user / "bug.py").write_text("x = 1\n", encoding="utf-8")
            frame = SimpleNamespace(filename=str(user / "bug.py"), lineno=2, name="main")
            drive = Path(Path(tmp).resolve().anchor)
            with patch.object(sys, "path", ["", str(drive)]), patch("os.getcwd", return_value=str(drive)):
                self.assertEqual(result_summary._frame_name(frame), "bug.py:2 in main")
            with patch.object(sys, "path", [str(drive), str(user.parent)]):  # proj is no package: its bare name
                self.assertEqual(result_summary._frame_name(frame), "bug.py:2 in main")
            (user / "__init__.py").write_text("", encoding="utf-8")
            with patch.object(sys, "path", [str(drive), str(user.parent)]):  # a package: relative to its root
                self.assertEqual(result_summary._frame_name(frame), "proj/bug.py:2 in main")

    def test_a_root_above_the_users_folder_names_no_user(self):
        """Failed before: an import root that is a parent of a user's folder (``/home``, ``C:\\Users``) named the frame
        ``someuser/proj/bug.py``. A Kit or Engine frame is named relative to its package, wherever it is."""
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            homes = Path(tmp).resolve() / "home"
            user = homes / "someuser" / "proj"
            user.mkdir(parents=True)
            (user / "bug.py").write_text("x = 1\n", encoding="utf-8")
            (user / "__init__.py").write_text("", encoding="utf-8")
            frame = SimpleNamespace(filename=str(user / "bug.py"), lineno=2, name="main")
            with patch.object(sys, "path", [str(homes)]):
                self.assertEqual(result_summary._frame_name(frame), "bug.py:2 in main")
            with patch.object(sys, "path", [str(homes / "someuser")]), \
                    patch.object(Path, "home", return_value=Path("/elsewhere/proj")):  # the home folder's own name
                self.assertEqual(result_summary._frame_name(frame), "bug.py:2 in main")
            for package in ("os_optics_kit", "os_optics"):
                inside = homes / "someuser" / "venv" / package / "viewer" / "x.py"
                frame = SimpleNamespace(filename=str(inside), lineno=7, name="f")
                with self.subTest(package), patch.object(sys, "path", [str(homes)]):
                    self.assertEqual(result_summary._frame_name(frame), f"{package}/viewer/x.py:7 in f")


if __name__ == "__main__":
    unittest.main()
