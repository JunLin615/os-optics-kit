"""Toroidal optics through ``os-optics-kit cad import``: exact toroids from STEP and IGES, refusals and fillets.

Every part is built here with Open CASCADE (``OCP``) in a local frame, placed obliquely in the CAD frame by a rigid
motion (no axis of the part is a CAD axis), written into a temporary directory as STEP (AP214, ``STEPControl_Writer``
AsIs) and IGES (``IGESCAFControl_Writer``, ``write.iges.brep.mode`` 1 = B-Rep solid, where a torus stays a torus, type
198, and 0 = trimmed faces, where it becomes a surface of revolution of a circle, type 120) and imported by the real
command (``os_optics_kit.cad_tool.main``, in-process). The written Project and report are then checked against the
construction and against independent Open CASCADE operations on the written file read back by a separate reader.

The contract under test (an Engine ``ToroidalSagV1`` surface: ``z_y(y) = c y^2 / (1 + sqrt(1 - c^2 y^2))``,
``c = 1 / radius_y_mm``, turned about the axis parallel to local Y through ``z = radius_of_rotation_mm``):

* element frame: origin = the first surface vertex, +Z = the light direction (default: the axis sign whose largest
  component is positive; ``--axis-direction`` flips it), +Y = the torus axis with the same canonical sign, +X = Y x Z;
  ``radius_y_mm`` = the signed meridian (YZ) radius, > 0 when the meridian circle's centre lies on the +Z side of the
  vertex; ``radius_of_rotation_mm`` = the signed distance along +Z from the vertex to the torus axis;
* report rows ``kind`` ``torus`` with ``radius_x_mm`` (= R) and ``radius_y_mm`` (= Ry), basis ``ANALYTIC`` (STEP, IGES
  B-Rep) or ``RECOGNIZED`` (IGES trimmed faces), never fitted.

Classes:

* ``PlanoToroidalLensTest``: a plano-convex toroidal lens (R = 60, Ry = 25, its torus split into two faces at the
  outer-equator seam) as STEP, IGES B-Rep and IGES trimmed faces, and the STEP file with the light reversed
  (``--axis-direction``: the plane first, the toroid second, both signs flipped): kind, frame (the pose quaternion maps
  local Y to the torus axis, local Z to the light, local X to Y x Z), sag numbers and signs, basis, no fitted surface;
  then, at 33 points across the face (centre, near the rim, on both principal sections and off them), the surface point
  found by intersecting the re-read file with lines parallel to local Z (``IntCurvesFace_ShapeIntersector``), mapped
  into the element frame by the Project pose and the surface's vertex_z, equals the Engine's own evaluation of the
  written sag (``sag_shapes.sag_form`` / ``sag_value``) to 1e-6 mm.
* ``ToroidalLensRayTest``: the STEP lens in glass of constant index 1.5, traced by the Engine
  (``json_api.run_project(..., ray_data="full")``: the run's ``ray_data.json`` holds every pupil ray's points, directions
  and surface ids at each event) with a collimated Gaussian source of our own on the element axis (its frame = the
  element frame, so its pupil rings, 12 rays each, hold rays offset along local X and local Y and between), in vacuum
  (pressure 0, so the indices are exactly 1 and 1.5). Each pupil ray is traced again from its launch point directly on
  the B-Rep: ``IntCurvesFace_ShapeIntersector`` hits, ``BRepLProp_SLProps`` normals and the vector form of Snell's
  law; hit points, refracted directions and the plane crossing agree to 1e-6. Near-axis rays of the XZ and YZ sections
  cross the axis at line foci that match the thick plano-convex formula of each radius (``t + R / (n - 1) - t / n``).
* ``SaddleLensTest``: a lens on the INNER equator of a ring torus (R = -40, Ry = +25: opposite signs), STEP: numbers,
  frame, the sag at 33 points, and the same ray comparison.
* ``ToroidalMirrorTest``: a concave toroidal mirror (R = 60, Ry = 25), ``--role mirror --reflect B1=F<k>`` with either
  torus face from ``cad inspect``: one REFLECTED TOROIDAL surface over both faces, frame at the vertex with +Z the
  outward normal, the sag at 33 points; Engine reflected rays equal the reflection of each ray about the OCCT normal
  at the OCCT hit point. These go ``--into`` a bench Project (a far source and the glass): this snapshot refuses a lone
  mirror's Project for its empty ``model_materials``, which a separate fix of the import addresses.
* ``RectangularToroidalMirrorTest``: a 24 x 6 toroidal mirror, plain, with chamfered back edges and with rounded
  corners, stays a BOX of the face's half widths 12 x 3 (``--into`` a bench), with the sag at 15 points.
* ``ToroidAxisInGlassTest``: a 6 x 12 saddle lens (R = +4, Ry = -20) whose torus axis runs through the glass (STEP and
  IGES trimmed faces) is a TOROIDAL lens, not a window traced along the torus axis; frame, numbers, sag at 20 points.
* ``ToroidRefusalTest``: ``--role lens`` refusals (exit 4, ``NOTHING_IMPORTED``, the body ``OPTIC_NOT_RECOGNIZED``):
  spindle tori crossed on their own axis (a revolved arc whose circle centre lies off the axis, which the circle
  crosses: the lemon part and the apple part), also with ``--fit-aspheres`` (never fitted); a face that wraps past the
  meridian circle's equator (``branch``); the lemon spindle as IGES (trimmed faces and B-Rep), also with
  ``--fit-aspheres``; a lens and a mirror whose round rim is off the toroid's vertex line; two valid axes (``ambiguous``), and the same body resolved by
  ``--axis-direction`` along either one; ``--role mirror`` without ``--reflect`` (``MIRROR_FACE_REQUIRED``); with
  ``--role auto`` and a material each refused body becomes mechanics.
* ``ToroidalBlendTest``: full rounds and fillets that a line through their torus centre, fixed by another face, does
  cross inside them (a half disc with a fully rounded arc edge, a reverse-drafted D tab with a filleted top arc) are no
  optic (exit 4, ``OPTIC_NOT_RECOGNIZED``, no torus named), a groove that turns parallel to the light at its edge is
  refused as such, and a moulded knob's fillet between free-form faces is no optic (its toroid is undefined across its
  clear aperture).
* ``ToroidalFilletTest``: a plano window disc whose rim edges carry toroidal fillets is a WINDOW of planes (no
  ``sag``), STEP and trimmed-face IGES; a plate with two filleted bosses (a line through a top fillet's centre meets the
  body exactly twice, on the fillet's tangent edges) is no optic for ``cad inspect`` and imports as mechanics under
  ``--role auto`` with a material.

The tests need Open CASCADE (``OCP``) and the Engine (``os_optics``); without either they are skipped (with
``OS_OPTICS_KIT_REQUIRE_CAD=1`` a missing ``OCP`` is a failure).
"""

from __future__ import annotations

from importlib.util import find_spec
import json
import math
import os
from pathlib import Path
from types import SimpleNamespace
import unittest

from tests.workflow_fixtures import TempDir, invoke, requires_engine

HAS_OCP = find_spec("OCP") is not None
requires_ocp = unittest.skipUnless(HAS_OCP or os.environ.get("OS_OPTICS_KIT_REQUIRE_CAD") == "1",
                                   "Open CASCADE (OCP) is not installed: python -m pip install cadquery-ocp-novtk")

#: the glass of every transmissive fixture: constant index (vacuum around it in the ray tests)
N_GLASS = 1.5
#: geometric agreement (mm) and direction agreement (unit vectors)
TOL_MM = 1e-6
TOL_DIR = 1e-6
#: the oblique placement of every part: rotation about AXIS by ANGLE (rad), then a translation
PLACE_AXIS = (-0.6, 0.3, 0.2)
PLACE_ANGLE = 1.1
PLACE_SHIFT = (12.0, -7.0, 30.0)

# Plano-convex toroidal lens, local frame: vertex at the origin, light +Z, torus axis along local Y through (0, 0, R),
# meridian radius RY (centre (0, 0, RY)), round rim of radius RIM about the Z axis, plane back face at z = CT.
LENS = {"R": 60.0, "RY": 25.0, "RIM": 8.0, "CT": 5.0}
# Saddle lens on the inner equator: axis through (0, 0, -40), meridian centre (0, 0, 25): major 65, minor 25.
SADDLE = {"R": -40.0, "RY": 25.0, "RIM": 6.0, "CT": 5.0}
# Concave toroidal mirror: substrate below the toroid (z from -T to the face), outward normal +Z at the vertex.
MIRROR = {"R": 60.0, "RY": 25.0, "RIM": 8.0, "T": 6.0}
# The same toroid on a rectangular 2 HX x 2 HY substrate (sides along the toroid's local X and Y).
RECT_MIRROR = {"R": 60.0, "RY": 25.0, "HX": 12.0, "HY": 3.0, "T": 6.0}
# A rectangular saddle lens whose torus axis (local Y through z = R) runs inside the glass (R < CT).
AXIS_IN_GLASS = {"R": 4.0, "RY": -20.0, "HX": 3.0, "HY": 6.0, "CT": 5.0}


# ------------------------------------------------------------------------------------------------------- vectors

def add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def mul(a, s):
    return tuple(x * s for x in a)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def norm(a):
    return math.sqrt(dot(a, a))


def unit(a):
    return mul(a, 1.0 / norm(a))


def canonical(v):
    """``v`` with the sign that makes its largest component (by size; ties: x, then y, then z) positive."""
    k = max(range(3), key=lambda i: (round(abs(v[i]), 12), -i))
    return v if v[k] > 0 else mul(v, -1.0)


def rotate(q, v):
    """``v`` rotated by the unit quaternion ``q = (w, x, y, z)``."""
    w, u = q[0], tuple(q[1:])
    t = mul(cross(u, v), 2.0)
    return add(add(v, mul(t, w)), cross(u, t))


def refract(d, n, n1, n2):
    """Vector Snell's law: unit direction ``d`` through a surface of unit normal ``n`` (either side) from index ``n1``
    to ``n2``."""
    if dot(d, n) > 0:
        n = mul(n, -1.0)
    cos_i = -dot(d, n)
    eta = n1 / n2
    k = 1.0 - eta * eta * (1.0 - cos_i * cos_i)
    assert k >= 0.0, "total internal reflection in a fixture"
    return unit(add(mul(d, eta), mul(n, eta * cos_i - math.sqrt(k))))


def reflect(d, n):
    return unit(sub(d, mul(n, 2.0 * dot(d, n))))


def close(test, a, b, tol, what):
    test.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), tol, f"{what}: {list(a)} vs {list(b)}")


# ------------------------------------------------------------------------------------------------------- OCP parts

def _pnt(p):
    from OCP.gp import gp_Pnt

    return gp_Pnt(*(float(c) for c in p))


def _dir(d):
    from OCP.gp import gp_Dir

    return gp_Dir(*(float(c) for c in d))


def _ax2(origin, direction):
    from OCP.gp import gp_Ax2

    return gp_Ax2(_pnt(origin), _dir(direction))


def torus(centre, axis, major, minor):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus

    return BRepPrimAPI_MakeTorus(_ax2(centre, axis), major, minor).Shape()


def cylinder(base, axis, radius, height):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder

    return BRepPrimAPI_MakeCylinder(_ax2(base, axis), radius, height).Shape()


def box(low, high):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    return BRepPrimAPI_MakeBox(_pnt(low), _pnt(high)).Shape()


def common(a, b):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

    return BRepAlgoAPI_Common(a, b).Shape()


def cut(a, b):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    return BRepAlgoAPI_Cut(a, b).Shape()


def fuse(a, b):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse

    fused = BRepAlgoAPI_Fuse(a, b)
    fused.SimplifyResult()
    return fused.Shape()


def half_space_box(normal, offset, size=400.0):
    """The box ``{p : p . normal <= offset}`` clipped to a cube of edge ``2 size`` about the origin (``normal`` in the
    XZ plane)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Trsf

    # a box x in [-2 size, offset], |y|, |z| <= size, turned about Y so its +X face normal becomes ``normal``
    shape = box((-2 * size, -size, -size), (offset, size, size))
    angle = math.atan2(-normal[2], normal[0])
    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(_pnt((0, 0, 0)), _dir((0, 1, 0))), angle)
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def faces_of(shape):
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        out.append(TopoDS.Face(explorer.Current()))
        explorer.Next()
    return out


def surface_type(face):
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    return str(BRepAdaptor_Surface(face).GetType()).rsplit("_", 1)[-1]  # Plane, Torus, SurfaceOfRevolution, ...


def fillet_circles(shape, radius, where=lambda centre: True):
    """``shape`` with every circular edge whose centre satisfies ``where`` filleted at ``radius`` (toroidal blends)."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
    from OCP.GeomAbs import GeomAbs_Circle
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    fillet = BRepFilletAPI_MakeFillet(shape)
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    seen = []
    while explorer.More():
        edge = TopoDS.Edge(explorer.Current())
        curve = BRepAdaptor_Curve(edge)
        if curve.GetType() == GeomAbs_Circle and not any(edge.IsSame(e) for e in seen) \
                and where(tuple(getattr(curve.Circle().Location(), c)() for c in "XYZ")):
            seen.append(edge)
            fillet.Add(radius, edge)
        explorer.Next()
    return fillet.Shape()


def fillet_lines(shape, radius, direction):
    """``shape`` with every straight edge along ``direction`` filleted at ``radius`` (rounded corners)."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
    from OCP.GeomAbs import GeomAbs_Line
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    fillet = BRepFilletAPI_MakeFillet(shape)
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    seen = []
    while explorer.More():
        edge = TopoDS.Edge(explorer.Current())
        curve = BRepAdaptor_Curve(edge)
        if curve.GetType() == GeomAbs_Line and not any(edge.IsSame(e) for e in seen):
            d = curve.Line().Direction()
            if abs(abs(d.X() * direction[0] + d.Y() * direction[1] + d.Z() * direction[2]) - 1.0) < 1e-9:
                seen.append(edge)
                fillet.Add(radius, edge)
        explorer.Next()
    return fillet.Shape()


class Placement:
    """The rigid motion local -> CAD of every fixture (``gp_Trsf``) and its action on points and directions."""

    def __init__(self, axis=PLACE_AXIS, angle=PLACE_ANGLE, shift=PLACE_SHIFT):
        from OCP.gp import gp_Ax1, gp_Trsf, gp_Vec

        turn = gp_Trsf()
        turn.SetRotation(gp_Ax1(_pnt((0, 0, 0)), _dir(axis)), angle)
        move = gp_Trsf()
        move.SetTranslation(gp_Vec(*shift))
        self.trsf = move.Multiplied(turn)

    def shape(self, shape):
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform

        return BRepBuilderAPI_Transform(shape, self.trsf, True).Shape()

    def point(self, p):
        q = _pnt(p).Transformed(self.trsf)
        return (q.X(), q.Y(), q.Z())

    def vector(self, v):
        d = _dir(v).Transformed(self.trsf)
        return (d.X(), d.Y(), d.Z())


# ------------------------------------------------------------------------------------------------------- writers

def write_step(path: Path, shape) -> Path:
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    writer = STEPControl_Writer()
    Interface_Static.SetCVal_s("write.step.schema", "AP214IS")
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer.Transfer(shape, STEPControl_AsIs)
    if writer.Write(str(path)) != IFSelect_RetDone:
        raise AssertionError(f"could not write {path}")
    return path


def write_iges(path: Path, shape, brep_mode: int) -> Path:
    """IGES 5.3 in mm: ``brep_mode`` 0 = trimmed faces (type 144), 1 = B-Rep solid (type 186)."""
    from OCP.IGESCAFControl import IGESCAFControl_Writer
    from OCP.Interface import Interface_Static
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    doc = TDocStd_Document(TCollection_ExtendedString("XmlXCAF"))
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)
    label = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main()).AddShape(shape, False)
    TDataStd_Name.Set_s(label, TCollection_ExtendedString(path.stem.upper()))
    IGESCAFControl_Writer()  # defines the IGES parameters, which a writer reads when it is made
    Interface_Static.SetIVal_s("write.iges.brep.mode", brep_mode)
    Interface_Static.SetCVal_s("write.iges.unit", "MM")
    writer = IGESCAFControl_Writer()
    writer.SetNameMode(True)
    writer.Transfer(doc)
    if not writer.Write(str(path)):
        raise AssertionError(f"could not write {path}")
    return path


_READ: dict[str, object] = {}


def read_back(path: Path):
    """The shape of a written file, read by a plain reader of its own (not the importer's): STEP or IGES, in mm."""
    key = str(path)
    if key not in _READ:
        if path.suffix.lower() in (".step", ".stp"):
            from OCP.STEPControl import STEPControl_Reader as Reader
        else:
            from OCP.IGESControl import IGESControl_Reader as Reader
        reader = Reader()
        reader.ReadFile(str(path))
        reader.TransferRoots()
        _READ[key] = reader.OneShape()
    return _READ[key]


# ------------------------------------------------------------------------------------------------------- OCCT ray work

class BRepRays:
    """Lines against the faces of a shape: hits in order along the line, outward normals at them."""

    def __init__(self, shape):
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

        self.shape = shape
        self.inter = IntCurvesFace_ShapeIntersector()
        self.inter.Load(shape, 1e-9)

    def hits(self, origin, direction, after=1e-7):
        """``[(t, point, outward normal, surface type)]`` with ``t > after`` along the unit ``direction``."""
        from OCP.BRepLProp import BRepLProp_SLProps
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.TopAbs import TopAbs_REVERSED
        from OCP.gp import gp_Lin

        self.inter.Perform(gp_Lin(_pnt(origin), _dir(direction)), after, 1e6)
        out = []
        for i in range(1, self.inter.NbPnt() + 1):
            face = self.inter.Face(i)
            props = BRepLProp_SLProps(BRepAdaptor_Surface(face), self.inter.UParameter(i), self.inter.VParameter(i), 1,
                                      1e-9)
            n = props.Normal()
            normal = (n.X(), n.Y(), n.Z())
            if face.Orientation() == TopAbs_REVERSED:
                normal = mul(normal, -1.0)
            p = self.inter.Pnt(i)
            out.append((self.inter.WParameter(i), (p.X(), p.Y(), p.Z()), normal, surface_type(face)))
        out.sort(key=lambda h: h[0])
        # one hit per crossing: a line through a seam edge meets both faces there
        merged = []
        for h in out:
            if not merged or h[0] - merged[-1][0] > 1e-7:
                merged.append(h)
        return merged


def plane_crossing(origin, direction, plane_point, plane_normal):
    t = dot(sub(plane_point, origin), plane_normal) / dot(direction, plane_normal)
    return add(origin, mul(direction, t))


# ------------------------------------------------------------------------------------------------------- the toroid

def toroid_sag(sag: dict, x: float, y: float) -> float:
    """The Engine's evaluation (``sag_shapes``) of a written ``TOROIDAL`` sag at ``(x, y)``, where it is defined."""
    from os_optics._vendor.shared_contracts.common.sag_shapes import FLOAT_OPS, sag_form, sag_value

    shape = SimpleNamespace(kind=sag["kind"], radius_y_mm=sag.get("radius_y_mm"), conic=sag.get("conic"),
                            y_terms=sag.get("y_terms"), radius_of_rotation_mm=sag.get("radius_of_rotation_mm"))
    z, ok = sag_value(sag_form(shape, FLOAT_OPS), float(x), float(y), FLOAT_OPS)
    assert ok, f"the toroid is not defined at ({x}, {y})"
    return float(z)


def contract_sag(radius_y: float, rotation: float, x: float, y: float) -> float:
    """The contract formula written out: ``z = R - sign(R) sqrt((R - z_y)^2 - x^2)``."""
    z_y = radius_y - math.copysign(math.sqrt(radius_y * radius_y - y * y), radius_y)
    return rotation - math.copysign(math.sqrt((rotation - z_y) ** 2 - x * x), rotation)


def expected_toroid(vertex, centre, axis, major, z):
    """The contract numbers of a torus face whose vertex is ``vertex`` for light along ``z``: (Ry, R, +Y)."""
    meridian_centre = add(centre, mul(unit(sub(vertex, centre)), major))
    return dot(sub(meridian_centre, vertex), z), dot(sub(centre, vertex), z), canonical(unit(axis))


def sample_points(rim, shares=(0.0, 0.3, 0.55, 0.8, 0.97), per_ring=8):
    """Points across a round face of radius ``rim``: the centre and rings, azimuths offset so most points are off both
    principal sections (at least one ring meets the sections)."""
    points = []
    for k, share in enumerate(shares):
        if share == 0.0:
            points.append((0.0, 0.0))
            continue
        offset = 0.0 if k == 1 else math.radians(17.0 * k)
        for j in range(per_ring):
            a = offset + 2 * math.pi * j / per_ring
            points.append((share * rim * math.cos(a), share * rim * math.sin(a)))
    return points


# ------------------------------------------------------------------------------------------------------- fixtures

def material(material_id="CAD-GLASS-150", index=N_GLASS):
    return {"material_id": material_id, "display_name": f"constant index {index}",
            "dispersion": {"kind": "CONSTANT_INDEX", "refractive_index": str(index)},
            "valid_band_nm": {"min_nm": "400", "max_nm": "1100", "status": "DECLARED"}}


def plano_toroidal_lens(g):
    """Local frame: the toroid's vertex at the origin, glass on +Z up to the plane z = CT, round rim about Z."""
    major = abs(g["R"] - g["RY"])
    tube = torus((0.0, 0.0, g["R"]), (0.0, 1.0, 0.0), major, abs(g["RY"]))
    return common(tube, cylinder((0.0, 0.0, -2.0), (0.0, 0.0, 1.0), g["RIM"], g["CT"] + 2.0))


def toroidal_mirror(g):
    """Local frame: the coated toroid's vertex at the origin facing +Z (concave), substrate down to z = -T."""
    major = abs(g["R"] - g["RY"])
    tube = torus((0.0, 0.0, g["R"]), (0.0, 1.0, 0.0), major, abs(g["RY"]))
    return cut(cylinder((0.0, 0.0, -g["T"]), (0.0, 0.0, 1.0), g["RIM"], g["T"] + 3.0), tube)


def rect_toroidal_mirror(g, chamfer=0.0, corner=0.0):
    """Local frame as ``toroidal_mirror`` on a rectangular substrate; ``corner``: its four side edges rounded;
    ``chamfer``: its back edges along Y chamfered (45 degrees)."""
    major = abs(g["R"] - g["RY"])
    tube = torus((0.0, 0.0, g["R"]), (0.0, 1.0, 0.0), major, abs(g["RY"]))
    shape = cut(box((-g["HX"], -g["HY"], -g["T"]), (g["HX"], g["HY"], 3.0)), tube)
    if corner:
        shape = fillet_lines(shape, corner, (0.0, 0.0, 1.0))
    for side in (-1.0, 1.0) if chamfer else ():
        shape = common(shape, half_space_box((side / math.sqrt(2), 0.0, -1 / math.sqrt(2)),
                                             (g["HX"] - chamfer + g["T"]) / math.sqrt(2)))
    return shape


def axis_in_glass_lens(g):
    """Local frame: the saddle toroid's vertex at the origin (on the torus's inner equator), glass on +Z up to the plane
    z = CT inside the 2 HX x 2 HY rectangle; the torus axis (local Y through z = R) runs through the glass."""
    tube = torus((0.0, 0.0, g["R"]), (0.0, 1.0, 0.0), abs(g["R"] - g["RY"]), abs(g["RY"]))
    return cut(box((-g["HX"], -g["HY"], -3.0), (g["HX"], g["HY"], g["CT"])), tube)


def decentred_lens():
    """The plano-toroidal lens of ``LENS`` with its round rim 2 mm off the toroid's vertex line (along local X)."""
    g = LENS
    tube = torus((0.0, 0.0, g["R"]), (0.0, 1.0, 0.0), abs(g["R"] - g["RY"]), abs(g["RY"]))
    return common(tube, cylinder((2.0, 0.0, -2.0), (0.0, 0.0, 1.0), g["RIM"], g["CT"] + 2.0))


def decentred_mirror():
    """The toroidal mirror of ``MIRROR`` with its round substrate 3 mm off the toroid's vertex line (along local Y)."""
    g = MIRROR
    tube = torus((0.0, 0.0, g["R"]), (0.0, 1.0, 0.0), abs(g["R"] - g["RY"]), abs(g["RY"]))
    return cut(cylinder((0.0, 3.0, -g["T"]), (0.0, 0.0, 1.0), g["RIM"], g["T"] + 3.0), tube)


def spindle_lens(side=-1.0):
    """A lens turned about Z whose front meridian is an arc of a circle of radius 30 centred OFF the axis, at
    x = ``side`` * 5, and through the origin: the circle crosses the axis, so its face is part of a spindle torus whose
    own axis of revolution is the light's axis. ``side`` -1: the lemon part (the arc from the axis to the rim stays on
    the far side of the circle's centre: a convex, pointed vertex); +1: the apple part (the arc dips below the vertex
    and comes back up at the rim). Plane back face at z = 6, rim radius 10."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.GC import GC_MakeArcOfCircle
    from OCP.gp import gp_Ax1

    r, d, rim, back = 30.0, 5.0 * side, 10.0, 6.0
    c = math.sqrt(r * r - d * d)  # the circle (centre (d, 0, c), radius r) passes through the origin

    def z(x):
        return c - math.sqrt(r * r - (x - d) ** 2)

    wire = BRepBuilderAPI_MakeWire()
    mid = rim / 2 + 0.3
    arc = GC_MakeArcOfCircle(_pnt((0, 0, 0)), _pnt((mid, 0, z(mid))), _pnt((rim, 0, z(rim)))).Value()
    wire.Add(BRepBuilderAPI_MakeEdge(arc).Edge())
    for p, q in (((rim, 0, z(rim)), (rim, 0, back)), ((rim, 0, back), (0, 0, back)), ((0, 0, back), (0, 0, 0))):
        wire.Add(BRepBuilderAPI_MakeEdge(_pnt(p), _pnt(q)).Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
    return BRepPrimAPI_MakeRevol(face, gp_Ax1(_pnt((0, 0, 0)), _dir((0, 0, 1))), 2 * math.pi).Shape()


def apple_lens():
    return spindle_lens(1.0)


SPINDLES = (("spindle_lemon.step", spindle_lens), ("spindle_apple.step", apple_lens))


def off_branch_lens():
    """Torus axis Y through (0, 0, 60), major 50, minor 20, cut to x in [-6, 6], y in [-25, 25], z in [-12, 15]: the
    face wraps past the meridian circle's equator (|y| = 20 at z = 10) back toward z = 15."""
    return common(torus((0.0, 0.0, 60.0), (0.0, 1.0, 0.0), 50.0, 20.0), box((-6.0, -25.0, -12.0), (6.0, 25.0, 15.0)))


#: the ambiguous piece: torus axis Y through the origin, major 60, minor 30, inside a wedge of +-9 degrees about +Z;
#: and the slab |y| <= 10; two lines through the centre at +-5 degrees from +Z in the XZ plane each cross the inner
#: torus face (30 mm out: R = -30, Ry = +30) and a plane perpendicular to them (36 mm out). About either line the faces
#: stay within about 13.5 mm of it, where the toroid is defined and stays before the plane (a valid lens model)
AMBIGUOUS = {"major": 60.0, "minor": 30.0, "half_angle_deg": 5.0, "plane": 36.0, "wedge_deg": 9.0, "half_height": 10.0}


def ambiguous_piece():
    g = AMBIGUOUS
    a = math.radians(g["half_angle_deg"])
    w = math.radians(g["wedge_deg"])
    shape = torus((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), g["major"], g["minor"])
    for direction in ((math.sin(-a), 0.0, math.cos(-a)), (math.sin(a), 0.0, math.cos(a))):
        shape = common(shape, half_space_box(direction, g["plane"]))
    # the wedge: directions between -w and +w from +Z (two half-spaces through the torus axis)
    for side in (-1.0, 1.0):
        normal = (side * math.cos(w), 0.0, -math.sin(w))  # p . normal <= 0 keeps the side of +Z within the wedge
        shape = common(shape, half_space_box(normal, 0.0))
    h = g["half_height"]
    return common(shape, box((-100.0, -h, -100.0), (100.0, h, 100.0)))


def ambiguous_axes():
    a = math.radians(AMBIGUOUS["half_angle_deg"])
    return (math.sin(-a), 0.0, math.cos(-a)), (math.sin(a), 0.0, math.cos(a))


def filleted_window():
    """A plano window disc (radius 10, 3 thick, faces z = 0 and z = 3), 0.5 mm toroidal fillets on both rim edges."""
    return fillet_circles(cylinder((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 10.0, 3.0), 0.5)


def filleted_bosses():
    """A 40 x 20 x 4 plate with two round bosses (radius 5, 10 high, axes x = -9 and x = +9): every circular edge (boss
    tops, boss feet) filleted at 1 mm. A line through a top fillet's torus centre along Y meets the body exactly twice,
    both times on the fillet's tangent edge with the boss side."""
    plate = box((-20.0, -10.0, 0.0), (20.0, 10.0, 4.0))
    for x in (-9.0, 9.0):
        plate = fuse(plate, cylinder((x, 0.0, 4.0), (0.0, 0.0, 1.0), 5.0, 10.0))
    return fillet_circles(plate, 1.0)


def full_round_half_disc():
    """A half disc (radius 28, 6 thick) whose arc edge is fully rounded (a stadium profile revolved half a turn): its
    torus face is tangent to both flat faces, and the cut face's normal through the torus centre crosses it inside."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.GC import GC_MakeArcOfCircle
    from OCP.gp import gp_Ax1

    a, b, c, d = (_pnt(p) for p in ((0, 0, -3), (25, 0, -3), (25, 0, 3), (0, 0, 3)))
    wire = BRepBuilderAPI_MakeWire()
    for edge in (BRepBuilderAPI_MakeEdge(a, b), BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(b, _pnt((28, 0, 0)), c).Value()),
                 BRepBuilderAPI_MakeEdge(c, d), BRepBuilderAPI_MakeEdge(d, a)):
        wire.Add(edge.Edge())
    profile = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    return BRepPrimAPI_MakeRevol(profile, gp_Ax1(_pnt((0, 0, 0)), _dir((0, 0, 1))), math.pi).Shape()


def filleted_d_tab():
    """A reverse-drafted D tab (a cone widening from radius 10 to 12 over 15, cut by a plane 2 mm past its axis) whose
    top arc edge carries a radius-3 fillet: the cut face's normal through the fillet's torus centre crosses it inside."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone

    tab = cut(BRepPrimAPI_MakeCone(_ax2((0, 0, 0), (0, 0, 1)), 10.0, 12.0, 15.0).Shape(), box((-20, -20, -1), (2, 20, 19)))
    return fillet_circles(tab, 3.0, lambda centre: abs(centre[2] - 15.0) < 1e-6)


def grooved_half_round_bar():
    """A half-round bar (radius 10, 40 long) with a full-round groove (a torus of major 10, minor 2) around it: the
    groove is a saddle on the flat face's normal but reaches the bar's flat face where it runs parallel to the light."""
    bar = cut(cylinder((0, 0, 0), (0, 0, 1), 10.0, 40.0), box((-20, -20, -1), (20, 0, 42)))
    return cut(bar, torus((0, 0, 20), (0, 0, 1), 10.0, 2.0))


def moulded_knob():
    """A moulded knob turned about Z (a Bezier side wall, an exact radius-3 fillet arc, a Bezier dome), cut to a D by the
    plane x = 8: the fillet is a torus tangent only to free-form faces, long and narrow about the plane's normal through
    its centre; its toroid is undefined across a clear aperture of its extent."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.GC import GC_MakeArcOfCircle
    from OCP.Geom import Geom_BezierCurve
    from OCP.gp import gp_Ax1
    try:
        from OCP.TColgp import TColgp_Array1OfPnt  # type: ignore[attr-defined]
    except ImportError:  # OCP 7.8+: the NCollection arrays live in OCP.OCP.collections
        from OCP.OCP.collections import Array1_gp_Pnt as TColgp_Array1OfPnt

    def bezier(points):
        poles = TColgp_Array1OfPnt(1, len(points))
        for i, (r, z) in enumerate(points, 1):
            poles.SetValue(i, _pnt((r, 0.0, z)))
        return BRepBuilderAPI_MakeEdge(Geom_BezierCurve(poles)).Edge()

    rc, hc, rf = 18.0, 6.0, 3.0
    lo, hi = math.radians(-40.0), math.radians(70.0)
    a = (rc + rf * math.cos(lo), hc + rf * math.sin(lo))
    b = (rc + rf * math.cos(hi), hc + rf * math.sin(hi))
    ta, tb = (-math.sin(lo), math.cos(lo)), (-math.sin(hi), math.cos(hi))
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(_pnt((0, 0, 0)), _pnt((15, 0, 0))).Edge())
    wire.Add(bezier([(15, 0), (16, 2), (a[0] - 1.5 * ta[0], a[1] - 1.5 * ta[1]), a]))
    wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(_pnt((a[0], 0, a[1])), _pnt((rc + rf, 0, hc)),
                                                        _pnt((b[0], 0, b[1]))).Value()).Edge())
    wire.Add(bezier([b, (b[0] + 3 * tb[0], b[1] + 3 * tb[1]), (5, 10), (0, 10)]))
    wire.Add(BRepBuilderAPI_MakeEdge(_pnt((0, 0, 10)), _pnt((0, 0, 0))).Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
    solid = BRepPrimAPI_MakeRevol(face, gp_Ax1(_pnt((0, 0, 0)), _dir((0, 0, 1))), 2 * math.pi).Shape()
    return common(solid, box((8.0, -40.0, -5.0), (40.0, 40.0, 20.0)))


# ------------------------------------------------------------------------------------------------------- the command

class Imported:
    """One run of ``os-optics-kit cad import``: exit code, stdout summary, stderr error, Project and report."""

    def __init__(self, code, summary, stderr, project, report):
        self.code, self.summary, self.stderr, self.project, self.report = code, summary, stderr, project, report
        self.error = None
        for line in reversed(stderr.strip().splitlines()):
            if line.startswith('{"error"'):
                self.error = json.loads(line)["error"]
                break

    def element(self, k=0):
        return self.report["elements"][k]

    def model(self, k=0):
        model_id = self.element(k)["model_id"]
        return next(m for m in self.project["optical_models"] if m["model_id"] == model_id)

    def describe(self):
        return f"exit {self.code}; error {self.error}; summary {self.summary}"


class Workspace:
    """The temporary directory of the module: fixture files written once, each import run once."""

    def __init__(self, root: Path):
        self.root = root
        self.files: dict[str, Path] = {}
        self.runs: dict[tuple, Imported] = {}
        self.glass = root / "glass.json"
        self.glass.write_text(json.dumps(material()), encoding="utf-8")

    def file(self, name: str, build, fmt: str, placed: bool = True) -> Path:
        """The fixture file ``name``: ``build()`` placed by PLACE (``placed`` False: as built) and written as ``fmt``
        (``step``, ``iges1``, ``iges0``)."""
        if name not in self.files:
            shape = PLACE.shape(build()) if placed else build()
            path = self.root / name
            if fmt == "step":
                write_step(path, shape)
            else:
                write_iges(path, shape, 1 if fmt == "iges1" else 0)
            self.files[name] = path
        return self.files[name]

    def bench(self) -> Path:
        """A bench Project to import into: a source far off (the Engine needs one) and the glass (a Project needs one
        material): a lone mirror imported on its own is refused by the Engine (model_materials is empty)."""
        path = self.root / "bench.json"
        if not path.exists():
            source = {"instance_id": "BENCH_SRC", "optical_role": "source",
                      "custom_part": {"custom_part_key": "BENCH_SRC", "description": "bench source"},
                      "nominal_pose": {"position_mm": [-300.0, -300.0, -300.0],
                                       "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]},
                      "selected_parameters": [], "retained_dofs": [],
                      "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": 587.6, "power_w": 0.001,
                                       "waist_radius_mm": 1.0, "waist_position_mm": 0.0, "m2": 1.0,
                                       "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}}
            path.write_text(json.dumps({"schema": "opensci.project", "project_schema_version": "2.0",
                                        "design_intent": "OPTICAL_SYSTEM", "components": [source], "observations": [],
                                        "targets": [], "optical_models": [], "model_materials": [material()]}),
                            encoding="utf-8")
        return path

    def run(self, path: Path, *args: str) -> Imported:
        key = (str(path), args)
        if key not in self.runs:
            from os_optics_kit import cad_tool

            out = self.root / f"p{len(self.runs)}.json"
            argv = ["import", str(path), "--out", str(out), *args]
            try:
                code, summary, stderr = invoke(cad_tool.main, argv)
            except json.JSONDecodeError as exc:  # pragma: no cover - a stray print on stdout
                raise AssertionError(f"cad import {argv} printed no JSON summary: {exc}") from None
            project = report = None
            if out.exists():
                project = json.loads(out.read_text(encoding="utf-8"))
                report = json.loads(out.with_name(out.stem + ".cad-report.json").read_text(encoding="utf-8"))
            self.runs[key] = Imported(code, summary, stderr, project, report)
        return self.runs[key]

    def inspect(self, path: Path) -> dict:
        from os_optics_kit import cad_tool

        report = self.root / f"inspect-{path.stem}.json"
        if not report.exists():
            code, _, stderr = invoke(cad_tool.main, ["inspect", str(path), "--report", str(report)])
            if code != 0:
                raise AssertionError(f"cad inspect {path.name}: exit {code}: {stderr}")
        return json.loads(report.read_text(encoding="utf-8"))


WORK: Workspace | None = None
PLACE: Placement | None = None
_TEMP = TempDir()
_PRINTERS: list = []


def setUpModule():  # noqa: N802 - unittest hook
    global WORK, PLACE
    if not HAS_OCP:
        return
    from OCP.Message import Message

    messenger = Message.DefaultMessenger_s()  # keep Open CASCADE's transfer statistics off the test output
    printers = messenger.Printers()
    _PRINTERS[:] = [printers.Value(i) for i in range(1, printers.Length() + 1)]
    for printer in _PRINTERS:
        messenger.RemovePrinter(printer)
    PLACE = Placement()
    WORK = Workspace(_TEMP.__enter__())


def tearDownModule():  # noqa: N802 - unittest hook
    if not HAS_OCP:
        return
    from OCP.Message import Message

    messenger = Message.DefaultMessenger_s()
    for printer in _PRINTERS:
        messenger.AddPrinter(printer)
    _TEMP.__exit__(None, None, None)


def face_ids_of_kind(report, kind):
    return [f["face_id"] for b in report["bodies"] for f in b["face_list"] if f["kind"] == kind]


# ------------------------------------------------------------------------------------------------------- Engine rays

def engine_rays(test, imported: Imported, *, waist_mm, lead_mm, plane_z_mm, aim_sign=1.0, wavelength_nm=587.6):
    """Run the imported element alone with a collimated Gaussian source of our own on its axis (pose = the element
    frame, moved ``lead_mm`` against the light; ``aim_sign`` -1: the source looks along -Z of the element frame) and a
    plane at element z ``plane_z_mm``; return the pupil rays of the run's ``ray_data.json`` (``points_mm``,
    ``directions``, ``surface_ids`` per event) and the plane pose (CAD)."""
    from os_optics.local import json_api

    project = json.loads(json.dumps(imported.project))
    project["components"] = [c for c in project["components"] if c["optical_role"] != "source"]
    project["observations"] = []
    pose = imported.element()["pose_in_cad"]
    q = pose["quaternion_wxyz"]
    if aim_sign < 0:  # turned half a turn about local X: local +Z -> -Z, +Y -> -Y
        qx = (0.0, 1.0, 0.0, 0.0)
        q = [q[0] * qx[0] - q[1] * qx[1] - q[2] * qx[2] - q[3] * qx[3],
             q[0] * qx[1] + q[1] * qx[0] + q[2] * qx[3] - q[3] * qx[2],
             q[0] * qx[2] - q[1] * qx[3] + q[2] * qx[0] + q[3] * qx[1],
             q[0] * qx[3] + q[1] * qx[2] - q[2] * qx[1] + q[3] * qx[0]]
    z = rotate(pose["quaternion_wxyz"], (0.0, 0.0, 1.0))
    origin = tuple(pose["position_mm"])
    source_at = add(origin, mul(z, -aim_sign * lead_mm))
    project["components"].insert(0, {
        "instance_id": "TEST_SRC", "optical_role": "source",
        "custom_part": {"custom_part_key": "TEST_SRC", "description": "test source"},
        "nominal_pose": {"position_mm": list(source_at), "quaternion_wxyz": list(q)},
        "selected_parameters": [], "retained_dofs": [],
        "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": wavelength_nm, "power_w": 0.001,
                         "waist_radius_mm": waist_mm, "waist_position_mm": 0.0, "m2": 1.0,
                         "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}})
    plane_at = add(origin, mul(z, plane_z_mm))
    project["observations"].append({"observation_id": "TEST_PLANE",
                                    "pose": {"position_mm": list(plane_at),
                                             "quaternion_wxyz": list(pose["quaternion_wxyz"])},
                                    "aperture": {"shape": "circle", "radius_mm": 200.0}, "absorbing": False})
    project["environment"] = {"pressure_pa": "0"}
    reply = json_api.run_project(project, ray_data="full")
    test.assertTrue(reply.get("ok"), json.dumps({k: v for k, v in reply.items() if k != "files"}, default=str)[:2000])
    data = json.loads(reply["files"]["ray_data.json"])
    rays = [r for p in data["paths"] for r in p["pupil"]["rays"] if r["points_mm"]]
    test.assertGreater(len(rays), 8, "the Engine recorded too few pupil rays")
    return rays, plane_at, z


def trace_and_compare(test, rays, shape, interactions, plane_at, plane_normal):
    """Trace every Engine pupil ray again on the B-Rep ``shape`` (from its launch point and direction) and compare each
    event: ``interactions[surface_id]`` = ``(n1, n2)`` (refraction) or ``"reflect"``; an observation-plane crossing
    (the plane through ``plane_at`` of normal ``plane_normal``) by the straight line. Returns ``[(launch point, final
    point, final direction)]`` (CAD frame) of the rays whose last event is the plane."""
    brep = BRepRays(shape)
    finished = []
    for ray in rays:
        ids = ray["surface_ids"]
        p, d = tuple(ray["points_mm"][0]), unit(tuple(ray["directions"][0]))
        label = f"ray {ray.get('ring_index')}/{ray.get('ring_position_index')}"
        for k in range(1, len(ids)):
            engine_point, engine_dir = tuple(ray["points_mm"][k]), unit(tuple(ray["directions"][k]))
            sid = ids[k]
            if sid is not None and sid.startswith("observation/"):
                p = plane_crossing(p, d, plane_at, plane_normal)
                close(test, p, engine_point, TOL_MM, f"{label} at the plane")
                close(test, d, engine_dir, TOL_DIR, f"{label} direction at the plane")
                continue
            test.assertIn(sid, interactions, f"{label}: unexpected event {sid} ({ids})")
            found = brep.hits(p, d)
            test.assertTrue(found, f"{label}: the B-Rep has no hit after {p} along {d}")
            _, hit, normal, _ = found[0]
            close(test, hit, engine_point, TOL_MM, f"{label} hit on {sid}")
            rule = interactions[sid]
            d = reflect(d, normal) if rule == "reflect" else refract(d, normal, *rule)
            close(test, d, engine_dir, TOL_DIR, f"{label} direction after {sid}")
            p = hit
        if ids[-1] is not None and ids[-1].startswith("observation/"):
            finished.append((tuple(ray["points_mm"][0]), p, d))
    return finished


def line_focus(launch_local, final_point_local, final_dir_local, axis):
    """Element z where a ray (element frame) crosses the plane ``axis`` = 0 (0: x, 1: y)."""
    t = -final_point_local[axis] / final_dir_local[axis]
    return final_point_local[2] + t * final_dir_local[2]


def thick_plano_focus(radius, ct, n=N_GLASS):
    """Element z of the paraxial focus of a plano-convex section (curved face first at z = 0, plane at z = ct)."""
    return ct + radius / (n - 1.0) - ct / n


# ------------------------------------------------------------------------------------------------------- expectations

def expected_plano_toroid(g, light=None):
    """The contract's element of a plano-toroidal lens fixture ``g`` (local geometry, placed by PLACE): ``origin``,
    ``x``, ``y``, ``z`` (CAD) and the surfaces in light order: ``("torus", vertex_z, Ry, R)`` / ``("plane", vertex_z)``.
    ``light``: the light direction given on the command line (CAD), default the canonical sign of the axis."""
    axis = PLACE.vector((0.0, 0.0, 1.0))
    z = unit(light) if light is not None else canonical(axis)
    vertex = PLACE.point((0.0, 0.0, 0.0))
    back = PLACE.point((0.0, 0.0, g["CT"]))
    centre = PLACE.point((0.0, 0.0, g["R"]))
    ry, r, y = expected_toroid(vertex, centre, PLACE.vector((0.0, 1.0, 0.0)), abs(g["R"] - g["RY"]), z)
    first = min(vertex, back, key=lambda p: dot(p, z))
    rows = sorted([("torus", dot(sub(vertex, first), z), ry, r), ("plane", dot(sub(back, first), z))],
                  key=lambda row: row[1])
    return {"origin": first, "x": cross(y, z), "y": y, "z": z, "surfaces": rows}


def component_pose(imported: Imported, k=0):
    instance = imported.element(k)["instance_id"]
    return next(c for c in imported.project["components"] if c["instance_id"] == instance)["nominal_pose"]


class FrameChecks:
    """Assertions shared by the classes (a mixin of ``unittest.TestCase``)."""

    def assert_imported(self, imported: Imported, kind: str):
        self.assertEqual(imported.code, 0, imported.describe())
        self.assertEqual(imported.summary["status"], "IMPORTED", imported.describe())
        self.assertEqual(len(imported.report["elements"]), 1, imported.describe())
        self.assertEqual(imported.element()["kind"], kind)

    def assert_frame(self, imported: Imported, origin, x, y, z):
        pose = component_pose(imported)
        q = pose["quaternion_wxyz"]
        close(self, pose["position_mm"], origin, TOL_MM, "frame origin (first vertex)")
        close(self, rotate(q, (0.0, 1.0, 0.0)), y, 1e-7, "local +Y -> the torus axis (canonical sign)")
        close(self, rotate(q, (0.0, 0.0, 1.0)), z, 1e-7, "local +Z -> the light direction")
        close(self, rotate(q, (1.0, 0.0, 0.0)), x, 1e-7, "local +X -> Y x Z")
        self.assertEqual(imported.model()["frame"]["symmetry"], "NONE")

    def assert_toroid_entry(self, entry, ry, r):
        self.assertNotIn("radius_mm", entry)
        self.assertNotIn("conic", entry)
        self.assertNotIn("aspheric_coefficients", entry)
        sag = entry.get("sag")
        self.assertIsNotNone(sag, f"no sag on {entry}")
        self.assertEqual(sag["kind"], "TOROIDAL")
        self.assertIsInstance(sag["radius_y_mm"], str)
        self.assertIsInstance(sag["radius_of_rotation_mm"], str)
        self.assertAlmostEqual(float(sag["radius_y_mm"]), ry, delta=1e-6)
        self.assertAlmostEqual(float(sag["radius_of_rotation_mm"]), r, delta=1e-6)
        self.assertFalse({"conic", "y_terms"} & set(sag), sag)

    def assert_toroid_row(self, row, ry, r, basis):
        self.assertEqual(row["kind"], "torus", row)
        self.assertEqual(row["basis"], basis, row)
        self.assertAlmostEqual(row["radius_x_mm"], r, delta=1e-6)
        self.assertAlmostEqual(row["radius_y_mm"], ry, delta=1e-6)
        self.assertNotIn("fit", row)

    def assert_nothing_fitted(self, imported: Imported):
        element = imported.element()
        self.assertNotEqual(element["accuracy"]["basis"], "FITTED")
        for row in element["surfaces"]:
            self.assertNotIn(row["kind"], ("asphere", "fit"), row)
            self.assertNotEqual(row["basis"], "FITTED", row)
            self.assertNotIn("fit", row)
        for entry in imported.model()["model"]["surfaces"]:
            self.assertNotIn("aspheric_coefficients", entry)

    def assert_sag_matches_brep(self, imported: Imported, path: Path, surface_index: int, points):
        """At each element (x, y): the face point found by a line parallel to local Z on the re-read file, in the
        element frame, minus the surface's vertex_z, equals the Engine's sag of the written shape."""
        pose = component_pose(imported)
        q, origin = pose["quaternion_wxyz"], tuple(pose["position_mm"])
        x_axis, y_axis, z_axis = (rotate(q, e) for e in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)))
        entry = imported.model()["model"]["surfaces"][surface_index]
        vertex_z = float(entry["vertex_z_mm"])
        brep = BRepRays(read_back(path))
        worst = 0.0
        for x, y in points:
            start = add(add(add(origin, mul(x_axis, x)), mul(y_axis, y)), mul(z_axis, vertex_z - 50.0))
            curved = [h for h in brep.hits(start, z_axis, after=0.0) if h[3] not in ("Plane", "Cylinder")]
            self.assertEqual(len(curved), 1, f"line at ({x}, {y}): {[(h[0], h[3]) for h in curved]}")
            local = sub(curved[0][1], origin)
            self.assertAlmostEqual(dot(local, x_axis), x, delta=1e-9)
            self.assertAlmostEqual(dot(local, y_axis), y, delta=1e-9)
            engine = toroid_sag(entry["sag"], x, y)
            measured = dot(local, z_axis) - vertex_z
            worst = max(worst, abs(measured - engine))
            self.assertLessEqual(abs(measured - engine), TOL_MM, f"sag at ({x:.4f}, {y:.4f}): B-Rep {measured!r}, "
                                 f"Engine {engine!r}")
            ry, r = float(entry["sag"]["radius_y_mm"]), float(entry["sag"]["radius_of_rotation_mm"])
            self.assertAlmostEqual(engine, contract_sag(ry, r, x, y), delta=1e-9)
        return worst


# ------------------------------------------------------------------------------------------------------- tests

LENS_FIXTURES = (
    # file, format, extra arguments, basis, reversed light
    ("lens.step", "step", (), "ANALYTIC", False),
    ("lens_brep.igs", "iges1", ("--role", "lens"), "ANALYTIC", False),
    ("lens_faces.igs", "iges0", (), "RECOGNIZED", False),
    ("lens.step", "step", ("--axis-direction", "REVERSED"), "ANALYTIC", True),
)


def lens_run(name, fmt, extra):
    path = WORK.file(name, lambda: plano_toroidal_lens(LENS), fmt)
    light = None
    if "REVERSED" in extra:
        light = mul(canonical(PLACE.vector((0.0, 0.0, 1.0))), -1.0)
        extra = ("--axis-direction=" + ",".join(repr(c) for c in light),)  # '=': the value may start with '-'
    return path, WORK.run(path, "--material", str(WORK.glass), *extra), light


@requires_ocp
@requires_engine
class PlanoToroidalLensTest(FrameChecks, unittest.TestCase):
    def test_written_faces(self):
        """The fixtures hold what the test claims: two torus faces split at the seam (STEP, IGES B-Rep), surfaces of
        revolution in trimmed-face IGES."""
        for name, fmt, _, _, _ in LENS_FIXTURES[:3]:
            with self.subTest(name):
                path = WORK.file(name, lambda: plano_toroidal_lens(LENS), fmt)
                kinds = sorted(surface_type(f) for f in faces_of(read_back(path)))
                if fmt == "iges0":
                    self.assertEqual(kinds, ["Plane"] + ["SurfaceOfRevolution"] * 3)
                else:
                    self.assertEqual(kinds, ["Cylinder", "Plane", "Torus", "Torus"])

    def test_lens_numbers_and_frame(self):
        for name, fmt, extra, basis, flipped in LENS_FIXTURES:
            with self.subTest(name=name, extra=extra):
                _, imported, light = lens_run(name, fmt, extra)
                self.assert_imported(imported, "LENS")
                want = expected_plano_toroid(LENS, light)
                if flipped:
                    self.assertEqual([s[0] for s in want["surfaces"]], ["plane", "torus"])
                    self.assertLess(want["surfaces"][1][2], 0.0)  # both signs flip with the light
                    self.assertLess(want["surfaces"][1][3], 0.0)
                else:
                    self.assertEqual([s[0] for s in want["surfaces"]], ["torus", "plane"])
                self.assert_frame(imported, want["origin"], want["x"], want["y"], want["z"])
                entries = imported.model()["model"]["surfaces"]
                rows = imported.element()["surfaces"]
                self.assertEqual(len(entries), 2)
                for entry, row, surface in zip(entries, rows, want["surfaces"]):
                    self.assertAlmostEqual(float(entry["vertex_z_mm"]), surface[1], delta=TOL_MM)
                    if surface[0] == "torus":
                        self.assert_toroid_entry(entry, surface[2], surface[3])
                        self.assert_toroid_row(row, surface[2], surface[3], basis)
                        self.assertEqual(len(row["face_ids"]), 2, "both faces of the torus, split at its seam")
                    else:
                        self.assertNotIn("sag", entry)
                        self.assertNotIn("radius_mm", entry)
                        self.assertEqual(row["kind"], "plane")
                self.assert_nothing_fitted(imported)
                self.assertEqual(imported.element()["accuracy"]["basis"], basis)

    def test_sag_matches_the_brep(self):
        points = sample_points(LENS["RIM"])
        self.assertGreaterEqual(len(points), 30)
        for name, fmt, extra, _, flipped in LENS_FIXTURES:
            with self.subTest(name=name, extra=extra):
                path, imported, _ = lens_run(name, fmt, extra)
                self.assert_imported(imported, "LENS")
                index = 1 if flipped else 0
                self.assert_sag_matches_brep(imported, path, index, points)


@requires_ocp
@requires_engine
class ToroidalLensRayTest(FrameChecks, unittest.TestCase):
    """Engine pupil rays through the STEP lens against the OCCT trace on the B-Rep."""

    def run_rays(self, waist):
        path, imported, _ = lens_run("lens.step", "step", ())
        self.assert_imported(imported, "LENS")
        instance = imported.element()["instance_id"]
        rays, plane_at, z = engine_rays(self, imported, waist_mm=waist, lead_mm=20.0, plane_z_mm=40.0)
        finished = trace_and_compare(self, rays, read_back(path),
                                     {f"{instance}/S1": (1.0, N_GLASS), f"{instance}/S2": (N_GLASS, 1.0)}, plane_at, z)
        self.assertEqual(len(finished), len(rays), "every pupil ray reaches the plane")
        return imported, finished

    def test_rays_across_the_face(self):
        """A wide beam (rings out to about 7 mm of the 8 mm rim, offsets along X, along Y and between)."""
        self.run_rays(6.0)

    def test_line_foci(self):
        """Near-axis rays of the XZ section focus at the R line focus, of the YZ section at the Ry one."""
        imported, finished = self.run_rays(0.5)
        pose = component_pose(imported)
        q, origin = pose["quaternion_wxyz"], tuple(pose["position_mm"])
        axes = [rotate(q, e) for e in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))]

        def local(v, point=True):
            v = sub(v, origin) if point else v
            return tuple(dot(v, a) for a in axes)

        foci = {0: [], 1: []}
        for launch, point, direction in finished:
            start = local(launch)
            for section, other in ((0, 1), (1, 0)):
                if abs(start[other]) < 1e-9 and abs(start[section]) > 1e-3:
                    self.assertLess(abs(local(direction, False)[other]), 1e-12, "the ray stays in its section")
                    foci[section].append(line_focus(start, local(point), local(direction, False), section))
        self.assertTrue(foci[0] and foci[1], foci)
        want_x = thick_plano_focus(LENS["R"], LENS["CT"])
        want_y = thick_plano_focus(LENS["RY"], LENS["CT"])
        for z in foci[0]:
            self.assertAlmostEqual(z, want_x, delta=0.01 + 1e-4 * want_x)
        for z in foci[1]:
            self.assertAlmostEqual(z, want_y, delta=0.01 + 1e-4 * want_y)
        self.assertAlmostEqual(max(foci[0]) - max(foci[1]), want_x - want_y, delta=0.05)


@requires_ocp
@requires_engine
class SaddleLensTest(FrameChecks, unittest.TestCase):
    """The vertex on the inner equator of a ring torus: R < 0 < Ry (a saddle)."""

    @classmethod
    def setUpClass(cls):
        cls.path = WORK.file("saddle.step", lambda: plano_toroidal_lens(SADDLE), "step")
        cls.imported = WORK.run(cls.path, "--material", str(WORK.glass), "--role", "lens")

    def test_numbers_and_frame(self):
        self.assert_imported(self.imported, "LENS")
        want = expected_plano_toroid(SADDLE)
        self.assertEqual([s[0] for s in want["surfaces"]], ["torus", "plane"])
        _, _, ry, r = want["surfaces"][0]
        self.assertLess(r, 0.0)
        self.assertGreater(ry, 0.0)
        self.assert_frame(self.imported, want["origin"], want["x"], want["y"], want["z"])
        self.assert_toroid_entry(self.imported.model()["model"]["surfaces"][0], ry, r)
        self.assert_toroid_row(self.imported.element()["surfaces"][0], ry, r, "ANALYTIC")
        self.assert_nothing_fitted(self.imported)

    def test_sag_matches_the_brep(self):
        self.assert_imported(self.imported, "LENS")
        self.assert_sag_matches_brep(self.imported, self.path, 0, sample_points(SADDLE["RIM"]))

    def test_rays(self):
        self.assert_imported(self.imported, "LENS")
        instance = self.imported.element()["instance_id"]
        rays, plane_at, z = engine_rays(self, self.imported, waist_mm=4.0, lead_mm=20.0, plane_z_mm=30.0)
        finished = trace_and_compare(self, rays, read_back(self.path),
                                     {f"{instance}/S1": (1.0, N_GLASS), f"{instance}/S2": (N_GLASS, 1.0)}, plane_at, z)
        self.assertEqual(len(finished), len(rays))


@requires_ocp
@requires_engine
class ToroidalMirrorTest(FrameChecks, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = WORK.file("mirror.step", lambda: toroidal_mirror(MIRROR), "step")
        cls.torus_faces = face_ids_of_kind(WORK.inspect(cls.path), "torus")

    def mirror(self, face):
        """The mirror imported into a bench Project (see ``Workspace.bench``)."""
        return WORK.run(self.path, "--role", "mirror", "--reflect", f"B1={face}", "--into", str(WORK.bench()))

    def test_fixture_has_two_torus_faces(self):
        self.assertEqual(len(self.torus_faces), 2, self.torus_faces)

    def test_any_face_of_the_torus(self):
        g = MIRROR
        vertex = PLACE.point((0.0, 0.0, 0.0))
        z = PLACE.vector((0.0, 0.0, 1.0))  # the coated face's outward normal at the vertex
        ry, r, y = expected_toroid(vertex, PLACE.point((0.0, 0.0, g["R"])), PLACE.vector((0.0, 1.0, 0.0)),
                                   abs(g["R"] - g["RY"]), z)
        self.assertAlmostEqual(r, g["R"], delta=1e-9)
        self.assertAlmostEqual(ry, g["RY"], delta=1e-9)
        for face in self.torus_faces:
            with self.subTest(face=face):
                imported = self.mirror(face)
                self.assert_imported(imported, "MIRROR")
                pose = component_pose(imported)
                q = pose["quaternion_wxyz"]
                close(self, pose["position_mm"], vertex, TOL_MM, "mirror vertex")
                close(self, rotate(q, (0.0, 0.0, 1.0)), z, 1e-7, "+Z = outward normal")
                close(self, rotate(q, (0.0, 1.0, 0.0)), y, 1e-7, "+Y = torus axis")
                surfaces = imported.model()["model"]["surfaces"]
                self.assertEqual(len(surfaces), 1)
                self.assertEqual(surfaces[0]["traced"], "REFLECTED")
                self.assert_toroid_entry(surfaces[0], ry, r)
                self.assert_toroid_row(imported.element()["surfaces"][0], ry, r, "ANALYTIC")
                self.assertEqual(sorted(imported.element()["surfaces"][0]["face_ids"]), sorted(self.torus_faces))
                self.assert_sag_matches_brep(imported, self.path, 0, sample_points(g["RIM"]))

    def test_reflected_rays(self):
        imported = self.mirror(self.torus_faces[-1])
        self.assert_imported(imported, "MIRROR")
        instance = imported.element()["instance_id"]
        rays, plane_at, z = engine_rays(self, imported, waist_mm=5.0, lead_mm=40.0, plane_z_mm=10.0, aim_sign=-1.0)
        finished = trace_and_compare(self, rays, read_back(self.path), {f"{instance}/S1": "reflect"}, plane_at, z)
        reflected = [r for r in rays if f"{instance}/S1" in r["surface_ids"]]
        self.assertEqual(len(reflected), len(rays), "every pupil ray meets the mirror")
        self.assertTrue(finished)


RECT_MIRRORS = (("rect_mirror.step", {}), ("rect_mirror_chamfered.step", {"chamfer": 0.4}),
                ("rect_mirror_rounded.step", {"corner": 1.0}))


@requires_ocp
@requires_engine
class RectangularToroidalMirrorTest(FrameChecks, unittest.TestCase):
    """A rectangular toroidal mirror stays a rectangle of the face's size with chamfered back edges or rounded corners
    (side planes along the light fix the outline; chamfers and corner rounds do not make it round)."""

    def test_outline_is_the_face_rectangle(self):
        g = RECT_MIRROR
        for name, extra in RECT_MIRRORS:
            with self.subTest(name):
                path = WORK.file(name, lambda e=extra: rect_toroidal_mirror(g, **e), "step")
                face = face_ids_of_kind(WORK.inspect(path), "torus")[0]
                imported = WORK.run(path, "--role", "mirror", "--reflect", f"B1={face}", "--into", str(WORK.bench()))
                self.assert_imported(imported, "MIRROR")
                model = imported.model()
                self.assertNotIn("edge_radius_mm", model["model"])
                self.assertEqual(model["design_geometry"]["kind"], "BOX")
                entry = model["model"]["surfaces"][0]
                for key in ("edge_half_widths_mm", "clear_half_widths_mm"):
                    widths = (model["model"] if key.startswith("edge") else entry).get(key, ["12", "3"])
                    close(self, [float(v) for v in widths], (g["HX"], g["HY"]), TOL_MM, key)
                self.assert_toroid_entry(entry, g["RY"], g["R"])
                self.assertEqual(model["frame"]["symmetry"], "NONE")
                self.assert_sag_matches_brep(imported, path, 0, [(x, y) for x in (-10.5, -6.0, 0.0, 5.0, 10.5)
                                                                 for y in (-2.0, 0.0, 1.5)])


@requires_ocp
@requires_engine
class ToroidAxisInGlassTest(FrameChecks, unittest.TestCase):
    """A rectangular saddle lens whose torus axis runs through the glass: a TOROIDAL lens (its torus axis, the body's
    only surface of revolution, is not taken for a rotational optical axis through the side faces)."""

    def test_toroidal_lens(self):
        g = AXIS_IN_GLASS
        z = canonical(PLACE.vector((0.0, 0.0, 1.0)))
        for name, fmt in (("axis_in_glass.step", "step"), ("axis_in_glass_faces.igs", "iges0")):
            with self.subTest(name):
                path = WORK.file(name, lambda: axis_in_glass_lens(g), fmt)
                imported = WORK.run(path, "--material", str(WORK.glass))
                self.assert_imported(imported, "LENS")
                vertex = PLACE.point((0.0, 0.0, 0.0))
                close(self, z, PLACE.vector((0.0, 0.0, 1.0)), 1e-12, "the default light enters at the toroid")
                y = canonical(PLACE.vector((0.0, 1.0, 0.0)))
                self.assert_frame(imported, vertex, cross(y, z), y, z)
                ry, r, _ = expected_toroid(vertex, PLACE.point((0.0, 0.0, g["R"])), PLACE.vector((0.0, 1.0, 0.0)),
                                           abs(g["R"] - g["RY"]), z)
                self.assertAlmostEqual(r, g["R"], delta=1e-9)
                self.assertAlmostEqual(ry, g["RY"], delta=1e-9)
                entries = imported.model()["model"]["surfaces"]
                self.assertEqual(len(entries), 2)
                self.assert_toroid_entry(entries[0], ry, r)
                self.assertNotIn("sag", entries[1])
                self.assertAlmostEqual(float(entries[1]["vertex_z_mm"]), g["CT"], delta=TOL_MM)
                close(self, [float(v) for v in imported.model()["model"]["edge_half_widths_mm"]], (g["HX"], g["HY"]),
                      TOL_MM, "edge half widths")
                self.assert_nothing_fitted(imported)
                self.assert_sag_matches_brep(imported, path, 0, [(x, y_) for x in (-2.7, 0.0, 1.5, 2.7)
                                                                 for y_ in (-5.5, -2.0, 0.0, 3.0, 5.5)])


def body_error(imported: Imported):
    bodies = imported.error.get("bodies") or []
    return bodies[0] if bodies else {}


class RefusalChecks(FrameChecks):
    """Assertions of refused and mechanical imports (a mixin of ``unittest.TestCase``)."""

    def assert_refused(self, imported: Imported, words: str):
        self.assertEqual(imported.code, 4, imported.describe())
        self.assertIsNotNone(imported.error, imported.stderr)
        self.assertEqual(imported.error["code"], "NOTHING_IMPORTED", imported.error)
        body = body_error(imported)
        self.assertEqual(body.get("code"), "OPTIC_NOT_RECOGNIZED", imported.error)
        self.assertIn(words, body.get("message", ""), imported.error)
        self.assertIsNone(imported.project, "nothing is written")

    def assert_mechanical(self, imported: Imported):
        self.assertEqual(imported.code, 0, imported.describe())
        self.assertEqual(imported.report["elements"], [])
        self.assertTrue(imported.report["mechanics"])
        self.assertEqual(imported.report["bodies"][0]["role"], "mechanical")

    def lens(self, name, build, *extra):
        return WORK.run(WORK.file(name, build, "step"), "--material", str(WORK.glass), *extra)


@requires_ocp
@requires_engine
class ToroidRefusalTest(RefusalChecks, unittest.TestCase):
    def test_spindle_on_its_own_axis(self):
        for name, build in SPINDLES:
            with self.subTest(name):
                self.assert_refused(self.lens(name, build, "--role", "lens"), "own axis")

    def test_spindle_is_never_fitted(self):
        for name, build in SPINDLES:
            with self.subTest(name):
                self.assert_refused(self.lens(name, build, "--role", "lens", "--fit-aspheres"), "own axis")

    def test_iges_spindle_on_its_own_axis(self):
        for fmt in ("iges0", "iges1"):
            for extra in ((), ("--fit-aspheres",)):
                with self.subTest(fmt=fmt, extra=extra):
                    path = WORK.file(f"spindle_lemon_{fmt}.igs", spindle_lens, fmt)
                    self.assert_refused(WORK.run(path, "--material", str(WORK.glass), "--role", "lens", *extra),
                                        "own axis")

    def test_decentred_round_rim(self):
        self.assert_refused(self.lens("decentred_lens.step", decentred_lens, "--role", "lens"),
                            "off the toroid's vertex line")
        path = WORK.file("decentred_mirror.step", decentred_mirror, "step")
        face = face_ids_of_kind(WORK.inspect(path), "torus")[0]
        self.assert_refused(WORK.run(path, "--role", "mirror", "--reflect", f"B1={face}", "--into", str(WORK.bench())),
                            "off the toroid's vertex line")

    def test_off_branch_patch(self):
        self.assert_refused(self.lens("branch.step", off_branch_lens, "--role", "lens"), "branch")

    def test_ambiguous_axis(self):
        self.assert_refused(self.lens("ambiguous.step", ambiguous_piece, "--role", "lens"), "ambiguous")

    def test_ambiguous_axis_resolved_by_direction(self):
        g = AMBIGUOUS
        centre = PLACE.point((0.0, 0.0, 0.0))
        for axis in ambiguous_axes():
            light = PLACE.vector(axis)
            with self.subTest(axis=axis):
                imported = self.lens("ambiguous.step", ambiguous_piece, "--role", "lens",
                                     "--axis-direction=" + ",".join(repr(c) for c in light))
                self.assert_imported(imported, "LENS")
                vertex = add(centre, mul(light, g["major"] - g["minor"]))
                ry, r, y = expected_toroid(vertex, centre, PLACE.vector((0.0, 1.0, 0.0)), g["major"], light)
                self.assertAlmostEqual(r, -(g["major"] - g["minor"]), delta=1e-9)
                self.assertAlmostEqual(ry, g["minor"], delta=1e-9)
                self.assert_frame(imported, vertex, cross(y, light), y, light)
                entries = imported.model()["model"]["surfaces"]
                self.assertEqual(len(entries), 2)
                self.assert_toroid_entry(entries[0], ry, r)
                self.assertNotIn("sag", entries[1])
                self.assertAlmostEqual(float(entries[1]["vertex_z_mm"]), g["plane"] - (g["major"] - g["minor"]),
                                       delta=TOL_MM)
                self.assert_nothing_fitted(imported)

    def test_mirror_needs_a_named_face(self):
        imported = WORK.run(WORK.file("mirror.step", lambda: toroidal_mirror(MIRROR), "step"), "--role", "mirror")
        self.assertEqual(imported.code, 4, imported.describe())
        self.assertEqual(imported.error["code"], "MIRROR_FACE_REQUIRED", imported.error)

    def test_a_refused_body_bound_to_glass_is_never_mechanics(self):
        """``--material`` on the file's only body states it is an optic: refused, never opaque mechanics; it imports as
        mechanics only when asked (``--role mechanical``)."""
        for name, build in SPINDLES + (("branch.step", off_branch_lens), ("ambiguous.step", ambiguous_piece),
                                       ("decentred_lens.step", decentred_lens)):
            with self.subTest(name):
                self.assert_refused(self.lens(name, build), "never as opaque mechanics")
                self.assert_mechanical(WORK.run(WORK.file(name, build, "step"), "--role", "mechanical"))


@requires_ocp
@requires_engine
class ToroidalBlendTest(RefusalChecks, unittest.TestCase):
    def test_tangent_blends_are_no_optic(self):
        for name, build in (("half_disc.step", full_round_half_disc), ("d_tab.step", filleted_d_tab)):
            with self.subTest(name):
                path = WORK.file(name, build, "step")
                self.assertTrue(any(surface_type(f) == "Torus" for f in faces_of(read_back(path))))
                body = WORK.inspect(path)["bodies"][0]
                self.assertFalse(body.get("optic", {}).get("recognized"), body.get("optic"))
                imported = self.lens(name, build, "--role", "lens")
                self.assertEqual(imported.code, 4, imported.describe())
                self.assertEqual(imported.error["code"], "NOTHING_IMPORTED", imported.error)
                self.assertEqual(body_error(imported).get("code"), "OPTIC_NOT_RECOGNIZED", imported.error)
                self.assertNotIn("torus", body_error(imported).get("message", ""), imported.error)

    def test_fillet_between_free_form_faces(self):
        """The knob's fillet meets no analytic face (no tangency test applies): its toroid is undefined across its
        clear aperture, so it is no optic, mechanics under --role auto and refused under --role lens."""
        path = WORK.file("knob.step", moulded_knob, "step")
        body = WORK.inspect(path)["bodies"][0]
        self.assertFalse(body.get("optic", {}).get("recognized"), body.get("optic"))
        self.assert_refused(self.lens("knob.step", moulded_knob), "never as opaque mechanics")
        self.assert_mechanical(WORK.run(WORK.file("knob.step", moulded_knob, "step"), "--role", "mechanical"))
        self.assert_refused(self.lens("knob.step", moulded_knob, "--role", "lens"), "undefined")

    def test_a_face_turning_parallel_to_the_light_is_refused(self):
        self.assert_refused(self.lens("groove.step", grooved_half_round_bar, "--role", "lens"), "parallel to the light")


@requires_ocp
@requires_engine
class ToroidalFilletTest(FrameChecks, unittest.TestCase):
    def test_filleted_window_is_a_window_of_planes(self):
        for name, fmt in (("window.step", "step"), ("window_faces.igs", "iges0")):
            with self.subTest(name):
                path = WORK.file(name, filleted_window, fmt)
                imported = WORK.run(path, "--material", str(WORK.glass))
                self.assert_imported(imported, "WINDOW")
                entries = imported.model()["model"]["surfaces"]
                self.assertEqual(len(entries), 2)
                for entry in entries:
                    self.assertNotIn("sag", entry)
                    self.assertNotIn("radius_mm", entry)
                self.assertEqual([r["kind"] for r in imported.element()["surfaces"]], ["plane", "plane"])
                z = canonical(PLACE.vector((0.0, 0.0, 1.0)))
                pose = component_pose(imported)
                close(self, rotate(pose["quaternion_wxyz"], (0.0, 0.0, 1.0)), z, 1e-7, "window axis")
                self.assertAlmostEqual(float(entries[1]["vertex_z_mm"]), 3.0, delta=TOL_MM)

    def test_filleted_bosses_are_no_optic(self):
        """Placed obliquely: 'cad inspect' recognizes no optic (no toroidal lens on a fillet's tangent edge)."""
        path = WORK.file("bosses.step", filleted_bosses, "step")
        self.assertEqual(sum(surface_type(f) == "Torus" for f in faces_of(read_back(path))), 4)
        body = WORK.inspect(path)["bodies"][0]
        self.assertFalse(body.get("optic", {}).get("recognized"), body.get("optic"))

    def test_filleted_bosses_stay_mechanical(self):
        """No optic: with a material (the only body bound to glass) it is refused, never opaque mechanics; without one
        (--role auto) it is opaque mechanics. The part is imported as built (not placed obliquely)."""
        path = WORK.file("bosses_unplaced.step", filleted_bosses, "step", placed=False)
        refused = WORK.run(path, "--material", str(WORK.glass))
        self.assertEqual((refused.code, (refused.error or {}).get("code")), (4, "NOTHING_IMPORTED"), refused.describe())
        self.assertIn("never as opaque mechanics", body_error(refused).get("message", ""))
        imported = WORK.run(path)
        self.assertEqual(imported.code, 0, imported.describe())
        self.assertEqual(imported.report["elements"], [])
        self.assertTrue(imported.report["mechanics"])
        self.assertEqual(imported.report["bodies"][0]["role"], "mechanical")
        self.assertFalse(imported.report["bodies"][0].get("optic", {}).get("recognized"))


if __name__ == "__main__":
    unittest.main()
