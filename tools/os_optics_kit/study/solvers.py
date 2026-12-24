"""Bounded local solvers on the evaluation adapter: SciPy's trust-region reflective least squares (``trf``) and SLSQP.

:func:`solve` drives an :class:`~os_optics_kit.study.evaluation_adapter.Adapter` from its nominal point within the
variables' bounds and returns every physical evaluation it made with the solver's stopping reason. The rules:

* **Scaled variables.** The solvers work in ``z = (x - x_start) / scale`` per variable, so a unit step is one variable
  scale; ``x_scale: "variables"`` keeps that metric for ``trf`` (``"jac"`` lets SciPy rescale by the Jacobian).
* **Finite differences are evaluations.** Derivatives are central differences (``difference: "forward"`` for one-sided)
  with the step ``diff_step`` in variable scales, one-sided where a central probe would leave the bounds, and between
  the two bounds where they are closer than one step on either side; the quotient divides by the displacement
  evaluated. Every probe is an adapter evaluation: it is counted, cached and recorded like any other candidate, and it
  never leaves the bounds.
* **Cache.** Evaluations are cached by the exact candidate vector: a repeated point costs nothing and is counted once
  (``cache_hits`` counts the repeats).
* **Budget.** ``max_evaluations`` caps the physical evaluations (the start included). The evaluation that would exceed
  it is not run: the search stops with ``BUDGET_EXHAUSTED``.
* **Parallel probes.** With an ``executor`` (``os_optics_kit.study.probe_pool.ProbePool``), the probes of one Jacobian
  that are not cached are evaluated on worker processes before the Jacobian is formed (``Evaluator.prefetch``): as
  many as the budget allows, recorded in probe order with the indices a serial run gives them. The Jacobian is then
  formed by the same serial loop, which finds them cached without counting them as hits and settles repeats, the
  budget stop and Ctrl-C as without workers. Steps and the start are evaluated in the calling process. The
  evaluations, their order, the cache hits and the stopping point therefore do not depend on the worker count; only
  the ``seconds`` of an evaluation do.
* **Lagged rows** (``Settings.lagged``, opt-in). At a Jacobian, the sources of the kinds in ``lagged.sources`` are
  not computed at the probes (``Adapter.evaluate(x, skip=...)``): their rows are the rows of the last full Jacobian.
  Jacobian ``k`` (counted over the search; one per solver iteration) is full when it is the first, or when
  ``refresh_every`` Jacobians have passed since the last full one, so a reused row is at most ``refresh_every - 1``
  Jacobians old (``refresh_every`` 1: every Jacobian is full). The start, every step and the solver's last point are
  evaluated in full; a cached partial evaluation never serves a full request (the candidate is evaluated again).
  :func:`best` and :func:`closest` take full evaluations only. A convergence reached on a lagged Jacobian is
  confirmed: the solver restarts from its last point with a full Jacobian (and from the second confirmation on, with
  full Jacobians only), so ``CONVERGED`` never rests on lagged rows. Under ``slsqp`` a kind an objective reads cannot
  be lagged (the objective gradient is one row); under ``trf`` at least one residual row stays fresh.
* ``trf``: ``scipy.optimize.least_squares(method="trf")`` on the adapter's residual vector (objective errors, then
  constraint violations as quadratic penalties); only for a problem whose residuals are its objective
  (``aggregation: "sum_squares"``, ``dls_compatible``). An invalid candidate's residuals are the adapter's
  ``invalid_residual`` penalties.
* ``slsqp``: ``scipy.optimize.minimize(method="SLSQP")`` on the adapter's ``objective`` with every constraint margin
  ``>= 0`` as an inequality constraint. An invalid candidate scores the sum of its squared residuals and margins of
  ``-invalid_residual``. ``xtol`` and ``gtol`` are not used by SLSQP.
* Feasibility is the adapter's (``CandidateResult.feasible``, ray loss included); a solver step does not decide it.

:func:`best` picks the feasible full evaluation with the smallest objective (the earliest on a tie). The solvers are
deterministic: the same problem, start, settings and Engine give the same evaluations in the same order.

SciPy and numpy come with os-optics (its core dependencies) and are imported when a solver runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import sys
import time
from typing import Any, Callable, Sequence

METHODS = ("trf", "slsqp")
DIFFERENCES = ("central", "forward")
X_SCALES = ("variables", "jac")
#: Why a search stopped (``SolveOutcome.reason``).
TERMINATIONS = ("CONVERGED", "CONVERGED_INFEASIBLE", "BUDGET_EXHAUSTED", "ITERATION_LIMIT", "SOLVER_STOPPED",
                "INTERRUPTED")
#: Roles of an evaluation in the history.
ROLES = ("start", "step", "jacobian")


class SettingsError(ValueError):
    """Solver settings that cannot run (raised when the settings are built). ``path``: the member of an optimize spec's
    ``solver`` the refusal is about, where it has a name of its own there."""

    def __init__(self, message: str, path: str | None = None) -> None:
        super().__init__(message)
        self.path = path


def _positive(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


@dataclass(frozen=True)
class Lagged:
    """Lagged Jacobian rows (module docstring): the source kinds (``evaluation_adapter.SOURCE_KINDS``) whose rows are
    reused between full Jacobians, and ``refresh_every``, the number of Jacobians from one full Jacobian to the next."""

    sources: tuple[str, ...]
    refresh_every: int

    def __post_init__(self) -> None:
        from .evaluation_adapter import SOURCE_KINDS

        sources = self.sources
        if isinstance(sources, (str, bytes)) or not isinstance(sources, (list, tuple)) or not sources or \
                not all(isinstance(kind, str) for kind in sources) or len(set(sources)) != len(sources):
            raise SettingsError("lagged sources is a non-empty list of distinct source kinds")
        unknown = [kind for kind in sources if kind not in SOURCE_KINDS]
        if unknown:
            raise SettingsError(f"lagged sources are among {', '.join(SOURCE_KINDS)}, not {', '.join(unknown)}")
        object.__setattr__(self, "sources", tuple(sources))
        every = self.refresh_every
        if isinstance(every, bool) or not isinstance(every, int) or every < 1:
            raise SettingsError("lagged refresh_every must be a positive integer")

    def as_dict(self) -> dict[str, Any]:
        return {"sources": list(self.sources), "refresh_every": self.refresh_every}


@dataclass(frozen=True)
class Settings:
    """Solver settings (module docstring). ``max_iterations``: SciPy's own cap (``trf`` ``max_nfev``, ``slsqp``
    ``maxiter``; ``None``: SciPy's default)."""

    method: str = "trf"
    max_evaluations: int = 200
    max_iterations: int | None = None
    ftol: float = 1e-8
    xtol: float = 1e-8
    gtol: float = 1e-8
    diff_step: float = 1e-3
    difference: str = "central"
    x_scale: str = "variables"
    #: Worker processes for the finite-difference probes (1: in the calling process). How a run executes, not what it
    #: computes: not part of ``as_dict`` (``solve`` uses the ``executor`` it is given; ``optimize.run`` builds it).
    workers: int = 1
    #: Lagged Jacobian rows (module docstring); ``None``: every Jacobian is full.
    lagged: Lagged | None = None

    def __post_init__(self) -> None:
        if self.method not in METHODS:
            raise SettingsError(f"method is one of {', '.join(METHODS)}")
        for name in ("max_evaluations", "max_iterations", "workers"):
            value = getattr(self, name)
            if value is None and name == "max_iterations":
                continue
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise SettingsError(f"{name} must be a positive integer")
        for name in ("ftol", "xtol", "gtol", "diff_step"):
            if not _positive(getattr(self, name)):
                raise SettingsError(f"{name} must be a positive finite number")
        if self.method == "trf" and max(self.ftol, self.xtol, self.gtol) < sys.float_info.epsilon:
            raise SettingsError(f"ftol, xtol and gtol are all below machine epsilon ({sys.float_info.epsilon:.3g}), which "
                                "turns every convergence test of trf off: raise at least one", "tolerances")
        if self.difference not in DIFFERENCES:
            raise SettingsError(f"difference is one of {', '.join(DIFFERENCES)}")
        if self.x_scale not in X_SCALES:
            raise SettingsError(f"x_scale is one of {', '.join(X_SCALES)}")
        if self.lagged is not None and not isinstance(self.lagged, Lagged):
            raise SettingsError("lagged is a Lagged(sources, refresh_every)")

    def as_dict(self) -> dict[str, Any]:
        out = {"method": self.method, "max_evaluations": self.max_evaluations, "max_iterations": self.max_iterations,
               "ftol": self.ftol, "xtol": self.xtol, "gtol": self.gtol, "diff_step": self.diff_step,
               "difference": self.difference, "x_scale": self.x_scale}
        if self.lagged is not None:
            out["lagged"] = self.lagged.as_dict()
        return out


def lag_refusal(problem: Any, settings: Settings) -> str | None:
    """Why ``settings.lagged`` cannot run on ``problem`` (``None`` when it can, or without it): a kind no objective or
    constraint reads, under ``slsqp`` a kind an objective reads, under ``trf`` every residual row lagged."""
    if settings.lagged is None:
        return None
    kinds = problem.source_kinds()
    lagged = settings.lagged.sources
    unused = [kind for kind in lagged if kind not in kinds]
    if unused:
        return f"no objective or constraint reads {', '.join(unused)}: there is no row to lag"
    if settings.method == "slsqp":
        read = [kind for kind in lagged if kind in kinds[:len(problem.objectives)]]
        if read:
            return (f"an objective reads {', '.join(read)}: slsqp's objective gradient is one row over every objective, "
                    "so only constraint sources can be lagged (or use trf)")
    elif all(kind in lagged for kind in kinds):
        return "every residual row would be lagged: keep at least one source kind fresh"
    return None


def _lag_masks(problem: Any, settings: Settings) -> dict[str, list[bool]]:
    """Per values function of the method, which of its rows are lagged."""
    assert settings.lagged is not None
    lagged = [kind in settings.lagged.sources for kind in problem.source_kinds()]
    if settings.method == "trf":
        return {"residuals": lagged}
    # SLSQP differentiates the complete scalar objective, including any development term, in one row.
    first_constraint = len(lagged) - len(problem.constraints)
    return {"objective": [False], "constraint": lagged[first_constraint:]}


class BudgetExhausted(Exception):
    """The next physical evaluation would exceed ``max_evaluations``."""


@dataclass
class EvaluationRecord:
    """One physical evaluation: ``index`` (0-based, in order), ``x`` (by name), ``role``, the adapter's result, the
    wall time of the call and ``lagged``: the source kinds it did not compute (a lagged probe; empty when full)."""

    index: int
    x: dict[str, float]
    role: str
    result: Any
    seconds: float
    lagged: tuple[str, ...] = ()


@dataclass
class SolveOutcome:
    """What :func:`solve` did: ``reason`` (``TERMINATIONS``), the solver's ``message`` and ``status``, its last point
    (``solver_x``, by name; ``None`` when it stopped before returning one), ``iterations`` (``trf``: Jacobian
    evaluations, one per iteration; ``slsqp``: ``nit``; ``None`` when it stopped before returning), ``solver_calls`` (function calls the solver made, cached
    ones included), the physical ``evaluations``, ``cache_hits``, wall ``seconds`` and ``parallel_seconds`` (the wall
    time spent on probe batches of the executor; 0 without one)."""

    method: str
    reason: str
    message: str
    status: int | None
    solver_x: dict[str, float] | None
    iterations: int | None
    solver_calls: int | None
    evaluations: list[EvaluationRecord] = field(default_factory=list)
    cache_hits: int = 0
    seconds: float = 0.0
    solver_record: EvaluationRecord | None = None
    parallel_seconds: float = 0.0
    #: With lagged rows: what the lag did (``_Lag.summary``); ``None`` without.
    lag: dict[str, Any] | None = None

    @property
    def converged(self) -> bool:
        return self.reason == "CONVERGED"


Recorder = Callable[[EvaluationRecord], None]


class Evaluator:
    """Adapter evaluations by exact candidate vector: cached, counted, recorded and capped (module docstring).

    ``executor``: evaluates candidates elsewhere for :meth:`prefetch`, an object with
    ``map([(position, x), ...]) -> [(CandidateResult, seconds), ...]`` (replies in the order given; ``position`` is the
    candidate's place in the prefetched list). A Ctrl-C during ``map`` raises a ``KeyboardInterrupt`` whose ``done``
    holds the reply of each candidate given, ``None`` where none arrived. ``None``: every evaluation runs here."""

    def __init__(self, adapter: Any, max_evaluations: int, recorder: Recorder | None = None,
                 clock: Callable[[], float] = time.perf_counter, executor: Any = None) -> None:
        self.adapter = adapter
        self.max_evaluations = max_evaluations
        self.recorder = recorder
        self.clock = clock
        self.executor = executor
        self.records: list[EvaluationRecord] = []
        self.cache: dict[tuple[float, ...], EvaluationRecord] = {}
        self.cache_hits = 0
        self.parallel_seconds = 0.0
        self._fresh: set[tuple[float, ...]] = set()  # prefetched for the calls that follow: their first call is no hit

    def cached(self, key: tuple[float, ...], skip: Sequence[str] = ()) -> bool:
        """Whether the cache answers a request for ``key`` that may leave out the kinds in ``skip``: a full record
        answers every request, a partial one only a request that skips at least what it skipped."""
        record = self.cache.get(key)
        return record is not None and (not record.lagged or set(record.lagged) <= set(skip))

    def __call__(self, x: Sequence[float], role: str, skip: Sequence[str] = ()) -> Any:
        """The result of ``x``; ``skip``: source kinds this request does not need (a lagged probe; ``()``: full)."""
        key = tuple(float(v) for v in x)
        if self.cached(key, skip):
            if key in self._fresh:  # prefetched for exactly this call: a serial run evaluates it here, not a repeat
                self._fresh.discard(key)
            else:
                self.cache_hits += 1
            return self.cache[key].result
        if len(self.records) >= self.max_evaluations:
            raise BudgetExhausted(f"max_evaluations {self.max_evaluations} reached")
        started = self.clock()
        result = self.adapter.evaluate(list(key), skip=tuple(skip)) if skip else self.adapter.evaluate(list(key))
        self._store(key, role, result, self.clock() - started)
        return result

    def _store(self, key: tuple[float, ...], role: str, result: Any, seconds: float) -> None:
        record = EvaluationRecord(index=len(self.records), x=self.adapter.mapping(key), role=role, result=result,
                                  seconds=seconds, lagged=tuple(getattr(result, "lagged", None) or ()))
        self.records.append(record)
        self.cache[key] = record  # a full evaluation replaces a partial one of the same candidate
        if self.recorder is not None:
            self.recorder(record)

    def prefetch(self, xs: Sequence[Sequence[float]], role: str, skip: Sequence[str] = ()) -> None:
        """Evaluate on the executor the candidates the next calls will ask for, given in that order: those not cached
        and not repeated, as many as the budget allows (up to the first that does not fit). They are recorded and
        cached in that order; the calls that follow find each of them once without counting a hit, and settle
        repeats, the budget stop and the rest exactly as without an executor. ``skip``: as for the calls (the
        executor leaves those kinds out too). Without an executor it does nothing."""
        if self.executor is None:
            return
        self._fresh.clear()
        todo: list[tuple[int, tuple[float, ...]]] = []
        pending: set[tuple[float, ...]] = set()
        for position, x in enumerate(xs):
            key = tuple(float(v) for v in x)
            if self.cached(key, skip) or key in pending:
                continue
            if len(self.records) + len(todo) >= self.max_evaluations:
                break
            pending.add(key)
            todo.append((position, key))
        if not todo:
            return
        started = self.clock()
        batch = [(position, list(key)) for position, key in todo]
        try:
            replies = self.executor.map(batch, skip=tuple(skip)) if skip else self.executor.map(batch)
        except KeyboardInterrupt as stop:  # keep the evaluations that finished before the first one that did not
            for (_, key), reply in zip(todo, getattr(stop, "done", None) or []):
                if reply is None:
                    break
                self._store(key, role, *reply)
            raise
        finally:
            self.parallel_seconds += self.clock() - started
        for (_, key), (result, seconds) in zip(todo, replies):
            self._store(key, role, result, seconds)
            self._fresh.add(key)


def objective_value(result: Any) -> float:
    """The score SLSQP minimizes: the adapter's ``objective``, or for an invalid candidate the sum of its squared
    residuals (finite penalties)."""
    if result.valid and result.objective is not None:
        return float(result.objective)
    return float(sum(r * r for r in result.residuals if r is not None))


def margins(result: Any, count: int, invalid_residual: float) -> list[float]:
    """The constraint margins of a candidate in declaration order (``-invalid_residual`` each when invalid; NaN for a
    constraint a partial evaluation skipped, whose Jacobian row is a lagged one)."""
    if not result.valid or len(result.constraints) != count:
        return [-float(invalid_residual)] * count
    return [math.nan if c["margin"] is None else float(c["margin"]) for c in result.constraints]


def best(records: Sequence[EvaluationRecord]) -> EvaluationRecord | None:
    """The feasible full evaluation with the smallest objective (earliest on a tie); ``None`` when none is feasible."""
    feasible = [r for r in records if not r.lagged and r.result.valid and r.result.feasible is True]
    if not feasible:
        return None
    return min(feasible, key=lambda r: (objective_value(r.result), r.index))


def closest(records: Sequence[EvaluationRecord]) -> EvaluationRecord | None:
    """The valid full evaluation nearest to feasible: the smallest sum of squared constraint violations (``residuals``
    past the objectives), then the smallest objective, then the earliest; ``None`` when none is valid."""
    valid = [r for r in records if not r.lagged and r.result.valid]
    if not valid:
        return None

    def violation(record: EvaluationRecord) -> float:
        count = len(record.result.constraints)
        tail = record.result.residuals[len(record.result.residuals) - count:] if count else []
        return float(sum(v * v for v in tail))

    return min(valid, key=lambda r: (violation(r), objective_value(r.result), r.index))


class _Space:
    """Scaled coordinates ``z = (x - start) / scale`` within the bounds."""

    def __init__(self, start: Sequence[float], scales: Sequence[float], bounds: Sequence[tuple[float, float]]):
        self.start, self.scales = [float(v) for v in start], [float(s) for s in scales]
        self.low = [(lo - x0) / s for (lo, _), x0, s in zip(bounds, self.start, self.scales)]
        self.high = [(hi - x0) / s for (_, hi), x0, s in zip(bounds, self.start, self.scales)]
        self.bounds = [tuple(b) for b in bounds]

    def x(self, z: Sequence[float]) -> list[float]:
        """The candidate of ``z``, clipped to the bounds (a solver may round past them)."""
        out = []
        for zi, x0, s, (lo, hi) in zip(z, self.start, self.scales, self.bounds):
            out.append(min(max(x0 + s * float(zi), lo), hi))
        return out


def _probes(z: Sequence[float], space: _Space, step: float, difference: str) -> list[tuple[list[float], list[float], float]]:
    """Per variable: ``(z_plus, z_minus, h)`` of a difference quotient, one-sided where a probe leaves the bounds and
    from bound to bound where a step fits on neither side. ``h`` is the displacement of the two probes."""
    out = []
    for i, zi in enumerate(z):
        up, down = list(map(float, z)), list(map(float, z))
        if difference == "central" and zi - step >= space.low[i] and zi + step <= space.high[i]:
            up[i], down[i] = zi + step, zi - step
            out.append((up, down, 2.0 * step))
        elif zi + step <= space.high[i]:
            up[i] = zi + step
            out.append((up, down, step))
        elif zi - step >= space.low[i]:
            down[i] = zi - step
            out.append((up, down, step))
        else:
            up[i], down[i] = space.high[i], space.low[i]
            out.append((up, down, space.high[i] - space.low[i]))
    return out


class _Lag:
    """The lag state of one search (module docstring, "Lagged rows"): which Jacobian is full, the rows of the last
    full one per values function (``masks``: which rows of each are lagged) and what the lag did."""

    def __init__(self, lagged: Lagged, masks: dict[str, list[bool]]) -> None:
        self.sources, self.every, self.masks = lagged.sources, lagged.refresh_every, masks
        self.point: tuple[float, ...] | None = None
        self.count = 0  # Jacobians begun
        self.last_full: int | None = None
        self.full = True
        self.force = False  # the next Jacobian is full (a confirmation)
        self.off = False  # every Jacobian is full from now on (a second confirmation)
        self.rows: dict[str, list[list[float]]] = {}
        self.log: list[dict[str, Any]] = []
        self.deciding: bool | None = None  # whether the Jacobian the solver's last stop rests on was full
        self.lagged_rows = 0
        self.confirmations = 0

    def begin(self, z: Sequence[float], name: str) -> bool:
        """Whether the Jacobian of ``name`` at ``z`` is full. A new point (or a forced refresh) begins Jacobian number
        ``count``; the same point keeps the decision (SLSQP forms the objective and constraint Jacobians at one
        point). A values function without stored rows is full."""
        key = tuple(float(v) for v in z)
        if key != self.point or self.force:
            index = self.count
            self.count += 1
            self.point = key
            forced = self.force
            self.full = self.off or forced or self.last_full is None or index - self.last_full >= self.every
            self.force = False
            if self.full:
                self.last_full = index
            assert self.last_full is not None
            entry: dict[str, Any] = {"jacobian": index, "full": self.full, "age": index - self.last_full}
            if forced:
                entry["confirmation"] = True
            self.log.append(entry)
        if not self.full and any(self.masks.get(name, ())) and name not in self.rows:
            self.full = True
            self.last_full = self.log[-1]["jacobian"]
            self.log[-1].update(full=True, age=0)
        return self.full

    def apply(self, name: str, jacobian: list[list[float]], full: bool) -> None:
        """Keep the lagged rows of a full Jacobian; put them into a lagged one."""
        mask = self.masks.get(name) or []
        rows = [i for i, lagged in enumerate(mask) if lagged]
        if not rows:
            return
        if full:
            self.rows[name] = [list(jacobian[i]) for i in rows]
            return
        for i, row in zip(rows, self.rows[name]):
            jacobian[i] = list(row)
        self.lagged_rows += len(rows)

    def settle(self, back: int) -> bool:
        """Record and return whether the Jacobian the solver's stop rests on was full: the last one begun, or with
        ``back`` 1 the one before it (``trf`` after an ``ftol``/``xtol`` stop on an accepted step, which forms the
        Jacobian at the new point before it stops)."""
        entry = self.log[-1 - back] if len(self.log) > back else (self.log[-1] if self.log else None)
        self.deciding = True if entry is None else bool(entry["full"])
        return self.deciding

    def confirm(self) -> None:
        """The solver converged on a lagged Jacobian: its next Jacobian is full; from the second confirmation on,
        every Jacobian is."""
        self.confirmations += 1
        self.force = True
        self.off = self.confirmations > 1

    def summary(self, records: Sequence[EvaluationRecord]) -> dict[str, Any]:
        full = sum(1 for entry in self.log if entry["full"])
        return {"sources": list(self.sources), "refresh_every": self.every, "jacobians": len(self.log),
                "full_jacobians": full, "lagged_jacobians": len(self.log) - full, "lagged_rows": self.lagged_rows,
                "lagged_evaluations": sum(1 for r in records if r.lagged), "confirmations": self.confirmations,
                "last_jacobian_lagged": (not self.deciding if self.deciding is not None
                                         else bool(self.log) and not self.log[-1]["full"]),
                "log": list(self.log)}


def _jacobian(values: Callable[..., list[float]], z: Sequence[float], space: _Space,
              settings: Settings, prefetch: Callable[..., None] | None = None, lag: _Lag | None = None,
              name: str = "residuals") -> list[list[float]]:
    """Finite-difference Jacobian ``d values / d z`` (rows: values, columns: variables). ``prefetch`` first receives
    the probe candidates in the order the loop asks for them (``up0, down0, up1, down1, ...``). With ``lag``, a lagged
    Jacobian's probes skip the lagged source kinds and its lagged rows are those of the last full Jacobian."""
    full = lag is None or lag.begin(z, name)
    skip: tuple[str, ...] = () if full or lag is None else lag.sources
    probes = _probes(z, space, settings.diff_step, settings.difference)
    if prefetch is not None:
        xs = [space.x(v) for up, down, _ in probes for v in (up, down)]
        prefetch(xs, "jacobian", skip) if skip else prefetch(xs, "jacobian")
    columns = []
    for up, down, h in probes:
        if skip:
            plus, minus = values(up, "jacobian", skip), values(down, "jacobian", skip)
        else:
            plus, minus = values(up, "jacobian"), values(down, "jacobian")
        columns.append([(p - m) / h for p, m in zip(plus, minus)])
    rows = len(columns[0]) if columns else 0
    jacobian = [[columns[j][i] for j in range(len(columns))] for i in range(rows)]
    if lag is not None:
        lag.apply(name, jacobian, full)
    return jacobian


def solve(adapter: Any, settings: Settings, recorder: Recorder | None = None, executor: Any = None) -> SolveOutcome:
    """Run ``settings.method`` from the adapter's nominal point (module docstring). Never raises for a candidate; a
    budget stop, an iteration cap, a solver failure and Ctrl-C are stopping reasons of the outcome. ``executor``:
    evaluates the probes of each Jacobian elsewhere (:class:`Evaluator`); ``None`` keeps every evaluation here."""
    problem = adapter.problem
    if settings.method == "trf" and problem.aggregation != "sum_squares":
        raise SettingsError("trf solves the residuals' sum of squares: it needs aggregation sum_squares "
                            "(dls_compatible); use slsqp for sum_abs or max_abs")
    if not problem.variables:
        raise SettingsError("a search needs at least one variable")
    refusal = lag_refusal(problem, settings)
    if refusal is not None:
        raise SettingsError(f"lagged: {refusal}")
    lag = None if settings.lagged is None else _Lag(settings.lagged, _lag_masks(problem, settings))
    nominal = adapter.vector(adapter.nominal())
    space = _Space(nominal, adapter.scales(), adapter.bounds())
    evaluator = Evaluator(adapter, settings.max_evaluations, recorder, executor=executor)
    started = time.perf_counter()
    z0 = [0.0] * len(nominal)
    outcome = SolveOutcome(method=settings.method, reason="SOLVER_STOPPED", message="", status=None, solver_x=None,
                           iterations=None, solver_calls=None)
    try:
        evaluator(space.x(z0), "start")
        if settings.method == "trf":
            _trf(evaluator, space, settings, outcome, lag)
        else:
            _slsqp(evaluator, space, settings, outcome, len(problem.constraints), problem.invalid_residual, lag)
    except BudgetExhausted as exc:
        outcome.reason, outcome.message = "BUDGET_EXHAUSTED", str(exc)
    except KeyboardInterrupt:
        outcome.reason, outcome.message = "INTERRUPTED", "interrupted (Ctrl-C)"
    if lag is not None:
        outcome.lag = lag.summary(evaluator.records)
    outcome.evaluations = evaluator.records
    outcome.cache_hits = evaluator.cache_hits
    outcome.parallel_seconds = evaluator.parallel_seconds
    outcome.seconds = time.perf_counter() - started
    return outcome


#: A solver's last point counts as on a constraint when every margin (in constraint scales) is at least minus this:
#: SLSQP meets a binding nonlinear constraint only to rounding (margins of -1e-13 to -1e-10 are usual).
FEASIBILITY_TOLERANCE = 1e-6


def _within_tolerance(result: Any) -> bool:
    """Feasible, or violating no more than ``FEASIBILITY_TOLERANCE`` and for no other reason (lost rays, ...)."""
    if not result.valid:
        return False
    if result.feasible is True:
        return True
    reasons = list(getattr(result, "infeasible", None) or [])
    margins = [c.get("margin") for c in result.constraints]
    return (reasons == ["CONSTRAINT_VIOLATED"] and all(m is not None for m in margins)
            and all(c.get("satisfied") is not None for c in result.constraints)
            and min(float(m) for m in margins) >= -FEASIBILITY_TOLERANCE)


def _final_point(evaluator: Evaluator, space: _Space, z: Sequence[float], outcome: SolveOutcome) -> None:
    """Record the evaluation at the solver's last point; a convergence there that is not feasible, even within
    ``FEASIBILITY_TOLERANCE``, is ``CONVERGED_INFEASIBLE`` (trf treats constraints as quadratic penalties, so with an
    active constraint it converges just outside it)."""
    key = tuple(float(v) for v in space.x(z))
    if not evaluator.cached(key):
        evaluator(key, "step")  # normally cached: both solvers evaluate the point they return (in full)
    outcome.solver_record = evaluator.cache[key]
    if outcome.reason == "CONVERGED" and not _within_tolerance(outcome.solver_record.result):
        outcome.reason = "CONVERGED_INFEASIBLE"
        outcome.message = (f"{outcome.message} The solver's last point is not feasible; the best candidate is the "
                           "best feasible evaluation, not the solver's optimum.").strip()


def _legs(run_leg: Callable[[Any, int | None], tuple[Any, bool, int, int, int]], start: Any, settings: Settings,
          lag: _Lag | None) -> tuple[Any, bool, int, int, str]:
    """Run the solver (``run_leg(z0, cap) -> (res, converged, iterations, used, back)``) and, while it converges on a
    lagged Jacobian, again from its last point with a full Jacobian (``_Lag.confirm``); without a lag, one leg.
    ``used`` is what the leg spent of ``max_iterations`` in the cap's own unit (``trf`` ``nfev``, ``slsqp`` ``nit``);
    ``back``: which Jacobian the stop rests on (``_Lag.settle``). Returns the last leg's result, whether it converged,
    the iterations and the ``used`` of every leg and a note for the solver message (empty unless a convergence could
    not be confirmed)."""
    iterations = used = 0
    z = start
    while True:  # at most three legs: from the second confirmation on, every Jacobian is full
        cap = None if settings.max_iterations is None else settings.max_iterations - used
        res, converged, leg_iterations, leg_used, back = run_leg(z, cap)
        iterations, used = iterations + leg_iterations, used + leg_used
        if lag is None or lag.settle(back) or not converged:
            return res, converged, iterations, used, ""
        if settings.max_iterations is not None and used >= settings.max_iterations:
            return res, False, iterations, used, (" The solver converged on lagged Jacobian rows and the iteration cap "
                                                  "left no room to confirm it on a full Jacobian.")
        lag.confirm()
        z = res.x


def _trf(evaluator: Evaluator, space: _Space, settings: Settings, outcome: SolveOutcome,
         lag: _Lag | None = None) -> None:
    import numpy as np
    from scipy.optimize import least_squares

    def residuals(z: Sequence[float], role: str = "step", skip: Sequence[str] = ()) -> list[float]:
        return [math.nan if r is None else float(r) for r in evaluator(space.x(z), role, skip).residuals]

    def jacobian(z: Sequence[float]) -> Any:
        return np.asarray(_jacobian(residuals, z, space, settings, evaluator.prefetch, lag), dtype=float)

    def leg(z0: Any, cap: int | None) -> tuple[Any, bool, int, int, int]:
        begun = [0]  # Jacobians begun when the solver last asked for its residuals

        def fun(z: Any) -> Any:
            begun[0] = 0 if lag is None else lag.count
            return np.asarray(residuals(z), dtype=float)

        res = least_squares(fun, z0, jac=jacobian, bounds=(np.asarray(space.low), np.asarray(space.high)),
                            method="trf", x_scale=1.0 if settings.x_scale == "variables" else "jac",
                            ftol=settings.ftol, xtol=settings.xtol, gtol=settings.gtol, max_nfev=cap)
        # An ftol/xtol stop (status 2-4) is tested on the step the previous Jacobian gave; when that step was
        # accepted, SciPy forms the Jacobian at the new point (after the last residuals) before it stops. A gtol stop
        # (status 1) is tested on the last Jacobian.
        back = int(lag is not None and res.status in (2, 3, 4) and lag.count > begun[0])
        return res, res.status > 0, int(res.njev or 0), int(res.nfev), back

    res, converged, iterations, calls, note = _legs(leg, np.zeros(len(space.start)), settings, lag)
    outcome.status, outcome.message = int(res.status), str(res.message) + note
    outcome.solver_x = evaluator.adapter.mapping(space.x(res.x))
    outcome.iterations, outcome.solver_calls = iterations, calls
    outcome.reason = "CONVERGED" if converged else ("ITERATION_LIMIT" if res.status == 0 or note else "SOLVER_STOPPED")
    _final_point(evaluator, space, res.x, outcome)


def _slsqp(evaluator: Evaluator, space: _Space, settings: Settings, outcome: SolveOutcome, count: int,
           invalid_residual: float, lag: _Lag | None = None) -> None:
    import numpy as np
    from scipy.optimize import Bounds, minimize

    calls = [0]

    def objective(z: Sequence[float], role: str = "step", skip: Sequence[str] = ()) -> list[float]:
        calls[0] += role == "step"
        return [objective_value(evaluator(space.x(z), role, skip))]

    def constraint(z: Sequence[float], role: str = "step", skip: Sequence[str] = ()) -> list[float]:
        return margins(evaluator(space.x(z), role, skip), count, invalid_residual)

    constraints = []
    if count:
        constraints.append({"type": "ineq", "fun": lambda z: np.asarray(constraint(z), dtype=float),
                            "jac": lambda z: np.asarray(_jacobian(constraint, z, space, settings,
                                                                  evaluator.prefetch, lag, "constraint"),
                                                        dtype=float)})

    def leg(z0: Any, cap: int | None) -> tuple[Any, bool, int, int, int]:
        options: dict[str, Any] = {"ftol": settings.ftol}
        if cap is not None:
            options["maxiter"] = cap
        res = minimize(lambda z: objective(z)[0], z0, method="SLSQP",
                       jac=lambda z: np.asarray(_jacobian(objective, z, space, settings, evaluator.prefetch, lag,
                                                          "objective")[0], dtype=float),
                       bounds=Bounds(np.asarray(space.low), np.asarray(space.high)), constraints=constraints,
                       options=options)
        # max_iterations is SLSQP's maxiter: a leg uses its iterations. SLSQP tests convergence on the gradients at
        # its last point (it forms them before it stops), which is the last Jacobian begun.
        nit = int(getattr(res, "nit", 0) or 0)
        return res, res.status == 0, nit, nit, 0

    res, converged, iterations, _, note = _legs(leg, np.zeros(len(space.start)), settings, lag)
    outcome.status, outcome.message = int(res.status), str(res.message) + note
    outcome.solver_x = evaluator.adapter.mapping(space.x(res.x))
    outcome.iterations, outcome.solver_calls = iterations, calls[0]
    outcome.reason = "CONVERGED" if converged else ("ITERATION_LIMIT" if res.status == 9 or note else "SOLVER_STOPPED")
    _final_point(evaluator, space, res.x, outcome)


__all__ = ["BudgetExhausted", "DIFFERENCES", "EvaluationRecord", "Evaluator", "FEASIBILITY_TOLERANCE", "Lagged",
           "METHODS", "ROLES", "Settings", "SettingsError", "SolveOutcome", "TERMINATIONS", "X_SCALES", "best", "closest",
           "lag_refusal", "margins", "objective_value", "solve"]
