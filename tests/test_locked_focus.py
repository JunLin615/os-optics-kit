"""Locked focus and per-unit acceptance, independently replayable from standard sample records."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from os_optics_kit import tolerance_study, workflow_common as wc
from os_optics_kit.study import aggregate, compensation as cm, evaluators, locked_focus, store

ROOT = Path(__file__).resolve().parents[1]
ENGINE = pytest.mark.skipif(importlib.util.find_spec("os_optics") is None, reason="needs the Engine")
COMP = {"name": "focus", "unit": "mm", "nominal": 0, "bounds": [-1, 1],
        "ops": [{"op": "transform", "selector": {"ids": ["L1"]}, "translation_mm": [0, 0, "$value"]}]}
REQUEST = {"sample_id": "s0001", "labels": {"physical_sha256": "a" * 64}, "project": {"perturbation": 0.2},
           "request_hash": "b" * 64}
CONDITIONS = [{"name": "near", "distance_mm": 100, "nominal_focus_mm": 0.1},
              {"name": "far", "distance_mm": 200, "nominal_focus_mm": -0.1}]
COMPONENTS = [{"target": f"a{i}", "azimuth_deg": i * 45, "use": "focus" if i % 2 == 0 else "acceptance",
               "operator": ">", "threshold": 0.15} for i in range(8)]


def _plan(components=COMPONENTS, **settings):
    units = {**{c["target"]: "1" for c in COMPONENTS}, "edge": "1"}
    return cm.normalize({"compensators": [COMP], "conditions": CONDITIONS, "components": components,
                         "focus_offsets_mm": [-0.2, 0, 0.2], **settings},
                        document={}, targets=list(units), units=units, parameter_names=[])


def _record(block):
    return {"sample_id": REQUEST["sample_id"], "request_hash": REQUEST["request_hash"], **REQUEST["labels"],
            "compensation": block}


@pytest.fixture
def measure(monkeypatch):
    """A common axial perturbation. Diagonals and an optional low edge reading would choose a different focus."""
    calls = []

    def condition(project, item):
        assert project == REQUEST["project"]
        return {**project, "name": item["name"]}

    def run(request, folder, limits):
        project = request["project"]
        center = project["perturbation"] + (0.1 if project["name"] == "near" else -0.1)
        z = project["focus"]
        main = 0.22 - abs(z - center) / 2
        other = 0.28 - abs(z - center + 0.4) / 4
        calls.append((project["name"], z, tuple(request["selected_targets"])))
        targets = {**{f"a{i}": main if i % 2 == 0 else other for i in range(8)}, "edge": other - 0.16}
        return {"targets": [{"id": name, "unit": "1", "status": "PASS", "value": value, "quantity_state": "EXACT"}
                            for name, value in targets.items()]}

    monkeypatch.setattr(locked_focus, "_condition_project", condition)
    monkeypatch.setattr(cm, "compensated_document", lambda project, comps, offsets: {**project, **offsets})
    return run, calls


def test_cardinals_select_once_per_condition_and_diagnostics_do_not_change_the_lock(measure):
    run, calls = measure
    plan = _plan()
    block = locked_focus.evaluate(REQUEST, None, plan, run=run)
    result = aggregate.joint_acceptance(_record(block), plan)
    assert [c["focus_mm"] for c in result["conditions"]] == pytest.approx([0.3, 0.1])
    assert result["required_components"] == 16 and result["optical"] == "PASS"
    assert result["mechanical"] is result["joint"] is None
    assert len(calls) == 8
    for start in (0, 4):
        assert all(c[2] == ("a0", "a2", "a4", "a6") for c in calls[start:start+3])
        assert len(calls[start+3][2]) == 8 and calls[start+2][1] == calls[start+3][1]
    assert cm.engine_runs({cm.PLAN_LABEL: plan}) == 9 and cm.runs_max(plan, 3) == 28

    extended = _plan([*COMPONENTS, {"target": "edge", "use": "diagnostic"}])
    diagnostic = locked_focus.evaluate(REQUEST, None, extended, run=run)
    assert [x["solve"] for x in diagnostic["conditions"]] == [x["solve"] for x in block["conditions"]]
    with_edge = aggregate.joint_acceptance(_record(diagnostic), extended)
    for before, after in zip(result["conditions"], with_edge["conditions"]):
        edge = after["components"].pop()
        assert edge["value"] < 0.15 and edge["outcome"] is None
        assert before == after
    promoted = _plan([*COMPONENTS, {"target": "edge", "use": "focus", "operator": ">", "threshold": 0.15}])
    moved = locked_focus.evaluate(REQUEST, None, promoted, run=run)
    assert moved["conditions"][0]["focus_mm"] != block["conditions"][0]["focus_mm"]


def test_a_met_snr_minimum_does_not_prove_an_upper_limit_at_fixed_focus(measure):
    def run(request, folder, limits):
        target = {"id": "a0", "metric": "detector_snr", "value": 12, "unit": "1", "status": "PASS",
                  "assessment": "MET", "bounds": {"minimum": 10}, "value_basis": {"value": {"kind": "LOWER_BOUND"}}}
        return wc.sample_from_summary({"status": "PASS", "targets": [target]})

    plan = _plan([{"target": "a0", "use": "focus", "operator": "<=", "threshold": 13}])
    block = locked_focus.evaluate(REQUEST, None, plan, run=run, fixed_focus_mm={"near": 0.1, "far": -0.1})
    result = aggregate.joint_acceptance(_record(block), plan)
    assert result["optical"] == "UNKNOWN" and result["unknown_components"] == 2
    for condition in result["conditions"]:
        component = condition["components"][0]
        assert component["value"] == 12 and component["value_kind"] == "BOUNDED"


def test_fixed_commands_missing_duplicate_and_wrong_piece_are_not_zero_or_a_pass(measure):
    run, calls = measure
    plan = _plan()
    block = locked_focus.evaluate(REQUEST, None, plan, run=run, fixed_focus_mm={"near": 0.3})
    assert len(calls) == 1
    assert block["conditions"][1]["focus_mm"] is None
    unit = aggregate.joint_acceptance(_record(block), plan)
    assert unit["optical"] == "UNKNOWN" and unit["unknown_components"] == 8
    assert unit["conditions"][0]["optical"] == "PASS"
    for key, value in [("sample_id", "s0002"), ("physical_sha256", "b" * 64), ("distance_mm", 200),
                       ("focus_mm", None), ("focus_mm", 0), ("name", "far")]:
        damaged = copy.deepcopy(block)
        damaged["conditions"][0]["optics"]["lock"][key] = value
        assert aggregate.joint_acceptance(_record(damaged), plan)["unknown_components"] == 16
    duplicate = copy.deepcopy(block)
    duplicate["conditions"].append(block["conditions"][0])
    assert aggregate.joint_acceptance(_record(duplicate), plan)["unknown_components"] == 16
    other = _plan(focus_offsets_mm=[0.1])
    assert aggregate.joint_acceptance(_record(block), other)["unknown_components"] == 16
    assert aggregate.joint_acceptance({}, plan)["unknown_components"] == 16


def test_failure_precedes_unknown_even_at_strict_boundary_and_no_aggregation_work(monkeypatch, measure):
    run, _ = measure
    plan = _plan()
    block = locked_focus.evaluate(REQUEST, None, plan, run=run)
    record = _record(block)
    rows = block["conditions"][0]["optics"]["readings"]
    rows[0].update(value=0, value_kind="BOUNDED")
    rows[1].update(value=0.15)
    rows[2].update(unit="mm")
    rows[3].update(value=float("nan"))
    rows.append(rows[-1].copy())
    monkeypatch.setattr(locked_focus, "evaluate", lambda *a: pytest.fail("must not solve"))
    monkeypatch.setattr(tolerance_study, "draw_samples", lambda *a: pytest.fail("must not redraw"))
    monkeypatch.setattr(evaluators, "run_session", lambda *a: pytest.fail("must not measure"))
    unit = aggregate.joint_acceptance(record, plan)
    assert unit["optical"] == "FAIL" and unit["unknown_components"] == 4
    assert unit["conditions"][0]["components"][1]["margin"] == 0
    rows[1]["value"] = 0.151
    assert aggregate.joint_acceptance(record, plan)["optical"] == "UNKNOWN"
    json.dumps(aggregate.joint_acceptance(record, plan), allow_nan=False)


@pytest.mark.parametrize("op,passed", [("<", False), (">", False), ("<=", True), (">=", True)])
def test_declared_comparator(op, passed):
    term = dict(COMPONENTS[0], unit="1", operator=op)
    reading = {"unit": "1", "value_kind": "EXACT", "value": 0.15}
    assert aggregate.grade_component(term, reading)["outcome"] == ("PASS" if passed else "FAIL")


def test_same_command_required_for_assembly_and_optics(measure):
    run, _ = measure
    plan = _plan()
    block = locked_focus.evaluate(REQUEST, None, plan, run=run)
    plan["assembly"] = {"moving": ["L1"]}
    block["plan_sha256"] = cm.plan_identity(plan)
    record = _record(block)
    assert aggregate.joint_acceptance(record, plan)["joint"] == "UNKNOWN"
    for condition in block["conditions"]:
        condition["assembly"] = {"lock": condition["optics"]["lock"].copy(), "outcome": "PASS",
                                 "full_limits": {"outcome": "FAIL"}}
    assert aggregate.joint_acceptance(record, plan)["joint"] == "PASS"
    block["conditions"][0]["optics"]["identity"] = {"project_hash": "optical"}
    block["conditions"][0]["assembly"]["posed_project_hash"] = "other"
    assert aggregate.joint_acceptance(record, plan)["joint"] == "UNKNOWN"
    block["conditions"][0]["assembly"]["posed_project_hash"] = "optical"
    assert aggregate.joint_acceptance(record, plan)["joint"] == "PASS"
    block["conditions"][0]["assembly"]["lock"]["focus_mm"] = 0
    assert aggregate.joint_acceptance(record, plan)["joint"] == "UNKNOWN"
    block["conditions"][1]["assembly"]["outcome"] = "FAIL"
    unit = aggregate.joint_acceptance(record, plan)
    assert unit["mechanical"] == unit["joint"] == "FAIL" and unit["optical"] == "PASS"
    assert cm.row_fields(record, plan)["joint:outcome"] == "FAIL"


@pytest.mark.parametrize("change", [
    {"conditions": []}, {"conditions": CONDITIONS * 2}, {"conditions": [{"name": "a", "distance_mm": 0}]},
    {"conditions": [dict(CONDITIONS[0], ops=[{"op": "set_target"}])]},
    {"conditions": [dict(CONDITIONS[0], ops=[{"op": "set_compute_budget"}])]},
    {"components": COMPONENTS * 2}, {"components": [COMPONENTS[1]]},
    {"components": [dict(COMPONENTS[0], use="diagnostic")]}, {"components": [dict(COMPONENTS[0], operator="=")]},
    {"objective": [{"target": "a0", "scale": 1}]}, {"focus_offsets_mm": [0, 0]}, {"focus_offsets_mm": [False]},
    {"max_evaluations": 2}, {"focus_offsets_mm": [1.1]}, {"compensators": [dict(COMP, unit="um")]},
])
def test_invalid_plan(change):
    with pytest.raises(wc.WorkflowError):
        _plan(**change)


def _example():
    spec = wc.read_json(ROOT / "cases/expansion-focus/studies/tolerance_expander_refocus.json")
    spec.update(samples=1, max_evaluations=2)
    plan = spec["compensation"]
    del plan["objective"]
    plan.update(components=[{"target": "spot_radius", "use": "focus", "operator": "<", "threshold": 0.1},
                            {"target": "expanded_radius", "use": "acceptance", "operator": ">", "threshold": 0}],
                focus_offsets_mm=[-0.1, 0, 0.1],
                conditions=[CONDITIONS[0], {**CONDITIONS[1], "ops": [
                    {"op": "transform", "selector": {"ids": ["SRC"]}, "translation_mm": [-100, 0, 0]}]}])
    return spec


@ENGINE
def test_existing_tolerance_entry_and_pure_reaggregation(tmp_path, monkeypatch):
    spec = _example()
    study = tmp_path / "units"
    summary = tolerance_study.run_tolerance(spec, study, plots=False, report=False, evaluator="session")
    plan = store.read_study(study)["normalized"]["compensation"]
    first = summary["rows"][0]
    assert first["compensation:state"] == "SOLVED"
    assert first["joint:optical"] == "PASS" and first["joint:outcome"] is None
    assert first["focus:near:mm"] is not None and first["focus:far:mm"] is not None
    block = summary["compensation"]
    assert block["joint_acceptance"]["required_per_sample"] == 4
    assert block["joint_acceptance"]["optical"] == {"PASS": 1, "FAIL": 0, "UNKNOWN": 0}
    assert block["runs_max"] == 10
    assert cm.brief(block)["joint_acceptance"] == block["joint_acceptance"]
    assert tolerance_study.report_lines(summary)
    path = store.sample_path(study, first["sample_id"])
    saved = path.read_bytes()
    record = json.loads(saved)
    assert aggregate.joint_acceptance(record, plan)["optical"] == "PASS"
    monkeypatch.setattr(locked_focus, "evaluate", lambda *a, **kw: pytest.fail("must not solve"))
    monkeypatch.setattr(tolerance_study, "draw_samples", lambda *a: pytest.fail("must not redraw"))
    replay = tolerance_study.aggregate_tolerance(study, plots=False, report=False)
    assert replay["compensation"] == block and path.read_bytes() == saved
    path.unlink()
    partial = tolerance_study.aggregate_tolerance(study, plots=False, report=False)
    assert partial["compensation"]["joint_acceptance"]["optical"]["UNKNOWN"] == 1
    assert partial["rows"][0]["joint:unknown_components"] == 4


@ENGINE
def test_same_distance_metadata_cannot_substitute_for_different_project_edits(tmp_path):
    spec = _example()
    spec["compensation"]["conditions"] = CONDITIONS
    with pytest.raises(wc.WorkflowError, match="different distances"):
        tolerance_study.plan_tolerance(spec, tmp_path / "refused")


@ENGINE
def test_engine_line_selection_is_in_memory_and_preserves_imaging_scope(tmp_path, monkeypatch):
    from os_optics.local import EvaluationSession

    document = wc.read_json(ROOT / "cases/achromatic-imaging/project.json")
    ops = [{"op": "transform", "selector": {"ids": ["image"]}, "translation_mm": ["$value", 0, 0]}]
    line = {"observation": "image", "frequency_cyc_per_mm": 20, "source_id": "SRC", "wavelength_nm": 587.5618}
    raw = {"compensators": [dict(COMP, ops=ops)], "conditions": [CONDITIONS[0]], "focus_offsets_mm": [0],
           "components": [{"target": "tan", "use": "focus", "operator": ">", "threshold": 0.5,
                           "mtf": dict(line, direction="tangential")},
                          {"target": "sag", "use": "acceptance", "operator": ">", "threshold": 0.5,
                           "mtf": dict(line, direction="sagittal")}],
           "imaging": {"launch_grid": 48, "psf_half_width_um": 80, "psf_samples": 128}}
    raw["conditions"] = [dict(CONDITIONS[0], nominal_focus_mm=0)]
    monkeypatch.chdir(tmp_path)
    request = {**REQUEST, "project": document}
    session = EvaluationSession()
    for diffraction, expected in ((True, "PASS"), (False, "UNKNOWN")):
        raw["imaging"]["diffraction"] = diffraction
        plan = cm.normalize(raw, document=document, targets=[], units={}, parameter_names=[])
        block = locked_focus.evaluate(request, None, plan, session=session, fixed_focus_mm={"near": 0})
        result = aggregate.joint_acceptance(_record(block), plan)
        assert result["optical"] == expected
        if diffraction:
            readings = block["conditions"][0]["optics"]["readings"]
            assert {r["quantity_id"] for r in readings} == {"SRC#1.mtf_tangential", "SRC#1.mtf_sagittal"}
            assert all(r["value_kind"] == "EXACT" and r["value"] > 0.5 for r in readings)
    assert not list(tmp_path.iterdir())


def test_continuous_selection_preserves_the_sign_of_the_margin(measure):
    run, calls = measure
    plan = _plan()
    del plan["focus_offsets_mm"]
    block = locked_focus.evaluate(REQUEST, None, plan, run=run)
    assert block["state"] == cm.SOLVED
    assert [item["focus_mm"] for item in block["conditions"]] == pytest.approx([0.3, 0.1], abs=0.002)
    assert block["evaluations"] == len(calls) - 2


def test_planned_physical_identity_and_sample_id_are_required(monkeypatch, measure, tmp_path):
    run, _ = measure
    plan = _plan()
    block = locked_focus.evaluate(REQUEST, None, plan, run=run)
    record = _record(block)
    entry = {"sample_id": REQUEST["sample_id"], "request_hash": REQUEST["request_hash"],
             "labels": {"compensation_plan": plan, **REQUEST["labels"]}}
    monkeypatch.setattr(store, "read_record", lambda *_: record)
    assert aggregate.collect_records(tmp_path, [entry])[0][1] is record
    for key, value in (("sample_id", "other"), ("physical_sha256", "wrong")):
        original = record[key]
        record[key] = value
        stored = aggregate.collect_records(tmp_path, [entry])[0][1]
        assert stored["state"] == "NOT_RUN"
        assert aggregate.joint_acceptance(stored, plan)["optical"] == "UNKNOWN"
        record[key] = original


def test_stopped_probe_never_falls_back_to_a_previous_command(measure):
    plan = _plan()
    calls = []

    def stopped(*args):
        calls.append(1)
        return {"error": {"code": "RUN_STOPPED"}}

    block = locked_focus.evaluate(REQUEST, None, plan, run=stopped)
    assert len(calls) == 1
    assert block["state"] == cm.FAILED and block["reason"]["code"] == "RUN_STOPPED"
    assert aggregate.joint_acceptance(_record(block), plan)["unknown_components"] == 16


def test_equal_draws_across_different_designs_cannot_exchange_evidence(measure):
    run, _ = measure
    plan = _plan()
    original = locked_focus.evaluate(REQUEST, None, plan, run=run)
    other = locked_focus.evaluate(dict(REQUEST, request_hash="c" * 64), None, plan, run=run)
    assert aggregate.joint_acceptance(_record(original), plan)["optical"] == "PASS"
    assert aggregate.joint_acceptance(_record(other), plan)["optical"] == "UNKNOWN"
    original["conditions"][0]["optics"] = other["conditions"][0]["optics"]
    assert aggregate.joint_acceptance(_record(original), plan)["unknown_components"] == 8


def test_discrete_replay_rejects_off_grid_commands_except_for_explicit_diagnostics(measure):
    run, calls = measure
    plan = _plan()
    adjusted = {"near": 0.29, "far": 0.09}
    refused = locked_focus.evaluate(REQUEST, None, plan, run=run, fixed_focus_mm=adjusted)
    assert not calls and aggregate.joint_acceptance(_record(refused), plan)["optical"] == "UNKNOWN"
    diagnosis = locked_focus.evaluate(REQUEST, None, plan, run=run, fixed_focus_mm=adjusted, allow_off_grid=True)
    assert len(calls) == 2
    assert aggregate.joint_acceptance(_record(diagnosis), plan)["optical"] == "UNKNOWN"
    result = aggregate.joint_acceptance(_record(diagnosis), plan, allow_off_grid=True)
    assert result["optical"] == "PASS" and all(item["off_grid"] for item in result["conditions"])


def test_partial_measurement_never_certifies_a_unit_or_erases_a_known_failure(measure):
    run, _ = measure
    plan = _plan()

    def partial(*args):
        return {**run(*args), "execution": {"outcome": "PARTIAL"}}

    block = locked_focus.evaluate(REQUEST, None, plan, run=partial)
    record = _record(block)
    assert aggregate.joint_acceptance(record, plan)["optical"] == "UNKNOWN"
    assert cm.row_fields(record, plan)["condition:near:execution"] == "PARTIAL"
    block["conditions"][1]["optics"]["readings"][0]["value"] = 0.1
    assert aggregate.joint_acceptance(record, plan)["optical"] == "FAIL"
    block["conditions"][1]["optics"]["execution"]["outcome"] = "FAILED"
    assert aggregate.joint_acceptance(record, plan)["optical"] == "UNKNOWN"


@ENGINE
def test_zero_transform_may_normalize_project_numbers_without_changing_its_identity(tmp_path):
    from tests import lens_export_fixtures as fx, tree_fixtures as tf

    project = fx.project([fx.source(), fx.component("L1", "L1", 0)], [fx.biconvex()], [fx.observation("out", 80)])
    for text in ("5", "5.0"):
        project["optical_models"][0]["model"]["surfaces"][1]["vertex_z_mm"] = text
        transformed = cm.compensated_document(project, [COMP], {"focus": 0})
        assert wc.check(project)["project_hash"] == wc.check(transformed)["project_hash"]
        assert cm._changed_fields(project, transformed) == {}
        changed = cm.compensated_document(project, [COMP], {"focus": 0.1})
        assert cm._changed_fields(project, changed)
    # the content identity needs no modulator pattern file, which is not at hand here
    dmd = wc.read_json(tf.dmd_project(tmp_path, write_pattern=False)[0])
    project["components"].append(next(c for c in dmd["components"] if c.get("modulator_pattern")))
    project["optical_models"] += dmd["optical_models"]
    assert cm._changed_fields(project, cm.compensated_document(project, [COMP], {"focus": 0})) == {}


@ENGINE
def test_low_mtf_edge_stays_out_of_both_the_search_and_the_locked_curve_requests(monkeypatch, measure):
    from types import SimpleNamespace

    requests = []

    def evaluate(sub, folder, limits, *, session, read_results):
        focus = sub["project"]["focus"]

        def imaging(observation, request):
            requests.append((focus, observation, request))
            values, curves = {}, []
            for field in request["fields"]:
                prefix = f"{field}#0"
                qid = f"{prefix}.mtf_sagittal"
                values[f"{prefix}.frequencies_cyc_per_mm"] = request["frequencies_cyc_per_mm"]
                ratio = 0.22 - abs(focus - 0.2) / 2 if field == "inner" else 0.02 + abs(focus - 0.2) / 2
                values[qid] = [ratio] * len(request["frequencies_cyc_per_mm"])
                scope = SimpleNamespace(observation_id=observation, source_id=field, field_id=None, wavelength_nm=550)
                curves.append(SimpleNamespace(quantity_id=qid, scope=scope, values_ref=qid, value_basis=None,
                                              convergence=None, state=SimpleNamespace(value="KNOWN"),
                                              reason=None, message=""))
            return SimpleNamespace(quantities=curves, arrays=values)

        return {"readings": read_results(SimpleNamespace(imaging=imaging))}

    monkeypatch.setattr(evaluators, "run_session", evaluate)
    spec = {"observation": "image", "direction": "sagittal", "wavelength_nm": 550}
    primary = {"target": "inner_S", "use": "focus", "threshold": 0.15, "operator": ">",
               "mtf": dict(spec, source_id="inner", frequency_cyc_per_mm=20)}
    edge = {"target": "edge_S", "use": "diagnostic",
            "mtf": dict(spec, source_id="edge", frequency_cyc_per_mm=30)}

    def result(components):
        plan = _plan(components, conditions=[dict(CONDITIONS[0], nominal_focus_mm=0)])
        block = locked_focus.evaluate(REQUEST, None, plan)
        return aggregate.joint_acceptance(_record(block), plan)["conditions"][0]

    initial = result([primary])
    original = requests[:]
    requests.clear()
    appended = result([primary, edge])
    assert requests[:-1] == original
    assert requests[-1][2]["fields"] == ["edge"] and requests[-1][2]["frequencies_cyc_per_mm"] == [30]
    assert appended["components"].pop()["value"] == pytest.approx(0.02)
    assert appended == initial and initial["focus_mm"] == 0.2 and initial["optical"] == "PASS"
    promoted = result([primary, dict(edge, use="focus", operator=">", threshold=0.15)])
    assert promoted["focus_mm"] != initial["focus_mm"] and promoted["optical"] == "FAIL"


def test_decimal_command_is_the_same_on_trial_lock_and_replay(measure):
    run, calls = measure
    condition = {"name": "near", "distance_mm": 100, "nominal_focus_mm": 0.1}
    plan = _plan(conditions=[condition], focus_offsets_mm=[{"value": 200, "unit": "um"}])
    block = locked_focus.evaluate(REQUEST, None, plan, run=run)
    item = block["conditions"][0]
    assert [z for _, z, _ in calls] == [0.3, 0.3]
    assert item["focus_mm"] == item["optics"]["lock"]["focus_mm"] == 0.3
    replay = locked_focus.evaluate(REQUEST, None, plan, run=run, fixed_focus_mm={"near": 0.3})
    assert aggregate.joint_acceptance(_record(block), plan) == aggregate.joint_acceptance(_record(replay), plan)


@pytest.mark.parametrize("nominal,offset,command", [(0.3, -0.1, 0.2), (-0.3, 0.1, -0.2)])
def test_decimal_command_handles_closed_bounds_without_expanding_travel(nominal, offset, command):
    import math

    condition = dict(CONDITIONS[0], nominal_focus_mm=nominal)
    plan = _plan(conditions=[condition], compensators=[dict(COMP, bounds=[-0.1, 0.1])], focus_offsets_mm=[offset])
    assert aggregate.command_allowed(command, condition, plan)
    outside = math.nextafter(command, 0)
    assert not aggregate.command_allowed(outside, condition, plan, allow_off_grid=True)


def _assembly_case(*, nominal=0, offsets=(0,), ops=None, gap=1):
    from tests import dfx_fixtures_dfa as fx

    doc = fx.touching_project()
    doc["components"][2]["nominal_pose"]["position_mm"][2] = 4.0 + gap
    doc["targets"] = [{"target_id": "spot", "metric": "spot_rms_mm", "observation_id": "image",
                       "parameters": [], "wavelength_nm": 587.5618, "maximum": 20, "unit": "mm"}]
    checked = wc.check(doc)
    assembly = {"project_hash": checked["project_hash"], "travel_mm": [-0.2, 0.3], "moving": ["A"],
                "pairs": [["A", "B"]]}
    transform = {"op": "transform", "selector": {"ids": ["A"]}, "translation_mm": [0, 0, "$value"]}
    raw = {"compensators": [dict(COMP, ops=[transform])], "assembly": assembly,
           "conditions": [{"name": "near", "distance_mm": 20, "nominal_focus_mm": nominal, "ops": ops or []}],
           "focus_offsets_mm": list(offsets),
           "components": [{"target": "spot", "use": "focus", "operator": "<", "threshold": 20}]}
    document = checked["project"]
    plan = cm.normalize(raw, document=document, targets=["spot"], units={"spot": "mm"}, parameter_names=[])
    return document, plan


@ENGINE
def test_discrete_focus_on_closed_assembly_limit_and_real_overtravel():
    for offset, command, expected in ((0.2, 0.3, "PASS"), (0.200001, 0.300001, "FAIL")):
        document, plan = _assembly_case(nominal=0.1, offsets=[offset])
        block = locked_focus.evaluate(dict(REQUEST, project=document), None, plan, nominal_project=document)
        item = block["conditions"][0]
        assert item["focus_mm"] == item["assembly"]["focus_mm"] == command
        assert item["assembly"]["posed_project_hash"] == item["optics"]["identity"]["project_hash"]
        unit = aggregate.joint_acceptance(_record(block), plan)
        assert unit["optical"] == "PASS"
        assert unit["joint"] == unit["mechanical"] == expected


@ENGINE
@pytest.mark.parametrize("pre_move", [
    {"op": "transform", "selector": {"ids": ["A"]}, "translation_mm": [0, 0, 0.4]},
    {"op": "set_component_pose", "instance_id": "A", "position_mm": [0, 0, 0.4]},
])
def test_condition_cannot_hide_assembly_travel_even_during_fixed_replay(pre_move):
    doc, plan = _assembly_case(ops=[pre_move])
    with pytest.raises(wc.WorkflowError, match="moving") as exc:
        cm.check_documents(plan, doc, [])
    assert exc.value.code == "COMPENSATOR_OVERLAP"
    block = locked_focus.evaluate(dict(REQUEST, project=doc), None, plan, nominal_project=doc,
                                  fixed_focus_mm={"near": 0}, run=lambda *_: pytest.fail("unexpected measurement"))
    assert block["reason"]["code"] == "COMPENSATOR_OVERLAP"
    assert block["conditions"][0]["focus_mm"] is None
    assert aggregate.joint_acceptance(_record(block), plan)["joint"] == "UNKNOWN"


@ENGINE
def test_condition_keeps_as_built_error_and_allows_source_motion():
    source = {"op": "transform", "selector": {"ids": ["SRC"]}, "translation_mm": [0, 0, -10]}
    doc, plan = _assembly_case(ops=[source], nominal=0.1, offsets=[0.2])
    sample = copy.deepcopy(doc)
    sample["components"][1]["nominal_pose"]["position_mm"][2] = 0.05
    cm.check_documents(plan, doc, [("s0001", sample)])
    block = locked_focus.evaluate(dict(REQUEST, project=sample), None, plan, nominal_project=doc)
    assert aggregate.joint_acceptance(_record(block), plan)["joint"] == "PASS"
    item = block["conditions"][0]
    assert item["assembly"]["minimum_air_gap"]["value_mm"] == pytest.approx(1 - 0.05 - 0.3)
    # Resetting A to the nominal pose is a no-op on the nominal Project only.
    plan["conditions"][0]["ops"].append({"op": "set_component_pose", "instance_id": "A", "position_mm": [0, 0, 0]})
    with pytest.raises(wc.WorkflowError) as exc:
        cm.check_documents(plan, doc, [("s0001", sample)])
    assert exc.value.code == "COMPENSATOR_OVERLAP"
    block = locked_focus.evaluate(dict(REQUEST, project=sample), None, plan, nominal_project=doc)
    assert block["reason"]["code"] == "COMPENSATOR_OVERLAP"


@ENGINE
def test_declared_finite_object_cannot_use_parallel_gaussian_mtf_to_solve_or_accept():
    from tests import lens_export_fixtures as fx

    # Put the achromat along +Z, with a point object 100 mm from the lens and a real iris.
    doc = wc.read_json(ROOT / "cases/achromatic-imaging/project.json")
    objective = doc["components"][1]
    objective["nominal_pose"] = {"position_mm": [0, 0, 0], "quaternion_wxyz": [1, 0, 0, 0]}
    doc["components"] = [fx.source(-100), fx.component("IRIS", "iris", -1, role="aperture"), objective]
    doc["optical_models"].append(fx.stop_model("iris", "3", "6"))
    doc["observations"] = [fx.observation("image", 76.478991, radius=2)]
    doc["targets"] = []
    doc["system_aperture"] = {"kind": "FLOAT_BY_STOP", "stop_surface_id": "IRIS/stop",
                              "object_conjugate": "FINITE", "primary_wavelength_nm": 587.5618}
    doc = wc.check(doc)["project"]
    op = {"op": "transform", "selector": {"ids": ["IRIS", "OBJ"]}, "translation_mm": [0, 0, "$value"]}
    mtf = {"observation": "image", "source_id": "SRC", "wavelength_nm": 587.5618,
           "direction": "tangential", "frequency_cyc_per_mm": 20}
    plan = _plan([dict(COMPONENTS[0], target="tan", mtf=mtf, threshold=0.5)],
                 conditions=[dict(CONDITIONS[0], nominal_focus_mm=0)], compensators=[dict(COMP, ops=[op])],
                 focus_offsets_mm=[0], imaging={"launch_grid": 48, "psf_half_width_um": 80, "psf_samples": 128})
    cm.check_documents(plan, doc, [])
    request = dict(REQUEST, project=doc)
    solved = locked_focus.evaluate(request, None, plan)
    assert aggregate.joint_acceptance(_record(solved), plan)["optical"] == "UNKNOWN"
    item = solved["conditions"][0]
    assert item["focus_mm"] is None
    assert item["solve"]["trace"][0]["infeasible"]["codes"] == ["FINITE_PUPIL_REQUIRED"]
    held = locked_focus.evaluate(request, None, plan, fixed_focus_mm={"near": 0})
    result = aggregate.joint_acceptance(_record(held), plan)
    assert result["optical"] == "UNKNOWN"
    component = result["conditions"][0]["components"][0]
    assert component["value"] is None and component["reason"] == "FINITE_PUPIL_REQUIRED"


@ENGINE
def test_finite_guard_is_per_source_and_diagnostic_is_never_an_operand(monkeypatch, measure):
    from types import SimpleNamespace

    calls = []

    def imaging(plane, request):
        calls.append(request["fields"])
        return SimpleNamespace(quantities=[])

    def evaluate(sub, folder, limits, *, session, read_results):
        readings = read_results(SimpleNamespace(imaging=imaging)) if read_results else []
        return {"targets": [{"id": "a0", "unit": "1", "status": "PASS", "value": 0.2, "quantity_state": "EXACT"}],
                "readings": readings}

    monkeypatch.setattr(evaluators, "run_session", evaluate)
    source = {"model_kind": "GAUSSIAN_BEAM", "waist_position_mm": 0}
    doc = {**REQUEST["project"], "system_aperture": {"object_conjugate": "FINITE"},
           "components": [{"instance_id": "point", "source_model": source},
                          {"instance_id": "beam", "source_model": dict(source, waist_position_mm=-100)}]}
    line = {"observation": "image", "wavelength_nm": 550, "direction": "tangential", "frequency_cyc_per_mm": 20}
    diagnostics = [{"use": "diagnostic", "target": sid, "mtf": dict(line, source_id=sid)} for sid in ("point", "beam")]
    plan = _plan([COMPONENTS[0], *diagnostics], conditions=[CONDITIONS[0]], focus_offsets_mm=[0])
    # The zero-waist source exists only after the condition edits have been applied.
    monkeypatch.setattr(locked_focus, "_condition_project", lambda *_: doc)
    block = locked_focus.evaluate(REQUEST, None, plan)
    result = aggregate.joint_acceptance(_record(block), plan)
    assert calls == [["beam"]]
    assert result["optical"] == "PASS"
    assert [c["reason"] for c in result["conditions"][0]["components"][1:]] == [
        "FINITE_PUPIL_REQUIRED", "MTF_SOURCE_NOT_FOUND"]


@ENGINE
@pytest.mark.parametrize("grid", [[0.3, 0], [0, 0.3], [0.26, 0.3]])
def test_discrete_search_rejects_just_the_colliding_poses(grid):
    doc, plan = _assembly_case(offsets=grid, gap=0.25)
    block = locked_focus.evaluate(dict(REQUEST, project=doc), None, plan, nominal_project=doc)
    item = block["conditions"][0]
    assert block["evaluations"] == len(grid)
    assert [trial["offset_mm"] for trial in item["solve"]["trace"]] == grid
    for trial in item["solve"]["trace"]:
        if trial["offset_mm"] > 0.25:
            assert trial["cost"] is None and trial["infeasible"]["code"] == "OPTICAL_SOLIDS_INVALID"
    unit = aggregate.joint_acceptance(_record(block), plan)
    if 0 in grid:
        assert item["focus_mm"] == 0 and unit["joint"] == "PASS"
    else:
        assert item["focus_mm"] is None and unit["joint"] == "UNKNOWN"


@pytest.mark.parametrize("failure,expected", [
    ({"error": {"code": "ENGINE_EXCEPTION"}}, "EVALUATION_ERROR"),
    ({"error": {"code": "RUN_STOPPED"}}, "RUN_STOPPED"),
    ({"execution": {"outcome": "CANCELLED"}}, "RUN_STOPPED"),
    ({"execution": {"outcome": "FAILED"}}, "EVALUATION_ERROR"),
])
def test_failed_execution_on_grid_never_locks_an_earlier_candidate(measure, failure, expected):
    run, calls = measure

    def broken(*args):
        if calls:
            return failure
        return run(*args)

    plan = _plan(conditions=[CONDITIONS[0]])
    block = locked_focus.evaluate(REQUEST, None, plan, run=broken)
    assert block["evaluations"] == 2 and block["reason"]["code"] == expected
    assert block["conditions"][0]["focus_mm"] is None
    assert aggregate.joint_acceptance(_record(block), plan)["optical"] == "UNKNOWN"


def _binding_spec(grouped):
    parameter = {"name": "axial", "unit": "mm", "ops": [
        {"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
         "translation_mm": [0, 0, "$value"]}]}
    spec = {"samples": 2, "seed": 42, "targets": ["spot_radius"], "parameters": [parameter],
            "compensation": {"compensators": [dict(COMP, ops=[
                {"op": "transform", "selector": {"ids": ["focus"]}, "translation_mm": ["$value", 0, 0]}])],
                "conditions": [{"name": "near", "distance_mm": 100}], "focus_offsets_mm": [0],
                "components": [{"target": "spot_radius", "use": "focus", "operator": "<", "threshold": 0.02}]}}
    if grouped:
        spec["physical_groups"] = [{"id": "L2.z", "kind": "shared", "limit": 0.05, "distribution": {"kind": "uniform"},
                                    "channels": {"value": ["axial"]}}]
    else:
        parameter["distribution"] = {"kind": "uniform", "low": -0.05, "high": 0.05}
    return spec


@ENGINE
@pytest.mark.parametrize("mode", ["session", "run_project"])
@pytest.mark.parametrize("grouped", [False, True])
def test_locked_readings_checked_before_aggregation_and_only_bad_sample_rerun(tmp_path, mode, grouped):
    from os_optics_kit import build_report, study_tool
    from os_optics_kit.study import result_binding
    from tests.workflow_fixtures import expander

    spec = _binding_spec(grouped)
    options = dict(base=expander(f3=125), evaluator=mode, plots=False, report=False)

    def run(resume):
        summary = tolerance_study.run_tolerance(spec, tmp_path, resume=resume, **options)
        assert summary["compensation"]["joint_acceptance"]["optical"]["FAIL"] == 2
        return store.read_study(tmp_path)["execution"]["counts"]

    run(False)
    intact = {sid: store.sample_path(tmp_path, sid).read_bytes() for sid in ("s0000", "s0001", "s0002")}
    assert all(result_binding.KEY in json.loads(raw) for raw in intact.values())
    assert run(True)["reused"] == 3
    assert all(store.sample_path(tmp_path, sid).read_bytes() == raw for sid, raw in intact.items())
    path = store.sample_path(tmp_path, "s0001")
    for damage in ("readings", "missing"):
        record = wc.read_json(path)
        if damage == "readings":
            # A passing reading under the original command and lock must not turn a failed unit into a pass.
            reading = record["compensation"]["conditions"][0]["optics"]["readings"][0]
            assert reading["value"] > 0.02
            reading.update(value=0.016, status="PASS", codes=[])
        else:
            del record[result_binding.KEY]
        wc.write_json(path, record)
        files = [path, *(tmp_path / f for f in ("summary.json", "table.csv", "study.json", "journal.jsonl"))]
        saved = [file.read_bytes() for file in files]
        with pytest.raises(wc.WorkflowError) as error:
            tolerance_study.aggregate_tolerance(tmp_path)
        assert error.value.code == "STUDY_UNVERIFIED"
        if damage == "readings":
            with pytest.raises(wc.WorkflowError, match="result binding"):
                build_report.study_section(tmp_path, tmp_path / "report")
        else:
            section, _ = build_report.study_section(tmp_path, tmp_path / "report")
            assert section["samples"][0]["result_binding"]["status"] == "MISSING"
        assert [file.read_bytes() for file in files] == saved
        assert study_tool.status(tmp_path)["to_run_on_resume"]["shown"] == ["s0001"]
        counts = run(True)
        assert (counts["ran"], counts["reused"], counts["recovered"]) == (1, 2, 0)
        assert all(store.sample_path(tmp_path, sid).read_bytes() == intact[sid] for sid in ("s0000", "s0002"))
        assert wc.read_json(path)[result_binding.KEY]


@ENGINE
@pytest.mark.parametrize("mode", ["session", "run_project"])
def test_locked_resume_after_cancellation_keeps_completed_evidence(tmp_path, mode):
    from os_optics_kit.study import SerialScheduler, execute_study
    from tests.workflow_fixtures import expander

    scheduler = SerialScheduler()
    summary = tolerance_study.run_tolerance(
        _binding_spec(False), tmp_path, base=expander(), plots=False, report=False, evaluator=mode, scheduler=scheduler,
        on_progress=lambda event: scheduler.cancel() if event["done"] == 2 else None)
    assert summary["status"] == "CANCELLED"
    assert store.read_record(tmp_path, "s0002")["state"] == "NOT_RUN"
    done = store.sample_path(tmp_path, "s0001")
    saved = done.read_bytes()
    partial = tolerance_study.aggregate_tolerance(tmp_path)
    assert partial["compensation"]["joint_acceptance"]["optical"] == {"PASS": 1, "FAIL": 0, "UNKNOWN": 1}
    resumed = execute_study(tmp_path, resume=True)
    assert (resumed.ran, resumed.reused, resumed.recovered) == (1, 2, 0)
    assert done.read_bytes() == saved
    assert tolerance_study.aggregate_tolerance(tmp_path)["compensation"]["joint_acceptance"]["optical"]["PASS"] == 2


@ENGINE
def test_plain_independent_study_reuses_its_original_unbound_records(tmp_path):
    from os_optics_kit.study import result_binding
    from tests.workflow_fixtures import expander

    options = dict(base=expander(), evaluator="session", plots=False, report=False)
    spec = dict(_binding_spec(False), samples=1)
    del spec["compensation"]
    tolerance_study.run_tolerance(spec, tmp_path, **options)
    assert all(result_binding.KEY not in store.read_record(tmp_path, sid) for sid in ("s0000", "s0001"))
    tolerance_study.run_tolerance(spec, tmp_path, resume=True, **options)
    assert store.read_study(tmp_path)["execution"]["counts"]["reused"] == 2


@ENGINE
@pytest.mark.parametrize("grouped", [False, True])
def test_old_locked_study_rechecks_only_unbound_units(tmp_path, grouped):
    from os_optics_kit.study import result_binding
    from tests.workflow_fixtures import expander

    options = dict(base=expander(), evaluator="session", plots=False, report=False)
    spec = dict(_binding_spec(grouped), samples=1)
    locked = tmp_path / "locked"
    tolerance_study.run_tolerance(spec, locked, **options)
    requests = [store.read_request(locked, sid) for sid in ("s0000", "s0001")]
    del requests[0]["labels"]["bind_result"]
    store.write_plan(locked, requests)
    for sid in ("s0000", "s0001"):
        record = store.read_record(locked, sid)
        record.pop("bind_result", None)
        del record[result_binding.KEY]
        wc.write_json(store.sample_path(locked, sid), record)
    nominal = store.sample_path(locked, "s0000")
    original = nominal.read_bytes()
    with pytest.raises(wc.WorkflowError, match="missing result binding"):
        tolerance_study.aggregate_tolerance(locked)
    tolerance_study.run_tolerance(spec, locked, resume=True, **options)
    assert nominal.read_bytes() == original
    assert result_binding.KEY in store.read_record(locked, "s0001")
    assert store.read_study(locked)["execution"]["counts"]["ran"] == 1

    # Even the older nominal has a checkable base Project and Engine input identity.
    damaged = json.loads(original)
    damaged["identity"]["input_hash"] = "other"
    wc.write_json(nominal, damaged)
    with pytest.raises(wc.WorkflowError, match="nominal Engine identity"):
        tolerance_study.aggregate_tolerance(locked)
