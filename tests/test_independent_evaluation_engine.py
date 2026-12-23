"""The default reader on real Projects: the installed Engine's verdicts, and no diffraction where the Kit has none."""

from __future__ import annotations

from copy import deepcopy
import importlib
import json
import unittest
from unittest.mock import patch

from tests.test_independent_evaluation import Case, rehearsal
from tests.test_study_assemblies import PROBE, need_snapshot
from tests.workflow_fixtures import ROOT, requires_engine

from os_optics_kit import independent_evaluation as ie, workflow_common as wc
from os_optics_kit.independent_evaluation import __main__ as cli, clearance, kit_reader
from os_optics_kit.independent_evaluation.contract import check_reading
from os_optics_kit.independent_evaluation.kit_reader import KitReader

MEASURE = "os_optics_kit.study.imaging.acquire:measure"
PRODUCER = {"kind": "engine", "name": "os-optics", "revision": "0" * 40, "wheel_sha256": "0" * 64}


class MappingTests(unittest.TestCase):
    def test_gates_become_codes_without_the_name_of_a_body(self):
        gates = {"efl": "FAIL", "glass/ttl": "FAIL", "f003/illumination": "FAIL", "new-gate": "FAIL", "ttl": "PASS",
                 "air/rear": "FAIL"}
        self.assertEqual(kit_reader.reasons(gates, "FAIL"),
                         ["AIR_GAP", "EFL", "GLASS_THICKNESS", "ILLUMINATION", "OTHER_REQUIREMENT"])

    def test_another_imaging_interface_is_not_used(self):
        real = importlib.import_module

        def load(name, *args):
            if name.startswith("os_optics_kit.study.imaging"):
                return type("M", (), {"API": "os-optics-kit.common-plane.v9"})
            return real(name, *args)

        with patch.object(kit_reader.importlib, "import_module", load):
            self.assertIsNone(kit_reader.imaging())


def late_veto(shift):
    """Two grids that disagree and a confirmed obstruction at the third."""
    row = position(shift, None, status="PHYSICAL_VETO", gate={"transmission": "FAIL"})
    return {**row, "levels": [{"samples": n} for n in (64, 128, 256)], "comparisons": [{"converged": False}]}


def position(shift, mtf, *, status="CONVERGED", ttl=95.0, gate=None):
    """One position in the shape of the common-plane study, reduced to what the reader uses."""
    gates = {"ttl": "PASS", **(gate or {})}
    levels, comparisons = [], []
    if status == "CONVERGED":
        gates["axis/x/mtf"] = "PASS" if mtf >= 0.2 else "FAIL"
        raw = {"f_eff_mm": 50.0, "f_number": 2.8, "fields": [
            {"mtf": [mtf, mtf + 0.1], "relative_illumination": 1.0, "distortion": 0.0},
            {"mtf": [mtf + 0.1, mtf + 0.2], "relative_illumination": 0.6, "distortion": 0.01}]}
        levels, comparisons = [{"samples": n, "raw": raw} for n in (64, 128)], [{"converged": True}]
    states = set(gates.values())
    outcome = "FAIL" if "FAIL" in states else "UNKNOWN" if "UNKNOWN" in states else "PASS"
    return {"shift_mm": shift, "ttl_mm": str(ttl + shift), "rear_mm": "20", "min_mtf": mtf if levels else None,
            "limiting": "axis/x" if levels else None, "gates": gates, "status": status, "outcome": outcome,
            "reason": None, "levels": levels, "comparisons": comparisons}


class AdapterTests(Case):
    """The imaging study replaced by a stub with its interface. The real study is a separate check."""

    condition = {**rehearsal.condition("compact", "development", 1, count=2),
                 "profile": {"target_max_ttl_mm": 95, "target_min_mtf": 0.4},
                 "materials": {"version": "2026-01-01.1", "sha256": "a" * 64}}

    def reader(self, rows, optimum="KNOWN", refused=None):
        by_shift = {row["shift_mm"]: row for row in rows}

        def prepare(*_):
            if refused:
                raise wc.WorkflowError(refused, "refused")
            return {}

        def focus(assembly, steps, source, answer, shifts_mm=None):
            self.assertEqual(shifts_mm, [-0.012, 0.0, 0.012])  # the profile declares no travel, the condition does
            usable = [r for r in rows if r["min_mtf"] is not None and r["gates"]["ttl"] == "PASS"]
            best = max(usable, key=lambda r: r["min_mtf"], default=None)
            states = {r["outcome"] for r in rows}
            outcome = next(s for s in ("PASS", "NOT_ASSESSED", "UNKNOWN", "FAIL") if s in states)
            low = best and best["min_mtf"]
            return {"positions": rows, "selected": best, "outcome": outcome, "optimum": optimum, "reasons": [],
                    "best_mtf_bounds": [low, low if optimum == "KNOWN" else None if optimum == "INFEASIBLE" else 1.0]}

        space = kit_reader.SimpleNamespace
        api = space(
            prescription=space(prepare=prepare),
            assemblies=space(assemble=lambda _, table, i: {"sample_id": f"{i:064x}" if table else "nominal",
                                                          "project_sha256": "b" * 64}),
            measurement=space(evaluate=lambda _, shift, source, answer: by_shift[shift]), focus=space(focus=focus),
            profile=space(fields=lambda _: [{"id": "axis", "r": 0, "azimuth_deg": 0},
                                            {"id": "edge", "r": 1, "azimuth_deg": 90}]))
        for name, value in (("imaging", lambda: api), ("_paraxial", lambda *_: 50.0)):
            patcher = patch.object(kit_reader, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        checked = patch.object(kit_reader.wc, "check", lambda project: {"ok": True, "project": project})
        checked.start()
        self.addCleanup(checked.stop)
        return KitReader(PRODUCER)

    def unit(self, *args, **kwargs):
        return check_reading(self.reader(*args, **kwargs).unit({}, self.condition, 1), self.condition, unit=True)

    def nominal(self, row, **kwargs):
        return check_reading(self.reader([row], **kwargs).nominal({}, self.condition), self.condition, unit=False)

    def test_the_nominal_target_is_judged_at_its_exact_limits(self):
        at_limit = self.nominal(position(0.0, 0.4))
        self.assertEqual((at_limit["outcome"], at_limit["target"], at_limit["status"]), ("PASS", "PASS", "MEASURED"))
        values = at_limit["original"]["values"]
        self.assertEqual((values["f_eff_mm"], values["min_relative_illumination"], values["max_distortion"]),
                         (50.0, 0.6, 0.01))
        self.assertEqual(at_limit["original"]["worst"], {"field": "axis", "r": 0, "azimuth_deg": 0, "axis": "x"})
        self.assertEqual(self.nominal(position(0.0, 0.3))["target"], "FAIL")
        self.assertEqual(self.nominal(position(0.0, 0.5, ttl=95.01))["target"], "FAIL")
        unsupported = self.nominal(position(0.0, None, status="UNSUPPORTED", gate={"measurement": "UNKNOWN"}))
        self.assertEqual((unsupported["status"], unsupported["target"], unsupported["reasons"]),
                         ("UNSUPPORTED", "UNKNOWN", ["MEASUREMENT_UNAVAILABLE"]))
        too_long = position(0.0, None, status="UNSUPPORTED", ttl=95.01, gate={"measurement": "UNKNOWN"})
        missed = self.nominal(too_long)  # the length is a fact of the prescription, the image stays unread
        self.assertEqual((missed["status"], missed["outcome"], missed["target"]), ("UNSUPPORTED", "UNKNOWN", "FAIL"))
        unread = self.nominal({**too_long, "ttl_mm": None})
        self.assertEqual((unread["target"], unread["original"]["values"]["ttl_mm"]), ("UNKNOWN", None))
        self.assertEqual(self.nominal({**position(0.0, 0.5), "ttl_mm": None})["target"], "UNKNOWN")
        veto = self.nominal(position(0.0, None, status="PHYSICAL_VETO", gate={"glass/lens": "FAIL"}))
        self.assertEqual((veto["status"], veto["target"], veto["reasons"]),
                         ("PHYSICAL_VETO", "FAIL", ["GLASS_THICKNESS"]))

    def test_a_unit_keeps_its_original_and_best_positions(self):
        row = self.unit([position(-0.012, 0.1), position(0.0, 0.15), position(0.012, 0.3)])
        self.assertEqual((row["status"], row["outcome"], row["original"]["outcome"]), ("MEASURED", "PASS", "FAIL"))
        moved = row["compensated"]
        self.assertEqual((moved["shift_mm"], moved["at_limit"], moved["certainty"]), (0.012, True, "KNOWN"))
        self.assertEqual(row["numerical"], {"converged": True, "pupil_samples": [64, 128], "positions": {
            "planned": 3, "measured": 3, "vetoed": 0, "unknown": 0, "unreached": 0}})
        self.assertEqual([d["axes"] for d in row["grid"]["directions"]], [["x", "y"], ["radial", "perpendicular"]])
        self.assertEqual([(p["shift_mm"], p["pupil_samples"], p["mtf"][0][0]) for p in row["grid"]["positions"]],
                         [(-0.012, 128, 0.1), (0.0, 128, 0.15), (0.012, 128, 0.3)])

    def test_one_pupil_density_is_measured_without_a_claim_of_convergence(self):
        single = {**position(0.0, 0.4), "status": "MEASURED", "comparisons": []}
        single["levels"] = single["levels"][:1]
        row = self.nominal(single)
        self.assertEqual((row["status"], row["outcome"], row["target"]), ("MEASURED", "PASS", "PASS"))
        self.assertEqual((row["numerical"]["converged"], row["numerical"]["pupil_samples"]), (None, [64]))

    def test_a_profile_without_limits_is_measured_and_undecided(self):
        def free(shift, mtf):
            row = position(shift, mtf)
            return {**row, "gates": {"ttl": "PASS"}, "outcome": "NOT_ASSESSED"}

        nominal = self.nominal(free(0.0, 0.45))
        self.assertEqual((nominal["status"], nominal["outcome"], nominal["reasons"], nominal["target"]),
                         ("MEASURED", "UNKNOWN", ["NO_LIMIT_DECLARED"], "UNKNOWN"))
        self.assertEqual(nominal["original"]["values"]["min_mtf"], 0.45)
        self.assertEqual(self.nominal(free(0.0, 0.3))["target"], "FAIL")  # below the declared target
        rows = [free(-0.012, 0.1), free(0.0, 0.15), free(0.012, 0.3)]
        unit = self.unit(rows)
        moved = unit["compensated"]
        self.assertEqual((unit["status"], unit["outcome"], unit["reasons"]), ("MEASURED", "UNKNOWN", ["NO_LIMIT_DECLARED"]))
        self.assertEqual((moved["shift_mm"], moved["certainty"], moved["best_mtf_bounds"]), (0.012, "UNKNOWN", [0.3, 0.3]))
        veto = position(0.012, None, status="PHYSICAL_VETO", gate={"solids": "FAIL"})
        self.assertEqual(self.unit([*rows[:2], veto])["outcome"], "UNKNOWN")

    def test_units_without_a_full_reading(self):
        open_ = position(0.012, None, status="UNKNOWN", gate={"convergence": "UNKNOWN"})
        known = self.unit([position(-0.012, 0.1), position(0.0, 0.3), open_], optimum="UNKNOWN")
        self.assertEqual((known["outcome"], known["compensated"]["best_mtf_bounds"]), ("PASS", [0.3, 1.0]))
        undecided = self.unit([position(-0.012, 0.1), position(0.0, 0.1), open_], optimum="UNKNOWN")
        self.assertEqual((undecided["status"], undecided["outcome"], undecided["reasons"]),
                         ("UNKNOWN", "UNKNOWN", ["NOT_CONVERGED"]))
        veto = [position(s, None, status="PHYSICAL_VETO", gate={"ttl": "FAIL"}) for s in (-0.012, 0.0, 0.012)]
        blocked = self.unit(veto, optimum="INFEASIBLE")
        self.assertEqual((blocked["status"], blocked["outcome"], blocked["reasons"]),
                         ("PHYSICAL_VETO", "FAIL", ["TTL"]))

    def test_a_veto_after_grids_that_disagree_is_still_a_veto(self):
        nominal = self.nominal(late_veto(0.0))
        self.assertEqual((nominal["status"], nominal["target"], nominal["reasons"]),
                         ("PHYSICAL_VETO", "FAIL", ["OBSTRUCTED"]))
        self.assertIsNone(nominal["numerical"]["converged"])
        unit = self.unit([position(-0.012, 0.1), position(0.0, 0.3), late_veto(0.012)])
        self.assertEqual((unit["status"], unit["outcome"], unit["compensated"]["certainty"]),
                         ("MEASURED", "PASS", "KNOWN"))
        self.assertEqual(unit["numerical"]["positions"], {
            "planned": 3, "measured": 2, "vetoed": 1, "unknown": 0, "unreached": 0})
        self.assertTrue(unit["numerical"]["converged"])
        blocked = self.unit([late_veto(s) for s in (-0.012, 0.0, 0.012)], optimum="INFEASIBLE")
        self.assertEqual((blocked["status"], blocked["outcome"]), ("PHYSICAL_VETO", "FAIL"))

    def test_a_grid_that_does_not_converge_is_unknown(self):
        open_ = {**position(0.0, None, status="UNKNOWN", gate={"convergence": "UNKNOWN"}),
                 "levels": [{"samples": n} for n in (64, 128)], "comparisons": [{"converged": False}]}
        row = self.nominal(open_)
        self.assertEqual((row["status"], row["outcome"], row["target"]), ("UNKNOWN", "UNKNOWN", "UNKNOWN"))
        self.assertIs(row["numerical"]["converged"], False)

    def test_a_refused_prescription_is_not_a_failed_one(self):
        for code, status in (("IMAGING_UNSUPPORTED", "UNSUPPORTED"), ("IMAGING_INVALID", "UNKNOWN")):
            with self.subTest(code):
                self.assertEqual(self.unit([], refused=code)["status"], status)


#: The public bench measurement of docs/en/imaging-study.md, with a batch and at a density cheap enough for a test.
BENCH = {"schema": "os-optics-kit.imaging-task.v1", "task": "bench", "wavelengths_nm": [486.13, 587.56, 656.27],
         "incident_weights": [0.25, 0.5, 0.25], "chief_nm": 587.56, "field_radii": [0, 1], "azimuths_deg": [0],
         "image_sign": 1, "pupil_samples": [16], "f0_mm": 22.27, "height_mm": 2, "frequency_cyc_per_mm": 50,
         "sigma": {"air_mm": 0.003, "decenter_mm": 0.003, "tilt_rad": 0.0005}}
CATALOG = "2026-12-03.1"


def unanswered(request):
    """A measurement function that is asked and has no reading."""
    spec = request["labels"]["imaging"]
    return {**{k: spec[k] for k in ("api", "model", "producer", "units", "pupil_samples")}, "seconds": 0.0,
            "request_hash": request["request_hash"], "status": "UNKNOWN", "reason": "asked"}


@requires_engine
class ImagingStudyTests(Case):
    """The reader on the Kit's own common-plane study, with invented receipts and with the installed Engine."""

    def setUp(self):
        super().setUp()
        need_snapshot(CATALOG)
        from os_optics import catalog
        from os_optics_kit.study.imaging import import_prescription

        self.materials = {"version": CATALOG, "sha256": catalog.release_bytes(CATALOG)[0].sha256}
        lens = import_prescription(PROBE.with_suffix(".zmx"), BENCH, CATALOG)["project"]
        wc.write_json(self.root / "in" / "p1" / "project.json", ie.clear(lens))

    def condition(self, steps=1, count=2, **changes):
        from os_optics_kit.study.imaging.assemblies import batch

        profile = {**BENCH, **changes}
        table = batch(profile, "development", "bench", 3, count=count)
        return {"task": {"id": "bench", "revision": "1"}, "profile": profile, "materials": self.materials,
                "batch": {"namespace": "development", "count": count, "table": table},
                "compensation": {"half_stroke_um": 60, "steps_per_side": steps}, "min_passes": 1}

    def evaluated(self, conditions, producer, measure):
        manifest = {**rehearsal.manifest(conditions, [("p1", name) for name in conditions]), "producer": producer,
                    "software": ie.software()}
        reader = KitReader(producer, measure=measure)
        ie.create(manifest, self.root / "in", self.root / "e", reader)
        self.assertEqual(ie.run(self.root / "e", reader, max_steps=2)["status"], "INCOMPLETE")
        self.assertEqual(ie.run(self.root / "e", reader)["status"], "COMPLETED")
        return {name: ie.result(self.root / "e", "p1", name) for name in conditions}

    def test_a_profile_without_limits_is_no_error(self):
        from scripts.common_plane_fixture import SYNTHETIC, measured

        found = self.evaluated({"free": self.condition(), "limited": self.condition(base_min_mtf=0.1),
                                "travel": self.condition(half_stroke_um=60)}, SYNTHETIC, measured)
        for name in ("free", "travel"):
            row = found[name]
            readings = [row["nominal"], *row["units"]]
            self.assertEqual({(r["status"], r["outcome"], *r["reasons"]) for r in readings},
                             {("MEASURED", "UNKNOWN", "NO_LIMIT_DECLARED")})
            self.assertEqual((row["robust"]["gate"], row["robust"]["pass_bounds"]), ("UNKNOWN", [0, 2]))
            self.assertAlmostEqual(row["units"][0]["compensated"]["values"]["min_mtf"], 1 / 3)
        self.assertEqual((found["limited"]["robust"]["gate"], found["limited"]["units"][0]["outcome"]), ("PASS", "PASS"))
        self.assertEqual([u["sample"] for u in found["free"]["units"]], [u["sample"] for u in found["limited"]["units"]])
        report = ie.compare(self.root / "e", "free", "travel")
        self.assertEqual((report["state"], report["not_comparable"]), ("UNRESOLVED", ["profile.half_stroke_um"]))

    def test_a_glass_under_another_name_does_not_speak_for_the_lens(self):
        """The release knows a glass by its name. A copy with another name or other data is refused by itself."""
        good = wc.read_json(self.root / "in" / "p1" / "project.json")
        name = good["model_materials"][0]["material_id"]
        sha = lambda document: wc.sha256_bytes(wc.json_text(document).encode())  # noqa: E731
        copies = [json.loads(json.dumps(good).replace(json.dumps(name), f'"GLASS-{i}"')) for i in range(40)]
        # The Project with the smaller digest speaks for equal ones, so try a copy on either side of the original.
        before, after = (next(c for c in copies if (sha(c) < sha(good)) is side) for side in (True, False))
        altered, words = deepcopy(good), deepcopy(good)
        altered["model_materials"][0]["dispersion"]["b"][0] = "1.1"
        words["model_materials"][0]["display_name"] = "another word"
        documents = {"p1": good, "p2": before, "p3": after, "p4": altered, "p5": words}
        for key, document in documents.items():
            wc.write_json(self.root / "in" / key / "project.json", document)
        condition = {**self.condition(), "batch": None, "compensation": None, "min_passes": None}
        manifest = {**rehearsal.manifest({"n": condition}, [(key, "n") for key in documents]), "producer": PRODUCER,
                    "software": ie.software(), "keys": "OPAQUE"}
        reader = KitReader(PRODUCER, measure=unanswered)
        ie.create(manifest, self.root / "in", self.root / "e", reader)
        ie.run(self.root / "e", reader)
        found = {key: ie.result(self.root / "e", key, "n") for key in documents}
        self.assertEqual({key: (row["nominal"]["reasons"], row["checks"]["materials"]) for key, row in found.items()}, {
            "p1": (["MEASUREMENT_UNAVAILABLE"], "VERIFIED"), "p5": (["MEASUREMENT_UNAVAILABLE"], "VERIFIED"),
            "p2": (["PRESCRIPTION_REFUSED"], "UNCHECKED"), "p3": (["PRESCRIPTION_REFUSED"], "UNCHECKED"),
            "p4": (["CATALOG_MISMATCH", "PRESCRIPTION_REFUSED"], "UNCHECKED")})
        self.assertEqual(len({found[key]["identity"]["physical_key"] for key in ("p1", "p2", "p3", "p5")}), 1)
        self.assertEqual(found["p1"]["evaluation"], found["p5"]["evaluation"])

    def test_the_installed_engine_measures_through_the_public_function(self):
        """One real lens, one assembly and three sensor positions. Too coarse to qualify anything."""
        from os_optics_kit.study.imaging import acquire

        if not acquire.supported():
            self.skipTest("needs an Engine with the public sensor-imaging report")
        producer = {**PRODUCER, "name": wc.engine_identity()["engine_build_id"]}
        found = self.evaluated({"few": self.condition(count=1, base_min_mtf=0.01),
                                "more": self.condition(count=1, base_min_mtf=0.01, field_radii=[0, 0.5, 1])},
                               producer, cli.named(MEASURE))
        for row in found.values():
            self.assertFalse(row["synthetic"])
            self.assertEqual({r["status"] for r in (row["nominal"], *row["units"])}, {"MEASURED"})
            self.assertEqual(row["checks"]["materials"], "VERIFIED")
            self.assertEqual(row["coverage"]["positions"], {
                "planned": 4, "reached": 4, "measured": 4, "vetoed": 0, "unknown": 0})
        report = ie.compare(self.root / "e", "few", "more")
        self.assertEqual((report["varied"], report["not_comparable"]), (["FIELDS"], []))
        design = report["prescriptions"]["p1"]
        self.assertEqual((design["units"]["paired"], design["grid"]["positions"]), (1, 4))
        # Common directions are measured alike. Only a new worst direction can move a minimum.
        self.assertEqual(design["open"], [])


@requires_engine
class InstalledEngineTests(Case):
    def project(self):
        return wc.read_json(ROOT / "cases" / "achromatic-imaging" / "project.json")

    def overlapping(self):
        """A valid document whose two optical bodies share volume."""
        project = self.project()
        second = deepcopy(next(c for c in project["components"] if c.get("optical_model_id")))
        second["instance_id"] = "SECOND"
        second["nominal_pose"]["position_mm"][0] += 0.5
        project["components"].append(second)
        return project

    def test_a_real_import_vetoes_only_what_the_engine_confirms(self):
        broken = self.project()
        next(c for c in broken["components"] if c.get("optical_model_id"))["optical_model_id"] = "missing"
        for key, project in {"good": self.project(), "overlap": self.overlapping(), "broken": broken}.items():
            wc.write_json(self.root / "in" / key / "project.json", project)
        condition = {**rehearsal.condition("wide", "development", 4, count=2), "profile": {"chief_nm": 587.56}}
        manifest = {**rehearsal.manifest({"c": condition}, [(k, "c") for k in ("good", "overlap", "broken")]),
                    "producer": PRODUCER, "software": ie.software()}
        reader = KitReader(PRODUCER)
        with patch.object(kit_reader, "imaging", lambda: None):
            ie.create(manifest, self.root / "in", self.root / "e", reader)
            self.assertEqual(ie.run(self.root / "e", reader)["status"], "COMPLETED")
        good, overlap, unread = (ie.result(self.root / "e", key, "c") for key in ("good", "overlap", "broken"))

        self.assertEqual((good["nominal"]["status"], good["nominal"]["reasons"]),
                         ("UNSUPPORTED", ["DIFFRACTION_UNAVAILABLE"]))
        self.assertEqual(good["joint"]["delivery"], "UNKNOWN")
        self.assertIsNone(good["nominal"]["original"]["values"]["min_mtf"])
        self.assertAlmostEqual(good["nominal"]["original"]["values"]["paraxial_efl_mm"], self.efl(), places=9)
        self.assertEqual(good["identity"]["project_hash"], wc.check(self.project())["project_hash"])

        self.assertEqual((overlap["nominal"]["status"], overlap["joint"]["delivery"]), ("PHYSICAL_VETO", "FAIL"))
        self.assertIn("OPTICAL_BODIES_OVERLAP", overlap["nominal"]["reasons"])
        self.assertIsNotNone(overlap["nominal"]["evidence_sha256"])

        self.assertEqual((unread["nominal"]["status"], unread["joint"]["delivery"]), ("UNKNOWN", "UNKNOWN"))
        self.assertIn("PROJECT_REFUSED", unread["nominal"]["reasons"])
        self.assertGreater(good["cost"]["cpu_us"], 0)
        self.assertGreater(good["cost"]["bytes_written"], 0)

    def efl(self):
        from os_optics.local import json_api

        reply = json_api.paraxial_analysis(self.project(), {"components": ["OBJ"], "wavelength_nm": 587.56})
        return reply["system"]["efl_mm"]

    def test_clearing_keeps_the_calculation_and_drops_the_words(self):
        project = self.project()
        project["components"][0]["custom_part"] = {"custom_part_key": "run-3", "description": "winner of team B"}
        before = deepcopy(project)
        cleared = ie.clear(project)
        self.assertEqual(project, before)
        self.assertEqual(cleared["components"][0]["custom_part"],
                         {"custom_part_key": "part-1", "description": "Component 1"})
        self.assertEqual(cleared.get("targets", []), [])
        aimless = {**before, "targets": []} if "targets" in before else before
        self.assertEqual(wc.check(cleared)["engine_input_hash"], wc.check(aimless)["engine_input_hash"])
        self.refused("INPUT_NOT_CLEARED", ie.clear, {**project, "arm": "B1"})
        self.assertFalse(wc.check(ie.clear(self.overlapping()))["ok"])  # a veto is for the evaluation to state

    def test_the_command_writes_a_cleared_prescription(self):
        source = wc.write_json(self.root / "native.json", self.project())
        made = clearance.write_cleared(source, "p1", self.root / "in")
        self.assertEqual(made["project_sha256"], wc.sha256_file(self.root / "in" / "p1" / "project.json"))
        clearance.check_cleared(wc.read_json(self.root / "in" / "p1" / "project.json"), "p1")
        self.refused("OUTPUT_EXISTS", clearance.write_cleared, source, "p1", self.root / "in")
        self.refused("BAD_ARGUMENT", clearance.write_cleared, source, "run-3", self.root / "in")

    def test_equal_physics_with_another_validity_is_measured_apart(self):
        """The Kit's physical digest leaves out the band a surface model is declared for. A measurement does not."""
        project, renamed, narrowed = self.project(), self.project(), self.project()
        renamed["components"][0]["instance_id"] = "LAMP"
        model = next(m["model"] for m in narrowed["optical_models"] if "valid_band_nm" in m["model"])
        model["valid_band_nm"] = {**model["valid_band_nm"], "max_nm": "690"}
        reader, condition = KitReader(PRODUCER), rehearsal.condition("wide", "development", 4, count=2)
        with patch.object(kit_reader, "physical_key", lambda: lambda document, catalog: "c" * 64):
            rows = [reader.identify(p, condition) for p in (project, renamed, narrowed)]
        self.assertEqual({row["physical_key"] for row in rows}, {"c" * 64})
        self.assertNotEqual(rows[0]["project_hash"], rows[1]["project_hash"])
        self.assertEqual(rows[0]["prescription"], rows[1]["prescription"])
        self.assertNotEqual(rows[0]["prescription"], rows[2]["prescription"])

    def test_the_condition_must_agree_with_its_profile_and_table(self):
        reader = KitReader(PRODUCER)
        condition = rehearsal.condition("wide", "development", 4, count=2)
        for change in ({"profile": {"half_stroke_um": 60}}, {"profile": {"min_passes": 3}, "min_passes": 2},
                       {"batch": {**condition["batch"], "count": 3}}):
            with self.subTest(change):
                self.refused("PROFILE_MISMATCH", reader.identify, self.project(), {**condition, **change})
        absent = {**condition, "materials": {"version": "1999-01-01.1", "sha256": "0" * 64}}
        self.refused("CATALOG_UNAVAILABLE", reader.identify, self.project(), absent)

    def test_unsupported_readings_are_well_formed(self):
        condition = rehearsal.condition("wide", "development", 4, count=2)
        reader = KitReader(PRODUCER)
        for unit, row in ((False, reader.nominal(self.project(), condition)),
                          (True, reader.unit(self.project(), condition, 0))):
            self.assertEqual(check_reading(row, condition, unit=unit)["outcome"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
