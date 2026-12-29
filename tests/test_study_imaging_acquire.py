"""Real Engine sensor-imaging reports through the Kit receipt contract, at pupil densities cheap enough for a test."""
from __future__ import annotations

from copy import deepcopy
from importlib.metadata import distribution
import json
import math
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname
from zipfile import ZipFile

import pytest

from os_optics_kit import cli, workflow_common as wc
from os_optics_kit.study.imaging import acquire
from os_optics_kit.study.imaging.assemblies import assemble, batch
from os_optics_kit.study.imaging.comparison import compare
from os_optics_kit.study.imaging.focus import focus
from os_optics_kit.study.imaging.measurement import consume, evaluate, producer, request
from os_optics_kit.study.imaging.prescription import import_prescription
from scripts.common_plane_fixture import FIXTURE, SYNTHETIC
from scripts.imaging_exchange import engine_spectral, obstruction_request, rotated
from tests.test_study_assemblies import PROBE, PROFILES, need_snapshot
from tests.test_study_imaging_independent import ALONE
from tests.workflow_fixtures import HAS_ENGINE, invoke

VERSION = "2026-12-03.1"
BENCH = {**ALONE, "f0_mm": 22.27, "height_mm": 2, "azimuths_deg": [0]}
pytestmark = pytest.mark.skipif(not (HAS_ENGINE and acquire.supported()),
                                reason="needs an Engine with the public sensor-imaging report")


@pytest.fixture(scope="module")
def source():
    return producer("engine", wc.engine_identity()["engine_build_id"], "0" * 40, wheel_sha256="0" * 64)


@pytest.fixture(scope="module")
def unit():
    """The perturbed J1 stack on the axis and its two X edges."""
    from os_optics_kit.study.imaging import task_profile

    need_snapshot(VERSION)
    p = {**task_profile(PROFILES, "wide-angle"), **FIXTURE["probe_overrides"], **FIXTURE["profile_overrides"],
         "field_radii": [0, 1], "azimuths_deg": [0, 180], "pupil_samples": [33, 65, 129]}
    d = import_prescription(PROBE.with_suffix(".zmx"), p, VERSION)
    return assemble(d, batch(p, "development", FIXTURE["batch"], FIXTURE["seed"]), FIXTURE["unit"])


@pytest.fixture(scope="module")
def answer(unit, source):
    """One request, the Engine report for it and the receipt."""
    from os_optics.local import json_api

    sample = request(unit, 0, 65, source)
    report = json_api.sensor_imaging(sample["project"], acquire.engine_request(sample))
    return sample, report, acquire.receipt(sample, report, 0.0)


def test_real_receipt_keeps_colour_phase_area_and_opposite_fields(answer):
    sample, report, raw = answer
    assert raw["status"] == "MEASURED"
    result = consume(sample, raw)
    axis, right, left = raw["fields"]
    assert axis["distortion"] == 0 and axis["relative_illumination"] == 1
    assert right["chief_uv_mm"][0] > 1.9 and left["chief_uv_mm"][0] < -1.9
    assert abs(right["mtf"][0] - left["mtf"][0]) > 1e-4
    weights = sample["labels"]["imaging"]["profile"]["incident_weights"]
    for row in raw["fields"]:
        for line in row["lines"]:
            assert 0 < line["dc"] < 1 and line["transmitted_mm2"] == pytest.approx(line["dc"] * raw["incident_area_mm2"])
        flux = [w * line["dc"] for w, line in zip(weights, row["lines"])]
        for i, mtf in enumerate(row["mtf"]):
            terms = [complex(*line["otf"][i]) for line in row["lines"]]
            assert mtf == pytest.approx(abs(sum(d * h for d, h in zip(flux, terms))) / sum(flux), abs=1e-12)
        # Lateral colour lives in the phases. Moduli alone overstate the transfer.
        radial = [complex(*line["otf"][0]) for line in row["lines"]]
        assert row["mtf"][0] <= sum(d * abs(h) for d, h in zip(flux, radial)) / sum(flux) + 1e-12
    # One density states no converged value, and Kit makes the comparison itself.
    assert report["positions"][0]["fields"][1]["mtf"][0]["meridional"]["reason"] == "CONVERGENCE_NOT_CHECKED"
    assert result["samples"] == 65


def test_refinement_and_a_turned_copy_agree(unit, source):
    first = evaluate(unit, 0, source, acquire.measure)
    assert first["status"] == "CONVERGED" and first["producer"] == source
    turn = rotated(unit)
    a, b = (acquire.measure(request(x, 0, 33, source)) for x in (unit, turn))
    # The requested azimuths are 0 and 180 degrees for both, so only the axis can be compared directly.
    for key in ("f_eff_mm", "f_number"):
        assert a[key] == pytest.approx(b[key], abs=1e-8)
    assert a["fields"][0]["chief_uv_mm"] == pytest.approx(b["fields"][0]["chief_uv_mm"], abs=1e-8)
    assert a["fields"][0]["mtf"] == pytest.approx(b["fields"][0]["mtf"], abs=1e-9)


def test_common_sensor_shift_moves_the_real_measurement(unit, source):
    still, moved = (acquire.measure(request(unit, z, 33, source)) for z in (0, 0.12))
    assert moved["sensor"]["origin_mm"][2] - still["sensor"]["origin_mm"][2] == pytest.approx(0.12, abs=1e-12)
    assert moved["f_eff_mm"] == pytest.approx(still["f_eff_mm"], abs=1e-9)
    assert moved["fields"][1]["chief_uv_mm"][0] > still["fields"][1]["chief_uv_mm"][0]
    assert moved["fields"][0]["mtf"] != still["fields"][0]["mtf"]


def test_proven_block_is_a_veto_and_the_known_spectral_answer_holds(unit, source):
    sample = obstruction_request(unit, source)
    raw = acquire.measure(sample)
    assert raw["status"] == "OBSTRUCTED" and raw["proof"]["surface"] == "STOP/stop"
    assert consume(sample, raw)["status"] == "OBSTRUCTED"
    data = engine_spectral(unit["profile"], source)
    assert data["unequal_mtf"] == pytest.approx(1 / 3, abs=1e-12) and data["equal_mtf"] == pytest.approx(.2, abs=1e-12)


@pytest.mark.parametrize("cause,status", [("NUMERICAL", "UNKNOWN"), ("MODEL", "UNSUPPORTED")])
def test_withheld_colour_never_becomes_a_number(answer, cause, status):
    sample, report, _ = answer
    report = deepcopy(report)
    colour = report["positions"][0]["fields"][1]["levels"][0]["colours"][2]
    colour["transfer"][0]["sagittal"] = None
    colour["unavailable"] = [{"quantity": "transfer", "cause": cause, "reason": "EXAMPLE", "message": "withheld"}]
    raw = acquire.receipt(sample, report, 0.0)
    assert raw["status"] == status and "656.27 nm transfer: EXAMPLE" in raw["reason"] and "fields" not in raw
    assert consume(sample, raw)["status"] == status


def test_unresolved_rays_focal_data_and_refusals_keep_their_own_states(answer):
    sample, report, _ = answer
    open_ray = deepcopy(report)
    open_ray["positions"][0]["fields"][0]["levels"][0]["colours"][0]["rays"]["lost"].append(
        {"reason": "INTERSECTION_NOT_CONVERGED", "at": "L1/S1", "rays": 1})
    assert acquire.receipt(sample, open_ray, 0.0)["status"] == "UNKNOWN"
    no_pupil = deepcopy(report)
    no_pupil["f_number"] = {"status": "UNAVAILABLE", "cause": "MODEL", "reason": "STOP_NOT_LIMITING", "message": "x"}
    assert acquire.receipt(sample, no_pupil, 0.0)["status"] == "UNSUPPORTED"
    for code, status in (("SEQUENTIAL_OUT_OF_SCOPE", "UNSUPPORTED"), ("SENSOR_IMAGING_INVALID", "EXECUTION_ERROR")):
        raw = acquire.receipt(sample, {"ok": False, "error": {"code": code, "message": "no"}}, 0.0)
        assert raw["status"] == consume(sample, raw)["status"] == status


def test_a_report_for_other_axes_sensor_or_losses_is_refused(answer):
    sample, report, raw = answer
    flipped = deepcopy(report)
    flipped["fields"][1]["sagittal_axis_uv"] = [-v for v in flipped["fields"][1]["sagittal_axis_uv"]]
    line, same = (r["fields"][1]["lines"][0]["otf"] for r in (acquire.receipt(sample, flipped, 0.0), raw))
    assert line[0] == same[0] and line[1] == [same[1][0], -same[1][1]]

    def change(path, value):
        doc = deepcopy(report)
        *parents, last = path
        item = doc
        for key in parents:
            item = item[key]
        item[last] = value
        with pytest.raises(wc.WorkflowError):
            acquire.receipt(sample, doc, 0.0)

    change(("sensor", "origin_mm"), [0, 0, 26.0])
    change(("fields", 1, "meridional_axis_uv"), [math.sqrt(.5)] * 2)
    change(("fields", 1, "direction"), [0, 0, 1])
    change(("model", "throughput", "bulk"), False)
    change(("model", "throughput", "clipping"), False)
    change(("schema_version",), "2.0")
    damaged = deepcopy(raw)
    damaged["fields"][1]["lines"][0]["transmitted_mm2"] *= 1.01
    with pytest.raises(wc.WorkflowError, match="common incident area"):
        consume(sample, damaged)


def test_command_measures_and_focus_fills_missing_receipts(unit, source, tmp_path):
    paths = {name: wc.write_json(tmp_path / (name + ".json"), doc) for name, doc in (
        ("unit", unit), ("producer", source), ("request", request(unit, 0, 33, source)),
        ("synthetic", request(unit, 0, 33, SYNTHETIC)))}

    def run(*args, out, expected):
        code, summary, error = invoke(cli.main, ["study", "imaging", *map(str, args), "--out", str(tmp_path / out)])
        assert code == expected, (summary, error)
        return wc.read_json(tmp_path / out) if code != 4 else error

    raw = run("measure", paths["request"], out="receipt.json", expected=0)
    direct = acquire.measure(wc.read_json(paths["request"]))
    assert {**raw, "seconds": 0} == {**direct, "seconds": 0}
    assert "different producer" in run("measure", paths["synthetic"], out="refused.json", expected=4)
    folder = tmp_path / "receipts"
    arguments = ("focus", paths["unit"], "--n", 1, "--producer", paths["producer"], "--receipts", folder)
    run(*arguments, out="missing.json", expected=4)
    done = run(*arguments, "--measure", out="focus.json", expected=0)
    assert done["outcome"] == "PASS" and len(done["positions"]) == 3
    assert run(*arguments, out="replayed.json", expected=0) == done


@pytest.fixture
def asked(monkeypatch):
    """The sensor positions of every request the Engine gets."""
    from os_optics.local import json_api

    found, real = [], json_api.sensor_imaging
    monkeypatch.setattr(json_api, "sensor_imaging", lambda project, ask: (
        found.append(ask.get("sensor_shifts_mm")), real(project, ask))[1])
    return found


def _same(a, b, tolerance=1e-10):
    if isinstance(a, dict):
        assert a.keys() == b.keys() and all(_same(a[k], b[k], tolerance) for k in a if k != "seconds")
    elif isinstance(a, list):
        assert len(a) == len(b) and all(_same(x, y, tolerance) for x, y in zip(a, b))
    else:
        assert a == (pytest.approx(b, rel=0, abs=tolerance) if type(a) is float else b)
    return True


@pytest.mark.parametrize("first_order", ["as_built", "centered"])
def test_positions_measured_together_equal_the_same_positions_alone(source, asked, first_order):
    need_snapshot(VERSION)
    p = {**BENCH, "sigma": {"decenter_mm": .02, "tilt_rad": .004}, "pupil_samples": [17], "first_order": first_order}
    d = import_prescription(PROBE.with_suffix(".zmx"), p, VERSION)
    lens = assemble(d, batch(p, "search", "real", 4, count=1), 0)
    samples = [request(lens, z, 17, source) for z in (-.08, 0, .05)]
    together = acquire.measure_positions(samples)
    assert asked[-1] == pytest.approx([0, .08, .13]) and len(asked) == (2 if first_order == "centered" else 1)
    asked.clear()
    alone = [acquire.measure(sample) for sample in samples]
    assert not any(asked)  # a position on its own keeps its single request
    for sample, one, many in zip(samples, alone, together, strict=True):
        assert many["status"] == "MEASURED" and many["request_hash"] == sample["request_hash"] and _same(one, many)
        assert consume(sample, many)["min_mtf"] == pytest.approx(consume(sample, one)["min_mtf"], abs=1e-10)
    assert len({tuple(r["fields"][1]["mtf"]) for r in together}) == 3
    other = request(lens, .05, 18, source)
    with pytest.raises(wc.WorkflowError, match="more than the sensor"):
        acquire.measure_positions([samples[0], other])


def test_a_focus_search_asks_once_for_what_it_lacks_and_keeps_saved_receipts(source, asked, tmp_path):
    need_snapshot(VERSION)
    lens = assemble(import_prescription(PROBE.with_suffix(".zmx"), {**BENCH, "pupil_samples": [17]}, VERSION))
    folder = tmp_path / "receipts"
    early = request(lens, .02, 17, source)
    path = wc.write_json(folder / (early["request_hash"] + ".json"), acquire.measure(early))
    kept = path.read_bytes()
    asked.clear()
    arguments = ["study", "imaging", "focus", str(wc.write_json(tmp_path / "lens.json", lens)), "--shifts-mm", "-0.09", "0",
                 "0.02", "0.07", "--producer", str(wc.write_json(tmp_path / "source.json", source)), "--receipts", str(folder)]
    code, _, error = invoke(cli.main, [*arguments, "--measure", "--out", str(tmp_path / "first.json")])
    assert code == 0, error
    assert asked == [pytest.approx([0, .09, .16])] and path.read_bytes() == kept
    assert {p.stem for p in folder.iterdir()} == {request(lens, z, 17, source)["request_hash"] for z in (-.09, 0, .02, .07)}
    code, _, error = invoke(cli.main, [*arguments, "--measure", "--out", str(tmp_path / "again.json")])
    assert code == 0 and len(asked) == 1
    done = wc.read_json(tmp_path / "again.json")
    assert done == wc.read_json(tmp_path / "first.json") and done["optimum"] == "KNOWN"


def test_a_position_the_engine_refuses_leaves_the_others_measured(unit, source, monkeypatch):
    from os_optics.local import json_api

    real = json_api.sensor_imaging
    samples = [request(unit, z, 17, source) for z in (0, .05)]
    refused = samples[1]["project"]

    def answer(project, ask):
        if project == refused or ask.get("sensor_shifts_mm"):
            return {"ok": False, "error": {"code": "SENSOR_IMAGING_INVALID", "message": "no"}}
        return real(project, ask)

    monkeypatch.setattr(json_api, "sensor_imaging", answer)
    assert [raw["status"] for raw in acquire.measure_positions(samples)] == ["MEASURED", "EXECUTION_ERROR"]


def test_a_sensor_inside_the_lens_does_not_take_the_f_number_of_the_others(source, asked):
    need_snapshot(VERSION)
    lens = assemble(import_prescription(PROBE.with_suffix(".zmx"), {**BENCH, "pupil_samples": [17]}, VERSION))
    samples = [request(lens, z, 17, source) for z in (-20, 0)]  # the first lies before the last vertex
    together = acquire.measure_positions(samples)
    assert asked == [[0, 20], None, None]
    assert [raw["status"] for raw in together] == ["UNKNOWN", "MEASURED"]
    assert together[1]["f_number"] == acquire.measure(samples[1])["f_number"] is not None


def test_a_body_that_blocks_one_position_vetoes_only_that_one(unit, source):
    from os_optics.local import json_api

    first, second = (request(unit, z, 17, source) for z in (0, .05))
    report = json_api.sensor_imaging(first["project"], acquire.engine_request(first, shifts_mm=[0, .05]))
    (trace,) = report["fields"][1]["traces"]
    dark = {"sensor_shifts_mm": [.05], "status": "BLOCKED",
            "colours": [{"wavelength_nm": 587.56, "blocked_by": {"STOP/stop": 1.0}}]}
    report["fields"][1]["traces"] = [{**trace, "sensor_shifts_mm": [0]}, dark]
    assert acquire.receipt(first, report, 0.0)["status"] == "MEASURED"
    raw = acquire.receipt(second, report, 0.0, traced=first)
    assert raw["status"] == "OBSTRUCTED" and consume(second, raw)["status"] == "OBSTRUCTED"


def test_a_colour_without_incident_light_is_left_out_of_the_request(source):
    need_snapshot(VERSION)
    readings = []
    for weights in ({"incident_weights": [.4, 0, .6]}, {"incident_weights": [.4, .6], "wavelengths_nm": [486.13, 656.27],
                                                      "chief_nm": 486.13}):
        lens = assemble(import_prescription(PROBE.with_suffix(".zmx"), {**BENCH, **weights}, VERSION))
        sample = request(lens, 0, 17, source)
        raw = acquire.measure(sample)
        assert consume(sample, raw)["status"] == "MEASURED"
        readings.append(raw["fields"][0])
    assert [line["wavelength_nm"] for line in readings[0]["lines"]] == [486.13, 656.27]
    assert readings[0]["mtf"] == pytest.approx(readings[1]["mtf"], abs=1e-9)  # the axis, whatever the chief wavelength


def test_a_modulus_just_above_one_near_zero_frequency_is_a_reading(unit, source, answer):
    p = {**unit["profile"], "field_radii": [0, .7, 1], "azimuths_deg": [0, 90, 180], "frequency_cyc_per_mm": .001}
    d = import_prescription(PROBE.with_suffix(".zmx"), p, VERSION)
    lens = assemble(d, batch(p, "development", FIXTURE["batch"], FIXTURE["seed"]), FIXTURE["unit"])
    sample = request(lens, 0, 16, source)
    raw = acquire.measure(sample)
    assert max(math.hypot(*axis) for row in raw["fields"] for line in row["lines"] for axis in line["otf"]) > 1
    assert 1 - 1e-6 < consume(sample, raw)["min_mtf"] <= 1
    # A larger excess is no reading at all.
    sample, report, _ = answer
    report = deepcopy(report)
    report["positions"][0]["fields"][1]["levels"][0]["colours"][0]["transfer"][0]["sagittal"] = [1.01, 0.0]
    raw = acquire.receipt(sample, report, 0.0)
    assert raw["status"] == consume(sample, raw)["status"] == "UNKNOWN" and "modulus" in raw["reason"]


def test_one_real_density_is_measured_and_never_called_converged(source):
    """A profile with nothing but the measurement, at 128 samples, through evaluation and uneven focus moves."""
    need_snapshot(VERSION)
    d = import_prescription(PROBE.with_suffix(".zmx"), BENCH, VERSION)
    lens = assemble(d)
    asked = []

    def read(sample):
        asked.append(acquire.engine_request(sample))
        return acquire.measure(sample)

    r = evaluate(lens, 0, source, read)
    assert asked[0]["pupil_samples"] == [128] and "convergence" not in asked[0]
    assert (r["status"], r["convergence"], r["outcome"]) == ("MEASURED", "NOT_CHECKED", "NOT_ASSESSED")
    assert 0 < r["min_mtf"] < 1 and "converged" not in wc.canonical_json(r).lower()
    f = focus(lens, None, source, read, shifts_mm=[-.09, .02], settings={"pupil_samples": [32]})
    assert f["convergence"] == "NOT_CHECKED" and f["optimum"] == "KNOWN" and f["uncompensated"] is None
    assert len({row["min_mtf"] for row in f["positions"]}) == 2
    pair = evaluate(lens, 0, source, acquire.measure,
                    settings={"pupil_samples": [96, 128], "mtf_tolerance": .02, "illumination_tolerance": .02})
    assert pair["status"] == "CONVERGED" and pair["min_mtf"] == r["min_mtf"]
    assert compare(r, pair, mtf_tolerance=0, illumination_tolerance=0)["outcome"] == "PASS"


def test_ideal_losses_and_the_centered_reference_reach_the_engine(source):
    need_snapshot(VERSION)
    sigma = {"decenter_mm": .02, "tilt_rad": .004, "radius_mm": .02, "thickness_fraction": .001}
    units = {}
    for name, extra in (("built", {}), ("chosen", {"first_order": "centered", "losses": {"interfaces": False, "bulk": False}})):
        p = {**BENCH, "sigma": sigma, "pupil_samples": [32], **extra}
        d = import_prescription(PROBE.with_suffix(".zmx"), p, VERSION)
        units[name] = assemble(d, batch(p, "search", "real", 4, count=1), 0)
    assert units["built"]["project"] == units["chosen"]["project"]
    built, chosen = (request(unit, 0, 32, source) for unit in units.values())
    a, b = (acquire.measure(sample) for sample in (built, chosen))
    assert consume(built, a)["status"] == consume(chosen, b)["status"] == "MEASURED"
    assert b["first_order"] == "CENTERED_AXIAL" and "first_order" not in a
    # Without losses every color transmits its clipped area. With them it transmits less.
    for lossy, ideal in zip(a["fields"], b["fields"], strict=True):
        assert all(x["dc"] < y["dc"] for x, y in zip(lossy["lines"], ideal["lines"], strict=True))
        assert lossy["chief_uv_mm"] == ideal["chief_uv_mm"]
    # The centered focal length is an independent paraxial value of the stack without decenters and tilts.
    from os_optics.local import json_api

    reference = chosen["labels"]["imaging"]["first_order"]["project"]
    paraxial = json_api.paraxial_analysis(reference, {"components": ["L1", "L2"], "wavelength_nm": BENCH["chief_nm"]})
    assert b["f_eff_mm"] == pytest.approx(paraxial["system"]["efl_mm"], abs=1e-6)
    assert abs(a["f_eff_mm"] - b["f_eff_mm"]) > 1e-6
    # A report for the other reference or the other losses never answers this request.
    lossless = json_api.sensor_imaging(chosen["project"], acquire.engine_request(chosen))
    centered = json_api.sensor_imaging(reference, acquire.centered_request(chosen))
    for sample, options in ((chosen, {}), (chosen, {"centered": centered}), (built, {})):
        with pytest.raises(wc.WorkflowError):
            acquire.receipt(sample, lossless, 0.0, **options)


def edited(change):
    """A native bench Project: the probe with ``change`` applied to its models, components and document."""
    from os_optics_kit.study.imaging import prepare

    need_snapshot(VERSION)
    doc = deepcopy(import_prescription(PROBE.with_suffix(".zmx"), BENCH, VERSION)["project"])
    models = {c["instance_id"]: next(m["model"] for m in doc["optical_models"] if m["model_id"] == c["optical_model_id"])
              for c in doc["components"] if "source_model" not in c}
    change(doc, models, {c["instance_id"]: c["nominal_pose"]["position_mm"] for c in doc["components"]})
    return lambda **extra: assemble(prepare(doc, {**BENCH, **extra}, VERSION))


def test_a_stop_on_a_lens_surface_is_named_to_the_engine(source):
    def on_glass(doc, models, _):
        doc["components"] = [c for c in doc["components"] if c["instance_id"] != "STOP"]
        doc["optical_models"] = [m for m in doc["optical_models"] if m["model"] is not models["STOP"]]
        doc["system_aperture"] = {"kind": "FLOAT_BY_STOP", "stop_surface_id": "L1/S1", "object_conjugate": "INFINITE",
                                  "primary_wavelength_nm": BENCH["chief_nm"]}
        models["L1"]["surfaces"][0]["clear_radius_mm"] = "1"

    lens = edited(on_glass)
    for extra in ({}, {"first_order": "centered"}):
        result = evaluate(lens(pupil_samples=[33], **extra), 0, source, acquire.measure)
        assert result["status"] == "MEASURED", result["reason"]
        assert result["levels"][0]["raw"]["f_number"] == pytest.approx(result["levels"][0]["raw"]["f_eff_mm"] / 2, rel=.02)


def test_a_relay_with_an_upright_image_keeps_its_axes_and_a_wrong_sign_is_refused(source):
    """Two biconvex singlets. The second images the first one's image again, so the final image is not inverted."""
    def relay(doc, models, at):
        for name, radius, clear, z in (("L1", 30, 3, 1), ("L2", 20, 6, 70)):
            models[name].update(media=["N-BK7"], edge_radius_mm=str(clear + .5), surfaces=[
                {"surface_id": s, "vertex_z_mm": v, "radius_mm": str(r), "clear_radius_mm": str(clear),
                 "traced": "TRANSMITTED", "status": "SPECIFIED"} for s, v, r in (("S1", "0", radius), ("S2", "3", -radius))])
            at[name][:] = [0, 0, z]
        models["STOP"].update(opening_radius_mm="0.8", edge_radius_mm="3")
        at["STOP"][:] = [0, 0, 0]
        doc["system_aperture"]["value"] = 1.6
        doc["observations"][0]["pose"]["position_mm"][2] = 112.995

    lens = edited(relay)
    options = {"f0_mm": 31.46, "height_mm": .4, "azimuths_deg": [30], "pupil_samples": [33]}
    good = evaluate(lens(image_sign=-1, **options), 0, source, acquire.measure)
    assert good["status"] == "MEASURED", good["reason"]
    raw = good["levels"][0]["raw"]
    edge = raw["fields"][1]
    assert raw["f_eff_mm"] == pytest.approx(31.4612, abs=1e-3)
    # The image height lies opposite to the field direction, and distortion is small only with that sign.
    assert edge["chief_uv_mm"][0] < 0 and edge["chief_uv_mm"][1] < 0 and edge["distortion"] < .02
    for extra, text in (({"image_sign": 1}, "opposite to image_sign"),
                        ({"image_sign": -1, "first_order": "centered"}, "centered focal length")):
        wrong = evaluate(lens(**options, **extra), 0, source, acquire.measure)
        assert (wrong["status"], wrong["outcome"]) == ("UNSUPPORTED", "UNKNOWN") and text in wrong["reason"]


def test_a_stop_that_does_not_set_the_beam_leaves_only_the_f_number_open(source):
    def wide(_, models, __):
        models["STOP"].update(opening_radius_mm="2.2", edge_radius_mm="4")

    lens = edited(wide)
    free = evaluate(lens(pupil_samples=[33]), 0, source, acquire.measure)
    assert free["status"] == "MEASURED" and free["levels"][0]["raw"]["f_number"] is None and free["min_mtf"] > 0
    limited = evaluate(lens(pupil_samples=[33], f_number=[1, 20]), 0, source, acquire.measure)
    assert (limited["status"], limited["outcome"]) == ("UNSUPPORTED", "UNKNOWN") and "F-number" in limited["reason"]


def test_a_report_on_another_lens_is_refused(answer):
    sample, report, _ = answer
    other = deepcopy(report)
    other["project"]["project_hash"] = "osc1:" + "0" * 64
    with pytest.raises(wc.WorkflowError, match="another Project"):
        acquire.receipt(sample, other, 0.0)


def test_local_wheel_uri_matches_native_path(tmp_path, monkeypatch):
    dist = distribution("os-optics")
    wheel = tmp_path / "local build %23.whl"
    member = "os_optics/__init__.py"
    with ZipFile(wheel, "w") as archive:
        archive.write(str(dist.locate_file(member)), member)

    class Local:
        locate_file = staticmethod(dist.locate_file)

        @staticmethod
        def read_text(name):
            return json.dumps({"url": wheel.as_uri()})

    monkeypatch.setattr(acquire, "distribution", lambda name: Local)
    assert acquire.installed_producer("a" * 40) == acquire.installed_producer("a" * 40, wheel)
    with ZipFile(wheel, "w") as archive:
        archive.writestr(member, "changed = True\n")
    with pytest.raises(wc.WorkflowError, match="differs from its wheel"):
        acquire.installed_producer("a" * 40)


def test_a_named_wheel_identifies_an_engine_installed_another_way(tmp_path, monkeypatch):
    dist = distribution("os-optics")
    url = json.loads(dist.read_text("direct_url.json") or "{}").get("url", "")
    if not url.endswith(".whl"):
        pytest.skip("the Engine was not installed from a local wheel")
    wheel = Path(url2pathname(urlsplit(url).path))
    known = acquire.installed_producer("a" * 40)

    class Index:
        """The same files without the record of a local wheel, as after an install from an index."""

        locate_file = staticmethod(dist.locate_file)

        @staticmethod
        def read_text(name):
            return None

    monkeypatch.setattr(acquire, "distribution", lambda name: Index)
    with pytest.raises(wc.WorkflowError, match="name its wheel file"):
        acquire.installed_producer("a" * 40)
    assert acquire.installed_producer("a" * 40, wheel) == known
    other = tmp_path / wheel.name
    with ZipFile(other, "w") as archive:
        archive.writestr("os_optics/__init__.py", "changed = True\n")
    with pytest.raises(wc.WorkflowError, match="differs from its wheel"):
        acquire.installed_producer("a" * 40, other)
