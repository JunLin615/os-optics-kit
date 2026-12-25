"""Nominal geometric focus and working-f checks, separate from the tolerance compensator."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

from os_optics_kit import field_focus as ff
from os_optics_kit import field_geometry as fg
from os_optics_kit import field_points as fp
from os_optics_kit import field_pupil as pupil
from os_optics_kit import geometry3d as g
from os_optics_kit import workflow_common as wc

import lens_export_fixtures as fixtures
from workflow_fixtures import TempDir, invoke, requires_engine


def objective(*, cover=False):
    f = fixtures
    parts = [f.source(), f.component("IRIS", "iris", 0, role="aperture"), f.component("L", "lens", 3)]
    models = [f.stop_model("iris", "2", "6"), f.thin_lens_model("lens", "10", "8", "9")]
    if cover:
        parts.append(f.component("GLASS", "cover", 10, role="window"))
        models.append(f.sequence("cover", "parallel plate",
                                 [f.surface("S1", "0", clear="6"), f.surface("S2", "0.3", clear="6")],
                                 ["N-BK7"], edge="7"))
    project = f.project(parts, models, [f.observation("sensor", 13, radius=4)])
    project["environment"]["pressure_pa"] = "0"
    project["observations"][0]["absorbing"] = True
    return project


def along_x(project):
    """``project`` moved rigidly: its axis lies along design +X, at y = 5 and z = 3 mm."""
    turn = [math.sqrt(0.5), 0.0, math.sqrt(0.5), 0.0]
    for item in [c["nominal_pose"] for c in project["components"]] + [o["pose"] for o in project["observations"]]:
        item["position_mm"] = [a + b for a, b in zip(g.rotate(turn, item["position_mm"]), (0.0, 5.0, 3.0))]
        item["quaternion_wxyz"] = g.qmul(turn, item["quaternion_wxyz"])
    return project


class NominalGeometryTests(unittest.TestCase):
    def test_rms_and_optimum_weight_squared_radii_and_preserve_sign(self):
        radius, delta = fg.axial_focus([(0, 3, 0, -1, 3), (4, 0, -2, 0, 1)])
        self.assertAlmostEqual(radius, math.sqrt(43 / 4))
        self.assertAlmostEqual(delta, 17 / 7)
        with self.assertRaises(fg.FieldGeometryError):
            fg.axial_focus([(0, 1, 0, 0, 1)])

    def test_declared_point_conjugate_takes_precedence_at_zero_waist_offset(self):
        source = fixtures.source()
        self.assertEqual(fg.conjugate(source, 550)["kind"], fg.INFINITE)
        point = fg.conjugate(source, 550, {"object_conjugate": "FINITE"})
        self.assertEqual(point["object_point_mm"], source["nominal_pose"]["position_mm"])

    def test_bad_requests_refused_before_reading_input(self):
        standard = ["missing.json", "--plane", "image", "--out", "tmp", "--image-heights-mm", "0,1"]
        motion = ["--objective", "L,STOP", "--focus-range-mm=-1,1"]
        for opts in (["--focus-distances-mm", "100"], ["--efno-csv", "data.csv"],
                     ["--working-f", "--pivot-mm", "0,0,1"],
                     [*motion, "--focus-distances-mm", "100,100"], [*motion, "--focus-distances-mm", "nan"],
                     [*motion, "--focus-distances-mm", "100", "--focus-shifts-mm", "0,0.2"],
                     [*motion, "--focus-distances-mm", "100", "--focus-shifts-mm", "3"],
                     [*motion, "--focus-distances-mm", "100", "--focus-check-mm", "0"]):
            with self.subTest(options=opts):
                code, _, err = invoke(fp.main, [*standard, *opts])
                self.assertEqual(code, 4)
                self.assertIn("BAD_ARGUMENT", err)

    def test_efno_keeps_both_sides_of_a_limit_and_matches_the_prescribed_state(self):
        data = [{"distance_mm": "inf", "focus_mm": shift, "sampling_requested": n,
                 "sampling_actual": None, "value": value, "operand": "EFNO"}
                for shift in (0, 0.1) for n, value in ((120, 1.24), (50, 1.26))]
        reader = types.ModuleType("os_optics_kit.zos")
        reader.read_efno = lambda *a, **kw: data
        file = pupil.OperandFile(Path("rim.csv"), "test", "e" * 64, 1, 1)
        with patch.dict(sys.modules, {"os_optics_kit.zos": reader}):
            series = pupil.efno_series(file, 546, "inf", 0)
            self.assertEqual([s["sampling_requested"] for s in series["samples"]], [50, 120])
            self.assertEqual(series["range"], [1.24, 1.26])
            self.assertFalse(series["sampling_verified"])
            self.assertLess(series["successive_differences"][0], 0)
            with self.assertRaisesRegex(pupil.PupilError, "distance"):
                pupil.efno_series(file, 546, 100, 0)

    def test_missing_efno_state_does_not_suppress_native_measurements(self):
        probe = {"system_aperture": {}}
        first_order = {"system": {"efl_mm": 10}, "elements": [{"model_kind": "LENS", "entrance_vertex_mm": [0] * 3}]}
        expected = {"working_f_number": 2.55}
        file = pupil.OperandFile(Path("rim.csv"), "test", "e" * 64, 1, 1)
        error = pupil.PupilError("EFNO_STATE_MISMATCH", "no sample")
        with (patch.object(pupil, "on_design_z", side_effect=lambda project, _source, *state: (project, *state)),
              patch.object(pupil, "prepare", return_value=probe),
              patch.object(pupil, "first_order", return_value=first_order),
              patch.object(pupil, "efno_series", side_effect=error),
              patch.object(pupil, "AxialPupil") as aperture):
            aperture.return_value.radius_mm = 2
            aperture.return_value.rim.return_value = expected
            reply = pupil.working_f({}, "S", "D", {}, {"kind": fg.INFINITE}, 550, file)
        self.assertEqual(reply["status"], "NOT_EVALUATED")
        self.assertEqual(reply["efno_error"]["code"], "EFNO_STATE_MISMATCH")
        self.assertIsNone(reply["efno"])
        self.assertEqual(reply["paraxial_f_number"], 2.5)
        self.assertEqual(reply["marginal"], expected)

    @requires_engine
    def test_mismatch_must_be_attributed_to_an_excluded_ray(self):
        document = {"system_aperture": {"stop_surface_id": "I/stop"}}
        image = {"observation_id": "sensor", "path_id": "a", "u_mm": 0.0, "v_mm": 0.0, "counted": True,
                 "direction_u": 0.0, "direction_v": 0.0, "direction_n": 1.0, "numerical_aperture": 0.0}
        stop = {"end_surface_id": "I/stop", "end_mm": [0.0, 0.0, 0.0]}
        plane = {"end_surface_id": "observation/sensor", "medium_id": "air"}
        axis = {"parent_path_id": None, "path_id": "a", "lineage": ["I/stop:aperture_stop"],
                "termination": "DETECTED", "segments": [stop, plane]}
        outer = {**axis, "lineage": [], "segments": [{**plane, "medium_id": "glass"}]}
        data = {"entrance_pupil_radius_mm": 1, "entrance_pupil_z_mm": 0,
                "issues": [{"code": "MEDIUM_MISMATCH", "location": "observation:sensor",
                            "status": "WARNING", "numerical_context": {}}],
                "rays": [{"paths": [p], "observations": [image]} for p in [axis, outer]]}
        probe = pupil.AxialPupil(document, "SRC", "sensor", 550)
        with patch("os_optics.local.trace_system_pupil", return_value=data):
            self.assertEqual(probe.trace([0, 2])[1], None)
            self.assertEqual(probe.rejected_medium, 1)
            outer["segments"] = [plane]
            with self.assertRaisesRegex(pupil.PupilError, "unattributed"):
                probe.trace([0, 2])
            plane["medium_id"] = "glass"
            with self.assertRaisesRegex(pupil.PupilError, "direct geometric"):
                probe.trace([0, 2])
            plane["medium_id"] = "air"
            data["issues"] = []
            data["rays"][1] = {"paths": [axis], "observations": [{**image, "counted": False}]}
            with self.assertRaisesRegex(pupil.PupilError, "active observation"):
                probe.trace([0, 2])

    def test_hole_or_open_ended_radial_scan_is_not_a_measured_f_number(self):
        probe = pupil.AxialPupil({"system_aperture": {"stop_surface_id": "I/stop"}}, "SRC", "sensor", 550)
        hit = pupil.Hit(1, 0, 0, 0, 0, 0.25)
        for data in ([hit] * 129, [hit] * 12 + [None, hit] + [None] * 115):
            with patch.object(probe, "trace", return_value=data), self.assertRaises(pupil.PupilError):
                probe.rim()


@requires_engine
class GeometricFocusTests(unittest.TestCase):
    def test_reordering_lines_keeps_the_power_weighted_focus_with_a_fixed_chief_ray(self):
        document = objective(cover=True)
        source = document["components"][0]["source_model"]
        del source["wavelength_nm"], source["power_w"]
        powers = {486: 0.009, 656: 0.001}
        source["spectral_lines"] = [{"wavelength_nm": w, "power_w": p} for w, p in powers.items()]
        shifts = []
        with TempDir() as root:
            project = root / "objective.json"
            project.write_text(json.dumps(document), encoding="utf-8")
            for i, order in enumerate(([486, 656], [656, 486])):
                request = fp.Request(project, "sensor", "IMAGE_HEIGHT", [0.0], wavelengths_nm=order,
                                     chief_ray_wavelength_nm=486,
                                     focus=ff.Schedule(["inf"], ["IRIS", "L"], [-0.3, 0.4], rings=4))
                table = fp.run(request, root / str(i))
                self.assertEqual(table["status"], "COMPLETED")
                self.assertEqual(table["conditions"]["lines"], [source["spectral_lines"][i],
                                                               source["spectral_lines"][1 - i]])
                shifts.append(table["rows"][0]["nominal"]["focus_mm"])
        self.assertAlmostEqual(*shifts, places=10)

    def working_f(self, root, project, *extra):
        path = root / "objective.json"
        path.write_text(json.dumps(project), encoding="utf-8")
        out = root / "out"
        code, _summary, err = invoke(fp.main, [str(path), "--plane", "sensor", "--out", str(out), "--overwrite",
                                               "--image-heights-mm", "0,1", "--working-f", *extra])
        return code, err, (json.loads((out / "field-points.json").read_text(encoding="utf-8")).get("working_f")
                           if code == 0 else None)

    def test_working_f_of_a_lens_along_another_design_axis(self):
        # Libraries of lens records lie along design +X. The f-number is a property of the lens, not of its direction.
        with TempDir() as root:
            code, err, measured = self.working_f(root, along_x(objective()))
            self.assertEqual(code, 0, err)
            self.assertAlmostEqual(measured["paraxial_f_number"], 2.5)
            self.assertAlmostEqual(measured["marginal"]["working_f_number"], math.hypot(2, 10) / 4)
            code, err, _ = self.working_f(root, along_x(objective()), "--objective", "IRIS,L",
                                          "--focus-distances-mm", "1000,inf", "--focus-range-mm=-0.1,2")
            self.assertEqual(code, 4)
            self.assertIn("os-optics-kit edit, op transform", err)

    def test_working_f_through_a_glass_that_states_no_bulk_loss(self):
        # The transmission is unknown; the rays and their angles are not.
        with TempDir() as root:
            _code, err, stated = self.working_f(root, objective(cover=True))
            unstated = objective(cover=True)
            for material in unstated["model_materials"]:
                material.pop("absorption_coefficient_per_mm", None)
            _code, err, measured = self.working_f(root, unstated)
            self.assertIsNotNone((measured or {}).get("marginal"), (measured, err))
            self.assertEqual(measured["marginal"]["working_f_number"], stated["marginal"]["working_f_number"])

    def test_analytic_single_lens_and_same_focus_for_all_real_heights(self):
        with TempDir() as root:
            project = root / "objective.json"
            original = json.dumps(objective())
            project.write_text(original, encoding="utf-8")
            out = root / "table"
            code, summary, err = invoke(fp.main, [str(project), "--plane", "sensor", "--out", str(out),
                "--image-heights-mm", "0,1,2", "--working-f", "--objective", "IRIS,L",
                "--focus-distances-mm", "100,1000,2000,3000,4000,5000,inf", "--focus-range-mm=-0.1,2",
                "--focus-rings", "8", "--focus-shifts-mm", "auto,auto,auto,auto,auto,auto,0"])
            self.assertEqual(code, 0, (summary, err))
            table = json.loads((out / summary["files"]["report"]).read_text(encoding="utf-8"))
            self.assertEqual(project.read_text(encoding="utf-8"), original)
            self.assertEqual([r["distance_mm"] for r in table["rows"]], [100, 1000, 2000, 3000, 4000, 5000, "inf"])
            self.assertAlmostEqual(table["travel_span_mm"], 100 / 90)
            for row in table["rows"]:
                nominal = row["nominal"]
                distance = row["distance_mm"]
                self.assertIsNone(row["tolerance_compensation"])
                self.assertEqual([p["requested"] for p in row["points"]], [0, 1, 2])
                self.assertTrue(all(abs(p["image_height_mm"] - p["requested"]) <= fp.DEFAULT_HEIGHT_TOLERANCE_MM
                                    for p in row["points"]))
                self.assertEqual(row["fields_sha256"], hashlib.sha256((out / row["fields"]).read_bytes()).hexdigest())
                fields = json.loads((out / row["fields"]).read_text(encoding="utf-8"))
                self.assertTrue(fields["field_domain"]["strictly_increasing"])
                if distance == "inf":
                    self.assertEqual(nominal["method"], "PRESCRIBED")
                    measurement = fields["working_f"]
                    self.assertAlmostEqual(measurement["paraxial_f_number"], 2.5)
                    rim = measurement["marginal"]
                    self.assertAlmostEqual(rim["working_f_number"], math.hypot(2, 10) / 4)
                    self.assertEqual([edge["sign"] for edge in rim["edges"]], [-1, 1])
                    self.assertAlmostEqual(fields["field_domain"]["samples"][-1]["distortion_pct"], 0)
                else:
                    self.assertAlmostEqual(nominal["focus_mm"], 100 / (distance - 10))
                    self.assertAlmostEqual(nominal["finite_difference_correction_mm"], 0)
                    self.assertTrue(nominal["stationary_point_verified"])
                    left, centre, right = nominal["checks"]
                    self.assertLess(centre["rms_radius_mm"], min(left["rms_radius_mm"], right["rms_radius_mm"]))
                    self.assertAlmostEqual(left["rms_radius_mm"], right["rms_radius_mm"])
                    self.assertTrue(all(abs(p["field"]["object_point_mm"][2] - row["first_vertex_z_mm"]
                                            + distance) < 1e-8 for p in fields["points"]))

    def test_image_and_paraxial_focal_plane_distortion_are_separate(self):
        with TempDir() as root:
            doc = objective()
            # The chief ray travels 3 mm from the iris to the lens and 11 mm to the
            # sensor. A defocus of 1 mm adds 0.7 tan(theta) to the nominal 10 tan(theta).
            doc["observations"][0]["pose"]["position_mm"][2] = 14.0
            path = root / "defocused.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            report = fp.run(fp.Request(path, "sensor", "ANGULAR", [0, 5, 25], working_f=True), root / "out")
            domain = report["field_domain"]
            self.assertTrue(domain["complete"])
            self.assertAlmostEqual(domain["sampled_max_angle_deg"], 25.0)
            self.assertAlmostEqual(domain["in_aperture_max_angle_deg"], 5.0)
            self.assertFalse(domain["samples"][-1]["within_declared_aperture"])
            field = domain["samples"][1]
            self.assertAlmostEqual(domain["in_aperture_max_height_mm"], field["height_mm"])
            self.assertAlmostEqual(field["image_plane_distortion_pct"], 7.0)
            self.assertAlmostEqual(field["distortion_pct"], 0.0)
            self.assertAlmostEqual(field["height_mm"], 10.7 * math.tan(math.radians(5)))
            self.assertAlmostEqual(field["distortion_height_mm"], 10 * math.tan(math.radians(5)))

    def test_finite_geometric_object_cannot_claim_parallel_gaussian_mtf(self):
        with TempDir() as root:
            doc = objective()
            doc["system_aperture"] = {"kind": "FLOAT_BY_STOP", "stop_surface_id": "IRIS/stop",
                                      "object_conjugate": "FINITE", "primary_wavelength_nm": 587.5618}
            path = root / "point.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            request = fp.Request(path, "sensor", "IMAGE_HEIGHT", [0.0, 1.0], mtf_frequencies=[20.0])
            report = fp.run(request, root / "out")
            self.assertEqual(report["status"], "INCOMPLETE")
            self.assertEqual(report["execution"]["imaging_calls"], 0)
            self.assertEqual(report["minima"][0]["all_lines"]["status"], "UNCONFIRMED")
            for point in report["points"]:
                self.assertEqual(point["status"], "EVALUATED")
                self.assertEqual(point["spot"]["basis"], "GAUSSIAN_PROBE_ONLY")
                self.assertAlmostEqual(point["chief_ray"]["image_height_mm"], point["requested"], delta=1e-4)
                for sample in point["mtf"]:
                    self.assertEqual(sample["reason"], "FINITE_PUPIL_REQUIRED")
                    self.assertIsNone(sample["value"])

    def test_fixed_window_and_sensor_and_no_confirmation_at_travel_limit(self):
        with TempDir() as root:
            doc = objective(cover=True)
            doc["components"][0]["source_model"]["polarization"] = {"kind": "UNPOLARIZED"}
            path = root / "covered.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            request = fp.Request(path, "sensor", "IMAGE_HEIGHT", [0, 1],
                                 focus=ff.Schedule([100.0, 1000.0], ["IRIS", "L"], [0, 0.5], rings=8))
            table = fp.run(request, root / "table")
            failed, good = table["rows"]
            self.assertEqual(table["status"], "INCOMPLETE")
            self.assertIsNone(table["travel_span_mm"])
            self.assertEqual(failed["error"]["code"], "FOCUS_OUT_OF_RANGE")
            self.assertIsNone(failed["nominal"])
            self.assertEqual(good["status"], "COMPLETED", good)
            state = json.loads((root / "table" / good["project"]).read_text(encoding="utf-8"))
            self.assertEqual(state["components"][-1], doc["components"][-1])
            self.assertEqual(state["observations"], doc["observations"])
            self.assertEqual(state["components"][0]["source_model"]["polarization"], {"kind": "UNPOLARIZED"})
            for i in (1, 2):
                before, after = [d["components"][i]["nominal_pose"]["position_mm"][2] for d in (doc, state)]
                self.assertAlmostEqual(before - after, good["nominal"]["focus_mm"])
            request.focus = ff.Schedule([100], ["IRIS", "L", "GLASS"], [0, 2])
            with self.assertRaisesRegex(wc.WorkflowError, "fixed cover"):
                fp.run(request, root / "wrong")
