"""kit#212: the commands that write results and figures refuse an output folder this process may not write with
``WRITE_DENIED`` (the system's own words kept, "reading works as usual"), as the tree commands do, instead of a bare
``PermissionError``; a ``PermissionError`` on a path the process cannot read is ``READ_DENIED``, and a folder named as an
input file is no refused access.

Each command test failed before: ``{"error": {"code": "PermissionError", "message": "[Errno 13] Permission denied:
..."}}`` (``field``: a traceback)."""

from __future__ import annotations

import contextlib
import errno
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from tests.test_tree_read_only import refusal, unwritable
from tests.workflow_fixtures import TempDir, invoke, requires_matplotlib

from os_optics_kit import cli
from os_optics_kit import (analyze_measurements, cad_tool, cases, compare_runs, dfx_tool, edit_project, field_aberrations, figure, modulator, node_tool,
                           plot_results, ray_fans, render_views, sfr, skills, study_tool, team_tool)
from os_optics_kit import workflow_common as wc

DATA = Path(__file__).resolve().parents[1] / "cases" / "detector-measurements" / "data"
MEASURE = ["--x", "input_power_mW", "--signal", "signal_V", "--background", "dark_V", "--x-unit", "mW",
           "--signal-unit", "V"]


#: ``(label, argv)`` of every command given an input inside the closed folder ``{L}`` (kit#354); ``{T}``, ``{O}``:
#: folders it may read and write.
CLOSED_INPUTS = (
    ("summary", ["summary", "{L}/run"]),
    ("edit", ["edit", "{L}/project.json", "--describe"]),
    ("edit --edits", ["edit", "{T}/project.json", "--edits", "{L}/input.json", "--out", "{O}/new.json"]),
    ("sweep", ["sweep", "{L}/spec.json", "--out", "{O}/sweep"]),
    ("sweep --base", ["sweep", "{T}/project.json", "--base", "{L}/project.json", "--out", "{O}/sweep2"]),
    ("compare", ["compare", "{L}/run", "{L}/run"]),
    ("plot sweep", ["plot", "sweep", "{L}/study", "--y", "t", "--out", "{O}/plot"]),
    ("plot power", ["plot", "power", "{L}/run", "--out", "{O}/power"]),
    ("plot bars", ["plot", "bars", "{L}/input.json", "--out", "{O}/bars"]),
    ("report", ["report", "{L}/study"]),
    ("sensitivity", ["sensitivity", "{L}/spec.json", "--out", "{O}/sensitivity"]),
    ("sensitivity --intervene", ["sensitivity", "{T}/project.json", "--intervene", "{L}/study", "--out", "{O}/s2"]),
    ("tolerance", ["tolerance", "{L}/spec.json", "--out", "{O}/tolerance"]),
    ("measurements", ["measurements", "{L}/input.csv", "--out", "{O}/m", *MEASURE]),
    ("fans", ["fans", "{L}/run", "--monitor", "IMG"]),
    ("field", ["field", "{L}/run", "--monitor", "IMG"]),
    ("sfr", ["sfr", "{L}/edge.npy", "--out", "{O}/sfr"]),
    ("study run", ["study", "run", "{L}/study"]),
    ("study status", ["study", "status", "{L}/study"]),
    ("study aggregate", ["study", "aggregate", "{L}/study"]),
    ("study budget", ["study", "budget", "{L}/study"]),
    ("study candidates", ["study", "candidates", "{L}/project.json", "--out", "{O}/candidates"]),
    ("study imaging import", ["study", "imaging", "import", "{L}/project.json", "--profiles", "{L}/input.json",
                              "--out", "{O}/imaging"]),
    ("image simulate", ["image", "simulate", "{L}/run", "{L}/scene.png", "--monitor", "IMG", "--source", "S",
                        "--rgb-wavelengths-nm", "600", "550", "450", "--field-width-deg", "1", "--field-height-deg",
                        "1", "--width", "4", "--height", "4", "--pixel-pitch-mm", "0.01", "--out", "{O}/image"]),
    ("mtf", ["mtf", "{L}/run", "--monitor", "IMG", "--out", "{O}/mtf"]),
    ("mtf --imaging", ["mtf", "--imaging", "{L}/input.json", "--out", "{O}/mtf2"]),
    ("field-points", ["field-points", "{L}/project.json", "--plane", "IMG", "--angles-deg", "0", "--out", "{O}/fp"]),
    ("optimize", ["optimize", "{L}/spec.json", "--out", "{O}/optimize"]),
    ("architecture", ["architecture", "{L}/spec.json", "--out", "{O}/architecture"]),
    ("zos reli", ["zos", "reli", "{L}/spec.json", "--out", "{O}/reli"]),
    ("zoom", ["zoom", "{L}/spec.json", "--out", "{O}/zoom"]),
    ("render", ["render", "{L}/run", "--camera", "0,0", "--out", "{O}/render"]),
    ("render --shots", ["render", "{T}/run", "--shots", "{L}/input.json", "--out", "{O}/render2"]),
    ("present build", ["present", "build", "{L}/spec.json"]),
    ("present init", ["present", "init", "{L}/run", "--out", "{O}/present"]),
    ("present gallery", ["present", "gallery", "{L}/study"]),
    ("present bundle", ["present", "bundle", "{L}/study", "--out", "{O}/bundle"]),
    ("view --once", ["view", "{L}/project.json", "--once", "--no-open"]),
    ("live run", ["live", "run", "{L}/project.json", "--out-dir", "{O}/live"]),
    ("import-prescription", ["import-prescription", "{L}/lens.zmx", "--out", "{O}/imported.json"]),
    ("import-prescription --catalog", ["import-prescription", "{T}/lens.zmx", "--catalog", "{L}/input.json",
                                       "--out", "{O}/imported2.json"]),
    ("export zmx", ["export", "zmx", "{L}/project.json", "--out", "{O}/lens.zmx"]),
    ("export manufacturing", ["export", "manufacturing", "{L}/project.json", "--out", "{O}/manufacturing"]),
    ("export tolerance-report", ["export", "tolerance-report", "--tolerance", "{L}/study", "--out", "{O}/tr"]),
    ("export compare", ["export", "compare", "{L}/project.json", "{L}/project.json", "--out", "{O}/compare"]),
    ("export agf", ["export", "agf", "{L}/project.json", "--out", "{O}/glass.agf"]),
    ("modulator analyze", ["modulator", "analyze", "{L}/run", "--device", "D"]),
    ("modulator place", ["modulator", "place", "{L}/project.json", "--instance-id", "D", "--profile", "generic",
                         "--out", "{O}/placed.json"]),
    ("modulator set-pattern", ["modulator", "set-pattern", "{L}/project.json", "--instance-id", "D", "--pattern",
                               "uniform", "--out", "{O}/patterned.json"]),
    ("cad inspect", ["cad", "inspect", "{L}/part.step"]),
    ("cad import", ["cad", "import", "{L}/part.step", "--out", "{O}/part.json"]),
    ("cad export", ["cad", "export", "{L}/project.json", "--lens", "L1", "--out", "{O}/cad"]),
    ("barrel generate", ["barrel", "generate", "{L}/project.json", "--lens", "L1", "--out", "{O}/housed.json"]),
    ("barrel compare", ["barrel", "compare", "{L}/project.json", "--out", "{O}/barrel.json"]),
    ("barrel check", ["barrel", "check", "{L}/project.json"]),
    ("dfx check", ["dfx", "check", "{L}/project.json"]),
    ("dfx check --profile", ["dfx", "check", "{T}/project.json", "--profile", "{L}/input.json"]),
    ("dfx geometry", ["dfx", "geometry", "{L}/project.json"]),
    ("dfx pose", ["dfx", "pose", "{L}/project.json", "--identity"]),
    ("dfx rules validate", ["dfx", "rules", "validate", "{L}/input.json"]),
    ("dfx profile validate", ["dfx", "profile", "validate", "{L}/input.json"]),
    ("jobs init", ["jobs", "init", "{T}/jobs", "--manifest", "{L}/input.json"]),
    ("jobs status", ["jobs", "status", "{L}/jobs"]),
    ("node commit", ["node", "commit", "{L}/project.json", "--workspace", "{T}/ws1"]),
    ("node commit --artifact", ["node", "commit", "{T}/project.json", "--artifact", "r={L}/input.json",
                                "--workspace", "{T}/ws2"]),
    ("node status", ["node", "status", "--workspace", "{L}"]),
    ("node verify", ["node", "verify", "--workspace", "{L}"]),
    ("requirement list", ["requirement", "list", "--workspace", "{L}"]),
    ("requirement new --statement-file", ["requirement", "new", "--name", "n", "--statement-file", "{L}/input.json",
                                          "--workspace", "{T}/ws3"]),
    ("team status", ["team", "status", "--workspace", "{L}"]),
    ("team init --brief", ["team", "init", "--workspace", "{T}/ws4", "--brief", "{L}/input.json"]),
    ("cases list", ["cases", "list", "--root", "{L}"]),
    ("skills show", ["skills", "show", "--root", "{L}"]),
    ("contrib case --refresh", ["contrib", "case", "--refresh", "{L}/study", "--dry-run"]),
    ("contrib tool", ["contrib", "tool", "{L}/helper.py", "--name", "n", "--dry-run"]),
    ("figure", ["figure", "{L}/run", "--out", "{O}/figure", "--format", "html"]),
    ("figure --layout", ["figure", "{T}/run", "--layout", "{L}/input.json", "--out", "{O}/figure2"]),
)
#: The refusals of a command that asks for a dependency this environment lacks (the unit tests run without the Engine,
#: numpy, matplotlib or the CAD backend) before it reads its inputs: that input is not checked here.
DEPENDENCY_CODES = {"ENGINE_NOT_INSTALLED", "ENGINE_UNSUPPORTED", "ENGINE_FEATURE_UNAVAILABLE", "NUMPY_MISSING",
                    "PLOT_EXTRA_MISSING", "CAD_BACKEND_MISSING"}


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

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs FIFOs")
    def test_a_fifo_given_as_a_run_is_refused_without_blocking(self):
        """kit#358: ``not_a_run`` (and ``raise_if_unreadable`` under it) opened the path to find out whether it may
        read it: a FIFO given as a run, or as the manifest.json beside a file given as one, blocked there until a
        writer came. A FIFO is not opened: its access bits tell."""
        import threading

        fifo = self.tmp / "fifo"
        os.mkfifo(fifo)
        run = self.tmp / "run"
        run.mkdir()
        os.mkfifo(run / "manifest.json")
        (run / "project.json").write_text("{}", encoding="utf-8")
        answers = {}

        def ask():
            answers["fifo"] = wc.not_a_run(fifo)
            answers["beside"] = wc.not_a_run(run / "project.json")
            answers["unreadable"] = wc._unreadable(fifo)
            answers["compare"] = invoke(compare_runs.main, [str(fifo), str(fifo)])

        worker = threading.Thread(target=ask, daemon=True)
        worker.start()
        worker.join(30)
        self.assertFalse(worker.is_alive(), "blocked on the FIFO")
        self.assertIn("is not a run directory: it holds no manifest.json", answers["fifo"])
        self.assertIn("is not a run directory: it is a file", answers["beside"])
        self.assertIsNone(answers["unreadable"])
        code, _, err = answers["compare"]
        self.assertEqual((code, refusal(err)["code"]), (wc.ERROR_EXIT, "RUN_NOT_READABLE"), err)
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0:
            fifo.chmod(0)
            self.assertEqual(wc._unreadable(fifo), fifo)  # a FIFO it may not open: READ_DENIED, without opening

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "needs POSIX permissions")
    def test_an_input_of_the_wrong_kind_is_refused_as_such_readable_or_not(self):
        """kit#358: ``cases --root R`` with a regular file ``R/cases``, and a tree whose ``.os-optics/VERSION`` is a
        folder, are refused for what they are (``BAD_ARGUMENT``, ``TREE_NOT_FOUND``) also when this process may not
        read that file or folder, as when it may: the wrong kind decides, not the access. Answered ``READ_DENIED``
        before (since kit#349)."""
        root = self.tmp / "root"
        root.mkdir()
        (root / "cases").write_text("not a folder", encoding="utf-8")
        workspace = self.tmp / "ws"
        (workspace / ".os-optics" / "VERSION").mkdir(parents=True)
        for emulated in (False, True):
            with contextlib.ExitStack() as stack:
                if emulated:  # Python 3.14's pathlib
                    for name, real in (("exists", os.path.exists), ("is_file", os.path.isfile),
                                       ("is_dir", os.path.isdir)):
                        stack.enter_context(mock.patch.object(Path, name, lambda self, _real=real, **_: _real(self)))
                for shut, main, argv, expected in (
                        (root / "cases", cases.main, ["list", "--root", str(root)], "BAD_ARGUMENT"),
                        (workspace / ".os-optics" / "VERSION", node_tool.main, ["status", "--workspace", str(workspace)],
                         "TREE_NOT_FOUND")):
                    with self.subTest(expected, emulated=emulated):
                        for mode in (0o700, 0):
                            shut.chmod(mode)
                            try:
                                code, _, err = invoke(main, argv)
                            finally:
                                shut.chmod(0o700)
                            self.assertEqual((code, refusal(err)["code"]), (wc.ERROR_EXIT, expected), (mode, err))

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

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "needs POSIX permissions")
    def test_every_command_refuses_a_closed_input(self):
        """kit#354: every command given an input inside a folder it may not look into answers ``READ_DENIED`` naming
        that folder, never ``*_NOT_FOUND``, ``*_UNREADABLE`` or an Engine failure, on Python 3.11-3.13 (where
        ``Path.exists``/``is_file``/``is_dir`` raise ``PermissionError``) and as on 3.14 (where they answer False).
        Failed before as on 3.14 for most of these (``INPUT_NOT_FOUND``, ``STUDY_NOT_PLANNED``, ``RUN_UNREADABLE``,
        ``SPEC_NOT_FOUND``, ``TEAM_NOT_FOUND``, ``PROFILE_UNKNOWN``, ...), and on 3.13 for fans, field, field-points,
        sfr, optimize, render, mtf --imaging, modulator place and set-pattern, requirement new and contrib
        (``ENGINE_RESULTS_FAILED``, ``PROJECT_UNREADABLE``, ``SPEC_INVALID``, ``INPUT_NOT_FOUND``, a traceback)."""
        self.assert_every_closed_input_refused()

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "needs POSIX permissions")
    def test_every_command_refuses_a_closed_input_where_pathlib_answers_false(self):
        with mock.patch.object(Path, "exists", lambda self, **_: os.path.exists(self)), \
                mock.patch.object(Path, "is_file", lambda self, **_: os.path.isfile(self)), \
                mock.patch.object(Path, "is_dir", lambda self, **_: os.path.isdir(self)):
            self.assert_every_closed_input_refused()

    def assert_every_closed_input_refused(self):
        project = Path(__file__).resolve().parents[1] / "cases" / "ideal-lens-focus" / "project.json"
        for folder in (self.locked / "run", self.locked / "study", self.locked / "jobs", self.tmp / "run"):
            folder.mkdir()
        for name in ("run/manifest.json", "study/summary.json", "study/study.json", "project.json", "spec.json",
                     "input.json", "input.csv", "edge.npy", "scene.png", "lens.zmx", "part.step", "helper.py"):
            (self.locked / name).write_text("{}", encoding="utf-8")
        (self.tmp / "project.json").write_bytes(project.read_bytes())
        (self.tmp / "lens.zmx").write_text("VERS 1\n", encoding="utf-8")
        (self.tmp / "run" / "manifest.json").write_text("{}", encoding="utf-8")
        values = {"L": self.locked.as_posix(), "T": self.tmp.as_posix(), "O": (self.tmp / "out").as_posix()}
        for label, argv in CLOSED_INPUTS:
            with self.subTest(label):
                self.locked.chmod(0)
                try:
                    code, stdout, err = self.invoke_cli([arg.format(**values) for arg in argv])
                finally:
                    self.locked.chmod(0o700)
                error = (stdout or {}).get("error") if stdout else refusal(err)  # contrib answers on stdout
                if error["code"] in DEPENDENCY_CODES:
                    self.skipTest(f"{label} asks for its dependency first: {error['code']}")
                self.assertEqual((code, error["code"]), (wc.ERROR_EXIT, "READ_DENIED"), err or stdout)
                self.assertIn(f"may not read {self.locked.as_posix()}", error["message"])

    @staticmethod
    def invoke_cli(argv):
        try:
            return invoke(cli.main, argv)
        except SystemExit as exc:  # a command that exits instead of returning its code
            return exc.code, None, ""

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
