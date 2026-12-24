"""Warm worker processes for the finite-difference probes of one optimize run (``optimize --workers N``).

:class:`ProbePool` is the ``executor`` of :func:`os_optics_kit.study.solvers.solve`: ``map`` evaluates the probes of
one Jacobian concurrently and returns their results in the order given; the solver records them in that order
(``solvers.Evaluator.prefetch``), so the history does not depend on the worker count.

* **Workers.** The pool reuses the process pool of ``schedulers.ProcessScheduler``: spawned processes with one
  numerical-library thread each, the Engine imported once, ``(function, job)`` messages over a pipe, Ctrl-C ignored in
  the workers. Each worker builds the run's ``Problem``, ``Adapter`` and Engine session once, on its first probe, from
  the run's ``spec.json`` and keeps them for the whole run. Only the candidate vector goes to a worker (with the path
  of ``spec.json``, the problem's digest, the ``module:name`` of the caller's session factory, edit and paraxial
  functions and, for a lagged probe, the source kinds it leaves out); the fields of the ``CandidateResult`` come back, pickled, so every number arrives bit for bit.
* **Locality.** The probe at position ``p`` of a Jacobian's probe list (``up0, down0, up1, ...``) runs on worker slot
  ``p mod W`` on every Jacobian, so a worker's Engine session sees the same variable's probes each time.
* **Identity.** A worker whose ``spec.json`` gives a problem with another digest than the calling process's refuses to
  evaluate (``PROBE_POOL_MISMATCH``); a worker that cannot build its problem or session stops the run
  (``PROBE_POOL_FAILED``). Neither falls back silently.
* **Lost workers.** ``Adapter.evaluate`` never raises for a candidate, so a worker that dies or raises failed for
  another reason (killed, out of memory). Its probe, and the probes still queued for its slot, are evaluated by the
  calling process with its own adapter (``fallback``), which gives the same result; ``report()["fallbacks"]`` counts
  them. The slot is started again for the next Jacobian, at most ``W`` times per run in all.
* **Ctrl-C.** A ``KeyboardInterrupt`` in ``map`` terminates the busy workers and raises :class:`ProbeInterrupted`
  with the replies that arrived; ``close()`` (also on ``with`` exit) stops every worker. Workers are daemon processes
  and exit when the calling process's pipe closes.

A script that runs an optimization with workers must guard its entry point with ``if __name__ == "__main__":``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any, Callable, Sequence

from .. import workflow_common as wc
from . import schedulers

#: Imported by every worker before its first probe (the scheduler's modules and the optimize stack).
WARM_MODULES = (*schedulers.WARM_MODULES, "os_optics_kit.optimize", "os_optics_kit.study.evaluation_adapter",
                "os_optics_kit.study.probe_pool")
#: Keys of ``refs``: the caller's functions a worker loads by ``module:name``.
REF_KEYS = ("session_factory", "edit", "paraxial")

_STATE: dict[str, Any] = {}  # the worker's run: its key, Adapter and timings (one run per worker process)


class ProbeInterrupted(KeyboardInterrupt):
    """Ctrl-C during :meth:`ProbePool.map`: ``done`` holds ``(CandidateResult, seconds)`` per probe given, in order,
    and ``None`` where no reply arrived."""

    def __init__(self, done: list[Any]) -> None:
        super().__init__("interrupted (Ctrl-C)")
        self.done = done


class ProbePoolMismatch(Exception):
    """Raised in a worker whose ``spec.json`` gives another problem than the calling process's."""


class ProbePoolFailed(Exception):
    """Raised in a worker that cannot build its problem, adapter or session."""


def slot_queues(positions: Sequence[int], workers: int) -> list[list[int]]:
    """Per worker slot, the indices (into ``positions``) of the probes it evaluates, in order: position ``p`` goes to
    slot ``p mod workers`` whatever was dropped before (cached probes), so a slot sees the same probes every time."""
    queues: list[list[int]] = [[] for _ in range(workers)]
    for i, position in enumerate(positions):
        queues[int(position) % workers].append(i)
    return queues


def problem_digest(problem: Any) -> str:
    """SHA-256 of the problem's fields (Project, variables, objectives, constraints and rules) as canonical JSON."""
    text = json.dumps(dataclasses.asdict(problem), sort_keys=True, ensure_ascii=True, default=repr)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def reference(function: Any, what: str) -> str | None:
    """``"module:name"`` of a caller's function a worker can import (``None`` stays ``None``); ``BAD_ARGUMENT`` for a
    function without one (a closure, a lambda, a bound method, an object)."""
    from . import evaluators

    if function is None:
        return None
    name = evaluators.evaluator_name(function)
    if name is None:
        raise wc.WorkflowError("BAD_ARGUMENT", f"workers > 1 evaluate in other processes: {what} must be a module-level "
                               "function or class they can import (module:name), not a closure, lambda, bound method "
                               "or object", argument=what)
    try:
        evaluators.load_evaluator(name)
    except wc.WorkflowError as exc:
        raise wc.WorkflowError("BAD_ARGUMENT", f"{what}: {exc}", argument=what) from None
    return name


def _build(job: dict[str, Any]) -> None:
    """Worker: the run's Problem from ``spec.json``, checked against the caller's digest, its Adapter and session."""
    from .. import optimize
    from . import evaluation_adapter as ea, evaluators

    started = time.perf_counter()
    refs = job["refs"]
    try:
        loaded_refs = {key: evaluators.load_evaluator(refs[key]) if refs.get(key) else None for key in REF_KEYS}
        loaded = optimize.load_spec(job["spec"], edit=loaded_refs["edit"])
    except Exception as exc:  # noqa: BLE001 - reported to the calling process, which stops the run
        raise ProbePoolFailed(f"cannot load {job['spec']}: {type(exc).__name__}: {exc}") from None
    digest = problem_digest(loaded["problem"])
    if digest != job["digest"]:
        raise ProbePoolMismatch(f"{job['spec']} gives problem {digest[:12]}, the calling process has "
                                f"{job['digest'][:12]}")
    try:
        factory = loaded_refs["session_factory"]
        if factory is None:
            from os_optics.local import EvaluationSession

            def factory():
                return EvaluationSession(pattern_dir=Path(job["spec"]).parent)
        options = {key: loaded_refs[key] for key in ("edit", "paraxial") if loaded_refs[key] is not None}
        adapter = ea.Adapter(loaded["problem"], session=factory(), **options)
    except Exception as exc:  # noqa: BLE001
        raise ProbePoolFailed(f"cannot start the session: {type(exc).__name__}: {exc}") from None
    _STATE.clear()
    _STATE.update(key=(job["spec"], job["digest"]), adapter=adapter, init_s=time.perf_counter() - started)


def evaluate_probe(job: dict[str, Any]) -> dict[str, Any]:
    """Worker: evaluate ``job["x"]`` with the run's Adapter (built on the first probe), leaving out the source kinds of
    ``job["skip"]`` (a lagged probe); the result's fields, the evaluation's seconds and, on the worker's first probe,
    its build time ``init_s``."""
    first = _STATE.get("key") != (job["spec"], job["digest"])
    if first:
        _build(job)
    started = time.perf_counter()
    skip = tuple(job.get("skip") or ())
    result = _STATE["adapter"].evaluate(list(job["x"]), skip=skip) if skip else _STATE["adapter"].evaluate(list(job["x"]))
    return {"fields": dict(vars(result)), "seconds": time.perf_counter() - started,
            "init_s": _STATE["init_s"] if first else None, "pid": os.getpid()}


class ProbePool(schedulers.ProcessScheduler):
    """``workers`` warm processes evaluating the candidates of one optimize run (module docstring).

    ``spec_path``: the run's ``spec.json``; ``digest``: :func:`problem_digest` of the calling process's problem;
    ``refs``: ``module:name`` (or ``None``) of ``session_factory``, ``edit`` and ``paraxial`` (:func:`reference`);
    ``fallback``: ``(x, *, skip=()) -> CandidateResult`` in the calling process (its Adapter's ``evaluate``), used for
    the probes of a lost worker. Uses the private pool methods of ``ProcessScheduler`` (``_spawn``, ``_collect``, ``_retire``)."""

    name = "probe-pool"

    def __init__(self, workers: int, spec_path: str | Path, *, digest: str, refs: dict[str, str | None] | None = None,
                 fallback: Callable[..., Any], blas_threads: int = 1) -> None:
        super().__init__(workers, blas_threads=blas_threads, warm=WARM_MODULES)
        self.spec_path = str(Path(spec_path).resolve())
        self.digest = digest
        self.refs = {key: (refs or {}).get(key) for key in REF_KEYS}
        self.fallback = fallback
        self.slots: list[Any] = [None] * workers
        self.start_seconds: float | None = None
        self.respawns = 0
        self.fallbacks = 0
        self.batches: list[dict[str, Any]] = []
        self._detail: dict[int, dict[str, Any]] = {}  # by spawn number
        self._initial: list[int] = []  # spawn numbers of the workers start() spawned

    # ---------------------------------------------------------------------------------------- workers
    def start(self) -> None:
        """Spawn every worker without waiting for it (they import the Engine while the caller evaluates the start)."""
        self._initial = [self._start_slot(slot).index for slot in range(self.workers)]

    def _start_slot(self, slot: int) -> Any:
        worker = self._spawn()
        self.slots[slot] = worker
        self._detail[worker.index] = {"slot": slot, "pid": worker.pid, "startup_s": None, "ready_s": None,
                                      "init_s": None, "first_evaluation_s": None, "problem": None}
        return worker

    def _usable(self, slot: int) -> Any:
        """The slot's live worker, started again when it was lost (at most ``workers`` times per run); else None."""
        worker = self.slots[slot]
        if worker is not None and worker in self._pool and worker.process.is_alive():
            return worker
        if worker is not None:
            self._retire(worker, terminate=True)
            self.slots[slot] = None
        if self.respawns >= self.workers:
            return None
        self.respawns += 1
        return self._start_slot(slot)

    def _note_ready(self) -> None:
        """Record when each worker was first seen ready (``_collect`` reads the ready message of busy workers; an
        idle one's is read here)."""
        for worker in self.slots:
            if worker is None or worker.ready or worker.job is not None or not schedulers._has_message(worker):
                continue
            try:
                message = worker.conn.recv()
            except (EOFError, OSError):
                continue
            if message[0] == "ready":
                worker.ready, worker.pid, worker.startup_s = True, message[1], message[2]
                self.startup.append({"worker": f"pid-{message[1]}", "startup_s": round(message[2], 3),
                                     "problem": message[3]})
        now = time.perf_counter()
        for worker in self.slots:
            if worker is None or not worker.ready:
                continue
            detail = self._detail[worker.index]
            if detail["ready_s"] is None:
                detail.update(pid=worker.pid, startup_s=worker.startup_s, ready_s=now - worker.spawned)
                found = next((s for s in self.startup if s["worker"] == f"pid-{worker.pid}"), None)
                detail["problem"] = None if found is None else found.get("problem")
        initial = [self._detail[index]["ready_s"] for index in self._initial]
        if self.start_seconds is None and initial and all(r is not None for r in initial):
            self.start_seconds = max(initial)

    # ---------------------------------------------------------------------------------------- map
    def map(self, probes: Sequence[tuple[int, Sequence[float]]], skip: Sequence[str] = ()) -> list[tuple[Any, float]]:
        """Evaluate ``[(position, x), ...]``; ``[(CandidateResult, seconds), ...]`` in the order given. The probe at
        ``position`` runs on slot ``position mod workers``. ``skip``: source kinds the probes leave out (lagged rows)."""
        from .evaluation_adapter import CandidateResult

        started = time.perf_counter()
        count = len(probes)
        replies: list[Any] = [None] * count
        queues = slot_queues([position for position, _ in probes], self.workers)
        local: list[int] = []  # probes of lost workers, evaluated here
        failed: list[tuple[int, dict[str, Any]]] = []

        def job(i: int) -> dict[str, Any]:
            return {"spec": self.spec_path, "digest": self.digest, "refs": self.refs,
                    "x": [float(v) for v in probes[i][1]], "skip": list(skip)}

        def send(slot: int) -> None:
            worker = self.slots[slot]
            i = queues[slot].pop(0)
            try:
                worker.conn.send((evaluate_probe, job(i)))
            except (OSError, ValueError):
                self._retire(worker, terminate=True)
                local.extend([i, *queues[slot]])
                queues[slot] = []
                return
            worker.job = i
            worker.job_started = time.monotonic() if worker.ready else None

        def on_result(i: int, value: Any, error: dict[str, Any] | None) -> None:
            if error is not None:
                failed.append((i, error))
                return
            if value["init_s"] is not None:  # the worker's first probe
                detail = next((d for d in self._detail.values() if d["pid"] == value["pid"]), None)
                if detail is not None:
                    detail.update(init_s=value["init_s"], first_evaluation_s=value["seconds"])
            replies[i] = (CandidateResult(**value["fields"]), value["seconds"])

        try:
            self._note_ready()
            for slot in range(self.workers):
                if queues[slot]:
                    if self._usable(slot) is None:
                        local.extend(queues[slot])
                        queues[slot] = []
                    else:
                        send(slot)
            while True:
                busy = [w for w in self.slots if w is not None and w.job is not None]
                if not busy:
                    break
                self._collect(busy, on_result)
                self._note_ready()
                for i, error in failed:  # a worker raised or died: this process evaluates the probe
                    self._refuse(error)
                    local.append(i)
                failed.clear()
                for slot, worker in enumerate(self.slots):
                    if worker is None or worker.job is not None or not queues[slot]:
                        continue
                    if worker in self._pool and worker.process.is_alive():
                        send(slot)
                    else:  # lost in this batch: its remaining probes run here; the slot starts again next batch
                        local.extend(queues[slot])
                        queues[slot] = []
            for i in sorted(local):
                begun = time.perf_counter()
                x = [float(v) for v in probes[i][1]]
                result = self.fallback(x, skip=tuple(skip)) if skip else self.fallback(x)
                replies[i] = (result, time.perf_counter() - begun)
                self.fallbacks += 1
            self._note_ready()
        except KeyboardInterrupt:
            self.cancel()
            for worker in self.slots:
                if worker is not None and worker.job is not None:
                    worker.job = None
                    self._retire(worker, terminate=True)
            raise ProbeInterrupted(list(replies)) from None
        self.batches.append({"probes": count, "seconds": time.perf_counter() - started})
        return replies

    def _refuse(self, error: dict[str, Any]) -> None:
        """Stop the run for a worker that could not build the run's problem (no silent fallback)."""
        message = str(error.get("message") or "")
        for name, code in ((ProbePoolMismatch.__name__, "PROBE_POOL_MISMATCH"),
                           (ProbePoolFailed.__name__, "PROBE_POOL_FAILED")):
            if message.startswith(name + ":"):
                raise wc.WorkflowError(code, f"a probe worker refused the run: {message[len(name) + 1:].strip()}",
                                       spec=self.spec_path)

    # ---------------------------------------------------------------------------------------- report
    def report(self) -> dict[str, Any]:
        """``counts.pool`` of ``result.json``: pool size, start-up (spawn until every first worker was seen ready),
        per-worker start-up / build / first evaluation, probe batches with their wall time, fallbacks, respawns."""

        def r(value: Any) -> Any:
            return None if value is None else round(float(value), 3)

        return {"workers": self.workers, "start_seconds": r(self.start_seconds),
                "batches": [{"probes": b["probes"], "seconds": r(b["seconds"])} for b in self.batches],
                "fallbacks": self.fallbacks, "respawns": self.respawns,
                "workers_detail": [{"slot": d["slot"], "startup_s": r(d["startup_s"]), "ready_s": r(d["ready_s"]),
                                    "init_s": r(d["init_s"]), "first_evaluation_s": r(d["first_evaluation_s"]),
                                    "problem": d["problem"]} for _, d in sorted(self._detail.items())]}


__all__ = ["ProbeInterrupted", "ProbePool", "ProbePoolFailed", "ProbePoolMismatch", "REF_KEYS", "WARM_MODULES",
           "evaluate_probe", "problem_digest", "reference", "slot_queues"]
