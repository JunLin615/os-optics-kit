"""Certified glass thickness of the DFX checker (``dfx.thickness`` and the ``edge_thickness_mm`` /
``min_thickness_mm`` rows of ``dfx.dfm``): a thin spot narrower than any sampling interval, two-variable parts
(cylindrical surfaces, rectangular outlines) against a dense brute force, a bound (not a value) when the budget runs
out, and profiles not defined over the outline. Pure Python: no Engine."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
import json
import math
import random
import unittest
from unittest.mock import patch

from os_optics_kit.cad import lens_model as lm
from os_optics_kit.dfx import dfm, evaluate
from os_optics_kit.dfx import requirements as rq
from os_optics_kit.dfx import surface_metrics as sm
from os_optics_kit.dfx import thickness as th
from os_optics_kit.dfx.model import BOUNDED, EXACT, OUT_OF_MODEL_SCOPE, Measurement
from tests.workflow_fixtures import HAS_NUMPY, requires_numpy

if HAS_NUMPY:  # the dense brute forces of the two-variable parts (the CI Engine jobs install it)
    import numpy as np


def round_outline(radius: str) -> lm.Outline:
    return lm.Outline(lm.CIRCLE, (float(radius), float(radius)), (radius, radius))


def rect_outline(hx: str, hy: str) -> lm.Outline:
    return lm.Outline(lm.RECTANGLE, (float(hx), float(hy)), (hx, hy))


def surface(surface_id: str, role: str, z: float, radius: str | None = None, *, conic: str | None = None,
            coefficients: tuple[str, ...] = (), cylinder: str | None = None, linear: str | None = None,
            edge: lm.Outline | None = None) -> lm.LensSurface:
    return lm.LensSurface(surface_id, role, z, radius_text=radius, conic_text=conic, coefficients_text=coefficients,
                          linear_text=linear, cylinder_axis=cylinder, edge=edge)


def part(front: lm.LensSurface, back: lm.LensSurface, outline: lm.Outline, ct: str) -> lm.LensPart:
    return lm.LensPart("P1", lm.PartSource("P1", None, "DECLARED"), lm.Material("N-BK7"), outline, front, back, ct)


def rows(p: lm.LensPart) -> dict[str, object]:
    return {m.metric_id: m for m in dfm.measure([p], []) if m.metric_id in ("edge_thickness_mm", "min_thickness_mm")}


# an independent NumPy thickness ---------------------------------------------------------------------------------

def _sag(s: lm.LensSurface, rho: np.ndarray) -> np.ndarray:
    c = 0.0 if s.radius_text is None else 1.0 / float(s.radius_text)
    k = 0.0 if s.conic_text is None else float(s.conic_text)
    u = rho * rho
    z = c * u / (1.0 + np.sqrt(np.maximum(1.0 - (1.0 + k) * c * c * u, 0.0)))
    power = u * u
    for a in s.coefficients_text:
        z = z + float(a) * power
        power = power * u
    if s.linear_text is not None:
        z = z + float(s.linear_text) * np.abs(rho)
    return z


def _rho(s: lm.LensSurface, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    if s.edge is not None:
        e = s.edge.half_widths[0]
        r = np.hypot(x, y)
        scale = np.where(r > e, e / np.where(r == 0.0, 1.0, r), 1.0)
        x, y = x * scale, y * scale
    if s.cylinder_axis == "X":
        return np.abs(y)
    if s.cylinder_axis == "Y":
        return np.abs(x)
    return np.hypot(x, y)


def brute(p: lm.LensPart, x: np.ndarray, y: np.ndarray) -> float:
    back = p.back.vertex_z_mm + _sag(p.back, _rho(p.back, x, y))
    front = p.front.vertex_z_mm + _sag(p.front, _rho(p.front, x, y))
    return float((back - front).min())


def brute_region(p: lm.LensPart, n: int = 1201) -> float:
    hx, hy = p.outline.half_widths
    if p.outline.shape == lm.CIRCLE:
        rho, angle = np.meshgrid(np.linspace(0.0, hx, n), np.linspace(0.0, math.pi / 2, n))
        return brute(p, rho * np.cos(angle), rho * np.sin(angle))
    x, y = np.meshgrid(np.linspace(0.0, hx, n), np.linspace(0.0, hy, n))
    return brute(p, x, y)


def brute_outline(p: lm.LensPart, n: int = 200001) -> float:
    hx, hy = p.outline.half_widths
    if p.outline.shape == lm.CIRCLE:
        angle = np.linspace(0.0, math.pi / 2, n)
        return brute(p, hx * np.cos(angle), hx * np.sin(angle))
    s = np.linspace(0.0, 1.0, n)
    return min(brute(p, np.full_like(s, hx), hy * s), brute(p, hx * s, np.full_like(s, hy)))


def contains(test: unittest.TestCase, found: th.Minimum, dense: float) -> None:
    """The certified bound is at or below a dense brute force; a tight value is at or below it too (it is the
    minimum to rounding level, the brute force only samples it)."""

    eps = 1e-11 * max(1.0, abs(dense))
    test.assertLessEqual(found.bound, dense + eps)
    test.assertLessEqual(found.bound, found.value)
    if found.tight:
        test.assertLessEqual(found.value, dense + eps)


# -----------------------------------------------------------------------------------------------------------------

class NarrowThinSpotTests(unittest.TestCase):
    """The thinnest glass in a dip 0.02 mm from the rim: a parabolic front (R 50, k -1) and a flat back with
    A4 = 0.01 / (2 * 19.99^2), Ø40, CT 6, so t(r) = 6 - r^2 / 100 + A4 r^4 is smallest at r = 19.99, 2 nm thinner than
    at the rim. The sampled search sees only the rim (the dip lies inside the last sampling interval). In closed form
    the minimum is t(19.99) = 6 - 19.99^2 / 200."""

    A4 = 0.01 / (2 * 19.99 ** 2)
    TRUE_MINIMUM = 6.0 - 19.99 ** 2 / 200

    def dip_part(self) -> lm.LensPart:
        front = surface("S1", lm.FRONT, 0.0, "50", conic="-1")
        back = surface("S2", lm.BACK, 6.0, coefficients=(repr(self.A4),))
        return part(front, back, round_outline("20"), "6")

    def test_the_dip_is_found_and_certified(self):
        p = self.dip_part()
        dense = self.TRUE_MINIMUM
        rim = 6.0 - 4.0 + self.A4 * 20.0 ** 4
        self.assertLess(dense, rim - 1.9e-6)
        # the sampled seed alone misses it: its smallest value is the rim's
        seed = th._seed_1d(lambda x: float(th._Thickness(p).radial_piece(math.inf)(x)), 0.0, 20.0)
        self.assertAlmostEqual(seed[0], rim, places=12)

        found = th.minimum(p)
        contains(self, found, dense)
        self.assertTrue(found.tight)
        self.assertAlmostEqual(found.value, dense, places=11)
        self.assertEqual(found.region, sm.INTERIOR)
        self.assertAlmostEqual(found.r_mm or 0.0, 19.99, places=4)  # a flat minimum: located to ~sqrt(tolerance)

        minimum = rows(p)["min_thickness_mm"]
        self.assertEqual(minimum.state, EXACT)
        self.assertEqual(minimum.location["region"], sm.INTERIOR)
        # a minimum-thickness limit between the true minimum and the rim value is not met
        limit = Fraction((dense + rim) / 2)
        self.assertFalse(evaluate.compare(">=", *minimum.bounds(), limit))
        self.assertTrue(evaluate.compare(">=", *minimum.bounds(), Fraction(dense - 1e-9)))

    def test_a_starved_budget_gives_a_bound_that_decides_nothing_inside(self):
        p = self.dip_part()
        original = th.minimum

        def starved(q, **kwargs):
            return original(q, **{**kwargs, "budget": 2})

        with patch.object(th, "minimum", starved):
            minimum = rows(p)["min_thickness_mm"]
        self.assertEqual((minimum.state, minimum.reason), (BOUNDED, sm.NOT_TIGHT))
        assert minimum.lower is not None and minimum.upper is not None
        dense = self.TRUE_MINIMUM
        self.assertLessEqual(Fraction(minimum.lower), Fraction(dense))
        self.assertLessEqual(Fraction(dense) - Fraction(1e-11), Fraction(minimum.upper))
        inside = (Fraction(minimum.lower) + Fraction(minimum.upper)) / 2
        self.assertIsNone(evaluate.compare(">=", minimum.lower, minimum.upper, inside))
        self.assertTrue(evaluate.compare(">=", minimum.lower, minimum.upper, Fraction(minimum.lower) - 1))
        self.assertEqual(rows(p)["min_thickness_mm"].state, EXACT)  # the default budget suffices


@requires_numpy
class TwoVariableTests(unittest.TestCase):
    """Parts whose thickness depends on x and y separately: certified minima contain a dense brute force."""

    def parts(self) -> dict[str, lm.LensPart]:
        cylinder = surface("S1", lm.FRONT, 0.0, "30", cylinder="X", coefficients=("1e-5",))
        asphere = surface("S2", lm.BACK, 3.0, "-80", conic="-0.5", coefficients=("-2e-5", "1e-8"))
        return {
            "round": part(cylinder, asphere, round_outline("8"), "3"),
            "rectangle": part(cylinder, asphere, rect_outline("9", "6"), "3"),
            "crossed": part(surface("S1", lm.FRONT, 0.0, "-40", cylinder="Y"),
                            surface("S2", lm.BACK, 2.0, "25", cylinder="X"), rect_outline("7", "5"), "2"),
            "own edge": part(surface("S1", lm.FRONT, 0.0, "20", cylinder="Y", edge=round_outline("6")),
                             surface("S2", lm.BACK, 4.0, "-60"), round_outline("8"), "4"),
            "vertex": part(surface("S1", lm.FRONT, 0.0, "-20.8", conic="-2.85"),
                           surface("S2", lm.BACK, 5.0, "-44.77", conic="-1.4", cylinder="X"),
                           round_outline("11"), "5"),
        }

    def test_minima_contain_a_dense_brute_force(self):
        for name, p in self.parts().items():
            with self.subTest(name):
                self.assertFalse(th.radial(p))
                found = th.minimum(p)
                contains(self, found, brute_region(p))
                self.assertTrue(found.tight)
                self.assertAlmostEqual(p.thickness_at(found.x_mm, found.y_mm), found.value, places=12)
                edge = th.edge(p)
                contains(self, edge, brute_outline(p))
                self.assertTrue(edge.tight)
                self.assertEqual(edge.region, sm.RIM)
                self.assertTrue(p.outline.contains(edge.x_mm, edge.y_mm, 1e-9))
                self.assertFalse(p.outline.contains(edge.x_mm, edge.y_mm, -1e-9))

    def test_the_vertex_is_found_exactly(self):
        found = th.minimum(self.parts()["vertex"])
        self.assertEqual((found.value, found.region, found.tight), (5.0, sm.VERTEX, True))

    def test_a_plano_concave_cylinder_is_thinnest_along_its_axis(self):
        p = part(surface("S1", lm.FRONT, 0.0, "-25", cylinder="X"), surface("S2", lm.BACK, 2.0),
                 rect_outline("10", "8"), "2")
        self.assertEqual(th.single_axis(p), "X")
        keys = rows(p)
        minimum, edge = keys["min_thickness_mm"], keys["edge_thickness_mm"]
        self.assertEqual((minimum.state, minimum.value), (EXACT, Decimal("2")))
        self.assertEqual(minimum.location, {"x_mm": "0", "y_mm": "0", "region": sm.VERTEX})
        self.assertEqual(edge.state, EXACT)
        self.assertEqual(edge.location, {"x_mm": "10", "y_mm": "0", "region": sm.RIM})

    def test_random_parts_contain_a_dense_brute_force(self):
        rng = random.Random(81)
        for i in range(16):
            radius = rng.uniform(5.0, 20.0)
            outline = (round_outline(f"{radius:.4g}") if i % 2 else
                       rect_outline(f"{radius * 0.8:.4g}", f"{radius * rng.uniform(0.3, 0.8):.4g}"))
            reach = outline.radius
            surfaces = []
            for sid, role, z in (("S1", lm.FRONT, 0.0), ("S2", lm.BACK, rng.uniform(2.0, 10.0))):
                r = rng.uniform(1.3, 6.0) * reach * rng.choice((-1, 1))
                a4 = rng.uniform(-1.0, 1.0) * 0.3 / (abs(r) * reach ** 4)
                surfaces.append(surface(sid, role, z, f"{r:.6g}", conic="-1",
                                        coefficients=(f"{a4:.6g}",) if rng.random() < 0.7 else (),
                                        cylinder=rng.choice((None, "X", "Y"))))
            p = part(surfaces[0], surfaces[1], outline, f"{surfaces[1].vertex_z_mm:.6g}")
            with self.subTest(i):
                contains(self, th.minimum(p), brute_region(p, 601))
                contains(self, th.edge(p), brute_outline(p, 20001))


class ScopeTests(unittest.TestCase):
    def test_hemisphere_endpoint_on_both_sides_of_float_roundoff(self):
        for radius in (7, 10):
            with self.subTest(radius=radius):
                front = surface("S1", lm.FRONT, 0.0, str(radius), edge=round_outline(str(radius)))
                self.assertAlmostEqual(front.profile_sag(radius), radius, places=13)
                self.assertAlmostEqual(sm.sag(front, radius), radius, places=13)
                self.assertTrue(math.isinf(sm.slope(front, radius)))
                self.assertLess(front.profile_sag(radius - 1e-9), radius - 1e-5)
                self.assertIsNone(front.profile_sag(radius + 1e-12))
                p = part(front, surface("S2", lm.BACK, radius + 1), round_outline("12"), str(radius + 1))
                for measure in (th.edge(p), th.minimum(p)):
                    self.assertAlmostEqual(measure.value, 1, places=13)

    def test_a_profile_not_defined_over_the_outline_is_out_of_scope(self):
        hemisphere = part(surface("S1", lm.FRONT, 0.0, "8"), surface("S2", lm.BACK, 9.0), round_outline("10"), "9")
        for m in rows(hemisphere).values():
            self.assertEqual((m.state, m.reason), (OUT_OF_MODEL_SCOPE, "PROFILE_UNDEFINED_IN_DOMAIN"))
        # held flat beyond an own edge inside its hemisphere, the same sphere is measured
        held = part(surface("S1", lm.FRONT, 0.0, "8", edge=round_outline("7")), surface("S2", lm.BACK, 9.0),
                    round_outline("10"), "9")
        for m in rows(held).values():
            self.assertEqual(m.state, EXACT)
        cylinder = part(surface("S1", lm.FRONT, 0.0, "8", cylinder="X"), surface("S2", lm.BACK, 9.0),
                        rect_outline("20", "9"), "9")
        self.assertEqual({m.reason for m in rows(cylinder).values()}, {"PROFILE_UNDEFINED_IN_DOMAIN"})
        across = part(surface("S1", lm.FRONT, 0.0, "8", cylinder="X"), surface("S2", lm.BACK, 9.0),
                      rect_outline("20", "7"), "9")
        self.assertEqual({m.state for m in rows(across).values()}, {EXACT})


def stated(p: lm.LensPart, defaults: dict[str, object]) -> dict[str, rq.PartRequirements]:
    document = {"schema": rq.SCHEMA, "schema_version": 1, "defaults": {"surfaces": {"*": defaults}}}
    return rq.for_parts([p], rq.parse(json.dumps(document).encode(), "req.json"))


class ChamferTests(unittest.TestCase):
    """A protective chamfer (face width at an angle to the surface) deducted from the edge and minimum thickness."""

    CHAMFER = {"width_mm": "0.4", "angle_deg": "45"}

    def rows(self, p: lm.LensPart, chamfer: object = None) -> dict[str, Measurement]:
        found = dfm.measure([p], [], stated(p, {"chamfer": self.CHAMFER if chamfer is None else chamfer}))
        return {m.metric_id: m for m in found if m.subject.subject_id == "P1"}

    def test_a_flat_plate_loses_the_leg_of_each_chamfer(self):
        plate = part(surface("S1", lm.FRONT, 0.0), surface("S2", lm.BACK, 2.0), round_outline("10"), "2")
        found = self.rows(plate)
        leg = 0.4 * math.sin(math.radians(45))
        for metric in ("edge_thickness_mm", "min_thickness_mm"):
            self.assertEqual(found[metric].state, EXACT)
            self.assertAlmostEqual(float(found[metric].value), 2 - 2 * leg, places=11)
            self.assertEqual(found[metric].location["r_mm"], "10")
        self.assertEqual(found["edge_thickness_mm"].details["chamfers"]["S1"]["axial_mm"], f"{leg:.12g}")
        self.assertEqual(float(found["edge_thickness_oversize_mm"].value), 2.0, "the blank is not chamfered yet")

    def test_the_face_on_a_curved_surface_has_the_stated_width_and_angle(self):
        # R 20 / R 40, Ø24, and a small steep meniscus: the chamfer face is measured between its two ends
        for front, back, rim, ct in (("20", "40", "12", "3"), ("-3", "-3", "2", "2")):
            p = part(surface("S1", lm.FRONT, 0.0, front), surface("S2", lm.BACK, float(ct), back), round_outline(rim), ct)
            for s, side in ((p.front, 1), (p.back, -1)):
                with self.subTest(radius=front, surface=s.surface_id):
                    cut = th.chamfer_cut(p, s, lm.Chamfer("0.5", "30"))
                    outer = (float(rim), s.profile_sag(float(rim)) + side * cut.axial_mm)
                    inner = (cut.start_mm, s.profile_sag(cut.start_mm))
                    self.assertAlmostEqual(math.dist(outer, inner), 0.5, places=11)
                    face = math.atan2(outer[1] - inner[1], outer[0] - inner[0])
                    tangent = math.atan(sm.slope(s, cut.start_mm))
                    self.assertAlmostEqual(math.degrees(side * (face - tangent)), 30.0, places=9)
                    self.assertAlmostEqual(cut.height(cut.start_mm), inner[1], places=11)

    def test_a_chamfer_over_the_corner_of_a_flat_annulus(self):
        # wider than the annulus (r 9.9 to 10): it leaves the concave surface inside its own edge; on a convex one no
        # place gives the stated angle
        p, convex = (part(surface("S1", lm.FRONT, 0.0, radius, edge=round_outline("9.9")), surface("S2", lm.BACK, 5.0),
                          round_outline("10"), "5") for radius in ("-20", "20"))
        cut = th.chamfer_cut(p, p.front, lm.Chamfer("0.4", "45"))
        self.assertLess(cut.start_mm, 9.9)
        self.assertAlmostEqual(cut.axial_mm, cut.height(10.0) - p.front.profile_sag(9.9), places=12)
        self.assertAlmostEqual(math.hypot(10.0 - cut.start_mm, cut.height(10.0) - cut.height(cut.start_mm)), 0.4,
                               places=11)
        for q in (p, convex):
            within = th.chamfer_cut(q, q.front, lm.Chamfer("0.13", "45"))
            self.assertAlmostEqual(within.axial_mm, 0.13 * math.sin(math.radians(45)), places=12)
        self.assertIsNone(th.chamfer_cut(convex, convex.front, lm.Chamfer("0.2", "45")))

    def test_the_minimum_of_the_chamfered_section_against_a_dense_search(self):
        # a steep concave front, whose chamfer cone runs above the surface again near the axis
        steep = part(surface("S1", lm.FRONT, 0.0, "-11"), surface("S2", lm.BACK, 1.5, "-30"), round_outline("10"), "1.5")
        thin = part(surface("S1", lm.FRONT, 0.0, "40"), surface("S2", lm.BACK, 3.2, "-40"), round_outline("10"), "3.2")
        for p in (steep, thin):
            cuts = {s.surface_id: th.chamfer_cut(p, s, lm.Chamfer("0.5", "20")) for s in p.surfaces}
            dense = math.inf
            for i in range(20001):
                r = 10.0 * i / 20000
                front, back = (s.vertex_z_mm + s.profile_sag(r) for s in p.surfaces)
                if r >= cuts["S1"].start_mm:
                    front = max(front, cuts["S1"].height(r))
                if r >= cuts["S2"].start_mm:
                    back = min(back, p.back.vertex_z_mm + cuts["S2"].height(r))
                dense = min(dense, back - front)
            found = th.minimum(p, cuts=cuts)
            self.assertTrue(found.tight)
            self.assertAlmostEqual(found.value, dense, places=6)
            self.assertLessEqual(found.bound, dense + 1e-12)

    def test_on_a_flat_annulus_the_chamfer_is_cut_in_the_annulus(self):
        p = part(surface("S1", lm.FRONT, 0.0, "-20", edge=round_outline("8")), surface("S2", lm.BACK, 1.0),
                 round_outline("10"), "1")
        plain, found = rows(p), self.rows(p)
        self.assertAlmostEqual(float(plain["edge_thickness_mm"].value - found["edge_thickness_mm"].value),
                               0.8 * math.sin(math.radians(45)), places=11)
        self.assertEqual((found["min_thickness_mm"].value, found["min_thickness_mm"].location["region"]), (1, "VERTEX"))

    def test_other_parts_are_bounded_from_above_and_never_pass(self):
        plate = part(surface("S1", lm.FRONT, 0.0), surface("S2", lm.BACK, 2.0), rect_outline("10", "5"), "2")
        steep = part(surface("S1", lm.FRONT, 0.0, "10.5"), surface("S2", lm.BACK, 9.0), round_outline("10"), "9")
        for p in (plate, steep):
            found = self.rows(p)["edge_thickness_mm"]
            self.assertEqual((found.state, found.reason, found.lower), (BOUNDED, "CHAMFER_NOT_MODELLED", None))
            self.assertEqual(found.upper, rows(p)["edge_thickness_mm"].value)
            self.assertIsNone(evaluate.compare(">=", found.lower, found.upper, Fraction(1, 10)))
            self.assertIs(evaluate.compare(">=", found.lower, found.upper, Fraction(100)), False)

    def test_no_chamfer_changes_nothing(self):
        p = part(surface("S1", lm.FRONT, 0.0, "50"), surface("S2", lm.BACK, 5.0, "-50"), round_outline("10"), "5")
        plain = dfm.measure([p], [])
        self.assertEqual(dfm.measure([p], [], stated(p, {"chamfer": "none"})), plain)
        self.assertEqual(dfm.measure([p], [], stated(p, {"chamfer": None})), plain)


if __name__ == "__main__":
    unittest.main()
