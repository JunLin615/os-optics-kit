"""os-optics-kit optimize: spec validation, the solvers on a fake session, history/result shape, the adapter's paraxial,
solids, ray-loss and narrowed-MTF sources, the set_optical_model_value edit op, and the beam-expander case."""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from os_optics_kit import optimize
from os_optics_kit import workflow_common as wc
from os_optics_kit.edit_project import EditError, _normalize_model_value, engine_op, model_value
from os_optics_kit.study import evaluation_adapter as ea
from os_optics_kit.study import solvers

ROOT = Path(__file__).resolve().parents[1]
HAS_ENGINE = importlib.util.find_spec("os_optics") is not None
HAS_SCIPY = importlib.util.find_spec("scipy") is not None
engine = pytest.mark.skipif(not HAS_ENGINE, reason="os_optics is not importable")
scipy_needed = pytest.mark.skipif(not HAS_SCIPY, reason="scipy (installed with os-optics) is not importable")


# --------------------------------------------------------------------------------------------- fakes

def _scope():
    return SimpleNamespace(model_dump=lambda mode=None: {"requested": ["requirements"], "executed": ["requirements"],
                                                         "not_computed": [], "targets_not_evaluated": []})


def _target(tid, value):
    return SimpleNamespace(target_id=tid, value=value, unit="mm", status=SimpleNamespace(value="PASS"), metric="m",
                           assessment=None, value_basis=None, validity=(), issue_codes=(), message="")


class QuadraticSession:
    """Targets ``a`` and ``b`` read the candidate's variables (``doc["x"]``); ``sum`` = a + b. Counts evaluations."""

    def __init__(self):
        self.calls = 0

    def evaluate(self, document, outputs=(), targets=None):
        self.calls += 1
        x = document.get("x", {})
        a, b = float(x.get("a", 0.0)), float(x.get("b", 0.0))
        values = {"a": a, "b": b, "sum": a + b}
        return SimpleNamespace(result=SimpleNamespace(targets=[_target(k, v) for k, v in values.items()],
                                                      evaluation=_scope()),
                               identity={"engine_version": "fake", "engine_build_id": "fake", "project_hash": "h",
                                         "engine_input_hash": json.dumps(x, sort_keys=True), "result_hash": "r"},
                               model_scope_issues=())


def _set(document, ops):
    out = copy.deepcopy(document)
    for op in ops:
        if op.get("op") != "set_x":
            raise EditError("PROJECT_OP_INVALID", f"unknown op {op.get('op')!r}", op_code="UNKNOWN_OP")
        out.setdefault("x", {})[op["name"]] = op["value"]
    return out


PROJECT = {"targets": [{"target_id": "a"}, {"target_id": "b"}, {"target_id": "sum"}], "x": {"a": 0.0, "b": 0.0}}


def _spec(**changes):
    spec = {"description": "a quadratic bowl with its minimum at a = 1, b = -2, for the solver tests",
            "project": copy.deepcopy(PROJECT),
            "variables": [{"name": "a", "ops": [{"op": "set_x", "name": "a", "value": "$value"}], "bounds": [-5, 5],
                           "nominal": 0.0, "scale": 1.0},
                          {"name": "b", "ops": [{"op": "set_x", "name": "b", "value": "$value"}], "bounds": [-5, 5],
                           "nominal": 0.0, "scale": 1.0}],
            "objectives": [{"name": "a_to_1", "source": {"target": "a"}, "goal": 1.0},
                           {"name": "b_to_m2", "source": {"target": "b"}, "goal": -2.0}],
            "solver": {"method": "trf", "max_evaluations": 80, "tolerances": {"ftol": 1e-12, "xtol": 1e-12,
                                                                             "gtol": 1e-12}}}
    spec.update(changes)
    return spec


@pytest.fixture
def fake(monkeypatch):
    """``optimize.run`` on the fake session: no Engine check of the base Project."""
    monkeypatch.setattr(optimize, "_base_identity", lambda *_: {"project_hash": "h", "engine_input_hash": "i",
                                                                      "catalog_version": None})
    sessions = []

    def factory():
        sessions.append(QuadraticSession())
        return sessions[-1]

    def run(spec, out, **kw):
        return optimize.run(spec, out, session_factory=factory, adapter_options={"edit": _set}, **kw)

    run.sessions = sessions
    return run


def _history(out):
    return [json.loads(line) for line in (out / "history.jsonl").read_text(encoding="utf-8").splitlines()]


# --------------------------------------------------------------------------------------------- solvers

@scipy_needed
@pytest.mark.parametrize("method", ["trf", "slsqp"])
def test_solvers_find_the_known_optimum_and_converge(fake, tmp_path, method):
    result = fake(_spec(), tmp_path / "out", method=method)
    assert result["status"] == "CONVERGED" and result["termination"]["reason"] == "CONVERGED"
    best = result["best"]["candidate"]
    assert best["a"] == pytest.approx(1.0, abs=1e-6) and best["b"] == pytest.approx(-2.0, abs=1e-6)
    assert result["best"]["objective"] == pytest.approx(0.0, abs=1e-10)
    assert (tmp_path / "out" / "best-project.json").is_file()
    assert result["verification"]["reproduction"]["status"] == "REPRODUCED"


@scipy_needed
def test_slsqp_holds_an_active_constraint():
    spec = _spec(constraints=[{"name": "a_floor", "source": {"target": "a"}, "minimum": 1.5}])
    loaded = optimize.load_spec(spec, edit=_set)
    adapter = ea.Adapter(loaded["problem"], session=QuadraticSession(), edit=_set)
    outcome = solvers.solve(adapter, solvers.Settings(method="slsqp", max_evaluations=80))
    chosen = solvers.best(outcome.evaluations)
    assert outcome.converged and chosen.x["a"] == pytest.approx(1.5, abs=1e-6)
    summary = optimize.candidate_summary(chosen, loaded["problem"], 1e-3)
    assert summary["active_constraints"] == ["a_floor"] and summary["constraints"][0]["active"] is True
    assert summary["worst_residual"]["name"] == "objective:a_to_1"
    assert summary["worst_residual"]["conditions"]["target"] == "a"


@scipy_needed
def test_trf_converging_outside_an_active_constraint_is_not_converged(fake, tmp_path):
    """trf treats a constraint as a quadratic penalty: where it binds, the solver's last point lies just outside it.
    That is CONVERGED_INFEASIBLE / STOPPED, never CONVERGED with a feasible best taken from elsewhere."""
    spec = _spec(constraints=[{"name": "a_floor", "source": {"target": "a"}, "minimum": 1.5}])
    spec["variables"][0]["nominal"] = 2.0  # a feasible start; the penalized optimum is a = 1.25
    result = fake(spec, tmp_path / "out", method="trf")
    assert result["termination"]["reason"] == "CONVERGED_INFEASIBLE"
    assert result["status"] == "STOPPED" and optimize.EXIT_CODES[result["status"]] == 2
    assert result["termination"]["solver_x"]["a"] < 1.5  # just outside the floor
    assert result["termination"]["solver_index"] is not None
    assert result["best"]["candidate"]["a"] >= 1.5  # the best is feasible
    loaded = optimize.load_spec(spec, edit=_set)
    adapter = ea.Adapter(loaded["problem"], session=QuadraticSession(), edit=_set)
    outcome = solvers.solve(adapter, solvers.Settings(method="slsqp", max_evaluations=80))
    assert outcome.reason == "CONVERGED" and outcome.solver_record.result.feasible is True


class RoundSession(QuadraticSession):
    """``sum`` is a^2 + b^2: a nonlinear constraint SLSQP meets only to rounding."""

    def evaluate(self, document, outputs=(), targets=None):
        reply = super().evaluate(document, outputs, targets)
        x = document.get("x", {})
        for target in reply.result.targets:
            if target.target_id == "sum":
                target.value = float(x.get("a", 0.0)) ** 2 + float(x.get("b", 0.0)) ** 2
        return reply


@scipy_needed
@pytest.mark.parametrize("limit", [0.37, 1.0, 2.0, 3.3])
def test_slsqp_on_a_binding_nonlinear_constraint_is_converged(limit):
    spec = _spec(constraints=[{"name": "radius", "source": {"target": "sum"}, "maximum": limit}])
    loaded = optimize.load_spec(spec, edit=_set)
    adapter = ea.Adapter(loaded["problem"], session=RoundSession(), edit=_set)
    outcome = solvers.solve(adapter, solvers.Settings(method="slsqp", max_evaluations=200))
    margin = outcome.solver_record.result.constraints[0]["margin"]
    assert abs(margin) <= solvers.FEASIBILITY_TOLERANCE  # the constraint binds at the solver's point
    assert outcome.reason == "CONVERGED"


def test_overwrite_never_writes_through_a_link_or_another_case_of_an_input(tmp_path):
    real = tmp_path / "real-spec.json"
    real.write_text("{}", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    try:
        (out / "spec.json").symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("this system cannot create symbolic links")
    with pytest.raises(wc.WorkflowError) as linked:
        wc.prepare_output(out, True, optimize.FILES, keep=(real,))
    assert linked.value.code == "OUTPUT_IS_INPUT" and real.read_text(encoding="utf-8") == "{}"


def test_overwrite_refuses_an_input_named_in_another_case(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "Spec.json").write_text("{}", encoding="utf-8")
    if not (out / "spec.json").exists():
        pytest.skip("case-sensitive file system: Spec.json and spec.json are different files")
    with pytest.raises(wc.WorkflowError) as refused:
        wc.prepare_output(out, True, optimize.FILES, keep=(out / "Spec.json",))
    assert refused.value.code == "OUTPUT_IS_INPUT" and (out / "Spec.json").is_file()


def test_overwrite_never_replaces_the_input_spec_or_project(fake, tmp_path):
    out = tmp_path / "run"
    out.mkdir()
    (out / "spec.json").write_text(json.dumps(_spec()), encoding="utf-8")
    before = (out / "spec.json").read_bytes()
    with pytest.raises(wc.WorkflowError) as refused:
        fake(str(out / "spec.json"), out, overwrite=True)
    assert refused.value.code == "OUTPUT_IS_INPUT" and (out / "spec.json").read_bytes() == before
    (tmp_path / "best-project.json").write_text(json.dumps(PROJECT), encoding="utf-8")
    (tmp_path / "s.json").write_text(json.dumps(_spec(project="best-project.json")), encoding="utf-8")
    with pytest.raises(wc.WorkflowError) as project:
        fake(str(tmp_path / "s.json"), tmp_path, overwrite=True)
    assert project.value.code == "OUTPUT_IS_INPUT" and (tmp_path / "best-project.json").is_file()


@scipy_needed
def test_infeasible_problem_has_no_best_and_keeps_every_margin(fake, tmp_path):
    out = tmp_path / "out"
    result = fake(_spec(constraints=[{"name": "a_above_10", "source": {"target": "a"}, "minimum": 10.0}]), out)
    assert result["status"] == "NO_FEASIBLE" and result["best"] is None and result["verification"] is None
    assert not (out / "best-project.json").exists() and result["files"]["best_project"] is None
    lines = _history(out)
    assert len(lines) == result["counts"]["evaluations"] and result["feasible_count"] == 0
    assert all(line["constraints"]["a_above_10"]["margin"] < 0 for line in lines)
    assert result["infeasible_reasons"] == {"CONSTRAINT_VIOLATED": len(lines)}
    # the least violating candidate is named for the next decision: a at its upper bound
    assert result["closest"]["candidate"]["a"] == pytest.approx(5.0)
    assert optimize.EXIT_CODES[result["status"]] == 1


@scipy_needed
def test_the_budget_is_a_hard_cap_and_a_feasible_best_is_stopped(fake, tmp_path):
    result = fake(_spec(), tmp_path / "out", max_evaluations=4)
    assert result["status"] == "STOPPED" and result["termination"]["reason"] == "BUDGET_EXHAUSTED"
    assert result["counts"]["evaluations"] == 4 == len(_history(tmp_path / "out"))
    assert result["best"] is not None and optimize.EXIT_CODES["STOPPED"] == 2


@scipy_needed
def test_ctrl_c_keeps_the_files_and_exits_130(monkeypatch, tmp_path):
    monkeypatch.setattr(optimize, "_base_identity", lambda *_: {"project_hash": "h"})

    class Interrupted(QuadraticSession):
        def evaluate(self, document, outputs=(), targets=None):
            if self.calls == 3:
                raise KeyboardInterrupt
            return super().evaluate(document, outputs, targets)

    out = tmp_path / "out"
    result = optimize.run(_spec(), out, session=Interrupted(), session_factory=QuadraticSession,
                          adapter_options={"edit": _set})
    assert result["status"] == "INTERRUPTED" and result["termination"]["reason"] == "INTERRUPTED"
    assert len(_history(out)) == 3 and (out / "result.json").is_file() and result["verification"] is None
    assert optimize.EXIT_CODES["INTERRUPTED"] == 130


def test_cached_candidates_cost_nothing_and_are_counted_once():
    problem = optimize.load_spec(_spec(), edit=_set)["problem"]
    session = QuadraticSession()
    seen = []
    evaluator = solvers.Evaluator(ea.Adapter(problem, session=session, edit=_set), 2, seen.append)
    first = evaluator([0.5, 0.5], "start")
    assert evaluator([0.5, 0.5], "step") is first and evaluator.cache_hits == 1 and session.calls == 1
    evaluator([0.25, 0.5], "jacobian")
    with pytest.raises(solvers.BudgetExhausted):
        evaluator([0.0, 0.0], "step")
    assert [r.index for r in seen] == [0, 1] and [r.role for r in seen] == ["start", "jacobian"]
    assert session.calls == 2


def test_finite_difference_probes_stay_inside_the_bounds():
    space = solvers._Space([0.0, 4.9995], [1.0, 1.0], [(-5.0, 5.0), (-5.0, 5.0)])
    probes = solvers._probes([0.0, 4.9995], space, 1e-3, "central")
    assert probes[0][2] == pytest.approx(2e-3)  # central where both sides fit
    up, down, h = probes[1]
    assert h == pytest.approx(1e-3) and up[1] == 4.9995 and down[1] == pytest.approx(4.9985)  # backward at the bound
    assert all(-5.0 <= v <= 5.0 for v in space.x([10.0, -10.0]))


@pytest.mark.parametrize("difference", ["central", "forward"])
@pytest.mark.parametrize("start", [5.0, 4.99975, 5.00025, 5.0001])
def test_a_derivative_divides_by_the_displacement_the_bounds_leave(start, difference):
    """Bounds closer than one step on either side: the probes are the bounds, and the slope is still the slope."""
    space = solvers._Space([start], [0.5], [(4.99975, 5.00025)])
    settings = solvers.Settings(difference=difference)
    seen = []

    def values(z, role):
        seen.append(space.x(z)[0])
        return [3.0 * seen[-1]]

    slope = solvers._jacobian(values, [0.0], space, settings)[0][0]
    assert slope == pytest.approx(3.0 * 0.5, rel=1e-9)  # per variable scale
    assert all(4.99975 <= x <= 5.00025 for x in seen)


def test_solvers_are_deterministic(fake, tmp_path):
    pytest.importorskip("scipy")
    one = fake(_spec(), tmp_path / "one")
    two = fake(_spec(), tmp_path / "two")
    strip = [{k: v for k, v in line.items() if k != "seconds"} for line in _history(tmp_path / "one")]
    assert strip == [{k: v for k, v in line.items() if k != "seconds"} for line in _history(tmp_path / "two")]
    assert one["best"]["candidate"] == two["best"]["candidate"]


def test_settings_are_validated():
    for bad in ({"method": "nelder"}, {"max_evaluations": 0}, {"diff_step": -1.0}, {"difference": "complex"},
                {"x_scale": "unit"}, {"ftol": float("nan")}):
        with pytest.raises(solvers.SettingsError):
            solvers.Settings(**bad)


def test_trf_tolerances_all_below_machine_epsilon_are_refused_before_anything_is_written(fake, tmp_path):
    below = {"ftol": 1e-17, "xtol": 1e-17, "gtol": 1e-17}
    with pytest.raises(wc.WorkflowError) as caught:
        fake(_spec(solver={"method": "trf", "tolerances": below}), tmp_path / "out")
    assert caught.value.code == "SPEC_INVALID" and caught.value.details["path"] == "solver.tolerances"
    assert not (tmp_path / "out").exists() and not fake.sessions
    solvers.Settings(**{**below, "gtol": 1e-8})  # one test left: SciPy runs with the others switched off


# --------------------------------------------------------------------------------------------- files

@scipy_needed
def test_history_result_and_spec_shapes(fake, tmp_path):
    out = tmp_path / "out"
    result = fake(_spec(verify={"ops": [{"op": "set_x", "name": "b", "value": -2.5}]}), out)
    assert result["schema"] == "os-optics-kit.optimize" and result["schema_version"] == 1
    for key in ("status", "termination", "counts", "best", "start", "closest", "feasible_count", "infeasible_reasons",
                "verification", "identity", "files", "settings"):
        assert key in result
    assert set(result["counts"]) >= {"evaluations", "cache_hits", "iterations", "seconds", "by_role"}
    assert result["counts"]["by_role"]["start"] == 1 and result["counts"]["by_role"]["jacobian"] > 0
    assert result["start"]["candidate"] == {"a": 0.0, "b": 0.0} and result["start"]["role"] == "start"
    line = _history(out)[0]
    assert set(line) >= {"index", "role", "candidate", "objective", "residual_objective", "feasible", "constraints",
                         "reason", "seconds", "cache_hit"}
    assert line["cache_hit"] is False
    dense = result["verification"]["dense"]
    assert dense["feasibility_changed"] is False and dense["valid"] is True
    change = next(c for c in dense["changes"] if c["quantity"] == "objective:b_to_m2")
    assert change["after"] == pytest.approx(-2.5) and change["difference"] == pytest.approx(-0.5, abs=1e-6)
    # spec.json is the spec as run, with the Project inlined: it runs again by itself
    again = optimize.load_spec(out / "spec.json", edit=_set)
    assert again["spec"]["variables"] == json.loads((out / "spec.json").read_text())["variables"]
    assert json.loads((out / "result.json").read_text()) == json.loads(json.dumps(wc.json_safe(result)))


@scipy_needed
def test_the_output_directory_is_new_or_empty(fake, tmp_path):
    out = tmp_path / "out"
    fake(_spec(), out)
    with pytest.raises(wc.WorkflowError) as caught:
        fake(_spec(), out)
    assert caught.value.code == "OUTPUT_EXISTS"
    # a rerun with --overwrite that finds nothing feasible leaves no stale best Project behind
    fake(_spec(constraints=[{"name": "a_above_10", "source": {"target": "a"}, "minimum": 10.0}]), out,
         overwrite=True)
    assert not (out / "best-project.json").exists()


# --------------------------------------------------------------------------------------------- spec refusals

@pytest.mark.parametrize("change, path", [
    ({"unknown_key": 1}, "spec"),
    ({"variables": []}, "variables"),
    ({"variables": [{"name": "a", "ops": [{"op": "set_x", "name": "a", "value": "$value"}], "bounds": [1, 1]}]},
     "variables[0].bounds"),
    ({"variables": [{"name": "a", "ops": [{"op": "set_x", "name": "a", "value": "$value"}], "bounds": [1, 2],
                     "nominal": 0.0}]}, "variables[0].nominal"),
    ({"variables": [{"name": "a", "ops": [{"op": "set_x", "name": "a", "value": "$value"}], "bounds": [0, 2],
                     "scale": 0}]}, "variables[0].scale"),
    ({"objectives": [{"name": "m", "source": {"mtf": {"observation": "p", "frequency_cyc_per_mm": 10}}}]},
     "problem"),
    ({"objectives": [{"name": "x", "source": {"paraxial": {"components": ["L1"], "wavelength_nm": 500,
                                                           "quantity": "power"}}}]}, "problem"),
    ({"aggregation": "max_abs"}, "solver.method"),
    ({"solver": {"method": "trf", "max_evaluations": 0}}, "solver"),
    ({"solver": {"step": 1}}, "solver"),
    ({"verify": {"ops": [{"op": "nope"}]}}, "verify.ops"),
    ({"verify": {"tolerances": {"relative": -1}}}, "verify.tolerances.relative"),
    ({"schema_version": 2}, "schema"),
    ({"project": 3}, "project"),
])
def test_invalid_specs_are_refused_before_any_evaluation(change, path):
    with pytest.raises(wc.WorkflowError) as caught:
        optimize.load_spec(_spec(**change), edit=_set)
    assert caught.value.code == "SPEC_INVALID" and caught.value.details["path"] == path


OPTICS = {**PROJECT, "observations": [{"observation_id": "image"}],
          "components": [{"instance_id": "L1"}, {"instance_id": "SRC"}]}


def _constraint(source):
    return {"project": copy.deepcopy(OPTICS),
            "constraints": [{"name": "a_floor", "source": {"target": "a"}, "minimum": -9.0},
                            {"name": "c", "source": source, "minimum": 0.0}]}


@pytest.mark.parametrize("change, path", [
    (_constraint({"mtf": {"observation": "NOPE", "frequency_cyc_per_mm": 10}}),
     "constraints[1].source.mtf.observation"),
    (_constraint({"paraxial": {"components": ["L1", "NOPE"], "wavelength_nm": 500, "quantity": "efl_mm"}}),
     "constraints[1].source.paraxial.components[1]"),
    (_constraint({"paraxial": {"components": ["L1"], "wavelength_nm": 500, "quantity": "efl_mm", "source_id": "S"}}),
     "constraints[1].source.paraxial.source_id"),
    (_constraint({"solids": {"component": "NOPE", "quantity": "min_thickness_mm"}}),
     "constraints[1].source.solids.component"),
    ({"variables": [_spec()["variables"][0],
                    {"name": "b", "ops": [{"op": "nope", "value": "$value"}], "bounds": [-1, 1], "nominal": 0.0}]},
     "variables[1].ops"),
])
def test_a_spec_that_names_nothing_of_the_project_is_refused_before_anything_is_written(fake, tmp_path, change, path):
    with pytest.raises(wc.WorkflowError) as caught:
        fake(_spec(**change), tmp_path / "out")
    assert caught.value.code == "SPEC_INVALID" and caught.value.details["path"] == path
    assert not (tmp_path / "out").exists() and not fake.sessions


def test_a_reference_an_earlier_variable_brings_in_is_accepted():
    """The spec is checked on the Project of the start: ops may name what the ops before them add."""
    def edit(document, ops):
        if ops[0]["op"] == "add":
            return {**document, "components": [*document["components"], {"instance_id": "NEW"}]}
        assert any(c["instance_id"] == "NEW" for c in document["components"])
        return _set(document, [{**ops[0], "op": "set_x"}])

    change = _constraint({"solids": {"component": "NEW", "quantity": "min_thickness_mm"}})
    change["variables"] = [{"name": n, "ops": [{"op": op, "name": n, "value": "$value"}], "bounds": [-1, 1],
                            "nominal": 0.0} for n, op in (("a", "add"), ("b", "move"))]
    assert optimize.load_spec(_spec(**change), edit=edit)["problem"].constraints[1].name == "c"


def test_a_configurations_project_needs_a_configuration():
    project = {**copy.deepcopy(PROJECT), "configurations": [{"configuration_id": "wide"}, {"configuration_id": "tele"}]}
    with pytest.raises(wc.WorkflowError) as caught:
        optimize.load_spec(_spec(project=project), edit=_set)
    assert caught.value.code == "CONFIGURATION_REQUIRED" and caught.value.details["configurations"] == ["wide", "tele"]
    for named, ids in ((project, ["wide", "tele"]), (PROJECT, [])):
        with pytest.raises(wc.WorkflowError) as unknown:
            optimize.load_spec(_spec(project=named, configuration="nope"), edit=_set)
        assert unknown.value.code == "CONFIGURATION_UNKNOWN"
        assert (unknown.value.details["configurations"], unknown.value.details["path"]) == (ids, "configuration")


def test_a_usage_error_is_a_bad_argument(capsys):
    assert optimize.main(["spec.json", "--out", "o", "--method", "nope"]) == 4
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "BAD_ARGUMENT"


def test_help_runs_without_the_engine(capsys):
    assert optimize.main(["--help"]) == 0
    text = capsys.readouterr().out
    assert text.startswith("usage: os-optics-kit optimize") and "NO_FEASIBLE 1" in text and "slsqp" in text


# --------------------------------------------------------------------------------------------- adapter sources

class SourcesSession:
    """One evaluation with a solid report, arrivals with pupil counts and imaging analyses by request."""

    def __init__(self, solids=None, arrivals=(), paths=(), analysis=None):
        self.solids, self.arrivals, self.paths, self.analysis = solids, arrivals, paths, analysis
        self.requests, self.outputs = [], []

    def evaluate(self, document, outputs=(), targets=None):
        self.outputs.append(tuple(outputs))
        observations = [SimpleNamespace(observation_id="image", arrivals=list(self.arrivals))]

        def imaging(observation, request):
            self.requests.append(copy.deepcopy(request))
            return self.analysis

        return SimpleNamespace(
            result=SimpleNamespace(targets=[_spot(a) for a in self.arrivals], evaluation=_scope(),
                                   observations=observations, paths=list(self.paths)),
            identity={}, model_scope_issues=(), optical_solids=self.solids,
            results=lambda: SimpleNamespace(imaging=imaging))


def _spot(arrival):
    t = _target(f"spot_{arrival.beam.source_id}", 0.01)
    t.metric = "spot_rms_mm"
    return t


def _arrival(source_id, launched, arrived, wavelength=587.5618):
    return SimpleNamespace(beam=SimpleNamespace(source_id=source_id, wavelength_nm=wavelength, path_id=f"{source_id}#0"),
                           crossing_index=0, pupil_ray_count=launched, pupil_rays_arrived=arrived)


class _Report:
    def __init__(self, document):
        self.document = document

    def as_dict(self):
        return self.document


SOLIDS = _Report({"status": "VALID", "elements": [
    {"instance_id": "AS", "member_id": "STOP"},
    {"instance_id": "AS", "member_id": "L1", "gaps": [{"from_surface": "S1", "to_surface": "S2", "medium": "N-BK7",
                                                        "min_thickness_mm": 9.77, "edge_thickness_mm": 10.16}]},
    {"instance_id": "AS", "member_id": "L4", "gaps": [{"from_surface": "S1", "to_surface": "S2", "medium": "N-BK7",
                                                        "min_thickness_mm": 3.28, "edge_thickness_mm": 3.28}]},
    {"instance_id": "W", "member_id": None, "gaps": [{"from_surface": "S1", "to_surface": "S2", "medium": "F2",
                                                       "min_thickness_mm": 1.0}]}]})


def _sources_problem(*constraints, objectives=(), **kw):
    return ea.Problem(project={"targets": kw.pop("targets", [])}, variables=[], objectives=list(objectives),
                      constraints=list(constraints), **kw)


def test_solids_source_takes_the_smallest_selected_gap_and_names_it():
    problem = _sources_problem(ea.Constraint("thick", {"solids": {"component": "AS", "quantity": "min_thickness_mm"}},
                                             minimum=3.0, scale=0.5),
                               ea.Constraint("l1", {"solids": {"component": "AS", "member": "L1",
                                                               "quantity": "edge_thickness_mm"}}, minimum=3.0))
    session = SourcesSession(solids=SOLIDS)
    r = ea.Adapter(problem, session=session, edit=lambda d, ops: d).evaluate({})
    assert r.valid and r.feasible is True and session.outputs == [("solid_check",)]
    thick, l1 = r.constraints
    assert thick["value"] == 3.28 and thick["margin"] == pytest.approx(0.56)
    assert thick["binding"]["member_id"] == "L4" and thick["binding"]["from_surface"] == "S1"
    assert l1["value"] == 10.16 and l1["value_kind"] == "EXACT"


def test_solids_without_a_matching_gap_or_report_is_unavailable():
    problem = _sources_problem(ea.Constraint("t", {"solids": {"component": "NONE", "quantity": "min_thickness_mm"}},
                                             minimum=1.0))
    for solids in (SOLIDS, None):
        r = ea.Adapter(problem, session=SourcesSession(solids=solids), edit=lambda d, ops: d).evaluate({})
        assert not r.valid and r.reason["code"] == "QUANTITY_UNAVAILABLE"


def test_paraxial_source_reads_one_analysis_per_request():
    calls = []

    def paraxial(document, request):
        calls.append(request)
        return {"system": {"efl_mm": 50.1, "bfl_mm": 13.0, "input_plane": "in", "output_plane": "out"}}

    spec = {"components": ["AS"], "wavelength_nm": 587.5618}
    problem = _sources_problem(ea.Constraint("efl", {"paraxial": {**spec, "quantity": "efl_mm"}},
                                             minimum=49.75, maximum=50.25, scale=0.25),
                               objectives=[ea.Objective("bfl", {"paraxial": {**spec, "quantity": "bfl_mm"}}, goal=13.5)])
    session = SourcesSession()
    r = ea.Adapter(problem, session=session, edit=lambda d, ops: d, paraxial=paraxial).evaluate({})
    assert r.valid and len(calls) == 1 and calls[0] == spec and session.outputs == [()]
    assert r.constraints[0]["value"] == 50.1 and r.constraints[0]["margin"] == pytest.approx(0.6)
    assert r.objectives[0]["scaled_error"] == pytest.approx(-0.5) and "paraxial_analysis" in r.objectives[0]["basis_note"]


def test_a_refused_or_afocal_paraxial_analysis_is_a_reason():
    def refuse(document, request):
        raise ValueError("no component 'AS' in the Project")

    spec = {"components": ["AS"], "wavelength_nm": 587.5618, "quantity": "efl_mm"}
    problem = _sources_problem(ea.Constraint("efl", {"paraxial": spec}, minimum=49.0))
    r = ea.Adapter(problem, session=SourcesSession(), edit=lambda d, ops: d, paraxial=refuse).evaluate({})
    assert not r.valid and r.reason["code"] == "ANALYSIS_REFUSED" and r.reason["stage"] == "paraxial"
    afocal = ea.Adapter(problem, session=SourcesSession(), edit=lambda d, ops: d,
                        paraxial=lambda d, q: {"system": {"efl_mm": None}}).evaluate({})
    assert afocal.reason["code"] == "QUANTITY_UNAVAILABLE"


PARAXIAL_REPLY = {"system": {"efl_mm": 50.1, "bfl_mm": 13.0, "input_plane": "in", "output_plane": "out"}}


class ParaxialSession(SourcesSession):
    """A session with ``paraxial_analysis`` (os-optics#206): records the calls and the order of the session's work."""

    def __init__(self):
        super().__init__()
        self.calls, self.evaluated = [], []

    def evaluate(self, document, outputs=(), targets=None):
        self.calls.append("evaluate")
        self.evaluated.append(document)
        return super().evaluate(document, outputs=outputs, targets=targets)

    def paraxial_analysis(self, project, request):
        self.calls.append(("paraxial", project, copy.deepcopy(request)))
        return copy.deepcopy(PARAXIAL_REPLY)


def _paraxial_problem():
    spec = {"components": ["AS"], "wavelength_nm": 587.5618}
    return spec, _sources_problem(ea.Constraint("efl", {"paraxial": {**spec, "quantity": "efl_mm"}},
                                                minimum=49.75, maximum=50.25, scale=0.25),
                                  objectives=[ea.Objective("bfl", {"paraxial": {**spec, "quantity": "bfl_mm"}},
                                                           goal=13.5)])


def test_paraxial_source_runs_through_the_session_on_the_candidate_it_evaluated():
    spec, problem = _paraxial_problem()
    session = ParaxialSession()
    r = ea.Adapter(problem, session=session, edit=lambda d, ops: dict(d)).evaluate({})
    assert r.valid and r.constraints[0]["value"] == 50.1 and r.objectives[0]["scaled_error"] == pytest.approx(-0.5)
    assert [c if c == "evaluate" else c[0] for c in session.calls] == ["evaluate", "paraxial"]
    assert session.calls[1][1] is session.evaluated[0] and session.calls[1][2] == spec  # the same candidate object
    hooked = ParaxialSession()
    r = ea.Adapter(problem, session=hooked, edit=lambda d, ops: d,
                   paraxial=lambda d, q: {"system": {"efl_mm": 50.0, "bfl_mm": 13.5}}).evaluate({})
    assert r.constraints[0]["value"] == 50.0 and hooked.calls == ["evaluate"]  # a given hook comes first


def test_paraxial_source_without_the_session_method_uses_the_function(monkeypatch):
    """An Engine session without ``paraxial_analysis`` (os-optics before #206): ``os_optics.local.paraxial_analysis``
    reads the candidate, with the same request and the same results as through a session that has the method."""
    calls = []

    def function(project, request):
        calls.append((project, copy.deepcopy(request)))
        return copy.deepcopy(PARAXIAL_REPLY)

    local = type(sys)("os_optics.local")
    local.paraxial_analysis = function
    monkeypatch.setitem(sys.modules, "os_optics.local", local)
    spec, problem = _paraxial_problem()
    session = SourcesSession()
    assert not hasattr(session, "paraxial_analysis")
    plain = ea.Adapter(problem, session=session, edit=lambda d, ops: d).evaluate({})
    assert plain.valid and len(calls) == 1 and calls[0][1] == spec
    through = ea.Adapter(problem, session=ParaxialSession(), edit=lambda d, ops: d).evaluate({})
    assert len(calls) == 1 and through.as_dict() == plain.as_dict()


@pytest.mark.parametrize("policy, feasible, infeasible", [("infeasible", False, ["RAYS_LOST"]), ("report", True, [])])
def test_lost_pupil_rays_follow_the_ray_loss_policy(policy, feasible, infeasible):
    targets = [{"target_id": f"spot_{s}", "metric": "spot_rms_mm", "observation_id": "image", "source_id": s,
                "wavelength_nm": 587.5618, "parameters": []} for s in ("ON", "OFF")]
    problem = _sources_problem(ea.Constraint("off", {"target": "spot_OFF"}, maximum=0.05),
                               objectives=[ea.Objective("on", {"target": "spot_ON"}, scale=0.01)],
                               targets=targets, ray_loss=policy)
    session = SourcesSession(arrivals=[_arrival("ON", 96, 96), _arrival("OFF", 96, 89)])
    r = ea.Adapter(problem, session=session, edit=lambda d, ops: d).evaluate({})
    assert r.valid and r.feasible is feasible and r.infeasible == infeasible
    assert r.ray_loss == [{"name": "off", "target": "spot_OFF", "pupil_rays_launched": 96, "pupil_rays_arrived": 89,
                           "pupil_rays_lost": 7}]
    assert r.residuals == [1.0, 0.0]  # the residuals are not changed by the policy
    assert r.constraints[0]["pupil_rays_arrived"] == 89 and r.objectives[0]["pupil_rays_launched"] == 96


def test_rays_source_bounds_the_share_of_arriving_pupil_rays():
    targets = [{"target_id": "spot_OFF", "metric": "spot_rms_mm", "observation_id": "image", "source_id": "OFF",
                "parameters": []}, {"target_id": "power", "metric": "power_W", "observation_id": "image"}]
    problem = _sources_problem(ea.Constraint("kept", {"rays": {"target": "spot_OFF"}}, minimum=0.9, scale=0.01),
                               targets=targets)
    session = SourcesSession(arrivals=[_arrival("OFF", 96, 86)])
    r = ea.Adapter(problem, session=session, edit=lambda d, ops: d).evaluate({})
    kept = r.constraints[0]
    assert kept["value"] == pytest.approx(86 / 96) and kept["margin"] == pytest.approx((86 / 96 - 0.9) / 0.01)
    assert r.feasible is False and r.infeasible == ["CONSTRAINT_VIOLATED"] and r.ray_loss == []
    assert session.outputs == [("plane_readings",)]
    with pytest.raises(ea.ProblemError, match="pupil-ray metric"):
        _sources_problem(ea.Constraint("p", {"rays": {"target": "power"}}, minimum=0.9), targets=targets)


FREQS = [0.0, 20.0]


def _analysis(lines):
    quantities, arrays = [], {}
    for source, wavelength, value in lines:
        qid = f"{source}#0.mtf_tangential"
        quantities.append(SimpleNamespace(
            quantity_id=qid, state=SimpleNamespace(value="KNOWN"), value_basis=None, values_ref=qid, convergence=None,
            reason=None, message="", scope=SimpleNamespace(observation_id="image", source_id=source, field_id=None,
                                                           wavelength_nm=wavelength)))
        arrays[f"{source}#0.frequencies_cyc_per_mm"] = FREQS
        arrays[qid] = [1.0, value]
    return SimpleNamespace(quantities=quantities, arrays=arrays)


def _mtf_constraint(name, **spec):
    return ea.Constraint(name, {"mtf": {"observation": "image", "frequency_cyc_per_mm": 20, **spec}}, minimum=0.3)


PATHS = [SimpleNamespace(source_id=s, wavelength_nm=w) for s in ("F0", "F1", "F2") for w in (486.1327, 587.5618)]


def test_mtf_requests_name_only_the_fields_and_lines_every_constraint_selects():
    analysis = _analysis([("F1", 587.5618, 0.6), ("F2", 587.5618, 0.4)])
    problem = _sources_problem(_mtf_constraint("f1", source_id="F1", wavelength_nm=587.56),
                               _mtf_constraint("f2", source_id="F2", wavelength_nm=587.5618))
    session = SourcesSession(paths=PATHS, analysis=analysis)
    r = ea.Adapter(problem, session=session, edit=lambda d, ops: d).evaluate({})
    assert r.valid and [c["value"] for c in r.constraints] == [0.6, 0.4]
    request = session.requests[0]
    # the Engine's own line wavelength (it matches within 1e-6 nm), not the selector's 587.56
    assert request["fields"] == ["F1", "F2"] and request["wavelengths_nm"] == [587.5618]
    assert request["frequencies_cyc_per_mm"] == FREQS and r.constraints[0]["imaging_request"] == request


def test_mtf_requests_stay_whole_when_one_constraint_selects_everything():
    analysis = _analysis([("F1", 587.5618, 0.6), ("F2", 587.5618, 0.4)])
    problem = _sources_problem(_mtf_constraint("f1", source_id="F1"), _mtf_constraint("all"))
    session = SourcesSession(paths=PATHS, analysis=analysis)
    ea.Adapter(problem, session=session, edit=lambda d, ops: d).evaluate({})
    assert "fields" not in session.requests[0] and "wavelengths_nm" not in session.requests[0]
    stated = _sources_problem(_mtf_constraint("f1", source_id="F1"), imaging={"fields": ["F0", "F1"]})
    session = SourcesSession(paths=PATHS, analysis=analysis)
    ea.Adapter(stated, session=session, edit=lambda d, ops: d).evaluate({})
    assert session.requests[0]["fields"] == ["F0", "F1"]  # a request that states its fields is kept


def test_new_sources_are_validated_when_the_problem_is_built():
    for source, match in (({"paraxial": {"components": [], "wavelength_nm": 500, "quantity": "efl_mm"}}, "components"),
                          ({"paraxial": {"components": ["L"], "wavelength_nm": 0, "quantity": "efl_mm"}}, "wavelength"),
                          ({"paraxial": {"components": ["L"], "wavelength_nm": 500, "quantity": "efl_mm", "x": 1}},
                           "keys"),
                          ({"solids": {"quantity": "volume_mm3"}}, "quantity"),
                          ({"solids": {}}, "needs quantity"),
                          ({"power": {}}, "source is")):
        with pytest.raises(ea.ProblemError, match=match):
            _sources_problem(ea.Constraint("c", source, minimum=0.0))
    with pytest.raises(ea.ProblemError, match="ray_loss"):
        _sources_problem(ea.Constraint("c", {"solids": {"quantity": "min_thickness_mm"}}, minimum=0.0),
                         ray_loss="ignore")


# --------------------------------------------------------------------------------------------- workers (#131)

def _normalized(out):
    """history.jsonl and result.json of a run without what depends on the worker count: the seconds of each
    evaluation, the timing counts and the count keys that describe the workers."""
    lines = [{k: v for k, v in line.items() if k != "seconds"} for line in _history(out)]
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    for key in ("seconds", "workers", "parallel_seconds", "pool"):
        result["counts"].pop(key)
    for part in (result["verification"] or {}).values():
        if isinstance(part, dict):
            part.pop("seconds", None)
    return lines, result


@pytest.fixture
def named(monkeypatch):
    """``optimize.run`` on fakes worker processes can import by name (``fake`` uses a closure as session factory)."""
    monkeypatch.setattr(optimize, "_base_identity", lambda *_: {"project_hash": "h", "engine_input_hash": "i",
                                                                      "catalog_version": None})

    def run(spec, out, *, session_factory=QuadraticSession, **kw):
        return optimize.run(spec, out, session_factory=session_factory, adapter_options={"edit": _set}, **kw)

    return run


def _enough_cpus(monkeypatch, workers):
    """Machines with fewer logical CPUs than ``workers`` refuse them (BUDGET_INVALID); the fakes need no CPU."""
    from os_optics_kit.study import resources

    real = resources.cpu_count()
    monkeypatch.setattr(resources, "cpu_count", lambda: max(real, workers))


def _pool_processes(monkeypatch):
    """Keep every ProbePool a run starts, to check its processes afterwards."""
    from os_optics_kit.study import probe_pool

    pools, start = [], probe_pool.ProbePool.start

    def keep(self):
        pools.append(self)
        return start(self)

    monkeypatch.setattr(probe_pool.ProbePool, "start", keep)
    return pools


def _no_process_left(pools):
    import multiprocessing

    for pool in pools:
        for worker in [*pool.slots, *pool._pool]:
            if worker is not None:
                assert not worker.process.is_alive() and worker.process.exitcode is not None
    assert multiprocessing.active_children() == []


@scipy_needed
@pytest.mark.parametrize("method, workers, given", [("trf", 4, "argument"), ("slsqp", 3, "spec")])
def test_workers_do_not_change_history_or_result(named, tmp_path, monkeypatch, method, workers, given):
    """--workers 1 and N give the same history.jsonl and result.json except seconds and the timing counts; N is how
    the search ran, so spec.json and ``settings`` do not record it."""
    _enough_cpus(monkeypatch, workers)
    pools = _pool_processes(monkeypatch)
    spec = _spec(constraints=[{"name": "a_floor", "source": {"target": "a"}, "minimum": 1.5}],
                 verify={"ops": [{"op": "set_x", "name": "b", "value": -2.5}]})
    spec["variables"][0]["nominal"] = 2.0  # a feasible start: both methods have a best Project
    serial = named(spec, tmp_path / "serial", method=method)
    if given == "spec":
        spec["solver"]["workers"] = workers
        parallel = named(spec, tmp_path / "parallel", method=method)
    else:
        parallel = named(spec, tmp_path / "parallel", method=method, workers=workers)
    assert _normalized(tmp_path / "serial") == _normalized(tmp_path / "parallel")
    for name in ("spec.json", "best-project.json"):
        assert (tmp_path / "serial" / name).read_bytes() == (tmp_path / "parallel" / name).read_bytes()
    assert "workers" not in parallel["settings"] and "workers" not in json.loads(
        (tmp_path / "parallel" / "spec.json").read_text(encoding="utf-8"))["solver"]
    assert serial["counts"]["workers"] == 1 and serial["counts"]["pool"] is None
    assert serial["counts"]["parallel_seconds"] == 0.0
    counts = parallel["counts"]
    assert counts["workers"] == workers and counts["parallel_seconds"] > 0
    pool = counts["pool"]
    assert pool["workers"] == min(workers, 4)  # at most one worker per probe of a Jacobian: 2 x 2 variables
    assert sum(b["probes"] for b in pool["batches"]) == counts["by_role"]["jacobian"]
    assert pool["fallbacks"] == 0 and pool["respawns"] == 0 and isinstance(pool["start_seconds"], float)
    assert all(isinstance(d["init_s"], float) and isinstance(d["first_evaluation_s"], float)
               for d in pool["workers_detail"])
    assert parallel["verification"]["reproduction"]["status"] == "REPRODUCED"
    _no_process_left(pools)


@scipy_needed
@pytest.mark.parametrize("budget", [3, 7])
def test_budget_exhausted_mid_jacobian_stops_at_the_same_index(named, tmp_path, monkeypatch, budget):
    """2 variables, 4 probes per Jacobian: both budgets end inside a Jacobian, at the same evaluation for every N."""
    _enough_cpus(monkeypatch, 3)
    runs = {workers: named(_spec(), tmp_path / f"w{workers}", max_evaluations=budget, workers=workers)
            for workers in (1, 2, 3)}
    reference = _normalized(tmp_path / "w1")
    assert reference[0][-1]["role"] == "jacobian" and runs[1]["counts"]["by_role"]["jacobian"] % 4 != 0
    for workers, result in runs.items():
        assert result["termination"]["reason"] == "BUDGET_EXHAUSTED" and result["counts"]["evaluations"] == budget
        assert [line["index"] for line in _history(tmp_path / f"w{workers}")] == list(range(budget))
        assert _normalized(tmp_path / f"w{workers}") == reference


class _InProcess:
    """An executor that evaluates here, and logs the positions it was given."""

    def __init__(self, adapter):
        self.adapter, self.positions = adapter, []

    def map(self, probes):
        self.positions.append([p for p, _ in probes])
        return [(self.adapter.evaluate(list(x)), 0.0) for _, x in probes]


def test_prefetch_counts_hits_and_stops_at_the_budget_like_serial():
    problem = optimize.load_spec(_spec(), edit=_set)["problem"]
    calls = [([0.0, 0.0], "start"), "prefetch", ([0.1, 0.0], "jacobian"), ([0.0, 0.0], "jacobian"),
             ([0.1, 0.0], "jacobian"), ([0.0, 0.1], "jacobian"), ([0.0, 0.0], "jacobian"), ([0.2, 0.0], "step"),
             "prefetch", ([0.3, 0.0], "jacobian"), ([0.2, 0.0], "jacobian"), ([0.2, 0.1], "jacobian"),
             ([0.2, 0.0], "jacobian")]
    batches = [[c[0] for c in calls[2:7]], [c[0] for c in calls[9:13]]]

    def play(executor_of, budget):
        session = QuadraticSession()
        adapter = ea.Adapter(problem, session=session, edit=_set)
        executor = executor_of(adapter)
        evaluator = solvers.Evaluator(adapter, budget, executor=executor)
        batch = iter(batches)
        stopped = None
        try:
            for call in calls:
                if call == "prefetch":
                    evaluator.prefetch(next(batch), "jacobian")
                else:
                    evaluator(*call)
        except solvers.BudgetExhausted:
            stopped = len(evaluator.records)
        return ([(r.index, r.role, r.x, r.result.as_dict()) for r in evaluator.records], evaluator.cache_hits,
                stopped, executor)

    for budget in (100, 6, 4, 1):
        serial = play(lambda adapter: None, budget)
        parallel = play(_InProcess, budget)
        assert parallel[:3] == serial[:3]
    assert play(_InProcess, 100)[3].positions == [[0, 3], [0, 2]]  # cached and repeated probes are not sent
    assert play(_InProcess, 4)[3].positions == [[0, 3]]  # the second batch does not fit: nothing is sent
    assert serial[2] == 1  # budget 1: the start, then the first probe stops


def test_probe_positions_are_pinned_to_slots():
    from os_optics_kit.study.probe_pool import slot_queues

    assert slot_queues([0, 1, 2, 3, 4, 5], 4) == [[0, 4], [1, 5], [2], [3]]
    # positions dropped as cached do not move the others: position p always goes to slot p mod W
    assert slot_queues([1, 3, 4, 9], 3) == [[1, 3], [0, 2], []]


def test_probe_reply_round_trip_is_exact():
    """A worker returns ``dict(vars(CandidateResult))`` pickled: NaN, infinities, -0.0, tuples and numpy scalars in
    readings, reasons and members arrive bit for bit, so the history and result are the ones this process writes."""
    import pickle

    np = pytest.importorskip("numpy")  # installed with os-optics; the no-engine unit jobs have none

    nan, inf = float("nan"), float("inf")
    valid = ea.CandidateResult(
        x={"a": -0.0, "b": 1e-300}, valid=True, residuals=[0.5, -0.0], residual_names=["objective:o", "constraint:c"],
        objective=0.25, residual_objective=0.25, dls_compatible=True,
        objectives=[{"name": "o", "source": {"target": "a"}, "value": np.float64(1.5), "goal": 1.0,
                     "scaled_error": 0.5, "reading": {"members": [(1, nan), (2, -inf)], "rays": np.int64(7)}}],
        constraints=[{"name": "c", "source": {"mtf": {"observation": "img"}}, "value": 0.6, "minimum": 0.5,
                      "maximum": None, "margin": np.float64(0.1), "satisfied": True,
                      "members": [{"value": inf, "line": ("SRC#0", 587.56)}]}],
        feasible=True, evaluation={"complete": True}, identity={"result_hash": "r"}, infeasible=[],
        ray_loss=[{"name": "o", "pupil_rays_lost": 3}])
    invalid = ea.CandidateResult(
        x={"a": 1.0, "b": nan}, valid=False, residuals=[1000.0, 1000.0], residual_names=["o", "c"],
        reason={"code": "RESIDUAL_NOT_FINITE", "not_finite": ["c"], "reading": {"value": nan, "bound": -inf}})
    for original in (valid, invalid):
        rebuilt = ea.CandidateResult(**pickle.loads(pickle.dumps(dict(vars(original)))))
        assert pickle.dumps(rebuilt, protocol=5) == pickle.dumps(original, protocol=5)
        assert rebuilt.as_dict() == original.as_dict()
        line = [optimize.history_line(solvers.EvaluationRecord(3, {"a": 1.0}, "jacobian", r, 0.1))
                for r in (original, rebuilt)]
        assert json.dumps(wc.json_safe(line[0])) == json.dumps(wc.json_safe(line[1]))


class SlowSession(QuadraticSession):
    """QuadraticSession taking 0.4 s per evaluation (worker processes import it by name)."""

    def evaluate(self, document, outputs=(), targets=None):
        import time

        time.sleep(0.4)
        return super().evaluate(document, outputs, targets)


@scipy_needed
def test_ctrl_c_with_workers_is_interrupted_and_leaves_no_process(named, monkeypatch, tmp_path):
    import _thread
    import threading

    from os_optics_kit.study import probe_pool

    _enough_cpus(monkeypatch, 2)
    pools = _pool_processes(monkeypatch)
    real_map, timers = probe_pool.ProbePool.map, []

    def interrupted_map(self, probes):  # Ctrl-C arrives while the workers evaluate the first Jacobian's probes
        timers.append(threading.Timer(0.6, _thread.interrupt_main))
        timers[-1].start()
        return real_map(self, probes)

    monkeypatch.setattr(probe_pool.ProbePool, "map", interrupted_map)
    out = tmp_path / "out"
    result = named(_spec(), out, session_factory=SlowSession, workers=2)
    for timer in timers:
        timer.cancel()
    assert result["status"] == "INTERRUPTED" and result["termination"]["reason"] == "INTERRUPTED"
    assert optimize.EXIT_CODES[result["status"]] == 130 and result["verification"] is None
    lines = _history(out)
    assert [line["index"] for line in lines] == list(range(result["counts"]["evaluations"]))
    assert lines[0]["role"] == "start" and len(timers) == 1
    assert json.loads((out / "result.json").read_text(encoding="utf-8"))["status"] == "INTERRUPTED"
    _no_process_left(pools)


class CrashingSession(QuadraticSession):
    """Ends its worker process abruptly on the first evaluation any worker makes (a marker file says it happened);
    never in the calling process."""

    def evaluate(self, document, outputs=(), targets=None):
        import multiprocessing
        import os

        marker = os.environ.get("OS_OPTICS_KIT_TEST_CRASH_MARKER")
        if marker and multiprocessing.parent_process() is not None:
            try:
                os.close(os.open(marker, os.O_CREAT | os.O_EXCL))
            except FileExistsError:
                pass
            else:
                os._exit(3)
        return super().evaluate(document, outputs, targets)


@scipy_needed
def test_a_lost_worker_probe_is_evaluated_here_with_the_same_history(named, monkeypatch, tmp_path):
    _enough_cpus(monkeypatch, 2)
    pools = _pool_processes(monkeypatch)
    monkeypatch.setenv("OS_OPTICS_KIT_TEST_CRASH_MARKER", str(tmp_path / "crashed"))
    runs = {workers: named(_spec(), tmp_path / f"w{workers}", session_factory=CrashingSession, workers=workers)
            for workers in (1, 2)}
    assert (tmp_path / "crashed").exists()
    assert _normalized(tmp_path / "w1") == _normalized(tmp_path / "w2")
    pool = runs[2]["counts"]["pool"]
    assert pool["fallbacks"] >= 1 and pool["respawns"] == 1 and runs[2]["status"] == "CONVERGED"
    _no_process_left(pools)


def test_worker_functions_go_by_name():
    from os_optics_kit.study import probe_pool

    assert probe_pool.reference(QuadraticSession, "f") == f"{QuadraticSession.__module__}:QuadraticSession"
    assert probe_pool.reference(_set, "edit") == f"{_set.__module__}:_set" and probe_pool.reference(None, "x") is None
    with pytest.raises(wc.WorkflowError) as refused:
        probe_pool.reference(QuadraticSession(), "session_factory")
    assert refused.value.code == "BAD_ARGUMENT" and refused.value.details["argument"] == "session_factory"


@pytest.mark.parametrize("change, code", [
    ({"workers": 10_000}, "BUDGET_INVALID"),
    ({"workers": 2, "session_factory": lambda: QuadraticSession()}, "BAD_ARGUMENT"),
    ({"workers": 2, "adapter_options": {"edit": lambda document, ops: _set(document, ops)}}, "BAD_ARGUMENT"),
    ({"workers": 0}, "SPEC_INVALID"),
    ({"workers": True}, "SPEC_INVALID"),
])
def test_workers_are_refused_before_anything_is_evaluated_or_written(monkeypatch, tmp_path, change, code):
    from os_optics_kit.study import probe_pool

    monkeypatch.setattr(optimize, "_base_identity", lambda *_: {"project_hash": "h"})
    monkeypatch.setattr(probe_pool.ProbePool, "start", lambda self: pytest.fail("no pool may start"))
    session = QuadraticSession()
    kw = {"session": session, "session_factory": QuadraticSession, "adapter_options": {"edit": _set}, **change}
    with pytest.raises(wc.WorkflowError) as refused:
        optimize.run(_spec(), tmp_path / "out", **kw)
    assert refused.value.code == code
    assert session.calls == 0 and not (tmp_path / "out").exists()


class BrokenSession:
    """A session that cannot start."""

    def __init__(self):
        raise RuntimeError("no licence for this session")


@pytest.mark.parametrize("case, code", [("digest", "PROBE_POOL_MISMATCH"), ("session", "PROBE_POOL_FAILED")])
def test_a_worker_that_cannot_build_the_run_stops_it(tmp_path, case, code):
    """No silent fallback: a worker whose spec.json gives another problem, or whose session cannot start, refuses."""
    from os_optics_kit.study import probe_pool

    loaded = optimize.load_spec(_spec(), edit=_set)
    wc.write_json(tmp_path / "spec.json", loaded["spec"])
    adapter = ea.Adapter(loaded["problem"], session=QuadraticSession(), edit=_set)
    digest = probe_pool.problem_digest(loaded["problem"])
    assert probe_pool.problem_digest(optimize.load_spec(tmp_path / "spec.json", edit=_set)["problem"]) == digest
    refs = {"session_factory": probe_pool.reference(BrokenSession if case == "session" else QuadraticSession, "f"),
            "edit": probe_pool.reference(_set, "edit")}
    with probe_pool.ProbePool(1, tmp_path / "spec.json", digest="0" * 64 if case == "digest" else digest, refs=refs,
                              fallback=adapter.evaluate) as pool:
        pool.start()
        with pytest.raises(wc.WorkflowError) as refused:
            pool.map([(0, [0.5, 0.5])])
    assert refused.value.code == code and pool.fallbacks == 0
    _no_process_left([pool])


# --------------------------------------------------------------------------------------------- lagged rows (#132)

class MtfSession:
    """Rosenbrock's residuals as targets, ``r1 = 10 (b - a^2)`` and ``r2 = 1 - a``, and the MTF of plane ``image`` at
    20/mm, ``0.9 - 0.1 (a - 1)^2 - 0.05 (b - 1)^2``, from ``results().imaging`` (an analysis run on request). Each
    evaluation logs the outputs asked for and whether the imaging analysis ran (``log``; ``made`` keeps every
    session of this process)."""

    made: list = []

    def __init__(self):
        self.log = []
        MtfSession.made.append(self)

    def evaluate(self, document, outputs=(), targets=None):
        x = document.get("x", {})
        a, b = float(x.get("a", 0.0)), float(x.get("b", 0.0))
        entry = {"outputs": tuple(outputs), "imaging": False, "x": (a, b)}
        self.log.append(entry)

        def imaging(observation, request):
            entry["imaging"] = True
            return _analysis([("F0", 587.5618, 0.9 - 0.1 * (a - 1) ** 2 - 0.05 * (b - 1) ** 2)])

        values = {"r1": 10.0 * (b - a * a), "r2": 1.0 - a}
        return SimpleNamespace(result=SimpleNamespace(targets=[_target(k, v) for k, v in values.items()],
                                                      evaluation=_scope(), paths=[]),
                               identity={"engine_version": "fake", "engine_build_id": "fake", "project_hash": "h",
                                         "engine_input_hash": json.dumps(x, sort_keys=True), "result_hash": "r"},
                               model_scope_issues=(), results=lambda: SimpleNamespace(imaging=imaging))


def _mtf_spec(lagged=None, method="trf", minimum=0.6, max_evaluations=400):
    spec = {"description": "Rosenbrock's valley from (-1.2, 1) under an MTF floor, for the lagged-row tests",
            "project": {"targets": [{"target_id": "r1"}, {"target_id": "r2"}], "x": {"a": -1.2, "b": 1.0},
                        "observations": [{"observation_id": "image"}]},
            "variables": [{"name": n, "ops": [{"op": "set_x", "name": n, "value": "$value"}], "bounds": [-5, 5],
                           "nominal": v} for n, v in (("a", -1.2), ("b", 1.0))],
            "objectives": [{"name": "r1", "source": {"target": "r1"}}, {"name": "r2", "source": {"target": "r2"}}],
            "constraints": [{"name": "mtf_floor", "source": {"mtf": {"observation": "image", "frequency_cyc_per_mm": 20}},
                             "minimum": minimum, "scale": 0.1}],
            "solver": {"method": method, "max_evaluations": max_evaluations,
                       "tolerances": {"ftol": 1e-10, "xtol": 1e-10, "gtol": 1e-10}}}
    if lagged is not None:
        spec["solver"]["lagged"] = lagged
    return spec


@scipy_needed
@pytest.mark.parametrize("method", ["trf", "slsqp"])
@pytest.mark.parametrize("every", [2, 3])
def test_lagged_mtf_rows_refresh_at_the_first_jacobian_and_every_n(named, monkeypatch, tmp_path, method, every):
    """A lagged MTF row is computed at the first Jacobian and then every ``refresh_every``-th: in between the probes
    skip the imaging analysis (their lines say ``lagged: ["mtf"]``) and the row is the last full Jacobian's, while
    the fresh rows are the finite differences of the current probes. Steps and the start are always full."""
    jacobians = []
    real = solvers._jacobian

    def spy(values, z, space, settings, prefetch=None, lag=None, name="residuals"):
        out = real(values, z, space, settings, prefetch, lag, name)
        jacobians.append({"name": name, "z": list(z), "entry": dict(lag.log[-1]), "rows": [list(r) for r in out]})
        return out

    monkeypatch.setattr(solvers, "_jacobian", spy)
    MtfSession.made.clear()
    result = named(_mtf_spec({"sources": ["mtf"], "refresh_every": every}, method=method), tmp_path / "out",
                   session_factory=MtfSession)
    lines = _history(tmp_path / "out")
    log = [line for line in MtfSession.made[0].log]
    assert len(log) == len(lines)
    # the lag log: full at the first Jacobian and whenever refresh_every Jacobians have passed (or a confirmation)
    entries = list({j["entry"]["jacobian"]: j["entry"] for j in jacobians}.values())
    assert entries[0]["full"] is True and entries[0]["jacobian"] == 0
    for before, entry in zip(entries, entries[1:]):
        assert entry["age"] <= every - 1
        if entry["full"] and not entry.get("confirmation"):
            assert before["age"] == every - 1  # refreshed exactly when due, not earlier
        if not entry["full"]:
            assert entry["age"] == before["age"] + 1
    lagged_entries = [e for e in entries if not e["full"]]
    assert lagged_entries, "the run must lag some Jacobians"
    # the history: only the probes of lagged Jacobians are lagged, and they did not run the imaging analysis
    for line, call in zip(lines, log):
        assert ("lagged" in line) == (not call["imaging"])
        if "lagged" in line:
            assert line["role"] == "jacobian" and line["lagged"] == ["mtf"]
            assert line["constraints"]["mtf_floor"] == {"value": None, "margin": None, "satisfied": None}
            assert line["feasible"] is None and line["residuals"].get("constraint:mtf_floor") is None
            assert "plane_readings" not in call["outputs"]
    assert all(line["role"] == "jacobian" for line in lines if "lagged" in line)
    # lagged rows are the stored rows of the last full Jacobian of the same values function
    mtf_row = 2 if method == "trf" else 0
    name = "residuals" if method == "trf" else "constraint"
    stored = None
    for j in jacobians:
        if j["name"] != name:
            continue
        if j["entry"]["full"]:
            stored = j["rows"][mtf_row]
        else:
            assert j["rows"][mtf_row] == stored
            assert all(math.isfinite(v) for row in j["rows"] for v in row)
    counts = result["counts"]["lagged"]
    assert counts["sources"] == ["mtf"] and counts["refresh_every"] == every
    assert counts["jacobians"] == len(entries) and counts["lagged_jacobians"] == len(lagged_entries)
    assert counts["full_jacobians"] + counts["lagged_jacobians"] == counts["jacobians"]
    assert counts["lagged_evaluations"] == sum(1 for line in lines if "lagged" in line)
    assert counts["lagged_rows"] == len(lagged_entries)  # one lagged row (the MTF floor) per lagged Jacobian
    assert result["settings"]["lagged"] == {"sources": ["mtf"], "refresh_every": every}
    if result["termination"]["reason"] == "CONVERGED":
        assert result["termination"]["last_jacobian_lagged"] is False
    # best, closest and the feasible counts come from full evaluations; the best is verified in full
    full = [line for line in lines if "lagged" not in line]
    assert result["feasible_count"] == sum(1 for line in full if line["valid"] and line["feasible"] is True)
    assert result["best"] is not None and "lagged" not in lines[result["best"]["index"]]
    assert result["verification"]["reproduction"]["status"] == "REPRODUCED"


@scipy_needed
@pytest.mark.parametrize("method, every", [("trf", 3), ("slsqp", 1000)])
def test_convergence_on_a_lagged_jacobian_is_confirmed_on_a_full_one(named, tmp_path, method, every):
    """Both solvers stop here on a lagged Jacobian; the search then goes on from that point with a full Jacobian, so
    CONVERGED never rests on lagged rows."""
    MtfSession.made.clear()
    result = named(_mtf_spec({"sources": ["mtf"], "refresh_every": every}, method=method), tmp_path / "out",
                   session_factory=MtfSession)
    lag = result["counts"]["lagged"]
    assert lag["confirmations"] >= 1 and lag["lagged_jacobians"] >= 1
    assert result["termination"]["reason"] in ("CONVERGED", "CONVERGED_INFEASIBLE")
    assert result["termination"]["last_jacobian_lagged"] is False
    lines = _history(tmp_path / "out")
    probes = [line for line in lines if line["role"] == "jacobian"]
    restart = max(i for i, line in enumerate(probes) if "lagged" in line) + 1
    assert restart < len(probes)  # full probes follow the last lagged ones: the confirming Jacobian
    assert lines[result["termination"]["solver_index"]].get("lagged") is None


@scipy_needed
def test_a_trf_stop_on_a_step_from_a_lagged_jacobian_is_confirmed(named, monkeypatch, tmp_path):
    """An ``ftol`` stop of ``trf`` is tested on the step the previous Jacobian gave: SciPy forms the Jacobian at the
    accepted point before it stops, so the last Jacobian begun is not the one the stop rests on. Here the first leg
    stops (status 2) on a step from a lagged Jacobian while the Jacobian at its last point is full; the stop is still
    confirmed, and only a leg whose stop rests on a full Jacobian ends the search."""
    import numpy as np
    import scipy.optimize

    real = scipy.optimize.least_squares
    legs = []

    def least_squares(fun, x0, **kwargs):
        asked = []

        def counted(z):
            asked.append(np.array(z, copy=True))
            return fun(z)

        res = real(counted, x0, **kwargs)
        legs.append({"status": int(res.status), "accepted": bool(np.array_equal(asked[-1], res.x))})
        return res

    real_legs = solvers._legs

    def spy(run_leg, start, settings, lag):
        def leg(z, cap):
            begun = len(lag.log)
            out = run_leg(z, cap)
            legs[-1]["full"] = [entry["full"] for entry in lag.log[begun:]]
            return out
        return real_legs(leg, start, settings, lag)

    monkeypatch.setattr(scipy.optimize, "least_squares", least_squares)
    monkeypatch.setattr(solvers, "_legs", spy)
    spec = _mtf_spec({"sources": ["mtf"], "refresh_every": 2}, minimum=1.0)
    spec["solver"]["tolerances"] = {"ftol": 1e-2, "xtol": 1e-15, "gtol": 1e-15}
    MtfSession.made.clear()
    result = named(spec, tmp_path / "out", session_factory=MtfSession)
    first = legs[0]
    assert first["status"] == 2 and first["accepted"] and first["full"][-2:] == [False, True]  # the case at issue

    def deciding(leg):  # the Jacobian the leg's stop was tested on
        return leg["full"][-2] if leg["status"] in (2, 3, 4) and leg["accepted"] else leg["full"][-1]

    assert len(legs) >= 2 and result["counts"]["lagged"]["confirmations"] == len(legs) - 1
    assert not any(deciding(leg) for leg in legs[:-1]) and deciding(legs[-1])
    assert result["termination"]["reason"] in ("CONVERGED", "CONVERGED_INFEASIBLE")
    assert result["termination"]["last_jacobian_lagged"] is False


@scipy_needed
@pytest.mark.parametrize("cap", [36, 37, 40])
def test_slsqp_lag_confirmation_counts_iterations_against_max_iterations(named, tmp_path, cap):
    """Under ``slsqp`` ``max_iterations`` is SciPy's ``maxiter``: the legs share it in iterations, not in function
    calls. This search converges on a lagged Jacobian after 36 iterations (45 objective calls) and its confirmation
    takes one more; a cap of 37 or more converges within the cap, a cap of 36 leaves no room and says so."""
    MtfSession.made.clear()
    spec = _mtf_spec({"sources": ["mtf"], "refresh_every": 1000}, method="slsqp")
    spec["solver"]["max_iterations"] = cap
    result = named(spec, tmp_path / "out", session_factory=MtfSession)
    termination, counts = result["termination"], result["counts"]
    assert counts["iterations"] <= cap
    if cap == 36:
        assert termination["reason"] == "ITERATION_LIMIT" and counts["iterations"] == 36
        assert counts["lagged"]["confirmations"] == 0 and "left no room" in termination["solver_message"]
    else:
        assert termination["reason"] == "CONVERGED" and counts["iterations"] == 37
        assert counts["lagged"]["confirmations"] == 1 and termination["last_jacobian_lagged"] is False


@scipy_needed
@pytest.mark.parametrize("method", ["trf", "slsqp"])
def test_refresh_every_one_is_no_lag(named, tmp_path, method):
    """``refresh_every: 1`` refreshes every Jacobian: the search is the one without ``solver.lagged``; only the spec
    as run, ``settings`` and the lag's own keys record the option."""
    MtfSession.made.clear()
    named(_mtf_spec(method=method), tmp_path / "plain", session_factory=MtfSession)
    named(_mtf_spec({"sources": ["mtf"], "refresh_every": 1}, method=method), tmp_path / "lag",
          session_factory=MtfSession)
    plain_lines, plain = _normalized(tmp_path / "plain")
    lag_lines, lag = _normalized(tmp_path / "lag")
    assert plain_lines == lag_lines and not any("lagged" in line for line in lag_lines)
    counts = lag["counts"].pop("lagged")
    assert counts["lagged_jacobians"] == counts["lagged_rows"] == counts["lagged_evaluations"] == 0
    assert counts["full_jacobians"] == counts["jacobians"] >= 1 and counts["confirmations"] == 0
    assert lag["termination"].pop("last_jacobian_lagged") is False
    assert lag["settings"].pop("lagged") == {"sources": ["mtf"], "refresh_every": 1}
    for doc in (plain, lag):
        doc["identity"].pop("spec_as_run_sha256")
    assert lag == plain
    assert "lagged" not in plain["counts"] and "last_jacobian_lagged" not in plain["termination"]
    assert "lagged" not in plain["settings"]


@pytest.mark.parametrize("lagged, path", [
    ("mtf", "solver.lagged"),
    ({"sources": ["mtf"], "refresh_every": 2, "every": 2}, "solver.lagged"),
    ({"sources": [], "refresh_every": 2}, "solver.lagged.sources"),
    ({"sources": "mtf", "refresh_every": 2}, "solver.lagged.sources"),
    ({"sources": ["power"], "refresh_every": 2}, "solver.lagged.sources"),
    ({"sources": ["mtf", "mtf"], "refresh_every": 2}, "solver.lagged.sources"),
    ({"sources": ["mtf"]}, "solver.lagged.refresh_every"),
    ({"sources": ["mtf"], "refresh_every": 0}, "solver.lagged.refresh_every"),
    ({"sources": ["mtf"], "refresh_every": True}, "solver.lagged.refresh_every"),
    ({"sources": ["mtf"], "refresh_every": 2.0}, "solver.lagged.refresh_every"),
    ({"sources": ["solids"], "refresh_every": 2}, "solver.lagged.sources"),  # nothing reads solids
    ({"sources": ["target", "mtf"], "refresh_every": 2}, "solver.lagged.sources"),  # trf: every row lagged
    ({"sources": ["target"], "refresh_every": 2, "method": "slsqp"}, "solver.lagged.sources"),  # an objective reads it
])
def test_lagged_specs_are_refused_before_any_evaluation(monkeypatch, tmp_path, lagged, path):
    monkeypatch.setattr(optimize, "_base_identity", lambda *_: {"project_hash": "h"})
    lagged = copy.deepcopy(lagged)
    method = lagged.pop("method", "trf") if isinstance(lagged, dict) else "trf"
    session = MtfSession()
    with pytest.raises(wc.WorkflowError) as refused:
        optimize.run(_mtf_spec(lagged, method=method), tmp_path / "out", session=session,
                     session_factory=MtfSession, adapter_options={"edit": _set})
    assert refused.value.code == "SPEC_INVALID" and refused.value.details["path"] == path
    assert session.log == [] and not (tmp_path / "out").exists()


def test_the_solver_api_refuses_lagged_settings_it_cannot_run():
    problem = optimize.load_spec(_mtf_spec(), edit=_set)["problem"]
    for sources, every in ((("mtf",), 0), ((), 2), (("power",), 2), (("mtf", "mtf"), 2), ("mtf", 2)):
        with pytest.raises(solvers.SettingsError):
            solvers.Lagged(sources, every)
    for method, sources in (("trf", ("target", "mtf")), ("trf", ("solids",)), ("slsqp", ("target",))):
        settings = solvers.Settings(method=method, lagged=solvers.Lagged(sources, 2))
        session = MtfSession()
        with pytest.raises(solvers.SettingsError, match="lagged"):
            solvers.solve(ea.Adapter(problem, session=session, edit=_set), settings)
        assert session.log == []
    assert solvers.Settings().as_dict() == solvers.Settings(lagged=None).as_dict()
    assert "lagged" not in solvers.Settings().as_dict()


def test_the_slsqp_objective_refusal_names_the_kind():
    with pytest.raises(wc.WorkflowError, match="objective reads target") as refused:
        optimize.load_spec(_mtf_spec({"sources": ["target"], "refresh_every": 3}, method="slsqp"), edit=_set)
    assert refused.value.details["method"] == "slsqp"
    loaded = optimize.load_spec(_mtf_spec({"sources": ["mtf"], "refresh_every": 3}, method="slsqp"), edit=_set)
    assert loaded["spec"]["solver"]["lagged"] == {"sources": ["mtf"], "refresh_every": 3}


def test_a_partial_evaluation_states_what_it_did_not_compute():
    targets = [{"target_id": "spot_OFF", "metric": "spot_rms_mm", "observation_id": "image", "source_id": "OFF",
                "parameters": []}]
    problem = _sources_problem(ea.Constraint("thick", {"solids": {"component": "AS", "quantity": "min_thickness_mm"}},
                                             minimum=3.0, scale=0.5),
                               ea.Constraint("kept", {"rays": {"target": "spot_OFF"}}, minimum=0.8, scale=0.01),
                               targets=targets)
    session = SourcesSession(solids=SOLIDS, arrivals=[_arrival("OFF", 96, 86)])
    adapter = ea.Adapter(problem, session=session, edit=lambda d, ops: d)
    full = adapter.evaluate({})
    assert full.valid and full.feasible is True and "lagged" not in full.as_dict() and full.lagged == []
    partial = adapter.evaluate({}, skip={"solids", "mtf"})  # mtf: no source reads it, so it is not listed
    assert session.outputs == [("plane_readings", "solid_check"), ("plane_readings",)]
    assert partial.valid and partial.lagged == ["solids"] and partial.as_dict()["lagged"] == ["solids"]
    thick, kept = partial.constraints
    assert thick == {"name": "thick", "source": problem.constraints[0].source, "value": None, "minimum": 3.0,
                     "maximum": None, "margin": None, "satisfied": None, "lagged": True}
    assert kept == full.constraints[1]  # the computed source is the full evaluation's, number for number
    assert partial.residuals == [None, full.residuals[1]]
    assert partial.feasible is None and partial.infeasible == []  # not established without every source
    assert partial.objective == full.objective == 0.0 and partial.residual_objective is None
    assert partial.dls_compatible is False
    json.dumps(partial.as_dict(), allow_nan=False)
    session.arrivals = [_arrival("OFF", 96, 60)]  # a computed constraint violated: infeasible all the same
    violated = adapter.evaluate({}, skip=("solids",))
    assert violated.feasible is False and violated.infeasible == ["CONSTRAINT_VIOLATED"]
    with pytest.raises(ValueError, match="power"):
        adapter.evaluate({}, skip=("power",))
    trimmed = ea.Adapter(problem, session=SourcesSession(), edit=lambda d, ops: d).evaluate({"z": 1}, skip=("solids",))
    assert not trimmed.valid and trimmed.lagged == ["solids"]  # an invalid partial result is still partial


def test_a_partial_record_never_serves_a_full_request():
    problem = optimize.load_spec(_mtf_spec(), edit=_set)["problem"]
    session = MtfSession()
    evaluator = solvers.Evaluator(ea.Adapter(problem, session=session, edit=_set), 10)
    probe = [0.5, 0.5]
    lagged = evaluator(probe, "jacobian", ("mtf",))
    assert lagged.lagged == ["mtf"] and evaluator.records[0].lagged == ("mtf",)
    assert evaluator(probe, "jacobian", ("mtf",)) is lagged and evaluator.cache_hits == 1
    full = evaluator(probe, "step")  # a step on a lagged probe is evaluated again, in full
    assert full.lagged == [] and len(evaluator.records) == 2 and evaluator.records[1].role == "step"
    assert evaluator.cache[tuple(probe)].result is full and evaluator(probe, "jacobian", ("mtf",)) is full
    assert [entry["imaging"] for entry in session.log] == [False, True] and evaluator.cache_hits == 2


def test_best_and_closest_take_full_evaluations_only():
    def record(index, objective, feasible, lagged=()):
        result = SimpleNamespace(valid=True, feasible=feasible, objective=objective, residuals=[objective, 0.0],
                                 constraints=[{"margin": 1.0}])
        return solvers.EvaluationRecord(index, {}, "jacobian", result, 0.0, lagged=lagged)

    records = [record(0, 5.0, True), record(1, 0.1, None, ("mtf",)), record(2, 3.0, False)]
    assert solvers.best(records).index == 0 and solvers.closest(records).index == 2
    assert solvers.best(records[1:2]) is None and solvers.closest(records[1:2]) is None


@scipy_needed
@pytest.mark.parametrize("method", ["trf", "slsqp"])
def test_lagged_rows_with_workers_equal_serial(named, monkeypatch, tmp_path, method):
    """Workers evaluate the lagged probes with the same skip set; the refreshes and the rows are decided here."""
    _enough_cpus(monkeypatch, 3)
    pools = _pool_processes(monkeypatch)
    spec = _mtf_spec({"sources": ["mtf"], "refresh_every": 2}, method=method, max_evaluations=60)
    runs = {workers: named(spec, tmp_path / f"w{workers}", session_factory=MtfSession, workers=workers)
            for workers in (1, 3)}
    assert _normalized(tmp_path / "w1") == _normalized(tmp_path / "w3")
    assert runs[3]["counts"]["lagged"]["lagged_evaluations"] > 0 and runs[3]["counts"]["pool"]["fallbacks"] == 0
    assert (tmp_path / "w1" / "spec.json").read_bytes() == (tmp_path / "w3" / "spec.json").read_bytes()
    _no_process_left(pools)


# --------------------------------------------------------------------------------------------- set_optical_model_value

MODELS = {"optical_models": [{"model_id": "L", "model": {"surfaces": [
    {"radius_mm": "31.3825470238", "conic": -1.5, "aspheric_coefficients": ["0.00000206374318835"], "traced": "T"}]}}]}


def test_set_optical_model_value_replaces_one_member_and_keeps_strings_strings():
    op = engine_op({"op": "set_optical_model_value", "model_id": "L", "path": "/surfaces/0/radius_mm", "value": 32.0},
                   MODELS, 0)
    assert op["op"] == "update_optical_model" and op["model_id"] == "L"
    surface = op["changes"]["model"]["surfaces"][0]
    assert surface["radius_mm"] == "32.0" and surface["conic"] == -1.5 and surface["traced"] == "T"
    assert MODELS["optical_models"][0]["model"]["surfaces"][0]["radius_mm"] == "31.3825470238"  # not modified
    conic = engine_op({"op": "set_optical_model_value", "model_id": "L", "path": "/surfaces/0/conic", "value": -2},
                      MODELS, 0)["changes"]["model"]["surfaces"][0]["conic"]
    assert conic == -2.0 and isinstance(conic, float)
    assert model_value(MODELS, "L", "/surfaces/0/aspheric_coefficients/0") == pytest.approx(2.06374318835e-6)


@pytest.mark.parametrize("op, code", [
    ({"model_id": "M", "path": "/surfaces/0/radius_mm", "value": 1.0}, "NOT_FOUND"),
    ({"model_id": "L", "path": "/surfaces/3/radius_mm", "value": 1.0}, "NOT_FOUND"),
    ({"model_id": "L", "path": "/surfaces/0/traced", "value": 1.0}, "BAD_ARGUMENT"),
])
def test_set_optical_model_value_refusals(op, code):
    with pytest.raises(EditError) as caught:
        engine_op({"op": "set_optical_model_value", **op}, MODELS, 2)
    assert caught.value.code == "PROJECT_OP_INVALID" and caught.value.details["op_code"] == code
    assert caught.value.details["op_index"] == 2


@pytest.mark.parametrize("op, code", [
    ({"model_id": "L", "path": "surfaces/0", "value": 1.0}, "BAD_ARGUMENT"),
    ({"model_id": "L", "path": "/surfaces/0/radius_mm"}, "BAD_ARGUMENT"),
    ({"model_id": "L", "path": "/surfaces/0/radius_mm", "value": "1"}, "BAD_ARGUMENT"),
    ({"model_id": "L", "path": "/surfaces/0/radius_mm", "value": {"value": 1, "unit": "deg"}}, "UNIT_INCOMPATIBLE"),
    ({"model_id": "L", "path": "/surfaces/0/conic", "value": {"value": 1, "unit": "mm"}}, "UNIT_INCOMPATIBLE"),
    ({"model_id": "L", "path": "/surfaces/0/radius_mm", "value": 1.0, "extra": 1}, "BAD_ARGUMENT"),
])
def test_set_optical_model_value_arguments_are_checked(op, code):
    with pytest.raises(EditError) as caught:
        _normalize_model_value({"op": "set_optical_model_value", **op}, 0)
    assert caught.value.details["op_code"] == code


def test_set_optical_model_value_converts_a_stated_unit():
    op = _normalize_model_value({"op": "set_optical_model_value", "model_id": "L", "path": "/surfaces/0/radius_mm",
                                 "value": {"value": 3.2, "unit": "m"}}, 0)
    assert op["value"] == pytest.approx(3200.0)


# --------------------------------------------------------------------------------------------- Engine

def _case(name):
    return json.loads((ROOT / "cases" / name / "project.json").read_text(encoding="utf-8"))


EXPANDER = ROOT / "cases" / "interop-optimization" / "studies"


def _reference_separation():
    """The independent ABCD optimum of the case script (numpy only, no Engine)."""
    spec = importlib.util.spec_from_file_location("optimize_expander",
                                                  ROOT / "cases" / "interop-optimization" / "optimize_expander.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from scipy.optimize import minimize_scalar

    return minimize_scalar(module.reference_divergence, bounds=module.BOUNDS_MM, method="bounded",
                           options={"xatol": 1e-10}).x


@engine
@pytest.mark.parametrize("method", ["trf", "slsqp"])
def test_engine_expander_reproduces_the_abcd_optimum(tmp_path, method):
    from tests.workflow_fixtures import invoke

    out = tmp_path / method
    code, stdout, stderr = invoke(optimize.main, [str(EXPANDER / "optimize-expander.json"), "--out", str(out),
                                                  "--method", method])
    assert code == 0 and stdout["status"] == "CONVERGED", stderr
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    assert result["best"]["candidate"]["separation"] == pytest.approx(_reference_separation(), abs=1e-5)
    assert result["identity"]["start_reproduces_base"] is True
    assert result["verification"]["reproduction"]["status"] == "REPRODUCED"
    assert result["verification"]["reproduction"]["max_abs_difference"] == 0.0
    best = json.loads((out / "best-project.json").read_text(encoding="utf-8"))
    l2 = next(c for c in best["components"] if c["instance_id"] == "L2")
    assert l2["nominal_pose"]["position_mm"][0] == pytest.approx(100.0 + result["best"]["candidate"]["separation"])


@engine
@pytest.mark.parametrize("change, path", [
    (lambda s: s["variables"][0].update(nominal=200, ops=[{**s["variables"][0]["ops"][0], "instance_id": "L9"}]),
     "variables[0].ops"),
    (lambda s: s.update(imaging={"launch_gird": 24}), "imaging"),
    (lambda s: s.update(imaging={"launch_grid": 24, "frequencies_cyc_per_mm": ["x"]}), "imaging"),
    (lambda s: s.update(verify={"imaging": {"launch_grid": 0}}), "verify.imaging"),
    (lambda s: s["constraints"].append({"name": "t", "minimum": 1.0, "source": {
        "solids": {"component": "L1", "member": "G9", "quantity": "min_thickness_mm"}}}),
     "constraints[1].source.solids.member"),
])
def test_engine_a_spec_that_cannot_work_is_refused_before_anything_is_written(tmp_path, change, path):
    spec = json.loads((EXPANDER / "optimize-expander.json").read_text("utf-8"))
    spec["constraints"].append({"name": "mtf", "minimum": 0.1, "source": {
        "mtf": {"observation": "output", "frequency_cyc_per_mm": 10}}})
    if path.startswith("constraints"):
        spec["constraints"].pop()
    change(spec)
    with pytest.raises(wc.WorkflowError) as caught:
        optimize.run(spec, tmp_path / "out", spec_dir=EXPANDER)
    assert caught.value.code == "SPEC_INVALID" and caught.value.details["path"] == path
    assert not (tmp_path / "out").exists()


@engine
def test_engine_the_cases_own_member_and_imaging_references_are_accepted():
    studies = ROOT / "cases" / "aspheric-lens" / "studies"
    spec = json.loads((studies / "optimize-aspheric.json").read_text("utf-8"))
    spec["constraints"] += [
        {"name": "l4", "source": {"solids": {"component": "AS", "member": "L4", "quantity": "min_thickness_mm"}},
         "minimum": 1.0},
        {"name": "mtf", "source": {"mtf": {"observation": "image_plane", "frequency_cyc_per_mm": 20,
                                             "wavelength_nm": 587.5618}}, "minimum": 0.1}]
    spec["imaging"] = {"polychromatic": True, "spectral_weights": [1.0]}  # one weight per line the constraint names
    assert optimize.load_spec(spec, spec_dir=studies)["problem"].uses("solids")


@engine
def test_engine_geometry_findings_are_reported_once_and_change_nothing_else(tmp_path, monkeypatch):
    from os_optics_kit.dfx import clearance
    from tests import lens_export_fixtures as fx
    from tests.test_dfx_clearance import wall_profile

    calls = []
    check = clearance.check
    monkeypatch.setattr(clearance, "check", lambda *a, **k: calls.append(1) or check(*a, **k))
    spec = {
        "project": fx.project([fx.source(), fx.component("L1", "L1", 0.0)], [fx.biconvex()],
                              [fx.observation("image", 80.0)]),
        "variables": [{"name": "r", "unit": "mm", "bounds": [40, 60], "ops": [
            {"op": "set_optical_model_value", "model_id": "L1", "path": "/surfaces/0/radius_mm", "value": "$value"}]}],
        "objectives": [{"name": "efl", "goal": 52, "source": {
            "paraxial": {"components": ["L1"], "wavelength_nm": 587.5618, "quantity": "efl_mm"}}}]}
    runs = {}
    for name, extra in (("plain", {}), ("strict", {"geometry": {"profile": wall_profile("100", "1000")}})):
        result = optimize.run({**spec, **extra}, tmp_path / name)
        assert len(calls) == 1 and result["counts"]["evaluations"] > 1  # the promoted candidate, not each evaluation
        calls.clear()
        runs[name] = result, [{k: v for k, v in line.items() if k != "seconds"} for line in _history(tmp_path / name)]
    (plain, history), (strict, strict_history) = runs["plain"], runs["strict"]
    assert plain["status"] == "CONVERGED" and plain["best"]["geometry"]["status"] == "OK"
    assert history == strict_history
    for key in ("status", "feasible_count", "infeasible_reasons"):
        assert plain[key] == strict[key]
    assert {k: v for k, v in plain["best"].items() if k != "geometry"} == {
        k: v for k, v in strict["best"].items() if k != "geometry"}
    limited = strict["best"]["geometry"]
    assert plain["best"]["geometry"]["profile"] is None and limited["status"] == "LIMIT_NOT_MET"
    wall = next(f for f in limited["findings"] if f["check"] == "GLASS_WALL")
    assert wall["limits"][0]["limit"]["value"] == "100" and wall["minimum_mm"] < 100 and wall["surface_ids"]
    # the saved spec replays with its profile inlined
    replay = json.loads((tmp_path / "strict" / "spec.json").read_text("utf-8"))
    assert optimize.load_spec(replay)["geometry_profile"].profile_id == limited["profile"]["profile_id"]
    assert "geometry" not in json.loads((tmp_path / "plain" / "spec.json").read_text("utf-8"))


@engine
@pytest.mark.parametrize("block, path", [
    ({"profile": 3}, "geometry.profile"), ({"process": 3}, "geometry.process"), ({"limits": 3}, "geometry")])
def test_engine_an_invalid_geometry_block_is_refused(block, path):
    spec = json.loads((EXPANDER / "optimize-expander.json").read_text("utf-8"))
    with pytest.raises(wc.WorkflowError) as caught:
        optimize.load_spec({**spec, "geometry": block}, spec_dir=EXPANDER)
    assert caught.value.code == "SPEC_INVALID" and caught.value.details["path"] == path


@engine
def test_engine_expander_infeasible_divergence_is_no_feasible(tmp_path):
    from tests.workflow_fixtures import invoke

    out = tmp_path / "strict"
    code, stdout, _ = invoke(optimize.main, [str(EXPANDER / "optimize-expander-infeasible.json"), "--out", str(out)])
    assert code == 1 and stdout["status"] == "NO_FEASIBLE" and stdout["best"] is None
    assert not (out / "best-project.json").exists()
    lines = _history(out)
    assert lines and all(line["valid"] and line["feasible"] is False for line in lines)
    assert all(line["constraints"]["collimated"]["margin"] < 0 for line in lines)
    assert stdout["closest"]["candidate"]["separation"] == pytest.approx(_reference_separation(), abs=1e-3)


@engine
def test_engine_set_optical_model_value_edits_and_reads_the_nominal():
    from os_optics_kit.edit_project import apply_edits
    from os_optics_kit.sensitivity_analysis import base_nominal

    project = _case("aspheric-lens")
    ops = [{"op": "set_optical_model_value", "model_id": "AS-L1", "path": "/surfaces/0/radius_mm", "value": "$value"}]
    assert base_nominal(project, {"name": "r", "unit": None, "ops": ops}) == pytest.approx(31.3825470238)
    assert base_nominal(project, {"name": "r", "unit": "um", "ops": ops}) == pytest.approx(31382.5470238)
    edited = apply_edits(project, [{**ops[0], "value": 31.5},
                                   {**ops[0], "path": "/surfaces/1/radius_mm", "value": 48.0}])
    assert edited["record"]["normalized_ops"][0]["op"] == "set_optical_model_value"
    surfaces = next(m for m in edited["project"]["optical_models"] if m["model_id"] == "AS-L1")["model"]["surfaces"]
    assert float(surfaces[0]["radius_mm"]) == 31.5 and float(surfaces[1]["radius_mm"]) == 48.0
    assert edited["record"]["result"]["project_hash"] != edited["record"]["base"]["project_hash"]


@engine
def test_engine_paraxial_and_solids_sources_on_the_aspheric_lens():
    problem = ea.Problem(project=_case("aspheric-lens"), variables=[], constraints=[
        ea.Constraint("efl", {"paraxial": {"components": ["AS"], "wavelength_nm": 587.5618, "quantity": "efl_mm"}},
                      minimum=49.75, maximum=50.25, scale=0.25),
        ea.Constraint("thickness", {"solids": {"component": "AS", "quantity": "min_thickness_mm"}}, minimum=3.0)])
    r = ea.Adapter(problem).evaluate({})
    assert r.valid and r.feasible is True
    efl, thickness = r.constraints
    assert efl["value"] == pytest.approx(49.996743, abs=1e-5)
    assert thickness["value"] == pytest.approx(3.277361, abs=1e-5) and thickness["binding"]["member_id"] == "L4"


@engine
def test_engine_session_paraxial_reading_equals_the_function_and_compiles_nothing():
    """os-optics-kit#141 on the aspheric-lens optimize spec: the start and two solver-step probes (a changed radius, a
    moved image plane) read through ``EvaluationSession.paraxial_analysis`` give the results of the function path
    (values, margins, residuals, identity), and each paraxial reading compiles no element and leaves the session's
    Engine products as they were."""
    from os_optics.local import EvaluationSession

    if not hasattr(EvaluationSession, "paraxial_analysis"):
        pytest.skip("this Engine's EvaluationSession has no paraxial_analysis (os-optics#206)")

    class Counted(EvaluationSession):
        def __init__(self):
            super().__init__()
            self.kit_paraxial_counts = []

        def paraxial_analysis(self, project, request):
            before = self.statistics()
            reply = super().paraxial_analysis(project, request)
            after = self.statistics()
            self.kit_paraxial_counts.append({
                **{k: after[k] - before[k] for k in ("compiled_elements", "reused_elements", "prepared", "evaluations")},
                "kept": all(after[k] == before[k] for k in ("executions", "invalidations", "retained"))})
            return reply

    class WithoutMethod:
        """An Engine session as before os-optics#206: ``evaluate`` only."""

        def __init__(self):
            self.inner = EvaluationSession()

        def evaluate(self, document, outputs=(), targets=None):
            return self.inner.evaluate(document, outputs=outputs, targets=targets)

    loaded = optimize.load_spec(ROOT / "cases" / "aspheric-lens" / "studies" / "optimize-aspheric.json")
    problem, step = loaded["problem"], loaded["spec"]["solver"]["diff_step"]
    counted = Counted()
    through, fallback = ea.Adapter(problem, session=counted), ea.Adapter(problem, session=WithoutMethod())
    scales = dict(zip(through.nominal(), through.scales()))
    start = through.nominal()
    candidates = [start, *({**start, name: start[name] + step * scales[name]} for name in ("R1_L1", "image_x"))]
    for x in candidates:
        result = through.evaluate(x)
        assert result.valid and result.as_dict() == fallback.evaluate(x).as_dict()
        assert result.constraints[0]["name"] == "efl" and result.constraints[0]["value"] == pytest.approx(50.0, abs=0.25)
    assert counted.kit_paraxial_counts == [{"compiled_elements": 0, "reused_elements": 1, "prepared": 1,
                                            "evaluations": 0, "kept": True}] * len(candidates)


@engine
def test_engine_vignetted_field_loses_pupil_rays():
    """aspheric-lens at 25 deg: 89 of 96 pupil rays reach the image plane at 587.56 nm (the RMS is over those)."""
    problem = ea.Problem(project=_case("aspheric-lens"), variables=[],
                         objectives=[ea.Objective("spot", {"target": "spot_rms_f25deg_587.562nm"}, scale=0.01)])
    r = ea.Adapter(problem).evaluate({})
    assert r.valid and r.feasible is False and r.infeasible == ["RAYS_LOST"]
    assert r.ray_loss[0]["pupil_rays_launched"] == 96 and r.ray_loss[0]["pupil_rays_arrived"] == 89


@engine
def test_engine_start_that_loses_rays_says_what_to_do(tmp_path):
    """Every candidate near such a start is infeasible, whatever its value: a search would spend its budget on nothing."""
    from tests.workflow_fixtures import invoke

    spec = {"project": _case("aspheric-lens"), "solver": {"max_evaluations": 1},
            "variables": json.loads((ROOT / "cases" / "aspheric-lens" / "studies" / "optimize-aspheric.json")
                                    .read_text(encoding="utf-8"))["variables"][:1],
            "objectives": [{"name": "spot", "source": {"target": "spot_rms_f25deg_587.562nm"}, "scale": 0.01}]}
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    code, stdout, _ = invoke(optimize.main, [str(path), "--out", str(tmp_path / "out")])
    assert code == 1 and stdout["best"] is None
    start = stdout["start"]
    assert (start["feasible"], start["infeasible"]) == (False, ["RAYS_LOST"])
    assert "spot_rms_f25deg_587.562nm 7 of 96" in start["next"] and '"ray_loss": "report"' in start["next"]


@engine
def test_engine_narrowed_mtf_request_gives_the_full_requests_numbers():
    """aspheric-lens at 587.56 nm, on axis and at 25 deg: the request the adapter narrows to the 25 deg field and line
    gives that line exactly the curves the whole request gives it."""
    from os_optics.local import EvaluationSession

    from os_optics_kit import imaging_results

    project = _case("aspheric-lens")
    project["targets"] = []
    project["components"] = [c for c in project["components"] if c["instance_id"] in ("AS", "SRC0_1", "SRC2_1")]
    session = EvaluationSession()
    ev = session.evaluate(project, outputs=("plane_readings",))
    spec = {"observation": "image_plane", "frequency_cyc_per_mm": 20, "source_id": "SRC2_1", "wavelength_nm": 587.56}
    problem = ea.Problem(project=project, variables=[], constraints=[ea.Constraint("mtf", {"mtf": spec}, minimum=0.0)],
                         imaging={"launch_grid": 16, "convergence": False, "include_psf_map": False})
    narrowed = ea.Adapter(problem, session=session)._imaging_request(ev, "image_plane")
    assert narrowed["fields"] == ["SRC2_1"] and narrowed["wavelengths_nm"] == [587.5618]
    whole = {k: v for k, v in narrowed.items() if k not in ("fields", "wavelengths_nm")}
    small = imaging_results.load(ev.results().imaging("image_plane", narrowed))
    full = imaging_results.load(ev.results().imaging("image_plane", whole))
    assert [line["line_id"] for line in imaging_results.lines(small)] == ["SRC2_1#0"]
    assert len(imaging_results.lines(full)) == 2
    assert imaging_results.curves(small, line_ids=["SRC2_1#0"]) == imaging_results.curves(full, line_ids=["SRC2_1#0"])
    for name in ("geometric_spot_rms_radius", "strehl_ratio"):
        assert imaging_results.scalar(small, "SRC2_1#0", name) == imaging_results.scalar(full, "SRC2_1#0", name)


@engine
@pytest.mark.parametrize("method", ["trf", "slsqp"])
def test_engine_expander_workers_equal_serial(tmp_path, method):
    from tests.workflow_fixtures import invoke

    for workers in ("1", "2"):
        code, stdout, stderr = invoke(optimize.main, [str(EXPANDER / "optimize-expander.json"), "--out",
                                                      str(tmp_path / workers), "--method", method, "--workers", workers])
        assert code == 0 and stdout["status"] == "CONVERGED", stderr
    assert _normalized(tmp_path / "1") == _normalized(tmp_path / "2")
    assert (tmp_path / "1" / "best-project.json").read_bytes() == (tmp_path / "2" / "best-project.json").read_bytes()


@engine
def test_engine_aspheric_workers_equal_serial_to_a_budget_stop_inside_a_jacobian(tmp_path, monkeypatch):
    """Five variables: the start and 7 of the first Jacobian's 10 probes, then BUDGET_EXHAUSTED, for 1 and 3 workers;
    every reading, hash and index the same."""
    from tests.workflow_fixtures import invoke

    _enough_cpus(monkeypatch, 3)
    spec = ROOT / "cases" / "aspheric-lens" / "studies" / "optimize-aspheric.json"
    for workers in ("1", "3"):
        code, stdout, stderr = invoke(optimize.main, [str(spec), "--out", str(tmp_path / workers),
                                                      "--max-evaluations", "8", "--workers", workers])
        assert code == 2 and stdout["termination"] == "BUDGET_EXHAUSTED", stderr
    lines, result = _normalized(tmp_path / "3")
    assert (lines, result) == _normalized(tmp_path / "1")
    assert [line["role"] for line in lines] == ["start", *["jacobian"] * 7]
    assert result["verification"]["reproduction"]["status"] == "REPRODUCED"


@engine
@pytest.mark.skipif(os.name != "posix" or os.environ.get("OS_OPTICS_KIT_SLOW_TESTS") != "1",
                    reason="opt-in (OS_OPTICS_KIT_SLOW_TESTS=1), POSIX: a real SIGINT to the command's process group")
def test_engine_cli_sigint_with_workers_exits_130_and_leaves_no_process(tmp_path):
    import signal
    import subprocess
    import time

    out = tmp_path / "out"
    command = [sys.executable, "-m", "os_optics_kit", "optimize",
               str(ROOT / "cases" / "aspheric-lens" / "studies" / "optimize-aspheric.json"), "--out", str(out),
               "--workers", "2", "--max-evaluations", "40"]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline and process.poll() is None:  # the start is written: the Jacobian runs next
        if (out / "history.jsonl").is_file() and (out / "history.jsonl").read_text(encoding="utf-8").strip():
            break
        time.sleep(0.1)
    time.sleep(1.0)
    os.killpg(process.pid, signal.SIGINT)  # Ctrl-C in a terminal: the whole process group
    stdout, stderr = process.communicate(timeout=120)
    assert process.returncode == 130, stderr
    assert json.loads(stdout)["status"] == "INTERRUPTED"
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "INTERRUPTED" and result["counts"]["evaluations"] == len(_history(out))
    time.sleep(0.5)
    with pytest.raises(ProcessLookupError):
        os.killpg(process.pid, 0)  # no worker of the group is left


slow = pytest.mark.skipif(os.environ.get("OS_OPTICS_KIT_SLOW_TESTS") != "1",
                          reason="opt-in (OS_OPTICS_KIT_SLOW_TESTS=1): a long Engine optimization")


@engine
def test_engine_partial_evaluation_keeps_the_computed_numbers():
    """Leaving out the optical-solid check (a lagged ``solids`` row) changes none of the numbers that are computed:
    the same spot values, EFL and ray shares, and the same input and result hashes."""
    loaded = optimize.load_spec(ROOT / "cases" / "aspheric-lens" / "studies" / "optimize-aspheric.json")
    adapter = ea.Adapter(loaded["problem"])
    full, partial = adapter.evaluate(adapter.nominal()), adapter.evaluate(adapter.nominal(), skip=("solids",))
    assert full.valid and partial.valid and partial.lagged == ["solids"] and full.lagged == []
    assert full.feasible is True and partial.feasible is None
    assert partial.objectives == full.objectives and partial.objective == full.objective
    for before, after in zip(full.constraints, partial.constraints):
        if "solids" in before["source"]:
            assert after["lagged"] is True and after["value"] is None and after["margin"] is None
        else:
            assert after == before
    assert [r for r, kind in zip(partial.residuals, loaded["problem"].source_kinds()) if kind != "solids"] == \
        [r for r, kind in zip(full.residuals, loaded["problem"].source_kinds()) if kind != "solids"]
    for key in ("engine_input_hash", "result_hash"):
        assert partial.identity[key] == full.identity[key]


@engine
@slow
def test_engine_aspheric_lagged_solids_best_is_verified(tmp_path):
    """The aspheric lens with its solid check lagged (23 evaluations: the second Jacobian is lagged): the best Project
    is a full evaluation and holds every constraint when evaluated again in full."""
    spec = json.loads((ROOT / "cases" / "aspheric-lens" / "studies" / "optimize-aspheric.json").read_text("utf-8"))
    spec["solver"]["lagged"] = {"sources": ["solids"], "refresh_every": 3}
    result = optimize.run(spec, tmp_path / "out", spec_dir=ROOT / "cases" / "aspheric-lens" / "studies",
                          max_evaluations=23)
    lines = _history(tmp_path / "out")
    assert result["status"] != "NO_FEASIBLE" and result["counts"]["lagged"]["lagged_evaluations"] == 10
    probes = [line["index"] for line in lines if line["role"] == "jacobian"]
    assert [line["index"] for line in lines if "lagged" in line] == probes[10:20]  # the second Jacobian's probes
    assert all(line["role"] == "jacobian" and line["lagged"] == ["solids"] for line in lines if "lagged" in line)
    assert "lagged" not in lines[result["best"]["index"]]
    reproduction = result["verification"]["reproduction"]
    assert reproduction["status"] == "REPRODUCED" and reproduction["feasible"] is True
    assert all(c["satisfied"] is True for c in result["best"]["constraints"])


@engine
@slow
def test_engine_achromatic_mtf_rows_lag_between_full_jacobians(tmp_path):
    """A real MTF floor (achromatic-imaging with its case imaging request: an EXACT curve) lagged with
    ``refresh_every`` 2: the first Jacobian computes the MTF, the second skips it, the third computes it again."""
    case = ROOT / "cases" / "achromatic-imaging"
    request = json.loads((case / "imaging-request.json").read_text(encoding="utf-8"))
    request.pop("frequencies_cyc_per_mm")
    spec = {"description": "the image plane under an MTF floor at 20/mm", "project": "project.json",
            "variables": [{"name": "image_x", "unit": "mm", "bounds": [76.38, 76.58], "scale": 0.02,
                           "ops": [{"op": "set_observation_pose", "observation_id": "image",
                                    "position_mm": ["$value", 0.0, 0.0]}]}],
            "objectives": [{"name": "spot_d", "source": {"target": "pupil_spot_d"}, "scale": 0.001}],
            "constraints": [{"name": "mtf20_d", "minimum": 0.5, "scale": 0.1, "source": {"mtf": {
                "observation": "image", "frequency_cyc_per_mm": 20, "wavelength_nm": 587.56}}}],
            "imaging": request,
            "solver": {"method": "trf", "max_evaluations": 10, "lagged": {"sources": ["mtf"], "refresh_every": 2}}}
    result = optimize.run(spec, tmp_path / "out", spec_dir=case)
    lines = _history(tmp_path / "out")
    probes = [(line["index"], "lagged" in line) for line in lines if line["role"] == "jacobian"]
    assert probes[:2] == [(1, False), (2, False)]  # the first Jacobian is full
    lagged = [index for index, flag in probes if flag]
    assert lagged and all(lines[i]["constraints"]["mtf20_d"]["value"] is None for i in lagged)
    assert any(not flag and index > lagged[-1] for index, flag in probes)  # refreshed after the lagged Jacobian
    assert all(line["constraints"]["mtf20_d"]["value"] is not None for line in lines if line["role"] != "jacobian")
    assert result["best"] is not None and "lagged" not in lines[result["best"]["index"]]
    assert result["verification"]["reproduction"]["status"] == "REPRODUCED"


def test_commit_best_runs_then_commits_and_never_raises(monkeypatch, tmp_path):
    from os_optics_kit import cases, tree

    out = tmp_path / "opt"
    out.mkdir()
    (out / "best-project.json").write_text("{}", encoding="utf-8")
    (out / "result.json").write_text("{}", encoding="utf-8")
    assert optimize.commit_best({"best": None}, out) == {"skipped": "NO_FEASIBLE"}
    calls = []

    def fake_run(project, run_dir, env):
        calls.append(("run", Path(project).name, Path(run_dir).name))
        Path(run_dir).mkdir()
        return 0, {"status": "COMPLETED"}, ""

    def fake_commit(project, **kwargs):
        calls.append(("commit", Path(project).name, kwargs["branch"], kwargs["message"],
                      Path(kwargs["run"]).name, [(r, Path(f).name) for r, f in kwargs["artifacts"]]))
        return {"status": "COMPLETED", "node_id": "ab" * 32, "branch": kwargs["branch"], "created": True,
                "ref_updated": True, "seq": 3, "workspace": "ws"}

    monkeypatch.setattr(cases, "run_project", fake_run)
    monkeypatch.setattr(tree, "commit", fake_commit)
    done = optimize.commit_best({"best": {}, "status": "CONVERGED"}, out, branch="opt")
    assert done == {"node_id": "ab" * 32, "branch": "opt", "created": True, "ref_updated": True, "seq": 3,
                    "workspace": "ws"}
    assert calls == [("run", "best-project.json", "best-run"),
                     ("commit", "best-project.json", "opt", "optimize: best candidate (CONVERGED)", "best-run",
                      [("optimize-result", "result.json"), ("study.result", "result.json")])]
    # a stale best-run/ is replaced, a refused run or commit is reported, not raised
    monkeypatch.setattr(cases, "run_project", lambda project, run_dir, env: (65, {"problems": ["bad"]}, "x"))
    refused = optimize.commit_best({"best": {}}, out)
    assert refused["error"]["code"] == "ENGINE_RUN_FAILED" and refused["error"]["problems"] == ["bad"]
    assert not (out / "best-run").exists()

    def refuse_commit(project, **kwargs):
        raise optimize.wc.WorkflowError("REF_CHANGED", "moved")

    monkeypatch.setattr(cases, "run_project", fake_run)
    monkeypatch.setattr(tree, "commit", refuse_commit)
    assert optimize.commit_best({"best": {}}, out)["error"]["code"] == "REF_CHANGED"


def test_commit_options_need_commit_best(tmp_path, capsys):
    assert optimize.main([str(tmp_path / "spec.json"), "--out", str(tmp_path / "o"), "--branch", "x"]) == 4
    assert "ARGUMENTS_INVALID" in capsys.readouterr().err


def test_commit_best_refuses_a_bad_branch_before_the_search(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(optimize, "run", lambda *a, **k: pytest.fail("the search ran"))
    assert optimize.main([str(tmp_path / "spec.json"), "--out", str(tmp_path / "o"), "--commit-best",
                          "--branch", "Bad..Name"]) == 4
    assert "BRANCH" in capsys.readouterr().err


@scipy_needed
def test_overwrite_removes_a_stale_best_run(fake, tmp_path):
    out = tmp_path / "opt"
    (out / "best-run").mkdir(parents=True)
    (out / "best-run" / "manifest.json").write_text("{}", encoding="utf-8")
    fake(_spec(), out, overwrite=True)
    assert not (out / "best-run").exists()


def test_an_unexpected_error_says_where_it_was_raised(tmp_path, monkeypatch, capsys):
    """kit#197 item 8: a bug (an exception with no code of its own, like the ZeroDivisionError of a December report)
    names where it was raised, so that a transcript that shows only the JSON error can be located: the innermost
    frame, then the innermost of this Kit when that is another package's (here the test's stand-in), each relative to
    its import root (no folder of the user's). A refusal (WorkflowError) and an Engine refusal stay as they were."""
    def summary(_result, _out):
        return {"ratio": 1.0 / 0.0}

    monkeypatch.setattr(optimize, "run", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(optimize, "summary", summary)
    assert optimize.main([str(tmp_path / "spec.json"), "--out", str(tmp_path / "out")]) == 4
    streams = capsys.readouterr()
    error = json.loads(streams.err)["error"]
    assert (streams.out, error["code"], error["message"]) == ("", "ZeroDivisionError", "float division by zero")
    innermost, kit = error["where"]
    assert innermost.endswith(f"test_optimize.py:{summary.__code__.co_firstlineno + 1} in summary")
    assert innermost.count(":") == 1 and not innermost.startswith("/")  # no drive, no absolute path
    assert kit.startswith("os_optics_kit/optimize.py:") and kit.endswith(" in workflow")
    from os_optics_kit.result_summary import error_document

    assert error_document(wc.WorkflowError("SPEC_INVALID", "no")).get("where") is None
    assert "where" not in error_document(ValueError("never raised"))  # no traceback, nothing to name
    assert wc._problems(SimpleNamespace(problems=[SimpleNamespace(as_dict=lambda: {"code": "X"})])) == [{"code": "X"}]
