"""Evaluation of DFX measurements against the effective capability profile: a pure function, no file access.

``evaluate(measurements, profile, selection)`` returns the report body (everything but the input and tool records):
``profile``, ``selection``, ``summary``, ``coverage``, ``rows``, ``sources`` and ``notices``.

For every enabled rule of a selected family that ``--rule`` selects and ``--skip`` does not name, every measurement of
the rule's metric becomes one row:

* a NOT_APPLICABLE measurement -> outcome NOT_APPLICABLE;
* MISSING_INPUT or UNRESOLVED -> NOT_EVALUATED, status UNKNOWN; OUT_OF_MODEL_SCOPE -> NOT_EVALUATED, status
  OUT_OF_MODEL_SCOPE (the measurement's reason is the row's reason);
* a value (EXACT or BOUNDED) -> the limit row in scope (a row without a value cites no limit) (``profile.resolve_limit``; none -> NOT_EVALUATED with the
  resolution's reason, status UNKNOWN), converted exactly into the metric's unit, compared exactly: the limit is met
  when every value of ``[lower, upper]`` meets it (PASS), not met when every value fails it (the policy's outcome:
  FAIL, ADVISORY or MANUAL_REVIEW, reason ``LIMIT_NOT_MET``), else NOT_EVALUATED ``BOUNDARY_UNRESOLVED``.

A measurement whose limit row in scope is DISABLED gives no row; the rule's coverage lists the subject in
``disabled_subjects``. Outcome -> status: PASS -> PASS, ADVISORY -> WARNING, MANUAL_REVIEW -> UNKNOWN, FAIL -> FAIL,
NOT_APPLICABLE -> NOT_APPLICABLE, NOT_EVALUATED -> UNKNOWN (OUT_OF_MODEL_SCOPE for an out-of-scope measurement).

The ``process`` scope attribute of every measurement is ``--process`` when given, else the process whose
``default_for_shapes`` lists the measurement's ``surface_shape``, else absent. A family that is not selected appears in
``coverage`` only: the rows and statuses of the selected families do not depend on it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any

from .. import workflow_common as wc
from . import metrics
from . import profile as pf
from .model import (
    BOUNDED, EXACT, FAIL, FAMILIES, MISSING_INPUT, NOT_APPLICABLE, NOT_EVALUATED, OUT_OF_MODEL_SCOPE, OUTCOMES, PASS,
    STATUS_ORDER, UNRESOLVED, VIOLATION_OUTCOME, Measurement, MetricDef, convert, number_text, to_decimal,
)

#: Status of a row by its outcome (NOT_EVALUATED of an out-of-scope measurement is OUT_OF_MODEL_SCOPE).
OUTCOME_STATUS = {PASS: "PASS", "ADVISORY": "WARNING", "MANUAL_REVIEW": "UNKNOWN", FAIL: "FAIL",
                  NOT_APPLICABLE: "NOT_APPLICABLE", NOT_EVALUATED: "UNKNOWN"}
#: ``--fail-on`` levels and the lowest status that trips each (``error`` is ``fail``).
FAIL_ON = {"none": None, "warning": "WARNING", "unknown": "UNKNOWN", "fail": "FAIL", "error": "FAIL"}
LIMIT_NOT_MET = "LIMIT_NOT_MET"
BOUNDARY_UNRESOLVED = "BOUNDARY_UNRESOLVED"
# Coverage states of a rule.
EVALUATED = "EVALUATED"
FAMILY_NOT_SELECTED = "FAMILY_NOT_SELECTED"
NOT_SELECTED = "NOT_SELECTED"
SKIPPED = "SKIPPED"
DISABLED_BY_PROFILE = "DISABLED_BY_PROFILE"
NO_MEASUREMENTS = "NO_MEASUREMENTS"


@dataclass(frozen=True)
class Selection:
    """What ``dfx check`` evaluates: ``families`` (a subset of ``FAMILIES``; ``families_default`` when none was
    named), ``rules`` (only these rule ids, or ``None`` for all), ``skip`` (rule ids left out), ``process`` (a declared
    process id forced on every measurement, or ``None``)."""

    families: tuple[str, ...] = FAMILIES
    rules: tuple[str, ...] | None = None
    skip: tuple[str, ...] = ()
    process: str | None = None
    families_default: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {"families": [f for f in FAMILIES if f in self.families], "families_default": self.families_default,
                "rules": None if self.rules is None else sorted(self.rules), "skip": sorted(self.skip),
                "process": self.process}


def check_selection(profile: pf.EffectiveProfile, selection: Selection) -> None:
    """Refuse a selection the profile cannot honour: ``FAMILY_UNKNOWN``, ``RULE_UNKNOWN`` (a ``--rule`` / ``--skip``
    id the profile does not declare), ``PROCESS_UNKNOWN``."""

    unknown_families = [f for f in selection.families if f not in FAMILIES]
    if unknown_families or not selection.families:
        raise wc.WorkflowError("FAMILY_UNKNOWN", f"families must be among {', '.join(FAMILIES)}",
                               families=list(selection.families))
    rules = profile.by_id("rules")
    named = [*(selection.rules or ()), *selection.skip]
    unknown = sorted({rule_id for rule_id in named if rule_id not in rules})
    if unknown:
        raise wc.WorkflowError("RULE_UNKNOWN", f"the profile {profile.profile_id} declares no rule "
                               f"{', '.join(unknown)}", rules=unknown, known=sorted(rules)[:200])
    processes = profile.by_id("processes")
    if selection.process is not None and selection.process not in processes:
        raise wc.WorkflowError("PROCESS_UNKNOWN", f"the profile {profile.profile_id} declares no process "
                               f"{selection.process!r}", process=selection.process, known=sorted(processes))


def worst(statuses: Iterable[str]) -> str | None:
    """The worst of ``statuses`` by ``STATUS_ORDER`` (``None`` when empty)."""

    ranked = [STATUS_ORDER.index(status) for status in statuses]
    return STATUS_ORDER[max(ranked)] if ranked else None


def gate(report: Mapping[str, Any], fail_on: str) -> bool:
    """Whether the report's worst selected status reaches ``fail_on`` (``none`` never trips; ``unknown`` also trips
    on OUT_OF_MODEL_SCOPE and FAIL)."""

    level = FAIL_ON[fail_on]
    status = (report.get("summary") or {}).get("status") or "NOT_APPLICABLE"
    return level is not None and STATUS_ORDER.index(status) >= STATUS_ORDER.index(level)


# --------------------------------------------------------------------------------------------- comparison

def _text(value: Decimal | None) -> str | None:
    return number_text(value)


def fraction_text(value: Fraction) -> str:
    return str(number_text(to_decimal(value)))


def _satisfies(comparator: str, value: Fraction, limit: Fraction) -> bool:
    return {"<=": value <= limit, "<": value < limit, ">=": value >= limit, ">": value > limit}[comparator]


def compare(comparator: str, lower: Decimal | None, upper: Decimal | None, limit: Fraction) -> bool | None:
    """Whether every value of the closed interval ``[lower, upper]`` (a ``None`` end unbounded) meets
    ``value <comparator> limit`` (True), every value fails it (False), or neither (None)."""

    low = None if lower is None else Fraction(lower)
    high = None if upper is None else Fraction(upper)
    if comparator in ("<=", "<"):
        if high is not None and _satisfies(comparator, high, limit):
            return True
        if low is not None and not _satisfies(comparator, low, limit):
            return False
        return None
    if low is not None and _satisfies(comparator, low, limit):
        return True
    if high is not None and not _satisfies(comparator, high, limit):
        return False
    return None


# --------------------------------------------------------------------------------------------- rows

def measurement_context(measurement: Measurement, profile: pf.EffectiveProfile, selection: Selection) -> dict:
    """The scope context of a measurement: its own attributes and the process (``--process``, or the profile's
    default for its surface shape)."""

    context = {k: v for k, v in measurement.context.items() if k != "process" and v is not None}
    if selection.process is not None:
        context["process"] = selection.process
    elif context.get("surface_shape") is not None:
        process = profile.default_process(str(context["surface_shape"]))
        if process is not None:
            context["process"] = process
    return context


def _context_texts(context: Mapping[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in sorted(context.items()):
        out[key] = str(number_text(value)) if isinstance(value, Decimal) else str(value)
    return out


def _limit_block(limit: Mapping[str, Any], comparator: str, metric: MetricDef) -> dict[str, Any]:
    block: dict[str, Any] = {"limit_id": limit["limit_id"], "comparator": comparator, "value": limit.get("value"),
                             "unit": limit.get("unit"), "value_in_metric_unit": None,
                             "scope": dict(limit.get("scope") or {}), "policy": limit["policy"],
                             "basis": limit.get("basis"), "assumption": limit.get("assumption"),
                             "source_refs": list(limit.get("source_refs") or [])}
    if limit.get("value") is not None and limit.get("unit") is not None:
        block["value_in_metric_unit"] = fraction_text(limit_value(limit, metric))
    return block


def limit_value(limit: Mapping[str, Any], metric: MetricDef) -> Fraction:
    """A limit row's value expressed exactly in the metric's canonical unit."""

    return convert(Decimal(str(limit["value"])), str(limit["unit"]), metric.unit)


def _with_unit(value: Any, unit: Any) -> str:
    """``value unit``; a pure ratio (unit ``1``) without its unit."""

    return f"{value}" if unit in ("1", None) else f"{value} {unit}"


def _measured_text(measurement: Measurement, metric: MetricDef) -> str:
    if measurement.state == EXACT:
        return _with_unit(_text(measurement.value), metric.unit)
    low, high = measurement.lower, measurement.upper
    return (f"{_with_unit(_text(measurement.value), metric.unit)} (between "
            f"{_text(low) if low is not None else '-inf'} and {_text(high) if high is not None else '+inf'})")


def _scope_misses(rule_id: str, context: Mapping[str, Any], limits: Sequence[Mapping[str, Any]], *,
                  absent: bool) -> str:
    """Why the rule's limit rows that are not DISABLED miss a measurement by the fewest scope attributes, at most two
    (``absent``: only attributes the context lacks; else at least one whose value falls outside the row's predicate),
    as a clause ``" (row X states slope_window_mm=[1,1]; this measurement: 100)"``; ``""`` when there is none."""

    parts: list[tuple[int, str]] = []
    for limit in limits:
        if limit.get("rule_id") != rule_id or limit.get("policy") == pf.DISABLED:
            continue
        scope = limit.get("scope") or {}
        misses = []
        for attribute, predicate in pf.parse_scope(scope).items():
            value = context.get(attribute)
            if value is None:
                misses.append((attribute, None))
            elif isinstance(predicate, pf.Interval):
                if not predicate.contains(Decimal(str(value))):
                    misses.append((attribute, value))
            elif not predicate.contains(str(value)):
                misses.append((attribute, value))
        lacking = all(value is None for _, value in misses)
        if not misses or len(misses) > 2 or lacking != absent:
            continue
        stated = [(attribute, "not stated" if value is None else
                   (number_text(value) if isinstance(value, Decimal) else value)) for attribute, value in misses]
        parts.append((len(misses), f"row {limit['limit_id']} states {', '.join(f'{a}={scope[a]}' for a, _ in stated)}"
                                   f"; this measurement: {', '.join(str(v) for _, v in stated)}"))
    fewest = min((count for count, _ in parts), default=0)
    return f" ({'; '.join(sorted(text for count, text in parts if count == fewest))})" if parts else ""


#: What a requirements file states to supply a scope attribute that defines a requested quantity.
_DEFINITION_HINTS = {"slope_window_mm": "state slope_error.window_mm in the requirements",
                     "form_definition": "state form.definition (IRREGULARITY or TOTAL) in the requirements"}


def _hints(missing: Sequence[str]) -> str:
    hints = [_DEFINITION_HINTS[a] for a in missing if a in _DEFINITION_HINTS]
    return f"; {'; '.join(hints)}" if hints else ""


def _row(rule: Mapping[str, Any], metric: MetricDef, measurement: Measurement, context: Mapping[str, Any],
         resolution: pf.Resolution | None, profile: pf.EffectiveProfile) -> dict[str, Any]:
    comparator = str(rule["comparator"])
    limit = resolution.limit if resolution is not None and resolution.state == pf.MATCHED else None
    block = None if limit is None else _limit_block(limit, comparator, metric)
    state = measurement.state
    reason: str | None
    title = str(rule.get("title") or metric.title)
    if state == NOT_APPLICABLE:
        outcome, reason = NOT_APPLICABLE, measurement.reason or "METRIC_NOT_APPLICABLE"
        message = measurement.message or f"{title}: does not apply to {measurement.subject.subject_id}."
    elif state in (MISSING_INPUT, UNRESOLVED, OUT_OF_MODEL_SCOPE):
        outcome, reason = NOT_EVALUATED, measurement.reason or state
        message = measurement.message or f"{title}: not measured ({state})."
    elif limit is None:
        outcome = NOT_EVALUATED
        assert resolution is not None
        rule_id, rows = str(rule["rule_id"]), profile.entries("limits")
        reason = resolution.state
        if resolution.state == pf.SCOPE_ATTRIBUTE_UNKNOWN:
            message = (f"{title}: measured {_measured_text(measurement, metric)}; a limit row of rule {rule['rule_id']} "
                       f"needs {', '.join(resolution.missing)}, which this measurement does not state"
                       f"{_scope_misses(rule_id, context, rows, absent=True)}{_hints(resolution.missing)}.")
        elif resolution.state == pf.AMBIGUOUS_LIMITS:
            message = (f"{title}: measured {_measured_text(measurement, metric)}; limit rows "
                       f"{', '.join(resolution.candidates)} of rule {rule['rule_id']} apply equally.")
        else:
            message = (f"{title}: measured {_measured_text(measurement, metric)}; no limit row of rule "
                       f"{rule['rule_id']} applies to this subject's scope"
                       f"{_scope_misses(rule_id, context, rows, absent=False)}.")
    else:
        lower, upper = measurement.bounds()
        threshold = limit_value(limit, metric)
        decided = compare(comparator, lower, upper, threshold)
        stated = f"{comparator} {_with_unit(limit['value'], limit['unit'])} ({limit['limit_id']}, {limit['policy']})"
        if decided is True:
            outcome, reason = PASS, None
            message = f"{title}: {_measured_text(measurement, metric)} meets {stated}."
        elif decided is False:
            outcome, reason = VIOLATION_OUTCOME[str(limit["policy"])], LIMIT_NOT_MET
            message = f"{title}: {_measured_text(measurement, metric)} does not meet {stated}."
        else:
            outcome, reason = NOT_EVALUATED, BOUNDARY_UNRESOLVED
            message = (f"{title}: {_measured_text(measurement, metric)} straddles the limit {stated}; the bound "
                       "does not decide it.")
    details = dict(measurement.details)
    if measurement.value is not None and measurement.conversion:
        message += f" {measurement.conversion}."
        details["conversion"] = measurement.conversion
    if measurement.value is not None and measurement.covers:
        message += f" It holds for {measurement.covers}."
        details["covers"] = measurement.covers
    status = OUTCOME_STATUS[outcome]
    if outcome == NOT_EVALUATED and state == OUT_OF_MODEL_SCOPE:
        status = OUT_OF_MODEL_SCOPE
    origin = profile.origin("limits", str(limit["limit_id"])) if limit is not None else None
    lower, upper = (measurement.lower, measurement.upper) if state == BOUNDED else (None, None)
    return {
        "rule_id": rule["rule_id"], "family": rule["family"], "title": title,
        "subject": measurement.subject.as_dict(),
        "metric": {"id": metric.metric_id, "unit": metric.unit, "state": state, "value": _text(measurement.value),
                   "lower": _text(lower), "upper": _text(upper), "location": dict(measurement.location),
                   "reason": measurement.reason, "context": _context_texts(context)},
        "limit": block, "outcome": outcome, "status": status, "reason": reason, "message": message,
        "details": details,
        "profile": {"profile_id": (origin or {}).get("profile_id", profile.profile_id),
                    "profile_version": (origin or {}).get("profile_version", profile.profile_version),
                    "profile_status": (origin or {}).get("status", profile.status)},
    }


def _row_key(row: Mapping[str, Any]) -> tuple[Any, ...]:
    subject = row["subject"]
    return (FAMILIES.index(row["family"]), row["rule_id"], subject["kind"], subject["id"], wc.canonical_json(row))


def _counts(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts = {outcome: 0 for outcome in OUTCOMES}
    for row in rows:
        counts[row["outcome"]] += 1
    return counts


def _method_sources(details: Any, methods: Mapping[str, dict]) -> set[str]:
    refs: set[str] = set()
    candidates = details.get("candidates") if isinstance(details, dict) else None
    for candidate in candidates if isinstance(candidates, list) else []:
        if not isinstance(candidate, dict):
            continue
        refs.update(str(ref) for ref in candidate.get("source_refs") or [])
        method = methods.get(str(candidate.get("method_id")))
        if method is not None:
            refs.update(method.get("source_refs") or [])
            refs.update((method.get("expanded_uncertainty") or {}).get("source_refs") or [])
    return refs


def evaluate(measurements: Sequence[Measurement], profile: pf.EffectiveProfile,
             selection: Selection) -> dict[str, Any]:
    """The report body of ``measurements`` under ``profile`` and ``selection`` (module docstring)."""

    check_selection(profile, selection)
    catalog = metrics.catalog()
    by_metric: dict[str, list[Measurement]] = {}
    for measurement in measurements:
        by_metric.setdefault(measurement.metric_id, []).append(measurement)
    limits = profile.entries("limits")
    rows: list[dict[str, Any]] = []
    coverage_rules: list[dict[str, Any]] = []
    rules = sorted(profile.entries("rules"), key=lambda r: (FAMILIES.index(r["family"]), r["rule_id"]))
    used_metrics: set[str] = set()
    for rule in rules:
        rule_id, family, metric_id = str(rule["rule_id"]), str(rule["family"]), str(rule["metric"])
        record: dict[str, Any] = {"rule_id": rule_id, "family": family, "metric": metric_id, "rows": 0,
                                  "disabled_subjects": []}
        coverage_rules.append(record)
        if rule.get("enabled", True):
            used_metrics.add(metric_id)
        if family not in selection.families:
            record["state"] = FAMILY_NOT_SELECTED
            continue
        if selection.rules is not None and rule_id not in selection.rules:
            record["state"] = NOT_SELECTED
            continue
        if rule_id in selection.skip:
            record["state"] = SKIPPED
            continue
        if not rule.get("enabled", True):
            record["state"] = DISABLED_BY_PROFILE
            continue
        found = by_metric.get(metric_id) or []
        if not found:
            record["state"] = NO_MEASUREMENTS
            continue
        record["state"] = EVALUATED
        metric = catalog[metric_id]
        disabled: list[str] = []
        for measurement in found:
            context = measurement_context(measurement, profile, selection)
            resolution: pf.Resolution | None = pf.resolve_limit(rule_id, context, limits)
            assert resolution is not None
            if resolution.state == pf.MATCHED and resolution.limit is not None and \
                    resolution.limit.get("policy") == pf.DISABLED:
                disabled.append(measurement.subject.subject_id)
                continue
            if measurement.state not in (EXACT, BOUNDED):
                resolution = None  # a row without a value cites no limit
            rows.append(_row(rule, metric, measurement, context, resolution, profile))
            record["rows"] += 1
        record["disabled_subjects"] = sorted(disabled)
    rows.sort(key=_row_key)

    families = []
    by_family: dict[str, Any] = {}
    for family in FAMILIES:
        selected = family in selection.families
        family_rows = [row for row in rows if row["family"] == family]
        status = (worst(row["status"] for row in family_rows) or NOT_APPLICABLE) if selected else None
        families.append({"family": family, "selected": selected, "rows": len(family_rows), "status": status})
        if selected:
            by_family[family] = {"status": status, "counts": _counts(family_rows)}
    measured = sorted({m.metric_id for m in measurements})
    methods = profile.by_id("methods")
    referenced: set[str] = set()
    for row in rows:
        referenced.update((row.get("limit") or {}).get("source_refs") or [])
        referenced.update(_method_sources(row.get("details"), methods))
    sources = profile.by_id("sources")
    return {
        "profile": profile.as_report(),
        "selection": selection.as_dict(),
        "summary": {"status": worst(row["status"] for row in rows) or NOT_APPLICABLE, "counts": _counts(rows),
                    "by_family": by_family},
        "coverage": {"families": families, "rules": coverage_rules,
                     "metrics_without_rules": [m for m in measured if m not in used_metrics]},
        "rows": rows,
        "sources": [sources[ref] for ref in sorted(referenced) if ref in sources],
        "notices": profile.notices(),
    }
