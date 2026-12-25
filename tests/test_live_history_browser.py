"""Real-browser checks of the Live page's 04 history strip and the pulse between calls (live-history.js, live-panels.js).

A synthetic three-hour session (a script's evaluations in bursts, with a half-hour pause, its best improving; sixty
commands of an agent's lookups) beside one real ``live run``, at 420 and 1280 px, Dark and Light, English and Chinese
(a part of the combinations; ``OS_OPTICS_KIT_VIEWER_SWEEP=full`` visits them all):
  - the strip spans the whole session ("0 – 3.0 h"), its density counts every event, the run is a marker coloured by
    its targets, the best so far is a step line, the pause is shaded as waiting;
  - it lies on the instrument deck's top edge, clear of the columns, inside the page, and it is drawn;
  - hovering the run marker names the run, a click on it selects that attempt;
  - the pulse: "last call N s ago" while nothing runs, at rest after three minutes, gone while something runs, back
    after the next event; the seat of the last call says "last call".
Screenshots go to ``$OS_OPTICS_KIT_SCREENSHOT_DIR/history`` (else the test's own folder)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from pathlib import Path
import time

from tests import test_viewer_browser as vb

HOURS = 3.0
COMMANDS = 60
#: ((width, height), (language, theme) pairs) of the strip: the ordinary run has every pair once, two at each width
_STRIP_GRID = vb._sweep(
    (((1280, 800), (("en", "dark"), ("zh-CN", "light"))), ((420, 760), (("en", "light"), ("zh-CN", "dark")))),
    tuple((size, (("en", "dark"), ("zh-CN", "light"), ("en", "light"), ("zh-CN", "dark")))
          for size in ((1280, 800), (420, 760))))
#: ((theme, language), frames) of the workspace: the ordinary run has each frame, theme and language once
_FRAMES = (("pane-420", 1280, 792, 420, 1), ("full-1280", 1280, 792, 0, 1))
_FRAME_GRID = vb._sweep(((("dark", "en"), _FRAMES[:1]), (("light", "zh-CN"), _FRAMES[1:])),
                        ((("dark", "en"), _FRAMES), (("light", "zh-CN"), _FRAMES)))

_HIST_JS = "() => window.__live.history.debug()"
_LAYOUT_JS = """() => { const r = e => { const b = document.getElementById(e).getBoundingClientRect();
    return {l: b.left, t: b.top, r: b.right, b: b.bottom, w: b.width, h: b.height}; };
  const cv = document.getElementById('hist-cv'), g = cv.getContext('2d');
  const d = g.getImageData(0, 0, cv.width, cv.height).data; let ink = 0;
  for (let i = 3; i < d.length; i += 4) if (d[i] > 40) ink++;
  // The middle of this session is a pause. A fill closed diagonally back to the first burst paints across it.
  const gap = g.getImageData(Math.floor(cv.width / 2), Math.floor(cv.height * 0.78), 1, 1).data[3];
  const panels = [...document.querySelectorAll('#status .dp, #hist')].map(e => {
    const cs = getComputedStyle(e);
    return {shadow: cs.boxShadow, outline: parseFloat(cs.borderTopWidth), width: e.clientWidth, scroll: e.scrollWidth};
  });
  return {hist: r('hist'), plot: r('hist-cv'), label: r('hist-span'), stage: r('stage-cell'),
          status: r('status'), seats: r('seats'), results: r('results'), W: innerWidth, H: innerHeight, ink, gap, panels,
          span: document.getElementById('hist-span').textContent}; }"""
_NOTES_JS = """() => Array.from(document.querySelectorAll('.seat')).flatMap(s => Array.from(s.querySelectorAll('.run'))
  .filter(r => r.querySelector('.rn').textContent).map(r => { const n = r.querySelector('.rn');
    return {seat: s.querySelector('.seat-name').textContent, label: r.querySelector('.rl').textContent, text: n.textContent,
            shown: n.getBoundingClientRect().width, full: n.scrollWidth, title: r.title}; }))"""
_ROWS_JS = """() => Array.from(document.querySelectorAll('#cmdlog .lr')).map(r => ({verb: r.querySelector('.lv').getAttribute('data-verb'),
  x: r.querySelector('.lx').textContent, p: r.querySelector('.lp') ? r.querySelector('.lp').textContent : null}))"""
_OVER_JS = """() => Array.from(document.querySelectorAll('.seat.thinking')).map(s => {
  const w = s.querySelector('.seat-think').getBoundingClientRect(), a = s.querySelector('.seat-act'),
        b = a.getBoundingClientRect(), cs = getComputedStyle(a);
  const seen = cs.display !== 'none' && cs.visibility !== 'hidden' && b.width > 0 && a.textContent.trim() !== '';
  return {act: a.textContent, covers: seen && b.left < w.right && w.left < b.right && b.top < w.bottom && w.top < b.bottom};
})"""
_THINK_JS = """() => { const P = window.__live.panels, th = P.debug().thinking, el = document.querySelector('#status .think');
  const seats = Array.from(document.querySelectorAll('.seat')).filter(s => s.classList.contains('thinking'))
    .map(s => [s.querySelector('.seat-name').textContent, s.querySelector('.seat-think').textContent]);
  return {on: th.on, waiting: th.waiting, text: th.text, shown: !!el && el.classList.contains('on'),
          label: el ? el.textContent : null, seats: seats}; }"""


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _synthetic_session(channel: Path, now: float) -> dict:
    """A script's attempt over the last HOURS (bursts of records every ten minutes, none for half an hour in the middle,
    an ``evaluated`` record every 40 records with targets met rising to all four) and COMMANDS lookups."""
    from os_optics_kit.live import provider, registry
    from os_optics_kit.live.channel import END_SCHEMA

    case = "script-opt_asphere-3h"
    folder = channel / "designs" / case
    (folder / "attempts").mkdir(parents=True)
    start = now - HOURS * 3600
    (folder / "case.json").write_text(json.dumps({
        "schema": registry.CASE_SCHEMA, "schema_version": 1, "case_id": case, "title": "python opt_asphere.py",
        "created_at": _iso(start), "created_t": start, "activity": "script"}), encoding="utf-8")
    (folder / "attempts" / "1.json").write_text(json.dumps({
        "schema": registry.ATTEMPT_SCHEMA, "schema_version": 1, "case_id": case, "attempt": 1, "version_id": None,
        "label": "python opt_asphere.py", "activity": "script", "project": None, "run_dir": None,
        "started_at": _iso(start), "started_t": start, "pid": 1, "wrapper_pid": 1, "host": "elsewhere",
        "agent": "agent-a"}), encoding="utf-8")
    lines, seq, evaluations, best = [], 0, 0, None
    bursts = int(HOURS * 6)
    for b in range(bursts):
        if b in (8, 9, 10):  # a half-hour pause
            continue
        t0 = start + b * 600 + 5
        for i in range(480):  # two minutes at four a second
            seq += 1
            t = t0 + i * 0.25
            rec = {"event": "progress", "phase": "trace", "done": i, "unit": "paths"}
            if i % 40 == 39:
                evaluations += 1
                met = min(4, 1 + evaluations // 30)
                if best is None or met > best["targets"]["met"]:
                    best = {"status": "COMPLETED", "targets": {"declared": 4, "met": met, "unmet": 4 - met,
                                                               "indeterminate": 0}, "merit": None,
                            "evaluation": evaluations, "t": t}
                rec = {"event": "evaluated", "evaluations": evaluations, "status": "COMPLETED",
                       "targets": best["targets"], "merit": None, "best": best}
            lines.append(json.dumps({"seq": seq, "t": t, "rec": rec}))
    (folder / "attempts" / "events-1.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    end_t = start + (bursts - 1) * 600 + 300  # ten minutes ago, after its last burst
    (folder / "attempts" / "end-1.json").write_text(json.dumps({
        "schema": END_SCHEMA, "schema_version": 1, "case_id": case, "version_id": None, "attempt": 1, "exit_code": 0,
        "finished_at": _iso(end_t), "finished_t": end_t, "run_dir": None, "execution_outcome": None,
        "run_manifest": None, "events": seq}), encoding="utf-8")
    # a second script that never asked for the requirements: its targets were declared, none assessed
    free, t1 = "script-opt_free-3h", now - 90  # (newer than the lookups: its 01 row is among the newest)
    (channel / "designs" / free / "attempts").mkdir(parents=True)
    (channel / "designs" / free / "case.json").write_text(json.dumps({
        "schema": registry.CASE_SCHEMA, "schema_version": 1, "case_id": free, "title": "python opt_free.py",
        "created_at": _iso(t1), "created_t": t1, "activity": "script"}), encoding="utf-8")
    (channel / "designs" / free / "attempts" / "1.json").write_text(json.dumps({
        "schema": registry.ATTEMPT_SCHEMA, "schema_version": 1, "case_id": free, "attempt": 1, "version_id": None,
        "label": "python opt_free.py", "activity": "script", "project": None, "run_dir": None,
        "started_at": _iso(t1), "started_t": t1, "pid": 2, "wrapper_pid": 2, "host": "elsewhere",
        "agent": "agent-a"}), encoding="utf-8")
    unassessed = {"declared": 4, "met": 0, "unmet": 0, "indeterminate": 0}
    (channel / "designs" / free / "attempts" / "events-1.jsonl").write_text("".join(
        json.dumps({"seq": k + 1, "t": t1 + k, "rec": {"event": "evaluated", "evaluations": k + 1, "status": "COMPLETED",
                                                      "targets": unassessed, "merit": None, "best": None}}) + "\n"
        for k in range(3)), encoding="utf-8")
    (channel / "designs" / free / "attempts" / "end-1.json").write_text(json.dumps({
        "schema": END_SCHEMA, "schema_version": 1, "case_id": free, "version_id": None, "attempt": 1, "exit_code": 0,
        "finished_at": _iso(t1 + 5), "finished_t": t1 + 5, "run_dir": None, "execution_outcome": None,
        "run_manifest": None, "events": 3}), encoding="utf-8")
    with open(channel / provider.COMMANDS_FILE, "w", encoding="utf-8") as handle:
        for k in range(COMMANDS):
            t = start + 30 + k * (HOURS * 3600 - 600) / COMMANDS
            handle.write(json.dumps({"schema": provider.COMMAND_SCHEMA, "t": t, "label": "os-optics schema project",
                                     "argv": ["schema", "project"], "exit_code": 0, "duration_s": 0.4}) + "\n")
    return {"records": seq, "start": start, "end": end_t}


def test_the_history_strip_shows_the_whole_session_and_the_pulse_the_gaps(tmp_path):
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = vb._screenshot_dir(tmp_path) / "history"
    shots.mkdir(parents=True, exist_ok=True)
    channel = tmp_path / "channel"
    channel.mkdir()
    session = _synthetic_session(channel, time.time())
    vb._live_run(channel, vb._live_project(tmp_path / "w1" / "lens.json", 0.001), tmp_path / "run-l1", case="lens",
                 case_title="Lens relay", agent="agent-b")
    with vb._live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._live_page(browser, server.url + "?camera=wide", width=1280, height=800)
            vb._wait_atts(page, "A['lens/1'] && L.isCurrent(A['lens/1']) && A['script-opt_asphere-3h/1']")
            page.wait_for_function("() => window.__live.history.debug().events > 0", timeout=20000)
            for (width, height), pairs in _STRIP_GRID:
                page.set_viewport_size({"width": width, "height": height})
                for lang, theme in pairs:
                    page.evaluate("([l, t]) => { window.OSOPrefs.locale.set(l); window.OSOPrefs.theme.set(t); }",
                                  [lang, theme])
                    page.wait_for_timeout(1300)  # the strip redraws about once a second
                    where = f"{width} {lang} {theme}"
                    h = page.evaluate(_HIST_JS)
                    lay = page.evaluate(_LAYOUT_JS)
                    assert h["visible"], (where, h)
                    assert abs(h["span"] - HOURS * 3600) < 120, (where, h["span"])
                    assert lay["span"] == "0 – 3.0 h", (where, lay["span"])
                    # every event: the script's start, records and end; the run's; the commands
                    assert h["events"] >= session["records"] + 2 + COMMANDS, (where, h["events"])
                    assert h["commands"] == COMMANDS
                    runs = [m for m in h["marks"] if m["kind"] == "run"]
                    assert [m["key"] for m in runs] == ["lens/1"] and runs[0]["tone"] in ("met", "unmet"), runs
                    assert h["lineKind"] == "targets" and h["line"][-1][1] == 1.0 and len(h["line"]) >= 3, h["line"]
                    assert min(v for _t, v in h["line"]) > 0, h["line"]  # (targets not assessed are no "0 of 4")
                    assert h["waiting"] >= 1, (where, h["gaps"])  # the half-hour pause
                    # on the deck's top edge, clear of the columns, inside the page, drawn
                    assert lay["status"]["t"] - 2 <= lay["hist"]["b"] <= lay["status"]["t"] + 1, (where, lay)
                    assert lay["hist"]["t"] >= max(lay["seats"]["b"], lay["results"]["b"]) - 1, (where, lay)
                    assert 0 <= lay["hist"]["l"] and lay["hist"]["r"] <= lay["W"] and lay["hist"]["b"] <= lay["H"], lay
                    assert 40 <= lay["hist"]["h"] <= 48 and lay["ink"] > 100, (where, lay)
                    assert lay["plot"]["r"] < lay["label"]["l"] < lay["label"]["r"] <= lay["hist"]["r"], (where, lay)
                    if width >= 1280:
                        assert lay["gap"] < 35, (where, lay["gap"])
                    assert all(p["width"] > 0 and p["scroll"] <= p["width"] + 1 for p in lay["panels"]), (where, lay)
                    if theme == "light":
                        assert all(p["shadow"] == "none" and not p["outline"] for p in lay["panels"]), (where, lay)
                    names = page.evaluate("() => window.__live.panels.traceNames")
                    assert len(names) == 3 and all(n["whole"] and n["within"] for n in names), (where, names)
                    # the activity is a smoothed curve over time slots of about 5 px, not one column per pixel
                    assert h["bins"]["n"] == max(24, min(320, int(h["width"] / 5 + 0.5))), (where, h["bins"], h["width"])
                    page.screenshot(path=str(shots / f"history-{width}-{lang.split('-')[0]}-{theme}.png"))
            # hover and click: the run's marker
            page.set_viewport_size({"width": 1280, "height": 800})
            page.evaluate("() => window.OSOPrefs.locale.set('en')")
            page.wait_for_timeout(1300)
            h = page.evaluate(_HIST_JS)
            [hit] = [x for x in h["hits"] if x["kind"] == "run"]
            tip = page.evaluate("x => window.__live.history.tipAt(x)", hit["x"])
            assert "run v1" in tip and "targets met" in tip or "run v1" in tip, tip
            box = page.locator("#hist-cv").bounding_box()
            page.mouse.move(box["x"] + hit["x"], box["y"] + box["height"] / 2)
            page.wait_for_function("() => !document.getElementById('hist-tip').hidden", timeout=3000)
            assert "run v1" in page.locator("#hist-tip").text_content()
            page.mouse.click(box["x"] + hit["x"], box["y"] + box["height"] / 2)
            page.wait_for_function("() => window.__live.show.pinned === 'lens/1'", timeout=5000)
            page.evaluate("() => window.__live.auto()")
            # the script's row: its evaluations and its best so far, readable whole (the seat names the script: the
            # row does not repeat it); a script that assessed no target is no "best 0/4": its count, and its tooltip
            # says why there is no best
            notes = page.evaluate(_NOTES_JS)
            [note] = [n for n in notes if n["text"].endswith(" evaluations · best 4/4")] or [notes]
            assert note["label"] == "" and note["shown"] >= note["full"] - 1 and note["shown"] > 40, notes
            [free] = [n for n in notes if n["seat"] == "python opt_free.py"] or [notes]
            assert free["text"] == "3 evaluations" and free["shown"] >= free["full"] - 1, notes
            assert "3 evaluations · targets not assessed" in free["title"], notes
            page.evaluate("() => window.OSOPrefs.locale.set('zh-CN')")
            page.wait_for_timeout(400)
            assert any("3 次评估 · 目标未评估" in n["title"] for n in page.evaluate(_NOTES_JS))
            page.evaluate("() => window.OSOPrefs.locale.set('en')")
            page.wait_for_timeout(400)
            # 01 after the page's load: the scripts as SCRIPT rows naming no Project; 03 counts the lookups too
            rows = page.evaluate(_ROWS_JS)
            assert {"verb": "script", "x": "python opt_free.py", "p": None} in rows, rows
            assert page.evaluate("() => window.__live.panels.debug().deck.commands") >= COMMANDS + 3

            # the pulse: nothing runs, the last event a few seconds ago
            page.wait_for_function("() => window.__live.panels.debug().thinking.on", timeout=15000)
            th = page.evaluate(_THINK_JS)
            assert th["shown"] and re.fullmatch(r"last call \d+ s ago", th["label"]), th
            assert th["seats"] == [["Lens relay", "last call"]], th  # the run was the last call
            page.evaluate("() => window.OSOPrefs.locale.set('zh-CN')")
            page.wait_for_timeout(400)
            assert re.fullmatch(r"上次调用 \d+ 秒前", page.evaluate(_THINK_JS)["label"]), page.evaluate(_THINK_JS)
            page.evaluate("() => window.__live.advance(200)")
            page.wait_for_timeout(500)
            th = page.evaluate(_THINK_JS)
            assert th["waiting"] and re.fullmatch(r"上次调用 \d 分钟前", th["label"]), th
            assert th["seats"] == [["Lens relay", "上次调用"]], th
            page.evaluate("() => window.OSOPrefs.locale.set('en')")
            # an attempt running: no pulse
            gamma = vb._LiveAttempt(channel, "gamma", vb._live_project(tmp_path / "w3" / "gamma.json", 0.003),
                                    title="Gamma", agent="agent-c")
            try:
                vb._wait_atts(page, "A['gamma/1'] && L.isRunning(A['gamma/1'])")
                page.wait_for_function("() => !window.__live.panels.debug().thinking.on", timeout=5000)
                assert not page.evaluate(_THINK_JS)["shown"]
                gamma.progress(1)
                gamma.end(0)
            finally:
                gamma.stop()
            # after its end, a new gap, on its seat
            page.wait_for_function("() => { const t = window.__live.panels.debug().thinking; "
                                   "return t.on && !t.waiting; }", timeout=15000)
            assert page.evaluate(_THINK_JS)["seats"] == [["Gamma", "last call"]]
            cut = page.evaluate("""() => { const S = document.querySelector('.seat.thinking');
              return ['.seat-name', '.seat-think'].filter(q => { const e = S.querySelector(q); return e.scrollWidth > e.clientWidth; }); }""")
            assert cut == []  # the agent's name gives way first
            # a command is an event too: it ends the gap at once (the next one starts from it)
            from os_optics_kit.live import provider

            provider.record_command(channel, "os-optics catalog list", ["catalog", "list"], 0, 0.2, folder=tmp_path)
            page.wait_for_function("() => document.querySelector('#cmdlog .lr.cmd .lx') && "
                                   "document.querySelector('#cmdlog .lr.cmd .lx').textContent === 'os-optics catalog list'",
                                   timeout=10000)
            page.wait_for_function("() => window.__live.history.debug().commands === %d" % (COMMANDS + 1), timeout=5000)
            page.wait_for_function("() => window.__live.panels.debug().deck.commands >= %d" % (COMMANDS + 5), timeout=5000)
            page.screenshot(path=str(shots / "pulse-1280-en.png"))
            # once the agent has stopped: two hours later the axis has not grown (it ends three minutes after the last
            # event), the idle time is the label's, and no now line is drawn
            before = page.evaluate(_HIST_JS)
            assert before["idle"] == 0, before["label"]
            page.evaluate("() => window.__live.advance(7200)")
            page.wait_for_timeout(1300)
            after = page.evaluate(_HIST_JS)
            assert after["idle"] >= 7200 - 5, after["label"]
            assert abs(after["span"] - before["span"]) <= 200, (before["span"], after["span"])
            assert re.match(r"0 – 3\.[01] h · idle 2\.0 h$", after["label"]), after["label"]
            page.evaluate("() => window.OSOPrefs.locale.set('zh-CN')")
            page.wait_for_timeout(1300)
            assert "空闲 2.0 h" in page.evaluate(_HIST_JS)["label"]
            page.set_viewport_size({"width": 420, "height": 760})
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            lay = page.evaluate(_LAYOUT_JS)
            assert lay["plot"]["w"] > 120 and lay["plot"]["r"] < lay["label"]["l"], lay
            page.screenshot(path=str(shots / "history-idle-420-zh.png"))
            page.evaluate("() => window.OSOPrefs.locale.set('en')")
            assert not errors, errors
        finally:
            browser.close()


def test_result_labels_follow_the_language_but_case_titles_do_not(tmp_path):
    """A run without targets returns an outcome, one with targets a score. In the log and on the seat, localize
    only those two generated labels, even if a case is named exactly like the outcome or score."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    channel.mkdir()
    project = vb._live_project(tmp_path / "plain" / "project.json", 0.001)
    doc = json.loads(project.read_text(encoding="utf-8"))
    doc["targets"] = []
    project.write_text(json.dumps(doc), encoding="utf-8")
    vb._live_run(channel, project, tmp_path / "run-plain", case="plain", case_title="completed")
    vb._live_run(channel, vb.ROOT / "cases/detector-measurements/project.json", tmp_path / "run-scored",
                 case="scored", case_title="4/4 met")
    with vb._live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._live_page(browser, server.url + "?camera=wide", width=1030, height=800)
            page.evaluate("() => window.OSOPrefs.locale.set('zh-CN')")
            page.wait_for_function("""() => document.querySelectorAll('.lr.result').length === 2
                                      && document.querySelectorAll('.seat-act.met, .seat-act.neutral').length === 2""",
                                   timeout=30000)
            for locale, expected in (("zh-CN", ["4/4 达标", "已完成"]), ("en", ["4/4 met", "completed"])):
                page.evaluate("l => window.OSOPrefs.locale.set(l)", locale)
                assert sorted(page.locator(".lr.result .lx").all_text_contents()) == expected
                assert sorted(page.locator(".seat-act .t").all_text_contents()) == expected
                assert sorted(page.locator(".lr.result .ls").all_text_contents()) == ["4/4 met", "completed"]
                assert page.locator(".lr.result .lx").evaluate_all(
                    "els => els.every(e => e.scrollWidth <= e.clientWidth + 1 && getComputedStyle(e).clipPath === 'none')")
            assert not errors, errors
        finally:
            browser.close()


def test_workspace_shows_history_only_with_diagnostics_and_restores_the_full_stage(tmp_path):
    """The stage reaches the bottom of a wide frame or the narrow result strip. Diagnostics opens the whole session
    with the other instruments, including its clickable run. Closing restores the stage and its camera bounds."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from tests import test_live_workspace_browser as wb

    shots = vb._screenshot_dir(tmp_path) / "history"
    shots.mkdir(parents=True, exist_ok=True)
    channel = tmp_path / "ws" / "channel"
    channel.mkdir(parents=True)
    _synthetic_session(channel, time.time())
    vb._live_run(channel, vb._live_project(tmp_path / "w1" / "lens.json", 0.001), tmp_path / "run-l1", case="lens",
                 case_title="Lens relay", agent="agent-b")
    with wb._viewer(channel) as (server, instance_id), wb._workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for (theme, locale), sizes in _FRAME_GRID:
                s = wb._Session(browser, port, server, instance_id, size=sizes[0], theme=theme, locale=locale,
                                shots=shots)
                for size in sizes:
                    s.resize(size)
                    vb._wait_atts(s.frame, "A['lens/1'] && L.isCurrent(A['lens/1']) && A['script-opt_asphere-3h/1']")
                    s.settle("lens")
                    where = f"{size[0]} {theme} {locale}"
                    closed = s.state()
                    assert closed["layout"] == "workspace" and not closed["ws"]["diagnostics"]
                    assert not closed["deck"] and not s.frame.evaluate(_HIST_JS)["visible"], where
                    stage = closed["regions"]["stage"]
                    bottom = closed["regions"]["results"]["y0"] if size[3] else closed["H"]
                    assert abs(stage["y1"] - bottom) <= 1, (where, stage, bottom)
                    s.shot(f"workspace-{size[0]}-{locale.split('-')[0]}-{theme}")

                    s.frame.click("#diagbtn")
                    s.frame.wait_for_function("() => window.__live.history.debug().hits?.some(m => m.kind === 'run')",
                                              timeout=5000)
                    s.settle(None)
                    h = s.frame.evaluate(_HIST_JS)
                    lay = s.frame.evaluate(_LAYOUT_JS)
                    assert h["visible"] and abs(h["span"] - HOURS * 3600) < 120, (where, h)
                    assert lay["stage"]["b"] < stage["y1"] and lay["status"]["h"] > 0, (where, lay)
                    assert abs(lay["hist"]["t"] - lay["stage"]["b"]) <= 1, (where, lay)
                    assert abs(lay["hist"]["b"] - lay["status"]["t"]) <= 1, (where, lay)
                    assert lay["plot"]["h"] >= 30 and lay["plot"]["r"] < lay["label"]["l"], (where, lay)
                    assert lay["hist"]["l"] >= -0.5 and lay["hist"]["r"] <= lay["W"] + 0.5, (where, lay)
                    assert lay["hist"]["b"] <= lay["H"] + 0.5 and lay["ink"] > 200, (where, lay)
                    assert lay["span"] == "0 – 3.0 h", (where, lay["span"])
                    s.shot(f"workspace-{size[0]}-diagnostics-{locale.split('-')[0]}-{theme}")
                    [run] = [m for m in h["hits"] if m["kind"] == "run"]
                    s.frame.locator("#hist-cv").click(position={"x": run["x"], "y": 8})
                    s.frame.wait_for_function("() => window.__live.show.pinned === 'lens/1'", timeout=5000)
                    s.frame.evaluate("() => window.__live.auto()")
                    s.frame.click("#diagbtn")
                    s.settle("lens")
                    restored = s.state()
                    assert not s.frame.evaluate(_HIST_JS)["visible"] and not restored["deck"], where
                    assert restored["regions"]["stage"] == stage and restored["safe"] == closed["safe"], where
                    # the script's note on its seat row, whole
                    notes = [n for n in s.frame.evaluate(_NOTES_JS) if n["seat"] == "python opt_asphere.py"]
                    assert notes and notes[0]["label"] == "" and notes[0]["shown"] >= notes[0]["full"] - 1, (where, notes)
                    # the seat word of the pulse never lies over the seat's action chip (RESULT, RUN)
                    s.frame.wait_for_function("() => document.querySelector('.seat.thinking .seat-think')", timeout=15000)
                    over = s.frame.evaluate(_OVER_JS)
                    assert over and not any(o["covers"] for o in over), (where, over)
                assert not s.errors, s.errors
                s.close()
        finally:
            browser.close()


def _short_script(channel: Path, now: float) -> None:
    """One finished script with a short name (``python opt.py``), 120 evaluations, best 3/4: alone, its seat name is
    all that sizes the workspace's seats column."""
    from os_optics_kit.live import registry
    from os_optics_kit.live.channel import END_SCHEMA

    case, start = "script-opt-short", now - 300
    folder = channel / "designs" / case
    (folder / "attempts").mkdir(parents=True)
    (folder / "case.json").write_text(json.dumps({
        "schema": registry.CASE_SCHEMA, "schema_version": 1, "case_id": case, "title": "python opt.py",
        "created_at": _iso(start), "created_t": start, "activity": "script"}), encoding="utf-8")
    (folder / "attempts" / "1.json").write_text(json.dumps({
        "schema": registry.ATTEMPT_SCHEMA, "schema_version": 1, "case_id": case, "attempt": 1, "version_id": None,
        "label": "python opt.py", "activity": "script", "project": None, "run_dir": None,
        "started_at": _iso(start), "started_t": start, "pid": 3, "wrapper_pid": 3, "host": "elsewhere",
        "agent": "agent-a"}), encoding="utf-8")
    lines, best = [], None
    for k in range(120):
        met = min(3, 1 + k // 40)
        targets = {"declared": 4, "met": met, "unmet": 4 - met, "indeterminate": 0}
        if best is None or met > best["targets"]["met"]:
            best = {"status": "COMPLETED", "targets": targets, "merit": None, "evaluation": k + 1, "t": start + k}
        lines.append(json.dumps({"seq": k + 1, "t": start + k, "rec": {
            "event": "evaluated", "evaluations": k + 1, "status": "COMPLETED", "targets": targets, "merit": None,
            "best": best}}))
    (folder / "attempts" / "events-1.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    end_t = start + 125
    (folder / "attempts" / "end-1.json").write_text(json.dumps({
        "schema": END_SCHEMA, "schema_version": 1, "case_id": case, "version_id": None, "attempt": 1, "exit_code": 0,
        "finished_at": _iso(end_t), "finished_t": end_t, "run_dir": None, "execution_outcome": None,
        "run_manifest": None, "events": 120}), encoding="utf-8")


_NOTE_BOX_JS = """() => Array.from(document.querySelectorAll('.seat .run.script .rn')).filter(n => n.textContent).map(n => {
  const b = n.getBoundingClientRect(), s = document.querySelector('.seats').getBoundingClientRect();
  return {text: n.textContent, shown: b.width, full: n.scrollWidth, h: n.clientHeight, hfull: n.scrollHeight,
          inside: b.left >= s.left - 0.5 && b.right <= s.right + 0.5}; })"""


def test_a_short_named_scripts_note_reads_whole_in_the_workspace(tmp_path):
    """Embedded, with one short-named script alone (its name sizes the seats column): the row's note, count and best,
    reads whole at a 420 px pane and a 1280 px window, English and Chinese - it wraps inside the column, never cut."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from tests import test_live_workspace_browser as wb

    shots = vb._screenshot_dir(tmp_path) / "history"
    shots.mkdir(parents=True, exist_ok=True)
    channel = tmp_path / "ws" / "channel"
    channel.mkdir(parents=True)
    _short_script(channel, time.time())
    sizes = (("pane-420", 1280, 792, 420, 1), ("full-1280", 1280, 792, 0, 1))
    with wb._viewer(channel) as (server, instance_id), wb._workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for theme, locale in (("dark", "en"), ("light", "zh-CN")):
                s = wb._Session(browser, port, server, instance_id, size=sizes[0], theme=theme, locale=locale,
                                shots=shots)
                for size in sizes:
                    s.resize(size)
                    s.frame.wait_for_function(
                        "() => Array.from(document.querySelectorAll('.seat .run.script .rn'))"
                        ".some(n => n.textContent.includes('3/4'))", timeout=20000)
                    s.frame.wait_for_timeout(800)
                    where = f"{size[0]} {theme} {locale}"
                    [note] = s.frame.evaluate(_NOTE_BOX_JS) or [None]
                    assert note and "120" in note["text"] and "3/4" in note["text"], (where, note)
                    assert note["shown"] >= note["full"] - 1 and note["hfull"] <= note["h"] + 1, (where, note)
                    assert note["inside"], (where, note)
                    s.shot(f"workspace-short-script-{size[0]}-{locale.split('-')[0]}-{theme}")
                assert not s.errors, s.errors
                s.close()
        finally:
            browser.close()


_WORD_JS = """() => { const S = document.querySelector('.seat'), q = c => S.querySelector(c), box = e => e.getBoundingClientRect();
  const text = document.createRange(); text.selectNodeContents(q('.seat-name'));
  const n = box(q('.seat-name')), w = box(q('.seat-think')), run = box(q('.run')), dock = box(document.querySelector('.dock-seats'));
  return {thinking: S.classList.contains('thinking'), name: q('.seat-name').textContent, title: q('.seat-name').title,
          shown: Math.min(n.right, box(text).right), cut: n.width < box(text).width - 1 || q('.seat-name').scrollHeight > q('.seat-name').clientHeight + 1,
          word: q('.seat-think').textContent ? {left: w.left, right: w.right, top: w.top, bottom: w.bottom} : null,
          dock: dock.width, run: run.top}; }"""


def test_the_pulses_word_leaves_the_seat_name_readable_and_the_assistant_follows_the_language(tmp_path):
    """In a narrow workspace column the seat of the last call says so over the end of its first line: the name
    ends in an ellipsis before the word, whole again without it, and neither the column nor the rows below move. A
    command that names no agent is the assistant's, in the page's language, also after it changes."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.live import provider
    from tests import test_live_workspace_browser as wb

    shots = vb._screenshot_dir(tmp_path) / "history"
    shots.mkdir(parents=True, exist_ok=True)
    channel = tmp_path / "ws" / "channel"
    channel.mkdir(parents=True)
    now = time.time()
    _short_script(channel, now)
    attempt = channel / "designs" / "script-opt-short" / "attempts" / "1.json"   # (no agent beside the name)
    attempt.write_text(json.dumps({**json.loads(attempt.read_text(encoding="utf-8")), "agent": None}), encoding="utf-8")
    with open(channel / provider.COMMANDS_FILE, "w", encoding="utf-8") as handle:
        for k, agent in enumerate((None, "assistant", "agent-a")):   # (an agent may be called that: its name stays)
            handle.write(json.dumps({"schema": provider.COMMAND_SCHEMA, "t": now - 900 + k, "label": f"kit look {k}",
                                     "exit_code": 0, "duration_s": 0.2, **({"agent": agent} if agent else {})}) + "\n")
    with wb._viewer(channel) as (server, instance_id), wb._workbench(server.url) as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for theme, locale in (("dark", "en"), ("light", "zh-CN")):
                s = wb._Session(browser, port, server, instance_id, size=("full-1280", 1280, 792, 0, 1), theme=theme,
                                locale=locale, shots=shots)
                s.frame.wait_for_function("() => document.querySelector('.seat.thinking .run') "
                                          "&& document.querySelector('.dock-seats').clientWidth > 100", timeout=20000)
                s.frame.wait_for_timeout(400)
                on = s.frame.evaluate(_WORD_JS)
                assert on["word"] and on["shown"] <= on["word"]["left"] + 0.5, (locale, on)
                assert on["name"] == on["title"] == "python opt.py", (locale, on)
                s.shot(f"workspace-seat-word-{locale.split('-')[0]}-{theme}")
                # without the word (something runs again): the whole name, everything else where it was
                s.frame.evaluate("""() => { const P = window.__live.panels, was = P.ctx.lastActivity;
                                            P.ctx.lastActivity = () => ({...was(), busy: true}); }""")
                s.frame.wait_for_function("() => !document.querySelector('.seat.thinking')", timeout=5000)
                off = s.frame.evaluate(_WORD_JS)
                assert off["word"] is None and not off["cut"], (locale, off)
                assert off["shown"] > on["word"]["left"], (locale, "the word would lie over the name", on, off)
                assert abs(off["dock"] - on["dock"]) <= 0.5 and abs(off["run"] - on["run"]) <= 0.5, (locale, on, off)

                names = "() => [...document.querySelectorAll('#cmdlog .lr.cmd .ls')].map(e => e.textContent)"
                assert s.frame.evaluate(names) == ["agent-a", "assistant", "assistant" if locale == "en" else "助手"]
                other = "zh-CN" if locale == "en" else "en"
                s.host(theme, other)
                assert s.frame.evaluate(names) == ["agent-a", "assistant", "助手" if locale == "en" else "assistant"]
                assert not s.errors, s.errors
                s.close()
        finally:
            browser.close()
