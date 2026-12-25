"""Real viewer regressions, using the catalog-free ideal-lens-focus case.

Install the verified ``os-optics`` of ``baseline.json``, ``os-optics-kit[render]`` and pytest, with Chrome/Chromium
installed, then run ``python -m pytest tests/test_render_browser.py``. Missing optional
dependencies skip these checks; when available, all output stays in pytest's temporary directory.
"""

import contextlib
import io
import json
import math
from pathlib import Path

import pytest

from os_optics_kit import render_views as render

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def viewer_run(tmp_path_factory):
    pytest.importorskip("os_optics")
    pytest.importorskip("playwright.sync_api")
    pytest.importorskip("PIL.Image")
    browser = render.find_browser(None)
    if not browser:
        pytest.skip("Chrome/Chromium is not installed")
    from os_optics.local import load_project, run_optical_project

    run = tmp_path_factory.mktemp("render-run") / "run"
    run_optical_project(load_project(ROOT / "cases" / "ideal-lens-focus" / "project.json"), output_dir=run)
    return run, browser


def invoke(viewer_run, out, *options):
    run, browser = viewer_run
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = render.main([str(run), "--out", str(out), "--browser", browser,
                            "--size", "640x480", *options])
    assert stderr.getvalue() == "", stderr.getvalue()
    manifest = json.loads(stdout.getvalue())
    assert manifest == json.loads((out / "shots.json").read_text(encoding="utf-8"))
    return code, manifest


def observe(browser_path, page_paths, color_scheme=None):
    """Read the actual camera matrix and visible DOM after the viewer has rendered (``color_scheme``: the browser's
    preferred colour scheme, "light" or "dark"; None leaves Chrome's default)."""
    from playwright.sync_api import sync_playwright

    observations = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        for path in page_paths:
            page = browser.new_page(viewport={"width": 640, "height": 480},
                                    **({"color_scheme": color_scheme} if color_scheme else {}))
            page.goto(path.resolve().as_uri())
            page.wait_for_function("window.__osOpticsShotState?.status === 'ready'", timeout=20000)
            observations.append(page.evaluate("""() => {
                const v = window.__opensciViewer;
                const visibleLabels = [...document.querySelectorAll('#labels .label')].filter(el => {
                    const rect = el.getBoundingClientRect();
                    return getComputedStyle(el).display !== 'none' && rect.width > 0 && rect.height > 0
                        && rect.right > 0 && rect.bottom > 0 && rect.left < innerWidth && rect.top < innerHeight;
                }).map(el => el.textContent);
                return {
                    matrix: v.camera.matrixWorld.elements.slice(),
                    direction: v.camera.position.clone().sub(v.controls.target).normalize().toArray(),
                    position: v.camera.position.toArray(), target: v.controls.target.toArray(),
                    labels: visibleLabels, labelMode: v.labelMode,
                    backgroundTexture: !!v.scene.background?.isTexture,
                    // an engine page with light and dark looks: whether the scene is drawn in the document's own
                    // (null: the page has the document's look only)
                    documentLook: v.documentLook ? v.look === v.documentLook : null,
                    state: window.__osOpticsShotState
                };
            }"""))
            page.close()
        browser.close()
    return observations


def document_backdrop(run):
    """The studio backdrop a saved figure of ``run`` shows: its view document's own (top and bottom, 8-bit sRGB) -- a
    vertical gradient for the Optical Simulation View (dark), flat for an assembly -- whatever the theme of the browser."""
    from os_optics.viewer import load_view, view_document

    backdrop = view_document(load_view(run))["shading"]["backdrop"]
    return tuple(tuple(round(255 * c) for c in backdrop[end]) for end in ("top", "bottom"))


def backdrop_row(top, bottom, y, height):
    """The backdrop colour of image row ``y``: the engine's 256-row gradient texture stretched over the view."""
    k = min(1.0, max(0.0, ((1 - (y + 0.5) / height) * 256 - 0.5) / 255))
    return tuple(b + (t - b) * k for t, b in zip(top, bottom))


def drawn_pixels(rgba):
    """Pixels the scene drew over the background: off from the colour at the left edge of their row (the framing keeps
    the optics clear of the edges) by more than 24 levels in a channel, well above gradient and anti-aliasing steps."""
    width, height = rgba.size
    px = rgba.load()
    return sum(1 for y in range(height) for x in range(width)
               if max(abs(a - b) for a, b in zip(px[x, y], px[0, y])) > 24)


@pytest.mark.parametrize("background", ["transparent", "#ff00ff", "studio"])
def test_background_pixels_and_default_hidden_labels(viewer_run, tmp_path, background):
    from PIL import Image

    code, manifest = invoke(viewer_run, tmp_path, "--camera", "55,22", "--background", background)
    assert (code, manifest["status"], manifest["failed"]) == (0, "OK", 0), manifest
    shot = manifest["shots"][0]
    assert shot["status"] == "captured"
    with Image.open(tmp_path / shot["png"]) as image:
        assert image.size == (640, 480)
        rgba = image.convert("RGBA")
        width, height = rgba.size
        corner = rgba.getpixel((0, 0))
        if background == "transparent":
            assert image.mode == "RGBA"
            assert corner[3] == 0
            low, high = rgba.getchannel("A").getextrema()
            assert low == 0 and high > 0  # the lens itself is translucent
        elif background == "#ff00ff":
            assert corner == (255, 0, 255, 255)
            assert rgba.getpixel((639, 479)) == corner
        else:
            # the document's own backdrop, edge to edge: its colours at the top and the bottom (the Optical Simulation
            # View's dark gradient here), never the light or dark stage of the capturing browser's theme
            top, bottom = document_backdrop(viewer_run[0])
            assert top != bottom, (top, bottom)   # this case's backdrop is a gradient: a flat one would not be it
            for x in (0, width - 1):
                for y in (0, height // 4, height // 2, 3 * height // 4, height - 1):
                    want, got = backdrop_row(top, bottom, y, height), rgba.getpixel((x, y))
                    assert got[3] == 255 and all(abs(g - w) <= 2 for g, w in zip(got, want)), (x, y, got, want)
        # the optics are drawn over it (the lens and its beams, not an empty backdrop)
        assert drawn_pixels(rgba) > 0.02 * width * height
    # the saved page, opened under either colour scheme, keeps the document's look
    for scheme in ("light", "dark"):
        actual = observe(viewer_run[1], [tmp_path / shot["html"]], scheme)[0]
        assert actual["backgroundTexture"] == (background == "studio")
        assert actual["documentLook"] in (True, None), (scheme, actual["documentLook"])
        assert actual["labelMode"] == "off"
        assert actual["labels"] == []


def test_applied_camera_angles_roll_and_visible_labels(viewer_run, tmp_path):
    from PIL import Image, ImageChops

    code, manifest = invoke(viewer_run, tmp_path, "--camera", "0,0", "--camera", "55,22",
                            "--camera", "55,22,45", "--labels")
    assert (code, manifest["status"]) == (0, "OK"), manifest
    shots = manifest["shots"]
    actual = observe(viewer_run[1], [tmp_path / shot["html"] for shot in shots])
    for shot, state in zip(shots, actual):
        camera = shot["applied_camera"]
        assert camera is not None
        assert camera["matrix_world"] == pytest.approx(state["matrix"], abs=1e-8)
        assert camera["direction"] == pytest.approx(state["direction"], abs=1e-8)
        assert camera["up"] == pytest.approx(state["matrix"][4:7], abs=1e-8)
        assert camera["position"] == pytest.approx(state["position"], abs=1e-8)
        assert camera["target"] == pytest.approx(state["target"], abs=1e-8)
        measured_angle = math.degrees(math.acos(max(-1, min(1, state["direction"][0]))))
        assert measured_angle == pytest.approx(shot["azimuth_deg"], abs=1e-6)
        assert state["labelMode"] == "key"
        assert "LENS" in state["labels"]
    assert actual[0]["matrix"][4:7] == pytest.approx([0, 0, 1], abs=1e-8)
    before, after = actual[1]["matrix"][4:7], actual[2]["matrix"][4:7]
    direction = actual[1]["direction"]
    roll = math.degrees(math.atan2(render.dot(direction, render.cross(before, after)), render.dot(before, after)))
    assert roll == pytest.approx(45, abs=1e-6)
    assert actual[2]["direction"] == pytest.approx(direction, abs=1e-8)
    with Image.open(tmp_path / shots[1]["png"]) as first, Image.open(tmp_path / shots[2]["png"]) as second:
        assert ImageChops.difference(first.convert("RGB"), second.convert("RGB")).getbbox() is not None


@pytest.mark.parametrize("broken", ["missing", "throws", "timeout"])
def test_failed_camera_never_reports_a_captured_pose(viewer_run, tmp_path, monkeypatch, broken):
    from os_optics.viewer import page as viewer_page

    original = viewer_page.standalone_html

    def broken_page(document):
        html = original(document)
        if broken == "missing":
            return html.replace(b"__opensciViewer", b"__hiddenViewer")
        return html.replace(b"window.__opensciViewer = viewer;",
                            b"viewer.frame = function () { throw new Error('camera application failed'); };"
                            b"window.__opensciViewer = viewer;")

    if broken == "timeout":
        # The engine page opens, but no camera application result arrives.
        monkeypatch.setattr(render, "inject", lambda html, config, background: html)
    else:
        monkeypatch.setattr(viewer_page, "standalone_html", broken_page)
    code, manifest = invoke(viewer_run, tmp_path, "--camera", "55,22", "--timeout-s", "2")
    assert (code, manifest["status"], manifest["failed"]) == (1, "FAIL", 1), manifest
    shot = manifest["shots"][0]
    assert shot["status"] == "failed"
    assert shot["png"] is None
    assert shot["applied_camera"] is None
    assert shot["error"]["code"] == {"missing": "PAGE_UNEXPECTED", "throws": "CAMERA_APPLY_FAILED",
                                      "timeout": "CAPTURE_TIMEOUT"}[broken]
    if broken == "timeout":
        assert "camera readiness" in shot["error"]["message"]
    assert not list(tmp_path.glob("*.png"))


def test_label_text_has_the_requested_height(viewer_run, tmp_path):
    from playwright.sync_api import sync_playwright

    code, manifest = invoke(viewer_run, tmp_path, "--camera", "55,22", "--labels", "--label-px", "30")
    assert code == 0, manifest
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=viewer_run[1], headless=True)
        page = browser.new_page(viewport={"width": 640, "height": 480})
        page.goto((tmp_path / "shot1.html").resolve().as_uri())
        page.wait_for_function("window.__osOpticsShotState?.status === 'ready'", timeout=20000)
        assert page.evaluate("getComputedStyle(document.querySelector('#labels .label')).fontSize") == "30px"
        browser.close()


def test_a_barrel_is_cut_open_in_each_view_and_left_whole_in_the_next(tmp_path):
    """The lenses inside are drawn, and the cut follows the camera."""
    pytest.importorskip("os_optics")
    pytest.importorskip("playwright.sync_api")
    image = pytest.importorskip("PIL.Image")
    if not render.find_browser(None):
        pytest.skip("Chrome/Chromium is not installed")
    from os_optics.local import run_optical_project
    from tests import test_barrel as tb

    document, _ = tb.house(tb.two_lenses(tb.field("AXIS", 0)))
    run = tmp_path / "run"
    run_optical_project(document, output_dir=run)
    view = render.ViewScene(run)
    shots = [{"name": name, "azimuth_deg": azimuth, "elevation_deg": 10} for name, azimuth in (("a", 70), ("b", 110))]
    drawn = {}
    for name, options in (("whole", {}), ("cut", {"cut": ["BARREL"]}), ("without", {"hide": ["BARREL"]})):
        records = render.render_shots(run, shots, tmp_path / name, size="320x240", background="#ff00ff", beams=False,
                                      box=view.box("scene"), focus="scene", up_axis=(0, 1, 0), view=view, **options)
        assert [r["status"] for r in records] == ["captured"] * 2, records
        for shot in shots:
            with image.open(tmp_path / name / f"{shot['name']}.png") as picture:
                drawn[name, shot["name"]] = picture.convert("RGB").tobytes()

    def differ(first, second, shot):
        a, b = drawn[first, shot], drawn[second, shot]
        return sum(a[i:i + 3] != b[i:i + 3] for i in range(0, len(a), 3)) / (320 * 240)

    for shot in ("a", "b"):
        assert differ("whole", "cut", shot) > .02     # it is open
        assert differ("without", "cut", shot) > .02   # and still there
