"""Analytic and adversarial controls for finite observer windows."""

from copy import deepcopy
import json
import math

import pytest

from os_optics_kit.observation.views import compare_repeats, in_view, view_metrics, window


def row(index=0, x=0, y=0, d=(0, 0, 1), watts=1, label="signal", **kwargs):
    return {"observation_id": "sensor", "source_id": "s", "sample_index": index, "wavelength_nm": 500,
            "spectral_index": 0, "power_W": watts, "class": label, "u_mm": x, "v_mm": y,
            "direction_u": d[0], "direction_v": d[1], "direction_n": d[2], **kwargs}


def cone(angle=30, axis=(0, 0, 1), **kwargs):
    return dict(kind="cone", coordinates="local", axis=list(axis), half_angle_deg=angle, **kwargs)


def pupil(x=0, diameter=4, z=10, **kwargs):
    return dict(kind="pupil", coordinates="local", center_mm=[x, 0, z], normal=[0, 0, -1],
                diameter_mm=diameter, **kwargs)


def one(rows, view=None, **kwargs):
    options = {"views": [view]} if view else {}
    result = view_metrics(rows, {**options, **kwargs})
    json.dumps(result, allow_nan=False)
    return result["views"][0]


def test_selection_needs_only_the_chosen_geometry():
    assert in_view({}, {"kind": "all"})
    assert in_view({"direction": [2, 0, 2]}, {"kind": "cone", "axis": [0, 0, 1], "half_angle_deg": 45})
    assert in_view(row(d=(0, 1, 0)), cone(90))
    assert not in_view(row(d=(0, 0, -1)), cone(90))
    assert not in_view(row(d=(1, 0, 1)), cone(44.9999))
    assert in_view(row(d=(1, 0, 1)), cone(0, axis=(1, 0, 1)))
    assert not in_view(row(d=(1e-9, 0, 1)), cone(0))
    assert in_view(row(x=-1, y=2), {"kind": "all", "region_mm": [-1, 0, 1, 2]})
    assert not in_view(row(x=-1.001, y=2), {"kind": "all", "region_mm": [-1, 0, 1, 2]})


def test_physical_pupil_is_forward_finite_and_one_sided():
    assert in_view(row(x=2), pupil())
    assert not in_view(row(x=2.001), pupil())
    assert not in_view(row(x=2), pupil(diameter=3))
    assert not in_view(row(d=(0, 0, -1)), pupil())
    assert not in_view(row(d=(1, 0, 0)), pupil())
    assert not in_view(row(), pupil(z=0))
    assert not in_view(row(), pupil(z=-10))
    assert not in_view(row(), {**pupil(), "normal": [0, 0, 1]})
    assert in_view(row(d=(0.1, 0, 1)), pupil())
    assert not in_view(row(d=(0.1, 0, 1)), pupil(z=21))
    assert in_view(row(d=(0.1, 0, 1)), pupil(x=1, diameter=0.2))
    # A tilted disc projects to a narrower ellipse. Its centre stays put.
    tilted = {**pupil(), "normal": [1, 0, -1]}
    assert in_view(row(x=1.41), tilted)
    assert not in_view(row(x=1.42), tilted)
    assert in_view(row(y=1.99), tilted)
    camera = {**pupil(), "kind": "camera", "half_angle_deg": 5}
    assert not in_view(row(d=(0.1, 0, 1)), camera)
    assert in_view(row(d=(0.08, 0, 1)), camera)
    assert not in_view(row(x=3), camera)


FRAME = dict(center_mm=[20, 1, 5], u=[0, 1, 0], v=[0, 0, 1], normal=[1, 0, 0])
WORLD = dict(kind="pupil", center_mm=[30, 1, 5], normal=[-1, 0, 0], diameter_mm=4)


def test_rotated_translated_receiver_for_legacy_and_world_rows():
    sample = row(x=0.5, y=0.1, d=(0.1, 0, 1))
    world = dict(point_mm=[20, 1.5, 5.1], direction=[1, 0.1, 0], power_W=1)
    assert in_view(world, WORLD)
    assert in_view(sample, {**WORLD, "frame": FRAME})
    assert in_view(world, {**pupil(), "frame": FRAME})
    assert not in_view(world, {**WORLD, "frame": FRAME, "region_mm": [0, 0, 0.4, 1]})
    settings = dict(region_mm=[0, 0, 1, 1], photometry={"quadrature": [4, 4, 16]})
    local = one([sample], pupil(), **settings)
    for data in ([world], [sample]):
        result = one(data, WORLD, frame=FRAME, **settings)
        assert local["power_W"] == result["power_W"] == 1
        assert local["photometry"]["geometry"] == result["photometry"]["geometry"]


def test_missing_world_pose_keeps_local_results_and_unknowns():
    with pytest.raises(ValueError, match="frame"):
        in_view(row(), WORLD)
    options = {"views": [WORLD, cone(), pupil()]}
    observations = view_metrics([row()], options)
    bad, front, local_pupil = observations["views"]
    assert bad["status"] == "missing_geometry" and bad["power_W"] is None
    assert front["power_W"] == local_pupil["power_W"] == 1
    assert observations["summary"]["unresolved_ids"] == ["0"]
    assert observations["summary"]["min_power_W"] is None
    assert observations["summary"]["coverage"] is None
    assert "reason" in view_metrics([{"power_W": 1}], {"direction_bins": [1, 1]})["directions"]


def test_discrete_views_do_not_sum_overlaps_or_use_only_shares():
    rows = [row(0, x=-3, watts=6), row(1, x=-3, watts=4, label="reflection"),
            row(2, x=3, watts=3), row(3, x=8, watts=1, label="reflection"), row(4, x=8, watts=0.25)]
    options = dict(views=[pupil(-3, id="left"), pupil(3, id="right"), cone(id="wide"),
                          pupil(8, id="outside", region="outside")], main_classes=["signal"], min_power_W=4)
    original = deepcopy((rows, options))
    result = view_metrics(rows, options)
    assert (rows, options) == original
    left, right, wide, outside = result["views"]
    assert left["main_share"] == 0.6 and right["main_share"] == 1
    assert left["main_power_W"] == 6 and right["main_power_W"] == 3
    assert wide["power_W"] == result["input"]["power_W"] == 14.25
    assert outside["input_share"] == 1.25 / 14.25
    summary = result["summary"]
    assert summary["scope"] == "discrete_views" and summary["basis"] == "main_power_W"
    assert summary["weakest_id"] == "right" and summary["min_power_W"] == 3
    assert summary["max_power_W"] == 9.25
    assert summary["uniformity"] == 3 / 9.25
    assert summary["coverage"] == 2 / 3
    assert summary["outside_max_power_W"] == 1.25 and summary["outside_max_main_power_W"] == 0.25
    assert view_metrics(rows)["summary"]["coverage"] is None


def test_partial_classification_is_bounded_but_cannot_win():
    rows = [row(0, watts=0.25), row(1, watts=0.5, label="stray"), row(2, watts=0.25, label="unknown")]
    options = dict(main_classes=["signal"], min_power_W=0.4, photometry={})
    result = view_metrics(rows, options)
    item = result["views"][0]
    assert item["power_W"] == 1 and item["unknown_power_W"] == 0.25
    assert item["main_bounds_W"] == [0.25, 0.5] and item["main_power_W"] is item["main_share"] is None
    assert "main_radiance_W_m2_sr" not in item["photometry"]
    assert result["summary"]["coverage"] is result["summary"]["weakest_id"] is None
    assert one([{"power_W": 2}], main_classes=["signal"])["main_bounds_W"] == [0.0, 2.0]
    assert one([row(label="stray")], main_classes=["signal"])["main_power_W"] == 0
    assert one([row()])["main_power_W"] is None  # no attribution requested


def test_sampled_zeros_are_explicit():
    result = view_metrics([row()], dict(views=[pupil(10)], main_classes=["signal"], min_power_W=0))
    zero = result["views"][0]
    assert zero["power_W"] == 0 and zero["status"] == "sampled_zero"
    assert zero["main_share"] is zero["main_power_W"] is None
    assert result["summary"]["sampled_zero_ids"] == ["0"]
    assert result["summary"]["coverage"] is None
    assert one([])["input_share"] is None
    assert view_metrics([])["summary"]["uniformity"] is None


def test_spectral_lines_share_launch_identity_and_use_recorded_weights():
    rows = [row(i, watts=(line + 1) / (55 * 64), spectral_index=line, wavelength_nm=500 + 5 * line,
                path_id="trunk", sample_count=64, half_sample_count=32)
            for line in range(10) for i in range(32, 64)]
    item = one(rows, cone(), half_sample=True)
    assert item["crossings"] == item["branches"] == 320
    assert item["samples"] == 32 and item["effective_samples"] == pytest.approx(32)
    assert item["power_W"] == pytest.approx(0.5)
    assert item["half_sample"]["difference_W"] == pytest.approx(0.5)
    assert item["half_sample"]["first_half_estimate_W"] == 0
    pair = [row(i, path_id=branch, watts=0.25) for i in range(2) for branch in ("a", "b")]
    item = one(pair, sample_counts={"s": 2}, half_sample=True, main_classes=["signal"])
    assert item["power_W"] == 1 and item["samples"] == 2 and item["branches"] == 4
    assert item["half_sample"]["difference_W"] == item["half_sample"]["main_difference_W"] == 0
    assert "reason" in one(pair, half_sample=True)["half_sample"]


def test_half_comparison_per_source_is_optional_and_refuses_inconsistent_data():
    rows = [row(2, source_id="a", watts=1), row(2, source_id="b", watts=2)]
    assert "half_sample" not in one(rows)
    half = one(rows, half_sample=True, sample_counts={"a": 8, "b": 4})["half_sample"]
    assert half["difference_W"] == 1 and half["first_half_estimate_W"] == 2
    for rec in (row(sample_count=3), row(4, sample_count=4), row(sample_count=8, samples_traced=7),
                row(sample_count=8, half_sample_count=2), row(sample_index=None, sample_count=32)):
        assert "reason" in one([rec], half_sample=True)["half_sample"]
    assert one([row(1, half_sample_count=2)], half_sample=True)["half_sample"]["first_half_estimate_W"] == 2


def test_direction_only_distribution_and_common_spatial_bounds():
    rows = [row(i, watts=i + 1, d=d) for i, d in enumerate([(0, 0, 1), (0, -1, 0), (0, 0, -1), (-1, 0, 1)])]
    rows.append(row(4, x=2, watts=100))
    output = view_metrics(rows, {"views": [], "direction_bins": [4, 4], "region_mm": [-1, -1, 1, 1]})
    assert output["views"] == [] and output["summary"]["weakest_id"] is None
    d = output["directions"]
    assert d["polar_step_deg"] == 45 and d["azimuth_step_deg"] == 90
    assert {(b["polar"], b["azimuth"]): b["power_W"] for b in d["occupied"]} == {
        (0, 0): 1, (1, 2): 4, (2, 3): 2, (3, 0): 3,
    }
    assert "directions" not in view_metrics(rows)
    # Per-view override replaces, rather than intersects, the common spatial default.
    assert one(rows, cone(region_mm=[1.5, -1, 3, 1]), region_mm=[-1, -1, 1, 1])["power_W"] == 100


def test_radiometry_and_luminance_use_area_projection_and_spectral_weights_once():
    region = [-2, -1, 2, 1]
    settings = {"efficacy_lm_W": {"500": 200, "600.0": 500}, "calibration": "illustrative source"}
    rows = [row(watts=0.75), row(watts=0.25, spectral_index=1, wavelength_nm=600, label="reflection")]
    result = one(rows, cone(), region_mm=region, photometry=settings, main_classes=["signal"])
    p = result["photometry"]
    g = p["geometry"]
    assert g["area_mm2"] == 8 and g["method"] == "analytic_cone"
    omega = math.tau * (1 - math.sqrt(3) / 2)
    projected = math.pi / 4
    extent = 8e-6 * projected
    assert g["solid_angle_sr"] == pytest.approx(omega)
    assert g["projected_solid_angle_sr"] == pytest.approx(projected)
    assert g["projected_area_mm2"] == pytest.approx(8 * projected / omega)
    assert g["extent_m2_sr"] == pytest.approx(extent)
    assert p["irradiance_W_m2"] == pytest.approx(1 / 8e-6)
    assert p["radiance_W_m2_sr"] == pytest.approx(1 / extent)
    assert p["luminous_flux_lm"] == 275 and p["main_luminous_flux_lm"] == 150
    assert p["luminance_cd_m2"] == pytest.approx(275 / extent)
    assert p["main_luminance_cd_m2"] == pytest.approx(150 / extent)
    assert p["calibration"] == "illustrative source"
    # Missing one line leaves radiometry intact. Its absence need not affect a known main class.
    settings["efficacy_lm_W"].pop("600.0")
    partial = one(rows, cone(), region_mm=region, photometry=settings, main_classes=["signal"])["photometry"]
    assert partial["luminance_cd_m2"] is None and partial["radiance_W_m2_sr"] == p["radiance_W_m2_sr"]
    assert partial["main_luminance_cd_m2"] == p["main_luminance_cd_m2"]
    assert "spectral_issue" in partial


def test_radiometry_is_optional_and_lacks_unrequested_evidence():
    assert "photometry" not in one([row()])
    p = one([row()], cone(), photometry={})["photometry"]
    assert p["irradiance_W_m2"] is p["radiance_W_m2_sr"] is p["luminance_cd_m2"] is None
    assert "region_mm" in p["geometry"]["reason"]
    p = one([row()], photometry={}, region_mm=[-1, -1, 1, 1])["photometry"]
    assert p["irradiance_W_m2"] == 250000 and p["radiance_W_m2_sr"] is None
    p = one([row()], pupil(), photometry={}, region_mm=[-1, -1, 1, 1])["photometry"]
    assert "quadrature" in p["geometry"]["reason"]
    p = one([row()], cone(), photometry={}, region_mm=[0, 0, 0, 1])["photometry"]
    assert p["irradiance_W_m2"] is None
    p = one([row()], cone(0), photometry={}, region_mm=[0, 0, 1, 1])["photometry"]
    assert p["radiance_W_m2_sr"] is None
    assert p["irradiance_W_m2"] == 1e6


@pytest.mark.parametrize(("angle", "cosine"), [(30, 0.9), (45, 0), (60, -0.5), (90, 0.3), (125, 0.2), (180, 1)])
def test_cone_projection_against_independent_equal_solid_angle_sum(angle, cosine):
    axis = [math.sqrt(1 - cosine * cosine), 0, cosine]
    g = one([row(d=axis)], cone(angle, axis), region_mm=[-1, -1, 1, 1], photometry={})["photometry"]["geometry"]
    c = math.cos(math.radians(angle))
    n, m = 300, 480
    # A cap about axis. Each point is uniform in azimuth and cos(polar angle).
    azimuth = [math.cos(math.tau * (j + 0.5) / m) for j in range(m)]
    expected = 0.0
    for i in range(n):
        mu = c + (1 - c) * (i + 0.5) / n
        radial = math.sqrt(1 - mu * mu) * axis[0]
        expected += sum(abs(mu * cosine + radial * x) for x in azimuth)
    assert g["projected_solid_angle_sr"] == pytest.approx(math.tau * (1 - c) * expected / (n * m), abs=3e-5)


def test_pupil_extent_at_receiver_centre_and_camera_field_stop():
    settings = dict(region_mm=[-1, -1, 1, 1], photometry={"quadrature": [1, 2048, 4]})
    # One midpoint represents the whole receiver. The disc subtends a cone at that point.
    p = one([row()], pupil(), **settings)["photometry"]
    g = p["geometry"]
    assert g["evaluations"] == 8192 and g["method"] == "midpoint_pupil"
    assert g["solid_angle_sr"] == pytest.approx(math.tau * (1 - 10 / math.sqrt(104)), rel=1e-8)
    assert g["projected_solid_angle_sr"] == pytest.approx(math.pi * 4 / 104, rel=1e-8)
    camera = {**pupil(), "kind": "camera", "half_angle_deg": 5}
    p = one([row()], camera, **settings)["photometry"]
    assert p["geometry"]["projected_solid_angle_sr"] == pytest.approx(math.pi * math.sin(math.radians(5)) ** 2,
                                                                     rel=0.002)
    # A zero angular stop falls between the chosen quadrature directions.
    p = one([row()], {**camera, "half_angle_deg": 0}, **settings)["photometry"]
    assert p["radiance_W_m2_sr"] is None and "unresolved" in p["geometry"]["reason"]


def test_no_hidden_angular_or_photometric_work(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("an unselected calculation ran")

    monkeypatch.setattr("os_optics_kit.observation.views.metrics._half_sample", forbidden)
    monkeypatch.setattr("os_optics_kit.observation.views.metrics._histogram", forbidden)
    monkeypatch.setattr("os_optics_kit.observation.views.photometry._disc_angles", forbidden)
    monkeypatch.setattr("os_optics_kit.observation.views.photometry._cone_angles", forbidden)
    assert one([{"power_W": 0.5}])["power_W"] == 0.5
    assert one([row()], pupil())["power_W"] == 1
    assert one([row()], cone())["power_W"] == 1


@pytest.mark.parametrize("options", [
    {"views": "eye"}, {"views": [None]}, {"views": [{}]}, {"views": [cone(id="A"), pupil(id="A")]},
    {"views": [cone(190)]}, {"views": [cone(0, (0, 0, 0))]}, {"views": [pupil(diameter=0)]},
    {"views": [pupil(diameter=float("nan"))]}, {"views": [{**pupil(), "normal": [0, 0, 0]}]},
    {"views": [cone(region="out")]}, {"views": [cone(other=45)]}, {"views": [{"kind": "all", "coordinates": "s"}]},
    {"region_mm": [0, 0, -1, 1]}, {"frame": {**FRAME, "u": [0, 0, 1]}}, {"direction_bins": [0, 1]},
    {"direction_bins": [1, True]}, {"main_classes": ["unknown"]}, {"main_classes": []}, {"min_power_W": -1},
    {"sample_counts": []}, {"half_sample": 1}, {"photometry": {"efficacy_lm_W": {"500": -1}}},
    {"photometry": {"efficacy_lm_W": {"500": 1, "500.0": 2}}}, {"photometry": {"quadrature": [0, 1, 1]}},
    {"wrong_key": 1},
])
def test_invalid_requests_are_explicit(options):
    with pytest.raises(ValueError):
        view_metrics([row()], options)


def test_reject_mixed_receivers_and_duplicate_native_crossings():
    with pytest.raises(ValueError, match="observation"):
        view_metrics([row(), row(observation_id="other")])
    with pytest.raises(ValueError, match="duplicate"):
        view_metrics([row(row_index=0), row(row_index=0)])


def test_compiled_slope_window_selects_signed_direction_in_a_given_frame():
    bounds = [-0.5, 0, 1, 0.5]
    spec = dict(kind="slopes", bounds=bounds, coordinates="local")
    prepared = window(spec)
    assert prepared.accepts(row(d=(1, 0.5, 1)))
    assert not prepared.accepts(row(d=(0, 0.6, 1)))
    assert not prepared.accepts(row(d=(1, 0, 0)))
    assert not prepared.accepts(row(d=(0.5, 0, -1)))
    assert in_view(row(d=(0.5, 0, -1)), {**spec, "side": "negative"})
    with pytest.raises(ValueError, match="side"):
        window({**spec, "side": "both"})
    with pytest.raises(ValueError, match="frame.id"):
        one([row()], WORLD, frame={**FRAME, "id": "another_sensor"})
    with pytest.raises(ValueError, match="frame.id"):
        view_metrics([row()], dict(views=[], direction_bins=[2, 3], frame={**FRAME, "id": "other"}))


@pytest.mark.parametrize("normal", [[0, 0, 1], [1, 0, 0], [0, 1, 0], [0.8, 0, -0.6]])
def test_projected_slope_solid_angle_against_rectangular_midpoint_sum(normal):
    x, y, z = normal
    u = [z, 0, -x] if not y else [1, 0, 0]
    v = [0, 1, 0] if not y else [0, 0, -1]
    f = dict(u=u, v=v, normal=normal, center_mm=[0, 0, 0])
    bounds = [-0.75, -0.5, 1, 0.25]
    spec = dict(kind="slopes", bounds=bounds)
    settings = dict(frame=f, region_mm=[-2, -1, 2, 1], photometry={})
    item = one([row(direction=[0, 0, 1])], spec, **settings)
    g = item["photometry"]["geometry"]
    omega = projected = 0.0
    n = 300
    dx, dy = 1.75 / n, 0.75 / n
    for i in range(n):
        sx = bounds[0] + (i + 0.5) * dx
        for j in range(n):
            sy = bounds[1] + (j + 0.5) * dy
            r = math.sqrt(1 + sx * sx + sy * sy)
            dw = dx * dy / r ** 3
            omega += dw
            projected += dw * abs(x * sx + y * sy + z) / r
    assert g["method"] == "spherical_polygon"
    assert g["solid_angle_sr"] == pytest.approx(omega, abs=5e-6)
    assert g["projected_solid_angle_sr"] == pytest.approx(projected, abs=5e-6)
    opposite = one([row(direction=[0, 0, -1])], {**spec, "side": "negative"}, **settings)
    assert g == opposite["photometry"]["geometry"]


def repeat(seed, watts, label="signal"):
    rows = [row(watts=watts, sample_count=32, label=label)]
    result = view_metrics(rows, dict(views=[cone(id="direction"), pupil(id="eye")], main_classes=["signal"],
                                     region_mm=[-1, -1, 1, 1], photometry={"efficacy_lm_W": {"500": 20}}))
    return dict(condition_id="same-setup", seeds={"s": seed}, sample_counts={"s": 32}, result=result)


def test_repeat_rate_and_flux_are_means_per_run_with_separate_uncertainties():
    runs = [repeat(seed, watts) for seed, watts in enumerate([1, 2, 3])]
    options = {"metrics": ["main_luminous_flux_lm", "main_luminance_cd_m2", "power_W"]}
    result = compare_repeats(runs, options)
    flux = result["metrics"]["main_luminous_flux_lm"][0]
    assert flux["values"] == [20, 40, 60] and flux["mean"] == 40
    assert "standard_error" not in flux
    values = compare_repeats(runs, dict(options, independent=True))["metrics"]
    assert values["main_luminous_flux_lm"][0]["standard_error"] == pytest.approx(20 / math.sqrt(3))
    assert values["main_luminance_cd_m2"][1]["standard_error"] is None
    assert values["power_W"][1]["standard_error"] == pytest.approx(1 / math.sqrt(3))
    for key, rows in values.items():
        assert rows == compare_repeats(runs, dict(metric=key, independent=True))["views"]
    for bad in ({"metrics": []}, {"metrics": "power_W"}, {"metrics": ["power_W", "power_W"]},
                {"metrics": ["power_W"], "metric": "main_power_W"}, {"metrics": ["unknown"]}):
        with pytest.raises(ValueError):
            compare_repeats(runs, bad)


def test_repeat_comparison_preserves_raw_values_and_never_pools_spectral_rows():
    records = [repeat(1, 1), repeat(2, 2), repeat(3, 3)]
    records[1]["result"]["views"].reverse()
    original = deepcopy(records)
    comparison = compare_repeats(records)
    assert records == original
    assert comparison["repeat_count"] == 3 and comparison["independent_declared"] is False
    assert {v["id"] for v in comparison["views"]} == {"direction", "eye"}
    for v in comparison["views"]:
        assert v["values"] == [1, 2, 3] and v["mean"] == 2
        assert v["sd"] == 1 and v["relative_sd"] == 0.5
    cmp = compare_repeats(records, dict(metric="luminance_cd_m2", independent=True))
    assert cmp["independent_declared"] is True and cmp["views"][0]["relative_sd"] == pytest.approx(0.5)
    assert cmp["views"][1]["sd"] is None and "reason" in cmp["views"][1]
    # Missing evidence for one draw is not replaced with zero or silently dropped.
    records[1] = repeat(2, 2, "unknown")
    result = compare_repeats(records, dict(metric="main_power_W"))
    assert result["views"][0]["values"] == [1, None, 3] and result["views"][0]["mean"] is None
    zeros = compare_repeats([repeat(3, 0), repeat(4, 0)])["views"][0]
    assert zeros["sd"] == 0 and zeros["relative_sd"] is None


@pytest.mark.parametrize(("key", "value"), [
    ("condition_id", "wrong-context"), ("seeds", {"s": 1}), ("seeds", {"s": 1.2}),
    ("sample_counts", {"s": 64}), ("seeds", {"other": 2}), ("sample_counts", {}),
])
def test_repeat_condition_and_seed_mismatch(key, value):
    with pytest.raises(ValueError):
        compare_repeats([repeat(1, 1), {**repeat(2, 2), key: value}])


def test_repeat_view_and_selection_mismatch():
    a, b = repeat(0, 1), repeat(1, 2)
    with pytest.raises(ValueError, match="two"):
        compare_repeats([a])
    for key, value in [("observation_id", "new"), ("main_classes", ["other"]), ("source_ids", ["different"])]:
        with pytest.raises(ValueError):
            compare_repeats([a, {**b, "result": {**b["result"], key: value}}])
    b["result"]["views"][0]["photometry"]["efficacy_lm_W"]["500.0"] = 42
    with pytest.raises(ValueError, match="photometric"):
        compare_repeats([a, b], {"metric": "luminous_flux_lm"})
    # A radiant power comparison remains independent of the optional efficacy table.
    assert compare_repeats([a, b])["views"][0]["mean"] == 1.5
    b["result"]["views"][0]["settings"]["half_angle_deg"] = 15
    with pytest.raises(ValueError, match="view"):
        compare_repeats([a, b])


def test_a_narrow_off_axis_rectangle_retains_its_extent():
    # A direct determinant of nearly equal unit vectors loses most of the projected area here.
    s = 10
    end = s + 1e-11
    bounds = [s, s, end, end]
    item = one([row(d=(s, s, 1))], dict(kind="slopes", coordinates="local", bounds=bounds),
               region_mm=[-1, -1, 1, 1], photometry={})
    g = item["photometry"]["geometry"]
    denominator = 1 + (s + end) ** 2 / 2
    assert math.isclose(g["solid_angle_sr"], (end - s) ** 2 / denominator ** 1.5, rel_tol=1e-10)
    assert math.isclose(g["projected_solid_angle_sr"], (end - s) ** 2 / denominator ** 2, rel_tol=1e-10)


def test_repeat_comparison_detects_partial_launches():
    a, b = repeat(10, 1), repeat(11, 2)
    b["result"] = view_metrics([row(sample_count=32, samples_traced=31)])
    assert b["result"]["incomplete_sources"] == ["s"]
    with pytest.raises(ValueError, match="incomplete"):
        compare_repeats([a, b])


def test_virtual_pupil_respects_known_absorption_without_invalidating_direction_statistics():
    blocked = row(absorbing=True, absorbing_extent="ACTIVE_AREA", on_area=True)
    with pytest.raises(ValueError, match="absorbing"):
        in_view(blocked, pupil())
    result = view_metrics([blocked], dict(views=[pupil(), cone()]))
    assert result["views"][0]["status"] == "missing_geometry"
    assert result["views"][1]["power_W"] == 1
    assert in_view({**blocked, "on_area": False, "counted": False}, pupil())
    with pytest.raises(ValueError, match="absorbing"):
        in_view({**blocked, "on_area": False, "absorbing_extent": "UNBOUNDED_PLANE"}, pupil())


def test_scattered_launch_sequences_have_independent_half_counts_and_repeat_ids():
    hits = [row(2, row_index=0, sample_count=n, scatter_surface_id="glass", line_index=i, parent_path_id="beam")
            for i, n in enumerate([4, 8])]
    hits += [row(2, row_index=0, sample_count=8), row(2, source_id="@name", sample_count=4)]
    result = view_metrics(hits, {"half_sample": True})
    assert result["input"]["samples"] == 4 and len(result["sample_counts"]) == 4
    assert result["sample_counts"]["@@name"] == 4
    assert result["views"][0]["half_sample"]["first_half_estimate_W"] == 4
    records = [
        dict(condition_id="scattered", sample_counts=result["sample_counts"],
             seeds={key: j + i * 10 for j, key in enumerate(result["sample_counts"])}, result=result)
        for i in range(2)
    ]
    assert compare_repeats(records)["views"][0]["sd"] == 0
    incomplete = {**hits[0], "parent_path_id": None}
    item = one([incomplete], half_sample=True)
    assert item["samples"] is None and item["half_sample"]["reason"] == "missing launch identity"
