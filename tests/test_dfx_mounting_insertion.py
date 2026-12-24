"""Mount openings against clear apertures (``dfx.mounting``) and straight insertion in an assembly plan's order
(``dfx.insertion``): pure measurements on synthetic parts, requirements and plan revisions."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import unittest

from tests import dfx_fixtures_dfa as fa

from os_optics_kit.cad import lens_model as lm
from os_optics_kit.dfx import insertion, mounting
from os_optics_kit.dfx import requirements as rq
from os_optics_kit.dfx.model import BOUNDED, EXACT, MISSING_INPUT, NOT_APPLICABLE
from tests.workflow_fixtures import requires_engine

IDENTITY = (1.0, 0.0, 0.0, 0.0)


def circle(radius: str) -> lm.Outline:
    return lm.Outline(lm.CIRCLE, (float(radius), float(radius)), (radius, radius))


def rectangle(hx: str, hy: str) -> lm.Outline:
    return lm.Outline(lm.RECTANGLE, (float(hx), float(hy)), (hx, hy))


def lens(element_id: str = "L1", clear: lm.Outline | None = circle("11"), member: str | None = None
         ) -> tuple[lm.LensPart, lm.GlassBody]:
    front = lm.LensSurface("S1", lm.FRONT, 0.0, "50", clear_aperture=clear)
    back = lm.LensSurface("S2", lm.BACK, 4.0, None, clear_aperture=circle("12"))
    part = lm.LensPart(element_id, lm.PartSource(element_id.split("/")[0], member, "CATALOG"), lm.Material("N-BK7"),
                       circle("12.5"), front, back, "4")
    faces = [lm.BodyFace(s.surface_id, Decimal(0), part.outline, s) for s in (front, back)]
    return part, lm.GlassBody(element_id, part.source.component_id, member, *faces, (0.0, 0.0, 0.0), IDENTITY)


def requirement(**openings: str) -> dict[str, rq.PartRequirements]:
    surfaces = {sid: rq.SurfaceRequirements(sid, mount_opening=rq.MountOpeningRequirement(Decimal(d), "requirements"))
                for sid, d in openings.items()}
    return {"L1": rq.PartRequirements("L1", surfaces=surfaces)}


def mount(clear_aperture: float | None = None, envelope=((-10.0, -20.0, 0.0), (10.0, 20.0, 40.0))) -> dict:
    holds = {} if clear_aperture is None else {"clear_aperture_mm": clear_aperture}
    return {"kind": "MOUNT", "holds": holds, "envelope": {"min_mm": envelope[0], "max_mm": envelope[1]}}


POST = {"kind": "POST", "diameter_mm": 12.7, "length_mm": 50.0}
HOLDER = {"kind": "POST_HOLDER", "tube_diameter_mm": 25.0, "height_mm": 50.0,
          "base": {"body": {"min_mm": (-12.0, -12.0, 0.0), "max_mm": (40.0, 12.0, 10.0)}}}


def chain(n: int, x: float, first: int) -> dict[str, dict]:
    """The plan items of one lens stack standing at ``x`` on the board, assembled from step ``first``."""

    def item(role: str, sku: str, z: float, order: int, support: str, instance: str | None = None) -> dict:
        return {"role": role, "sku": sku, "design_instance_id": instance, "order": order, "support": support,
                "position_mm": (x, 0.0, z), "quaternion_wxyz": IDENTITY}

    return {f"hld-{n}": item("POST_HOLDER", "HOLDER", 0.0, first, "brd-1"),
            f"pst-{n}": item("POST", "POST", 20.0, first + 1, f"hld-{n}"),
            f"mnt-{n}": item("MOUNT", f"MOUNT-{n}", 70.0, first + 2, f"pst-{n}"),
            f"opt-{n}": item("OPTIC", "LENS", 90.0, first + 3, f"mnt-{n}", f"L{n}")}


def plan(*, matches: bool | None = True, hardware: dict | None = None, **items: dict):
    board = {"role": "BREADBOARD", "sku": "BOARD", "design_instance_id": None, "order": 1, "support": None,
             "position_mm": (0.0, 0.0, -12.7), "quaternion_wxyz": IDENTITY}
    return replace(fa.plan_facts([], matches=matches), items={"brd-1": board, **items},
                   hardware={"HOLDER": HOLDER, "POST": POST, "MOUNT-1": mount(23.0), "MOUNT-2": mount()}
                   if hardware is None else hardware)


class MountOpening(unittest.TestCase):
    def rows(self, requirements=None, facts=None, element=None):
        part, body = element or lens()
        return {m.subject.subject_id: m for m in mounting.measure([part], [body], requirements, facts)}

    def test_the_margin_is_per_side(self) -> None:
        rows = self.rows(requirement(S1="23", S2="23.5"))
        self.assertEqual((rows["L1/S1"].state, rows["L1/S1"].value), (EXACT, Decimal("0.5")))
        self.assertEqual(rows["L1/S2"].value, Decimal("-0.25"))

    def test_a_rectangular_clear_aperture_counts_with_its_diagonal(self) -> None:
        rows = self.rows(requirement(S1="12"), element=lens(clear=rectangle("3", "4")))
        self.assertEqual(rows["L1/S1"].value, Decimal("1"))

    def test_nothing_stated_is_one_row_with_the_reason(self) -> None:
        rows = self.rows()
        self.assertEqual([(s, m.state, m.reason) for s, m in rows.items()],
                         [("surfaces", MISSING_INPUT, "NO_MOUNT_STATED")])
        one_stated = self.rows(requirement(S1="23"))
        self.assertEqual((one_stated["L1/S2"].state, one_stated["L1/S2"].reason), (MISSING_INPUT, "NO_MOUNT_STATED"))
        no_aperture = self.rows(requirement(S1="23"), element=lens(clear=None))["L1/S1"]
        self.assertEqual((no_aperture.state, no_aperture.reason), (MISSING_INPUT, "NO_CLEAR_APERTURE"))

    def test_the_plan_s_mount_and_what_it_does_not_record(self) -> None:
        rows = self.rows(facts=plan(**chain(1, 0.0, 2)))
        self.assertEqual((rows["L1/S1"].value, rows["L1/S2"].value), (Decimal("0.5"), Decimal("-0.5")))
        self.assertEqual(rows["L1/S1"].details["source"], "plan:r0002/mnt-1")
        # a stated opening goes before the plan's
        self.assertEqual(self.rows(requirement(S1="30"), plan(**chain(1, 0.0, 2)))["L1/S1"].value, Decimal("4"))
        for facts, reason in ((plan(**chain(1, 0.0, 2), hardware={"MOUNT-1": mount()}), "MOUNT_APERTURE_NOT_RECORDED"),
                              (plan(**chain(1, 0.0, 2), hardware={}), "MOUNT_DATA_NOT_AVAILABLE"),
                              (plan(**chain(1, 0.0, 2), matches=False), "PLAN_PROJECT_MISMATCH")):
            row = self.rows(facts=facts)["L1/S1"]
            self.assertEqual((row.state, row.reason), (MISSING_INPUT, reason))

    def test_a_member_of_a_mounted_unit_has_no_opening_of_its_own(self) -> None:
        rows = self.rows(facts=plan(**chain(1, 0.0, 2)), element=lens("L1/A", member="A"))
        self.assertEqual({m.reason for m in rows.values()}, {"NO_MOUNT_STATED"})

    def test_the_requirements_file_states_it(self) -> None:
        document = {"schema": rq.SCHEMA, "schema_version": 1, "defaults": {"surfaces": {"*": {
            "mount_opening_diameter_mm": "23"}}}, "parts": {"L1": {"surfaces": {"S2": {
                "mount_opening_diameter_mm": None}}}}}
        import json

        stated = rq.part_requirements(lens()[0], rq.parse(json.dumps(document).encode(), "req.json"))
        self.assertEqual(stated.surface("S1").mount_opening.diameter_mm, Decimal(23))
        self.assertIsNone(stated.surface("S2").mount_opening)
        document["parts"]["L1"]["surfaces"]["S2"]["mount_opening_diameter_mm"] = "0"
        self.assertEqual([p["path"] for p in rq.validate(document)[2]],
                         ["parts.L1.surfaces.S2.mount_opening_diameter_mm"])


class Insertion(unittest.TestCase):
    @staticmethod
    def rows(facts, **kwargs) -> dict:
        return {m.subject.subject_id: m for m in insertion.measure(facts, **kwargs) if m.metric_id == insertion.INSERTION}

    @requires_engine
    def test_a_mount_set_earlier_over_the_place_of_a_later_part(self) -> None:
        wide = mount(envelope=((-58.0, -20.0, 0.0), (58.0, 20.0, 40.0)))
        hardware = {"HOLDER": HOLDER, "POST": POST, "MOUNT-1": wide, "MOUNT-2": mount(envelope=((-5, -20, 0), (5, 20, 40)))}
        stacks = {**chain(1, 0.0, 2), **chain(2, 66.0, 6)}
        rows = self.rows(plan(**stacks, hardware=hardware))
        self.assertEqual({s: m.value for s, m in rows.items()}, {"plan:r0002/hld-2": Decimal(1)})
        self.assertEqual(rows["plan:r0002/hld-2"].details["findings"][0]["item_ids"], ["mnt-1"])
        # the other order leaves the way free
        turned = {**chain(1, 0.0, 6), **chain(2, 66.0, 2)}
        self.assertEqual({s: m.value for s, m in self.rows(plan(**turned, hardware=hardware)).items()},
                         {"plan:r0002": Decimal(0)})

    @requires_engine
    def test_an_unknown_body_leaves_the_count_open(self) -> None:
        early = {"role": "COMPONENT", "sku": None, "design_instance_id": "BOX", "order": 2, "support": None,
                 "position_mm": (0.0, 200.0, 50.0), "quaternion_wxyz": IDENTITY}
        rows = self.rows(plan(**{"cmp-1": early, **chain(1, 0.0, 3)}))
        self.assertEqual({(m.state, m.lower, m.upper) for m in rows.values()}, {(BOUNDED, Decimal(0), Decimal(1))})

    def test_without_the_data(self) -> None:
        for facts, state, reason in ((None, MISSING_INPUT, "NO_ASSEMBLY_PLAN"),
                                     (plan(), NOT_APPLICABLE, "NO_SUPPORT_HARDWARE"),
                                     (plan(**chain(1, 0.0, 2), hardware={}), MISSING_INPUT, "HARDWARE_DATA_NOT_AVAILABLE"),
                                     (plan(**chain(1, 0.0, 2), matches=False), MISSING_INPUT, "PLAN_PROJECT_MISMATCH")):
            self.assertEqual([(m.state, m.reason) for m in self.rows(facts).values()], [(state, reason)])
            access = [m for m in insertion.measure(facts) if m.metric_id == insertion.ACCESS]
            self.assertEqual([m.state for m in access], [MISSING_INPUT])


if __name__ == "__main__":
    unittest.main()
