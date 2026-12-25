"""``os-optics-kit export tolerance-report``: budget, yield, compensators, bindings and the loss log of saved studies.

Expected numbers are computed here, independently of ``export_tolerance``: the RSS budget from the studies' own
numbers, and the Wilson interval from its closed form ``(2np + z^2 +- z sqrt(z^2 + 4np(1 - p))) / (2(n + z^2))``, an
algebraically equal expression to the one the command uses. A small hand-checked study (written here, no Engine) has
golden JSON, Markdown and loss-log files; the Engine tests run the ``test_tolerance_compensation`` fixtures
(``tolerance_expander_refocus.json``, ``tolerance_alignment_compensated.json``) with sensitivity studies of the same
designs.
"""

import copy
import json
import math
import os
from pathlib import Path
import unittest

from os_optics_kit import _version, cli, export_tolerance, workflow_common as wc
from tests.test_cli import run_blocked
from tests.workflow_fixtures import TempDir, invoke, requires_engine

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "data" / "tolerance_report"
REFOCUS = ROOT / "cases/expansion-focus/studies/tolerance_expander_refocus.json"
MIRROR = ROOT / "cases/mirror-alignment/studies/tolerance_alignment_compensated.json"
MIRROR_SENSITIVITY = ROOT / "cases/mirror-alignment/studies/sensitivity_alignment.json"
Z = 1.959963984540054
#: OS_OPTICS_KIT_UPDATE_GOLDEN=1 rewrites the golden files from the current output instead of comparing.
UPDATE = os.environ.get("OS_OPTICS_KIT_UPDATE_GOLDEN") == "1"


def wilson(passes, n, z=Z):
    """Closed form of the Wilson score interval (written independently of the command's)."""
    p = passes / n
    root = z * math.sqrt(z * z + 4 * n * p * (1 - p))
    return (2 * n * p + z * z - root) / (2 * (n + z * z)), (2 * n * p + z * z + root) / (2 * (n + z * z))


# --------------------------------------------------------------------------------------------- a small study

PROJECT = {
    "schema": "opensci.project", "project_schema_version": "2.0",
    "components": [
        {"instance_id": "SRC", "optical_role": "source",
         "nominal_pose": {"position_mm": [0.0, 0.0, -20.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]}},
        {"instance_id": "L1", "optical_role": "lens", "optical_model_id": "lens-l1",
         "nominal_pose": {"position_mm": [0.0, 0.0, 0.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]}},
        {"instance_id": "L2", "optical_role": "lens", "optical_model_id": "thin-l2",
         "nominal_pose": {"position_mm": [0.0, 0.0, 50.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]}}],
    "observations": [{"observation_id": "image",
                      "pose": {"position_mm": [0.0, 0.0, 100.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]}}],
    "optical_models": [
        {"model_id": "lens-l1", "model": {"model_kind": "SURFACE_SEQUENCE", "media": ["N-BK7"],
                                          "approximations": ["IDEAL_SURFACE_FIGURE"],
                                          "surfaces": [{"surface_id": "S1", "radius_mm": "50", "vertex_z_mm": "0"},
                                                       {"surface_id": "S2", "radius_mm": "-50", "vertex_z_mm": "4"}]}},
        {"model_id": "thin-l2", "model": {"model_kind": "IDEAL_THIN_LENS", "focal_length_mm": "100"}}],
}
R2_OPS = [{"op": "set_optical_model_value", "model_id": "lens-l1", "path": "/surfaces/1/radius_mm", "value": "$value"}]
DECENTRE_OPS = [{"op": "transform", "selector": {"ids": ["L1"]}, "translation_mm": ["$value", 0, 0]}]
PAIR_OPS = [{"op": "transform", "selector": {"ids": ["L1", "L2"]}, "translation_mm": [0, 0, "$value"]}]
TILT_OPS = [{"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
             "rotation": {"axis": [1, 0, 0], "angle_deg": "$value"}}]
REFOCUS_OPS = [{"op": "transform", "selector": {"ids": ["image"]}, "translation_mm": [0, 0, "$value"]}]
HASH = "a" * 64
#: tolerance (max |offset bound|), sensitivity (mm per sensitivity unit) and unit factor of the small study
HAND = {"R2": (0.1, 0.3, 1.0), "L1_decentre_x": (40.0, 1.0, 1e-3)}


def _parameter(name, unit, nominal, distribution, description):
    return {"name": name, "unit": unit, "nominal": nominal, "nominal_source": "given", "distribution": distribution,
            "description": description, "sampled": {"min": 0.0, "max": 0.0, "count": 10}}


def write_study(root, *, project=PROJECT):
    """A tolerance study (10 samples: 8 PASS, 1 FAIL, 1 ERROR; refocus solved for 9) and a sensitivity study of
    the same base Project, as the study tools write the files the report reads."""
    tol, sens = Path(root) / "tol", Path(root) / "sens"
    nominal = tol / "samples" / "s0000"
    nominal.mkdir(parents=True)
    sens.mkdir(parents=True)
    wc.write_json(nominal / "project.json", project)
    wc.write_json(nominal / "sample.json", {"targets": [{"id": "spot", "value": 0.02, "unit": "mm", "status": "PASS",
                                                         "assessment": "MET", "quantity_state": "EXACT",
                                                         "bounds": {"maximum": 0.05}}]})
    spec = [{"name": "R2", "unit": "mm", "nominal": -50, "ops": R2_OPS},
            {"name": "L1_decentre_x", "unit": "um", "nominal": 0, "ops": DECENTRE_OPS},
            {"name": "pair_shift", "unit": "mm", "nominal": 0, "ops": PAIR_OPS}]
    wc.write_json(tol / "study.json", {
        "kind": "opensci-example.tolerance-study", "spec": {"parameters": spec},
        "base_project": {"project_hash": HASH, "document_sha256": wc.canonical_digest(PROJECT)},
        "normalized": {"parameters": [{"name": p["name"], "unit": p["unit"], "ops": p["ops"]} for p in spec],
                       "compensation": {"compensators": [{"name": "refocus", "unit": "mm", "ops": REFOCUS_OPS}]}}})
    offsets = [-0.2, -0.1, 0.0, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3]
    rows = [{"sample_id": f"s{i + 1:04d}", "compensation:state": "SOLVED", "compensator:refocus": offsets[i]}
            for i in range(9)] + [{"sample_id": "s0010", "compensation:state": "FAILED", "compensator:refocus": None}]
    outcomes = {"ERROR": 1, "OUT_OF_MODEL": 0, "UNKNOWN": 0, "FAIL": 1, "PASS": 8, "NOT_APPLICABLE": 0}
    wc.write_json(tol / "summary.json", {
        "status": "COMPLETED", "kind": "opensci-example.tolerance-study-summary",
        "sampling": {"seed": 7, "samples": 10, "zero_tolerance": False},
        "parameters": [
            _parameter("R2", "mm", -50.0, {"kind": "uniform", "low": -0.1, "high": 0.1, "bounds": [-0.1, 0.1]},
                       "uniform(-0.1, 0.1) mm"),
            _parameter("L1_decentre_x", "um", 0.0, {"kind": "uniform", "low": -40.0, "high": 40.0,
                                                    "bounds": [-40.0, 40.0]}, "uniform(-40, 40) um"),
            _parameter("pair_shift", "mm", 0.0, {"kind": "normal", "sigma": 0.01, "mean_offset": 0.0,
                                                 "bounds": [-0.03, 0.03], "truncate_sigma": 3.0},
                       "normal(mean_offset 0, sigma 0.01) mm, bounds [-0.03, 0.03] (+-3 sigma)")],
        "selected_targets": ["spot"],
        "nominal": {"outcome": "PASS", "targets": [{"id": "spot", "value": 0.02, "unit": "mm", "status": "PASS"}]},
        "counts": {"requested": 10, "by_outcome": outcomes,
                   "pass_fraction": {"numerator": 8, "denominator": 10, "value": 0.8},
                   "pass_fraction_among_evaluable": {"numerator": 8, "denominator": 9, "value": 8 / 9}},
        "target_distributions": {"spot": {"unit": "mm"}},
        "compensation": {
            "objective": [{"target": "spot", "unit": "mm", "goal": 0.0, "scale": 0.01}],
            "objective_definition": "sum over objective targets of ((value - goal) / scale)^2",
            "compensators": [{"name": "refocus", "unit": "mm", "nominal": 0.0, "bounds": [-1.0, 1.0],
                              "tolerance": 0.001}],
            "requested": 10, "states": {"SOLVED": 9, "FAILED": 1, "NOT_EVALUATED": 0},
            "failure_reasons": {"BOUNDS_HIT": 1},
            "compensated_or_as_built": {"by_outcome": {**outcomes, "FAIL": 0, "PASS": 9}}},
        "rows": rows, "identity": {"engine": {"engine_version": "0.16.0"}}})
    sens_parameters = [("R2", "mm", -50.0, R2_OPS), ("L1_decentre_x", "mm", 0.0, DECENTRE_OPS),
                       ("L2_tilt", "mrad", 0.0, TILT_OPS)]
    wc.write_json(sens / "study.json", {
        "kind": "opensci-example.sensitivity", "base_project": {"project_hash": HASH},
        "normalized": {"parameters": [{"name": n, "unit": u, "ops": o} for n, u, _nominal, o in sens_parameters]}})
    wc.write_json(sens / "summary.json", {
        "status": "COMPLETED", "kind": "opensci-example.sensitivity-summary",
        "parameters": [{"name": n, "unit": u, "nominal": v, "scale": None} for n, u, v, _o in sens_parameters],
        "selected_targets": ["spot"],
        "sensitivities": [
            {"parameter": "R2", "target": "spot", "derivative": 0.3, "derivative_unit": "mm/mm", "flags": ["ONE_SIDED"]},
            {"parameter": "L1_decentre_x", "target": "spot", "derivative": -1.0, "derivative_unit": "mm/mm",
             "flags": []},
            {"parameter": "L2_tilt", "target": "spot", "derivative": 0.002, "derivative_unit": "mm/mrad",
             "flags": []}]})
    return tol, sens


def edit_json(path, change):
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    change(document)
    wc.write_json(path, document)


def entries(out):
    return json.loads((Path(out) / "loss-log.json").read_text(encoding="utf-8"))["entries"]


def report(out):
    return json.loads((Path(out) / "tolerance-report.json").read_text(encoding="utf-8"))


class SmallStudyTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TempDir())
        self.tol, self.sens = write_study(self.temp)
        self.out = self.temp / "out"

    def export(self, *args, sensitivity=True):
        argv = ["export", "tolerance-report", "--tolerance", str(self.tol), "--out", str(self.out), *map(str, args)]
        if sensitivity:
            argv += ["--sensitivity", str(self.sens)]
        return invoke(cli.main, argv)

    def test_the_budget_matches_a_hand_calculation(self):
        code, reply, err = self.export()
        self.assertEqual((code, err, reply["status"], reply["export_status"]), (0, "", "EXPORTED", "DEGRADED"))
        budget = report(self.out)["budgets"][0]
        rows = {r["parameter"]: r for r in budget["rows"]}
        contributions = {name: abs(s * t * k) for name, (t, s, k) in HAND.items()}  # 0.03 and 0.04 mm
        self.assertAlmostEqual(contributions["R2"], 0.03, places=15)
        self.assertAlmostEqual(contributions["L1_decentre_x"], 0.04, places=15)
        total = math.hypot(*contributions.values())
        self.assertAlmostEqual(total, 0.05, places=15)
        self.assertAlmostEqual(budget["rss_total"], total, places=15)
        for name, contribution in contributions.items():
            self.assertAlmostEqual(rows[name]["contribution"], contribution, places=15)
            self.assertAlmostEqual(rows[name]["rss_share"], contribution ** 2 / total ** 2, places=12)
        self.assertAlmostEqual(rows["R2"]["rss_share"], 0.36, places=12)
        self.assertAlmostEqual(rows["L1_decentre_x"]["rss_share"], 0.64, places=12)
        # margin: bound 0.05 - nominal 0.02; inverse tolerance at the equal share 1/2: sqrt(1/2) * 0.03 / |S|
        self.assertAlmostEqual(budget["margin"]["value"], 0.03, places=15)
        self.assertAlmostEqual(budget["margin_used"], 0.05 / 0.03, places=12)
        self.assertEqual((budget["inverse_share"], budget["inverse_share_source"]), (0.5, "equal split 1/N"))
        self.assertAlmostEqual(rows["R2"]["inverse_tolerance"], math.sqrt(0.5) * 0.03 / 0.3, places=12)  # mm
        self.assertAlmostEqual(rows["L1_decentre_x"]["inverse_tolerance"], math.sqrt(0.5) * 30.0, places=9)  # um
        unbound = rows["pair_shift"]
        self.assertEqual((unbound["sensitivity"], unbound["contribution"], unbound["rss_share"]), (None, None, None))
        self.assertEqual(unbound["reason"], "the sensitivity study has no parameter of this name")
        self.assertFalse(budget["complete"])

    def test_an_inverse_tolerance_at_its_own_share_gives_back_the_tolerance(self):
        code, *_ = self.export("--share", "0.36")
        rows = {r["parameter"]: r for r in report(self.out)["budgets"][0]["rows"]}
        # share 0.36 of the margin 0.03 at |S| = 0.3: 0.6 * 0.03 / 0.3 = 0.06 mm
        self.assertEqual(code, 0)
        self.assertAlmostEqual(rows["R2"]["inverse_tolerance"], 0.06, places=12)

    def test_a_parameter_near_an_extremum_is_budgeted_to_second_order(self):
        # A decentre of a centred lens: the first derivative is round-off, the spot grows with the square.
        def near_extremum(document):
            document["sensitivities"][1].update(
                derivative=-5e-14, flags=["NEAR_EXTREMUM"], second_difference=20.0,
                second_difference_unit="mm/mm^2")

        edit_json(self.sens / "summary.json", near_extremum)
        code, *_ = self.export()
        self.assertEqual(code, 0)
        budget = report(self.out)["budgets"][0]
        row = {r["parameter"]: r for r in budget["rows"]}["L1_decentre_x"]
        self.assertAlmostEqual(row["contribution"], 20.0 * 0.04 ** 2 / 2, places=12)  # 0.016 mm at 40 um
        self.assertAlmostEqual(budget["rss_total"], math.hypot(0.03, 0.016), places=12)
        inverse_mm = row["inverse_tolerance"] * 1e-3
        self.assertAlmostEqual(20.0 * inverse_mm ** 2 / 2, math.sqrt(0.5) * 0.03, places=12)
        self.assertEqual((row["second_difference"], row["second_difference_unit"]), (20.0, "mm/mm^2"))
        self.assertIn("second difference 20 mm/mm^2", (self.out / "tolerance-report.md").read_text(encoding="utf-8"))
        flagged = [e for e in entries(self.out) if e["code"] == "SENSITIVITY_FLAGGED"]
        self.assertIn("second-order contribution is approximate", flagged[-1]["detail"])

    def test_a_round_off_derivative_gives_no_inverse_tolerance(self):
        # A tilt that does not steer the beam: its derivative is round-off and has no NEAR_EXTREMUM flag.
        edit_json(self.sens / "summary.json", lambda document: document["sensitivities"][1].update(
            derivative=-4e-16, flags=["STEP_DEPENDENT"]))
        self.assertEqual(self.export()[0], 0)
        row = {r["parameter"]: r for r in report(self.out)["budgets"][0]["rows"]}["L1_decentre_x"]
        self.assertAlmostEqual(row["contribution"], 0.0, places=15)
        self.assertIsNone(row["inverse_tolerance"])
        self.assertIn("less than 1e-9 of the margin", row["inverse_tolerance_reason"])

    def nominal_target(self, change, *, summary=None):
        """Edit the nominal ``spot`` row of samples/s0000/sample.json (and of summary.json with ``summary``)."""
        edit_json(self.tol / "samples" / "s0000" / "sample.json", lambda r: change(r["targets"][0]))
        if summary is not None:
            edit_json(self.tol / "summary.json", lambda s: summary(s["nominal"]["targets"][0]))

    def check_no_margin(self, kind, *, sensitivity=True):
        """The budget states no margin, margin use or inverse tolerance and names ``kind``; contributions stay."""
        code, reply, err = self.export(sensitivity=sensitivity)
        self.assertEqual((code, err, reply["status"], reply["export_status"]), (0, "", "EXPORTED", "DEGRADED"))
        budget = report(self.out)["budgets"][0]
        margin = budget["margin"]
        self.assertEqual((margin["value"], margin["nominal_value_kind"], budget["margin_used"]), (None, kind, None))
        self.assertIn(f"nominal value is {kind}", margin["reason"])
        self.assertEqual(margin["bounds"], {"minimum": None, "maximum": 0.05})
        for row in budget["rows"]:
            self.assertIsNone(row["inverse_tolerance"], row["parameter"])
            if row["contribution"] is not None:
                self.assertEqual(row["inverse_tolerance_reason"], margin["reason"])
        logged = [(e["code"], e["status"], e["where"], e["field"]) for e in entries(self.out)
                  if e["code"] in ("NOMINAL_NOT_EXACT", "MARGIN_UNAVAILABLE")]
        self.assertEqual(logged, [("NOMINAL_NOT_EXACT", "DEGRADED", "target:spot", "margin")])
        if sensitivity:
            self.assertIn(f"Margin: n/a (the target's nominal value is {kind}",
                          (self.out / "tolerance-report.md").read_text(encoding="utf-8"))
        return budget

    def test_a_bounded_nominal_value_gives_no_margin_or_inverse_tolerance(self):
        def bounded(row):
            row.update(quantity_state="BOUNDED", status="PASS", assessment="MET")

        self.nominal_target(bounded, summary=bounded)  # the reproduction of the review: value 0.02, maximum 0.05
        budget = self.check_no_margin("BOUNDED")
        self.assertEqual(budget["margin"]["nominal_source"], "nominal sample record")
        # the contributions do not read the nominal value: |0.3 x 0.1| and |-1 x 40 um x 1e-3 mm/um|
        rows = {r["parameter"]: r for r in budget["rows"]}
        self.assertAlmostEqual(rows["R2"]["contribution"], 0.03, places=15)
        self.assertAlmostEqual(rows["L1_decentre_x"]["contribution"], 0.04, places=15)
        self.assertAlmostEqual(budget["rss_total"], 0.05, places=15)

    def test_every_non_exact_nominal_kind_gives_no_margin(self):
        cases = {
            "QUANTITY_UNKNOWN": lambda row: row.update(quantity_state="UNKNOWN"),
            "OUTSIDE_MODEL": lambda row: row.update(applicability_issue_codes=["GAUSSIAN_PARAXIAL_LIMIT"]),
            "UNDECIDED": lambda row: row.update(status="NOT_EVALUATED", assessment="INDETERMINATE"),
            "NO_VALUE": lambda row: row.update(value=None),
        }
        for index, (kind, change) in enumerate(cases.items()):
            with self.subTest(kind=kind):
                self.tol, self.sens = write_study(self.temp / f"kind{index}")
                self.out = self.temp / f"kind{index}" / "out"
                self.nominal_target(change)
                budget = self.check_no_margin(kind)
                if kind == "OUTSIDE_MODEL":
                    self.assertIn("GAUSSIAN_PARAXIAL_LIMIT", budget["margin"]["reason"])
                if kind == "NO_VALUE":
                    self.assertIsNone(budget["margin"]["nominal"])

    def test_a_non_exact_nominal_is_logged_without_a_sensitivity_study(self):
        self.nominal_target(lambda row: row.update(quantity_state="BOUNDED"))
        budget = self.check_no_margin("BOUNDED", sensitivity=False)
        self.assertFalse(budget["available"])

    def test_the_summary_row_cannot_make_a_non_exact_record_exact_nor_the_reverse(self):
        # summary.json BOUNDED, record EXACT: the conservative kind wins and its source is named
        edit_json(self.tol / "summary.json",
                  lambda s: s["nominal"]["targets"][0].update(quantity_state="BOUNDED"))
        budget = self.check_no_margin("BOUNDED")
        self.assertIn("summary.json", budget["margin"]["nominal_source"])
        # record BOUNDED, summary.json EXACT
        self.tol, self.sens = write_study(self.temp / "reverse")
        self.out = self.temp / "reverse" / "out"
        self.nominal_target(lambda row: row.update(quantity_state="BOUNDED"))
        self.assertEqual(self.check_no_margin("BOUNDED")["margin"]["nominal_source"], "nominal sample record")
        # both EXACT but different numbers: no margin, and the disagreement is the reason
        self.tol, self.sens = write_study(self.temp / "differ")
        self.out = self.temp / "differ" / "out"
        edit_json(self.tol / "summary.json", lambda s: s["nominal"]["targets"][0].update(value=0.025))
        code, *_ = self.export()
        budget = report(self.out)["budgets"][0]
        self.assertEqual((code, budget["margin"]["value"], budget["margin_used"]), (0, None, None))
        self.assertIn("disagree on the nominal value", budget["margin"]["reason"])
        self.assertIn("MARGIN_UNAVAILABLE", {e["code"] for e in entries(self.out)})

    def test_without_the_nominal_record_no_margin_is_stated(self):
        (self.tol / "samples" / "s0000" / "sample.json").unlink()
        code, *_ = self.export()
        budget = report(self.out)["budgets"][0]
        self.assertEqual(code, 0)
        self.assertEqual((budget["margin"]["value"], budget["margin_used"], budget["margin"]["nominal_value_kind"],
                          budget["margin"]["nominal_source"]), (None, None, "UNVERIFIED", "summary.json nominal row"))
        self.assertIn("sample.json) is missing", budget["margin"]["reason"])
        self.assertIn("MARGIN_UNAVAILABLE", {e["code"] for e in entries(self.out)})
        # the withheld margin is logged without a sensitivity study too, as is a disagreement of the two copies
        for name, damage in (("nosens", lambda tol: (tol / "samples" / "s0000" / "sample.json").unlink()),
                             ("differ-nosens", lambda tol: edit_json(
                                 tol / "summary.json", lambda s: s["nominal"]["targets"][0].update(value=0.025)))):
            with self.subTest(case=name):
                self.tol, self.sens = write_study(self.temp / name)
                self.out = self.temp / name / "out"
                damage(self.tol)
                code, *_ = self.export(sensitivity=False)
                self.assertEqual(code, 0)
                self.assertIsNone(report(self.out)["budgets"][0]["margin"]["value"])
                self.assertIn(("MARGIN_UNAVAILABLE", "target:spot"),
                              {(e["code"], e["where"]) for e in entries(self.out)})

    def test_a_derivative_of_non_exact_values_has_no_contribution(self):
        def reported(summary):
            summary["value_use"] = "reported"
            for pair in summary["sensitivities"]:
                kinds = {"nominal": "EXACT", "minus": "EXACT", "plus": "EXACT"}
                if pair["parameter"] == "R2":
                    kinds["minus"] = "BOUNDED"
                pair.update(primary_step=0.01, method="central",
                            estimates=[{"step": 0.01, "method": "central", "value_kinds": kinds}])

        edit_json(self.sens / "summary.json", reported)
        code, reply, _ = self.export()
        self.assertEqual((code, reply["export_status"]), (0, "DEGRADED"))
        budget = report(self.out)["budgets"][0]
        rows = {r["parameter"]: r for r in budget["rows"]}
        self.assertIsNone(rows["R2"]["contribution"])
        self.assertIn("minus BOUNDED", rows["R2"]["reason"])
        self.assertAlmostEqual(rows["L1_decentre_x"]["contribution"], 0.04, places=15)
        self.assertAlmostEqual(budget["rss_total"], 0.04, places=15)
        self.assertIn(("SENSITIVITY_NOT_EXACT", "parameter:R2"), {(e["code"], e["where"]) for e in entries(self.out)})

    def test_the_yield_and_its_wilson_interval_match_the_closed_form(self):
        self.export()
        yields = report(self.out)["yield"]
        for key, (passes, n) in {"as_built": (8, 10), "as_built_among_evaluable": (8, 9),
                                 "compensated": (9, 10)}.items():
            low, high = wilson(passes, n)
            block = yields[key]
            self.assertEqual((block["passes"], block["samples"]), (passes, n), key)
            self.assertAlmostEqual(block["fraction"], passes / n, places=15)
            self.assertAlmostEqual(block["wilson_95"]["low"], low, places=12, msg=key)
            self.assertAlmostEqual(block["wilson_95"]["high"], high, places=12, msg=key)
        self.assertAlmostEqual(yields["as_built"]["wilson_95"]["low"], 0.4901624, places=6)  # 8/10, tabulated
        self.assertAlmostEqual(yields["as_built"]["wilson_95"]["high"], 0.9433178, places=6)

    def test_a_budget_of_a_compensated_study_says_that_it_is_uncompensated(self):
        self.export()
        note = report(self.out)["budget_note"]
        self.assertIn("uncompensated", note)
        budget = (self.out / "tolerance-report.md").read_text(encoding="utf-8").split("## Budget")[1].split("\n## ")[0]
        self.assertIn(note, budget)
        edit_json(self.tol / "summary.json", lambda s: s.pop("compensation"))
        self.export("--overwrite")
        self.assertIsNone(report(self.out)["budget_note"])
        self.assertNotIn("uncompensated", (self.out / "tolerance-report.md").read_text(encoding="utf-8"))

    def test_every_parameter_is_bound_or_unbound_and_named(self):
        self.export()
        bindings = [e for e in entries(self.out) if e["code"] in ("PARAM_BOUND", "PARAM_UNBOUND")]
        self.assertEqual([(e["where"], e["code"], e["status"]) for e in bindings], [
            ("parameter:R2", "PARAM_BOUND", "EXACT"), ("parameter:L1_decentre_x", "PARAM_BOUND", "EXACT"),
            ("parameter:pair_shift", "PARAM_UNBOUND", "DEGRADED"), ("compensator:refocus", "PARAM_BOUND", "EXACT")])
        parameters = {p["name"]: p for p in report(self.out)["parameters"]}
        self.assertEqual(parameters["R2"]["binds"], {"element": "L1", "surface": "S2", "field": "R"})
        self.assertEqual(parameters["L1_decentre_x"]["binds"], {"element": "L1", "surface": None, "field": "decentre_x"})
        self.assertIsNone(parameters["pair_shift"]["binds"])
        self.assertIn("one element by id", parameters["pair_shift"]["unbound_reason"])
        compensator = report(self.out)["compensators"]["compensators"][0]
        self.assertEqual(compensator["binds"], {"element": "image", "surface": None, "field": "axial"})
        self.assertEqual(compensator["offsets_solved"], {"count": 9, "min": -0.2, "max": 0.3, "max_abs": 0.3})

    def test_what_the_study_did_not_simulate_is_listed(self):
        self.export()
        listed = {(r["element"], r["surface"], r["field"]): r["reason"] for r in report(self.out)["not_simulated"]}
        self.assertEqual(listed[("L1", "S1", "form")], "ENGINE_CANNOT_SIMULATE")
        self.assertEqual(listed[("L1", None, "homogeneity")], "ENGINE_CANNOT_SIMULATE")
        self.assertEqual(listed[("L1", None, "index_grade")], "NOT_IN_STUDY")
        self.assertEqual(listed[("L2", None, "surface_figure")], "ENGINE_CANNOT_SIMULATE")
        self.assertEqual(listed[("parameter:L2_tilt", None, None)], "NOT_IN_STUDY")
        self.assertNotIn(("L1", "S2", "R"), listed)  # perturbed by R2
        self.assertNotIn(("L1", None, "decentre_x"), listed)
        self.assertNotIn("SRC", {element for element, _s, _f in listed})  # a source is not manufactured
        logged = {(e["where"], e["field"]) for e in entries(self.out) if e["code"] == "TOLERANCE_NOT_SIMULATED"}
        self.assertEqual(len(logged), len(listed))
        self.assertIn(("L1/S1", "form"), logged)

    def test_the_loss_log_has_the_export_schema(self):
        self.export()
        log = json.loads((self.out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual((log["schema"], log["schema_version"], log["export"], log["written"]),
                         ("os-optics-kit.loss-log", 1, "tolerance-report", True))
        for entry in log["entries"]:
            self.assertEqual(list(entry), ["source", "code", "status", "where", "field", "detail"])
            self.assertEqual(entry["source"], "kit")
        codes = {e["code"] for e in log["entries"] if e["status"] == "DEGRADED"}
        self.assertEqual(codes, {"PARAM_UNBOUND", "SENSITIVITY_UNAVAILABLE", "SENSITIVITY_FLAGGED",
                                 "YIELD_SAMPLES_NOT_EVALUABLE", "COMPENSATION_INCOMPLETE", "TOLERANCE_NOT_SIMULATED"})
        for key in ("report_json", "report_md"):
            data = (self.out / log["files"][key]["name"]).read_bytes()
            self.assertEqual(log["files"][key]["sha256"], wc.sha256_bytes(data))

    def test_golden_files(self):
        code, *_ = self.export()
        self.assertEqual(code, 0)
        log = (self.out / "loss-log.json").read_text(encoding="utf-8")
        log = log.replace(self.temp.absolute().as_posix(), "<TMP>").replace(
            json.dumps(_version.__version__), '"<KIT_VERSION>"')
        produced = {"tolerance-report.json": (self.out / "tolerance-report.json").read_bytes(),
                    "tolerance-report.md": (self.out / "tolerance-report.md").read_bytes(),
                    "loss-log.json": log.encode("utf-8")}
        for name, data in produced.items():
            self.assertNotIn(b"\r", data)
            if UPDATE:
                (GOLDEN / name).write_bytes(data)
            self.assertEqual(data, (GOLDEN / name).read_bytes(), name)

    def test_output_is_deterministic(self):
        self.export()
        first = {p.name: p.read_bytes() for p in self.out.iterdir() if p.name != "loss-log.json"}
        self.export("--overwrite")
        self.assertEqual(first, {p.name: p.read_bytes() for p in self.out.iterdir() if p.name != "loss-log.json"})

    def test_without_a_sensitivity_study_the_budget_is_null_with_its_reason(self):
        code, reply, _ = self.export(sensitivity=False)
        self.assertEqual(code, 0)
        budget = report(self.out)["budgets"][0]
        self.assertEqual((budget["available"], budget["rss_total"]), (False, None))
        self.assertIn("no sensitivity study was given", budget["reason"])
        self.assertTrue(all(r["sensitivity"] is None and r["contribution"] is None for r in budget["rows"]))
        self.assertEqual(reply["rss_total"], {"spot": None})
        self.assertIn("SENSITIVITY_UNAVAILABLE", reply["degraded"])

    def test_no_compensation_is_null_with_its_reason(self):
        edit_json(self.tol / "summary.json", lambda s: s.pop("compensation"))
        code, *_ = self.export()
        document = report(self.out)
        self.assertEqual((code, document["compensators"], document["yield"]["compensated"]), (0, None, None))
        self.assertIn("no compensation", document["compensators_reason"])
        self.assertIn("no compensation", document["yield"]["compensated_reason"])

    def test_a_sensitivity_study_of_another_design_is_refused_and_the_report_still_written(self):
        edit_json(self.sens / "study.json", lambda s: s["base_project"].update(project_hash="b" * 64))
        code, reply, err = self.export()
        self.assertEqual((code, err, reply["status"]), (1, "", "REFUSED"))
        self.assertEqual(reply["refused"]["shown"], [{"code": "SENSITIVITY_STUDY_MISMATCH", "where": "sensitivity",
                                                      "field": "base_project"}])
        self.assertIn("is not the tolerance study's", reply["refused"]["details"][0])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()),
                         ["loss-log.json", "tolerance-report.json", "tolerance-report.md"])
        document = report(self.out)
        self.assertEqual(document["status"], "REFUSED")
        self.assertIsNone(document["budgets"][0]["rss_total"])
        self.assertEqual(document["yield"]["as_built"]["passes"], 8)  # what is not refused is still stated

    def test_incompatible_units_refuse_the_contribution(self):
        edit_json(self.sens / "summary.json", lambda s: s["parameters"][1].update(unit="mrad"))
        code, reply, _ = self.export()
        self.assertEqual((code, reply["refused"]["shown"][0]["code"]), (1, "SENSITIVITY_UNIT_MISMATCH"))
        rows = {r["parameter"]: r for r in report(self.out)["budgets"][0]["rows"]}
        self.assertIsNone(rows["L1_decentre_x"]["contribution"])
        self.assertAlmostEqual(rows["R2"]["rss_share"], 1.0)

    def test_a_zero_tolerance_study_refuses_the_yield(self):
        edit_json(self.tol / "summary.json", lambda s: s["sampling"].update(zero_tolerance=True))
        code, reply, _ = self.export()
        self.assertEqual((code, reply["refused"]["shown"][0]["code"], reply["yield"]), (1, "ZERO_TOLERANCE_STUDY", None))

    def test_invalid_input_exits_4_and_writes_nothing(self):
        def counts(key, numerator, denominator):
            return lambda tol: edit_json(tol / "summary.json", lambda s: s["counts"][key].update(
                numerator=numerator, denominator=denominator))

        def spec_binds(index, binds):
            return lambda tol: edit_json(tol / "study.json",
                                         lambda s: s["spec"]["parameters"][index].update(binds=binds))

        cases = [
            ("INPUT_NOT_FOUND", None),
            ("STUDY_INVALID", lambda tol: (tol / "summary.json").unlink()),
            ("STUDY_INVALID", lambda tol: (tol / "summary.json").write_text("{not json", encoding="utf-8")),
            ("STUDY_INVALID", lambda tol: edit_json(tol / "summary.json",
                                                    lambda s: s["parameters"][0].pop("distribution"))),
            ("BINDS_INVALID", spec_binds(0, {"element": "L1", "field": "R", "extra": 1})),
            ("BINDS_INVALID", spec_binds(2, {"element": "L9", "field": "axial"})),
            ("PROJECT_MISMATCH", lambda tol: edit_json(tol / "samples" / "s0000" / "project.json",
                                                       lambda p: p["components"].pop())),
            ("STUDY_INVALID", counts("pass_fraction", 12, 10)),  # numerator > denominator
            ("STUDY_INVALID", counts("pass_fraction", True, 10)),  # a bool is not a count
            ("STUDY_INVALID", counts("pass_fraction", 8, False)),
            ("STUDY_INVALID", counts("pass_fraction", -1, 10)),  # negative counts
            ("STUDY_INVALID", counts("pass_fraction", -3, -1)),
            ("STUDY_INVALID", counts("pass_fraction", 8.0, 10)),
            ("STUDY_INVALID", counts("pass_fraction_among_evaluable", 10, 9)),
            ("STUDY_INVALID", lambda tol: edit_json(tol / "summary.json",
                                                    lambda s: s["compensation"].update(requested=8))),
            ("STUDY_INVALID", lambda tol: edit_json(tol / "summary.json",
                                                    lambda s: s["counts"]["by_outcome"].update(FAIL=-1))),
            ("STUDY_INVALID", lambda tol: edit_json(tol / "samples" / "s0000" / "sample.json",
                                                    lambda r: r.update(targets={"spot": 0.02}))),
            # a malformed compensation block is an input error too, not a crash
            ("STUDY_INVALID", lambda tol: edit_json(tol / "summary.json",
                                                    lambda s: s.update(compensation=[]))),
            ("STUDY_INVALID", lambda tol: edit_json(tol / "summary.json",
                                                    lambda s: s["compensation"].update(compensated_or_as_built=[]))),
            ("STUDY_INVALID", lambda tol: edit_json(tol / "summary.json", lambda s: s["compensation"][
                "compensated_or_as_built"].update(by_outcome=[]))),
            ("STUDY_INVALID", lambda tol: edit_json(tol / "summary.json",
                                                    lambda s: s["compensation"].update(states={"FAILED": -1}))),
            ("STUDY_INVALID", lambda tol: edit_json(tol / "summary.json",
                                                    lambda s: s["compensation"].update(compensators={}))),
        ]
        for index, (expected, damage) in enumerate(cases):
            with self.subTest(case=index, code=expected):
                self.tol, self.sens = write_study(self.temp / f"case{index}")
                if damage is None:
                    self.tol = self.temp / "missing"
                else:
                    damage(self.tol)
                self.out = self.temp / f"out{index}"
                code, reply, err = self.export()
                self.assertEqual((code, reply), (4, None))
                self.assertEqual(json.loads(err)["error"]["code"], expected)
                self.assertFalse(self.out.exists())

    def test_no_pass_and_no_failure_end_the_wilson_interval_at_0_and_1(self):
        for n in range(1, 200):
            self.assertEqual(export_tolerance.wilson(0, n)["low"], 0.0)
            self.assertEqual(export_tolerance.wilson(n, n)["high"], 1.0)

    def test_wilson_refuses_what_is_not_a_count(self):
        self.assertIsNone(export_tolerance.wilson(0, 0))
        for passes, n in ((12, 10), (True, 10), (1, True), (-1, 3), (1, -3), (0.5, 2)):
            with self.subTest(passes=passes, n=n), self.assertRaisesRegex(ValueError, "0 <= passes <= n"):
                export_tolerance.wilson(passes, n)

    def test_the_sensitivity_dir_must_be_a_sensitivity_study(self):
        code, _, err = invoke(cli.main, ["export", "tolerance-report", "--tolerance", str(self.tol), "--sensitivity",
                                         str(self.tol), "--out", str(self.out)])
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "STUDY_INVALID"))

    def test_bad_share_and_output_protection(self):
        code, _, err = self.export("--share", "0")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "BAD_ARGUMENT"))
        self.out.mkdir()
        (self.out / "notes.txt").write_text("keep", encoding="utf-8")
        code, _, err = self.export()
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "OUTPUT_EXISTS"))
        (self.out / "tolerance-report.md").write_text("stale", encoding="utf-8")
        code, *_ = self.export("--overwrite")
        self.assertEqual(code, 0)
        self.assertEqual((self.out / "notes.txt").read_text(encoding="utf-8"), "keep")
        self.assertTrue((self.out / "tolerance-report.md").read_text(encoding="utf-8").startswith("# Tolerance report"))

    def test_an_explicit_project_must_be_the_study_base(self):
        project = self.temp / "project.json"
        wc.write_json(project, PROJECT)
        code, *_ = self.export(project)
        self.assertEqual(code, 0)
        self.assertEqual(report(self.out)["inputs"]["project"]["source"], "argument")
        other = copy.deepcopy(PROJECT)
        other["components"][1]["optical_model_id"] = "thin-l2"
        wc.write_json(project, other)
        code, _, err = self.export(project, "--overwrite")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "PROJECT_MISMATCH"))

    def test_without_a_project_the_unlisted_elements_are_named(self):
        (self.tol / "samples" / "s0000" / "project.json").unlink()
        code, *_ = self.export()
        document = report(self.out)
        self.assertEqual(code, 0)
        self.assertIsNone(document["inputs"]["project"])
        self.assertIn(("project", None, None), {(r["element"], r["surface"], r["field"])
                                                 for r in document["not_simulated"]})
        parameters = {p["name"]: p for p in document["parameters"]}
        self.assertIsNone(parameters["R2"]["binds"])  # the model's component needs the Project
        self.assertIn("needs the Project", parameters["R2"]["unbound_reason"])

    def test_help_and_report_without_the_engine(self):
        done = run_blocked(["os_optics"], "export", "tolerance-report", "--help")
        self.assertEqual(done.returncode, 0, done.stderr)
        for text in ("--tolerance", "--sensitivity", "--share", "--overwrite", "TOLERANCE_NOT_SIMULATED"):
            self.assertIn(text, done.stdout)
        done = run_blocked(["os_optics"], "export", "tolerance-report", "--tolerance", str(self.tol), "--sensitivity",
                           str(self.sens), "--out", str(self.out))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["status"], "EXPORTED")
        self.nominal_target(lambda row: row.update(quantity_state="BOUNDED"))
        done = run_blocked(["os_optics"], "export", "tolerance-report", "--tolerance", str(self.tol), "--sensitivity",
                           str(self.sens), "--out", str(self.out), "--overwrite")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("NOMINAL_NOT_EXACT", json.loads(done.stdout)["degraded"])
        self.assertIsNone(report(self.out)["budgets"][0]["margin_used"])
        edit_json(self.tol / "summary.json", lambda s: s["counts"]["pass_fraction"].update(numerator=12))
        out = self.temp / "blocked-invalid"
        done = run_blocked(["os_optics"], "export", "tolerance-report", "--tolerance", str(self.tol), "--out", str(out))
        self.assertEqual((done.returncode, json.loads(done.stderr)["error"]["code"]), (4, "STUDY_INVALID"))
        self.assertFalse(out.exists())


# --------------------------------------------------------------------------------------------- Engine fixtures

def _run_studies(tmp, tolerance_spec, spec_dir, sensitivity_spec):
    from os_optics_kit import sensitivity_analysis as sa, tolerance_study as ts

    tol, sens = Path(tmp) / "tol", Path(tmp) / "sens"
    ts.run_tolerance(tolerance_spec, tol, spec_dir=spec_dir, plots=False, report=False)
    sa.run_sensitivity(sensitivity_spec, sens, spec_dir=spec_dir, plots=False, report=False)
    return tol, sens


def _expected_budget(tol, sens, target):
    """``{parameter: contribution}`` from the two summaries, by hand (units: um -> um, mm -> mm, mrad -> mrad)."""
    tolerance = {p["name"]: max(abs(b) for b in p["distribution"]["bounds"])
                 for p in json.loads((tol / "summary.json").read_text(encoding="utf-8"))["parameters"]}
    pairs = {p["parameter"]: p
             for p in json.loads((sens / "summary.json").read_text(encoding="utf-8"))["sensitivities"]
             if p["target"] == target}
    return {name: abs(pairs[name]["derivative"] * t)
            + (abs(pairs[name]["second_difference"]) * t * t / 2 if "NEAR_EXTREMUM" in pairs[name]["flags"] else 0.0)
            for name, t in tolerance.items() if name in pairs}


@requires_engine
class EngineFixtureTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TempDir())

    def check_budgets(self, tol, sens, document):
        for budget in document["budgets"]:
            if budget["margin"]["value"] is not None:  # only an exact nominal value gives a margin
                self.assertEqual(budget["margin"]["nominal_value_kind"], "EXACT", budget["target"])
            if not budget["available"]:
                continue
            expected = _expected_budget(tol, sens, budget["target"])
            total = math.sqrt(sum(c * c for c in expected.values()))
            self.assertAlmostEqual(budget["rss_total"], total, delta=1e-12 * max(1.0, total), msg=budget["target"])
            for row in budget["rows"]:
                if row["parameter"] in expected:
                    self.assertAlmostEqual(row["contribution"], expected[row["parameter"]], delta=1e-15)
                    if total > 0:
                        self.assertAlmostEqual(row["rss_share"], expected[row["parameter"]] ** 2 / total ** 2,
                                               places=12)

    def check_yield(self, tol, document):
        summary = json.loads((tol / "summary.json").read_text(encoding="utf-8"))
        passes, n = summary["counts"]["pass_fraction"]["numerator"], summary["counts"]["pass_fraction"]["denominator"]
        low, high = wilson(passes, n)
        interval = document["yield"]["as_built"]["wilson_95"]
        self.assertAlmostEqual(interval["low"], max(0.0, low), places=12)
        self.assertAlmostEqual(interval["high"], min(1.0, high), places=12)
        compensated = summary["compensation"]["compensated_or_as_built"]["by_outcome"]["PASS"]
        low, high = wilson(compensated, n)
        interval = document["yield"]["compensated"]["wilson_95"]
        self.assertAlmostEqual(interval["low"], max(0.0, low), places=12)
        self.assertAlmostEqual(interval["high"], min(1.0, high), places=12)

    def check_bindings(self, tol, out):
        names = [p["name"] for p in json.loads((tol / "summary.json").read_text(encoding="utf-8"))["parameters"]]
        logged = [e["where"] for e in entries(out) if e["code"] in ("PARAM_BOUND", "PARAM_UNBOUND")
                  and e["where"].startswith("parameter:")]
        self.assertEqual(logged, [f"parameter:{name}" for name in names])

    def test_refocus_fixture(self):
        spec = json.loads(REFOCUS.read_text(encoding="utf-8"))
        spec["parameters"][0]["binds"] = {"element": "L2", "field": "axial"}
        sensitivity = {"design": spec["design"], "targets": spec["targets"],
                       "parameters": [{**{k: p[k] for k in ("name", "unit", "ops") if k in p},
                                       **({"nominal": p["nominal"]} if "nominal" in p else {}),
                                       "steps": [0.01, 0.1] if p["unit"] == "mm" else [0.5, 5]}
                                      for p in spec["parameters"]]}
        tol, sens = _run_studies(self.temp, spec, REFOCUS.parent, sensitivity)
        summary = json.loads((tol / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["parameters"][0]["binds"], {"element": "L2", "surface": None, "field": "axial"})
        self.assertNotIn("binds", summary["parameters"][1])  # a parameter without binds writes what it wrote before
        out = self.temp / "out"
        code, reply, err = invoke(cli.main, ["export", "tolerance-report", "--tolerance", str(tol), "--sensitivity",
                                             str(sens), "--out", str(out)])
        self.assertEqual((code, err, reply["status"], reply["unbound"]), (0, "", "EXPORTED", []))
        document = report(out)
        parameters = {p["name"]: p for p in document["parameters"]}
        self.assertEqual(parameters["L2_axial"]["binds_source"], "spec")
        self.assertEqual((parameters["source_waist_radius"]["binds"], parameters["source_waist_radius"]["binds_source"]),
                         ({"element": "SRC", "surface": None, "field": "waist_radius"}, "inferred"))
        self.assertEqual(document["compensators"]["compensators"][0]["binds"],
                         {"element": "focus", "surface": None, "field": "axial"})
        self.check_budgets(tol, sens, document)
        self.check_yield(tol, document)
        self.check_bindings(tol, out)
        listed = {(r["element"], r["field"]) for r in document["not_simulated"]}
        self.assertIn(("L1", "axial"), listed)
        self.assertNotIn(("L2", "axial"), listed)

    def test_mirror_fixture(self):
        spec = json.loads(MIRROR.read_text(encoding="utf-8"))
        sensitivity = json.loads(MIRROR_SENSITIVITY.read_text(encoding="utf-8"))
        tol, sens = _run_studies(self.temp, spec, MIRROR.parent, sensitivity)
        out = self.temp / "out"
        code, reply, err = invoke(cli.main, ["export", "tolerance-report", "--tolerance", str(tol), "--sensitivity",
                                             str(sens), "--out", str(out)])
        self.assertEqual((code, err, reply["unbound"]), (0, "", []))
        document = report(out)
        fields = {p["name"]: p["binds"]["field"] for p in document["parameters"]}
        self.assertEqual(fields, {"mirror_tilt_y": "tilt_y", "mirror_tilt_x": "tilt_x",
                                  "source_offset_y": "decentre_x"})  # design y is the source's local x
        self.check_budgets(tol, sens, document)
        self.check_yield(tol, document)
        self.check_bindings(tol, out)
        log = entries(out)
        self.assertIn(("SENSITIVITY_UNAVAILABLE", "parameter:source_offset_y"), {(e["code"], e["where"]) for e in log})
        self.assertIn(("TOLERANCE_NOT_SIMULATED", "parameter:source_offset_z"), {(e["code"], e["where"]) for e in log})
        targets = {b["target"]: b for b in document["budgets"]}
        self.assertFalse(targets["far_pointing_u"]["available"])  # the sensitivity study does not differentiate it


if __name__ == "__main__":
    unittest.main()
