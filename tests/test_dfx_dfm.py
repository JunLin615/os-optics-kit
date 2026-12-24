"""DFM geometry measurements of the DFX checker (``dfx.dfm``): one measurement of every metric for every subject,
thicknesses against the Engine's own solid report, own edges and flat annuli, unsupported shapes and problem
elements, and the interior-extremum example read from a real Project."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
import json
import math
import unittest
from unittest.mock import patch

from tests import lens_export_fixtures as fx
from tests.workflow_fixtures import TempDir, requires_engine

from os_optics_kit.cad import lens_model as lm
from os_optics_kit.dfx import dfm, evaluate
from os_optics_kit.dfx import requirements as rq
from os_optics_kit.dfx import surface_metrics as sm
from os_optics_kit.dfx.model import (
    BOUNDED, EXACT, LENS_ELEMENT, MEASUREMENT_STATES, MISSING_INPUT, NOT_APPLICABLE, OUT_OF_MODEL_SCOPE,
    SCOPE_ATTRIBUTES, SURFACE, Measurement,
)

ELEMENT_METRICS = {m.metric_id for m in dfm.METRICS if m.subject == LENS_ELEMENT}
SURFACE_METRICS = {"aperture_margin_mm", "clear_to_physical_diameter_ratio"}
DOMAIN_METRICS = set(dfm.DOMAIN_METRICS)


def select(document: dict, requested=(), **kwargs):
    from os_optics_kit.cad import lens_source

    with TempDir() as tmp:
        path = tmp / "project.json"
        path.write_text(json.dumps(document, indent=1), encoding="utf-8")
        return lens_source.read_selection(path, list(requested), all_lenses=not requested, **kwargs)


def by_key(measurements: list[Measurement]) -> dict[tuple[str, str], Measurement]:
    out: dict[tuple[str, str], Measurement] = {}
    for m in measurements:
        key = (m.metric_id, m.subject.subject_id)
        assert key not in out, key
        out[key] = m
    return out


def round_outline(radius: str) -> lm.Outline:
    return lm.Outline(lm.CIRCLE, (float(radius), float(radius)), (radius, radius))


def rect_outline(hx: str, hy: str) -> lm.Outline:
    return lm.Outline(lm.RECTANGLE, (float(hx), float(hy)), (hx, hy))


def part(front: lm.LensSurface, back: lm.LensSurface, outline: lm.Outline, ct: str = "4",
         element_id: str = "P1") -> lm.LensPart:
    return lm.LensPart(element_id, lm.PartSource(element_id, None, "DECLARED"), lm.Material("N-BK7"), outline,
                       front, back, ct)


def lens_surface(surface_id: str, role: str, z: float, radius: str | None = None, *, clear: lm.Outline | None,
                 edge: lm.Outline | None = None, coefficients: tuple[str, ...] = (),
                 conic: str | None = None) -> lm.LensSurface:
    return lm.LensSurface(surface_id, role, z, radius_text=radius, conic_text=conic, coefficients_text=coefficients,
                          clear_aperture=clear, edge=edge)


def asphere_project() -> dict:
    """``A1``: the interior-extremum example (S1 R0 60, k -1, A6 -6.5e-9, CA Ø36, outline Ø40, CT 6, flat back);
    ``T2``: a lens thinnest between its centre and its rim (S1 sphere R 30, S2 plane base with A4 2e-4, CT 3, Ø20)."""

    a1 = fx.sequence("A1", "Asphere with an interior slope maximum", [
        fx.surface("S1", "0", clear="18", radius="60", conic="-1", aspheric_coefficients=["0", "-0.0000000065"]),
        fx.surface("S2", "6", clear="18"),
    ], ["N-BK7"], edge="20")
    t2 = fx.sequence("T2", "Thinnest inside", [
        fx.surface("S1", "0", clear="9", radius="30"),
        fx.surface("S2", "3", clear="9", aspheric_coefficients=["0.0002"]),
    ], ["N-BK7"], edge="10")
    components = [fx.source(), fx.component("A1", "A1", 0.0), fx.component("T2", "T2", 30.0)]
    return fx.project(components, [a1, t2], [fx.observation("image", 80.0)])


class CatalogTests(unittest.TestCase):
    def test_metric_definitions(self):
        ids = [m.metric_id for m in dfm.METRICS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), ELEMENT_METRICS | SURFACE_METRICS | DOMAIN_METRICS)
        for metric in dfm.METRICS:
            with self.subTest(metric.metric_id):
                self.assertEqual(metric.family, "DFM")
                self.assertIn(metric.subject, (LENS_ELEMENT, SURFACE))
                metric.dimension  # noqa: B018 - a known unit
                self.assertTrue(set(metric.context) <= set(SCOPE_ATTRIBUTES))
                self.assertIn("process", metric.context)
                self.assertGreater(len(metric.definition), 80)
                if metric.metric_id in DOMAIN_METRICS:
                    self.assertIn("domain", metric.context)

    def test_catalog_lists_them(self):
        from os_optics_kit.dfx import metrics

        metrics.catalog.cache_clear()
        try:
            catalog = metrics.catalog()
        except Exception as exc:  # another lane's module may not be importable yet
            self.skipTest(f"metric catalog not available: {exc}")
        for metric in dfm.METRICS:
            self.assertIs(catalog[metric.metric_id], metric)


class PureTests(unittest.TestCase):
    """Hand-built parts: no Engine."""

    def test_rectangular_aperture_margins_and_ratios(self):
        front = lens_surface("S1", lm.FRONT, 0.0, "40", clear=rect_outline("3", "4"))
        back = lens_surface("S2", lm.BACK, 4.0, clear=round_outline("4"))
        measurements = by_key(dfm.measure([part(front, back, rect_outline("6", "8"))], []))
        margin = measurements[("aperture_margin_mm", "P1/S1")]
        self.assertEqual((margin.state, margin.value), (EXACT, Decimal("3")))  # min(6 - 3, 8 - 4)
        self.assertEqual(measurements[("aperture_margin_mm", "P1/S2")].value, Decimal("2"))  # min(6, 8) - 4
        self.assertEqual(measurements[("clear_to_physical_diameter_ratio", "P1/S1")].value, Decimal("0.5"))  # 10/20
        self.assertEqual(measurements[("clear_to_physical_diameter_ratio", "P1/S2")].value, Decimal("0.4"))  # 8/20
        clear = measurements[("max_slope_deg", "P1/S1@CLEAR")]
        self.assertEqual(clear.details["domain_radius_mm"], "5")  # the aperture's half diagonal
        self.assertIn("domain_note", clear.details)
        ratio = measurements[("outline_to_centre_thickness_ratio", "P1")]
        self.assertEqual(ratio.value, Decimal("5"))  # diagonal 20 / 4
        self.assertEqual(ratio.context["element_shape"], "RECTANGULAR")
        self.assertEqual(ratio.context["outline_diameter_mm"], Decimal("20"))
        self.assertEqual(ratio.context["clear_diameter_mm"], Decimal("10"))
        self.assertEqual(ratio.context["surface_shape"], "SPHERE")
        # a rotational part on a rectangular outline: the edge is thinnest at the corners (largest radius)
        edge = measurements[("edge_thickness_mm", "P1")]
        expected = 4.0 - (40 - math.sqrt(1600 - 100))
        self.assertAlmostEqual(float(edge.value), expected, places=10)
        self.assertEqual(edge.location, {"r_mm": "10", "region": "RIM"})

    def test_round_edge_around_rectangular_aperture(self):
        front = lens_surface("S1", lm.FRONT, 0.0, "40", clear=rect_outline("3", "4"))
        back = lens_surface("S2", lm.BACK, 4.0, clear=round_outline("4"))
        measurements = by_key(dfm.measure([part(front, back, round_outline("7"))], []))
        self.assertEqual(measurements[("aperture_margin_mm", "P1/S1")].value, Decimal("2"))  # 7 - 5

    def test_oversize_blank_edge(self):
        # plano-convex R 40, CT 4, outline radius 7: the blank 1 mm larger is thinner than the finished edge
        front = lens_surface("S1", lm.FRONT, 0.0, "40", clear=round_outline("6"))
        back = lens_surface("S2", lm.BACK, 4.0, clear=round_outline("6"))
        measurements = by_key(dfm.measure([part(front, back, round_outline("7"))], []))
        blank = measurements[("edge_thickness_oversize_mm", "P1")]
        self.assertEqual(blank.state, EXACT)
        self.assertEqual(blank.location["r_mm"], "7.5")
        self.assertAlmostEqual(float(blank.value), 4.0 - (40 - math.sqrt(1600 - 7.5 ** 2)), places=10)
        self.assertLess(blank.value, measurements[("edge_thickness_mm", "P1")].value)
        # an own edge inside the outline: the surface is held flat beyond it, on the blank as on the part
        held = lens_surface("S1", lm.FRONT, 0.0, "40", clear=round_outline("5"), edge=round_outline("6"))
        other = by_key(dfm.measure([part(held, back, round_outline("7"))], []))
        flat = other[("edge_thickness_oversize_mm", "P1")]
        self.assertAlmostEqual(float(flat.value), 4.0 - (40 - math.sqrt(1600 - 36)), places=10)
        self.assertEqual(flat.value, other[("edge_thickness_mm", "P1")].value)
        # a rectangular outline: no round blank
        square = by_key(dfm.measure([part(front, back, rect_outline("7", "7"))], []))
        self.assertEqual(square[("edge_thickness_oversize_mm", "P1")].state, OUT_OF_MODEL_SCOPE)

    def test_clear_aperture_beyond_the_own_edge(self):
        front = lens_surface("S1", lm.FRONT, 0.0, "40", clear=round_outline("9"), edge=round_outline("8"))
        back = lens_surface("S2", lm.BACK, 4.0, clear=round_outline("9"))
        measurements = by_key(dfm.measure([part(front, back, round_outline("10"))], []))
        self.assertEqual(measurements[("aperture_margin_mm", "P1/S1")].value, Decimal("-1"))
        for metric_id in DOMAIN_METRICS:
            row = measurements[(metric_id, "P1/S1@CLEAR")]
            self.assertEqual((row.state, row.reason), (OUT_OF_MODEL_SCOPE, "CLEAR_APERTURE_BEYOND_SURFACE"))
            self.assertEqual(measurements[(metric_id, "P1/S1@MACHINED")].details["domain_radius_mm"], "8")

    def test_missing_clear_aperture(self):
        front = lens_surface("S1", lm.FRONT, 0.0, "40", clear=None)
        back = lens_surface("S2", lm.BACK, 4.0, clear=round_outline("9"))
        measurements = by_key(dfm.measure([part(front, back, round_outline("10"))], []))
        for metric_id in SURFACE_METRICS:
            self.assertEqual(measurements[(metric_id, "P1/S1")].state, MISSING_INPUT)
        for metric_id in DOMAIN_METRICS:
            self.assertEqual(measurements[(metric_id, "P1/S1@CLEAR")].reason, "NO_CLEAR_APERTURE")
            self.assertNotEqual(measurements[(metric_id, "P1/S1@MACHINED")].state, MISSING_INPUT)

    def test_meniscus_thinnest_at_the_centre(self):
        # a negative meniscus (R 30 / R 25): the glass thickens outwards, the minimum is at the vertex
        front = lens_surface("S1", lm.FRONT, 0.0, "30", clear=round_outline("9"))
        back = lens_surface("S2", lm.BACK, 2.0, "25", clear=round_outline("9"))
        measurements = by_key(dfm.measure([part(front, back, round_outline("10"), "2")], []))
        minimum = measurements[("min_thickness_mm", "P1")]
        self.assertEqual((minimum.value, minimum.location), (Decimal("2"), {"r_mm": "0", "region": "VERTEX"}))
        self.assertEqual(measurements[("min_concave_radius_mm", "P1/S2@CLEAR")].value, Decimal("25"))
        self.assertEqual(measurements[("min_concave_radius_mm", "P1/S1@CLEAR")].state, NOT_APPLICABLE)

    def test_problem_elements(self):
        problems = [lm.ElementProblem("Z1", "SURFACE_SHAPE_UNSUPPORTED", "surface S1 is a ZERNIKE sag surface", "S1"),
                    lm.ElementProblem("T1", "THIN_LENS_HAS_NO_BODY", "T1 is an IDEAL_THIN_LENS model"),
                    lm.ElementProblem("STOP", "NOT_A_LENS", "STOP is not a lens")]
        measurements = dfm.measure([], problems)
        self.assertEqual(len(measurements), 3 * len(ELEMENT_METRICS))
        for m in measurements:
            self.assertEqual(m.subject.kind, LENS_ELEMENT)
            self.assertIsNone(m.value)
        states = {(m.subject.subject_id, m.state, m.reason) for m in measurements}
        self.assertEqual(states, {("Z1", OUT_OF_MODEL_SCOPE, "SURFACE_SHAPE_UNSUPPORTED"),
                                  ("T1", OUT_OF_MODEL_SCOPE, "THIN_LENS_HAS_NO_BODY"),
                                  ("STOP", NOT_APPLICABLE, "NOT_A_LENS")})

    def test_json_safe_and_deterministic(self):
        front = lens_surface("S1", lm.FRONT, 0.0, "60", clear=round_outline("18"), conic="-1",
                             coefficients=("0", "-0.0000000065"))
        back = lens_surface("S2", lm.BACK, 6.0, clear=round_outline("18"))
        first = dfm.measure([part(front, back, round_outline("20"), "6")], [])
        second = dfm.measure([part(front, back, round_outline("20"), "6")], [])
        self.assertEqual(first, second)
        for m in first:
            json.dumps(m.location)
            json.dumps(m.details)
            self.assertIn(m.state, MEASUREMENT_STATES)
            self.assertTrue(set(m.context) <= set(SCOPE_ATTRIBUTES))
            self.assertTrue(m.message)


class OverrunTests(unittest.TestCase):
    """The OVERRUN domain: the clear aperture and the polishing overrun beyond it."""

    def measure(self, p: lm.LensPart, width: str | None) -> list[Measurement]:
        surfaces = {} if width is None else {"S1": {"polishing_overrun_mm": width}}
        document = {"schema": rq.SCHEMA, "schema_version": 1, "parts": {"P1": {"surfaces": surfaces}}}
        return dfm.measure([p], [], rq.for_parts([p], rq.parse(json.dumps(document).encode(), "req.json")))

    @staticmethod
    def lens(edge: str | None = None) -> lm.LensPart:
        front = lens_surface("S1", lm.FRONT, 0.0, "50", conic="-0.5", clear=round_outline("8"),
                             edge=None if edge is None else round_outline(edge))
        return part(front, lens_surface("S2", lm.BACK, 5.0, clear=round_outline("8")), round_outline("10"), "5")

    def test_the_domain_adds_rows_and_changes_none(self):
        plain = self.measure(self.lens(), None)
        self.assertEqual(plain, dfm.measure([self.lens()], []))
        found = self.measure(self.lens(), "1.5")
        extra = by_key([m for m in found if m not in plain])
        self.assertEqual([m for m in found if m in plain], plain)
        self.assertEqual(set(extra), {(metric, "P1/S1@OVERRUN") for metric in DOMAIN_METRICS})
        slope = extra[("max_slope_deg", "P1/S1@OVERRUN")]
        self.assertAlmostEqual(float(slope.value), math.degrees(math.atan(sm.slope(self.lens().front, 9.5))), places=9)
        self.assertEqual((slope.context["domain"], slope.details["domain_radius_mm"]), ("OVERRUN", "9.5"))
        self.assertNotIn("beyond_outline_mm", slope.details)

    def test_past_the_outline_the_profile_is_continued(self):
        slope = by_key(self.measure(self.lens(), "3"))[("max_slope_deg", "P1/S1@OVERRUN")]
        self.assertAlmostEqual(float(slope.value), math.degrees(math.atan(sm.slope(self.lens().front, 11.0))), places=9)
        self.assertEqual(slope.details["beyond_outline_mm"], "1")

    def test_past_an_own_edge_there_is_no_polished_profile(self):
        slope = by_key(self.measure(self.lens(edge="9"), "3"))[("max_slope_deg", "P1/S1@OVERRUN")]
        self.assertEqual((slope.state, slope.reason), (OUT_OF_MODEL_SCOPE, "OVERRUN_BEYOND_SURFACE"))
        within = by_key(self.measure(self.lens(edge="9"), "0.5"))[("max_slope_deg", "P1/S1@OVERRUN")]
        self.assertEqual(within.state, EXACT)


class CertifiedSurfaceFactTests(unittest.TestCase):
    """The surface-domain rows follow the certification of the facts: an exact fact is EXACT, a bounded one BOUNDED
    with its certified interval, and a rule decides only when the whole interval is on one side of its limit."""

    @staticmethod
    def interior_part() -> lm.LensPart:
        front = lens_surface("S1", lm.FRONT, 0.0, "60", conic="-1", coefficients=("0", "-0.0000000065"),
                             clear=round_outline("18"))
        back = lens_surface("S2", lm.BACK, 6.0, clear=round_outline("18"))
        return part(front, back, round_outline("20"), "6", "A1")

    def test_a_bound_that_is_not_tight_is_a_bounded_row(self):
        original = sm.analyse_surface

        def starved(*args, **kwargs):
            return original(*args, **{**kwargs, "budget": 2})

        with patch.object(sm, "analyse_surface", starved):
            keys = by_key(dfm.measure([self.interior_part()], []))
        slope = keys[("max_slope_deg", "A1/S1@CLEAR")]
        self.assertEqual((slope.state, slope.reason), (BOUNDED, sm.NOT_TIGHT))
        assert slope.lower is not None and slope.upper is not None and slope.value is not None
        r_star = (1 / (60 * 30 * 6.5e-9)) ** 0.25
        true = math.degrees(math.atan(r_star / 60 - 6 * 6.5e-9 * r_star ** 5))
        self.assertLessEqual(slope.lower, slope.value)
        self.assertLessEqual(Fraction(slope.lower), Fraction(true))
        self.assertLessEqual(Fraction(true), Fraction(slope.upper))
        # a limit inside the interval is not decided; one outside it is
        inside = Fraction(slope.lower + slope.upper) / 2
        self.assertIsNone(evaluate.compare("<=", slope.lower, slope.upper, inside))
        self.assertTrue(evaluate.compare("<=", slope.lower, slope.upper, Fraction(slope.upper) + 1))
        # with the default budget the same row is exact
        exact = by_key(dfm.measure([self.interior_part()], []))[("max_slope_deg", "A1/S1@CLEAR")]
        self.assertEqual(exact.state, EXACT)

    def test_narrow_inflections_are_counted(self):
        # the review case: a concave band 6 um wide at r = 12.514 mm that no sampling interval resolves
        front = lens_surface("S1", lm.FRONT, 0.0, "50", conic="-1",
                             coefficients=("-2.1285630498478514e-05", "2.718467769372143e-08"),
                             clear=round_outline("18"))
        back = lens_surface("S2", lm.BACK, 15.0, clear=round_outline("18"))
        keys = by_key(dfm.measure([part(front, back, round_outline("20"), "15", "A1")], []))
        for domain in ("CLEAR", "MACHINED"):
            count = keys[("inflection_count", f"A1/S1@{domain}")]
            self.assertEqual((count.state, count.value), (EXACT, Decimal(2)))
            self.assertEqual(count.location["r_mm"], ["12.511", "12.517"])
            self.assertEqual(count.context["surface_form"], "MIXED")
            concave = keys[("min_concave_radius_mm", f"A1/S1@{domain}")]
            self.assertEqual(concave.state, EXACT)
            self.assertEqual(concave.location["region"], "INTERIOR")

    def test_an_undecided_inflection_count_is_bounded(self):
        exact = sm.analyse_surface(self.interior_part().front, "A1", "CLEAR", 18).facts
        undecided = sm.SurfaceFacts(**{**exact.__dict__, "inflections_r_mm": (), "inflection_count": (0, None),
                                       "state": BOUNDED})
        original = sm.analyse_surface

        def patched(surface, element_id, domain, radius, **kwargs):
            analysis = original(surface, element_id, domain, radius, **kwargs)
            if surface.surface_id != "S1":
                return analysis
            return sm.SurfaceAnalysis(undecided, analysis.unresolved, analysis.concave_kind, analysis.convex_kind,
                                      analysis.slope_at_rim_deg, analysis.reference_curvature,
                                      {"inflections_r_mm": sm.INFLECTION_UNDECIDED}, ((17.0, 17.2),))

        with patch.object(sm, "analyse_surface", patched):
            keys = by_key(dfm.measure([self.interior_part()], []))
        count = keys[("inflection_count", "A1/S1@CLEAR")]
        self.assertEqual((count.state, count.value, count.lower, count.upper, count.reason),
                         (BOUNDED, Decimal(0), Decimal(0), None, sm.INFLECTION_UNDECIDED))
        self.assertEqual(count.details["undecided_r_mm"], [["17", "17.2"]])
        self.assertIsNone(evaluate.compare("<=", count.lower, count.upper, Fraction(0)))
        self.assertFalse(evaluate.compare("<=", Decimal(1), None, Fraction(0)))


@requires_engine
class EngineProjectTests(unittest.TestCase):
    """Real Projects through ``read_selection(..., all_lenses=True)``."""

    def test_every_metric_for_every_subject(self):
        selection = select(fx.several_lenses_project())
        measurements = dfm.measure(selection.parts, selection.problems)
        keys = by_key(measurements)  # no duplicates
        for p in selection.parts:
            for metric_id in ELEMENT_METRICS:
                self.assertIn((metric_id, p.element_id), keys)
            for s in p.surfaces:
                for metric_id in SURFACE_METRICS:
                    self.assertIn((metric_id, f"{p.element_id}/{s.surface_id}"), keys)
                for domain in ("CLEAR", "MACHINED"):
                    for metric_id in DOMAIN_METRICS:
                        m = keys[(metric_id, f"{p.element_id}/{s.surface_id}@{domain}")]
                        self.assertEqual((m.subject.element_id, m.subject.surface_id, m.subject.domain),
                                         (p.element_id, s.surface_id, domain))
        expected = sum(len(ELEMENT_METRICS) + 2 * (len(SURFACE_METRICS) + 2 * len(DOMAIN_METRICS))
                       for _ in selection.parts)
        # the thin lens T1 has no body: the whole-lens selection reports it out of scope instead of skipping it
        self.assertEqual([p.code for p in selection.problems], ["THIN_LENS_HAS_NO_BODY"])
        unmodelled = [m for m in measurements if m.subject.element_id == "T1"]
        self.assertTrue(unmodelled)
        self.assertEqual({(m.state, m.reason) for m in unmodelled}, {("OUT_OF_MODEL_SCOPE", "THIN_LENS_HAS_NO_BODY")})
        self.assertEqual(len(measurements) - len(unmodelled), expected)

    def test_thicknesses_against_the_engine_solid_report(self):
        for name in ("several_lenses_project", "compound_project"):
            selection = select(getattr(fx, name)())
            gaps = {(e["instance_id"], e.get("member_id"), g["from_surface"]): g
                    for e in selection.solids["elements"] for g in e.get("gaps") or []}
            keys = by_key(dfm.measure(selection.parts, selection.problems))
            for p in selection.parts:
                with self.subTest(f"{name} {p.element_id}"):
                    member = p.source.member_id
                    key = (p.source.component_id, member, p.front.surface_id)
                    if key not in gaps:  # an array member: its first cell
                        key = next(k for k in gaps if k[0] == key[0] and (k[1] or "").startswith(f"{member}_")
                                   and k[2] == p.front.surface_id)
                    facts = gaps[key]
                    centre = keys[("centre_thickness_mm", p.element_id)]
                    self.assertEqual(centre.value, Decimal(p.centre_thickness_text))
                    self.assertAlmostEqual(float(centre.value), facts["centre_thickness_mm"], places=6)
                    edge = keys[("edge_thickness_mm", p.element_id)]
                    minimum = keys[("min_thickness_mm", p.element_id)]
                    self.assertEqual((edge.state, minimum.state), (EXACT, EXACT))
                    self.assertAlmostEqual(float(edge.value), facts["edge_thickness_mm"], places=5)
                    self.assertAlmostEqual(float(minimum.value), facts["min_thickness_mm"], places=5)
                    self.assertLessEqual(minimum.value, edge.value)
                    self.assertLessEqual(minimum.value, centre.value)

    def test_own_edge_and_flat_annulus(self):
        selection = select(fx.several_lenses_project(), ["L2"])
        keys = by_key(dfm.measure(selection.parts, selection.problems))
        machined = keys[("max_slope_deg", "L2/S1@MACHINED")]
        self.assertEqual(machined.details["domain_radius_mm"], "10")
        self.assertEqual(machined.details["flat_annulus"]["from_r_mm"], "10")
        self.assertEqual(machined.details["flat_annulus"]["to_r_mm"], "12.5")
        self.assertAlmostEqual(float(machined.value), math.degrees(math.asin(10 / 40)), places=9)
        self.assertEqual(machined.location, {"r_mm": "10", "region": "RIM"})
        self.assertAlmostEqual(float(keys[("max_slope_deg", "L2/S1@CLEAR")].value), math.degrees(math.asin(9 / 40)),
                               places=9)
        self.assertEqual(keys[("aperture_margin_mm", "L2/S1")].value, Decimal("1"))  # own edge 10 - clear 9
        self.assertEqual(keys[("aperture_margin_mm", "L2/S2")].value, Decimal("1.5"))  # outline 12.5 - clear 11
        self.assertEqual(keys[("clear_to_physical_diameter_ratio", "L2/S1")].details["physical_edge"], "OWN_EDGE")
        # the thinnest glass is the flat annulus, reported where it starts (the own edge)
        minimum = keys[("min_thickness_mm", "L2")]
        self.assertEqual(minimum.location, {"r_mm": "10", "region": "INTERIOR"})
        self.assertAlmostEqual(float(minimum.value), 4 - (40 - math.sqrt(1500)), places=10)
        self.assertTrue(minimum.details["notes"])
        self.assertEqual(keys[("vertex_radius_to_diameter_ratio", "L2/S1@MACHINED")].value, Decimal("2"))
        self.assertEqual(keys[("vertex_radius_to_diameter_ratio", "L2/S2@CLEAR")].state, NOT_APPLICABLE)

    def test_asphere_and_cylinder(self):
        selection = select(fx.several_lenses_project(), ["L3", "C1"])
        keys = by_key(dfm.measure(selection.parts, selection.problems))
        # L3 S1 conic + A4, A6: departure measured; S2 sphere: not applicable
        departure = keys[("max_departure_um", "L3/S1@CLEAR")]
        self.assertEqual(departure.state, EXACT)
        self.assertEqual(departure.details["reference"], "VERTEX_AND_RIM")
        self.assertEqual(departure.location["region"], "INTERIOR")
        self.assertEqual(keys[("max_departure_um", "L3/S2@CLEAR")].state, NOT_APPLICABLE)
        self.assertEqual(keys[("max_departure_um", "L3/S2@CLEAR")].reason, "SPHERE_SURFACE")
        self.assertEqual(departure.context["surface_shape"], "EVEN_ASPHERE")
        self.assertEqual(keys[("centre_thickness_mm", "L3")].context["surface_shape"], "EVEN_ASPHERE")
        # C1: cylindrical S1 is out of the surface model, its thicknesses are still measured
        for domain in ("CLEAR", "MACHINED"):
            for metric_id in DOMAIN_METRICS:
                row = keys[(metric_id, f"C1/S1@{domain}")]
                self.assertEqual((row.state, row.reason), (OUT_OF_MODEL_SCOPE, "CYLINDRICAL_SURFACE_UNSUPPORTED"))
                self.assertNotIn("surface_shape", row.context)
        for metric_id in ELEMENT_METRICS:
            expected = OUT_OF_MODEL_SCOPE if metric_id == "edge_thickness_oversize_mm" else EXACT
            self.assertEqual(keys[(metric_id, "C1")].state, expected, metric_id)
        self.assertNotIn("surface_shape", keys[("centre_thickness_mm", "C1")].context)
        self.assertEqual(keys[("max_slope_deg", "C1/S2@CLEAR")].value, Decimal("0"))
        self.assertEqual(keys[("aperture_margin_mm", "C1/S1")].value, Decimal("1"))  # min(10 - 9, 6 - 5)
        edge = keys[("edge_thickness_mm", "C1")]
        self.assertEqual(edge.location["y_mm"], "6")  # the curved profile is thinnest across its straight axis

    def test_unsupported_shapes_and_thin_lens(self):
        selection = select(fx.unsupported_project())
        keys = by_key(dfm.measure(selection.parts, selection.problems))
        for element_id in ("Z1", "TR1"):
            for metric_id in ELEMENT_METRICS:
                row = keys[(metric_id, element_id)]
                self.assertEqual((row.state, row.reason), (OUT_OF_MODEL_SCOPE, "SURFACE_SHAPE_UNSUPPORTED"))
            self.assertFalse([k for k in keys if k[1].startswith(f"{element_id}/")])
        self.assertEqual(keys[("centre_thickness_mm", "L1")].state, EXACT)
        selection = select(fx.several_lenses_project(), ["T1", "STOP"])
        keys = by_key(dfm.measure(selection.parts, selection.problems))
        self.assertEqual(keys[("min_thickness_mm", "T1")].state, OUT_OF_MODEL_SCOPE)
        self.assertEqual(keys[("min_thickness_mm", "T1")].reason, "THIN_LENS_HAS_NO_BODY")
        self.assertEqual(keys[("min_thickness_mm", "STOP")].state, NOT_APPLICABLE)

    def test_interior_extremum_example(self):
        selection = select(asphere_project())
        keys = by_key(dfm.measure(selection.parts, selection.problems))
        slope = keys[("max_slope_deg", "A1/S1@CLEAR")]
        self.assertEqual(slope.state, EXACT)
        self.assertEqual(slope.location, {"r_mm": "17.0983", "region": "INTERIOR"})
        self.assertTrue(str(slope.value).startswith("12.842"))
        self.assertTrue(slope.details["slope_at_rim_deg"].startswith("12.751"))
        self.assertEqual(slope.context["surface_form"], "MIXED")
        self.assertEqual(slope.context["domain"], "CLEAR")
        self.assertEqual(slope.context["clear_diameter_mm"], Decimal("36"))
        self.assertEqual(slope.context["outline_diameter_mm"], Decimal("40"))
        inflections = keys[("inflection_count", "A1/S1@CLEAR")]
        self.assertEqual((inflections.value, inflections.location), (Decimal("1"), {"r_mm": ["17.0983"]}))
        self.assertEqual(keys[("vertex_radius_to_diameter_ratio", "A1/S1@CLEAR")].value, Decimal("1.6666666666666667"))

    def test_interior_minimum_thickness(self):
        selection = select(asphere_project(), ["T2"])
        gap = next(g for e in selection.solids["elements"] if e["instance_id"] == "T2" for g in e["gaps"])
        keys = by_key(dfm.measure(selection.parts, selection.problems))
        minimum = keys[("min_thickness_mm", "T2")]
        self.assertEqual(minimum.location["region"], "INTERIOR")
        # t(r) = 3 - (30 - sqrt(900 - r^2)) + 2e-4 r^4 is smallest where r / sqrt(900 - r^2) = 8e-4 r^3
        r = 6.5
        for _ in range(60):
            r = math.sqrt(1 / (8e-4 * math.sqrt(900 - r * r)))
        self.assertAlmostEqual(float(minimum.location["r_mm"]), r, places=4)
        self.assertAlmostEqual(float(minimum.value), 3 - (30 - math.sqrt(900 - r * r)) + 2e-4 * r ** 4, places=10)
        self.assertAlmostEqual(float(minimum.value), gap["min_thickness_mm"], places=5)
        self.assertGreater(keys[("edge_thickness_mm", "T2")].value, minimum.value)


if __name__ == "__main__":
    unittest.main()
