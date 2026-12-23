"""The run's CPU meter: limits, executions, first stop and cumulative receipts in one SQLite file.

Every change is one transaction, so runners in several processes share one balance. The file measures numerical
executions. Membership and delivered designs stay in the delivery ledger, which takes receipts from here.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import time
from typing import Any
import uuid

from .. import workflow_common as wc
from .._tempdir import private_mkdir
from .model import END, RECEIPT_SCHEMA, STOP_REASONS, JobRequest, Limits, integer, refuse, token

FILE = "meter.sqlite"
_VERSION = 1
#: Without a boot identity, clocks that disagree by more than this are taken for a restart of the machine.
_CLOCK_SLACK_US = 5_000_000
_TABLES = """
CREATE TABLE run (id INTEGER PRIMARY KEY CHECK (id = 1), run_id TEXT NOT NULL, budget_us INTEGER NOT NULL,
  wall_limit_us INTEGER, cores INTEGER NOT NULL, origin_ns INTEGER NOT NULL, origin_utc_ns INTEGER NOT NULL,
  boot TEXT, last_us INTEGER NOT NULL DEFAULT 0, stop TEXT);
CREATE TABLE execution (execution TEXT PRIMARY KEY, job TEXT NOT NULL, attempt INTEGER NOT NULL, kind TEXT NOT NULL,
  input_sha256 TEXT NOT NULL, request_sha256 TEXT NOT NULL, cores INTEGER NOT NULL, cpu_limit_us INTEGER,
  deadline_us INTEGER, result TEXT NOT NULL, temporary_exits TEXT NOT NULL, owner TEXT NOT NULL,
  boundary TEXT NOT NULL, accepted INTEGER NOT NULL, coverage TEXT NOT NULL, quota TEXT NOT NULL, leaf TEXT,
  status TEXT NOT NULL, started_us INTEGER, wall_us INTEGER NOT NULL DEFAULT 0, user_us INTEGER NOT NULL DEFAULT 0,
  system_us INTEGER NOT NULL DEFAULT 0, receipt_us INTEGER, end_reason TEXT, reason TEXT, exit_code INTEGER,
  complete INTEGER, source TEXT, result_sha256 TEXT, UNIQUE (job, attempt));
CREATE TABLE receipt (seq INTEGER PRIMARY KEY AUTOINCREMENT, execution TEXT NOT NULL, at_us INTEGER NOT NULL,
  document TEXT NOT NULL);
"""


def boot_id() -> str | None:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    except OSError:
        return None


class Meter:
    """The persistent state of one run directory."""

    def __init__(self, state: str | Path):
        self.state = Path(state).resolve()
        self.path = self.state / FILE
        if not self.path.is_file():
            raise refuse("RUN_MISSING", "no numerical run in this directory; create it with init")
        with self._transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
        if version != _VERSION:
            raise refuse("RUN_UNSUPPORTED", f"meter version {version} is not supported")

    @classmethod
    def create(cls, state: str | Path, run_id: str, limits: Limits, *, origin_ns: int | None = None) -> Meter:
        """Bind the immutable limits of a new run. The same call again returns the existing run.

        ``origin_ns`` is the ``time.monotonic_ns()`` reading the host uses as time zero of the run."""
        token(run_id, "run_id")
        state = Path(state).resolve()
        now, utc = time.monotonic_ns(), time.time_ns()
        origin = now if origin_ns is None else integer(origin_ns, "origin_ns")
        if origin > now:
            raise refuse("BAD_ARGUMENT", "origin_ns lies in the future")
        private_mkdir(state, parents=True, exist_ok=True)
        db = sqlite3.connect(state / FILE, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("PRAGMA user_version").fetchone()[0]:
                for statement in _TABLES.split(";")[:-1]:
                    db.execute(statement)
                db.execute("INSERT INTO run (id, run_id, budget_us, wall_limit_us, cores, origin_ns, origin_utc_ns, boot)"
                           " VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
                           (run_id, limits.budget_us, limits.wall_limit_us, limits.cores, origin,
                            utc - (now - origin), boot_id()))
                db.execute(f"PRAGMA user_version = {_VERSION}")
            db.execute("COMMIT")
        finally:
            db.close()
        meter = cls(state)
        if meter.identity() != (run_id, limits):
            raise refuse("RUN_EXISTS", "this directory holds a run with another ID or other limits")
        return meter

    def identity(self) -> tuple[str, Limits]:
        with self._transaction(durable=False) as db:
            run = _run(db)
        return run["run_id"], Limits(run["budget_us"], run["wall_limit_us"], run["cores"])

    @contextmanager
    def _transaction(self, *, durable: bool = True) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute(f"PRAGMA synchronous={'FULL' if durable else 'NORMAL'}")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    # ------------------------------------------------------------------------------------------- admission

    def admit(self, request: JobRequest, *, owner: str, boundary: str, accepted: bool, coverage: str) -> dict:
        """Reserve one execution, or return the one an identical request already has. ``new`` tells which."""
        with self._transaction(durable=False) as db:  # kept also when the admission below is refused
            _observe(db, _run(db))
        with self._transaction() as db:
            earlier = _existing(db, request)
            if earlier is not None:
                return {**earlier, "new": False}
            run = _run(db)
            now = _now_us(db, run)
            if run["stop"]:
                raise refuse("RUN_STOPPED", "the run has reached its first stop", first_stop=json.loads(run["stop"]))
            unknown = [r["execution"] for r in db.execute("SELECT execution FROM execution WHERE complete = 0")]
            if unknown:
                raise refuse("SPEND_UNKNOWN", "settle the CPU time of these executions first", executions=unknown)
            if request.attempt > 1:
                previous = db.execute("SELECT * FROM execution WHERE job = ? AND attempt = 1", (request.job,)).fetchone()
                if (request.attempt != 2 or previous is None or previous["status"] != "transient"
                        or previous["request_sha256"] != request.digest()):
                    raise refuse("RETRY_DENIED", "one retry of the same request after a reconciled transient failure")
            if request.deadline_us is not None and now >= request.deadline_us:
                raise refuse("DEADLINE_PASSED", "the deadline of this job has passed")
            remaining = run["budget_us"] - _spent(db)
            allowance = remaining if request.remaining_us is None else min(remaining, request.remaining_us)
            if allowance <= 0:
                raise refuse("NO_ALLOWANCE", "no CPU time remains for this job")
            reserved = db.execute("SELECT COALESCE(SUM(cores), 0) FROM execution WHERE status = 'running'").fetchone()[0]
            if reserved + request.cores > run["cores"]:
                raise refuse("CAPACITY_BUSY", "the running jobs reserve the cores of this run", reserved=reserved,
                             cores=run["cores"])
            execution = f"x-{uuid.uuid4().hex[:20]}"
            db.execute("INSERT INTO execution (execution, job, attempt, kind, input_sha256, request_sha256, cores,"
                       " cpu_limit_us, deadline_us, result, temporary_exits, owner, boundary, accepted, coverage, quota,"
                       " status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'declared', 'running')",
                       (execution, request.job, request.attempt, request.kind, request.input_sha256, request.digest(),
                        request.cores, request.remaining_us, request.deadline_us, request.result,
                        json.dumps(request.temporary_exits), owner, boundary, int(accepted), coverage))
            return {**_execution(db, execution), "allowance_us": allowance, "new": True}

    def started(self, execution: str, *, leaf: str | None, quota: str) -> dict:
        """Record the boundary and start time. The command runs only after this record exists."""
        with self._transaction() as db:
            db.execute("UPDATE execution SET leaf = ?, quota = ?, started_us = ? WHERE execution = ?",
                       (leaf, quota, _now_us(db, _run(db)), execution))
            return _execution(db, execution)

    # ------------------------------------------------------------------------------------------- measurement

    def sample(self, execution: str, live: tuple[int, int] | None, *, receipt_every_us: int) -> str | None:
        """Add a live reading, apply every limit and return why this execution has to end, if it does."""
        with self._transaction(durable=False) as db:
            run, row = _run(db), _execution(db, execution)
            now = _now_us(db, run)
            _charge(db, row, live, now)
            stop = _observe(db, run)
            row = _execution(db, execution)
            if row["end_reason"] in (None, "cancel_requested"):
                spent = row["user_us"] + row["system_us"]
                reason = ("run_stopped" if stop else
                          "job_cpu_limit" if row["cpu_limit_us"] is not None and spent >= row["cpu_limit_us"] else
                          "job_deadline" if row["deadline_us"] is not None and now >= row["deadline_us"] else
                          row["end_reason"])
                if reason != row["end_reason"]:
                    db.execute("UPDATE execution SET end_reason = ? WHERE execution = ?", (reason, execution))
                    row = _execution(db, execution)
            last = row["receipt_us"]
            if live is not None and (last is None or now - last >= receipt_every_us) and _changed(db, row):
                _emit(db, row, now)
            return row["end_reason"]

    def finish(self, execution: str, outcome: dict, *, has_output: bool, result_sha256: str | None,
               publish: Callable[[], None]) -> dict:
        """Reconcile one execution once, and publish its result only inside every limit."""
        with self._transaction() as db:
            run, row = _run(db), _execution(db, execution)
            if row["status"] in END:
                return row
            now = _now_us(db, run)
            high = row["user_us"] + row["system_us"]
            final = (outcome["user_us"], outcome["system_us"])
            # A parent that discards its children's times leaves less than the live readings already saw.
            lost = high - sum(final) > 20_000
            complete = bool(outcome["complete"]) and not lost
            _charge(db, row, final, now)
            stop = _observe(db, run)
            row = _execution(db, execution)
            spent, code, cause = row["user_us"] + row["system_us"], outcome["exit"], outcome["cause"]
            limited = ("run_stopped" if stop else
                       "job_cpu_limit" if row["cpu_limit_us"] is not None and spent >= row["cpu_limit_us"] else
                       "job_deadline" if row["deadline_us"] is not None and now >= row["deadline_us"] else None)
            requested = row["end_reason"]
            own_fault = cause == "exit" and code not in (0, None) and not (limited and code in (-9, -24))
            status, reason = "failed", cause
            if cause in ("term", "kill"):
                status, reason = "cancelled", requested or limited or "terminated"
            elif cause == "exit" and not own_fault and (requested or limited):
                status, reason = "cancelled", requested or limited
            elif not complete:
                reason = "cpu_incomplete"
            elif outcome["leftover"] and cause == "exit":
                reason = "descendants_left"
            elif cause == "exit" and code == 0:
                status, reason = ("succeeded", None) if result_sha256 else ("failed", "no_result")
            else:
                temporary = (cause == "exit" and code in json.loads(row["temporary_exits"])
                             or cause in ("not_released", "owner_lost")
                             or cause == "spawn_error" and outcome.get("error") in ("EAGAIN", "ENOMEM"))
                reason = "exit" if cause == "exit" else cause
                if temporary and not has_output:
                    status = "transient"
            if status == "succeeded":
                publish()
            db.execute("UPDATE execution SET status = ?, reason = ?, exit_code = ?, complete = ?, source = 'measured',"
                       " result_sha256 = ? WHERE execution = ?",
                       (status, reason, code, int(complete), result_sha256 if status == "succeeded" else None, execution))
            row = _execution(db, execution)
            _emit(db, row, now)
            return row

    def settle(self, execution: str, user_us: int, system_us: int) -> dict:
        """The host supplies the CPU time of an execution whose measurement is incomplete, from its own evidence."""
        integer(user_us, "user_us")
        integer(system_us, "system_us")
        with self._transaction() as db:
            run, row = _run(db), _execution(db, execution)
            if row["complete"] is None or row["complete"]:
                raise refuse("SETTLED", "the CPU time of this execution is not open")
            if user_us < row["user_us"] or system_us < row["system_us"]:
                raise refuse("SPEND_INVALID", "a counter cannot fall below what was already measured",
                             user_us=row["user_us"], system_us=row["system_us"])
            db.execute("UPDATE execution SET user_us = ?, system_us = ?, complete = 1, source = 'host'"
                       " WHERE execution = ?", (user_us, system_us, execution))
            _observe(db, run)
            row = _execution(db, execution)
            _emit(db, row, _now_us(db, run))
            return row

    # ------------------------------------------------------------------------------------------- control

    def request_cancel(self, job: str) -> dict:
        """Ask the owner of the job's latest execution to end it. A finished job is returned unchanged."""
        with self._transaction() as db:
            row = db.execute("SELECT execution FROM execution WHERE job = ? ORDER BY attempt DESC", (job,)).fetchone()
            if row is None:
                raise refuse("JOB_MISSING", "unknown job")
            db.execute("UPDATE execution SET end_reason = 'cancel_requested' WHERE execution = ? AND status = 'running'"
                       " AND end_reason IS NULL", (row[0],))
            return _execution(db, row[0])

    def stop(self, reason: str) -> dict:
        """Record a host decision to end the run. An earlier stop stays first."""
        if reason not in STOP_REASONS or reason == "hard_boundary":
            raise refuse("BAD_ARGUMENT", "the host may stop a run as fatal_fault, authority_ended or closed")
        with self._transaction() as db:
            return _observe(db, _run(db), reason) or {}

    def running(self) -> list[dict]:
        with self._transaction(durable=False) as db:
            return [dict(r) for r in db.execute("SELECT * FROM execution WHERE status = 'running'")]

    def execution(self, execution: str) -> dict:
        with self._transaction(durable=False) as db:
            return _execution(db, execution)

    def receipts(self, after: int = 0) -> list[dict]:
        """Receipts in commit order. Pass the last ``seq`` already taken to continue."""
        with self._transaction(durable=False) as db:
            rows = db.execute("SELECT * FROM receipt WHERE seq > ? ORDER BY seq", (integer(after, "after"),)).fetchall()
        return [{"schema": RECEIPT_SCHEMA, "seq": r["seq"], "at_us": r["at_us"], **json.loads(r["document"])}
                for r in rows]

    def status(self) -> dict:
        """Spend, limits and executions. Elapsed time and CPU time are separate accounts."""
        with self._transaction(durable=False) as db:
            run = _run(db)
            stop = _observe(db, run)
            now = _now_us(db, run)
            rows = [dict(r) for r in db.execute("SELECT * FROM execution ORDER BY rowid")]
        user, system = sum(r["user_us"] for r in rows), sum(r["system_us"] for r in rows)
        spent, live = user + system, [r["execution"] for r in rows if r["status"] == "running"]
        unknown = [r["execution"] for r in rows if r["complete"] == 0]
        return {"run_id": run["run_id"], "state": "stopped" if stop else "open", "first_stop": stop,
                "budget_us": run["budget_us"], "spent_us": spent, "user_us": user, "system_us": system,
                "remaining_us": max(0, run["budget_us"] - spent), "overrun_us": max(0, spent - run["budget_us"]),
                "spend": "lower_bound" if unknown else "running" if live else "settled", "unsettled": unknown,
                "wall_us": now, "wall_limit_us": run["wall_limit_us"], "cores": run["cores"], "running": live,
                "clock": "monotonic" if _same_clock(run) else "utc_after_restart",
                "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(run["origin_utc_ns"] / 1e9)),
                "executions": [public(r) for r in rows]}


# --------------------------------------------------------------------------------------------- rows

def public(row: dict) -> dict:
    """One execution without local paths or process identities."""
    return {k: row[k] for k in ("execution", "job", "attempt", "kind", "input_sha256", "status", "reason", "exit_code",
                                "started_us", "wall_us", "user_us", "system_us", "boundary", "coverage", "quota",
                                "source", "result_sha256")} | {
        "complete": None if row["complete"] is None else bool(row["complete"])}


def _run(db: sqlite3.Connection) -> dict:
    return dict(db.execute("SELECT * FROM run").fetchone())


def _execution(db: sqlite3.Connection, execution: str) -> dict:
    row = db.execute("SELECT * FROM execution WHERE execution = ?", (execution,)).fetchone()
    if row is None:
        raise refuse("EXECUTION_MISSING", "unknown execution")
    return dict(row)


def _existing(db: sqlite3.Connection, request: JobRequest) -> dict | None:
    if request.run_id != _run(db)["run_id"]:
        raise refuse("RUN_MISMATCH", "the request names another run")
    row = db.execute("SELECT * FROM execution WHERE job = ? AND attempt = ?", (request.job, request.attempt)).fetchone()
    if row is not None and row["request_sha256"] != request.digest():
        raise refuse("JOB_CONFLICT", "this job and attempt already belong to a different request")
    return None if row is None else dict(row)


def _spent(db: sqlite3.Connection) -> int:
    return db.execute("SELECT COALESCE(SUM(user_us + system_us), 0) FROM execution").fetchone()[0]


def _same_clock(run: dict) -> bool:
    boot = boot_id()
    if boot is not None or run["boot"] is not None:
        return boot == run["boot"]
    monotonic, utc = time.monotonic_ns() - run["origin_ns"], time.time_ns() - run["origin_utc_ns"]
    return monotonic >= 0 and abs(monotonic - utc) <= _CLOCK_SLACK_US * 1000


def _now_us(db: sqlite3.Connection, run: dict) -> int:
    """Time since the run began. It never decreases, also after a restart of the machine."""
    elapsed = (time.monotonic_ns() - run["origin_ns"] if _same_clock(run) else time.time_ns() - run["origin_utc_ns"])
    last = db.execute("SELECT last_us FROM run").fetchone()[0]
    now = max(elapsed // 1000, last)
    if now > last:
        db.execute("UPDATE run SET last_us = ?", (now,))
    return now


def _charge(db: sqlite3.Connection, row: dict, counters: tuple[int, int] | None, now: int) -> None:
    """Raise the cumulative counters of one execution. They never decrease."""
    user, system = counters or (0, 0)
    wall = 0 if row["started_us"] is None else now - row["started_us"]
    db.execute("UPDATE execution SET user_us = MAX(user_us, ?), system_us = MAX(system_us, ?), wall_us = MAX(wall_us, ?)"
               " WHERE execution = ?", (user, system, wall, row["execution"]))


def _observe(db: sqlite3.Connection, run: dict, decision: str | None = None) -> dict | None:
    """The first stop of the run, recorded now when a limit is reached or the host decided to end it."""
    current = db.execute("SELECT stop FROM run").fetchone()[0]
    if current:
        return json.loads(current)
    now, spent = _now_us(db, run), _spent(db)
    limits = [name for name, hit in (("cpu", spent >= run["budget_us"]),
                                     ("wall", run["wall_limit_us"] is not None and now >= run["wall_limit_us"])) if hit]
    if not limits and decision is None:
        return None
    reason = "hard_boundary" if limits and decision != "fatal_fault" else decision
    stop = {"reason": reason, "limits": limits, "at_us": run["wall_limit_us"] if "wall" in limits else now,
            "observed_us": now, "spent_us": min(spent, run["budget_us"])}
    db.execute("UPDATE run SET stop = ?", (json.dumps(stop),))
    return stop


def _changed(db: sqlite3.Connection, row: dict) -> bool:
    last = db.execute("SELECT document FROM receipt WHERE execution = ? ORDER BY seq DESC", (row["execution"],)).fetchone()
    if last is None:
        return True
    args = json.loads(last[0])["args"]
    return (args["user_us"], args["system_us"]) != (row["user_us"], row["system_us"])


def _emit(db: sqlite3.Connection, row: dict, now: int) -> None:
    """Append one cumulative receipt. ``args`` holds only fields of the delivery contract."""
    terminal, complete = row["status"] in END, bool(row["complete"])
    known = complete if terminal else True
    args: dict[str, Any] = {
        "run_id": _run(db)["run_id"], "job": row["job"], "attempt": row["attempt"], "execution": row["execution"],
        "input_sha256": row["input_sha256"], "verified": known and (bool(row["accepted"]) or row["source"] == "host"),
        # A command that never started has no start time of its own.
        "started_us": now if row["started_us"] is None else row["started_us"], "status": row["status"],
        "user_us": row["user_us"], "system_us": row["system_us"], "wall_us": row["wall_us"]}
    if terminal:
        args["reconciled"] = complete
    if row["result_sha256"]:
        args["result_sha256"] = row["result_sha256"]
    evidence = {k: row[k] for k in ("kind", "boundary", "coverage", "quota", "reason", "exit_code", "source")}
    db.execute("INSERT INTO receipt (execution, at_us, document) VALUES (?, ?, ?)",
               (row["execution"], now, wc.canonical_json({"args": args, "evidence": evidence})))
    db.execute("UPDATE execution SET receipt_us = ? WHERE execution = ?", (now, row["execution"]))
