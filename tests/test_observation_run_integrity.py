"""Use the same verified run files for the optical result and its project identity."""

from __future__ import annotations

from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from os_optics_kit.observation import evaluate, from_run
from os_optics_kit.observation.evidence import physics_key
from tests.workflow_fixtures import TempDir, plane, requires_engine, source

_PLACEMENT = {"kind": "placement", "options": {"points_mm": [[1, 2, -3]],
                                               "board": {"center_mm": [0, 0, 0], "normal": [0, 0, 1]}}}


def _run(path, minimum=0.0001):
    from os_optics.local import EvaluationSession

    target = {"target_id": "light", "observation_id": "D", "metric": "power_W", "minimum": minimum, "unit": "W"}
    project = {"schema": "opensci.project", "project_schema_version": "2.0", "design_intent": "OPTICAL_SYSTEM",
               "components": [source(power_w=0.001)], "observations": [plane("D", 10)], "targets": [target],
               "materials": []}
    EvaluationSession().evaluate(project, outputs=("complete",)).write_run(path)


@requires_engine
class RunIntegrityTests(unittest.TestCase):
    def test_pass_and_fail_are_both_readable(self):
        from os_optics.results import load_run

        with TempDir() as tmp:
            for minimum, verdict in ((0.0001, "PASS"), (0.01, "FAIL")):
                with self.subTest(verdict=verdict):
                    path = tmp / verdict
                    _run(path, minimum)
                    loaded = load_run(path, verify=True)
                    self.assertEqual(loaded.result.status.value, verdict)
                    evidence = from_run(path)
                    self.assertEqual(evidence["scope"]["source"], "verified_run")
                    self.assertEqual(evidence["identity"]["result_hash"], loaded.identity()["result_hash"])
                    self.assertAlmostEqual(evidence["planes"]["D"]["power_W"], 0.001)

    def test_readable_replacement_is_not_verified_and_never_triggers_a_trace(self):
        from os_optics.results import load_run

        with TempDir() as tmp:
            path = tmp / "run"
            _run(path)
            project = path / "project.json"
            changed = json.loads(project.read_bytes())
            changed["components"][0]["source_model"]["power_w"] = 0.002
            project.write_text(json.dumps(changed), encoding="utf-8")
            self.assertTrue(load_run(path, verify=True).integrity_problems)
            with self.assertRaisesRegex(ValueError, "integrity"):
                from_run(path)
            report = evaluate({"run": path, "checks": ["power", _PLACEMENT]})
            self.assertEqual(report["cost"]["traces"], 0)
            self.assertIsNone(report["evidence"])
            self.assertEqual(report["checks"]["power"]["status"], "invalid")
            self.assertEqual(report["checks"]["placement"]["status"], "ok")

    def test_verified_project_is_not_reread_after_loading(self):
        from os_optics.results import load_run

        with TempDir() as tmp:
            path = tmp / "run"
            _run(path)
            loaded = load_run(path, verify=True)
            (path / "project.json").write_bytes(b"{}")
            with patch("os_optics.results.load_run", return_value=loaded) as load:
                evidence = from_run(path)
            load.assert_called_once_with(path, verify=True)
            self.assertEqual(evidence["identity"]["physics_key"], physics_key(loaded.project))
            self.assertEqual(evidence["target_planes"], ["D"])
            for invalid in (replace(loaded, integrity_problems=None), replace(loaded, project=None)):
                with patch("os_optics.results.load_run", return_value=invalid), self.assertRaises(ValueError):
                    from_run(path)

    def test_no_selected_measurement_needs_a_load_and_loader_errors_propagate(self):
        from os_optics.results import ResultsError

        with TempDir() as tmp:
            with patch("os_optics.results.load_run") as load:
                self.assertEqual(evaluate({"run": tmp, "checks": []})["execution"], "skipped")
                self.assertEqual(evaluate({"run": tmp, "checks": [_PLACEMENT]})["execution"], "completed")
                load.assert_not_called()
            with self.assertRaises(ResultsError):
                from_run(tmp)
