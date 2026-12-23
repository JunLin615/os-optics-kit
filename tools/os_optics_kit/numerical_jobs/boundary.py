"""Where a job runs and what that proves about its CPU time.

* ``local``: a supervised process tree. On Linux every orphan returns to the supervisor. The job has the user's rights,
  so nothing stops it from asking another service to work for it. It is measured and never called contained.
* ``cgroup``: additionally one cgroup-v2 leaf per job. The kernel counts and kills every process in the leaf. A
  same-user process could still move itself out.
* ``strict``: additionally a bubblewrap sandbox without cgroup access, host processes, network or service sockets, so
  the leaf cannot be left. Used only after a self-test of this very combination.

Nothing here changes machine or session settings. A leaf is created only inside a cgroup the caller names or a manager
delegated to this process.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any
import uuid

from .._tempdir import TemporaryDirectory
from . import supervisor
from .model import MODES, refuse

CGROUP_ROOT = Path("/sys/fs/cgroup")
SUPERVISOR = Path(supervisor.__file__).resolve()
_PERIOD_US = 100_000
#: Parts of the host a strict job must not see. Its own view of them is empty or private.
_MASKED = tuple(map(Path, ("/run", "/tmp", "/sys", "/proc", "/dev")))

#: Runs inside a candidate boundary: burn CPU in a detached grandchild, then try to leave.
_SELF_TEST = """
import os, sys, time
def burn(seconds):
    start = time.process_time()
    while time.process_time() - start < seconds:
        pass
if os.fork() == 0:
    os.setsid()
    if os.fork() == 0:
        burn(0.03)
        os._exit(0)
    os._exit(0)
os.wait()
if sys.argv[1] == "strict":
    problems = []
    if open("/proc/self/cgroup").read().strip() != "0::/":
        problems.append("CGROUP_ROOT_VISIBLE")
    for folder, _, files in os.walk("/sys/fs/cgroup"):
        if "cgroup.procs" in files:
            try:
                os.close(os.open(os.path.join(folder, "cgroup.procs"), os.O_WRONLY))
                problems.append("CGROUP_WRITABLE")
                break
            except OSError:
                pass
    for name, outside in zip(("cgroup", "net", "pid"), sys.argv[2:]):
        if os.readlink(f"/proc/self/ns/{name}") == outside:
            problems.append(f"{name.upper()}_NAMESPACE_SHARED")
    if [row.split(":")[0].strip() for row in open("/proc/net/dev").readlines()[2:]] not in ([], ["lo"]):
        problems.append("NETWORK_VISIBLE")
    if os.listdir("/run"):
        problems.append("SERVICE_SOCKETS_VISIBLE")
    print(" ".join(problems))
"""


@dataclass(frozen=True)
class Launch:
    """The supervisor command of one job."""

    argv: list[str]
    leaf: str | None
    quota: str  # "enforced" (the kernel limits the rate) or "declared"


@dataclass(frozen=True)
class Boundary:
    mode: str
    root: Path | None = None
    bwrap: str | None = None

    @property
    def coverage(self) -> str:
        """What the counters include."""
        if self.mode != "local":
            return "cgroup"
        return "waited_descendants" if supervisor.LINUX else "waited_children"

    def check(self, cwd: str | None, writable: Sequence[str], state: Path) -> None:
        """Refuse a named folder that would open a masked part of the host, or the run directory, to a strict job."""
        if self.mode != "strict":
            return
        for name, paths in (("cwd", [] if cwd in (None, "/") else [str(cwd)]), ("writable", writable)):
            for path in map(Path, paths):
                if path == Path("/") or any(path == m or path in m.parents or (m in path.parents and m != Path("/tmp"))
                                            for m in _MASKED):
                    raise refuse("STRICT_PATH", f"{name} would expose a part of the host that strict hides", path=str(path))
                if path == state or state in path.parents or name == "writable" and path in state.parents:
                    raise refuse("STRICT_PATH", f"{name} would open the run directory to the job it measures",
                                 path=str(path))
        for named in writable:
            if os.path.realpath(named) != named:  # an earlier job may have made it
                raise refuse("STRICT_PATH", "writable leads through a link, name the real folder", path=named)
        if cwd is not None and Path("/tmp") in Path(cwd).parents and not any(
                Path(w) in (Path(cwd), *Path(cwd).parents) for w in writable):
            raise refuse("STRICT_PATH", "a cwd below /tmp has to lie in a writable folder of the job", path=cwd)

    def prepare(self, command: Sequence[str], *, outcome: Path, folder: Path, cwd: Path, writable: Sequence[str] = (),
                state: Path | None = None, grace_s: float, cpu_limit_s: int, cores: int) -> Launch:
        words = list(command)
        if self.mode == "strict":
            assert self.bwrap is not None
            words = [*_sandbox(self.bwrap, folder, cwd, writable, state), sys.executable, "-I", "-S", str(SUPERVISOR),
                     "--hold", repr(grace_s), _expected(folder, writable, state), *words]
        leaf, quota = self._leaf(cores)
        return Launch([sys.executable, "-I", "-S", str(SUPERVISOR), str(outcome), repr(grace_s), str(cpu_limit_s),
                       leaf or "-", "held" if self.mode == "strict" else "-", *words], leaf, quota)

    def _leaf(self, cores: int) -> tuple[str | None, str]:
        """A new cgroup for one job, and whether the kernel limits its rate."""
        leaf, quota = None, "declared"
        if self.root is not None:
            path = self.root / f"os-optics-job-{uuid.uuid4().hex[:20]}"
            path.mkdir()
            leaf = str(path)
            if (path / "cpu.max").exists():
                try:
                    supervisor.leaf_write(leaf, "cpu.max", f"{cores * _PERIOD_US} {_PERIOD_US}")
                except OSError:
                    remove_leaf(leaf)
                    raise
                quota = "enforced"
        return leaf, quota

    def live(self, pid: int, leaf: str | None,
             before: dict[int, supervisor.Member] | None = None) -> supervisor.Tree | None:
        """The CPU time so far, or None where no live reading exists. ``before`` holds the members of the last one."""
        try:
            if leaf:
                return supervisor.Tree(*supervisor.read_leaf(leaf), False, {})
            return supervisor.read_tree(pid, before) if supervisor.LINUX else None
        except OSError:
            return None


def _sandbox(bwrap: str, folder: Path, cwd: Path, writable: Sequence[str], state: Path | None) -> list[str]:
    """The sandbox command. The masks come after the named folders, so nothing mounted there stays visible."""
    words = [bwrap, "--die-with-parent", "--new-session", "--unshare-user", "--disable-userns", "--unshare-pid",
             "--unshare-ipc", "--unshare-uts", "--unshare-net", "--unshare-cgroup", "--ro-bind", "/", "/", "--tmpfs", "/tmp"]
    for path in writable:
        words += ["--bind", path, path]
    words += ["--dev", "/dev", "--proc", "/proc", "--tmpfs", "/run", "--tmpfs", "/sys/fs/cgroup"]
    if state is not None:  # a job never reaches its own meter, but may read results
        words += ["--tmpfs", str(state), "--ro-bind", str(state / "results"), str(state / "results")]
    return [*words, "--bind", str(folder), str(folder), "--chdir", str(cwd), "--"]


def _expected(folder: Path, writable: Sequence[str], state: Path | None) -> str:
    """What may be writable in the sandbox. The names were checked before, but another job may replace a folder by a
    link at any time. So ``--hold`` compares the real mounts with the folders identified here, before the command."""
    inside = [] if state is None else [str(state / "results")]
    known = []
    for path in (*writable, *inside, str(folder)):
        handle = os.open(path, os.O_PATH | os.O_DIRECTORY)
        try:
            if os.readlink(f"/proc/self/fd/{handle}") != path:
                raise refuse("STRICT_PATH", "this folder was replaced after it was checked", path=path)
            found = os.fstat(handle)
            known.append([found.st_dev, found.st_ino])
        finally:
            os.close(handle)
    masks = ["/tmp", "/run", "/sys/fs/cgroup", *([] if state is None else [str(state)])]
    return json.dumps({"masks": masks, "folders": known,
                       "host_tmp": [device for _, device, point in supervisor.mounts() if point == "/tmp"]})


def remove_leaf(leaf: str | None) -> None:
    if leaf:
        try:
            os.rmdir(leaf)
        except OSError:
            pass  # already gone, or a process is stuck in it: the reading then stays incomplete


# --------------------------------------------------------------------------------------------- capabilities

def own_cgroup() -> Path | None:
    """The cgroup-v2 directory of this process."""
    try:
        rows = Path("/proc/self/cgroup").read_text(encoding="ascii").splitlines()
    except OSError:
        return None
    if len(rows) != 1 or not rows[0].startswith("0::") or not (CGROUP_ROOT / "cgroup.controllers").exists():
        return None
    return CGROUP_ROOT / rows[0][3:].lstrip("/")


def _delegated(path: Path) -> bool:
    try:
        return os.getxattr(path, "user.delegate") == b"1"  # type: ignore[attr-defined,unused-ignore]
    except (AttributeError, OSError):
        return False


def _cgroup(path: str | Path | None) -> tuple[Path | None, list[str]]:
    if not supervisor.LINUX:
        return None, ["PLATFORM"]
    root = own_cgroup() if path is None else Path(path).resolve()
    if root is None or not (root / "cgroup.procs").exists():
        return None, ["CGROUP_V2_MISSING"]
    if path is None and not _delegated(root):
        return None, ["CGROUP_NOT_DELEGATED"]
    if not os.access(root, os.W_OK) or not os.access(root / "cgroup.procs", os.W_OK):
        return None, ["CGROUP_NOT_WRITABLE"]
    return root, []


def _self_test(boundary: Boundary) -> list[str]:
    """Run one tiny job inside the boundary. An empty list is the proof that it counts, contains and settles."""
    with TemporaryDirectory(prefix="os-optics-probe-") as name:
        folder = Path(name).resolve()
        outcome = folder.parent / f"{folder.name}.json"
        launch = None
        try:
            outside = [os.readlink(f"/proc/self/ns/{name}") for name in ("cgroup", "net", "pid")]
            launch = boundary.prepare([sys.executable, "-I", "-S", "-c", _SELF_TEST, boundary.mode, *outside],
                                      outcome=outcome, folder=folder, cwd=folder, grace_s=2.0, cpu_limit_s=5, cores=1)
            assert launch.leaf is not None
            if not os.path.exists(os.path.join(launch.leaf, "cgroup.kill")):
                return ["CGROUP_KILL_MISSING"]
            with subprocess.Popen(launch.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, start_new_session=True, bufsize=0) as process:
                assert process.stdin is not None and process.stdout is not None
                process.stdin.write(b"go\n")  # closing this pipe would end the job
                printed = process.stdout.read()
                process.wait(timeout=30)
            result = json.loads(outcome.read_text(encoding="ascii"))
        except (OSError, subprocess.SubprocessError, ValueError):
            return ["SELF_TEST_FAILED"]
        finally:
            outcome.unlink(missing_ok=True)
            if launch is not None:
                remove_leaf(launch.leaf)
        if result["cause"] == "boundary_error" and result["error"]:
            return ["CGROUP_MOVE_DENIED"]
        if result["cause"] != "exit" or result["exit"] != 0:
            return ["SANDBOX_UNAVAILABLE" if boundary.mode == "strict" else "SELF_TEST_FAILED"]
        problems = printed.decode("ascii", "replace").split()
        if not result["complete"] or result["user_us"] + result["system_us"] < 30_000:
            problems.append("CPU_NOT_COUNTED")
        return problems


def examine(mode: str, cgroup: str | Path | None = None) -> tuple[Boundary | None, list[str]]:
    """The boundary when this machine proves it now, else the reasons why not."""
    if mode not in MODES:
        raise refuse("BAD_ARGUMENT", f"boundary must be auto or one of {', '.join(MODES)}")
    if os.name != "posix":
        return None, ["PLATFORM"]
    if mode == "local":
        return Boundary("local"), []
    root, gaps = _cgroup(cgroup)
    bwrap = shutil.which("bwrap") if mode == "strict" else None
    if mode == "strict" and bwrap is None:
        gaps = [*gaps, "BUBBLEWRAP_MISSING"]
    if gaps:
        return None, gaps
    found = Boundary(mode, root, bwrap)
    gaps = _self_test(found)
    return (None, gaps) if gaps else (found, [])


def select(mode: str, cgroup: str | Path | None = None) -> Boundary:
    """``auto`` takes a cgroup when one is available and falls back to ``local``. A named mode is never downgraded."""
    if mode == "auto":
        found, _ = examine("cgroup", cgroup)
        if found is not None:
            return found
        mode = "local"
    found, gaps = examine(mode, cgroup)
    if found is None:
        raise refuse("BOUNDARY_UNAVAILABLE", f"this process cannot prove the {mode} boundary here", boundary=mode,
                     gaps=gaps)
    return found


def capabilities(cgroup: str | Path | None = None) -> dict[str, Any]:
    """What each boundary offers here, with the missing parts by name."""
    report: dict[str, Any] = {"platform": sys.platform}
    for mode in MODES:
        found, gaps = examine(mode, cgroup)
        report[mode] = {"available": found is not None, "gaps": gaps,
                        "coverage": found.coverage if found else None, "contained": mode == "strict" and found is not None,
                        "live_cpu": bool(found) and supervisor.LINUX}
    return report
