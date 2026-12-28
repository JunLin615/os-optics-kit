"""CLI selection, audit and output safety for spherical generative_optical_design JSON."""

import json
import unittest
from unittest.mock import patch

from os_optics_kit import import_prescription as tool
from tests.workflow_fixtures import ROOT, TempDir, invoke, requires_engine


EXAMPLE = ROOT / "tests/fixtures/generative_optical_design/07_90mm_f1.8_6el.json"
FORMAT = ("--format", "generative-optical-design")


class GenerativeImportTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(TempDir())
        self.output = self.root / "lens.project.json"

    def call(self, source, *args):
        return invoke(tool.main, [str(source), "--out", str(self.output), "--overwrite", *args])

    def test_requires_explicit_single_file_format_and_inline_materials(self):
        source = self.root / "lens.json"
        source.write_bytes(b"{}")
        conventional = source.with_suffix(".seq")
        conventional.touch()
        self.output.write_bytes(b"previous project")
        for path, flags in (
            (source, ()), (source, ("--scale", "1")), (source, ("--rx-focus", "inf", "--stop-radius-mm", "2")),
            (conventional, FORMAT), (conventional, ("--scale", "2")), (self.root, FORMAT),
            (self.root, ("--stop-radius-mm", "1")), (source, (*FORMAT, "--rx-focus", "inf")),
            (source, (*FORMAT, "--unknown-glass", "refuse")), (source, (*FORMAT, "--catalog", str(source))),
            (source, (*FORMAT, "--agf-map", str(source))),
        ):
            with self.subTest(source=path, flags=flags):
                code, reply, err = self.call(path, *flags)
                self.assertEqual((code, reply), (4, None), err)
                self.assertEqual(json.loads(err)["error"]["code"], "OPTIONS_INVALID", err)
                self.assertEqual(self.output.read_bytes(), b"previous project")

    def test_scale_and_stop_must_be_positive_and_finite(self):
        for flag in ("--scale", "--stop-radius-mm"):
            for value in ("0", "-1", "inf", "nan"):
                with self.subTest(flag=flag, value=value):
                    code, reply, err = self.call(EXAMPLE, *FORMAT, flag, value)
                    self.assertEqual((code, reply), (4, None), err)
                    error = json.loads(err)["error"]
                    self.assertEqual(error["code"], "OPTIONS_INVALID", err)
                    self.assertIn(flag, error["message"])
                    self.assertFalse(self.output.exists())

    @requires_engine
    def test_invalid_camera_does_not_replace_a_project(self):
        source = self.root / "lens.json"
        source.write_bytes(b"{}")
        self.output.write_bytes(b"previous project")
        code, reply, err = self.call(source, *FORMAT)
        self.assertEqual((code, reply), (4, None), err)
        self.assertEqual(json.loads(err)["error"]["code"], "GENERATIVE_INVALID")
        self.assertEqual(self.output.read_bytes(), b"previous project")

    @requires_engine
    def test_native_check_failure_does_not_replace_a_project(self):
        self.output.write_bytes(b"previous project")
        problems = [{"code": "SURFACES_INTERSECT", "message": "Invalid solid"}]
        with patch.object(tool.wc, "check", return_value={"ok": False, "error": {"problems": problems}}):
            code, reply, err = self.call(EXAMPLE, *FORMAT)
        self.assertEqual((code, reply), (4, None), err)
        self.assertEqual(json.loads(err)["error"]["problems"], problems)
        self.assertEqual(self.output.read_bytes(), b"previous project")

    @requires_engine
    def test_report_identifies_saved_project_and_documents_scale_and_stop(self):
        from os_optics.local import load_project

        for flags, scale, method in (
            ((), 1.0, "paraxial_estimate"),
            (("--scale", "0.99999807828207", "--stop-radius-mm", "15.02671575"), 0.99999807828207, "override"),
        ):
            with self.subTest(flags=flags):
                code, reply, err = self.call(EXAMPLE, *FORMAT, *flags)
                self.assertEqual((code, err), (0, ""), err)
                self.assertEqual(reply["status"], "IMPORTED")
                project = load_project(reply["project"])
                audit = reply["audit"]
                self.assertEqual(audit["project_hash"], project.content_hash())
                reader = audit["reader"]
                warnings = {warning["code"] for warning in reader["warnings"]}
                self.assertIn("CLEAR_APERTURE_PRECISION", warnings)
                self.assertEqual("STOP_RADIUS_ESTIMATED" in warnings, method == "paraxial_estimate")
                record = reader["generative"]
                self.assertEqual(record["source"]["sequence"][0]["radius_front"], "62.2946")
                self.assertEqual(record["source"]["back_focus"], "25.0159")
                self.assertEqual(record["materials"][2]["glass"], "SF6")
                self.assertEqual(record["apertures"]["source"], "clear_semi_diam_mm")
                self.assertEqual(len(record["apertures"]["surfaces"]), 10)
                self.assertEqual(record["scale"], scale)
                self.assertEqual(record["stop"]["method"], method)
                self.assertAlmostEqual(record["stop"]["z_mm"], 46.9253 * scale)
                if method == "override":
                    self.assertAlmostEqual(record["stop"]["radius_mm"], 15.02671575 * scale)
                else:
                    self.assertAlmostEqual(record["stop"]["radius_mm"], 14.119229561)
                self.assertAlmostEqual(record["focus"]["efl_mm"], 90.000172955 * scale, delta=1e-5)
                self.assertAlmostEqual(record["focus"]["bfl_mm"], 25.015936075 * scale, delta=1e-5)
