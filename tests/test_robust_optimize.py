"""Fixed development samples, direct candidate selection and the nominal compatibility boundary."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from os_optics_kit import optimize
from os_optics_kit import workflow_common as wc
from os_optics_kit.study import evaluation_adapter as ea
from os_optics_kit.study import solvers

CASE = Path(__file__).resolve().parents[1] / "cases" / "interop-optimization"
engine = pytest.mark.skipif(importlib.util.find_spec("os_optics") is None, reason="edits require os_optics")


def _spec(metric="mean_loss", count=3):
    spec = wc.read_json(CASE / "studies" / "optimize-expander.json")
    spec["project"] = wc.read_json(CASE / "project.json")
    # A manufacturing error on the same set_* field as the variable must follow the candidate nominal.
    axis = {"name": "axial", "unit": "mm", "ops": copy.deepcopy(spec["variables"][0]["ops"]),
            "distribution": {"kind": "uniform", "low": 0.5, "high": 1.5}}
    spec["robust"] = {"metric": metric, "weight": 2.0, "shortlist": 1, "audit": 1,
                      "tolerance": {"cohort": "development", "parameters": [axis], "seed": 7, "samples": count}}
    spec["objectives"][0].update(scale=1.0)
    spec["constraints"] = []
    spec["solver"]["max_evaluations"] = 40
    return spec


class Linear:
    """A measured scalar equal to the axial error. The exact optimum with common offsets is analytic."""

    def read(self, x, direct):
        return x

    def evaluate(self, document, **kwargs):
        x = next(c for c in document["components"] if c["instance_id"] == "L2")["nominal_pose"]["position_mm"][0]
        direct = bool(document.get("compute_budget"))
        value = self.read(x - 300.0, direct)
        t = SimpleNamespace(target_id="collimated", value=value, unit="mm", metric="m", assessment=None,
                            value_basis=None, status=SimpleNamespace(value="PASS"), issue_codes=(), message="")
        identity = {"project_hash": wc.canonical_digest(document), "engine_input_hash": str(x),
                    "result_hash": str(value), "engine_version": "test", "engine_build_id": "a"}
        return SimpleNamespace(result=SimpleNamespace(targets=[t], evaluation=None), identity=identity)


def _history(path):
    return [json.loads(line) for line in (path / "history.jsonl").read_text(encoding="utf-8").splitlines()]


def test_robust_disabled_is_the_nominal_spec():
    spec = _spec()
    spec["variables"][0]["nominal"] = 200
    spec["robust"]["enabled"] = False
    off = optimize.load_spec(spec, edit=lambda document, ops: document)
    del spec["robust"]
    nominal = optimize.load_spec(spec, edit=lambda document, ops: document)
    assert off == nominal
    assert off["problem"].residual_names == ["objective:divergence"]


@pytest.mark.parametrize("update,path", [
    ({"metric": "best_loss"}, "robust.metric"), ({"weight": 0}, "robust.weight"),
    ({"shortlist": 0}, "robust.shortlist"), ({"audit": True}, "robust.audit"),
    ({"holdout": {}}, "robust"), ({"tolerance": {"cohort": "holdout"}}, "robust.tolerance.cohort"),
    ({"tolerance": {"cohort": "development", "holdout_seed": 2}}, "robust.tolerance"),
])
def test_invalid_robust_input_is_refused_before_sampling(update, path):
    spec = _spec()
    spec["variables"][0]["nominal"] = 200
    spec["robust"].update(update)
    with pytest.raises(wc.WorkflowError) as error:
        optimize.load_spec(spec, edit=lambda document, ops: document)
    assert error.value.code == "SPEC_INVALID" and error.value.details["path"] == path


@pytest.mark.parametrize("verify,path", [
    ({"ops": [{"op": "set_target"}]}, "verify.ops"),
    ({"imaging": {"fields": ["another"]}}, "verify.imaging"),
])
def test_direct_comparison_cannot_change_the_domain(verify, path):
    spec = _spec()
    spec["variables"][0]["nominal"] = 200
    spec["verify"] = verify
    with pytest.raises(wc.WorkflowError) as error:
        optimize.load_spec(spec, edit=lambda document, _: document)
    assert error.value.details["path"] == path


@engine
@pytest.mark.parametrize("method", ["trf", "slsqp"])
def test_solver_uses_fixed_errors_on_each_candidate_and_replays_them(tmp_path, method):
    spec = _spec()
    out = tmp_path / "robust"
    result = optimize.run(spec, out, session_factory=Linear, method=method)
    checks = result["robust"]
    offsets = [r["offsets"]["axial"] for r in checks["sample_table"]]
    expected = 200.0 - 2 / 3 * sum(offsets) / len(offsets)
    assert result["best"]["candidate"]["separation"] == pytest.approx(expected, abs=1e-5)
    assert result["best"]["objective"] == pytest.approx(result["best"]["residual_objective"])
    assert result["verification"]["reproduction"]["status"] == "REPRODUCED"
    assert checks["locked_project_sha256"] == wc.canonical_digest(wc.read_json(out / "best-project.json"))
    assert checks["holdout"] == "NOT_EVALUATED"
    assert not (out / "holdout").exists()
    for entry in _history(out):
        assert entry["robust"]["sample_sha256"] == checks["sample_sha256"]
        assert entry["robust"]["samples"] == len(offsets)
        x = entry["candidate"]["separation"] - 200.0
        loss = sum((x + error) ** 2 for error in offsets) / len(offsets)
        assert entry["residuals"]["robust:mean_loss"] ** 2 == pytest.approx(2.0 * loss)
        assert entry["objective"] == pytest.approx(x * x + 2.0 * loss)
    saved = optimize.load_spec(out / "spec.json")
    assert saved["problem"].robust["sample_sha256"] == checks["sample_sha256"]


def _recheck():
    spec = _spec("failure_rate", 1)
    spec["robust"]["tolerance"]["parameters"][0]["distribution"].update(low=0, high=0)
    spec["verify"] = {"ops": [{"op": "set_compute_budget",
                               "compute_budget": {"max_interactions_per_path": 96, "max_paths": 8192,
                                                  "max_trace_steps": 200000, "pupil_ring_count": 16,
                                                  "pupil_points_per_ring": 12}}]}
    spec["objectives"][0]["goal"] = 0.28
    spec["constraints"] = [{"name": "floor", "source": {"target": "collimated"}, "minimum": 0.25}]
    spec["solver"]["max_evaluations"] = 3  # start, positive and negative finite-difference probes
    return spec


class Reversal(Linear):
    def read(self, x, direct):
        if x > 0:
            return 0.276 if direct else 0.246
        if x < 0:
            return 0.21 if direct else 0.28
        return 0.26


@engine
def test_false_prune_audit_recovers_a_rejected_probe_and_exposes_both_flips(tmp_path):
    result = optimize.run(_recheck(), tmp_path, session_factory=Reversal)
    review = result["robust"]
    assert review["decision"] == "AUDIT_RECOVERED"
    assert review["proxy_best_index"] == 2 and review["selected_index"] == 1
    parent, rejected, recovered = review["reviews"]
    assert not parent["feasibility_changed"]
    assert rejected["feasibility_changed"] and not rejected["direct"]["feasible"]
    assert recovered["feasibility_changed"] and recovered["direct"]["feasible"]
    assert recovered["proxy"]["constraints"]["floor"]["value"] == 0.246
    assert recovered["direct"]["constraints"]["floor"]["value"] == 0.276
    assert result["best"]["constraints"][0]["value"] == 0.276
    assert result["counts"]["verification_evaluations"] == 4
    # every reviewed candidate that may be promoted states its walls and air gaps, the selected one in best
    assert "geometry" not in rejected and result["best"]["geometry"] == recovered["geometry"]
    assert wc.read_json(tmp_path / "best-project.json")["compute_budget"]["pupil_ring_count"] == 16


@engine
def test_direct_infeasibility_falls_back_to_parent_or_refuses_everything(tmp_path):
    class NoParent(Reversal):
        def read(self, x, direct):
            return 0.21 if direct else super().read(x, direct)

    spec = _recheck()
    spec["robust"]["audit"] = 0
    parent = optimize.run(spec, tmp_path / "parent", session_factory=Reversal)
    assert parent["robust"]["decision"] == "PARENT_RETAINED"
    assert parent["best"]["index"] == 0
    rejected = optimize.run(spec, tmp_path / "failed", session_factory=NoParent)
    assert rejected["status"] == "NO_FEASIBLE" and rejected["feasible_count"] == 0
    assert rejected["best"] is None and not (tmp_path / "failed" / "best-project.json").exists()
    assert rejected["robust"]["proxy_feasible_count"] == 2


@engine
def test_unknown_development_samples_are_kept_and_cannot_improve_the_denominator(tmp_path):
    class Missing(Linear):
        def read(self, x, direct):
            if x > 0.5:
                raise ValueError("trace refused")
            return x

    result = optimize.run(_spec("failure_rate"), tmp_path, max_evaluations=1, session_factory=Missing)
    assert result["status"] == "NO_FEASIBLE"
    entry = _history(tmp_path)[0]
    assert entry["reason"] == "DEVELOPMENT_UNRESOLVED"
    assert entry["robust"]["unresolved"] == 3
    assert [r["sample_id"] for r in entry["robust"]["rows"]] == ["s0001", "s0002", "s0003"]
    assert all(r["reason"]["code"] == "ENGINE_ERROR" for r in entry["robust"]["rows"])


@engine
def test_robust_row_stays_fresh_with_lagged_constraint_and_real_session():
    spec = _spec("worst_loss", 2)
    spec["constraints"] = [{"name": "efl", "source": {"paraxial": {
        "components": ["L1", "L2"], "wavelength_nm": 532, "quantity": "efl_mm"}}, "minimum": -1e12}]
    spec["solver"]["lagged"] = {"sources": ["paraxial"], "refresh_every": 2}
    loaded = optimize.load_spec(spec)
    problem = loaded["problem"]
    assert solvers._lag_masks(problem, loaded["settings"]) == {"residuals": [False, False, True]}
    adapter = ea.Adapter(problem)
    value = adapter.evaluate([200.2], skip=("paraxial",))
    assert value.valid and value.feasible is None
    assert value.residuals[-1] is None
    assert value.residuals[1] ** 2 == pytest.approx(2 * max(r["loss"] for r in value.robust["rows"]))


@engine
def test_changed_units_cannot_be_ranked_even_with_an_identical_target_name(tmp_path):
    class WrongUnits(Reversal):
        def evaluate(self, document, **kwargs):
            reply = super().evaluate(document, **kwargs)
            if document.get("compute_budget"):
                reply.result.targets[0].unit = "um"
            return reply

    result = optimize.run(_recheck(), tmp_path, session_factory=WrongUnits)
    assert result["status"] == "NO_FEASIBLE"
    assert result["infeasible_reasons"] == {"DOMAIN_MISMATCH": 3}
    assert not (tmp_path / "best-project.json").exists()


@engine
def test_mismatched_fresh_session_does_not_publish_the_failed_candidate(tmp_path):
    class DifferentInput(Reversal):
        def evaluate(self, document, **kwargs):
            reply = super().evaluate(document, **kwargs)
            reply.identity["engine_input_hash"] += "-changed"
            return reply

    sessions = iter([Reversal(), Reversal(), Reversal(), Reversal(), DifferentInput(), Reversal()])
    result = optimize.run(_recheck(), tmp_path, session_factory=lambda: next(sessions))
    review = result["robust"]
    assert review["reviews"][2]["reproduction"]["status"] == "MISMATCH"
    assert review["reproductions"] == 2 and review["decision"] == "PARENT_RETAINED"
    assert result["best"]["index"] == 0
    assert wc.read_json(tmp_path / "best-project.json")["components"][2]["nominal_pose"]["position_mm"][0] == 300.0


@engine
def test_stale_manufacturing_nominal_cannot_erase_a_candidate_step():
    spec = _spec()
    spec["robust"]["tolerance"]["parameters"][0]["nominal"] = 200.0
    adapter = ea.Adapter(optimize.load_spec(spec)["problem"], session=Linear())
    assert adapter.evaluate([200.0]).valid
    moved = adapter.evaluate([201.0])
    assert not moved.valid and moved.reason["code"] == "DOMAIN_MISMATCH"


@engine
def test_physical_error_table_follows_local_frame_but_rejects_a_moved_external_reference():
    spec = _spec()
    manufacturing = spec["robust"]["tolerance"]
    op = {"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
          "translation_mm": [0, 0, "$value"]}
    manufacturing["parameters"] = [{"name": "axial", "unit": "mm", "ops": [op]}]
    manufacturing["physical_groups"] = [{"id": "batch", "kind": "shared", "channels": {"value": ["axial"]},
                                         "limit": 0.1, "distribution": {"kind": "uniform"}}]
    problem = optimize.load_spec(spec)["problem"]
    assert all(row["physical_sha256"] for row in problem.robust["table"])
    adapter = ea.Adapter(problem, session=Linear())
    for position in (200.0, 201.0):
        value = adapter.evaluate([position])
        assert value.valid and value.robust["sample_sha256"] == problem.robust["sample_sha256"]
    op.update(frame="design", translation_mm=["$value", 0, 0])
    external = ea.Adapter(optimize.load_spec(spec)["problem"], session=Linear())
    assert external.evaluate([200.0]).valid
    assert external.evaluate([201.0]).reason["code"] == "DOMAIN_MISMATCH"


def _compensated_spec():
    spec = _spec("optical_failure_rate", count=1)
    spec["robust"]["tolerance"]["compensation"] = {
        "compensators": [{"name": "focus", "unit": "mm", "nominal": 0, "bounds": [-1, 1],
                          "ops": [{"op": "transform", "selector": {"ids": ["L1"]},
                                   "frame": "design", "translation_mm": ["$value", 0, 0]}]}],
        "components": [{"target": "collimated", "use": "focus", "operator": "<", "threshold": 0.001}],
        "conditions": [{"name": "bench", "distance_mm": 100}], "focus_offsets_mm": [-0.1, 0, 0.1]}
    return spec


@engine
def test_locked_focus_uses_the_same_sample_and_command_for_reproduction(tmp_path):
    spec = _compensated_spec()
    result = optimize.run(spec, tmp_path, max_evaluations=1)
    row = result["best"]["robust"]["rows"][0]
    condition = row["conditions"][0]
    assert condition["sample_id"] == row["sample_id"] == "s0001"
    assert condition["optical"] == row["outcome"] == "PASS"
    assert condition["focus_mm"] in (-0.1, 0.0, 0.1) and row["focus_trials"] == 3
    assert result["verification"]["reproduction"]["status"] == "REPRODUCED"
    assert not (tmp_path / "samples").exists()


@engine
def test_locked_requirements_cannot_be_bypassed_by_metadata_or_a_missing_policy():
    spec = _compensated_spec()
    plan = spec["robust"]["tolerance"]["compensation"]
    plan["conditions"].append({"name": "far", "distance_mm": 500})
    with pytest.raises(wc.WorkflowError, match="different distances"):
        optimize.load_spec(spec)
    plan["conditions"].pop()
    spec["robust"]["metric"] = "joint_failure_rate"
    with pytest.raises(wc.WorkflowError, match="unit acceptance"):
        optimize.load_spec(spec)
    plan["assembly"] = {"project_hash": "another-project"}
    with pytest.raises(wc.WorkflowError, match="fixed Project"):
        optimize.load_spec(spec)


@engine
def test_nominal_illumination_and_sampling_budget_stay_fixed():
    spec = _spec()
    spec["variables"] = [{"name": "wavelength", "unit": "nm", "bounds": [510, 550], "nominal": 532,
                          "ops": [{"op": "set_source_model", "instance_id": "SRC",
                                   "changes": {"wavelength_nm": "$value"}}]}]
    with pytest.raises(wc.WorkflowError, match="nominal source"):
        optimize.load_spec(spec)
    spec["variables"] = [{"name": "move", "unit": "mm", "bounds": [-1, 1],
                          "ops": [{"op": "transform", "selector": {"ids": ["SRC"]}, "frame": "design",
                                   "translation_mm": ["$value", 0, 0]}]}]
    adapter = ea.Adapter(optimize.load_spec(spec)["problem"], session=Linear())
    assert adapter.evaluate([0.0]).valid
    assert adapter.evaluate([0.5]).reason["code"] == "DOMAIN_MISMATCH"
    spec["variables"] = [{"name": "grid", "bounds": [8, 24], "nominal": 16,
                          "ops": [{"op": "set_compute_budget", "compute_budget": {"pupil_ring_count": "$value"}}]}]
    with pytest.raises(wc.WorkflowError, match="compute budget"):
        optimize.load_spec(spec)


@engine
def test_joint_loss_inherits_unit_policy_and_refuses_a_conflicting_route():
    from tests import lens_export_fixtures as fx

    spec = _compensated_spec()
    spec["project"] = fx.project([fx.source(), fx.component("L1", "L1", 0)], [fx.biconvex()],
                                 [fx.observation("out", 80)])
    spec["project"]["targets"] = [{"metric": "beam_radius_mm", "observation_id": "out", "maximum": 2,
                                   "parameters": [], "target_id": "collimated", "unit": "mm"}]
    spec["variables"] = [{"name": "ct", "unit": "mm", "bounds": [4, 7], "ops": [
        {"op": "set_optical_model_value", "model_id": "L1", "path": "/surfaces/1/vertex_z_mm", "value": "$value"}]}]
    spec["objectives"] = [{"name": "thickness", "source": {"solids": {"quantity": "centre_thickness_mm"}},
                           "goal": 4.25}]
    spec["robust"]["metric"] = "joint_failure_rate"
    tolerance = spec["robust"]["tolerance"]
    tolerance["parameters"][0]["ops"] = [{"op": "transform", "frame": {"component": "L1"}, "selector": {"ids": ["L1"]},
                                          "translation_mm": [0, 0, "$value"]}]
    focus = tolerance["compensation"]
    focus["compensators"][0]["ops"] = [{"op": "transform", "frame": "design", "selector": {"ids": ["out"]},
                                        "translation_mm": [0, 0, "$value"]}]
    focus["components"][0]["threshold"] = 2
    overlay = {"schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "OVERLAY",
               "profile_id": "demo", "profile_version": "1", "status": "USER_DEFINED",
               "limits": [{"limit_id": "FAB.CT.MIN.PGM", "rule_id": "FAB.CT.MIN", "policy": "HARD",
                           "value": "6", "unit": "mm", "scope": {"process": "PRECISION_GLASS_MOLDING"},
                           "basis": "USER_DEFINED", "source_refs": ["demo"]}],
               "sources": [{"source_id": "demo", "title": "Synthetic only", "evidence_type": "USER_DECLARATION"}]}
    rule = {"origin": "user", "layer": "final", "source": "demo", "routes": ["test", "other"], "use": "acceptance"}
    spec["policy"] = {"route": "test", "dfx": {"process": "PRECISION_GLASS_MOLDING", "overlays": [overlay],
                                               "rules": {"FAB.CT.MIN": rule}}}
    loaded = optimize.load_spec(spec)
    adapter = ea.Adapter(loaded["problem"])
    result = adapter.evaluate([5.0])
    assert result.valid and result.feasible
    row = result.robust["rows"][0]
    assert row["conditions"][0]["optical"] == "PASS" and row["conditions"][0]["policy"] == "FAIL"
    assert row["outcome"] == "FAIL" and row["request_hash"] and all(row["focus_input_hashes"])
    assert result.robust["weighted_loss"] == 2.0
    assert optimize.load_spec(loaded["spec"])["problem"].robust["sample_sha256"] == result.robust["sample_sha256"]
    focus["constraint_policy"] = {**spec["policy"], "route": "other"}
    with pytest.raises(wc.WorkflowError, match="must agree"):
        optimize.load_spec(spec)


@engine
@pytest.mark.parametrize("damage", ["missing", "duplicate", "offset"])
def test_inconsistent_development_table_is_refused_before_search(monkeypatch, damage):
    from os_optics_kit.study import tolerance_inputs

    draw = tolerance_inputs.draw_samples

    def damaged(*args):
        rows = draw(*args)
        if damage == "duplicate":
            rows[1] = rows[0]
        elif damage == "offset":
            rows[1][1].clear()
        else:
            rows.pop()
        return rows

    monkeypatch.setattr(tolerance_inputs, "draw_samples", damaged)
    with pytest.raises(wc.WorkflowError, match="identities or offsets"):
        optimize.load_spec(_spec())


def test_diagnostic_component_is_reported_but_cannot_trigger_reproduction_fallback():
    components = [{"target": "spot", "use": "focus", "value": 0.5, "outcome": "PASS"},
                  {"target": "edge", "use": "diagnostic", "value": 0.2, "outcome": None}]
    condition = {"name": "near", "focus_mm": 0.1, "components": components}
    sample = {"sample_id": "s0001", "outcome": "PASS", "conditions": [condition]}
    result = ea.CandidateResult({}, True, [], [], robust={"rows": [sample]})
    before = optimize._readings(result)
    components[1]["value"] = None
    assert optimize._readings(result) == before
    assert result.as_dict()["robust"]["rows"][0]["conditions"][0]["components"][1]["value"] is None
    components[0]["value"] = 0.4
    assert optimize._readings(result) != before


@engine
def test_development_term_stays_fresh_when_all_nominal_rows_lag(tmp_path):
    spec = _spec()
    spec["solver"]["lagged"] = {"sources": ["target"], "refresh_every": 2}
    loaded = optimize.load_spec(spec)
    assert loaded["problem"].source_kinds() == ["target", "robust"]
    result = optimize.run(spec, tmp_path, session_factory=Linear)
    partial = [row for row in _history(tmp_path) if row.get("lagged")]
    assert partial and result["best"]
    for row in partial:
        assert row["residuals"]["objective:divergence"] is None
        assert row["residuals"]["robust:mean_loss"] >= 0
    assert result["best"]["index"] not in {row["index"] for row in partial}
    spec["robust"]["enabled"] = False
    with pytest.raises(wc.WorkflowError, match="every residual row"):
        optimize.load_spec(spec)
