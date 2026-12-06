"""DFX evaluation (``dfx.evaluate``): exact unit conversion and comparison, interval bounds, state and policy mapping,
disabled rows and rules, family selection, --rule / --skip, processes, overlays, sources, notices, the gate and
determinism. Pure: synthetic metrics (``dfx_fixtures_core``) and hand-made measurements."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from itertools import combinations
import random
import unittest

from tests import dfx_fixtures_core as fx

from os_optics_kit import workflow_common as wc
from os_optics_kit.dfx import evaluate as ev
from os_optics_kit.dfx import profile as pf
from os_optics_kit.dfx.model import FAMILIES, convert


def build(*documents: dict) -> pf.EffectiveProfile:
    return pf.build([pf.Layer(doc, f"layer{i}", f"sha{i}") for i, doc in enumerate(documents)])


def rows_of(body: dict, rule_id: str | None = None) -> list[dict]:
    return [row for row in body["rows"] if rule_id is None or row["rule_id"] == rule_id]


def row(body: dict, rule_id: str, subject_id: str) -> dict:
    found = [r for r in body["rows"] if r["rule_id"] == rule_id and r["subject"]["id"] == subject_id]
    assert len(found) == 1, (rule_id, subject_id, found)
    return found[0]


def coverage(body: dict, rule_id: str) -> dict:
    return fx.by_id(body["coverage"]["rules"], "rule_id", rule_id)


def single_limit(comparator: str, value: str, unit: str, policy: str = "HARD") -> pf.EffectiveProfile:
    doc = fx.base_profile()
    fx.by_id(doc["rules"], "rule_id", "R-THICK")["comparator"] = comparator
    doc["limits"] = [row for row in doc["limits"] if row["rule_id"] != "R-THICK"]
    doc["limits"].append({"limit_id": "L", "rule_id": "R-THICK", "scope": {}, "value": value, "unit": unit,
                          "policy": policy, "basis": "PUBLISHED_TYPICAL", "source_refs": ["S-1"]})
    return build(doc)


def outcome(profile: pf.EffectiveProfile, measurement) -> dict:
    return row(ev.evaluate([measurement], profile, ev.Selection(families=("DFM",))), "R-THICK",
               measurement.subject.subject_id)


class Exactness(fx.CatalogPatched):
    def test_unit_conversion_exact(self) -> None:
        self.assertEqual(convert(Decimal("500"), "um", "mm"), Fraction(1, 2))
        self.assertEqual(convert(Decimal("0.3"), "mm", "um"), Fraction(300))
        self.assertEqual(convert(Decimal("1200"), "arcmin", "deg"), Fraction(20))
        self.assertEqual(convert(Decimal("1"), "arcmin", "deg"), Fraction(1, 60))
        self.assertEqual(convert(Decimal("1"), "nm", "mm"), Fraction(1, 10 ** 6))

    def test_comparator_boundaries_after_conversion(self) -> None:
        cases = (  # comparator, limit value, unit, measured mm, outcome
            ("<=", "300", "um", "0.3", "PASS"), ("<", "300", "um", "0.3", "FAIL"),
            (">=", "300", "um", "0.3", "PASS"), (">", "300", "um", "0.3", "FAIL"),
            ("<=", "300", "um", "0.30000000000000001", "FAIL"), (">=", "300", "um", "0.29999999999999999", "FAIL"),
            ("<", "0.1", "m", "99.999", "PASS"), (">", "0.1", "m", "100.001", "PASS"),
        )
        for comparator, value, unit, measured, expected in cases:
            result = outcome(single_limit(comparator, value, unit), fx.element("L1", measured))
            self.assertEqual(result["outcome"], expected, (comparator, value, unit, measured))
            self.assertEqual(result["limit"]["value_in_metric_unit"], ev.fraction_text(convert(Decimal(value), unit,
                                                                                               "mm")))

    def test_angle_limit_in_arcmin(self) -> None:
        profile = build(fx.base_profile())
        exactly = ev.evaluate([fx.surface("L1/S1@CLEAR", "20", surface_shape="CONIC")], profile, ev.Selection())
        self.assertEqual(row(exactly, "R-SLOPE", "L1/S1@CLEAR")["outcome"], "PASS")  # <= 1200 arcmin, inclusive
        self.assertEqual(row(exactly, "R-SLOPE", "L1/S1@CLEAR")["limit"]["value_in_metric_unit"], "20")
        above = ev.evaluate([fx.surface("L1/S1@CLEAR", "20.0000001", surface_shape="CONIC")], profile,
                            ev.Selection())
        self.assertEqual(row(above, "R-SLOPE", "L1/S1@CLEAR")["outcome"], "FAIL")

    def test_bounded_intervals(self) -> None:
        profile = single_limit("<=", "1", "mm")

        def bounded(lower, upper, value="1"):
            return fx.Measurement("thick_mm", fx.Subject("LENS_ELEMENT", "L1", element_id="L1"), "BOUNDED",
                                  Decimal(value), lower=None if lower is None else Decimal(lower),
                                  upper=None if upper is None else Decimal(upper))

        straddle = outcome(profile, bounded("0.9", "1.1"))
        self.assertEqual((straddle["outcome"], straddle["status"], straddle["reason"]),
                         ("NOT_EVALUATED", "UNKNOWN", "BOUNDARY_UNRESOLVED"))
        self.assertEqual((straddle["metric"]["lower"], straddle["metric"]["upper"]), ("0.9", "1.1"))
        self.assertEqual(outcome(profile, bounded("0.9", "1"))["outcome"], "PASS")
        self.assertEqual(outcome(profile, bounded("1.0001", "2", "1.5"))["outcome"], "FAIL")
        self.assertEqual(outcome(profile, bounded(None, "0.5", "0.5"))["outcome"], "PASS")
        self.assertEqual(outcome(profile, bounded("0.5", None))["reason"], "BOUNDARY_UNRESOLVED")
        self.assertEqual(outcome(profile, bounded("1.5", None, "2"))["outcome"], "FAIL")
        self.assertEqual(outcome(profile, bounded(None, None))["reason"], "BOUNDARY_UNRESOLVED")
        at_least = single_limit(">", "1", "mm")
        self.assertEqual(outcome(at_least, bounded("1.5", None, "2"))["outcome"], "PASS")
        self.assertEqual(outcome(at_least, bounded("0.5", "1", "0.7"))["outcome"], "FAIL")


class Mapping(fx.CatalogPatched):
    def test_state_mapping(self) -> None:
        profile = single_limit(">=", "1", "mm")
        expected = {"NOT_APPLICABLE": ("NOT_APPLICABLE", "NOT_APPLICABLE"),
                    "MISSING_INPUT": ("NOT_EVALUATED", "UNKNOWN"), "UNRESOLVED": ("NOT_EVALUATED", "UNKNOWN"),
                    "OUT_OF_MODEL_SCOPE": ("NOT_EVALUATED", "OUT_OF_MODEL_SCOPE")}
        for state, (out, status) in expected.items():
            result = outcome(profile, fx.element("L1", None, state=state, reason=f"WHY_{state}"))
            self.assertEqual((result["outcome"], result["status"], result["reason"]), (out, status, f"WHY_{state}"))
            self.assertIsNone(result["limit"])  # a row without a value cites no limit
            self.assertIsNone(result["metric"]["value"])

    def test_policy_outcomes(self) -> None:
        for policy, expected in (("HARD", ("FAIL", "FAIL")), ("ADVISORY", ("ADVISORY", "WARNING")),
                                 ("MANUAL", ("MANUAL_REVIEW", "UNKNOWN"))):
            result = outcome(single_limit(">=", "1", "mm", policy), fx.element("L1", "0.5"))
            self.assertEqual((result["outcome"], result["status"], result["reason"]), (*expected, "LIMIT_NOT_MET"))
            passing = outcome(single_limit(">=", "1", "mm", policy), fx.element("L1", "1.5"))
            self.assertEqual((passing["outcome"], passing["status"], passing["reason"]), ("PASS", "PASS", None))

    def test_no_limit_in_scope(self) -> None:
        doc = fx.base_profile()
        fx.by_id(doc["limits"], "limit_id", "L-THICK")["scope"] = {"outline_diameter_mm": "[10,)"}
        body = ev.evaluate([fx.element("L1", "2"), fx.element("L2", "2", outline_diameter_mm="5", material="N-BK7")],
                           build(doc), ev.Selection(families=("DFM",)))
        absent = row(body, "R-THICK", "L1")
        self.assertEqual((absent["outcome"], absent["status"], absent["reason"]),
                         ("NOT_EVALUATED", "UNKNOWN", "SCOPE_ATTRIBUTE_UNKNOWN"))
        self.assertIn("outline_diameter_mm", absent["message"])
        self.assertEqual(row(body, "R-THICK", "L2")["limit"]["limit_id"], "L-THICK-SMALL")
        doc["limits"] = [r for r in doc["limits"] if r["limit_id"] != "L-THICK-SMALL"]
        body = ev.evaluate([fx.element("L2", "2", outline_diameter_mm="5", material="N-BK7"),
                            fx.element("L3", "2", outline_diameter_mm="5")], build(doc), ev.Selection())
        self.assertEqual(row(body, "R-THICK", "L2")["reason"], "NO_LIMIT_IN_SCOPE")
        # the CaF2 row fails L3 only because its material is not stated
        self.assertEqual(row(body, "R-THICK", "L3")["reason"], "SCOPE_ATTRIBUTE_UNKNOWN")
        self.assertIn("material", row(body, "R-THICK", "L3")["message"])

    def test_disabled_rows_and_rules(self) -> None:
        body = ev.evaluate(fx.standard_measurements(), build(fx.base_profile()), ev.Selection())
        self.assertNotIn("L4", [r["subject"]["id"] for r in rows_of(body, "R-THICK")])
        self.assertEqual(coverage(body, "R-THICK")["disabled_subjects"], ["L4"])
        self.assertEqual(coverage(body, "R-OFF")["state"], "DISABLED_BY_PROFILE")
        self.assertEqual(rows_of(body, "R-OFF"), [])
        self.assertEqual(body["coverage"]["metrics_without_rules"], ["unused_mm"])


class FamilySelection(fx.CatalogPatched):
    def test_every_combination(self) -> None:
        profile = build(fx.base_profile())
        measurements = fx.standard_measurements()
        full = ev.evaluate(measurements, profile, ev.Selection())
        for size in (1, 2, 3):
            for families in combinations(FAMILIES, size):
                body = ev.evaluate(measurements, profile, ev.Selection(families=families, families_default=False))
                self.assertEqual({r["family"] for r in body["rows"]}, set(families) & {r["family"] for r in
                                                                                         full["rows"]})
                for family in FAMILIES:
                    record = fx.by_id(body["coverage"]["families"], "family", family)
                    self.assertEqual(record["selected"], family in families)
                    if family in families:
                        self.assertEqual([r for r in body["rows"] if r["family"] == family],
                                         [r for r in full["rows"] if r["family"] == family])
                        self.assertEqual(body["summary"]["by_family"][family], full["summary"]["by_family"][family])
                    else:
                        self.assertIsNone(record["status"])
                        self.assertNotIn(family, body["summary"]["by_family"])
                        for rule in body["coverage"]["rules"]:
                            if rule["family"] == family:
                                self.assertEqual(rule["state"], "FAMILY_NOT_SELECTED")
                self.assertEqual(body["summary"]["status"], ev.worst(full["summary"]["by_family"][f]["status"]
                                                                     for f in families))
        dft_only = ev.evaluate(measurements, profile, ev.Selection(families=("DFT",)))
        self.assertEqual(dft_only["summary"]["status"], "UNKNOWN")  # the DFM and DFA failures are not selected

    def test_rule_and_skip(self) -> None:
        profile = build(fx.base_profile())
        body = ev.evaluate(fx.standard_measurements(), profile, ev.Selection(rules=("R-THICK", "R-OFF"),
                                                                            skip=("R-OFF",)))
        self.assertEqual({r["rule_id"] for r in body["rows"]}, {"R-THICK"})
        self.assertEqual(coverage(body, "R-OFF")["state"], "SKIPPED")
        self.assertEqual(coverage(body, "R-SLOPE")["state"], "NOT_SELECTED")
        self.assertEqual(coverage(body, "R-THICK")["state"], "EVALUATED")
        body = ev.evaluate([], profile, ev.Selection())
        self.assertEqual(coverage(body, "R-THICK")["state"], "NO_MEASUREMENTS")
        self.assertEqual(body["summary"]["status"], "NOT_APPLICABLE")
        for selection, code in ((ev.Selection(rules=("R-NONE",)), "RULE_UNKNOWN"),
                                (ev.Selection(skip=("R-NONE",)), "RULE_UNKNOWN"),
                                (ev.Selection(process="P-NONE"), "PROCESS_UNKNOWN"),
                                (ev.Selection(families=("DFX",)), "FAMILY_UNKNOWN")):
            with self.assertRaises(wc.WorkflowError) as caught:
                ev.evaluate([], profile, selection)
            self.assertEqual(caught.exception.code, code)


class Processes(fx.CatalogPatched):
    def test_default_and_forced_process(self) -> None:
        profile = build(fx.base_profile())
        measurements = [fx.surface("L1/S1@CLEAR", "25", surface_shape="SPHERE"),
                        fx.surface("L1/S2@CLEAR", "25", surface_shape="CONIC"),
                        fx.surface("L2/S1@CLEAR", "25")]
        body = ev.evaluate(measurements, profile, ev.Selection())
        sphere, conic, unknown = (row(body, "R-SLOPE", s) for s in ("L1/S1@CLEAR", "L1/S2@CLEAR", "L2/S1@CLEAR"))
        self.assertEqual((sphere["limit"]["limit_id"], sphere["outcome"]), ("L-SLOPE", "PASS"))
        self.assertEqual(sphere["metric"]["context"]["process"], "P-POLISH")
        self.assertEqual((conic["limit"]["limit_id"], conic["outcome"]), ("L-SLOPE-ASPH", "FAIL"))
        self.assertEqual((unknown["reason"], unknown["status"]), ("SCOPE_ATTRIBUTE_UNKNOWN", "UNKNOWN"))
        forced = ev.evaluate(measurements, profile, ev.Selection(process="P-ASPH"))
        self.assertEqual({r["limit"]["limit_id"] for r in rows_of(forced, "R-SLOPE")}, {"L-SLOPE-ASPH"})
        self.assertEqual(forced["selection"]["process"], "P-ASPH")


class Layered(fx.CatalogPatched):
    def test_overlay_changes_rows(self) -> None:
        base = fx.base_profile()
        mine = fx.overlay(status=pf.USER_DEFINED, sources=[{"source_id": "S-MINE", "title": "Ours",
                                                            "evidence_type": "USER_DECLARATION"}],
                          limits=[dict(fx.by_id(base["limits"], "limit_id", "L-THICK"), value="3", basis="USER_DEFINED",
                                       source_refs=["S-MINE"]),
                                  dict(fx.by_id(base["limits"], "limit_id", "L-OVERLAP"), policy="ADVISORY")])
        before = ev.evaluate(fx.standard_measurements(), build(base), ev.Selection())
        after = ev.evaluate(fx.standard_measurements(), build(base, mine), ev.Selection())
        self.assertEqual(row(before, "R-THICK", "L1")["outcome"], "PASS")
        changed = row(after, "R-THICK", "L1")
        self.assertEqual((changed["outcome"], changed["limit"]["value"]), ("ADVISORY", "3"))
        self.assertEqual(changed["profile"], {"profile_id": "test-overlay", "profile_version": "1",
                                              "profile_status": "USER_DEFINED"})
        self.assertEqual(row(after, "R-THICK", "L3")["profile"], {"profile_id": "test-base", "profile_version": "1.0",
                                                                  "profile_status": "PUBLIC_SCREENING"})
        self.assertEqual(row(before, "R-OVERLAP", "L2+L3")["status"], "FAIL")
        self.assertEqual(row(after, "R-OVERLAP", "L2+L3")["status"], "WARNING")
        self.assertIn("S-MINE", [s["source_id"] for s in after["sources"]])
        self.assertEqual(after["profile"]["status"], pf.USER_DEFINED)
        self.assertTrue(any("public-data screening" in n for n in after["notices"]))


class Report(fx.CatalogPatched):
    def test_sources_notices_and_order(self) -> None:
        profile = build(fx.base_profile())
        body = ev.evaluate(fx.standard_measurements(), profile, ev.Selection())
        self.assertEqual([s["source_id"] for s in body["sources"]], ["S-1", "S-2"])  # S-3 is cited by no row
        self.assertEqual(body["notices"][0], fx.base_profile()["statement"])
        self.assertIn("not supplier approved", body["notices"][1])
        keys = [(FAMILIES.index(r["family"]), r["rule_id"], r["subject"]["kind"], r["subject"]["id"])
                for r in body["rows"]]
        self.assertEqual(keys, sorted(keys))
        shuffled = fx.standard_measurements()
        random.Random(3).shuffle(shuffled)
        self.assertEqual(wc.canonical_json(ev.evaluate(shuffled, profile, ev.Selection())), wc.canonical_json(body))
        counts = body["summary"]["counts"]
        self.assertEqual(sum(counts.values()), len(body["rows"]))
        self.assertEqual(body["summary"]["status"], "FAIL")
        self.assertEqual(row(body, "R-SLOPE", "L1/S1@CLEAR")["metric"]["location"], {"r_mm": "12", "region": "RIM"})

    def test_method_sources_from_details(self) -> None:
        doc = fx.base_profile()
        doc["methods"][0]["source_refs"] = ["S-3"]
        body = ev.evaluate(fx.standard_measurements(), build(doc), ev.Selection(families=("DFT",)))
        self.assertEqual([s["source_id"] for s in body["sources"]], ["S-2", "S-3"])

    def test_gate(self) -> None:
        def report(status: str) -> dict:
            return {"summary": {"status": status}}

        expected = {  # status -> tripped by none, warning, unknown, fail, error
            "NOT_APPLICABLE": (False, False, False, False, False), "PASS": (False, False, False, False, False),
            "WARNING": (False, True, False, False, False), "UNKNOWN": (False, True, True, False, False),
            "OUT_OF_MODEL_SCOPE": (False, True, True, False, False), "FAIL": (False, True, True, True, True),
        }
        for status, trips in expected.items():
            self.assertEqual(tuple(ev.gate(report(status), level) for level in ("none", "warning", "unknown", "fail",
                                                                                 "error")), trips, status)


if __name__ == "__main__":
    unittest.main()
