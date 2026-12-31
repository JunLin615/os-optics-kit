"""Compare reported observations independently of planning, tracing or storage."""

from __future__ import annotations

import math
from typing import Any

from ... import workflow_common as wc


def finite(value):
    try:
        return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def check_keys(obj, allowed, label):
    if not isinstance(obj, dict):
        raise ValueError(f"{label} must be an object")
    unknown = sorted(set(obj) - set(allowed))
    if unknown:
        raise ValueError(f"unknown {label} keys {unknown}")


def path_parts(path):
    """A dotted path or a sequence of literal keys and zero-based list indices."""
    parts = path.split(".") if isinstance(path, str) else path
    if not isinstance(parts, (tuple, list)) or not parts or not all(
        (isinstance(p, str) and p) or (type(p) is int and p >= 0) for p in parts
    ):
        raise ValueError(f"expected a non-empty path, got {path!r}")
    return tuple(str(p) for p in parts)


def key(obj, part):
    if (isinstance(obj, list) and part.isascii() and part.isdigit() and str(int(part)) == part
            and int(part) < len(obj)):
        return int(part)
    if isinstance(obj, dict) and part in obj:
        return part
    raise ValueError(f"missing key or list index {part!r}")


def read(obj, parts):
    for part in parts:
        obj = obj[key(obj, part)]
    return obj


def validate_metrics(metrics):
    if not isinstance(metrics, dict):
        raise ValueError("metrics must be an object keyed by metric name")
    for name, spec in metrics.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("metric names must be non-empty strings")
        check_keys(spec, {"path", "unit", "goal", "priority", "min", "max", "reduce", "count", "when", "scale",
                          "allow_partial"},
                   f"metric {name}")
        path = path_parts(spec.get("path"))
        if "unit" not in spec or not isinstance(spec["unit"], str) or not spec["unit"].strip():
            raise ValueError(f"{name} needs a unit, e.g. 'mm' or '1' for a ratio")
        if "goal" in spec and spec["goal"] not in ("min", "max") and not finite(spec["goal"]):
            raise ValueError(f"goal of {name} must be 'min', 'max' or a finite target")
        if type(spec.get("priority", 0)) is not int:
            raise ValueError(f"priority of {name} must be an integer")
        if type(spec.get("allow_partial", False)) is not bool:
            raise ValueError(f"{name} allow_partial must be boolean")
        for bound in ("min", "max", "scale"):
            if bound in spec and not finite(spec[bound]):
                raise ValueError(f"{bound} of {name} must be finite")
        if spec.get("scale", 1) <= 0 or spec.get("min", -math.inf) > spec.get("max", math.inf):
            raise ValueError(f"{name} needs positive scale and ordered bounds")
        if "reduce" in spec and spec["reduce"] not in ("min", "max", "mean", "sum", "rms"):
            raise ValueError(f"{name} supports reductions min, max, mean, sum or rms")
        if "*" in path and "reduce" not in spec:
            raise ValueError(f"{name} needs a reduction for a wildcard")
        if type(spec.get("count", 1)) is not int or spec.get("count", 1) < 1:
            raise ValueError(f"{name} count must be a positive integer")
        if not isinstance(spec.get("when", {}), dict):
            raise ValueError(f"{name} when must map report paths to required values")
        for item in spec.get("when", {}):
            path_parts(item)


def objectives(metrics):
    """Lower priority numbers first. Resolve ties by name for stable JSON round trips."""
    return sorted((name for name in metrics if "goal" in metrics[name]),
                  key=lambda name: (metrics[name].get("priority", 0), name))


def score(value, goal):
    if goal == "max":
        return -value
    return value if goal == "min" else abs(value - goal)


def _numbers(node, path, unit, limitations, prefix=()):
    if len(prefix) == 2 and prefix[0] == "checks":
        from .._support import measurement_support

        if not isinstance(node, dict) or node.get("status") != "ok":
            status = node.get("status") if isinstance(node, dict) else None
            raise ValueError(f"check {prefix[1]} status is {status!r}")
        support = measurement_support(node, path)
        if support != "supported":
            limitations.add(support)
    if isinstance(node, dict) and (not path or path == ("value",)) and "value" in node:
        if node.get("unit", unit) != unit:
            raise ValueError(f"reported unit {node['unit']!r} differs from declared unit {unit!r}")
        node, path = node["value"], ()
    if not path:
        if not finite(node):
            raise ValueError("value missing or non-finite")
        yield node
        return
    head, *tail = path
    if head == "*":
        if not isinstance(node, (list, dict)) or not node:
            raise ValueError("wildcard needs a non-empty collection")
        items = enumerate(node) if isinstance(node, list) else node.items()
        for name, child in items:
            yield from _numbers(child, tuple(tail), unit, limitations, (*prefix, name))
    else:
        yield from _numbers(node[key(node, head)], tuple(tail), unit, limitations, (*prefix, head))


def _uses_evidence(report, path):
    """A placement uses geometry even when another check needs an unverified saved observation."""
    if len(path) < 2 or path[0] != "checks":
        return path[0] in {"checks", "evidence"}
    checks = report["checks"]
    chosen = checks.values() if path[1] == "*" else [checks[path[1]]]
    return any(not isinstance(item, dict) or (item.get("coverage") or {}).get("basis") != "geometry" for item in chosen)


def _value(report, spec, limitations):
    unverified = (report.get("identity") or {}).get("currentness") == "unverified"
    for path, expected in spec.get("when", {}).items():
        actual = read(report, path_parts(path))
        if wc.canonical_json(actual) != wc.canonical_json(expected):
            raise ValueError(f"condition {path} does not match {expected!r}")
        if unverified and _uses_evidence(report, path_parts(path)):
            limitations.add("unverified")
    parts = path_parts(spec["path"])
    numbers = list(_numbers(report, parts, spec["unit"], limitations))
    if unverified and _uses_evidence(report, parts):
        limitations.add("unverified")
    if (len(parts) == 4 and parts[0] == "checks" and len(numbers) == 1 and parts[2:] == ("result", "power_W")
            and {"min", "max"} & spec.keys()):
        receiver = next(iter(report["checks"])) if parts[1] == "*" else parts[1]
        resolution = report["checks"][receiver]["result"].get("power_sampling_resolution_W")
        if finite(resolution) and resolution > 0 and any(
                abs(numbers[0] - spec[k]) <= resolution for k in ("min", "max") if k in spec):
            limitations.add("sampling_resolution")
    if "count" in spec and len(numbers) != spec["count"]:
        raise ValueError(f"expected {spec['count']} values, found {len(numbers)}")
    operation = spec.get("reduce")
    if operation == "min":
        return min(numbers)
    if operation == "max":
        return max(numbers)
    if operation == "sum":
        return math.fsum(numbers)
    if operation == "mean":
        return math.fsum(n / len(numbers) for n in numbers)
    if operation == "rms":
        return math.hypot(*(n / math.sqrt(len(numbers)) for n in numbers))
    return numbers[0]


def _normal_numbers(obj):
    """Treat 1.0 as 1 without losing adjacent integer seeds above 2**53."""
    if isinstance(obj, float) and obj.is_integer():
        return int(obj)
    if isinstance(obj, dict):
        return {k: _normal_numbers(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_normal_numbers(v) for v in obj]
    return obj


def _condition(row, conditions):
    fields = row["report"].get("conditions", row.get("conditions"))
    if conditions is False or fields is None or fields == {}:
        return None
    if conditions is None and row["report"].get("schema") == "os-optics-kit.observation-report/1" and (
            fields.get("source_inputs") is None or (row["report"].get("identity") or {}).get("currentness") == "unverified"):
        return None
    if conditions is not None:
        try:
            fields = [read(fields, path_parts(p)) for p in conditions]
        except ValueError:
            return None
        if None in fields:
            return None
    return wc.canonical_json(_normal_numbers(fields))


def _assess(row, metrics, reference, conditions):
    report = row["report"]
    values: dict[str, Any] = {}
    missing = {}
    failed = []
    limited = {}
    excluded = set()
    for name, spec in metrics.items():
        limitations: set[str] = set()
        try:
            value = _value(report, spec, limitations)
            if not finite(value):
                raise ValueError("non-finite result")
        except (ValueError, OverflowError) as exc:
            missing[name] = str(exc)
            values[name] = None
            continue
        values[name] = value
        if limitations:
            limited[name] = sorted(limitations)
            if limitations != {"partial"} or not spec.get("allow_partial"):
                excluded.add(name)
                continue
        if value < spec.get("min", -math.inf) or value > spec.get("max", math.inf):
            failed.append(name)

    required = {name for name, spec in metrics.items() if {"min", "max", "goal"} & spec.keys()}
    constraints = {name for name, spec in metrics.items() if {"min", "max"} & spec.keys()}
    excluded.update(missing)
    passed = False if failed else (True if constraints and not constraints.intersection(excluded) else None)
    actual = _condition(row, conditions)
    if conditions is False:
        match = "unchecked"
    elif actual is None:
        match = "unverified" if reference is None and conditions is None else "missing"
    else:
        match = "matched" if reference == actual else "different"
    if row.get("state", "completed") not in ("completed", "partial"):
        status = "not_evaluated"
    elif report.get("execution", "completed") not in ("completed", "partial"):
        status = "not_evaluated"
    elif (report.get("identity") or {}).get("currentness") == "historical":
        status = "historical"
    elif match in ("missing", "different"):
        status = "incomparable"
    elif required.intersection(excluded):
        status = "insufficient"
    elif failed:
        status = "outside_limits"
    else:
        status = "eligible"
    if status in ("not_evaluated", "historical", "incomparable"):
        passed = None
    return {**row, "values": values, "unavailable": missing, "limited": limited, "condition_match": match,
            "within_limits": passed, "violations": failed, "comparison": status}


def compare(rows: list[dict], metrics: dict, *, conditions=None) -> dict:
    """Extract metrics and rank comparable rows without tracing, reading files or importing the Engine.

    Each row carries an id, a report, and optionally a role ("baseline" for the reference).
    Reports without condition data may be compared as unverified. Specify condition paths
    to require evidence of agreement, or False to leave operating conditions unchecked.
    """
    validate_metrics(metrics)
    if conditions is not None and conditions is not False:
        if not isinstance(conditions, list) or not conditions:
            raise ValueError("conditions must be a list of condition paths or false")
        for path in conditions:
            path_parts(path)
    if not isinstance(rows, list):
        raise ValueError("rows must be a list")
    ids = set()
    baseline = None
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("report"), dict):
            raise ValueError("each row needs a report object")
        name = row.get("id")
        if not isinstance(name, str) or not name.strip() or name in ids:
            raise ValueError("each row needs a unique non-empty string id")
        ids.add(name)
        if row.get("role") == "baseline":
            if baseline is not None:
                raise ValueError("only one row can be the baseline")
            baseline = name

    anchor = next((row for row in rows if row["id"] == baseline), None)
    reference = _condition(anchor, conditions) if anchor else None
    if reference is None:
        reference = next((c for row in rows if (c := _condition(row, conditions)) is not None), None)
    measured = [_assess(row, metrics, reference, conditions) for row in rows]
    base = next((row for row in measured if row["id"] == baseline), None)
    for row in measured:
        deltas = {}
        unusable = ("historical", "incomparable", "not_evaluated")
        if base and base["comparison"] not in unusable and row["comparison"] not in unusable:
            for name, value in row["values"].items():
                start = base["values"][name]
                if start is not None and value is not None:
                    deltas[name] = value - start
        row["delta_from_baseline"] = deltas

    order = objectives(metrics)
    ranked = []
    if order:
        eligible = [row for row in measured if row["comparison"] == "eligible"]
        eligible.sort(key=lambda r: tuple(score(r["values"][name], metrics[name]["goal"]) for name in order))
        ranked = [r["id"] for r in eligible]
    return wc.json_safe({"metrics": metrics, "conditions": conditions, "baseline": baseline, "rows": measured,
                         "objective_order": order, "ranking": ranked, "best": ranked[0] if ranked else None})
