"""Requested-tolerance screening (``dfx.screening``, family DFM): one measurement per metric and subject, the request
as the value (half the tolerance band, exact unit conversions), sources recorded, missing and text-only requirements
never valued, unmodelled elements out of scope."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
import json
import unittest

from tests import dfx_fixtures_dft as fx
from tests.dfx_fixtures_dft import SPEC, parse, spec_document
from tests.workflow_fixtures import TempDir, invoke, requires_engine

from os_optics_kit import dfx_tool
from os_optics_kit import workflow_common as wc
from os_optics_kit.cad import lens_model as lm
from os_optics_kit.dfx import evaluate as ev, metrics, model, profile as pf, report, requirements as rq, screening


def measure(parts, requirements_doc=None, spec=None, problems=()):
    return screening.measure(parts, rq.for_parts(parts, requirements_doc, spec), problems)


def by_key(measurements) -> dict[tuple[str, str], model.Measurement]:
    out = {}
    for m in measurements:
        key = (m.metric_id, m.subject.subject_id)
        assert key not in out, key
        out[key] = m
    return out


class MetricTests(unittest.TestCase):
    def test_declarations(self):
        ids = [m.metric_id for m in screening.METRICS]
        self.assertEqual(ids, ["centre_thickness_tolerance_mm", "outline_tolerance_mm", "radius_tolerance_percent",
                               "form_pv_tolerance_nm", "slope_error_tolerance_um_per_mm", "centring_tilt_arcsec",
                               "imperfection_size_mm"])
        catalog = metrics.catalog()
        for metric in screening.METRICS:
            self.assertEqual(metric.family, "DFM")
            self.assertIs(catalog[metric.metric_id], metric)
            self.assertTrue(set(metric.context) <= set(model.SCOPE_ATTRIBUTES), metric.metric_id)
            self.assertTrue(metric.definition.endswith("."))

    def test_every_measurement_uses_declared_context(self):
        part = fx.part()
        declared = {m.metric_id: set(m.context) for m in screening.METRICS}
        doc = parse(fx.requirements({"L1": {"surfaces": {"S1": {"form": {"pv": {"value": "1", "unit": "um"}}}}}}))
        for m in measure([part], doc, spec_document(SPEC)):
            self.assertTrue(set(m.context) <= declared[m.metric_id], (m.metric_id, m.context))


class ScreeningTests(unittest.TestCase):
    def test_no_requirement_is_never_valued(self):
        found = by_key(measure([fx.sphere_part()]))
        self.assertEqual(len(found), 3 + 4 * 2)
        for (metric_id, subject_id), m in found.items():
            if (metric_id, subject_id) == ("radius_tolerance_percent", "L1/S2"):
                self.assertEqual((m.state, m.reason), ("NOT_APPLICABLE", "NO_RADIUS"))
            else:
                self.assertEqual((m.state, m.reason), ("NOT_APPLICABLE", "NO_REQUIREMENT"), (metric_id, subject_id))
            self.assertIsNone(m.value)

    def test_spec_tolerances_and_requirements_override(self):
        part = fx.part()  # R 50 / -50, CT 5, Ø20
        found = by_key(measure([part], None, spec_document(SPEC)))
        ct = found[("centre_thickness_tolerance_mm", "L1")]
        self.assertEqual((ct.state, ct.value), ("EXACT", Decimal("0.1")))
        self.assertEqual(ct.details["source"], "spec:defaults.centre_thickness_tolerance")
        outline = found[("outline_tolerance_mm", "L1")]
        self.assertEqual(outline.value, Decimal("0.025"), "+0/-0.05: half the band")
        self.assertEqual(outline.details["tolerance"], {"plus": "0", "minus": "0.05", "unit": "mm",
                                                        "source": "spec:parts.L1.outline_tolerance"})

        doc = parse(fx.requirements({"L1": {"centre_thickness_tolerance_mm": "0.02"}}))
        ct = by_key(measure([part], doc, spec_document(SPEC)))[("centre_thickness_tolerance_mm", "L1")]
        self.assertEqual(ct.value, Decimal("0.02"))
        self.assertEqual(ct.details["source"], "requirements:parts.L1.centre_thickness_tolerance_mm")
        self.assertEqual(ct.details["nominal_mm"], "5")

    def test_radius_tolerance_percent(self):
        part = fx.part()
        found = by_key(measure([part], None, spec_document(SPEC)))
        s1 = found[("radius_tolerance_percent", "L1/S1")]
        self.assertEqual((s1.state, s1.value), ("EXACT", Decimal("0.2")))
        s2 = found[("radius_tolerance_percent", "L1/S2")]
        self.assertEqual(s2.value, Decimal("0.1"), "±0.05 mm on |R| 50 mm is 0.1 %")
        self.assertEqual(s2.details["converted_from"], "mm")
        doc = parse(fx.requirements({"L1": {"surfaces": {"S1": {"radius_tolerance": {"mm": "0.01"}}}}}))
        third = by_key(measure([fx.part(front=fx.surface("S1", lm.FRONT, 0.0, radius="30"))], doc))
        value = third[("radius_tolerance_percent", "L1/S1")].value
        self.assertEqual(Fraction(value).limit_denominator(10**6), Fraction(1, 30))
        self.assertEqual(third[("radius_tolerance_percent", "L1/S1")].subject.as_dict(),
                         {"kind": "SURFACE", "id": "L1/S1", "element_id": "L1", "surface_id": "S1"})

    def test_form_pv_units_and_domain(self):
        doc = parse(fx.requirements({"L1": {"surfaces": {
            "S1": {"form": {"pv": {"value": "0.1", "unit": "um"}, "test_domain": {"diameter_mm": "15"}}},
            "S2": {"form": {"pv": {"value": "0.000063", "unit": "mm"}}}}}}))
        found = by_key(measure([fx.part()], doc))
        s1, s2 = found[("form_pv_tolerance_nm", "L1/S1")], found[("form_pv_tolerance_nm", "L1/S2")]
        self.assertEqual((s1.state, s1.value), ("EXACT", Decimal("100")))
        self.assertEqual(s1.context["test_diameter_mm"], Decimal("15"))
        self.assertEqual(s2.value, Decimal("63"))
        self.assertEqual(s2.context["test_diameter_mm"], Decimal("18"), "the clear aperture by default")
        self.assertEqual(s2.details["test_domain"], {"kind": "CLEAR_APERTURE", "source": "default"})

    def form_row(self, form, spec=None):
        doc = None if form is None else parse(fx.requirements({"L1": {"surfaces": {"S1": {"form": form}}}}))
        return by_key(measure([fx.part()], doc, spec))[("form_pv_tolerance_nm", "L1/S1")]

    def test_indication_is_converted_and_shown(self):
        for form, spec in ((None, spec_document(SPEC)), ({"indication": "3/ 2(0.5)"}, None)):
            with self.subTest(form=form):
                row = self.form_row(form, spec)
                self.assertEqual((row.state, row.value), ("EXACT", Decimal("136.5175")))
                self.assertEqual(row.context["form_definition"], "IRREGULARITY")
                self.assertIn("B = 0.5 fringe spacings of 546.07 nm / 2 = 136.5175 nm PV (wavelength not stated",
                              row.conversion)
                reading = row.details["requirement"]["reading"]
                self.assertEqual((reading["in_nanometres"], reading["wavelength_nm"], reading["wavelength_stated"]),
                                 ("3/546.07 nm (136.5175 nm)", "546.07", False), "the power stays apart")
        stated = self.form_row({"indication": "3/—(0,5); λ = 632,8 nm"})
        self.assertEqual(stated.value, Decimal("158.2"))
        self.assertIn("(wavelength stated)", stated.conversion)
        height = self.form_row({"indication": "3/ 600 nm (300 nm/150 nm)"})
        self.assertEqual(height.value, Decimal("300"))
        self.assertEqual(height.conversion, "'3/ 600 nm (300 nm/150 nm)' states B = 300 nm")
        no_power = self.form_row({"indication": "3/0(1)"})
        self.assertEqual((no_power.value, no_power.context["form_definition"]), (Decimal("273.035"), "TOTAL"))

    def test_report_row_shows_the_conversion_beside_the_limit(self):
        body = ev.evaluate(measure([fx.part()], None, spec_document(SPEC)), pf.load(),
                           ev.Selection(rules=("SCR.FORM_PV.PRECISION",)))
        row = next(r for r in body["rows"] if r["subject"]["id"] == "L1/S1")
        self.assertEqual((row["outcome"], row["metric"]["value"]), ("ADVISORY", "136.5175"))
        self.assertIn("136.5175 nm does not meet >= 158.2 nm", row["message"])
        self.assertIn("'3/ 2(0.5)' states B = 0.5 fringe spacings of 546.07 nm / 2", row["message"])
        markdown = report.render_markdown(report.build_report(body, {}, {}))
        line = next(text for text in markdown.splitlines() if "| L1/S1 |" in text)
        self.assertIn("| 136.518 nm; '3/ 2(0.5)' states B = 0.5 fringe spacings of 546.07 nm / 2 = 136.5175 nm PV "
                      "(wavelength not stated: the ISO 10110-5 default) |", line)

    def test_indication_without_a_usable_pv(self):
        for text, reason, why in (
                ("3/5(—) RMSi < 0.05", "NO_PV_TOLERANCE", "no irregularity (B)"),
                ("3/3(1) (all Ø 20)", "NO_PV_TOLERANCE", "every Ø20 mm field"),
                ("3/1(0)", "NO_PV_TOLERANCE", "zero irregularity"),
                ("3/600 nm (300)", "UNINTERPRETED_DECLARATION", "some have none"),
                ("3/2;1(0.5)", "UNINTERPRETED_DECLARATION", "not a part of")):
            with self.subTest(text=text):
                row = self.form_row({"indication": text})
                self.assertEqual((row.state, row.reason, row.value), ("MISSING_INPUT", reason, None))
                self.assertIn(why, row.message)

    def test_text_of_a_saved_file_is_never_interpreted(self):
        row = self.form_row({"text": "3/ 2(0.5)"})
        self.assertEqual((row.state, row.reason), ("MISSING_INPUT", "UNINTERPRETED_DECLARATION"))
        self.assertIn("form.indication", row.message)
        self.assertNotIn("reading", row.details["requirement"])

    def test_uninterpreted_texts(self):
        doc = parse(fx.requirements({"L1": {"surfaces": {"S1": {"form": {"text": "λ/10 PV @ 633 nm"},
                                                                "slope_error": {"text": "1 arcsec"}}}}}))
        found = by_key(measure([fx.part()], doc))
        self.assertIn("λ/10 PV @ 633 nm", found[("form_pv_tolerance_nm", "L1/S1")].message)
        slope = found[("slope_error_tolerance_um_per_mm", "L1/S1")]
        self.assertEqual((slope.state, slope.reason), ("MISSING_INPUT", "UNINTERPRETED_DECLARATION"))
        doc = parse(fx.requirements({"L1": {"surfaces": {"S1": {"form": {"rms": {"value": "10", "unit": "nm"}}}}}}))
        rms_only = by_key(measure([fx.part()], doc))[("form_pv_tolerance_nm", "L1/S1")]
        self.assertEqual((rms_only.state, rms_only.reason), ("MISSING_INPUT", "NO_PV_TOLERANCE"))

    def test_slope_error(self):
        doc = parse(fx.requirements({"L1": {"surfaces": {
            "S1": {"slope_error": {"value": "500", "unit": "nm/mm", "window_mm": "2"}},
            "S2": {"slope_error": {"value": "1", "unit": "um/mm"}}}}}))
        found = by_key(measure([fx.part()], doc))
        s1, s2 = found[("slope_error_tolerance_um_per_mm", "L1/S1")], found[("slope_error_tolerance_um_per_mm", "L1/S2")]
        self.assertEqual((s1.value, s1.details["window_mm"]), (Decimal("0.5"), "2"))
        self.assertEqual((s2.value, s2.details["window_mm"]), (Decimal("1"), None))
        self.assertEqual(s1.context["slope_window_mm"], Decimal("2"))
        self.assertNotIn("slope_window_mm", s2.context)

    def test_context(self):
        part = fx.part(shape=fx.rectangle("6", "8"),
                       front=fx.surface("S1", lm.FRONT, 0.0, radius="50", conic="-1", clear="5"),
                       back=fx.surface("S2", lm.BACK, 5.0, clear=fx.rectangle("3", "4")))
        found = by_key(measure([part]))
        element = found[("centre_thickness_tolerance_mm", "L1")].context
        self.assertEqual(element, {"material": "N-BK7", "element_shape": "RECTANGULAR",
                                   "outline_diameter_mm": Decimal(20), "clear_diameter_mm": Decimal(10),
                                   "surface_shape": "CONIC"})
        s1 = found[("radius_tolerance_percent", "L1/S1")].context
        self.assertEqual((s1["surface_shape"], s1["clear_diameter_mm"]), ("CONIC", Decimal(10)))
        self.assertEqual(found[("radius_tolerance_percent", "L1/S2")].context["surface_shape"], "PLANE")

    def test_problem_elements_are_out_of_scope(self):
        problems = (lm.ElementProblem("T1", "THIN_LENS_HAS_NO_BODY", "an ideal thin lens has no glass body"),
                    lm.ElementProblem("Z1", "SURFACE_SHAPE_UNSUPPORTED", "S1 is a Zernike sag", surface_id="S1"),
                    lm.ElementProblem("ST", "NOT_A_LENS", "an aperture stop"))
        found = by_key(measure([], problems=problems))
        self.assertEqual(found[("centre_thickness_tolerance_mm", "T1")].state, "OUT_OF_MODEL_SCOPE")
        self.assertEqual(found[("centre_thickness_tolerance_mm", "T1")].reason, "THIN_LENS_HAS_NO_BODY")
        self.assertEqual(found[("form_pv_tolerance_nm", "T1/*")].state, "OUT_OF_MODEL_SCOPE")
        self.assertEqual(found[("form_pv_tolerance_nm", "Z1/S1")].reason, "SURFACE_SHAPE_UNSUPPORTED")
        self.assertEqual(found[("outline_tolerance_mm", "ST")].state, "NOT_APPLICABLE")
        self.assertEqual(len(found), 3 * len(screening.METRICS))

    def test_deterministic_and_json_safe(self):
        doc = parse(fx.requirements({"L1": {"surfaces": {"S1": {"form": {"pv": {"value": "1", "unit": "um"}}}}}}))
        first = measure([fx.part()], doc, spec_document(SPEC))
        self.assertEqual(first, measure([fx.part()], doc, spec_document(SPEC)))
        for m in first:
            json.dumps(m.details)
            json.dumps(m.location)


SLOPE_RULES = ("SCR.SLOPE_ERR.PRECISION", "SCR.SLOPE_ERR.TIGHTEST")


def slope_rows(slope_error, profile=None) -> dict[str, dict]:
    """The bundled profile's (or ``profile``'s) slope-error rows of the conic example's S1 (CNC_ASPHERE by default,
    outline 40 mm) for the requirement ``slope_error``, by rule id."""

    doc = parse(fx.requirements({"L1": {"surfaces": {"S1": {"slope_error": slope_error}}}}))
    body = ev.evaluate(measure([fx.conic_example()], doc), profile or pf.load(),
                       ev.Selection(families=("DFM",), rules=SLOPE_RULES))
    rows = {row["rule_id"]: row for row in body["rows"] if row["subject"]["id"] == "L1/S1"}
    assert set(rows) == set(SLOPE_RULES), rows
    return rows


def user_window_overlay(window: str, value: str) -> pf.Layer:
    document = {"schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "OVERLAY",
                "profile_id": "shop-slope", "profile_version": "1", "status": pf.USER_DEFINED,
                "sources": [{"source_id": "U-SHOP", "title": "Shop slope-error statement", "publisher": "Shop",
                             "evidence_type": "USER_DECLARATION"}],
                "limits": [{"limit_id": "SCR.SLOPE_ERR.PRECISION.SHOP", "rule_id": "SCR.SLOPE_ERR.PRECISION",
                            "scope": {"process": "CNC_ASPHERE", "slope_window_mm": window}, "value": value,
                            "unit": "um/mm", "policy": "ADVISORY", "basis": "USER_DEFINED",
                            "source_refs": ["U-SHOP"]}]}
    return pf.Layer(document, "shop-slope", "sha-shop-slope")


class SlopeErrorWindow(unittest.TestCase):
    """A slope-error request is compared with a limit only over the window the limit's source states (Kumler 2007:
    slope errors over different windows are not comparable): another window or none is NOT_EVALUATED, never PASS."""

    def test_request_over_another_window_is_not_evaluated(self):
        for window in ("100", "2", "0.5"):
            for rule_id, row in slope_rows({"value": "0.36", "unit": "um/mm", "window_mm": window}).items():
                self.assertEqual((row["outcome"], row["status"], row["reason"]),
                                 ("NOT_EVALUATED", "UNKNOWN", pf.NO_LIMIT_IN_SCOPE), (window, rule_id))
                self.assertIsNone(row["limit"])
                self.assertEqual(row["metric"]["context"]["slope_window_mm"], window)
                self.assertIn("slope_window_mm", row["message"])

    def test_request_without_window_is_not_evaluated(self):
        for rule_id, row in slope_rows({"value": "0.36", "unit": "um/mm"}).items():
            self.assertEqual((row["outcome"], row["status"], row["reason"]),
                             ("NOT_EVALUATED", "UNKNOWN", pf.SCOPE_ATTRIBUTE_UNKNOWN), rule_id)
            self.assertNotIn("slope_window_mm", row["metric"]["context"])
            self.assertIn("slope_window_mm", row["message"])

    def test_same_window_is_compared(self):
        def outcomes(value: str) -> tuple[str, str]:
            rows = slope_rows({"value": value, "unit": "um/mm", "window_mm": "1"})
            return rows["SCR.SLOPE_ERR.PRECISION"]["outcome"], rows["SCR.SLOPE_ERR.TIGHTEST"]["outcome"]

        # A request no tighter than the published capability passes; a tighter one costs a grade (advisory) or,
        # tighter than every published grade, needs a supplier statement (manual review).
        self.assertEqual(outcomes("0.36"), ("PASS", "PASS"))
        self.assertEqual(outcomes("0.35"), ("PASS", "PASS"))
        self.assertEqual(outcomes("0.2"), ("ADVISORY", "PASS"))
        self.assertEqual(outcomes("0.1"), ("ADVISORY", "MANUAL_REVIEW"))
        rows = slope_rows({"value": "350", "unit": "nm/mm", "window_mm": "1.0"})
        self.assertEqual(rows["SCR.SLOPE_ERR.PRECISION"]["outcome"], "PASS")
        self.assertEqual(rows["SCR.SLOPE_ERR.PRECISION"]["limit"]["scope"]["slope_window_mm"], "[1,1]")

    def test_limits_without_a_stated_window_are_never_compared(self):
        # SCHOTT states 0.1 mrad with no window: a 1 mm request tighter than every windowed value is not passed
        # on its strength, and no compared slope-error row cites it.
        tightest = slope_rows({"value": "0.12", "unit": "um/mm", "window_mm": "1"})["SCR.SLOPE_ERR.TIGHTEST"]
        self.assertEqual(tightest["outcome"], "MANUAL_REVIEW")
        for limit in pf.load().entries("limits"):
            if limit["rule_id"] in SLOPE_RULES and limit["policy"] != pf.DISABLED:
                self.assertTrue(limit["scope"].get("slope_window_mm"), limit["limit_id"])
                self.assertNotIn("S-SCHOTT-ASPH-DS", limit["source_refs"], limit["limit_id"])

    def test_user_row_over_the_requested_window(self):
        profile = pf.build([pf.bundled_layer("public-screening"), user_window_overlay("[100,100]", "0.5")])
        rows = slope_rows({"value": "0.36", "unit": "um/mm", "window_mm": "100"}, profile)
        precision = rows["SCR.SLOPE_ERR.PRECISION"]
        self.assertEqual((precision["outcome"], precision["limit"]["limit_id"]),
                         ("ADVISORY", "SCR.SLOPE_ERR.PRECISION.SHOP"))
        self.assertEqual(rows["SCR.SLOPE_ERR.TIGHTEST"]["outcome"], "NOT_EVALUATED")
        # The bundled 1 mm row still decides a 1 mm request.
        one = slope_rows({"value": "0.36", "unit": "um/mm", "window_mm": "1"}, profile)["SCR.SLOPE_ERR.PRECISION"]
        self.assertEqual((one["outcome"], one["limit"]["limit_id"]), ("PASS", "SCR.SLOPE_ERR.PRECISION.CNC"))
        unstated = slope_rows({"value": "0.36", "unit": "um/mm"}, profile)["SCR.SLOPE_ERR.PRECISION"]
        self.assertEqual(unstated["reason"], pf.SCOPE_ATTRIBUTE_UNKNOWN)


def user_overlay(*limits: dict) -> dict:
    """A USER_DEFINED overlay of the bundled profile holding ``limits`` (rows citing the source ``U-SHOP``)."""

    return {"schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "OVERLAY",
            "profile_id": "shop", "profile_version": "1", "status": pf.USER_DEFINED,
            "sources": [{"source_id": "U-SHOP", "title": "Shop statement", "publisher": "Shop",
                         "evidence_type": "USER_DECLARATION"}],
            "limits": [dict({"unit": "um/mm", "value": "0.3", "policy": "ADVISORY", "basis": "USER_DEFINED",
                             "source_refs": ["U-SHOP"]}, **row) for row in limits]}


def build_or_problems(*limits: dict) -> tuple[pf.EffectiveProfile | None, list[tuple[str, str]]]:
    """The bundled profile with an overlay of ``limits``, or the (code, path) of every refusal problem."""

    try:
        return pf.build([pf.bundled_layer("public-screening"), pf.Layer(user_overlay(*limits), "shop", "sha")]), []
    except wc.WorkflowError as exc:
        assert exc.code == "PROFILE_INVALID", exc.code
        return None, [(p["code"], p["path"]) for p in exc.details["problems"]]


class SpecTexts(unittest.TestCase):
    """The ``4/`` and ``5/`` texts of the lens spec against the limits of a profile."""

    def rows(self, centering: str | None, imperfections: str | None) -> dict[str, dict]:
        defaults = {"centering": centering, "surfaces": {"S1": {"imperfections": imperfections}}}
        spec = spec_document({"schema": "os-optics-kit.lens-spec", "schema_version": 1, "parts": {"L1": defaults}})
        overlay = user_overlay(*({"limit_id": f"L-{rule}", "rule_id": rule, "scope": {}, "unit": unit, "value": value}
                                 for rule, unit, value in (("SHOP.TILT", "arcmin", "1"), ("SHOP.SIZE", "mm", "0.1"))))
        overlay["rules"] = [{"rule_id": rule, "family": "DFM", "metric": metric, "comparator": ">=", "title": rule}
                            for rule, metric in (("SHOP.TILT", "centring_tilt_arcsec"),
                                                 ("SHOP.SIZE", "imperfection_size_mm"))]
        profile = pf.build([pf.bundled_layer("public-screening"), pf.Layer(overlay, "shop", "sha")])
        body = ev.evaluate(measure([fx.part()], None, spec), profile, ev.Selection(families=("DFM",)))
        return {row["subject"]["id"]: row for row in body["rows"] if row["rule_id"].startswith("SHOP.")}

    def test_a_text_is_compared_in_the_unit_of_the_limit(self):
        rows = self.rows("4/ 3'", "5/ 3 x 0.16; C2 x 0.4")
        self.assertEqual({key: (row["outcome"], row["metric"]["value"]) for key, row in rows.items() if key != "L1/S2"},
                         {"L1": ("PASS", "180"), "L1/S1": ("PASS", "0.16")})
        rows = self.rows("4/ 30\"", "5/ 1 x 0.04")
        self.assertEqual((rows["L1"]["outcome"], rows["L1/S1"]["outcome"]), ("ADVISORY", "ADVISORY"))
        self.assertIn("30 arcsec", rows["L1"]["message"])

    def test_a_text_that_states_no_such_number_is_unknown_with_the_reason(self):
        for centering, imperfections, reasons in (
                ("4/ 2", "5/ 60-40", {"L1": "UNINTERPRETED_DECLARATION", "L1/S1": "UNINTERPRETED_DECLARATION"}),
                ("4/Δ30\"", "5/T3", {"L1": "UNINTERPRETED_DECLARATION", "L1/S1": "NO_IMPERFECTION_SIZE"})):
            with self.subTest(centering):
                rows = self.rows(centering, imperfections)
                self.assertEqual({key: row["reason"] for key, row in rows.items() if key != "L1/S2"}, reasons)
                self.assertEqual({rows[key]["outcome"] for key in reasons}, {"NOT_EVALUATED"})

    def test_no_text_is_no_requirement(self):
        rows = self.rows(None, None)
        self.assertEqual({row["reason"] for row in rows.values()}, {"NO_REQUIREMENT"})


SCR_RULES = tuple(f"SCR.{key}.{grade}" for key in ("CT_TOL", "OD_TOL", "RADIUS_TOL", "FORM_PV", "SLOPE_ERR")
                  for grade in ("PRECISION", "TIGHTEST"))


def scr_rows(part: lm.LensPart, part_requirements: dict, profile=None) -> dict[tuple[str, str], dict]:
    """The bundled profile's (or ``profile``'s) screening rows of ``part`` (element id L1), by (rule, subject)."""

    doc = parse(fx.requirements({"L1": part_requirements}))
    body = ev.evaluate(measure([part], doc), profile or pf.load(), ev.Selection(families=("DFM",), rules=SCR_RULES))
    return {(row["rule_id"], row["subject"]["id"]): row for row in body["rows"]}


def form_request(pv_um: str = "0.7", definition: str | None = "IRREGULARITY", domain: str | None = None) -> dict:
    form: dict = {"pv": {"value": pv_um, "unit": "um"}}
    if definition is not None:
        form["definition"] = definition
    if domain is not None:
        form["test_domain"] = {"diameter_mm": domain}
    return {"surfaces": {"S1": {"form": form}}}


class LimitDefinitions(unittest.TestCase):
    """A limit row is compared only with a request of the definition its source states: the slope-error window, what
    a form PV covers (power excluded or included), the test domain, a round part. An absent or other definition gives
    NOT_EVALUATED with the reason, or the profile is refused, never a PASS."""

    WINDOWLESS = (
        {"limit_id": "U.NOWIN", "rule_id": "SCR.SLOPE_ERR.PRECISION", "scope": {"process": "CNC_ASPHERE"}},
        {"limit_id": "U.NOWIN4", "rule_id": "SCR.SLOPE_ERR.PRECISION",
         "scope": {"process": "CNC_ASPHERE", "outline_diameter_mm": "[10,200]", "element_shape": "ROUND",
                   "surface_shape": "PLANE|SPHERE|CONIC|EVEN_ASPHERE"}},
        # the bundled 1 mm row redefined with its window cell dropped
        {"limit_id": "SCR.SLOPE_ERR.PRECISION.CNC", "rule_id": "SCR.SLOPE_ERR.PRECISION", "value": "0.35",
         "scope": {"process": "CNC_ASPHERE", "outline_diameter_mm": "[10,200]"}},
        {"limit_id": "U.NOWIN.T", "rule_id": "SCR.SLOPE_ERR.TIGHTEST", "scope": {}},
    )

    def test_window_less_slope_row_never_passes(self):
        for row in self.WINDOWLESS:
            profile, problems = build_or_problems(row)
            self.assertIsNone(profile, row["limit_id"])
            self.assertIn(("DEFINITION_NOT_STATED", f"limits[{row['limit_id']}].scope.slope_window_mm"), problems,
                          row["limit_id"])
        # a window range is not one window: slope errors cannot be scaled between windows
        for window in ("[1,)", "[0.5,2]", "(0,100]"):
            row = {"limit_id": "U.RANGE", "rule_id": "SCR.SLOPE_ERR.PRECISION",
                   "scope": {"process": "CNC_ASPHERE", "slope_window_mm": window}}
            self.assertEqual(build_or_problems(row)[1],
                             [("DEFINITION_NOT_SINGLE", "limits[U.RANGE].scope.slope_window_mm")], window)
        # a DISABLED row states no limit, so it needs no window
        profile, problems = build_or_problems({"limit_id": "U.OFF", "rule_id": "SCR.SLOPE_ERR.PRECISION",
                                               "scope": {"process": "CNC_ASPHERE", "material": "N-BK7"},
                                               "policy": "DISABLED"})
        self.assertEqual(problems, [])
        self.assertIsNotNone(profile)

    def test_window_less_slope_row_is_refused_by_the_command(self):
        with TempDir() as tmp:
            overlay = fx.write_json(tmp, "shop.json", user_overlay(self.WINDOWLESS[0]))
            code, _, err = invoke(dfx_tool.main, ["profile", "validate", str(overlay)])
            error = json.loads(err.strip().splitlines()[-1])["error"]
            self.assertEqual((code, error["code"]), (4, "PROFILE_INVALID"))
            self.assertEqual([(p["code"], p["path"]) for p in error["problems"]],
                             [("DEFINITION_NOT_STATED", "limits[U.NOWIN].scope.slope_window_mm")])
            for window in ("100", None):
                slope = {"value": "0.36", "unit": "um/mm"} if window is None else \
                    {"value": "0.36", "unit": "um/mm", "window_mm": window}
                request = fx.write_json(tmp, "req.json", fx.requirements({"L1": {"surfaces": {"S1": {
                    "slope_error": slope}}}}))
                code, report, err = invoke(dfx_tool.main, ["check", str(tmp / "missing-project.json"),
                                                           "--requirements", str(request), "--overlay", str(overlay),
                                                           "--family", "dfm", "--out", str(tmp / "out")])
                self.assertEqual((code, json.loads(err.strip().splitlines()[-1])["error"]["code"]),
                                 (4, "PROFILE_INVALID"), window)
                self.assertIsNone(report)
                self.assertFalse((tmp / "out").exists())

    def test_form_row_states_what_its_pv_covers(self):
        row = {"limit_id": "U.FORM", "rule_id": "SCR.FORM_PV.PRECISION", "value": "500", "unit": "nm",
               "scope": {"process": "CNC_ASPHERE"}}
        self.assertEqual(build_or_problems(row)[1],
                         [("DEFINITION_NOT_STATED", "limits[U.FORM].scope.form_definition")])
        both = dict(row, scope={"process": "CNC_ASPHERE", "form_definition": "IRREGULARITY|TOTAL",
                                "material": "N-BK7"})
        profile, problems = build_or_problems(both)
        self.assertEqual(problems, [])
        rows = scr_rows(fx.conic_example(), form_request("0.6", "TOTAL"), profile)
        self.assertEqual(rows[("SCR.FORM_PV.PRECISION", "L1/S1")]["limit"]["limit_id"], "U.FORM")

    def test_form_pv_definition(self):
        # Optimax and SCHOTT grades are irregularity (power excluded): only an irregularity request is compared.
        for part, pv in ((fx.sphere_part(outline_radius="20", clear="18"), "0.2"), (fx.conic_example(), "0.7")):
            irregularity = scr_rows(part, form_request(pv, "IRREGULARITY"))
            self.assertEqual(irregularity[("SCR.FORM_PV.PRECISION", "L1/S1")]["outcome"], "PASS")
            self.assertEqual(irregularity[("SCR.FORM_PV.PRECISION", "L1/S1")]["metric"]["context"]
                             ["form_definition"], "IRREGULARITY")
            total = scr_rows(part, form_request(pv, "TOTAL"))
            unstated = scr_rows(part, form_request(pv, None))
            for rule_id in ("SCR.FORM_PV.PRECISION", "SCR.FORM_PV.TIGHTEST"):
                self.assertEqual((total[(rule_id, "L1/S1")]["outcome"], total[(rule_id, "L1/S1")]["reason"]),
                                 ("NOT_EVALUATED", pf.NO_LIMIT_IN_SCOPE), rule_id)
                row = unstated[(rule_id, "L1/S1")]
                self.assertEqual((row["outcome"], row["reason"]), ("NOT_EVALUATED", pf.SCOPE_ATTRIBUTE_UNKNOWN))
                self.assertIn("form_definition", row["message"])
                self.assertIsNone(row["limit"])

    def test_rectangular_part_finds_no_round_lens_limit(self):
        request = {"centre_thickness_tolerance_mm": "0.05", "outline_tolerance_mm": {"plus": "0", "minus": "0.025"},
                   "surfaces": {"S1": {"radius_tolerance": {"percent": "0.1"},
                                       "form": {"pv": {"value": "0.2", "unit": "um"},
                                                "definition": "IRREGULARITY"}}}}
        front = fx.surface("S1", lm.FRONT, 0.0, radius="150", clear=fx.rectangle("18", "13"))
        back = fx.surface("S2", lm.BACK, 6.0, clear=fx.rectangle("18", "13"))
        rectangle = fx.part(front=front, back=back, ct="6", shape=fx.rectangle("20", "15"))
        round_part = fx.sphere_part(radius="150", outline_radius="20", clear="18", ct="6")
        rect_rows, round_rows = scr_rows(rectangle, request), scr_rows(round_part, request)
        for key in ("CT_TOL", "OD_TOL", "RADIUS_TOL", "FORM_PV"):
            for grade in ("PRECISION", "TIGHTEST"):
                subject = "L1" if key in ("CT_TOL", "OD_TOL") else "L1/S1"
                row = rect_rows[(f"SCR.{key}.{grade}", subject)]
                self.assertEqual((row["outcome"], row["reason"]), ("NOT_EVALUATED", pf.NO_LIMIT_IN_SCOPE),
                                 (key, grade))
                self.assertEqual(row["metric"]["context"]["element_shape"], "RECTANGULAR")
                # the same request on a round part is still screened
                self.assertNotEqual(round_rows[(f"SCR.{key}.{grade}", subject)]["outcome"], "NOT_EVALUATED",
                                    (key, grade))
        self.assertEqual(round_rows[("SCR.OD_TOL.PRECISION", "L1")]["outcome"], "PASS")

    def test_form_test_domain_beyond_the_clear_aperture(self):
        part = fx.conic_example()  # clear aperture Ø36, outline Ø40
        for domain in ("39", "45", "36.001"):
            for rule_id in ("SCR.FORM_PV.PRECISION", "SCR.FORM_PV.TIGHTEST"):
                row = scr_rows(part, form_request("0.07", domain=domain))[(rule_id, "L1/S1")]
                self.assertEqual((row["outcome"], row["reason"]), ("NOT_EVALUATED", pf.NO_LIMIT_IN_SCOPE), domain)
                self.assertEqual(row["metric"]["context"]["domain"], "MACHINED")
        for domain in ("36", "30", None):
            rows = scr_rows(part, form_request("0.07", domain=domain))
            self.assertEqual(rows[("SCR.FORM_PV.PRECISION", "L1/S1")]["outcome"], "ADVISORY", domain)
            self.assertEqual(rows[("SCR.FORM_PV.TIGHTEST", "L1/S1")]["outcome"], "PASS", domain)


@requires_engine
class EngineTests(unittest.TestCase):
    def test_several_lenses_project(self):
        from tests import lens_export_fixtures as lx

        from os_optics_kit.cad import lens_source

        with TempDir() as tmp:
            selection = lens_source.read_selection(fx.write_json(tmp, "p.json", lx.several_lenses_project()), [],
                                                   all_lenses=True)
            spec = spec_document({"schema": "os-optics-kit.lens-spec", "schema_version": 1,
                                  "defaults": {"centre_thickness_tolerance": 0.05}})
            req_doc = rq.load_requirements(fx.write_json(tmp, "r.json", fx.requirements(
                {"D1:G2": {"centre_thickness_tolerance_mm": {"plus": "0.02", "minus": "0.04"}}})))
            rq.check_part_keys(req_doc, selection.lens_ids)
        found = by_key(screening.measure(selection.parts, rq.for_parts(selection.parts, req_doc, spec),
                                         selection.problems))
        ids = {p.element_id for p in selection.parts}
        self.assertEqual(ids, {"L1", "L2", "L3", "D1:G1", "D1:G2", "C1"})
        for element_id in ids:
            self.assertEqual(found[("centre_thickness_tolerance_mm", element_id)].state, "EXACT")
        self.assertEqual(found[("centre_thickness_tolerance_mm", "D1:G2")].value, Decimal("0.03"))
        self.assertEqual(found[("centre_thickness_tolerance_mm", "L1")].value, Decimal("0.05"))
        self.assertNotIn("surface_shape", found[("radius_tolerance_percent", "C1/S1")].context, "cylinder")
        self.assertEqual(found[("radius_tolerance_percent", "L3/S1")].context["surface_shape"], "EVEN_ASPHERE")

    def test_unsupported_project(self):
        from tests import lens_export_fixtures as lx

        from os_optics_kit.cad import lens_source

        with TempDir() as tmp:
            selection = lens_source.read_selection(fx.write_json(tmp, "p.json", lx.unsupported_project()), [],
                                                   all_lenses=True)
        found = by_key(screening.measure(selection.parts, rq.for_parts(selection.parts, None), selection.problems))
        for element_id in ("Z1", "TR1"):
            ct = found[("centre_thickness_tolerance_mm", element_id)]
            self.assertEqual((ct.state, ct.reason), ("OUT_OF_MODEL_SCOPE", "SURFACE_SHAPE_UNSUPPORTED"))
            self.assertEqual(found[("form_pv_tolerance_nm", f"{element_id}/S1")].state, "OUT_OF_MODEL_SCOPE")
        self.assertEqual(found[("centre_thickness_tolerance_mm", "L1")].reason, "NO_REQUIREMENT")


if __name__ == "__main__":
    unittest.main()
