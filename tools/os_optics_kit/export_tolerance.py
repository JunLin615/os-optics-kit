"""``export tolerance-report``: a tolerance budget, the Monte Carlo yield and the compensators of a saved study.

Reads saved study outputs only; the Engine is never imported:

* ``--tolerance DIR``: an aggregated ``os-optics-kit tolerance`` study (``study.json``, ``summary.json``; the nominal
  sample ``samples/s0000/sample.json`` gives the targets' bounds, ``samples/s0000/project.json`` the default Project);
* ``--sensitivity DIR`` (optional): an aggregated ``os-optics-kit sensitivity`` study of the same base Project;
* ``--pieces`` (optional): write verified physical samples, their perturbations and observations as CSV files;
* ``PROJECT`` (optional): the study's base Project (its canonical digest must equal the one ``study.json`` records),
  read for the parameters' bindings and the list of what the study did not perturb.

Writes ``OUT/tolerance-report.json``, ``OUT/tolerance-report.md`` and ``OUT/loss-log.json`` (the loss log of
``export zmx``, ``export: "tolerance-report"``). ``DEFINITIONS`` states every quantity; a quantity that cannot be
stated is null with its reason, and the loss log names it. Exit 0 ``EXPORTED`` (no REFUSED entry), 1 ``REFUSED`` (a
REFUSED entry: the three files are still written, with the refused quantities null), 4 invalid input (nothing
written).
"""

from __future__ import annotations

import math
from pathlib import Path

from . import _version, tolerance_binds as tb, workflow_common as wc

TOLERANCE_KIND = "opensci-example.tolerance-study-summary"
SENSITIVITY_KIND = "opensci-example.sensitivity-summary"
REPORT_SCHEMA = "os-optics-kit.tolerance-report"
REPORT_VERSION = 1
REPORT_JSON = "tolerance-report.json"
REPORT_MD = "tolerance-report.md"
LOSS_LOG_NAME = "loss-log.json"
PRODUCED = (REPORT_JSON, REPORT_MD, LOSS_LOG_NAME)
EXIT_CODES = {"EXPORTED": 0, "REFUSED": 1}
STATUSES = ("EXACT", "DEGRADED", "REFUSED")
#: z of the two-sided 95 % normal quantile (Phi^-1(0.975)), used by the Wilson score interval.
Z95 = 1.959963984540054
NOMINAL_SAMPLE = "s0000"
#: Sensitivity flags that make a first-order contribution approximate (sensitivity_analysis).
FLAGGED = ("NEAR_EXTREMUM", "STEP_DEPENDENT", "ONE_SIDED")
#: A parameter whose contribution is below this fraction of the margin has no inverse tolerance: it would extrapolate
#: round-off over many orders of magnitude.
NEGLIGIBLE = 1e-9
#: Element fields listed as not simulated when no parameter perturbs them.
ELEMENT_FIELDS = ("decentre_x", "decentre_y", "tilt_x", "tilt_y", "axial")
NOT_IN_STUDY, ENGINE_CANNOT_SIMULATE = "NOT_IN_STUDY", "ENGINE_CANNOT_SIMULATE"

DEFINITIONS = {
    "tolerance": "max(|low|, |high|) of the offset bounds of the parameter's distribution, in its unit: the largest "
                 "offset from nominal a sample can take (a for uniform(-a, a), k sigma for a normal truncated at "
                 "+-k sigma)",
    "sensitivity": "the sensitivity study's primary derivative of the target with respect to the parameter at "
                   "nominal, in the target unit per the sensitivity parameter's unit; never estimated here, and not "
                   "used when it differences non-exact target values (a study run with value_use reported)",
    "second_difference": "the sensitivity study's second difference of the target, for a parameter flagged "
                         "NEAR_EXTREMUM (a decentre or tilt of a centred lens, for example); null for any other",
    "contribution": "|sensitivity x tolerance| (tolerance converted to the sensitivity parameter's unit): the "
                    "first-order change of the target with the parameter at its tolerance, in the target unit; with a "
                    "second_difference, |second_difference| x tolerance^2 / 2 is added",
    "rss_total": "sqrt(sum of contribution^2) over the parameters that have a contribution",
    "rss_share": "contribution^2 / sum of contribution^2: the parameter's fraction of the squared RSS total",
    "margin": "the distance from the target's nominal value to its nearest bound (bounds of the nominal sample), "
              "in the target unit; only an EXACT nominal value (the kit's exact value contract on the nominal sample "
              "record) gives a margin: a BOUNDED, QUANTITY_UNKNOWN, OUTSIDE_MODEL, UNDECIDED or NO_VALUE one gives "
              "none, and nominal_value_kind says which (UNVERIFIED: the record is missing and summary.json's copy, which "
              "lacks the applicability codes, cannot show the value is exact)",
    "margin_used": "rss_total / margin; null without a margin",
    "inverse_tolerance": "the tolerance, in the parameter's unit, at which the parameter alone uses the fraction share "
                         "of the squared margin: its contribution is then sqrt(share) x margin, so without a "
                         "second_difference it is sqrt(share) x margin / |sensitivity|; share is 1/N for the N "
                         "parameters with a contribution, or --share; null without a margin and for a contribution below "
                         "1e-9 of the margin",
    "yield": "PASS samples / samples, from the tolerance study's counts (a sample passes when every selected target "
             "passes); compensated: the compensated outcome of a solved sample, the as-built outcome of any other",
    "wilson_95": "Wilson score interval of passes/n: (p + z^2/(2n) +- z sqrt(p(1 - p)/n + z^2/(4n^2))) / "
                 "(1 + z^2/n), p = passes/n, z = 1.959963984540054, clipped to [0, 1]",
}


# --------------------------------------------------------------------------------------------- numbers

def wilson(passes, n, z=Z95):
    """``{"low", "high"}`` of the Wilson score interval (``DEFINITIONS``), or None for n = 0; ``passes`` and ``n``
    must be counts with ``0 <= passes <= n`` (ValueError otherwise)."""
    if not (_count(passes) and _count(n) and passes <= n):
        raise ValueError(f"wilson: passes and n must be integer counts with 0 <= passes <= n, got passes={passes!r}, "
                         f"n={n!r}")
    if not n:
        return None
    p = passes / n
    z2 = z * z
    denominator = 1.0 + z2 / n
    centre = (p + z2 / (2.0 * n)) / denominator
    half = z * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n)) / denominator
    # No pass and no failure end the interval exactly at 0 and 1, where the difference leaves round-off.
    return {"low": max(0.0, centre - half) if passes else 0.0, "high": min(1.0, centre + half) if passes < n else 1.0}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _count(value):
    """Whether ``value`` is a sample count: a non-negative int, not a bool."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _unitless(unit):
    return unit is None or unit in wc.UNITLESS


def _factor(from_unit, to_unit):
    """The factor that converts a value in ``from_unit`` to ``to_unit``, or None when they are incompatible."""
    if from_unit == to_unit or (_unitless(from_unit) and _unitless(to_unit)):
        return 1.0
    if _unitless(from_unit) or _unitless(to_unit):
        return None
    try:
        return float(wc.convert(1.0, from_unit, to_unit, path="unit"))
    except wc.WorkflowError:
        return None


# --------------------------------------------------------------------------------------------- inputs

def _read_json(path, code, what):
    import json

    path = Path(path)
    if not path.is_file():
        raise wc.WorkflowError(code, f"{what}: {path.as_posix()} does not exist", path=path.as_posix())
    data = path.read_bytes()
    try:
        return json.loads(data.decode("utf-8-sig")), data
    except (UnicodeDecodeError, ValueError) as exc:
        raise wc.WorkflowError(code, f"{what}: {path.as_posix()} is not a JSON document: {exc}",
                               path=path.as_posix()) from exc


def _require(condition, message, path):
    if not condition:
        raise wc.WorkflowError("STUDY_INVALID", f"{Path(path).as_posix()}: {message}", study_dir=Path(path).as_posix())


def _study(path, kind, option):
    """The study at ``path``: ``{dir, study, summary, summary_sha256}``; refused unless aggregated and of ``kind``."""
    from .study import progress

    path = Path(path)
    if not path.is_dir():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"{option}: {path.as_posix()} is not a directory",
                               path=path.as_posix())
    progress.require_results(path)
    study, _ = _read_json(path / "study.json", "STUDY_INVALID", f"{option} study record")
    summary, data = _read_json(path / "summary.json", "STUDY_INVALID", f"{option} summary")
    _require(isinstance(study, dict) and isinstance(summary, dict), "study.json and summary.json must be objects",
             path)
    _require(summary.get("kind") == kind, f"summary.json is {summary.get('kind')!r}, not {kind!r} ({option} takes an "
             f"os-optics-kit {'tolerance' if kind == TOLERANCE_KIND else 'sensitivity'} study)", path)
    parameters = summary.get("parameters")
    _require(isinstance(parameters, list) and parameters and all(
        isinstance(p, dict) and isinstance(p.get("name"), str) for p in parameters), "summary.json has no parameters",
        path)
    targets = summary.get("selected_targets")
    _require(isinstance(targets, list) and all(isinstance(t, str) for t in targets),
             "summary.json has no selected_targets list", path)
    normalized = (study.get("normalized") or {}) if isinstance(study.get("normalized"), dict) else {}
    ops = {p.get("name"): p for p in normalized.get("parameters") or [] if isinstance(p, dict)}
    spec = {p.get("name"): p for p in (study.get("spec") or {}).get("parameters") or [] if isinstance(p, dict)}
    templates = {name: {**spec.get(name, {}), **ops.get(name, {})} for name in [*spec, *ops]}
    return {"dir": path, "study": study, "summary": summary, "summary_sha256": wc.sha256_bytes(data),
            "templates": templates}


def _tolerance_parameters(tolerance):
    out = []
    for p in tolerance["summary"]["parameters"]:
        bounds = (p.get("distribution") or {}).get("bounds") if isinstance(p.get("distribution"), dict) else None
        _require(isinstance(bounds, list) and len(bounds) == 2 and all(_number(b) for b in bounds)
                 and bounds[0] <= bounds[1], f"parameter {p['name']!r} has no distribution bounds [low, high]",
                 tolerance["dir"])
        _require(_number(p.get("nominal")), f"parameter {p['name']!r} has no nominal", tolerance["dir"])
        _require(p.get("unit") is None or isinstance(p.get("unit"), str), f"parameter {p['name']!r}: unit",
                 tolerance["dir"])
        out.append(p)
    return out


def _fraction(block, where, path):
    """Validate a ``{numerator, denominator}`` pair the yield reads: counts with numerator <= denominator."""
    _require(isinstance(block, dict), f"summary.json {where} is not an object", path)
    numerator, denominator = block.get("numerator"), block.get("denominator")
    _require(_count(numerator) and _count(denominator) and numerator <= denominator,
             f"summary.json {where} must have integer counts 0 <= numerator <= denominator, got numerator "
             f"{numerator!r}, denominator {denominator!r}", path)


def _counts(tolerance):
    """The tolerance study's ``counts``, validated: every count the yield and its Wilson interval read is a
    non-negative int (not a bool), and every numerator lies in [0, denominator]; STUDY_INVALID otherwise."""
    summary, path = tolerance["summary"], tolerance["dir"]
    counts = summary.get("counts")
    _require(isinstance(counts, dict) and isinstance(counts.get("by_outcome"), dict),
             "summary.json counts are malformed", path)
    for key in ("pass_fraction", "pass_fraction_among_evaluable"):
        _fraction(counts.get(key), f"counts.{key}", path)
    _require(all(_count(v) for v in counts["by_outcome"].values()),
             "summary.json counts.by_outcome must map outcomes to integer counts >= 0", path)
    compensation = summary.get("compensation")
    _require(compensation is None or isinstance(compensation, dict), "summary.json compensation must be an object",
             path)
    if isinstance(compensation, dict):
        block = compensation.get("compensated_or_as_built")
        _require(block is None or isinstance(block, dict) and (block.get("by_outcome") is None
                                                              or isinstance(block.get("by_outcome"), dict)),
                 "summary.json compensation.compensated_or_as_built must be an object with a by_outcome object", path)
        states = compensation.get("states")
        _require(states is None or isinstance(states, dict) and all(_count(v) for v in states.values()),
                 "summary.json compensation.states must map states to integer counts >= 0", path)
        _require(compensation.get("compensators") is None or isinstance(compensation.get("compensators"), list),
                 "summary.json compensation.compensators must be a list", path)
        if compensation.get("mode") == "locked_focus":
            acceptance = compensation.get("joint_acceptance")
            requested = compensation.get("requested")
            _require(isinstance(acceptance, dict) and isinstance(acceptance.get("optical"), dict)
                     and _count(requested) and requested == counts["pass_fraction"]["denominator"],
                     "invalid locked-focus sample count", path)
            for key in ("optical", "mechanical", "policy", "joint"):
                values = acceptance.get(key)
                if values is not None:
                    _require(isinstance(values, dict)
                             and all(_count(values.get(k)) for k in ("PASS", "FAIL", "UNKNOWN"))
                             and sum(values[k] for k in ("PASS", "FAIL", "UNKNOWN")) == requested,
                             f"invalid locked-focus {key} counts", path)
            return counts
        passes = ((compensation.get("compensated_or_as_built") or {}).get("by_outcome") or {}).get("PASS")
        requested = compensation.get("requested")
        if passes is not None or requested is not None:
            _fraction({"numerator": passes, "denominator": requested},
                      "compensation (compensated_or_as_built.by_outcome.PASS of requested)", path)
    return counts


def _project(argument, tolerance):
    """``(document, input record)``: PROJECT (in the configuration the study names), else the study's nominal sample
    Project, else ``(None, None)``."""
    from . import export_tool

    if argument is not None:
        path, source = export_tool.project_file(argument), "argument"
    else:
        path, source = tolerance["dir"].absolute() / "samples" / NOMINAL_SAMPLE / "project.json", "study nominal sample"
        if not path.is_file():
            return None, None
    document, data = export_tool._project(path)
    base = tolerance["study"].get("base_project") or {}
    document = wc.in_configuration(document, base.get("configuration"))
    expected = base.get("document_sha256")
    digest = wc.canonical_digest(document)
    if expected is not None and digest != expected:
        raise wc.WorkflowError("PROJECT_MISMATCH", f"{path.as_posix()} is not the tolerance study's base Project "
                               "(its canonical digest differs from base_project.document_sha256 in study.json)",
                               project=path.as_posix(), digest=digest, expected=expected)
    return document, {"path": path.as_posix(), "source": source, "sha256": wc.sha256_bytes(data),
                      "document_sha256": digest, "checked_against_study": expected is not None}


def report_for(document, configuration, tolerance_dir, sensitivity_dir=None):
    """``(report, entries)`` of saved studies for a Project already in memory (``export manufacturing``): ``document``
    in its ``configuration`` must be the tolerance study's base Project (``PROJECT_MISMATCH``)."""
    from .study.tolerance_results import check_grouped_summary

    tolerance = _study(Path(tolerance_dir), TOLERANCE_KIND, "--tolerance")
    sensitivity = None if sensitivity_dir is None else _study(Path(sensitivity_dir), SENSITIVITY_KIND, "--sensitivity")
    expected = (tolerance["study"].get("base_project") or {}).get("document_sha256")
    candidates = [document]
    if configuration is not None:
        candidates.append(wc.configured(document, configuration))
    base = next((d for d in candidates if expected in (None, wc.canonical_digest(d))), None)
    if base is None:
        raise wc.WorkflowError("PROJECT_MISMATCH", "the Project is not the tolerance study's base Project (its "
                               "canonical digest differs from base_project.document_sha256 in study.json)",
                               study_dir=Path(tolerance_dir).as_posix(), expected=expected)
    check_grouped_summary(tolerance["study"], tolerance["summary"])
    return build_report(tolerance, sensitivity, base, None, None)


def _nominal_rows(tolerance):
    """``{target id: target row}`` of the nominal sample record (the original record of the nominal run), or None
    when it is missing."""
    path = tolerance["dir"] / "samples" / NOMINAL_SAMPLE / "sample.json"
    if not path.is_file():
        return None
    record, _ = _read_json(path, "STUDY_INVALID", "nominal sample record")
    _require(isinstance(record, dict) and isinstance(record.get("targets") or [], list),
             f"samples/{NOMINAL_SAMPLE}/sample.json is not a sample record with a targets list", tolerance["dir"])
    return {t["id"]: t for t in record.get("targets") or [] if isinstance(t, dict) and isinstance(t.get("id"), str)}


def _nominal_value(sample_row, summary_row, record_missing):
    """``{value, kind, codes, source, reason}``: the target's nominal value and its kind under the kit's ``exact``
    value contract (``workflow_common.target_value_use``).

    The nominal sample record is the original; summary.json's nominal row is a copy without the applicability codes,
    read only when the record is missing (and then no margin is stated: the bounds are in the record). When both
    exist, a non-EXACT kind in either wins, and EXACT values that differ give no margin."""
    if record_missing or sample_row is None:
        use = wc.target_value_use(summary_row) if summary_row is not None else None
        reason = ("the study's nominal sample record (samples/s0000/sample.json) is missing" if record_missing else
                  "the nominal sample record has no row for this target")
        # The summary row is a copy without the applicability codes: it can show a value is not exact, never that
        # it is exact, so an EXACT reading of it is reported as unverified.
        kind = use["kind"] if use else "NO_VALUE"
        return {"value": summary_row.get("value") if summary_row is not None else None,
                "kind": "UNVERIFIED" if kind == "EXACT" else kind, "codes": use["codes"] if use else [],
                "source": "summary.json nominal row" if summary_row is not None else None, "reason": reason}
    use = wc.target_value_use(sample_row)
    out = {"value": sample_row.get("value"), "kind": use["kind"], "codes": use["codes"],
           "source": "nominal sample record", "reason": None}
    if summary_row is None:
        return out
    other = wc.target_value_use(summary_row)
    if out["kind"] == "EXACT" and other["kind"] != "EXACT":
        out.update(kind=other["kind"], codes=sorted({*out["codes"], *other["codes"]}),
                   source="summary.json nominal row (the nominal sample record gives EXACT)")
    elif out["kind"] == "EXACT" and summary_row.get("value") != sample_row.get("value"):
        out["reason"] = (f"the nominal sample record (value {sample_row.get('value')!r}) and summary.json (value "
                         f"{summary_row.get('value')!r}) disagree on the nominal value")
    return out


# --------------------------------------------------------------------------------------------- report parts

class _Log:
    """The kit's loss-log entries, in the order they are found."""

    def __init__(self):
        self.entries = []

    def add(self, code, status, where, field, detail):
        self.entries.append({"source": "kit", "code": code, "status": status, "where": where, "field": field,
                             "detail": detail})


def _bind(parameter, stated_from, project, log, role):
    """The binding row of a parameter or compensator, with its PARAM_BOUND / PARAM_UNBOUND entry."""
    name = parameter["name"]
    template = dict(stated_from.get(name) or {})
    template.setdefault("name", name)
    if "binds" not in template and parameter.get("binds") is not None:
        template["binds"] = parameter["binds"]
    result = tb.binding(template, project, members=True)
    where = f"{role}:{name}"
    if result["binds"] is None:
        log.add("PARAM_UNBOUND", "DEGRADED", where, "binds", f"{role} {name!r} is bound to no element, surface and "
                f"field: {result['reason']}")
    else:
        b = result["binds"]
        how = "stated in the spec" if result["source"] == "spec" else f"inferred from {result['rule']}"
        log.add("PARAM_BOUND", "EXACT", where, "binds", f"{role} {name!r} perturbs {b['element']} "
                f"{b['surface'] or '(element)'} {b['field']} ({how})")
    return result


def _sensitivity_parameter(name, tolerance_row, sensitivity, project, log):
    """``(factor, refused reason)`` of one tolerance parameter against the sensitivity study's parameter of the same
    name; factor converts the tolerance unit to the sensitivity parameter's unit."""
    where = f"parameter:{name}"
    sens = next((p for p in sensitivity["summary"]["parameters"] if p["name"] == name), None)
    if sens is None:
        reason = "the sensitivity study has no parameter of this name"
        log.add("SENSITIVITY_UNAVAILABLE", "DEGRADED", where, "sensitivity", f"{reason}: no contribution")
        return None, reason
    template = dict(sensitivity["templates"].get(name) or {}, name=name)
    if "binds" not in template and sens.get("binds") is not None:
        template["binds"] = sens["binds"]
    other = tb.binding(template, project, members=True)
    same_ops = wc.canonical_json(template.get("ops")) == wc.canonical_json(
        tolerance_row["ops"]) and template.get("ops") is not None
    same_binding = other["binds"] is not None and other["binds"] == tolerance_row["binds"]
    if not (same_ops or same_binding):
        reason = "the sensitivity study's parameter of this name perturbs something else (other ops and binding)"
        log.add("SENSITIVITY_PARAMETER_DIFFERS", "REFUSED", where, "sensitivity", f"{reason}: no contribution")
        return None, reason
    factor = _factor(tolerance_row["unit"], sens.get("unit"))
    if factor is None:
        reason = (f"the tolerance unit {tolerance_row['unit']!r} does not convert to the sensitivity parameter's unit "
                  f"{sens.get('unit')!r}")
        log.add("SENSITIVITY_UNIT_MISMATCH", "REFUSED", where, "sensitivity", f"{reason}: no contribution")
        return None, reason
    nominal = sens.get("nominal")
    if _number(nominal) and not math.isclose(tolerance_row["nominal"] * factor, nominal, rel_tol=1e-9, abs_tol=1e-12):
        log.add("SENSITIVITY_NOMINAL_DIFFERS", "DEGRADED", where, "nominal",
                f"the sensitivity study differentiates at nominal {nominal!r} {sens.get('unit') or ''}, the tolerance "
                f"study samples about {tolerance_row['nominal']!r} {tolerance_row['unit'] or ''}: the derivative is "
                "taken elsewhere")
    return factor, None


#: The target values a finite-difference method reads (sensitivity_analysis.finite_difference).
METHOD_SIDES = {"central": ("nominal", "minus", "plus"), "forward": ("nominal", "plus"),
                "backward": ("nominal", "minus")}


def _derivative_not_exact(pair, value_use):
    """None when the pair's primary derivative reads EXACT target values only, else the reason: a sensitivity study
    under ``value_use: reported`` may difference BOUNDED or other non-exact values (its estimates' ``value_kinds``)."""
    if value_use == "exact":
        return None
    primary = next((e for e in pair.get("estimates") or [] if isinstance(e, dict)
                    and e.get("step") == pair.get("primary_step") and e.get("method") == pair.get("method")), None)
    kinds = (primary or {}).get("value_kinds")
    sides = METHOD_SIDES.get(pair.get("method"))
    if not isinstance(kinds, dict) or sides is None:
        return (f"the sensitivity study used value_use {value_use!r} and does not record the value kinds of this "
                "derivative: it is not known to read exact values only")
    other = [f"{side} {kinds.get(side)}" for side in sides if kinds.get(side) != "EXACT"]
    if not other:
        return None
    return (f"the sensitivity study used value_use {value_use!r} and this derivative reads non-exact target values "
            f"({', '.join(other)})")


def _contribution(sensitivity, second, offset):
    """The change of the target at ``offset`` (``DEFINITIONS``)."""
    return abs(sensitivity * offset) + 0.5 * abs(second or 0.0) * offset * offset


def _offset_for(change, sensitivity, second):
    """The offset whose ``_contribution`` is ``change``; at least one of the two derivatives is not zero."""
    slope = abs(sensitivity)
    return 2.0 * change / (slope + math.sqrt(slope * slope + 2.0 * abs(second or 0.0) * change))


#: Beside the budgets of a study with compensation.
UNCOMPENSATED = ("The budget is uncompensated: its RSS total and inverse tolerances leave out the study's compensators. "
                 "Compare it with the as-built yield, not with the compensated one.")


def _budgets(parameters, tolerance, sensitivity, project, share, log):
    """One budget per selected target of the tolerance study (``DEFINITIONS``)."""
    summary = tolerance["summary"]
    summary_rows = {t.get("id"): t for t in (summary.get("nominal") or {}).get("targets") or [] if isinstance(t, dict)}
    units = {t: ((summary.get("target_distributions") or {}).get(t) or {}).get("unit", (summary_rows.get(t) or {})
                                                                                .get("unit"))
             for t in summary["selected_targets"]}
    sample_rows = _nominal_rows(tolerance)
    study_reason = None
    if sensitivity is None:
        study_reason = "no sensitivity study was given (--sensitivity): sensitivities are not estimated here"
        log.add("SENSITIVITY_UNAVAILABLE", "DEGRADED", "sensitivity", None, study_reason)
    else:
        ours = (tolerance["study"].get("base_project") or {}).get("project_hash")
        theirs = (sensitivity["study"].get("base_project") or {}).get("project_hash")
        if ours is None or theirs is None or ours != theirs:
            study_reason = (f"the sensitivity study's base Project (hash {theirs}) is not the tolerance study's "
                            f"(hash {ours})")
            log.add("SENSITIVITY_STUDY_MISMATCH", "REFUSED", "sensitivity", "base_project", study_reason)
    factors, refusals = {}, {}
    if study_reason is None:
        for row in parameters:
            factors[row["name"]], refusals[row["name"]] = _sensitivity_parameter(row["name"], row, sensitivity, project,
                                                                                 log)
    pairs = {} if sensitivity is None else {
        (p.get("parameter"), p.get("target")): p for p in sensitivity["summary"].get("sensitivities") or []
        if isinstance(p, dict)}
    value_use = None if sensitivity is None else sensitivity["summary"].get("value_use", "exact")
    budgets = []
    for target in summary["selected_targets"]:
        target_reason = study_reason
        if target_reason is None and target not in sensitivity["summary"]["selected_targets"]:
            target_reason = "the sensitivity study does not differentiate this target"
            log.add("SENSITIVITY_UNAVAILABLE", "DEGRADED", f"target:{target}", "sensitivity", target_reason)
        rows = []
        for row in parameters:
            name = row["name"]
            entry = {"parameter": name, "tolerance": row["tolerance"], "tolerance_unit": row["unit"],
                     "sensitivity": None, "sensitivity_unit": None, "second_difference": None,
                     "second_difference_unit": None, "flags": [], "contribution": None, "rss_share": None,
                     "inverse_tolerance": None, "inverse_tolerance_reason": None,
                     "reason": target_reason or refusals.get(name)}
            pair = pairs.get((name, target)) if entry["reason"] is None else None
            if entry["reason"] is None and (pair is None or not _number(pair.get("derivative"))):
                flags = ", ".join((pair or {}).get("flags") or []) or "no estimate"
                entry["reason"] = f"the sensitivity study has no derivative for this pair ({flags})"
                log.add("SENSITIVITY_UNAVAILABLE", "DEGRADED", f"parameter:{name}", f"target:{target}",
                        entry["reason"])
            if entry["reason"] is None:
                entry["reason"] = _derivative_not_exact(pair, value_use)
                if entry["reason"] is not None:
                    log.add("SENSITIVITY_NOT_EXACT", "DEGRADED", f"parameter:{name}", f"target:{target}",
                            f"{entry['reason']}: no contribution")
            if entry["reason"] is None:
                factor = factors[name]
                flags = list(pair.get("flags") or [])
                second = pair.get("second_difference") if "NEAR_EXTREMUM" in flags else None
                if _number(second):
                    entry.update(second_difference=float(second),
                                 second_difference_unit=pair.get("second_difference_unit"))
                entry.update(sensitivity=float(pair["derivative"]), sensitivity_unit=pair.get("derivative_unit"),
                             flags=flags, contribution=_contribution(pair["derivative"], entry["second_difference"],
                                                                     row["tolerance"] * factor))
                entry["_factor"] = factor
                flagged = [f for f in flags if f in FLAGGED]
                if flagged:
                    log.add("SENSITIVITY_FLAGGED", "DEGRADED", f"parameter:{name}", f"target:{target}",
                            f"the derivative is flagged {', '.join(flagged)}: its "
                            + ("first-order" if entry["second_difference"] is None else "second-order")
                            + " contribution is approximate")
            rows.append(entry)
        sample_row = None if sample_rows is None else sample_rows.get(target)
        nominal = _nominal_value(sample_row, summary_rows.get(target), sample_rows is None)
        budgets.append(_finish_budget(target, units.get(target), rows, target_reason, nominal,
                                      None if sample_row is None else wc.target_bounds(sample_row), share, log))
    return budgets


def _margin(nominal, bounds):
    """``(margin, bounds, reason)`` of a target (``DEFINITIONS``): only an EXACT nominal value has a margin."""
    limits = None if bounds is None else {k: bounds.get(k) for k in ("minimum", "maximum")}
    if nominal["reason"] is not None:
        return None, limits, nominal["reason"]
    if nominal["kind"] != "EXACT":
        codes = f" ({', '.join(nominal['codes'])})" if nominal["codes"] else ""
        return None, limits, (f"the target's nominal value is {nominal['kind']}{codes}, not EXACT: only an exact "
                              "nominal value gives a margin")
    nominal = nominal["value"]
    gaps = []
    if _number(limits["minimum"]):
        gaps.append(nominal - limits["minimum"])
    if _number(limits["maximum"]):
        gaps.append(limits["maximum"] - nominal)
    if not gaps:
        return None, limits, "the target has no bounds"
    margin = min(gaps)
    if not margin > 0:
        return None, limits, "the nominal value is not inside the target's bounds"
    return margin, limits, None


def _finish_budget(target, unit, rows, reason, nominal, bounds, share, log):
    with_contribution = [r for r in rows if r["contribution"] is not None]
    squares = [r["contribution"] * r["contribution"] for r in with_contribution]
    total_squares = math.fsum(squares)
    rss = math.sqrt(total_squares) if with_contribution else None
    shares_reason = None
    if with_contribution and total_squares > 0:
        for r, square in zip(with_contribution, squares):
            r["rss_share"] = square / total_squares
    elif with_contribution:
        shares_reason = "every contribution is zero"
    margin, limits, margin_reason = _margin(nominal, bounds)
    used_share = share if share is not None else (1.0 / len(with_contribution) if with_contribution else None)
    not_exact = nominal["reason"] is None and nominal["kind"] != "EXACT"
    if margin is None and (with_contribution or not_exact or nominal["reason"] is not None):
        log.add("NOMINAL_NOT_EXACT" if not_exact else "MARGIN_UNAVAILABLE", "DEGRADED", f"target:{target}", "margin",
                f"no margin, margin use or inverse tolerance: {margin_reason}")
    for r in rows:
        factor = r.pop("_factor", None)
        if r["contribution"] is None:
            continue
        if margin is None:
            r["inverse_tolerance_reason"] = margin_reason
        elif not (r["sensitivity"] or r["second_difference"]) or "NO_CHANGE" in r["flags"]:
            r["inverse_tolerance_reason"] = ("zero sensitivity" if r["sensitivity"] == 0 else "NO_CHANGE: the "
                                             "target change is within round-off") + \
                ": no tolerance uses the margin to first order"
        elif r["tolerance"] and r["contribution"] < NEGLIGIBLE * margin:
            r["inverse_tolerance_reason"] = "at its tolerance the parameter uses less than 1e-9 of the margin"
        else:
            r["inverse_tolerance"] = _offset_for(math.sqrt(used_share) * margin, r["sensitivity"],
                                                 r["second_difference"]) / factor
    return {"target": target, "unit": unit, "available": bool(with_contribution),
            "reason": reason if reason is not None else (None if with_contribution else
                                                         "no parameter has a contribution"),
            "complete": bool(rows) and len(with_contribution) == len(rows), "rss_total": rss,
            "rss_share_reason": shares_reason,
            "margin": {"value": margin, "nominal": nominal["value"] if _number(nominal["value"]) else None,
                       "nominal_value_kind": nominal["kind"], "nominal_source": nominal["source"], "bounds": limits,
                       "reason": margin_reason},
            "margin_used": None if margin is None or rss is None else rss / margin,
            "inverse_share": used_share if with_contribution else None,
            "inverse_share_source": None if not with_contribution else ("--share" if share is not None
                                                                         else "equal split 1/N"),
            "rows": rows}


def _yields(tolerance, log):
    summary = tolerance["summary"]
    counts = _counts(tolerance)
    compensation = summary.get("compensation") if isinstance(summary.get("compensation"), dict) else None
    sampling = summary.get("sampling") or {}
    if sampling.get("zero_tolerance"):
        reason = "the study ran with --zero-tolerance: every sample is the nominal design, not a tolerance yield"
        log.add("ZERO_TOLERANCE_STUDY", "REFUSED", "yield", None, reason)
        return {"as_built": None, "as_built_among_evaluable": None, "compensated": None, "compensated_reason": reason,
                "reason": reason}

    def block(passes, n, definition):
        return {"passes": passes, "samples": n, "fraction": passes / n if n else None,
                "wilson_95": wilson(passes, n), "definition": definition}

    by = counts["by_outcome"]
    other = {k: v for k, v in by.items() if k not in ("PASS", "FAIL") and v}
    if other:
        log.add("YIELD_SAMPLES_NOT_EVALUABLE", "DEGRADED", "yield", None,
                "samples counted as not PASS without a PASS/FAIL assessment: "
                + ", ".join(f"{k} {v}" for k, v in sorted(other.items())))
    pf, pe = counts["pass_fraction"], counts["pass_fraction_among_evaluable"]
    out = {"as_built": block(pf["numerator"], pf["denominator"], "PASS / all requested samples"),
           "as_built_among_evaluable": block(pe["numerator"], pe["denominator"], "PASS / (PASS + FAIL)"),
           "compensated": None, "compensated_reason": None, "reason": None}
    if compensation is None:
        out["compensated_reason"] = "the study declared no compensation (or ran with --no-compensation)"
    elif compensation.get("mode") == "locked_focus":
        out["compensated_reason"] = "see the separate locked-focus decisions across conditions"
        out["locked_focus"] = {}
        n = compensation["requested"]
        for key in ("optical", "mechanical", "policy", "joint"):
            counts = compensation["joint_acceptance"].get(key)
            if counts is None:
                continue
            result = block(counts["PASS"], n, f"locked-focus {key} PASS / all requested samples")
            result.update(failures=counts["FAIL"], unknown=counts["UNKNOWN"])
            if counts["UNKNOWN"]:
                result["wilson_95"] = None
                log.add("YIELD_SAMPLES_NOT_EVALUABLE", "DEGRADED", "locked_focus", key,
                        f"{counts['UNKNOWN']} unresolved decisions, no Wilson interval")
            out["locked_focus"][key] = result
    else:
        fallback = (compensation.get("compensated_or_as_built") or {}).get("by_outcome") or {}
        requested = compensation.get("requested")
        if _count(fallback.get("PASS")) and _count(requested):  # validated by _counts when present
            out["compensated"] = block(fallback["PASS"], requested, "compensated outcome of a solved sample, as-built "
                                       "outcome of any other; PASS / all requested samples")
        else:
            out["compensated_reason"] = "the study's compensation block has no compensated PASS count of requested"
        not_evaluated = (compensation.get("states") or {}).get("NOT_EVALUATED") or 0
        failed = (compensation.get("states") or {}).get("FAILED") or 0
        if not_evaluated or failed:
            log.add("COMPENSATION_INCOMPLETE", "DEGRADED", "yield", "compensated",
                    f"{failed} samples FAILED and {not_evaluated} NOT_EVALUATED compensation: they count with their "
                    "as-built outcome")
    return out


def _compensators(tolerance, project, log):
    summary = tolerance["summary"]
    block = summary.get("compensation") if isinstance(summary.get("compensation"), dict) else None
    if block is None:
        return None
    plan = ((tolerance["study"].get("normalized") or {}).get("compensation") or {}).get("compensators") or []
    plan = {c.get("name"): c for c in plan if isinstance(c, dict)}
    solved = [r for r in summary.get("rows") or [] if isinstance(r, dict) and r.get("compensation:state") == "SOLVED"]
    out = []
    for comp in block.get("compensators") or []:
        name = comp.get("name")
        bound = _bind({"name": name}, plan, project, log, "compensator")
        if block.get("mode") == "locked_focus":
            conditions = tolerance["study"]["normalized"]["compensation"]["conditions"]
            values = [row[f"focus:{c['name']}:mm"] - c["nominal_focus_mm"] for row in summary["rows"]
                      for c in conditions if _number(row.get(f"focus:{c['name']}:mm"))]
        else:
            values = [r.get(f"compensator:{name}") for r in solved]
        values = [float(v) for v in values if _number(v)]
        out.append({"name": name, "unit": comp.get("unit"), "nominal": comp.get("nominal"),
                    "bounds": comp.get("bounds"), "solver_tolerance": comp.get("tolerance"),
                    "binds": bound["binds"], "binds_source": bound["source"], "unbound_reason": bound["reason"],
                    "offsets_solved": {"count": len(values), "min": min(values) if values else None,
                                       "max": max(values) if values else None,
                                       "max_abs": max(abs(v) for v in values) if values else None}})
    return {"objective": block.get("objective"), "objective_definition": block.get("objective_definition"),
            "requested": block.get("requested"), "states": block.get("states"),
            "failure_reasons": block.get("failure_reasons"), "compensators": out}


def _not_simulated(parameters, sensitivity, project, log):
    perturbed = {(r["binds"]["element"], r["binds"]["surface"], r["binds"]["field"]) for r in parameters
                 if r["binds"] is not None}
    rows = []

    def add(element, surface, field, reason, detail):
        if reason == NOT_IN_STUDY and (element, surface, field) in perturbed:
            return
        rows.append({"element": element, "surface": surface, "field": field, "reason": reason, "detail": detail})
        log.add("TOLERANCE_NOT_SIMULATED", "DEGRADED", element if surface is None else f"{element}/{surface}", field,
                f"{reason}: {detail}")

    names = {r["name"] for r in parameters}
    for p in (sensitivity or {}).get("summary", {}).get("parameters") or []:
        if p["name"] not in names:
            add(f"parameter:{p['name']}", None, None, NOT_IN_STUDY,
                "the sensitivity study perturbs this parameter; the tolerance study does not sample it")
    if project is None:
        add("project", None, None, NOT_IN_STUDY, "no Project (none given and the study has no nominal sample "
            "Project): the elements and fields the study did not perturb cannot be listed")
        return rows
    for component in project.get("components") or []:
        if not isinstance(component, dict) or component.get("optical_role") == "source":
            continue
        element = component.get("instance_id")
        model = tb.model_of(project, component) or {}
        surfaces = model.get("surfaces") if isinstance(model.get("surfaces"), list) else None
        ideal = "IDEAL_SURFACE_FIGURE" in (model.get("approximations") or [])
        figure = ("the model is IDEAL_SURFACE_FIGURE: form error and irregularity are not modelled" if ideal else
                  "the Engine traces the nominal surface: form error and irregularity are not modelled")
        if surfaces:
            for index in range(len(surfaces)):
                label = tb.surface_label(surfaces, index)
                add(element, label, "R", NOT_IN_STUDY, "no parameter perturbs this radius")
                if index > 0:
                    add(element, label, "vertex_z", NOT_IN_STUDY,
                        "no parameter perturbs this vertex position (the thickness or gap before it)")
                add(element, label, "form", ENGINE_CANNOT_SIMULATE, figure)
        for field in ELEMENT_FIELDS:
            add(element, None, field, NOT_IN_STUDY, f"no parameter perturbs the element's {field}")
        media = [m for m in (model.get("media") or []) if isinstance(m, str)]
        if surfaces and media:
            glasses = ", ".join(dict.fromkeys(media))
            add(element, None, "index_grade", NOT_IN_STUDY, f"no parameter perturbs the refractive index of {glasses}")
            add(element, None, "abbe_grade", NOT_IN_STUDY, f"no parameter perturbs the Abbe number of {glasses}")
            add(element, None, "homogeneity", ENGINE_CANNOT_SIMULATE,
                f"the Engine models {glasses} as homogeneous: index inhomogeneity is not modelled")
        elif not surfaces:
            add(element, None, "surface_figure", ENGINE_CANNOT_SIMULATE, figure)
    return rows


# --------------------------------------------------------------------------------------------- markdown

def _fmt(value, digits=6):
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{0.0 if value == 0 else value:.{digits}g}"
    return str(value)


def _cell(value):
    return _fmt(value).replace("|", "/").replace("\n", " ")


def _table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(" --- " for _ in header) + "|"]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows]
    return lines


def _binds_cells(binds):
    return ["-", "-", "-"] if binds is None else [binds["element"], binds["surface"] or "-", binds["field"]]


def _second_order_note(row):
    if row["second_difference"] is None:
        return "-"
    return f"second difference {_fmt(row['second_difference'])} {row['second_difference_unit'] or ''}".strip()


def markdown(report):
    inputs = report["inputs"]
    tol = inputs["tolerance"]
    lines = ["# Tolerance report", "",
             f"Tolerance study: {tol['samples']} samples, seed {tol['seed']}, base Project hash "
             f"`{(tol['base_project_hash'] or 'n/a')[:16]}`, summary SHA-256 `{tol['summary_sha256'][:16]}`."]
    sens = inputs["sensitivity"]
    lines.append("Sensitivity study: " + ("none given; sensitivities, contributions, shares and inverse tolerances "
                                          "are not available." if sens is None else
                                          f"base Project hash `{(sens['base_project_hash'] or 'n/a')[:16]}`, summary "
                                          f"SHA-256 `{sens['summary_sha256'][:16]}`."))
    project = inputs["project"]
    lines.append("Project: " + ("none." if project is None else
                                f"{project['source']}, SHA-256 `{project['sha256'][:16]}`."))
    lines += [f"Status: {report['status']} ({', '.join(f'{k} {v}' for k, v in report['counts'].items())}); every "
              "entry is in loss-log.json.", "", "## Parameters", ""]
    lines += _table(["parameter", "unit", "nominal", "distribution", "tolerance", "element", "surface", "field",
                     "binding"],
                    [[p["name"], p["unit"] or "-", p["nominal"], p["distribution"], p["tolerance"],
                      *_binds_cells(p["binds"]),
                      p["binds_source"] or f"PARAM_UNBOUND: {p['unbound_reason']}"] for p in report["parameters"]])
    for budget in report["budgets"]:
        unit = budget["unit"] or "1"
        suffix = "" if unit == "1" else f" {unit}"
        margin = budget["margin"]
        lines += ["", f"## Budget: {budget['target']} [{unit}]", ""]
        if not budget["available"]:
            lines.append(f"Not available: {budget['reason']}.")
        else:
            lines.append(f"RSS total: {_fmt(budget['rss_total'])}{suffix}"
                         + ("" if budget["complete"] else " (not every parameter has a contribution)")
                         + f". Margin: {_fmt(margin['value'])}{'' if margin['value'] is None else suffix}"
                         + (f" ({margin['reason']})" if margin["reason"] else
                            f" (nominal {_fmt(margin['nominal'])}, bounds {_fmt(margin['bounds']['minimum'])} to "
                            f"{_fmt(margin['bounds']['maximum'])})")
                         + f"; RSS / margin: {_fmt(budget['margin_used'])}. Inverse tolerances use share "
                         f"{_fmt(budget['inverse_share'])} ({budget['inverse_share_source']}).")
            if report["budget_note"]:
                lines += ["", report["budget_note"]]
        lines.append("")
        lines += _table(["parameter", "tolerance", "sensitivity", "sensitivity unit", "contribution", "RSS share",
                         "inverse tolerance", "flags", "note"],
                        [[r["parameter"], f"{_fmt(r['tolerance'])} {r['tolerance_unit'] or ''}".strip(),
                          r["sensitivity"], r["sensitivity_unit"] or "-", r["contribution"], r["rss_share"],
                          r["inverse_tolerance"], ", ".join(r["flags"]) or "-",
                          r["reason"] or r.get("inverse_tolerance_reason") or _second_order_note(r)]
                         for r in budget["rows"]])
    lines += ["", "## Monte Carlo yield", ""]
    yields = report["yield"]
    if yields["reason"]:
        lines.append(f"Refused: {yields['reason']}.")
    else:
        rows = []
        for key, label in (("as_built", "as built"), ("as_built_among_evaluable", "as built, PASS + FAIL only"),
                           ("compensated", "compensated")):
            block = yields[key]
            if block is None:
                rows.append([label, "n/a", "n/a", "n/a", "n/a", "n/a"])
                continue
            interval = block["wilson_95"] or {"low": None, "high": None}
            rows.append([label, block["passes"], block["samples"], block["fraction"], interval["low"],
                         interval["high"]])
        lines += _table(["yield", "PASS", "samples", "fraction", "Wilson 95 % low", "Wilson 95 % high"], rows)
        if yields.get("compensated_reason"):
            lines += ["", f"Compensated yield: n/a ({yields['compensated_reason']})."]
        if yields.get("locked_focus"):
            lines += ["", "### Locked focus across conditions", ""]
            lines += _table(["decision", "PASS", "FAIL", "UNKNOWN", "samples", "PASS fraction"],
                            [[k, v["passes"], v["failures"], v["unknown"], v["samples"], v["fraction"]]
                             for k, v in yields["locked_focus"].items()])
    if report.get("pieces"):
        pieces = report["pieces"]
        lines += ["", "## Per-piece evidence", "",
                  f"See {', '.join(pieces['files'])} for {pieces['count']} samples in the {pieces['cohort']} cohort.",
                  f"External wizard averages cover {pieces['wizard_trials']} samples and have no effect on decisions."]
    lines += ["", "## Compensators", ""]
    comp = report["compensators"]
    if comp is None:
        lines.append(f"None: {report['compensators_reason']}.")
    else:
        states = comp["states"] or {}
        lines.append("Solve states: " + ", ".join(f"{k} {v}" for k, v in states.items()) + f" of {comp['requested']}"
                     + ("; failures: " + ", ".join(f"{k} {v}" for k, v in comp["failure_reasons"].items())
                        if comp["failure_reasons"] else "") + ".")
        lines.append("")
        lines += _table(["compensator", "unit", "bounds", "solver tolerance", "element", "surface", "field",
                         "solved", "offset min", "offset max", "max abs"],
                        [[c["name"], c["unit"] or "-", " to ".join(_fmt(b) for b in c["bounds"] or []),
                          c["solver_tolerance"], *_binds_cells(c["binds"]), c["offsets_solved"]["count"],
                          c["offsets_solved"]["min"], c["offsets_solved"]["max"], c["offsets_solved"]["max_abs"]]
                         for c in comp["compensators"]])
    lines += ["", "## Not simulated", ""]
    lines += _table(["element", "surface", "field", "reason", "detail"],
                    [[r["element"], r["surface"] or "-", r["field"] or "-", r["reason"], r["detail"]]
                     for r in report["not_simulated"]])
    lines += ["", "## Definitions", ""]
    lines += [f"- {key}: {text}." for key, text in report["definitions"].items()]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------- command

def build_report(tolerance, sensitivity, project, project_input, share):
    """``(report, entries)`` from the loaded studies (no file written)."""
    log = _Log()
    summary = tolerance["summary"]
    parameters = []
    for p in _tolerance_parameters(tolerance):
        bound = _bind(p, tolerance["templates"], project, log, "parameter")
        low, high = p["distribution"]["bounds"]
        template = tolerance["templates"].get(p["name"]) or {}
        parameters.append({"name": p["name"], "unit": p.get("unit"), "nominal": float(p["nominal"]),
                           "distribution": p.get("description") or p["distribution"].get("kind"),
                           "low": float(low), "high": float(high), "tolerance": max(abs(low), abs(high)),
                           "binds": bound["binds"], "binds_source": bound["source"], "binds_rule": bound["rule"],
                           "unbound_reason": bound["reason"], "ops": template.get("ops")})
    compensators = _compensators(tolerance, project, log)
    budgets = _budgets(parameters, tolerance, sensitivity, project, share, log)
    yields = _yields(tolerance, log)
    not_simulated = _not_simulated(parameters, sensitivity, project, log)
    entries = log.entries
    counts = {status: sum(1 for e in entries if e["status"] == status) for status in STATUSES}
    status = next((s for s in reversed(STATUSES) if counts[s]), "EXACT")
    sampling = summary.get("sampling") or {}

    def study_input(study):
        if study is None:
            return None
        base = study["study"].get("base_project") or {}
        return {"kind": study["summary"]["kind"], "summary_sha256": study["summary_sha256"],
                "base_project_hash": base.get("project_hash"),
                "engine": ((study["summary"].get("identity") or {}).get("engine") or {}).get("engine_version")}

    report = {
        "schema": REPORT_SCHEMA, "schema_version": REPORT_VERSION, "status": status, "counts": counts,
        "inputs": {"tolerance": {**study_input(tolerance), "samples": sampling.get("samples"),
                                 "seed": sampling.get("seed"), "zero_tolerance": bool(sampling.get("zero_tolerance")),
                                 "selected_targets": summary["selected_targets"]},
                   "sensitivity": study_input(sensitivity),
                   "project": None if project_input is None else {k: project_input[k] for k in (
                       "source", "sha256", "document_sha256", "checked_against_study")},
                   "share": share},
        "parameters": [{k: v for k, v in p.items() if k != "ops"} for p in parameters],
        "budgets": budgets, "budget_note": None if compensators is None else UNCOMPENSATED,
        "yield": yields, "compensators": compensators,
        "compensators_reason": None if compensators is not None else
        "the study declared no compensation (or ran with --no-compensation)",
        "not_simulated": not_simulated, "definitions": dict(DEFINITIONS),
    }
    if "locked_focus" in yields:
        report["definitions"]["yield"] = (
            "PASS / requested for each locked-focus decision across all conditions. Unresolved decisions stay in "
            "the denominator and preclude a Wilson interval. As-built counts are reported separately")
    return report, entries


def export_tolerance_report(args):
    from . import export_tool, export_tolerance_pieces as pieces
    from .study.tolerance_results import check_grouped_summary

    out_dir = Path(args.out).absolute()
    tolerance_dir = Path(args.tolerance).absolute()
    sensitivity_dir = None if args.sensitivity is None else Path(args.sensitivity).absolute()
    if args.share is not None and not (math.isfinite(args.share) and 0.0 < args.share <= 1.0):
        raise wc.WorkflowError("BAD_ARGUMENT", f"--share must lie in (0, 1], got {args.share}")
    if not args.pieces and any((args.wizard_trials, args.commitment, args.commitment_sha256 is not None)):
        raise wc.WorkflowError("BAD_ARGUMENT", "--wizard-trials and --commitment require --pieces")
    if args.pieces and out_dir.resolve().is_relative_to(tolerance_dir.resolve()):
        raise wc.WorkflowError("OUTPUT_IS_INPUT", "the per-piece exchange must be outside the source study")
    keep = tuple(p for p in (args.project, tolerance_dir, sensitivity_dir, args.wizard_trials, args.commitment)
                 if p is not None)
    produced = PRODUCED + (pieces.FILES if args.pieces else ())
    wc.check_output(out_dir, args.overwrite, produced, keep=keep)
    tolerance = _study(tolerance_dir, TOLERANCE_KIND, "--tolerance")
    _counts(tolerance)  # the yield's counts are input: invalid ones exit 4 before anything is written
    if not args.pieces:  # --pieces checks totals against bound records, including the nominal, in pieces.tables
        check_grouped_summary(tolerance["study"], tolerance["summary"])
    sensitivity = None if sensitivity_dir is None else _study(sensitivity_dir, SENSITIVITY_KIND, "--sensitivity")
    project, project_input = _project(args.project, tolerance)
    report, entries = build_report(tolerance, sensitivity, project, project_input, args.share)
    tables = {}
    if args.pieces:
        report["pieces"], tables = pieces.tables(tolerance, args)
    json_text = wc.json_text(report)
    md_text = markdown(report)
    out_dir = wc.prepare_output(out_dir, args.overwrite, produced, keep=keep)
    wc.write_text_atomic(out_dir / REPORT_JSON, json_text)
    wc.write_text_atomic(out_dir / REPORT_MD, md_text)
    files = {"report_json": {"name": REPORT_JSON, "sha256": wc.sha256_bytes(json_text.encode("utf-8")),
                             "bytes": len(json_text.encode("utf-8"))},
             "report_md": {"name": REPORT_MD, "sha256": wc.sha256_bytes(md_text.encode("utf-8")),
                           "bytes": len(md_text.encode("utf-8"))}}

    for filename, (rows, columns) in tables.items():
        path = wc.write_csv(out_dir / filename, rows, columns)
        files[path.stem] = {"name": filename, "sha256": wc.sha256_file(path), "bytes": path.stat().st_size}

    def study_path(study):
        return None if study is None else {"path": study["dir"].as_posix(), "summary_sha256": study["summary_sha256"]}

    loss_log = {
        "schema": export_tool.LOSS_LOG_SCHEMA, "schema_version": export_tool.LOSS_LOG_VERSION,
        "export": "tolerance-report", "status": report["status"], "written": True,
        "inputs": {"tolerance": study_path(tolerance), "sensitivity": study_path(sensitivity),
                   "project": project_input, "share": args.share},
        "producer": {"kit_version": _version.__version__, "writer": f"{REPORT_SCHEMA}/{REPORT_VERSION}"},
        "files": files, "counts": report["counts"],
        "refused": sorted({e["code"] for e in entries if e["status"] == "REFUSED"}),
        "entries": entries, "read_back": None,
    }
    wc.write_json_atomic(out_dir / LOSS_LOG_NAME, loss_log)
    refused = [e for e in entries if e["status"] == "REFUSED"]
    as_built = report["yield"]["as_built"]
    return {
        "status": "REFUSED" if refused else "EXPORTED", "export_status": report["status"],
        "out": out_dir.as_posix(), "files": {"report_json": REPORT_JSON, "report_md": REPORT_MD,
                                             "loss_log": LOSS_LOG_NAME,
                                             **{Path(f).stem: f for f in tables}},
        **({"locked_focus": report["yield"]["locked_focus"]} if "locked_focus" in report["yield"] else {}),
        "counts": report["counts"],
        "refused": export_tool.refused_entries(entries),
        "degraded": sorted({e["code"] for e in entries if e["status"] == "DEGRADED"}),
        "unbound": [p["name"] for p in report["parameters"] if p["binds"] is None],
        "yield": None if as_built is None else {"fraction": as_built["fraction"], "wilson_95": as_built["wilson_95"]},
        "rss_total": {b["target"]: b["rss_total"] for b in report["budgets"]},
    }


def add_parser(commands):
    """Register ``tolerance-report`` on the ``export`` subcommands."""
    parser = commands.add_parser(
        "tolerance-report", help="a tolerance budget, Monte Carlo yield and compensators from saved studies",
        description="Write OUT/tolerance-report.json, OUT/tolerance-report.md and OUT/loss-log.json from an aggregated "
        "tolerance study (and optionally a sensitivity study of the same base Project): per target the budget "
        "(tolerance, sensitivity, contribution |sensitivity x tolerance|, RSS total and shares, inverse tolerance), the "
        "yield with its Wilson 95 % interval, the compensators, and every parameter's binding (PARAM_UNBOUND) and "
        "what the study did not simulate (TOLERANCE_NOT_SIMULATED). No Engine is needed. Exit 0 EXPORTED, 1 REFUSED "
        "(a REFUSED entry; the files are still written, the refused quantities null), 4 invalid input (nothing "
        "written).")
    parser.add_argument("project", type=Path, nargs="?",
                        help="the study's base Project JSON or a run directory of it (default: the study's samples/s0000/project.json)")
    parser.add_argument("--tolerance", type=Path, required=True, metavar="STUDY_DIR",
                        help="an aggregated os-optics-kit tolerance study")
    parser.add_argument("--sensitivity", type=Path, metavar="STUDY_DIR",
                        help="an aggregated os-optics-kit sensitivity study of the same base Project")
    parser.add_argument("--share", type=float, metavar="S",
                        help="the share of the squared margin an inverse tolerance uses, 0 < S <= 1 (default: 1/N "
                             "for the N parameters with a contribution)")
    parser.add_argument("--pieces", action="store_true", help="export grouped physical samples and measurements")
    parser.add_argument("--wizard-trials", type=Path, help="optional CSV of matching external per-piece averages")
    parser.add_argument("--commitment", type=Path, help="verify a holdout study against the frozen inputs")
    parser.add_argument("--commitment-sha256", help="expected digest from the original commitment")
    parser.add_argument("--out", type=Path, required=True, help="the output directory (new or empty, or --overwrite)")
    parser.add_argument("--overwrite", action="store_true", help="replace this command's outputs in --out")
    return parser
