"""A chamfered lens seated in its mount: the model's glass stays within the lens's rim planes.

When no optical face of a lens reaches its edge (a chamfer on each side), one surface is continued to the edge and the
other is held flat beyond its own edge. A surface that curves away from the glass (a concave back face) would, continued,
put model glass past the rim plane the mount seats on: a collision of the model, not of the CAD parts. The surface
continued is one that stays within the rim planes; when none does the report states how far past its rim the model
reaches. A real CAD clash (a bore smaller than the lens) is still refused.

Synthetic elements use the fakes of ``test_cad_optics``; the mounted parts are built with Open CASCADE (``OCP``) and
written as STEP files in a temporary directory.
"""

from __future__ import annotations

import json
import math
import unittest

from tests.test_cad_import import GLASS, SOURCE_W, cad, facet_bodies, plane_power, run
from tests.test_cad_import_bindings import HAVE_OCP, _revolved, sag, write_json, write_step
from tests.test_cad_optics import build, lens, surfaces
from tests.workflow_fixtures import TempDir, requires_engine

requires_ocp = unittest.skipUnless(HAVE_OCP, "the CAD backend (OCP) is not installed")

# A positive meniscus as in a vendor mounted lens: S1 convex (R +100), S2 concave (R +43.14, curving away from the
# glass toward +Z), centre thickness 3, edge radius 12.7, a 45 degree chamfer at each rim (0.21 mm wide at S1, 0.2 mm at
# S2: S2 is the larger face, the one continued before the fix).
R1, R2, CT, RIM = 100.0, 43.14, 3.0, 12.7
FACE1, FACE2 = RIM - 0.21, RIM - 0.2


def chamfered(r1, r2, ct=CT, face1=FACE1, face2=FACE2):
    """A round singlet (S1 vertex at z = 0) with a 45 degree chamfer from each face's rim to the edge radius ``RIM``."""
    z1, z2 = sag(r1, face1), ct + sag(r2, face2)
    c1, c2 = math.copysign(RIM - face1, z2 - z1), math.copysign(RIM - face2, z2 - z1)
    return _revolved([("arc", (0, 0, 0), (face1 / 2, 0, sag(r1, face1 / 2)), (face1, 0, z1)),
                      ("line", (face1, 0, z1), (RIM, 0, z1 + c1)), ("line", (RIM, 0, z1 + c1), (RIM, 0, z2 - c2)),
                      ("line", (RIM, 0, z2 - c2), (face2, 0, z2)),
                      ("arc", (face2, 0, z2), (face2 / 2, 0, ct + sag(r2, face2 / 2)), (0, 0, ct)),
                      ("line", (0, 0, ct), (0, 0, 0))])


def mount(bore, seat_z, bottom=-4.0):
    """A barrel of inner radius ``bore`` around the lens and a shoulder (inner radius 11.5) whose face is the plane
    ``seat_z`` of S2's rim: the lens touches the shoulder only on that rim."""
    top = seat_z + 2.0
    return _revolved([("line", (bore, 0, bottom), (16.0, 0, bottom)), ("line", (16.0, 0, bottom), (16.0, 0, top)),
                      ("line", (16.0, 0, top), (11.5, 0, top)), ("line", (11.5, 0, top), (11.5, 0, seat_z)),
                      ("line", (11.5, 0, seat_z), (bore, 0, seat_z)), ("line", (bore, 0, seat_z), (bore, 0, bottom))])


def seated(bore=RIM + 0.1, r1=R1, r2=R2):
    return [chamfered(r1, r2), mount(bore, CT + sag(r2, FACE2))]


class ContinuedSurfaceTests(unittest.TestCase):
    def test_the_surface_curving_into_the_glass_is_continued(self):
        element = build([lens("B1", R1, R2, CT, RIM, front_extent=FACE1, back_extent=FACE2)])
        rows = surfaces(element)
        self.assertEqual(element.optical_model["model"]["edge_radius_mm"], "12.7")
        self.assertNotIn("edge_radius_mm", rows[0])  # S1 reaches the edge, inside the glass
        self.assertEqual(rows[1]["edge_radius_mm"], rows[1]["clear_radius_mm"])  # S2 flat beyond its rim
        self.assertNotIn("EDGE_PAST_RIM", [w["code"] for w in element.warnings])

    def test_the_largest_surface_is_kept_when_both_stay_in_the_glass(self):
        element = build([lens("B1", 60.0, -60.0, 6.0, 12.7, front_extent=11.0, back_extent=12.0)])
        rows = surfaces(element)
        self.assertEqual(rows[0]["edge_radius_mm"], "11")
        self.assertNotIn("edge_radius_mm", rows[1])
        self.assertEqual(element.warnings, [])

    def test_a_continuation_past_both_rims_is_stated(self):
        # biconcave: each face curves away from the glass; the glass is not shrunk, the excess is reported
        element = build([lens("B1", -60.0, 60.0, 3.0, 12.7, front_extent=12.0, back_extent=12.5)])
        rows = surfaces(element)
        self.assertEqual(element.optical_model["model"]["edge_radius_mm"], "12.7")
        self.assertNotIn("edge_radius_mm", rows[1])
        [warning] = [w for w in element.warnings if w["code"] == "EDGE_PAST_RIM"]
        self.assertIn(f"{sag(60.0, 12.7) - sag(60.0, 12.5):.6g} mm past", warning["message"])


@requires_ocp
@requires_engine
class SeatedLensTests(unittest.TestCase):
    def setUp(self):
        if not facet_bodies():
            self.skipTest("the installed os-optics checks mechanics as a box, not as facets")
        self.tmp = self.enterContext(TempDir())
        self.glass = write_json(self.tmp / "glass.json", GLASS)

    def test_a_lens_seated_on_its_rim_imports_and_transmits(self):
        step = write_step(self.tmp / "seated.step", seated())
        code, out, err = cad("import", step, "--material", self.glass, "--out", self.tmp / "p.json")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["status"], "IMPORTED")
        project = json.loads((self.tmp / "p.json").read_text("utf-8"))
        lens_model = next(m for m in project["optical_models"] if m["model"]["model_kind"] == "SURFACE_SEQUENCE")
        s1, s2 = lens_model["model"]["surfaces"]
        self.assertNotIn("edge_radius_mm", s1)
        self.assertAlmostEqual(float(s2["edge_radius_mm"]), FACE2, places=6)
        summary = run(self.tmp / "p.json", self.tmp / "run")
        self.assertGreater(plane_power(summary), 0.5 * SOURCE_W)

    def test_a_bore_smaller_than_the_lens_is_still_refused(self):
        step = write_step(self.tmp / "clash.step", seated(bore=RIM - 0.1))
        code, out, err = cad("import", step, "--material", self.glass, "--out", self.tmp / "p.json")
        self.assertEqual(code, 4, out)
        error = json.loads(err)["error"]
        self.assertEqual(error["code"], "PROJECT_REJECTED")
        self.assertIn("OPTICAL_BODIES_OVERLAP", [p["code"] for p in error["problems"]])
        self.assertFalse((self.tmp / "p.json").exists())
        self.assertNotIn("model_past_rim", error)  # the CAD parts themselves overlap

    def test_an_overlap_of_a_model_past_its_rim_says_so(self):
        # biconcave: each face curves away from the glass, so the continued S2 reaches ~0.09 mm past the seat
        step = write_step(self.tmp / "biconcave.step", seated(r1=-30.0, r2=30.0))
        code, out, err = cad("import", step, "--material", self.glass, "--out", self.tmp / "p.json")
        self.assertEqual(code, 4, out)
        error = json.loads(err)["error"]
        self.assertEqual(error["code"], "PROJECT_REJECTED")
        self.assertEqual(error["model_past_rim"], ["biconcave_B1"])
        self.assertIn("may be the model's and not the CAD parts'", error["message"])
        self.assertIn("import-prescription", error["message"])
        self.assertFalse((self.tmp / "p.json").exists())


if __name__ == "__main__":
    unittest.main()
