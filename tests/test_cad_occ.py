"""The STEP and IGES backend (``os_optics_kit.cad.occ``) on the generated fixtures in ``tests/data/cad``.

The fixtures are written by ``scripts/cad_fixtures.py``; ``fixtures.json`` beside them states their exact geometry,
which these tests take as the truth. The tests need Open CASCADE (``OCP``); without it they are skipped, unless
``OS_OPTICS_KIT_REQUIRE_CAD=1`` makes its absence a failure.
"""

from __future__ import annotations

from functools import lru_cache
from importlib.util import find_spec
import json
import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from os_optics_kit import workflow_common as wc
from os_optics_kit.cad import meshes, occ, optics
from tests.workflow_fixtures import TempDir

DATA = Path(__file__).resolve().parent / "data" / "cad"
TRUTH = json.loads((DATA / "fixtures.json").read_text(encoding="utf-8"))["files"]
HAS_OCP = find_spec("OCP") is not None
requires_ocp = unittest.skipUnless(HAS_OCP or os.environ.get("OS_OPTICS_KIT_REQUIRE_CAD") == "1",
                                   'Open CASCADE (OCP) is not installed: python -m pip install cadquery-ocp-novtk')


@lru_cache(maxsize=None)
def load(name, unit=None):
    return occ.load(DATA / name, unit=unit)


def body(name, body_name):
    return next(b for b in load(name).bodies if b.name == body_name)


def truth(name, body_name):
    return next(b for b in TRUTH[name]["bodies"] if b["name"] == body_name)


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def mul(a, s):
    return tuple(x * s for x in a)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def perpendicular(axis):
    """A unit vector perpendicular to a unit axis."""
    other = (1.0, 0.0, 0.0) if abs(axis[0]) < 0.9 else (0.0, 1.0, 0.0)
    v = sub(other, mul(axis, dot(other, axis)))
    return mul(v, 1.0 / math.sqrt(dot(v, v)))


def sag(radius, r):
    return radius - math.copysign(math.sqrt(radius * radius - r * r), radius)


def lens_volume(r1, r2, ct, diameter):
    """Volume of a rotational lens of spherical (or plane: ``None``) surfaces without chamfers."""
    a = diameter / 2

    def under(radius):  # integral of 2 pi r sag(r) dr over 0..a
        if radius is None:
            return 0.0
        return math.pi * radius * a * a - math.copysign(2 * math.pi / 3, radius) * (
            abs(radius) ** 3 - (radius * radius - a * a) ** 1.5)

    return math.pi * a * a * ct + under(r2) - under(r1)


def assert_close_vec(test, a, b, tol, msg=None):
    test.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), tol, msg or f"{a} != {b}")


@requires_ocp
class Units(unittest.TestCase):
    def test_the_same_ring_in_millimetres_centimetres_and_inches_reads_the_same(self):
        expected = truth("ring_mount.step", "RING_MOUNT")
        volumes = []
        for name, unit, scale in (("ring_mount.step", "mm", 1.0), ("ring_mount_cm.step", "cm", 10.0),
                                  ("ring_mount_inch.step", "in", 25.4)):
            document = load(name)
            self.assertEqual((document.format, document.file_unit, document.unit_assumed), ("STEP", unit, False))
            self.assertEqual(document.scale_to_mm, scale)
            (ring,) = document.bodies
            for got, want in zip(ring.box, expected["box_mm"]):
                assert_close_vec(self, got, want, 1e-6, name)
            radii = sorted({round(f.surface.radius, 9) for f in ring.faces if f.surface.kind == "cylinder"})
            self.assertEqual(radii, sorted(expected["cylinders"]))
            volumes.append(ring.volume_mm3)
        self.assertLess(max(volumes) - min(volumes), 1e-9 * volumes[0])

    def test_iges_inches_are_converted(self):
        document = load("tube_inch.igs")
        expected = truth("tube_inch.igs", "TUBE")
        self.assertEqual((document.format, document.file_unit, document.scale_to_mm), ("IGES", "in", 25.4))
        (tube,) = document.bodies
        self.assertAlmostEqual(tube.volume_mm3, expected["volume_mm3"], delta=1e-6 * expected["volume_mm3"])
        for got, want in zip(tube.box, expected["box_mm"]):
            assert_close_vec(self, got, want, 1e-6)

    def test_a_stated_unit_replaces_the_files_own(self):
        document = load("ring_mount_cm.step", "mm")
        self.assertEqual((document.file_unit, document.scale_to_mm), ("mm", 1.0))
        self.assertEqual([w["code"] for w in document.warnings], ["UNIT_OVERRIDDEN"])
        self.assertEqual(document.warnings[0]["file_unit"], "cm")
        for got, want in zip(document.bodies[0].box, truth("ring_mount_cm.step", "RING_MOUNT")["box_mm"]):
            assert_close_vec(self, got, mul(want, 0.1), 1e-6)
        stated = load("ring_mount.step", "in")
        self.assertEqual(stated.scale_to_mm, 25.4)
        assert_close_vec(self, stated.bodies[0].box[1], mul(truth("ring_mount.step", "RING_MOUNT")["box_mm"][1], 25.4),
                         1e-6)

    def test_an_unknown_unit_is_refused(self):
        with self.assertRaises(wc.WorkflowError) as caught:
            occ.load(DATA / "ring_mount.step", unit="furlong")
        self.assertEqual(caught.exception.code, "UNIT_UNKNOWN")


@requires_ocp
class Assemblies(unittest.TestCase):
    def check_lenses(self, name):
        for expected in TRUTH[name]["bodies"]:
            got = body(name, expected["name"])
            self.assertEqual(list(got.path), expected["path"])
            spheres = [f.surface for f in got.faces if f.surface.kind == "sphere"]
            for surface in expected.get("surfaces", ()):
                match = [s for s in spheres if abs(s.radius - abs(surface["radius_mm"])) < 1e-9
                         and max(abs(a - b) for a, b in zip(s.origin, surface["centre"])) < 1e-9]
                self.assertEqual(len(match), 1, f"{name} {expected['name']} {surface}")

    def test_components_carry_their_placements_and_names(self):
        self.check_lenses("cemented_doublet.step")
        crown, flint = load("cemented_doublet.step").bodies
        self.assertEqual((crown.name, flint.name), ("CROWN", "FLINT"))
        # the cemented faces: the crown's back sphere and the flint's front sphere are one surface
        shared = [(a.face_id, b.face_id) for a in crown.faces for b in flint.faces
                  if a.surface.kind == b.surface.kind == "sphere" and abs(a.surface.radius - b.surface.radius) < 1e-9
                  and max(abs(x - y) for x, y in zip(a.surface.origin, b.surface.origin)) < 1e-9]
        self.assertEqual(len(shared), 1)

    def test_nested_assemblies_compose_placements(self):
        self.check_lenses("lens_in_mount.step")
        expected = truth("lens_in_mount.step", "RING_MOUNT")
        mount = body("lens_in_mount.step", "RING_MOUNT")
        fronts = [f for f in mount.faces if f.surface.kind == "plane"
                  and abs(dot(sub(f.sample_point, expected["front_centre"]), expected["axis"])) < 1e-9]
        self.assertEqual(len(fronts), 1)
        assert_close_vec(self, fronts[0].sample_normal, mul(expected["axis"], -1.0), 1e-12)
        lens = body("lens_in_mount.step", "BICONVEX")
        vertex = truth("lens_in_mount.step", "BICONVEX")["surfaces"][0]["vertex"]
        gap = dot(sub(vertex, expected["front_centre"]), expected["axis"])
        self.assertAlmostEqual(gap, truth("lens_in_mount.step", "BICONVEX")["seat_z"], places=9)
        self.assertGreater(lens.volume_mm3, 0)

    def test_header_and_material_hint(self):
        document = load("biconvex.step")
        self.assertEqual(document.header["name"], "biconvex.step")
        self.assertIn("214", document.header["schema"])
        self.assertIn(f"file_material={TRUTH['biconvex.step']['file_material']}", document.bodies[0].notes)
        self.assertEqual(load("tube_inch.igs").header["name"], "tube_inch.igs")
        self.assertFalse(any(n.startswith("file_material=") for n in load("ring_mount.step").bodies[0].notes))


@requires_ocp
class Faces(unittest.TestCase):
    def test_analytic_faces_of_a_chamfered_lens(self):
        lens = body("biconvex.step", "BICONVEX")
        expected = truth("biconvex.step", "BICONVEX")
        kinds = sorted(f.surface.kind for f in lens.faces)
        self.assertEqual(kinds, ["cone", "cone", "cylinder", "sphere", "sphere"])
        for face in lens.faces:
            self.assertEqual((face.surface.basis, face.surface.deviation_mm), ("ANALYTIC", 0.0))
            if face.surface.kind == "cone":
                self.assertAlmostEqual(math.degrees(face.surface.semi_angle), 45.0, places=9)
                # the axis runs from the apex toward the face
                self.assertGreater(dot(sub(face.sample_point, face.surface.origin), face.surface.axis), 0)
            if face.surface.kind == "cylinder":
                self.assertAlmostEqual(face.surface.radius, expected["diameter"] / 2, places=12)
        front = next(f for f in lens.faces if f.surface.kind == "sphere" and f.surface.origin[2] > 0)
        self.assertEqual(front.neighbours, ("F2",))
        self.assertEqual(front.loops, 1)
        rim = max(math.hypot(p[0], p[1]) for p in front.boundary)
        self.assertAlmostEqual(rim, expected["diameter"] / 2 - expected["chamfer"], delta=1e-4)

    def test_axicon_cone_apex_on_the_axis(self):
        cone = next(f.surface for f in body("axicon.step", "AXICON").faces if f.surface.kind == "cone")
        expected = truth("axicon.step", "AXICON")["surfaces"][1]
        assert_close_vec(self, cone.origin, expected["apex"], 1e-9)
        self.assertAlmostEqual(math.degrees(cone.semi_angle), expected["semi_angle_deg"], places=9)
        assert_close_vec(self, cone.axis, (0.0, 0.0, -1.0), 1e-12)

    def test_b_spline_faces_are_recognized_with_their_deviation(self):
        lens = body("plano_convex_bspline.step", "PLANO_CONVEX_BSPLINE")
        expected = truth("plano_convex_bspline.step", "PLANO_CONVEX_BSPLINE")["surfaces"][0]
        by_kind = {f.surface.kind: f.surface for f in lens.faces}
        self.assertEqual(sorted(by_kind), ["cylinder", "plane", "sphere"])
        for surface in by_kind.values():
            self.assertEqual((surface.basis, surface.source_type), ("RECOGNIZED", "B_SPLINE"))
            self.assertLess(surface.deviation_mm, 1e-7)
        self.assertAlmostEqual(by_kind["sphere"].radius, expected["radius_mm"], delta=1e-7)
        assert_close_vec(self, by_kind["sphere"].origin, expected["centre"], 1e-7)

    def test_an_asphere_is_not_taken_for_a_sphere(self):
        faces = body("even_asphere.step", "EVEN_ASPHERE").faces
        other = [f for f in faces if f.surface.kind == "other"]
        self.assertEqual(len(other), 1)
        self.assertEqual((other[0].surface.basis, other[0].surface.source_type), ("NONE", "B_SPLINE"))

    def test_a_b_spline_cylinder_that_runs_past_its_face_is_recognized_over_the_face(self):
        from OCP.ShapeAnalysis import ShapeAnalysis_CanonicalRecognition
        from OCP.TopoDS import TopoDS
        from OCP.gp import gp_Cylinder

        lens = body("cylindrical_bspline.step", "CYLINDRICAL_BSPLINE")
        expected = truth("cylindrical_bspline.step", "CYLINDRICAL_BSPLINE")["surfaces"][0]
        face = next(f for f in lens.faces if f.surface.source_type == "B_SPLINE")
        # Open CASCADE's canonical recognition alone misses it (the spline leaves the circle past the face)
        index = int(face.face_id[1:])
        handle = TopoDS.Face(occ._face_map(lens.handle).FindKey(index))
        self.assertFalse(ShapeAnalysis_CanonicalRecognition(handle).IsCylinder(occ.RECOGNITION_TOLERANCES_MM[-1],
                                                                               gp_Cylinder()))
        surface = face.surface
        self.assertEqual((surface.kind, surface.basis), ("cylinder", "RECOGNIZED"))
        self.assertGreater(surface.deviation_mm, 0.0)  # the measured gap, not zero
        self.assertLess(surface.deviation_mm, 1e-5)
        self.assertAlmostEqual(surface.radius, expected["radius_mm"], delta=occ.RECOGNITION_TOLERANCES_MM[-1])
        self.assertAlmostEqual(abs(dot(surface.axis, expected["cylinder_axis"])), 1.0, places=9)
        off = sub(surface.origin, expected["axis_point"])
        self.assertLess(math.hypot(off[1], off[2]), occ.RECOGNITION_TOLERANCES_MM[-1])
        candidate = optics.recognize(lens, occ.OccGeometry())
        self.assertEqual((candidate.kind, candidate.surfaces[0].profile), ("CYLINDRICAL_LENS", "cylinder"))

    def test_a_spline_pole_gets_the_outward_normal(self):
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.BRepTools import BRepTools
        from OCP.TopoDS import TopoDS

        lens = body("asphere_from_rim.step", "ASPHERE_FROM_RIM")
        face = next(f for f in lens.faces if f.surface.kind == "other")
        handle = TopoDS.Face(occ._face_map(lens.handle).FindKey(int(face.face_id[1:])))
        adaptor = BRepAdaptor_Surface(handle)
        u0, u1, v0, v1 = BRepTools.UVBounds_s(handle)
        poles = [(u, v) for u in (u0, (u0 + u1) / 2, u1) for v in (v0, v1)
                 if max(map(abs, occ._xyz(adaptor.Value(u, v)))) < 1e-9]
        self.assertEqual(len(poles), 3)  # the vertex is the end of every meridian
        for u, v in poles:  # Open CASCADE's own normal points sideways there
            assert_close_vec(self, occ._normal(handle, adaptor, u, v), (0.0, 0.0, -1.0), 1e-6)
        hits = occ.OccGeometry().pierce(lens, (0.0, 0.0, -1.0), (0.0, 0.0, 1.0))
        thickness = truth("asphere_from_rim.step", "ASPHERE_FROM_RIM")["center_thickness"]
        self.assertEqual([round(h.t, 9) for h in hits], [1.0, 1.0 + thickness])
        assert_close_vec(self, hits[0].normal, (0.0, 0.0, -1.0), 1e-6)
        candidate = optics.recognize(lens, occ.OccGeometry())  # was "does not enter and leave" with the sideways normal
        self.assertEqual((candidate.kind, [x.profile for x in candidate.surfaces]), ("LENS", ["fit", "plane"]))

    def test_a_torus_of_negligible_major_radius_is_the_sphere_about_its_centre(self):
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
        from OCP.Geom import Geom_ToroidalSurface
        from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt

        frame = gp_Ax3(gp_Pnt(1.0, 2.0, 3.0), gp_Dir(0.0, 0.0, 1.0))
        for major, kind in ((5e-5, "sphere"), (1e-3, "torus")):
            face = BRepBuilderAPI_MakeFace(Geom_ToroidalSurface(frame, major, 20.0), 0.0, 2 * math.pi, -1.4, -1.0,
                                           1e-7).Face()
            surface = occ._faces(face)[0].surface
            self.assertEqual((surface.kind, surface.source_type), (kind, "TORUS"))
            if kind == "sphere":
                self.assertEqual(surface.basis, "RECOGNIZED")
                self.assertEqual((surface.radius, surface.deviation_mm), (20.0, major))
                assert_close_vec(self, surface.origin, (1.0, 2.0, 3.0), 1e-12)

    def test_normals_point_out_of_the_solid(self):
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
        from OCP.gp import gp_Pnt

        for name in ("biconvex.step", "ring_mount.step", "cylindrical_round.step", "right_angle_prism.step",
                     "plano_convex_bspline.step", "lens_in_mount.step", "meniscus_faces.igs"):
            for solid in load(name).bodies:
                for face in solid.faces:
                    for step, state in ((1e-3, TopAbs_OUT), (-1e-3, TopAbs_IN)):
                        point = add(face.sample_point, mul(face.sample_normal, step))
                        classifier = BRepClass3d_SolidClassifier(solid.handle, gp_Pnt(*point), 1e-9)
                        self.assertEqual(classifier.State(), state, f"{name} {solid.body_id} {face.face_id}")


@requires_ocp
class Bodies(unittest.TestCase):
    def test_closed_shells_become_solids(self):
        for expected in TRUTH["closed_shells.step"]["bodies"]:
            got = body("closed_shells.step", expected["name"])
            self.assertEqual(got.kind, "CLOSED_SHELL")
            self.assertAlmostEqual(got.volume_mm3, expected["volume_mm3"], delta=1e-9 * expected["volume_mm3"])
            for a, b in zip(got.box, expected["box_mm"]):
                assert_close_vec(self, a, b, 1e-6)

    def test_an_open_shell_stays_open(self):
        (shell,) = load("open_shell.step").bodies
        self.assertEqual((shell.kind, len(shell.faces), shell.volume_mm3), ("OPEN_SHELL", 5, 0.0))
        self.assertTrue(any("open: 4 edges" in note for note in shell.notes))
        with self.assertRaises(wc.WorkflowError) as caught:
            occ.tessellate([shell], deflection_mm=0.1)
        self.assertEqual(caught.exception.code, "CAD_BODY_NOT_SOLID")

    def test_iges_faces_are_sewn_and_iges_solids_read_as_solids(self):
        cases = (("meniscus_faces.igs", "MENISCUS", (30.0, 60.0, 4.0, 20.0)),
                 ("plano_concave_brep.igs", "PLANO_CONCAVE", (-40.0, None, 2.0, 20.0)))
        for name, part, (r1, r2, ct, diameter) in cases:
            (lens,) = load(name).bodies
            self.assertEqual((lens.name, lens.kind), (part, truth(name, part)["kind"]))
            expected = lens_volume(r1, r2, ct, diameter)
            self.assertAlmostEqual(lens.volume_mm3, expected, delta=1e-7 * expected, msg=name)
        sewn = load("meniscus_faces.igs").bodies[0]
        self.assertTrue(any(note.startswith("sewn from 3 faces") for note in sewn.notes))
        self.assertEqual(sorted(f.surface.kind for f in sewn.faces), ["cylinder", "sphere", "sphere"])

    def test_volumes_of_lenses(self):
        for name, part, (r1, r2, ct, diameter) in (
                ("cemented_doublet.step", "CROWN", (40.0, -30.0, 6.0, 25.4)),
                ("cemented_doublet.step", "FLINT", (-30.0, -120.0, 2.5, 25.4))):
            expected = lens_volume(r1, r2, ct, diameter)
            self.assertAlmostEqual(body(name, part).volume_mm3, expected, delta=1e-9 * expected)


@requires_ocp
class Queries(unittest.TestCase):
    geometry = occ.OccGeometry()

    def test_pierce_lenses_against_their_spheres(self):
        for name in ("biconvex.step", "plano_convex_bspline.step", "cemented_doublet.step", "lens_in_mount.step",
                     "meniscus_faces.igs", "plano_concave_brep.igs"):
            for expected in TRUTH[name]["bodies"]:
                if "surfaces" not in expected:
                    continue
                axis = expected["axis"]
                first, last = expected["surfaces"][0], expected["surfaces"][-1]
                for height in (0.0, 3.0):
                    origin = add(sub(first["vertex"], mul(axis, 100.0)), mul(perpendicular(axis), height))
                    hits = self.geometry.pierce(body(name, expected["name"]), origin, axis)
                    self.assertEqual(len(hits), 2, f"{name} {expected['name']}")
                    for hit, surface, side in ((hits[0], first, 1.0), (hits[-1], last, -1.0)):
                        assert_close_vec(self, hit.point, add(origin, mul(axis, hit.t)), 1e-9)
                        if surface["kind"] == "sphere":
                            radial = sub(hit.point, surface["centre"])
                            self.assertAlmostEqual(math.sqrt(dot(radial, radial)), abs(surface["radius_mm"]), places=7)
                            outward = mul(radial, side / surface["radius_mm"])
                        else:
                            self.assertAlmostEqual(dot(sub(hit.point, surface["vertex"]), surface["normal"]), 0,
                                                   places=9)
                            outward = surface["normal"]
                        assert_close_vec(self, hit.normal, outward, 1e-6, f"{name} {surface}")
                    if height == 0.0:
                        self.assertAlmostEqual(hits[-1].t - hits[0].t, expected["center_thickness"], places=9)

    def test_pierce_a_mount_through_its_hole(self):
        ring = body("ring_mount.step", "RING_MOUNT")
        g = truth("ring_mount.step", "RING_MOUNT")
        self.assertEqual(self.geometry.pierce(ring, (0.0, 0.0, -5.0), (0.0, 0.0, 1.0)), [])
        wall = self.geometry.pierce(ring, (0.0, 16.0, -5.0), (0.0, 0.0, 1.0))
        self.assertEqual([round(h.t, 9) for h in wall], [5.0, 15.0])
        assert_close_vec(self, wall[0].normal, (0.0, 0.0, -1.0), 1e-12)
        through = self.geometry.pierce(ring, (16.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        # the line crosses the radial hole's axis: in and out at the hole's height -/+ its radius
        crossings = [0.0, g["hole_z"] - g["hole_radius"], g["hole_z"] + g["hole_radius"], g["length"]]
        self.assertEqual([round(h.t, 9) for h in through], crossings)
        self.assertEqual(len({h.face_id for h in through}), 3)  # front, hole (twice), back

    def test_meridian_follows_the_asphere(self):
        lens = body("even_asphere.step", "EVEN_ASPHERE")
        a = truth("even_asphere.step", "EVEN_ASPHERE")["surfaces"][0]
        face = next(f.face_id for f in lens.faces if f.surface.kind == "other")
        c = 1 / a["radius_mm"]

        def exact(r):
            return (c * r * r / (1 + math.sqrt(1 - (1 + a["conic"]) * c * c * r * r)) + a["a4"] * r ** 4
                    + a["a6"] * r ** 6)

        radii = [0.5 * k for k in range(20)] + [9.99]
        for toward in ((1.0, 0.0, 0.0), (0.6, 0.8, 0.0)):
            heights = self.geometry.meridian(lens, face, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), toward, radii)
            self.assertLess(max(abs(z - exact(r)) for z, r in zip(heights, radii)), 1e-6)
        self.assertEqual(self.geometry.meridian(lens, face, (0, 0, 0), (0, 0, 1), (1, 0, 0), [10.5]), [None])
        with self.assertRaises(KeyError):
            self.geometry.meridian(lens, "F99", (0, 0, 0), (0, 0, 1), (1, 0, 0), [1.0])

    def test_meridian_of_a_placed_sphere(self):
        expected = truth("cemented_doublet.step", "CROWN")
        crown = body("cemented_doublet.step", "CROWN")
        front = expected["surfaces"][0]
        face = next(f.face_id for f in crown.faces if f.surface.kind == "sphere"
                    and abs(f.surface.radius - front["radius_mm"]) < 1e-9)
        radii = [0.0, 4.0, 8.0, 12.0]
        heights = self.geometry.meridian(crown, face, front["vertex"], expected["axis"],
                                         perpendicular(expected["axis"]), radii)
        for z, r in zip(heights, radii):
            self.assertAlmostEqual(z, sag(front["radius_mm"], r), places=9)


@requires_ocp
class Tessellation(unittest.TestCase):
    def check(self, bodies, deflection, **options):
        tessellation = occ.tessellate(bodies, deflection_mm=deflection, **options)
        mesh = tessellation.mesh
        self.assertIsNone(meshes.problems(mesh))
        self.assertLessEqual(tessellation.measured_deviation_mm, 1.05 * deflection)
        self.assertGreater(tessellation.measured_deviation_mm, 0.0)
        self.assertEqual(tessellation.bodies, tuple(b.body_id for b in bodies))
        solid = sum(b.volume_mm3 for b in bodies)
        # chords cut inside convex faces and outside concave ones: the volume moves by at most area x deflection
        self.assertLess(abs(meshes.volume(mesh) - solid), sum(b.area_mm2 for b in bodies) * deflection)
        low = tuple(min(b.box[0][i] for b in bodies) for i in range(3))
        high = tuple(max(b.box[1][i] for b in bodies) for i in range(3))
        # the corners lie on the faces: the mesh's box is the bodies' box, less at most the deflection
        for got, want, inward in zip(meshes.box(mesh), (low, high), (1.0, -1.0)):
            for g, w in zip(got, want):
                self.assertLessEqual(inward * (w - g), 1e-6)
                self.assertLessEqual(inward * (g - w), deflection)
        return tessellation

    def test_a_mount_meshes_closed_within_its_deflection(self):
        ring = load("ring_mount.step").bodies
        coarse = self.check(ring, 0.05)
        fine = self.check(ring, 0.005)
        self.assertGreater(len(fine.mesh.triangles), len(coarse.mesh.triangles))
        self.assertEqual(coarse.notes, ())

    def test_b_spline_and_sewn_bodies_mesh_within_their_deflection(self):
        for name in ("plano_convex_bspline.step", "even_asphere.step", "meniscus_faces.igs", "tube_inch.igs",
                     "axicon.step", "closed_shells.step"):
            self.check(load(name).bodies, 0.02)

    def test_touching_bodies_are_fused(self):
        doublet = load("cemented_doublet.step").bodies
        fused = self.check(doublet, 0.01)
        self.assertEqual(len(meshes.shells(fused.mesh)), 1)
        self.assertTrue(any(note.startswith("fused B1, B2") for note in fused.notes))
        apart = self.check(doublet, 0.01, fuse=False)
        self.assertEqual((len(meshes.shells(apart.mesh)), apart.notes), (2, ()))

    def test_separate_bodies_stay_separate_solids(self):
        pair = load("lens_in_mount.step").bodies
        tessellation = self.check(pair, 0.02)
        self.assertEqual(len(meshes.shells(tessellation.mesh)), 2)

    def test_the_mesh_does_not_change_the_bodies(self):
        ring = load("ring_mount.step").bodies
        first = occ.tessellate(ring, deflection_mm=0.002)
        second = occ.tessellate(ring, deflection_mm=0.05)
        self.assertLess(len(second.mesh.triangles), len(first.mesh.triangles))

    def test_union_attributes_each_solid_to_the_bodies_it_holds(self):
        def ids(*names):
            return tuple(body("mechanics.step", n).body_id for n in names)

        for names, solids in ((("FACE_A", "FACE_B"), [ids("FACE_A", "FACE_B")]), (("OVER_A", "OVER_B"), [ids("OVER_A", "OVER_B")]),
                              (("EDGE_A", "EDGE_B"), [ids("EDGE_A"), ids("EDGE_B")])):
            union, why = occ.union([body("mechanics.step", n) for n in names])
            self.assertEqual(sorted(held for _, held in union), sorted(solids), why)

    def test_a_face_the_mesher_leaves_without_triangles_is_skipped_only_when_it_has_no_area(self):
        from OCP.BRep import BRep_Tool

        cube = body("mechanics.step", "FACE_A")
        whole, _, notes = occ.mesh_solid(cube.handle, deflection_mm=0.05, angular_rad=0.35)
        self.assertEqual((len(whole.triangles), notes), (12, []))
        real, bare = BRep_Tool.Triangulation_s, []

        def first_face_bare(face, location):  # (mesh_solid meshes a copy of the shape: its first face asked for)
            bare[:] = bare or [face]
            return None if face.IsSame(bare[0]) else real(face, location)

        with patch.object(BRep_Tool, "Triangulation_s", first_face_bare):
            with patch.object(occ, "_width", return_value=1e-9):
                open_box, _, notes = occ.mesh_solid(cube.handle, deflection_mm=0.05, angular_rad=0.35)
            bare.clear()
            self.assertEqual((len(open_box.triangles), len(notes)), (10, 1))
            with self.assertRaises(wc.WorkflowError) as raised:
                occ.mesh_solid(cube.handle, deflection_mm=0.05, angular_rad=0.35)
        self.assertEqual(raised.exception.code, "CAD_TESSELLATION_FAILED")


class Refusals(unittest.TestCase):
    def test_a_missing_backend_is_refused_with_the_supported_platforms(self):
        with patch.dict(sys.modules, {"OCP.TopoDS": None}):
            self.assertFalse(occ.available())
            with self.assertRaises(wc.WorkflowError) as caught:
                occ.load(DATA / "biconvex.step")
        self.assertEqual(caught.exception.code, "CAD_BACKEND_MISSING")
        details = caught.exception.as_dict()
        self.assertEqual(details["supported"], occ.SUPPORTED_PLATFORMS)
        self.assertEqual(details["platform"], sys.platform)

    @requires_ocp
    def test_unreadable_inputs_are_refused(self):
        cases = ((DATA / "ring_mount_ascii.stl", "CAD_FORMAT_UNSUPPORTED"), (DATA / "absent.step", "INPUT_NOT_FOUND"),
                 (DATA / "fixtures.json", "CAD_FORMAT_UNSUPPORTED"))
        with TempDir() as folder:
            junk = Path(folder) / "junk.stp"
            junk.write_text("not a STEP file\n", encoding="ascii")
            for path, code in cases + ((junk, "CAD_READ_FAILED"),):
                with self.assertRaises(wc.WorkflowError) as caught:
                    occ.load(path)
                self.assertEqual(caught.exception.code, code, path.name)


if __name__ == "__main__":
    unittest.main()
