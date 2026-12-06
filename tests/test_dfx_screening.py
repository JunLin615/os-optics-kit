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
from tests.workflow_fixtures import TempDir, requires_engine

from os_optics_kit.cad import lens_model as lm
from os_optics_kit.dfx import evaluate as ev, metrics, model, profile as pf, requirements as rq, screening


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
                               "form_pv_tolerance_nm", "slope_error_tolerance_um_per_mm"])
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
        self.assertEqual(len(found), 2 + 3 * 2)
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

    def test_uninterpreted_texts(self):
        found = by_key(measure([fx.part()], None, spec_document(SPEC)))
        form = found[("form_pv_tolerance_nm", "L1/S1")]
        self.assertEqual((form.state, form.reason), ("MISSING_INPUT", "UNINTERPRETED_DECLARATION"))
        self.assertIn("'3/ 2(0.5)'", form.message)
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
