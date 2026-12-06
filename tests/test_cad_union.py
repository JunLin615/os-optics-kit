"""The union of mechanical B-Rep bodies is checked against the bodies before it stands for them (os-optics#92).

A Boolean fusion can complete with a valid B-Rep and still be wrong: on a vendor mount, Open CASCADE fused four touching
or overlapping bodies into one inside-out fragment of a screw (about -0.01 mm^3), and every body was reported imported
while light passed through the mount's wall. ``occ.union`` now checks its result (``occ._union_problem``: solid
volumes, total volume, points just inside and outside each body) and returns no union when it is wrong; the bodies are
then meshed on their own, those that overlap are fused again by themselves, and the facets of every solid must hold the
volume of the bodies they name (``mechanics._volume_problem``).

The parts are generated here with Open CASCADE (``OCP``): a mount (a bored block with a broad prong and a small boss on
top), a screw driven into it (a true overlap), a plate on its top face and a nut on its side (touching). A wrong fusion
is stood in for by patching ``occ._fused`` (the native fusion) to return the fragment.

* ``UnionCheckTests`` (OCP): right unions of nested, overlapping, disjoint, touching and opposed bodies pass; an
  inside-out fragment, no solid, a union missing the nut or the boss (its volume still above the mount's), the nut
  replaced by scraps that keep its box, and added material are each found;
* ``ClassifierTests`` (OCP): the ray classifier agrees with ``BRepClass3d`` on the mount, falls back to it when
  undecided, probes off misleading face samples are classified, and a lying fast classifier rejects no right union;
* ``MechanicsUnionTests`` (OCP, Engine): with the wrong fusion every body is imported or refused with a code, the mount
  part holds the mount's volume, and the overlapping screw is fused with the mount by itself; a wrong union that passed
  the check is still caught by its facets' volume;
* ``MountRayTests`` (OCP, Engine): imported onto a bench, the bore passes the beam and the wall, the prong and the nut
  absorb it, with the native fusion and with the wrong one.
"""

from __future__ import annotations

import math
from pathlib import Path
import unittest
from unittest.mock import patch

from os_optics_kit.cad import mechanics
from tests.test_cad_import import bench, cad, facet_bodies, plane_power, requires_ocp, run, SOURCE_W
from tests.test_cad_import_bindings import write_step
from tests.workflow_fixtures import TempDir, requires_engine

# The mount: a 30 x 24 x 10 mm block with a 6 mm bore along Z, a 10 x 4 mm prong on +X, a 0.8 mm boss on top.
BLOCK = (-15.0, -12.0, 0.0, 15.0, 12.0, 10.0)
BORE = 6.0
PRONG = (15.0, -2.0, 0.0, 25.0, 2.0, 10.0)
BOSS = (10.0, 10.0, 10.0, 0.8, 1.5)  # x, y, z0, radius, height
SCREW = (10.0, -8.0, -3.0, 1.5, 8.0)  # 5 mm of it inside the block
PLATE = (-15.0, -12.0, 10.0, -7.0, 12.0, 10.5)  # on the top face, clear of the bore
NUT = (-19.0, -3.0, 2.0, -15.0, 3.0, 8.0)  # on the -X face


def shapes():
    from tests.test_cad_outline import box, cut, cylinder_z, fuse

    mount = fuse(fuse(cut(box(*BLOCK), cylinder_z(0.0, 0.0, -1.0, BORE, 12.0)), box(*PRONG)), cylinder_z(*BOSS))
    return {"MOUNT": mount, "SCREW": cylinder_z(*SCREW), "PLATE": box(*PLATE), "NUT": box(*NUT)}


def load(directory: Path, named: dict, name: str = "parts"):
    """The bodies of a STEP file of the ``named`` shapes, in that order (``B1``...)."""
    from os_optics_kit.cad import occ

    step = write_step(directory / f"{name}.step", list(named.values()))
    return step, occ.load(step).bodies


def fragment():
    """An inside-out sliver inside the screw: what the native fusion returned for the vendor mount."""
    from tests.test_cad_outline import box

    return box(10.0, -8.0, -3.0, 10.2, -7.9, -2.5).Reversed()


def compound(*solids):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    builder, out = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(out)
    for solid in solids:
        builder.Add(out, solid)
    return out


def solids_of(shape) -> list:
    from OCP.TopAbs import TopAbs_SOLID

    from os_optics_kit.cad import occ

    return occ._explore(shape, TopAbs_SOLID)


def wrong_when(count: int, result):
    """A stand-in for ``occ._fused`` that returns ``result()`` when fusing ``count`` shapes, else fuses them."""
    from os_optics_kit.cad import occ

    real = occ._fused

    def fused(shapes):
        return (result(), "") if len(shapes) == count else real(shapes)

    return fused


@requires_ocp
class UnionCheckTests(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(TempDir())

    def check(self, named: dict, union) -> str:
        from os_optics_kit.cad import occ

        _, bodies = load(self.dir, named)
        return occ._union_problem(bodies, solids_of(union))[0]

    def real_union(self, named: dict):
        from os_optics_kit.cad import occ

        return occ._fused([occ._copy(s) for s in named.values()])[0]

    def test_right_unions_pass(self):
        from os_optics_kit.cad import occ
        from tests.test_cad_outline import box, cylinder_z

        wedge = shapes()["MOUNT"]
        cases = {
            "nested": {"OUTER": box(0, 0, 0, 10, 10, 10), "INNER": box(2, 2, 2, 5, 5, 5)},
            "overlapping": {"A": box(0, 0, 0, 10, 10, 10), "B": box(5, 5, 5, 15, 15, 15)},
            "disjoint": {"A": box(0, 0, 0, 10, 10, 10), "B": box(20, 0, 0, 30, 10, 10)},
            "touching": {"A": box(0, 0, 0, 10, 10, 10), "B": box(10, 2, 2, 14, 8, 8)},
            "opposed": {"A": wedge, "B": rotated(wedge, 180.0, (0, 0, 1), (0, -24.0, 0))},
            "mount": shapes(),
            "pin_in_hole": {"A": box(0, 0, 0, 10, 10, 10), "B": cylinder_z(5, 5, -2, 1, 14)},
        }
        for name, named in cases.items():
            with self.subTest(case=name):
                _, bodies = load(self.dir, named, name)
                union, why = occ.union(bodies)
                self.assertIsNotNone(union, why)
                self.assertEqual(sorted(i for _, ids in union for i in ids), sorted(b.body_id for b in bodies))

    def test_an_inside_out_fragment_is_found(self):
        problem = self.check(shapes(), compound(fragment()))
        self.assertIn("inside out", problem)

    def test_no_solid_is_found(self):
        self.assertEqual(self.check(shapes(), compound()), "it holds no solid")

    def test_a_union_missing_the_nut_is_found_though_its_volume_exceeds_the_mount(self):
        named = shapes()
        without = self.real_union({k: v for k, v in named.items() if k != "NUT"})
        problem = self.check(named, without)
        self.assertIn("inside body B4 is outside the union", problem)

    def test_a_union_missing_the_boss_is_found(self):
        from tests.test_cad_outline import cut, cylinder_z

        named = shapes()
        x, y, z0, r, h = BOSS
        problem = self.check(named, cut(self.real_union(named), cylinder_z(x, y, z0 - 0.01, r + 0.01, h + 1.0)))
        self.assertIn("inside body B1 is outside the union", problem)

    def test_scraps_keeping_the_nuts_box_are_found(self):
        from tests.test_cad_outline import box

        named = shapes()
        x0, y0, z0, x1, y1, z1 = NUT
        scraps = [box(x, y, z, x + 0.1 * (1 if x == x0 else -1), y + 0.1 * (1 if y == y0 else -1),
                      z + 0.1 * (1 if z == z0 else -1)) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
        union = compound(*solids_of(self.real_union({k: v for k, v in named.items() if k != "NUT"})), *scraps)
        problem = self.check(named, union)
        self.assertIn("inside body B4 is outside the union", problem)

    def test_added_material_is_found(self):
        from tests.test_cad_outline import box, fuse

        named = shapes()
        # 8 mm^3 beside the nut's +Y face, within the screw's 35 mm^3 overlap the bodies' sum counts twice
        problem = self.check(named, fuse(self.real_union(named), box(-18.0, 3.0, 3.0, -16.0, 4.0, 7.0)))
        self.assertIn("is inside the union: the fusion added material", problem)


@requires_ocp
class ClassifierTests(unittest.TestCase):
    """``occ._Classifier.state`` (rays) against ``exact`` (``BRepClass3d``), and the probes it picks."""

    def setUp(self):
        self.dir = self.enterContext(TempDir())

    def points(self, body) -> list:
        """A lattice over the body's box (a little beyond it) and points just off each face on both sides."""
        import itertools

        from os_optics_kit.cad import occ

        (x0, y0, z0), (x1, y1, z1) = body.box
        n = 7
        out = [(x0 - 1 + (x1 - x0 + 2) * (i + 0.37) / n, y0 - 1 + (y1 - y0 + 2) * (j + 0.41) / n,
                z0 - 1 + (z1 - z0 + 2) * (k + 0.43) / n) for i, j, k in itertools.product(range(n), repeat=3)]
        for face in body.faces:
            for step in (1e-2, -1e-2, 1e-4, -1e-4):
                out.append(occ._add(face.sample_point, occ._scale(face.sample_normal, step)))
        return out

    def test_the_rays_agree_with_the_exact_classifier(self):
        from os_optics_kit.cad import occ

        wedge = shapes()["MOUNT"]
        named = dict(shapes(), OPPOSED=rotated(wedge, 180.0, (0, 0, 1), (0, -24.0, 0)))
        _, bodies = load(self.dir, named)
        for body in bodies:
            classifier = occ._Classifier(body.handle)
            for point in self.points(body):
                exact = classifier.exact(point)
                if exact in ("IN", "OUT"):
                    with self.subTest(body=body.body_id, point=point):
                        self.assertEqual(classifier.state(point), exact)

    def test_undecided_rays_fall_back_to_the_exact_classifier(self):
        from os_optics_kit.cad import occ

        _, bodies = load(self.dir, shapes())
        classifier = occ._Classifier(bodies[0].handle)
        with patch.object(occ._Classifier, "_ray", return_value=None):
            for point in self.points(bodies[0])[::5]:
                self.assertEqual(classifier.state(point), classifier.exact(point))

    def test_probes_off_misleading_faces_are_classified_not_assumed(self):
        """A trimmed face's sample point and normal may not show which side is inside: with every normal turned
        around, the probes taken inside are still inside the body and those taken outside outside it."""
        import dataclasses

        from os_optics_kit.cad import occ

        _, bodies = load(self.dir, shapes())
        for body in bodies:
            turned = dataclasses.replace(body, faces=tuple(
                dataclasses.replace(f, sample_normal=occ._scale(f.sample_normal, -1.0)) for f in body.faces))
            classifier = occ._Classifier(body.handle)
            inside, outside = occ._probes(turned, classifier)
            self.assertTrue(inside)
            self.assertEqual({classifier.exact(p) for p in inside}, {"IN"}, body.body_id)
            self.assertEqual({classifier.exact(p) for p in outside} - {"OUT"}, set(), body.body_id)

    def test_a_lying_fast_classifier_does_not_reject_a_right_union(self):
        """Contradictions are classified again exactly before they count: rays that call every point inside (or
        leave every point undecided) neither reject a right union nor name a body's solid wrongly."""
        from os_optics_kit.cad import occ

        named = shapes()
        _, bodies = load(self.dir, named)
        union = solids_of(occ._fused([occ._copy(s) for s in named.values()])[0])
        for answer in (True, None):
            with self.subTest(rays=answer), patch.object(occ._Classifier, "_ray", return_value=answer):
                problem, holders = occ._union_problem(bodies, union)
                self.assertEqual(problem, "")
                self.assertEqual(set(holders), {b.body_id for b in bodies})


def rotated(shape, degrees, axis, shift):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

    turn, move = gp_Trsf(), gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(*axis)), math.radians(degrees))
    move.SetTranslation(gp_Vec(*shift))
    return BRepBuilderAPI_Transform(BRepBuilderAPI_Transform(shape, turn, True).Shape(), move, True).Shape()


def volume(shape) -> float:
    from os_optics_kit.cad import occ

    return occ._volume(shape)[0]


@requires_ocp
@requires_engine
class MechanicsUnionTests(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(TempDir())
        _, self.bodies = load(self.dir, shapes())
        self.ids = {name: b.body_id for name, b in zip(shapes(), self.bodies)}

    def build(self) -> mechanics.Result:
        return mechanics.build(self.bodies, mechanics.Options(prefix="P", source_name="parts.step", source_format="STEP"))

    def held(self, result: mechanics.Result) -> dict[str, float]:
        """The volume of each part's facets, by the bodies it names."""
        from os_optics_kit.cad import meshes
        from tests.test_cad_mechanics import part_mesh

        return {",".join(p.bodies): meshes.volume(part_mesh(p)) for p in result.parts}

    def assert_every_body_held_or_refused(self, result: mechanics.Result):
        named = [b for p in result.parts for b in p.bodies]
        self.assertEqual(sorted(named + list(result.refused)), sorted(b.body_id for b in self.bodies))
        by_id = {b.body_id: b for b in self.bodies}
        for part, held in self.held(result).items():
            largest = max(by_id[i].volume_mm3 for i in part.split(","))
            self.assertGreater(held, largest - 2 * 0.05 * max(by_id[i].area_mm2 for i in part.split(",")), part)

    def test_the_native_fusion_imports_every_body(self):
        result = self.build()
        self.assertEqual(result.refused, {})
        self.assert_every_body_held_or_refused(result)

    def test_a_wrong_fusion_is_not_imported_as_the_bodies(self):
        from os_optics_kit.cad import occ

        with patch.object(occ, "_fused", side_effect=wrong_when(4, lambda: compound(fragment()))):
            result = self.build()
        self.assert_every_body_held_or_refused(result)
        mount, screw = self.ids["MOUNT"], self.ids["SCREW"]
        # the screw overlaps the mount: the two are fused by themselves; plate and nut touch: parts of their own
        self.assertEqual(result.refused, {})
        [part] = [p for p in result.parts if mount in p.bodies]
        self.assertEqual(sorted(part.bodies), sorted([mount, screw]))
        self.assertTrue(any("is not the bodies' union" in n and "inside out" in n for n in part.report["notes"]))
        self.assertTrue(any(n.startswith(f"fused the overlapping bodies {mount}, {screw}") for n in part.report["notes"]))
        # within 0.2 % (the facets' chords; the screw's 21 mm^3 below the block is 0.3 %)
        union = volume(occ._fused([shapes()["MOUNT"], shapes()["SCREW"]])[0])
        self.assertAlmostEqual(self.held(result)[",".join(part.bodies)], union, delta=2e-3 * union)

    def test_a_wrong_union_past_the_check_is_caught_by_its_facets_volume(self):
        from os_optics_kit.cad import occ

        everything = tuple(b.body_id for b in self.bodies)
        with patch.object(occ, "union", side_effect=lambda bodies: ([(fragment(), tuple(b.body_id for b in bodies))], "")):
            result = self.build()
        self.assert_every_body_held_or_refused(result)
        self.assertNotIn(everything, [tuple(p.bodies) for p in result.parts])
        # the screw's own union with the mount is wrong too (patched): the smaller, overlapping body is refused
        self.assertEqual({k: v[0] for k, v in result.refused.items()}, {self.ids["SCREW"]: "MECHANICS_OVERLAP"})
        notes = [n for p in result.parts for n in p.report["notes"]]
        self.assertTrue(any("could not be meshed as one solid" in n and "less than body" in n for n in notes), notes)


@requires_ocp
@requires_engine
class MountRayTests(unittest.TestCase):
    """Rays along +Z through the bore, the block's wall, the prong and the nut."""

    RAYS = {"bore": (0.0, 0.0), "wall": (-10.0, 0.0), "prong": (20.0, 0.0), "nut": (-17.0, 0.0)}

    def setUp(self):
        if not facet_bodies():
            self.skipTest("this os-optics traces a holed face of facets facet by facet (no facet bodies)")
        self.dir = self.enterContext(TempDir())
        self.step, _ = load(self.dir, shapes(), "mount")

    def powers(self, label: str) -> dict[str, float]:
        out = {}
        for ray, (x, y) in self.RAYS.items():
            pass_bench = bench(self.dir / f"{label}-{ray}.json", (x, y, -20.0), plane_at=(x, y, 30.0), waist=0.3)
            code, summary, err = cad("import", self.step, "--role", "mechanical", "--into", pass_bench,
                                     "--out", self.dir / f"{label}-{ray}-mounted.json")
            self.assertEqual(code, 0, err)
            self.assertEqual(summary["status"], "IMPORTED")
            result = run(self.dir / f"{label}-{ray}-mounted.json", self.dir / f"{label}-{ray}-run")
            self.assertNotIn(result["observations"][0]["status"], ("OUT_OF_MODEL_SCOPE", "UNKNOWN"))
            out[ray] = plane_power(result) / SOURCE_W
        return out

    def assert_clipped(self, powers: dict[str, float]):
        self.assertGreater(powers["bore"], 0.999)
        self.assertEqual({k: v for k, v in powers.items() if k != "bore"}, {"wall": 0.0, "prong": 0.0, "nut": 0.0})

    def test_the_native_fusion_clips_the_beam(self):
        self.assert_clipped(self.powers("native"))

    def test_a_wrong_fusion_still_clips_the_beam(self):
        from os_optics_kit.cad import occ

        with patch.object(occ, "_fused", side_effect=wrong_when(4, lambda: compound(fragment()))):
            self.assert_clipped(self.powers("wrong"))


if __name__ == "__main__":
    unittest.main()
