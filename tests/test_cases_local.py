"""Private copies of a registered case, including a real RMS/centroid tradeoff."""

from importlib.util import find_spec
import json
from pathlib import Path
import shutil

import pytest

from os_optics_kit import build_report, cases, workflow_common as wc

CASE = "achromatic-imaging"


@pytest.fixture
def local(tmp_path):
    dest = tmp_path / "独立 核查"
    return shutil.copytree(Path(__file__).resolve().parents[1] / "cases" / CASE, dest)


def test_diagnose_a_changed_copy_before_running(local, monkeypatch):
    monkeypatch.setattr(cases, "run_project", lambda *a, **k: pytest.fail("invalid input must not run"))
    with pytest.raises(cases.CaseError, match="outside"):
        cases.verify([], local=local, out=local / "results")
    with pytest.raises(cases.CaseError, match="fresh"):
        cases.verify([], local=local, update_expected=True)
    with pytest.raises(cases.CaseError, match="prediction"):
        cases.verify([], local=local, candidate="alone.json")
    project = wc.read_json(local / "project.json")
    project["observations"][0]["pose"]["position_mm"][0] += 1
    (local / "project.json").write_text(cases.normalized_json(project), encoding="utf-8", newline="\n")
    with pytest.raises(cases.CaseError, match="project_sha256"):
        cases.verify([], local=local)


def test_failed_baseline_never_starts_candidate(local, tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        return 65, {"status": "REFUSED", "problems": [{"code": "PROJECT_INVALID"}]}, "refused"

    monkeypatch.setattr(cases, "run_project", refuse)
    candidate = local / "project.json"
    result = cases.verify([], local=local, out=tmp_path / "out", candidate=candidate, prediction=local / "CASE.md")
    entry = result["cases"][0]
    assert entry["engine_exit"] == 65
    assert entry["error"]["problems"][0]["code"] == "PROJECT_INVALID"
    assert entry["candidate"]["decision"] == "NOT_RUN"
    assert not (tmp_path / "out" / CASE / "candidate").exists()


@pytest.mark.parametrize("field, reproduced", [("engine_input_hash", True), ("project_hash", False)])
def test_only_another_input_hash_is_noted_as_a_reproduced_design(local, tmp_path, monkeypatch, field, reproduced):
    recorded, expected = wc.read_json(local / "images.json")["run"], wc.read_json(local / "expected.json")
    hashes = {key: recorded[key] for key in ("project_hash", "engine_input_hash")} | {field: "0" * 64}
    manifest = {"project": {"project_hash": {"digest": hashes["project_hash"]}},
                "engine_run": {"input_hash": {"digest": hashes["engine_input_hash"]}}}

    def run(project, run_dir, *args, **kwargs):
        run_dir.mkdir()
        wc.write_json(run_dir / "manifest.json", manifest)
        return 0, {"status": "PASS"}, ""

    monkeypatch.setattr(cases, "run_project", run)
    monkeypatch.setattr(cases, "actual_outcome", lambda summary: {**expected, "run_status": "PASS"})
    entry = cases.verify_case(CASE, tmp_path / "out", {}, local=local)
    assert entry["baseline_checks"] == {"outcome": "MATCH", "image_run": "MISMATCH"}
    assert ("note" in entry) is reproduced


@pytest.mark.skipif(find_spec("os_optics") is None, reason="needs a native baseline")
def test_another_image_run_blocks_candidate_even_when_all_assessments_match(local, tmp_path):
    images = wc.read_json(local / "images.json")
    images["run"]["engine_input_hash"] = "0" * 64
    (local / "images.json").write_text(cases.normalized_json(images), encoding="utf-8", newline="\n")
    original = wc.sha256_file(local / "images.json")
    out = tmp_path / "review"
    result = cases.verify([], local=local, out=out, candidate=local / "project.json", prediction=local / "CASE.md")
    entry = result["cases"][0]
    assert entry["baseline_checks"] == {"outcome": "MATCH", "image_run": "MISMATCH"}
    assert entry["actual"] == entry["expected"]
    assert "the design is reproduced" in entry["note"]
    assert result["status"] == entry["baseline_result"] == entry["result"] == "MISMATCH"
    assert [diff["field"] for diff in entry["differences"]] == ["images.run.engine_input_hash"]
    assert entry["candidate"] == {"decision": "NOT_RUN", "reason": "BASELINE_NOT_REPRODUCED"}
    assert not (out / CASE / "candidate").exists()
    assert wc.sha256_file(local / "images.json") == original


@pytest.mark.skipif(find_spec("os_optics") is None, reason="runs native Projects and snapshots")
def test_a_better_local_rms_cannot_overwrite_a_failed_centroid(local, tmp_path, monkeypatch, capsys):
    # This test exercises candidate review under the installed Engine, including development builds
    # with a new input schema. Render actual views in a disposable copy. Never repin a shipped image
    # or update an expected target. The library's release verification still checks the original files.
    checkout = tmp_path / "checkout"
    root = checkout / "cases"
    root.mkdir(parents=True)
    shutil.copyfile(Path(__file__).resolve().parents[1] / "pyproject.toml", checkout / "pyproject.toml")
    working = shutil.copytree(local, root / CASE)
    cases.render_case_images(CASE, root=root)
    for file in ("project.json", "expected.json", "CASE.md"):
        assert (working / file).read_bytes() == (local / file).read_bytes()
    local = shutil.copytree(working, tmp_path / "已渲染 副本")
    out = tmp_path / "实验 记录"
    candidate = wc.read_json(local / "project.json")
    position = candidate["observations"][0]["pose"]["position_mm"]
    position[0] += 0.02
    position[1] += 0.15
    proposed = wc.write_json(tmp_path / "改型.json", candidate)
    prediction = tmp_path / "预测.txt"
    prediction.write_text("Lower F-line RMS on the shifted plane.", encoding="utf-8")
    baseline_sha = wc.sha256_file(local / "project.json")
    run = cases.run_project

    def check_order(project, destination, *args, **kwargs):
        if project.parent.name == "candidate":
            assert (project.parent / "prediction.txt").read_bytes() == prediction.read_bytes()
            assert project.read_bytes() == proposed.read_bytes()
        return run(project, destination, *args, **kwargs)

    monkeypatch.setattr(cases, "run_project", check_order)
    monkeypatch.setenv("OS_OPTICS_KIT_ROOT", str(tmp_path / "no-checkout-or-skills"))
    code = cases.main(["verify", "--local", str(local), "--out", str(out), "--candidate", str(proposed),
                       "--prediction", str(prediction)])
    captured = capsys.readouterr()
    assert code == 1, captured.err + captured.out
    entry = json.loads(captured.out)["cases"][0]
    assert entry["baseline_result"] == "MATCH"
    assert entry["baseline_checks"] == {"outcome": "MATCH", "image_run": "MATCH"}
    review = entry["candidate"]
    assert review["engine_exit"] != 0
    assert review["decision"] == "KEEP_BASELINE" and review["reason"] == "REQUIREMENTS_NOT_MET"
    assert review["prediction_sha256"] == wc.sha256_file(prediction)
    assert review["project_sha256"] == wc.sha256_file(proposed)
    assert entry["project_sha256"] == wc.sha256_file(local / "project.json") == baseline_sha
    targets = {t["id"]: t for t in review["targets"]}
    before = {t["id"]: t for t in entry["targets"]}
    assert targets["pupil_spot_F"]["value"] < before["pupil_spot_F"]["value"]
    assert targets["centroid_u"]["assessment"] == "UNMET"
    assert review["identity"]["project_hash"] != entry["identity"]["project_hash"]

    index = tmp_path / "observations.csv"
    source = wc.write_json(tmp_path / "measured.json", before["pupil_spot_F"])
    row = dict(id="F", subject=CASE, project=(local / "project.json").relative_to(tmp_path).as_posix(),
               project_sha256=baseline_sha, stage="baseline", grid="8x16", metric="pupil_spot_F",
               value=before["pupil_spot_F"]["value"], unit="mm", status="MEASURED", access="engine",
               sources=source.name, sha256=wc.sha256_file(source))
    wc.write_csv(index, [row], list(row))
    report = build_report.build_report([entry["run"]], evidence=index, out_dir=tmp_path / "report")
    assert report["evidence"]["counts"]["items"] == 1
    row.update(project=proposed.name, project_sha256=review["project_sha256"])
    wc.write_csv(index, [row], list(row))
    with pytest.raises(wc.WorkflowError, match="project bytes"):
        build_report.build_report([entry["run"]], evidence=index, out_dir=tmp_path / "other")


@pytest.mark.parametrize("change,decision", [("none", "REVIEW"), ("targets", "KEEP_BASELINE"),
                                               ("threshold", "KEEP_BASELINE"), ("defaults", "REVIEW"),
                                               ("prediction", "KEEP_BASELINE"), ("partial", "KEEP_BASELINE")])
def test_review_requires_the_frozen_proposal_and_same_targets(local, tmp_path, monkeypatch, change, decision):
    baseline = wc.read_json(local / "project.json")
    wc.write_json(tmp_path / "run/project.json", baseline)
    if change == "defaults":
        del baseline["targets"][0]["parameters"]
        wc.write_json(local / "project.json", baseline)

    def simulate(project, destination, *args, **kwargs):
        document = wc.read_json(project)
        document["targets"][0].setdefault("parameters", [])
        if change == "threshold":
            document["targets"][0]["maximum"] *= 2
        if change == "targets":
            document["targets"] = document["targets"][:-1]
        if change == "prediction":
            (project.parent / "prediction.txt").write_text("changed", encoding="utf-8")
        wc.write_json(destination / "project.json", document)
        return 0, {"status": "PASS"}, ""

    def measured(project, run, *, catalog=None):
        return {"identity": {"catalog_version": None}, "outcome": "PASS",
                "execution": {"outcome": "PARTIAL" if change == "partial" else "COMPLETED"}}

    monkeypatch.setattr(cases, "run_project", simulate)
    monkeypatch.setattr(cases, "_verified_measurements", measured)
    result = cases._review_candidate(local, tmp_path, {}, local / "project.json", local / "CASE.md")
    assert result["decision"] == decision
    if change == "prediction":
        assert result["error"]["code"] == "PROPOSAL_CHANGED"
    if change in ("targets", "threshold"):
        assert result["reason"] == "TARGETS_CHANGED"


@pytest.mark.skipif(find_spec("os_optics") is None, reason="needs a native catalog run")
def test_local_catalog_for_both_identity_checks(tmp_path, monkeypatch):
    """A synthetic, pinned device is available only through --catalog, never in the default store."""
    from os_optics_kit import modulator_place as mp

    monkeypatch.setenv("OPENSCI_CATALOG_DIR", str(tmp_path / "empty"))
    monkeypatch.setenv("OPENSCI_CATALOG_CHECK_INTERVAL", "0")
    name = "dmd-diffraction-orders"
    root = tmp_path / "cases"
    (tmp_path / "pyproject.toml").touch()
    case = shutil.copytree(Path(__file__).resolve().parents[1] / "cases" / name, root / name)
    profile = "dmd-1920x1080-7.56um"
    catalog = wc.write_json(tmp_path / "catalog.json", mp.test_catalog([profile]))
    project = case / "project.json"
    document = wc.read_json(project)
    del document["targets"][0]["parameters"]  # the Engine supplies the default in each saved run
    device = document["components"][1]
    del device["custom_part"], device["optical_model_id"], document["optical_models"]
    device["product"] = {"catalog_version": mp.TEST_CATALOG_VERSION, "optical_sku": mp.TEST_PRODUCTS[profile]}
    project.write_text(cases.normalized_json(document), encoding="utf-8", newline="\n")
    meta = case / "CASE.md"
    text = meta.read_text(encoding="utf-8").replace("catalog: none", "catalog: " + mp.TEST_CATALOG_VERSION)
    meta.write_text(text, encoding="utf-8")
    expected = case / "expected.json"
    wc.write_json(expected, {**wc.read_json(expected), "catalog": mp.TEST_CATALOG_VERSION})
    cases.render_case_images(name, root=root, catalog=catalog)

    result = cases.verify([], local=case, out=tmp_path / "out", catalog=catalog, candidate=project, prediction=meta)
    entry = result["cases"][0]
    assert entry["baseline_result"] == result["status"] == "MATCH"
    assert entry["candidate"]["decision"] == "REVIEW"
    assert entry["candidate"]["identity"]["input_hash"] == entry["identity"]["input_hash"]
    assert entry["candidate"]["identity"]["catalog_version"] == mp.TEST_CATALOG_VERSION
    assert entry["identity"]["catalog_version"] == mp.TEST_CATALOG_VERSION
    assert wc.freshness(project, entry["run"])["freshness"] != "CURRENT"
