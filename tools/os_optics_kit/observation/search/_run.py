"""Budgeted observation jobs using the study schedulers and optional, atomic checkpoints."""

from __future__ import annotations

from contextlib import contextmanager
from itertools import chain
import os
from pathlib import Path
import threading
import time

from ... import workflow_common as wc
from ..._version import __version__
from ...study import evaluators, schedulers, store
from ...study.resources import ResourceBudget
from ._design import candidate_request, count
from ._metrics import check_keys, finite

SCHEMA = "os-optics-kit.observation-search/1"
METERS = {"max_traces": "traces", "max_samples": "samples", "max_storage_bytes": "storage_bytes"}


def _identity():
    """Disk checkpoints include the model, catalog and measurement implementation."""
    try:
        engine, catalog = wc.engine_identity(), wc.catalog_identity()
    except ImportError:
        engine = catalog = None
    package = Path(__file__).resolve().parents[1]
    algorithms = {f.relative_to(package).as_posix(): wc.sha256_file(f) for f in package.rglob("*.py")}
    return {"schema": SCHEMA, "kit": __version__, "implementation": wc.canonical_digest(algorithms),
            "engine": engine, "catalog": catalog}


@contextmanager
def checkpoints(directory, resume, runner):
    if directory is None:
        if resume:
            raise ValueError("resume needs a checkpoint directory")
        yield
        return
    folder = Path(directory)
    marker = folder / "search.json"
    if folder.exists() and any(folder.iterdir()) and not (
        resume and marker.is_file() and wc.read_json(marker) == {"schema": SCHEMA}
    ):
        raise ValueError("use a new directory or resume an existing observation search")
    runner.identity = _identity()
    runner.plan_key = wc.canonical_digest(runner.plan)
    plan_path = folder / "plans" / f"{runner.plan_key}.json"
    files = {path: wc.json_text(data) for path, data in ((marker, {"schema": SCHEMA}), (plan_path, runner.plan))
             if not path.exists()}
    size = sum(len(text.encode()) for text in files.values())
    if size > runner.remaining.get("max_storage_bytes", float("inf")) or runner.remaining.get("max_storage_bytes") == 0:
        runner.warnings.append("storage budget precludes writing checkpoints")
        runner.folder = folder if marker.is_file() else None
        yield
        return
    folder.mkdir(parents=True, exist_ok=True)
    with store.owned(folder):
        if not resume and marker.exists():
            raise ValueError("the observation search already exists")
        for path, text in files.items():
            store.write_text_atomic(path, text)
        runner.charge_storage(size)
        runner.folder, runner.writable = folder, True
        yield


def _job(job):
    """Worker entry point, also used in-process. Start the remaining wall clock after process startup."""
    from .. import evaluate

    request = job["request"]
    if job["deadline"] is not None:
        left = job["deadline"] - time.monotonic()
        if left <= 0:
            return {"execution": "budget", "reason": "time_limit_s reached before dispatch",
                    "cost": {field: 0 for field in METERS.values()}}
        budget = request.setdefault("budget", {})
        budget["time_limit_s"] = min(left, budget.get("time_limit_s", left))
    report = evaluate(request, cache_dir=job["cache_dir"], cancel=evaluators.cancel_requested)
    if not isinstance(report, dict):
        raise ValueError("an observation evaluator must return a report")
    return report


def _completed(report):
    currentness = (report.get("identity") or {}).get("currentness")
    if currentness == "unverified" and report.get("evidence") is not None:
        return False
    return report.get("execution") == "completed" and currentness != "historical"


def _external(request):
    if "run" in request or ("artifact" in request and not isinstance(request["artifact"], dict)):
        return True
    if "project" in request:
        if not isinstance(request["project"], dict):
            return True
        from .._plan import _cacheable
        return not _cacheable(request["project"])
    return False


class Runner:
    """Charge actual new work. Reserve shared trace and sample limits before handing work to workers."""

    def __init__(self, plan, cache_dir, workers, cancel, started):
        self.plan, self.cache_dir = plan, cache_dir
        self.folder: Path | None = None
        self.writable = False
        self.plan_key = None
        self._pending: dict[str, list[dict]] = {}
        self.budget = plan.get("budget", {})
        check_keys(self.budget, {"max_evaluations", "time_limit_s", *METERS}, "search budget")
        self.deadline = None
        for name, value in self.budget.items():
            if name == "time_limit_s":
                if not finite(value) or value < 0:
                    raise ValueError("time_limit_s must be non-negative and finite")
                self.deadline = started + value
            else:
                count(value, name, zero=True)
        self.cancel = getattr(cancel, "is_set", cancel)
        if self.cancel is not None and not callable(self.cancel):
            raise ValueError("cancel must be callable or have an is_set method")
        self.resources = ResourceBudget.resolve(count(workers, "workers"))
        if workers == 1 and cache_dir is None and plan.get("memory_cache", True):
            from .. import ObservationCache

            self.cache_dir = ObservationCache()
        if workers > 1 and cache_dir is not None and not isinstance(cache_dir, (str, os.PathLike)):
            raise ValueError("use a cache directory to share evidence across worker processes")
        self.pool = schedulers.make_scheduler(workers=workers, blas_threads=self.resources.blas_threads)
        self.identity = {}
        self.reports = {}
        self.rows = []
        self.stop = None
        self.used = {"evaluations": 0, "reused": 0, "evidence_hits": 0, "peak_cache_bytes": 0,
                     "unknown_cost": 0, **dict.fromkeys(METERS.values(), 0)}
        self.remaining = {name: self.budget[name] for name in METERS if name in self.budget}
        self.warnings = []

    def charge_storage(self, amount):
        self.used["storage_bytes"] += amount
        if "max_storage_bytes" in self.remaining:
            self.remaining["max_storage_bytes"] -= amount

    def stopped(self):
        if self.deadline is not None and time.monotonic() >= self.deadline:
            self.stop = "time_limit_s"
        elif self.pool.cancelled or (self.cancel is not None and self.cancel()):
            self.stop = "cancelled"
        return self.stop

    @contextmanager
    def watch(self):
        """Propagate an external cancellation even when all workers are busy."""
        if self.cancel is None and self.deadline is None:
            yield
            return
        done = threading.Event()

        def check():
            while not done.wait(0.05):
                if self.stopped() in ("time_limit_s", "cancelled"):
                    self.pool.cancel()
                    break

        watcher = threading.Thread(target=check, daemon=True)
        watcher.start()
        try:
            yield
        finally:
            done.set()
            watcher.join()

    def _saved(self, key):
        if key in self.reports:
            return self.reports[key]
        if self.folder is not None:
            path = self.folder / "samples" / f"{key}.json"
            if path.is_file():
                try:
                    data = wc.read_json(path)
                    if (data["key"] == key and data["digest"] == wc.canonical_digest([key, data["report"]])
                            and _completed(data["report"])):
                        self.reports[key] = data["report"]
                        return data["report"]
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    pass
                self.warnings.append(f"ignored invalid checkpoint {path.name}")
        return None

    def _finish(self, job, report, error):
        key = job["key"]
        rows = self._pending.pop(key)
        if error:
            state = "cancelled" if error["code"] in ("INTERRUPTED", "CANCELLED") else "error"
            report = {"execution": state, "reason": error["message"]}
        cost = report.get("cost") or {}
        self.used["evidence_hits"] += int(report.get("source") == "cache")
        self.used["peak_cache_bytes"] = max(self.used["peak_cache_bytes"], cost.get("cache_bytes") or 0)
        for meter, field in METERS.items():
            value = cost.get(field)
            if type(value) is int and value >= 0:
                self.used[field] += value
                if meter in self.remaining:
                    self.remaining[meter] += job["reserved"][meter] - value
        if not all(type(cost.get(k)) is int for k in METERS.values()):
            self.used["unknown_cost"] += 1
        for i, row in enumerate(rows):
            row.update(report=report, state=report.get("execution", "error"), reused=bool(i))
        self.used["reused"] += len(rows) - 1
        if _completed(report):
            self.reports[key] = report
        if self.writable and self.folder is not None:
            kind = "samples" if _completed(report) else "incomplete"
            document = {"key": key, "identity": self.identity, "updates": rows[0]["updates"],
                        "plan_key": self.plan_key, "report": report, "digest": wc.canonical_digest([key, report])}
            filename = key if kind == "samples" else wc.canonical_digest(document)
            content = wc.json_text(document)
            size = len(content.encode())
            if size <= self.remaining.get("max_storage_bytes", float("inf")):
                store.write_text_atomic(self.folder / kind / f"{filename}.json", content)
                self.charge_storage(size)
            else:
                self.warnings.append(f"storage budget skipped checkpoint for {rows[0]['id']}")

    def _jobs(self, proposals):
        for row in proposals:
            if self.stopped():
                return
            self.rows.append(row)
            if "state" in row:
                continue
            try:
                request = candidate_request(self.plan, row)
                external = _external(request)
                limits = request.get("budget", {})
                if not isinstance(limits, dict):
                    raise ValueError("the candidate budget must be an object")
                for meter in self.remaining:
                    if meter in limits:
                        count(limits[meter], meter, zero=True)
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                row.update(state="invalid", reason=str(exc))
                continue
            # Only an inline document has a stable identity independent of mutable input files.
            key = wc.canonical_digest([self.identity, request])
            if external:
                key = wc.canonical_digest([key, time.time_ns(), row["id"]])
            row["request_key"] = key
            saved = self._saved(key)
            if saved is not None:
                row.update(report=saved, state="completed", reused=True)
                self.used["reused"] += 1
                continue
            if key in self._pending:
                self._pending[key].append(row)
                continue
            if self.used["evaluations"] >= self.budget.get("max_evaluations", float("inf")):
                row.update(state="budget", reason="max_evaluations reached")
                self.stop = "max_evaluations"
                return
            reserved = {}
            for name, left in self.remaining.items():
                budget = request.setdefault("budget", {})
                upper = budget.get(name, left)
                if name == "max_traces":
                    from .._plan import trace_passes

                    # Excitation models use an additional shared pass. Mutable inputs remain external.
                    p = request.get("project", {})
                    if isinstance(p, dict):
                        upper = min(trace_passes(p), upper)
                reserved[name] = budget[name] = min(upper, left)
                self.remaining[name] -= reserved[name]
            self._pending[key] = [row]
            self.used["evaluations"] += 1
            yield {"request": request, "key": key, "cache_dir": self.cache_dir,
                   "reserved": reserved, "deadline": self.deadline}

    def submit(self, proposals):
        """Work in plan order. Only drain a wave when its reservations use a shared limit."""
        self._pending.clear()
        iterator = iter(self._jobs(proposals))
        # An unbounded batch streams into the scheduler. Bounded waves return unused quotas
        # before the next dispatch, including when a reservation turns out to be a cache hit.
        if self.remaining:
            while not self.stopped():
                jobs = []
                for job in iterator:
                    jobs.append(job)
                    if len(jobs) >= self.resources.workers or not all(self.remaining.values()):
                        break
                if not jobs:
                    break
                self.pool.run(jobs, _job, on_result=self._finish)
        else:
            initial = next(iterator, None)
            if initial is not None:
                self.pool.run(chain([initial], iterator), _job, on_result=self._finish)
        for rows in self._pending.values():
            for row in rows:
                row.update(state="cancelled", reason="cancelled before the worker returned")
        self.stopped()

    def close(self):
        self.pool.close()
