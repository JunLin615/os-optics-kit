"""field-points with the Engine on the aspheric-lens case (catalog-free, a real aperture stop in front of five
elements): off-axis chief rays against the case's own stop-aimed sources and f tan(theta), an image-height solve, both
MTF directions against a direct imaging call, a field beyond the system, repeatability and the refusals."""

from __future__ import annotations

import hashlib
import json
import math
import unittest

from os_optics_kit import field_geometry as fg
from os_optics_kit import field_points as fp
from os_optics_kit import geometry3d as g
from os_optics_kit import imaging_results as ir

from test_field_aberrations_stop_engine import stop_project
from workflow_fixtures import HAS_ENGINE, ROOT, TempDir, invoke, requires_engine

CASE = ROOT / "cases" / "aspheric-lens" / "project.json"
PLANE = "image_plane"
REFERENCE = "SRC0_1"  # on axis, 587.5618 nm
#: the case's own imaging settings with a smaller launch grid (seconds, not minutes)
IMAGING = {"launch_radius_beam_radii": 1.0, "psf_samples": 128, "psf_half_width_um": 250}
#: the first-order comparison this five-element lens meets at 12.5 deg (relative to f tan(theta))
FIRST_ORDER_TOLERANCE = 0.01


def _request(**changes) -> fp.Request:
    values = {"project": CASE, "plane": PLANE, "kind": "ANGULAR", "values": [0.0, 12.5, 80.0], "source": REFERENCE,
              "mtf_frequencies": [20.0], "launch_grid": 48, "imaging_request": dict(IMAGING)}
    values.update(changes)
    return fp.Request(**values)


def _numbers(report: dict) -> list:
    return [(p["status"], p["reason"], p["chief_ray"]["image_point_uv_mm"], p["chief_ray"]["angle_deg"],
             p["chief_ray"]["stop_offset_mm"], [(s["direction"], s["value"], s["value_kind"]) for s in p["mtf"]])
            for p in report["points"]]


@requires_engine
class AngularFieldPoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from os_optics.local import EvaluationSession

        cls.tmp = TempDir()
        cls.base = cls.tmp.__enter__()
        cls.session = EvaluationSession()
        cls.report = fp.run(_request(), cls.base / "a", session=cls.session)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.__exit__(None, None, None)

    def point(self, index):
        return self.report["points"][index]

    def test_an_off_axis_chief_ray_lands_where_the_cases_stop_aimed_source_lands(self):
        # the case turns its 12.5 deg sources about the stop centre (its own field points): same chief ray
        case = json.loads(CASE.read_text(encoding="utf-8"))
        monitor = self.session.evaluate(case, outputs=("readings",)).results().monitor(PLANE)
        own = next(a for a in monitor["arrivals"] if a["beam"]["path_id"] == "SRC1_1#0")
        chief = self.point(1)["chief_ray"]
        self.assertEqual((self.point(1)["status"], chief["aim"]), ("EVALUATED", "AIMED"))
        self.assertLessEqual(chief["stop_offset_mm"], fp.DEFAULT_AIM_TOLERANCE_MM)
        self.assertAlmostEqual(chief["image_height_mm"], math.hypot(*own["uv_mm"]), delta=1e-6)
        self.assertAlmostEqual(chief["angle_deg"], own["aoi_deg"], delta=1e-6)
        self.assertAlmostEqual(self.point(1)["field"]["angle_deg"], 12.5, places=9)
        self.assertEqual(self.report["conditions"]["requested"], [0.0, 12.5, 80.0])

    def test_the_chief_ray_height_is_compared_with_f_tan_theta(self):
        first = self.point(1)["first_order"]
        self.assertEqual((first["kind"], first["label"]), ("EFL_TAN_THETA", "FIRST_ORDER_COMPARISON"))
        efl = self.report["conditions"]["first_order"]["efl_mm"]
        self.assertAlmostEqual(first["reference_height_mm"], efl * math.tan(math.radians(12.5)), places=9)
        self.assertLess(abs(first["relative_difference"]), FIRST_ORDER_TOLERANCE)
        self.assertEqual(self.point(0)["chief_ray"]["image_height_mm"], 0.0)

    def test_both_mtf_directions_equal_a_direct_imaging_call(self):
        entry = self.report["imaging"][0]
        evaluated = json.loads((self.base / "a" / "evaluated-project.json").read_text(encoding="utf-8"))
        direct = ir.load(self.session.evaluate(evaluated, outputs=("readings",)).results().imaging(PLANE,
                                                                                                  entry["request"]))
        for sample in self.point(1)["mtf"]:
            with self.subTest(direction=sample["direction"]):
                value, _status = ir.value_at(ir.curve(direct, "FP1#0", "mtf", sample["direction"]), 20.0)
                self.assertEqual(sample["value"], value)
                self.assertEqual(sample["value_kind"], "EXACT")
        self.assertEqual({s["direction"] for s in self.point(1)["mtf"]}, {"tangential", "sagittal"})

    def test_a_field_beyond_the_system_is_not_evaluated_and_leaves_the_minimum_unconfirmed(self):
        beyond = self.point(2)
        self.assertEqual((beyond["status"], beyond["reason"]), ("NOT_EVALUATED", "CHIEF_RAY_PATH_DIFFERS"))
        self.assertTrue(all(s["reason"] == "CHIEF_RAY_PATH_DIFFERS" for s in beyond["mtf"]))
        minimum = self.report["minima"][0]["all_lines"]
        self.assertEqual((minimum["status"], minimum["bound"]), ("UNCONFIRMED", "UPPER"))
        self.assertEqual({m["point_index"] for m in minimum["missing"]}, {2})
        exact = [s["value"] for p in self.report["points"][:2] for s in p["mtf"]]
        self.assertEqual(minimum["value"], min(exact))
        self.assertEqual(self.report["status"], "INCOMPLETE")
        self.assertFalse(self.report["plane"]["widened"])  # the 80 deg chief ray is not a field of the plane

    def test_mtf_plane_choice_is_recorded(self):
        self.assertEqual(self.report["conditions"]["mtf_image_plane"], "BEAM_NORMAL")
        from os_optics.results.imaging import parse_request

        request = _request(values=[12.5], imaging_request={**IMAGING, "image_plane": "OBSERVATION"})
        if not hasattr(parse_request({}), "image_plane"):
            with self.assertRaises(fp.FieldPointsError) as caught:
                fp.run(request, self.base / "detector", session=self.session)
            self.assertEqual(caught.exception.code, "IMAGING_INVALID")
            return
        report = fp.run(request, self.base / "detector", session=self.session)
        saved = json.loads((self.base / "detector" / "field-points.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["conditions"]["mtf_image_plane"], "OBSERVATION")
        self.assertEqual(report["imaging"][0]["request"]["image_plane"], "OBSERVATION")

    def test_a_repeated_call_gives_the_same_numbers(self):
        again = fp.run(_request(), self.base / "b")
        self.assertEqual(_numbers(again), _numbers(self.report))
        self.assertEqual(again["evaluated"]["sha256"], self.report["evaluated"]["sha256"])

    def test_the_report_binds_the_input_and_the_evaluated_project(self):
        data = CASE.read_bytes()
        self.assertEqual(self.report["input"]["sha256_lf"], hashlib.sha256(
            data.replace(b"\r\n", b"\n")).hexdigest())
        derivation = self.report["evaluated"]["derivation"]
        self.assertEqual(len(derivation["removed_sources"]), 9)
        self.assertEqual([s["source_id"] for s in derivation["added_sources"]], ["FP0", "FP1", "FP2"])
        self.assertEqual(json.loads(CASE.read_text(encoding="utf-8"))["components"][1]["instance_id"], "SRC0_0")
        self.assertEqual((derivation["spectrum"]["rule"], derivation["spectrum"]["changed"]),
                         ("REFERENCE_LINES", False))


@requires_engine
class ImageHeightsAndConjugates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from os_optics.local import EvaluationSession

        cls.tmp = TempDir()
        cls.base = cls.tmp.__enter__()
        cls.session = EvaluationSession()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.__exit__(None, None, None)

    def test_unbounded_plane_keeps_the_stop_and_replays_the_field_points(self):
        project = stop_project((0.0, 0.0))
        plane = project["observations"][0]
        del plane["aperture"]
        for name in ("omitted", "null"):
            with self.subTest(name):
                if name == "null":
                    plane["aperture"] = None
                path = self.base / f"{name}.json"
                data = json.dumps(project).encode()
                path.write_bytes(data)
                out = self.base / name
                code, summary, err = invoke(fp.main, [str(path), "--plane", "focus", "--angles-deg", "0,2",
                                                      "--source", "AXIS", "--out", str(out)])
                self.assertEqual(code, 0, err)
                self.assertEqual(summary["counts"]["evaluated"], 2)
                self.assertFalse(summary["plane_widened"])
                self.assertEqual(path.read_bytes(), data)
                report = json.loads((out / "field-points.json").read_bytes())
                evaluated = json.loads((out / "evaluated-project.json").read_bytes())
                self.assertEqual(evaluated["observations"], project["observations"])
                self.assertEqual(evaluated["optical_models"], project["optical_models"])
                for record in (report["plane"], report["evaluated"]["derivation"]["plane"]):
                    self.assertIsNone(record["aperture_declared"])
                    self.assertIsNone(record["aperture_evaluated"])
                    self.assertFalse(record["widened"])
                replay = self.session.evaluate(evaluated, outputs=("readings",)).results().monitor("focus")
                hits = {a["beam"]["path_id"]: list(a["uv_mm"]) for a in replay["arrivals"]}
                for point in report["points"]:
                    ray = point["chief_ray"]
                    self.assertEqual((point["status"], ray["aim"]), ("EVALUATED", "AIMED"))
                    self.assertTrue(ray["within_declared_aperture"])
                    self.assertEqual(ray["image_point_uv_mm"], hits[ray["path_id"]])

    def test_malformed_plane_apertures_are_refused_by_the_engine(self):
        project = stop_project((0.0, 0.0))
        path = self.base / "invalid.json"
        for aperture in ({}, {"shape": "circle"}):
            with self.subTest(aperture=aperture):
                project["observations"][0]["aperture"] = aperture
                path.write_text(json.dumps(project), encoding="utf-8")
                with self.assertRaises(fp.FieldPointsError) as caught:
                    fp.read_input(path)
                self.assertEqual(caught.exception.code, "PROJECT_REFUSED")

    def test_an_image_height_is_solved_to_its_tolerance(self):
        report = fp.run(_request(kind="IMAGE_HEIGHT", values=[0.0, 8.0], mtf_frequencies=None, launch_grid=None,
                                 imaging_request=None), self.base / "h", session=self.session)
        point = report["points"][1]
        self.assertEqual(point["status"], "EVALUATED")
        self.assertLessEqual(abs(point["chief_ray"]["image_height_mm"] - 8.0), fp.DEFAULT_HEIGHT_TOLERANCE_MM)
        self.assertGreater(point["field"]["angle_deg"], 0.0)
        self.assertEqual(report["status"], "COMPLETED")

    def test_object_heights_need_a_finite_object(self):
        project = json.loads(CASE.read_text(encoding="utf-8"))
        reference_source = next(c for c in project["components"] if c["instance_id"] == REFERENCE)
        reference_source["source_model"].update(waist_radius_mm=0.002, waist_position_mm=-500.0)
        finite = self.base / "finite.json"
        finite.write_text(json.dumps(project), encoding="utf-8")
        report = fp.run(_request(project=finite, kind="OBJECT_HEIGHT", values=[0.0, 20.0], mtf_frequencies=None,
                                 launch_grid=None, imaging_request=None), self.base / "o", session=self.session)
        self.assertEqual(report["conditions"]["conjugate"]["kind"], "FINITE")
        point = report["points"][1]
        self.assertAlmostEqual(point["field"]["object_height_mm"], 20.0, places=9)
        self.assertEqual(point["chief_ray"]["aim"], "AIMED")
        self.assertEqual(point["first_order"]["kind"], "MAGNIFICATION_TIMES_HEIGHT")
        self.assertLess(point["first_order"]["magnification"], 0.0)  # a real, inverted image
        # the plane is the infinity focus, short of the object's image: the first-order height is the paraxial chief ray's
        reference = report["conditions"]["first_order"]
        self.assertIsNone(point["first_order"]["reason"])
        self.assertGreater(reference["paraxial_image_from_plane_mm"], 1.0)
        self.assertGreater(point["first_order"]["reference_height_mm"], 1.0)
        self.assertLess(abs(point["first_order"]["relative_difference"]), FIRST_ORDER_TOLERANCE)
        # without the entrance pupil A h is the reference on the object's image and there is none on another plane
        conjugate = report["conditions"]["conjugate"]
        frame = fg.make_frame(reference_source, conjugate, report["plane"]["u_axis"], report["plane"]["v_axis"], 0.0,
                              report["conditions"]["aim"]["centre_mm"])
        origin = report["plane"]["origin_mm"]
        for shift, reason in ((0.0, "PLANE_NOT_CONJUGATE"), (reference["paraxial_image_from_plane_mm"], None)):
            image = g.add(origin, g.scale(frame.axis, shift))
            unknown = fp.paraxial_reference(project, REFERENCE, PLANE, 587.5618, frame, image)
            self.assertEqual(unknown["reason"], reason)
            self.assertEqual(unknown["chief_ray_magnification"], None if reason else unknown["magnification"])
        code, _out, err = invoke(fp.main, [str(CASE), "--plane", PLANE, "--source", REFERENCE, "--out",
                                           str(self.base / "x"), "--object-heights-mm", "1"])
        self.assertEqual(code, 4)
        self.assertIn('"OBJECT_AT_INFINITY"', err)

    def test_a_height_beyond_the_field_gives_the_reason_and_the_largest_height_reached(self):
        report = fp.run(_request(kind="IMAGE_HEIGHT", values=[0.0, 8.0, 40.0], mtf_frequencies=None, launch_grid=None,
                                 imaging_request=None), self.base / "edge", session=self.session)
        self.assertLess(report["execution"]["evaluations"], fp.MAX_EVALUATIONS)
        self.assertEqual(report["points"][1]["status"], "EVALUATED")
        beyond = report["points"][2]
        self.assertIn(beyond["reason"], ("NO_ARRIVAL", "CHIEF_RAY_PATH_DIFFERS"))
        self.assertIn("the largest height reached is", beyond["message"])

    def test_a_stop_behind_the_lens(self):
        # an ideal f = 100 mm lens at x = 10, its object 300 mm before it; the stop 40 mm behind it puts the entrance
        # pupil 200/3 mm behind it, the stop in its focal plane at infinity
        def project(name, stop_x, plane_x):
            document = stop_project((0.0, 0.0))
            document["components"] = [c for c in document["components"] if c["instance_id"] in ("STOP", "LENS", "AXIS")]
            for component in document["components"]:
                if component["instance_id"] == "STOP":
                    component["nominal_pose"]["position_mm"][0] = stop_x
                elif component["instance_id"] == "AXIS":
                    component["source_model"].update(waist_radius_mm=0.01, waist_position_mm=-290.0)
            document["observations"][0]["pose"]["position_mm"][0] = plane_x
            path = self.base / f"{name}.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            return path

        for name, stop_x, plane_x, per_height, image in (("behind", 50.0, 110.0, 3.0 / 11.0, 50.0),
                                                         ("telecentric", 110.0, 160.0, 0.5, 0.0)):
            with self.subTest(name):
                path = project(name, stop_x, plane_x)
                report = fp.run(fp.Request(path, "focus", "OBJECT_HEIGHT", [0.0, 2.0]), self.base / name,
                                session=self.session)
                point = report["points"][1]
                self.assertAlmostEqual(point["chief_ray"]["image_height_mm"], 2.0 * per_height, places=9)
                self.assertAlmostEqual(point["first_order"]["reference_height_mm"], 2.0 * per_height, places=9)
                self.assertAlmostEqual(report["conditions"]["first_order"]["paraxial_image_from_plane_mm"], image,
                                       places=9)
        report = fp.run(fp.Request(self.base / "behind.json", "focus", "IMAGE_HEIGHT", [0.0, 1.0, 30.0]),
                        self.base / "rim", session=self.session)
        self.assertEqual([p["reason"] for p in report["points"]], [None, None, "NO_ARRIVAL"])
        # the lens rim (12.7 mm) ends the field where the ray towards the entrance pupil passes it: 19.05 mm
        message = report["points"][2]["message"]
        largest = float(message.split("largest height reached is ")[1].split(" mm")[0])
        self.assertTrue(19.05 * 0.97 < largest <= 19.05, message)

    def test_the_derivation_states_the_copies_spectrum(self):
        waves = [486.1, 587.5618, 656.3]
        report = fp.run(_request(values=[0.0], wavelengths_nm=waves, mtf_frequencies=None, launch_grid=None,
                                 imaging_request=None), self.base / "spectrum", session=self.session)
        spectrum = report["evaluated"]["derivation"]["spectrum"]
        self.assertEqual((spectrum["rule"], spectrum["changed"]), ("EQUAL_SHARES", True))
        self.assertEqual(spectrum["declared"]["wavelength_nm"], 587.5618)
        evaluated = json.loads((self.base / "spectrum" / "evaluated-project.json").read_text(encoding="utf-8"))
        copy = next(c for c in evaluated["components"] if c["instance_id"] == "FP0")
        self.assertEqual(spectrum["evaluated"], {"spectral_lines": copy["source_model"]["spectral_lines"]})
        self.assertEqual([line["wavelength_nm"] for line in spectrum["evaluated"]["spectral_lines"]], waves)

    def test_refusals_name_what_to_state(self):
        cases = {"SOURCE_REQUIRED": ["--angles-deg", "5"],
                 "PLANE_NOT_FOUND": ["--source", REFERENCE, "--angles-deg", "5", "--plane", "nope"],
                 "FIELD_KIND_MISMATCH": ["--source", REFERENCE, "--angles-deg", "5", "--expect-field-kind",
                                         "OBJECT_HEIGHT"]}
        for code_name, extra in cases.items():
            with self.subTest(code=code_name):
                argv = [str(CASE), "--plane", PLANE, "--out", str(self.base / code_name), *extra]
                code, out, err = invoke(fp.main, argv)
                self.assertEqual((code, out), (4, None))
                self.assertEqual(json.loads(err)["error"]["code"], code_name)

    def test_a_pivot_turns_unaimed_points_and_the_written_run_binds_the_imaging(self):
        # the ideal thin lens has no aperture stop: the points turn about its centre and are NOT_AIMED; its MTF is
        # outside the imaging model (no optical path length), which the report keeps as the reason
        from os_optics.results import load_run

        ideal = ROOT / "cases" / "ideal-lens-focus" / "project.json"
        report = fp.run(fp.Request(project=ideal, plane="focus", kind="ANGULAR", values=[0.0, 3.0],
                                   pivot_mm=[10.0, 0.0, 20.0], mtf_frequencies=[10.0], launch_grid=16,
                                   convergence=False, write_run=True), self.base / "r", session=self.session)
        point = report["points"][1]
        self.assertEqual((point["status"], point["chief_ray"]["aim"]), ("EVALUATED", "NOT_AIMED"))
        self.assertAlmostEqual(point["first_order"]["relative_difference"], 0.0, delta=1e-6)  # ideal: h = f tan(theta)
        self.assertEqual({s["reason"] for s in point["mtf"]}, {"RAY_OPL_UNDEFINED"})
        run = load_run(self.base / "r" / "run").identity()
        self.assertEqual(run["engine_input_hash"], report["evaluated"]["engine_input_hash"])
        self.assertEqual(report["imaging"][0]["identity"]["run_result_hash"], run["result_hash"])
        project = json.loads((self.base / "r" / "run" / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(c["instance_id"] for c in project["components"] if c["optical_role"] == "source"),
                         ["FP0", "FP1"])
        # a rerun without the run and the MTF leaves neither beside its report; the user's files stay
        for note in ("notes.txt", "run/notes.txt", "imaging-7.json"):
            (self.base / "r" / note).write_text("mine", encoding="utf-8")
        fp.run(fp.Request(project=ideal, plane="focus", kind="ANGULAR", values=[0.0, 5.0], pivot_mm=[10.0, 0.0, 20.0]),
               self.base / "r", overwrite=True, session=self.session)
        self.assertEqual(sorted(p.relative_to(self.base / "r").as_posix() for p in (self.base / "r").rglob("*")),
                         ["evaluated-project.json", "field-points.json", "imaging-7.json", "notes.txt", "run",
                          "run/notes.txt"])


if __name__ == "__main__" and HAS_ENGINE:
    unittest.main()
