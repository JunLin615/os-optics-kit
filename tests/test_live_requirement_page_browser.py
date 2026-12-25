"""Real-browser checks of the Live page's requirement view: the scope control's two entries with the filter "This
conversation only", tabs, seats and lanes grouped per solution, and the whole-workspace scope's cards.

  - The filter narrows what is listed to the cases the conversation ran, is announced for the design tree
    (``<html data-conversation-only>`` and the document event ``oso:conversation-only``), follows that event from the
    tree, and is what a host's ``scope: "conversation"`` means for a conversation that has a requirement (without one:
    the conversation's own runs, as before). Without a conversation it cannot be set and says why.
  - A case that names its solution shares one tab, one seat and one lane with the other files of that solution; one
    that names only a variant (an earlier hub) is grouped by it; one that names neither keeps its own tab, and a hub
    that publishes neither field leaves one tab per design case.
  - The workspace scope shows one card per requirement from the design tree's scope document (name, statement,
    solutions with status and counts, last activity, runs in progress), then "History"; a card opens its requirement
    with a way back; a document without the new members still gives a card per requirement.

Most runs here are attempts written the way ``live run`` writes them, bound to a requirement (the records' ``design``),
with no Engine behind them, and most tests set the hub's ``solution`` and the tree document's ``requirement`` and
``solutions`` in the browser (the contract the page is written against), so a test can name exact statuses and counts.
The last test uses none of that: a requirement recorded by real runs, commits, marks and solution records, read through
the real hub and tree documents.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import socket
import threading
import time

import pytest

from os_optics_kit.live.capture import NAME_MAX, SESSION_ENVS, run_stream
from tests import test_viewer_browser as vb

DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE")
A, B = "d-aaaaaaaaaaaa", "d-bbbbbbbbbbbb"
STATEMENT_A = ("780 nm, 3 mm input beam, 2x expansion, shortest overall length. Catalog lenses first; a custom asphere "
               "only if the catalog pair cannot reach 45 mm. Wavefront error under a quarter wave at the output, and "
               "the housing must fit the existing 30 mm cage.")


@pytest.fixture(autouse=True)
def _no_host_env(monkeypatch, tmp_path):
    for name in (*SESSION_ENVS, *DESIGN_ENVS, "OS_OPTICS_KIT_LIVE_CHANNEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))


# ------------------------------------------------------------------------------------------------ the workspace
def _register(ws: Path, design: str, name: str, statement: str, created_at: str) -> None:
    """A requirement as the host registers it (``design.json``: ``title`` = its name, ``spec`` = its statement cut)."""
    folder = ws / ".os-optics" / "designs" / design
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "design.json").write_text(json.dumps({
        "schema": "os-optics.design", "v": 1, "id": design, "title": name, "spec": statement[:300], "name": name,
        "requirement": statement, "created_at": created_at, "updated_at": created_at,
        "created_by": {"root": "conversation-a"}, "source": None}), encoding="utf-8")


def _workspace(tmp_path: Path) -> tuple[Path, Path]:
    """A workspace with two requirements and its own (empty) tree; returns it and its channel."""
    from os_optics_kit.tree import store as st

    ws = tmp_path / "ws"
    ws.mkdir()
    st.open_store(ws, create=True)
    _register(ws, A, "780 nm 2x beam expander", STATEMENT_A, "2026-12-17T01:00:00Z")
    _register(ws, B, "Relay 50 mm", "A 1:1 relay, 50 mm track, visible band.", "2026-12-17T02:00:00Z")
    return ws, ws / ".os-optics" / "live"


class _Run:
    """One running attempt written the way ``live run`` writes its start (registration, the attempt's claim, a
    heartbeat every second), bound like a host's shell binds it: ``design`` (the requirement), ``variant``,
    ``session``; ``solution``: the solution its start record names, as this kit's ``live run`` writes it (None: only
    the variant, as an earlier kit wrote). No Engine behind it."""

    def __init__(self, channel: Path, case: str, folder: Path, *, title: str, session: str | None = None,
                 design: str | None = None, variant: str | None = None, agent: str | None = None,
                 power_w: float = 0.001, solution: str | None = None) -> None:
        from datetime import datetime, timezone

        from os_optics_kit.live import registry
        from os_optics_kit.study.store import process_state

        project = vb._live_project(folder / case / "project.json", power_w)
        reg = registry.register(channel, case, project, project.read_bytes(), title=title, agent=agent,
                                session=session, design=design, variant=variant)
        self.writer = registry.AttemptWriter(channel, case, reg.version_id)
        pid, now = os.getpid(), time.time()
        n = self.writer.begin({
            "label": None, "agent": agent, "project": project.as_posix(), "run_dir": (folder / case / "run").as_posix(),
            "started_at": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "started_t": now, "pid": pid, "wrapper_pid": pid, "host": socket.gethostname(),
            "process_started": process_state(pid)[1], "compute_budget": None, "wavelengths_nm": [550.0],
            "changes": None, "engine_args": [], **({"session": session} if session else {}),
            **registry.design_fields(design, variant, solution)})
        assert n is not None, self.writer.error
        self.key = f"{case}/{n}"
        self._stop = threading.Event()
        self.writer.beat()
        self._thread = threading.Thread(target=self._beat, daemon=True)
        self._thread.start()

    def _beat(self) -> None:
        while not self._stop.wait(1.0):
            self.writer.beat()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


def _bound_run(monkeypatch, ws: Path, case: str, *, design: str, title: str, session: str, agent: str,
               power_w: float = 0.001) -> None:
    """``live run`` of a Project as a host's shell bound to ``design`` runs it (the Engine for real: a verified
    result), published into the workspace's own channel."""
    project = vb._live_project(ws / case / "project.json", power_w)
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", design)
    monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(ws))
    err = io.StringIO()
    try:
        code = run_stream(project, ws / case / "run", channel=None, case=case, case_title=title, session=session,
                          agent=agent, stdout=io.StringIO(), stderr=err)
    finally:
        for name in DESIGN_ENVS:
            monkeypatch.delenv(name, raising=False)
    assert code in (0, 1, 2, 3), err.getvalue()
    found = [json.loads(line)["live"] for line in err.getvalue().splitlines() if line.startswith('{"live"')]
    assert len(found) == 1 and found[0].get("design") == design, err.getvalue()


@contextlib.contextmanager
def _runs():
    """Collects the runs a test starts and stops their heartbeats when it ends."""
    started: list[_Run] = []
    try:
        yield started
    finally:
        for run in started:
            run.stop()


# ------------------------------------------------------------------------------------------------ what other lanes add
#: the page's own fetch, with the JSON answers of the paths matching ``PATTERN`` passed through ``CHANGE`` (set before
#: the page's scripts run, in the Viewer's frame too)
_ANSWERS_JS = """(() => { const pattern = new RegExp(PATTERN), real = window.fetch, data = DATA;
  const change = CHANGE;
  window.fetch = function (input, init) {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    const answer = real.apply(this, arguments);
    if (!pattern.test(url)) return answer;
    return answer.then(r => !r.ok ? r : r.clone().json().then(doc => { change(doc, data);
      return new Response(JSON.stringify(doc), {status: r.status, statusText: r.statusText, headers: r.headers}); }));
  }; })();"""


def _answers(page, pattern: str, change: str, data: dict) -> None:
    page.add_init_script(_ANSWERS_JS.replace("PATTERN", json.dumps(pattern)).replace("CHANGE", change)
                         .replace("DATA", json.dumps(data)))


def _hub_names_solutions(page, solutions: dict[str, str]) -> None:
    """The hub as it will publish the solution: in the state the page reads, the cases named in ``solutions`` (case
    key -> solution), their versions and their attempts gain ``solution``, and the case's ``solutions`` (what the page
    groups a case by) is that one solution: a real run of such a case (the Engine, bound to a requirement without a
    solution of its own) would otherwise keep the one its node went to."""
    _answers(page, r"/api/live/state(\?|$)", """(state, names) => (state.cases || []).forEach(c => {
      const name = names[c.case_key];
      if (name) { [c, ...(c.versions || []), ...(c.attempts || [])].forEach(r => { r.solution = name; });
                  c.solutions = [name]; } })""",
             solutions)


def _tree_names_requirements(page, members: dict[str, dict]) -> None:
    """The design tree's scope document as it will be: each group named in ``members`` (store -> ``{"requirement",
    "solutions"}``) gains those members; everything else is the Viewer's own answer."""
    _answers(page, r"/api/tree/scope\?", """(doc, members) => (doc.groups || []).forEach(g => {
      Object.assign(g, members[g.store] || {}); })""", members)


def _solution(name: str, status: str, nodes: int, milestones: int, *, title: str | None = None,
              reason: str | None = None, last: str = "2026-12-18T21:16:05Z", conversations: tuple[str, ...] = ()) -> dict:
    """A solution as ``node status`` lists it (the members the page reads)."""
    return {"name": name, "title": title, "status": status, "reason": reason, "from": None, "head": "0" * 64,
            "nodes": nodes, "registered": True, "milestone_count": milestones, "milestones": [],
            "last": {"node_id": "0" * 64, "label": f"{name}·{nodes}", "t": last, "message": "latest"},
            "metrics": {}, "conversations": list(conversations), "running": []}


TREE = {
    A: {"requirement": {"id": A, "name": "780 nm 2x beam expander", "statement": STATEMENT_A},
        "solutions": [_solution("s1", "abandoned", 31, 2, reason="length floor reached"),
                      _solution("asphere", "chosen", 58, 3, title="Custom asphere", conversations=("conversation-a",)),
                      _solution("b2", "active", 44, 2)]},
    B: {"requirement": {"id": B, "name": "Relay 50 mm", "statement": "A 1:1 relay, 50 mm track, visible band."},
        "solutions": []},
    "~": {"requirement": None, "solutions": [_solution("main", "active", 3, 3)]},
}


# ------------------------------------------------------------------------------------------------ the page, as seen
#: what a viewer can see of the scope: the control, the filter, the tabs and seats listed, the cards, the way back
_PAGE_JS = """() => { const L = window.__live, q = id => document.getElementById(id);
  const seen = e => !!e && !e.hidden && getComputedStyle(e).display !== 'none' && getComputedStyle(e).visibility !== 'hidden';
  const all = s => Array.from(document.querySelectorAll(s));
  const sel = q('scopesel'), only = q('convonly'), crumb = q('reqcrumb'), card = q('scope-card');
  return {scope: L.scope(), listing: L.listing(),
    control: seen(sel) ? {value: sel.value, names: Array.from(sel.options).map(o => o.textContent),
                          values: Array.from(sel.options).map(o => o.value), title: sel.title} : null,
    only: seen(only) ? {text: only.textContent, pressed: only.getAttribute('aria-pressed'),
                        disabled: only.getAttribute('aria-disabled'), title: only.title} : null,
    flag: document.documentElement.dataset.conversationOnly,
    tabs: all('#tabs-track .tabw').filter(seen).map(w => w.querySelector('.label').textContent),
    seats: all('#seats .seat').filter(seen).map(s => s.querySelector('.seat-name').textContent),
    card: seen(card) ? card.querySelector('.sc-title').textContent : null,
    crumb: seen(crumb) ? [q('reqback').textContent, q('reqname').textContent] : null,
    cards: seen(q('reqs')) ? all('#reqs .rq-card').map(c => ({id: c.getAttribute('data-id'),
      name: c.querySelector('.rq-name').textContent, chip: (c.querySelector('.rq-chip') || {}).textContent || '',
      running: (c.querySelector('.rq-run') || {}).textContent || '',
      statement: (c.querySelector('.rq-st') || {}).textContent || '',
      solutions: Array.from(c.querySelectorAll('.rq-sol')).map(r => Array.from(r.children).map(x => x.textContent).join(' | ')),
      more: Array.from(c.querySelectorAll('.rq-more')).map(x => x.textContent),
      facts: c.querySelector('.rq-facts').textContent})) : null,
    events: (window.__only || []).slice()}; }"""
#: every announcement of the filter, recorded from now on
_RECORD_JS = """() => { window.__only = [];
  document.addEventListener('oso:conversation-only', e => window.__only.push(e.detail)); }"""


def _seen(page, want: str, timeout: float = 20000) -> dict:
    """Waits until ``want`` (JS over ``S``, the page as _PAGE_JS reads it) holds; returns that reading. A wait that
    times out says what the page showed instead."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    try:
        page.wait_for_function("() => { const S = (" + _PAGE_JS + ")(); try { return !!(" + want + "); } "
                               "catch (e) { return false; } }", timeout=timeout)
    except PlaywrightTimeout:
        raise AssertionError(f"waited {timeout / 1000:g} s for {want}; the page shows {page.evaluate(_PAGE_JS)}") from None
    return page.evaluate(_PAGE_JS)


def _shots(tmp_path: Path) -> Path:
    out = vb._screenshot_dir(tmp_path) / "requirements"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _open(browser, url: str, *, width: int = 1440, height: int = 900, before=None):
    """A Live page of its own at ``url`` (``before(page)``: routes to set up before it loads), with its errors."""
    page = browser.new_page(viewport={"width": width, "height": height}, locale="en-US")
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    if before is not None:
        before(page)
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
    return page, errors


def test_this_conversation_only_is_a_filter_beside_two_scopes_and_is_announced_for_the_tree(tmp_path):
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    ws, channel = _workspace(tmp_path)
    with _runs() as runs:
        runs.append(_Run(channel, "alpha", ws, title="Alpha", session="conversation-a", design=A))
        runs.append(_Run(channel, "beta", ws, title="Beta", session="conversation-b", design=A, power_w=0.002))
        runs.append(_Run(channel, "gamma", ws, title="Gamma", session="conversation-a", design=B, power_w=0.003))
        runs.append(_Run(channel, "legacy", ws, title="Legacy", session="conversation-a", power_w=0.004))
        with vb._live_server(channel, tree=ws) as server, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page, errors = _open(browser, server.url)
                vb._wait_atts(page, "Object.keys(A).length === 4")
                page.evaluate(_RECORD_JS)
                assert page.evaluate(_PAGE_JS)["flag"] == ""   # set from the start: nothing to narrow yet

                # a requirement's scope: two entries, the filter off; every conversation's runs of the requirement
                page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-a", "design": A})
                s = _seen(page, "S.scope.mode === 'design' && S.tabs.length === 2 && S.seats.length === 2")
                assert s["tabs"] == ["Alpha", "Beta"] and s["seats"] == ["Alpha", "Beta"], s
                assert s["control"]["names"] == ["Current requirement", "Whole workspace"], s
                assert s["control"]["values"] == ["design", "workspace"] and s["control"]["value"] == "design", s
                assert s["only"]["text"] == "This conversation only" and s["only"]["pressed"] == "false", s
                assert s["only"]["disabled"] is None and s["flag"] == "", s
                assert s["listing"] == {"mode": "design", "host": "design", "chosen": None,
                                        "choices": ["design", "workspace"], "away": ["gamma", "legacy"],
                                        "only": False, "browsing": None, "overview": False}, s
                assert s["events"] == [{"on": False, "conversation": "conversation-a", "lineage": []}], s
                # the conversation as a label: said on the tab and the seat of another conversation's runs, and in
                # every run's title
                page.wait_for_function("() => Array.from(document.querySelectorAll('#seats .seat')).filter(s => "
                                       "s.style.display !== 'none' && s.querySelector('.run')).length === 2", timeout=10000)
                labels = page.evaluate("""() => ({
                  tabs: Array.from(document.querySelectorAll('#tabs-track .tabw:not(.away) .tab')).map(t =>
                    [t.querySelector('.label').textContent, t.getAttribute('data-conversation'),
                     t.querySelector('.conv').textContent, t.title.includes('this conversation')]),
                  seats: Array.from(document.querySelectorAll('#seats .seat')).filter(s => s.style.display !== 'none')
                    .map(s => [s.querySelector('.seat-org').textContent, s.classList.contains('foreign'),
                               s.querySelector('.run').title])})""")
                assert labels["tabs"] == [["Alpha", "own", "", True],
                                          ["Beta", "other", "another conversation", False]], labels
                assert [x[:2] for x in labels["seats"]] == [["", False], ["another conversation", False]], labels
                assert labels["seats"][0][2].endswith(" · this conversation"), labels
                assert " · another conversation " in labels["seats"][1][2], labels

                # the viewer turns the filter on: this conversation's cases of the requirement, and it is announced
                page.click("#convonly")
                s = _seen(page, "S.listing.only && S.tabs.length === 1 && S.seats.length === 1")
                assert s["tabs"] == ["Alpha"] and s["seats"] == ["Alpha"] and s["flag"] == "1", s
                assert s["only"]["pressed"] == "true" and s["scope"]["mode"] == "design", s
                assert s["scope"]["own"] == ["alpha", "beta"], s   # whose a result is does not change
                assert s["listing"]["away"] == ["beta", "gamma", "legacy"], s
                assert "1 case of other conversations is put away" in s["control"]["title"], s
                assert s["events"][-1] == {"on": True, "conversation": "conversation-a", "lineage": []}, s

                # the design tree's own control turns it off: the page's control follows
                page.evaluate("() => document.dispatchEvent(new CustomEvent('oso:conversation-only', "
                              "{detail: {on: false, conversation: 'conversation-a'}}))")
                s = _seen(page, "!S.listing.only && S.tabs.length === 2")
                assert s["only"]["pressed"] == "false" and s["flag"] == "" and s["tabs"] == ["Alpha", "Beta"], s
                # and on again
                page.evaluate("() => document.dispatchEvent(new CustomEvent('oso:conversation-only', "
                              "{detail: {on: true, conversation: 'conversation-a'}}))")
                s = _seen(page, "S.listing.only && S.tabs.length === 1")
                assert s["only"]["pressed"] == "true" and s["flag"] == "1", s
                page.click("#convonly")
                _seen(page, "!S.listing.only && S.tabs.length === 2")

                # the host's "conversation" scope of a conversation with a requirement: the requirement, narrowed
                page.evaluate("s => window.__live.scopeTo(s)",
                              {"session": "conversation-a", "design": A, "scope": "conversation"})
                s = _seen(page, "S.listing.only && S.tabs.length === 1")
                assert s["scope"]["mode"] == "design" and s["scope"]["design"] == A, s
                assert s["listing"]["host"] == "design" and s["listing"]["chosen"] is None, s
                assert s["tabs"] == ["Alpha"] and s["control"]["value"] == "design" and s["flag"] == "1", s
                # the viewer's own choice stays while the host repeats its message, and goes with a new conversation
                page.click("#convonly")
                _seen(page, "!S.listing.only && S.tabs.length === 2")
                page.evaluate("s => window.__live.scopeTo(s)",
                              {"session": "conversation-a", "design": A, "scope": "conversation"})
                page.wait_for_timeout(400)
                assert page.evaluate(_PAGE_JS)["listing"]["only"] is False
                page.evaluate("s => window.__live.scopeTo(s)",
                              {"session": "conversation-b", "design": A, "scope": "conversation"})
                s = _seen(page, "S.listing.only && S.tabs.length === 1 && S.tabs[0] === 'Beta'")
                assert s["events"][-1] == {"on": True, "conversation": "conversation-b", "lineage": []}, s

                # a conversation that ran nothing for the requirement: the card says what the filter hides
                page.evaluate("s => window.__live.scopeTo(s)",
                              {"session": "conversation-c", "design": A, "scope": "conversation"})
                s = _seen(page, "S.listing.only && S.tabs.length === 0 && S.card")
                assert s["card"] == "This conversation has not run anything for this requirement yet", s
                assert s["scope"]["state"] == "own", s
                page.click("#convonly")
                s = _seen(page, "!S.listing.only && S.tabs.length === 2 && !S.card")
                assert s["tabs"] == ["Alpha", "Beta"], s

                # the host's "conversation" scope without a requirement: the conversation's own runs, as before
                page.evaluate("s => window.__live.scopeTo(s)",
                              {"session": "conversation-a", "design": None, "scope": "conversation"})
                s = _seen(page, "S.scope.mode === 'conversation' && S.tabs.length === 3")
                assert s["tabs"] == ["Alpha", "Gamma", "Legacy"] and s["scope"]["design"] is None, s
                assert s["control"]["names"] == ["Current requirement", "Whole workspace"], s
                assert s["control"]["values"] == ["conversation", "workspace"], s
                assert s["only"]["pressed"] == "true" and s["only"]["disabled"] == "true" and s["flag"] == "1", s
                assert "no requirement yet" in s["only"]["title"], s
                assert errors == [], errors

                # no conversation known: the filter cannot be set, and says why; the tree's control is put back
                page.reload(wait_until="domcontentloaded")
                page.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
                vb._wait_atts(page, "Object.keys(A).length === 4")
                page.evaluate(_RECORD_JS)
                page.evaluate("s => window.__live.scopeTo(s)", {"design": A})
                s = _seen(page, "S.scope.mode === 'design' && S.tabs.length === 2")
                assert s["scope"]["session"] is None and s["only"]["disabled"] == "true", s
                assert s["only"]["pressed"] == "false" and s["flag"] == "", s
                assert s["only"]["title"] == "No conversation is open here, so there is nothing to narrow the list to", s
                page.click("#convonly", force=True)   # (a press on it changes nothing)
                page.wait_for_timeout(200)
                assert page.evaluate(_PAGE_JS)["events"] == []
                page.evaluate("() => document.dispatchEvent(new CustomEvent('oso:conversation-only', "
                              "{detail: {on: true, conversation: null}}))")
                page.wait_for_timeout(300)
                s = page.evaluate(_PAGE_JS)
                assert s["listing"]["only"] is False and s["tabs"] == ["Alpha", "Beta"] and s["flag"] == "", s
                assert {"on": False, "conversation": None, "lineage": []} in s["events"], s   # the page's answer
                # in Chinese
                page.evaluate("() => window.OSOPrefs.locale.set('zh-CN')")
                s = _seen(page, "S.only.text === '只看本对话'")
                assert s["control"]["names"] == ["当前需求", "整个工作区"], s
                assert s["only"]["title"] == "这里没有打开的对话，无法只看某个对话", s
                assert errors == [], errors
            finally:
                browser.close()


#: the tabs and seats a viewer can see, with what each tab says, and the groups behind them
_GROUPS_JS = """() => { const L = window.__live, all = s => Array.from(document.querySelectorAll(s));
  const seen = e => !e.hidden && getComputedStyle(e).display !== 'none';
  return {groups: L.groups(),
    tabs: all('#tabs-track .tabw').filter(seen).map(w => { const t = w.querySelector('.tab');
      return {label: t.querySelector('.label').textContent, files: t.querySelector('.files').textContent,
              org: t.querySelector('.org').textContent, act: t.querySelector('.act').textContent,
              solution: t.getAttribute('data-solution'), status: ['chosen', 'abandoned'].filter(c => w.classList.contains(c)),
              toggle: w.querySelector('.vt-toggle').getAttribute('aria-label'), on: t.classList.contains('on'),
              accent: w.style.getPropertyValue('--accent')}; }),
    seats: all('#seats .seat').filter(seen).map(s => s.querySelector('.seat-name').textContent),
    seatRows: Object.fromEntries(L.panels.debug().seats.map(s => [s[3], s[1].slice().sort()])),
    rowTags: all('#seats .seat').filter(seen).map(s => Array.from(s.querySelectorAll('.run .rp')).map(r => r.textContent)),
    idle: (document.querySelector('#seats .seat-idle') || {}).textContent || '',
    idleSeen: !!document.querySelector('#seats .seat-idle') && seen(document.querySelector('#seats .seat-idle')),
    lanes: L.panels.ctx.seats().length, lanesHidden: L.panels.traceHidden || 0,
    strip: document.getElementById('tabs').getAttribute('aria-label'),
    files: all('#vtree .vt-file').map(b => [b.getAttribute('data-case'), b.querySelector('.vf-name').textContent,
                                           b.getAttribute('aria-pressed')]),
    vtree: document.getElementById('vtree').hidden ? null : L.vtree.caseKey, show: L.show.caseKey}; }"""


def _grouped(page, want: str, timeout: float = 20000) -> dict:
    page.wait_for_function("() => { const S = (" + _GROUPS_JS + ")(); try { return !!(" + want + "); } "
                           "catch (e) { return false; } }", timeout=timeout)
    return page.evaluate(_GROUPS_JS)


def test_tabs_seats_and_lanes_are_per_solution_and_per_file_where_a_case_names_none(tmp_path):
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    ws, channel = _workspace(tmp_path)
    named = {"a1": "asphere", "a2": "asphere"}
    named.update({f"s{i}": f"try-{i}" for i in range(1, 10)})
    tree = {A: {"requirement": TREE[A]["requirement"],
                "solutions": [_solution("asphere", "chosen", 58, 3, title="Custom asphere"),
                              _solution("galilean", "abandoned", 31, 2, reason="length floor reached")]}}

    def before(page) -> None:
        _hub_names_solutions(page, named)
        _tree_names_requirements(page, tree)

    with _runs() as runs:
        runs.append(_Run(channel, "a1", ws, title="Asphere, first cut", session="conversation-a", design=A, agent="agent-a"))
        runs.append(_Run(channel, "a2", ws, title="Asphere, thinner", session="conversation-a", design=A, agent="agent-b",
                         power_w=0.002))
        runs.append(_Run(channel, "g1", ws, title="Galilean pair", session="conversation-b", design=A, variant="galilean",
                         power_w=0.003))
        runs.append(_Run(channel, "k1", ws, title="Keplerian draft", session="conversation-b", design=A, power_w=0.004))
        runs.append(_Run(channel, "old", ws, title="Old relay", power_w=0.005))
        with vb._live_server(channel, tree=ws) as server, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page, errors = _open(browser, server.url, before=before)
                vb._wait_atts(page, "Object.keys(A).length === 5")
                # a solution's tab: its title from the requirement's tree, its files inside it; a variant's tab under
                # the variant's name; a case that names neither under its own title, as before
                g = _grouped(page, "S.tabs.length === 4 && S.tabs[0].label === 'Custom asphere' && S.seats.length === 4")
                assert [t["label"] for t in g["tabs"]] == ["Custom asphere", "galilean", "Keplerian draft", "Old relay"], g
                assert g["seats"] == ["Custom asphere", "galilean", "Keplerian draft", "Old relay"], g
                keys = [f"~s~{A}~asphere", f"~s~{A}~galilean", "k1", "old"]
                assert [(x["key"], x["solution"], x["cases"]) for x in g["groups"]] == [
                    (keys[0], "asphere", ["a1", "a2"]), (keys[1], "galilean", ["g1"]), ("k1", None, ["k1"]),
                    ("old", None, ["old"])], g["groups"]
                asphere, galilean, kepler, old = g["tabs"]
                assert asphere["files"] == "2 files" and asphere["solution"] == "asphere", asphere
                assert asphere["act"] == "2 runs in progress" and asphere["org"] == "Chosen", asphere
                assert asphere["status"] == ["chosen"] and galilean["status"] == ["abandoned"], g["tabs"]
                assert asphere["toggle"] == "Files and version history of Custom asphere", asphere
                assert galilean["files"] == "" and galilean["solution"] == "galilean", galilean
                assert galilean["org"] == "Abandoned" and galilean["act"].startswith("Galilean pair · "), galilean
                assert galilean["toggle"] == "Version history of Galilean pair", galilean
                for tab, title in ((kepler, "Keplerian draft"), (old, "Old relay")):
                    assert (tab["files"], tab["solution"], tab["org"], tab["status"]) == ("", None, "", []), tab
                    assert tab["toggle"] == f"Version history of {title}" and not tab["act"].startswith(title), tab
                assert len({t["accent"] for t in g["tabs"]}) == 4, g["tabs"]
                assert g["strip"] == "Solutions", g
                # one seat and one lane per group: the solution's seat holds the runs of both its files, each named
                assert g["seatRows"] == {keys[0]: ["a1/1", "a2/1"], keys[1]: ["g1/1"], "k1": ["k1/1"], "old": ["old/1"]}, g
                assert g["rowTags"][0] == ["Asphere, first cut · v1 · a1", "Asphere, thinner · v1 · a1"], g
                assert g["rowTags"][2] == ["v1 · a1"] and g["lanes"] == 4 and g["lanesHidden"] == 0, g
                page.screenshot(path=str(_shots(tmp_path) / "solution-tabs-page-of-its-own.png"))

                # the solution's files, under its tab: another file goes on the stage and shows its versions
                page.locator("#tabs-track .tabw").filter(has_text="Custom asphere").locator(".vt-toggle").click()
                g = _grouped(page, "S.vtree !== null && S.files.length === 2")
                assert [(f[0], f[1]) for f in g["files"]] == [("a1", "Asphere, first cut"), ("a2", "Asphere, thinner")], g
                shown = g["vtree"]
                other = "a1" if shown == "a2" else "a2"
                assert [f[2] for f in g["files"]] == ["true" if f[0] == shown else "false" for f in g["files"]], g
                page.click(f"#vtree .vt-file[data-case='{other}']")
                g = _grouped(page, f"S.vtree === '{other}' && S.show === '{other}' && S.tabs[0].on")
                assert [f[2] for f in g["files"]] == ["true" if f[0] == other else "false" for f in g["files"]], g
                page.keyboard.press("Escape")
                page.evaluate("() => window.__live.auto()")

                # in the requirement's scope with the filter: a solution is listed with the files this conversation ran
                page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-b", "design": A,
                                                                "scope": "conversation"})
                g = _grouped(page, "S.tabs.length === 2 && S.seats.length === 2")   # the seats follow a frame later
                assert [t["label"] for t in g["tabs"]] == ["galilean", "Keplerian draft"] and g["seats"] == [
                    "galilean", "Keplerian draft"], g
                page.evaluate("() => window.__live.chooseScope('workspace')")   # (cards: nothing listed under them)
                assert _grouped(page, "S.tabs.length === 0")["seats"] == []
                assert errors == [], errors
                page.close()

                # many solutions: the seats column and the lanes still show the most active eight at most
                for i in range(1, 10):
                    runs.append(_Run(channel, f"s{i}", ws, title=f"Trial {i}", session="conversation-a", design=A,
                                     power_w=0.01 + i * 0.001))
                page, errors = _open(browser, server.url, before=before)
                vb._wait_atts(page, "Object.keys(A).length === 14")
                g = _grouped(page, "S.groups.length === 13 && S.tabs.length === 13 && S.idleSeen")
                assert 3 <= len(g["seats"]) <= 8 and g["idle"] == f"+{13 - len(g['seats'])} idle", g
                assert "Custom asphere" in [t["label"] for t in g["tabs"]] and g["lanes"] == 13, g
                # the activity panel hides lanes as it draws them: wait until it has hidden the ones beyond the most
                # active eight, then until the count stays put (it was read mid-draw: 2 to 4)
                page.wait_for_function("() => window.__live.panels.traceHidden >= 13 - 8", timeout=20000)
                hidden = page.evaluate("() => window.__live.panels.traceHidden")
                for _ in range(20):
                    page.wait_for_timeout(500)
                    now = page.evaluate("() => window.__live.panels.traceHidden")
                    if now == hidden:
                        break
                    hidden = now
                assert 13 - 8 <= hidden <= 13 - 4, hidden
                page.click("#seats .seat-idle")   # unfolded: every solution's seat
                g = _grouped(page, "S.seats.length === 13")
                assert g["idle"] == "fold idle", g
                assert errors == [], errors
            finally:
                browser.close()


def test_a_hub_that_names_no_solution_keeps_one_tab_and_one_seat_per_design_case(tmp_path):
    """Records as an earlier hub publishes them (no ``solution``, no ``variant``), of one requirement and of none: the
    page as before, one tab, one seat and one lane per design case under the case's own title."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    ws, channel = _workspace(tmp_path)
    titles = ["Asphere, first cut", "Asphere, thinner", "Galilean pair", "Old relay"]
    with _runs() as runs:
        for i, (case, title) in enumerate(zip(("a1", "a2", "g1", "old"), titles)):
            runs.append(_Run(channel, case, ws, title=title, session="conversation-a", design=None if case == "old" else A,
                             power_w=0.001 * (i + 1)))
        with vb._live_server(channel, tree=ws) as server, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page, errors = _open(browser, server.url)
                vb._wait_atts(page, "Object.keys(A).length === 4")
                g = _grouped(page, "S.tabs.length === 4 && S.seats.length === 4")
                assert [t["label"] for t in g["tabs"]] == titles and g["seats"] == titles, g
                assert [(x["key"], x["solution"], x["cases"]) for x in g["groups"]] == [
                    (k, None, [k]) for k in ("a1", "a2", "g1", "old")], g["groups"]
                assert all(t["files"] == "" and t["solution"] is None and t["org"] == "" for t in g["tabs"]), g["tabs"]
                assert [t["toggle"] for t in g["tabs"]] == [f"Version history of {t}" for t in titles], g["tabs"]
                assert g["seatRows"] == {k: [f"{k}/1"] for k in ("a1", "a2", "g1", "old")}, g
                assert g["rowTags"] == [["v1 · a1"]] * 4 and g["strip"] == "Design cases" and g["lanes"] == 4, g
                assert len({t["accent"] for t in g["tabs"]}) == 4, g["tabs"]
                # scoped to the requirement: its three cases, each its own tab
                page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-a", "design": A})
                g = _grouped(page, "S.tabs.length === 3 && S.seats.length === 3")
                assert [t["label"] for t in g["tabs"]] == titles[:3], g
                assert errors == [], errors
            finally:
                browser.close()


def test_whole_workspace_shows_one_card_per_requirement_and_a_card_opens_it(tmp_path):
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    ws, channel = _workspace(tmp_path)

    def before(page) -> None:
        _hub_names_solutions(page, {"alpha": "asphere"})
        _tree_names_requirements(page, TREE)

    with _runs() as runs:
        runs.append(_Run(channel, "alpha", ws, title="Alpha", session="conversation-a", design=A))
        runs.append(_Run(channel, "beta", ws, title="Beta", session="conversation-b", design=B, power_w=0.002))
        runs.append(_Run(channel, "legacy", ws, title="Legacy", power_w=0.003))
        with vb._live_server(channel, tree=ws) as server, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page, errors = _open(browser, server.url, before=before)
                vb._wait_atts(page, "Object.keys(A).length === 3")
                page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-a", "design": A,
                                                                "scope": "workspace"})
                s = _seen(page, "S.cards && S.cards.length === 3 && S.cards[0].solutions.length === 3")
                assert s["scope"]["state"] == "workspace" and s["listing"]["overview"] is True, s
                assert s["tabs"] == [] and s["seats"] == [] and s["crumb"] is None, s   # cards in place of every tab
                assert s["control"]["value"] == "workspace", s
                first, second, history = s["cards"]
                assert (first["id"], first["name"], first["chip"]) == (A, "780 nm 2x beam expander", "Current requirement")
                assert first["statement"] == STATEMENT_A and first["running"] == "1 run in progress", first
                # its solutions: the chosen one first, then the one in progress, the abandoned one last
                assert first["solutions"] == ["Custom asphere | Chosen | 3 milestones · 58 nodes | 1 run in progress",
                                              "b2 | In progress | 2 milestones · 44 nodes",
                                              "s1 | Abandoned | 2 milestones · 31 nodes"], first
                assert first["facts"].startswith("3 solutions · 7 milestones · 133 nodes · Last activity "), first
                assert (second["id"], second["name"], second["chip"]) == (B, "Relay 50 mm", ""), second
                assert second["solutions"] == [] and second["more"] == ["No solution yet"], second
                assert second["running"] == "1 run in progress", second
                assert (history["id"], history["name"]) == ("~", "History"), history
                assert history["solutions"] == ["main | In progress | 3 milestones · 3 nodes"], history
                # the statement is cut to two lines (whole in its title)
                clamp = page.evaluate("""() => { const p = document.querySelector('#reqs .rq-card .rq-st');
                  const cs = getComputedStyle(p); return {lines: p.getBoundingClientRect().height / parseFloat(cs.lineHeight),
                    cut: p.scrollHeight > p.clientHeight + 1, title: p.title}; }""")
                assert clamp["lines"] <= 2.05 and clamp["title"] == STATEMENT_A, clamp
                page.screenshot(path=str(_shots(tmp_path) / "requirement-cards-page-of-its-own.png"))

                # a card opens its requirement: that requirement's own view, with the way back before its tabs
                page.click(f"#reqs .rq-card[data-id='{B}']")
                s = _seen(page, "S.scope.mode === 'design' && S.tabs.length === 1 && S.seats.length === 1 && S.crumb")
                assert s["scope"]["design"] == B and s["listing"]["browsing"] == B and s["cards"] is None, s
                assert s["tabs"] == ["Beta"] and s["seats"] == ["Beta"], s
                assert s["crumb"] == ["← All requirements", "Relay 50 mm"] and s["control"]["value"] == "workspace", s
                # the host repeating its message leaves the viewer there
                page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-a", "design": A,
                                                                "scope": "workspace"})
                page.wait_for_timeout(400)
                assert page.evaluate(_PAGE_JS)["listing"]["browsing"] == B
                page.click("#reqback")
                s = _seen(page, "S.cards && S.cards.length === 3 && !S.crumb")
                assert s["scope"]["mode"] == "workspace" and s["tabs"] == [], s

                # the history, opened with the keyboard: the runs that name no requirement
                page.focus("#reqs .rq-card[data-id='~']")
                page.keyboard.press("Enter")
                s = _seen(page, "S.listing.browsing === '~' && S.tabs.length === 1")
                assert s["tabs"] == ["Legacy"] and s["scope"]["design"] is None and s["scope"]["mode"] == "design", s
                assert s["crumb"] == ["← All requirements", "History"], s
                assert page.evaluate("() => window.OSOpticsTree.state().scope") is None   # the workspace's own tree
                page.click("#reqback")
                _seen(page, "S.cards && S.cards.length === 3")

                # the conversation's own requirement, opened from its card: the "Current requirement" scope
                page.click(f"#reqs .rq-card[data-id='{A}']")
                s = _seen(page, "S.scope.mode === 'design' && S.scope.design === '" + A + "' && S.tabs.length === 1")
                assert s["listing"]["browsing"] is None and s["crumb"] is None and s["control"]["value"] == "design", s
                assert s["tabs"] == ["Custom asphere"], s   # (alpha's solution, under its title)

                # a bundled example holds the stage: the cards step aside, and are back when the viewer returns
                page.select_option("#scopesel", "workspace")
                _seen(page, "S.cards && S.cards.length === 3")
                assert page.evaluate("() => getComputedStyle(document.getElementById('stage')).visibility") == "hidden"
                assert page.evaluate("() => window.__live.example.show(null)") is True
                page.wait_for_function("() => window.__live.example.state().onStage", timeout=60000)
                assert page.evaluate("""() => [getComputedStyle(document.getElementById('reqs')).display,
                  getComputedStyle(document.getElementById('stage')).visibility]""") == ["none", "visible"]
                page.evaluate("() => window.__live.example.back()")
                page.wait_for_function("() => window.__live.example.state().state === 'off'", timeout=10000)
                _seen(page, "S.cards && S.cards.length === 3")
                page.evaluate("() => window.__live.chooseScope('design')")
                _seen(page, "S.scope.mode === 'design' && S.tabs.length === 1")

                # "This conversation only" narrows the cards to the requirements the conversation worked on
                page.select_option("#scopesel", "workspace")
                _seen(page, "S.cards && S.cards.length === 3")
                page.click("#convonly")
                s = _seen(page, "S.cards && S.cards.length === 1")
                assert [c["id"] for c in s["cards"]] == [A] and s["flag"] == "1", s
                page.click("#convonly")
                _seen(page, "S.cards && S.cards.length === 3")

                # in Chinese
                page.evaluate("() => window.OSOPrefs.locale.set('zh-CN')")
                s = _seen(page, "S.cards && S.cards[2].name === '历史记录'")
                assert s["cards"][0]["chip"] == "当前需求" and s["cards"][0]["running"] == "1 次运行进行中", s
                assert s["cards"][0]["solutions"] == ["Custom asphere | 已选定 | 3 个里程碑 · 58 个节点 | 1 次运行进行中",
                                                      "b2 | 进行中 | 2 个里程碑 · 44 个节点",
                                                      "s1 | 已放弃 | 2 个里程碑 · 31 个节点"], s["cards"][0]
                assert s["cards"][1]["more"] == ["还没有方案"], s["cards"][1]
                assert errors == [], errors
                page.close()

                # a tree document without the new members (an earlier Viewer), a hub that names no solution: still a
                # card per requirement, from the workspace's list and the channel's runs
                page, errors = _open(browser, server.url)
                vb._wait_atts(page, "Object.keys(A).length === 3")
                page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-a", "design": A,
                                                                "scope": "workspace"})
                s = _seen(page, "S.cards && S.cards.length === 3")
                first, second, history = s["cards"]
                assert (first["id"], first["name"], first["chip"]) == (A, "780 nm 2x beam expander", "Current requirement")
                assert first["statement"] == STATEMENT_A[:300] and first["running"] == "1 run in progress", first
                assert first["solutions"] == [] and first["more"] == ["No solution yet"], first
                assert first["facts"].startswith("1 run · Last activity "), first
                assert (second["id"], second["name"]) == (B, "Relay 50 mm"), second
                assert (history["id"], history["name"], history["solutions"]) == ("~", "History", []), history
                assert history["facts"].startswith("1 run · Last activity "), history
                page.click(f"#reqs .rq-card[data-id='{B}']")
                s = _seen(page, "S.listing.browsing === '" + B + "' && S.tabs.length === 1")
                assert s["tabs"] == ["Beta"] and s["crumb"] == ["← All requirements", "Relay 50 mm"], s
                assert errors == [], errors
            finally:
                browser.close()


# ------------------------------------------------------------------------------------------------ in the workbench
#: the workbench's frame: nothing wider than it, the scope's controls and every card inside it
_FIT_JS = """() => { const W = window.innerWidth, all = s => Array.from(document.querySelectorAll(s));
  const seen = e => !e.hidden && getComputedStyle(e).display !== 'none' && getComputedStyle(e).visibility !== 'hidden';
  const box = e => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.right), Math.round(r.top), Math.round(r.bottom)]; };
  const parts = {};
  ['scopesel', 'convonly', 'reqback', 'reqname', 'treebtn', 'auto'].forEach(id => { const e = document.getElementById(id);
    if (e && seen(e) && e.getBoundingClientRect().width) parts[id] = box(e); });
  return {width: W, layout: document.documentElement.getAttribute('data-os-optics-layout'),
    theme: document.documentElement.getAttribute('data-os-optics-theme'), lang: document.documentElement.lang,
    scroll: document.documentElement.scrollWidth, parts: parts,
    tabs: all('#tabs-track .tabw').filter(seen).map(w => ({label: w.querySelector('.label').textContent, box: box(w),
      cut: w.querySelector('.label').scrollWidth > w.querySelector('.label').clientWidth + 1})),
    cards: all('#reqs .rq-card').filter(seen).map(c => ({box: box(c),
      cut: c.querySelector('.rq-name').scrollWidth > c.querySelector('.rq-name').clientWidth + 1})),
    reqs: seen(document.getElementById('reqs')) ? box(document.getElementById('reqs')) : null}; }"""


def _assert_fits(fit: dict, where: str) -> None:
    assert fit["scroll"] <= fit["width"], (where, fit["scroll"], fit["width"])
    for name, b in fit["parts"].items():
        assert 0 <= b[0] and b[1] <= fit["width"], (where, name, b, fit["width"])
    for item in (*fit["tabs"], *fit["cards"]):
        assert 0 <= item["box"][0] and item["box"][1] <= fit["width"], (where, item, fit["width"])


#: ((width, height), (theme, language) pairs): the ordinary run has the longer English labels in the narrow pane and
#: Chinese in the wide frame, each frame, theme and language once
_SCOPE_GRID = vb._sweep(
    (((420, 820), (("dark", "en"),)), ((1280, 820), (("light", "zh-CN"),))),
    tuple((size, (("dark", "en"), ("light", "zh-CN"))) for size in ((420, 820), (1280, 820))))


def test_scope_control_solution_tabs_and_cards_in_the_workbench_pane_and_wide(tmp_path, monkeypatch):
    """Embedded after the host's proof (the workspace layout), in the workbench's narrow right-hand pane (420 px) and
    wide, in Dark (English) and Light (Chinese) (``_SCOPE_GRID``): the scope control and the filter, the solutions'
    tabs, the cards and the way back from an opened requirement all stay inside the frame, uncut. Screenshots of each
    are kept."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.viewer import embed, endpoint

    shots = _shots(tmp_path)
    ws, channel = _workspace(tmp_path)
    named = {"a1": "asphere", "a2": "asphere", "b2": "b2"}
    instance_id, secret = endpoint.new_identity()
    config = embed.EmbedConfig(instance_id=instance_id, workspace=str(ws), secret=secret,
                               parent_origins=vb._LOOPBACK_PARENTS)
    with _runs() as runs, contextlib.ExitStack() as stack:
        # one verified result (the Engine for real) so a bench and a result are on the page; the rest are in progress
        _bound_run(monkeypatch, ws, "a1", design=A, title="Asphere, first cut", session="conversation-a",
                   agent="optics-1")
        runs.append(_Run(channel, "a2", ws, title="Asphere, thinner", session="conversation-a", design=A,
                         agent="optics-2", power_w=0.002))
        runs.append(_Run(channel, "b2", ws, title="Cemented doublet", session="conversation-b", design=A,
                         agent="optics-3", power_w=0.003))
        runs.append(_Run(channel, "g1", ws, title="Galilean pair", session="conversation-b", design=A,
                         variant="galilean", power_w=0.004))
        runs.append(_Run(channel, "beta", ws, title="Relay, first layout", session="conversation-c", design=B,
                         power_w=0.005))
        runs.append(_Run(channel, "legacy", ws, title="Legacy relay", power_w=0.006))
        tree = dict(TREE)
        tree[A] = {"requirement": TREE[A]["requirement"], "solutions": [
            *TREE[A]["solutions"], _solution("galilean", "active", 12, 1, title="Galilean, catalog lenses")]}
        with vb.ViewerSession(vb.resolve_target(ws / "a1" / "project.json"), poll_interval=0.2) as session:
            session.load_initial()
            session.start()
            with vb.LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0,
                                      live_channel=channel, tree=ws, embed=config) as server, \
                    sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    for (width, height), pairs in _SCOPE_GRID:
                        port = stack.enter_context(vb._workbench_pages(
                            server.url, lambda port: f"http://localhost:{port}/sibling.html", frame=(width, height)))
                        for theme, locale in pairs:
                            where = f"{width}-{theme}"
                            page = browser.new_page(viewport={"width": width + 40, "height": height + 60},
                                                    locale="en-US", color_scheme=theme)
                            errors: list[str] = []
                            page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
                            _hub_names_solutions(page, named)
                            _tree_names_requirements(page, tree)
                            page.goto(f"http://127.0.0.1:{port}/parent.html", wait_until="load")
                            page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
                            frame = vb._viewer_frame(page, server.url.rstrip("/"))
                            assert frame is not None
                            frame.wait_for_function(vb._LIVE_READY_JS, timeout=30000)
                            frame.wait_for_function("() => window.__osOpticsEmbed && window.__osOpticsEmbed.instanceId()",
                                                    timeout=10000)
                            page.evaluate("m => window.toViewer(m)", vb._challenge(vb._nonce(), instance_id))
                            page.wait_for_function("() => window.__msgs.some(m => m.fromViewer "
                                                   "&& m.data.type === 'os-optics.ready')", timeout=10000)
                            for msg in ({"type": "os-optics.theme", "theme": theme},
                                        {"type": "os-optics.locale", "locale": locale}):
                                page.evaluate("m => window.toViewer(m)", {"v": 1, **msg})
                            frame.wait_for_function(
                                "([t, l]) => document.documentElement.getAttribute('data-os-optics-theme') === t "
                                "&& document.documentElement.lang === l", arg=[theme, locale], timeout=5000)
                            vb._wait_atts(frame, "Object.keys(A).length === 6 && L.isCurrent(A['a1/1'])")
                            select = {"type": "os-optics.select", "v": 1, "session": "conversation-a"}
                            viewer = page.locator("#viewer")

                            # the current requirement: the scope control, the filter, a tab per solution
                            page.evaluate("m => window.toViewer(m)", {**select, "design": A})
                            s = _seen(frame, "S.scope.mode === 'design' && S.tabs.length === 3 && S.control && S.only")
                            title = "Custom asphere"
                            assert s["tabs"] == [title, "b2", "Galilean, catalog lenses"], (where, s)
                            frame.wait_for_function("() => window.__live.show.model", timeout=30000)
                            frame.wait_for_timeout(700)
                            fit = frame.evaluate(_FIT_JS)
                            assert fit["layout"] == "workspace" and (fit["theme"], fit["lang"]) == (theme, locale), fit
                            assert {"scopesel", "convonly"} <= set(fit["parts"]), (where, fit)
                            _assert_fits(fit, where + " requirement")
                            assert not any(t["cut"] for t in fit["tabs"]), (where, fit["tabs"])
                            viewer.screenshot(path=str(shots / f"scope-and-solution-tabs-{where}.png"))
                            # the filter on
                            frame.click("#convonly")
                            _seen(frame, "S.listing.only && S.tabs.length === 1")
                            frame.wait_for_timeout(300)
                            _assert_fits(frame.evaluate(_FIT_JS), where + " filter")
                            viewer.screenshot(path=str(shots / f"this-conversation-only-{where}.png"))
                            frame.click("#convonly")
                            _seen(frame, "!S.listing.only && S.tabs.length === 3")
                            # a solution's files under its tab
                            frame.locator("#tabs-track .tabw").filter(has_text=title).locator(".vt-toggle").click()
                            frame.wait_for_function("() => document.querySelectorAll('#vtree .vt-file').length === 2",
                                                    timeout=10000)
                            pop = frame.evaluate("() => { const r = document.getElementById('vtree').getBoundingClientRect(); "
                                                 "return [r.left, r.right, window.innerWidth]; }")
                            assert 0 <= pop[0] and pop[1] <= pop[2], (where, pop)
                            viewer.screenshot(path=str(shots / f"solution-files-{where}.png"))
                            frame.press("#vtree", "Escape")
                            # the host's "conversation" scope for a conversation with a requirement, over the bridge:
                            # that requirement with the filter on
                            page.evaluate("m => window.toViewer(m)", {**select, "design": A, "scope": "conversation"})
                            s = _seen(frame, "S.listing.only && S.tabs.length === 1")
                            assert s["scope"]["mode"] == "design" and s["scope"]["design"] == A, (where, s)
                            assert s["only"]["pressed"] == "true" and s["flag"] == "1", (where, s)

                            # the whole workspace: the cards
                            page.evaluate("m => window.toViewer(m)", {**select, "design": A, "scope": "workspace"})
                            s = _seen(frame, "S.cards && S.cards.length === 3 && S.cards[0].solutions.length === 4")
                            assert s["tabs"] == [] and s["seats"] == [], (where, s)
                            frame.wait_for_timeout(500)
                            fit = frame.evaluate(_FIT_JS)
                            _assert_fits(fit, where + " cards")
                            assert len(fit["cards"]) == 3 and not any(c["cut"] for c in fit["cards"]), (where, fit)
                            # cards side by side where the frame is wide, one a row in the narrow pane
                            tops = {c["box"][2] for c in fit["cards"]}
                            assert (len(tops) == 3) if width < 700 else (len(tops) < 3), (where, fit["cards"])
                            viewer.screenshot(path=str(shots / f"requirement-cards-{where}.png"))

                            # a card opened: the way back and the requirement's name before its tabs
                            frame.click(f"#reqs .rq-card[data-id='{B}']")
                            s = _seen(frame, "S.listing.browsing === '" + B + "' && S.crumb && S.tabs.length === 1")
                            frame.wait_for_timeout(500)
                            fit = frame.evaluate(_FIT_JS)
                            assert {"reqback", "reqname", "scopesel"} <= set(fit["parts"]), (where, fit)
                            _assert_fits(fit, where + " opened")
                            viewer.screenshot(path=str(shots / f"requirement-opened-{where}.png"))
                            # the host is told the workspace scope while the viewer visits a requirement
                            page.wait_for_function(
                                "() => { const s = window.__msgs.filter(m => m.fromViewer && m.data.type === "
                                "'os-optics.selection'); return s.length && s[s.length - 1].data.scope === 'workspace'; }",
                                timeout=10000)
                            frame.click("#reqback")
                            _seen(frame, "S.cards && S.cards.length === 3 && !S.crumb")
                            assert errors == [], (where, errors)
                            page.close()
                finally:
                    browser.close()
    assert {p.name for p in shots.glob("*.png")} >= {
        f"{name}-{w}-{t}.png" for name in ("scope-and-solution-tabs", "this-conversation-only", "solution-files",
                                            "requirement-cards", "requirement-opened")
        for (w, _h), pairs in _SCOPE_GRID for t, _locale in pairs}


#: the tabs' small lines as drawn against their marks, and the line of the folded seats against the seats (CSS px)
_NARROW_JS = """() => {
  const box = e => { const b = e.getBoundingClientRect(); return {x0: b.left, y0: b.top, x1: b.right, y1: b.bottom}; };
  const at = e => e && e.getClientRects().length ? box(e) : null;
  const all = (s, n) => [...(n || document).querySelectorAll(s)].filter(e => at(e) && e.textContent.trim());
  const drawn = e => { const w = box(e); for (let n = e; !n.classList.contains('tab'); n = n.parentElement)
    if (getComputedStyle(n).overflowX !== 'visible') w.x1 = Math.min(w.x1, box(n).x1); return w; };
  return {strip: at(document.querySelector('.tabs')), banner: at(document.getElementById('scope-bar')),
    idle: at(document.querySelector('.seat-idle')), seats: all('#seats .seat').map(e => [e.textContent, box(e)]),
    tabs: all('.tab').map(t => ({box: box(t), name: t.querySelector('.label').textContent,
      whole: t.querySelector('.label').scrollHeight <= t.querySelector('.label').clientHeight + 1, mark: at(t.querySelector('.st')),
      words: all('.sub > *, .label', t).map(e => [e.className, e.textContent, drawn(e)])}))};
}"""


def test_solution_tabs_and_folded_seats_stay_apart_in_the_narrow_presentation(tmp_path):
    """The presentation in the workbench's 298 px pane, in English and Chinese: a tab's small line (its tags, its files,
    its agent, what it does) ends before the tab's mark and is not pushed out of the bar by a name of the most
    characters a name may have, also in the short strip beside an opened requirement's name; and the line that stands
    for the folded seats lies on none of the seats, also under the reference banner."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from tests import test_live_workspace_browser as wb

    ws, channel = _workspace(tmp_path)

    def look(s, where: str) -> dict:
        s.frame.wait_for_timeout(400)
        s.shot(f"narrow-{where}")
        got = s.frame.evaluate(_NARROW_JS)
        assert got["tabs"] and got["seats"], (where, got)
        for t in got["tabs"]:
            assert t["whole"] or len(t["name"]) == NAME_MAX, (where, "a usual name takes two lines at most", t)
            for name, text, w in t["words"]:
                assert w["x1"] <= t["box"]["x1"] + 1, (where, name, text, w, t)
                assert w["y0"] >= got["strip"]["y0"] and w["y1"] <= got["strip"]["y1"], (where, "cut", name, text, w)
                assert not t["mark"] or wb._overlap(w, t["mark"]) <= 1, (where, name, text, w, t["mark"])
        return got

    with _runs() as runs:
        for i, (case, session) in enumerate((("a1", "conversation-a"), ("a2", "conversation-a"), ("b2", "conversation-b"),
                                             ("g1", "conversation-b"), ("k1", "conversation-b"))):
            runs.append(_Run(channel, case, ws, title=f"Expander draft {i}", session=session, design=A, variant=case,
                             agent=f"optics-{i}", power_w=0.001 * (i + 1)))
        runs.append(_Run(channel, "beta", ws, title=("五十毫米可见光中继镜头第一版布局" * 4)[:NAME_MAX], session="conversation-c",
                         design=B, agent="optics-9", power_w=0.009))
        runs.append(_Run(channel, "beta2", ws, title="Relay, second layout", session="conversation-c", design=B,
                         agent="optics-9", power_w=0.010))
        with wb._viewer(channel, tree=ws, home=ws / "a1" / "project.json") as (server, instance_id), \
                wb._workbench(server.url) as port, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                s = wb._Session(browser, port, server, instance_id, size=wb._PANES[2], theme="dark", locale="en",
                                shots=_shots(tmp_path))
                s.send({"type": "os-optics.layout", "layout": "presentation"})
                s.frame.wait_for_function("() => window.__live.workspace.state().layout === 'presentation'", timeout=5000)
                vb._wait_atts(s.frame, "Object.keys(A).length === 7")
                for locale in ("en", "zh-CN"):
                    s.host("dark", locale)
                    s.send({"type": "os-optics.select", "session": "conversation-a", "design": A, "scope": "design"})
                    _seen(s.frame, "S.scope.mode === 'design' && S.tabs.length === 5")
                    s.frame.evaluate("() => window.__live.hold('beta')")
                    s.frame.wait_for_function("() => window.__live.scope().state === 'reference'", timeout=10000)
                    got = look(s, f"reference-{locale}")
                    assert got["banner"] and got["idle"], (locale, got)
                    for text, seat in got["seats"]:
                        assert wb._overlap(got["idle"], seat) <= 1, (locale, "over a seat", text, seat, got["idle"])
                    s.send({"type": "os-optics.select", "session": "conversation-a", "design": A, "scope": "workspace"})
                    _seen(s.frame, "S.cards && S.cards.length === 2")
                    s.frame.click(f"#reqs .rq-card[data-id='{B}']")
                    _seen(s.frame, "S.crumb && S.tabs.length === 2")
                    look(s, f"opened-{locale}")
                assert not s.errors, s.errors
                s.close()
            finally:
                browser.close()


# ------------------------------------------------------------------------------------------------ on real data
#: the requirement of the real-data check, and the host's environment of a conversation bound to it
REAL_NAME = "Relay for the 30 mm cage"
HOST_ENVS = (*DESIGN_ENVS, "DSH_SESSION_ID", "DSH_OSO_ROOT_SESSION_ID")
#: (frame, (theme, language) pairs): the ordinary run pairs them the other way round from _SCOPE_GRID, so the two tests
#: together have both frames in both
_REAL_GRID = vb._sweep(
    ((("pane-420", 1100, 900, 420, 1), (("light", "zh-CN"),)), (("full-1280", 1280, 860, 0, 1), (("dark", "en"),))),
    tuple((size, (("dark", "en"), ("light", "zh-CN")))
          for size in (("pane-420", 1100, 900, 420, 1), ("full-1280", 1280, 860, 0, 1))))


def _host(monkeypatch, ws: Path, requirement: str | None, conversation: str | None = None,
          solution: str | None = None) -> None:
    """The process environment a host's shell gives a conversation bound to ``requirement`` and its solution (the
    host sends the solution for every binding); ``requirement`` None: no host at all."""
    for name in HOST_ENVS:
        monkeypatch.delenv(name, raising=False)
    if requirement is None:
        return
    for name, value in (("DSH_OSO_DESIGN_ID", requirement), ("DSH_OSO_DESIGN_WORKSPACE", str(ws)),
                        ("DSH_OSO_DESIGN_VARIANT", solution), ("DSH_SESSION_ID", conversation),
                        ("DSH_OSO_ROOT_SESSION_ID", conversation)):
        if value:
            monkeypatch.setenv(name, value)


def _real_run(project: Path, out_dir: Path, title: str) -> dict:
    """``live run`` of ``project`` in the process's binding (the Engine for real); the node its result became."""
    out, err = io.StringIO(), io.StringIO()
    code = run_stream(project, out_dir, channel=None, case_title=title, stdout=out, stderr=err)
    assert code in (0, 1, 2, 3), err.getvalue()
    nodes = [json.loads(line)["node"] for stream in (out, err) for line in stream.getvalue().splitlines()
             if line.startswith('{"node"')]
    assert len(nodes) == 1, (out.getvalue()[-400:], err.getvalue()[-400:])
    return nodes[0]


def test_a_requirement_recorded_by_real_runs_reads_on_its_tabs_its_tree_and_its_card(tmp_path, monkeypatch):
    """Real data, nothing stubbed: a requirement registered by the Kit, its runs made by ``live run`` with the Engine
    in a host's binding (so each finished run is a node, recorded by the run itself), two milestones committed, a
    second solution started from the first one's milestone, its node marked delivered and the solution chosen, and a
    run in progress on it (its start written by the live channel's writer, as ``live run`` writes it while the Engine
    works). In the workbench at 420 px and 1280 px, Dark English and Light Chinese:
      - a tab per solution, titled by the solution; the chosen one holds its two files;
      - the tree: the requirement as the root, a row per solution with its status, where it starts and its run in
        progress, the milestones by label, the node a run recorded folded (it is no milestone) until opened;
      - "This conversation only" narrows the tabs and the tree to the conversation's solution;
      - the whole workspace: one card per requirement, the current one with its solutions and its run in progress.
    Screenshots of each (``real/``)."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit import design_scope
    from os_optics_kit import tree as design_tree
    from os_optics_kit.tree import store as st
    from tests import test_live_design_scope_browser as ds
    from tests import test_live_workspace_browser as wsb

    shots = vb._screenshot_dir(tmp_path) / "real"
    shots.mkdir(parents=True, exist_ok=True)
    ws = tmp_path / "ws"
    ws.mkdir()
    st.open_store(ws, create=True, design=None)
    _host(monkeypatch, ws, None)
    req = design_scope.create_requirement(ws, name=REAL_NAME, statement=STATEMENT_A)["id"]
    other = design_scope.create_requirement(ws, name="Fiber collimator for 1550 nm",
                                            statement="Collimate a 1550 nm fiber output to a 2 mm beam.")["id"]
    channel = ws / ".os-optics" / "live"

    # the first solution: two runs of one Project file (its first result made the baseline milestone)
    relay = vb._live_project(ws / "relay" / "project.json", 0.001)
    _host(monkeypatch, ws, req, "conversation-a", "s1")
    first = _real_run(relay, ws / "relay" / "run1", "Catalog relay")
    assert (first["label"], first["solution"], first["requirement"]) == ("s1\u00b71", "s1", req), first
    baseline = design_tree.commit(relay, message="baseline: catalog pair")
    assert baseline["node_id"] == first["node_id"], baseline   # the run's node, now a milestone
    vb._live_project(relay, 0.0015)
    second = _real_run(relay, ws / "relay" / "run2", "Catalog relay")
    assert second["label"] == "s1\u00b72", second
    # the second solution, started from the first one's milestone by another conversation
    _host(monkeypatch, ws, None)
    design_tree.solution_title("s1", "Catalog pair", workspace=ws, requirement=req)
    started = design_tree.solution_start("s2", start=first["node_id"], title="Shorter relay", workspace=ws,
                                         requirement=req)
    assert started["solution"] == "s2", started
    short = vb._live_project(ws / "short" / "project.json", 0.002)
    _host(monkeypatch, ws, req, "conversation-b", "s2")
    third = _real_run(short, ws / "short" / "run1", "Short relay")
    assert (third["label"], third["solution"]) == ("s2\u00b71", "s2"), third
    assert design_tree.commit(short, message="shorter relay, delivered")["node_id"] == third["node_id"]
    _host(monkeypatch, ws, None)
    design_tree.mark(third["node_id"], "delivery", workspace=ws, requirement=req)
    design_tree.solution_status("s2", "chosen", workspace=ws, requirement=req)
    status = design_tree.status(workspace=ws, requirement=req)
    assert [(s["name"], s["nodes"], s["milestone_count"]) for s in status["solutions"]] == [("s1", 2, 1),
                                                                                             ("s2", 1, 1)], status

    with _runs() as runs:
        runs.append(_Run(channel, "short-thin", ws, title="Short relay, thinner", session="conversation-b",
                         design=req, variant="s2", solution="s2", power_w=0.0025))
        with wsb._viewer(channel, tree=ws) as (server, instance_id), wsb._workbench(server.url) as port, \
                sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                for size, pairs in _REAL_GRID:
                    for theme, locale in pairs:
                        en = locale == "en"
                        where = f"{size[0]}-{theme}"
                        s = wsb._Session(browser, port, server, instance_id, size=size, theme=theme, locale=locale,
                                         shots=shots)
                        frame = s.frame
                        s.send({"type": "os-optics.select", "session": "conversation-a", "design": req})

                        # a tab per solution, titled by the solution; the chosen one holds its two files
                        p = _seen(frame, "S.scope.mode === 'design' && S.tabs.join('|') === 'Catalog pair|Shorter relay'",
                                  timeout=40000)
                        groups = frame.evaluate("() => window.__live.groups()")
                        assert [(g["solution"], g["design"], len(g["cases"])) for g in groups] == [
                            ("s1", req, 1), ("s2", req, 2)], (where, groups)
                        files = frame.evaluate("() => Array.from(document.querySelectorAll('#tabs-track .tabw .tab'))"
                                               ".map(t => [t.getAttribute('data-solution'), t.querySelector('.files').textContent])")
                        assert files == [["s1", ""], ["s2", "2 files" if en else "2 个文件"]], (where, files)
                        assert p["control"]["value"] == "design" and p["only"]["pressed"] == "false", (where, p)

                        # the tree: three nodes, the root, both solutions, the milestones; the run's node folded
                        frame.wait_for_function("() => window.OSOpticsTree.state().nodes === 3", timeout=30000)
                        ds._open_tree(frame)
                        live = "In progress · 1 run" if en else "进行中 · 1 次运行"
                        t = ds._panel(frame, f"S.sols.length === 2 && S.sols[1].badges.indexOf('{live}') >= 0 "
                                             "&& S.styled", timeout=30000)
                        root = t["roots"][0]
                        assert (root["name"], root["statement"]) == (REAL_NAME, STATEMENT_A), (where, root)
                        assert root["status"].startswith("2 solutions · 2 milestones · Chosen: Shorter relay" if en
                                                         else "2 个方案 · 2 个里程碑 · 已选定：Shorter relay"), root
                        one, two = t["sols"]
                        assert (one["name"], one["title"], one["status"], one["from"]) == (
                            "s1", "Catalog pair", "active", None), (where, one)
                        assert (two["name"], two["title"], two["status"]) == ("s2", "Shorter relay", "chosen"), two
                        assert two["badges"] == ["Chosen" if en else "已选定", live], (where, two)
                        assert two["from"] == ("from s1\u00b71" if en else "从 s1\u00b71 分出"), (where, two)
                        assert two["chosen"] and two["onpath"] and one["onpath"], (where, t["sols"])
                        fold = "F:1 node" if en else "F:1 个节点"
                        assert t["order"] == [f"R:{REAL_NAME}", "S:s1", "N:s1\u00b71", "S:s2", "N:s2\u00b71", fold], \
                            (where, t["order"])
                        base, done = t["rows"]
                        assert (base["id"], base["note"], base["milestone"], base["mine"]) == (
                            first["node_id"], "baseline: catalog pair", True, True), (where, base)
                        assert (done["id"], done["delivered"], done["milestone"], done["mine"]) == (
                            third["node_id"], True, True, False), (where, done)
                        assert done["conv"] == ("another conversation" if en else "其他对话"), (where, done)
                        assert t["fits"] and t["out"] == [], (where, t["out"])
                        s.shot(f"real-tabs-and-tree-{where}")
                        # the run's own node: folded, no milestone, recorded automatically
                        frame.click("#dtree .rt-fold .rt-foldbtn")
                        o = ds._panel(frame, "S.rows.length === 3")
                        auto = next(r for r in o["rows"] if r["id"] == second["node_id"])
                        assert (auto["label"], auto["milestone"], auto["note"]) == (
                            "s1\u00b72", False, "automatic record" if en else "自动记录"), (where, auto)
                        frame.click(f"#dtree [data-node='{second['node_id']}'] .vt-line")
                        d = _wait_detail(frame, second["node_id"])
                        assert (d["auto"], d["marks"]) == ("1", ""), (where, d)
                        assert d["how"] == ("Recorded automatically when a run finished" if en else "运行完成时自动记录")
                        frame.click("#dtree .rt-fold .rt-foldbtn")
                        ds._panel(frame, "S.rows.length === 2")

                        # "This conversation only": this conversation's solution, in the tabs and in the tree
                        frame.click("#convonly")
                        f = _seen(frame, "S.listing.only && S.tabs.length === 1")
                        assert f["tabs"] == ["Catalog pair"] and f["flag"] == "1", (where, f)
                        n = ds._panel(frame, "S.sols.length === 1")
                        assert n["sols"][0]["name"] == "s1" and n["rows"] and all(r["mine"] for r in n["rows"]), n
                        assert n["filter"]["pressed"] == "true", (where, n["filter"])
                        s.shot(f"real-this-conversation-only-{where}")
                        frame.click("#convonly")
                        _seen(frame, "!S.listing.only && S.tabs.length === 2")
                        ds._panel(frame, "S.sols.length === 2")

                        # the whole workspace: a card per requirement; the current one with its solutions and its run
                        s.send({"type": "os-optics.select", "session": "conversation-a", "design": req,
                                "scope": "workspace"})
                        # (oldest first: both were registered within one second here, so their order is their ids')
                        running = "1 run in progress" if en else "1 次运行进行中"
                        c = _seen(frame, f"S.cards && S.cards.length === 2 && S.cards.some(c => c.id === '{req}' "
                                         f"&& c.running === '{running}' && c.solutions.length === 2)", timeout=30000)
                        mine, theirs = sorted(c["cards"], key=lambda card: card["id"] != req)
                        assert (mine["id"], mine["name"]) == (req, REAL_NAME), (where, mine)
                        assert mine["chip"] == ("Current requirement" if en else "当前需求"), (where, mine)
                        assert mine["solutions"][0].startswith("Shorter relay | " + ("Chosen" if en else "已选定")), mine
                        assert mine["solutions"][1].startswith("Catalog pair"), (where, mine)
                        assert (theirs["id"], theirs["name"], theirs["solutions"]) == (
                            other, "Fiber collimator for 1550 nm", []), (where, theirs)
                        assert c["tabs"] == [], (where, c)
                        frame.wait_for_timeout(400)
                        _assert_fits(frame.evaluate(_FIT_JS), where + " cards")
                        s.shot(f"real-requirement-cards-{where}")
                        assert s.errors == [], (where, s.errors)
                        s.close()
            finally:
                browser.close()
    assert {p.name for p in shots.glob("real-*.png")} >= {
        f"real-{kind}-{size[0]}-{theme}.png" for kind in ("tabs-and-tree", "this-conversation-only", "requirement-cards")
        for size, pairs in _REAL_GRID for theme, _locale in pairs}


def _wait_detail(frame, node_id: str) -> dict:
    from tests import test_live_design_scope_browser as ds

    return ds._wait(frame, ds._DETAIL_JS, f"S && S.hash === '{node_id}'")


# ------------------------------------------------------------------------------------------------ outside a host
#: a statement of 114 characters, Chinese: three clamped lines of the panel hold about 80 of them
STATEMENT_ZH = ("780 纳米扩束镜：输入光束直径三毫米，扩束两倍，输出光束准直。总长不超过六十毫米，波前误差小于四分之一波长，"
                "只使用库存玻璃，优先选用目录透镜；只有目录透镜无法满足长度要求时才考虑定制非球面，外壳必须装入现有的三十毫米笼式系统。")
#: every URL the page fetches, recorded from its first script on
_FETCHES_JS = """(() => { window.__urls = []; const real = window.fetch;
  window.fetch = function (input) { window.__urls.push(typeof input === 'string' ? input : (input && input.url) || '');
    return real.apply(this, arguments); }; })();"""
_FULL_SCOPE_READS = "() => window.__urls.filter(u => u.indexOf('/api/tree/scope?') >= 0 && u.indexOf('probe=1') < 0).length"


def test_one_file_run_by_two_solutions_outside_a_host_keeps_its_tabs_and_its_nodes_open(tmp_path, monkeypatch):
    """A workspace this Kit makes outside a host, on real runs (``requirement new``, ``live run`` with the Engine, so
    each finished run is a node, ``node solution start b2``, a run of the same file on b2):
      - ``view --live --tree`` opens it although it has no workspace-wide tree, and the standalone page's tree is
        the current requirement's (not an empty History);
      - one case per solution: b2's run of the file is a case and a tab of its own, and the s1 tab keeps its key, its
        colour and s1's versions only;
      - the version tree's node link (◆) names the node's requirement (``<node>@<requirement>``), the inspection
        page's snapshot answers it, and the click selects the node in the tree; a node the tree does not show opens
        nothing;
      - a Chinese statement the clamp cuts offers "Show all" although it is shorter than 140 characters;
      - the closed tree panel reads no scope document when the tree changes, and reads it once when it opens."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit import requirement_tool
    from os_optics_kit import tree as design_tree

    ws = tmp_path / "ws"
    ws.mkdir()
    _host(monkeypatch, ws, None)
    req = requirement_tool.new("Lens", statement=STATEMENT_ZH, workspace=ws)["requirement"]["id"]
    assert len(STATEMENT_ZH) == 114 and not (ws / ".os-optics" / "VERSION").exists()
    model = ws / "model.json"
    s1 = []
    for i, power in enumerate((0.001, 0.0015, 0.002)):
        vb._live_project(model, power)
        s1.append(_real_run(model, ws / f"run{i + 1}", "Lens"))
    assert [(n["label"], n["requirement"]) for n in s1] == [(f"s1\u00b7{i}", req) for i in (1, 2, 3)], s1
    assert not (ws / ".os-optics" / "VERSION").exists()   # the Kit made no workspace-wide tree
    channel = ws / ".os-optics" / "live"
    shots = vb._screenshot_dir(tmp_path) / "outside"
    shots.mkdir(parents=True, exist_ok=True)

    with vb._live_server(channel, tree=ws) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = _open(browser, server.url, width=1280, height=860,
                                 before=lambda p: p.add_init_script(_FETCHES_JS))
            vb._wait_atts(page, "Object.keys(A).length === 3 && Object.values(A).every(a => a.nodeId)")
            # the standalone page's tree is the current requirement's
            page.wait_for_function("() => { const t = window.OSOpticsTree.state(); return t.enabled && t.nodes === 3; }",
                                   timeout=30000)
            g = _grouped(page, "S.groups.length === 1 && S.tabs.length === 1")
            assert [(x["key"], x["solution"]) for x in g["groups"]] == [(f"~s~{req}~s1", "s1")], g["groups"]
            accent = g["tabs"][0]["accent"]

            # b2 runs the same file: the s1 tab stays where it was, with its colour
            started = design_tree.solution_start("b2", workspace=ws)
            assert (started["solution"], started["current"]) == ("b2", True), started
            vb._live_project(model, 0.0025)
            b2 = _real_run(model, ws / "run4", "Lens")
            assert (b2["label"], b2["solution"]) == ("b2\u00b71", "b2"), b2
            vb._wait_atts(page, "Object.keys(A).length === 4 && Object.values(A).every(a => a.nodeId)")
            hub = page.evaluate("() => fetch('/api/live/state').then(r => r.json())")
            # one case per solution: b2's run of the file is a case of its own, s1's case keeps s1's three versions
            cases = {tuple(c.get("solutions") or ()): len(c["versions"]) for c in hub["cases"]}
            assert cases == {("s1",): 3, ("b2",): 1}, cases
            owners = sorted({c["solutions"][-1] for c in hub["cases"] if c.get("solutions")})
            assert owners == ["b2", "s1"], owners
            g = _grouped(page, f"S.groups.length === {len(owners)} && S.tabs.length === {len(owners)}")
            assert sorted(x["solution"] for x in g["groups"]) == owners, (owners, g["groups"])
            first = next(t for t in g["tabs"] if t["solution"] == "s1")
            assert first["accent"] == accent, (accent, g["tabs"])
            assert page.evaluate("() => window.OSOpticsTree.state().nodes") == 4

            # the version tree's node links name the requirement; the snapshot answers each; a click selects it
            page.locator("#tabs-track .tabw:has(.tab[data-solution='s1']) .vt-toggle").click()
            page.wait_for_function("() => document.querySelectorAll('#vtree a.vt-node').length >= 3", timeout=10000)
            links = page.evaluate("() => Array.from(document.querySelectorAll('#vtree a.vt-node')).map(a => "
                                  "[a.getAttribute('data-node'), a.getAttribute('href')])")
            # s1's tab shows s1's versions only: b2's run is not among them
            assert {n["node_id"] for n in s1} == {node for node, _href in links}, (links, b2["node_id"])
            for node, href in links:
                assert href == f"/audit?node={node}%40{req}", href
                status = page.evaluate("u => fetch(u).then(r => r.status)", f"/api/snapshot?node={node}@{req}")
                assert status == 200, (node, status)
            node = s1[0]["node_id"]
            assert page.evaluate("([n, d]) => window.OSOpticsTree.select(n, d)", [node, "d-000000000000"]) is False
            assert page.evaluate("() => window.OSOpticsTree.state().opened") is False   # nothing opened for it
            with page.context.expect_page() as popup:
                page.click(f"#vtree a.vt-node[data-node='{node}']")
            popup.value.close()
            page.wait_for_function(f"() => {{ const t = window.OSOpticsTree.state(); return t.opened && "
                                   f"t.selected === '{node}' && !!document.querySelector('#dtree .dt-row.sel'); }}",
                                   timeout=10000)
            page.keyboard.press("Escape")

            # the requirement's scope: its Chinese statement is cut by the clamp and offers "Show all"
            page.evaluate("s => window.__live.scopeTo(s)", {"session": "conversation-a", "design": req})
            page.wait_for_function("() => { const t = window.OSOpticsTree.state(); return t.scope === 'design' && "
                                   "t.nodes === 4; }", timeout=30000)
            from tests import test_live_design_scope_browser as ds

            ds._open_tree(page)
            page.wait_for_selector("#dtree .rt-root .rt-statement", timeout=10000)
            fit = page.evaluate("""() => { const st = document.querySelector('#dtree .rt-root .rt-statement'),
                m = document.querySelector('#dtree .rt-root .rt-more');
                return {cut: st.scrollHeight > st.clientHeight + 1, more: !!m && !m.hidden ? m.textContent : null}; }""")
            assert fit == {"cut": True, "more": "Show all"}, fit
            page.screenshot(path=str(shots / "chinese-statement-cut-1280.png"))
            page.click("#dtree .rt-root .rt-more")
            page.wait_for_function("() => { const st = document.querySelector('#dtree .rt-root .rt-statement'); "
                                   "return st.classList.contains('rt-all') && st.scrollHeight <= st.clientHeight + 1; }",
                                   timeout=5000)
            page.screenshot(path=str(shots / "chinese-statement-all-1280.png"))

            # closed, the panel reads no scope document when the tree changes; opened, it reads it once
            ds._open_tree(page)
            page.click("#treebtn")
            page.wait_for_function("() => document.getElementById('dtree').hidden", timeout=5000)
            reads = page.evaluate(_FULL_SCOPE_READS)
            design_tree.solution_title("s1", "Catalog pair", workspace=ws, requirement=req)
            page.wait_for_function("() => window.OSOpticsTree.state().stale", timeout=15000)
            page.wait_for_timeout(2500)
            assert page.evaluate(_FULL_SCOPE_READS) == reads
            ds._open_tree(page)
            page.wait_for_function("() => Array.from(document.querySelectorAll('#dtree .rt-sol')).some(s => "
                                   "s.textContent.indexOf('Catalog pair') >= 0)", timeout=15000)
            assert page.evaluate(_FULL_SCOPE_READS) == reads + 1
            assert errors == [], errors
        finally:
            browser.close()
