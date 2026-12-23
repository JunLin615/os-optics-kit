"""One job's parent process: adopt its descendants, relay cancellation, reap everything and write the outcome.

``python -I -S supervisor.py OUTCOME GRACE_S CPU_LIMIT_S LEAF HELD COMMAND [ARG ...]`` (the runner starts it; standard library
only). Standard input is the owner's lifeline: the job starts after the line ``go``, ``term`` and ``kill`` end it, and
end of file (the owner died) kills it. On Linux the process is a child subreaper, so a descendant that left its session
or lost its parent still returns here. ``LEAF`` is a cgroup-v2 directory for the job, or ``-``. ``HELD`` is ``held`` when COMMAND ends in ``--hold``, or ``-``.

``supervisor.py --hold GRACE_S COMMAND [ARG ...]`` is the first process inside a sandbox. A sandbox ends with its first
process, so this one waits for the helpers of the command. It reports the wait status of the command, and whether helpers
outlasted the grace, through file descriptor 3.

``OUTCOME`` receives one JSON object after the last descendant ended: the cause, the exit code of the command (negative
for a signal) and the CPU time of the job tree. This process's own CPU time is not part of it.
"""

from __future__ import annotations

import errno
import os
import select
import signal
import sys
import time
from typing import NamedTuple

LINUX = sys.platform.startswith("linux")
PR_SET_PDEATHSIG, PR_SET_DUMPABLE, PR_SET_CHILD_SUBREAPER = 1, 4, 36
#: How long repeated SIGKILLs may take before the outcome is written as incomplete (a process stuck in the kernel).
KILL_TIMEOUT_S = 30.0
#: How long a sandbox may outlast its killed jobs. It normally ends by itself as soon as it has reaped them.
SANDBOX_REAP_S = 0.5
#: How long killed jobs may take to give back their memory before their sandbox is killed over them.
SANDBOX_WAIT_S = 5.0
PF_EXITING = 0x4
HELD_FD = 3
#: Python changes some of these. A command starts with the defaults of the system.
_DEFAULTS = [getattr(signal, name) for name in ("SIGCHLD", "SIGTERM", "SIGINT", "SIGHUP", "SIGPIPE", "SIGXFSZ")
             if hasattr(signal, name)]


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


def _ended_process(fields: list[str]) -> bool:
    """Whether only the entry is left. The first thread of a process can end before the others."""
    return fields[0] in "ZX" and int(fields[17]) < 2


def _children(pid: int) -> list[int]:
    found: list[int] = []
    try:
        tasks = os.listdir(f"/proc/{pid}/task")
    except OSError:
        return found  # the process ended
    for task in tasks:
        try:
            with open(f"/proc/{pid}/task/{task}/children", encoding="ascii") as handle:
                found += map(int, handle.read().split())
        except OSError:
            pass  # this thread ended
    return found


def gaps() -> list[str]:
    """What this Linux process lacks to find and end every descendant. A container or an old kernel may refuse it."""
    missing = []
    try:
        handle = os.pidfd_open(os.getpid())  # type: ignore[attr-defined,unused-ignore]
        try:
            signal.pidfd_send_signal(handle, 0)  # type: ignore[attr-defined,unused-ignore]
        finally:
            os.close(handle)
    except (AttributeError, OSError):
        missing.append("PIDFD_UNAVAILABLE")
    if not os.path.exists("/proc/thread-self/children"):
        missing.append("PROC_CHILDREN_MISSING")
    return missing


def _discards_children(pid: int) -> bool:
    """Whether a process ignores SIGCHLD. The kernel then drops the CPU time of its children instead of adding it.

    The kernel itself sets this in the first process of a process-ID namespace while that process ends. Time is then
    lost only when it leaves children behind."""
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.startswith("SigIgn:"):
                    if not int(line.split()[1], 16) >> (signal.SIGCHLD - 1) & 1:
                        return False
                    fields = _stat(pid)
                    if fields is None:
                        return False
                    ending = _ended_process(fields) or int(fields[6]) & PF_EXITING and int(fields[17]) < 2
                    return not ending or bool(_children(pid))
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


def _send(pid: int, start: str, number: int) -> None:
    """Signal a process through a pidfd, after checking that it is still the one that was read."""
    try:
        handle = os.pidfd_open(pid)  # type: ignore[attr-defined,unused-ignore]
    except OSError:
        return
    try:
        fields = _stat(pid)
        if fields is not None and fields[19] == start:
            signal.pidfd_send_signal(handle, number)  # type: ignore[attr-defined,unused-ignore]
    except OSError:
        pass
    finally:
        os.close(handle)


def _descendants() -> dict[int, tuple[int, str, bool]]:
    """Parent, start and sandbox name of every living descendant, a parent before its children."""
    found: dict[int, tuple[int, str, bool]] = {}
    seen, pending = {os.getpid()}, _children(os.getpid())
    while pending:
        pid = pending.pop()
        fields = None if pid in seen else _stat(pid)
        if fields is None or int(fields[1]) not in seen:
            continue
        seen.add(pid)
        pending += _children(pid)
        if not _ended_process(fields):
            found[pid] = int(fields[1]), fields[19], _is_sandbox(pid)
    return found


def _ask_tree() -> None:
    """SIGTERM to every descendant except a sandbox, which would take its jobs along before their grace."""
    for pid, (_, start, sandbox) in _descendants().items():
        if not sandbox:
            _send(pid, start, signal.SIGTERM)


def _kill_tree(sandboxes: bool) -> bool:
    """Kill every descendant. Returns whether a process other than a sandbox was still there.

    A sandbox ends as soon as its command ends, and the kernel discards the CPU time of whatever is left in its
    process-ID namespace. Unless ``sandboxes``, its processes are therefore killed first, its command is only stopped
    until they are gone, and the sandbox itself is left to end by itself."""
    tree = _descendants()
    first: dict[int, int] = {}  # sandbox -> its command: the oldest child
    for pid, (parent, start, sandbox) in tree.items():
        if not sandbox and parent in tree and tree[parent][2]:
            known = first.get(parent)
            if known is None or (int(start), pid) < (int(tree[known][1]), known):
                first[parent] = pid
    busy = set()  # sandboxes that hold a living process besides their command
    for pid in tree:
        above = tree[pid][0]
        while above in tree:
            if first.get(above, pid) != pid:
                busy.add(above)
            above = tree[above][0]
    held = {command for box, command in first.items() if box in busy}
    for pid, (_, start, sandbox) in tree.items():
        if sandboxes or not sandbox:
            _send(pid, start, signal.SIGSTOP if pid in held and not sandboxes else signal.SIGKILL)
    return any(not sandbox for _, _, sandbox in tree.values())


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


def hold(grace_s: float, command: list[str]) -> int:
    """Run the command, wait for its helpers and report on ``HELD_FD``."""
    os.set_inheritable(HELD_FD, False)
    _prctl(PR_SET_CHILD_SUBREAPER, 1)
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
        return hold(float(argv[1]), argv[2:])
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
    emptied: float | None = None  # since when only sandboxes are left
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
                    _ask_tree()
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
                over = now - killing >= SANDBOX_WAIT_S or emptied is not None and now - emptied >= SANDBOX_REAP_S
                if _kill_tree(over):
                    emptied = None
                elif emptied is None:
                    emptied = now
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
