"""Public render3d workflow, including an optional real end-to-end CAD round trip."""

import json
import os

import pytest

from os_optics_kit import cli, mechanical, render3d
from os_optics_kit.mechanical.example import create_example
from os_optics_kit.mechanical.workflow import read_object
from os_optics_kit.render3d import workflow


def test_cli_help_and_consent(tmp_path, capsys):
    assert cli.main(["render3d", "--help"]) == 0
    assert "--renderer" in capsys.readouterr().out
    folder = tmp_path / "new"
    assert cli.main(["render3d", "run", "--out", str(folder)]) == 4
    assert "--allow-export" in capsys.readouterr().err
    assert not folder.exists()


def test_protect_sources_and_existing_exports(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    for output in (run, run / "sub" / "view", tmp_path):
        with pytest.raises(ValueError, match="fresh"):
            render3d.render(run, out=output, allow_export=True)
    assert not list(run.iterdir())


def test_visibility_groups_and_explicit_overrides():
    objects = [dict(id=k) for k in ("side", "clear", "rim", "sensor")]
    lens = dict(part_id="AS", kind="OPTICAL_UNIT", member_id="L1", default_visible=True)
    mapping = dict(side=dict(lens, surface_id=None), clear=dict(lens, surface_id="L1-S1"),
                   rim=dict(lens, surface_id="L1-S1"),
                   sensor=dict(part_id="image", kind="TARGET_PLANE", member_id=None, surface_id=None,
                               default_visible=False))
    select = workflow._visible
    assert select(objects, mapping, (), ["L1-S1"]) == objects[:1]
    assert select(objects, mapping, ["L1"], ["side"]) == objects[1:3]
    assert select(objects, mapping, ["image"], []) == objects[3:]
    with pytest.raises(ValueError, match="no visible"):
        select(objects, mapping, (), ["AS"])
    with pytest.raises(ValueError, match="unknown"):
        select(objects, mapping, ["S1"], [])


@pytest.mark.skipif(not all(os.environ.get(k) for k in ("OS_OPTICS_KIT_TEST_RENDERER", "OS_OPTICS_TEST_MECH")),
                    reason="set trusted OS Render and OS Mech executables")
def test_measured_clip_comparison_and_cad(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    pytest.importorskip("os_optics.viewer")
    from os_optics_kit.render3d import scene

    # Exercise the external NPY path on a real observation without a huge fixture.
    monkeypatch.setattr(scene, "_INLINE_ROWS", 100)
    mech = os.environ["OS_OPTICS_TEST_MECH"]
    renderer = os.environ["OS_OPTICS_KIT_TEST_RENDERER"]
    demo = tmp_path / "demo"
    create_example(demo)
    run = demo / "run"
    opts = dict(style="section", paths=("beam#0/96",), renderer=renderer, allow_export=True)
    first = tmp_path / "first frame"
    narrow = tmp_path / "before"
    reports = []
    for name, directory in [("before", first), ("after", tmp_path / "second")]:
        check = tmp_path / name
        mechanical.check(run, read_object(demo / f"{name}.json"), read_object(demo / "scene.json"),
                         out=check, mech=mech, view=True, allow_export=True)
        reports.append(render3d.render(run, out=directory, mechanical=check,
                                       compare=None if directory == first else first, **opts))
    before, after = reports
    assert any(name.startswith("meshes/") for name in before["files"])
    assert before["camera"] == after["camera"]
    assert before["overlay"]["clips"]["segments"] == 1 and "clips" not in after["overlay"]
    assert after["comparison"]["changes"]["depth"] > 0
    assert after["comparison"]["before_sha256"] == before["sha256"]
    assert json.loads((first / "render.json").read_bytes()) == before
    y, x = np.argwhere(np.load(first / "clips/segment.npy", allow_pickle=False) >= 0)[10]
    hit = render3d.pick(first, int(x), int(y), layer="clips", renderer=renderer)
    assert hit["record"]["source_segment"] == 2
    assert hit["record"]["mechanical"]["thickness_mm"] == pytest.approx(2.414756)
    selection = render3d.pick(first, 532, 295, renderer=renderer)
    assert selection["status"] == "ok" and selection["instance"] == "baffle"
    cad = mechanical.pick(read_object(demo / "before.json"), read_object(narrow / "observation.json"),
                          selection, mech=mech)
    assert cad["status"] == "ok" and cad["face"] == selection["face"]
    (first / "objects.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="modified"):
        render3d.pick(first, 532, 295, renderer=renderer)
    with pytest.raises(ValueError, match="modified"):
        render3d.render(run, out=tmp_path / "third", mechanical=narrow, compare=first, **opts)
