"""Opt-in export, run integrity and binding to the actual recorded sample."""

from dataclasses import replace
import json

import pytest

from os_optics_kit.mechanical import bridge, check
from os_optics_kit.mechanical.example import create_example
from os_optics_kit.mechanical.workflow import read_object
from os_optics_kit.optical_paths import _digest
from os_optics_kit.render3d.evidence import load

viewer = pytest.importorskip("os_optics.viewer.mechanical")


@pytest.fixture
def demo(tmp_path):
    directory = tmp_path / "optical run"
    create_example(directory)
    return directory


def test_requires_explicit_export_before_loading(tmp_path):
    for denied in (False, None, 1):
        with pytest.raises(ValueError, match="allow-export"):
            load(tmp_path, None, allow_export=denied)


def test_verified_optics_only(demo, monkeypatch):
    from os_optics import viewer

    run = demo / "run"
    scene, source = load(run, None, allow_export=True)
    # the Engine may add a WARNING that bounds the light the lens rim takes from the Gaussian tails
    assert source["optical_status"] in ("PASS", "WARNING") and source["mechanical"] is None
    assert source["scene_content_hash"] == scene.identity["scene_content_hash"]
    assert source["run"]["trace_hash"]
    with pytest.raises(ValueError, match="run directory"):
        load(scene, None, allow_export=True)
    monkeypatch.setattr(viewer, "load_view", lambda _: replace(scene, view_kind=viewer.ASSEMBLY_VIEW))
    with pytest.raises(ValueError, match="restricted"):
        load(run, None, allow_export=True)
    monkeypatch.setattr(viewer, "load_view", lambda _: replace(scene, identity={"scene_content_hash": "other"}))
    with pytest.raises(ValueError, match="changed after verification"):
        load(run, None, allow_export=True)
    rays = run / "ray_data.json"
    rays.write_bytes(rays.read_bytes() + b" ")
    with pytest.raises(ValueError, match="verification failed"):
        load(run, None, allow_export=True)


def test_evidence_replay_and_tampering(demo, tmp_path, monkeypatch):
    from os_optics_kit.mechanical import presentation

    def measure(assembly, packet, roles, **kwargs):
        common = dict(units="mm", versions={}, assembly_id="A", pose_id="P", positions={})
        instance = dict(id="ring", part="tube", frame=packet["frame"])
        face = dict(first_vertex=0, vertex_count=3, first_triangle=0, triangle_count=1)
        mesh = dict(**instance, design_id="D", faces=[face], triangle_faces=[0],
                    vertices_mm=[[0, 0, 0], [1, 0, 0], [0, 1, 0]], triangles=[[0, 1, 2]])
        observation = dict(**common, schema="os-mech/observation/1", coordinates="world", winding="ccw_outward",
                           subject="assembly", instances=[mesh])
        observation["observation_id"] = "sha256:" + _digest(observation)
        fit = dict(**common, instances=[instance], checks=[], bom=[dict(part="tube", design_id="D")],
                   status="not_run", requirements_id=None)
        counts = dict(clear=1, blocked=0, unknown=0)
        paths = dict(**common, frame=packet["frame"], input_id=bridge._identity(packet), query_id="Q",
                     roles=roles, status="clear", coverage={"unresolved_pairs": 0}, by_path=counts,
                     by_instance={"ring": dict(pairs=counts)},
                     paths=[dict(id=packet["path_ids"][0], status="clear", events=[])])
        return dict(assembly=fit, paths=paths, observation=observation)

    monkeypatch.setattr(bridge, "measure", measure)
    monkeypatch.setattr(presentation, "write_views", lambda *a, **kw: None)
    out = tmp_path / "check"
    run = demo / "run"
    spec = read_object(demo / "scene.json")
    spec["roles"] = {"ring": "obstacle"}
    report = check(run, read_object(demo / "before.json"), spec, out=out, ray_indices=[96],
                   view=True, allow_export=True)
    scene, source = load(run, out, allow_export=True)
    assert source["mechanical"]["observation_id"] == report["observation_id"]
    assert source["mechanical"]["by_path"]["clear"] == 1
    assert scene.parts[-1].facts["mechanical"]["instance"] == "ring"
    assert scene.beams[-1].beam_id == "mech/path/beam#0/96"

    def reseal():
        report.pop("report_sha256")
        report["report_sha256"] = _digest(report)
        (out / "report.json").write_text(json.dumps(report), encoding="utf-8")

    report["fit_status"] = "fail"
    reseal()
    with pytest.raises(ValueError, match="fit_status"):
        load(run, out, allow_export=True)

    report["fit_status"] = "not_run"
    packet = read_object(out / "packet.json")
    packet["paths"][0]["vertices_mm"][0][0] += 1
    (out / "packet.json").write_text(json.dumps(packet), encoding="utf-8")
    with pytest.raises(ValueError, match="modified comparison evidence"):
        load(run, out, allow_export=True)
    report["documents"]["packet"] = _digest(packet)
    reseal()
    with pytest.raises(ValueError, match="stale mechanical paths"):
        load(run, out, allow_export=True)

    report["observation_id"] = None
    reseal()
    with pytest.raises(ValueError, match="--view"):
        load(run, out, allow_export=True)
