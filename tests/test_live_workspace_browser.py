"""Real-browser checks of the Live page's two layouts: the engineering workspace (the default when the OS Optics
workbench embeds the page) and the presentation (the broadcast look, the default standalone).

Framed by a stand-in workbench (drawn to the host's documented toolbar metrics: its header, its sidebar and its docked
chat beside the Viewer's frame, or the frame across the whole window under the header), at the frame sizes the
workbench gives the Viewer at 1280 x 792 and 1400 x 860, at full window (1280 x 792, 1920 x 1080), at a narrow
1024 x 768 window and at device scale 2, in Dark and Light, English and Chinese, with three design cases (one named as
long as a case name may be) and with none at all:
  - the page opens (first paint) as the workspace; the host may switch it to the presentation and back
    (os-optics.layout, after its proof; the DOM event os-optics:layout), never stored;
  - the toolbar, the design cases' column, the result's column, the docked design tree, the diagnostics drawer and the
    stage's open cell never overlap and stay inside the frame and the host's insets;
  - no key label is cut (tab names, case names and agents, column titles, the result's title and project, the toolbar's
    controls, the open drawer's command rows and activity lanes), and every one reads at 4.5:1 on its surface;
  - the toolbar has the host's header height and padding, its controls the host's control height, radius and type;
  - the docked design tree stays open while the stage is orbited, a tab picked or a column folded;
  - the first reveal waits for the host's layout as for its theme;
  - the stage's open cell is the largest region, larger than the presentation's open stage at the same size, and the
    camera frames the bench in it (the safe rect inside it, the bench's hardware on screen inside it);
  - no brand, no GitHub link, no web address, no link that leaves the workbench;
  - the diagnostics (commands, activity and rate, counts, the strands of light) are closed until asked for; the columns
    fold to rails and open again;
  - in Dark the optical table reads against its holes and against the page.
Standalone, the page stays the presentation (brand and links, the instrument deck, the strands of light), and a layout
event does not move it.

The ordinary run visits a part of the combinations of size, theme, language and case, with every value of each
(``_GRID`` and the sets after it); ``OS_OPTICS_KIT_VIEWER_SWEEP=full`` visits them all.

Full-window screenshots of the workbench go to ``$OS_OPTICS_KIT_SCREENSHOT_DIR/workspace`` (else the test's own folder).
Missing optional dependencies skip these checks locally unless ``OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1`` is set (as in
CI).
"""

from __future__ import annotations

import base64
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from tests import test_viewer_browser as vb

ROOT = vb.ROOT

# ------------------------------------------------------------------------------------------------ the stand-in workbench
#: the host's toolbar metrics as the OS Optics workbench documents them (Harness dsh-plugin-os-optics
#: src/client/styles.ts, "Metric" table): the stand-in workbench below is drawn to them, and the workspace's toolbar is
#: compared with it (not with numbers of its own)
_HOST = {"bar": 50, "bar_pad_block": 10, "bar_pad_inline": 20, "control": 28, "control_radius": 8, "control_font": 12}

# the OS Optics workbench's frame of the Viewer: its header over a sidebar, the chat and the Viewer's frame (the chat
# beside it), or over the frame alone (the chat floating or minimized); its surfaces and its compact controls in the
# host's tokens
_WORKBENCH_HTML = """<!doctype html><html class="{theme}"><head><meta charset="utf-8"><title>OS Optics workbench (test)</title>
<style>
:root {{ --bg: rgb(21,21,23); --l1: rgb(35,35,36); --fg: rgb(249,250,251); --bd: rgba(255,255,255,.16); }}
:root.light {{ --bg: #fff; --l1: #fff; --fg: rgb(15,17,21); --bd: rgba(0,0,0,.12); }}
html, body {{ margin: 0; height: 100%; }}
body {{ display: grid; grid-template-rows: {bar}px minmax(0, 1fr); background: var(--bg); color: var(--fg);
  font: 13px/20px -apple-system, "Segoe UI", "Noto Sans", sans-serif; }}
header {{ display: flex; align-items: center; gap: 8px; box-sizing: border-box; padding: {bar_pad_block}px {bar_pad_inline}px;
  border-bottom: 0.5px solid var(--bd); background: var(--l1); }}
.hbtn {{ box-sizing: border-box; height: {control}px; padding: 0 10px; border: 0; border-radius: {control_radius}px;
  box-shadow: inset 0 0 0 0.5px var(--bd); background: transparent; color: var(--fg); font: inherit;
  font-size: {control_font}px; line-height: 18px; }}
main {{ display: flex; min-height: 0; }}
nav {{ flex: 0 0 240px; border-right: 1px solid var(--bd); }}
#chat {{ flex: 1 1 auto; min-width: 0; border-right: 1px solid var(--bd); padding: 12px; }}
#viewer {{ display: block; flex: 0 0 auto; border: 0; height: 100%; }}
body.full nav, body.full #chat {{ display: none; }}
body.full #viewer {{ flex: 1 1 auto; }}
</style></head><body>
<header><span>OS Optics</span><button class="hbtn" id="host-ctl">Presentation</button></header>
<main><nav></nav><section id="chat">chat</section><iframe id="viewer" src="{viewer_url}"></iframe></main>
<script>
window.__msgs = []; window.__viewerLoaded = false;
const viewer = document.getElementById('viewer');
viewer.addEventListener('load', () => {{ window.__viewerLoaded = true; }});
window.addEventListener('message', e => {{
  window.__msgs.push({{data: e.data, origin: e.origin, fromViewer: e.source === viewer.contentWindow}});
}});
window.toViewer = msg => viewer.contentWindow.postMessage(msg, {viewer_origin!r});
// the frame's width (CSS px) beside the chat, or 0: across the window
window.setFrame = w => {{ document.body.classList.toggle('full', !w); viewer.style.width = w ? w + 'px' : ''; }};
window.setTheme = t => {{ document.documentElement.className = t; }};
</script></body></html>"""

#: (name, window width, window height, the Viewer frame's width beside the chat or 0 across the window, device scale)
_SIZES = (
    ("docked-1280", 1280, 792, 555, 1),
    ("docked-1400", 1400, 860, 675, 1),
    ("narrow-1024", 1024, 768, 440, 1),
    ("full-1280", 1280, 792, 0, 1),
    ("full-1920", 1920, 1080, 0, 1),
)
_SCALED = ("scaled-1280", 1280, 792, 555, 2)
#: Playwright's emulated device scale halves the width of a frame that runs in its own process, which the Viewer's
#: frame does (Origin-Agent-Cluster). A browser at a real scale of 2 does not. The tests that emulate one keep the frame
#: in the page's process.
_EMULATED_SCALE_ARGS = ["--disable-site-isolation-trials"]
_COMBOS = (("dark", "en"), ("light", "zh-CN"), ("light", "en"), ("dark", "zh-CN"))
def _longest_name() -> str:
    """A case name as long as ``live run --case-title`` takes (NAME_MAX characters), in words."""
    from os_optics_kit.live.capture import NAME_MAX

    words = "Achromatic doublet relay for 633 nm with a field stop and two baffles in the cell"
    return words[:NAME_MAX].rstrip()


#: the cases on air in the checks (a name at the longest a case name may be, a usual one) and one more case that only
#: has its tab and seat (three tabs in a narrow frame)
_STATES = (("lens", _longest_name(), "agent-lens-longname", "achromatic-imaging"),
           ("beam", "Beam Expander 10x Galilean", "eui-agent", "beam-expander"))
_EXTRA = (("lens2", "Second lens", "agent-c", "achromatic-imaging"),)

#: ((theme, language), the cases on air at each of _SIZES): the ordinary run has every size with each case, each theme
#: and each language
_GRID = vb._sweep(
    ((("dark", "en"), (("lens",), ("beam",), ("lens",), ("beam",), ("lens",))),
     (("light", "zh-CN"), (("beam",), ("lens",), ("beam",), ("lens",), ("beam",)))),
    tuple((combo, (("lens", "beam"),) * len(_SIZES)) for combo in _COMBOS))
#: the sizes where the drawer, the folds and the docked tree are opened: the ordinary run has each of the three once;
#: the last one of a session is also pressed outside the tree (a column at 1400, a strip at 1024)
_TOOL_SIZES = vb._sweep(
    {("dark", "en"): (_SIZES[0], _SIZES[1]), ("light", "zh-CN"): (_SIZES[2],)},
    {combo: (_SIZES[0], _SIZES[2]) + ((_SIZES[1],) if combo == _COMBOS[0] else ()) for combo in _COMBOS})
#: ((theme, language), cases) at device scale 2: the two pairs of theme and language the ordinary grid leaves out
_SCALED_GRID = vb._sweep(
    ((("dark", "zh-CN"), ("lens",)), (("light", "en"), ("beam",))),
    ((("dark", "zh-CN"), ("lens", "beam")), (("light", "en"), ("lens", "beam"))))
#: ((theme, language), sizes) without a design case: the ordinary run has every size once and both themes and languages.
#: docked-1280 in light and Chinese stays (a toolbar label read at 3.73:1 there)
_EMPTY_GRID = vb._sweep(
    ((("light", "zh-CN"), (_SIZES[0], _SIZES[2], _SIZES[4])), (("dark", "en"), (_SIZES[1], _SIZES[3], _SCALED))),
    tuple((combo, (*_SIZES, _SCALED) if combo == ("dark", "en") else _SIZES) for combo in _COMBOS))


@contextlib.contextmanager
def _workbench(viewer_url: str):
    """The stand-in workbench on its own loopback port (a light or dark page: /dark.html, /light.html)."""
    parts = urlsplit(viewer_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    pages = {f"/{t}.html": _WORKBENCH_HTML.format(theme=t, viewer_url=viewer_url, viewer_origin=origin, **_HOST).encode()
             for t in ("dark", "light")}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            body = pages.get(self.path.split("?")[0])
            if body is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()


@contextlib.contextmanager
def _viewer(channel: Path, *, tree: Path | None = None, home: Path | None = None):
    """A real ``view --live --embed`` server over ``channel`` (its own page, loaded at the top, is the standalone
    Viewer); yields the server and its embedding identity."""
    from os_optics_kit.viewer import LocalViewerServer, ViewerSession, embed, endpoint, resolve_target

    instance_id, secret = endpoint.new_identity()
    config = embed.EmbedConfig(instance_id=instance_id, workspace=str(tree or channel.parent), secret=secret,
                               parent_origins=vb._LOOPBACK_PARENTS)
    project = home or ROOT / "cases" / "achromatic-imaging" / "project.json"
    with ViewerSession(resolve_target(project), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0, live_channel=channel,
                               embed=config, tree=tree) as server:
            yield server, instance_id


def _cases_channel(tmp_path: Path, *, beam_project: Path | None = None) -> tuple[Path, Path]:
    """A design-tree workspace with a lens, a beam project and a second lens run into its Live channel (real Engine
    results), drawn on the bench."""
    ws = vb._tree_workspace(tmp_path)
    channel = ws / "channel"
    for key, title, agent, case in _STATES + _EXTRA:
        project = ROOT / "cases" / case / "project.json"
        if key == "beam" and beam_project is not None:
            project, title = beam_project, "Cylindrical light sheet"
        vb._live_run(channel, project, tmp_path / f"run-{key}", case=key,
                     case_title=title, agent=agent)
        vb._on_bench(channel, key)
    return ws, channel


# ------------------------------------------------------------------------------------------------ what the page shows
#: records the layout the page had at its first frame (before its first paint), for the frame and a top-level page
_FIRST_PAINT_JS = """(() => {
  requestAnimationFrame(() => {
    window.__firstPaint = {layout: document.documentElement.getAttribute('data-os-optics-layout'),
                           embedded: document.documentElement.getAttribute('data-os-optics-embedded')};
  });
})();"""

#: the regions of the page (CSS px boxes, null when not shown), the host's insets, the safe rect (fractions), the
#: workspace's state, the labels that must read whole (null: whole; else where they are cut), the links that are shown
_WS_JS = """() => {
  const q = s => document.querySelector(s), root = document.documentElement, L = window.__live;
  const shown = e => {
    if (!e) return false;
    for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
      const c = getComputedStyle(n);
      if (c.display === 'none' || c.visibility === 'hidden' || +c.opacity === 0) return false;
    }
    const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0;
  };
  const box = e => { const b = e.getBoundingClientRect(); return {x0: b.left, y0: b.top, x1: b.right, y1: b.bottom}; };
  const regions = {};
  for (const [k, s] of [['top', '#top'], ['seats', '#seats-dock'], ['results', '#results-dock'], ['tree', '#dtree'],
                        ['history', '#hist'], ['drawer', '#status'], ['stage', '#stage-cell']]) {
    const e = q(s); regions[k] = shown(e) ? box(e) : null;
  }
  // where a shown label is cut: by its own box (an ellipsis or a clip), by a clipping ancestor, or by the frame
  const cut = e => {
    const c = getComputedStyle(e), vertical = c.writingMode.indexOf('vertical') === 0;
    if (c.display !== 'inline' && (c.overflowX !== 'visible' || c.textOverflow === 'ellipsis')) {
      if (vertical ? e.scrollHeight > e.clientHeight + 1 : e.scrollWidth > e.clientWidth + 1) return 'own box';
    }
    const b = e.getBoundingClientRect();
    for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {
      const pc = getComputedStyle(p);
      if (pc.overflowX === 'visible' && pc.overflowY === 'visible') continue;
      const r = p.getBoundingClientRect();
      if (pc.overflowX !== 'visible' && (b.left < r.left - 1 || b.right > r.right + 1)) return 'x by ' + (p.id || p.className);
      if (pc.overflowY === 'hidden' && (b.top < r.top - 1 || b.bottom > r.bottom + 1)) return 'y by ' + (p.id || p.className);
    }
    if (b.left < -1 || b.right > innerWidth + 1 || b.top < -1 || b.bottom > innerHeight + 1) return 'the frame';
    return null;
  };
  const labels = [];
  // (a seat that says "last call" ends its name before the word: test_live_history_browser.py)
  document.querySelectorAll('.tab .label, .tab .who, .seat:not(.thinking) .seat-name, .seat:not(.thinking) .seat-who, '
                            + '.dock-t, .f-label, .f-proj, .f-seat, '
                            + '.top-end > *, .run .rl, .earlier, .hist-n, .hist-span').forEach(e => {
    if (!shown(e) || !e.textContent.trim()) return;
    labels.push({sel: e.id ? '#' + e.id : e.className, text: e.textContent.trim().slice(0, 60), cut: cut(e)});
  });
  // the diagnostics drawer, open: each command row the list shows whole (older rows leave at its bottom) reads whole
  // and no two rows overlap; the activity lanes' names as drawn (live-panels.js records them)
  const logRows = [];
  if (shown(q('#status'))) {
    const lb = q('#cmdlog').getBoundingClientRect();
    document.querySelectorAll('#cmdlog .lr').forEach(r => {
      const b = r.getBoundingClientRect();
      if (b.top < lb.top - 1 || b.bottom > lb.bottom + 1) return;
      logRows.push({y0: b.top, y1: b.bottom, h: b.height});
      r.querySelectorAll(':scope > span').forEach(e => {
        if (!shown(e) || !e.textContent.trim()) return;
        labels.push({sel: 'lr ' + e.className, text: e.textContent.trim().slice(0, 60), cut: cut(e)});
      });
    });
  }
  const traceNames = shown(q('#status')) && L.panels.traceNames ? L.panels.traceNames.slice() : [];
  // the toolbar's own metrics: its height and its controls' (height, corner radius, type size)
  const ctl = [...document.querySelectorAll('.top-end > button')].filter(shown).map(e => {
    const c = getComputedStyle(e), b = e.getBoundingClientRect();
    return {id: e.id, h: b.height, radius: parseFloat(c.borderTopLeftRadius), font: parseFloat(c.fontSize)};
  });
  const topCs = q('#top') ? getComputedStyle(q('#top')) : null;
  const toolbar = topCs ? {minH: parseFloat(topCs.minHeight), padBlock: parseFloat(topCs.paddingTop),
                           padInline: parseFloat(topCs.paddingLeft), controls: ctl} : null;
  // links shown on the page: none may leave it (another origin) while it is embedded
  const links = [...document.querySelectorAll('a[href]')].filter(shown).map(a => ({href: a.href, text: a.textContent.trim()}));
  const cs = getComputedStyle(root), ins = {};
  ['top', 'right', 'bottom', 'left'].forEach(k => { ins[k] = parseFloat(cs.getPropertyValue('--os-optics-inset-' + k)) || 0; });
  const W = innerWidth, H = innerHeight;
  // the presentation's open stage: right of the seats, left of the results, under the bar, above the deck
  const open = () => {
    const r = s => { const e = q(s); return shown(e) ? box(e) : null; };
    const seats = r('#seats'), results = r('#results'), top = r('#top'), deck = r('#status');
    const x0 = seats ? seats.x1 : 0, x1 = results ? results.x0 : W, y0 = top ? top.y1 : 0, y1 = deck ? deck.y0 : H;
    return {x0, y0, x1, y1};
  };
  return {layout: root.getAttribute('data-os-optics-layout'), theme: root.getAttribute('data-os-optics-theme'),
    lang: root.lang, W, H, dpr: devicePixelRatio, regions, labels, links, insets: ins, logRows, traceNames, toolbar,
    origin: location.origin,
    safe: L.safeRect(), ws: L.workspace.state(), presentationOpen: open(),
    brand: shown(q('#brand')), deck: shown(q('#status')), flows: shown(q('#flows')),
    diagBtn: shown(q('#diagbtn')) ? {text: q('#diagbtn').textContent, expanded: q('#diagbtn').getAttribute('aria-expanded')} : null,
    stored: Object.keys(localStorage).filter(k => /layout/i.test(k) || /layout/i.test(localStorage.getItem(k) || ''))};
}"""

#: the bench's hardware on screen (CSS px; visible or not), from the scene the stage drew (its bench marks)
_HARDWARE_JS = """() => {
  const L = window.__live, st = L.stage, m = st.model;
  if (!m) return null;
  return (m.benchMarks || []).map(v => { const s = st.toScreen(v); return [s.x, s.y, !!s.visible]; });
}"""

#: the texts on the workspace's surfaces with the colour they are drawn in (their alpha and the opacity they are drawn
#: at) over the surface under them (every background up the tree composed over the page's body), and their size
_TEXTS_JS = """() => {
  const shown = e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) { const c = getComputedStyle(n);
    if (c.display === 'none' || c.visibility === 'hidden') return false; } const b = e.getBoundingClientRect();
    return b.width > 0 && b.height > 0; };
  const rgba = s => { const m = s.match(/rgba?\\(([^)]+)\\)/); if (!m) return null;
    const p = m[1].split(/[ ,\\/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; };
  const under = e => {
    const layers = [];
    for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
      const c = rgba(getComputedStyle(n).backgroundColor); if (c && c[3] > 0) layers.push(c);
    }
    let bg = rgba(getComputedStyle(document.body).backgroundColor).slice(0, 3);
    for (let i = layers.length - 1; i >= 0; i--) { const [r, g, b, a] = layers[i]; bg = [r * a + bg[0] * (1 - a), g * a + bg[1] * (1 - a), b * a + bg[2] * (1 - a)]; }
    return bg;
  };
  const out = [];
  document.querySelectorAll('.tab .label, .seat-name, .seat-who, .run .rl, .dock-t, .f-label, .f-proj, .f-seat, '
                            + '.f-unit, .top-end > button, .dtree .vt-title, #status .dp-h span').forEach(e => {
    if (!shown(e) || !e.textContent.trim()) return;
    let opacity = 1;
    for (let n = e; n && n.nodeType === 1; n = n.parentElement) opacity *= +getComputedStyle(n).opacity;
    const c = getComputedStyle(e);
    out.push({sel: e.className || e.id, text: e.textContent.trim().slice(0, 40), color: c.color, opacity,
              under: under(e), size: parseFloat(c.fontSize), weight: +c.fontWeight});
  });
  return out;
}"""

#: the CIE L* quantiles of a screenshot's pixels inside a box (CSS px), decoded by the browser
_LSTAR_JS = """async ({png, box, scale}) => {
  const bytes = Uint8Array.from(atob(png), c => c.charCodeAt(0));
  const bmp = await createImageBitmap(new Blob([bytes], {type: 'image/png'}));
  const cv = new OffscreenCanvas(bmp.width, bmp.height), g = cv.getContext('2d', {willReadFrequently: true});
  g.drawImage(bmp, 0, 0);
  const d = g.getImageData(0, 0, bmp.width, bmp.height).data, W = bmp.width;
  const lin = c => { c /= 255; return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
  const lstar = i => { const y = 0.2126 * lin(d[i]) + 0.7152 * lin(d[i + 1]) + 0.0722 * lin(d[i + 2]);
    return y > 0.008856 ? 116 * Math.cbrt(y) - 16 : 903.3 * y; };
  const v = [];
  for (let y = Math.ceil(box.y0 * scale); y < Math.floor(box.y1 * scale); y += 2)
    for (let x = Math.ceil(box.x0 * scale); x < Math.floor(box.x1 * scale); x += 2) v.push(lstar((y * W + x) * 4));
  v.sort((a, b) => a - b);
  const q = f => v[Math.min(v.length - 1, Math.floor(f * v.length))];
  return {n: v.length, p02: q(0.02), p10: q(0.1), p50: q(0.5), p90: q(0.9)};
}"""

_TWO_FRAMES_JS = vb._TWO_FRAMES_JS
#: the camera at rest: it moved less than a thousandth of the HOME distance in 300 ms
_CAMERA_STILL_JS = """() => new Promise(res => { const L = window.__live, c = L.stage.camera.position, e0 = c.clone();
  setTimeout(() => res(c.distanceTo(e0) <= 1e-3 * (L.director.fitCur ? L.director.fitCur.D : 1)), 300); })"""


#: L* steps a dark table keeps: its plate over the page's backdrop, its holes under its plate (a difference of a few
#: L* units is plainly seen; the old dark floor sat within one or two of the backdrop)
_PLATE_STEP = 6.0
_HOLE_STEP = 4.0


def _lstar(css: str) -> float:
    """CIE L* of a computed CSS colour."""
    (rgb,) = vb._colors(css)
    y = vb._luminance(rgb)
    return 116 * y ** (1 / 3) - 16 if y > 0.008856 else 903.3 * y


def _area(b: dict | None) -> float:
    return 0.0 if b is None else max(0.0, b["x1"] - b["x0"]) * max(0.0, b["y1"] - b["y0"])


def _overlap(a: dict, b: dict) -> float:
    w = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
    h = min(a["y1"], b["y1"]) - max(a["y0"], b["y0"])
    return max(0.0, w) * max(0.0, h)


def _assert_workspace(st: dict, where: str, *, stage_largest: bool = True) -> None:
    """The workspace's geometry: its regions apart, inside the frame and the host's insets, no key label cut, no link
    out, no brand, the stage's open cell the largest region and the safe rect in it."""
    assert st["layout"] == "workspace", (where, st["layout"])
    regions = {k: v for k, v in st["regions"].items() if v is not None}
    assert "stage" in regions and "top" in regions, (where, st["regions"])
    assert ("history" in regions) == ("drawer" in regions) == st["ws"]["diagnostics"], (where, regions, st["ws"])
    ins = st["insets"]
    for name, b in regions.items():
        assert b["x0"] >= ins["left"] - 1 and b["y0"] >= ins["top"] - 1, (where, name, b, ins)
        assert b["x1"] <= st["W"] - ins["right"] + 1 and b["y1"] <= st["H"] - ins["bottom"] + 1, (where, name, b, ins)
    names = sorted(regions)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            assert _overlap(regions[a], regions[b]) <= 1.0, (where, a, b, regions[a], regions[b])
    cut = [lab for lab in st["labels"] if lab["cut"]]
    assert not cut, (where, cut)
    assert st["labels"], where
    assert not st["brand"], where
    outside = [lnk for lnk in st["links"] if _origin(lnk["href"]) != st["origin"]]
    assert not outside, (where, outside)
    # the drawer's command rows apart (a row grows rather than running into the next), its lanes named whole
    rows = st["logRows"]
    for r0, r1 in zip(rows, rows[1:]):
        assert r1["y0"] >= r0["y1"] - 1, (where, "command rows overlap", r0, r1)
    assert all(n["whole"] for n in st["traceNames"]), (where, st["traceNames"])
    stage = regions["stage"]
    if stage_largest:
        for name, b in regions.items():
            assert _area(stage) >= _area(b), (where, "stage smaller than", name, stage, b)
    # the camera's safe rect lies in the open cell whenever the cell can hold the smallest shot (live.js widens a
    # sliver to it)
    s = st["safe"]
    safe = {"x0": s["x0"] * st["W"], "x1": s["x1"] * st["W"], "y0": s["y0"] * st["H"], "y1": s["y1"] * st["H"]}
    if stage["x1"] - stage["x0"] >= 0.3 * st["W"] + 16 and stage["y1"] - stage["y0"] >= 0.2 * st["H"] + 16:
        for k in ("x0", "y0"):
            assert safe[k] >= stage[k] - 1, (where, safe, stage)
        for k in ("x1", "y1"):
            assert safe[k] <= stage[k] + 1, (where, safe, stage)


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _assert_toolbar_is_the_hosts(st: dict, host: dict, where: str) -> None:
    """The workspace's toolbar drawn to the host's metrics: as tall as the host's header at least (its rows wrap
    further), the same block and inline padding, its controls as tall, as round and in the same type size as the host's
    compact control (``host``: measured in the stand-in workbench)."""
    tb = st["toolbar"]
    assert tb and tb["controls"], (where, tb)
    assert abs(tb["minH"] - host["bar"]) <= 0.5, (where, tb, host)
    assert abs(tb["padBlock"] - host["padBlock"]) <= 0.5 and abs(tb["padInline"] - host["padInline"]) <= 0.5, (
        where, tb, host)
    for c in tb["controls"]:
        assert abs(c["h"] - host["control"]["h"]) <= 0.5, (where, c, host)
        assert abs(c["radius"] - host["control"]["radius"]) <= 0.5, (where, c, host)
        assert abs(c["font"] - host["control"]["font"]) <= 0.5, (where, c, host)


#: the stand-in workbench's header and compact control, measured (the host's metrics as drawn)
_HOST_JS = """() => { const h = document.querySelector('header'), b = document.getElementById('host-ctl');
  const hc = getComputedStyle(h), bc = getComputedStyle(b);
  return {bar: h.getBoundingClientRect().height, padBlock: parseFloat(hc.paddingTop), padInline: parseFloat(hc.paddingLeft),
          control: {h: b.getBoundingClientRect().height, radius: parseFloat(bc.borderTopLeftRadius),
                    font: parseFloat(bc.fontSize)}}; }"""


def _assert_texts_read(texts: list[dict], where: str) -> None:
    """Every key text at 4.5:1 or more on its surface (3:1 for large text)."""
    assert texts, where
    for t in texts:
        r, g, b, a = vb._rgba(t["color"])
        seen = vb._over((r, g, b), a * t["opacity"], tuple(t["under"]))
        ratio = vb._contrast(f"rgb({seen[0]}, {seen[1]}, {seen[2]})", tuple(t["under"]))
        large = t["size"] >= 24 or (t["size"] >= 18.66 and t["weight"] >= 700)
        assert ratio >= (3.0 if large else 4.5), (where, t, ratio)


def _assert_bench_in_cell(frame, st: dict, where: str) -> None:
    """The camera frames the bench in the open cell: its hardware's corners on screen, inside the cell (a little
    tolerance for the corners of the bench's own footprint)."""
    pts = frame.evaluate(_HARDWARE_JS)
    assert pts, where
    cell = st["regions"]["stage"]
    pad = 0.04 * max(cell["x1"] - cell["x0"], cell["y1"] - cell["y0"])
    inside = [p for p in pts if p[2] and cell["x0"] - pad <= p[0] <= cell["x1"] + pad
              and cell["y0"] - pad <= p[1] <= cell["y1"] + pad]
    assert len(inside) >= 0.9 * len(pts), (where, len(inside), len(pts), cell)


def _press_outside_the_tree(s: "_Session") -> None:
    """A drag across the stage's open cell (an orbit), a press on another case's tab, a fold and an unfold of the
    result's column, as a user would (real pointer events in the workbench page)."""
    off = s.page.evaluate("() => { const b = document.getElementById('viewer').getBoundingClientRect(); "
                          "return [b.left, b.top]; }")
    cell = s.state()["regions"]["stage"]
    cx, cy = off[0] + (cell["x0"] + cell["x1"]) / 2, off[1] + (cell["y0"] + cell["y1"]) / 2
    s.page.mouse.move(cx, cy)
    s.page.mouse.down()
    s.page.mouse.move(cx + 60, cy + 10, steps=6)
    s.page.mouse.up()
    s.frame.click(".tab:not(.on)")
    s.frame.click("#results-fold")
    s.frame.click("#results-fold")
    s.frame.evaluate(_TWO_FRAMES_JS)


class _Session:
    """One workbench page with the Viewer framed in it, authenticated, in the host's theme and language."""

    def __init__(self, browser, port: int, server, instance_id: str, *, size, theme: str, locale: str, shots: Path):
        name, w, h, frame_w, dpr = size
        self.ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dpr, locale="en-US",
                                       color_scheme=theme)
        self.ctx.add_init_script(_FIRST_PAINT_JS)
        self.reader = self.ctx.new_page()
        self.reader.goto("about:blank")
        self.page = self.ctx.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.goto(f"http://127.0.0.1:{port}/{theme}.html", wait_until="load")
        self.page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
        self.page.evaluate("w => window.setFrame(w)", frame_w)
        self.frame = vb._viewer_frame(self.page, server.url.rstrip("/"))
        assert self.frame is not None
        self.frame.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
        self.first_paint = self.frame.evaluate("() => window.__firstPaint")
        self.page.evaluate("m => window.toViewer(m)", vb._challenge(vb._nonce(), instance_id))
        self.page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.ready')",
                                    timeout=vb.READY_TIMEOUT_MS)
        self.ready = self.page.evaluate("() => window.__msgs.find(m => m.fromViewer "
                                        "&& m.data.type === 'os-optics.ready').data")
        self.shots = shots
        self.host(theme, locale)

    def send(self, msg: dict) -> None:
        self.page.evaluate("m => window.toViewer(m)", {"v": 1, **msg})

    def host(self, theme: str, locale: str) -> None:
        self.page.evaluate("t => window.setTheme(t)", theme)
        self.send({"type": "os-optics.theme", "theme": theme})
        self.send({"type": "os-optics.locale", "locale": locale})
        self.frame.wait_for_function("([t, l]) => document.documentElement.getAttribute('data-os-optics-theme') === t "
                                     "&& document.documentElement.lang === l", arg=[theme, locale], timeout=5000)

    def resize(self, size) -> None:
        name, w, h, frame_w, dpr = size
        self.page.set_viewport_size({"width": w, "height": h})
        self.page.evaluate("w => window.setFrame(w)", frame_w)
        want = frame_w or w
        self.frame.wait_for_function("w => window.innerWidth === w", arg=want, timeout=5000)

    def settle(self, case: str | None) -> None:
        """The case on air (its bench, its result drawn), the layout applied, the camera at rest."""
        if case is not None:
            self.frame.evaluate("c => window.__live.hold(c)", case)
            self.frame.wait_for_function("c => window.__live.stage.model && window.__live.stage.model.owner === c",
                                         arg=case, timeout=30000)
            self.frame.wait_for_function(vb._LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
        self.frame.evaluate(_TWO_FRAMES_JS)
        for _ in range(40):
            if self.frame.evaluate(_CAMERA_STILL_JS):
                break
        self.frame.evaluate(_TWO_FRAMES_JS)

    def state(self) -> dict:
        return self.frame.evaluate(_WS_JS)

    def shot(self, name: str) -> bytes:
        """A full-window screenshot of the workbench (kept as ``name``)."""
        png = self.page.screenshot()
        (self.shots / f"{name}.png").write_bytes(png)
        return png

    def lstar(self, png: bytes, box: dict) -> dict:
        """L* quantiles of ``png`` (a full-window shot) inside ``box`` (CSS px of the frame)."""
        off = self.page.evaluate("() => { const b = document.getElementById('viewer').getBoundingClientRect(); "
                                 "return [b.left, b.top, devicePixelRatio]; }")
        b = {"x0": box["x0"] + off[0], "x1": box["x1"] + off[0], "y0": box["y0"] + off[1], "y1": box["y1"] + off[1]}
        return self.reader.evaluate(_LSTAR_JS, {"png": base64.b64encode(png).decode(), "box": b, "scale": off[2]})

    def close(self) -> None:
        self.ctx.close()


def _shots(tmp_path: Path) -> Path:
    out = vb._screenshot_dir(tmp_path) / "workspace"
    out.mkdir(parents=True, exist_ok=True)
    return out


# ------------------------------------------------------------------------------------------------ the tests
def test_workspace_is_the_embedded_default_and_fits_every_frame_theme_language_and_bench(tmp_path):
    """Embedded, the Live page paints its first frame as the workspace and its ready names it; at each frame size
    (beside the chat at 1280 and 1400, a narrow 1024 window, across the window at 1280 and 1920, device scale 2), in
    Dark and Light, English and Chinese, with the lens and the beam expander on air: the regions apart and inside the
    frame, no key label cut, every key text at 4.5:1, no brand and no link out, the open cell the largest region and
    larger than the presentation's open stage at the same size, the bench framed in it. The diagnostics are closed and
    the strands of light not drawn until asked for; the drawer, the folds and the docked design tree keep the regions
    apart. The states visited are ``_GRID``, ``_TOOL_SIZES`` and ``_SCALED_GRID``. Full-window screenshots of each."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    ws, channel = _cases_channel(tmp_path)
    with _viewer(channel, tree=ws) as (server, instance_id), _workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True,
                                             args=_EMULATED_SCALE_ARGS)
        try:
            for (theme, locale), on_air in _GRID:
                s = _Session(browser, port, server, instance_id, size=_SIZES[0], theme=theme, locale=locale,
                             shots=shots)
                assert s.first_paint == {"layout": "workspace", "embedded": "1"}, s.first_paint
                assert s.ready.get("layout") == "workspace" and "layout" in s.ready.get("capabilities", []), s.ready
                for size, cases in zip(_SIZES, on_air, strict=True):
                    s.resize(size)
                    for key in cases:
                        where = f"{size[0]} {key} {theme} {locale}"
                        s.settle(key)
                        st = s.state()
                        assert (st["theme"], st["lang"]) == (theme, locale), (where, st["theme"], st["lang"])
                        _assert_workspace(st, where)
                        _assert_toolbar_is_the_hosts(st, s.page.evaluate(_HOST_JS), where)
                        # on demand: the drawer, the deck and the strands are not shown; the control to open them is
                        assert st["ws"]["diagnostics"] is False and st["ws"]["flows"] is False, (where, st["ws"])
                        assert not st["deck"] and not st["flows"] and st["diagBtn"], (where, st)
                        assert st["diagBtn"]["expanded"] == "false", (where, st["diagBtn"])
                        # the results are open (a design case is on air); the cases fold to a rail in a narrow frame
                        assert st["regions"]["results"] and not st["ws"]["resultsFolded"], (where, st["ws"])
                        _assert_texts_read(s.frame.evaluate(_TEXTS_JS), where)
                        _assert_bench_in_cell(s.frame, st, where)
                        s.shot(f"{size[0]}-{key}-{locale}-{theme}")
                    # the presentation's open stage at the same size (at its HOME shot: the panels beside the stage)
                    # is smaller than the workspace's open cell; geometry alone, so in one theme and language
                    if (theme, locale) == _COMBOS[0]:
                        ws_share = _area(st["regions"]["stage"]) / (st["W"] * st["H"])
                        s.send({"type": "os-optics.layout", "layout": "presentation"})
                        s.frame.wait_for_function("() => window.__live.workspace.state().layout === 'presentation'",
                                                  timeout=5000)
                        s.frame.evaluate("() => window.__live.setCamera('wide')")
                        s.frame.wait_for_function("() => window.__live.layoutK() === 0", timeout=10000)
                        s.settle(None)
                        pr = s.state()
                        assert pr["deck"] and pr["regions"]["history"], (where, pr["regions"])
                        pres_share = _area(pr["presentationOpen"]) / (pr["W"] * pr["H"])
                        assert ws_share > pres_share, (size[0], theme, locale, ws_share, pres_share)
                        s.shot(f"{size[0]}-presentation-{locale}-{theme}")
                        s.send({"type": "os-optics.layout", "layout": "workspace"})
                        s.frame.wait_for_function("() => window.__live.workspace.state().layout === 'workspace'",
                                                  timeout=5000)
                # the drawer, the folds and the docked tree beside the chat (at 1280, at 1400 once) and narrow
                tool_sizes = _TOOL_SIZES[theme, locale]
                for size in tool_sizes:
                    s.resize(size)
                    s.settle(None)
                    where = f"{size[0]} {theme} {locale}"
                    s.frame.click("#diagbtn")
                    s.settle(None)
                    st = s.state()
                    assert st["ws"]["diagnostics"] and st["ws"]["flows"] and st["deck"], (where, st["ws"])
                    assert st["diagBtn"]["expanded"] == "true", where
                    _assert_workspace(st, where + " diagnostics", stage_largest=False)
                    _assert_texts_read(s.frame.evaluate(_TEXTS_JS), where + " diagnostics")
                    s.shot(f"{size[0]}-diagnostics-{locale}-{theme}")
                    s.frame.click("#diagbtn")
                    folded = s.state()["ws"]
                    s.frame.click("#results-fold")
                    s.frame.click("#seats-fold")
                    s.settle(None)
                    st = s.state()
                    assert not st["deck"] and not st["ws"]["diagnostics"] and not st["ws"]["flows"], (where, st["ws"])
                    # each fold control turns its column: the result folds to a rail, the cases open or fold
                    assert st["ws"]["resultsFolded"] and st["ws"]["seatsFolded"] != folded["seatsFolded"], (
                        where, folded, st["ws"])
                    _assert_workspace(st, where + " folded")
                    s.shot(f"{size[0]}-folded-{locale}-{theme}")
                    s.frame.click("#results-fold")
                    s.frame.click("#seats-fold")
                    s.frame.click("#treebtn")
                    s.frame.wait_for_function("() => !document.getElementById('dtree').hidden", timeout=5000)
                    s.settle(None)
                    st = s.state()
                    assert st["regions"]["tree"] and st["regions"]["results"], (where, st["regions"])
                    assert st["ws"] == folded, (where, folded, st["ws"])
                    _assert_workspace(st, where + " tree", stage_largest=False)
                    _assert_texts_read(s.frame.evaluate(_TEXTS_JS), where + " tree")
                    s.shot(f"{size[0]}-tree-{locale}-{theme}")
                    # docked, it is not a popover: orbiting the stage, picking a tab and folding a column leave it open
                    # (last, as the orbit is the user's own camera from then on: as a column and as a strip)
                    if size is tool_sizes[-1]:
                        _press_outside_the_tree(s)
                        st = s.state()
                        assert st["regions"]["tree"], (where, "the docked tree closed on a press outside it")
                        _assert_workspace(st, where + " tree after presses", stage_largest=False)
                    s.frame.click("#treebtn")
                    s.frame.wait_for_function("() => document.getElementById('dtree').hidden", timeout=5000)
                assert not s.errors, s.errors
                s.close()
            # device scale 2 (a scaled display) in both themes
            for (theme, locale), cases in _SCALED_GRID:
                s = _Session(browser, port, server, instance_id, size=_SCALED, theme=theme, locale=locale, shots=shots)
                for key in cases:
                    where = f"{_SCALED[0]} {key} {theme} {locale}"
                    s.settle(key)
                    st = s.state()
                    assert st["dpr"] == 2, where
                    _assert_workspace(st, where)
                    _assert_texts_read(s.frame.evaluate(_TEXTS_JS), where)
                    _assert_bench_in_cell(s.frame, st, where)
                    s.shot(f"{_SCALED[0]}-{key}-{locale}-{theme}")
                assert not s.errors, s.errors
                s.close()
        finally:
            browser.close()


def test_workspace_without_a_design_case_folds_its_columns_and_keeps_the_stage(tmp_path):
    """An empty Live channel (no design case yet): the columns are rails with their titles whole, the stage's open cell
    is the largest region, at each frame size, in both themes and languages (``_EMPTY_GRID``). Full-window
    screenshots."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    channel = tmp_path / "ws" / "channel"
    channel.mkdir(parents=True)
    with _viewer(channel) as (server, instance_id), _workbench(server.url) as port, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True,
                                             args=_EMULATED_SCALE_ARGS)
        try:
            for (theme, locale), sizes in _EMPTY_GRID:
                s = _Session(browser, port, server, instance_id, size=_SIZES[0], theme=theme, locale=locale,
                             shots=shots)
                for size in sizes:
                    if size[4] != 1:
                        s.close()
                        s = _Session(browser, port, server, instance_id, size=size, theme=theme, locale=locale,
                                     shots=shots)
                    s.resize(size)
                    s.settle(None)
                    where = f"{size[0]} empty {theme} {locale}"
                    st = s.state()
                    assert st["ws"]["seatsFolded"] and st["ws"]["resultsFolded"], (where, st["ws"])
                    _assert_workspace(st, where)
                    titles = {lab["sel"] for lab in st["labels"]}
                    assert {"#seats-title", "#results-title"} <= titles, (where, st["labels"])
                    _assert_texts_read(s.frame.evaluate(_TEXTS_JS), where)
                    s.shot(f"{size[0]}-empty-{locale}-{theme}")
                assert not s.errors, s.errors
                s.close()
        finally:
            browser.close()


def test_theme_switch_keeps_the_deck_and_the_colours_of_overlapping_spot_rays(tmp_path):
    """A long run label, four fields in the results column, and the presentation's columns in both themes.
    The fields land blue, RGB, green and red + green at the centre, with numerical noise at the optical axis."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    channel.mkdir()
    label = "532 nm 与 1064 nm 双路光斑"
    vb._live_run(channel, ROOT / "cases/achromatic-imaging/project.json", tmp_path / "run",
                 case="lens", case_title="s1", label=label)
    with _viewer(channel) as (server, identity), _workbench(server.url + "?camera=wide") as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            s = _Session(browser, port, server, identity, size=("desktop", 1600, 950, 0, 1),
                         theme="light", locale="zh-CN", shots=_shots(tmp_path))
            s.settle("lens")
            for theme in ("light", "dark"):
                s.host(theme, "zh-CN")
                s.frame.evaluate(_TWO_FRAMES_JS)
                # Render the four test fields in a separate copy of the result panel, leaving the run intact.
                data = s.frame.evaluate("""() => {
                  const L = window.__live, P = L.panels, a = L.live.atts['lens/1'];
                  const spots = [[450], [450, 520, 638], [520], [520, 638]].map(waves => ({
                    field_deg: 0, rms_mm: 3.132, rays: waves.map((w, i) => ({
                      wavelength_nm: w, points: [[0, (i - 1) * 1e-14], [8, 0]]
                    }))
                  }));
                  const sample = Object.assign(Object.create(P), {
                    feat: {key: ''}, featEl: P.featEl.cloneNode(false),
                    featState: () => ({...P.featState(a), spots})
                  });
                  P.featEl.after(sample.featEl);
                  try {
                    sample.renderFeat(a, 0);
                    const colours = sample.feat.spots.map(({cv, field, half}) => {
                      window.LivePanels.drawSpot(cv, field, half, P.U);
                      return [...cv.getContext('2d').getImageData(cv.width/2, cv.height/2, 1, 1).data].slice(0, 3);
                    });
                    const rings = [...sample.featEl.querySelectorAll('.lab .ring')];
                    const whole = e => e.scrollWidth <= e.clientWidth + 1;
                    const labels = [...document.querySelectorAll('.run .rl, .run .rp')];
                    return {colours, rings: rings.map(e => e.textContent),
                      single: rings.every(e => e.offsetHeight <= parseFloat(getComputedStyle(e).lineHeight) + 1),
                      fits: whole(sample.featEl) && labels.every(whole), labels: labels.map(e => e.textContent)};
                  } finally { sample.featEl.remove(); }
                }""")
                assert data["fits"] and label in data["labels"] and data["single"], data
                assert data["rings"] == ["○ 10.000 mm"] * 4, data
                blue, white, green, yellow = data["colours"]
                assert blue[2] > blue[0] + 40 and green[1] > green[0] + 40, data
                assert min(white) > 70 and max(white) - min(white) < 40, data
                assert min(yellow[:2]) > yellow[2] + 40, data
            s.send({"type": "os-optics.layout", "layout": "presentation"})
            s.frame.wait_for_function("() => window.__live.workspace.state().layout === 'presentation'")
            columns = []
            for theme in ("dark", "light"):
                s.host(theme, "zh-CN")
                s.frame.evaluate(_TWO_FRAMES_JS)
                columns.append(s.frame.evaluate("""() => [...document.querySelectorAll('#status > .dp')]
                                    .map(e => [e.offsetLeft, e.offsetWidth])"""))
            assert len(columns[0]) == 4 and columns[0] == columns[1], columns
            assert not s.errors, s.errors
            s.close()
        finally:
            browser.close()


def _wait_layout(frame, layout: str) -> None:
    """The host's layout message has taken effect (it is applied as it arrives: no animation to wait for). A page that
    never takes it is reported with its authentication, which a failed or slow config check ends (embed-bridge.js
    stillSameInstance): the one cause of an ignored message that the page knows of (kit#353)."""
    try:
        frame.wait_for_function("l => window.__live.workspace.state().layout === l", arg=layout, timeout=15000,
                                polling=100)
    except Exception as exc:  # noqa: BLE001 - Playwright's TimeoutError, reported with the page's state
        state = frame.evaluate("() => ({layout: window.__live.workspace.state().layout, "
                               "authenticated: window.__osOpticsEmbed.authenticated()})")
        raise AssertionError(f"the layout never became {layout!r}: {state}") from exc


def test_host_switches_the_layout_and_its_insets_keep_the_workspace_clear(tmp_path):
    """The layout is the host's, after its proof only: os-optics.layout before the proof is ignored; after it the
    presentation (the instrument deck and the strands back, the brand corner without its links) and the workspace
    again, in place, never stored; the DOM event os-optics:layout does the same. The host's insets (a floating chat
    over the frame's right and bottom) shrink the grid and the camera's safe rect to the part it leaves clear."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    ws, channel = _cases_channel(tmp_path)
    with _viewer(channel, tree=ws) as (server, instance_id), _workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            size = ("full-1280", 1280, 792, 0, 1)
            ctx = browser.new_context(viewport={"width": 1280, "height": 792}, locale="en-US")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/dark.html", wait_until="load")
            page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
            page.evaluate("() => window.setFrame(0)")
            frame = vb._viewer_frame(page, server.url.rstrip("/"))
            frame.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
            # Observe delivery after the bridge's message handler, even on a busy renderer.
            frame.evaluate("""() => {
              window.addEventListener('message', function seen(e) {
                if (e.source !== parent || e.data?.type !== 'os-optics.layout') return;
                window.removeEventListener('message', seen);
                window.__layoutDelivered = true;
              });
            }""")
            page.evaluate("m => window.toViewer(m)", {"type": "os-optics.layout", "v": 1, "layout": "presentation"})
            frame.wait_for_function("() => window.__layoutDelivered", polling=100)
            assert frame.evaluate("() => window.__live.workspace.state().layout") == "workspace"
            # The bridge starts the 5 s example deadline when it posts proof. Have the host reply in that
            # event handler, without waiting for another animation frame and a round trip through Python.
            held: list = []
            page.route("**/api/examples", lambda route: held.append(route))
            with page.expect_request("**/api/examples"):
                page.evaluate("""challenge => {
                  window.addEventListener('message', function reply(e) {
                    if (e.source !== viewer.contentWindow || e.data?.type !== 'os-optics.auth.proof'
                        || e.data.nonce !== challenge.nonce) return;
                    window.removeEventListener('message', reply);
                    window.toViewer({type: 'os-optics.layout', v: 1, layout: 'presentation'});
                  });
                  window.toViewer(challenge);
                }""", vb._challenge(vb._nonce(), instance_id))
            _wait_layout(frame, "presentation")
            assert held and not page.evaluate("() => window.__msgs.some(m => m.data.type === 'os-optics.ready')")
            for route in held:
                route.continue_()
            page.wait_for_function("() => window.__msgs.some(m => m.data.type === 'os-optics.ready')", timeout=vb.READY_TIMEOUT_MS)
            assert page.evaluate("() => window.__msgs.find(m => m.data.type === 'os-optics.ready').data.layout"
                                 ) == "presentation"
            ctx.close()

            s = _Session(browser, port, server, instance_id, size=size, theme="dark", locale="en", shots=shots)
            s.settle("lens")
            base = s.state()
            _assert_workspace(base, "before insets")
            # an agent's action unfurling on its case's seat moves neither the columns nor the open cell nor the shot
            s.frame.evaluate("() => { const L = window.__live, a = Object.values(L.live.atts).find(x => x.seat); "
                             "L.panels.action(a, 'edit', 'L1 S1 radius 60 -> 58 mm, a long edit summary', 'edit'); }")
            s.frame.wait_for_function("() => document.querySelector('#seats .seat-head.acting')", timeout=5000)
            s.frame.evaluate(_TWO_FRAMES_JS)
            acting = s.state()
            assert acting["regions"]["stage"] == base["regions"]["stage"], (acting["regions"], base["regions"])
            assert acting["safe"] == base["safe"], (acting["safe"], base["safe"])
            _assert_workspace(acting, "an action unfurling")
            # a malformed layout is ignored
            s.send({"type": "os-optics.layout", "layout": "broadcast"})
            s.frame.evaluate(_TWO_FRAMES_JS)
            assert s.state()["layout"] == "workspace"
            # the presentation: the deck and the strands back, no link out (the brand corner keeps only its name)
            s.send({"type": "os-optics.layout", "layout": "presentation"})
            _wait_layout(s.frame, "presentation")
            s.settle("lens")
            pr = s.state()
            assert pr["deck"] and pr["regions"]["history"] and pr["flows"] and pr["ws"]["flows"] and not pr["diagBtn"], pr
            assert not [lnk for lnk in pr["links"] if not lnk["href"].startswith("http://127.0.0.1")], pr["links"]
            assert not pr["stored"], pr["stored"]
            s.shot("host-presentation-en-dark")
            # back to the workspace, by the DOM event the bridge dispatches
            s.frame.evaluate("() => window.dispatchEvent(new CustomEvent('os-optics:layout', "
                             "{detail: {layout: 'workspace'}}))")
            _wait_layout(s.frame, "workspace")
            s.settle("lens")
            again = s.state()
            _assert_workspace(again, "workspace again")
            # the same grid as before (the columns are as wide as their content: a case's action unfurling may move
            # the cases' column by a few pixels)
            for name in ("top", "seats", "results", "stage"):
                assert again["regions"][name] and abs(again["regions"][name]["y1"] - base["regions"][name]["y1"]) <= 1, (
                    name, again["regions"], base["regions"])
            assert _area(again["regions"]["stage"]) >= 0.9 * _area(base["regions"]["stage"]), (again, base)
            assert not again["stored"], again["stored"]
            # the host's floating chat covers the frame's right 420 px and bottom 120 px
            s.send({"type": "os-optics.insets", "top": 0, "right": 420, "bottom": 120, "left": 0})
            s.frame.wait_for_function("() => getComputedStyle(document.documentElement)"
                                      ".getPropertyValue('--os-optics-inset-right').trim() === '420px'", timeout=5000)
            s.settle(None)
            inset = s.state()
            _assert_workspace(inset, "insets")
            cell, cell0 = inset["regions"]["stage"], base["regions"]["stage"]
            assert cell["x1"] < cell0["x1"] and cell["y1"] < cell0["y1"], (cell, cell0)
            assert inset["safe"]["x1"] < base["safe"]["x1"] and inset["safe"]["y1"] < base["safe"]["y1"], (
                inset["safe"], base["safe"])
            _assert_bench_in_cell(s.frame, inset, "insets")
            s.shot("host-insets-en-dark")
            s.send({"type": "os-optics.insets", "top": 0, "right": 0, "bottom": 0, "left": 0})
            assert not s.errors and not errors, (s.errors, errors)
            s.close()
        finally:
            browser.close()


#: every frame of the Live page from its start: its layout, whether its app is shown, whether the host has spoken
_FRAMES_JS = """(() => {
  window.__frames = []; const t0 = performance.now();
  const step = () => {
    const root = document.documentElement, a = document.getElementById('live-app');
    if (a) window.__frames.push({t: performance.now() - t0, layout: root.getAttribute('data-os-optics-layout'),
      shown: getComputedStyle(a).visibility !== 'hidden', host: root.hasAttribute('data-host-prefs')});
    if (performance.now() - t0 < 60000) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
})();"""


_DECK_JS = """() => { const d = document.getElementById('status'), L = document.getElementById('cmdlog');
  const last = [...document.querySelectorAll('#cmdlog-in .lr')].pop();
  return {deck: d.getBoundingClientRect().height, bar: d.offsetWidth - d.clientWidth, over: d.scrollHeight - d.clientHeight, H: innerHeight,
          log: L.clientHeight, rows: document.getElementById('cmdlog-in').offsetHeight, faded: getComputedStyle(L).maskImage !== 'none',
          parts: [...d.querySelectorAll('.dp')].map(p => [p.className, p.scrollHeight - p.clientHeight]),
          safe: window.__live.safeRect().y1, last: !!last}; }"""


def test_diagnostics_and_the_embedded_deck_are_as_tall_as_their_content(tmp_path):
    """At 1600 x 1000: two rows of instruments fit the Diagnostics drawer without a scrollbar, and it still scrolls in a
    pane that holds less. The Command Center's deck is as tall as its instruments need: low while there is little to show,
    taller with more commands, up to its share of the frame, where the oldest rows leave at the bottom."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    channel = tmp_path / "ws" / "channel"
    vb._live_run(channel, ROOT / "cases" / "achromatic-imaging" / "project.json", tmp_path / "run", case="lens",
                 case_title="Lens relay", agent="agent-a")
    with _viewer(channel) as (server, instance_id), _workbench(server.url) as port, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for theme, locale in (("light", "en"), ("dark", "zh-CN")):
                s = _Session(browser, port, server, instance_id, size=("full-1600x1000", 1600, 1000, 0, 1), theme=theme,
                             locale=locale, shots=shots)
                s.settle("lens")
                s.frame.click("#diagbtn")
                s.settle(None)
                for size in (("full-1600x1000", 1600, 1000, 0, 1), ("full-1000x1000", 1000, 1000, 0, 1)):   # one row, two
                    s.resize(size)
                    s.settle(None)
                    d = s.frame.evaluate(_DECK_JS)
                    assert d["over"] <= 0 and d["bar"] == 0, (size, theme, d)
                    s.shot(f"fit-diagnostics-{size[1]}-{locale}-{theme}")
                s.resize(_PANES[2])
                s.settle(None)
                assert s.frame.evaluate(_DECK_JS)["over"] > 0
                s.resize(("full-1600x1000", 1600, 1000, 0, 1))

                s.send({"type": "os-optics.layout", "layout": "presentation"})
                s.frame.wait_for_function("() => window.__live.workspace.state().layout === 'presentation'", timeout=5000)
                s.frame.evaluate("() => window.__live.setCamera('wide')")
                s.settle("lens")
                s.frame.wait_for_function(_HOME_JS, timeout=10000)
                s.page.wait_for_timeout(600)
                low = s.frame.evaluate(_DECK_JS)
                assert low["deck"] < 0.19 * low["H"] and low["rows"] <= low["log"] and not low["faded"], (theme, low)
                assert all(over <= 0 for _name, over in low["parts"]), (theme, low)
                s.shot(f"fit-deck-few-{locale}-{theme}")
                s.frame.evaluate("""() => { const L = window.__live, a = Object.values(L.live.atts)[0];
                                            for (let i = 0; i < 20; i++) L.panels.logAction(a, 'edit', 'L1 radius ' + i, 'edit'); }""")
                s.frame.wait_for_function("() => document.querySelectorAll('#cmdlog-in .lr').length >= 20", timeout=15000)
                s.page.wait_for_timeout(1500)
                full = s.frame.evaluate(_DECK_JS)
                assert full["deck"] > low["deck"] + 30 and full["deck"] <= 0.206 * full["H"] + 31, (theme, low, full)
                assert full["rows"] > full["log"] and full["faded"] and full["safe"] < low["safe"], (theme, low, full)
                s.shot(f"fit-deck-many-{locale}-{theme}")
                assert not s.errors, s.errors
                s.close()
        finally:
            browser.close()


def test_first_reveal_waits_for_the_hosts_layout(tmp_path):
    """Embedded, the Live page stays hidden after the host's theme until the host's layout arrives too (a short grace
    at most): a host that chose the presentation for this workspace never shows the workspace first; a host that sends
    no layout (an older workbench) gets the workspace once the grace is over."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "ws" / "channel"
    channel.mkdir(parents=True)
    with _viewer(channel) as (server, instance_id), _workbench(server.url) as port, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for host_layout in ("presentation", None):
                ctx = browser.new_context(viewport={"width": 1280, "height": 792}, locale="en-US")
                ctx.add_init_script(_FRAMES_JS)
                page = ctx.new_page()
                page.goto(f"http://127.0.0.1:{port}/dark.html", wait_until="load")
                page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
                page.evaluate("() => window.setFrame(0)")
                frame = vb._viewer_frame(page, server.url.rstrip("/"))
                frame.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
                page.evaluate("m => window.toViewer(m)", vb._challenge(vb._nonce(), instance_id))
                page.wait_for_function("() => window.__msgs.some(m => m.fromViewer "
                                       "&& m.data.type === 'os-optics.ready')", timeout=vb.READY_TIMEOUT_MS)
                # the host's theme, and its layout a beat later (inside the grace), as the workbench sends them
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "dark"})
                page.wait_for_timeout(80)
                if host_layout:
                    page.evaluate("m => window.toViewer(m)", {"type": "os-optics.layout", "v": 1, "layout": host_layout})
                frame.wait_for_function("() => !document.documentElement.hasAttribute('data-host-pending')",
                                        timeout=5000)
                frame.evaluate(_TWO_FRAMES_JS)
                frames = frame.evaluate("() => window.__frames")
                spoken = [f for f in frames if f["host"]]
                assert spoken, frames[-3:]
                if host_layout:
                    shown = [f for f in spoken if f["shown"]]
                    assert shown and all(f["layout"] == host_layout for f in shown), shown[:3]
                else:
                    # no layout from the host: the workspace once the grace is over (well under the theme's wait)
                    shown = [f for f in spoken if f["shown"]]
                    assert shown and shown[0]["layout"] == "workspace", shown[:3]
                    assert shown[0]["t"] - spoken[0]["t"] < 1000, (spoken[0], shown[0])
                ctx.close()
        finally:
            browser.close()


def test_standalone_page_stays_the_presentation(tmp_path):
    """Standalone (not framed), the Live page paints its first frame as the presentation and stays it: the brand corner
    with its GitHub link and web address, the instrument deck, the strands of light, no diagnostics control; a layout
    event (only a host may send one) does not move it."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    ws, channel = _cases_channel(tmp_path)
    with _viewer(channel, tree=ws) as (server, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US", color_scheme="dark")
            ctx.add_init_script(_FIRST_PAINT_JS)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
            page.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
            assert page.evaluate("() => window.__firstPaint") == {"layout": "presentation", "embedded": None}
            page.evaluate("() => window.__live.hold('lens')")
            page.wait_for_function(vb._LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
            for event in ("workspace", "presentation", "workspace"):
                page.evaluate("l => window.dispatchEvent(new CustomEvent('os-optics:layout', {detail: {layout: l}}))",
                              event)
                page.evaluate(_TWO_FRAMES_JS)
                st = page.evaluate(_WS_JS)
                assert st["layout"] == "presentation" and st["ws"]["layout"] == "presentation", st
                assert st["brand"] and st["deck"] and st["flows"] and st["ws"]["flows"] and not st["diagBtn"], st
                # its brand corner leads to other sites (the embedded page shows none: _assert_workspace)
                others = {_origin(lnk["href"]) for lnk in st["links"]} - {st["origin"]}
                assert len(others) >= 2, st["links"]
            (shots / "standalone-presentation-en-dark.png").write_bytes(page.screenshot())
            assert not errors, errors
            ctx.close()
        finally:
            browser.close()


def test_dark_stage_shows_the_optical_table(tmp_path):
    """In Dark the optical table reads: its plate stands off the page's backdrop and its holes stand off the plate
    (CIE L* of the rendered pixels in the open stage), standalone (the presentation) and embedded (the workspace), as
    the light theme's table does."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    ws, channel = _cases_channel(tmp_path)
    with _viewer(channel, tree=ws) as (server, instance_id), _workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            # standalone, the presentation: its open stage (between the panels) in a wide camera
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US", color_scheme="dark")
            reader = ctx.new_page()
            reader.goto("about:blank")
            page = ctx.new_page()
            page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
            page.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
            page.evaluate("() => window.__live.hold('beam')")
            page.wait_for_function(vb._LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
            body = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
            backdrop = _lstar(body)
            rect = page.evaluate(vb._LIVE_STAGE_RECT_JS)
            for _ in range(3):
                # a headless capture now and then holds a frame without the 3D stage's drawing at all (every pixel
                # the page's backdrop: vb._StagePixels): captured again, two frames later
                page.evaluate(_TWO_FRAMES_JS)
                png = page.screenshot()
                standalone = reader.evaluate(_LSTAR_JS, {"png": base64.b64encode(png).decode(), "box": rect,
                                                         "scale": 1})
                if standalone["p90"] > backdrop + 1.5:
                    break
            (shots / "dark-table-standalone.png").write_bytes(png)
            ctx.close()
            # embedded, the workspace: its open cell; and Light for reference
            got = {}
            for theme in ("dark", "light"):
                s = _Session(browser, port, server, instance_id, size=("full-1280", 1280, 792, 0, 1), theme=theme,
                             locale="en", shots=shots)
                s.settle("beam")
                st = s.state()
                for _ in range(3):
                    s.frame.evaluate(_TWO_FRAMES_JS)
                    got[theme] = s.lstar(s.shot(f"table-workspace-{theme}"), st["regions"]["stage"])
                    if theme == "light" or got[theme]["p90"] > backdrop + 1.5:
                        break
                # Busy viewers reduce the WebGL buffer while the stage keeps its CSS size.
                # Check the same field of holes at the lowest adaptive resolution as well.
                s.frame.evaluate("() => window.__live.stage.setQuality(0.55)")
                for _ in range(3):
                    s.frame.evaluate(_TWO_FRAMES_JS)
                    reduced = s.lstar(s.shot(f"table-workspace-{theme}-reduced"), st["regions"]["stage"])
                    if theme == "light" or reduced["p90"] > backdrop + 1.5:
                        break
                assert reduced["p50"] - reduced["p02"] >= _HOLE_STEP, (theme, reduced)
                s.close()
            # the plate (the stage's median pixel) stands off the page's backdrop, and its holes (the darkest pixels)
            # off the plate, by steps of L* an eye reads at a glance; the light table keeps such steps too
            for where, m in (("standalone", standalone), ("workspace", got["dark"]), ("light", got["light"])):
                plate, holes = m["p50"], m["p02"]
                assert m["n"] > 1000, (where, m)
                assert plate - holes >= _HOLE_STEP, (where, m)
                if where != "light":
                    assert plate - backdrop >= _PLATE_STEP, (where, m, backdrop)
        finally:
            browser.close()


# ------------------------------------------------------------------------------------------------ at the workbench's panes
#: the Viewer's frame as measured in the OS Optics desktop app (window; frame width beside the chat; the stand-in
#: workbench's 50 px header makes the frame's height): 554 x 742 at a 1280 x 792 window, 674 x 810 at 1400 x 860,
#: 298 x 617 at 1024 x 700 (the app's header wraps there), 1194 x 1030 at 1920 x 1080
_PANES = (
    ("pane-1280x792", 1280, 792, 554, 1),
    ("pane-1400x860", 1400, 860, 674, 1),
    ("pane-1024x700", 1024, 667, 298, 1),
    ("pane-1920x1080", 1920, 1080, 1194, 1),
)
#: ((theme, language), panes): the ordinary run has every pane once, and the 298 px one (stacked tabs, a wrapped
#: toolbar, words that may break) in both languages
_PANE_GRID = vb._sweep(
    ((("light", "en"), (_PANES[0], _PANES[2])), (("dark", "zh-CN"), (_PANES[1], _PANES[2], _PANES[3]))),
    tuple((combo, _PANES) for combo in (("light", "en"), ("dark", "zh-CN"))))
#: the toolbar's controls, the tabs' text against their underline, the drawer's instruments, the stage's cell
_PANE_JS = """() => {
  const q = s => document.querySelector(s);
  const shown = e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) { const c = getComputedStyle(n);
    if (c.display === 'none' || c.visibility === 'hidden') return false; } const b = e.getBoundingClientRect();
    return b.width > 0 && b.height > 0; };
  const box = e => { const b = e.getBoundingClientRect(); return {x0: b.left, y0: b.top, x1: b.right, y1: b.bottom}; };
  const controls = [...document.querySelectorAll('.top-end > *')].filter(shown).map(e => ({id: e.id || e.className, ...box(e)}));
  const tabs = [...document.querySelectorAll('.tab')].filter(shown).map(t => {
    const line = getComputedStyle(t, '::before'), b = t.getBoundingClientRect();
    const text = [...t.querySelectorAll('.label, .sub, .who, .act')].filter(shown).map(e => e.getBoundingClientRect().bottom);
    return {label: (t.querySelector('.label') || t).textContent.trim().slice(0, 30), textBottom: Math.max(...text),
            lineTop: b.bottom - parseFloat(line.bottom) - parseFloat(line.height), lineShown: line.display !== 'none'};
  });
  const drawer = shown(q('#status')) ? box(q('#status')) : null;
  const instruments = drawer ? [...document.querySelectorAll('#status .dp')].filter(shown).map(d => {
    const b = d.getBoundingClientRect();
    return {cls: d.className, h: b.height, visible: Math.max(0, Math.min(b.bottom, drawer.y1) - Math.max(b.top, drawer.y0))};
  }) : [];
  // a command row's word drawn across two lines (broken inside the word)
  const split = [];
  document.querySelectorAll('.lr > span').forEach(e => {
    if (!shown(e)) return;
    const t = e.firstChild; if (!t || t.nodeType !== 3) return;
    for (const m of t.data.matchAll(/\\S+/g)) {
      const r = document.createRange(); r.setStart(t, m.index); r.setEnd(t, m.index + m[0].length);
      const tops = new Set([...r.getClientRects()].filter(x => x.width > 0).map(x => Math.round(x.top)));
      if (tops.size > 1) split.push(m[0]);
    }
  });
  return {W: innerWidth, H: innerHeight, controls, tabs, drawer, instruments, stage: box(q('#stage-cell')), split};
}"""
#: the presentation's labels in the workbench: cut by their own box or not, the brand corner, the case on air's tab
_PRES_JS = """() => {
  const q = s => document.querySelector(s);
  const shown = e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) { const c = getComputedStyle(n);
    if (c.display === 'none' || c.visibility === 'hidden' || +c.opacity === 0) return false; }
    const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0; };
  const own = e => { const c = getComputedStyle(e);
    return (c.overflowX !== 'visible' || c.textOverflow === 'ellipsis') && e.scrollWidth > e.clientWidth + 1; };
  const labels = [];
  document.querySelectorAll('.tab .label, .tab .who, .seat-name, .seat-who, .f-label, .f-proj, .f-seat, '
                            + '.rrow .rp, .rrow .rl, .run .rl, .lr > span').forEach(e => {
    if (!shown(e) || !e.textContent.trim()) return;
    labels.push({sel: e.className, text: e.textContent.trim().slice(0, 50), cut: own(e)});
  });
  const on = [...document.querySelectorAll('.tab')].find(t => t.classList.contains('on'));
  const strip = q('.tabs');
  const ob = on && on.getBoundingClientRect(), sb = strip && strip.getBoundingClientRect();
  // a command row's word drawn across two lines (broken inside the word)
  const split = [];
  document.querySelectorAll('.lr > span').forEach(e => {
    if (!shown(e)) return;
    const t = e.firstChild; if (!t || t.nodeType !== 3) return;
    for (const m of t.data.matchAll(/\\S+/g)) {
      const r = document.createRange(); r.setStart(t, m.index); r.setEnd(t, m.index + m[0].length);
      const tops = new Set([...r.getClientRects()].filter(x => x.width > 0).map(x => Math.round(x.top)));
      if (tops.size > 1) split.push(m[0]);
    }
  });
  // a seat's case name: a word that fits the seat's line drawn across two lines
  const seatSplit = [], g = document.createElement('canvas').getContext('2d');
  document.querySelectorAll('.seat-name').forEach(e => {
    if (!shown(e)) return;
    const t = e.firstChild; if (!t || t.nodeType !== 3) return;
    const c = getComputedStyle(e); g.font = `${c.fontWeight} ${c.fontSize} ${c.fontFamily}`;
    for (const m of t.data.matchAll(/\\S+/g)) {
      const r = document.createRange(); r.setStart(t, m.index); r.setEnd(t, m.index + m[0].length);
      const tops = new Set([...r.getClientRects()].filter(x => x.width > 0).map(x => Math.round(x.top)));
      if (tops.size > 1 && g.measureText(m[0]).width <= e.clientWidth) seatSplit.push(m[0]);
    }
  });
  const seats = document.querySelectorAll('.seat').length;
  return {brand: !!(q('#brand') && shown(q('#brand'))), labels, W: innerWidth, split, seatSplit, seats,
          onTab: ob ? {x0: ob.left, x1: ob.right, s0: sb.left, s1: sb.right} : null,
          traceNames: window.__live.panels.traceNames ? window.__live.panels.traceNames.slice() : []};
}"""


def test_workspace_and_presentation_read_at_the_workbench_panes(tmp_path):
    """At the frame sizes the OS Optics workbench gives the Viewer (554 x 742, 674 x 810, 298 x 617, 1194 x 1030), in
    Light English and Dark Chinese (``_PANE_GRID``), with the long-named lens on air:
      - the workspace's regions apart and inside the frame, no key label cut (the stage the largest region where the
        frame is 400 px or wider; in the 298 px frame the stacked tabs may take more);
      - the workspace's toolbar keeps every control (its camera controls, AUTO, LIVE) inside the frame (it wraps to a
        further line rather than running off the frame), and no tab's text reaches its underline;
      - the diagnostics drawer open leaves the stage at least as tall as two of the drawer's instruments and shows at
        least one instrument whole (the drawer scrolls the rest); its command rows and activity lanes read whole, no word of a command row broken across two lines;
      - the presentation (the host's layout control) shows no brand corner of its own (the workbench's header names
        the product), no tab, seat, result, row or command label cut by its own box, the case on air's tab whole in
        its strip, no word of a command row broken across two lines, every seat naming its case (in the narrow rail
        too: no word that fits the rail broken across lines), the activity lanes' names whole and never drawn into
        their rate (in the 298 px frame the instruments take the deck's width in turn).
    Full-window screenshots of each."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    ws, channel = _cases_channel(tmp_path)
    with _viewer(channel, tree=ws) as (server, instance_id), _workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for (theme, locale), panes in _PANE_GRID:
                s = _Session(browser, port, server, instance_id, size=panes[0], theme=theme, locale=locale, shots=shots)
                for size in panes:
                    where = f"{size[0]} {theme} {locale}"
                    s.resize(size)
                    s.settle("lens")
                    st, pane = s.state(), s.frame.evaluate(_PANE_JS)
                    # under 400 px the tabs stack (each case's name whole) and may outgrow the stage: the stage then
                    # keeps the drawer's floor below rather than being the largest region
                    _assert_workspace(st, where, stage_largest=size[3] >= 400)
                    for c in pane["controls"]:
                        assert c["x0"] >= -1 and c["x1"] <= pane["W"] + 1 and c["y1"] <= st["regions"]["top"]["y1"] + 1, (
                            where, c, pane["W"])
                    assert pane["tabs"], where
                    for t in pane["tabs"]:
                        assert t["lineShown"] and t["textBottom"] <= t["lineTop"] + 0.5, (where, t)
                    s.shot(f"{size[0]}-{locale}-{theme}")
                    # the diagnostics drawer
                    s.frame.click("#diagbtn")
                    s.settle(None)
                    st, pane = s.state(), s.frame.evaluate(_PANE_JS)
                    _assert_workspace(st, where + " diagnostics", stage_largest=False)
                    inst = pane["instruments"]
                    assert inst and pane["drawer"], (where, pane)
                    unit = min(i["h"] for i in inst)
                    stage_h = pane["stage"]["y1"] - pane["stage"]["y0"]
                    assert stage_h >= 2 * unit - 1, (where, "stage", stage_h, "instrument", unit)
                    assert any(i["visible"] >= i["h"] - 1 for i in inst), (where, inst)
                    for c in pane["controls"]:
                        assert c["x0"] >= -1 and c["x1"] <= pane["W"] + 1, (where, "diagnostics", c)
                    assert not pane["split"], (where, "words broken across lines", pane["split"])
                    s.shot(f"{size[0]}-diagnostics-{locale}-{theme}")
                    s.frame.click("#diagbtn")
                    # the presentation, as the host's layout control switches it
                    s.send({"type": "os-optics.layout", "layout": "presentation"})
                    s.frame.wait_for_function("() => window.__live.workspace.state().layout === 'presentation'",
                                              timeout=5000)
                    # Measure the columns at HOME. A directed close-up intentionally fades their labels out.
                    s.frame.evaluate("() => window.__live.setCamera('wide')")
                    s.settle("lens")
                    s.frame.wait_for_function(_HOME_JS, timeout=10000)
                    s.page.wait_for_timeout(600)
                    pr = s.frame.evaluate(_PRES_JS)
                    assert not pr["brand"], (where, "brand corner shown")
                    cut = [lab for lab in pr["labels"] if lab["cut"]]
                    assert not cut, (where, cut)
                    assert pr["labels"], where
                    o = pr["onTab"]
                    assert o and o["x0"] >= o["s0"] - 1 and o["x1"] <= o["s1"] + 1, (where, o)
                    assert not pr["split"], (where, "words broken across lines", pr["split"])
                    # every seat names its case (the rail of a narrow frame too), its words whole where they fit
                    seat_names = [lab for lab in pr["labels"] if "seat-name" in lab["sel"]]
                    assert pr["seats"] and len(seat_names) == pr["seats"], (where, pr["seats"], seat_names)
                    assert not pr["seatSplit"], (where, "seat words broken across lines", pr["seatSplit"])
                    # the activity lanes' names whole, never run into their rate
                    assert pr["traceNames"] and all(n["within"] and n["whole"] for n in pr["traceNames"]), (
                        where, pr["traceNames"])
                    s.shot(f"{size[0]}-presentation-{locale}-{theme}")
                    s.send({"type": "os-optics.layout", "layout": "workspace"})
                    s.frame.wait_for_function("() => window.__live.workspace.state().layout === 'workspace'",
                                              timeout=5000)
                assert not s.errors, s.errors
                s.close()
        finally:
            browser.close()


#: the presentation in the panes and in a wide frame too short for more than one row of controls
_CROWDED = (_PANES[0], _PANES[1], _PANES[2], ("short-1000x450", 1000, 500, 0, 1), _PANES[3])
#: where the tabs' words, the columns, the reference banner and the origin tags are drawn (a word outside its own box
#: counts where it is drawn; null: not shown)
_CROWDED_JS = """() => {
  const q = s => document.querySelector(s), L = window.__live;
  const box = b => ({x0: b.left, y0: b.top, x1: b.right, y1: b.bottom});
  const at = e => e && e.getClientRects().length ? box(e.getBoundingClientRect()) : null;
  const words = e => { const r = document.createRange(); r.selectNodeContents(e); return box(r.getBoundingClientRect()); };
  const shown = s => [...document.querySelectorAll(s)].filter(e => e.getClientRects().length && e.textContent.trim());
  // (what an ellipsis hides is not drawn)
  const drawn = e => { const w = words(e), b = at(e); return getComputedStyle(e).overflowX === 'visible' ? w
    : {...w, x0: Math.max(w.x0, b.x0), x1: Math.min(w.x1, b.x1)}; };
  return {W: innerWidth, scope: L.scope().state, strip: at(q('.tabs')), seats: at(q('#seats')), results: at(q('#results')),
    top: at(q('#top')), controls: at(q('.top-end')), hist: at(q('#hist')), bar: at(q('#scope-bar')),
    spot: at(q('.f-spots canvas')), stage: L.safeRect().y0 * innerHeight, resultsClip: getComputedStyle(q('#results')).overflowY !== 'visible',
    resultsFit: q('#results').scrollHeight <= q('#results').clientHeight + 1,
    tabs: [...document.querySelectorAll('.tabw')].filter(at).map(w => ({box: at(w), tab: at(w.querySelector('.tab')),
      mark: at(w.querySelector('.st')), words: [...w.querySelectorAll('.org, .who, .act, .label')]
        .filter(e => at(e) && e.textContent).map(e => [e.className, e.textContent, drawn(e)])})),
    tags: shown('.seat-org, .f-org').map(e => [e.className, words(e), at(e), at(e.closest('#seats, #results'))])};
}"""


def test_presentation_keeps_its_tabs_banner_and_tags_apart_in_a_crowded_frame(tmp_path):
    """The presentation at the workbench's panes and in a short wide frame (``_CROWDED``), with three cases, one named as
    long as a name may be, in Chinese and English; first every case as it is, then one held as a reference by a
    conversation that has none:
      - a tab's words stay inside it, clear of its mark, whole in the strip's height, and no tab lies over the next;
      - the reference banner covers neither the seats nor the result: where it is wider than the room between them they
        start under it, the stage too (in the short frame wherever it is);
      - the result fits its column or scrolls in it, never over the history below, the short frame's spot plot in view;
      - where it fits between them they stay where they were;
      - a tag that says whose a seat or a result is stays in its column."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    ws, channel = _cases_channel(tmp_path)
    with _viewer(channel, tree=ws) as (server, instance_id), _workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for theme, locale in (("dark", "zh-CN"), ("light", "en")):
                s = _Session(browser, port, server, instance_id, size=_CROWDED[0], theme=theme, locale=locale, shots=shots)
                s.send({"type": "os-optics.layout", "layout": "presentation"})
                s.frame.wait_for_function("() => window.__live.workspace.state().layout === 'presentation'", timeout=5000)
                s.frame.evaluate("() => window.__live.setCamera('wide')")
                tops: dict = {}
                under = set()
                for state in ("off", "reference"):
                    if state == "reference":
                        s.send({"type": "os-optics.select", "session": "conversation-b", "case": "lens"})
                        s.frame.wait_for_function("() => window.__live.scope().state === 'reference'", timeout=10000)
                    for size in _CROWDED:
                        where = f"{size[0]} {locale} {state}"
                        s.resize(size)
                        s.settle("lens")
                        s.frame.wait_for_function(_HOME_JS, timeout=10000)
                        s.shot(f"crowded-{size[0]}-{state}-{locale}-{theme}")
                        got = s.frame.evaluate(_CROWDED_JS)
                        assert got["scope"] == state and got["tabs"], (where, got)
                        for a, b in zip(got["tabs"], got["tabs"][1:]):
                            assert a["box"]["x1"] <= b["box"]["x0"] + 1, (where, "tabs overlap", a, b)
                        for t in got["tabs"]:
                            assert t["tab"]["y0"] >= got["strip"]["y0"] - 1, (where, "tab above the strip", t)
                            for name, text, w in t["words"]:
                                assert t["tab"]["x0"] <= w["x0"] and w["x1"] <= t["tab"]["x1"] + 1, (where, name, text, w, t)
                                assert w["y0"] >= got["strip"]["y0"] - 1, (where, "cut at the top", name, text, w)
                                assert not t["mark"] or _overlap(w, t["mark"]) <= 1, (where, name, text, w, t["mark"])
                        columns = (got["seats"], got["results"])
                        # the result ends above the history, or scrolls there
                        assert got["resultsClip"] or got["resultsFit"], (where, got)
                        assert got["results"]["y1"] <= got["hist"]["y0"] + 1, (where, got["results"], got["hist"])
                        if size[0] == "short-1000x450":
                            assert got["spot"]["y1"] <= got["results"]["y1"], (where, got["spot"], got["results"])
                            if got["bar"]:
                                assert got["stage"] >= got["bar"]["y1"], (where, got["stage"], got["bar"])
                        if state == "off":
                            tops[size[0]] = [c["y0"] for c in columns]
                            assert got["bar"] is None and not got["tags"], (where, got)
                            continue
                        bar = got["bar"]
                        assert bar and bar["x0"] >= 0 and bar["x1"] <= got["W"], (where, got)
                        assert _overlap(bar, got["controls"]) <= 1, (where, bar, got["controls"])
                        for c in columns:
                            assert _overlap(bar, c) <= 1, (where, "the banner covers a column", bar, c)
                            assert c["y1"] - c["y0"] >= 60, (where, "no room left for a column", c)
                        if bar["x0"] < got["seats"]["x1"] or bar["x1"] > got["results"]["x0"]:
                            under.add(size[0])
                            assert got["stage"] >= bar["y1"], (where, got["stage"], bar)
                        elif size[0] == "pane-1920x1080":
                            assert [c["y0"] for c in columns] == tops[size[0]], (where, columns, tops[size[0]])
                        assert {t[0].split()[0] for t in got["tags"]} == {"seat-org", "f-org"}, (where, got["tags"])
                        for name, w, b, col in got["tags"]:
                            for r in (w, b):
                                assert col["x0"] <= r["x0"] and r["x1"] <= col["x1"] + 0.5, (where, name, r, col)
                assert under == {"pane-1280x792", "pane-1024x700"}, under
                assert not s.errors, s.errors
                s.close()
        finally:
            browser.close()


#: the presentation's two side columns (frame CSS px): each column's box, the bottom of its entries (the seats; the
#: results' featured result and rows) and what its ::before pseudo-element draws (a panel behind the column, or none)
_SIDES_JS = """() => {
  const out = {};
  for (const [k, entries] of [['seats', '.seat'], ['results', '.feat, .rrow']]) {
    const col = document.getElementById(k), b = col.getBoundingClientRect(), pc = getComputedStyle(col, '::before');
    let bottom = b.top, n = 0;
    col.querySelectorAll(entries).forEach(e => { const r = e.getBoundingClientRect();
      if (r.width && r.height) { bottom = Math.max(bottom, r.bottom); n++; } });
    const bg = pc.backgroundColor.match(/[\\d.]+/g) || [];
    const paints = !['none', 'normal'].includes(pc.content) && pc.display !== 'none' && ((bg.length > 3 ? +bg[3] : bg.length ? 1 : 0) > 0
      || parseFloat(pc.borderTopWidth) > 0 || pc.boxShadow !== 'none' || pc.backgroundImage !== 'none');
    out[k] = {x0: b.left, x1: b.right, y0: b.top, y1: b.bottom, entries: bottom, n, before: {content: pc.content, paints}};
  }
  return out;
}"""
#: the side columns' texts (their contrast is read against what is drawn around them)
_SIDE_TEXTS = (".seat-name, .seat-who, .seat-n, .run .rp, .run .rl, .run .ra, .run .rs, .f-seat, .f-proj, .f-label, .f-att, "
               ".f-unit, .f-phase, .f-spots .rms, .rrow .rp, .rrow .rl, .rrow b")
_SIDE_SIZES = (_PANES[0], ("full-1600x1000", 1600, 1000, 0, 1))
#: (theme, sizes): the ordinary run has Light (whose columns once had panels) at both sizes, Dark in the pane
_SIDE_GRID = vb._sweep((("light", _SIDE_SIZES), ("dark", _SIDE_SIZES[:1])),
                       (("light", _SIDE_SIZES), ("dark", _SIDE_SIZES)))
#: the page's layout at HOME (the director's close-up recedes the side columns to slim edges)
_HOME_JS = "() => +(document.getElementById('live-app').style.getPropertyValue('--k') || 0) < 0.01"


def _stage_shot(s: "_Session", name: str | None = None) -> bytes:
    """A full-window screenshot that holds the 3D stage's drawing. A headless capture now and then holds a frame
    without it (the backdrop, floor and bench all missing, the canvases over it drawn: vb._StagePixels.measure); a
    capture where none of the bench's hardware points stands at 1.1:1 against the stage is taken again, two frames
    later (kept as ``name``). Three such captures in a row fail here, with the last one kept, so a later assertion
    never judges the colours of a stage that was not drawn."""
    ox, oy, vw = s.page.evaluate("() => { const b = document.getElementById('viewer').getBoundingClientRect(); "
                                 "return [b.left, b.top, innerWidth]; }")

    def at(b):
        return {**b, "x0": b["x0"] + ox, "x1": b["x1"] + ox, "y0": b["y0"] + oy, "y1": b["y1"] + oy}

    png = b""
    for _ in range(3):
        s.frame.evaluate(_TWO_FRAMES_JS)
        png = s.shot(name) if name else s.page.screenshot()
        rect, pts = s.frame.evaluate(vb._LIVE_STAGE_RECT_JS), s.frame.evaluate(vb._LIVE_STAGE_POINTS_JS)
        hw = [[x + ox, y + oy] for x, y in (pts or {}).get("hardware", [])]
        got = s.reader.evaluate(vb._PIXELS_JS, {"png": base64.b64encode(png).decode(), "sets": {}, "win": 1,
                                                "rect": {**at(rect), "covers": [at(c) for c in rect["covers"]], "w": vw},
                                                "hw": hw, "region": []})
        if not got["hardware"] or any(h["c"] >= 1.1 for h in got["hardware"]):
            return png
    kept = s.shots / f"{name or 'stage'}-missing.png"
    kept.write_bytes(png)
    raise AssertionError(f"three captures in a row hold no 3D stage: the last one is {kept}")


def test_a_stage_missing_from_every_capture_is_reported_with_the_last_picture(tmp_path):
    """Three captures without the stage's drawing fail as such and keep the last one; one that holds it is returned."""
    def session(contrasts):
        pictures = iter([b"one", b"two", b"three"])
        contrast = iter(contrasts)

        def frame(js):
            return {"covers": [], "x0": 0, "x1": 9, "y0": 0, "y1": 9} if js == vb._LIVE_STAGE_RECT_JS else {
                "hardware": [[1, 1]]} if js == vb._LIVE_STAGE_POINTS_JS else None

        return SimpleNamespace(
            shots=tmp_path, frame=SimpleNamespace(evaluate=frame),
            page=SimpleNamespace(evaluate=lambda _js: [0, 0, 9], screenshot=lambda: next(pictures)),
            reader=SimpleNamespace(evaluate=lambda _js, _arg: {"hardware": [{"c": next(contrast)}]}))

    assert _stage_shot(session([1.0, 1.4])) == b"two"
    assert not list(tmp_path.iterdir())
    with pytest.raises(AssertionError, match="no 3D stage.*stage-missing.png"):
        _stage_shot(session([1.0, 1.0, 1.0]))
    assert (tmp_path / "stage-missing.png").read_bytes() == b"three"


def test_light_presentation_floats_its_seats_and_results_on_the_stage(tmp_path):
    """The presentation (the host's layout control) in Light, as in Dark: the seats (left) and the results (right) float
    on the stage, with no panel behind either column. In the workbench's 554 x 742 pane and across a 1600 x 1000
    window (``_SIDE_GRID``), with three cases on air: neither column's ::before draws a panel, the column below its
    entries is drawn as the stage (its L* the same with the column hidden), and in Light the seats' names, agents and
    runs and the results' labels read at 4.5:1 (3:1 large) against what is drawn around them. Full-window screenshots of
    each (``presentation-sides-<size>-<theme>``)."""
    import types

    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    ws, channel = _cases_channel(tmp_path)
    problems: list = []   # every size and theme is drawn (and shot) before the findings are asserted
    with _viewer(channel, tree=ws) as (server, instance_id), _workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for theme, sizes in _SIDE_GRID:
                s = _Session(browser, port, server, instance_id, size=sizes[0], theme=theme, locale="en",
                             shots=shots)
                s.send({"type": "os-optics.layout", "layout": "presentation"})
                s.frame.wait_for_function("() => window.__live.workspace.state().layout === 'presentation'",
                                          timeout=5000)
                # the wide camera: the HOME shot, the seats and the results beside the stage (a close-up recedes them)
                s.frame.evaluate("() => window.__live.setCamera('wide')")
                for size in sizes:
                    where = f"{size[0]} {theme}"
                    s.resize(size)
                    s.settle("lens")
                    s.frame.wait_for_function(_HOME_JS, timeout=10000)
                    s.page.wait_for_timeout(600)
                    shown = _stage_shot(s, f"presentation-sides-{size[0]}-{theme}")
                    sides = s.frame.evaluate(_SIDES_JS)
                    # the column with its entries hidden: what the stage draws there on its own
                    s.frame.evaluate("() => ['seats', 'results'].forEach(k => "
                                     "document.getElementById(k).style.visibility = 'hidden')")
                    bare = _stage_shot(s)
                    s.frame.evaluate("() => ['seats', 'results'].forEach(k => "
                                     "document.getElementById(k).style.visibility = '')")
                    s.frame.evaluate(_TWO_FRAMES_JS)
                    for k, col in sides.items():
                        assert col["n"] >= 2, (where, k, col)
                        if col["before"]["paints"]:
                            problems.append((where, k, "a panel behind the column", col["before"]))
                        below = {"x0": col["x0"] + 2, "x1": col["x1"] - 2, "y0": col["entries"] + 16, "y1": col["y1"] - 4}
                        # (a patch tall enough to sample the stage's L*: the columns end above 04's 44 px band, which
                        # leaves about 36 px under the results' entries in the workbench pane)
                        assert below["y1"] - below["y0"] >= 30, (where, k, col)
                        a, b = s.lstar(shown, below), s.lstar(bare, below)
                        print(where, k, "below the entries: L* shown", a, "bare", b)
                        if any(abs(a[q] - b[q]) > 1.5 for q in ("p10", "p50", "p90")):
                            problems.append((where, k, "the column is drawn over the stage", a, b))
                    texts = vb._frame_texts(types.SimpleNamespace(reader=s.reader), s.frame, s.page.locator("#viewer"),
                                            _SIDE_TEXTS)
                    for t in texts:
                        print(where, t["sel"], repr(t["text"][:24]), t["color"], t["back"], round(t["contrast"], 2))
                    names = [t for t in texts if "seat-name" in t["sel"]]
                    assert len(names) >= 2, (where, names)
                    if theme == "light":
                        problems += [(where, t["sel"], t["text"], t["color"], t["back"], round(t["contrast"], 2))
                                     for t in texts if t["contrast"] < t["needs"]]
                assert not s.errors, s.errors
                s.close()
        finally:
            browser.close()
    assert not problems, problems


#: frames too short for the whole result strip, and (the last two) as tall as it needs, narrow and wide
_SHORT = (("short-555x400", 900, 450, 555, 1), ("short-555x360", 900, 410, 555, 1), ("short-555x320", 900, 370, 555, 1),
          ("short-298x440", 1024, 490, 298, 1), ("short-298x400", 1024, 450, 298, 1), ("short-298x320", 1024, 370, 298, 1),
          ("short-674x360", 1400, 410, 674, 1))
_TALL = (_PANES[0], _PANES[3])
#: the Results panel at each place it scrolls to: how much of each reading is in view (0 to 1), and whether the count
#: ever shows without what the Engine says of the model behind it
_STRIP_JS = """() => {
  const q = s => document.querySelector(s), r = q('#results'), was = r.scrollTop, most = r.scrollHeight - r.clientHeight;
  const seen = e => { const b = e.getBoundingClientRect(), v = r.getBoundingClientRect();
    return Math.max(0, Math.min(b.bottom, v.bottom, innerHeight) - Math.max(b.top, v.top)) / b.height; };
  const readings = {}, alone = [];
  const parts = {project: '.f-proj', version: '.f-label', count: '.f-score b', status: '.f-model', field: '.lab span',
                 rms: '.lab .rms', scale: '.lab .ring'};
  for (let y = 0; y <= most; y += 2) {
    r.scrollTop = y;
    const now = {};
    for (const [k, s] of Object.entries(parts)) if (q('.feat ' + s)) {
      now[k] = seen(q('.feat ' + s)); readings[k] = Math.max(readings[k] || 0, now[k]);
    }
    if ('status' in now && now.count > 0.5 && now.status < 0.5) alone.push([y, now.count, now.status]);
  }
  r.scrollTop = was;
  const b = r.getBoundingClientRect(), sign = q('#results-more'), top = q('#top').getBoundingClientRect();
  return {most, at: was, readings, alone, x: b.left + 60, y: (b.top + b.bottom) / 2, sign: sign && !sign.hidden ? sign.textContent : '',
    focusable: r.tabIndex === 0, tree: q('#dtree').clientHeight, treeTitle: q('#dtree .vt-h') ? q('#dtree .vt-h').offsetHeight : 0,
    // the toolbar's controls stay on it
    spill: Math.max(...[...document.querySelectorAll('.top-end > *')].map(e => e.getBoundingClientRect().bottom)) - top.bottom};
}"""


def test_workbench_keeps_a_chosen_receiver_across_locale_and_layout_changes(tmp_path):
    """No targets. A narrow host can still select a receiver and see counts for that plane alone."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright
    from tests.test_live_receivers import _test_project

    doc = _test_project()
    doc["targets"] = []
    project, channel = tmp_path / "input.json", tmp_path / "channel"
    project.write_text(json.dumps(doc), encoding="utf-8")
    vb._live_run(channel, project, tmp_path / "run", case="probes", case_title="Receivers")
    with _viewer(channel) as (server, identity), _workbench(server.url) as port, sync_playwright() as playwright:
        with playwright.chromium.launch(executable_path=browser_path, headless=True) as browser:
            s = _Session(browser, port, server, identity, size=_SHORT[0], theme="light", locale="en", shots=_shots(tmp_path))
            frame = s.frame
            frame.evaluate("() => window.__live.hold('probes')")
            frame.wait_for_selector("#receiver-id", timeout=30000)
            assert frame.input_value("#receiver-id") == ""
            assert not frame.query_selector(".receiver-records")
            assert frame.evaluate("() => window.__live.stage.model.anchors().image") is None
            frame.select_option("#receiver-id", "first")
            frame.check("#receiver-only")
            frame.locator(".receivers:not(.sides) summary").click()
            frame.select_option("#receiver-path", "plane")
            assert "sampled crossings" in frame.inner_text(".receiver-records")
            s.resize(_TALL[0])
            s.host("dark", "zh-CN")
            frame.wait_for_function("() => document.querySelector('.receiver-records').innerText.includes('采样交点')")
            assert frame.input_value("#receiver-id") == "first" and frame.is_checked("#receiver-only")
            assert frame.input_value("#receiver-path") == "plane"
            assert frame.is_visible("#receiver-path")
            assert not s.errors
            s.close()


def test_a_short_frame_keeps_the_results_readings_in_reach(tmp_path):
    """The result strip in frames too short for it (``_SHORT``), with the lens (5/5) and the light sheet (1/1, and an
    Engine status that is undetermined), the design tree closed and open: every reading can be scrolled into view whole
    (by wheel, touch and keyboard), the strip's header says that there is more and which way, the count is never in view
    without the Engine's status, another case's result starts from its top, and the toolbar's controls stay on it.
    Where the result fits there is no sign, and nothing to focus."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright
    from tests.test_live_result_card_browser import _unknown_loss_sheet

    shots = _shots(tmp_path)
    ws, channel = _cases_channel(tmp_path, beam_project=_unknown_loss_sheet(tmp_path / "sheet.json"))
    with _viewer(channel, tree=ws) as (server, instance_id), _workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for theme, locale, more, sizes in (("dark", "en", "More", _SHORT), ("light", "zh-CN", "更多", _SHORT[2:5])):
                s = _Session(browser, port, server, instance_id, size=sizes[0], theme=theme, locale=locale, shots=shots)
                for size in sizes:
                    s.resize(size)
                    for tree in (False, True):
                        if tree:
                            s.frame.click("#treebtn")
                        for case in ("beam",) if tree else ("lens", "beam"):
                            where = f"{size[0]} {case} {locale}{' tree' if tree else ''}"
                            s.settle(case)
                            s.shot(where.replace(" ", "-"))
                            got = s.frame.evaluate(_STRIP_JS)
                            assert got["at"] == 0 and got["spill"] <= 1, (where, got)
                            assert ("status" in got["readings"]) == (case == "beam"), (where, got)
                            assert len(got["readings"]) >= 6 and min(got["readings"].values()) > 0.98, (where, got)
                            assert not got["alone"], (where, got)
                            assert got["sign"] == (f"{more} ↓" if got["most"] > 1 else ""), (where, got)
                            assert got["focusable"] == (got["most"] > 1), (where, got)
                            assert not tree or got["tree"] >= got["treeTitle"], (where, got)
                            if tree:
                                _scroll_the_strip(s, got, more, where)
                            if case == "lens":   # (left at its end, for the next case to start from its top)
                                s.frame.evaluate("m => { document.getElementById('results').scrollTop = m; }", got["most"])
                        if tree:
                            s.frame.click("#treebtn")
                # the sign follows the page's language
                s.resize(_SHORT[2])
                s.settle("beam")
                assert s.frame.inner_text("#results-more") == f"{more} ↓"
                for lang, word in (("en", "More"), ("zh-CN", "更多"), ("en", "More")):
                    s.host(theme, lang)
                    assert s.frame.inner_text("#results-more") == f"{word} ↓", lang
                for size in _TALL:
                    s.resize(size)
                    s.settle("beam")
                    got = s.frame.evaluate(_STRIP_JS)
                    assert got["most"] <= 1 and got["sign"] == "" and not got["focusable"], (size[0], got)
                assert not s.errors, s.errors
                s.close()
        finally:
            browser.close()


#: frames too short for the stage's two rows of instruments and the drawer under them, narrow and wide
_SHORT_DRAWER = (("drawer-555x480", 900, 530, 555, 1), ("drawer-440x500", 1024, 550, 440, 1),
                 ("drawer-298x480", 1024, 530, 298, 1), ("drawer-1000x400", 1000, 450, 0, 1), ("drawer-800x360", 800, 410, 0, 1))


def test_a_short_frame_gives_the_open_drawer_a_row_of_instruments(tmp_path):
    """Diagnostics open in short frames (``_SHORT_DRAWER``): the toolbar keeps its controls, the first instrument shows
    whole, the stage keeps a few lines' height and nothing lies over anything else."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    ws, channel = _cases_channel(tmp_path)
    with _viewer(channel, tree=ws) as (server, instance_id), _workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            s = _Session(browser, port, server, instance_id, size=_SHORT_DRAWER[0], theme="dark", locale="en", shots=shots)
            s.frame.click("#diagbtn")
            for size in _SHORT_DRAWER:
                s.resize(size)
                s.settle("lens")
                s.shot(size[0])
                st, pane = s.state(), s.frame.evaluate(_PANE_JS)
                _assert_workspace(st, size[0], stage_largest=False)
                for c in pane["controls"]:
                    assert c["y1"] <= st["regions"]["top"]["y1"], (size[0], c, st["regions"]["top"])
                assert any(i["visible"] >= i["h"] - 1 for i in pane["instruments"]), (size[0], pane)
                assert pane["stage"]["y1"] - pane["stage"]["y0"] >= 70, (size[0], pane["stage"])
            assert not s.errors, s.errors
            s.close()
        finally:
            browser.close()


#: the card of a page without a run: its words, where it is, and where the camera's shot ends
_START_JS = """() => { const c = document.getElementById('scope-card'), L = window.__live;
  if (!c || !c.getClientRects().length) return null;
  const b = c.getBoundingClientRect(), t = document.getElementById('top').getBoundingClientRect(), h = document.getElementById('hist').getBoundingClientRect();
  return {why: c.dataset.why, title: c.querySelector('.sc-title').textContent, command: c.querySelector('.sc-sub').textContent,
    x0: b.left, y0: b.top, x1: b.right, y1: b.bottom, W: innerWidth, top: t.bottom, foot: h.height ? h.top : innerHeight,
    shot: L.safeRect().y1 * innerHeight, bench: !!L.stage.model}; }"""
_START = {"en": "No live run yet. Start one with this command and it appears here:", "zh-CN": "还没有实时运行。用此命令启动后会显示在这里："}


@pytest.mark.parametrize("own", [True, False], ids=["workspace-channel", "named-channel"])
def test_a_page_without_a_run_says_how_to_start_one(tmp_path, own):
    """An empty channel, in both layouts, languages and a narrow and a wide frame: one sentence and the command, at the
    stage's foot, the opened Project's bench framed above it; ``--channel`` only where a run would not find the channel
    by itself. A conversation's waiting card takes its place, the whole workspace shows
    it again, and the first run puts it away."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    channel = tmp_path / "ws" / (".os-optics/live" if own else "channel")
    channel.mkdir(parents=True)
    command = "os-optics-kit live run PROJECT --out-dir RUN --case ID"
    if not own:
        command += f' --channel "{channel.as_posix()}"'
    attempt = None
    with _viewer(channel) as (server, instance_id), _workbench(server.url) as port, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            s = _Session(browser, port, server, instance_id, size=_PANES[0], theme="dark", locale="en", shots=shots)
            s.frame.wait_for_function("() => window.__live.stage.model", timeout=30000)
            for layout in ("workspace", "presentation"):
                s.send({"type": "os-optics.layout", "layout": layout})
                s.frame.wait_for_function("l => window.__live.workspace.state().layout === l", arg=layout, timeout=5000)
                for size, locale in ((_PANES[2], "zh-CN"), (_PANES[3], "en"), (_CROWDED[3], "en")):
                    where = f"start-{layout}-{size[0]}-{locale}"
                    s.host("dark", locale)
                    s.resize(size)
                    s.settle(None)
                    s.shot(where)
                    got = s.frame.evaluate(_START_JS)
                    assert got and (got["why"], got["title"], got["command"]) == ("start", _START[locale], command), (where, got)
                    assert got["x0"] >= 0 and got["x1"] <= got["W"] and got["top"] <= got["y0"] and got["y1"] <= got["foot"], (where, got)
                    assert got["bench"] and got["shot"] <= got["y0"] + 5, (where, got)
            s.send({"type": "os-optics.select", "session": "conversation-b"})
            s.frame.wait_for_function("() => window.__live.scope().state === 'waiting'", timeout=10000)
            got = s.frame.evaluate(_START_JS)
            assert got["why"] == "waiting" and "conversation" in got["title"] and "live run" not in got["command"], got
            # the whole workspace holds no run either: choosing it, as that card offers, does not leave the page silent
            s.frame.evaluate("() => { const e = document.getElementById('scopesel'); e.value = 'workspace'; e.dispatchEvent(new Event('change')); }")
            s.frame.wait_for_function("() => window.__live.scope().state === 'workspace'", timeout=10000)
            got = s.frame.evaluate(_START_JS)
            assert got and (got["why"], got["command"]) == ("start", command), got
            assert not s.errors, s.errors
            s.close()
            s = _Session(browser, port, server, instance_id, size=_PANES[0], theme="dark", locale="en", shots=shots)
            s.frame.wait_for_function("() => window.__live.live.loaded", timeout=10000)
            assert s.frame.evaluate(_START_JS)["why"] == "start"
            attempt = vb._LiveAttempt(channel, "first", vb._live_project(tmp_path / "first.json", 0.001))
            s.frame.wait_for_function("() => document.getElementById('scope-card').hidden", timeout=15000)
            assert not s.errors, s.errors
            s.close()
        finally:
            if attempt:
                attempt.end(4)
            browser.close()


def _scroll_the_strip(s: "_Session", got: dict, more: str, where: str) -> None:
    """To the strip's end and back by the wheel, a finger and the keyboard, as a user would."""
    off = s.page.evaluate("() => { const b = document.getElementById('viewer').getBoundingClientRect(); return [b.left, b.top]; }")
    x, y = off[0] + got["x"], off[1] + got["y"]

    def rests(at: float, sign: str) -> None:
        try:
            s.frame.wait_for_function("([m, t]) => Math.abs(document.getElementById('results').scrollTop - m) <= 1 && "
                                      "document.getElementById('results-more').textContent === t",
                                      arg=[at, f"{more} {sign}"], timeout=5000)
        except Exception as e:
            raise AssertionError((where, at, sign, s.frame.evaluate(_STRIP_JS))) from e

    cdp = s.ctx.new_cdp_session(s.page)

    def drag(by: float) -> None:
        for step in range(9):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove" if step else "touchStart",
                                                  "touchPoints": [{"x": x, "y": y + step * by / 8}]})
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})

    def key(name: str) -> None:
        s.frame.focus("#results")
        s.page.keyboard.press(name)

    s.page.mouse.move(x, y)
    for forth, back in ((lambda: s.page.mouse.wheel(0, 400), lambda: s.page.mouse.wheel(0, -400)),
                        (lambda: drag(-200), lambda: drag(200)), (lambda: key("End"), lambda: key("Home"))):
        forth()
        rests(got["most"], "↑")
        back()
        rests(0, "↓")
    cdp.detach()
