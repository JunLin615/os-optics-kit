"""The embedded Viewer's bridge and a workbench that shares one Viewer between conversations (#328), or that has its own
scope control (#329).

The bridge runs in Node with the stand-in browser of tests/test_live_recompute_host.py (no real Chromium needed):

  - every page announces ``context``; after ``os-optics.context {context_id}`` every ``os-optics.selection`` carries that
    id (sent again at once), a page part cannot set its own, a new challenge by the same host keeps it, another host's
    proof forgets it, and a host that never sends it gets selections without it, as before;
  - the Live page announces ``scope-choice``; ``user_choice: true`` on an ``os-optics.select`` that names the scope
    reaches the page's ``scopeTo`` as ``userChoice``. What the Live page does with it is covered in a real browser by
    tests/test_live_scope_browser.py."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests import test_live_recompute_host as rh

pytestmark = pytest.mark.skipif(rh.NODE is None, reason="Node.js is not installed")

#: the stand-in browser, also keeping the page's other window listeners (`other[type]`), and a Live page whose
#: `scopeTo` records what it is given (`scoped`)
_HARNESS = rh._BRIDGE_HARNESS
for _old, _new in (
        ("const sent = [], events = [], listeners = [], fetched = [];",
         "const sent = [], events = [], listeners = [], fetched = [], other = {};"),
        ("addEventListener: (type, fn) => { if (type === 'message') listeners.push(fn); },",
         "addEventListener: (type, fn) => { if (type === 'message') listeners.push(fn); "
         "else (other[type] = other[type] || []).push(fn); },")):
    assert _HARNESS.count(_old) == 1, _old
    _HARNESS = _HARNESS.replace(_old, _new)

_LIVE = """
  const scoped = [];
  win.__live = {selector: {auto: true, featured: null}, show: {attemptKey: null}, scope: () => ({state: 'own'}),
                scopeTo: info => { scoped.push(info); return {}; }};
  const fromPage = detail => (other['os-optics:selection-changed'] || []).forEach(fn => fn({detail}));
  const challenge = n => fromHost({type: 'os-optics.auth.challenge', nonce: n.repeat(43), instance_id: 'i1'});
"""


def _bridge(scenario: str) -> dict:
    done = subprocess.run([rh.NODE, "-e", _HARNESS, str(rh.ASSETS / "embed-bridge.js"), json.dumps(rh._ROUTES),
                           _LIVE + scenario], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _selections(out: dict) -> list[dict]:
    return [{k: v for k, v in m["msg"].items() if k not in ("type", "v", "instance_id")}
            for m in out["sent"] if m["msg"]["type"] == "os-optics.selection"]


def _ready(out: dict) -> list[dict]:
    return [m["msg"] for m in out["sent"] if m["msg"]["type"] == "os-optics.ready"]


def test_a_selection_after_the_hosts_context_carries_its_context_id():
    out = _bridge("""
      // before the proof the context is not taken
      fromHost({type: 'os-optics.context', context_id: 'ctx-0', session_id: 's0'});
      challenge('n'); await settle();
      fromHost({type: 'os-optics.context', context_id: 'ctx-1', session_id: 's1', branch: 'main'}); await settle();
      // the focus moves: the host's select, then its context
      win.__live.selector.featured = 'alpha';
      fromHost({type: 'os-optics.select', session: 's2'});
      fromHost({type: 'os-optics.context', context_id: 'ctx-2', session_id: 's2'}); await settle();
      // ids the bridge does not take, and another instance's: the latest good one stays
      for (const id of ['', 'has space', 'x'.repeat(129), 7, null, 'ctx-\\n'])
        fromHost({type: 'os-optics.context', context_id: id});
      fromHost({type: 'os-optics.context', context_id: 'ctx-9', instance_id: 'i2'});
      await settle();
      // a page part's selection (the design tree): the host's id, never its own
      fromPage({node_id: 'n1', context_id: 'mine'}); await settle();
      done({scoped});""")
    assert "context" in _ready(out)[0]["capabilities"], _ready(out)
    assert _selections(out) == [
        {"page": "live", "auto": True, "case": None, "attempt": None, "scope": "own"},
        {"page": "live", "auto": True, "case": None, "attempt": None, "scope": "own", "context_id": "ctx-1"},
        {"page": "live", "auto": True, "case": "alpha", "attempt": None, "scope": "own", "context_id": "ctx-1"},
        {"page": "live", "auto": True, "case": "alpha", "attempt": None, "scope": "own", "context_id": "ctx-2"},
        {"page": "live", "node_id": "n1", "context_id": "ctx-2"}], _selections(out)
    assert {m["origin"] for m in out["sent"]} == {"http://127.0.0.1:5173"}
    heard = [e["detail"] for e in out["events"] if e["type"] == "os-optics:context"]
    assert heard == [{"context_id": "ctx-1"}, {"context_id": "ctx-2"}], heard


def test_the_context_stays_across_a_new_challenge_by_the_same_host_and_another_host_starts_without_it():
    """#369 review: the workbench challenges again about every 5 s as its proofs age, with no focus change, and sends
    no new context then: the id stays. A proof by another origin starts without it."""
    out = _bridge(rh._OTHER_HOST + """
      challenge('n'); await settle();
      fromPage({node_id: 'n1'}); await settle();
      fromHost({type: 'os-optics.context', context_id: 'ctx-1'}); await settle();
      challenge('m'); await settle();
      fromPage({node_id: 'n2'}); await settle();
      fromOther({type: 'os-optics.auth.challenge', nonce: 'k'.repeat(43), instance_id: 'i1'}); await settle();
      fromPage({node_id: 'n3'}); await settle();
      done({});""")
    sel = _selections(out)
    by_node = {s.get("node_id"): s.get("context_id") for s in sel if s.get("node_id")}
    assert by_node == {"n1": None, "n2": "ctx-1", "n3": None}, sel


def test_a_host_without_the_context_sees_no_change():
    out = _bridge("""
      challenge('n'); await settle();
      fromPage({node_id: 'n1'}); await settle();
      challenge('m'); await settle();
      fromPage({node_id: 'n2'}); await settle();
      done({});""")
    assert all("context_id" not in s for s in _selections(out)), _selections(out)


def test_a_page_part_cannot_set_its_own_context():
    out = _bridge("""
      challenge('n'); await settle();
      fromPage({node_id: 'n1', context_id: 'forged'}); await settle();
      fromHost({type: 'os-optics.context', context_id: 'ctx-1'}); await settle();
      fromPage({node_id: 'n2', context_id: 'forged'}); await settle();
      done({});""")
    by_node = {s.get("node_id"): s.get("context_id") for s in _selections(out) if s.get("node_id")}
    assert by_node == {"n1": None, "n2": "ctx-1"}, _selections(out)


def test_every_page_announces_the_context_and_echoes_it():
    out = _bridge("""
      delete win.__live;
      challenge('n'); await settle();
      fromHost({type: 'os-optics.context', context_id: 'ctx-1'}); await settle();
      done({});""")
    (ready,) = _ready(out)
    assert ready["page"] == "classic" and ready["capabilities"] == ["download", "context"], ready
    assert _selections(out) == [{"page": "classic", "stream": None, "node_id": None},
                                {"page": "classic", "stream": None, "node_id": None, "context_id": "ctx-1"}]


def test_a_scope_the_viewer_chose_in_the_host_reaches_the_page_as_its_choice():
    out = _bridge("""
      challenge('n'); await settle();
      fromHost({type: 'os-optics.select', session: 's1', design: 'd-1', scope: 'workspace', user_choice: true});
      fromHost({type: 'os-optics.select', session: 's1', design: 'd-1', scope: 'design', user_choice: true});
      // only `true` says so, and only on a select that names the scope
      fromHost({type: 'os-optics.select', session: 's1', design: 'd-1', scope: 'design', user_choice: 'yes'});
      fromHost({type: 'os-optics.select', session: 's1', design: 'd-1', scope: 'design'});
      fromHost({type: 'os-optics.select', user_choice: true});
      fromHost({type: 'os-optics.select', scope: 'workspace', user_choice: true});
      await settle();
      done({scoped});""")
    assert "scope-choice" in _ready(out)[0]["capabilities"], _ready(out)
    assert out["result"]["scoped"] == [
        {"session": "s1", "lineage": [], "design": "d-1", "scope": "workspace", "userChoice": True},
        {"session": "s1", "lineage": [], "design": "d-1", "scope": "design", "userChoice": True},
        {"session": "s1", "lineage": [], "design": "d-1", "scope": "design"},
        {"session": "s1", "lineage": [], "design": "d-1", "scope": "design"},
        {"session": None, "lineage": [], "scope": "workspace", "userChoice": True}], out["result"]["scoped"]


def test_a_page_without_scope_does_not_announce_the_choice():
    out = _bridge("""
      delete win.__live.scopeTo;
      challenge('n'); await settle();
      done({});""")
    caps = _ready(out)[0]["capabilities"]
    assert "scope-choice" not in caps and "scope" not in caps and "context" in caps, caps
