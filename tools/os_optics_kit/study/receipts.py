"""Read external execution receipts into a study budget without running any command or following receipt paths."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
import json
import math
from pathlib import Path
import re

from .. import workflow_common as wc


def amount(value, name):
    """A finite non-negative duration. CSV represents the same numbers as text."""
    try:
        if not isinstance(value, bool):
            number = float(value)
            if math.isfinite(number) and number >= 0:
                return number
    except (TypeError, ValueError, OverflowError):
        pass
    raise wc.WorkflowError("BUDGET_INVALID", f"{name} must be a finite, non-negative number")


def _integer(value, name):
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]+", value):
        return int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise wc.WorkflowError("BUDGET_INVALID", f"{name} must be an integer")
    return value


def _time(value):
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.utcoffset() is not None:
            return timestamp
    except (ValueError, TypeError):
        pass
    raise wc.WorkflowError("BUDGET_INVALID", "start and end must be ISO 8601 timestamps with a UTC offset")


def _digest(value, name="request_hash"):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise wc.WorkflowError("BUDGET_INVALID", f"{name} must be a lowercase SHA-256 digest")
    return value


@dataclass(frozen=True)
class _Attempt:
    code: str
    category: str
    request_hash: str | None
    attempt: int
    start: datetime | None
    end: datetime | None
    exit: int | None
    wall_s: float | None
    cpu_s: float | None

    def label(self):
        return {"code": self.code, "attempt": self.attempt, "category": self.category}

    @classmethod
    def parse(cls, row):
        if not isinstance(row, dict):
            raise wc.WorkflowError("BUDGET_INVALID", "a receipt must be an object")
        code = row.get("code")
        if not isinstance(code, str) or not code.strip() or code.strip() != code:
            raise wc.WorkflowError("BUDGET_INVALID", "expected a nonempty job code without surrounding spaces")
        category = row.get("category", "native")
        if category == "ZOS":  # serial CSV exports
            category = "native"
        if category not in ("native", "wrapper", "preparation", "workflow"):
            raise wc.WorkflowError("BUDGET_INVALID", f"{code}: expected native, wrapper, preparation or workflow")
        attempt = _integer(row.get("attempt", 1), "attempt")
        if attempt < 1:
            raise wc.WorkflowError("BUDGET_INVALID", f"{code}: attempt must be positive")
        digest = None if row.get("request_hash") in ("", None) else _digest(row["request_hash"])
        start = None if row.get("start") in (None, "") else _time(row["start"])
        end = None if row.get("end") in (None, "") else _time(row["end"])
        status = row.get("status")
        if end is None:
            expected = "QUEUED" if start is None else "RUNNING"
            if (status not in (expected, None, "") or (start is None and status != "QUEUED")
                    or any(row.get(key) not in (None, "") for key in ("exit", "wall_s", "cpu_s"))):
                raise wc.WorkflowError("BUDGET_INVALID", f"{code}: incomplete receipt")
            return cls(code, category, digest, attempt, start, None, None, None, None)
        if start is None or end < start:
            raise wc.WorkflowError("BUDGET_INVALID", f"{code}: expected start <= end")
        result = _integer(row.get("exit"), "exit")
        valid = ("COMPLETED",) if result == 0 else ("FAILED", "TIMED_OUT")
        if status not in (None, "") and status not in valid:
            raise wc.WorkflowError("BUDGET_INVALID", f"{code}: status disagrees with exit")
        wall = None if row.get("wall_s") in (None, "") else amount(row["wall_s"], "wall_s")
        cpu = None if row.get("cpu_s") in (None, "") else amount(row["cpu_s"], "cpu_s")
        if (category == "native" and wall is None) or (category == "workflow" and cpu is None):
            raise wc.WorkflowError("BUDGET_INVALID", f"{code}: native jobs require wall_s and workflow jobs cpu_s")
        return cls(code, category, digest, attempt, start, end, result, wall, cpu)


def _read(source):
    if isinstance(source, dict):
        yield source, None
        return
    path = Path(source)
    if path.suffix.lower() != ".csv":
        raw = path.read_bytes()
        yield json.loads(raw), wc.sha256_bytes(raw)
        return
    with path.open(encoding="utf-8-sig", newline="") as handle:
        table = csv.DictReader(handle, strict=True)
        names = table.fieldnames or []
        if len(set(names)) != len(names) or not {"code", "category", "start", "end", "exit"} <= set(names):
            raise wc.WorkflowError("BUDGET_INVALID", "expected unique columns including code,category,start,end,exit")
        for row in table:
            if None in row or None in row.values():
                raise wc.WorkflowError("BUDGET_INVALID", f"wrong number of columns at line {table.line_num}")
            # An exported digest is a claim. Only bytes read from a supplied JSON file verify a retry link.
            yield row, None


def _collect(receipts):
    """One charge per (job, attempt). A later snapshot may close a previously queued or running attempt."""
    jobs = {}
    identities, outcomes = {}, {}
    links, digests = {}, {}
    duplicates = 0
    for source in receipts:
        for row, digest in _read(source):
            job = _Attempt.parse(row)
            identity = (job.category, job.request_hash)
            if identities.setdefault(job.code, identity) != identity:
                raise wc.WorkflowError("STUDY_IDENTITY_CHANGED", f"{job.code}: category or request_hash changed")
            key = (job.code, job.attempt)
            if job.end:
                status = row.get("status")
                if status and outcomes.setdefault(key, status) != status:
                    raise wc.WorkflowError("BUDGET_INVALID", f"{job.code}: conflicting terminal states for attempt "
                                           f"{job.attempt}")
                if digest:
                    digests.setdefault(key, set()).add(digest)
            if row.get("previous_record_sha256") not in (None, ""):
                previous = _digest(row["previous_record_sha256"], "previous_record_sha256")
                parent = (job.code, job.attempt - 1)
                if job.attempt == 1 or links.setdefault(parent, previous) != previous:
                    raise wc.WorkflowError("BUDGET_INVALID", f"{job.code}: conflicting predecessor")
            prior = jobs.get(key)
            if prior is not None:
                if ((prior.start and job.start and prior.start != job.start)
                        or (prior.end and job.end and prior != job)):
                    raise wc.WorkflowError("BUDGET_INVALID", f"{job.code}: conflicting receipts for attempt {job.attempt}")
                duplicates += 1
                if prior.end or not job.start:
                    continue
            jobs[key] = job
    for parent, expected in links.items():
        if parent in digests and expected not in digests[parent]:
            raise wc.WorkflowError("STUDY_IDENTITY_CHANGED", f"{parent[0]}: preceding receipt digest changed")
    # An absent attempt leaves a cost unknown even when a producer omitted the optional predecessor digest.
    unchecked = sum(key in jobs and key not in digests for key in links)
    ordered = [jobs[key] for key in sorted(jobs)]
    prior = None
    for job in ordered:
        if prior is None or prior.code != job.code:
            unchecked += job.attempt - 1
        else:
            if prior.end is None or job.start and prior.end > job.start:
                raise wc.WorkflowError("BUDGET_INVALID", f"{job.code}: attempts out of order")
            unchecked += job.attempt - prior.attempt - 1
        prior = job
    return ordered, duplicates, unchecked


def _check_resume(jobs, code, request_hash):
    """Check inputs only. A successful exit does not attest to the integrity of another tool's saved outputs."""
    digest = _digest(request_hash)
    latest = max((j for j in jobs if j.code == code), key=lambda j: j.attempt, default=None)
    if latest is None or latest.request_hash != digest:
        raise wc.WorkflowError("STUDY_IDENTITY_CHANGED", f"{code}: no receipt with a matching request_hash")
    action = "WAIT" if latest.exit is None else "RETRY" if latest.exit != 0 else "CHECK_OUTPUTS"
    return {**latest.label(), "action": action}


def external_usage(receipts, check_resume=None):
    """Classify external attempts. Only native work holds the exclusive resource. Wrappers never add a charge."""
    jobs, duplicates, unchecked = _collect(receipts)
    native = [j for j in jobs if j.category == "native" and j.start]
    # Failure to acquire the lock can produce a zero-length interval inside the owner's run.
    # A short, metered job can round to a single timestamp. At a shared boundary it can precede the
    # longer interval, regardless of job code. Inside the longer interval it still overlaps.
    occupied = sorted((j for j in native if j.end != j.start or j.wall_s),
                      key=lambda j: (j.start, j.end != j.start))
    for before, after in zip(occupied, occupied[1:]):
        if before.end is None or before.end > after.start:
            raise wc.WorkflowError("BUDGET_OVERLAP", f"exclusive jobs {before.code} and {after.code} overlap")
    pending = [{**j.label(), "state": "RUNNING" if j.start else "QUEUED"} for j in jobs if j.exit is None]
    failed = [{**j.label(), "exit": j.exit} for j in jobs if j.exit]
    measured = [j.cpu_s for j in jobs if j.category in ("workflow", "preparation") and j.cpu_s is not None]
    report = {
        "native_attempts": len(native), "exclusive_wall_min": math.fsum(j.wall_s or 0 for j in native) / 60,
        "workflow_core_min": math.fsum(measured) / 60, "duplicates": duplicates,
        "wrappers_ignored": sum(j.category == "wrapper" for j in jobs),
        "preparations_without_cpu": sum(j.category == "preparation" and j.cpu_s is None for j in jobs),
        "without_request_hash": sum(j.request_hash is None for j in jobs),
        "unchecked_predecessors": unchecked,
        "failed": wc.bounded(failed, 10), "outstanding": wc.bounded(pending, 10),
    }
    if check_resume is not None:
        report["resume"] = _check_resume(jobs, *check_resume)
    return report
