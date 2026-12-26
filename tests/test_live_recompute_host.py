"""#250: a finished attempt whose result is not current can be recomputed by the workbench that frames the Live page.

The page's scripts run in Node with a minimal stand-in for the browser (no real Chromium needed): the bridge's contract
(embed-bridge.js: the host action in the challenge, ``os-optics.recompute`` with the arguments the Viewer server gives,
``os-optics.recompute.status`` only for the requests it sent) and the result card's part of it (live-panels.js: the
recomputed run found by its run directory, what the card says of the host's answer, the copyable command kept as the
fallback). The real page in a real browser is covered by tests/test_live_recovery_browser.py."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "tools" / "os_optics_kit" / "viewer" / "assets"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")

#: a browser for the bridge: a framed page of the Viewer at 127.0.0.1:5000 whose parent is the workbench at
#: 127.0.0.1:5173; fetch answers from ROUTES (a missing route is a 404), messages to the parent are kept in `sent`, the
#: page's DOM events in `events`. `run(script)` loads the bridge and then the scenario, which ends with `done(result)`.
_BRIDGE_HARNESS = r"""
const vm = require('vm'), fs = require('fs');
const [bridgePath, routesJson, scenario] = process.argv.slice(1);
const ROUTES = JSON.parse(routesJson), HOST = 'http://127.0.0.1:5173';
const sent = [], events = [], listeners = [], fetched = [];
const parent = { postMessage: (msg, origin) => sent.push({msg: JSON.parse(JSON.stringify(msg)), origin}),
                 get location() { throw new Error('cross-origin'); } };
const root = { attrs: {}, getAttribute(k) { return this.attrs[k] || null; }, setAttribute(k, v) { this.attrs[k] = v; },
               style: { setProperty() {} } };
const win = {
  parent, location: { origin: 'http://127.0.0.1:5000', pathname: '/', search: '' },
  document: { readyState: 'complete', documentElement: root, addEventListener() {} },
  addEventListener: (type, fn) => { if (type === 'message') listeners.push(fn); },
  dispatchEvent: e => { events.push({type: e.type, detail: e.detail}); return true; },
  CustomEvent: function (type, init) { this.type = type; this.detail = init && init.detail; },
  fetch: url => { fetched.push(url); const path = url.split('?')[0];
    const body = path === '/api/embed/proof' ? {nonce: decodeURIComponent(/nonce=([^&]*)/.exec(url)[1]),
      instance_id: 'i1', proof: 'p'} : ROUTES[path];
    return Promise.resolve({ ok: body !== undefined, json: () => Promise.resolve(body === undefined ? {} : body) }); },
  setTimeout, clearTimeout, setInterval: () => 0, AbortController, crypto: require('crypto').webcrypto,
  Promise, JSON, Object, Array, Math, RegExp, String, Uint8Array, encodeURIComponent, decodeURIComponent, Error,
  __live: {}
};
win.window = win;
vm.createContext(win);
vm.runInContext(fs.readFileSync(bridgePath, 'utf8'), win, {filename: 'embed-bridge.js'});
const settle = () => new Promise(r => setTimeout(r, 30));
const fromHost = data => listeners.forEach(fn => fn({source: parent, origin: HOST, data: {v: 1, ...data}}));
const nonce = 'n'.repeat(43);
const E = () => win.__osOpticsEmbed;
const done = result => { process.stdout.write(JSON.stringify({result, sent, events, fetched})); };
(async () => { await settle(); await eval('(async () => {' + scenario + '})()'); })()
  .catch(e => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
"""

_ROUTES = {
    "/api/embed/config": {"v": 1, "instance_id": "i1", "parent_origins": ["http://127.0.0.1:*"]},
    "/api/live/cases/stale/attempts/1/recompute": {
        "attempt_key": "stale/1", "command": "os-optics-kit live run /w/lens.json --out-dir /w/old-recomputed",
        "argv": ["live", "run", "/w/lens.json", "--out-dir", "/w/old-recomputed", "--case", "stale"],
        "run_dir": "/w/old-recomputed"},
    # a route that would hand the host anything but a `live run` is never passed on
    "/api/live/cases/odd/attempts/1/recompute": {"attempt_key": "odd/1", "command": "x", "argv": ["view", "x"],
                                                 "run_dir": "/w/x"},
}


def _bridge(scenario: str) -> dict:
    done = subprocess.run([NODE, "-e", _BRIDGE_HARNESS, str(ASSETS / "embed-bridge.js"), json.dumps(_ROUTES), scenario],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _types(out: dict) -> list[str]:
    return [m["msg"]["type"] for m in out["sent"]]


def test_a_host_that_runs_recomputations_is_asked_with_the_servers_arguments_and_its_answer_reaches_the_page():
    out = _bridge("""
      fromHost({type: 'os-optics.auth.challenge', nonce, instance_id: 'i1', actions: ['recompute']}); await settle();
      const available = E().recomputeAvailable();
      const id = await E().recompute('stale/1'); await settle();
      // another request's id, an unknown state and another instance are not this request's answer
      fromHost({type: 'os-optics.recompute.status', request_id: 'r0123456789abcdef', state: 'started'});
      fromHost({type: 'os-optics.recompute.status', request_id: id, state: 'running'});
      fromHost({type: 'os-optics.recompute.status', request_id: id, state: 'started', instance_id: 'i2'});
      fromHost({type: 'os-optics.recompute.status', request_id: id, state: 'started'});
      fromHost({type: 'os-optics.recompute.status', request_id: id, state: 'refused', reason: 'WORKSPACE_READ_ONLY',
                message: 'The workspace is opened read-only.'});
      // after a final state nothing more is taken for it
      fromHost({type: 'os-optics.recompute.status', request_id: id, state: 'finished'});
      const odd = await E().recompute('odd/1'), none = await E().recompute('gone/1'), bad = await E().recompute('stale');
      await settle();
      done({available, id, odd, none, bad});""")
    r = out["result"]
    assert r["available"] is True and re.fullmatch(r"r[0-9a-f]{24}", r["id"]), r
    assert (r["odd"], r["none"], r["bad"]) == (None, None, None), r
    ready = next(m["msg"] for m in out["sent"] if m["msg"]["type"] == "os-optics.ready")
    assert "recompute" in ready["capabilities"], ready
    asks = [m for m in out["sent"] if m["msg"]["type"] == "os-optics.recompute"]
    assert len(asks) == 1, _types(out)
    assert asks[0]["origin"] == "http://127.0.0.1:5173"
    route = _ROUTES["/api/live/cases/stale/attempts/1/recompute"]
    assert asks[0]["msg"] == {"type": "os-optics.recompute", "v": 1, "instance_id": "i1", "request_id": r["id"],
                              "attempt": "stale/1", "case": "stale", "argv": route["argv"],
                              "command": route["command"], "run_dir": route["run_dir"]}
    heard = [e["detail"] for e in out["events"] if e["type"] == "os-optics:recompute-status"]
    assert heard == [
        {"request_id": r["id"], "attempt": "stale/1", "state": "started", "reason": None, "message": None},
        {"request_id": r["id"], "attempt": "stale/1", "state": "refused", "reason": "WORKSPACE_READ_ONLY",
         "message": "The workspace is opened read-only."}], heard


def test_without_the_host_action_nothing_is_sent_and_the_page_keeps_its_command():
    out = _bridge("""
      const before = E().recomputeAvailable(), early = await E().recompute('stale/1');
      fromHost({type: 'os-optics.auth.challenge', nonce, instance_id: 'i1', downloads: ['zip']}); await settle();
      const after = E().recomputeAvailable(), id = await E().recompute('stale/1');
      fromHost({type: 'os-optics.recompute.status', request_id: 'r0123456789abcdef', state: 'started'});
      await settle();
      done({before, early, after, id});""")
    assert out["result"] == {"before": False, "early": None, "after": False, "id": None}, out["result"]
    assert "os-optics.recompute" not in _types(out)
    assert not any("/recompute" in url for url in out["fetched"])
    assert not [e for e in out["events"] if e["type"] == "os-optics:recompute-status"]


def test_a_new_challenge_without_the_action_withdraws_it():
    out = _bridge("""
      fromHost({type: 'os-optics.auth.challenge', nonce, instance_id: 'i1', actions: ['recompute']}); await settle();
      const first = E().recomputeAvailable();
      fromHost({type: 'os-optics.auth.challenge', nonce: 'm'.repeat(43), instance_id: 'i1'}); await settle();
      done({first, second: E().recomputeAvailable(), id: await E().recompute('stale/1')});""")
    assert out["result"] == {"first": True, "second": False, "id": None}, out["result"]


#: a message from another approved origin than the harness's workbench (the same window: a reloaded host on another port)
_OTHER_HOST = """
  const fromOther = data => listeners.forEach(fn => fn({source: parent, origin: 'http://127.0.0.1:5174',
                                                         data: {v: 1, ...data}}));
"""


def _recompute_events(out: dict) -> list[tuple[str, str | None]]:
    return [(e["type"], (e["detail"] or {}).get("state")) for e in out["events"] if "recompute" in e["type"]]


def test_a_new_challenge_by_the_same_host_keeps_the_requests_and_their_final_status_is_taken():
    """#364: the workbench challenges again (an old proof, a focus change) while a recomputation runs. The request
    stays: its statuses after the new proof reach the page, while none is taken before that proof, and a passing end
    of the authentication (a failed config check) keeps it too."""
    out = _bridge(_OTHER_HOST + """
      fromHost({type: 'os-optics.auth.challenge', nonce, instance_id: 'i1', actions: ['recompute']}); await settle();
      const id = await E().recompute('stale/1'); await settle();
      fromHost({type: 'os-optics.recompute.status', request_id: id, state: 'confirming'});
      fromHost({type: 'os-optics.recompute.status', request_id: id, state: 'started'});
      fromHost({type: 'os-optics.auth.challenge', nonce: 'm'.repeat(43), instance_id: 'i1', actions: ['recompute']});
      // before the proof is back nothing is taken (the host sends it again after the proof)
      fromHost({type: 'os-optics.recompute.status', request_id: id, state: 'failed'});
      await settle();
      // a config check that fails ends the authentication for a moment: still the same host and instance
      const config = ROUTES['/api/embed/config']; delete ROUTES['/api/embed/config'];
      E().download({filename: 'a.png', url: 'data:image/png;base64,AAAA'}); await settle();
      const lapsed = E().authenticated();
      ROUTES['/api/embed/config'] = config;
      fromHost({type: 'os-optics.auth.challenge', nonce: 'k'.repeat(43), instance_id: 'i1', actions: ['recompute']});
      await settle();
      fromHost({type: 'os-optics.recompute.status', request_id: id, state: 'finished'});
      // after its final state nothing more is taken for it
      fromHost({type: 'os-optics.recompute.status', request_id: id, state: 'failed'});
      await settle();
      done({id, lapsed, again: E().authenticated()});""")
    assert out["result"]["lapsed"] is False and out["result"]["again"] is True, out["result"]
    assert _recompute_events(out) == [("os-optics:recompute-status", "confirming"),
                                      ("os-optics:recompute-status", "started"),
                                      ("os-optics:recompute-status", "finished")], out["events"]


def test_requests_are_forgotten_when_another_host_proves_itself_or_the_instance_changes():
    out = _bridge(_OTHER_HOST + """
      fromHost({type: 'os-optics.auth.challenge', nonce, instance_id: 'i1', actions: ['recompute']}); await settle();
      const first = await E().recompute('stale/1'); await settle();
      // another origin answers a challenge: the first host's request is not its own
      fromOther({type: 'os-optics.auth.challenge', nonce: 'm'.repeat(43), instance_id: 'i1', actions: ['recompute']});
      await settle();
      fromOther({type: 'os-optics.recompute.status', request_id: first, state: 'finished'});
      const second = await E().recompute('stale/1'); await settle();
      // the Viewer restarted behind the page: the request belonged to the old instance
      ROUTES['/api/embed/config'] = {v: 1, instance_id: 'i2', parent_origins: ['http://127.0.0.1:*']};
      E().download({filename: 'a.png', url: 'data:image/png;base64,AAAA'}); await settle();
      fromOther({type: 'os-optics.recompute.status', request_id: second, state: 'finished'});
      await settle();
      done({first, second, authed: E().authenticated()});""")
    assert out["result"]["authed"] is False and out["result"]["second"], out["result"]
    assert _recompute_events(out) == [("os-optics:recompute-reset", None), ("os-optics:recompute-reset", None)], out["events"]
    asks = [m["origin"] for m in out["sent"] if m["msg"]["type"] == "os-optics.recompute"]
    assert asks == ["http://127.0.0.1:5173", "http://127.0.0.1:5174"], asks


def test_a_request_asked_for_while_the_same_host_challenges_again_is_still_sent():
    """The page asks its server for the arguments; a new challenge by the same host that is answered meanwhile does not
    make the request unsent."""
    out = _bridge("""
      fromHost({type: 'os-optics.auth.challenge', nonce, instance_id: 'i1', actions: ['recompute']}); await settle();
      // the server's answer for the arguments comes after the new proof
      const plain = win.fetch;
      win.fetch = url => /[/]recompute$/.test(url) ? new Promise(r => setTimeout(() => r(plain(url)), 15)) : plain(url);
      const asked = E().recompute('stale/1');
      fromHost({type: 'os-optics.auth.challenge', nonce: 'm'.repeat(43), instance_id: 'i1', actions: ['recompute']});
      const id = await asked; await settle();
      done({id});""")
    assert out["result"]["id"], out["result"]
    assert [m["msg"]["request_id"] for m in out["sent"] if m["msg"]["type"] == "os-optics.recompute"] == [out["result"]["id"]]


#: live-panels.js with a stand-in DOM: elements as plain objects (tag, className, textContent, children, listeners).
#: `run(script)` loads the panels and the scenario, which ends with `done(result)`.
_PANELS_HARNESS = r"""
const vm = require('vm'), fs = require('fs');
const [panelsPath, scenario] = process.argv.slice(1);
const handlers = {};
function node(tag) {
  return { tag, className: '', textContent: '', children: [], disabled: false, type: '', on: {}, style: {},
    appendChild(c) { this.children.push(c); return c; }, addEventListener(t, fn) { this.on[t] = fn; },
    setAttribute() {}, classList: { add() {}, remove() {}, toggle() {} } };
}
const win = {
  document: { createElement: node, getElementById: () => null },
  addEventListener: (type, fn) => { handlers[type] = fn; }, devicePixelRatio: 1, Math, JSON, Object, Array, String,
  Promise, setTimeout
};
win.window = win;
vm.createContext(win);
vm.runInContext(fs.readFileSync(panelsPath, 'utf8'), win, {filename: 'live-panels.js'});
const LP = win.LivePanels;
const flat = n => [n.tag + (n.className ? '.' + n.className : '') + (n.textContent ? ':' + n.textContent : '') +
  (n.disabled ? ' (disabled)' : '')].concat(...n.children.map(flat));
const settle = () => new Promise(r => setTimeout(r, 10));
const done = result => process.stdout.write(JSON.stringify(result));
(async () => { await eval('(async () => {' + scenario + '})()'); })()
  .catch(e => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
"""

#: a case `z` with its stale attempt a1 (run in /w/old), and a panels object over it whose host answers `hostId`
_PANELS_SETUP = """
  const C = { attList: [] };
  const att = (n, runDir, status) => { const a = {id: 'z/' + n, n, runDir, status: status || 'finished'}; C.attList.push(a); return a; };
  const a1 = att(1, '/w/old');
  let hostId = 'r1', asked = [];
  const ctx = { caseOf: () => C, isRunning: a => a.status === 'running', isCurrent: a => !!a.current,
    hostRecompute: { available: () => true, request: a => { asked.push(a.id); return Promise.resolve(hostId); } } };
  const P = Object.create(LP.Panels.prototype);
  P.ctx = ctx; P.asks = Object.create(null); P.feat = {key: 'k'};
"""


def _panels(scenario: str):
    done = subprocess.run([NODE, "-e", _PANELS_HARNESS, str(ASSETS / "live-panels.js"), _PANELS_SETUP + scenario],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_recomputation_of_an_attempt_is_known_by_its_run_directory_only():
    out = _panels("""
      att(2, '/w/other');                  // another run of the case
      att(3, '/w/old-recomputed-x');       // not a name the hub gives
      att(4, '/w/old/recomputed');
      const none = P.recomputedOf(a1);
      att(5, '/w/old-recomputed');
      const first = P.recomputedOf(a1).id;
      att(6, '/w/old-recomputed-2');
      att(7, '/w/old-recomputed-recomputed');   // a recomputation of a5, not of a1
      done({none, first, newest: P.recomputedOf(a1).id, ofItself: P.recomputedOf(C.attList[5]),
            noDir: P.recomputedOf({id: 'z/9', n: 9, runDir: null})});""")
    assert out == {"none": None, "first": "z/5", "newest": "z/6", "ofItself": None, "noDir": None}, out


def test_what_the_card_says_follows_the_hosts_answer_and_falls_back_to_the_command():
    out = _panels("""
      const said = [];
      const box = (ask) => flat(P.helpBox('Why.', 'What to do.', {state: 'ready', command: 'os-optics-kit live run p'},
                                          {ask, press() {}}, null));
      said.push(box(null));
      P.askHost(a1);
      const sent = P.hostAsk(a1, 100, null), sentState = sent.state;
      said.push(box(sent));
      await settle();
      // the host's answers, for this request only
      P.heard({request_id: 'other', attempt: 'z/1', state: 'failed'});
      P.heard({request_id: 'r1', attempt: 'z/1', state: 'started'});
      said.push(box(P.hostAsk(a1, 130, null)));
      P.heard({request_id: 'r1', attempt: 'z/1', state: 'refused', reason: 'WORKSPACE_READ_ONLY',
               message: 'The workspace is opened read-only.'});
      said.push(box(P.hostAsk(a1, 131, null)));
      // a host that never answers
      P.askHost(a1); P.hostAsk(a1, 200, null); await settle();
      const silent = P.hostAsk(a1, 211, null).state;
      // a request the bridge could not send
      hostId = null; P.askHost(a1); await settle();
      const unsent = P.hostAsk(a1, 300, null).state;
      // started, then a recomputation began after the ask and ended: the ask is answered whatever the host said
      hostId = 'r2'; P.askHost(a1); await settle();
      P.heard({request_id: 'r2', attempt: 'z/1', state: 'started'});
      const running = att(2, '/w/old-recomputed', 'running');
      const during = P.hostAsk(a1, 400, running).state;
      running.status = 'failed';
      const after = P.hostAsk(a1, 401, running).state;
      // no host: the command alone, as before
      const plain = flat(P.helpBox('Why.', 'What to do.', {state: 'ready', command: 'c'}, null,
                                   {att: running, press() {}}));
      done({said, silent, unsent, during, after, plain, asked, sent: sentState});""")
    copy = ["code:os-optics-kit live run p", "button.f-copy:Copy command"]
    assert out["said"][0] == ["div.f-help", "p:Why.", "p:What to do.", "button.f-host:Recompute in the app", *copy]
    assert out["said"][1] == ["div.f-help", "p:Why.", "p:What to do.", "p.f-host-said:Asking the app to recompute…",
                              "button.f-host:Recompute in the app (disabled)", *copy]
    assert out["said"][2][3:5] == ["p.f-host-said:The app is recomputing. The new run appears here when it starts; "
                                   "this record stays as it is.", "button.f-host:Recompute in the app (disabled)"]
    assert out["said"][3][3:6] == ["p.f-host-said:The app may not write to this workspace, so it cannot start a new run "
                                   "here. Copy the command and run it where the workspace can be written.",
                                   "p.f-host-msg:The workspace is opened read-only.",
                                   "button.f-host:Recompute in the app"]
    assert (out["sent"], out["silent"], out["unsent"], out["during"], out["after"]) == (
        "sent", "silent", "unsent", "started", "finished"), out
    assert out["asked"] == ["z/1"] * 4
    assert out["plain"] == ["div.f-help", "p:Why.", "p:What to do.", "button.f-show:Show a2", "code:c",
                            "button.f-copy:Copy command"]


def test_every_new_text_of_the_card_has_a_chinese_entry():
    js = (ASSETS / "live-panels.js").read_text(encoding="utf-8")
    i18n = (ASSETS / "live-i18n.js").read_text(encoding="utf-8")
    block = re.search(r"var HOST_SAID = \{(.*?)\};", js, re.S)
    assert block is not None
    texts = set(re.findall(r":\s*'((?:[^'\\]|\\.)*)'", block.group(1)))
    texts |= {"Recompute in the app", "Show {a}", "Recomputing as {a}. This record stays as it is.",
              "Recomputed as {a}: its result is being checked. This record stays as it is.",
              "The recomputation {a} has no current result either.",
              "Recompute to see the beam and make a figure: in the app, or with this command in a terminal or from your "
              "assistant. It makes a new run and keeps this record."}
    assert len(texts) == 20
    for text in texts:
        assert f"'{text}'" in js, text
        assert f"'{text}':" in i18n, text


def test_an_answer_before_the_request_is_known_is_an_earlier_ones_and_a_started_run_that_never_shows_reopens():
    out = _panels("""
      // a request that went silent, then another whose id is not known yet: the first one's late word is not its answer
      P.askHost(a1); await settle(); P.hostAsk(a1, 0, null); P.hostAsk(a1, 11, null);
      let give; ctx.hostRecompute.request = a => new Promise(r => { give = r; });
      P.askHost(a1);
      P.heard({request_id: 'r1', attempt: 'z/1', state: 'started'});
      const early = P.asks['z/1'].state;
      give('r2'); await settle();
      P.heard({request_id: 'r1', attempt: 'z/1', state: 'refused'});
      const late = P.asks['z/1'].state;
      // its own start: the button stays closed while a run may still appear, then opens again
      P.heard({request_id: 'r2', attempt: 'z/1', state: 'started'});
      const started = P.hostAsk(a1, 20, null).state, waiting = P.hostAsk(a1, 139, null).state;
      const lost = P.hostAsk(a1, 141, null);
      const said = flat(P.helpBox('Why.', 'What to do.', {state: 'ready', command: 'c'}, {ask: lost, press() {}}, null));
      done({early, late, started, waiting, lost: lost.state, said});""")
    assert (out["early"], out["late"], out["started"], out["waiting"], out["lost"]) == (
        "sent", "sent", "started", "started", "lost"), out
    assert out["said"][3:5] == ["p.f-host-said:The app said it started, but no new run has appeared. Try again, or copy "
                                "the command.", "button.f-host:Recompute in the app"], out["said"]


def test_a_reset_connection_keeps_the_button_and_says_the_app_may_still_be_recomputing():
    """PR #331 follow-up. The bridge forgets its requests on any end of the authentication, a transient
    /api/embed/config timeout too, while the workbench may still be running the recomputation: the card says so and
    keeps the button available (the viewer decides), an answer to the forgotten request is not taken, the asks that
    had ended are forgotten as before, and a recomputation that then appears and ends still closes the ask."""
    out = _panels("""
      const b = att(2, '/w/b');
      const box = (ask) => flat(P.helpBox('Why.', 'What to do.', {state: 'ready', command: 'c'}, {ask, press() {}}, null));
      P.askHost(a1); await settle();
      P.heard({request_id: 'r1', attempt: 'z/1', state: 'started'});
      hostId = 'r2'; P.askHost(b); await settle();
      P.heard({request_id: 'r2', attempt: 'z/2', state: 'refused'});   // ended: forgotten at the reset
      P.resetAsks();
      const kept = Object.keys(P.asks), state = P.asks['z/1'].state, featKey = P.feat.key;
      P.heard({request_id: 'r1', attempt: 'z/1', state: 'failed'});  // the forgotten request's late word
      const late = P.hostAsk(a1, 500, null).state, later = P.hostAsk(a1, 5000, null).state;
      const said = box(P.hostAsk(a1, 5001, null));
      const again = att(3, '/w/old-recomputed');
      const closed = P.hostAsk(a1, 5002, again).state;
      done({kept, state, featKey, late, later, said, closed});""")
    assert (out["kept"], out["state"], out["featKey"]) == (["z/1"], "reset", ""), out
    assert (out["late"], out["later"], out["closed"]) == ("reset", "reset", "finished"), out
    assert out["said"][3:5] == ["p.f-host-said:The connection to the app was reset; it may still be recomputing. "
                                "Check before pressing again.", "button.f-host:Recompute in the app"], out["said"]


def test_a_host_that_asks_the_viewer_to_confirm_first_is_waited_for():
    """#364: the workbench answers `confirming` while its confirmation dialog is open. The card asks to confirm in the
    app with the button closed, and does not say that the app did not answer after HOST_ANSWER_S; only after
    HOST_CONFIRM_S without a further word does it. A reset keeps it as one the app may still run."""
    out = _panels("""
      const box = (ask) => flat(P.helpBox('Why.', 'What to do.', {state: 'ready', command: 'c'}, {ask, press() {}}, null));
      P.askHost(a1); await settle();
      P.hostAsk(a1, 100, null);
      P.heard({request_id: 'r1', attempt: 'z/1', state: 'confirming'});
      const first = P.hostAsk(a1, 101, null).state, said = box(P.hostAsk(a1, 130, null));
      const waiting = P.hostAsk(a1, 690, null).state, silent = P.hostAsk(a1, 702, null).state;
      // the dialog answered after all: its word is still taken
      P.heard({request_id: 'r1', attempt: 'z/1', state: 'started'});
      const started = P.hostAsk(a1, 703, null).state;
      hostId = 'r2'; P.askHost(a1); await settle();
      P.heard({request_id: 'r2', attempt: 'z/1', state: 'confirming'});
      P.resetAsks();
      done({first, said, waiting, silent, started, reset: P.asks['z/1'].state});""")
    assert (out["first"], out["waiting"], out["silent"], out["started"], out["reset"]) == (
        "confirming", "confirming", "silent", "started", "reset"), out
    assert out["said"][3:5] == ["p.f-host-said:Confirm the recomputation in the app to start it.",
                                "button.f-host:Recompute in the app (disabled)"], out["said"]
