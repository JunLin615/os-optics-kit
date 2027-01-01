"""Direct angular bins on a finite receiver, including tilted, narrow and two-sided bands."""

import math

import pytest

from os_optics_kit.observation.views import in_view, view_metrics, window
from os_optics_kit.observation.views.geometry import ANGLE_EPS_RAD
from tests.test_observation_views import FRAME, cone, one, pupil, row


def band(inner, outer, **options):
    return cone(outer, inner_half_angle_deg=inner, **options)


def ray(index, degrees, **kwargs):
    angle = math.radians(degrees)
    return row(index, d=(math.sin(angle), 0, math.cos(angle)), **kwargs)


def geometry(view, **kwargs):
    return one([], view, region_mm=[-1, -1, 1, 1], photometry={}, **kwargs)["photometry"]["geometry"]


def test_shared_edge_is_assigned_once_including_roundoff():
    eps = math.degrees(ANGLE_EPS_RAD)
    first, middle, back = [window(v) for v in (cone(30), band(30, 90), band(90, 180))]
    for theta, index in [(0, 0), (30 - eps, 0), (30, 0), (30 + eps/2, 0), (30 + 2*eps, 1),
                         (85, 1), (90, 1), (90 + 2*eps, 2), (145, 2), (180, 2)]:
        hits = [v.accepts(ray(0, theta)) for v in (first, middle, back)]
        assert hits.count(True) == 1 and hits[index]
    for angle in (0, 45, 180):
        assert window(band(0, angle)) == window(cone(angle))
        assert geometry(band(0, angle)) == geometry(cone(angle))


def test_direct_bands_keep_launch_weights_and_recover_the_full_cone():
    # Each group repeats a weighted estimate. Integrated power and luminance must be invariant.
    options = {"views": [cone(15), band(15, 50), band(50, 80), cone(80)], "main_classes": ["signal"],
               "region_mm": [-1, -1, 1, 1], "photometry": {"efficacy_lm_W": {"500": 200}},
               "half_sample": True}
    baseline = None
    for repeats in (1, 8):
        rows = [ray(3*i+j, angle, watts=(j+1) / repeats, sample_count=3*repeats,
                    label="signal" if j else "stray") for i in range(repeats) for j, angle in enumerate((15, 25, 80))]
        *bands, whole = view_metrics(rows, options)["views"]
        assert sum(v["crossings"] for v in bands) == whole["crossings"] == 3 * repeats
        assert sum(v["power_W"] for v in bands) == whole["power_W"] == 6
        assert sum(v["main_power_W"] for v in bands) == whole["main_power_W"] == 5
        for field in ("solid_angle_sr", "projected_solid_angle_sr", "extent_m2_sr"):
            assert sum(v["photometry"]["geometry"][field] for v in bands) == pytest.approx(
                whole["photometry"]["geometry"][field], rel=1e-14)
        photo = bands[1]["photometry"]
        assert photo["geometry"]["method"] == "analytic_cone_band"
        extent = 4e-6 * math.pi * (math.sin(math.radians(50))**2 - math.sin(math.radians(15))**2)
        assert photo["main_radiance_W_m2_sr"] == pytest.approx(2 / extent)
        assert photo["main_luminance_cd_m2"] == pytest.approx(400 / extent)
        if baseline is not None:
            assert photo == baseline
            assert bands[1]["half_sample"]["difference_W"] == 0
        baseline = photo


@pytest.mark.parametrize(("inner", "outer", "cosine"), [
    (5, 27, 0.95), (10, 67, 0.5), (25, 119, -0.7), (48, 83, 0), (110, 180, 0.25), (84, 115, -1),
])
def test_band_projection_against_independent_equal_solid_angle_cells(inner, outer, cosine):
    sine = math.sqrt(1 - cosine**2)
    g = geometry(band(inner, outer, axis=[sine, 0, cosine]))
    lo, hi = math.cos(math.radians(outer)), math.cos(math.radians(inner))
    n, m = 400, 512
    azimuth = [math.cos(math.tau * (j + 0.5) / m) for j in range(m)]
    total = 0.
    for i in range(n):
        mu = lo + (i + 0.5) * (hi - lo) / n
        radial = math.sqrt(1 - mu**2) * sine
        total += sum(abs(mu * cosine + radial * x) for x in azimuth)
    omega = math.tau * (hi - lo)
    assert g["solid_angle_sr"] == pytest.approx(omega, rel=1e-13)
    assert g["projected_solid_angle_sr"] == pytest.approx(omega * total / (n * m), rel=2e-5)


@pytest.mark.parametrize(("angle", "t"), [(0.001, 0), (30, 0.5), (47, 0.7), (78, 0.99), (110, -0.7), (175, 0.25)])
def test_very_narrow_band_matches_differential_integral(angle, t):
    end = angle + 1e-11
    tilt = math.sqrt(1 - t*t)
    g = geometry(band(angle, end, axis=[tilt, 0, t]))
    theta = math.radians((angle + end) / 2)
    a, b = abs(t * math.cos(theta)), tilt * math.sin(theta)
    mean = a if a >= b else 2 * (math.sqrt(b*b - a*a) + a * math.asin(a/b)) / math.pi
    omega = math.tau * math.sin(theta) * math.radians(end - angle)
    assert math.isclose(g["solid_angle_sr"], omega, rel_tol=1e-12)
    assert math.isclose(g["projected_solid_angle_sr"], omega * mean, rel_tol=1e-10)


def test_grazing_and_antipodal_rims_do_not_lose_their_projection():
    start = 90 - 1e-10
    width = math.radians(90 - start)
    assert math.isclose(geometry(band(start, 90))["projected_solid_angle_sr"], math.pi * width**2, rel_tol=1e-12)
    tilted = geometry(band(start, 90, axis=[1e-9, 0, 1]))
    assert math.isclose(tilted["projected_solid_angle_sr"], 4e-9 * width, rel_tol=1e-6)
    start = 180 - 1e-10
    cap = math.pi * math.radians(180 - start)**2
    for field in ("solid_angle_sr", "projected_solid_angle_sr"):
        assert math.isclose(geometry(band(start, 180))[field], cap, rel_tol=1e-12)


def test_world_frame_crop_and_unknown_geometry_stay_local():
    world = dict(band(10, 35), coordinates="world", axis=[1, 0, 0], region_mm=[-1, -1, 1, 1])
    rows = [ray(0, 20), ray(1, 20, x=3)]
    missing, local = view_metrics(rows, {"views": [world, band(10, 35)]})["views"]
    assert missing["status"] == "missing_geometry" and local["samples"] == 2
    assert one(rows, world, frame=FRAME)["samples"] == 1
    assert geometry(world, frame=FRAME) == geometry(band(10, 35))
    assert not in_view(ray(0, 155), band(10, 35))
    assert in_view(ray(0, 155), band(10, 35, axis=[0, 0, -1]))


def test_a_prior_hole_cannot_certify_a_filled_or_wider_window():
    rows = [ray(0, 25), ray(1, 26)]
    options = dict(selection_view=band(20, 60), region_mm=[-1, -1, 1, 1], photometry={})
    for view in (band(20, 60), band(22, 30), cone(6, axis=[0.5, 0, 0.866])):
        assert one(rows, view, **options)["quality"]["coverage"] == "inside"
    for view in (cone(30), band(19, 30), band(20, 62), cone(20), pupil(), {"kind": "all"}):
        result = one(rows, view, **options)
        assert "selected_view_direction" in result["quality"]["issues"]
        assert not result["quality"]["decision_supported"]
        assert result["photometry"]["radiance_W_m2_sr"] is None
    frame = {**FRAME, "acceptance_half_angle_deg": 30}
    assert one([ray(0, 160), ray(1, 170)], band(150, 180), frame=frame, counted_only=True)["quality"][
        "decision_supported"]


@pytest.mark.parametrize("inner", [-1, 30, 31, True, None, math.inf, math.nan])
def test_invalid_inner_angle_is_explicit(inner):
    with pytest.raises(ValueError):
        window(band(inner, 30))


def test_unresolvable_band_and_non_cone_setting_are_explicit():
    with pytest.raises(ValueError, match="angular resolution"):
        window(band(30, math.nextafter(30, 31)))
    with pytest.raises(ValueError, match="inner_half_angle_deg"):
        window({**pupil(), "kind": "camera", "half_angle_deg": 60, "inner_half_angle_deg": 30})
