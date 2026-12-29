"""DFA measurements of the DFX checker (``dfx.dfa``): body-pair and unit-envelope counts from the Engine's optical-solid
report, plan metrics from an assembly plan revision's recorded findings, and ``load_plan`` (read-only, Project match).

Pure tests use synthetic reports and plan facts (``tests/dfx_fixtures_dfa.py``); Engine tests lower real Projects and
derive real plans (a test breadboard document; the plan tests skip without an installed optical catalog, which a plan
binds)."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from tests import dfx_fixtures_dfa as fa
from tests import lens_export_fixtures as fx
from tests.workflow_fixtures import TempDir, catalog_available, requires_engine

from os_optics_kit import workflow_common as wc
from os_optics_kit.dfx import dfa
from os_optics_kit.dfx import model as dm


def rows(measurements, metric_id):
    return {m.subject.subject_id: m for m in measurements if m.metric_id == metric_id}


def plan_rows(measurements, metric_id):
    return [m for m in measurements if m.metric_id == metric_id]


def select(document):
    from os_optics_kit.cad import lens_source

    with TempDir() as tmp:
        return lens_source.read_selection(fa.write(tmp, "project.json", document), [], all_lenses=True)


# --------------------------------------------------------------------------------------------- metric declarations

class MetricDeclarationTests(unittest.TestCase):
    def test_metrics_are_dfa_counts_with_unique_ids(self):
        ids = [m.metric_id for m in dfa.METRICS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 5 + len(dfa.PLAN_METRICS) + 1)  # + plan_error_finding_count
        self.assertEqual(dfa.AIR_GAP_DEF.unit, "mm")
        for metric in dfa.METRICS:
            if metric is dfa.AIR_GAP_DEF:  # a length, every other metric counts findings
                continue
            self.assertEqual(metric.family, "DFA")
            self.assertEqual(metric.unit, "count")
            self.assertEqual(metric.dimension, "count")
            self.assertTrue(metric.metric_id.endswith("_count"), metric.metric_id)
            self.assertIn(metric.subject, dm.SUBJECT_KINDS)
            self.assertEqual(metric.context, ())
            self.assertGreater(len(metric.definition), 80)

    def test_plan_definitions_list_their_codes(self):
        for plan_metric, definition in zip(dfa.PLAN_METRICS, dfa.PLAN_METRIC_DEFS):
            for code in plan_metric.counted + plan_metric.open + plan_metric.notes:
                self.assertIn(code, definition.definition)

    def test_each_code_maps_to_one_metric(self):
        seen = {}
        for metric in dfa.PLAN_METRICS:
            for code in metric.counted + metric.open + metric.notes:
                if " " not in code:
                    self.assertNotIn(code, seen, code)
                    seen[code] = metric.metric_id
        self.assertEqual({c: m for c, (m, _) in dfa.PLAN_CODES.items()}, seen)

    @requires_engine
    def test_every_engine_finding_code_is_classified(self):
        """Every plan and layout finding code of the Engine maps to a named role (none falls to the unknown-code
        rule), and so does every INTERFACE_MISMATCH rule."""

        from os_optics.assembly_plan import findings as engine_findings

        for code in engine_findings.FINDING_RULES:
            name = getattr(code, "value", code)
            if name == "INTERFACE_MISMATCH":
                continue
            self.assertIn(name, dfa.PLAN_CODES, name)
        for rule in engine_findings.INTERFACE_RULES:
            metric_id, role = dfa.classify({"code": "INTERFACE_MISMATCH", "details": {"rule": rule}})
            expected = {"CLEAR_APERTURE": ("plan_beam_clearance_count", dfa.COUNTED),
                        "THICKNESS_RANGE_UNKNOWN": ("plan_interface_mismatch_count", dfa.OPEN)}
            self.assertEqual((metric_id, role), expected.get(rule, ("plan_interface_mismatch_count", dfa.COUNTED)))
        self.assertEqual(engine_findings.UNKNOWN_INTERFACE_RULE, "THICKNESS_RANGE_UNKNOWN")

    @requires_engine
    def test_every_engine_solid_code_is_handled(self):
        from os_optics import optical_solids

        known = dfa.ELEMENT_CODES | {dfa.OVERLAP, dfa.TOUCH, dfa.OUTSIDE_ENVELOPE}
        for code in optical_solids.ERROR_CODES:
            self.assertIn(code, known)
        self.assertEqual(getattr(optical_solids, "UNDETERMINED_CONTACT", dfa.UNDETERMINED), dfa.UNDETERMINED)


# --------------------------------------------------------------------------------------------- solid report (pure)

class SolidReportTests(unittest.TestCase):
    BODIES = [("L1", None), ("L2", None), ("L3", None)]

    def test_counts_per_pair(self):
        report = fa.solid_report(self.BODIES, [
            fa.issue("OPTICAL_BODIES_OVERLAP", "ERROR", "L1", other_instance_id="L2", position_mm=[0.0, 0.0, 4.0],
                     value_mm=1.0),
            fa.issue("OPTICAL_BODIES_TOUCH", "ERROR", "L2", other_instance_id="L3", surface_id="S2",
                     other_surface_id="S1", position_mm=[0.0, 0.0, 9.0], value_mm=0.0),
            fa.issue("OPTICAL_BODIES_TOUCH", "INFO", "L1", other_instance_id="L3", position_mm=[0.0, 12.7, 6.0])])
        out = dfa.solid_measurements(report)
        overlap, contact = rows(out, dfa.PAIR_OVERLAP), rows(out, dfa.PAIR_LIGHT_CONTACT)
        self.assertEqual(set(overlap), {"L1+L2", "L1+L3", "L2+L3"})
        self.assertEqual(set(contact), {"L1+L2", "L1+L3", "L2+L3"})
        self.assertEqual((overlap["L1+L2"].state, overlap["L1+L2"].value), (dm.EXACT, Decimal(1)))
        self.assertEqual(overlap["L1+L2"].location, {"position_mm": ["0", "0", "4"]})
        self.assertEqual(overlap["L1+L2"].details["findings"][0]["value_mm"], 1.0)
        self.assertEqual(overlap["L2+L3"].value, Decimal(0))
        self.assertEqual((contact["L2+L3"].state, contact["L2+L3"].value), (dm.EXACT, Decimal(1)))
        # a contact off the light path (the Engine's INFO) is listed, not counted
        self.assertEqual(contact["L1+L3"].value, Decimal(0))
        self.assertEqual([f["role"] for f in contact["L1+L3"].details["findings"]], [dfa.NOTE])
        self.assertEqual(overlap["L1+L3"].value, Decimal(0))
        subject = overlap["L1+L2"].subject
        self.assertEqual((subject.kind, subject.label), (dm.BODY_PAIR, "L1 and L2"))
        for m in out:
            json.dumps(m.details)
            json.dumps(m.location)

    def test_pair_ids_are_sorted_and_name_members(self):
        report = fa.solid_report([("OBJ", "L1"), ("OBJ", "D2"), ("L9", None)], [
            fa.issue("OPTICAL_BODIES_OVERLAP", "ERROR", "OBJ", "L1", other_instance_id="OBJ", other_member_id="D2")])
        overlap = rows(dfa.solid_measurements(report), dfa.PAIR_OVERLAP)
        self.assertEqual(set(overlap), {"OBJ/D2+OBJ/L1", "L9+OBJ/L1", "L9+OBJ/D2"})
        self.assertEqual(overlap["OBJ/D2+OBJ/L1"].value, Decimal(1))

    def test_undetermined_contact_is_an_interval(self):
        report = fa.solid_report(self.BODIES, [
            fa.issue(dfa.UNDETERMINED, "WARNING", "L1", other_instance_id="L2", value_mm=0.002, limit_mm=0.01,
                     reason="WITHIN_CHORD_DEVIATION"),
            fa.issue(dfa.UNDETERMINED, "INFO", "L2", other_instance_id="L3", value_mm=-0.002, limit_mm=0.001)])
        overlap = rows(dfa.solid_measurements(report), dfa.PAIR_OVERLAP)
        m = overlap["L1+L2"]
        self.assertEqual((m.state, m.lower, m.upper, m.value), (dm.BOUNDED, Decimal(0), Decimal(1), Decimal(0)))
        self.assertEqual(m.reason, "CONTACT_UNDETERMINED")
        # an INFO one says the bodies cannot overlap: 0, listed
        self.assertEqual((overlap["L2+L3"].state, overlap["L2+L3"].value), (dm.EXACT, Decimal(0)))
        self.assertEqual(overlap["L2+L3"].details["findings"][0]["role"], dfa.NOTE)
        # the Engine decided no light-path contact for an undetermined pair either: that count stays open too
        light = rows(dfa.solid_measurements(report), dfa.PAIR_LIGHT_CONTACT)
        self.assertEqual((light["L1+L2"].state, light["L1+L2"].lower, light["L1+L2"].upper),
                         (dm.BOUNDED, Decimal(0), Decimal(1)))

    def test_unknown_pair_code_is_not_dropped(self):
        report = fa.solid_report(self.BODIES, [
            fa.issue("OPTICAL_BODIES_SOMETHING_NEW", "ERROR", "L1", other_instance_id="L3"),
            fa.issue("OPTICAL_BODIES_SOMETHING_ELSE", "INFO", "L1", other_instance_id="L2")])
        overlap = rows(dfa.solid_measurements(report), dfa.PAIR_OVERLAP)
        self.assertEqual((overlap["L1+L3"].state, overlap["L1+L3"].upper), (dm.BOUNDED, Decimal(1)))
        self.assertEqual(overlap["L1+L3"].reason, "UNMAPPED_ENGINE_FINDING")
        self.assertEqual(overlap["L1+L2"].value, Decimal(0))
        self.assertEqual(overlap["L1+L2"].details["findings"][0]["code"], "OPTICAL_BODIES_SOMETHING_ELSE")

    def test_element_findings_are_not_assembly_facts(self):
        report = fa.solid_report(self.BODIES, [
            fa.issue("SURFACES_INTERSECT", "ERROR", "L1", surface_id="S1", other_surface_id="S2"),
            fa.issue("KNIFE_EDGE", "WARNING", "L2", surface_id="S1")])
        out = dfa.solid_measurements(report)
        pair_rows = [m for m in out if m.subject.kind == dm.BODY_PAIR]
        self.assertEqual(len(pair_rows), 6)
        self.assertTrue(all(m.state == dm.EXACT and m.value == 0 for m in pair_rows))

    def test_internal_gap_is_bound_to_its_member_and_medium(self):
        report = fa.solid_report([("U", "X"), ("U", "Y")], [
            fa.issue("SURFACES_INTERSECT", "ERROR", "U", "X", surface_id="S2", other_surface_id="S3"),
            fa.issue("SURFACES_INTERSECT", "ERROR", "U", "Y", surface_id="S1", other_surface_id="S2")])
        for element in report["elements"]:
            element["gaps"] = [{"from_surface": "S1", "to_surface": "S2", "medium": "N-BK7"},
                               {"from_surface": "S2", "to_surface": "S3", "medium": "VACUUM"}]
        overlap = rows(dfa.solid_measurements(report), dfa.PAIR_OVERLAP)
        self.assertEqual({key: m.value for key, m in overlap.items()},
                         {"U/X+U/Y": 0, "U/X/S2+U/X/S3": 1, "U/Y/S2+U/Y/S3": 0})

    def test_unit_envelope_counts(self):
        bodies = [("OBJ", "L1"), ("OBJ", "D2"), ("L9", None), ("SUB", "A")]
        report = fa.solid_report(bodies, [
            fa.issue("MEMBER_OUTSIDE_ENVELOPE", "ERROR", "OBJ", "D2", value_mm=1.5, zone="UNIT_ENVELOPE",
                     position_mm=[0.0, 0.0, 22.5]),
            fa.issue("OPTICAL_BODIES_OVERLAP", "ERROR", "L9", other_instance_id="OBJ", other_region="UNIT_ENVELOPE",
                     value_mm=2.0, zone="UNIT_ENVELOPE"),
            fa.issue(dfa.UNDETERMINED, "WARNING", "SUB", "A", other_region="UNIT_ENVELOPE", value_mm=0.001,
                     limit_mm=0.01, reason="WITHIN_CHORD_DEVIATION"),
            fa.issue(dfa.UNDETERMINED, "WARNING", "L9", other_instance_id="SUB", other_region="UNIT_ENVELOPE",
                     value_mm=0.0, limit_mm=0.01, reason="WITHIN_CHORD_DEVIATION")])
        out = dfa.solid_measurements(report)
        outside, intrusion = rows(out, dfa.UNIT_OUTSIDE), rows(out, dfa.UNIT_INTRUSION)
        self.assertEqual(set(outside), {"OBJ", "SUB"})
        self.assertEqual((outside["OBJ"].state, outside["OBJ"].value), (dm.EXACT, Decimal(1)))
        self.assertEqual(outside["OBJ"].location, {"position_mm": ["0", "0", "22.5"]})
        self.assertEqual((outside["SUB"].state, outside["SUB"].upper), (dm.BOUNDED, Decimal(1)))
        self.assertEqual((intrusion["OBJ"].state, intrusion["OBJ"].value), (dm.EXACT, Decimal(1)))
        self.assertEqual((intrusion["SUB"].state, intrusion["SUB"].reason), (dm.BOUNDED, "CONTACT_UNDETERMINED"))
        self.assertEqual(outside["OBJ"].subject.kind, dm.UNIT)
        # the intrusion is no pair overlap
        self.assertTrue(all(m.value == 0 for m in rows(out, dfa.PAIR_OVERLAP).values()))

    def test_placeholders(self):
        out = dfa.solid_measurements(None)
        self.assertEqual([m.metric_id for m in out], [m.metric_id for m in dfa.SOLID_METRICS])
        self.assertTrue(all(m.state == dm.MISSING_INPUT and m.reason == "NO_SOLID_REPORT" for m in out))
        single = dfa.solid_measurements(fa.solid_report([("L1", None)], []))
        reasons = {m.metric_id: (m.state, m.reason) for m in single}
        self.assertEqual(reasons[dfa.PAIR_OVERLAP], (dm.NOT_APPLICABLE, "NO_BODY_PAIR"))
        self.assertEqual(reasons[dfa.UNIT_OUTSIDE], (dm.NOT_APPLICABLE, "NO_COMPOUND_UNIT"))
        self.assertEqual(len(single), 4)

    def test_pairs_the_engine_did_not_check(self):
        bodies = [("A", None), ("B", None), ("C", None), ("T", None)]
        # 3 pairs checked and the findings name A, B and C: T has no solid
        report = fa.solid_report(bodies, [
            fa.issue("OPTICAL_BODIES_OVERLAP", "ERROR", "A", other_instance_id="B"),
            fa.issue("OPTICAL_BODIES_TOUCH", "INFO", "B", other_instance_id="C")], pairs_checked=3)
        overlap = rows(dfa.solid_measurements(report), dfa.PAIR_OVERLAP)
        self.assertEqual(overlap["A+B"].value, Decimal(1))
        self.assertEqual((overlap["A+C"].state, overlap["A+C"].value), (dm.EXACT, Decimal(0)))
        for key in ("A+T", "B+T", "C+T"):
            self.assertEqual((overlap[key].state, overlap[key].reason), (dm.NOT_APPLICABLE, "NO_OPTICAL_SOLID"))
        # 3 pairs checked, no finding: which ones cannot be told -> no silent 0
        unknown = rows(dfa.solid_measurements(fa.solid_report(bodies, [], pairs_checked=3)), dfa.PAIR_OVERLAP)
        self.assertTrue(all(m.state == dm.MISSING_INPUT and m.reason == "PAIR_CHECK_NOT_IDENTIFIED"
                            for m in unknown.values()))
        # no pair checked: every pair has a body without a solid
        none = rows(dfa.solid_measurements(fa.solid_report(bodies, [], pairs_checked=0)), dfa.PAIR_OVERLAP)
        self.assertTrue(all(m.state == dm.NOT_APPLICABLE for m in none.values()))


# --------------------------------------------------------------------------------------------- plan findings (pure)

class PlanMeasurementTests(unittest.TestCase):
    def test_error_count_follows_severity_only(self):
        findings = [fa.finding("PART_OVERHANGS_BREADBOARD", ["brd-1"], severity="WARNING"),
                    fa.finding("PLACEMENT_BELOW_BOARD", ["brd-1", "cmp-3"]),
                    fa.finding("A_FUTURE_ERROR", ["cmp-3"]),
                    fa.finding("ATTACHMENT_NOT_EVALUATED", ["cmp-3"], severity="UNKNOWN")]
        out = [m for m in dfa.plan_measurements(fa.plan_facts(findings)) if m.metric_id == dfa.PLAN_ERROR_METRIC]
        self.assertEqual(sorted((m.subject.subject_id, m.state, m.value) for m in out),
                         [("plan:r0002/brd-1+cmp-3", dm.EXACT, Decimal(1)), ("plan:r0002/cmp-3", dm.EXACT, Decimal(1))])

    def test_no_plan_placeholders(self):
        out = dfa.plan_measurements(None)
        self.assertEqual([m.metric_id for m in out], [m.metric_id for m in dfa.PLAN_METRICS] + [dfa.PLAN_ERROR_METRIC])
        for m in out:
            self.assertEqual((m.state, m.reason), (dm.MISSING_INPUT, "NO_ASSEMBLY_PLAN"))
            self.assertEqual((m.subject.kind, m.subject.subject_id), (dm.PLAN, "plan"))

    def test_clean_plan_is_zero_on_the_revision(self):
        out = dfa.plan_measurements(fa.plan_facts([]))
        self.assertEqual(len(out), len(dfa.PLAN_METRICS) + 1)
        for m in out:
            self.assertEqual((m.state, m.value), (dm.EXACT, Decimal(0)))
            self.assertEqual((m.subject.kind, m.subject.subject_id), (dm.PLAN, "plan:r0002"))
            self.assertEqual(m.details["findings_basis"], "RECORDED")
            self.assertEqual(m.details["checked_with"]["checker_version"], "0.15.0")

    def test_each_code_lands_in_its_metric(self):
        cases = {
            ("INTERFACE_MISMATCH", "SIZE"): ("plan_interface_mismatch_count", dm.EXACT),
            ("INTERFACE_MISMATCH", "THREAD"): ("plan_interface_mismatch_count", dm.EXACT),
            ("INTERFACE_MISMATCH", "A_FUTURE_RULE"): ("plan_interface_mismatch_count", dm.EXACT),
            ("INTERFACE_MISMATCH", "THICKNESS_RANGE_UNKNOWN"): ("plan_interface_mismatch_count", dm.BOUNDED),
            ("INTERFACE_MISMATCH", "CLEAR_APERTURE"): ("plan_beam_clearance_count", dm.EXACT),
            ("INSERTION_OUT_OF_RANGE", None): ("plan_interface_mismatch_count", dm.EXACT),
            ("BEAM_CLIPPED_AT_INCIDENCE", None): ("plan_beam_clearance_count", dm.EXACT),
            ("CUBE_SEAT_PREVIEW_ASSUMPTION", None): ("plan_interface_mismatch_count", dm.BOUNDED),
            ("ROTATION_SEAT_PREVIEW_ASSUMPTION", None): ("plan_interface_mismatch_count", dm.BOUNDED),
            ("LENS_SEAT_PREVIEW_ASSUMPTION", None): ("plan_interface_mismatch_count", dm.BOUNDED),
            ("DECLARED_OPTIC_BEAM_PATH_UNDEFINED", None): ("plan_beam_clearance_count", dm.BOUNDED),
            ("BEAM_AXIS_NOT_EVALUATED", None): ("plan_beam_clearance_count", dm.BOUNDED),
            ("OBLIQUE_CLEARANCE_UNVERIFIED", None): ("plan_oblique_clearance_unverified_count", dm.EXACT),
            ("PART_INTERFERENCE", None): ("plan_collision_count", dm.EXACT),
            ("PAIR_NOT_EVALUATED", None): ("plan_collision_count", dm.BOUNDED),
            ("MATE_SEPARATED", None): ("plan_support_count", dm.EXACT),
            ("NO_FIXING_HOLE", None): ("plan_support_count", dm.EXACT),
            ("DOF_NOT_DELIVERED", None): ("plan_adjustment_count", dm.EXACT),
            ("PLACEMENT_BELOW_BOARD", None): ("plan_board_placement_count", dm.EXACT),
            ("MOUNT_NOT_FOUND", None): ("plan_unmounted_optic_count", dm.EXACT),
            ("OPENSCI_SUPPLIED_UNMOUNTED", None): ("plan_unmounted_optic_count", dm.EXACT),
            ("MISSING_MECHANICAL_DATA", None): ("plan_missing_data_count", dm.EXACT),
            ("UNRESOLVED_SUPPLY", None): ("plan_other_finding_count", dm.EXACT),
            ("A_FUTURE_ERROR", None): ("plan_other_finding_count", dm.EXACT),
        }
        for (code, rule), (metric_id, state) in cases.items():
            with self.subTest(code=code, rule=rule):
                details = {} if rule is None else {"rule": rule}
                out = dfa.plan_measurements(fa.plan_facts([fa.finding(code, ["mnt-1", "opt-1"], **details)]))
                found = [m for m in out if m.subject.subject_id == "plan:r0002/mnt-1+opt-1"
                         and m.metric_id != dfa.PLAN_ERROR_METRIC]
                self.assertEqual([m.metric_id for m in found], [metric_id])
                errors = [m for m in out if m.metric_id == dfa.PLAN_ERROR_METRIC]
                # fa.finding is severity ERROR by default: the error count names the same items, whatever the code
                self.assertEqual([(m.subject.subject_id, m.value) for m in errors],
                                 [("plan:r0002/mnt-1+opt-1", Decimal(1))])
                self.assertEqual(found[0].state, state)
                self.assertEqual(found[0].upper if state == dm.BOUNDED else found[0].value, Decimal(1))
                others = [m for m in out if m.metric_id not in (metric_id, dfa.PLAN_ERROR_METRIC)]
                self.assertTrue(all(m.value == 0 and m.subject.kind == dm.PLAN for m in others))

    def test_open_findings_widen_the_count(self):
        facts = fa.plan_facts([fa.finding("PART_INTERFERENCE", ["mnt-1", "opt-1"]),
                               fa.finding("PAIR_NOT_EVALUATED", ["mnt-1", "opt-1"], "WARNING"),
                               fa.finding("LAYOUT_NOT_EVALUATED", [], "UNKNOWN")])
        out = plan_rows(dfa.plan_measurements(facts), "plan_collision_count")
        by_id = {m.subject.subject_id: m for m in out}
        self.assertEqual(set(by_id), {"plan:r0002", "plan:r0002/mnt-1+opt-1"})
        pair = by_id["plan:r0002/mnt-1+opt-1"]
        self.assertEqual((pair.state, pair.value, pair.lower, pair.upper), (dm.BOUNDED, Decimal(1), Decimal(1),
                                                                            Decimal(2)))
        self.assertEqual(pair.reason, "CHECK_NOT_EVALUATED")
        self.assertEqual(sorted(f["role"] for f in pair.details["findings"]), [dfa.COUNTED, dfa.OPEN])
        whole = by_id["plan:r0002"]
        self.assertEqual((whole.state, whole.lower, whole.upper), (dm.BOUNDED, Decimal(0), Decimal(1)))

    def test_vertical_axis_is_a_layout_note(self):
        self.assertEqual(dfa.classify({"code": "OPTICAL_AXIS_VERTICAL"}), ("plan_board_placement_count", dfa.NOTE))

    def test_info_findings_are_listed_not_counted(self):
        facts = fa.plan_facts([fa.finding("CUSTOMER_SUPPLIED_COMPONENT", ["cmp-1"], "INFO"),
                               fa.finding("FASTENING_VARIES", ["mnt-1", "opt-1"], "INFO")])
        out = dfa.plan_measurements(facts)
        board = plan_rows(out, "plan_board_placement_count")
        self.assertEqual(len(board), 1)
        self.assertEqual((board[0].subject.subject_id, board[0].value), ("plan:r0002", Decimal(0)))
        self.assertEqual([(f["code"], f["role"]) for f in board[0].details["findings"]],
                         [("CUSTOMER_SUPPLIED_COMPONENT", dfa.NOTE)])
        other = plan_rows(out, "plan_other_finding_count")
        self.assertEqual(other[0].value, Decimal(0))
        self.assertEqual(other[0].details["findings"][0]["code"], "FASTENING_VARIES")

    def test_unknown_codes_by_severity(self):
        facts = fa.plan_facts([fa.finding("A_FUTURE_ERROR", ["opt-1"], "ERROR"),
                               fa.finding("A_FUTURE_WARNING", ["opt-1"], "WARNING"),
                               fa.finding("A_FUTURE_UNKNOWN", ["opt-1"], "UNKNOWN"),
                               fa.finding("A_FUTURE_INFO", ["opt-1"], "INFO")])
        (row,) = plan_rows(dfa.plan_measurements(facts), "plan_other_finding_count")
        self.assertEqual((row.state, row.lower, row.upper), (dm.BOUNDED, Decimal(2), Decimal(3)))
        self.assertEqual(row.reason, "UNMAPPED_ENGINE_FINDING")
        self.assertEqual(len(row.details["findings"]), 4)

    def test_plan_wide_findings_name_the_revision(self):
        facts = fa.plan_facts([fa.finding("SEARCH_BUDGET_EXHAUSTED", [], "UNKNOWN"),
                               fa.finding("CONFIGURATION_NOT_SELECTED", [], "WARNING")])
        (row,) = plan_rows(dfa.plan_measurements(facts), "plan_other_finding_count")
        self.assertEqual((row.subject.kind, row.subject.subject_id), (dm.PLAN, "plan:r0002"))
        self.assertEqual((row.state, row.lower, row.upper), (dm.BOUNDED, Decimal(1), Decimal(2)))

    def test_subjects_and_severity_in_details(self):
        facts = fa.plan_facts([fa.finding("MOUNT_NOT_FOUND", ["opt-1"], "WARNING"),
                               fa.finding("BEAM_CLEARANCE", ["mnt-1", "opt-1"], "ERROR")])
        out = dfa.plan_measurements(facts)
        (mount,) = plan_rows(out, "plan_unmounted_optic_count")
        self.assertEqual((mount.subject.kind, mount.subject.subject_id), (dm.PLAN_ITEM, "plan:r0002/opt-1"))
        self.assertEqual(mount.subject.element_id, "L1")
        self.assertIn("OS-OPT-TEST-L1", mount.subject.label)
        self.assertEqual(mount.details["findings"][0]["severity"], "WARNING")
        self.assertEqual(mount.value, Decimal(1))
        (beam,) = plan_rows(out, "plan_beam_clearance_count")
        self.assertEqual(beam.subject.subject_id, "plan:r0002/mnt-1+opt-1")
        self.assertEqual(beam.subject.element_id, "L1")

    def test_project_mismatch_and_not_compared(self):
        findings = [fa.finding("PART_INTERFERENCE", ["mnt-1", "opt-1"])]
        for matches, reason in ((False, "PLAN_PROJECT_MISMATCH"), (None, "PLAN_PROJECT_NOT_COMPARED")):
            out = dfa.plan_measurements(fa.plan_facts(findings, matches=matches))
            self.assertEqual(len(out), len(dfa.PLAN_METRICS) + 1)
            for m in out:
                self.assertEqual((m.state, m.reason, m.subject.subject_id), (dm.MISSING_INPUT, reason, "plan:r0002"))
            (collision,) = plan_rows(out, "plan_collision_count")
            self.assertEqual(collision.details["findings"][0]["code"], "PART_INTERFERENCE")

    def test_configuration_is_noted(self):
        out = dfa.plan_measurements(fa.plan_facts([]), configuration="near")
        self.assertTrue(all(m.details["configuration"] == "near" and m.details["plan_geometry"] == "BASE"
                            for m in out))

    def test_facts_record(self):
        facts = fa.plan_facts([fa.finding("MOUNT_NOT_FOUND", ["opt-1"], "WARNING"),
                               fa.finding("MOUNT_NOT_FOUND", ["mnt-1"], "WARNING")])
        record = facts.as_dict()
        json.dumps(record)
        self.assertEqual(record["finding_codes"], {"MOUNT_NOT_FOUND": 2})
        self.assertEqual((record["subject_id"], record["findings_basis"], record["project_matches"]),
                         ("plan:r0002", "RECORDED", True))
        self.assertNotIn("project_document", record)

    def test_measure_combines_both_sources(self):
        class Selection:
            solids = fa.solid_report([("L1", None), ("L2", None)], [])
            project = {"configuration": None}

        out = dfa.measure(Selection(), None)
        self.assertEqual({m.metric_id for m in out}, {m.metric_id for m in dfa.METRICS})


# --------------------------------------------------------------------------------------------- real Projects

@requires_engine
class EngineProjectTests(unittest.TestCase):
    def test_clean_project_counts_zero_on_every_checked_pair(self):
        selection = select(fx.several_lenses_project())
        out = dfa.measure(selection, None)
        for metric_id in (dfa.PAIR_OVERLAP, dfa.PAIR_LIGHT_CONTACT):
            pairs = rows(out, metric_id)
            self.assertEqual(len(pairs), 21)  # L1 L2 L3 D1 C1 T1 STOP
            self.assertTrue(all(m.state == dm.EXACT and m.value == 0 for m in pairs.values()))
        self.assertIn("D1+L3", rows(out, dfa.PAIR_OVERLAP))
        self.assertEqual(rows(out, dfa.UNIT_OUTSIDE)["project"].reason, "NO_COMPOUND_UNIT")
        self.assertEqual({m.reason for m in out if m.metric_id.startswith("plan_")}, {"NO_ASSEMBLY_PLAN"})

    def test_overlapping_lenses(self):
        out = dfa.measure(select(fa.overlapping_project()), None)
        overlap = rows(out, dfa.PAIR_OVERLAP)
        self.assertEqual((overlap["L1+L2"].state, overlap["L1+L2"].value), (dm.EXACT, Decimal(1)))
        self.assertEqual(overlap["L1+L2"].details["findings"][0]["code"], "OPTICAL_BODIES_OVERLAP")
        self.assertIn("position_mm", overlap["L1+L2"].location)
        self.assertEqual((overlap["L1+L3"].value, overlap["L2+L3"].value), (Decimal(0), Decimal(0)))

    def test_internal_air_gap_drives_the_overlap_gate_without_invalidating_glass(self):
        from os_optics_kit import dfx_tool
        from tests.workflow_fixtures import invoke

        for front_z, fail in (("5.1", True), ("5.3", False)):
            with self.subTest(front_z=front_z), TempDir() as tmp:
                # S2 reaches z = 5.0125 at the clear edge and 5.25 at the physical edge.
                surfaces = [fx.surface("S1", "0", clear="9"),
                            fx.surface("S2", "4", clear="9", radius="40", conic="-1"),
                            fx.surface("S3", front_z, clear="9"), fx.surface("S4", "9.1", clear="9")]
                model = fx.sequence("A", "Air spaced", surfaces, ["N-BK7", "AIR", "N-BK7"], edge="10")
                doc = fx.project([fx.source(), fx.component("A", "A", 0.0)], [model], [fx.observation("image", 80.0)])
                self.assertFalse(select(doc).problems)
                source = fa.write(tmp, "project.json", doc)
                code, _, err = invoke(dfx_tool.main, ["check", str(source), "--rule", "DFA.OVERLAP",
                                                      "--fail-on", "fail", "--out", str(tmp / "dfx")])
                self.assertEqual(code, int(fail), err)
                report = json.loads((tmp / "dfx" / "dfx.json").read_text(encoding="utf-8"))
                (row,) = report["rows"]
                self.assertEqual(row["subject"]["id"], "A/S2+A/S3")
                self.assertEqual(row["outcome"], "FAIL" if fail else "PASS")
                self.assertAlmostEqual(row["details"]["engine_gap"]["min_thickness_mm"], float(front_z) - 5.25)
                if fail:
                    (issue,) = row["details"]["findings"]
                    self.assertEqual((issue["code"], issue["value_mm"]), ("SURFACES_INTERSECT", -0.15))

    def test_contact_where_light_crosses(self):
        out = dfa.measure(select(fa.touching_project()), None)
        self.assertEqual(rows(out, dfa.PAIR_LIGHT_CONTACT)["A+B"].value, Decimal(1))
        self.assertEqual(rows(out, dfa.PAIR_OVERLAP)["A+B"].value, Decimal(0))

    def test_compound_unit_members_and_envelope(self):
        out = dfa.measure(select(fx.compound_project()), None)
        overlap = rows(out, dfa.PAIR_OVERLAP)
        self.assertIn("OBJ/D2+OBJ/L1", overlap)
        self.assertIn("OBJ/LA_0_0+OBJ/LA_0_1", overlap)
        self.assertTrue(all(m.value == 0 for m in overlap.values()))
        for metric_id in (dfa.UNIT_OUTSIDE, dfa.UNIT_INTRUSION):
            unit = rows(out, metric_id)
            self.assertEqual(set(unit), {"OBJ"})
            self.assertEqual((unit["OBJ"].state, unit["OBJ"].value), (dm.EXACT, Decimal(0)))

    def test_member_outside_the_envelope(self):
        out = dfa.measure(select(fa.short_envelope_project()), None)
        unit = rows(out, dfa.UNIT_OUTSIDE)["OBJ"]
        self.assertEqual(unit.value, Decimal(3))  # D2 and both lenslet cells
        self.assertEqual({f.get("member_id") for f in unit.details["findings"]}, {"D2", "LA_0_0", "LA_0_1"})

    def test_body_inside_a_unit_envelope(self):
        out = dfa.measure(select(fa.intruding_project()), None)
        self.assertEqual(rows(out, dfa.UNIT_INTRUSION)["OBJ"].value, Decimal(1))
        self.assertEqual(rows(out, dfa.UNIT_OUTSIDE)["OBJ"].value, Decimal(0))


# --------------------------------------------------------------------------------------------- real plans

@requires_engine
class PlanLoadingTests(unittest.TestCase):
    """A real plan (``os-optics assembly plan derive`` with the test breadboard): ``L2`` lies below the board."""

    @classmethod
    def setUpClass(cls):
        if not catalog_available():
            raise unittest.SkipTest("no public optical catalog installed: an assembly plan binds one")
        cls.tmp = Path(tempfile.mkdtemp(prefix="opensci-dfa-")).resolve()
        cls.document = fa.lens_train_x(l2_height_mm=-300.0)
        cls.plan = fa.derive_plan(cls.document, cls.tmp / "plan")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_load_is_read_only_and_matches_its_project(self):
        before = fa.tree_digest(self.plan)
        facts = dfa.load_plan(self.plan, project=self.document)
        out = dfa.measure(select(self.document), facts)
        self.assertEqual(fa.tree_digest(self.plan), before)
        self.assertTrue(facts.project_matches)
        self.assertEqual(facts.project_hash, dfa.project_hash(self.document))
        self.assertEqual(dfa.project_hash(facts.project_document), facts.project_hash)
        self.assertEqual((facts.revision, facts.head, facts.findings_basis), (1, 1, "RECORDED"))
        record = facts.as_dict()
        json.dumps(record)
        self.assertEqual(record["name"], "plan")
        self.assertEqual(record["finding_codes"].get("PLACEMENT_BELOW_BOARD"), 1)
        board_rows = plan_rows(out, "plan_board_placement_count")
        # the counted row, and the revision's 0 row listing the INFO findings (customer-supplied components)
        (board,) = [m for m in board_rows if m.value]
        (revision,) = [m for m in board_rows if not m.value]
        self.assertEqual(revision.subject.subject_id, "plan:r0001")
        self.assertTrue(revision.details["findings"])
        self.assertEqual({f["severity"] for f in revision.details["findings"]}, {"INFO"})
        items = board.details["findings"][0]["item_ids"]
        self.assertEqual(board.subject.subject_id, f"plan:r0001/{'+'.join(items)}")
        self.assertEqual((board.state, board.value), (dm.EXACT, Decimal(1)))
        self.assertEqual(board.subject.element_id, "L2")
        self.assertEqual(board.details["findings"][0]["code"], "PLACEMENT_BELOW_BOARD")
        self.assertEqual(board.details["findings"][0]["severity"], "ERROR")
        others = [m for m in out if m.metric_id.startswith("plan_")
                  and m.metric_id not in ("plan_board_placement_count", dfa.PLAN_ERROR_METRIC)]
        self.assertTrue(all(m.state == dm.EXACT and m.value == 0 for m in others))
        configured = dfa.plan_measurements(facts, configuration="low")
        self.assertEqual({(m.state, m.reason) for m in configured},
                         {(dm.MISSING_INPUT, "PLAN_GEOMETRY_NOT_CONFIGURATION")})

    def test_explicit_revision_and_refusals(self):
        self.assertEqual(dfa.load_plan(self.plan, 1).content_digest, dfa.load_plan(self.plan).content_digest)
        cases = ((lambda: dfa.load_plan(self.plan, 2), "PLAN_REVISION_UNKNOWN"),
                 (lambda: dfa.load_plan(self.plan, 0), "BAD_ARGUMENT"),
                 (lambda: dfa.load_plan(self.tmp / "missing"), "PLAN_UNREADABLE"))
        for call, code in cases:
            with self.assertRaises(wc.WorkflowError) as caught:
                call()
            self.assertEqual(caught.exception.code, code)

    def test_inconsistent_plan_is_refused(self):
        copy_dir = self.tmp / "tampered"
        shutil.copytree(self.plan, copy_dir)
        (copy_dir / "plan.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(wc.WorkflowError) as caught:
            dfa.load_plan(copy_dir)
        self.assertEqual(caught.exception.code, "PLAN_INVALID")
        self.assertTrue(caught.exception.details["problems"])

    def test_plan_of_another_project(self):
        other = fa.lens_train_x()
        facts = dfa.load_plan(self.plan, project=other)
        self.assertFalse(facts.project_matches)
        out = dfa.plan_measurements(facts)
        self.assertEqual({m.reason for m in out}, {"PLAN_PROJECT_MISMATCH"})
        (board,) = plan_rows(out, "plan_board_placement_count")
        self.assertIn("PLACEMENT_BELOW_BOARD", {f["code"] for f in board.details["findings"]})
        self.assertEqual(board.details["source_project_hash"], dfa.project_hash(other))

    def test_not_compared_without_a_project(self):
        facts = dfa.load_plan(self.plan)
        self.assertIsNone(facts.project_matches)
        self.assertEqual({m.reason for m in dfa.plan_measurements(facts)}, {"PLAN_PROJECT_NOT_COMPARED"})
        self.assertTrue(facts.compared_with(self.document).project_matches)


if __name__ == "__main__":
    unittest.main()
