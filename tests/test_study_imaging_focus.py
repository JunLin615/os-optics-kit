"""Common commands, independent exclusion counts and deterministic, paired nested comparisons."""
from __future__ import annotations

from copy import deepcopy

import pytest

from os_optics_kit import workflow_common as wc
from os_optics_kit.study.imaging.assemblies import assemble, batch
from os_optics_kit.study.imaging.focus import exclusions, focus, offsets, qualify, resolve
from os_optics_kit.study.imaging.grids import calibrate
from scripts.common_plane_fixture import SYNTHETIC, envelope, measured, nested
from tests.test_study_assemblies import engine
from tests.test_study_common_plane import design


def assembly():
    d = design()
    return assemble(d, batch(d["profile"], "development", "first", 7), 0)


@engine
def test_one_plane_avoids_false_pass_and_signed_tie():
    a = assembly()

    def conflicting(sample):
        move = sample["labels"]["imaging"]["shift_mm"]
        # Each field individually reaches .45. No one plane clears .22 at both opposite fields.
        def pair(f):
            if f["id"] in ("f029", "f031"):
                good = move > 0 if f["id"] == "f029" else move < 0
                return [.45 if good else .2 if move else .18, .4]
            return [.4, .4]

        return measured(sample, mtf=pair)

    r = focus(a, 1, SYNTHETIC, conflicting)
    assert r["outcome"] == "FAIL" and r["optimum"] == "KNOWN"
    assert r["selected"]["shift_mm"] == -.12 and r["best_mtf"] == .2
    assert r["uncompensated"]["min_mtf"] == .18
    for row in r["positions"]:
        assert len(row["levels"]) == 2
        assert row["geometry"]["gates"]["rear_surface"] == "PASS"
        assert float(row["ttl_mm"]) - float(a["ttl_mm"]) == pytest.approx(row["shift_mm"], abs=1e-12)
        assert float(row["rear_mm"]) - float(a["rear_mm"]) == pytest.approx(row["shift_mm"], abs=1e-12)
    tied = focus(a, 1, SYNTHETIC, measured)
    assert tied["selected"]["shift_mm"] == 0


@engine
def test_optimum_certainty_is_separate_from_pass_even_if_solver_exits():
    a = assembly()

    def partial(sample):
        if sample["labels"]["imaging"]["shift_mm"] > 0:
            return envelope(sample, "EXECUTION_ERROR", reason="solver_exit")
        return measured(sample)

    r = focus(a, 1, SYNTHETIC, partial)
    assert r["outcome"] == "PASS" and r["optimum"] == "UNKNOWN"
    assert r["best_mtf"] is None and r["best_mtf_bounds"] == [1 / 3, 1]
    assert r["selected"]["shift_mm"] == 0
    assert r["exclusions"]["planned"] == r["exclusions"]["known"] == 3
    # Move the TTL limit onto the uncompensated plane. No optical calls are needed beyond that plane.
    d = design()
    d["profile"].update(base_max_ttl_mm=25.55, target_max_ttl_mm=25)
    other = assemble(d, batch(d["profile"], "development", "first", 7), 0)
    ruled_out = focus(other, 1, SYNTHETIC, partial)
    assert ruled_out["optimum"] == "KNOWN" and ruled_out["exclusions"]["ttl"] == 1
    assert ruled_out["positions"][-1]["levels"] == []
    assert ruled_out["positions"][-1]["reason"] == "ttl"


@engine
def test_positions_measured_together_decide_like_single_ones_and_fail_alone():
    a = assembly()
    calls = []

    def one(sample):
        spec = sample["labels"]["imaging"]
        if spec["shift_mm"] > 0:
            raise BrokenPipeError("only this position fails")
        # Before the last density the nominal plane reads another value, so it alone needs a third one.
        change = spec["shift_mm"] == 0 and spec["pupil_samples"] == 129
        return measured(sample, mtf=(.4, .4) if change else (.42, .42))

    def many(samples):
        calls.append([(s["labels"]["imaging"]["shift_mm"], s["labels"]["imaging"]["pupil_samples"]) for s in samples])
        return [one(sample) for sample in samples]

    together = focus(a, 1, SYNTHETIC, many, together=True)
    assert together == focus(a, 1, SYNTHETIC, one)
    assert [row["status"] for row in together["positions"]] == ["CONVERGED", "CONVERGED", "EXECUTION_ERROR"]
    # One call per density for all undecided positions, and single ones only after the failure.
    assert calls == [[(-.12, 129), (0, 129), (.12, 129)], [(-.12, 129)], [(0, 129)], [(.12, 129)],
                     [(-.12, 257), (0, 257)], [(0, 513)]]


def test_axial_denominator_exact_equalities_both_violations_missing_and_no_coverage():
    p = design()["profile"]
    rows = [{"sample_id": i, "shift_mm": 0, "ttl_mm": a, "rear_mm": b}
            for i, (a, b) in enumerate([("115.000", "12.0"), ("115.00001", "11.99999"), (120, None), (114, 9)])]
    assert exclusions(p, rows) == {"planned": 4, "known": 3, "missing": 1, "coverage": .75, "both": 1,
                                   "ttl": 1, "rear": 2, "ttl_fraction": 1 / 3, "rear_fraction": 2 / 3}
    empty = exclusions(p, rows[2:3])
    assert empty["coverage"] == 0 and empty["ttl_fraction"] is empty["rear_fraction"] is None
    with pytest.raises(wc.WorkflowError, match="duplicate"):
        exclusions(p, [*rows, rows[-1]])
    for stroke in (12, 120, 300):
        moves = offsets(stroke, 64)
        assert moves[0] == -stroke / 1000 and moves[-1] == stroke / 1000 and moves[64] == 0
        for n in (4, 8, 16, 32):
            assert moves[::64//n] == offsets(stroke, n)


def test_same_lens_threshold_bounds_and_incompatible_identities():
    p = design()["profile"]
    t = batch(p, "validation", "fresh", 11)
    data = nested(p, t, 4)
    a, b = data["designs"][:2]
    units = [resolve(p, u["positions"], 4) for u in a["units"]]
    assert qualify(p, a["nominal"], units, t)["joint"] == "PASS"
    other_catalog = [{**r, "catalog": {"version": "other"}} for r in a["units"][0]["positions"]]
    with pytest.raises(wc.WorkflowError, match="catalog"):
        qualify(p, a["nominal"], [resolve(p, other_catalog, 4), *units[1:]], t)
    changed_slots = [{**r, "ordinals": {"group": 2}} for r in a["units"][0]["positions"]]
    other = resolve(p, changed_slots, 4)
    with pytest.raises(wc.WorkflowError, match="ordinal map"):
        qualify(p, a["nominal"], [other, *units[1:]], t)
    units[51]["outcome"] = "FAIL"
    with pytest.raises(wc.WorkflowError, match="decision changed"):
        qualify(p, a["nominal"], units, t)
    affected = a["units"][51]["positions"]
    for row in affected:
        row.update(min_mtf=.1, outcome="FAIL", reason="MTF")
    units[51] = resolve(p, affected, 4)
    assert qualify(p, a["nominal"], units, t)["joint"] == "FAIL"
    affected[0].update(min_mtf=None, outcome="UNKNOWN", admissible="UNKNOWN", reason="sampling")
    units[51] = resolve(p, affected, 4)
    bounded = qualify(p, a["nominal"], units, t)
    assert bounded["joint"] == "UNKNOWN" and bounded["count_bounds"] == [51, 52]
    with pytest.raises(wc.WorkflowError, match="different lens"):
        qualify(p, b["nominal"], units, t)
    with pytest.raises(wc.WorkflowError, match="complete paired batch"):
        qualify(p, a["nominal"], units[:-1], t)
    with pytest.raises(wc.WorkflowError, match="every declared"):
        resolve(p, a["units"][0]["positions"][1:], 4)
    affected[0]["ttl_mm"] = 82
    with pytest.raises(wc.WorkflowError, match="one axial datum"):
        resolve(p, affected, 4)


def test_nested_full_synthetic_development_and_validation_with_escalation():
    p = design()["profile"]
    dev = nested(p, batch(p, "development", "dev", 10), 64)
    # At n=4 two units exceed .005 on design 0. At n=8 the needed +15 um point is present.
    for unit in dev["designs"][0]["units"][:2]:
        next(pos for pos in unit["positions"] if pos["shift_mm"] == .015)["min_mtf"] = .41
    r = calibrate(p, dev)
    assert r["state"] == "VALIDATE" and r["n"] == 8
    first = next(iter(r["development"][0]["designs"].values()))
    assert first["within"] == 30 and first["comparable"] == 32 and first["issues"] == ["MTF_DIFFERENCES"]
    # Only one pass disagreement and the MTFs agree closely. Yet 51 -> 52 changes both decisions.
    def near(i, j, shift, value):
        return (.221 if shift == .0075 else .219) if i == 0 and j == 51 else value

    v1 = nested(p, batch(p, "validation", "v1", 11), 16, curve=near)
    r = calibrate(p, dev, [v1])
    first = next(iter(r["validation"][0]["designs"].values()))
    assert first["issues"] == ["COUNT_GATE_FLIP", "JOINT_FLIP"]
    assert first["counts"]["gain"] == 1 and first["within"] == 128
    assert r["state"] == "VALIDATE" and r["n"] == 16
    v2 = nested(p, batch(p, "validation", "v2", 12), 32)
    r = calibrate(p, dev, [v1, v2])
    assert r["state"] == "COMPARED" and r["n"] == 16 and r["producer"]["kind"] == "synthetic"
    v2["batch"]["name"] = "v1"
    with pytest.raises(wc.WorkflowError):
        calibrate(p, dev, [v1, v2])
    with pytest.raises(wc.WorkflowError):
        calibrate(p, dev, [v2])


def test_no_grid_without_comparable_pairs_no_sealed_tuning_or_unresolved_grade():
    p = design()["profile"]
    # Compact negative fixtures use the same parameterized algorithm.
    p["samples"]["development"] = 2
    p["grid"].update(designs=1, steps=[2, 4], reference=8)
    t = batch(p, "development", "dev", 10)
    data = nested(p, t, 8)
    for unit in data["designs"][0]["units"]:
        for pos in unit["positions"]:
            pos.update(outcome="FAIL", admissible="FAIL", reason="obstruction", min_mtf=None)
    r = calibrate(p, data)
    first = next(iter(r["development"][0]["designs"].values()))
    assert r["state"] == "REVIEW" and first["issues"] == ["NO_COMPARABLE_MTF"]
    assert all(row["jointly_infeasible"] for row in first["infeasible"].values())
    missing = nested(p, t, 8, curve=lambda i, j, move, value: None if j == 1 and move == 0 else value)
    assert calibrate(p, missing)["state"] == "REVIEW"
    no_nominal = nested(p, t, 8)
    no_nominal["designs"][0]["nominal"].update(outcome="UNKNOWN", admissible="UNKNOWN", min_mtf=None)
    assert calibrate(p, no_nominal)["state"] == "REVIEW"
    forged = deepcopy(nested(p, t, 8))
    forged["producer"].update(kind="engine", revision="a" * 40, wheel_sha256="b" * 64)
    with pytest.raises(wc.WorkflowError, match="synthetic producer"):
        calibrate(p, forged)
    for invalid in ("unit", "move", "mixed", "sealed", "slots"):
        d = deepcopy(data)
        units = d["designs"][0]["units"]
        if invalid == "unit":
            units[0] = units[1]
        elif invalid == "move":
            units[0]["positions"].pop()
        elif invalid == "mixed":
            units[1]["positions"][0]["key"] = "wrong"
        elif invalid == "slots":
            for pos in units[1]["positions"]:
                pos["ordinals"] = {"group": 7}
        else:
            d["batch"]["namespace"] = "sealed"
        with pytest.raises(wc.WorkflowError):
            calibrate(p, d)
