"""J1 exchange checks for an asymmetric assembly, its rotated copy, an unresolved refinement and an obstruction."""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
import math
from multiprocessing import get_context
from pathlib import Path

from os_optics_kit import geometry3d as geo, workflow_common as wc
from os_optics_kit.study.imaging import fields, prepare
from os_optics_kit.study.imaging.assemblies import assemble
from os_optics_kit.study.imaging.measurement import (
    API, MODEL, UNITS, compare_levels, consume, evaluate, request,
)
from os_optics_kit.study.imaging.profile import require

if __package__:
    from .common_plane_fixture import FIXTURE, SYNTHETIC, envelope, measured
else:
    from common_plane_fixture import FIXTURE, SYNTHETIC, envelope, measured


def rotated(unit: dict) -> dict:
    """Rigidly rotate the perturbed native stack, sources and physical sensor about design Z."""
    doc = deepcopy(unit["project"])
    turn = geo.axis_angle((0, 0, 1), math.radians(FIXTURE["rotation_deg"]))
    for pose in [c["nominal_pose"] for c in doc["components"]] + [doc["observations"][0]["pose"]]:
        pose["position_mm"] = list(geo.rotate(turn, pose["position_mm"]))
        pose["quaternion_wxyz"] = geo.qmul(turn, pose["quaternion_wxyz"])
    # This is a second fixed prescription. Drawing another set of errors would spoil the comparison.
    return assemble(prepare(doc, unit["profile"], unit["catalog"]["version"]))


def unresolved(unit: dict) -> dict:
    """The same perturbed stack under tolerances that no pupil density here can meet, on the axis and at the edge.

    A real refinement then ends unresolved because of its own numbers. No reading is altered."""
    profile = {**unit["profile"], **FIXTURE["unresolved_overrides"]}
    return assemble(prepare(unit["project"], profile, unit["catalog"]["version"]))


def obstruction_request(unit: dict, source: dict) -> dict:
    """An off-axis stop covers the on-axis probe. Keep a separate native input for the veto test."""
    change = FIXTURE["obstruction"]
    doc = deepcopy(unit["project"])
    doc["components"] = [c for c in doc["components"] if "source_model" not in c or c["instance_id"] == "SRC1"]
    stop = next(c for c in doc["components"] if c["instance_id"] == change["stop"])
    stop["nominal_pose"]["position_mm"][0] = float(change["offset_x_mm"])
    model = next(m["model"] for m in doc["optical_models"] if m["model_id"] == stop["optical_model_id"])
    model["edge_radius_mm"] = change["edge_radius_mm"]
    fixed = assemble(prepare(doc, unit["profile"], unit["catalog"]["version"]))
    return request(fixed, 0, unit["profile"]["pupil_samples"][0], source)


def engine_spectral(profile: dict, source: dict) -> dict:
    """The Engine's own spectral sum on the example with a known answer."""
    import numpy as np
    from os_optics.results.imaging_otf import combine_transfer

    data = spectral_input(profile, source)
    transfers = np.asarray(data["unit_dc_otf_real"], dtype=complex)
    unequal, equal = (float(abs(combine_transfer(np.asarray(data["incident_weights"], dtype=float),
                                                 np.asarray(data[key], dtype=float), transfers)))
                      for key in ("unequal_dc", "equal_dc"))
    return {"input": data, "unequal_mtf": unequal, "equal_mtf": equal}


def acquire(folder: Path, unit: dict, turn: dict, source: dict, measure: Callable[[dict], dict], jobs: int) -> None:
    """Measure what ``check`` reads. Each request is independent, so separate processes cannot change a receipt."""
    wc.write_json(folder / "spectral.json", engine_spectral(unit["profile"], source))
    hard = unresolved(unit)
    levels = unit["profile"]["pupil_samples"]
    # Largest first. The two poses normally settle at the second density.
    tasks = [(folder / "unresolved", request(hard, 0, n, source)) for n in reversed(levels)]
    tasks[1:1] = [(folder, request(pose, 0, n, source)) for n in reversed(levels[:2]) for pose in (unit, turn)]
    blocked = obstruction_request(unit, source)
    wc.write_json(folder / "obstruction/request.json", blocked)
    with ProcessPoolExecutor(jobs, mp_context=get_context("spawn")) as pool:
        veto = pool.submit(measure, blocked)
        for (path, sample), raw in zip(tasks, pool.map(measure, [sample for _, sample in tasks]), strict=True):
            wc.write_json(path / (sample["request_hash"] + ".json"), raw)
        wc.write_json(folder / "obstruction/receipt.json", veto.result())
        # A pose that still changes at the second density needs the last one.
        for pose in (unit, turn):
            pair = [consume(s, wc.read_json(folder / (s["request_hash"] + ".json")))
                    for s in (request(pose, 0, n, source) for n in levels[:2])]
            if any(r["status"] != "MEASURED" for r in pair) or not compare_levels(*pair, pose["profile"])["converged"]:
                sample = request(pose, 0, levels[-1], source)
                wc.write_json(folder / (sample["request_hash"] + ".json"), pool.submit(measure, sample).result())


def spectral_input(profile: dict, source: dict) -> dict:
    return {"api": API, "model": MODEL, "units": UNITS, "producer": source,
            "wavelengths_nm": profile["wavelengths_nm"], "incident_weights": profile["incident_weights"],
            "frequency_cyc_per_mm": profile["frequency_cyc_per_mm"], "unit_dc_otf_real": FIXTURE["otf_real"],
            "unequal_dc": FIXTURE["dc"], "equal_dc": [1] * len(FIXTURE["dc"])}


def write_inputs(folder: Path, unit: dict, turn: dict, source: dict) -> None:
    wc.write_json(folder / "spectral-input.json", spectral_input(unit["profile"], source))
    wc.write_json(folder / "obstruction/request.json", obstruction_request(unit, source))
    for name, assembly in (("assembly", unit), ("rotated", turn), ("unresolved", unresolved(unit))):
        wc.write_json(folder / (name + ".json"), assembly)
        for density in assembly["profile"]["pupil_samples"]:
            sample = request(assembly, 0, density, source)
            wc.write_json(folder / "requests" / (sample["request_hash"] + ".json"), sample)


def synthetic_responses(folder: Path, unit: dict, turn: dict) -> None:
    """Serialize the consumer exercise separately from every physical measurement."""
    wc.write_json(folder / "spectral.json", {"input": spectral_input(unit["profile"], SYNTHETIC),
                  "unequal_mtf": FIXTURE["expected_mtf"], "equal_mtf": FIXTURE["expected_equal_dc"]})
    blocked = obstruction_request(unit, SYNTHETIC)
    proof = {"kind": "INDEPENDENT_PHYSICAL_VETO", "field": "f000", "surface": "STOP/stop",
             "evidence": "Artificial obstruction for the consumer test only"}
    wc.write_json(folder / "obstruction/receipt.json",
                  envelope(blocked, "OBSTRUCTED", reason="synthetic cover", proof=proof))
    for assembly, angle in ((unit, 0), (turn, FIXTURE["rotation_deg"])):
        for density in assembly["profile"]["pupil_samples"]:
            sample = request(assembly, 0, density, SYNTHETIC)
            filename = sample["request_hash"] + ".json"
            wc.write_json(folder / filename, measured(sample, rotation_deg=angle))
    hard = unresolved(unit)
    for i, density in enumerate(hard["profile"]["pupil_samples"]):
        sample = request(hard, 0, density, SYNTHETIC)
        wc.write_json(folder / "unresolved" / (sample["request_hash"] + ".json"),
                      measured(sample, illumination_delta=.012 if i == 1 else 0))


def _rotation(profile: dict, original: dict, turned: dict) -> dict:
    """Compare matching fields in the co-rotating sensor coordinates, including the on-axis chief offset."""
    points = fields(profile)
    by_azimuth = {(p["r"], p["azimuth_deg"]): i for i, p in enumerate(points)}
    rows, other = (item["levels"][-1]["raw"]["fields"] for item in (original, turned))
    before, after = (item["levels"][-1] for item in (original, turned))
    flips = [k for k in ("efl", "f_number") if before["gates"][k] != after["gates"][k]]
    if before["target_mtf"] != after["target_mtf"]:
        flips.append("target_mtf")
    efl = abs(before["raw"]["f_eff_mm"] - after["raw"]["f_eff_mm"])
    f_number = abs(before["raw"]["f_number"] - after["raw"]["f_number"])
    chief = distortion = mtf = illumination = opposite_mtf = opposite_illumination = 0.0
    for field, row in zip(points, rows, strict=True):
        def match(delta):
            return by_azimuth[field["r"], (field["azimuth_deg"] + delta) % 360] if field["r"] else 0

        rotated_row = other[match(FIXTURE["rotation_deg"])]
        opposite = rows[match(180)]
        for key, gate in before["gates"].items():
            label, separator, suffix = key.partition("/")
            if separator and label == row["id"] and gate != after["gates"][rotated_row["id"] + "/" + suffix]:
                flips.append(key)
        chief = max(chief, math.dist(row["chief_uv_mm"], rotated_row["chief_uv_mm"]))
        distortion = max(distortion, abs(row["distortion"] - rotated_row["distortion"]))
        for i in range(2):
            mtf = max(mtf, abs(row["mtf"][i] - rotated_row["mtf"][i]))
            opposite_mtf = max(opposite_mtf, abs(row["mtf"][i] - opposite["mtf"][i]))
        key = "relative_illumination"
        illumination = max(illumination, abs(row[key] - rotated_row[key]))
        opposite_illumination = max(opposite_illumination, abs(row[key] - opposite[key]))
    facts = {"efl_delta_mm": efl, "f_number_delta": f_number, "distortion_delta": distortion,
             "chief_delta_mm": chief, "mtf_delta": mtf, "illumination_delta": illumination,
             "opposite_mtf": opposite_mtf, "opposite_illumination": opposite_illumination, "gate_flips": flips}
    require(chief <= FIXTURE["chief_tolerance_mm"] and mtf <= profile["mtf_tolerance"]
            and illumination <= profile["illumination_tolerance"], "rotated field convention differs", **facts)
    require(not flips, "rotated optical gates differ", **facts)
    require(efl <= FIXTURE["efl_tolerance_mm"] and f_number <= FIXTURE["f_number_tolerance"]
            and distortion <= FIXTURE["distortion_tolerance"], "rotated optical quantities differ", **facts)
    require(min(opposite_mtf, opposite_illumination) > FIXTURE["opposite_noise_floor"],
            "no resolved opposite-field variation", **facts)
    return facts


def check(folder: Path, unit: dict, turn: dict, source: dict) -> tuple[dict, dict]:
    """Refuse incomplete, cross-build or mixed synthetic/physical examples."""
    p = unit["profile"]
    spectral = wc.read_json(folder / "spectral.json")
    require(spectral["input"] == spectral_input(p, source)
            and math.isclose(spectral["unequal_mtf"], FIXTURE["expected_mtf"], rel_tol=0, abs_tol=1e-12)
            and math.isclose(spectral["equal_mtf"], FIXTURE["expected_equal_dc"], rel_tol=0, abs_tol=1e-12),
            "incorrect analytic spectral example")

    def evaluate_from(assembly, path):
        def read(sample):
            file = path / (sample["request_hash"] + ".json")
            require(file.is_file(), "missing producer response", file=file.as_posix())
            return wc.read_json(file)

        return evaluate(assembly, 0, source, read)

    original, turned = (evaluate_from(candidate, folder) for candidate in (unit, turn))
    for label, result in (("original", original), ("rotated", turned)):
        require(result["status"] == "CONVERGED", "incomplete common-plane evidence",
                case=label, status=result["status"], reason=result["reason"])
    comparison = _rotation(p, original, turned)
    hard = evaluate_from(unresolved(unit), folder / "unresolved")
    require(hard["status"] == hard["outcome"] == "UNKNOWN"
            and [r["samples"] for r in hard["levels"]] == p["pupil_samples"]
            and hard["comparisons"] and not hard["comparisons"][-1]["converged"]
            and hard["comparisons"][-1]["to"] == p["pupil_samples"][-1], "missing unresolved refinement")
    blocked = wc.read_json(folder / "obstruction/request.json")
    require(blocked == obstruction_request(unit, source), "different obstruction request")
    proof = consume(blocked, wc.read_json(folder / "obstruction/receipt.json"))
    require(proof["status"] == "OBSTRUCTED", "missing independent obstruction")
    return ({"producer": source, "rotation": comparison, "obstruction": proof["status"],
             "refinement": hard["status"], "unequal": spectral["unequal_mtf"], "equal": spectral["equal_mtf"]},
            {"original": original, "rotated": turned, "unresolved": hard, "obstruction": proof})
