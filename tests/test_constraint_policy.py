"""Explicit routing of optimizer terms and DFX measurements."""
from __future__ import annotations

import copy
import json

import pytest

from os_optics_kit import optimize, workflow_common as wc
from os_optics_kit.study import evaluation_adapter as ea
from os_optics_kit.study.probe_pool import problem_digest
from tests import lens_export_fixtures as fx
from os_optics_kit.constraint_policy import Policy, load_policy
from tests.workflow_fixtures import requires_engine


def _basis(*routes, layer="final", origin="user", source="L1"):
    return {"origin": origin, "source": source, "layer": layer, "routes": list(routes or ("brief",))}


def _policy(use="diagnostic", *, threshold="2.5", route="brief"):
    overlay = {"schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "OVERLAY",
               "profile_id": "test", "profile_version": "1", "status": "USER_DEFINED",
               "limits": [{"limit_id": "FAB.CT.MIN.PGM", "rule_id": "FAB.CT.MIN", "policy": "HARD",
                           "value": threshold, "unit": "mm", "scope": {"process": "PRECISION_GLASS_MOLDING"},
                           "basis": "USER_DEFINED", "source_refs": ["test"]}],
               "sources": [{"source_id": "test", "title": "Synthetic only", "evidence_type": "USER_DECLARATION"}]}
    return {"route": route, "dfx": {"process": "PRECISION_GLASS_MOLDING", "overlays": [overlay],
                                    "rules": {"FAB.CT.MIN": {**_basis(), "use": use}}}}


def _project():
    return fx.project([fx.source(), fx.component("L1", "L1", 0), fx.component("L2", "L2", 15)],
                      [fx.biconvex(), fx.plano_convex_annulus()], [fx.observation("out", 80)])


def test_freeze_profile_and_replay_without_paths(tmp_path):
    raw = _policy("acceptance")
    path = tmp_path / "overlay.json"
    path.write_text(json.dumps(raw["dfx"]["overlays"][0]), encoding="utf-8")
    raw["dfx"]["overlays"] = [path.name]
    with pytest.raises(wc.WorkflowError):
        load_policy(raw)
    loaded = load_policy(raw, spec_dir=tmp_path)
    path.write_text("{}", encoding="utf-8")
    replay = load_policy(loaded.as_dict())
    assert replay.basis() == loaded.basis()
    assert replay.acceptance_enabled
    assert replay.profile.by_id("limits")["FAB.CT.MIN.PGM"]["value"] == "2.5"


@pytest.mark.parametrize("change", [{"use": "bad"}, {"origin": "guess"}, {"layer": "diagnostic"},
                                    {"routes": []}, {"source": " "}, {"weight": 1}, {"scale": True}])
def test_no_implicit_promotions(change):
    raw = _policy("hard")
    raw["dfx"]["rules"]["FAB.CT.MIN"].update(change)
    with pytest.raises(wc.WorkflowError, match="policy"):
        load_policy(raw)


def test_no_cross_route_or_stage_read(monkeypatch):
    def unexpected(*args):
        pytest.fail("inactive evidence reached the checker")

    monkeypatch.setattr(Policy, "_measure", unexpected)
    assert not load_policy(_policy("hard", route="other")).evaluate_candidate({})["checks"]
    assert not load_policy(_policy("acceptance")).evaluate_candidate({})["checks"]
    assert load_policy(_policy("hard")).evaluate_unit({})["outcome"] is None


@requires_engine
def test_unit_acceptance_uses_the_selected_parts_and_actual_profile():
    raw = _policy("acceptance", threshold="4.5")
    document = _project()
    before = copy.deepcopy(document)
    check = load_policy(raw).evaluate_unit(document)
    assert check["outcome"] == "FAIL"
    fact = check["checks"]["FAB.CT.MIN"]
    assert fact["margin"] == pytest.approx(-0.5)
    assert [r["metric"]["value"] for r in fact["rows"]] == ["5", "4"]
    assert fact["rows"][1]["limit"]["source_refs"] == ["test"]
    raw["dfx"]["lenses"] = ["L1"]
    assert load_policy(raw).evaluate_unit(document)["outcome"] == "PASS"
    raw["dfx"]["lenses"] = ["absent"]
    assert load_policy(raw).evaluate_unit(document)["outcome"] == "UNKNOWN"
    assert document == before


@requires_engine
def test_diagnostic_refusal_never_invalidates_acceptance(monkeypatch):
    raw = _policy("acceptance", threshold="2.1")
    raw["dfx"]["rules"]["DFA.OVERLAP"] = _basis(layer="diagnostic", origin="internal", source="scan")
    measure = Policy._measure

    def selective(self, project, ids):
        if "DFA.OVERLAP" in ids:
            raise ValueError("cannot read this assembly")
        return measure(self, project, ids)

    monkeypatch.setattr(Policy, "_measure", selective)
    check = load_policy(raw).evaluate_unit(_project())
    assert check["outcome"] == "PASS"
    assert check["checks"]["DFA.OVERLAP"]["outcome"] == "UNKNOWN"


def _spec():
    project = fx.project([fx.source(), fx.component("L1", "L1", 0)], [fx.biconvex()], [fx.observation("out", 80)])
    return {"project": project, "variables": [
        {"name": "ct", "unit": "mm", "bounds": [4.0, 7.0],
         "ops": [{"op": "set_optical_model_value", "model_id": "L1",
                  "path": "/surfaces/1/vertex_z_mm", "value": "$value"}]}],
        "objectives": [{"name": "thickness", "source": {"solids": {"quantity": "centre_thickness_mm"}},
                        "goal": 4.25}],
        "solver": {"method": "slsqp", "max_evaluations": 16}}


def _history(out):
    return [json.loads(line) for line in (out / "history.jsonl").read_text(encoding="utf-8").splitlines()]


@requires_engine
def test_diagnostics_preserve_search_order_feasibility_and_verification(tmp_path):
    spec = _spec()
    before = optimize.run(spec, tmp_path / "base")
    spec["policy"] = _policy(threshold="6")
    checked = optimize.run(spec, tmp_path / "checked")
    assert before["best"]["candidate"]["ct"] == pytest.approx(4.25)
    assert checked["best"]["candidate"] == before["best"]["candidate"]
    assert checked["feasible_count"] == before["feasible_count"]
    assert checked["verification"]["reproduction"]["status"] == "REPRODUCED"
    original, observed = _history(tmp_path / "base"), _history(tmp_path / "checked")
    assert len(observed) == len(original) > 1
    for left, right in zip(original, observed):
        evidence = right.pop("policy")
        assert evidence["checks"]["FAB.CT.MIN"]["outcome"] == "FAIL"
        assert not evidence["excluded_by"]
        left.pop("seconds")
        right.pop("seconds")
        assert left == right
    assert problem_digest(optimize.load_spec(spec)["problem"]) == problem_digest(
        optimize.load_spec(tmp_path / "checked" / "spec.json")["problem"])


@requires_engine
@pytest.mark.parametrize(("use", "expected_ct"), [("hard", 5.5), ("soft", 4.875)])
def test_explicit_engineering_terms_change_the_real_optimum(tmp_path, use, expected_ct):
    spec = {**_spec(), "policy": _policy(use, threshold="5.5")}
    result = optimize.run(spec, tmp_path / use)
    best = result["best"]
    assert best["candidate"]["ct"] == pytest.approx(expected_ct, abs=1e-5)
    assert result["verification"]["reproduction"]["status"] == "REPRODUCED"
    assert result["policy"]["selection"]["index"] == best["index"]
    first = _history(tmp_path / use)[0]
    assert first["policy"]["excluded_by"] == (["dfx:FAB.CT.MIN"] if use == "hard" else [])
    assert first["feasible"] == (use == "soft")
    assert result["policy"]["rules"]["FAB.CT.MIN"]["source"] == "L1"


@requires_engine
def test_unselected_cost_yield_and_missing_metric_cannot_change_the_pure_route(tmp_path):
    spec = _spec()
    before = optimize.run(spec, tmp_path / "original")
    spec["objectives"].append({**spec["objectives"][0], "name": "surcharge", "goal": 7, "weight": 1000})
    spec["constraints"] = [{"name": "yield", "source": spec["objectives"][0]["source"], "minimum": 6},
                           {"name": "unavailable", "source": {"target": "absent"}, "minimum": 1}]
    spec["policy"] = {"route": "brief", "terms": {
        "thickness": _basis("brief", "manufacturing"),
        "surcharge": _basis("manufacturing", origin="external", source="L9"),
        "yield": _basis("manufacturing", layer="proxy", origin="internal", source="L10"),
        "unavailable": _basis(layer="diagnostic", origin="internal", source="L11")}}
    pure = optimize.run(spec, tmp_path / "pure")
    assert pure["best"]["candidate"] == before["best"]["candidate"]
    assert pure["policy"]["selection"]["objectives"] == ["thickness"]
    assert pure["policy"]["selection"]["constraints"] == []
    assert pure["policy"]["terms"]["unavailable"]["active"] is False
    spec["policy"]["route"] = "manufacturing"
    engineering = optimize.run(spec, tmp_path / "engineering")
    assert engineering["best"]["candidate"]["ct"] > 6
    assert engineering["start"]["policy"]["excluded_by"] == ["yield"]


@requires_engine
def test_missing_limit_is_neither_a_pass_nor_a_failure():
    spec = _spec()
    for use in ("hard", "soft", "diagnostic"):
        policy = _policy(use)
        policy["dfx"]["process"] = "CONVENTIONAL_POLISHING"
        loaded = optimize.load_spec({**spec, "policy": policy})
        reading = ea.Adapter(loaded["problem"]).evaluate({"ct": 5.0})
        assert reading.policy["checks"]["FAB.CT.MIN"]["outcome"] == "UNKNOWN"
        if use == "hard":
            assert not reading.valid and reading.reason["code"] == "QUANTITY_UNAVAILABLE"
            assert reading.policy["excluded_by"] == ["QUANTITY_UNAVAILABLE", "dfx:FAB.CT.MIN"]
        else:
            assert reading.valid and reading.feasible
            assert reading.objective == pytest.approx(0.75**2)


@requires_engine
def test_workflow_cli_keeps_diagnostics_separate_and_exposes_selection(tmp_path, monkeypatch):
    from os_optics_kit import design_workflow as dw
    from tests.test_workflow_diagnostics import expander_workflow_main
    from tests.workflow_fixtures import invoke

    monkeypatch.setattr(dw, "_plot_power", lambda *_: (None, None))
    monkeypatch.setattr(dw, "_plot_sweep", lambda *_: ([], None))
    policy = tmp_path / "policy.json"
    raw = _policy()
    for mode in ("diagnostic", "hard"):
        raw["dfx"]["rules"]["FAB.CT.MIN"]["use"] = mode
        policy.write_text(json.dumps(raw), encoding="utf-8")
        out = tmp_path / mode
        code, summary, err = invoke(expander_workflow_main,
                                    ["--out", str(out), "--policy", str(policy), "--study", "gap_error_mm=0,5"])
        assert code == 0, err
        assert summary["route"] == "brief"
        study = wc.read_json(out / "workflow.json")["studies"][0]
        route = study["policy"]
        assert [row["engine_outcome"] for row in route["samples"]] == ["PASS", "FAIL"]
        assert [row["value"] for row in route["samples"]] == [0, 5]
        if mode == "diagnostic":
            assert "selection" not in route
        else:
            # The ideal lenses have no body. Their thickness cannot satisfy a hard gate.
            assert route["selection"]["selected"] is None
            assert route["samples"][0]["excluded_by"] == ["dfx:FAB.CT.MIN"]


@requires_engine
def test_record_policy_only_on_explicit_request(tmp_path):
    from os_optics_kit.team import api, store
    from tests.workflow_fixtures import invoke

    api.init(text="A small singlet.", workspace=tmp_path)
    api.route_open("brief", intent="Refine its centre thickness.", workspace=tmp_path)
    team = store.TeamStore(tmp_path)
    old = team.events()
    spec = tmp_path / "input.json"
    spec.write_text(json.dumps({**_spec(), "policy": _policy("soft")}), encoding="utf-8")
    result = optimize.run(spec, tmp_path / "first")
    assert team.events() == old
    code, summary, err = invoke(optimize.main, [str(spec), "--out", str(tmp_path / "second"),
                                                "--record-route", "--workspace", str(tmp_path)])
    assert code == 0, err
    assert summary["route_note"]["route"] == "brief"
    route = api.fold(team.events())["routes"]["brief"]
    assert route["status"] == "active"
    note = json.loads(route["history"][-1]["text"])
    assert note["policy_sha256"] == result["policy"]["digest"]
    assert note["sources"]["rules"]["FAB.CT.MIN"] == "L1"
    assert note["selection"]["index"] == result["best"]["index"]


@requires_engine
def test_optimize_cannot_overwrite_a_profile_input(tmp_path):
    raw = _policy()
    path = tmp_path / "history.jsonl"
    before = json.dumps(raw["dfx"]["overlays"][0])
    path.write_text(before, encoding="utf-8")
    raw["dfx"]["overlays"] = [path.name]
    with pytest.raises(wc.WorkflowError) as refused:
        optimize.run({**_spec(), "policy": raw}, tmp_path, spec_dir=tmp_path, overwrite=True)
    assert refused.value.code == "OUTPUT_IS_INPUT"
    assert path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize(("profile_use", "expected"), [("ADVISORY", "FAIL"), ("MANUAL", "UNKNOWN")])
def test_external_advisory_and_manual_review_keep_the_original_outcome(monkeypatch, profile_use, expected):
    from os_optics_kit.dfx import evaluate
    from tests.dfx_fixtures_core import element

    raw = _policy("acceptance")
    limit = raw["dfx"]["overlays"][0]["limits"][0]
    limit.update(policy=profile_use, value="2500", unit="um")

    def measured(self, project, ids):
        selection = evaluate.Selection(rules=ids, process="PRECISION_GLASS_MOLDING")
        reading = element("P1", "2", metric="centre_thickness_mm")
        return evaluate.evaluate([reading], self.profile, selection)

    monkeypatch.setattr(Policy, "_measure", measured)
    result = load_policy(raw).evaluate_unit({})
    check = result["checks"]["FAB.CT.MIN"]
    assert result["outcome"] == expected
    assert check["rows"][0]["outcome"] == ("MANUAL_REVIEW" if profile_use == "MANUAL" else "ADVISORY")
    assert check["unit"] == "mm"
    if profile_use == "ADVISORY":
        assert check["margin"] == pytest.approx(-0.5)
    else:
        assert check["margin"] is None


def test_workflow_target_scope_preserves_out_of_model_facts():
    from os_optics_kit import design_workflow as dw

    terms = {"image": _basis("brief", "engineering"), "edge": _basis("engineering", origin="internal")}
    sample = {"status": "COMPLETED", "outcome": "OUT_OF_MODEL", "sample_id": "s1",
              "targets": [{"id": "image", "assessment": "MET", "status": "PASS", "value": 0.3},
                          {"id": "edge", "assessment": "INDETERMINATE", "status": "OUT_OF_MODEL_SCOPE"}]}
    projected = []
    for route in ("brief", "engineering"):
        policy = load_policy({"route": route, "terms": terms})
        row = dw._policy_sample(policy, {}, sample)
        assert row["engine_outcome"] == "OUT_OF_MODEL"
        assert row["targets"]["edge"]["status"] == "OUT_OF_MODEL_SCOPE"
        projected.append(dw._policy_study([row]))
    assert projected[0]["selection"]["selected"] == "s1"
    assert projected[1]["selection"]["selected"] is None
    assert projected[1]["samples"][0]["excluded_by"] == ["target:edge"]


def test_missing_source_mapping_is_refused_instead_of_leaking_a_term():
    policy = load_policy({"route": "brief", "terms": {"cost": _basis()}})
    with pytest.raises(wc.WorkflowError, match="every declared"):
        policy.optimize_terms([{"name": "cost"}], [{"name": "yield"}])
