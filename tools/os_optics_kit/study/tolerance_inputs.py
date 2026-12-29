"""Validate tolerance inputs and reproduce physical draws without the presentation layer.

A seeded independent draw uses one PCG64 uniform per sample and parameter, in that order.
Group draws use the per-group streams declared in tolerance_groups.
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

from .. import tolerance_groups as groups, workflow_common as wc
from . import parameters as params

KIND = "opensci-example.tolerance-study"
GENERATOR = "numpy.random.Generator(numpy.random.PCG64(seed))"
GROUP_GENERATOR = "numpy.random.Generator(numpy.random.PCG64(sha256([version, cohort, seed, group id])))"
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
        return params.quantity(raw[key], unit, f"parameter {name} distribution.{key}")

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
        low = params.quantity(bounds[0], unit, f"parameter {name} distribution.bounds[0]")
        high = params.quantity(bounds[1], unit, f"parameter {name} distribution.bounds[1]")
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


#: Stages a yield goal may name: the as-built outcome of every sample, or with compensation the compensated outcome of
#: a solved sample and the as-built outcome of any other (``compensated_or_as_built``).
YIELD_STAGES = ("as_built", "compensated")


def yield_goal(spec, *, compensated=None):
    """The spec's optional ``yield_goal`` (``{"pass_fraction": x, "stage": "as_built" | "compensated"}``, ``0 < x <= 1``,
    stage default ``as_built``) normalized, or None. It is a statement the study records in its summary (``yield_goal``)
    so that a delivery can tell when it changed; the study never judges a sample, its counts or its exit code by it.
    ``compensated``: whether the study solves compensators (a ``compensated`` goal needs them); None skips that check."""
    goal = spec.get("yield_goal")
    if goal is None:
        return None
    if not isinstance(goal, dict) or set(goal) - {"pass_fraction", "stage", "note"} or "pass_fraction" not in goal:
        raise wc.WorkflowError("SPEC_INVALID", 'yield_goal is {"pass_fraction": x, "stage": "as_built" | '
                               '"compensated", "note": text}, pass_fraction required')
    fraction = goal["pass_fraction"]
    if isinstance(fraction, bool) or not isinstance(fraction, (int, float)) or not 0 < fraction <= 1:
        raise wc.WorkflowError("SPEC_INVALID", "yield_goal.pass_fraction must be a number above 0 and at most 1",
                               value=fraction)
    stage = goal.get("stage", "as_built")
    if stage not in YIELD_STAGES:
        raise wc.WorkflowError("SPEC_INVALID", f"yield_goal.stage must be one of {', '.join(YIELD_STAGES)}", value=stage)
    if stage == "compensated" and compensated is False:
        raise wc.WorkflowError("SPEC_INVALID", "a compensated yield_goal needs compensation in the spec (and no "
                               "--no-compensation)")
    note = goal.get("note")
    if note is not None and (not isinstance(note, str) or len(note) > 200):
        raise wc.WorkflowError("SPEC_INVALID", "yield_goal.note is a text of at most 200 characters")
    return {"pass_fraction": float(fraction), "stage": stage, **({"note": note} if note else {})}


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
        common = params.common_parameter(parameter, index, build=build, base=None if nominals else base)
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
    if "dfx_assumptions" in spec:
        mapping = spec["dfx_assumptions"]
        if ("physical_groups" in spec or not isinstance(mapping, dict)
                or mapping.get("parameters_sha256") != wc.canonical_digest(parameters)
                or not isinstance(mapping.get("rows"), dict) or not mapping["rows"]
                or not mapping["rows"].keys() <= names
                or any(not isinstance(row, dict) or not {"limit_id", "basis", "assumption"} <= row.keys()
                       for row in mapping["rows"].values())):
            raise wc.WorkflowError("SPEC_INVALID", "regenerate the DFX assumptions for the current parameters")
        from ..dfx.tolerance import validate_row

        for parameter in parameters:
            if parameter["name"] in mapping["rows"]:
                validate_row(mapping["rows"][parameter["name"]], parameter)
        physical["dfx_assumptions"] = mapping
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
    yield_goal(spec)  # refused before any run; recorded from the spec in the summary, never part of the samples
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
    assumptions = [groups.ASSUMPTION, *ASSUMPTIONS[1:]] if "physical_groups" in normalized else list(ASSUMPTIONS)
    if "dfx_assumptions" in normalized:
        assumptions.append("DFX distributions are caller assumptions. Actual process yield remains unknown")
        if normalized["zero_tolerance"]:
            assumptions.append("zero tolerance overrides the mapped offsets")
        for name, row in normalized["dfx_assumptions"]["rows"].items():
            assumptions.append(f"{name} uses {row['limit_id']} ({row['basis']}) under {wc.canonical_json(row['assumption'])}")
    return assumptions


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
            **({"dfx_assumptions": normalized["dfx_assumptions"]} if "dfx_assumptions" in normalized else {}),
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
    groups.validate_mappings(basis["groups"], normalized["parameters"], code="SAMPLES_INVALID")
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


def _sample_documents(document, parameters, drawn, build, *, fixed=False):
    """Yield each as-built Project. A refused one is never run."""
    for sample_id, offsets in drawn:
        try:
            project = params.offset_document(document, parameters, offsets, build=build)
        except wc.WorkflowError:
            continue
        if fixed:
            groups.check_assessment(document, project, sample_id)
        yield sample_id, project
