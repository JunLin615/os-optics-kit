"""Cylindrical lenses through ``os-optics-kit cad import``: the outline seen along the light (round or rectangular) taken
from the body itself, whatever its rim faces are stored as, and cylinders written as B-spline sweeps.

Translated vendor files store a round cylindrical lens's rim as B-spline faces that lie up to about 1e-3 mm off the
circle they stand for, beyond the analytic recognition tolerance; the outline was then taken as the bounding square, a
lens body reaching into four corners that hold no glass, which its ring mount overlaps. Every part here is built with
Open CASCADE (``OCP``) in a local frame (vertex at the origin, light +Z, the cylinder's axis along local X), placed
obliquely by the rigid motion of ``tests.test_cad_toroid`` (no axis of the part is a CAD axis), written as STEP (AP214)
into a temporary directory and imported by the real command (``os_optics_kit.cad_tool.main``, in-process). The written
Project and report are checked against the construction and against independent Open CASCADE operations on the file
read back by a separate reader.

Classes:

* ``RoundSplineRimTest``: a plano-convex cylindrical lens (R = 30, centre thickness 5) whose rim is the sweep along Z of
  two cubic B-spline halves through points of a circle (radius 8 - 0.001; between them it passes up to 8.8e-4 mm off
  it, as vendor rims do: no analytic face): ``cad inspect`` names the rim faces ``other`` and the optic a ROUND
  ``CYLINDRICAL_LENS``; the model's edge radius holds every rim point (sampled independently on the read-back B-Rep) and
  stays within the rim's approximation of the circle. Engine pupil rays (collimated, rings out past the rim) against
  lines through the read-back B-Rep: a ray meets the glass in the Engine exactly when its line meets the B-Rep; rays at
  the centre and at 0.97 of the rim are refracted as the OCCT trace with Snell's law is (1e-6 mm, 1e-6), rays outside
  the circle but inside its bounding square (where the square outline put glass) pass straight to the plane.
* ``MountedSplineRimTest``: a plano-concave cylindrical lens (R = 20) of the same B-spline rim seated in a ring: an exact
  bore of radius 8 and a shoulder (opening radius 7.4) on which the flat face rests. Independently: the solids share no
  volume and touch; points just above and below the shoulder at the flat face are in the ring and in the glass (the
  ring seats the lens). ``--body B1=mechanical --body B2=lens`` imports (exit 0, Engine check FULL, no
  ``OPTICAL_BODIES_OVERLAP``) with the lens ROUND inside the bore.
* ``RectangularRimTest``: a 14 x 10 plano-convex cylindrical lens with plane sides is RECTANGULAR (half widths 7, 5) with
  no outline note, and so is the same lens with every face written as a B-spline (``BRepBuilderAPI_NurbsConvert``);
  Engine rays inside, near the corners and outside the rectangle against the B-Rep as above. With its four corners
  rounded (radius 0.5) or cut 0.4 mm along each side it is still RECTANGULAR (7, 5), noted ``OUTLINE_APPROXIMATED``
  with the corner's distance from the glass.
* ``OutlineRefusalTest``: a round rim 0.5 mm off the cylinder's vertex line across its axis (more than 0.01 of the
  rim's reach) is refused (``OPTIC_NOT_RECOGNIZED``, exit 4 for ``--role lens``); 0.04 mm off it is ROUND, noted
  ``OUTLINE_NOT_CENTRED``, its edge radius holding the body; a hexagonal outline and the rectangle with corners cut
  2.5 mm along each side (an octagon: neither a circle nor a rectangle, a circle or rectangle holding it reaches more
  than 0.01 of its reach past it) are refused; a rod-type cylindrical lens (the rod's axis inside the glass) with a
  trapezoidal outline is refused as a cylindrical lens, not taken as the window between its end faces.
* ``BSplineCylinderTest``: rectangular lenses whose every face is a B-spline and whose curved face is a cubic x linear
  sweep of a profile through points of a circle (R = 6) rippled radially by ``A cos(4 pi s)`` along the arc (the
  minimax cylinder is the circle, at distance A; Open CASCADE's conversion finds none): A = 9e-5 is a cylinder (R = 6,
  deviation within 1e-4, basis ``RECOGNIZED``), A = 1.2e-4 is no optic (free-form).

The tests need Open CASCADE (``OCP``) and the Engine (``os_optics``); without either they are skipped (with
``OS_OPTICS_KIT_REQUIRE_CAD=1`` a missing ``OCP`` is a failure).
"""

from __future__ import annotations

import math
from pathlib import Path
import unittest

from tests.test_cad_toroid import (HAS_OCP, N_GLASS, BRepRays, Imported, Placement, Workspace, _pnt, box, common,
                                   cut, cylinder, dot, engine_rays, fillet_lines, read_back, rotate, sub,
                                   trace_and_compare, write_step, requires_ocp)
from tests.workflow_fixtures import TempDir, requires_engine

# Plano-convex: cylinder axis along local X through (0, 0, R), glass up to the plane z = CT inside the rim.
ROUND = {"R": 30.0, "CT": 5.0, "RIM": 8.0}
# Plano-concave in a ring: glass from the concave face (axis through (0, 0, -R)) up to z = CT; the ring's exact bore
# has radius RIM, its shoulder at z = CT opens to RIM - LIP.
MOUNTED = {"R": 20.0, "CT": 3.0, "RIM": 8.0, "LIP": 0.6, "OUTER": 10.0}
# The B-spline rim interpolates the circle this much inside RIM (vendor rims lie inside their bore).
SPLINE_INSET = 0.001
RECT = {"R": 30.0, "CT": 5.0, "HX": 7.0, "HY": 5.0}
RIPPLED = {"R": 6.0, "HX": 4.0, "HY": 3.0, "CT": 3.0}
#: rays launched this close to a rim are not classified (the rim's B-spline passes the circle by up to 1e-3 mm)
RIM_BAND_MM = 0.05


# ------------------------------------------------------------------------------------------------------- OCP parts

def _points_array(n):
    try:
        from OCP.TColgp import TColgp_Array1OfPnt  # type: ignore[attr-defined]
    except ImportError:  # (newer OCP wheels)
        from OCP.OCP.collections import Array1_gp_Pnt as TColgp_Array1OfPnt
    return TColgp_Array1OfPnt(1, n)


def _bspline(points):
    """The cubic C2 B-spline curve through ``points`` (non-rational)."""
    from OCP.GeomAPI import GeomAPI_PointsToBSpline
    from OCP.GeomAbs import GeomAbs_C2

    array = _points_array(len(points))
    for i, p in enumerate(points, start=1):
        array.SetValue(i, _pnt(p))
    return GeomAPI_PointsToBSpline(array, 3, 3, GeomAbs_C2, 1e-9).Curve()


def spline_rim_prism(radius, z0, z1, per_half=9):
    """The solid swept along Z from z0 to z1 by a closed wire of two cubic B-spline halves, each through ``per_half`` + 1
    points of the circle of ``radius`` about the Z axis (a translated CAD rim)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    wire = BRepBuilderAPI_MakeWire()
    for half in (0, 1):
        angles = [math.pi * (half + i / per_half) for i in range(per_half + 1)]
        wire.Add(BRepBuilderAPI_MakeEdge(_bspline([(radius * math.cos(a), radius * math.sin(a), z0)
                                                   for a in angles])).Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, z1 - z0)).Shape()


def polygon_prism(corners, z0, z1):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    polygon = BRepBuilderAPI_MakePolygon()
    for x, y in corners:
        polygon.Add(_pnt((x, y, z0)))
    polygon.Close()
    face = BRepBuilderAPI_MakeFace(polygon.Wire(), True).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, z1 - z0)).Shape()


def optical_cylinder(radius, sign=1.0):
    """The cylinder of ``radius`` along local X through (0, 0, sign radius): its surface passes the origin."""
    return cylinder((-100.0, 0.0, sign * radius), (1.0, 0.0, 0.0), radius, 200.0)


def round_lens():
    g = ROUND
    return common(optical_cylinder(g["R"]), spline_rim_prism(g["RIM"] - SPLINE_INSET, -1.0, g["CT"]))


def mounted_glass():
    g = MOUNTED
    return cut(spline_rim_prism(g["RIM"] - SPLINE_INSET, -2.5, g["CT"]), optical_cylinder(g["R"], -1.0))


def mounted_ring():
    g = MOUNTED
    z = (0.0, 0.0, 1.0)
    ring = cut(cylinder((0.0, 0.0, -4.0), z, g["OUTER"], g["CT"] + 5.5), cylinder((0.0, 0.0, -5.0), z, g["RIM"],
                                                                                  g["CT"] + 5.0))
    return cut(ring, cylinder((0.0, 0.0, -6.0), z, g["RIM"] - g["LIP"], g["CT"] + 12.0))


def mounted_assembly():
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    builder.Add(compound, mounted_ring())
    builder.Add(compound, mounted_glass())
    return compound


def rect_lens(corner=0.0, nurbs=False):
    g = RECT
    shape = common(optical_cylinder(g["R"]), box((-g["HX"], -g["HY"], -1.0), (g["HX"], g["HY"], g["CT"])))
    if corner:
        shape = fillet_lines(shape, corner, (0.0, 0.0, 1.0))
    if nurbs:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert

        shape = BRepBuilderAPI_NurbsConvert(shape, True).Shape()
    return shape


def decentred_lens(dy):
    """The plano-convex lens of ``ROUND`` with an exact round rim centred ``dy`` off the vertex line, across the
    cylinder's axis."""
    g = ROUND
    return common(optical_cylinder(g["R"]), cylinder((0.0, dy, -1.0), (0.0, 0.0, 1.0), g["RIM"], g["CT"] + 1.0))


def rod_lens():
    """A rod-type plano-convex cylindrical lens: a rod of radius 5 along local X (length 14) cut by the plane z = 3
    and by sides that widen along the rod (a trapezoid seen along the light): the rod axis runs inside the glass, so a
    window between its round end faces along the rod axis also spans it."""
    rod = cylinder((-7.0, 0.0, 0.0), (1.0, 0.0, 0.0), 5.0, 14.0)
    return common(rod, polygon_prism([(-8.0, -3.1), (8.0, -3.9), (8.0, 3.9), (-8.0, 3.1)], -6.0, 3.0))


def chamfered_rect_lens(leg):
    """The rectangular lens of ``RECT`` with its four corners cut at 45 degrees, ``leg`` mm along each side."""
    g = RECT
    hx, hy = g["HX"], g["HY"]
    corners = [(hx - leg, -hy), (hx, -hy + leg), (hx, hy - leg), (hx - leg, hy), (-hx + leg, hy), (-hx, hy - leg),
               (-hx, -hy + leg), (-hx + leg, -hy)]
    return common(optical_cylinder(g["R"]), polygon_prism(corners, -1.0, g["CT"]))


def hexagon_lens():
    g = ROUND
    corners = [(g["RIM"] * math.cos(k * math.pi / 3), g["RIM"] * math.sin(k * math.pi / 3)) for k in range(6)]
    return common(optical_cylinder(g["R"]), polygon_prism(corners, -1.0, g["CT"]))


def rippled_lens(amplitude, points=13):
    """A rectangular plano-convex lens, every face a B-spline: the curved face swept along X by a cubic B-spline through
    ``points`` points of the circle of radius R about (0, 0, R), rippled radially by ``amplitude cos(4 pi s)``."""
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire,
                                    BRepBuilderAPI_NurbsConvert)
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    g = RIPPLED
    phi = math.asin(g["HY"] / g["R"])
    profile = []
    for i in range(points):
        s = i / (points - 1)
        a = -phi + 2 * phi * s
        r = g["R"] + amplitude * math.cos(4 * math.pi * s)
        profile.append((-g["HX"], r * math.sin(a), g["R"] - r * math.cos(a)))
    first, last = profile[0], profile[-1]
    top_last, top_first = (-g["HX"], last[1], g["CT"]), (-g["HX"], first[1], g["CT"])
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(_bspline(profile)).Edge())
    for a, b in ((last, top_last), (top_last, top_first), (top_first, first)):
        wire.Add(BRepBuilderAPI_MakeEdge(_pnt(a), _pnt(b)).Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
    solid = BRepPrimAPI_MakePrism(face, gp_Vec(2 * g["HX"], 0.0, 0.0)).Shape()
    return BRepBuilderAPI_NurbsConvert(solid, True).Shape()


def solids_of(shape):
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out = []
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    while explorer.More():
        out.append(TopoDS.Solid(explorer.Current()))
        explorer.Next()
    return out


def volume(shape):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def state(solid, point):
    """``IN``, ``OUT`` or ``ON`` of a point against a solid (Open CASCADE's classifier)."""
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier

    classifier = BRepClass3d_SolidClassifier(solid, _pnt(point), 1e-7)
    return str(classifier.State()).rsplit("_", 1)[-1]


def boundary_points(shape, per_edge=400):
    """Points along every edge of ``shape`` (CAD frame)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out = []
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    while explorer.More():
        edge = TopoDS.Edge(explorer.Current())
        if not BRep_Tool.Degenerated_s(edge):
            curve = BRepAdaptor_Curve(edge)
            t0, t1 = curve.FirstParameter(), curve.LastParameter()
            for k in range(per_edge + 1):
                p = curve.Value(t0 + (t1 - t0) * k / per_edge)
                out.append((p.X(), p.Y(), p.Z()))
        explorer.Next()
    return out


# ------------------------------------------------------------------------------------------------------- workspace

class RimWorkspace(Workspace):
    """``tests.test_cad_toroid.Workspace`` writing STEP placed by this module's placement."""

    def file(self, name: str, build, fmt: str = "step", placed: bool = True) -> Path:
        if name not in self.files:
            shape = PLACE.shape(build()) if placed else build()
            self.files[name] = write_step(self.root / name, shape)
        return self.files[name]

    def lens(self, name, build, *args):
        path = self.file(name, build)
        return path, self.run(path, "--role", "lens", "--material", str(self.glass), *args)


WORK: RimWorkspace | None = None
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
    WORK = RimWorkspace(_TEMP.__enter__())


def tearDownModule():  # noqa: N802 - unittest hook
    if not HAS_OCP:
        return
    from OCP.Message import Message

    messenger = Message.DefaultMessenger_s()
    for printer in _PRINTERS:
        messenger.AddPrinter(printer)
    _TEMP.__exit__(None, None, None)


# ------------------------------------------------------------------------------------------------------- checks

class ElementFrame:
    """The element frame of an import: CAD points to element coordinates (origin = the first vertex)."""

    def __init__(self, imported: Imported, k: int = 0):
        pose = imported.element(k)["pose_in_cad"]
        q = pose["quaternion_wxyz"]
        self.origin = tuple(pose["position_mm"])
        self.axes = [rotate(q, e) for e in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))]

    def local(self, p):
        v = sub(p, self.origin)
        return tuple(dot(v, a) for a in self.axes)


def surfaces_of(imported: Imported, k: int = 0) -> dict:
    return {s["surface_id"]: s for s in imported.model(k)["model"]["surfaces"]}


def warning_codes(imported: Imported, k: int = 0) -> list:
    return [w["code"] for w in imported.element(k).get("warnings", [])]


def check_rays(test, imported: Imported, path: Path, *, waist_mm, inside, classes):
    """Engine pupil rays of the element alone against lines through the read-back B-Rep: every ray launched more than
    ``RIM_BAND_MM`` from the rim meets the glass in the Engine (an event on one of the element's surfaces; a ray that
    meets no surface ends ``NOT_FOLLOWED``, and goes on in the branch beside the lens where the Engine traces that light)
    exactly when its line meets the B-Rep and ``inside(x, y)`` (element frame) says it should; the rays the Engine
    follows agree with the OCCT trace event by event (``trace_and_compare``) and reach the plane. ``classes`` maps a name to a test ``(x, y) -> bool``; each class must hold at least one ray.
    Returns the counts."""
    instance = imported.element()["instance_id"]
    rays, plane_at, z = engine_rays(test, imported, waist_mm=waist_mm, lead_mm=10.0, plane_z_mm=40.0)
    frame = ElementFrame(imported)
    brep = BRepRays(read_back(path))
    counts = {name: 0 for name in classes}
    followed = [r for r in rays if len(r["surface_ids"]) > 1]
    for ray in rays:
        launch = tuple(ray["points_mm"][0])
        x, y, _ = frame.local(launch)
        verdict = inside(x, y)
        if verdict is None:
            continue
        # step 0 is the source, or the surface a branch starts at -- the light beside the lens is a branch born at its
        # first face (os-optics d1a2aeb) -- not an event on it
        in_engine = any(sid and sid.startswith(f"{instance}/") for sid in ray["surface_ids"][1:])
        in_brep = bool(brep.hits(launch, tuple(ray["directions"][0])))
        test.assertEqual(in_engine, in_brep, f"ray from local ({x:.4f}, {y:.4f}): Engine glass {in_engine}, CAD {in_brep}")
        test.assertEqual(in_brep, verdict, f"ray from local ({x:.4f}, {y:.4f}): CAD glass {in_brep}")
        for name, member in classes.items():
            if member(x, y):
                counts[name] += 1
    for name, count in counts.items():
        test.assertGreater(count, 0, f"no ray of class {name}: {counts}")
    finished = trace_and_compare(test, followed, read_back(path),
                                 {f"{instance}/S1": (1.0, N_GLASS), f"{instance}/S2": (N_GLASS, 1.0)}, plane_at, z)
    test.assertEqual(len(finished), len(followed), "every followed ray reaches the plane")
    return counts


def round_inside(rim):
    def inside(x, y):
        r = math.hypot(x, y)
        return None if abs(r - rim) < RIM_BAND_MM else r < rim
    return inside


# ------------------------------------------------------------------------------------------------------- tests

@requires_ocp
@requires_engine
class RoundSplineRimTest(unittest.TestCase):
    """A round plano-convex cylindrical lens whose rim is B-spline sweeps: ROUND, edge radius on the rim, rays."""

    @classmethod
    def setUpClass(cls):
        cls.path, cls.imported = WORK.lens("round.step", round_lens)

    def test_inspect_round_with_free_form_rim(self):
        report = WORK.inspect(self.path)
        body = report["bodies"][0]
        kinds = sorted(f["kind"] for f in body["face_list"])
        self.assertEqual(kinds, ["cylinder", "other", "other", "plane"], "the fixture's rim is no analytic face")
        self.assertTrue(body["optic"]["recognized"], body["optic"])
        self.assertEqual((body["optic"]["kind"], body["optic"]["outline"]), ("CYLINDRICAL_LENS", "ROUND"))

    def test_model_is_round_on_the_rim(self):
        imported = self.imported
        self.assertEqual(imported.code, 0, imported.describe())
        model = imported.model()["model"]
        self.assertNotIn("edge_half_widths_mm", model)
        edge = float(model["edge_radius_mm"])
        frame = ElementFrame(imported)
        reach = max(math.hypot(*frame.local(p)[:2]) for p in boundary_points(read_back(self.path)))
        self.assertGreaterEqual(edge, reach - 1e-6, "the round outline holds every rim point")
        self.assertLessEqual(edge, ROUND["RIM"], "no larger than the circle the rim stands for")
        self.assertLess(ROUND["RIM"] - edge, 2e-3)
        s1 = surfaces_of(imported)["S1"]
        self.assertEqual(s1.get("cylinder_axis"), "X")
        self.assertAlmostEqual(abs(float(s1["radius_mm"])), ROUND["R"], delta=1e-9)
        self.assertNotIn("OUTLINE_APPROXIMATED", warning_codes(imported))

    def test_rays_centre_edge_and_outside_corners(self):
        rim = ROUND["RIM"]
        counts = check_rays(self, self.imported, self.path, waist_mm=12.0, inside=round_inside(rim), classes={
            "centre": lambda x, y: math.hypot(x, y) < 0.3 * rim,
            "edge": lambda x, y: 0.9 * rim < math.hypot(x, y) < rim,
            "outside corner": lambda x, y: math.hypot(x, y) > rim and abs(x) < rim and abs(y) < rim})
        self.assertGreaterEqual(counts["outside corner"], 4, counts)


@requires_ocp
@requires_engine
class MountedSplineRimTest(unittest.TestCase):
    """A plano-concave cylindrical lens of B-spline rim seated in a ring with an exact bore: imports without overlap."""

    @classmethod
    def setUpClass(cls):
        cls.path = WORK.file("mounted.step", mounted_assembly)
        cls.imported = WORK.run(cls.path, "--body", "B1=mechanical", "--body", "B2=lens",
                                "--material", f"B2={WORK.glass}")

    def test_parts_touch_and_the_ring_seats_the_lens(self):
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape

        ring, glass = solids_of(read_back(self.path))
        self.assertLess(volume(BRepAlgoAPI_Common(ring, glass).Shape()), 1e-6, "the parts share no volume")
        self.assertLess(BRepExtrema_DistShapeShape(ring, glass).Value(), 1e-7, "the parts touch")
        g = MOUNTED
        r = g["RIM"] - g["LIP"] / 2  # over the shoulder
        for angle in range(0, 360, 45):
            a = math.radians(angle)
            above = PLACE.point((r * math.cos(a), r * math.sin(a), g["CT"] + 0.01))
            below = PLACE.point((r * math.cos(a), r * math.sin(a), g["CT"] - 0.01))
            self.assertEqual(state(ring, above), "IN", f"ring over the flat face at {angle} deg")
            self.assertEqual(state(glass, below), "IN", f"glass under the shoulder at {angle} deg")

    def test_import_round_inside_the_bore(self):
        imported = self.imported
        self.assertEqual(imported.code, 0, imported.describe())
        codes = [i["code"] for i in imported.report["check"].get("issues", [])]
        self.assertNotIn("OPTICAL_BODIES_OVERLAP", codes)
        self.assertEqual(imported.report["check"]["level"], "FULL")
        element = imported.element()
        self.assertEqual(element["kind"], "CYLINDRICAL_LENS")
        model = imported.model()["model"]
        self.assertNotIn("edge_half_widths_mm", model)
        edge = float(model["edge_radius_mm"])
        self.assertLessEqual(edge, MOUNTED["RIM"], "the round outline stays inside the bore")
        self.assertLess(MOUNTED["RIM"] - edge, 2e-3)
        s1 = surfaces_of(imported)["S1"]
        self.assertAlmostEqual(abs(float(s1["radius_mm"])), MOUNTED["R"], delta=1e-9)


@requires_ocp
@requires_engine
class RectangularRimTest(unittest.TestCase):
    """Rectangular cylindrical lenses stay rectangular: plane sides, B-spline sides, rounded corners."""

    def assert_rectangle(self, imported, notes=()):
        self.assertEqual(imported.code, 0, imported.describe())
        model = imported.model()["model"]
        self.assertNotIn("edge_radius_mm", model)
        hx, hy = (float(v) for v in model["edge_half_widths_mm"])
        self.assertAlmostEqual(hx, RECT["HX"], delta=1e-4)
        self.assertAlmostEqual(hy, RECT["HY"], delta=1e-4)
        self.assertEqual([c for c in warning_codes(imported) if c.startswith("OUTLINE_")], list(notes))

    def test_plane_sides(self):
        path, imported = WORK.lens("rect.step", rect_lens)
        self.assert_rectangle(imported)
        hx, hy = RECT["HX"], RECT["HY"]

        def inside(x, y):
            if min(abs(abs(x) - hx), abs(abs(y) - hy)) < RIM_BAND_MM and abs(x) < hx + RIM_BAND_MM \
                    and abs(y) < hy + RIM_BAND_MM:
                return None
            return abs(x) < hx and abs(y) < hy

        check_rays(self, imported, path, waist_mm=8.0, inside=inside, classes={
            "centre": lambda x, y: math.hypot(x, y) < 0.3 * hy,
            "near a corner": lambda x, y: 0.6 * hx < abs(x) < hx and 0.6 * hy < abs(y) < hy,
            "outside": lambda x, y: abs(x) > hx or abs(y) > hy})

    def test_bspline_sides(self):
        _, imported = WORK.lens("rect-nurbs.step", lambda: rect_lens(nurbs=True))
        self.assert_rectangle(imported)

    def test_small_chamfers(self):
        _, imported = WORK.lens("rect-chamfer.step", lambda: chamfered_rect_lens(0.4))
        self.assert_rectangle(imported, ("OUTLINE_APPROXIMATED",))
        note = next(w for w in imported.element()["warnings"] if w["code"] == "OUTLINE_APPROXIMATED")
        self.assertIn(f"{0.4 / math.sqrt(2):.6g} mm", note["message"])  # the corner's distance from the glass

    def test_rounded_corners(self):
        _, imported = WORK.lens("rect-rounded.step", lambda: rect_lens(corner=0.5))
        self.assert_rectangle(imported, ("OUTLINE_APPROXIMATED",))
        note = next(w for w in imported.element()["warnings"] if w["code"] == "OUTLINE_APPROXIMATED")
        self.assertIn("chamfered or rounded", note["message"])


@requires_ocp
@requires_engine
class OutlineRefusalTest(unittest.TestCase):
    """Outlines the Engine's centred circle or rectangle does not hold: refused, or noted when slightly off."""

    def assert_refused(self, name, build, words):
        path, imported = WORK.lens(name, build)
        self.assertEqual(imported.code, 4, imported.describe())
        optic = WORK.inspect(path)["bodies"][0]["optic"]
        self.assertFalse(optic["recognized"], optic)
        self.assertEqual(optic["code"], "OPTIC_NOT_RECOGNIZED")
        self.assertIn(words, optic["message"])

    def test_decentred_rim_refused(self):
        self.assert_refused("decentred.step", lambda: decentred_lens(0.5), "off the optical axis")

    def test_slightly_decentred_rim_noted(self):
        _, imported = WORK.lens("decentred-slightly.step", lambda: decentred_lens(0.04))
        self.assertEqual(imported.code, 0, imported.describe())
        self.assertIn("OUTLINE_NOT_CENTRED", warning_codes(imported))
        edge = float(imported.model()["model"]["edge_radius_mm"])
        self.assertGreaterEqual(edge, ROUND["RIM"] + 0.04 - 1e-6, "the centred outline holds the body")

    def test_large_chamfers_refused(self):
        """Corners cut 2.5 mm along 10 and 14 mm sides: an octagon, which its rectangle overstates by 1.77 mm."""
        self.assert_refused("rect-octagon.step", lambda: chamfered_rect_lens(2.5), "neither a circle nor a rectangle")

    def test_rod_lens_outline_refused_not_a_window(self):
        """A cylindrical lens whose outline is refused stays refused: not the window along its cylinder's axis."""
        self.assert_refused("rod-trapezoid.step", rod_lens, "cylindrical lens:")
        report = WORK.inspect(WORK.files["rod-trapezoid.step"])
        self.assertIn("optical_faces", report["bodies"][0]["optic"])

    def test_hexagon_refused(self):
        self.assert_refused("hexagon.step", hexagon_lens, "neither a circle nor a rectangle")


@requires_ocp
@requires_engine
class BSplineCylinderTest(unittest.TestCase):
    """A cylinder written as a cubic x linear B-spline sweep: within 1e-4 a cylinder, beyond it no optic."""

    def test_within_tolerance(self):
        path, imported = WORK.lens("rippled-9e-5.step", lambda: rippled_lens(9e-5))
        self.assertEqual(imported.code, 0, imported.describe())
        report = WORK.inspect(path)
        body = report["bodies"][0]
        self.assertEqual((body["optic"]["kind"], body["optic"]["outline"]), ("CYLINDRICAL_LENS", "RECTANGULAR"))
        curved = [f for f in body["face_list"] if f["kind"] == "cylinder"]
        self.assertEqual(len(curved), 1, body["face_list"])
        self.assertEqual(curved[0]["basis"], "RECOGNIZED")
        self.assertEqual(curved[0]["stored_as"], "B_SPLINE")
        self.assertAlmostEqual(curved[0]["radius_mm"], RIPPLED["R"], delta=1e-6)
        # the minimax cylinder is the circle the profile ripples about, at the ripple's amplitude
        self.assertAlmostEqual(curved[0]["deviation_mm"], 9e-5, delta=1e-6)
        self.assertEqual(imported.element()["accuracy"]["basis"], "RECOGNIZED")
        self.assertLessEqual(imported.element()["accuracy"]["max_deviation_mm"], 1e-4)
        s1 = surfaces_of(imported)["S1"]
        self.assertEqual(s1.get("cylinder_axis"), "X")
        self.assertAlmostEqual(abs(float(s1["radius_mm"])), RIPPLED["R"], delta=1e-6)

    def test_beyond_tolerance(self):
        path, imported = WORK.lens("rippled-1.2e-4.step", lambda: rippled_lens(1.2e-4))
        self.assertEqual(imported.code, 4, imported.describe())
        body = WORK.inspect(path)["bodies"][0]
        self.assertFalse(body["optic"]["recognized"])
        self.assertNotIn("cylinder", [f["kind"] for f in body["face_list"]])


if __name__ == "__main__":
    unittest.main()
