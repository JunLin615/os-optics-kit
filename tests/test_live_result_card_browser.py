"""Real-browser checks of what the Live page says of a finished run's acceptance targets (live-panels.js resultMark).

Real runs, so that the hub's own summary is read: a run without declared targets, one with three of its four targets
met, one with all four, a run the Engine puts outside its model's scope (with and without targets) and one it leaves
undetermined with its target met. Each is read as the current result, as a pinned earlier one and as the earlier result
beside a running attempt, in the results card and in every short mark of the page."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from os_optics_kit.live.hub import compact_summary
from tests import test_viewer_browser as vb

DONE, UNSET, OUTSIDE = "Computation finished", "no acceptance target set", "Outside the model's scope"
UNTARGETED, EARLIER = f"{DONE} · {UNSET}", f"Earlier run finished · {UNSET}"

_CARD_JS = """() => { const f = document.querySelector('#results .feat'), t = s => { const e = f.querySelector(s); return e && e.textContent; };
  const color = e => e && getComputedStyle(e).color;
  return {mode: f.className, count: t('.f-score b:not(.paths)'), unit: t('.f-score .f-unit'), none: t('.f-none'),
          tone: color(f.querySelector('.f-score b, .f-none')), ticks: f.querySelectorAll('.f-ticks i').length,
          model: t('.f-model'), why: (f.querySelector('.f-model') || {}).title || null, spots: f.querySelectorAll('.cell').length,
          trail: Array.from(f.querySelectorAll('.f-trail .h')).map(h => [h.querySelector('b').textContent, color(h.querySelector('b')), h.title])}; }"""
#: the colours a mark must not have without targets, as the element's own surface resolves them
_TONES_JS = """() => ['--met', '--unmet'].map(v => { const e = document.createElement('i'); e.style.color = `var(${v})`;
  document.querySelector('#results .feat').appendChild(e); const c = getComputedStyle(e).color; e.remove(); return c; })"""
_MARKS_JS = """() => { const all = (s, m) => Array.from(document.querySelectorAll(s)).map(m), color = e => getComputedStyle(e).color;
  return {tabs: all('#tabs-track .tab', t => [t.querySelector('.label').textContent, t.querySelector('.st').textContent, color(t.querySelector('.st')), t.title]),
          rows: all('.seat .run', r => [r.closest('.seat').querySelector('.seat-name').textContent, r.querySelector('.rs').textContent, color(r.querySelector('.rs')), r.title]),
          recent: all('.recent .rrow', r => [r.querySelector('.rp').textContent, r.querySelector('b').textContent, color(r.querySelector('b')), r.title])}; }"""


def _project(path: Path, case: str, targets) -> Path:
    doc = json.loads((vb.ROOT / "cases" / case / "project.json").read_text(encoding="utf-8"))
    doc["targets"] = targets(doc["targets"])
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _unknown_loss_sheet(path: Path) -> Path:
    """Keep the waist measurable while bulk loss is unknown, independently of a stock lens's catalog."""
    doc = json.loads((vb.ROOT / "cases" / "cylindrical-light-sheet" / "project.json").read_text(encoding="utf-8"))
    del doc["model_materials"][0]["absorption_coefficient_per_mm"]
    doc["targets"] = [target for target in doc["targets"] if target["metric"] == "waist_radius_y_mm"]
    # Use the plane where this case also records its pupil spot diagram.
    doc["observations"] = [plane for plane in doc["observations"] if plane["observation_id"] == "nominal-focus"]
    doc["targets"][0]["observation_id"] = "nominal-focus"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _none(_targets):
    return []


def _partly(targets):
    return [{**targets[0], "target_value": 1.0}, *targets[1:]]


def test_the_summary_carries_the_engine_status_and_the_model_scope():
    execution = {"outcome": "COMPLETED", "engine_status": "OUT_OF_MODEL_SCOPE", "in_model_scope": False}
    said = compact_summary({"status": "ok", "snapshot": {"execution": execution, "targets": []}})
    assert said is not None and said["targets"] == []
    assert (said["execution_outcome"], said["engine_status"], said["in_model_scope"]) == ("COMPLETED", "OUT_OF_MODEL_SCOPE", False)
    # a preview has no run to speak of
    preview = compact_summary({"status": "ok", "snapshot": {"result_mode": "geometry_preview"}})
    assert preview is not None and preview["engine_status"] is None and preview["in_model_scope"] is None


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    """The Live page of the runs, one page for the module; the ``lens`` case's versions: no targets, 3/4, 4/4."""
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    root = tmp_path_factory.mktemp("result-card")
    channel = root / "channel"
    for case, title, source, targets in (
            ("wide", "Wide angle", "aspheric-lens", _none), ("asked", "Wide angle, asked", "aspheric-lens", list),
            ("sheet", "Light sheet", None, None), ("lens", "Lens", "detector-measurements", _none),
            ("lens", "Lens", "detector-measurements", _partly), ("lens", "Lens", "detector-measurements", list)):
        n = len(list(root.glob("w*")))
        path = root / f"w{n}" / "project.json"
        project = _unknown_loss_sheet(path) if source is None else _project(path, source, targets)
        vb._live_run(channel, project, root / f"run{n}", case=case, case_title=title)
    with vb._live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = vb._live_page(browser, server.url + "?camera=wide")
            vb._wait_atts(page, "['wide/1', 'asked/1', 'sheet/1', 'lens/1', 'lens/2', 'lens/3']"
                                ".every(k => L.isCurrent(A[k]) && A[k].landed)")
            yield page, channel, root
            assert not errors, errors
        finally:
            browser.close()


def _pinned(page, key: str) -> dict:
    page.evaluate("k => window.__live.pin(k)", key)
    page.wait_for_function("k => window.__live.show.attemptKey === k && window.__live.panels.debug().featMode === 'result' "
                           "&& window.__live.panels.debug().feat.startsWith(k + '|')", arg=key, timeout=15000)
    return page.evaluate(_CARD_JS)


def test_the_card_tells_a_finished_run_from_met_targets(results):
    page, _channel, _root = results
    met, unmet = page.evaluate(_TONES_JS)
    card = _pinned(page, "lens/1")
    assert (card["none"], card["count"], card["unit"], card["model"], card["ticks"]) == (UNTARGETED, None, None, None, 0), card
    assert card["tone"] not in (met, unmet) and "hist" in card["mode"], card
    card = _pinned(page, "lens/2")
    assert (card["count"], card["unit"], card["none"], card["tone"], card["ticks"]) == ("3/4", "met", None, unmet, 4), card
    # its parent's result beside it: computed, in neither tone
    [(mark, tone, title)] = card["trail"]
    assert mark == "done" and tone not in (met, unmet) and title.endswith(UNTARGETED), card
    card = _pinned(page, "lens/3")
    assert (card["count"], card["unit"], card["none"], card["tone"], card["model"]) == ("4/4", "met", None, met, None), card
    assert [row[0] for row in card["trail"]] == ["done", "3/4"] and card["trail"][1][1] == unmet, card


def test_the_model_scope_is_its_own_notice_and_the_light_stays(results):
    page, _channel, _root = results
    met, unmet = page.evaluate(_TONES_JS)
    card = _pinned(page, "wide/1")
    assert (card["none"], card["count"], card["model"]) == (UNTARGETED, None, OUTSIDE), card
    assert card["tone"] not in (met, unmet) and card["spots"] > 0 and "light paths" in card["why"], card
    page.wait_for_function("() => window.__live.show.model && window.__live.show.runKey !== null", timeout=15000)
    assert page.evaluate("() => window.__live.live.atts['wide/1'].snapshot.drawable_ray_count") > 0
    card = _pinned(page, "asked/1")
    assert (card["count"], card["none"], card["tone"], card["model"]) == ("6/9", None, unmet, OUTSIDE), card
    # met targets do not settle what the Engine left open, nor the reverse
    card = _pinned(page, "sheet/1")
    assert (card["count"], card["tone"], card["model"]) == ("1/1", met, "Engine status: undetermined"), card
    page.evaluate("() => window.OSOPrefs.locale.set('zh-CN')")
    try:
        assert _pinned(page, "sheet/1")["model"] == "引擎状态：待定"
        card = _pinned(page, "wide/1")
        assert (card["none"], card["model"]) == ("计算完成 · 未设验收目标", "超出模型适用范围"), card
    finally:
        page.evaluate("() => window.OSOPrefs.locale.set('en')")


def test_result_total_relabels_its_qualification_with_the_rest_of_the_page(results):
    page, _channel, _root = results
    _pinned(page, "sheet/1")
    # Read the summary in the same turn, before the next periodic statistics refresh.
    for lang, status in (("zh-CN", "引擎状态：待定"), ("en", "Engine status: undetermined")):
        title, spoken = page.evaluate("""lang => {
          window.OSOPrefs.locale.set(lang);
          const total = document.querySelector('.n-met b');
          return [total.title, total.getAttribute('aria-label')];
        }""", lang)
        assert status in title and status in spoken


def test_every_short_mark_without_targets_is_neutral(results):
    page, _channel, _root = results
    _pinned(page, "lens/3")
    met, unmet = page.evaluate(_TONES_JS)
    page.wait_for_function("() => document.querySelectorAll('.recent .rrow').length === 3", timeout=10000)
    marks = page.evaluate(_MARKS_JS)
    for place in ("tabs", "rows", "recent"):
        [(_, text, tone, title)] = [m for m in marks[place] if m[0] == "Wide angle"] or [marks]
        assert text == "done" and tone not in (met, unmet), (place, marks[place])
        assert UNTARGETED in title and OUTSIDE in title, (place, title)
        [(_, text, _tone, title)] = [m for m in marks[place] if m[0] == "Wide angle, asked"] or [marks]
        assert text == "6/9" and OUTSIDE in title and UNSET not in title, (place, marks[place])
    assert {m[1] for m in marks["tabs"]} == {"done", "6/9", "1/1", "4/4"}, marks
    # the version tree: each version's mark and its attempts' chips
    page.evaluate("() => document.querySelector('.tab.on').closest('.tabw').querySelector('.vt-toggle').click()")
    page.wait_for_function("() => document.querySelectorAll('#vtree .vt-row').length === 3", timeout=5000)
    tree = page.evaluate("""() => Array.from(document.querySelectorAll('#vtree .vt-row')).map(r => {
      const s = r.querySelector('.vt-score'), a = r.querySelector('.vt-att');
      return [s.textContent, s.className, a.textContent, a.className.split(' ')[1], a.title]; })""")
    page.keyboard.press("Escape")
    assert [(r[0], r[1].split()[-1], r[2], r[3]) for r in tree] == [
        ("done", "neutral", "a1 done", "neutral"), ("3/4", "unmet", "a2 3/4", "unmet"), ("4/4", "met", "a3 4/4", "met")], tree
    assert UNTARGETED in tree[0][4] and UNSET not in tree[2][4], tree
    # the history strip's words for the run
    said = page.evaluate("""() => { const h = window.__live.history, d = h.debug(); return d.hits.filter(x => x.kind === 'run')
      .map(x => h.tipAt(x.x)); }""")
    assert any(UNTARGETED in s for s in said) and not any("0/0" in s for s in said), said


#: every short mark of a case's count: its text, its words for a screen reader, its tooltip and how it is drawn; and
#: whether the qualification makes its tab wider
_NOTED_JS = """name => {
  const box = (s, n) => Array.from(document.querySelectorAll(s)).find(e => e.querySelector(n).textContent === name);
  const mark = (e, m) => { if (!e) return null; const x = e.querySelector(m), c = getComputedStyle(x);
    return {text: x.textContent, said: x.getAttribute('aria-label'), title: e.title, color: c.color, line: c.textDecorationLine + ' ' + c.textDecorationStyle}; };
  const tab = box('.tab', '.label'), wide = tab.offsetWidth, noted = tab.classList.contains('noted');
  const marks = {tab: mark(tab, '.st'), row: mark([...box('.seat', '.seat-name').querySelectorAll('.run')].pop(), '.rs'), recent: mark(box('.recent .rrow', '.rp'), 'b')};
  tab.classList.remove('noted'); const plain = tab.offsetWidth; tab.classList.toggle('noted', noted);
  return {widens: wide - plain, marks}; }"""


def test_a_count_the_engine_qualifies_does_not_read_as_a_plain_pass(results):
    page, _channel, _root = results
    _pinned(page, "lens/3")
    met, _unmet = page.evaluate(_TONES_JS)
    page.wait_for_function("() => document.querySelectorAll('.recent .rrow').length === 3", timeout=10000)
    for lang, undetermined, outside in (("en", "Engine status: undetermined", OUTSIDE), ("zh-CN", "引擎状态：待定", "超出模型适用范围")):
        page.evaluate("l => window.OSOPrefs.locale.set(l)", lang)
        try:
            page.wait_for_function("t => Array.from(document.querySelectorAll('.recent .rrow')).some(r => r.title.includes(t))", arg=undetermined, timeout=5000)
            plain = page.evaluate(_NOTED_JS, "Lens")["marks"]
            for name, count, words in (("Light sheet", "1/1", undetermined), ("Wide angle, asked", "6/9", outside)):
                got = page.evaluate(_NOTED_JS, name)
                assert got["widens"] == 0, (lang, got)
                for place in ("tab", "row", "recent"):
                    mark = got["marks"][place]
                    assert (mark["text"], mark["said"], mark["line"]) == (count, f"{count}, {words}", "underline dotted"), (lang, name, place, mark)
                    assert words in mark["title"] and mark["color"] != (plain[place]["color"] if plain[place] else met), (lang, name, place, mark)
            for place in ("tab", "row"):
                assert (plain[place]["text"], plain[place]["said"]) == ("4/4", None) and "none" in plain[place]["line"], (lang, plain)
            # the deck's sum over the cases carries it too
            total = page.evaluate("() => { const b = document.querySelector('.n-met b'); return [b.title, b.getAttribute('aria-label'), getComputedStyle(b).textDecorationLine]; }")
            assert undetermined in total[0] and outside in total[1] and total[2] == "underline", (lang, total)
        finally:
            page.evaluate("() => window.OSOPrefs.locale.set('en')")
    # the version tree of the case
    page.evaluate("() => window.__live.hold('sheet')")
    page.evaluate("() => document.querySelector('.tab.on').closest('.tabw').querySelector('.vt-toggle').click()")
    page.wait_for_function("() => document.querySelectorAll('#vtree .vt-row').length === 1", timeout=5000)
    tree = page.evaluate("""() => ['.vt-score', '.vt-att'].map(s => { const e = document.querySelector('#vtree ' + s);
      return [e.textContent, e.getAttribute('aria-label'), e.title, getComputedStyle(e).textDecorationLine]; })""")
    page.keyboard.press("Escape")
    assert [t[:2] for t in tree] == [["1/1", "1/1, Engine status: undetermined"], ["a1 1/1", "a1 1/1, Engine status: undetermined"]], tree
    assert all("Engine status: undetermined" in t[2] and t[3] == "underline" for t in tree), tree


@pytest.mark.parametrize("shown, expected", [("lens/1", (None, EARLIER, None)), ("lens/2", ("3/4", None, None)),
                                             ("lens/3", ("4/4", None, None)), ("wide/1", (None, EARLIER, OUTSIDE))])
def test_an_earlier_result_beside_a_running_attempt_says_the_same(results, tmp_path, shown, expected):
    page, channel, _root = results
    met, unmet = page.evaluate(_TONES_JS)
    case = shown.split("/")[0]
    running = vb._LiveAttempt(channel, case, vb._live_project(tmp_path / "next.json", 0.002))
    try:
        vb._wait_atts(page, f"L.isRunning(A['{running.key}'])")
        page.evaluate("k => window.__live.pin(k)", running.key)
        page.wait_for_function("() => window.__live.panels.debug().featMode === 'prior'", timeout=15000)
        # the prior one the page chose is the newest result: each kind of result takes its place in turn
        page.evaluate("""k => { const L = window.__live, sid = L.panels.debug().featSid, A = L.live.atts;
          const prior = A[sid.slice(1)]; window.__kept = [prior, prior.snapshot]; prior.snapshot = A[k].snapshot; L.panels.relabel(); }""", shown)
        page.wait_for_function("() => window.__live.panels.debug().feat !== ''", timeout=5000)
        card = page.evaluate(_CARD_JS)
        assert "prior" in card["mode"] and (card["count"], card["none"], card["model"]) == expected, card
        if card["none"]:
            assert card["tone"] not in (met, unmet), card
            # the attempt then fails: what finished, beside "failed", is still the earlier run
            running.end(4)
            page.wait_for_function("() => document.querySelector('#results .f-phase.bad')", timeout=15000)
            assert page.evaluate(_CARD_JS)["none"] == EARLIER
    finally:
        page.evaluate("() => { const k = window.__kept; if (k) { k[0].snapshot = k[1]; window.__kept = null; window.__live.panels.relabel(); } }")
        running.end(4)
