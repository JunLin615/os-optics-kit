"""kit#212: the commands that write results and figures refuse an output folder this process may not write with
``WRITE_DENIED`` (the system's own words kept, "reading works as usual"), as the tree commands do, instead of a bare
``PermissionError``; a ``PermissionError`` on a path the process cannot read (a folder named as an input file) is not
a refused write.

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

from os_optics_kit import analyze_measurements, field_aberrations, plot_results, render_views, sfr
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
            self.assertIsNone(wc.denied_output(denied(readable)))  # an input this process may not read
        with self.assertRaises(PermissionError):
            wc.refuse_denied_output(lambda: (_ for _ in ()).throw(denied(self.tmp)))
        with self.assertRaises(wc.WorkflowError):
            wc.refuse_denied_output(lambda: (_ for _ in ()).throw(denied(self.tmp / "new")))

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


if __name__ == "__main__":
    unittest.main()
