"""Editable request variables, ordered proposals and reproducible manufacturing draws."""

from __future__ import annotations

from copy import deepcopy
from math import prod
from random import Random

from ...study.requests import sample_seed
from ._metrics import check_keys, finite, key, path_parts, read

METHODS = ("grid", "paired", "sensitivity", "tolerance", "local")


def count(value, name, *, zero=False):
    if type(value) is not int or value < (0 if zero else 1):
        raise ValueError(f"{name} must be a {'non-negative' if zero else 'positive'} integer")
    return value


def candidate_request(plan: dict, row: dict) -> dict:
    """Reconstruct the full measurement request from one search row and the original plan."""
    document = deepcopy(plan["request"])
    for update in row["updates"]:
        parts = path_parts(update["path"])
        parent = read(document, parts[:-1])
        parent[key(parent, parts[-1])] = deepcopy(update["value"])
    return document


class Axis:
    def __init__(self, name, item, request, method):
        choices = {"tolerance": {"tolerance", "sigma"}, "local": {"scale"}}
        check_keys(item, {"path", "paths", "unit", "bounds"} | choices.get(method, {"values", "offsets", "count"}),
                   f"variable {name}")
        if ("path" in item) == ("paths" in item):
            raise ValueError(f"{name} needs exactly one of path or paths")
        paths = item.get("paths", [item.get("path")])
        if not isinstance(paths, list) or not paths:
            raise ValueError(f"{name} paths must be a non-empty list")
        self.paths = [path_parts(p) for p in paths]
        self.name, self.unit = name, item.get("unit")
        self.nominal = [read(request, p) for p in self.paths]
        self.bounds = item.get("bounds")
        if self.bounds is not None and not (
            isinstance(self.bounds, list) and len(self.bounds) == 2 and all(finite(x) for x in self.bounds)
            and self.bounds[0] <= self.bounds[1]
        ):
            raise ValueError(f"{name} bounds must be [lower, upper] in physical units")
        self.relative = "offsets" in item or method == "tolerance"
        if (self.relative or method == "local") and not all(finite(x) for x in self.nominal):
            raise ValueError(f"{name} requires numeric nominal values")
        if method == "local":
            if self.bounds is None or self.bounds[0] == self.bounds[1]:
                raise ValueError(f"local variable {name} needs distinct bounds")
            if not self.bounds[0] <= self.nominal[0] <= self.bounds[1] or len(set(self.nominal)) != 1:
                raise ValueError(f"{name} needs one common starting value within bounds")
            self.scale = item.get("scale", self.bounds[1] - self.bounds[0])
            if not finite(self.scale) or self.scale <= 0:
                raise ValueError(f"scale of {name} must be finite and positive")
        elif method == "tolerance":
            if ("tolerance" in item) == ("sigma" in item):
                raise ValueError(f"{name} needs a uniform tolerance or Gaussian sigma")
            self.gaussian = "sigma" in item
            self.width = item.get("sigma", item.get("tolerance"))
            if not finite(self.width) or self.width < 0:
                raise ValueError(f"{name} needs a non-negative width")
        else:
            if len({"values", "offsets", "count"} & item.keys()) != 1:
                raise ValueError(f"{name} needs values, offsets or a count with bounds")
            self.values = item.get("values", item.get("offsets"))
            if "count" in item:
                self.size = count(item["count"], f"{name} count")
                if self.bounds is None:
                    raise ValueError(f"{name} needs bounds to generate levels")
            else:
                if not isinstance(self.values, list) or not self.values:
                    raise ValueError(f"{name} needs a non-empty list of levels")
                if self.relative and not all(finite(n) for n in self.values):
                    raise ValueError(f"{name} offsets must be finite")
                self.size = len(self.values)

    def level(self, index):
        if self.values is not None:
            return self.values[index]
        low, high = self.bounds
        fraction = index / (self.size - 1) if self.size > 1 else 0.5
        return (1 - fraction) * low + fraction * high

    def draw(self, index, seed):
        rng = Random(sample_seed(seed, f"{index}:{self.name}"))
        return rng.gauss(0, self.width) if self.gaussian else rng.uniform(-self.width, self.width)

    def assignment(self, proposed):
        """Absolute physical values for all bound parameters, and their common offset when used."""
        values = self.nominal
        if self.name in proposed:
            chosen = proposed[self.name]
            values = ([value + chosen for value in self.nominal] if self.relative
                      else [chosen] * len(self.paths))
        shared = all(x == values[0] for x in values[1:])
        parameter = {"unit": self.unit, "value": values[0] if shared else values}
        if self.relative:
            parameter["offset"] = proposed.get(self.name, 0)
        valid = self.bounds is None or all(finite(x) and self.bounds[0] <= x <= self.bounds[1] for x in values)
        return parameter, values, valid


class Design:
    """One variable can bind multiple fields. Nothing outside the declared paths changes."""

    def __init__(self, plan):
        method = self.method = plan.get("method", "grid")
        if method not in METHODS:
            raise ValueError(f"method must be one of {METHODS}")
        check_keys(plan, {"request", "variables", "metrics", "baseline", "method", "conditions", "budget", "memory_cache"}
                   | {"tolerance": {"draws", "seed"}, "local": {"solver"}}.get(method, set()), "search plan")
        if type(plan.get("memory_cache", True)) is not bool:
            raise ValueError("memory_cache must be true or false")
        if not isinstance(plan.get("request"), dict):
            raise ValueError("a search needs an observation request")
        self.baseline = plan.get("baseline", True)
        if type(self.baseline) is not bool:
            raise ValueError("baseline must be true or false")
        variables = plan.get("variables", {})
        if not isinstance(variables, dict) or any(not isinstance(k, str) or not k.strip() for k in variables):
            raise ValueError("variables must be keyed by non-empty names")
        self.axes = [Axis(name, variables[name], plan["request"], method) for name in sorted(variables)]
        paths = sorted(path for axis in self.axes for path in axis.paths)
        for left, right in zip(paths, paths[1:]):
            if left == right[:len(left)]:
                raise ValueError(f"variable paths overlap at {left}")
        self.size = 0
        if method == "tolerance":
            self.seed = count(plan.get("seed", 0), "seed", zero=True)
            self.size = count(plan.get("draws"), "draws", zero=True)
        elif method == "local":
            if not self.axes:
                raise ValueError("local optimization needs at least one variable")
        elif self.axes:
            sizes = [axis.size for axis in self.axes]
            if method == "paired" and len(set(sizes)) != 1:
                raise ValueError("paired variables need the same number of levels")
            self.size = sum(sizes) if method == "sensitivity" else sizes[0] if method == "paired" else prod(sizes)

    def row(self, index, proposed, *, role="candidate"):
        updates: list[dict] = []
        parameters = {}
        violations = []
        for axis in self.axes:
            parameter, values, valid = axis.assignment(proposed)
            parameters[axis.name] = parameter
            if axis.name in proposed:
                updates.extend({"path": list(path), "value": value} for path, value in zip(axis.paths, values))
            if not valid:
                violations.append(axis.name)
        row = {"id": "baseline" if role == "baseline" else f"s{index:04d}", "role": role, "updates": updates,
               "parameters": parameters, "report": {}}
        if violations:
            row.update(state="outside_bounds", reason=f"outside variable bounds {violations}")
        return row

    def proposals(self):
        if self.baseline:
            yield self.row(0, {}, role="baseline")
        if self.method == "sensitivity":
            position = 0
            for axis in self.axes:
                for level in range(axis.size):
                    position += 1
                    yield {**self.row(position, {axis.name: axis.level(level)}, role="probe"), "variable": axis.name}
        elif self.method == "tolerance":
            for index in range(self.size):
                yield self.row(index + 1, {axis.name: axis.draw(index, self.seed) for axis in self.axes}, role="draw")
        else:
            for index in range(self.size):
                offset = index
                settings = {}
                for axis in reversed(self.axes):
                    settings[axis.name] = axis.level(offset % axis.size)
                    if self.method == "grid":
                        offset //= axis.size
                yield self.row(index + 1, settings)


def diagnostics(result, design):
    """Attach only the statistics selected by the proposal method."""
    if design.method == "sensitivity" and result["baseline"]:
        nominal = result["rows"][0]["parameters"]
        for row in result["rows"][1:]:
            axis = row["variable"]
            parameter = row["parameters"][axis]
            delta = parameter.get("offset")
            a, b = parameter["value"], nominal[axis]["value"]
            if delta is None and finite(a) and finite(b):
                delta = a - b
            row["slope_per_unit"] = {}
            if finite(delta) and delta and row["comparison"] in ("eligible", "outside_limits"):
                row["slope_per_unit"] = {k: v / delta for k, v in row["delta_from_baseline"].items()}
    if design.method == "tolerance":
        draws = [r for r in result["rows"] if r["role"] == "draw"]
        counts = [r["within_limits"] for r in draws if r["comparison"] in ("eligible", "outside_limits")]
        passed, failed = counts.count(True), counts.count(False)
        outside = sum(row["state"] == "outside_bounds" for row in draws)
        result["tolerance"] = {"seed": design.seed, "draws": design.size, "within_limits": passed,
                               "outside_limits": failed, "outside_bounds": outside,
                               "undecided": design.size - passed - failed - outside}
