"""Triangle-mesh tools of the CAD importer: welding, shells, orientation, measures, rounding, the Engine's facet checks and
the FACET_SOLID model, on meshes built here (cubes, a polygonal tube, nested shells)."""

from __future__ import annotations

import math
import unittest
from unittest.mock import patch

from os_optics_kit.cad import meshes
from os_optics_kit.cad.model import Mesh
from tests.workflow_fixtures import plane, requires_engine, source

CUBE_TRIANGLES = ((0, 3, 2), (0, 2, 1), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7),
                  (2, 7, 6), (3, 0, 4), (3, 4, 7))


def cube(size=10.0, centre=(0.0, 0.0, 0.0)):
    """An axis-aligned cube, counter-clockwise seen from outside."""
    h = size / 2.0
    cx, cy, cz = centre
    corners = ((-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h), (-h, -h, h), (h, -h, h), (h, h, h), (-h, h, h))
    return Mesh(tuple((cx + x, cy + y, cz + z) for x, y, z in corners), CUBE_TRIANGLES)


def tube(n=8, inner=3.0, outer=10.0, length=5.0, start=0.0, turn=0.0):
    """A tube along x (an n-gon ring with an n-gon bore) from ``start`` to ``start + length``, facing outward."""
    def ring(x, r):
        return [(x, r * math.cos(turn + 2 * math.pi * k / n), r * math.sin(turn + 2 * math.pi * k / n)) for k in range(n)]

    vertices = ring(start, outer) + ring(start + length, outer) + ring(start, inner) + ring(start + length, inner)
    triangles = []
    for k in range(n):
        j = (k + 1) % n
        o0, o0j, o1, o1j = k, j, n + k, n + j
        i0, i0j, i1, i1j = 2 * n + k, 2 * n + j, 3 * n + k, 3 * n + j
        triangles += [(o0, o0j, o1j), (o0, o1j, o1),        # outer side
                      (i0, i1j, i0j), (i0, i1, i1j),        # bore
                      (o0, i0, i0j), (o0, i0j, o0j),        # end at start (faces -x)
                      (o1, i1j, i1), (o1, o1j, i1j)]        # end at start + length (faces +x)
    return Mesh(tuple(vertices), tuple(triangles))


def tube_volume(n, inner, outer, length):
    return n / 2.0 * math.sin(2 * math.pi / n) * (outer ** 2 - inner ** 2) * length


def reversed_mesh(mesh, which=None):
    which = range(len(mesh.triangles)) if which is None else which
    return Mesh(mesh.vertices, tuple((t[0], t[2], t[1]) if k in which else t for k, t in enumerate(mesh.triangles)))


def joined(*parts):
    vertices, triangles = [], []
    for part in parts:
        offset = len(vertices)
        vertices += part.vertices
        triangles += [tuple(i + offset for i in t) for t in part.triangles]
    return Mesh(tuple(vertices), tuple(triangles))


def soup(mesh):
    """Every triangle with its own three corners (an STL's form)."""
    corners = [mesh.vertices[i] for t in mesh.triangles for i in t]
    return corners, [(3 * k, 3 * k + 1, 3 * k + 2) for k in range(len(mesh.triangles))]


def triangle_sets(mesh):
    """Each triangle as its cyclic orientation-preserving rotation starting at its least index."""
    out = set()
    for t in mesh.triangles:
        low = t.index(min(t))
        out.add(tuple(t[low:] + t[:low]))
    return out


class WeldTests(unittest.TestCase):
    def test_exact_weld_of_a_triangle_soup(self):
        mesh = meshes.weld(*soup(cube()))
        self.assertEqual((len(mesh.vertices), len(mesh.triangles)), (8, 12))
        self.assertIsNone(meshes.problems(mesh))
        self.assertAlmostEqual(meshes.volume(mesh), 1000.0, places=9)

    def test_rounding_merges_near_vertices_that_exact_welding_keeps(self):
        corners, triangles = soup(cube())
        nudged = [(x + 1e-9 * (k % 3), y, z) for k, (x, y, z) in enumerate(corners)]
        self.assertGreater(len(meshes.weld(nudged, triangles).vertices), 8)
        rounded = meshes.weld(nudged, triangles, decimals=6)
        self.assertEqual(len(rounded.vertices), 8)
        self.assertIsNone(meshes.problems(rounded))

    def test_collapsed_and_repeated_triangles_are_dropped(self):
        mesh = cube()
        extra = Mesh(mesh.vertices + ((5.0, 5.0, 5.0),), mesh.triangles + ((6, 8, 6), (0, 3, 2), (3, 2, 0)))
        welded = meshes.weld(extra.vertices, extra.triangles)
        self.assertEqual((len(welded.vertices), len(welded.triangles)), (8, 12))
        self.assertIsNone(meshes.problems(welded))


class MeasureTests(unittest.TestCase):
    def test_tube_volume_area_box_centroid(self):
        n, inner, outer, length = 8, 3.0, 10.0, 5.0
        mesh = tube(n, inner, outer, length, start=2.0)
        self.assertIsNone(meshes.problems(mesh))
        self.assertEqual(len(meshes.shells(mesh)), 1)
        self.assertAlmostEqual(meshes.volume(mesh), tube_volume(n, inner, outer, length), places=9)
        side = 2 * math.sin(math.pi / n)
        annulus = n / 2.0 * math.sin(2 * math.pi / n) * (outer ** 2 - inner ** 2)
        self.assertAlmostEqual(meshes.area(mesh), 2 * annulus + n * side * (outer + inner) * length, places=9)
        low, high = meshes.box(mesh)
        self.assertEqual((low[0], high[0]), (2.0, 7.0))
        self.assertAlmostEqual(high[1], outer, places=12)
        for got, want in zip(meshes.centroid(mesh), (4.5, 0.0, 0.0)):
            self.assertAlmostEqual(got, want, places=9)

    def test_centroid_of_an_open_mesh_is_its_area_centroid(self):
        mesh = cube(2.0, (1.0, 2.0, 3.0))
        open_box = Mesh(mesh.vertices, mesh.triangles[:2])  # the bottom face (z = 2)
        for got, want in zip(meshes.centroid(open_box), (1.0, 2.0, 2.0)):
            self.assertAlmostEqual(got, want, places=12)

    def test_transformed_keeps_the_solid_and_its_orientation(self):
        mesh = tube()
        quarter = ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        moved = meshes.transformed(mesh, quarter, (1.0, 2.0, 3.0))
        self.assertAlmostEqual(meshes.volume(moved), meshes.volume(mesh), places=9)
        self.assertAlmostEqual(meshes.box(moved)[0][1], 2.0, places=12)  # x 0..5 turned to y 0..5, then shifted by 2
        mirror = ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        flipped = meshes.transformed(mesh, mirror, (0.0, 0.0, 0.0))
        self.assertIsNone(meshes.problems(flipped))
        self.assertAlmostEqual(meshes.volume(flipped), meshes.volume(mesh), places=9)


class OrientTests(unittest.TestCase):
    def test_inverted_cube_faces_outward(self):
        mesh, notes = meshes.orient(reversed_mesh(cube()))
        self.assertIsNone(meshes.problems(mesh))
        self.assertEqual(triangle_sets(mesh), triangle_sets(cube()))
        self.assertEqual(len(notes), 1)

    def test_inconsistent_triangles_are_reversed(self):
        broken = reversed_mesh(tube(), {0, 5, 17, 30})
        self.assertIsNotNone(meshes.problems(broken))
        mesh, notes = meshes.orient(broken)
        self.assertIsNone(meshes.problems(mesh))
        self.assertEqual(triangle_sets(mesh), triangle_sets(tube()))
        self.assertTrue(notes)

    def test_consistent_mesh_is_unchanged(self):
        mesh, notes = meshes.orient(tube())
        self.assertEqual(mesh, tube())
        self.assertEqual(notes, [])

    def test_nested_shells_follow_the_parity_rule(self):
        # a cube with a cubic cavity holding a smaller cube, every shell written facing outward
        outer, cavity, core = cube(10.0), cube(6.0), cube(2.0)
        mesh, notes = meshes.orient(joined(outer, cavity, core))
        groups = meshes.shells(mesh)
        self.assertEqual(len(groups), 3)
        volumes = [meshes._signed_volume(mesh.vertices, [mesh.triangles[k] for k in g]) for g in groups]
        self.assertAlmostEqual(volumes[0], 1000.0, places=9)
        self.assertAlmostEqual(volumes[1], -216.0, places=9)
        self.assertAlmostEqual(volumes[2], 8.0, places=9)
        self.assertAlmostEqual(meshes.volume(mesh), 1000.0 - 216.0 + 8.0, places=9)
        self.assertEqual(len(notes), 1)

    def test_separate_inverted_shells_both_face_outward(self):
        mesh, _ = meshes.orient(joined(reversed_mesh(cube()), reversed_mesh(cube(4.0, (20.0, 0.0, 0.0)))))
        self.assertEqual(len(meshes.shells(mesh)), 2)
        self.assertAlmostEqual(meshes.volume(mesh), 1064.0, places=9)
        self.assertIsNone(meshes.problems(mesh))

    def test_open_shell_keeps_its_majority_orientation(self):
        mesh = cube()
        open_box = Mesh(mesh.vertices, mesh.triangles[2:])  # no bottom face
        self.assertIsNotNone(meshes.problems(open_box))
        self.assertIsNone(meshes.problems(open_box, closed=False))
        repaired, _ = meshes.orient(reversed_mesh(open_box, {3}))
        self.assertEqual(triangle_sets(repaired), triangle_sets(open_box))


def cube_with_cap():
    """The cube with its edge 0-1 split at its midpoint on one side: the triangle across the edge stays whole, and a
    degenerate triangle (0, 1, m) closes the surface."""
    mesh = cube()
    m = len(mesh.vertices)
    midpoint = tuple((a + b) / 2.0 for a, b in zip(mesh.vertices[0], mesh.vertices[1]))
    triangles = [t for t in mesh.triangles if t != (0, 1, 5)] + [(0, m, 5), (m, 1, 5), (0, 1, m)]
    return Mesh(mesh.vertices + (midpoint,), tuple(triangles))


class DegenerateTests(unittest.TestCase):
    def test_degenerate_cap_is_split_into_its_neighbour(self):
        capped = cube_with_cap()
        self.assertTrue(meshes.degenerate(capped.vertices, capped.triangles[-1]))
        self.assertIsNotNone(meshes.problems(capped))
        mesh, removed = meshes.drop_degenerate(capped)
        self.assertEqual(removed, 1)
        self.assertEqual(len(mesh.triangles), 14)
        self.assertIsNone(meshes.problems(mesh))
        self.assertAlmostEqual(meshes.volume(mesh), 1000.0, places=9)

    def test_valid_mesh_is_unchanged(self):
        self.assertEqual(meshes.drop_degenerate(tube()), (tube(), 0))


class QuantizeTests(unittest.TestCase):
    def test_rounding_keeps_a_closed_mesh_closed(self):
        mesh = tube(16, 2.5, 7.25, 3.0, turn=0.1)
        rounded, notes = meshes.quantize(mesh, decimals=6)
        self.assertEqual(notes, [])
        self.assertIsNone(meshes.problems(rounded))
        self.assertTrue(all(round(c, 6) == c for v in rounded.vertices for c in v))
        self.assertAlmostEqual(meshes.volume(rounded), meshes.volume(mesh), delta=1e-4)

    def test_vertices_merged_by_rounding_drop_their_collapsed_triangles(self):
        mesh = cube(2.0)
        a, b, c = (mesh.vertices[i] for i in mesh.triangles[0])
        near = tuple(a[i] + 1e-8 * (b[i] - a[i]) + 1e-8 * (c[i] - a[i]) for i in range(3))
        p = len(mesh.vertices)
        i, j, k = mesh.triangles[0]
        fan = Mesh(mesh.vertices + (near,), ((i, j, p), (j, k, p), (k, i, p)) + mesh.triangles[1:])
        self.assertIsNone(meshes.problems(fan))
        rounded, notes = meshes.quantize(fan)
        self.assertEqual((len(rounded.vertices), len(rounded.triangles)), (8, 12))
        self.assertIsNone(meshes.problems(rounded))
        self.assertTrue(notes)

    def test_rounding_that_breaks_the_mesh_is_noted(self):
        # a sliver of a tetrahedron thinner than the rounding: its four corners round onto one plane
        mesh = Mesh(((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.3, 0.3, 2e-7)),
                    ((0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)))
        self.assertIsNone(meshes.problems(mesh))
        rounded, notes = meshes.quantize(mesh)
        self.assertIsNotNone(meshes.problems(rounded))
        self.assertTrue(notes)


class LimitTests(unittest.TestCase):
    def test_too_many_triangles_and_too_few_corners(self):
        too_many = Mesh(cube().vertices, cube().triangles * (meshes.MAX_TRIANGLES // 12 + 1))
        self.assertIsNotNone(meshes.problems(too_many, closed=False))
        triangle = Mesh(((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)), ((0, 1, 2),))
        self.assertIsNotNone(meshes.problems(triangle))
        self.assertIsNone(meshes.problems(triangle, closed=False))


class ModelTests(unittest.TestCase):
    def test_opaque_solid_absorbs_on_every_facet(self):
        mesh, _ = meshes.quantize(tube())
        model = meshes.facet_solid_model("MOUNT-BODY", mesh, approximation="FACETED_EXACT", source="ring.stl",
                                         medium="CAD_OPAQUE", band_nm=(100, 100000), display_name="Ring")
        body = model["model"]
        self.assertEqual(model["model_id"], "MOUNT-BODY")
        self.assertEqual(body["model_kind"], "FACET_SOLID")
        self.assertNotIn("max_chord_deviation_mm", body)
        self.assertEqual(body["facet_groups"], [{"triangles": list(range(len(mesh.triangles))), "traced": "ABSORBED"}])
        self.assertTrue(all(len(c.partition(".")[2]) == 6 for v in body["vertices_mm"] for c in v))
        written = [tuple(float(c) for c in v) for v in body["vertices_mm"]]
        self.assertEqual(written, list(mesh.vertices))
        self.assertEqual((body["valid_band_nm"]["min_nm"], body["valid_band_nm"]["max_nm"]), ("100", "100000"))

    def test_transmitting_solid_with_a_reflecting_face(self):
        mesh = cube()
        model = meshes.facet_solid_model("PRISM", mesh, approximation="TESSELLATED_FROM_CAD", max_chord_deviation_mm=1e-5,
                                         source="prism", medium="N-BK7", traced="TRANSMITTED", reflected=[3, 2],
                                         band_nm=(400.0, 700.5))
        body = model["model"]
        self.assertEqual(body["facet_groups"], [{"triangles": [2, 3], "traced": "REFLECTED"}])
        self.assertEqual(body["max_chord_deviation_mm"], "0.00001")
        self.assertEqual(body["valid_band_nm"]["max_nm"], "700.5")
        plain = meshes.facet_solid_model("GLASS", mesh, approximation="FACETED_EXACT", source="block", medium="N-BK7",
                                         traced="TRANSMITTED", band_nm=(400, 700))
        self.assertNotIn("facet_groups", plain["model"])

    def test_unrounded_mesh_and_contradictory_arguments_are_refused(self):
        with self.assertRaises(ValueError):
            meshes.facet_solid_model("M", tube(turn=0.1), approximation="FACETED_EXACT", source="s", medium="CAD_OPAQUE",
                                     band_nm=(100, 100000))
        with self.assertRaises(ValueError):
            meshes.facet_solid_model("M", cube(), approximation="FACETED_EXACT", source="s", medium="CAD_OPAQUE",
                                     reflected=[0], band_nm=(100, 100000))

    def test_patch_count_without_the_engine_is_none(self):
        meshes._patches.cache_clear()
        try:
            with patch.object(meshes, "_facet_api", return_value=None):
                self.assertIsNone(meshes.patch_count(cube()))
        finally:
            meshes._patches.cache_clear()


# ------------------------------------------------------------------------------------------------ with the Engine


def project(mesh, *, source_yz=(0.0, 0.0), waist_mm=0.2):
    """A vacuum Project: a beam along +x from x = -100 mm (offset to ``source_yz``), the mesh as an opaque part at the
    origin, an observation plane at x = 50 mm."""
    beam = source(waist_radius_mm=waist_mm)
    beam["nominal_pose"]["position_mm"] = [-100.0, *source_yz]
    model = meshes.facet_solid_model("MOUNT-BODY", mesh, approximation="FACETED_EXACT", source="generated ring",
                                     medium="CAD_OPAQUE", band_nm=(100, 100000), display_name="Ring")
    return {"schema": "opensci.project", "project_schema_version": "2.0", "environment": {"pressure_pa": "0"},
            "components": [beam, {"instance_id": "MOUNT", "optical_role": "other_optical",
                                  "custom_part": {"custom_part_key": "ring", "description": "Opaque ring from CAD."},
                                  "optical_model_id": "MOUNT-BODY",
                                  "nominal_pose": {"position_mm": [0.0, 0.0, 0.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]}}],
            "observations": [plane("after", 50.0, radius_mm=25.0)], "targets": [], "optical_models": [model],
            "model_materials": [meshes.opaque_material()]}


def incircle(points):
    """Centre and radius of the circle inscribed in a triangle."""
    a, b, c = points
    la, lb, lc = math.dist(b, c), math.dist(c, a), math.dist(a, b)
    s = (la + lb + lc) / 2.0
    radius = math.sqrt((s - la) * (s - lb) * (s - lc) / s)
    return tuple((la * a[i] + lb * b[i] + lc * c[i]) / (la + lb + lc) for i in range(3)), radius


MIRROR_X = ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def cube_with_sliver():
    """The cube with its top face (z = 5) a fan around a point 1 um inside its edge x = 5, nearer the corner 5: the
    triangle along that edge is a sliver."""
    mesh = cube()
    top = [t for t in mesh.triangles if all(mesh.vertices[i][2] == 5.0 for i in t)]
    m = len(mesh.vertices)
    fan = ((4, 5, m), (5, 6, m), (6, 7, m), (7, 4, m))
    return Mesh(mesh.vertices + ((4.999, -1.0, 5.0),), tuple(t for t in mesh.triangles if t not in top) + fan)


class SolidsMeetingTests(unittest.TestCase):
    def test_weld_drops_a_face_written_by_both_solids_that_share_it(self):
        mesh = meshes.weld(*soup(joined(cube(), meshes.transformed(cube(), MIRROR_X, (10.0, 0.0, 0.0)))))
        self.assertEqual((len(mesh.triangles), len(meshes.shells(mesh))), (20, 1))
        self.assertIsNone(meshes.problems(mesh))
        self.assertAlmostEqual(meshes.volume(mesh), 2000.0, places=9)

    def test_unpinch_gives_solids_meeting_along_an_edge_or_at_a_corner_their_own_vertices(self):
        for other, copies in ((cube(10.0, (10.0, 10.0, 0.0)), 2), (cube(10.0, (10.0, 10.0, 10.0)), 1)):
            mesh = meshes.weld(*soup(joined(cube(), other)))
            self.assertEqual(len(mesh.vertices), 16 - copies)
            apart, added = meshes.unpinch(mesh)
            self.assertEqual((added, len(apart.vertices), len(meshes.shells(apart))), (copies, 16, 2))
            self.assertIsNone(meshes.problems(apart))
        self.assertEqual(meshes.unpinch(cube()), (cube(), 0))

    def test_solids_hold_their_cavities(self):
        hollow, _ = meshes.orient(joined(cube(20.0), cube(10.0)))
        nested, _ = meshes.orient(joined(cube(20.0), cube(10.0), cube(4.0)))
        apart = joined(cube(), cube(4.0, (20.0, 0.0, 0.0)))
        self.assertEqual(meshes.solids(hollow), [list(range(24))])
        self.assertEqual(meshes.solids(nested), [list(range(24)), list(range(24, 36))])
        self.assertEqual(meshes.solids(apart), [list(range(12)), list(range(12, 24))])
        inner = meshes.subset(nested, range(24, 36))
        self.assertEqual((len(inner.vertices), len(inner.triangles)), (8, 12))
        self.assertAlmostEqual(meshes.volume(inner), 64.0, places=9)


@requires_engine
class ContactTests(unittest.TestCase):
    def test_contact_finds_the_triangles_along_a_shared_edge_or_face_and_none_apart(self):
        along_edge = meshes.contact(cube(), cube(10.0, (10.0, 10.0, 0.0)))
        self.assertTrue(along_edge[0] and along_edge[1])
        on_face = meshes.contact(cube(), cube(10.0, (10.0, 0.0, 0.0)))
        self.assertTrue(on_face[0] and on_face[1])
        self.assertEqual(meshes.contact(cube(), cube(10.0, (10.01, 0.0, 0.0))), (set(), set()))

    def test_shared_depth_is_how_far_the_solids_reach_into_each_other(self):
        cases = ((cube(10.0, (10.0, 0.0, 0.0)), 0.0), (cube(10.0, (8.0, 0.0, 0.0)), 2.0), (cube(10.0, (9.995, 3.0, 2.0)), 0.005))
        for other, depth in cases:
            self.assertAlmostEqual(meshes.shared_depth(cube(), other, meshes.contact(cube(), other)), depth, places=9)
        self.assertEqual(meshes.shared_depth(cube(), cube(4.0), (set(), set())), math.inf)
        self.assertEqual(meshes.shared_depth(cube(), cube(4.0, (20.0, 0.0, 0.0)), (set(), set())), 0.0)
        self.assertLessEqual(meshes.shared_depth(cube(), cube(10.0, (8.0, 0.0, 0.0)),
                                                 meshes.contact(cube(), cube(10.0, (8.0, 0.0, 0.0))), beyond=0.5), 2.0)


class SliverTests(unittest.TestCase):
    def test_collapse_removes_a_sliver_and_keeps_the_solid(self):
        mesh = cube_with_sliver()
        sliver = mesh.triangles.index((5, 6, 8))
        collapsed, (gone, kept) = meshes.collapse(mesh, sliver)
        self.assertEqual((gone, kept), (8, 5))
        self.assertEqual((len(collapsed.vertices), len(collapsed.triangles)), (8, 12))
        self.assertIsNone(meshes.problems(collapsed))
        self.assertAlmostEqual(meshes.volume(collapsed), 1000.0, places=9)

    def test_traceable_collapses_the_facets_the_engine_cannot_outline_and_states_how_far_the_surface_moved(self):
        mesh = cube_with_sliver()
        sliver = mesh.triangles.index((5, 6, 8))
        outlines = [ValueError(f"facet {sliver} has no simple outline"), None]
        with patch.object(meshes, "solid_problem", side_effect=outlines):
            repaired, moved, problem = meshes.traceable(mesh)
        self.assertEqual((len(repaired.triangles), problem), (12, None))
        self.assertAlmostEqual(moved, math.dist((4.999, -1.0, 5.0), (5.0, -5.0, 5.0)), places=12)
        with patch.object(meshes, "solid_problem", return_value=None):
            self.assertEqual(meshes.traceable(cube()), (cube(), 0.0, None))
        with patch.object(meshes, "solid_problem", side_effect=ValueError("facet 0 has no simple outline")):
            self.assertRaises(ValueError, meshes.traceable, cube(), 3)


@requires_engine
class EngineTests(unittest.TestCase):
    def test_limits_and_mesh_problem_mirror_the_engine(self):
        from os_optics._vendor.shared_contracts.common import meshes as engine

        self.assertEqual((meshes.MAX_VERTICES, meshes.MAX_TRIANGLES), (engine.MAX_MESH_VERTICES, engine.MAX_MESH_TRIANGLES))
        self.assertEqual(meshes.DEGENERATE_AREA_FRACTION, engine.DEGENERATE_AREA_FRACTION)
        cases = [cube(), reversed_mesh(cube()), reversed_mesh(tube(), {4}), Mesh(cube().vertices, cube().triangles[2:]),
                 cube_with_cap(), Mesh(cube().vertices, cube().triangles + ((0, 0, 1),)),
                 Mesh(cube().vertices, cube().triangles + ((0, 1, 9),)), joined(cube(), cube(4.0, (20.0, 0.0, 0.0)))]
        for mesh in cases:
            for closed in (True, False):
                self.assertEqual(meshes._mesh_problem(mesh.vertices, mesh.triangles, closed),
                                 engine.mesh_problem(mesh.vertices, mesh.triangles, closed))

    def test_patch_count(self):
        self.assertEqual(meshes.patch_count(cube()), 6)
        from os_optics_kit.cad import assemble

        # 8 outer and 8 bore faces; each annular end face one holed patch (an Engine with facet bodies), else traced
        # triangle by triangle (16 each)
        self.assertEqual(meshes.patch_count(tube()), 18 if assemble.facet_bodies_checked() else 48)
        groups = [1] * 2 + [0] * 10
        self.assertEqual(meshes.patch_count(cube(), groups), 6)

    def test_solid_problem(self):
        hollow, _ = meshes.orient(joined(cube(10.0), cube(4.0)))
        self.assertIsNone(meshes.problems(hollow))
        self.assertIsNone(meshes.solid_problem(hollow))
        unoriented_cavity = joined(cube(10.0), cube(4.0))
        self.assertIsNone(meshes.problems(unoriented_cavity))
        self.assertIsNotNone(meshes.solid_problem(unoriented_cavity))
        overlapping = joined(cube(10.0), cube(10.0, (5.0, 0.0, 0.0)))
        self.assertIsNone(meshes.problems(overlapping))
        self.assertIsNotNone(meshes.solid_problem(overlapping))

    def test_opaque_ring_absorbs_the_beam_on_its_face_and_passes_it_through_its_bore(self):
        from os_optics.local import json_api, run_optical_project

        mesh, _ = meshes.quantize(tube(n=8, inner=3.0, outer=10.0, length=5.0, turn=math.pi / 8))
        check = json_api.check_project(project(mesh))
        self.assertTrue(check["ok"], check)
        self.assertIsNone(meshes.solid_problem(mesh))
        face = [t for t in mesh.triangles if all(mesh.vertices[i][0] == 0.0 for i in t)]  # the end the beam meets
        centre, radius = max((incircle([mesh.vertices[i] for i in t]) for t in face), key=lambda c: c[1])
        self.assertGreater(radius, 5 * 0.2)
        hit = run_optical_project(project(mesh, source_yz=(centre[1], centre[2]))).result.paths
        self.assertEqual([p.termination for p in hit], ["ABSORBED"])
        self.assertTrue(hit[0].termination_surface_id.startswith("MOUNT/facets.t"))
        through = run_optical_project(project(mesh)).result.paths
        self.assertEqual([p.termination for p in through], ["ESCAPED"])
        self.assertFalse(any("MOUNT" in step for step in through[0].lineage))


if __name__ == "__main__":
    unittest.main()
