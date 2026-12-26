"""Render command file handling and JSON protocol, without an engine or browser."""

from __future__ import annotations

import json
import sys
from types import ModuleType, SimpleNamespace

import pytest

from os_optics_kit import render_views as render


@pytest.fixture
def viewer(monkeypatch):
    """A small scene at the engine boundary; capture behaviour has separate browser tests."""
    engine = ModuleType("os_optics")
    viewer = ModuleType("os_optics.viewer")
    page = ModuleType("os_optics.viewer.page")
    mesh = SimpleNamespace(positions=[(0, -2, -2), (1, 2, 2)])
    scene = SimpleNamespace(parts=[SimpleNamespace(part_id="LENS", part_class="LENS", meshes=[mesh])])
    viewer.load_view = lambda _path: scene
    viewer.view_document = lambda _scene: {"main_axis": [1, 0, 0]}
    page.standalone_html = lambda _document: b"<html><body><div id='stage'></div></body></html>"
    engine.viewer = viewer
    viewer.page = page
    for module in (engine, viewer, page):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(render, "playwright_api", lambda: None, raising=False)
    return scene


def invoke(out, *args, html_only=True):
    argv = ["RUN", "--out", str(out), "--camera", "55,22", *args]
    if html_only:
        argv.append("--html-only")
    return render.main(argv)


def refusal(capsys, code):
    streams = capsys.readouterr()
    assert streams.out == ""
    assert len(streams.err.splitlines()) == 1
    result = json.loads(streams.err)
    assert result["error"]["code"] == code
    return result


def test_only_the_render_command_suggests_its_own_option_without_playwright(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright", None)
    with pytest.raises(render.RenderError) as caught:  # what present build reports
        render.playwright_api()
    assert caught.value.code == "CAPTURE_NOT_INSTALLED" and "--html-only" not in str(caught.value)


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_where_pip_may_not_download_the_advice_says_how_to_install_from_a_folder(monkeypatch, value):
    """kit#197 item 7: an offline installation (PIP_NO_INDEX, as the OS Optics bundle sets) cannot pip install the
    render extra; the message says how to install Playwright from a folder of wheels instead."""
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setenv("PIP_NO_INDEX", value)
    with pytest.raises(render.RenderError) as caught:
        render.playwright_api()
    message = str(caught.value)
    assert "PIP_NO_INDEX" in message and 'pip install "os-optics-kit[render]"' not in message
    assert f'pip download "{render.PLAYWRIGHT_REQUIREMENT}" -d FOLDER' in message
    assert f'pip install --no-index --find-links FOLDER "{render.PLAYWRIGHT_REQUIREMENT}"' in message
    for off in ("", "0", "false", "no", "off"):
        monkeypatch.setenv("PIP_NO_INDEX", off)
        assert render.capture_install_hint() == 'python -m pip install "os-optics-kit[render]"'


def test_the_render_extra_requirement_is_the_one_the_advice_names():
    import tomllib

    from tests.workflow_fixtures import ROOT

    extras = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]
    assert extras["render"] == [render.PLAYWRIGHT_REQUIREMENT]


def test_a_per_user_browser_is_found_on_windows(monkeypatch, tmp_path):
    """kit#197 item 7: Chrome installed for one user (under %LOCALAPPDATA%), else a per-user Edge."""
    monkeypatch.setattr(render.sys, "platform", "win32")
    monkeypatch.setattr(render, "CHROME_CANDIDATES", ())
    monkeypatch.setattr(render.shutil, "which", lambda _name: None)
    for name in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        monkeypatch.setenv(name, str(tmp_path / "none"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert render.find_browser(None) is None
    edge = tmp_path.joinpath("local", *render.WINDOWS_EDGE)
    edge.parent.mkdir(parents=True)
    edge.write_bytes(b"")
    assert render.find_browser(None) == str(edge)
    chrome = tmp_path.joinpath("local", *render.WINDOWS_CHROME)
    chrome.parent.mkdir(parents=True)
    chrome.write_bytes(b"")
    assert render.find_browser(None) == str(chrome)


def test_a_browser_that_stops_is_reported_with_its_reason_not_its_log():
    log = ["Browser.new_page: Target page, context or browser has been closed", "Browser logs:", "",
           "<launching> /opt/chrome " + "--disable-something " * 100, "<launched> pid=7",
           "[pid=7][err] [7:9:1225/1:ERROR:dbus/bus.cc:405] Failed to connect to the bus: Unknown address type",
           "[pid=7][err] /opt/chrome: error while loading shared libraries: libnss3.so: cannot open shared object file",
           *(f"[pid=7][err] #{n} 0x5dcb8ed1341a (/opt/chrome+0x5a21419)" for n in range(50)),
           "[pid=7][err]   r8: 0000000000000016  r9: 0000ffffffffffff r10: 00005dcb9ca35688",
           "[pid=7][err] [end of stack trace]"]
    assert render.browser_failure(RuntimeError("\n".join(log))) == (
        "Browser.new_page: Target page, context or browser has been closed | "
        "/opt/chrome: error while loading shared libraries: libnss3.so: cannot open shared object file")
    assert render.browser_failure(RuntimeError("Page.goto: net::ERR_FAILED")) == "Page.goto: net::ERR_FAILED"


def test_the_render_command_offers_html_only_without_playwright(viewer, monkeypatch, tmp_path, capsys):
    def missing():
        raise render.RenderError("CAPTURE_NOT_INSTALLED", "install PNG capture")

    monkeypatch.setattr(render, "playwright_api", missing)
    monkeypatch.setattr(render, "find_browser", lambda *_args: "chromium")
    assert invoke(tmp_path / "shots", html_only=False) == 4
    assert refusal(capsys, "CAPTURE_NOT_INSTALLED")["error"]["message"].endswith("or use --html-only")


@pytest.mark.parametrize("name", ["", "../outside", r"..\outside", "bad/name", "CON"])
def test_invalid_name_cannot_escape_output(viewer, tmp_path, capsys, name):
    out = tmp_path / "shots"
    assert invoke(out, "--name", name) == 4
    error = json.loads(capsys.readouterr().err)
    assert error["error"]["code"] in {"NAME_INVALID", "SHOTS_INVALID"}
    assert not list(tmp_path.rglob("*.html"))
    assert not (out / "shots.json").exists()


@pytest.mark.parametrize("filename", ["shot1.html", "shot1.png", "shots.json"])
def test_any_collision_refuses_entire_request(viewer, monkeypatch, tmp_path, capsys, filename):
    out = tmp_path / "shots"
    out.mkdir()
    existing = out / filename
    existing.write_text("USER CONTENT", encoding="utf-8")
    monkeypatch.setattr(render, "find_browser", lambda _explicit: sys.executable)
    assert invoke(out, html_only=filename != "shot1.png") == 4
    refusal(capsys, "OUTPUT_EXISTS")
    assert existing.read_text(encoding="utf-8") == "USER CONTENT"
    assert list(out.iterdir()) == [existing]


def test_repeat_requires_overwrite_and_keeps_unrelated_files(viewer, tmp_path, capsys):
    out = tmp_path / "shots"
    assert invoke(out, "--name", "Lens-1_close") == 0
    streams = capsys.readouterr()
    assert streams.err == ""
    assert len(streams.out.splitlines()) == 1
    manifest = json.loads(streams.out)
    assert manifest["status"] == "OK"
    shot = manifest["shots"][0]
    assert shot["status"] == "html_only"
    assert shot["png"] is None and shot["applied_camera"] is None
    assert sorted(path.name for path in out.iterdir()) == ["Lens-1_close.html", "shots.json"]
    assert json.loads((out / "shots.json").read_text(encoding="utf-8")) == manifest

    html = out / "Lens-1_close.html"
    html.write_text("USER CONTENT", encoding="utf-8")
    unrelated = out / "notes.txt"
    unrelated.write_text("KEEP", encoding="utf-8")
    assert invoke(out, "--name", "Lens-1_close") == 4
    refusal(capsys, "OUTPUT_EXISTS")
    assert html.read_text(encoding="utf-8") == "USER CONTENT"
    assert invoke(out, "--name", "Lens-1_close", "--overwrite") == 0
    assert "os-optics-kit-render-camera" in html.read_text(encoding="utf-8")
    assert unrelated.read_text(encoding="utf-8") == "KEEP"


def test_invalid_later_pose_does_not_overwrite_earlier_shot(viewer, tmp_path, capsys):
    out = tmp_path / "shots"
    out.mkdir()
    html = out / "shot1.html"
    html.write_text("USER CONTENT", encoding="utf-8")
    assert invoke(out, "--camera", "0,22", "--overwrite") == 4
    refusal(capsys, "CAMERA_INVALID")
    assert html.read_text(encoding="utf-8") == "USER CONTENT"
    assert list(out.iterdir()) == [html]


def test_overwrite_replaces_all_intended_outputs(viewer, monkeypatch, tmp_path, capsys):
    def capture(_browser, _html, png, *_args):
        png.write_bytes(b"new capture")
        return {"direction": [1, 0, 0], "up": [0, 0, 1]}

    monkeypatch.setattr(render, "find_browser", lambda _explicit: sys.executable)
    monkeypatch.setattr(render, "capture", capture)
    out = tmp_path / "shots"
    out.mkdir()
    for name in ("shot1.html", "shot1.png", "shots.json"):
        (out / name).write_text("USER CONTENT", encoding="utf-8")
    assert invoke(out, "--overwrite", html_only=False) == 0
    streams = capsys.readouterr()
    assert streams.err == ""
    manifest = json.loads(streams.out)
    assert manifest["shots"][0]["status"] == "captured"
    assert (out / "shot1.png").read_bytes() == b"new capture"
    assert "os-optics-kit-render-camera" in (out / "shot1.html").read_text(encoding="utf-8")
    assert json.loads((out / "shots.json").read_text(encoding="utf-8")) == manifest


def test_batch_names_are_validated_before_writing(viewer, tmp_path, capsys):
    specs = tmp_path / "poses.json"
    specs.write_text(json.dumps([
        {"name": "closeup", "azimuth_deg": 55},
        {"name": "CLOSEUP", "azimuth_deg": 86},
    ]), encoding="utf-8")
    out = tmp_path / "shots"
    assert render.main(["RUN", "--out", str(out), "--shots", str(specs), "--html-only"]) == 4
    refusal(capsys, "SHOTS_INVALID")
    assert not list(out.glob("*"))


def test_overwrite_cannot_replace_input_shot_spec(viewer, tmp_path, capsys):
    out = tmp_path / "shots"
    out.mkdir()
    specs = out / "shots.json"
    original = json.dumps([{"name": "closeup", "azimuth_deg": 55, "elevation_deg": 22}])
    specs.write_text(original, encoding="utf-8")
    assert render.main(["RUN", "--out", str(out), "--shots", str(specs),
                        "--html-only", "--overwrite"]) == 4
    refusal(capsys, "OUTPUT_INVALID")
    assert specs.read_text(encoding="utf-8") == original
    assert list(out.iterdir()) == [specs]


def test_output_symlink_cannot_write_outside_even_with_overwrite(viewer, tmp_path, capsys):
    outside = tmp_path / "outside.html"
    outside.write_text("USER CONTENT", encoding="utf-8")
    out = tmp_path / "shots"
    out.mkdir()
    try:
        (out / "shot1.html").symlink_to(outside)
    except OSError:
        pytest.skip("creating symlinks requires permission on this machine")
    assert invoke(out, "--overwrite") == 4
    streams = capsys.readouterr()
    assert streams.out == ""
    assert json.loads(streams.err)["error"]["code"] in {"OUTPUT_INVALID", "OUTPUT_OUTSIDE"}
    assert outside.read_text(encoding="utf-8") == "USER CONTENT"
    assert not (out / "shots.json").exists()


@pytest.mark.parametrize("args, exit_code, error_code", [
    (["--focus", "element:MISSING"], 2, "FOCUS_UNKNOWN"),
    (["--axis", "0,0,0"], 2, "CAMERA_UNDEFINED"),
    (["--size", "1x1"], 4, "SIZE_INVALID"),
    (["--background", "magenta"], 4, "BACKGROUND_INVALID"),
    (["--camera", "NaN,0"], 4, "CAMERA_INVALID"),
])
def test_error_codes_are_compact_json_on_stderr(viewer, tmp_path, capsys, args, exit_code, error_code):
    out = tmp_path / "shots"
    assert invoke(out, *args) == exit_code
    refusal(capsys, error_code)
    assert not list(out.glob("*"))


def test_empty_geometry_is_unresolved_framing(viewer, tmp_path, capsys):
    viewer.parts.clear()
    assert invoke(tmp_path / "shots") == 2
    refusal(capsys, "FRAMING_EMPTY")


def test_missing_shot_file_is_json_not_traceback(viewer, tmp_path, capsys):
    assert invoke(tmp_path / "shots", "--shots", str(tmp_path / "missing.json")) == 4
    streams = capsys.readouterr()
    assert streams.out == ""
    assert json.loads(streams.err)["error"]["message"]


def test_explicit_missing_browser_does_not_fall_back(viewer, tmp_path, capsys):
    assert invoke(tmp_path / "shots", "--browser", str(tmp_path / "missing-chrome"), html_only=False) == 4
    refusal(capsys, "BROWSER_NOT_FOUND")
    assert not list((tmp_path / "shots").glob("*"))


def test_capture_failure_cannot_claim_applied_camera(viewer, monkeypatch, tmp_path, capsys):
    def failed_capture(*_args, **_kwargs):
        raise render.RenderError("PAGE_UNEXPECTED", "the viewer camera hook is unavailable")

    monkeypatch.setattr(render, "find_browser", lambda _explicit: sys.executable)
    monkeypatch.setattr(render, "capture", failed_capture)
    out = tmp_path / "shots"
    assert invoke(out, html_only=False) == 1
    streams = capsys.readouterr()
    assert streams.err == ""
    assert len(streams.out.splitlines()) == 1
    manifest = json.loads(streams.out)
    assert manifest["status"] == "FAIL" and manifest["failed"] == 1
    shot = manifest["shots"][0]
    assert shot["status"] == "failed"
    assert shot["png"] is None and shot["applied_camera"] is None
    assert shot["error"]["code"] == "PAGE_UNEXPECTED"
    assert not (out / "shot1.png").exists()


def request(page):
    """The camera request in a written page."""
    return json.JSONDecoder().raw_decode(page[page.index("var SHOT = ") + len("var SHOT = "):])[0]


@pytest.mark.parametrize(("focus", "low", "hidden"), [("optics", -2, {"HOUSING", "DUMP"}), ("scene", -50, set())])
def test_a_prism_is_an_optic_and_its_mount_is_not(viewer, tmp_path, focus, low, hidden):
    """The engine gives prisms, gratings, modulators, imported mechanics and beam dumps one class."""
    def part(part_id, material, corners, part_class="OTHER_OPTICAL"):
        return SimpleNamespace(part_id=part_id, part_class=part_class,
                               meshes=[SimpleNamespace(material=material, positions=corners)])

    viewer.parts += [part("PRISM", "optic_glass", [(20, 0, -2), (40, 30, 2)]),
                     part("GRATING", "grating_face", [(60, 0, -2), (61, 30, 2)]),
                     part("HOUSING", "stop_plate", [(-50, -50, -50), (90, 90, 90)]),
                     part("DUMP", "element_marker", [(200, 0, 0), (201, 1, 1)])]
    out = tmp_path / "shots"
    assert invoke(out, "--focus", focus) == 0
    shot = json.loads((out / "shots.json").read_text(encoding="utf-8"))
    shot = shot["shots"][0]
    assert shot["box_min"][2] == low
    if focus == "optics":
        assert shot["box_max"] == [61, 30, 2]
    page = next(out.glob("*.html")).read_text(encoding="utf-8")
    config = request(page)
    assert set(config["hide_parts"]) == hidden and "OTHER_OPTICAL" not in config["hide_classes"]


def test_a_barrel_is_left_out_of_the_picture_and_of_its_framing(viewer, tmp_path):
    barrel = SimpleNamespace(material="metal", positions=[(-30, -9, -9), (30, 9, 9)])
    viewer.parts.append(SimpleNamespace(part_id="BARREL", part_class="LENS", meshes=[barrel]))
    out = tmp_path / "shots"
    assert invoke(out, "--hide", "BARREL") == 0
    manifest = json.loads((out / "shots.json").read_text(encoding="utf-8"))
    assert manifest["hidden"] == ["BARREL"]
    assert (manifest["shots"][0]["box_min"], manifest["shots"][0]["box_max"]) == ([0, -2, -2], [1, 2, 2])
    assert request((out / "shot1.html").read_text(encoding="utf-8"))["hide_parts"] == ["BARREL"]


@pytest.mark.parametrize("option", ["--hide", "--cut"])
def test_an_unknown_part_is_answered_with_the_parts_there_are(viewer, tmp_path, capsys, option):
    out = tmp_path / "shots"
    assert invoke(out, option, "BARREL") == 2
    assert refusal(capsys, "PART_UNKNOWN")["error"]["available"] == ["LENS"]
    assert not list(tmp_path.glob("**/*.png"))


@pytest.mark.parametrize(("options", "px"), [
    (["--size", "1920x1080"], 24), (["--size", "640x480"], 11), (["--size", "640x480", "--label-px", "18"], 18)])
def test_labels_grow_with_the_picture(viewer, tmp_path, options, px):
    out = tmp_path / "shots"
    assert invoke(out, "--labels", *options) == 0
    assert request((out / "shot1.html").read_text(encoding="utf-8"))["label_px"] == px
