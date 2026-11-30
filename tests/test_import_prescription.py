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
        from os_optics.local import json_api, load_project, run_optical_project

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


class StubProject:
    """What the tool reads from the Engine's reader: the Project document's native payload."""

    def payload(self):
        return {"schema": "opensci.project", "project_schema_version": "2.0", "components": []}


class DirectoryImportTests(unittest.TestCase):
    """A directory of sources: one Project per source, an index table and a report, refused sources included."""

    def setUp(self):
        self.temp = self.enterContext(TempDir())
        self.sources = self.temp / "designs"
        self.sources.mkdir()
        for name in ("alpha.zmx", "beta.seq", "gamma.len", "notes.txt", "index.csv"):
            (self.sources / name).write_text("x", encoding="utf-8")
        self.out = self.temp / "projects"

    def refusing(self, source, materials, report=None):
        if Path(source).name == "beta.seq":
            raise tool.wc.WorkflowError("GLASS_UNKNOWN", "the glass is not in the catalog", source=str(source),
                                        problems=[{"code": "GLASS_UNKNOWN", "message": "SF6"}])
        return StubProject()

    def call(self, *args):
        return invoke(cli.main, [COMMAND, str(self.sources), *map(str, args)])

    def report(self):
        return json.loads((self.out / tool.REPORT_NAME).read_text(encoding="utf-8"))

    def test_every_source_becomes_a_project_and_the_index_lists_the_imported_ones(self):
        with patch.object(tool, "_import_project", side_effect=self.refusing) as read:
            code, reply, err = self.call("--out", self.out)
        self.assertEqual((code, err), (2, ""))
        self.assertEqual(reply["status"], "INCOMPLETE")
        self.assertEqual(reply["counts"], {"sources": 3, "imported": 2, "refused": 1})
        self.assertEqual(reply["refusal_codes"], {"GLASS_UNKNOWN": 1})
        self.assertEqual(reply["refused"], {"shown": [{"source": "beta.seq", "code": "GLASS_UNKNOWN"}],
                                           "omitted": 0, "total": 1})
        self.assertEqual(sorted(path.name for path in self.out.iterdir()),
                         ["alpha.project.json", "gamma.project.json", tool.INDEX_NAME, tool.REPORT_NAME])
        # the index is the join between a source and the Project it became: the refused source is in the report only
        self.assertEqual((self.out / tool.INDEX_NAME).read_text(encoding="utf-8"),
                         "source,project,warnings\nalpha.zmx,alpha.project.json,\ngamma.len,gamma.project.json,\n")
        report = self.report()
        self.assertEqual((report["schema"], report["counts"]), (tool.REPORT_SCHEMA, reply["counts"]))
        self.assertEqual([row["status"] for row in report["sources"]], ["IMPORTED", "REFUSED", "IMPORTED"])
        self.assertEqual(report["sources"][0]["project"], "alpha.project.json")
        self.assertEqual(report["sources"][1]["error"]["problems"], [{"code": "GLASS_UNKNOWN", "message": "SF6"}])
        self.assertEqual(report["formats"], {".zmx": 1, ".seq": 1, ".len": 1})
        self.assertEqual([Path(call.args[0]).name for call in read.call_args_list], ["alpha.zmx", "beta.seq", "gamma.len"])

    def test_a_source_read_with_warnings_is_imported_and_says_what_it_was(self):
        """A warning is the visible half of an import: the Project exists, and the report says what was read differently."""

        def reading(source, materials, report=None):
            self.assertIsNotNone(report, "the reader's report is what a batch review needs")
            report.update({"warnings": [{"code": "GLASS_SUBSTITUTED", "message": "KF3 -> CDGM_F3"},
                                        {"code": "APERTURE_VIGNETTING", "message": "83.2%"},
                                        {"code": "GLASS_SUBSTITUTED", "message": "KF3 -> CDGM_F3"}]})
            return StubProject()

        with patch.object(tool, "_import_project", side_effect=reading):
            code, reply, err = self.call("--out", self.out)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(reply["warning_codes"], {"APERTURE_VIGNETTING": 3, "GLASS_SUBSTITUTED": 3})
        report = self.report()
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(report["sources"][0]["warnings"], ["APERTURE_VIGNETTING", "GLASS_SUBSTITUTED"])
        self.assertEqual(report["warning_codes"], reply["warning_codes"])
        # the index a reviewer opens first says which Projects need a look, without opening the report
        self.assertEqual((self.out / tool.INDEX_NAME).read_text(encoding="utf-8").splitlines()[1],
                         "alpha.zmx,alpha.project.json,APERTURE_VIGNETTING;GLASS_SUBSTITUTED")

    def test_the_catalog_is_loaded_once_for_the_whole_batch(self):
        catalog = self.temp / "glasses.json"
        catalog.write_text("{}", encoding="utf-8")
        with patch.object(tool, "_materials", return_value="MATERIALS") as materials, \
                patch.object(tool, "_import_project", return_value=StubProject()) as read:
            code, reply, err = self.call("--out", self.out, "--catalog", catalog)
        self.assertEqual((code, err), (0, ""))
        materials.assert_called_once_with(catalog)
        self.assertEqual({call.args[1] for call in read.call_args_list}, {"MATERIALS"})

    def test_default_output_directory_and_a_clean_batch(self):
        (self.sources / "beta.seq").unlink()
        with patch.object(tool, "_import_project", return_value=StubProject()):
            code, reply, err = invoke(cli.main, [COMMAND, str(self.sources)])
        out = self.sources.with_name("designs-projects")
        self.assertEqual((code, err, reply["status"]), (0, "", "IMPORTED"))
        self.assertEqual(reply["counts"], {"sources": 2, "imported": 2, "refused": 0})
        self.assertEqual(Path(reply["index"]), out / tool.INDEX_NAME)
        self.assertEqual(reply["next_command"], ["os-optics", "project", "check", str(out / "alpha.project.json")])
        self.assertEqual(sorted(path.name for path in out.iterdir()),
                         ["alpha.project.json", "gamma.project.json", tool.INDEX_NAME, tool.REPORT_NAME])

    def test_two_sources_that_would_share_a_project_name(self):
        (self.sources / "alpha.seq").write_text("x", encoding="utf-8")
        with patch.object(tool, "_import_project", return_value=StubProject()):
            code, reply, err = self.call("--out", self.out)
        self.assertEqual((code, err, reply["counts"]["imported"]), (2, "", 3))
        clash = [row for row in self.report()["sources"] if row["status"] == "REFUSED"]
        self.assertEqual([(row["source"], row["error"]["code"]) for row in clash], [("alpha.zmx", "TARGET_NAME_CLASH")])
        self.assertEqual(reply["refusal_codes"], {"TARGET_NAME_CLASH": 1})  # no problems: the refusal's own code
        self.assertIn("alpha.seq", clash[0]["error"]["message"])

    def test_source_directory_rules(self):
        with patch.object(tool, "_import_project", return_value=StubProject()):
            empty = self.temp / "empty"
            empty.mkdir()
            code, reply, err = invoke(cli.main, [COMMAND, str(empty)])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "NO_SOURCES"))
            code, reply, err = self.call("--out", self.sources)
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "OUTPUT_IS_INPUT"))
            code, reply, err = invoke(cli.main, [COMMAND, str(self.temp / "no-such-directory")])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "INPUT_NOT_FOUND"))
        self.assertEqual((self.sources / "alpha.zmx").read_text(encoding="utf-8"), "x")

    def test_output_directory_rules(self):
        with patch.object(tool, "_import_project", return_value=StubProject()):
            self.out.mkdir()
            (self.out / "stale.project.json").write_text("{}", encoding="utf-8")
            (self.out / "mine.txt").write_text("mine", encoding="utf-8")
            code, reply, err = self.call("--out", self.out)
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "OUTPUT_EXISTS"))
            self.assertEqual(sorted(path.name for path in self.out.iterdir()), ["mine.txt", "stale.project.json"])
            code, reply, err = self.call("--out", self.out, "--overwrite")
            self.assertEqual((code, err), (0, ""))
        self.assertFalse((self.out / "stale.project.json").exists())
        self.assertEqual((self.out / "mine.txt").read_text(encoding="utf-8"), "mine")

    def test_an_unreadable_catalog_refuses_the_batch_before_any_work(self):
        code, reply, err = self.call("--out", self.out, "--catalog", self.temp / "missing.json")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "INPUT_NOT_FOUND"))
        self.assertFalse(self.out.exists())

    def test_help_states_the_directory_form(self):
        done = run_blocked(["os_optics"], COMMAND, "--help")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("directory", done.stdout)
        for text in (".zmx", "--out", "--catalog", "--overwrite"):
            self.assertIn(text, done.stdout)

    @requires_engine
    def test_a_real_directory_imports_every_file_and_the_projects_check(self):
        from os_optics.local import json_api

        for name in ("alpha.zmx", "gamma.len"):
            (self.sources / name).unlink()
        for name in ("alpha.seq", "beta.seq", "gamma.seq"):
            (self.sources / name).write_text(SINGLET, encoding="utf-8")
        code, reply, err = self.call("--out", self.out)
        self.assertEqual((code, err), (0, ""), err)
        self.assertEqual(reply["counts"]["imported"], 3)
        # a source read exactly as written leaves the warnings cell empty
        self.assertEqual((self.out / tool.INDEX_NAME).read_text(encoding="utf-8"),
                         "source,project,warnings\nalpha.seq,alpha.project.json,\nbeta.seq,beta.project.json,\n"
                         "gamma.seq,gamma.project.json,\n")
        for name in ("alpha", "beta", "gamma"):
            project = json.loads((self.out / f"{name}.project.json").read_text(encoding="utf-8"))
            check = json_api.check_project(project)
            self.assertTrue(check["ok"], check)
