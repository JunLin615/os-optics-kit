"""Offline material discovery, selection and handoff from the skill's scratch example."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from os_optics_kit import architecture, cli, design_mode
from tests.workflow_fixtures import invoke


@pytest.fixture
def library(tmp_path, monkeypatch):
    directory = tmp_path / "user"
    directory.mkdir()
    monkeypatch.setenv(design_mode.ENV_SETTINGS, str(directory / "settings.json"))
    monkeypatch.setenv(design_mode.ENV_LENS, "off")
    monkeypatch.chdir(tmp_path)
    return directory / "materials.json"


def materials(*args):
    code, result, err = invoke(cli.main, ["materials", *args])
    assert code == 0, err
    return result


def example(page):
    path = Path(__file__).resolve().parents[1] / "skills/optical-design" / page
    return json.loads(path.read_text(encoding="utf-8").split("```json")[1].split("```")[0])


def test_absent_without_engine_or_settings(library):
    assert materials() == {"installed": False, "count": 0, "source": str(library), "status": "COMPLETED"}
    assert not library.exists()
    assert not design_mode.settings_path().exists()


def test_select_and_embed_native_record(library, monkeypatch):
    pytest.importorskip("os_optics")
    from os_optics.native_library.materials import MaterialResolver

    def no_catalog(*args):
        pytest.fail("unexpected public catalog request")

    monkeypatch.setattr(MaterialResolver, "catalog", no_catalog)
    library.write_text(json.dumps(example("tools/materials.md")), encoding="utf-8")
    spec = example("workflows/design-from-scratch.md")
    assert design_mode.describe()["lens_guidance"] == "off"
    native = materials("--id", "DEMO")["material"]
    native.update(copied_from={"catalog_version": "2026-01-01.1", "material_id": "DEMO",
                               "source_edition": "Synthetic fixture"}, absorption_coefficient_per_mm="0.001")
    other = {"material_id": "RED", "valid_band_nm": [600, 700], "constant_index": 1.5}
    library.write_text(json.dumps([native, other]), encoding="utf-8")
    assert materials() == {"installed": True, "count": 2, "source": str(library), "status": "COMPLETED"}
    assert materials("--list", "--offset", "1", "--limit", "1")["items"][0]["material_id"] == "RED"
    found = materials("--list", "--nm", "400", "700")
    assert found["matches"] == 1 and found["items"][0]["material_id"] == "DEMO"
    selected = materials("--id", "DEMO", "--nm", "486", "550", "656")
    assert selected["material"] == native
    assert len({r["index"] for r in selected["indices"]}) == 3
    spec["groups"][1]["material"] = selected["material"]
    trial = architecture.run(spec, Path("local"))
    assert trial["reason"] == "RECOVERED"
    assert trial["trace"]["identity"]["catalog_version"] is None
    assert trial["trace"]["arrivals"][0]["on_path"]
    project = json.loads(Path("local/trial/project.json").read_bytes())
    assert project["model_materials"] == [native]


def test_decimal_precision(library):
    pytest.importorskip("os_optics")
    library.write_text('[{"material_id":"A1","valid_band_nm":[400,700],'
                       '"constant_index":1.51234567890123456789}]', encoding="utf-8")
    dispersion = materials("--id", "A1")["material"]["dispersion"]
    assert dispersion["refractive_index"] == "1.51234567890123456789"


def test_bad_input_never_substitutes_another_glass(library):
    pytest.importorskip("os_optics")
    rows = example("tools/materials.md")
    for records, args, reason in [
        (rows + rows, [], "MATERIALS_INVALID"),
        ([{"catalog": "DEMO"}], [], "MATERIALS_INVALID"),
        ([{"dispersion": {}}], [], "MATERIALS_INVALID"),
        (rows, ["--id", "UNKNOWN"], "MATERIAL_NOT_FOUND"),
        (rows, ["--id", "DEMO", "--nm", "550", "701"], "INDEX_UNAVAILABLE"),
        (rows, ["--list", "--nm", "NaN"], "ARGUMENTS_INVALID"),
    ]:
        library.write_text(json.dumps(records), encoding="utf-8")
        code, output, err = invoke(cli.main, ["materials", *args])
        assert code == 4 and output is None and json.loads(err)["error"]["code"] == reason
