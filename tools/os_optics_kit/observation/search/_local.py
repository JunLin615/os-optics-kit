"""Adapter from measured quantities to the Kit's bounded SLSQP solver."""

from __future__ import annotations

import math
from types import SimpleNamespace

from ...study import solvers
from ._metrics import _assess, _condition, check_keys, objectives, score


class Adapter:
    def __init__(self, runner, design):
        self.runner = runner
        self.design = design
        self.metrics = runner.plan.get("metrics", {})
        self.conditions = runner.plan.get("conditions")
        self.reference = None
        order = objectives(self.metrics)
        self.primary = order[0] if order else None
        self.constraints = [(name, side) for name in sorted(self.metrics) for side in ("min", "max")
                            if side in self.metrics[name]]
        if not order and not self.constraints:
            raise ValueError("a local search needs a goal or at least one limit")
        self.problem = SimpleNamespace(variables=design.axes, constraints=self.constraints, invalid_residual=1000.0)

    def bounds(self):
        return [a.bounds for a in self.design.axes]

    def scales(self):
        return [a.scale for a in self.design.axes]

    def nominal(self):
        return {a.name: a.nominal[0] for a in self.design.axes}

    def vector(self, values):
        return [values[a.name] for a in self.design.axes]

    def mapping(self, vector):
        return {a.name: v for a, v in zip(self.design.axes, vector)}

    def _rating(self, row):
        result = _assess(row, self.metrics, self.reference, self.conditions)
        valid = result["comparison"] in ("eligible", "outside_limits")
        if not valid:
            return SimpleNamespace(valid=False, feasible=False, residuals=[self.problem.invalid_residual])
        values = result["values"]
        objective = 0.0
        if self.primary is not None:
            metric = self.metrics[self.primary]
            # Monotonic for min, max and distance-to-target. Keep finite valid values
            # below the solver's invalid-point penalty across differing physical units.
            objective = math.asinh(score(values[self.primary], metric["goal"]) / metric.get("scale", 1.0))
        margins = []
        for name, side in self.constraints:
            metric = self.metrics[name]
            margin = (values[name] - metric[side]) / metric.get("scale", 1.0)
            margin *= 1 if side == "min" else -1
            margins.append({"margin": margin, "satisfied": margin >= 0})
        return SimpleNamespace(valid=True, feasible=result["comparison"] == "eligible", objective=objective,
                               constraints=margins, infeasible=["CONSTRAINT_VIOLATED"] if result["violations"] else [])

    def map(self, batch):
        first = len(self.runner.rows)
        proposed = []
        for index, (_, x) in enumerate(batch, start=first + 1):
            role = "baseline" if index == 1 and self.design.baseline else "candidate"
            proposed.append(self.design.row(index, self.mapping(x), role=role))
        self.runner.submit(proposed)
        if self.runner.stop == "cancelled":
            raise KeyboardInterrupt
        if self.runner.stop:
            raise solvers.BudgetExhausted(self.runner.stop)
        if first == 0:
            self.reference = _condition(proposed[0], self.conditions)
        return [(self._rating(row), (row["report"].get("cost") or {}).get("elapsed_s", 0)) for row in proposed]

    def evaluate(self, x):
        return self.map([(0, x)])[0][0]


def solve(runner, design):
    options = runner.plan.get("solver", {})
    check_keys(options, {"max_evaluations", "max_iterations", "ftol", "diff_step", "difference"}, "solver")
    settings = solvers.Settings(method="slsqp", **options)
    adapter = Adapter(runner, design)
    pool = adapter if runner.resources.workers > 1 else None
    outcome = solvers.solve(adapter, settings, executor=pool)
    if outcome.reason == "BUDGET_EXHAUSTED" and not runner.stop:
        runner.stop = "solver.max_evaluations"
    if outcome.reason == "INTERRUPTED":
        runner.stop = "cancelled"
    for record in outcome.evaluations:
        runner.rows[record.index]["solver_role"] = record.role
    return {"method": outcome.method, "reason": outcome.reason, "message": outcome.message,
            "iterations": outcome.iterations, "cache_hits": outcome.cache_hits, "last_point": outcome.solver_x,
            "objective": adapter.primary, "settings": settings.as_dict()}
