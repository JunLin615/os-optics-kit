"""The headless pipeline and downloadable editor share one real Chromium compositor."""
from __future__ import annotations

from contextlib import contextmanager
import io
import json
import struct
from xml.etree import ElementTree as ET
import zipfile

import pytest

from os_optics_kit import figure
from tests import test_viewer_browser as vb
from tests.test_figure_cli import put, section


@pytest.fixture
def executable():
    return vb._live_browser_path()


@contextmanager
def offline(executable, file):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw, pw.chromium.launch(executable_path=executable) as chrome:
        page = chrome.new_page(offline=True, viewport={"width": 844, "height": 390})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda req: errors.append(req.url) if req.url.startswith(("http:", "https:")) else None)
        page.goto(file.as_uri())
        page.locator("#artboard svg").wait_for(timeout=8000)
        yield page
        assert errors == []


def download(page, button):
    with page.expect_download() as result:
        page.locator(button).click()
    return result.value.path().read_bytes()


def test_paper_artboard_and_video_plates(executable, tmp_path):
    src = put(tmp_path / ("optics-非常长的输入文件名-" + "snapshot" * 8 + ".json"), section())
    out = tmp_path / "production"
    code = figure.main([str(src), "--out", str(out), "--preset", "all", "--editor", "--layers",
                        "--dpi", "300", "--detail", "waist", "--width-mm", "90", "--browser", executable])
    assert code == 0
    outputs = json.loads((out / "manifest.json").read_bytes())["sources"][0]["outputs"]
    assert [o["preset"] for o in outputs] == ["paper", "article", "video"]
    for record in outputs:
        dims = record["width_px"], record["height_px"]
        assert set(record["files"]) == {"composite", "optics", "rays", "labels"}
        frames = set()
        for plate, files in record["files"].items():
            png = (out / files["png"]).read_bytes()
            assert struct.unpack(">II", png[16:24]) == dims
            root = ET.parse(out / files["svg"]).getroot()
            frames.add(root.get("viewBox"))
            ids = [el.attrib["id"] for el in root.iter() if "id" in el.attrib]
            assert len(ids) == len(set(ids))
            if plate != "composite":
                assert "fig-paper" not in ids and "fig-" + plate in ids
            if plate == "optics":
                # Two glass media meet at a cemented interface; the stop only has
                # two opposing short marks. There is no opaque line across its hole.
                assert len(root.find(".//*[@id='fig-1-element-1']")) == 2
                assert len(root.find(".//*[@id='fig-1-element-2']")) == 2
        assert len(frames) == 1
    assert [o["width_px"] for o in outputs] == [1063, 1200, 1920]
    assert outputs[2]["height_px"] == 1080
    with offline(executable, out / "figure.html") as page:
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.locator("#detail").input_value() == "waist"
        assert page.locator("#wave").is_disabled()  # unlabeled fan: no invented wavelength
        assert download(page, "#save-png") == (out / "paper.png").read_bytes()
        saved = download(page, "#save-svg").decode()
        assert saved.endswith((out / "paper.svg").read_text(encoding="utf-8"))
        page.locator("#preset").select_option("video")
        page.locator("#dpi").select_option("300")
        page.locator("#layer").select_option("rays")
        assert download(page, "#save-png") == (out / "video.rays.png").read_bytes()


def test_batch_preserves_matching_paper_settings_and_exact_line_weight(executable, tmp_path):
    """A template from a journal should still work when also exporting article and video plates."""
    src = put(tmp_path / "input.json", section())
    out = tmp_path / "journal"
    assert figure.main([str(src), "--out", str(out), "--format", "svg", "--mono", "--width-mm", "90",
                        "--dpi", "300", "--stroke-percent", "113", "--browser", executable]) == 0
    template = out / "paper.layout.json"
    batch = tmp_path / "all"
    assert figure.main([str(src), "--out", str(batch), "--layout", str(template), "--preset", "all",
                        "--format", "svg", "--editor", "--browser", executable]) == 0
    assert json.loads((batch / "paper.layout.json").read_bytes()) == json.loads(template.read_bytes())
    assert (batch / "paper.svg").read_bytes() == (out / "paper.svg").read_bytes()
    video = json.loads((batch / "video.layout.json").read_bytes())
    assert video["transparent"] and not video["mono"]
    with offline(executable, batch / "figure.html") as page:
        assert page.locator("#stroke").input_value() == "113"
        assert page.locator("#stroke-value").inner_text() == "113%"
        assert page.locator("#mono").is_checked()


def _layout(page):
    return json.loads(download(page, "#save-layout"))


def test_each_use_comes_back_as_it_was_last_set(executable, tmp_path):
    """Paper 138 % -> video -> paper keeps 138 %. A use opens with its defaults, and only Reset brings them back."""
    src = put(tmp_path / "input.json", section())
    out = tmp_path / "editor"
    assert figure.main([str(src), "--out", str(out), "--format", "html"]) == 0
    with offline(executable, out / "figure.html") as page:
        page.set_viewport_size({"width": 1250, "height": 880})
        use, stroke = page.locator("#preset"), page.locator("#stroke")
        use.select_option("article")
        page.locator("#detail").select_option(index=2)
        page.locator("#arrows").check()
        page.locator("#dpi").select_option("300")
        page.locator("#scale").check()
        stroke.fill("138")
        article, drawing = _layout(page), download(page, "#save-svg")
        assert (article["stroke_percent"], article["png_dpi"], article["scale"]) == (138, 300, True)

        use.select_option("video")
        video = _layout(page)
        assert (video["stroke_percent"], video["png_dpi"], video["scale"], video["transparent"]) == (100, 600, False, True)
        assert all(video[k] == article[k] for k in ("detail", "magnification", "arrows", "labels", "wavelength_nm"))
        stroke.fill("150")
        page.locator("#magnify").select_option("8")
        use.select_option("article")
        assert (stroke.input_value(), page.locator("#stroke-value").inner_text()) == ("138", "138%")
        assert _layout(page) == {**article, "magnification": 8}  # shared by every use
        page.locator("#magnify").select_option("4")
        assert download(page, "#save-svg") == drawing

        # Undo walks back through the uses, and an undone edit is not what a use was last set to.
        for _ in range(4):
            page.locator("#undo").click()
        assert _layout(page) == video
        use.select_option("article")
        use.select_option("video")
        assert stroke.input_value() == "100"
        for _ in range(2):
            page.locator("#undo").click()
        assert _layout(page) == video

        # An imported layout sets its own use. Undoing the import forgets that again.
        page.locator("#layout-file").set_input_files(put(tmp_path / "wide.json", {**article, "stroke_percent": 171}))
        page.locator('#preset:has(option[value="article"]:checked)').wait_for()
        use.select_option("video")
        use.select_option("article")
        assert stroke.input_value() == "171"
        for _ in range(3):
            page.locator("#undo").click()
        use.select_option("article")
        assert stroke.input_value() == "138"

        # Reset returns to this use's defaults and leaves the other ones alone.
        use.select_option("video")
        stroke.fill("120")
        use.select_option("article")
        page.locator("#reset").click()
        assert (stroke.input_value(), page.locator("#dpi").input_value()) == ("100", "600")
        use.select_option("video")
        assert stroke.input_value() == "120"
        use.select_option("article")
        assert stroke.input_value() == "100"

        # Another file is another session.
        page.locator("#data-file").set_input_files(put(tmp_path / "next.json", section()))
        page.locator('#source-name:text-is("next.json")').wait_for()
        use.select_option("video")
        assert stroke.input_value() == "100"


def test_a_section_change_keeps_the_use_and_its_settings(executable, tmp_path):
    """Edits of a cut return with it. The use and its line weight are those last set, whatever the cut was."""
    from pathlib import Path

    project = Path(__file__).resolve().parents[1] / "cases" / "cylindrical-light-sheet" / "project.json"
    out = tmp_path / "editor"
    assert figure.main([str(project), "--evaluate", "--out", str(out), "--format", "html"]) == 0
    with offline(executable, out / "figure.html") as page:
        page.set_viewport_size({"width": 1250, "height": 880})
        use, plane, stroke = (page.locator(k) for k in ("#preset", "#plane", "#stroke"))
        first = plane.input_value()
        second = next(v for v in ("XZ", "YZ") if v != first)
        page.locator("#label").fill("first cut")
        page.locator("#label").press("Enter")
        detail, magnify = page.locator("#detail"), page.locator("#magnify")
        detail.select_option(index=2)
        magnify.select_option("16")
        enlarged = detail.input_value()
        plane.select_option(second)
        detail.select_option(index=2)
        assert magnify.input_value() == "16"
        magnify.select_option("2")
        stroke.fill("138")
        use.select_option("video")
        plane.select_option(first)
        assert use.input_value() == "video"
        assert _layout(page)["labels"][0]["name"] == "first cut"
        assert (detail.input_value(), magnify.input_value()) == (enlarged, "16")
        use.select_option("paper")
        assert stroke.input_value() == "138"
        plane.select_option(second)
        layout = _layout(page)
        assert (layout["plane"], layout["preset"], layout["stroke_percent"]) == (second, "paper", 138)
        assert layout["labels"][0]["name"] is None


def _alpha(png):
    """The transparency of a corner and the most opaque pixel."""
    from PIL import Image

    with Image.open(io.BytesIO(png)) as image:
        assert image.mode == "RGBA"
        alpha = image.getchannel("A")
        return alpha.getpixel((0, 0)), alpha.getextrema()[1]


@pytest.fixture
def studio(executable, tmp_path):
    pytest.importorskip("PIL.Image")
    out = tmp_path / "editor"
    assert figure.main([str(put(tmp_path / "input.json", section())), "--out", str(out), "--format", "html"]) == 0
    with offline(executable, out / "figure.html") as page:
        page.set_viewport_size({"width": 1250, "height": 880})
        page.locator("#preset").select_option("video")
        page.locator("#dpi").select_option("300")
        yield page


def test_export_all_layers_writes_one_archive_of_registered_plates(studio):
    page = studio
    single = {}
    for part in ("", "optics", "labels", "rays"):
        page.locator("#layer").select_option(part)
        single[part or "composite"] = download(page, "#save-png")
    page.locator("#zoom-in").click()
    before = page.locator("#layer").input_value(), page.locator("#fit").inner_text()
    with page.expect_download() as result:
        page.locator("#export-layers").click()
    assert result.value.suggested_filename == "input_video_XZ_layers.zip"
    page.locator("#export-layers:enabled").wait_for()
    assert "Skipped" not in page.locator("#message").inner_text()
    assert (page.locator("#layer").input_value(), page.locator("#fit").inner_text()) == before == ("rays", "125%")

    with zipfile.ZipFile(result.value.path()) as archive:
        assert archive.testzip() is None
        plates = {name: archive.read(name) for name in archive.namelist()}
    assert list(plates) == [f"input_video_XZ_{part}.png" for part in ("composite", "optics", "rays", "labels")]
    for name, png in plates.items():
        assert png == single[name.removesuffix(".png").rsplit("_", 1)[1]]  # the same picture as a single export
        assert struct.unpack(">II", png[16:24]) == (1920, 1080)
        corner, most = _alpha(png)
        assert corner == 0 and most > 200, name

    # An empty layer is left out by name.
    page.locator("#layer").select_option("")
    page.locator("#annotate").uncheck()
    with page.expect_download() as result:
        page.locator("#export-layers").click()
    page.locator("#message", has_text="Skipped empty layers: Annotations").wait_for()
    assert page.locator("#message").inner_text() == "Download requested\nSkipped empty layers: Annotations"
    with zipfile.ZipFile(result.value.path()) as archive:
        assert archive.testzip() is None
        assert [n.rsplit("_", 1)[1] for n in archive.namelist()] == ["composite.png", "optics.png", "rays.png"]
    page.locator("#preset").select_option("paper")
    assert page.locator("#export-layers").is_hidden()


def test_preview_backdrop_never_reaches_the_files(studio):
    from PIL import Image

    page = studio
    files = [download(page, button) for button in ("#save-png", "#save-layout")]
    # The corner of the sheet is transparent, so a screenshot shows what lies behind it.
    seen = {}
    for backdrop in ("white", "dark", "checker"):
        page.locator("#backdrop").select_option(backdrop)
        with Image.open(io.BytesIO(page.locator("#artboard").screenshot())) as image:
            seen[backdrop] = {c for _, c in image.convert("RGB").crop((4, 4, 34, 34)).getcolors()}
        assert [download(page, button) for button in ("#save-png", "#save-layout")] == files
    assert seen["white"] == {(255, 255, 255)} and seen["dark"] == {(13, 28, 43)}
    assert len(seen["checker"]) > 1
    page.locator("#transparent").uncheck()
    assert page.locator("#backdrop").is_hidden()


def test_a_failed_layer_export_never_reports_success(studio):
    page = studio
    downloads = []
    page.on("download", lambda d: downloads.append(d.suggested_filename))
    page.evaluate("""() => {
        const real = OSOFigureRender.png;
        OSOFigureRender.png = (sheet, part) => part === 'rays' ? Promise.reject(Error('no memory')) : real(sheet, part);
    }""")
    page.locator("#export-layers").click()
    page.locator('#message[data-error="true"]:text-is("no memory")').wait_for()
    assert page.locator("#export-layers").is_enabled() and downloads == []


def test_layout_keeps_ids_after_reorder_and_refuses_incompatible_input(executable, tmp_path):
    first = section()
    src = put(tmp_path / "input.json", first)
    out = tmp_path / "editor"
    assert figure.main([str(src), "--out", str(out), "--format", "html", "--language", "zh-CN"]) == 0
    with offline(executable, out / "figure.html") as page:
        page.set_viewport_size({"width": 1250, "height": 880})
        page.locator("#lock-frame").check()
        page.locator("#label").fill('胶合 <L> & "</script>"')
        page.locator("#label").press("Enter")
        loc = page.locator('[data-label="0"]')
        loc.drag_to(page.locator("#artboard"), target_position={"x": 240, "y": 65})
        layout = json.loads(download(page, "#save-layout"))
        assert layout["frame_mm"] and layout["labels"][0]["at"]
        assert layout["labels"][0]["name"] == '胶合 <L> & "</script>"'
        page.locator("#undo").click()
        assert json.loads(download(page, "#save-layout"))["labels"][0]["at"] is None
        page.locator("#redo").click()
        assert json.loads(download(page, "#save-layout")) == layout
        after = {**first, "elements": list(reversed(first["elements"]))}
        path = put(tmp_path / "revised.json", after)
        page.locator("#data-file").set_input_files(path)
        page.locator('#source-name:text-is("revised.json")').wait_for()
        template = put(tmp_path / "layout.json", layout)
        page.locator("#layout-file").set_input_files(template)
        page.locator('[data-label="1"]').filter(has_text="胶合").wait_for()
        assert json.loads(download(page, "#save-layout"))["labels"][1] == layout["labels"][0]
        saved = download(page, "#save-svg")
        page.locator("#layout-file").set_input_files(put(tmp_path / "bad.json", {**layout, "plane": "YZ"}))
        page.locator('#message[data-error="true"]').wait_for()
        assert download(page, "#save-svg") == saved
        assert "胶合 &lt;L&gt; &amp;" in saved.decode()
        assert not page.locator("#artboard script").count()
    # A locked shot never silently loses a receiver outside its saved physical window.
    after["observation_planes"][0]["z_mm"] += 12
    revised = put(tmp_path / "shift.json", after)
    dest = tmp_path / "refused"
    assert figure.main([str(revised), "--out", str(dest), "--layout", str(template),
                        "--format", "svg", "--browser", executable]) == 4
    assert not dest.exists()


def test_multiple_angle_sampling_and_empty_layers(executable, tmp_path):
    geometry = {**section(), "rays": []}
    fan = section()
    fan["rays"] = []
    for i in range(11):
        fan["rays"].append({"source_element_id": str(i), "path_id": "path",
                            "points": [[-i / 3, 0], [0, 10], [i / 3, 26]]})
    first = put(tmp_path / "fan.json", {"sections": [fan]})
    second = put(tmp_path / "blank.json", geometry)
    out = tmp_path / "batch"
    assert figure.main([str(first), str(second), "--out", str(out), "--fields", "three", "--layers",
                        "--format", "svg", "--mono", "--browser", executable]) == 0
    a, b = json.loads((out / "manifest.json").read_bytes())["sources"]
    assert a["outputs"][0]["ray_groups"] == 3
    assert b["outputs"][0]["ray_groups"] == 0
    assert "rays" not in b["outputs"][0]["files"]
    assert "stroke-dasharray" in (out / a["directory"] / "paper.svg").read_text(encoding="utf-8")


def test_orthogonal_sections_and_uv_working_plane(executable, tmp_path):
    """The cylinder and oblique DMD case both use the native Engine geometry and actual rays."""
    from pathlib import Path

    from os_optics import local

    from os_optics_kit import cases

    case_root = Path(__file__).resolve().parents[1] / "cases"
    cylinder = tmp_path / "pair"
    # A Project is only calculated when explicitly requested.
    assert figure.main([str(case_root / "cylindrical-light-sheet" / "project.json"), "--out", str(cylinder),
                        "--evaluate", "--plane", "paired", "--format", "svg", "--browser", executable]) == 0
    pair = json.loads((cylinder / "paper.layout.json").read_bytes())
    assert pair["plane"] == "XZ+YZ"
    assert {label["section"] for label in pair["labels"]} == {"XZ", "YZ"}
    svg = ET.parse(cylinder / "paper.svg").getroot()
    ids = [el.attrib["id"] for el in svg.iter() if "id" in el.attrib]
    assert len(ids) == len(set(ids))
    assert {"fig-1-section", "fig-2-section"} <= set(ids)

    case = case_root / "dmd-diffraction-orders"
    _, diff = cases.materialize_patterns(case, tmp_path)
    assert not diff
    run = tmp_path / "dmd"
    local.run_optical_project(json.loads((case / "project.json").read_bytes()), output_dir=run, pattern_dir=tmp_path)
    out = tmp_path / "oblique"
    assert figure.main([str(run), "--out", str(out), "--plane", "UV", "--lock-frame", "--format", "svg",
                        "--arrows", "--font-percent", "110", "--browser", executable]) == 0
    uv = json.loads((out / "paper.layout.json").read_bytes())
    assert uv["plane"] == "UV"
    assert uv["offset_mm"] == pytest.approx(0)
    assert [abs(x) for x in uv["basis"]["n"]] == pytest.approx([2**-.5, 2**-.5, 0])
    assert uv["font_percent"] == 110 and uv["arrows"]
    drawing = (out / "paper.svg").read_text(encoding="utf-8")
    assert "N = (" in drawing and "fig-1-direction" in drawing
    uv["basis"]["n"][0] *= -1
    template = put(tmp_path / "wrong.layout.json", uv)
    assert figure.main([str(run), "--out", str(tmp_path / "incompatible"), "--format", "svg", "--layout",
                        str(template), "--browser", executable]) == 4
