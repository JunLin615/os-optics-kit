"""Verified pairs retain unresolved results and never align rows by their position."""

import csv
import json
from unittest.mock import patch

import pytest

from os_optics_kit import compare_runs, export_tolerance as report, export_tool, tolerance_study, workflow_common as wc
from os_optics_kit.export_tolerance_pieces import _coordinates, _wizard_trials
from os_optics_kit.study import aggregate, execute_study, result_binding, store
from os_optics_kit.study.holdout import commit_holdout, verify_commitment
from os_optics_kit.study.pairing import _diagnostic, compare_paired, paired_counts
from os_optics_kit.study.tolerance_results import _sample_sources, source_conditions
from tests.test_cli import run_blocked
from tests.workflow_fixtures import expander, invoke, requires_engine


def test_source_identity_is_numeric_and_includes_implicit_spectral_settings():
    source = {"instance_id": "s", "nominal_pose": {"position_mm": [0, 1, 2]},
              "source_model": {"wavelength_nm": 510}}
    project = {"components": [source]}
    original = source_conditions(project)
    assert source_conditions(wc.canonical_numbers(project)) == original
    source["source_model"]["wavelength_nm"] = 610
    assert source_conditions(project) != original


def test_old_measurements_require_unambiguous_source_settings():
    project = {"components": [{"instance_id": "SRC", "optical_role": "source"}]}
    record = {"sample_id": "s0001", "compensation": {"conditions": [{"name": "near", "optics": {"readings": []}}]}}
    op = {"op": "transform", "selector": {"ids": ["focus"]}}
    plan = {"conditions": [{"name": "near", "ops": []}], "compensators": [{"ops": [op]}]}
    sources = _sample_sources(project, record, plan)
    assert sources["as_built"] == sources["condition:near"] == sources["measurement:near"]
    for target in ({"ids": ["SRC"]}, {"all": True}):
        with pytest.raises(wc.WorkflowError, match="missing source evidence"):
            _sample_sources(project, record, {**plan, "compensators": [{"ops": [{**op, "selector": target}]}]})
    plan["conditions"][0]["ops"] = [{"op": "set_source_model"}]
    with pytest.raises(wc.WorkflowError, match="missing source evidence"):
        _sample_sources(project, record, plan)


def test_pair_decisions_by_id():
    left = dict(a="PASS", b="FAIL", c="PASS", d="FAIL", e="UNKNOWN", f="PASS")
    right = dict(f="OUT_OF_MODEL", e="PASS", d="FAIL", c="FAIL", b="PASS", a="PASS")
    assert paired_counts(left, right) == {
        "n": 6, "same_pass": 1, "gain": 1, "loss": 1, "same_fail": 1, "unknown": 2,
        "pass_left": 3, "pass_right": 3, "gain_ids": ["b"], "loss_ids": ["c"],
    }


@pytest.mark.parametrize("left,right", [({}, {}), ({"a": "PASS"}, {"b": "PASS"})])
def test_refuse_unmatched_decisions(left, right):
    with pytest.raises(wc.WorkflowError, match="sample IDs"):
        paired_counts(left, right)


def _csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_recheck_cannot_replace_primary_or_use_another_record(tmp_path):
    pairs = {"s1": dict(sample_id="s1", physical_sha256="draw", left_record_sha256="old",
                        right_record_sha256="new", left="FAIL", right="PASS"),
             "s2": dict(sample_id="s2", left="PASS", right="PASS")}
    row = dict(pairs["s1"], review_left="", review_right="FAIL")
    path = wc.write_csv(tmp_path / "review.csv", [row], list(row))
    review = _diagnostic(pairs, path)
    assert review["mixed_counts"]["same_fail"] == 1
    assert review["mixed_counts"]["pass_right"] == 1 and pairs["s1"]["right"] == "PASS"
    for wrong in ([row, row], [{**row, "right_record_sha256": "moved focus"}], [{**row, "review_right": "yes"}]):
        wc.write_csv(path, wrong, list(row))
        with pytest.raises(wc.WorkflowError):
            _diagnostic(pairs, path)


def test_wizard_numbers_require_a_verified_piece(tmp_path):
    identity = dict(sample_id="s1", index_0=0, index_1=1, physical_sha256="p", request_hash="r")
    pieces = {"s1": {"identity": identity}}
    row = dict(identity, wizard_average=0.25, wizard_unit="1", wizard_criterion="mean", wizard_outcome="PASS")
    path = tmp_path / "trials.csv"
    for omitted in ("index_0", "index_1"):
        wc.write_csv(path, [row], [k for k in row if k != omitted])
        assert _wizard_trials(path, pieces)[0]["s1"]["wizard_average"] == "0.25"
    for changes in ({"index_0": 1}, {"index_1": 0}, {"request_hash": "other"}, {"physical_sha256": "same-number"},
                    {"wizard_average": "NaN"}, {"wizard_outcome": "qualified"}):
        wc.write_csv(path, [{**row, **changes}], list(row))
        with pytest.raises(wc.WorkflowError):
            _wizard_trials(path, pieces)


def test_local_vertex_and_surface_number():
    project = {"components": [{"instance_id": "lens", "optical_model_id": "doublet",
                               "nominal_pose": {"position_mm": [0, 3, 2]}}],
               "optical_models": [{"model_id": "doublet", "model": {
                   "surfaces": [{"vertex_z_mm": "0"}, {"surface_id": "rear", "vertex_z_mm": "4"}]}}]}
    binding = {"element": "lens", "surface": "rear", "field": "R"}
    pose, index = _coordinates(project, {"name": "R"}, binding)
    assert index == 1 and pose["position_mm"] == [0, 3, 2] and pose["surface_vertex_z_mm"] == "4"


def test_export_reads_tilted_pose_without_reinferring_the_nominal_axis():
    pose = {"position_mm": [0.01, 0, 0], "quaternion_wxyz": [0.8, 0, 0.6, 0]}
    project = {"components": [{"instance_id": "HWP", "nominal_pose": pose}]}
    dx = {"name": "dx", "ops": [{"op": "transform", "selector": {"ids": ["HWP"]},
                                  "translation_mm": ["$value", 0, 0]}]}
    binding = {"element": "HWP", "surface": None, "field": "dx"}
    assert _coordinates(project, dx, binding) == (pose, None)


def test_locked_focus_never_reverts_to_as_built(tmp_path):
    checks = {"optical": {"PASS": 2, "FAIL": 0, "UNKNOWN": 0}, "mechanical": {"PASS": 1, "FAIL": 0, "UNKNOWN": 1},
              "joint": {"PASS": 1, "FAIL": 0, "UNKNOWN": 1}, "policy": None}
    saved = {"summary": {"counts": aggregate.counts([{"outcome": "PASS"}] * 2),
                         "compensation": {"mode": "locked_focus", "requested": 2, "joint_acceptance": checks}},
             "dir": tmp_path}
    result = report._yields(saved, report._Log())
    assert result["as_built"]["fraction"] == 1 and result["compensated"] is None
    joint = result["locked_focus"]["joint"]
    assert joint["fraction"] == 0.5 and joint["unknown"] == 1 and joint["wilson_95"] is None
    checks["joint"]["PASS"] = 2
    with pytest.raises(wc.WorkflowError, match="joint counts"):
        report._yields(saved, report._Log())


def test_holdout_never_accepts_a_development_seed(tmp_path):
    payload = {"frozen": {"development_seeds": [7]}, "seed": 7}
    path = wc.write_json(tmp_path / "seal.json", {**payload, "commitment_sha256": wc.canonical_digest(payload)})
    with pytest.raises(wc.WorkflowError, match="reused"):
        verify_commitment([{"physical": {"cohort": "holdout"}}], path)
    with pytest.raises(wc.WorkflowError, match="development"):
        verify_commitment([{"physical": {"cohort": "development"}}], path)


def _assert_rejected_then_emulate_old_aggregation(folder):
    """Today the bad evidence fails before writes. Also exercise readers against a pre-fix summary."""
    files = [folder / name for name in ("summary.json", "table.csv", "study.json", "journal.jsonl")]
    files.append(folder / "samples" / "s0001" / "sample.json")
    original = [path.read_bytes() for path in files]
    with pytest.raises(wc.WorkflowError) as error:
        tolerance_study.aggregate_tolerance(folder, plots=False, report=False)
    assert error.value.code == "STUDY_UNVERIFIED"
    assert [path.read_bytes() for path in files] == original
    with patch.object(tolerance_study, "_verify_grouped_record"):
        tolerance_study.aggregate_tolerance(folder, plots=False, report=False)


def _spec():
    return {"cohort": "holdout", "samples": 2, "targets": ["spot_radius"],
            "parameters": [{"name": "axial", "unit": "mm", "ops": [
                {"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
                 "translation_mm": [0, 0, "$value"]}]}],
            "physical_groups": [{"id": "L2.z", "kind": "shared", "limit": 0.05, "distribution": {"kind": "uniform"},
                                 "channels": {"value": ["axial"]}}]}


@requires_engine
def test_holdout_cannot_randomize_a_criterion(tmp_path):
    spec = _spec()
    op = {"op": "set_target", "target_id": "spot_radius", "changes": {"maximum": "$value"}}
    spec["parameters"][0]["ops"] = [op]
    spec["physical_groups"][0]["limit"] = 0.009
    path = tmp_path / "seal.json"
    with pytest.raises(wc.WorkflowError) as exc:
        commit_holdout([expander(), expander(f3=101)], spec, [123], path)
    assert exc.value.code == "SPEC_INVALID" and not path.exists()


@requires_engine
def test_equivalent_thresholds_survive_project_edits_and_replay(tmp_path):
    spec = {**_spec(), "samples": 1}
    projects = [expander(max_spot_mm=20), expander(max_spot_mm=20.0, f3=101)]
    next(t for t in projects[0]["targets"] if t["target_id"] == "spot_radius").pop("parameters")
    seal = tmp_path / "seal.json"
    seed = commit_holdout(projects, spec, [7], seal)["seed"]
    paths = [tmp_path / "left", tmp_path / "right"]
    for folder, project in zip(paths, projects):
        tolerance_study.run_tolerance(spec, folder, base=project, seed=seed, evaluator="session",
                                     plots=False, report=False)
    assert compare_paired(*paths, commitment=seal)["primary"]["same_pass"] == 1


@requires_engine
def test_frozen_pair_replay_and_exchange_without_engine(tmp_path, monkeypatch):
    spec = _spec()
    paths = [tmp_path / "a", tmp_path / "b"]
    projects = [expander(), expander(f3=101.0)]
    files = [str(wc.write_json(p.with_suffix(".json"), doc)) for p, doc in zip(paths, projects)]
    seal = tmp_path / "commitment.json"
    command = [*files, "--commit-holdout", str(seal), "--holdout-spec", str(wc.write_json(tmp_path / "s.json", spec)),
               "--development-seed", "12"]
    monkeypatch.setattr("os_optics_kit.study.holdout.secrets.randbits", lambda bits: 42)
    swapped = wc.write_json(tmp_path / "changed.json", expander(max_spot_mm=0.03))
    refused = invoke(compare_runs.main, [command[0], str(swapped), *command[2:]])
    assert refused[0] == 4 and "HOLDOUT_INVALID" in refused[2] and not seal.exists()
    wc.write_json(swapped, expander(wavelength_nm=900.0))
    refused = invoke(compare_runs.main, [command[0], str(swapped), *command[2:]])
    assert refused[0] == 4 and "HOLDOUT_INVALID" in refused[2] and not seal.exists()
    code, frozen, err = invoke(compare_runs.main, command)
    assert code == 0, err
    pin = frozen["commitment_sha256"]
    assert frozen["seed"] == 42
    assert invoke(compare_runs.main, command)[0] == 4 and wc.read_json(seal)["commitment_sha256"] == pin
    for i, (p, doc) in enumerate(zip(paths, projects)):
        tolerance_study.run_tolerance(spec, p, base=doc, seed=frozen["seed"], plots=False, report=False,
                                     replay_samples=paths[0] if i else None)
    with pytest.raises(wc.WorkflowError, match="holdout results"):
        compare_paired(*paths)
    with pytest.raises(wc.WorkflowError, match="same cohort"):
        verify_commitment([{"physical": {"cohort": c}} for c in ("holdout", "development")], seal)
    with pytest.raises(wc.WorkflowError, match="order changed"):
        compare_paired(*reversed(paths), commitment=seal)
    with pytest.raises(wc.WorkflowError, match="digest"):
        compare_paired(*paths, commitment=seal, commitment_sha256="changed")
    args = ["--commitment", str(seal), "--commitment-sha256", pin]
    out = tmp_path / "paired"
    reply = run_blocked(["os_optics", "numpy"], "compare", *map(str, paths), "--paired", *args, "--out", str(out))
    assert reply.returncode == 0, reply.stderr
    primary = json.loads(reply.stdout)["primary"]
    assert primary["n"] == 2 and primary["unknown"] == 0
    paired = _csv(out / "compare.csv")
    reviewed = dict(paired[0], review_right="UNKNOWN")
    recheck = wc.write_csv(tmp_path / "review.csv", [reviewed], list(reviewed))
    result = compare_paired(*paths, commitment=seal, recheck=recheck)
    assert result["primary"]["unknown"] == 0 and result["diagnostic"]["mixed_counts"]["unknown"] == 1
    folder = tmp_path / "bundle"
    options = ["tolerance-report", "--tolerance", str(paths[0]), "--pieces", *args, "--out", str(folder)]
    exported = run_blocked(["os_optics", "numpy"], "export", *options)
    assert exported.returncode == 0, exported.stderr
    pieces = _csv(folder / "pieces.csv")
    assert [(r["index_0"], r["index_1"]) for r in pieces] == [("0", "1"), ("1", "2")]
    assert [r["physical_sha256"] for r in pieces] == [r["physical_sha256"] for r in paired]
    assert all(r["wizard_average"] == r["joint"] == "" for r in pieces)
    offsets = _csv(folder / "perturbations.csv")
    assert float(offsets[0]["offset"]) == 0.05 * float(offsets[0]["standard"])
    assert offsets[0]["element"] == "L2" and offsets[0]["nominal_pose"] != offsets[0]["as_built_pose"]
    assert any(r["target"] == "spot_radius" for r in _csv(folder / "measurements.csv"))
    for file in wc.read_json(folder / "loss-log.json")["files"].values():
        assert wc.sha256_file(folder / file["name"]) == file["sha256"]
    trial = dict(pieces[0], wizard_average="0.21", wizard_unit="1", wizard_criterion="mean", wizard_outcome="FAIL")
    wizard = wc.write_csv(tmp_path / "wizard.csv", [trial], list(trial))
    code, _, err = invoke(export_tool.main, [*options, "--overwrite", "--wizard-trials", str(wizard)])
    assert code == 0, err
    joined = _csv(folder / "pieces.csv")
    assert joined[0]["wizard_average"] == "0.21" and joined[1]["wizard_average"] == ""
    assert joined[0]["as_built"] == pieces[0]["as_built"]
    sample = paths[1] / "samples" / "s0001" / "sample.json"
    record = wc.read_json(sample)
    artifact = sample.parent / "run" / "simulation_result.json"
    raw = artifact.read_bytes()
    artifact.write_bytes(raw + b"\n")
    with pytest.raises(wc.WorkflowError, match="differs from the manifest"):
        compare_paired(*paths, commitment=seal)
    artifact.write_bytes(raw)
    wc.write_json(sample, {**record, "physical_sha256": "wrong"})
    with pytest.raises(wc.WorkflowError, match="request"):
        compare_paired(*paths, commitment=seal)
    wc.write_json(sample, record)
    summary = paths[1] / "summary.json"
    changed = wc.read_json(summary)
    changed["rows"][0]["target:spot_radius"] = 123
    wc.write_json(summary, changed)
    with pytest.raises(wc.WorkflowError, match="summary column"):
        compare_paired(*paths, commitment=seal)
    # A fresh summary of a changed raw value must not rehabilitate an obsolete PASS.
    target = next(t for t in record["targets"] if t["id"] == "spot_radius")
    target["value"] = 10 if target["assessment"] == "MET" else 0
    wc.write_json(sample, record)
    _assert_rejected_then_emulate_old_aggregation(paths[1])
    with pytest.raises(wc.WorkflowError, match="exact value contradicts assessment"):
        compare_paired(*paths, commitment=seal)


@requires_engine
def test_swapping_a_complete_engine_result_or_omitting_evidence_cannot_repair_a_loss(tmp_path, monkeypatch):
    spec = {**_spec(), "samples": 1}
    projects = [expander(), expander(f3=125)]
    seal = tmp_path / "seal.json"
    monkeypatch.setattr("os_optics_kit.study.holdout.secrets.randbits", lambda bits: 42)
    frozen = commit_holdout(projects, spec, [7], seal)
    paths = [tmp_path / "left", tmp_path / "right"]
    for folder, project in zip(paths, projects):
        tolerance_study.run_tolerance(spec, folder, base=project, seed=frozen["seed"], evaluator="session",
                                     plots=False, report=False)
    assert compare_paired(*paths, commitment=seal)["primary"]["loss"] == 1
    left, right = (p / "samples" / "s0001" / "sample.json" for p in paths)
    original, other = wc.read_json(right), wc.read_json(left)
    for replacement in ("all", "missing", "value", "metric", "observation_id", "status", "execution", "project"):
        record = wc.json_safe(original)
        if replacement == "all":
            for key in ("identity", "targets", "outcome", "status", "execution", "requirements"):
                record[key] = other[key]
        elif replacement == "missing":
            del record["result_binding_sha256"]
        elif replacement == "execution":
            record["execution"] = None
        elif replacement == "project":
            record["identity"]["project_hash"] = "abc"
        else:
            target = next(row for row in record["targets"] if row["id"] == "spot_radius")
            target[replacement] = {"status": "PASS", "value": None}.get(replacement, "other")
        wc.write_json(right, record)
        _assert_rejected_then_emulate_old_aggregation(paths[1])
        with pytest.raises(wc.WorkflowError) as exc:
            compare_paired(*paths, commitment=seal)
        if replacement in ("all", "missing", "project"):
            assert exc.value.code == "STUDY_UNVERIFIED"
            out = tmp_path / "export"
            code, _, err = invoke(export_tool.main, ["tolerance-report", "--tolerance", str(paths[1]),
                                                     "--pieces", "--commitment", str(seal), "--out", str(out)])
            assert code and "STUDY_UNVERIFIED" in err and not (out / "pieces.csv").exists()


def _surrogate(request, sample_dir, limits):
    return {"status": "PASS", "execution": {"outcome": "COMPLETED"}, "selected_targets": ["spot_radius"],
            "targets": [{"id": "spot_radius", "value": 0, "metric": "beam_radius_mm", "unit": "mm",
                         "status": "PASS", "assessment": "MET", "bounds": {"maximum": 0.02}}], "outcome": "PASS"}


@requires_engine
@pytest.mark.parametrize("cohort", ["development", "holdout"])
def test_custom_build_can_replay_draws_but_cannot_certify_their_application(tmp_path, cohort):
    spec = {**_spec(), "samples": 1, "cohort": cohort}
    left, right = expander(), expander(f3=101)
    seal = tmp_path / "seal.json" if cohort == "holdout" else None
    seed = commit_holdout([left, right], spec, [7], seal)["seed"] if seal else 42
    reference, alternate = tmp_path / "reference", tmp_path / "alternate"
    options = dict(seed=seed, evaluator="session", plots=False, report=False)
    tolerance_study.run_tolerance(spec, reference, base=left, **options)
    tolerance_study.run_tolerance(spec, alternate, build=lambda values: right, replay_samples=reference, **options)
    assert tolerance_study.verify_samples(alternate)["status"] == "REPRODUCED"
    assert store.read_request(alternate, "s0001")["project"] == right
    with pytest.raises(wc.WorkflowError, match="build") as exc:
        compare_paired(reference, alternate, commitment=seal)
    assert exc.value.code == "STUDY_UNVERIFIED"
    out = tmp_path / "export"
    command = ["tolerance-report", "--tolerance", str(alternate), "--out", str(out)]
    code, _, err = invoke(export_tool.main, [*command, "--pieces", *(["--commitment", str(seal)] if seal else [])])
    assert code == 4 and "STUDY_UNVERIFIED" in err and not out.exists()
    assert invoke(export_tool.main, command)[0] == 0


@requires_engine
def test_an_unverified_evaluator_cannot_supply_acceptance_decisions(tmp_path):
    spec = {**_spec(), "cohort": "development", "samples": 1}
    for name, evaluator in (("session", "session"), ("proxy", _surrogate)):
        tolerance_study.run_tolerance(spec, tmp_path / name, base=expander(), seed=8, plots=False, report=False,
                                     evaluator=evaluator)
    folder = tmp_path / "session"
    with pytest.raises(wc.WorkflowError, match="evaluator"):
        compare_paired(folder, tmp_path / "proxy")
    file = folder / "samples" / "s0001" / "sample.json"
    sample = wc.read_json(file)
    sample["identity"]["engine_build_id"] = "other"
    wc.write_json(file, sample)
    with pytest.raises(wc.WorkflowError, match="Engine result identity"):
        compare_paired(folder, folder)


@requires_engine
def test_identical_ids_and_standard_variates_cannot_pair_different_limits(tmp_path):
    base = expander()
    for i, limit in enumerate((0.02, 0.05)):
        spec = _spec()
        spec.update(samples=1, cohort="development")
        spec["physical_groups"][0]["limit"] = limit
        tolerance_study.run_tolerance(spec, tmp_path / str(i), base=base, seed=8, plots=False, report=False,
                                     evaluator="session")
    with pytest.raises(wc.WorkflowError, match="physical sample sets") as exc:
        compare_paired(tmp_path / "0", tmp_path / "1")
    diff = exc.value.details["differences"]
    assert diff["all_z_exact"] and diff["different_limits"] == ["L2.z"]
    assert diff["mismatched_ids"] == ["s0001"]


def _classic_spec():
    spec = _spec()
    spec.update(cohort="development", samples=1, compensation={
        "objective": [{"target": "spot_radius", "scale": 0.02}],
        "compensators": [{"name": "refocus", "unit": "mm", "bounds": [-2, 2], "tolerance": 0.002, "ops": [
            {"op": "transform", "selector": {"ids": ["focus"]}, "translation_mm": ["$value", 0, 0]}]}]})
    return spec


@requires_engine
@pytest.mark.parametrize("solved", [True, False])
def test_classic_summary_and_fallback_must_match_each_sample(tmp_path, solved):
    path, out = tmp_path / "study", tmp_path / "tables"
    spec = _classic_spec()
    if not solved:
        spec["compensation"]["max_evaluations"] = 1
    summary = tolerance_study.run_tolerance(spec, path, base=expander(), seed=91, evaluator="session",
                                           plots=False, report=False)
    assert compare_paired(path, path)["primary"]["unknown"] == int(not solved)
    command = ["tolerance-report", "--tolerance", str(path), "--pieces", "--out", str(out)]
    code, result, err = invoke(export_tool.main, command)
    assert code == 0, err
    assert wc.read_json(out / result["files"]["report_json"])["yield"]["compensated"]["passes"] == 1
    assert _csv(out / "pieces.csv")[0]["compensated"] == ("PASS" if solved else "")
    ordinary = ["tolerance-report", "--tolerance", str(path), "--out", str(tmp_path / "ordinary")]
    assert invoke(export_tool.main, ordinary)[0] == 0
    original = (out / "pieces.csv").read_bytes()
    for key in ("compensated_or_as_built", "compensated", "states", "requested"):
        changed = wc.json_safe(summary)
        block = changed["compensation"]
        if key == "states":
            block[key].update(SOLVED=int(not solved), FAILED=int(solved))
        elif key == "requested":
            block[key] += 1
        else:
            block[key]["by_outcome"].update(PASS=0, FAIL=1)
        wc.write_json(path / "summary.json", changed)
        with pytest.raises(wc.WorkflowError, match="compensation"):
            compare_paired(path, path)
        code, _, err = invoke(export_tool.main, [*command, "--overwrite"])
        assert code == 4 and "STUDY_INVALID" in err and (out / "pieces.csv").read_bytes() == original
        code, _, err = invoke(export_tool.main, [*ordinary, "--overwrite"])
        assert code == 4 and "STUDY_INVALID" in err


@requires_engine
def test_ordinary_grouped_report_counts_unexecuted_samples_and_rejects_stale_decisions(tmp_path):
    path, out = tmp_path / "partial", tmp_path / "report"
    spec = _classic_spec()
    spec["compensation"]["max_evaluations"] = 1
    tolerance_study.run_tolerance(spec, path, base=expander(), seed=91, samples=2, evaluator="session",
                                  plots=False, report=False)
    store.sample_path(path, "s0002").unlink()  # a partial execution
    summary = tolerance_study.aggregate_tolerance(path, plots=False, report=False)
    assert summary["rows"][1]["compensation:state"] == "NOT_EVALUATED"
    command = ["tolerance-report", "--tolerance", str(path), "--out", str(out)]
    code, result, err = invoke(export_tool.main, command)
    assert code == 0, err
    counts = wc.read_json(out / result["files"]["report_json"])["yield"]["compensated"]
    assert (counts["passes"], counts["samples"]) == (1, 2)
    summary["rows"][1]["compensated:outcome"] = "PASS"
    wc.write_json(path / "summary.json", summary)
    code, _, err = invoke(export_tool.main, [*command, "--overwrite"])
    assert code == 4 and "STUDY_INVALID" in err


@requires_engine
@pytest.mark.parametrize("mode", ["session", "run_project"])
def test_classic_compensation_checks_the_actual_command_after_reaggregation(tmp_path, mode):
    spec = _classic_spec()
    path = tmp_path / "classic"
    tolerance_study.run_tolerance(spec, path, base=expander(), seed=91, evaluator=mode, plots=False, report=False)
    assert compare_paired(path, path)["primary"]["unknown"] == 0
    sample = path / "samples" / "s0001" / "sample.json"
    original = wc.read_json(sample)
    for mutation in ("offset", "missing", "state", "identity"):
        record = wc.json_safe(original)
        block = record["compensation"]
        if mutation == "offset":
            block["compensators"]["refocus"]["offset"] = 1000
        elif mutation == "missing":
            block["compensators"] = {}
        elif mutation == "state":
            block.update(state="FAILED", reason={"code": "NOT_CONVERGED"})
        else:
            block["compensated"]["sample_id"] = "s0009"
        wc.write_json(sample, record)
        _assert_rejected_then_emulate_old_aggregation(path)
        with pytest.raises(wc.WorkflowError, match="command|stale compensation|record identity"):
            compare_paired(path, path)
    tolerance_study.run_tolerance(spec, path, base=expander(), seed=91, evaluator=mode,
                                  plots=False, report=False, resume=True)
    counts = store.read_study(path)["execution"]["counts"]
    assert (counts["ran"], counts["reused"]) == (1, 1)
    assert compare_paired(path, path)["primary"]["unknown"] == 0


def _focus_spec():
    spec = _spec()
    spec.update(cohort="development", samples=1, compensation={
        "compensators": [{"name": "focus", "unit": "mm", "bounds": [-1, 1], "ops": [
            {"op": "transform", "selector": {"ids": ["focus"]}, "translation_mm": ["$value", 0, 0]}]}],
        "conditions": [{"name": "near", "distance_mm": 1000, "nominal_focus_mm": 0.1}],
        "focus_offsets_mm": [0],
        "components": [{"target": "spot_radius", "use": "focus", "operator": "<", "threshold": 0.05,
                        "field": "axis", "azimuth_deg": 0}]})
    return spec


@requires_engine
@pytest.mark.parametrize("frame,delta,mismatch", [
    ({"component": "L1"}, [0.5, 0, 0], True),
    ({"component": "L1"}, [0, 0, 0.5], False),
    ("design", [0.5, 0, 0], False),
])
def test_focus_compares_the_actual_source_under_each_condition(tmp_path, frame, delta, mismatch):
    spec = _focus_spec()
    spec["compensation"]["conditions"][0]["ops"] = [
        {"op": "transform", "selector": {"ids": ["SRC"]}, "frame": frame, "translation_mm": delta}]
    projects = [expander(), expander()]
    # Roll L1 a half turn around its axis. Only transverse translations in the L1 frame change direction.
    projects[1]["components"][1]["nominal_pose"]["quaternion_wxyz"] = [-0.5, 0.5, -0.5, 0.5]
    paths = [tmp_path / "left", tmp_path / "right"]
    for i, (path, base) in enumerate(zip(paths, projects)):
        tolerance_study.run_tolerance(spec, path, base=base, seed=91, evaluator="session", plots=False, report=False,
                                     replay_samples=paths[0] if i else None)
    seal = tmp_path / "seal.json"
    holdout = {**spec, "cohort": "holdout"}
    if mismatch:
        with pytest.raises(wc.WorkflowError, match="source") as exc:
            compare_paired(*paths)
        assert exc.value.code == "PAIR_MISMATCH"
        with pytest.raises(wc.WorkflowError, match="source") as exc:
            commit_holdout(projects, holdout, [7], seal)
        assert exc.value.code == "HOLDOUT_INVALID" and not seal.exists()
    else:
        assert commit_holdout(projects, holdout, [7], seal)["status"] == "COMPLETED"
        result = run_blocked(["os_optics", "numpy"], "compare", *map(str, paths), "--paired", "--out",
                             str(tmp_path / "paired"))
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["primary"]["n"] == 1


@requires_engine
def test_locked_focus_export_keeps_commands_and_field_readings(tmp_path):
    spec = _focus_spec()
    path = tmp_path / "sample"
    tolerance_study.run_tolerance(spec, path, base=expander(), seed=91, plots=False, report=False)
    out = tmp_path / "tables"
    code, result, err = invoke(export_tool.main, ["tolerance-report", "--tolerance", str(path),
                                                 "--pieces", "--out", str(out)])
    assert code == 0, err
    assert result["locked_focus"]["optical"]["passes"] == 1
    assert compare_paired(path, path)["criteria"]["decision"] == "optical"
    [piece] = _csv(out / "pieces.csv")
    assert json.loads(piece["focus_mm"]) == {"near": 0.1}
    assert piece["optical"] == "PASS" and piece["joint"] == ""
    [reading] = [r for r in _csv(out / "measurements.csv") if r["stage"] == "locked_focus"]
    assert reading["condition"] == "near" and reading["field"] == "axis" and reading["outcome"] == "PASS"
    sample = path / "samples" / "s0001" / "sample.json"
    changed = wc.read_json(sample)
    changed["compensation"]["conditions"][0]["focus_mm"] = 0.3
    wc.write_json(sample, changed)
    with pytest.raises(wc.WorkflowError, match="summary column"):
        compare_paired(path, path)


@requires_engine
@pytest.mark.parametrize("mode", ["session", "run_project"])
def test_resume_only_reevaluates_the_inconsistent_grouped_record(tmp_path, mode):
    spec = {**_spec(), "cohort": "development"}
    left, right = tmp_path / "left", tmp_path / "right"
    base = expander(f3=125.0)

    def run(folder, project, resume=False):
        return tolerance_study.run_tolerance(spec, folder, base=project, seed=42, evaluator=mode, resume=resume,
                                             plots=False, report=False)

    def resume_only(sid):
        before = {s: store.sample_path(right, s).read_bytes() for s in ("s0000", "s0001", "s0002") if s != sid}
        result = run(right, base, True)
        counts = store.read_study(right)["execution"]["counts"]
        assert (counts["ran"], counts["reused"], counts["recovered"]) == (3 - len(before), len(before), 0)
        assert result["counts"]["by_outcome"]["FAIL"] == 2
        assert all(data == store.sample_path(right, s).read_bytes() for s, data in before.items())
        assert compare_paired(left, right)["primary"]["loss"] == 2

    run(left, expander())
    run(right, base)
    resume_only(None)
    for sid in ("s0001", "s0000"):
        other = store.read_record(left, sid)
        original = store.read_record(right, sid)
        assert (other["outcome"], original["outcome"]) == ("PASS", "FAIL")
        for change in ("swap", "foreign", "missing", "fake_missing"):
            record = wc.json_safe(original)
            if change == "swap":
                for key in ("identity", "targets", "outcome", "status", "execution", "requirements"):
                    record[key] = other[key]
            elif change == "foreign":
                record[result_binding.KEY] = other[result_binding.KEY]
            elif change == "fake_missing":
                record.update(state="NOT_RUN", error={"code": "NOT_RUN"})
            else:
                del record[result_binding.KEY]
            sample = wc.write_json(store.sample_path(right, sid), record)
            before = sample.read_bytes()
            with pytest.raises(wc.WorkflowError) as error:
                tolerance_study.aggregate_tolerance(right, plots=False, report=False)
            assert error.value.code == "STUDY_UNVERIFIED"
            assert before == sample.read_bytes()
            with pytest.raises(wc.WorkflowError):
                compare_paired(left, right)
            resume_only(sid)
            assert store.read_record(right, sid)["targets"] == original["targets"]


@requires_engine
def test_legacy_nominal_is_checked_without_backfilling_a_binding(tmp_path):
    spec = {**_spec(), "cohort": "development", "samples": 1}
    base = expander(f3=125.)
    options = dict(base=base, seed=42, evaluator="session", plots=False, report=False)
    tolerance_study.plan_tolerance(spec, tmp_path, **options)
    # A plan made before nominal bindings. Bookkeeping labels leave the original request hash unchanged.
    requests = [store.read_request(tmp_path, sid) for sid in ("s0000", "s0001")]
    del requests[0]["labels"]["bind_result"]
    store.write_plan(tmp_path, requests)
    execute_study(tmp_path, evaluator="session")
    nominal = store.sample_path(tmp_path, "s0000")
    saved = nominal.read_bytes()
    original = wc.read_json(nominal)
    assert result_binding.KEY not in original
    tolerance_study.aggregate_tolerance(tmp_path, plots=False, report=False)
    tolerance_study.run_tolerance(spec, tmp_path, **options, resume=True)
    assert store.read_study(tmp_path)["execution"]["counts"]["reused"] == 2
    assert nominal.read_bytes() == saved
    original["identity"]["project_hash"] = "other"
    wc.write_json(nominal, original)
    with pytest.raises(wc.WorkflowError, match="nominal Engine identity"):
        tolerance_study.aggregate_tolerance(tmp_path, plots=False, report=False)
    tolerance_study.run_tolerance(spec, tmp_path, **options, resume=True)
    assert store.read_study(tmp_path)["execution"]["counts"]["ran"] == 1
    assert wc.read_json(nominal)["identity"]["project_hash"] != "other"


@requires_engine
def test_grouped_aggregation_rejects_reordered_plan_before_writing(tmp_path):
    tolerance_study.plan_tolerance(_spec(), tmp_path, base=expander(), seed=42, plots=False, report=False)
    plan = [store.read_request(tmp_path, sid) for sid in ("s0000", "s0002", "s0001")]
    store.write_plan(tmp_path, plan)
    with pytest.raises(wc.WorkflowError, match="ordered plan"):
        tolerance_study.aggregate_tolerance(tmp_path, plots=False, report=False)
    assert not (tmp_path / "summary.json").exists()
