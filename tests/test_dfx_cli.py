"""The ``os-optics-kit dfx`` command and the report files: exit codes and the JSON refusal, the gate, output-directory
rules (OUTPUT_EXISTS, --overwrite, OUTPUT_IS_INPUT), family selection, report determinism, Markdown and CSV rendering,
the rules / profile / metrics subcommands, help without the Engine, and an Engine-backed run on a real Project."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from tests import dfx_fixtures_core as fx
from tests import lens_export_fixtures as lx
from tests.workflow_fixtures import ROOT, TempDir, catalog_available, invoke, requires_engine

from os_optics_kit import dfx_tool
from os_optics_kit import workflow_common as wc
from os_optics_kit.cad.lens_source import Selection as LensSelection
from os_optics_kit.dfx import evaluate as ev
from os_optics_kit.dfx import inputs as inp
from os_optics_kit.dfx import profile as pf
from os_optics_kit.dfx import report as rp
from os_optics_kit.dfx.model import OUTCOMES

SHA = "ab" * 32


def fake_inputs(*_args, **_kwargs) -> inp.Inputs:
    selection = LensSelection(parts=(), problems=(), selected=(), lens_ids=frozenset(),
                              project={"name": "p.json", "sha256": SHA, "configuration": None,
                                       "catalog_version": None})
    return inp.Inputs(source={"name": "p.json", "kind": "PROJECT", "sha256": SHA}, document={}, selection=selection)


class Workspace(fx.CatalogPatched):
    """A temporary directory with a Project file and the synthetic base profile; ``dfx`` runs with the inputs and the
    measurements patched (no Engine)."""

    def setUp(self) -> None:
        super().setUp()
        self.tmp = TempDir().__enter__()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.project = fx.write_json(self.tmp / "p.json", {"schema": "opensci.project"})
        self.profile = fx.write_json(self.tmp / "base.json", fx.base_profile())
        self.collected: list[tuple[str, ...]] = []

    def dfx(self, *argv: str, measurements=None) -> tuple[int, dict | None, str]:
        found = fx.standard_measurements() if measurements is None else measurements

        def collect(_inputs, _profile, families=("DFM", "DFA", "DFT")):
            self.collected.append(tuple(families))
            from os_optics_kit.dfx import metrics

            catalog = metrics.catalog()
            return [m for m in found if catalog[m.metric_id].family in families]

        with patch("os_optics_kit.dfx.inputs.load", side_effect=fake_inputs), \
                patch("os_optics_kit.dfx.command.collect", side_effect=collect):
            return invoke(dfx_tool.main, list(argv))

    def check(self, *argv: str, out: str = "out", measurements=None) -> tuple[int, dict | None, str]:
        return self.dfx("check", str(self.project), "--profile", str(self.profile), "--out", str(self.tmp / out),
                        *argv, measurements=measurements)

    def error(self, stderr: str) -> dict:
        return json.loads(stderr.strip().splitlines()[-1])["error"]


class Check(Workspace):
    def test_reported(self) -> None:
        code, out, err = self.check()
        self.assertEqual(code, 0, err)
        assert out is not None
        self.assertEqual(out["status"], "REPORTED")
        self.assertEqual(out["worst_status"], "FAIL")
        self.assertEqual(out["families"], {"DFM": "FAIL", "DFA": "FAIL", "DFT": "UNKNOWN"})
        self.assertEqual(out["profile"], {"id": "test-base", "version": "1.0", "status": "PUBLIC_SCREENING"})
        self.assertEqual(out["gate"], {"fail_on": "none", "tripped": False})
        self.assertEqual(set(out["counts"]), set(OUTCOMES))
        self.assertTrue(any("not supplier approved" in n for n in out["notices"]))
        for key in ("json", "md", "csv"):
            self.assertTrue(Path(out["out"][key]).is_file())
        report = json.loads((self.tmp / "out" / "dfx.json").read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "os-optics-kit.dfx-report")
        self.assertTrue(report["selection"]["families_default"])
        self.assertEqual(report["inputs"]["source"], {"name": "p.json", "kind": "PROJECT", "sha256": SHA})
        self.assertEqual(report["profile"]["layers"][0]["name"], "base.json")
        self.assertEqual(self.collected, [("DFM", "DFA", "DFT")])

    def test_deterministic(self) -> None:
        self.assertEqual(self.check(out="a")[0], 0)
        self.assertEqual(self.check(out="b")[0], 0)
        first = (self.tmp / "a" / "dfx.json").read_bytes()
        self.assertEqual(first, (self.tmp / "b" / "dfx.json").read_bytes())
        self.assertTrue(first.endswith(b"}\n"))
        document = json.loads(first)
        self.assertEqual(first.decode("ascii"), json.dumps(document, indent=1, sort_keys=True) + "\n")
        for name in ("dfx.md", "dfx.csv"):
            self.assertEqual((self.tmp / "a" / name).read_bytes(), (self.tmp / "b" / name).read_bytes())
        self.assertNotIn(str(self.tmp), first.decode("ascii"))

    def test_gate_levels(self) -> None:
        warning_only = [fx.element("L2", "0.8", outline_diameter_mm="25")]
        out_of_scope = [fx.element("L5", None, state="OUT_OF_MODEL_SCOPE", reason="THIN_LENS_HAS_NO_BODY")]
        cases = ((None, "none", 0), (None, "warning", 1), (None, "unknown", 1), (None, "fail", 1),
                 (None, "error", 1), (warning_only, "warning", 1), (warning_only, "unknown", 0),
                 (warning_only, "fail", 0), (out_of_scope, "unknown", 1), (out_of_scope, "fail", 0))
        for index, (measurements, level, expected) in enumerate(cases):
            code, out, err = self.check("--fail-on", level, out=f"g{index}", measurements=measurements)
            self.assertEqual(code, expected, (level, err))
            assert out is not None
            self.assertEqual(out["status"], "GATED" if expected else "REPORTED")
            self.assertEqual(out["gate"], {"fail_on": level, "tripped": bool(expected)})
            self.assertTrue((self.tmp / f"g{index}" / "dfx.json").is_file())  # written whatever the gate says

    def test_families(self) -> None:
        code, out, _ = self.check("--family", "dfm")
        assert out is not None
        self.assertEqual((code, out["families"]), (0, {"DFM": "FAIL", "DFA": None, "DFT": None}))
        code, out, _ = self.check("--select", "family:dfa", "--select", "family:DFT", out="o2")
        assert out is not None
        self.assertEqual(out["families"], {"DFM": None, "DFA": "FAIL", "DFT": "UNKNOWN"})
        self.assertEqual(self.collected[-1], ("DFA", "DFT"))
        code, out, _ = self.check("--family", "all", "--rule", "R-THICK", "--select", "rule:R-OVERLAP", out="o3")
        report = json.loads((self.tmp / "o3" / "dfx.json").read_text(encoding="utf-8"))
        self.assertEqual({r["rule_id"] for r in report["rows"]}, {"R-THICK", "R-OVERLAP"})
        self.assertFalse(report["selection"]["families_default"])
        code, _, _ = self.check("--skip", "R-THICK,R-SLOPE", out="o4")
        report = json.loads((self.tmp / "o4" / "dfx.json").read_text(encoding="utf-8"))
        self.assertNotIn("R-THICK", {r["rule_id"] for r in report["rows"]})
        self.assertEqual(report["selection"]["skip"], ["R-SLOPE", "R-THICK"])

    def test_refusals(self) -> None:
        cases = ((("--profile", "draft"), "PROFILE_UNKNOWN"), (("--rule", "R-NONE"), "RULE_UNKNOWN"),
                 (("--family", "dfz"), "FAMILY_UNKNOWN"), (("--select", "colour:red"), "BAD_ARGUMENT"),
                 (("--process", "P-NONE"), "PROCESS_UNKNOWN"), (("--fail-on", "sometimes"), "BAD_ARGUMENT"))
        for argv, expected in cases:
            argv = ("check", str(self.project), "--profile", str(self.profile), "--out", str(self.tmp / "r"), *argv)
            code, out, err = self.dfx(*argv)
            self.assertEqual((code, out), (4, None), argv)
            self.assertEqual(self.error(err)["code"], expected, argv)
        self.assertFalse((self.tmp / "r").exists())
        code, _, err = self.dfx()
        self.assertEqual(code, 4)

    def test_input_refusals_without_engine(self) -> None:
        def real(*argv: str) -> dict:
            code, out, err = invoke(dfx_tool.main, ["check", *argv, "--profile", str(self.profile)])
            self.assertEqual((code, out), (4, None), err)
            return self.error(err)

        self.assertEqual(real(str(self.tmp / "missing.json"), "--out", str(self.tmp / "x"))["code"],
                         "SOURCE_UNREADABLE")
        self.assertEqual(real(str(self.project), "--project", str(self.project), "--out",
                              str(self.tmp / "x"))["code"], "BAD_ARGUMENT")
        self.assertEqual(real(str(self.project), "--plan-revision", "2", "--out", str(self.tmp / "x"))["code"],
                         "BAD_ARGUMENT")
        (self.tmp / "empty").mkdir()
        self.assertEqual(real(str(self.tmp / "empty"), "--out", str(self.tmp / "x"))["code"], "SOURCE_UNREADABLE")
        self.assertFalse((self.tmp / "x").exists())


class OutputRules(Workspace):
    def test_output_exists_and_overwrite(self) -> None:
        (self.tmp / "out").mkdir()
        (self.tmp / "out" / "dfx.json").write_text("stale", encoding="utf-8")
        (self.tmp / "out" / "notes.txt").write_text("mine", encoding="utf-8")
        code, out, err = self.check()
        self.assertEqual((code, self.error(err)["code"]), (4, "OUTPUT_EXISTS"))
        self.assertEqual((self.tmp / "out" / "dfx.json").read_text(encoding="utf-8"), "stale")
        code, out, err = self.check("--overwrite")
        self.assertEqual(code, 0, err)
        self.assertNotEqual((self.tmp / "out" / "dfx.json").read_text(encoding="utf-8"), "stale")
        self.assertEqual((self.tmp / "out" / "notes.txt").read_text(encoding="utf-8"), "mine")
        (self.tmp / "file").write_text("x", encoding="utf-8")
        code, _, err = self.check(out="file")
        self.assertEqual((code, self.error(err)["code"]), (4, "OUTPUT_EXISTS"))

    def test_output_inside_input_directories(self) -> None:
        run = self.tmp / "run"
        run.mkdir()
        (run / "project.json").write_text("{}", encoding="utf-8")
        plan = self.tmp / "plan"
        (plan / "revisions").mkdir(parents=True)
        (plan / "plan.json").write_text("{}", encoding="utf-8")
        before = {p: p.read_bytes() for p in (run / "project.json", plan / "plan.json")}
        for source, out in ((run, run / "dfx"), (run, run), (plan, plan / "a" / "b"), (plan, plan)):
            code, _, err = self.dfx("check", str(source), "--profile", str(self.profile), "--out", str(out))
            self.assertEqual((code, self.error(err)["code"]), (4, "OUTPUT_IS_INPUT"), (source, out))
        code, _, err = self.dfx("check", str(self.project), "--plan", str(plan), "--profile", str(self.profile),
                                "--out", str(plan / "dfx"))
        self.assertEqual(self.error(err)["code"], "OUTPUT_IS_INPUT")
        self.assertEqual(sorted(p.name for p in run.iterdir()), ["project.json"])
        self.assertEqual(sorted(p.name for p in plan.iterdir()), ["plan.json", "revisions"])
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        # the source file's own directory is fine
        code, _, err = self.dfx("check", str(self.project), "--profile", str(self.profile), "--out",
                                str(self.tmp / "beside"))
        self.assertEqual(code, 0, err)

    def test_output_replacing_an_input_file(self) -> None:
        (self.tmp / "out").mkdir()
        requirements = self.tmp / "out" / "dfx.json"
        requirements.write_text("{}", encoding="utf-8")
        code, _, err = self.check("--overwrite", "--requirements", str(requirements))
        self.assertEqual((code, self.error(err)["code"]), (4, "OUTPUT_IS_INPUT"))
        self.assertEqual(requirements.read_text(encoding="utf-8"), "{}")


class Rendering(fx.CatalogPatched):
    def report(self) -> dict:
        profile = pf.build([pf.Layer(fx.base_profile(), "base.json", SHA)])
        body = ev.evaluate(fx.standard_measurements(), profile,
                           ev.Selection(families=("DFM", "DFT"), skip=("R-RATIO",), families_default=False))
        return rp.build_report(body, fake_inputs().record(), {"kit_version": "0", "engine_version": None})

    def test_csv(self) -> None:
        report = self.report()
        text = rp.render_csv(report)
        rows = list(csv.DictReader(io.StringIO(text, newline="")))
        self.assertEqual(list(rows[0]), list(rp.CSV_COLUMNS))
        self.assertEqual(len(rows), len(report["rows"]))
        self.assertIn("not supplier approved", rows[0]["notice"])
        self.assertEqual({r["notice"] for r in rows}, {" ".join(report["notices"])})
        sphere = next(r for r in rows if r["subject_id"] == "L1/S1@CLEAR")
        self.assertEqual((sphere["element_id"], sphere["surface_id"], sphere["domain"]), ("L1", "S1", "CLEAR"))
        self.assertEqual(sphere["location"], '{"r_mm":"12","region":"RIM"}')
        self.assertEqual((sphere["comparator"], sphere["limit_value"], sphere["limit_unit"], sphere["scope"]),
                         ("<=", "30", "deg", "process=P-POLISH"))
        self.assertEqual((sphere["outcome"], sphere["status"], sphere["profile_id"]), ("PASS", "PASS", "test-base"))
        with TempDir() as tmp:
            rp.write_report(report, tmp)
            data = (tmp / "dfx.csv").read_bytes()
            self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
            self.assertEqual(data[3:].decode("utf-8"), text)

    def test_csv_profile_notices_keep_one_record_per_line(self) -> None:
        report = self.report()
        for notices, expected in (([], ""), (['One, "two"\r\nthree', "four"], 'One, "two" three four'),
                                  (["=1+2"], "'=1+2")):
            text = rp.render_csv({**report, "notices": notices})
            self.assertEqual(len(text.splitlines()), len(report["rows"]) + 1)
            self.assertEqual({r["notice"] for r in csv.DictReader(io.StringIO(text))}, {expected})

    def test_markdown(self) -> None:
        text = rp.render_markdown(self.report())
        self.assertIn("Profile **test-base 1.0**, status **PUBLIC_SCREENING**", text)
        self.assertIn("not an approval", text)
        self.assertIn("not supplier approved", text)
        self.assertIn("## DFM", text)
        self.assertIn("## DFT", text)
        self.assertNotIn("## DFA", text)
        self.assertIn("Families not selected: DFA.", text)
        self.assertIn("| R-RATIO | DFT | test_ratio | SKIPPED |", text)
        self.assertIn("| R-THICK | DFM | thick_mm | EVALUATED | L4 |", text)
        self.assertIn("THIN_LENS_HAS_NO_BODY", text)
        self.assertIn("https://example.com/t", text)
        self.assertIn("VENDOR_CAPABILITY", text)
        self.assertIn("Measured metrics no enabled rule uses: unused_mm.", text)
        self.assertIn("12.5 deg at r_mm=12, region=RIM", text)


class Subcommands(Workspace):
    def test_rules_and_metrics(self) -> None:
        code, out, err = self.dfx("rules", "list", "--profile", str(self.profile), "--family", "dfm")
        self.assertEqual(code, 0, err)
        assert out is not None
        self.assertEqual([r["rule_id"] for r in out["rules"]], ["R-OFF", "R-SLOPE", "R-THICK"])
        thick = fx.by_id(out["rules"], "rule_id", "R-THICK")
        self.assertEqual((thick["limits"], thick["policies"], thick["unit"]), (3, ["ADVISORY", "DISABLED", "HARD"],
                                                                               "mm"))
        code, out, err = self.dfx("rules", "show", "R-SLOPE", "--profile", str(self.profile))
        assert out is not None
        asph = fx.by_id(out["rule"]["limits"], "limit_id", "L-SLOPE-ASPH")
        self.assertEqual((asph["value_in_metric_unit"], asph["sources"][0]["source_id"]), ("20", "S-1"))
        self.assertEqual(out["rule"]["metric"]["metric_id"], "slope_deg")
        code, _, err = self.dfx("rules", "show", "R-NONE", "--profile", str(self.profile))
        self.assertEqual((code, self.error(err)["code"]), (4, "RULE_UNKNOWN"))
        code, out, _ = self.dfx("metrics")
        assert out is not None
        listed = [m["metric_id"] for m in out["metrics"]]
        self.assertEqual([m for m in listed if m in fx.CATALOG],
                         ["slope_deg", "thick_mm", "unused_mm", "overlap_count", "test_ratio"])

    def test_profile_show(self) -> None:
        code, out, err = self.dfx("profile", "show", "--profile", str(self.profile))
        self.assertEqual(code, 0, err)
        assert out is not None
        self.assertEqual(out["profile"]["profile_id"], "test-base")
        self.assertEqual(len(out["rules"]), 5)
        code, out, _ = self.dfx("profile", "show", "--profile", str(self.profile), "--format", "md")
        assert out is not None
        self.assertIn("| R-SLOPE | DFM | slope_deg | deg | <= | 1200 arcmin | process=P-ASPH | HARD |", out["text"])
        target = self.tmp / "table.md"
        code, out, _ = self.dfx("profile", "show", "--profile", str(self.profile), "--format", "md", "--out",
                                str(target))
        self.assertEqual((code, out and out["status"]), (0, "WRITTEN"))
        code, _, err = self.dfx("profile", "show", "--profile", str(self.profile), "--out", str(target))
        self.assertEqual(self.error(err)["code"], "OUTPUT_EXISTS")
        code, _, err = self.dfx("profile", "show", "--profile", str(self.profile), "--out", str(self.profile),
                                "--overwrite")
        self.assertEqual(self.error(err)["code"], "OUTPUT_IS_INPUT")

    def test_profile_validate(self) -> None:
        code, out, err = self.dfx("profile", "validate", str(self.profile))
        self.assertEqual((code, out and out["status"]), (0, "VALID"), err)
        mine = fx.write_json(self.tmp / "mine.json", fx.overlay(status=pf.USER_DEFINED, limits=[
            dict(fx.base_profile()["limits"][0], value="2", basis="USER_DEFINED")]))
        code, out, err = self.dfx("profile", "validate", str(mine), "--base", str(self.profile))
        self.assertEqual((code, out and out["kind"]), (0, "OVERLAY"), err)
        code, out, err = self.dfx("rules", "validate", str(mine), "--base", str(self.profile))
        self.assertEqual(code, 0, err)
        # without --base the overlay is validated on the bundled profile, which has no rule R-THICK
        code, _, err = self.dfx("profile", "validate", str(mine))
        self.assertEqual((code, self.error(err)["code"]), (4, "PROFILE_INVALID"))
        self.assertIn("UNKNOWN_RULE", {p["code"] for p in self.error(err)["problems"]})

    def test_profile_export_import(self) -> None:
        code, out, err = self.dfx("profile", "export", "--profile", str(self.profile), "--out", str(self.tmp / "t"))
        self.assertEqual((code, out and out["status"]), (0, "EXPORTED"), err)
        code, out, err = self.dfx("profile", "import", str(self.tmp / "t"), "--out", str(self.tmp / "back.json"))
        self.assertEqual((code, out and out["status"]), (0, "IMPORTED"), err)
        self.assertEqual(pf.load(self.tmp / "back.json").effective_digest, pf.load(self.profile).effective_digest)
        code, _, err = self.dfx("profile", "export", "--profile", str(self.tmp / "back.json"), "--out",
                                str(self.tmp / "t2"))
        for name in sorted(p.name for p in (self.tmp / "t").iterdir()):
            self.assertEqual((self.tmp / "t" / name).read_bytes(), (self.tmp / "t2" / name).read_bytes(), name)
        code, _, err = self.dfx("profile", "export", "--profile", str(self.profile), "--out", str(self.tmp / "t"))
        self.assertEqual(self.error(err)["code"], "OUTPUT_EXISTS")
        code, _, err = self.dfx("profile", "import", str(self.tmp / "t"), "--out", str(self.tmp / "t" / "p.json"))
        self.assertEqual(self.error(err)["code"], "OUTPUT_IS_INPUT")
        limits = self.tmp / "t" / "limits.csv"
        limits.write_bytes(limits.read_bytes().replace(b",HARD,", b",STRICT,", 1))
        code, _, err = self.dfx("profile", "import", str(self.tmp / "t"), "--out", str(self.tmp / "bad.json"))
        error = self.error(err)
        self.assertEqual((code, error["code"]), (4, "TABLE_INVALID"))
        self.assertEqual({(p["code"], p["file"], p["column"]) for p in error["problems"]},
                         {("BAD_POLICY", "limits.csv", "policy")})
        self.assertFalse((self.tmp / "bad.json").exists())
        code, _, err = self.dfx("profile", "validate", str(self.tmp / "t"))
        self.assertEqual(self.error(err)["code"], "TABLE_INVALID")

    def test_validate_a_bundled_profile_by_name(self) -> None:
        code, out, err = self.dfx("profile", "validate", pf.DEFAULT_PROFILE)
        self.assertEqual((code, out and out["status"], out and out["kind"]), (0, "VALID", "BASE"), err)
        code, _, err = self.dfx("profile", "validate", "no-such-profile")
        self.assertEqual((code, self.error(err)["code"]), (4, "PROFILE_UNKNOWN"))

    def test_layered_export_keeps_the_public_notice(self) -> None:
        mine = fx.write_json(self.tmp / "mine.json", fx.overlay(status=pf.USER_DEFINED, limits=[
            dict(fx.base_profile()["limits"][0], value="2", basis="USER_DEFINED")]))
        code, out, err = self.dfx("profile", "export", "--profile", str(self.profile), "--overlay", str(mine),
                                  "--out", str(self.tmp / "eff"))
        self.assertEqual((code, out and out["status"]), (0, "EXPORTED"), err)
        code, out, err = self.dfx("profile", "import", str(self.tmp / "eff"), "--out", str(self.tmp / "eff.json"))
        self.assertEqual((code, out and out["kind"]), (0, "BASE"), err)
        effective = pf.load(self.tmp / "eff.json")
        self.assertEqual(effective.status, pf.USER_DEFINED)
        # the public layer's limits survive in the merged document, and so does its notice
        layered = pf.load(self.profile, [mine])
        public = [n for n in layered.notices() if n != layered.statement]
        self.assertTrue(public)
        for notice in public:
            self.assertIn(notice, effective.statement)


    def test_an_unbounded_uncertainty_scope_is_warned_about_once(self) -> None:
        method = dict(fx.base_profile()["methods"][0], expanded_uncertainty={
            "value": "100", "unit": "nm", "k": "2", "basis": "USER_QUALIFIED", "source_refs": ["S-1"],
            "applies_to": {"characteristic": "SURFACE_FORM"}})
        mine = fx.write_json(self.tmp / "u.json", fx.overlay(status=pf.USER_DEFINED, methods=[method]))
        code, out, err = self.dfx("profile", "validate", str(mine), "--base", str(self.profile))
        self.assertEqual((code, out and out["status"], out and len(out["warnings"])), (0, "VALID", 1), err)
        code, out, err = self.dfx("profile", "export", "--profile", str(self.profile), "--overlay", str(mine),
                                  "--out", str(self.tmp / "eff"))
        self.assertEqual(code, 0, err)
        code, out, err = self.dfx("check", str(self.project), "--profile", str(self.tmp / "eff"), "--out",
                                  str(self.tmp / "out"))
        self.assertEqual(code, 0, err)
        assert out is not None
        self.assertEqual(sum(notice.count("excludes no surface") for notice in out["notices"]), 1)


class Help(unittest.TestCase):
    def test_help_without_engine(self) -> None:
        """Help, the metric catalog and the profile commands need no Engine."""

        script = ("import sys; sys.modules['os_optics'] = None\n"
                  "from os_optics_kit import cli\n"
                  "codes = [cli.main(['dfx', '--help']), cli.main(['dfx', 'check', '--help']),\n"
                  "         cli.main(['dfx', 'profile', 'export', '--help']), cli.main(['dfx', 'metrics']),\n"
                  "         cli.main(['dfx', 'rules', 'list']), cli.main(['dfx', 'profile', 'show'])]\n"
                  "assert 'os_optics.local' not in sys.modules\n"
                  "sys.exit(max(codes))\n")
        result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True,
                                timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("os-optics-kit dfx check SOURCE", result.stdout)
        self.assertIn("--fail-on", result.stdout)

    def test_registered(self) -> None:
        from os_optics_kit import cli

        self.assertEqual(cli.COMMANDS["dfx"][0], "dfx_tool")


@requires_engine
class EngineRun(unittest.TestCase):
    """``dfx check`` on a real Project with the bundled profile and the real family modules: a report is written and
    the inputs are unchanged."""

    def test_real_project(self) -> None:
        with TempDir() as tmp:
            project = fx.write_json(tmp / "several.json", lx.several_lenses_project())
            before = wc.sha256_file(project)
            code, out, err = invoke(dfx_tool.main, ["check", str(project), "--out", str(tmp / "dfx")])
            self.assertEqual(code, 0, err)
            assert out is not None
            self.assertEqual(out["status"], "REPORTED")
            self.assertEqual(out["profile"]["id"], "public-screening")
            report = json.loads((tmp / "dfx" / "dfx.json").read_text(encoding="utf-8"))
            self.assertEqual(report["inputs"]["source"]["sha256"], before)
            self.assertEqual(report["inputs"]["project"]["sha256"], before)
            self.assertTrue(report["inputs"]["elements"]["selected"])
            self.assertEqual(wc.sha256_file(project), before)
            code, again, err = invoke(dfx_tool.main, ["check", str(project), "--out", str(tmp / "dfx2")])
            self.assertEqual(code, 0, err)
            self.assertEqual((tmp / "dfx" / "dfx.json").read_bytes(), (tmp / "dfx2" / "dfx.json").read_bytes())


@requires_engine
class EngineSharedFacts(unittest.TestCase):
    """The families of one check share the certified facts of a surface over one radius; nothing outlives the check."""

    def test_each_surface_and_radius_is_analysed_once_per_check(self) -> None:
        from os_optics_kit.dfx import surface_metrics as sm

        original, calls = sm.analyse_surface, []

        def counted(surface, element_id, domain, radius_mm, **kwargs):
            calls.append((element_id, surface.surface_id, float(radius_mm)))
            return original(surface, element_id, domain, radius_mm, **kwargs)

        project = ROOT / "docs" / "examples" / "dfx" / "project.json"
        rows = {}
        with TempDir() as tmp, patch.object(sm, "analyse_surface", counted):
            for family in ("dfm,dft", "dfm", "dft"):
                calls.clear()
                code, _, err = invoke(dfx_tool.main, ["check", str(project), "--family", family, "--out",
                                                      str(tmp / family)])
                self.assertEqual(code, 0, err)
                self.assertTrue(calls, "a new check computes its own facts")
                self.assertEqual(len(calls), len(set(calls)), family)
                rows[family] = json.loads((tmp / family / "dfx.json").read_text(encoding="utf-8"))["rows"]
        self.assertEqual(rows["dfm,dft"], rows["dfm"] + rows["dft"])


@requires_engine
class EngineChamferAndOverrun(unittest.TestCase):
    """A chamfer of the lens spec and an overrun of the requirements reach the report."""

    def test_report(self) -> None:
        example = ROOT / "docs" / "examples" / "dfx"
        with TempDir() as tmp:
            spec = fx.write_json(tmp / "spec.json", {
                "schema": "os-optics-kit.lens-spec", "schema_version": 1,
                "defaults": {"surfaces": {"*": {"chamfer": {"width_mm": 0.3, "angle_deg": 45}}}}})
            wanted = json.loads((example / "requirements.json").read_text(encoding="utf-8"))
            wanted["parts"]["A1"]["surfaces"]["S1"]["polishing_overrun_mm"] = "1"
            requirements = fx.write_json(tmp / "req.json", wanted)
            reports = {}
            for name, extra in (("plain", ["--requirements", str(example / "requirements.json")]),
                                ("stated", ["--requirements", str(requirements), "--spec", str(spec)])):
                code, _, err = invoke(dfx_tool.main, ["check", str(example / "project.json"), "--family", "dfm", *extra,
                                                      "--out", str(tmp / name)])
                self.assertEqual(code, 0, err)
                rows = json.loads((tmp / name / "dfx.json").read_text(encoding="utf-8"))["rows"]
                reports[name] = {(r["rule_id"], r["subject"]["id"]): r for r in rows}
        plain, stated = reports["plain"], reports["stated"]
        self.assertEqual({key for key in plain if stated[key] != plain[key]}, {("FAB.ET.MIN", "A1")})
        edge = stated[("FAB.ET.MIN", "A1")]
        self.assertEqual(edge["details"]["chamfers"]["S1"]["source"], "spec:defaults.surfaces.*.chamfer")
        lost = sum(float(c["axial_mm"]) for c in edge["details"]["chamfers"].values())
        self.assertAlmostEqual(float(edge["metric"]["value"]) + lost,
                               float(plain[("FAB.ET.MIN", "A1")]["metric"]["value"]), places=9)
        added = set(stated) - set(plain)
        self.assertEqual({subject for _, subject in added}, {"A1/S1@OVERRUN"})
        self.assertEqual({stated[key]["reason"] for key in added if stated[key]["metric"]["state"] == "EXACT"},
                         {"NO_LIMIT_IN_SCOPE"})


@requires_engine
class EngineSpecTexts(unittest.TestCase):
    """The ISO 10110 texts of the lens spec are in the report in fixed units, whatever the profile compares."""

    def test_report(self) -> None:
        with TempDir() as tmp:
            spec = fx.write_json(tmp / "spec.json", {
                "schema": "os-optics-kit.lens-spec", "schema_version": 1,
                "defaults": {"centering": "4/ 2'", "material": {"stress_birefringence": "0/ 20"},
                             "surfaces": {"*": {"imperfections": "5/ 60-40", "roughness": "Rq 2 nm"}}}})
            code, _, err = invoke(dfx_tool.main, ["check", str(ROOT / "docs/examples/dfx/project.json"), "--family", "dfm",
                                                  "--spec", str(spec), "--out", str(tmp / "out")])
            self.assertEqual(code, 0, err)
            report = json.loads((tmp / "out" / "dfx.json").read_text(encoding="utf-8"))
            markdown = (tmp / "out" / "dfx.md").read_text(encoding="utf-8")
        found = {text["field"]: text for text in report["spec_texts"] if "S2" not in text["field"]}
        self.assertEqual(found["centering"]["reading"]["terms"], {"tilt": {"value": "120", "unit": "arcsec"}})
        self.assertEqual(found["material.stress_birefringence"]["reading"]["terms"]["path_difference"]["unit"], "nm/cm")
        self.assertIsNone(found["surfaces.S1.imperfections"]["reading"]["indication"])
        self.assertNotIn("reading", found["surfaces.S1.roughness"])
        self.assertIn("| A1 | centering | 4/ 2' | tilt 120 arcsec |", markdown)


@requires_engine
class EngineNarrowInflections(unittest.TestCase):
    """The PR #117 review case through the CLI: the example Project with S1 a paraboloid-based asphere whose
    tangential curvature is negative only on (12.511, 12.517) mm. Its two inflections are counted, so the inflection
    rule is not PASS and a test method that allows no inflection is infeasible."""

    def test_inflections_narrower_than_any_sampling_interval(self) -> None:
        document = json.loads((ROOT / "docs" / "examples" / "dfx" / "project.json").read_text(encoding="utf-8"))
        s1, s2 = document["optical_models"][0]["model"]["surfaces"]
        s1.update(radius_mm="50", conic="-1",
                  aspheric_coefficients=["-2.1285630498478514e-05", "2.718467769372143e-08"])
        s2["vertex_z_mm"] = "15"
        with TempDir() as tmp:
            project = fx.write_json(tmp / "project.json", document)
            code, out, err = invoke(dfx_tool.main, ["check", str(project), "--family", "dfm,dft", "--out",
                                                    str(tmp / "dfx")])
            self.assertEqual(code, 0, err)
            rows = json.loads((tmp / "dfx" / "dfx.json").read_text(encoding="utf-8"))["rows"]
        inflection = [r for r in rows
                      if r["rule_id"] == "FAB.INFLECTION.MAX" and r["subject"]["id"] == "A1/S1@MACHINED"]
        self.assertEqual(len(inflection), 1)
        self.assertEqual((inflection[0]["metric"]["state"], inflection[0]["metric"]["value"]), ("EXACT", "2"))
        self.assertNotEqual(inflection[0]["outcome"], "PASS")
        candidates = next(r for r in rows if r["rule_id"] == "DFT.FORM_METHOD.ANY"
                          and r["subject"]["id"] == "A1/S1@CLEAR")["details"]["candidates"]
        no_inflection = [c for c in candidates for check in c["checks"]
                         if check["predicate"] == "inflection_allowed" and check["required"] is False]
        self.assertTrue(no_inflection)
        for candidate in no_inflection:
            check = next(c for c in candidate["checks"] if c["predicate"] == "inflection_allowed")
            self.assertEqual((check["result"], check["actual"]), ("FAIL", 2))
            self.assertEqual(candidate["verdict"], "INFEASIBLE")


@requires_engine
class EngineSavedRun(unittest.TestCase):
    """``dfx check`` of a saved run directory: its own Project (CURRENT), or ``--project P`` (P is checked, the run's
    freshness against P recorded)."""

    def test_run_source(self) -> None:
        with TempDir() as tmp:
            document = lx.several_lenses_project()
            record = wc.run_sample(document, tmp / "sample")
            self.assertIsNone(record.get("error"), record)
            (tmp / "sample" / "run").rename(tmp / "run")
            run_digest = {p.name: p.read_bytes() for p in (tmp / "run").iterdir() if p.is_file()}
            code, out, err = invoke(dfx_tool.main, ["check", str(tmp / "run"), "--family", "dfm", "--out",
                                                    str(tmp / "a")])
            self.assertEqual(code, 0, err)
            report = json.loads((tmp / "a" / "dfx.json").read_text(encoding="utf-8"))
            self.assertEqual(report["inputs"]["source"]["kind"], "RUN")
            self.assertEqual(report["inputs"]["run"]["freshness"], "CURRENT")
            self.assertEqual(report["inputs"]["project"]["name"], "run/project.json")
            edited = lx.several_lenses_project()
            edited["components"][1]["nominal_pose"]["position_mm"][2] += 0.5
            project = fx.write_json(tmp / "edited.json", edited)
            code, out, err = invoke(dfx_tool.main, ["check", str(tmp / "run"), "--project", str(project), "--family",
                                                    "dfm", "--out", str(tmp / "b")])
            self.assertEqual(code, 0, err)
            report = json.loads((tmp / "b" / "dfx.json").read_text(encoding="utf-8"))
            self.assertEqual((report["inputs"]["run"]["freshness"], report["inputs"]["run"]["checked_against"]),
                             ("HISTORICAL", "PROJECT"))
            self.assertEqual(report["inputs"]["project"]["sha256"], wc.sha256_file(project))
            self.assertEqual({p.name: p.read_bytes() for p in (tmp / "run").iterdir() if p.is_file()}, run_digest)
            # a directory holding a project.json but no run
            code, _, err = invoke(dfx_tool.main, ["check", str(tmp / "sample"), "--out", str(tmp / "c")])
            self.assertEqual((code, json.loads(err.strip().splitlines()[-1])["error"]["code"]), (4, "RUN_UNREADABLE"))


@requires_engine
class EnginePlanRun(unittest.TestCase):
    """``dfx check`` with an assembly plan: as SOURCE (its revision's Project) and as ``--plan`` of a Project; the
    plan directory is byte-identical afterwards."""

    def test_plan_source_and_plan_option(self) -> None:
        if not catalog_available():
            self.skipTest("no public optical catalog installed: an assembly plan binds one")
        from tests import dfx_fixtures_dfa as fa

        with TempDir() as tmp:
            document = fa.lens_train_x()
            plan = fa.derive_plan(document, tmp / "plan")
            before = fa.tree_digest(plan)
            code, out, err = invoke(dfx_tool.main, ["check", str(plan), "--out", str(tmp / "a")])
            self.assertEqual(code, 0, err)
            report = json.loads((tmp / "a" / "dfx.json").read_text(encoding="utf-8"))
            self.assertEqual(report["inputs"]["source"]["kind"], "PLAN")
            self.assertTrue(report["inputs"]["plan"]["project_matches"])
            self.assertEqual(report["inputs"]["plan"]["revision"], 1)
            other = fx.write_json(tmp / "other.json", fa.lens_train_x(l2_height_mm=5.0))
            code, out, err = invoke(dfx_tool.main, ["check", str(other), "--plan", str(plan), "--family", "dfa",
                                                    "--out", str(tmp / "b")])
            self.assertEqual(code, 0, err)
            report = json.loads((tmp / "b" / "dfx.json").read_text(encoding="utf-8"))
            self.assertFalse(report["inputs"]["plan"]["project_matches"])
            code, _, err = invoke(dfx_tool.main, ["check", str(plan), "--plan-revision", "9", "--out", str(tmp / "c")])
            self.assertEqual((code, json.loads(err.strip().splitlines()[-1])["error"]["code"]),
                             (4, "PLAN_REVISION_UNKNOWN"))
            self.assertEqual(fa.tree_digest(plan), before)


if __name__ == "__main__":
    unittest.main()
