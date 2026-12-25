"""Figure output contract and offline packaging, without an Engine install or a browser."""
from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

from os_optics_kit import cli, figure
from os_optics_kit.viewer.server import KIT_ASSETS


def section():
    """Small explicit [t,z] section, two media and three recorded paths."""
    return {
        "schema": "opensci.optical_section", "schema_version": "1.0", "length_unit": "mm", "plane": "XZ",
        "elements": [
            {"element_id": "OBJ", "member_id": "L1", "media": [
                {"polygon": [[-4, 10], [0, 9], [4, 10], [4, 11], [-4, 11]]},
                {"polygon": [[-4, 11], [4, 11], [4, 12], [0, 13], [-4, 12]]},
            ]},
            {"element_id": "A", "model_kind": "APERTURE_STOP",
             "surfaces": [{"clear_aperture_ticks": [[-3, 16], [3, 16]]}]},
        ],
        "observation_planes": [{"observation_id": "D", "t_mm": [-4, 4], "z_mm": 26}],
        "rays": [{"source_element_id": "S", "path_id": "0", "role": role,
                  "points": [[t, 0], [t, 10], [t, 12], [0, 21], [-t * 5 / 9, 26]]}
                 for t, role in [(-2, "PUPIL"), (0, "CHIEF"), (2, "PUPIL")]],
    }


def put(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_dispatch_and_assets(capsys):
    assert cli.main(["figure", "--help"]) == 0
    assert "os-optics-kit figure" in capsys.readouterr().out
    html = figure._asset("figure.html")
    names = re.findall(r'(?:src|href)="/assets/([^"]+)"', html)
    assert set(names) == {"figure.css", "figure.js", *(f"{m}.js" for m in (*figure.GEOMETRY, *figure.DRAW))}
    assert set(names + ["figure.html", "figure-launcher.js", "figure-entry.css"]) <= set(KIT_ASSETS)
    assert all(figure._asset(name) for name in names)


def test_a_missing_source_is_reported_before_a_missing_browser(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(figure, "_browser", lambda *a: pytest.fail("Unexpected browser dependency"))
    assert figure.main([str(tmp_path / "gone"), "--out", str(tmp_path / "out")]) == 4
    error = json.loads(capsys.readouterr().err)["error"]
    assert error["code"] == "INPUT_NOT_FOUND" and "gone" in error["message"] and "does not exist" in error["message"]


def test_editor_only_escapes_data_and_never_starts_chromium(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(figure, "_browser", lambda *a: pytest.fail("Unexpected browser dependency"))
    document = section()
    sentinel = '</script><script>window.injected=true</script>&"'
    document["elements"][0]["label"] = sentinel
    path = put(tmp_path / "截面.json", document)
    out = tmp_path / "new"
    out.mkdir()
    assert cli.main(["figure", str(path), "--out", str(out), "--language", "zh-CN", "--format", "html"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["rendered"] is False and summary["sources"][0]["outputs"] == []
    assert json.loads((out / "manifest.json").read_bytes())["sources"] == summary["sources"]
    text = (out / "figure.html").read_text(encoding="utf-8")
    assert sentinel not in text and 'src="/assets/' not in text and 'href="/assets/' not in text
    assert str(tmp_path) not in text
    embedded = json.loads(text.split('id="figure-input">')[1].split("</script>")[0])
    assert embedded["scene"] == document and embedded["locale"] == "zh-CN"
    assert json.loads(path.read_bytes()) == document


def test_batch_names_are_independent_and_never_replace_existing_files(tmp_path, capsys):
    sources = []
    for sub in ["one", "two"]:
        folder = tmp_path / sub
        folder.mkdir()
        sources.append(str(put(folder / "geometry_2d.json", {"sections": [section()]})))
    out = tmp_path / "results"
    argv = [*sources, "--out", str(out), "--format", "html"]
    assert figure.main(argv) == 0
    answer = json.loads(capsys.readouterr().out)
    assert [row["directory"] for row in answer["sources"]] == ["001-geometry_2d", "002-geometry_2d"]
    sentinel = out / "001-geometry_2d" / "figure.html"
    sentinel.write_bytes(b"preserve")
    assert figure.main(argv) == 4
    assert sentinel.read_bytes() == b"preserve"
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "OUTPUT_EXISTS"


@pytest.mark.parametrize("args", [
    ["--dpi", "150"], ["--width-mm", "12"], ["--plane", "YY"], ["--preset", "all"],
    ["--layers"], ["--stroke-percent", "300"], ["--wavelength-nm", "NaN"],
    ["--section-index", "-1"], ["--detail", "waist", "--no-pupils"],
    ["--input-mm", "0"], ["--input-mm", "nan"],
])
def test_invalid_request_has_no_outputs(tmp_path, capsys, args):
    path = put(tmp_path / "input.json", section())
    out = tmp_path / "results"
    assert figure.main([str(path), "--out", str(out), "--format", "html", *args]) == 4
    streams = capsys.readouterr()
    assert streams.out == "" and json.loads(streams.err)["error"]["message"]
    assert not out.exists()


def test_section_choice_and_late_failure_are_transactional(tmp_path, capsys):
    source = put(tmp_path / "choices.json", {"sections": [section(), {**section(), "plane": "YZ"}]})
    project = put(tmp_path / "project.json", {"schema": "project"})
    out = tmp_path / "result"
    args = [str(source), "--format", "html", "--out", str(out)]
    assert figure.main(args) == 4
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "SECTION_REQUIRED"
    assert figure.main([str(source), str(project), *args[1:], "--section-index", "1"]) == 4
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "EVALUATION_REQUIRED"
    assert not out.exists()
    assert not list(tmp_path.glob(".figure-*"))
    assert figure.main([*args, "--section-index", "1"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert Path(result["manifest"]).is_file()
    html = (out / "figure.html").read_text(encoding="utf-8")
    data = json.loads(html.split('id="figure-input">')[1].split("</script>")[0])
    assert [s["plane"] for s in data["scene"]["sections"]] == ["YZ"]
