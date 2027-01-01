"""End-to-end observe CLI tests of offline receiver scenes using native sampled runs."""

from __future__ import annotations

from dataclasses import replace
import json
import shutil
from unittest.mock import patch

import pytest

from os_optics_kit import cli
from os_optics_kit.observation import crossing_rows, example, load_evidence
from os_optics_kit.observation.arrays import build_array
from tests.workflow_fixtures import invoke


def _write(path, obj):
    path.write_text(json.dumps(obj), encoding="utf-8")
    return path


def _request():
    req = example("channels")
    req["array"]["counts"] = [5, 5]
    req["array"]["source"]["sample_count"] = 64
    req["checks"] = ["power"]
    return req


@pytest.mark.parametrize("inner", [0.0, 1.0])
def test_offset_round_receivers_preserve_the_outer_and_obstructed_area(inner):
    np = pytest.importorskip("numpy")
    pytest.importorskip("os_optics.viewer.model")
    from os_optics_kit.observation.scene import _geometry, _reference

    frame = dict(center_mm=[1, 2, 3], u=[0, 1, 0], v=[0, 0, 1],
                 aperture=dict(shape="circle", radius_mm=3., obstruction_radius_mm=inner, center_offset_mm=[-2, 1]))
    part = _reference(frame, "OBSERVATION_PLANE", "A", (1, 0, 0))
    mesh, = part.meshes
    assert np.allclose(mesh.positions[:, 0], 1)
    r = np.linalg.norm(mesh.positions - np.asarray([1, 0, 4]), axis=1)
    assert np.all(np.isclose(r, 3.) | np.isclose(r, inner))
    a, b, c = mesh.positions[mesh.triangles].transpose((1, 0, 2))
    areas = np.cross(b - a, c - a)[:, 0] * .5
    assert np.all(areas > 0)
    assert areas.sum() == pytest.approx(np.pi * (9 - inner**2), rel=.001)
    embedded = replace(part, meshes=(mesh, replace(mesh, material="footprint_000000")),
                       facts={"footprints": [{"path_id": "not-selected"}], "other": 1})
    clean, = _geometry((embedded,))
    assert len(clean.meshes) == 1 and clean.meshes[0] is mesh
    assert clean.facts == {"footprints": [], "other": 1}
    assert len(embedded.meshes) == 2


def test_isolated_point_without_a_known_aperture_has_a_usable_camera(saved):
    from os_optics_kit.observation.scene import _document
    from os_optics_kit.observation.scene_selection import select_scene

    artifact, _ = saved
    evidence = load_evidence(artifact)
    evidence["frames"] = {}
    evidence["planes"]["IMG"]["frame"].pop("aperture")
    evidence["planes"]["IMG"]["frame"].pop("size_mm")
    selection = select_scene(evidence, "IMG", limit=1)
    hit, = selection["items"]
    hit.update(points_mm=[], events=[], basis="point")
    selection.update(shown_paths=0, shown_points=1)
    doc = _document(evidence, selection, None)
    assert len(doc["markers"]) == 1 and not doc["parts"] and not doc["beams"]
    assert doc["observation"]["receiver_outline"] is None
    box = doc["focus_bounds"]
    assert all(lo < x < hi for lo, x, hi in zip(box["min_mm"], hit["point_mm"], box["max_mm"], strict=True))


def _observe(*args, reject=False):
    code, data, error = invoke(cli.main, ["observe", *map(str, args)])
    if reject:
        assert code == 4 and data is None, (code, data, error)
        return json.loads(error)["error"]["message"]
    assert code == 0 and not error, (code, data, error)
    return data


def _render(source, out, *options):
    with patch("os_optics.local.EvaluationSession.evaluate", side_effect=AssertionError("unexpected trace")):
        report = _observe("scene", source, "--out", out, *options)
    page = out.read_bytes()
    assert report["path"] == str(out) and report["bytes"] == len(page)
    assert report["cost"] == {"traces": 0, "samples": 0}
    assert b"<script src=" not in page
    block = page.split(b'id="opensci-view-document" type="application/json">', 1)[1].split(b"</script>", 1)[0]
    doc = json.loads(block)
    obs = doc["observation"]
    assert all(report[key] == obs[key] for key in ("observation_id", "geometry", "limit", "matched_crossings",
                                                   "counted_crossings", "shown_paths", "shown_points"))
    assert len(doc["beams"]) == obs["shown_paths"]
    assert len(doc["markers"]) == len(obs["items"]) == obs["shown_paths"] + obs["shown_points"]
    return doc


@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    local = pytest.importorskip("os_optics.local")
    if not hasattr(local, "SampleHistory"):
        pytest.skip("Engine without optional sampled history")
    root = tmp_path_factory.mktemp("saved")
    artifact, run = root / "E.json", root / "run"
    req = _request()
    report = _observe("run", _write(root / "request.json", req), "--representatives", 3, "--save", artifact)
    assert report["cost"]["traces"] == 1 and report["cost"]["samples"] == 64
    local.EvaluationSession().evaluate(build_array(req["array"])["project"], outputs=("complete",)).write_run(run)
    return artifact, run


def test_cli_representatives_only_changes_recording_policy(tmp_path):
    req = _request()
    path = _write(tmp_path / "request.json", req)
    no = _observe("plan", path, "--representatives", 0)
    yes = _observe("plan", path, "--representatives", 3)
    assert no["record"]["detail"] == "none"
    assert yes["record"] == {"detail": "summary", "representatives": 3}
    assert yes["outputs"] == no["outputs"] and yes["estimate"]["samples"] == no["estimate"]["samples"] == 64
    _write(path, dict(req, record="events"))
    assert _observe("plan", path, "--representatives", 2)["record"] == {"detail": "events", "representatives": 2}
    for invalid in (-1, "1.5"):
        assert "representatives" in _observe("run", path, "--representatives", invalid, reject=True)
    _write(path, dict(req, record="none"))
    assert "none" in _observe("plan", path, "--representatives", 1, reject=True)
    assert "none" in _observe("run", path, "--record", "none", "--representatives", 1, reject=True)
    _write(path, dict(req, record={"representatives": 3, "max_paths": 8}))
    assert "none" in _observe("plan", path, "--record", "none", reject=True)
    override = _observe("plan", path, "--record", "events", "--representatives", 2)
    assert override["record"] == {"detail": "events", "representatives": 2, "max_paths": 8}
    _write(path, dict(req, checks=[]))
    report = _observe("run", path, "--record", "events", "--representatives", 3)
    assert report["execution"] == "skipped" and report["cost"]["traces"] == 0


def test_evidence_export_preserves_recorded_vertices_and_does_not_invent_paths(saved, tmp_path):
    artifact, _ = saved
    original = artifact.read_bytes()
    evidence = load_evidence(artifact)
    rows = {row["row_index"]: row for row in evidence["history"]["representatives"]}
    assert len(rows) == 3
    doc = _render(artifact, tmp_path / "scene.html", "--plane", "IMG")
    obs = doc["observation"]
    assert obs["geometry"] == "reference_frames" and doc["identity"]["evidence_digest"] == evidence["digest"]
    assert obs["shown_paths"] == len(rows) and obs["shown_points"] > 0
    assert any(row["class"] == "one_each" for row in obs["items"])
    beams = iter(doc["beams"])
    for item, mark in zip(obs["items"], doc["markers"], strict=True):
        assert mark["position_mm"] == item["point_mm"]
        row = rows.get(item["row_index"])
        if row is None:
            assert item["basis"] == "point" and item["points_mm"] == []
        else:
            points = [row["origin_mm"], *(e["point_mm"] for e in row["events"]), row["point_mm"]]
            assert item["points_mm"] == next(beams)["runs"][0]["points"] == points
    assert artifact.read_bytes() == original


def test_explicit_events_attach_full_paths_without_changing_the_reading(saved, tmp_path):
    artifact, _ = saved
    original = load_evidence(artifact)
    events = tmp_path / "events.json"
    _observe("run", _write(tmp_path / "request.json", _request()), "--record", "events", "--save", events)
    complete = load_evidence(events)
    assert complete["identity"]["trace_hash"] == original["identity"]["trace_hash"]
    assert complete["planes"]["IMG"]["power_W"] == original["planes"]["IMG"]["power_W"]
    spec = {"artifact": events.name, "select": {"classes": ["one_each"]}}
    doc = _render(_write(tmp_path / "select.json", spec), tmp_path / "events.html")
    obs = doc["observation"]
    assert obs["counted_crossings"] > obs["matched_crossings"] == obs["shown_paths"] > 0
    assert all(it["basis"] == "events" and it["orders"] == [1, 1] for it in obs["items"])


def test_real_layout_uses_its_meshes_but_never_imports_preview_paths(saved, tmp_path):
    from os_optics.viewer.model import view_document
    from os_optics.viewer.optical import optical_view_scene

    artifact, run = saved
    native = view_document(optical_view_scene(run))
    assert native["parts"] and native["beams"]
    alone = _render(run, tmp_path / "run.html", "--limit", 2)
    joint = _render(artifact, tmp_path / "joined.html", "--layout", run, "--limit", 2)
    for doc in (alone, joint):
        assert doc["parts"] == native["parts"]
        assert doc["identity"]["scene_content_hash"] == native["identity"]["scene_content_hash"]
        assert doc["observation"]["geometry"] == "verified_run"
        assert doc["observation"]["counted_crossings"] == doc["observation"]["matched_crossings"] > 2
    assert not alone["beams"] and alone["observation"]["shown_points"] == 2
    assert joint["observation"]["shown_paths"] > 0
    assert joint["identity"]["trace_hash"] == alone["identity"]["trace_hash"]


def test_no_representatives_gives_only_true_counted_points_and_empty_selection_stays_empty(saved, tmp_path):
    _, run = saved
    req = _request()
    req["array"]["source"]["seed"] += 1
    artifact = tmp_path / "points.json"
    _observe("run", _write(tmp_path / "request.json", req), "--representatives", 0, "--save", artifact)
    data = load_evidence(artifact)
    counted = {r["row_index"]: r for r in crossing_rows(data, "IMG") if r["counted"]}
    out = tmp_path / "hits.html"
    doc = _render(artifact, out, "--limit", 1)
    obs = doc["observation"]
    assert obs["matched_crossings"] == len(counted) > 1
    assert len(doc["markers"]) == 1 and not doc["beams"]
    item, = obs["items"]
    assert item["basis"] == "point" and item["point_mm"] == counted[item["row_index"]]["point_mm"]
    original = out.read_bytes()
    assert "different" in _observe("scene", artifact, "--layout", run, "--out", out, "--overwrite", reject=True)
    assert out.read_bytes() == original
    spec = {"artifact": artifact.name, "select": {"region_mm": [100, 100, 101, 101]}}
    empty = _render(_write(tmp_path / "empty.json", spec), out, "--overwrite")
    assert empty["observation"]["counted_crossings"] == len(counted)
    assert empty["observation"]["matched_crossings"] == 0
    assert empty["parts"] and not empty["markers"] and not empty["beams"]


def test_scene_errors_do_not_publish_a_view_or_overwrite_an_input(saved, tmp_path):
    artifact, run = saved
    target = tmp_path / "view.html"
    for args in (("--limit", 0), ("--limit", 513), ("--plane", "missing")):
        _observe("scene", artifact, *args, "--out", target, reject=True)
        assert not target.exists()
    damaged = load_evidence(artifact)
    damaged["planes"]["IMG"]["power_W"] = 1.
    _write(tmp_path / "damaged.json", damaged)
    assert "checksum" in _observe("scene", tmp_path / "damaged.json", "--out", target, reject=True)
    assert not target.exists()
    _observe("scene", run, "--layout", tmp_path / "other", "--out", target, reject=True)
    wrapper = _write(tmp_path / "selection.json", {"artifact": str(artifact)})
    for source, dest in ((artifact, artifact), (wrapper, artifact), (wrapper, wrapper),
                         (run, run / "manifest.json"), (artifact, run / "optical_scene.glb")):
        before = dest.read_bytes()
        message = _observe("scene", source, "--layout", run, "--out", dest, "--overwrite", reject=True)
        assert "conflicts" in message and dest.read_bytes() == before
    assert not target.exists()


@pytest.mark.parametrize("name", ["optical_scene.json", "optical_scene.glb"])
def test_layout_changed_after_run_verification_is_rejected(saved, tmp_path, name):
    from os_optics.results import load_run

    artifact, run = saved
    copy = shutil.copytree(run, tmp_path / "copy")
    out = tmp_path / "view.html"

    def changing_load(*args, **kwargs):
        loaded = load_run(*args, **kwargs)
        path = copy / name
        body = bytearray(path.read_bytes())
        body[-1] ^= 1
        path.write_bytes(body)
        return loaded

    with patch("os_optics.results.load_run", side_effect=changing_load) as load:
        message = _observe("scene", artifact, "--layout", copy, "--out", out, reject=True)
    load.assert_called_once()
    assert name in message and not out.exists()
