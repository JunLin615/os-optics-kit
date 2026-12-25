"""Resource budget of a study: worker processes, numerical-library threads, per-evaluation memory and time limits.

``ResourceBudget.resolve`` turns the caller's choices into one budget: ``workers`` x ``blas_threads`` stays within the
logical CPUs (``blas_threads`` = 1 when there is more than one worker), and the budget is recorded in
``study.json`` ``execution``. ``suggest_workers`` picks a worker count from measured costs: a worker process pays a
start-up (importing the Engine, about 4 s and 150 MiB on a desktop machine) before its first sample, so a study whose
serial time is not well above that start-up runs serially. ``further_sample_seconds`` gives the cost from the first
samples of a study.

``peak_memory_bytes`` / ``available_memory_bytes`` read this process's peak memory and the memory the operating
system can still hand out (Windows, Linux and macOS; None where it cannot be read); the benchmark uses them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import os
import statistics
import sys

from .. import workflow_common as wc
from ..design_scope import guard_delivery
from .receipts import amount as _amount, external_usage

#: Defaults of ``suggest_workers`` when nothing was measured (catalog-free designs of a few elements).
DEFAULT_SECONDS_PER_SAMPLE = 0.2
DEFAULT_STARTUP_S = 4.0
DEFAULT_MEMORY_MIB = 150.0
#: The most workers ``suggest_workers`` picks unless told otherwise (other jobs share the machine; give N for more).
DEFAULT_MAX_WORKERS = 4
MIB = 1024 * 1024
THREAD_VARIABLES = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")


def cpu_count():
    """Logical CPUs this process may use."""
    try:
        return len(os.sched_getaffinity(0))  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def _positive(value, name, *, integer=False):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0 or not math.isfinite(value):
        raise wc.WorkflowError("BAD_ARGUMENT", f"{name} must be a positive number, got {value!r}")
    if integer and int(value) != value:
        raise wc.WorkflowError("BAD_ARGUMENT", f"{name} must be a positive integer, got {value!r}")
    return int(value) if integer else float(value)


@dataclass(frozen=True)
class ResourceBudget:
    """Workers, BLAS/OpenMP threads per worker, and the per-evaluation limits enforced at Engine checkpoints."""

    workers: int = 1
    blas_threads: int | None = None
    max_memory_mib_per_worker: int | None = None
    time_limit_s: float | None = None

    @classmethod
    def resolve(cls, workers=1, *, blas_threads=None, max_memory_mib=None, time_limit_s=None, cpus=None):
        """A checked budget. ``blas_threads`` defaults to 1 with several workers and to the process's own setting
        (None) with one; ``workers`` x ``blas_threads`` above the logical CPUs is refused (``BUDGET_INVALID``)."""
        workers = _positive(workers, "workers", integer=True)
        blas_threads = _positive(blas_threads, "blas_threads", integer=True)
        cpus = cpus or cpu_count()
        if blas_threads is None and workers > 1:
            blas_threads = 1
        if workers * (blas_threads or 1) > cpus:
            raise wc.WorkflowError("BUDGET_INVALID", f"{workers} workers x {blas_threads or 1} thread(s) each "
                                   f"exceed the {cpus} logical CPUs of this machine; give fewer --workers",
                                   workers=workers, blas_threads=blas_threads, cpus=cpus)
        return cls(workers, blas_threads, _positive(max_memory_mib, "max_memory_mib", integer=True),
                   _positive(time_limit_s, "time_limit_s"))

    def limits(self):
        """The per-evaluation limits passed to the evaluator."""
        return {"time_limit_s": self.time_limit_s, "max_memory_mib": self.max_memory_mib_per_worker}

    def thread_environment(self):
        """The thread variables a worker starts with ({} when the process keeps its own)."""
        if self.blas_threads is None:
            return {}
        return {name: str(self.blas_threads) for name in THREAD_VARIABLES}

    def as_dict(self):
        return {**asdict(self), "cpus": cpu_count()}


def further_sample_seconds(times):
    """Seconds one more sample takes, from the run times (s) of the samples one process evaluated so far.

    The process pays its one-time start-up (imports, catalog) inside one of them, so the longest is left out and the
    rest give the median. A single run time counts only beyond ``DEFAULT_STARTUP_S``."""
    times = sorted(times)
    return statistics.median(times[:-1]) if len(times) > 1 else max(0.0, times[0] - DEFAULT_STARTUP_S)


def suggest_workers(samples, seconds_per_sample=DEFAULT_SECONDS_PER_SAMPLE, startup_s=DEFAULT_STARTUP_S,
                    memory_mib=DEFAULT_MEMORY_MIB, *, cpus=None, available_mib=None,
                    max_workers=DEFAULT_MAX_WORKERS):
    """The worker count with the shortest expected elapsed time, ``(workers, reasoning)``.

    Serial time = ``samples`` x ``seconds_per_sample`` (the calling process has the Engine loaded already);
    with W worker processes = ``startup_s`` + ceil(samples / W) x ``seconds_per_sample``. W is bounded by the
    logical CPUs minus one (the calling process), by ``max_workers`` (default 4), by the samples and by the
    available memory (``available_mib`` / ``memory_mib``, read from the system when None). A parallel run must save
    at least 10 % of the serial time. Returns 1 when no W does."""
    samples = max(0, int(samples))
    cpus = cpus or cpu_count()
    if available_mib is None:
        free = available_memory_bytes()
        available_mib = None if free is None else free / MIB
    bounds = {"cpus": max(1, cpus - 1), "samples": max(1, samples)}
    if available_mib is not None and memory_mib:
        bounds["memory"] = max(1, int(0.8 * available_mib // memory_mib))
    if max_workers is not None:
        bounds["max_workers"] = max(1, int(max_workers))
    limit = min(bounds.values())
    serial = samples * seconds_per_sample
    best, best_time = 1, serial
    for workers in range(2, limit + 1):
        expected = startup_s + math.ceil(samples / workers) * seconds_per_sample
        if expected < best_time * 0.9:  # a parallel run must save at least 10 % to be worth its processes
            best, best_time = workers, expected
    return best, {"samples": samples, "seconds_per_sample": seconds_per_sample, "startup_s": startup_s,
                  "memory_mib": memory_mib, "bounds": bounds, "expected_serial_s": round(serial, 3),
                  "expected_s": round(best_time, 3), "workers": best}


# --------------------------------------------------------------------------------------------- accounting

def _attempt_number(value, sid):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise wc.WorkflowError("BUDGET_INVALID", f"{sid}: expected a positive worker attempt number")
    return value


def _worker_journal(events):
    """One row per start or full run. Track the last events whose times might survive in sample.json."""
    rows = []
    latest, kept = {}, {}
    gaps = 0
    for event in events:
        kind, sid = event["event"], event.get("sample_id")
        if kind == "started":
            number = _attempt_number(event.get("attempt"), sid)
            previous = latest.get(sid, {})
            # Replanning can reuse a sample id for a different request and restart numbering at one.
            digest = previous.get("request_hash")
            if digest and event.get("request_hash", digest) != digest:
                previous = {}
            gaps += max(0, number - previous.get("attempt", 0) - 1)
            latest[sid] = event
            kept.pop(sid, None)
            rows.append(event)
        elif kind in ("finished", "failed", "cancelled"):
            attempt = latest.get(sid)
            if (attempt is None or attempt["event"] != "started" or any(
                    attempt.get(k) != event[k] for k in ("attempt", "execution", "request_hash") if k in event)):
                raise wc.WorkflowError("BUDGET_INVALID", f"{sid}: journal outcome without a matching start")
            attempt.update(event)
        elif kind in ("kept", "kept_run_replaced", "kept_run_failed"):
            kept[sid] = event
            rows.append(event)
        elif kind == "kept_run_removed":
            kept.pop(sid, None)
    return rows, latest, kept, gaps


def _worker_rows(study_dir):
    """Recover surviving measurements, retaining gaps as unknown costs."""
    from . import store

    study = store.read_study(study_dir)
    store.require_not_running(study_dir)
    session = store.identity_evaluator(study["identity"]) == "session"
    rows, latest, kept, gaps = _worker_journal(store.read_journal(study_dir, strict=True))
    legacy = 0
    for entry in store.read_plan(study_dir):
        sid = entry["sample_id"]
        record = store.read_record(study_dir, sid)
        if (not record or record.get("sample_id", sid) != sid or record.get("request_hash") != entry["request_hash"]
                or record.get("worker") == "planner" or record["state"] == "NOT_RUN" or record.get("attempts") == 0):
            continue
        number = _attempt_number(record.get("attempts", 1), sid)
        row = latest.get(sid, {})
        if row.get("request_hash", entry["request_hash"]) != entry["request_hash"]:
            row = {}
        if number < row.get("attempt", 0):
            continue  # stale record
        if number > row.get("attempt", 0):
            gaps += number - row.get("attempt", 0) - 1
            if sid in latest:
                kept.pop(sid, None)  # a new evaluation also replaces the previous attachment
            row = {"sample_id": sid, "attempt": number}
            rows.append(row)
        if row.setdefault("state", record["state"]) != record["state"]:
            continue  # the surviving record cannot supply timing for a different outcome
        if row["state"] == "FAILED" and isinstance(record.get("error"), dict):
            row.setdefault("code", record["error"].get("code"))
        # Scheduler failures and recovered runs have placeholder run_s values, not measurements.
        if row.get("worker_s") is None and record.get("worker") not in (None, "recovered"):
            timing = record.get("timing") or {}
            if not isinstance(timing, dict):
                raise wc.WorkflowError("BUDGET_INVALID", f"{sid}: expected a timing object")
            row["worker_s"] = timing.get("worker_s")
            if row["worker_s"] is None and timing.get("run_s") is not None:
                row["worker_s"] = timing["run_s"]
                legacy += 1

        # Older keep events omit the elapsed seconds. Only the last attachment can supply that time.
        attachment = record.get("kept_run")
        if session and isinstance(attachment, dict) and attachment.get("state") in ("KEPT", "FAILED"):
            failed = attachment["state"] == "FAILED"
            extra = kept.get(sid)
            if extra is None:
                extra = {"sample_id": sid, "event": "kept_run_failed" if failed else "kept"}
                rows.append(extra)
            if failed != (extra["event"] == "kept_run_failed"):
                continue
            if failed and isinstance(attachment.get("error"), dict):
                extra.setdefault("code", attachment["error"].get("code"))
            if extra.get("worker_s") is None and attachment.get("seconds") is not None:
                extra["worker_s"] = attachment["seconds"]
                legacy += 1
    return rows, gaps, legacy


def _worker_usage(study_dir):
    """One measured interval per started attempt. A retry can overwrite sample.json but never the journal."""
    rows, gaps, legacy = _worker_rows(study_dir) if study_dir is not None else ([], 0, 0)
    timed = [_amount(row["worker_s"], "worker_s") for row in rows if row.get("worker_s") is not None]
    failed = [{key: row.get(key) for key in ("sample_id", "attempt", "code")} for row in rows
              if row.get("state") == "FAILED" or row.get("event") == "kept_run_failed"]
    attempts = len(rows) + gaps
    return {"attempts": attempts, "core_min": math.fsum(timed) / 60, "legacy_run_times": legacy,
            "unmetered": attempts - len(timed), "failed": wc.bounded(failed, 10),
            "cancelled": sum(row.get("state") == "CANCELLED" for row in rows)}


def _account(booked, reserve, quota):
    reserve = _amount(reserve, "reserved minutes")
    accounted = _amount(booked + reserve, "accounted minutes")
    remaining = None
    if quota is not None:
        quota = _amount(quota, "quota minutes")
        # Allow for rounding in sums such as 0.1 + 0.2 without forgiving positive usage against zero.
        remaining = 0.0 if math.isclose(quota, accounted, rel_tol=1e-15) else quota - accounted
    return {"booked_min": booked, "reserved_min": reserve, "accounted_min": accounted,
            "quota_min": quota, "remaining_min": remaining}


def study_budget(study_dir=None, *, receipts=(), quota_core_min=None, reserve_core_min=0,
                 quota_exclusive_min=None, reserve_exclusive_min=0, check_resume=None, delivery=None):
    """Read-only accounting of a study and/or external receipts (CSV paths, JSON paths or job dictionaries).

    One worker second counts as one core-second equivalent. Add only independent workflow CPU time to that
    account. Exclusive wall time is a separate account. Reservations reduce margins without becoming usage.
    The caller sets any quotas. A resume check takes (code, request_hash) and never adopts or reruns a result.
    """
    guard_delivery("study_budget")
    if delivery is not None:
        # Host charges already include Kit jobs. Never add their worker equivalents or wrappers again.
        from ..delivery.ledger import fold
        from ..delivery.resources import ACTIVE, telemetry

        if any((study_dir is not None, receipts, check_resume, quota_core_min is not None, reserve_core_min,
                quota_exclusive_min is not None, reserve_exclusive_min)):
            raise wc.WorkflowError("BAD_ARGUMENT", "audit a delivery separately under its original allowance")
        state = fold(delivery if isinstance(delivery, dict) else wc.read_json(delivery))
        meter = state.config.get("meter", "manual")
        outstanding = [job for job, data in state.jobs.items() if data["status"] in ACTIVE]
        calls = [name for name, call in state.calls.items() if "ended" not in call]
        complete = meter != "manual" and state.reconciled
        budget = state.config["budget_us"]
        over, remaining = (False, None) if budget is None else (state.spent > budget, budget - state.spent)
        return {"status": "OVER_BUDGET" if over else "DESCRIBED" if complete else "INCOMPLETE",
                "meter": meter, "budget_us": budget, "spent_us": state.spent, "remaining_us": remaining,
                "attempts": len(state.executions), "outstanding": outstanding, "stop": state.stop,
                "calls": len(state.calls), "active_calls": calls, "external_pending": state.external_pending,
                "scheduler": state.scheduler,
                "unknown_provider_time": sum(
                    c.get("provider_us") is None for c in state.calls.values()),
                "core": _account(state.spent / 60_000_000, 0, None if budget is None else budget / 60_000_000),
                **telemetry(state)}
    if study_dir is None and not receipts:
        raise wc.WorkflowError("BAD_ARGUMENT", "give a study directory, at least one --receipt, or both")
    worker = _worker_usage(study_dir)
    external = external_usage(receipts, check_resume)
    core = _account(worker["core_min"] + external["workflow_core_min"], reserve_core_min, quota_core_min)
    exclusive = _account(external["exclusive_wall_min"], reserve_exclusive_min, quota_exclusive_min)
    incomplete = bool(worker["unmetered"] or external["outstanding"]["total"] or external["unchecked_predecessors"])
    exceeded = any((account["remaining_min"] or 0) < 0 for account in (core, exclusive))
    return {"status": "OVER_BUDGET" if exceeded else "INCOMPLETE" if incomplete else "DESCRIBED",
            "worker": worker, "external": external, "core": core, "exclusive": exclusive}


# --------------------------------------------------------------------------------------------- measured processes

def peak_memory_bytes():
    """Peak memory of this process so far (peak working set on Windows, peak resident set elsewhere)."""
    if sys.platform == "win32":
        counters = _windows_counters()
        return None if counters is None else int(counters.PeakWorkingSetSize)
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if sys.platform == "darwin" else peak * 1024)
    except (ImportError, OSError, ValueError):
        return None


def available_memory_bytes():
    """Memory the operating system can still hand out, or None."""
    if sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = Status()
        status.dwLength = ctypes.sizeof(Status)
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return int(status.ullAvailPhys)
        except (AttributeError, OSError):
            return None
        return None
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    try:
        return int(os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, OSError, ValueError):
        return None


def _windows_counters():
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]

    try:
        kernel, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")  # type: ignore[attr-defined]
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        if psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return counters
    except (AttributeError, OSError):
        return None
    return None
