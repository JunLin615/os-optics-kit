"""The STEP solid of a lens part (``os_optics_kit.cad.lens_step``), on ``LensPart`` records built by hand.

The pure-Python parts (refusals, the nominal volume, the quadrature, the STEP text encoding) run everywhere. The
STEP tests need Open CASCADE (``OCP``); without it they are skipped, unless ``OS_OPTICS_KIT_REQUIRE_CAD=1`` makes its
absence a failure. They run in the CI Engine jobs (``requires_engine``), where the Kit's dependencies, Open CASCADE
among them, are installed. Each file written is read back twice: by ``lens_step``'s own check and, independently, by
the Kit's STEP reader (``occ.load``, XCAF) whose analytic faces and line intersections the tests compare with the
exact geometry.
"""

from __future__ import annotations

from importlib.util import find_spec
import math
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from os_optics_kit import workflow_common as wc
from os_optics_kit._version import __version__
from os_optics_kit.cad import lens_model as lm
from os_optics_kit.cad import lens_step
from tests.workflow_fixtures import ROOT, TempDir, requires_engine

HAS_OCP = find_spec("OCP") is not None
requires_ocp = unittest.skipUnless(HAS_OCP or os.environ.get("OS_OPTICS_KIT_REQUIRE_CAD") == "1",
                                   "Open CASCADE (OCP) is not installed: python -m pip install cadquery-ocp-novtk")

SOURCE = lm.PartSource("L1", None, "DECLARED", "lens-model")
GLASS = lm.Material("N-BK7", "N-BK7", "SCHOTT")


def circle(radius: float) -> lm.Outline:
    return lm.Outline(lm.CIRCLE, (radius, radius), (lm.decimal_text(radius), lm.decimal_text(radius)))


def rectangle(hx: float, hy: float) -> lm.Outline:
    return lm.Outline(lm.RECTANGLE, (hx, hy), (lm.decimal_text(hx), lm.decimal_text(hy)))


def surface(surface_id: str, role: str, vertex_z: float, radius=None, conic=None, coefficients=(), linear=None,
            axis=None, edge=None) -> lm.LensSurface:
    def text(value):
        return None if value is None else lm.decimal_text(value)

    return lm.LensSurface(surface_id, role, vertex_z, radius_text=text(radius), conic_text=text(conic),
                          coefficients_text=tuple(lm.decimal_text(a) for a in coefficients), linear_text=text(linear),
                          cylinder_axis=axis, edge=edge)


def lens(front: lm.LensSurface, back: lm.LensSurface, outline: lm.Outline, element_id: str = "L1") -> lm.LensPart:
    return lm.LensPart(element_id, SOURCE, GLASS, outline, front, back,
                       lm.decimal_text(back.vertex_z_mm - front.vertex_z_mm))


def singlet(r1, r2, ct, radius, **front) -> lm.LensPart:
    return lens(surface("S1", lm.FRONT, 0.0, r1, **front), surface("S2", lm.BACK, ct, r2), circle(radius))


def sphere_sag(radius: float, rho: float) -> float:
    return radius - math.copysign(math.sqrt(radius * radius - rho * rho), radius)


def cap(radius: float, height: float) -> float:
    """The volume of a spherical cap of height ``height`` on a sphere of radius ``radius``."""
    return math.pi * height * height * (3.0 * abs(radius) - height) / 3.0


BICONVEX = singlet(50.0, -50.0, 5.0, 12.7)
# plano-convex, the convex face's own edge (radius 10) inside the outline (radius 12.5): a flat annulus beyond it
ANNULUS = lens(surface("S1", lm.FRONT, 0.0, 30.0, edge=circle(10.0)), surface("S2", lm.BACK, 4.0), circle(12.5))
MENISCUS = singlet(20.0, 40.0, 3.0, 10.0)
# the second glass of a cemented doublet: a concave front (the cemented surface) and a concave back
CEMENTED_REAR = lens(surface("S2", lm.FRONT, 0.0, -40.0), surface("S3", lm.BACK, 2.0, 80.0), circle(10.0),
                     element_id="D1:G2")
EVEN_ASPHERE = lens(surface("S1", lm.FRONT, 0.0, 20.0, conic=-0.6, coefficients=(2e-5, -1e-8)),
                    surface("S2", lm.BACK, 6.0), circle(10.0))
CYLINDRICAL = lens(surface("S1", lm.FRONT, 0.0, 25.0, axis="Y"), surface("S2", lm.BACK, 4.0), rectangle(10.0, 6.0),
                   element_id="C1")
CONICS = {
    "ELLIPSE": singlet(20.0, None, 6.0, 10.0, conic=-0.6),        # prolate
    "OBLATE": singlet(20.0, None, 6.0, 10.0, conic=0.5),          # an ellipse with its major axis across
    "PARABOLA": singlet(20.0, None, 6.0, 10.0, conic=-1.0),
    "HYPERBOLA": singlet(20.0, None, 6.0, 10.0, conic=-2.5),
}


def write(folder: Path, name: str, data: bytes) -> Path:
    path = Path(folder) / name
    path.write_bytes(data)
    return path


# --------------------------------------------------------------------------------------------------
# Pure Python


class RefusalTest(unittest.TestCase):
    """Geometry ``build_step`` cannot write is refused before anything is built, with a stable code."""

    def assertRefused(self, part, code, surface_id=None):
        with self.assertRaises(lens_step.StepUnsupported) as caught:
            lens_step.validate(part)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(caught.exception.surface_id, surface_id)
        self.assertTrue(str(caught.exception))

    def test_surfaces_crossing_inside_the_outline(self):
        self.assertRefused(singlet(10.0, -10.0, 1.0, 5.0), "SURFACES_INTERSECT")

    def test_knife_edge_rim(self):
        ct = 2.0 * sphere_sag(20.0, 8.0)  # the two surfaces meet exactly at the rim
        self.assertRefused(singlet(20.0, -20.0, ct, 8.0), "EDGE_THICKNESS_NOT_POSITIVE")

    def test_profile_undefined_inside_the_outline(self):
        self.assertRefused(singlet(7.0, None, 10.0, 8.0), "PROFILE_UNDEFINED_INSIDE_OUTLINE", "S1")

    def test_rectangular_own_edge_on_a_rotational_surface(self):
        part = lens(surface("S1", lm.FRONT, 0.0, 30.0, edge=rectangle(5.0, 5.0)), surface("S2", lm.BACK, 4.0),
                    circle(8.0))
        self.assertRefused(part, "EDGE_SHAPE_UNSUPPORTED", "S1")

    def test_round_own_edge_on_a_cylindrical_surface(self):
        part = lens(surface("S1", lm.FRONT, 0.0, 30.0, axis="X", edge=circle(4.0)), surface("S2", lm.BACK, 4.0),
                    rectangle(8.0, 5.0))
        self.assertRefused(part, "EDGE_SHAPE_UNSUPPORTED", "S1")

    def test_unknown_outline_and_cylinder_axis(self):
        odd = lm.Outline("ELLIPSE", (5.0, 3.0), ("5", "3"))
        self.assertRefused(lens(surface("S1", lm.FRONT, 0.0), surface("S2", lm.BACK, 2.0), odd),
                           "OUTLINE_SHAPE_UNSUPPORTED")
        self.assertRefused(lens(surface("S1", lm.FRONT, 0.0, 30.0, axis="Z"), surface("S2", lm.BACK, 2.0),
                                rectangle(4.0, 4.0)), "CYLINDER_AXIS_UNSUPPORTED", "S1")

    def test_edges_the_outline_lies_inside_are_ignored(self):
        # a round edge larger than the outline, a rectangle around it, an edge on a plane: no flat region
        for edge in (circle(20.0), rectangle(15.0, 15.0)):
            lens_step.validate(lens(surface("S1", lm.FRONT, 0.0, 30.0, edge=edge), surface("S2", lm.BACK, 4.0),
                                    circle(10.0)))
        lens_step.validate(lens(surface("S1", lm.FRONT, 0.0, edge=rectangle(2.0, 2.0)), surface("S2", lm.BACK, 4.0),
                                circle(10.0)))

    def test_supported_parts_pass(self):
        for part in (BICONVEX, ANNULUS, MENISCUS, CEMENTED_REAR, EVEN_ASPHERE, CYLINDRICAL, *CONICS.values()):
            lens_step.validate(part)

    def test_bad_deviation_limit(self):
        for value in (0.0, -1e-4, math.inf, math.nan):
            with self.assertRaises(ValueError):
                lens_step.build_step(BICONVEX, product_name="P", file_name="p.step", max_deviation_mm=value)

    def test_missing_backend(self):
        with patch("os_optics_kit.cad.occ.available", return_value=False):
            with self.assertRaises(wc.WorkflowError) as caught:
                lens_step.build_step(BICONVEX, product_name="P", file_name="p.step")
        self.assertEqual(caught.exception.code, "CAD_BACKEND_MISSING")


class NominalVolumeTest(unittest.TestCase):
    """``nominal_volume_mm3`` against closed forms and a brute-force sum."""

    def test_biconvex(self):
        a, h = 12.7, sphere_sag(50.0, 12.7)
        edge = 5.0 - 2.0 * h
        expected = math.pi * a * a * edge + 2.0 * cap(50.0, h)
        self.assertAlmostEqual(lens_step.nominal_volume_mm3(BICONVEX) / expected, 1.0, places=12)

    def test_flat_annulus(self):
        # plano-convex: the cylinder of the centre thickness less what lies under the front (a cap to the edge, then
        # flat at its height)
        a, h = 12.5, sphere_sag(30.0, 10.0)
        expected = math.pi * a * a * 4.0 - math.pi * a * a * h + cap(30.0, h)
        self.assertAlmostEqual(lens_step.nominal_volume_mm3(ANNULUS) / expected, 1.0, places=12)

    def test_rectangular_cylindrical(self):
        # a section across Y (the profile): the rectangle 2 hy x ct less the area under the arc, swept along 2 hx
        hx, hy, radius, ct = 10.0, 6.0, 25.0, 4.0
        segment = radius * radius * math.asin(hx / radius) - hx * math.sqrt(radius * radius - hx * hx)
        h = sphere_sag(radius, hx)
        expected = 2.0 * hy * (2.0 * hx * ct - (2.0 * hx * h - segment))
        self.assertAlmostEqual(lens_step.nominal_volume_mm3(CYLINDRICAL) / expected, 1.0, places=12)

    def test_even_asphere_against_a_brute_force_sum(self):
        n, radius = 100000, 10.0
        total = sum(2.0 * math.pi * r * EVEN_ASPHERE.thickness_at(r, 0.0) * radius / n
                    for r in ((i + 0.5) * radius / n for i in range(n)))
        self.assertAlmostEqual(lens_step.nominal_volume_mm3(EVEN_ASPHERE) / total, 1.0, places=8)

    def test_quadrature_weights_sum_to_the_area(self):
        for part, area in ((BICONVEX, math.pi * 12.7 ** 2), (ANNULUS, math.pi * 12.5 ** 2),
                           (CYLINDRICAL, 4.0 * 10.0 * 6.0)):
            weights = sum(w for _, _, w in lens_step.quadrature_nodes(part))
            self.assertAlmostEqual(weights / area, 1.0, places=12)


class StepTextTest(unittest.TestCase):
    """Names in the file: ISO 10303-21 strings are ASCII; Open CASCADE doubles quotes and backslashes itself."""

    def test_encoding(self):
        self.assertEqual(lens_step._encode_non_ascii("LP-Ø25 αβ x"), "LP-\\X2\\00D8\\X0\\25 \\X2\\03B103B2\\X0\\ x")
        self.assertEqual(lens_step._encode_non_ascii("plain"), "plain")
        self.assertEqual(lens_step._step_string("a'b\\c"), "a''b\\\\c")

    def test_expected_types(self):
        cases = {BICONVEX.front: ("SPHERICAL_SURFACE", None), ANNULUS.back: ("PLANE", None),
                 EVEN_ASPHERE.front: ("SURFACE_OF_REVOLUTION", "B_SPLINE_CURVE_WITH_KNOTS"),
                 CYLINDRICAL.front: ("CYLINDRICAL_SURFACE", None),
                 CONICS["OBLATE"].front: ("SURFACE_OF_REVOLUTION", "ELLIPSE"),
                 CONICS["PARABOLA"].front: ("SURFACE_OF_REVOLUTION", "PARABOLA"),
                 CONICS["HYPERBOLA"].front: ("SURFACE_OF_REVOLUTION", "B_SPLINE_CURVE_WITH_KNOTS"),
                 surface("S1", lm.FRONT, 0.0, 20.0, conic=-2.5, axis="X"): ("SURFACE_OF_LINEAR_EXTRUSION", "HYPERBOLA"),
                 surface("S1", lm.FRONT, 0.0, linear=0.1): ("CONICAL_SURFACE", None),
                 surface("S1", lm.FRONT, 0.0, 20.0, conic=-1.0, axis="X"): ("SURFACE_OF_LINEAR_EXTRUSION", "PARABOLA")}
        for s, expected in cases.items():
            self.assertEqual(lens_step.expected_types(s), expected)


# --------------------------------------------------------------------------------------------------
# STEP files (Open CASCADE)


def build(part, **kwargs) -> lens_step.StepResult:
    kwargs.setdefault("product_name", "LP-" + part.element_id.replace("/", "-").replace(":", "-"))
    kwargs.setdefault("file_name", kwargs["product_name"] + ".step")
    return lens_step.build_step(part, **kwargs)


def reread(folder, result: lens_step.StepResult):
    """The file read back by the Kit's own STEP reader (XCAF), independent of ``lens_step``'s check."""
    from os_optics_kit.cad import occ

    document = occ.load(write(folder, "part.step", result.data))
    assert len(document.bodies) == 1, document.bodies
    return document, document.bodies[0]


def first_hits(body, points):
    """The height where a line parallel to +Z through each (x, y) first meets the body (its front surface)."""
    from os_optics_kit.cad import occ

    geometry = occ.OccGeometry()
    heights = []
    for x, y in points:
        hits = geometry.pierce(body, (x, y, -100.0), (0.0, 0.0, 1.0))
        heights.append(min(h.point[2] for h in hits))
    return heights


@requires_engine
@requires_ocp
class ExactSurfacesTest(unittest.TestCase):
    """Planes, spheres and circular cylinders are written exactly: their type and radius read back as stated."""

    def assertChecked(self, result):
        self.assertTrue(result.check["ok"], result.check["problems"])
        self.assertEqual(result.check["solids"], 1)
        self.assertTrue(result.check["valid"] and result.check["closed"])
        self.assertLess(result.check["volume_relative_difference"], 1e-9)
        self.assertEqual(result.approximations, ())

    def spheres(self, body):
        return sorted((f.surface.radius, f.surface.origin[2]) for f in body.faces if f.surface.kind == "sphere")

    def test_biconvex(self):
        result = build(BICONVEX)
        self.assertChecked(result)
        self.assertEqual(result.surfaces, {"S1": "SPHERICAL_SURFACE", "S2": "SPHERICAL_SURFACE"})
        check = result.check
        self.assertEqual(check["surfaces"]["S1"]["radius_mm"], 50.0)
        self.assertEqual(check["surfaces"]["S1"]["centre_z_mm"], 50.0)
        self.assertEqual(check["surfaces"]["S2"]["centre_z_mm"], -45.0)
        self.assertAlmostEqual(check["centre_thickness_mm"], 5.0, places=12)
        self.assertAlmostEqual(check["rim"]["radius_mm"], 12.7, places=12)
        self.assertEqual(check["bounding_box_mm"]["x"], [-12.7, 12.7])
        with TempDir() as folder:
            document, body = reread(folder, result)
        self.assertEqual(document.file_unit, "mm")
        self.assertEqual(body.name, "LP-L1")
        self.assertIn("file_material=N-BK7", body.notes)
        spheres = self.spheres(body)
        self.assertEqual(len(spheres), 2)
        for (radius, centre_z), expected in zip(spheres, [(50.0, -45.0), (50.0, 50.0)]):
            self.assertAlmostEqual(radius, expected[0], places=10)
            self.assertAlmostEqual(centre_z, expected[1], places=10)
        self.assertTrue(all(f.surface.basis == "ANALYTIC" for f in body.faces))
        self.assertAlmostEqual(body.volume_mm3, check["nominal_volume_mm3"], delta=1e-6 * body.volume_mm3)

    def test_flat_annulus(self):
        result = build(ANNULUS)
        self.assertChecked(result)
        s1 = result.check["surfaces"]["S1"]
        self.assertEqual(s1["type"], "SPHERICAL_SURFACE")
        self.assertEqual(s1["flat_annulus"], ["PLANE"])
        with TempDir() as folder:
            _, body = reread(folder, result)
        # inside the edge the sphere, beyond it the flat at the edge's height
        rim_height = sphere_sag(30.0, 10.0)
        points = [(r, 0.0) for r in (0.0, 3.0, 9.5, 10.5, 12.0)] + [(0.0, 11.0), (-8.0, -8.0)]
        for (x, y), z in zip(points, first_hits(body, points)):
            expected = sphere_sag(30.0, math.hypot(x, y)) if math.hypot(x, y) <= 10.0 else rim_height
            self.assertAlmostEqual(z, expected, places=9, msg=(x, y))

    def test_meniscus_and_cemented_shapes(self):
        for part, faces in ((MENISCUS, [(20.0, 20.0), (40.0, 43.0)]), (CEMENTED_REAR, [(40.0, -40.0), (80.0, 82.0)])):
            with self.subTest(part=part.element_id):
                result = build(part)
                self.assertChecked(result)
                with TempDir() as folder:
                    _, body = reread(folder, result)
                for (radius, centre_z), expected in zip(sorted(self.spheres(body)), faces):
                    self.assertAlmostEqual(radius, expected[0], places=10)
                    self.assertAlmostEqual(centre_z, expected[1], places=10)
                self.assertEqual(result.check["surfaces"][part.front.surface_id]["radius_mm"], abs(part.front.radius_mm))

    def test_rectangular_cylindrical_lens(self):
        result = build(CYLINDRICAL)
        self.assertChecked(result)
        self.assertEqual(result.surfaces, {"S1": "CYLINDRICAL_SURFACE", "S2": "PLANE"})
        check = result.check
        self.assertEqual(check["bounding_box_mm"]["x"], [-10.0, 10.0])
        self.assertEqual(check["bounding_box_mm"]["y"], [-6.0, 6.0])
        self.assertEqual(check["rim"]["types"], ["PLANE"])
        with TempDir() as folder:
            _, body = reread(folder, result)
        cylinders = [f.surface for f in body.faces if f.surface.kind == "cylinder"]
        self.assertEqual(len(cylinders), 1)
        self.assertAlmostEqual(cylinders[0].radius, 25.0, places=10)
        self.assertAlmostEqual(abs(cylinders[0].axis[1]), 1.0, places=12)  # straight along Y
        points = [(x, y) for x in (-9.0, 0.0, 7.5) for y in (-5.0, 0.0, 5.5)]
        for (x, y), z in zip(points, first_hits(body, points)):
            self.assertAlmostEqual(z, sphere_sag(25.0, x), places=9)  # the profile runs across X

    def test_other_parts(self):
        parts = {
            "round window": lens(surface("S1", lm.FRONT, 0.0), surface("S2", lm.BACK, 3.0), circle(12.5)),
            "rectangular window": lens(surface("S1", lm.FRONT, 0.0), surface("S2", lm.BACK, 2.0), rectangle(10.0, 7.5)),
            "crossed cylinders": lens(surface("S1", lm.FRONT, 0.0, 40.0, axis="X"),
                                      surface("S2", lm.BACK, 5.0, -40.0, axis="Y"), rectangle(8.0, 8.0)),
            "cylinder over a round outline": lens(surface("S1", lm.FRONT, 0.0, 30.0, axis="Y"),
                                                  surface("S2", lm.BACK, 4.0), circle(8.0)),
            "sphere over a rectangle": lens(surface("S1", lm.FRONT, 0.0, 50.0), surface("S2", lm.BACK, 5.0, -50.0),
                                            rectangle(8.0, 5.0)),
            "round edge inside a rectangle": lens(surface("S1", lm.FRONT, 0.0, 30.0, edge=circle(6.0)),
                                                  surface("S2", lm.BACK, 4.0), rectangle(8.0, 5.0)),
            "cylinder with a flat beyond its edge": lens(surface("S1", lm.FRONT, 0.0, 15.0, axis="X",
                                                                 edge=rectangle(20.0, 4.0)),
                                                         surface("S2", lm.BACK, 4.0), rectangle(10.0, 6.0)),
            "roof (linear term across X)": lens(surface("S1", lm.FRONT, 0.0),
                                                surface("S2", lm.BACK, 3.0, linear=-0.1, axis="Y"),
                                                rectangle(8.0, 5.0)),
        }
        for name, part in parts.items():
            with self.subTest(name):
                result = build(part)
                self.assertChecked(result)

    def test_axicon(self):
        part = lens(surface("S1", lm.FRONT, 0.0), surface("S2", lm.BACK, 3.0, linear=-0.2), circle(10.0))
        result = build(part)
        self.assertChecked(result)
        self.assertEqual(result.surfaces["S2"], "CONICAL_SURFACE")


@requires_engine
@requires_ocp
class ConicAndAsphereTest(unittest.TestCase):
    """Pure conics are exact curves turned about the axis; aspheres a B-spline within the deviation limit, measured
    on the file read back."""

    def sag_errors(self, part, result, surface_id="S1"):
        s = part.front if part.front.surface_id == surface_id else part.back
        radius = part.outline.half_widths[0]
        points = [(radius * i / 50.0 * math.cos(a), radius * i / 50.0 * math.sin(a))
                  for i in range(50) for a in (0.3, 2.0, 4.4)]
        with TempDir() as folder:
            _, body = reread(folder, result)
        return [abs(z - s.z(x, y)) for (x, y), z in zip(points, first_hits(body, points))]

    def test_pure_conics_are_exact(self):
        for name, part in CONICS.items():
            with self.subTest(name):
                result = build(part)
                self.assertTrue(result.check["ok"], result.check["problems"])
                self.assertEqual(result.approximations, ())
                s1 = result.check["surfaces"]["S1"]
                self.assertEqual(s1["type"], "SURFACE_OF_REVOLUTION")
                self.assertEqual(s1["curve"], "PARABOLA" if name == "PARABOLA" else
                                 "B_SPLINE_CURVE_WITH_KNOTS" if name == "HYPERBOLA" else "ELLIPSE")
                if name == "HYPERBOLA":  # exact as a rational B-spline: no turned HYPERBOLA entity in the file
                    self.assertNotIn("HYPERBOLA(", result.data.decode("ascii"))
                self.assertLess(s1["max_deviation_mm"], 1e-9)
                self.assertLess(max(self.sag_errors(part, result)), 1e-9)

    def test_even_asphere_within_the_limit(self):
        for limit in (lens_step.DEFAULT_MAX_DEVIATION_MM, 1e-6):
            with self.subTest(limit=limit):
                result = build(EVEN_ASPHERE, max_deviation_mm=limit)
                self.assertTrue(result.check["ok"], result.check["problems"])
                (approximation,) = result.approximations
                self.assertEqual((approximation.surface_id, approximation.method), ("S1", "BSPLINE_MERIDIAN"))
                self.assertLessEqual(approximation.max_deviation_mm, limit)
                self.assertGreater(approximation.samples, 100)
                self.assertEqual(result.check["surfaces"]["S1"]["curve"], "B_SPLINE_CURVE_WITH_KNOTS")
                self.assertLessEqual(result.check["surfaces"]["S1"]["max_deviation_mm"], limit)
                self.assertLessEqual(max(self.sag_errors(EVEN_ASPHERE, result)), limit)
        coarse = build(EVEN_ASPHERE).approximations[0]
        fine = build(EVEN_ASPHERE, max_deviation_mm=1e-6).approximations[0]
        self.assertGreater(fine.samples, coarse.samples)

    def test_asphere_with_flat_annulus_and_linear_term(self):
        annulus = lens(surface("S1", lm.FRONT, 0.0, 20.0, conic=-0.6, coefficients=(2e-5, -1e-8), edge=circle(8.0)),
                       surface("S2", lm.BACK, 6.0, -80.0, edge=circle(9.0)), circle(10.0))
        linear = lens(surface("S1", lm.FRONT, 0.0, 50.0, coefficients=(1e-5,), linear=0.05),
                      surface("S2", lm.BACK, 5.0, -50.0), circle(10.0))
        cylinder = lens(surface("S1", lm.FRONT, 0.0, 25.0, conic=-1.0, coefficients=(1e-5,), axis="X"),
                        surface("S2", lm.BACK, 4.0, -60.0, axis="X"), rectangle(10.0, 6.0))
        for part, method in ((annulus, "BSPLINE_MERIDIAN"), (linear, "BSPLINE_MERIDIAN"),
                             (cylinder, "BSPLINE_EXTRUSION")):
            with self.subTest(method=method, part=part.front):
                result = build(part)
                self.assertTrue(result.check["ok"], result.check["problems"])
                self.assertEqual([a.method for a in result.approximations], [method])
        self.assertEqual(build(annulus).check["surfaces"]["S1"]["flat_annulus"], ["PLANE"])

    def test_limit_out_of_reach(self):
        with self.assertRaises(lens_step.StepUnsupported) as caught:
            build(EVEN_ASPHERE, max_deviation_mm=1e-13)
        self.assertEqual(caught.exception.code, "SURFACE_APPROXIMATION_EXCEEDS_LIMIT")
        self.assertEqual(caught.exception.surface_id, "S1")


@requires_engine
@requires_ocp
class FileTest(unittest.TestCase):
    """The header, names, determinism, and a check that catches a file that does not match its part."""

    def test_header(self):
        data = build(BICONVEX, product_name="LP-100", file_name="LP-100.step").data
        self.assertTrue(data.isascii())
        text = data.decode("ascii")
        self.assertIn("FILE_NAME('LP-100.step','2026-01-01T00:00:00',(''),(''),", text)
        self.assertIn(f"'os-optics-kit {__version__}'", text)
        self.assertIn("FILE_SCHEMA(('AUTOMOTIVE_DESIGN", text)
        self.assertIn("PRODUCT('LP-100','LP-100'", text)
        self.assertIn("SI_UNIT(.MILLI.,.METRE.)", text)
        self.assertIn("DESCRIPTIVE_REPRESENTATION_ITEM('N-BK7'", text)
        self.assertNotIn("Open CASCADE Model", text)
        self.assertNotIn("'Author'", text)
        self.assertNotIn(str(Path.home()), text)

    def test_names_beyond_ascii(self):
        result = build(BICONVEX, product_name="LP-Ø25 'α'", file_name="LP-Ø25.step")
        self.assertTrue(result.check["ok"], result.check["problems"])
        self.assertTrue(result.data.isascii())
        self.assertIn(b"PRODUCT('LP-\\X2\\00D8\\X0\\25 ''\\X2\\03B1\\X0\\''',", result.data)
        with TempDir() as folder:
            document, body = reread(folder, result)
        self.assertEqual(body.name, "LP-Ø25 'α'")
        self.assertEqual(document.header["name"], "LP-Ø25.step")

    def test_names_of_any_length_are_written_and_found(self):
        """Open CASCADE folds the lines at 72 bytes: at these lengths in front of a comma or a parenthesis, or in the
        middle of the name (and of a character)."""
        for name in ("A" * 25, "A" * 27, "A" * 57, "A" * 58, "A" * 80, "é" * 40):
            with self.subTest(name=name):
                result = build(BICONVEX, product_name=name, file_name="part.step")
                self.assertTrue(result.check["ok"], result.check["problems"])
                self.assertIn(f"'part {BICONVEX.part_id}, element L1'".encode(), result.data)
                with TempDir() as folder:
                    self.assertEqual(reread(folder, result)[1].name, name)

    def test_deterministic_in_process_and_across_processes(self):
        parts = {"BICONVEX": BICONVEX, "EVEN_ASPHERE": EVEN_ASPHERE, "CYLINDRICAL": CYLINDRICAL}
        first = {name: build(part).data for name, part in parts.items()}
        self.assertEqual(first, {name: build(part).data for name, part in parts.items()})
        script = ("import hashlib, sys\n"
                  "from tests import test_cad_export_step as t\n"
                  "for name in sys.argv[1:]:\n"
                  "    print(hashlib.sha256(t.build(getattr(t, name)).data).hexdigest())\n")
        run = subprocess.run([sys.executable, "-c", script, *parts], cwd=ROOT, capture_output=True, text=True,
                             check=True, env={**os.environ, "PYTHONHASHSEED": "7"})
        import hashlib

        self.assertEqual(run.stdout.split(), [hashlib.sha256(first[name]).hexdigest() for name in parts])

    def test_check_catches_a_mismatch(self):
        data = build(BICONVEX).data
        wrong_radius = singlet(50.05, -50.0, 5.0, 12.7)
        check = lens_step.check_step(data, wrong_radius, product_name="LP-L1", file_name="LP-L1.step")
        self.assertFalse(check["ok"])
        codes = {p.split(":")[0] for p in check["problems"]}
        self.assertTrue({"RADIUS_MISMATCH", "SURFACE_DEVIATION"} & codes or "FACE_UNASSIGNED" in codes, codes)
        self.assertIn("VOLUME_MISMATCH", codes)

        wider = singlet(50.0, -50.0, 5.0, 12.8)
        codes = {p.split(":")[0] for p in lens_step.check_step(data, wider, product_name="LP-L1",
                                                               file_name="LP-L1.step")["problems"]}
        self.assertIn("OUTLINE_MISMATCH", codes)
        self.assertIn("RIM_MISMATCH", codes)

        thicker = singlet(50.0, -50.0, 5.01, 12.7)
        codes = {p.split(":")[0] for p in lens_step.check_step(data, thicker, product_name="LP-L1",
                                                               file_name="LP-L1.step")["problems"]}
        self.assertIn("CENTRE_THICKNESS_MISMATCH", codes)

        renamed = lens_step.check_step(data, BICONVEX, product_name="OTHER", file_name="other.step")
        self.assertEqual(sorted(p for p in renamed["problems"]),
                         ["HEADER_MISMATCH: the file does not state the expected file name",
                          "HEADER_MISMATCH: the file does not state the expected product"])

        garbage = lens_step.check_step(b"ISO-10303-21;\nEND-ISO-10303-21;\n", BICONVEX, product_name="LP-L1",
                                       file_name="LP-L1.step")
        self.assertFalse(garbage["ok"])
        self.assertEqual(garbage["solids"], 0)


if __name__ == "__main__":
    unittest.main()
