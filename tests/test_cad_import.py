"""`os-optics-kit cad inspect|import` end to end on the generated fixtures (tests/data/cad, truth in fixtures.json):
the written Projects are checked and traced by the Engine, and their optics compared with the fixtures' geometry.

The tests need Open CASCADE (``OCP``) and the Engine; without OCP they are skipped, unless
``OS_OPTICS_KIT_REQUIRE_CAD=1`` makes its absence a failure.
"""

from __future__ import annotations

from importlib.util import find_spec
import json
import math
import os
from pathlib import Path
import unittest

from os_optics_kit import cad_tool
from tests.workflow_fixtures import TempDir, invoke, requires_engine

DATA = Path(__file__).resolve().parent / "data" / "cad"
TRUTH = json.loads((DATA / "fixtures.json").read_text("utf-8"))["files"]
HAS_OCP = find_spec("OCP") is not None
requires_ocp = unittest.skipUnless(HAS_OCP or os.environ.get("OS_OPTICS_KIT_REQUIRE_CAD") == "1",
                                   "Open CASCADE (OCP) is not installed: python -m pip install cadquery-ocp-novtk")
INDEX = 1.5168
GLASS = {"material_id": "TEST_CROWN", "display_name": "Constant-index crown glass",
         "dispersion": {"kind": "CONSTANT_INDEX", "refractive_index": str(INDEX)},
         "valid_band_nm": {"min_nm": "400", "max_nm": "1000", "status": "DECLARED"},
         "absorption_coefficient_per_mm": "0"}
SOURCE_W = 0.001


def facet_bodies() -> bool:
    from os_optics_kit.cad import assemble

    return assemble.facet_bodies_checked()


def cad(*argv):
    return invoke(cad_tool.main, [str(a) for a in argv])


def run(project: Path, out: Path) -> dict:
    """The run summary of a Project (``os-optics-kit summary``'s document)."""
    from os_optics.local import run_optical_project

    from os_optics_kit.result_summary import summarize_run

    run_optical_project(json.loads(project.read_text("utf-8")), output_dir=out)
    return summarize_run(out)


def quaternion_to(d):
    """The unit quaternion turning +Z onto the unit vector ``d``."""
    w = math.sqrt((1.0 + d[2]) / 2.0)
    return [w, -d[1] / (2.0 * w), d[0] / (2.0 * w), 0.0]


def bench(path: Path, start, direction=(0.0, 0.0, 1.0), plane_at=None, waist=0.5, plane_radius=30.0):
    """A Project of a Gaussian beam from ``start`` along ``direction`` and an absorbing plane facing it at ``plane_at``."""
    q = quaternion_to(direction)
    document = {"schema": "opensci.project", "project_schema_version": "2.0", "design_intent": "OPTICAL_SYSTEM",
                "components": [{"instance_id": "SRC", "optical_role": "source",
                                "custom_part": {"custom_part_key": "SRC", "description": "test beam"},
                                "nominal_pose": {"position_mm": list(start), "quaternion_wxyz": q},
                                "selected_parameters": [], "retained_dofs": [],
                                "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": 633.0, "power_w": SOURCE_W,
                                                 "waist_radius_mm": waist, "waist_position_mm": 0.0, "m2": 1.0,
                                                 "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}}],
                "observations": [{"observation_id": "PLANE", "pose": {"position_mm": list(plane_at), "quaternion_wxyz": q},
                                  "aperture": {"shape": "circle", "radius_mm": plane_radius}, "absorbing": True,
                                  "medium": "air"}],
                "targets": []}
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def plane_power(summary: dict) -> float:
    return summary["observations"][0]["total_power_W"]


@requires_ocp
@requires_engine
class InspectTests(unittest.TestCase):
    def test_a_step_lens_states_its_unit_bodies_faces_and_optic(self):
        with TempDir() as tmp:
            code, out, _ = cad("inspect", DATA / "biconvex.step", "--report", tmp / "r.json")
            self.assertEqual((code, out["status"], out["format"], out["file_unit"]), (0, "INSPECTED", "STEP", "mm"))
            report = json.loads((tmp / "r.json").read_text("utf-8"))
        (body,) = report["bodies"]
        self.assertEqual((body["kind"], body["optic"]["kind"]), ("SOLID", "LENS"))
        spheres = [f for f in body["face_list"] if f["kind"] == "sphere"]
        self.assertEqual(sorted(round(f["radius_mm"], 6) for f in spheres), [50.0, 50.0])
        # outward normals: the front sphere faces -Z, the back one +Z
        self.assertEqual(sorted(round(f["outward_normal"][2]) for f in spheres), [-1, 1])
        self.assertEqual(out["next_command"][:3], ["os-optics-kit", "cad", "import"])

    def test_units_scale_the_geometry_and_an_stl_unit_is_assumed(self):
        boxes = {}
        with TempDir() as tmp:
            for name in ("ring_mount.step", "ring_mount_cm.step", "ring_mount_inch.step", "ring_mount_binary.stl"):
                code, out, _ = cad("inspect", DATA / name, "--report", tmp / f"{name}.json")
                self.assertEqual(code, 0, name)
                report = json.loads((tmp / f"{name}.json").read_text("utf-8"))
                boxes[name] = report["bodies"][0]["box_mm"]
                if name.endswith(".stl"):
                    self.assertTrue(out["unit_assumed"])
            code, _, _ = cad("inspect", DATA / "ring_mount_binary.stl", "--units", "cm", "--report", tmp / "cm.json")
            scaled = json.loads((tmp / "cm.json").read_text("utf-8"))["bodies"][0]["box_mm"]
        for name, box in boxes.items():
            for got, want in zip(box[0] + box[1], [-20, -20, 0, 20, 20, 10]):
                self.assertAlmostEqual(got, want, delta=1e-5, msg=name)
        self.assertAlmostEqual(scaled[1][0], 200.0, delta=1e-4)


@requires_ocp
@requires_engine
class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = TempDir()
        self.tmp = tmp.__enter__()
        self.addCleanup(tmp.__exit__)
        self.glass = self.tmp / "glass.json"
        self.glass.write_text(json.dumps(GLASS), encoding="utf-8")

    def test_a_lens_is_written_exact_with_a_probe_at_its_paraxial_focus_and_traces(self):
        out_path = self.tmp / "lens.json"
        code, out, err = cad("import", DATA / "biconvex.step", "--material", self.glass, "--out", out_path)
        self.assertEqual((code, out["status"], out["engine_check"]), (0, "IMPORTED", "FULL"), err)
        report = json.loads((self.tmp / "lens.cad-report.json").read_text("utf-8"))
        (element,) = report["elements"]
        self.assertEqual((element["kind"], element["accuracy"]["basis"]), ("LENS", "ANALYTIC"))
        truth = TRUTH["biconvex.step"]["bodies"][0]
        r1, r2 = (s["radius_mm"] for s in truth["surfaces"])
        self.assertEqual([round(s["radius_mm"], 9) for s in element["surfaces"]], [r1, r2])
        thickness = truth["center_thickness"]
        self.assertAlmostEqual(element["surfaces"][1]["vertex_z_mm"], thickness, places=9)
        # the probe's plane sits at the thick lens's back focus (in air, so within the air index's share)
        power = (INDEX - 1) * (1 / r1 - 1 / r2 + (INDEX - 1) * thickness / (INDEX * r1 * r2))
        back_focus = (1 - (INDEX - 1) * thickness / (INDEX * r1)) / power
        self.assertAlmostEqual(report["probe"]["plane_z_mm"] - thickness, back_focus, delta=2e-3 * back_focus)
        summary = run(out_path, self.tmp / "run")
        self.assertEqual(summary["outcome"]["execution"]["outcome"], "COMPLETED")
        # two uncoated faces reflect about 4 % each; the rest arrives at the focus
        self.assertAlmostEqual(plane_power(summary) / SOURCE_W, (1 - ((INDEX - 1) / (INDEX + 1)) ** 2) ** 2, delta=0.01)
        self.assertEqual(summary["observations"][0]["status"], "PASS")

    def test_without_a_named_glass_a_recognized_optic_is_refused_and_nothing_written(self):
        code, _, err = cad("import", DATA / "biconvex.step", "--out", self.tmp / "p.json")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "MATERIAL_REQUIRED"))
        self.assertEqual(list(self.tmp.iterdir()), [self.glass])
        # as an opaque part it imports
        code, out, _ = cad("import", DATA / "biconvex.step", "--role", "mechanical", "--out", self.tmp / "p.json")
        self.assertEqual((code, out["elements"]["total"], out["mechanics"]["total"]), (0, 0, 1))

    def test_existing_outputs_are_kept_unless_overwrite(self):
        target = self.tmp / "p.json"
        target.write_text("{}", encoding="utf-8")
        code, _, err = cad("import", DATA / "biconvex.step", "--material", self.glass, "--out", target)
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "OUTPUT_EXISTS"))
        self.assertEqual(target.read_text("utf-8"), "{}")
        code, _, _ = cad("import", DATA / "biconvex.step", "--material", self.glass, "--out", target, "--overwrite")
        self.assertEqual(code, 0)
        code, _, err = cad("import", DATA / "biconvex.step", "--material", self.glass, "--out", DATA / "biconvex.step")
        self.assertEqual(json.loads(err)["error"]["code"], "OUTPUT_IS_INPUT")

    def test_a_failed_report_write_leaves_the_previous_outputs(self):
        from unittest import mock

        from os_optics_kit import import_prescription

        target, report = self.tmp / "p.json", self.tmp / "p.cad-report.json"
        before = {"old": True}
        # --overwrite: the report cannot be moved into place; the Project it replaced is restored, no temporary is left
        for path in (target, report):
            path.write_text(json.dumps(before), encoding="utf-8")
        real = os.replace

        def refuse_report(src, dst, *args, **kwargs):
            if Path(dst) == report and Path(src).name.startswith(".cad-"):
                raise PermissionError("report locked")
            return real(src, dst, *args, **kwargs)

        with mock.patch("os.replace", refuse_report):
            code, _, err = cad("import", DATA / "biconvex.step", "--material", self.glass, "--out", target, "--overwrite")
        self.assertEqual(code, 4, err)
        self.assertEqual((json.loads(target.read_text("utf-8")), json.loads(report.read_text("utf-8"))), (before, before))
        # new outputs: the report cannot be published; the new Project is taken back
        target.unlink()
        report.unlink()
        publish = import_prescription._publish_new

        def refuse_new_report(staged, output):
            if Path(output) == report:
                raise PermissionError("report locked")
            return publish(staged, output)

        with mock.patch.object(import_prescription, "_publish_new", refuse_new_report):
            code, _, err = cad("import", DATA / "biconvex.step", "--material", self.glass, "--out", target)
        self.assertEqual(code, 4, err)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), [self.glass.name])

    def test_a_placed_lens_keeps_its_cad_vertices_under_the_pose(self):
        code, _, err = cad("import", DATA / "biconvex.step", "--material", self.glass, "--out", self.tmp / "p.json",
                           "--position", "10,20,30", "--quaternion", "0.7071067811865476,0.7071067811865476,0,0", "--no-probe")
        self.assertEqual(code, 0, err)
        project = json.loads((self.tmp / "p.json").read_text("utf-8"))
        (lens,) = project["components"]
        # the CAD vertex (0, 0, 0) with axis +Z: turned 90 degrees about X the axis is -Y, the vertex at the position
        self.assertEqual([round(c, 9) for c in lens["nominal_pose"]["position_mm"]], [10.0, 20.0, 30.0])
        w, x, y, z = lens["nominal_pose"]["quaternion_wxyz"]
        axis = [2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)]
        self.assertEqual([round(c, 9) + 0.0 for c in axis], [0.0, -1.0, 0.0])

    def test_a_mount_on_a_bench_passes_its_bore_and_absorbs_on_its_face(self):
        mount = DATA / "ring_mount.step"
        bench(self.tmp / "pass.json", (0.0, 0.0, -20.0), plane_at=(0.0, 0.0, 30.0))
        code, out, err = cad("import", mount, "--into", self.tmp / "pass.json", "--out", self.tmp / "mounted.json")
        self.assertEqual((code, out["engine_check"]), (0, "FULL"), err)
        self.assertGreater(plane_power(run(self.tmp / "mounted.json", self.tmp / "run-pass")) / SOURCE_W, 0.999)
        if not facet_bodies():
            self.skipTest("this os-optics traces a holed face of facets facet by facet (no facet bodies)")
        bench(self.tmp / "hit.json", (16.0, 0.0, -20.0), plane_at=(16.0, 0.0, 30.0), waist=0.3)
        code, _, err = cad("import", mount, "--into", self.tmp / "hit.json", "--out", self.tmp / "blocked.json")
        self.assertEqual(code, 0, err)
        summary = run(self.tmp / "blocked.json", self.tmp / "run-hit")
        self.assertEqual(plane_power(summary), 0.0)
        self.assertNotIn(summary["observations"][0]["status"], ("OUT_OF_MODEL_SCOPE", "UNKNOWN"))

    def test_a_lens_in_its_mount_needs_an_engine_that_checks_facet_bodies(self):
        code, out, err = cad("import", DATA / "lens_in_mount.step", "--material", self.glass, "--out", self.tmp / "p.json")
        if not facet_bodies():
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "ENGINE_FACET_BODIES_REQUIRED"))
            return
        self.assertEqual((code, out["status"]), (0, "IMPORTED"), err)
        report = json.loads((self.tmp / "p.cad-report.json").read_text("utf-8"))
        self.assertEqual(report["check"]["optical_solids"], "VALID")
        summary = run(self.tmp / "p.json", self.tmp / "run")
        self.assertGreater(plane_power(summary) / SOURCE_W, 0.9)

    def test_an_stl_part_states_its_accuracy(self):
        code, _, err = cad("import", DATA / "ring_mount_binary.stl", "--out", self.tmp / "p.json")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "STL_ACCURACY_REQUIRED"))
        code, out, err = cad("import", DATA / "ring_mount_binary.stl", "--chord-deviation", "0.2", "--out", self.tmp / "p.json")
        self.assertEqual(code, 0, err)
        model = json.loads((self.tmp / "p.json").read_text("utf-8"))["optical_models"][0]["model"]
        self.assertEqual((model["model_kind"], model["approximation"], model["max_chord_deviation_mm"]),
                         ("FACET_SOLID", "TESSELLATED_FROM_CAD", "0.2"))
        self.assertEqual({g["traced"] for g in model["facet_groups"]}, {"ABSORBED"})
        # an STL body is never an optic: it has no analytic faces
        code, _, err = cad("import", DATA / "ring_mount_binary.stl", "--role", "lens", "--material", self.glass,
                           "--chord-deviation", "0.2", "--out", self.tmp / "q.json")
        self.assertEqual(code, 4)
        self.assertIn("OPTIC_NOT_ANALYTIC", err)

    def test_an_open_shell_is_not_imported(self):
        code, _, err = cad("import", DATA / "open_shell.step", "--out", self.tmp / "p.json")
        error = json.loads(err)["error"]
        self.assertEqual((code, error["code"]), (4, "NOTHING_IMPORTED"))
        self.assertEqual([b["code"] for b in error["bodies"]], ["OPEN_SHELL"])

    def test_a_flat_mirror_needs_its_face_and_reflects(self):
        code, _, err = cad("import", DATA / "flat_mirror.step", "--body", "B1=mirror", "--out", self.tmp / "m.json")
        error = json.loads(err)["error"]
        self.assertEqual((code, error["code"]), (4, "MIRROR_FACE_REQUIRED"))
        coated = next(c["face_id"] for c in error["candidates"] if c["normal"][2] > 0.5)
        # a beam at 45 degrees onto the coated face (z = 0, normal +Z) leaves along the mirror image of its direction
        s = math.sqrt(0.5)
        bench(self.tmp / "b.json", (-20 * s, 0.0, 20 * s), direction=(s, 0.0, -s), plane_at=(20 * s, 0.0, 20 * s),
              waist=0.3, plane_radius=5.0)
        document = json.loads((self.tmp / "b.json").read_text("utf-8"))
        document["observations"][0]["pose"]["quaternion_wxyz"] = quaternion_to((s, 0.0, s))
        (self.tmp / "b.json").write_text(json.dumps(document), encoding="utf-8")
        code, _, err = cad("import", DATA / "flat_mirror.step", "--body", "B1=mirror", "--reflect", f"B1={coated}",
                           "--into", self.tmp / "b.json", "--out", self.tmp / "m.json")
        self.assertEqual(code, 0, err)
        self.assertGreater(plane_power(run(self.tmp / "m.json", self.tmp / "run")) / SOURCE_W, 0.999)

    def test_a_concave_mirror_keeps_its_radius_sign(self):
        code, _, err = cad("import", DATA / "concave_mirror.step", "--body", "B1=mirror", "--out", self.tmp / "m.json")
        self.assertEqual(code, 0, err)
        report = json.loads((self.tmp / "m.cad-report.json").read_text("utf-8"))
        (element,) = report["elements"]
        self.assertEqual(element["kind"], "MIRROR")
        self.assertAlmostEqual(element["surfaces"][0]["radius_mm"], TRUTH["concave_mirror.step"]["bodies"][0]["surfaces"][0]["radius_mm"])

    def test_a_right_angle_prism_turns_a_beam_by_total_internal_reflection(self):
        # legs x = 0..10 and y = 0..10 faces? the prism's box is the unit 10 mm cube cut on its diagonal; read its faces
        code, _, err = cad("inspect", DATA / "right_angle_prism.step", "--report", self.tmp / "i.json")
        faces = json.loads((self.tmp / "i.json").read_text("utf-8"))["bodies"][0]["face_list"]
        planes = sorted(faces, key=lambda f: -f["area_mm2"])
        hypotenuse = planes[0]["outward_normal"]
        legs = [f for f in planes[1:] if abs(sum(a * b for a, b in zip(f["outward_normal"], hypotenuse)) + math.sqrt(0.5)) < 1e-6]
        self.assertEqual(len(legs), 2)
        enter, leave = legs
        d = [-c for c in enter["outward_normal"]]
        start = [p - 15 * c for p, c in zip(enter["point_mm"], d)]
        plane_at = [p + 15 * c for p, c in zip(leave["point_mm"], leave["outward_normal"])]
        bench(self.tmp / "b.json", start, direction=d, plane_at=plane_at, waist=0.3, plane_radius=8.0)
        document = json.loads((self.tmp / "b.json").read_text("utf-8"))
        document["observations"][0]["pose"]["quaternion_wxyz"] = quaternion_to(leave["outward_normal"])
        (self.tmp / "b.json").write_text(json.dumps(document), encoding="utf-8")
        code, out, err = cad("import", DATA / "right_angle_prism.step", "--material", self.glass, "--into",
                             self.tmp / "b.json", "--out", self.tmp / "p.json")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["elements"]["shown"][0]["accuracy"]["basis"], "FACETED_EXACT")
        # two normal-incidence faces each reflect R; the hypotenuse reflects totally
        transmitted = (1 - ((INDEX - 1) / (INDEX + 1)) ** 2) ** 2
        self.assertAlmostEqual(plane_power(run(self.tmp / "p.json", self.tmp / "run")) / SOURCE_W, transmitted, delta=0.01)

    def test_a_free_form_face_is_refused_unless_fitted(self):
        code, out, err = cad("import", DATA / "even_asphere.step", "--material", self.glass, "--out", self.tmp / "a.json")
        self.assertEqual(code, 4)
        self.assertIn("OPTIC_NOT_ANALYTIC", err)
        code, out, err = cad("import", DATA / "even_asphere.step", "--material", self.glass, "--fit-aspheres", "--out",
                             self.tmp / "a.json")
        self.assertEqual(code, 0, err)
        element = json.loads((self.tmp / "a.cad-report.json").read_text("utf-8"))["elements"][0]
        self.assertEqual(element["accuracy"]["basis"], "FITTED")
        self.assertLess(element["accuracy"]["max_deviation_mm"], 1e-4)

    def test_a_cemented_doublet_is_one_element_of_two_glasses(self):
        flint = {**GLASS, "material_id": "TEST_FLINT", "dispersion": {"kind": "CONSTANT_INDEX", "refractive_index": "1.62"}}
        (self.tmp / "flint.json").write_text(json.dumps(flint), encoding="utf-8")
        code, _, err = cad("inspect", DATA / "cemented_doublet.step", "--report", self.tmp / "i.json")
        bodies = {b["name"]: b["body_id"] for b in json.loads((self.tmp / "i.json").read_text("utf-8"))["bodies"]}
        code, out, err = cad("import", DATA / "cemented_doublet.step", "--material", f"{bodies['CROWN']}={self.glass}",
                             "--material", f"{bodies['FLINT']}={self.tmp / 'flint.json'}", "--out", self.tmp / "d.json")
        self.assertEqual(code, 0, err)
        (element,) = json.loads((self.tmp / "d.cad-report.json").read_text("utf-8"))["elements"]
        self.assertEqual((element["kind"], element["media"]), ("CEMENTED", ["TEST_CROWN", "TEST_FLINT"]))
        model = json.loads((self.tmp / "d.json").read_text("utf-8"))["optical_models"][0]["model"]
        self.assertIn("CEMENT_LAYER_NOT_MODELLED", model["approximations"])

    def test_a_body_less_material_is_not_applied_to_a_flat_shape_among_other_bodies(self):
        # closed_shells.step holds a plate and a prism-shaped block: glass or metal, the user says which
        code, _, err = cad("import", DATA / "closed_shells.step", "--material", self.glass, "--out", self.tmp / "p.json")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "ROLE_REQUIRED"))
        code, out, err = cad("import", DATA / "closed_shells.step", "--role", "mechanical", "--out", self.tmp / "p.json")
        self.assertEqual((code, out["mechanics"]["total"] >= 1), (0, True), err)

    def test_an_iges_part_imports(self):
        code, out, err = cad("import", DATA / "plano_concave_brep.igs", "--material", self.glass, "--out", self.tmp / "p.json")
        self.assertEqual((code, out["format"]), (0, "IGES"), err)
        element = json.loads((self.tmp / "p.cad-report.json").read_text("utf-8"))["elements"][0]
        truth = TRUTH["plano_concave_brep.igs"]["bodies"][0]["surfaces"][0]["radius_mm"]
        self.assertAlmostEqual(element["surfaces"][0]["radius_mm"], truth, places=6)
