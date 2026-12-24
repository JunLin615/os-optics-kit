"""The DFX capability profile (``dfx.profile``): validation codes, the scope grammar, limit resolution, layering, the
effective digest and loading. Pure: the metric catalog is the synthetic ``dfx_fixtures_core.CATALOG``."""

from __future__ import annotations

import copy
from decimal import Decimal
import json
import random
import unittest

from tests import dfx_fixtures_core as fx
from tests.workflow_fixtures import TempDir

from os_optics_kit import workflow_common as wc
from os_optics_kit.dfx import profile as pf


def codes(document, base=None) -> set[str]:
    return {problem.code for problem in pf.validate(document, base)}


def problems_of(document, code, base=None) -> list[pf.Problem]:
    return [problem for problem in pf.validate(document, base) if problem.code == code]


def mutate(change) -> dict:
    doc = fx.base_profile()
    change(doc)
    return doc


def limit(doc, limit_id) -> dict:
    return fx.by_id(doc["limits"], "limit_id", limit_id)


def layer(document, name="layer") -> pf.Layer:
    return pf.Layer(document, name, f"sha-{name}")


class BundledProfile(unittest.TestCase):
    """The bundled default profile validates against the real metric catalog."""

    def test_bundled_default_validates(self) -> None:
        profile = pf.load()
        self.assertEqual(profile.profile_id, "public-screening")
        self.assertEqual(profile.status, pf.PUBLIC_SCREENING)
        self.assertEqual(profile.layers[0]["sha256"], "bundled:public-screening")
        self.assertIn(profile.statement, profile.notices())
        self.assertNotIn("approved", profile.status.lower())

    def test_unknown_profile_names_bundled(self) -> None:
        for name in ("draft", "quote", "tight"):
            with self.assertRaises(wc.WorkflowError) as caught:
                pf.load(name)
            self.assertEqual(caught.exception.code, "PROFILE_UNKNOWN")
            self.assertEqual(caught.exception.details["bundled"], ["public-screening"])


class Validation(fx.CatalogPatched):
    def test_base_is_valid(self) -> None:
        self.assertEqual(pf.validate(fx.base_profile()), [])

    def test_structure_codes(self) -> None:
        self.assertEqual(codes(mutate(lambda d: d.update(schema="other"))), {"BAD_SCHEMA"})
        self.assertEqual(codes(mutate(lambda d: d.update(schema_version=2))), {"BAD_SCHEMA_VERSION"})
        self.assertEqual(codes(mutate(lambda d: d.update(schema_version=True))), {"BAD_SCHEMA_VERSION"})
        self.assertEqual(codes(mutate(lambda d: d.update(schema_version=Decimal("1.0")))), {"BAD_SCHEMA_VERSION"})
        self.assertEqual(codes(mutate(lambda d: d.update(schema_version=1.0))), {"BAD_SCHEMA_VERSION"})
        self.assertIn("MISSING_FIELD", codes(mutate(lambda d: d.pop("title"))))
        self.assertIn("MISSING_FIELD", codes(mutate(lambda d: d.pop("limits"))))
        self.assertIn("UNKNOWN_FIELD", codes(mutate(lambda d: d.update(approved=True))))
        self.assertIn("BAD_KIND", codes(mutate(lambda d: d.update(kind="PATCH"))))
        self.assertIn("BAD_STATUS", codes(mutate(lambda d: d.update(status="APPROVED"))))
        self.assertIn("BAD_ID", codes(mutate(lambda d: d["sources"][0].update(source_id="bad id"))))
        self.assertIn("BAD_FIELD", codes(mutate(lambda d: d["sources"][0].update(accessed="1 Dec 2026"))))
        self.assertIn("BAD_ENUM", codes(mutate(lambda d: d["processes"][0].update(kind="MAGIC"))))
        self.assertIn("BAD_ENUM", codes(mutate(lambda d: d["methods"][0].update(coverage="POINT"))))

    def test_duplicate_id(self) -> None:
        found = problems_of(mutate(lambda d: d["sources"].append(copy.deepcopy(d["sources"][0]))), "DUPLICATE_ID")
        self.assertEqual([p.path for p in found], ["sources[#3].source_id"])
        self.assertIn("DUPLICATE_ID", codes(mutate(lambda d: d["limits"].append(dict(d["limits"][0])))))

    def test_reference_codes(self) -> None:
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-THICK").update(rule_id="R-NONE"))), {"UNKNOWN_RULE"})
        self.assertEqual(codes(mutate(lambda d: d["rules"][0].update(metric="nothing_mm"))), {"UNKNOWN_METRIC"})
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-THICK").update(source_refs=["S-9"]))), {"UNKNOWN_SOURCE"})
        self.assertEqual(codes(mutate(lambda d: d["methods"][0]["published_specs"][0].update(source_refs=["S-9"]))),
                         {"UNKNOWN_SOURCE"})
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-SLOPE").update(scope={"process": "P-NONE"}))),
                         {"UNKNOWN_PROCESS"})

    def test_enum_codes(self) -> None:
        self.assertEqual(codes(mutate(lambda d: d["rules"][0].update(family="DFA"))), {"BAD_FAMILY"})
        self.assertEqual(codes(mutate(lambda d: d["rules"][0].update(family="DFX"))), {"BAD_FAMILY"})
        self.assertEqual(codes(mutate(lambda d: d["rules"][0].update(comparator="=="))), {"BAD_COMPARATOR"})
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-THICK").update(policy="STRICT"))), {"BAD_POLICY"})
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-THICK").update(basis="GUESS"))), {"BAD_BASIS"})
        self.assertEqual(codes(mutate(lambda d: d["sources"][0].update(evidence_type="BLOG"))), {"BAD_EVIDENCE_TYPE"})

    def test_units(self) -> None:
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-THICK").update(unit="deg"))), {"WRONG_UNIT"})
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-THICK").update(unit="furlong"))), {"WRONG_UNIT"})
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-SLOPE").update(unit="arcsec"))), set())
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-RATIO").update(unit="%", value="400"))), set())

    def test_numbers(self) -> None:
        for bad in ("1,0", "NaN", "inf", "1e", " 1", "", True):
            doc = mutate(lambda d, v=bad: limit(d, "L-THICK").update(value=v))
            expected = "INCOMPLETE_THRESHOLD" if bad == "" else "BAD_NUMBER"
            self.assertIn(expected, codes(doc), bad)
        for good in ("1", "+1.5", "-0.5", ".5", "1e-3", "2E+1", Decimal("1.25"), 2):
            self.assertEqual(codes(mutate(lambda d, v=good: limit(d, "L-THICK").update(value=v))), set(), good)
        self.assertIn("BAD_NUMBER", codes(mutate(lambda d: d["methods"][0]["envelope"].update(max_slope_deg="x"))))
        # a limit value is bounded, so a report never expands it into a million digits
        for bad in ("1e999999", "-1e999999", "1e12", "1e-13"):
            found = problems_of(mutate(lambda d, v=bad: limit(d, "L-THICK").update(value=v)), "BAD_NUMBER")
            self.assertEqual([p.path for p in found], ["limits[L-THICK].value"], bad)

    def test_scope_codes(self) -> None:
        for bad in ("[0,25", "[5,1]", "(,)", "[1,1)", "[,5]", "[0;5]", "[ 0,5]", "0..5", 5):
            doc = mutate(lambda d, v=bad: limit(d, "L-THICK-SMALL").update(scope={"outline_diameter_mm": v}))
            self.assertEqual(codes(doc), {"BAD_SCOPE"}, bad)
        doc = mutate(lambda d: limit(d, "L-THICK-SMALL").update(scope={"colour": "RED"}))
        self.assertEqual(codes(doc), {"UNSUPPORTED_CONDITION"})
        doc = mutate(lambda d: limit(d, "L-SLOPE").update(scope={"process": "P-POLISH", "surface_shape": "TORUS"}))
        self.assertEqual(codes(doc), {"UNSUPPORTED_CONDITION"})
        doc = mutate(lambda d: limit(d, "L-SLOPE").update(scope={"process": "P-POLISH", "surface_shape": "SPHERE|"}))
        self.assertEqual(codes(doc), {"BAD_SCOPE"})
        # an attribute the rule's metric never states: the row could never apply
        doc = mutate(lambda d: limit(d, "L-THICK-SMALL").update(scope={"test_diameter_mm": "[0,10)"}))
        found = problems_of(doc, "UNSUPPORTED_CONDITION")
        self.assertEqual([p.path for p in found], ["limits[L-THICK-SMALL].scope.test_diameter_mm"])
        # an empty predicate is unconstrained
        doc = mutate(lambda d: limit(d, "L-THICK-SMALL").update(scope={"outline_diameter_mm": "[0,10)",
                                                                       "material": ""}))
        self.assertEqual(codes(doc), set())

    def test_incomplete_threshold(self) -> None:
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-THICK").pop("value"))), {"INCOMPLETE_THRESHOLD"})
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-THICK").pop("unit"))), {"INCOMPLETE_THRESHOLD"})
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-THICK").update(source_refs=[]))), {"INCOMPLETE_THRESHOLD"})
        # DISABLED rows may omit value, unit and sources (L-THICK-CAF2 does)
        self.assertNotIn("value", limit(fx.base_profile(), "L-THICK-CAF2"))

    def test_missing_assumption(self) -> None:
        self.assertEqual(codes(mutate(lambda d: limit(d, "L-SLOPE-ASPH").pop("assumption"))), {"MISSING_ASSUMPTION"})

    def test_uncertainty_and_public_status(self) -> None:
        qualified = {"value": "150", "unit": "nm", "k": "2", "basis": "USER_QUALIFIED", "source_refs": ["S-1"],
                     "applies_to": {"surface_shape": "SPHERE"}}
        doc = mutate(lambda d: d["methods"][0].update(expanded_uncertainty=dict(qualified)))
        self.assertEqual(codes(doc), {"PUBLIC_STATUS_MISMATCH"})
        doc["status"] = pf.USER_DEFINED
        self.assertEqual(codes(doc), set())
        for change, expected in ((dict(k="0"), "BAD_UNCERTAINTY"), (dict(basis="BROCHURE"), "BAD_UNCERTAINTY"),
                                 (dict(unit="deg"), "WRONG_UNIT"), (dict(value="x"), "BAD_NUMBER"),
                                 (dict(value="1e999999"), "BAD_NUMBER")):
            bad = copy.deepcopy(doc)
            bad["methods"][0]["expanded_uncertainty"].update(change)
            self.assertEqual(codes(bad), {expected}, change)
        bad = copy.deepcopy(doc)
        del bad["methods"][0]["expanded_uncertainty"]["k"]
        self.assertEqual(codes(bad), {"BAD_UNCERTAINTY"})
        public = mutate(lambda d: limit(d, "L-THICK").update(basis="SUPPLIER_STATED"))
        self.assertEqual(codes(public), {"PUBLIC_STATUS_MISMATCH"})
        public["status"] = pf.SUPPLIER_STATED
        self.assertEqual(codes(public), set())

    def test_envelope(self) -> None:
        for change in (dict(colour="red"), dict(shapes=["TORUS"]), dict(shapes=[]), dict(inflection_allowed="no"),
                       dict(max_slope_deg="-1"), dict(requires=["max_test_diameter_mm"])):
            doc = mutate(lambda d, c=change: d["methods"][0]["envelope"].update(c))
            self.assertEqual(codes(doc), {"BAD_ENVELOPE"}, change)

    def test_numbers_out_of_range(self) -> None:
        # a number that would expand into a million digits in the report is refused where it is written
        for key in ("max_r_number", "max_convex_radius_mm", "max_test_diameter_mm"):
            doc = mutate(lambda d, k=key: d["methods"][0]["envelope"].update({k: "1e999999"}))
            self.assertEqual(codes(doc), {"BAD_NUMBER"}, key)

    def test_departure_reference(self) -> None:
        def envelope(**change):
            return mutate(lambda d: d["methods"][0]["envelope"].update(change))

        for reference in ("VERTEX_AND_RIM", "MINIMAX_SPHERE", "UNSTATED"):
            self.assertEqual(codes(envelope(max_departure_um="10", departure_reference=reference)), set(), reference)
        found = problems_of(envelope(max_departure_slope_um_per_mm="0.3"), "MISSING_DEPARTURE_REFERENCE")
        self.assertEqual([p.path for p in found], ["methods[M-FIZ].envelope.departure_reference"])
        self.assertEqual(codes(envelope(max_departure_um="10", departure_reference="BEST_FIT")), {"BAD_ENVELOPE"})
        self.assertEqual(codes(envelope(requires=["departure_reference"])), {"BAD_ENVELOPE"})

    def test_configurations(self) -> None:
        def with_configurations(*configurations, **envelope):
            def change(d):
                d["methods"][0]["envelope"].update(envelope)
                d["methods"][0]["configurations"] = [dict(c) for c in configurations]
            return mutate(change)

        good = {"configuration_id": "TS-1", "title": "Sphere 1", "envelope": {"min_r_number": "1.5"},
                "source_refs": ["S-1"], "note": "row 1"}
        self.assertEqual(codes(with_configurations(good, dict(good, configuration_id="TS-2"))), set())
        found = problems_of(with_configurations(good, good), "DUPLICATE_ID")
        self.assertEqual([p.path for p in found], ["methods[M-FIZ].configurations[#1].configuration_id"])
        self.assertEqual(codes(with_configurations(dict(good, envelope={"colour": "red"}))), {"BAD_ENVELOPE"})
        self.assertEqual(codes(with_configurations(dict(good, source_refs=["S-NONE"]))), {"UNKNOWN_SOURCE"})
        self.assertEqual(codes(with_configurations(dict(good, colour="red"))), {"UNKNOWN_FIELD"})
        self.assertEqual(codes(with_configurations({k: v for k, v in good.items() if k != "title"})),
                         {"MISSING_FIELD"})
        self.assertEqual(codes(with_configurations(dict(good, configuration_id="bad id"))), {"BAD_ID"})
        # a departure limit in either the method or the configuration needs the reference sphere in the combination
        found = problems_of(with_configurations(dict(good, envelope={"max_departure_um": "5"})),
                            "MISSING_DEPARTURE_REFERENCE")
        self.assertEqual([p.path for p in found], ["methods[M-FIZ].configurations[TS-1].envelope.departure_reference"])
        self.assertEqual(codes(with_configurations(dict(good, envelope={"max_departure_um": "5"}),
                                                   departure_reference="UNSTATED")), set())
        # an R-number band: the lower bound may not exceed the upper one, in the combination with the method's
        band = dict(good, envelope={"min_r_number": "3.33", "max_r_number": "19.95"})
        self.assertEqual(codes(with_configurations(band)), set())
        found = problems_of(with_configurations(dict(good, envelope={"max_r_number": "0.5"})), "BAD_ENVELOPE")
        self.assertEqual([p.path for p in found], ["methods[M-FIZ].configurations[TS-1].envelope.max_r_number"])
        self.assertEqual(codes(with_configurations(good, max_r_number="1")), {"BAD_ENVELOPE"}, "1.5 above 1")
        self.assertEqual(codes(with_configurations(band, min_test_diameter_mm="20", max_test_diameter_mm="10")),
                         {"BAD_ENVELOPE"})
        normalized = pf.normalize(with_configurations(good))
        self.assertEqual(normalized["methods"][0]["configurations"], [good])
        self.assertNotIn("configurations", pf.normalize(with_configurations())["methods"][0])

    def test_uncertainty_applicability(self) -> None:
        def with_uncertainty(**fields):
            uncertainty = {"value": "150", "unit": "nm", "k": "2", "basis": "USER_QUALIFIED", "source_refs": ["S-1"],
                           "conditions": "Only qualified for flat surfaces up to diameter 20 mm.", **fields}
            doc = mutate(lambda d: d["methods"][0].update(expanded_uncertainty=uncertainty))
            doc["status"] = pf.USER_DEFINED
            return doc

        # free text only, or an empty binding: valid, but never a number (dft tests: UNBOUND)
        self.assertEqual(codes(with_uncertainty()), set())
        self.assertEqual(codes(with_uncertainty(applies_to={})), set())
        self.assertEqual(codes(with_uncertainty(subjects=[])), set())
        self.assertEqual(codes(with_uncertainty(applies_to={"surface_shape": "PLANE", "test_diameter_mm": "[0,20]"})),
                         set())
        self.assertEqual(codes(with_uncertainty(subjects=["A1/S1", "SN/L4:G1"])), set())
        self.assertEqual(codes(with_uncertainty(applies_to={"test_diameter_mm": "[0,20"})), {"BAD_SCOPE"})
        self.assertEqual(codes(with_uncertainty(applies_to={"surface_shape": "TORUS"})), {"UNSUPPORTED_CONDITION"})
        found = problems_of(with_uncertainty(applies_to={"process": "P-POLISH"}), "UNSUPPORTED_CONDITION")
        self.assertEqual([p.path for p in found], ["methods[M-FIZ].expanded_uncertainty.applies_to.process"])
        self.assertEqual(codes(with_uncertainty(subjects=["A1@CLEAR"])), {"BAD_ID"})
        self.assertEqual(codes(with_uncertainty(subjects="A1")), {"BAD_FIELD"})

    def test_an_applies_to_that_excludes_nothing_is_warned_about(self) -> None:
        def warnings(**fields) -> list[str]:
            uncertainty = {"value": "150", "unit": "nm", "k": "2", "basis": "USER_QUALIFIED", "source_refs": ["S-1"],
                           **fields}
            doc = mutate(lambda d: d["methods"][0].update(expanded_uncertainty=uncertainty))
            doc["status"] = pf.USER_DEFINED
            profile = pf.build([pf.Layer(doc, "mine.json", "")])
            self.assertEqual(profile.notices()[1:], profile.uncertainty_warnings())
            return profile.uncertainty_warnings()

        for applies_to in ({"characteristic": "SURFACE_FORM"}, {"test_diameter_mm": "[0,)"},
                           {"test_diameter_mm": "(-1,)"}, {"surface_form": "CONVEX|CONCAVE|PLANO|MIXED"},
                           {"domain": "CLEAR|MACHINED"}, {"characteristic": "SURFACE_FORM", "test_diameter_mm": "(0,)"}):
            with self.subTest(applies_to=applies_to):
                found = warnings(applies_to=applies_to)
                self.assertEqual(len(found), 1)
                self.assertIn("M-FIZ", found[0])
                self.assertEqual(warnings(applies_to=applies_to, subjects=["A1"]), [], "subjects bind it")
                self.assertEqual(warnings(applies_to={**applies_to, "surface_shape": "PLANE"}), [])
        for applies_to in (None, {}, {"surface_form": "CONVEX|CONCAVE"}, {"test_diameter_mm": "[0,1000]"},
                           {"test_diameter_mm": "[5,)"}, {"material": "N-BK7"}, {"domain": "CLEAR"}):
            with self.subTest(applies_to=applies_to):
                self.assertEqual(warnings(applies_to=applies_to), [])

    def test_ambiguous_default_process(self) -> None:
        doc = mutate(lambda d: d["processes"][1]["default_for_shapes"].append("SPHERE"))
        self.assertEqual(codes(doc), {"AMBIGUOUS_DEFAULT_PROCESS"})


class Overlap(fx.CatalogPatched):
    def with_rows(self, *scopes: dict) -> dict:
        doc = fx.base_profile()
        doc["limits"] = [row for row in doc["limits"] if row["rule_id"] != "R-THICK"]
        for index, scope in enumerate(scopes):
            doc["limits"].append({"limit_id": f"X{index}", "rule_id": "R-THICK", "scope": scope, "value": str(index + 1),
                                  "unit": "mm", "policy": "HARD", "basis": "PUBLISHED_TYPICAL", "source_refs": ["S-1"]})
        return doc

    def test_same_specificity_overlap(self) -> None:
        self.assertEqual(codes(self.with_rows({"outline_diameter_mm": "[0,10)"}, {"outline_diameter_mm": "[5,20)"})),
                         {"AMBIGUOUS_OVERLAP"})
        # touching closed ends share 10
        self.assertEqual(codes(self.with_rows({"outline_diameter_mm": "[0,10]"}, {"outline_diameter_mm": "[10,20)"})),
                         {"AMBIGUOUS_OVERLAP"})
        # attributes constrained by one row only can always match: equally specific rows on different attributes
        self.assertEqual(codes(self.with_rows({"outline_diameter_mm": "[0,10)"}, {"material": "N-BK7"})),
                         {"AMBIGUOUS_OVERLAP"})
        self.assertEqual(codes(self.with_rows({}, {})), {"AMBIGUOUS_OVERLAP"})

    def test_disjoint_nested_and_identical_rows(self) -> None:
        self.assertEqual(codes(self.with_rows({"outline_diameter_mm": "[0,10)"}, {"outline_diameter_mm": "[10,20)"})),
                         set())
        self.assertEqual(codes(self.with_rows({"outline_diameter_mm": "(,10)"}, {"outline_diameter_mm": "[10,)"})),
                         set())
        self.assertEqual(codes(self.with_rows({"material": "N-BK7|N-SF5"}, {"material": "CAF2"})), set())
        # nested scopes of different specificity: the more specific row wins, no ambiguity
        self.assertEqual(codes(self.with_rows({}, {"outline_diameter_mm": "[0,10)"},
                                              {"outline_diameter_mm": "[0,10)", "material": "CAF2"})), set())
        # two rows that decide every subject alike are not ambiguous
        doc = self.with_rows({"outline_diameter_mm": "[0,10)"}, {"outline_diameter_mm": "[5,20)"})
        doc["limits"][-1].update(value="1", scope={"outline_diameter_mm": "[0,10)"})
        self.assertEqual(codes(doc), set())


class ScopeGrammar(unittest.TestCase):
    def test_interval_ends(self) -> None:
        closed = pf.parse_predicate("outline_diameter_mm", "[10,25]")
        half = pf.parse_predicate("outline_diameter_mm", "[10,25)")
        opened = pf.parse_predicate("outline_diameter_mm", "(10,25)")
        assert isinstance(closed, pf.Interval) and isinstance(half, pf.Interval) and isinstance(opened, pf.Interval)
        for value, expected in (("10", (True, True, False)), ("25", (True, False, False)),
                                ("10.0000001", (True, True, True)), ("9.99", (False, False, False))):
            number = Decimal(value)
            self.assertEqual((closed.contains(number), half.contains(number), opened.contains(number)), expected, value)
        above = pf.parse_predicate("outline_diameter_mm", "[25,)")
        below = pf.parse_predicate("outline_diameter_mm", "(,1e1]")
        assert isinstance(above, pf.Interval) and isinstance(below, pf.Interval)
        self.assertTrue(above.contains(Decimal("25")) and above.contains(Decimal("1e9")))
        self.assertFalse(above.contains(Decimal("24.999")))
        self.assertTrue(below.contains(Decimal("10")) and below.contains(Decimal("-5")))
        self.assertFalse(below.contains(Decimal("10.0001")))
        self.assertIsNone(pf.parse_predicate("outline_diameter_mm", ""))
        self.assertEqual(pf.parse_predicate("domain", "CLEAR|MACHINED"), pf.TokenSet(frozenset({"CLEAR", "MACHINED"})))

    def test_intersections(self) -> None:
        def iv(text: str) -> pf.Interval:
            interval = pf.parse_predicate("clear_diameter_mm", text)
            assert isinstance(interval, pf.Interval)
            return interval

        self.assertFalse(iv("[0,10)").intersects(iv("[10,20]")))
        self.assertTrue(iv("[0,10]").intersects(iv("[10,20]")))
        self.assertFalse(iv("(,10)").intersects(iv("[10,)")))
        self.assertTrue(iv("(,10]").intersects(iv("[10,)")))
        self.assertTrue(iv("(,)".replace("(,)", "(,5]")).intersects(iv("(,1]")))

    def test_scope_text(self) -> None:
        self.assertEqual(pf.scope_text({"outline_diameter_mm": "[0,25)", "surface_shape": "CONIC|EVEN_ASPHERE",
                                        "material": ""}), "surface_shape=CONIC|EVEN_ASPHERE;outline_diameter_mm=[0,25)")


class Resolution(fx.CatalogPatched):
    def setUp(self) -> None:
        super().setUp()
        self.limits = fx.base_profile()["limits"]

    def test_most_specific_wins(self) -> None:
        resolve = pf.resolve_limit
        self.assertEqual(resolve("R-THICK", {"outline_diameter_mm": Decimal("25")}, self.limits).limit["limit_id"],
                         "L-THICK")
        self.assertEqual(resolve("R-THICK", {"outline_diameter_mm": Decimal("9.9"), "material": "N-BK7"},
                                 self.limits).limit["limit_id"], "L-THICK-SMALL")
        self.assertEqual(resolve("R-THICK", {"outline_diameter_mm": Decimal("10")}, self.limits).limit["limit_id"],
                         "L-THICK")
        self.assertEqual(resolve("R-THICK", {"outline_diameter_mm": Decimal("5"), "material": "CAF2"},
                                 self.limits).limit["limit_id"], "L-THICK-CAF2")
        # an absent attribute never matches a row that constrains it; a row the context cannot decide that is at
        # least as specific as the best match might apply instead: the scope is unknown, not the generic row
        unknown = resolve("R-THICK", {}, self.limits)
        self.assertEqual((unknown.state, unknown.missing), (pf.SCOPE_ATTRIBUTE_UNKNOWN,
                                                            ("material", "outline_diameter_mm")))
        unknown = resolve("R-THICK", {"outline_diameter_mm": Decimal("9.9")}, self.limits)
        self.assertEqual((unknown.state, unknown.missing), (pf.SCOPE_ATTRIBUTE_UNKNOWN, ("material",)))
        # a less specific undecidable row does not hide the best match
        self.assertEqual(resolve("R-THICK", {"outline_diameter_mm": Decimal("5"), "material": "CAF2"},
                                 [*self.limits, dict(self.limits[0], limit_id="L-ANY-PROCESS",
                                                     scope={"process": "P-POLISH"})]).limit["limit_id"],
                         "L-THICK-CAF2")

    def test_no_limit_and_unknown_attribute(self) -> None:
        resolution = pf.resolve_limit("R-SLOPE", {}, self.limits)
        self.assertEqual((resolution.state, resolution.missing), (pf.SCOPE_ATTRIBUTE_UNKNOWN, ("process",)))
        resolution = pf.resolve_limit("R-SLOPE", {"process": "P-OTHER"}, self.limits)
        self.assertEqual(resolution.state, pf.NO_LIMIT_IN_SCOPE)
        self.assertEqual(pf.resolve_limit("R-NONE", {}, self.limits).state, pf.NO_LIMIT_IN_SCOPE)

    def test_ambiguous_limits_defensive(self) -> None:
        limits = [dict(self.limits[0], limit_id="A", value="1"), dict(self.limits[0], limit_id="B", value="2")]
        resolution = pf.resolve_limit("R-THICK", {}, limits)
        self.assertEqual((resolution.state, resolution.candidates), (pf.AMBIGUOUS_LIMITS, ("A", "B")))


def user_overlay() -> dict:
    return fx.overlay(status=pf.USER_DEFINED, statement="My shop's limits.", limits=[
        {"limit_id": "L-THICK", "rule_id": "R-THICK", "scope": {}, "value": "1.5", "unit": "mm",
         "policy": "ADVISORY", "basis": "USER_DEFINED", "source_refs": ["S-MINE"]},
        {"limit_id": "L-SLOPE", "rule_id": "R-SLOPE", "scope": {"process": "P-POLISH"}, "value": "30",
         "unit": "deg", "policy": "HARD", "basis": "USER_DEFINED", "source_refs": ["S-MINE"]},
    ], sources=[{"source_id": "S-MINE", "title": "Our shop", "evidence_type": "USER_DECLARATION"}])


class Layering(fx.CatalogPatched):
    def overlay(self) -> dict:
        return user_overlay()

    def test_overlay_replaces_by_id(self) -> None:
        profile = pf.build([layer(fx.base_profile(), "base"), layer(self.overlay(), "mine")])
        self.assertEqual(profile.status, pf.USER_DEFINED)
        self.assertEqual(profile.profile_id, "test-overlay")
        self.assertEqual(fx.by_id(profile.entries("limits"), "limit_id", "L-THICK")["value"], "1.5")
        self.assertEqual(fx.by_id(profile.entries("limits"), "limit_id", "L-SLOPE")["policy"], "HARD")
        self.assertEqual(len(profile.entries("limits")), len(fx.base_profile()["limits"]))
        self.assertEqual(profile.origin("limits", "L-THICK")["name"], "mine")
        self.assertEqual(profile.origin("limits", "L-OVERLAP")["name"], "base")
        notices = profile.notices()
        self.assertEqual(notices[0], "My shop's limits.")
        self.assertIn(pf.PUBLIC_NOTICE.format(profile_id="test-base", profile_version="1.0"), notices)
        self.assertEqual([record["name"] for record in profile.layers], ["base", "mine"])

    def test_order_of_overlays(self) -> None:
        second = fx.overlay(profile_id="second", limits=[dict(self.overlay()["limits"][0], value="2")])
        first_then_second = pf.build([layer(fx.base_profile()), layer(self.overlay()), layer(second)])
        # directly on the public base an overlay of user-defined limits states its own status
        second_then_first = pf.build([layer(fx.base_profile()), layer(dict(second, status=pf.USER_DEFINED)),
                                      layer(self.overlay())])
        self.assertEqual(fx.by_id(first_then_second.entries("limits"), "limit_id", "L-THICK")["value"], "2")
        self.assertEqual(fx.by_id(second_then_first.entries("limits"), "limit_id", "L-THICK")["value"], "1.5")
        self.assertEqual(first_then_second.profile_id, "second")
        # a statusless overlay inherits USER_DEFINED from the layer before it
        self.assertEqual(first_then_second.status, pf.USER_DEFINED)
        self.assertEqual([r["status"] for r in first_then_second.layers],
                         [pf.PUBLIC_SCREENING, pf.USER_DEFINED, pf.USER_DEFINED])

    def test_statusless_overlay_of_public_limits_keeps_the_notice(self) -> None:
        base = fx.base_profile()
        public = fx.overlay(profile_id="public-2", limits=[dict(row, note="restated") for row in base["limits"]],
                            methods=[dict(m, note="restated") for m in base["methods"]])
        profile = pf.build([layer(base), layer(public)])
        self.assertEqual(profile.status, pf.PUBLIC_SCREENING)
        self.assertIn(pf.PUBLIC_NOTICE.format(profile_id="public-2", profile_version="1"), profile.notices())

    def test_public_notice_dropped_when_nothing_public_survives(self) -> None:
        base = fx.base_profile()
        replacement = fx.overlay(status=pf.USER_DEFINED, methods=[dict(m, title="mine") for m in base["methods"]],
                                 limits=[dict(row, basis="USER_DEFINED") for row in base["limits"]])
        profile = pf.build([layer(base), layer(replacement)])
        self.assertEqual(profile.notices(), [base["statement"]])

    def test_overlay_problems(self) -> None:
        statusless = fx.overlay(limits=self.overlay()["limits"], sources=self.overlay()["sources"])
        problems, _ = pf.validate_layers([layer(fx.base_profile()), layer(statusless, "o")])
        self.assertEqual({p.code for p in problems}, {"PUBLIC_STATUS_MISMATCH"})
        self.assertEqual({p.layer for p in problems}, {"o"})
        dangling = fx.overlay(limits=[dict(self.overlay()["limits"][0], rule_id="R-NONE", basis="CONVENTION",
                                           source_refs=["S-1"])])
        self.assertEqual(codes(dangling, fx.base_profile()), {"UNKNOWN_RULE"})
        problems, _ = pf.validate_layers([layer(fx.base_profile()), layer(fx.base_profile())])
        self.assertEqual({p.code for p in problems}, {"BAD_KIND"})
        problems, _ = pf.validate_layers([layer(self.overlay())])
        self.assertEqual({p.code for p in problems}, {"BAD_KIND"})

    def test_effective_digest_stable(self) -> None:
        base = fx.base_profile()
        digest = pf.build([layer(base)]).effective_digest
        shuffled = copy.deepcopy(base)
        rng = random.Random(7)
        for name in pf.LISTS:
            rng.shuffle(shuffled[name])
        shuffled["limits"][0] = dict(reversed(list(shuffled["limits"][0].items())))
        self.assertEqual(pf.build([layer(shuffled)]).effective_digest, digest)
        # JSON numbers are read exactly and kept as the decimal text they were written in
        text = json.dumps(base).replace('"value": "1.0"', '"value": 1.0')
        self.assertIn('"value": 1.0', text)
        parsed = pf.parse_json(text.encode(), "p.json")
        self.assertEqual(pf.build([layer(parsed)]).effective_digest, digest)
        changed = mutate(lambda d: limit(d, "L-THICK").update(value="1.00"))
        self.assertNotEqual(pf.build([layer(changed)]).effective_digest, digest)

    def test_normalize_idempotent(self) -> None:
        once = pf.normalize(fx.base_profile())
        self.assertEqual(pf.normalize(once), once)
        self.assertEqual(once["methods"][0]["published_specs"][1]["value"], "100")
        self.assertNotIn("expanded_uncertainty", once["methods"][0])


class Loading(fx.CatalogPatched):
    def test_file_layers(self) -> None:
        with TempDir() as tmp:
            base = fx.write_json(tmp / "base.json", fx.base_profile())
            mine = fx.write_json(tmp / "mine.json", user_overlay())
            profile = pf.load(base, [mine])
            self.assertEqual(profile.layers[0]["sha256"], wc.sha256_file(base))
            self.assertEqual([r["form"] for r in profile.layers], ["FILE", "FILE"])
            self.assertEqual(pf.load(base, [mine]).effective_digest, profile.effective_digest)

    def test_unreadable_and_invalid(self) -> None:
        with TempDir() as tmp:
            for name, text in (("dup.json", '{"schema": 1, "schema": 2}'), ("nan.json", '{"a": NaN}'),
                               ("bad.json", "{")):
                (tmp / name).write_text(text, encoding="utf-8")
                with self.assertRaises(wc.WorkflowError) as caught:
                    pf.load(tmp / name)
                self.assertEqual(caught.exception.code, "PROFILE_UNREADABLE", name)
            bad = fx.write_json(tmp / "invalid.json", mutate(lambda d: limit(d, "L-THICK").update(unit="deg")))
            with self.assertRaises(wc.WorkflowError) as caught:
                pf.load(bad)
            self.assertEqual(caught.exception.code, "PROFILE_INVALID")
            self.assertEqual([p["code"] for p in caught.exception.details["problems"]], ["WRONG_UNIT"])
            self.assertEqual(caught.exception.details["problems"][0]["path"], "limits[L-THICK].unit")


if __name__ == "__main__":
    unittest.main()
