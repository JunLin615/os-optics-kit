"""Independent comparisons, editable designs and bounded observation search."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import threading

import pytest

from os_optics_kit import observation
from os_optics_kit.observation.search import candidate_request, compare, search


def row(name, values, *, status="ok", **extras):
    return {"id": name, "report": {"checks": {"pupil": {"status": status, "result": [{"w": v} for v in values]}}},
            **extras}


def weakest():
    return {"path": "checks.pupil.result.*.w", "unit": "W", "count": 5, "reduce": "min", "goal": "max"}


def test_remeasure_saved_five_views_without_evaluation(monkeypatch):
    monkeypatch.setattr(observation, "evaluate", lambda *a, **kw: pytest.fail("unexpected trace"), raising=False)
    rows = [row(str(k), [30 - (k - 7)**2 / 2] + [20 - (k - 5)**2 / 2] * 4) for k in range(11)]
    center = {"path": "checks.pupil.result.0.w", "unit": "W", "goal": "max"}
    assert compare(rows, {"center": center})["best"] == "7"
    result = search({"rows": rows, "metrics": {"worst": weakest()}})
    assert result["best"] == "5"
    assert all(r["condition_match"] == "unverified" for r in result["rows"])
    assert "values" not in rows[0]


def test_partial_report_does_not_lose_available_check_or_reward_missing_views():
    rows = [row("base", [1] * 5, role="baseline"), row("ok", [2] * 5),
            row("none", [3, 3, 3, 3, None]), row("missing", [4] * 4),
            row("budget", [5] * 5, status="budget"), row("old", [6] * 5), row("error", [7] * 5, state="error")]
    rows[1]["report"].update(execution="partial")
    rows[5]["report"]["identity"] = {"currentness": "historical"}
    metrics = {"worst": weakest(), "column": {"path": "missing", "unit": "1"}}
    result = compare(rows, metrics)
    assert result["ranking"] == ["ok", "base"]
    assert result["rows"][1]["delta_from_baseline"] == {"worst": 1}
    assert [r["comparison"] for r in result["rows"][2:]] == [
        "insufficient", "insufficient", "insufficient", "historical", "not_evaluated"]
    assert compare(rows, {"only": {"path": "checks.pupil.result.0.w", "unit": "W"}})["best"] is None


def test_limited_measurements_are_visible_and_partial_use_is_explicit():
    rows = [row("full", [1] * 5), row("limited", [2] * 5), row("unrelated", [3] * 5)]
    rows[1]["report"]["checks"]["pupil"]["applicability"] = "partial"
    rows[2]["report"]["checks"]["pupil"]["applicability"] = "out_of_scope"
    result = compare(rows, {"m": weakest()})
    assert result["ranking"] == ["full"]
    assert result["rows"][1]["values"]["m"] == 2
    assert result["rows"][1]["limited"] == {"m": ["partial"]}
    chosen = compare(rows, {"m": {**weakest(), "allow_partial": True}})
    assert chosen["ranking"] == ["limited", "full"]


def test_conditions_are_selectable_and_integer_seed_identity_is_exact():
    initial = {"frame": [1.0, 0], "seed": 2**62, "angle": 17}
    rows = [row("initial", [1] * 5, conditions=initial),
            row("view", [2] * 5, conditions={**initial, "angle": 19, "frame": [1, 0]}),
            row("seed", [3] * 5, conditions={**initial, "seed": initial["seed"] + 1}),
            row("absent", [4] * 5)]
    assert compare(rows, {"m": weakest()})["ranking"] == ["initial"]
    assert compare(rows, {"m": weakest()}, conditions=["frame", "seed"])["ranking"] == ["view", "initial"]
    assert compare(rows, {"m": weakest()}, conditions=False)["best"] == "absent"
    assert compare(rows, {"m": weakest()}, conditions=["unknown"])["best"] is None


@pytest.mark.parametrize("conditions", [None, False, ["plane"]])
def test_uncertain_snapshot_identity_is_not_an_accepted_measurement(conditions):
    photo = {"status": "ok", "result": {"power_W": 0.2}, "decision": {"state": "undecided"}}
    geometry = {"status": "ok", "result": {"center_mm": [1.0, 2.0, 3.0]}, "coverage": {"basis": "geometry"}}
    report = {"schema": "os-optics-kit.observation-report/1", "identity": {"currentness": "unverified"},
              "conditions": {"plane": "A"}, "checks": {"signal": photo, "pose": geometry}}
    rows = [{"id": "draft", "report": report}]
    light = {"path": "checks.signal.result.power_W", "unit": "W", "goal": "max", "min": 0, "allow_partial": True}
    result = compare(rows, {"light": light}, conditions=conditions)
    assert result["best"] is None and result["rows"][0]["within_limits"] is None
    assert result["rows"][0]["values"]["light"] == 0.2
    assert result["rows"][0]["limited"] == {"light": ["unverified"]}
    pose = {"path": "checks.pose.result.center_mm.0", "unit": "mm", "goal": "min"}
    assert compare(rows, {"pose": pose}, conditions=conditions)["best"] == "draft"
    gated = {**pose, "when": {"checks.signal.result.power_W": 0.2}}
    assert compare(rows, {"pose": gated}, conditions=conditions)["best"] is None


def test_plane_threshold_inside_sample_resolution_is_not_a_pass_or_fail():
    node = {"status": "ok", "result": {"power_W": 0.125, "power_sampling_resolution_W": 0.03125}}
    rows = [{"id": "spot", "report": {"checks": {"receiver": node}}}]
    metric = {"path": "checks.receiver.result.power_W", "unit": "W", "goal": "max"}
    assert compare(rows, {"light": metric})["best"] == "spot"
    for threshold in ({"min": 0.125}, {"max": 0.09375}, {"min": 0.1, "max": 1.0}):
        result = compare(rows, {"light": {**metric, **threshold}})
        assert result["best"] is None and result["rows"][0]["within_limits"] is None
        assert result["rows"][0]["limited"] == {"light": ["sampling_resolution"]}
    assert compare(rows, {"light": {**metric, "min": 0.05}})["rows"][0]["within_limits"] is True
    assert compare(rows, {"light": {**metric, "max": 0.05}})["rows"][0]["within_limits"] is False
    single = {**metric, "path": "checks.*.result.power_W", "reduce": "max", "max": 0.125}
    assert compare(rows, {"light": single})["rows"][0]["within_limits"] is None


def test_view_support_is_scoped_to_selected_positions_and_quantity():
    positions = [{"power_W": 0.4, "main_power_W": 0.2, "quality": {"main_decision_supported": True}},
                 {"power_W": 0.5, "main_power_W": 0.3, "quality": {"main_decision_supported": False}}]
    rows = [{"id": "example", "report": {"checks": {"eye": {"status": "ok", "result": {"views": positions}}}}}]
    metric = {"path": "checks.eye.result.views.*.main_power_W", "unit": "W", "reduce": "min", "goal": "max"}
    outcome = compare(rows, {"worst": metric})
    assert outcome["best"] is None and outcome["rows"][0]["limited"] == {"worst": ["partial"]}
    for key in ("0.main_power_W", "*.power_W"):
        supported = {**metric, "path": "checks.eye.result.views." + key}
        assert compare(rows, {"light": supported})["best"] == "example"


def test_unit_checks_goals_thresholds_priority_and_applicability_are_independent():
    def sample(name, quantity, n, enabled=True, unit="mm"):
        return {"id": name, "report": {"a.b": {"value": quantity, "unit": unit}, "n": n, "enabled": enabled}}
    rows = [sample("pass", 1, 1), sample("close", 1.1, 2), sample("dim", 1.2, 0), sample("wrong", 1.2, 4, unit="m"),
            sample("unknown", float("nan"), 3), sample("invalid", 1.2, 9, False)]
    metrics = {"n": {"path": "n", "unit": "1", "goal": "min", "min": 1, "priority": 2},
               "size": {"path": ["a.b"], "unit": "mm", "goal": 1.2, "when": {"enabled": True}}}
    outcome = compare(rows, metrics)
    assert outcome["ranking"] == ["close", "pass"]
    assert outcome["rows"][2]["violations"] == ["n"]
    assert "unit" in outcome["rows"][3]["unavailable"]["size"]
    json.dumps(outcome, allow_nan=False)


def test_invalid_metric_options_and_duplicate_ids():
    with pytest.raises(ValueError, match="reduction"):
        compare([], {"m": {"path": "a.*", "unit": "1"}})
    with pytest.raises(ValueError, match="unique"):
        compare([row("same", []), row("same", [])], {})
    with pytest.raises(ValueError, match="unknown"):
        compare([], {"m": {**weakest(), "minimum": 1}})


def plan():
    return {"request": {"array": {"a": [1.0, 2.0], "kind": "low"}, "checks": ["any"]},
            "variables": {"x": {"path": "array.a.0", "unit": "mm", "values": [2.0, 3.0]}},
            "metrics": {"loss": {"path": "checks.any.result.loss", "goal": "min", "unit": "mm"}}}


def measured(request, **kw):
    x, y = request["array"]["a"]
    cost = {"traces": 1, "samples": 8, "storage_bytes": 0}
    if any(request.get("budget", {}).get("max_" + k, v) < v for k, v in cost.items()):
        return {"execution": "budget", "cost": dict.fromkeys(cost, 0)}
    result = {"loss": (x - 2.5)**2, "size": x, "y": y}
    return {"execution": "completed", "cost": cost, "checks": {"any": {"status": "ok", "result": result}}}


@pytest.fixture
def calls(monkeypatch):
    requests = []

    def measure(request, **kw):
        requests.append(request)
        return measured(request, **kw)

    monkeypatch.setattr(observation, "ObservationCache", dict, raising=False)
    monkeypatch.setattr(observation, "evaluate", measure, raising=False)
    return requests


def test_grid_discrete_paired_replay_and_duplicate_reuse(calls):
    spec = plan()
    spec["variables"].update(kind={"path": "array.kind", "values": ["low", "high"]})
    original = deepcopy(spec)
    result = search(spec)
    assert spec == original
    assert result["planned"] == 5
    assert result["baseline"] == "baseline"
    assert [candidate_request(result["plan"], r) for r in result["rows"]] == calls
    paired = search({**spec, "method": "paired", "baseline": False})
    assert paired["planned"] == 2
    assert [(r["array"]["kind"], r["array"]["a"][0]) for r in calls[-2:]] == [("low", 2), ("high", 3)]
    spec["variables"]["x"]["values"] = [1.0, 1.0, 2.0]
    repeated = search(spec)
    assert repeated["cost"]["reused"] == 3
    assert repeated["cost"]["traces"] == 4


def test_one_shared_manufacturing_offset_and_finite_difference(calls):
    spec = plan()
    spec.update(method="sensitivity", variables={"z": {"paths": ["array.a.0", "array.a.1"],
                                                      "unit": "mm", "offsets": [-0.5, 0.5]}})
    rows = search(spec)["rows"]
    assert [r["array"]["a"] for r in calls] == [[1.0, 2.0], [0.5, 1.5], [1.5, 2.5]]
    assert rows[2]["slope_per_unit"] == {"loss": -2.5}
    assert rows[1]["parameters"]["z"]["offset"] == -0.5
    spec["variables"]["conflict"] = {"path": "array.a", "values": [[3, 4]]}
    with pytest.raises(ValueError, match="overlap"):
        search(spec)


def test_tolerance_reproducibility_bounds_no_clipping_no_implicit_pass(calls):
    spec = plan()
    spec.update(method="tolerance", draws=20, seed=17, variables={
        "z": {"paths": ["array.a.0", "array.a.1"], "unit": "mm", "tolerance": 1, "bounds": [0.5, 2.5]}})
    result = search(spec)
    stats = result["tolerance"]
    assert 0 < stats["outside_bounds"] < stats["draws"]
    assert stats["within_limits"] == stats["outside_limits"] == 0
    assert stats["undecided"] + stats["outside_bounds"] == 20
    assert len(calls) == stats["undecided"] + 1
    spec["metrics"]["loss"]["max"] = 2.25
    again = search(spec)
    assert [r["updates"] for r in result["rows"]] == [r["updates"] for r in again["rows"]]
    assert again["tolerance"]["undecided"] == 0


def test_limits_large_lazy_cartesian_product_and_cancellation(calls):
    spec = plan()
    spec["variables"]["x"] = {"path": "array.a.0", "bounds": [-20, 20], "count": 10**9}
    result = search({**spec, "budget": {"max_evaluations": 2}})
    assert result["planned"] == 10**9 + 1 and result["unlisted"] == 10**9 - 2
    assert len(calls) == result["cost"]["evaluations"] == 2
    assert result["execution"] == "budget"
    flag = threading.Event()
    flag.set()
    assert search(spec, cancel=flag)["execution"] == "cancelled"
    assert search({**spec, "budget": {"time_limit_s": 0}})["cost"]["evaluations"] == 0
    assert len(calls) == 2


@pytest.mark.parametrize("limit", [{"max_traces": 1}, {"max_samples": 9}])
def test_common_budget_still_returns_available_candidate(calls, limit):
    result = search({**plan(), "budget": limit})
    assert [r["state"] for r in result["rows"]] == ["completed", "budget", "budget"]
    assert result["cost"]["traces"] == 1 and result["cost"]["samples"] == 8
    assert result["best"] == "baseline"


def test_one_ephemeral_evidence_cache_per_serial_search(monkeypatch):
    def caller(request, cache_dir, cancel):
        hit = cache_dir is not None and cache_dir.get("loaded")
        if cache_dir is not None:
            cache_dir["loaded"] = True
        if not hit:
            return measured(request)
        return {"source": "cache", "execution": "completed", "cost": {"traces": 0, "samples": 0, "storage_bytes": 0}}

    monkeypatch.setattr(observation, "evaluate", caller, raising=False)
    monkeypatch.setattr(observation, "ObservationCache", dict, raising=False)
    spec = {"request": {"array": {"a": [1, 2]}, "checks": [{"threshold": 0}]},
            "variables": {"window": {"path": "checks.0.threshold", "values": [1, 2]}},
            "budget": {"max_traces": 1}}
    result = search(spec)
    assert result["execution"] == "completed"
    assert result["cost"]["evidence_hits"] == 2 and result["cost"]["traces"] == 1
    assert search({**spec, "memory_cache": False})["execution"] == "partial"


def test_exception_stays_with_one_candidate(monkeypatch):
    def selective(request, **kw):
        if request["array"]["a"][0] == 2:
            raise ValueError("bad physical input")
        return measured(request)

    monkeypatch.setattr(observation, "evaluate", selective, raising=False)
    result = search({**plan(), "memory_cache": False})
    assert result["execution"] == "partial"
    assert result["rows"][1]["state"] == "error" and result["best"] == "s0002"
    assert result["cost"]["unknown_cost"] == 1


def test_resume_rerank_and_tampered_receipt(calls, tmp_path):
    first = search({**plan(), "budget": {"max_evaluations": 2}}, directory=tmp_path)
    assert len(calls) == 2
    second = search(plan(), directory=tmp_path, resume=True)
    assert second["cost"]["reused"] == 2 and len(calls) == 3
    changed = plan()
    changed["metrics"]["loss"]["goal"] = "max"
    last = search(changed, directory=tmp_path, resume=True)
    assert last["best"] == "baseline" and last["cost"]["traces"] == 0
    sizes = sum(f.stat().st_size for f in tmp_path.rglob("*.json"))
    assert sizes == sum(case["cost"]["storage_bytes"] for case in (first, second, last))
    file = next((tmp_path / "samples").glob("*.json"))
    data = json.loads(file.read_text())
    data["report"]["execution"] = "partial"
    file.write_text(json.dumps(data))
    renewed = search(plan(), directory=tmp_path, resume=True)
    assert renewed["warnings"] and renewed["cost"]["evaluations"] == 1
    changed["request"]["plane"] = "another"
    assert search(changed, directory=tmp_path, resume=True)["cost"]["evaluations"] == 3
    with pytest.raises(ValueError, match="directory"):
        search(plan(), directory=tmp_path)


def test_resume_does_not_reuse_unverified_measurements(monkeypatch, tmp_path):
    def unverified(request, **kwargs):
        return {**measured(request), "identity": {"currentness": "unverified"}, "evidence": {"samples": 8}}

    monkeypatch.setattr(observation, "evaluate", unverified)
    first = search(plan(), directory=tmp_path)
    assert first["best"] is None and all(r["within_limits"] is None for r in first["rows"])
    monkeypatch.setattr(observation, "evaluate", measured)
    restored = search(plan(), directory=tmp_path, resume=True)
    assert restored["cost"]["reused"] == 0 and restored["best"] == "s0001"


def test_no_storage_does_not_block_inline_results(calls, tmp_path):
    result = search({**plan(), "budget": {"max_storage_bytes": 0}}, directory=tmp_path)
    assert not list(Path(tmp_path).iterdir())
    assert result["best"] and result["cost"]["storage_bytes"] == 0
    assert result["warnings"]


def test_cancel_after_completed_measurement_preserves_it_for_resume(monkeypatch, tmp_path):
    event = threading.Event()

    def stop_after_one(request, **kw):
        result = measured(request)
        event.set()
        return result

    spec = {**plan(), "memory_cache": False}
    monkeypatch.setattr(observation, "evaluate", stop_after_one, raising=False)
    stopped = search(spec, directory=tmp_path, cancel=event)
    assert stopped["execution"] == "cancelled"
    assert stopped["best"] == "baseline" and stopped["unlisted"] == 2
    monkeypatch.setattr(observation, "evaluate", measured)
    again = search(spec, directory=tmp_path, resume=True)
    assert again["execution"] == "completed"
    assert again["cost"]["reused"] == 1 and again["cost"]["traces"] == 2


def test_bounds_and_measurement_failures_are_separate(calls):
    spec = plan()
    spec["variables"]["x"].update(bounds=[0.9, 2.5])
    result = search(spec)
    assert result["rows"][-1]["state"] == "outside_bounds"
    assert result["rows"][-1]["comparison"] == "not_evaluated"
    assert len(calls) == 2
    assert result["best"] == "s0001"


def test_local_optimization_uses_existing_solver_and_unit_constraint(calls):
    pytest.importorskip("scipy.optimize")
    spec = plan()
    spec.update(method="local", variables={"x": {"path": "array.a.0", "bounds": [0, 5], "unit": "mm"}})
    result = search(spec)
    assert result["solver"]["reason"] == "CONVERGED"
    assert result["solver"]["last_point"]["x"] == pytest.approx(2.5, abs=1e-4)
    spec["metrics"]["ceiling"] = {"path": "checks.any.result.size", "unit": "mm", "max": 2}
    limited = search(spec)
    assert limited["solver"]["last_point"]["x"] == pytest.approx(2, abs=1e-4)
    assert all(r["values"]["ceiling"] <= 2 for r in limited["rows"] if r["id"] in limited["ranking"])
    assert limited["cost"]["evaluations"] == len(limited["rows"])
