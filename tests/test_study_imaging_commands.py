"""Round-trip the opt-in transport as a client using files, including exit statuses and timing coverage."""
from __future__ import annotations

import json

import pytest

from os_optics_kit import cli, tree, workflow_common as wc
from os_optics_kit.delivery import Portfolio
from os_optics_kit.delivery.native import physical_key
from os_optics_kit.study.imaging import dimensions, import_prescription, prepare, task_profile
from os_optics_kit.study.imaging.assemblies import assemble, batch
from os_optics_kit.study.imaging.focus import focus
from os_optics_kit.study.imaging.measurement import consume, evaluate, request
from os_optics_kit.study.imaging.workload import manifest, replay_cycles
from scripts.common_plane_fixture import SYNTHETIC, envelope, measured
from scripts.imaging_benchmark import timing_template
from tests.test_study_assemblies import PROBE, PROFILES, VERSION, engine, fixture, need_snapshot
from tests.test_study_common_plane import design
from tests.workflow_fixtures import ROOT, invoke


@engine
def test_cli_import_assembly_receipt_and_unknown_exit(tmp_path):
    need_snapshot(VERSION)

    def run(action, out, *args, expected=0):
        path = tmp_path / out
        code, summary, err = invoke(cli.main, ["study", "imaging", action, *map(str, args), "--out", str(path)])
        assert code == expected, (summary, err)
        if err:
            assert code == 4 and summary is None
            return json.loads(err)["error"]
        assert summary["exit_code"] == expected
        if action in ("request", "consume", "focus"):
            assert summary["producer"] == SYNTHETIC
        return wc.read_json(path)

    d = tmp_path / "design.json"
    t = tmp_path / "table.json"
    a = tmp_path / "assembly.json"
    src = wc.write_json(tmp_path / "producer.json", SYNTHETIC)
    run("import", d.name, PROBE.with_suffix(".seq"), "--profiles", PROFILES, "--task", "wide-angle",
        "--catalog-version", VERSION)
    run("batch", t.name, d, "--name", "cli", "--namespace", "development", "--seed", 7)
    unit = run("assemble", a.name, d, "--batch", t, "--unit", 0)
    common = ("--producer", src, "--samples", 129)
    q = run("request", "q.json", a, *common)
    assert q == request(unit, 0, 129, SYNTHETIC)
    quick = run("request", "quick.json", a, *common, "--quick", 0, .5, .8, 1)
    assert len(quick["labels"]["imaging"]["fields"]) == 13 and quick["request_hash"] != q["request_hash"]
    file = wc.write_json(tmp_path / "receipt.json", measured(q))
    assert run("consume", "evidence.json", tmp_path / "q.json", file)["min_mtf"] == pytest.approx(1 / 3)
    assert run("consume", "invalid.json", tmp_path / "quick.json", file, expected=4)["code"] == "IMAGING_INVALID"
    wc.write_json(file, envelope(q, "UNSUPPORTED", reason="missing model"))
    assert run("consume", "unsupported.json", tmp_path / "q.json", file, expected=3)["status"] == "UNSUPPORTED"
    readings = tmp_path / "results"
    for shift in (-.12, 0, .12):
        for n in (129, 257):
            sample = request(unit, shift, n, SYNTHETIC)
            wc.write_json(readings / (sample["request_hash"] + ".json"), measured(sample))
    options = (a, "--producer", src, "--n", 1, "--receipts", readings)
    result = run("focus", "focus.json", *options, expected=2)
    assert result["outcome"] == "UNKNOWN" and all(p["status"] == "CONVERGED" for p in result["positions"])
    assert run("focus", "focus.json", *options, expected=4)["code"] == "OUTPUT_EXISTS"
    assert run("focus", "missing.json", a, "--n", 1, "--producer", src,
               "--receipts", tmp_path / "none", expected=4)["code"] == "RECEIPT_MISSING"
    holdout = run("commit-sealed", "sealed.json", d, "--name", "test", "--exclude-seed", 7)
    sealed = run("assemble", "sample.json", d, "--commitment", tmp_path / "sealed.json",
                 "--digest", holdout["commitment_sha256"], "--unit", 0)
    assert sealed["sample_id"] != unit["sample_id"]


@engine
def test_collect_replays_unit_files_then_cli_compares_and_qualifies_one_lens(tmp_path):
    need_snapshot(VERSION)
    synthetic = design()
    p = synthetic["profile"]
    p["samples"].update(development=1, validation=1)
    p["grid"].update(steps=[1], reference=2, designs=1)
    p["min_passes"] = 1
    # The independent reader has the anonymous file and its directory key, never the search ledger.
    workspace = tmp_path / "search"
    seed = tree.commit(PROBE, workspace=workspace, mark=False)["node_id"]
    portfolio = Portfolio(workspace=workspace)
    key = portfolio.init(seed, task="lens", capacity=1, budget_us=100)["after"][0]
    portfolio.close(expect=0, spent_us=10)
    portfolio.export(tmp_path / "closed", projects=True)
    cleared = tmp_path / "closed" / "prescriptions" / key / "project.json"
    d = import_prescription(cleared, p, VERSION)
    assert d["key"] == key == prepare(synthetic["project"], p, VERSION)["key"]
    with pytest.raises(wc.WorkflowError, match="catalog changed"):
        assemble({**d, "catalog": {**d["catalog"], "version": "other"}})
    path = wc.write_json(tmp_path / "design.json", d)

    def read(sample):
        return measured(sample, mtf=[.42, .45])

    def check(action, *inputs, out, expected=0):
        code, summary, error = invoke(cli.main, [
            "study", "imaging", action, str(path), *map(str, inputs), "--out", str(out)])
        assert code == expected, (summary, error)
        if expected == 4:
            assert not out.exists()
            return json.loads(error)["error"]
        assert summary["producer"] == SYNTHETIC
        return wc.read_json(out)

    nominal = wc.write_json(tmp_path / "nominal.json", evaluate(assemble(d), 0, SYNTHETIC, read))
    development = tmp_path / "development"
    validation = tmp_path / "validation"
    for index, dest in enumerate((development, validation)):
        t = batch(p, dest.name, dest.name, index + 1)
        unit = focus(assemble(d, t, 0), 2, SYNTHETIC, read)
        unit_path = wc.write_json(tmp_path / f"unit-{index}.json", unit)
        result = check("collect", nominal, unit_path, out=dest / "lens.json")
        assert result["designs"][0]["exclusions"]["planned"] == 5
        assert "levels" not in result["designs"][0]["units"][0]["positions"][0]
    assert check("compare", development, out=tmp_path / "next.json", expected=2)["state"] == "VALIDATE"
    report = check("compare", development, "--validation", validation, out=tmp_path / "comparison.json")
    assert report["state"] == "COMPARED" and report["n"] == 1
    q = check("qualify", validation / "lens.json", out=tmp_path / "qualified.json")
    assert q["joint"] == "PASS" and q["producer"] == SYNTHETIC
    assert q["key"] == key and q["catalog"] == d["catalog"]
    stale = wc.read_json(path)
    stale["project"]["observations"][0]["pose"]["position_mm"][2] = 200
    wc.write_json(path, stale)
    reject = check("qualify", validation / "lens.json", out=tmp_path / "stale.json", expected=4)
    assert reject["code"] == "IMAGING_INVALID"
    wc.write_json(path, d)
    # Rehash a changed result. Reconstruction still requires its matching raw receipts and sensor.
    pos = unit["positions"][0]
    pos["levels"].pop()
    pos["position_sha256"] = wc.canonical_digest({k: v for k, v in pos.items() if k != "position_sha256"})
    wc.write_json(unit_path, unit)
    reject = check("collect", nominal, unit_path, out=tmp_path / "invalid.json", expected=4)
    assert reject["code"] == "IMAGING_INVALID" and "request_hash" in reject

    def unavailable(sample):
        if sample["labels"]["imaging"]["shift_mm"] != 0:
            raise BrokenPipeError("transient transport diagnostic")
        raise FileNotFoundError("private-path")

    failed = focus(assemble(d, t, 0), 1, SYNTHETIC, unavailable)
    wc.write_json(unit_path, failed)
    partial = check("collect", nominal, unit_path, out=tmp_path / "incomplete.json")
    result = partial["designs"][0]["units"][0]
    assert result["outcome"] == result["optimum"] == "UNKNOWN"
    assert result["reasons"] == ["OSError"] and result["exclusions"]["known"] == 3


def test_timing_manifest_covers_both_sequences_one_failed_case_and_paired_units(tmp_path):
    p = fixture()["profile"]
    spec = wc.read_json(ROOT / "docs/farema/optics/benchmark-v0.3.json")
    search = manifest(p, spec, "search")
    assert search == manifest(p, spec, "search")
    assert len(search["actions"]) == 4 + 2 * 100 + 2 + 2 * 8
    assert sum(item.get("expected_failure", False) for item in search["actions"]) == 1
    units = [item["sample_id"] for item in search["actions"] if item["action"] == "unit"]
    assert units[:8] == units[8:] and len(set(units)) == 8
    ids = []
    for phase in ("validation", "refinement"):
        plan = manifest(p, spec, phase)
        assert len(plan["actions"]) == 256
        ids.append({item["sample_id"] for item in plan["actions"]})
    assert ids[0] == ids[1] and not set(units).intersection(ids[0])
    smoke = manifest(p, spec, "search", smoke=True)
    smoke.update(n=4, producer=SYNTHETIC)
    report = replay_cycles(smoke, tmp_path / "runs", lambda item: {"status": "synthetic"})
    assert report["smoke"] and report["actions_per_cycle"] == 12
    assert report["optical_evidence"] == "UNMEASURED" and report["cycles"][1]["optical"]["calls"] == 0
    assert [row["warmup"] for row in report["cycles"]] == [True, False, False, False]
    assert report["max_cpu_core_hours"] == max(c["cpu_s"] for c in report["cycles"][1:]) / 3600
    assert report["max_wall_hours"] > 0
    assert all(row["persisted_bytes"] > 0 and row["actions_per_s"] > 0 for row in report["cycles"])
    assert len(list((tmp_path / "runs").glob("cycle-*/*.json"))) == 48


@engine
@pytest.mark.parametrize("task,ttl,rear", [
    ("wide-angle", "24.35", "18"), ("fast-compact", "4.87", "3.6"), ("compact-telephoto", "243.5", "180")])
def test_each_timing_probe_reaches_the_producer_across_its_stroke(task, ttl, rear):
    need_snapshot(VERSION)
    spec = wc.read_json(ROOT / "docs/farema/optics/benchmark-v0.3.json")
    p = task_profile(PROFILES, task)
    d = timing_template(p, VERSION, spec["probe"])
    assert dimensions(d["project"]) == {"ttl_mm": ttl, "rear_mm": rear}
    scale = spec["probe"]["scale"][task]
    plan = manifest(p, spec, "search", smoke=True, radius_scale=scale)
    face = d["project"]["optical_models"][1]["model"]["surfaces"][0]
    assert face["radius_mm"] == plan["actions"][0]["radius_mm"]
    assert float(face["aspheric_coefficients"][-1]) * scale ** 15 == pytest.approx(1e-24, abs=1e-36)
    calls = []

    def unsupported(sample):
        calls.append(sample["request_hash"])
        return envelope(sample, "UNSUPPORTED", reason="diagnostic only")

    row = focus(assemble(d, plan["table"], 0), 1, SYNTHETIC, unsupported)
    assert row["outcome"] == "UNKNOWN" and len(set(calls)) == 3
    assert all(s["status"] == "UNSUPPORTED" and s["geometry"]["outcome"] == "PASS" for s in row["positions"])


def test_timing_needs_a_grid_producer_and_receipts_even_when_worker_reports_success(tmp_path):
    spec = wc.read_json(ROOT / "docs/farema/optics/benchmark-v0.3.json")
    plan = manifest(fixture()["profile"], spec, "validation")

    def bare(item):
        return {"status": "MEASURED"}

    with pytest.raises(wc.WorkflowError, match="grid size"):
        replay_cycles(plan, tmp_path / "grid", bare)
    plan["n"] = 4
    with pytest.raises(wc.WorkflowError, match="producer"):
        replay_cycles(plan, tmp_path / "source", bare)
    plan["producer"] = SYNTHETIC
    with pytest.raises(wc.WorkflowError, match="measurement"):
        replay_cycles(plan, tmp_path / "receipt", bare)
    assert not (tmp_path / "receipt/timing.json").exists()


@engine
def test_partial_timings_count_every_requested_position_and_level(tmp_path):
    spec = wc.read_json(ROOT / "docs/farema/optics/benchmark-v0.3.json")
    d = design()
    plan = manifest(d["profile"], spec, "refinement", smoke=True)
    plan.update(n=1, producer=SYNTHETIC)
    # n=1 -> 2 adds the two midpoints, not zero or either endpoint. One is vetoed mechanically.
    def worker(item):
        d["project"]["optical_models"][1]["model"]["surfaces"][0]["radius_mm"] = item["radius_mm"]
        d["key"] = physical_key(d["project"], d["catalog"])
        assembly = assemble(d, plan["table"], item["unit"])
        return {"status": "EXTRA", "positions": [evaluate(assembly, -.06, SYNTHETIC, measured),
                                                 {"status": "PHYSICAL_VETO", "levels": []}]}

    report = replay_cycles(plan, tmp_path / "refinement", worker)
    assert report["optical_evidence"] == "PARTIAL"
    assert report["cycles"][0]["optical"] == {
        "planned_positions": 4, "measured_positions": 2, "calls": 4, "physical_vetoes": 2,
        "pupil_levels": {"129": 2, "257": 2}}
    # The two radii share a sample ID. Caching by that ID alone halves the work.
    result = worker(plan["actions"][0])
    with pytest.raises(wc.WorkflowError, match="reused"):
        replay_cycles(plan, tmp_path / "cache", lambda item: result)
    position = result["positions"][0]
    result["positions"][1] = position
    with pytest.raises(wc.WorkflowError, match="repeated"):
        replay_cycles(plan, tmp_path / "duplicate", lambda item: result)
    position["levels"][0]["raw"]["pupil_samples"] = 33
    with pytest.raises(wc.WorkflowError, match="receipt"):
        replay_cycles(plan, tmp_path / "changed", lambda item: result)


@engine
def test_repeated_cycles_retain_quick_and_full_measurement_coverage(tmp_path):
    d = design()
    spec = wc.read_json(ROOT / "docs/farema/optics/benchmark-v0.3.json")
    plan = manifest(d["profile"], spec, "search", smoke=True)
    plan.update(n=1, producer=SYNTHETIC)
    records = {}
    for item in plan["actions"]:
        if item["action"] == "read":
            continue
        d["project"]["optical_models"][1]["model"]["surfaces"][0]["radius_mm"] = item["radius_mm"]
        d["key"] = physical_key(d["project"], d["catalog"])
        if item["action"] == "unit":
            row = focus(assemble(d, plan["table"], item["unit"]), 1, SYNTHETIC, measured)
            row["status"] = row["outcome"]
        elif item["action"] == "nominal":
            row = evaluate(assemble(d), 0, SYNTHETIC, measured)
        else:
            sample = request(assemble(d), 0, 129, SYNTHETIC, quick=spec["quick_radii"])
            row = consume(sample, measured(sample))
        records[wc.canonical_digest(item)] = row

    def worker(item):
        if item["action"] == "read":
            return {"status": "EXPECTED_FAILURE" if item["expected_failure"] else "READ"}
        return records[wc.canonical_digest(item)]

    report = replay_cycles(plan, tmp_path / "synthetic", worker)
    assert report["optical_evidence"] == "PARTIAL"
    for cycle in report["cycles"]:
        assert cycle["optical"] == {"planned_positions": 12, "measured_positions": 12, "physical_vetoes": 0,
                                    "calls": 20, "pupil_levels": {"129": 12, "257": 8}}
