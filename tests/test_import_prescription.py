"""The Kit prescription entry point, output guarantees and downstream native Project workflow."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from os_optics_kit import cli, import_prescription as tool
from tests.test_cli import run_blocked
from tests.workflow_fixtures import TempDir, invoke, requires_engine

COMMAND = "import-prescription"
SINGLET = """RDM
DIM M
EPD 2
WL 550
PRV
  PWL 400 700
  'DEMO' 1.5 1.5
END
SO 0 INF
S 20 3 'DEMO'
STO
CIR 2
S -20 18
CIR 2
SI 0 0
GO
"""


class PrescriptionCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TempDir())
        self.source = self.temp / "my singlet.seq"
        self.source.write_text(SINGLET, encoding="utf-8")
        self.output = self.source.with_suffix(".project.json")

    def call(self, *args):
        return invoke(cli.main, [COMMAND, str(self.source), *map(str, args)])

    def test_help_without_engine(self):
        done = run_blocked(["os_optics"], COMMAND, "--help")
        self.assertEqual(done.returncode, 0, done.stderr)
        for text in (".zmx", ".seq", ".len", "--out", "--catalog", "--overwrite"):
            self.assertIn(text, done.stdout)

    def test_default_path_and_native_payload(self):
        payload = {"schema": "opensci.project", "project_schema_version": "2.0", "components": []}
        with patch.object(tool, "_read_project") as read:
            read.return_value.payload.return_value = payload
            code, reply, err = self.call()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(self.output.read_text(encoding="utf-8")), payload)
        self.assertEqual(reply["status"], "IMPORTED")
        self.assertEqual(Path(reply["project"]), self.output)
        self.assertEqual(reply["next_command"], ["os-optics", "project", "check", str(self.output)])
        read.assert_called_once_with(self.source, None)

    def test_output_protection_and_overwrite(self):
        output = self.temp / "model dir" / "model.json"
        output.parent.mkdir()
        output.write_text("original", encoding="utf-8")
        with patch.object(tool, "_read_project") as read:
            read.return_value.payload.return_value = {"components": []}
            code, reply, err = self.call("--out", output)
            self.assertEqual((code, reply, json.loads(err)["error"]["code"]), (4, None, "OUTPUT_EXISTS"))
            self.assertEqual(output.read_text(), "original")
            code, reply, err = self.call("--out", output, "--overwrite")
            self.assertEqual((code, err, Path(reply["project"])), (0, "", output))
            self.assertEqual(json.loads(output.read_text()), {"components": []})
        self.assertEqual(list(output.parent.iterdir()), [output])
        self.assertEqual(self.source.read_text(), SINGLET)

    def test_two_simultaneous_creators_only_one_succeeds(self):
        def publish(i):
            try:
                tool._save_project(self.output, str(i), overwrite=False)
                return i
            except tool.wc.WorkflowError as exc:
                self.assertEqual(exc.code, "OUTPUT_EXISTS")
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [i for i in pool.map(publish, range(2)) if i is not None]
        self.assertEqual(winners, [int(self.output.read_text())])
        self.assertEqual(set(self.temp.iterdir()), {self.source, self.output})

    def test_refuses_to_replace_any_input_even_by_alias(self):
        catalog = self.temp / "catalog.json"
        catalog.write_text("{}", encoding="utf-8")
        alias = self.temp / "alias.json"
        os.link(self.source, alias)
        for output in (alias, self.source, catalog):
            code, reply, err = self.call("--catalog", catalog, "--out", output, "--overwrite")
            self.assertEqual((code, reply, json.loads(err)["error"]["code"]), (4, None, "OUTPUT_IS_INPUT"))
        self.assertEqual(self.source.read_text(), SINGLET)
        self.assertEqual(catalog.read_text(), "{}")

    def test_absent_feature_has_actionable_error(self):
        engine = ModuleType("os_optics")
        engine.prescription = ModuleType("os_optics.prescription")
        with patch.dict(sys.modules, {"os_optics": engine}):
            code, reply, err = self.call()
        error = json.loads(err)["error"]
        self.assertEqual((code, reply, error["code"]), (4, None, "ENGINE_UNSUPPORTED"))
        self.assertIn("read_prescription_project", error["message"])
        self.assertFalse(self.output.exists())

    @requires_engine
    def test_material_catalog_is_loaded_by_the_engine(self):
        from os_optics import prescription
        from os_optics import local

        catalog = self.temp / "old-glasses.json"
        catalog.write_text("{}", encoding="utf-8")
        with patch.object(local, "load_public_catalog") as load, \
                patch.object(prescription, "read_prescription_project", create=True) as read:
            read.return_value.payload.return_value = {"components": []}
            code, reply, err = self.call("--catalog", catalog)
        self.assertEqual((code, err), (0, ""))
        load.assert_called_once_with(catalog)
        read.assert_called_once_with(self.source, catalog=load.return_value)

    @requires_engine
    def test_engine_problems_preserve_locations_and_existing_output(self):
        from os_optics import prescription
        from os_optics.prescription.errors import PrescriptionErrorCode, PrescriptionProblem, SourceLocation

        problem = PrescriptionProblem(PrescriptionErrorCode.GLASS_UNKNOWN, "unknown material", SourceLocation(row=3))
        refusal = prescription.PrescriptionImportError([problem])
        self.output.write_text("original", encoding="utf-8")
        with patch.object(prescription, "read_prescription_project", Mock(side_effect=refusal), create=True):
            code, reply, err = self.call("--overwrite")
        error = json.loads(err)["error"]
        self.assertEqual((code, reply, error["code"]), (4, None, "PRESCRIPTION_IMPORT_INVALID"))
        self.assertEqual(error["problems"], [problem.as_dict()])
        self.assertEqual(self.output.read_text(), "original")

    @requires_engine
    def test_saved_project_can_be_checked_described_and_traced(self):
        from os_optics import prescription
        from os_optics.local import json_api, load_project, run_optical_project

        if not hasattr(prescription, "read_prescription_project"):
            self.skipTest("installed Engine predates sequential prescription file import")
        code, reply, err = self.call()
        self.assertEqual((code, err), (0, ""))
        project = load_project(self.output)
        self.assertTrue(project.optical_models)
        check = json_api.check_project(project.payload())
        self.assertTrue(check["ok"], check)
        code, description, err = invoke(cli.main, ["edit", reply["project"], "--describe"])
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(description["objects"])
        run = self.temp / "run"
        run_optical_project(project, output_dir=run)
        code, summary, err = invoke(cli.main, ["summary", str(run)])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(summary["outcome"]["execution"]["outcome"], "COMPLETED")
        self.assertTrue(summary["integrity"]["consistent"])
        self.assertTrue(summary["observations"])
