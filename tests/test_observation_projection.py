"""Signed, local projection for transparent monitors, finite apertures and known stops."""

from copy import deepcopy
import math
import random

import pytest

from os_optics_kit.observation.paths import MissingEvidence, projected_uv, select


def row(**values):
    result = dict(observation_id="watch", u_mm=0.99, v_mm=0.25, direction_u=0.6, direction_v=0,
                  direction_n=0.8, absorbing=False, counted=True)
    result.update(values)
    return result


def window(d, **values):
    return {"projected_region": dict(offset_mm=d, region_mm=[-1, -1, 1, 1], **values)}


def test_offset_checks_section_while_preserving_position_on_original_receiver():
    ray = row()
    before = deepcopy(ray)
    assert projected_uv(ray, 0.05) == pytest.approx([1.0275, 0.25])
    assert projected_uv(ray, -0.05) == pytest.approx([0.9525, 0.25])
    assert len(select([ray], {"region_mm": [-1, -1, 1, 1]})) == 1
    assert not select([ray], window(0.05))
    assert select([ray], window(-0.05))[0]["u_mm"] == 0.99
    assert before == ray
    assert projected_uv({"u_mm": 0, "v_mm": 0}, 0) == [0, 0]


@pytest.mark.parametrize("sign", [-1, 1])
def test_driven_by_ray_direction_and_known_absorbing_extent(sign):
    ray = row(u_mm=0, direction_n=sign * 0.8, absorbing=True)
    # A fallback provided in the filter cannot override the actual receiver.
    with pytest.raises(MissingEvidence, match="absorbing"):
        select([ray], window(sign * 0.1, absorbing=False))
    assert not select([ray], {**window(sign * 0.1), "missing": "exclude"})
    assert len(select([ray], window(-sign * 0.1))) == 1
    outside = dict(ray, absorbing_extent="ACTIVE_AREA", on_area=False, counted=False)
    assert len(select([outside], window(sign * 0.1))) == 1
    blocked = dict(outside, absorbing_extent="UNBOUNDED_PLANE")
    with pytest.raises(ValueError, match="absorbing"):
        projected_uv(blocked, sign * 0.1)
    rejected = dict(outside, on_area=True, accepted=False)
    with pytest.raises(ValueError, match="absorbing"):
        projected_uv(rejected, sign * 0.1)


def test_missing_evidence_cannot_be_filled_from_a_display_or_a_grazing_ray():
    old = row(u_mm=0)
    del old["absorbing"]
    with pytest.raises(ValueError, match="transparent"):
        projected_uv(old, 0.1)
    assert len(select([old], window(0.1, absorbing=False))) == 1
    assert len(select([old], window(-0.1))) == 1
    for ray in [row(direction_n=1e-14), row(direction_n=0), row(direction_n=None), row(u_mm=None)]:
        with pytest.raises(ValueError):
            select([ray], window(-0.1))
        assert not select([ray], {**window(-0.1), "missing": "exclude"})
    with pytest.raises(ValueError, match="single observation_id"):
        select([old, row(observation_id="other")], window(-0.1))
    assert len(select([old, row(observation_id="other")],
                      {**window(-0.1), "observation_ids": ["watch"]})) == 1


def test_do_not_extrapolate_back_through_a_known_interaction_or_launch():
    base = row(u_mm=0, v_mm=0, origin_mm=[0, 0, -2], point_mm=[0, 0, 0], direction_n=1, direction_u=0, events=[])
    assert projected_uv(base, -2) == [0, 0]
    with pytest.raises(ValueError, match="launch"):
        projected_uv(base, -2.001)
    folded = dict(base, events=[dict(kind="reflection", point_mm=[0, 0, -0.1])])
    with pytest.raises(ValueError, match="event"):
        projected_uv(folded, -0.11)
    assert projected_uv(folded, -0.09) == [0, 0]


def test_finite_even_and_odd_lattice_and_intersection_with_outer_crop():
    holes = dict(counts=[4, 3], pitch_mm=[2, 3], opening_mm=[1, 2], center_mm=[1, -3])
    spec = dict(apertures=holes)
    rows = [dict(u_mm=x, v_mm=y) for x in [-4, -2, 0, 1, 2, 4, 6] for y in [-9, -6, -3, 0, 3]]
    def positions(config):
        return [(r["u_mm"], r["v_mm"]) for r in select(rows, {"projected_region": config})]
    assert positions(spec) == [(x, y) for x in [-2, 0, 2, 4] for y in [-6, -3, 0]]
    assert positions(dict(spec, region_mm=[0, -4, 2, 1])) == [(0, -3), (0, 0), (2, -3), (2, 0)]
    assert len(select([dict(u_mm=-2.5, v_mm=-5)], {"projected_region": spec})) == 1  # edge
    assert not select([dict(u_mm=-2.5001, v_mm=-5)], {"projected_region": spec})


def test_rotated_projected_array_against_explicit_hole_rectangles():
    rng = random.Random(3314)
    angle = math.radians(23)
    c, s = math.cos(angle), math.sin(angle)
    holes = dict(counts=[6, 5], pitch_mm=[1.1, 1.9], opening_mm=[0.6, 1.1], center_mm=[0, 1], azimuth_deg=23)
    spec = {"projected_region": dict(offset_mm=0.05, apertures=holes)}
    rows = [row(u_mm=rng.uniform(-4, 4), v_mm=rng.uniform(-5, 6), sample_index=i) for i in range(500)]
    expected = set()
    for i, r in enumerate(rows):
        u, v = r["u_mm"] + 0.05 * 0.6 / 0.8, r["v_mm"]
        for ix in range(6):
            for iy in range(5):
                a, b = 1.1 * (ix - 2.5), 1.9 * (iy - 2)
                du, dv = u - (c * a - s * b), v - (1 + s * a + c * b)
                if abs(c * du + s * dv) <= 0.3 and abs(-s * du + c * dv) <= 0.55:
                    expected.add(i)
    assert 0 < len(expected) < len(rows)
    assert {r["sample_index"] for r in select(rows, spec)} == expected


@pytest.mark.parametrize("spec", [
    {}, {"offset_mm": 1}, {"region_mm": [0, 0, -1, 1]}, {"apertures": {"counts": [0, 1]}},
    {"apertures": {"counts": 2.5, "pitch_mm": 1, "opening_mm": 1}},
    {"apertures": {"counts": 2, "pitch_mm": -1, "opening_mm": 1}},
    {"apertures": {"counts": 2, "pitch_mm": 1, "opening_mm": 0}},
    {"apertures": {"counts": 2, "pitch_mm": 1, "opening_mm": 1, "ignored": 0}},
    {"region_mm": [0, 0, 1, 1], "absorbing": "false"},
])
def test_reject_invalid_masks_at_the_selected_operation(spec):
    with pytest.raises(ValueError):
        select([], {"projected_region": spec})
