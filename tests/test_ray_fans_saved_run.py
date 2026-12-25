"""Ray fans and field aberrations of a saved run, answered in this process: the same documents and refusals as from the
engine's 'results' and 'project paraxial' commands, with the run read once."""

from __future__ import annotations

import contextlib
import copy
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from os_optics_kit import field_aberrations, ray_fans
from tests.workflow_fixtures import ROOT, requires_engine


def _command(argv: list[str], **_options) -> subprocess.CompletedProcess:
    """The engine's command line, run here instead of in a process of its own."""
    from os_optics import cli

    start = next(i for i, word in enumerate(argv) if word in ("results", "project"))
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv[start:])
    return subprocess.CompletedProcess(argv, code, out.getvalue(), err.getvalue())


def _project() -> dict:
    """The ideal lens in two configurations, with a plane ahead of it, where the OPD of a ray is defined."""
    project = json.loads((ROOT / "cases/ideal-lens-focus/project.json").read_text(encoding="utf-8"))
    project["targets"] = []
    ahead = copy.deepcopy(project["observations"][0])
    ahead["observation_id"] = "ahead"
    ahead["pose"]["position_mm"][0] = 5.0
    project["observations"].append(ahead)
    lens = next(c for c in project["components"] if c["optical_role"] == "lens")
    moved = copy.deepcopy(lens["nominal_pose"])
    moved["position_mm"][0] += 1.0
    project["configurations"] = [
        {"configuration_id": name, "label": name,
         "component_poses": [{"instance_id": lens["instance_id"], "nominal_pose": pose}]}
        for name, pose in (("near", lens["nominal_pose"]), ("far", moved))]
    return project


@requires_engine
class SavedRunInThisProcess(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from os_optics.local.configurations import run_configured_project

        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.top = Path(cls.tmp.name) / "run"
        run_configured_project(_project(), output_dir=cls.top)
        cls.run_dir = cls.top / "configurations" / "far"

    def refusal(self, build, *args, **kwargs):
        with self.assertRaises((ray_fans.FanError, field_aberrations.FieldError)) as caught:
            build(*args, **kwargs)
        error = caught.exception
        return type(error), error.code, str(error), getattr(error, "engine_code", None), error.details

    def test_the_documents_are_those_of_the_commands(self):
        for monitor, status in (("ahead", "OK"), ("focus", "UNAVAILABLE")):
            with self.subTest(monitor=monitor):
                asked = ray_fans.collect(self.run_dir, monitor, runner=_command)
                self.assertEqual({w["status"] for w in asked["wavefronts"].values()}, {status})
                self.assertEqual(ray_fans.collect(self.run_dir, monitor), asked)
        self.assertEqual(ray_fans.load_run_identity(self.run_dir), ray_fans.load_run_identity(self.run_dir, _command))
        self.assertEqual(field_aberrations.build(self.run_dir, "focus"),
                         field_aberrations.build(self.run_dir, "focus", runner=_command))

    def test_the_run_is_read_once_and_no_engine_process_starts(self):
        from os_optics import results

        with mock.patch.object(subprocess, "run", side_effect=AssertionError("an engine process")), \
                mock.patch.object(results, "load_run", wraps=results.load_run) as load:
            document = ray_fans.build(self.run_dir, "focus", imaging={
                "quantities": [], "identity": {"physical": {"engine_input_hash": "a" * 64}}})
            self.assertEqual(document["imaging"]["run"]["status"], "MISMATCHED")
            self.assertEqual(load.call_count, 1)
            field_aberrations.build(self.run_dir, "focus")

    def test_the_refusals_are_those_of_the_commands(self):
        damaged = Path(self.tmp.name) / "damaged"
        shutil.copytree(self.run_dir, damaged)
        (damaged / "ray_data.json").write_text(json.dumps({"status": "TRACED", "paths": [{"path_id": 3}]}),
                                               encoding="utf-8")
        for run_dir, monitor, engine_code in ((self.run_dir, "nope", "MONITOR_NOT_FOUND"),
                                              (self.top, "focus", "CONFIGURATIONS_RUN"),
                                              (damaged, "focus", "RUN_NOT_READABLE"),
                                              (self.top / "absent", "focus", "RUN_NOT_READABLE")):
            with self.subTest(run=run_dir.name, monitor=monitor), \
                    mock.patch.object(subprocess, "run", side_effect=_command):
                refused = self.refusal(ray_fans.build, run_dir, monitor)
                self.assertEqual(refused[3], engine_code)
                self.assertEqual(refused, self.refusal(ray_fans.build, run_dir, monitor, runner=_command))

    def test_a_paraxial_refusal_is_that_of_the_command(self):
        project = _project()
        lens = next(c for c in project["components"] if c["optical_role"] == "lens")
        lens["optical_model_id"] = "absent"
        file = Path(self.tmp.name) / "no-model.json"
        file.write_text(json.dumps(project), encoding="utf-8")
        with mock.patch.object(subprocess, "run", side_effect=_command):
            refused = self.refusal(field_aberrations.paraxial_reference, file, project, "SRC", "focus", 532.0)
        self.assertEqual(refused[1], "EFL_NOT_STATED")
        self.assertEqual(refused, self.refusal(field_aberrations.paraxial_reference, file, project, "SRC", "focus",
                                               532.0, _command))


if __name__ == "__main__":
    unittest.main()
