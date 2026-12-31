"""Each observation contributes only identities and positions to a path join."""

from copy import deepcopy

import pytest

from os_optics_kit.observation.paths import join_paths


def crossing(plane, sample=0, path="p", **values):
    return dict(observation_id=plane, source_id="source", sample_index=sample, path_id=path,
                spectral_index=0, wavelength_nm=550) | values


def test_join_preserves_indices_branch_and_spectrum_without_summing_visits():
    a = [crossing("a", 1, "red"), crossing("a", 1, "blue", spectral_index=1),
         crossing("a", 1, "split", parent_path_id="red"), crossing("a", 2)]
    b = [crossing("b", 3), crossing("b", 1, "split", parent_path_id="red"), crossing("b", 1, "red"),
         crossing("b", 1, "blue", spectral_index=1)]
    before = deepcopy((a, b))
    report = join_paths(a, b)
    assert report == dict(left_plane="a", right_plane="b", assume_unbranched=False,
                          matches=[dict(left=0, right=2, basis="path_id"), dict(left=1, right=3, basis="path_id"),
                                   dict(left=2, right=1, basis="path_id")],
                          unmatched_left=[dict(index=3, reason="no_counterpart")],
                          unmatched_right=[dict(index=0, reason="no_counterpart")])
    assert before == (a, b)


def test_repeated_monitor_visits_are_not_paired_by_array_order_or_crossing_ordinal():
    a = [crossing("a", crossing_index=i) for i in range(2)]
    b = [crossing("b", crossing_index=1)]
    report = join_paths(a, b, assume_unbranched=True)
    assert not report["matches"]
    assert report["unmatched_right"] == [dict(index=0, reason="ambiguous_crossing")]
    assert len(report["unmatched_left"]) == 2
    assert join_paths(a[:1], b)["matches"] == [dict(left=0, right=0, basis="path_id")]


def test_legacy_requires_explicit_fact_and_one_to_one_correspondence_on_each_side():
    a, b = crossing("a", path=None), crossing("b")
    assert join_paths([a], [b])["unmatched_left"] == [dict(index=0, reason="missing_path_id")]
    assert join_paths([a], [b], assume_unbranched=True)["matches"] == [
        dict(left=0, right=0, basis="assumed_unbranched")]
    assert not join_paths([a], [b, b], assume_unbranched=True)["matches"]
    # A known child disproves the fallback assumption. A known other branch cannot be silently matched.
    conflict = join_paths([a], [dict(b, parent_path_id="root")], assume_unbranched=True)
    assert conflict["unmatched_right"][0]["reason"] == "branch_conflict"
    actual = join_paths([dict(a, path_id="parent")], [b], assume_unbranched=True)
    assert actual["unmatched_left"][0]["reason"] == "different_path_id"
    assert actual["unmatched_right"][0]["reason"] == "different_path_id"


def test_no_connection_across_emissions_or_missing_metadata():
    a = [crossing("a", 0, trace_hash="earlier"), crossing("a", 1), crossing("a", 2, source_id=None),
         crossing("a", 3, spectral_index=None), crossing(None, 4)]
    b = [crossing("b", 0, trace_hash="later"), crossing("b", 1, wavelength_nm=532)]
    report = join_paths(a, b)
    assert not report["matches"]
    assert [item["reason"] for item in report["unmatched_left"]] == [
        "different_trace", "inconsistent_launch", "missing_launch", "missing_launch", "missing_plane"]
    assert [item["index"] for item in report["unmatched_right"]] == [0, 1]
    assert join_paths([], [])["left_plane"] is None


def test_secondary_origins_remain_separate_even_for_the_same_parent_path():
    a = [crossing("a", path=None, scatter_surface_id="wall", parent_path_id="beam", line_index=i) for i in [1, 2]]
    b = [dict(a[1], observation_id="b")]
    assert join_paths(a, b, assume_unbranched=True)["matches"] == [dict(left=1, right=0, basis="assumed_unbranched")]


def test_multiple_planes_and_non_boolean_assumption_refused_locally():
    with pytest.raises(ValueError, match="observation_id"):
        join_paths([crossing("a"), crossing("b")], [])
    with pytest.raises(ValueError, match="boolean"):
        join_paths([], [], assume_unbranched=1)
