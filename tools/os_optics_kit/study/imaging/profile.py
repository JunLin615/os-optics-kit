"""Versioned task data. All study-specific scales, limits, grids and counts come from the caller.

A profile needs only the fields a measurement uses. Every other group is optional and belongs to one operation:
acceptance limits, assembly errors, sensor travel, batch sizes, a pass count and a comparison of focus grids.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from ... import workflow_common as wc

PROFILE = "os-optics-kit.imaging-task.v1"
CORE = {"schema", "task", "wavelengths_nm", "incident_weights", "chief_nm", "field_radii", "azimuths_deg", "image_sign",
        "pupil_samples", "f0_mm", "height_mm", "frequency_cyc_per_mm"}
LABELS = {"task", "revision", "status", "sigma_basis"}
#: Standard deviation of each assembly error. An absent error is not applied.
SIGMA = {"radius_fraction", "radius_mm", "thickness_fraction", "thickness_mm", "air_mm", "decenter_mm", "tilt_rad",
         "sensor_mm"}
#: Limits that a study can also declare as null, which leaves their decision open.
OPEN_LIMITS = {"min_illumination", "max_distortion", "efl_relative_tolerance"}
#: What every position is judged on. Targets judge the nominal lens in ``qualify`` and never decide a position.
POSITION_LIMITS = OPEN_LIMITS | {"f_number", "base_min_mtf", "base_max_ttl_mm", "min_rear_mm", "min_glass_mm", "min_air_mm"}
#: What a manufactured unit is judged on. The glass thickness limits what a drawing may ask for, not what is made of it.
UNIT_LIMITS = POSITION_LIMITS - {"min_glass_mm"}
LIMITS = POSITION_LIMITS | {"target_min_mtf", "target_max_ttl_mm"}
POSITIVE = {"f0_mm", "height_mm", "frequency_cyc_per_mm", "base_max_ttl_mm", "target_max_ttl_mm", "half_stroke_um", "truncate_sigma"}
NONNEGATIVE = {"base_min_mtf", "target_min_mtf", "min_air_mm", "min_rear_mm", "mtf_tolerance", "illumination_tolerance"}
#: Each choice's first entry applies when the key is absent.
CHOICES = {"refinement": ("adaptive", "all"), "stop_position": ("independent", "proportional"),
           "first_order": ("as_built", "centered")}
KEYS = (CORE | LABELS | LIMITS | POSITIVE | NONNEGATIVE | CHOICES.keys()
        | {"materials", "sigma", "samples", "min_passes", "grid", "temperature_c", "losses", "sampling_qualification"})
#: Sampling that one call can choose for itself. The assembly, its limits and its draw stay the same.
SETTINGS = {"field_radii", "azimuths_deg", "pupil_samples", "refinement", "mtf_tolerance", "illumination_tolerance",
            "sampling_qualification"}


def require(test: Any, message: str, *, code: str = "IMAGING_INVALID", **details: Any) -> None:
    if not test:
        raise wc.WorkflowError(code, message, **details)


def finite(value: Any) -> bool:
    """Whether this is a number that a float can hold. JSON sets no such limit on an integer."""
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def positive(value: Any) -> bool:
    return finite(value) and value > 0


def limit(value: Any) -> bool:
    return finite(value) and value >= 0


def needs(profile: dict, operation: str, *keys: str) -> None:
    """Name the settings of one operation when the caller selects it, and not before."""
    missing = [key for key in keys if key not in profile]
    require(not missing, f"{operation} needs {', '.join(missing)} in the profile", missing=missing)


def check_profile(profile: dict) -> dict:
    p = profile
    require(isinstance(p, dict) and p.get("schema") == PROFILE, "wrong task schema or fields")
    missing, unknown = sorted(CORE - p.keys()), sorted(p.keys() - KEYS, key=str)
    require(not missing and not unknown, "wrong task schema or fields", missing=missing, unknown=unknown)
    for key in LABELS & p.keys():
        require(isinstance(p[key], str) and p[key].strip(), f"missing {key}")
    for key in POSITIVE & p.keys():
        require(positive(p[key]), f"{key} must be finite and positive")
    for key in (NONNEGATIVE | OPEN_LIMITS) & p.keys():
        require(key in OPEN_LIMITS and p[key] is None or limit(p[key]), f"{key} must be finite and nonnegative")
    for key, allowed in CHOICES.items():
        require(p.get(key, allowed[0]) in allowed, f"{key} must be one of {', '.join(allowed)}")
    require(p.get("base_min_mtf", 0) <= p.get("target_min_mtf", 1) <= 1 and p.get("base_min_mtf", 0) <= 1
            and p.get("target_max_ttl_mm", 0) <= p.get("base_max_ttl_mm", math.inf), "target must satisfy the base limits")
    require(type(p["image_sign"]) is int and p["image_sign"] in (-1, 1), "declare image sign")
    if "temperature_c" in p:
        require(finite(p["temperature_c"]) and p["temperature_c"] > -273.15, "invalid temperature")
    for key in ("wavelengths_nm", "incident_weights", "field_radii", "azimuths_deg", "pupil_samples"):
        require(isinstance(p[key], list) and p[key] and all(finite(n) for n in p[key]), f"invalid {key}")
    if "f_number" in p:
        f_range = p["f_number"]
        require(isinstance(f_range, list) and len(f_range) == 2 and all(positive(n) for n in f_range)
                and f_range[0] <= f_range[1], "invalid F-number range")
    # The axis is the reference of both relative illumination and distortion.
    radii, azimuths = p["field_radii"], p["azimuths_deg"]
    require(radii == sorted(set(radii)) and radii[0] == 0 and radii[-1] <= 1 and
            len(azimuths) == len(set(azimuths)) and all(0 <= az < 360 for az in azimuths), "invalid field set")
    waves, weights = p["wavelengths_nm"], p["incident_weights"]
    require(len(set(waves)) == len(waves) == len(weights) and min(waves) > 0 and p["chief_nm"] in waves
            and 0 <= min(weights) <= max(weights) <= 1 + 1e-12 and math.isclose(math.fsum(weights), 1, rel_tol=0, abs_tol=1e-12),
            "distinct wavelengths and normalized nonnegative incident weights required")
    _check_sampling(p)
    if "losses" in p:
        require(isinstance(p["losses"], dict) and p["losses"].keys() == {"interfaces", "bulk"}
                and all(type(v) is bool for v in p["losses"].values()), "state interfaces and bulk losses as booleans")
    if "materials" in p:
        require(isinstance(p["materials"], list) and p["materials"] and
                all(isinstance(v, str) and v for v in p["materials"]), "declare the permitted materials")
    if "min_glass_mm" in p:
        glass = p["min_glass_mm"]
        require(limit(glass) or isinstance(glass, dict) and "default" in glass and all(limit(v) for v in glass.values()),
                "min_glass_mm is one thickness, or a default and thicknesses by material")
    if "sigma" in p:
        sigma = p["sigma"]
        require(isinstance(sigma, dict) and sigma and sigma.keys() <= SIGMA and all(limit(v) for v in sigma.values()),
                "declare each input standard deviation")
        for name in ("radius", "thickness"):
            require(not {name + "_fraction", name + "_mm"} <= sigma.keys(), f"give the {name} error as a fraction or in mm")
    _check_study(p)
    return p


def _check_sampling(p: dict) -> None:
    levels = p["pupil_samples"]
    require(levels == sorted(set(levels)) and all(type(n) is int and n > 0 for n in levels),
            "increasing integer pupil densities required")
    require(len(levels) > 1 or "refinement" not in p, "a refinement compares at least two pupil densities")
    if "sampling_qualification" in p:
        record = p["sampling_qualification"]
        require(len(levels) == 1, "a sampling qualification belongs to one fixed pupil density")
        require(isinstance(record, dict) and record.keys() == {"basis", "evidence_sha256"} and isinstance(record["basis"], str)
                and record["basis"].strip() and re.fullmatch("[0-9a-f]{64}", str(record["evidence_sha256"])),
                "identify the qualification by its basis and the SHA-256 of its evidence")


def _check_study(p: dict) -> None:
    """Batches, a pass count and a ladder of nested focus grids. Only a study needs these."""
    if "samples" in p:
        counts = p["samples"]
        require(isinstance(counts, dict) and counts and counts.keys() <= {"development", "validation", "sealed"}
                and all(type(n) is int and n > 0 for n in counts.values()), "invalid batch size")
    if "min_passes" in p:
        counts = [n for name, n in p.get("samples", {}).items() if name != "development"]
        require(type(p["min_passes"]) is int and p["min_passes"] > 0 and all(p["min_passes"] <= n for n in counts),
                "invalid pass count")
    if "grid" not in p:
        return
    grid = p["grid"]
    fields = {"steps", "reference", "fraction", "mtf_tolerance", "max_disagreements"}
    require(isinstance(grid, dict) and fields <= grid.keys() <= fields | {"designs"}, "invalid grid definition")
    steps = grid["steps"]
    # The coarse readings are a subset of the fine ones, so each grid must contain the one before it.
    require(isinstance(steps, list) and steps and all(type(n) is int and n > 0
            for n in (*steps, grid["reference"], grid.get("designs", 1))) and all(
                b > a and b % a == 0 for a, b in zip(steps, [*steps[1:], grid["reference"]], strict=True)),
            "each grid must be a multiple of the one before it")
    require(type(grid["max_disagreements"]) is int and grid["max_disagreements"] >= 0 and
            positive(grid["fraction"]) and grid["fraction"] <= 1 and limit(grid["mtf_tolerance"]),
            "invalid comparison tolerances")


def with_settings(profile: dict, settings: dict | None) -> dict:
    """The profile with the sampling one call selects. A new density list drops the profile's own refinement choice.

    A qualification covers the settings it was made for, so other settings need their own."""
    if settings is None:
        return profile
    require(isinstance(settings, dict) and settings and settings.keys() <= SETTINGS, "unknown sampling setting",
            allowed=sorted(SETTINGS))
    dropped = {"sampling_qualification"} | ({"refinement"} if "pupil_samples" in settings else set())
    base = {k: v for k, v in profile.items() if k not in dropped}
    return check_profile({**base, **settings})


def unchecked(profile: dict) -> dict:
    """Labels for readings at one fixed density. Nothing here claims convergence, qualified or not."""
    if len(profile["pupil_samples"]) > 1:
        return {}
    return {"convergence": "NOT_CHECKED", "sampling_qualification": profile.get("sampling_qualification")}


def task_profile(source: str | Path | dict, task: str | None = None) -> dict:
    """One profile, or a task selected from a versioned file. Per-task tables replace common tables in full."""
    from copy import deepcopy

    data = source if isinstance(source, dict) else wc.read_json(source)
    if isinstance(data, dict) and data.get("schema") == PROFILE:
        require(task in (None, data.get("task")), "the profile describes another task")
        return check_profile(deepcopy(data))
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
