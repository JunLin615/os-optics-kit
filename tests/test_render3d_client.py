"""OS Render protocol and process boundary, independent of Engine and Studio."""

import json
import sys

import pytest

from os_optics_kit.render3d import client


def _request(**kwargs):
    options = dict(style="engineering", device="cpu", clip=None, memory_mb=4096, spp=16,
                   size=(1920, 1080), exposure=-0.5)
    options.update(kwargs)
    camera = dict(eye=[3, 4, 5], target=[0, 0, 0], up=[0, 0, 1], span=7, perspective=True)
    return client.frame_request([{"id": "a", "sphere": 1}], camera, **options)


def test_appearance_separate_from_geometry_evidence():
    request = _request(style="section", clip=[1, 0, 0, 2], device="auto")
    assert request["storage"] == "npy"
    assert request["clip"] == [1, 0, 0, 2] and not request.get("cap")
    assert {"rgb", "object", "triangle", "weights", "depth", "hits"} <= set(request["outputs"])
    assert "studio_rig" not in request
    studio = _request(style="product", size=(3840, 2160), device="cuda", vram_mb=3000)
    assert studio["max_pixels"] == 3840 * 2160
    assert studio["camera"] == {**studio["studio_rig"], "perspective": True}
    assert studio["mode"] == "studio" and studio["outputs"] == ["rgb"]
    assert studio["device"] == "cuda" and studio["vram_mb"] == 3000
    assert studio["preset"] == "precision" and "denoise" not in studio
    assert not {"preset", "denoise"}.intersection(request)


@pytest.mark.parametrize("options", [
    dict(style="product", clip=[0, 0, 1, 0]), dict(style="section"), dict(size=(3840, 2160)),
    dict(size=(0, 480)), dict(style="product", size=(4096, 4097)), dict(device="cuda"), dict(spp=0),
    dict(preset="product"), dict(style="section", clip=[1, 0, 0, 0], denoise="kit"),
    dict(style="product", denoise="optix", device="auto"), dict(style="product", denoise="optix", device="cpu"),
    dict(style="product", denoise=True), dict(style="product", preset="unknown"),
])
def test_incompatible_requests(options):
    with pytest.raises(ValueError):
        _request(**options)


def test_executable_resolution(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="OS Render unavailable"):
        client.invoke(tmp_path / "missing", tmp_path, {"op": "render"})
    monkeypatch.setattr(client.shutil, "which", lambda p: p)
    folder = tmp_path / "R&D 工具"
    for exe in ("os-render.cmd", "python.exe"):
        assert client._command(folder / exe) == [
            str(folder / "python.exe"), "-I", "-B", "-X", "utf8", "-m", "os_render",
        ]
    assert client._command(folder / "os-render.exe") == [str(folder / "os-render.exe")]
    with pytest.raises(ValueError, match="batch"):
        client._command(folder / "launcher.bat")


def test_one_shot_local_process(tmp_path, monkeypatch):
    output = tmp_path / "R&D 工具"
    output.mkdir()
    script = tmp_path / "real process.py"
    script.write_text("""
import json, sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
if request["op"] == "pick":
    print(json.dumps({"status": "ambiguous", "id": request["id"]}))
else:
    print(json.dumps({"status": "error", "code": "MISSING_COMPONENT", "message": "no Studio"}))
    sys.exit(2)
""", encoding="utf-8")
    monkeypatch.setattr(client, "_command", lambda path: [sys.executable, "-I", str(script)])
    for i, name in enumerate(("request-pick.json", "request-pick-1.json")):
        request = {"op": "pick", "id": f"面 & {i}"}
        assert client.invoke("renderer", output, request) == {"status": "ambiguous", "id": request["id"]}
        assert json.loads((output / name).read_text(encoding="utf-8")) == request
    with pytest.raises(ValueError, match="MISSING_COMPONENT.*no Studio"):
        client.invoke("renderer", output, _request(style="product"))
    monkeypatch.setattr(client, "_REPLY_BYTES", 10)
    with pytest.raises(ValueError, match="size limit"):
        client.invoke("renderer", output, request)


def test_bad_json_and_bounds(tmp_path, monkeypatch):
    monkeypatch.setattr(client, "_run", lambda *_: (b'{"bad":NaN}', 0))
    with pytest.raises(ValueError, match="Invalid OS Render reply"):
        client.invoke(sys.executable, tmp_path, {"op": "render"})
    with pytest.raises(ValueError, match="operation"):
        client.invoke(sys.executable, tmp_path, {"op": "../../ignored"})
    monkeypatch.setattr(client, "_REQUEST_BYTES", 5)
    with pytest.raises(ValueError, match="request too large"):
        client.invoke(sys.executable, tmp_path, {"op": "render"})
