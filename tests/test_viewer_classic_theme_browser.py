"""Real-browser checks of the classic (audit) page's Light and Dark themes around its engine frames (Playwright +
Chromium, rendered pixels).

The classic page shows the engine's 3D Optical Simulation View in two engine frames (``/engine-view/<snapshot_id>/``).
Kit themes them through the Kit -> engine frame contract: ``engine-theme.js`` puts the page's resolved theme on the
frame's ``<html data-os-optics-theme>`` before its first paint, the page keeps it in step in place on every change,
and ``engine-theme.css`` themes the engine's own panels for an engine that does not theme itself. An engine that does
declares ``window.__opensciViewer.themeSupport === 1`` and marks ``<html data-os-optics-theme-applied>``; its 3D scene
then follows the theme too. With one that does not (os-optics 0.17), the scene keeps its document backdrop.

What is measured is what the reader sees: the screenshot pixels of the engine's toolbar, legend and footer and of
the 3D scene, with a real lens system (achromatic doublet, F/d/C) and a real beam case (532 nm beamsplitter), in
English and Chinese, at several window sizes and device scale factors. A device scale factor is Chromium's scale
simulation, not a test on a native high-density display.

Screenshots go to $OS_OPTICS_KIT_SCREENSHOT_DIR when set (else the test's own directory). Missing optional dependencies
(Engine, Playwright, Chromium, NumPy, Pillow) skip these checks locally and fail them under
``OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1``: CI runs this file in the browser job with that set (scripts/ci_plan.py
BROWSER_TESTS), never in an Engine test group where it would only skip.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path

import pytest

from os_optics_kit.viewer import LocalViewerServer, ViewerSession, resolve_target
from tests.test_viewer_browser import (
    REQUIRE_BROWSER,
    _LOOPBACK_PARENTS,
    _challenge,
    _live_browser_path,
    _live_project,
    _live_run,
    _live_server,
    _nonce,
    _viewer_frame,
    _workbench_pages,
)

ROOT = Path(__file__).resolve().parents[1]
#: a lens system (an achromatic doublet imaging at F, d and C) and a beam case (532 nm through a beamsplitter)
CASES = {"lens": ROOT / "cases" / "achromatic-imaging" / "project.json",
         "beam": ROOT / "cases" / "detector-measurements" / "project.json"}
#: (CSS width, height, device scale factor): common laptop and desktop windows, a narrow one (the engine frame below
#: 760 px wide stacks its legend under the scene), and a 2x display simulated by Chromium
SIZES = ((1366, 768, 1), (1920, 1080, 1), (1024, 700, 1), (1280, 800, 2))

#: luminance bounds of a panel: light panels are near white, dark ones near the classic page's dark surface
LIGHT_PANEL_MIN = 0.80
DARK_PANEL_MAX = 0.03
#: a scene backdrop that is dark (the engine's Optical Simulation View backdrop is about 0.01-0.05)
DARK_SCENE_MAX = 0.10
LIGHT_SCENE_MIN = 0.50

#: what the reader sees of the theme in the classic page and its shown engine frame: element boxes in the page's CSS
#: px, the attributes of the contract and the colours that the text contrast checks read
_STATE_JS = """() => {
  const f = document.querySelector('iframe.engine-frame.active');
  const fr = f.getBoundingClientRect(), d = f.contentDocument, w = f.contentWindow;
  // an element's visible box: inside the engine frame (clipped to the frame) or on the page (clipped to the window)
  const view = {left: 0, top: 0, right: innerWidth, bottom: innerHeight};
  const box = (doc, s, clip) => { const e = doc.querySelector(s); if (!e) return null;
    const b = e.getBoundingClientRect(), dx = clip === fr ? fr.left : 0, dy = clip === fr ? fr.top : 0;
    const x0 = Math.max(dx + b.left, clip.left), y0 = Math.max(dy + b.top, clip.top);
    const x1 = Math.min(dx + b.right, clip.right, innerWidth), y1 = Math.min(dy + b.bottom, clip.bottom, innerHeight);
    return x1 > x0 + 4 && y1 > y0 + 4 ? {x: x0, y: y0, w: x1 - x0, h: y1 - y0} : null; };
  const cs = (s, p) => { const e = d.querySelector(s); return e ? getComputedStyle(e)[p] : null; };
  const v = w.__opensciViewer;
  return {
    page: document.documentElement.getAttribute('data-os-optics-theme'),
    frame: d.documentElement.getAttribute('data-os-optics-theme'),
    applied: d.documentElement.getAttribute('data-os-optics-theme-applied'),
    scene: f.getAttribute('data-scene-theme'),
    support: v ? (v.themeSupport === undefined ? null : v.themeSupport) : 'not started',
    snapshot: f.getAttribute('data-snapshot-id'),
    engineLang: (d.getElementById('lang') || {}).textContent || null,
    legendTitle: (d.querySelector('[data-i18n=legend]') || {}).textContent || null,
    boxes: {header: box(d, 'header', fr), aside: box(d, 'aside', fr), footer: box(d, 'footer', fr),
            stage: box(d, '#stage', fr), topbar: box(document, '.topbar', view),
            inspector: box(document, '.inspector-pane', view)},
    colors: {panel: cs('aside', 'backgroundColor'), header: cs('header', 'backgroundColor'),
             ink: cs('aside', 'color'), muted: cs('aside h2', 'color'),
             button: cs('header button:not(.active)', 'backgroundColor'),
             buttonInk: cs('header button:not(.active)', 'color'),
             active: cs('header button.active', 'backgroundColor'), activeInk: cs('header button.active', 'color'),
             footerInk: cs('footer', 'color'), footer: cs('footer', 'backgroundColor')},
    dpr: devicePixelRatio,
  };
}"""

#: the shown engine frame's camera and selection (for the in-place checks)
_POSE_JS = """() => {
  const f = document.querySelector('iframe.engine-frame.active'), w = f.contentWindow, v = w.__opensciViewer;
  const r = a => a.toArray().map(x => Math.round(x * 1e6) / 1e6);
  const sel = v.selected && v.selected.entry && v.selected.entry.doc ? v.selected.entry.doc.id : null;
  return {position: r(v.camera.position), target: r(v.controls.target), up: r(v.camera.up), zoom: v.camera.zoom,
          selected: sel, label: (f.contentDocument.querySelector('.label.selected') || {}).textContent || null,
          details: (f.contentDocument.getElementById('details') || {}).textContent || '',
          marker: w.__kcMarker || null, src: f.getAttribute('src'), snapshot: f.getAttribute('data-snapshot-id')};
}"""

#: records, in every frame of a page from its start, the values of the theme attributes on <html> (the init script of
#: the browser context runs before the page's own scripts); `first` is the theme the frame's first paint could show
_THEME_LOG_INIT = """(() => {
  const log = []; window.__kcThemeLog = log;
  const rec = () => { const r = document.documentElement; if (!r) return;
    const e = {theme: r.getAttribute('data-os-optics-theme'), pending: r.getAttribute('data-host-pending'),
               hidden: null, t: performance.now()};
    const last = log[log.length - 1];
    if (!last || last.theme !== e.theme || last.pending !== e.pending) log.push(e); };
  new MutationObserver(rec).observe(document, {attributes: true, subtree: true,
    attributeFilter: ['data-os-optics-theme', 'data-host-pending']});
  document.addEventListener('DOMContentLoaded', rec);
})();"""


def _np():
    import numpy as np

    return np


def _pixels(png: bytes):
    from PIL import Image

    return _np().asarray(Image.open(io.BytesIO(png)).convert("RGB"))


def _luminance(arr):
    np = _np()
    c = arr.astype(np.float64) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return lin @ np.array([0.2126, 0.7152, 0.0722])


def _region(img, box: dict, dpr: float):
    """The pixels of ``box`` (CSS px) in a screenshot taken at ``dpr`` device pixels per CSS px."""
    x0, y0 = int(round(box["x"] * dpr)), int(round(box["y"] * dpr))
    x1, y1 = int(round((box["x"] + box["w"]) * dpr)), int(round((box["y"] + box["h"]) * dpr))
    return img[y0:y1, x0:x1]


def _median_l(img, box: dict, dpr: float) -> float:
    return float(_np().median(_luminance(_region(img, box, dpr))))


def _rgb(css: str) -> tuple[float, float, float]:
    import re

    m = re.match(r"rgba?\(\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)", css or "")
    assert m, css
    return float(m[1]), float(m[2]), float(m[3])


def _contrast(a: str, b: str) -> float:
    np = _np()
    la, lb = (float(_luminance(np.array([[_rgb(c)]], dtype=np.float64))[0][0]) for c in (a, b))
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _shots(tmp_path: Path) -> Path:
    out = Path(os.environ.get("OS_OPTICS_KIT_SCREENSHOT_DIR") or tmp_path / "screenshots") / "classic-theme"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _beam_pixels(img, box: dict, dpr: float) -> int:
    """Strongly coloured pixels of the scene that stand out at least 3:1 from its median backdrop: the drawn light."""
    np = _np()
    region = _region(img, box, dpr).astype(np.float64)
    lum = _luminance(region.astype(np.uint8))
    med = float(np.median(lum))
    hi, lo = np.maximum(lum, med), np.minimum(lum, med)
    contrast = (hi + 0.05) / (lo + 0.05)
    mx, mn = region.max(axis=2), region.min(axis=2)
    saturation = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1), 0)
    return int(np.count_nonzero((contrast >= 3.0) & (saturation >= 0.45)))


def _assert_chrome(img, st: dict, theme: str, where: str) -> dict:
    """The engine's toolbar, legend and footer (and the classic page around them) are drawn in ``theme``; their text
    stays readable. Returns the measured luminances."""
    dpr = st["dpr"]
    measured = {name: _median_l(img, st["boxes"][name], dpr)
                for name in ("header", "aside", "footer", "topbar", "inspector") if st["boxes"][name]}
    assert {"header", "aside", "topbar"} <= set(measured), (where, st["boxes"])
    for name, lum in measured.items():
        if theme == "light":
            assert lum >= LIGHT_PANEL_MIN, (where, name, lum, measured)
        else:
            assert lum <= DARK_PANEL_MAX, (where, name, lum, measured)
    c = st["colors"]
    assert _contrast(c["ink"], c["panel"]) >= 7.0, (where, c)
    assert _contrast(c["muted"], c["panel"]) >= 4.5, (where, c)
    assert _contrast(c["buttonInk"], c["button"]) >= 7.0, (where, c)
    if c["active"]:
        assert _contrast(c["activeInk"], c["active"]) >= 4.5, (where, c)
    assert _contrast(c["footerInk"], c["footer"]) >= 4.5, (where, c)
    return measured


def _assert_scene(img, st: dict, theme: str, where: str, *, reference_l: float | None = None) -> float:
    """The 3D scene: with an engine that themes it, light or dark with the theme; without, its document backdrop
    (dark) in both themes. Either way the drawn light stands out from it."""
    lum = _median_l(img, st["boxes"]["stage"], st["dpr"])
    if st["scene"] == "engine":
        assert st["applied"] is not None, (where, st)
        if theme == "light":
            assert lum >= LIGHT_SCENE_MIN, (where, lum)
        else:
            assert lum <= DARK_SCENE_MAX, (where, lum)
    else:  # an engine without theme support: the scene document's backdrop in both themes
        assert lum <= DARK_SCENE_MAX, (where, lum)
        if reference_l is not None:
            assert abs(lum - reference_l) <= 0.01, (where, lum, reference_l)
    assert _beam_pixels(img, st["boxes"]["stage"], st["dpr"]) >= 30 * st["dpr"] ** 2, (where, "no visible light")
    return lum


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    browser_path = _live_browser_path()
    if REQUIRE_BROWSER:  # as in CI: a missing pixel reader fails instead of skipping
        import numpy  # noqa: F401
        import PIL  # noqa: F401
    else:
        pytest.importorskip("numpy")
        pytest.importorskip("PIL")
    from os_optics.local import run_optical_project

    base = tmp_path_factory.mktemp("classic-theme")
    out = {}
    for name, project in CASES.items():
        run = base / f"run-{name}"
        run_optical_project(json.loads(project.read_text(encoding="utf-8")), output_dir=run)
        out[name] = run
    return browser_path, out


@contextlib.contextmanager
def _classic(run: Path, *, embed=None, port: int = 0):
    from os_optics_kit.viewer import embed as embedding, endpoint

    with ViewerSession(resolve_target(run), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        config = None
        if embed:
            instance_id, secret = endpoint.new_identity()
            config = embedding.EmbedConfig(instance_id=instance_id, workspace="/ws", secret=secret,
                                           parent_origins=tuple(embed))
        with LocalViewerServer(session, host="127.0.0.1", port=port, heartbeat_interval=2.0, embed=config) as server:
            yield server, config


def _wait_scene(target, timeout: float = 30000) -> None:
    """The classic page (or its frame) shows its first engine frame with a started engine."""
    target.wait_for_function(
        "() => { const f = document.querySelector('iframe.engine-frame.active');"
        " return !!(f && f.getAttribute('data-snapshot-id') && f.contentWindow && f.contentWindow.__opensciViewer); }",
        timeout=timeout)


def _wait_frame_theme(target, theme: str, timeout: float = 5000) -> None:
    """Until the shown engine frame is in ``theme`` (and a theme-aware engine applied it to its scene). It does not
    fail by itself: what the frame then shows is asserted in pixels, and its attributes after that."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    try:
        target.wait_for_function(
            "t => { const f = document.querySelector('iframe.engine-frame.active');"
            " const r = f.contentDocument.documentElement, s = f.getAttribute('data-scene-theme');"
            " return r.getAttribute('data-os-optics-theme') === t && !!s"
            "  && (s !== 'engine' || r.getAttribute('data-os-optics-theme-applied') === t); }",
            arg=theme, timeout=timeout)
    except PlaywrightTimeout:
        pass


def _settle(page) -> None:
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
    page.wait_for_timeout(150)


def _save_png(page) -> bytes:
    """What the engine's Save PNG button writes, as a user downloads it."""
    frame = page.locator("iframe.engine-frame.active").element_handle().content_frame()
    with page.expect_download(timeout=15000) as got:
        frame.click("#snapshot")
    return Path(got.value.path()).read_bytes()


@pytest.mark.parametrize("case", sorted(CASES))
@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
def test_classic_engine_frame_follows_the_theme_in_pixels(runs, tmp_path, case, locale):
    """Standalone, the classic page and its engine frame follow the theme in what is drawn: in Dark the engine's
    toolbar, legend and footer are dark like the page (they were white before), in Light they are light; the text on
    them stays readable; the 3D scene follows the theme with an engine that themes it and otherwise keeps its document
    backdrop, the drawn light visible on it in both; the engine frame speaks the page's language. At every window size
    and a 2x device scale factor."""
    browser_path, run_dirs = runs
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    lang = "zh" if locale == "zh-CN" else "en"
    with _classic(run_dirs[case]) as (server, _config), sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for width, height, dpr in SIZES:
                where = f"{case}-{lang}-{width}x{height}@{dpr}x"
                ctx = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=dpr,
                                          locale=locale, color_scheme="light")
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(server.url, wait_until="domcontentloaded")
                _wait_scene(page)
                _wait_frame_theme(page, "light")
                _settle(page)
                st = page.evaluate(_STATE_JS)
                png = page.screenshot()
                (shots / f"{where}-light.png").write_bytes(png)
                img = _pixels(png)
                _assert_chrome(img, st, "light", where + " light")
                light_scene = _assert_scene(img, st, "light", where + " light")
                light_st = st

                # Dark, chosen on the page: in place
                page.select_option("#theme-select", "dark")
                _wait_frame_theme(page, "dark")
                _settle(page)
                st = page.evaluate(_STATE_JS)
                png = page.screenshot()
                (shots / f"{where}-dark.png").write_bytes(png)
                img = _pixels(png)
                _assert_chrome(img, st, "dark", where + " dark")
                _assert_scene(img, st, "dark", where + " dark",
                              reference_l=light_scene if st["scene"] == "document" else None)
                # what the pixels showed, in the contract's attributes
                assert (light_st["page"], light_st["frame"]) == ("light", "light"), (where, light_st)
                assert (st["page"], st["frame"]) == ("dark", "dark"), (where, st)
                assert st["scene"] == ("engine" if st["support"] == 1 else "document"), (where, st)
                # the engine frame speaks the page's language (its button offers the other one)
                assert st["engineLang"] == ("English" if lang == "zh" else "中文"), (where, st)
                assert st["legendTitle"] == ("图例" if lang == "zh" else "Legend"), (where, st)
                assert not errors, (where, errors)
                ctx.close()
        finally:
            browser.close()


def test_classic_theme_switch_is_in_place_keeps_camera_selection_and_exports(runs, tmp_path):
    """A theme switch re-themes the shown engine frame in place: the same document (no reload), the reader's camera
    and selection, the same snapshot. What the engine exports (Save PNG) is the same picture in both themes: exported
    figures never follow the UI theme. The staging frame follows too, so the next snapshot is shown in the new theme."""
    browser_path, run_dirs = runs
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    with _classic(run_dirs["lens"]) as (server, _config), sync_playwright() as playwright:
        # Compare exact exports on a fixed rasterizer. Some GPUs vary edge pixels even between two
        # consecutive downloads of an unchanged scene. The other browser tests use the default backend.
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True,
                                             args=["--use-angle=swiftshader"])
        try:
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US", color_scheme="dark",
                                      accept_downloads=True)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            navigations: list[str] = []
            page.on("framenavigated", lambda f: navigations.append(f.url))
            page.goto(server.url, wait_until="domcontentloaded")
            _wait_scene(page)
            _wait_frame_theme(page, "dark")
            frame = page.locator("iframe.engine-frame.active").element_handle().content_frame()
            frame.evaluate("() => { window.__kcMarker = 'kept'; }")
            # the reader orbits the camera and selects a part (a press on its label)
            stage = page.evaluate(_STATE_JS)["boxes"]["stage"]
            cx, cy = stage["x"] + stage["w"] / 2, stage["y"] + stage["h"] / 2
            page.mouse.move(cx, cy)
            page.mouse.down()
            page.mouse.move(cx + 90, cy + 40, steps=8)
            page.mouse.up()
            frame.locator(".label").first.click()
            frame.wait_for_function("() => !!document.querySelector('.label.selected')", timeout=5000)
            _settle(page)
            before = page.evaluate(_POSE_JS)
            assert before["selected"] and before["marker"] == "kept", before
            export_dark = _save_png(page)
            repeat_dark = _save_png(page)
            seen = len(navigations)

            for theme in ("light", "dark", "light"):
                page.select_option("#theme-select", theme)
                _wait_frame_theme(page, theme)
                _settle(page)
                after = page.evaluate(_POSE_JS)
                assert after == before, (theme, after, before)
                # the staging frame (the next snapshot's) is in the new theme as well
                assert page.evaluate("() => document.querySelector('iframe.engine-frame.staging')"
                                     ".contentDocument.documentElement.getAttribute('data-os-optics-theme')") == theme
            assert len(navigations) == seen, navigations[seen:]
            page.screenshot(path=str(shots / "in-place-light-selected.png"))
            export_light = _save_png(page)
            (shots / "save-png-dark-theme.png").write_bytes(export_dark)
            (shots / "save-png-light-theme.png").write_bytes(export_light)
            np = _np()
            assert np.array_equal(_pixels(repeat_dark), _pixels(export_dark)), "Save PNG varied within one theme"
            assert np.array_equal(_pixels(export_light), _pixels(export_dark)), "Save PNG followed the UI theme"
            assert not errors, errors
            ctx.close()
        finally:
            browser.close()


def _engine_state_in(kit_frame) -> dict:
    return kit_frame.evaluate(_STATE_JS)


def _host_offset(page) -> tuple[float, float]:
    box = page.evaluate("() => { const b = document.getElementById('viewer').getBoundingClientRect();"
                        " return [b.left + 0, b.top + 0]; }")
    return box[0], box[1]


def _shift(st: dict, dx: float, dy: float) -> dict:
    out = dict(st)
    out["boxes"] = {k: (None if v is None else {**v, "x": v["x"] + dx, "y": v["y"] + dy}) for k, v in st["boxes"].items()}
    return out


def _authenticate(page, kit, instance_id: str, theme: str | None) -> None:
    n = _nonce()
    count = page.evaluate("() => window.__msgs.filter(m => m.fromViewer && m.data.type === 'os-optics.ready').length")
    page.evaluate("m => window.toViewer(m)", _challenge(n, instance_id))
    page.wait_for_function("c => window.__msgs.filter(m => m.fromViewer && m.data.type === 'os-optics.ready').length > c",
                           arg=count, timeout=10000)
    if theme:
        page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": theme})


def test_classic_embedded_takes_the_authenticated_host_theme_without_a_flash(runs, tmp_path):
    """Framed by the workbench on a light system with the workbench in Dark: the classic page is held (the host shows
    behind it) until the authenticated host's theme arrives, so it is never seen in the system's light theme; then
    the page and its engine frame are dark in pixels. A theme sent before the proof is ignored. The host's Light and
    Dark re-theme the engine frame in place; a new challenge (a reconnect or focus) and the same theme sent again keep
    it; a host that never sends a theme shows the page after the hold's time limit."""
    browser_path, run_dirs = runs
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    with _classic(run_dirs["beam"], embed=_LOOPBACK_PARENTS) as (server, config), \
            _workbench_pages(server.url, lambda port: f"http://127.0.0.1:{port}/sibling.html",
                             frame=(1280, 760)) as port, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for lang in ("en", "zh-CN"):
                ctx = browser.new_context(viewport={"width": 1320, "height": 800}, locale="en-US",
                                          color_scheme="light")
                ctx.add_init_script(_THEME_LOG_INIT)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/parent.html", wait_until="load")
                page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
                kit = _viewer_frame(page, server.url.rstrip("/"))
                assert kit is not None
                kit.wait_for_function("() => window.__osOpticsEmbed && window.__osOpticsEmbed.instanceId()",
                                      timeout=10000)
                # held while the host has not spoken: nothing of the page is visible
                assert kit.evaluate("() => document.documentElement.getAttribute('data-host-pending')") == "1"
                assert kit.evaluate("() => getComputedStyle(document.getElementById('app')).visibility") == "hidden"
                # a theme before the proof is ignored
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "dark"})
                _authenticate(page, kit, config.instance_id, "dark")
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": lang})
                kit.wait_for_function("() => !document.documentElement.hasAttribute('data-host-pending')",
                                      timeout=5000)
                _wait_scene(kit)
                _wait_frame_theme(kit, "dark")
                if lang == "zh-CN":
                    kit.wait_for_function("() => document.querySelector('iframe.engine-frame.active')"
                                          ".contentDocument.getElementById('lang').textContent === 'English'",
                                          timeout=10000)
                # never visible in the system's light theme: every state of the Kit page without the hold is dark
                log = kit.evaluate("() => window.__kcThemeLog")
                assert log and log[0]["pending"] == "1", log
                assert all(e["theme"] == "dark" for e in log if e["pending"] is None), log
                _settle(page)
                st = _shift(_engine_state_in(kit), *_host_offset(page))
                assert st["frame"] == "dark", st
                png = page.screenshot()
                (shots / f"embedded-{lang}-host-dark.png").write_bytes(png)
                img = _pixels(png)
                _assert_chrome(img, st, "dark", f"embedded {lang} dark")
                dark_scene = _assert_scene(img, st, "dark", f"embedded {lang} dark")

                # the host turns Light: in place
                ef = kit.locator("iframe.engine-frame.active").element_handle().content_frame()
                ef.evaluate("() => { window.__kcMarker = 'kept'; }")
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "light"})
                _wait_frame_theme(kit, "light")
                _settle(page)
                st = _shift(_engine_state_in(kit), *_host_offset(page))
                png = page.screenshot()
                (shots / f"embedded-{lang}-host-light.png").write_bytes(png)
                img = _pixels(png)
                _assert_chrome(img, st, "light", f"embedded {lang} light")
                _assert_scene(img, st, "light", f"embedded {lang} light",
                              reference_l=dark_scene if st["scene"] == "document" else None)
                assert ef.evaluate("() => window.__kcMarker") == "kept"

                # a reconnect (a new challenge) and the same theme again change nothing
                frame_log = len(ef.evaluate("() => window.__kcThemeLog"))
                _authenticate(page, kit, config.instance_id, "light")
                page.wait_for_timeout(400)
                assert kit.evaluate("() => document.documentElement.getAttribute('data-os-optics-theme')") == "light"
                assert len(ef.evaluate("() => window.__kcThemeLog")) == frame_log
                assert not errors, errors
                ctx.close()

            # a host that never sends a theme: the page shows after the hold's limit, in the system's theme
            ctx = browser.new_context(viewport={"width": 1320, "height": 800}, locale="en-US", color_scheme="dark")
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/parent.html", wait_until="load")
            page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
            kit = _viewer_frame(page, server.url.rstrip("/"))
            kit.wait_for_function("() => !document.documentElement.hasAttribute('data-host-pending')", timeout=4000)
            assert kit.evaluate("() => getComputedStyle(document.getElementById('app')).visibility") == "visible"
            _wait_scene(kit)
            _wait_frame_theme(kit, "dark")
            ctx.close()
        finally:
            browser.close()


def test_live_to_classic_link_and_a_reload_paint_the_engine_frame_in_the_chosen_theme_first(runs, tmp_path):
    """The standalone Live page's Dark (picked on a light system) is the classic (audit) page's theme from its first
    paint after the Live page's A key, which opens it inside the Live page (live-inspect.js): the Kit page and every
    engine frame start dark and never show light. The audit page on its own then starts in the stored Dark, a reload
    with System on a dark system starts dark too, and a stored Light on a dark system starts light."""
    browser_path, _run_dirs = runs
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    channel = tmp_path / "channel"
    _live_run(channel, _live_project(tmp_path / "w1" / "alpha.json", 0.001), tmp_path / "run-a1",
              case="alpha", case_title="Alpha lens", agent="agent-a")
    first_js = ("() => { const out = [window.__kcThemeLog.map(e => e.theme)];"
                " document.querySelectorAll('iframe.engine-frame').forEach(f => { try {"
                " const l = f.contentWindow.__kcThemeLog; if (l && f.getAttribute('src')) out.push(l.map(e => e.theme)); }"
                " catch (e) {} }); return out; }")
    with _live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US", color_scheme="light")
            ctx.add_init_script(_THEME_LOG_INIT)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
            page.wait_for_function("() => window.__live && window.__live.live && window.__live.live.connected",
                                   timeout=30000)
            page.select_option("#themesel", "dark")
            page.wait_for_function("() => document.documentElement.getAttribute('data-os-optics-theme') === 'dark'",
                                   timeout=5000)
            page.evaluate("() => document.activeElement && document.activeElement.blur()")
            page.keyboard.press("a")
            page.wait_for_function("() => { const s = window.OSOpticsInspect.state(); return s.open && s.attached; }",
                                   timeout=15000)
            audit = next(f for f in page.main_frame.child_frames if "/audit" in f.url)
            _wait_scene(audit)
            _wait_frame_theme(audit, "dark")
            # a framed page: held (data-host-pending) from its first frame until the Live page passes its theme on, and
            # never shown in another; its engine frames start dark
            kit_log = audit.evaluate("() => window.__kcThemeLog")
            assert kit_log and kit_log[0]["pending"] == "1", kit_log
            assert all(e["theme"] == "dark" for e in kit_log if e["pending"] is None), kit_log
            logs = audit.evaluate(first_js)[1:]
            assert len(logs) >= 1, logs
            assert all(log and set(log) == {"dark"} for log in logs), logs
            _settle(page)
            st = audit.evaluate(_STATE_JS)
            png = page.screenshot()   # the overlay covers the window: the audit page's boxes are the window's
            (shots / "live-to-audit-dark.png").write_bytes(png)
            _assert_chrome(_pixels(png), st, "dark", "audit after the Live page")

            # the audit page on its own: the stored Dark from its first paint
            page.goto(server.url + "audit", wait_until="domcontentloaded")
            _wait_scene(page)
            _wait_frame_theme(page, "dark")
            logs = page.evaluate(first_js)
            assert all(log and set(log) == {"dark"} for log in logs), logs

            # System on a dark system, then a stored Light on it: each from the first paint
            for choice, system, expected in (("system", "dark", "dark"), ("light", "dark", "light")):
                page.emulate_media(color_scheme=system)
                page.select_option("#theme-select", choice)
                page.wait_for_function("t => document.documentElement.getAttribute('data-os-optics-theme') === t",
                                       arg=expected, timeout=5000)
                page.reload(wait_until="domcontentloaded")
                _wait_scene(page)
                _wait_frame_theme(page, expected)
                logs = page.evaluate(first_js)
                assert all(log and set(log) == {expected} for log in logs), (choice, logs)
                assert page.input_value("#theme-select") == choice
            assert not errors, errors
            ctx.close()
        finally:
            browser.close()


#: a stand-in engine viewer that declares the theme contract (themeSupport 1): it observes the attribute, draws its
#: scene's backdrop in the theme, marks data-os-optics-theme-applied and counts what it applied
_STUB_ENGINE_JS = r"""(function () {
  "use strict";
  var root = document.documentElement, applied = [];
  var canvas = document.createElement("canvas");
  document.getElementById("stage").appendChild(canvas);
  function paint() {
    var theme = root.getAttribute("data-os-optics-theme") === "dark" ? "dark" : "light";
    var c = canvas.getContext("2d"), w = canvas.width = canvas.clientWidth || 300, h = canvas.height = canvas.clientHeight || 200;
    c.fillStyle = theme === "dark" ? "#10151c" : "#eef2f6"; c.fillRect(0, 0, w, h);
    c.strokeStyle = theme === "dark" ? "#4dff00" : "#1f7a00"; c.lineWidth = 6;
    c.beginPath(); c.moveTo(0, h / 2); c.lineTo(w, h / 2); c.stroke();
    applied.push(theme);
    root.setAttribute("data-os-optics-theme-applied", theme);
  }
  fetch("view.json", {cache: "no-store"}).then(function (r) { return r.json(); }).then(function (doc) {
    new MutationObserver(paint).observe(root, {attributes: true, attributeFilter: ["data-os-optics-theme"]});
    paint();
    window.__opensciViewer = {themeSupport: 1, doc: doc, applied: applied};
  });
})();
"""


#: whether engine-theme.css changes nothing in the engine frame: the panels' computed colours with it and with it disabled
_WITH_AND_WITHOUT_KIT_PANELS_JS = """() => {
  const sheet = [...document.styleSheets].find(s => (s.href || '').endsWith('/assets/engine-theme.css'));
  const read = () => ['aside', 'header', 'footer', 'button:not(.active)']
    .map(q => { const e = document.querySelector(q); const c = getComputedStyle(e); return c.backgroundColor + c.color; });
  const on = read(); sheet.disabled = true; const off = read(); sheet.disabled = false;
  return [!!sheet, JSON.stringify(on) === JSON.stringify(off)];
}"""


def test_classic_forwards_the_theme_to_a_theme_aware_engine_and_its_panels_step_aside(runs, tmp_path, monkeypatch):
    """With an engine that declares the contract (a stand-in engine viewer here): the frame starts in the page's theme
    (applied once, before any switch), every switch reaches it in place (one more application each, no reload), the
    page records that the scene follows the theme (data-scene-theme="engine"), and Kit's own panel theming steps aside
    for the engine's (engine-theme.css applies only while the engine has not marked data-os-optics-theme-applied)."""
    browser_path, run_dirs = runs
    from playwright.sync_api import sync_playwright

    from os_optics_kit.viewer import server as server_module

    real = server_module._engine_asset_bytes
    monkeypatch.setattr(server_module, "_engine_asset_bytes",
                        lambda name: _STUB_ENGINE_JS.encode() if name == "viewer.js" else real(name))
    shots = _shots(tmp_path)
    with _classic(run_dirs["beam"]) as (server, _config), sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1366, "height": 768}, locale="en-US", color_scheme="dark")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(server.url, wait_until="domcontentloaded")
            _wait_scene(page)
            _wait_frame_theme(page, "dark")
            frame = page.locator("iframe.engine-frame.active").element_handle().content_frame()
            assert page.evaluate("() => document.querySelector('iframe.engine-frame.active')"
                                 ".getAttribute('data-scene-theme')") == "engine"
            assert frame.evaluate("() => window.__opensciViewer.applied") == ["dark"]
            # Kit's panel theming stepped aside: the panels are what the engine's own stylesheet makes them, with or
            # without engine-theme.css
            assert frame.evaluate(_WITH_AND_WITHOUT_KIT_PANELS_JS) == [True, True]
            _settle(page)
            st = page.evaluate(_STATE_JS)
            img = _pixels(page.screenshot(path=str(shots / "stub-engine-dark.png")))
            assert _median_l(img, st["boxes"]["stage"], st["dpr"]) <= DARK_SCENE_MAX
            for theme in ("light", "dark", "light"):
                page.select_option("#theme-select", theme)
                _wait_frame_theme(page, theme)
            assert frame.evaluate("() => window.__opensciViewer.applied") == ["dark", "light", "dark", "light"]
            _settle(page)
            st = page.evaluate(_STATE_JS)
            img = _pixels(page.screenshot(path=str(shots / "stub-engine-light.png")))
            assert _median_l(img, st["boxes"]["stage"], st["dpr"]) >= LIGHT_SCENE_MIN
            assert not errors, errors
            ctx.close()
        finally:
            browser.close()
