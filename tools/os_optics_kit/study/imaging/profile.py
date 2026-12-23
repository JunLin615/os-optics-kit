"""Versioned task data. All study-specific scales, limits, grids and counts come from the caller."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from ... import workflow_common as wc

PROFILE = "os-optics-kit.imaging-task.v1"
SIGMA = {"radius_fraction", "thickness_mm", "air_mm", "decenter_mm", "tilt_rad", "sensor_mm"}
OPTIONAL_LIMITS = {"min_illumination", "max_distortion", "efl_relative_tolerance"}
POSITIVE = {"f0_mm", "height_mm", "frequency_cyc_per_mm", "base_max_ttl_mm", "target_max_ttl_mm", "half_stroke_um"}
NONNEGATIVE = {"base_min_mtf", "target_min_mtf", "min_glass_mm", "min_air_mm", "min_rear_mm",
               "mtf_tolerance", "illumination_tolerance"}


def require(test: Any, message: str, *, code: str = "IMAGING_INVALID", **details: Any) -> None:
    if not test:
        raise wc.WorkflowError(code, message, **details)


def finite(value: Any) -> bool:
    return type(value) in (float, int) and math.isfinite(value)


def positive(value: Any) -> bool:
    return finite(value) and value > 0


def check_profile(profile: dict) -> dict:
    p = profile
    keys = {"task", "revision", "status", "schema", "wavelengths_nm", "incident_weights", "chief_nm", "field_radii",
            "azimuths_deg", "image_sign", "pupil_samples", "f_number", "materials", "sigma", "sigma_basis",
            "samples", "min_passes", "grid", "temperature_c"} | OPTIONAL_LIMITS | POSITIVE | NONNEGATIVE
    require(isinstance(p, dict) and p.keys() == keys and p["schema"] == PROFILE, "wrong task schema or fields")
    for key in ("task", "revision", "status", "sigma_basis"):
        require(isinstance(p[key], str) and p[key].strip(), f"missing {key}")
    for key in POSITIVE:
        require(positive(p[key]), f"{key} must be finite and positive")
    for key in NONNEGATIVE | OPTIONAL_LIMITS:
        if key in OPTIONAL_LIMITS and p[key] is None:
            continue
        require(finite(p[key]) and p[key] >= 0, f"{key} must be finite and nonnegative")
    require(p["base_min_mtf"] <= p["target_min_mtf"] <= 1 and p["target_max_ttl_mm"] <= p["base_max_ttl_mm"],
            "target must satisfy the base limits")
    require(type(p["image_sign"]) is int and p["image_sign"] in (-1, 1), "declare image sign")
    require(finite(p["temperature_c"]) and p["temperature_c"] > -273.15, "invalid temperature")
    for key in ("wavelengths_nm", "incident_weights", "field_radii", "azimuths_deg", "f_number", "pupil_samples"):
        require(isinstance(p[key], list) and p[key] and all(finite(n) for n in p[key]), f"invalid {key}")
    f_range = p["f_number"]
    require(len(f_range) == 2 and 0 < f_range[0] <= f_range[1], "invalid F-number range")
    radii, azimuths = p["field_radii"], p["azimuths_deg"]
    require(radii == sorted(set(radii)) and radii[0] == 0 and radii[-1] <= 1 and
            len(azimuths) == len(set(azimuths)) and all(0 <= az < 360 for az in azimuths), "invalid field set")
    waves, weights = p["wavelengths_nm"], p["incident_weights"]
    require(len(set(waves)) == len(waves) == len(weights) and min(waves) > 0 and p["chief_nm"] in waves
            and min(weights) >= 0 and math.isclose(math.fsum(weights), 1, rel_tol=0, abs_tol=1e-12),
            "distinct wavelengths and normalized nonnegative incident weights required")
    levels = p["pupil_samples"]
    require(len(levels) >= 2 and levels == sorted(set(levels)) and all(type(n) is int and n > 0 for n in levels),
            "at least two increasing integer pupil densities required")
    require(isinstance(p["materials"], list) and p["materials"] and
            all(isinstance(v, str) and v for v in p["materials"]), "declare the permitted materials")
    require(isinstance(p["sigma"], dict) and p["sigma"].keys() == SIGMA and
            all(finite(v) and v >= 0 for v in p["sigma"].values()), "declare each input standard deviation")
    counts = p["samples"]
    require(isinstance(counts, dict) and counts.keys() == {"development", "validation", "sealed"}
            and all(type(n) is int and n > 0 for n in counts.values()) and type(p["min_passes"]) is int
            and 0 < p["min_passes"] <= min(counts["validation"], counts["sealed"]), "invalid batch size or pass count")
    grid = p["grid"]
    require(isinstance(grid, dict) and grid.keys() == {"steps", "reference", "designs", "fraction", "mtf_tolerance",
            "max_disagreements"}, "invalid grid definition")
    steps = grid["steps"]
    require(isinstance(steps, list) and steps and all(type(n) is int and n > 0
            for n in (*steps, grid["reference"], grid["designs"])) and all(
                b == 2 * a for a, b in zip(steps, [*steps[1:], grid["reference"]], strict=True)),
            "grids must double at each level")
    require(type(grid["max_disagreements"]) is int and grid["max_disagreements"] >= 0 and
            positive(grid["fraction"]) and grid["fraction"] <= 1 and finite(grid["mtf_tolerance"])
            and grid["mtf_tolerance"] >= 0, "invalid comparison tolerances")
    return p


def task_profile(source: str | Path | dict, task: str) -> dict:
    """Select a task from a versioned file. Per-task tables replace common tables in full."""
    from copy import deepcopy

    data = source if isinstance(source, dict) else wc.read_json(source)
    require(isinstance(data, dict) and data.keys() == {"schema", "revision", "tasks", "common"}
            and data["schema"] == "os-optics-kit.imaging-profiles.v1" and isinstance(data["tasks"], dict)
            and isinstance(data["tasks"].get(task), dict) and isinstance(data["common"], dict),
            "provide a versioned profile and known task")
    return check_profile(deepcopy({**data["common"], **data["tasks"][task], "task": task,
                                   "revision": data["revision"], "schema": PROFILE}))


def fields(profile: dict) -> list[dict]:
    """Incident angular fields in the +Z design frame. Axis once, always expanded off axis."""
    answer: list[dict] = []
    for r in profile["field_radii"]:
        theta = math.atan(r * profile["height_mm"] / profile["f0_mm"])
        for az in profile["azimuths_deg"] if r else [0]:
            a = math.radians(az)
            x, y = math.cos(a), math.sin(a)
            answer.append({"id": f"f{len(answer):03d}", "r": r, "azimuth_deg": az, "theta_rad": theta,
                           "direction": [x * math.sin(theta), y * math.sin(theta), math.cos(theta)]})
    return answer
