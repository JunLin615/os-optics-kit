"""Physical tolerance groups, exact replay and backward compatibility of the independent format."""

from copy import deepcopy
import csv
import math
from unittest.mock import patch

import pytest

from tests.workflow_fixtures import invoke, quiet_environment, requires_engine, requires_numpy

quiet_environment()

from os_optics_kit import tolerance_groups as groups, tolerance_study as ts, workflow_common as wc  # noqa: E402


def _group(gid, kind, limit, channels, distribution=None):
    return {"id": gid, "kind": kind, "limit": limit, "channels": channels,
            "distribution": distribution or {"kind": "normal", "truncate_sigma": 3}}


def _spec():
    return {"seed": 8, "samples": 128,
            "parameters": [{"name": name, "unit": "1" if name.startswith("nd") else "um"}
                           for name in ("nd1", "nd2", "x", "y", "q", "a", "b")],
            "physical_groups": [
                _group("batch.nd", "shared", 0.0005, {"value": ["nd1", "nd2"]}),
                _group("lens.xy", "radial", {"value": 0.003, "unit": "mm"}, {"x": ["x"], "y": ["y"]}),
                _group("front", "surface_pv", 0.15, {"quartic": ["q"], "astig_0": ["a"], "astig_45": ["b"]})]}


def _normalize(spec, **kwargs):
    return ts.normalize_spec(spec, build=lambda values: None, **kwargs)


def _engine_spec():
    def decentre(axis):
        vector = [0, 0, 0]
        vector[axis] = "$value"
        return {"name": "xy"[axis], "unit": "mm", "ops": [
            {"op": "transform", "selector": {"ids": ["HWP"]}, "frame": {"component": "HWP"},
             "translation_mm": vector}]}

    return {"design": {"builder": "polarization_control"}, "samples": 2, "seed": 17,
            "parameters": [decentre(0), decentre(1)],
            "physical_groups": [_group("plate", "radial", 0.005, {"x": ["x"], "y": ["y"]})]}


def test_analytic_surface_pv_against_sampled_angular_extrema():
    assert groups.surface_pv(1, 0, 0) == groups.surface_pv(0, -1, 0) == 1
    assert groups.surface_pv(0, 0, 0) == 0
    assert groups.surface_pv(0, 3, 4) == 5
    for q, a, b in ((-1.0, 0.7, 0.8), (2.5, 0.1, -0.03), (0.001, -1.0, 2.0)):
        # Scan the pupil at both azimuths with extremal astigmatism.
        values = [4 * q * t * (t - 1) + sign * t * math.hypot(a, b) / 2
                  for i in range(10001) for t in [i / 10000] for sign in (-1, 1)]
        assert groups.surface_pv(q, a, b) == pytest.approx(max(values) - min(values), abs=3e-8)


@requires_numpy
def test_limiting_radius_and_combined_pv_and_shared_material():
    norm = _normalize(_spec())
    data = ts.draw_physical_samples(norm)
    assert ts.draw_samples(norm["parameters"], 128, 8) == [(s["sample_id"], s["offsets"]) for s in data["samples"]]
    for row in data["samples"]:
        offsets = row["offsets"]
        assert offsets["nd1"] == offsets["nd2"] == 0.0005 * row["standard"]["batch.nd"]["value"]
        assert math.hypot(offsets["x"], offsets["y"]) <= 3.0
        pv = groups.surface_pv(offsets["q"], offsets["a"], offsets["b"])
        assert pv <= 0.15
        assert row["amplitudes"]["front"] == pytest.approx(pv)
        assert row["amplitudes"]["lens.xy"] == pytest.approx(math.hypot(offsets["x"], offsets["y"]))
    assert max(s["amplitudes"]["lens.xy"] for s in data["samples"]) > 2.5
    altered = deepcopy(data["samples"][0]["standard"])
    altered["lens.xy"] = {"x": 0.0, "y": 0.0}
    removed = groups.sample_record(data["groups"], data["basis_sha256"], "s0001", altered)
    assert removed["offsets"]["x"] == removed["offsets"]["y"] == 0
    assert removed["physical_sha256"] != data["samples"][0]["physical_sha256"]
    altered["lens.xy"] = {"x": 0.95, "y": 0.95}
    with pytest.raises(ValueError, match="outside"):
        groups.sample_record(data["groups"], data["basis_sha256"], "s0001", altered)


@requires_numpy
def test_uniform_disk_is_uniform_in_area():
    spec = _spec()
    spec["samples"] = 2500
    for group in spec["physical_groups"]:
        group["distribution"] = {"kind": "uniform"}
    points = [s["standard"]["lens.xy"] for s in ts.draw_physical_samples(_normalize(spec))["samples"]]
    assert sum(p["x"] ** 2 + p["y"] ** 2 for p in points) / len(points) == pytest.approx(0.5, abs=0.025)
    assert abs(sum(p["x"] * p["y"] for p in points) / len(points)) < 0.025


@requires_numpy
def test_adding_groups_reordering_changing_limits_and_extending_preserve_standard_draws():
    spec = _spec()
    original = ts.draw_physical_samples(_normalize(spec))
    spec["parameters"].reverse()
    spec["physical_groups"].reverse()
    extended = ts.draw_physical_samples(_normalize(spec, samples=150))
    assert extended["samples"][:128] == original["samples"]
    spec["physical_groups"][0]["limit"] = 0.3
    changed = ts.draw_physical_samples(_normalize(spec))
    comparison = ts.compare_physical_samples(original, changed)
    assert comparison["all_z_exact"] and not comparison["pairable"]
    assert comparison["different_limits"] == ["front"] and comparison["different_groups"] == []
    assert len(comparison["mismatched_ids"]) == 128
    for a, b in zip(original["samples"], changed["samples"]):
        assert a["offsets"]["q"] * 2 == b["offsets"]["q"]
    spec["parameters"].append({"name": "z", "unit": "um"})
    spec["physical_groups"].insert(0, _group("axial", "shared", 2, {"value": ["z"]}))
    augmented = ts.draw_physical_samples(_normalize(spec))
    comparison = ts.compare_physical_samples(changed, augmented)
    assert comparison["only_right"] == ["axial"] and comparison["all_z_exact"] and not comparison["pairable"]
    holdout = ts.draw_physical_samples(_normalize({**spec, "cohort": "holdout"}))
    comparison = ts.compare_physical_samples(augmented, holdout)
    assert not comparison["pairable"] and not comparison["all_z_exact"]
    assert comparison["different_metadata"] == ["cohort"]


@pytest.mark.parametrize("case", [
    "duplicate-id", "duplicate-member", "unit", "missing", "kind", "channel", "unknown", "law", "both", "limit",
    "nan", "cohort", "sigma", "empty", "bad-parent", "missing-dist", "extra-key",
])
def test_bad_physical_specs_fail_before_any_run(case):
    spec = _spec()
    batch, xy, pv = spec["physical_groups"]
    mutations = {
        "duplicate-id": lambda: batch.update(id="front"),
        "duplicate-member": lambda: batch["channels"]["value"].append("nd1"),
        "unit": lambda: spec["parameters"][0].update(unit="mm"),
        "missing": lambda: batch["channels"]["value"].pop(),
        "kind": lambda: pv.update(kind="gaussian"),
        "channel": lambda: xy["channels"].update(z=["q"]),
        "unknown": lambda: xy["channels"].update(x=["absent"]),
        "law": lambda: xy.update(distribution={"kind": "uniform", "low": 1}),
        "both": lambda: spec["parameters"][0].update(distribution={"kind": "uniform", "low": -1, "high": 1}),
        "limit": lambda: xy.update(limit=-1),
        "nan": lambda: xy.update(limit=math.nan),
        "cohort": lambda: spec.update(cohort="unspecified"),
        "sigma": lambda: xy["distribution"].update(truncate_sigma=True),
        "empty": lambda: xy["channels"].update(x=[]),
        "bad-parent": lambda: spec.update(physical_groups=None),
        "missing-dist": lambda: batch.pop("distribution"),
        "extra-key": lambda: batch.update(material="extra"),
    }
    mutations[case]()
    with pytest.raises(wc.WorkflowError, match=".+"):
        _normalize(spec)


def test_detects_wrong_local_axis():
    spec = _engine_spec()
    spec["parameters"][0]["ops"][0]["translation_mm"] = [0, "$value", 0]
    with pytest.raises(wc.WorkflowError, match="conflicts with x"):
        ts.normalize_spec(spec)


@requires_engine
def test_saved_vectors_drive_replay_and_engine_requests_without_random_draws(tmp_path):
    spec = _engine_spec()
    source, out = tmp_path / "source", tmp_path / "out"
    ts.draw_tolerance(spec, source)
    before = {p.name: p.read_bytes() for p in source.iterdir()}
    with patch.object(groups, "_streams", side_effect=AssertionError("must not generate random numbers")):
        data = ts.read_physical_samples(source)
        summary = ts.run_tolerance(spec, out, replay_samples=source, report=False, plots=False)
        replay = ts.read_physical_samples(out)
    assert ts.compare_physical_samples(data, replay)["pairable"]
    assert ts.verify_samples(out)["status"] == ts.verify_samples(source)["status"] == "REPRODUCED"
    assert (out / "samples.csv").read_bytes() == before["samples.csv"]
    assert replay["replayed_from"]["input_sha256"] == data["input_sha256"]
    assert summary["sampling"]["physical_groups"] == data["groups"]
    assert "parameters are sampled independently" not in summary["sampling"]["assumptions"]
    for row, sample in zip(summary["rows"], data["samples"]):
        sid = sample["sample_id"]
        request = wc.read_json(out / "requests" / f"{sid}.json")
        record = wc.read_json(out / "samples" / sid / "sample.json")
        assert record["physical_sha256"] == request["labels"]["physical_sha256"] == sample["physical_sha256"]
        assert row["physical_sha256"] == record["physical_sha256"]
        assert record["parameters"]["x"]["offset"] == sample["offsets"]["x"]
        assert record["parameters"]["y"]["offset"] == sample["offsets"]["y"]
    assert before == {p.name: p.read_bytes() for p in source.iterdir()}


@requires_engine
def test_cli_replays_on_another_nominal_design_and_reports_coordinates(tmp_path):
    spec = _engine_spec()
    source, out = tmp_path / "source", tmp_path / "out"
    ts.run_tolerance(spec, source, plan_only=True)
    project = wc.read_json(source / "requests" / "s0000.json")["project"]
    component = next(c for c in project["components"] if c["instance_id"] == "HWP")
    component["nominal_pose"]["position_mm"][2] += 0.01
    base = wc.write_json(tmp_path / "P.json", project)
    spec_file = wc.write_json(tmp_path / "spec.json", spec)
    code, result, err = invoke(ts.main, [str(spec_file), "--base", str(base), "--replay-samples", str(source),
                                        "--draw-only", "--out", str(out)])
    assert code == 0 and result["status"] == "DRAWN", err
    comparison = ts.compare_physical_samples(ts.read_physical_samples(source), ts.read_physical_samples(out))
    assert comparison["pairable"] and comparison["all_z_exact"] and not comparison["same_input"]
    assert comparison["different_coordinates"] == ["plate"]
    assert ts.verify_samples(out)["status"] == "REPRODUCED"


@requires_engine
def test_replay_refuses_overlapping_paths_and_mismatches_before_any_write(tmp_path):
    source = tmp_path / "source"
    spec = _engine_spec()
    ts.draw_tolerance(spec, source)
    for out in (source, source / "nested", tmp_path):
        with pytest.raises(wc.WorkflowError, match="separate"):
            ts.plan_tolerance(spec, out, replay_samples=source, overwrite=True)
    out = tmp_path / "not-created"
    for variant in ({"seed": 5}, {"samples": 3}, {"cohort": "holdout"}):
        with pytest.raises(wc.WorkflowError, match="replay requires"):
            ts.plan_tolerance({**spec, **variant}, out, replay_samples=source)
    for change in ({"limit": 0.02}, {"distribution": {"kind": "uniform"}}, {"id": "other"}):
        variant = deepcopy(spec)
        variant["physical_groups"][0].update(change)
        with pytest.raises(wc.WorkflowError, match="replay requires"):
            ts.draw_tolerance(variant, out, replay_samples=source)
    reordered = deepcopy(spec)
    reordered["parameters"].reverse()
    with pytest.raises(wc.WorkflowError, match="replay requires"):
        ts.draw_tolerance(reordered, out, replay_samples=source)
    assert not out.exists()
    assert ts.verify_samples(source)["status"] == "REPRODUCED"


@requires_engine
def test_tampered_inputs_coordinates_and_rehashed_csv_are_detected(tmp_path):
    spec = _engine_spec()
    ts.draw_tolerance(spec, tmp_path)
    study = wc.read_json(tmp_path / "study.json")
    metadata = wc.read_json(tmp_path / "sampling.json")
    for change in (
        lambda d: d.update(seed=19),
        lambda d: d["installed_catalog"].update(catalog_version="unexpected"),
        lambda d: d["base_project"].update(document_sha256="a" * 64),
        lambda d: d["normalized"]["physical_groups"][0]["mapping"]["x"]["pose"]["position_mm"].__setitem__(2, 9.0),
        lambda d: d["spec"]["physical_groups"][0].update(limit=0.001),
        lambda d: d["sampling_basis"].update(version="future"),
        lambda d: d["sampling_basis"].update(numpy_version="other"),
    ):
        altered = deepcopy(study)
        change(altered)
        wc.write_json(tmp_path / "study.json", altered)
        with pytest.raises(wc.WorkflowError, match="invalid stored"):
            ts.read_physical_samples(tmp_path)
        assert ts.verify_samples(tmp_path)["status"] == "MISMATCH"
    wc.write_json(tmp_path / "study.json", study)
    path = tmp_path / "samples.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        original = list(csv.DictReader(handle))
    for key, bad in (("sample_id", "s0002"), ("offset:x", "0.0"), ("value:y", "0.0"), ("unit:x", "um"),
                     ("standard", '{"plate":{"x":0.0,"y":1.1}}'), ("physical_sha256", "0" * 64)):
        rows = deepcopy(original)
        rows[0][key] = bad
        wc.write_csv(path, rows, list(rows[0]))
        wc.write_json(tmp_path / "sampling.json", {**metadata, "samples_csv_sha256": wc.sha256_file(path)})
        with pytest.raises(wc.WorkflowError, match="invalid stored"):
            ts.read_physical_samples(tmp_path)
        assert ts.verify_samples(tmp_path)["status"] == "MISMATCH"


@requires_engine
def test_zero_tolerance_and_prefix_resume(tmp_path):
    spec = _engine_spec()
    path = tmp_path / "study"
    ts.plan_tolerance(spec, path, zero_tolerance=True)
    first = ts.read_physical_samples(path)
    ts.plan_tolerance(spec, path, zero_tolerance=True, resume=True, samples=4)
    second = ts.read_physical_samples(path)
    assert first["samples"] == second["samples"][:2]
    assert all(r["offsets"] == {"x": 0, "y": 0} for r in second["samples"])
    assert ts.verify_samples(path)["status"] == "REPRODUCED"


@requires_numpy
def test_legacy_independent_bytes_and_redraw_without_engine(tmp_path):
    spec = {"samples": 3, "seed": 7, "parameters": [
        {"name": "a", "unit": "mm", "nominal": 0, "distribution": {"kind": "uniform", "low": -2, "high": 1}}]}
    norm = _normalize(spec)
    drawn = ts.draw_samples(norm["parameters"], norm["samples"], norm["seed"])
    digest = ts.write_samples(tmp_path, norm, drawn)
    assert digest == "67d8fb75975f3ebc65070796cce886873efdc8586612f02592e583ddf105e49b"
    assert "physical_groups" not in wc.read_json(tmp_path / "sampling.json")
    wc.write_json(tmp_path / "study.json", {"spec": spec, "normalized": norm, "options": {
        "seed": 7, "samples": 3, "zero_tolerance": False, "build_function": "builder"}})
    assert ts.verify_samples(tmp_path)["status"] == "REPRODUCED"


def test_physical_channels_are_bound_to_one_surface_and_owner():
    surface = _spec()["physical_groups"][2]
    parameters = [{"name": name, "unit": "um", "binds": {"element": "L", "surface": "A", "field": name}}
                  for name in ("q", "a", "b")]
    spec = {"seed": 17, "samples": 1, "parameters": parameters, "physical_groups": [surface]}
    project = {"components": [{"instance_id": "L", "optical_model_id": "m",
                               "nominal_pose": {"position_mm": [1.0, 2.0, 3.0]}}],
               "optical_models": [{"model_id": "m", "model": {"surfaces": [
                   {"surface_id": "A", "vertex_z_mm": 4.0}, {"surface_id": "B", "vertex_z_mm": 5.0}]}}]}
    mapped = _normalize(spec, base=project)["physical_groups"][0]["mapping"]["q"]
    assert mapped["binds"] == {"element": "L", "surface": "A", "field": "q"}
    assert mapped["pose"] == {"position_mm": [1.0, 2.0, 3.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
                              "surface_vertex_z_mm": 4.0}
    parameters[2]["binds"]["surface"] = "B"
    with pytest.raises(wc.WorkflowError, match="same elements and surfaces"):
        _normalize(spec, base=project)


@requires_numpy
def test_external_frame_changes_break_identity_but_do_not_redraw_the_standard_errors():
    spec = _engine_spec()
    base = {"components": [{"instance_id": "HWP", "nominal_pose": {"position_mm": [0.0, 0.0, 0.0]}},
                           {"instance_id": "frame", "nominal_pose": {"position_mm": [1.0, 2.0, 3.0]}}]}
    for parameter in spec["parameters"]:
        parameter["nominal"] = 0.0
        parameter["ops"][0]["frame"] = {"component": "frame"}
    first = ts.draw_physical_samples(ts.normalize_spec(spec, base=base))
    base["components"][1]["nominal_pose"]["quaternion_wxyz"] = [0, 0, 0, 1]
    second = ts.draw_physical_samples(ts.normalize_spec(spec, base=base))
    comparison = ts.compare_physical_samples(first, second)
    assert comparison["all_z_exact"] and not comparison["pairable"]
    assert comparison["different_groups"] == comparison["different_coordinates"] == ["plate"]


@requires_engine
def test_aggregation_checks_frozen_identity_on_partial_and_finished_plans(tmp_path):
    spec = _engine_spec()
    ts.plan_tolerance(spec, tmp_path, plots=False, report=False)
    partial = ts.aggregate_tolerance(tmp_path)
    assert partial["counts"]["by_outcome"]["ERROR"] == 2
    ts.run_tolerance(spec, tmp_path, resume=True, report=False, plots=False)
    sample_file = tmp_path / "samples" / "s0001" / "sample.json"
    original = wc.read_json(sample_file)
    for change in (lambda r: r.update(physical_sha256="0" * 64),
                   lambda r: r["parameters"]["x"].update(offset=999.0),
                   lambda r: r["parameters"]["x"].update(unit="deg")):
        record = deepcopy(original)
        change(record)
        wc.write_json(sample_file, record)
        with pytest.raises(wc.WorkflowError, match="frozen physical errors"):
            ts.aggregate_tolerance(tmp_path)


def _duplicate_x():
    spec = _engine_spec()
    first = spec["parameters"][0]
    first["name"] = "x1"
    spec["parameters"].append({**deepcopy(first), "name": "x2"})
    spec["physical_groups"][0].update(channels={"x": ["x1", "x2"], "y": ["y"]},
                                      distribution={"kind": "uniform"})
    return spec


@requires_engine
def test_repeated_radial_x_is_refused_before_writing_and_single_x_matches_actual_motion(tmp_path):
    spec = _duplicate_x()
    out = tmp_path / "invalid"
    with pytest.raises(wc.WorkflowError, match="repeat physical field"):
        ts.plan_tolerance(spec, out)
    assert not out.exists()

    spec["parameters"].pop()
    spec["physical_groups"][0]["channels"]["x"].pop()
    out = tmp_path / "plate"
    ts.plan_tolerance(spec, out)
    data = ts.read_physical_samples(out)

    def position(sid):
        project = wc.read_json(out / "requests" / f"{sid}.json")["project"]
        return next(c for c in project["components"] if c["instance_id"] == "HWP")["nominal_pose"]["position_mm"]

    nominal = position("s0000")
    for row in data["samples"]:
        actual = math.dist(nominal, position(row["sample_id"]))
        assert actual == pytest.approx(row["amplitudes"]["plate"], abs=1e-15)
        assert actual <= 0.005


@pytest.mark.parametrize("case", ["same-op", "double-scale", "inverted", "cancel", "wrong-axis", "mixed", "absolute"])
def test_rigid_parameters_cannot_disguise_a_different_motion(case):
    spec = _engine_spec()
    x = spec["parameters"][0]
    op = x["ops"][0]
    if case in ("same-op", "cancel"):
        duplicate = deepcopy(op)
        if case == "cancel":
            duplicate["translation_mm"][0] = {"$value": {"scale": -1}}
        x["ops"].append(duplicate)
    elif case in ("double-scale", "inverted"):
        op["translation_mm"][0] = {"$value": {"scale": 2 if case == "double-scale" else -1}}
    elif case == "wrong-axis":
        op["translation_mm"] = [0, "$value", 0]
        x["binds"] = {"element": "HWP", "field": "decentre_x"}
    elif case == "mixed":
        op["translation_mm"] = ["$value", "$value", 0]
    else:
        x["ops"] = [{"op": "set_component_pose", "instance_id": "HWP", "position_mm": ["$value", 0, 0]}]
    with pytest.raises(wc.WorkflowError) as caught:
        ts.normalize_spec(spec)
    assert caught.value.code == "SPEC_INVALID"


def test_different_groups_cannot_drive_one_physical_field_twice():
    spec = _duplicate_x()
    spec["physical_groups"][0]["channels"]["x"].pop()
    spec["physical_groups"].append(_group("additional", "shared", 0.003, {"value": ["x2"]}))
    with pytest.raises(wc.WorkflowError, match="repeat physical field"):
        ts.normalize_spec(spec)


@requires_engine
def test_an_absolute_member_pose_cannot_discard_a_sampled_member_move():
    from tests import lens_export_fixtures as fx

    move = {"name": "move", "unit": "mm", "ops": [{"op": "transform_member", "model_id": "OBJ", "member_id": "D2",
                                                    "translation_mm": ["$value", 0, 0]}]}
    write = {"name": "write", "unit": "mm", "ops": [{"op": "set_optical_model_value", "model_id": "OBJ",
                                                      "path": "/members/2/pose/position_mm/0", "value": "$value"}]}

    def normalize(*parameters):
        return ts.normalize_spec({"seed": 1, "samples": 2, "parameters": deepcopy(list(parameters)), "physical_groups": [
            _group(p["name"], "shared", 0.05, {"value": [p["name"]]}) for p in parameters]}, base=fx.compound_project())

    normalize(write, move)  # the relative move adds to the written position
    with pytest.raises(wc.WorkflowError, match="overwrites the member pose of 'OBJ' sampled by 'move'"):
        normalize(move, write)


def test_one_channel_can_drive_two_distinct_elements():
    spec = _duplicate_x()
    second_x = spec["parameters"][-1]
    second_y = {**deepcopy(spec["parameters"][1]), "name": "y2"}
    spec["parameters"].append(second_y)
    spec["physical_groups"][0]["channels"]["y"].append("y2")
    for parameter in (second_x, second_y):
        parameter["ops"][0].update(selector={"ids": ["other"]}, frame={"component": "other"})
    assert len(ts.normalize_spec(spec)["physical_groups"][0]["mapping"]) == 4


def test_single_surface_cannot_receive_two_quartic_errors_in_one_channel():
    spec = _spec()
    spec["parameters"].append({"name": "q2", "unit": "um"})
    spec["physical_groups"][2]["channels"]["quartic"].append("q2")
    for p in spec["parameters"]:
        if p["name"] in ("q", "q2", "a", "b"):
            p["binds"] = {"element": "L", "surface": "front", "field": p["name"]}
    with pytest.raises(wc.WorkflowError, match="duplicate quartic channel"):
        _normalize(spec)


def test_independent_sampler_does_not_silently_use_development_stream_for_holdout():
    spec = {"samples": 1, "seed": 3, "cohort": "holdout", "parameters": [
        {"name": "x", "distribution": {"kind": "uniform", "low": -1, "high": 1}}]}
    with pytest.raises(wc.WorkflowError, match="holdout requires physical_groups"):
        _normalize(spec)
    assert _normalize({**spec, "cohort": "development"}) == _normalize({k: v for k, v in spec.items() if k != "cohort"})


def _criterion_spec():
    return {"samples": 4, "seed": 42, "cohort": "holdout", "targets": ["spot_radius"],
            "parameters": [{"name": "limit", "unit": "mm", "ops": [
                {"op": "set_target", "target_id": "spot_radius", "changes": {"maximum": "$value"}}]}],
            "physical_groups": [_group("criterion", "shared", 0.009, {"value": ["limit"]}, {"kind": "uniform"})]}


@pytest.mark.parametrize("op", ["set_target", "add_target", "remove_target", "set_compute_budget"])
def test_grouped_studies_reject_acceptance_and_budget_edits_even_among_physical_ops(op):
    spec = _engine_spec()
    spec["parameters"][0]["ops"].append({"op": op})
    with pytest.raises(wc.WorkflowError, match=op) as caught:
        ts.normalize_spec(spec)
    assert caught.value.code == "SPEC_INVALID"


@requires_engine
def test_fixed_design_cannot_sample_its_own_acceptance_limit_but_legacy_scans_remain_reproducible(tmp_path):
    from tests.workflow_fixtures import expander

    base = expander()
    spec = _criterion_spec()
    out = tmp_path / "invalid"
    with pytest.raises(wc.WorkflowError, match="set_target"):
        ts.plan_tolerance(spec, out, base=base)
    assert not out.exists()

    spec.pop("physical_groups")
    spec.pop("cohort")
    spec["parameters"][0]["distribution"] = {"kind": "uniform", "low": -0.009, "high": 0.009}
    legacy = tmp_path / "legacy"
    ts.plan_tolerance(spec, legacy, base=base)
    original = wc.read_json(legacy / "requests" / "s0000.json")
    perturbed = wc.read_json(legacy / "requests" / "s0001.json")
    assert original["project"]["targets"] != perturbed["project"]["targets"]
    assert ts.verify_samples(legacy)["status"] == "REPRODUCED"


@requires_engine
@pytest.mark.parametrize("field", ["targets", "compute_budget"])
@pytest.mark.parametrize("draw_only", [False, True])
def test_custom_builder_cannot_mutate_assessment_even_if_it_reuses_a_document(tmp_path, field, draw_only):
    from tests.workflow_fixtures import expander

    spec = _criterion_spec()
    spec["parameters"][0].pop("ops")
    shared = expander()
    target = next(t for t in shared["targets"] if t["target_id"] == "spot_radius")

    def build(values):
        if values["limit"]:
            if field == "targets":
                target["maximum"] += values["limit"]
            else:
                shared["compute_budget"] = {"max_paths": 1}
        return shared

    out = tmp_path / "invalid"
    with pytest.raises(wc.WorkflowError, match=field) as caught:
        ts.run_tolerance(spec, out, build=build, draw_only=draw_only, plan_only=not draw_only)
    assert caught.value.code == "SPEC_INVALID" and caught.value.details["sample_id"] == "s0001"
    assert not out.exists()


@requires_engine
@pytest.mark.parametrize("section", ["compensators", "conditions"])
def test_compensation_cannot_move_the_acceptance_limit(tmp_path, section):
    spec = _engine_spec()
    spec["compensation"] = {section: [{"ops": [{"op": "set_target", "target_id": "transmitted_power",
                                                "changes": {"minimum": "$value"}}]}]}
    with pytest.raises(wc.WorkflowError, match="set_target"):
        ts.plan_tolerance(spec, tmp_path / "invalid")
    assert not (tmp_path / "invalid").exists()
    ts.plan_tolerance(spec, tmp_path / "ignored", compensation=False)
    assert ts.verify_samples(tmp_path / "ignored")["status"] == "REPRODUCED"
    ts.run_tolerance(spec, tmp_path / "drawn", compensation=False, draw_only=True)
    assert ts.verify_samples(tmp_path / "drawn")["status"] == "REPRODUCED"


@requires_engine
def test_archive_reader_rejects_criterion_edits_before_exposing_physical_samples(tmp_path):
    ts.draw_tolerance(_engine_spec(), tmp_path)
    study = wc.read_json(tmp_path / "study.json")
    study["normalized"]["parameters"][0]["ops"] = _criterion_spec()["parameters"][0]["ops"]
    wc.write_json(tmp_path / "study.json", study)
    with pytest.raises(wc.WorkflowError, match="set_target") as caught:
        ts.read_physical_samples(tmp_path)
    assert caught.value.code == "SAMPLES_INVALID"


@pytest.mark.parametrize(("maximum", "omit_parameters"), [(20, False), (20, True), ("20.0", True)])
@requires_engine
@requires_numpy
def test_grouped_transform_keeps_engine_normalized_assessment(tmp_path, maximum, omit_parameters):
    from tests import dfx_fixtures_dfa as fx

    project = fx.touching_project()
    project["components"][2]["nominal_pose"]["position_mm"][2] = 6.0  # leave a real air gap
    target = {"target_id": "spot", "metric": "spot_rms_mm", "observation_id": "image",
              "maximum": maximum, "unit": "mm", "wavelength_nm": 587.5618}
    if not omit_parameters:
        target["parameters"] = []
    project["targets"] = [target]
    spec = {"seed": 17, "samples": 2,
            "parameters": [{"name": "dx", "unit": "mm", "ops": [
                {"op": "transform", "selector": {"ids": ["B"]}, "frame": {"component": "B"},
                 "translation_mm": ["$value", 0, 0]}]}],
            "physical_groups": [_group("dx", "shared", 0.005, {"value": ["dx"]})]}
    ts.plan_tolerance(spec, tmp_path, base=project)
    request = wc.read_json(tmp_path / "requests" / "s0001.json")
    assert request["project"]["targets"] == [{**target, "maximum": 20.0, "parameters": []}]
    assert groups.assessment_fields(request["project"]) == groups.assessment_fields(project)
    assert ts.verify_samples(tmp_path)["status"] == "REPRODUCED"


@pytest.mark.parametrize(("before", "after"), [
    ({"maximum": 1}, {"maximum": True}),
    ({"minimum": False}, {"minimum": 0.0}),
    ({"maximum": "20"}, {"maximum": 20.0000001}),
    ({"wavelength_nm": 550}, {"wavelength_nm": 551}),
    ({"parameters": [{"key": "mode", "value": "20"}]}, {"parameters": [{"key": "mode", "value": 20}]}),
    ({"parameters": [{"key": "mode", "value": 1}]}, {"parameters": [{"key": "mode", "value": True}]}),
])
def test_assessment_does_not_coerce_booleans_or_string_parameters_or_round_limits(before, after):
    with pytest.raises(wc.WorkflowError, match="targets"):
        groups.check_assessment({"targets": [before]}, {"targets": [after]}, "s0001")


@pytest.mark.parametrize("changed", [True, "1", 1.0, 2])
def test_assessment_budget_limits_are_strict_integers(changed):
    with pytest.raises(wc.WorkflowError, match="compute_budget"):
        groups.check_assessment({"compute_budget": {"max_paths": 1}},
                                {"compute_budget": {"max_paths": changed}}, "s0001")


def test_assessment_defaults_and_sorted_metric_parameters_do_not_change_the_project():
    before = {"targets": [{"minimum": None, "wavelength_nm": "550", "parameters": [
        {"key": "z", "value": 1}, {"key": "a", "value": "1"}]}], "compute_budget": {"max_paths": None}}
    original = deepcopy(before)
    after = {"targets": [{"wavelength_nm": 550.0, "parameters": [
        {"key": "a", "value": "1"}, {"key": "z", "value": 1.0}]}]}
    groups.check_assessment(before, after, "s0001")
    groups.check_assessment({}, {"targets": [], "compute_budget": {}}, "s0001")
    assert before == original
