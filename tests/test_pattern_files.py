"""Projects with file-backed modulator patterns in the commands that write or evaluate a copy of them (kit#97)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import lens_export_fixtures as fx
import tree_fixtures as tf
from tests.test_cad_import import DATA, requires_ocp
from workflow_fixtures import HAS_ENGINE, invoke
from os_optics_kit import architecture, cad_tool, edit_project, field_points, optimize, pattern_files, study_tool
from os_optics_kit import sensitivity_analysis, sweep_parameters, tolerance_study, workflow_common as wc
from os_optics_kit.study import interventions, store

pytestmark = pytest.mark.skipif(not HAS_ENGINE, reason="needs os-optics")

NAME = tf.PATTERN_NAME
POWER = [{"op": "set_source_model", "instance_id": "LASER", "changes": {"power_w": "$value"}}]


@pytest.fixture
def project(tmp_path):
    return tf.dmd_project(tmp_path / "in")[0]


def write(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def sweep_spec(folder, **extra):
    return write(folder / "sweep.json", {"base_project": "project.json", "parameters": [
        {"name": "power", "unit": "mW", "values": [1, 2], "ops": POWER}], **extra})


def perturbed(folder, **extra):
    return write(folder / "spec.json", {"base_project": "project.json", "parameters": [
        {"name": "power", "unit": "W", "ops": POWER, **extra.pop("parameter")}], **extra})


def accepted(path):
    assert wc.check(wc.read_json(path), Path(path).parent)["ok"]


def break_pattern(project, how):
    pattern = project.parent / NAME
    pattern.unlink() if how == "missing" else pattern.write_bytes(b"another array")
    return {"missing": pattern_files.MISSING, "changed": pattern_files.MISMATCH}[how]


def refused(result):
    """The error document a refused command prints on stderr (exit 4)."""
    code, reply, err = result
    assert code == 4 and reply is None, reply
    return json.loads(err)["error"]


def explains(problem, code, project):
    assert problem["code"] == code
    assert NAME in problem["message"] and project.parent.resolve().as_posix() in problem["message"]


# ------------------------------------------------------------------------------------------------- edit

def edit(project, out, *more):
    edits = write(project.parent / "edits.json", [{"op": "set_source_model", "instance_id": "LASER",
                                                   "changes": {"power_w": {"value": 2, "unit": "mW"}}}])
    return invoke(edit_project.main, [str(project), "--edits", str(edits), "--out", str(out), *more])


def test_an_edit_to_another_folder_keeps_the_pattern_usable(project, tmp_path):
    out = tmp_path / "out" / "edited.json"
    code, reply, _ = edit(project, out, "--run", str(tmp_path / "run"))
    assert code == 0 and (tmp_path / "run" / NAME).is_file(), reply
    assert (out.parent / NAME).read_bytes() == (project.parent / NAME).read_bytes()
    accepted(out)
    (out.parent / NAME).unlink()  # a retry of the same edit completes what is there
    assert edit(project, out)[1]["status"] == "ALREADY_APPLIED"
    accepted(out)


def test_an_edit_does_not_replace_another_pattern_silently(project, tmp_path):
    out = tmp_path / "out" / "edited.json"
    out.parent.mkdir()
    (out.parent / NAME).write_bytes(b"of another Project")
    assert refused(edit(project, out))["code"] == "OUTPUT_EXISTS" and not out.exists()
    assert (out.parent / NAME).read_bytes() == b"of another Project"
    assert edit(project, out, "--overwrite")[0] == 0
    accepted(out)


@pytest.mark.parametrize("how", ["missing", "changed"])
def test_an_edit_names_a_broken_pattern(project, tmp_path, how):
    expected = break_pattern(project, how)
    error = refused(edit(project, tmp_path / "out.json"))
    assert error["code"] == "PROJECT_REJECTED"
    explains(error["problems"][0], expected, project)
    assert not (tmp_path / "out.json").exists()


def test_subpixel_field_files_are_pattern_files():
    field = {"file_name": "field.npy", "sha256": "0" * 64, "wavelength_nm": 532, "oversampling": [2, 2]}
    pattern = {"kind": "UNIFORM", "content": "PHASE_RAD", "value": "0", "subpixel_fields": [field]}
    document = {"components": [{"instance_id": "SLM", "modulator_pattern": pattern}, {"instance_id": "L"}]}
    assert pattern_files.references(document) == [("SLM", "field.npy", "0" * 64)]


@pytest.mark.parametrize("document", [
    [1], "text", {"components": 5}, {"components": [5]},
    *({"components": [{"instance_id": "SLM", "modulator_pattern": pattern}]} for pattern in (
        5, {"kind": "UNIFORM", "subpixel_fields": 5}, {"kind": "FILE", "file_name": "a.npy", "sha256": {}},
        {"kind": "FILE", "file_name": "x" * 300 + ".npy", "sha256": "0" * 64},
        {"kind": "FILE", "file_name": "project.json", "sha256": "0" * 64}))])
def test_a_malformed_document_is_the_engines_to_refuse(document, tmp_path):
    assert pattern_files.references(document) == []
    assert wc.check(document, tmp_path) == wc.check(document)


# ------------------------------------------------------------------------------------------------- studies

@pytest.mark.parametrize("options", [[], ["--workers", "2"], ["--evaluator", "session", "--keep-runs", "all"]])
def test_every_sweep_sample_has_the_pattern(project, tmp_path, options):
    out = tmp_path / "sweep"
    code, reply, err = invoke(sweep_parameters.main, [str(sweep_spec(project.parent)), "--out", str(out), *options])
    assert code == 0 and reply["status"] == "COMPLETED", (reply, err)
    assert reply["counts"]["by_outcome"]["ERROR"] == 0
    for sample in ("s0001", "s0002"):
        accepted(out / "samples" / sample / "project.json")
        assert (out / "samples" / sample / "run" / NAME).is_file()


def test_a_planned_study_runs_without_the_original_file(project, tmp_path):
    out = tmp_path / "sweep"
    invoke(sweep_parameters.main, [str(sweep_spec(project.parent)), "--out", str(out), "--plan-only"])
    (project.parent / NAME).unlink()
    code, reply, _ = invoke(study_tool.main, ["run", str(out)])
    assert code == 0 and reply["counts"]["by_outcome"]["ERROR"] == 0, reply


@pytest.mark.parametrize("how", ["missing", "changed"])
def test_a_sweep_without_a_result_is_no_success(project, tmp_path, how):
    good = (project.parent / NAME).read_bytes()
    expected = break_pattern(project, how)
    out, spec = tmp_path / "sweep", sweep_spec(project.parent)
    code, reply, _ = invoke(sweep_parameters.main, [str(spec), "--out", str(out)])
    assert code == 4 and reply["status"] == "NO_RESULT"
    assert reply["no_result"]["errors"] == {expected: 2}
    explains(reply["no_result"]["first"]["error"]["problems"][0], expected, project)
    assert wc.read_json(out / "summary.json")["status"] == "NO_RESULT"
    code, reply, _ = invoke(study_tool.main, ["aggregate", str(out)])
    assert code == 4 and reply["status"] == "NO_RESULT"
    (project.parent / NAME).write_bytes(good)
    code, reply, _ = invoke(sweep_parameters.main, [str(spec), "--out", str(out), "--resume"])
    assert code == 0 and reply["counts"]["by_outcome"]["ERROR"] == 0


def test_a_constrained_sweep_without_a_result_is_not_called_infeasible(project, tmp_path):
    break_pattern(project, "missing")
    spec = sweep_spec(project.parent, constraints=[{"outcome": ["PASS"]}])
    code, reply, _ = invoke(sweep_parameters.main, [str(spec), "--out", str(tmp_path / "sweep")])
    assert code == 4 and reply["status"] == "NO_RESULT" and reply["feasible"] == 0


def test_resume_runs_a_sample_an_older_plan_refused_for_its_pattern(project, tmp_path):
    """A study of an earlier kit: no patterns/ folder, and the Engine's refusal saved as the sample's record."""
    out, spec = tmp_path / "sweep", sweep_spec(project.parent)
    base = wc.read_json(project)
    sweep_parameters.run_sweep(wc.read_json(spec), out, base=base)
    assert store.read_record(out, "s0001")["error"]["code"] == "RUN_REFUSED"
    summary = sweep_parameters.run_sweep(wc.read_json(spec), out, base=base, base_path=project, resume=True)
    assert summary["status"] == "COMPLETED" and summary["counts"]["by_outcome"]["ERROR"] == 0


def test_candidates_of_different_folders_keep_their_own_pattern(project, tmp_path):
    """Two candidates bind different arrays under one file name; a third one's file is missing."""
    import numpy as np

    other, _ = tf.dmd_project(tmp_path / "other")
    np.save(other.parent / NAME, np.zeros((8, 16), dtype=np.uint8))
    document = wc.read_json(other)
    for component in document["components"]:
        if component.get("modulator_pattern"):
            component["modulator_pattern"]["sha256"] = wc.sha256_file(other.parent / NAME)
    write(other, document)
    broken, _ = tf.dmd_project(tmp_path / "broken", write_pattern=False)
    out = tmp_path / "candidates"
    for options in ([], ["--overwrite", "--evaluator", "session"]):
        code, reply, _ = invoke(study_tool.main, ["candidates", str(project), str(other), str(broken), "--out",
                                                  str(out), *options])
        assert code == 0 and reply["status"] == "COMPLETED", reply  # two of three have a result
        assert [row.get("error_code") for row in reply["rows"]] == [None, None, pattern_files.MISSING]
        for sample, source in (("s0001", project), ("s0002", other)):
            assert (out / "samples" / sample / NAME).read_bytes() == (source.parent / NAME).read_bytes()
        explains(store.read_record(out, "s0003")["error"]["problems"][0], pattern_files.MISSING, broken)
    code, reply, _ = invoke(study_tool.main, ["candidates", str(broken), "--out", str(tmp_path / "none")])
    assert code == 4 and reply["status"] == "NO_RESULT" and reply["exit_code"] == 4


def test_sensitivity_and_tolerance_find_the_pattern(project, tmp_path):
    steps = perturbed(project.parent, parameter={"steps": [1e-4]})
    flags = ["--no-plots", "--no-report"]
    code, reply, _ = invoke(sensitivity_analysis.main, [str(steps), "--out", str(tmp_path / "sens"), *flags])
    assert reply["counts"]["by_outcome"]["ERROR"] == 0, reply
    draws = perturbed(project.parent, seed=1, samples=2, parameter={
        "distribution": {"kind": "uniform", "low": -1e-4, "high": 1e-4}})
    code, reply, err = invoke(tolerance_study.main, [str(draws), "--out", str(tmp_path / "tol"), *flags])
    assert not err, err
    assert reply["counts"]["by_outcome"]["ERROR"] == 0, reply
    expected = break_pattern(project, "missing")
    error = refused(invoke(tolerance_study.main, [str(draws), "--out", str(tmp_path / "no"), *flags]))
    assert not (tmp_path / "no").exists()
    explains(error["problems"][0], expected, project)


def with_a_dmd(document, folder, position_mm):
    """``document`` as a Project file in ``folder`` with the DMD of ``dmd_project`` where the light does not reach it."""
    dmd = wc.read_json(tf.dmd_project(folder)[0])
    (part,) = [c for c in dmd["components"] if c.get("modulator_pattern")]
    part["nominal_pose"]["position_mm"] = position_mm
    document["components"].append(part)
    document["optical_models"] += dmd["optical_models"]
    return write(folder / "project.json", document)


@pytest.mark.parametrize("evaluator", ["run_project", "session"])
def test_compensated_samples_and_their_interventions_find_the_pattern(tmp_path, evaluator):
    spec = wc.read_json(tf.ROOT / "cases/expansion-focus/studies/tolerance_expander_refocus.json")
    project = with_a_dmd(sensitivity_analysis.resolve_base(spec)[0], tmp_path / "in", [0.0, 500.0, 0.0])
    spec.update(samples=1, max_evaluations=2, base_project="project.json")
    del spec["design"]
    if evaluator == "session":  # a locked focus: every reading is made in memory, without a sample folder
        plan = spec["compensation"]
        del plan["objective"]
        plan.update(components=[{"target": "spot_radius", "use": "focus", "operator": "<", "threshold": 0.1}],
                    conditions=[{"name": "near", "distance_mm": 100, "ops": []}], focus_offsets_mm=[-0.1, 0, 0.1])
    summary = tolerance_study.run_tolerance(spec, tmp_path / "tol", spec_dir=project.parent, plots=False,
                                            report=False, evaluator=evaluator)
    assert summary["rows"][0]["compensation:state"] == "SOLVED", summary["rows"][0]
    interventions.run_interventions({"groups": {"axial": ["L2_axial"]}}, tmp_path / "tol", tmp_path / "again")
    assert [store.read_record(tmp_path / "again", sample)["error"] for sample in ("s0000", "i0001")] == [None, None]


# ------------------------------------------------------------------------------------------------- other commands

def test_field_points_writes_a_usable_evaluated_project(tmp_path):
    parts = [fx.source(), fx.component("IRIS", "iris", 0, role="aperture"), fx.component("L", "lens", 3)]
    document = fx.project(parts, [fx.stop_model("iris", "2", "6"), fx.thin_lens_model("lens", "10", "8", "9")],
                          [fx.observation("sensor", 13, radius=4)])
    document["environment"]["pressure_pa"] = "0"
    document["observations"][0]["absorbing"] = True
    project = with_a_dmd(document, tmp_path / "in", [0.0, 0.0, 100.0])  # behind the sensor
    out = tmp_path / "fields"
    code, reply, err = invoke(field_points.main, [str(project), "--plane", "sensor", "--angles-deg", "0,2", "--out",
                                                  str(out)])
    assert code == 0, (reply, err)
    accepted(out / "evaluated-project.json")
    code, reply, err = invoke(field_points.main, [
        str(project), "--plane", "sensor", "--image-heights-mm", "0,1", "--objective", "IRIS,L",
        "--focus-distances-mm", "1000", "--focus-range-mm=-0.1,2", "--focus-rings", "8", "--focus-shifts-mm", "auto",
        "--out", str(tmp_path / "focus")])
    assert code == 0, (reply, err)
    accepted(tmp_path / "focus" / "focus-states" / "0000" / "project.json")
    expected = break_pattern(project, "changed")
    error = refused(invoke(field_points.main, [str(project), "--plane", "sensor", "--angles-deg", "0", "--out",
                                               str(tmp_path / "no")]))
    explains(error["problems"][0], expected, project)


def test_an_architecture_trial_keeps_the_donors_pattern(tmp_path):
    parts = [fx.source(), fx.component("L1", "L1", 0)]
    donor = fx.project(parts, [fx.biconvex()], [fx.observation("image", 50)])
    project = with_a_dmd(donor, tmp_path / "in", [0.0, 500.0, 0.0])
    spec = {"project": "project.json", "source_id": parts[0]["instance_id"], "components": ["L1"], "plane": "image",
            "wavelength_nm": 587.5618,
            "mutations": [{"op": "split", "model_id": "L1", "new_id": "L1B", "gap_mm": 0.5, "fraction": 0.5}],
            "recovery": {"max_evaluations": 3, "efl_mm": {"goal": 45, "tolerance": 0.001},
                         "radii": [{"model_id": "L1", "surface_id": "S1", "bounds_mm": [20, 90]}]}}
    out = tmp_path / "trial"
    result = architecture.run(spec, out, spec_dir=project.parent)
    assert result["trace"]["error"] is None
    accepted(out / "origin.json")
    accepted(out / "trial" / "project.json")

def test_optimize_evaluates_and_writes_a_usable_best_project(project, tmp_path):
    target = wc.read_json(project)["targets"][0]
    spec = write(project.parent / "optimize.json", {
        "project": "project.json",
        "variables": [{"name": "power", "unit": "W", "bounds": [0.0005, 0.002], "ops": POWER}],
        "objectives": [{"name": "value", "source": {"target": target["target_id"]}, "goal": 0, "scale": 1}],
        "solver": {"max_evaluations": 4, "workers": 2}})
    out = tmp_path / "opt"
    result = optimize.run(spec, out)
    assert result["best"] is not None, result["termination"]
    accepted(out / "best-project.json")
    again = optimize.run(out / "spec.json", tmp_path / "again")  # the spec as run is complete
    assert again["best"] is not None
    expected = break_pattern(project, "missing")
    with pytest.raises(wc.WorkflowError) as caught:
        optimize.run(spec, tmp_path / "no")
    explains(caught.value.details["problems"][0], expected, project)


@requires_ocp
def test_a_cad_part_added_to_a_bench_keeps_its_pattern(project, tmp_path):
    out = tmp_path / "out" / "bench.json"
    out.parent.mkdir()
    code, reply, err = invoke(cad_tool.main, ["import", str(DATA / "ring_mount.step"), "--into", str(project),
                                              "--position", "0,500,0", "--out", str(out)])
    assert code == 0 and reply["engine_check"] == "FULL", err
    accepted(out)
