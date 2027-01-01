"""The Live mirror inspector uses the declarations of its own layout or verified run."""

from copy import deepcopy
import json

import pytest

from os_optics_kit.viewer.mirror_sides import mirror_sides
from os_optics_kit.viewer.snapshot import build_snapshot, resolve_target
from tests import test_cad_meshes as meshes
from tests import test_viewer_browser as vb


def _project():
    """A facet solid and a separate array of posed surfaces. All coatings have the same kind."""
    doc = meshes.project(meshes.cube())
    status = {"status": "DESIGN_BASIS"}
    doc["optical_models"][0]["model"]["facet_groups"] = [
        {"triangles": [0, 1], "traced": "ABSORBED"},
        {"triangles": [2, 3], "traced": "REFLECTED", "coating_id": "DARK"},
        {"triangles": [4, 5], "traced": "TRANSMITTED"},
        {"triangles": [6, 7], "traced": "REFLECTED", "reflective_side": "BOTH",
         "coating_id": "CLEAR", "outside_coating_id": "DARK"},
        {"triangles": [8, 9], "traced": "REFLECTED", "reflective_side": "OUTSIDE", "coating_id": "CLEAR"},
    ]
    band = {"min_nm": "400", "max_nm": "800", **status}
    doc["optical_models"][0]["model"]["valid_band_nm"] = band
    doc["model_coatings"] = [
        {"coating_id": key, "display_name": "private coating", "kind": "METALLIC_REFLECTOR",
         "basis": "private basis", "valid_aoi_deg": {"min_deg": "0", "max_deg": "68", **status},
         "bands": [{**band, "reflectance": r, "transmittance": t}]}
        for key, r, t in (("DARK", "0", "0"), ("CLEAR", "0.73", "0.21"))]
    base = {"normal": ["0", "0", "1"], "u_axis": ["1", "0", "0"], "clear_radius_mm": "1",
            "medium_front": "AIR", "medium_back": "AIR", "traced": "REFLECTED", **status}
    surfaces = [{**base, "surface_id": f"S{i}", "origin_mm": ["0", "0", str(i - 1)], **settings}
                for i, settings in enumerate((
                    {"coating_id": "DARK"},
                    {"coating_id": "CLEAR", "reflective_side": "BOTH", "back_coating_id": "DARK"},
                    {"coating_id": "CLEAR", "traced": "TRANSMITTED"},
                    {"reflective_side": "BACK"},
                    {"reflective_side": "BOTH", "coating_id": "CLEAR"},
                ), 1)]
    box = {"kind": "BOX", "center_mm": ["0", "0", "3"], "half_extents_mm": ["1", "1", "3"], "status": "NOMINAL"}
    pair = {"member_id": "AA_B_C", "model_id": "plate", "pose": {"position_mm": [0, 0, 0], "quaternion_wxyz": [1, 0, 0, 0]},
            "array": {"layout": "RECTANGULAR", "pitch_mm": ["4", "4"], "counts": [2, 1]}}
    doc["optical_models"].extend([
        {"model_id": "plate", "display_name": "private plate", "design_geometry": box,
         "model": {"model_kind": "SURFACE_SET", "fidelity": "SPECIFICATION_ENVELOPE", "surfaces": surfaces,
                   "valid_band_nm": band, "approximations": ["IDEAL_SURFACE_FIGURE"], **status}},
        {"model_id": "pair", "display_name": "private pair", "model": {"model_kind": "COMPOUND", "members": [pair],
         "envelope": {**box, "half_extents_mm": ["4", "2", "4"]}}}])
    doc["components"].append({"instance_id": "UNIT", "optical_role": "other_optical", "optical_model_id": "pair",
                              "custom_part": {"custom_part_key": "pair", "description": "private description"},
                              "nominal_pose": {"position_mm": [0, 25, 0], "quaternion_wxyz": [1, 0, 0, 0]}})
    return doc


def test_inspector_uses_only_the_applied_project_and_never_changes_a_run(tmp_path):
    pytest.importorskip("os_optics")
    from os_optics.local import run_optical_project

    project, run = tmp_path / "input.json", tmp_path / "run"
    doc = _project()
    project.write_text(json.dumps(doc), encoding="utf-8")
    preview = build_snapshot(resolve_target(project))
    assert preview.snapshot["result_mode"] == "geometry_preview"
    table = preview.mirror_sides
    assert table and "private" not in json.dumps(table)
    assert "mirror_sides" not in preview.snapshot and "mirror_sides" not in preview.scene_document
    assert len(table["coatings"]) == 2
    facets, = table["parts"]["MOUNT"]
    inside, both, outside = facets["faces"]
    assert [f["group_index"] for f in facets["faces"]] == [1, 3, 4]
    assert outside["reflective_side"] == "OUTSIDE" and not outside["defaulted"]
    assert outside["coating"] == both["coating"] and "reverse_coating" not in outside
    assert inside["reflective_side"] == "INSIDE" and inside["defaulted"]
    assert both["reflective_side"] == "BOTH" and not both["defaulted"]
    assert both["reverse_coating"] == inside["coating"] != both["coating"]
    array, = table["parts"]["UNIT"]
    assert array["members"] == ["AA_B_C_0_0", "AA_B_C_0_1"]
    assert [f["surface_id"] for f in array["faces"]] == ["S1", "S2", "S4", "S5"]
    front, split, back, shared = array["faces"]
    assert front["reflective_side"] == "FRONT" and front["defaulted"]
    assert front["coating"] == split["reverse_coating"] == inside["coating"]
    assert back["reflective_side"] == "BACK" and back["coating"] is None
    assert shared["reflective_side"] == "BOTH" and "reverse_coating" not in shared
    assert table["coatings"][shared["coating"]]["bands"][0]["transmittance"] == "0.21"
    assert mirror_sides(None, preview.scene_document) is None
    assert mirror_sides(doc, {"parts": preview.scene_document["parts"]}) is None
    run_optical_project(doc, output_dir=run)
    before = {p: p.stat().st_mtime_ns for p in run.iterdir() if p.is_file()}
    computed = build_snapshot(resolve_target(run))
    assert computed.snapshot["result_mode"] == "computed_run" and computed.mirror_sides == table
    changed = deepcopy(doc)
    changed["model_coatings"][0]["bands"][0]["reflectance"] = "0.19"
    assert mirror_sides(changed, computed.scene_document) is None
    project.write_text(json.dumps(changed), encoding="utf-8")
    stale = build_snapshot(resolve_target(project, run=run))
    assert stale.snapshot["result_mode"] == "stale_run"
    assert stale.mirror_sides["coatings"][front["coating"]]["bands"][0]["reflectance"] == "0.19"
    assert {p: p.stat().st_mtime_ns for p in run.iterdir() if p.is_file()} == before


def test_only_posed_surfaces_have_a_default_side_even_for_the_same_reflect_role(tmp_path):
    pytest.importorskip("os_optics")
    doc = _project()
    doc["optical_models"].pop()  # Use the plate directly, without a compound or array.
    doc["components"][-1]["optical_model_id"] = "plate"
    path = tmp_path / "plate.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    plate = build_snapshot(resolve_target(path))
    group, = plate.mirror_sides["parts"]["UNIT"]
    assert group["members"] == [None]
    assert group["faces"][0]["reflective_side"] == "FRONT" and group["faces"][0]["defaulted"]

    sequence = build_snapshot(resolve_target(vb.ROOT / "cases" / "mirror-alignment" / "project.json"))
    assert any(s["role"] == "REFLECT" for p in sequence.scene_document["parts"] for s in p.get("surfaces", []))
    assert sequence.mirror_sides is None


def test_exact_member_surface_and_side_match_required_for_project_facts():
    pytest.importorskip("os_optics")
    from os_optics.project_document import parse_project_document

    doc = _project()
    unit = {"id": "UNIT", "facts": {"optical_model_id": "pair"}, "surfaces": [
        {"role": "REFLECT", "member_id": mid, "surface_id": f"{mid}-S1"}
        for mid in ("AA_B_C_0_0", "AA_B_C_0_1")
    ]}
    scene = {"identity": {"project_hash": parse_project_document(doc).content_hash()}, "parts": [unit]}
    table = mirror_sides(doc, scene)
    group, = table["parts"]["UNIT"]
    assert group["members"] == ["AA_B_C_0_0", "AA_B_C_0_1"]
    assert [s["surface_id"] for s in group["faces"]] == ["S1"]
    assert len(table["coatings"]) == 1
    for field, bad in (("member_id", "AA_B_C"), ("surface_id", "AA_B_C_0_0-S1"),
                       ("reflective_side", "BACK"), ("role", "TRANSMIT")):
        altered = deepcopy(scene)
        altered["parts"][0]["surfaces"][1][field] = bad
        assert mirror_sides(doc, altered) is None
    unit["facts"]["optical_model_id"] = "plate"
    assert mirror_sides(doc, scene) is None
    unit["facts"]["optical_model_id"] = "pair"
    unit["facts"].update(geometry_preview_only=True, geometry_basis="VIEW_PLACEHOLDER")
    assert mirror_sides(doc, scene) is None
    doc["model_coatings"][0]["bands"][0]["reflectance"] = "private text"
    assert mirror_sides(doc, scene) is None


def test_bands_polarization_and_tables_are_not_reduced_to_a_single_fraction():
    pytest.importorskip("os_optics")
    from os_optics.project_document import parse_project_document

    doc = _project()
    dark, clear = doc["model_coatings"]
    clear["bands"][0].update(reflectance_s="0.7", reflectance_p="0.76", transmittance_s="0.2", transmittance_p="0.22")
    del dark["bands"]
    dark["spectrum"] = {"wavelength_nm": ["400", "800"], "reflectance": ["0", "0.2"],
                        "transmittance": ["0.5", "0.4"], "status": "DESIGN_BASIS"}

    def read():
        scene = {"identity": {"project_hash": parse_project_document(doc).content_hash()},
                 "parts": [{"id": "MOUNT", "facts": {"optical_model_id": "MOUNT-BODY"}}]}
        return mirror_sides(doc, scene)["coatings"]

    tabulated, polarized = read()
    assert tabulated["response"] == "spectrum" and "bands" not in tabulated
    assert (tabulated["min_nm"], tabulated["max_nm"]) == ("400", "800")
    band, = polarized["bands"]
    assert "reflectance" not in band and "transmittance" not in band
    assert (band["reflectance_p"], band["transmittance_s"]) == ("0.76", "0.2")
    del dark["spectrum"]
    dark["aoi_reference"] = "INCIDENT_MEDIUM"
    dark["angular_spectrum"] = {
        "wavelength_nm": ["400", "800"], "aoi_deg": ["0", "75"], "status": "DESIGN_BASIS",
        **{key: [["0.1", "0.2"], ["0.3", "0.4"]]
           for key in ("reflectance_s", "reflectance_p", "transmittance_s", "transmittance_p")}}
    angular, _ = read()
    assert angular["response"] == "angular_spectrum" and "bands" not in angular
    assert (angular["min_nm"], angular["max_nm"]) == ("400", "800")
    assert angular["aoi_reference"] == "INCIDENT_MEDIUM" and angular["max_deg"] == "68"


def test_live_mirror_inspector_is_available_before_tracing_and_in_read_only_playback(tmp_path):
    browser_path = vb._live_browser_path()
    pytest.importorskip("PIL.Image")
    from playwright.sync_api import sync_playwright
    from tests.test_viewer import _http_get_status_json
    from tests.test_viewer_classic_theme_browser import _luminance, _pixels

    project, channel = tmp_path / "input.json", tmp_path / "channel"
    project.write_text(json.dumps(_project()), encoding="utf-8")
    with vb.ViewerSession(resolve_target(project)) as session, sync_playwright() as playwright:
        built = session.load_initial()
        with vb.LocalViewerServer(session, live_channel=channel) as server, playwright.chromium.launch(
            executable_path=browser_path, headless=True, args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]
        ) as browser:
            url = server.url + "api/live/home/scene?snapshot_id=" + built.snapshot["snapshot_id"]
            assert "mirror_sides" not in _http_get_status_json(url)[1]
            assert _http_get_status_json(url + "&receivers=1")[1]["mirror_sides"] == built.mirror_sides
            page, errors = vb._live_page(browser, server.url + "?camera=wide")
            panel = page.locator(".sides")
            panel.locator("summary").click(timeout=30000)
            page.select_option('[aria-label="Component"]', "MOUNT")
            assert "Inside · Default" in panel.inner_text() and "R=0 · T=0" in panel.inner_text()
            page.select_option('[aria-label="Surface or facet group"]', "Facet group 3")
            text = panel.inner_text()
            assert text.index("Inside") < text.index("R=0.73") < text.index("Outside") < text.index("R=0 · T=0")
            page.select_option('[aria-label="Surface or facet group"]', "Facet group 4")
            assert "Outside" in panel.inner_text() and "Inside" not in panel.inner_text()
            page.select_option('[aria-label="Component"]', "UNIT")
            page.select_option('[aria-label="Member or array cell"]', "AA_B_C_0_1")
            assert "Front (+normal) · Default" in panel.inner_text()
            assert "Air-equivalent incidence · 0–68°" in panel.inner_text()
            page.select_option('[aria-label="Surface or facet group"]', "S4")
            assert "Back (−normal)" in panel.inner_text()
            assert "No coating specified" in panel.inner_text() and "R=" not in panel.inner_text()
            page.select_option('[aria-label="Surface or facet group"]', "S2")
            text = panel.inner_text()
            assert text.index("Front") < text.index("400–800 nm · R=0.73 · T=0.21") < text.index("Back") < text.index("R=0 · T=0")
            for theme, lang in (("dark", "en"), ("light", "zh-CN")):
                page.evaluate("([t,l]) => { OSOPrefs.theme.set(t); OSOPrefs.locale.set(l); }", [theme, lang])
                page.wait_for_selector(f'html[data-os-optics-theme="{theme}"] .sides details[open]')
                image = panel.screenshot(path=str(tmp_path / f"sides-{theme}.png"))
                pixels = _luminance(_pixels(image))
                assert pixels.max() - pixels.min() > .18
            assert "反射侧与镀膜" in panel.inner_text() and "双面" in panel.inner_text()
            assert page.input_value('[aria-label="成员或阵列单元"]') == "AA_B_C_0_1"
            assert page.input_value('[aria-label="表面或面组"]') == "S2"
            assert not errors
            page.close()
            vb._live_run(channel, project, tmp_path / "run", case="test", case_title="Optics")
            playback, errors = vb._live_page(browser, server.url + "?camera=wide")
            vb._wait_atts(playback, "A['test/1'] && L.isCurrent(A['test/1'])")
            playback.locator(".sides summary").click(timeout=30000)
            playback.select_option('[aria-label="Component"]', "UNIT")
            playback.select_option('[aria-label="Surface or facet group"]', "S5")
            text = playback.inner_text(".sides")
            assert "Both sides" in text and text.count("R=0.73") == 1
            assert not errors


def test_live_without_project_facts_retains_only_explicit_sides(tmp_path, monkeypatch):
    browser_path = vb._live_browser_path()
    from playwright.sync_api import sync_playwright
    from tests.test_viewer import _http_get_status_json

    project = tmp_path / "input.json"
    project.write_text(json.dumps(_project()), encoding="utf-8")
    monkeypatch.setattr("os_optics_kit.viewer.snapshot.mirror_sides", lambda *_: None)
    with vb.ViewerSession(resolve_target(project)) as session, sync_playwright() as playwright:
        built = session.load_initial()
        # An untrusted copy embedded in an archived document cannot supply the missing inspector table.
        built.scene_document["mirror_sides"] = {"parts": {"MOUNT": [{"members": ["private"]}]}}
        mount = next(p for p in built.scene_document["parts"] if p["id"] == "MOUNT")
        mount["facts"]["mirror_facets"][0].update(defaulted=True, coating=0)
        with vb.LocalViewerServer(session, live_channel=tmp_path / "channel") as server, playwright.chromium.launch(
            executable_path=browser_path, headless=True, args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]
        ) as browser:
            url = server.url + "api/live/home/scene?receivers=1&snapshot_id=" + built.snapshot["snapshot_id"]
            assert "mirror_sides" not in _http_get_status_json(url)[1]
            page, errors = vb._live_page(browser, server.url + "?camera=wide")
            panel = page.locator(".sides")
            panel.locator("summary").click(timeout=30000)
            page.select_option('[aria-label="Component"]', "MOUNT")
            assert panel.locator('select').count() == 2
            assert panel.locator('select').last.locator('option').all_text_contents() == ["Facet group 3", "Facet group 4"]
            assert "Both sides" in panel.inner_text() and "R=" not in panel.inner_text()
            assert "Default" not in panel.inner_text() and "private" not in panel.inner_text()
            assert not errors
