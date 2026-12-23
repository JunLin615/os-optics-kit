"""Run numerical commands against one CPU meter. Role decisions and the delivery ledger stay with the host."""

from __future__ import annotations

from collections.abc import Iterable
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import stat
import subprocess
import threading
import time
from typing import Any
import uuid

from .. import _filelock, workflow_common as wc
from .._tempdir import private_mkdir
from . import boundary as bounds
from . import supervisor
from .meter import Meter, public
from .model import END, JobRequest, Limits, refuse, seconds

THREAD_VARIABLES = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
                    "VECLIB_MAXIMUM_THREADS", "RAYON_NUM_THREADS")
_NOT_RELEASED = {"cause": "not_released", "exit": None, "leftover": 0, "user_us": 0, "system_us": 0, "complete": 1}
#: Lifelines of this process: supervisor pipes and owner locks. A forked child of the host must not keep them open.
_lifelines: set[Any] = set()


def _close_in_child() -> None:
    while _lifelines:
        with contextlib.suppress(OSError):
            _lifelines.pop().close()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_close_in_child)


class Runner:
    """Admits, measures, cancels and reconciles the jobs of one run directory.

    Several runners, in one process or many, may share the directory: they share its balance and its first stop. Each
    ends only the jobs it started. Use it as a context manager. Leaving it cancels and settles the jobs that are still
    running. It belongs to the process that opened it: a forked child cannot start, wait for or end its jobs."""

    def __init__(self, state: str | Path, *, boundary: str = "auto", cgroup: str | Path | None = None,
                 grace_s: float = 2.0, sample_s: float = 0.05, receipt_s: float = 1.0):
        if os.name != "posix":
            raise refuse("PLATFORM_UNSUPPORTED", "numerical jobs need a POSIX system")
        self.meter = Meter(state)
        self.state = self.meter.state
        self.grace_s, self.sample_s = seconds(grace_s, "grace_s"), seconds(sample_s, "sample_s")
        self.receipt_us = round(seconds(receipt_s, "receipt_s") * 1e6)
        self.boundary = bounds.select(boundary, cgroup)
        for name in ("executions", "control", "results", "owners"):
            private_mkdir(self.state / name, exist_ok=True)
        self.owner, self._process = uuid.uuid4().hex, os.getpid()
        self._started: set[str] = set()  # executions with a thread
        self._done: dict[str, threading.Event] = {}  # set when nothing works on the execution any more
        self._errors: dict[str, BaseException] = {}
        self._closed = False
        self._lock = threading.Lock()
        self._lifeline = open(_filelock.open_lock(self._owner_file(self.owner), mode=0o600), "r+b", buffering=0)
        _filelock.try_lock(self._lifeline.fileno())
        _lifelines.add(self._lifeline)
        self.recover()

    @classmethod
    def create(cls, state: str | Path, run_id: str, limits: Limits, *, accept: Iterable[str] = (),
               origin_ns: int | None = None, **options: Any) -> Runner:
        """Create the run with ``Meter.create`` and open a runner on it."""
        Meter.create(state, run_id, limits, accept=accept, origin_ns=origin_ns)
        return cls(state, **options)

    def __enter__(self) -> Runner:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _not_forked(self) -> None:
        if os.getpid() != self._process:
            raise refuse("RUNNER_FORKED", "this runner belongs to the parent process, open another one")

    def _owner_file(self, owner: str) -> Path:
        return self.state / "owners" / f"{owner}.lock"

    # ------------------------------------------------------------------------------------------- jobs

    def submit(self, request: JobRequest) -> dict:
        """Start one job and return its execution at once. An identical repeated request returns the first execution."""
        self._not_forked()
        with self._lock:
            if self._closed:
                raise refuse("RUNNER_CLOSED", "this runner is closed")
            self.boundary.check(None if request.cwd is None else str(request.cwd), self.state)
            try:
                try:
                    row = self._admit(request)
                except wc.WorkflowError as exc:
                    # The cores may belong to a client that died.
                    if exc.code != "CAPACITY_BUSY" or not self.recover():
                        raise
                    row = self._admit(request)
                if row["new"]:
                    threading.Thread(target=self._guarded, args=(request, row), name=row["execution"], daemon=True).start()
                    self._started.add(row["execution"])
                return public(row)
            except BaseException:  # also an interrupt at any point: no admitted job may stay without a thread
                self._drop_unstarted()
                raise

    def _drop_unstarted(self) -> None:
        for row in self._running():
            if row["execution"] not in self._started and self._claim(row["execution"]):
                try:
                    self._finish(row, _NOT_RELEASED)
                finally:
                    self._done[row["execution"]].set()

    def _claim(self, execution: str) -> bool:
        """Whether the caller is the one who runs or settles this execution."""
        event = threading.Event()
        return self._done.setdefault(execution, event) is event

    def _running(self) -> list[dict]:
        """This runner's own unfinished executions, by the meter."""
        return [row for row in self.meter.running() if row["owner"] == self.owner]

    def _admit(self, request: JobRequest) -> dict:
        return self.meter.admit(request, owner=self.owner, boundary=self.boundary.mode, coverage=self.boundary.coverage)

    def owns(self, execution: str) -> bool:
        """Whether this runner started the execution."""
        return self.meter.execution(execution)["owner"] == self.owner

    def wait(self, execution: str, timeout_s: float | None = None) -> dict:
        """The execution once it is reconciled, or its current state when ``timeout_s`` ends first."""
        self._not_forked()
        due = None if timeout_s is None else time.monotonic() + timeout_s
        while True:
            row = self.meter.execution(execution)
            if row["status"] in END:
                return public(row)
            if execution in self._errors:
                raise self._errors[execution]
            left = None if due is None else due - time.monotonic()
            if left is not None and left <= 0:
                return public(row)
            pause = 0.2 if left is None else min(0.2, left)
            self._ended(execution, pause)
            if row["owner"] != self.owner:
                self.recover()

    def run(self, request: JobRequest, timeout_s: float | None = None) -> dict:
        return self.wait(self.submit(request)["execution"], timeout_s)

    def cancel(self, job: str | None = None, *, execution: str | None = None) -> dict:
        """Ask the owner of a job, or of one execution, to end it. Its spend is reconciled before it becomes
        ``cancelled``."""
        return public(self.meter.request_cancel(job, execution=execution))

    def stop(self, reason: str) -> dict:
        """End the run by host decision: no admission or publication from now on. Owners cancel their jobs."""
        return self.meter.stop(reason)

    def result(self, execution: str) -> Path:
        """The published result file of a succeeded execution."""
        value = self.meter.execution(execution)["result_sha256"]
        if value is None:
            raise refuse("RESULT_MISSING", "this execution published no result")
        return self.state / "results" / value

    def receipts(self, after: int = 0) -> list[dict]:
        return self.meter.receipts(after)

    def status(self) -> dict:
        return self.meter.status()

    def close(self) -> None:
        """Cancel and settle this runner's own jobs. In a forked child this does nothing."""
        if os.getpid() != self._process:
            return
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            for row in self._running():
                if row["execution"] not in self._errors:  # its work ended, and the next client reconciles it
                    self.meter.request_cancel(execution=row["execution"])
            self._drop_unstarted()
            for execution in {*self._started, *self._done}:
                while not self._ended(execution, 0.2):
                    pass
            left = self._running()
        except BaseException:
            self._closed = False  # the jobs may still run: closing can be tried again
            raise
        _lifelines.discard(self._lifeline)
        self._lifeline.close()
        if not left:
            self._owner_file(self.owner).unlink(missing_ok=True)
        if self._errors:
            raise next(iter(self._errors.values()))

    def _ended(self, execution: str, pause_s: float) -> bool:
        """Wait a moment for the job's thread. Not ``Thread.join``: when a signal handler raises in it, Python 3.11 and
        3.12 take the thread for finished."""
        event = self._done.get(execution)
        if event is None:  # another runner owns the job, or its thread has just started
            time.sleep(pause_s)
            return False
        return event.wait(pause_s)

    # ------------------------------------------------------------------------------------------- one execution

    def _guarded(self, request: JobRequest, row: dict) -> None:
        if not self._claim(row["execution"]):
            return  # an interrupted submit() settled it
        try:
            self._execute(request, row)
        except BaseException as exc:  # noqa: BLE001 - raised again in wait() and close()
            self._errors[row["execution"]] = exc
        finally:
            self._done[row["execution"]].set()

    def _execute(self, request: JobRequest, row: dict) -> None:
        execution = row["execution"]
        folder = self.state / "executions" / execution
        outcome = self.state / "control" / f"{execution}.json"
        launch = None
        try:
            private_mkdir(folder)
            cwd = folder if request.cwd is None else Path(str(request.cwd))
            launch = self.boundary.prepare(request.argv, outcome=outcome, folder=folder, cwd=cwd,
                                           state=self.state, grace_s=self.grace_s,
                                           cpu_limit_s=math.ceil(row["allowance_us"] / 1e6) + 1, cores=request.cores)
            environment = {**os.environ, **dict.fromkeys(THREAD_VARIABLES, str(request.cores)), **request.env,
                           "OS_OPTICS_JOB_DIR": str(folder)}
            with open(folder / "stdout", "xb") as out, open(folder / "stderr", "xb") as err:
                process = subprocess.Popen(launch.argv, stdin=subprocess.PIPE, stdout=out, stderr=err, cwd=cwd,
                                           env=environment, start_new_session=True, bufsize=0)
        except Exception as exc:  # noqa: BLE001 - nothing ran, and the reservation has to end
            if launch is not None:
                bounds.remove_leaf(launch.leaf)
            failure = {"cause": "spawn_error", "error": _name(exc), "exit": None, "leftover": 0, "user_us": 0,
                       "system_us": 0, "complete": 1}
            self._finish(row, failure)
            return
        assert process.stdin is not None
        members: dict[int, supervisor.Member] = {}
        _lifelines.add(process.stdin)
        with process.stdin as control:
            row = self.meter.started(execution, leaf=launch.leaf, quota=launch.quota)
            _tell(control, b"go\n")
            asked = None
            while True:
                try:
                    process.wait(self.sample_s)
                    break
                except subprocess.TimeoutExpired:
                    pass
                live = self.boundary.live(process.pid, launch.leaf, members)
                if live is not None:
                    members = live.members or members
                reason = self.meter.sample(execution, None if live is None else live[:2],
                                           receipt_every_us=self.receipt_us, lossy=live is not None and live.lossy)
                if reason not in (None, asked):
                    _tell(control, b"term\n" if reason == "cancel_requested" else b"kill\n")
                    asked = reason
                if asked:  # a local job can stop its supervisor
                    process.send_signal(signal.SIGCONT)
        _lifelines.discard(control)
        self._finish(row, _read_outcome(outcome) or self._abandoned(row, members))

    def _abandoned(self, row: dict, members: dict[int, supervisor.Member] | None = None) -> dict:
        """The supervisor ended without an outcome. A cgroup still counts exactly. Otherwise the spend is unknown, and
        only the processes seen in the last reading can be ended."""
        if members:
            supervisor.end_known(members)
        user, system, complete = row["user_us"], row["system_us"], 0
        if row["leaf"]:
            try:
                supervisor.leaf_write(row["leaf"], "cgroup.kill", "1")
                due = time.monotonic() + supervisor.KILL_TIMEOUT_S
                while supervisor.leaf_populated(row["leaf"]) and time.monotonic() < due:
                    time.sleep(0.01)
                complete = int(not supervisor.leaf_populated(row["leaf"]))
                user, system = supervisor.read_leaf(row["leaf"])
            except OSError:
                complete = 0
        return {"cause": "supervisor_lost", "exit": None, "leftover": 0, "user_us": user, "system_us": system,
                "complete": complete}

    def _finish(self, row: dict, outcome: dict) -> dict:
        execution = row["execution"]
        folder = self.state / "executions" / execution
        produced = folder / row["result"]
        try:
            has_output = os.lstat(produced).st_size > 0
        except FileNotFoundError:
            has_output = False
        except OSError:
            has_output = True  # unreadable is not the same as absent
        staged, value = self.state / "results" / f".{execution}.{uuid.uuid4().hex}.tmp", None
        try:
            if outcome["cause"] == "exit" and outcome["exit"] == 0 and has_output:
                value = _stage(produced, staged)
            done = self.meter.finish(execution, outcome, has_output=has_output, result_sha256=value,
                                     publish=lambda: os.replace(staged, self.state / "results" / str(value)))
        finally:
            staged.unlink(missing_ok=True)
        bounds.remove_leaf(row["leaf"])
        return done

    # ------------------------------------------------------------------------------------------- restart

    def recover(self) -> list[str]:
        """Reconcile executions whose owner died. Their supervisors end the work as soon as the owner is gone."""
        self._not_forked()
        settled = []
        for row in self.meter.running():
            outcome = self.state / "control" / f"{row['execution']}.json"
            if row["owner"] == self.owner or not self._owner_gone(row["owner"], outcome):
                continue
            row = self.meter.execution(row["execution"])  # the owner can no longer change it
            if row["status"] in END:
                continue
            due = time.monotonic() + self.grace_s + 3.0
            while (found := _read_outcome(outcome)) is None and row["started_us"] is not None and time.monotonic() < due:
                time.sleep(0.05)
            if found is None and row["started_us"] is None:  # the command was never released
                found = _NOT_RELEASED
            self._finish(row, found or self._abandoned(row))
            settled.append(row["execution"])
        return settled

    def _owner_gone(self, owner: str, outcome: Path) -> bool:
        """Whether the owner's lock is free. A missing lock file proves nothing, so then only ended work counts."""
        try:
            handle = os.open(self._owner_file(owner), os.O_RDWR)
        except FileNotFoundError:
            return outcome.exists()
        try:
            _filelock.try_lock(handle)
            return True
        except OSError:
            return False
        finally:
            os.close(handle)


def _tell(control: Any, message: bytes) -> None:
    try:
        control.write(message)
    except BrokenPipeError:
        pass  # the supervisor already wrote its outcome


def _name(exc: Exception) -> str:
    import errno

    return errno.errorcode.get(getattr(exc, "errno", None) or 0, "UNKNOWN")


def _read_outcome(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="ascii"))
    except (OSError, ValueError):
        return None


def _stage(source: Path, target: Path) -> str | None:
    """Copy a regular result file and return the digest of the copied bytes. None when the job left no such file."""
    try:
        handle = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    if not stat.S_ISREG(os.fstat(handle).st_mode):
        os.close(handle)
        return None
    value = hashlib.sha256()
    with open(handle, "rb") as reader, open(target, "xb") as writer:
        while block := reader.read(1 << 20):
            value.update(block)
            writer.write(block)
        writer.flush()
        os.fsync(writer.fileno())
    return value.hexdigest()
