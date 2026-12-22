"""Synthetic thermal conditions with analytic index and geometry counterchecks."""

from copy import deepcopy
import unittest

from os_optics_kit import study_tool, workflow_common as wc
from os_optics_kit.study import aggregate_generic, collect_records, execute_study, read_request
from os_optics_kit.study.thermal import Expansion, plan_thermal_study
from tests import lens_export_fixtures as fx
from tests.workflow_fixtures import TempDir, invoke, quiet_environment, requires_engine

quiet_environment()

BARREL = Expansion(20, (0, 70), "Synthetic barrel")
LENS = Expansion(10, (0, 70), "Synthetic substrate")


def singlet():
    model = fx.even_asphere("M")
    model["model"]["media"] = ["G"]
    # n = 1.5, so (n² - 1)/(2n) D0 = 0.00001/K. The drawing and index references differ.
    glass = {"material_id": "G", "display_name": "Synthetic", "basis": "Synthetic homogeneous material",
             "dispersion": {"kind": "CONSTANT_INDEX", "refractive_index": "1.5"},
             "valid_band_nm": dict(fx.BAND), "absorption_coefficient_per_mm": "0",
             "thermo_optic": {"kind": "SCHOTT_DN_DT", "d0": "0.000024", "d1": "0", "d2": "0", "e0": "0",
                              "e1": "0", "lambda_tk_um": "0.1", "reference_temperature_c": "25",
                              "valid_temperature_c": ["0", "50"], "basis": "Synthetic example"}}
    doc = fx.project([fx.source(), fx.component("L", "M", 10.0)], [model], [fx.observation("image", 70.0)],
                     materials=[glass])
    doc.pop("model_coatings")
    doc["environment"]["pressure_pa"] = "0"
    doc["targets"] = [{"target_id": "focus", "metric": "waist_distance_x_mm", "observation_id": "image",
                       "parameters": [], "maximum": 100.0, "unit": "mm"}]
    return doc


def plan(folder, doc, temperatures, *, barrel=BARREL, lens=LENS, resume=False):
    return plan_thermal_study(folder, doc, temperatures, datum_z_mm=3.5, barrel=barrel,
                              expansion_by_material={"G": lens}, resume=resume)


class ExpansionTests(unittest.TestCase):
    def test_requires_finite_coefficient_physical_range_and_basis(self):
        for args in [(True, (0, 20), "a"), (float("nan"), (0, 20), "a"), (0, (30, 20), "a"),
                     (0, (-273.15, 20), "a"), (10, (0, 20), "")]:
            with self.subTest(args=args), self.assertRaises(wc.WorkflowError):
                Expansion(*args)


@requires_engine
class ThermalStudyTests(unittest.TestCase):
    def test_index_reference_datum_and_shape_are_independent(self):
        doc = singlet()
        original = deepcopy(doc)
        with TempDir() as tmp:
            study = plan(tmp / "study", doc, [40, 20])
            code, result, error = invoke(study_tool.main, ["run", str(study)])
            self.assertEqual(code, 0, (result, error))
            hot, nominal = [r for _, r in collect_records(study)]
            self.assertEqual(doc, original)
            self.assertEqual(wc.read_json(study / nominal["project_file"]), original)
            baseline = wc.run_sample(doc, tmp / "baseline", write_run=False)
            self.assertEqual(nominal["identity"]["project_hash"], baseline["identity"]["project_hash"])
            self.assertEqual(nominal["targets"], baseline["targets"])
            self.assertEqual(hot["solid_status"], "VALID")
            warm = wc.read_json(study / hot["project_file"])
            self.assertEqual(warm["components"][0], original["components"][0])
            self.assertEqual(warm["environment"]["pressure_pa"], "0")
            model = warm["optical_models"][0]["model"]
            first, second = model["surfaces"]
            self.assertEqual(first["conic"], "-1.2")
            self.assertAlmostEqual(float(first["radius_mm"]), 30 * 1.0002)
            self.assertAlmostEqual(float(second["vertex_z_mm"]), 5 * 1.0002)
            self.assertAlmostEqual(float(model["edge_radius_mm"]), 10 * 1.0002)
            a4, a6 = map(float, first["aspheric_coefficients"])
            self.assertAlmostEqual(a4 / -2e-6, 1.0002 ** -3)
            self.assertAlmostEqual(a6 / 1e-9, 1.0002 ** -5)
            z = warm["components"][1]["nominal_pose"]["position_mm"][2]
            self.assertAlmostEqual(z + 2.5 * 1.0002, 3.5 + (12.5 - 3.5) * 1.0004)
            self.assertAlmostEqual(warm["observations"][0]["pose"]["position_mm"][2], 3.5 + 66.5 * 1.0004)
            # Independent constant-index run in vacuum at the analytically known n(40 C).
            material = warm["model_materials"][0]
            material.pop("thermo_optic")
            material["dispersion"]["refractive_index"] = "1.50015"
            fixed = wc.run_sample(warm, tmp / "fixed", write_run=False)
            self.assertNotEqual(hot["targets"][0]["value"], nominal["targets"][0]["value"])
            self.assertAlmostEqual(hot["targets"][0]["value"], fixed["targets"][0]["value"], places=10)

    def test_unknown_and_out_of_domain_never_reuse_nominal_optics(self):
        with TempDir() as tmp:
            doc = singlet()
            study = plan(tmp, doc, [40, 60, 80])
            execute_study(study)
            rows = aggregate_generic(study)["rows"]
            self.assertEqual([r["thermal_coverage"] for r in rows], ["DEFINED", "OUT_OF_MODEL", "OUT_OF_MODEL"])
            self.assertEqual([r["solid_status"] for r in rows], ["VALID", "VALID", "NOT_CHECKED"])
            self.assertIsNone(rows[1]["target:focus"])
            self.assertEqual(rows[1]["outcome"], "OUT_OF_MODEL")
            old_hash = read_request(study, "s0001")["request_hash"]
            plan(study, doc, [40], lens=None, resume=True)
            self.assertNotEqual(old_hash, read_request(study, "s0001")["request_hash"])
            self.assertEqual(execute_study(study, resume=True).reused, 0)
            record = collect_records(study)[0][1]
            self.assertEqual(record["outcome"], "UNKNOWN")
            self.assertIsNone(record["project_file"])
            self.assertFalse((study / "samples/s0001/run").exists())
            for key in ("valid_temperature_c", "thermo_optic"):
                material = doc["model_materials"][0]
                (material if key == "thermo_optic" else material["thermo_optic"]).pop(key)
                plan(study, doc, [40], resume=True)
                execute_study(study, resume=True)
                row = aggregate_generic(study)["rows"][0]
                self.assertEqual((row["outcome"], row["solid_status"]), ("UNKNOWN", "VALID"))
                self.assertIsNone(row["target:focus"])
            plan(study, doc, [20, 35], barrel=None, lens=None, resume=True)
            execute_study(study, resume=True)
            nominal, warm = aggregate_generic(study)["rows"]
            self.assertEqual(nominal["thermal_coverage"], "REFERENCE")
            self.assertIsNotNone(nominal["target:focus"])
            self.assertEqual(warm["outcome"], "UNKNOWN")

    def test_edge_overlap_despite_positive_axial_gap(self):
        # Two identical biconcave lenses. The rim thickness is 5 + 2(50 - sqrt(50² - 5²)) mm.
        # The 5.505 mm spacing clears the reference rim but not the expanded rim at 40 C.
        doc = singlet()
        doc["optical_models"] = [fx.sequence("M", "Concave", [
            fx.surface("S1", "0", clear="4.5", radius="-50"),
            fx.surface("S2", "5", clear="4.5", radius="50")], ["G"], edge="5")]
        doc["components"].append(fx.component("B", "M", 15.505))
        with TempDir() as tmp:
            study = plan(tmp, doc, [20, 40], barrel=Expansion(0, (0, 50), "Fixed"),
                         lens=Expansion(50, (0, 50), "Synthetic expansion"))
            execute_study(study)
            nominal, hot = [r for _, r in collect_records(study)]
            self.assertEqual((nominal["solid_status"], hot["solid_status"]), ("VALID", "INVALID"))
            self.assertEqual(hot["pairs_checked"], 1)
            self.assertIn("OPTICAL_BODIES_OVERLAP", [i["code"] for i in hot["solid_issues"]])
            self.assertEqual(hot["error"]["code"], "OPTICAL_SOLIDS_INVALID")
            self.assertIsNone(hot["run_dir"])

    def test_temperature_sellmeier_kelvin_boundary(self):
        doc = singlet()
        material = doc["model_materials"][0]
        material.pop("thermo_optic")
        material["dispersion"] = {"kind": "TEMPERATURE_SELLMEIER", "s_coefficients": [["1", "0.0001"]],
                                  "pole_coefficients_um": [["0.1"]], "temperature_k_range": ["280", "303.15"],
                                  "reference_temperature_k": "293.15"}
        with TempDir() as tmp:
            study = plan(tmp, doc, [30, 30.001])
            execute_study(study)
            limit, outside = aggregate_generic(study)["rows"]
            self.assertIsNotNone(limit["target:focus"])
            self.assertEqual(outside["outcome"], "OUT_OF_MODEL")

    def test_unsupported_models_and_mistyped_material_ids_fail_before_planning(self):
        with TempDir() as tmp:
            for builder in (fx.zernike_lens, fx.cemented_doublet):
                with self.subTest(builder=builder), self.assertRaisesRegex(wc.WorkflowError, "L:"):
                    doc = fx.project([fx.source(), fx.component("L", "M", 10)], [builder("M")], [])
                    plan(tmp, doc, [40])
            with self.assertRaisesRegex(wc.WorkflowError, "unused material"):
                plan_thermal_study(tmp, singlet(), [40], datum_z_mm=0, barrel=BARREL,
                                   expansion_by_material={"Synthetic": LENS})
            self.assertFalse((tmp / "study.json").exists())
