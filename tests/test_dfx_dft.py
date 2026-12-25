"""Design-for-test measurements (``dfx.dft``): each envelope predicate PASS / FAIL / UNKNOWN with required and actual,
method verdicts, the standard and any method counts (bounded when a method is undetermined), the uncertainty ratio
T / (2U) only from qualified uncertainties, and the worked example of a surface that can be made but whose form
requirement cannot be verified by a standard method."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
import json
import unittest

from tests import dfx_fixtures_dft as fx
from tests.dfx_fixtures_dft import parse, spec_document
from tests.workflow_fixtures import TempDir, requires_engine

from os_optics_kit.cad import lens_model as lm
from os_optics_kit.dfx import dft, metrics, model, requirements as rq


def check(facts, test_diameter="36", **kwargs):
    """The single check of a one-predicate method (``kwargs``: envelope + check_method keywords)."""

    options = {k: kwargs.pop(k) for k in ("vertex_radius_mm", "convex", "radius_known", "unresolved") if k in kwargs}
    candidate = dft.check_method(fx.method("M", **kwargs), facts, Decimal(test_diameter), **options)
    assert len(candidate["checks"]) == 1, candidate["checks"]
    return candidate["checks"][0]


def form(pv: str | None = None, unit: str = "nm", **extra) -> dict:
    entry = dict(extra)
    if pv is not None:
        entry["pv"] = {"value": pv, "unit": unit}
    return {"form": entry}


def run(parts, surfaces=None, methods=None, *, spec=None, problems=(), facts=None):
    doc = None if surfaces is None else parse(fx.requirements({"L1": {"surfaces": surfaces}}))
    reqs = rq.for_parts(parts, doc, spec)
    return dft.measure(parts, problems, reqs, fx.example_methods() if methods is None else methods, facts=facts)


def by_key(measurements):
    return {(m.metric_id, m.subject.subject_id): m for m in measurements}


def candidates(measurement) -> dict[str, dict]:
    return {c["method_id"]: c for c in measurement.details["candidates"]}


class MetricTests(unittest.TestCase):
    def test_declarations(self):
        catalog = metrics.catalog()
        self.assertEqual([m.metric_id for m in dft.METRICS], ["form_test_methods_standard_count",
                                                              "form_test_methods_any_count",
                                                              "form_test_uncertainty_ratio"])
        for metric in dft.METRICS:
            self.assertEqual((metric.family, metric.subject), ("DFT", "SURFACE"))
            self.assertIs(catalog[metric.metric_id], metric)
            self.assertTrue(set(metric.context) <= set(model.SCOPE_ATTRIBUTES))


class PredicateTests(unittest.TestCase):
    def assertCheck(self, entry, result, actual=None):
        self.assertEqual(entry["result"], result, entry)
        if actual is not None:
            shown = entry["actual"]["value"] if isinstance(entry["actual"], dict) else entry["actual"]
            self.assertEqual(shown, actual, entry)

    def test_shapes_and_forms(self):
        f = fx.facts()
        self.assertCheck(check(f, shapes=["CONIC", "SPHERE"]), "PASS", "CONIC")
        self.assertCheck(check(f, shapes="SPHERE|PLANE"), "FAIL", "CONIC")
        self.assertCheck(check(f, forms=["CONVEX"]), "PASS", "CONVEX")
        self.assertCheck(check(fx.facts(form="MIXED"), forms=["CONVEX", "CONCAVE"]), "FAIL", "MIXED")
        unknown = check(f, forms=["CONVEX"], unresolved=("min_concave_radius_mm",))
        self.assertCheck(unknown, "UNKNOWN")

    def test_requires_makes_an_absent_limit_unknown(self):
        candidate = dft.check_method(fx.method("M", requires=["max_slope_deg", "shapes"]), fx.facts(), Decimal(36))
        self.assertEqual([(c["predicate"], c["required"], c["result"]) for c in candidate["checks"]],
                         [("shapes", None, "UNKNOWN"), ("max_slope_deg", None, "UNKNOWN")])
        self.assertEqual(candidate["verdict"], "UNDETERMINED")
        absent = dft.check_method(fx.method("M"), fx.facts(), Decimal(36))
        self.assertEqual((absent["checks"], absent["verdict"]), ([], "FEASIBLE"), "not required: not checked")

    def test_test_diameter(self):
        f = fx.facts()
        self.assertCheck(check(f, max_test_diameter_mm=Decimal("36")), "PASS", "36")
        self.assertCheck(check(f, max_test_diameter_mm="35.99"), "FAIL")
        self.assertCheck(check(f, min_test_diameter_mm=Decimal("36")), "PASS")
        self.assertCheck(check(f, min_test_diameter_mm=Decimal("36.01")), "FAIL")

    def test_r_number(self):
        sphere = fx.facts(shape="SPHERE", departure=None, departure_slope=None)
        self.assertCheck(check(sphere, "22", min_r_number="0.75", vertex_radius_mm=Decimal(50)), "PASS",
                         model.number_text(model.to_decimal(Fraction(50, 22))))
        self.assertCheck(check(sphere, "18", min_r_number="0.75", vertex_radius_mm=Decimal(10)), "FAIL")
        self.assertCheck(check(sphere, "20", min_r_number="0.5", vertex_radius_mm=Decimal(10)), "PASS", "0.5")
        plane = fx.facts(shape="PLANE", form="PLANO", vertex_radius=None, departure=None, departure_slope=None)
        self.assertCheck(check(plane, min_r_number="0.75"), "PASS", "infinite")
        self.assertCheck(check(sphere, requires=["min_r_number"]), "UNKNOWN")
        self.assertCheck(check(sphere, min_r_number="0.75"), "PASS", "1.3888888888888889")

    def test_largest_r_number(self):
        """max_r_number: a cone far faster than the surface fills too little of the pupil."""

        sphere = fx.facts(shape="SPHERE", departure=None, departure_slope=None)
        self.assertCheck(check(sphere, "50", max_r_number="20", vertex_radius_mm=Decimal(1000)), "PASS", "20")
        self.assertCheck(check(sphere, "50", max_r_number="19.99", vertex_radius_mm=Decimal(1000)), "FAIL")
        plane = fx.facts(shape="PLANE", form="PLANO", vertex_radius=None, departure=None, departure_slope=None)
        self.assertCheck(check(plane, max_r_number="1000"), "FAIL", "infinite")
        self.assertCheck(check(sphere, requires=["max_r_number"]), "UNKNOWN")

    def test_convex_and_absolute_radius(self):
        f = fx.facts(shape="SPHERE")
        self.assertCheck(check(f, max_convex_radius_mm="100", vertex_radius_mm=Decimal(50), convex=True), "PASS")
        self.assertCheck(check(f, max_convex_radius_mm="40", vertex_radius_mm=Decimal(50), convex=True), "FAIL")
        concave = check(f, max_convex_radius_mm="40", vertex_radius_mm=Decimal(300), convex=False)
        self.assertCheck(concave, "PASS")
        self.assertIn("not convex", concave["note"])
        self.assertCheck(check(fx.facts(form="MIXED"), max_convex_radius_mm="40"), "UNKNOWN")
        self.assertCheck(check(f, max_abs_radius_mm="300", vertex_radius_mm=Decimal(300)), "PASS")
        self.assertCheck(check(f, max_abs_radius_mm="299.9", vertex_radius_mm=Decimal(300)), "FAIL")
        plane = fx.facts(shape="PLANE", form="PLANO", vertex_radius=None)
        self.assertCheck(check(plane, max_abs_radius_mm="1000"), "FAIL", "infinite")
        self.assertCheck(check(plane, max_convex_radius_mm="10"), "PASS", "infinite")

    def test_slope(self):
        self.assertCheck(check(fx.facts(slope=17.79), max_slope_deg="17.79"), "PASS", "17.79")
        self.assertCheck(check(fx.facts(slope=17.79), max_slope_deg="17.7"), "FAIL")
        self.assertCheck(check(fx.facts(slope=17.79, state="UNRESOLVED"), max_slope_deg="40"), "UNKNOWN")
        self.assertCheck(check(fx.facts(slope=17.79), max_slope_deg="40", unresolved=("max_slope_deg",)), "UNKNOWN")
        self.assertCheck(check(fx.facts(slope=17.79), max_slope_deg="40", unresolved=("inflections_r_mm",)), "PASS")
        straddle = check(fx.facts(slope=17.79, slope_bound=17.9), max_slope_deg="17.8")
        self.assertCheck(straddle, "UNKNOWN")
        self.assertEqual(straddle["actual"]["bound"], "17.9")
        self.assertCheck(check(fx.facts(slope=17.79, slope_bound=17.9), max_slope_deg="18"), "PASS")

    def test_departure_and_departure_slope(self):
        f = fx.facts(departure=65.9, departure_slope=28.5)
        vr = {"departure_reference": "VERTEX_AND_RIM"}
        self.assertCheck(check(f, max_departure_um="66", **vr), "PASS", "65.9")
        self.assertCheck(check(f, max_departure_um="50", **vr), "FAIL")
        self.assertCheck(check(fx.facts(departure=None), max_departure_um="50", **vr), "UNKNOWN")
        self.assertCheck(check(f, max_departure_slope_um_per_mm="30", **vr), "PASS", "28.5")
        self.assertCheck(check(f, max_departure_slope_um_per_mm="10", **vr), "FAIL")
        self.assertCheck(check(f, max_departure_slope_um_per_mm="10", unresolved=["max_abs_departure_slope_um_per_mm"],
                               **vr), "UNKNOWN")
        sphere = fx.facts(shape="SPHERE", departure=None, departure_slope=None)
        self.assertCheck(check(sphere, max_departure_um="0", **vr), "PASS", "0")
        self.assertCheck(check(sphere, max_departure_slope_um_per_mm="0.1", **vr), "PASS", "0")

    def test_departure_reference_minimax_sphere(self):
        """The VERTEX_AND_RIM departure bounds the minimax-sphere departure from above: at or below the limit it
        passes, above it the minimax departure may still meet it; the departure slope has no such bound."""

        f = fx.facts(departure=65.9, departure_slope=28.5)
        mm = {"departure_reference": "MINIMAX_SPHERE"}
        self.assertCheck(check(f, max_departure_um="66", **mm), "PASS", "65.9")
        self.assertCheck(check(f, max_departure_um="50", **mm), "UNKNOWN")
        self.assertCheck(check(f, max_departure_slope_um_per_mm="30", **mm), "UNKNOWN")
        self.assertCheck(check(f, max_departure_slope_um_per_mm="10", **mm), "UNKNOWN")
        sphere = fx.facts(shape="SPHERE", departure=None, departure_slope=None)
        self.assertCheck(check(sphere, max_departure_um="1", **mm), "PASS", "0")
        self.assertCheck(check(sphere, max_departure_slope_um_per_mm="0.1", **mm), "PASS", "0")

    def test_departure_reference_unstated(self):
        f = fx.facts(departure=1.0, departure_slope=0.1)
        for envelope in ({"departure_reference": "UNSTATED"}, {}):
            with self.subTest(envelope=envelope):
                self.assertCheck(check(f, max_departure_um="10", **envelope), "UNKNOWN")
                self.assertCheck(check(f, max_departure_um="0.5", **envelope), "UNKNOWN")
                self.assertCheck(check(f, max_departure_slope_um_per_mm="0.3", **envelope), "UNKNOWN")
                plane = fx.facts(shape="PLANE", departure=None, departure_slope=None, vertex_radius=None)
                self.assertCheck(check(plane, max_departure_um="10", **envelope), "PASS", "0")

    def test_inflections(self):
        self.assertCheck(check(fx.facts(), inflection_allowed=False), "PASS", 0)
        failed = check(fx.facts(inflections=(12.5,)), inflection_allowed=False)
        self.assertCheck(failed, "FAIL", 1)
        self.assertIn("12.5", failed["note"])
        self.assertCheck(check(fx.facts(inflections=(12.5,)), inflection_allowed=True), "PASS", 1)
        self.assertCheck(check(fx.facts(state="UNRESOLVED"), inflection_allowed=False), "UNKNOWN")
        self.assertCheck(check(fx.facts(shape="SPHERE", state="UNRESOLVED"), inflection_allowed=False), "PASS", 0)

    def test_bounded_facts_decide_only_on_their_conservative_side(self):
        bounded = "BOUNDED"
        # an inflection count interval: FAIL once one is proven, PASS only when none is possible
        self.assertCheck(check(fx.facts(state=bounded, inflection_count=(0, 1)), inflection_allowed=False),
                         "UNKNOWN", 0)
        self.assertCheck(check(fx.facts(state=bounded, inflection_count=(0, None)), inflection_allowed=False),
                         "UNKNOWN")
        self.assertCheck(check(fx.facts(state=bounded, inflections=(3.0,), inflection_count=(1, None)),
                               inflection_allowed=False), "FAIL")
        self.assertCheck(check(fx.facts(state=bounded, inflection_count=(0, 2)), inflection_allowed=True), "PASS")
        # a sag range with a certified bound
        ranged = fx.facts(state=bounded, sag=2.0, sag_range=2.0, sag_range_bound=2.5)
        self.assertCheck(check(ranged, max_sag_mm="2.2"), "UNKNOWN")
        self.assertCheck(check(ranged, max_sag_mm="3"), "PASS")
        self.assertCheck(check(ranged, max_sag_mm="1.9"), "FAIL")
        # a form whose curvature sign was not decided
        self.assertCheck(check(fx.facts(state=bounded, form=None), forms="CONVEX|CONCAVE|MIXED|PLANO"), "UNKNOWN")
        # a bounded state does not hide the exact facts
        self.assertCheck(check(fx.facts(state=bounded, slope=17.79), max_slope_deg="40"), "PASS")
        # unresolved facts leave the sag range open too
        self.assertCheck(check(fx.facts(state="UNRESOLVED"), max_sag_mm="10"), "UNKNOWN")

    def test_sag(self):
        self.assertCheck(check(fx.facts(sag=-3.054), max_sag_mm="3.1"), "PASS", "3.054")
        self.assertCheck(check(fx.facts(sag=3.054), max_sag_mm="3"), "FAIL")
        self.assertCheck(check(fx.facts(), requires=["max_sag_mm"]), "UNKNOWN")
        # the depth over the domain, not the rim sag: a profile turning back towards its vertex
        self.assertCheck(check(fx.facts(sag=0.5, sag_range=2.0), max_sag_mm="1"), "FAIL", "2")

    def test_unreadable_limit_is_unknown(self):
        self.assertCheck(check(fx.facts(), max_sag_mm="several"), "UNKNOWN")

    def test_verdicts(self):
        envelope = {"max_slope_deg": "40", "max_departure_um": "50", "departure_reference": "VERTEX_AND_RIM"}
        self.assertEqual(dft.check_method(fx.method("M", **envelope), fx.facts(), Decimal(36))["verdict"],
                         "INFEASIBLE")
        envelope = {"max_slope_deg": "10", "requires": ["max_sag_mm"]}
        self.assertEqual(dft.check_method(fx.method("M", **envelope), fx.facts(), Decimal(36))["verdict"],
                         "INFEASIBLE", "a failure outweighs an unknown")
        envelope = {"max_slope_deg": "40", "requires": ["max_sag_mm"]}
        self.assertEqual(dft.check_method(fx.method("M", **envelope), fx.facts(), Decimal(36))["verdict"],
                         "UNDETERMINED")

    def test_uncertainty_qualification(self):
        cases = [(fx.qualified_u(), True), (fx.qualified_u(basis="SUPPLIER_STATED"), True),
                 (fx.qualified_u(basis="REPEATABILITY"), False), (fx.qualified_u(k="0"), False),
                 (fx.qualified_u(unit="um/mm"), False)]
        for uncertainty, qualified in cases:
            with self.subTest(uncertainty=uncertainty):
                candidate = dft.check_method(fx.method("M", uncertainty=uncertainty), fx.facts(), Decimal(36))
                self.assertEqual(candidate["uncertainty"]["qualified"], qualified)
        self.assertIsNone(dft.check_method(fx.method("M"), fx.facts(), Decimal(36))["uncertainty"])


class ExampleTests(unittest.TestCase):
    """The DFM-vs-DFT example: S1 convex conic R0 50, k -3, CA Ø36, outline Ø40, CT 6. Its geometry is ordinary to
    make; its form requirement of 31.6 nm PV over the clear aperture cannot be verified by a standard method."""

    def measure(self, pv="31.6", unit="nm", **kwargs):
        methods = kwargs.pop("methods", None) or fx.example_methods(**kwargs)
        surfaces = {"S1": form(pv, unit)} if pv is not None else None
        return by_key(run([fx.conic_example()], surfaces, methods))

    def test_methods_and_counts(self):
        found = self.measure(profilometer_u=fx.qualified_u())
        standard = found[("form_test_methods_standard_count", "L1/S1@CLEAR")]
        self.assertEqual((standard.state, standard.value), ("EXACT", Decimal(1)))
        self.assertEqual(standard.details["counted"], ["PROFILOMETER"])
        any_count = found[("form_test_methods_any_count", "L1/S1@CLEAR")]
        self.assertEqual((any_count.state, any_count.value), ("EXACT", Decimal(2)))
        self.assertEqual(any_count.details["counted"], ["CGH", "PROFILOMETER"])
        methods = candidates(standard)
        self.assertEqual({k: v["verdict"] for k, v in methods.items()},
                         {"STITCH": "INFEASIBLE", "NON-NULL": "INFEASIBLE", "PROFILOMETER": "FEASIBLE",
                          "CGH": "FEASIBLE"})
        stitch = {c["predicate"]: c for c in methods["STITCH"]["checks"]}["max_departure_um"]
        self.assertEqual(stitch["result"], "FAIL")
        self.assertAlmostEqual(float(stitch["actual"]["value"]), 65.8778, places=3)
        self.assertEqual(stitch["required"], "<= 50")
        non_null = {c["predicate"]: c for c in methods["NON-NULL"]["checks"]}["max_departure_slope_um_per_mm"]
        self.assertEqual(non_null["result"], "FAIL")
        self.assertAlmostEqual(float(non_null["actual"]["value"]), 28.5177, places=3)
        slope = {c["predicate"]: c for c in methods["PROFILOMETER"]["checks"]}["max_slope_deg"]
        self.assertAlmostEqual(float(slope["actual"]["value"]), 17.7870, places=3)
        self.assertEqual(standard.subject.as_dict(), {"kind": "SURFACE", "id": "L1/S1@CLEAR", "element_id": "L1",
                                                      "surface_id": "S1", "domain": "CLEAR"})
        self.assertEqual(standard.context["domain"], "CLEAR")
        self.assertEqual(standard.context["test_diameter_mm"], Decimal(36))
        self.assertEqual(standard.context["surface_shape"], "CONIC")
        self.assertEqual(standard.context["surface_form"], "CONVEX")
        self.assertEqual(standard.context["characteristic"], "SURFACE_FORM")

    def test_ratio_with_a_qualified_profilometer(self):
        ratio = self.measure(profilometer_u=fx.qualified_u())[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual(ratio.state, "EXACT")
        self.assertEqual(Fraction(ratio.value).limit_denominator(10**6), Fraction(316, 3000))
        self.assertLess(ratio.value, 4)
        self.assertEqual(ratio.details["ratio"]["method_id"], "PROFILOMETER")
        self.assertEqual(ratio.details["ratio"]["k"], "2")
        self.assertIn("k = 2", ratio.message)

    def test_ratio_units_convert_exactly(self):
        ratio = self.measure(pv="0.0316", unit="um", profilometer_u=fx.qualified_u("0.15", "um"))
        value = ratio[("form_test_uncertainty_ratio", "L1/S1@CLEAR")].value
        self.assertEqual(Fraction(value).limit_denominator(10**6), Fraction(316, 3000))

    def test_ratio_without_a_qualified_uncertainty(self):
        ratio = self.measure()[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual((ratio.state, ratio.reason), ("MISSING_INPUT", "NO_QUALIFIED_UNCERTAINTY"))
        self.assertIsNone(ratio.value)
        repeatability = fx.qualified_u("20", basis="REPEATABILITY")
        ratio = self.measure(profilometer_u=repeatability)[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual(ratio.reason, "NO_QUALIFIED_UNCERTAINTY", "a repeatability is no expanded uncertainty")

    def test_ratio_with_a_loose_requirement(self):
        ratio = self.measure(pv="5000", profilometer_u=fx.qualified_u())[("form_test_uncertainty_ratio",
                                                                           "L1/S1@CLEAR")]
        self.assertEqual(Fraction(ratio.value).limit_denominator(10**6), Fraction(50, 3))
        self.assertGreaterEqual(ratio.value, 4)

    def test_line_profile_is_not_areal(self):
        found = self.measure(profilometer_u=fx.qualified_u(), profilometer_coverage="LINE_PROFILE")
        self.assertEqual(found[("form_test_methods_standard_count", "L1/S1@CLEAR")].value, Decimal(0))
        self.assertEqual(found[("form_test_methods_any_count", "L1/S1@CLEAR")].value, Decimal(1))
        ratio = found[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual((ratio.state, ratio.reason), ("MISSING_INPUT", "NO_QUALIFIED_UNCERTAINTY"))
        self.assertEqual(candidates(ratio)["PROFILOMETER"]["verdict"], "FEASIBLE")

    def test_no_feasible_method(self):
        methods = fx.example_methods()[:2]
        ratio = self.measure(methods=methods)[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual((ratio.state, ratio.reason), ("MISSING_INPUT", "NO_FEASIBLE_METHOD"))

    def test_undetermined_methods_bound_counts_and_ratio(self):
        methods = fx.example_methods(profilometer_u=fx.qualified_u()) + [
            fx.method("STITCH-2", coverage="STITCHED_AREAL", requires=["max_departure_um"],
                      uncertainty=fx.qualified_u("3"))]
        found = self.measure(methods=methods)
        standard = found[("form_test_methods_standard_count", "L1/S1@CLEAR")]
        self.assertEqual((standard.state, standard.value, standard.lower, standard.upper),
                         ("BOUNDED", Decimal(1), Decimal(1), Decimal(2)))
        self.assertEqual(standard.details["undetermined"], ["STITCH-2"])
        ratio = found[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual(ratio.state, "BOUNDED")
        self.assertEqual(Fraction(ratio.upper).limit_denominator(10**6), Fraction(316, 60))
        self.assertEqual(ratio.lower, ratio.value)
        only_undetermined = [methods[-1]]
        ratio = self.measure(methods=only_undetermined)[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual((ratio.state, ratio.reason), ("UNRESOLVED", "METHOD_FEASIBILITY_UNDETERMINED"))

    def test_no_requirement_text_and_indication(self):
        found = self.measure(pv=None, profilometer_u=fx.qualified_u())
        ratio = found[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual((ratio.state, ratio.reason), ("NOT_APPLICABLE", "NO_FORM_REQUIREMENT"))
        count = found[("form_test_methods_standard_count", "L1/S1@CLEAR")]
        self.assertEqual(count.value, Decimal(1), "counts are measured over the clear aperture by default")
        self.assertEqual(count.details["test_domain"], {"kind": "CLEAR_APERTURE", "source": "default",
                                                        "diameter_mm": "36"})
        methods = fx.example_methods(profilometer_u=fx.qualified_u())
        found = by_key(run([fx.conic_example()], {"S1": {"form": {"text": "3/ -(0.1)"}}}, methods))
        ratio = found[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual((ratio.state, ratio.reason), ("MISSING_INPUT", "UNINTERPRETED_DECLARATION"))
        self.assertIn("'3/ -(0.1)'", ratio.message)
        spec = spec_document({"schema": "os-optics-kit.lens-spec", "schema_version": 1,
                              "defaults": {"surfaces": {"*": {"form": "3/ -(0.1)"}}}})
        found = by_key(run([fx.conic_example()], None, methods, spec=spec))
        ratio = found[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        in_nm = self.measure(pv="27.3035", profilometer_u=fx.qualified_u())[
            ("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual((ratio.state, ratio.value), ("EXACT", in_nm.value), "0.1 x 546.07 nm / 2 = 27.3035 nm")
        self.assertIn("0.1 fringe spacings of 546.07 nm / 2 = 27.3035 nm PV", ratio.conversion)
        self.assertEqual(found[("form_test_methods_standard_count", "L1/S1@CLEAR")].state, "EXACT")

    def test_no_methods(self):
        found = by_key(run([fx.conic_example()], {"S1": form("31.6")}, [
            fx.method("CENTERING", characteristics=("CENTERING",))]))
        for metric in dft.METRICS:
            m = found[(metric.metric_id, "L1/S1@CLEAR")]
            self.assertEqual((m.state, m.reason), ("MISSING_INPUT", "NO_TEST_METHODS"))

    def test_plane_back_surface(self):
        found = self.measure(profilometer_u=fx.qualified_u())
        back = candidates(found[("form_test_methods_any_count", "L1/S2@CLEAR")])
        self.assertEqual(back["CGH"]["verdict"], "INFEASIBLE", "CGH lists conics and aspheres only")
        self.assertEqual({k: v["verdict"] for k, v in back.items() if k != "CGH"},
                         {"STITCH": "FEASIBLE", "NON-NULL": "FEASIBLE", "PROFILOMETER": "FEASIBLE"})
        self.assertEqual(found[("form_test_methods_any_count", "L1/S2@CLEAR")].context["surface_form"], "PLANO")


class SphereTests(unittest.TestCase):
    """A Fizeau interferometer with transmission spheres: the fastest sphere (R-number) and the longest convex radius
    (working distance) bound what it can test."""

    FIZEAU = fx.method("FIZEAU-TS", shapes=["SPHERE", "PLANE"], min_r_number=Decimal("0.75"),
                       max_convex_radius_mm=Decimal("100"), max_test_diameter_mm=Decimal("100"),
                       uncertainty=fx.qualified_u("10"))

    def verdict(self, part, surface_id="S1"):
        found = by_key(run([part], {surface_id: form("63")}, [self.FIZEAU]))
        count = found[("form_test_methods_standard_count", f"L1/{surface_id}@CLEAR")]
        return candidates(count)["FIZEAU-TS"], count, found

    def test_ordinary_sphere(self):
        candidate, count, found = self.verdict(fx.sphere_part(radius="50", clear="11"))
        self.assertEqual(candidate["verdict"], "FEASIBLE")
        checks = {c["predicate"]: c for c in candidate["checks"]}
        self.assertEqual(Fraction(checks["min_r_number"]["actual"]).limit_denominator(10**6), Fraction(50, 22))
        self.assertEqual(count.value, Decimal(1))
        ratio = found[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual(ratio.value, Decimal("3.15"))

    def test_too_fast_sphere(self):
        candidate, count, _ = self.verdict(fx.sphere_part(radius="10", clear="9", outline_radius="9.5"))
        checks = {c["predicate"]: c for c in candidate["checks"]}
        self.assertEqual(checks["min_r_number"]["result"], "FAIL")
        self.assertEqual(count.value, Decimal(0))

    def test_long_convex_and_concave_radius(self):
        candidate, _, _ = self.verdict(fx.sphere_part(radius="300"))
        self.assertEqual({c["predicate"]: c["result"] for c in candidate["checks"]}["max_convex_radius_mm"], "FAIL")
        concave = fx.part(front=fx.surface("S1", lm.FRONT, 0.0, radius="-300", clear="11"),
                          back=fx.surface("S2", lm.BACK, 5.0, clear="11"), outline_radius="12.5")
        candidate, _, _ = self.verdict(concave)
        self.assertEqual(candidate["verdict"], "FEASIBLE")

    def test_plane(self):
        candidate, count, _ = self.verdict(fx.sphere_part(), "S2")
        self.assertEqual(candidate["verdict"], "FEASIBLE")


class DomainTests(unittest.TestCase):
    def test_stated_test_diameter(self):
        found = by_key(run([fx.conic_example()], {"S1": form("100", test_domain={"diameter_mm": "30"})}))
        count = found[("form_test_methods_standard_count", "L1/S1@TEST")]
        self.assertEqual(count.subject.domain, "TEST")
        self.assertEqual(count.context["test_diameter_mm"], Decimal(30))
        self.assertNotIn("domain", count.context)
        self.assertEqual(count.location, {"test_domain": "TEST", "diameter_mm": "30"})
        self.assertNotIn(("form_test_methods_standard_count", "L1/S1@CLEAR"), found)
        stitch = {c["predicate"]: c for c in candidates(count)["STITCH"]["checks"]}["max_departure_um"]
        self.assertLess(float(stitch["actual"]["value"]), 50, "a smaller test domain departs less")

    def test_test_domain_beyond_the_surface(self):
        found = by_key(run([fx.conic_example()], {"S1": form("100", test_domain={"diameter_mm": "40.5"})}))
        for metric in dft.METRICS:
            m = found[(metric.metric_id, "L1/S1@TEST")]
            self.assertEqual((m.state, m.reason), ("OUT_OF_MODEL_SCOPE", "TEST_DOMAIN_BEYOND_SURFACE"))
        own_edge = fx.part(front=fx.surface("S1", lm.FRONT, 0.0, radius="40", clear="9", edge="10"),
                           back=fx.surface("S2", lm.BACK, 4.0, clear="11"), ct="4", outline_radius="12.5")
        found = by_key(run([own_edge], {"S1": form("100", test_domain={"diameter_mm": "22"}),
                                        "S2": form("100", test_domain={"diameter_mm": "22"})}))
        self.assertEqual(found[("form_test_methods_any_count", "L1/S1@TEST")].reason, "TEST_DOMAIN_BEYOND_SURFACE")
        self.assertEqual(found[("form_test_methods_any_count", "L1/S2@TEST")].state, "EXACT")

    def test_rectangular_clear_aperture(self):
        part = fx.part(shape=fx.rectangle("6", "8"),
                       front=fx.surface("S1", lm.FRONT, 0.0, radius="50", clear=fx.rectangle("3", "4")),
                       back=fx.surface("S2", lm.BACK, 5.0, clear=fx.rectangle("3", "4")))
        count = by_key(run([part]))[("form_test_methods_any_count", "L1/S1@CLEAR")]
        self.assertEqual(count.context["test_diameter_mm"], Decimal(10))
        self.assertIn("half diagonal", count.details["test_domain"]["note"])

    def test_unsupported_shapes(self):
        cylinder = fx.part(front=fx.surface("S1", lm.FRONT, 0.0, radius="30", cylinder_axis="X"))
        found = by_key(run([cylinder]))
        m = found[("form_test_uncertainty_ratio", "L1/S1@CLEAR")]
        self.assertEqual((m.state, m.reason), ("OUT_OF_MODEL_SCOPE", "CYLINDRICAL_SURFACE_UNSUPPORTED"))
        self.assertEqual(found[("form_test_methods_any_count", "L1/S2@CLEAR")].state, "EXACT")
        hemisphere = fx.part(front=fx.surface("S1", lm.FRONT, 0.0, radius="8", clear="9"), outline_radius="10")
        m = by_key(run([hemisphere]))[("form_test_methods_standard_count", "L1/S1@CLEAR")]
        self.assertEqual((m.state, m.reason), ("OUT_OF_MODEL_SCOPE", "PROFILE_UNDEFINED_IN_DOMAIN"))

    def test_problem_elements(self):
        problems = (lm.ElementProblem("T1", "THIN_LENS_HAS_NO_BODY", "an ideal thin lens has no glass body"),
                    lm.ElementProblem("Z1", "SURFACE_SHAPE_UNSUPPORTED", "S1 is a Zernike sag", surface_id="S1"))
        found = by_key(dft.measure([], problems, {}, fx.example_methods()))
        self.assertEqual(len(found), 6)
        self.assertEqual(found[("form_test_uncertainty_ratio", "T1/*")].reason, "THIN_LENS_HAS_NO_BODY")
        self.assertEqual(found[("form_test_methods_any_count", "Z1/S1")].state, "OUT_OF_MODEL_SCOPE")

    def test_unresolved_facts_make_methods_undetermined(self):
        def unresolved_facts(surface, element_id, domain, radius):
            return fx.facts(state="UNRESOLVED", reason="SAMPLING_DISAGREES", radius=float(radius))

        found = by_key(run([fx.conic_example()], {"S1": form("31.6")},
                           fx.example_methods(profilometer_u=fx.qualified_u()), facts=unresolved_facts))
        count = found[("form_test_methods_standard_count", "L1/S1@CLEAR")]
        self.assertEqual((count.state, count.lower, count.upper), ("BOUNDED", Decimal(0), Decimal(3)))
        self.assertEqual({k: v["verdict"] for k, v in candidates(count).items()},
                         {"STITCH": "UNDETERMINED", "NON-NULL": "UNDETERMINED", "PROFILOMETER": "UNDETERMINED",
                          "CGH": "FEASIBLE"})

    def test_deterministic_and_json_safe(self):
        args = ([fx.conic_example()], {"S1": form("31.6")}, fx.example_methods(profilometer_u=fx.qualified_u()))
        first = run(*args)
        self.assertEqual(first, run(*args))
        for m in first:
            json.dumps(m.details, sort_keys=True)
            json.dumps(m.location, sort_keys=True)


def sphere_facts(radius: float, diameter: float, form_: str) -> model.SurfaceFacts:
    """Exact facts of a sphere of |R| ``radius`` over a test domain of ``diameter``."""

    import math

    half = diameter / 2
    sag = radius - math.sqrt(radius * radius - half * half)
    return fx.facts(shape="SPHERE", form=form_, vertex_radius=radius, departure=None, departure_slope=None,
                    slope=math.degrees(math.asin(half / radius)), sag=sag, radius=half)


def bundled_method(method_id: str) -> dict:
    from os_optics_kit.dfx import profile as pf

    return pf.load().by_id("methods")[method_id]


class ConfigurationTests(unittest.TestCase):
    """A method with configurations is FEASIBLE only when one configuration satisfies every predicate at once."""

    def sphere(self, radius: str, diameter: str, form_: str) -> dict:
        method = bundled_method("FIZEAU_NULL_SPHERE")
        return dft.check_method(method, sphere_facts(float(radius), float(diameter), form_), Decimal(diameter),
                                vertex_radius_mm=Decimal(radius), convex=form_ == "CONVEX", radius_known=True)

    def assert_covered_by_its_configuration(self, candidate: dict, radius: str, diameter: str, convex: bool) -> None:
        self.assertEqual(candidate["verdict"], "FEASIBLE")
        chosen = {c["configuration_id"]: c for c in candidate["configurations"]}[candidate["configuration_id"]]
        self.assertEqual(chosen["verdict"], "FEASIBLE")
        self.assertEqual({c["result"] for c in chosen["checks"]}, {"PASS"})
        envelope = {c["configuration_id"]: c for c in bundled_method("FIZEAU_NULL_SPHERE")["configurations"]}[
            candidate["configuration_id"]]["envelope"]
        self.assertLessEqual(Decimal(envelope["min_r_number"]), Decimal(radius) / Decimal(diameter))
        self.assertGreaterEqual(Decimal(envelope["max_r_number"]), Decimal(radius) / Decimal(diameter))
        if convex:
            self.assertGreaterEqual(Decimal(envelope["max_convex_radius_mm"]), Decimal(radius))

    def test_pooled_fizeau_sphere_is_not_feasible(self):
        """R 80, D 100 convex: the fastest sphere's cone but the slowest sphere's working distance."""

        candidate = self.sphere("80", "100", "CONVEX")
        self.assertNotEqual(candidate["verdict"], "FEASIBLE")
        self.assertIsNone(candidate["configuration_id"])
        self.assertTrue(all(c["verdict"] != "FEASIBLE" for c in candidate["configurations"]))
        # R 300, D 100 convex: every pooled limit holds, no one sphere has both the cone and the working distance
        self.assertNotEqual(self.sphere("300", "100", "CONVEX")["verdict"], "FEASIBLE")

    def test_sphere_covered_by_one_configuration(self):
        self.assert_covered_by_its_configuration(self.sphere("50", "25", "CONVEX"), "50", "25", True)
        self.assert_covered_by_its_configuration(self.sphere("200", "50", "CONCAVE"), "200", "50", False)

    def test_verdict_over_configurations(self):
        f = fx.facts(slope=17.79)
        def method(*configs: dict, **envelope) -> dict:
            m = fx.method("M", **envelope)
            m["configurations"] = [{"configuration_id": f"C{i}", "title": f"C{i}", "envelope": c,
                                    "source_refs": [f"src-c{i}"]} for i, c in enumerate(configs)]
            return m

        fail, unknown, ok = {"max_slope_deg": "10"}, {"requires": ["max_sag_mm"]}, {"max_slope_deg": "20"}
        self.assertEqual(dft.check_method(method(fail, fail), f, Decimal(36))["verdict"], "INFEASIBLE")
        self.assertEqual(dft.check_method(method(fail, unknown), f, Decimal(36))["verdict"], "UNDETERMINED")
        feasible = dft.check_method(method(fail, unknown, ok), f, Decimal(36))
        self.assertEqual((feasible["verdict"], feasible["configuration_id"]), ("FEASIBLE", "C2"))
        self.assertEqual([c["verdict"] for c in feasible["configurations"]], ["INFEASIBLE", "UNDETERMINED", "FEASIBLE"])
        self.assertIn("src-c2", feasible["source_refs"])
        # a configuration's key replaces the method's; the method's other keys still apply to every configuration
        self.assertEqual(dft.check_method(method(ok, max_slope_deg="10"), f, Decimal(36))["verdict"], "FEASIBLE")
        self.assertEqual(dft.check_method(method(ok, max_test_diameter_mm="30"), f, Decimal(36))["verdict"],
                         "INFEASIBLE")
        # requires: the union of the method's and the configuration's
        self.assertEqual(dft.check_method(method(ok, requires=["max_sag_mm"]), f, Decimal(36))["verdict"],
                         "UNDETERMINED")

    def test_reported_configuration_is_the_slowest_feasible_cone(self):
        """Of several FEASIBLE configurations the report names the one with the largest min_r_number (the sphere
        whose cone is closest to the surface's R-number); ties and configurations without one keep profile order."""

        f = fx.facts(shape="SPHERE", departure=None, departure_slope=None)  # R 50 over a 36 mm domain: R/# 1.39

        def chosen(*envelopes: dict) -> str:
            m = fx.method("M")
            m["configurations"] = [{"configuration_id": f"C{i}", "title": f"C{i}", "envelope": e}
                                   for i, e in enumerate(envelopes)]
            candidate = dft.check_method(m, f, Decimal(36))
            self.assertEqual(candidate["checks_of"], candidate["configuration_id"])
            return candidate["configuration_id"]

        self.assertEqual(chosen({"min_r_number": "0.75"}, {"min_r_number": "1.0"}, {"min_r_number": "1.5"}), "C1")
        self.assertEqual(chosen({"min_r_number": "1.0"}, {"min_r_number": "0.75"}), "C0")
        self.assertEqual(chosen({}, {"min_r_number": "0.5"}), "C1")
        self.assertEqual(chosen({"min_r_number": "1"}, {"min_r_number": "1.0"}), "C0")

    def test_long_radius_is_beyond_every_stock_sphere(self):
        """A concave R 100 m or R 3 m over D 50 mm fills a tiny part of every stock sphere's pupil, beyond the 6X zoom
        (Zygo): no stock configuration is FEASIBLE. Zygo's converger/diverger band (R/# 11-50) is undetermined."""

        for radius in ("100000", "3000"):
            candidate = self.sphere(radius, "50", "CONCAVE")
            self.assertEqual(candidate["verdict"], "INFEASIBLE", radius)
            for configuration in candidate["configurations"]:
                results = {c["predicate"]: c["result"] for c in configuration["checks"]}
                self.assertEqual(results["max_r_number"], "FAIL", (radius, configuration["configuration_id"]))
        slow = self.sphere("1250", "50", "CONCAVE")
        self.assertEqual(slow["verdict"], "UNDETERMINED")
        self.assertIsNone(slow["configuration_id"])

    def test_long_radius_gives_no_ratio(self):
        """The V2 repro: a qualified sphere U on the bundled Fizeau method gave T/(2U) 8.33 for a concave R 100 m."""

        method = dict(bundled_method("FIZEAU_NULL_SPHERE"),
                      expanded_uncertainty=fx.qualified_u("30", applies_to={"surface_shape": "SPHERE",
                                                                             "test_diameter_mm": "[0,102]"}))
        part = fx.part(front=fx.surface("S1", lm.FRONT, 0.0, radius="-100000", clear="25"),
                       back=fx.surface("S2", lm.BACK, 5.0, clear="25"), outline_radius="27")
        ratio = by_key(run([part], {"S1": form("0.5", "um")}, [method]))[("form_test_uncertainty_ratio",
                                                                           "L1/S1@CLEAR")]
        self.assertEqual((ratio.state, ratio.value), ("MISSING_INPUT", None))
        self.assertEqual(ratio.reason, "NO_FEASIBLE_METHOD")

    def test_cone_and_working_distance_bound_the_test_diameter(self):
        """The cone at the part's radius bounds the aperture, not the 102 mm beam: a concave part beyond focus can be
        larger than the beam. The F/3.3 cone is beam-limited (EFL / 102 mm), slower than its nominal f-number; the
        4 inch F/2.4 sphere covers convex R 250 over 100 mm."""

        self.assert_covered_by_its_configuration(self.sphere("500", "120", "CONCAVE"), "500", "120", False)
        self.assert_covered_by_its_configuration(self.sphere("250", "100", "CONVEX"), "250", "100", True)
        self.assertNotEqual(self.sphere("336", "101.8", "CONVEX")["verdict"], "FEASIBLE")

    def test_reported_sphere_is_the_slowest_that_covers(self):
        candidate = self.sphere("200", "50", "CONCAVE")
        envelopes = {c["configuration_id"]: c["envelope"] for c in bundled_method("FIZEAU_NULL_SPHERE")["configurations"]}
        feasible = [c["configuration_id"] for c in candidate["configurations"] if c["verdict"] == "FEASIBLE"]
        self.assertGreater(len(feasible), 1)
        slowest = max(Decimal(envelopes[c]["min_r_number"]) for c in feasible)
        self.assertEqual(Decimal(envelopes[candidate["configuration_id"]]["min_r_number"]), slowest)

    def test_optimax_box_is_at_best_undetermined(self):
        """The non-null box (departure from an unstated sphere, bound depending on diameter) decides no asphere."""

        method = bundled_method("FIZEAU_NONNULL_MILD_ASPHERE")
        mild = fx.facts(departure=2.0, departure_slope=0.05, slope=5.0, radius=25.0)
        candidate = dft.check_method(method, mild, Decimal(50))
        self.assertEqual(candidate["verdict"], "UNDETERMINED")
        departure = {c["predicate"]: c["result"] for c in candidate["checks"]}
        self.assertEqual((departure["max_departure_um"], departure["max_departure_slope_um_per_mm"]),
                         ("UNKNOWN", "UNKNOWN"))


class StitchingTests(unittest.TestCase):
    """Sphere-based subaperture stitching: each subaperture of a curved part needs a transmission sphere, and no
    source states the sphere set."""

    def check(self, radius: str | None, diameter: str, form_: str) -> dict:
        method = bundled_method("STITCH_SUBAPERTURE_MILD")
        if radius is None:
            facts = fx.facts(shape="PLANE", form="PLANO", vertex_radius=None, departure=None, departure_slope=None,
                             slope=0.0, sag=0.0, radius=float(diameter) / 2)
            return dft.check_method(method, facts, Decimal(diameter), radius_known=True)
        return dft.check_method(method, sphere_facts(float(radius), float(diameter), form_), Decimal(diameter),
                                vertex_radius_mm=Decimal(radius), convex=form_ == "CONVEX", radius_known=True)

    def test_curved_parts_are_not_feasible_without_a_sphere_set(self):
        for radius, diameter, form_ in (("5000", "150", "CONVEX"), ("80", "100", "CONVEX"),
                                        ("100000", "50", "CONCAVE"), ("100.5", "200", "CONVEX")):
            with self.subTest(radius=radius, diameter=diameter, form=form_):
                candidate = self.check(radius, diameter, form_)
                self.assertEqual(candidate["verdict"], "UNDETERMINED")
                self.assertIn("UNKNOWN", {c["result"] for c in candidate["checks"]})

    def test_flat_parts_stay_feasible(self):
        candidate = self.check(None, "150", "PLANO")
        self.assertEqual(candidate["verdict"], "FEASIBLE")
        self.assertIsNotNone(candidate["configuration_id"])
        self.assertEqual(self.check(None, "250", "PLANO")["verdict"], "INFEASIBLE")


class ApplicabilityTests(unittest.TestCase):
    """A qualified expanded uncertainty gives a number only for surfaces it is stated to apply to."""

    CONTEXT = {"surface_shape": "CONIC", "surface_form": "CONVEX", "test_diameter_mm": Decimal(36),
               "material": "N-BK7", "domain": "CLEAR"}

    def state(self, **uncertainty) -> str:
        return dft.applicability(uncertainty, self.CONTEXT, "A1", "S1")["state"]

    def test_states(self):
        self.assertEqual(self.state(applies_to={"surface_shape": "CONIC|EVEN_ASPHERE", "test_diameter_mm": "[0,40]"}),
                         "APPLICABLE")
        self.assertEqual(self.state(applies_to={"surface_shape": "PLANE", "test_diameter_mm": "[0,20]"}),
                         "NOT_APPLICABLE")
        self.assertEqual(self.state(applies_to={"surface_shape": "CONIC", "test_diameter_mm": "[0,20]"}),
                         "NOT_APPLICABLE")
        self.assertEqual(self.state(applies_to={"clear_diameter_mm": "[0,40]"}), "UNKNOWN")
        self.assertEqual(self.state(applies_to={"clear_diameter_mm": "[0,40]", "surface_shape": "PLANE"}),
                         "NOT_APPLICABLE", "a failing predicate decides over a missing attribute")
        self.assertEqual(self.state(), "UNBOUND")
        self.assertEqual(self.state(conditions="Only qualified for flat surfaces up to diameter 20 mm."), "UNBOUND")

    def test_subjects(self):
        self.assertEqual(self.state(subjects=["A1"]), "APPLICABLE")
        self.assertEqual(self.state(subjects=["A2", "A1/S1"]), "APPLICABLE")
        self.assertEqual(self.state(subjects=["A1/S2"]), "NOT_APPLICABLE")
        self.assertEqual(self.state(subjects=["A2"]), "NOT_APPLICABLE")
        self.assertEqual(self.state(subjects=["A1"], applies_to={"surface_shape": "PLANE"}), "NOT_APPLICABLE")


class ApplicableRatioTests(unittest.TestCase):
    """The ratio on the conic example (T 31.6 nm PV, a feasible profilometer, U 150 nm) by the uncertainty's
    applicability."""

    def ratio(self, uncertainty: dict | None = None, *, extra: list | None = None, surfaces=None):
        methods = fx.example_methods(profilometer_u=uncertainty) + list(extra or [])
        return by_key(run([fx.conic_example()], surfaces or {"S1": form("31.6")}, methods))[
            ("form_test_uncertainty_ratio", "L1/S1" + ("@TEST" if surfaces else "@CLEAR"))]

    def test_matching_applies_to_gives_the_ratio(self):
        ratio = self.ratio(fx.qualified_u(applies_to={"surface_shape": "CONIC|EVEN_ASPHERE",
                                                      "test_diameter_mm": "[0,40]"}))
        self.assertEqual(ratio.state, "EXACT")
        self.assertEqual(Fraction(ratio.value).limit_denominator(10**6), Fraction(316, 3000))

    def test_not_applicable_or_unbound_is_not_numeric(self):
        for uncertainty, reason in ((fx.qualified_u(applies_to={"surface_shape": "PLANE", "test_diameter_mm": "[0,20]"}),
                                     "UNCERTAINTY_NOT_APPLICABLE"),
                                    (fx.qualified_u(applies_to=None, subjects=["L2"]), "UNCERTAINTY_NOT_APPLICABLE"),
                                    (fx.qualified_u(applies_to=None), "UNCERTAINTY_UNBOUND")):
            with self.subTest(reason=reason):
                ratio = self.ratio(uncertainty)
                self.assertEqual((ratio.state, ratio.reason, ratio.value), ("MISSING_INPUT", reason, None))

    def test_subjects_binding(self):
        self.assertEqual(self.ratio(fx.qualified_u(applies_to=None, subjects=["L1/S1"])).state, "EXACT")
        self.assertEqual(self.ratio(fx.qualified_u(applies_to=None, subjects=["L1/S2"])).state, "MISSING_INPUT")

    def test_unknown_applicability_bounds_or_unresolves(self):
        # a stated test diameter: the measurement states no domain, so an applies_to on domain cannot be decided
        surfaces = {"S1": form("31.6", test_domain={"diameter_mm": "30"})}
        unknown = fx.qualified_u("100", applies_to={"domain": "CLEAR"})
        ratio = self.ratio(unknown, surfaces=surfaces)
        self.assertEqual((ratio.state, ratio.reason), ("UNRESOLVED", "UNCERTAINTY_APPLICABILITY_UNKNOWN"))
        applicable = fx.method("PROFILOMETER-2", shapes=fx.ALL_SHAPES, uncertainty=fx.qualified_u("300"))
        ratio = self.ratio(unknown, surfaces=surfaces, extra=[applicable])
        self.assertEqual((ratio.state, ratio.reason), ("BOUNDED", "UNCERTAINTY_APPLICABILITY_UNKNOWN"))
        self.assertEqual(ratio.details["ratio"]["method_id"], "PROFILOMETER-2")
        self.assertLess(ratio.lower, ratio.upper)


def conic_project() -> dict:
    from tests import lens_export_fixtures as lx

    model_ = lx.sequence("A1", "Convex conic R50 k-3", [
        lx.surface("S1", "0", clear="18", radius="50", conic="-3"),
        lx.surface("S2", "6", clear="18"),
    ], ["N-BK7"], edge="20")
    return lx.project([lx.source(), lx.component("A1", "A1", 0.0)], [model_], [lx.observation("image", 120.0, 25.0)])


@requires_engine
class EngineTests(unittest.TestCase):
    def selection(self, document, requested=()):
        from os_optics_kit.cad import lens_source

        with TempDir() as tmp:
            return lens_source.read_selection(fx.write_json(tmp, "p.json", document), list(requested),
                                              all_lenses=True)

    def test_conic_example_from_a_project(self):
        selection = self.selection(conic_project())
        doc = parse(fx.requirements({"A1": {"surfaces": {"S1": form("31.6")}}}))
        rq.check_part_keys(doc, selection.lens_ids)
        found = by_key(dft.measure(selection.parts, selection.problems, rq.for_parts(selection.parts, doc),
                                   fx.example_methods(profilometer_u=fx.qualified_u())))
        self.assertEqual(found[("form_test_methods_standard_count", "A1/S1@CLEAR")].value, Decimal(1))
        self.assertEqual(found[("form_test_methods_any_count", "A1/S1@CLEAR")].value, Decimal(2))
        ratio = found[("form_test_uncertainty_ratio", "A1/S1@CLEAR")]
        self.assertEqual(Fraction(ratio.value).limit_denominator(10**6), Fraction(316, 3000))
        self.assertEqual(ratio.context["material"], "N-BK7")
        self.assertEqual(ratio.context["outline_diameter_mm"], Decimal(40))

    def test_several_lenses_project(self):
        from tests import lens_export_fixtures as lx

        selection = self.selection(lx.several_lenses_project())
        found = by_key(dft.measure(selection.parts, selection.problems, rq.for_parts(selection.parts, None),
                                   fx.example_methods()))
        self.assertEqual(found[("form_test_methods_standard_count", "L1/S1@CLEAR")].details["facts"]["state"],
                         "EXACT")
        self.assertEqual(found[("form_test_methods_standard_count", "L3/S1@CLEAR")].context["surface_shape"],
                         "EVEN_ASPHERE")
        cylinder = found[("form_test_methods_any_count", "C1/S1@CLEAR")]
        self.assertEqual((cylinder.state, cylinder.reason), ("OUT_OF_MODEL_SCOPE", "CYLINDRICAL_SURFACE_UNSUPPORTED"))
        self.assertEqual(found[("form_test_methods_any_count", "D1:G2/S3@CLEAR")].state, "EXACT")
        for m in found.values():
            if m.metric_id == "form_test_uncertainty_ratio" and m.state != "OUT_OF_MODEL_SCOPE":
                self.assertEqual(m.reason, "NO_FORM_REQUIREMENT")

    def test_unsupported_project(self):
        from tests import lens_export_fixtures as lx

        selection = self.selection(lx.unsupported_project())
        found = by_key(dft.measure(selection.parts, selection.problems, {}, fx.example_methods()))
        self.assertEqual(found[("form_test_methods_any_count", "Z1/S1")].reason, "SURFACE_SHAPE_UNSUPPORTED")
        self.assertEqual(found[("form_test_methods_any_count", "TR1/S1")].state, "OUT_OF_MODEL_SCOPE")
        self.assertEqual(found[("form_test_methods_any_count", "L1/S1@CLEAR")].state, "EXACT")


if __name__ == "__main__":
    unittest.main()
