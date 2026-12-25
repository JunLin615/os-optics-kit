"""``cad import`` bindings: what the user binds to a body is honoured or refused, never dropped.

* a Project of mirrors only is a valid Project (it declares no material) and a bare mirror reflects a ray once added
  to a bench;
* ``--material``, ``--reflect`` and ``--body`` name bodies of the file: an unknown body, two different values for one
  body, or a binding the body's role never uses is refused with nothing written;
* a body bound to a material (or a mirrored face) whose geometry is no optic is not imported, never made opaque
  mechanics; the material without a body still leaves the mechanical parts of a mixed assembly mechanical;
* two different materials under one Project material id are refused;
* no output replaces an input (material file, catalog), even with ``--overwrite``.

The parts are built here with Open CASCADE (``OCP``) and written as STEP files in a temporary directory.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import unittest

from os_optics_kit import cad_tool
from tests.workflow_fixtures import TempDir, invoke, requires_engine

try:
    import OCP  # noqa: F401

    HAVE_OCP = True
except ImportError:  # pragma: no cover - the CAD backend is a kit dependency where it has wheels
    HAVE_OCP = False

requires_ocp = unittest.skipUnless(HAVE_OCP, "the CAD backend (OCP) is not installed")

# Lenses along +Z, first vertex at z = 0: a biconvex singlet and a cemented doublet (crown then flint).
LENS = {"r1": 50.0, "r2": -50.0, "ct": 5.0, "diameter": 25.4}
DOUBLET = {"r1": 60.0, "r2": -40.0, "r3": -150.0, "ct1": 6.0, "ct2": 2.5, "diameter": 25.4}
MIRROR = {"diameter": 25.4, "thickness": 6.0}
SPHERE_MIRROR_RADIUS = -200.0  # concave: centre on the +Z side the coated face looks into


def sag(radius, r):
    return radius - math.copysign(math.sqrt(radius * radius - r * r), radius)


# ------------------------------------------------------------------------------------------------------ parts (OCP)

def _pnt(x, y, z):
    from OCP.gp import gp_Pnt

    return gp_Pnt(float(x), float(y), float(z))


def _revolved(segments):
    """The solid turned about Z by a closed meridian profile in the XZ plane: ``("line", p, q)`` and ``("arc", p, m, q)``."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.GC import GC_MakeArcOfCircle
    from OCP.gp import gp_Ax1, gp_Dir
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    wire = BRepBuilderAPI_MakeWire()
    for kind, *points in segments:
        if kind == "line":
            edge = BRepBuilderAPI_MakeEdge(_pnt(*points[0]), _pnt(*points[1])).Edge()
        else:
            edge = BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(*(_pnt(*p) for p in points)).Value()).Edge()
        wire.Add(edge)
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
    shape = BRepPrimAPI_MakeRevol(face, gp_Ax1(_pnt(0, 0, 0), gp_Dir(0, 0, 1)), 2 * math.pi).Shape()
    return TopoDS.Solid(TopExp_Explorer(shape, TopAbs_SOLID).Current())


def _arc(radius, vertex_z, rim, reverse=False):
    points = [(0, 0, vertex_z), (rim / 2, 0, vertex_z + sag(radius, rim / 2)), (rim, 0, vertex_z + sag(radius, rim))]
    return ("arc", *(points[::-1] if reverse else points))


def singlet(r1, r2, front_z, ct, diameter):
    rim = diameter / 2
    z1, z2 = front_z + sag(r1, rim), front_z + ct + sag(r2, rim)
    return _revolved([_arc(r1, front_z, rim), ("line", (rim, 0, z1), (rim, 0, z2)), _arc(r2, front_z + ct, rim, True),
                      ("line", (0, 0, front_z + ct), (0, 0, front_z))])


def doublet_parts():
    d = DOUBLET
    return [singlet(d["r1"], d["r2"], 0.0, d["ct1"], d["diameter"]),
            singlet(d["r2"], d["r3"], d["ct1"], d["ct2"], d["diameter"])]


def mirror(radius=None):
    """A round mirror substrate: the coated face (plane, or a sphere of signed radius) has its vertex at the origin and
    faces +Z; the back face is the plane z = -thickness."""
    rim, t = MIRROR["diameter"] / 2, MIRROR["thickness"]
    edge = 0.0 if radius is None else sag(radius, rim)
    front = ("line", (0, 0, 0), (rim, 0, 0)) if radius is None else _arc(radius, 0.0, rim)
    return _revolved([front, ("line", (rim, 0, edge), (rim, 0, -t)), ("line", (rim, 0, -t), (0, 0, -t)),
                      ("line", (0, 0, -t), (0, 0, 0))])


def tube(z0=20.0):
    """A tube (no optic): outer radius 18, bore 15, from z0 to z0 + 10."""
    return _revolved([("line", (15, 0, z0), (18, 0, z0)), ("line", (18, 0, z0), (18, 0, z0 + 10)),
                      ("line", (18, 0, z0 + 10), (15, 0, z0 + 10)), ("line", (15, 0, z0 + 10), (15, 0, z0))])


def write_step(path: Path, solids) -> Path:
    from OCP.BRep import BRep_Builder
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    from OCP.TopoDS import TopoDS_Compound

    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    for solid in solids:
        builder.Add(compound, solid)
    writer = STEPControl_Writer()
    writer.Transfer(compound, STEPControl_AsIs)
    if writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError(f"could not write {path}")
    return path


# ---------------------------------------------------------------------------------------------------- materials

def material(material_id, index):
    return {"material_id": material_id, "display_name": f"Test glass {material_id}",
            "dispersion": {"kind": "CONSTANT_INDEX", "refractive_index": str(index)},
            "valid_band_nm": {"min_nm": "400", "max_nm": "1100", "status": "DECLARED"}}


def write_json(path: Path, document) -> Path:
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------------------- the bench

def bench() -> dict:
    """A collimated Gaussian beam along +Z from the origin, a plane 40 mm along +X from z = 50 (the beam folded by a
    45-degree mirror at z = 50) and a plane straight on at z = 100."""
    turn_to_x = [math.cos(math.pi / 4), 0.0, math.sin(math.pi / 4), 0.0]  # local +Z -> design +X
    return {
        "schema": "opensci.project", "project_schema_version": "2.0", "design_intent": "OPTICAL_SYSTEM",
        "components": [{
            "instance_id": "SRC", "optical_role": "source",
            "custom_part": {"custom_part_key": "SRC", "description": "test beam"},
            "nominal_pose": {"position_mm": [0.0, 0.0, 0.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]},
            "selected_parameters": [], "retained_dofs": [],
            "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": 632.8, "power_w": 0.001, "waist_radius_mm": 0.5,
                             "waist_position_mm": 0.0, "m2": 1.0, "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}}],
        "observations": [
            {"observation_id": "FOLDED", "pose": {"position_mm": [40.0, 0.0, 50.0], "quaternion_wxyz": turn_to_x},
             "aperture": {"shape": "circle", "radius_mm": 10.0}, "absorbing": True, "medium": "air"},
            {"observation_id": "STRAIGHT", "pose": {"position_mm": [0.0, 0.0, 100.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]},
             "aperture": {"shape": "circle", "radius_mm": 10.0}, "absorbing": True, "medium": "air"}],
        "targets": []}


def run(project: dict) -> dict:
    """Each observation plane's row of one Engine run (``total_power_W``, ``power_complete``, ``arrivals``)."""
    from os_optics.local import json_api

    answer = json_api.run_project(project, ray_data="summary")
    assert answer.get("ok"), answer.get("error")
    return {row["observation_id"]: row for row in answer["summary"]["observations"]}


@requires_ocp
@requires_engine
class CadImportBindingTests(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(TempDir())

    def cad(self, *argv):
        return invoke(cad_tool.main, [str(a) for a in argv])

    def refused(self, code, *argv):
        exit_code, summary, stderr = self.cad(*argv)
        self.assertEqual(exit_code, 4, stderr or summary)
        error = json.loads(stderr)["error"]
        self.assertEqual(error["code"], code, error)
        return error

    def step(self, name, *solids):
        return write_step(self.dir / f"{name}.step", solids)

    def assert_nothing_written(self, out: Path):
        self.assertFalse(out.exists())
        self.assertFalse(out.with_name(out.stem + ".cad-report.json").exists())

    # ---------------------------------------------------------------------------------------- mirrors

    def test_bare_plane_mirror_imports_alone_and_reflects_on_a_bench(self):
        step = self.step("plane_mirror", mirror())
        code, summary, stderr = self.cad("inspect", step)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(summary["body_count"], 1)
        front = self._front_face(step)

        out = self.dir / "mirror.json"
        code, summary, stderr = self.cad("import", step, "--role", "mirror", "--reflect", f"B1={front}", "--out", out)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(summary["status"], "IMPORTED")
        self.assertEqual([e["kind"] for e in summary["elements"]["shown"]], ["MIRROR"])
        project = json.loads(out.read_text())
        self.assertNotIn("model_materials", project)  # a Project of mirrors declares no material

        # The same mirror added to a bench at 45 degrees (coated face normal -> (1, 0, -1)/sqrt 2) folds +Z into +X.
        bench_path = write_json(self.dir / "bench.json", bench())
        folded = self.dir / "folded.json"
        turn = [math.cos(3 * math.pi / 8), 0.0, math.sin(3 * math.pi / 8), 0.0]
        code, summary, stderr = self.cad("import", step, "--role", "mirror", "--reflect", f"B1={front}", "--into", bench_path,
                                         "--position", "0,0,50", "--quaternion", ",".join(f"{c:.15f}" for c in turn),
                                         "--out", folded)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(summary["engine_check"], "FULL")
        planes = run(json.loads(folded.read_text()))
        self.assertAlmostEqual(planes["FOLDED"]["total_power_W"], 0.001, delta=1e-6)
        [hit] = planes["FOLDED"]["arrivals"]
        for got, want in zip(hit["position_mm"], (40.0, 0.0, 50.0)):
            self.assertAlmostEqual(got, want, delta=1e-6)
        self.assertEqual(planes["STRAIGHT"]["total_power_W"], 0.0)
        self.assertTrue(planes["STRAIGHT"]["power_complete"])

    def _front_face(self, step):
        """The id of the coated face: the plane facing +Z (the substrate's back faces -Z)."""
        from os_optics_kit.cad import assemble

        doc, _ = assemble.read_document(step, None)
        return next(f.face_id for f in doc.bodies[0].faces if f.surface.kind == "plane" and f.sample_normal[2] > 0.5)

    def test_bare_sphere_mirror_imports_alone_on_its_only_sphere_face(self):
        step = self.step("sphere_mirror", mirror(SPHERE_MIRROR_RADIUS))
        out = self.dir / "sphere.json"
        code, summary, stderr = self.cad("import", step, "--role", "mirror", "--out", out)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(summary["status"], "IMPORTED")
        project = json.loads(out.read_text())
        self.assertNotIn("model_materials", project)
        surface = project["optical_models"][0]["model"]["surfaces"][0]
        self.assertEqual(surface["traced"], "REFLECTED")

    # ---------------------------------------------------------------------------------------- body ids

    def test_material_for_a_body_the_doublet_does_not_have_is_refused(self):
        step = self.step("doublet", *doublet_parts())
        crown, flint = write_json(self.dir / "crown.json", material("CROWN", 1.5168)), \
            write_json(self.dir / "flint.json", material("FLINT", 1.6727))
        out = self.dir / "doublet.json"
        error = self.refused("BODY_NOT_FOUND", "import", step, "--material", crown, "--material", f"B22={flint}", "--out", out)
        self.assertEqual(error["body"], "B22")
        self.assert_nothing_written(out)
        # The intended binding imports the doublet with both glasses.
        code, summary, stderr = self.cad("import", step, "--material", crown, "--material", f"B2={flint}", "--out", out)
        self.assertEqual(code, 0, stderr)
        self.assertEqual([e["kind"] for e in summary["elements"]["shown"]], ["CEMENTED"])
        model = json.loads(out.read_text())["optical_models"][0]["model"]
        self.assertEqual(model["media"], ["CROWN", "FLINT"])

    def test_reflect_and_body_bindings_name_bodies_of_the_file(self):
        step = self.step("plane_mirror", mirror())
        out = self.dir / "m.json"
        self.refused("BODY_NOT_FOUND", "import", step, "--role", "mirror", "--reflect", "B2=F1", "--out", out)
        self.refused("BODY_NOT_FOUND", "import", step, "--body", "B3=mirror", "--out", out)
        self.assert_nothing_written(out)

    # ---------------------------------------------------------------------------------------- duplicates

    def test_conflicting_duplicate_bindings_are_refused_identical_ones_kept(self):
        step = self.step("doublet", *doublet_parts())
        crown, flint = write_json(self.dir / "crown.json", material("CROWN", 1.5168)), \
            write_json(self.dir / "flint.json", material("FLINT", 1.6727))
        out = self.dir / "d.json"
        self.refused("BINDING_CONFLICT", "import", step, "--material", crown, "--material", f"B2={flint}",
                     "--material", f"b2={crown}", "--out", out)
        self.refused("BINDING_CONFLICT", "import", step, "--material", crown, "--material", flint, "--out", out)
        self.refused("BINDING_CONFLICT", "import", step, "--material", crown, "--body", "B1=lens", "--body", "b1=mechanical",
                     "--out", out)
        mirror_step = self.step("plane_mirror", mirror())
        self.refused("BINDING_CONFLICT", "import", mirror_step, "--role", "mirror", "--reflect", "B1=F1", "--reflect", "b1=F3",
                     "--out", out)
        self.assert_nothing_written(out)
        code, _summary, stderr = self.cad("import", step, "--material", crown, "--material", f"B2={flint}",
                                          "--material", f"b2={flint}", "--body", "B1=lens", "--body", "b1=lens", "--out", out)
        self.assertEqual(code, 0, stderr)

    def test_two_names_of_one_glass_are_one_default_and_a_cemented_role_mismatch_is_stated(self):
        step = self.step("doublet", *doublet_parts())
        crown = write_json(self.dir / "crown.json", material("CROWN", 1.5168))
        copy = write_json(self.dir / "copy.json", material("CROWN", 1.5168))
        flint = write_json(self.dir / "flint.json", material("FLINT", 1.6727))
        out = self.dir / "d.json"
        code, summary, stderr = self.cad("import", step, "--material", crown, "--material", copy, "--material", f"B2={flint}",
                                         "--body", "B1=prism", "--body", "B2=window", "--out", out)
        self.assertEqual(code, 0, stderr)
        self.assertEqual([e["kind"] for e in summary["elements"]["shown"]], ["CEMENTED"])
        self.assertIn("ROLE_KIND_MISMATCH", summary["warnings"])  # the roles are not silently replaced by "lens"
        self.refused("BINDING_CONFLICT", "import", step, "--material", crown, "--material", flint, "--out", self.dir / "x.json")

    def test_a_usage_error_is_a_json_refusal(self):
        step = self.step("plane_mirror", mirror())
        error = self.refused("BAD_ARGUMENT", "import", step, "--role", "mirror", "--position", "1,0", "--out", self.dir / "u.json")
        self.assertIn("--position", error["message"])

    def test_two_materials_under_one_material_id_are_refused(self):
        step = self.step("doublet", *doublet_parts())
        crown = write_json(self.dir / "crown.json", material("GLASS", 1.5168))
        other = write_json(self.dir / "other.json", material("GLASS", 1.6727))
        same = write_json(self.dir / "same.json", material("GLASS", 1.5168))
        out = self.dir / "d.json"
        error = self.refused("MATERIAL_ID_CONFLICT", "import", step, "--material", crown, "--material", f"B2={other}", "--out", out)
        self.assertEqual(error["material_id"], "GLASS")
        self.assert_nothing_written(out)
        reserved = write_json(self.dir / "opaque.json", material("CAD_OPAQUE", 1.5))
        self.refused("MATERIAL_ID_CONFLICT", "import", step, "--material", reserved, "--out", out)
        # One material under two file names is one material.
        code, _summary, stderr = self.cad("import", step, "--material", crown, "--material", f"B2={same}", "--out", out)
        self.assertEqual(code, 0, stderr)
        self.assertEqual([m["material_id"] for m in json.loads(out.read_text())["model_materials"]], ["GLASS"])

    # ---------------------------------------------------------------------------------------- unused bindings

    def test_bindings_the_role_never_uses_are_refused(self):
        glass = write_json(self.dir / "glass.json", material("GLASS", 1.5168))
        mirror_step = self.step("plane_mirror", mirror())
        lens_step = self.step("lens_and_tube", singlet(LENS["r1"], LENS["r2"], 0.0, LENS["ct"], LENS["diameter"]), tube())
        out = self.dir / "u.json"
        for argv in (
                (mirror_step, "--role", "mirror", "--reflect", "B1=F1", "--material", f"B1={glass}"),
                (mirror_step, "--role", "mirror", "--reflect", "B1=F1", "--material", glass),
                (lens_step, "--material", glass, "--body", "B2=mechanical", "--material", f"B2={glass}"),
                (lens_step, "--material", glass, "--body", "B2=ignore", "--material", f"B2={glass}"),
                (lens_step, "--material", glass, "--body", "B2=mechanical", "--reflect", "B2=F1"),
                (lens_step, "--role", "mechanical", "--material", glass)):
            with self.subTest(argv=[str(a) for a in argv[1:]]):
                self.refused("BINDING_UNUSED", "import", *argv, "--out", out)
                self.assert_nothing_written(out)

    def test_a_mirrored_face_on_a_cemented_member_is_not_dropped(self):
        step = self.step("doublet", *doublet_parts())
        glass = write_json(self.dir / "glass.json", material("GLASS", 1.5168))
        out = self.dir / "d.json"
        error = self.refused("NOTHING_IMPORTED", "import", step, "--material", glass, "--reflect", "B2=F1", "--out", out)
        self.assertEqual([(b["body_id"], b["code"]) for b in error["bodies"]],
                         [("B1", "OPTIC_NOT_RECOGNIZED"), ("B2", "OPTIC_NOT_RECOGNIZED")])
        self.assertIn("--reflect B2=F1", error["bodies"][0]["message"])
        self.assert_nothing_written(out)

    # ---------------------------------------------------------------------------------------- never opaque

    def test_a_body_bound_to_glass_is_an_optic_or_refused_never_opaque(self):
        glass = write_json(self.dir / "glass.json", material("GLASS", 1.5168))
        lens = singlet(LENS["r1"], LENS["r2"], 0.0, LENS["ct"], LENS["diameter"])
        step = self.step("lens_and_tube", lens, tube())
        out = self.dir / "p.json"
        # B2 (the tube) bound to glass: not imported, the Project INCOMPLETE (exit 2), no opaque mechanics written.
        code, summary, stderr = self.cad("import", step, "--material", glass, "--material", f"B2={glass}", "--no-probe",
                                         "--out", out)
        self.assertEqual(code, 2, stderr or summary)
        self.assertEqual(summary["status"], "INCOMPLETE")
        self.assertEqual(summary["mechanics"]["total"], 0)
        self.assertEqual([(r["body_id"], r["code"]) for r in summary["not_imported"]["shown"]],
                         [("B2", "OPTIC_NOT_RECOGNIZED")])
        report = json.loads(out.with_name("p.cad-report.json").read_text())
        self.assertFalse(any(m["model_id"].endswith("MECH") for m in json.loads(out.read_text())["optical_models"]))
        self.assertFalse(report["bodies"][1]["imported"])
        # The file's only body bound to glass by the material without a body: nothing is imported, nothing written.
        tube_step = self.step("tube", tube())
        tube_out = self.dir / "tube.json"
        error = self.refused("NOTHING_IMPORTED", "import", tube_step, "--material", glass, "--out", tube_out)
        self.assertEqual(error["bodies"][0]["code"], "OPTIC_NOT_RECOGNIZED")
        self.assert_nothing_written(tube_out)
        # A mirrored face on a body auto would make mechanical: refused too.
        error = self.refused("NOTHING_IMPORTED", "import", tube_step, "--reflect", "B1=F1", "--out", tube_out)
        self.assertEqual(error["bodies"][0]["code"], "OPTIC_NOT_RECOGNIZED")

    def test_material_without_a_body_leaves_the_mechanics_of_a_mixed_assembly_mechanical(self):
        glass = write_json(self.dir / "glass.json", material("GLASS", 1.5168))
        step = self.step("lens_and_tube", singlet(LENS["r1"], LENS["r2"], 0.0, LENS["ct"], LENS["diameter"]), tube())
        out = self.dir / "p.json"
        code, summary, stderr = self.cad("import", step, "--material", glass, "--no-probe", "--out", out)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(summary["status"], "IMPORTED")
        self.assertEqual([e["kind"] for e in summary["elements"]["shown"]], ["LENS"])
        self.assertEqual([part["bodies"] for part in summary["mechanics"]["shown"]], [["B2"]])
        self.assertEqual(summary["warnings"], ["MATERIAL_NOT_APPLIED"])
        warning = next(w for w in json.loads(out.with_name("p.cad-report.json").read_text())["warnings"]
                       if w["code"] == "MATERIAL_NOT_APPLIED")
        self.assertEqual(warning["bodies"], ["B2"])

    # ---------------------------------------------------------------------------------------- inputs

    def test_no_output_replaces_a_material_or_catalog_input(self):
        step = self.step("lens", singlet(LENS["r1"], LENS["r2"], 0.0, LENS["ct"], LENS["diameter"]))
        glass = write_json(self.dir / "glass.json", material("GLASS", 1.5168))
        catalog = write_json(self.dir / "catalog.json", {"not": "read"})
        before = {p: digest(p) for p in (glass, catalog)}
        out = self.dir / "p.json"
        self.refused("OUTPUT_IS_INPUT", "import", step, "--material", glass, "--report", glass, "--out", out, "--overwrite")
        self.refused("OUTPUT_IS_INPUT", "import", step, "--material", f"B1={glass}", "--out", glass, "--overwrite")
        self.refused("OUTPUT_IS_INPUT", "import", step, "--material", glass, "--catalog", catalog, "--out", catalog,
                     "--overwrite")
        link = self.dir / "link.json"
        try:
            os.link(glass, link)
        except OSError:  # pragma: no cover - a file system without hard links
            link = None
        if link is not None:
            self.refused("OUTPUT_IS_INPUT", "import", step, "--material", glass, "--report", link, "--out", out, "--overwrite")
        self.assertEqual({p: digest(p) for p in (glass, catalog)}, before)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
