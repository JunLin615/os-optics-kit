"""Figure Studio in the real classic, Live and embedded Inspect pages.

The optional browser checks follow test_viewer_browser (OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1 in CI).
Two verified runs have distinguishable splitter labels so the exported drawing itself identifies its source.
"""

from __future__ import annotations

import base64
import io
import json
import shutil
import struct
from urllib.parse import urlsplit
from xml.etree import ElementTree
import zipfile

import pytest

from os_optics_kit.viewer import LocalViewerServer, ViewerSession, resolve_target
from tests import test_viewer_browser as vb
from tests import test_viewer_inspect_browser as workbench


@pytest.fixture(scope="module")
def browser():
    path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright, playwright.chromium.launch(executable_path=path, headless=True) as chromium:
        yield chromium


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    root = tmp_path_factory.mktemp("figure-runs")
    channel = root / "channel"
    for number in (1, 2):
        doc = vb._fixture_a()
        splitter = next(c for c in doc["components"] if c["instance_id"] == "BS")
        splitter["instance_id"] = f"BS{number}"
        project = root / f"bench-{number}.json"
        project.write_text(json.dumps(doc), encoding="utf-8")
        vb._live_run(channel, project, root / f"run-{number}", case="alpha", case_title="Alpha", agent="agent-a")
    vb._age_channel_results(channel, 300)
    return channel, root / "run-1", root / "run-2"


def _open_studio(host, name):
    """Open with the document already on screen. Fetching the latest scene again could quietly change versions."""
    from playwright.sync_api import expect

    reads = []

    def observe(request):
        path = urlsplit(request.url).path
        if path.endswith(("/scene-document", "/view.json", "/scene")):
            reads.append(path)

    host.page.on("request", observe)
    try:
        host.locator("#open-figure").click()
        expect(host.locator("dialog#figure-studio[open]")).to_be_visible()
        studio = host.frame_locator("#figure-frame")
        expect(studio.locator("#artboard svg")).to_be_visible(timeout=15000)
        expect(studio.locator("#source-name")).to_contain_text(name)
        assert not reads, reads
        return studio
    finally:
        host.page.remove_listener("request", observe)


def _assert_closed(host):
    from playwright.sync_api import expect

    expect(host.locator("#figure-studio")).to_be_hidden()
    expect(host.locator("#open-figure")).to_be_focused()


def _check_layout(raw, preset, splitter):
    doc = json.loads(raw)
    assert (doc["schema"], doc["version"], doc["preset"]) == ("os-optics.figure.layout", 2, preset)
    assert splitter in {label["element"] for label in doc["labels"]}, doc["labels"]
    return doc


def _check_svg(source):
    root = ElementTree.fromstring(source)
    assert root.tag == "{http://www.w3.org/2000/svg}svg" and root.get("viewBox")
    assert any(node.tag.rsplit("}", 1)[-1] in ("path", "polyline", "line") for node in root.iter())


def _download(page, button, extension):
    with page.expect_download() as saved:
        button.click()
    assert saved.value.suggested_filename.endswith(extension)
    return saved.value.path().read_bytes()


def test_classic_studio_keeps_the_open_revision_and_reopens_on_the_new_one(browser, runs, tmp_path):
    """The watcher can swap the 3D scene while a figure is being edited. The drawing still belongs to its opener."""
    from playwright.sync_api import expect

    _, first, second = runs
    watched = tmp_path / "current-run"
    shutil.copytree(first, watched)
    with ViewerSession(resolve_target(watched), poll_interval=0.1) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0) as server, \
                browser.new_context(viewport={"width": 1360, "height": 840}, locale="en-US") as ctx:
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(server.url, wait_until="domcontentloaded")
            expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)
            studio = _open_studio(page.main_frame, watched.name)
            page.screenshot(path=vb._screenshot_dir(tmp_path) / "figure-classic-paper.png")
            preset = studio.locator("select#preset")
            expect(preset).to_have_value("paper")
            preset.select_option("article")
            expect(studio.locator("#artboard")).to_have_attribute("data-profile", "article")
            studio.locator("#stroke").fill("138")
            _check_svg(_download(page, studio.locator("#save-svg"), ".svg"))
            preset.select_option("video")
            vb._replace_dir_from_subprocess(second, watched)
            expect(page.locator("#app")).to_have_attribute("data-revision", "2", timeout=20000)
            _check_layout(_download(page, studio.locator("#save-layout"), ".json"), "video", "BS1")
            replace_result = studio.locator("#use-current")
            expect(replace_result).to_be_visible()
            replace_result.click()
            expect(replace_result).to_be_hidden()
            expect(preset).to_have_value("video")
            _check_layout(_download(page, studio.locator("#save-layout"), ".json"), "video", "BS2")
            preset.select_option("article")  # as set before the new result
            assert _check_layout(_download(page, studio.locator("#save-layout"), ".json"), "article",
                                 "BS2")["stroke_percent"] == 138
            page.keyboard.press("Escape")
            _assert_closed(page.main_frame)

            studio = _open_studio(page.main_frame, watched.name)
            studio.locator("#preset").select_option("paper")
            _check_layout(_download(page, studio.locator("#save-layout"), ".json"), "paper", "BS2")
            studio.locator("#close-figure").click()
            _assert_closed(page.main_frame)
            assert not errors and len(ctx.pages) == 1, errors


def _host_save(page, config, button, number, extension, mime):
    """One save routed through the authenticated Live frame, even when the editor is under /audit."""
    button.click()
    page.wait_for_function("n => window.__msgs.filter(m => m.fromViewer && m.data.type === 'os-optics.download')"
                           ".length >= n", arg=number, timeout=20000)
    saves = page.evaluate(workbench._MSGS_JS, "os-optics.download")
    assert len(saves) == number
    sent = saves[-1]
    assert (sent["v"], sent["instance_id"], sent["mime"]) == (1, config.instance_id, mime)
    assert workbench._SAFE_NAME.fullmatch(sent["filename"]) and sent["filename"].endswith(extension)
    return base64.b64decode(sent["data"], validate=True)


def test_embedded_live_studio_uses_the_pinned_attempt_and_inspect_saves_via_the_same_host(browser, runs, tmp_path):
    """An authenticated workbench frame without downloads or popups. Only PNG and layout JSON go to the host."""
    from playwright.sync_api import expect

    channel, first, _ = runs
    port = workbench._workbench_port()
    with workbench._viewer(channel, None, parents=(f"http://127.0.0.1:{port}",)) as (server, config), \
            workbench._workbench_at(server.url + "?camera=wide", port, sandbox=True), \
            browser.new_context(viewport={"width": 1180, "height": 770}, locale="en-US") as ctx:
        page, live, errors = workbench._open_embedded(ctx, server, config, port)
        downloads = []
        page.on("download", lambda d: downloads.append(d.suggested_filename))
        vb._wait_atts(live, "L.isCurrent(A['alpha/1']) && L.isCurrent(A['alpha/2'])")
        live.locator("#tabs-track .tabw:first-child .vt-toggle").click()
        live.locator("#vtree [role=treeitem][data-v='v1'] .vt-id").click()
        page.keyboard.press("Escape")
        vb._wait_atts(live, "L.show.pinned === 'alpha/1' && L.show.model.attemptKey === 'alpha/1'")
        studio = _open_studio(live, "alpha-a1")
        shots = vb._screenshot_dir(tmp_path)
        page.screenshot(path=shots / "figure-live-pinned.png")
        page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "dark"})
        page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "zh-CN"})
        expect(studio.locator("html")).to_have_attribute("data-theme", "dark")
        expect(studio.locator("html")).to_have_attribute("lang", "zh-CN")
        for width, height in workbench._PANES:
            page.set_viewport_size({"width": width, "height": height})
            expect(studio.locator("#artboard svg")).to_be_in_viewport(ratio=0.99)
            expect(studio.locator("#zoom-in")).to_be_in_viewport(ratio=0.99)
            assert studio.locator("html").evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
            page.screenshot(path=shots / f"figure-live-{width}.png")
        layout = _host_save(page, config, studio.locator("#save-layout"), 1, ".json", "application/json")
        paper = _check_layout(layout, "paper", "BS1")
        assert (paper["width_mm"], paper["png_dpi"]) == (180, 600)
        studio.locator("#save-svg").click()
        source = studio.locator("textarea#svg-code")
        expect(source).to_be_visible()
        assert source.evaluate("el => el.readOnly")
        _check_svg(source.input_value())
        page.keyboard.press("Escape")
        expect(source).to_be_hidden()
        studio.locator("#close-figure").click()
        _assert_closed(live)
        assert live.evaluate("() => window.__live.show.pinned") == "alpha/1"

        page.keyboard.press("a")
        workbench._wait_overlay(live, "stream=alpha%2F1")
        audit = next(f for f in live.child_frames if "/audit" in f.url)
        expect(audit.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)
        studio = _open_studio(audit, first.name)
        page.screenshot(path=shots / "figure-inspect-narrow.png")
        png = _host_save(page, config, studio.locator("#save-png"), 2, ".png", "image/png")
        assert png.startswith(b"\x89PNG\r\n\x1a\n") and png.endswith(b"IEND\xaeB\x60\x82")
        # The nested frame should export the same full-size paper figure, independent of its small viewport.
        width, height = struct.unpack(">II", png[16:24])
        assert width == round(paper["width_mm"] * paper["png_dpi"] / 25.4) and height > 100, (width, height)
        ppm = round(paper["png_dpi"] / 0.0254)
        assert b"pHYs" + struct.pack(">IIB", ppm, ppm, 1) in png
        page.keyboard.press("Escape")
        _assert_closed(audit)
        assert live.evaluate("() => window.OSOpticsInspect.isOpen() && window.__osOpticsEmbed.authenticated()")
        page.keyboard.press("Escape")
        live.wait_for_function("() => !window.OSOpticsInspect.isOpen()")

        # The workbench can switch requirements while the figure is open. No stale figure may remain in the new scope.
        _open_studio(live, "alpha-a1")
        page.evaluate("m => window.toViewer(m)", {"type": "os-optics.select", "v": 1,
                                                 "session": "conversation-b", "design": "d-bbbbbbbbbbbb"})
        live.wait_for_function("() => window.__live.scope().design === 'd-bbbbbbbbbbbb' && !window.__live.show.model")
        expect(live.locator("#figure-studio")).to_be_hidden()
        expect(live.locator("#open-figure")).to_be_disabled()
        assert page.evaluate("() => window.__msgs.filter(m => m.data.type === 'os-optics.download').length") == 2
        assert page.evaluate("() => window.__loads") == 1
        assert not downloads and len(ctx.pages) == 1, downloads
        assert not errors, errors


def test_embedded_layer_export_sends_a_zip_only_to_a_host_that_takes_one(browser, runs, tmp_path):
    """A host that never named ZIP would drop it unseen. It gets the plates one by one, as slowly as it accepts them."""
    from playwright.sync_api import expect

    channel, _, _ = runs
    port = workbench._workbench_port()
    with workbench._viewer(channel, None, parents=(f"http://127.0.0.1:{port}",)) as (server, config), \
            workbench._workbench_at(server.url + "?camera=wide", port, sandbox=True), \
            browser.new_context(viewport={"width": 1180, "height": 770}, locale="en-US") as ctx:
        page, live, errors = workbench._open_embedded(ctx, server, config, port)
        vb._wait_atts(live, "L.isCurrent(A['alpha/2'])")
        expect(live.locator("#open-figure")).to_be_enabled()
        live.locator("#open-figure").click()
        studio = live.frame_locator("#figure-frame")
        expect(studio.locator("#artboard svg")).to_be_visible(timeout=15000)
        studio.locator("#preset").select_option("video")
        studio.locator("#dpi").select_option("300")
        frame = next(f for f in live.child_frames if f.url.endswith("/assets/figure.html"))
        # Record the pauses between files instead of sitting through them.
        frame.evaluate("""() => {
            const real = window.setTimeout;
            window.__pauses = [];
            window.setTimeout = (fn, ms, ...rest) => {
              if (ms < 1000 || ms > 2000) return real(fn, ms, ...rest);
              window.__pauses.push(ms);
              return real(fn, 0, ...rest);
            };
        }""")
        export, message = studio.locator("#export-layers"), studio.locator("#message")
        export.click()
        expect(message).to_have_text("The app did not take a ZIP. Sent as separate PNG files.", timeout=20000)
        page.wait_for_function("() => window.__msgs.filter(m => m.data.type === 'os-optics.download').length === 4")
        sent = page.evaluate(workbench._MSGS_JS, "os-optics.download")
        assert {(m["filename"].rsplit("_", 1)[1], m["mime"]) for m in sent} == {
            (f"{part}.png", "image/png") for part in ("composite", "optics", "rays", "labels")}
        assert len(frame.evaluate("window.__pauses")) == 3
        plates = {m["filename"]: base64.b64decode(m["data"], validate=True) for m in sent}

        challenge = {**vb._challenge(vb._nonce(), config.instance_id), "downloads": ["zip"]}
        page.evaluate("m => window.toViewer(m)", challenge)
        page.wait_for_function("() => window.__msgs.filter(m => m.data.type === 'os-optics.ready').length === 2")
        archive = _host_save(page, config, export, 5, "_layers.zip", "application/zip")
        expect(message).to_have_text("Sent to the app for saving", timeout=20000)
        with zipfile.ZipFile(io.BytesIO(archive)) as saved:
            assert saved.testzip() is None
            assert {n: saved.read(n) for n in saved.namelist()} == plates

        # A host that takes neither form gets no success message.
        live.evaluate("window.__osOpticsEmbed.download = () => false")
        export.click()
        expect(message).to_contain_text("The app could not accept this file.", timeout=20000)
        expect(message).to_have_attribute("data-error", "true")
        assert not errors, errors
