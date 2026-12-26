"""Declared access regions (``requirements.access_regions``, ``dfx.insertion``), the envelopes an assembly plan reserves as
bodies in the way of insertion, and how the bundled profile treats both: synthetic plan revisions and the Engine's own
layout geometry."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import json
import math
import unittest

from tests.test_dfx_mounting_insertion import HOLDER, IDENTITY, POST, chain, mount, plan
from tests.workflow_fixtures import requires_engine

from os_optics_kit import workflow_common as wc
from os_optics_kit.dfx import evaluate as ev
from os_optics_kit.dfx import insertion
from os_optics_kit.dfx import profile as pf
from os_optics_kit.dfx import requirements as rq
from os_optics_kit.dfx.model import BOUNDED, EXACT, MISSING_INPUT, Measurement, Subject

#: Turns local +Z to lab +X (90 deg about +Y).
AXIS_ALONG_X = (math.cos(math.pi / 4), 0.0, math.sin(math.pi / 4), 0.0)


def document(*regions: dict) -> dict:
    return {"schema": rq.SCHEMA, "schema_version": 1, "access_regions": list(regions)}


def region(region_id: str = "M1-knobs", needed: str = "ASSEMBLED", **extra) -> dict:
    out = {"region_id": region_id, "item": "mnt-1", "purpose": "ADJUSTMENT", "needed": needed,
           "box_mm": {"min": ["12", "-5", "0"], "max": ["30", "5", "40"]}}
    out.update(extra)
    return {k: v for k, v in out.items() if v is not None}


def regions(*entries: dict) -> tuple[rq.AccessRegion, ...]:
    return rq.parse(json.dumps(document(*entries)).encode(), "req.json").access_regions


def component(x: float, z: float, order: int, envelope: dict | None = None, rotation=IDENTITY) -> dict:
    out = {"role": "COMPONENT", "sku": None, "design_instance_id": "SRC", "order": order, "support": None,
           "position_mm": (x, 0.0, z), "quaternion_wxyz": rotation}
    return out if envelope is None else {**out, "envelope": envelope}


def cylinder(diameter: float, z_min: float, z_max: float) -> dict:
    return {"shape": "CYLINDER", "frame": "COMPONENT_LOCAL", "basis": "CATALOG_DESIGN_GEOMETRY", "reserve_column": True,
            "diameter_mm": diameter, "z_min_mm": z_min, "z_max_mm": z_max}


HARDWARE = {"HOLDER": HOLDER, "POST": POST, "MOUNT-1": mount(23.0), "MOUNT-2": mount()}


def access(facts, *entries: dict) -> dict:
    return {m.subject.subject_id: m for m in insertion.measure(facts, regions=regions(*entries))
            if m.metric_id == insertion.ACCESS}


class Declaration(unittest.TestCase):
    def test_a_region_is_read_exactly(self) -> None:
        (found,) = regions(region(note="tip/tilt knobs"))
        self.assertEqual((found.region_id, found.item, found.holding, found.purpose, found.needed),
                         ("M1-knobs", "mnt-1", None, "ADJUSTMENT", "ASSEMBLED"))
        self.assertEqual(found.box_min_mm, (Decimal(12), Decimal(-5), Decimal(0)))
        self.assertEqual(found.source, "requirements:access_regions[0]")
        self.assertEqual(found.as_dict()["box_mm"]["max"], ["30", "5", "40"])
        self.assertEqual(rq.parse(json.dumps({"schema": rq.SCHEMA, "schema_version": 1}).encode(), "r").access_regions,
                         ())

    def test_a_bad_id_is_not_remembered(self) -> None:
        with self.assertRaises(wc.WorkflowError) as caught:
            rq.parse(json.dumps(document(region(region_id=5), region("None"))).encode(), "req.json")
        codes = {(p["code"], p["path"]) for p in caught.exception.details["problems"]}
        self.assertEqual(codes, {("BAD_REGION", "access_regions[0].region_id")})

    def test_every_problem_is_named(self) -> None:
        bad = document(region(), region(),  # the same id twice
                       region("B", holding="L1"),  # item and holding
                       region("C", purpose="LOOK"), region("D", needed="LATER"),
                       region("E", box_mm={"min": [0, 0, 5], "max": [1, 1, 5]}),
                       {"region_id": "F", "item": "mnt-1"}, region("-G"))
        with self.assertRaises(wc.WorkflowError) as caught:
            rq.parse(json.dumps(bad).encode(), "req.json")
        problems = {(p["code"], p["path"]) for p in caught.exception.details["problems"]}
        self.assertTrue({("DUPLICATE_REGION", "access_regions[1].region_id"), ("BAD_REGION", "access_regions[2]"),
                         ("BAD_REGION", "access_regions[3].purpose"), ("BAD_REGION", "access_regions[4].needed"),
                         ("BAD_REGION", "access_regions[5].box_mm"), ("MISSING_FIELD", "access_regions[6].purpose"),
                         ("MISSING_FIELD", "access_regions[6].box_mm"),
                         ("BAD_REGION", "access_regions[7].region_id")} <= problems, problems)


class Regions(unittest.TestCase):
    """``mnt-1`` holds L1 at x 0, its region reaches 12 to 30 mm along +x at mount height; ``mnt-2`` (x 20 to 40)
    stands beside it from step 8."""

    def facts(self, **extra):
        return plan(**chain(1, 0.0, 2), **chain(2, 30.0, 6), **extra, hardware=HARDWARE)

    @requires_engine
    def test_nothing_declared_is_the_gap_row(self) -> None:
        for facts in (None, self.facts()):
            (row,) = access(facts).values()
            self.assertEqual((row.state, row.reason, row.context), (MISSING_INPUT, "NO_ACCESS_REGION_DECLARED",
                                                                   {"access_purpose": "NONE"}))

    @requires_engine
    def test_when_the_room_is_needed(self) -> None:
        rows = access(self.facts(), region(), region("M1-at-placement", needed="AT_PLACEMENT"))
        assembled, placing = rows["plan:r0002/access:M1-knobs"], rows["plan:r0002/access:M1-at-placement"]
        self.assertEqual((assembled.state, assembled.value), (EXACT, Decimal(1)))
        self.assertEqual(assembled.details["findings"][0]["item_ids"], ["mnt-2"])
        self.assertEqual(assembled.context, {"access_purpose": "ADJUSTMENT"})
        self.assertEqual(assembled.subject.element_id, "L1")
        # when mnt-1 is set (step 4), mnt-2 is not there yet; the post below it only touches the box
        self.assertEqual((placing.state, placing.value), (EXACT, Decimal(0)))

    @requires_engine
    def test_the_carrier_of_an_optic_and_parts_not_in_the_plan(self) -> None:
        rows = access(self.facts(), region(item=None, holding="L1"), region("X", item="mnt-9"),
                      region("Y", item=None, holding="L7"))
        self.assertEqual(rows["plan:r0002/access:M1-knobs"].details["item_id"], "mnt-1")
        self.assertEqual(rows["plan:r0002/access:M1-knobs"].value, Decimal(1))
        for name in ("X", "Y"):
            row = rows[f"plan:r0002/access:{name}"]
            self.assertEqual((row.state, row.reason), (MISSING_INPUT, "ACCESS_ITEM_NOT_IN_PLAN"))

    @requires_engine
    def test_a_customer_part_counts_with_its_envelope_else_leaves_the_count_open(self) -> None:
        known = access(self.facts(**{"cmp-1": component(20.0, 90.0, 1, cylinder(10.0, -5.0, 5.0))}),
                       region(needed="AT_PLACEMENT"))["plan:r0002/access:M1-knobs"]
        self.assertEqual((known.state, known.value), (EXACT, Decimal(1)))
        self.assertEqual(known.details["findings"][0]["item_ids"], ["cmp-1"])
        unknown = access(self.facts(**{"cmp-1": component(20.0, 90.0, 1)}),
                         region(needed="AT_PLACEMENT"))["plan:r0002/access:M1-knobs"]
        self.assertEqual((unknown.state, unknown.lower, unknown.upper), (BOUNDED, Decimal(0), Decimal(1)))

    @requires_engine
    def test_a_region_in_the_column_below_a_customer_envelope_is_open(self) -> None:
        # the envelope (x 15 to 25, z 395 to 405) is far above the region (x 12 to 30, z 70 to 110), but the column
        # it keeps free down to the board, where the customer's own support stands, passes through the region
        def facts(**envelope):
            return plan(**chain(1, 0.0, 2), **{"cmp-1": component(20.0, 400.0, 1, {**cylinder(10.0, -5.0, 5.0),
                                                                                   **envelope})}, hardware=HARDWARE)

        row = access(facts(), region())["plan:r0002/access:M1-knobs"]
        self.assertEqual((row.state, row.lower, row.upper), (BOUNDED, Decimal(0), Decimal(1)))
        self.assertEqual([(f["code"], f["item_ids"]) for f in row.details["findings"]],
                         [("CUSTOMER_SUPPORT_NOT_KNOWN", ["cmp-1"])])
        self.assertEqual(row.details["not_modelled"], list(insertion.ACCESS_NOT_MODELLED))
        (checked,) = [r for r in ev.evaluate(insertion.measure(facts(), regions=regions(region())), pf.load(),
                                             ev.Selection(families=("DFA",)))["rows"]
                      if r["rule_id"] == "DFA.PLAN_ACCESS"]
        self.assertNotEqual(checked["outcome"], "PASS")
        # a plan that does not reserve the column, or a region beside it, leaves nothing open
        free = access(facts(reserve_column=False), region())["plan:r0002/access:M1-knobs"]
        self.assertEqual((free.state, free.value), (EXACT, Decimal(0)))
        aside = access(facts(), region(box_mm={"min": ["12", "-5", "0"], "max": ["14", "5", "40"]}))
        self.assertEqual(aside["plan:r0002/access:M1-knobs"].value, Decimal(0))

    @requires_engine
    def test_the_column_below_a_turned_envelope_is_the_engines_world_aligned_box(self) -> None:
        """PR #338 follow-up. Failed before: the column below a yawed envelope was its exact yawed footprint, while the
        Engine (``assembly_plan.interfaces.envelope_box``) reserves the world-aligned box around the turned corners. A
        10 mm cube at x 20 turned 45 degrees: its footprint is a diamond (half diagonal 7.07 mm), the column the square
        x 12.93 to 27.07, y -7.07 to 7.07; a region in the square's corner, outside the diamond, reaches into it."""
        half = math.radians(45.0) / 2.0
        yaw = (math.cos(half), 0.0, 0.0, math.sin(half))
        cube = {"shape": "BOX", "frame": "COMPONENT_LOCAL", "basis": "CATALOG_DESIGN_GEOMETRY", "reserve_column": True,
                "min_mm": [-5.0, -5.0, -5.0], "max_mm": [5.0, 5.0, 5.0]}

        def facts(rotation):
            return plan(**chain(1, 0.0, 2), **{"cmp-1": component(20.0, 400.0, 1, cube, rotation)}, hardware=HARDWARE)

        column = insertion._column(facts(yaw), "cmp-1")
        self.assertEqual([round(v, 6) for v in (*column.lo[:2], *column.hi[:2])],
                         [round(v, 6) for v in (-5 * math.sqrt(2), -5 * math.sqrt(2), 5 * math.sqrt(2), 5 * math.sqrt(2))])
        self.assertEqual((column.pose.rotation, column.lo[2], column.hi[2]), ((1.0, 0.0, 0.0, 0.0), -400.0, -5.0))
        corner = region(box_mm={"min": ["13", "4", "0"], "max": ["14", "5", "40"]})
        row = access(facts(yaw), corner)["plan:r0002/access:M1-knobs"]
        self.assertEqual([f["code"] for f in row.details["findings"]], ["CUSTOMER_SUPPORT_NOT_KNOWN"])
        self.assertEqual(access(facts(IDENTITY), corner)["plan:r0002/access:M1-knobs"].value, Decimal(0))  # x 15 to 25

    @requires_engine
    def test_the_column_reaches_up_to_a_rolled_horizontal_cylinder(self) -> None:
        """PR #351 review. Failed before: a 20 mm cylinder with its axis turned to lab +x and rolled 45 degrees about
        it has a box around its turned corners reaching 14.14 mm below its axis, while its round body (the box the Kit
        counts) reaches 10 mm: the column stopped at -14.14 mm and left the slab under the body unreserved."""
        a, b = AXIS_ALONG_X, (math.cos(math.pi / 8), 0.0, 0.0, math.sin(math.pi / 8))
        rolled = (a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3],
                  a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2],
                  a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1],
                  a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0])
        facts = plan(**chain(1, 0.0, 2), **{"cmp-1": component(20.0, 400.0, 1, cylinder(20.0, -5.0, 5.0), rolled)},
                     hardware=HARDWARE)
        column = insertion._column(facts, "cmp-1")
        body = insertion._placed(facts, "cmp-1")[0]
        self.assertAlmostEqual(column.hi[2], body.lo[2], places=9)
        self.assertAlmostEqual(column.hi[2], -10.0, places=6)
        self.assertEqual(column.lo[2], -400.0)

    @requires_engine
    def test_a_region_on_a_customer_part_that_reaches_its_own_column_is_open(self) -> None:
        # a hand region below the customer part itself (x 17 to 23, z 200 to 390) lies in the column its own
        # support needs: the part's body is not in the way, the support may be
        def facts(**envelope):
            return plan(**chain(1, 0.0, 2), **{"cmp-1": component(20.0, 400.0, 1, {**cylinder(10.0, -5.0, 5.0),
                                                                                   **envelope})}, hardware=HARDWARE)

        below = region("C1-hand", item="cmp-1", purpose="HAND",
                       box_mm={"min": ["-3", "-3", "-200"], "max": ["3", "3", "-10"]})
        row = access(facts(), below)["plan:r0002/access:C1-hand"]
        self.assertEqual((row.state, row.lower, row.upper), (BOUNDED, Decimal(0), Decimal(1)))
        self.assertEqual([(f["code"], f["item_ids"]) for f in row.details["findings"]],
                         [("CUSTOMER_SUPPORT_NOT_KNOWN", ["cmp-1"])])
        (checked,) = [r for r in ev.evaluate(insertion.measure(facts(), regions=regions(below)), pf.load(),
                                             ev.Selection(families=("DFA",)))["rows"]
                      if r["rule_id"] == "DFA.PLAN_ACCESS"]
        self.assertNotEqual(checked["outcome"], "PASS")
        free = access(facts(reserve_column=False), below)["plan:r0002/access:C1-hand"]
        self.assertEqual((free.state, free.value), (EXACT, Decimal(0)))
        above = region("C1-hand", item="cmp-1", purpose="HAND", box_mm={"min": ["-3", "-3", "10"], "max": ["3", "3", "40"]})
        self.assertEqual(access(facts(), above)["plan:r0002/access:C1-hand"].value, Decimal(0))

    def test_without_a_plan_or_for_another_design(self) -> None:
        for facts, reason in ((None, "NO_ASSEMBLY_PLAN"), (replace(self.facts(), project_matches=False),
                                                          "PLAN_PROJECT_MISMATCH")):
            (row,) = access(facts, region()).values()
            self.assertEqual((row.state, row.reason, row.context["access_purpose"]),
                             (MISSING_INPUT, reason, "ADJUSTMENT"))
            self.assertEqual(row.details["not_modelled"], list(insertion.ACCESS_NOT_MODELLED))
            (refused,) = [m for m in insertion.measure(facts) if m.metric_id == insertion.INSERTION]
            self.assertEqual(refused.details["not_modelled"], list(insertion.NOT_MODELLED))


@requires_engine
class Envelopes(unittest.TestCase):
    def rows(self, facts) -> dict:
        return {m.subject.subject_id: m for m in insertion.measure(facts) if m.metric_id == insertion.INSERTION}

    def test_an_earlier_customer_part_over_the_place_of_a_holder(self) -> None:
        # a horizontal cylinder from x 55 to 85 at 115 to 125 mm height, set before the stack at x 66
        source = component(60.0, 120.0, 1, cylinder(10.0, -5.0, 25.0), AXIS_ALONG_X)
        rows = self.rows(plan(**chain(1, 66.0, 2), **{"cmp-1": source}, hardware=HARDWARE))
        self.assertEqual(rows["plan:r0002/hld-1"].value, Decimal(1))
        self.assertEqual(rows["plan:r0002/hld-1"].details["findings"][0]["item_ids"], ["cmp-1"])
        self.assertEqual(rows["plan:r0002/hld-1"].details["own_insertion_not_modelled"],
                         [{"item_id": "cmp-1", "role": "COMPONENT", "design_instance_id": "SRC",
                           "reason": "MOUNTED_BY_THE_CUSTOMER"},
                          {"item_id": "opt-1", "role": "OPTIC", "design_instance_id": "L1",
                           "reason": "OPTIC_INTO_MOUNT"}])
        # the same part 40 mm farther along +y is beside the stack
        aside = {**source, "position_mm": (60.0, 40.0, 120.0)}
        self.assertEqual({s: m.value for s, m in self.rows(plan(**chain(1, 66.0, 2), **{"cmp-1": aside},
                                                                 hardware=HARDWARE)).items()},
                         {"plan:r0002": Decimal(0)})

    def test_a_horizontal_cylinder_is_its_own_box(self) -> None:
        box, exact = insertion._turned("c", (-5.0, -5.0, -5.0), (5.0, 5.0, 25.0), (0.0, 0.0, 0.0), AXIS_ALONG_X,
                                       cylinder=True)
        self.assertTrue(exact)
        self.assertEqual([round(v, 9) for v in box.bounds], [-5.0, -5.0, -5.0, 25.0, 5.0, 5.0])
        tilted = (math.cos(math.pi / 8), math.sin(math.pi / 8), 0.0, 0.0)  # 45 deg about +x
        box, exact = insertion._turned("b", (-1.0, -1.0, -1.0), (1.0, 1.0, 1.0), (0.0, 0.0, 0.0), tilted)
        self.assertFalse(exact)
        self.assertAlmostEqual(box.bounds[5], math.sqrt(2), places=12)


class BundledProfile(unittest.TestCase):
    """The gap row hides the undeclared case; a declared region is a person's decision; mirror, splitter and filter
    coatings have no public angle limit."""

    def evaluate(self, measurements: list) -> dict:
        return ev.evaluate(measurements, pf.load(), ev.Selection(families=("DFA", "DFM")))

    def test_an_undeclared_region_is_coverage_only(self) -> None:
        body = self.evaluate(insertion.measure(None))
        self.assertFalse([r for r in body["rows"] if r["rule_id"] == "DFA.PLAN_ACCESS"])
        record = next(r for r in body["coverage"]["rules"] if r["rule_id"] == "DFA.PLAN_ACCESS")
        self.assertEqual(record["disabled_subjects"], ["plan"])

    def test_a_declared_region_asks_a_person(self) -> None:
        subject = Subject("PLAN_ITEM", "plan:r0002/access:K")
        for value, outcome in (("1", "MANUAL_REVIEW"), ("0", "PASS")):
            measured = Measurement(insertion.ACCESS, subject, EXACT, value=Decimal(value),
                                   context={"access_purpose": "TOOL"})
            (row,) = [r for r in self.evaluate([measured])["rows"] if r["rule_id"] == "DFA.PLAN_ACCESS"]
            self.assertEqual((row["outcome"], row["limit"]["limit_id"]), (outcome, "DFA.PLAN_ACCESS.ZERO"))
            self.assertIn("S-OS-KIT-ACCESS-REGIONS", row["limit"]["source_refs"])

    def test_mirror_splitter_and_filter_coatings_report_no_angle_limit(self) -> None:
        from os_optics_kit.dfx import incidence
        from os_optics_kit.dfx.model import COATING_KINDS

        others = [k for k in COATING_KINDS if k not in ("NONE", "ANTI_REFLECTION")]
        measured = [Measurement(incidence.INCIDENCE, Subject("SURFACE", f"M/{kind}"), EXACT, value=Decimal("44"),
                                context={"coating_kind": kind}) for kind in others]
        body = self.evaluate(measured)
        self.assertFalse([r for r in body["rows"] if r["rule_id"] == "FAB.AOI.MAX"])
        record = next(r for r in body["coverage"]["rules"] if r["rule_id"] == "FAB.AOI.MAX")
        self.assertEqual(record["disabled_subjects"], sorted(f"M/{kind}" for kind in others))


if __name__ == "__main__":
    unittest.main()
