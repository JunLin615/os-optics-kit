"""A command, a job, an Engine execution, target decisions and plane power have different scopes."""

import csv
import json

from os_optics_kit import result_summary as rs, study_tool, viewer_tool, workflow_common as wc
from os_optics_kit.study import aggregate, requests, store
from tests.workflow_fixtures import invoke, requires_engine


def _plane(name, state, *, upper=None, complete=False):
    return {"observation_id": name, "quantity_state": state, "power_complete": complete,
            "power_upper_bound_W": upper}


def test_notices_follow_plane_states_and_supported_bounds():
    monitors = [
        _plane("unused", "NOT_COMPUTED"), _plane("uncertain", "UNKNOWN"),
        _plane("model", "OUT_OF_MODEL_SCOPE"), _plane("open", "BOUNDED"),
        _plane("interval", "BOUNDED", upper=0.01), _plane("dark", "KNOWN_ZERO", upper=0, complete=True),
        _plane("lit", "KNOWN", upper=0.01, complete=True), _plane("absent", "NOT_APPLICABLE"),
    ]
    notices = rs._result_notices([], monitors)
    assert {n["code"]: n["observation_ids"] for n in notices} == {
        "POWER_NO_UPPER_BOUND": ["uncertain", "model", "open"],
        "POWER_LIMITED": ["interval"], "POWER_NOT_COMPUTED": ["unused"],
    }


def test_planner_and_load_refusals_are_distinct_from_cancellation_and_missing_samples():
    for state, code, expected in (("REFUSED", "EDIT_REFUSED", True), ("COMPLETED", "PROJECT_REFUSED", True),
                                  ("CANCELLED", "RUN_STOPPED", False), ("NOT_RUN", "NOT_RUN", False)):
        fields = aggregate.sample_status({"state": state, "error": {"code": code}, "run_dir": None})
        assert fields["refused"] is expected
        assert fields["state"] == state and fields["error_code"] == code


def test_viewer_ledger_keeps_diagnostics_separate_from_system_sinks():
    from os_optics_kit.viewer.snapshot import _format_power_ledger

    parts = {"usage": "DIAGNOSTIC_ONLY", "unknown_fate_W": 0.002, "followed_crossings_W": 0.006}
    plane = {**_plane("sensor", "BOUNDED", upper=0.003), "power_lower_bound_W": 0,
             "total_power_W": None, "untraced_power_W": 0.008, "untraced_power_parts": parts}
    budget = {"available": True, "total_input_W": 0.004, "total_sinks": {"ESCAPED": 0.004}, "conserved": True}
    ledger = _format_power_ledger(budget, [plane])
    assert ledger["total_sinks"] == budget["total_sinks"]
    assert ledger["observed_planes"] == [{**plane, "unit": "W"}]


def test_parity_checks_computed_power_even_when_a_session_skips_plane_bounds():
    full = {"observation_power_states": {"screen": "KNOWN"}}
    skipped = {"observation_power_states": {"screen": "NOT_COMPUTED"}}
    unknown = {"observation_power_states": {"screen": "UNKNOWN"}}
    assert wc.evaluator_differences(full, skipped, not_computed=["plane_bounds"]) == []
    assert wc.evaluator_differences(full, skipped) == ["observation_power_states.screen"]
    assert wc.evaluator_differences(full, unknown, not_computed=["plane_bounds"]) == [
        "observation_power_states.screen"]
    assert wc.evaluator_differences(full, {}) == []  # no evidence in legacy records
    assert wc.evaluator_differences({"observation_power_states": {}}, skipped, not_computed=["plane_bounds"]) == [
        "observation_power_states.screen"]


def test_study_keeps_completed_refusal_and_unsaved_success_distinct(tmp_path):
    study = tmp_path / "batch"
    requests_list = [requests.make_request(sid, {}) for sid in ("first", "second", "third")]
    header = {"kind": study_tool.CANDIDATE_KIND, "engine": {}, "installed_catalog": {}}
    store.plan_study(study, header, requests_list)
    legacy = {"state": "COMPLETED", "status": "OUT_OF_MODEL_SCOPE", "outcome": "PASS",
              "execution": {"outcome": "COMPLETED"}, "run_dir": None,
              "targets": [{"id": "radius", "status": "PASS", "assessment": "MET", "value": 1.0, "unit": "mm",
                           "observation_id": "screen", "observation_power_state": "OUT_OF_MODEL_SCOPE"}]}
    refusal = wc.error_record("run", "RUN_REFUSED", [{"code": "SURFACES_INTERSECT"}])
    refusal.update(state="COMPLETED")
    unknown = {"state": "COMPLETED", "status": "UNKNOWN", "outcome": "UNKNOWN",
               "execution": {"outcome": "COMPLETED"}, "observation_power_states": {"a": "KNOWN", "b": "KNOWN"},
               "targets": [{"id": name, "status": "UNKNOWN", "assessment": "INDETERMINATE",
                            "value": None, "unit": "mm", "issue_codes": ["MONITOR_MISSED"]} for name in ("x", "y")]}
    for req, record in zip(requests_list, [legacy, refusal, unknown]):
        record.update(sample_id=req["sample_id"], request_hash=req["request_hash"])
        wc.write_json(store.sample_path(study, req["sample_id"]), record)

    code, status, err = invoke(study_tool.main, ["status", str(study)])
    assert (code, status["exit_code"], err) == (0, 0, "")
    assert status["progress"] == "EXECUTED"
    assert status["states"] == {"COMPLETED": 3}
    assert status["by_execution"] == {"COMPLETED": 2}
    assert status["outcomes"] == {"PASS": 1, "ERROR": 1, "UNKNOWN": 1}
    assert status["observations_by_power_state"] == {"OUT_OF_MODEL_SCOPE": 1, "KNOWN": 2}
    assert status["refusals"]["total"] == 1
    assert status["refusals"]["shown"] == [
        {"sample_id": "second", "state": "COMPLETED", "execution_outcome": None, "outcome": "ERROR", "error_stage": "run",
         "error_code": "RUN_REFUSED", "error_problems": ["SURFACES_INTERSECT"], "run_dir": None}]
    assert "error.problems" in status["refusals"]["next"]
    summary = aggregate.aggregate_generic(study)
    assert study_tool.compact_generic(summary, limit=1)["refusals"] == status["refusals"]
    first, second, third = study_tool.compact_generic(summary)["rows"]
    assert first["run_dir"] is None and not first["refused"]
    assert first["outcome"] == "PASS" and first["status"] == "OUT_OF_MODEL_SCOPE"
    assert first["observation_power_states"] == {"screen": "OUT_OF_MODEL_SCOPE"}
    assert second["run_dir"] is None and second["refused"] and second["execution_outcome"] is None
    assert third["target:x:status"] == third["target:y:status"] == "UNKNOWN"
    assert third["target:x:issue_codes"] == ["MONITOR_MISSED"]
    assert third["target:x:assessment"] == third["target:y:assessment"] == "INDETERMINATE"
    with (study / "table.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[1]["refused"] == "true" and rows[1]["error_problems"] == "SURFACES_INTERSECT"
    assert json.loads(rows[2]["observation_power_states"]) == {"a": "KNOWN", "b": "KNOWN"}


def test_study_operands_use_each_targets_own_basis():
    base = {"status": "PASS", "assessment": "MET", "value": 12, "observation_id": "image",
            "observation_power_state": "BOUNDED", "unit": "1"}
    rows = [
        {"id": "dc", "metric": "detector_snr", "value_basis": {"value": {"kind": "LOWER_BOUND"}}},
        {"id": "upper", "value_basis": {"*": {"kind": "UPPER_BOUND"}}},
        {"id": "lock", "metric": "lock_in_snr", "value_basis": {"value": {"kind": "ESTIMATE"}}},
        {"id": "outside", "value_basis": {"value": {"kind": "ESTIMATE", "validity": [{"within": False}]}}},
        {"id": "failed", "validity": [{"within": False}]},
        {"id": "angle", "metric": "aoi_deg", "unit": "deg"},
        {"id": "modeled", "value_basis": {"value": {"kind": "MODEL"}}},
        {"id": "other", "value_basis": {"error": {"kind": "ESTIMATE"}}},
    ]
    summary = {"status": "PASS", "targets": [{**base, **row} for row in rows]}
    sample = wc.sample_from_summary(summary)
    table = aggregate.row_from_record("s1", {}, [], sample, None)
    assert sample["outcome"] == "PASS"  # the Engine graded its own requirements
    kinds = ["BOUNDED", "BOUNDED", "QUANTITY_UNKNOWN", "OUTSIDE_MODEL", "OUTSIDE_MODEL", "EXACT", "EXACT", "EXACT"]
    for source, target, kind in zip(summary["targets"], sample["targets"], kinds):
        for key in ("value_basis", "validity"):
            assert (key in target) == (key in source) and target.get(key) == source.get(key)
        assert wc.target_value_use(source)["kind"] == table[f"target:{target['id']}:value_kind"] == kind
        assert table[f"target:{target['id']}:exact"] == (kind == "EXACT")
    altered = {**sample, "targets": [dict(t) for t in sample["targets"]]}
    del altered["targets"][0]["value_basis"], altered["targets"][4]["validity"]
    assert wc.evaluator_differences(sample, altered) == ["targets.dc.value_basis", "targets.failed.validity"]


@requires_engine
def test_met_geometry_does_not_validate_power(monkeypatch):
    from os_optics.contracts import TargetResult
    from os_optics.results import RunResults, results_from_engine
    from tests.test_result_summary import engine_result

    target = TargetResult(target_id="angle", metric="aoi_deg", value=5, maximum=10, unit="deg",
                          observation_id="image", status="PASS")
    result = results_from_engine(engine_result("OUT_OF_MODEL_SCOPE", targets=(target,)))
    plane = {**_plane("image", "OUT_OF_MODEL_SCOPE"), "total_power_W": 0.002, "untraced_power_W": 0.012}
    parts = {"usage": "DIAGNOSTIC_ONLY", "unknown_fate_W": 0.005, "followed_crossings_W": 0.007}
    for diagnostic in ({}, {"untraced_power_parts": parts}):
        rows = [{**plane, **diagnostic}, _plane("aux", "NOT_COMPUTED")]
        monkeypatch.setattr(RunResults, "monitors", lambda self: rows)
        summary = rs.summarize_results(result)
        assert summary["status"] == "OUT_OF_MODEL_SCOPE"
        assert summary["requirement_outcome"] == "PASS"
        assert summary["observations"] == rows
        assert summary["targets"][0]["quantity_state"] is None
        assert {n["code"] for n in summary["notices"]} == {
            "POWER_NO_UPPER_BOUND", "UNTRACED_POWER_DIAGNOSTIC", "POWER_NOT_COMPUTED"}
        record = wc.sample_from_summary(summary)
        assert record["observation_power_states"] == {"image": "OUT_OF_MODEL_SCOPE", "aux": "NOT_COMPUTED"}


def test_viewer_preview_keeps_relative_tolerances_in_target_units():
    from os_optics_kit.viewer.snapshot import _uncomputed_targets

    targets = [
        {"target_id": "radius", "target_value": 1.5, "tolerance_rel": 0.02, "unit": "mm"},
        {"target_id": "shift", "target_value": -2, "tolerance_rel": 0.1, "tolerance_abs": 0.1, "unit": "mm"},
        {"target_id": "power", "target_value": 0.001, "tolerance_rel": 0.1, "tolerance_abs": 0.0002, "unit": "W"},
        {"target_id": "dark", "target_value": 0, "tolerance_rel": 0.05, "unit": "W"},
    ]
    rows, _ = _uncomputed_targets({"targets": targets}, "NOT_COMPUTED")
    for target, row, tolerance in zip(targets, rows, (0.03, 0.2, 0.0002, 0)):
        assert row["bounds"]["tolerance"] == tolerance
        assert row["bounds"]["tolerance_rel"] == target["tolerance_rel"]
        assert row["unit"] == target["unit"]
        assert row["value"] is None and row["assessment"] is None


@requires_engine
def test_viewer_keeps_legacy_target_assessments_without_claiming_completion(tmp_path, monkeypatch):
    from os_optics.results import RunResults
    from tests.test_viewer import _run_project
    from tests.workflow_fixtures import expander

    run = _run_project(expander(), tmp_path / "run")
    current = RunResults.targets
    monkeypatch.setattr(RunResults, "targets", lambda self: {k: v for k, v in current(self).items() if k != "outcome"})
    code, summary, err = invoke(rs.main, [str(run)])
    assert (code, summary["exit_code"], err) == (3, 3, "")
    code, payload, err = invoke(viewer_tool.main, [str(run), "--once"])
    assert (code, payload["scene_available"], err) == (0, True, "")
    snap = payload["snapshot"]
    assert snap["execution"].get("outcome") is None
    assert snap["target_summary"]["requirement_outcome"] == summary["requirement_outcome"] == "UNKNOWN"
    assert snap["target_summary"]["met"] == [t["id"] for t in summary["targets"] if t["assessment"] == "MET"]
    assert len(snap["target_summary"]["met"]) == 3
    assert any(n["code"] == "EXECUTION_NOT_RECORDED" for n in snap["notices"])


@requires_engine
def test_scene_available_even_when_summary_exits_partial(tmp_path):
    from tests.test_viewer import _partial_project, _run_project, _write_json

    project = _partial_project()
    path = _write_json(tmp_path / "project.json", project)
    run = _run_project(project, tmp_path / "run")
    code, summary, err = invoke(rs.main, [str(run)])
    assert (code, summary["exit_code"], err) == (3, 3, "")
    assert summary["outcome"]["execution"]["outcome"] == "PARTIAL"
    undecided = next(n for n in summary["notices"] if n["code"] == "TARGETS_INDETERMINATE")
    assert set(undecided["target_ids"]) == set(summary["outcome"]["requirements"]["indeterminate"])
    assert {"signal_power", "reference_power"} <= set(undecided["target_ids"])
    for source, computed in ((path, False), (run, True)):
        code, envelope, err = invoke(viewer_tool.main, [str(source), "--once"])
        assert (code, envelope["exit_code"], envelope["scene_available"], err) == (0, 0, True, "")
        snap = envelope["snapshot"]
        assert snap["is_computed_result"] is computed
        if computed:
            assert snap["execution"]["outcome"] == "PARTIAL"
            assert snap["quantities"] == summary["observations"]
            assert all(n in snap["notices"] for n in summary["notices"])
        else:
            assert snap["execution"] is None
            assert snap["target_summary"]["requirement_outcome"] == "NOT_COMPUTED"
