"""Real child processes under the numerical job runner: CPU time, descendants, cancellation, limits and restart."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from os_optics_kit import workflow_common as wc
from os_optics_kit.numerical_jobs import JobRequest, Limits, Runner, boundary

pytestmark = pytest.mark.skipif(os.name != "posix", reason="numerical jobs need a POSIX system")
linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs a Linux child subreaper")
CLI = [sys.executable, "-m", "os_optics_kit.numerical_jobs"]
SHA = "a" * 64
BURN = """
import os, signal, sys, time
def burn(seconds):
    end = time.process_time() + seconds
    while time.process_time() < end:
        pass
"""


def job(name, code, **options):
    return JobRequest(**{"run_id": "demo", "job": name, "kind": "external", "input_sha256": SHA,
                         "argv": [sys.executable, "-I", "-S", "-c", BURN + code], **options})


@pytest.fixture
def start(tmp_path):
    def create(budget=60_000_000, wall=None, cores=4, **options):
        options = {"boundary": "local", "grace_s": 0.3, "sample_s": 0.02, "receipt_s": 0.05, **options}
        return Runner.create(tmp_path / "run", "demo", Limits(budget, wall, cores), **options)
    return create


def until(condition, timeout_s=10.0):
    due = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < due, "timed out"
        time.sleep(0.01)


def alive(pid):
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
        return state != "Z"
    except OSError:
        return False


def folder(runner, row):
    return runner.state / "executions" / row["execution"]


def spent(row):
    return row["user_us"] + row["system_us"]


def bound(mode):
    """The mode and cgroup for a runner, in the test process's own scope when it may write there. Skips without proof."""
    root = None if mode == "local" else boundary.own_cgroup()
    found, gaps = boundary.examine(mode, root)
    if found is None:
        pytest.skip(f"no {mode} boundary here: {', '.join(gaps)}")
    return {"boundary": mode, "cgroup": root}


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


@linux
def test_a_restart_reconciles_the_work_of_a_killed_client(start, tmp_path):
    runner = start()
    runner.close()
    code = BURN + "open(os.path.join(os.environ['OS_OPTICS_JOB_DIR'], 'pid'), 'w').write(str(os.getpid())); burn(60)"
    client = subprocess.Popen([*CLI, "run", str(runner.state), "--job", "a", "--kind", "external", "--input-sha256", SHA,
                               "--boundary", "local", "--", sys.executable, "-I", "-S", "-c", code],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    until(lambda: runner.status()["spent_us"] > 50_000)
    pid = int(next((runner.state / "executions").glob("*/pid")).read_text())
    client.send_signal(signal.SIGKILL)
    client.wait()
    with Runner(runner.state, boundary="local") as later:
        (row,) = later.status()["executions"]
        assert (row["status"], row["reason"], row["complete"]) == ("transient", "owner_lost", True)
        assert spent(row) >= 50_000 and not alive(pid)
        before = later.status()["spent_us"]
        assert later.recover() == [] and later.status()["spent_us"] == before
        assert later.run(job("b", "print(1)"))["status"] == "succeeded"
        assert later.status()["spent_us"] > before


@linux
def test_a_lost_supervisor_leaves_the_spend_open(start):
    with start() as runner:
        row = runner.submit(job("a", "open(os.path.join(os.environ['OS_OPTICS_JOB_DIR'], 'up'), 'w').close(); burn(60)"))
        until((folder(runner, row) / "up").exists)
        until(lambda: runner.status()["spent_us"] > 0)
        supervisor = next(int(p.name) for p in Path("/proc").iterdir() if p.name.isdigit()
                          and f"{row['execution']}.json".encode() in _words(p))
        os.kill(supervisor, signal.SIGKILL)
        done = runner.wait(row["execution"], 20)
        assert (done["status"], done["reason"], done["complete"]) == ("failed", "cpu_incomplete", False)
        with pytest.raises(wc.WorkflowError) as error:
            runner.submit(job("b", "print(1)"))
        assert error.value.code == "SPEND_UNKNOWN"


def _words(process):
    try:
        return (process / "cmdline").read_bytes()
    except OSError:
        return b""


def cli(*argv, code=0, **options):
    done = subprocess.run([*CLI, *map(str, argv)], capture_output=True, text=True, timeout=60, **options)
    assert done.returncode == code, done.stderr
    return json.loads(done.stdout) if code != 4 else json.loads(done.stderr)["error"]


def test_the_command_line_shares_a_run_between_clients(tmp_path):
    state, manifest, ask = tmp_path / "run", tmp_path / "run.json", tmp_path / "request.json"
    manifest.write_text(json.dumps({"schema": "os-optics.run.v1", "run_id": "demo", "budget_us": 30_000_000,
                                    "wall_limit_us": 60_000_000, "physical_cores": 2}))
    ask.write_text(json.dumps({"schema": "os-optics.numerical-job.v1", "run_id": "demo", "job": "a", "attempt": 1,
                               "kind": "optics", "input_sha256": SHA, "remaining_us": 20_000_000,
                               "deadline_us": 50_000_000}))
    assert cli("init", state, "--manifest", manifest)["budget_us"] == 30_000_000
    python = [sys.executable, "-I", "-S", "-c"]
    write = "import os; open(os.environ['OS_OPTICS_JOB_DIR'] + '/out.json', 'w').write('[1]')"
    first = cli("run", state, "--request", ask, "--result", "out.json", "--boundary", "local", "--", *python, write)
    assert first["status"] == "succeeded" and Path(first["result"]).read_text() == "[1]"
    assert cli("run", state, "--job", "b", "--kind", "proxy", "--input", manifest, "--boundary", "local", "--accept",
               "local", "--", *python, "raise SystemExit(2)", code=1)["exit_code"] == 2
    assert cli("run", state, "--job", "c", "--kind", "proxy", "--input", manifest, "--input-sha256", SHA, "--", "true",
               code=4)["code"] == "INPUT_CHANGED"
    status = cli("status", state)
    assert [e["job"] for e in status["executions"]] == ["a", "b"] and status["spend"] == "settled"
    rows = cli("receipts", state, "--actor", "host-1")
    assert all(r["actor"] == "host-1" and r["action"] == "receipt" for r in rows["receipts"])
    assert cli("receipts", state, "--after", rows["last_seq"])["receipts"] == []
    assert cli("stop", state, "--reason", "authority_ended")["first_stop"]["reason"] == "authority_ended"
    assert cli("run", state, "--job", "d", "--kind", "proxy", "--input", manifest, "--", "true",
               code=4)["code"] == "RUN_STOPPED"


@linux
def test_an_interrupted_client_reconciles_its_job(tmp_path):
    state = tmp_path / "run"
    cli("init", state, "--run-id", "demo", "--budget-us", 30_000_000)
    client = subprocess.Popen([*CLI, "run", str(state), "--job", "a", "--kind", "external", "--input-sha256", SHA,
                               "--boundary", "local", "--", sys.executable, "-I", "-S", "-c", BURN + "burn(60)"],
                              stdout=subprocess.PIPE, text=True)
    until(lambda: cli("status", state)["spent_us"] > 0, 30)
    client.send_signal(signal.SIGTERM)
    out, _ = client.communicate(timeout=30)
    assert client.returncode == 3 and json.loads(out)["reason"] == "cancel_requested"
    assert cli("status", state)["spend"] == "settled"
