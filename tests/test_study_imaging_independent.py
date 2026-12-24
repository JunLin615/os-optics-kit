"""Each imaging operation with only its own inputs, combinations outside both presets, and the presets themselves.

The readings are synthetic. They exercise settings, labels and decisions, never optical accuracy.
"""
from __future__ import annotations

from copy import deepcopy
import json
import math

import pytest

from os_optics_kit import cli, geometry3d as geo, workflow_common as wc
from os_optics_kit.delivery.native import physical_key
from os_optics_kit.study.imaging import fields, prepare, task_profile
from os_optics_kit.study.imaging.assemblies import assemble, batch
from os_optics_kit.study.imaging.comparison import compare
from os_optics_kit.study.imaging.evidence import collect
from os_optics_kit.study.imaging.focus import focus, moves, offsets, qualify, resolve
from os_optics_kit.study.imaging.geometry import geometry
from os_optics_kit.study.imaging.grids import calibrate
from os_optics_kit.study.imaging.measurement import consume, evaluate, request
from os_optics_kit.study.imaging.prescription import layout
from os_optics_kit.study.imaging.profile import PROFILE, check_profile
from os_optics_kit.study.imaging.workload import manifest, replay_cycles
from scripts.common_plane_fixture import FIXTURE, SYNTHETIC, envelope, measured, nested
from tests.test_study_assemblies import PROBE, VERSION, engine, fixture, need_snapshot
from tests.test_study_common_plane import design
from tests.workflow_fixtures import ROOT, invoke

V4 = ROOT / "docs/farema/optics-v0.4.json"
#: Everything one measurement needs. No batch, grid, yield, travel, limit or tolerance.
ALONE = {"schema": PROFILE, "task": "bench", "wavelengths_nm": [486.13, 587.56, 656.27], "incident_weights": [.25, .5, .25],
         "chief_nm": 587.56, "field_radii": [0, 1], "azimuths_deg": [0, 90], "image_sign": 1, "pupil_samples": [128],
         "f0_mm": 16, "height_mm": 4, "frequency_cyc_per_mm": 50}


def lens(profile):
    doc, catalog = wc.read_json(PROBE), {"version": VERSION}
    return {"project": doc, "key": physical_key(doc, catalog), "catalog": catalog, "profile": check_profile(profile)}


def manufactured(profile, unit=0, seed=7):
    d = lens(profile)
    return assemble(d, batch(d["profile"], "search", "bench", seed, count=unit + 1), unit)


def run(tmp_path, action, out, *args, expected=0):
    path = tmp_path / out
    code, summary, err = invoke(cli.main, ["study", "imaging", action, *map(str, args), "--out", str(path)])
    assert code == expected, (summary, err)
    return (summary, wc.read_json(path)) if code != 4 else json.loads(err)["error"]


# One measurement ------------------------------------------------------------------------------------------------------

@engine
def test_one_density_measures_and_decides_without_any_study_setting_or_convergence_claim(tmp_path):
    a = assemble(lens(ALONE))
    r = evaluate(a, 0, SYNTHETIC, measured)
    assert [level["samples"] for level in r["levels"]] == [128] and r["comparisons"] == []
    assert r["status"] == "MEASURED" and r["convergence"] == "NOT_CHECKED" and r["sampling_qualification"] is None
    assert r["min_mtf"] == pytest.approx(1 / 3)
    # No limit was declared, so nothing was accepted.
    assert r["outcome"] == "NOT_ASSESSED" and "base_min_mtf" in r["limits_not_declared"]
    assert set(r["gates"]) == {"order", "solids"}
    for limit, outcome in ((.3, "PASS"), (.35, "FAIL")):
        r = evaluate(assemble(lens({**ALONE, "base_min_mtf": limit})), 0, SYNTHETIC, measured)
        assert (r["status"], r["outcome"], r["convergence"]) == ("MEASURED", outcome, "NOT_CHECKED")
        assert "converged" not in wc.canonical_json(r).lower()
    # The same calls through files.
    unit, src = wc.write_json(tmp_path / "a.json", a), wc.write_json(tmp_path / "src.json", SYNTHETIC)
    _, q = run(tmp_path, "request", "q.json", unit, "--producer", src, "--samples", 128)
    assert q == request(a, 0, 128, SYNTHETIC)
    receipts = tmp_path / "receipts"
    wc.write_json(receipts / (q["request_hash"] + ".json"), measured(q))
    summary, doc = run(tmp_path, "evaluate", "r.json", unit, "--producer", src, "--receipts", receipts)
    assert doc == evaluate(a, 0, SYNTHETIC, measured)
    assert summary["status"] == "COMPLETED" and summary["convergence"] == "NOT_CHECKED"
    assert summary["outcome"] == "NOT_ASSESSED" and summary["measurement_status"] == "MEASURED"


@engine
def test_a_fixed_density_keeps_physical_vetoes_and_unresolved_readings():
    a = assemble(lens({**ALONE, "base_min_mtf": .1}))
    r = evaluate(a, 0, SYNTHETIC, lambda s: envelope(s, "UNKNOWN", reason="PHASE_UNDERSAMPLED"))
    assert (r["status"], r["outcome"], r["min_mtf"], r["reason"]) == ("UNKNOWN", "UNKNOWN", None, "PHASE_UNDERSAMPLED")
    proof = {"kind": "INDEPENDENT_PHYSICAL_VETO", "surface": "STOP", "field": "f001", "evidence": "opaque fixture"}
    r = evaluate(a, 0, SYNTHETIC, lambda s: envelope(s, "OBSTRUCTED", reason="blocked", proof=proof))
    assert (r["status"], r["outcome"]) == ("PHYSICAL_VETO", "FAIL")
    thick = assemble(lens({**ALONE, "min_glass_mm": 50}))
    r = evaluate(thick, 0, SYNTHETIC, lambda s: pytest.fail("a mechanical failure needs no measurement"))
    assert (r["status"], r["outcome"]) == ("PHYSICAL_VETO", "FAIL")


@engine
def test_fixed_readings_cannot_be_relabeled_as_converged_or_the_reverse():
    p = {**ALONE, "base_min_mtf": .1}
    fixed = evaluate(manufactured({**p, "sigma": {"air_mm": .001}}), 0, SYNTHETIC, measured)
    pair = {**p, "sigma": {"air_mm": .001}, "pupil_samples": [64, 128], "mtf_tolerance": .005, "illumination_tolerance": .01}
    refined = evaluate(manufactured(pair), 0, SYNTHETIC, measured)
    assert refined["status"] == "CONVERGED" and "convergence" not in refined

    def forge(row, **changes):
        body = {k: v for k, v in {**row, **changes}.items() if k != "position_sha256" and v is not ...}
        return {**body, "position_sha256": wc.canonical_digest(body)}

    profile = check_profile({**p, "sigma": {"air_mm": .001}})
    assert resolve(profile, [fixed], shifts_mm=[0])["convergence"] == "NOT_CHECKED"
    for changes in ({"status": "CONVERGED"}, {"convergence": ...}, {"convergence": "CONVERGED"},
                    {"sampling_qualification": {"basis": "none", "evidence_sha256": "0" * 64}}):
        with pytest.raises(wc.WorkflowError):
            resolve(profile, [forge(fixed, **changes)], shifts_mm=[0])
    with pytest.raises(wc.WorkflowError):
        resolve(check_profile(pair), [forge(refined, status="MEASURED")], shifts_mm=[0])


@engine
def test_every_density_can_be_inspected_and_the_last_pair_decides():
    p = {**ALONE, "pupil_samples": [64, 128, 256], "mtf_tolerance": .005, "illumination_tolerance": .01, "base_min_mtf": .2}

    def late(sample):
        return measured(sample, mtf=(.4, .4) if sample["labels"]["imaging"]["pupil_samples"] < 256 else (.42, .4))

    a = assemble(lens(p))
    r = evaluate(a, 0, SYNTHETIC, late)
    assert r["status"] == "CONVERGED" and len(r["levels"]) == 2 and r["min_mtf"] == .4
    r = evaluate(a, 0, SYNTHETIC, late, settings={"refinement": "all"})
    assert r["status"] == r["outcome"] == "UNKNOWN" and len(r["levels"]) == 3
    assert [c["converged"] for c in r["comparisons"]] == [True, False]
    # The caller's own tolerance decides.
    r = evaluate(a, 0, SYNTHETIC, late, settings={"refinement": "all", "mtf_tolerance": .02})
    assert r["status"] == "CONVERGED" and len(r["levels"]) == 3 and r["min_mtf"] == .4
    with pytest.raises(wc.WorkflowError, match="mtf_tolerance"):
        evaluate(assemble(lens({**ALONE, "pupil_samples": [64, 128]})), 0, SYNTHETIC, measured)


def test_each_operation_names_only_the_settings_it_lacks():
    check_profile(ALONE)
    p = lens(ALONE)
    with pytest.raises(wc.WorkflowError, match="sigma"):
        assemble(p, batch(p["profile"], "search", "x", 1, count=1), 0)
    with pytest.raises(wc.WorkflowError, match="half_stroke_um"):
        moves(p["profile"], 4)
    with pytest.raises(wc.WorkflowError, match="grid, half_stroke_um"):
        calibrate(p["profile"], {})
    for changes in ({"pupil_samples": []}, {"pupil_samples": [128], "refinement": "all"}, {"unknown": 1},
                    {"pupil_samples": [64, 128], "sampling_qualification": {"basis": "x", "evidence_sha256": "0" * 64}},
                    {"sampling_qualification": {"basis": "x"}}, {"sigma": {"radius_mm": .1, "radius_fraction": .1}},
                    {"min_glass_mm": {"N-BK7": 1}}, {"losses": {"interfaces": 0, "bulk": False}}, {"stop_position": "free"}):
        with pytest.raises(wc.WorkflowError):
            check_profile({**ALONE, **changes})
    with pytest.raises(wc.WorkflowError):
        check_profile({k: v for k, v in ALONE.items() if k != "frequency_cyc_per_mm"})
    # JSON has integers that no float can hold.
    for changes in ({"height_mm": 10 ** 400}, {"wavelengths_nm": [10 ** 400]}, {"min_illumination": 10 ** 400},
                    {"incident_weights": [1e308, 1e308, 0]}):
        with pytest.raises(wc.WorkflowError) as refused:
            check_profile({**ALONE, **changes})
        assert refused.value.code == "IMAGING_INVALID"
    with pytest.raises(wc.WorkflowError, match="--count"):
        batch(p["profile"], "search", "x", 1)


@engine
def test_a_project_with_its_own_glass_data_needs_no_catalog_release_or_material_list():
    need_snapshot(VERSION)
    doc = wc.read_json(PROBE)
    d = prepare(doc, ALONE)
    assert d["catalog"]["version"] is None and d["catalog"]["materials"] == ["F2", "N-BK7"]
    assert evaluate(assemble(d), 0, SYNTHETIC, measured)["status"] == "MEASURED"
    doc["model_materials"][0]["dispersion"]["b"][0] = "1.3"
    assert prepare(doc, ALONE)["key"] != d["key"]
    with pytest.raises(wc.WorkflowError, match="catalog material"):
        prepare(doc, ALONE, VERSION)


# Focus ----------------------------------------------------------------------------------------------------------------

@engine
def test_uneven_signed_moves_focus_without_a_zero_stroke_or_doubling(tmp_path):
    p = {**ALONE, "sigma": {"sensor_mm": .001}, "base_min_mtf": .2}
    a = manufactured(p)
    peak = .031

    def read(sample):
        return measured(sample, mtf=(.5 - 2 * abs(sample["labels"]["imaging"]["shift_mm"] - peak), .5))

    shifts = [.05, -.08, .03, .011]
    r = focus(a, None, SYNTHETIC, read, shifts_mm=shifts)
    assert r["shifts_mm"] == sorted(shifts) and r["n"] is None and r["uncompensated"] is None
    assert r["selected"]["shift_mm"] == .03 and r["best_mtf"] == pytest.approx(.498)
    assert r["outcome"] == "PASS" and r["optimum"] == "KNOWN" and r["convergence"] == "NOT_CHECKED"
    # Saved positions can be searched again on any subset, without a new measurement.
    kept = [row for row in r["positions"] if row["shift_mm"] != .03]
    assert resolve(a["profile"], kept, shifts_mm=[-.08, .011, .05])["selected"]["shift_mm"] == .05
    for bad in ([], [0, 0.0], [math.nan], [True]):
        with pytest.raises(wc.WorkflowError):
            moves(p, shifts_mm=bad)
    with pytest.raises(wc.WorkflowError, match="either"):
        moves(p, 2, [0])
    with pytest.raises(wc.WorkflowError, match="outside travel"):
        moves({**p, "half_stroke_um": 40}, shifts_mm=shifts)
    # One axial datum still holds without a reading at zero.
    moved = deepcopy(r["positions"])
    moved[1]["ttl_mm"] = "30"
    moved[1]["position_sha256"] = wc.canonical_digest({k: v for k, v in moved[1].items() if k != "position_sha256"})
    with pytest.raises(wc.WorkflowError, match="axial datum"):
        resolve(a["profile"], moved, shifts_mm=shifts)
    # The command line gives the same record, here at two chosen densities.
    settings = {"pupil_samples": [48, 128], "mtf_tolerance": .001, "illumination_tolerance": .001}
    unit, src = wc.write_json(tmp_path / "a.json", a), wc.write_json(tmp_path / "src.json", SYNTHETIC)
    chosen = wc.write_json(tmp_path / "settings.json", settings)
    for z in shifts:
        for n in (48, 128):
            q = request(a, z, n, SYNTHETIC, settings=settings)
            wc.write_json(tmp_path / "receipts" / (q["request_hash"] + ".json"), read(q))
    summary, doc = run(tmp_path, "focus", "f.json", unit, "--producer", src, "--receipts", tmp_path / "receipts",
                       "--settings", chosen, "--shifts-mm", *shifts)
    assert doc == focus(a, None, SYNTHETIC, read, shifts_mm=shifts, settings=settings)
    assert summary["settings"] == settings  # the printed line says that the profile's sampling was replaced
    assert all(row["status"] == "CONVERGED" for row in doc["positions"]) and "convergence" not in summary


@engine
def test_a_nominal_lens_can_be_checked_through_focus_but_qualifies_only_at_its_own_plane():
    p = check_profile({**ALONE, "half_stroke_um": 100, "sigma": {"air_mm": .001}, "base_min_mtf": .2, "min_passes": 1})
    d = lens(p)

    def read(sample):
        return measured(sample, mtf=(.4 + sample["labels"]["imaging"]["shift_mm"], .6))

    through = focus(assemble(d), 1, SYNTHETIC, read)
    assert through["selected"]["shift_mm"] == .1 and through["unit"] is None
    t = batch(p, "search", "yield", 3, count=2)
    units = [focus(assemble(d, t, i), 1, SYNTHETIC, read) for i in range(2)]
    nominal = evaluate(assemble(d), 0, SYNTHETIC, read)
    q = qualify(p, nominal, units, t)
    assert q["joint"] == "PASS" and q["passed"] == 2 and q["namespace"] == "search"
    assert q["convergence"] == "NOT_CHECKED"
    with pytest.raises(wc.WorkflowError, match="uncompensated nominal"):
        qualify(p, through["positions"][-1], units, t)
    other = evaluate(assemble(d), 0, SYNTHETIC, read, settings={"pupil_samples": [64]})
    with pytest.raises(wc.WorkflowError, match="focus setting"):
        qualify(p, other, units, t)


@engine
@pytest.mark.parametrize("target", [{"target_min_mtf": .38}, {"target_max_ttl_mm": 5}])
def test_a_target_alone_never_passes_a_position_or_a_unit(target):
    p = check_profile({**ALONE, **target, "half_stroke_um": 100, "sigma": {"air_mm": .001}, "min_passes": 1})
    d = lens(p)

    def read(sample):
        return measured(sample, mtf=(.05, .05))

    nominal = evaluate(assemble(d), 0, SYNTHETIC, read)
    assert nominal["outcome"] == "NOT_ASSESSED" and nominal["status"] == "MEASURED"
    t = batch(p, "search", "target", 3, count=1)
    units = [focus(assemble(d, t, 0), 1, SYNTHETIC, read)]
    assert units[0]["outcome"] != "PASS"
    with pytest.raises(wc.WorkflowError, match="every unit is judged on"):
        qualify(p, nominal, units, t)
    # With a limit for the units, the target still decides the nominal lens.
    p = check_profile({**p, "base_min_mtf": .01})
    d = lens(p)
    t = batch(p, "search", "target", 3, count=1)
    q = qualify(p, evaluate(assemble(d), 0, SYNTHETIC, read), [focus(assemble(d, t, 0), 1, SYNTHETIC, read)], t)
    assert (q["count_gate"], q["nominal_target"], q["joint"]) == ("PASS", "FAIL", "FAIL")


# Qualification of one fixed setting -------------------------------------------------------------------------------------

@engine
def test_a_qualified_fixed_density_supports_a_pass_count_and_still_reports_unchecked_convergence():
    p = {**ALONE, "half_stroke_um": 100, "sigma": {"air_mm": .001}, "base_min_mtf": .2, "min_passes": 2, "pupil_samples": [64]}
    a = manufactured(p)
    refined = {"pupil_samples": [128, 256], "mtf_tolerance": .005, "illumination_tolerance": .01}
    evidence = compare(evaluate(a, 0, SYNTHETIC, measured), evaluate(a, 0, SYNTHETIC, measured, settings=refined),
                       mtf_tolerance=.005, illumination_tolerance=.01)
    assert evidence["outcome"] == "PASS" and evidence["basis"] == "FIELDS"
    assert evidence["sides"][0]["convergence"] == "NOT_CHECKED" and "convergence" not in evidence["sides"][1]
    record = {"basis": "64 against 128 and 256 on the development draws", "evidence_sha256": wc.canonical_digest(evidence)}
    p = check_profile({**p, "sampling_qualification": record})
    d = lens(p)
    d["catalog"] = {"version": VERSION}
    t = batch(p, "validation", "fresh", 5, count=2)
    units = [focus(assemble(d, t, i), 1, SYNTHETIC, measured) for i in range(2)]
    assert all(len(row["levels"]) == 1 for unit in units for row in unit["positions"])
    q = qualify(p, evaluate(assemble(d), 0, SYNTHETIC, measured), units, t)
    assert q["joint"] == "PASS" and q["convergence"] == "NOT_CHECKED" and q["sampling_qualification"] == record
    # The record covers its own fields and density only.
    wider = evaluate(assemble(d), 0, SYNTHETIC, measured, settings={"field_radii": [0, .5, 1]})
    assert wider["sampling_qualification"] is None and wider["convergence"] == "NOT_CHECKED"


@engine
def test_uneven_fixed_density_units_replay_from_their_raw_receipts():
    need_snapshot(VERSION)
    p = check_profile({**ALONE, "sigma": {"air_mm": .001}, "base_min_mtf": .2, "min_passes": 1})
    d = prepare(wc.read_json(PROBE), p, VERSION)
    t = batch(p, "development", "replay", 5, count=2)
    settings = {"pupil_samples": [96], "field_radii": [0, .5, 1]}
    options = {"shifts_mm": [-.02, 0, .05], "settings": settings}
    units = [focus(assemble(d, t, i), None, SYNTHETIC, measured, **options) for i in range(2)]
    nominal = evaluate(assemble(d), 0, SYNTHETIC, measured, settings=settings)
    data = collect(d, nominal, units)
    assert data["n"] is None and data["shifts_mm"] == [-.02, 0, .05]
    row = data["designs"][0]["units"][0]["positions"][0]
    assert row["settings"] == settings and row["convergence"] == "NOT_CHECKED" and "levels" not in row
    item = data["designs"][0]
    assert qualify(p, item["nominal"], item["units"], t)["joint"] == "PASS"
    changed = deepcopy(units)
    changed[0]["positions"][0]["convergence"] = "CHECKED"
    with pytest.raises(wc.WorkflowError):
        collect(d, nominal, changed)


# Comparisons ----------------------------------------------------------------------------------------------------------

@engine
def test_field_sets_densities_and_focus_grids_compare_one_at_a_time(tmp_path):
    p = task_profile(V4, "wide-angle")
    assert len(fields(p)) == 17
    denser = {"field_radii": [0, .2, .4, .6, .7, .8, .85, .9, .95, 1]}
    a = manufactured({**p, "base_max_ttl_mm": 200})

    def read(sample, dip=0.0):
        """A dip at r = 0.95 that only the denser field set can see."""
        return measured(sample, mtf=lambda f: [.45 - (dip if f["r"] == .95 else 0), .5])

    def shallow(sample):
        return read(sample, .004)

    def deep(sample):
        return read(sample, .25)

    base = evaluate(a, 0, SYNTHETIC, read)
    limits = {"mtf_tolerance": .005, "illumination_tolerance": .01}
    small = compare(base, evaluate(a, 0, SYNTHETIC, shallow, settings=denser), **limits)
    assert small["outcome"] == "PASS" and small["basis"] == "EXTREMES" and small["fields"] == [17, 37]
    assert small["differences"]["mtf"] == .004
    big = compare(base, evaluate(a, 0, SYNTHETIC, deep, settings=denser), **limits)
    assert big["outcome"] == "FAIL" and big["exceeded"] == ["mtf"] and big["flips"] == ["mtf", "target_mtf"]
    assert big["directions"][0]["mtf"] != big["directions"][1]["mtf"]
    double = evaluate(a, 0, SYNTHETIC, read, settings={"pupil_samples": [128]})
    assert compare(base, double, **limits)["basis"] == "FIELDS"
    dim = evaluate(a, 0, SYNTHETIC, lambda s: measured(s, mtf=(.45, .5), illumination_delta=.02),
                   settings={"pupil_samples": [128]})
    report = compare(base, dim, **limits)
    assert report["outcome"] == "FAIL" and all(name.endswith("/illumination") for name in report["exceeded"])
    assert compare(base, dim, mtf_tolerance=.005)["outcome"] == "PASS"  # reported, not limited
    lost = evaluate(a, 0, SYNTHETIC, lambda s: envelope(s, "UNKNOWN", reason="PHASE_UNDERSAMPLED"),
                    settings={"pupil_samples": [128]})
    assert compare(base, lost, **limits)["outcome"] == "UNKNOWN"

    def tilted(sample):
        shift = sample["labels"]["imaging"]["shift_mm"]
        return measured(sample, mtf=(.4 - abs(shift - .015), .5))

    four, eight = (focus(a, n, SYNTHETIC, tilted) for n in (4, 8))
    report = compare(four, eight, mtf_tolerance=.005)
    assert report["outcome"] == "FAIL" and report["differences"] == {"best_mtf": .015}
    assert report["selected_mm"] == [0, .015] and report["flips"] == []
    uneven = focus(a, None, SYNTHETIC, tilted, shifts_mm=[-.1, .014, .06])
    assert compare(eight, uneven, mtf_tolerance=.005)["outcome"] == "PASS"
    files = [wc.write_json(tmp_path / f"{i}.json", f) for i, f in enumerate((eight, uneven))]
    summary, doc = run(tmp_path, "agreement", "c.json", *files, "--mtf-tolerance", .005)
    assert doc == compare(eight, uneven, mtf_tolerance=.005) and summary["outcome"] == "PASS"
    run(tmp_path, "agreement", "d.json", *files, "--mtf-tolerance", .0001, expected=1)
    with pytest.raises(wc.WorkflowError, match="different lens"):
        compare(four, focus(manufactured({**p, "base_max_ttl_mm": 200}, seed=8), 4, SYNTHETIC, tilted), mtf_tolerance=1)
    with pytest.raises(wc.WorkflowError, match="two full positions"):
        compare(base, four, mtf_tolerance=1)
    forged = {**four, "best_mtf": .5}
    with pytest.raises(wc.WorkflowError, match="changed"):
        compare(forged, eight, mtf_tolerance=.005)


def test_v04_compares_four_and_eight_steps_with_no_pass_flip():
    p = task_profile(V4, "wide-angle")

    def curve(changed):
        fine = offsets(p["half_stroke_um"], 8)[9]
        return lambda i, j, move, value: (.221 if move == fine else .219) if (i, j) in changed else value

    # The synthetic table is written in the scalar form, whose readings have no density of their own.
    def table(ns, n, changed=(), name="v", seed=2):
        data = nested(p, batch(p, ns, name, seed + (ns == "development")), n, curve=curve(changed))
        for d in data["designs"]:
            for row in (d["nominal"], *(row for unit in d["units"] for row in unit["positions"])):
                row.update(convergence="NOT_CHECKED", sampling_qualification=None)
        return data

    dev = table("development", 8)
    r = calibrate(p, dev)
    assert r["state"] == "VALIDATE" and r["n"] == 4 and r["convergence"] == "NOT_CHECKED"
    assert calibrate(p, dev, (table("validation", 8),))["state"] == "COMPARED"
    r = calibrate(p, table("development", 8, {(0, 3)}))
    assert r["state"] == "REVIEW"
    assert next(iter(r["development"][0]["designs"].values()))["issues"] == ["PASS_DISAGREEMENTS"]
    # Nesting needs a multiple, not a doubling. The next grid on the ladder supplies the validation.
    p["grid"].update(steps=[4], reference=12)
    check_profile(p)
    r = calibrate(p, table("development", 12), (table("validation", 12),))
    assert r["state"] == "COMPARED" and r["validation"][0]["reference"] == 12


# Assembly errors ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("radius", ["radius_fraction", "radius_mm"])
@pytest.mark.parametrize("thickness", ["thickness_fraction", "thickness_mm"])
def test_radius_and_thickness_errors_choose_their_units_independently(radius, thickness):
    sigma = {radius: .001 if radius.endswith("fraction") else .02, thickness: .002 if thickness.endswith("fraction") else .004}
    d = lens({**ALONE, "sigma": sigma})
    a = assemble(d, batch(d["profile"], "search", "units", 3, count=1), 0)
    errors = {(e["error"], e["ordinal"], e["member"]): e for e in a["errors"]}
    assert {k[0] for k in errors} == {radius, thickness}  # nothing else moves
    before, after = (layout(doc)[0] for doc in (d["project"], a["project"]))
    checked = 0
    for ordinal, (old, new) in enumerate(((o, n) for o, n in zip(before, after) if "surfaces" in o[1]), 1):
        old, new = old[1]["surfaces"], new[1]["surfaces"]
        for j, (s, t) in enumerate(zip(old, new, strict=True), 1):
            if "radius_mm" in s:
                r, delta = float(s["radius_mm"]), errors[radius, ordinal, j]["delta"]
                expected = r * (1 + delta) if radius.endswith("fraction") else r + math.copysign(1, r) * delta
                assert float(t["radius_mm"]) == pytest.approx(expected, rel=1e-13)
                assert (abs(float(t["radius_mm"])) > abs(r)) == (delta > 0)
                checked += r < 0
            if j > 1:
                gap, moved = (float(x[j - 1]["vertex_z_mm"]) - float(x[j - 2]["vertex_z_mm"]) for x in (old, new))
                delta = errors[thickness, ordinal, j - 1]["delta"]
                assert moved == pytest.approx(gap * (1 + delta) if thickness.endswith("fraction") else gap + delta, abs=1e-12)
    assert checked  # a cemented interface of negative radius took part
    # Changing a unit keeps every standard draw, so two profiles stay paired.
    legacy = lens({**ALONE, "sigma": {"radius_fraction": .1, "thickness_mm": .1}})
    paired = assemble(legacy, batch(legacy["profile"], "search", "units", 3, count=1), 0)
    assert [e["standard"] for e in a["errors"]] == [e["standard"] for e in paired["errors"]]


def test_the_truncation_of_normal_draws_is_a_setting():
    wide, narrow = (lens({**ALONE, "sigma": {"air_mm": .1}, **extra}) for extra in ({}, {"truncate_sigma": .5}))
    draws = [[assemble(d, batch(d["profile"], "search", "tails", 1, count=60), i)["errors"][0]["standard"]
              for i in range(60)] for d in (wide, narrow)]
    assert max(map(abs, draws[0])) > 1 and max(map(abs, draws[1])) < .5
    assert all((a > 0) == (b > 0) for a, b in zip(*draws))  # same address, same side


@pytest.mark.parametrize("sigma", [{"radius_mm": 1000}, {"radius_fraction": 5}])
def test_a_radius_error_cannot_reverse_a_surface(sigma):
    d = lens({**ALONE, "sigma": sigma})
    with pytest.raises(wc.WorkflowError, match="reverses"):
        for unit in range(8):
            assemble(d, batch(d["profile"], "search", "flip", 1, count=8), unit)


def test_a_proportional_stop_follows_its_gap_and_draws_no_error():
    sigma = {"thickness_mm": .02, "air_mm": .1, "sensor_mm": .1}
    d = lens({**ALONE, "sigma": sigma, "stop_position": "proportional"})
    stop, first, second = d["project"]["components"][1:4]
    table = batch(d["profile"], "search", "stop", 2, count=1)

    def place(z):
        stop["nominal_pose"]["position_mm"] = [0, 0, z]
        d["key"] = physical_key(d["project"], d["catalog"])
        a = assemble(d, table, 0)
        at = {c["instance_id"]: c["nominal_pose"]["position_mm"][2] for c in a["project"]["components"]}
        assert sum(e["error"] == "air_mm" for e in a["errors"]) == 1  # one physical gap between the two groups
        back = at["L1"] + float(layout(a["project"])[0][1 if z <= 1 else 0][1]["surfaces"][-1]["vertex_z_mm"])
        return at, back, a["project"]["observations"][0]["pose"]["position_mm"][2]

    assert first["nominal_pose"]["position_mm"][2] == 1 and second["nominal_pose"]["position_mm"][2] == 6.5
    at, _, _ = place(.25)  # in front of the lens: fixed distance to the first vertex
    assert at["STOP"] - at["L1"] == pytest.approx(-.75)
    at, back, _ = place(5.5)  # half way between the vertices at 4.5 and 6.5
    assert at["STOP"] == pytest.approx((back + at["L2"]) / 2) and abs(at["L2"] - 6.5) > .01
    at, _, _ = place(6.5)  # coplanar with a vertex: it follows the vertex
    assert at["STOP"] == pytest.approx(at["L2"], abs=1e-13)
    at, _, plane = place(20)
    end = at["L2"] + 20 - 6.5
    assert at["STOP"] != pytest.approx(end, abs=1e-6) and plane != 26.5


@engine
def test_centered_first_order_values_have_their_own_reference_and_label():
    p = {**ALONE, "sigma": {"decenter_mm": .02, "tilt_rad": .001, "radius_fraction": .001}}
    a, b = (manufactured({**p, **extra}) for extra in ({}, {"first_order": "centered"}))
    assert a["project"] == b["project"]  # the measured lens is the same
    q = request(b, 0, 128, SYNTHETIC)
    reference = q["labels"]["imaging"]["first_order"]
    assert reference["definition"] == "CENTERED_AXIAL" and "first_order" not in request(a, 0, 128, SYNTHETIC)["labels"]["imaging"]
    for (old, body), (new, same) in zip(layout(b["project"])[0], layout(reference["project"])[0], strict=True):
        assert new["nominal_pose"]["position_mm"] == [0, 0, old["nominal_pose"]["position_mm"][2]]
        assert geo.frame(new["nominal_pose"]["quaternion_wxyz"])[2] == (0, 0, 1) and body == same
    assert consume(q, measured(q))["status"] == "MEASURED"
    for wrong in ("AS_BUILT", None):
        with pytest.raises(wc.WorkflowError):
            consume(q, {**measured(q), "first_order": wrong})
    forged = deepcopy(q)
    forged["labels"]["imaging"]["first_order"]["project"] = b["project"]
    with pytest.raises(wc.WorkflowError):
        consume(forged, measured(forged))


def test_losses_are_a_choice_that_the_receipt_must_repeat():
    ideal = assemble(lens({**ALONE, "losses": {"interfaces": False, "bulk": False}}))
    q = request(ideal, 0, 128, SYNTHETIC)
    assert consume(q, measured(q))["status"] == "MEASURED"
    receipt = measured(q)
    receipt["model"] = {k: v for k, v in receipt["model"].items() if k != "losses"}
    with pytest.raises(wc.WorkflowError, match="mismatch"):
        consume(q, receipt)


@engine
def test_glass_limits_can_differ_by_material_and_geometry_needs_no_task():
    doc = fixture()["project"]
    free = geometry(doc, {})
    assert free["gates"] == {"solids": "PASS"} and free["clearances"]["glass/L2"]["value_mm"] > 0
    walls = {k: v["value_mm"] for k, v in free["clearances"].items() if k.startswith("glass/")}
    strict = geometry(doc, {"min_glass_mm": {"default": 0, "F2": 50}})["gates"]
    assert walls and strict["solids"] == "PASS"
    failed = {k for k, v in strict.items() if v == "FAIL"}
    assert len(failed) == 1 and failed < walls.keys()


# Presets --------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name,n_fields,sigma_tilt_arcmin,minimum", [
    ("wide-angle", 17, 1.5, .4), ("fast-compact", 17, 2, .5), ("compact-telephoto", 17, 1, .65)])
def test_the_v04_example_is_data_beside_the_unchanged_v03_example(name, n_fields, sigma_tilt_arcmin, minimum):
    p = task_profile(V4, name)
    assert len(fields(p)) == n_fields and p["pupil_samples"] == [64] and p["min_illumination"] == minimum
    assert p["sigma"]["tilt_rad"] == pytest.approx(math.radians(sigma_tilt_arcmin / 60), rel=1e-15)
    assert {"radius_fraction", "thickness_fraction"} < p["sigma"].keys()
    assert "calibration pending" in p["status"]
    old = task_profile(ROOT / "docs/farema/optics-v0.3.json", name)
    assert len(fields(old)) == 33 and old["pupil_samples"] == [129, 257, 513] and "thickness_mm" in old["sigma"]
    assert task_profile(p) == p  # one profile alone is a valid source


@engine
def test_timing_counts_a_fixed_density_as_measured_without_a_second_level(tmp_path):
    p = task_profile(V4, "wide-angle")
    plan = manifest(p, wc.read_json(ROOT / "docs/farema/optics/benchmark-v0.3.json"), "validation", smoke=True)
    plan.update(n=1, producer=SYNTHETIC)

    def worker(item):
        d = lens(p)
        d["project"]["optical_models"][1]["model"]["surfaces"][0]["radius_mm"] = item["radius_mm"]
        d["key"] = physical_key(d["project"], d["catalog"])
        return {"status": "UNIT", **focus(assemble(d, plan["table"], item["unit"]), 1, SYNTHETIC, measured)}

    report = replay_cycles(plan, tmp_path / "out", worker)
    assert report["cycles"][0]["optical"] == {"planned_positions": 6, "measured_positions": 6, "physical_vetoes": 0,
                                              "calls": 6, "pupil_levels": {"64": 6}}


@engine
def test_the_v04_example_runs_one_unit_through_nine_positions():
    p = task_profile(V4, "wide-angle")
    d = lens({**p, **{k: FIXTURE["profile_overrides"][k] for k in ("efl_relative_tolerance",)}})
    r = focus(assemble(d, batch(d["profile"], "development", "one", 1), 0), 4, SYNTHETIC, measured)
    assert len(r["positions"]) == 9 and {len(row["levels"]) for row in r["positions"]} == {1}
    assert r["outcome"] == "PASS" and r["convergence"] == "NOT_CHECKED"
    assert design()["profile"]["pupil_samples"] == [129, 257, 513]
