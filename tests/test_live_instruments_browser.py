"""Live instrument profiles and the actual 02/03/04 and flow canvases, without a project or a server."""

from __future__ import annotations

import json
import math

import pytest

from os_optics_kit.render_views import find_browser
from os_optics_kit.viewer.server import _kit_asset_bytes
from scripts.check_repo import INSTRUMENTS_LIMITS
from tests.test_viewer_browser import REQUIRE_BROWSER


@pytest.fixture(scope="module")
def instruments():
    # These four canvases only need Kit assets, so avoid importing the Engine for browser discovery.
    executable = find_browser(None)
    if not executable:
        if REQUIRE_BROWSER:
            pytest.fail("Chrome/Chromium is required for the Live instruments")
        pytest.skip("Chrome/Chromium is not installed")
    if not REQUIRE_BROWSER:
        pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=executable, headless=True)
        try:
            page = browser.new_page(viewport={"width": 480, "height": 360}, device_scale_factor=1)
            page.set_content("""
                <div id="results"></div><div id="nums"></div><div id="rate-v"><b></b><span id="rate-n"></span></div>
                <canvas id="trace" width="420" height="100"></canvas><canvas id="rate" width="420" height="96"></canvas>
                <div id="hist"><canvas id="hist-cv" width="420" height="56"></canvas></div><canvas id="flows"></canvas>
            """)
            page.add_style_tag(content=_kit_asset_bytes("live.css").decode())
            assets = ("prefs.js", "live-theme.js", "live-panels.js", "live-history.js", "live-flows.js")
            page.add_script_tag(content="\n".join(_kit_asset_bytes(name).decode() for name in assets))
            yield page
        finally:
            browser.close()


def test_instrument_profiles_follow_the_paper_and_reject_partial_updates(instruments):
    controls = instruments.evaluate("LiveTheme.instrumentControls")
    assert {key: (lo, hi) for key, (lo, hi, _) in controls.items()} == INSTRUMENTS_LIMITS
    assert all(math.isfinite(step) and 0 < step <= hi - lo for lo, hi, step in controls.values())

    shipped = json.loads(_kit_asset_bytes("live-instruments.json"))
    result = instruments.evaluate("""profile => {
      const T = LiveTheme, entries = Object.entries(T.instrumentControls);
      const read = theme => {
        OSOPrefs.theme.set(theme);
        const {stage, instruments} = T.get();
        if (stage.paper !== Number(theme === 'light')) throw new Error('Wrong CSS paper: ' + theme);
        return {...instruments};
      };
      const both = () => ({dark:read('dark'), light:read('light')});
      const apply = p => {
        if (!T.validateInstruments(p) || T.setInstruments(p) !== true) throw new Error('Valid profile rejected');
      };
      apply(profile);
      const release = both();
      const row = i => Object.fromEntries(entries.map(([k,r]) => [k,r[i]]));
      const edit = {version:1, dark:row(0), light:row(1)};
      apply(edit);
      edit.dark.grid = 1;
      const saved = both();
      const reject = change => {
        // Both rows differ from the saved ones: applying just the valid half would be visible.
        const bad = {version:1, dark:row(1), light:row(0)};
        change(bad);
        if (T.validateInstruments(bad) || T.setInstruments(bad) !== false ||
            JSON.stringify(both()) !== JSON.stringify(saved)) throw new Error('Bad update: ' + JSON.stringify(bad));
      };
      reject(p => p.version = 2);
      reject(p => p.extra = {});
      reject(p => delete p.dark.curveFill);
      reject(p => p.light.extra = 1);
      reject(p => p.dark.grid = NaN);
      reject(p => p.light.flow = '1');
      for (const [key,[lo,hi]] of entries) {
        reject(p => p.dark[key] = lo - 0.01);
        reject(p => p.light[key] = hi + 0.01);
      }
      return {release, saved};
    }""", shipped)
    assert {"version": 1, **result["release"]} == shipped
    assert result["saved"]["dark"] == {key: lo for key, (lo, _) in INSTRUMENTS_LIMITS.items()}
    assert result["saved"]["light"] == {key: hi for key, (_, hi) in INSTRUMENTS_LIMITS.items()}


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_each_instrument_changes_its_canvas(instruments, theme):
    changes = instruments.evaluate("""theme => {
      OSOPrefs.theme.set(theme);
      // Use one raster path throughout: repeated readback can otherwise switch from GPU to CPU.
      document.querySelectorAll('canvas').forEach(cv => cv.getContext('2d', {willReadFrequently:true}));
      const seat = {key:'a', name:'A', color:'#50abe3', order:0}, secs = {};
      const panels = new LivePanels.Panels({seats:() => [seat]});
      for (let t=2; t<120; t+=3) {
        secs[t] = 1 + t%7;
        for (let i=0; i<secs[t]; i++) {
          panels.record({seat}, t);
          panels.event({seat}, 'progress', t);
        }
      }
      const strip = new LiveHistory({serverNow:() => 120, attempts:() => [{secs}], commands:() => [], marks:() => []});
      const flow = new LiveFlows.Flows(document.getElementById('flows'));
      flow.motes.length = 0;
      LiveTheme.onChange((name, reason) => {
        if (name === theme && reason === 'instruments') flow.retheme(LiveTheme.get());
      });
      const render = {
        trace:() => panels.drawTrace(120), rate:() => panels.drawRate(120), 'hist-cv':() => strip.draw(),
        flows:() => {
          flow.link('a', {x:20,y:60}, {x:440,y:170}, {color:seat.color, strength:1, sink:false}).s = 1;
          flow.draw(120, 0);
        }
      };
      const target = {grid:'trace', curveWidth:'trace', curveFill:'trace', bars:'rate',
                      historyWidth:'hist-cv', historyFill:'hist-cv', flow:'flows'};
      const neutral = Object.fromEntries(Object.keys(target).map(k => [k,1]));
      const changes = {};
      for (const [key,id] of Object.entries(target)) {
        const [lo,hi] = LiveTheme.instrumentControls[key], cv = document.getElementById(id);
        const pixels = value => {
          const p = {version:1, dark:{...neutral}, light:{...neutral}};
          p[theme][key] = value;
          if (!LiveTheme.setInstruments(p)) throw new Error('Rejected ' + key);
          render[id]();
          return cv.getContext('2d').getImageData(0,0,cv.width,cv.height).data;
        };
        // Hold the clock still and round-trip each control to rule out animation or stale canvas state.
        const low = pixels(lo), high = pixels(hi), again = pixels(lo);
        let count = 0, noise = 0;
        for (let i=3; i<low.length; i+=4) {
          if (Math.abs(low[i] - again[i]) > 3) noise++;
          if (high[i] - low[i] > 3) count++;
        }
        changes[key] = [count, noise];
      }
      return changes;
    }""", theme)
    for key in INSTRUMENTS_LIMITS:
        count, noise = changes[key]
        assert count > max(32, 10 * noise), (theme, key, changes)
