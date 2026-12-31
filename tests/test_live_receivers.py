"""The Live viewer's optional observation facts never pool planes or rely on displayed ray counts."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from os_optics_kit.interop import pose
from os_optics_kit.viewer.snapshot import _glb_surface_facts, _mirror_facets, receiver_summary
from tests import test_viewer_browser as vb


def test_receiver_summary_counts_spectral_records_only_when_the_evidence_is_present():
    lines = [{"source_id": "one", "spectral_index": n, "sample_count": 32,
              "crossing_count": 64, "counted_crossing_count": 32} for n in range(10)]
    monitor = {"observation_id": "one", "sampled_light": lines, "total_power_W": 0.6, "quantity_state": "KNOWN",
               "power_complete": True, "plane": {"origin_mm": [1, 2, 3], "normal": [1, 0, 0]}}
    other = {"observation_id": "two", "sampled_light": [*lines[:1], {}], "quantity_state": "UNKNOWN"}
    doc = {"result_mode": "computed_run", "quantities": [monitor, other],
           "targets": [{"observation_id": "one", "target_id": "power"}]}
    original = deepcopy(doc)
    one, two = receiver_summary(doc)
    assert one == {"id": "one", "sampled": True, "target_ids": ["power"], "total_power_W": 0.6,
                   "quantity_state": "KNOWN", "power_complete": True, "origin_mm": [1, 2, 3], "normal": [1, 0, 0],
                   "crossing_count": 640, "counted_crossing_count": 320}
    assert two == {"id": "two", "sampled": True, "target_ids": [], "quantity_state": "UNKNOWN"}
    for mode in ("geometry_preview", "stale_run"):
        preview = receiver_summary({**doc, "result_mode": mode})
        assert preview == [{"id": "one", "target_ids": ["power"], "origin_mm": [1, 2, 3], "normal": [1, 0, 0]},
                           {"id": "two", "target_ids": []}]
    assert doc == original


def test_only_sampled_paths_escaping_after_the_named_finite_plane_are_framing_candidates():
    monitor = {"observation_id": "probe", "plane": {"absorbing_extent": "NONE", "aperture": {
        "shape": "circle", "radius_mm": 2}}, "sampled_light": [
            {"source_id": "led", "spectral_index": 7, "crossing_count": 5, "counted_crossing_count": 3},
            {"source_id": "led", "spectral_index": 8, "crossing_count": 3, "counted_crossing_count": 3}]}
    path = {"source_id": "led", "spectral_index": 7, "path_id": "representative", "termination": "ESCAPED",
            "lineage": ["observation/probe:observe"]}
    doc = {"result_mode": "computed_run", "quantities": [monitor], "branches": [
        {**path, "path_id": "elsewhere", "lineage": [*path["lineage"], "mirror:reflect"]},
        {**path, "path_id": "absorbed", "termination": "ZERO_POWER"},
        {**path, "path_id": "other source", "source_id": "beam"},
        {**path, "path_id": "other line", "spectral_index": 8}, path]}
    assert receiver_summary(doc)[0]["sampled_exits"] == ["representative"]
    assert "sampled_exits" not in receiver_summary({**doc, "result_mode": "stale_run"})[0]
    monitor["plane"]["absorbing_extent"] = "ACTIVE_AREA"
    assert receiver_summary(doc)[0]["sampled_exits"] == ["representative"]
    monitor["plane"]["aperture"] = None
    assert "sampled_exits" not in receiver_summary(doc)[0]


def test_explicit_incidence_sides_follow_their_surface_or_member_group():
    body = {"facets": {"groups": [
        {"triangles": [0]}, {"triangles": [1, 2], "reflective_side": "OUTSIDE"}
    ]}}
    expected = {"group_index": 1, "triangle_count": 2, "reflective_side": "OUTSIDE"}
    assert _mirror_facets(body) == [expected]
    assert _mirror_facets({"members": [{"member_id": "wall", "body": body}]}) == [{**expected, "member_id": "wall"}]
    surface = {"kind": "OPTICAL_SURFACE", "surface_id": "S1", "reflective_side": "BOTH",
               "back_coating_kind": "METALLIC_REFLECTOR"}
    facts, = _glb_surface_facts({"nodes": [{"extras": surface}]}, {"children": [0]})
    assert facts["reflective_side"] == "BOTH" and facts["back_coating_kind"] == "METALLIC_REFLECTOR"


def _test_project() -> dict:
    """A finite, tilted power monitor, two coplanar probes and an absorbing stop. No imaging optics."""
    observations = []
    for name, origin, normal, half, absorb in (
        ("first", (0., 0., 0.), (0., 0., 1.), 14., False),
        ("pick", (0., 0., 9.), (1., 0., 1.), 14., False),
        ("last", (0., 0., 31.), (0., 0., 1.), 3., True),
        ("far", (20., 0., 0.), (0., 0., 1.), .8, False),
    ):
        observations.append({"observation_id": name, "pose": pose(origin, normal, (0, 1, 0)), "absorbing": absorb,
                             "aperture": {"shape": "rectangle", "half_width_mm": half, "half_height_mm": half}})
    source = {"model_kind": "EXTENDED_EMITTER",
              "emitting_surface": {"shape": "RECTANGLE", "width_mm": 4, "height_mm": 6},
              "angular_law": "LAMBERTIAN", "sampling": {"sample_count": 256, "seed": 11},
              "wavelength_nm": 550, "power_w": 1.0}
    return {
        "schema": "opensci.project", "project_schema_version": "2.0",
        "components": [{"instance_id": "input", "optical_role": "source",
                        "custom_part": {"custom_part_key": "source", "description": "finite emitter"},
                        "nominal_pose": pose((0., 0., -9.), (0, 0, 1), (0, 1, 0)), "source_model": source}],
        "observations": observations,
        "targets": [{"target_id": "power_at_pick", "observation_id": "pick", "metric": "power_W", "minimum": "0.0001"}],
    }


def test_live_receiver_panels_are_readable_over_patterned_optics():
    executable = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        with playwright.chromium.launch(executable_path=executable, headless=True) as browser:
            page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
            # A repeatable stand-in for the metal and gaps of an array behind the results column.
            page.set_content("""<!doctype html><html data-os-optics-layout="presentation"><body>
              <div id="live-app" style="background:repeating-linear-gradient(45deg,#63788d 0 4px,#a3b7cb 4px 8px)">
                <aside id="results" class="results">
                  <section class="receivers"><div class="receiver-kind">Non-absorbing</div></section>
                  <section class="receivers sides"><div class="receiver-note">R=0.95 · T=0</div></section>
                </aside>
              </div></body></html>""")
            page.add_style_tag(path=vb.ROOT / "tools/os_optics_kit/viewer/assets/live.css")
            pixels = vb._StagePixels(page.context)
            try:
                for theme in ("light", "dark"):
                    page.evaluate("t => document.documentElement.dataset.osOpticsTheme = t", theme)
                    texts = pixels.texts(page, ".receiver-kind, .receiver-note")
                    vb._assert_texts_read(texts, theme, min_count=2)
            finally:
                pixels.close()
            page.evaluate("() => document.documentElement.dataset.osOpticsLayout = 'workspace'")
            for section in page.locator(".results > .receivers").all():
                assert vb._rgba(section.evaluate("e => getComputedStyle(e).backgroundColor"))[3] == 0


def test_live_page_separates_counted_crossings_the_camera_and_preview_paths(tmp_path: Path):
    executable = vb._live_browser_path()
    from playwright.sync_api import sync_playwright

    project = tmp_path / "input.json"
    project.write_text(json.dumps(_test_project()), encoding="utf-8")
    channel = tmp_path / "channel"
    run = tmp_path / "run"
    vb._live_run(channel, project, run, case="bench", case_title="Receivers")
    before = {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in run.iterdir() if p.is_file()}
    with vb._live_server(channel) as server, sync_playwright() as playwright:
        with playwright.chromium.launch(executable_path=executable, headless=True) as browser:
            page, errors = vb._live_page(browser, server.url + "?camera=wide&observation_id=first")
            page.wait_for_selector(".receiver-records", timeout=60000)
            assert page.input_value("#receiver-id") == "first"
            assert "1/1" in page.inner_text(".f-score")
            assert "power targets" in page.inner_text(".f-unit").lower()
            assert "stray light" in page.inner_text(".f-scope")
            assert page.locator(".f-score b.neutral").count() == 1
            page.select_option("#receiver-id", "")
            observed = page.evaluate("""() => {
              const L = window.__live, m = L.stage.model, p = m.image, q = p.reading;
              return {id:p.part.id, origin:p.center.toArray(), anchor:m.anchors().image.toArray(),
                residual:m.anchors().image.sub(p.center).dot(p.normal), markers:m.previewCount,
                accepted:q.counted_crossing_count, total:q.crossing_count, recorded:m.spots.length,
                exits:q.sampled_exits};
            }""")
            assert observed["id"] == "pick"
            paths = json.loads((run / "simulation_result.json").read_text(encoding="utf-8"))["paths"]
            exits = {p["path_id"] for p in paths if p["termination"] == "ESCAPED"
                     and p["lineage"][-1:] == ["observation/pick:observe"]}
            assert exits and set(observed["exits"]) == exits
            assert observed["origin"] != observed["anchor"]
            assert observed["residual"] == pytest.approx(0, abs=1e-10)
            assert 0 < observed["markers"] < observed["accepted"] < observed["total"]
            readings = page.inner_text(".receiver-records")
            assert readings.startswith(f"{observed['accepted']} of {observed['total']} ")
            page.locator(".receivers:not(.sides) summary").click()
            page.check("#receiver-only")
            page.select_option("#receiver-path", index=2)
            page.wait_for_function("() => window.__live.stage.model.tracedGroups.filter(g => g.on).length === 1")
            assert page.inner_text(".receiver-records") == readings
            assert page.evaluate("() => window.__live.stage.model.spots.length") == observed["recorded"]

            # The tilted monitor extends 14 mm from its origin in the negative V direction.
            def clearance():
                return page.evaluate("""() => {
                  const st = window.__live.stage, r = st.model.image;
                  const bottom = r.center.clone().addScaledVector(r.center.clone().fromArray(r.reading.v_axis), -14);
                  return document.getElementById('hist').getBoundingClientRect().top - st.toScreen(bottom).y;
                }""")

            for button, sign in (("face", 1), ("back", -1), ("face", 1)):
                page.click("#receiver-" + button)
                assert page.evaluate("() => window.__live.director.held")
                assert page.evaluate("() => window.__live.orbit.target.toArray()") == observed["origin"]
                facing, up = page.evaluate("""() => {
                  const {camera,model} = window.__live.stage, r = model.image;
                  const eye = camera.position.clone().sub(r.center).normalize();
                  const top = r.center.clone().set(0,1,0).applyQuaternion(camera.quaternion);
                  return [eye.dot(r.normal), top.dot(r.center.clone().fromArray(r.reading.v_axis))];
                }""")
                assert facing == pytest.approx(sign, abs=1e-9) and up == pytest.approx(1, abs=1e-9)
                assert page.inner_text(".receiver-records") == readings
                assert clearance() == pytest.approx(8, abs=0.05)
            # A hidden history strip or one already clear of the plane leaves its original scale alone.
            history = page.locator("#hist")
            history.evaluate("e => e.style.visibility = 'hidden'")
            page.click("#receiver-face")
            clipped = clearance()
            assert clipped < 0
            history.evaluate("""(e, dy) => {
              e.style.visibility = ''; e.style.transform = 'translateY(' + dy + 'px)';
            }""", 4 - clipped)
            page.click("#receiver-back")
            assert clearance() == pytest.approx(4, abs=0.05)
            history.evaluate("e => e.style.transform = ''")
            assert page.inner_text("#receiver-back") == "View back"
            page.evaluate("() => window.OSOPrefs.locale.set('zh-CN')")
            page.wait_for_function("() => document.documentElement.lang === 'zh-CN'")
            assert "功率目标" in page.inner_text(".f-unit")
            assert "采样交点" in page.inner_text(".receiver-records")
            assert page.inner_text("#receiver-back") == "看背面"
            page.select_option("#receiver-id", "last")
            assert "吸收面" == page.inner_text(".receiver-kind")
            assert page.evaluate("() => window.__live.stage.model.previewMode") == "all"
            assert page.evaluate("() => window.__live.stage.model.image.part.id") == "last"
            # At this seed both counted rays lie beyond the display sample. A missing preview
            # must not turn that positive reading into zero or move its cue to another monitor.
            assert "无预览光点" in page.inner_text(".receivers:not(.sides) summary")
            assert page.evaluate("() => window.__live.stage.model.image.reading.total_power_W") > 0
            assert page.evaluate("() => window.__live.stage.model.anchors().image.toArray()") == [0, 0, 31]
            assert page.locator("#receiver-path").count() == 0
            assert not errors
    assert before == {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in run.iterdir() if p.is_file()}
