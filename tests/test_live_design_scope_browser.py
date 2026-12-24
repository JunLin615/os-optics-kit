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

A finished run of a requirement is a node of its tree (recorded by the run itself, not a milestone) and names its
solution: a requirement that got a run holds one node more than the fixture's 20, folded under its solution, and the
run's tab is its solution's (``main`` in the fixture's tree, whose HEAD names that branch). A first run of a
requirement that has no tree yet names no solution when it starts (its tab is its file's) and its node lands on
``s1``.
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
    folds: q('#dtree .rt-fold .rt-foldbtn span:not(.rt-caret)').map(b => b.textContent),   // the folded groups of nodes
    links: q('#dtree a').map(a => a.getAttribute('href')),
    groups: q('#dtree .dt-group .rt-name').map(g => g.textContent),   // each requirement's root, by its name
    folded: q('#dtree .dt-group > .rt-head').map(b => b.getAttribute('aria-expanded') !== 'true'),
    detail: !!d && !d.hidden, inspect: window.OSOpticsInspect ? window.OSOpticsInspect.isOpen() : null,
    meta: (document.querySelector('#dtree .vt-meta') || {}).textContent || ''}; }"""
#: the stage and the scope
_STAGE_JS = """() => { const L = window.__live;
  return {scope: L.scope(), featured: L.selector.featured, attempt: L.show.attemptKey, model: !!L.show.model,
    tabs: Object.fromEntries(Array.from(document.querySelectorAll('#tabs-track .tabw')).map(w => {
      const t = w.querySelector('.tab');
      return [t.querySelector('.label').textContent, [t.querySelector('.org').textContent, t.getAttribute('data-origin'),
                                                      t.getAttribute('data-design'), t.getAttribute('data-solution')]]; }))}; }"""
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
    out, err = io.StringIO(), io.StringIO()
    try:
        code = run_stream(project, out_dir, channel=None if design else ws / ".os-optics" / "live",
                          session=session, case_title=title, stdout=out, stderr=err)
    finally:
        for name in DESIGN_ENVS:
            monkeypatch.delenv(name, raising=False)
    assert code in (0, 1, 2, 3), err.getvalue()
    found = [json.loads(line)["live"] for line in err.getvalue().splitlines() if line.startswith('{"live"')]
    assert len(found) == 1 and found[0].get("design") == design, err.getvalue()
    assert Path(found[0]["channel"]) == (ws / ".os-optics" / "live").resolve()
    # the node the finished run became (a run of a requirement only), whichever stream names it
    nodes = [json.loads(line)["node"] for stream in (out, err) for line in stream.getvalue().splitlines()
             if line.startswith('{"node"')]
    assert len(nodes) == (1 if design else 0), (out.getvalue()[-400:], err.getvalue()[-400:])
    return {**found[0], "node": nodes[0] if nodes else None}


#: B's tab on the stage's reading ``S``: its file's while its first run named no solution, else its solution's
_BETA_JS = "(S.tabs.Beta || S.tabs.s1)"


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

    from os_optics_kit import tree as design_tree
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
    run_a = _bound_run(monkeypatch, ws, alpha, ws / "alpha" / "run1", design=A, session="conversation-a",
                       title="Alpha")
    # the run is a node of A's tree: the 21st, on the solution its HEAD names, recorded by the run itself
    assert (run_a["node"]["solution"], run_a["node"]["label"], run_a["node"]["created"]) == ("main", "main\u00b79", True)
    assert run_a["solution"] == "main", run_a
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

                # design A: its own run on the stage (the tab of its solution), its own tree: the fixture's 20 nodes
                # and the node the run recorded, folded under its solution; m02 selected, its Inspect open
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a", "design": A})
                a = _wait(frame, _STAGE_JS, "S.scope.state === 'own' && S.scope.mode === 'design' && S.model "
                                            "&& S.attempt && S.attempt.endsWith('/1') && S.featured !== null")
                assert a["scope"]["design"] == A and a["tabs"]["main"] == ["", None, None, "main"], a
                assert a["tabs"]["Legacy relay"] == ["Not linked to a requirement", "unlinked", None, None], a
                frame.wait_for_function("() => window.OSOpticsTree.state().nodes === 21", timeout=20000)
                _open_tree(frame)
                t = _wait(frame, _TREE_JS, "S.rows.length === 20")
                assert t["folds"] == ["1 node"] and run_a["node"]["node_id"] not in [r[0] for r in t["rows"]], t
                # the requirement is the tree's root; its solutions and their nodes hang from it
                assert {r[1] for r in t["rows"]} == {A} and t["groups"] == ["Alpha 45 mm"], t
                assert "Current requirement" in t["meta"], t["meta"]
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
                assert b["tabs"]["main"][:2] == ["From another requirement", "other"], b
                t = _wait(frame, _TREE_JS, "S.state.nodes === 0 && S.state.enabled")
                assert t["rows"] == [] and t["links"] == [] and t["state"]["selected"] is None, t
                assert t["detail"] is False and t["inspect"] is False and t["opened"] is False, t
                _open_tree(frame)
                frame.wait_for_timeout(2500)   # a probe or two later: still nothing of A
                t = _tree(frame)
                assert t["rows"] == [] and t["links"] == [] and t["state"]["selected"] is None, t
                assert t["state"]["groups"] == [{"store": B, "title": "Beta 50 mm", "historical": False, "nodes": 0}]
                assert frame.evaluate("() => document.querySelector('#dtree .vt-empty').hidden") is False

                # B publishes: a run (its tree's first node, on its first solution) and then a commit of the same
                # Project, which makes that node a milestone; only B's on the stage and in the tree
                beta = vb._live_project(ws / "beta" / "project.json", 0.003)
                run_b = _bound_run(monkeypatch, ws, beta, ws / "beta" / "run1", design=B, session="conversation-b",
                                   title="Beta")
                assert (run_b["node"]["solution"], run_b["node"]["label"]) == ("s1", "s1\u00b71"), run_b
                assert (folder_b / "VERSION").is_file()
                pb = _wait(frame, _STAGE_JS, f"S.scope.state === 'own' && S.model && {_BETA_JS} && {_BETA_JS}[0] === ''",
                           timeout=60000)
                assert pb["featured"] != a["featured"], pb
                t = _wait(frame, _TREE_JS, "S.state.nodes === 1 && S.folds.length === 1", timeout=15000)
                assert t["rows"] == [] and t["folds"] == ["1 node"], t   # recorded by the run: not a milestone yet
                done = design_tree.commit(beta, workspace=ws, requirement=B, message="beta first")
                b_node = done["node_id"]
                assert b_node == run_b["node"]["node_id"] and done["solution"] == "s1", done
                t = _wait(frame, _TREE_JS, "S.rows.length === 1", timeout=15000)
                assert t["rows"] == [[b_node, B, "false"]] and t["state"]["selected"] is None and t["folds"] == [], t
                assert [_node_of(h) for h in t["links"]] == [f"{b_node}@{B}"], t
                assert server.scoped_trees is not None

                # back to A: A's tree, and A's remembered node (never B's selection, which had none)
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a", "design": A})
                _wait(frame, _STAGE_JS, f"S.scope.state === 'own' && S.featured === {json.dumps(a['featured'])}")
                t = _wait(frame, _TREE_JS, f"S.state.nodes === 21 && S.state.selected === '{m02}'")
                assert t["state"]["store"] == A and t["inspect"] is False, t

                # A from a second conversation of the same design: the same design
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a2", "design": A})
                s2 = _wait(frame, _STAGE_JS, f"S.scope.session === 'conversation-a2' && S.scope.state === 'own' "
                                             f"&& S.featured === {json.dumps(a['featured'])}")
                assert s2["scope"]["own"] == a["scope"]["own"], s2
                _wait(frame, _TREE_JS, "S.state.nodes === 21")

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
                # one root per requirement, then the history; only the current requirement's is open
                t = _wait(frame, _TREE_JS, "S.rows.length === 20")
                assert t["groups"] == ["Alpha 45 mm", "Beta 50 mm", "History"], t["groups"]
                assert t["folded"] == [False, True, True] and {r[1] for r in t["rows"]} == {A}, t
                for store in (B, "~"):
                    frame.click(f"#dtree .dt-group[data-store='{store}'] > .rt-head")
                t = _wait(frame, _TREE_JS, "S.rows.length === 22")
                stores = [r[1] for r in t["rows"]]
                assert stores == [A] * 20 + [B, "~"], stores
                assert t["rows"][-1][0] == history_node and _node_of(t["links"][-1]) == history_node, t
                assert "Whole workspace" in t["meta"], t["meta"]

                # the conversation's scope: its attempts link no node, so no node
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b",
                                                          "scope": "conversation"})
                c = _wait(frame, _STAGE_JS, "S.scope.mode === 'conversation' && S.scope.state === 'own'")
                assert c["tabs"]["main"][:2] == ["From another conversation", "other"], c
                t = _wait(frame, _TREE_JS, "S.state.scope === 'conversation' && S.state.enabled && S.state.nodes === 0")
                assert t["rows"] == [] and t["state"]["groups"] == [], t

                # Chinese labels of the scopes
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "zh-CN"})
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-a", "design": A,
                                                          "scope": "workspace"})
                _open_tree(frame)
                z = _wait(frame, _TREE_JS, "S.rows.length === 20 && S.meta.indexOf('整个工作区') === 0")
                assert z["groups"][-1] == "历史记录", z["groups"]
                zc = _wait(frame, _CARDS_JS, "S.on && S.names[2] === '历史记录'")
                assert zc["names"][:2] == ["Alpha 45 mm", "Beta 50 mm"] and zc["tabs"] == 0, zc
                page.evaluate("m => window.toViewer(m)", {**select, "session": "conversation-b", "design": B})
                zb = _wait(frame, _STAGE_JS, "S.scope.mode === 'design' && S.tabs.main[0] === '来自其他需求'")
                assert zb["tabs"]["Legacy relay"][0] == "未关联到需求", zb
                _open_tree(frame)
                _wait(frame, _TREE_JS, "S.meta.indexOf('当前需求') === 0 && S.rows.length === 1")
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
                # (a busy machine runs the timer less often: the samples are waited for, not only the time; a function,
                # not an expression, which the page's Content-Security-Policy would refuse to evaluate)
                frame.wait_for_function("() => window.__lateSamples.length > 30", timeout=30_000, polling=100)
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
            assert d["tabs"]["main"][:2] == ["From another requirement", "other"], d   # C's solution, C's run
            run_d = _bound_run(monkeypatch, ws, shared, ws / "relay" / "run-d", design=D, session="conversation-d",
                               title="Relay")
            assert run_d["case"] != run_c["case"]   # one Project file, two designs: two cases
            d = _wait(page, _STAGE_JS, f"S.scope.state === 'own' && S.featured === '{run_d['case']}' && S.model",
                      timeout=60000)
            # select m05 in C, m02 in D; a reload keeps each scope's own node
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-c", "design": C})
            # each tree: the fixture's 20 nodes and the node its own run recorded
            page.wait_for_function("() => window.OSOpticsTree.state().nodes === 21 "
                                   f"&& window.OSOpticsTree.state().design === '{C}'", timeout=20000)
            _open_tree(page)
            page.click(f"#dtree [data-node='{m05}'] .vt-line")
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-d", "design": D})
            page.wait_for_function(f"() => window.OSOpticsTree.state().design === '{D}' "
                                   "&& window.OSOpticsTree.state().nodes === 21", timeout=20000)
            assert page.evaluate("() => window.OSOpticsTree.state().selected") is None
            _open_tree(page)
            page.click(f"#dtree [data-node='{m02}'] .vt-line")
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-c", "design": C})
            _wait(page, _TREE_JS, f"S.state.design === '{C}' && S.state.nodes === 21 && S.state.selected === '{m05}' "
                                  f"&& S.state.store === '{C}'")
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-d", "design": D})
            _wait(page, _TREE_JS, f"S.state.design === '{D}' && S.state.nodes === 21 && S.state.selected === '{m02}'")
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


# ------------------------------------------------------------------------------------------------ the tree, summary first
#: the tree panel as it is drawn: the requirement roots, the solution rows, every row in order, the node rows, the
#: folded groups, the filter, and whether everything fits the panel's width
_PANEL_JS = """() => { const d = document.getElementById('dtree'), q = (s, e) => Array.from((e || d).querySelectorAll(s));
  const text = (e, s) => { const x = e.querySelector(s); return x ? x.textContent : null; };
  const box = d.getBoundingClientRect();
  const kind = li => li.classList.contains('rt-root') ? 'R:' + text(li, '.rt-name')
    : li.classList.contains('rt-sol') ? 'S:' + li.getAttribute('data-solution')
    : li.getAttribute('role') === 'treeitem' ? 'N:' + (text(li, '.rt-label') || '?')
    : li.classList.contains('rt-earlier') ? 'E:' + li.textContent
    : 'F:' + (li.querySelector('.rt-foldbtn span:not(.rt-caret)') || li).textContent;
  return {
    meta: text(d, '.vt-meta'),
    roots: q('.rt-root').map(r => ({store: r.getAttribute('data-store'), name: text(r, '.rt-name'),
      open: r.querySelector('.rt-head').getAttribute('aria-expanded'), statement: text(r, '.rt-statement'),
      clamped: !!r.querySelector('.rt-statement') && !r.querySelector('.rt-statement').classList.contains('rt-all'),
      lines: r.querySelector('.rt-statement') ? Math.round(r.querySelector('.rt-statement').getBoundingClientRect().height
        / parseFloat(getComputedStyle(r.querySelector('.rt-statement')).lineHeight)) : 0,
      more: r.querySelector('.rt-more') ? [text(r, '.rt-more'), r.querySelector('.rt-more').getAttribute('aria-expanded')] : null,
      status: text(r, '.rt-status'), history: r.classList.contains('rt-history')})),
    sols: q('.rt-sol').map(s => ({name: s.getAttribute('data-solution'), status: s.getAttribute('data-status'),
      title: text(s, '.rt-name'), code: text(s, '.rt-code'), badges: q('.rt-badge', s).map(b => b.textContent),
      open: s.querySelector('.rt-head').getAttribute('aria-expanded'), from: text(s, '.rt-from'),
      count: text(s, '.rt-count'), when: text(s, '.rt-when'), reason: text(s, '.rt-reason'),
      metrics: q('.rt-metric', s).map(m => [m.textContent, m.classList.contains('met') ? 'met'
        : m.classList.contains('bad') ? 'bad' : '']),
      chosen: s.classList.contains('rt-chosen'), onpath: s.classList.contains('rt-onpath'),
      depth: +s.getAttribute('data-d'), dim: +getComputedStyle(s.querySelector('.rt-head')).opacity})),
    order: q('.rt-tree > li').map(kind),
    rows: q('[role=treeitem]').map(r => ({id: r.getAttribute('data-node'), label: text(r, '.rt-label'),
      score: r.querySelector('.vt-score') ? [r.querySelector('.vt-score').textContent, r.querySelector('.vt-score').classList[1]] : null,
      note: text(r, '.vt-note'), conv: text(r, '.rt-conv'), mine: !!r.querySelector('.rt-conv.mine'),
      when: text(r, '.rt-when'), delivered: !!r.querySelector('.rt-b-delivery'), text: r.textContent,
      milestone: r.classList.contains('rt-ms'), onpath: r.classList.contains('rt-onpath'),
      selected: r.getAttribute('aria-selected')})),
    folds: q('.rt-foldbtn').map(b => [b.textContent, b.getAttribute('aria-expanded')]),
    filter: {shown: !d.querySelector('.rt-tools').hidden, pressed: d.querySelector('.rt-filter').getAttribute('aria-pressed'),
             text: d.querySelector('.rt-filter').textContent,
             value: document.documentElement.getAttribute('data-conversation-only') || ''},
    empty: d.querySelector('.vt-empty').hidden ? null : d.querySelector('.vt-empty').textContent,
    styled: Array.from(document.styleSheets).some(s => (s.href || '').endsWith('/assets/live-tree.css') && s.cssRules.length > 0)
      && getComputedStyle(d).getPropertyValue('--rt-step').trim() === '10px',
    width: Math.round(box.width), fits: d.scrollWidth <= d.clientWidth + 1,
    out: q('.rt-tree > li, .rt-tree > li *').filter(e => { const b = e.getBoundingClientRect();
      return b.width > 0 && (b.right > box.right + 1 || b.left < box.left - 1); }).map(e => e.className).slice(0, 5),
    focus: document.activeElement && d.contains(document.activeElement)
      ? [document.activeElement.tagName, document.activeElement.getAttribute('data-key'),
         document.activeElement.getAttribute('aria-expanded')] : null}; }"""
#: the selected node's detail
_DETAIL_JS = """() => { const d = document.querySelector('#dtree .dt-detail'), t = s => { const x = d.querySelector(s);
    return x ? x.textContent : null; }, a = (s, n) => { const x = d.querySelector(s); return x ? x.getAttribute(n) : null; };
  return d.hidden ? null : {label: t('.dt-d-h .vt-id'), message: t('.dt-d-h .vt-note'), place: t('.rt-d-place'),
    solution: a('.rt-d-place', 'data-solution'), marks: a('.rt-d-place', 'data-marks'), auto: a('.rt-d-auto', 'data-auto'),
    how: t('.rt-d-auto'), hash: t('.rt-hash'), open: a('.dt-open', 'href')}; }"""


def _panel(frame, condition: str = "true", timeout: float = 15000) -> dict:
    return _wait(frame, _PANEL_JS, condition, timeout=timeout)


def _whole_panel(page, frame, path: Path) -> None:
    """A picture of the whole panel (its strip under the stage scrolls; here the window is tall enough for every row
    and the strip takes the height it needs), then the window and the panel as they were."""
    size = page.viewport_size
    page.set_viewport_size({"width": size["width"], "height": 2600})
    frame.evaluate("() => { const d = document.getElementById('dtree'); d.setAttribute('data-shot', d.style.cssText); "
                   "d.style.maxHeight = 'none'; d.style.height = 'auto'; d.style.overflow = 'visible'; }")
    frame.wait_for_timeout(300)
    frame.query_selector("#dtree").screenshot(path=str(path))
    frame.evaluate("() => { const d = document.getElementById('dtree'); d.style.cssText = d.getAttribute('data-shot'); "
                   "d.removeAttribute('data-shot'); }")
    page.set_viewport_size(size)
    frame.wait_for_function("h => window.innerHeight < h", arg=2000, timeout=5000)


def test_tree_panel_shows_the_requirement_its_solutions_and_milestones_first(tmp_path, monkeypatch):
    """The tree panel in the workbench's 420 px pane, Dark English and Light Chinese, on a requirement with three
    solutions (one abandoned, one chosen, one hanging from the chosen one with two runs in progress):
      - the requirement is the root: its name, its statement cut to a few lines with the whole text one press away,
        and one status line (solutions, milestones, the chosen solution);
      - a row per solution: title, name, status, where it starts, node and milestone counts, last activity, the newest
        target metrics with pass and fail; the abandoned one dimmed with its reason and its nodes folded; the chosen
        one and its path marked; the third one under the node it starts from, with its runs in progress, which
        follow the runs as they end;
      - under a solution its milestones only; the nodes between them are one row that opens in place;
      - a node shows its label and message, never its hash, and which conversation wrote it; its detail shows its
        solution, its marks, whether it was recorded automatically and its full id;
      - "This conversation only" (announced by the page, or pressed in the tree) narrows the tree to this
        conversation's nodes and announces itself the same way; a conversation that wrote nothing is told so;
      - the rows fit the pane, the arrow keys move over rows and nodes, a row that opens is a button;
      - the whole workspace: one root per requirement, folded except the current one; a requirement without a node
        shows its root and says so.
    Screenshots of the pane and of the whole panel in each theme."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.tree import store as st
    from tests import test_live_workspace_browser as wsb
    from tests import viewer_tree_fixtures as vf

    shots = vb._screenshot_dir(tmp_path) / "tree"
    shots.mkdir(parents=True, exist_ok=True)
    ws = tmp_path / "ws"
    ws.mkdir()
    st.open_store(ws, create=True, design=None)
    made = vf.two_solutions(ws, A)
    ids = made["ids"]
    vf.register(ws, B, title="Fiber collimator for 1550 nm", spec="collimate a 1550 nm fiber output to 2 mm")
    # the workspace's own tree: one committed node, on top of a node no commit names (nothing says whose it is)
    history = vf.HandTree(ws / ".os-optics", head="main")
    stray = history.node("stray", [], message="brought in by hand",
                         metrics=[{**vf.metric("length", 99.0), "status": None, "assessment": None}])
    old_node = history.commit("main", "an earlier design", parent=stray, metrics=[], record=False)
    history.write()
    runs = [{"attempt_key": f"case/{n}", "status": "running", "end": None, "design": A, "solution": "asphere-short"}
            for n in (1, 2)]
    pane = ("pane-420", 1100, 900, 420, 1)
    with wsb._viewer(ws / ".os-optics" / "live", tree=ws) as (server, instance_id), \
            wsb._workbench(server.url) as port, sync_playwright() as playwright:
        server.scoped_trees.running = lambda: list(runs)
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for theme, locale in (("dark", "en"), ("light", "zh-CN")):
                en = locale == "en"
                runs[:] = [{"attempt_key": f"case/{n}", "status": "running", "end": None, "design": A,
                            "solution": "asphere-short"} for n in (1, 2)]
                s = wsb._Session(browser, port, server, instance_id, size=pane, theme=theme, locale=locale,
                                 shots=shots)
                frame = s.frame
                frame.evaluate("() => { window.__announced = []; document.addEventListener('oso:conversation-only', "
                               "e => window.__announced.push(e.detail)); }")
                s.send({"type": "os-optics.select", "session": "conversation-a", "design": A})
                frame.wait_for_function("() => window.OSOpticsTree.state().nodes === 21", timeout=20000)
                _open_tree(frame)
                both = "In progress · 2 runs" if en else "进行中 · 2 次运行"
                p = _panel(frame, f"S.sols.length === 3 && S.sols[2].badges[0] === '{both}' && S.styled")
                assert p["width"] == 420 and p["fits"] and p["out"] == [], (theme, p["width"], p["out"])

                # the requirement at the root
                assert len(p["roots"]) == 1 and p["roots"][0]["name"] == "780 nm 2x beam expander", p["roots"]
                root = p["roots"][0]
                assert root["statement"] == vf.STATEMENT and root["clamped"] and root["lines"] <= 3, root
                assert root["more"] == ["Show all" if en else "显示全部", "false"] and root["open"] == "true", root
                assert root["status"].startswith("3 solutions · 6 milestones · Chosen: Custom asphere" if en else
                                                 "3 个方案 · 6 个里程碑 · 已选定：Custom asphere"), root["status"]
                assert p["meta"] == ("Current requirement · 3 solutions · 21 nodes" if en else
                                     "当前需求 · 3 个方案 · 21 个节点"), p["meta"]
                frame.click("#dtree .rt-more")
                shown = _panel(frame, "!S.roots[0].clamped")["roots"][0]
                assert shown["lines"] > 3 and shown["more"] == ["Show less" if en else "收起", "true"], shown
                frame.click("#dtree .rt-more")
                _panel(frame, "S.roots[0].clamped")

                # its solutions
                galilean, asphere, short = p["sols"]
                assert [x["name"] for x in p["sols"]] == ["galilean", "asphere", "asphere-short"], p["sols"]
                assert (galilean["title"], galilean["code"], galilean["status"]) == (
                    "Catalog Galilean", "galilean", "abandoned"), galilean
                assert galilean["badges"] == ["Abandoned" if en else "已放弃"] and galilean["open"] == "false", galilean
                assert galilean["reason"] == ("Reason: " if en else "原因：") + "No catalog pair gets under 120 mm"
                assert galilean["count"] == ("6 nodes · 2 milestones" if en else "6 个节点 · 2 个里程碑"), galilean
                assert galilean["dim"] < 0.8 and asphere["dim"] == 1 and short["dim"] == 1, p["sols"]
                assert galilean["metrics"] == [["length 132.5 mm ✗", "bad"], ["wavefront 0.047 waves ✓", "met"]]
                assert (asphere["title"], asphere["code"], asphere["badges"]) == (
                    "Custom asphere", "asphere", ["Chosen" if en else "已选定"]), asphere
                assert asphere["chosen"] and asphere["onpath"] and galilean["onpath"] and not short["onpath"], p["sols"]
                assert asphere["from"] == ("from galilean·1" if en else "从 galilean·1 分出"), asphere
                assert asphere["count"] == ("12 nodes · 3 milestones" if en else "12 个节点 · 3 个里程碑"), asphere
                assert asphere["when"] and asphere["metrics"][2] == ["yield 0.97 ✓", "met"], asphere
                # the third solution has no title: its name stands; it hangs from the chosen one's second milestone
                assert (short["title"], short["code"], short["from"]) == (
                    "asphere-short", None, "from asphere·8" if en else "从 asphere·8 分出"), short
                assert short["badges"] == [both], short
                assert galilean["depth"] < asphere["depth"] < short["depth"], p["sols"]

                def fold(count: int) -> str:
                    return f"F:{count} nodes" if en else f"F:{count} 个节点"

                assert p["order"] == [
                    "R:780 nm 2x beam expander", "S:galilean", "S:asphere", "N:asphere·1", fold(6), "N:asphere·8",
                    "S:asphere-short", fold(2), "N:asphere-short·3", fold(3), "N:asphere·12"], p["order"]
                assert all(f[1] == "false" for f in p["folds"]) and len(p["folds"]) == 3, p["folds"]

                # a node: its label and message, who wrote it; never its hash
                first, second, other, last = p["rows"]
                assert [r["id"] for r in p["rows"]] == [ids["asphere"][0], ids["asphere"][7],
                                                        ids["asphere-short"][2], ids["asphere"][11]], p["rows"]
                assert (first["label"], first["note"]) == ("asphere·1", "asphere on the first lens"), first
                assert first["mine"] and first["conv"] == ("this conversation" if en else "本对话"), first
                assert not other["mine"] and other["conv"] == ("another conversation" if en else "其他对话"), other
                assert last["delivered"] and all(r["milestone"] and r["when"] for r in p["rows"]), p["rows"]
                assert all(r["id"][:8] not in r["text"] for r in p["rows"]), p["rows"]
                assert [r["onpath"] for r in p["rows"]] == [True, True, False, True], p["rows"]
                s.shot(f"tree-420-{theme}-{locale}")
                _whole_panel(s.page, frame, shots / f"tree-panel-420-{theme}-{locale}.png")

                # the nodes between two milestones open in place, and close again
                frame.click("#dtree .rt-fold:not(.rt-loose) .rt-foldbtn")
                opened = _panel(frame, "S.rows.length === 10")
                assert opened["order"][3:11] == ["N:asphere·1", fold(6), *[f"N:asphere·{i}" for i in range(2, 8)]]
                assert opened["order"][11] == "N:asphere·8" and opened["folds"][0][1] == "true", opened["order"]
                inside = opened["rows"][1]
                assert (inside["label"], inside["milestone"], inside["note"]) == (
                    "asphere·2", False, "automatic record" if en else "自动记录"), inside
                assert opened["fits"] and opened["out"] == [], opened["out"]

                # the detail of a milestone and of a node a run recorded
                frame.click(f"#dtree [data-node='{ids['asphere'][7]}'] .vt-line")
                d = _wait(frame, _DETAIL_JS, "S && S.open")
                assert (d["label"], d["message"]) == ("asphere·8", "conic and spacing re-optimized"), d
                assert (d["solution"], d["marks"], d["auto"]) == ("asphere", "milestone", "0"), d
                assert d["place"] == ("Solution: Custom asphere (asphere) · Milestone" if en else
                                      "方案：Custom asphere (asphere) · 里程碑"), d
                assert d["hash"] == ids["asphere"][7] and ids["asphere"][7] in d["open"], d
                frame.click(f"#dtree [data-node='{ids['asphere'][2]}'] .vt-line")
                d = _wait(frame, _DETAIL_JS, f"S && S.hash === '{ids['asphere'][2]}'")
                assert (d["label"], d["marks"], d["auto"]) == ("asphere·3", "", "1"), d
                assert d["how"] == ("Recorded automatically when a run finished" if en else "运行完成时自动记录"), d
                frame.click(f"#dtree [data-node='{ids['asphere'][11]}'] .vt-line")
                d = _wait(frame, _DETAIL_JS, f"S && S.hash === '{ids['asphere'][11]}'")
                assert d["marks"] == "milestone delivery" and ("Delivered" if en else "已交付") in d["place"], d
                _whole_panel(s.page, frame, shots / f"tree-panel-420-{theme}-{locale}-open.png")
                frame.click("#dtree .rt-fold:not(.rt-loose) .rt-foldbtn")
                _panel(frame, "S.rows.length === 4")

                # the keyboard: the arrows move over the rows that open and the nodes; a button opens its row
                frame.focus("#dtree .rt-root > .rt-head")
                frame.press("#dtree .rt-root > .rt-head", "ArrowDown")
                k = _panel(frame, "S.focus && S.focus[1] === 's|" + A + "|galilean'")
                assert k["focus"] == ["BUTTON", f"s|{A}|galilean", "false"], k["focus"]
                s.page.keyboard.press("Enter")
                k = _panel(frame, "S.sols[0].open === 'true' && S.rows.length === 6")
                assert k["focus"] == ["BUTTON", f"s|{A}|galilean", "true"], k["focus"]
                # the solution that starts at its first node hangs right under that node
                assert k["order"][1:4] == ["S:galilean", "N:galilean·1", "S:asphere"], k["order"]
                assert k["order"][-2:] == [fold(4), "N:galilean·6"], k["order"]
                s.page.keyboard.press("ArrowDown")
                k = _panel(frame, f"S.focus && S.focus[1] === 'n|{A}|{ids['galilean'][0]}'")
                assert k["focus"][0] == "LI", k["focus"]
                s.page.keyboard.press("ArrowUp")
                s.page.keyboard.press("ArrowLeft")
                _panel(frame, "S.sols[0].open === 'false' && S.rows.length === 4")

                # the runs in progress follow the runs
                runs.pop()
                p = _panel(frame, "S.sols[2].badges[0] === '" + ("In progress · 1 run" if en else "进行中 · 1 次运行") + "'")
                runs.clear()
                p = _panel(frame, "S.sols[2].badges[0] === '" + ("In progress" if en else "进行中") + "'")
                assert ("In progress" if en else "进行中") not in p["roots"][0]["status"], p["roots"]

                # "This conversation only", announced by the page: this conversation's nodes on their own solution
                assert p["filter"] == {"shown": True, "pressed": "false", "value": "",
                                       "text": "This conversation only" if en else "只看本对话"}, p["filter"]
                frame.evaluate("() => { document.documentElement.dataset.conversationOnly = '1'; "
                               "document.dispatchEvent(new CustomEvent('oso:conversation-only', "
                               "{detail: {on: true, conversation: 'conversation-a'}})); }")
                n = _panel(frame, "S.sols.length === 1")
                assert n["sols"][0]["name"] == "asphere" and n["sols"][0]["from"] is None, n["sols"]
                assert n["order"] == ["R:780 nm 2x beam expander", "S:asphere", "N:asphere·1", fold(6),
                                      "N:asphere·8", fold(3), "N:asphere·12"], n["order"]
                assert n["filter"]["pressed"] == "true" and all(r["mine"] for r in n["rows"]), n
                assert n["meta"].endswith("1 solution · 12 nodes" if en else "1 个方案 · 12 个节点"), n["meta"]
                assert frame.evaluate("() => window.OSOpticsTree.state().filter") is True
                # the tree's own toggle turns it off and says so the same way
                frame.click("#dtree .rt-filter")
                off = _panel(frame, "S.sols.length === 3")
                assert off["filter"]["value"] == "" and off["filter"]["pressed"] == "false", off["filter"]
                assert frame.evaluate("() => window.__announced.slice(-1)[0]") == {
                    "on": False, "conversation": "conversation-a", "lineage": []}
                frame.click("#dtree .rt-filter")
                on = _panel(frame, "S.sols.length === 1")
                assert on["filter"]["value"] == "1", on["filter"]
                assert frame.evaluate("() => window.__announced.slice(-1)[0]") == {
                    "on": True, "conversation": "conversation-a", "lineage": []}
                # another conversation of the requirement: the host named it, so the filter is the host's again
                # (off); turned on, the tree shows that conversation's nodes. One that wrote nothing is told so
                s.send({"type": "os-optics.select", "session": "conversation-b", "design": A})
                frame.wait_for_function("() => window.OSOpticsTree.state().nodes === 21 "
                                        "&& window.__live.scope().session === 'conversation-b'", timeout=20000)
                _open_tree(frame)
                b = _panel(frame, "S.sols.length === 3")
                assert b["filter"] == {"shown": True, "pressed": "false", "value": "",
                                       "text": "This conversation only" if en else "只看本对话"}, b["filter"]
                frame.click("#dtree .rt-filter")
                b = _panel(frame, "S.sols.length === 2")
                assert frame.evaluate("() => window.__live.listing().only") is True   # the page's own filter moved
                assert [x["name"] for x in b["sols"]] == ["galilean", "asphere-short"], b["sols"]
                assert b["rows"] and all(r["mine"] for r in b["rows"]), b["rows"]
                # the host's own "conversation" scope of a conversation that has a requirement: that requirement with
                # the filter on
                s.send({"type": "os-optics.select", "session": "conversation-z", "design": A, "scope": "conversation"})
                frame.wait_for_function("() => window.OSOpticsTree.state().nodes === 21 "
                                        "&& window.__live.scope().session === 'conversation-z'", timeout=20000)
                assert frame.evaluate("() => [window.OSOpticsTree.state().scope, window.OSOpticsTree.state().filter]") \
                    == ["design", True]
                _open_tree(frame)
                z = _panel(frame, "S.empty !== null && S.roots.length === 1")
                assert z["sols"] == [] and z["rows"] == [], z
                assert ("This conversation has written no node here yet" if en else "本对话还没有在这里写入节点") in z["empty"]
                frame.click("#dtree .rt-unfilter")
                z = _panel(frame, "S.sols.length === 3 && S.empty === null")
                assert z["filter"]["value"] == "" and not any(r["mine"] for r in z["rows"]), z["filter"]

                # the whole workspace: a root per requirement, the current one open; the others one press away
                s.send({"type": "os-optics.select", "session": "conversation-a", "design": A, "scope": "workspace"})
                frame.wait_for_function("() => window.OSOpticsTree.state().groups.length === 3", timeout=20000)
                _open_tree(frame)
                w = _panel(frame, "S.roots.length === 3")
                assert [(r["name"], r["open"], r["history"]) for r in w["roots"]] == [
                    ("780 nm 2x beam expander", "true", False), ("Fiber collimator for 1550 nm", "false", False),
                    ("History" if en else "历史记录", "false", True)], w["roots"]
                assert w["roots"][1]["status"] == ("No nodes yet" if en else "尚无节点"), w["roots"]
                assert w["roots"][1]["statement"] is None and len(w["sols"]) == 3 and w["fits"], w["roots"]
                assert {r["id"] for r in w["rows"]} <= {i for group in ids.values() for i in group}, w["rows"]
                frame.click("#dtree .rt-root[data-store='~'] > .rt-head")
                w = _panel(frame, "S.roots[2].open === 'true' && S.sols.length === 4")
                assert w["rows"][-1]["id"] == old_node and w["rows"][-1]["label"] == "main·1", w["rows"][-1]
                # a node of a run without targets says it was computed, in neither the met nor the unmet tone
                assert w["rows"][-1]["score"] == ["done" if en else "完成", "neutral"], w["rows"][-1]
                assert w["roots"][2]["statement"], w["roots"][2]
                # a node no solution holds: one folded group at the end of its tree, named plainly
                loose = "F:Not part of a solution: 1 node" if en else "F:未归入方案：1 个节点"
                assert w["order"][-3:] == ["S:main", "N:main·1", loose], w["order"][-4:]
                frame.click("#dtree .rt-loose .rt-foldbtn")
                w = _panel(frame, f"S.rows.length && S.rows[S.rows.length - 1].id === '{stray}'")
                assert (w["rows"][-1]["label"], w["rows"][-1]["note"]) == (None, "brought in by hand"), w["rows"][-1]
                assert w["rows"][-1]["score"] is None, w["rows"][-1]   # (a number nobody judged is no "0 of 1")
                frame.click("#dtree .rt-loose .rt-foldbtn")
                _panel(frame, f"S.rows[S.rows.length - 1].id === '{old_node}'")
                frame.click(f"#dtree .rt-root[data-store='{B}'] > .rt-head")
                w = _panel(frame, "S.roots[1].open === 'true'")
                assert w["roots"][1]["statement"] == "collimate a 1550 nm fiber output to 2 mm", w["roots"][1]
                _whole_panel(s.page, frame, shots / f"tree-panel-420-{theme}-{locale}-workspace.png")

                # a requirement with no node yet: its root, its statement, and why the tree is empty
                s.send({"type": "os-optics.select", "session": "conversation-a", "design": B})
                frame.wait_for_function(f"() => window.OSOpticsTree.state().design === '{B}' "
                                        "&& window.OSOpticsTree.state().groups.length === 1", timeout=20000)
                _open_tree(frame)
                e = _panel(frame, "S.roots.length === 1 && S.empty !== null")
                assert e["roots"][0]["name"] == "Fiber collimator for 1550 nm" and e["roots"][0]["open"] == "true"
                assert e["roots"][0]["statement"] == "collimate a 1550 nm fiber output to 2 mm", e["roots"]
                assert e["sols"] == [] and e["rows"] == [], e
                assert ("This requirement has no node yet" if en else "此需求还没有节点") in e["empty"], e["empty"]
                # its first run, before any node: the solution it names is there, in progress
                runs[:] = [{"attempt_key": "case/9", "status": "running", "end": None, "design": B, "solution": "s1"}]
                e = _panel(frame, "S.sols.length === 1")
                assert (e["sols"][0]["name"], e["sols"][0]["badges"]) == (
                    "s1", ["In progress · 1 run" if en else "进行中 · 1 次运行"]), e["sols"]
                assert e["sols"][0]["count"] == ("No nodes yet" if en else "尚无节点"), e["sols"]
                _whole_panel(s.page, frame, shots / f"tree-panel-420-{theme}-{locale}-empty.png")
                assert s.errors == [], s.errors
                s.close()
        finally:
            browser.close()


def test_standalone_tree_panel_follows_a_requirement_whose_first_node_comes_later(tmp_path, monkeypatch):
    """Standalone, an older workspace: the page opened before the current requirement's first node shows History, then
    that requirement's tree when the node is there, without a reload; its node link selects the node."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit import design_scope
    from tests import viewer_tree_fixtures as vf

    ws = tmp_path / "ws"
    shutil.copytree(ROOT / "docs" / "design-tree" / "fixture", ws)
    root = vf.register(ws, A, name="New lens", statement="a new requirement")
    design_scope.write_current(ws, A, None)
    with vb._live_server(tmp_path / "channel", tree=ws) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._live_page(browser, server.url, width=900, height=800)
            page.wait_for_function("() => window.OSOpticsTree && window.OSOpticsTree.state().nodes === 20", timeout=20000)
            _open_tree(page)
            assert [r["name"] for r in _panel(page, "S.rows.length === 20")["roots"]] == ["History"]
            page.evaluate("() => { window.__samePage = true; }")
            tree = vf.HandTree(root, head="s1")
            node = tree.commit("s1", "first")
            tree.write()
            p = _panel(page, "S.rows.length === 1")
            assert [(r["name"], r["history"]) for r in p["roots"]] == [("New lens", False)], p["roots"]
            assert page.evaluate("([id, store]) => window.OSOpticsTree.select(id, store)", [node, A]) is True
            assert page.evaluate("() => window.OSOpticsTree.state().selected") == node
            assert page.evaluate("() => window.__samePage") is True
            assert errors == [], errors
        finally:
            browser.close()


def test_tree_panel_reads_an_earlier_kit_s_tree_and_a_large_tree(tmp_path, monkeypatch):
    """Standalone. The tree of an earlier kit (the shared fixture: no requirement, no solution record, no mark) has
    the root "History" and its branches as solutions, each node a milestone named by its solution; no conversation is
    named, so no filter is offered. A requirement of 2400 nodes (more than a tree document holds) draws its summary
    with a row per solution, milestone and folded group, never one per node; a folded group opens in place, a page of
    nodes at a time."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from tests import viewer_tree_fixtures as vf

    shots = vb._screenshot_dir(tmp_path) / "tree"
    shots.mkdir(parents=True, exist_ok=True)
    ws = tmp_path / "ws"
    shutil.copytree(ROOT / "docs" / "design-tree" / "fixture", ws)
    big = vf.register(ws, A, name="A large requirement", statement="thousands of nodes")
    vf.large(big, solutions=4, nodes=2400, every=250)
    with vb._live_server(tmp_path / "channel", tree=ws) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._live_page(browser, server.url, width=420, height=900)
            page.wait_for_function("() => window.OSOpticsTree && window.OSOpticsTree.state().nodes === 20", timeout=20000)
            _open_tree(page)
            p = _panel(page, "S.rows.length === 20 && S.styled")
            assert [(r["name"], r["history"], r["open"]) for r in p["roots"]] == [("History", True, "true")], p["roots"]
            assert p["roots"][0]["status"] == "3 solutions · 20 milestones" and p["roots"][0]["statement"], p["roots"]
            assert p["meta"] == "3 solutions · 20 nodes" and p["filter"]["shown"] is False, (p["meta"], p["filter"])
            assert [(x["name"], x["title"], x["status"], x["from"], x["count"]) for x in p["sols"]] == [
                ("main", "main", "active", None, "8 nodes · 8 milestones"),
                ("cand-a", "cand-a", "active", "from main·3", "6 nodes · 6 milestones"),
                ("cand-b", "cand-b", "active", "from main·3", "6 nodes · 6 milestones")], p["sols"]
            assert p["order"][:5] == ["R:History", "S:main", "N:main·1", "N:main·2", "N:main·3"], p["order"][:6]
            assert p["order"][5] == "S:cand-a" and p["folds"] == [] and p["fits"] and p["out"] == [], p["order"]
            assert all(r["conv"] is None and r["milestone"] for r in p["rows"]), p["rows"]
            page.screenshot(path=str(shots / "tree-420-standalone-history.png"))

            # 2400 nodes on four solutions: the document holds the newest 2000; the summary holds them all
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-a", "design": A})
            page.wait_for_function(f"() => window.OSOpticsTree.state().design === '{A}' "
                                   "&& window.OSOpticsTree.state().nodes === 2000", timeout=120000)
            started = page.evaluate("() => { const t = performance.now(); window.OSOpticsTree.open(); "
                                    "return performance.now() - t; }")
            p = _panel(page, "S.sols.length === 4")
            assert started < 500, started   # drawn at once: the rows are the summary's
            drawn = page.evaluate("() => document.querySelectorAll('#dtree .rt-tree > li').length")
            assert drawn == 1 + 4 * (1 + 1 + 3 + 3) and len(p["rows"]) == 12, (drawn, p["order"])
            assert p["meta"] == "Current requirement · 4 solutions · 2400 nodes", p["meta"]
            assert p["roots"][0]["status"] == "4 solutions · 12 milestones", p["roots"]
            assert [(x["name"], x["count"], x["from"]) for x in p["sols"]] == [
                ("s1", "600 nodes · 3 milestones", None), *[(f"s{i}", "600 nodes · 3 milestones", "from s1·1")
                                                              for i in (2, 3, 4)]], p["sols"]
            # s1: its first milestone (older than the nodes sent) with the solutions that start there, then what is
            # not listed and the nodes sent
            at = p["order"].index("S:s1")
            assert p["order"][at:at + 3] == ["S:s1", "N:s1·1", "S:s2"], p["order"][at:at + 4]
            assert p["order"][-6:] == ["E:99 earlier nodes are not listed here", "F:150 nodes", "N:s1·251",
                                       "F:249 nodes", "N:s1·501", "F:99 nodes"], p["order"][-7:]
            # a group of 249 nodes opens its newest 200, then the rest
            page.locator("#dtree .rt-foldbtn", has_text="249 nodes").last.click()
            o = _panel(page, "S.rows.length === 212")
            at = len(o["order"]) - 1 - o["order"][::-1].index("F:249 nodes")
            assert o["order"][at + 1:at + 3] == ["F:Show 49 earlier nodes", "N:s1·301"], o["order"][at:at + 4]
            assert o["order"][at + 201] == "N:s1·500" and o["order"][at + 202] == "N:s1·501", o["order"][at + 200:at + 204]
            page.locator("#dtree .rt-foldbtn", has_text="Show 49 earlier nodes").click()
            o = _panel(page, "S.rows.length === 261")
            assert o["order"][at + 1] == "N:s1·252" and o["fits"], o["order"][at:at + 3]
            assert errors == [], errors
        finally:
            browser.close()
