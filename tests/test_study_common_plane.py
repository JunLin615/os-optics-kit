"""Serialized, distinctly synthetic producer records exercise the Kit consumer, never optical accuracy."""
from __future__ import annotations

from copy import deepcopy
import json
import math

import pytest

from os_optics_kit import geometry3d as geo, workflow_common as wc
from os_optics_kit.delivery.native import physical_key
from os_optics_kit.study.imaging.assemblies import assemble, batch
from os_optics_kit.study.imaging.measurement import consume, evaluate, request
from scripts.common_plane_fixture import FIXTURE, SYNTHETIC, envelope, measured
from tests.test_study_assemblies import PROBE, VERSION, engine, fixture, need_snapshot


def design():
    d = fixture()
    d["profile"].update(FIXTURE["profile_overrides"])
    return d


def sample():
    d = design()
    t = batch(d["profile"], "development", FIXTURE["batch"], FIXTURE["seed"])
    return request(assemble(d, t, 0), 0, 129, SYNTHETIC)


def test_cannot_relabel_a_design_or_assembly_between_import_and_measurement():
    d = design()
    t = batch(d["profile"], "development", "bind", 3)
    unit = assemble(d, t, 0)
    for damaged in ({"unit": 1}, {"batch": {**t, "name": "changed"}}, {"key": "b" * 64},
                    {"errors": unit["errors"][1:]}, {"ttl_mm": "1"}, {"order": unit["order"][::-1]},
                    {"sample_id": "nominal"}, {"catalog": {}}, {"assembly_sha256": "a" * 64}):
        with pytest.raises(wc.WorkflowError):
            request({**unit, **damaged}, 0, 129, SYNTHETIC)
    d["project"]["components"][-1]["nominal_pose"]["position_mm"][2] = 7
    with pytest.raises(wc.WorkflowError, match="prescription changed"):
        assemble(d, t, 0)


@engine
def test_equal_numbers_give_one_request_and_every_focus_endpoint_is_within_travel():
    from os_optics_kit.study.imaging.focus import offsets

    d = design()
    whole = request(assemble(d), 0, 129, SYNTHETIC, quick=[0, 1])
    assert request(assemble(d), 0.0, 129, SYNTHETIC, quick=[0.0, 1.0])["request_hash"] == whole["request_hash"]
    # 3 * 1.1. Its endpoint in mm rounds up in binary.
    d["profile"]["half_stroke_um"] = 3.3000000000000003
    d = {k: v for k, v in d.items() if k in ("project", "key", "catalog", "profile")}
    unit = assemble(d, batch(d["profile"], "development", "stroke", 1), 0)
    for shift in offsets(d["profile"]["half_stroke_um"], 1):
        assert request(unit, shift, 129, SYNTHETIC)["labels"]["imaging"]["shift_mm"] == shift
    with pytest.raises(wc.WorkflowError, match="outside travel"):
        request(unit, 0.0034, 129, SYNTHETIC)


def test_a_stated_incident_area_must_explain_every_transmitted_fraction():
    req = sample()
    raw = measured(req)
    plain = consume(req, raw)["min_mtf"]
    area = 23.5
    raw["incident_area_mm2"] = area
    lines = [line for row in raw["fields"] for line in row["lines"]]
    for line in lines:
        line["transmitted_mm2"] = line["dc"] * area
    assert consume(req, raw)["min_mtf"] == plain
    lines[-1]["transmitted_mm2"] *= 1.01  # as if divided by a color's own clear area
    with pytest.raises(wc.WorkflowError, match="common incident area"):
        consume(req, raw)


def test_weighted_complex_both_axes_and_rotated_mapping():
    req = sample()
    raw = measured(req)
    assert req["labels"]["imaging"]["fields"][0]["axes"] == ["x", "y"]
    assert req["labels"]["imaging"]["fields"][1]["axes"] == ["radial", "perpendicular"]
    result = consume(json.loads(json.dumps(req)), json.loads(json.dumps(raw)))
    assert result["min_mtf"] == pytest.approx(1 / 3)
    assert consume(req, measured(req, equal_dc=True))["min_mtf"] == pytest.approx(.2)
    assert result["readings"]["f029/perpendicular"] > result["readings"]["f031/perpendicular"]
    assert result["readings"]["f029/illumination"] == pytest.approx(.89)
    assert result["readings"]["f031/illumination"] == pytest.approx(.81)
    assert result["diagnostics"][-1]["error_uv_mm"][1] > 0
    assert min(raw["fields"][0]["chief_uv_mm"]) < 0
    # Rotating the detector in its own plane also rotates its local coordinates.
    rotated = design()
    rotated["project"]["observations"][0]["pose"]["quaternion_wxyz"] = geo.axis_angle((0, 0, 1), math.pi / 2)
    rotated["key"] = physical_key(rotated["project"], rotated["catalog"])
    other = request(assemble(rotated), 0, 129, SYNTHETIC)
    turn = measured(other, rotation_deg=90)
    assert turn["fields"][29]["basis_uv"][0] == pytest.approx([0, -1], abs=1e-12)
    match = consume(other, turn)
    assert match["readings"]["f030/perpendicular"] == result["readings"]["f029/perpendicular"]
    assert match["readings"]["f032/illumination"] == result["readings"]["f031/illumination"]


def test_dark_line_rescaling_and_phase_cancellation():
    req = sample()
    raw = measured(req)
    row = raw["fields"][0]
    for line, z in zip(row["lines"], ([0, .8], [0, -.8], None), strict=True):
        line.update(dc=0 if z is None else line["dc"] * .6, otf=None if z is None else [z, [.1, 0]])
    row["mtf"] = [0, .1]
    assert consume(req, raw)["min_mtf"] == 0
    for line in row["lines"]:
        line["dc"] = 0
    with pytest.raises(wc.WorkflowError, match="zero combined DC"):
        consume(req, raw)


@pytest.mark.parametrize("quantity,factor", [("dc", 2), ("projected_sr", 100)])
def test_normalized_values_cannot_hide_impossible_absolute_flux(quantity, factor):
    req = sample()
    raw = measured(req)
    for field in raw["fields"]:
        for line in field["lines"]:
            line[quantity] *= factor
    with pytest.raises(wc.WorkflowError, match="passive"):
        consume(req, raw)


@pytest.mark.parametrize("aperture,axis,edge", [
    ({"shape": "circle", "radius_mm": .1}, "FAIL", "FAIL"),
    ({"shape": "circle", "radius_mm": 30, "obstruction_radius_mm": .15}, "FAIL", "PASS"),
    ({"shape": "rectangle", "half_width_mm": .02, "half_height_mm": .01, "center_offset_mm": [.12, -.08]},
     "PASS", "FAIL"),
])
def test_chief_must_land_in_the_active_sensor_area(aperture, axis, edge):
    d = design()
    d["project"]["observations"][0]["aperture"] = aperture
    d["key"] = physical_key(d["project"], d["catalog"])
    sample = request(assemble(d), 0, 129, SYNTHETIC)
    level = consume(sample, measured(sample))
    assert level["gates"]["f000/active_area"] == axis
    assert level["gates"]["f029/active_area"] == edge


@pytest.mark.parametrize("efl,expected", [(16.48, "PASS"), (15.52, "PASS"), (16.48001, "FAIL")])
def test_fractional_efl_limit_is_inclusive(monkeypatch, efl, expected):
    monkeypatch.setitem(FIXTURE, "f_eff_mm", efl)
    req = sample()
    assert consume(req, measured(req))["gates"]["efl"] == expected


@pytest.mark.parametrize("corrupt", ["normalization", "recenter", "field", "line", "orientation", "sensor",
                                    "chief", "illumination", "distortion", "lost", "producer", "focus", "order"])
def test_mismatched_evidence_cannot_pass(corrupt):
    req = sample()
    raw = deepcopy(measured(req))
    row = raw["fields"][-1]
    if corrupt == "normalization":
        row["mtf"][0] = .2
    elif corrupt == "recenter":
        row["lines"][1]["origin_uv_mm"][0] = .01
    elif corrupt == "field":
        row["direction"][1] *= -1
    elif corrupt == "line":
        row["lines"].pop()
    elif corrupt == "orientation":
        row["basis_uv"].reverse()
    elif corrupt == "sensor":
        row["point_xyz_mm"][2] += 1e-4
    elif corrupt == "chief":
        raw["chief_nm"] = 600
    elif corrupt == "illumination":
        row["relative_illumination"] += .001
    elif corrupt == "distortion":
        row["distortion"] += .001
    elif corrupt == "lost":
        row["lost_rays"] = {"unexplained": 1}
    elif corrupt == "producer":
        raw["producer"]["revision"] = "other"
    elif corrupt == "focus":
        req["labels"]["focus_lock"]["focus_mm"] = 1
    elif corrupt == "order":
        raw["fields"].reverse()
    with pytest.raises(wc.WorkflowError):
        consume(req, raw)


@engine
def test_refine_any_field_axis_and_decision_flip_at_fixed_sensor():
    nominal = assemble(design())
    def readings(sample):
        density = sample["labels"]["imaging"]["pupil_samples"]
        mtf = {129: .219, 257: .221, 513: .226}[density]
        return measured(sample, mtf=lambda f: [.5, mtf if f["id"] == "f018" else .4])

    r = evaluate(nominal, 0, SYNTHETIC, readings)
    assert [level["samples"] for level in r["levels"]] == [129, 257, 513]
    assert r["comparisons"][0]["flips"] == ["f018/perpendicular/mtf"]
    assert r["comparisons"][0]["exceeded"] == []
    assert r["status"] == "CONVERGED" and r["outcome"] == "PASS" and r["limiting"] == "f018/perpendicular"
    assert r["min_mtf"] == .226
    assert all(level["focus_lock"]["focus_mm"] == 0 for level in r["levels"])
    assert len({level["focus_lock"]["request_hash"] for level in r["levels"]}) == 3

    def oscillate(sample):
        middle = sample["labels"]["imaging"]["pupil_samples"] == 257
        return measured(sample, illumination_delta=.012 if middle else 0)

    r = evaluate(nominal, 0, SYNTHETIC, oscillate)
    assert r["status"] == r["outcome"] == "UNKNOWN"
    assert r["min_mtf"] is None and r["comparisons"][-1]["exceeded"] == [f"f{i:03d}/illumination" for i in range(1, 33)]
    r = evaluate(nominal, 0, SYNTHETIC, lambda s: measured(
        s, mtf=(.381 if s["labels"]["imaging"]["pupil_samples"] == 257 else .379, .4)))
    assert r["comparisons"][-1]["flips"] == ["target_mtf"] and r["outcome"] == "UNKNOWN"
    r = evaluate(nominal, 0, SYNTHETIC, measured)
    assert len(r["levels"]) == 2 and r["outcome"] == "PASS"
    assert evaluate(assemble(fixture()), 0, SYNTHETIC, measured)["outcome"] == "UNKNOWN"


@engine
def test_only_physical_veto_settles_early_failure():
    nominal = assemble(design())
    for mode in ("UNSUPPORTED", "UNKNOWN", "EXECUTION_ERROR"):
        r = evaluate(nominal, 0, SYNTHETIC, lambda s: envelope(s, mode, reason="TEST"))
        assert r["status"] == mode and r["outcome"] == "UNKNOWN"
        assert len(r["levels"]) == (3 if mode == "UNKNOWN" else 1)
    with pytest.raises(wc.WorkflowError):
        evaluate(nominal, 0, SYNTHETIC, lambda s: envelope(s, "OBSTRUCTED", reason="no returned rays"))
    for site, evidence in (("unrelated", "fixture"), ("STOP", True), (True, "fixture")):
        q = request(nominal, 0, 129, SYNTHETIC)
        proof = {"kind": "INDEPENDENT_PHYSICAL_VETO", "surface": site, "field": "f001", "evidence": evidence}
        with pytest.raises(wc.WorkflowError, match="physical veto"):
            consume(q, envelope(q, "OBSTRUCTED", reason="opaque", proof=proof))
    r = evaluate(nominal, 0, SYNTHETIC, lambda s: envelope(
        s, "OBSTRUCTED", reason="blocked", proof={"kind": "INDEPENDENT_PHYSICAL_VETO", "surface": "STOP",
                                                  "field": "f001", "evidence": "fixture-only opaque cover"}))
    assert r["status"] == "PHYSICAL_VETO" and r["outcome"] == "FAIL" and len(r["levels"]) == 1


@engine
def test_serialized_exchange_rotates_the_same_perturbed_stack_and_requires_both_diagnostics(tmp_path):
    from os_optics_kit.study.imaging import import_prescription
    from os_optics_kit.study.imaging.measurement import producer
    from scripts import imaging_exchange as exchange

    need_snapshot(VERSION)
    p = design()["profile"]
    d = import_prescription(PROBE, p, VERSION)
    unit = assemble(d, batch(p, "development", "turn", 7), 0)
    turn = exchange.rotated(unit)
    for before, after in zip(unit["project"]["components"], turn["project"]["components"], strict=True):
        a, b = (item["nominal_pose"] for item in (before, after))
        x, y, z = a["position_mm"]
        assert b["position_mm"] == pytest.approx([-y, x, z], abs=1e-12)
        u, v, w = geo.frame(a["quaternion_wxyz"])[2]
        assert geo.frame(b["quaternion_wxyz"])[2] == pytest.approx([-v, u, w], abs=1e-12)
    exchange.write_inputs(tmp_path, unit, turn, SYNTHETIC)
    assert len(list((tmp_path / "requests").glob("*.json"))) == 9  # two poses and the unresolved case
    exchange.synthetic_responses(tmp_path, unit, turn)
    report, results = exchange.check(tmp_path, unit, turn, SYNTHETIC)
    assert report["rotation"]["chief_delta_mm"] < 1e-12
    assert report["rotation"]["efl_delta_mm"] == report["rotation"]["f_number_delta"] == 0
    assert report["rotation"]["opposite_mtf"] == pytest.approx(.08)
    assert report["obstruction"] == "OBSTRUCTED" and report["refinement"] == "UNKNOWN"
    assert results["original"]["levels"][-1]["samples"] == 257
    with pytest.raises(wc.WorkflowError, match="analytic spectral"):
        exchange.check(tmp_path, unit, turn, producer("engine", "fake", "a" * 40, wheel_sha256="b" * 64))
    for n in p["pupil_samples"]:
        sample = request(turn, 0, n, SYNTHETIC)
        changed = measured(sample, rotation_deg=90)
        changed["f_number"] = 30
        wc.write_json(tmp_path / (sample["request_hash"] + ".json"), changed)
    with pytest.raises(wc.WorkflowError, match="rotated optical gates differ") as error:
        exchange.check(tmp_path, unit, turn, SYNTHETIC)
    assert error.value.details["gate_flips"] == ["f_number"]
    # A rigid rotation preserves the first-order values even with both answers inside the same gates.
    for n in p["pupil_samples"]:
        sample = request(turn, 0, n, SYNTHETIC)
        changed = measured(sample, rotation_deg=90)
        changed["f_number"] = 2.7
        wc.write_json(tmp_path / (sample["request_hash"] + ".json"), changed)
    with pytest.raises(wc.WorkflowError, match="rotated optical quantities differ") as error:
        exchange.check(tmp_path, unit, turn, SYNTHETIC)
    assert error.value.details["gate_flips"] == []
    exchange.synthetic_responses(tmp_path, unit, turn)
    blocked = tmp_path / "obstruction/request.json"
    native = wc.read_json(blocked)
    wc.write_json(blocked, request(unit, 0, 129, SYNTHETIC))
    with pytest.raises(wc.WorkflowError, match="different obstruction request"):
        exchange.check(tmp_path, unit, turn, SYNTHETIC)
    wc.write_json(blocked, native)
    hard = exchange.unresolved(unit)
    for n in (129, 257):
        sample = request(hard, 0, n, SYNTHETIC)
        wc.write_json(tmp_path / "unresolved" / (sample["request_hash"] + ".json"), measured(sample))
    with pytest.raises(wc.WorkflowError, match="missing unresolved"):
        exchange.check(tmp_path, unit, turn, SYNTHETIC)
    for n in p["pupil_samples"]:
        sample = request(hard, 0, n, SYNTHETIC)
        wc.write_json(tmp_path / "unresolved" / (sample["request_hash"] + ".json"),
                      envelope(sample, "UNKNOWN", reason="not attempted"))
    with pytest.raises(wc.WorkflowError, match="missing unresolved"):
        exchange.check(tmp_path, unit, turn, SYNTHETIC)


@engine
def test_real_engine_clips_the_three_launches_without_claiming_a_pupil_veto(tmp_path):
    from os_optics_kit.study.imaging import import_prescription
    from scripts.imaging_exchange import obstruction_request
    from scripts.imaging_probe import stop_diagnostic

    need_snapshot(VERSION)
    d = import_prescription(PROBE, design()["profile"], VERSION)
    req = obstruction_request(assemble(d), SYNTHETIC)
    row = stop_diagnostic(tmp_path / "native", req)
    assert row["request_hash"] == req["request_hash"] and row["common_plane"] == "UNASSESSED"
    assert row["arrivals"] == 0 and row["conserved"] and row["issues"]["CLIPPED"] == 3
    assert row["clipped_W"] == row["input_W"] == pytest.approx(1e-3)
    assert sorted((line["wavelength_nm"], line["sinks"]["CLIPPED"]) for line in row["lines"]) == [
        (486.13, .00025), (587.56, .0005), (656.27, .00025)]
