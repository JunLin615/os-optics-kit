"""A local evidence gap must not erase another window or certify a sampled zero."""

import math

import pytest

from os_optics_kit.observation.views import compare_repeats, in_view, view_metrics


FRAME = dict(id="D", center_mm=[0, 0, 0], u=[1, 0, 0], v=[0, 1, 0], normal=[0, 0, 1],
             aperture=dict(shape="rectangle", half_width_mm=1, half_height_mm=1))
PHOTO = {"efficacy_lm_W": {"500": 200, "600": 300}}


def crossing(i, x=0.1, y=0.1, tilt=0, name="signal", **kwargs):
    base = {"observation_id": "D", "source_id": "s", "sample_index": i, "sample_count": 32, "wavelength_nm": 500,
            "u_mm": x, "v_mm": y, "direction_u": tilt, "direction_v": 0, "direction_n": 1, "power_W": 1e-6,
            "class": name}
    return {**base, **kwargs}


def cone(name, angle=10, region=(-1, -1, 1, 1), **kwargs):
    return {"id": name, "kind": "cone", "coordinates": "local", "axis": [0, 0, 1], "half_angle_deg": angle,
            "region_mm": list(region), **kwargs}


def evaluate(rows, views, **options):
    defaults = dict(frame=FRAME, views=views, photometry=PHOTO, counted_only=True)
    return view_metrics(rows, {**defaults, **options})


def test_counted_only_aperture_and_empty_window_have_no_luminance():
    rows = [crossing(i, tilt=0.01) for i in range(4)]
    good = cone("good")
    large = cone("too_large", region=(-10, -10, 10, 10))
    output = evaluate(rows, [good, large, cone("disjoint", region=(2, 2, 3, 3)), cone("narrow", angle=0.001)])
    inside, partial, outside, empty = output["views"]
    assert inside["quality"]["coverage"] == "inside" and inside["quality"]["decision_supported"]
    assert inside["photometry"]["luminance_cd_m2"] > 0
    assert inside["power_W"] == partial["power_W"] and inside["samples"] == partial["samples"] == 4
    assert partial["quality"]["coverage"] == "partial"
    assert outside["quality"]["coverage"] == "outside"
    assert empty["quality"]["issues"] == ["sampled_zero"]
    for result in [partial, outside, empty]:
        assert result["photometry"]["luminance_cd_m2"] is None
        assert result["photometry"]["irradiance_W_m2"] is None
        assert not result["quality"]["decision_supported"]
    # All crossings of a transparent plane can support a larger spatial window.
    raw = evaluate(rows, [large], counted_only=False)["views"][0]
    assert raw["quality"]["decision_supported"]
    assert raw["photometry"]["luminance_cd_m2"] == pytest.approx(inside["photometry"]["luminance_cd_m2"] / 100)
    assert not evaluate(rows, [good], counted_only=False, selection_unaccepted=True)["views"][0]["quality"][
        "decision_supported"]


def test_sample_identity_is_not_crossing_count_or_positive_total():
    samples = [crossing(1, wavelength_nm=w, spectral_index=i) for i, w in enumerate([500, 600])]
    item = evaluate(samples, [cone("two_lines")])["views"][0]
    assert item["crossings"] == 2 and item["samples"] == 1 and item["quality"]["issues"] == ["single_launch"]
    assert item["photometry"]["luminance_cd_m2"] > 0
    assert not item["quality"]["decision_supported"]
    extra = crossing(2, power_W=0)
    assert evaluate([*samples, extra], [cone("one")])["views"][0]["quality"]["issues"] == ["single_launch"]
    independent = crossing(1, source_id="another")
    assert evaluate([*samples, independent], [cone("two")])["views"][0]["quality"]["decision_supported"]
    incomplete = crossing(2, samples_traced=16)
    limited = evaluate([*samples, incomplete], [cone("limited")])["views"][0]
    assert limited["power_W"] == pytest.approx(3e-6) and "incomplete_sequence" in limited["quality"]["issues"]


def test_main_support_and_inside_outside_summaries_are_independent():
    rows = [crossing(1, x=-0.5), crossing(2, x=-0.5), crossing(3, x=0.5), crossing(4, x=0.5, name="other")]
    views = [cone("in", region=(-1, -1, 0, 1)), {**cone("out", region=(0, -1, 1, 1)), "region": "outside"}]
    result = evaluate(rows, views, main_classes=["signal"])
    inside, outside = result["views"]
    assert inside["quality"]["main_decision_supported"]
    assert outside["quality"]["decision_supported"] and not outside["quality"]["main_decision_supported"]
    assert outside["main_power_W"] == 1e-6 and outside["quality"]["main_issues"] == ["single_launch"]
    assert result["summary"]["quality"] == {
        "inside_decision_supported": True, "outside_decision_supported": True, "outside_main_decision_supported": False}
    rows[2]["class"] = "other"
    out = evaluate(rows, views, main_classes=["signal"])["views"][1]
    assert out["main_power_W"] == 0 and out["quality"]["main_issues"] == ["sampled_zero"]
    assert out["photometry"]["main_luminance_cd_m2"] is None
    assert out["quality"]["decision_supported"] and out["photometry"]["luminance_cd_m2"] > 0
    rows[2]["class"] = "unknown"
    out = evaluate(rows, views, main_classes=["signal"])["views"][1]
    assert out["quality"]["decision_supported"] and out["quality"]["main_issues"] == ["unresolved_main"]


def test_offset_receiver_circle_obstruction_and_prior_spatial_crop():
    frame = dict(FRAME, aperture=dict(shape="circle", radius_mm=3, center_offset_mm=[1, 0], obstruction_radius_mm=0.5))
    rows = [crossing(1), crossing(2)]
    usable = cone("clear", region=(-0.2, -0.2, 0.2, 0.2))
    gap = cone("gap", region=(-0.2, -1.5, 2.2, 1.5))
    inner = cone("inside_stop", region=(0.9, -0.1, 1.1, 0.1))
    result = evaluate(rows, [usable, gap, inner], frame=frame)
    assert [item["quality"]["coverage"] for item in result["views"]] == ["inside", "partial", "outside"]
    assert evaluate(rows, [usable], frame=frame, selection_region_mm=[0, -1, 1, 1])["views"][0]["quality"][
        "issues"] == ["selected_region"]
    prior = {"kind": "all", "region_mm": [0, -1, 1, 1]}
    assert evaluate(rows, [usable], selection_view=prior)["views"][0]["quality"]["issues"] == ["selected_view_region"]


def test_signed_angular_and_pupil_coverage_against_receiver_acceptance():
    frame = {**FRAME, "acceptance_half_angle_deg": 10}
    rows = [crossing(1), crossing(2), crossing(3, direction_n=-1), crossing(4, direction_n=-1)]
    slopes = {"kind": "slopes", "bounds": [-0.05, -0.05, 0.05, 0.05], "region_mm": [-1,-1,1,1]}
    pupil = {"kind": "pupil", "center_mm": [0, 0, 100], "normal": [0, 0, -1], "diameter_mm": 4,
             "region_mm": [-1, -1, 1, 1]}
    output = evaluate(rows, [cone("on"), cone("back", axis=[0, 0, -1]), cone("wider", 20), slopes, pupil],
                      frame=frame)
    assert [v["quality"]["decision_supported"] for v in output["views"]] == [True, True, False, True, True]
    wider = output["views"][2]
    assert wider["quality"]["issues"] == ["receiver_acceptance"]
    assert wider["photometry"]["luminance_cd_m2"] is None
    wide, narrow = evaluate(rows, [cone("wide", 40), cone("ok", 2)], selection_view=slopes)["views"]
    assert wide["quality"]["issues"] == ["selected_view_direction"]
    assert narrow["quality"]["decision_supported"]
    assert evaluate(rows, [slopes], selection_view=cone("prior", 8))["views"][0]["quality"]["decision_supported"]


def test_missing_geometry_does_not_limit_another_view():
    partial = {"kind": "cone", "axis": [0, 0, 1], "half_angle_deg": 12, "region":"outside"}
    a, b = view_metrics([crossing(0), crossing(1)], {"views": [partial, cone("ok")]})["views"]
    assert a["quality"]["issues"] == ["missing_geometry"]
    assert not a["quality"]["decision_supported"] and b["quality"]["decision_supported"]


def test_different_upstream_masks_cannot_be_pooled():
    rows = [crossing(1), crossing(2)]
    records = []
    for i in (1, 2):
        result = evaluate(rows, [cone("a")], selection_region_mm=[-i, -i, i, i])
        records.append(dict(condition_id="same", seeds={"s": i}, sample_counts={"s": 32}, result=result))
    with pytest.raises(ValueError, match="conditions"):
        compare_repeats(records)


@pytest.mark.parametrize("sign", [1, -1])
def test_histogram_uses_one_pole_convention_after_coordinate_roundoff(sign):
    eps = math.ulp(1.)
    rows = [crossing(i, tilt=du * eps, direction_v=dv * eps, direction_n=sign, power_W=1/16)
            for i, (du, dv) in enumerate([(0, 0), (1, -2), (-4, -4), (-3, 5)] * 4)]
    axial = cone("pole", 0, axis=[0, 0, sign])
    assert all(in_view(row, axial) for row in rows)
    config = {"views": [], "direction_bins": [8, 16]}
    cell, = view_metrics(rows, config)["directions"]["occupied"]
    assert (cell["polar"], cell["azimuth"], cell["power_W"]) == (0 if sign > 0 else 7, 0, 1.)
    off_axis = crossing(16, tilt=-9 * eps, direction_n=sign)
    assert not in_view(off_axis, axial)
    assert view_metrics([off_axis], config)["directions"]["occupied"][0]["azimuth"] == 8
