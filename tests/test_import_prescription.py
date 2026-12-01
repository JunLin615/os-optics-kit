"""The Kit prescription entry point, output guarantees and downstream native Project workflow."""

from concurrent.futures import ThreadPoolExecutor
import errno
import inspect
import json
import os
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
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

    @unittest.skipIf(os.name == "nt", "Windows publishes by rename, which has no hard-link requirement")
    def test_a_file_system_without_hard_links_still_never_replaces(self):
        """FAT, exFAT and some network shares refuse os.link: the name is claimed exclusively instead."""
        refused = OSError(errno.EPERM, "Operation not permitted")
        with patch.object(tool.os, "link", side_effect=refused):
            tool._save_project(self.output, "first", overwrite=False)
            with self.assertRaises(tool.wc.WorkflowError) as caught:
                tool._save_project(self.output, "second", overwrite=False)
        self.assertEqual(caught.exception.code, "OUTPUT_EXISTS")
        self.assertEqual(self.output.read_text(encoding="utf-8"), "first")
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

    def __init__(self, source=None):
        self.source = None if source is None else Path(source).name

    def payload(self):
        return {"schema": "opensci.project", "project_schema_version": "2.0", "components": [],
                **({} if self.source is None else {"name": self.source})}


def case_insensitive_name(directory, name):
    """The entry of ``directory`` that a case-insensitive file system would open for ``name``, if any."""
    folded = name.casefold()
    return next((entry for entry in Path(directory).iterdir() if entry.name.casefold() == folded), None)


def case_insensitive(path):
    """Whether the file system holding the directory ``path`` treats names that differ only in case as one name."""
    probe = Path(path) / "Case-Probe"
    probe.write_text("", encoding="utf-8")
    try:
        return (Path(path) / "case-probe").exists()
    finally:
        probe.unlink()


class SimulatedCaseInsensitiveDestination:
    """The two places where the import asks the destination file system about a name, answered as NTFS or a default
    APFS volume would: publication refuses a name another case of which exists, and a name opens that entry."""

    def __init__(self):
        self.publish, self.file_id = tool._publish_new, tool._file_id

    def _publish_new(self, staged, output):
        if case_insensitive_name(output.parent, output.name) is not None:
            raise FileExistsError(errno.EEXIST, "File exists", str(output))
        self.publish(staged, output)

    def _file_id(self, path):
        entry = case_insensitive_name(path.parent, path.name)
        return None if entry is None else self.file_id(entry)

    def __enter__(self):
        self.patches = [patch.object(tool, "_publish_new", self._publish_new),
                        patch.object(tool, "_file_id", self._file_id)]
        for item in self.patches:
            item.start()
        return self

    def __exit__(self, *exc):
        for item in self.patches:
            item.stop()


class DirectoryImportTests(unittest.TestCase):
    """A directory of sources: one Project per source, an index table and a report, refused sources included."""

    def setUp(self):
        self.temp = self.enterContext(TempDir())
        self.sources = self.temp / "designs"
        self.sources.mkdir()
        for name in ("alpha.zmx", "beta.seq", "gamma.len", "notes.txt", "index.csv"):
            (self.sources / name).write_text("x", encoding="utf-8")
        self.out = self.temp / "projects"
        # The tests that do not choose a reader use one that reports its warnings, whichever Engine is installed.
        self.reports_warnings = patch.object(tool, "_reader_reports_warnings", return_value=True)
        self.reports_warnings.start()
        self.addCleanup(self.reports_warnings.stop)

    def case_only_sources(self):
        """The owner's reproduction: two sources whose stems differ only in case (Demo.seq is read first)."""
        for path in list(self.sources.iterdir()):
            path.unlink()
        for name in ("demo.zmx", "Demo.seq"):
            (self.sources / name).write_text("x", encoding="utf-8")

    def assert_case_only_clash(self, code, reply, err):
        self.assertEqual((code, err, reply["status"]), (2, "", "INCOMPLETE"))
        self.assertEqual(reply["counts"], {"sources": 2, "imported": 1, "refused": 1})
        self.assertEqual(reply["refusal_codes"], {"TARGET_NAME_CLASH": 1})
        self.assertEqual(reply["refused"]["shown"], [{"source": "demo.zmx", "code": "TARGET_NAME_CLASH"}])
        self.assertEqual(reply["next_command"], ["os-optics", "project", "check", str(self.out / "Demo.project.json")])
        # one real Project, the first one published, with its own contents
        self.assertEqual(sorted(path.name for path in self.out.iterdir()),
                         ["Demo.project.json", tool.INDEX_NAME, tool.REPORT_NAME])
        self.assertEqual(json.loads((self.out / "Demo.project.json").read_text(encoding="utf-8"))["name"], "Demo.seq")
        self.assertEqual((self.out / tool.INDEX_NAME).read_text(encoding="utf-8"),
                         "source,project,warnings\nDemo.seq,Demo.project.json,\n")
        report = self.report()
        self.assertEqual(report["counts"], reply["counts"])
        self.assertEqual([(row["source"], row["status"]) for row in report["sources"]],
                         [("Demo.seq", "IMPORTED"), ("demo.zmx", "REFUSED")])
        self.assertEqual(report["sources"][0]["project"], "Demo.project.json")
        error = report["sources"][1]["error"]
        self.assertEqual(error["code"], "TARGET_NAME_CLASH")
        self.assertIn("Demo.seq", error["message"])
        self.assertNotIn("project", report["sources"][1])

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
        self.assertEqual((report["schema_version"], report["warnings_available"]), (3, True))
        self.assertTrue(reply["warnings_available"])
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

    def test_case_only_stems_on_a_case_insensitive_destination(self):
        """Demo.seq and demo.zmx become one Project name on Windows: the second is refused, the first is kept."""
        self.case_only_sources()
        with SimulatedCaseInsensitiveDestination(), \
                patch.object(tool, "_import_project", side_effect=lambda source, *_: StubProject(source)) as read:
            code, reply, err = self.call("--out", self.out)
        self.assert_case_only_clash(code, reply, err)
        # the clash is known before the second source is read
        self.assertEqual([Path(call.args[0]).name for call in read.call_args_list], ["Demo.seq"])

    def test_case_only_stems_clash_when_publication_finds_the_name_taken(self):
        """The publication itself is the authority: a name taken between the check and the write is not replaced."""
        self.case_only_sources()
        taken, checks = tool._taken, []

        def checked_too_early(target, published, claimed):
            checks.append(target.name)
            return None if len(checks) <= 2 else taken(target, published, claimed)  # both run before a publication

        with SimulatedCaseInsensitiveDestination(), \
                patch.object(tool, "_import_project", side_effect=lambda source, *_: StubProject(source)), \
                patch.object(tool, "_taken", side_effect=checked_too_early):
            code, reply, err = self.call("--out", self.out)
        self.assert_case_only_clash(code, reply, err)
        self.assertEqual(checks, ["Demo.project.json", "demo.project.json", "demo.project.json"])

    def test_case_only_stems_on_a_real_case_insensitive_destination(self):
        self.case_only_sources()
        self.out.mkdir()
        if not case_insensitive(self.out):
            self.skipTest("the temporary directory is case-sensitive here (Windows and macOS runners check this)")
        with patch.object(tool, "_import_project", side_effect=lambda source, *_: StubProject(source)):
            code, reply, err = self.call("--out", self.out)
        self.assert_case_only_clash(code, reply, err)

    def test_case_only_stems_stay_two_projects_on_a_case_sensitive_destination(self):
        self.case_only_sources()
        self.out.mkdir()
        if case_insensitive(self.out):
            self.skipTest("the temporary directory is case-insensitive here")
        with patch.object(tool, "_import_project", side_effect=lambda source, *_: StubProject(source)):
            code, reply, err = self.call("--out", self.out)
        self.assertEqual((code, err, reply["status"]), (0, "", "IMPORTED"))
        self.assertEqual(reply["counts"], {"sources": 2, "imported": 2, "refused": 0})
        for stem, source in (("Demo", "Demo.seq"), ("demo", "demo.zmx")):
            project = json.loads((self.out / f"{stem}.project.json").read_text(encoding="utf-8"))
            self.assertEqual(project["name"], source)
        self.assertEqual((self.out / tool.INDEX_NAME).read_text(encoding="utf-8"),
                         "source,project,warnings\nDemo.seq,Demo.project.json,\ndemo.zmx,demo.project.json,\n")

    def test_overwrite_never_replaces_another_spelling_of_the_index_or_the_report(self):
        self.out.mkdir()
        (self.out / "Import-Index.CSV").write_text("mine", encoding="utf-8")
        lexists = os.path.lexists

        def folding(path):  # what a case-insensitive file system answers for the index's name
            return lexists(path) or case_insensitive_name(Path(path).parent, Path(path).name) is not None

        with patch.object(tool, "_import_project", side_effect=lambda source, *_: StubProject(source)), \
                patch.object(tool.os.path, "lexists", side_effect=folding):
            code, reply, err = self.call("--out", self.out, "--overwrite")
        error = json.loads(err)["error"]
        self.assertEqual((code, error["code"]), (4, "OUTPUT_EXISTS"))
        self.assertIn("Import-Index.CSV", error["message"])
        self.assertEqual([path.name for path in self.out.iterdir()], ["Import-Index.CSV"])
        self.assertEqual((self.out / "Import-Index.CSV").read_text(encoding="utf-8"), "mine")

    def test_overwrite_keeps_a_link_to_the_previous_report(self):
        """A link to an output is another entry, not another spelling: --overwrite replaces the output, not the link."""
        with patch.object(tool, "_import_project", side_effect=lambda source, *_: StubProject(source)):
            self.assertEqual(self.call("--out", self.out)[0], 0)
            os.link(self.out / tool.REPORT_NAME, self.out / "run-1-report.json")
            before = (self.out / "run-1-report.json").read_text(encoding="utf-8")
            code, reply, err = self.call("--out", self.out, "--overwrite")
        self.assertEqual((code, err, reply["status"]), (0, "", "IMPORTED"))
        self.assertEqual((self.out / "run-1-report.json").read_text(encoding="utf-8"), before)

    def test_sources_whose_names_differ_only_in_case_keep_one_order(self):
        for name in ("demo.seq", "Demo.seq"):
            (self.sources / name).write_text("x", encoding="utf-8")
        if case_insensitive(self.sources):
            self.skipTest("one file here")
        listing = list(self.sources.iterdir())
        for order in (sorted(listing), sorted(listing, reverse=True)):  # whatever order the directory lists them in
            with patch.object(Path, "iterdir", return_value=iter(order)):
                names = [path.name for path in tool.sources(self.sources)]
            self.assertEqual(names, ["alpha.zmx", "beta.seq", "Demo.seq", "demo.seq", "gamma.len"])

    def test_a_name_that_cannot_be_written_refuses_that_source_only(self):
        save = tool._save_project

        def saving(target, text, overwrite):
            if target.name == "beta.project.json":
                raise OSError(errno.ENAMETOOLONG, "File name too long")
            save(target, text, overwrite)

        with patch.object(tool, "_import_project", side_effect=lambda source, *_: StubProject(source)), \
                patch.object(tool, "_save_project", side_effect=saving):
            code, reply, err = self.call("--out", self.out)
        self.assertEqual((code, err, reply["status"]), (2, "", "INCOMPLETE"))
        self.assertEqual(reply["refused"]["shown"], [{"source": "beta.seq", "code": "OUTPUT_NOT_WRITABLE"}])
        self.assertEqual(sorted(path.name for path in self.out.iterdir()),
                         ["alpha.project.json", "gamma.project.json", tool.INDEX_NAME, tool.REPORT_NAME])

    def test_a_clash_is_named_where_the_file_number_follows_the_spelling(self):
        """Network shares and FUSE mounts can number one file differently by the name it is opened with."""
        self.case_only_sources()
        simulated = SimulatedCaseInsensitiveDestination()

        def numbered_by_name(path):
            entry = case_insensitive_name(path.parent, path.name)
            return None if entry is None else (0, sum(map(ord, path.name)))

        with simulated, patch.object(tool, "_file_id", side_effect=numbered_by_name), \
                patch.object(tool, "_import_project", side_effect=lambda source, *_: StubProject(source)):
            code, reply, err = self.call("--out", self.out)
        self.assert_case_only_clash(code, reply, err)

    def test_an_entry_the_batch_did_not_write_is_never_replaced(self):
        """An entry that appears under a Project's name (another program, or a spelling --overwrite does not remove)."""

        def reading(source, *_):
            if Path(source).name == "alpha.zmx":
                (self.out / "alpha.project.json").write_text("not ours", encoding="utf-8")
            return StubProject(source)

        with patch.object(tool, "_import_project", side_effect=reading):
            code, reply, err = self.call("--out", self.out)
        self.assertEqual((code, err, reply["status"]), (2, "", "INCOMPLETE"))
        self.assertEqual(reply["refused"]["shown"], [{"source": "alpha.zmx", "code": "OUTPUT_EXISTS"}])
        self.assertEqual((self.out / "alpha.project.json").read_text(encoding="utf-8"), "not ours")
        self.assertEqual((self.out / tool.INDEX_NAME).read_text(encoding="utf-8").splitlines()[1:],
                         ["beta.seq,beta.project.json,", "gamma.len,gamma.project.json,"])

    def test_without_the_readers_own_report_warnings_are_unavailable_not_zero(self):
        """The reader on Engine main opens the files but does not say what it read differently."""
        self.reports_warnings.stop()
        calls = []

        def reader(path, *, catalog=None):
            calls.append(path)
            return StubProject(path)

        engine = SimpleNamespace(PrescriptionImportError=type("PrescriptionImportError", (Exception,), {}))
        with patch.object(tool, "_reader", return_value=(engine, reader)):
            code, reply, err = self.call("--out", self.out)
        self.assertEqual((code, err, reply["status"]), (0, "", "IMPORTED"))
        self.assertEqual(len(calls), 3)
        self.assertEqual((reply["warnings_available"], reply["warning_codes"]), (False, None))
        report = self.report()
        self.assertEqual((report["warnings_available"], report["warning_codes"]), (False, None))
        self.assertEqual([row["warnings"] for row in report["sources"]], [None, None, None])  # not reported, not none
        # the CSV keeps its columns; its empty cells mean "not reported" here, which the report states
        self.assertEqual((self.out / tool.INDEX_NAME).read_text(encoding="utf-8"),
                         "source,project,warnings\nalpha.zmx,alpha.project.json,\nbeta.seq,beta.project.json,\n"
                         "gamma.len,gamma.project.json,\n")

    def test_a_report_capable_reader_with_no_warnings_reports_zero(self):
        self.reports_warnings.stop()

        def reader(path, *, catalog=None, report=None):
            report.update({"glasses": [], "members": [], "warnings": []})  # the Engine's report of a clean read
            return StubProject(path)

        engine = SimpleNamespace(PrescriptionImportError=type("PrescriptionImportError", (Exception,), {}))
        with patch.object(tool, "_reader", return_value=(engine, reader)):
            code, reply, err = self.call("--out", self.out)
        self.assertEqual((code, err, reply["status"]), (0, "", "IMPORTED"))
        self.assertEqual((reply["warnings_available"], reply["warning_codes"]), (True, {}))
        report = self.report()
        self.assertEqual((report["warnings_available"], report["warning_codes"]), (True, {}))
        self.assertEqual([row["warnings"] for row in report["sources"]], [[], [], []])
        self.assertEqual((self.out / tool.INDEX_NAME).read_text(encoding="utf-8").splitlines()[1],
                         "alpha.zmx,alpha.project.json,")

    def test_source_directory_rules(self):
        with patch.object(tool, "_import_project", return_value=StubProject()):
            empty = self.temp / "empty"
            empty.mkdir()
            code, reply, err = invoke(cli.main, [COMMAND, str(empty)])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "NO_SOURCES"))
            code, reply, err = self.call("--out", self.sources)
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "OUTPUT_IS_INPUT"))
            aliases = [self.sources.with_name(self.sources.name.upper())] if case_insensitive(self.temp) else []
            try:
                (self.temp / "designs-link").symlink_to(self.sources, target_is_directory=True)
                aliases.append(self.temp / "designs-link")
            except OSError:  # Windows without the symlink privilege
                pass
            for alias in aliases:  # the same directory by another spelling: --overwrite would empty it of Projects
                code, reply, err = self.call("--out", alias, "--overwrite")
                self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "OUTPUT_IS_INPUT"), alias)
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
        self.reports_warnings.stop()  # the installed Engine's reader decides
        from os_optics.prescription import read_prescription_project

        code, reply, err = self.call("--out", self.out)
        self.assertEqual((code, err), (0, ""), err)
        self.assertEqual(reply["counts"]["imported"], 3)
        available = "report" in inspect.signature(read_prescription_project).parameters
        self.assertEqual((reply["warnings_available"], reply["warning_codes"]), (available, {} if available else None))
        self.assertEqual({str(row["warnings"]) for row in self.report()["sources"]}, {"[]" if available else "None"})
        # empty warnings cells: read exactly as written (a reporting reader), or not reported (warnings_available false)
        self.assertEqual((self.out / tool.INDEX_NAME).read_text(encoding="utf-8"),
                         "source,project,warnings\nalpha.seq,alpha.project.json,\nbeta.seq,beta.project.json,\n"
                         "gamma.seq,gamma.project.json,\n")
        for name in ("alpha", "beta", "gamma"):
            project = json.loads((self.out / f"{name}.project.json").read_text(encoding="utf-8"))
            check = json_api.check_project(project)
            self.assertTrue(check["ok"], check)
