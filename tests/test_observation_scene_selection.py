"""Receiver scene samples must be true hits, never a completion of an unrecorded path."""

from copy import deepcopy
import json

import pytest

from os_optics_kit.observation.evidence import COLUMNS
from os_optics_kit.observation.paths import MissingEvidence
from os_optics_kit.observation.scene_selection import select_scene


def hit(i, *groups, sample=None, line=0, uv=None, counted=True, power=1.0, branch="", visit=0):
    sample = i if sample is None else sample
    u, v = (sample * 0.1, 0.) if uv is None else uv
    path = f"S#{line}.{sample}{branch}"
    return dict(
        source_id="S", spectral_index=line, row_index=i, sample_index=sample, wavelength_nm=510 + line * 20,
        observation_id="screen", origin_mm=[u, v, 0.], point_mm=[u, v, 8.], u_mm=u, v_mm=v,
        direction_u=0., direction_v=0., direction_n=1., power_W=power, counted=counted, history_complete=True,
        path_id=path, parent_path_id=f"S#{line}.{sample}" if branch else None, crossing_index=visit,
        events=[dict(kind="reflection", groups=[g], surface_id=g + "1", event="reflect",
                     path_id=path, point_mm=[u, v, j + 1.]) for j, g in enumerate(groups)],
    )


def fixture(*lines, detail="events", reps=()):
    frame = dict(center_mm=[0., 0., 8.], normal=[0., 0., 1.], u=[1., 0., 0.], v=[0., 1., 0.])
    plane = dict(lines=[], frame=frame)
    history = dict(crossings=[], representatives=deepcopy(list(reps)), trace_hash="trace")
    for i, rows in enumerate(lines):
        columns = {name: [row[name] for row in rows] for name in COLUMNS}
        plane["lines"].append(dict(source_id="S", spectral_index=i, wavelength_nm=510 + i * 20, sample_count=1024,
                                   crossing_count=len(rows), counted_crossing_count=sum(columns["counted"]),
                                   crossings=columns))
        if detail == "summary":
            continue
        for r in deepcopy(rows):
            if detail == "crossings":
                for event in r["events"]:
                    del event["point_mm"], event["path_id"]
            history["crossings"].append(r)
    return dict(planes={"screen": plane}, history=history, identity={"trace_hash": "trace"})


def test_filtered_late_hits_are_visible_when_the_first_32_all_miss():
    rows = [hit(i, counted=False) for i in range(32)]
    rows.extend(hit(i, "X", "Y") for i in range(32, 35))
    evidence = fixture(rows)
    evidence["history"] = None
    original = deepcopy(evidence)
    out = select_scene(evidence, "screen", limit=2)
    assert out["matched_crossings"] == out["matched_samples"] == out["counted_crossings"] == 3
    assert out["classes"] == {"unknown": 3}
    assert out["shown_paths"] == 0 and out["shown_points"] == 2
    assert [r["sample_index"] for r in out["items"]] == [32, 33]
    assert [r["point_mm"] for r in out["items"]] == [h["point_mm"] for h in rows[32:34]]
    assert all(r["basis"] == "point" and r["points_mm"] == [] for r in out["items"])
    assert json.loads(json.dumps(out, allow_nan=False)) == out
    assert evidence == original


def test_real_events_take_precedence_over_compact_earlier_hits_of_the_same_class():
    rows = [hit(0, "X", "Y", power=4), hit(1, "X", "Y"), hit(2), hit(3, "X")]
    evidence = fixture(rows, detail="crossings", reps=[rows[1]])
    out = select_scene(evidence, "screen", limit=3)
    assert out["matched_crossings"] == 4 and out["available_paths"] == 2
    assert out["classes"] == {"one_each": 2, "zero": 1, "x_only": 1}
    by_class = {r["class"]: r for r in out["items"]}
    assert by_class["one_each"]["row_index"] == 1
    assert by_class["one_each"]["basis"] == "representative"
    assert by_class["one_each"]["orders"] == [1, 1]
    assert by_class["one_each"]["points_mm"] == [[.1, 0., 0.], [.1, 0., 1.], [.1, 0., 2.], [.1, 0., 8.]]
    assert by_class["zero"]["basis"] == "direct"
    assert by_class["zero"]["points_mm"] == [rows[2]["origin_mm"], rows[2]["point_mm"]]
    assert by_class["x_only"]["points_mm"] == []
    by_class["one_each"]["events"][0]["groups"].append("changed")
    assert evidence["history"]["representatives"][0]["events"][0]["groups"] == ["X"]


def test_subsets_by_wavelength_class_and_view_count_before_display_limit():
    rows = [hit(0, "M", "N"), hit(1, "M", "N"), hit(2, "N", "N"), hit(3, "M", "N")]
    second = [hit(i, "M", "N", line=1) for i in range(4)]
    evidence = fixture(rows, second)
    out = select_scene(evidence, "screen", limit=1,
                       select={"classes": ["one_each"], "axes": ["M", "N"], "wavelength_nm": [510, 510]},
                       view={"kind": "cone", "coordinates": "local", "axis": [0, 0, 1], "half_angle_deg": 10,
                             "region_mm": [0, -1, .25, 1]})
    assert out["counted_crossings"] == 8 and out["matched_crossings"] == 2
    assert out["matched_samples"] == out["available_paths"] == 2
    assert out["shown_paths"] == 1 and out["items"][0]["orders"] == [1, 1]
    assert select_scene(evidence, "screen", select={"region_mm": [4, 4, 5, 5]})["items"] == []


def test_multiple_wavelengths_show_one_copy_of_the_same_geometry_but_retain_real_displacements():
    rows = [hit(0, "X"), hit(1, "X"), hit(2, "X", "Y")]
    wave = [hit(0, "X", line=1), hit(1, "X", line=1, uv=[.2, 0]), hit(2, "X", "Y", line=1)]
    out = select_scene(fixture(rows, wave), "screen")
    assert out["matched_crossings"] == out["available_paths"] == 6 and out["matched_samples"] == 3
    assert out["shown_paths"] == 4
    examples = [r for r in out["items"] if r["class"] == "x_only"]
    assert [r["sample_index"] for r in examples] == [0, 1, 1]
    assert [r["spectral_index"] for r in examples] == [0, 0, 1]
    compact = select_scene(fixture(rows, wave, detail="crossings", reps=[rows[0]]), "screen")
    assert sum(r["sample_index"] == 0 for r in compact["items"]) == 1


def test_ancestral_events_and_repeated_visits_use_the_selected_branch_prefix():
    parent = hit(0, "X")
    child = hit(1, "X", "Y", sample=0, branch=".child", visit=1)
    child["events"][0]["path_id"] = parent["path_id"]
    again = hit(2, "X", "Y", "Y", sample=0, branch=".child", visit=2)
    again["events"][0]["path_id"] = parent["path_id"]
    sibling = hit(3, "X", "Y", sample=0, branch=".sibling", visit=1)
    sibling["events"][1]["point_mm"][0] += .25
    evidence = fixture([parent, child, again, sibling])
    out = select_scene(evidence, "screen")
    assert out["shown_paths"] == 4 and out["matched_samples"] == 1
    obj = select_scene(evidence, "screen", select={"path_ids": [child["path_id"]], "crossing_indices": [1]})
    assert obj["matched_crossings"] == 1
    assert obj["items"][0]["points_mm"] == [[0., 0., z] for z in (0., 1., 2., 8.)]
    bad = deepcopy(evidence)
    bad["history"]["crossings"][1]["events"][-1]["path_id"] = sibling["path_id"]
    with pytest.raises(ValueError, match="branch"):
        select_scene(bad, "screen")


def test_truncated_history_keeps_unclassified_native_points_and_records_selection_gaps():
    rows = [hit(0, "X"), hit(1, "X", "Y"), hit(2), hit(3, "Y")]
    evidence = fixture(rows, reps=[rows[1]])
    h = evidence["history"]
    h["crossings"] = h["crossings"][:1]
    h["crossings_truncated"] = True
    h["crossings"][0]["history_complete"] = False
    out = select_scene(evidence, "screen")
    assert out["history_truncated"] and out["shown_points"] == 3
    assert out["classes"] == {"unknown": 3, "one_each": 1}
    with pytest.raises(MissingEvidence):
        select_scene(evidence, "screen", select={"classes": ["one_each"]})
    out = select_scene(evidence, "screen", select={"classes": ["one_each"], "missing": "exclude"})
    assert out["matched_crossings"] == 1 and out["unresolved_crossings"] == 3
    assert out["items"][0]["row_index"] == 1 and out["unresolved_power_W"] == 3


def test_summary_without_columns_is_explicitly_examples_only():
    rows = [hit(0, "X"), hit(1, "X", "Y")]
    evidence = fixture(rows, detail="summary", reps=[rows[1]])
    del evidence["planes"]["screen"]["lines"][0]["crossings"]
    evidence["crossing_columns"] = False
    out = select_scene(evidence, "screen")
    assert out["coverage"] == "representatives" and out["counted_crossings"] == 2
    assert out["matched_crossings"] == out["shown_paths"] == 1
    evidence["history"]["representatives"] = []
    with pytest.raises(MissingEvidence):
        select_scene(evidence, "screen")


def test_native_opposite_visits_at_the_same_location_are_not_redundant_spectra():
    visits = [hit(0), hit(1, sample=0)]
    visits[1]["direction_n"] = -1
    evidence = fixture(visits, detail="summary")
    ans = select_scene(evidence, "screen")
    assert ans["matched_crossings"] == ans["shown_points"] == 2
    assert ans["matched_samples"] == 1
    assert [r["row_index"] for r in ans["items"]] == [0, 1]


def test_late_classes_representatives_and_gaps_are_independent_of_batches(monkeypatch):
    from os_optics_kit.observation import scene_selection

    rows = [hit(i, "X", power=16 - i) for i in range(12)]
    rows += [hit(12, "Y"), hit(13, "X", "Y")]
    wave = [hit(i, "X", line=1, power=i + 1) for i in range(14)]
    ev = fixture(rows, wave, detail="crossings", reps=rows[-3:])
    ev["history"]["crossings"] = ev["history"]["crossings"][:-3]
    opts = dict(limit=5, select={"classes": ["x_only", "y_only", "one_each"], "missing": "exclude"})
    recorded = select_scene(ev, "screen", **opts)
    assert recorded["shown_paths"] == 3
    assert recorded["unresolved_crossings"] == 3
    assert recorded["unresolved_power_W"] == 39
    for size in (1, 2, 4, 7, 13, 28):
        monkeypatch.setattr(scene_selection, "_BATCH", size)
        assert select_scene(ev, "screen", **opts) == recorded


@pytest.mark.parametrize("bad", [True, False, 0, -1, 2.5, 513, "2", None])
def test_invalid_limits(bad):
    with pytest.raises(ValueError):
        select_scene(fixture([]), "screen", limit=bad)


def test_wrong_plane_or_uncounted_selection_is_not_a_fallback():
    evidence = fixture([hit(0)])
    with pytest.raises(ValueError, match="not retained"):
        select_scene(evidence, "other")
    with pytest.raises(ValueError, match="counted"):
        select_scene(evidence, "screen", select={"counted": False})
    with pytest.raises(ValueError, match="source_ids"):
        select_scene(evidence, "screen", select={"source_ids": ["other"]})
    assert select_scene(fixture([]), "screen", limit=512)["items"] == []


@pytest.mark.parametrize("key,value", [
    ("sample_index", 3), ("row_index", 2), ("source_id", "alias"), ("spectral_index", 2), ("power_W", 3),
    ("wavelength_nm", 505), ("path_id", "sibling"), ("crossing_index", 1), ("point_mm", [0., 0., 9.]),
    ("direction", [1., 0., 0.]), ("counted", False), ("events", []),
])
def test_representative_must_match_this_native_hit_and_history(key, value):
    row = hit(0, "X")
    evidence = fixture([row], detail="crossings", reps=[row])
    evidence["history"]["representatives"][0][key] = value
    with pytest.raises(ValueError):
        select_scene(evidence, "screen")


def test_wrong_trace_or_duplicate_representative_is_rejected():
    row = hit(0, "X")
    evidence = fixture([row], reps=[row])
    evidence["history"]["trace_hash"] = "different"
    with pytest.raises(ValueError, match="trace_hash"):
        select_scene(evidence, "screen")
    with pytest.raises(ValueError, match="ambiguous"):
        select_scene(fixture([row], reps=[row, row]), "screen")
    with pytest.raises(ValueError, match="duplicate"):
        select_scene(fixture([row, hit(1, sample=0)]), "screen")


@pytest.mark.parametrize("detail", ["summary", "crossings", "events"])
def test_engine_examples_match_their_own_counted_rows(tmp_path, detail):
    if not hasattr(pytest.importorskip("os_optics.local"), "SampleHistory"):
        pytest.skip("Engine without optional sampled history")
    from os_optics_kit.observation import evaluate, example, load_evidence

    q = example("channels")
    q["array"]["source"]["sample_count"] = 64
    q.update(record={"detail": detail, "representatives": 8}, checks=["power"])
    file = tmp_path / "evidence.json"
    assert evaluate(q, save=file)["execution"] == "completed"
    original = file.read_bytes()
    evidence = load_evidence(file)
    out = select_scene(evidence, "IMG")
    assert out["shown_paths"] > 0 and out["matched_crossings"] == out["counted_crossings"]
    assert (out["shown_points"] == 0) == (detail == "events")
    actual = {r["row_index"]: r for r in evidence["history"]["representatives"]}
    for item in out["items"]:
        if item["basis"] == "representative":
            record = actual[item["row_index"]]
            assert item["points_mm"] == [record["origin_mm"], *(e["point_mm"] for e in record["events"]), record["point_mm"]]
    assert file.read_bytes() == original
