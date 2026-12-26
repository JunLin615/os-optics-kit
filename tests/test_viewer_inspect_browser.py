"""Real-browser checks of Inspect inside the Live page (live-inspect.js) and of the embedded bridge's layout message.

Framed by a workbench whose frame has no popups (sandbox ``allow-scripts allow-same-origin``, as the OS Optics
workbench frames the Viewer), every Inspect action of the Live page (design-tree row and detail links, the detail's
attempt links, the version tree's attempt and node links, keyboard A) opens the audit page INSIDE the Live page, with a
working way back (its Back control, Escape) that finds the Live page exactly as it was: the same document (its event
stream and the host's authentication never restarted), selection, camera, AUTO, open trees and example. No link asks
for a new window (no ``target``, no popup, whatever the click), and links to other sites are not shown. The overlay
takes the Live page's theme and language and follows them when the host changes them. Standalone, the links still open
a new tab and keyboard A uses the overlay.

Missing optional dependencies skip these checks locally unless ``OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1`` is set (as in
CI). Full-window screenshots go to ``$OS_OPTICS_KIT_SCREENSHOT_DIR`` (else the test's own folder).
"""

from __future__ import annotations

import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shutil
import threading
from unittest import mock

from tests import test_viewer_browser as vb
from tests.workflow_fixtures import requires_engine

ROOT = vb.ROOT
_INSPECT_LINKS = "a.vt-audit, a.dt-open"

# the workbench: frames the Viewer like the OS Optics workbench (no popups, no top navigation, no forms), counts the
# frame's loads and keeps every message it gets
_PARENT_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>workbench</title>
<style>html,body{{margin:0;height:100%;background:#888}} iframe{{display:block;width:100%;height:100%;border:0}}</style>
</head><body>
<iframe id="viewer" src="{viewer_url}" {sandbox} allow="" referrerpolicy="no-referrer"></iframe>
<script>
window.__msgs = []; window.__loads = 0;
const viewer = document.getElementById('viewer');
viewer.addEventListener('load', () => {{ window.__loads++; }});
window.addEventListener('message', e => {{
  window.__msgs.push({{data: e.data, origin: e.origin, fromViewer: e.source === viewer.contentWindow}});
}});
window.toViewer = msg => viewer.contentWindow.postMessage(msg, {viewer_origin!r});
</script></body></html>"""


def _workbench_port() -> int:
    return vb._free_port()


@contextlib.contextmanager
def _viewer(channel: Path, tree: Path | None, *, parents: tuple[str, ...] | None):
    """A real ``view --live --tree`` server, embedded for ``parents`` (None: standalone)."""
    from os_optics_kit.viewer import LocalViewerServer, ViewerSession, embed, endpoint, resolve_target

    config = None
    if parents is not None:
        instance_id, secret = endpoint.new_identity()
        config = embed.EmbedConfig(instance_id=instance_id, workspace=str(tree or channel), secret=secret,
                                   parent_origins=parents)
    project = ROOT / "cases" / "three-group-zoom" / "project.json"
    with ViewerSession(resolve_target(project), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0, live_channel=channel,
                               tree=tree, embed=config) as server:
            yield server, config


def _fixture(tmp_path: Path) -> dict:
    """A design-tree workspace (the documented fixture), a verified real run of case "alpha" and a finished attempt of
    case "beta" that links design-tree node m02 (so the version tree has a node link and m02 a linked attempt)."""
    from os_optics_kit.live import registry

    index = json.loads((ROOT / "docs" / "design-tree" / "fixture-index.json").read_text(encoding="utf-8"))
    m02 = index["nodes"]["m02"]["node_id"]
    workspace = tmp_path / "ws"
    shutil.copytree(ROOT / "docs" / "design-tree" / "fixture", workspace)
    channel = tmp_path / "channel"
    vb._live_run(channel, vb._live_project(tmp_path / "p1" / "alpha.json", 0.001), tmp_path / "run-a1",
                 case="alpha", case_title="Alpha lens", agent="agent-a")
    begin = registry.AttemptWriter.begin

    def with_node(self, fields):
        return begin(self, {**fields, "node_id": m02})

    with mock.patch.object(registry.AttemptWriter, "begin", with_node):
        att = vb._LiveAttempt(channel, "beta", vb._live_project(tmp_path / "p2" / "beta.json", 0.002),
                              agent="agent-b", title="Beta lens")
    att.end(exit_code=0)
    vb._age_channel_results(channel, 300.0)
    return {"workspace": workspace, "channel": channel, "m02": m02, "beta": att.key}


# the Live page's state the overlay must leave as it was (the document itself: a marker set on it before)
_STATE_JS = """() => { const L = window.__live, T = window.OSOpticsTree, e = L.stage.camera.position;
  const v = document.getElementById('vtree'), d = document.getElementById('dtree');
  return {marker: window.__inspectMarker || null, connected: L.live.connected, auto: L.selector.auto,
          featured: L.selector.featured || null, attempt: L.show.attemptKey || null, pinned: !!L.show.pinned,
          camera: L.camera(), eye: [e.x, e.y, e.z].map(x => Math.round(x * 10) / 10),
          treeOpen: !d.hidden, treeSelected: T.state().selected, vtreeOpen: !v.hidden,
          example: L.example.state().state,
          authed: window.__osOpticsEmbed ? window.__osOpticsEmbed.authenticated() : null}; }"""
# the overlay as drawn: open, its frame's URL, whether its own bar shows, the frame page's Back control, theme and lang
_OVERLAY_JS = """() => { const I = window.OSOpticsInspect, root = document.getElementById('inspect');
  const f = root ? root.querySelector('iframe') : null; let doc = null; try { doc = f && f.contentDocument; } catch (e) {}
  const back = doc && doc.getElementById('btn-back-live'), r = root && root.getBoundingClientRect();
  const bar = root && root.querySelector('.oi-bar'), barBack = bar && bar.querySelector('.oi-back');
  return {state: I.state(), shown: !!root && !root.hidden && getComputedStyle(root).display !== 'none',
          rect: r ? [r.left, r.top, r.width, r.height] : null, view: [innerWidth, innerHeight],
          frameUrl: f ? f.getAttribute('src') : null, sandbox: f ? f.getAttribute('sandbox') : null,
          barShown: !!bar && getComputedStyle(bar).display !== 'none', barBack: barBack ? barBack.textContent : null,
          back: back ? back.textContent : null,
          backHit: back ? (() => { const b = back.getBoundingClientRect(), fr = f.getBoundingClientRect();
            return document.elementFromPoint(fr.left + b.left + b.width / 2, fr.top + b.top + b.height / 2) === f
              && doc.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2) === back && b.width > 0; })() : false,
          frameTheme: doc ? doc.documentElement.getAttribute('data-os-optics-theme') : null,
          frameLang: doc ? doc.documentElement.getAttribute('lang') : null,
          framePending: doc ? doc.documentElement.hasAttribute('data-host-pending') : null,
          frameShown: doc && doc.getElementById('app') ? getComputedStyle(doc.getElementById('app')).visibility : null,
          frameOffsite: doc ? Array.from(doc.querySelectorAll('a[href]')).filter(a =>
            new URL(a.getAttribute('href'), location.href).origin !== location.origin).length : null,
          theme: document.documentElement.getAttribute('data-os-optics-theme'),
          lang: document.documentElement.getAttribute('lang'), appInert: document.getElementById('live-app').inert}; }"""
# every link of the Live page: where it goes, its target, whether it is shown
_LINKS_JS = """() => Array.from(document.querySelectorAll('a')).map(a => ({cls: a.className, href: a.getAttribute('href'),
  target: a.getAttribute('target'), inspect: a.hasAttribute('data-oso-inspect'),
  shown: a.getClientRects().length > 0 && getComputedStyle(a).display !== 'none' && getComputedStyle(a).visibility !== 'hidden'}))"""


# a sandbox flag that would let the overlay's page reach past the Live page: a new window, the top page, a form or a
# dialog
_ESCAPING_FLAGS = {"allow-popups", "allow-popups-to-escape-sandbox", "allow-top-navigation",
                   "allow-top-navigation-by-user-activation", "allow-top-navigation-to-custom-protocols", "allow-forms",
                   "allow-modals"}


def _assert_confined(ov: dict) -> None:
    """The overlay frame is sandboxed, keeps its own origin (the Live page relays its theme and language into it) and
    has no flag that reaches past the Live page."""
    flags = set((ov["sandbox"] or "").split())
    assert ov["sandbox"] is not None and {"allow-scripts", "allow-same-origin"} <= flags, ov
    assert not flags & _ESCAPING_FLAGS, ov


def _wait_overlay(frame, url_part: str) -> dict:
    """Waits until the overlay shows the audit page of ``url_part`` with its own Back control; returns its state."""
    frame.wait_for_function("(u) => { const s = window.OSOpticsInspect.state(); return s.open && s.attached "
                            "&& s.url.indexOf(u) >= 0; }", arg=url_part, timeout=30000)
    frame.wait_for_function("() => { const f = document.querySelector('#inspect iframe'); const d = f && f.contentDocument;"
                            " return d && !d.documentElement.hasAttribute('data-host-pending'); }", timeout=10000)
    return frame.evaluate(_OVERLAY_JS)


def _settled(frame) -> dict:
    """The Live page's state once its camera has come to rest (two reads half a second apart agree)."""
    last = frame.evaluate(_STATE_JS)
    for _ in range(40):
        frame.wait_for_timeout(500)
        now = frame.evaluate(_STATE_JS)
        if now == last:
            return now
        last = now
    raise AssertionError(("the Live page never came to rest", last))


#: how far the camera's eye may end from where it was (the eye is rounded to 0.1 and a settled orbit can rest one
#: rounding step away: -903.2 against -903.1), far below anything a viewer would see as a moved camera
EYE_TOLERANCE = 0.5


def _assert_same(before: dict, frame, where: str) -> None:
    after = _settled(frame)
    eyes = before.get("eye"), after.get("eye")
    if all(isinstance(e, list) and len(e) == 3 for e in eyes):
        assert all(abs(a - b) <= EYE_TOLERANCE for a, b in zip(*eyes)), (where, "the camera moved", eyes)
        before, after = {**before, "eye": None}, {**after, "eye": None}
    assert after == before, (where, before, after)


def _shot(page, path: Path) -> None:
    page.wait_for_timeout(300)
    page.screenshot(path=str(path), full_page=False)
    assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_inspect_opens_inside_the_embedded_live_page_and_back_returns_to_it_unchanged(tmp_path):
    """Embedded in a workbench frame without popups: every Inspect action opens the audit page inside the Live page
    (a same-origin overlay frame, sandboxed, of this Viewer's /audit URL: nothing secret in it), its Back control and
    Escape close it, and the Live page is the same document with the same selection, camera, AUTO, open trees and
    authentication afterwards; the workbench's frame never reloads. The overlay follows the host's theme and language
    (EN/zh-CN, light/dark: full-window screenshots). No link has a target, nothing opens a new page, links to other
    sites are not shown, and a bundled example's "Back to your project" still works around it."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    fx = _fixture(tmp_path)
    shots = vb._screenshot_dir(tmp_path)
    wb_port = _workbench_port()
    parent = f"http://127.0.0.1:{wb_port}"
    with _viewer(fx["channel"], fx["workspace"], parents=(parent,)) as (server, config), \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US", color_scheme="light")
            popups: list[str] = []
            errors: list[str] = []
            with _workbench_at(server.url + "?camera=wide", wb_port, sandbox=True):
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                ctx.on("page", lambda p: popups.append(p.url))   # any page from here on is one the frame opened
                page.on("popup", lambda p: popups.append(p.url))
                page.goto(parent + "/parent.html", wait_until="load")
                frame = vb._viewer_frame(page, server.url.rstrip("/"))
                assert frame is not None
                frame.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
                frame.wait_for_function("() => window.__osOpticsEmbed && window.__osOpticsEmbed.instanceId()",
                                        timeout=10000)
                page.evaluate("m => window.toViewer(m)", vb._challenge(vb._nonce(), config.instance_id))
                page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.ready')",
                                       timeout=10000)
                ready = page.evaluate("() => window.__msgs.find(m => m.data.type === 'os-optics.ready').data")
                assert {"examples", "layout"} <= set(ready["capabilities"]), ready
                assert ready["layout"] == frame.evaluate(
                    "() => document.documentElement.getAttribute('data-os-optics-layout')"), ready
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "light"})
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "en"})
                frame.wait_for_function("() => window.OSOPrefs.theme.hostValue() === 'light' "
                                        "&& window.OSOPrefs.locale.hostValue() === 'en'", timeout=5000)
                frame.wait_for_function("() => window.OSOpticsTree.state().enabled && window.OSOpticsTree.state().nodes > 0",
                                        timeout=20000)
                vb._wait_atts(frame, "L.isCurrent(A['alpha/1']) && A['" + fx["beta"] + "'] && A['" + fx["beta"]
                              + "'].nodeId")
                loads = page.evaluate("() => window.__loads")

                # no link leaves the workbench: none has a target, the other sites' links are not shown at all
                for a in frame.evaluate(_LINKS_JS):
                    assert a["target"] is None, a
                    if a["shown"] and a["href"]:
                        assert not re.match(r"^[a-z][a-z0-9+.-]*:", a["href"]), a
                assert not frame.evaluate("() => Array.from(document.querySelectorAll('#brand a')).some(a => "
                                          "a.getClientRects().length > 0)")

                # a state of the Live page to keep: case alpha held, the wide camera, the design tree open on m02
                frame.evaluate("() => { window.__inspectMarker = 'live-doc'; window.__live.hold('alpha'); "
                               "window.__live.setCamera('wide'); }")
                frame.click("#treebtn")
                frame.wait_for_function("() => !document.getElementById('dtree').hidden", timeout=5000)
                frame.click(f"#dtree [data-node='{fx['m02']}'] .vt-line")
                frame.wait_for_function("(id) => { const a = document.querySelector('#dtree .dt-open'); "
                                        "return a && a.getAttribute('href') === '/audit?node=' + id "
                                        "&& document.querySelectorAll('#dtree .dt-d-acts a.vt-audit').length > 0; }",
                                        arg=fx["m02"], timeout=30000)
                before = _settled(frame)
                assert (before["marker"], before["treeOpen"], before["treeSelected"], before["auto"], before["camera"],
                        before["authed"]) == ("live-doc", True, fx["m02"], False, "wide", True), before
                for a in frame.evaluate(_LINKS_JS):
                    if "vt-audit" in a["cls"] or "dt-open" in a["cls"]:
                        assert a["inspect"] and a["target"] is None and a["href"].startswith("/audit?"), a

                # 1. the tree detail's Inspect: the audit page of m02 inside the page, with its own Back control
                frame.click("#dtree .dt-open")
                ov = _wait_overlay(frame, "node=" + fx["m02"])
                assert ov["frameUrl"] == "/audit?node=" + fx["m02"], ov
                _assert_confined(ov)
                assert ov["shown"] and ov["appInert"] and not ov["barShown"], ov
                assert ov["rect"] == [0, 0, ov["view"][0], ov["view"][1]], ov
                back_en = ov["back"]
                assert back_en and back_en.strip() and ov["backHit"], ov
                assert (ov["frameTheme"], ov["frameLang"], ov["frameShown"]) == ("light", "en", "visible"), ov
                assert ov["frameOffsite"] == 0, ov
                _shot(page, shots / "inspect-embedded-en-light.png")
                # the host switches theme, then language: the overlay's page follows in place
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "dark"})
                frame.wait_for_function("() => { const d = document.querySelector('#inspect iframe').contentDocument; "
                                        "return d.documentElement.getAttribute('data-os-optics-theme') === 'dark'; }",
                                        timeout=5000)
                _shot(page, shots / "inspect-embedded-en-dark.png")
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "zh-CN"})
                frame.wait_for_function("(en) => { const d = document.querySelector('#inspect iframe').contentDocument; "
                                        "const b = d.getElementById('btn-back-live'); "
                                        "return d.documentElement.getAttribute('lang') === 'zh-CN' && b "
                                        "&& b.textContent.trim() && b.textContent !== en; }", arg=back_en, timeout=5000)
                ov = frame.evaluate(_OVERLAY_JS)
                assert (ov["frameTheme"], ov["frameLang"], ov["theme"], ov["lang"]) == ("dark", "zh-CN", "dark", "zh-CN"), ov
                # the Back control is in Chinese now: the page's own label, not the English one
                assert ov["back"] != back_en and re.search(r"[\u4e00-\u9fff]", ov["back"]), ov
                _shot(page, shots / "inspect-embedded-zh-CN-dark.png")
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "light"})
                frame.wait_for_function("() => { const d = document.querySelector('#inspect iframe').contentDocument; "
                                        "return d.documentElement.getAttribute('data-os-optics-theme') === 'light'; }",
                                        timeout=5000)
                _shot(page, shots / "inspect-embedded-zh-CN-light.png")
                # its Back control (inside the frame): the overlay closes, the Live page is as it was
                inner = next(f for f in frame.child_frames if "/audit" in f.url)
                inner.click("#btn-back-live")
                frame.wait_for_function("() => !window.OSOpticsInspect.isOpen() && !document.querySelector('#inspect iframe')",
                                        timeout=5000)
                _assert_same(before, frame, "tree detail Inspect, Back")
                assert frame.evaluate("() => document.activeElement && document.activeElement.className") == "dt-open"
                # the tree draws its detail again whenever it reads the tree: the keyboard stays on the Inspect link
                frame.evaluate("() => { window.__treeRedraws = 0; const d = document.querySelector('#dtree .dt-d-acts');"
                               " new MutationObserver(() => { window.__treeRedraws++; })"
                               ".observe(d.parentNode, { childList: true, subtree: true });"
                               " window.OSOpticsTree.connected(); }")
                frame.wait_for_function("() => window.__treeRedraws > 0", timeout=10000)
                frame.wait_for_timeout(500)
                assert frame.evaluate("() => document.activeElement && document.activeElement.className") == "dt-open"
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "en"})
                frame.wait_for_function("() => document.documentElement.getAttribute('lang') === 'en'", timeout=5000)

                # 2. the detail's attempt link: Escape inside the overlay's page closes it
                frame.click("#dtree .dt-d-acts a.vt-audit")
                _wait_overlay(frame, "stream=" + fx["beta"].replace("/", "%2F"))
                inner = next(f for f in frame.child_frames if "/audit" in f.url)
                inner.focus("#btn-back-live")
                inner.press("#btn-back-live", "Escape")
                frame.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)
                _assert_same(before, frame, "attempt link, Escape in the frame")

                # 3. a design-tree row's link, opened with the keyboard
                frame.focus(f"#dtree [data-node='{fx['m02']}'] a.vt-audit")
                page.keyboard.press("Enter")
                _wait_overlay(frame, "node=" + fx["m02"])
                inner = next(f for f in frame.child_frames if "/audit" in f.url)
                inner.click("#btn-back-live")
                frame.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)
                _assert_same(before, frame, "tree row link, keyboard")

                # 4. a modified click opens it here as well; a middle click opens nothing (never a new window)
                frame.click("#dtree .dt-open", modifiers=["Control"])
                _wait_overlay(frame, "node=")
                frame.evaluate("() => window.OSOpticsInspect.close()")
                frame.click("#dtree .dt-open", button="middle")
                frame.wait_for_timeout(500)
                assert not frame.evaluate("() => window.OSOpticsInspect.isOpen()")

                # 5. an audit page that never takes over (here an error answer): the overlay keeps its own bar, whose
                # Back control and Escape (on the Live side) close it
                ctx.route("**/audit?node=*", lambda route: route.fulfill(
                    status=404, content_type="application/json",
                    body='{"error": {"code": "NOT_FOUND", "message": "stand-in"}}'))
                frame.click("#dtree .dt-open")
                frame.wait_for_function("() => { const f = document.querySelector('#inspect iframe'); "
                                        "return window.OSOpticsInspect.isOpen() && f && f.contentDocument "
                                        "&& f.contentDocument.readyState === 'complete' "
                                        "&& f.contentDocument.body.textContent.indexOf('stand-in') >= 0; }", timeout=10000)
                ov = frame.evaluate(_OVERLAY_JS)
                # the overlay's own bar: the same Back control as the audit page's, in the same language
                assert ov["barShown"] and ov["barBack"] == back_en and not ov["state"]["attached"], ov
                _shot(page, shots / "inspect-embedded-en-light-own-bar.png")
                # Escape with the keyboard in that document (not an audit page: nothing of the Kit's listens there)
                # closes it too
                inner = next(f for f in frame.child_frames if "/audit" in f.url)
                inner.click("body", position={"x": 30, "y": 12})
                assert frame.evaluate("() => document.activeElement === document.querySelector('#inspect iframe')")
                page.keyboard.press("Escape")
                frame.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)
                _assert_same(before, frame, "Escape in an error answer")
                frame.click("#dtree .dt-open")
                frame.wait_for_function("() => { const f = document.querySelector('#inspect iframe'); "
                                        "return window.OSOpticsInspect.isOpen() && f && f.contentDocument "
                                        "&& f.contentDocument.readyState === 'complete' "
                                        "&& f.contentDocument.body.textContent.indexOf('stand-in') >= 0; }", timeout=10000)
                frame.click("#inspect .oi-back")
                frame.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)
                _assert_same(before, frame, "the overlay's own Back")
                frame.click("#dtree .dt-open")
                frame.wait_for_function("() => window.OSOpticsInspect.isOpen()", timeout=5000)
                assert frame.evaluate("() => document.activeElement.className").startswith("oi-back")
                page.keyboard.press("Escape")
                frame.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)
                _assert_same(before, frame, "Escape on the Live side")
                ctx.unroute("**/audit?node=*")

                # 6. the host's insets: the overlay stays inside them
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.insets", "v": 1, "top": 40, "right": 12,
                                                          "bottom": 8, "left": 0})
                frame.wait_for_function("() => getComputedStyle(document.documentElement)"
                                        ".getPropertyValue('--os-optics-inset-top').trim() === '40px'", timeout=5000)
                frame.click("#dtree .dt-open")
                ov = _wait_overlay(frame, "node=")
                assert ov["rect"] == [0, 40, ov["view"][0] - 12, ov["view"][1] - 48], ov
                frame.evaluate("() => window.OSOpticsInspect.close()")
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.insets", "v": 1, "top": 0, "right": 0,
                                                          "bottom": 0, "left": 0})
                before = _settled(frame)

                # 7. the version tree of case beta: its attempt link and its design-tree node link
                frame.evaluate("(k) => window.__live.hold(k.split('/')[0])", fx["beta"])
                frame.click("#tabs-track .tabw:has(.tab.on) .vt-toggle")
                frame.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=5000)
                before_v = _settled(frame)
                assert before_v["vtreeOpen"] and before_v["featured"] == "beta", before_v
                for a in frame.evaluate(_LINKS_JS):
                    if "vt-audit" in a["cls"]:
                        assert a["inspect"] and a["target"] is None, a
                frame.click(f"#vtree a.vt-audit[data-f='u:{fx['beta']}']")
                _wait_overlay(frame, "stream=" + fx["beta"].replace("/", "%2F"))
                inner = next(f for f in frame.child_frames if "/audit" in f.url)
                inner.click("#btn-back-live")
                frame.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)
                _assert_same(before_v, frame, "version-tree attempt link")
                frame.click(f"#vtree a.vt-node[data-f='n:{fx['beta']}']")
                _wait_overlay(frame, "node=" + fx["m02"])
                inner = next(f for f in frame.child_frames if "/audit" in f.url)
                inner.click("#btn-back-live")
                frame.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)
                assert frame.evaluate("() => window.OSOpticsTree.state().selected") == fx["m02"]

                # 8. keyboard A: what is on air, inside the page
                frame.evaluate("() => { document.activeElement && document.activeElement.blur(); }")
                frame.click("#stage", position={"x": 600, "y": 400})
                state_a = _settled(frame)
                page.keyboard.press("a")
                ov = _wait_overlay(frame, "/audit")
                assert ov["frameUrl"] == ("/audit?stream=" + state_a["attempt"].replace("/", "%2F")
                                          if state_a["attempt"] else "/audit"), (ov, state_a)
                inner = next(f for f in frame.child_frames if "/audit" in f.url)
                inner.press("body", "Escape")
                frame.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)
                _assert_same(state_a, frame, "keyboard A")

                # 9. the host's selection: a context alone keeps the overlay, a node of the project's own closes it
                page.keyboard.press("a")
                frame.wait_for_function("() => window.OSOpticsInspect.isOpen()", timeout=5000)
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.select", "v": 1, "branch": "main",
                                                          "context": "/ws"})
                frame.wait_for_timeout(400)
                assert frame.evaluate("() => window.OSOpticsInspect.isOpen()")
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.select", "v": 1, "node_id": fx["m02"]})
                frame.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)

                # 10. a bundled example from the host: its "Back to your project" still returns to the project, and an
                # example shown while the overlay is open takes the stage from it
                page.keyboard.press("a")
                frame.wait_for_function("() => window.OSOpticsInspect.isOpen()", timeout=5000)
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.example.show", "v": 1})
                frame.wait_for_function("() => window.__live.example.state().state === 'shown'", timeout=60000)
                assert not frame.evaluate("() => window.OSOpticsInspect.isOpen()")
                frame.click("#example-bar .ex-back")
                frame.wait_for_function("() => window.__live.example.state().state === 'off'", timeout=5000)

                # the workbench's frame never reloaded, nothing opened a new page, nothing failed
                assert page.evaluate("() => window.__loads") == loads
                assert frame.evaluate("() => window.__inspectMarker") == "live-doc"
                assert frame.evaluate("() => window.__osOpticsEmbed.authenticated()") is True
                assert popups == [] and len(ctx.pages) == 1, (popups, [p.url for p in ctx.pages])
                assert not errors, errors
            ctx.close()
        finally:
            browser.close()


@contextlib.contextmanager
def _workbench_at(viewer_url: str, port: int, *, sandbox: bool):
    """``_workbench`` on a given port (the Viewer's approved parent origin names it)."""
    parts = viewer_url.split("/")
    origin = "/".join(parts[:3])
    body = _PARENT_HTML.format(viewer_url=viewer_url, viewer_origin=origin,
                               sandbox='sandbox="allow-scripts allow-same-origin"' if sandbox else "").encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path.split("?")[0] != "/parent.html":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        httpd.shutdown()
        httpd.server_close()


def _open_embedded(ctx, server, config, wb_port: int, *, authenticate: bool = True):
    """The workbench page framing the Live page (authenticated unless told otherwise): (page, Live frame, errors)."""
    errors: list[str] = []
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"http://127.0.0.1:{wb_port}/parent.html", wait_until="load")
    frame = vb._viewer_frame(page, server.url.rstrip("/"))
    assert frame is not None
    frame.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
    frame.wait_for_function("() => window.__osOpticsEmbed && window.__osOpticsEmbed.instanceId()", timeout=10000)
    if authenticate:
        page.evaluate("m => window.toViewer(m)", vb._challenge(vb._nonce(), config.instance_id))
        page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.ready')",
                               timeout=10000)
    return page, frame, errors


def test_no_inspect_link_opens_a_window_even_where_the_frame_could(tmp_path):
    """Framed WITHOUT a sandbox (a frame that may open windows): every kind of Inspect link (tree row, tree detail, the
    detail's attempt link, the version tree's attempt and node links) still opens inside the Live page and no new page
    ever appears; the links to other sites are gone from the page (a scripted click on one opens nothing)."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    fx = _fixture(tmp_path)
    wb_port = _workbench_port()
    with _viewer(fx["channel"], fx["workspace"], parents=(f"http://127.0.0.1:{wb_port}",)) as (server, config), \
            _workbench_at(server.url + "?camera=wide", wb_port, sandbox=False), sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US")
            page, frame, errors = _open_embedded(ctx, server, config, wb_port)
            popups: list[str] = []
            ctx.on("page", lambda p: popups.append(p.url))
            frame.wait_for_function("() => window.OSOpticsTree.state().enabled && window.OSOpticsTree.state().nodes > 0",
                                    timeout=20000)
            vb._wait_atts(frame, "A['" + fx["beta"] + "'] && A['" + fx["beta"] + "'].nodeId")
            opened = []

            def inspect(selector: str, url_part: str) -> None:
                frame.click(selector)
                frame.wait_for_function("(u) => { const s = window.OSOpticsInspect.state(); "
                                        "return s.open && s.url.indexOf(u) >= 0; }", arg=url_part, timeout=10000)
                opened.append(frame.evaluate("() => window.OSOpticsInspect.url()"))
                frame.evaluate("() => window.OSOpticsInspect.close()")

            frame.click("#treebtn")
            frame.wait_for_function("() => !document.getElementById('dtree').hidden", timeout=5000)
            inspect(f"#dtree [data-node='{fx['m02']}'] a.vt-audit", "node=" + fx["m02"])
            frame.click(f"#dtree [data-node='{fx['m02']}'] .vt-line")
            frame.wait_for_function("() => document.querySelectorAll('#dtree .dt-d-acts a.vt-audit').length > 0",
                                    timeout=30000)
            inspect("#dtree .dt-open", "node=" + fx["m02"])
            inspect("#dtree .dt-d-acts a.vt-audit", "stream=")
            frame.evaluate("(k) => window.__live.hold(k.split('/')[0])", fx["beta"])
            frame.click("#tabs-track .tabw:has(.tab.on) .vt-toggle")
            frame.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=5000)
            inspect(f"#vtree a.vt-audit[data-f='u:{fx['beta']}']", "stream=")
            inspect(f"#vtree a.vt-node[data-f='n:{fx['beta']}']", "node=" + fx["m02"])
            assert len(opened) == 5, opened
            frame.evaluate("() => document.querySelectorAll('#brand a').forEach(a => a.click())")
            frame.wait_for_timeout(800)
            assert popups == [] and len(ctx.pages) == 1, (popups, [p.url for p in ctx.pages])
            assert not errors, errors
            ctx.close()
        finally:
            browser.close()


def test_standalone_links_keep_their_new_tab_and_keyboard_a_opens_inside(tmp_path):
    """Standalone (a browser tab of its own): the Inspect links still open the audit page in a new tab (no opener),
    whose Escape still leads to the Live page; keyboard A opens the audit page inside the page, in the page's own
    theme (here the system's dark), with its Back control, and Back finds the page as it was. The audit page keeps what
    it can do in a tab of its own: its 3D view's Save PNG downloads the picture from inside the overlay as it does from
    the audit page's own tab, and Escape with the keyboard in that 3D view closes the overlay. Screenshot: full
    window."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    fx = _fixture(tmp_path)
    shots = vb._screenshot_dir(tmp_path)
    with _viewer(fx["channel"], fx["workspace"], parents=None) as (server, _config), sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US", color_scheme="dark",
                                      accept_downloads=True)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            # the audit page in a tab of its own: its 3D view saves a PNG
            page.goto(server.url + "audit?node=" + fx["m02"], wait_until="domcontentloaded")
            direct = _save_png(page, page.main_frame)
            assert direct.endswith(".png"), direct

            page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
            page.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
            assert page.evaluate("() => window.OSOpticsInspect.embedded()") is False
            page.wait_for_function("() => window.OSOpticsTree.state().enabled && window.OSOpticsTree.state().nodes > 0",
                                   timeout=20000)
            page.click("#treebtn")
            page.wait_for_function("() => !document.getElementById('dtree').hidden", timeout=5000)
            page.click(f"#dtree [data-node='{fx['m02']}'] .vt-line")
            page.wait_for_function("() => !!document.querySelector('#dtree .dt-open')", timeout=30000)
            link = page.evaluate("() => { const a = document.querySelector('#dtree .dt-open'); "
                                 "return [a.getAttribute('href'), a.target, a.rel]; }")
            assert link[0] == "/audit?node=" + fx["m02"] and link[1] == "_blank" and "noopener" in link[2].split(), link
            with ctx.expect_page(timeout=10000) as opened:
                page.click("#dtree .dt-open")
            tab = opened.value
            tab.wait_for_load_state("domcontentloaded")
            assert tab.url == server.url + "audit?node=" + fx["m02"], tab.url
            assert tab.evaluate("() => window.opener") is None
            tab.wait_for_function("() => document.getElementById('app-title').textContent.length > 0", timeout=10000)
            assert tab.evaluate("() => document.getElementById('btn-back-live')") is None
            tab.keyboard.press("Escape")
            tab.wait_for_url(server.url, timeout=10000)
            tab.close()
            assert not page.evaluate("() => window.OSOpticsInspect.isOpen()")

            page.evaluate("() => { window.__inspectMarker = 'live-doc'; }")
            page.mouse.click(640, 420)
            before = _settled(page)
            page.keyboard.press("a")
            ov = _wait_overlay(page, "/audit")
            assert (ov["frameTheme"], ov["theme"]) == ("dark", "dark") and ov["back"] and ov["back"].strip(), ov
            assert ov["backHit"] and not ov["barShown"], ov
            _assert_confined(ov)
            _shot(page, shots / "inspect-standalone-en-dark.png")
            inner = next(f for f in page.main_frame.child_frames if "/audit" in f.url)
            inner.click("#btn-back-live")
            page.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)
            _assert_same(before, page, "standalone keyboard A, Back")

            # the overlay of a node: the audit page's Save PNG downloads as in its own tab; Escape in the 3D view
            # (a document of its own, two frames down) closes the overlay
            page.evaluate("(id) => window.OSOpticsInspect.open('/audit?node=' + id)", fx["m02"])
            _wait_overlay(page, "node=" + fx["m02"])
            inner = next(f for f in page.main_frame.child_frames if "/audit" in f.url)
            assert _save_png(page, inner) == direct
            engine = _engine_frame(inner)
            engine.click("canvas", position={"x": 40, "y": 40})
            page.keyboard.press("Escape")
            page.wait_for_function("() => !window.OSOpticsInspect.isOpen()", timeout=5000)
            assert len(ctx.pages) == 1
            assert not errors, errors
            ctx.close()
        finally:
            browser.close()


def _engine_frame(audit):
    """The audit page's visible 3D view (an engine frame), once it shows its Save PNG control."""
    for _ in range(60):
        for f in audit.child_frames:
            if "/engine-view/" in f.url:
                with contextlib.suppress(Exception):
                    if f.get_by_role("button", name="Save PNG").first.is_visible():
                        return f
        audit.page.wait_for_timeout(500)
    raise AssertionError(("no 3D view with Save PNG", [f.url for f in audit.child_frames]))


def _save_png(page, audit) -> str:
    """Clicks the audit page's 3D view's Save PNG; the file name of the download it gives."""
    engine = _engine_frame(audit)
    with page.expect_download(timeout=10000) as download:
        engine.get_by_role("button", name="Save PNG").first.click()
    return download.value.suggested_filename


def test_the_bridge_takes_the_hosts_layout_only_after_the_proof_and_only_on_the_live_page(tmp_path):
    """C4, the bridge's side: the Live page announces the "layout" capability (and its layout) in ready; os-optics.layout
    {layout} is taken only once the host is authenticated and only with a known layout: it sets
    <html data-os-optics-layout> and dispatches "os-optics:layout" {layout}. The classic page announces no such
    capability and ignores the message."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    channel.mkdir()
    wb_port = _workbench_port()
    layout = {"type": "os-optics.layout", "v": 1}
    with _viewer(channel, None, parents=(f"http://127.0.0.1:{wb_port}",)) as (server, config), \
            _workbench_at(server.url + "?camera=wide", wb_port, sandbox=True), sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US")
            page, frame, errors = _open_embedded(ctx, server, config, wb_port, authenticate=False)
            frame.evaluate("() => { window.__layouts = []; window.addEventListener('os-optics:layout', "
                           "e => window.__layouts.push(e.detail)); }")
            attr = "() => document.documentElement.getAttribute('data-os-optics-layout')"
            first = frame.evaluate(attr)
            other = "presentation" if first != "presentation" else "workspace"
            page.evaluate("m => window.toViewer(m)", {**layout, "layout": other})   # before the proof: ignored
            frame.wait_for_timeout(400)
            assert frame.evaluate(attr) == first and frame.evaluate("() => window.__layouts") == []
            page.evaluate("m => window.toViewer(m)", vb._challenge(vb._nonce(), config.instance_id))
            page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.ready')",
                                   timeout=10000)
            ready = page.evaluate("() => window.__msgs.find(m => m.data.type === 'os-optics.ready').data")
            assert "layout" in ready["capabilities"] and ready.get("layout") == first, ready
            page.evaluate("m => window.toViewer(m)", {**layout, "layout": "sideways"})
            page.evaluate("m => window.toViewer(m)", {**layout, "layout": other, "instance_id": "0" * 32})
            page.evaluate("m => window.toViewer(m)", {**layout, "layout": other})
            frame.wait_for_function("(v) => document.documentElement.getAttribute('data-os-optics-layout') === v",
                                    arg=other, timeout=5000)
            assert frame.evaluate("() => window.__layouts") == [{"layout": other}]
            page.evaluate("m => window.toViewer(m)", {**layout, "layout": first})
            frame.wait_for_function("(v) => document.documentElement.getAttribute('data-os-optics-layout') === v",
                                    arg=first, timeout=5000)
            assert frame.evaluate("() => window.__layouts") == [{"layout": other}, {"layout": first}]
            assert not errors, errors
            ctx.close()
        finally:
            browser.close()

    with vb._embedded_viewer(vb._LOOPBACK_PARENTS) as (server, descriptor), \
            vb._workbench_pages(server.url, lambda port: f"http://localhost:{port}/sibling.html") as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._open_workbench(browser, "http://127.0.0.1", port)
            frame = vb._viewer_frame(page, server.url.rstrip("/"))
            page.evaluate("m => window.toViewer(m)", vb._challenge(vb._nonce(), descriptor["instance_id"]))
            page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.ready')",
                                   timeout=10000)
            ready = page.evaluate("() => window.__msgs.find(m => m.data.type === 'os-optics.ready').data")
            assert "layout" not in ready.get("capabilities", []) and "layout" not in ready, ready
            before = frame.evaluate("() => document.documentElement.getAttribute('data-os-optics-layout')")
            page.evaluate("m => window.toViewer(m)", {**layout, "layout": "presentation"})
            page.wait_for_timeout(400)
            assert frame.evaluate("() => document.documentElement.getAttribute('data-os-optics-layout')") == before
            assert not errors, errors
        finally:
            browser.close()


# the parent-origin rule of embed.py and of the page bridge (embed-bridge.js) must agree: the bridge's own matcher
# (window.__osOpticsEmbed.matches, in a framed Viewer page) is run over the same table
_ORIGIN_TABLE = [
    (origin, patterns)
    for patterns in (("dsh-app://app",), ("dsh-app:",), ("http://127.0.0.1:*",), ("http://127.0.0.1:5173", "dsh-app://app"))
    for origin in ("dsh-app://app", "dsh-app://shell", "dsh-app://main", "dsh-app://appx", "dsh-app://app.evil",
                   "dsh-app://app:1234", "dsh-app://app/path", "dsh-app://user@app", "dsh-app://*", "dsh-other://app",
                   "dsh-app-evil://app", "http://app", "null", "file://", "dsh-app:", "DSH-APP://APP",
                   "http://127.0.0.1:5173", "http://127.0.0.1", "http://127.0.0.1:5174", "https://127.0.0.1:5173")
]


def test_the_bridge_and_the_server_match_parent_origins_alike():
    """Every origin of the table is admitted by the bridge's matcher exactly when ``embed.origin_allowed`` admits it;
    the exact ``dsh-app://app`` admits itself only (no sibling host, port, path, user, wildcard, other scheme, opaque or
    file origin), the older scheme source every ``dsh-app://<host>``."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.viewer import embed

    with vb._embedded_viewer(vb._LOOPBACK_PARENTS) as (server, _descriptor), \
            vb._workbench_pages(server.url, lambda port: f"http://localhost:{port}/sibling.html") as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._open_workbench(browser, "http://127.0.0.1", port)
            frame = vb._viewer_frame(page, server.url.rstrip("/"))
            assert frame is not None
            frame.wait_for_function("() => window.__osOpticsEmbed && typeof window.__osOpticsEmbed.matches === "
                                    "'function'", timeout=10000)
            got = frame.evaluate("(table) => table.map(([o, ps]) => ps.some(p => window.__osOpticsEmbed.matches(o, p)))",
                                 [[o, list(p)] for o, p in _ORIGIN_TABLE])
            assert not errors, errors
        finally:
            browser.close()
    want = [embed.origin_allowed(o, p) for o, p in _ORIGIN_TABLE]
    assert got == want, [(o, p, g, w) for (o, p), g, w in zip(_ORIGIN_TABLE, got, want) if g != w]
    exact = {o for o, p in _ORIGIN_TABLE if p == ("dsh-app://app",) and embed.origin_allowed(o, p)}
    assert exact == {"dsh-app://app"}, exact


# ------------------------------------------------------------------------------------------------ at the workbench's size
#: the Viewer's frame in the OS Optics workbench as measured in the desktop app (CSS px): beside the chat in a
#: 1280 x 792 window, and in a 1024 x 700 window (whose header wraps to two rows)
_PANES = ((554, 742), (298, 617))
#: the overlay's audit page as laid out: its width and its widest content, the 3D view's frame (filling what the
#: overlay leaves beside the scene's own header and footer) and the engine's canvas in it, its notices as read
_AUDIT_FIT_JS = """() => {
  const f = document.querySelector('#inspect iframe'), d = f.contentDocument, de = d.documentElement;
  const box = e => { const r = e.getBoundingClientRect(); return {w: r.width, h: r.height}; };
  const ef = d.querySelector('.engine-frame.active'), ed = ef && ef.contentDocument;
  const c = ed && ed.querySelector('canvas'), pane = d.querySelector('.viewport-pane');
  const wrap = d.querySelector('.viewport-frame-wrap');
  return {W: de.clientWidth, H: f.clientHeight, scrollW: de.scrollWidth, canvas: c ? box(c) : null, wrap: box(wrap),
          chrome: box(pane).h - box(wrap).h,
          notices: Array.from(d.querySelectorAll('#banner-notices .banner')).map(b => ({code: b.getAttribute('data-code'),
                                                                                       text: b.innerText}))}; }"""
#: the workbench's messages from the Viewer of a type
_MSGS_JS = "(t) => window.__msgs.filter(m => m.fromViewer && m.data.type === t).map(m => m.data)"
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._ ()-]{1,120}$")


def _engine_in(audit):
    """The audit page's visible 3D view (an engine frame) once it shows a canvas, in any language."""
    for _ in range(60):
        for f in audit.child_frames:
            if "/engine-view/" in f.url:
                with contextlib.suppress(Exception):
                    if f.evaluate("() => !!document.querySelector('canvas')"):
                        return f
        audit.page.wait_for_timeout(500)
    raise AssertionError(("no 3D view", [f.url for f in audit.child_frames]))


def _scene_fits(frame, audit) -> dict:
    """The overlay's audit page (read from the Live ``frame``) once its 3D view shows a canvas and the layout holds
    (two reads a quarter second apart agree)."""
    _engine_in(audit)
    last = None
    for _ in range(40):
        frame.wait_for_timeout(250)
        got = frame.evaluate(_AUDIT_FIT_JS)
        if got["canvas"] and got == last:
            return got
        last = got
    raise AssertionError(("the audit page's scene never settled", last))


def test_inspect_fits_the_workbench_pane_and_its_downloads_go_to_the_host(tmp_path):
    """At the sizes the OS Optics workbench gives the Viewer (beside its chat at a 1280 x 792 window, and at a
    1024 x 700 window), in a frame without downloads (sandbox ``allow-scripts allow-same-origin``):
      - Inspect's audit page fits the overlay: nothing is wider than the overlay (its header and values wrap); the 3D
        view's frame fills what the overlay leaves beside the scene's header and footer, and the engine's canvas in it
        keeps at least a 16:9 picture of its width (never a strip); a geometry preview's notices read as words in the
        page's language (English and Chinese), each with its exact code beside them;
      - the Live page's ready announces "download" and names the example os-optics.example.show opens (the Viewer's
        default of /api/examples); the 3D view's Save PNG inside the overlay is not a download of the frame (the
        workbench's frame has none) but os-optics.download to the workbench: a safe file name, image/png, the PNG's
        bytes; a name or type the host does not take, or a file over the limit, is not sent (a Blob judged at once; a
        blob: URL found not to be such a file after it is read falls back to the caller's own download).
    Full-window screenshots of each size."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright
    import base64
    import urllib.request

    fx = _fixture(tmp_path)
    shots = vb._screenshot_dir(tmp_path)
    wb_port = _workbench_port()
    with _viewer(fx["channel"], fx["workspace"], parents=(f"http://127.0.0.1:{wb_port}",)) as (server, config), \
            _workbench_at(server.url + "?camera=wide", wb_port, sandbox=True), sync_playwright() as playwright:
        with urllib.request.urlopen(server.url + "api/examples", timeout=10) as answer:  # noqa: S310 - loopback
            listing = json.loads(answer.read())
        default = next(x for x in listing["examples"] if x["name"] == listing["default"])
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for (w, h), (theme, locale) in zip(_PANES, (("light", "en"), ("dark", "zh-CN"))):
                where = f"{w}x{h} {theme} {locale}"
                ctx = browser.new_context(viewport={"width": w, "height": h}, locale="en-US", accept_downloads=True)
                downloads: list[str] = []
                page, frame, errors = _open_embedded(ctx, server, config, wb_port)
                page.on("download", lambda d: downloads.append(d.suggested_filename))
                ready = page.evaluate("() => window.__msgs.find(m => m.data.type === 'os-optics.ready').data")
                assert "download" in ready.get("capabilities", []), (where, ready)
                assert ready.get("example") == default, (where, ready, default)
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": theme})
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": locale})
                frame.wait_for_function("([t, l]) => window.OSOPrefs.theme.hostValue() === t "
                                        "&& window.OSOPrefs.locale.hostValue() === l", arg=[theme, locale], timeout=5000)
                vb._wait_atts(frame, "L.isCurrent(A['alpha/1'])")

                # the audit page of a design-tree node (a geometry preview) and of the attempt on air
                for url in ("/audit?node=" + fx["m02"], "/audit?stream=alpha%2F1"):
                    frame.evaluate("(u) => window.OSOpticsInspect.open(u)", url)
                    _wait_overlay(frame, url.split("?")[1])
                    inner = next(f for f in frame.child_frames if "/audit" in f.url)
                    fit = _scene_fits(frame, inner)
                    assert fit["scrollW"] <= fit["W"], (where, url, fit)
                    assert fit["wrap"]["h"] >= fit["H"] - fit["chrome"] - 1, (where, url, fit)
                    assert fit["canvas"]["h"] >= fit["canvas"]["w"] * 9 / 16 - 2, (where, url, fit)
                    if "node=" in url:
                        codes = {n["code"] for n in fit["notices"]}
                        assert {"GEOMETRY_PREVIEW_ONLY", "TREE_GEOMETRY_PREVIEW"} <= codes, (where, fit["notices"])
                        for n in fit["notices"]:
                            assert n["code"] in n["text"] and len(n["text"].replace(n["code"], "").split()) > 1, (where, n)
                            if locale == "zh-CN":
                                assert re.search(r"[一-鿿]", n["text"]), (where, n)
                        _shot(page, shots / f"inspect-pane-{w}x{h}-node-{locale}-{theme}.png")
                    else:
                        _shot(page, shots / f"inspect-pane-{w}x{h}-attempt-{locale}-{theme}.png")
                    frame.evaluate("() => window.OSOpticsInspect.close()")

                # Save PNG in the overlay's 3D view: to the host, not a download of the frame
                frame.evaluate("(u) => window.OSOpticsInspect.open(u)", "/audit?node=" + fx["m02"])
                _wait_overlay(frame, "node=")
                inner = next(f for f in frame.child_frames if "/audit" in f.url)
                _engine_in(inner).get_by_role("button", name=re.compile(r"PNG")).first.click()
                page.wait_for_function("() => window.__msgs.some(m => m.fromViewer "
                                       "&& m.data.type === 'os-optics.download')", timeout=10000)
                (sent,) = page.evaluate(_MSGS_JS, "os-optics.download")
                assert sent["v"] == 1 and sent["instance_id"] == config.instance_id, (where, sent["filename"])
                assert _SAFE_NAME.match(sent["filename"]) and sent["filename"].endswith(".png"), sent["filename"]
                assert sent["mime"] == "image/png", sent["mime"]
                png = base64.b64decode(sent["data"], validate=True)
                assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 1000, len(png)
                frame.evaluate("() => window.OSOpticsInspect.close()")

                # what the host is not sent: another name or type, a file over the limit; a plain text file is
                E = "window.__osOpticsEmbed"
                names = frame.evaluate(f"(ns) => ns.map(n => {E}.downloadName(n))",
                                       ["../../x/report (v2).csv", "a<b>|c:d.json", "x.exe", "noext", "." + "y" * 300 + ".txt"])
                for given, got in zip(("../../x/report (v2).csv", "a<b>|c:d.json"), names[:2]):
                    assert got and _SAFE_NAME.match(got) and got.rsplit(".", 1)[1] == given.rsplit(".", 1)[1], (given, got)
                assert names[0] == "report (v2).csv" and names[2] is None and names[3] is None, names
                assert names[4] and len(names[4]) <= 120 and names[4].endswith(".txt"), names[4]
                refused = frame.evaluate(f"""() => [
                    {E}.download({{filename: 'x.png', url: 'data:text/plain;base64,QUJD'}}),
                    {E}.download({{filename: 'x.exe', url: 'data:application/octet-stream;base64,QUJD'}}),
                    {E}.download({{filename: 'big.txt', url: 'data:text/plain;base64,' + 'QUJD'.repeat(25 * 1024 * 1024 / 3 + 4)}}),
                    {E}.download({{filename: 'x.txt', url: 'https://example.invalid/x.txt'}})]""")
                assert refused == [False, False, False, False], refused
                assert frame.evaluate(f"() => {E}.download({{filename: 'notes.txt', url: 'data:text/plain,a%20b'}})") is True
                page.wait_for_function("() => window.__msgs.filter(m => m.fromViewer "
                                       "&& m.data.type === 'os-optics.download').length === 2", timeout=10000)
                text = page.evaluate(_MSGS_JS, "os-optics.download")[1]
                assert (text["filename"], text["mime"], base64.b64decode(text["data"])) == ("notes.txt", "text/plain", b"a b")
                # a Blob is judged at once (its type, its size); a blob: URL, read after the click, that is not a file
                # the host takes calls the caller's fallback (its own download) instead of saving nothing in silence
                blobs = frame.evaluate(f"""async () => {{
                    const fell = [];
                    const r = [
                      {E}.download({{filename: 'x.png', blob: new Blob(['abc'], {{type: 'text/plain'}})}}),
                      {E}.download({{filename: 'big.txt',
                                     blob: new Blob([new Uint8Array(25 * 1024 * 1024 + 1)], {{type: 'text/plain'}})}}),
                      {E}.download({{filename: 'shot.png', url: URL.createObjectURL(new Blob(['abc'], {{type: 'text/plain'}})),
                                     fallback: () => fell.push('shot.png')}}),
                      {E}.download({{filename: 'table.csv', blob: new Blob(['a,b\\n'], {{type: 'text/csv'}}),
                                     fallback: () => fell.push('table.csv')}})];
                    await new Promise(res => setTimeout(res, 800));
                    return {{r, fell}};
                }}""")
                assert blobs["r"] == [False, False, True, True] and blobs["fell"] == ["shot.png"], blobs
                page.wait_for_function("() => window.__msgs.filter(m => m.fromViewer "
                                       "&& m.data.type === 'os-optics.download').length === 3", timeout=10000)
                table = page.evaluate(_MSGS_JS, "os-optics.download")[2]
                assert (table["filename"], table["mime"]) == ("table.csv", "text/csv"), table["filename"]
                page.wait_for_timeout(500)
                assert len(page.evaluate(_MSGS_JS, "os-optics.download")) == 3
                assert downloads == [] and len(ctx.pages) == 1, downloads
                assert not errors, errors
                ctx.close()
        finally:
            browser.close()


#: the audit page's Engine codes as read: the power ledger's channels, where each traced branch ended, the targets' issues,
#: and the notices; the page's widest content
_CODES_JS = """() => { const all = q => Array.from(document.querySelectorAll(q)), text = e => (e ? e.innerText : '').trim();
  const pair = e => [text(e.querySelector('span')), text(e.querySelector('.channel-sub'))];
  return {ledger: all('#power-body .channel-cell').map(c => pair(c.querySelector('.channel-cell > div'))),
    ends: all('#branches-body tbody tr').map(r => pair(r.lastElementChild)),
    issues: all('#targets-body .subline').filter(e => e.querySelector('.channel-sub')).map(pair),
    notices: all('[data-code]').map(b => [b.getAttribute('data-code'), text(b)]),
    over: document.documentElement.scrollWidth - document.documentElement.clientWidth}; }"""


@requires_engine
def test_the_audit_page_words_the_engines_codes_and_keeps_them_exact(tmp_path):
    """The audit page of a lens whose surface reflections are not traced: every notice, every way the Engine books
    power or ends a path, and every target issue reads as words in English and in Chinese, with the exact code beside
    them, in a wide window and in the workbench's narrow pane. (The run's own codes, then every sink and path ending
    the Engine can record.)"""
    from os_optics.optics.rays import records

    from os_optics_kit.viewer import LocalViewerServer, ViewerSession, resolve_target

    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = vb._screenshot_dir(tmp_path)
    run = vb._engine_run(vb.ROOT / "cases" / "midwave-infrared-imager" / "project.json", tmp_path / "run")
    every: dict = {}

    def widen(route):
        """The page's snapshot, its ledger and branches naming every code of the Engine's when ``every`` asks for it."""
        answer = route.fetch()
        doc = answer.json()
        snap = doc.get("snapshot") or doc.get("last_valid_snapshot")
        if every and snap:
            snap["power_ledger"]["channels"] = [{"channel": k, "power_W": 1e-6, "fraction_of_input": 0.01} for k in every["sinks"]]
            branch = snap["branches"][0]
            snap["branches"] = [{**branch, "path_id": f"p{i}", "termination": k} for i, k in enumerate(every["ends"])]
            snap["targets"] = [{"target_id": "t", "metric": "TRANSMISSION", "assessment": "INDETERMINATE",
                                "issue_codes": ["BULK_LOSS_NOT_ESTABLISHED", "SOME_LATER_CODE"]}]
            snap["notices"] = [{"level": "warning", "code": c, "message": "Server words."} for c in
                               ("TREE_ARCHIVED_EVIDENCE", "INVALID_PROJECT", "SOME_LATER_CODE")]
            snap["project_check"] = {"checked": True, "ok": False, "error_code": "INVALID_PROJECT", "problems": ["p"]}
            snap["historical_run"] = {"run_dir": "run", "freshness_reasons": ["PROJECT_CHANGED"]}
        route.fulfill(response=answer, json=doc)

    def worded(pairs, locale):
        for words, code in pairs:
            assert re.fullmatch(r"[A-Z][A-Z0-9_]+", code) and words and words != code, (locale, words, code)
            assert bool(re.search(r"[\u4e00-\u9fff]", words)) == (locale == "zh-CN"), (locale, words, code)

    with ViewerSession(resolve_target(run), poll_interval=0.5) as session:
        session.load_initial()
        with LocalViewerServer(session, host="127.0.0.1", port=0) as server, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                for codes in ({}, {"sinks": list(records.SINK_KINDS), "ends": list(records.TERMINATION_SINKS)}):
                    every = codes
                    for locale, theme, width in (("en", "light", 1280), ("zh-CN", "dark", 298)):
                        page = browser.new_page(viewport={"width": width, "height": 900}, locale=locale, color_scheme=theme)
                        page.route("**/api/snapshot*", widen)
                        page.goto(server.url, wait_until="domcontentloaded")
                        page.wait_for_function("() => document.querySelectorAll('#branches-body tbody tr').length", timeout=30000)
                        got = page.evaluate(_CODES_JS)
                        worded(got["ledger"] + got["ends"], locale)
                        booked = {code for _words, code in got["ledger"]}
                        if every:
                            assert booked == set(every["sinks"]) and {c for _w, c in got["ends"]} == set(every["ends"])
                            assert got["issues"][0][1] == "BULK_LOSS_NOT_ESTABLISHED", got["issues"]
                            worded(got["issues"], locale)
                            words = dict(got["notices"])
                            assert "SOME_LATER_CODE" in words["SOME_LATER_CODE"] and "Server words." in words["SOME_LATER_CODE"]
                            assert all(k in v and "Server words." not in v for k, v in words.items()
                                       if k != "SOME_LATER_CODE"), words
                        else:
                            assert "UNTRACED_REFLECTION" in booked, booked
                            for code, text in got["notices"]:
                                assert code in text and len(text) > len(code) + 8, (locale, code, text)
                        if every:
                            # (the notice sends the reader to the problems in the source details: a heading they can read)
                            boxes = page.evaluate("() => [...document.querySelectorAll('.historical-box')].map(b => b.textContent)")
                            assert len(boxes) == 2 and ("Reasons" in boxes[0]) == ("Problems" in boxes[1]) == (locale == "en"), boxes
                        assert got["over"] <= 0, (locale, width, got["over"])
                        page.screenshot(path=str(shots / f"audit-codes-{'every' if every else 'run'}-{locale}-{theme}.png"),
                                        full_page=True)
                        page.close()

                # nothing to show yet: the page says so in its language, with the server's words and the code
                none = {"status": "error", "state_seq": 1, "revision": 0, "snapshot": None, "last_valid_snapshot": None,
                        "error": {"code": "PREVIEW_FAILED", "message": "server words in $&"}}
                for locale in ("en", "zh-CN"):
                    page = browser.new_page(viewport={"width": 298, "height": 900}, locale=locale)
                    page.route("**/api/snapshot*", lambda route: route.fulfill(json=none))
                    page.goto(server.url, wait_until="domcontentloaded")
                    page.wait_for_function("() => document.querySelector('#banner-error .banner-code')", timeout=15000)
                    text = page.inner_text("#banner-error")
                    assert "server words in $&" in text and "PREVIEW_FAILED" in text, (locale, text)
                    assert ("无法显示此结果" in text) == (locale == "zh-CN"), (locale, text)
                    page.close()
            finally:
                browser.close()
