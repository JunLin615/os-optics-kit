"""The run's CPU meter: limits, executions, first stop and cumulative receipts in one SQLite file.

Every change is one transaction, so runners in several processes share one balance. The file measures numerical
executions. Membership and delivered designs stay in the delivery ledger, which takes receipts from here.
"""

from __future__ import annotations

import bisect
from collections.abc import Callable, Iterable
import functools
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Any, Concatenate, ParamSpec, TypeVar
import uuid

from .. import workflow_common as wc
from .._tempdir import private_mkdir
from .model import END, MODES, RECEIPT_SCHEMA, STOP_REASONS, JobRequest, Limits, integer, refuse, token

P = ParamSpec("P")
T = TypeVar("T")
FILE = "meter.sqlite"
_VERSION = 4
#: Without a boot identity, clocks that disagree by more than this are taken for a restart of the machine.
_CLOCK_SLACK_US = 5_000_000
#: ``step`` numbers two kinds of moments in one order: when the final CPU time of an execution entered the balance
#: (``charged``), and when a result was accepted against the balance of that moment (``judged``, ``judged_spent_us``).
_TABLES = """
CREATE TABLE run (id INTEGER PRIMARY KEY CHECK (id = 1), run_id TEXT NOT NULL, budget_us INTEGER NOT NULL,
  wall_limit_us INTEGER, cores INTEGER NOT NULL, accept TEXT NOT NULL, origin_ns INTEGER NOT NULL, origin_utc_ns INTEGER NOT NULL,
  boot TEXT, last_us INTEGER NOT NULL DEFAULT 0, step INTEGER NOT NULL DEFAULT 0, stop TEXT);
CREATE TABLE execution (execution TEXT PRIMARY KEY, job TEXT NOT NULL, attempt INTEGER NOT NULL, kind TEXT NOT NULL,
  input_sha256 TEXT NOT NULL, request_sha256 TEXT NOT NULL, cores INTEGER NOT NULL, cpu_limit_us INTEGER,
  deadline_us INTEGER, result TEXT NOT NULL, temporary_exits TEXT NOT NULL, result_exits TEXT NOT NULL, owner TEXT NOT NULL,
  boundary TEXT NOT NULL, accepted INTEGER NOT NULL, coverage TEXT NOT NULL, quota TEXT NOT NULL, leaf TEXT,
  status TEXT NOT NULL, started_us INTEGER, wall_us INTEGER NOT NULL DEFAULT 0, user_us INTEGER NOT NULL DEFAULT 0,
  system_us INTEGER NOT NULL DEFAULT 0, receipt_us INTEGER, end_reason TEXT, reason TEXT, exit_code INTEGER,
  lossy INTEGER NOT NULL DEFAULT 0, measured INTEGER, complete INTEGER, source TEXT, result_sha256 TEXT,
  charged INTEGER, judged INTEGER, judged_spent_us INTEGER, UNIQUE (job, attempt));
CREATE TABLE receipt (seq INTEGER PRIMARY KEY AUTOINCREMENT, execution TEXT NOT NULL, at_us INTEGER NOT NULL,
  document TEXT NOT NULL);
"""
#: Executions whose CPU time is not known: incomplete ones, also before they are reconciled.
_UNKNOWN = "(complete = 0 OR complete IS NULL AND (measured = 0 OR lossy = 1))"
#: Executions whose final CPU time is in the balance and can still be corrected by the host.
_UNATTESTED = "(charged IS NOT NULL AND source IS NOT 'host' AND NOT (accepted = 1 AND measured = 1))"


def boot_id() -> str | None:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    except OSError:
        return None


def _transaction(*, durable: bool = True) -> Callable[
        [Callable[Concatenate[Meter, sqlite3.Connection, P], T]], Callable[Concatenate[Meter, P], T]]:
    """Run a method of ``Meter`` as one transaction.

    It begins and ends in one frame. A context manager could be left open by an interrupt, which would keep every client
    of the run waiting for its lock."""
    def decorate(method: Callable[Concatenate[Meter, sqlite3.Connection, P], T]) -> Callable[Concatenate[Meter, P], T]:
        @functools.wraps(method)
        def run(self: Meter, *args: P.args, **kwargs: P.kwargs) -> T:
            db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            try:
                db.row_factory = sqlite3.Row
                db.execute(f"PRAGMA synchronous={'FULL' if durable else 'NORMAL'}")
                db.execute("BEGIN IMMEDIATE")
                found = method(self, db, *args, **kwargs)
                db.execute("COMMIT")
                return found
            finally:
                try:
                    if db.in_transaction:  # a cursor in a traceback would keep it open beyond close()
                        db.rollback()
                finally:
                    db.close()
        return run
    return decorate


class Meter:
    """The persistent state of one run directory."""

    def __init__(self, state: str | Path):
        self.state = Path(state).resolve()
        self.path = self.state / FILE
        wc.refuse_unreadable(self.path, kind="file")  # a closed run directory is READ_DENIED, not a missing one
        if not self.path.is_file():
            raise refuse("RUN_MISSING", "no numerical run in this directory; create it with init")
        version = self._version()
        if version != _VERSION:
            raise refuse("RUN_UNSUPPORTED", f"this run directory has meter version {version} and this Kit needs"
                         f" {_VERSION}; create a new run in another directory", found=version, needed=_VERSION)

    @classmethod
    def create(cls, state: str | Path, run_id: str, limits: Limits, *, accept: Iterable[str] = (),
               origin_ns: int | None = None) -> Meter:
        """Bind the immutable limits of a new run. The same call again returns the existing run.

        ``accept`` adds boundaries whose measurements this host attests as verified. ``strict`` always belongs to them.
        The clients that run jobs cannot change this choice.
        ``origin_ns`` is the ``time.monotonic_ns()`` reading the host uses as time zero of the run."""
        token(run_id, "run_id")
        accept = [accept] if isinstance(accept, str) else list(accept)
        if not set(accept) <= set(MODES):
            raise refuse("BAD_ARGUMENT", f"accept takes any of {', '.join(MODES)}")
        accepted = [mode for mode in MODES if mode == "strict" or mode in accept]
        state = Path(state).resolve()
        now, utc = time.monotonic_ns(), time.time_ns()
        origin = now if origin_ns is None else origin_ns
        if type(origin) is not int or not 0 <= origin <= now:
            raise refuse("BAD_ARGUMENT", "origin_ns must be an earlier reading of time.monotonic_ns()")
        private_mkdir(state, parents=True, exist_ok=True)
        for name in ("results", "staging"):
            private_mkdir(state / name, exist_ok=True)
        if not (state / FILE).exists():
            # Prepared under a private name, so another client sees the complete run or none.
            draft = state / f".{FILE}.{uuid.uuid4().hex}"
            db = sqlite3.connect(draft, isolation_level=None)
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript(_TABLES)
                db.execute("INSERT INTO run (id, run_id, budget_us, wall_limit_us, cores, accept, origin_ns,"
                           " origin_utc_ns, boot) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (run_id, limits.budget_us, limits.wall_limit_us, limits.cores, json.dumps(accepted), origin,
                            utc - (now - origin), boot_id()))
                db.execute(f"PRAGMA user_version = {_VERSION}")
            finally:
                db.close()
            try:
                os.link(draft, state / FILE)
            except FileExistsError:
                pass
            finally:
                draft.unlink()
            wc.sync_directory(state)
        meter = cls(state)
        if meter.identity() != (run_id, limits, accepted):
            raise refuse("RUN_EXISTS", "this directory holds a run with another ID, limits or accepted boundaries")
        return meter

    @_transaction(durable=False)
    def identity(self, db: sqlite3.Connection) -> tuple[str, Limits, list[str]]:
        """The run ID, limits and accepted boundaries."""
        run = _run(db)
        return run["run_id"], Limits(run["budget_us"], run["wall_limit_us"], run["cores"]), json.loads(run["accept"])

    @_transaction(durable=False)
    def _version(self, db: sqlite3.Connection) -> int:
        return db.execute("PRAGMA user_version").fetchone()[0]

    # ------------------------------------------------------------------------------------------- admission

    def admit(self, request: JobRequest, *, owner: str, boundary: str, coverage: str, required: str | None = None,
              gate: Callable[[], None] | None = None) -> dict:
        """Reserve one execution, or return the one an identical request already has. ``new`` tells which.

        ``required`` is the weakest boundary the caller accepts for an earlier execution. ``gate`` is called right before
        a new execution is reserved and refuses it by raising."""
        self._reached()  # kept also when the admission is refused
        return self._admit(request, owner, boundary, coverage, required, gate)

    @_transaction(durable=False)
    def _reached(self, db: sqlite3.Connection) -> None:
        _observe(db, _run(db))

    @_transaction()
    def _admit(self, db: sqlite3.Connection, request: JobRequest, owner: str, boundary: str, coverage: str,
               required: str | None, gate: Callable[[], None] | None) -> dict:
        earlier = _existing(db, request)
        if earlier is not None:
            if required is not None and MODES.index(earlier["boundary"]) < MODES.index(required):
                raise refuse("BOUNDARY_MISMATCH", "this job and attempt already ran in a weaker boundary",
                             execution=earlier["execution"], boundary=earlier["boundary"], required=required)
            return {**earlier, "new": False}
        run = _run(db)
        now = _now_us(db, run)
        if run["stop"]:
            raise refuse("RUN_STOPPED", "the run has reached its first stop", first_stop=json.loads(run["stop"]))
        unknown = _unknown(db)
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
        if gate is not None:
            gate()
        execution = f"x-{uuid.uuid4().hex[:20]}"
        db.execute("INSERT INTO execution (execution, job, attempt, kind, input_sha256, request_sha256, cores,"
                   " cpu_limit_us, deadline_us, result, temporary_exits, result_exits, owner, boundary, accepted, coverage,"
                   " quota, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'declared', 'running')",
                   (execution, request.job, request.attempt, request.kind, request.input_sha256, request.digest(),
                    request.cores, request.remaining_us, request.deadline_us, request.result,
                    json.dumps(request.temporary_exits), json.dumps(request.result_exits), owner, boundary,
                    int(boundary in json.loads(run["accept"])), coverage))
        return {**_execution(db, execution), "allowance_us": allowance, "new": True}

    @_transaction()
    def started(self, db: sqlite3.Connection, execution: str, *, leaf: str | None, quota: str, valid: bool = True) -> dict:
        """Record the boundary, and the start time unless the job must not start any more: it was cancelled, a limit or
        the first stop was reached while it was prepared, or it is not ``valid``. The command is released only after a
        start time is recorded here."""
        run, row = _run(db), _execution(db, execution)
        stop, now = _observe(db, run), _now_us(db, run)
        reason = _limited(row, stop, 0, now) or row["end_reason"]
        db.execute("UPDATE execution SET leaf = ?, quota = ?, end_reason = ?, started_us = ? WHERE execution = ?",
                   (leaf, quota, reason, now if valid and reason is None else None, execution))
        return _execution(db, execution)

    # ------------------------------------------------------------------------------------------- measurement

    @_transaction(durable=False)
    def sample(self, db: sqlite3.Connection, execution: str, live: tuple[int, int] | None, *, receipt_every_us: int,
               lossy: bool = False) -> str | None:
        """Add a live reading, apply every limit and return why this execution has to end, if it does.

        ``lossy`` means that CPU time is being discarded unseen. No budget can hold then, so the job ends."""
        run, row = _run(db), _execution(db, execution)
        now = _now_us(db, run)
        _observe(db, run)  # a reading after the elapsed limit does not show what was spent by then
        _charge(db, row, live, now)
        if lossy:
            db.execute("UPDATE execution SET lossy = 1 WHERE execution = ?", (execution,))
        stop = _observe(db, run)
        row = _execution(db, execution)
        if row["end_reason"] in (None, "cancel_requested"):
            spent = row["user_us"] + row["system_us"]
            reason = _limited(row, stop, spent, now) or ("cpu_uncountable" if row["lossy"] else row["end_reason"])
            if reason != row["end_reason"]:
                db.execute("UPDATE execution SET end_reason = ? WHERE execution = ?", (reason, execution))
                row = _execution(db, execution)
        last = row["receipt_us"]
        if live is not None and (last is None or now - last >= receipt_every_us) and _changed(db, row):
            _emit(db, row, now)
        return row["end_reason"]

    @_transaction()
    def measured(self, db: sqlite3.Connection, execution: str, outcome: dict) -> None:
        """Charge the final counters of an ended job at once. Its result can take a while to copy, and every other job is
        judged against this spend meanwhile."""
        run, row = _run(db), _execution(db, execution)
        _measure(db, run, row, outcome, _now_us(db, run))

    @_transaction()
    def finish(self, db: sqlite3.Connection, execution: str, outcome: dict, *, has_output: bool,
               result_sha256: str | None = None, staged: Path | None = None) -> dict:
        """Reconcile one execution once, and accept its result only inside every limit. ``staged`` is a private copy with
        the digest ``result_sha256``. ``publish`` makes an accepted one visible after this is committed.

        An accepted result stays provisional while the CPU time it was judged against can still be corrected. ``awaiting``
        names the executions the host has to settle first."""
        run, row = _run(db), _execution(db, execution)
        if row["status"] in END:
            return row
        now = _now_us(db, run)
        end = _ended_us(run, row, outcome, now)
        _measure(db, run, row, outcome, now)
        stop = _observe(db, run)
        row = _execution(db, execution)
        complete = bool(row["measured"])
        spent, code, cause = row["user_us"] + row["system_us"], outcome["exit"], outcome["cause"]
        limited = _limited(row, stop, spent, end)
        requested = row["end_reason"]
        clean = delivers(row, outcome)
        own_fault = cause == "exit" and code is not None and not clean and not (limited and code in (-9, -24))
        status, reason = "failed", cause
        if cause in ("term", "kill"):
            status, reason = "cancelled", requested or limited or "terminated"
        elif (cause in ("owner_lost", "not_released", "input_changed") or cause == "exit" and not own_fault) and (
                requested or limited):
            status, reason = "cancelled", requested or limited
        elif not complete:
            reason = "cpu_incomplete"
        elif outcome["leftover"] and cause == "exit":
            reason = "descendants_left"
        elif clean:
            status, reason = ("succeeded", None) if result_sha256 else ("failed", "exit" if code else "no_result")
        else:
            temporary = (cause == "exit" and code in json.loads(row["temporary_exits"])
                         or cause in ("not_released", "owner_lost")
                         or cause == "spawn_error" and outcome.get("error") in ("EAGAIN", "ENOMEM"))
            reason = "exit" if cause == "exit" else cause
            if temporary and not has_output:
                status = "transient"
        if status == "succeeded" and _unknown(db):  # nobody can tell whether the budget still holds
            status, reason = "transient", "spend_unknown"
        if status == "succeeded" and staged is not None:
            os.replace(staged, self._held(execution))
            wc.sync_directory(self.state / "staging")
        db.execute("UPDATE execution SET status = ?, reason = ?, exit_code = ?, complete = ?, source = 'measured',"
                   " result_sha256 = ?, judged = ?, judged_spent_us = ? WHERE execution = ?",
                   (status, reason, code, int(complete),
                    *((result_sha256, _step(db), _spent(db)) if status == "succeeded" else (None, None, None)), execution))
        row = _execution(db, execution)
        _emit(db, row, now)
        return row

    def _held(self, execution: str) -> Path:
        """Where a result waits outside the view of other strict jobs while its execution is not accepted."""
        return self.state / "staging" / execution

    @_transaction(durable=False)
    def publish(self, db: sqlite3.Connection, execution: str) -> dict:
        """Move the held result of a succeeded execution to the visible ones, or delete that of a rejected one.

        Only committed decisions count here. Any client can repeat this after an interruption."""
        row = _execution(db, execution)
        try:
            if row["status"] == "succeeded" and row["result_sha256"]:
                os.replace(self._held(execution), self.state / "results" / row["result_sha256"])
            elif row["status"] in END:
                os.unlink(self._held(execution))
        except FileNotFoundError:
            pass  # done before
        return row

    def settle(self, execution: str, user_us: int, system_us: int) -> dict:
        """The host attests the CPU time of a finished execution, from its own evidence.

        For a measurement that is incomplete, or that comes from a boundary this run does not accept. A correction counts
        in every result that was accepted after this time entered the balance, and withdraws those it puts outside a
        limit. An execution gets its one verified final receipt when nothing it was judged against can change any more:
        every execution that is still unattested by then was charged after its acceptance. So the order in which the host
        settles the executions does not matter."""
        integer(user_us, "user_us")
        integer(system_us, "system_us")
        row, withdrawn = self._settle(execution, user_us, system_us)
        for rejected in withdrawn:
            self.publish(rejected)
        return row

    @_transaction()
    def _settle(self, db: sqlite3.Connection, execution: str, user_us: int, system_us: int) -> tuple[dict, list[str]]:
        run, row = _run(db), _execution(db, execution)
        if row["complete"] is None:
            raise refuse("JOB_RUNNING", "this execution is not finished")
        if row["complete"] and (row["accepted"] or row["source"] == "host"):
            raise refuse("SETTLED", "the CPU time of this execution is already attested")
        if user_us < row["user_us"] or system_us < row["system_us"]:
            raise refuse("SPEND_INVALID", "a counter cannot fall below what was already measured",
                         user_us=row["user_us"], system_us=row["system_us"])
        waiting = _waiting(db)  # nothing else can change here
        _observe(db, run)
        db.execute("UPDATE execution SET user_us = ?, system_us = ?, complete = 1, source = 'host'"
                   " WHERE execution = ?", (user_us, system_us, execution))
        db.execute("UPDATE execution SET judged_spent_us = judged_spent_us + ? WHERE judged > ?",
                   (user_us + system_us - row["user_us"] - row["system_us"], row["charged"]))
        _observe(db, run)
        still, withdrawn, now = set(_waiting(db)), [], _now_us(db, run)
        for name in waiting:
            found = dict(db.execute("SELECT * FROM execution WHERE execution = ?", (name,)).fetchone())
            if found["judged"] is not None:
                reason = ("run_stopped" if found["judged_spent_us"] >= run["budget_us"] else
                          _limited(found, None, found["user_us"] + found["system_us"], 0))
                if reason and found["status"] == "succeeded":
                    self._withdraw(db, found)
                    withdrawn.append(name)
                if reason != found["reason"]:  # also after the withdrawal, so it does not depend on the order either
                    db.execute("UPDATE execution SET reason = ? WHERE execution = ?", (reason, name))
            if name == execution or name in withdrawn or name not in still:
                _emit(db, _execution(db, name), now)
        return _execution(db, execution), withdrawn

    def _withdraw(self, db: sqlite3.Connection, row: dict) -> None:
        """Take an accepted result back. ``publish`` returns it if this transaction fails and deletes it otherwise."""
        db.execute("UPDATE execution SET status = 'cancelled', result_sha256 = NULL WHERE execution = ?",
                   (row["execution"],))
        if db.execute("SELECT 1 FROM execution WHERE status = 'succeeded' AND result_sha256 = ?",
                      (row["result_sha256"],)).fetchone() is None:
            try:
                os.replace(self.state / "results" / row["result_sha256"], self._held(row["execution"]))
            except FileNotFoundError:
                pass  # not visible yet

    # ------------------------------------------------------------------------------------------- control

    @_transaction()
    def request_cancel(self, db: sqlite3.Connection, job: str | None = None, *, execution: str | None = None) -> dict:
        """Ask the owner of the job's latest execution, or of a named execution, to end it. A finished one is returned
        unchanged."""
        row = db.execute("SELECT execution FROM execution WHERE execution = ? OR ? IS NULL AND job = ?"
                         " ORDER BY attempt DESC", (execution, execution, job)).fetchone()
        if row is None:
            raise refuse("JOB_MISSING", "unknown job")
        db.execute("UPDATE execution SET end_reason = 'cancel_requested' WHERE execution = ? AND status = 'running'"
                   " AND end_reason IS NULL", (row[0],))
        return _execution(db, row[0])

    @_transaction()
    def stop(self, db: sqlite3.Connection, reason: str) -> dict:
        """Record a host decision to end the run. An earlier stop stays first."""
        if reason not in STOP_REASONS or reason == "hard_boundary":
            raise refuse("BAD_ARGUMENT", "the host may stop a run as fatal_fault, authority_ended or closed")
        return _observe(db, _run(db), reason) or {}

    @_transaction(durable=False)
    def running(self, db: sqlite3.Connection) -> list[dict]:
        return [dict(r) for r in db.execute("SELECT * FROM execution WHERE status = 'running'").fetchall()]

    @_transaction(durable=False)
    def execution(self, db: sqlite3.Connection, execution: str) -> dict:
        return _execution(db, execution)

    @_transaction(durable=False)
    def receipts(self, db: sqlite3.Connection, after: int = 0) -> list[dict]:
        """Receipts in commit order. Pass the last ``seq`` already taken to continue."""
        rows = db.execute("SELECT * FROM receipt WHERE seq > ? ORDER BY seq", (integer(after, "after"),)).fetchall()
        return [{"schema": RECEIPT_SCHEMA, "seq": r["seq"], "at_us": r["at_us"], **json.loads(r["document"])}
                for r in rows]

    @_transaction(durable=False)
    def status(self, db: sqlite3.Connection) -> dict:
        """Spend, limits and executions. Elapsed time and CPU time are separate accounts.

        ``unattested`` lists what the host can still correct, in the order it was charged. A result waits for the first
        ``awaiting_count`` of them. The names are not repeated for each result, because a long run has many."""
        run = _run(db)
        stop = _observe(db, run)
        now = _now_us(db, run)
        rows = [dict(r) for r in db.execute("SELECT * FROM execution ORDER BY rowid").fetchall()]
        user, system = sum(r["user_us"] for r in rows), sum(r["system_us"] for r in rows)
        spent, live = user + system, [r["execution"] for r in rows if r["status"] == "running"]
        unknown, unattested = _unknown(db), _unattested(db)
        for r in rows:
            r["awaiting_count"] = 0 if r["judged"] is None else bisect.bisect_left(
                unattested, r["judged"], key=lambda found: found[1])
        return {"run_id": run["run_id"], "state": "stopped" if stop else "open", "first_stop": stop,
                "budget_us": run["budget_us"], "spent_us": spent, "user_us": user, "system_us": system,
                "remaining_us": max(0, run["budget_us"] - spent), "overrun_us": max(0, spent - run["budget_us"]),
                "spend": "lower_bound" if unknown else "running" if live else "settled", "unsettled": unknown,
                "unattested": [name for name, _ in unattested],
                "wall_us": now, "wall_limit_us": run["wall_limit_us"], "cores": run["cores"],
                "accepted_boundaries": json.loads(run["accept"]), "running": live,
                "clock": "monotonic" if _same_clock(run) else "utc_after_restart",
                "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(run["origin_utc_ns"] / 1e9)),
                "executions": [public(r) for r in rows]}


# --------------------------------------------------------------------------------------------- rows

def public(row: dict) -> dict:
    """One execution without local paths or process identities."""
    return {k: row[k] for k in ("execution", "job", "attempt", "kind", "input_sha256", "status", "reason", "exit_code",
                                "started_us", "wall_us", "user_us", "system_us", "boundary", "coverage", "quota",
                                "source", "result_sha256")} | {
        "complete": None if row["complete"] is None else bool(row["complete"])} | {
        k: row[k] for k in ("awaiting", "awaiting_count") if k in row}


def _run(db: sqlite3.Connection) -> dict:
    return dict(db.execute("SELECT * FROM run").fetchone())


def delivers(row: Any, outcome: dict) -> bool:
    """Whether the command ended by itself with an exit code that comes with a result."""
    return outcome["cause"] == "exit" and (outcome["exit"] == 0 or outcome["exit"] in json.loads(row["result_exits"]))


def _execution(db: sqlite3.Connection, execution: str) -> dict:
    """One row. ``awaiting`` names what the host has to settle before a finished execution is final."""
    row = db.execute("SELECT * FROM execution WHERE execution = ?", (execution,)).fetchone()
    if row is None:
        raise refuse("EXECUTION_MISSING", "unknown execution")
    judged, unattested = row["judged"] or 0, _unattested(db) if row["status"] in END else []
    return {**dict(row), "awaiting": [name for name, charged in unattested if name == execution or charged < judged]}


def _existing(db: sqlite3.Connection, request: JobRequest) -> dict | None:
    if request.run_id != _run(db)["run_id"]:
        raise refuse("RUN_MISMATCH", "the request names another run")
    row = db.execute("SELECT * FROM execution WHERE job = ? AND attempt = ?", (request.job, request.attempt)).fetchone()
    if row is None:
        return None
    if row["request_sha256"] != request.digest():
        raise refuse("JOB_CONFLICT", "this job and attempt already belong to a different request")
    return _execution(db, row["execution"])


def _unknown(db: sqlite3.Connection) -> list[str]:
    return [r[0] for r in db.execute(f"SELECT execution FROM execution WHERE {_UNKNOWN} ORDER BY rowid").fetchall()]


def _unattested(db: sqlite3.Connection) -> list[tuple[str, int]]:
    """Executions whose final CPU time the host can still correct, with their place in the order of the charges."""
    return [(r[0], r[1]) for r in db.execute(
        f"SELECT execution, charged FROM execution WHERE {_UNATTESTED} ORDER BY charged").fetchall()]


def _waiting(db: sqlite3.Connection) -> list[str]:
    """Finished executions without a verified final receipt, in the order of the charges: those that are unattested, and
    results accepted after the charge of one that is."""
    return [r[0] for r in db.execute(
        f"SELECT execution FROM execution WHERE complete IS NOT NULL AND ({_UNATTESTED} OR judged >"
        f" (SELECT MIN(charged) FROM execution WHERE {_UNATTESTED})) ORDER BY charged").fetchall()]


def _step(db: sqlite3.Connection) -> int:
    db.execute("UPDATE run SET step = step + 1")
    return db.execute("SELECT step FROM run").fetchone()[0]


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


def _ended_us(run: dict, row: dict, outcome: dict, now: int) -> int:
    """When the job ended, by its supervisor's clocks. Reconciliation may come much later."""
    started = row["started_us"] or 0
    if "ended_ns" not in outcome:
        return now
    ended = (outcome["ended_ns"] - run["origin_ns"] if _same_clock(run) else
             outcome["ended_utc_ns"] - run["origin_utc_ns"]) // 1000
    return max(started, min(ended, now))


def _limited(row: dict, stop: dict | None, spent: int, now: int) -> str | None:
    """The limit that ends this execution, the run's before its own."""
    if stop:
        return "run_stopped"
    if row["cpu_limit_us"] is not None and spent >= row["cpu_limit_us"]:
        return "job_cpu_limit"
    return "job_deadline" if row["deadline_us"] is not None and now >= row["deadline_us"] else None


def _charge(db: sqlite3.Connection, row: dict, counters: tuple[int, int] | None, now: int) -> None:
    """Raise the cumulative counters of one execution. They never decrease."""
    user, system = counters or (0, 0)
    wall = 0 if row["started_us"] is None else now - row["started_us"]
    db.execute("UPDATE execution SET user_us = MAX(user_us, ?), system_us = MAX(system_us, ?), wall_us = MAX(wall_us, ?)"
               " WHERE execution = ?", (user, system, wall, row["execution"]))


def _measure(db: sqlite3.Connection, run: dict, row: dict, outcome: dict, now: int) -> None:
    """Charge the final counters of one execution once and record whether they are complete."""
    if row["measured"] is not None or row["status"] in END:
        return
    final, end = (outcome["user_us"], outcome["system_us"]), _ended_us(run, row, outcome, now)
    # A parent that discards its children's times leaves less than the live readings already saw.
    lost = row["user_us"] + row["system_us"] - sum(final) > 20_000
    if run["wall_limit_us"] is not None and end > run["wall_limit_us"]:
        _observe(db, run)  # part of this time was spent after the elapsed limit
    _charge(db, row, final, end)
    db.execute("UPDATE execution SET measured = ?, charged = ? WHERE execution = ?",
               (int(bool(outcome["complete"]) and not lost and not row["lossy"]), _step(db), row["execution"]))
    _observe(db, run)


def _observe(db: sqlite3.Connection, run: dict, decision: str | None = None) -> dict | None:
    """The first stop of the run, recorded now when a limit is reached or the host decided to end it.

    ``spent_us`` is what was measured by then. While a job still ran, that is a lower bound, and ``spend`` says so."""
    current = db.execute("SELECT stop FROM run").fetchone()[0]
    if current:
        return json.loads(current)
    now, spent = _now_us(db, run), _spent(db)
    limits = [name for name, hit in (("cpu", spent >= run["budget_us"]),
                                     ("wall", run["wall_limit_us"] is not None and now >= run["wall_limit_us"])) if hit]
    if not limits and decision is None:
        return None
    # Elapsed time crosses its limit at a known moment. A decision taken later cannot have come first.
    passed = "wall" in limits and now > run["wall_limit_us"]
    reason = "hard_boundary" if passed or limits and decision != "fatal_fault" else decision
    live = db.execute("SELECT 1 FROM execution WHERE status = 'running' AND started_us IS NOT NULL"
                      " AND measured IS NULL").fetchone()
    known = "cpu" in limits or live is None and not _unknown(db)
    stop = {"reason": reason, "limits": limits, "at_us": run["wall_limit_us"] if "wall" in limits else now,
            "observed_us": now, "spent_us": min(spent, run["budget_us"]), "spend": "settled" if known else "lower_bound"}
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
    terminal = row["status"] in END
    args: dict[str, Any] = {
        "run_id": _run(db)["run_id"], "job": row["job"], "attempt": row["attempt"], "execution": row["execution"],
        "input_sha256": row["input_sha256"], "verified": not row["awaiting"] if terminal else bool(row["accepted"]),
        # A command that never started has no start time of its own.
        "started_us": now if row["started_us"] is None else row["started_us"], "status": row["status"],
        "user_us": row["user_us"], "system_us": row["system_us"], "wall_us": row["wall_us"]}
    if terminal:
        args["reconciled"] = bool(row["complete"])
    if row["result_sha256"]:
        args["result_sha256"] = row["result_sha256"]
    evidence = {k: row[k] for k in ("kind", "boundary", "coverage", "quota", "reason", "exit_code", "source", "awaiting")}
    db.execute("INSERT INTO receipt (execution, at_us, document) VALUES (?, ?, ?)",
               (row["execution"], now, wc.canonical_json({"args": args, "evidence": evidence})))
    db.execute("UPDATE execution SET receipt_us = ? WHERE execution = ?", (now, row["execution"]))
