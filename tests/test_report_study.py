"""A report must not combine a sample, its saved run and evidence for different Projects."""

import shutil

import pytest

from os_optics_kit import build_report as br, study, study_tool as st, workflow_common as wc
from tests.workflow_fixtures import ENGINE_MISSING, HAS_ENGINE, expander

pytestmark = pytest.mark.skipif(not HAS_ENGINE, reason=ENGINE_MISSING)


@pytest.fixture(scope="module")
def candidates(tmp_path_factory):
    root = tmp_path_factory.mktemp("candidates")
    st.run_candidates([("A", expander(), "a.json"), ("B", expander(f2=160.), "b.json")], root)
    return root


@pytest.fixture
def archive(candidates, tmp_path):
    return shutil.copytree(candidates, tmp_path / "study")


def index(root):
    name = "samples/s0001/project.json"
    row = dict(id="one", subject="s0001", project=name, project_sha256=wc.sha256_file(root / name),
               metric="throughput", stage="independent", grid="32x32", status="MISSING", access="external",
               value="", unit="", sources="", sha256="")
    file = root / "index.csv"
    wc.write_csv(file, [row], list(row))
    return file


def test_checked_run_without_evaluating(archive, monkeypatch):
    import os_optics.local as local

    monkeypatch.setattr(local, "run_optical_project", lambda *a, **k: pytest.fail("must not rerun"))
    report = br.build_report([archive], evidence=index(archive))
    assert report["evidence"]["counts"]["missing"] == 1
    assert [s["verification"] for s in report["section"]["samples"]] == ["SAVED_RUN"] * 2


@pytest.mark.parametrize("change_record", [False, True])
def test_replacing_project_and_rehashing_evidence_fails(archive, change_record):
    sample = archive / "samples" / "s0001"
    project = sample / "project.json"
    shutil.copyfile(archive / "samples" / "s0002" / "project.json", project)
    if change_record:
        record = wc.read_json(sample / "sample.json")
        record["project_file_sha256"] = wc.sha256_file(project)
        wc.write_json(sample / "sample.json", record)
    with pytest.raises(wc.WorkflowError, match="Project") as error:
        br.build_report([archive], evidence=index(archive))
    assert error.value.code == "STUDY_IDENTITY"
    assert not (archive / "report").exists()


@pytest.mark.parametrize("change", ["outcome", "assessment", "value", "both", "labels", "run_dir", "extra"])
def test_disagreeing_sample_and_summary_fail(archive, change):
    path = archive / "samples" / "s0001" / "sample.json"
    record = wc.read_json(path)
    row = wc.read_json(archive / "summary.json")["rows"][0]
    assert row["outcome"] == "PASS"
    if change == "outcome":
        record["outcome"] = "FAIL"
    elif change == "assessment":
        record["targets"][0].update(value=999, assessment="UNMET")
        record["outcome"] = "FAIL"
    elif change == "labels":
        record["parameters"]["candidate"]["value"] = 2
    elif change == "run_dir":
        record["run_dir"] = "samples/s0002/run"
    elif change == "extra":
        record["targets"] *= 2
    else:
        record["targets"][0]["value"] = 999
    wc.write_json(path, record)
    if change == "both":
        # A new summary can agree with a damaged sample and still contradict the saved run.
        study.aggregate_generic(archive)
    with pytest.raises(wc.WorkflowError, match="saved run" if change == "both" else "s0001") as error:
        br.build_report([archive])
    assert error.value.code == "STUDY_IDENTITY"


def test_replaced_with_other_valid_run(archive):
    first = archive / "samples" / "s0001" / "run"
    first.rename(first.with_name("original"))
    shutil.copytree(archive / "samples" / "s0002" / "run", first)
    with pytest.raises(wc.WorkflowError, match="saved run"):
        br.build_report([archive])


def transformed(request, sample_dir, limits):
    if request["sample_id"] == "unknown":
        return wc.error_record("condition", "NO_DATA", [])
    return study.run_project({**request, "project": expander(f2=160.)}, sample_dir, limits)


def test_custom_study_without_normalized_can_transform_project(tmp_path):
    header = study.study_header("temperature", parameters=[{"name": "temperature", "unit": "degC"}])
    requests = [study.make_request(sid, expander(), labels={"parameters": {
        "temperature": {"value": temp, "unit": "degC"}}}) for sid, temp in [("hot", 40), ("unknown", 100)]]
    study.plan_study(tmp_path, header, requests)
    study.execute_study(tmp_path, evaluator=transformed)
    study.aggregate_generic(tmp_path)
    section = br.build_report([tmp_path])["section"]
    assert section["parameters"] == header["parameters"]
    assert [s["verification"] for s in section["samples"]] == ["SAVED_RUN", "RECORD_ONLY"]
    assert "temperature=40 degC" in (tmp_path / "report" / "report.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("keep,scope", [("all", "SESSION_ATTACHMENT"), ("none", "RECORD_ONLY")])
def test_kept_session_is_a_separate_result(tmp_path, keep, scope):
    st.run_candidates([("A", expander(), "a.json")], tmp_path, evaluator="session", keep_runs=keep)
    assert br.build_report([tmp_path])["section"]["samples"][0]["verification"] == scope


@pytest.mark.parametrize("change", ["value", "execution", "table", "omitted", "missing_run"])
def test_inconsistent_counts_population_and_artifacts_fail(archive, change):
    summary = wc.read_json(archive / "summary.json")
    if change == "value":
        summary["counts"]["pass_fraction"]["value"] = 22.
    elif change == "execution":
        summary["counts"]["by_execution"] = {"COMPLETED": 55}
    elif change == "missing_run":
        manifest = archive / "samples" / "s0001" / "run" / "manifest.json"
        manifest.rename(manifest.with_suffix(".old"))
    else:
        rows = summary["rows"][:-1]
        wc.write_csv(archive / "table.csv", rows, summary["columns"])
        if change == "omitted":
            summary.update(rows=rows, counts=study.counts(rows))
    wc.write_json(archive / "summary.json", summary)
    with pytest.raises(wc.WorkflowError) as error:
        br.build_report([archive])
    assert error.value.code == ("STUDY_COUNTS" if change in ("execution", "value") else "STUDY_IDENTITY")


def test_unexecuted_record_cannot_adopt_leftover_project(archive):
    sample = archive / "samples" / "s0001" / "sample.json"
    sample.rename(sample.with_suffix(".old"))
    study.aggregate_generic(archive)
    report = br.build_report([archive])
    assert report["section"]["samples"][0]["verification"] == "NOT_RUN"
    assert not any(a["role"].endswith("s0001") for a in report["artifacts"])
    with pytest.raises(wc.WorkflowError, match="subject"):
        br.build_report([archive], evidence=index(archive))


def test_tolerance_nominal_is_outside_denominator(tmp_path):
    from os_optics_kit import tolerance_study as ts
    from tests.test_study_tools import TOLERANCE_SPEC

    ts.run_tolerance({**TOLERANCE_SPEC, "samples": 2}, tmp_path, base=expander(), plots=False, report=False)
    report = br.build_report([tmp_path])
    assert report["section"]["counts"]["requested"] == 2
    assert [r["sample_id"] for r in report["section"]["samples"]] == ["s0001", "s0002"]


def grouped_study(root, *, run_directory):
    labels = {"physical_sha256": wc.canonical_digest({"offset_mm": 0.01})}
    request = study.make_request("part", expander(), labels=labels, outputs={"run_directory": run_directory})
    study.plan_study(root, study.study_header("assembly"), [request])
    study.execute_study(root)
    study.aggregate_generic(root)
    return root / "samples" / "part" / "sample.json"


def test_missing_binding_never_created_by_report(tmp_path):
    path = grouped_study(tmp_path, run_directory=True)
    record = wc.read_json(path)
    record.pop("result_binding_sha256", None)  # legacy archive
    wc.write_json(path, record)
    report = br.build_report([tmp_path])
    sample = report["section"]["samples"][0]
    assert sample["verification"] == "SAVED_RUN"
    assert sample["result_binding"] == {"status": "MISSING", "sha256": None}
    assert report["diagnostics"]["warnings"]["RESULT_BINDING_MISSING"] == 1
    assert "binding MISSING" in (tmp_path / "report" / "report.md").read_text(encoding="utf-8")
    assert wc.read_json(path) == record


def test_binding_protects_record_even_without_run(tmp_path):
    pytest.importorskip("os_optics_kit.study.result_binding")
    path = grouped_study(tmp_path, run_directory=False)
    record = wc.read_json(path)
    report = br.build_report([tmp_path])
    sample = report["section"]["samples"][0]
    assert sample["verification"] == "RECORD_ONLY"
    assert sample["result_binding"] == {"status": "VERIFIED", "sha256": record["result_binding_sha256"]}
    assert "binding VERIFIED" in (tmp_path / "report" / "report.md").read_text(encoding="utf-8")
    record["targets"][0]["value"] = 999
    wc.write_json(path, record)
    study.aggregate_generic(tmp_path)
    with pytest.raises(wc.WorkflowError) as error:
        br.build_report([tmp_path])
    assert error.value.code == "STUDY_UNVERIFIED"


def test_pre_diagnostics_archive_verifies_existing_fields_without_upgrading(archive):
    summary = wc.read_json(archive / "summary.json")
    added = {"state", "refused", "observation_power_states"}
    added.update(key for key in summary["columns"] if key.endswith(":issue_codes"))
    summary["columns"] = [key for key in summary["columns"] if key not in added]
    for row in summary["rows"]:
        for key in added:
            row.pop(key, None)
        path = archive / "samples" / row["sample_id"] / "sample.json"
        record = wc.read_json(path)
        record.pop("observation_power_states")
        wc.write_json(path, record)
    wc.write_csv(archive / "table.csv", summary["rows"], summary["columns"])
    wc.write_json(archive / "summary.json", summary)
    before = path.read_bytes()
    report = br.build_report([archive], evidence=index(archive))
    assert [s["verification"] for s in report["section"]["samples"]] == ["SAVED_RUN"] * 2
    assert path.read_bytes() == before

    # The older record kept this fact, so it must agree with the saved run.
    record["targets"][0]["observation_power_state"] = "NOT_COMPUTED"
    wc.write_json(path, record)
    with pytest.raises(wc.WorkflowError, match="saved run and sample differ at targets"):
        br.build_report([archive])


def test_reaggregated_pre_diagnostics_archive_can_be_reported(archive):
    """Records from Kit 0.9.0 have no plane states; the current aggregation still writes its own columns."""
    for sample in (archive / "samples").iterdir():
        record = wc.read_json(sample / "sample.json")
        record.pop("observation_power_states")
        wc.write_json(sample / "sample.json", record)
    study.aggregate_generic(archive)
    assert "state" in wc.read_json(archive / "summary.json")["columns"]
    report = br.build_report([archive], evidence=index(archive))
    assert [s["verification"] for s in report["section"]["samples"]] == ["SAVED_RUN"] * 2

    # The record still has the target-level fact, so it must agree with the saved run.
    record["targets"][0]["observation_power_state"] = "NOT_COMPUTED"
    wc.write_json(sample / "sample.json", record)
    study.aggregate_generic(archive)
    with pytest.raises(wc.WorkflowError, match="saved run and sample differ at targets"):
        br.build_report([archive])


@pytest.mark.parametrize("key", ["state", "refused", "observation_power_states", "target:spot_radius:issue_codes"])
def test_missing_diagnostic_in_current_summary_is_not_legacy(archive, key):
    summary = wc.read_json(archive / "summary.json")
    del summary["rows"][0][key]
    wc.write_csv(archive / "table.csv", summary["rows"], summary["columns"])
    wc.write_json(archive / "summary.json", summary)
    with pytest.raises(wc.WorkflowError, match="summary and sample differ"):
        br.build_report([archive])


def test_changed_plane_states_must_match_saved_run(archive):
    path = archive / "samples" / "s0001" / "sample.json"
    record = wc.read_json(path)
    record["observation_power_states"] = {}
    wc.write_json(path, record)
    study.aggregate_generic(archive)
    with pytest.raises(wc.WorkflowError, match="saved run and sample differ at observation_power_states"):
        br.build_report([archive])


def test_current_header_cannot_hide_diagnostics(archive):
    summary = wc.read_json(archive / "summary.json")
    summary["columns"].remove("target:spot_radius:issue_codes")
    wc.write_csv(archive / "table.csv", summary["rows"], summary["columns"])
    wc.write_json(archive / "summary.json", summary)
    with pytest.raises(wc.WorkflowError, match="table columns"):
        br.build_report([archive])


@pytest.mark.parametrize("state", ["FAILED", "CANCELLED", "NOT_RUN", "REFUSED"])
def test_job_failure_cannot_claim_a_saved_pass_after_reaggregation(archive, state):
    path = archive / "samples" / "s0001" / "sample.json"
    record = wc.read_json(path)
    assert record["outcome"] == "PASS"
    wc.write_json(path, {**record, "state": state})
    study.aggregate_generic(archive)
    with pytest.raises(wc.WorkflowError, match="s0001") as error:
        br.build_report([archive], evidence=index(archive))
    assert error.value.code == "STUDY_IDENTITY"


def test_planner_refusal_cannot_adopt_another_valid_run(tmp_path):
    requests = [study.make_request("good", expander()),
                study.make_request("refused", None, refusal={"stage": "plan", "code": "NO_DESIGN"})]
    study.plan_study(tmp_path, study.study_header("demo"), requests)
    study.execute_study(tmp_path)
    study.aggregate_generic(tmp_path)
    section = br.build_report([tmp_path])["section"]
    assert [(s["state"], s["outcome"]) for s in section["samples"]] == [("COMPLETED", "PASS"), ("REFUSED", "ERROR")]
    source = tmp_path / "samples/good"
    dest = tmp_path / "samples/refused"
    refused = wc.read_json(dest / "sample.json")
    record = wc.read_json(source / "sample.json")
    record.update(sample_id="refused", evaluator=None, request_hash=refused["request_hash"],
                  sample_dir="samples/refused", project_file="samples/refused/project.json", run_dir="samples/refused/run")
    shutil.copytree(source / "run", dest / "run")
    shutil.copyfile(source / "project.json", dest / "project.json")
    wc.write_json(dest / "sample.json", record)
    study.aggregate_generic(tmp_path)
    with pytest.raises(wc.WorkflowError, match="planned refusal"):
        br.build_report([tmp_path])


def test_stopped_request_has_no_evidence_even_if_a_project_survived(tmp_path):
    requests = [study.make_request("a", expander()), study.make_request("b", expander())]
    study.plan_study(tmp_path, study.study_header("demo"), requests)
    study.execute_study(tmp_path, stop_on=["PASS"])
    study.aggregate_generic(tmp_path)
    samples = br.build_report([tmp_path])["section"]["samples"]
    assert samples[1]["state"] == "NOT_RUN" and samples[1]["error"]["code"] == "STOPPED"
    project = wc.write_json(tmp_path / "samples/b/project.json", expander())
    path = project.parent / "sample.json"
    record = wc.read_json(path)
    record.update(project_file="samples/b/project.json", project_file_sha256=wc.sha256_file(project))
    wc.write_json(path, record)
    with pytest.raises(wc.WorkflowError, match="unexecuted sample"):
        br.build_report([tmp_path])


def test_cancelled_solve_keeps_its_completed_as_built_measurement(tmp_path):
    def interrupted(request, folder, limits):
        record = study.run_project(request, folder, limits)
        record.update(state="CANCELLED", result_stage="as_built", compensation={"reason": {"code": "RUN_STOPPED"}})
        return record

    request = study.make_request("a", expander(), labels={"compensation_plan": {"max_evaluations": 2}})
    study.plan_study(tmp_path, study.study_header("demo"), [request])
    study.execute_study(tmp_path, evaluator=interrupted)
    study.aggregate_generic(tmp_path)
    sample = br.build_report([tmp_path])["section"]["samples"][0]
    assert (sample["state"], sample["outcome"], sample["verification"]) == ("CANCELLED", "PASS", "SAVED_RUN")
