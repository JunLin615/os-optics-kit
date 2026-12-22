"""Seeded tolerance sampling of a Project: sampled offsets saved before any run, every sample run and counted.

Usage:
  os-optics-kit tolerance SPEC.json --out STUDY_DIR [--base BASE.json] [--seed N] [--samples N]
                          [--replay-samples STUDY_DIR] [--zero-tolerance] [--draw-only] [--overwrite] [--no-plots] [--no-report]
                          [--workers N|auto] [--resume] [--plan-only] [--time-limit-s S] [--max-memory-mib M]
                          [--ray-data full|summary]
  os-optics-kit tolerance --verify-seed STUDY_DIR

SPEC.json (keys; quantities are a bare number in the parameter's unit or {"value": x, "unit": "u"}):
  {
    "base_project": "base.json",                 # or "design": {"builder": ..., "arguments": {...}} as in
                                                 # os-optics-kit sensitivity; --base overrides
    "targets": ["spot_radius"],                  # targets that must all PASS for a sample to PASS (default: all)
    "samples": 200,                              # number of sampled designs (the nominal run is extra)
    "seed": 20261018,                            # integer >= 0; --seed overrides
    "max_evaluations": 201,                      # optional cap (default: none); refused before any run when
                                                 # samples + 1 exceeds it
    "parameters": [                              # sampled independently, in this order
      {"name": "L2_axial", "unit": "mm",
       "ops": [{"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
                "translation_mm": [0, 0, "$value"]}],
       "nominal": 0,                             # as in os-optics-kit sensitivity ("$value" = nominal + offset;
                                                 # omitted: the base value of the field set_* ops write)
       "distribution": {"kind": "uniform", "low": -0.5, "high": 0.5},
       "binds": {"element": "L2", "surface": null, "field": "axial"}},   # optional, as in os-optics-kit sensitivity
      {"name": "hwp_angle", "unit": "deg", "ops": [...],
       "distribution": {"kind": "normal", "sigma": 2, "mean_offset": 0,
                        "truncate_sigma": 3}}    # or "bounds": [low, high] (offsets, parameter unit)
    ],
    "compensation": {                            # optional: solve compensators for every sample
      "enabled": true,                           # default true when the object is given
      "objective": [{"target": "spot_radius", "goal": 0, "scale": 0.02}],   # goal, scale in the target unit
      "compensators": [{"name": "refocus", "unit": "mm", "nominal": 0, "bounds": [-2, 2], "tolerance": 0.002,
                        "ops": [{"op": "transform", "selector": {"ids": ["focus"]}, "frame": "design",
                                 "translation_mm": ["$value", 0, 0]}]}],   # bounds: offsets from as-built
      "max_evaluations": 100, "max_sweeps": 4, "cost_tolerance": 1e-6        # per sample
    }
  }

Distributions of the offset from nominal (parameter unit): uniform(low, high) (low <= high; low == high is a fixed
offset) and normal(mean_offset, sigma) truncated to [mean_offset - k sigma, mean_offset + k sigma] (truncate_sigma k)
or to explicit bounds [low, high] (sigma 0 gives the fixed offset mean_offset, which must lie within the bounds).
With physical_groups, omit parameter distributions. Example for a common material batch:
  "physical_groups": [{"id":"glass.nd","kind":"shared","channels":{"value":["nd1","nd2"]},
    "limit":0.0005,"distribution":{"kind":"normal","truncate_sigma":3}}]
Use "radial" (x,y) for a disk, "surface_pv" (quartic,astig_0,astig_45) for one surface PV budget.
Every channel is a nonempty list of parameters in the same unit. Every parameter occurs once. Groups use
independent PCG64 streams keyed by sampler version, cohort (development by default, or holdout), seed and id.
--replay-samples DIR reuses a validated physical study's stored errors on a compatible design without drawing.

The holdout cohort requires physical_groups. Keep targets and compute_budget fixed for physical studies.
Without physical_groups the parameters are independent. Sampling: numpy Generator(PCG64(seed)) draws one uniform number u in [0, 1) per
sample and parameter, row by row (sample 1 parameters 1..P, then sample 2, ...); uniform: low + (high - low) u;
truncated normal: inverse CDF, mean_offset + sigma * Phi^-1(Phi(a) + (Phi(b) - Phi(a)) u) with a, b the standardized
bounds (statistics.NormalDist), clipped to the bounds against round-off; bounds holding less than 1e-9 of the normal
distribution (more than about 6 sigma into one tail) are refused (SPEC_INVALID). The first n samples of a larger
run with the same seed are identical. Same seed + same spec give the same samples.csv bytes (--verify-seed redraws
and compares).
--zero-tolerance replaces every distribution by the fixed offset 0: every sample then reproduces the nominal Project
hash and result exactly (the Engine run is deterministic; numerical tolerance 0).

Before any run: the spec, units and every sample's ops are validated, the base Project must pass
json_api.check_project, the ops at zero offset must reproduce the base Project hash (NOMINAL_MISMATCH otherwise), and
STUDY_DIR/sampling.json (normalized distributions, bounds, seed, generator, numpy version, samples.csv sha256) and
STUDY_DIR/samples.csv (sample_id, offset and applied value of every parameter) are written with study.json;
--draw-only stops there. Then the plan is written (plan.jsonl, requests/: s0000 nominal and one request per sample).
Execution: the samples are independent; every value is drawn before any run, so --workers N (N worker processes)
gives the same samples and results as one. --plan-only stops after planning (os-optics-kit study run executes the
plan, with the plots and report chosen here); --resume continues a planned or interrupted study, and a larger
--samples with the same seed keeps the samples already run (the first n samples are identical).

Each sample retains execution, quantity evidence and target assessments. Its shorthand is ERROR (not run),
FAIL (unmet), OUT_OF_MODEL (selected target applicability), UNKNOWN (indeterminate, or a target that does not
apply), PASS (every selected target is met), or NOT_APPLICABLE (no target is selected); a PARTIAL run (a
compute budget was reached) is never PASS or NOT_APPLICABLE but UNKNOWN when its targets are met or none is
selected. Counts use every requested sample as denominator; the PASS fraction among evaluable samples (PASS + FAIL)
is listed separately. These are simulated sample fractions for the stated
distributions. Per-target statistics use finite exact values with applicable dependencies; bounded
or unavailable values and unrelated diagnostics remain visible in the sample records.

Compensation (optional; --no-compensation ignores it and gives the same samples): every sample is recorded in three
stages, nominal (s0000), as_built (the sample record) and compensated (the as-built Project with the compensator
offsets that minimise sum(((value - goal) / scale)^2) over exact objective target values, found by coordinate
descent with golden-section line searches within the bounds, starting at offset 0). Before any run the compensator
ops must apply at offset 0 and both bounds (SPEC_INVALID), leave the base Project unchanged at offset 0
(NOMINAL_MISMATCH) and leave every as-built sample unchanged at offset 0 (COMPENSATOR_OVERLAP: a set_* compensator on
a field a parameter perturbs). Each sample's solve state is SOLVED, FAILED with a reason (AS_BUILT_ERROR,
EVALUATION_ERROR, NOT_CONVERGED, BOUNDS_HIT, RUN_STOPPED, WORSE_THAN_AS_BUILT; the as-built result is kept) or
NOT_EVALUATED (COMPENSATION_NOT_RUN: run without the compensation evaluator). The study records its evaluator,
os_optics_kit.study.compensation:run_compensated; --plan-only prints the study run command with it. Runs: the
top-level max_evaluations caps nominal + samples; each sample adds at most compensation.max_evaluations trials and one
compensated run (runs_max = 1 + samples * (compensation.max_evaluations + 2)); --time-limit-s and --max-memory-mib
apply to each Engine run, and a worker process (--workers) is terminated only when a sample passes the time limit
times its compensation.max_evaluations + 2 runs, plus 5 s. counts, the exit code and target_distributions are the
as-built outcomes; the compensation block (summary.json and stdout) holds the stage counts, solve states and failure
reasons. --resume runs the compensated samples again when the objective, a compensator (ops, nominal, bounds,
tolerance, unit, name) or a solver setting changed, and keeps them when only a description changed; a sample
interrupted during its solve runs again.

Stdout: one compact JSON document (counts with denominators, target distributions, samples whose runs carry
warnings, unsuccessful samples, execution, compensation when declared). Exit 0 completed with at least one PASS
sample (or drawn, planned), 1 no PASS sample (or a --verify-seed mismatch), 4 refused spec or invalid input, 130
cancelled (the study can be resumed).
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import csv
import io
import json
import math
from pathlib import Path
import time

from . import workflow_common as wc
from . import sweep_parameters as sweep
from . import sensitivity_analysis as sa
from . import tolerance_groups as groups
from .tolerance_groups import (
    compare_physical_samples as compare_physical_samples, draw_physical_samples as draw_physical_samples,
)
from .study import aggregate as agg, compensation as comp_mod, evaluators, options as opts, progress, store
from .study import requests as rq

PROG = "os-optics-kit tolerance"
KIND = "opensci-example.tolerance-study"
EXIT_CODES = {**wc.WORKFLOW_EXIT_CODES, "DRAWN": 0, "REPRODUCED": 0, "MISMATCH": 1, **opts.EXIT_CODES}
GENERATOR = "numpy.random.Generator(numpy.random.PCG64(seed))"
GROUP_GENERATOR = "numpy.random.Generator(numpy.random.PCG64(sha256([version, cohort, seed, group id])))"
PERCENTILES = (5, 25, 50, 75, 95)
ASSUMPTIONS = ("parameters are sampled independently", "each distribution describes the offset from the "
               "parameter's nominal value in the parameter's unit", "every sample is one deterministic Engine run "
               "of the base Project with all offsets applied in parameter order")


# --------------------------------------------------------------------------------------------- spec

def _distribution(parameter, raw, zero_tolerance):
    name, unit = parameter["name"], parameter["unit"]
    if zero_tolerance:
        return {"kind": "uniform", "low": 0.0, "high": 0.0, "bounds": [0.0, 0.0], "zero_tolerance": True}
    if not isinstance(raw, dict) or raw.get("kind") not in ("uniform", "normal"):
        raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: distribution.kind must be uniform or normal")

    def q(key, default=None):
        if key not in raw:
            if default is None:
                raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: distribution needs {key}")
            return default
        return sa.quantity(raw[key], unit, f"parameter {name} distribution.{key}")

    if raw["kind"] == "uniform":
        low, high = q("low"), q("high")
        if low > high:
            raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: uniform needs low <= high")
        return {"kind": "uniform", "low": low, "high": high, "bounds": [low, high]}
    sigma, mean = q("sigma"), q("mean_offset", 0.0)
    if sigma < 0:
        raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: sigma must be >= 0")
    if ("truncate_sigma" in raw) == ("bounds" in raw):
        raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: a normal distribution needs exactly one of "
                               "truncate_sigma or bounds [low, high]")
    if "truncate_sigma" in raw:
        k = raw["truncate_sigma"]
        if isinstance(k, bool) or not isinstance(k, (int, float)) or not k > 0 or not math.isfinite(k):
            raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: truncate_sigma must be a positive number")
        low, high = mean - float(k) * sigma, mean + float(k) * sigma
    else:
        bounds = raw["bounds"]
        if not isinstance(bounds, list) or len(bounds) != 2:
            raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: bounds must be [low, high]")
        low = sa.quantity(bounds[0], unit, f"parameter {name} distribution.bounds[0]")
        high = sa.quantity(bounds[1], unit, f"parameter {name} distribution.bounds[1]")
        if not low < high:
            raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: bounds need low < high")
    if sigma == 0 and not low <= mean <= high:
        raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: mean_offset lies outside the bounds")
    if sigma > 0 and not low < high:
        raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: the truncation interval is empty")
    if sigma > 0:
        from statistics import NormalDist

        standard = NormalDist()
        mass = standard.cdf((high - mean) / sigma) - standard.cdf((low - mean) / sigma)
        if not mass >= MIN_TRUNCATED_MASS:
            raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: the bounds [{low:.6g}, {high:.6g}] hold "
                                   f"{mass:.3g} of the normal distribution (mean_offset {mean:.6g}, sigma {sigma:.6g}), "
                                   f"less than {MIN_TRUNCATED_MASS:g}: they lie more than about 6 sigma into one "
                                   "tail, where the inverse CDF cannot be sampled in double precision; use bounds "
                                   "nearer the mean, a larger sigma or a uniform distribution",
                                   probability=mass, minimum_probability=MIN_TRUNCATED_MASS)
    out = {"kind": "normal", "sigma": sigma, "mean_offset": mean, "bounds": [low, high]}
    if "truncate_sigma" in raw:
        out["truncate_sigma"] = float(raw["truncate_sigma"])
    return out


def describe_distribution(parameter):
    d, unit = parameter["distribution"], parameter["unit"] or ""
    low, high = d["bounds"]
    if d["kind"] == "physical":
        return parameter["description"]
    if d["kind"] == "uniform":
        text = f"uniform({low:.6g}, {high:.6g}) {unit}"
    else:
        text = (f"normal(mean_offset {d['mean_offset']:.6g}, sigma {d['sigma']:.6g}) {unit}, "
                f"bounds [{low:.6g}, {high:.6g}]")
        if "truncate_sigma" in d:
            text += f" (+-{d['truncate_sigma']:.6g} sigma)"
    return text.replace("  ", " ").strip()


def normalize_spec(spec, *, build=None, base=None, seed=None, samples=None, zero_tolerance=False, nominals=None):
    """Validated parameters with distributions, sample count, seed and budget (WorkflowError before any run).
    ``base``: the base Project an omitted nominal is read from (as in os-optics-kit sensitivity); ``nominals``:
    ``{name: nominal}`` recorded by the study (a redraw does not need the base)."""
    parameters = spec.get("parameters")
    if not isinstance(parameters, list) or not parameters:
        raise wc.WorkflowError("SPEC_INVALID", "parameters must list at least one parameter")
    cohort = spec.get("cohort", "development")
    if cohort not in ("development", "holdout"):
        raise wc.WorkflowError("SPEC_INVALID", "cohort must be development or holdout")
    if "physical_groups" in spec:
        groups.check_assessment_ops(parameters)
    if cohort == "holdout" and "physical_groups" not in spec:
        raise wc.WorkflowError("SPEC_INVALID", "cohort holdout requires physical_groups to isolate its random streams")
    out, names = [], set()
    for index, parameter in enumerate(parameters):
        common = sa.common_parameter(parameter, index, build=build, base=None if nominals else base)
        if nominals and common["name"] in nominals and "nominal" not in parameter:
            common["nominal"] = nominals[common["name"]]
        if common["name"] in names:
            raise wc.WorkflowError("SPEC_INVALID", f"duplicate parameter name {common['name']!r}")
        names.add(common["name"])
        if "physical_groups" not in spec:
            common["distribution"] = _distribution(common, parameter.get("distribution"), zero_tolerance)
            common["description"] = describe_distribution(common)
        elif "distribution" in parameter:
            raise wc.WorkflowError("SPEC_INVALID", "declare distributions only on physical_groups when present")
        out.append(common)
    physical = {}
    if "physical_groups" in spec:
        physical = {"cohort": cohort, "physical_groups": groups.normalize(
            spec["physical_groups"], out, cohort=cohort, zero_tolerance=zero_tolerance, base=base)}
    count = spec.get("samples") if samples is None else samples
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise wc.WorkflowError("SPEC_INVALID", "samples must be a positive integer")
    seed = spec.get("seed") if seed is None else seed
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise wc.WorkflowError("SPEC_INVALID", "seed must be an integer >= 0 (spec seed or --seed)")
    budget = wc.evaluation_cap(spec, count + 1, f"the study needs {count + 1} runs ({count} samples + nominal)")
    return {**physical, "parameters": out, "samples": count, "seed": seed, "max_evaluations": budget,
            "targets": spec.get("targets"), "zero_tolerance": bool(zero_tolerance),
            "value_use": wc.value_use_setting(spec.get("value_use"))}


# --------------------------------------------------------------------------------------------- sampling

MIN_TRUNCATED_MASS = 1e-9  # smallest probability of a truncated normal's bounds that is sampled
_P_LOW, _P_HIGH = math.nextafter(0.0, 1.0), math.nextafter(1.0, 0.0)


def draw_samples(parameters, count, seed):
    """``[(sample_id, {name: offset})]`` for samples s0001.. (module docstring: generator, order, inverse CDF)."""
    import numpy as np
    from statistics import NormalDist

    if parameters and parameters[0]["distribution"]["kind"] == "physical":
        return groups.draw_offsets(parameters, count, seed)
    rng = np.random.Generator(np.random.PCG64(seed))
    uniforms = rng.random((count, len(parameters)))
    standard = NormalDist()
    rows = []
    for i in range(count):
        offsets = {}
        for j, parameter in enumerate(parameters):
            d = parameter["distribution"]
            u = float(uniforms[i, j])
            low, high = d["bounds"]
            if d["kind"] == "uniform":
                value = low + (high - low) * u
            elif d["sigma"] == 0.0:
                value = d["mean_offset"]
            else:
                a = standard.cdf((low - d["mean_offset"]) / d["sigma"])
                b = standard.cdf((high - d["mean_offset"]) / d["sigma"])
                p = min(max(a + (b - a) * u, _P_LOW), _P_HIGH)  # stays inside (0, 1) against round-off
                value = d["mean_offset"] + d["sigma"] * standard.inv_cdf(p)
            offsets[parameter["name"]] = min(max(value, low), high)
        rows.append((f"s{i + 1:04d}", offsets))
    return rows


def samples_columns(parameters):
    columns = ["sample_id"]
    if parameters and parameters[0].get("distribution", {}).get("kind") == "physical":
        columns += ["standard", "amplitudes", "standard_sha256", "physical_sha256"]
    for p in parameters:
        columns += [f"offset:{p['name']}", f"value:{p['name']}", f"unit:{p['name']}"]
    return columns


def _sample_row(parameters, sample_id, offsets, physical=None):
    row = {"sample_id": sample_id}
    if physical is not None:
        row.update({k: physical[k] for k in ("standard", "amplitudes", "standard_sha256", "physical_sha256")})
    for p in parameters:
        row[f"offset:{p['name']}"] = offsets[p["name"]]
        row[f"value:{p['name']}"] = p["nominal"] + offsets[p["name"]]
        row[f"unit:{p['name']}"] = p["unit"]
    return row


def samples_rows(parameters, drawn, physical=None):
    return [_sample_row(parameters, sid, offsets, None if physical is None else physical["samples"][index])
            for index, (sid, offsets) in enumerate(drawn)]


def write_samples(study_dir, normalized, drawn, physical=None):
    """samples.csv and sampling.json (written before any run); returns the samples.csv sha256."""
    parameters = normalized["parameters"]
    if normalized.get("physical_groups") and physical is None:
        raise wc.WorkflowError("SAMPLES_INVALID", "a grouped archive needs the original dimensionless draws")
    path = wc.write_csv(Path(study_dir) / "samples.csv", samples_rows(parameters, drawn, physical),
                        samples_columns(parameters))
    digest = wc.sha256_file(path)
    wc.write_json(Path(study_dir) / "sampling.json", sampling_record(normalized, digest, physical))
    return digest


def _generator(normalized):
    return GROUP_GENERATOR if normalized.get("physical_groups") else GENERATOR


def _assumptions(normalized):
    return [groups.ASSUMPTION, *ASSUMPTIONS[1:]] if "physical_groups" in normalized else list(ASSUMPTIONS)


def sampling_record(normalized, digest, physical=None):
    if physical is None:
        import numpy as np

        extra, numpy_version = {}, np.__version__
        order = "one uniform number per sample and parameter, sample by sample, parameters in spec order"
    else:
        numpy_version = physical["numpy_version"]
        extra = {k: physical[k] for k in ("version", "basis_sha256", "input_sha256", "cohort")}
        extra["physical_groups"] = physical["groups"]
        if "replayed_from" in physical:
            extra["replayed_from"] = physical["replayed_from"]
        order = groups.DRAW_ORDER
    return {"kind": f"{KIND}-sampling", "generator": _generator(normalized), "numpy_version": numpy_version, **extra,
            "seed": normalized["seed"], "samples": normalized["samples"],
            "zero_tolerance": normalized["zero_tolerance"],
            "draw_order": order,
            "assumptions": _assumptions(normalized),
            "parameters": [{"name": p["name"], "unit": p["unit"], "nominal": p["nominal"],
                            "distribution": p["distribution"], "description": p["description"]}
                           for p in normalized["parameters"]],
            "samples_csv_sha256": digest}


def _input_digest(study):
    # Execution timestamps, completed sample counts and study directory are deliberately outside the input.
    keys = ("kind", "spec", "options", "seed", "base_project", "normalized", "engine", "installed_catalog",
            "sampling", "sampling_basis")
    return wc.canonical_digest({key: study[key] for key in keys})


def _read_saved(study_dir, study, recorded):
    normalized = study["normalized"]
    if study["kind"] != KIND or not normalized.get("physical_groups"):
        raise ValueError("expected a tolerance study with physical_groups")
    basis = groups.sampling_basis(normalized)
    groups.check_assessment_ops([normalized["parameters"], normalized.get("compensation")], code="SAMPLES_INVALID")
    groups.validate_mappings(basis["groups"])
    digest = groups.basis_digest(basis)
    source = study["sampling_basis"]
    if (set(source) - {"version", "basis_sha256", "numpy_version", "replayed_from"} or
            source["version"] != groups.VERSION or source["basis_sha256"] != digest or
            not isinstance(source["numpy_version"], str) or not source["numpy_version"]):
        raise ValueError("unsupported physical sampler or invalid group identity")
    physical = {**basis, **source, "input_sha256": _input_digest(study)}
    path = study_dir / "samples.csv"
    csv_digest = wc.sha256_file(path)
    expected = sampling_record(normalized, csv_digest, physical)
    if wc.canonical_digest(recorded) != wc.canonical_digest(expected):
        raise ValueError("sampling.json disagrees with study inputs or samples.csv")
    parameters, rows = normalized["parameters"], []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames != samples_columns(parameters):
            raise ValueError("unexpected physical sample columns")
        for index, row in enumerate(reader, 1):
            sid = f"s{index:04d}"
            sample = groups.sample_record(basis["groups"], digest, sid, json.loads(row["standard"]))
            expected_row = _sample_row(parameters, sid, sample["offsets"], sample)
            if row != {k: wc.csv_cell(v) for k, v in expected_row.items()}:
                raise ValueError(f"{sid}: recorded offsets, values, units or identities disagree")
            rows.append(sample)
    if len(rows) != normalized["samples"]:
        raise ValueError("unexpected number of physical samples")
    return {**physical, "samples": rows, "samples_csv_sha256": csv_digest}


def read_physical_samples(study_dir):
    """Read the checked frozen vectors, without drawing, loading a Project, importing NumPy or running the Engine."""
    study_dir = Path(study_dir)
    try:
        return _read_saved(study_dir, wc.read_json(study_dir / "study.json"), wc.read_json(study_dir / "sampling.json"))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, csv.Error) as exc:
        raise wc.WorkflowError("SAMPLES_INVALID", f"invalid stored physical samples: {exc}") from None


def _replay(normalized, source_dir):
    """Preserve physical errors and the originating generator version. Nominals may differ across designs."""
    saved = read_physical_samples(source_dir)
    basis = groups.sampling_basis(normalized)
    if groups.basis_digest(basis) != saved["basis_sha256"] or normalized["samples"] != len(saved["samples"]):
        raise wc.WorkflowError("SAMPLES_INCOMPATIBLE", "replay requires the same cohort, sample count, seed, "
                               "groups, channels, units, local edits, distributions, limits and zero-tolerance mode")
    return {**basis, "samples": saved["samples"], "basis_sha256": saved["basis_sha256"],
            "numpy_version": saved["numpy_version"],
            "replayed_from": {k: saved[k] for k in ("input_sha256", "samples_csv_sha256")}}


def _check_replay_dir(study_dir, replay_samples):
    if replay_samples is not None:
        out, source = Path(study_dir).resolve(), Path(replay_samples).resolve()
        if out.is_relative_to(source) or source.is_relative_to(out):
            raise wc.WorkflowError("BAD_ARGUMENT", "put the replay and its source in separate study directories")


def _drawn(physical):
    return [(row["sample_id"], row["offsets"]) for row in physical["samples"]]


def _redrawn_digest(parameters, drawn, physical=None):
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    columns = samples_columns(parameters)
    writer.writerow(columns)
    for row in samples_rows(parameters, drawn, physical):
        writer.writerow([wc.csv_cell(row.get(c)) for c in columns])
    return wc.sha256_bytes(buffer.getvalue().encode("utf-8"))


def verify_samples(study_dir):
    """Redraw the samples of a study from its saved spec, seed and options and compare with samples.csv."""
    study_dir = Path(study_dir)
    study = wc.read_json(study_dir / "study.json")
    options = study["options"]
    saved_parameters = (study.get("normalized") or {}).get("parameters") or []
    nominals = {p["name"]: p["nominal"] for p in saved_parameters}
    normalized = normalize_spec(study["spec"], seed=options["seed"], samples=options["samples"],
                                zero_tolerance=options["zero_tolerance"], nominals=nominals,
                                build=(lambda values: None) if options.get("build_function") else None)
    saved = wc.sha256_file(study_dir / "samples.csv")
    recorded = wc.read_json(study_dir / "sampling.json").get("samples_csv_sha256")
    result = {"seed": normalized["seed"], "samples": normalized["samples"], "generator": _generator(normalized),
              "samples_csv_sha256": saved, "recorded_sha256": recorded, "study_dir": study_dir.as_posix()}
    if "physical_groups" in normalized:
        try:
            physical = read_physical_samples(study_dir)
        except wc.WorkflowError as exc:
            return {**result, "status": "MISMATCH", "redrawn_sha256": None, "reason": str(exc)}
        # The original Project is unnecessary. Use the verified mapping of its nominal frames.
        for group, stored in zip(normalized["physical_groups"], physical["groups"], strict=True):
            group["mapping"] = stored["mapping"]
        fresh = draw_physical_samples(normalized)
        redrawn = _redrawn_digest(normalized["parameters"], _drawn(fresh), fresh)
        if fresh["numpy_version"] != physical["numpy_version"]:
            return {**result, "status": "MISMATCH", "redrawn_sha256": redrawn, "reason": "NumPy version changed"}
    else:
        drawn = draw_samples(normalized["parameters"], normalized["samples"], normalized["seed"])
        redrawn = _redrawn_digest(normalized["parameters"], drawn)
    same = redrawn == saved == recorded
    return {"status": "REPRODUCED" if same else "MISMATCH", "seed": normalized["seed"],
            "samples": normalized["samples"], "generator": _generator(normalized), "redrawn_sha256": redrawn,
            "samples_csv_sha256": saved, "recorded_sha256": recorded, "study_dir": study_dir.as_posix()}


# --------------------------------------------------------------------------------------------- statistics

def _used(row, target_id, value_use):
    kind = row.get(f"target:{target_id}:value_kind")
    return bool(row.get(f"target:{target_id}:exact")) if kind is None else wc.value_usable(kind, value_use)


def target_distributions(rows, targets, units, value_use="exact"):
    """Statistics over each target's used values (``value_use``: exact applicable values by default, every finite
    reported value with ``reported``), with count and requested denominator."""
    import numpy as np

    out = {}
    total = len(rows)
    for target_id in targets:
        values = [r.get(f"target:{target_id}") for r in rows if _used(r, target_id, value_use)]
        values = [v for v in values if isinstance(v, (int, float))]
        statuses = {}
        for r in rows:
            key = r.get(f"target:{target_id}:status") if _used(r, target_id, value_use) else \
                r["outcome"]
            statuses[key or "NO_VALUE"] = statuses.get(key or "NO_VALUE", 0) + 1
        population = ("samples with a finite exact target value and applicable dependencies" if value_use == "exact"
                      else "samples with a finite reported target value (values_used counts their kinds)")
        entry = {"unit": units.get(target_id), "count": len(values), "denominator": total,
                 "population": population, "status_counts": statuses}
        if value_use != "exact":
            entry["values_used"] = wc.values_used(rows, [f"target:{target_id}"], value_use)[f"target:{target_id}"]
        if values:
            array = np.asarray(values, dtype=float)
            entry.update({"min": float(array.min()), "max": float(array.max()), "mean": float(array.mean()),
                          "std": float(array.std()),
                          **{f"p{q:02d}": float(np.percentile(array, q)) for q in PERCENTILES}})
        out[target_id] = entry
    return out


def zero_offset_check(rows, nominal_row, targets):
    """Samples whose offsets are all exactly 0 compared with the nominal run (exact equality expected)."""
    zero = [r for r in rows if all(r.get(k) == 0.0 for k in r if k.startswith("param:") and k.count(":") == 1)]
    if not zero:
        return None
    differences = {}
    for target_id in targets:
        nominal = nominal_row.get(f"target:{target_id}")
        diffs = [abs(r[f"target:{target_id}"] - nominal) for r in zero
                 if isinstance(r.get(f"target:{target_id}"), (int, float)) and isinstance(nominal, (int, float))]
        differences[target_id] = max(diffs) if diffs else None
    same_hash = sum(1 for r in zero if r.get("result_hash") == nominal_row.get("result_hash"))
    same_project = sum(1 for r in zero if r.get("project_hash") == nominal_row.get("project_hash"))
    return {"samples": len(zero), "same_project_hash": same_project, "same_result_hash": same_hash,
            "max_abs_difference": differences, "numerical_tolerance": 0.0,
            "agrees": same_hash == len(zero) and all(v == 0.0 for v in differences.values() if v is not None)}


# --------------------------------------------------------------------------------------------- study

def _draw(spec, *, base, build, base_path, spec_dir, seed, samples, zero_tolerance, plots, report,
          compensation=True, evaluator="run_project", keep_runs=None, replay_samples=None):
    """Validate, draw or replay, and prepare the study header before creating an output directory."""
    document, base_info = sa.resolve_base(spec, spec_dir=spec_dir, base=base, base_path=base_path, build=build)
    normalized = normalize_spec(spec, build=build, base=document, seed=seed, samples=samples,
                                zero_tolerance=zero_tolerance)
    parameters = normalized["parameters"]
    if build is not None:
        document = build({p["name"]: p["nominal"] for p in parameters})
        if "physical_groups" in normalized:
            document = deepcopy(document)  # a builder may reuse and mutate one Project for each call
    checked = sa.check_base(document, parameters, build=build)
    targets = sa.selected_targets(document, normalized["targets"])
    units = sa.target_units(document)
    raw_plan = spec.get("compensation")
    if "physical_groups" in normalized and compensation and isinstance(raw_plan, dict) and raw_plan.get("enabled", True):
        groups.check_assessment_ops(raw_plan)
    plan = comp_mod.normalize(raw_plan, document=document, targets=list(units), units=units,
                              parameter_names=[p["name"] for p in parameters], enabled=compensation)
    physical = None
    if "physical_groups" in normalized:
        if build is not None:
            groups.bind_groups(normalized["physical_groups"], parameters, document)
        physical = (draw_physical_samples(normalized) if replay_samples is None
                    else _replay(normalized, replay_samples))
        drawn = _drawn(physical)
    else:
        if replay_samples is not None:
            raise wc.WorkflowError("BAD_ARGUMENT", "--replay-samples requires physical_groups")
        drawn = draw_samples(parameters, normalized["samples"], normalized["seed"])
    budget = {"max_evaluations": normalized["max_evaluations"], "samples": normalized["samples"] + 1}
    compensated = {}
    if plan is not None:
        normalized["compensation"] = plan
        documents = _sample_documents(document, parameters, drawn, build, fixed=physical is not None)
        comp_mod.check_documents(plan, document, list(documents), parameters)
        budget["runs_max"] = comp_mod.runs_max(plan, normalized["samples"])
        compensated["evaluator"] = comp_mod.EVALUATOR
    if evaluator == "session":  # a session study records its evaluator (the compensated one with a plan)
        compensated = opts.session_keys(evaluator, keep_runs, comp_mod.SESSION_EVALUATOR if plan is not None
                                        else evaluators.SESSION_EVALUATOR)
    header = store.study_header(
        KIND, spec=spec,
        options={"seed": normalized["seed"], "samples": normalized["samples"],
                 "zero_tolerance": normalized["zero_tolerance"], "build_function": base_info.get("build_function")},
        normalized={**normalized, "targets": targets,
                    "parameters": [{**p, "values": [p["description"]]} for p in parameters]},
        base_project={**base_info, "project_hash": checked["project_hash"],
                      "engine_input_hash": checked["engine_input_hash"],
                      "document_sha256": wc.canonical_digest(document)},
        seed=normalized["seed"], sampling=_generator(normalized), assumptions=_assumptions(normalized),
        budget=budget, stop_on=[], analysis={"target_units": units},
        present={"plots": bool(plots), "report": bool(report)}, **compensated)
    if physical is not None:
        header["sampling_basis"] = {k: physical[k] for k in ("version", "numpy_version", "basis_sha256",
                                                            "replayed_from") if k in physical}
        physical["input_sha256"] = _input_digest(header)
    return normalized, document, header, targets, drawn, physical


def _sample_documents(document, parameters, drawn, build, *, fixed=False):
    """Yield each as-built Project. A refused one is never run."""
    for sample_id, offsets in drawn:
        try:
            project = sa.offset_document(document, parameters, offsets, build=build)
        except wc.WorkflowError:
            continue
        if fixed:
            groups.check_assessment(document, project, sample_id)
        yield sample_id, project


def plan_tolerance(spec, study_dir, *, base=None, build=None, base_path=None, spec_dir=None, overwrite=False,
                   seed=None, samples=None, zero_tolerance=False, resume=False, plots=True, report=True,
                   outputs=None, compensation=True, evaluator="run_project", keep_runs=None, replay_samples=None):
    """Validate ``spec``, draw the samples and write the planned study: samples.csv and sampling.json, then s0000
    nominal and one request per drawn sample, all before any run. ``evaluator`` / ``keep_runs``: the evaluator
    mode and keep rule the study records (``sweep_parameters.plan_sweep``). Returns ``(study_dir, normalized,
    digest)``."""
    _check_replay_dir(study_dir, replay_samples)
    normalized, document, header, targets, drawn, physical = _draw(
        spec, base=base, build=build, base_path=base_path, spec_dir=spec_dir, seed=seed, samples=samples,
        zero_tolerance=zero_tolerance, plots=plots, report=report, compensation=compensation,
        evaluator=evaluator or "run_project", keep_runs=keep_runs, replay_samples=replay_samples)
    parameters = normalized["parameters"]
    plan = normalized.get("compensation")
    sample_labels = {"role": "sample"} if plan is None else {
        "role": "sample", comp_mod.PLAN_LABEL: plan, rq.EVALUATION_LABEL: comp_mod.plan_identity(plan)}
    requests = [sa.offset_request("s0000", document, parameters, {}, build=None, targets=targets,
                                  labels={"role": "nominal"}, outputs=outputs)]
    for index, (sample_id, offsets) in enumerate(drawn):
        labels = sample_labels
        if physical is not None:
            sample = physical["samples"][index]
            labels = {**labels, "physical_sha256": sample["physical_sha256"],
                      "standard_sha256": sample["standard_sha256"], "cohort": physical["cohort"]}
        request = sa.offset_request(sample_id, document, parameters, offsets, build=build, targets=targets,
                                    labels=labels, outputs=outputs)
        if physical is not None:
            groups.check_assessment(document, request["project"], sample_id)
        requests.append(request)
    study_dir, resuming = sa.prepare_dir(study_dir, overwrite, resume)
    store.plan_study(study_dir, header, requests, resume=resuming, evaluator=evaluator or "run_project")
    digest = write_samples(study_dir, normalized, drawn, physical)
    return study_dir, normalized, digest


def draw_tolerance(spec, study_dir, *, base=None, build=None, base_path=None, spec_dir=None, overwrite=False,
                   seed=None, samples=None, zero_tolerance=False, replay_samples=None, compensation=True):
    """Validate ``spec``, draw the samples and write only study.json, samples.csv and sampling.json (no requests:
    ``--plan-only`` writes the plan). Returns the DRAWN document."""
    _check_replay_dir(study_dir, replay_samples)
    normalized, _document, header, _targets, drawn, physical = _draw(
        spec, base=base, build=build, base_path=base_path, spec_dir=spec_dir, seed=seed, samples=samples,
        zero_tolerance=zero_tolerance, plots=False, report=False, replay_samples=replay_samples,
        compensation=compensation)
    header.pop("present", None)
    if build is not None and physical is not None and "compensation" not in normalized:
        # Draw-only produces no requests. Validate each builder result before freezing this sample set.
        for sid, project in _sample_documents(_document, normalized["parameters"], drawn, build):
            groups.check_assessment(_document, project, sid)
    study_dir, _resuming = sa.prepare_dir(study_dir, overwrite)
    wc.write_json(study_dir / store.STUDY_FILE, header)
    digest = write_samples(study_dir, normalized, drawn, physical)
    return {"status": "DRAWN", "kind": f"{KIND}-summary", "seed": normalized["seed"],
            "samples": normalized["samples"], "samples_csv_sha256": digest,
            "parameters": [{"name": p["name"], "unit": p["unit"], "distribution": p["description"]}
                           for p in normalized["parameters"]],
            "paths": {"study_dir": study_dir.as_posix(), "samples": "samples.csv", "sampling": "sampling.json",
                      "study": "study.json"}}


def run_tolerance(spec, study_dir, *, base=None, build=None, base_path=None, spec_dir=None, overwrite=False,
                  seed=None, samples=None, zero_tolerance=False, draw_only=False, plots=True, report=True,
                  workers=1, scheduler=None, evaluator=None, limits=None, resume=False, plan_only=False, outputs=None,
                  on_progress=None, compensation=True, keep_runs=None, replay_samples=None):
    """Draw, save, run and analyse the tolerance samples of ``spec`` (module docstring); returns the summary.

    ``base`` / ``build`` as in sensitivity_analysis.run_sensitivity (``build(values)`` gets nominal + offset of
    every parameter). ``seed`` / ``samples`` override the spec; ``draw_only`` writes the sample set (study.json,
    samples.csv, sampling.json) and stops (it does not take ``resume`` or ``plan_only``). Execution arguments as in ``sweep_parameters.run_sweep``.
    ``compensation``: False ignores the spec's ``compensation`` object (``study.compensation``); with one, the
    study records and uses the evaluator ``study.compensation.run_compensated`` (``EVALUATOR_MISMATCH`` for the
    default ``run_project``, which would skip the compensation); with ``evaluator="session"`` it records and uses
    ``study.compensation.run_compensated_session``. ``keep_runs``: as in ``sweep_parameters.run_sweep`` (best: the
    nominal ``s0000``; a kept run is the as-built run)."""
    raw = spec.get("compensation") if compensation else None
    if (isinstance(raw, dict) and raw.get("enabled", True) is not False and evaluator is not None
            and evaluators.evaluator_name(evaluator) == evaluators.DEFAULT_EVALUATOR):
        raise wc.WorkflowError("EVALUATOR_MISMATCH", "a compensated tolerance study is evaluated by "
                               f"{comp_mod.EVALUATOR}; {evaluators.DEFAULT_EVALUATOR} runs the as-built samples only "
                               "(use --no-compensation for that)", recorded=comp_mod.EVALUATOR,
                               given=evaluators.DEFAULT_EVALUATOR)
    if draw_only:
        if resume:
            raise wc.WorkflowError("BAD_ARGUMENT", "--draw-only writes a new sample set and does not take --resume; "
                                   "use --plan-only --resume to extend a planned study")
        if plan_only:
            raise wc.WorkflowError("BAD_ARGUMENT", "--draw-only writes the sample set only and does not take "
                                   "--plan-only; give --plan-only alone to write the sample set and the plan")
        return draw_tolerance(spec, study_dir, base=base, build=build, base_path=base_path, spec_dir=spec_dir,
                              overwrite=overwrite, seed=seed, samples=samples, zero_tolerance=zero_tolerance,
                              replay_samples=replay_samples, compensation=compensation)
    mode, evaluator = opts.study_mode(evaluator, study_dir, resume)
    keep_rule = opts.keep_rule(keep_runs, mode, study_dir, resume)
    study_dir, normalized, digest = plan_tolerance(
        spec, study_dir, base=base, build=build, base_path=base_path, spec_dir=spec_dir, overwrite=overwrite,
        seed=seed, samples=samples, zero_tolerance=zero_tolerance, resume=resume, plots=plots, report=report,
        outputs=outputs, compensation=compensation, evaluator=mode, keep_runs=keep_rule, replay_samples=replay_samples)
    compensated = comp_mod.SESSION_EVALUATOR if mode == "session" else comp_mod.EVALUATOR
    if normalized.get("compensation") is not None and (evaluator is None or mode == "session"):
        evaluator = compensated
    if plan_only:
        planned = opts.planned_summary(study_dir, KIND, {"samples_csv_sha256": digest})
        if normalized.get("compensation") is not None:
            planned["next"] = progress.run_command(study_dir, resume=False, evaluator=compensated)
            planned["evaluator"] = compensated
            planned["runs_max"] = comp_mod.runs_max(normalized["compensation"], normalized["samples"])
        return planned
    return sa.execute(study_dir, KIND, aggregate=aggregate_tolerance, workers=workers, scheduler=scheduler,
                      evaluator=evaluator, limits=limits, resume=resume, on_progress=on_progress,
                      keep_runs=keep_rule)


def _labels_match(sample, entry, record, parameters, cohort):
    """Check the execution labels, including a NOT_RUN record synthesized from the plan."""
    offsets = sample["offsets"]
    expected = {p["name"]: {"value": p["nominal"] + offsets[p["name"]], "offset": offsets[p["name"]],
                            "unit": p["unit"]} for p in parameters}
    for labels in (entry.get("labels") or {}, record):
        if (labels.get("cohort") != cohort or labels.get("physical_sha256") != sample["physical_sha256"]
                or labels.get("standard_sha256") != sample["standard_sha256"] or labels.get("parameters") != expected):
            return False
    return record.get("sample_id") == sample["sample_id"]


def aggregate_tolerance(study_dir, *, plots=None, report=None):
    """Counts, target distributions, ``table.csv``, ``summary.json`` and (as planned, or as given) plots and report
    from the saved samples of a tolerance study; no Engine run."""
    t_start = time.perf_counter()
    study_dir = Path(study_dir)
    study = store.read_study(study_dir)
    plots, report = sa.presentation_choice(study, plots, report)
    normalized = study["normalized"]
    parameters = normalized["parameters"]
    targets = normalized["targets"]
    units = study["analysis"]["target_units"]
    sampling = wc.read_json(study_dir / "sampling.json")
    digest = sampling.get("samples_csv_sha256")
    physical = None
    if normalized.get("physical_groups"):
        physical = {s["sample_id"]: s for s in read_physical_samples(study_dir)["samples"]}
    zero = {p["name"]: 0.0 for p in parameters}
    plan = normalized.get("compensation")
    nominal, nominal_row, rows, offsets_by_sample = None, None, [], []
    for entry, record in agg.collect_records(study_dir):
        sample_id = entry["sample_id"]
        if record.get("role") == "nominal":
            nominal = record
            nominal_row = agg.row_from_record(sample_id, zero, parameters, record, study_dir)
            continue
        offsets = agg.parameter_values(record, parameters, "offset")
        offsets_by_sample.append(offsets)
        row = agg.row_from_record(sample_id, offsets, parameters, record, study_dir)
        if physical is not None:
            sample = physical.pop(sample_id, None)
            if not sample or not _labels_match(sample, entry, record, parameters, normalized["cohort"]):
                raise wc.WorkflowError("SAMPLES_INVALID", f"{sample_id}: record disagrees with frozen physical errors")
            row.update({k: record[k] for k in ("physical_sha256", "standard_sha256", "cohort")})
        for p in parameters:
            row[f"param:{p['name']}:value"] = p["nominal"] + offsets[p["name"]]
        if plan is not None:
            row.update(comp_mod.row_fields(record, plan))
        rows.append(row)
    if physical:
        raise wc.WorkflowError("SAMPLES_INVALID", "the plan omits physical samples", missing=sorted(physical))
    if plan is not None:
        nominal_row["result_stage"] = "nominal"
    sweep.select_best(rows, [{"outcome": ["PASS"]}], None)
    counts = agg.counts(rows)
    qualifier = "" if "physical_groups" in normalized else "independent "
    counts["pass_fraction"]["definition"] = (
        f"PASS samples / all requested samples: fraction of the simulated samples, drawn from the stated {qualifier}"
        "distributions, in which every selected target passed")
    status = "COMPLETED" if counts["by_outcome"]["PASS"] else "NO_FEASIBLE"
    all_rows = [{**nominal_row, "role": "nominal", "feasible": None, "constraint_failures": []}] + \
        [{**r, "role": "sample"} for r in rows]
    study = agg.finish_study(study_dir, [nominal_row, *rows])  # first: refused while an execution owns the study
    columns = agg.write_table(study_dir, all_rows)
    summary = {
        "status": status, "kind": f"{KIND}-summary",
        "sampling": {"generator": _generator(normalized), "seed": normalized["seed"], "samples": normalized["samples"],
                     "zero_tolerance": normalized["zero_tolerance"], "samples_csv_sha256": digest,
                     "assumptions": _assumptions(normalized),
                     **({k: sampling[k] for k in ("version", "input_sha256", "basis_sha256", "physical_groups",
                                                  "cohort", "numpy_version", "replayed_from") if k in sampling}
                        if "physical_groups" in normalized else {})},
        "parameters": [{"name": p["name"], "unit": p["unit"], "nominal": p["nominal"],
                        "nominal_source": p.get("nominal_source"),
                        "distribution": p["distribution"], "description": p["description"],
                        "sampled": _sampled_range([o[p["name"]] for o in offsets_by_sample]),
                        **({"binds": p["binds"]} if p.get("binds") else {})} for p in parameters],
        "selected_targets": targets,
        "nominal": {"sample_id": "s0000", "outcome": nominal["outcome"], "status": nominal["status"],
                    "model_scope_issues": nominal["model_scope_issues"],
                    "targets": [{k: t.get(k) for k in ("id", "value", "unit", "status", "assessment", "quantity_state", "power_upper_bound_W")} for t in nominal["targets"]
                                if t["id"] in targets], "run_dir": nominal_row["run_dir"]},
        "counts": counts,
        "target_distributions": target_distributions(rows, targets, units, normalized.get("value_use", "exact")),
        **({"value_use": normalized["value_use"]} if normalized.get("value_use", "exact") != "exact" else {}),
        "zero_offset_check": zero_offset_check(rows, nominal_row, targets),
        "feasible": counts["by_outcome"]["PASS"], "constraints": [{"outcome": ["PASS"]}], "objective": None,
        "best": None, "no_feasible": None if status == "COMPLETED" else {
            "message": "no sample passed every selected target",
            "failed_constraints": {f"outcome {k}": v for k, v in counts["by_outcome"].items() if k != "PASS" and v}},
        "stopped_by": None, "targets": agg.target_units(rows), "columns": columns, "rows": rows,
        "identity": agg.identity(study, [nominal_row, *rows], study["base_project"]["project_hash"]),
        "paths": {"study_dir": study_dir.as_posix(), "study": "study.json", "sampling": "sampling.json",
                  "samples_table": "samples.csv", "table": "table.csv", "summary": "summary.json",
                  "samples": "samples"},
        "seconds": None,
    }
    if plan is not None:
        summary["compensation"] = comp_mod.summarize(
            rows, plan, targets, units, nominal_row,
            next_command=progress.run_command(study_dir, resume=True,
                                              evaluator=study.get("evaluator") or comp_mod.EVALUATOR))
    agg.write_summary(study_dir, summary)
    skipped = sa.matplotlib_missing() if plots else "plots disabled"
    if skipped is None:
        summary["plots"] = plot_tolerance(study_dir, summary)
        summary["paths"]["plots"] = "plots"
    else:
        summary["plots"] = {"written": [], "skipped": skipped}
    if report:
        summary["report"] = sa.append_report(
            study_dir, plots=[study_dir / "plots"] if skipped is None else None, title="Tolerance sampling",
            lines=report_lines(summary), extra={"tolerance": {k: summary[k] for k in (
                "sampling", "parameters", "nominal", "counts", "target_distributions", "zero_offset_check",
                *(("compensation",) if summary.get("compensation") else ()))}},
            artifacts=[(study_dir / "samples.csv", "sampled offsets"),
                       (study_dir / "sampling.json", "sampling record")])
        summary["paths"]["report"] = "report/report.md"
    summary["seconds"] = round(sa.execution_seconds(study) + time.perf_counter() - t_start, 3)
    agg.write_summary(study_dir, summary)
    return summary


def _sampled_range(values):
    return {"min": min(values), "max": max(values), "count": len(values)}


# --------------------------------------------------------------------------------------------- outputs

def plot_tolerance(study_dir, summary):
    """Histogram per selected target (values of in-model samples, target bounds) and per parameter (sampled
    offsets, distribution bounds)."""
    from . import plot_results as pr

    study_dir = Path(study_dir)
    out_dir = study_dir / "plots"
    common = {"engine_build": summary["identity"]["engine"]["engine_build_id"],
              "catalog_version": summary["identity"]["catalog_version"]}
    written = []
    total = len(summary["rows"])
    for target_id in summary["selected_targets"]:
        unit = summary["target_distributions"][target_id]["unit"]
        value_use = summary.get("value_use", "exact")
        values = [r.get(f"target:{target_id}") if _used(r, target_id, value_use) else None
                  for r in summary["rows"]]
        bounds = None
        for _entry, record in agg.collect_records(study_dir):
            target = next((t for t in record.get("targets") or [] if t["id"] == target_id), None)
            if target and target.get("bounds"):
                bounds = wc.target_bounds(target)
                break
        result = pr.plot_histogram(values, unit, out_dir, f"histogram_{target_id}",
                                   title=f"{target_id}, in-model samples", xlabel=f"{target_id} [{unit}]",
                                   bounds=bounds, source=study_dir / "table.csv", **common)
        written.append({"kind": "target", "id": target_id, "plotted": result["plotted"], "total": total,
                        **result["out"]})
    for parameter in summary["parameters"]:
        low, high = parameter["distribution"]["bounds"]
        values = [r.get(f"param:{parameter['name']}") for r in summary["rows"]]
        result = pr.plot_histogram(values, parameter["unit"], out_dir, f"histogram_param_{parameter['name']}",
                                   title=f"{parameter['name']} offsets ({parameter['distribution']['kind']})",
                                   xlabel=f"{parameter['name']} offset from nominal [{parameter['unit'] or '1'}]",
                                   bounds={"minimum": low, "maximum": high}, source=study_dir / "samples.csv",
                                   **common)
        written.append({"kind": "parameter", "id": parameter["name"], "plotted": result["plotted"],
                        "total": total, **result["out"]})
    return {"written": written}


def report_lines(summary):
    sampling, counts = summary["sampling"], summary["counts"]
    pf, pe = counts["pass_fraction"], counts["pass_fraction_among_evaluable"]
    lines = [f"Sampling: {sampling['samples']} samples, seed {sampling['seed']}, {sampling['generator']}; "
             + "; ".join(sampling["assumptions"]) + ". Sampled offsets: [samples.csv](../samples.csv) (sha256 "
             f"`{sampling['samples_csv_sha256'][:16]}`), record [sampling.json](../sampling.json).", ""]
    lines += sa.sweep_table(["parameter", "unit", "nominal", "distribution of the offset", "sampled min",
                             "sampled max"],
                            [[p["name"], p["unit"] or "-", sa.fmt(p["nominal"]), p["description"],
                              sa.fmt(p["sampled"]["min"]), sa.fmt(p["sampled"]["max"])] for p in summary["parameters"]])
    lines += ["", "Nominal (s0000): outcome " + summary["nominal"]["outcome"] + "; " + "; ".join(
        f"{t['id']} = {sa.fmt(t['value'])} {t['unit']} {t['status']}" for t in summary["nominal"]["targets"]), ""]
    lines += sa.sweep_table(["outcome", "samples", "of requested"], [
        [k, v, counts["requested"]] for k, v in counts["by_outcome"].items()])
    lines += ["", f"PASS fraction (every selected target passed): {pf['numerator']}/{pf['denominator']} of all "
                  f"simulated samples = {sa.fmt(pf['value'], 6)}; among evaluable samples (PASS + FAIL): "
                  f"{pe['numerator']}/{pe['denominator']}"
                  + (f" = {sa.fmt(pe['value'], 6)}" if pe["value"] is not None else "") + ". This is the "
                  "fraction of simulated samples under the stated distributions and independence.", ""]
    rows = []
    for target_id, d in summary["target_distributions"].items():
        rows.append([target_id, d["unit"], f"{d['count']}/{d['denominator']}", sa.fmt(d.get("min")),
                     sa.fmt(d.get("p05")), sa.fmt(d.get("p50")), sa.fmt(d.get("p95")), sa.fmt(d.get("max")),
                     sa.fmt(d.get("mean")), sa.fmt(d.get("std")),
                     ", ".join(f"{k} {v}" for k, v in d["status_counts"].items())])
    lines += ["Target values over samples with a finite exact target value and applicable dependencies (numpy linear percentiles):", ""]
    lines += sa.sweep_table(["target", "unit", "count", "min", "p05", "median", "p95", "max", "mean", "std",
                             "per-target status"], rows) + [""]
    check = summary["zero_offset_check"]
    if check is not None:
        lines.append(f"Zero-offset samples: {check['samples']}; same result hash as nominal: "
                     f"{check['same_result_hash']}; maximum absolute target difference: "
                     f"{wc.canonical_json(check['max_abs_difference'])} (tolerance 0).")
        lines.append("")
    if summary.get("compensation"):
        lines += [""] + comp_mod.report_lines(summary["compensation"], sa.sweep_table)
    lines.append("Reproduce the sample set: `os-optics-kit tolerance --verify-seed <study dir>`.")
    return lines


def compact(summary, limit=5):
    """The bounded stdout document of a tolerance summary."""
    problems = [{"sample_id": r["sample_id"], "outcome": r["outcome"], "error_code": r.get("error_code"),
                 "model_scope_issues": r.get("model_scope_issues"),
                 "offsets": {p["name"]: r.get(f"param:{p['name']}") for p in summary["parameters"]}}
                for r in summary["rows"] if r["outcome"] in ("ERROR", "OUT_OF_MODEL", "UNKNOWN")]
    shown = wc.bounded(problems, limit)
    out = {"status": summary["status"], "sampling": summary["sampling"],
           "samples_with_warnings": wc.warning_summary(summary["rows"]),
           "parameters": [{"name": p["name"], "unit": p["unit"], "nominal": p["nominal"],
                           "distribution": p["description"]} for p in summary["parameters"]],
           "nominal": {k: summary["nominal"][k] for k in ("outcome", "targets")},
           "counts": summary["counts"], "target_distributions": summary["target_distributions"],
           "zero_offset_check": summary["zero_offset_check"],
           "unsuccessful_samples": shown["shown"], "unsuccessful_omitted": shown["omitted"],
           "identity": {"engine_version": summary["identity"]["engine"]["engine_version"],
                        "engine_build_id": summary["identity"]["engine"]["engine_build_id"],
                        "catalog_version": summary["identity"]["catalog_version"]},
           "seconds": summary["seconds"],
           "execution": opts.execution_brief((summary.get("paths") or {}).get("study_dir")),
           "paths": summary["paths"]}
    if summary.get("compensation"):
        out["compensation"] = comp_mod.brief(summary["compensation"])
    return out


def main(argv=None):
    def workflow():
        parser = wc.ArgumentParser(prog=PROG, description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
        parser.add_argument("spec", type=Path, nargs="?", help="Tolerance spec JSON")
        parser.add_argument("--out", type=Path, help="Study directory to create")
        parser.add_argument("--base", type=Path, help="Base Project JSON (overrides base_project / design)")
        parser.add_argument("--seed", type=int, help="Random seed (overrides the spec)")
        parser.add_argument("--samples", type=int, help="Number of samples (overrides the spec)")
        parser.add_argument("--zero-tolerance", action="store_true", help="Sample every parameter at offset 0")
        parser.add_argument("--draw-only", action="store_true", help="Write the sample set (study.json, samples.csv, sampling.json) and stop; "
                                 "--plan-only also writes the requests")
        parser.add_argument("--replay-samples", type=Path, metavar="STUDY_DIR",
                            help="Reuse the frozen physical errors of a compatible tolerance study without drawing")
        parser.add_argument("--verify-seed", type=Path, metavar="STUDY_DIR",
                            help="Redraw a study's samples from its spec and seed and compare with samples.csv")
        parser.add_argument("--overwrite", action="store_true", help="Replace the files this command writes in --out")
        parser.add_argument("--no-plots", action="store_true", help="Do not write plots")
        parser.add_argument("--no-report", action="store_true", help="Do not write report/")
        parser.add_argument("--no-compensation", action="store_true",
                            help="Ignore the spec's compensation object (as-built samples only)")
        opts.add_execution_options(parser)
        args = parser.parse_args(argv)
        if args.verify_seed is not None:
            if args.replay_samples is not None:
                raise wc.WorkflowError("BAD_ARGUMENT", "choose --verify-seed or --replay-samples")
            return verify_samples(args.verify_seed)
        if args.spec is None or args.out is None:
            raise wc.WorkflowError("BAD_ARGUMENT", "give SPEC.json and --out STUDY_DIR, or --verify-seed STUDY_DIR")
        spec = wc.read_json(args.spec)
        base = wc.read_json(args.base) if args.base else None
        summary = run_tolerance(spec, args.out, base=base, base_path=args.base, spec_dir=args.spec.parent,
                                overwrite=args.overwrite, seed=args.seed, samples=args.samples,
                                zero_tolerance=args.zero_tolerance, draw_only=args.draw_only,
                                plots=not args.no_plots, report=not args.no_report,
                                compensation=not args.no_compensation, replay_samples=args.replay_samples,
                                **opts.execution_arguments(args))
        if summary["status"] in ("DRAWN", *opts.EXIT_CODES):
            return summary
        from .study import node as study_node

        return study_node.record_planned(args.out, compact(summary))  # a finished study is one design-tree node

    return wc.emit(lambda: wc.refuse_denied_output(workflow), EXIT_CODES)


if __name__ == "__main__":
    raise SystemExit(main())
