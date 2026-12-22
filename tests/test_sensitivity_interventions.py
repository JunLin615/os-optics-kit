"""Paired group interventions, controls, feedback and missing evidence."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from os_optics_kit import sensitivity_analysis as sa, study_tool, tolerance_study as ts, workflow_common as wc
from os_optics_kit.study import interventions as iv, store

engine = pytest.mark.skipif(importlib.util.find_spec("os_optics") is None, reason="requires os_optics")
EXAMPLE = Path(__file__).resolve().parents[1] / "cases/expansion-focus/studies/tolerance_expander_refocus.json"


def _spec():
    spec = wc.read_json(EXAMPLE)
    spec["samples"] = 1
    spec["targets"] = ["spot_radius"]
    spec["parameters"] = [spec["parameters"][0]]
    spec["parameters"][0]["distribution"] = {"kind": "uniform", "low": -1.95, "high": -1.95}
    spec["compensation"]["compensators"][0]["tolerance"] = 0.03
    return spec


def _record(*values):
    targets = [{"id": name, "metric": "beam_radius_mm", "unit": "mm", "bounds": {"maximum": 1},
                "value": v, "status": "UNKNOWN" if v is None else "PASS" if v <= 1 else "FAIL",
                "assessment": "INDETERMINATE" if v is None else "MET" if v <= 1 else "UNMET"}
               for name, v in zip(("a", "b", "c"), values)]
    return {"status": "PASS", "execution": {"outcome": "COMPLETED"}, "targets": targets,
            "selected_targets": [r["id"] for r in targets]}


def test_overlap_and_worst_only_count_definite_measurements():
    views = {name: iv._view(_record(*values), None, ["a", "b", "c"])
             for name, values in {"both": [1.2, 1.1, 1], "one": [0.9, 1.4, 1.0],
                                  "partial": [1.3, None, 1], "missing": [0.9, None, 0.8]}.items()}
    assert views["both"]["outcome"] == views["partial"]["outcome"] == "FAIL"
    assert views["missing"]["outcome"] == "UNKNOWN"
    assert views["both"]["worst"][0]["target"] == "a"
    assert views["one"]["worst"][0]["target"] == "b"
    assert views["one"]["worst"][0]["margin"] == pytest.approx(-0.4)
    moved = iv._worst_changes(views["both"], views["one"])[0]
    assert moved["changed"] and moved["before"] == [None, "a"] and moved["after"] == [None, "b"]
    assert moved["margin_delta"] == pytest.approx(-0.2)
    overlap = iv._overlap(views)
    assert overlap["multiple_failure_ids"] == ["both"]
    a, b = overlap["components"]
    assert (a["failed"], a["exclusive"], a["overlap"]) == (2, 0, 1)
    assert (b["failed"], b["exclusive"], b["overlap"]) == (2, 1, 1)


def test_assembly_and_policy_are_distinct_failures_and_diagnostics_are_never_scored():
    condition = {"name": "near", "distance_mm": 100, "nominal_focus_mm": 0}
    plan = {"conditions": [condition], "compensators": [{"name": "focus", "bounds": [-1, 1]}],
            "components": [{"target": "center", "use": "focus", "unit": "1", "operator": ">", "threshold": 0.2},
                           {"target": "edge", "use": "diagnostic", "unit": "1"}],
            "assembly": {}, "acceptance_enabled": True,
            "objective": [], "max_evaluations": 20, "max_sweeps": 1, "cost_tolerance": 1e-6}
    lock = iv.agg.focus_lock("s0001", None, condition, 0.1, request_hash="request")
    item = {**condition, "state": "SOLVED", "focus_mm": 0.1,
            "optics": {"lock": lock, "readings": [{"target": "center", "value": 0.4, "unit": "1",
                                                    "value_kind": "EXACT"}]},
            "assembly": {"outcome": "FAIL", "lock": lock},
            "constraint_policy": {"outcome": "FAIL", "lock": lock}}
    record = {"sample_id": "s0001", "request_hash": "request",
              "compensation": {"conditions": [item], "plan_sha256": iv.cm.plan_identity(plan),
                               "request_hash": "request"}}
    view = iv._view(record, plan, [])
    assert view["outcome"] == "FAIL" and not view["unresolved"]
    assert {entry["check"] for entry in view["failed"]} == {"mechanical", "policy"}
    assert iv._overlap({"s0001": view})["multiple_failure_ids"] == ["s0001"]
    item["assembly"]["outcome"] = item["constraint_policy"]["outcome"] = "PASS"
    assert iv._view(record, plan, [])["outcome"] == "PASS"


def test_paired_gain_loss_and_unknown_cannot_cancel_into_success():
    def sides(*values):
        return {str(i): {"outcome": value} for i, value in enumerate(values)}

    counts = iv._comparison(sides("PASS", "FAIL", "UNKNOWN", "FAIL"), sides("FAIL", "PASS", "PASS", "UNKNOWN"))
    assert counts["net_gain"] == 0
    assert counts["gain_ids"] == ["1"] and counts["loss_ids"] == ["0"]
    assert counts["unknown_ids"] == ["2", "3"] and counts["n"] == 4


def test_unsolved_is_not_the_as_built_pass_and_missing_command_is_not_zero(tmp_path):
    plan = {"compensators": [{"name": "focus", "bounds": [-1, 1]}]}
    record = {**_record(0.5), "compensation": {"state": "FAILED", "reason": {"code": "BOUNDS_HIT"}}}
    view = iv._view(record, plan, ["a"])
    assert view["outcome"] == "UNKNOWN" and view["commands"] == {} and view["reason"] == "BOUNDS_HIT"
    record["compensation"] = {"state": "SOLVED", "compensators": {}}
    assert iv._view(record, plan, ["a"])["reason"] == "MISSING_COMMAND"
    for commands, code in [({}, "MISSING_COMMAND"), ({"focus": 1.01}, "COMMAND_OUT_OF_BOUNDS")]:
        refused = iv._held({}, tmp_path, plan, commands, lambda *args: pytest.fail("must not run"), None)
        assert refused["error"]["code"] == code


def test_quantize_before_bias_and_retain_invalid_gradient():
    plan = {"compensators": [{"name": "focus", "unit": "mm"}]}
    spec = {"command_steps": {"focus": {"value": 10, "unit": "um"}}, "command_bias": {"focus": 0.001}}
    changes = iv._adjustments(spec, plan)
    assert iv._adjust({"focus": -0.025}, changes) == {"focus": -0.019}
    assert iv._adjust({}, changes) == {}
    with pytest.raises(wc.WorkflowError):
        iv._adjustments({"command_steps": {"focus": 0}}, plan)
    with pytest.raises(wc.WorkflowError):
        iv._adjustments({"command_steps": {"focus": {"value": 1, "unit": "deg"}}}, plan)
    gradient = {"terms": {"a": {"x": {"derivative": 2, "target_unit": "mm"}},
                          "b": {"x": {"derivative": None, "target_unit": "mm"}}}}
    saved = {"as_built": {"a": 3, "b": 2}, "offsets": {"x": 0.5}}
    check = iv._model_check(gradient, ["x"], saved, {"a": 4, "b": 3})
    assert check["a"]["opposite_sign"] and check["a"]["residual"] == 2
    assert check["b"]["opposite_sign"] is None and check["b"]["predicted_delta"] is None


def test_physical_group_cannot_be_split_or_counted_twice():
    normalized = {"physical_groups": [{"id": "shift", "channels": {"x": ["dx", "dx2"], "y": ["dy"]}}]}
    assert iv._groups({"groups": {"all": ["shift"]}}, normalized)["all"] == ["dx", "dx2", "dy"]
    for keys in (["dx"], ["shift", "shift"], ["unlisted"]):
        with pytest.raises(wc.WorkflowError):
            iv._groups({"groups": {"bad": keys}}, normalized)


@engine
def test_retrace_with_original_focus_can_lose_a_pass_that_resolving_recovers(tmp_path, capsys, monkeypatch):
    """A real lens translation and refocus. Even removing the only error can make a held command worse."""
    spec = _spec()
    source, out = tmp_path / "source", tmp_path / "out"
    ts.run_tolerance(spec, source, evaluator="session", plots=False, report=False)
    before = {path: wc.sha256_file(path) for path in source.rglob("*") if path.is_file()}
    options = {"groups": {"control": [], "axial": ["L2_axial"]},
               "command_steps": {"refocus": {"value": 100, "unit": "um"}}}
    path = wc.write_json(tmp_path / "groups.json", options)
    monkeypatch.setattr(ts, "draw_samples", lambda *args: pytest.fail("must reuse saved offsets"))
    assert sa.main([str(path), "--intervene", str(source), "--out", str(out), "--plan-only"]) == 0
    assert json.loads(capsys.readouterr().out)["samples"] == 3
    assert study_tool.main(["run", str(out)]) == 0
    brief = json.loads(capsys.readouterr().out)
    assert brief["groups"]["axial"]["held"]["loss"] == 1
    summary = wc.read_json(out / "summary.json")
    control, axial = (summary["groups"][key] for key in ("control", "axial"))
    original = summary["baseline"]["s0001"]
    assert original["outcome"] == "PASS"
    held = control["stages"]["held"]["s0001"]
    assert held["commands"] == original["commands"] and held["worst"] == original["worst"]
    assert axial["stages"]["held"]["s0001"]["commands"] == original["commands"]
    assert axial["contrasts"]["feedback"]["gain_ids"] == ["s0001"]
    assert summary["rows"][1]["feedback:transition"] == "gain"
    assert axial["contrasts"]["recompensated"]["same_pass"] == 1
    assert axial["losses_vs_subset"]["control"]["held"] == ["s0001"]
    assert store.read_record(out, "i0002")["parameters"]["L2_axial"]["offset"] == 0
    assert (out / "samples/i0002/adjusted/project.json").is_file()
    assert (out / "samples/i0002/held/project.json").is_file()
    assert (out / "samples/i0002/compensated/project.json").is_file()
    adjusted = axial["stages"]["adjusted"]["s0001"]["commands"]["refocus"]
    assert adjusted == round(original["commands"]["refocus"], 1)
    assert {path: wc.sha256_file(path) for path in source.rglob("*") if path.is_file()} == before
    monkeypatch.setattr(iv, "evaluate_session", lambda *args: pytest.fail("offline aggregation retraced"))
    assert study_tool.aggregate_study(out)[0]["groups"] == summary["groups"]
    sample = store.read_record(out, "i0002")
    sample["fixed_stages"]["held"] = store.read_record(out, "i0001")["fixed_stages"]["held"]
    wc.write_json(store.sample_path(out, "i0002"), sample)
    replay = iv.aggregate(out)
    mismatched = replay["groups"]["axial"]["stages"]["held"]["s0001"]
    assert mismatched["outcome"] == "UNKNOWN" and mismatched["reason"] == "COMMAND_IDENTITY_MISMATCH"


@engine
def test_local_derivative_checked_on_as_built_retrace_and_no_input_overwrite(tmp_path):
    spec = _spec()
    spec["parameters"][0]["distribution"].update(low=1.95, high=1.95)
    source, local, out = tmp_path / "source", tmp_path / "local", tmp_path / "out"
    ts.run_tolerance(spec, source, compensation=False, plots=False, report=False)
    sa.run_sensitivity({k: spec[k] for k in ("parameters", "design", "targets")}, local, plots=False, report=False)
    options = {"groups": {"axial": ["L2_axial"]}, "local_sensitivity": "local"}
    summary = iv.run_interventions(options, source, out, spec_dir=tmp_path)
    saved = summary["baseline"]["s0001"]
    check = summary["rows"][0]["local_check"]["spot_radius"]
    after = store.read_record(out, "i0001")
    value = next(t["value"] for t in after["targets"] if t["id"] == "spot_radius")
    assert check["retraced_delta"] == value - saved["as_built"]["spot_radius"]
    assert check["opposite_sign"] and check["residual"] == check["retraced_delta"] - check["predicted_delta"]
    assert summary["groups"]["axial"]["opposite_sign_ids"] == ["s0001"]
    for destination in (local, source / "out", source, tmp_path):
        with pytest.raises(wc.WorkflowError, match="separate"):
            iv.run_interventions(options, source, destination, spec_dir=tmp_path, overwrite=True)
    with pytest.raises(wc.WorkflowError, match="more than max_evaluations"):
        iv.run_interventions({"groups": {"a": []}, "max_evaluations": 1}, source, tmp_path / "other")
    study = store.read_study(source)
    study["spec"]["cohort"] = "holdout"
    store.write_study(source, study)
    with pytest.raises(wc.WorkflowError, match="development"):
        iv.run_interventions(options, source, tmp_path / "other", spec_dir=tmp_path)
    study["spec"]["cohort"] = "development"
    store.write_study(source, study)
    with (source / "samples.csv").open("a", encoding="utf-8") as stream:
        stream.write("tampered")
    with pytest.raises(wc.WorkflowError, match="differs"):
        iv.run_interventions(options, source, tmp_path / "other", spec_dir=tmp_path)
    assert not (tmp_path / "other").exists()


def _grouped_control(tmp_path, mode):
    spec = _spec()
    del spec["parameters"][0]["distribution"]
    del spec["compensation"]
    spec.update(samples=2, seed=7, targets=["waist_location"], physical_groups=[
        {"id": "L2.z", "kind": "shared", "limit": 2.5,
         "channels": {"value": ["L2_axial"]}, "distribution": {"kind": "uniform"}}])
    source, out = tmp_path / "tol", tmp_path / "out"
    ts.run_tolerance(spec, source, evaluator=mode, plots=False, report=False)
    options = {"groups": {"control": []}}
    summary = iv.run_interventions(options, source, out)
    counts = summary["groups"]["control"]["contrasts"]["as_built"]
    assert counts["same_pass"] == counts["same_fail"] == 1
    return options, source, out


@engine
@pytest.mark.parametrize("mode", ["session", "run_project"])
def test_grouped_control_rejects_copied_readings_before_counting_a_gain_or_loss(tmp_path, mode):
    options, source, out = _grouped_control(tmp_path, mode)
    for folder, prefix in ((out, "i"), (source, "s")):
        first, second = (store.read_record(folder, prefix + index) for index in ("0001", "0002"))
        assert (first["outcome"], second["outcome"]) == ("FAIL", "PASS")
        first["targets"] = second["targets"]
        path = wc.write_json(store.sample_path(folder, prefix + "0001"), first)
        files = [path, *(folder / name for name in ("study.json", "summary.json", "table.csv", "journal.jsonl"))]
        before = [file.read_bytes() for file in files]
        with pytest.raises(wc.WorkflowError) as error:
            if folder == out:
                iv.aggregate(out)
            else:
                iv.run_interventions(options, source, tmp_path / "new")
        assert error.value.code == "STUDY_UNVERIFIED"
        assert [file.read_bytes() for file in files] == before
        assert not (tmp_path / "new").exists()


@engine
def test_not_run_is_unknown_but_a_missing_binding_or_changed_plan_is_refused(tmp_path):
    options, source, out = _grouped_control(tmp_path, "session")
    for folder, sid in ((out, "i0001"), (source, "s0001")):
        path = store.sample_path(folder, sid)
        record = store.read_record(folder, sid)
        del record["result_binding_sha256"]
        wc.write_json(path, record)
        with pytest.raises(wc.WorkflowError) as error:
            if folder == out:
                iv.aggregate(out)
            else:
                iv.run_interventions(options, source, tmp_path / "new")
        assert error.value.code == "STUDY_UNVERIFIED"
        assert wc.read_json(path) == record
        path.unlink()
        replay = iv.aggregate(out) if folder == out else iv.run_interventions(options, source, tmp_path / "new")
        counts = replay["groups"]["control"]["contrasts"]["as_built"]
        assert replay["status"] == "INCOMPLETE" and counts["unknown_ids"] == ["s0001"]
        assert counts["n"] == 2 and counts["gain"] == counts["loss"] == 0
        assert not path.exists()

    # Bookkeeping labels are outside the request hash, even on a draw that has not yet run.
    request = store.read_request(out, "i0001")
    request["labels"]["parameters"]["L2_axial"]["offset"] = 0
    wc.write_json(store.request_path(out, "i0001"), request)
    with pytest.raises(wc.WorkflowError, match="plan"):
        iv.aggregate(out)


@engine
def test_physical_replay_zeroes_the_radial_pair_and_preserves_the_other_group(tmp_path, monkeypatch):
    def shift(name, axis):
        vector = [0, 0, 0]
        vector[axis] = "$value"
        return {"name": name, "unit": "mm", "ops": [
            {"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
             "translation_mm": vector}]}

    spec = {"design": {"builder": "expander_focus"}, "samples": 1, "seed": 17, "targets": ["spot_radius"],
            "parameters": [shift("x", 0), shift("y", 1), shift("z", 2)],
            "physical_groups": [
                {"id": "lateral", "kind": "radial", "limit": 0.005, "channels": {"x": ["x"], "y": ["y"]},
                 "distribution": {"kind": "uniform"}},
                {"id": "axial", "kind": "shared", "limit": 0.005, "channels": {"value": ["z"]},
                 "distribution": {"kind": "uniform"}}]}
    source, out = tmp_path / "tol", tmp_path / "out"
    ts.run_tolerance(spec, source, evaluator="session", plots=False, report=False)
    original = ts.read_physical_samples(source)["samples"][0]
    monkeypatch.setattr(ts, "draw_physical_samples", lambda *args: pytest.fail("must not draw"))
    iv.run_interventions({"groups": {"control": [], "xy": ["lateral"]}}, source, out)
    control, changed = (store.read_record(out, sid) for sid in ("i0001", "i0002"))
    assert control["physical_sha256"] == original["physical_sha256"] != changed["physical_sha256"]
    assert control["standard_sha256"] == original["standard_sha256"] != changed["standard_sha256"]
    assert changed["parameters"]["x"]["offset"] == changed["parameters"]["y"]["offset"] == 0
    assert changed["parameters"]["z"]["offset"] == original["offsets"]["z"] != 0
    study = store.read_study(out)
    study["baseline"]["s0001"]["outcome"] = "UNKNOWN"
    store.write_study(out, study)
    with pytest.raises(wc.WorkflowError, match="baseline"):
        iv.aggregate(out)


@engine
def test_locked_focus_uses_each_conditions_command_and_keeps_an_invalid_one_unknown(tmp_path):
    spec = _spec()
    del spec["parameters"][0]["distribution"]
    spec["physical_groups"] = [{"id": "shift", "kind": "shared", "limit": 0.15,
                                "channels": {"value": ["L2_axial"]}, "distribution": {"kind": "uniform"}}]
    plan = spec["compensation"]
    del plan["objective"]
    plan.update(conditions=[{"name": "near", "distance_mm": 100, "nominal_focus_mm": 0.15},
                            {"name": "far", "distance_mm": 200, "nominal_focus_mm": -0.15,
                             "ops": [{"op": "transform", "selector": {"ids": ["SRC"]},
                                      "translation_mm": [-100, 0, 0]}]}],
                components=[{"target": "spot_radius", "field": "center", "use": "focus",
                             "operator": "<", "threshold": 0.1},
                            {"target": "expanded_radius", "use": "acceptance", "operator": ">", "threshold": 0},
                            {"target": "waist_location", "use": "diagnostic"}],
                focus_offsets_mm=[-0.1, 0, 0.1])
    source, out = tmp_path / "units", tmp_path / "out"
    ts.run_tolerance(spec, source, evaluator="session", plots=False, report=False)
    summary = iv.run_interventions({"groups": {"axial": ["shift"]}, "command_bias": {"far": 5, "near": 0.01}},
                                   source, out)
    original = summary["baseline"]["s0001"]
    stages = summary["groups"]["axial"]["stages"]
    assert original["outcome"] == "PASS" and not original["unresolved"]
    assert set(original["commands"]) == {"near", "far"}
    assert original["commands"]["near"] != original["commands"]["far"]
    assert stages["held"]["s0001"]["commands"] == original["commands"]
    assert stages["recompensated"]["s0001"]["outcome"] == "PASS"
    adjusted = stages["adjusted"]["s0001"]
    assert adjusted["outcome"] == "UNKNOWN"
    assert adjusted["commands"] == {"near": pytest.approx(original["commands"]["near"] + 0.01)}
    assert len(adjusted["unresolved"]) == 2 and adjusted["off_grid"] == ["near"]
    assert summary["status"] == "INCOMPLETE"
    assert summary["groups"]["axial"]["contrasts"]["command_effect"]["unknown_ids"] == ["s0001"]
    record = store.read_record(out, "i0001")
    assert record["fixed_stages"]["held"]["record"]["compensation"]["evaluations"] == 0
    assert record["compensation"]["evaluations"] == 6
    assert store.read_study(out)["budget"]["runs_max"] == 14
    fixed = record["fixed_stages"]["held"]["record"]
    assert fixed["request_hash"] == record["request_hash"]
    fixed["compensation"]["conditions"][0]["focus_mm"] += 0.01
    replay = iv._fixed_view(record["fixed_stages"]["held"], original["commands"], record,
                            record[iv.cm.PLAN_LABEL], spec["targets"], {}, False)
    assert replay["outcome"] == "UNKNOWN" and replay["commands"] == {"far": original["commands"]["far"]}
    # Preserve every command and lock, but copy another part's readings into the held retrace.
    record = store.read_record(out, "i0001")
    held = record["fixed_stages"]["held"]["record"]["compensation"]["conditions"][0]["optics"]
    donor = store.read_record(source, "s0001")["compensation"]["conditions"][0]["optics"]
    assert held["readings"] != donor["readings"]
    held["readings"] = donor["readings"]
    wc.write_json(store.sample_path(out, "i0001"), record)
    with pytest.raises(wc.WorkflowError) as error:
        iv.aggregate(out)
    assert error.value.code == "STUDY_UNVERIFIED"


@engine
def test_joint_reset_can_undo_an_individual_gain_and_resume_reuses_the_records(tmp_path):
    spec = _spec()
    # Three independent contributions add in the same element frame. The latter two cancel each other.
    parameter = spec["parameters"][0]
    spec["parameters"] = [dict(parameter, name=name, distribution={"kind": "uniform", "low": v, "high": v})
                          for name, v in (("a", -1.95), ("b", 1.95), ("c", -1.95))]
    source, out = tmp_path / "tol", tmp_path / "out"
    ts.run_tolerance(spec, source, compensation=False, plots=False, report=False, evaluator="session")
    options = {"groups": {"single": ["a"], "combined": ["a", "b"]}}
    summary = iv.run_interventions(options, source, out)
    assert summary["groups"]["single"]["contrasts"]["as_built"]["gain_ids"] == ["s0001"]
    combined = summary["groups"]["combined"]
    assert combined["contrasts"]["as_built"]["same_fail"] == 1
    assert combined["losses_vs_subset"]["single"]["as_built"] == ["s0001"]
    replay = iv.run_interventions(options, source, out, resume=True)
    assert replay["groups"] == summary["groups"]
    assert store.read_study(out)["execution"]["counts"]["reused"] == 3
