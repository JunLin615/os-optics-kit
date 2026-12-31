"""Local coordinates, world targets, finite receiver windows and fixed-sample free flight."""

from __future__ import annotations

from copy import deepcopy
import json
import math
import random
import unittest
from unittest.mock import patch

from os_optics_kit import geometry3d as g
from os_optics_kit.observation.imaging import focus_scan, mirror_point, spot_metrics

BOARD = {"center_mm": [0, 0, 0], "normal": [0, 0, 1]}
FRAME = {"center_mm": [0, 0, 6], "u": [1, 0, 0], "v": [0, 1, 0], "normal": [0, 0, 1]}


def ray(u, v, power=1, **kwargs):
    return dict(u_mm=u, v_mm=v, power_W=power, **kwargs)


def spot(rows, **opts):
    record = spot_metrics(rows, opts)
    json.dumps(record, allow_nan=False)
    field, = record["fields"]
    return field


def focus(rows, **opts):
    record = focus_scan(rows, opts)
    json.dumps(record, allow_nan=False)
    field, = record["fields"]
    return field


class ReceiverGeometryTests(unittest.TestCase):
    def test_rotated_mirror_is_an_involution_independent_of_normal_sign(self):
        normal = [0, .6, .8]
        center = [4, 2, -8]
        plane = {"normal": normal, "center_mm": center}
        p = [4, 5, -4]
        image = mirror_point(p, plane)
        self.assertEqual(image, [4, -1, -12])
        self.assertEqual(image, mirror_point(p, {**plane, "normal": g.scale(normal, -1)}))
        self.assertEqual(image, mirror_point(p, {**plane, "normal": [0, 3, 4]}))
        self.assertEqual(mirror_point(image, plane), p)
        self.assertEqual(mirror_point(center, plane), center)

    def test_power_quantiles_bias_and_spread_have_different_centers(self):
        rows = [ray(0, 0, .8), ray(3, 4, .2), ray(-100, -100, 0)]
        actual = spot(rows, target_uv_mm=[0, 0])
        self.assertAlmostEqual(actual["centroid_r80_mm"], 1)
        self.assertEqual(actual["target_r80_mm"], 0)
        self.assertAlmostEqual(actual["target_rms_mm"], math.sqrt(5))
        self.assertAlmostEqual(actual["centroid_rms_mm"], 2)
        self.assertAlmostEqual(actual["bias_uv_mm"][0], .6)
        self.assertAlmostEqual(actual["bias_uv_mm"][1], .8)
        self.assertAlmostEqual(actual["sigma_uv_mm"][0], 1.2)
        self.assertAlmostEqual(actual["sigma_uv_mm"][1], 1.6)
        self.assertIsNone(actual["distortion_fraction"])
        self.assertEqual(actual["distortion_status"], "at_center")
        self.assertIsNone(actual["target_normal_rms_mm"])
        other = spot(rows, fraction=1., target_uv_mm=[0, 0])
        self.assertEqual(other["target_radius_mm"], 5)
        self.assertNotIn("target_r80_mm", other)

    def test_fraction_boundary_uses_the_first_enclosing_radius_without_interpolation(self):
        rows = [ray(i + 1, 0, 1 / 70) for i in range(70)]
        self.assertEqual(spot(rows, target_uv_mm=[0, 0])["target_r80_mm"], 56.)
        fraction = math.nextafter(.8, 1.)
        self.assertEqual(spot(rows, target_uv_mm=[0, 0], fraction=fraction)["target_radius_mm"], 57.)

    def test_radius_uses_recorded_powers_before_normalization(self):
        for shift in (-700, 0, 700):
            rows = [ray(sign * i, 0, math.ldexp(w, shift))
                    for i, w in enumerate((1, 7, 2), 1) for sign in (-1, 1)]
            for ordered in (rows, rows[::-1]):
                actual = spot(ordered, target_uv_mm=[0, 0])
                self.assertEqual(actual["target_r80_mm"], 2.)
                self.assertEqual(actual["centroid_r80_mm"], 2.)
                above = spot(ordered, target_uv_mm=[0, 0], fraction=math.nextafter(.8, 1))
                self.assertEqual(above["target_radius_mm"], 3.)
        # A blanket tolerance at the boundary would also accept a real shortfall.
        outer = math.nextafter(.25, 1)
        self.assertEqual(spot([ray(1, 0), ray(3, 0, outer)], target_uv_mm=[0, 0])["target_r80_mm"], 3.)
        self.assertEqual(spot([ray(1, 0), ray(3, 0, 1e-300)], target_uv_mm=[0, 0], fraction=1)["target_radius_mm"], 3.)

    def test_moments_need_no_order_statistics_or_directions(self):
        with patch("os_optics_kit.observation.imaging._power_units", side_effect=AssertionError), \
                patch("os_optics_kit.observation.imaging._radius", side_effect=AssertionError), \
                patch("os_optics_kit.observation.imaging._slope", side_effect=AssertionError):
            result = spot([ray(-1, 0), ray(1, 0)], target_uv_mm=[0, 0], fraction=None)
        self.assertEqual(result["target_rms_mm"], 1.)
        self.assertNotIn("target_radius_mm", result)
        self.assertNotIn("centroid_r80_mm", result)

    def test_legacy_crossings_alone_keep_measurable_quantities(self):
        rows = [ray(3, 4, .1, sample_index=i, spectral_index=j, source_id="lamp")
                for i in range(32) for j in range(10)]
        measured = spot(rows)
        self.assertEqual(spot_metrics(iter(rows)), spot_metrics(rows))
        self.assertEqual(spot_metrics(iter(rows))["input_crossings"], 320)
        self.assertEqual(measured["samples"], 32)
        self.assertEqual(measured["crossings"], 320)
        self.assertEqual(measured["power_W"], 32.)
        self.assertEqual(measured["kind"], "unknown")
        self.assertEqual(measured["centroid_uv_mm"], [3., 4.])
        self.assertEqual(measured["target_status"], "no_target")
        self.assertEqual(spot(rows, board=None), measured)
        self.assertIsNone(measured["target_r80_mm"])
        unavailable = spot(rows, frame=FRAME, board=BOARD)
        self.assertEqual(unavailable["target_status"], "incomplete_mapping")
        self.assertEqual(unavailable["unmapped_W"], 32.)
        self.assertEqual(focus(rows, range_mm=[-1, 1])["status"], "incomplete_directions")

    def test_window_is_closed_and_reports_only_excluded_input_power(self):
        rows = [ray(0, 0, .5), ray(1, 1, .25), ray(1, 1.1, .25, counted=False)]
        self.assertEqual(spot(rows)["crossings"], 3)
        cropped = spot(rows, window_mm=[0, 0, 1, 1])
        self.assertEqual(cropped["power_W"], .75)
        self.assertEqual(cropped["window_excluded_W"], .25)
        self.assertEqual(cropped["window_excluded_fraction"], .25)
        self.assertEqual(cropped["window_excluded_crossings"], 1)
        absent = spot(rows, window_mm=[2, 2, 3, 3])
        self.assertEqual(absent["status"], "empty_window")
        self.assertIsNone(absent["centroid_r80_mm"])
        self.assertIsNone(absent["centroid_uv_mm"])
        self.assertEqual(spot([ray(1, 0, 0)])["status"], "zero_power")
        self.assertEqual(spot_metrics([])["fields"], [])

    def test_multiple_finite_points_and_empty_fields_are_distinct(self):
        rows = [ray(4, 4, source_id="left"), ray(11, 2, source_id="right")]
        opts = {"frame": FRAME, "targets": {"left": [3, 4], "right": [10, 2, 7], "absent": [0, 0]}}
        original = deepcopy((rows, opts))
        fields = {f["source_id"]: f for f in spot_metrics(rows, opts)["fields"]}
        self.assertEqual((rows, opts), original)
        self.assertAlmostEqual(fields["left"]["distortion_fraction"], (math.sqrt(32) - 5) / 5)
        self.assertEqual(fields["right"]["target_normal_mean_mm"], 1.)
        self.assertAlmostEqual(fields["right"]["target_3d_rms_mm"], math.sqrt(2))
        self.assertEqual(fields["absent"]["status"], "no_crossings")
        self.assertIsNone(fields["absent"]["target_rms_mm"])
        same_source = [{**r, "field_id": str(i), "source_id": "lamp", "target_uv_mm": [i, 0]}
                       for i, r in enumerate(rows)]
        self.assertEqual(len(spot_metrics(same_source)["fields"]), 2)
        self.assertAlmostEqual(spot(rows[:1], target_uv_mm=[3, 4], distortion_center_uv_mm=[2, 4])
                               ["distortion_fraction"], 1.)

    def test_mapping_an_extended_screen_separates_size_from_error_and_exposes_wrong_tilt(self):
        q = math.sqrt(.5)
        image = {**FRAME, "u": [q, 0, q], "normal": [-q, 0, q]}
        parallel_to_object = {**FRAME, "u": [q, 0, -q], "normal": [q, 0, q]}
        # Vertical rays through the two theoretical image points. The same local u
        # on the two receivers corresponds to different heights in world space.
        rows = [ray(s, 0, origin_mm=[s * q, 0, -6 - s * q]) for s in (-1, 1)]
        good = spot(rows, frame=image, board=BOARD)
        self.assertEqual(good["kind"], "extended")
        self.assertEqual(good["origin_count"], 2)
        self.assertEqual(good["sigma_uv_mm"], [1., 0.])
        self.assertAlmostEqual(good["target_r80_mm"], 0.)
        self.assertAlmostEqual(good["target_normal_rms_mm"], 0.)
        self.assertEqual(good["distortion_status"], "multiple_points")
        split = spot_metrics(rows, {"frame": image, "board": BOARD, "group_by_origin": True})
        self.assertEqual([f["kind"] for f in split["fields"]], ["point", "point"])
        wrong = spot(rows, frame=parallel_to_object, board=BOARD)
        self.assertAlmostEqual(wrong["target_rms_mm"], 1.)
        self.assertAlmostEqual(wrong["target_normal_rms_mm"], 1.)
        self.assertAlmostEqual(wrong["target_3d_rms_mm"], math.sqrt(2))

    def test_per_ray_custom_mapping_and_partial_evidence(self):
        rows = [ray(i * i, 1, target_uv_mm=[i * i, 1]) for i in range(5)]
        self.assertEqual(spot(rows)["target_rms_mm"], 0.)
        mixed = spot(rows + [ray(-2, 4)])
        self.assertEqual(mixed["target_status"], "incomplete_mapping")
        self.assertIsNone(mixed["target_r80_mm"])
        self.assertEqual(mixed["unmapped_W"], 1.)
        self.assertIsNotNone(mixed["centroid_r80_mm"])

    def test_invalid_or_ambiguous_inputs_do_not_produce_finite_looking_results(self):
        for options in ({"fraction": 0}, {"fraction": True}, {"fraction": float("inf")}, {"window_mm": [2, 0, 1, 3]},
                        {"target_uv_mm": [1, 2, 3]}, {"target_mm": [1, 2, 3]}, {"board": BOARD},
                        {"frame": {**FRAME, "normal": [0, 1, 0]}}, {"target_uv_mm": [0, 0], "targets": {}},
                        {"mystery": 0}, {"frame": {**FRAME, "id": "other"}}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                spot([ray(1, 2, observation_id="R")], **options)
        for rows in ([ray(1, 2, -1)], [ray(True, 0)], [ray(float("nan"), 2)], [ray(1e300, 1), ray(0, 1)],
                     [ray(0, 0, observation_id="A"), ray(0, 0, observation_id="B")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                spot_metrics(rows)
        with self.assertRaises(ValueError):
            mirror_point([0, 0, 0], {"center_mm": [0, 0, 0], "normal": [0, 0, 0]})


class FocusTests(unittest.TestCase):
    def test_separated_reflection_planes_swap_horizontal_and_vertical_minima(self):
        for separation in (0.0, .9, -.9):
            # Plane reflections at heights ±separation/2 invert the transverse
            # slope independently. With an object at z=-10 this gives z=10±separation.
            z = (10 - separation, 10 + separation)
            rows = [ray(-4 + sx * (z[0] - 6), -3 + sy * (z[1] - 6), power,
                        origin_mm=[-4, -3, -10], direction_u=-sx, direction_v=-sy, direction_n=1)
                    for sx, sy, power in ((.42, .37, 1), (.12, .2, 3), (.06, .19, 1))]
            expected = [a - 6 for a in z]
            field = focus(rows, board=BOARD, frame=FRAME, range_mm=[1, 6], offsets_mm=expected)
            for k in (0, 1):
                self.assertAlmostEqual(field["best_target_offset_uv_mm"][k], expected[k])
                self.assertAlmostEqual(field["best_target_plane_centers_mm"][k][2], z[k])
                self.assertAlmostEqual(field["best_centroid_offset_uv_mm"][k], expected[k])
                self.assertAlmostEqual(field["curve"][k]["target_rms_uv_mm"][k], 0)
                self.assertAlmostEqual(field["curve"][k]["sigma_uv_mm"][k], 0)

    def test_out_of_bounds_and_flat_minima_keep_their_meaning(self):
        rows = [ray(-1, i, direction_u=-1, direction_v=0, direction_n=-1) for i in (-1, 1)]
        field = focus(rows, target_uv_mm=[4, 0], range_mm=[-2, 2])
        self.assertEqual(field["best_target_status_uv"], ["upper_bound", "flat"])
        self.assertEqual(field["best_target_offset_uv_mm"], [2., None])
        self.assertEqual(field["best_target_rms_uv_mm"], [3., 1.])
        self.assertEqual(field["best_centroid_status_uv"], ["flat", "flat"])
        self.assertEqual(field["curve"], [])
        self.assertEqual(focus(rows, range_mm=[-2, 2])["best_target_status_uv"], ["no_target"] * 2)
        for opts in ({}, {"range_mm": [0, 0]}, {"range_mm": [-1, 1], "offsets_mm": [2]},
                     {"range_mm": [-1, 1], "offsets_mm": [float("nan")]}):
            with self.assertRaises(ValueError):
                focus(rows, **opts)

    def test_curve_keeps_same_sample_when_rays_leave_window(self):
        rows = [ray(0, 0, 3, direction_u=1, direction_v=0, direction_n=1),
                ray(1, 0, 1, direction_u=0, direction_v=0, direction_n=1)]
        opts = {"target_uv_mm": [0, 0], "range_mm": [-2, 2], "offsets_mm": [0, 1, 2],
                "window_mm": [-1, -1, 1, 1]}
        field = focus(rows, **opts)
        self.assertEqual(field["best_target_offset_uv_mm"], [0., None])
        self.assertEqual(field["best_centroid_offset_uv_mm"], [1., None])
        self.assertEqual([point["outside_window_W"] for point in field["curve"]], [0., 0., 3.])
        self.assertAlmostEqual(field["curve"][-1]["target_rms_uv_mm"][0], math.sqrt(13 / 4))
        missing = focus(rows + [ray(.1, .1, direction_n=0, direction_u=1, direction_v=0)], **opts)
        self.assertEqual(missing["status"], "incomplete_directions")
        self.assertEqual(missing["curve"], [])
        self.assertEqual(missing["best_target_offset_uv_mm"], [None, None])

    def test_world_direction_fallback_is_invariant_under_a_rigid_transform(self):
        rotate = g.axis_angle(g.unit([1, 2, 3]), .9)

        def move(p):
            return g.add(g.rotate(rotate, p), [13, 27, 7])

        def turn(frame):
            return {key: move(value) if key == "center_mm" else g.rotate(rotate, value)
                    for key, value in frame.items()}

        rows = [ray(i, j, direction=[-i, -j, 2], origin_mm=[0, 0, -8]) for i, j in ((1, 2), (-1, 2), (3, 4))]
        moved = [{**r, "origin_mm": move(r["origin_mm"]), "direction": g.rotate(rotate, r["direction"])} for r in rows]
        a = focus(rows, board=BOARD, frame=FRAME, range_mm=[0, 4])
        b = focus(moved, board=turn(BOARD), frame=turn(FRAME), range_mm=[0, 4])
        for k in (0, 1):
            self.assertAlmostEqual(a["best_target_offset_uv_mm"][k], 2)
            self.assertAlmostEqual(b["best_target_offset_uv_mm"][k], 2)
            self.assertAlmostEqual(math.dist(b["best_target_plane_centers_mm"][k], move([0, 0, 8])), 0)

    def test_minima_agree_with_an_independent_dense_grid_on_unequal_weights(self):
        rand = random.Random(314159)
        rows = [ray(rand.uniform(-2, 2), rand.uniform(-2, 2), rand.uniform(.01, 2),
                    direction_u=rand.uniform(-.3, .6), direction_v=rand.uniform(-.3, .6), direction_n=1)
                for _ in range(35)]
        target = [.2, -.3]
        field = focus(rows, range_mm=[-3, 3], target_uv_mm=target)
        for k, axis in enumerate(("u", "v")):
            def square(z):
                return sum(r["power_W"] * (r[f"{axis}_mm"] + r[f"direction_{axis}"] * z - target[k]) ** 2
                           for r in rows)

            discrete = min((step / 100 for step in range(-300, 301)), key=square)
            actual = field["best_target_offset_uv_mm"][k]
            self.assertLessEqual(abs(actual - discrete), .005001)
            self.assertLessEqual(square(actual), square(discrete) + 1e-10)
