"""Run identity, sample scope, comparison and an opt-in independent CAD replay."""

import json
import os

import pytest

from os_optics_kit import cli
from os_optics_kit.mechanical import bridge, check, pick
from os_optics_kit.mechanical.example import create_example
from os_optics_kit.mechanical.workflow import read_object


@pytest.fixture
def demo(tmp_path):
    pytest.importorskip("os_optics.local", reason="the example run needs the Engine")
    folder = tmp_path / "cell 机械"
    create_example(folder)
    return folder


def test_refusals_before_measurement(demo, tmp_path, capsys):
    args = ["mechanical", "check", str(demo / "run"), str(demo / "before.json"), str(demo / "scene.json"),
            "--out", str(tmp_path / "out"), "--mech", str(tmp_path / "missing")]
    for extra, expected in [(["--view"], "--allow-export"), ([], "OS Mech unavailable")]:
        assert cli.main(args + extra) == 4
        assert expected in json.loads(capsys.readouterr().err)["error"]["message"]

    rays = demo / "run/ray_data.json"
    rays.write_bytes(rays.read_bytes() + b" ")
    assert cli.main(args) == 4
    assert "verification failed" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
    with pytest.raises(ValueError, match="outside"):
        check(demo / "run", read_object(demo / "after.json"), read_object(demo / "scene.json"),
              out=demo / "run/evidence")
    duplicate = tmp_path / "scene.json"
    duplicate.write_text('{"roles":{"cell":"obstacle","cell":"reference"}}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        read_object(duplicate)


def test_unknown_and_comparison_integrity(demo, tmp_path, monkeypatch):
    def unavailable(assembly, packet, roles, **options):
        assert not options["observe"]
        assert packet["metadata"]["project_binding"] == "verified_run"
        paths = dict(status="unknown", coverage={"unresolved_pairs": 1}, by_path=dict(clear=0, blocked=0, unknown=1),
                     paths=[dict(id=packet["path_ids"][0], status="unknown",
                                 events=[dict(instance="cell", segment=0, status="unknown", intervals=[])])],
                     assembly_id="a", pose_id="p", query_id="q", versions={}, roles=roles, positions={},
                     input_id=bridge._identity(packet))
        return dict(paths=paths, assembly=dict(status="not_run", checks=[], requirements_id=None))

    monkeypatch.setattr(bridge, "measure", unavailable)
    assembly = read_object(demo / "after.json")
    scene = read_object(demo / "scene.json")
    del scene["requirements"]
    args = demo / "run", assembly, scene
    before, after = tmp_path / "first", tmp_path / "second"
    report = check(*args, out=before, ray_indices=[0])
    optics = read_object(demo / "run/local_validation.json")["validation_status"]
    assert report["status"] == "UNKNOWN" and report["optical_status"] == optics and optics in ("PASS", "WARNING")
    assert report["fit_status"] == "not_run" and not (before / "observation.json").exists()
    assert report["events"][0]["ray_index"] == 0
    with pytest.raises(ValueError, match="same optical sample"):
        check(*args, out=after, ray_indices=[1], compare=before)
    (before / "paths.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="modified comparison evidence"):
        check(*args, out=after, ray_indices=[0], compare=before)
    assert not after.exists()


def test_stale_mesh_pick_rejected_before_process_launch():
    selection = dict(instance="ring", triangle=0, weights=[0.2, 0.6, 0.2], observation_id="old")
    with pytest.raises(ValueError, match="matching assembly"):
        pick({}, dict(subject="assembly", observation_id="new"), selection)


@pytest.mark.skipif(not os.environ.get("OS_OPTICS_TEST_MECH"), reason="set OS_OPTICS_TEST_MECH to a trusted OS Mech CLI")
def test_cad_iteration(demo, tmp_path):
    mech = os.environ["OS_OPTICS_TEST_MECH"]
    narrow, revised = tmp_path / "narrow", tmp_path / "open"
    run = demo / "run"
    first = read_object(demo / "before.json")
    second = read_object(demo / "after.json")
    scene = read_object(demo / "scene.json")
    before = check(run, first, scene, out=narrow, mech=mech, view=True, allow_export=True)
    assert before["by_path"] == dict(blocked=36, clear=61, unknown=0)
    assert all(event["instance"] == "baffle" and event["ray_index"] > 0 for event in before["events"])
    assert before["events"][-1]["intervals"][0]["thickness_mm"] == pytest.approx(2.414756)
    after = check(run, second, scene, out=revised, mech=mech, view=True, allow_export=True, compare=narrow)
    assert after["status"] == "CLEAR" and after["by_path"]["clear"] == 97
    assert len(after["comparison"]["path_changes"]) == 36
    assert (revised / "previous.html").is_file()
    assert after["run"] == before["run"]
    travel = check(run, second, read_object(demo / "travel.json"), out=tmp_path / "travel", mech=mech)
    assert travel["status"] == "FAIL" and travel["by_path"]["clear"] == 97
    for side in ["L", "R"]:
        move = next(c for c in travel["checks"] if c["id"] == "travel_bolt_" + side)
        assert move["witness"]["interference_mm3"] == pytest.approx(5.433108, abs=1e-4)
    observation = read_object(narrow / "observation.json")
    selection = dict(instance="baffle", observation_id=before["observation_id"], triangle=0, weights=[0.2, 0.4, 0.4])
    assert pick(first, observation, selection, mech=mech)["status"] == "ok"
    with pytest.raises(ValueError, match="stale_observation"):
        pick(second, observation, selection, mech=mech)
