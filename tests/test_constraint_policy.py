"""Explicit routing of optimizer terms and DFX measurements."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from os_optics_kit import workflow_common as wc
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
    path = Path(__file__).resolve().parents[1] / "cases" / "beam-expander" / "project.json"
    return wc.read_json(path)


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
    raw = _policy("acceptance")
    document = _project()
    before = copy.deepcopy(document)
    check = load_policy(raw).evaluate_unit(document)
    assert check["outcome"] == "FAIL"
    fact = check["checks"]["FAB.CT.MIN"]
    assert fact["margin"] == pytest.approx(-0.3)
    assert [r["metric"]["value"] for r in fact["rows"]] == ["2.6", "2.2"]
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
