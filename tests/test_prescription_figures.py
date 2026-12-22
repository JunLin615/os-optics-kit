"""present prescription plots: exact graph edges, mm per pixel and the origin of every MTF minimum."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from os_optics_kit import compose_figures, mtf, present, presentation as pres
from os_optics_kit import prescription_figures as plots
from os_optics_kit import workflow_common as wc
from os_optics_kit.tree import api
from tests.workflow_fixtures import ROOT, TempDir, quiet_environment, requires_engine, requires_matplotlib


class EvidenceTests(unittest.TestCase):
    def test_graph_uses_one_relation_at_a_time(self):
        a, b, c, p, q, r, s, x, y = (char * 64 for char in "abc123456")
        snapshot = {"status": "COMPLETED", "nodes": [
            {"node_id": c, "project_hash": r, "parents": [b]},
            {"node_id": b, "project_hash": q, "parents": [a],
             "prescription": {"sha256": y, "parents": [s], "architecture": "Doublet"}},
            {"node_id": a, "project_hash": p, "parents": [],
             "prescription": {"sha256": x, "parents": []}}],
            "edges": [[c, b], [b, a]]}
        graph = plots._graph(snapshot, "node")
        self.assertEqual(graph["edges"], snapshot["edges"])
        self.assertEqual(graph["order"], [a, b, c])
        rx = plots._graph(snapshot, "prescription")
        self.assertEqual(rx["edges"], [[y, s]])  # no inferred x -> y
        self.assertTrue(rx["records"][s]["unlisted"])
        self.assertEqual(rx["unknown_prescription"], [c])
        with self.assertRaises(pres.PresentationError):
            plots._graph({**snapshot, "edges": [[c, a]]}, "node")
        snapshot["nodes"][-1]["parents"] = [b]
        snapshot["edges"].append([a, b])
        with self.assertRaisesRegex(pres.PresentationError, "cycle"):
            plots._graph(snapshot, "node")

    def test_unusable_values_never_become_minima(self):
        series = {"run_execution": "COMPLETED", "analysis": {"execution_outcome": "COMPLETED"},
                  "not_analysed": [], "rows": [], "curves": []}
        for direction in ("tangential", "sagittal"):
            series["curves"].append({"line_id": "SRC#0", "direction": direction, "value_kind": "EXACT"})
            for f in (0, 20, 40):
                series["rows"].append({"field": "SRC#0", "direction": direction, "wavelength_nm": 550,
                                       "frequency_cyc_per_mm": f, "mtf": 1 - f / 40, "mtf_status": "KNOWN"})
        series["rows"][4].update(mtf=None, mtf_status="BEYOND_NYQUIST")
        pts = plots._envelope(series, [0, 10, 20, 40])
        self.assertEqual([p["minimum"] for p in pts], [1, None, None, 0])
        self.assertEqual(pts[1]["invalid"][0]["reason"], "FREQUENCY_NOT_SAMPLED")
        self.assertEqual(pts[2]["invalid"][0]["reason"], "BEYOND_NYQUIST")
        for change in ({"not_analysed": [{"reason": "NO_ARRIVAL"}]}, {"run_execution": "PARTIAL"}):
            self.assertIsNone(plots._envelope({**series, **change}, [0])[0]["minimum"])
        for status in ("UNKNOWN", "OUT_OF_MODEL_SCOPE", "NOT_CONVERGED"):
            series["rows"][0].update(mtf_status=status)
            point = plots._envelope(series, [0])[0]
            self.assertIsNone(point["minimum"])
            self.assertEqual(point["invalid"][0]["reason"], status)
        series["rows"][0].update(mtf_status="KNOWN")
        series["curves"][0]["value_kind"] = "OUTSIDE_MODEL"
        self.assertIsNone(plots._envelope(series, [0])[0]["minimum"])

    def test_table_is_a_dependency(self):
        spec = {"kind": "plot", "type": "mtf-envelope", "series": [{"source": "a", "table": "t"}]}
        self.assertEqual(present.references(spec), (["a", "t"], []))
        self.assertTrue(plots.PLOTS.keys() <= present.settings_document()["assets"]["plot"]["type"].keys())

    @requires_matplotlib
    def test_gap_marker_sits_below_a_true_zero_and_breaks_the_curve(self):
        from math import isnan

        theme = pres.resolve_theme()
        ctx = present.BuildContext({"sources": {"a": {}, "table": {}, "second": {}}}, ".", ".")
        entry = {"source": "a", "label": "Test", "project_hash": "a" * 64, "table": "table",
                 "analysis": {"execution_outcome": "COMPLETED", "monitor": "image"},
                 "run_execution": "COMPLETED", "run_issues": [], "analysis_issues": [{"code": "test"}],
                 "curves": [], "not_analysed": [],
                 "points": [{"frequency_cyc_per_mm": 10, "minimum": 0.5, "invalid": []},
                            {"frequency_cyc_per_mm": 20, "minimum": None, "invalid": [{"reason": "UNKNOWN"}]},
                            {"frequency_cyc_per_mm": 30, "minimum": 0, "invalid": []}]}
        with compose_figures.drawing(theme) as plt:
            fig = compose_figures.new_figure(plt, theme)
            self.addCleanup(plt.close, fig)
            plots._draw_envelopes(fig, {"series": [entry, {**entry, "table": "second"}]}, theme, ctx)
            gap, curve, _, second, _ = fig.axes[0].lines
            self.assertNotEqual(curve.get_color(), second.get_color())
            self.assertGreater(second.get_markersize(), curve.get_markersize())
            self.assertEqual(list(gap.get_xdata()), [20])
            self.assertLess(gap.get_ydata()[0], 0)
            self.assertTrue(isnan(curve.get_ydata()[1]))
            self.assertEqual(curve.get_ydata()[2], 0)
            self.assertEqual(curve.get_linestyle(), "--")

    @requires_matplotlib
    def test_overview_keeps_every_point_even_when_labels_are_sparse(self):
        with TempDir() as root:
            nodes = []
            for i in range(48):
                nodes.append({"node_id": wc.canonical_digest(i), "label": f"step-{i}",
                              "parents": [nodes[i - 1]["node_id"]] if i else [],
                              "project_hash": wc.canonical_digest({"project": i})})
            edges = [[node["node_id"], node["parents"][0]] for node in nodes[1:]]
            wc.write_json(root / "log.json", {"status": "COMPLETED", "nodes": nodes, "edges": edges})
            spec = pres.default_spec()
            spec["sources"]["history"] = {"kind": "node-log", "path": "../log.json"}
            spec["assets"] = [{"id": "history", "kind": "plot", "type": "lineage", "source": "history"}]
            file = root / "show" / pres.SPEC_FILE
            pres.save_spec(spec, file)
            result = present.build(file, quiet=True, gallery=False)
            self.assertEqual(result["status"], "COMPLETED", result["missing"])
            data = wc.read_json(root / "show/assets/history/data.json")
            self.assertEqual(data["edges"], edges)
            self.assertEqual(set(data["positions"]), {n["node_id"] for n in nodes})
            self.assertEqual(data["labelled"], [nodes[-1]["node_id"]])
            self.assertTrue(all(data["positions"][c][0] > data["positions"][p][0] for c, p in edges))

    def test_refuse_file_in_managed_output_even_on_a_bad_pin(self):
        with TempDir() as root:
            path = root / "assets/x/log.json"
            wc.write_json(path, {})
            spec = pres.default_spec()
            spec["sources"]["log"] = {"kind": "node-log", "path": "assets/x/log.json", "sha256": "0" * 64}
            spec["assets"] = [{"id": "x", "kind": "plot", "type": "lineage", "source": "log"}]
            pres.save_spec(spec, root / pres.SPEC_FILE)
            with self.assertRaisesRegex(pres.PresentationError, "overlaps"):
                present.build(root / pres.SPEC_FILE, quiet=True, gallery=False)
            self.assertEqual(wc.read_json(path), {})


@requires_engine
@requires_matplotlib
class BuildTests(unittest.TestCase):
    """One small, catalog-free run and its saved three-line analysis. No rendering browser or external files."""

    @classmethod
    def setUpClass(cls):
        from os_optics.local import run_optical_project

        quiet_environment()
        tmp = TempDir()
        cls.base = tmp.__enter__()
        cls.addClassCleanup(tmp.__exit__, None, None, None)
        project = ROOT / "cases" / "achromatic-imaging" / "project.json"
        other = ROOT / "cases" / "sonnar-telephoto-lens" / "project.json"
        run_optical_project(wc.read_json(project), output_dir=cls.base / "run")
        request = {"fields": ["SRC"], "launch_grid": 40, "frequencies_cyc_per_mm": [0, 10, 20, 40],
                   "psf_samples": 128, "psf_half_width_um": 80}
        mtf.analyse(cls.base / "mtf", run=cls.base / "run", monitor="image", request=request, figures=False)
        cls.first = api.commit(project, workspace=cls.base, branch="base")
        cls.last = api.commit(other, workspace=cls.base, branch="compare", parents=["base"])
        wc.write_json(cls.base / "history.json", api.log(all=True, graph=True, workspace=cls.base))
        wc.write_json(cls.base / "other.json", wc.read_json(other))

    def setUp(self):
        self.out = self.base / self._testMethodName
        self.spec = pres.default_spec()
        self.spec["sources"] = {"a": {"path": "../run", "label": "Nominal"},
                                "b": {"path": "../other.json", "kind": "project"},
                                "log": {"path": "../history.json", "kind": "node-log"},
                                "m": {"path": "../mtf", "kind": "mtf"}}
        self.spec["assets"] = [
            {"id": "history", "kind": "plot", "type": "lineage", "source": "log"},
            {"id": "geometry", "kind": "plot", "type": "sections", "sources": ["a", "b"]},
            {"id": "mtf", "kind": "plot", "type": "mtf-envelope", "series": [{"source": "a", "table": "m"}]}]

    def build(self):
        spec_file = self.out / pres.SPEC_FILE
        pres.save_spec(self.spec, spec_file)
        return present.build(spec_file, quiet=True, gallery=False)

    def test_build_from_saved_sources(self):
        from os_optics.results import RunResults

        scales = []
        save = compose_figures.save_figure

        def capture(fig, out, name, theme):
            if name == "geometry":
                for ax in fig.axes:
                    origin, one = ax.transData.transform([(0, 0), (1, 1)])
                    scales.extend(one - origin)
            return save(fig, out, name, theme)

        with patch.object(RunResults, "imaging", side_effect=AssertionError("unexpected analysis")), \
                patch.object(compose_figures, "save_figure", capture):
            result = self.build()
        self.assertEqual(result["counts"]["written"], 3, result["missing"])
        self.assertEqual(self.build()["counts"]["reused"], 3)
        assets = self.out / "assets"
        graph = wc.read_json(assets / "history/data.json")
        self.assertEqual(graph["edges"], [[self.last["node_id"], self.first["node_id"]]])
        self.assertEqual(graph["sha256"], wc.sha256_file(self.base / "history.json"))
        self.assertNotIn("workspace", graph)
        panels = wc.read_json(assets / "geometry/data.json")["panels"]
        self.assertEqual([p["project_hash"] for p in panels], [self.first["project_hash"], self.last["project_hash"]])
        self.assertEqual(len(scales), 4)
        self.assertGreater(min(scales), 0)
        self.assertAlmostEqual(min(scales), max(scales))
        index = wc.read_json(self.out / pres.MANIFEST_FILE)["assets"]
        self.assertAlmostEqual(index[1]["details"]["pixels_per_mm"], scales[0])
        series = wc.read_json(assets / "mtf/data.json")["series"][0]
        self.assertEqual(series["project_hash"], self.first["project_hash"])
        self.assertEqual(series["hashes"]["sha256"], wc.sha256_file(self.base / "mtf/mtf.csv"))
        rows = mtf.read_csv(self.base / "mtf/mtf.csv")
        self.assertEqual(len(series["points"]), 4)
        for point in series["points"]:
            group = [r for r in rows if r["frequency_cyc_per_mm"] == point["frequency_cyc_per_mm"]]
            self.assertEqual(point["minimum"], min(r["mtf"] for r in group))
            self.assertTrue(any(r["mtf"] == point["minimum"] and
                                all(r[k] == v for k, v in point["limiting"].items()) for r in group))
        for name in ("mtf", "geometry"):
            svg = (assets / name / f"{name}.svg").read_text(encoding="utf-8")
            self.assertIn(self.first["project_hash"][:10], svg)
            self.assertIn("Nominal", svg)

    def test_reused_inputs_are_checked_again(self):
        import shutil

        self.spec["assets"] = self.spec["assets"][2:]
        folder = self.base / "edited"
        shutil.copytree(self.base / "mtf", folder)
        self.spec["sources"]["m"]["path"] = "../edited"
        self.assertEqual(self.build()["status"], "COMPLETED")
        csv = folder / "mtf.csv"
        rows = mtf.read_csv(csv)
        rows[0]["mtf"] = 0
        mtf.write_csv(csv, rows)
        self.assertEqual(self.build()["missing"][0]["code"], "SOURCE_HASH_MISMATCH")
        self.assertFalse((self.out / "assets/mtf/mtf.png").exists())
        shutil.copyfile(self.base / "mtf/mtf.csv", csv)
        imaging = wc.read_json(folder / "imaging.json")
        imaging["identity"]["physical"]["run_result_hash"] = "0" * 64
        wc.write_json(folder / "imaging.json", imaging)
        self.assertEqual(self.build()["missing"][0]["code"], "IMAGING_RUN_MISMATCH")
        self.spec["sources"]["m"]["sha256"] = "0" * 64
        self.assertEqual(self.build()["missing"][0]["code"], "SOURCE_HASH_MISMATCH")

    def test_truncated_snapshot_and_missing_prescriptions(self):
        snapshot = api.log(all=True, graph=True, limit=1, workspace=self.base)
        wc.write_json(self.base / "recent.json", snapshot)
        self.spec["sources"]["log"]["path"] = "../recent.json"
        self.spec["assets"] = [self.spec["assets"][0],
                               {"id": "files", "kind": "plot", "type": "lineage", "source": "log",
                                "relation": "prescription"}]
        self.assertEqual(self.build()["status"], "COMPLETED")
        graph = wc.read_json(self.out / "assets/history/data.json")
        self.assertEqual(graph["truncated"], 1)
        self.assertTrue(graph["records"][self.first["node_id"]]["unlisted"])
        rx = wc.read_json(self.out / "assets/files/data.json")
        self.assertEqual(rx["edges"], [])
        self.assertEqual(rx["unknown_prescription"], [self.last["node_id"]])

    def test_replaced_run_project_invalidates_existing_plot(self):
        import shutil

        self.spec["assets"] = [self.spec["assets"][1]]
        run = self.base / "replaced"
        shutil.copytree(self.base / "run", run)
        self.spec["sources"]["a"]["path"] = "../replaced"
        self.assertEqual(self.build()["status"], "COMPLETED")
        shutil.copyfile(self.base / "other.json", run / "project.json")
        result = self.build()
        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertIn(result["missing"][0]["code"], ("SOURCE_UNREADABLE", "SOURCE_HASH_MISMATCH"))
        self.assertFalse((self.out / "assets/geometry/geometry.png").exists())
