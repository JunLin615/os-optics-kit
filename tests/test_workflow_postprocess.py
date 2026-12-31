"""Offline checks of the compare, plot, report and candidates tools (os_optics_kit modules).

Catalog-free by default; the catalog query test is skipped when no catalog release is installed.
Run from the repository root: python -m unittest discover -s tests -v
"""

import copy
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

from tests.workflow_fixtures import (
    HAS_MATPLOTLIB, KIT, PLOT_EXTRA_MISSING, TempDir, by_id, catalog_available, expander, invoke,
    quiet_environment, requires_engine,
)

quiet_environment()

from os_optics_kit import build_report as br  # noqa: E402
from os_optics_kit import catalog_candidates as cc  # noqa: E402
from os_optics_kit import compare_runs as cr  # noqa: E402
from os_optics_kit import edit_project as ep  # noqa: E402
from os_optics_kit import sweep_parameters as sp  # noqa: E402
from os_optics_kit import workflow_common as wc  # noqa: E402


@requires_engine
class CompareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = TempDir()
        cls.dir = cls._tmp.__enter__()
        base = expander()
        wc.write_json(cls.dir / "base.json", base)
        far = copy.deepcopy(by_id(base["observations"], "observation_id", "focus"))
        far.update({"observation_id": "far", "pose": {**far["pose"], "position_mm": [450.0, 0.0, 0.0]}})
        extended = ep.apply_edits(base, [
            {"op": "add_observation", "observation": far},
            {"op": "add_target", "target": {"target_id": "far_radius", "metric": "beam_radius_mm",
                                            "observation_id": "far", "unit": "mm", "maximum": 5,
                                            "parameters": []}},
            {"op": "set_source_model", "instance_id": "SRC", "changes": {"wavelength_nm": 785}}])["project"]
        cls.a = wc.run_sample(base, cls.dir / "a")
        cls.b = wc.run_sample(extended, cls.dir / "b")
        # the customer edits the base afterwards: run "a" is now historical for that Project
        cls.current = ep.apply_edits(base, [{"op": "set_target", "target_id": "spot_radius",
                                             "changes": {"maximum": 0.019}}])["project"]
        wc.write_json(cls.dir / "current.json", cls.current)
        cls.doc = cr.compare([cls.dir / "a" / "run", cls.dir / "b" / "run"], labels=["a", "b"],
                             project=cls.dir / "current.json")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.__exit__(None, None, None)

    def test_targets_aligned_by_id_with_missing_entries(self):
        targets = {t["id"]: t for t in self.doc["targets"]}
        self.assertEqual(targets["far_radius"]["runs"]["a"], {"missing": True})
        self.assertEqual(targets["far_radius"]["runs"]["b"]["unit"], "mm")
        spot = targets["spot_radius"]["runs"]
        self.assertAlmostEqual(spot["b"]["delta"], spot["b"]["value"] - spot["a"]["value"])
        observations = {o["id"]: o for o in self.doc["observations"]}
        self.assertEqual(observations["far"]["runs"]["a"], {"missing": True})
        self.assertGreater(observations["far"]["runs"]["b"]["total_power_W"], 0)

    def test_input_differences(self):
        inputs = {d["input"]: d for d in self.doc["input_differences"]}
        self.assertEqual(inputs["source:SRC.wavelength_nm"]["values"], {"a": 780.0, "b": 785.0})
        self.assertEqual(inputs["source:SRC.wavelength_nm"]["unit"], "nm")
        self.assertEqual(inputs["target:far_radius.metric"]["values"]["a"], "<missing>")
        self.assertNotIn("run.engine_build_id", inputs)

    def test_power_comparison_preserves_plane_interval_and_target_value(self):
        from unittest.mock import patch
        from os_optics.results import RunResults

        # A target selecting some beams can have a value below the whole plane's lower bound.
        monitor = {"observation_id": "focus", "status": "PASS", "arrival_count": 2, "quantity_state": "BOUNDED",
                   "power_complete": True, "total_power_W": 0.9184, "power_lower_bound_W": 0.24768,
                   "power_upper_bound_W": 0.9184}
        basis = {"value": {"kind": "UPPER_BOUND"}}
        target = {"target_id": "part", "observation_id": "focus", "metric": "power_W", "unit": "W",
                  "value": 0.12, "value_basis": basis, "status": "UNKNOWN", "assessment": "INDETERMINATE"}
        original = RunResults.targets
        with patch.object(RunResults, "monitors", return_value=[monitor]), \
                patch.object(RunResults, "targets", lambda run: {**original(run), "targets": [target]}):
            doc = cr.compare([self.dir / "a" / "run", self.dir / "b" / "run"], labels=["a", "b"])
        plane = cr.compact(doc)["observations_W"][0]["runs"]["a"]
        self.assertEqual(plane, {k: v for k, v in monitor.items() if k != "observation_id"})
        cell = doc["targets"][0]["runs"]["b"]
        self.assertEqual(cell["power_bounds_scope"], "observation")
        self.assertEqual((cell["value"], cell["value_basis"], cell["exact"]), (0.12, basis, False))
        self.assertNotIn("delta", cell)
        paths = cr.write_outputs(doc, self.dir / "power_compare")
        with open(paths["csv"], encoding="utf-8", newline="") as stream:
            rows = [r for r in csv.DictReader(stream) if r["section"] in ("observation", "target")]
        self.assertEqual(len(rows), 4)
        for row in rows:
            if row["section"] == "target":
                self.assertEqual(row["power_bounds_scope"], "observation")
            self.assertEqual((row["observation_id"], row["power_lower_bound_W"], row["power_upper_bound_W"]),
                             ("focus", "0.24768", "0.9184"))
            self.assertEqual(row["value"], "0.12" if row["section"] == "target" else "0.9184")
            self.assertEqual(row["delta"], "")

    def test_freshness_labels_historical_pass(self):
        runs = {r["label"]: r for r in self.doc["runs"]}
        self.assertEqual(runs["a"]["outcome"], "PASS")
        self.assertEqual(runs["a"]["freshness"]["freshness"], "HISTORICAL")
        self.assertEqual(runs["a"]["freshness"]["reasons"], ["TARGETS_CHANGED"])
        self.assertEqual(runs["a"]["outcome_label"], "HISTORICAL PASS")
        same = wc.freshness(self.dir / "base.json", self.dir / "a" / "run")
        self.assertEqual((same["freshness"], same["reasons"]), ("CURRENT", []))

    def test_tampered_run_is_unverified(self):
        target = self.dir / "tampered"
        import shutil

        shutil.copytree(self.dir / "a" / "run", target)
        path = target / "simulation_result.json"
        path.write_text(path.read_text(encoding="utf-8").replace("PASS", "FAIL", 1), encoding="utf-8")
        result = wc.freshness(self.dir / "base.json", target)
        self.assertIn("RUN_UNVERIFIED", result["reasons"])
        # its hashes still name the base Project, but a run whose files do not verify is never CURRENT
        self.assertEqual(result["freshness"], "HISTORICAL")
        self.assertEqual((result["integrity"]["checked"], result["integrity"]["consistent"]), (True, False))
        self.assertTrue(result["problems"])
        labelled = cr.compare([self.dir / "a" / "run", target], labels=["a", "tampered"],
                              project=self.dir / "base.json")
        labels = {r["label"]: r for r in labelled["runs"]}
        self.assertEqual(labels["a"]["outcome_label"], labels["a"]["outcome"])  # CURRENT: no label
        self.assertEqual(labels["tampered"]["freshness"]["freshness"], "HISTORICAL")
        self.assertIn("RUN_UNVERIFIED", labels["tampered"]["freshness"]["reasons"])
        self.assertTrue(labels["tampered"]["outcome_label"].startswith("HISTORICAL "))
        # `edit --run` reuses only a CURRENT run: the edited copy is run again, not reported as the base's result
        edited = self.dir / "tampered-edit"
        shutil.copytree(target, edited)
        rerun = ep.run_edited(self.dir / "base.json", edited)
        self.assertFalse(rerun["reused"])
        self.assertEqual(rerun["outcome"], labels["a"]["outcome"])
        self.assertTrue(wc.read_saved_run(edited, require_integrity=True)[0]["integrity"]["consistent"])
        # compare labels the run that does not verify instead of aborting; an unreadable run is an ERROR entry
        broken = self.dir / "broken"
        shutil.copytree(self.dir / "a" / "run", broken)
        (broken / "simulation_result.json").unlink()
        document = cr.compare([self.dir / "a" / "run", target, broken], labels=["a", "tampered", "broken"])
        runs = {r["label"]: r for r in document["runs"]}
        self.assertTrue(runs["a"]["integrity"]["consistent"])
        self.assertFalse(runs["tampered"]["integrity"]["consistent"])
        self.assertTrue(runs["tampered"]["integrity"]["problems"])
        self.assertEqual((runs["broken"]["outcome"], runs["broken"]["error"]["code"]), ("ERROR", "RUN_NOT_READABLE"))
        self.assertIn("integrity", cr.compact(document)["runs"][1])
        outcome_rows = {r["run"]: r for r in cr.csv_rows(document) if r["section"] == "outcome"}
        self.assertEqual(outcome_rows["tampered"]["integrity"], "INCONSISTENT")
        from os_optics_kit import build_report as br

        report = br.build_report([self.dir / "a" / "run", target], out_dir=self.dir / "tampered-report")
        self.assertEqual(report["diagnostics"]["runs_not_verified"], ["tampered"])
        from os_optics_kit import result_summary

        code, summary, err = invoke(result_summary.main, [str(target)])
        self.assertFalse(summary["integrity"]["consistent"])
        self.assertEqual(code, result_summary.EXIT_CODES[summary["requirement_outcome"]])
        warning = json.loads(err.strip().splitlines()[-1])["warning"]
        self.assertEqual(warning["code"], "RUN_INTEGRITY_FAILED")

    def test_a_run_whose_record_was_edited_beyond_reading_is_historical(self):
        import shutil

        edited = self.dir / "edited-record"
        shutil.copytree(self.dir / "a" / "run", edited)
        path = edited / "local_validation.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "project_hash": "edited"}),
                        encoding="utf-8")
        result = wc.freshness(self.dir / "base.json", edited)
        self.assertEqual((result["freshness"], result["reasons"]), ("HISTORICAL", ["RUN_UNVERIFIED"]))
        self.assertTrue(any("local_validation.json" in problem for problem in result["problems"]), result["problems"])
        document = cr.compare([self.dir / "a" / "run", edited], labels=["a", "edited"], project=self.dir / "base.json")
        labels = {r["label"]: r for r in document["runs"]}
        self.assertEqual(labels["a"]["freshness"]["freshness"], "CURRENT")
        self.assertEqual(labels["edited"]["freshness"]["reasons"], ["RUN_UNVERIFIED"])
        self.assertTrue(labels["edited"]["outcome_label"].startswith("HISTORICAL "))
        rerun = ep.run_edited(self.dir / "base.json", edited)  # not reused: run again in place
        self.assertEqual((rerun["reused"], rerun["outcome"]), (False, labels["a"]["outcome"]))
        # a directory that never held a run is still refused
        empty = self.dir / "no-run"
        empty.mkdir()
        with self.assertRaises(ValueError):
            wc.freshness(self.dir / "base.json", empty)

    def test_cli_writes_json_and_csv(self):
        code, out, _err = invoke(cr.main, [str(self.dir / "a" / "run"), str(self.dir / "b" / "run"), "--labels",
                                           "a,b", "--project", str(self.dir / "current.json"), "--out",
                                           str(self.dir / "cmp")])
        self.assertEqual(code, 0)
        self.assertEqual(out["runs"][0]["outcome_label"], "HISTORICAL PASS")
        self.assertEqual(out["observations_W"][-1]["runs"]["a"], {"missing": True})
        text = (self.dir / "cmp" / "compare.csv").read_text(encoding="utf-8")
        self.assertIn("target,far_radius,beam_radius_mm,mm,a,,MISSING", text)
        self.assertEqual(wc.read_json(self.dir / "cmp" / "compare.json")["reference"], "a")


def _sweep(directory, two=False):
    parameters = [{"name": "f3", "unit": "mm", "values": [75.0, 100.0, 150.0]}]
    if two:
        parameters.append({"name": "wavelength", "unit": "nm", "values": [633.0, 1064.0]})
    spec = {"parameters": parameters, "max_evaluations": 6,
            "objective": {"column": "target:spot_radius", "sense": "minimize"}}
    return sp.run_sweep(spec, directory, build=lambda p: expander(
        f3=p["f3"], wavelength_nm=p.get("wavelength", 780.0), l3_band_nm=(600, 900)))


@unittest.skipUnless(HAS_MATPLOTLIB, PLOT_EXTRA_MISSING)
@requires_engine
class PlotAndReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from os_optics_kit import plot_results as pr

        cls.pr = pr
        cls._tmp = TempDir()
        cls.dir = cls._tmp.__enter__()
        cls.summary = _sweep(cls.dir / "study")
        cls.summary2 = _sweep(cls.dir / "study2", two=True)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.__exit__(None, None, None)

    def test_sweep_curve_has_labels_status_and_caption(self):
        result = self.pr.plot_sweep(self.dir / "study", "target:spot_radius")
        svg = Path(result["out"]["svg"]).read_text(encoding="utf-8")
        for text in ("spot_radius [mm]", "f3 [mm]", "PASS (2)", "FAIL (1)", "target maximum 0.02",
                     "engine " + wc.engine_identity()["engine_version"], "catalog none (catalog-free run)", "data: ../summary.json (sha256 "):
            self.assertIn(text, svg)
        self.assertTrue(Path(result["out"]["png"]).stat().st_size > 1000)
        self.assertEqual(result["by_outcome"], {"PASS": 2, "FAIL": 1})

    def test_heatmap_marks_out_of_model_cells(self):
        result = self.pr.plot_sweep(self.dir / "study2", "target:spot_radius")
        svg = Path(result["out"]["svg"]).read_text(encoding="utf-8")
        for text in ("wavelength [nm]", "f3 [mm]", "OUT_OF_MODEL (model scope issue) (3)", "spot_radius [mm]"):
            self.assertIn(text, svg)

    def test_primitives_and_power(self):
        bars = self.pr.plot_bars(["L2 Tx", "L2 Rz"], [0.0021, -0.0004], "mm/mm", self.dir / "plots", "sens",
                                 title="Sensitivity of spot radius", ylabel="d spot / d x [mm/mm]")
        self.assertIn("d spot / d x [mm/mm]", Path(bars["out"]["svg"]).read_text(encoding="utf-8"))
        hist = self.pr.plot_histogram([0.01, 0.02, None, 0.015], "mm", self.dir / "plots", "hist",
                                      title="spot radius", bounds={"minimum": None, "maximum": 0.018})
        svg = Path(hist["out"]["svg"]).read_text(encoding="utf-8")
        self.assertIn("plotted 3 of 4 values", svg)
        self.assertIn("target maximum 0.018", svg)
        power = self.pr.plot_power(self.dir / "study" / "samples" / "s0001" / "run", out_dir=self.dir / "plots")
        self.assertTrue(power["conserved"])
        self.assertIn("received power [W]", Path(power["out"]["svg"]).read_text(encoding="utf-8"))

    def test_a_figure_with_nothing_to_name_draws_no_legend_and_no_warning(self):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            self.pr.plot_histogram([None], "mm", self.dir / "plots", "empty", title="no values")

    def test_power_plot_preserves_unknown_and_bound_states(self):
        from unittest.mock import Mock, patch
        monitors = [
            {"observation_id": "known", "total_power_W": 1.0, "quantity_state": "KNOWN", "power_complete": True},
            {"observation_id": "bounded", "total_power_W": 0.3, "quantity_state": "BOUNDED",
             "power_complete": False, "power_lower_bound_W": 0.1, "power_upper_bound_W": 0.8},
            {"observation_id": "unknown", "total_power_W": None, "quantity_state": "UNKNOWN",
             "power_complete": False},
        ]
        results = Mock()
        results.monitors.return_value = monitors
        results.identity.return_value = {}
        results.power_budget.return_value = {}
        source = self.dir / "study" / "samples" / "s0001" / "run"
        with patch("os_optics.results.load_run", return_value=results):
            power = self.pr.plot_power(source, out_dir=self.dir / "mixed_power")
        self.assertIsNone(power["observations"]["unknown"]["total_power_W"])
        self.assertEqual(power["observations"]["bounded"]["total_power_W"], 0.3)
        self.assertEqual(power["observations"]["bounded"]["power_lower_bound_W"], 0.1)
        self.assertEqual(power["observations"]["bounded"]["power_upper_bound_W"], 0.8)
        svg = Path(power["out"]["svg"]).read_text(encoding="utf-8")
        self.assertIn("UNKNOWN", svg)
        self.assertIn("hatched: lower bound", svg)
        self.assertIn("bounded", svg)

    def test_power_plot_hatches_only_the_lower_endpoint(self):
        from matplotlib.figure import Figure

        for language in (None, "en", "zh-CN"):
            theme = self.pr.pres.resolve_theme({"language": language}) if language else None
            style = self.pr.Style(theme)
            for nominal, lower, upper, expected in (
                    (0.9184, 0.24768, 0.9184, 0.24768), (0.6, 0.0, 0.8, 0.0),
                    (0.6, 0.2, None, 0.2), (0.3, None, 0.8, 0.3), (0.3, None, None, 0.3),
                    (None, None, 0.8, 0.0), (None, 0.2, 0.8, 0.2)):
                with self.subTest(language=language, nominal=nominal, lower=lower, upper=upper):
                    left, right = Figure().subplots(1, 2)
                    monitor = {"observation_id": "D", "quantity_state": "BOUNDED",
                               "total_power_W": nominal, "power_upper_bound_W": upper}
                    if lower is not None:
                        monitor["power_lower_bound_W"] = lower
                    self.pr.draw_power(left, right, [monitor], {}, style)
                    self.assertTrue(left.patches[0].get_hatch())
                    self.assertEqual(left.patches[0].get_height(), expected)
                    if upper is None:
                        self.assertFalse(left.collections)
                        self.assertEqual(left.texts[0].get_text(), style.t("legend.lower_bound"))
                    else:
                        start, end = left.collections[0].get_segments()[0]
                        self.assertAlmostEqual(start[1], expected)
                        self.assertAlmostEqual(end[1], upper)

    def test_power_plot_without_a_value_keeps_the_scale_of_the_source(self):
        """A plane behind an untraced diffraction order has an upper bound only and one behind a block receives nothing,
        while the source emits milliwatts."""
        from matplotlib.figure import Figure
        for state, value, upper in (("BOUNDED", None, 0.002), ("UNKNOWN", None, None), ("KNOWN_ZERO", 0.0, None)):
            left, right = Figure().subplots(1, 2)
            self.pr.draw_power(left, right, [{"observation_id": "screen", "total_power_W": value, "quantity_state": state,
                                              "power_complete": False, "power_upper_bound_W": upper}],
                               {"total_input_W": 0.003, "total_sinks": {}}, self.pr.Style(None))
            with self.subTest(state=state):
                self.assertTrue(0.003 <= left.get_ylim()[1] < 0.004)
                drawn = [y for bar in left.collections for path in bar.get_paths() for _x, y in path.vertices]
                self.assertAlmostEqual(max(drawn, default=0.0), upper or 0.0)

    def test_report_links_resolve_and_hashes_match(self):
        self.pr.plot_sweep(self.dir / "study", "target:spot_radius", out_dir=self.dir / "study" / "plots")
        current = wc.read_json(self.dir / "study" / "samples" / "s0002" / "project.json")
        wc.write_json(self.dir / "current.json", current)
        report = br.build_report([self.dir / "study"], project=self.dir / "current.json",
                                 plots=[self.dir / "study" / "plots"])
        out_dir = self.dir / "study" / "report"
        text = (out_dir / "report.md").read_text(encoding="utf-8")
        links = re.findall(r"\]\(([^)]+)\)", text)
        self.assertGreater(len(links), 10)
        for link in links:
            self.assertTrue((out_dir / link).exists(), link)
        for artifact in report["artifacts"]:
            self.assertEqual(wc.sha256_file(out_dir / artifact["path"]), artifact["sha256"])
        # The current Project is sample s0002: the study is CURRENT, and no sample is labelled HISTORICAL.
        self.assertNotIn("HISTORICAL", text)
        self.assertIn("| s0001 | PASS |", text)
        self.assertIn("| s0002 | PASS |", text)
        record = report["section"]["freshness"]
        self.assertEqual((record["freshness"], record["current_samples"], record["base_is_current"]),
                         ("CURRENT", ["s0002"], False))
        samples = {s["sample_id"]: s for s in report["section"]["samples"]}
        self.assertEqual(samples["s0002"]["freshness"]["freshness"], "CURRENT")
        self.assertNotIn("freshness", samples["s0001"])
        self.assertIn("samples that are the current Project: s0002", text)
        self.assertIn("PASS fraction: 2/3 of all requested samples", text)
        self.assertEqual(wc.read_json(out_dir / "report.json")["section"]["counts"]["requested"], 3)

    def test_report_with_caller_sections_and_artifacts(self):
        extra = wc.write_json(self.dir / "extra" / "reference.json", {"spot_radius_mm": 0.0165})
        out_dir = self.dir / "extra" / "report"
        report = br.build_report([self.dir / "study"], out_dir=out_dir, artifacts=[(extra, "reference check")],
                                 sections=[{"title": "Independent check", "lines": [
                                     "| quantity | value |", "| --- | --- |", "| spot | 0.0165 |", "",
                                     "Data: [reference.json](../reference.json)"]}])
        text = (out_dir / "report.md").read_text(encoding="utf-8")
        self.assertIn("## Independent check\n\n| quantity | value |", text)
        self.assertLess(text.index("## Diagnostics"), text.index("## Independent check"))
        self.assertLess(text.index("## Independent check"), text.index("## Artifacts"))
        roles = {a["role"]: a for a in report["artifacts"]}
        self.assertEqual(roles["reference check"]["path"], "../reference.json")
        self.assertEqual(roles["reference check"]["sha256"], wc.sha256_file(extra))
        self.assertEqual(wc.read_json(out_dir / "report.json")["sections"][0]["title"], "Independent check")
        for link in re.findall(r"\]\(([^)]+)\)", text):
            self.assertTrue((out_dir / link).exists(), link)
        with self.assertRaises(wc.WorkflowError) as caught:
            br.build_report([self.dir / "study"], out_dir=out_dir, artifacts=[(self.dir / "missing.csv", "x")])
        self.assertEqual(caught.exception.code, "ARTIFACT_NOT_FOUND")

    def test_runs_report_with_change_record(self):
        base = wc.write_json(self.dir / "rb.json", expander())
        edits = wc.write_json(self.dir / "re.json", [{"op": "set_target", "target_id": "spot_radius",
                                                      "changes": {"maximum": {"value": 10, "unit": "um"}}}])
        code, out, _err = invoke(ep.main, [str(base), "--edits", str(edits), "--out", str(self.dir / "rn.json"),
                                           "--run", str(self.dir / "rrun")])
        self.assertEqual((code, out["run"]["outcome"]), (1, "FAIL"))
        code, out, _err = invoke(br.main, [str(self.dir / "rrun"), str(self.dir / "study" / "samples" / "s0002" /
                                                                       "run"), "--changes",
                                           str(self.dir / "rn.changes.json"), "--out", str(self.dir / "rrep")])
        self.assertEqual((code, out["kind"]), (0, "runs"))
        text = (self.dir / "rrep" / "report.md").read_text(encoding="utf-8")
        self.assertIn("| 0 | set_target | target spot_radius | maximum | 0.02 | 0.01 |", text)
        for link in re.findall(r"\]\(([^)]+)\)", text):
            self.assertTrue((self.dir / "rrep" / link).exists(), link)


class CandidateTests(unittest.TestCase):
    def test_range_parsing_and_units(self):
        self.assertEqual(cc.parse_range("focal_length_mm=90..110"), ("focal_length_mm", {"min": 90.0, "max": 110.0,
                                                                                         "unit": None}))
        self.assertEqual(cc.parse_range("outer_diameter_mm=12.7.."), ("outer_diameter_mm", {"min": 12.7,
                                                                                           "max": None, "unit": None}))
        self.assertEqual(cc.parse_range("focal_length_mm=0.09..0.11m")[1]["unit"], "m")
        self.assertEqual(str(cc._limit("focal_length_mm", 0.09, "m")), "90.0")
        with self.assertRaises(wc.WorkflowError):
            cc.parse_range("focal_length_mm>90")
        with self.assertRaises(wc.WorkflowError) as caught:
            cc._limit("focal_length_mm", 1, "deg")
        self.assertEqual(caught.exception.code, "UNIT_INCOMPATIBLE")
        with self.assertRaises(wc.WorkflowError) as caught:
            cc._field("outer_dimensions_mm")
        self.assertEqual(caught.exception.code, "FIELD_UNKNOWN")

    @requires_engine
    def test_missing_catalog_is_a_clear_error(self):
        with TempDir() as empty:
            env = {**os.environ, "OPENSCI_CATALOG_DIR": str(empty), "OPENSCI_CATALOG_CHECK_INTERVAL": "0"}
            done = subprocess.run([sys.executable, *KIT, "candidates", "--category", "LENS"],
                                  capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual((done.returncode, done.stdout), (4, ""))
        self.assertEqual(json.loads(done.stderr)["error"]["code"], "CATALOG_NOT_AVAILABLE")

    @unittest.skipUnless(catalog_available(), "no public catalog release installed (os-optics catalog sync)")
    @requires_engine
    def test_catalog_query_is_filtered_sorted_and_bounded(self):
        result = cc.candidates(category="LENS", form="PLANO_CONVEX_LENS", wavelength_nm="780",
                               ranges={"focal_length_mm": {"min": 90, "max": 110}}, near=("focal_length_mm", 100),
                               limit=3)
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(len(result["rows"]), min(3, result["matched"]))
        self.assertEqual(result["omitted"], result["matched"] - len(result["rows"]))
        self.assertTrue(result["catalog_version"])
        values = [abs(float(r["focal_length_mm"]) - 100) for r in result["all_rows"]]
        self.assertEqual(values, sorted(values))
        self.assertTrue(all(90 <= float(r["focal_length_mm"]) <= 110 for r in result["all_rows"]))
        self.assertEqual(result["units"]["focal_length_mm"], "mm")
        none = cc.candidates(category="LENS", ranges={"focal_length_mm": {"min": 1e6}})
        self.assertEqual((none["status"], none["matched"], none["rows"]), ("NO_MATCH", 0, []))


if __name__ == "__main__":
    unittest.main()
