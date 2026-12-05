"""How the outline checks of ``cad import`` combine: one statement per fact, distinct facts stated apart.

A cylindrical lens's outline is measured from its silhouette (``optics._outline``): a rectangle with cut corners or a
round rim slightly off its axis is modelled as the centred outline holding it, with a note (``OUTLINE_APPROXIMATED``,
``OUTLINE_NOT_CENTRED``). The grid of lines along the axis (``optics._outline_gap``) measures the outline's area the
part leaves uncovered. Where the two describe the same area (outside the part's convex silhouette) the note carries the
measured share and no ``OUTLINE_PAST_PART`` repeats it; a gap inside the silhouette (a notch) is another fact, warned
``OUTLINE_PAST_PART``; the refusal over ``OUTLINE_GAP_LIMIT`` counts the whole gap. ``SURFACE_PAST_FACE`` is stated
only where the part is present and another face bounds it. Both checks take the same corners as protective bevels
(``OUTLINE_CORNER``), so a small lens with bevels in its corners is kept by both.

* ``CornerRuleTests`` (no OCP): ``_corner_cut`` on synthetic hulls;
* ``CombinedOutlineTests``: parts built with Open CASCADE (``OCP``) in the element frame, written as STEP and imported
  by the real command.
"""

from __future__ import annotations

import json
import math
import unittest

from os_optics_kit import cad_tool
from os_optics_kit.cad import optics
from tests.test_cad_import_bindings import material, requires_ocp, write_json, write_step
from tests.workflow_fixtures import TempDir, invoke, requires_engine

RECT_HALF = (7.0, 5.0)  # the 14 x 10 plano-convex cylindrical lens of tests.test_cad_cylindrical_rim (RECT)
ROUND_RIM = 8.0  # its round rim (ROUND)


def box_ring(hx, hy, cut=0.0):
    """A rectangle's corners (counter-clockwise), each corner cut at 45 degrees ``cut`` mm along both sides."""
    if not cut:
        return [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)]
    return [(-hx + cut, -hy), (hx - cut, -hy), (hx, -hy + cut), (hx, hy - cut), (hx - cut, hy), (-hx + cut, hy),
            (-hx, hy - cut), (-hx, -hy + cut)]


class CornerRuleTests(unittest.TestCase):
    def box(self, ring):
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        return min(xs), max(xs), min(ys), max(ys)

    def test_cuts_within_the_corner_squares_are_corners(self):
        # corner squares of side OUTLINE_CORNER x the smaller half width: 0.5 mm for a 4 x 4 lens, 1.25 for 14 x 10
        for hx, hy, cut in ((2.0, 2.0, 0.5), (7.0, 5.0, 0.4), (7.0, 5.0, 1.2)):
            ring = box_ring(hx, hy, cut)
            with self.subTest(hx=hx, hy=hy, cut=cut):
                self.assertTrue(optics._corner_cut(ring, self.box(ring), 1e-6))

    def test_larger_cuts_and_other_polygons_are_not(self):
        hexagon = [(8 * math.cos(k * math.pi / 3), 8 * math.sin(k * math.pi / 3)) for k in range(6)]
        circle = [(8 * math.cos(k * math.pi / 36), 8 * math.sin(k * math.pi / 36)) for k in range(72)]
        for name, ring in (("octagon", box_ring(7.0, 5.0, 2.5)), ("cut 1.3 > 1.25", box_ring(7.0, 5.0, 1.3)),
                           ("cut 0.6 > 0.5", box_ring(2.0, 2.0, 0.6)), ("hexagon", hexagon), ("circle", circle)):
            with self.subTest(ring=name):
                self.assertFalse(optics._corner_cut(ring, self.box(ring), 1e-6))

    def test_a_plain_rectangle_is_its_box(self):
        ring = box_ring(7.0, 5.0)
        self.assertTrue(optics._corner_cut(ring, self.box(ring), 1e-6))


@requires_ocp
@requires_engine
class CombinedOutlineTests(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(TempDir())
        self.glass = write_json(self.dir / "crown.json", material("CROWN", 1.5168))

    def run_import(self, name, shape):
        step = write_step(self.dir / f"{name}.step", [shape])
        out = self.dir / f"{name}.json"
        code, summary, stderr = invoke(cad_tool.main, ["import", str(step), "--material", str(self.glass),
                                                       "--no-probe", "--out", str(out)])
        if code != 0:
            return code, json.loads(stderr)["error"], None
        [element] = json.loads(out.with_name(f"{name}.cad-report.json").read_text())["elements"]
        return code, element, json.loads(out.read_text())["optical_models"][0]["model"]

    def outline_warnings(self, element):
        return [w for w in element["warnings"] if w["code"].startswith("OUTLINE_") or w["code"] == "SURFACE_PAST_FACE"]

    def test_rounded_corners_are_stated_once_with_their_share(self):
        from tests.test_cad_cylindrical_rim import rect_lens

        code, element, model = self.run_import("rounded", rect_lens(corner=0.5))
        self.assertEqual(code, 0, element)
        [note] = self.outline_warnings(element)
        self.assertEqual(note["code"], "OUTLINE_APPROXIMATED")
        self.assertIn("0.207107 mm past it", note["message"])  # 0.5 (sqrt 2 - 1): the corner's distance from the glass
        # four corners of (1 - pi / 4) 0.5^2 = 0.0537 mm^2 each, of 140 mm^2: 0.153 %; the grid resolves it to a cell
        self.assertAlmostEqual(note["share"], 4 * (1 - math.pi / 4) * 0.25 / 140, delta=0.001)
        self.assertEqual(note["share_counted"], 0.0)  # all in the corners
        self.assertEqual(model["edge_half_widths_mm"], ["7", "5"])

    def test_a_notch_inside_the_silhouette_is_a_second_fact(self):
        from tests.test_cad_cylindrical_rim import rect_lens
        from tests.test_cad_toroid import box, cut

        # a 1.2 x 0.6 mm notch in the middle of the +Y side: inside the convex silhouette, so not the corners' note
        code, element, model = self.run_import(
            "notched", cut(rect_lens(corner=0.5), box((-0.6, RECT_HALF[1] - 0.6, -2.0), (0.6, RECT_HALF[1] + 1.0, 8.0))))
        self.assertEqual(code, 0, element)
        by_code = {w["code"]: w for w in self.outline_warnings(element)}
        self.assertEqual(set(by_code), {"OUTLINE_APPROXIMATED", "OUTLINE_PAST_PART"}, element["warnings"])
        self.assertAlmostEqual(by_code["OUTLINE_PAST_PART"]["share"], 1.2 * 0.6 / 140, delta=0.002)
        self.assertGreater(by_code["OUTLINE_PAST_PART"]["share_counted"], 0.0)  # inside the faces, away from corners
        self.assertAlmostEqual(by_code["OUTLINE_APPROXIMATED"]["share"], 4 * (1 - math.pi / 4) * 0.25 / 140,
                               delta=0.001)
        self.assertEqual(model["edge_half_widths_mm"], ["7", "5"])

    def test_a_slightly_decentred_round_rim_is_stated_once(self):
        from tests.test_cad_cylindrical_rim import decentred_lens

        code, element, model = self.run_import("decentred", decentred_lens(0.04))
        self.assertEqual(code, 0, element)
        [note] = self.outline_warnings(element)
        self.assertEqual(note["code"], "OUTLINE_NOT_CENTRED")
        # the crescent between the centred circle (8.04) and the rim (8): 1 - 8^2 / 8.04^2 = 0.99 %
        self.assertAlmostEqual(note["share"], 1 - ROUND_RIM ** 2 / 8.04 ** 2, delta=0.005)
        self.assertGreaterEqual(float(model["edge_radius_mm"]), ROUND_RIM + 0.04 - 1e-6)

    def test_a_decentred_rim_past_the_gap_limit_is_refused(self):
        """0.07 mm off an 8 mm rim is within EDGE_DECENTRE_LIMIT (1 % of the reach) but its crescent leaves about 2 %
        of the centred circle uncovered: the stricter area rule refuses it."""
        from tests.test_cad_cylindrical_rim import decentred_lens

        code, error, _ = self.run_import("decentred-more", decentred_lens(0.07))
        self.assertEqual(code, 4)
        [body] = error["bodies"]
        self.assertEqual(body["code"], "OPTIC_NOT_RECOGNIZED")
        self.assertIn("reaches past body B1", body["message"])

    def test_a_round_spline_rim_stays_unwarned(self):
        from tests.test_cad_cylindrical_rim import round_lens

        code, element, model = self.run_import("round", round_lens())
        self.assertEqual(code, 0, element)
        self.assertEqual(self.outline_warnings(element), [])
        self.assertAlmostEqual(float(model["edge_radius_mm"]), ROUND_RIM, delta=2e-3)


if __name__ == "__main__":
    unittest.main()
