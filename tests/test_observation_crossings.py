"""Accounting on selected receiver rows, independently of path classification."""

import math

import pytest

from os_optics_kit.observation.paths import crossing_stats, path_metrics


def test_spectrum_reuses_launch_positions_and_includes_weights_once():
    rows = [
        dict(source_id="src", sample_index=i, wavelength_nm=500 + j, spectral_index=j, row_index=i,
             path_id=f"src#{j}", power_W=(j + 1) / (55 * 32), observation_id="watch")
        for j in range(10) for i in range(32)
    ]
    assert crossing_stats(rows) == dict(power_W=1, crossings=320, samples=32, branches=320, effective_samples=32)
    second_source = [dict(row, source_id="src2") for row in rows]
    assert crossing_stats(rows + second_source)["samples"] == 64


def test_shared_prefix_two_children_repeated_crossing_and_distinct_samples():
    root = dict(source_id="S", sample_index=0, spectral_index=0, path_id="S#0", power_W=0.5,
                observation_id="monitor", row_index=0, crossing_index=0, is_last=False)
    left = dict(root, path_id="S#0.1", power_W=0.1, row_index=1, crossing_index=1)
    right = dict(root, path_id="S#0.2", power_W=0.4, row_index=2, crossing_index=1, is_last=True)
    left_return = dict(left, row_index=3, crossing_index=2, is_last=True)
    second = dict(root, sample_index=1, row_index=4, is_last=True)
    rows = [root, left, right, left_return, second]
    all_rows = crossing_stats(rows)
    assert all_rows["power_W"] == 1.6  # repeated crossings, not emitted power
    assert (all_rows["crossings"], all_rows["samples"], all_rows["branches"]) == (5, 2, 4)
    assert all_rows["effective_samples"] == pytest.approx(1.6**2 / (1.1**2 + 0.5**2))
    first = [r for r in rows if r["crossing_index"] == 0]
    last = [r for r in rows if r["is_last"]]
    assert crossing_stats(first) == dict(power_W=1, crossings=2, samples=2, branches=2, effective_samples=2)
    assert crossing_stats(last) == dict(power_W=1, crossings=3, samples=2, branches=3, effective_samples=2)


def test_partial_data_only_proves_partial_counts():
    old = dict(source_id="s", sample_index=0, spectral_index=0, power_W=1e-300)
    assert crossing_stats([old]) == dict(power_W=1e-300, crossings=1, samples=1, branches=None, effective_samples=1)
    partial = crossing_stats([old, {"power_W": 1e300}])
    assert partial == dict(power_W=1e300, crossings=2, samples=None, branches=None, effective_samples=None)
    assert crossing_stats([dict(old, power_W=0)])["effective_samples"] is None
    assert crossing_stats([]) == dict(power_W=0, crossings=0, samples=0, branches=0, effective_samples=None)


def test_each_scatter_origin_has_its_own_sample_and_native_crossing_indices():
    sample = dict(source_id="beam", sample_index=0, spectral_index=1, row_index=0, power_W=0.1,
                  scatter_surface_id="plate", parent_path_id="beam#1", line_index=0)
    other = [dict(sample, scatter_surface_id="glass"), dict(sample, parent_path_id="beam#1.2"),
             dict(sample, spectral_index=2), dict(sample, line_index=1)]
    stats = crossing_stats([sample, *other])
    assert stats["samples"] == 5 and stats["branches"] is None
    assert stats["power_W"] == pytest.approx(0.5)
    assert crossing_stats([dict(sample, parent_path_id=None)])["samples"] is None


@pytest.mark.parametrize("power", [None, True, math.inf, -math.inf, math.nan, -1e-6, "1"])
def test_refuse_invalid_power(power):
    with pytest.raises(ValueError):
        crossing_stats([{"power_W": power}])


def test_refuse_double_counted_monitors_and_duplicate_native_records():
    row = dict(source_id="s", spectral_index=0, sample_index=0, row_index=0, observation_id="in", power_W=1)
    with pytest.raises(ValueError, match="observation_id"):
        crossing_stats([row, dict(row, observation_id="out")])
    with pytest.raises(ValueError, match="duplicate"):
        crossing_stats([row, row.copy()])
    with pytest.raises(ValueError, match="too large"):
        crossing_stats([dict(power_W=1e308)] * 2)


@pytest.mark.parametrize("field", ["engine_input_hash", "trace_hash"])
@pytest.mark.parametrize("stats", [crossing_stats, path_metrics])
def test_incompatible_snapshots_cannot_be_combined_even_on_disjoint_row_indices(stats, field):
    rows = [dict(observation_id="screen", source_id="src", sample_index=i, spectral_index=0, row_index=i,
                 power_W=1 / 16, engine_input_hash="same design", trace_hash="same trace") for i in range(16)]
    # A legacy first row or gap in the middle cannot hide two distinct known identities.
    del rows[0][field]
    rows[6][field] = ""
    rows[7][field] = None
    combined = stats(rows)
    assert combined.get("total", combined)["power_W"] == 1
    for row in rows[8:]:
        row[field] = "different snapshot"
    with pytest.raises(ValueError, match=field):
        stats(rows)


def test_legacy_identities_are_optional_and_fields_remain_independent():
    rows = [dict(power_W=0.1), dict(power_W=0.2, engine_input_hash="design"),
            dict(power_W=0.3, trace_hash="trace"), dict(power_W=0.4, engine_input_hash=None)]
    assert crossing_stats(rows)["power_W"] == 1
    assert path_metrics(rows)["total"] == crossing_stats(rows)
