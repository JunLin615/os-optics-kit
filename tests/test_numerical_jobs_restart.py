"""Clients of the numerical job runner that die, meet or are interrupted, and the command line they use."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import pytest

from os_optics_kit import workflow_common as wc
from os_optics_kit.numerical_jobs import Limits, Runner, ledger_receipts, meter as meters
from tests.numerical_jobs_fixtures import SHA, alive, cli, client, folder, job, linux, spent, supervisor_of, until

pytestmark = pytest.mark.skipif(os.name != "posix", reason="numerical jobs need a POSIX system")


@pytest.fixture
def start(tmp_path):
    def create(budget=60_000_000, wall=None, cores=4, **options):
        options = {"boundary": "local", "grace_s": 0.3, "sample_s": 0.02, "receipt_s": 0.05, **options}
        return Runner.create(tmp_path / "run", "demo", Limits(budget, wall, cores), **options)
    return create


@linux
def test_a_restart_reconciles_the_work_of_a_killed_client(start):
    with start(cores=1) as runner:
        code = "open(os.path.join(os.environ['OS_OPTICS_JOB_DIR'], 'pid'), 'w').write(str(os.getpid())); burn(60)"
        killed = client(runner.state, "a", code)
        until(lambda: runner.status()["spent_us"] > 50_000)
        pid = int(next((runner.state / "executions").glob("*/pid")).read_text())
        killed.kill()
        killed.communicate()
        # A new job finds the only core taken by the dead client, and frees it.
        assert runner.run(job("b", "print(1)"))["status"] == "succeeded"
        row, after = runner.status()["executions"]
        assert (row["status"], row["reason"], row["complete"]) == ("transient", "owner_lost", True)
        assert spent(row) >= 50_000 and not alive(pid)
        assert runner.recover() == [] and runner.status()["spent_us"] == spent(row) + spent(after)


@linux
def test_a_cancelled_job_stays_cancelled_when_its_client_dies(start):
    with start() as runner:
        stubborn = "signal.signal(signal.SIGTERM, signal.SIG_IGN); print('up', flush=True); burn(60)"
        killed = client(runner.state, "a", stubborn, "--grace-s", "30")
        until(lambda: any(p.stat().st_size for p in (runner.state / "executions").glob("*/stdout")))
        cli("cancel", runner.state, "--job", "a")
        killed.kill()
        killed.communicate()
        assert cli("recover", runner.state)["spend"] == "settled"
        (row,) = runner.status()["executions"]
        assert (row["status"], row["reason"]) == ("cancelled", "cancel_requested")


@linux
def test_late_recovery_keeps_the_time_the_job_really_took(start, monkeypatch):
    with start() as runner:
        killed = client(runner.state, "a", "print('up', flush=True); time.sleep(60)")
        until(lambda: any(p.stat().st_size for p in (runner.state / "executions").glob("*/stdout")))
        killed.kill()
        killed.communicate()
        until(lambda: any((runner.state / "control").glob("*.json")))
        now = runner.status()["wall_us"]
        real = meters._now_us
        monkeypatch.setattr(meters, "_now_us", lambda db, run: real(db, run) + 3_600_000_000)
        runner.recover()
        assert runner.status()["executions"][0]["wall_us"] <= now


def test_two_clients_recover_an_interrupted_publication_once(start, monkeypatch):
    first = start()
    finish = meters.Meter.finish

    def interrupted(self, execution, outcome, *, publish, **options):
        def crash():
            publish()
            raise KeyboardInterrupt("before the commit")
        return finish(self, execution, outcome, publish=crash, **options)

    monkeypatch.setattr(meters.Meter, "finish", interrupted)
    row = first.submit(job("a", "print('x' * 300000)"))
    with pytest.raises(KeyboardInterrupt):
        first.wait(row["execution"], 20)
    with pytest.raises(KeyboardInterrupt):
        first.close()
    monkeypatch.setattr(meters.Meter, "finish", finish)
    assert meters.Meter(first.state).status()["running"] == [row["execution"]]
    runners, errors = [], []

    def open_runner():
        try:
            runners.append(Runner(first.state, boundary="local"))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=open_runner) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    done = runners[0].wait(row["execution"], 20)
    assert done["status"] == "succeeded"
    assert wc.sha256_file(runners[0].result(row["execution"])) == done["result_sha256"]
    assert len([r for r in runners[0].receipts() if r["args"]["status"] == "succeeded"]) == 1
    assert [p.name for p in (first.state / "results").iterdir()] == [done["result_sha256"]]
    for runner in runners:
        runner.close()


@linux
def test_a_lost_supervisor_leaves_the_spend_open(start):
    code = """
if os.fork() == 0:
    open(os.path.join(os.environ["OS_OPTICS_JOB_DIR"], "worker"), "w").write(str(os.getpid()))
burn(60)
"""
    with start(accept=["local"]) as runner:
        row = runner.submit(job("a", code))
        until(lambda: runner.status()["spent_us"] > 100_000)
        os.kill(supervisor_of(row), signal.SIGKILL)
        done = runner.wait(row["execution"], 20)
        assert (done["status"], done["reason"], done["complete"]) == ("failed", "cpu_incomplete", False)
        worker = int((folder(runner, row) / "worker").read_text())
        until(lambda: not alive(worker))
        with pytest.raises(wc.WorkflowError) as error:
            runner.submit(job("b", "print(1)"))
        assert error.value.code == "SPEND_UNKNOWN"
        with pytest.raises(wc.WorkflowError) as error:
            ledger_receipts(runner.receipts())
        assert error.value.details["executions"] == [row["execution"]]
        cli("settle", runner.state, "--execution", row["execution"], "--user-us", 9_000_000, "--system-us", 1_000_000)
        assert [r["user_us"] for r in ledger_receipts(runner.receipts())][-1] == 9_000_000
        assert runner.run(job("b", "print(1)"))["status"] == "succeeded"


@linux
@pytest.mark.filterwarnings("ignore:.*fork.*:DeprecationWarning")
def test_a_forked_child_of_the_host_does_not_keep_a_dead_run_alive(start):
    host = """
import os, sys, time
from os_optics_kit.numerical_jobs import JobRequest, Runner
runner = Runner(sys.argv[1], boundary="local")
runner.submit(JobRequest("demo", "a", "external", "a" * 64, [sys.executable, "-c", "while True: pass"]))
while not runner.status()["spent_us"]:
    time.sleep(0.02)
child = os.fork()
if child == 0:
    time.sleep(60)
print(child, flush=True)
time.sleep(60)
"""
    with start() as runner:
        process = subprocess.Popen([sys.executable, "-c", host, str(runner.state)], stdout=subprocess.PIPE, text=True)
        child = int(process.stdout.readline())
        try:
            process.kill()
            process.wait()
            until(lambda: runner.recover() or not runner.status()["running"])
            assert alive(child) and runner.status()["executions"][0]["reason"] == "owner_lost"
        finally:
            os.kill(child, signal.SIGKILL)
            process.stdout.close()


class Interrupted(Exception):
    pass


@pytest.fixture
def interrupt():
    """Raise in the main thread after a moment, as Ctrl-C does."""
    def raised(*_):
        raise Interrupted

    before = signal.signal(signal.SIGALRM, raised)
    yield lambda seconds: signal.setitimer(signal.ITIMER_REAL, seconds)
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, before)


@linux
def test_an_interrupt_while_waiting_cancels_and_settles_the_job(start, interrupt):
    runner = start()
    with pytest.raises(Interrupted), runner:
        row = runner.submit(job("a", "print(os.getpid(), flush=True); burn(60)"))
        output = folder(runner, row) / "stdout"
        until(lambda: output.exists() and output.read_text())
        interrupt(0.3)
        runner.wait(row["execution"])
    (row,) = runner.status()["executions"]
    assert (row["status"], row["reason"], row["complete"]) == ("cancelled", "cancel_requested", True)
    assert not alive(int(output.read_text())) and not list((runner.state / "owners").iterdir())


@linux
@pytest.mark.parametrize("moment", ["admit", "request_cancel"])
def test_an_interrupted_submission_or_close_still_settles_every_job(start, interrupt, monkeypatch, moment):
    method, reached = getattr(meters.Meter, moment), threading.Event()

    def slow(self, *args, **options):
        reached.set()
        time.sleep(0.3)
        return method(self, *args, **options)

    def interrupt_then():
        monkeypatch.setattr(meters.Meter, moment, slow)
        interrupt(0.1)

    runner = start()
    with pytest.raises(Interrupted), runner:
        runner.submit(job("a", "time.sleep(60)"))
        if moment == "admit":
            interrupt_then()
        runner.submit(job("b", "time.sleep(60)"))
        interrupt_then()
    assert reached.is_set()
    runner.close()  # waits for what the interrupted call left to the runner
    status = runner.status()
    assert [(e["job"], e["status"], e["complete"]) for e in status["executions"]] == [
        ("a", "cancelled", True), ("b", "cancelled", True)]
    assert status["spend"] == "settled" and not list((runner.state / "owners").iterdir())


@linux
@pytest.mark.parametrize("hook", [True, False], ids=["at exit", "during finalization"])
def test_a_runner_left_open_does_not_keep_its_process_alive(start, hook):
    host = """
import atexit, sys
from os_optics_kit.numerical_jobs import JobRequest, Runner, runner as runners
if sys.argv[2] == "False":
    atexit.unregister(runners._close_runners)
def rows():
    with Runner(sys.argv[1], boundary="local", grace_s=0.3) as runner:
        for name, seconds in ("idle", 0), ("busy", 60):
            code = f"import time; time.sleep({seconds}); print(1)"
            row = runner.submit(JobRequest("demo", name, "external", "a" * 64, [sys.executable, "-c", code]))
            yield runner.wait(row["execution"], 1)
held = rows()
for name in sys.argv[3:]:
    print(next(held)["status"], flush=True)
"""
    with start() as runner:
        for number, wanted in enumerate((["idle"], ["idle", "busy"])):
            state = str(runner.state) + str(number)
            Runner.create(state, "demo", Limits(60_000_000, None, 4), boundary="local").close()
            done = subprocess.run([sys.executable, "-c", host, state, str(hook), *wanted], capture_output=True, text=True,
                                  timeout=30)
            assert done.returncode == 0, done.stderr
            with Runner(state, boundary="local") as later:
                rows = later.status()["executions"]
            assert [r["status"] for r in rows] == ["succeeded", "cancelled" if hook else "transient"][:len(wanted)]


def test_an_interrupted_transaction_releases_the_meter(start):
    with start() as runner:
        meter = runner.meter

        class Broken(meters.Meter):
            @meters._transaction()
            def broken(self, db):
                cursor = db.execute("SELECT * FROM run UNION ALL SELECT * FROM run")
                next(cursor)
                raise Interrupted

        try:
            Broken(runner.state).broken()
        except Interrupted as kept:  # its traceback keeps the frames alive
            assert meter.status()["spend"] == "settled" and kept.__traceback__
            assert runner.run(job("a", "print(1)"), 20)["status"] == "succeeded"


@linux
@pytest.mark.filterwarnings("ignore:.*fork.*:DeprecationWarning")
def test_a_forked_child_that_leaves_the_runner_does_not_disown_its_jobs(start):
    with start() as runner:
        row = runner.submit(job("a", "time.sleep(1.5); print(1)"))
        child = os.fork()
        if child == 0:
            code = 1
            try:
                runner.close()
                for call in (runner.recover, lambda: runner.wait(row["execution"]), lambda: runner.submit(job("b", ""))):
                    with pytest.raises(wc.WorkflowError) as error:
                        call()
                    assert error.value.code == "RUNNER_FORKED"
                code = 0
            finally:
                os._exit(code)
        assert os.waitpid(child, 0)[1] == 0
        with Runner(runner.state, boundary="local") as other:
            assert other.recover() == []
            (runner.state / "owners" / f"{runner.owner}.lock").unlink()  # a missing lock is no proof of death either
            assert other.recover() == []
        assert runner.wait(row["execution"], 20)["status"] == "succeeded"


def test_the_command_line_shares_a_run_between_clients(tmp_path):
    state, manifest, ask = tmp_path / "run", tmp_path / "run.json", tmp_path / "request.json"
    manifest.write_text(json.dumps({"schema": "os-optics.run.v1", "run_id": "demo", "budget_us": 30_000_000,
                                    "wall_limit_us": 60_000_000, "physical_cores": 2}))
    ask.write_text(json.dumps({"schema": "os-optics.numerical-job.v1", "run_id": "demo", "job": "a", "attempt": 1,
                               "kind": "optics", "input_sha256": SHA, "remaining_us": 20_000_000,
                               "deadline_us": 50_000_000}))
    created = cli("init", state, "--manifest", manifest, "--accept", "local")
    assert (created["budget_us"], created["accepted_boundaries"]) == (30_000_000, ["local", "strict"])
    python = [sys.executable, "-I", "-S", "-c"]
    write = "import os; open(os.environ['OS_OPTICS_JOB_DIR'] + '/out.json', 'w').write('[1]')"
    first = cli("run", state, "--request", ask, "--result", "out.json", "--boundary", "local", "--", *python, write)
    assert first["status"] == "succeeded" and Path(first["result"]).read_text() == "[1]"
    assert cli("run", state, "--job", "b", "--kind", "proxy", "--input", manifest, "--boundary", "local", "--", *python,
               "raise SystemExit(2)", code=1)["exit_code"] == 2
    assert cli("run", state, "--job", "c", "--kind", "proxy", "--input", manifest, "--input-sha256", SHA, "--", "true",
               code=4)["code"] == "INPUT_CHANGED"
    status = cli("status", state)
    assert [e["job"] for e in status["executions"]] == ["a", "b"] and status["spend"] == "settled"
    rows = cli("receipts", state, "--actor", "host-1")
    assert all(r["actor"] == "host-1" and r["args"]["verified"] for r in rows["receipts"])
    assert cli("receipts", state, "--after", rows["last_seq"])["receipts"] == []
    assert cli("stop", state, "--reason", "authority_ended")["first_stop"]["reason"] == "authority_ended"
    assert cli("run", state, "--job", "d", "--kind", "proxy", "--input", manifest, "--", "true",
               code=4)["code"] == "RUN_STOPPED"


@linux
def test_an_interrupted_client_reconciles_its_job(start):
    with start() as runner:
        process = client(runner.state, "a", "burn(60)")
        until(lambda: runner.status()["spent_us"] > 0, 30)
        process.send_signal(signal.SIGTERM)
        out, _ = process.communicate(timeout=30)
        assert process.returncode == 3 and json.loads(out)["reason"] == "cancel_requested"
        assert runner.status()["spend"] == "settled"
