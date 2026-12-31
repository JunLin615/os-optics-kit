"""Opt-in ceilings on study extensions and their persistence across planning and execution."""

import pytest

from os_optics_kit import sensitivity_analysis, study_tool, sweep_parameters, tolerance_study, workflow_common as wc
from os_optics_kit.study import compensation, evaluators, locked_focus, requests, store
from tests import test_tolerance_compensation as trials
from tests import test_zoom_engine as zoom
from tests.test_study_session import overlapping_aspheric, sweep_spec, tolerance_spec, unreached_expander
from tests.workflow_fixtures import expander, invoke, requires_engine


def _request(project, scope):
    return requests.make_request("s0001", project, outputs={"session_scope": scope})


def test_optional_scope_is_part_of_the_request_identity():
    default = requests.make_request("s0001", {})
    assert default["outputs"] == {"run_directory": True, "ray_data": "full"}
    scoped = [_request({}, scope) for scope in requests.SESSION_SCOPES]
    assert len({r["request_hash"] for r in [default, *scoped]}) == 4
    scoped[0]["outputs"]["session_scope"] = "complete"
    with pytest.raises(wc.WorkflowError, match="request_hash"):
        requests.validate_request(scoped[0])
    for invalid in (False, None, "", "all"):
        with pytest.raises(wc.WorkflowError, match="session_scope"):
            _request({}, invalid)


def test_scoped_request_never_silently_runs_project(tmp_path):
    with pytest.raises(wc.WorkflowError, match="session evaluator"):
        evaluators.run_project(_request({}, "minimal"), tmp_path)
    with pytest.raises(wc.WorkflowError, match="session"):
        sweep_parameters.run_sweep(sweep_spec(), tmp_path, base=expander(), outputs={"session_scope": "minimal"},
                                   evaluator="run_project")
    assert not list(tmp_path.iterdir())


def test_nested_probes_retain_the_ceiling(tmp_path, monkeypatch):
    request = trials._request()
    request["outputs"]["session_scope"] = "minimal"
    run, calls = trials._fake(monkeypatch, lambda x: trials._record(abs(x - 0.25) + 0.01))

    def scoped(sub, folder, limits):
        assert sub["outputs"]["session_scope"] == "minimal"
        result = run(sub, folder, limits)
        result["evaluation"] = {"session_scope": "minimal"}
        return result

    block = compensation.compensate(request, trials._record(0.26), tmp_path, trials.PLAN, run=scoped)
    assert len(calls) > 2 and block["state"] == compensation.SOLVED
    assert block["compensated"]["evaluation"]["session_scope"] == "minimal"
    focus = locked_focus._measure(request, request["project"], [{"target": "spot", "unit": "mm"}],
                                  {}, scoped, tmp_path, None, None)
    assert focus["evaluation"]["session_scope"] == "minimal"


@requires_engine
def test_minimal_leaves_an_unresolved_target_unknown(tmp_path, monkeypatch):
    from os_optics.local import Evaluation

    def forbidden(*args, **kwargs):
        pytest.fail("minimal requested an optional extension or a full run")

    for method in ("extend", "run", "write_run"):
        monkeypatch.setattr(Evaluation, method, forbidden)
    record = evaluators.run_session(_request(unreached_expander(), "minimal"), tmp_path)
    assert record["execution"]["outcome"] == "COMPLETED"
    assert record["outcome"] == "UNKNOWN"
    target = next(t for t in record["targets"] if t["id"] == "off_radius")
    assert target["issue_codes"] == ["CAPABILITY_NOT_COMPUTED"]
    assert target["assessment"] == "INDETERMINATE"
    scope = record["evaluation"]
    assert scope["unresolved_targets"] == ["off_radius"]
    assert scope["extended"] == [] and "plane_bounds" in scope["not_computed"]
    assert not (tmp_path / "run").exists()


@requires_engine
def test_bounds_can_settle_the_target_before_complete():
    from os_optics.local import EvaluationSession

    for scope in ("plane_bounds", "complete"):
        session = EvaluationSession()
        record = evaluators.run_session(_request(unreached_expander(), scope), None, session=session)
        assert record["outcome"] == "FAIL"
        target = next(t for t in record["targets"] if t["id"] == "off_radius")
        assert target["issue_codes"] == ["OBSERVATION_NOT_REACHED"]
        assert record["evaluation"]["unresolved_targets"] == []
        assert record["evaluation"]["extended"] == ["plane_bounds"]
        assert "record" not in record["evaluation"]["capabilities"]
        first, second = record["evaluation"]["steps"]
        assert "beam_trace" in first["executed"] and "beam_trace" in second["reused"]
        assert second["requested"] == ["plane_bounds"]
        assert session.statistics()["executions"]["beam_trace"] == 1


@requires_engine
def test_policy_is_a_ceiling_even_if_target_stays_undecided(monkeypatch):
    monkeypatch.setattr(wc, "capability_not_computed", lambda _: ["spot_radius"])
    for scope, steps in (("minimal", []), ("plane_bounds", ["plane_bounds"]),
                         ("complete", ["plane_bounds", "complete"])):
        record = evaluators.run_session(_request(expander(), scope), None)
        assert record["evaluation"]["extended"] == steps
        assert record["evaluation"]["complete"] is (scope == "complete")


@requires_engine
def test_existing_ratings_are_still_evaluated():
    project = expander()
    project["optical_models"][0]["power_ratings"] = [
        {"regime": "CW", "value": "0.0001", "unit": "W/cm2", "wavelength_nm": "780", "status": "SPECIFIED",
         "beam_diameter_mm": "1", "beam_diameter_definition": "1/E2", "value_definition": "PEAK",
         "polarization_condition": "linear", "basis": "test rating"}]
    record = evaluators.run_session(_request(project, "minimal"), None)
    assert "surface_exposures" in record["evaluation"]["capabilities"]
    assert record["evaluation"]["steps"][-1]["requested"] == ["surface_exposures"]
    assert any(issue["code"] == "POWER_RATING_EXCEEDED" for issue in record["issues"])
    assert record["evaluation"]["extended"] == []


@requires_engine
def test_a_power_target_still_gets_required_plane_bounds(monkeypatch):
    project = expander()
    project["targets"].append({"target_id": "power", "metric": "power_W", "observation_id": "focus",
                               "minimum": 0, "unit": "W"})
    record = evaluators.run_session(_request(project, "minimal"), None)
    target = next(t for t in record["targets"] if t["id"] == "power")
    assert target["assessment"] == "MET" and target["value"] > 0
    assert "plane_bounds" in record["evaluation"]["capabilities"]
    assert record["evaluation"]["extended"] == []
    # Even with another unresolved target, an available bound is never requested a second time.
    monkeypatch.setattr(wc, "capability_not_computed", lambda _: ["spot_radius"])
    record = evaluators.run_session(_request(project, "plane_bounds"), None)
    assert record["evaluation"]["extended"] == []
    assert len(record["evaluation"]["steps"]) == 1


@requires_engine
def test_a_stopped_extension_preserves_the_work_already_done(monkeypatch):
    from os_optics.local import Evaluation, EvaluationSession
    from os_optics.run_control import RunStopped

    def stop(self, outputs, **kwargs):
        assert outputs == ("plane_bounds",)
        raise RunStopped("MEMORY_LIMIT", "out of memory", phase="return_analysis")

    monkeypatch.setattr(Evaluation, "extend", stop)
    record = evaluators.run_session(_request(unreached_expander(), "complete"), None, session=EvaluationSession())
    assert record["error"]["code"] == "RUN_STOPPED"
    assert record["error"]["problems"][0]["code"] == "MEMORY_LIMIT"
    assert not record["targets"]
    assert record["evaluation"]["session_scope"] == "complete"
    first, = record["evaluation"]["steps"]
    assert "beam_trace" in first["executed"]


@requires_engine
def test_solid_refusal_uses_the_evaluated_report_once(tmp_path, monkeypatch):
    project = overlapping_aspheric()
    full = evaluators.run_project(requests.make_request("s0001", project), tmp_path / "full")

    def forbidden(*args, **kwargs):
        pytest.fail("a scoped evaluation entered the full-run fallback")

    monkeypatch.setattr(wc, "run_sample", forbidden)
    record = evaluators.run_session(_request(project, "minimal"), tmp_path / "scoped")
    assert record["outcome"] == "ERROR" and not record["targets"]
    assert record["error"] == full["error"]
    assert record["evaluation"]["reason"] == "OPTICAL_SOLIDS_INVALID"
    assert "fallback" not in record["evaluation"]


@requires_engine
def test_scoped_focus_probes_discard_only_the_colliding_pose():
    from tests.test_locked_focus import REQUEST, _assembly_case

    project, plan = _assembly_case(offsets=[0.3, 0.0], gap=0.25)
    request = dict(REQUEST, project=project, outputs={"session_scope": "minimal"})
    block = locked_focus.evaluate(request, None, plan, nominal_project=project)
    result = block["conditions"][0]
    assert result["solve"]["trace"][0]["infeasible"]["code"] == "OPTICAL_SOLIDS_INVALID"
    assert block["evaluations"] == 2 and result["focus_mm"] == 0


@requires_engine
def test_cli_plan_resume_and_replan(tmp_path):
    project = wc.write_json(tmp_path / "project.json", unreached_expander())
    study = tmp_path / "study"

    def candidates(*extra):
        code, summary, err = invoke(study_tool.main, ["candidates", str(project), "--out", str(study), *extra])
        assert code == 0, err
        return summary

    plan = candidates("--session-scope", "minimal", "--plan-only")
    assert plan["session_scope"] == "minimal"
    assert plan["keep_runs"] == "none"
    assert study_tool.status(study)["session_scope"] == "minimal"
    assert plan["identity"]["evaluator"] == "session"
    assert not (study / "samples").exists()
    code, _, err = invoke(study_tool.main, ["run", str(study)])
    assert code == 0, err
    first = store.read_record(study, "s0001")
    assert first["outcome"] == "UNKNOWN"
    assert first["evaluation"]["extended"] == []
    assert wc.read_json(study / "summary.json")["evaluation"]["unresolved_targets"] == ["off_radius"]
    same = candidates("--resume")
    assert same["execution"]["ran"] == 0 and same["execution"]["reused"] == 1
    assert same["evaluation"]["unresolved_targets"] == ["off_radius"]
    changed = candidates("--resume", "--session-scope", "plane_bounds")
    assert changed["execution"]["ran"] == 1 and changed["execution"]["reused"] == 0
    second = store.read_record(study, "s0001")
    assert second["request_hash"] != first["request_hash"]
    assert second["outcome"] == "FAIL" and second["evaluation"]["session_scope"] == "plane_bounds"
    assert not (study / "samples" / "s0001" / "run").exists()


@requires_engine
def test_explicit_full_attachment_is_independent(tmp_path):
    study_tool.run_candidates([("p", unreached_expander(), None)], tmp_path, keep_runs="all",
                              outputs={"session_scope": "minimal"})
    saved = store.read_record(tmp_path, "s0001")
    assert saved["outcome"] == "UNKNOWN" and saved["evaluation"]["extended"] == []
    assert saved["kept_run"]["verified"] and not saved["kept_run"]["agrees"]
    assert "outcome" in saved["kept_run"]["differences"]
    _, full = wc.read_saved_run(tmp_path / saved["run_dir"], require_integrity=True)
    assert saved["identity"]["input_hash"] == full["identity"]["input_hash"]
    full_values = {t["id"]: t["value"] for t in full["targets"]}
    for target in saved["targets"]:
        if target["id"] != "off_radius":
            assert target["value"] == full_values[target["id"]]
    assert wc.read_json(tmp_path / "summary.json")["evaluation"]["session_scope"] == "minimal"


@requires_engine
def test_scope_reaches_each_worker(tmp_path):
    summary = sweep_parameters.run_sweep(sweep_spec(values=(0.0, 30.0)), tmp_path, base=unreached_expander(),
                                         outputs={"session_scope": "minimal"}, workers=2)
    assert summary["evaluation"]["unresolved_targets"] == ["off_radius"]
    for sid, expected in (("s0001", "PASS"), ("s0002", "FAIL")):
        record = store.read_record(tmp_path, sid)
        assert record["evaluation"]["extended"] == []
        assert record["evaluation"]["session_scope"] == "minimal"
        assert record["outcome"] == expected  # the sweep selected the spot target only


@requires_engine
def test_zoom_study_forwards_the_evaluator_and_scope(tmp_path):
    base = wc.write_json(tmp_path / "zoom.json", zoom.zoom_project())
    spec = wc.write_json(tmp_path / "spec.json", zoom.zoom_spec(efl_mm={"values": [35, 70, 105]}))
    out = tmp_path / "out"
    code, summary, err = zoom._zoom(spec, out, base, ("--study", "--evaluator", "session",
                                                    "--session-scope", "minimal"))
    assert code == 0, err
    assert summary["study"]["evaluation"]["session_scope"] == "minimal"
    assert store.read_study(out / "study")["identity"]["evaluator"] == "session"
    assert not list(out.glob("study/samples/*/run"))


@requires_engine
def test_sensitivity_and_tolerance_inherit_scope_on_resume(tmp_path):
    sensitivity = {"targets": ["spot_radius"], "parameters": [
        {"name": "l2_axial", "unit": "mm", "nominal": 0, "steps": [0.5],
         "ops": [{"op": "transform", "selector": {"ids": ["L2"]}, "translation_mm": ["$value", 0, 0]}]}]}
    for runner, spec in ((sensitivity_analysis.run_sensitivity, sensitivity),
                         (tolerance_study.run_tolerance, tolerance_spec(samples=2))):
        study = tmp_path / runner.__name__
        common = {"base": unreached_expander(), "plots": False, "report": False}
        plan = runner(spec, study, outputs={"session_scope": "minimal"}, plan_only=True, **common)
        assert plan["session_scope"] == "minimal"
        summary = runner(spec, study, resume=True, **common)
        assert summary["evaluation"]["session_scope"] == "minimal"
        assert summary["evaluation"]["unresolved_targets"] == ["off_radius"]
        assert not list(study.glob("samples/*/run"))
