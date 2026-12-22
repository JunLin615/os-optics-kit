"""Current-pose clearances, distinct full limits and optional Engine finite contours."""

from __future__ import annotations

import copy
import json
import math
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from os_optics_kit import dfx_tool, workflow_common as wc
from os_optics_kit.cad import lens_source
from os_optics_kit.dfx import assembly, dfa, dfm, profile, thickness
from tests import dfx_fixtures_dfa as fx
from tests import lens_export_fixtures as lens
from tests.workflow_fixtures import TempDir, invoke, requires_engine


def project() -> dict:
    document = fx.touching_project()
    document["components"][2]["nominal_pose"]["position_mm"][2] = 4.25
    return document


def specification(document: dict, **extra) -> dict:
    return {"project_hash": dfa.project_hash(document), "travel_mm": [-0.2, 0.3], "moving": ["A"],
            "pairs": [["A", "B"]], **extra}


def seat(**extra) -> dict:
    return {"z_mm": 2, "width_mm": 0.4, "inner_radius_mm": 10.1, "outer_radius_mm": 10.4,
            "bond_width_mm": 0.2, **extra}


def row(result: dict, kind: str, target=None) -> dict:
    return next(r for r in result["checks"] if r["kind"] == kind and (target is None or r["subject"] == target))


class ValidationTests(unittest.TestCase):
    def test_bad_dimensions_missing_commands_and_unknown_options(self):
        base = {"project_hash": "ab" * 32, "travel_mm": [-1, 1], "moving": ["A"], "pairs": [["A", "B"]]}
        assembly.validate_assembly(base)
        for bad in ({"travel_mm": [1, -1]}, {"moving": []}, {"moving": ["A", "A"]}, {"pairs": [["A", "A"]]},
                    {"pairs": [["A", "B"], ["B", "A"]]}, {"gap_allowance_mm": math.nan}, {"travel_mm": [0, 10 ** 500]},
                    {"rims": {"A": {"S1": {"outer_radius_mm": True}}}}, {"unknown": 1},
                    {"seats": {"A": seat(bond_width_mm=0.45)}}, {"seats": {"A": seat(front_allowance_mm=-1)}},
                    {"hood": {"lip_z_mm": 1}}, {"pairs": []}):
            with self.subTest(bad=bad), self.assertRaises(wc.WorkflowError) as cm:
                assembly.validate_assembly({**base, **bad})
            self.assertEqual(cm.exception.code, "ASSEMBLY_INVALID")

    def test_gap_summary_separates_witness_and_controlling_bound(self):
        rows = [{"kind": "AIR_GAP", "subject": ["A", "B"], "value_mm": 0.4, "lower_mm": 0.4, "tight": True},
                {"kind": "AIR_GAP", "subject": ["B", "C"], "lower_mm": 0.1, "tight": False}]
        summary = assembly._minimum_gap(rows, 2)
        self.assertEqual(summary["pair"], ["A", "B"])
        self.assertEqual(summary["bound_pair"], ["B", "C"])
        self.assertEqual(summary["lower_mm"], 0.1)
        self.assertFalse(summary["tight"])
        self.assertEqual(summary["outcome"], "PASS")
        self.assertEqual(assembly._minimum_gap(rows, 3)["outcome"], "UNKNOWN")

    def test_unresolved_lower_bound_is_not_a_witness(self):
        for low, point, expected in ((-0.1, 0.1, "UNKNOWN"), (0, None, "UNKNOWN"), (None, 0, "FAIL"),
                                     (0.1, None, "PASS"), (-1, -0.1, "FAIL"), (math.ulp(1), 0, "FAIL")):
            self.assertEqual(dfa.clearance_outcome({"lower_mm": low, "value_mm": point}), expected)
        self.assertEqual(dfa.pose_outcome([]), "UNKNOWN")
        self.assertEqual(dfa.pose_outcome(["UNKNOWN", "PASS", "FAIL"]), "FAIL")


@requires_engine
class PoseTests(unittest.TestCase):
    def test_actual_negative_command_travel_limits_contact_and_overlap(self):
        doc = project()
        source = copy.deepcopy(doc)
        spec = specification(doc)
        for focus, verdict in ((-0.2, "PASS"), (-0.201, "FAIL"), (0.25, "FAIL"), (0.3, "FAIL")):
            with self.subTest(focus=focus):
                result = assembly.check_pose(doc, assembly=spec, focus_mm=focus)
                self.assertEqual(result["outcome"], verdict)
                self.assertEqual(result["negative_travel"], focus < 0)
                self.assertEqual(row(result, "TRAVEL")["outcome"], "FAIL" if focus < -0.2 else "PASS")
                gap = row(result, "AIR_GAP")
                self.assertAlmostEqual(gap["value_mm"], 0.25 - focus)
                self.assertAlmostEqual(result["minimum_air_gap"]["value_mm"], 0.25 - focus)
                self.assertEqual(result["minimum_air_gap"]["pair"], ["A", "B"])
                self.assertAlmostEqual(gap["points_mm"][0][2], 4 + focus)
                self.assertAlmostEqual(row(result["full_limits"], "AIR_GAP")["points_mm"][0][2], 4.3)
                self.assertEqual(gap["outcome"], "PASS" if focus < 0.25 else "FAIL")
                if focus >= 0.25:
                    issue = row(result, "ENGINE_SOLIDS")["issues"][0]
                    self.assertEqual(issue["code"], dfa.TOUCH if focus == 0.25 else dfa.OVERLAP)
                self.assertAlmostEqual(row(result["full_limits"], "AIR_GAP")["value_mm"], -0.05)
                self.assertEqual(result["full_limits"]["outcome"], "FAIL")
                self.assertEqual(result["project_hash"], spec["project_hash"])
                self.assertNotEqual(result["posed_project_hash"], spec["project_hash"])
                json.dumps(result, allow_nan=False)
        self.assertEqual(doc, source)

    def test_reversed_lens_and_common_translation_keep_the_same_world_gap(self):
        doc = project()
        pose = doc["components"][2]["nominal_pose"]
        pose["quaternion_wxyz"] = [0, 1, 0, 0]
        pose["position_mm"][2] = 8.25
        spec = specification(doc, moving=["A", "B"], seats={"B": seat(z_mm=6)})
        result = assembly.check_pose(doc, assembly=spec, focus_mm=-0.125)
        self.assertEqual(result["outcome"], "PASS")
        gap = row(result, "AIR_GAP")
        self.assertEqual(gap["faces"][1]["surface_id"], "S2")
        self.assertAlmostEqual(gap["value_mm"], 0.25)
        self.assertAlmostEqual(result["full_limits"]["minimum_air_gap"]["lower_mm"], 0.25)
        self.assertAlmostEqual(row(result, "BOND_BACK")["value_mm"], 2.15)

    def test_analytic_interior_minimum_and_nominal_thickness_parity(self):
        doc = project()
        a, b = [item["model"]["surfaces"] for item in doc["optical_models"]]
        a[1].update(radius_mm="20", conic="-1")
        b[0].update(aspheric_coefficients=["0.00025"])
        doc["components"][2]["nominal_pose"]["position_mm"][2] = 4.7
        result = assembly.check_pose(doc, assembly=specification(doc), focus_mm=0)
        gap = row(result, "AIR_GAP")  # 0.7 - r^2/40 + r^4/4000
        self.assertAlmostEqual(gap["value_mm"], 0.075, places=12)
        self.assertAlmostEqual(gap["r_mm"], math.sqrt(50), places=6)
        self.assertEqual(gap["region"], "INTERIOR")
        self.assertLessEqual(gap["lower_mm"], gap["value_mm"])
        self.assertTrue(gap["tight"])
        self.assertFalse(gap["exhausted"])
        selection = lens_source.read_selection(Path("p.json"), [], all_lenses=True, document=doc)
        self.assertEqual(len(selection.parts), 2)
        for part in selection.parts:
            wall = row(result, "WALL", part.element_id)
            expected = thickness.minimum(part)
            self.assertEqual((wall["value_mm"], wall["lower_mm"], wall["r_mm"], wall["tight"], wall["exhausted"]),
                             (expected.value, expected.bound, expected.r_mm, expected.tight, expected.exhausted))
            self.assertEqual(wall["edge"]["value_mm"], thickness.edge(part).value)

    def test_seat_limits_are_not_draws_and_track_the_command(self):
        doc = project()
        spec = specification(doc, seats={"A": seat(front_allowance_mm=0.8, back_allowance_mm=2.0)},
                             travel_mm=[-0.2, 0.2])
        result = assembly.check_pose(doc, assembly=spec, focus_mm=-0.1)
        self.assertEqual(result["outcome"], "PASS")
        self.assertAlmostEqual(row(result, "SEAT_RADIAL")["value_mm"], 0.1)
        self.assertAlmostEqual(row(result, "BOND_FRONT")["value_mm"], 1.9 - (40 - math.sqrt(1500)))
        self.assertAlmostEqual(row(result, "BOND_BACK")["value_mm"], 1.9)
        self.assertEqual(result["full_limits"]["outcome"], "FAIL")
        for side in ("BOND_FRONT", "BOND_BACK"):
            self.assertLess(row(result["full_limits"], side)["value_mm"], 0)
        # The metal seat keeps its width when the adhesive is narrowed.
        wide = seat(z_mm=1.36)
        spec["seats"]["A"] = wide
        self.assertEqual(assembly.check_pose(doc, assembly=spec, focus_mm=0)["outcome"], "FAIL")
        wide["bond_width_mm"] = 0.12
        narrowed = assembly.check_pose(doc, assembly=spec, focus_mm=0)
        self.assertEqual(narrowed["outcome"], "PASS")
        self.assertEqual(row(narrowed, "SEAT_RADIAL")["section"]["axial_band_mm"], [1.16, 1.56])

    def test_bond_contact_and_adjacent_inputs_are_translation_invariant(self):
        doc = project()
        for z, outcome in ((math.nextafter(3.9, 0), "PASS"), (3.9, "FAIL"), (math.nextafter(3.9, 4), "FAIL")):
            expected = Fraction("3.9") - Fraction(str(z))
            spec = specification(doc, seats={"A": seat(z_mm=z, width_mm=0.2)}, travel_mm=[-0.1, 0.1])
            for focus in (-0.1, 0, 0.1):
                with self.subTest(z=z, focus=focus):
                    result = assembly.check_pose(doc, assembly=spec, focus_mm=focus)
                    for report in (result, result["full_limits"]):
                        bond = row(report, "BOND_BACK")
                        self.assertEqual(report["outcome"], outcome)
                        self.assertEqual(bond["outcome"], outcome)
                        self.assertLessEqual(bond["lower_mm"], expected)
                        self.assertGreaterEqual(bond["value_mm"], expected)
                        if not expected:
                            self.assertEqual((bond["lower_mm"], bond["value_mm"]), (0, 0))
                            section = row(report, "SEAT_RADIAL")["section"]
                            self.assertEqual(bond["bond_band_mm"][1], section["back_z_mm"][0])
                    json.dumps(result, allow_nan=False)

    def test_decimal_allowances_exhaust_only_the_full_limit_clearance(self):
        doc = project()
        for allowance, outcome in ((math.nextafter(0.3, 0), "PASS"), (0.3, "FAIL"), (math.nextafter(0.3, 1), "FAIL")):
            seats = {"A": seat(z_mm=3.6, inner_radius_mm=10.3, radial_allowance_mm=allowance,
                               back_allowance_mm=allowance),
                     "B": seat(z_mm=4.65, front_allowance_mm=allowance)}
            spec = specification(doc, seats=seats, moving=["A", "B"])
            result = assembly.check_pose(doc, assembly=spec, focus_mm=0.137)
            for kind, key in (("SEAT_RADIAL", "A"), ("BOND_BACK", "A"), ("BOND_FRONT", "B")):
                with self.subTest(allowance=allowance, kind=kind):
                    self.assertEqual(row(result, kind, key)["outcome"], "PASS")
                    limit = row(result["full_limits"], kind, key)
                    self.assertEqual(limit["outcome"], outcome)
                    if allowance == 0.3:
                        self.assertEqual((limit["lower_mm"], limit["value_mm"]), (0, 0))

    def test_radial_contact_includes_a_decentred_lens(self):
        doc = project()
        doc["optical_models"][0]["model"]["edge_radius_mm"] = "10.1"
        for x, y, sign in ((0.2, 0, 0), (0.12, 0.16, 0), (0.1, 0.1, 1), (0.2, 0.1, -1)):
            doc["components"][1]["nominal_pose"]["position_mm"][:2] = [x, y]
            hood = {"parts": ["A"], "opening_radius_mm": 5, "bore_radius_mm": 10.3, "lip_z_mm": -1}
            spec = specification(doc, seats={"A": seat(inner_radius_mm=10.3)}, hood=hood)
            result = assembly.check_pose(doc, assembly=spec, focus_mm=0)
            for kind in ("SEAT_RADIAL", "HOOD_RADIAL"):
                with self.subTest(x=x, y=y, kind=kind):
                    check = row(result, kind)
                    self.assertEqual(check["outcome"], "PASS" if sign > 0 else "FAIL")
                    if sign == 0:
                        self.assertEqual((check["lower_mm"], check["value_mm"]), (0, 0))

    def test_contact_at_closed_travel_endpoint_is_independent_of_starting_command(self):
        doc = project()
        doc["components"][2]["nominal_pose"]["position_mm"][2] = 4.4
        doc["optical_models"][1]["model"]["edge_radius_mm"] = "11"
        seats = {"A": seat(z_mm=3.95, width_mm=0.7, bond_width_mm=0.02),
                 "B": seat(z_mm=4.6, inner_radius_mm=11.1, outer_radius_mm=11.4)}
        spec = specification(doc, travel_mm=[-0.1, 0.1], seats=seats, gap_allowance_mm=0.3)
        for focus in (-0.1, 0, 0.1):
            result = assembly.check_pose(doc, assembly=spec, focus_mm=focus)
            for kind in ("AIR_GAP", "SEAT_TO_LENS"):
                with self.subTest(kind=kind, focus=focus):
                    limit = row(result["full_limits"], kind)
                    self.assertEqual(limit["outcome"], "FAIL")
                    self.assertEqual((limit["lower_mm"], limit["value_mm"]), (0, 0))
            self.assertEqual(row(result, "SEAT_TO_LENS")["outcome"], "FAIL" if focus == 0.1 else "PASS")
            self.assertEqual(row(result, "TRAVEL")["outcome"], "PASS")
        spec["seats"] = {"A": seat(z_mm=3.9), "B": seat(z_mm=4.4)}
        result = assembly.check_pose(doc, assembly=spec, focus_mm=0)
        self.assertEqual(row(result, "SEAT_TO_SEAT")["outcome"], "PASS")
        self.assertEqual(row(result["full_limits"], "SEAT_TO_SEAT")["value_mm"], 0)
        spec["travel_mm"] = [0.0, 1.0]  # both endpoints clear, but the centres cross
        result = assembly.check_pose(doc, assembly=spec, focus_mm=0)
        self.assertLess(row(result["full_limits"], "SEAT_TO_SEAT")["value_mm"], 0)

    def test_decimal_vertex_position_does_not_leave_an_air_gap_after_allowance(self):
        doc = project()
        doc["optical_models"][0]["model"]["surfaces"][1]["vertex_z_mm"] = "4.1"
        doc["components"][2]["nominal_pose"]["position_mm"][2] = 4.4
        spec = specification(doc, moving=["A", "B"], gap_allowance_mm=0.3)
        for focus in (-0.137, 0, 0.1):
            result = assembly.check_pose(doc, assembly=spec, focus_mm=focus)
            self.assertEqual(result["outcome"], "PASS")
            gap = result["full_limits"]["minimum_air_gap"]
            self.assertEqual((gap["lower_mm"], gap["value_mm"], gap["outcome"]), (0, 0, "FAIL"))
        from os_optics import optical_solids

        if hasattr(optical_solids, "RimSpec"):
            spec["rims"] = {"A": {"S2": {"outer_radius_mm": 10}}}
            result = assembly.check_pose(doc, assembly=spec, focus_mm=0)
            gap = result["full_limits"]["minimum_air_gap"]
            self.assertEqual((gap["lower_mm"], gap["value_mm"], gap["outcome"]), (0, 0, "FAIL"))
        doc["components"][1]["nominal_pose"]["position_mm"][0] = 0.01
        spec = specification(doc, moving=["A", "B"], gap_allowance_mm=0.3)
        result = assembly.check_pose(doc, assembly=spec, focus_mm=0.1)
        # A decentered pair only provides a lower bound. It cannot witness a zero or prove a pass.
        gap = result["full_limits"]["minimum_air_gap"]
        self.assertEqual(gap["outcome"], "UNKNOWN")
        self.assertIsNone(gap["value_mm"])
        self.assertLessEqual(gap["lower_mm"], 0)

    def test_hood_radial_stack_reaches_the_highest_point_of_either_cone(self):
        doc = project()
        for slope, inner, lip in ((1, 10.1, 1.5), (-1, 10.35, 1.7)):
            hood = {"parts": ["A"], "opening_radius_mm": 10.3, "bore_radius_mm": 11, "lip_z_mm": lip,
                    "radial_allowance_mm": 0.1, "slope": slope, "moving": True}
            spec = specification(doc, moving=["B"], travel_mm=[-0.1, 0.1],
                                 seats={"A": seat(inner_radius_mm=inner)}, hood=hood)
            result = assembly.check_pose(doc, assembly=spec, focus_mm=-0.1)
            self.assertEqual(row(result, "HOOD_TO_SEAT_LIP")["outcome"], "PASS")
            limit = row(result["full_limits"], "HOOD_TO_SEAT_LIP")
            self.assertEqual(limit["at_focus_mm"], 0.1)
            self.assertEqual((limit["value_mm"], limit["outcome"]), (0, "FAIL"))

    def test_hood_opening_over_the_seat_needs_radial_or_axial_clearance(self):
        doc = project()
        for lip, radial, axial, slope, moving, expected in (
            (2, 0.2, 0, 0, False, "FAIL"), (2, 0.1, 0, 0, False, "FAIL"), (2, 0.09, 0, 0, False, "PASS"),
            (1.69, 0.2, 0, 0, False, "PASS"), (1.7, 0.2, 0, 0, False, "FAIL"), (1.7, 0.2, 0, 0, True, "PASS"),
            (1.6, 0.2, 0.1, 0, False, "FAIL"), (1.6, 0.2, 0, 1, False, "FAIL")
        ):
            hood = {"parts": ["A"], "opening_radius_mm": 10.5, "bore_radius_mm": 11, "lip_z_mm": lip,
                    "radial_allowance_mm": radial, "axial_allowance_mm": axial, "slope": slope, "moving": moving}
            spec = specification(doc, travel_mm=[-0.1, 0.1], seats={"A": seat()}, hood=hood)
            with self.subTest(hood=hood):
                result = assembly.check_pose(doc, assembly=spec, focus_mm=0.1)
                self.assertEqual(result["outcome"], "PASS")
                self.assertEqual(row(result, "HOOD_TO_SEAT_OPENING")["outcome"], "PASS")
                self.assertEqual(row(result["full_limits"], "HOOD_TO_SEAT_OPENING")["outcome"], expected)
                self.assertEqual(result["full_limits"]["outcome"], expected)

    def test_finite_annulus_sweeps_into_other_lens_even_with_positive_optical_gap(self):
        doc = project()
        doc["optical_models"][1]["model"]["edge_radius_mm"] = "11"
        spec = specification(doc, seats={"A": seat(z_mm=3.95, bond_width_mm=0.02)}, travel_mm=[-0.2, 0.2])
        result = assembly.check_pose(doc, assembly=spec, focus_mm=0)
        self.assertEqual(result["outcome"], "PASS")
        self.assertGreater(row(result["full_limits"], "AIR_GAP")["lower_mm"], 0)
        self.assertLess(row(result["full_limits"], "SEAT_TO_LENS")["value_mm"], 0)
        result = assembly.check_pose(doc, assembly=spec, focus_mm=0.2)
        self.assertEqual(row(result, "SEAT_TO_LENS")["outcome"], "FAIL")
        self.assertEqual(result["outcome"], "FAIL")

    def test_front_cone_minimum_between_ends_and_relative_motion(self):
        doc = project()
        hood = {"parts": ["A"], "opening_radius_mm": 1, "bore_radius_mm": 11, "lip_z_mm": -0.2, "slope": 0.1}
        spec = specification(doc, hood=hood)
        result = assembly.check_pose(doc, assembly=spec, focus_mm=0)
        lip = row(result, "HOOD_LIP")
        self.assertAlmostEqual(lip["r_mm"], 40 * 0.1 / math.sqrt(1.01), places=6)
        self.assertGreater(lip["lower_mm"], 0)
        self.assertLess(row(result["full_limits"], "HOOD_LIP")["value_mm"], 0)
        hood["moving"] = True
        moved = assembly.check_pose(doc, assembly=spec, focus_mm=-0.2)
        self.assertAlmostEqual(row(moved, "HOOD_LIP")["value_mm"], lip["value_mm"])
        self.assertAlmostEqual(row(moved["full_limits"], "HOOD_LIP")["value_mm"], lip["value_mm"])

    def test_stale_fixture_refusal_and_actual_project_binding(self):
        nominal = project()
        spec = specification(nominal)
        actual = copy.deepcopy(nominal)
        actual["components"][2]["nominal_pose"]["position_mm"][2] += 0.05
        with self.assertRaises(wc.WorkflowError) as cm:
            assembly.check_pose(actual, assembly=spec, focus_mm=0)
        self.assertEqual(cm.exception.code, "ASSEMBLY_PROJECT_MISMATCH")
        result = assembly.check_pose(actual, assembly=spec, focus_mm=0.1, nominal_project=nominal)
        self.assertNotEqual(result["project_hash"], result["nominal_project_hash"])
        self.assertAlmostEqual(row(result, "AIR_GAP")["value_mm"], 0.2)
        with self.assertRaises(wc.WorkflowError):
            assembly.check_pose(nominal, assembly=spec, focus_mm=math.nan)
        with self.assertRaises(wc.WorkflowError):
            assembly.validate_assembly({**spec, "moving": ["missing"]}, nominal_project=nominal)

    def test_off_axis_separating_plane_is_one_sided(self):
        doc = project()
        doc["components"][1]["nominal_pose"]["position_mm"][0] = 0.01
        result = assembly.check_pose(doc, assembly=specification(doc), focus_mm=0.1)
        gap = row(result, "AIR_GAP")
        self.assertEqual(gap["method"], "SEPARATING_PLANES")
        self.assertNotIn("value_mm", gap)
        self.assertAlmostEqual(gap["lower_mm"], 0.15)
        self.assertFalse(gap["tight"])

    def test_profile_cut_and_genuine_inflection_are_inside_the_proof(self):
        doc = project()
        a, b = [item["model"]["surfaces"] for item in doc["optical_models"]]
        doc["components"][2]["nominal_pose"]["position_mm"][2] = 4.7
        a[1].update(radius_mm="20", conic="-1", edge_radius_mm="6", clear_radius_mm="5")
        b[0].update(aspheric_coefficients=["0.00025"])
        result = assembly.check_pose(doc, assembly=specification(doc), focus_mm=0)
        gap = row(result, "AIR_GAP")
        self.assertAlmostEqual(gap["r_mm"], 6)
        self.assertAlmostEqual(gap["value_mm"], 0.7 - 36 / 40 + 36 ** 2 / 4000)
        self.assertTrue(gap["tight"])
        del a[1]["edge_radius_mm"]
        del b[0]["aspheric_coefficients"]
        a[1].update(aspheric_coefficients=["-0.00025"])
        inflected = assembly.check_pose(doc, assembly=specification(doc), focus_mm=0)
        self.assertEqual(inflected["outcome"], "PASS")
        self.assertAlmostEqual(row(inflected, "AIR_GAP")["r_mm"], math.sqrt(50), places=6)

    def test_tilted_matching_profiles_have_overlapping_z_ranges_but_proven_clearance(self):
        doc = project()
        a, b = [item["model"]["surfaces"] for item in doc["optical_models"]]
        for surface in (a[1], b[0]):
            surface.update(radius_mm="20", conic="-1")
        pose = doc["components"][1]["nominal_pose"]
        pose["position_mm"][0] = 0.01
        pose["quaternion_wxyz"] = [math.cos(0.0005), 0, math.sin(0.0005), 0]
        spec = specification(doc, seats={"A": seat(z_mm=2.5)})
        result = assembly.check_pose(doc, assembly=spec, focus_mm=0.1)
        gap = row(result, "AIR_GAP")
        self.assertEqual(gap["method"], "ANNULAR_BOUNDS")
        self.assertGreater(gap["lower_mm"], 0)
        self.assertLess(gap["lower_mm"], 0.15)
        self.assertNotIn("value_mm", gap)
        self.assertEqual(row(result, "SEAT_RADIAL")["outcome"], "PASS")
        self.assertIsNone(row(result, "SEAT_RADIAL")["value_mm"])

    def test_seats_and_hood_can_interfere_even_when_the_lenses_clear(self):
        doc = project()
        seats = {"A": seat(z_mm=3.9, bond_width_mm=0.05), "B": seat(z_mm=4.35, bond_width_mm=0.05)}
        spec = specification(doc, seats=seats, travel_mm=[-0.2, 0.2])
        result = assembly.check_pose(doc, assembly=spec, focus_mm=0)
        self.assertEqual(result["outcome"], "PASS")
        self.assertEqual(row(result["full_limits"], "SEAT_TO_SEAT")["outcome"], "FAIL")
        spec["hood"] = {"parts": ["A"], "opening_radius_mm": 8, "bore_radius_mm": 10.2, "lip_z_mm": -1}
        result = assembly.check_pose(doc, assembly=spec, focus_mm=0.1)
        self.assertEqual(row(result, "AIR_GAP")["outcome"], "PASS")
        self.assertEqual(row(result, "SEAT_TO_SEAT")["outcome"], "FAIL")
        self.assertEqual(row(result, "HOOD_TO_SEAT_RADIAL")["outcome"], "FAIL")

    def test_stationary_wall_point_inside_a_tangent_shoulder(self):
        from os_optics import optical_solids

        if not hasattr(optical_solids, "RimSpec"):
            self.skipTest("this Engine has no explicit rims")
        doc = project()
        a = doc["optical_models"][0]["model"]["surfaces"]
        a[0]["edge_radius_mm"] = "9.5"
        a[1]["radius_mm"] = "100"
        doc["components"][2]["nominal_pose"]["position_mm"][2] = 6
        spec = specification(doc, rims={"A": {"S1": {"outer_radius_mm": 10, "shoulder_radius_mm": 0.05}}})
        result = assembly.check_pose(doc, assembly=spec, focus_mm=0)
        wall = row(result, "WALL", "A")
        rim = wall["rims"]["S1"]
        self.assertEqual(wall["faces"][0]["layer"], "SHOULDER")
        self.assertTrue(rim["profile_stop_mm"] < wall["r_mm"] < rim["platform_start_mm"])
        self.assertLess(wall["value_mm"], wall["edge"]["value_mm"])
        self.assertTrue(wall["tight"])

    def test_preserve_conservative_and_real_intersections(self):
        for radius, finite_positive in (("4", True), ("7", False)):
            doc = project()
            a = doc["optical_models"][0]["model"]["surfaces"]
            a[0] = lens.surface("S1", "0", clear="9")
            a[1] = lens.surface("S2", "3", radius="-5", conic="-1", clear="3", edge_radius_mm=radius)
            selected = lens_source.read_selection(Path("test.json"), ["A"], document=doc)
            rows = dfm.measure(selected.parts, selected.problems)
            minimum = next(r for r in rows if r.metric_id == "min_thickness_mm")
            self.assertEqual(minimum.reason, "GLASS_BODY_INVALID")
            self.assertEqual(minimum.details["engine_code"], "SURFACES_INTERSECT")
            self.assertEqual(minimum.details["engine_gap"]["min_thickness_mm"] > 0, finite_positive)
            self.assertLess(minimum.details["engine_finding"]["value_mm"], 0)
            spec = specification(doc, rims={"A": {"S2": {"outer_radius_mm": 10}}})
            self.assertEqual(assembly.check_pose(doc, assembly=spec, focus_mm=0)["outcome"], "FAIL")

    def test_hemisphere_platform_preserves_the_edge_limit(self):
        from os_optics import optical_solids

        doc = project()
        a = doc["optical_models"][0]["model"]["surfaces"]
        a[0].update(clear_radius_mm="6", radius_mm="7", edge_radius_mm="7")
        a[1].update(clear_radius_mm="6", vertex_z_mm="7.99999995", aspheric_coefficients=["0.000000000001"])
        doc["components"][2]["nominal_pose"]["position_mm"][2] = 20
        choices = [{}]
        if hasattr(optical_solids, "RimSpec"):
            choices.append({"A": {"S1": {"outer_radius_mm": 10}}})
        for rims in choices:
            with self.subTest(rims=rims):
                result = assembly.check_pose(doc, assembly=specification(doc, rims=rims), focus_mm=0,
                                             profile=profile.load())
                edge = row(result, "WALL", "A")["edge"]
                self.assertAlmostEqual(edge["value_mm"], 0.99999996, places=12)
                measured = next(r for r in result["manufacture"]["rows"]
                                if r["subject"]["id"] == "A" and r["rule_id"] == "FAB.ET.MIN")
                self.assertEqual(measured["outcome"], "ADVISORY")

    def test_no_engine_rim_support_is_explicit(self):
        from os_optics import optical_solids

        doc = project()
        spec = specification(doc, rims={"A": {"S1": {"outer_radius_mm": 10}}})
        with patch.object(optical_solids, "RimSpec", None, create=True):
            result = assembly.check_pose(doc, assembly=spec, focus_mm=0)
        self.assertEqual(result["outcome"], "UNKNOWN")
        self.assertEqual(row(result, "ENGINE_RIMS")["reason"], "RIM_INSPECTION_UNAVAILABLE")
        self.assertEqual(result["full_limits"]["outcome"], "UNKNOWN")

    def test_explicit_shoulder_platform_bevel_and_thickness_profile(self):
        from os_optics import optical_solids

        if not hasattr(optical_solids, "RimSpec"):
            self.skipTest("this Engine has no explicit rims")
        doc = project()
        doc["optical_models"][0]["model"]["surfaces"][0]["conic"] = "-1"
        spec = specification(doc, rims={"A": {"S1": {"outer_radius_mm": 10.1, "bevel_width_mm": 0.02,
                                                     "shoulder_radius_mm": 0.05},
                                              "S2": {"outer_radius_mm": 10.1, "bevel_width_mm": 0.02}}})
        result = assembly.check_pose(doc, assembly=spec, focus_mm=-0.1, profile=profile.load())
        self.assertEqual(result["outcome"], "PASS")
        wall = row(result, "WALL", "A")
        self.assertAlmostEqual(wall["value_mm"], 4 - 100 / 80 - 0.04)
        self.assertTrue(wall["tight"])
        self.assertEqual(wall["r_mm"], 10.1)
        self.assertEqual(wall["faces"][0]["layer"], "BEVEL")
        self.assertGreater(wall["rims"]["S1"]["platform_start_mm"], 10)
        measured = next(r for r in result["manufacture"]["rows"] if r["subject"]["id"] == "A")
        self.assertAlmostEqual(float(measured["metric"]["value"]), wall["value_mm"])
        self.assertEqual(measured["details"]["rims"], wall["rims"])

    def test_cli_identity_required_focus_duplicates_and_profile(self):
        with TempDir() as tmp:
            doc = project()
            source = fx.write(tmp, "project.json", doc)
            spec = fx.write(tmp, "fixture.json", specification(doc))
            code, identity, _ = invoke(dfx_tool.main, ["pose", str(source), "--identity"])
            self.assertEqual(code, 0)
            self.assertEqual(identity["project_hash"], dfa.project_hash(doc))
            args = ["pose", str(source), "--assembly", str(spec)]
            self.assertEqual(invoke(dfx_tool.main, args)[0], 4)
            args += ["--focus-mm", "-0.12", "--profile", "public-screening"]
            code, result, err = invoke(dfx_tool.main, args)
            self.assertEqual(code, 0, err)
            self.assertEqual(result["outcome"], "PASS")
            # The public profile deliberately disables this limit for conventional spherical polishing.
            self.assertFalse(result["manufacture"]["rows"])
            rules = result["manufacture"]["coverage"]["rules"]
            self.assertEqual(next(r for r in rules if r["rule_id"] == "FAB.ET.MIN")["disabled_subjects"], ["A", "B"])
            spec.write_text('{"moving":["A"],"moving":["B"]}', encoding="utf-8")
            code, _, err = invoke(dfx_tool.main, args)
            self.assertEqual(code, 4)
            self.assertEqual(json.loads(err)["error"]["code"], "ASSEMBLY_INVALID")
