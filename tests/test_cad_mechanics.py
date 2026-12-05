"""Opaque mechanical parts (``os_optics_kit.cad.mechanics``): bodies into facet solids the Engine accepts.

Meshes built here stand for STL files; the B-Rep cases read ``tests/data/cad/mechanics.step`` (pairs of boxes touching on
a face, overlapping, touching along an edge) and ``lens_in_mount.step``. They need the Engine (its facet checks); the
B-Rep cases need Open CASCADE (``OCP``) too, and are skipped without it unless ``OS_OPTICS_KIT_REQUIRE_CAD=1``.
"""

from __future__ import annotations

from functools import lru_cache
from importlib.util import find_spec
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from os_optics_kit import workflow_common as wc
from os_optics_kit.cad import mechanics, meshes
from os_optics_kit.cad.model import Body, Mesh
from tests.test_cad_meshes import cube, joined, tube
from tests.workflow_fixtures import requires_engine, source

DATA = Path(__file__).resolve().parent / "data" / "cad"
TRUTH = json.loads((DATA / "fixtures.json").read_text(encoding="utf-8"))["files"]["mechanics.step"]
requires_ocp = unittest.skipUnless(find_spec("OCP") is not None or os.environ.get("OS_OPTICS_KIT_REQUIRE_CAD") == "1",
                                   'Open CASCADE (OCP) is not installed: python -m pip install cadquery-ocp-novtk')
STL = mechanics.Options(prefix="P", source_name="part.stl", source_format="STL", chord_deviation_mm=0.01)
STEP = mechanics.Options(prefix="P", source_name="mechanics.step", source_format="STEP")


def mesh_body(mesh: Mesh, body_id: str = "B1") -> Body:
    return Body(body_id=body_id, name=None, path=(), kind="MESH", faces=(), volume_mm3=meshes.volume(mesh),
                area_mm2=meshes.area(mesh), box=meshes.box(mesh), centroid=meshes.centroid(mesh), handle=mesh)


def part_mesh(part: mechanics.Part) -> Mesh:
    model = part.model["model"]
    return Mesh(tuple(tuple(float(x) for x in v) for v in model["vertices_mm"]), tuple(tuple(t) for t in model["triangles"]))


def project(parts: list[mechanics.Part]) -> dict:
    """A Project of the parts (in the CAD frame) and a beam."""
    components = [source()] + [
        {"instance_id": p.instance_id, "optical_role": "other_optical",
         "custom_part": {"custom_part_key": p.instance_id, "description": "Opaque part."}, "optical_model_id": p.model["model_id"],
         "nominal_pose": {"position_mm": [0.0, 0.0, 0.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]},
         "selected_parameters": [], "retained_dofs": []} for p in parts]
    document = {"schema": "opensci.project", "project_schema_version": "2.0", "components": components, "observations": [],
                "targets": [], "optical_models": [p.model for p in parts], "model_materials": [mechanics.opaque_material()]}
    patches = max(p.patches for p in parts)
    if patches > 1024:
        document["compute_budget"] = {"max_mesh_patches": patches}
    return document


@requires_engine
class Accepted(unittest.TestCase):
    """Every part is a closed facet solid the Engine takes, alone and in a Project with the others."""

    def accepted(self, result: mechanics.Result, *, together: bool = True) -> None:
        from os_optics.local import json_api

        for part in result.parts:
            mesh = part_mesh(part)
            self.assertIsNone(meshes.problems(mesh))
            self.assertIsNone(meshes.solid_problem(mesh))
            self.assertEqual(meshes.patch_count(mesh), part.patches)
        if result.parts and together:
            check = json_api.check_project(project(result.parts))
            self.assertTrue(check["ok"], check)


class MeshParts(Accepted):
    def build(self, mesh: Mesh, options: mechanics.Options = STL) -> mechanics.Result:
        result = mechanics.build([mesh_body(mesh)], options)
        self.accepted(result)
        return result

    def test_one_closed_mesh_is_one_part(self):
        result = self.build(tube())
        self.assertEqual((len(result.parts), result.refused), (1, {}))
        report = result.parts[0].report
        self.assertEqual((report["approximation"], report["max_chord_deviation_mm"], report["bodies"]),
                         ("TESSELLATED_FROM_CAD", 0.01, ["B1"]))

    def test_solids_sharing_a_written_face_become_their_union(self):
        mirrored = meshes.transformed(cube(), ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), (10.0, 0.0, 0.0))
        result = self.build(joined(cube(), mirrored))
        self.assertEqual(len(result.parts), 1)
        mesh = part_mesh(result.parts[0])
        self.assertEqual((len(meshes.shells(mesh)), len(mesh.triangles)), (1, 20))
        self.assertAlmostEqual(meshes.volume(mesh), 2000.0, places=6)

    def test_solids_touching_along_an_edge_are_separate_parts(self):
        result = self.build(joined(cube(), cube(10.0, (10.0, 10.0, 0.0))))
        self.assertEqual((len(result.parts), result.refused), (2, {}))
        self.assertEqual([round(meshes.volume(part_mesh(p)), 6) for p in result.parts], [1000.0, 1000.0])

    def test_separate_solids_share_one_part(self):
        result = self.build(joined(cube(), cube(4.0, (20.0, 0.0, 0.0)), tube(start=40.0)))
        self.assertEqual(len(result.parts), 1)
        self.assertEqual(len(meshes.shells(part_mesh(result.parts[0]))), 3)

    def test_overlapping_solids_refuse_the_file(self):
        result = self.build(joined(cube(), cube(10.0, (8.0, 0.0, 0.0))))
        self.assertEqual(result.parts, [])
        self.assertEqual(result.refused["B1"][0], "MECHANICS_OVERLAP")

    def test_solids_touching_within_the_chord_deviation_are_separate_parts(self):
        # each part alone: an Engine before the facet-solid contact allowance (os-optics#92) reports the 5 um as an overlap
        result = mechanics.build([mesh_body(joined(cube(), cube(10.0, (9.995, 0.0, 0.0))))], STL)
        self.accepted(result, together=False)
        self.assertEqual((len(result.parts), result.refused), (2, {}))

    def test_a_solid_beyond_the_facet_limits_is_refused_and_solids_within_them_share_parts(self):
        with patch.object(meshes, "MAX_VERTICES", 70):  # a tube of n sides has 4n vertices
            too_large = self.build(tube(n=20))
            self.assertEqual(too_large.parts, [])
            self.assertEqual(too_large.refused["B1"][0], "MESH_TOO_LARGE")
            split = self.build(joined(tube(n=8), tube(n=8, start=10.0), tube(n=8, start=20.0)))
        self.assertEqual(split.refused, {})
        self.assertEqual(sorted(len(meshes.shells(part_mesh(p))) for p in split.parts), [1, 2])

    def test_facets_the_engine_cannot_outline_refuse_the_file(self):
        with patch.object(meshes, "traceable", side_effect=ValueError("facet 3 has no simple outline")):
            result = mechanics.build([mesh_body(tube())], STL)
        self.assertEqual(result.parts, [])
        self.assertEqual(result.refused["B1"][0], "MECHANICS_NOT_TRACEABLE")

    def test_an_exact_mesh_states_no_chord_deviation(self):
        exact = mechanics.Options(prefix="P", source_name="part.stl", source_format="STL", facets_exact=True)
        report = self.build(cube(), exact).parts[0].report
        self.assertEqual((report["approximation"], report["max_chord_deviation_mm"]), ("FACETED_EXACT", None))


@lru_cache(maxsize=None)
def fixture(name: str = "mechanics.step"):
    from os_optics_kit.cad import occ

    return occ.load(DATA / name)


def bodies(*names: str) -> list[Body]:
    return [b for b in fixture().bodies if b.name in names]


@requires_ocp
class BRepParts(Accepted):
    def build(self, *names: str) -> mechanics.Result:
        result = mechanics.build(bodies(*names), STEP)
        self.accepted(result)
        return result

    def test_bodies_touching_on_a_face_are_fused_into_one_part(self):
        result = self.build("FACE_A", "FACE_B")
        self.assertEqual((len(result.parts), result.refused), (1, {}))
        report = result.parts[0].report
        self.assertTrue(report["fused"])
        self.assertEqual(len(report["bodies"]), 2)
        mesh = part_mesh(result.parts[0])
        self.assertEqual(len(meshes.shells(mesh)), 1)
        self.assertAlmostEqual(meshes.volume(mesh), TRUTH["union_volumes_mm3"]["FACE"], places=3)

    def test_overlapping_bodies_are_fused_into_one_part(self):
        result = self.build("OVER_A", "OVER_B")
        self.assertEqual((len(result.parts), result.refused), (1, {}))
        self.assertAlmostEqual(meshes.volume(part_mesh(result.parts[0])), TRUTH["union_volumes_mm3"]["OVER"], places=3)

    def test_bodies_touching_along_an_edge_are_separate_parts(self):
        result = self.build("EDGE_A", "EDGE_B")
        self.assertEqual((len(result.parts), result.refused), (2, {}))
        self.assertEqual(sorted(b for p in result.parts for b in p.bodies), sorted(b.body_id for b in bodies("EDGE_A", "EDGE_B")))

    def test_every_pair_together(self):
        result = self.build(*(b["name"] for b in TRUTH["bodies"]))
        self.assertEqual((len(result.parts), result.refused), (2, {}))
        self.assertEqual([p.instance_id for p in result.parts], ["P_MECH", "P_MECH2"])

    def test_overlapping_bodies_that_cannot_be_fused_refuse_the_smaller(self):
        from os_optics_kit.cad import occ

        with patch.object(occ, "union", return_value=(None, "the Boolean fusion did not complete")):
            result = self.build("OVER_A", "OVER_B")
        (over_a,), (over_b,) = bodies("OVER_A"), bodies("OVER_B")
        self.assertEqual([p.bodies for p in result.parts], [[over_a.body_id]])
        self.assertEqual(list(result.refused), [over_b.body_id])
        self.assertEqual(result.refused[over_b.body_id][0], "MECHANICS_OVERLAP")

    def test_a_body_that_cannot_be_meshed_is_refused_and_the_others_imported(self):
        from os_optics_kit.cad import occ

        failing = bodies("EDGE_B")[0]
        real = occ.mesh_solid

        def mesh_solid(shape, **options):
            if shape.IsSame(failing.handle):
                raise wc.WorkflowError("CAD_TESSELLATION_FAILED", "the mesher left face 3 of solid 1 without triangles")
            return real(shape, **options)

        with patch.object(occ, "union", return_value=(None, "the Boolean fusion did not complete")), \
                patch.object(occ, "mesh_solid", side_effect=mesh_solid):
            result = self.build("FACE_A", "EDGE_B")
        self.assertEqual([p.bodies for p in result.parts], [[bodies("FACE_A")[0].body_id]])
        self.assertEqual(result.refused[failing.body_id][0], "CAD_TESSELLATION_FAILED")

    def test_facets_that_do_not_bound_a_solid_are_meshed_again_finer(self):
        real = mechanics._checked
        calls = []

        def checked(mesh):
            calls.append(mesh)
            if len(calls) == 1:
                return mechanics._Failure("MECHANICS_NOT_SOLID", "facets 1 and 7 cross or overlap each other")
            return real(mesh)

        with patch.object(mechanics, "_checked", side_effect=checked):
            result = self.build("FACE_A")
        report = result.parts[0].report
        self.assertEqual(report["deflection_mm"], mechanics.DEFAULT_DEFLECTION_MM / 2)
        self.assertGreaterEqual(report["max_chord_deviation_mm"], report["deflection_mm"])
        self.assertTrue(any("tessellated again" in note for note in report["notes"]))

    def test_facets_the_engine_cannot_outline_are_collapsed_and_accounted(self):
        # the lens in its mount, tessellated at the default deflection, has thin facets between nearly parallel faces
        result = mechanics.build([b for b in fixture("lens_in_mount.step").bodies], STEP)
        self.accepted(result)
        self.assertEqual(result.refused, {})
        report = result.parts[0].report
        moved = [n for n in report["notes"] if "cannot outline" in n]
        self.assertTrue(moved)
        self.assertGreaterEqual(report["max_chord_deviation_mm"], max(report["deflection_mm"], report["measured_deviation_mm"]))


if __name__ == "__main__":
    unittest.main()
