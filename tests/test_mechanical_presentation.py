"""Inspect the fields that drive the offline viewer and the matched comparison framing."""

from types import SimpleNamespace

import pytest

from os_optics_kit.mechanical.presentation import write_views


def _case(x, status):
    ids = dict(query_id=f"q{x}", observation_id=f"mesh{x}", assembly_id="cell", pose_id=f"pose{x}")
    identity = dict(scene_content_hash="trace", mechanical=dict(export_authorized=True, **ids))
    part = SimpleNamespace(part_class="MECHANICAL", meshes=(True,), bounds=((x, 1, 0), (x + 1, 5, 7)))
    scene = SimpleNamespace(identity=identity, parts=(part,))
    report = dict(**ids, status=status, coverage=dict(delivered=3, excluded=2), recording="full",
                  state="<script>unsafe()</script>", positions=dict(stop=x), unresolved_pairs=0,
                  by_path=dict(clear=2, blocked=1, unknown=0), optical_status="INCOMPLETE",
                  fit_status="not_run", gauge_status="not_run", checks=[], gauge_checks=[], events=[])
    return scene, report


def test_same_camera_and_diagnostics(tmp_path, monkeypatch):
    viewer = pytest.importorskip("os_optics.viewer")
    frames = []

    def snapshots(scene, *, shots, frame, **kwargs):
        frames.append((shots, frame))
        return {"hardware": (b"png", {})}

    monkeypatch.setattr(viewer, "snapshot_images", snapshots)
    monkeypatch.setattr(viewer, "view_document", lambda scene: scene.identity)
    monkeypatch.setattr(viewer, "standalone_html", lambda doc: doc["mechanical"]["pose_id"].encode())
    old_view, old = _case(-4, "BLOCKED")
    old["events"] = [dict(instance="cap", ray_index=4, path_id="a&b", segment=2, status="blocked",
                          intervals=[dict(thickness_mm=.042, entry_mm=[1, 2, 3], exit_mm=[1, 2, 3.042])])]
    view, report = _case(1, "FAIL")
    report.update(by_path=dict(clear=2, unknown=1, blocked=0), unresolved_pairs=1, fit_status="fail",
                  gauge_status="pass")
    report["checks"] = [dict(kind="path", id="travel", status="fail", left="cap", right="bolt", minimum_mm=.05,
                             coverage="partial", reason="interference", samples=[{}, {}],
                             witness=dict(positions=dict(stop=4), gap_mm=0, interference_mm3=1.4))]
    report["gauge_checks"] = [dict(id="access", minimum_mm=.05, instances=[
        dict(status="pass", instance="cap", lower_bound_mm=.08, reason="separated_bounds")])]
    write_views(tmp_path, view, report, previous=(old_view, old))
    assert frames[0] == frames[1]
    assert frames[0][1] == (-4, 1, 0, 2, 5, 7)
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    for text in ("a&amp;b", "0.042", "3.042", "INCOMPLETE", "1.4", "stop = 4", "partial", "≥ 0.08",
                 "Excluded 2 records", "BLOCKED", "FAIL", "current.png", "previous.png"):
        assert text in page
    assert "<script>" not in page
    assert (tmp_path / "previous.html").read_bytes() == b"pose-4"
    assert (tmp_path / "view.html").read_bytes() == b"pose1"


def test_refuse_mismatched_or_unauthorized_view_before_writing(tmp_path):
    pytest.importorskip("os_optics.viewer")
    old_view, old = _case(-4, "BLOCKED")
    old_view.identity["mechanical"]["export_authorized"] = False
    scene, report = _case(0, "BLOCKED")
    with pytest.raises(ValueError, match="authorization"):
        write_views(tmp_path, scene, report, previous=(old_view, old))
    with pytest.raises(ValueError, match="does not match"):
        write_views(tmp_path, scene, old)
    assert not list(tmp_path.iterdir())
