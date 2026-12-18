"""Real-browser checks of the Live page's design scope (os-optics-kit#194): the workbench names the conversation's
design (os-optics.select {session, design, scope}, capability "design-scope") and the stage, the design tree, its
selection, its detail, its Inspect links and the Inspect overlay all follow that design.

The #194 repro, embedded after the host's proof: the shared 20-node fixture is design A's tree; A publishes Alpha and
selects node m02; the switch to an independent design B with nothing published leaves zero rows, no selection, no
detail, no Inspect link and no Inspect overlay of A; B publishes Beta (a run and a commit of its own tree) and sees only
B; back to A finds A as it was (its remembered node is A's own). Then the same design from a second conversation, the
workspace scope (one card per requirement in place of the tabs; every design's tree under its title, the unscoped
history read-only), the conversation scope, and
late answers of the previous scope dropped. Standalone: a page reload, two workspaces, and unrelated designs of the
same spec. Runs are recorded with the design binding of ``live run`` (DSH_OSO_DESIGN_*); the Engine runs for real.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
from urllib.parse import parse_qs, urlsplit

import pytest

from os_optics_kit.live.capture import SESSION_ENVS, run_stream
from tests import test_viewer_browser as vb

ROOT = Path(__file__).resolve().parents[1]
DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE")
A, B, C, D = "d-aaaaaaaaaaaa", "d-bbbbbbbbbbbb", "d-cccccccccccc", "d-dddddddddddd"

#: the design tree as the page holds and draws it, and the Inspect overlay
_TREE_JS = """() => { const t = window.OSOpticsTree.state(), q = s => Array.from(document.querySelectorAll(s));
  const d = document.querySelector('#dtree .dt-detail');
  return {state: t, opened: !document.getElementById('dtree').hidden,
    rows: q('#dtree [role=treeitem]').map(r => [r.getAttribute('data-node'), r.getAttribute('data-store'),
                                               r.getAttribute('aria-selected')]),
    links: q('#dtree a').map(a => a.getAttribute('href')), groups: q('#dtree .dt-group').map(g => g.textContent),
    detail: !!d && !d.hidden, inspect: window.OSOpticsInspect ? window.OSOpticsInspect.isOpen() : null,
    meta: (document.querySelector('#dtree .vt-meta') || {}).textContent || ''}; }"""
#: the stage and the scope
_STAGE_JS = """() => { const L = window.__live;
  return {scope: L.scope(), featured: L.selector.featured, attempt: L.show.attemptKey, model: !!L.show.model,
    tabs: Object.fromEntries(Array.from(document.querySelectorAll('#tabs-track .tabw')).map(w => {
      const t = w.querySelector('.tab');
      return [t.querySelector('.label').textContent, [t.querySelector('.org').textContent, t.getAttribute('data-origin'),
                                                      t.getAttribute('data-design')]]; }))}; }"""
#: the workspace's cards as a viewer sees them, and how many tabs a viewer can see
_CARDS_JS = """() => { const r = document.getElementById('reqs');
  const seen = e => !e.hidden && getComputedStyle(e).display !== 'none';
  return {on: !!r && seen(r), ids: Array.from(document.querySelectorAll('#reqs .rq-card')).map(e => e.getAttribute('data-id')),
    names: Array.from(document.querySelectorAll('#reqs .rq-card .rq-name')).map(e => e.textContent),
    tabs: Array.from(document.querySelectorAll('#tabs-track .tabw')).filter(seen).length}; }"""


@pytest.fixture(autouse=True)
def _no_host_env(monkeypatch, tmp_path):
    for name in (*SESSION_ENVS, *DESIGN_ENVS, "OS_OPTICS_KIT_LIVE_CHANNEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))


def _register(ws: Path, design: str, title: str, spec: str, created_at: str) -> Path:
    """The host's registration of a design (design.json, the Harness contract's DesignRecord)."""
    folder = ws / ".os-optics" / "designs" / design
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "design.json").write_text(json.dumps({
        "schema": "os-optics.design", "v": 1, "id": design, "title": title, "spec": spec, "created_at": created_at,
        "updated_at": created_at, "created_by": {"root": "conversation-x"}, "source": None}), encoding="utf-8")
    return folder


def _fixture_tree(folder: Path) -> None:
    """The shared 20-node fixture as the design tree stored in ``folder`` (a design's tree root)."""
    for entry in (ROOT / "docs" / "design-tree" / "fixture" / ".os-optics").iterdir():
        target = folder / entry.name
        (shutil.copytree if entry.is_dir() else shutil.copyfile)(entry, target)


def _commit_tree(folder: Path, project: Path, tmp: Path, message: str) -> str:
    """One commit of ``project`` made in a scratch workspace (its workspace-wide tree, by name) and that store moved
    in as ``folder``'s tree (a design's tree, as the Kit's bound ``node commit`` writes it); returns the node id."""
    from os_optics_kit import tree as design_tree

    scratch = tmp / f"scratch-{folder.name}"
    done = design_tree.commit(project, workspace=scratch, requirement=None, branch="main", message=message)
    for entry in (scratch / ".os-optics").iterdir():
        if entry.name in ("lock", "tmp"):
            continue
        target = folder / entry.name
        if target.exists():
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        (shutil.copytree if entry.is_dir() else shutil.copyfile)(entry, target)
    return done["node_id"]


def _bound_run(monkeypatch, ws: Path, project: Path, out_dir: Path, *, design: str | None, session: str,
               title: str) -> dict:
    """``live run`` of ``project`` bound to ``design`` (None: unbound) as the host's shell runs it; no --channel: the
    bound workspace's channel."""
    for name in DESIGN_ENVS:
        monkeypatch.delenv(name, raising=False)
    if design is not None:
        monkeypatch.setenv("DSH_OSO_DESIGN_ID", design)
        monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(ws))
    err = io.StringIO()
    try:
        code = run_stream(project, out_dir, channel=None if design else ws / ".os-optics" / "live",
                          session=session, case_title=title, stdout=io.StringIO(), stderr=err)
    finally:
        for name in DESIGN_ENVS:
            monkeypatch.delenv(name, raising=False)
    assert code in (0, 1, 2, 3), err.getvalue()
    found = [json.loads(line)["live"] for line in err.getvalue().splitlines() if line.startswith('{"live"')]
    assert len(found) == 1 and found[0].get("design") == design, err.getvalue()
    assert Path(found[0]["channel"]) == (ws / ".os-optics" / "live").resolve()
    return found[0]


def _tree(frame) -> dict:
    return frame.evaluate(_TREE_JS)


def _wait(frame, js: str, condition: str, timeout: float = 30000) -> dict:
    frame.wait_for_function("() => { const S = (" + js + ")(); try { return !!(" + condition + "); } "
                            "catch (e) { return false; } }", timeout=timeout)
    return frame.evaluate(js)


def _node_of(href: str) -> str:
    return parse_qs(urlsplit(href).query)["node"][0]


def _open_tree(frame) -> None:
    if not frame.evaluate("() => !document.getElementById('dtree').hidden"):
        frame.click("#treebtn")
    frame.wait_for_function("() => !document.getElementById('dtree').hidden", timeout=5000)


def test_design_scope_switch_clears_the_tree_selection_and_inspect_in_the_workbench(tmp_path, monkeypatch):
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.tree import store as st
    from os_optics_kit.viewer import embed, endpoint

    index = json.loads((ROOT / "docs" / "design-tree" / "fixture-index.json").read_text(encoding="utf-8"))
    m02 = index["nodes"]["m02"]["node_id"]
    ws = tmp_path / "ws"
    ws.mkdir()
    st.open_store(ws, create=True)   # the workspace's own tree (the launcher creates it): unscoped history
    history_node = _commit_tree(ws / ".os-optics", vb._live_project(tmp_path / "h" / "old.json", 0.005), tmp_path,
                                "an earlier unscoped design")
    _fixture_tree(_register(ws, A, "Alpha 45 mm", "a 45 mm expander", "2026-12-17T01:00:00Z"))
    folder_b = _register(ws, B, "Beta 50 mm", "a 50 mm telescope", "2026-12-17T02:00:00Z")
    channel = ws / ".os-optics" / "live"
    alpha = vb._live_project(ws / "alpha" / "project.json", 0.001)
    _bound_run(monkeypatch, ws, alpha, ws / "alpha" / "run1", design=A, session="conversation-a", title="Alpha")
    legacy = vb._live_project(ws / "legacy" / "project.json", 0.002)
    _bound_run(monkeypatch, ws, legacy, ws / "legacy" / "run1", design=None, session="conversation-old",
               title="Legacy relay")
    instance_id, secret = endpoint.new_identity()
    config = embed.EmbedConfig(instance_id=instance_id, workspace=str(ws), secret=secret,
                               parent_origins=vb._LOOPBACK_PARENTS)
    with vb.ViewerSession(vb.resolve_target(alpha), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        with vb.LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0, live_channel=channel,
                                  tree=ws, embed=config) as server, \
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
                vb._wait_atts(frame, "Object.keys(A).length === 2 && Object.values(A).every(a => L.isCurrent(a))")
                page.evaluate("m => window.toViewer(m)", vb._challenge(vb._nonce(), instance_id))
                page.wait_for_function("() => window.__msgs.some(m => m.fromViewer "
                                       "&& m.data.type === 'os-optics.ready')", timeout=10000)
                ready = page.evaluate("() => window.__msgs.find(m => m.fromViewer "
                                      "&& m.data.type === 'os-optics.ready').data")
                assert {"scope", "design-scope"} <= set(ready["capabilities"]), ready
                select = {"type": "os-optics.select", "v": 1}

                # design A: its own run on the stage, its own 20-node tree; m02 selected, its Inspect open
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a", "design": A})
                a = _wait(frame, _STAGE_JS, "S.scope.state === 'own' && S.scope.mode === 'design' && S.model "
                                            "&& S.attempt && S.attempt.endsWith('/1') && S.featured !== null")
                assert a["scope"]["design"] == A and a["tabs"]["Alpha"][:2] == ["", None], a
                assert a["tabs"]["Legacy relay"][:2] == ["Not linked to a requirement", "unlinked"], a
                frame.wait_for_function("() => window.OSOpticsTree.state().nodes === 20", timeout=20000)
                _open_tree(frame)
                t = _wait(frame, _TREE_JS, "S.rows.length === 20")
                assert {r[1] for r in t["rows"]} == {A} and t["groups"] == [], t
                assert "Current design" in t["meta"], t["meta"]
                assert all(_node_of(h).endswith("@" + A) for h in t["links"]), t["links"]
                frame.click(f"#dtree [data-node='{m02}'] .vt-line")
                t = _wait(frame, _TREE_JS, f"S.state.selected === '{m02}' && S.links.some(h => h.includes('dt-open') "
                                           "|| true) && document.querySelector('#dtree .dt-open')")
                detail_href = frame.evaluate("() => document.querySelector('#dtree .dt-open').getAttribute('href')")
                assert _node_of(detail_href) == f"{m02}@{A}", detail_href
                frame.wait_for_function("() => { const i = document.querySelector('#dtree .dt-d-info'); "
                                        "return i && i.getAttribute('data-source') === 'preview'; }", timeout=30000)
                frame.click("#dtree .dt-open")
                frame.wait_for_function("() => window.OSOpticsInspect.isOpen()", timeout=10000)
                assert _node_of(frame.evaluate("() => window.OSOpticsInspect.url()")) == f"{m02}@{A}"
                # the Inspect links and the overlay's page carry the scope key (the server refuses them outside it)
                for href in (*t["links"], frame.evaluate("() => window.OSOpticsInspect.url()")):
                    q = parse_qs(urlsplit(href).query)
                    assert q.get("scope") == ["design"] and q.get("design") == [A], href
                # the audit page inside the overlay reads A's node from A's tree
                frame.wait_for_function("() => { const f = document.querySelector('iframe[src^=\"/audit\"]'); "
                                        "return f && f.contentDocument && f.contentDocument.getElementById('app') "
                                        "&& f.contentDocument.getElementById('app').getAttribute('data-snapshot-id'); }",
                                        timeout=30000)

                # independent design B, nothing published: the #194 repro. Nothing of A's stays
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b", "design": B})
                b = _wait(frame, _STAGE_JS, "S.scope.state === 'waiting' && !S.model && S.attempt === null")
                assert b["tabs"]["Alpha"][:2] == ["From another requirement", "other"], b
                t = _wait(frame, _TREE_JS, "S.state.nodes === 0 && S.state.enabled")
                assert t["rows"] == [] and t["links"] == [] and t["state"]["selected"] is None, t
                assert t["detail"] is False and t["inspect"] is False and t["opened"] is False, t
                _open_tree(frame)
                frame.wait_for_timeout(2500)   # a probe or two later: still nothing of A
                t = _tree(frame)
                assert t["rows"] == [] and t["links"] == [] and t["state"]["selected"] is None, t
                assert t["state"]["groups"] == [{"store": B, "title": "Beta 50 mm", "historical": False, "nodes": 0}]
                assert frame.evaluate("() => document.querySelector('#dtree .vt-empty').hidden") is False

                # B publishes: a run and a commit of its own tree; only B's on the stage and in the tree
                beta = vb._live_project(ws / "beta" / "project.json", 0.003)
                _bound_run(monkeypatch, ws, beta, ws / "beta" / "run1", design=B, session="conversation-b",
                           title="Beta")
                b_node = _commit_tree(folder_b, beta, tmp_path, "beta first")
                pb = _wait(frame, _STAGE_JS, "S.scope.state === 'own' && S.model && S.tabs.Beta && S.tabs.Beta[0] === ''",
                           timeout=60000)
                assert pb["featured"] != a["featured"], pb
                t = _wait(frame, _TREE_JS, "S.rows.length === 1", timeout=15000)
                assert t["rows"] == [[b_node, B, "false"]] and t["state"]["selected"] is None, t
                assert [_node_of(h) for h in t["links"]] == [f"{b_node}@{B}"], t
                assert server.scoped_trees is not None

                # back to A: A's tree, and A's remembered node (never B's selection, which had none)
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a", "design": A})
                _wait(frame, _STAGE_JS, f"S.scope.state === 'own' && S.featured === {json.dumps(a['featured'])}")
                t = _wait(frame, _TREE_JS, f"S.state.nodes === 20 && S.state.selected === '{m02}'")
                assert t["state"]["store"] == A and t["inspect"] is False, t

                # A from a second conversation of the same design: the same design
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a2", "design": A})
                s2 = _wait(frame, _STAGE_JS, f"S.scope.session === 'conversation-a2' && S.scope.state === 'own' "
                                             f"&& S.featured === {json.dumps(a['featured'])}")
                assert s2["scope"]["own"] == a["scope"]["own"], s2
                _wait(frame, _TREE_JS, "S.state.nodes === 20")

                # the whole workspace: every design's tree under its title, then the history, read-only
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a", "design": A,
                                                          "scope": "workspace"})
                _wait(frame, _STAGE_JS, "S.scope.state === 'workspace' && S.scope.mode === 'workspace'")
                # one card per requirement (then the history) in place of every tab of every requirement
                cards = _wait(frame, _CARDS_JS, "S.on && S.ids.length === 3")
                assert cards["names"] == ["Alpha 45 mm", "Beta 50 mm", "History"], cards
                assert cards["ids"] == [A, B, "~"] and cards["tabs"] == 0, cards
                frame.wait_for_function("() => window.OSOpticsTree.state().groups.length === 3", timeout=15000)
                _open_tree(frame)
                t = _wait(frame, _TREE_JS, "S.rows.length === 22")
                assert t["groups"] == ["Alpha 45 mm", "Beta 50 mm", "History (read-only)read-only"], t["groups"]
                stores = [r[1] for r in t["rows"]]
                assert stores == [A] * 20 + [B, "~"], stores
                assert t["rows"][-1][0] == history_node and _node_of(t["links"][-1]) == history_node, t
                assert "Whole workspace" in t["meta"], t["meta"]

                # the conversation's scope: its attempts link no node, so no node
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b",
                                                          "scope": "conversation"})
                c = _wait(frame, _STAGE_JS, "S.scope.mode === 'conversation' && S.scope.state === 'own'")
                assert c["tabs"]["Alpha"][:2] == ["From another conversation", "other"], c
                t = _wait(frame, _TREE_JS, "S.state.scope === 'conversation' && S.state.enabled && S.state.nodes === 0")
                assert t["rows"] == [] and t["state"]["groups"] == [], t

                # Chinese labels of the scopes
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "zh-CN"})
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a", "design": A,
                                                          "scope": "workspace"})
                _open_tree(frame)
                z = _wait(frame, _TREE_JS, "S.rows.length === 22 && S.meta.indexOf('整个工作区') === 0")
                assert z["groups"][-1] == "历史记录（只读）只读", z["groups"]
                zc = _wait(frame, _CARDS_JS, "S.on && S.names[2] === '历史记录'")
                assert zc["names"][:2] == ["Alpha 45 mm", "Beta 50 mm"] and zc["tabs"] == 0, zc
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b", "design": B})
                zb = _wait(frame, _STAGE_JS, "S.scope.mode === 'design' && S.tabs.Alpha[0] === '来自其他需求'")
                assert zb["tabs"]["Legacy relay"][0] == "未关联到需求", zb
                _open_tree(frame)
                _wait(frame, _TREE_JS, "S.meta.indexOf('当前设计') === 0 && S.rows.length === 1")
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "en"})

                # late answers: A's tree and detail answers arrive after the switch to B and are dropped
                frame.evaluate("""a => { const real = window.fetch;
                  window.fetch = (u, o) => String(u).indexOf('design=' + a) >= 0 || String(u).indexOf('store=' + a) >= 0
                    ? new Promise(r => setTimeout(r, 1500)).then(() => real(u, o)) : real(u, o); }""", A)
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a", "design": A})
                frame.wait_for_timeout(200)
                # sampled every 50 ms from the switch on, so a stale answer shown even briefly (before the next probe
                # replaces it) is caught, not only the state left at the end
                frame.evaluate("""() => { window.__lateSamples = []; window.__lateTimer = setInterval(() => {
                  const s = window.OSOpticsTree.state(), rows = Array.from(document.querySelectorAll(
                    '#dtree [role=treeitem]')).map(r => r.getAttribute('data-store'));
                  window.__lateSamples.push([s.design, s.nodes, s.groups.map(g => g.store), rows]); }, 50); }""")
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b", "design": B})
                frame.wait_for_timeout(3000)
                samples = frame.evaluate("() => { clearInterval(window.__lateTimer); return window.__lateSamples; }")
                assert len(samples) > 30, samples
                after = [x for x in samples if x[0] == B]
                assert after and samples[-1][0] == B, samples
                stale = [x for x in after if x[1] > 1 or any(g != B for g in x[2]) or any(r != B for r in x[3])]
                assert stale == [], stale[:5]
                t = _tree(frame)
                assert t["state"]["design"] == B and t["state"]["nodes"] == 1, t
                assert all(r[1] == B for r in t["rows"]) and t["state"]["selected"] is None, t
                assert not any(A in _node_of(h) for h in t["links"]), t
                assert errors == [], errors
            finally:
                browser.close()


def test_design_scope_standalone_reload_two_workspaces_and_same_spec_designs(tmp_path, monkeypatch):
    """Standalone pages scoped through the page's own hook (as the bridge does): a reload keeps each scope's own
    remembered node; a second workspace's Viewer scoped to a design it does not hold shows nothing of the first's;
    two unrelated designs of the same title and spec keep apart, also running one Project file."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.tree import store as st

    index = json.loads((ROOT / "docs" / "design-tree" / "fixture-index.json").read_text(encoding="utf-8"))
    m02, m05 = index["nodes"]["m02"]["node_id"], index["nodes"]["m05"]["node_id"]
    ws = tmp_path / "ws"
    ws.mkdir()
    st.open_store(ws, create=True)
    _fixture_tree(_register(ws, C, "Relay 50 mm", "a 50 mm relay", "2026-12-17T01:00:00Z"))
    _fixture_tree(_register(ws, D, "Relay 50 mm", "a 50 mm relay", "2026-12-17T02:00:00Z"))
    shared = vb._live_project(ws / "relay" / "project.json", 0.001)
    run_c = _bound_run(monkeypatch, ws, shared, ws / "relay" / "run-c", design=C, session="conversation-c",
                       title="Relay")
    ws2 = tmp_path / "ws2"
    ws2.mkdir()
    st.open_store(ws2, create=True)
    with vb._live_server(ws / ".os-optics" / "live", tree=ws) as server, \
            vb._live_server(ws2 / ".os-optics" / "live", tree=ws2) as server2, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._live_page(browser, server.url)
            vb._wait_atts(page, f"A['{run_c['case']}/1'] && L.isCurrent(A['{run_c['case']}/1'])")
            # D, the same title and spec as C, published nothing: C's run (of the very file D would run) is not D's
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-d", "design": D})
            d = _wait(page, _STAGE_JS, "S.scope.state === 'waiting' && !S.model")
            assert d["tabs"]["Relay"][:2] == ["From another requirement", "other"], d
            run_d = _bound_run(monkeypatch, ws, shared, ws / "relay" / "run-d", design=D, session="conversation-d",
                               title="Relay")
            assert run_d["case"] != run_c["case"]   # one Project file, two designs: two cases
            d = _wait(page, _STAGE_JS, f"S.scope.state === 'own' && S.featured === '{run_d['case']}' && S.model",
                      timeout=60000)
            # select m05 in C, m02 in D; a reload keeps each scope's own node
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-c", "design": C})
            page.wait_for_function("() => window.OSOpticsTree.state().nodes === 20 "
                                   f"&& window.OSOpticsTree.state().design === '{C}'", timeout=20000)
            _open_tree(page)
            page.click(f"#dtree [data-node='{m05}'] .vt-line")
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-d", "design": D})
            page.wait_for_function(f"() => window.OSOpticsTree.state().design === '{D}' "
                                   "&& window.OSOpticsTree.state().nodes === 20", timeout=20000)
            assert page.evaluate("() => window.OSOpticsTree.state().selected") is None
            _open_tree(page)
            page.click(f"#dtree [data-node='{m02}'] .vt-line")
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-c", "design": C})
            _wait(page, _TREE_JS, f"S.state.design === '{C}' && S.state.nodes === 20 && S.state.selected === '{m05}' "
                                  f"&& S.state.store === '{C}'")
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-d", "design": D})
            _wait(page, _TREE_JS, f"S.state.design === '{D}' && S.state.nodes === 20 && S.state.selected === '{m02}'")
            # the same conversation without a design (its own conversation's scope): no design's tree, no node of one
            page.evaluate("s => window.__live.scopeTo(s)", {"design": None, "scope": "conversation"})
            conv = page.evaluate("() => window.__live.scope()")
            assert conv["mode"] == "conversation" and conv["design"] is None, conv
            _wait(page, _TREE_JS, "S.state.scope === 'conversation' && S.state.enabled && S.state.nodes === 0")
            assert page.evaluate("() => window.OSOpticsTree.state().selected") is None
            assert errors == [], errors

            # a second workspace's Viewer: design C is not there, nothing of the first workspace shows
            page2, errors2 = vb._live_page(browser, server2.url)
            page2.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-c", "design": C})
            s2 = _wait(page2, _STAGE_JS, "S.scope.state === 'waiting'")
            assert s2["tabs"] == {} and s2["model"] is False, s2
            t2 = _wait(page2, _TREE_JS, "S.state.enabled && S.state.groups.length === 1")
            assert t2["state"]["nodes"] == 0 and t2["state"]["groups"][0]["title"] is None, t2
            assert errors2 == [], errors2
        finally:
            browser.close()


def test_scoped_tree_routes_answer_only_their_scope(tmp_path):
    """The routes behind the page: /api/tree/scope groups, a node request outside its scope refused, a design's node
    served from its own tree (``<node>@<design>``), and nothing written anywhere."""
    pytest.importorskip("os_optics")  # the Viewer builds its first snapshot with the Engine
    import urllib.error
    import urllib.request

    from os_optics_kit.tree import store as st

    index = json.loads((ROOT / "docs" / "design-tree" / "fixture-index.json").read_text(encoding="utf-8"))
    m02 = index["nodes"]["m02"]["node_id"]
    ws = tmp_path / "ws"
    ws.mkdir()
    st.open_store(ws, create=True)
    _fixture_tree(_register(ws, A, "Alpha", "a", "2026-12-17T01:00:00Z"))
    _register(ws, B, "Beta", "b", "2026-12-17T02:00:00Z")
    before = sorted(str(p.relative_to(ws)) for p in ws.rglob("*"))
    with vb._live_server(ws / ".os-optics" / "live", tree=ws) as server:
        def get(path: str) -> tuple[int, dict]:
            try:
                with urllib.request.urlopen(server.url.rstrip("/") + path, timeout=30) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read())

        status, doc = get(f"/api/tree/scope?scope=design&design={A}")
        assert status == 200 and [(g["store"], g["title"], len(g["nodes"])) for g in doc["groups"]] == [(A, "Alpha", 20)]
        status, probe = get(f"/api/tree/scope?scope=design&design={A}&probe=1")
        assert probe["fingerprint"] == doc["fingerprint"] and "nodes" not in probe["groups"][0]
        status, doc = get(f"/api/tree/scope?scope=design&design={B}")
        assert doc["groups"][0]["exists"] is False and doc["groups"][0]["nodes"] == []
        status, doc = get("/api/tree/scope?scope=workspace")
        assert [(g["store"], g["historical"]) for g in doc["groups"]] == [(A, False), (B, False), ("~", True)]
        assert get("/api/tree/scope?scope=everything")[0] == 400
        assert get("/api/tree/scope?scope=design")[0] == 400
        status, node = get(f"/api/tree/node/{m02}?store={A}&scope=design&design={A}")
        assert status == 200 and node["links"]["audit"] == f"/audit?node={m02}@{A}", node["links"]
        status, refused = get(f"/api/tree/node/{m02}?store={A}&scope=design&design={B}")
        assert status == 404 and refused["error"]["code"] == "NOT_IN_SCOPE", refused
        assert get(f"/api/tree/node/{m02}")[0] == 404   # not in the workspace's own tree
        status, env = get(f"/api/snapshot?node={m02}@{A}")
        assert status == 200 and env["tree"]["node_id"] == m02, env.get("error")
        assert get(f"/api/snapshot?node={m02}@{B}")[0] == 404
        # the Inspect page of a node and its reads are scoped too: refused under a scope that does not show the node
        for path in (f"/api/snapshot?node={m02}@{A}&scope=design&design={B}",
                     f"/api/events?node={m02}@{A}&scope=design&design={B}",
                     f"/audit?node={m02}@{A}&scope=design&design={B}",
                     f"/api/snapshot?node={m02}@{A}&scope=conversation&session=s-x",
                     f"/audit?node={m02}@{A}&scope=conversation&session=s-x"):
            status, refused = get(path)
            assert status == 404 and refused["error"]["code"] == "NOT_IN_SCOPE", (path, refused)
        assert get(f"/api/snapshot?node={m02}@{A}&scope=bogus")[0] == 400
        status, env = get(f"/api/snapshot?node={m02}@{A}&scope=design&design={A}")
        assert status == 200 and env["tree"]["node_id"] == m02, env.get("error")
        status, env = get(f"/api/snapshot?node={m02}@{A}&scope=workspace")
        assert status == 200 and env["tree"]["node_id"] == m02, env.get("error")
        with urllib.request.urlopen(f"{server.url.rstrip('/')}/audit?node={m02}@{A}&scope=design&design={A}",
                                    timeout=30) as r:
            assert r.status == 200 and r.headers.get_content_type() == "text/html"
        status, state = get("/api/live/state")
        assert [d["id"] for d in state["designs"]] == [A, B]
    assert sorted(str(p.relative_to(ws)) for p in ws.rglob("*")) == before   # read-only (no live channel either)
    assert os.path.isdir(ws / ".os-optics" / "designs" / A / "refs")
