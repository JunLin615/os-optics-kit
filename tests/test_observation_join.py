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


def visit(plane, at, previous=None, **values):
    return crossing(plane, row_index=at, preceding_observation_id=previous[0] if previous else None,
                    preceding_row_index=previous[1] if previous else None, counted=True) | values


def test_selected_predecessor_can_be_shared_across_multiple_split_generations():
    entrance = visit("gate", 9, parent_path_id=None)
    probe = visit("probe", 5, ("gate", 9), parent_path_id=None, counted=False)
    # Neither parent's intermediate branch crossed a selected monitor. Opaque IDs need no parsing.
    a = visit("image", 3, ("probe", 5), path_id="leaf 1", parent_path_id="hidden branch")
    b = visit("image", 1, ("probe", 5), path_id="leaf 2", parent_path_id="another branch")
    history = {"crossings": [a, entrance, b, probe]}  # deliberately out of execution order
    before = deepcopy(history)
    linked = join_paths([b, a], [entrance], history=history)
    assert linked["matches"] == [dict(left=i, right=0, basis="preceding", hops=2) for i in range(2)]
    assert not linked["unmatched_left"] and not linked["unmatched_right"]
    assert history == before
    assert not join_paths([b, a], [entrance])["matches"]  # default still requires the same physical branch
    reverse = join_paths([entrance], [b, a], history=history)
    assert not reverse["matches"]
    assert reverse["unmatched_left"] == [dict(index=0, status="unmatched", reason="no_selected_ancestor")]
    assert len(reverse["unmatched_right"]) == 2


def test_nearest_selected_ancestor_including_repeated_visits_and_same_plane_order():
    first = visit("gate", 0, crossing_index=0, previous_row_index=None)
    mid = visit("image", 1, ("gate", 0), crossing_index=0)
    rejected = visit("gate", 4, ("image", 1), crossing_index=1, previous_row_index=0, counted=False, on_area=False)
    last = visit("image", 9, ("gate", 4), crossing_index=1, previous_row_index=1)
    records = [last, first, mid, rejected]
    pairs = join_paths([last, mid], [first, rejected], history=records)["matches"]
    assert pairs == [dict(left=0, right=1, basis="preceding", hops=1), dict(left=1, right=0, basis="preceding", hops=1)]
    # Search through a later rejected visit, never drop that row from the full chain.
    accepted = [r for r in (first, rejected) if r["counted"]]
    assert join_paths([last], accepted, history=records)["matches"] == [
        dict(left=0, right=0, basis="preceding", hops=3)]
    assert join_paths([last], [mid, last], history=records)["matches"] == [
        dict(left=0, right=0, basis="preceding", hops=2)]
    assert not join_paths([mid], [rejected], history=records)["matches"]


def test_no_selected_ancestor_is_distinct_from_missing_history_even_if_right_is_empty():
    gate = visit("gate", 0, counted=False)
    img = visit("image", 0, ("gate", 0))
    none = join_paths([img], [], history=[img, gate])
    assert none["unmatched_left"] == [dict(index=0, status="unmatched", reason="no_selected_ancestor")]
    gap = join_paths([img], [], history=[img])
    assert gap["unmatched_left"] == [dict(index=0, status="unresolved", reason="missing_predecessor")]
    no_record = join_paths([img], [], history={"crossings": []})
    assert no_record["unmatched_left"] == [dict(index=0, status="unresolved", reason="missing_record")]
    assert "class" not in img and "board_bypass" not in img


def test_missing_legacy_fields_do_not_fall_back_to_a_display_path_or_assumption():
    a, b = crossing("a", row_index=1), crossing("b", row_index=0)
    assert join_paths([a], [b])["matches"][0]["basis"] == "path_id"
    linked = join_paths([a], [b], history=[a, b])
    assert linked["unmatched_left"] == [dict(index=0, status="unresolved", reason="missing_link")]
    assert linked["unmatched_right"] == [dict(index=0, status="unresolved", reason="unresolved_ancestry")]
    with pytest.raises(ValueError, match="separately"):
        join_paths([a], [b], history=[a, b], assume_unbranched=True)
    with pytest.raises(ValueError, match="crossings"):
        join_paths([a], [b], history={"representatives": [a, b]})


@pytest.mark.parametrize(("broken", "reason"), [
    (dict(preceding_observation_id="gate", preceding_row_index=0), "cyclic_predecessor"),
    (dict(preceding_observation_id="image", preceding_row_index=0), "cyclic_predecessor"),
    (dict(preceding_observation_id="gate", preceding_row_index=None), "invalid_link"),
    (dict(preceding_observation_id=None, preceding_row_index=4), "invalid_link"),
    (dict(preceding_observation_id="gate", preceding_row_index=-1), "invalid_link"),
    (dict(preceding_observation_id="gate", preceding_row_index=True), "invalid_link"),
    (dict(preceding_observation_id="lost", preceding_row_index=3), "missing_predecessor"),
    (dict(sample_index=1), "inconsistent_launch"),
    (dict(crossing_index=1), "inconsistent_order"),
    (dict(previous_row_index=0), "inconsistent_order"),
    (dict(crossing_index="first"), "inconsistent_order"),
])
def test_damaged_chain_beyond_an_apparent_match_does_not_create_a_false_positive(broken, reason):
    gate = visit("gate", 0, **broken)
    img = visit("image", 0, ("gate", 0))
    report = join_paths([img], [gate], history=[gate, img])
    assert not report["matches"]
    assert report["unmatched_left"] == [dict(index=0, status="unresolved", reason=reason)]


def test_ambiguous_records_or_changed_selection_do_not_contaminate_another_source_or_spectral_line():
    gate, img = visit("gate", 0), visit("image", 0, ("gate", 0))
    gs, im = [gate], [img]
    for key in [dict(source_id="another"), dict(spectral_index=1, wavelength_nm=610)]:
        gs.append(gate | key)
        im.append(img | key)
    report = join_paths(im, gs, history=gs + im + [gate])
    assert report["matches"] == [dict(left=i, right=i, basis="preceding", hops=1) for i in (1, 2)]
    assert report["unmatched_left"][0]["reason"] == "duplicate_record"
    repeated = join_paths(im, [*gs, gate], history=gs + im)
    assert repeated["unmatched_left"][0]["reason"] == "unresolved_selection"
    assert [e["reason"] for e in repeated["unmatched_right"]] == ["ambiguous_crossing"] * 2
    stale = join_paths([dict(img, trace_hash="other")], gs, history=dict(crossings=gs + im, trace_hash="reference"))
    assert stale["unmatched_left"][0]["reason"] == "different_trace"
    changed = join_paths(im, [dict(gate, counted=False)], history=gs + im)
    assert changed["unmatched_right"][0]["reason"] == "inconsistent_record"


def test_sibling_and_nonchronological_same_plane_references_remain_unresolved():
    a = visit("gate", 0, path_id="daughter", parent_path_id="parent")
    b = visit("img", 0, ("gate", 0), path_id="son", parent_path_id="parent")
    assert join_paths([b], [a], history=[a, b])["unmatched_left"][0]["reason"] == "branch_conflict"
    future = visit("gate", 1)
    bad = visit("gate", 0, ("gate", 1), crossing_index=1, previous_row_index=1)
    assert join_paths([bad], [future], history=[bad, future])["unmatched_left"][0]["reason"] == "inconsistent_order"


@pytest.mark.parametrize("field", ["engine_input_hash", "trace_hash"])
@pytest.mark.parametrize("shape", ["raw", "wrapped", "full"])
def test_selected_endpoints_must_agree_even_if_history_rows_do_not_have_hashes(field, shape):
    gate = [visit("gate", i, sample_index=i) for i in range(16)]
    image = [visit("image", i, ("gate", i), sample_index=i) for i in range(16)]
    raw = gate + image
    identity = {"engine_input_hash": "design", "trace_hash": "trace"}
    history = {"raw": raw, "wrapped": {"crossings": raw}, "full": {**identity, "crossings": raw}}[shape]
    earlier = [r | identity for r in gate]
    same = [r | identity for r in image]
    mixed = [r | {field: "different"} for r in same]
    assert len(join_paths(same, earlier, history=history)["matches"]) == 16
    assert len(join_paths(image, earlier, history=history)["matches"]) == 16
    rejected = join_paths(mixed, earlier, history=history)
    assert not rejected["matches"]
    assert rejected["unmatched_left"] == [
        dict(index=i, reason="different_trace", status="unresolved") for i in range(16)]
    assert len(rejected["unmatched_right"]) == 16


@pytest.mark.parametrize("reversed_left", [False, True])
def test_rejected_endpoint_does_not_disqualify_a_shared_ancestor_from_a_valid_match(reversed_left):
    gate = visit("gate", 0)
    a = visit("image", 0, ("gate", 0), path_id="a")
    b = visit("image", 1, ("gate", 0), path_id="b")
    left = [dict(a, trace_hash="t"), dict(b, trace_hash="different")]
    if reversed_left:
        left.reverse()
    report = join_paths(left, [dict(gate, trace_hash="t")], history=[gate, a, b])
    assert report["matches"] == [dict(left=int(reversed_left), right=0, basis="preceding", hops=1)]
    assert not report["unmatched_right"]
    assert report["unmatched_left"] == [dict(index=int(not reversed_left), status="unresolved", reason="different_trace")]
