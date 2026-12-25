"""Lens starts on synthetic native prescriptions. No catalog or Lens installation required."""
from __future__ import annotations

import copy
import importlib.util
import json
import math

import pytest

from os_optics_kit import architecture as ar, edit_project, lens_mutations, workflow_common as wc
from os_optics_kit.tree import api
from tests import lens_export_fixtures as fx

engine = pytest.mark.skipif(importlib.util.find_spec("os_optics") is None, reason="requires the Engine")


def profile():
    return {"wavelength_nm": 550, "waist_radius_mm": 0.8, "image_distance_mm": 48,
            "groups": [{"power_per_mm": 0.02, "diameter_mm": 12, "center_thickness_mm": 4,
                        "material": {"constant_index": 1.5, "valid_band_nm": [400, 700]}}]}


def recovery(budget=25):
    return {"max_evaluations": budget, "efl_mm": {"goal": 45, "tolerance": 0.001},
            "radii": [{"model_id": "G1", "surface_id": "S1", "bounds_mm": [20, 90]}]}


def donor(lens=None):
    source = fx.source()
    project = fx.project([source, fx.component("L1", "L1", 0)], [lens or fx.biconvex()], [fx.observation("image", 50)])
    return {"project": project, "source_id": source["instance_id"], "components": ["L1"], "plane": "image",
            "wavelength_nm": 587.5618}


SPLIT = {"op": "split", "model_id": "G1", "new_id": "G1B", "gap_mm": 0.5, "fraction": 0.5}
SUBSTITUTE = {"op": "substitute", "model_id": "L1", "from_surface_id": "S1", "to_surface_id": "S2",
              "material_id": "F2"}


def test_help_without_engine_and_invalid_boundaries(capsys, tmp_path):
    assert ar.main(["--help"]) == 0
    assert "--parent" in capsys.readouterr().out
    for bad in (recovery(True), recovery(0), dict(recovery(), mature_score=0.2),
                dict(recovery(), efl_mm={"goal": 4.5, "tolerance": 0}),
                dict(recovery(), radii=[{**recovery()["radii"][0], "bounds_mm": [-100, 60]}])):
        with pytest.raises(wc.WorkflowError) as error:
            ar.run(dict(profile(), recovery=bad), tmp_path)
        assert error.value.code == "SPEC_INVALID"
    assert not list(tmp_path.iterdir())


@engine
def test_profile_powers_and_stop_are_physical_and_independent_of_ids(tmp_path):
    spec = profile()
    positive = spec["groups"][0]
    spec["groups"] = [dict(positive, power_per_mm=-0.005),
                      {"gap_mm": 4, "opening_diameter_mm": 5}, dict(positive, gap_mm=5)]
    record = ar.run(spec, tmp_path)
    assert record["reason"] == "TRACED"
    order = record["final"]
    assert order["signature"] == [["SURFACE_SEQUENCE", 1, -1], ["APERTURE_STOP", 0, 0], ["SURFACE_SEQUENCE", 1, 1]]
    assert [g["power_per_mm"] for g in order["groups"]] == pytest.approx([-0.005, 0, 0.02], rel=0.002)
    assert order["system"]["vertex_gaps_mm"] == pytest.approx([4, 5])
    assert record["trace"]["arrivals"][0]["lineage"] == order["direct_path"]
    assert record["trace"]["requirements"]["declared"] is False
    assert record["trace"]["arrivals"][0]["power_W"] is None


@engine
def test_split_recover_and_trace_with_verified_parent(tmp_path):
    seed = ar.run(profile(), tmp_path / "seed", branch="seed", workspace=tmp_path)
    donor_path = tmp_path / "seed/trial/project.json"
    before = donor_path.read_bytes()
    spec = {"project": "seed/trial/project.json", "components": ["G1"], "source_id": "SRC", "plane": "image",
            "wavelength_nm": 550, "mutations": [SPLIT], "recovery": recovery()}
    out = tmp_path / "child"
    result = ar.run(spec, out, spec_dir=tmp_path, branch="child", parent="seed", workspace=tmp_path)
    assert donor_path.read_bytes() == before
    assert result["reason"] == "RECOVERED"
    assert result["origin"]["first_order"]["signature"] == seed["final"]["signature"]
    assert result["start"]["signature"] == 2 * seed["final"]["signature"]
    assert result["start"]["system"]["output_plane_mm"] == seed["final"]["system"]["output_plane_mm"]
    assert result["start"]["system"]["vertex_gaps_mm"] == pytest.approx([0.5])
    assert result["start"]["system"]["efl_mm"] == pytest.approx(50, rel=0.002)
    assert result["final"]["system"]["efl_mm"] == pytest.approx(45, abs=0.001)
    counts = result["search"]["counts"]
    history = (out / "recovery/history.jsonl").read_text(encoding="utf-8").splitlines()
    assert 1 < counts["evaluations"] == len(history) <= counts["max_evaluations"] == 25
    assert counts["verification_evaluations"] == 1
    arrival = result["trace"]["arrivals"][0]
    assert arrival["on_path"] and len(arrival["lineage"]) == 4
    assert arrival["pupil_ray_count"] == arrival["pupil_rays_arrived"] > 0
    assert arrival["pupil_rms_radius_mm"] > 0
    assert wc.read_json(out / "trial/project.json") == wc.read_json(out / "recovery/best-project.json")
    replay = edit_project.apply_edits(json.loads(before), wc.read_json(out / "edits.json")["ops"])["project"]
    assert "paraxial" not in replay["optical_models"][0]["model"]
    assert replay == wc.read_json(out / "recovery/spec.json")["project"]
    node = api.show("child", workspace=tmp_path)["identity"]
    assert node["parents"] == [seed["commit"]["node_id"]]
    assert {a["role"] for a in node["artifacts"]} >= {"architecture", "origin", "edits", "optimize-history"}
    with pytest.raises(wc.WorkflowError) as error:
        ar.run(spec, tmp_path / "mismatch", spec_dir=tmp_path, parent="child", branch="new", workspace=tmp_path)
    assert error.value.code == "DONOR_MISMATCH"


@engine
def test_budget_exit_keeps_the_failed_trial_in_the_tree(tmp_path, capsys):
    path = wc.write_json(tmp_path / "request.json", dict(profile(), recovery=recovery(1)))
    out = tmp_path / "out"
    assert ar.main([str(path), "--out", str(out), "--branch", "try", "--workspace", str(tmp_path)]) == 2
    summary = json.loads(capsys.readouterr().out)
    assert summary["reason"] == "FIRST_ORDER_OUTSIDE_TOLERANCE"
    assert summary["counts"]["evaluations"] == summary["counts"]["max_evaluations"] == 1
    report = wc.read_json(out / "architecture.json")
    assert report["search"]["status"] == "STOPPED"
    assert report["comparisons"][0]["agree"] is False
    assert report["trace"]["arrivals"][0]["on_path"]
    assert api.resolve("try", workspace=tmp_path) == summary["commit"]["node_id"]
    assert (out / "trial/project.json").exists()
    with pytest.raises(wc.WorkflowError) as error:
        ar.run(profile(), out)
    assert error.value.code == "OUTPUT_EXISTS"


@engine
def test_same_topology_bend_and_progressive_asphere_removal():
    project = donor(fx.even_asphere("L1"))["project"]
    original = copy.deepcopy(project)
    before = project["optical_models"][0]["model"]["surfaces"]
    bend = {"op": "bend", "model_id": "L1", "delta_curvature_per_mm": 0.001}
    partial = {"op": "spherize", "model_id": "L1", "surface_id": "S1", "fraction": 0.5}
    changed, _, _ = lens_mutations.mutate(project, ["L1"], [bend, partial])
    assert original == project
    faces = changed["optical_models"][0]["model"]["surfaces"]
    for new, old in zip(faces, before):
        assert 1 / float(new["radius_mm"]) - 1 / float(old["radius_mm"]) == pytest.approx(0.001)
    assert float(faces[0]["conic"]) == pytest.approx(-0.6)
    assert float(faces[0]["aspheric_coefficients"][0]) == pytest.approx(-1e-6)
    final, _, _ = lens_mutations.mutate(changed, ["L1"], [dict(partial, fraction=1)])
    sphere = final["optical_models"][0]["model"]["surfaces"][0]
    assert "conic" not in sphere and "aspheric_coefficients" not in sphere
    request = {"components": ["L1"], "wavelength_nm": 587.5618}
    assert ar._measure(project, request)["signature"] == ar._measure(final, request)["signature"]


@engine
def test_invalid_split_shared_and_cemented_models_refused():
    project = donor()["project"]
    for op in (dict(SPLIT, model_id="L1", gap_mm=6), dict(SPLIT, model_id="L1", fraction=0),
               dict(SPLIT, model_id="L1", new_id="L1")):
        with pytest.raises(wc.WorkflowError):
            lens_mutations.mutate(project, ["L1"], [op])
    doublet = donor(fx.cemented_doublet("L1"))["project"]
    with pytest.raises(wc.WorkflowError, match="singlet"):
        lens_mutations.mutate(doublet, ["L1"], [dict(SPLIT, model_id="L1")])
    project["components"].append(fx.component("other", "L1", 12))
    with pytest.raises(wc.WorkflowError, match="exactly one placement"):
        lens_mutations.mutate(project, ["L1"], [dict(SPLIT, model_id="L1")])


def reviewed_donor(tmp_path):
    spec = donor()
    path = tmp_path / "published.json"
    data = json.dumps(spec["project"], indent=1).encode()
    path.write_bytes(data.replace(b"\n", b"\r\n"))
    review = {"ok": True, "snapshot": {"id": "deadbeef" * 2}, "result": {
        "record_id": "lens-000000000001", "revision": 2, "configuration_id": None, "record_hash": "a" * 64,
        "native_project": {"sha256": wc.sha256_bytes(data), "engine_version": "synthetic"},
        "provenance": {"type": "self_built", "reference": "Synthetic singlet"},
        "material_validation": "NOT_PERFORMED", "license": None, "unconfirmed": ["license"], "media": [
            {"model_id": "L1", "from_surface_id": "S1", "to_surface_id": "S2", "material_id": "N-BK7"}
        ]}}
    spec.update(project=path.name, lens=review, reuse_review="Self-authored test optic for local simulation")
    return spec


@engine
def test_lens_substitution_keeps_original_terms_and_material_only_stage(tmp_path):
    spec = reviewed_donor(tmp_path)
    source = tmp_path / spec["project"]
    data = source.read_bytes()
    spec["mutations"] = [SUBSTITUTE, {"op": "bend", "model_id": "L1", "delta_curvature_per_mm": 0.002}]
    out = tmp_path / "experiment"
    result = ar.run(spec, out, spec_dir=tmp_path)
    assert source.read_bytes() == data
    assert (out / "origin.json").read_bytes() == data
    assert result["origin"]["lens"] == spec["lens"]
    assert result["origin"]["lens_source_verification"] == "UNVERIFIED"
    assert result["origin"]["reuse_review"] == spec["reuse_review"]
    assert result["reason"] == "TRACED"
    assert result["final"]["groups"][0]["media"] == ["F2"]
    candidate = wc.read_json(out / "materials.json")
    assert wc.sha256_file(out / "materials.json") == result["materials_sha256"]
    expected = json.loads(data)
    assert expected == wc.read_json(out / "origin.json")
    expected["optical_models"][0]["model"]["media"][0] = "F2"
    assert candidate == expected
    assert candidate != wc.read_json(out / "trial/project.json")


@engine
def test_failed_replacement_held_with_original_and_reason(tmp_path):
    spec = reviewed_donor(tmp_path)
    spec["mutations"] = [dict(SUBSTITUTE, material_id="absent")]
    out = tmp_path / "refusal"
    with pytest.raises(wc.WorkflowError, match="absent"):
        ar.run(spec, out, spec_dir=tmp_path)
    failure = wc.read_json(out / "architecture.json")
    assert failure["status"] == "REFUSED" and failure["stage"] == "materials"
    assert failure["inputs"]["mutations"] == spec["mutations"]
    assert failure["origin"]["lens"] == spec["lens"]
    assert not (out / "trial").exists()
    assert not (out / "recovery").exists()


def test_lens_review_preserves_an_unlocated_publication_and_missing_license(tmp_path):
    spec = reviewed_donor(tmp_path)
    review = spec["lens"]
    info = review["result"]
    info.update(provenance={"type": "patent", "reference": "US1234567"}, unconfirmed=["provenance.locator", "license"])
    spec["lens"] = wc.write_json(tmp_path / "review.json", review).name
    assert ar._review(spec, tmp_path, info["native_project"]["sha256"]) == review


@pytest.mark.parametrize("change", [
    {"provenance": {"type": "patent"}},
    {"provenance": {"type": "patent", "reference": "US1234567"}},
    {"provenance": {"type": "paper", "reference": "Title", "locator": ""}},
    {"provenance": {"type": "other", "reference": "Title"}},
    {"license": {"attribution": "A", "redistribution": " ", "notice_paths": []}, "unconfirmed": []},
    {"license": {"attribution": "A", "redistribution": "Terms", "notice_paths": "LICENSE"}, "unconfirmed": []},
    {"unconfirmed": []}, {"unconfirmed": "license"}, {"unconfirmed": ["license", "media"]},
    {"media": None}, {"media": [{}]}, {"material_validation": "VERIFIED"},
    {"record_id": 1}, {"record_hash": " "}, {"configuration_id": False},
])
def test_lens_review_rejects_inconsistent_evidence_before_running_the_engine(tmp_path, change):
    spec = reviewed_donor(tmp_path)
    spec["lens"]["result"].update(change)
    with pytest.raises(wc.WorkflowError) as exc:
        ar.run(spec, tmp_path / "out", spec_dir=tmp_path)
    assert exc.value.code == "SPEC_INVALID"
    assert not (tmp_path / "out/trial").exists()


@engine
def test_lens_media_belong_to_the_original_file_even_when_the_file_hash_matches(tmp_path):
    spec = reviewed_donor(tmp_path)
    info = spec["lens"]["result"]
    info.update(license={"attribution": "A", "redistribution": "Terms", "notice_paths": ["LICENSE"]}, unconfirmed=[])
    original = wc.read_json(tmp_path / spec["project"])
    material = original["model_materials"][0]
    material["display_name"] = "Crown α"
    data = json.dumps(original).encode()
    (tmp_path / spec["project"]).write_bytes(data)
    info["native_project"]["sha256"] = wc.sha256_bytes(data)
    gap = info["media"][0]
    gap["material_sha256"] = wc.sha256_bytes(json.dumps(
        material, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
    assert ar.run(spec, tmp_path / "ok", spec_dir=tmp_path)["origin"]["lens"] == spec["lens"]
    for j, rows in enumerate([[dict(gap, material_sha256="f" * 64)], [dict(gap, material_id="F2")],
                              [dict(gap, from_surface_id="S2")], [gap, gap],
                              [dict(gap, copied_from={"catalog_version": "other"})]]):
        stale = copy.deepcopy(spec)
        stale["lens"]["result"]["media"] = rows
        with pytest.raises(wc.WorkflowError) as exc:
            ar.run(stale, tmp_path / str(j), spec_dir=tmp_path)
        assert exc.value.code == "DONOR_MISMATCH"
        assert not (tmp_path / str(j) / "trial").exists()


@engine
def test_lens_configured_material_rejection_keeps_the_source_and_problem(tmp_path, capsys):
    spec = reviewed_donor(tmp_path)
    project = wc.read_json(tmp_path / spec["project"])
    project["configurations"] = [{"configuration_id": key, "label": key} for key in ("wide", "tele")]
    data = json.dumps(project).encode()
    (tmp_path / spec["project"]).write_bytes(data)
    info = spec["lens"]["result"]
    info["native_project"]["sha256"] = wc.sha256_bytes(data)
    info["configuration_id"] = "wide"
    spec.update(configuration="wide", mutations=[dict(SUBSTITUTE, material_id="F2-REV")],
                materials=[dict(fx.MATERIALS[1], material_id="F2-REV", dispersion={"kind": "UNKNOWN"})])
    out = tmp_path / "refusal"
    path = wc.write_json(tmp_path / "request.json", spec)
    assert ar.main([str(path), "--out", str(out)]) == 4
    error = json.loads(capsys.readouterr().err)["error"]
    assert error["code"] == "PROJECT_REJECTED"
    assert error["problems"][0]["code"] == "PROJECT_INVALID"
    result = wc.read_json(out / "architecture.json")
    assert result["status"] == "REFUSED" and result["stage"] == "materials"
    assert result["error"] == error and result["origin"]["lens"] == spec["lens"]
    assert result["materials_sha256"] == wc.sha256_file(out / "materials.json")
    assert (out / "origin.json").read_bytes() == data
    assert not (out / "trial").exists() and not (out / "recovery").exists()


def test_lens_hash_state_and_review_are_required_before_work(tmp_path):
    spec = reviewed_donor(tmp_path)
    for i, invalid in enumerate([dict(spec, configuration="other"), dict(spec, reuse_review="")]):
        with pytest.raises(wc.WorkflowError):
            ar.run(invalid, tmp_path / str(i), spec_dir=tmp_path)
    with (tmp_path / spec["project"]).open("ab") as handle:
        handle.write(b" ")
    with pytest.raises(wc.WorkflowError) as caught:
        ar.run(spec, tmp_path / "hash", spec_dir=tmp_path)
    assert caught.value.code == "DONOR_MISMATCH"


@engine
def test_protection_preserves_failed_requirement_but_does_not_rank_by_it(tmp_path):
    spec = donor()
    spec["project"]["targets"] = [{"target_id": "excess", "metric": "power_W", "observation_id": "image",
                                   "unit": "W", "minimum": 100, "parameters": []}]
    spec["recovery"] = {"radii": [{"model_id": "L1", "surface_id": "S1", "bounds_mm": [35, 80]}],
                        "efl_mm": {"goal": 49.25, "tolerance": 0.01}, "max_evaluations": 1}
    result = ar.run(spec, tmp_path)
    assert result["reason"] == "RECOVERED"
    assert result["trace"]["status"] == "FAIL"
    assert result["trace"]["requirements"]["unmet"] == ["excess"]
    assert result["search"]["counts"]["evaluations"] == 1


@engine
def test_an_upstream_arrival_cannot_substitute_for_transmission(tmp_path):
    spec = donor()
    spec["project"]["observations"] = [fx.observation("image", -10.0)]
    result = ar.run(spec, tmp_path)
    assert result["reason"] == "NO_DIRECT_PUPIL_ARRIVAL"
    assert result["trace"]["arrivals"][0]["on_path"] is False


def test_partial_scope_or_unreproduced_trace_cannot_exit_as_recovered():
    result = {"trace": {"execution": {"complete": False}, "error": None, "in_model_scope": False},
              "final": {}, "search": {"status": "STOPPED", "verification": {"reproduction": {"status": "MISMATCH"}}}}
    assert ar._exit(result, recovery()) == ("PARTIAL", "PARTIAL_TRACE")
    result["trace"]["execution"]["complete"] = True
    assert ar._exit(result, recovery())[0] == "OUT_OF_MODEL_SCOPE"
    result["trace"]["in_model_scope"] = True
    assert ar._exit(result, recovery())[1] == "REPRODUCTION_MISMATCH"


@engine
def test_two_radii_recover_efl_and_bfl_in_one_budget(tmp_path):
    spec = recovery(55)
    spec.update(efl_mm={"goal": 50, "tolerance": 0.001}, bfl_mm={"goal": 48.6, "tolerance": 0.001})
    spec["radii"].append({"model_id": "G1", "surface_id": "S2", "bounds_mm": [-75, -30]})
    result = ar.run(dict(profile(), recovery=spec), tmp_path)
    assert result["reason"] == "RECOVERED"
    assert result["search"]["counts"]["evaluations"] <= 55
    assert [row["engine"] for row in result["comparisons"]] == pytest.approx([50, 48.6], abs=0.001)
    assert all(row["agree"] for row in result["comparisons"])


@engine
def test_compound_split_preserves_stop_and_external_vertices(tmp_path):
    project = fx.compound_project()
    del project["optical_models"][0]["model"]["members"][2:]
    del project["optical_models"][3:]
    spec = dict(donor(), project=project, components=["OBJ"],
                mutations=[dict(SPLIT, model_id="OBJ-L1", new_id="L1B")])
    result = ar.run(spec, tmp_path)
    assert result["reason"] == "TRACED"
    assert [g["member"] for g in result["final"]["groups"]] == ["L1", "L1B", "STOP"]
    trial = wc.read_json(tmp_path / "trial/project.json")
    members = trial["optical_models"][0]["model"]["members"]
    assert members[1]["pose"]["position_mm"] == [0, 0, 2.25]
    assert members[2] == project["optical_models"][0]["model"]["members"][1]
    assert result["trace"]["arrivals"][0]["on_path"]


@engine
def test_a_derived_envelope_follows_a_bent_member_and_a_stated_one_refuses_it():
    project = fx.compound_project()
    del project["optical_models"][0]["model"]["members"][1:]
    del project["optical_models"][2:]
    entry, member = project["optical_models"]
    envelope = entry["model"]["envelope"]
    rear = member["model"]["surfaces"][-1]
    # The envelope ends at the rear vertex. Bent until its rim lies behind the vertex, that surface needs more.
    envelope.update(z_max_mm=rear["vertex_z_mm"], status="DERIVED")
    bend = {"op": "bend", "model_id": member["model_id"], "delta_curvature_per_mm": 0.03 - 1 / float(rear["radius_mm"])}
    changed, _, record = lens_mutations.mutate(project, ["OBJ"], [bend])
    unit = changed["optical_models"][0]["model"]
    edge = float(member["model"]["edge_radius_mm"])
    sag = 0.03 * edge ** 2 / (1 + math.sqrt(1 - (0.03 * edge) ** 2))
    assert float(unit["envelope"]["z_max_mm"]) == pytest.approx(float(rear["vertex_z_mm"]) + sag, abs=2e-6)
    assert unit["envelope"]["z_min_mm"] == envelope["z_min_mm"]
    assert edit_project.apply_edits(project, record["ops"])["project"] == changed  # the record holds the whole edit
    envelope["status"] = "NOMINAL"
    with pytest.raises(wc.WorkflowError) as refused:
        lens_mutations.mutate(project, ["OBJ"], [bend])
    assert "MEMBER_OUTSIDE_ENVELOPE" in json.dumps(refused.value.as_dict())


@engine
def test_material_edition_keeps_configurations_until_after_audit(tmp_path):
    spec = donor()
    spec["project"]["configurations"] = [
        {"configuration_id": "one", "label": "One",
         "component_poses": [{"instance_id": "L1", "nominal_pose": fx.component("L1", "L1", 1)["nominal_pose"]}]}]
    spec.update(configuration="one", materials=[dict(fx.MATERIALS[1], material_id="F2-REV")],
                mutations=[dict(SUBSTITUTE, material_id="F2-REV")])
    result = ar.run(spec, tmp_path)
    audit = wc.read_json(tmp_path / "materials.json")
    assert audit["configurations"] == spec["project"]["configurations"]
    assert audit["model_materials"][:-1] == spec["project"]["model_materials"]
    assert audit["model_materials"][-1]["material_id"] == "F2-REV"
    assert result["final"]["system"]["input_plane_mm"] == [0, 0, 1]
    assert result["origin"]["first_order"]["system"]["efl_mm"] == pytest.approx(49.25, abs=0.01)
    assert result["final"]["system"]["efl_mm"] == pytest.approx(41.14, abs=0.01)
    assert result["reason"] == "TRACED"
