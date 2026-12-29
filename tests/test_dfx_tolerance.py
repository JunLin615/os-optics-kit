"""The caller supplies each tolerance and coverage assumption. No catalog or simulation is needed."""
from copy import deepcopy
import json

import pytest

from os_optics_kit import dfx_tool, tolerance_study as ts, workflow_common as wc
from os_optics_kit.dfx import profile
from os_optics_kit.dfx.tolerance import tolerance_spec
from os_optics_kit.study import tolerance_inputs as sampling

SPEC = {"seed": 73, "samples": 4, "parameters": [
    {"name": "radius", "nominal": -50, "unit": "mm", "ops": [
        {"op": "set_optical_model_value", "model_id": "L", "path": "/surfaces/1/radius_mm", "value": "$value"}]},
    {"name": "thickness", "nominal": 5000, "unit": "um", "ops": [
        {"op": "set_optical_model_value", "model_id": "L", "path": "/surfaces/1/vertex_z_mm", "value": "$value"}]}]}
MAPPING = {"parameters": {"radius": {"limit_id": "SCR.RADIUS_TOL.PRECISION.CNC", "center_offset": 0},
                          "thickness": {"limit_id": "SCR.CT_TOL.PRECISION.CNC", "center_offset": -10}},
           "by_basis": {"PUBLISHED_TYPICAL": {"kind": "uniform", "coverage": "hard"}}}


def test_explicit_half_bands_on_cli_and_api(tmp_path, capsys):
    original = deepcopy(SPEC)
    generated = tolerance_spec(profile.load(), original, MAPPING)
    assert original == SPEC and ts.spec_warning(generated) is None
    radius, thickness = generated["parameters"]
    assert radius["distribution"] == {"kind": "uniform", "low": -0.05, "high": 0.05}
    assert thickness["distribution"] == {"kind": "uniform", "low": -60, "high": 40}
    source = wc.write_json(tmp_path / "spec.json", dict(SPEC, base_project="project.json"))
    mapping = wc.write_json(tmp_path / "mapping.json", MAPPING)
    out = tmp_path / "new" / "study.json"
    args = ["profile", "tolerance", str(source), "--mapping", str(mapping), "--out", str(out)]
    assert dfx_tool.main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "WRITTEN"
    assert wc.read_json(out) == dict(generated, base_project="../project.json")
    assert dfx_tool.main(args) == 4
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "OUTPUT_EXISTS"
    generated["parameters"][0]["nominal"] = -55
    with pytest.raises(wc.WorkflowError, match="regenerate"):
        sampling.normalize_spec(generated)


def test_explicit_coverage_survives_seed_replay(tmp_path):
    pytest.importorskip("numpy")
    model = {"kind": "normal", "coverage_sigma": 2, "truncate_sigma": 4}
    spec = tolerance_spec(profile.load(), SPEC, dict(MAPPING, by_basis={"PUBLISHED_TYPICAL": model}))
    normalized = sampling.normalize_spec(spec)
    radius, thickness = normalized["parameters"]
    assert radius["distribution"]["sigma"] == .025
    assert thickness["distribution"]["bounds"] == [-110, 90]
    drawn = sampling.draw_samples(normalized["parameters"], 4, 73)
    sampling.write_samples(tmp_path, normalized, drawn)
    wc.write_json(tmp_path / "study.json", {"spec": spec, "normalized": normalized,
                                         "options": {"samples": 4, "seed": 73, "zero_tolerance": False}})
    assert ts.verify_samples(tmp_path)["status"] == "REPRODUCED"
    report = wc.read_json(tmp_path / "sampling.json")
    assert report["dfx_assumptions"]["rows"]["radius"]["assumption"] == model
    assert "caller assumptions" in " ".join(report["assumptions"])
    assert "zero tolerance overrides" in " ".join(sampling._assumptions(sampling.normalize_spec(spec, zero_tolerance=True)))


@pytest.mark.parametrize("model", [None, {"kind": "uniform"}, {"kind": "normal", "coverage_sigma": 2},
                                   {"kind": "normal", "coverage_sigma": 0, "truncate_sigma": 3}])
def test_no_implicit_distribution(model):
    with pytest.raises(wc.WorkflowError):
        tolerance_spec(profile.load(), SPEC, dict(MAPPING, by_basis={"PUBLISHED_TYPICAL": model}))


@pytest.mark.parametrize("ident", ["missing", "FAB.CT.MIN.PGM", "SCR.CT_TOL.PRECISION.OTHER_PROCESSES"])
def test_reject_unavailable_or_non_tolerance_limit(ident):
    mapping = deepcopy(MAPPING)
    mapping["parameters"]["thickness"]["limit_id"] = ident
    with pytest.raises(wc.WorkflowError):
        tolerance_spec(profile.load(), SPEC, mapping)


@pytest.mark.parametrize("change", [
    {"assumption": {"kind": "normal", "coverage_sigma": 2, "truncate_sigma": 4}},
    {"unit": "mm"}, {"center_offset": 150}, {"half_band": 20}, {"half_band": None},
])
def test_mapped_rows_must_describe_the_draws(change):
    spec = tolerance_spec(profile.load(), SPEC, MAPPING)
    spec["dfx_assumptions"]["rows"]["thickness"].update(change)
    with pytest.raises(wc.WorkflowError) as caught:
        sampling.normalize_spec(spec)
    assert caught.value.code == "SPEC_INVALID"


@pytest.mark.parametrize("key", ["coverage_sigma", "truncate_sigma"])
def test_normal_coverage_must_match_the_distribution(key):
    model = {"kind": "normal", "coverage_sigma": 2, "truncate_sigma": 4}
    spec = tolerance_spec(profile.load(), SPEC, dict(MAPPING, by_basis={"PUBLISHED_TYPICAL": model}))
    spec["dfx_assumptions"]["rows"]["radius"]["assumption"][key] = 3
    with pytest.raises(wc.WorkflowError, match="regenerate"):
        sampling.normalize_spec(spec)
