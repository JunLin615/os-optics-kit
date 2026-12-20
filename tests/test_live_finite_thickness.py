"""A real finite-thickness prescription keeps its thickness from ``live run`` through the scene, the metrics and the
manufacturing export, and an ideal thin lens is never given one.

A synthetic N-BK7 biconvex singlet (R1 = 50 mm, R2 = -50 mm) is built at two centre thicknesses (2 mm and 20 mm).
Each is observed at its thick-lens back focal plane and at the thin-lens focus. The thick-lens plane must hold the
sharp spot, the scene must carry the surfaces at their real vertices and the manufacturing export must state the real
centre thickness. A thin-lens default anywhere on that path would move the best focus to the thin-lens plane (the
20 mm lens's thick and thin foci are about 7 mm apart) or drop the thickness. An ideal thin lens case stays a model
without a glass body: the CAD reader refuses it rather than inventing a thickness. Needs the Engine."""

from __future__ import annotations

import copy
import io
import json
import math
import unittest

from os_optics_kit import export_tool
from os_optics_kit.cad.lens_source import read_selection
from os_optics_kit.live import capture, registry
from tests.workflow_fixtures import ROOT, TempDir, invoke, requires_engine

WAVELENGTH_NM = 587.5618
R1, R2 = 50.0, -50.0
#: Sellmeier coefficients of SCHOTT N-BK7 (the Kit's built-in model material)
_B = (1.03961212, 0.231792344, 1.01046945)
_C = (0.00600069867, 0.0200179144, 103.560653)


def _index() -> float:
    lam2 = (WAVELENGTH_NM / 1000.0) ** 2
    return math.sqrt(1.0 + sum(b * lam2 / (lam2 - c) for b, c in zip(_B, _C)))


def _foci(t: float) -> tuple[float, float]:
    """(z of the thick-lens back focus, z of the thin-lens focus) for centre thickness ``t``; the lens front vertex
    is at z = 0, the thin lens sits at its middle."""

    n = _index()
    power = (n - 1.0) * (1.0 / R1 - 1.0 / R2 + (n - 1.0) * t / (n * R1 * R2))
    f = 1.0 / power
    bfl = f * (1.0 - (n - 1.0) * t / (n * R1))
    f_thin = 1.0 / ((n - 1.0) * (1.0 / R1 - 1.0 / R2))
    return t + bfl, t / 2.0 + f_thin


def _singlet(t: float, planes: list[tuple[str, float]]) -> dict:
    """The singlet Project, on the z axis, from the achromatic-imaging case (its doublet replaced)."""

    p = copy.deepcopy(json.loads((ROOT / "cases" / "achromatic-imaging" / "project.json").read_text("utf-8")))
    p["model_materials"] = [m for m in p["model_materials"] if m["material_id"] == "N-BK7"]
    om = p["optical_models"][0]
    om["model_id"] = "singlet"
    om["display_name"] = f"N-BK7 biconvex singlet, {t:g} mm thick"
    om["design_geometry"]["z_max_mm"] = f"{t:g}"
    model = om["model"]
    model["media"] = ["N-BK7"]
    model["approximations"] = [a for a in model["approximations"] if a != "CEMENT_LAYER_NOT_MODELLED"]
    model["surfaces"] = [
        {"clear_radius_mm": "5", "radius_mm": f"{R1:g}", "status": "DERIVED", "surface_id": "S1",
         "traced": "TRANSMITTED", "vertex_z_mm": "0"},
        {"clear_radius_mm": "5", "radius_mm": f"{R2:g}", "status": "DERIVED", "surface_id": "S2",
         "traced": "TRANSMITTED", "vertex_z_mm": f"{t:g}"}]
    lens = p["components"][1]
    lens["optical_model_id"] = "singlet"
    lens["custom_part"] = {"custom_part_key": "singlet", "description": "synthetic finite-thickness singlet"}
    src = p["components"][0]["source_model"]
    src.pop("spectral_lines", None)
    src.update(wavelength_nm=WAVELENGTH_NM, power_w=0.001, waist_radius_mm=0.5)
    on_axis = [1.0, 0.0, 0.0, 0.0]
    for c in p["components"]:
        c["nominal_pose"] = {"position_mm": [0.0, 0.0, c["nominal_pose"]["position_mm"][0]], "quaternion_wxyz": on_axis}
    template = p["observations"][0]
    p["observations"] = []
    for oid, z in planes:
        o = copy.deepcopy(template)
        o["observation_id"] = oid
        o["pose"] = {"position_mm": [0.0, 0.0, round(z, 6)], "quaternion_wxyz": on_axis}
        o["absorbing"] = False
        p["observations"].append(o)
    p["targets"] = [{"maximum": 1.0, "metric": "spot_rms_mm", "observation_id": oid, "parameters": [],
                     "target_id": f"spot_{oid}", "unit": "mm", "wavelength_nm": WAVELENGTH_NM} for oid, _ in planes]
    return p


@requires_engine
class FiniteThicknessTests(unittest.TestCase):

    def test_thickness_reaches_scene_metrics_and_export(self) -> None:
        with TempDir() as tmp:
            channel = tmp / "channel"
            spots = {}
            for t in (2.0, 20.0):
                thick, thin = _foci(t)
                project = tmp / f"singlet-{t:g}.json"
                project.write_text(json.dumps(_singlet(t, [("thick", thick), ("thin", thin)])), "utf-8")
                out, err = io.StringIO(), io.StringIO()
                code = capture.run_stream(project, tmp / f"run-{t:g}", channel=channel, case=f"singlet-{t:g}",
                                          session="conversation-t", stdout=out, stderr=err)
                self.assertEqual(code, 0, err.getvalue())
                summary = json.loads(out.getvalue())
                spot = {x["target_id"]: x["value"] for x in summary["targets"]}
                spots[t] = spot
                with self.subTest(t=t, check="metrics"):
                    # The ray-traced best focus is the thick-lens one; the thin-lens plane is visibly out of focus.
                    self.assertLess(spot["spot_thick"], 1e-3)
                    self.assertLess(spot["spot_thick"], 0.1 * spot["spot_thin"])
                with self.subTest(t=t, check="scene"):
                    scene = json.loads((tmp / f"run-{t:g}" / "optical_scene.json").read_text("utf-8"))
                    vertices = [s.get("vertex_z_mm") for e in scene.get("elements", [])
                                for s in ((e.get("geometry") or {}).get("surfaces") or [])]
                    self.assertEqual([float(v) for v in vertices], [0.0, t])
                with self.subTest(t=t, check="attribution"):
                    attempt = registry.read_attempt(channel, f"singlet-{t:g}", 1)
                    self.assertEqual(attempt["session"], "conversation-t")
                with self.subTest(t=t, check="manufacturing"):
                    single = tmp / f"mfg-{t:g}.json"
                    single.write_text(json.dumps(_singlet(t, [("image", thick)])), "utf-8")
                    code, doc, err_text = invoke(export_tool.main, ["manufacturing", str(single),
                                                                    "--out", str(tmp / f"mfg-{t:g}")])
                    self.assertEqual(code, 0, err_text)
                    self.assertEqual(doc["elements"], 1)
                    sheet = json.loads((tmp / f"mfg-{t:g}" / "manufacturing.json").read_text("utf-8"))
                    centre = sheet["elements"][0]["centre_thickness"]
                    self.assertEqual(float(centre["value"]), t)
                    self.assertEqual(centre["unit"], "mm")
                    self.assertGreater(float(sheet["elements"][0]["edge_thickness"]["value"]), 0.0)
                with self.subTest(t=t, check="cad"):
                    selection = read_selection(single, [], all_lenses=True)
                    self.assertEqual(list(selection.problems), [])
                    self.assertAlmostEqual(selection.parts[0].thickness_at(0.0, 0.0), t)
            # The thin-lens plane drifts away from focus as the lens thickens; the thick-lens plane stays sharp.
            self.assertGreater(spots[20.0]["spot_thin"], 5 * spots[2.0]["spot_thin"])

    def test_ideal_thin_lens_gets_no_invented_body(self) -> None:
        selection = read_selection(ROOT / "cases" / "ideal-lens-focus" / "project.json", [], all_lenses=True)
        self.assertEqual(list(selection.parts), [])
        self.assertEqual([p.code for p in selection.problems], ["THIN_LENS_HAS_NO_BODY"])


if __name__ == "__main__":
    unittest.main()
