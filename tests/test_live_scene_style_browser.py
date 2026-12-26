"""Real-browser checks of the Live page's two scene styles (``live case style``): a design as optics alone or on a
laboratory bench, in a preview and with traced light, switched on the page without touching the run, and in the embedded
Viewer. The Engine runs for real, the page is the one ``view --live`` serves."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from os_optics_kit import live_tool
from tests import test_live_workspace_browser as ws
from tests import test_viewer_browser as vb

ROOT = Path(__file__).resolve().parents[1]

#: What the stage draws of the design: how many visible solids reach below its optics (a table, rail or posts) and lie
#: around its sources' bodies; whether light is drawn; and whether every part and every source's start is on screen.
_DRAWN_JS = """() => {
  const L = window.__live, st = L.stage, m = st.model, T = window.OPENSCI_THREE, f = m.frame, p = new T.Vector3();
  const source = q => q.class === 'SOURCE', corners = b => [0,1,2,3,4,5,6,7].map(i => new T.Vector3(
    i & 1 ? b.max_mm[0] : b.min_mm[0], i & 2 ? b.max_mm[1] : b.min_mm[1], i & 4 ? b.max_mm[2] : b.min_mm[2]));
  const optics = m.doc.parts.filter(q => !source(q) && (q.class !== 'OBSERVATION_PLANE' || m.activePlanes.has(q.id)));
  const points = optics.flatMap(q => corners(q.bounds)), low = Math.min(...points.map(q => q.dot(f.lift)));
  const bodies = m.doc.parts.filter(source).map(q => new T.Box3().setFromPoints(corners(q.bounds)));
  let below = 0, around = 0;
  m.group.traverseVisible(o => {
    if (!o.isMesh && !o.isLineSegments || o.renderOrder > 11) return;   // the light and the dust are drawn above
    const a = o.geometry.attributes.position, n = Math.min(a.count, o.geometry.drawRange.count);
    let under = false, at = false;
    for (let i = 0; i < n; i++) {
      p.fromBufferAttribute(a, i);
      under = under || p.dot(f.lift) < low - 0.05 * f.radius;
      at = at || bodies.some(b => b.containsPoint(p));
    }
    below += under; around += at;
  });
  const seen = v => { const s = st.toScreen(v); return s.visible && s.x > 0 && s.y > 0 && s.x < innerWidth && s.y < innerHeight; };
  return {owner: m.owner, below, around, sources: bodies.length, parts: optics.length,
    lit: m.state.traced > 0.9 && m.tracedGroups.some(g => g.meshes.some(o => o.visible)),
    framed: points.concat(m.sources.map(s => s.pos)).every(seen)};
}"""
_CAMERA_JS = "() => { const c = window.__live.stage.camera; return [...c.position.toArray(), ...c.quaternion.toArray(), c.fov]; }"
#: the design on the stage, its curtain up, drawn in the style named
_STYLE_JS = """([c, style]) => { const L = window.__live, m = L.stage.model; return !!m && m.owner === c && m.style === style
  && !document.getElementById('curtain').classList.contains('hold'); }"""


@pytest.fixture(scope="module")
def browser():
    path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright, playwright.chromium.launch(executable_path=path, headless=True) as chromium:
        yield chromium


def _michelson() -> dict:
    """A Michelson interferometer: a plate splitter, two end mirrors and a screen."""
    from os_optics.native_library import add_to_project, build_native_model

    from os_optics_kit.interop import pose

    half = 0.5 ** 0.5
    doc = {"schema": "opensci.project", "project_schema_version": "2.0", "optical_models": [], "components": [{
        "instance_id": "LASER", "optical_role": "source",
        "custom_part": {"custom_part_key": "laser", "description": "alignment laser"},
        "nominal_pose": pose((-80.0, 0.0, 20.0), (1, 0, 0)),
        "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": 633.0, "power_w": 0.001, "waist_radius_mm": 1.0,
                         "waist_position_mm": 0.0, "m2": 1.0, "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}}],
        "observations": [{"observation_id": "screen", "pose": pose((0.0, -80.0, 20.0), (0, -1, 0)),
                          "aperture": {"shape": "circle", "radius_mm": 10}}]}
    band = {"diameter_mm": "25.4", "valid_band_nm": ["400", "1000"]}
    for name, kind, values, at, normal in (
            ("BS", "splitter.plate", {"reflectance": "0.5", "transmittance": "0.5"}, (0.0, 0.0, 20.0), (-half, half, 0)),
            ("M1", "mirror.flat", {"reflectance": "1"}, (100.0, 0.0, 20.0), (-1, 0, 0)),
            ("M2", "mirror.flat", {"reflectance": "1"}, (0.0, 100.0, 20.0), (0, -1, 0))):
        build = build_native_model(kind, {**band, **values, "model_id": name.lower()})
        placed = pose(at, normal)
        doc = add_to_project(doc, build, instance_id=name, position_mm=placed["position_mm"],
                             quaternion_wxyz=placed["quaternion_wxyz"])
    return doc


@pytest.fixture(scope="module")
def designs(tmp_path_factory):
    """A channel with a finished Sonnar (three fields) and Michelson, and previews of a wide-angle lens (nine field
    sources) and a beam expander whose runs are still computing."""
    # the autouse fixture below sets this up before ``browser``: the same guard first (skips without the Engine,
    # Playwright or Chromium; fails under OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1)
    vb._live_browser_path()
    tmp_path = tmp_path_factory.mktemp("scene-style")
    channel = tmp_path / "channel"
    files = {}
    for case, name in (("sonnar", "sonnar-telephoto-lens"), ("wide", "aspheric-lens"), ("expander", "beam-expander")):
        files[case] = shutil.copyfile(ROOT / "cases" / name / "project.json", tmp_path / f"{case}.json")
    files["split"] = tmp_path / "split.json"
    files["split"].write_text(json.dumps(_michelson()), encoding="utf-8")
    vb._live_run(channel, files["sonnar"], tmp_path / "run-sonnar", case="sonnar", case_title="Sonnar f/2.4")
    vb._live_run(channel, files["split"], tmp_path / "run-split", case="split", case_title="Michelson")
    waiting = [vb._LiveAttempt(channel, case, files[case], title=title) for case, title in
               (("wide", "Wide angle"), ("expander", "Beam expander"))]
    yield channel, tmp_path
    for attempt in waiting:
        attempt.stop()


@pytest.fixture(autouse=True)
def every_design_unconfigured(designs):
    shutil.rmtree(designs[0] / "scene-styles", ignore_errors=True)


def _set(capsys, channel: Path, case: str, style: str) -> None:
    assert live_tool.main(["case", "style", case, style, "--channel", str(channel)]) == 0, capsys.readouterr().err


def _drawn(page, case: str, style: str, *, lit: bool) -> dict:
    """What the stage draws of ``case`` once it stands there in ``style`` with its light in and the camera at rest."""
    page.evaluate("c => window.__live.hold(c)", case)
    page.wait_for_function(_STYLE_JS, arg=[case, style], timeout=30000)
    if lit:
        page.wait_for_function("() => { const s = window.__live.stage.model.state; return s.traced > 0.95 && s.head >= 1; }",
                               timeout=60000)
    page.wait_for_function(f"() => ({_DRAWN_JS})().framed", timeout=20000)
    return page.evaluate(_DRAWN_JS)


def _files(*folders: Path) -> dict:
    return {path: path.read_bytes() for folder in folders for path in folder.rglob("*")
            if path.is_file() and not path.name.startswith("beat-")}


def test_a_lens_opens_as_optics_alone_and_an_interferometer_on_its_bench(browser, designs):
    """Nobody configured anything: a lens shows no table, post or emitter body, however many field sources it has, in a
    preview and with its traced light, and its rays and source data are there; an interferometer keeps its bench."""
    channel, _tmp = designs
    with vb._live_server(channel) as server:
        page, errors = vb._live_page(browser, server.url + "?camera=wide")
        for case, sources, lit in (("wide", 9, False), ("sonnar", 3, True)):
            seen = _drawn(page, case, "optical", lit=lit)
            assert (seen["below"], seen["around"], seen["sources"], seen["lit"]) == (0, 0, sources, lit), seen
        seen = _drawn(page, "split", "bench", lit=True)
        assert seen["below"] > 0 and seen["around"] > 0 and seen["lit"], seen
        assert not errors, errors
        page.close()


def _asked_again(urls: list[str]) -> list[str]:
    """The state, and the scenes of the designs this test has drawn (sonnar, expander), among the page's requests. In
    idle time the page also builds the benches it has not built yet (live.js prewarm: the waiting "wide" and "split",
    paused while a light is revealed), whenever that idle time comes: a first fetch of another design's scene, not one
    asked for again."""
    return [url for url in urls if "/state" in url or "/home/scene" in url
            or ("/scene" in url and any(f"/cases/{case}/" in url for case in ("sonnar", "expander")))]


def test_a_style_set_on_a_saved_run_shows_in_place_and_changes_nothing_else(browser, designs, capsys):
    """The open page takes the new style on the scene it has: the same model, no scene or state asked for again, the
    same attempt and result, the run and the design's records byte for byte. Other designs keep their own, on the page
    and after the viewer restarts, and one going back to ``auto`` leaves the rest."""
    channel, tmp = designs
    recorded = _files(channel / "designs", tmp / "run-sonnar")
    with vb._live_server(channel) as server:
        page, errors = vb._live_page(browser, server.url + "?camera=wide")
        _drawn(page, "expander", "optical", lit=False)
        optical = _drawn(page, "sonnar", "optical", lit=True)
        held = "() => { const L = window.__live, a = L.live.atts[L.show.attemptKey]; return [a.id, a.resultState, a.snapshot.snapshot_id, a.landed]; }"
        before = page.evaluate(held)
        page.evaluate("() => { window.__was = window.__live.stage.model; }")
        asked: list[str] = []
        page.on("request", lambda request: asked.append(request.url))
        _set(capsys, channel, "sonnar", "bench")
        bench = _drawn(page, "sonnar", "bench", lit=True)
        assert bench["below"] > 0 and bench["around"] > 0 and bench["parts"] == optical["parts"], bench
        assert page.evaluate("() => window.__was === window.__live.stage.model")
        assert page.evaluate(held) == before
        assert not _asked_again(asked), asked
        # the design off stage is drawn its own way when it comes back, from the scene kept for it
        _set(capsys, channel, "expander", "bench")
        assert _drawn(page, "expander", "bench", lit=False)["below"] > 0
        assert not _asked_again(asked), asked
        _set(capsys, channel, "sonnar", "auto")
        assert _drawn(page, "sonnar", "optical", lit=True)["below"] == 0
        assert not errors, errors
        page.close()
    with vb._live_server(channel) as server:
        page, errors = vb._live_page(browser, server.url + "?camera=wide")
        assert _drawn(page, "expander", "bench", lit=False)["below"] > 0
        assert _drawn(page, "sonnar", "optical", lit=True)["below"] == 0
        assert not errors, errors
        page.close()
    now = _files(channel / "designs", tmp / "run-sonnar")
    assert now == recorded, set(now) ^ set(recorded)


def test_a_held_view_stays_through_a_change_of_style(browser, designs, capsys):
    """HOLD VIEW keeps the camera exactly where it is while the style changes; released, it frames what is drawn now."""
    channel, _tmp = designs
    with vb._live_server(channel) as server:
        page, errors = vb._live_page(browser, server.url + "?camera=wide")
        _drawn(page, "sonnar", "optical", lit=True)
        page.keyboard.press("h")
        page.wait_for_function("() => window.__live.director.held")
        view = page.evaluate(_CAMERA_JS)
        _set(capsys, channel, "sonnar", "bench")
        page.wait_for_function(_STYLE_JS, arg=["sonnar", "bench"], timeout=30000)
        page.wait_for_timeout(500)
        assert page.evaluate(_CAMERA_JS) == pytest.approx(view, rel=1e-9)
        page.keyboard.press("h")
        page.wait_for_function("v => { const c = window.__live.stage.camera.position; "
                               "return Math.hypot(c.x - v[0], c.y - v[1], c.z - v[2]) > 1; }", arg=view, timeout=20000)
        assert not errors, errors
        page.close()


def test_the_embedded_viewer_draws_each_style_in_both_themes_with_readable_light(browser, designs, tmp_path):
    """In the workbench's frame, light and dark: the lens as optics alone, the interferometer on its bench, everything
    in the frame, and the light that reaches the first element standing off the stage at 3:1."""
    channel, _tmp = designs
    shots = ws._shots(tmp_path)
    with ws._viewer(channel) as (server, instance_id), ws._workbench(server.url) as port:
        for theme in ("light", "dark"):
            s = ws._Session(browser, port, server, instance_id, size=("full-1280", 1280, 792, 0, 1), theme=theme,
                            locale="en", shots=shots)
            s.frame.evaluate("() => window.__live.setCamera('wide')")
            for case, style in (("sonnar", "optical"), ("split", "bench")):
                seen = _drawn(s.frame, case, style, lit=True)
                assert (seen["below"] > 0, seen["around"] > 0) == ((style == "bench",) * 2), (theme, seen)
                s.settle(case)
                s.shot(f"scene-style-{case}-{theme}")
            s.settle("sonnar")
            drawn = vb._StagePixels(s.ctx).measure(s.page, frame=s.frame, clip_to=s.page.locator("#viewer"), win=2)
            assert len(drawn["beams"]) == 3 and drawn["hardware"] == [], drawn
            for beam in drawn["beams"]:  # its path's first three points: between its source and the first element
                assert max(point["c"] for point in beam["path"][:3]) >= 3.0, (theme, beam["path"][:3])
            assert not s.errors, s.errors
            s.close()

