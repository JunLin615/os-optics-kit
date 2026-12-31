"""Order classification and selection are independent of tracing and display paths."""

from copy import deepcopy
import json
import math

import pytest

from os_optics_kit.observation.paths import MissingEvidence, classify, path_metrics, select


def hit(name, *groups, kind="reflection"):
    return dict(surface_id=name, owner_id=name.split("/")[0], kind=kind, groups=list(groups))


def crossing(i=0, *events, **overrides):
    row = dict(observation_id="target", source_id="S", spectral_index=0, wavelength_nm=550,
               row_index=i, sample_index=i, path_id=f"S#0.{i}", crossing_index=0, is_last=True,
               counted=True, u_mm=2, v_mm=-1, power_W=1 / 16, events=list(events))
    row.update(overrides)
    return row


X = hit("stripe/a", "X")
Y = hit("stripe/b", "Y")
FOLD = hit("fold", "turn")
TRANSMISSION = hit("front", "X", kind="transmission")
BOARD = dict(center_mm=[0, 0, 0], u=[1, 0, 0], v=[0, 1, 0], normal=[0, 0, 1],
             size_mm=[2, 2], z_range_mm=[-1, 1])


def test_nine_controlled_orders_and_direction_classes_have_separate_powers():
    expected = [
        (0, 0, "zero"), (1, 0, "x_only"), (0, 1, "y_only"), (1, 1, "one_each"), (2, 0, "even"),
        (0, 2, "even"), (3, 1, "other_odd"), (2, 2, "even"), (1, 3, "other_odd"),
    ]
    rows = [crossing(i, *([X] * nx + [Y] * ny)) for i, (nx, ny, _) in enumerate(expected)]
    prepared = select(rows)
    for row, (nx, ny, label) in zip(prepared, expected, strict=True):
        assert row["orders"] == [nx, ny]
        assert row["class"] == label == classify(row)
        assert select(rows, {"orders": [nx, ny]}) == [row]
    # An unrelated diagnostic plane cannot make two same-axis reflections equivalent to one on each axis.
    assert classify(crossing(0, X, hit("watch", "Y", kind="observation"), X)) == "even"
    assert classify(crossing(0, TRANSMISSION, X, Y)) == "one_each"
    assert classify(crossing(0, TRANSMISSION)) == "zero"
    assert classify(crossing(0, X, X, X, Y, Y)) == "x_only"
    assert classify(crossing(0, X, X, Y)) == "y_only"
    result = path_metrics(rows, {"group_by": ["orders", "class"]})
    assert result["total"]["power_W"] == 9 / 16
    assert len(result["groups"]) == len(expected)
    assert result["groups"][4]["key"] == {"orders": [2, 0], "class": "even"}
    assert result["classes"]["even"]["power_W"] == 3 / 16
    assert result["classes"]["one_each"]["share"] == pytest.approx(1 / 9)
    assert result["classes"]["other_odd"]["share"] == pytest.approx(2 / 9)
    assert result["coverage"]["partition_residual_W"] == 0


def test_remap_physical_surfaces_and_select_stable_cells_without_mutating_inputs():
    rows = [crossing(0, X, Y), crossing(1, Y, X)]
    before = deepcopy(rows)
    # A cell can belong to multiple logical groups independent of its order axis.
    mapping = {"axes": ["A", "B"], "surface_groups": {"A": ["stripe/a"], "B": ["stripe/b"], "cell7": ["stripe/a"]}}
    picked = select(rows, {**mapping, "entry_surface_ids": ["stripe/a"], "groups": ["cell7"],
                           "surface_ids": ["stripe/b"], "owner_ids": ["stripe"]})
    assert len(picked) == 1 and picked[0]["class"] == "one_each"
    assert picked[0]["events"][0]["groups"] == ["X", "A", "cell7"]
    assert select(picked, {"classes": ["one_each"], "sequence": [{"group": "cell7"}, "stripe/b"]}) == picked
    assert rows == before
    reassigned = select(picked, {"surface_groups": {"A": ["stripe/a", "stripe/b"], "B": []}})
    assert reassigned[0]["orders"] == [2, 0]
    assert path_metrics(reassigned)["classes"]["even"]["share"] == 1
    assert classify(picked[0], {"axes": ["A", "cell7"]}) == "unknown"  # a single hit cannot count as both
    assert classify(crossing(0, hit("u", "X", "cell", "other-label"), Y)) == "one_each"


def test_folded_system_retains_nonorthogonal_paths_and_transmission_order():
    rows = [crossing(0, FOLD, TRANSMISSION), crossing(1, TRANSMISSION, FOLD),
            crossing(2, FOLD, X, Y), crossing(3, X, Y)]
    pattern = [{"surface_id": "fold", "kind": "reflection"}, {"kind": "transmission"}]
    assert [r["sample_index"] for r in select(rows, {"sequence": pattern})] == [0]
    assert not select(rows, {"sequence": ["fold"]})
    assert [r["sample_index"] for r in select(rows, {"orders": [1, 1]})] == [2, 3]
    assert [r["sample_index"] for r in select(rows, {"classes": ["one_each"]})] == [3]
    result = path_metrics(rows, {"group_by": ["sequence", "groups", "entry_surface_id", "termination"]})
    assert result["classes"]["other"]["power_W"] == 3 / 16
    assert result["groups"][0]["key"] == dict(sequence=[["fold", "reflection"], ["front", "transmission"]],
                                              groups=[["turn"], ["X"]], entry_surface_id="fold", termination=None)
    assert len(result["groups"]) == 4
    assert math.fsum(g["power_W"] for g in result["groups"]) == result["total"]["power_W"]
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_unclassified_history_stays_in_partition_and_empty_history_is_distinct():
    rows = [crossing(0), crossing(1, X, Y), crossing(2, X, history_complete=False),
            crossing(3, events=None), crossing(4, hit("unknown")), crossing(5, hit("grating", kind="other"))]
    del rows[3]["events"]
    rows[3]["class"] = "one_each"  # display annotations cannot prove an absent history
    result = path_metrics(rows, {"group_by": ["sequence"]})
    assert result["coverage"]["history_crossings"] == 4
    assert result["coverage"]["unknown_crossings"] == 4
    assert result["coverage"]["unknown_power_W"] == result["classes"]["unknown"]["power_W"] == 4 / 16
    assert result["classes"]["zero"]["power_W"] == 1 / 16
    assert result["classes"]["one_each"]["power_W"] == 1 / 16
    assert result["groups"][0]["key"] == {"sequence": []}
    assert result["groups"][2]["key"] == {"sequence": None}
    assert result["coverage"]["partition_residual_W"] == 0
    assert len(select(rows, {"classes": ["unknown"]})) == 4
    with pytest.raises(MissingEvidence, match="lacks evidence"):
        select(rows, {"classes": ["one_each"]})
    assert len(select(rows, {"classes": ["one_each"], "missing": "exclude"})) == 1
    with pytest.raises(ValueError, match="lacks evidence"):
        select(rows, {"sequence": []})
    assert len(select(rows, {"sequence": [], "missing": "exclude"})) == 1
    assert path_metrics([rows[3]])["classes"].keys() == {"unknown"}


def test_true_bypass_requires_empty_history_and_disjoint_finite_segment_after_rigid_motion():
    def moved(point):
        x, y, z = point
        return [2.1 + z, -5 + y, 11 - x]

    rotated = dict(BOARD, center_mm=moved([0, 0, 0]), u=[0, 0, -1], normal=[1, 0, 0])
    direct = crossing(0, origin_mm=[2, 0, -2], point_mm=[2, 0, 2])
    grazing = crossing(1, origin_mm=[1, 0, -2], point_mm=[1, 0, 2])
    sloped = crossing(2, origin_mm=[0, 0, -2], point_mm=[3, 0, 2])
    same_side = crossing(3, origin_mm=[2, 0, -3], point_mm=[2, 0, -2])
    rows = [direct, grazing, sloped, same_side, dict(direct, events=[TRANSMISSION], row_index=4)]
    labels = ["bypass", "zero", "zero", "zero", "zero"]
    for row, label in zip(rows, labels, strict=True):
        assert classify(row, {"board": BOARD}) == label
        transform = dict(row, origin_mm=moved(row["origin_mm"]), point_mm=moved(row["point_mm"]))
        assert classify(transform, {"board": rotated}) == label
    # Hits the front of the thick box even though the line misses its middle plane.
    assert classify(sloped, {"board": dict(BOARD, z_range_mm=[0, 0])}) == "bypass"
    assert classify(dict(direct, events=None), {"board": BOARD}) == "unknown"
    prepared = select(rows, {"board": BOARD})
    assert path_metrics(prepared)["classes"]["bypass"]["power_W"] == 1 / 16
    assert path_metrics(rows)["coverage"]["unchecked_bypass_crossings"] == 4
    with pytest.raises(ValueError, match="lacks evidence"):
        select([direct], {"classes": ["bypass"]})
    assert classify(crossing(), {"board": BOARD}) == "zero"


def test_independent_selection_does_not_force_history_or_apply_detector_policy():
    rows = [crossing(0, events=None, counted=False, accepted=None), crossing(1, X, Y, u_mm=-5, accepted=False),
            crossing(2, Y, wavelength_nm=520, source_id="laser", accepted=True)]
    assert path_metrics(rows)["total"]["crossings"] == 3
    assert len(select(rows, {"source_ids": ["laser"], "wavelength_nm": [510, 520], "classes": ["y_only"]})) == 1
    assert len(select(rows, {"observation_ids": ["target"], "accepted": True, "counted": True})) == 1
    assert len(select(rows, {"sample_indices": [0, 1], "spectral_indices": [0], "path_ids": ["S#0.0"]})) == 1
    assert len(select(rows, {"region_mm": [2, -3, 5, -1], "wavelength_nm": [550, 550]})) == 1
    assert len(select(rows, {"counted": False})) == 1
    # A missing field on a row rejected by another filter does not force any extra data.
    assert len(select(rows, {"sequence": ["stripe/a", "stripe/b"], "counted": True})) == 1
    with pytest.raises(ValueError, match="lacks evidence"):
        select(rows, {"accepted": True})


def test_picking_representatives_never_drives_counts_or_discards_late_hits():
    rows = [crossing(i, FOLD) for i in range(32)]
    rows.extend([crossing(32, X, Y), crossing(33, Y, X, power_W=0.1), crossing(34, Y, X, power_W=0.1)])
    base = path_metrics(rows)
    result = path_metrics(rows[::-1], {"representatives": 2})
    assert base["total"] == result["total"] and base["coverage"] == result["coverage"]
    for label, values in result["classes"].items():
        representatives = values.pop("representatives")
        assert len(representatives) == 2
        assert values == base["classes"][label]
        if label == "one_each":
            assert [r["sample_index"] for r in representatives] == [33, 34]
            representatives[0]["events"][0]["surface_id"] = "mutated"
            assert rows[33]["events"][0]["surface_id"] == "stripe/b"


def test_empty_and_dark_slices_do_not_make_defined_ratios():
    assert path_metrics([])["classes"] == {}
    result = path_metrics([crossing(0, power_W=0)])
    assert result["classes"]["zero"]["share"] is None
    assert result["total"]["effective_samples"] is None


def test_optional_selection_coverage_tracks_only_unresolved_rows_in_one_pass():
    rows = [crossing(0, X, Y), crossing(1, X, X), crossing(2, events=None, power_W=1),
            crossing(3, events=None, power_W=1e-16), crossing(4, history_complete=False, power_W=1e-16),
            crossing(5, events=None, source_id="other")]
    options = {"classes": ["one_each"], "source_ids": ["S"], "missing": "exclude"}
    coverage = {"tag": "caller"}
    kept = select(iter(rows), options, coverage=coverage)
    assert kept == select(rows, options) and len(kept) == 1
    assert coverage == dict(tag="caller", unresolved_crossings=3, unresolved_power_W=math.fsum([1, 1e-16, 1e-16]))
    # An explicit unknown class retains the unknown rows rather than recording an exclusion.
    assert len(select(rows, {"classes": ["unknown"]}, coverage=coverage)) == 4
    assert coverage == dict(tag="caller", unresolved_crossings=0, unresolved_power_W=0)
    assert not select([{}], options, coverage=coverage)
    assert coverage == dict(tag="caller", unresolved_crossings=1, unresolved_power_W=None)


def test_unresolved_projected_selection_cannot_look_like_measured_zero():
    coverage = {}
    rows = [crossing(0, direction_n=0, direction_u=1, direction_v=0, power_W=0.12),
            crossing(1, direction_n=1, direction_u=0, direction_v=0, power_W=0.11, absorbing=True),
            crossing(2, direction_n=1, direction_u=0, direction_v=0, power_W=0.3, absorbing=False)]
    mask = {"offset_mm": 0.05, "region_mm": [-1, -1, 1, 1]}
    assert not select(rows, {"missing": "exclude", "projected_region": mask}, coverage=coverage)
    assert coverage == dict(unresolved_crossings=2, unresolved_power_W=pytest.approx(0.23))
    with pytest.raises(ValueError, match="coverage"):
        select([], coverage=[])


@pytest.mark.parametrize("options", [
    {"bogus": 1}, {"axes": ["X", "X"]}, {"axes": "X"}, {"region_mm": [1, 2, 0, 4]}, {"orders": [1, -1]},
    {"classes": ["double"]}, {"missing": "guess"}, {"sequence": [{}]}, {"sequence": [2]}, {"sequence": "A"},
    {"accepted": 1}, {"wavelength_nm": [551, 550]}, {"sample_indices": [True]}, {"surface_groups": []},
    {"board": dict(BOARD, u=BOARD["normal"])}, {"board": dict(BOARD, z_range_mm=[1, 0])},
])
def test_only_requested_filter_parameters_are_validated(options):
    with pytest.raises(ValueError):
        select([], options)


@pytest.mark.parametrize("options", [
    {"group_by": ["orders", "orders"]}, {"group_by": ["bogus"]}, {"representatives": -1}, {"representatives": True},
])
def test_invalid_metrics_options(options):
    with pytest.raises(ValueError):
        path_metrics([], options)
