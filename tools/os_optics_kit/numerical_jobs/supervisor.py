"""One job's parent process: adopt its descendants, relay cancellation, reap everything and write the outcome.

``python -I -S supervisor.py OUTCOME GRACE_S CPU_LIMIT_S LEAF HELD COMMAND [ARG ...]`` (the runner starts it; standard library
only). Standard input is the owner's lifeline: the job starts after the line ``go``, ``term`` and ``kill`` end it, and
end of file (the owner died) kills it. On Linux the process is a child subreaper, so a descendant that left its session
or lost its parent still returns here. ``LEAF`` is a cgroup-v2 directory for the job, or ``-``. ``HELD`` is ``held`` when COMMAND ends in ``--hold``, or ``-``.

``supervisor.py --hold GRACE_S EXPECTED COMMAND [ARG ...]`` is the first process inside a sandbox. It runs the command
only when the mounts are the ones ``EXPECTED`` describes. A sandbox ends with its first
process, so this one waits for the helpers of the command. It reports the wait status of the command, and whether helpers
outlasted the grace, through file descriptor 3.

``OUTCOME`` receives one JSON object after the last descendant ended: the cause, the exit code of the command (negative
for a signal) and the CPU time of the job tree. This process's own CPU time is not part of it.
"""

from __future__ import annotations

import errno
import os
import re
import select
import signal
import sys
import time
from typing import NamedTuple

LINUX = sys.platform.startswith("linux")
PR_SET_PDEATHSIG, PR_SET_DUMPABLE, PR_SET_CHILD_SUBREAPER = 1, 4, 36
#: How long repeated SIGKILLs may take before the outcome is written as incomplete (a process stuck in the kernel).
KILL_TIMEOUT_S = 30.0
HELD_FD = 3
#: Python changes some of these. A command starts with the defaults of the system.
_DEFAULTS = (signal.SIGCHLD, signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGPIPE, signal.SIGXFSZ)


def _prctl(option: int, value: int) -> bool:
    import ctypes

    try:
        return ctypes.CDLL(None, use_errno=True).prctl(option, value, 0, 0, 0) == 0
    except (AttributeError, OSError):
        return False


# --------------------------------------------------------------------------------------------- process tree (Linux)

def _stat(pid: int) -> list[str] | None:
    """The fields of /proc/PID/stat after the command name: state, parent, ..."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as handle:
            return handle.read().rpartition(")")[2].split()
    except OSError:
        return None


def _children(pid: int) -> list[int]:
    found: list[int] = []
    try:
        for task in os.listdir(f"/proc/{pid}/task"):
            with open(f"/proc/{pid}/task/{task}/children", encoding="ascii") as handle:
                found += map(int, handle.read().split())
    except OSError:
        pass  # the process ended
    return found


def _discards_children(pid: int) -> bool:
    """Whether a process ignores SIGCHLD. The kernel then drops the CPU time of its children instead of adding it."""
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.startswith("SigIgn:"):
                    return bool(int(line.split()[1], 16) >> (signal.SIGCHLD - 1) & 1)
    except OSError:
        pass
    return False


class Member(NamedTuple):
    """One process of a reading. Times are clock ticks."""

    start: str
    parent: int
    reaped: int  # what it inherited from children it waited for
    total: int


class Tree(NamedTuple):
    """One reading of a job tree: a lower bound with clock-tick resolution."""

    user_us: int
    system_us: int
    lossy: bool  # a member discards the CPU time of its children
    members: dict[int, Member]


def _discarded(before: dict[int, Member], members: dict[int, Member]) -> bool:
    """Whether the time of a child that ended since the last reading did not reach its parent, as with SA_NOCLDWAIT."""
    gone: dict[int, int] = {}
    for pid, old in before.items():
        if pid not in members or members[pid].start != old.start:
            fields = _stat(pid)
            if fields is None or fields[19] != old.start:
                gone[old.parent] = gone.get(old.parent, 0) + old.total
    for parent, ticks in gone.items():
        known, fields = before.get(parent), _stat(parent)
        # The children of a parent that ended belong to the supervisor. Two ticks are lost to rounding.
        if known and fields and fields[19] == known.start and fields[0] not in "ZX" and (
                int(fields[13]) + int(fields[14]) - known.reaped < ticks - 2):
            return True
    return False


def read_tree(supervisor: int, before: dict[int, Member] | None = None) -> Tree | None:
    """The job tree below a supervisor. Each parent is read before its children, so a child reaped in between is missed
    until the next reading and never counted twice. ``before`` holds the members of the previous reading."""
    top = _stat(supervisor)
    if top is None:
        return None
    user, system, lossy = int(top[13]), int(top[14]), False
    members: dict[int, Member] = {}
    pending, seen = _children(supervisor), {supervisor}
    while pending:
        pid = pending.pop()
        fields = None if pid in seen else _stat(pid)
        if fields is None or int(fields[1]) not in seen:
            continue
        seen.add(pid)
        lossy = lossy or _discards_children(pid)
        own_user, own_system, child_user, child_system = map(int, fields[11:15])
        members[pid] = Member(fields[19], int(fields[1]), child_user + child_system,
                              own_user + own_system + child_user + child_system)
        user += own_user + child_user
        system += own_system + child_system
        pending += _children(pid)
    tick = 1_000_000 // os.sysconf("SC_CLK_TCK")
    return Tree(user * tick, system * tick, lossy or _discarded(before or {}, members), members)


def end_known(members: dict[int, Member]) -> None:
    """Kill processes recorded in an earlier reading, with their present children. A reused process ID is left alone."""
    pending = [(pid, member.start) for pid, member in members.items()]
    done: set[int] = set()
    while pending:
        pid, start = pending.pop()
        if pid in done:
            continue
        done.add(pid)
        try:
            handle = os.pidfd_open(pid)  # type: ignore[attr-defined,unused-ignore]
        except OSError:
            continue
        try:
            fields = _stat(pid)
            if fields is not None and fields[19] == start:
                for child in _children(pid):
                    below = _stat(child)
                    if below is not None and int(below[1]) == pid:
                        pending.append((child, below[19]))
                signal.pidfd_send_signal(handle, signal.SIGKILL)  # type: ignore[attr-defined,unused-ignore]
        except OSError:
            pass
        finally:
            os.close(handle)


def _is_sandbox(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as handle:
            return handle.read().strip() == "bwrap"
    except OSError:
        return False


def _signal_tree(number: int) -> None:
    """Signal every descendant through a pidfd, after checking that it still belongs to this tree.

    A sandbox process is not asked to end: it would take its jobs along before their grace."""
    seen, pending = {os.getpid()}, _children(os.getpid())
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        try:
            handle = os.pidfd_open(pid)  # type: ignore[attr-defined,unused-ignore]
        except OSError:
            continue
        try:
            fields = _stat(pid)
            if fields is None or int(fields[1]) not in seen:
                continue
            seen.add(pid)
            pending += _children(pid)
            if number == signal.SIGKILL or not _is_sandbox(pid):
                signal.pidfd_send_signal(handle, number)  # type: ignore[attr-defined,unused-ignore]
        except OSError:
            pass
        finally:
            os.close(handle)


# --------------------------------------------------------------------------------------------- cgroup leaf

def read_leaf(leaf: str) -> tuple[int, int]:
    """User and system time of a cgroup-v2 leaf, every process that ever ran in it included."""
    with open(os.path.join(leaf, "cpu.stat"), encoding="ascii") as handle:
        rows = dict(line.split() for line in handle)
    return int(rows["user_usec"]), int(rows["system_usec"])


def leaf_populated(leaf: str) -> bool:
    with open(os.path.join(leaf, "cgroup.events"), encoding="ascii") as handle:
        return dict(line.split() for line in handle)["populated"] != "0"


def leaf_write(leaf: str, name: str, value: str) -> None:
    handle = os.open(os.path.join(leaf, name), os.O_WRONLY)
    try:
        os.write(handle, value.encode("ascii"))
    finally:
        os.close(handle)


# --------------------------------------------------------------------------------------------- supervision

def _write_outcome(path: str, **values: object) -> None:
    body = ",".join(f'"{key}":' + (f'"{value}"' if isinstance(value, str) else "null" if value is None else str(value))
                    for key, value in values.items())
    handle = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(handle, ("{" + body + "}\n").encode("ascii"))
        os.fsync(handle)
    finally:
        os.close(handle)
    os.replace(path + ".tmp", path)


def _ended() -> dict[str, object]:
    return {"ended_ns": time.monotonic_ns(), "ended_utc_ns": time.time_ns()}


def _start(command: list[str], leaf: str | None, cpu_limit_s: int, held: bool) -> tuple[int, int, int]:
    """Fork the job. Returns its process id, a pipe that stays empty when the command was executed and the pipe on
    which ``--hold`` reports."""
    parent = os.getpid()
    report, failure = os.pipe()
    holding, holder = os.pipe()
    pid = os.fork()
    if pid:
        os.close(failure)
        os.close(holder)
        return pid, report, holding
    stage = "boundary"
    try:
        os.setsid()
        signal.set_wakeup_fd(-1)
        for number in _DEFAULTS:
            signal.signal(number, signal.SIG_DFL)
        if LINUX:
            _prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
            if os.getppid() != parent:
                os._exit(127)
        if leaf:
            leaf_write(leaf, "cgroup.procs", "0")
        if cpu_limit_s:
            import resource

            hard = resource.getrlimit(resource.RLIMIT_CPU)[1]
            limit = cpu_limit_s if hard == resource.RLIM_INFINITY else min(cpu_limit_s, hard)
            resource.setrlimit(resource.RLIMIT_CPU, (limit, limit))
        os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
        if held:
            if failure == HELD_FD:
                failure = os.dup(failure)
            os.dup2(holder, HELD_FD)
            os.set_inheritable(HELD_FD, True)  # also when it already had this number
        stage = "spawn"
        os.execvp(command[0], command)
    except OSError as exc:
        os.write(failure, f"{stage} {errno.errorcode.get(exc.errno or 0, 'UNKNOWN')}".encode("ascii"))
    finally:
        os._exit(127)
    raise AssertionError("unreachable")


def _signal_group(group: int, number: int) -> bool:
    """Signal the job's process group (0: only ask). False when it has no process."""
    try:
        os.killpg(group, number)
        return True
    except OSError:
        return False


def mounts() -> list[tuple[str, str, str]]:
    """Mount ID, device and mount point of each mount, in the order in which they were made."""
    with open("/proc/self/mountinfo", "rb") as handle:
        rows = [line.split() for line in handle]
    return [(row[0].decode(), row[2].decode(),
             os.fsdecode(re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), row[4]))) for row in rows]


def _mounts_as_expected(expected: dict) -> bool:
    """Whether each mount made after the read-only view of the host is a mask, made once, or an identified folder."""
    masks = dict.fromkeys(expected["masks"], 0)
    rows = mounts()
    while rows and (rows[0][2] != "/tmp" or rows[0][1] in expected["host_tmp"]):
        rows.pop(0)  # the view of the host, which ends with the sandbox's own /tmp
    for number, _, point in rows:
        if point in masks:
            masks[point] += 1
            continue
        if point.split("/")[1] in ("dev", "proc"):
            continue  # made for the sandbox after every named folder
        try:
            handle = os.open(point, os.O_PATH | os.O_DIRECTORY)
        except OSError:
            return False
        try:
            found = os.fstat(handle)
            with open(f"/proc/self/fdinfo/{handle}", encoding="ascii") as info:
                reached = dict(line.split(":", 1) for line in info)["mnt_id"].strip()
        finally:
            os.close(handle)
        # The name may lead elsewhere by now, so the folder counts only when it is reached through this very mount.
        if reached != number or [found.st_dev, found.st_ino] not in expected["folders"]:
            return False
    return all(count == 1 for count in masks.values())


def hold(grace_s: float, expected: dict, command: list[str]) -> int:
    """Run the command, wait for its helpers and report on ``HELD_FD``."""
    os.set_inheritable(HELD_FD, False)
    _prctl(PR_SET_CHILD_SUBREAPER, 1)
    if not _mounts_as_expected(expected):
        os.write(HELD_FD, b"refused")
        return 1
    _prctl(PR_SET_DUMPABLE, 0)  # the command cannot open this process's report
    signal.signal(signal.SIGTERM, lambda *_: None)
    leader = os.fork()
    if leader == 0:
        try:
            for number in _DEFAULTS:
                signal.signal(number, signal.SIG_DFL)
            os.execvp(command[0], command)
        finally:
            os._exit(127)
    status: int | None = None
    due, leftover = 0.0, 0
    while True:
        try:
            pid, code = os.waitpid(-1, 0 if status is None else os.WNOHANG)
        except ChildProcessError:
            break
        if pid == leader:
            status, due = code, time.monotonic() + grace_s
        elif pid == 0:
            if time.monotonic() >= due:
                leftover = 1
                break
            time.sleep(0.01)
    os.write(HELD_FD, f"{status} {leftover}".encode("ascii"))
    return 0


def main(argv: list[str]) -> int:
    if argv[0] == "--hold":
        import json

        return hold(float(argv[1]), json.loads(argv[2]), argv[3:])
    import resource

    outcome, grace_s, cpu_limit_s = argv[0], float(argv[1]), int(argv[2])
    leaf, held, command = None if argv[3] == "-" else argv[3], argv[4] == "held", argv[5:]
    wake, waker = os.pipe()
    os.set_blocking(wake, False)
    os.set_blocking(waker, False)
    signal.set_wakeup_fd(waker, warn_on_full_buffer=False)
    signal.signal(signal.SIGCHLD, lambda *_: None)
    asked = {"kill": False}
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda *_: asked.update(kill=True))
    adopts = LINUX and _prctl(PR_SET_CHILD_SUBREAPER, 1)

    buffer = b""
    while b"\n" not in buffer:
        data = os.read(0, 64)
        if not data or asked["kill"]:
            _write_outcome(outcome, cause="not_released", exit=None, leftover=0, user_us=0, system_us=0, complete=1,
                           **_ended())
            return 0
        buffer += data
    leader, report, holding = _start(command, leaf, cpu_limit_s, held)
    buffer = buffer.partition(b"\n")[2]

    status: int | None = None
    cause, leftover, complete = "exit", 0, 1
    due: float | None = None  # when the tree is killed (again)
    killing: float | None = None  # when killing started
    lifeline = True
    while True:
        while True:
            try:
                pid, code = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                childless = True
                break
            if pid == 0:
                childless = False
                break
            if pid == leader:
                status = code
                if due is None:  # let its helpers finish by themselves
                    due = time.monotonic() + grace_s
        if status is not None and childless and not (leaf and leaf_populated(leaf)) and (
                adopts or not _signal_group(leader, 0)):
            break
        *lines, buffer = buffer.split(b"\n")
        if asked["kill"]:
            lines.append(b"kill")
            asked["kill"] = False
        for line in lines:
            if killing is None and line in (b"kill", b"lost"):
                cause = cause if status is not None else "owner_lost" if line == b"lost" else "kill"
                due = time.monotonic()
            elif killing is None and line == b"term" and cause == "exit" and status is None:
                cause, due = "term", time.monotonic() + grace_s
                if adopts:
                    _signal_tree(signal.SIGTERM)
                else:
                    _signal_group(leader, signal.SIGTERM)
        now = time.monotonic()
        if due is not None and now >= due:
            if killing is None:
                killing = now
                leftover = int(status is not None)
            elif now - killing > KILL_TIMEOUT_S:
                complete = 0
                break
            if leaf:
                leaf_write(leaf, "cgroup.kill", "1")
            if adopts:
                _signal_tree(signal.SIGKILL)
            else:
                _signal_group(leader, signal.SIGKILL)
            due = now + 0.05
        timeout = 1.0 if due is None else max(0.0, min(1.0, due - now))
        # A cgroup empties a moment after its last process was reaped, without another signal.
        if status is not None and childless:
            timeout = 0.01
        ready, _, _ = select.select([wake] + [0] * lifeline, [], [], timeout)
        if wake in ready:
            try:
                os.read(wake, 4096)
            except BlockingIOError:
                pass
        if 0 in ready:
            data = os.read(0, 64)
            lifeline = bool(data)
            buffer += data or b"\nlost\n"

    failure = os.read(report, 128).decode("ascii")
    error = None
    if failure and cause == "exit":
        stage, _, error = failure.partition(" ")
        cause = f"{stage}_error"
    reported = os.read(holding, 64).split() if childless else []
    if len(reported) == 2 and reported[0].isdigit() and reported[1] in (b"0", b"1"):
        status, leftover = int(reported[0]), leftover | int(reported[1])
    elif held and cause == "exit":  # the sandbox never ran the command
        cause = "boundary_error"
    if leaf:
        user_us, system_us = read_leaf(leaf)
    else:
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        user_us, system_us = round(usage.ru_utime * 1e6), round(usage.ru_stime * 1e6)
    _write_outcome(outcome, cause=cause, exit=None if status is None else os.waitstatus_to_exitcode(status),
                   leftover=leftover, user_us=user_us, system_us=system_us, complete=complete, error=error,
                   **_ended())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
