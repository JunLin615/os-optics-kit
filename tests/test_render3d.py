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
    help_text = capsys.readouterr().out
    assert all(flag in help_text for flag in ("--renderer", "--roll", "--preset", "--denoise", "optix"))
    folder = tmp_path / "new"
    assert cli.main(["render3d", "run", "--out", str(folder)]) == 4
    assert "--allow-export" in capsys.readouterr().err
    assert not folder.exists()


def test_roll_requires_two_angles(tmp_path):
    for angles in (None, (132, 79, -15)):
        with pytest.raises(ValueError, match="--roll"):
            render3d.render("run", out=tmp_path / "new", allow_export=True, angles=angles, roll=-15)


def test_native_studio_display_and_roll(tmp_path, monkeypatch, capsys):
    """Exercise the command and Python API with a simulated Studio response on a CPU host."""
    pytest.importorskip("os_optics.viewer")
    from os_optics_kit.render3d import client, finish

    demo = tmp_path / "demo"
    create_example(demo)
    run = demo / "run"
    requests = []

    def respond(renderer, output, request):
        requests.append(request)
        frame = output / "frame"
        frame.mkdir()
        (frame / "rgb.png").write_bytes(b"native display")
        optix = request.get("denoise") is True
        data = dict(camera=request["camera"], size=request["size"], outputs=["rgb"],
                    objects=[{"id": obj["id"]} for obj in request["scene"]["objects"]],
                    geometry_id="test", settings={"preset": request["preset"]}, fallback=None,
                    backend="cuda-studio" if optix else "cpu-studio",
                    studio_plan={"denoiser": "optix", "denoised_tiles": 2} if optix else {})
        (frame / "frame.json").write_text(json.dumps(data), encoding="utf-8")
        return data

    monkeypatch.setattr(client, "invoke", respond)
    monkeypatch.setattr(finish, "product", lambda *_: pytest.fail("smoothed the native image"))
    out = tmp_path / "gpu"
    assert cli.main(["render3d", str(run), "--out", str(out), "--allow-export", "--style", "product",
                     "--device", "cuda", "--denoise", "optix", "--preset", "product",
                     "--angles", "132", "79", "--roll", "-15", "--perspective"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["denoise"] == "optix" and summary["preset"] == "product"
    assert summary["image"] == str(out / "frame" / "rgb.png")
    assert len(requests) == 1 and requests[0]["denoise"] is True and requests[0]["device"] == "cuda"
    manifest = read_object(out / "render.json")
    assert manifest["studio_plan"] == {"denoiser": "optix", "denoised_tiles": 2}
    assert manifest["denoise"] == "optix" and manifest["image"] == "frame/rgb.png"

    for name, angles, roll in (("cpu", (132, 79), -15), ("tuple", (132, 79, -15), None)):
        result = render3d.render(run, out=tmp_path / name, allow_export=True, style="product",
                                 angles=angles, roll=roll, perspective=True, preset="science", denoise="none")
        assert result["image"] == "frame/rgb.png" and result["denoise"] == "none"
        assert result["preset"] == "science" and "denoise" not in requests[-1]
        assert result["camera"] == manifest["camera"]
        assert requests[-1]["scene"] == requests[0]["scene"]


@pytest.mark.parametrize("change", [
    {"backend": "cpu-studio"}, {"fallback": "CUDA unavailable"}, {"studio_plan": {}},
    {"studio_plan": None}, {"settings": None}, {"settings": {"preset": "science"}},
])
def test_reject_unconfirmed_optix(change):
    pytest.importorskip("numpy")
    from os_optics_kit.render3d import finish

    frame = dict(settings={"preset": "product"}, backend="cuda-studio", fallback=None,
                 studio_plan={"denoiser": "optix"})
    with pytest.raises(ValueError, match="did not confirm"):
        finish.verify({**frame, **change}, "product", "optix")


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
