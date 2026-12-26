"""kit#212: the commands that write results and figures refuse an output folder this process may not write with
``WRITE_DENIED`` (the system's own words kept, "reading works as usual"), as the tree commands do, instead of a bare
``PermissionError``; a ``PermissionError`` on a path the process cannot read is ``READ_DENIED``, and a folder named as an
input file is no refused access.

Each command test failed before: ``{"error": {"code": "PermissionError", "message": "[Errno 13] Permission denied:
..."}}`` (``field``: a traceback)."""

from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from tests.test_tree_read_only import refusal, unwritable
from tests.workflow_fixtures import TempDir, invoke, requires_matplotlib

from os_optics_kit import (analyze_measurements, cad_tool, cases, compare_runs, dfx_tool, edit_project, field_aberrations, figure, modulator, node_tool,
                           plot_results, ray_fans, render_views, sfr, skills, study_tool, team_tool)
from os_optics_kit import workflow_common as wc

DATA = Path(__file__).resolve().parents[1] / "cases" / "detector-measurements" / "data"
MEASURE = ["--x", "input_power_mW", "--signal", "signal_V", "--background", "dark_V", "--x-unit", "mW",
           "--signal-unit", "V"]


def denied(path) -> PermissionError:
    return PermissionError(errno.EACCES, "Permission denied", str(path))


class DeniedOutputTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        self.locked = self.tmp / "locked"
        self.locked.mkdir()

    def assert_write_denied(self, code, err, where):
        error = refusal(err)
        self.assertEqual((code, error["code"]), (wc.ERROR_EXIT, "WRITE_DENIED"), err)
        self.assertIn(f"cannot write {Path(where).as_posix()}", error["message"])
        self.assertIn("reading works as usual", error["message"])
        self.assertNotIn("Errno", err)

    def test_the_decision(self):
        readable = self.tmp / "input.csv"
        readable.write_text("x\n", encoding="utf-8")
        self.assertEqual(wc.denied_output(denied(self.tmp / "new.png")).code, "WRITE_DENIED")  # a new file
        self.assertEqual(wc.denied_output(denied(readable)).code, "WRITE_DENIED")  # an existing output
        self.assertEqual(wc.denied_output(OSError(errno.EROFS, "Read-only file system", str(readable))).code,
                         "WRITE_DENIED")
        self.assertIsNone(wc.denied_output(denied(self.tmp)))  # Windows: a folder opened as a file
        self.assertIsNone(wc.denied_output(FileNotFoundError(errno.ENOENT, "No such file", str(readable))))
        with mock.patch("builtins.open", side_effect=denied(readable)):
            self.assertEqual(wc.denied_output(denied(readable)).code, "READ_DENIED")  # an input it may not read
        with self.assertRaises(PermissionError):
            wc.refuse_denied_output(lambda: (_ for _ in ()).throw(denied(self.tmp)))
        with self.assertRaises(wc.WorkflowError):
            wc.refuse_denied_output(lambda: (_ for _ in ()).throw(denied(self.tmp / "new")))

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "needs POSIX permissions")
    def test_an_input_this_process_may_not_read_is_no_refused_write(self):
        """A closed file, a closed folder (a run in it was "cannot write .../manifest.json ... reading works as
        usual") and anything inside it are ``READ_DENIED``, whichever command meets them."""
        self.assert_closed_inputs_refused()

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "needs POSIX permissions")
    def test_a_closed_input_is_read_denied_where_pathlib_answers_false(self):
        """From Python 3.14 ``Path.exists``, ``is_file`` and ``is_dir`` answer False for a path this process may not
        look into instead of raising ``PermissionError`` (as ``os.path`` does). The same inputs stay ``READ_DENIED``,
        not a missing run, tree or cases folder. Failed on Python 3.14 before: ``INPUT_NOT_FOUND``,
        ``RUN_NOT_READABLE``, ``TREE_NOT_FOUND`` and ``BAD_ARGUMENT``."""
        with mock.patch.object(Path, "exists", lambda self, **_: os.path.exists(self)), \
                mock.patch.object(Path, "is_file", lambda self, **_: os.path.isfile(self)), \
                mock.patch.object(Path, "is_dir", lambda self, **_: os.path.isdir(self)):
            self.assert_closed_inputs_refused()

    def test_raise_if_unreadable(self):
        missing = self.tmp / "missing" / "manifest.json"
        wc.raise_if_unreadable(missing)  # nothing there: no refused read
        wc.raise_if_unreadable(self.tmp)
        with mock.patch("os.lstat", side_effect=denied(missing)):
            with self.assertRaises(PermissionError) as raised:
                wc.raise_if_unreadable(missing)
        self.assertEqual(raised.exception.filename, os.fspath(missing))

    def assert_closed_inputs_refused(self):
        run = self.locked / "run"
        run.mkdir()
        (run / "manifest.json").write_text("{}", encoding="utf-8")
        closed = self.tmp / "closed.json"
        closed.write_text("{}", encoding="utf-8")
        out = ["--out", str(self.tmp / "out")]
        for shut, path, main, argv in (
                (self.locked, run, figure.main, [str(run), *out, "--format", "html"]),
                (closed, closed, figure.main, [str(closed), *out, "--format", "html"]),
                (closed, closed, analyze_measurements.main, [str(closed), *out, *MEASURE]),
                (run, run, compare_runs.main, [str(run), str(run)]),
                (self.locked, self.locked, node_tool.main, ["status", "--workspace", str(self.locked)]),
                (self.locked, self.locked, cases.main, ["list", "--root", str(self.locked)])):
            with self.subTest(main.__module__, shut=shut.name):
                shut.chmod(0)
                try:
                    code, stdout, err = invoke(main, argv)
                finally:
                    shut.chmod(0o700)
                self.assertIsNone(stdout)
                error = refusal(err)
                self.assertEqual((code, error["code"]), (wc.ERROR_EXIT, "READ_DENIED"), err)
                self.assertIn(f"may not read {shut.as_posix()}", error["message"])
                self.assertTrue(error["path"].startswith(path.as_posix()), error)

    @requires_matplotlib
    def test_measurements(self):
        out = self.locked / "m"
        with unwritable(self.locked):
            code, stdout, err = invoke(analyze_measurements.main,
                                       [str(DATA / "detector_response.csv"), "--out", str(out), *MEASURE])
        self.assertIsNone(stdout)
        self.assert_write_denied(code, err, out)
        self.assertFalse(out.exists())

    def test_measurements_with_a_folder_for_its_input_is_no_refused_write(self):
        code, _, err = invoke(analyze_measurements.main, [str(self.tmp), "--out", str(self.tmp / "m"), *MEASURE])
        self.assertEqual(code, wc.ERROR_EXIT)
        self.assertNotEqual(refusal(err)["code"], "WRITE_DENIED", err)

    @requires_matplotlib
    def test_plot(self):
        data = self.tmp / "bars.json"
        data.write_text(json.dumps({"labels": ["a"], "values": [1.0], "unit": "mm", "title": "t"}), encoding="utf-8")
        out = self.locked / "plots"
        with unwritable(self.locked):
            code, _, err = invoke(plot_results.main, ["bars", str(data), "--out", str(out)])
        self.assert_write_denied(code, err, out)

    def test_a_case_copy_and_the_skill(self):
        for command, arguments, folder in ((cases, ["copy", "ideal-lens-focus"], "ideal-lens-focus"),
                                           (skills, ["install"], "optical-design")):
            with self.subTest(folder=folder), unwritable(self.locked):
                code, stdout, err = invoke(command.main, [*arguments, "--dest", str(self.locked)])
            self.assertIsNone(stdout)
            self.assert_write_denied(code, err, self.locked / folder)

    def test_sfr(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("needs numpy")
        edge = self.tmp / "edge.npy"
        np.save(edge, sfr.synthetic_edge((60, 48), 5.0, 0.5))
        out = self.locked / "sfr"
        with unwritable(self.locked):
            code, _, err = invoke(sfr.main, [str(edge), "--out", str(out), "--no-plot"])
        self.assert_write_denied(code, err, out)

    def test_field(self):
        out = self.locked / "field.json"
        with mock.patch.object(field_aberrations, "build", return_value={"fields": [], "unreached_fields": []}), \
                unwritable(self.locked):
            code, stdout, err = invoke(field_aberrations.main, ["run", "--monitor", "IMG", "--out", str(out)])
        self.assertIsNone(stdout)
        self.assert_write_denied(code, err, out)

    def test_render(self):
        out = self.locked / "views"

        def run(args):
            os.makedirs(out)

        with mock.patch.object(render_views, "run", run), unwritable(self.locked):
            code, stdout, err = invoke(render_views.main, ["run", "--out", str(out)])
        self.assertIsNone(stdout)
        error = refusal(err)
        self.assertEqual((code, error["code"]), (wc.ERROR_EXIT, "WRITE_DENIED"), err)
        self.assertIn(f"cannot write {out.as_posix()}", error["message"])

    def test_a_folder_named_as_the_output_file(self):
        """kit#218: the same one-line refusal on every system, before anything is computed or read."""
        folder = str(self.locked)
        for main, argv in (
                (field_aberrations.main, ["run", "--monitor", "IMG", "--out", folder]),
                (ray_fans.main, ["run", "--monitor", "IMG", "--out", folder]),
                (edit_project.main, ["base.json", "--edits", "edits.json", "--out", folder]),
                (edit_project.main, ["base.json", "--edits", "edits.json", "--out", "new.json", "--changes", folder]),
                (modulator.main, ["profile", "generic", "--out", folder]),
                (cad_tool.main, ["inspect", "lens.step", "--report", folder]),
                (node_tool.main, ["checkout", "main", "--out", folder]),
                (team_tool.main, ["brief", "lead", "--out", folder]),
                (dfx_tool.main, ["profile", "show", "--format", "json", "--out", folder]),
                (study_tool.main, ["imaging", "producer", "--revision", "0" * 40, "--out", folder])):
            with self.subTest(main.__module__, argv=argv[0]):
                code, stdout, err = invoke(main, argv)
                self.assertIsNone(stdout)
                error = refusal(err)
                self.assertEqual((code, error["code"]), (wc.ERROR_EXIT, "OUTPUT_IS_DIRECTORY"), err)
                self.assertEqual(err.count("\n"), 1, err)
        self.assertEqual(list(self.locked.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
