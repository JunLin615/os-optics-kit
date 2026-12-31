"""Finite charts use actual emission and arrival coordinates, with a separate spatial reference."""

from __future__ import annotations

from copy import deepcopy
import io
import json
import math
import random

import pytest

from os_optics_kit.geometry3d import add, axis_angle, rotate
from os_optics_kit.observation.charts import chart_metrics, chart_png


SOURCE = {"center_mm": [1, 3, -9], "u": [1, 0, 0], "v": [0, 1, 0], "size_mm": [2, 2], "id": "S"}
IMAGE = {"center_mm": [1, 3, 9], "u": [1, 0, 0], "v": [0, 1, 0], "size_mm": [2, 2], "id": "P"}
BOARD = {"center_mm": [0, 0, 0], "normal": [0, 0, 1]}
DETECTOR = {"size_mm": [2, 2], "shape": [2, 2]}
BARS = {"source": SOURCE, "image": IMAGE, "board": BOARD, "shape": [2, 2], "maps": True,
        "pattern": "vertical", "pitch_mm": 2, "dark_fraction": 0.2}


def ray(u, v, power=1.0, *, start=None, label=None, sample=0):
    x, y = start if start is not None else (u, v)
    return {"u_mm": u, "v_mm": v, "power_W": power, "origin_mm": [x + 1, y + 3, -9],
            "source_id": "S", "sample_index": sample, "observation_id": "P", "class": label}


def full():
    return [ray(x, y, sample=i) for i, (x, y) in enumerate(
        [(-0.5, 0.5), (0.5, 0.5), (-0.5, -0.5), (0.5, -0.5)])]


def test_source_mask_and_receiver_reference_are_distinct_and_power_is_partitioned_once():
    crossings = [
        ray(-0.5, 0.5, 1, start=(0.5, 0.5), label="single"),
        ray(0.5, 0.5, 3, label="pair"),
        ray(-0.5, -0.5, 1, label="stray", sample=1),
        ray(0.5, -0.5, 3, label="unknown", sample=2),
        {"power_W": 9, "u_mm": 1.01, "v_mm": 0},
    ]
    options = {**BARS, "layers": {"main": ["pair"], "ghost": ["single"], "background": ["stray"]},
               "black_power_W": 0.08}
    before = deepcopy((crossings, options))
    result = chart_metrics(crossings, options)
    assert (crossings, options) == before
    assert result == json.loads(json.dumps(result, allow_nan=False))
    assert result["sampling"]["unique_emissions"] == 3
    assert result["sampling"]["window_crossings"] == 4
    assert result["sampling"]["outside_baseline_W"] == 9
    assert result["sampling"]["max_source_plane_offset_mm"] == 0
    assert not result["sampling"]["convergence_checked"]
    assert result["detector"]["pixel_pitch_mm"] == [1, 1]
    assert result["mapping"]["max_plane_mismatch_mm"] == 0
    assert result["reference_mask"] == [[0, 1], [0, 1]]
    assert result["maps_W"]["baseline"] == [[1, 3], [1, 3]]
    assert result["maps_W"]["composite"] == [[1, 3], [0.2, 3]]
    assert result["maps_W"]["ghost"] == [[1, 0], [0, 0]]
    assert result["power_W"] == pytest.approx(
        {"main": 3, "ghost": 1, "background": 0.2, "unassigned": 3, "baseline": 8, "composite": 7.2})
    contrast = result["contrast"]
    assert contrast["regions"]["bright"]["mean_W_per_mm2"] == 3
    assert contrast["regions"]["dark"]["mean_W_per_mm2"] == 0.6
    assert contrast["chart_white_black_ratio"] == 5
    assert contrast["line_pair_modulation"] == pytest.approx(2 / 3)
    assert contrast["line_pair_cycles_per_pixel_uv"] == [0.5, 0]
    assert contrast["field_white_black_ratio"] == 100
    assert contrast["field_ratio_reason"] is None
    # The optional raster changes neither sample scope nor calculations.
    summary = chart_metrics(crossings, {**options, "maps": False})
    assert summary == {k: v for k, v in result.items() if k not in ("maps_W", "preview_peak_W", "reference_mask")}


@pytest.mark.parametrize(("pattern", "expected"), [
    ("vertical", [[0, 1], [0, 1]]), ("horizontal", [[1, 1], [0, 0]]),
    ("grid", [[1, 1], [0, 1]]), ("checkerboard", [[0, 1], [1, 0]]),
    ("split", [[0, 1], [0, 1]]), ("white", [[1, 1], [1, 1]]), ("black", [[0, 0], [0, 0]]),
])
def test_binary_chart_orientation_and_uniform_states(pattern, expected):
    result = chart_metrics(full(), {**BARS, "pattern": pattern})
    assert result["reference_mask"] == expected
    assert result["maps_W"]["composite"] == [[1 if bit else 0.2 for bit in line] for line in expected]
    assert result["contrast"]["field_white_black_ratio"] is None
    if pattern not in ("vertical", "horizontal"):
        assert result["contrast"]["modulation_reason"] == "requires_line_pairs"


def test_custom_mask_and_points_with_nonzero_shift():
    mask = [[1, 0], [0, 0]]
    custom = chart_metrics(full(), {**BARS, "pattern": "mask", "mask": mask})
    dots = chart_metrics(full(), {**BARS, "pattern": "dots", "offset_mm": [-0.5, 0.5]})
    assert custom["reference_mask"] == dots["reference_mask"] == mask
    assert custom["maps_W"]["composite"] == dots["maps_W"]["composite"] == [[1, 0.2], [0.2, 0.2]]
    assert custom["contrast"]["chart_white_black_ratio"] == pytest.approx(5)
    shifted = chart_metrics(full(), {**BARS, "pattern": "mask", "mask": mask, "offset_mm": [1, -1]})
    assert shifted["reference_mask"] == [[0, 0], [0, 1]]


def test_mirror_mapping_uses_independent_axes_and_survives_a_rigid_pose():
    image = {**IMAGE, "u": [-1, 0, 0], "center_mm": [1, 3, 9.375]}
    options = {**BARS, "image": image}
    rays = full()
    for row in rays:
        row["u_mm"] *= -1
    result = chart_metrics(rays, options)
    assert result["mapping"]["image_to_source"] == [[-1, 0, 0], [0, 1, 0]]
    assert result["mapping"]["max_plane_mismatch_mm"] == 0.375
    assert result["reference_mask"] == [[1, 0], [1, 0]]
    assert result["contrast"]["line_pair_modulation"] == pytest.approx(2 / 3)
    turn = axis_angle([1, 0, 0], math.pi / 6)
    moved = deepcopy(options)
    for frame in (moved["source"], moved["image"], moved["board"]):
        for key in ("v", "u", "normal"):
            if key in frame:
                frame[key] = list(rotate(turn, frame[key]))
        frame["center_mm"] = add([8, 9, 7], rotate(turn, frame["center_mm"]))
    for row in rays:
        row["origin_mm"] = add([8, 9, 7], rotate(turn, row["origin_mm"]))
    other = chart_metrics(rays, moved)
    assert other["maps_W"] == result["maps_W"]
    assert other["reference_mask"] == result["reference_mask"]
    assert other["mapping"]["max_plane_mismatch_mm"] == pytest.approx(0.375)


def test_affine_override_exposes_reversed_contrast_and_aliasing():
    flipped = chart_metrics(full(), {**BARS, "image_to_source": [[-1, 0, 0], [0, 1, 0]]})
    assert flipped["mapping"]["method"] == "affine"
    assert flipped["contrast"]["line_pair_modulation"] == pytest.approx(-2 / 3)
    rotated = chart_metrics(full(), {**BARS, "image_to_source": [[0, 1, 0], [-1, 0, 0]]})
    assert rotated["contrast"]["line_pair_cycles_per_pixel_uv"] == [0, 0.5]
    assert rotated["contrast"]["line_pair_modulation"] == pytest.approx(0)
    subpixel = chart_metrics(full(), {**BARS, "pitch_mm": 1.5})
    assert subpixel["contrast"]["line_pair_modulation"] is None
    assert subpixel["contrast"]["modulation_reason"] == "line_pair_aliasing"


@pytest.mark.parametrize(("pattern", "extra"), [
    ("vertical", {}), ("horizontal", {}), ("split", {}), ("checkerboard", {}),
    ("mask", {"mask": [[1, 0], [0, 0]]}),
])
def test_rigid_motion_preserves_source_and_chart_edge_ties(pattern, extra):
    options = {**BARS, "pattern": pattern, **extra}
    crossings = [ray(u, v) for u in (-1, 0, 1) for v in (-1, 0, 1)]
    expected = chart_metrics(crossings, options)
    moved, rays = deepcopy((options, crossings))
    q = axis_angle([0, 0.6, 0.8], 2.31)

    def move(point):
        return add(rotate(q, point), [13.125, 76.01, 92.014])

    for name in ("source", "image", "board"):
        frame = moved[name]
        for key in ("u", "v", "normal"):
            if key in frame:
                frame[key] = rotate(q, frame[key])
        frame["center_mm"] = move(frame["center_mm"])
    for row in rays:
        row["origin_mm"] = move(row["origin_mm"])
    result = chart_metrics(rays, moved)
    assert result["maps_W"] == expected["maps_W"]
    assert result["reference_mask"] == expected["reference_mask"]
    with pytest.raises(ValueError, match="outside source"):
        chart_metrics([ray(0, 0, start=(1.00000001, 0))], {**options, "offset_mm": [1e12, 1e12]})


def test_window_clip_areas_and_edges_are_explicit():
    rows = [ray(-1, -1), ray(1, 1), ray(0, 0), ray(1.5, 0, start=(0.5, 0))]
    chart = chart_metrics(rows, {**BARS, "size_mm": [4, 2], "shape": [2, 4]})
    assert chart["maps_W"]["baseline"] == [[0, 0, 1, 2], [0, 1, 0, 0]]
    assert chart["reference_mask"] == [[None, 0, 1, None], [None, 0, 1, None]]
    regions = chart["contrast"]["regions"]
    assert regions["outside"]["pixels"] == 4
    assert regions["outside"]["power_W"] == 1.2
    assert regions["bright"]["area_mm2"] == 2
    assert regions["bright"]["mean_W_per_mm2"] == 0.5
    shifted = chart_metrics(rows, {**DETECTOR, "center_uv_mm": [-1, -1], "maps": True})
    assert shifted["maps_W"]["baseline"] == [[0, 2], [0, 0]]
    assert shifted["sampling"]["outside_baseline_W"] == 2


def test_legacy_rows_work_without_inferred_source_positions_or_path_categories():
    rows = [{"power_W": 0.5, "u_mm": 0, "v_mm": 0}]
    result = chart_metrics(rows, DETECTOR)
    assert result["power_W"]["baseline"] == result["power_W"]["composite"] == result["power_W"]["unassigned"] == 0.5
    assert result["sampling"]["unique_emissions"] is None
    assert result["power_W"]["ghost"] is None
    assert result["layer_scope"]["status"] == "not_selected"
    assert "maps_W" not in result
    assert result["contrast"]["field_white_black_ratio"] is None
    with pytest.raises(ValueError, match="launch origin_mm"):
        chart_metrics(rows, BARS)
    black = chart_metrics(rows, {**DETECTOR, "pattern": "black"})
    assert black["power_W"]["composite"] == 0
    assert black["contrast"]["field_ratio_reason"] == "no_black_field_in_window"


def test_pattern_power_needs_no_reference_geometry_or_contrast_scan(monkeypatch):
    from os_optics_kit.observation import charts

    def forbidden(*args):
        pytest.fail("unrequested contrast work")

    baseline = chart_metrics(full(), BARS)
    for name in ("_measure", "_mapping", "_field"):
        monkeypatch.setattr(charts, name, forbidden)
    options = {**BARS, "contrast": False, "image": {"size_mm": [2, 2]}}
    result = chart_metrics(full(), options)
    assert result["power_W"] == baseline["power_W"]
    assert result["maps_W"] == baseline["maps_W"]
    assert result["contrast"] is None and "reference_mask" not in result
    with pytest.raises(ValueError, match="contrast=true"):
        chart_png(result, "reference")
    sparse = chart_metrics(full(), {**options, "maps": False, "shape": [100_000, 100_000]})
    assert sparse["power_W"] == result["power_W"]
    assert "maps_W" not in sparse


def test_layer_scope_separates_a_measured_zero_from_unsupported_classification():
    options = {**DETECTOR, "layers": {"main": ["target"], "ghost": ["echo"]}, "maps": True}
    no_history = chart_metrics([ray(0, 0)], options)
    assert no_history["layer_scope"]["status"] == "no_class_evidence"
    assert no_history["power_W"]["main"] is None
    assert no_history["power_W"]["unassigned"] == 1
    assert set(no_history["maps_W"]) == {"baseline", "composite", "unassigned"}
    with pytest.raises(ValueError, match="layer_scope"):
        chart_png(no_history, "ghost")
    known = ray(0, 0, 0.75, label="target")
    partial = chart_metrics([known, ray(0, 0, 0.25, label="unknown")], options)
    assert partial["layer_scope"] == {"status": "partial", "classified_crossings": 1, "unknown_crossings": 1,
                                      "unknown_power_W": 0.25}
    assert partial["power_W"]["main"] == 0.75
    assert partial["power_W"]["ghost"] is None
    classified = chart_metrics([known], options)
    assert classified["layer_scope"]["status"] == "classified"
    assert classified["power_W"]["ghost"] == 0
    assert classified["power_W"]["background"] is None
    assert "ghost" in classified["maps_W"]
    assert "background" not in classified["maps_W"]


@pytest.mark.parametrize(("extra", "ratio", "bound", "reason"), [
    ({"black_rows": []}, None, None, "no_black_field_in_window"),
    ({"black_rows": [ray(2, 0)]}, None, None, "no_black_field_in_window"),
    ({"black_power_W": 0}, None, None, "black_field_unresolved"),
    ({"black_power_W": 1e-320}, None, None, "field_ratio_out_of_range"),
    ({"black_power_W": 0.05, "black_floor_W": 0.1}, None, 40, "black_field_unresolved"),
    ({"black_rows": [ray(0, 0, 0.5), ray(2, 0, 3)]}, 8, None, None),
])
def test_field_comparison_requires_black_state_in_matching_window(extra, ratio, bound, reason):
    contrast = chart_metrics(full(), {**BARS, **extra})["contrast"]
    assert contrast["field_white_black_ratio"] == ratio
    assert contrast["field_ratio_lower_bound"] == bound
    assert contrast["field_ratio_reason"] == reason
    assert contrast["chart_white_black_ratio"] == pytest.approx(5)


def test_missing_support_is_separate_from_a_dark_mask_and_a_cropped_region():
    unsupported = chart_metrics(full()[:1], BARS)["contrast"]
    unresolved = chart_metrics(full(), {**BARS, "dark_fraction": 0})["contrast"]
    cropped = chart_metrics(full(), {**BARS, "size_mm": [1, 2], "center_uv_mm": [0.5, 0]})["contrast"]
    for evidence in (unsupported, unresolved, cropped):
        assert evidence["chart_white_black_ratio"] is None
        assert evidence["line_pair_modulation"] is None
    assert unsupported["chart_ratio_reason"] == "insufficient_region_support"
    assert unresolved["chart_ratio_reason"] == "dark_region_unresolved"
    assert cropped["chart_ratio_reason"] == "both_reference_regions_required"
    absent = chart_metrics([], {**BARS, "black_power_W": 0.2})
    assert absent["contrast"]["field_ratio_reason"] == "no_white_field_support"
    assert absent["sampling"]["window_crossings"] == 0
    assert absent["sampling"]["supported_pixels"] == 0


def test_trace_identity_power_and_layers_across_spectra_and_branches():
    rng = random.Random(227)
    rows = []
    for sample in range(32):
        x, y = rng.random() - 0.5, rng.random() - 0.5
        for line in range(10):
            for label, share in [("a", 0.6), ("b", 0.25), ("c", 0.1), ("unknown", 0.05)]:
                row = ray(x, y, share * (1 + line) / (55 * 32), label=label, sample=sample)
                row.update(spectral_index=line, path_id=label)
                rows.append(row)
    result = chart_metrics(rows, {**DETECTOR, "shape": [5, 7], "maps": True,
                                  "layers": {"main": ["a"], "ghost": ["b"], "background": ["c"]}})
    assert result["sampling"]["crossings"] == 1280
    assert result["sampling"]["unique_emissions"] == 32
    assert result["power_W"] == pytest.approx(
        {"baseline": 1, "composite": 1, "main": 0.6, "ghost": 0.25, "background": 0.1, "unassigned": 0.05})
    for layer, values in result["maps_W"].items():
        assert sum(map(sum, values)) == pytest.approx(result["power_W"][layer])


@pytest.mark.parametrize("extra", [
    {"maps": 1}, {"contrast": "yes"}, {"shape": [0, 2]}, {"shape": [1, False]}, {"size_mm": [-1, 1]},
    {"source": {}}, {"source": {**SOURCE, "v": SOURCE["u"]}}, {"pitch_mm": 0},
    {"layers": {"ghost": ["a"], "main": ["a"]}}, {"layers": {"main": ["unknown"]}},
    {"layers": {"main": "a"}}, {"layers": {"proven": ["a"]}}, {"board": {"normal": [0, 0, 0]}},
    {"black_power_W": -1}, {"black_floor_W": math.inf}, {"dark_fraction": 1.1},
    {"image_to_source": [[1, 2], [1, 2]]}, {"pattern": "mask", "mask": [[1], [1, 0]]},
    {"pattern": "mask", "mask": [[1, 0.2]]}, {"black_power_W": 0.1, "black_rows": []},
    {"pattern": "unregistered"}, {"imag": IMAGE}, {"source": {**SOURCE, "id": "OTHER"}},
])
def test_invalid_options_do_not_silently_change_the_scope(extra):
    with pytest.raises(ValueError):
        chart_metrics(full(), {**BARS, **extra})


@pytest.mark.parametrize("change", [
    {"u_mm": False}, {"power_W": -0.1}, {"v_mm": math.nan}, {"origin_mm": [4, 0, 0]},
    {"source_id": "OTHER"}, {"observation_id": "BLOCKER"}, {"class": []}, {"sample_index": True},
])
def test_bad_crossing_is_reported_instead_of_skipped(change):
    with pytest.raises(ValueError):
        chart_metrics([ray(0, 0), {**ray(0, 0), **change}], BARS)


def test_compare_one_plane_only():
    with pytest.raises(ValueError, match="single receiver"):
        chart_metrics(full(), {**DETECTOR, "black_rows": [{**ray(0, 0), "observation_id": "P2"}]})
    with pytest.raises(ValueError, match="single receiver"):
        chart_metrics([ray(0, 0), {**ray(0, 0), "observation_id": "P2"}], DETECTOR)


def test_png_preserves_top_row_exposure_and_distinguishes_missing_support():
    image = pytest.importorskip("PIL.Image")
    result = chart_metrics([ray(-0.5, 0.5, 1.0), ray(0.5, -0.5, 0.25)], {**BARS, "dark_fraction": 0})
    rgba = image.open(io.BytesIO(chart_png(result))).convert("RGBA")
    assert rgba.size == (2, 2)
    assert rgba.getpixel((0, 0)) == (0, 0, 0, 255)
    assert rgba.getpixel((0, 1)) == (0, 0, 0, 0)
    assert rgba.getpixel((1, 1)) == (137, 137, 137, 255)
    brighter = image.open(io.BytesIO(chart_png(result, peak_W=0.25)))
    assert brighter.getpixel((1, 1)) == (255, 255)
    reference = image.open(io.BytesIO(chart_png(result, "reference")))
    assert reference.getpixel((0, 1)) == (0, 255)
    assert reference.getpixel((1, 0)) == (255, 255)


def test_preview_does_not_create_missing_maps_or_choose_unknown_layers():
    with pytest.raises(ValueError, match="maps=true"):
        chart_png(chart_metrics(full(), DETECTOR))
    with pytest.raises(ValueError, match="layer"):
        chart_png(chart_metrics(full(), BARS), "phantom")
    with pytest.raises(ValueError, match="peak_W"):
        chart_png(chart_metrics(full(), BARS), peak_W=0)
