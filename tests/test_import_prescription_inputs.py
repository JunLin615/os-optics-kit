"""Opt-in Engine reports and explicitly pinned material inputs of import-prescription."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from os_optics_kit import import_prescription as tool
from tests.test_import_prescription import SINGLET
from tests.workflow_fixtures import TempDir, invoke, requires_engine

# A made-up power series n^2 = 2.22 + .01 / wavelength_um^2.
AGF = b"NM PROBE 1 0 1.499655 78.5434\nCD 2.22 0 .01 0 0 0\nLD .4 .8\n"
ZMX = """MODE SEQ
UNIT MM
FLOA
GCAT SMALL
WAVM 1 0.546 1
SURF 0
 DISZ INFINITY
SURF 1
 STOP
 CURV .05
 DISZ 2
 DIAM 2 1
 GLAS PROBE 0 0
SURF 2
 CURV -.05
 DISZ 18
 DIAM 2 1
SURF 3
 DISZ 0
"""


class MaterialInputs(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(TempDir())
        self.source = self.root / "part.zmx"
        self.source.write_text(ZMX, encoding="utf-8")
        self.map = self.root / "materials.json"
        self.agf = self.root / "small.agf"
        self.agf.write_bytes(AGF)
        self.spec = {"catalog_version": "2025-01-01.1", "materials": {"GLASS-A": "SMALL:PROBE"},
                     "sources": {"SMALL": {"path": self.agf.name, "sha256": hashlib.sha256(AGF).hexdigest()}}}
        self.map.write_text(json.dumps(self.spec), encoding="utf-8")
        self.out = self.root / "projects"

    def call(self, *args):
        return invoke(tool.main, list(map(str, args)))

    def error(self, expected, *args):
        code, reply, err = self.call(*args)
        self.assertEqual((code, reply), (4, None), err)
        error = json.loads(err)["error"]
        self.assertEqual(error["code"], expected, error)
        return error

    def test_unsupported_request_never_empties_a_batch_destination(self):
        self.out.mkdir()
        previous = self.out / "old.project.json"
        previous.write_bytes(b"keep")

        def old_reader(path, *, catalog=None):
            self.fail("a requested Engine option must not be dropped")

        with patch.object(tool, "_reader", return_value=(SimpleNamespace(), old_reader)):
            for option in (["--require-full-rims"], ["--unknown-glass", "refuse"], ["--agf-map", self.map]):
                self.error("ENGINE_UNSUPPORTED", self.root, "--out", self.out, "--overwrite", *option)
        self.assertEqual(previous.read_bytes(), b"keep")

    def test_no_implicit_fallback_with_agf(self):
        self.error("OPTIONS_INVALID", self.source, "--agf-map", self.map, "--unknown-glass", "substitute")
        self.error("OPTIONS_INVALID", self.source, "--agf-map", self.map, "--unknown-glass", "substitute_any_maker")

    def test_bad_agf_map_stops_before_any_source_or_output_changes(self):
        def reader(path, *, catalog=None, unknown_glass="substitute", report=None):
            self.fail("do not import from a malformed map")

        engine = SimpleNamespace(PrescriptionImportError=RuntimeError, AgfSource=None, read_agf_catalog=None)
        self.out.mkdir()
        previous = self.out / "old.project.json"
        previous.write_bytes(b"keep")
        with patch.object(tool, "_reader", return_value=(engine, reader)):
            for entry in ({"path": self.agf.name}, {"path": "../other.agf", "sha256": "untrusted"},
                          {"path": self.agf.name, "sha256": 0}):
                self.spec["sources"]["SMALL"] = entry
                self.map.write_text(json.dumps(self.spec), encoding="utf-8")
                self.error("CATALOG_INVALID", self.root, "--agf-map", self.map, "--out", self.out, "--overwrite")
        self.assertEqual(previous.read_bytes(), b"keep")

    def test_each_state_has_its_own_identity_and_batch_keeps_reader_diagnostics(self):
        class FakeError(Exception):
            def as_dict(self):
                return {"problems": [{"code": "PROJECT_INVALID"}]}

        def identity(project, *, configuration_id):
            if configuration_id == "second":
                raise FakeError()
            return {"configuration_id": configuration_id, "prescription_hash": "one", "project_hash": "both"}

        def reader(path, *, catalog=None, report=None, require_full_rims=False):
            self.assertTrue(require_full_rims)
            report["warnings"] = [{"code": "NOTE", "location": {"row": 8}}]
            return SimpleNamespace(configurations=[SimpleNamespace(configuration_id=k) for k in ("first", "second")],
                                   payload=lambda: {}, content_hash=lambda: "both")

        engine = SimpleNamespace(PrescriptionImportError=FakeError, prescription_identity=identity)
        with patch.object(tool, "_reader", return_value=(engine, reader)):
            code, reply, err = self.call(self.root, "--out", self.out, "--require-full-rims")
        self.assertEqual((code, err), (0, ""))
        row = json.loads(Path(reply["report"]).read_bytes())["sources"][0]
        self.assertEqual(row["warnings"], ["NOTE"])
        self.assertEqual(row["audit"]["reader"]["warnings"][0]["location"], {"row": 8})
        first, second = row["audit"]["identities"]
        self.assertEqual(first["prescription_hash"], "one")
        self.assertIsNone(second["prescription_hash"])
        self.assertEqual(second["problems"][0]["code"], "PROJECT_INVALID")

    @requires_engine
    def test_audit_on_supported_reader(self):
        from os_optics import prescription
        from os_optics.local import load_project

        source = self.source.with_suffix(".seq")
        source.write_text(SINGLET, encoding="utf-8")
        code, reply, err = self.call(source, "--audit")
        self.assertEqual(code, 0, err)
        project = load_project(reply["project"])
        audit = reply["audit"]
        self.assertEqual(audit["project_hash"], project.content_hash())
        if tool._reader_reports_warnings():
            self.assertTrue(audit["reader"]["members"])
        else:
            self.assertIsNone(audit["reader"])
        if hasattr(prescription, "prescription_identity"):
            self.assertEqual(audit["identities"], [prescription.prescription_identity(project)])
        else:
            self.assertIsNone(audit["identities"][0]["prescription_hash"])

    @requires_engine
    def test_agf_is_pinned_and_inputs_are_not_overwritten(self):
        from os_optics import prescription

        args = ["--agf-map", self.map]
        if not hasattr(prescription, "read_agf_catalog"):
            self.error("ENGINE_UNSUPPORTED", self.source, *args)
            return
        self.error("OUTPUT_IS_INPUT", self.source, *args, "--out", self.agf, "--overwrite")
        self.assertEqual(self.agf.read_bytes(), AGF)
        code, reply, err = self.call(self.source, *args)
        self.assertEqual(code, 0, err)
        reader = reply["audit"]["reader"]
        self.assertEqual(reader["catalog_version"], self.spec["catalog_version"])
        glass, = reader["glasses"]
        self.assertEqual(glass["material_id"], "GLASS-A")
        self.assertEqual(glass["source_sha256"], hashlib.sha256(AGF).hexdigest())
        self.assertEqual(glass["formula"], 1)
        self.agf.write_bytes(AGF + b"\n")
        error = self.error("CATALOG_INVALID", self.root, *args, "--out", self.out)
        self.assertEqual(error["problems"][0]["code"], "MATERIAL_INVALID")
        self.assertFalse(self.out.exists())

    @requires_engine
    def test_unmapped_glass_and_explicit_substitution(self):
        from os_optics import prescription

        if not hasattr(prescription, "read_agf_catalog"):
            self.skipTest("needs read_agf_catalog")
        self.source.write_text(ZMX.replace("GLAS PROBE", "GLAS OTHER"), encoding="utf-8")
        args = [self.source, "--agf-map", self.map]
        error = self.error("PRESCRIPTION_IMPORT_INVALID", *args)
        self.assertIn("GLASS_UNKNOWN", [p["code"] for p in error["problems"]])
        self.spec["substitutions"] = {"OTHER": "GLASS-A"}
        self.map.write_text(json.dumps(self.spec), encoding="utf-8")
        code, reply, err = self.call(*args)
        self.assertEqual(code, 0, err)
        glass, = reply["audit"]["reader"]["glasses"]
        self.assertEqual((glass["substituted_for"], glass["material_id"]), ("OTHER", "GLASS-A"))
