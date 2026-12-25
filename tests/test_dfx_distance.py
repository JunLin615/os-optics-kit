"""The shortest distance between two bodies in space (``dfx.distance``) against placements whose answer is known."""

from __future__ import annotations

import math
from decimal import Decimal

import pytest

from os_optics_kit.cad.lens_model import BACK, CIRCLE, FRONT, RECTANGLE, BodyFace, GlassBody, LensSurface, Outline

np = pytest.importorskip("numpy")

from os_optics_kit.dfx import air_gaps, distance as ds  # noqa: E402
from os_optics_kit.dfx.surface_metrics import Unsupported  # noqa: E402

TILT = (1.0, 0.3, 0.0)


def round_(radius: float) -> Outline:
    return Outline(CIRCLE, (radius, radius), (str(radius), str(radius)))


def rectangle(hx: float, hy: float) -> Outline:
    return Outline(RECTANGLE, (hx, hy), (str(hx), str(hy)))


def turned(axis, degrees: float):
    size, half = math.sqrt(sum(a * a for a in axis)), math.radians(degrees) / 2
    return (math.cos(half), *(math.sin(half) * a / size for a in axis))


def body(name: str, front: dict, back: dict, thickness: float, outline: Outline, position=(0.0, 0.0, 0.0),
         quaternion=(1.0, 0.0, 0.0, 0.0)) -> GlassBody:
    faces = [BodyFace(sid, Decimal(str(z)), outline, LensSurface(sid, role, 0.0, **own))
             for sid, role, z, own in (("S1", FRONT, 0, front), ("S2", BACK, thickness, back))]
    return GlassBody(name, name, None, faces[0], faces[1], position, quaternion)


def sphere(radius: float) -> dict:
    return {"radius_text": str(radius)}


def plate(position=(0.0, 0.0, 0.0), quaternion=(1.0, 0.0, 0.0, 0.0), outline=None) -> GlassBody:
    return body("P", {}, {}, 3, outline or round_(5), position, quaternion)


def check(first: GlassBody, second: GlassBody, expected: float) -> ds.Distance:
    found = ds.distance([first], [second])
    slack = 2 * max(ds.RESOLUTION_MM, ds.RELATIVE * expected)
    assert found.tight and not found.overlap
    assert found.bound <= expected + 1e-10 and expected - 1e-10 <= found.value
    assert found.value - found.bound <= slack / 2 * (1 + 1e-6)
    assert math.dist(*found.points) == pytest.approx(found.value, abs=1e-12)
    return found


@pytest.mark.parametrize("degrees, position", [(0, (0, 0, 8)), (5, (0, 0, 8)), (5, (1, 0.5, 7)), (20, (3, 0, 12))])
def test_two_spheres_on_tilted_axes(degrees, position):
    first = body("A", sphere(50), sphere(-50), 5, round_(12.7))  # back sphere about (0, 0, -45)
    second = body("B", sphere(30), sphere(-60), 4, round_(10), position, turned(TILT, degrees))
    centre = ds._rotation(second.quaternion_wxyz)[:, 2] * 30 + position
    line = (centre - (0, 0, -45)) / math.dist(centre, (0, 0, -45))
    found = check(first, second, math.dist(centre, (0, 0, -45)) - 80)
    assert found.on == ("S2", "S1")
    assert found.points[0] == pytest.approx(tuple((0, 0, -45) + 50 * line), abs=2e-2)


@pytest.mark.parametrize("degrees", [1, 10, 45, 89])
def test_a_tilted_plate_against_a_plane(degrees):
    found = check(plate(), plate((0, 0, 12), turned((1, 0, 0), degrees)), 12 - 3 - 5 * math.sin(math.radians(degrees)))
    assert found.points[1][2] == pytest.approx(12 - 5 * math.sin(math.radians(degrees)), abs=1e-5)  # its rim


def test_a_rectangular_plate_ends_at_its_corner():
    # turned about the diagonal (-6, 8): the corner (8, 6) comes 10 sin(4 deg) closer
    second = plate((0, 0, 12), turned((-6, 8, 0), 4), rectangle(8, 6))
    found = check(plate(outline=round_(20)), second, 12 - 3 - 10 * math.sin(math.radians(4)))
    assert tuple(abs(c) for c in found.points[1][:2]) == pytest.approx(
        (8 * math.cos(math.radians(4)), 6 * math.cos(math.radians(4))), abs=1e-3)


def test_bodies_beside_each_other_are_measured_between_their_walls():
    found = check(plate(), plate((11, 0, 1)), 1.0)
    assert found.on == (ds.EDGE, ds.EDGE)


def test_the_arms_of_a_fold():
    # B's axis along +y, 15 mm above A's front: its rim (radius 10) comes down to z = 5 at y = 20
    second = plate((0, 20, 15), turned((1, 0, 0), -90), round_(10))
    check(plate(outline=round_(12.7)), second, math.hypot(20 - 12.7, 5 - 3))


@pytest.mark.parametrize("own", [{"cylinder_axis": "X"}, {"conic_text": "-1.2", "coefficients_text": ("0.0001", "-0.000001")},
                                 {"linear_text": "0.05"}, {"edge": round_(4)}])
def test_other_profiles_against_dense_sampling(own):
    first = body("A", {}, {}, 3, round_(12))
    second = body("B", {**sphere(20), **own}, {}, 6, round_(8), (0.4, 0, 6), turned((0.4, 0.2, 1), 25))
    found = ds.distance([first], [second])
    assert found.tight and found.value - found.bound <= ds.RESOLUTION_MM
    r, t = np.meshgrid(np.linspace(0, 8, 801), np.linspace(-math.pi, math.pi, 1441))
    local = np.stack([r * np.cos(t), r * np.sin(t), np.zeros_like(r)], axis=-1).reshape(-1, 3)
    local[:, 2] = [second.front.surface.sag(x, y) for x, y in local[:, :2]] if r.size < 2000 else \
        ds._Height(second.front).at(local[:, 0], local[:, 1])
    heights = 6 + local @ ds._rotation(second.quaternion_wxyz)[2] - 3  # over A's plane back
    assert found.bound - 1e-9 <= heights.min() <= found.value + 1e-4
    assert found.points[0][2] == pytest.approx(3, abs=1e-9)


def test_the_height_here_is_the_height_of_the_parts():
    for own in ({}, {"cylinder_axis": "Y"}, {"conic_text": "-0.5", "coefficients_text": ("0.0001",), "linear_text": "0.02"},
                {"edge": round_(4)}, {"edge": round_(4), "cylinder_axis": "X"}):
        face = body("B", {**sphere(20), **own}, {}, 6, round_(8)).front
        for x, y in ((0.0, 0.0), (3.0, -1.0), (-5.0, 4.0)):
            assert ds._Height(face).at(np.array([x]), np.array([y]))[0] == pytest.approx(face.surface.sag(x, y), abs=1e-14)


def test_every_patch_lies_inside_its_enclosure():
    """The bound rests on this: along any direction no point of a box reaches further than its enclosure."""

    shapes = [{**sphere(20), **own} for own in (
        {}, {"cylinder_axis": "X"}, {"cylinder_axis": "Y"}, {"conic_text": "-1.2", "coefficients_text": ("0.001", "-0.00002")},
        {"linear_text": "0.1"}, {"edge": round_(4)}, {"edge": round_(4), "cylinder_axis": "X"},
        {"cylinder_axis": "X", "linear_text": "0.1"})]
    random = np.random.default_rng(1)
    for outline in (round_(8), rectangle(7, 5)):
        for own in shapes:
            if outline.shape == RECTANGLE and "edge" in own:
                continue
            solid = ds._Solid(*body("B", own, {**own, "radius_text": "-25"}, 9, outline).solids[0])
            for patch in solid.patches:
                domain = np.array(patch.domain)
                size = (domain[:, 1] - domain[:, 0]) / 2
                half = size * 2.0 ** -random.integers(0, 6, (40, 1))
                centre = domain.mean(axis=1) + (size - half) * random.uniform(-1, 1, (40, 2))
                with np.errstate(all="ignore"):
                    middle, edges, inward, bend = patch.enclose(*centre.T, *half.T)
                    boxes = ds._Boxes(middle, edges, inward, np.stack(bend, axis=1), np.tile([0.0, 0.0, 1.0], (40, 1)))
                    for _ in range(60):
                        step = random.choice([-1.0, 1.0], (40, 2)) * random.uniform(0, 1, (40, 2)) ** 0.2
                        point = patch.point(*(centre + step * half).T)
                        n = random.normal(size=(40, 3)) * [1, 1, random.choice([1, 10])]
                        n /= np.linalg.norm(n, axis=1)[:, None]
                        assert (((point - middle) * n).sum(axis=1) <= boxes.reach(n) + 1e-12).all(), (own, patch.label)


def test_contact_and_a_shallow_overlap_are_told_apart():
    first = body("A", sphere(50), sphere(-50), 5, round_(12.7))

    def at(z, degrees=0.0):
        return ds.distance([first], [body("B", sphere(30), sphere(-60), 4, round_(10), (0, 0, z), turned(TILT, degrees))])

    touching = at(5)
    assert not touching.overlap and touching.value <= ds.CONTACT_MM and -ds.RESOLUTION_MM <= touching.bound <= 0
    assert at(5 - 5e-7).overlap
    near = at(5 + 5e-7)
    assert not near.overlap and near.value == pytest.approx(5e-7, abs=1e-9)
    deep = at(4.9, 3)
    assert deep.overlap and deep.value == deep.bound == 0 and deep.points[0] == deep.points[1]


def test_a_body_inside_another_overlaps_it():
    inner = body("B", {}, {}, 1, round_(1), (0, 0, 2), turned(TILT, 30))
    assert ds.distance([body("A", sphere(50), sphere(-50), 5, round_(12.7))], [inner]).overlap


def test_close_faces_of_nearly_equal_radii_stay_within_the_budget():
    # an air-spaced doublet with one lens tilted: a valley 0.1 mm wide between R -50 and R -51
    second = body("B", sphere(-51), {}, 4, round_(12.7), (0, 0, 5.1), turned((1, 0, 0), 0.1))
    found = ds.distance([body("A", sphere(50), sphere(-50), 5, round_(12.7))], [second])
    assert found.tight and 0.05 < found.value < 0.1


def test_a_limit_ends_the_search_without_a_value():
    found = ds.distance([plate()], [plate((0, 0, 50), turned(TILT, 20))], limit=5)
    assert found.bound >= 5 and found.value >= 5


def test_the_cells_of_an_array_are_one_optic():
    cells = [plate((x, 0, 10), turned((0, 1, 0), 5), round_(2)) for x in (-10, 0, 10)]
    found = ds.distance([plate(outline=round_(20))], cells)
    assert found.value == pytest.approx(10 - 3 - 2 * math.sin(math.radians(5)), abs=1e-6)


def cells(name: str, z: float, pitch: float, degrees: float = 0.0, count: int = 16) -> list[GlassBody]:
    """An array on the axis at ``z``, turned about X."""

    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    places = [(i - (count - 1) / 2) * pitch for i in range(count)]
    return [body(name, {}, {}, 1, round_(0.5), (x, y * c, z + y * s), turned((1, 0, 0), degrees))
            for x in places for y in places]


def test_large_arrays_apart_from_each_other_do_not_stop_the_search_for_neighbours():
    # a lens between two 16 x 16 arrays of unlike pitch: the arrays are farther from each other than from the lens
    middle = body("L", {}, {}, 3, round_(20), (0, 0, 10))
    gaps = air_gaps.between([*cells("P", 0, 1), middle, *cells("Q", 20, 1.1)])
    assert sorted(tuple(sorted(gap.subjects)) for gap in gaps) == [("L/S1", "P/S2"), ("L/S2", "Q/S1")]
    assert sorted(air_gaps.measure(gap).value for gap in gaps) == pytest.approx([7, 9], abs=1e-6)


def test_arrays_with_too_many_cell_pairs_are_a_gap_that_is_not_measured(monkeypatch):
    monkeypatch.setattr(ds, "HELD", 1000)
    (gap,) = air_gaps.between([*cells("P", 0, 1), *cells("Q", 100, 1, 90)])
    with pytest.raises(Unsupported) as refused:
        air_gaps.measure(gap)
    assert gap.subjects == ("P", "Q") and refused.value.code == "TOO_MANY_CELLS"


def test_a_surface_outside_its_domain_is_named():
    steep = body("B", sphere(4), {}, 9, round_(5))
    assert ds.undescribed(steep) == "PROFILE_UNDEFINED_IN_DOMAIN"
    assert ds.undescribed(plate()) is None
