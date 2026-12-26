"""Real-browser checks of the Live page's scope: whose design it shows when the workbench names the focused
conversation (os-optics.select {session, lineage}, after the host's proof; capability "scope").

  - before any conversation is named (standalone, or an older host) the page is unchanged: every case, AUTO over all;
  - conversation B with nothing published yet: an empty stage under "Waiting for this conversation's first
    visualization",
    no AUTO featuring of A's result, no home bench, "targets met" reads —, the other cases' tabs tagged "From another
    conversation" or "Not linked to a conversation"; the selection echoes scope "waiting";
  - B holding A's case: a persistent "Reference result, not this conversation's" banner, echoed as "reference"; Back returns to
    the waiting card;
  - B publishes: B's run replaces the waiting card as it arrives ("own"), the counts are B's;
  - back to A: A's design as it was; to B again: B's;
  - English and Chinese;
  - a case B continues from A's is B's (featured with B's attempt), A's version labelled "earlier conversation", while
    A, returning, still sees its own attempt with B's version labelled "later conversation";
  - a conversation rewound from B (lineage) sees B's design;
  - an archived case comes back, tab and all, for the conversation that published it.
Ownership is the session ``live run`` recorded (``--session``); the Engine runs for real.
"""

from __future__ import annotations

import pytest

from os_optics_kit.live.capture import SESSION_ENVS
from tests import test_viewer_browser as vb

#: what the page shows about its scope: state, cards, featured case, counts, the tabs' origin tags and the stage (a bench
#: in the 3D scene or the camera director, the curtain down)
_SCOPE_JS = """() => { const L = window.__live, q = id => document.getElementById(id);
  const vis = e => !!e && !e.hidden && getComputedStyle(e).display !== 'none';
  const card = q('scope-card'), bar = q('scope-bar');
  return {scope: L.scope(), data: q('live-app').getAttribute('data-scope'),
    card: vis(card) ? card.querySelector('.sc-title').textContent : null,
    bar: vis(bar) ? {title: bar.querySelector('.sb-title').textContent, sub: bar.querySelector('.sb-sub').textContent,
                     origin: bar.getAttribute('data-origin'), back: bar.querySelector('.sb-back').textContent} : null,
    featured: L.selector.featured, auto: L.selector.auto, attempt: L.show.attemptKey, model: !!L.show.model,
    nums: L.panels.debug().nums,
    stage: {model: !!L.stage.model, director: !!L.director.model,
            curtain: ['down', 'hold'].some(c => q('curtain').classList.contains(c))},
    tabs: Object.fromEntries(Array.from(document.querySelectorAll('#tabs-track .tabw')).map(w => {
      const t = w.querySelector('.tab');
      return [t.querySelector('.label').textContent, [t.querySelector('.org').textContent, t.getAttribute('data-origin')]];
    }))}; }"""
#: the version tree's rows: version -> its origin tag
_TREE_ORIGINS_JS = """() => Object.fromEntries(Array.from(document.querySelectorAll('#vtree [role=treeitem]')).map(r =>
  [r.getAttribute('data-v'), (r.querySelector('.vt-org') || {}).textContent || '']))"""
_ECHO_JS = """() => { const s = window.__msgs.filter(m => m.fromViewer && m.data.type === 'os-optics.selection');
  return s.length ? s[s.length - 1].data : null; }"""


@pytest.fixture(autouse=True)
def _no_session_env(monkeypatch):
    """Runs record only the session a test names (the host's variables of the machine running the tests are cleared)."""
    for name in SESSION_ENVS:
        monkeypatch.delenv(name, raising=False)


#: switch the Live page to a scope and watch, from that call on, for a frame or curtain change where the switch's curtain
#: has come down and is up again while a bench is on the stage or in the camera director (window.__staleWatch)
_STALE_WATCH_JS = """s => { const L = window.__live, c = document.getElementById('curtain');
  const covered = () => ['down', 'hold'].some(k => c.classList.contains(k));
  const R = window.__staleWatch = {down: false, frames: 0, stale: [], stop: false};
  const t0 = performance.now();
  const check = why => {
    if (covered()) { R.down = true; return }
    if (R.down && (L.stage.model || L.director.model))
      R.stale.push([why, Math.round(performance.now() - t0), !!L.stage.model, !!L.director.model]);
  };
  new MutationObserver(() => check('curtain')).observe(c, {attributes: true, attributeFilter: ['class']});
  const frame = () => { R.frames++; check('frame'); if (!R.stop) requestAnimationFrame(frame) };
  L.scopeTo(s); check('call'); requestAnimationFrame(frame);
}"""


def _scope(page_or_frame) -> dict:
    return page_or_frame.evaluate(_SCOPE_JS)


def _wait_scope(frame, condition: str, timeout: float = 30000) -> dict:
    """Waits until ``condition`` (JS over ``S``, the page's scope state of _SCOPE_JS) holds; returns that state."""
    frame.wait_for_function("() => { const S = (" + _SCOPE_JS + ")(); try { return !!(" + condition + "); } "
                            "catch (e) { return false; } }", timeout=timeout)
    return _scope(frame)


def test_live_scope_follows_the_focused_conversation_in_the_workbench(tmp_path):
    """A -> B waiting -> B holds A's result (reference) -> B published -> A -> B, embedded after the host's proof,
    English and Chinese, with the selection echoing the scope."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.viewer import embed, endpoint

    ws = tmp_path / "ws"
    channel = ws / "channel"
    alpha = vb._live_project(ws / "alpha.json", 0.001)
    vb._live_run(channel, alpha, ws / "run-a1", case="alpha", case_title="Alpha expander", agent="agent-a",
                 session="conversation-a")
    legacy = vb._live_project(ws / "legacy.json", 0.002)
    vb._live_run(channel, legacy, ws / "run-l1", case="legacy", case_title="Legacy relay", agent="agent-l")
    instance_id, secret = endpoint.new_identity()
    config = embed.EmbedConfig(instance_id=instance_id, workspace=str(ws), secret=secret,
                               parent_origins=vb._LOOPBACK_PARENTS)
    with vb.ViewerSession(vb.resolve_target(alpha), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        with vb.LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0, live_channel=channel,
                                  embed=config) as server, \
                vb._workbench_pages(server.url, lambda port: f"http://localhost:{port}/sibling.html",
                                    frame=(1280, 800)) as port, \
                sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page = browser.new_page(viewport={"width": 1300, "height": 820}, locale="en-US")
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/parent.html", wait_until="load")
                page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
                frame = vb._viewer_frame(page, server.url.rstrip("/"))
                assert frame is not None
                frame.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
                frame.wait_for_function("() => window.__osOpticsEmbed && window.__osOpticsEmbed.instanceId()",
                                        timeout=10000)
                vb._wait_atts(frame, "A['alpha/1'] && L.isCurrent(A['alpha/1']) && A['legacy/1'] "
                                     "&& L.isCurrent(A['legacy/1'])")
                select = {"type": "os-optics.select", "v": 1}

                # no conversation named: the page as before (every case, AUTO features one, no scope furniture)
                before = _scope(frame)
                assert before["scope"]["state"] == "off" and before["data"] == "off", before
                assert before["card"] is None and before["bar"] is None and before["featured"] in ("alpha", "legacy")
                assert before["tabs"] == {"Alpha expander": ["", None], "Legacy relay": ["", None]}, before
                assert frame.locator("#scope-card").count() == 0

                # a session before the proof is ignored
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b"})
                page.wait_for_timeout(800)
                assert _scope(frame)["scope"]["state"] == "off"

                # the proof: ready announces the capability
                page.evaluate("m => window.toViewer(m)", vb._challenge(vb._nonce(), instance_id))
                page.wait_for_function("() => window.__msgs.some(m => m.fromViewer "
                                       "&& m.data.type === 'os-optics.ready')", timeout=10000)
                ready = page.evaluate("() => window.__msgs.find(m => m.fromViewer "
                                      "&& m.data.type === 'os-optics.ready').data")
                assert "scope" in ready.get("capabilities", []), ready

                # conversation A: its own case, featured
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a", "context": str(ws)})
                a = _wait_scope(frame, "S.scope.state === 'own' && S.featured === 'alpha' && S.attempt === 'alpha/1'")
                assert a["scope"]["own"] == ["alpha"] and a["card"] is None and a["bar"] is None, a
                assert a["tabs"] == {"Alpha expander": ["", None],
                                     "Legacy relay": ["Not linked to a conversation", "unlinked"]}, a
                page.wait_for_function("() => { const s = (" + _ECHO_JS + ")(); return s && s.scope === 'own'; }",
                                       timeout=10000)

                # conversation B, nothing published: waiting, A's result not presented as B's
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b", "context": str(ws)})
                # (the deck's counts follow at their next refresh, four a second)
                b = _wait_scope(frame, "S.scope.state === 'waiting' && S.card && !S.model && S.nums.met === '—' "
                                       "&& S.nums.done === '0'")
                assert b["card"] == "Waiting for this conversation's first visualization", b
                assert b["featured"] is None and b["attempt"] is None and b["model"] is False and b["auto"] is True, b
                assert b["nums"]["met"] == "—" and b["nums"]["done"] == "0", b
                assert b["tabs"] == {"Alpha expander": ["From another conversation", "other"],
                                     "Legacy relay": ["Not linked to a conversation", "unlinked"]}, b
                assert b["scope"]["own"] == [] and b["data"] == "waiting", b
                page.wait_for_function("() => { const s = (" + _ECHO_JS + ")(); return s && s.scope === 'waiting' "
                                       "&& s.case === null && s.attempt === null; }", timeout=10000)

                # B holds A's case: a reference, labelled as such until B goes back
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b", "case": "alpha"})
                r = _wait_scope(frame, "S.scope.state === 'reference' && S.bar && S.attempt === 'alpha/1'")
                assert r["bar"]["title"] == "Reference result, not this conversation's" and r["bar"]["origin"] == "other", r
                assert r["bar"]["back"] == "← Back to this conversation", r
                assert "another conversation" in r["bar"]["sub"] and r["card"] is None, r
                page.wait_for_function("() => { const s = (" + _ECHO_JS + ")(); return s && s.scope === 'reference' "
                                       "&& s.case === 'alpha'; }", timeout=10000)
                page.wait_for_timeout(2500)   # AUTO does not take it back while held: the banner stays
                assert _scope(frame)["bar"] is not None
                frame.locator("#scope-bar .sb-back").click()
                back = _wait_scope(frame, "S.scope.state === 'waiting' && S.card && !S.bar")
                assert back["featured"] is None and back["auto"] is True, back

                # Chinese: the same states in the host's language
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "zh-CN"})
                zh = _wait_scope(frame, "S.card === '正在等待本对话的首次可视化'")
                assert zh["tabs"]["Alpha expander"][0] == "来自其他对话", zh
                assert zh["tabs"]["Legacy relay"][0] == "未关联到对话", zh
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b", "case": "legacy"})
                zr = _wait_scope(frame, "S.scope.state === 'reference' && S.bar")
                assert zr["bar"]["title"] == "参考结果，不属于本对话" and zr["bar"]["origin"] == "unlinked", zr
                assert zr["bar"]["sub"] == "在任何对话之外发布，不能作为本对话工作的证据。", zr
                frame.locator("#scope-bar .sb-back").click()
                _wait_scope(frame, "S.scope.state === 'waiting'")
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "en"})
                _wait_scope(frame, "S.card === \"Waiting for this conversation's first visualization\"")

                # B publishes its own design: it replaces the waiting card as it arrives
                beta = vb._live_project(ws / "beta.json", 0.003)
                vb._live_run(channel, beta, ws / "run-b1", case="beta", case_title="Beta telescope", agent="agent-b",
                             session="conversation-b")
                p = _wait_scope(frame, "S.scope.state === 'own' && S.featured === 'beta' && S.attempt === 'beta/1' "
                                       "&& S.model && !S.card && S.nums.done === '1'", timeout=60000)
                assert p["scope"]["own"] == ["beta"] and p["bar"] is None, p
                page.wait_for_timeout(1000)
                assert _scope(frame)["nums"]["done"] == "1"   # B's one run, not A's or the unlinked one
                assert p["tabs"]["Beta telescope"] == ["", None], p
                page.wait_for_function("() => { const s = (" + _ECHO_JS + ")(); return s && s.scope === 'own' "
                                       "&& s.case === 'beta'; }", timeout=10000)

                # back to A: A's design as it was
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a"})
                ra = _wait_scope(frame, "S.scope.state === 'own' && S.featured === 'alpha' && S.attempt === 'alpha/1'")
                assert ra["tabs"]["Beta telescope"] == ["From another conversation", "other"], ra
                assert ra["card"] is None and ra["bar"] is None, ra

                # and to B again: B's
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b"})
                _wait_scope(frame, "S.scope.state === 'own' && S.featured === 'beta' && S.attempt === 'beta/1'")
                assert errors == [], errors
            finally:
                browser.close()


def test_live_scope_continuation_lineage_and_archived_case(tmp_path):
    """Standalone (scoped through the page's own hook, as the bridge does): a case B continued from A's is B's, A's
    version labelled "earlier conversation", and still A's own attempt for A (B's version "later conversation"); a
    conversation rewound from B sees B's design; an archived case returns with its tab for the conversation that
    published it, and stays archived for the others."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.live.registry import RETENTION_S

    channel = tmp_path / "channel"
    olden = vb._live_project(tmp_path / "o" / "olden.json", 0.004)
    vb._live_run(channel, olden, tmp_path / "run-o", case="olden", case_title="Olden lens", agent="agent-o",
                 session="conversation-o")
    vb._age_channel_results(channel, RETENTION_S + 3600.0)
    vb._archive_case(channel, "olden", RETENTION_S + 3600.0)
    first = vb._live_project(tmp_path / "g" / "gamma.json", 0.001)
    vb._live_run(channel, first, tmp_path / "run-g1", case="gamma", case_title="Gamma relay", agent="agent-a",
                 session="conversation-a")
    second = vb._live_project(tmp_path / "g" / "gamma.json", 0.002)   # B's edit of the same design file
    vb._live_run(channel, second, tmp_path / "run-g2", case="gamma", agent="agent-b", session="conversation-b")

    with vb._live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._live_page(browser, server.url)
            vb._wait_atts(page, "A['gamma/2'] && L.isCurrent(A['gamma/2'])")
            off = _scope(page)
            assert off["scope"]["state"] == "off" and list(off["tabs"]) == ["Gamma relay"], off   # olden archived

            # B continued A's case: it is B's design, shown with B's attempt; A's version is history
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-b"})
            b = _wait_scope(page, "S.scope.state === 'own' && S.featured === 'gamma' && S.attempt === 'gamma/2' "
                                  "&& S.nums.done === '1'")   # B's one run, not A's
            assert b["scope"]["own"] == ["gamma"] and b["tabs"]["Gamma relay"] == ["", None], b
            page.wait_for_timeout(1000)
            assert _scope(page)["nums"]["done"] == "1"
            page.locator("#tabs-track .tabw").filter(has_text="Gamma relay").locator(".vt-toggle").click()
            page.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=10000)
            rows = page.evaluate(_TREE_ORIGINS_JS)
            assert rows == {"v1": "earlier conversation", "v2": ""}, rows
            page.keyboard.press("Escape")

            # A returns: its own attempt, B's version is a later conversation's
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-a"})
            _wait_scope(page, "S.scope.state === 'own' && S.featured === 'gamma' && S.attempt === 'gamma/1' "
                              "&& S.nums.done === '1'")
            page.locator("#tabs-track .tabw").filter(has_text="Gamma relay").locator(".vt-toggle").click()
            page.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=10000)
            rows = page.evaluate(_TREE_ORIGINS_JS)
            assert rows == {"v1": "", "v2": "later conversation"}, rows
            page.keyboard.press("Escape")

            # a conversation rewound from B: B's design
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-b2", "lineage": ["conversation-b"]})
            _wait_scope(page, "S.scope.state === 'own' && S.featured === 'gamma' && S.attempt === 'gamma/2'")

            # the archived case is the design of the conversation that published it: back with its tab
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-o"})
            o = _wait_scope(page, "S.scope.state === 'own' && S.featured === 'olden' && S.attempt === 'olden/1'")
            assert o["tabs"]["Olden lens"] == ["", None] and o["scope"]["own"] == ["olden"], o
            assert o["tabs"]["Gamma relay"] == ["From another conversation", "other"], o

            # a conversation with nothing: waiting, nothing featured. The waiting card comes at once; the previous bench
            # (Olden's, the conversation before) leaves the stage when the switch's curtain is down and the deck's counts
            # follow at their next refresh (four a second), so those are waited for; then neither Olden's bench nor any
            # attempt or count of another conversation comes back as this design's
            # From the switch on, every frame and every curtain change is checked in the page: once the switch's curtain
            # has come down, it never lifts while a bench is still on the stage or in the director (conversation-z has
            # none of its own, so any bench there is Olden's), however long the bench takes to leave
            page.evaluate(_STALE_WATCH_JS, {"session": "conversation-z"})
            z = _wait_scope(page, "S.scope.state === 'waiting' && S.card && !S.model && !S.attempt && "
                                  "!S.stage.model && !S.stage.director && !S.stage.curtain && "
                                  "S.nums.met === '—' && S.nums.done === '0'")
            for i in range(11):   # then over 2.5 s: several director ticks (0.5 s) and bench prewarms (1.5 s)
                if i:
                    page.wait_for_timeout(250)
                    z = _scope(page)
                assert z["scope"] == {"session": "conversation-z", "lineage": [], "own": [], "state": "waiting",
                                      "design": None, "mode": "conversation"}, z
                assert z["card"] == "Waiting for this conversation's first visualization" and z["bar"] is None, z
                assert z["featured"] is None and z["auto"] is True and z["attempt"] is None and z["model"] is False, z
                assert z["stage"] == {"model": False, "director": False, "curtain": False}, z
                assert z["nums"]["met"] == "—" and z["nums"]["done"] == "0", z
                assert z["tabs"] == {"Gamma relay": ["From another conversation", "other"],
                                     "Olden lens": ["From another conversation", "other"]}, z
            watch = page.evaluate("() => { const R = window.__staleWatch; R.stop = true; return R }")
            assert watch["down"] is True and watch["frames"] > 0, watch
            assert watch["stale"] == [], watch   # [why, ms after the switch, bench on stage, bench in director]
            assert errors == [], errors
        finally:
            browser.close()


#: what the page lists: its listing, the scope control and the tabs, seats and command rows a viewer can see
_LISTING_JS = """() => { const L = window.__live, sel = document.getElementById('scopesel');
  const seen = e => getComputedStyle(e).display !== 'none' && !e.hidden;
  const names = q => Array.from(document.querySelectorAll(q)).filter(seen);
  const only = document.getElementById('convonly');
  return {listing: L.listing(), state: L.scope().state,
    control: sel.hidden ? null : {value: sel.value, options: Array.from(sel.options).map(o => o.value),
                                  away: sel.getAttribute('data-away')},
    names: sel.hidden ? null : Array.from(sel.options).map(o => o.textContent),
    only: only.hidden ? null : [only.textContent, only.getAttribute('aria-pressed'), only.getAttribute('aria-disabled')],
    tabs: names('#tabs-track .tabw').map(w => w.querySelector('.label').textContent).sort(),
    seats: names('#seats .seat').map(s => s.querySelector('.seat-name').textContent).sort(),
    log: Array.from(new Set(names('#cmdlog-in .lr').map(r => r.querySelector('.ls').textContent))).sort()}; }"""


def _listing(page, want):
    page.wait_for_function("() => { const S = (" + _LISTING_JS + ")(); return " + want + "; }", timeout=20000)
    return page.evaluate(_LISTING_JS)


def test_a_scope_lists_its_own_cases_and_the_viewer_may_choose_another(tmp_path):
    """A conversation's scope lists its own cases only: the other cases' tabs, seats and command rows are put away
    and counted on the scope control, whose choice of the whole workspace brings them back. The control has two
    entries, "Current requirement" and "Whole workspace"; a conversation without a requirement shows its own runs, so
    "This conversation only" is on and cannot be changed there. The viewer's choice stays while the host repeats what
    it asked for, and goes when the host names another conversation."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    vb._live_run(channel, vb._live_project(tmp_path / "a.json", 0.001), tmp_path / "run-a", case="alpha",
                 case_title="Alpha", session="conversation-a")
    vb._live_run(channel, vb._live_project(tmp_path / "b.json", 0.002), tmp_path / "run-b", case="beta",
                 case_title="Beta", session="conversation-b")
    with vb._live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._live_page(browser, server.url)
            vb._wait_atts(page, "A['alpha/1'] && A['beta/1'] && L.isCurrent(A['beta/1'])")
            # no conversation named: everything listed, nothing to choose
            off = _listing(page, "S.tabs.length === 2 && S.seats.length === 2")
            assert off["listing"] == {"mode": "off", "host": "off", "chosen": None, "choices": [], "away": [],
                                      "only": False, "browsing": None, "overview": False}, off
            assert off["control"] is None and off["only"] is None and off["log"] == ["Alpha", "Beta"], off

            # conversation B: its own case only; A's is put away and counted
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-b"})
            b = _listing(page, "S.state === 'own' && S.tabs.length === 1 && S.seats.length === 1 && S.log.length === 1")
            assert b["tabs"] == ["Beta"] and b["seats"] == ["Beta"] and b["log"] == ["Beta"], b
            assert b["listing"] == {"mode": "conversation", "host": "conversation", "chosen": None,
                                    "choices": ["conversation", "workspace"], "away": ["alpha"],
                                    "only": True, "browsing": None, "overview": False}, b
            assert b["control"] == {"value": "conversation", "options": ["conversation", "workspace"], "away": "1"}, b
            # two entries; the conversation has no requirement: the filter is on and says why it cannot be changed
            assert b["names"] == ["Current requirement", "Whole workspace"], b
            assert b["only"] == ["This conversation only", "true", "true"], b
            assert "no requirement yet" in page.get_attribute("#convonly", "title")
            page.click("#convonly", force=True)
            assert page.evaluate(_LISTING_JS)["listing"]["only"] is True

            # the viewer chooses the whole workspace on the control: every case again
            page.select_option("#scopesel", "workspace")
            w = _listing(page, "S.state === 'workspace' && S.tabs.length === 2 && S.seats.length === 2 && S.log.length === 2")
            assert w["listing"]["chosen"] == "workspace" and w["listing"]["host"] == "conversation", w
            assert w["listing"]["away"] == [] and w["control"]["value"] == "workspace" and w["control"]["away"] == "0", w
            # (a workspace without a requirement: its cases, not cards; the filter can be set here)
            assert w["listing"]["overview"] is False and w["only"] == ["This conversation only", "false", None], w

            # the host repeats its message: the viewer's choice stays
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-b"})
            page.wait_for_timeout(500)
            assert page.evaluate(_LISTING_JS)["listing"]["mode"] == "workspace"

            # the host names another conversation: its scope, the choice is gone
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-a"})
            a = _listing(page, "S.state === 'own' && S.tabs.length === 1 && S.seats.length === 1")
            assert a["tabs"] == ["Alpha"] and a["seats"] == ["Alpha"] and a["listing"]["chosen"] is None, a
            assert a["listing"]["away"] == ["beta"] and a["control"]["value"] == "conversation", a

            # a case of another conversation that is held (the host's select, a reference) is listed while it is
            page.evaluate("() => window.__live.hold('beta')")
            r = _listing(page, "S.state === 'reference' && S.tabs.length === 2")
            assert r["tabs"] == ["Alpha", "Beta"] and r["listing"]["away"] == [], r
            page.evaluate("() => window.__live.auto()")
            _listing(page, "S.state === 'own' && S.tabs.length === 1")

            # a mode the scope does not allow is refused (no design named: no design scope)
            page.evaluate("() => window.__live.chooseScope('design')")
            assert page.evaluate(_LISTING_JS)["listing"]["mode"] == "conversation"
            assert errors == [], errors
        finally:
            browser.close()


def test_a_scope_the_viewer_chose_in_the_host_replaces_the_pages_own_choice(tmp_path):
    """#329: a host with its own scope control says that the viewer chose there just now (os-optics.select
    {user_choice: true}, scopeTo {userChoice: true}). The page's own choice then gives way even when the host names the
    same conversation and scope as before; without that word a repeated select leaves the page's choice as it is."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    vb._live_run(channel, vb._live_project(tmp_path / "a.json", 0.001), tmp_path / "run-a", case="alpha",
                 case_title="Alpha", session="conversation-a")
    vb._live_run(channel, vb._live_project(tmp_path / "b.json", 0.002), tmp_path / "run-b", case="beta",
                 case_title="Beta", session="conversation-b")
    scope_to = "s => window.__live.scopeTo(s)"
    with vb._live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._live_page(browser, server.url)
            vb._wait_atts(page, "A['alpha/1'] && A['beta/1'] && L.isCurrent(A['beta/1'])")
            page.evaluate(scope_to, {"session": "conversation-b"})
            _listing(page, "S.state === 'own' && S.tabs.length === 1")
            # the viewer chooses the whole workspace on the page; the host's control then says "back to this design"
            page.select_option("#scopesel", "workspace")
            w = _listing(page, "S.state === 'workspace' && S.tabs.length === 2")
            assert (w["listing"]["chosen"], w["listing"]["host"]) == ("workspace", "conversation"), w
            page.evaluate(scope_to, {"session": "conversation-b", "userChoice": True})
            b = _listing(page, "S.state === 'own' && S.tabs.length === 1")
            assert (b["listing"]["mode"], b["listing"]["chosen"], b["listing"]["host"]) == (
                "conversation", None, "conversation"), b
            assert b["control"]["value"] == "conversation", b

            # the host's control chose the workspace; the viewer then goes back on the page
            page.evaluate(scope_to, {"session": "conversation-b", "scope": "workspace", "userChoice": True})
            w = _listing(page, "S.state === 'workspace' && S.tabs.length === 2")
            assert (w["listing"]["chosen"], w["listing"]["host"]) == (None, "workspace"), w
            page.select_option("#scopesel", "conversation")
            c = _listing(page, "S.state === 'own' && S.tabs.length === 1")
            assert (c["listing"]["chosen"], c["listing"]["host"]) == ("conversation", "workspace"), c
            # the host repeats its select: the page keeps the viewer's choice
            page.evaluate(scope_to, {"session": "conversation-b", "scope": "workspace"})
            page.wait_for_timeout(500)
            assert page.evaluate(_LISTING_JS)["listing"]["chosen"] == "conversation"
            # the viewer chooses the same scope again in the host: the host's word decides, though nothing else changed
            page.evaluate(scope_to, {"session": "conversation-b", "scope": "workspace", "userChoice": True})
            w = _listing(page, "S.state === 'workspace' && S.tabs.length === 2")
            assert (w["listing"]["chosen"], w["listing"]["host"]) == (None, "workspace"), w
            assert w["control"]["value"] == "workspace", w
            assert errors == [], errors
        finally:
            browser.close()


#: the command rows on show: the case, what happened, whose it is; and the activity lanes' names with theirs
_ORIGIN_ROWS_JS = """() => ({
  rows: Array.from(document.querySelectorAll('#cmdlog-in .lr')).filter(r => getComputedStyle(r).display !== 'none')
    .map(r => [r.querySelector('.ls').textContent, r.querySelector('.lv').getAttribute('data-verb'), r.querySelector('.lo').textContent]),
  lanes: window.__live.panels.traceNames.map(n => [n.name, n.origin])})"""


#: the reference banner: its words' width, its height, and whether all of it lies inside the frame and itself
_BAR_JS = """() => { const b = document.getElementById('scope-bar'), r = b.getBoundingClientRect();
  return {words: b.querySelector('.sb-text').getBoundingClientRect().width, height: r.height,
          within: r.left >= 0 && r.right <= innerWidth && [...b.children].every(c => { const q = c.getBoundingClientRect();
            return q.left >= r.left && q.right <= r.right + 0.5 && q.bottom <= r.bottom + 0.5; })}; }"""


def test_command_rows_and_activity_lanes_say_whose_runs_they_are(tmp_path):
    """The Command Center of a new conversation, holding an example nobody's conversation made: its command and result
    rows and its activity lane carry the tag its tab has, in English and Chinese. Once the conversation publishes its own
    result its rows carry none, and the example stays open to anyone who picks it, still tagged. In a case this
    conversation continued, the earlier run's row says so."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from tests import test_live_workspace_browser as wb

    shots = wb._shots(tmp_path)
    channel = tmp_path / "ws" / "channel"
    vb._live_run(channel, vb.ROOT / "cases/detector-measurements/project.json", tmp_path / "run-x", case="example",
                 case_title="Beam expander")
    rows = "(" + _ORIGIN_ROWS_JS + ")()"
    with wb._viewer(channel) as (server, instance_id), wb._workbench(server.url) as port, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            s = wb._Session(browser, port, server, instance_id, size=("full-1194x1030", 1194, 1030, 0, 1), theme="light",
                            locale="en", shots=shots)
            s.send({"type": "os-optics.layout", "layout": "presentation"})
            vb._wait_atts(s.frame, "A['example/1'] && A['example/1'].landed")
            s.frame.wait_for_function("() => " + rows + ".rows.some(r => r[1] === 'result')", timeout=20000)
            s.send({"type": "os-optics.select", "session": "conversation-b"})
            _wait_scope(s.frame, "S.scope.state === 'waiting'")
            s.frame.wait_for_function("() => { const R = " + rows + "; return !R.rows.length && !R.lanes.length; }", timeout=5000)

            s.frame.evaluate("() => { const L = window.__live; L.setCamera('wide'); L.hold('example'); }")
            _wait_scope(s.frame, "S.scope.state === 'reference'")
            for locale, tag in (("en", "Not linked to a conversation"), ("zh-CN", "未关联到对话")):
                s.host("light" if locale == "en" else "dark", locale)
                s.frame.wait_for_function("t => { const R = " + rows + "; return R.lanes.length && R.lanes[0][1] === t && "
                                          "R.rows.length >= 2 && R.rows.every(r => r[2] === t); }", arg=tag, timeout=5000)
                s.settle(None)
                s.shot(f"origin-rows-{locale}")
            seen = s.frame.evaluate(_ORIGIN_ROWS_JS)
            assert {r[1] for r in seen["rows"]} == {"run", "result"} and [x[0] for x in seen["lanes"]] == ["Beam expander"], seen
            # the banner over the stage reads in lines, not letter by letter, and leaves the stage in view at every pane
            for layout in ("workspace", "presentation"):
                s.send({"type": "os-optics.layout", "layout": layout})
                for locale in ("zh-CN", "en"):
                    s.host("dark", locale)
                    for pane in wb._PANES:
                        s.resize(pane)
                        s.settle(None)
                        bar = s.frame.evaluate(_BAR_JS)
                        s.shot(f"reference-{layout}-{pane[3]}-{locale}")
                        assert bar["words"] >= 100 and bar["height"] <= 200 and bar["within"], (layout, locale, pane, bar)
            s.resize(("full-1194x1030", 1194, 1030, 0, 1))
            s.host("dark", "en")

            # its own result: no tag on its rows; the example is still there for who picks it
            s.frame.evaluate("() => window.__live.auto()")
            vb._live_run(channel, vb._live_project(tmp_path / "own" / "own.json", 0.001), tmp_path / "run-o", case="own",
                         case_title="Own relay", session="conversation-b")
            _wait_scope(s.frame, "S.scope.state === 'own' && S.featured === 'own'")
            s.frame.wait_for_function("() => { const R = " + rows + "; return R.rows.length && R.lanes.length === 1 && "
                                      "R.rows.concat(R.lanes).every(r => r[0] === 'Own relay' && r[r.length - 1] === ''); }",
                                      timeout=20000)
            s.frame.evaluate("() => window.__live.hold('example')")
            s.frame.wait_for_function("t => { const R = " + rows + "; return R.lanes.length === 2 && R.rows.every(r => "
                                      "r[2] === (r[0] === 'Beam expander' ? t : '')) && R.rows.some(r => r[2] === t); }",
                                      arg="Not linked to a conversation", timeout=10000)

            # another conversation goes on with that case: the run before its own is an earlier conversation's
            vb._live_run(channel, vb._live_project(tmp_path / "own" / "own.json", 0.002), tmp_path / "run-o2", case="own",
                         session="conversation-c")
            s.send({"type": "os-optics.select", "session": "conversation-c"})
            _wait_scope(s.frame, "S.scope.state === 'own' && S.featured === 'own' && S.attempt === 'own/2'")
            s.frame.wait_for_function("() => { const R = " + rows + ", o = R.rows.map(r => r[2]); return "
                                      "o.includes('') && o.includes('earlier conversation') && R.lanes.every(l => l[1] === ''); }",
                                      timeout=20000)
            assert not s.errors, s.errors
            s.close()
        finally:
            browser.close()


def test_live_page_without_a_conversation_is_unchanged(tmp_path):
    """Runs that recorded sessions change nothing until a conversation is named: AUTO features the newest result of
    any case, nothing is tagged and no scope element is built."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    vb._live_run(channel, vb._live_project(tmp_path / "a.json", 0.001), tmp_path / "run-a", case="alpha",
                 case_title="Alpha", session="conversation-a")
    vb._live_run(channel, vb._live_project(tmp_path / "b.json", 0.002), tmp_path / "run-b", case="beta",
                 case_title="Beta", session="conversation-b")
    with vb._live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._live_page(browser, server.url)
            vb._wait_atts(page, "A['alpha/1'] && A['beta/1'] && L.isCurrent(A['beta/1'])")
            page.wait_for_timeout(1500)
            s = _scope(page)
            assert s["scope"] == {"session": None, "lineage": [], "own": [], "state": "off", "design": None,
                                  "mode": "off"}, s
            assert s["featured"] in ("alpha", "beta") and s["model"] is True and s["nums"]["done"] == "2", s
            assert s["tabs"] == {"Alpha": ["", None], "Beta": ["", None]}, s
            assert page.locator("#scope-card, #scope-bar, .tab.foreign").count() == 0
            assert errors == [], errors
        finally:
            browser.close()

