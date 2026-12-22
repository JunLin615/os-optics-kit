"""A valid sample record alone does not establish the integrity or origin of a saved Engine run."""

from pathlib import Path
import shutil

import pytest

from os_optics_kit import study_tool, workflow_common as wc
from os_optics_kit.study import evaluators, execute_study, make_request, plan_study, store, study_header
from tests.test_study import FAKE, header
from tests.workflow_fixtures import expander, invoke, requires_engine


def test_changed_saved_request_refused_even_for_a_cached_result(tmp_path):
    plan_study(tmp_path, header(), [make_request("a", {"x": 1})])
    execute_study(tmp_path, evaluator=FAKE)
    journal = store.read_journal(tmp_path)
    wc.write_json(store.request_path(tmp_path, "a"), make_request("a", {"x": 2}))
    with pytest.raises(wc.WorkflowError) as error:
        execute_study(tmp_path, evaluator=FAKE, resume=True)
    assert error.value.code == "PLAN_INVALID"
    assert store.read_journal(tmp_path) == journal


def _plan(folder):
    requests = [make_request("a", expander()), make_request("b", expander(f2=160.0))]
    plan_study(folder, study_header("test.study"), requests)
    execute_study(folder)
    return requests


@requires_engine
def test_resume_verifies_intact_records_and_reruns_only_corrupt_artifacts(tmp_path, monkeypatch):
    _plan(tmp_path)
    sample = store.sample_path(tmp_path, "a")
    original = sample.read_bytes()
    run = sample.parent / "run"
    wc.read_saved_run(run, require_integrity=True)
    code, report, err = invoke(study_tool.main, ["run", str(tmp_path), "--resume"])
    assert code == 0, err
    assert (report["execution"]["ran"], report["execution"]["reused"]) == (0, 2)
    result = run / "simulation_result.json"
    result.write_bytes(result.read_bytes() + b" ")
    with pytest.raises(wc.WorkflowError) as error:
        wc.read_saved_run(run, require_integrity=True)
    assert error.value.code == "RUN_INTEGRITY_FAILED"
    assert sample.read_bytes() == original
    assert study_tool.status(tmp_path)["to_run_on_resume"]["shown"] == ["a"]
    checked = []
    read = wc.read_saved_run

    def verify(path, *args, **kwargs):
        checked.append((Path(path).parent.name, kwargs.get("require_integrity")))
        return read(path, *args, **kwargs)

    monkeypatch.setattr(wc, "read_saved_run", verify)
    code, report, err = invoke(study_tool.main, ["run", str(tmp_path), "--resume", "--workers", "auto"])
    assert code == 0, err
    assert (report["execution"]["ran"], report["execution"]["reused"]) == (1, 1)
    assert checked == [("a", True), ("b", True)]
    assert store.read_record(tmp_path, "a")["attempts"] == 2
    read(run, require_integrity=True)


@requires_engine
@pytest.mark.parametrize("interrupted", [True, False])
def test_another_valid_run_is_not_adopted(tmp_path, interrupted):
    requests = _plan(tmp_path)
    sample = store.sample_path(tmp_path, "a")
    first = store.read_record(tmp_path, "a")
    run = sample.parent / "run"
    shutil.rmtree(run)
    shutil.copytree(store.sample_dir(tmp_path, "b") / "run", run)
    wc.read_saved_run(run, require_integrity=True)
    if interrupted:
        sample.unlink()
        store.write_attempt(tmp_path, "a", requests[0]["request_hash"], 1, evaluator=evaluators.DEFAULT_EVALUATOR)
    summary = execute_study(tmp_path, resume=True)
    assert (summary.reused, summary.recovered, summary.ran) == (1, 0, 1)
    assert store.read_record(tmp_path, "a")["identity"] == first["identity"]


@requires_engine
@pytest.mark.parametrize("damage", ["missing", "replaced", "bytes", "interrupted"])
def test_outer_project_must_match_the_request_and_surviving_record(tmp_path, damage):
    requests = _plan(tmp_path)
    folder = store.sample_dir(tmp_path, "a")
    project = folder / "project.json"
    if damage == "missing":
        project.unlink()
    elif damage == "bytes":
        project.write_bytes(project.read_bytes() + b" ")
    else:
        shutil.copyfile(store.sample_dir(tmp_path, "b") / "project.json", project)
    if damage == "interrupted":
        store.sample_path(tmp_path, "a").unlink()
        store.write_attempt(tmp_path, "a", requests[0]["request_hash"], 1, evaluator=evaluators.DEFAULT_EVALUATOR)
    wc.read_saved_run(folder / "run", require_integrity=True)  # unchanged and valid by itself
    summary = execute_study(tmp_path, resume=True)
    assert (summary.reused, summary.recovered, summary.ran) == (1, 0, 1)
    assert wc.read_json(project) == requests[0]["project"]
    assert store.read_record(tmp_path, "a")["project_file_sha256"] == wc.sha256_file(project)


@requires_engine
def test_compensated_run_must_verify_as_well_as_the_as_built_run(tmp_path):
    from os_optics_kit import tolerance_study
    from tests.test_tolerance_compensation import REFOCUS

    spec = {**wc.read_json(REFOCUS), "samples": 2, "max_evaluations": 3}
    folder = tmp_path / "compensated"
    tolerance_study.run_tolerance(spec, folder, spec_dir=REFOCUS.parent, plots=False, report=False)
    run = store.sample_dir(folder, "s0001") / "compensated" / "run"
    (run / "simulation_result.json").unlink()
    summary = execute_study(folder, resume=True)
    assert (summary.ran, summary.reused) == (1, 2)
    wc.read_saved_run(run, require_integrity=True)


@requires_engine
def test_explicit_no_run_and_planner_refusals_are_reusable(tmp_path):
    plan_study(tmp_path, study_header("test.study"), [
        make_request("a", expander(), outputs={"run_directory": False}),
        make_request("b", None, refusal={"stage": "edit", "code": "EDIT_REFUSED"}),
        make_request("c", {"invalid": True}),
    ])
    execute_study(tmp_path)
    assert all(not (store.sample_dir(tmp_path, key) / "run").exists() for key in "abc")
    summary = execute_study(tmp_path, resume=True)
    assert (summary.ran, summary.reused) == (0, 3)
