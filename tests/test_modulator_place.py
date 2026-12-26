"""``os-optics-kit modulator place / set-pattern / analyze`` and the case pattern files (``patterns.json``).

The pose helper and the patterns.json format checks need only the standard library; the focal summary needs numpy;
placing, the pattern binding, the analysis and ``cases patterns`` / ``cases verify`` need the engine with the
MODULATOR model (os-optics 0.15)."""

from __future__ import annotations

import ast
import hashlib
import json
import math
from pathlib import Path
import shlex
import shutil
import unittest

from os_optics_kit import cases as C
from os_optics_kit import modulator as M
from os_optics_kit import modulator_place as mp
from tests.workflow_fixtures import TempDir, invoke, requires_engine, requires_numpy

ROOT = Path(__file__).resolve().parents[1]
SLM_CASE = ROOT / "cases" / "slm-vortex-fourier"
DMD_CASE = ROOT / "cases" / "dmd-diffraction-orders"
DMD_PROFILE = "dmd-1920x1080-7.56um"
LCOS_PROFILE = "lcos-phase-1920x1200-8um"


def angle_deg(a, b):
    dot = sum(x * y for x, y in zip(a, b)) / math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return math.degrees(math.acos(max(-1.0, min(1.0, dot))))


def base_project():
    """The slm-vortex-fourier Project without its modulator: the source LASER and the plane OUT."""
    document = json.loads((SLM_CASE / "project.json").read_text(encoding="utf-8"))
    document["components"] = [c for c in document["components"] if c["instance_id"] != "SLM"]
    document.pop("optical_models", None)
    return document


class FacingPoseTests(unittest.TestCase):
    def test_normal_incidence(self):
        pose = mp.facing_pose((0, 0, -1))
        self.assertEqual(pose["quaternion_wxyz"], [1.0, 0.0, 0.0, 0.0])
        self.assertEqual((pose["normal"], pose["aoi_deg"]), ([0.0, 0.0, 1.0], 0.0))
        # light travelling along +Z meets a face turned half a turn about X
        self.assertEqual(mp.facing_pose((0, 0, 1))["quaternion_wxyz"], [0.0, 1.0, 0.0, 0.0])
        # a face normal along X keeps the device +X along design +Y
        self.assertAlmostEqual(mp.facing_pose((-1, 0, 0))["x_axis"][1], 1.0)

    def test_aoi_about_the_tilt_axis(self):
        incoming = (0.0, 0.0, -1.0)
        pose = mp.facing_pose(incoming, 24, 45)
        self.assertAlmostEqual(pose["aoi_deg"], 24.0, places=12)
        self.assertAlmostEqual(angle_deg(pose["specular_direction"], [-c for c in incoming]), 48.0, places=12)
        x, y, n = mp._device_axes(pose["quaternion_wxyz"])
        for got, want in zip((x, y, n), (pose["x_axis"], pose["y_axis"], pose["normal"])):
            for a, b in zip(got, want):
                self.assertAlmostEqual(a, b, places=12)
        # the turn is about the 45 deg diagonal: the light arrives in the plane of the normal and the other diagonal
        along = [(pose["x_axis"][i] + pose["y_axis"][i]) / math.sqrt(2) for i in range(3)]
        self.assertAlmostEqual(sum(a * b for a, b in zip(along, incoming)), 0.0, places=12)

    def test_dmd_on_light_leaves_along_the_normal(self):
        model = M.PROFILES[DMD_PROFILE]["model"]
        pose = mp.facing_pose((0.3, -0.2, -1.0), 24, 45)
        directions = mp.mirror_directions(model, pose["quaternion_wxyz"], (0.3, -0.2, -1.0))
        self.assertLess(directions["on"]["from_face_normal_deg"], 1e-9)
        self.assertAlmostEqual(directions["off"]["from_face_normal_deg"], 48.0, places=9)
        self.assertIsNone(mp.mirror_directions(M.PROFILES[LCOS_PROFILE]["model"], pose["quaternion_wxyz"], (0, 0, -1)))

    def test_on_light_reads_along_the_normal_from_every_direction(self):
        # one rounding step in a cosine of 1 is 8.5e-7 deg, so how a platform rounds must not reach the angle
        model = M.PROFILES[DMD_PROFILE]["model"]
        angles = []
        for i in range(200):
            incoming = (math.cos(0.7 * i), math.sin(1.3 * i), -1.0 - 0.01 * i)
            pose = mp.facing_pose(incoming, 24, 45)
            angles.append(mp.mirror_directions(model, pose["quaternion_wxyz"], incoming)["on"]["from_face_normal_deg"])
        self.assertLess(max(angles), 1e-9)

    def test_refusals(self):
        for incoming, aoi in (((0, 0, 0), 0), ((0, 0, -1), 90), ((0, 0, -1), float("nan"))):
            with self.assertRaises(mp.wc.WorkflowError) as caught:
                mp.facing_pose(incoming, aoi)
            self.assertEqual(caught.exception.code, "BAD_ARGUMENT")


class PatternsFileTests(unittest.TestCase):
    """The PATTERNS format check of a case: patterns.json declares exactly the FILE patterns, no array committed."""

    def setUp(self):
        self._tmp = TempDir()
        self.case = self._tmp.__enter__()
        shutil.copy(SLM_CASE / "patterns.json", self.case / "patterns.json")
        self.document = json.loads((SLM_CASE / "project.json").read_text(encoding="utf-8"))

    def tearDown(self):
        self._tmp.__exit__(None, None, None)

    def problems(self, files=("patterns.json",)):
        return C.check_patterns(self.case, self.document, list(files))

    def test_the_case_declares_its_bound_file(self):
        self.assertEqual(C.bound_patterns(self.document)["slm-vortex.npy"]["component"], "SLM")
        self.assertEqual(self.problems(), [])
        self.assertEqual(C.check_case(SLM_CASE), [])

    def test_committed_arrays_and_wrong_declarations(self):
        self.assertEqual([c for c, _m in self.problems(("patterns.json", "slm-vortex.npy"))], ["PATTERNS"])
        entries = json.loads((self.case / "patterns.json").read_text(encoding="utf-8"))
        entries["patterns"][0]["file_name"] = "other.npy"
        (self.case / "patterns.json").write_text(json.dumps(entries), encoding="utf-8")
        self.assertIn("must declare exactly", self.problems()[0][1])
        entries["patterns"][0]["colour"] = "red"
        (self.case / "patterns.json").write_text(json.dumps(entries), encoding="utf-8")
        self.assertIn("only the keys", self.problems()[0][1])
        (self.case / "patterns.json").unlink()
        self.assertIn("declares none", self.problems()[0][1])
        self.document["components"] = [c for c in self.document["components"] if c["instance_id"] != "SLM"]
        self.assertEqual(self.problems(), [])


ANALYZE = "os-optics-kit modulator analyze "
#: where commands are documented: the guides, the cases, the skills and the top-level pages
DOCUMENTED = ("docs", "cases", "skills", "README.md", "README.zh-CN.md", "AGENT_GUIDE.md")


def documented_analyze_commands():
    """Every ``os-optics-kit modulator analyze`` command line of the Markdown pages: (page, argv after the tool)."""
    commands = []
    for entry in DOCUMENTED:
        path = ROOT / entry
        for page in sorted(path.rglob("*.md")) if path.is_dir() else [path]:
            for line in page.read_text(encoding="utf-8").splitlines():
                if line.strip().startswith(ANALYZE):
                    argv = shlex.split(line.strip()[len("os-optics-kit modulator "):], comments=True)
                    commands.append((page.relative_to(ROOT).as_posix(), argv))
    return commands


def analysis_request_of(argv):
    """The engine request ``modulator analyze`` sends for ``argv`` (the CLI parser and request mapping)."""
    return M._analysis_request(M.build_parser().parse_args(argv))


def case_orders_request():
    """The ``ORDERS`` request of the case's check_orders.py, read from its source (no NumPy or engine needed)."""
    tree = ast.parse((DMD_CASE / "check_orders.py").read_text(encoding="utf-8"))
    constants: dict = {}

    class Constants(ast.NodeTransformer):
        def visit_Name(self, node):
            return ast.copy_location(ast.Constant(constants[node.id]), node)

    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == "ORDERS":
            return ast.literal_eval(Constants().visit(node.value))
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, TypeError, SyntaxError):
            continue
        if isinstance(target, ast.Name):
            constants[target.id] = value
        elif isinstance(target, ast.Tuple) and all(isinstance(e, ast.Name) for e in target.elts):
            constants.update(zip((e.id for e in target.elts), value))
    raise AssertionError("check_orders.py defines no ORDERS request")


def case_analyze_commands():
    """The documented commands of the DMD case: its own pages', and the guides' order analysis of a DMD."""
    return [(page, argv) for page, argv in documented_analyze_commands()
            if page.startswith("cases/dmd-diffraction-orders/") or ("--orders" in argv and "DMD" in argv)]


class AnalyzeMaxOrderTests(unittest.TestCase):
    """``--max-order`` is N or P,Q, mapped to the engine ORDERS request's ``max_order`` (one value or [p, q])."""

    def request(self, *extra):
        return analysis_request_of(["analyze", "run", "--device", "DMD", "--orders", "8,1", *extra])

    def test_one_value_or_a_pair(self):
        self.assertEqual(self.request(), {"output": {"kind": "ORDERS", "period_px": [8, 1], "max_order": 3}})
        self.assertEqual(self.request("--max-order", "40")["output"]["max_order"], 40)
        self.assertEqual(self.request("--max-order", "0")["output"]["max_order"], 0)
        self.assertEqual(self.request("--max-order", "40,6"),
                         {"output": {"kind": "ORDERS", "period_px": [8, 1], "max_order": [40, 6]}})
        self.assertEqual(self.request("--max-order", " 40, 6 ")["output"]["max_order"], [40, 6])
        self.assertEqual(self.request("--max-order", "40,6", "--wavelength-nm", "532"),
                         {"output": {"kind": "ORDERS", "period_px": [8, 1], "max_order": [40, 6]},
                          "wavelength_nm": 532.0})

    def test_bad_input_is_refused(self):
        for text in ("40,x", "1,2,3", "-1", "4,-1", "1.5", "", ",", "40,", "a"):
            code, document, err = invoke(M.main, ["analyze", "run", "--device", "DMD", "--orders", "8,1",
                                                  "--max-order", text])
            self.assertEqual((code, document), (4, None), text)
            error = json.loads(err)["error"]
            self.assertEqual(error["code"], "BAD_ARGUMENT", text)
            self.assertIn("--max-order", error["message"])
            self.assertIn("N or P,Q", error["message"])


class DocumentedAnalyzeCommandTests(unittest.TestCase):
    """Every documented ``modulator analyze`` command parses; the DMD case's commands send its check's request."""

    def test_every_documented_command_parses(self):
        commands = documented_analyze_commands()
        self.assertGreaterEqual(len(commands), 6)
        for page, argv in commands:
            with self.subTest(page=page, command=" ".join(argv)):
                analysis_request_of(argv)

    def test_the_case_commands_send_the_request_of_check_orders(self):
        expected = case_orders_request()
        self.assertEqual(expected, {"output": {"kind": "ORDERS", "period_px": [8, 1], "max_order": [40, 6]}})
        commands = case_analyze_commands()
        self.assertEqual(sorted({page for page, _argv in commands}),
                         ["cases/dmd-diffraction-orders/CASE.md", "cases/dmd-diffraction-orders/README.md",
                          "cases/dmd-diffraction-orders/README.zh-CN.md", "docs/en/modulator.md",
                          "docs/zh-CN/modulator.md"])
        for page, argv in commands:
            with self.subTest(page=page, command=" ".join(argv)):
                self.assertEqual(analysis_request_of(argv), expected)


@requires_numpy
class FocalSummaryTests(unittest.TestCase):
    def test_ring_and_spot(self):
        import numpy as np

        u = np.linspace(-0.2, 0.2, 81)
        uu, vv = np.meshgrid(u, u)
        r = np.hypot(uu, vv)
        ring = mp.focal_summary({"u_mm": u.tolist(), "v_mm": u.tolist(),
                                 "relative_irradiance_per_mm2": np.exp(-((r - 0.09) / 0.02) ** 2).tolist()})
        self.assertEqual(ring["shape"], "RING")
        self.assertAlmostEqual(ring["ring_diameter_um"], 180.0, delta=1.0)
        spot = mp.focal_summary({"u_mm": u.tolist(), "v_mm": u.tolist(),
                                 "relative_irradiance_per_mm2": np.exp(-(r / 0.03) ** 2).tolist()})
        self.assertEqual((spot["shape"], spot["peak_u_mm"]), ("SPOT", 0.0))
        self.assertNotIn("ring_diameter_um", spot)


class ModelScopeTests(unittest.TestCase):
    def test_out_of_scope_quantities_and_failed_validity(self):
        failed = {"parameter": "beam_radius_pitches", "minimum": 4.0, "observed": 2.0, "within": False,
                  "code": "BEAM_BELOW_PIXEL_SCALE"}
        ok = {"parameter": "pitch_over_wavelength_x", "minimum": 1.0, "observed": 15.0, "within": True}
        inside = {"models": [{"validity": [ok]}], "quantities": [{"quantity_id": "a", "state": "KNOWN"}]}
        self.assertEqual(mp.model_scope(inside), {"state": "IN_MODEL_SCOPE"})
        outside = {"models": [{"validity": [ok, failed]}], "quantities": [
            {"quantity_id": "b", "state": "OUT_OF_MODEL_SCOPE", "reason": "BEAM_BELOW_PIXEL_SCALE",
             "value_basis": {"validity": [failed]}}, {"quantity_id": "a", "state": "KNOWN"}]}
        self.assertEqual(mp.model_scope(outside), {"state": "OUT_OF_MODEL_SCOPE", "reasons": ["BEAM_BELOW_PIXEL_SCALE"],
                                                   "quantities": ["b"], "failed_validity": [failed]})
        self.assertEqual(mp.summarize(outside)["model_scope"]["state"], "OUT_OF_MODEL_SCOPE")


@requires_engine
class PlaceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.project = self.tmp / "base.json"
        self.project.write_text(mp.project_text(base_project()), encoding="utf-8")

    def tearDown(self):
        self._tmp.__exit__(None, None, None)

    def test_profile_with_a_file_pattern_reproduces_the_case(self):
        recipe = json.loads((SLM_CASE / "patterns.json").read_text(encoding="utf-8"))["patterns"][0]
        out = self.tmp / "placed" / "project.json"
        result = mp.place(self.project, "SLM", profile=LCOS_PROFILE, pattern=recipe, out=out)
        self.assertEqual((result["status"], result["ops"]), ("EDITED", ["add_optical_model", "add_component"]))
        self.assertEqual(result["device"]["native_class"], "modulator.lcos_phase")
        pattern = result["modulator_pattern"]
        self.assertEqual((pattern["kind"], pattern["content"]), ("FILE", "LEVELS"))
        data = (out.parent / pattern["file_name"]).read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), pattern["sha256"])
        self.assertEqual(out.read_bytes(), (SLM_CASE / "project.json").read_bytes())
        error = self.place_error(out, "SLM", profile=LCOS_PROFILE)
        self.assertEqual(error, "DUPLICATE_ID")

    def test_a_placed_profile_is_the_template_with_design_basis_status(self):
        """The native class records a placed profile as an engine design value (docs/en/modulator.md): status
        DESIGN_BASIS instead of the template's DECLARED, plus the array's edge half widths; nothing else differs."""
        for name in M.PROFILES:
            with self.subTest(profile=name):
                out = self.tmp / name / "project.json"
                mp.place(self.project, "DEV", profile=name, out=out)
                placed = mp.device_model(mp.read_project(out), "DEV")
                template = M.profile(name)["model"]
                self.assertEqual((template["status"], placed["status"]), ("DECLARED", "DESIGN_BASIS"))
                self.assertEqual(sorted(set(placed) - set(template)), ["edge_half_widths_mm"])
                self.assertEqual({k: v for k, v in placed.items() if k not in ("status", "edge_half_widths_mm")},
                                 {k: v for k, v in template.items() if k != "status"})

    def place_error(self, project, instance_id, **options):
        with self.assertRaises(mp.wc.WorkflowError) as caught:
            mp.place(project, instance_id, **options)
        return caught.exception.code

    def test_cli_place_dmd_facing_the_beam_and_set_pattern(self):
        out = self.tmp / "dmd" / "project.json"
        code, document, err = invoke(M.main, [
            "place", str(self.project), "--instance-id", "DMD", "--profile", DMD_PROFILE, "--reflectance", "0.88",
            "--position", "0,0,-20", "--face-beam", "0,0,-1", "--aoi-deg", "24", "--tilt-axis-deg", "45",
            "--pattern", "stripes", "--period-px", "8", "--pattern-file", "stripes.npy", "--out", str(out)])
        self.assertEqual(code, 0, err)
        self.assertLess(document["mirror_directions"]["on"]["from_face_normal_deg"], 1e-9)
        self.assertEqual(document["recipe"]["file_name"], "stripes.npy")
        placed = mp.component_of(mp.read_project(out), "DMD")
        self.assertEqual(placed["nominal_pose"]["quaternion_wxyz"], document["facing"]["quaternion_wxyz"])
        model = mp.device_model(mp.read_project(out), "DMD")
        self.assertEqual(model["mirror_reflectance"], "0.88")
        code, document, err = invoke(M.main, ["set-pattern", str(out), "--instance-id", "DMD", "--pattern", "uniform",
                                              "--value", "0"])
        self.assertEqual(code, 0, err)
        self.assertEqual(mp.component_of(mp.read_project(out), "DMD")["modulator_pattern"],
                         {"kind": "UNIFORM", "content": "BINARY", "value": "0"})
        code, _document, err = invoke(M.main, ["set-pattern", str(out), "--instance-id", "LASER", "--pattern",
                                               "uniform"])
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "MODEL_NOT_RESOLVED"))  # a source
        code, _document, err = invoke(M.main, ["place", str(self.project), "--instance-id", "X", "--profile",
                                               DMD_PROFILE, "--aoi-deg", "10"])
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "BAD_ARGUMENT"))

    def test_overwrite_never_destroys_a_pattern_file_the_input_project_still_binds(self):
        """The new pattern is staged and replaces the old file only once the engine accepts the edited Project: a
        refused edit (here LEVELS on a model without phase responses) leaves the bound file as it was, and a Project
        written to another file in the same directory may not replace a file the input Project binds."""
        model = {k: v for k, v in M.profile(LCOS_PROFILE)["model"].items() if k != "phase_responses"}
        project = self.tmp / "p.json"
        mp.place(self.project, "SLM", model=model, out=project,
                 pattern={"kind": "blaze", "params": {"period_px": 8}, "file_name": "SLM-blaze.npy"})
        bound = self.tmp / "SLM-blaze.npy"
        before, project_before = bound.read_bytes(), project.read_bytes()
        refused = {"kind": "blaze", "params": {"period_px": 16, "wavelength_nm": 532}, "levels": 8,
                   "file_name": "SLM-blaze.npy"}
        with self.assertRaises(mp.wc.WorkflowError) as caught:
            mp.set_pattern(project, "SLM", refused, overwrite=True)
        self.assertEqual(caught.exception.code, "PROJECT_REJECTED")
        self.assertEqual((bound.read_bytes(), project.read_bytes()), (before, project_before))
        period_16 = {"kind": "blaze", "params": {"period_px": 16}, "file_name": "SLM-blaze.npy"}
        with self.assertRaises(mp.wc.WorkflowError) as caught:
            mp.set_pattern(project, "SLM", period_16, out=self.tmp / "p16.json", overwrite=True)
        self.assertEqual((caught.exception.code, caught.exception.details["bound_by"]), ("OUTPUT_EXISTS", "SLM"))
        self.assertEqual(bound.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["SLM-blaze.npy", "base.json", "p.json"])
        # another file name, or the edit written over the input Project, is fine
        other = mp.set_pattern(project, "SLM", {**period_16, "file_name": "SLM-blaze-16.npy"}, out=self.tmp / "p16.json")
        self.assertEqual((bound.read_bytes(), other["modulator_pattern"]["file_name"]), (before, "SLM-blaze-16.npy"))
        replaced = mp.set_pattern(project, "SLM", period_16, overwrite=True)
        self.assertEqual(hashlib.sha256(bound.read_bytes()).hexdigest(), replaced["modulator_pattern"]["sha256"])
        self.assertNotEqual(bound.read_bytes(), before)
        self.assertFalse([p for p in self.tmp.iterdir() if p.name.startswith(".pattern-")])

    def measured_table(self, wavelength="532", levels=256) -> dict:
        """A nonlinear drive-to-phase table, far from the profiles' LINEAR 2 pi calibration."""
        return {"kind": "TABLE", "wavelength_nm": wavelength, "data_kind": "MEASURED", "source": "test table",
                "phase_rad": [repr(round(2.15 * math.pi * (g / (levels - 1)) ** 1.8, 9)) for g in range(levels)]}

    def test_levels_quantized_against_another_response_are_refused(self):
        """The engine reads a LEVELS file through the placed model's response: place and set-pattern refuse levels
        quantized through other level phases or another level count, and write nothing."""
        table = self.tmp / "measured.json"
        table.write_text(json.dumps(self.measured_table()), encoding="utf-8")
        model = M.profile(LCOS_PROFILE)["model"]
        vortex = {"kind": "vortex", "params": {"charge": 5, "wavelength_nm": 532}}
        out = self.tmp / "refused" / "project.json"
        for recipe in ({**vortex, "response": str(table)}, {**vortex, "levels": 16}):
            with self.subTest(recipe=recipe), self.assertRaises(mp.wc.WorkflowError) as caught:
                mp.place(self.project, "SLM", model=model, pattern=recipe, out=out)
            self.assertEqual(caught.exception.code, "RESPONSE_NOT_IN_MODEL")
            for route in ("--response model", "--content PHASE_RAD", "--profile NAME"):
                self.assertIn(route, str(caught.exception))
        self.assertEqual([p for p in out.parent.rglob("*")], [])
        # a profile placed with levels of another calibration (no response supplied) is refused as well
        self.assertEqual(self.place_error(self.project, "SLM", profile=LCOS_PROFILE, pattern={**vortex, "levels": 16},
                                          out=out), "RESPONSE_NOT_IN_MODEL")
        catalog = self.tmp / "catalog.json"
        catalog.write_text(json.dumps(mp.test_catalog([LCOS_PROFILE])), encoding="utf-8")
        self.assertEqual(self.place_error(self.project, "SLM", sku=mp.TEST_PRODUCTS[LCOS_PROFILE], catalog=catalog,
                                          catalog_version=mp.TEST_CATALOG_VERSION, out=out,
                                          pattern={**vortex, "response": str(table)}), "RESPONSE_NOT_IN_MODEL")
        placed = self.tmp / "placed.json"
        mp.place(self.project, "SLM", profile=LCOS_PROFILE, out=placed)
        before = placed.read_bytes()
        code, _document, err = invoke(M.main, ["set-pattern", str(placed), "--instance-id", "SLM", "--pattern",
                                               "vortex", "--charge", "5", "--response", str(table)])
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "RESPONSE_NOT_IN_MODEL"), err)
        self.assertEqual(placed.read_bytes(), before)
        self.assertFalse((self.tmp / "SLM-vortex.npy").exists())
        # the phases of the table's levels need no response in the model
        shown = mp.set_pattern(placed, "SLM", {**vortex, "response": str(table), "content": "PHASE_RAD"})
        self.assertEqual(shown["modulator_pattern"]["content"], "PHASE_RAD")

    def test_levels_require_the_quantization_wavelength_in_the_placed_model(self):
        # The source has a valid 532 nm response. That must not mask a 633 nm calibration.
        table, model = self.tmp / "table633.json", self.tmp / "model.json"
        table.write_text(json.dumps(self.measured_table(wavelength="633")), encoding="utf-8")
        model.write_text(json.dumps(M.profile(LCOS_PROFILE)["model"]), encoding="utf-8")
        placed, out = self.tmp / "placed.json", self.tmp / "new.json"
        mp.place(self.project, "SLM", profile=LCOS_PROFILE, out=placed)
        before = placed.read_bytes()
        for command in (["set-pattern", str(placed)],
                        ["place", str(self.project), "--model", str(model), "--wavelength-nm", "633", "--out", str(out)]):
            with self.subTest(command=command[0]):
                code, _, err = invoke(M.main, [*command, "--instance-id", "SLM", "--pattern", "vortex", "--charge", "5",
                                               "--response", str(table), "--pattern-file", "vortex633.npy"])
                self.assertEqual(code, 4, err)
                error = json.loads(err)["error"]
                self.assertEqual(error["code"], "RESPONSE_NOT_IN_MODEL")
                self.assertIn("633", error["message"])
                self.assertEqual(placed.read_bytes(), before)
                self.assertFalse(out.exists())
                self.assertFalse((self.tmp / "vortex633.npy").exists())
                self.assertFalse(list(self.tmp.glob(".pattern-*")))

    def test_levels_or_a_response_that_would_be_discarded_are_refused(self):
        """Without --pattern, or beside a uniform pattern, nothing applies a supplied table: refused, even for a file
        that does not exist, and nothing is written."""
        placed = self.tmp / "placed.json"
        mp.place(self.project, "SLM", profile=LCOS_PROFILE, out=placed)
        before = placed.read_bytes()
        out = self.tmp / "refused" / "project.json"
        missing = str(self.tmp / "no-such-table.json")
        place = ["place", str(self.project), "--instance-id", "SLM", "--profile", LCOS_PROFILE, "--out", str(out)]
        change = ["set-pattern", str(placed), "--instance-id", "SLM"]
        uniform = ["--pattern", "uniform", "--content", "LEVELS", "--value", "3"]
        for argv in ([*place, "--response", missing], [*place, "--levels", "16"], [*place, "--response", "model"],
                     [*place, *uniform, "--response", missing], [*place, *uniform, "--levels", "16"],
                     [*place, "--pattern", "uniform", "--response", missing],
                     [*change, "--response", missing], [*change, *uniform, "--response", missing],
                     [*change, *uniform, "--levels", "256", "--response", "model"]):
            with self.subTest(argv=argv[4:]):
                code, _document, err = invoke(M.main, argv)
                error = json.loads(err)["error"]
                self.assertEqual((code, error["code"]), (4, "BAD_ARGUMENT"), err)
                self.assertIn("modulator place BASE.json --instance-id ID --profile NAME --pattern", error["message"])
        recipe = {"kind": "uniform", "content": "LEVELS", "value": 3, "response": missing}
        self.assertEqual(self.place_error(self.project, "SLM", profile=LCOS_PROFILE, pattern=recipe, out=out),
                         "BAD_ARGUMENT")
        self.assertEqual(placed.read_bytes(), before)
        self.assertFalse(out.parent.exists())

    def test_the_commands_the_uniform_refusal_names_apply_the_table(self):
        table = self.tmp / "measured.json"
        table.write_text(json.dumps(self.measured_table()), encoding="utf-8")
        placed = self.tmp / "placed.json"
        uniform = ["--pattern", "uniform", "--content", "LEVELS", "--value", "3"]
        for argv in (["place", str(self.project), "--instance-id", "SLM", "--profile", LCOS_PROFILE, "--pattern",
                      "blaze", "--period-px", "8", "--response", str(table), "--wavelength-nm", "532", "--out",
                      str(placed)],
                     ["set-pattern", str(placed), "--instance-id", "SLM", *uniform],
                     # "model" supplies no table: the level is read through the placed model's own response
                     ["set-pattern", str(placed), "--instance-id", "SLM", *uniform, "--response", "model",
                      "--wavelength-nm", "532"]):
            code, _document, err = invoke(M.main, argv)
            self.assertEqual(code, 0, err)
        model = mp.device_model(mp.read_project(placed), "SLM")
        self.assertEqual([r["kind"] for r in model["phase_responses"]], ["TABLE"])
        own = self.tmp / "own" / "project.json"
        model_file = self.tmp / "model.json"
        model_file.write_text(json.dumps(model), encoding="utf-8")
        code, document, err = invoke(M.main, ["place", str(self.project), "--instance-id", "SLM", "--model",
                                              str(model_file), *uniform, "--out", str(own)])
        self.assertEqual(code, 0, err)
        self.assertEqual(document["modulator_pattern"], {"kind": "UNIFORM", "content": "LEVELS", "value": "3"})

    def test_the_same_level_phases_pass_with_another_provenance_or_kind(self):
        model = M.profile(LCOS_PROFILE)["model"]
        stated = next(r for r in model["phase_responses"] if r["wavelength_nm"] == "532")
        same = [{**stated, "data_kind": "MEASURED", "source": "a calibration that confirms the template"},
                {"kind": "TABLE", "wavelength_nm": "532.0", "data_kind": "MEASURED",
                 "phase_rad": [repr(float(v)) for v in M.level_phases(stated)]}]
        for index, response in enumerate(same):
            with self.subTest(kind=response["kind"]):
                result = mp.place(self.project, "SLM", model=model, out=self.tmp / f"s{index}" / "project.json",
                                  pattern={"kind": "blaze", "params": {"period_px": 8}, "response": response})
                self.assertEqual(result["status"], "EDITED")
                self.assertFalse(result["pattern"]["quantization"]["response_in_model"])

    def test_a_response_file_placed_with_a_profile_is_the_devices_response(self):
        table = self.tmp / "measured.json"
        table.write_text(json.dumps(self.measured_table(levels=200)), encoding="utf-8")
        out = self.tmp / "measured" / "project.json"
        code, document, err = invoke(M.main, [
            "place", str(self.project), "--instance-id", "SLM", "--profile", LCOS_PROFILE, "--pattern", "vortex",
            "--charge", "5", "--response", str(table), "--wavelength-nm", "532", "--out", str(out)])
        self.assertEqual(code, 0, err)
        model = mp.device_model(mp.read_project(out), "SLM")
        self.assertEqual([(r["kind"], r["data_kind"], len(r["phase_rad"])) for r in model["phase_responses"]],
                         [("TABLE", "MEASURED", 200)])
        self.assertTrue(document["pattern"]["quantization"]["response_in_model"])
        self.assertEqual((document["device"]["supplied_response"]["levels"], document["recipe"]["response"]),
                         (200, "model"))
        # the recipe regenerates the same file from the placed model, without the table file
        again, staged = mp.stage_pattern({k: v for k, v in document["recipe"].items() if k != "component"}, model,
                                         self.tmp / "again")
        staged.discard()
        self.assertEqual(again["sha256"], document["modulator_pattern"]["sha256"])
        # a table at another wavelength than the light leaves no assumed response to read the levels through
        table.write_text(json.dumps(self.measured_table(wavelength="633")), encoding="utf-8")
        self.assertEqual(self.place_error(self.project, "SLM", profile=LCOS_PROFILE,
                                          pattern={"kind": "vortex", "params": {"charge": 5}, "response": str(table)},
                                          out=self.tmp / "w" / "project.json"), "PROJECT_REJECTED")

    def test_test_catalog_product_resolves_to_the_profile_model(self):
        catalog = self.tmp / "catalog.json"
        catalog.write_text(json.dumps(mp.test_catalog([LCOS_PROFILE])), encoding="utf-8")
        sku = mp.TEST_PRODUCTS[LCOS_PROFILE]
        out = self.tmp / "sku" / "project.json"
        result = mp.place(self.project, "SLM", sku=sku, catalog_version=mp.TEST_CATALOG_VERSION, catalog=catalog,
                          out=out)
        self.assertEqual((result["device"]["source"], result["ops"]), ("CATALOG", ["add_component"]))
        declared = mp.place(self.project, "SLM", profile=LCOS_PROFILE, out=self.tmp / "declared" / "project.json")
        resolved = mp.device_model(mp.read_project(out), "SLM", catalog)
        own = mp.device_model(mp.read_project(declared["project"]), "SLM")
        self.assertEqual({k: v for k, v in resolved.items() if k != "status"},
                         {k: v for k, v in own.items() if k != "status"})


@requires_engine
class CasePatternsAndAnalyzeTests(unittest.TestCase):
    def test_patterns_regenerate_run_and_analyze(self):
        with TempDir() as tmp:
            code, out, err = invoke(C.main, ["patterns", "slm-vortex-fourier", "--dest", str(tmp / "p")])
            self.assertEqual(code, 0, err)
            entry = out["patterns"][0]
            self.assertEqual((out["status"], entry["result"]), ("WRITTEN", "MATCH"))
            self.assertEqual(hashlib.sha256((tmp / "p" / "slm-vortex.npy").read_bytes()).hexdigest(),
                             entry["expected"])
            run = tmp / "run"
            code, _summary, stderr = C.run_project(SLM_CASE / "project.json", run, None, pattern_dir=tmp / "p")
            self.assertIn(code, (0, 1, 2, 3), stderr)
            code, document, err = invoke(M.main, ["analyze", str(run), "--device", "SLM", "--fourier-lens-mm", "100",
                                                  "--half-extent-mm", "0.15", "--samples", "61"])
            self.assertEqual(code, 0, err)
            summary = document["summary"]
            self.assertEqual((document["status"], summary["output"], summary["focal_plane"]["shape"]),
                             ("COMPLETED", "FOURIER_LENS", "RING"))
            self.assertAlmostEqual(summary["focal_plane"]["ring_diameter_um"], 183.5, delta=183.5 * 0.02)
            self.assertEqual(summary["delivered_power_W"]["state"], "BOUNDED")
            self.assertEqual(summary["delivered_power_W"]["reason"], "REFLECTANCE_NOT_STATED")
            self.assertEqual((summary["model_scope"], summary["focal_plane"]["state"]),
                             ({"state": "IN_MODEL_SCOPE"}, "KNOWN"))
            # a 2 mm lens over +-0.5 mm: beyond the scalar limit; the ring numbers say so next to them
            code, document, err = invoke(M.main, ["analyze", str(run), "--device", "SLM", "--fourier-lens-mm", "2",
                                                  "--half-extent-mm", "0.5", "--samples", "61"])
            self.assertEqual(code, 0, err)
            scope = document["summary"]["model_scope"]
            self.assertEqual((scope["state"], scope["reasons"]), ("OUT_OF_MODEL_SCOPE", ["NA_ABOVE_SCALAR_LIMIT"]))
            self.assertEqual([c["code"] for c in scope["failed_validity"]], ["NA_ABOVE_SCALAR_LIMIT"])
            self.assertEqual((document["summary"]["focal_plane"]["state"], document["summary"]["focal_plane"]["reason"]),
                             ("OUT_OF_MODEL_SCOPE", "NA_ABOVE_SCALAR_LIMIT"))
            code, _document, err = invoke(M.main, ["analyze", str(run), "--device", "LASER"])
            self.assertEqual(code, 4, err)

    def test_patterns_of_a_catalog_product_resolve_with_the_cases_catalog(self):
        """A case whose modulator is a catalog product regenerates its pattern with the model of the catalog the case
        runs with (--catalog), not the kit process's active catalog (here an empty store, which knows no product)."""
        import os

        with TempDir() as tmp:
            catalog = tmp / "catalog.json"
            catalog.write_text(json.dumps(mp.test_catalog([DMD_PROFILE])), encoding="utf-8")
            base = tmp / "base.json"
            base.write_text(mp.project_text(base_project()), encoding="utf-8")
            case = tmp / "case"
            recipe = {"kind": "binary-grating", "params": {"period_px": 8}, "file_name": "dmd-stripes.npy"}
            mp.place(base, "DMD", sku=mp.TEST_PRODUCTS[DMD_PROFILE], catalog_version=mp.TEST_CATALOG_VERSION,
                     catalog=catalog, pattern=recipe, out=case / "project.json")
            (case / "patterns.json").write_text(C.normalized_json({
                "patterns": [{"component": "DMD", **recipe}], "schema": C.PATTERNS_SCHEMA,
                "schema_version": 1}), encoding="utf-8", newline="\n")
            saved = {k: os.environ.get(k) for k in ("OPENSCI_CATALOG_DIR", "OPENSCI_CATALOG_CHECK_INTERVAL")}
            os.environ.update({"OPENSCI_CATALOG_DIR": str(tmp / "empty-store"), "OPENSCI_CATALOG_CHECK_INTERVAL": "0"})
            try:
                with self.assertRaises(C.CaseError) as caught:
                    C.materialize_patterns(case, tmp / "active")
                self.assertEqual(caught.exception.code, "PATTERN_FAILED")
                self.assertIn("MODEL_NOT_RESOLVED", str(caught.exception))
                entries, differences = C.materialize_patterns(case, tmp / "with-catalog", catalog=catalog)
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            self.assertEqual((differences, entries[0]["result"]), ([], "MATCH"))
            self.assertEqual((tmp / "with-catalog" / "dmd-stripes.npy").read_bytes(),
                             (case / "dmd-stripes.npy").read_bytes())

    def test_verify_reports_a_regenerated_pattern_mismatch_before_the_run(self):
        with TempDir() as tmp:
            (tmp / "kit" / "cases").mkdir(parents=True)
            (tmp / "kit" / "pyproject.toml").write_text("", encoding="utf-8")
            case = tmp / "kit" / "cases" / "slm-vortex-fourier"
            shutil.copytree(SLM_CASE, case, ignore=shutil.ignore_patterns("__pycache__"))
            recipe = json.loads((case / "patterns.json").read_text(encoding="utf-8"))
            recipe["patterns"][0]["params"]["charge"] = 4
            (case / "patterns.json").write_text(C.normalized_json(recipe), encoding="utf-8", newline="\n")
            document = C.verify(["slm-vortex-fourier"], out=tmp / "runs", root=tmp / "kit" / "cases")
            entry = document["cases"][0]
            self.assertEqual((document["status"], entry["result"]), ("MISMATCH", "MISMATCH"))
            self.assertEqual([d["field"] for d in entry["differences"]], ["patterns.slm-vortex.npy"])
            self.assertIn("ulp", entry["differences"][0]["reason"])
            self.assertFalse((tmp / "runs" / "slm-vortex-fourier" / "run").exists())


@requires_engine
class MeasuredTableRouteTests(unittest.TestCase):
    def test_a_measured_table_with_a_profile_shows_the_vortex_ring(self):
        """The documented measured-table route, run and analysed: the case's focal ring (183.5 um), not the spot the
        table's levels give when read through the template's LINEAR response."""
        with TempDir() as tmp:
            project = tmp / "base.json"
            project.write_text(mp.project_text(base_project()), encoding="utf-8")
            table = tmp / "measured_table.json"
            table.write_text(json.dumps(PlaceTests.measured_table(None)), encoding="utf-8")
            out = tmp / "project.json"
            code, _document, err = invoke(M.main, [
                "place", str(project), "--instance-id", "SLM", "--profile", LCOS_PROFILE, "--pattern", "vortex",
                "--charge", "5", "--response", str(table), "--wavelength-nm", "532", "--out", str(out)])
            self.assertEqual(code, 0, err)
            run = tmp / "run"
            code, _summary, stderr = C.run_project(out, run, None, pattern_dir=tmp)
            self.assertIn(code, (0, 1, 2, 3), stderr)
            code, document, err = invoke(M.main, ["analyze", str(run), "--device", "SLM", "--fourier-lens-mm", "100",
                                                  "--half-extent-mm", "0.15", "--samples", "61"])
            self.assertEqual(code, 0, err)
            focal = document["summary"]["focal_plane"]
            self.assertEqual(focal["shape"], "RING")
            self.assertAlmostEqual(focal["ring_diameter_um"], 183.5, delta=183.5 * 0.02)
            self.assertLess(focal["centre_to_peak"], 0.01)


@requires_engine
class DmdCaseDocumentedAnalyzeTests(unittest.TestCase):
    def test_documented_order_analysis_runs_on_the_case_run(self):
        """The documented commands run on a run of the case and give its strongest orders (check_orders.py's
        reference: (32, -4) 0.20720, the engine 0.20716). One bound for both axes (``--max-order 40``, 81 x 81 orders)
        is a table of more bins than one evaluation holds: os-optics 0.19.0 refuses it, an Engine that takes such a
        table one lattice period at a time (os-optics#172) gives the same orders."""
        with TempDir() as tmp:
            _entries, differences = C.materialize_patterns(DMD_CASE, tmp / "p")
            self.assertEqual(differences, [])
            run = tmp / "run"
            code, _summary, stderr = C.run_project(DMD_CASE / "project.json", run, None, pattern_dir=tmp / "p")
            self.assertIn(code, (0, 1, 2, 3), stderr)
            for argv in sorted({tuple(argv) for _page, argv in case_analyze_commands()}):
                self.assertEqual(argv[:2], ("analyze", "run"))
                with self.subTest(command=" ".join(argv)):
                    code, document, err = invoke(M.main, ["analyze", str(run), *argv[2:]])
                    self.assertEqual((code, document["status"]), (0, "COMPLETED"), err)
                    summary = document["summary"]
                    self.assertEqual((summary["output"], summary["model_scope"]),
                                     ("ORDERS", {"state": "IN_MODEL_SCOPE"}))
                    orders = {(o["p"], o["q"]): o["relative_power"] for o in summary["orders"]}
                    self.assertEqual((summary["orders"][0]["p"], summary["orders"][0]["q"]), (32, -4))
                    self.assertAlmostEqual(orders[(32, -4)], 0.20716, delta=5e-5)
                    self.assertAlmostEqual(orders[(33, -4)], 0.08998, delta=5e-5)
            code, document, err = invoke(M.main, ["analyze", str(run), "--device", "DMD", "--orders", "8,1",
                                                  "--max-order", "40"])
            from os_optics.results import modulator_field as engine_field
            if not hasattr(engine_field, "ORDER_TABLE_MAX_POINTS"):  # one evaluation per table
                self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "MODULATOR_FIELD_GRID_TOO_LARGE"))
            else:
                self.assertEqual((code, document["status"]), (0, "COMPLETED"), err)
                strongest = document["summary"]["orders"][0]
                self.assertEqual((strongest["p"], strongest["q"]), (32, -4))
                self.assertAlmostEqual(strongest["relative_power"], 0.20716, delta=5e-5)


if __name__ == "__main__":
    unittest.main()
