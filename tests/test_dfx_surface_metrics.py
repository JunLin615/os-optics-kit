"""Surface shape facts of the DFX checker (``dfx.surface_metrics``): closed-form slopes, local radii and departures,
interior extrema that a rim-only or sample-only search would miss, inflections, sign conventions, unsupported
surfaces, the sampled search that seeds every certified extremum, and the certification of every fact: features narrower
than any sampling interval, a randomized cross-check against a dense brute force, and a bounded (not exact) result
when the budget runs out. Pure Python: no Engine."""

from __future__ import annotations

from decimal import Decimal, localcontext
import math
import random
import unittest

from os_optics_kit.cad import lens_model as lm
from os_optics_kit.dfx import surface_metrics as sm
from os_optics_kit.dfx.model import BOUNDED, EXACT, UNRESOLVED, SurfaceFacts
from tests.workflow_fixtures import HAS_NUMPY, requires_numpy

if HAS_NUMPY:  # the independent dense evaluation of the randomized cross-check (the CI Engine jobs install it)
    import numpy as np


def round_outline(radius: str) -> lm.Outline:
    return lm.Outline(lm.CIRCLE, (float(radius), float(radius)), (radius, radius))


def surface(radius: str | None = None, *, role: str = lm.FRONT, conic: str | None = None,
            coefficients: tuple[str, ...] = (), clear: str = "10", edge: str | None = None,
            cylinder_axis: str | None = None, linear: str | None = None) -> lm.LensSurface:
    return lm.LensSurface("S1" if role == lm.FRONT else "S2", role, 0.0, radius_text=radius, conic_text=conic,
                          coefficients_text=coefficients, linear_text=linear, cylinder_axis=cylinder_axis,
                          clear_aperture=round_outline(clear), edge=None if edge is None else round_outline(edge))


#: The interior-extremum example: convex S1, R0 = 60 mm, k = -1, A6 = -6.5e-9 mm^-5, CA diameter 36, outline 40.
INTERIOR_EXAMPLE = surface("60", conic="-1", coefficients=("0", "-0.0000000065"), clear="18")


def slope_deg(z_prime: float) -> float:
    return math.degrees(math.atan(abs(z_prime)))


class ClosedFormTests(unittest.TestCase):
    def test_sphere_slope_is_asin_r_over_R(self):
        for radius, role in (("50", lm.FRONT), ("-50", lm.FRONT), ("50", lm.BACK), ("-50", lm.BACK)):
            with self.subTest(radius=radius, role=role):
                facts = sm.surface_facts(surface(radius, role=role), "L1", "CLEAR", 10.0)
                self.assertEqual(facts.state, EXACT)
                self.assertAlmostEqual(facts.max_slope_deg.value, math.degrees(math.asin(10 / 50)), places=12)
                self.assertEqual((facts.max_slope_deg.r_mm, facts.max_slope_deg.region), (10.0, sm.RIM))
                for r in (0.0, 3.0, 7.5, 10.0):
                    self.assertAlmostEqual(sm.slope(surface(radius, role=role), r),
                                           math.copysign(r / math.sqrt(2500 - r * r), float(radius)), places=13)
                self.assertEqual(facts.shape, "SPHERE")
                self.assertIsNone(facts.reference_radius_mm)
                self.assertIsNone(facts.max_abs_departure_um)
                self.assertIsNone(facts.max_abs_departure_slope_um_per_mm)
                self.assertEqual(facts.inflections_r_mm, ())

    def test_sphere_local_radii_are_R_with_the_air_side_sign(self):
        # front R > 0 and back R < 0: centre of curvature inside the glass, convex; the others concave
        cases = {("50", lm.FRONT): "CONVEX", ("-50", lm.BACK): "CONVEX", ("-50", lm.FRONT): "CONCAVE",
                 ("50", lm.BACK): "CONCAVE"}
        for (radius, role), form in cases.items():
            with self.subTest(radius=radius, role=role):
                s = surface(radius, role=role)
                facts = sm.surface_facts(s, "L1", "MACHINED", 10.0)
                self.assertEqual(facts.material_side, 1 if role == lm.FRONT else -1)
                self.assertEqual(facts.form, form)
                sign = 1.0 if form == "CONVEX" else -1.0
                for r in (0.0, 2.0, 9.0, 10.0):
                    kt, ks = sm.curvature(s, r)
                    self.assertAlmostEqual(kt, sign / 50, places=14)
                    self.assertAlmostEqual(ks, sign / 50, places=14)
                held, other = ((facts.min_convex_radius_mm, facts.min_concave_radius_mm) if form == "CONVEX"
                               else (facts.min_concave_radius_mm, facts.min_convex_radius_mm))
                self.assertIsNone(other)
                assert held is not None
                self.assertAlmostEqual(held.value, 50.0, places=10)
                self.assertEqual(s.convexity, "CX" if form == "CONVEX" else "CC")  # agrees with the drawing's CX/CC

    def test_plane(self):
        facts = sm.surface_facts(surface(None), "L1", "CLEAR", 10.0)
        self.assertEqual((facts.shape, facts.form, facts.state), ("PLANE", "PLANO", EXACT))
        self.assertEqual((facts.max_slope_deg.value, facts.max_slope_deg.r_mm, facts.max_slope_deg.region),
                         (0.0, 0.0, sm.VERTEX))
        self.assertIsNone(facts.min_concave_radius_mm)
        self.assertIsNone(facts.min_convex_radius_mm)
        self.assertIsNone(facts.vertex_radius_mm)
        self.assertIsNone(facts.max_abs_departure_um)
        self.assertEqual(facts.sag_at_rim_mm, 0.0)
        self.assertEqual(facts.inflections_r_mm, ())

    def test_paraboloid(self):
        # z = r^2 / (2 R): slope atan(r / R); tangential radius R (1 + r^2/R^2)^(3/2), sagittal R sqrt(1 + r^2/R^2)
        s = surface("40", conic="-1")
        facts = sm.surface_facts(s, "L1", "CLEAR", 10.0)
        self.assertEqual((facts.shape, facts.form), ("CONIC", "CONVEX"))
        self.assertAlmostEqual(facts.max_slope_deg.value, math.degrees(math.atan(10 / 40)), places=12)
        self.assertAlmostEqual(facts.sag_at_rim_mm, 100 / 80, places=14)
        for r in (0.0, 4.0, 10.0):
            kt, ks = sm.curvature(s, r)
            self.assertAlmostEqual(1 / kt, 40 * (1 + r * r / 1600) ** 1.5, places=9)
            self.assertAlmostEqual(1 / ks, 40 * math.sqrt(1 + r * r / 1600), places=9)
        assert facts.min_convex_radius_mm is not None
        self.assertAlmostEqual(facts.min_convex_radius_mm.value, 40.0, places=10)
        self.assertEqual(facts.min_convex_radius_mm.region, sm.VERTEX)

    def test_departure_from_the_vertex_and_rim_sphere(self):
        # a paraboloid (k = -1) against the sphere through its vertex and its rim point
        radius, domain = 40.0, 15.0
        facts = sm.surface_facts(surface("40", conic="-1", clear="15"), "L1", "CLEAR", domain)
        zr = domain * domain / (2 * radius)
        reference = (domain * domain + zr * zr) / (2 * zr)
        assert facts.reference_radius_mm is not None
        self.assertAlmostEqual(facts.reference_radius_mm, reference, places=10)

        def departure(r: float) -> float:
            return r * r / (2 * radius) - (reference - math.sqrt(reference * reference - r * r))

        self.assertAlmostEqual(departure(0.0), 0.0, places=15)
        self.assertAlmostEqual(departure(domain), 0.0, places=12)
        dense = max((abs(departure(domain * i / 100000)), domain * i / 100000) for i in range(100001))
        found = facts.max_abs_departure_um
        assert found is not None
        self.assertAlmostEqual(found.value, dense[0] * 1000, places=8)
        self.assertAlmostEqual(found.r_mm, dense[1], places=3)
        self.assertEqual(found.region, sm.INTERIOR)

        def departure_slope(r: float) -> float:
            return r / radius - r / math.sqrt(reference * reference - r * r)

        dense_slope = max((abs(departure_slope(domain * i / 100000)), domain * i / 100000) for i in range(100001))
        slope_found = facts.max_abs_departure_slope_um_per_mm
        assert slope_found is not None
        self.assertAlmostEqual(slope_found.value, dense_slope[0] * 1000, places=8)
        self.assertAlmostEqual(slope_found.r_mm, dense_slope[1], places=3)

    def test_asphere_with_zero_rim_sag_has_a_plane_reference(self):
        # c = 1/50 and A4 chosen so that z(10) = 0: the reference through vertex and rim is the plane z = 0
        a4 = -(50 - math.sqrt(2400)) / 1e4
        s = surface("50", coefficients=(repr(a4),))
        facts = sm.surface_facts(s, "L1", "CLEAR", 10.0)
        self.assertAlmostEqual(facts.sag_at_rim_mm, 0.0, places=12)
        if facts.sag_at_rim_mm == 0.0:
            self.assertIsNone(facts.reference_radius_mm)
        departure = facts.max_abs_departure_um
        assert departure is not None
        dense = max(abs(sm.sag(s, 10 * i / 20000)) for i in range(20001))
        self.assertAlmostEqual(departure.value, dense * 1000, places=6)


class InteriorExtremumTests(unittest.TestCase):
    """The largest slope of the example lies inside the clear aperture, not at its rim: a rim-only check (12.75 deg)
    or a sampled-only one would understate it."""

    def test_max_slope_is_interior(self):
        facts = sm.surface_facts(INTERIOR_EXAMPLE, "L1", "CLEAR", 18.0)
        self.assertEqual(facts.state, EXACT)
        # z' = r/60 + 6 A6 r^5, z'' = 1/60 + 30 A6 r^4 = 0 at r^4 = 1 / (60 * 30 * 6.5e-9)
        r_star = (1 / (60 * 30 * 6.5e-9)) ** 0.25
        expected = slope_deg(r_star / 60 - 6 * 6.5e-9 * r_star ** 5)
        rim = slope_deg(18 / 60 - 6 * 6.5e-9 * 18 ** 5)
        self.assertAlmostEqual(r_star, 17.0983, places=4)
        self.assertAlmostEqual(expected, 12.8427, places=4)
        self.assertAlmostEqual(rim, 12.7516, places=4)
        self.assertAlmostEqual(facts.max_slope_deg.value, expected, places=12)
        self.assertAlmostEqual(facts.max_slope_deg.r_mm, r_star, places=5)
        self.assertEqual(facts.max_slope_deg.region, sm.INTERIOR)
        analysis = sm.analyse_surface(INTERIOR_EXAMPLE, "L1", "CLEAR", 18.0)
        self.assertAlmostEqual(analysis.slope_at_rim_deg, rim, places=12)
        self.assertGreater(facts.max_slope_deg.value - rim, 0.09)

    def test_refined_beyond_every_sample(self):
        # r* falls between two samples of both resolutions: the reported maximum exceeds every sampled value
        samples = [slope_deg(sm.slope(INTERIOR_EXAMPLE, 18.0 * i / 512)) for i in range(513)]
        facts = sm.surface_facts(INTERIOR_EXAMPLE, "L1", "CLEAR", 18.0)
        self.assertGreater(facts.max_slope_deg.value, max(samples))
        self.assertNotIn(facts.max_slope_deg.r_mm, [18.0 * i / 512 for i in range(513)])

    def test_inflection_at_the_slope_maximum(self):
        facts = sm.surface_facts(INTERIOR_EXAMPLE, "L1", "CLEAR", 18.0)
        r_star = (1 / (60 * 30 * 6.5e-9)) ** 0.25
        self.assertEqual(len(facts.inflections_r_mm), 1)
        self.assertAlmostEqual(facts.inflections_r_mm[0], r_star, places=10)
        self.assertEqual(facts.form, "MIXED")  # concave tangential curvature beyond the inflection
        assert facts.min_concave_radius_mm is not None
        self.assertEqual(facts.min_concave_radius_mm.region, sm.RIM)
        # over a domain that ends before the inflection: none, and the slope maximum is at the rim
        inner = sm.surface_facts(INTERIOR_EXAMPLE, "L1", "TEST", 16.0)
        self.assertEqual(inner.inflections_r_mm, ())
        self.assertEqual(inner.max_slope_deg.region, sm.RIM)
        self.assertEqual(inner.form, "CONVEX")
        self.assertEqual(inner.domain, "TEST")


class InflectionTests(unittest.TestCase):
    def test_two_inflections(self):
        # paraboloid base: z'' = 1/R + 12 A4 r^2 + 30 A6 r^4, two positive roots in r^2
        a4, a6, radius = -3.125e-5, 1e-7, 150.0
        s = surface("150", conic="-1", coefficients=(repr(a4), repr(a6)), clear="12")
        facts = sm.surface_facts(s, "L1", "CLEAR", 12.0)
        a, b, c = 30 * a6, 12 * a4, 1 / radius
        disc = math.sqrt(b * b - 4 * a * c)
        roots = sorted(math.sqrt(u) for u in ((-b - disc) / (2 * a), (-b + disc) / (2 * a)))
        self.assertEqual(len(facts.inflections_r_mm), 2)
        for got, want in zip(facts.inflections_r_mm, roots):
            self.assertAlmostEqual(got, want, places=9)
        self.assertEqual(facts.form, "MIXED")
        self.assertEqual(facts.state, EXACT)

    def test_spheres_and_conics_have_none_in_closed_form(self):
        for s in (surface("20"), surface("-35", conic="-1"), surface("40", conic="2.5", clear="8"), surface(None)):
            facts = sm.surface_facts(s, "L1", "CLEAR", 8.0)
            self.assertEqual((facts.inflections_r_mm, facts.inflection_bounds(), facts.state), ((), (0, 0), EXACT))


class SearchTests(unittest.TestCase):
    """The sampled seed search (``_maximize_once``): a seed only, every fact is then certified."""

    def test_peak_between_two_samples_is_refined(self):
        # a peak of width ~ 2 sampling intervals centred between two samples
        spacing = 1.0 / 256
        centre = 100.5 * spacing

        def bump(r: float) -> float:
            return math.exp(-((r - centre) / (2 * spacing)) ** 2) + 0.1 * r

        found = sm._maximize_once(bump, 0.0, 1.0, sm.SAMPLES)
        assert found is not None
        value, r, _ = found
        self.assertAlmostEqual(r, centre + 0.1 * (2 * spacing) ** 2 / 2, places=7)
        self.assertGreater(value, max(bump(i * spacing) for i in range(257)))

    def test_plateau_reports_its_start(self):
        def held(r: float) -> float:  # increasing to r = 0.6, then flat
            return min(r, 0.6) ** 2

        found = sm._maximize_once(held, 0.0, 1.0, sm.SAMPLES)
        assert found is not None
        self.assertAlmostEqual(found[1], 0.6, places=10)
        self.assertAlmostEqual(found[0], 0.36, places=14)

    def test_constant_reports_the_first_point(self):
        self.assertEqual(sm._maximize_once(lambda r: 2.5, 0.0, 3.0, sm.SAMPLES)[:2], (2.5, 0.0))

    def test_non_finite_is_none(self):
        self.assertIsNone(sm._maximize_once(lambda r: math.inf if r > 0.5 else r, 0.0, 1.0, sm.SAMPLES))

    def test_region(self):
        self.assertEqual(sm.region(0.0, 0.0, 5.0), sm.VERTEX)
        self.assertEqual(sm.region(5.0, 0.0, 5.0), sm.RIM)
        self.assertEqual(sm.region(2.0, 0.0, 5.0), sm.INTERIOR)

    def test_a_budget_too_small_to_certify_gives_bounds_not_values(self):
        # the interior slope maximum cannot be certified tight in two sub-intervals: the facts carry certified
        # bounds and say BOUNDED, never EXACT
        analysis = sm.analyse_surface(INTERIOR_EXAMPLE, "L1", "CLEAR", 18.0, budget=2)
        facts = analysis.facts
        self.assertEqual(facts.state, BOUNDED)
        self.assertEqual(analysis.bounded["max_slope_deg"], sm.NOT_TIGHT)
        slope = facts.max_slope_deg
        assert slope.bound is not None
        r_star = (1 / (60 * 30 * 6.5e-9)) ** 0.25
        true = slope_deg(r_star / 60 - 6 * 6.5e-9 * r_star ** 5)
        self.assertLessEqual(slope.value, true + 1e-12)
        self.assertLessEqual(true, slope.bound)
        self.assertGreater(slope.bound - slope.value, 1e-9)
        self.assertEqual(analysis.unresolved, {})
        # with the default budget the same surface is exact
        self.assertEqual(sm.surface_facts(INTERIOR_EXAMPLE, "L1", "CLEAR", 18.0).state, EXACT)


class VerticalTangentTests(unittest.TestCase):
    """Just inside a conic's vertical tangent the profile's own evaluation noise decides what can be certified: the
    departure slope is a certified interval, never a value stated to 12 digits (60-digit references from #125)."""

    def test_a_noisy_departure_slope_is_bounded_and_holds_the_truth(self):
        for s, k, margin, true in (
                (surface("20", conic="0.5", coefficients=("-0.000003", "0.000000001")), 0.5, 1e-14, 5787642858.28),
                (surface("30", conic="2"), 2.0, 1e-12, 408278263.10)):
            limit = float(s.radius_text) / math.sqrt(1 + k)
            analysis = sm.analyse_surface(s, "L1", "CLEAR", limit * (1 - margin))
            slope = analysis.facts.max_abs_departure_slope_um_per_mm
            self.assertEqual(analysis.bounded["max_abs_departure_slope_um_per_mm"], sm.NOT_TIGHT)
            self.assertLessEqual(slope.value, true)
            self.assertLessEqual(true, slope.bound)
            self.assertLess(slope.bound / slope.value, 1.05)


class DomainAndSupportTests(unittest.TestCase):
    def test_profile_undefined_in_domain(self):
        with self.assertRaises(sm.Unsupported) as caught:
            sm.surface_facts(surface("10"), "L1", "MACHINED", 12.0)
        self.assertEqual(caught.exception.code, "PROFILE_UNDEFINED_IN_DOMAIN")
        with self.assertRaises(sm.Unsupported):
            sm.sag(surface("10"), 11.0)
        # an oblate ellipsoid (k > 0) ends sooner than its vertex sphere
        with self.assertRaises(sm.Unsupported):
            sm.surface_facts(surface("10", conic="1"), "L1", "CLEAR", 8.0)

    def test_overflowing_profile_is_not_a_crash(self):
        # an absurd coefficient overflows the enclosures; the facts carry no unproven number instead of raising
        facts = sm.surface_facts(surface("50", coefficients=("1e150",), clear="20"), "L1", "CLEAR", 20.0)
        self.assertIsInstance(facts, SurfaceFacts)
        self.assertNotEqual(facts.state, EXACT)

    def test_hemisphere_reaches_ninety_degrees(self):
        facts = sm.surface_facts(surface("10"), "L1", "MACHINED", 10.0)
        self.assertAlmostEqual(facts.max_slope_deg.value, 90.0, places=6)
        self.assertEqual(facts.max_slope_deg.region, sm.RIM)
        assert facts.min_convex_radius_mm is not None
        self.assertAlmostEqual(facts.min_convex_radius_mm.value, 10.0, places=6)

    def test_unsupported_shapes(self):
        with self.assertRaises(sm.Unsupported) as caught:
            sm.surface_facts(surface("30", cylinder_axis="X"), "C1", "CLEAR", 5.0)
        self.assertEqual(caught.exception.code, "CYLINDRICAL_SURFACE_UNSUPPORTED")
        with self.assertRaises(sm.Unsupported) as caught:
            sm.surface_facts(surface(None, linear="0.1"), "X1", "CLEAR", 5.0)
        self.assertEqual(caught.exception.code, "AXICON_TERM_UNSUPPORTED")
        self.assertIsNone(sm.shape_of(surface("30", cylinder_axis="Y")))

    def test_shape_classification(self):
        self.assertEqual(sm.shape_of(surface(None)), "PLANE")
        self.assertEqual(sm.shape_of(surface("20")), "SPHERE")
        self.assertEqual(sm.shape_of(surface("20", conic="0")), "SPHERE")
        self.assertEqual(sm.shape_of(surface("20", conic="-1")), "CONIC")
        self.assertEqual(sm.shape_of(surface("20", coefficients=("0", "0"))), "SPHERE")
        self.assertEqual(sm.shape_of(surface("20", coefficients=("0", "1E-9"))), "EVEN_ASPHERE")
        self.assertEqual(sm.shape_of(surface(None, coefficients=("1E-5",))), "EVEN_ASPHERE")
        self.assertEqual(sm.shape_of(surface(None, linear="0")), "PLANE")

    def test_bad_radius(self):
        with self.assertRaises(ValueError):
            sm.surface_facts(surface("20"), "L1", "CLEAR", 0.0)
        with self.assertRaises(ValueError):
            sm.surface_facts(surface("20"), "L1", "CLEAR", math.nan)

    def test_domain_radii(self):
        part = lm.LensPart(
            "L2", lm.PartSource("L2", None, "DECLARED"), lm.Material("N-BK7"), round_outline("12.5"),
            surface("40", clear="9", edge="10"), surface(None, role=lm.BACK, clear="11"), "4")
        self.assertEqual(str(sm.clear_radius_mm(part.front)), "9")
        self.assertEqual(str(sm.machined_radius_mm(part, part.front)), "10")
        self.assertEqual(str(sm.machined_radius_mm(part, part.back)), "12.5")
        rectangle = lm.Outline(lm.RECTANGLE, (3.0, 4.0), ("3", "4"))
        self.assertEqual(str(sm.outline_radius(rectangle)), "5")

    def test_facts_record(self):
        facts = sm.surface_facts(INTERIOR_EXAMPLE, "A1", "CLEAR", 18)
        self.assertIsInstance(facts, SurfaceFacts)
        self.assertEqual((facts.element_id, facts.surface_id, facts.domain, facts.domain_radius_mm),
                         ("A1", "S1", "CLEAR", 18.0))
        self.assertEqual(facts.vertex_radius_mm, 60.0)
        self.assertAlmostEqual(facts.sag_at_rim_mm, 324 / 120 - 6.5e-9 * 18 ** 6, places=13)
        self.assertTrue(facts.method)

    def test_sag_range_covers_an_interior_turning_point(self):
        # a sphere-based even asphere that rises then falls back below its vertex: the depth a sag-limited
        # instrument must cover is the whole range, not the rim sag
        s = surface("60", coefficients=("-0.00001",), clear="30")
        facts = sm.surface_facts(s, "L1", "CLEAR", 30.0)
        sags = [sm.sag(s, 30.0 * i / 20000) for i in range(20001)]
        self.assertLess(facts.sag_at_rim_mm, 0.0)
        assert facts.sag_range_mm is not None
        self.assertAlmostEqual(facts.sag_range_mm, max(sags) - min(sags), places=7)
        self.assertGreater(facts.sag_range_mm, abs(facts.sag_at_rim_mm) + 1.0)
        sphere = sm.surface_facts(surface("50"), "L1", "CLEAR", 10.0)
        assert sphere.sag_range_mm is not None
        self.assertAlmostEqual(sphere.sag_range_mm, abs(sphere.sag_at_rim_mm), places=12)

    def test_a_constant_with_rounding_noise_is_located_where_it_starts(self):
        noisy = [0.0, 0.0, 2e-15, 0.0]  # a few ulps of 5: within the flatness tolerance
        found = sm._maximize_once(lambda r: 5.0 + noisy[int(r * 1000) % 4], 2.0, 3.0, sm.SAMPLES)
        assert found is not None
        self.assertEqual(found[1], 2.0)

    def test_reference_beyond_its_hemisphere_leaves_the_departure_open(self):
        # a paraboloid deeper than its rim radius: no vertex-and-rim sphere passes through (R, z(R))
        facts = sm.surface_facts(surface("5", conic="-1", clear="15"), "L1", "CLEAR", 15.0)
        self.assertGreater(abs(facts.sag_at_rim_mm), 15.0)
        self.assertEqual(facts.state, UNRESOLVED)
        self.assertEqual(facts.reason, sm.REFERENCE_BEYOND_HEMISPHERE)
        self.assertIsNone(facts.max_abs_departure_um)
        self.assertIsNone(facts.max_abs_departure_slope_um_per_mm)


def _decimal_text(value: Decimal) -> str:
    return format(value, ".20e")


def review_slope_surface() -> lm.LensSurface:
    """R = 50, k = -1, A4 = -(1/50) / (12 * 19.99^2) over r <= 20: z'' = 0 at r = 19.99, so the slope peaks 0.01 mm
    inside the rim (14.9242846867 deg), between two samples of every sampling resolution."""

    with localcontext() as context:
        context.prec = 40
        a4 = -(Decimal(1) / Decimal(50)) / (Decimal(12) * Decimal("19.99") ** 2)
    return surface("50", conic="-1", coefficients=(_decimal_text(a4),), clear="20")


#: R = 50, k = -1, A4 and A6 such that z'' < 0 only on (12.511, 12.517) mm: a concave band 6 um wide.
REVIEW_INFLECTION_SURFACE = surface("50", conic="-1", coefficients=("-2.1285630498478514e-05", "2.718467769372143e-08"),
                                    clear="18")


class ReviewRegressionTests(unittest.TestCase):
    """The two PR #117 review cases: features narrower than every sampling interval."""

    def test_slope_peak_just_inside_the_rim(self):
        facts = sm.surface_facts(review_slope_surface(), "L1", "CLEAR", 20.0)
        slope = facts.max_slope_deg
        self.assertAlmostEqual(slope.value, 14.9242846867, places=9)
        self.assertAlmostEqual(slope.r_mm, 19.99, places=4)
        self.assertEqual(slope.region, sm.INTERIOR)
        rim = sm.analyse_surface(review_slope_surface(), "L1", "CLEAR", 20.0).slope_at_rim_deg
        self.assertGreater(slope.value - rim, 5e-6)  # the rim value is not the maximum
        if slope.bound is None:
            self.assertEqual(facts.state, EXACT)
        else:
            self.assertGreaterEqual(slope.bound, 14.9242846867)

    def test_narrow_concave_band_has_two_inflections(self):
        s = REVIEW_INFLECTION_SURFACE
        # over the machined domain (r <= 20) the band is narrower than a sampling interval: no sample of a
        # 257- or 513-point search falls in it
        for n in (257, 513):
            self.assertTrue(all(sm.curvature(s, 20.0 * i / (n - 1))[0] > 0 for i in range(n)))
        self.assertLess(sm.curvature(s, 12.514)[0], 0.0)
        machined = sm.surface_facts(s, "A1", "MACHINED", 20.0)
        self.assertEqual(machined.inflection_bounds(), (2, 2))
        facts = sm.surface_facts(s, "A1", "CLEAR", 18.0)
        self.assertEqual(facts.inflection_bounds(), (2, 2))
        self.assertEqual(len(facts.inflections_r_mm), 2)
        self.assertAlmostEqual(facts.inflections_r_mm[0], 12.511, places=3)
        self.assertAlmostEqual(facts.inflections_r_mm[1], 12.517, places=3)
        self.assertEqual(facts.form, "MIXED")
        assert facts.min_concave_radius_mm is not None
        self.assertTrue(12.511 < facts.min_concave_radius_mm.r_mm < 12.517)

    def test_the_inflections_fail_a_no_inflection_test_method(self):
        from os_optics_kit.dfx import dft

        method = {"method_id": "M", "characteristics": ["SURFACE_FORM"], "coverage": "FULL_AREAL",
                  "envelope": {"inflection_allowed": False}}
        facts = sm.surface_facts(REVIEW_INFLECTION_SURFACE, "A1", "CLEAR", 18.0)
        candidate = dft.check_method(method, facts, Decimal(36))
        self.assertEqual(candidate["checks"][0]["result"], "FAIL")
        self.assertEqual(candidate["verdict"], "INFEASIBLE")


def _numpy_profile(c: float, k: float, coefficients: list[float]):
    """An independent (NumPy, power-form) evaluation of z, z', z'' for the cross-check."""

    def z(r):
        s = np.sqrt(1 - (1 + k) * c * c * r * r)
        out = c * r * r / (1 + s)
        for j, a in enumerate(coefficients):
            out = out + a * r ** (4 + 2 * j)
        return out

    def z1(r):
        s = np.sqrt(1 - (1 + k) * c * c * r * r)
        out = c * r / s
        for j, a in enumerate(coefficients):
            n = 4 + 2 * j
            out = out + n * a * r ** (n - 1)
        return out

    def z2(r):
        s = np.sqrt(1 - (1 + k) * c * c * r * r)
        out = c / s ** 3
        for j, a in enumerate(coefficients):
            n = 4 + 2 * j
            out = out + n * (n - 1) * a * r ** (n - 2)
        return out

    return z, z1, z2


@requires_numpy
class RandomizedCrossCheckTests(unittest.TestCase):
    """Seeded random conics and even aspheres: every certified maximum brackets a dense brute force (200001 radii,
    an independent NumPy evaluation) and every reported inflection is a real sign change."""

    def test_certified_facts_bracket_a_dense_search(self):
        rng = random.Random(81)
        checked = 0
        while checked < 24:
            radius_mm = rng.choice((-1, 1)) * rng.uniform(20.0, 150.0)
            k = rng.uniform(-3.0, 0.8)
            c = 1.0 / radius_mm
            limit = math.inf if 1 + k <= 0 else 1.0 / (abs(c) * math.sqrt(1 + k))
            domain = rng.uniform(4.0, min(0.85 * abs(radius_mm), 0.9 * limit, 40.0))
            terms = rng.choice((0, 1, 2, 3))
            coefficients = [rng.uniform(-1, 1) * 0.2 * abs(c) / domain ** (2 + 2 * j) for j in range(terms)]
            texts = tuple(repr(a) for a in coefficients)
            s = surface(repr(radius_mm), conic=repr(k), coefficients=texts, clear=repr(domain))
            try:
                analysis = sm.analyse_surface(s, "L1", "CLEAR", domain)
            except sm.Unsupported:
                continue
            checked += 1
            facts = analysis.facts
            z, z1, z2 = _numpy_profile(c, k, coefficients)
            r = np.linspace(0.0, domain, 200001)
            with self.subTest(radius=radius_mm, k=k, domain=domain, coefficients=coefficients):
                self.assertNotEqual(facts.state, UNRESOLVED, analysis.unresolved)

                def bracket(extremum, dense: float, scale: float = 1.0) -> None:
                    upper = extremum.value if extremum.bound is None else extremum.bound
                    slack = 1e-9 * max(1.0, abs(dense)) * scale
                    self.assertLessEqual(dense, upper + slack)
                    self.assertGreaterEqual(extremum.value, dense - slack)

                bracket(facts.max_slope_deg, float(np.degrees(np.arctan(np.abs(z1(r)))).max()))
                zr = z(np.array([domain]))[0]
                c_ref = 2 * zr / (domain * domain + zr * zr)
                reference = c_ref * r * r / (1 + np.sqrt(1 - c_ref * c_ref * r * r))
                if facts.max_abs_departure_um is not None:
                    bracket(facts.max_abs_departure_um, float(np.abs(z(r) - reference).max()) * 1000)
                inner = r[r < domain]
                if facts.max_abs_departure_slope_um_per_mm is not None:
                    slope_ref = c_ref * inner / np.sqrt(1 - c_ref * c_ref * inner * inner)
                    bracket(facts.max_abs_departure_slope_um_per_mm,
                            float(np.abs(z1(inner) - slope_ref).max()) * 1000)
                sags = z(r)
                assert facts.sag_range_mm is not None
                upper = facts.sag_range_mm if facts.sag_range_bound_mm is None else facts.sag_range_bound_mm
                self.assertLessEqual(float(sags.max() - sags.min()), upper + 1e-12)
                # curvature: the smallest convex radius is no larger than any sampled convex radius
                kappa_t = z2(r) / (1 + z1(r) ** 2) ** 1.5
                if facts.min_convex_radius_mm is not None:
                    lower = facts.min_convex_radius_mm.bound or facts.min_convex_radius_mm.value
                    positive = kappa_t[kappa_t > 0]
                    if positive.size:
                        self.assertLessEqual(lower, 1 / positive.max() * (1 + 1e-9))
                # inflections: each is a real sign change; the grid sees no more than the certified upper bound
                low, high = facts.inflection_bounds()
                signs = np.sign(z2(r))
                grid_changes = int(np.count_nonzero(signs[1:] * signs[:-1] < 0))
                self.assertTrue(high is None or grid_changes <= high)
                for root in facts.inflections_r_mm:
                    delta = 1e-6 * domain
                    left, right = z2(np.array([root - delta, root + delta]))
                    self.assertLess(left * right, 0.0, (root, left, right))
        self.assertEqual(checked, 24)


if __name__ == "__main__":
    unittest.main()
