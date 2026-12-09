"""``os-optics-kit export zmx``: the Engine's prescription writer behind the kit's output rules and loss log.

The command logic (outputs, exit codes, the loss log, output protection) is tested with a stand-in writer, so it runs
on any Engine. The tests marked ``requires_writer`` run the installed Engine's writer on a small CODE V singlet and need
an Engine that provides ``os_optics.prescription.export_prescription``.
"""

import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from os_optics_kit import cli, export_tool as tool, import_prescription
from tests.test_cli import run_blocked
from tests.workflow_fixtures import HAS_ENGINE, TempDir, invoke, requires_engine


def _has_writer() -> bool:
    if not HAS_ENGINE:
        return False
    from os_optics import prescription

    return hasattr(prescription, "export_prescription")


requires_writer = unittest.skipUnless(_has_writer(), "the installed os-optics has no prescription writer")

SINGLET = """RDM
DIM M
EPD 2
WL 550
PRV
  PWL 400 700
  'DEMO' 1.52 1.51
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
PROJECT = {"schema": "opensci.project", "project_schema_version": "2.0", "components": []}
ENTRY = {"code": "MODEL_GLASS", "status": "DEGRADED", "where": "DEMO", "field": "dispersion", "detail": "a model glass"}
ACTIVE = {"available": True, "catalog_version": "2026-12-03.1", "sha256": "ab" * 32, "source": "release"}
REFUSAL = {"code": "NON_COAXIAL_POSE", "status": "REFUSED", "where": "L1", "field": "nominal_pose", "detail": "decentred"}


def _result(entries, text):
    status = "REFUSED" if any(e["status"] == "REFUSED" for e in entries) else "DEGRADED"
    report = {"format": "zemax-zmx/1", "status": status, "written": text is not None, "entries": entries,
              "refused": sorted({e["code"] for e in entries if e["status"] == "REFUSED"}),
              "surface_table": None if text is None else {"schema": "opensci.surface_table", "version": 1},
              "read_back": None}
    return SimpleNamespace(text=text, report=report)


class ExportCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TempDir())
        self.project = self.temp / "lens.json"
        self.project.write_text(json.dumps(PROJECT), encoding="utf-8")
        self.out = self.temp / "out"

    def run_with(self, result, *args):
        calls = []

        def writer(document, **options):
            calls.append((document, options))
            return result

        with patch.object(tool, "_writer", return_value=writer), \
                patch.object(tool.wc, "engine_identity", return_value={"engine_version": "test", "engine_build_id": "b"}), \
                patch.object(tool.wc, "catalog_identity", return_value=ACTIVE):
            code, reply, err = invoke(cli.main, ["export", "zmx", str(self.project), "--out", str(self.out), *map(str, args)])
        return code, reply, err, calls

    def test_help_without_engine(self):
        done = run_blocked(["os_optics"], "export", "zmx", "--help")
        self.assertEqual(done.returncode, 0, done.stderr)
        for text in ("--out", "--configuration", "--glass", "--catalog", "--overwrite", "loss-log.json"):
            self.assertIn(text, done.stdout)

    def test_a_written_export_keeps_the_writer_text_and_logs_every_entry(self):
        text = "MODE SEQ\r\nNAME x\r\n"
        code, reply, err, calls = self.run_with(_result([ENTRY], text), "--configuration", "wide", "--glass", "model")
        self.assertEqual((code, err), (0, ""))
        catalog = calls[0][1].pop("catalog")  # the active catalog, loaded only if the writer asks for it
        self.assertEqual(calls, [(PROJECT, {"format": "zmx", "configuration_id": "wide", "glass": "model"})])
        self.assertTrue(callable(catalog))
        self.assertEqual((reply["status"], reply["export_status"], reply["degraded"]), ("EXPORTED", "DEGRADED", ["MODEL_GLASS"]))
        self.assertEqual((self.out / "system.zmx").read_bytes(), text.encode("ascii"))  # CRLF kept byte for byte
        log = json.loads((self.out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual(log["entries"], [{"source": "engine", **ENTRY}])
        self.assertEqual(log["counts"], {"EXACT": 0, "DEGRADED": 1, "REFUSED": 0})
        self.assertEqual(log["files"]["zmx"]["bytes"], len(text))
        self.assertEqual(log["inputs"]["configuration"], "wide")
        self.assertEqual(log["producer"]["engine_version"], "test")
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["loss-log.json", "surface-table.json", "system.zmx"])

    def test_a_refused_export_writes_only_the_loss_log_and_exits_1(self):
        code, reply, err, _ = self.run_with(_result([ENTRY, REFUSAL], None))
        self.assertEqual((code, err), (1, ""))
        self.assertEqual(reply["status"], "REFUSED")
        self.assertEqual(reply["refused"]["shown"], [{"code": "NON_COAXIAL_POSE", "where": "L1", "field": "nominal_pose"}])
        self.assertEqual([p.name for p in self.out.iterdir()], ["loss-log.json"])
        log = json.loads((self.out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual((log["written"], log["refused"], log["files"]), (False, ["NON_COAXIAL_POSE"], {}))

    @requires_engine
    def test_the_loss_log_identifies_the_catalog_that_named_the_glasses(self):
        code, *_ = self.run_with(_result([ENTRY], "MODE SEQ\r\n"))  # the writer needed no glass name: nothing loaded
        log = json.loads((self.out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual((code, log["inputs"]["catalog"]), (0, {"path": None, "used": None, "active": ACTIVE}))

        result = _result([ENTRY], "MODE SEQ\r\n")

        def naming(document, **options):  # a writer that names glasses loads the active catalog through the kit
            options["catalog"]()
            return result

        release = SimpleNamespace(catalog_version="2026-12-03.1")
        with patch("os_optics.local.load_public_catalog", return_value=release), \
                patch.object(tool, "_writer", return_value=naming), \
                patch.object(tool.wc, "engine_identity", return_value={"engine_version": "test", "engine_build_id": "b"}), \
                patch.object(tool.wc, "catalog_identity", return_value=ACTIVE):
            code, _, _ = invoke(cli.main, ["export", "zmx", str(self.project), "--out", str(self.out), "--overwrite"])
        log = json.loads((self.out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual((code, log["inputs"]["catalog"]["used"]), (0, {"catalog_version": "2026-12-03.1"}))

        catalog = self.temp / "glasses.json"
        catalog.write_bytes(b'{"catalog": "stand-in"}')
        with patch("os_optics.local.load_public_catalog", return_value="loaded") as load:
            code, _, _, calls = self.run_with(_result([ENTRY], "MODE SEQ\r\n"), "--catalog", catalog, "--overwrite")
        log = json.loads((self.out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual((code, calls[0][1]["catalog"]), (0, "loaded"))
        load.assert_called_once_with(b'{"catalog": "stand-in"}')  # the hashed bytes are the bytes loaded
        self.assertEqual(log["inputs"]["catalog"], {"path": catalog.absolute().as_posix(), "bytes": 23,
                                                    "sha256": tool.wc.sha256_bytes(b'{"catalog": "stand-in"}')})

    def test_an_invalid_project_or_configuration_is_an_input_error(self):
        for code_name in ("PROJECT_INVALID", "CONFIGURATION_UNKNOWN", "CONFIGURATION_REQUIRED"):
            invalid = {"code": code_name, "status": "REFUSED", "where": None, "field": None, "detail": "not valid"}
            code, reply, err, _ = self.run_with(_result([invalid], None), "--overwrite")
            self.assertEqual((code, reply, json.loads(err)["error"]["code"]), (4, None, code_name))
            self.assertEqual([p.name for p in self.out.iterdir()], ["loss-log.json"])  # kept as the diagnosis
        code, reply, err, _ = self.run_with(_result([REFUSAL], None), "--overwrite")  # a valid, unrepresentable system
        self.assertEqual((code, err, reply["status"]), (1, "", "REFUSED"))

    def test_outputs_are_protected(self):
        self.out.mkdir()
        (self.out / "notes.txt").write_text("keep", encoding="utf-8")
        code, reply, err, calls = self.run_with(_result([ENTRY], "MODE SEQ\r\n"))
        self.assertEqual((code, reply, json.loads(err)["error"]["code"], calls), (4, None, "OUTPUT_EXISTS", []))
        code, *_ = self.run_with(_result([ENTRY], "MODE SEQ\r\n"), "--overwrite")
        self.assertEqual(code, 0)
        self.assertEqual((self.out / "notes.txt").read_text(encoding="utf-8"), "keep")

    def test_an_unreadable_project_is_an_input_error(self):
        self.project.write_text("not json", encoding="utf-8")
        code, reply, err, calls = self.run_with(_result([ENTRY], "MODE SEQ\r\n"))
        self.assertEqual((code, reply, json.loads(err)["error"]["code"], calls), (4, None, "PROJECT_UNREADABLE", []))

    @requires_engine
    def test_an_engine_without_the_writer_says_so(self):
        from os_optics import prescription

        with patch.object(prescription, "export_prescription", None, create=True):  # what an Engine without it gives
            code, reply, err = invoke(cli.main, ["export", "zmx", str(self.project), "--out", str(self.out)])
        self.assertEqual((code, reply, json.loads(err)["error"]["code"]), (4, None, "ENGINE_FEATURE_UNAVAILABLE"))


@requires_writer
class EngineWriterTests(unittest.TestCase):
    """The installed Engine's writer, end to end from a prescription file."""

    def setUp(self):
        self.temp = self.enterContext(TempDir())
        source = self.temp / "singlet.seq"
        source.write_text(SINGLET, encoding="utf-8")
        self.project = self.temp / "singlet.json"
        import_prescription.convert(source, self.project)

    def test_the_kit_writes_what_the_engine_writes(self):
        from os_optics.prescription import export_prescription

        out = self.temp / "out"
        code, reply, err = invoke(cli.main, ["export", "zmx", str(self.project), "--out", str(out)])
        self.assertEqual((code, err, reply["status"]), (0, "", "EXPORTED"))
        document = json.loads(self.project.read_text(encoding="utf-8"))
        expected = export_prescription(document, format="zmx")
        self.assertEqual((out / "system.zmx").read_bytes(), expected.text.encode("ascii"))
        log = json.loads((out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual([{k: v for k, v in e.items() if k != "source"} for e in log["entries"]], expected.report["entries"])
        self.assertEqual(log["status"], expected.report["status"])
        table = json.loads((out / "surface-table.json").read_text(encoding="utf-8"))
        self.assertEqual(table, expected.report["surface_table"])

    def test_an_invalid_project_exits_4_with_its_loss_log(self):
        invalid = self.temp / "invalid.json"
        invalid.write_text(json.dumps({"schema": "opensci.project"}), encoding="utf-8")
        out = self.temp / "invalid-out"
        code, reply, err = invoke(cli.main, ["export", "zmx", str(invalid), "--out", str(out)])
        self.assertEqual((code, reply, json.loads(err)["error"]["code"]), (4, None, "PROJECT_INVALID"))
        self.assertEqual([p.name for p in out.iterdir()], ["loss-log.json"])
        code, reply, err = invoke(cli.main, ["export", "zmx", str(self.project), "--out", str(self.temp / "c"),
                                             "--configuration", "nope"])
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "CONFIGURATION_UNKNOWN"))

    def test_a_decentred_lens_is_refused_by_name_and_no_zmx_is_written(self):
        document = json.loads(self.project.read_text(encoding="utf-8"))
        lens = next(c for c in document["components"] if c["instance_id"] == "L1")
        lens["nominal_pose"]["position_mm"][0] = 0.05
        decentred = self.temp / "decentred.json"
        decentred.write_text(json.dumps(document), encoding="utf-8")
        out = self.temp / "refused"
        code, reply, err = invoke(cli.main, ["export", "zmx", str(decentred), "--out", str(out)])
        self.assertEqual((code, err, reply["status"]), (1, "", "REFUSED"))
        self.assertIn({"code": "NON_COAXIAL_POSE", "where": "L1", "field": "nominal_pose"}, reply["refused"]["shown"])
        self.assertFalse((out / "system.zmx").exists())
        log = json.loads((out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertIn("NON_COAXIAL_POSE", log["refused"])


if __name__ == "__main__":
    unittest.main()
