"""``cad import`` outlines: the model never has glass (or a reflector) where the CAD part has none.

* ``OutlineRefusalTests``: a lens whose outline the Engine cannot model (a D-cut round lens, a lens cut to a hexagon, a
  lens cut to a rectangle off its axis, a lens with a through-hole, a cemented doublet with only one element cut) is
  refused ``OPTIC_NOT_RECOGNIZED`` with nothing written, never written as the circle or centred rectangle that holds it;
  so is a lens with a closed void inside, or a doublet with an air pocket at its cemented interface (the line through
  them crosses faces between the optical surfaces);
* ``MirrorRimTests``: a blind hole in a mirror's back is never taken as its rim: a flat rectangular mirror with an
  off-centre blind hole is the same rectangle as the plain block, and a rectangular concave sphere mirror with a blind
  hole on the sphere axis stays rectangular; a small pocket in the coated face is warned ``SURFACE_PAST_FACE``, and a
  coated face raised off-centre on a larger substrate (most of the modelled reflector not the face) is refused;
* ``OutlineCornerTests``: rounded or chamfered corners of a rectangular cylindrical or spherical lens (under
  ``OUTLINE_GAP_LIMIT`` of the area, or more but only in the corners of a small lens) import with one warning that
  states the uncovered share: ``OUTLINE_PAST_PART`` for a spherical lens, the cylindrical lens's outline note
  ``OUTLINE_APPROXIMATED`` (which measures its outline from its silhouette) for a cylindrical one, never both and no
  ``SURFACE_PAST_FACE`` where the part is absent; a round chamfered lens without one;
* ``WavelengthBindingTests``: ``--wavelength-nm`` with no probe to set (``--no-probe``, ``--into``, or only a mirror
  imported) is refused ``BINDING_UNUSED``; with a lens it sets the probe's wavelength;
* ``AsphereFitCheckTests``: an ``--fit-aspheres`` fit is checked between its eight fitted meridians, so a sphere with a
  tetrafoil term, or a 24-fold term zero on every multiple of 7.5 degrees, is refused ``OPTIC_NOT_ANALYTIC`` while a
  true even asphere still fits (stub geometry, no OCP).

The parts are built here with Open CASCADE (``OCP``) and written as STEP files in a temporary directory.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import unittest

from os_optics_kit import cad_tool
from os_optics_kit import workflow_common as wc
from os_optics_kit.cad import optics
from os_optics_kit.cad.model import Body, Face, Surface
from tests.test_cad_import_bindings import (DOUBLET, LENS, _arc, _revolved, bench, doublet_parts, material,
                                            requires_ocp, sag, singlet, write_json, write_step)
from tests.workflow_fixtures import TempDir, invoke, requires_engine

DATA = Path(__file__).resolve().parent / "data" / "cad"
FLAT_MIRROR = (-25.0, -15.0, -6.0, 25.0, 15.0, 0.0)  # 50 x 30 x 6, coated face z = 0 facing +Z


# ------------------------------------------------------------------------------------------------------ parts (OCP)

def _pnt(x, y, z):
    from OCP.gp import gp_Pnt

    return gp_Pnt(float(x), float(y), float(z))


def solid(shape):
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    found = TopoDS.Solid(explorer.Current())
    explorer.Next()
    assert not explorer.More(), "the boolean left more than one solid"
    return found


def box(x0, y0, z0, x1, y1, z1):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    return BRepPrimAPI_MakeBox(_pnt(x0, y0, z0), _pnt(x1, y1, z1)).Shape()


def cylinder_z(x, y, z0, radius, height):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir

    return BRepPrimAPI_MakeCylinder(gp_Ax2(_pnt(x, y, z0), gp_Dir(0, 0, 1)), radius, height).Shape()


def cut(shape, tool):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    return solid(BRepAlgoAPI_Cut(shape, tool).Shape())


def fuse(shape, tool):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse

    return solid(BRepAlgoAPI_Fuse(shape, tool).Shape())


def common(shape, tool):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

    return solid(BRepAlgoAPI_Common(shape, tool).Shape())


def hexagon_prism(circumradius, z0, height):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    polygon = BRepBuilderAPI_MakePolygon()
    for k in range(6):
        polygon.Add(_pnt(circumradius * math.cos(k * math.pi / 3), circumradius * math.sin(k * math.pi / 3), z0))
    polygon.Close()
    return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(polygon.Wire()).Face(), gp_Vec(0, 0, height)).Shape()


def chamfered_lens(r_front, z_front, r_back, z_back, rim, c_front=0.0, c_back=0.0):
    """A lens of revolution whose front or back rim corner is chamfered ``c`` radially and ``c`` along the axis."""
    def zf(r):
        return z_front + sag(r_front, r)

    def zb(r):
        return z_back + sag(r_back, r)

    profile = [_arc(r_front, z_front, rim - c_front)]
    if c_front:
        profile.append(("line", (rim - c_front, 0, zf(rim - c_front)), (rim, 0, zf(rim) + c_front)))
    profile.append(("line", (rim, 0, zf(rim) + c_front), (rim, 0, zb(rim) - c_back)))
    if c_back:
        profile.append(("line", (rim, 0, zb(rim) - c_back), (rim - c_back, 0, zb(rim - c_back))))
    profile += [_arc(r_back, z_back, rim - c_back, True), ("line", (0, 0, z_back), (0, 0, z_front))]
    return _revolved(profile)


def top_chamfer(shape, size):
    """``shape`` with every edge of its highest face (largest Z of the face's centre of mass) chamfered ``size``."""
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    explorer, best = TopExp_Explorer(shape, TopAbs_FACE), None
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        explorer.Next()
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        if best is None or props.CentreOfMass().Z() > best[0]:
            best = (props.CentreOfMass().Z(), face)
    maker = BRepFilletAPI_MakeChamfer(shape)
    edges = TopExp_Explorer(best[1], TopAbs_EDGE)
    while edges.More():
        maker.Add(size, TopoDS.Edge(edges.Current()))
        edges.Next()
    return solid(maker.Shape())


def round_lens():
    """The biconvex lens of ``LENS`` (25.4 mm diameter)."""
    return singlet(LENS["r1"], LENS["r2"], 0.0, LENS["ct"], LENS["diameter"])


def big_lens():
    """A biconvex lens of 40 mm diameter (cut down to the outlines below)."""
    return singlet(LENS["r1"], LENS["r2"], 0.0, 6.0, 40.0)


def blind_hole(shape, x, y, back_z, depth=3.0, radius=2.0):
    """``shape`` with a blind hole (diameter 4) drilled ``depth`` deep into its back face ``z = back_z`` along +Z."""
    return cut(shape, cylinder_z(x, y, back_z - 1.0, radius, depth + 1.0))


def concave_rectangle_mirror(radius=200.0):
    """A 40 x 30 x ~9.6 block whose top is a concave sphere of ``radius`` (vertex at the origin, centre on +Z), with a
    blind hole in its back (z = -8) on the sphere axis."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere

    block = cut(box(-20, -15, -8, 20, 15, 3), BRepPrimAPI_MakeSphere(_pnt(0, 0, radius), radius).Shape())
    return blind_hole(block, 0.0, 0.0, -8.0)


def corner_box(kind, size, *corners):
    """The box between two ``corners`` whose four edges along Z are rounded (``kind`` "fillet", radius ``size``) or
    chamfered ("chamfer", legs ``size``)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp, TopExp_Explorer
    from OCP.TopoDS import TopoDS

    shape = box(*corners)
    maker = BRepFilletAPI_MakeFillet(shape) if kind == "fillet" else BRepFilletAPI_MakeChamfer(shape)
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    seen = set()
    while explorer.More():
        edge = TopoDS.Edge(explorer.Current())
        explorer.Next()
        p, q = (BRep_Tool.Pnt_s(v) for v in (TopExp.FirstVertex_s(edge), TopExp.LastVertex_s(edge)))
        key = (round(p.X(), 6), round(p.Y(), 6))
        if abs(p.X() - q.X()) < 1e-9 and abs(p.Y() - q.Y()) < 1e-9 and key not in seen:  # an edge along Z
            seen.add(key)
            maker.Add(size, edge)
    assert len(seen) == 4
    return maker.Shape()


def cylinder_lens(tool, radius=30.0):
    """A plano-convex cylindrical lens: the cylinder of axis X through (0, 0, ``radius``) (vertex line on the X axis)
    cut to the box ``tool`` (back face its top)."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir

    return common(BRepPrimAPI_MakeCylinder(gp_Ax2(_pnt(-30, 0, radius), gp_Dir(1, 0, 0)), radius, 60.0).Shape(), tool)


# ------------------------------------------------------------------------------------------------------- the runs

class _Cad(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(TempDir())
        self.glass = write_json(self.dir / "crown.json", material("CROWN", 1.5168))

    def cad(self, *argv):
        return invoke(cad_tool.main, [str(a) for a in argv])

    def step(self, name, *solids):
        return write_step(self.dir / f"{name}.step", solids)

    def imported(self, *argv):
        code, summary, stderr = self.cad("import", *argv)
        self.assertEqual(code, 0, stderr or summary)
        self.assertEqual(summary["status"], "IMPORTED")
        return summary

    def refused(self, code, *argv):
        exit_code, summary, stderr = self.cad("import", *argv)
        self.assertEqual(exit_code, 4, stderr or summary)
        error = json.loads(stderr)["error"]
        self.assertEqual(error["code"], code, error)
        return error

    def assert_nothing_written(self, out: Path):
        self.assertFalse(out.exists())
        self.assertFalse(out.with_name(out.stem + ".cad-report.json").exists())

    def front_face(self, step):
        """The id of the largest face of the first body that is a plane facing +Z (a mirror's coated face)."""
        from os_optics_kit.cad import assemble

        doc, _ = assemble.read_document(step, None)
        faces = [f for f in doc.bodies[0].faces if f.surface.kind == "plane" and f.sample_normal[2] > 0.5]
        return max(faces, key=lambda f: f.area_mm2).face_id


@requires_ocp
@requires_engine
class OutlineRefusalTests(_Cad):
    def test_lenses_the_engine_cannot_outline_are_refused_not_widened(self):
        parts = {
            "dcut": cut(round_lens(), box(8, -20, -5, 20, 20, 15)),
            "hexagon": common(big_lens(), hexagon_prism(10.0, -5.0, 20.0)),
            "off_centre_rectangle": common(big_lens(), box(-5, -8, -5, 10, 8, 15)),
            # a 3.6 mm square through-hole about r = 8.5 at 45 degrees: 2.6 % of the area, inside the faces, off the rim
            "through_hole": cut(round_lens(), box(4.2, 4.2, -5, 7.8, 7.8, 15)),
        }
        for name, part in parts.items():
            with self.subTest(part=name):
                out = self.dir / f"{name}.json"
                error = self.refused("NOTHING_IMPORTED", self.step(name, part), "--material", self.glass, "--no-probe",
                                     "--out", out)
                [body] = error["bodies"]
                self.assertEqual((body["body_id"], body["code"]), ("B1", "OPTIC_NOT_RECOGNIZED"), body)
                self.assertRegex(body["message"], "does not lie within|reaches past")
                self.assert_nothing_written(out)


    def test_a_cemented_doublet_with_one_element_cut_is_refused(self):
        """Each medium of a cemented group spans the whole outline in the model: a D-cut on the back element alone
        (9 % of the area) refuses the group, though the front element covers the cut."""
        front, back = doublet_parts()
        out = self.dir / "doublet.json"
        error = self.refused("NOTHING_IMPORTED", self.step("doublet", front, cut(back, box(9, -20, -5, 20, 20, 20))),
                             "--material", self.glass, "--no-probe", "--out", out)
        self.assertEqual({(b["body_id"], b["code"]) for b in error["bodies"]},
                         {("B1", "OPTIC_NOT_RECOGNIZED"), ("B2", "OPTIC_NOT_RECOGNIZED")}, error)
        self.assertIn("reaches past body B2", error["bodies"][0]["message"])
        self.assert_nothing_written(out)

    def test_a_void_inside_a_lens_is_refused(self):
        """A closed 4 x 4 x 2 mm cavity inside the biconvex lens (3.2 % of its area): every line through it still meets
        both optical faces, but also the cavity's walls, so the model would put glass where the part has air."""
        out = self.dir / "void.json"
        error = self.refused("NOTHING_IMPORTED", self.step("void", cut(round_lens(), box(3, 3, 1.5, 7, 7, 3.5))),
                             "--material", self.glass, "--no-probe", "--out", out)
        [body] = error["bodies"]
        self.assertEqual((body["body_id"], body["code"]), ("B1", "OPTIC_NOT_RECOGNIZED"), body)
        self.assertIn("void or pocket", body["message"])
        self.assert_nothing_written(out)

    def test_an_air_pocket_at_a_cemented_interface_is_refused(self):
        """A 4 x 4 mm pocket in the back element's cemented face: the front element's face still covers it, so only the
        line crossing the pocket's floor shows the air between the elements."""
        front, back = doublet_parts()
        out = self.dir / "pocket.json"
        error = self.refused("NOTHING_IMPORTED", self.step("pocket", front, cut(back, box(3, 3, 4, 7, 7, 6.8))),
                             "--material", self.glass, "--no-probe", "--out", out)
        self.assertEqual({b["code"] for b in error["bodies"]}, {"OPTIC_NOT_RECOGNIZED"}, error)
        self.assertIn("reaches past body B2", error["bodies"][0]["message"])
        self.assert_nothing_written(out)

    def test_a_doublet_with_one_cemented_edge_chamfered_keeps_its_interface_note(self):
        """A 0.3 mm chamfer on one element's cemented rim edge only: the lines through it meet the partner's cemented
        face, but outside the smaller cemented face, which CEMENTED_FACES_DIFFER states; no void, imported."""
        d, rim = DOUBLET, DOUBLET["diameter"] / 2
        front = chamfered_lens(d["r1"], 0.0, d["r2"], d["ct1"], rim, 0.0, 0.3)
        back = chamfered_lens(d["r2"], d["ct1"], d["r3"], d["ct1"] + d["ct2"], rim)
        summary = self.imported(self.step("chamfered_doublet", front, back), "--material", self.glass, "--no-probe",
                                "--out", self.dir / "chamfered_doublet.json")
        self.assertIn("CEMENTED_FACES_DIFFER", summary["warnings"])
        self.assertNotIn("OUTLINE_PAST_PART", summary["warnings"])

    def test_a_plain_lens_and_doublet_still_import_clean(self):
        for name, parts in (("lens", [round_lens()]), ("doublet", doublet_parts())):
            with self.subTest(part=name):
                summary = self.imported(self.step(name, *parts), "--material", self.glass, "--no-probe", "--out",
                                        self.dir / f"{name}.json")
                self.assertNotIn("OUTLINE_PAST_PART", summary["warnings"])
                self.assertNotIn("SURFACE_PAST_FACE", summary["warnings"])


@requires_ocp
@requires_engine
class MirrorRimTests(_Cad):
    def mirror_project(self, name, part, reflect=True):
        step = self.step(name, part)
        out = self.dir / name / "mirror.json"
        out.parent.mkdir()
        argv = ["--reflect", f"B1={self.front_face(step)}"] if reflect else []
        self.imported(step, "--role", "mirror", *argv, "--out", out)
        project = json.loads(out.read_text())
        [model] = project["optical_models"]
        [component] = project["components"]
        return model, component

    def test_a_blind_hole_in_a_flat_mirror_back_is_not_its_rim(self):
        plain = box(*FLAT_MIRROR)
        holed = blind_hole(box(*FLAT_MIRROR), 10.0, 5.0, FLAT_MIRROR[2])
        model, component = self.mirror_project("holed", holed)
        self.assertEqual(model["model"]["edge_half_widths_mm"], ["25", "15"])
        self.assertEqual(model["model"]["surfaces"][0]["clear_half_widths_mm"], ["25", "15"])
        self.assertEqual(component["nominal_pose"]["position_mm"], [0.0, 0.0, 0.0])
        plain_model, plain_component = self.mirror_project("plain", plain)
        self.assertEqual(model["model"], plain_model["model"])
        self.assertEqual(model["design_geometry"], plain_model["design_geometry"])
        self.assertEqual(component["nominal_pose"], plain_component["nominal_pose"])

    def test_a_pocket_in_the_coated_face_is_warned(self):
        """A 5 mm pocket, 1 mm deep, in the middle of the coated face: the part is there, so the reflector is kept,
        and the report says the modelled face covers the pocket (SURFACE_PAST_FACE, about 1.3 % of its area)."""
        step = self.step("pocket", cut(box(*FLAT_MIRROR), cylinder_z(0.0, 0.0, -1.0, 2.5, 2.0)))
        out = self.dir / "pocket.json"
        summary = self.imported(step, "--role", "mirror", "--reflect", f"B1={self.front_face(step)}", "--out", out)
        self.assertIn("SURFACE_PAST_FACE", summary["warnings"])
        [element] = json.loads(out.with_name("pocket.cad-report.json").read_text())["elements"]
        [warning] = [w for w in element["warnings"] if w["code"] == "SURFACE_PAST_FACE"]
        self.assertAlmostEqual(warning["share"], math.pi * 2.5 ** 2 / (50 * 30), delta=0.003)

    def test_a_raised_off_centre_coated_face_is_refused(self):
        """A 10 mm coated disc raised 1 mm at (6, 0) on a 25.4 mm substrate: the reflector modelled about the substrate
        axis out to the disc would be mostly the substrate's top, not the coated face."""
        from os_optics_kit.cad import assemble

        part = fuse(cylinder_z(0.0, 0.0, -6.0, 12.7, 6.0), cylinder_z(6.0, 0.0, -0.5, 5.0, 1.5))
        step = self.step("raised", part)
        doc, _ = assemble.read_document(step, None)
        faces = [f for f in doc.bodies[0].faces if f.surface.kind == "plane" and f.sample_normal[2] > 0.5]
        top = max(faces, key=lambda f: f.sample_point[2]).face_id
        out = self.dir / "raised.json"
        error = self.refused("NOTHING_IMPORTED", step, "--role", "mirror", "--reflect", f"B1={top}", "--out", out)
        [body] = error["bodies"]
        self.assertEqual((body["body_id"], body["code"]), ("B1", "OPTIC_NOT_RECOGNIZED"), body)
        self.assertIn("reaches past its face", body["message"])
        self.assert_nothing_written(out)

    def test_a_bevel_over_rounded_corners_is_not_refused(self):
        """A 20 x 20 mm mirror with R5 rounded corners and a 0.5 mm bevel round its coated face: the face misses about
        2.1 % of its rectangle, all in the corner squares (protective rounds), so it is warned like the outline's
        corners, not refused."""
        part = top_chamfer(corner_box("fillet", 5.0, -10, -10, -6, 10, 10, 0), 0.5)
        step = self.step("bevelled", part)
        out = self.dir / "bevelled.json"
        summary = self.imported(step, "--role", "mirror", "--reflect", f"B1={self.front_face(step)}", "--out", out)
        self.assertIn("SURFACE_PAST_FACE", summary["warnings"])
        [element] = json.loads(out.with_name("bevelled.cad-report.json").read_text())["elements"]
        [warning] = [w for w in element["warnings"] if w["code"] == "SURFACE_PAST_FACE"]
        self.assertGreater(warning["share"], optics.OUTLINE_GAP_LIMIT)

    def test_a_blind_hole_on_a_sphere_mirror_axis_keeps_it_rectangular(self):
        model, component = self.mirror_project("concave", concave_rectangle_mirror(), reflect=False)
        surface = model["model"]["surfaces"][0]
        self.assertEqual(model["model"]["edge_half_widths_mm"], ["20", "15"])
        self.assertEqual(surface["clear_half_widths_mm"], ["20", "15"])
        self.assertEqual(surface["traced"], "REFLECTED")
        for got, want in zip(component["nominal_pose"]["position_mm"], (0.0, 0.0, 0.0)):
            self.assertAlmostEqual(got, want, delta=1e-6)


@requires_ocp
@requires_engine
class OutlineCornerTests(_Cad):
    def test_small_rounded_or_chamfered_corners_are_warned(self):
        # Rectangles of 20 x 10 mm: 1 mm fillets leave (4 - pi) / 200 = 0.43 %, 0.5 mm chamfers 0.25 % of the area
        # uncovered (above OUTLINE_GAP_NEGLIGIBLE, below OUTLINE_GAP_LIMIT).
        parts = {
            "cylindrical_rounded": ("CYLINDRICAL_LENS", cylinder_lens(corner_box("fillet", 1.0, -10, -5, 0, 10, 5, 4))),
            "spherical_chamfered": ("LENS", common(big_lens(), corner_box("chamfer", 0.5, -10, -5, -5, 10, 5, 15))),
            # a 4 x 4 mm lens: 0.5 mm chamfers leave 3 % of its area, all in the corners (protective bevels: kept)
            "small_chamfered": ("CYLINDRICAL_LENS",
                                cylinder_lens(corner_box("chamfer", 0.5, -2, -2, 0, 2, 2, 3), radius=10.0)),
        }
        for name, (kind, part) in parts.items():
            with self.subTest(part=name):
                out = self.dir / f"{name}.json"
                summary = self.imported(self.step(name, part), "--material", self.glass, "--no-probe", "--out", out)
                self.assertEqual([e["kind"] for e in summary["elements"]["shown"]], [kind])
                code = "OUTLINE_APPROXIMATED" if kind == "CYLINDRICAL_LENS" else "OUTLINE_PAST_PART"
                self.assertIn(code, summary["warnings"])
                [element] = json.loads(out.with_name(f"{name}.cad-report.json").read_text())["elements"]
                outline_codes = [w["code"] for w in element["warnings"] if w["code"].startswith("OUTLINE_")]
                self.assertEqual(outline_codes, [code])  # one statement of the corners, not two
                self.assertNotIn("SURFACE_PAST_FACE", [w["code"] for w in element["warnings"]])
                [warning] = [w for w in element["warnings"] if w["code"] == code]
                self.assertGreater(warning["share"], 0.0)
                self.assertLessEqual(warning["share_counted"], optics.OUTLINE_GAP_LIMIT)
                model = json.loads(out.read_text())["optical_models"][0]["model"]
                self.assertEqual(model["edge_half_widths_mm"], ["2", "2"] if name == "small_chamfered" else ["10", "5"])

    def test_a_round_chamfered_lens_is_not_warned(self):
        summary = self.imported(DATA / "biconvex.step", "--material", self.glass, "--no-probe", "--out",
                                self.dir / "lens.json")
        self.assertEqual([e["kind"] for e in summary["elements"]["shown"]], ["LENS"])
        self.assertNotIn("OUTLINE_PAST_PART", summary["warnings"])
        self.assertNotIn("SURFACE_PAST_FACE", summary["warnings"])


@requires_ocp
@requires_engine
class WavelengthBindingTests(_Cad):
    def test_a_wavelength_without_a_probe_is_refused(self):
        lens = self.step("lens", round_lens())
        mirror = self.step("mirror", box(*FLAT_MIRROR))
        bench_path = write_json(self.dir / "bench.json", bench())
        for k, argv in enumerate(((lens, "--material", self.glass, "--no-probe"),
                                  (lens, "--material", self.glass, "--into", bench_path, "--position", "0,0,20"),
                                  (mirror, "--role", "mirror", "--reflect", f"B1={self.front_face(mirror)}"))):
            with self.subTest(argv=[str(a) for a in argv[1:]]):
                out = self.dir / f"w{k}.json"
                error = self.refused("BINDING_UNUSED", *argv, "--wavelength-nm", "632.8", "--out", out)
                self.assertEqual(error["option"], "--wavelength-nm")
                self.assert_nothing_written(out)
                self.imported(*argv, "--out", out)  # the same import without --wavelength-nm is valid
        # A lens gets its probe at that wavelength.
        out = self.dir / "lens.json"
        self.imported(lens, "--material", self.glass, "--wavelength-nm", "632.8", "--out", out)
        sources = [c["source_model"] for c in json.loads(out.read_text())["components"] if "source_model" in c]
        self.assertEqual([s["wavelength_nm"] for s in sources], [632.8])


class AsphereFitCheckTests(unittest.TestCase):
    """``_fit_face`` on a stub geometry that answers each meridian from a sag function ``z(x, y)``."""

    REACH = 8.0

    def fit(self, sag):
        class Meridians:
            def meridian(self, body, face_id, origin, axis, toward, radii):
                return [sag(r * toward[0], r * toward[1]) for r in radii]

        rim = [(self.REACH * math.cos(t), self.REACH * math.sin(t)) for t in (k * math.pi / 32 for k in range(64))]
        surface = Surface(kind="other", basis="NONE", source_type="B_SPLINE")
        face = Face("F1", surface, 1.0, (0.0, 0.0, 0.0), (0.0, 0.0, -1.0), tuple((x, y, sag(x, y)) for x, y in rim), 1)
        body = Body("B1", None, (), "SOLID", (face,), 1.0, 1.0, ((-8.0, -8.0, 0.0), (8.0, 8.0, 5.0)), (0.0, 0.0, 2.0))
        row = optics._Row("B1", optics.OpticalSurface(("F1",), surface, (0.0, 0.0, 0.0), (0.0, 0.0, -1.0), "fit"), 0.0,
                          (self.REACH, self.REACH))
        frame = optics._Frame((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        return optics._fit_face(body, row, frame, Meridians())

    @staticmethod
    def even_asphere(x, y, radius=20.0, conic=-0.5, a4=1e-5):
        r2 = x * x + y * y
        return r2 / (radius * (1.0 + math.sqrt(1.0 - (1.0 + conic) * r2 / radius ** 2))) + a4 * r2 * r2

    def test_a_tetrafoil_between_the_fitted_meridians_is_refused(self):
        def tetrafoil(x, y):  # zero on the eight fitted meridians (theta = k pi / 4), 0.8 mm at the rim between them
            r2 = x * x + y * y
            return self.even_asphere(x, y, conic=0.0, a4=0.0) + 2e-4 * r2 * r2 * math.sin(4.0 * math.atan2(y, x))

        with self.assertRaises(wc.WorkflowError) as caught:
            self.fit(tetrafoil)
        self.assertEqual(caught.exception.code, "OPTIC_NOT_ANALYTIC")
        self.assertGreater(caught.exception.details["fit"]["max_mm"], 0.5)

    def test_a_high_harmonic_is_not_hidden_between_the_check_meridians(self):
        def harmonic(x, y):  # zero on every multiple of 7.5 degrees, 8e-3 mm at r = 8 between them
            r2 = x * x + y * y
            return self.even_asphere(x, y, conic=0.0, a4=0.0) + 2e-6 * r2 * r2 * math.sin(24.0 * math.atan2(y, x))

        with self.assertRaises(wc.WorkflowError) as caught:
            self.fit(harmonic)
        self.assertEqual(caught.exception.code, "OPTIC_NOT_ANALYTIC")

    def test_a_steep_free_form_rectangle_is_refused_not_crashed(self):
        """A cylindrical sag (R 11) on a 24 x 8 mm face: the check meridians near the diagonal reach past the domain
        of the conic fitted to the eight meridians; refused OPTIC_NOT_ANALYTIC, never a math domain error."""
        half_x, half_y, radius = 12.0, 4.0, 11.0

        class Rectangle:
            def meridian(self, body, face_id, origin, axis, toward, radii):
                out = []
                for r in radii:
                    x, y = r * toward[0], r * toward[1]
                    out.append(None if abs(x) > half_x or abs(y) > half_y else radius - math.sqrt(max(radius ** 2 - x * x, 0.0)))
                return out

        surface = Surface(kind="other", basis="NONE", source_type="B_SPLINE")
        rim = tuple((x, y, 0.0) for x in (-half_x, half_x) for y in (-half_y, half_y))
        face = Face("F1", surface, 1.0, (0.0, 0.0, 0.0), (0.0, 0.0, -1.0), rim, 1)
        body = Body("B1", None, (), "SOLID", (face,), 1.0, 1.0, ((-12.0, -4.0, 0.0), (12.0, 4.0, 30.0)), (0.0, 0.0, 2.0))
        row = optics._Row("B1", optics.OpticalSurface(("F1",), surface, (0.0, 0.0, 0.0), (0.0, 0.0, -1.0), "fit"), 0.0,
                          (half_x, half_y))
        frame = optics._Frame((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        with self.assertRaises(wc.WorkflowError) as caught:
            optics._fit_face(body, row, frame, Rectangle())
        self.assertEqual(caught.exception.code, "OPTIC_NOT_ANALYTIC")

    def test_a_true_even_asphere_still_fits(self):
        fit = self.fit(self.even_asphere)
        self.assertLessEqual(fit.max_mm, optics.ASPHERE_FIT_LIMIT_MM)
        self.assertAlmostEqual(fit.radius_mm, 20.0, delta=1e-4)


if __name__ == "__main__":
    unittest.main()
