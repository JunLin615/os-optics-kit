"""Write the CAD test fixtures under tests/data/cad/ (STEP, IGES, STL) and their geometry in fixtures.json.

python scripts/cad_fixtures.py [--out tests/data/cad]

Every part is built here with Open CASCADE (the ``OCP`` package of ``os-optics-kit[cad]``), so the files are original
work under the repository's MIT licence. The output is deterministic: STEP headers carry the bare file name and a
fixed time stamp, IGES global sections a fixed date. ``fixtures.json`` states each file's exact geometry (millimetres,
the file's CAD frame) for the tests: optical axes, surface vertices, radii, centres, boxes.

Lenses are built along +Z with the first surface's vertex at the origin unless stated; a sphere radius is positive
when its centre lies on the +Z side of its vertex.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "tests" / "data" / "cad"
STAMP = "2026-01-01T00:00:00"
IGES_STAMP = "20260101.000000"
ORIGIN = "os-optics-kit scripts/cad_fixtures.py"

# Biconvex lens: R1 = +50, R2 = -50, centre thickness 5, diameter 25.4, 0.3 mm 45-degree chamfers on both rims.
BICONVEX = {"r1": 50.0, "r2": -50.0, "ct": 5.0, "diameter": 25.4, "chamfer": 0.3}
# Lens seated in the ring mount's counterbore: axial gap between the lens's back face and the mount's lip.
SEAT_GAP = 0.05
RING = {"outer_radius": 20.0, "bore_radius": 11.5, "counterbore_radius": 12.8, "counterbore_depth": 6.0,
        "length": 10.0, "hole_radius": 1.25, "hole_z": 3.0}
ASPHERE = {"radius": 20.0, "conic": -0.6, "a4": 2e-5, "a6": -1e-8, "ct": 6.0, "diameter": 20.0}


def sag(radius: float, r: float) -> float:
    """Sag of a sphere of signed radius ``radius`` at height ``r`` (positive toward +Z for a positive radius)."""
    return radius - math.copysign(math.sqrt(radius * radius - r * r), radius)


def asphere_sag(r: float) -> float:
    c = 1.0 / ASPHERE["radius"]
    k = ASPHERE["conic"]
    return (c * r * r / (1.0 + math.sqrt(1.0 - (1.0 + k) * c * c * r * r)) + ASPHERE["a4"] * r ** 4
            + ASPHERE["a6"] * r ** 6)


# --------------------------------------------------------------------------------------------------
# Shapes


def _pnt(x, y, z):
    from OCP.gp import gp_Pnt

    return gp_Pnt(float(x), float(y), float(z))


def _wire(segments):
    """A wire from segments ``("line", p, q)`` and ``("arc", p, mid, q)`` of (x, y, z) points."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.GC import GC_MakeArcOfCircle

    wire = BRepBuilderAPI_MakeWire()
    for kind, *points in segments:
        if kind == "line":
            edge = BRepBuilderAPI_MakeEdge(_pnt(*points[0]), _pnt(*points[1])).Edge()
        else:
            arc = GC_MakeArcOfCircle(*(_pnt(*p) for p in points)).Value()
            edge = BRepBuilderAPI_MakeEdge(arc).Edge()
        wire.Add(edge)
    return wire.Wire()


def _revolved(profile):
    """The solid swept by a closed profile in the XZ plane (x = radius >= 0) turned once about the Z axis."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.gp import gp_Ax1, gp_Dir

    face = BRepBuilderAPI_MakeFace(_wire(profile), True).Face()
    return _solid(BRepPrimAPI_MakeRevol(face, gp_Ax1(_pnt(0, 0, 0), gp_Dir(0, 0, 1)), 2 * math.pi).Shape())


def _solid(shape):
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    return TopoDS.Solid(explorer.Current())


def _arc(radius, vertex_z, r_end, reverse=False):
    """A meridian arc of a sphere (signed radius, vertex on the axis at ``vertex_z``) from the axis to ``r_end``."""
    points = [(0.0, 0.0, vertex_z), (r_end / 2, 0.0, vertex_z + sag(radius, r_end / 2)),
              (r_end, 0.0, vertex_z + sag(radius, r_end))]
    return ("arc", *(points[::-1] if reverse else points))


def singlet(r1, r2, ct, diameter, chamfer=0.0):
    """A rotational lens; a radius of ``None`` is a plane; ``chamfer``: 45-degree rim chamfers of that width."""
    rim = diameter / 2
    inner = rim - chamfer

    def surface(radius, vertex_z, reverse):
        if radius is None:
            points = [(0.0, 0.0, vertex_z), (inner, 0.0, vertex_z)]
            return ("line", *(points[::-1] if reverse else points)), vertex_z
        return _arc(radius, vertex_z, inner, reverse), vertex_z + sag(radius, inner)

    front, z1 = surface(r1, 0.0, False)
    back, z2 = surface(r2, ct, True)
    profile = [front]
    if chamfer:
        profile += [("line", (inner, 0, z1), (rim, 0, z1 + chamfer)),
                    ("line", (rim, 0, z1 + chamfer), (rim, 0, z2 - chamfer)),
                    ("line", (rim, 0, z2 - chamfer), (inner, 0, z2))]
    else:
        profile.append(("line", (rim, 0, z1), (rim, 0, z2)))
    profile += [back, ("line", (0, 0, ct), (0, 0, 0))]
    return _revolved(profile)


def mirror_substrate(radius, diameter, thickness):
    """A round mirror substrate: the coated face (plane, or a sphere of signed radius) has its vertex at the origin
    and faces +Z; the back face is the plane z = -thickness."""
    rim = diameter / 2
    edge = 0.0 if radius is None else sag(radius, rim)
    front = ("line", (0, 0, 0), (rim, 0, 0)) if radius is None else _arc(radius, 0.0, rim)
    return _revolved([front, ("line", (rim, 0, edge), (rim, 0, -thickness)),
                      ("line", (rim, 0, -thickness), (0, 0, -thickness)), ("line", (0, 0, -thickness), (0, 0, 0))])


def axicon(diameter, rim_length, base_angle_deg):
    """An axicon: flat back face at z = 0, a cylindrical rim to z = ``rim_length``, a cone to its apex on the axis."""
    rim = diameter / 2
    apex = rim_length + rim * math.tan(math.radians(base_angle_deg))
    return _revolved([("line", (0, 0, 0), (rim, 0, 0)), ("line", (rim, 0, 0), (rim, 0, rim_length)),
                      ("line", (rim, 0, rim_length), (0, 0, apex)), ("line", (0, 0, apex), (0, 0, 0))]), apex


def even_asphere():
    """A plano-convex even asphere, vertex at the origin: a spline meridian turned about Z, every face then converted
    exactly to a B-spline surface."""
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire,
                                    BRepBuilderAPI_NurbsConvert)
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.collections import HArray1_gp_Pnt
    from OCP.gp import gp_Ax1, gp_Dir, gp_Vec

    rim = ASPHERE["diameter"] / 2
    ct = ASPHERE["ct"]
    count = 81
    points = HArray1_gp_Pnt(1, count)
    for i in range(count):
        r = rim * i / (count - 1)
        points.SetValue(i + 1, _pnt(r, 0, asphere_sag(r)))
    interpolate = GeomAPI_Interpolate(points, False, 1e-9)
    interpolate.Load(gp_Vec(1, 0, 0), _slope(rim), True)
    interpolate.Perform()
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(interpolate.Curve()).Edge())
    z_rim = asphere_sag(rim)
    for p, q in (((rim, 0, z_rim), (rim, 0, ct)), ((rim, 0, ct), (0, 0, ct)), ((0, 0, ct), (0, 0, 0))):
        wire.Add(BRepBuilderAPI_MakeEdge(_pnt(*p), _pnt(*q)).Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
    solid = BRepPrimAPI_MakeRevol(face, gp_Ax1(_pnt(0, 0, 0), gp_Dir(0, 0, 1)), 2 * math.pi).Shape()
    return _solid(BRepBuilderAPI_NurbsConvert(solid, True).Shape())


def _slope(r):
    from OCP.gp import gp_Vec

    step = 1e-6
    return gp_Vec(1, 0, (asphere_sag(r + step) - asphere_sag(r - step)) / (2 * step))


def cylindrical_rectangular(radius, ct, length, height):
    """A rectangular plano-convex cylindrical lens: cylinder axis along X through (0, 0, radius), vertex line on the X
    axis, plane back face at z = ct, |x| <= length / 2, |y| <= height / 2."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    h = height / 2
    x = -length / 2
    s = sag(radius, h)
    wire = _wire([("arc", (x, -h, s), (x, 0, 0), (x, h, s)), ("line", (x, h, s), (x, h, ct)),
                  ("line", (x, h, ct), (x, -h, ct)), ("line", (x, -h, ct), (x, -h, s))])
    face = BRepBuilderAPI_MakeFace(wire, True).Face()
    return _solid(BRepPrimAPI_MakePrism(face, gp_Vec(length, 0, 0)).Shape())


def cylindrical_round(radius, ct, diameter):
    """A round plano-convex cylindrical lens: the disc |(x, y)| <= diameter / 2, 0 <= z <= ct, cut by the cylinder of
    axis X through (0, 0, radius)."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir

    disc = BRepPrimAPI_MakeCylinder(diameter / 2, ct).Shape()
    tool = BRepPrimAPI_MakeCylinder(gp_Ax2(_pnt(-diameter, 0, radius), gp_Dir(1, 0, 0)), radius, 2 * diameter).Shape()
    return _solid(BRepAlgoAPI_Common(disc, tool).Shape())


def prism(leg, height):
    """A right-angle prism: legs along +X and +Y from the origin, extruded along +Z."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    polygon = BRepBuilderAPI_MakePolygon(_pnt(0, 0, 0), _pnt(leg, 0, 0), _pnt(0, leg, 0), True)
    face = BRepBuilderAPI_MakeFace(polygon.Wire(), True).Face()
    return _solid(BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, height)).Shape())


def ring_mount():
    """A ring mount along +Z: front face z = 0 with a counterbore, a bore through the lip, one radial hole along +X."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir

    g = RING
    outer, bore, counter, depth, length = (g["outer_radius"], g["bore_radius"], g["counterbore_radius"],
                                           g["counterbore_depth"], g["length"])
    corners = [(counter, 0, 0), (outer, 0, 0), (outer, 0, length), (bore, 0, length), (bore, 0, depth),
               (counter, 0, depth)]
    ring = _revolved([("line", corners[i], corners[(i + 1) % len(corners)]) for i in range(len(corners))])
    hole = BRepPrimAPI_MakeCylinder(gp_Ax2(_pnt(counter - 1.0, 0, g["hole_z"]), gp_Dir(1, 0, 0)), g["hole_radius"],
                                    outer - counter + 2.0).Shape()
    return _solid(BRepAlgoAPI_Cut(ring, hole).Shape())


def tube(outer, inner, length):
    corners = [(inner, 0, 0), (outer, 0, 0), (outer, 0, length), (inner, 0, length)]
    return _revolved([("line", corners[i], corners[(i + 1) % 4]) for i in range(4)])


def _box(dx, dy, dz, at=(0.0, 0.0, 0.0)):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    return BRepPrimAPI_MakeBox(_pnt(*at), dx, dy, dz).Shape()


def _shells(shape):
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer

    found = []
    explorer = TopExp_Explorer(shape, TopAbs_SHELL)
    while explorer.More():
        found.append(explorer.Current())
        explorer.Next()
    return found


def open_box(size):
    """The shell of a cube of edge ``size`` at the origin without its top face (z = size)."""
    from OCP.BRep import BRep_Builder
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Shell
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    explorer = TopExp_Explorer(_box(size, size, size), TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        plane = BRepAdaptor_Surface(face).Plane()
        if not (abs(plane.Axis().Direction().Z()) > 0.5 and plane.Location().Z() > size / 2):
            builder.Add(shell, face)
        explorer.Next()
    return shell


def _compound(shapes):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def _trsf(rotation=None, translation=(0.0, 0.0, 0.0)):
    """A rigid transformation: ``rotation`` = (axis, angle in degrees) about the origin, then ``translation``."""
    from OCP.gp import gp_Ax1, gp_Dir, gp_Trsf, gp_Vec

    trsf = gp_Trsf()
    if rotation:
        axis, angle = rotation
        trsf.SetRotation(gp_Ax1(_pnt(0, 0, 0), gp_Dir(*axis)), math.radians(angle))
    move = gp_Trsf()
    move.SetTranslation(gp_Vec(*translation))
    return move.Multiplied(trsf)


def _apply(trsf, point):
    p = _pnt(*point).Transformed(trsf)
    return [_round(p.X()), _round(p.Y()), _round(p.Z())]


def _turn(trsf, direction):
    from OCP.gp import gp_Dir

    d = gp_Dir(*direction).Transformed(trsf)
    return [_round(d.X()), _round(d.Y()), _round(d.Z())]


def _round(value):
    return round(value, 12) + 0.0


# --------------------------------------------------------------------------------------------------
# Writers


class Document:
    """An XCAF document: named parts, assemblies of located components, optional STEP material names."""

    def __init__(self):
        from OCP.TCollection import TCollection_ExtendedString
        from OCP.TDocStd import TDocStd_Document
        from OCP.XCAFDoc import XCAFDoc_DocumentTool

        self.doc = TDocStd_Document(TCollection_ExtendedString("XmlXCAF"))
        XCAFDoc_DocumentTool.SetLengthUnit_s(self.doc, 0.001)  # the document's unit, in metres: millimetres
        self.shapes = XCAFDoc_DocumentTool.ShapeTool_s(self.doc.Main())
        self.materials = XCAFDoc_DocumentTool.MaterialTool_s(self.doc.Main())

    def part(self, name, shape, material=None):
        from OCP.TCollection import TCollection_HAsciiString

        label = self.shapes.AddShape(shape, False)
        _name(label, name)
        if material:
            text = TCollection_HAsciiString
            self.materials.SetMaterial(label, text(material), text(""), 0.0, text(""), text(""))
        return label

    def assembly(self, name, components):
        """``components``: (label, gp_Trsf) pairs."""
        from OCP.TopLoc import TopLoc_Location

        label = self.shapes.NewShape()
        _name(label, name)
        for part, trsf in components:
            self.shapes.AddComponent(label, part, TopLoc_Location(trsf))
        self.shapes.UpdateAssemblies()
        return label


def _name(label, name):
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name

    TDataStd_Name.Set_s(label, TCollection_ExtendedString(name))


def write_step(path: Path, document: Document, unit="MM", shells=False):
    """STEP AP214 of the document in ``unit`` (MM, CM, INCH); ``shells``: shell-based surface models, no solids."""
    from OCP.APIHeaderSection import APIHeaderSection_MakeHeader
    from OCP.Interface import Interface_Static
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_ShellBasedSurfaceModel
    from OCP.TCollection import TCollection_HAsciiString

    Interface_Static.SetCVal_s("write.step.schema", "AP214IS")
    Interface_Static.SetCVal_s("write.step.unit", unit)
    writer = STEPCAFControl_Writer()
    writer.SetNameMode(True)
    writer.SetMaterialMode(True)
    writer.Transfer(document.doc, STEPControl_ShellBasedSurfaceModel if shells else STEPControl_AsIs)
    header = APIHeaderSection_MakeHeader(writer.ChangeWriter().Model())
    header.SetName(TCollection_HAsciiString(path.name))
    header.SetTimeStamp(TCollection_HAsciiString(STAMP))
    header.SetAuthorValue(1, TCollection_HAsciiString("os-optics-kit"))
    header.SetOrganizationValue(1, TCollection_HAsciiString("os-optics-kit"))
    header.SetOriginatingSystem(TCollection_HAsciiString(ORIGIN))
    header.SetAuthorisation(TCollection_HAsciiString("MIT"))
    _check(writer.Write(str(path)), path)


def write_iges(path: Path, shape, brep_mode: int, unit="MM", name=None):
    """IGES 5.3 of one shape in ``unit`` (MM, INCH): ``brep_mode`` 0 = trimmed faces (type 144), 1 = B-Rep solid
    (type 186)."""
    from OCP.IGESCAFControl import IGESCAFControl_Writer
    from OCP.Interface import Interface_Static
    from OCP.TCollection import TCollection_HAsciiString

    document = Document()
    document.part(name or path.stem.upper(), shape)
    IGESCAFControl_Writer()  # defines the IGES parameters, which a writer reads when it is made
    Interface_Static.SetIVal_s("write.iges.brep.mode", brep_mode)
    Interface_Static.SetCVal_s("write.iges.unit", unit)
    writer = IGESCAFControl_Writer()
    writer.SetNameMode(True)
    writer.Transfer(document.doc)
    model = writer.Model()
    section = model.GlobalSection()
    section.SetFileName(TCollection_HAsciiString(path.name))
    section.SetDate(TCollection_HAsciiString(IGES_STAMP))
    section.SetSendName(TCollection_HAsciiString("os-optics-kit"))
    section.SetAuthorName(TCollection_HAsciiString(ORIGIN))
    section.SetCompanyName(TCollection_HAsciiString("os-optics-kit"))
    model.SetGlobalSection(section)
    _check(writer.Write(str(path)), path)
    # the writer stamps the last-change date with the clock; fix it (same length, so the columns stay)
    text = path.read_text(encoding="ascii")
    path.write_text(re.sub(r"15H\d{8}\.\d{6}(?=,;)", "15H" + IGES_STAMP, text), encoding="ascii", newline="")


def write_stl(path: Path, shape, ascii_mode: bool, deflection: float):
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.StlAPI import StlAPI_Writer

    BRepMesh_IncrementalMesh(shape, deflection, False, 0.35, False)
    writer = StlAPI_Writer()
    writer.ASCIIMode = ascii_mode
    _check(writer.Write(shape, str(path)), path)


def _check(status, path):
    from OCP.IFSelect import IFSelect_RetDone

    if status is not True and status != IFSelect_RetDone:
        raise SystemExit(f"could not write {path.name}: {status}")


# --------------------------------------------------------------------------------------------------
# Fixtures


def lens_record(name, surfaces, axis=(0.0, 0.0, 1.0), trsf=None, **extra):
    """A body of fixtures.json: name, optical axis, optical surfaces in order along the axis, in the CAD frame."""
    from OCP.gp import gp_Trsf

    trsf = trsf or gp_Trsf()
    rows = []
    for surface in surfaces:
        row = dict(surface)
        for key in ("vertex", "centre", "apex"):
            if key in row:
                row[key] = _apply(trsf, row[key])
        if "normal" in row:
            row["normal"] = _turn(trsf, row["normal"])
        rows.append(row)
    return {"name": name, "kind": "SOLID", "axis": _turn(trsf, axis), "surfaces": rows, **extra}


def sphere_row(radius, vertex_z):
    return {"kind": "sphere", "radius_mm": radius, "vertex": [0.0, 0.0, vertex_z],
            "centre": [0.0, 0.0, vertex_z + radius]}


def plane_row(vertex_z, normal_z):
    return {"kind": "plane", "vertex": [0.0, 0.0, vertex_z], "normal": [0.0, 0.0, normal_z]}


def build(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    files: dict[str, dict] = {}
    b = BICONVEX
    rim = b["diameter"] / 2

    lens = singlet(b["r1"], b["r2"], b["ct"], b["diameter"], b["chamfer"])
    doc = Document()
    doc.part("BICONVEX", lens, material="N-BK7")
    write_step(out / "biconvex.step", doc)
    files["biconvex.step"] = {
        "format": "STEP", "unit": "mm", "file_material": "N-BK7",
        "bodies": [lens_record("BICONVEX", [sphere_row(b["r1"], 0.0), sphere_row(b["r2"], b["ct"])],
                               diameter=b["diameter"], center_thickness=b["ct"], chamfer=b["chamfer"],
                               chamfer_cones=2, box_mm=[[-rim, -rim, 0.0], [rim, rim, b["ct"]]])]}

    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert

    pcx = _solid(BRepBuilderAPI_NurbsConvert(singlet(50.0, None, 4.0, 25.4), True).Shape())
    doc = Document()
    doc.part("PLANO_CONVEX_BSPLINE", pcx)
    write_step(out / "plano_convex_bspline.step", doc)
    files["plano_convex_bspline.step"] = {
        "format": "STEP", "unit": "mm", "note": "every face is a B-spline surface (the sphere, the plane, the rim)",
        "bodies": [lens_record("PLANO_CONVEX_BSPLINE", [sphere_row(50.0, 0.0), plane_row(4.0, 1.0)],
                               diameter=25.4, center_thickness=4.0)]}

    write_iges(out / "meniscus_faces.igs", singlet(30.0, 60.0, 4.0, 20.0), 0, name="MENISCUS")
    files["meniscus_faces.igs"] = {
        "format": "IGES", "unit": "mm", "iges_brep_mode": 0, "note": "trimmed faces only: the reader sews them",
        "bodies": [lens_record("MENISCUS", [sphere_row(30.0, 0.0), sphere_row(60.0, 4.0)], kind="CLOSED_SHELL",
                               diameter=20.0, center_thickness=4.0)]}

    write_iges(out / "plano_concave_brep.igs", singlet(-40.0, None, 2.0, 20.0), 1, name="PLANO_CONCAVE")
    files["plano_concave_brep.igs"] = {
        "format": "IGES", "unit": "mm", "iges_brep_mode": 1,
        "bodies": [lens_record("PLANO_CONCAVE", [sphere_row(-40.0, 0.0), plane_row(2.0, 1.0)], diameter=20.0,
                               center_thickness=2.0)]}

    doc = Document()
    doc.part("CYLINDRICAL_RECT", cylindrical_rectangular(20.0, 4.0, 20.0, 10.0))
    write_step(out / "cylindrical_rectangular.step", doc)
    files["cylindrical_rectangular.step"] = {
        "format": "STEP", "unit": "mm",
        "bodies": [{"name": "CYLINDRICAL_RECT", "kind": "SOLID", "axis": [0.0, 0.0, 1.0],
                    "surfaces": [{"kind": "cylinder", "radius_mm": 20.0, "axis_point": [0.0, 0.0, 20.0],
                                  "cylinder_axis": [1.0, 0.0, 0.0], "vertex": [0.0, 0.0, 0.0]},
                                 plane_row(4.0, 1.0)],
                    "box_mm": [[-10.0, -5.0, 0.0], [10.0, 5.0, 4.0]]}]}

    doc = Document()
    doc.part("CYLINDRICAL_ROUND", cylindrical_round(15.0, 4.0, 12.7))
    write_step(out / "cylindrical_round.step", doc)
    files["cylindrical_round.step"] = {
        "format": "STEP", "unit": "mm",
        "bodies": [{"name": "CYLINDRICAL_ROUND", "kind": "SOLID", "axis": [0.0, 0.0, 1.0], "diameter": 12.7,
                    "surfaces": [{"kind": "cylinder", "radius_mm": 15.0, "axis_point": [0.0, 0.0, 15.0],
                                  "cylinder_axis": [1.0, 0.0, 0.0], "vertex": [0.0, 0.0, 0.0]},
                                 plane_row(4.0, 1.0)]}]}

    # cemented doublet: both parts turned so their axes run along +X, then moved
    turn = ((0.0, 1.0, 0.0), 90.0)
    crown_at = _trsf(turn, (20.0, 5.0, -3.0))
    flint_at = _trsf(turn, (26.0, 5.0, -3.0))
    doc = Document()
    crown = doc.part("CROWN", singlet(40.0, -30.0, 6.0, 25.4))
    flint = doc.part("FLINT", singlet(-30.0, -120.0, 2.5, 25.4))
    doc.assembly("DOUBLET", [(crown, crown_at), (flint, flint_at)])
    write_step(out / "cemented_doublet.step", doc)
    files["cemented_doublet.step"] = {
        "format": "STEP", "unit": "mm", "assembly": "DOUBLET",
        "bodies": [lens_record("CROWN", [sphere_row(40.0, 0.0), sphere_row(-30.0, 6.0)], trsf=crown_at,
                               path=["DOUBLET", "CROWN"], diameter=25.4, center_thickness=6.0),
                   lens_record("FLINT", [sphere_row(-30.0, 0.0), sphere_row(-120.0, 2.5)], trsf=flint_at,
                               path=["DOUBLET", "FLINT"], diameter=25.4, center_thickness=2.5)]}

    shape, apex = axicon(25.4, 3.0, 10.0)
    doc = Document()
    doc.part("AXICON", shape)
    write_step(out / "axicon.step", doc)
    files["axicon.step"] = {
        "format": "STEP", "unit": "mm",
        "bodies": [lens_record("AXICON", [plane_row(0.0, -1.0),
                                          {"kind": "cone", "apex": [0.0, 0.0, apex], "semi_angle_deg": 80.0,
                                           "base_angle_deg": 10.0}],
                               diameter=25.4, rim_length=3.0)]}

    doc = Document()
    doc.part("EVEN_ASPHERE", even_asphere())
    write_step(out / "even_asphere.step", doc)
    a = ASPHERE
    files["even_asphere.step"] = {
        "format": "STEP", "unit": "mm",
        "note": "every face is a B-spline surface; sag z(r) = c r^2 / (1 + sqrt(1 - (1 + k) c^2 r^2)) + a4 r^4 + a6 r^6, c = 1 / radius_mm",
        "bodies": [lens_record("EVEN_ASPHERE", [{"kind": "asphere", "vertex": [0.0, 0.0, 0.0], "radius_mm": a["radius"],
                                                 "conic": a["conic"], "a4": a["a4"], "a6": a["a6"]},
                                                plane_row(a["ct"], 1.0)],
                               diameter=a["diameter"], center_thickness=a["ct"])]}

    doc = Document()
    doc.part("FLAT_MIRROR", mirror_substrate(None, 25.4, 6.0))
    write_step(out / "flat_mirror.step", doc)
    files["flat_mirror.step"] = {
        "format": "STEP", "unit": "mm",
        "bodies": [lens_record("FLAT_MIRROR", [plane_row(0.0, 1.0)], diameter=25.4, thickness=6.0,
                               box_mm=[[-12.7, -12.7, -6.0], [12.7, 12.7, 0.0]])]}

    doc = Document()
    doc.part("CONCAVE_MIRROR", mirror_substrate(100.0, 25.4, 6.0))
    write_step(out / "concave_mirror.step", doc)
    files["concave_mirror.step"] = {
        "format": "STEP", "unit": "mm", "note": "the coated face is concave: its centre is on the +Z side",
        "bodies": [lens_record("CONCAVE_MIRROR", [sphere_row(100.0, 0.0)], diameter=25.4, thickness=6.0)]}

    doc = Document()
    doc.part("RIGHT_ANGLE_PRISM", prism(10.0, 10.0))
    write_step(out / "right_angle_prism.step", doc)
    files["right_angle_prism.step"] = {
        "format": "STEP", "unit": "mm",
        "bodies": [{"name": "RIGHT_ANGLE_PRISM", "kind": "SOLID", "faces": 5, "volume_mm3": 500.0,
                    "box_mm": [[0.0, 0.0, 0.0], [10.0, 10.0, 10.0]]}]}

    g = RING
    ring = ring_mount()
    ring_box = [[-g["outer_radius"], -g["outer_radius"], 0.0], [g["outer_radius"], g["outer_radius"], g["length"]]]
    ring_record = {"name": "RING_MOUNT", "kind": "SOLID", "box_mm": ring_box, **g,
                   "cylinders": [g["outer_radius"], g["bore_radius"], g["counterbore_radius"], g["hole_radius"]]}
    for unit, name in (("MM", "ring_mount.step"), ("CM", "ring_mount_cm.step"), ("INCH", "ring_mount_inch.step")):
        doc = Document()
        doc.part("RING_MOUNT", ring)
        write_step(out / name, doc, unit=unit)
        files[name] = {"format": "STEP", "unit": {"MM": "mm", "CM": "cm", "INCH": "in"}[unit],
                       "bodies": [ring_record]}

    # the lens seated in the mount's counterbore; the pair turned (axis -> -Y) and moved in the bench
    seat = g["counterbore_depth"] - SEAT_GAP - (b["ct"] - sag(-b["r2"], g["bore_radius"]))
    seated = _trsf(None, (0.0, 0.0, seat))
    placed = _trsf(((1.0, 0.0, 0.0), 90.0), (100.0, 50.0, 25.0))
    doc = Document()
    mount = doc.part("RING_MOUNT", ring)
    lens_part = doc.part("BICONVEX", lens)
    pair = doc.assembly("LENS_IN_MOUNT", [(mount, _trsf()), (lens_part, seated)])
    doc.assembly("BENCH", [(pair, placed)])
    write_step(out / "lens_in_mount.step", doc)
    both = placed.Multiplied(seated)
    files["lens_in_mount.step"] = {
        "format": "STEP", "unit": "mm", "assembly": "BENCH",
        "note": "the lens sits in the counterbore, SEAT_GAP from the lip; the pair is turned 90 degrees about X and "
                "moved to (100, 50, 25)",
        "bodies": [{"name": "RING_MOUNT", "kind": "SOLID", "path": ["BENCH", "LENS_IN_MOUNT", "RING_MOUNT"],
                    "axis": _turn(placed, (0, 0, 1)), "front_centre": _apply(placed, (0, 0, 0))},
                   lens_record("BICONVEX", [sphere_row(b["r1"], 0.0), sphere_row(b["r2"], b["ct"])], trsf=both,
                               path=["BENCH", "LENS_IN_MOUNT", "BICONVEX"], diameter=b["diameter"],
                               center_thickness=b["ct"], seat_z=_round(seat), seat_gap=SEAT_GAP)]}

    write_iges(out / "tube_inch.igs", tube(10.0, 8.0, 30.0), 1, unit="INCH", name="TUBE")
    files["tube_inch.igs"] = {
        "format": "IGES", "unit": "in", "iges_brep_mode": 1,
        "bodies": [{"name": "TUBE", "kind": "SOLID", "outer_radius": 10.0, "inner_radius": 8.0, "length": 30.0,
                    "volume_mm3": _round(math.pi * (100.0 - 64.0) * 30.0),
                    "box_mm": [[-10.0, -10.0, 0.0], [10.0, 10.0, 30.0]]}]}

    plate = singlet(None, None, 3.0, 20.0)
    moved_prism = _moved(prism(10.0, 10.0), (30.0, 0.0, 0.0))
    doc = Document()
    doc.part("PLATE", _shells(plate)[0])
    doc.part("PRISM", _shells(moved_prism)[0])
    write_step(out / "closed_shells.step", doc, shells=True)
    files["closed_shells.step"] = {
        "format": "STEP", "unit": "mm", "note": "shell-based surface models: closed shells, no solids",
        "bodies": [{"name": "PLATE", "kind": "CLOSED_SHELL", "volume_mm3": _round(math.pi * 100.0 * 3.0),
                    "box_mm": [[-10.0, -10.0, 0.0], [10.0, 10.0, 3.0]]},
                   {"name": "PRISM", "kind": "CLOSED_SHELL", "volume_mm3": 500.0,
                    "box_mm": [[30.0, 0.0, 0.0], [40.0, 10.0, 10.0]]}]}

    doc = Document()
    doc.part("OPEN_BOX", open_box(10.0))
    write_step(out / "open_shell.step", doc, shells=True)
    files["open_shell.step"] = {
        "format": "STEP", "unit": "mm", "note": "a cube's shell without its top face",
        "bodies": [{"name": "OPEN_BOX", "kind": "OPEN_SHELL", "faces": 5, "box_mm": [[0.0, 0.0, 0.0],
                                                                                    [10.0, 10.0, 10.0]]}]}

    # opaque parts for the mechanics importer: three pairs of boxes, 50 mm apart, touching on a face, overlapping, and
    # touching along an edge
    doc = Document()
    records = []
    for name, at, size in (("FACE_A", (0.0, 0.0, 0.0), (10.0, 10.0, 10.0)), ("FACE_B", (10.0, 0.0, 0.0), (10.0, 10.0, 10.0)),
                           ("OVER_A", (50.0, 0.0, 0.0), (10.0, 10.0, 10.0)), ("OVER_B", (55.0, 2.0, 2.0), (10.0, 6.0, 6.0)),
                           ("EDGE_A", (100.0, 0.0, 0.0), (10.0, 10.0, 10.0)), ("EDGE_B", (110.0, 10.0, 0.0), (10.0, 10.0, 10.0))):
        doc.part(name, _box(*size, at=at))
        records.append({"name": name, "kind": "SOLID", "volume_mm3": _round(size[0] * size[1] * size[2]),
                        "box_mm": [list(at), [a + d for a, d in zip(at, size)]]})
    write_step(out / "mechanics.step", doc)
    files["mechanics.step"] = {
        "format": "STEP", "unit": "mm", "note": "FACE_A and FACE_B share a face, OVER_B reaches 5 mm into OVER_A, EDGE_A "
                                                "and EDGE_B share an edge; the unions' volumes in union_volumes_mm3",
        "union_volumes_mm3": {"FACE": 2000.0, "OVER": 1180.0}, "bodies": records}

    for name, ascii_mode in (("ring_mount_ascii.stl", True), ("ring_mount_binary.stl", False)):
        write_stl(out / name, ring_mount(), ascii_mode, 0.2)
        files[name] = {"format": "STL", "unit": None, "ascii": ascii_mode, "deflection_mm": 0.2,
                       "bodies": [{"name": None, "kind": "MESH", "box_mm": ring_box}]}

    _optics_fixtures(out, files)

    truth = {"schema": "os-optics-kit.cad-fixtures", "generator": "scripts/cad_fixtures.py",
             "conventions": "millimetres, CAD frame; sphere radius_mm > 0 when the centre is on the +axis side of the "
                            "vertex; surfaces listed in order along the axis",
             "files": files}
    (out / "fixtures.json").write_text(json.dumps(truth, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return truth


def _moved(shape, translation):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform

    return _solid(BRepBuilderAPI_Transform(shape, _trsf(None, translation), True).Shape())


def _bspline_curve(points):
    """The cubic B-spline curve through (x, y, z) points."""
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.collections import HArray1_gp_Pnt

    array = HArray1_gp_Pnt(1, len(points))
    for i, p in enumerate(points):
        array.SetValue(i + 1, _pnt(*p))
    interpolate = GeomAPI_Interpolate(array, False, 1e-9)
    interpolate.Perform()
    return interpolate.Curve()


def bspline_cylindrical(radius, ct, length, height):
    """A rectangular plano-convex cylindrical lens like ``cylindrical_rectangular`` whose convex face lies on a cubic
    B-spline surface (linear along the cylinder axis X) that runs past the face: the spline follows the circle for
    |y| <= height / 2 and a smooth cubic continuation of it beyond, to |y| = 1.8 height / 2; the face uses the circular
    span only (within about 6e-6 mm of the circle). Open CASCADE's canonical recognition misses such a face; vendor
    files carry them."""
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeSolid,
                                    BRepBuilderAPI_MakeWire, BRepBuilderAPI_Sewing)
    from OCP.Geom import Geom_BSplineSurface
    from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.collections import Array1_double, Array1_int, Array2_gp_Pnt
    from OCP.gp import gp_Vec

    h = height / 2
    s = sag(radius, h)
    q = math.sqrt(radius * radius - h * h)
    slope = h / q
    points = []
    for i in range(41):
        y = -1.8 * h + 3.6 * h * i / 40
        d = abs(y) - h
        z = sag(radius, y) if d <= 0 else s + slope * d + radius ** 2 / (2 * q ** 3) * d * d + radius ** 2 * h / (
            2 * q ** 5) * d ** 3
        points.append((0.0, y, z))
    curve = _bspline_curve(points)
    poles = Array2_gp_Pnt(1, curve.NbPoles(), 1, 2)
    for i in range(1, curve.NbPoles() + 1):
        p = curve.Pole(i)
        poles.SetValue(i, 1, _pnt(-length / 2, p.Y(), p.Z()))
        poles.SetValue(i, 2, _pnt(length / 2, p.Y(), p.Z()))
    u_knots, u_mults = Array1_double(1, curve.NbKnots()), Array1_int(1, curve.NbKnots())
    for i in range(1, curve.NbKnots() + 1):
        u_knots.SetValue(i, curve.Knot(i))
        u_mults.SetValue(i, curve.Multiplicity(i))
    v_knots, v_mults = Array1_double(1, 2), Array1_int(1, 2)
    for i, knot in ((1, 0.0), (2, 1.0)):
        v_knots.SetValue(i, knot)
        v_mults.SetValue(i, 2)
    surface = Geom_BSplineSurface(poles, u_knots, v_knots, u_mults, v_mults, curve.Degree(), 1)
    u0, u1 = (GeomAPI_ProjectPointOnCurve(_pnt(0, y, s), curve).LowerDistanceParameter() for y in (-h, h))
    faces = [BRepBuilderAPI_MakeFace(surface, u0, u1, 0.0, 1.0, 1e-7).Face()]
    (ya, za), (yb, zb) = ((p.Y(), p.Z()) for p in (curve.Value(u0), curve.Value(u1)))  # the face's straight edges
    for x in (-length / 2, length / 2):
        wire = BRepBuilderAPI_MakeWire()
        wire.Add(BRepBuilderAPI_MakeEdge(curve.Translated(gp_Vec(x, 0, 0)), u0, u1).Edge())
        wire.Add(_wire([("line", (x, yb, zb), (x, yb, ct)), ("line", (x, yb, ct), (x, ya, ct)),
                        ("line", (x, ya, ct), (x, ya, za))]))
        faces.append(BRepBuilderAPI_MakeFace(wire.Wire(), True).Face())
    x0, x1 = -length / 2, length / 2
    for quad in (((x0, yb, zb), (x1, yb, zb), (x1, yb, ct), (x0, yb, ct)),
                 ((x0, ya, za), (x1, ya, za), (x1, ya, ct), (x0, ya, ct)),
                 ((x0, ya, ct), (x1, ya, ct), (x1, yb, ct), (x0, yb, ct))):
        faces.append(BRepBuilderAPI_MakeFace(_wire([("line", quad[k], quad[(k + 1) % 4]) for k in range(4)]), True).Face())
    sewing = BRepBuilderAPI_Sewing(1e-6)
    for face in faces:
        sewing.Add(face)
    sewing.Perform()
    shell = TopoDS.Shell(TopExp_Explorer(sewing.SewedShape(), TopAbs_SHELL).Current())
    return _oriented(BRepBuilderAPI_MakeSolid(shell).Solid())


def _oriented(solid):
    """The solid with its shell oriented outward."""
    from OCP.ShapeFix import ShapeFix_Solid
    from OCP.TopoDS import TopoDS

    fix = ShapeFix_Solid(solid)
    fix.Perform()
    return TopoDS.Solid(fix.Solid())


def asphere_from_rim():
    """The plano-convex even asphere of ``even_asphere`` with its spline meridian running from the rim to the vertex, so
    the converted B-spline surface has its pole (a singular point) at the vertex at the end of its meridian
    parameter, as vendor files have; there Open CASCADE's normal is defined but points sideways."""
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire,
                                    BRepBuilderAPI_NurbsConvert)
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.collections import HArray1_gp_Pnt
    from OCP.gp import gp_Ax1, gp_Dir, gp_Vec

    rim = ASPHERE["diameter"] / 2
    ct = ASPHERE["ct"]
    count = 41
    points = HArray1_gp_Pnt(1, count)
    for i in range(count):
        r = rim * (count - 1 - i) / (count - 1)
        points.SetValue(i + 1, _pnt(r, 0, asphere_sag(r)))
    interpolate = GeomAPI_Interpolate(points, False, 1e-9)
    interpolate.Load(_slope(rim).Reversed(), gp_Vec(-1, 0, 0), True)
    interpolate.Perform()
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(interpolate.Curve()).Edge())
    wire.Add(_wire([("line", (0, 0, 0), (0, 0, ct)), ("line", (0, 0, ct), (rim, 0, ct)),
                    ("line", (rim, 0, ct), (rim, 0, asphere_sag(rim)))]))
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
    solid = BRepPrimAPI_MakeRevol(face, gp_Ax1(_pnt(0, 0, 0), gp_Dir(0, 0, 1)), 2 * math.pi).Shape()
    return _solid(BRepBuilderAPI_NurbsConvert(solid, True).Shape())


def _optics_fixtures(out: Path, files: dict) -> None:
    """The fixtures of the recognizer's free-form cases: a B-spline cylinder face, an asphere's pole at a spline end."""
    doc = Document()
    doc.part("CYLINDRICAL_BSPLINE", bspline_cylindrical(3.0, 2.76, 6.0, 4.0))
    write_step(out / "cylindrical_bspline.step", doc)
    files["cylindrical_bspline.step"] = {
        "format": "STEP", "unit": "mm",
        "note": "the convex face lies on a B-spline surface that runs past it; within 1e-5 mm of the cylinder over the face",
        "bodies": [{"name": "CYLINDRICAL_BSPLINE", "kind": "SOLID", "axis": [0.0, 0.0, 1.0],
                    "surfaces": [{"kind": "cylinder", "radius_mm": 3.0, "axis_point": [0.0, 0.0, 3.0],
                                  "cylinder_axis": [1.0, 0.0, 0.0], "vertex": [0.0, 0.0, 0.0]},
                                 plane_row(2.76, 1.0)],
                    "box_mm": [[-3.0, -2.0, 0.0], [3.0, 2.0, 2.76]]}]}

    doc = Document()
    doc.part("ASPHERE_FROM_RIM", asphere_from_rim())
    write_step(out / "asphere_from_rim.step", doc)
    a = ASPHERE
    files["asphere_from_rim.step"] = {
        "format": "STEP", "unit": "mm", "note": "even_asphere.step with the meridian run from the rim to the vertex",
        "bodies": [lens_record("ASPHERE_FROM_RIM", [{"kind": "asphere", "vertex": [0.0, 0.0, 0.0],
                                                     "radius_mm": a["radius"], "conic": a["conic"], "a4": a["a4"],
                                                     "a6": a["a6"]}, plane_row(a["ct"], 1.0)],
                               diameter=a["diameter"], center_thickness=a["ct"])]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output folder (default tests/data/cad)")
    args = parser.parse_args(argv)
    from OCP.Message import Message

    messenger = Message.DefaultMessenger_s()  # keep Open CASCADE's transfer statistics off the output
    for printer in [messenger.Printers().Value(i) for i in range(1, messenger.Printers().Length() + 1)]:
        messenger.RemovePrinter(printer)
    truth = build(args.out)
    sizes = {name: (args.out / name).stat().st_size for name in truth["files"]}
    print(json.dumps({"out": str(args.out), "files": sizes}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
