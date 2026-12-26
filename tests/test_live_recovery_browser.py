"""Real-browser checks of a finished attempt without a current result: the Live page says why its beam is missing and
gives the command that recomputes it. The Engine runs for real, the page is the one ``view --live`` serves."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

from tests import test_live_workspace_browser as ws
from tests import test_viewer_browser as vb
from tests.test_live_viewer import outdate
from tests.workflow_fixtures import KIT

#: what the page says and offers for the attempt on air: the card's text, command and button, the Figure entry, whether
#: a beam is on the stage
_CARD_JS = """() => { const L = window.__live, f = document.querySelector('#results .f-help'),
    figure = document.getElementById('open-figure'), m = L.stage.model;
  return {on: L.show.attemptKey, text: f ? Array.from(f.querySelectorAll('p')).map(p => p.textContent) : [],
    command: f && f.querySelector('code') ? f.querySelector('code').textContent : null,
    button: f && f.querySelector('button.f-copy') ? f.querySelector('button.f-copy').textContent : null,
    show: f && f.querySelector('button.f-show') ? f.querySelector('button.f-show').textContent : null,
    host: f && f.querySelector('button.f-host') ? [f.querySelector('button.f-host').disabled,
      (f.querySelector('.f-host-said') || {}).textContent || null, (f.querySelector('.f-host-msg') || {}).textContent || null] : null,
    figure: [figure.disabled, figure.title], bench: m ? m.attemptKey : null,
    beam: !!(m && m.state && m.state.traced > 0)}; }"""
_RECOMPUTE = ("Recompute to see the beam and make a figure. Run this command in a terminal or give it to your assistant. "
              "It makes a new run and keeps this record.")
_STALE = ("The old result did not pass the current check, so its beam is not shown. Reason: the Engine has "
          "changed since the run.")
_REPLACED = "Another run has taken this run's folder, so its beam is not shown."
_MISSING = "This run's folder has been deleted or moved, so its beam is not shown."
_OTHER = "The run folder holds a run of a different Project, so its beam is not shown."
_PENDING = "This result is still being checked. Its beam appears once it passes."


@pytest.fixture(scope="module")
def browser():
    path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright, playwright.chromium.launch(executable_path=path, headless=True) as chromium:
        yield chromium


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stale(channel: Path, project: Path, run_dir: Path) -> None:
    """``stale/1``: a finished run whose result the installed Engine no longer takes as current."""
    vb._live_run(channel, project, run_dir, case="stale", case_title="Stale")
    outdate(run_dir)


def _card(page, attempt: str, ready: str = "true") -> dict:
    """The card of ``attempt`` once it is on air (its own bench on the stage) and ``ready`` holds of it (``c``)."""
    page.evaluate("k => window.__live.pin(k)", attempt)
    return page.wait_for_function(f"k => {{ const c = ({_CARD_JS})(); return c.on === k && c.bench === k && ({ready}) && c; }}",
                                  arg=attempt, timeout=30000).json_value()


def test_a_result_that_is_not_current_says_why_and_a_recompute_brings_its_beam_back(browser, tmp_path):
    """Each state of a finished attempt without a current result has its own sentence beside the result and on the closed
    Figure entry, with no beam on the stage. The copied command makes a new attempt whose beam and figure are there,
    while the old attempt keeps its record and never borrows the new beam, nor does a failed recomputation."""
    channel = tmp_path / "channel"
    project = vb._live_project(tmp_path / "p" / "lens.json", 0.001)
    other = vb._live_project(tmp_path / "p" / "other.json", 0.002)
    old_run = tmp_path / "old"
    _stale(channel, project, old_run)
    record = {path.name: path.read_bytes() for path in old_run.iterdir() if path.is_file()}
    taken = tmp_path / "taken"
    vb._live_run(channel, project, taken, case="taken", case_title="Taken")
    (taken / "manifest.json").write_bytes((taken / "manifest.json").read_bytes() + b"\n")
    away = tmp_path / "away"
    vb._live_run(channel, project, away, case="away", case_title="Away")
    shutil.rmtree(away)
    mixed = vb._LiveAttempt(channel, "mixed", project, run_dir=vb._engine_run(other, tmp_path / "mixed"), title="Mixed",
                            project_sha256=_sha256(project))
    mixed.end(0, run_dir=tmp_path / "mixed", manifest=True)
    vb._age_channel_results(channel, 300.0)
    with vb._live_server(channel) as server:
        page, errors = vb._live_page(browser, server.url + "?camera=wide")
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        vb._wait_atts(page, "['stale/1', 'taken/1', 'away/1', 'mixed/1'].every(k => A[k] && A[k].resultState !== 'pending')")
        for key, sentence in (("taken/1", _REPLACED), ("away/1", _MISSING), ("mixed/1", _OTHER), ("stale/1", _STALE)):
            card = _card(page, key, "c.command")
            assert card["text"] == [sentence, _RECOMPUTE], card
            assert (card["figure"], card["beam"]) == ([True, sentence], False), card
            assert f"{key.split('/')[0]}" in shlex.split(card["command"]), card
        page.evaluate("() => window.OSOPrefs.locale.set('zh-CN')")
        page.wait_for_function("() => document.querySelector('.f-help p').textContent === "
                               "'旧结果未通过当前校验，因此不显示光束。原因：计算引擎已更新。' "
                               "&& document.getElementById('open-figure').title === "
                               "document.querySelector('.f-help p').textContent", timeout=10000)
        page.evaluate("() => window.OSOPrefs.locale.set('en')")

        # the command follows the Project file: once edited, the copy of the version is run instead
        card = _card(page, "stale/1", "c.button === 'Copy command'")
        assert str(project) in shlex.split(card["command"]), card
        recorded = project.read_bytes()
        project.write_bytes(other.read_bytes())
        card = _card(page, "stale/1", "c.command && c.command.includes('v1.project.json')")
        project.write_bytes(recorded)
        card = _card(page, "stale/1", "c.command && !c.command.includes('v1.project.json')")
        page.click(".f-help button.f-copy")
        page.wait_for_function("() => document.querySelector('.f-help button.f-copy').textContent === 'Copied'",
                               timeout=5000)
        assert page.evaluate("() => navigator.clipboard.readText()") == card["command"]
        page.evaluate("() => window.__live.auto()")
        words = shlex.split(card["command"])
        done = subprocess.run([sys.executable, *KIT, *words[1:]], capture_output=True, text=True, timeout=300)
        assert done.returncode in (0, 1, 2, 3), done.stderr
        vb._wait_atts(page, "A['stale/2'] && L.isCurrent(A['stale/2']) && A['stale/2'].landed", 60000)
        card = _card(page, "stale/2", "c.beam && !c.figure[0]")
        assert (card["text"], card["figure"]) == ([], [False, "Create a figure from the displayed result"]), card
        # the old attempt again: its record as it was, its own bench, no beam of the new run
        card = _card(page, "stale/1", "c.text.length === 2")
        assert card["text"] == [_STALE, "Run a2 of the same version has a current result."], card
        assert (card["command"], card["beam"], card["figure"]) == (None, False, [True, _STALE]), card
        # standalone, no app runs it: no such button, and the recomputed run is one press away
        assert (card["host"], card["show"]) == (None, "Show a2"), card
        page.click(".f-help button.f-show")
        page.wait_for_function("() => window.__live.show.attemptKey === 'stale/2'", timeout=10000)
        card = _card(page, "stale/1", "c.text.length === 2")
        assert {path.name: path.read_bytes() for path in old_run.iterdir() if path.is_file()} == record
        # a recomputation that fails has no beam, and none of another case's either
        failed = vb._LiveAttempt(channel, "taken", project, run_dir=tmp_path / "failed", project_sha256=_sha256(project))
        failed.end(4, run_dir=tmp_path / "failed")
        vb._wait_atts(page, "A['taken/2'] && A['taken/2'].status === 'failed'")
        card = _card(page, "taken/2")
        assert (card["beam"], card["figure"][0], card["text"]) == (False, True, []), card

        # a result that is still being checked: said once it takes longer than a moment
        page.evaluate("() => { const a = window.__live.live.atts['taken/1']; a.resultState = 'pending'; }")
        card = _card(page, "taken/1", "c.text.length")
        assert (card["text"], card["command"], card["figure"]) == ([_PENDING], None, [True, _PENDING]), card
        assert not errors, errors


def test_a_view_that_will_never_come_is_named_at_once(browser, tmp_path):
    """An attempt whose recorded Project no viewer can show is ``not-current`` with that reason and offers no command
    that would fail again; one with no Project left says so. Both within a few seconds, on the page's clock, not after
    the page's own wait."""
    channel = tmp_path / "channel"
    blank = tmp_path / "blank.json"
    blank.write_text('{"schema": "something.else"}', encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    (run / "project.json").write_bytes(blank.read_bytes())
    (run / "manifest.json").write_text(json.dumps({"files": [{"role": "project", "sha256": _sha256(blank)}]}), encoding="utf-8")
    unread = vb._LiveAttempt(channel, "blank", blank, title="Blank", run_dir=run, project_sha256=_sha256(blank))
    unread.end(0, run_dir=run, manifest=True)
    gone = vb._live_project(tmp_path / "gone.json", 0.001)
    lost = vb._LiveAttempt(channel, "gone", gone, title="Gone", run_dir=tmp_path / "none", project_sha256=_sha256(gone))
    lost.end(0)
    gone.unlink()
    (channel / "designs" / "gone" / "versions" / "v1.project.json").unlink()
    note = """([k, words]) => { const L = window.__live, v = L.show.view, n = document.getElementById('note').textContent;
      return L.show.attemptKey === k && n.includes(words) && {waited: L.now() - v.since, hold:
        document.getElementById('curtain').classList.contains('hold')}; }"""
    with vb._live_server(channel) as server:
        page, errors = vb._live_page(browser, server.url + "?camera=wide")
        vb._wait_atts(page, "A['blank/1'] && A['blank/1'].resultState === 'not-current' && A['gone/1']")
        for key, words in (("blank/1", "its Project cannot be shown"), ("gone/1", "its Project is no longer available")):
            page.evaluate("k => window.__live.pin(k)", key)
            shown = page.wait_for_function(note, arg=[key, words], timeout=20000).json_value()
            assert shown["waited"] < 8 and not shown["hold"], (key, shown)
        page.evaluate("() => window.__live.pin('blank/1')")
        page.wait_for_function("() => document.querySelectorAll('.f-help p').length === 2", timeout=10000)
        card = page.evaluate(_CARD_JS)
        assert card["text"] == ["The old result did not pass the current check, so its beam is not shown. "
                                "Reason: the recorded file is not an OS Optics Project.",
                                "Correct the Project, then run it again."], card
        assert (card["command"], card["button"]) == (None, None), card
        assert not errors, errors


def test_the_command_is_reachable_and_copied_in_the_workbench(browser, tmp_path):
    """In the workbench's frames, which may not write to the clipboard, the whole help can be read, the button reached
    by scrolling the result, and the command copied as a selection."""
    channel = tmp_path / "ws" / "channel"
    project = vb._live_project(tmp_path / "ws" / "lens.json", 0.001)
    _stale(channel, project, tmp_path / "ws" / "old")
    shots = ws._shots(tmp_path)
    with ws._viewer(channel) as (server, identity), ws._workbench(server.url) as port:
        s = ws._Session(browser, port, server, identity, size=ws._SIZES[0], theme="light", locale="zh-CN", shots=shots)
        s.frame.wait_for_function("() => { const a = window.__live.live.atts['stale/1']; "
                                  "return a && a.resultState === 'not-current'; }", timeout=30000)
        for size in ws._SIZES:
            s.resize(size)
            s.frame.evaluate("() => window.__live.hold('stale')")
            s.frame.wait_for_function("() => { const m = window.__live.stage.model; return m && m.owner === 'stale'; }",
                                      timeout=30000)
            # (an embedded page stays hidden until the host's theme and language are there, then draws the card again)
            s.frame.wait_for_function("""() => { const b = document.querySelector('.f-help button.f-copy');
              if (!b || getComputedStyle(b).visibility !== 'visible' || b !== window.__helpButton) {
                window.__helpButton = b; window.__helpSince = performance.now(); return false; }
              return performance.now() - window.__helpSince > 500; }""", timeout=20000, polling=100)
            button = s.frame.locator(".f-help button.f-copy")
            button.scroll_into_view_if_needed(timeout=5000)
            s.shot(f"recovery-{size[0]}")
            button.click(timeout=5000)
            s.frame.wait_for_function("() => document.querySelector('.f-help button.f-copy').textContent === '已复制'",
                                      timeout=5000)
            fits = s.frame.evaluate("""() => { const f = document.querySelector('.f-help'),
              r = document.getElementById('results'); return [f.scrollWidth <= f.clientWidth, r.scrollWidth <= r.clientWidth]; }""")
            assert fits == [True, True], (size, fits)
        assert not s.errors, s.errors
        s.close()


def _host_asks(s) -> list[dict]:
    """The recompute requests the framed page sent the stand-in workbench."""
    return s.page.evaluate("() => window.__msgs.filter(m => m.fromViewer && m.data.type === 'os-optics.recompute')"
                           ".map(m => m.data)")


def test_a_workbench_that_runs_recomputations_is_asked_and_its_answer_shown(browser, tmp_path):
    """A workbench whose challenge lists the action is offered "Recompute in the app" beside the command: the press sends
    it the very arguments of the command shown, its refusal is said with the next step (the command stays), and a
    started recomputation closes the button until the new run, a record of its own, has a current result and is one
    press away; the Figure entry opens for the new run only. A host that asks the viewer to confirm first is waited
    for, and a new challenge by it meanwhile keeps the request (#364)."""
    channel = tmp_path / "ws" / "channel"
    project = vb._live_project(tmp_path / "ws" / "lens.json", 0.001)
    _stale(channel, project, tmp_path / "ws" / "old")
    shots = ws._shots(tmp_path)
    with ws._viewer(channel) as (server, identity), ws._workbench(server.url) as port:
        s = ws._Session(browser, port, server, identity, size=ws._SIZES[0], theme="dark", locale="en", shots=shots)
        assert "recompute" in s.ready["capabilities"], s.ready
        frame = s.frame
        frame.wait_for_function("() => { const a = window.__live.live.atts['stale/1']; "
                                "return a && a.resultState === 'not-current'; }", timeout=30000)
        # this host runs no recomputation: the command alone
        card = _card(frame, "stale/1", "c.button")
        assert (card["host"], card["text"][1]) == (None, _RECOMPUTE), card
        s.page.evaluate("m => window.toViewer(m)", {**vb._challenge(vb._nonce(), identity), "actions": ["recompute"]})
        s.page.wait_for_function("() => window.__msgs.filter(m => m.fromViewer && m.data.type === 'os-optics.ready')"
                                 ".length === 2", timeout=10000)
        card = _card(frame, "stale/1", "c.host && c.button")
        assert card["host"] == [False, None, None], card
        assert card["text"][1] == ("Recompute to see the beam and make a figure: in the app, or with this command in a "
                                   "terminal or from your assistant. It makes a new run and keeps this record."), card
        frame.click(".f-help button.f-host")
        s.page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.recompute')",
                                 timeout=10000)
        (ask,) = _host_asks(s)
        assert (ask["attempt"], ask["case"], ask["argv"]) == ("stale/1", "stale", shlex.split(card["command"])[1:]), ask
        assert ask["argv"][:2] == ["live", "run"] and ask["run_dir"] in ask["argv"], ask
        # refused: the reason and the next step, the button open again, the command still there
        s.send({"type": "os-optics.recompute.status", "request_id": ask["request_id"], "state": "refused",
                "reason": "WORKSPACE_READ_ONLY", "message": "This workspace is open read-only."})
        # (waited for by the button open again: the closed card of the ask, "Asking the app to recompute…", is already
        # drawn when the answer comes, and its words alone would hold before the card is drawn again)
        card = _card(frame, "stale/1", "c.host && c.host[0] === false && c.host[1]")
        assert card["host"] == [False, "The app may not write to this workspace, so it cannot start a new run here. "
                                       "Copy the command and run it where the workspace can be written.",
                                "This workspace is open read-only."], card
        assert card["button"] == "Copy command", card
        s.shot("recompute-refused")
        # asked again and started: the button closed while the host runs it, as the host would (its own Kit, no shell)
        frame.click(".f-help button.f-host")
        s.page.wait_for_function("() => window.__msgs.filter(m => m.fromViewer && m.data.type === 'os-optics.recompute')"
                                 ".length === 2", timeout=10000)
        ask = _host_asks(s)[1]
        card = _card(frame, "stale/1", "c.host && c.host[0]")
        assert card["host"] == [True, "Asking the app to recompute…", None], card
        # the workbench asks the viewer to confirm first: the card waits for it, the button closed (#364)
        s.send({"type": "os-optics.recompute.status", "request_id": ask["request_id"], "state": "confirming"})
        card = _card(frame, "stale/1", "c.host && c.host[1] === 'Confirm the recomputation in the app to start it.'")
        assert card["host"][0] is True, card
        # and challenges again while its dialog is open: the request stays, and its answers are still taken
        s.page.evaluate("m => window.toViewer(m)", {**vb._challenge(vb._nonce(), identity), "actions": ["recompute"]})
        s.page.wait_for_function("() => window.__msgs.filter(m => m.fromViewer && m.data.type === 'os-optics.ready')"
                                 ".length === 3", timeout=10000)
        s.send({"type": "os-optics.recompute.status", "request_id": ask["request_id"], "state": "started"})
        # (the card is drawn again on the next frame: waited for by its words, as the closed button held before too)
        card = _card(frame, "stale/1", "c.host && c.host[1] && c.host[1].startsWith('The app is recomputing.')")
        assert card["host"][0] is True, card
        done = subprocess.run([sys.executable, *KIT, *ask["argv"]], capture_output=True, text=True, timeout=300)
        assert done.returncode in (0, 1, 2, 3), done.stderr
        s.send({"type": "os-optics.recompute.status", "request_id": ask["request_id"], "state": "finished"})
        vb._wait_atts(frame, "A['stale/2'] && L.isCurrent(A['stale/2']) && A['stale/2'].landed", 60000)
        # (by its words too: the card drawn while a2's result was current but not yet landed already offers "Show a2",
        # and the one that names a2's result comes on the next frame)
        card = _card(frame, "stale/1", "c.show && c.text[1] === 'Run a2 of the same version has a current result.'")
        assert card["text"] == [_STALE, "Run a2 of the same version has a current result."], card
        assert (card["show"], card["host"], card["beam"], card["figure"][0]) == ("Show a2", None, False, True), card
        frame.click(".f-help button.f-show")
        card = _card(frame, "stale/2", "c.beam && !c.figure[0]")
        assert card["text"] == [], card
        assert not s.errors, s.errors
        s.close()
