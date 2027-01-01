"""Real child processes under the numerical job runner: CPU time, descendants, cancellation and limits."""
from __future__ import annotations

from dataclasses import replace
import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

import pytest

from os_optics_kit import workflow_common as wc
from os_optics_kit.numerical_jobs import Limits, Runner, boundary as bounds, ledger_receipts, runner as runners
from tests.numerical_jobs_fixtures import alive, bound, folder, job, linux, spent, until

pytestmark = pytest.mark.skipif(os.name != "posix", reason="numerical jobs need a POSIX system")


@pytest.fixture
def start(tmp_path):
    def create(budget=60_000_000, wall=None, cores=4, **options):
        options = {"boundary": "local", "grace_s": 0.3, "sample_s": 0.02, "receipt_s": 0.05, **options}
        return Runner.create(tmp_path / "run", "demo", Limits(budget, wall, cores), **options)
    return create


@linux
@pytest.mark.parametrize("mode", ["local", "cgroup", "strict"])
def test_a_real_child_and_its_detached_descendant_are_charged(start, mode):
    detached = """
burn(0.10)
if os.fork() == 0:
    os.setsid()
    if os.fork() == 0:
        burn(0.15)
    os._exit(0)
os.wait()
print("done")
"""
    limits = bound(mode)
    with start(**limits, grace_s=5) as runner:
        row = runner.run(job("a", detached))
        assert (row["status"], row["complete"], row["boundary"]) == ("succeeded", True, mode)
        assert 250_000 <= spent(row) < 600_000 and row["wall_us"] >= 200_000
        assert runner.result(row["execution"]).read_text() == "done\n"
        assert runner.receipts()[-1]["args"]["verified"] is (mode == "strict")
        assert runner.status()["spent_us"] == spent(row)
        if limits["cgroup"]:
            assert not list(limits["cgroup"].glob("os-optics-job-*"))


#: A process that takes a while to give back its memory, after its parent is gone already.
LARGE = "\ndef large():\n    held = bytearray(300 << 20); held[::4096] = b'x' * len(held[::4096]); burn(60)\n"


@linux
@pytest.mark.parametrize("code", [
    pytest.param("burn(60)", id="alone"),
    pytest.param(LARGE + "if os.fork() == 0: large()\nos.wait()", id="wrapper"),
    pytest.param(LARGE + "if os.fork() == 0:\n    if os.fork() == 0: large()\n    os._exit(0)\nos.wait()\ntime.sleep(60)",
                 id="orphan"),
    pytest.param("while True:\n    if os.fork() == 0: burn(60)\n    os.wait()", id="respawning")])
def test_a_killed_job_in_its_own_sandbox_is_charged_in_full(start, code):
    """The caller's sandbox has its own process-ID namespace. It ends with its command, and CPU time in it is lost."""
    box = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--unshare-pid", "--proc", "/proc", "--die-with-parent", "--"]
    if not shutil.which("bwrap") or subprocess.run([*box, "true"], capture_output=True).returncode:
        pytest.skip("no bubblewrap sandbox here")
    with start(budget=600_000, accept=["local"]) as runner:
        rows = [runner.submit(replace(work, argv=[*box, *work.argv])) for work in (job("a", code), job("b", code))]
        ended = [runner.wait(row["execution"], 20) for row in rows]
        assert [(row["status"], row["complete"]) for row in ended] == [("cancelled", True)] * 2
        assert sum(map(spent, ended)) >= 600_000
        final = [receipt["args"] for receipt in runner.receipts() if receipt["args"]["status"] != "running"]
        assert [args["verified"] for args in final] == [True, True]


@linux
def test_a_sandbox_outlasts_its_killed_job_only_briefly(start, tmp_path):
    """A stand-in with the sandbox's process name, so that the order is also checked where bubblewrap is missing."""
    seen = tmp_path / "reaped"
    code = f"""
import ctypes
ctypes.CDLL(None).prctl(15, b"bwrap", 0, 0, 0)
if os.fork() == 0:
    ctypes.CDLL(None).prctl(15, b"work", 0, 0, 0)
    burn(60)
os.wait()
open({str(seen)!r}, "w").close()
time.sleep(60)
"""
    with start() as runner:
        row = runner.run(job("a", code, remaining_us=200_000), 20)
        assert (row["status"], row["complete"], seen.exists()) == ("cancelled", True, True)


@linux
@pytest.mark.parametrize("mode", ["cgroup", "strict"])
def test_kernel_boundaries_give_a_grace_and_end_leftovers(start, mode):
    tidy = """
folder = os.environ["OS_OPTICS_JOB_DIR"]
def leave(*_):
    time.sleep(0.05)
    open(folder + "/tidied", "w").close()
    os._exit(1)
signal.signal(signal.SIGTERM, leave)
open(folder + "/up", "w").close()
time.sleep(60)
"""
    left = "pid = os.fork()\nif pid == 0:\n    os.setsid(); time.sleep(60)\nprint('early')"
    with start(**bound(mode)) as runner:
        row = runner.submit(job("tidy", tidy))
        until((folder(runner, row) / "up").exists)
        runner.cancel("tidy")
        assert runner.wait(row["execution"], 20)["status"] == "cancelled" and (folder(runner, row) / "tidied").exists()
        row = runner.run(job("left", left), 20)
        assert (row["status"], row["reason"], row["result_sha256"]) == ("failed", "descendants_left", None)
        row = runner.run(job("limit", "burn(60)", remaining_us=100_000), 20)
        assert (row["status"], row["reason"]) == ("cancelled", "job_cpu_limit") and spent(row) >= 100_000


def test_a_named_exit_code_still_carries_a_result(start):
    """A command may report a verdict on the design in its exit code. Only the caller knows which codes those are."""
    with start(accept=["local"]) as runner:
        row = runner.run(job("missed", "print('below the limit'); sys.exit(1)", result_exits=(2, 1)))
        assert (row["status"], row["exit_code"], row["reason"]) == ("succeeded", 1, None)
        assert runner.result(row["execution"]).read_text() == "below the limit\n"
        final = runner.receipts()[-1]["args"]
        assert (final["status"], final["verified"], final["result_sha256"]) == ("succeeded", True, row["result_sha256"])
        for name, code, exits, reason in (("crash", "raise SystemExit('broken')", (1,), "exit"),
                                          ("refused", "print('x'); sys.exit(4)", (1, 2, 3), "exit"),
                                          ("unnamed", "print('x'); sys.exit(1)", (), "exit")):
            row = runner.run(job(name, code, result_exits=exits))
            assert (row["status"], row["reason"], row["result_sha256"]) == ("failed", reason, None), name
        with pytest.raises(wc.WorkflowError, match="one exit code"):
            job("both", "pass", result_exits=(75,))


def test_failed_children_are_charged_and_publish_nothing(start):
    with start() as runner:
        row = runner.run(job("bad", "print('partial'); burn(0.05); sys.exit(3)"))
        assert (row["status"], row["exit_code"], row["result_sha256"]) == ("failed", 3, None)
        assert spent(row) >= 50_000
        missing = runner.run(job("missing", "", argv=["/no/such/solver"]))
        assert (missing["status"], missing["reason"]) == ("failed", "spawn_error")
        assert not list((runner.state / "results").iterdir())


@linux
def test_cancel_ends_only_owned_work_and_keeps_its_cpu(start):
    bystander = subprocess.Popen([sys.executable, "-I", "-S", "-c", "import time; time.sleep(60)"])
    stubborn = """
signal.signal(signal.SIGTERM, signal.SIG_IGN)
child = os.fork()
if child == 0:
    os.setsid()
open(os.path.join(os.environ["OS_OPTICS_JOB_DIR"], "child" if child == 0 else "leader"), "w").write(str(os.getpid()))
burn(60)
"""
    try:
        with start(cores=2) as runner:
            other = runner.submit(job("other", "time.sleep(0.6); print(1)"))
            row = runner.submit(job("a", stubborn))
            files = [folder(runner, row) / name for name in ("leader", "child")]
            until(lambda: all(p.exists() and p.read_text() for p in files))
            until(lambda: runner.status()["spent_us"] > 50_000)
            assert runner.cancel("a")["status"] == "running"
            done = runner.wait(row["execution"], 20)
            assert (done["status"], done["reason"], done["complete"]) == ("cancelled", "cancel_requested", True)
            assert spent(done) >= 50_000
            assert not any(alive(int(p.read_text())) for p in files)
            assert runner.cancel("a")["status"] == "cancelled"
            assert bystander.poll() is None and runner.wait(other["execution"], 20)["status"] == "succeeded"
    finally:
        bystander.kill()
        bystander.wait()


@linux
def test_concurrent_jobs_of_two_runners_reach_one_budget(start):
    with start(budget=400_000) as one, Runner(one.state, boundary="local", sample_s=0.02) as two:
        rows = [one.submit(job("a", "burn(60)")), two.submit(job("b", "burn(60)"))]
        done = [r.wait(row["execution"], 20) for r, row in zip((one, two), rows)]
        assert [(d["status"], d["reason"]) for d in done] == [("cancelled", "run_stopped")] * 2
        status = one.status()
        assert status["spent_us"] == sum(map(spent, done)) == 400_000 + status["overrun_us"]
        assert all(spent(d) > 0 for d in done) and 0 <= status["overrun_us"] < 1_000_000
        assert (status["first_stop"]["limits"], status["first_stop"]["spent_us"]) == (["cpu"], 400_000)
        with pytest.raises(wc.WorkflowError) as error:
            two.submit(job("c", "print(1)"))
        assert error.value.code == "RUN_STOPPED"


def test_wall_time_ends_sleeping_work_without_spending_cpu(start):
    with start(wall=700_000) as runner:
        row = runner.run(job("sleeper", "time.sleep(60)"), 20)
        assert (row["status"], row["reason"]) == ("cancelled", "run_stopped")
        assert spent(row) < 300_000 and runner.status()["first_stop"]["limits"] == ["wall"]


@linux
def test_a_job_limit_does_not_stop_the_run(start):
    with start() as runner:
        row = runner.run(job("small", "burn(60)", remaining_us=100_000), 20)
        assert (row["status"], row["reason"]) == ("cancelled", "job_cpu_limit")
        assert runner.run(job("next", "print(1)"))["status"] == "succeeded"


def test_one_retry_after_a_temporary_failure(start, tmp_path):
    flag = tmp_path / "flag"
    code = f"""
if os.path.exists({str(flag)!r}):
    print("ok")
else:
    open({str(flag)!r}, "w").close()
    sys.exit(75)
"""
    with start() as runner:
        first = runner.run(job("a", code))
        assert first["status"] == "transient"
        assert runner.run(job("a", code)) == first  # a repeat is no retry
        second = runner.run(job("a", code, attempt=2))
        assert second["status"] == "succeeded" and second["execution"] != first["execution"]
        assert runner.run(job("a", code, attempt=2)) == second
        assert runner.status()["spent_us"] == spent(first) + spent(second)


@linux
def test_leftover_descendants_are_ended_and_fail_the_job(start):
    code = """
pid = os.fork()
if pid == 0:
    os.setsid()
    time.sleep(60)
print(pid)
"""
    with start() as runner:
        row = runner.run(job("a", code), 20)
        assert (row["status"], row["reason"], row["complete"]) == ("failed", "descendants_left", True)
        assert not alive(int((folder(runner, row) / "stdout").read_text()))


IGNORED = """
signal.signal(signal.SIGCHLD, signal.SIG_IGN)
while True:
    if os.fork() == 0:
        burn(0.015)
        os._exit(0)
    time.sleep(0.02)
"""
NO_WAIT = """
import ctypes
class Action(ctypes.Structure):  # SA_NOCLDWAIT with the default handler, which no process status shows
    _fields_ = [("handler", ctypes.c_void_p), ("mask", ctypes.c_ulong * 16), ("flags", ctypes.c_int),
                ("restorer", ctypes.c_void_p)]
assert ctypes.CDLL(None).sigaction(signal.SIGCHLD, ctypes.byref(Action(None, (ctypes.c_ulong * 16)(), 2, None)), None) == 0
while True:
    if os.fork() == 0:
        burn(0.15)
        os._exit(0)
    time.sleep(0.2)
"""


@linux
@pytest.mark.parametrize("code", [IGNORED, NO_WAIT], ids=["ignored", "no_wait"])
def test_work_whose_cpu_is_discarded_ends_and_is_never_called_complete(start, code):
    with start() as runner:
        row = runner.run(job("a", code), 20)
        assert (row["status"], row["reason"], row["complete"]) == ("cancelled", "cpu_uncountable", False)
        assert runner.status()["spend"] == "lower_bound" and not runner.receipts()[-1]["args"]["verified"]


@linux
def test_many_short_children_that_are_waited_for_count_in_full(start):
    code = """
for _ in range(8):
    for _ in range(3):
        if os.fork() == 0:
            if os.fork() == 0:
                burn(0.02)
                os._exit(0)
            burn(0.02)
            os._exit(0)
    for _ in range(3):
        os.wait()
print(1)
"""
    with start() as runner:
        row = runner.run(job("a", code), 30)
        assert (row["status"], row["complete"]) == ("succeeded", True) and spent(row) >= 900_000


@linux
def test_a_job_that_stops_its_supervisor_still_meets_its_limit(start):
    with start() as runner:
        row = runner.run(job("a", "os.kill(os.getppid(), signal.SIGSTOP); burn(60)", remaining_us=100_000), 20)
        assert (row["status"], row["reason"]) == ("cancelled", "job_cpu_limit") and spent(row) < 5_000_000


def test_a_full_disk_leaves_no_partial_result(start, monkeypatch):
    def full(source, target):
        target.write_bytes(b"part")
        raise OSError(errno.ENOSPC, "no space")

    runner, stage = start(), runners._stage
    monkeypatch.setattr(runners, "_stage", full)
    row = runner.submit(job("a", "print(1)"))
    with pytest.raises(OSError):
        runner.wait(row["execution"], 20)
    with pytest.raises(OSError):
        runner.close()
    assert not list((runner.state / "results").iterdir())
    monkeypatch.setattr(runners, "_stage", stage)
    with Runner(runner.state, boundary="local") as later:
        assert later.wait(row["execution"], 20)["status"] == "succeeded"


@linux
def test_the_full_time_of_a_job_is_charged_before_its_result_is_copied(start, monkeypatch):
    seen, real = [], runners._stage

    def stage(source, target):
        value = real(source, target)
        # A strict job can read the folder of the results, so no copy may wait there.
        seen.append((runner.status()["spent_us"], list((runner.state / "results").iterdir())))
        return value

    monkeypatch.setattr(runners, "_stage", stage)
    with start(sample_s=60.0) as runner:  # no live reading at all
        row = runner.run(job("a", "burn(0.2); print(1)"), 20)
        assert row["status"] == "succeeded" and seen == [(spent(row), [])] and spent(row) >= 200_000


@pytest.mark.parametrize("order", ["AB", "BA"])
def test_a_delayed_copy_does_not_hide_its_job_from_a_correction(start, monkeypatch, order):
    """A ends first and its copy takes long. B overlaps it and is accepted meanwhile."""
    copying, resume, real = threading.Event(), threading.Event(), runners._stage

    def stage(source, target):
        if source.read_bytes() == b"A\n":
            copying.set()
            assert resume.wait(20)
        return real(source, target)

    monkeypatch.setattr(runners, "_stage", stage)
    with start(budget=30_000_000) as runner:
        rows = {"A": runner.submit(job("A", "print('A')"))}
        assert copying.wait(20)
        rows["B"] = runner.run(job("B", "print('B')"), 20)
        assert rows["B"]["status"] == "succeeded" and rows["A"]["execution"] in rows["B"]["awaiting"]
        resume.set()
        rows["A"] = runner.wait(rows["A"]["execution"], 20)
        assert rows["A"]["status"] == "succeeded"
        for name in order:  # B alone spent more than the last microsecond
            row = rows[name]
            runner.meter.settle(row["execution"], 29_999_999 if name == "A" else row["user_us"], row["system_us"])
        assert [(e["status"], e["reason"]) for e in runner.status()["executions"]] == [("cancelled", "run_stopped")] * 2
        assert [(r["job"], r["status"]) for r in ledger_receipts(runner.receipts()) if r["status"] != "running"] == [
            ("A", "cancelled"), ("B", "cancelled")]
        assert not list((runner.state / "results").iterdir())


@pytest.mark.parametrize("event, status, reason", [
    ("cancel", "cancelled", "cancel_requested"), ("stop", "cancelled", "run_stopped"),
    ("deadline", "cancelled", "job_deadline"), ("input", "failed", "input_changed")])
def test_a_command_is_not_released_after_its_permission_ended(start, tmp_path, monkeypatch, event, status, reason):
    source, marker = tmp_path / "input", tmp_path / "ran"
    source.write_text("1")
    reached, resume, prepare = threading.Event(), threading.Event(), bounds.Boundary.prepare

    def paused(self, *args, **options):
        reached.set()
        assert resume.wait(20)
        return prepare(self, *args, **options)

    with start() as runner:
        monkeypatch.setattr(bounds.Boundary, "prepare", paused)
        due = runner.status()["wall_us"] + 300_000 if event == "deadline" else None
        row = runner.submit(job("a", "", argv=["touch", str(marker)], inputs=[source], deadline_us=due,
                                input_sha256=wc.sha256_file(source)))
        assert reached.wait(20)
        if event == "cancel":
            runner.cancel("a")
        elif event == "stop":
            runner.stop("authority_ended")
        elif event == "input":
            source.write_text("2")
        else:
            until(lambda: runner.status()["wall_us"] >= due)
        resume.set()
        done = runner.wait(row["execution"], 20)
        assert (done["status"], done["reason"], done["started_us"], spent(done)) == (status, reason, None, 0)
        assert not marker.exists() and runner.status()["spend"] == "settled"


DENY = """
import ctypes, os, sys
class Step(ctypes.Structure):
    _fields_ = [("code", ctypes.c_ushort), ("yes", ctypes.c_ubyte), ("no", ctypes.c_ubyte), ("k", ctypes.c_uint)]
class Program(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("steps", ctypes.POINTER(Step))]
steps = (Step * 4)(Step(0x20, 0, 0, 0), Step(0x15, 0, 1, int(sys.argv[3])), Step(0x06, 0, 0, 0x50001), Step(0x06, 0, 0, 0x7fff0000))
libc = ctypes.CDLL(None)
if libc.prctl(38, 1, 0, 0, 0) or libc.prctl(22, 2, ctypes.byref(Program(4, steps)), 0, 0):
    raise SystemExit(77)
from os_optics_kit.numerical_jobs import JobRequest, Runner, capabilities
from os_optics_kit.workflow_common import WorkflowError
detached = "import os, sys, time\\nif os.fork() == 0:\\n    os.setsid(); open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)"
try:
    with Runner(sys.argv[1], boundary="local", grace_s=0.3) as runner:
        runner.run(JobRequest("demo", "a", "external", "a" * 64, [sys.executable, "-c", detached, sys.argv[2]]), 5)
except WorkflowError as exc:
    print(exc.code, *exc.details["gaps"], capabilities()["local"]["available"])
"""


@linux
@pytest.mark.parametrize("call", [434, 424], ids=["pidfd_open", "pidfd_send_signal"])
def test_no_job_starts_where_a_detached_worker_could_not_be_ended(start, tmp_path, call):
    worker = tmp_path / "worker"
    with start() as runner:
        done = subprocess.run([sys.executable, "-c", DENY, str(runner.state), str(worker), str(call)], capture_output=True,
                              text=True, timeout=60)
        if done.returncode == 77:
            pytest.skip("this system installs no seccomp filter")
        assert (done.stdout, done.stderr) == ("BOUNDARY_UNAVAILABLE PIDFD_UNAVAILABLE False\n", "")
        assert not worker.exists() and not runner.status()["executions"]


def test_a_result_that_is_no_file_fails_the_job_only(start):
    with start() as runner:
        made = "folder = os.environ['OS_OPTICS_JOB_DIR'] + '/out'; {}; burn(0.02)"
        for name, make in (("folder", "os.mkdir(folder); open(folder + '/x', 'w').close()"),
                           ("link", "os.symlink('/etc/hostname', folder)")):
            row = runner.run(job(name, made.format(make), result="out"))
            assert (row["status"], row["reason"], row["complete"]) == ("failed", "no_result", True)
        assert runner.run(job("next", "print(1)"))["status"] == "succeeded"


@linux
def test_a_strict_job_sees_no_host_services_from_any_folder(start, request):
    look = """
import json, socket
print(json.dumps([os.getcwd(), os.listdir("/run"), os.path.exists("/sys/fs/cgroup/cgroup.procs"),
                  sorted(n for n in os.listdir("/proc") if n.isdigit())[:9]]))
sys.exit(int(sys.argv[1]))
"""
    outside = Path(__file__).resolve().parent
    with start(**bound("strict")) as runner:
        for number, (cwd, code) in enumerate((("/", 0), (outside, 0), (outside, 200))):
            row = runner.run(job(f"j{number}", look, cwd=cwd, argv=[*job("a", look).argv, str(code)]))
            assert row["exit_code"] == code
            if code == 0:
                where, run, cgroup, processes = wc.read_json(runner.result(row["execution"]))
                assert (where, run, cgroup) == (str(cwd), [], False) and len(processes) < 9
        # A folder under /tmp is masked wherever pytest keeps its own temporary folders (--basetemp).
        under_tmp = Path(tempfile.mkdtemp(dir="/tmp"))
        request.addfinalizer(lambda: shutil.rmtree(under_tmp, ignore_errors=True))
        for hidden in ("/run", "/tmp", "/sys/fs/cgroup", under_tmp, runner.state, runner.state / "results"):
            with pytest.raises(wc.WorkflowError) as error:
                runner.submit(job("bad", look, cwd=hidden))
            assert error.value.code == "STRICT_PATH"


@linux
def test_a_strict_job_writes_only_its_own_folder(start):
    look = "import json; print(json.dumps([name for name in sys.argv[1:] if os.access(name, os.W_OK)]))"
    with start(**bound("strict")) as runner:
        places = [str(Path(__file__).resolve().parent), str(Path.home()), "/var/tmp", str(runner.state / "results")]
        assert os.access(places[-1], os.W_OK)
        row = runner.run(job("a", look, argv=[*job("a", look).argv, *places, "."]))
        assert wc.read_json(runner.result(row["execution"])) == ["."]


@linux
def test_a_strict_job_reads_results_but_never_its_meter(start):
    look = """
import json
state = sys.argv[1]
print(json.dumps([sorted(os.listdir(state)), os.listdir(state + "/executions"), open(sys.argv[2]).read()]))
"""
    with start(**bound("strict")) as runner:
        first = runner.run(job("first", "print('data')"))
        paths = [str(runner.state), str(runner.result(first["execution"]))]
        request = job("second", look)
        row = runner.run(job("second", look, argv=[*request.argv, *paths]))
        seen, executions, text = json.loads(runner.result(row["execution"]).read_text())
        assert (seen, executions, text) == (["executions", "results"], [row["execution"]], "data\n")


@linux
def test_a_strict_runner_does_not_return_the_result_of_a_weaker_one(start):
    limits = bound("strict")
    with start() as weak, Runner(weak.state, **limits) as strict:
        row = weak.run(job("a", "print(1)"), 20)
        with pytest.raises(wc.WorkflowError) as error:
            strict.run(job("a", "print(1)"), 20)
        assert (error.value.code, error.value.details["execution"]) == ("BOUNDARY_MISMATCH", row["execution"])
        with Runner(weak.state) as automatic:
            assert automatic.run(job("a", "print(1)"), 20) == row


@linux
def test_a_strict_job_cannot_forge_its_exit_status(start):
    forge = """
try:
    with open(f"/proc/{os.getppid()}/fd/3", "w") as report:
        report.write("0 0")
except OSError:
    pass
print("claimed", flush=True)
sys.exit(3)
"""
    with start(**bound("strict")) as runner:
        row = runner.run(job("a", forge))
        assert (row["status"], row["exit_code"]) == ("failed", 3)
