"""The CPU meter, requests, receipts and capability gaps of numerical jobs. No child process runs here."""
from __future__ import annotations

from itertools import permutations
import json
import os
import sqlite3
import time

import pytest

from os_optics_kit import workflow_common as wc
from os_optics_kit.numerical_jobs import JobRequest, Limits, boundary, event, ledger_receipts, meter as meters
from os_optics_kit.numerical_jobs.command import main

SHA = "a" * 64
RUN = "demo-01"


def request(job="job-1", **changes):
    return JobRequest(**{"run_id": RUN, "job": job, "kind": "optics", "input_sha256": SHA, "argv": ["true"], **changes})


def outcome(user=0, system=0, *, cause="exit", code=0, **changes):
    return {"cause": cause, "exit": code, "leftover": 0, "user_us": user, "system_us": system, "complete": 1, **changes}


@pytest.fixture
def new(tmp_path):
    def create(budget=1_000_000, wall=None, cores=4, **options):
        return meters.Meter.create(tmp_path / "run", RUN, Limits(budget, wall, cores), **options)
    return create


def admit(meter, req=None, mode="strict"):
    row = meter.admit(req or request(), owner="owner", boundary=mode, coverage="cgroup")
    return meter.started(row["execution"], leaf=None, quota="declared") if row["new"] else row


def finish(meter, row, result, **options):
    return meter.finish(row["execution"], result, **{"has_output": False, **options})


def visible(meter, row):
    return (meter.state / "results" / wc.sha256_bytes(row["execution"].encode())).exists()


def published(meter, row, result):
    staged = meter.state / "staging" / f"{row['execution']}.tmp"
    staged.write_bytes(b"result")
    row = finish(meter, row, result, has_output=True, result_sha256=wc.sha256_bytes(row["execution"].encode()), staged=staged)
    assert not visible(meter, row)  # nothing is visible before the decision is committed
    meter.publish(row["execution"])
    return row, visible(meter, row)


def code_of(action):
    with pytest.raises(wc.WorkflowError) as error:
        action()
    return error.value.code


def test_the_interchange_example_charges_two_cumulative_receipts_once(new):
    meter = new()
    row = admit(meter)
    meter.sample(row["execution"], (20_000, 4_000), receipt_every_us=0)
    assert meter.status()["spent_us"] == 24_000
    meter.request_cancel("job-1")
    assert meter.sample(row["execution"], (20_000, 4_000), receipt_every_us=0) == "cancel_requested"
    finish(meter, row, outcome(30_000, 5_000, cause="term", code=-15))
    finish(meter, row, outcome(90_000, 5_000, cause="term", code=-15))  # a repeated outcome changes nothing

    receipts = meter.receipts()
    required = {"run_id", "job", "attempt", "execution", "input_sha256", "verified", "started_us", "status", "user_us",
                "system_us", "wall_us"}
    assert [set(r["args"]) for r in receipts] == [required, required | {"reconciled"}]
    assert [(r["args"]["status"], r["args"]["user_us"] + r["args"]["system_us"]) for r in receipts] == [
        ("running", 24_000), ("cancelled", 35_000)]
    assert receipts[1]["args"]["reconciled"] is True and meter.status()["spent_us"] == 35_000
    assert meter.receipts(after=receipts[0]["seq"]) == receipts[1:]
    first = event(receipts[0], actor="host-1")
    assert set(first) == {"run_id", "source_id", "at_us", "actor", "role", "action", "args", "causes"}
    assert event(receipts[0], actor="host-1") == first
    assert event(receipts[1], actor="host-1", causes=[first["source_id"]])["causes"] == [first["source_id"]]


def test_overlapping_jobs_share_one_balance_and_counters_never_fall(new):
    meter = new()
    a, b = admit(meter, request("a")), admit(meter, request("b"))
    for row, live in ((a, (100, 10)), (b, (200, 20)), (a, (90, 40)), (b, (300, 20)), (a, None)):
        meter.sample(row["execution"], live, receipt_every_us=0)
    assert (meter.status()["user_us"], meter.status()["system_us"], meter.status()["spend"]) == (400, 60, "running")
    # Another handle on the same directory continues the same balance.
    other = meters.Meter(meter.state)
    finish(other, a, outcome(500, 50, code=3))
    finish(other, b, outcome(400, 60, code=3))
    assert other.status()["spent_us"] == 1010 and meter.status()["spend"] == "settled"
    folded = {r["args"]["execution"]: r["args"] for r in meter.receipts()}
    assert sum(v["user_us"] + v["system_us"] for v in folded.values()) == 1010


def test_the_first_boundary_freezes_admission_and_publication_and_keeps_the_overrun(new):
    meter = new(budget=1000)
    a, b, c = (admit(meter, request(name)) for name in "abc")
    assert published(meter, a, outcome(400, 100))[1]
    assert meter.sample(b["execution"], (450, 49), receipt_every_us=0) is None
    assert meter.sample(b["execution"], (450, 50), receipt_every_us=0) == "run_stopped"
    first = meter.status()["first_stop"]
    assert (first["reason"], first["limits"], first["spent_us"]) == ("hard_boundary", ["cpu"], 1000)
    # c ended by itself with a result, but after the stop.
    row, out = published(meter, c, outcome(300, 0))
    assert (row["status"], row["reason"], row["exit_code"], row["result_sha256"], out) == (
        "cancelled", "run_stopped", 0, None, False)
    finish(meter, b, outcome(460, 60, cause="kill", code=-9))
    status = meter.status()
    assert (status["spent_us"], status["overrun_us"], status["remaining_us"]) == (1320, 320, 0)
    assert status["first_stop"] == first and meter.stop("fatal_fault") == first
    assert code_of(lambda: admit(meter, request("d"))) == "RUN_STOPPED"


def test_the_time_of_an_ended_job_counts_before_its_result_is_copied(new):
    meter = new(budget=100_000)
    a, b = admit(meter, request("a")), admit(meter, request("b"))
    meter.sample(a["execution"], (60_000, 0), receipt_every_us=0)
    ended = outcome(105_000, 0)
    meter.measured(a["execution"], ended)  # a slow copy starts here
    row, out = published(meter, b, outcome(10_000, 0))
    assert (row["status"], row["reason"], out) == ("cancelled", "run_stopped", False)
    assert published(meter, a, ended)[0]["reason"] == "run_stopped"
    assert (meter.status()["spent_us"], meter.status()["overrun_us"]) == (115_000, 15_000)


def test_a_terminal_counter_that_reaches_the_budget_publishes_nothing(new):
    meter = new(budget=1000)
    row, out = published(meter, admit(meter), outcome(900, 100))
    assert (row["status"], out) == ("cancelled", False)
    assert meter.status()["first_stop"]["spent_us"] == 1000 and meter.status()["overrun_us"] == 0


def test_job_limits_end_one_job_and_leave_the_run_open(new):
    meter = new()
    small, free = admit(meter, request("small", remaining_us=100)), admit(meter, request("free"))
    late = admit(meter, request("late", deadline_us=meter.status()["wall_us"] + 500_000))
    assert meter.sample(small["execution"], (99, 0), receipt_every_us=0) is None
    assert meter.sample(small["execution"], (99, 1), receipt_every_us=0) == "job_cpu_limit"
    time.sleep(0.5)
    assert meter.sample(late["execution"], (1, 0), receipt_every_us=0) == "job_deadline"
    assert meter.sample(free["execution"], (500, 0), receipt_every_us=0) is None
    assert published(meter, late, outcome(2, 0))[0]["reason"] == "job_deadline"
    assert published(meter, free, outcome(500, 0))[0]["status"] == "succeeded"
    assert meter.status()["first_stop"] is None
    assert code_of(lambda: admit(meter, request("x", deadline_us=1))) == "DEADLINE_PASSED"
    assert code_of(lambda: admit(meter, request("x", remaining_us=0))) == "NO_ALLOWANCE"


def test_elapsed_time_and_cores_are_separate_from_the_cpu_budget(new):
    meter = new(wall=1_000_000, cores=2)
    row = admit(meter, request(cores=2))
    assert code_of(lambda: admit(meter, request("other"))) == "CAPACITY_BUSY"
    assert meter.sample(row["execution"], (5, 0), receipt_every_us=0) is None
    time.sleep(1.0)
    assert meter.sample(row["execution"], (999_999, 0), receipt_every_us=0) == "run_stopped"
    stop = meter.status()["first_stop"]
    # The late reading does not show what was spent by the cutoff. It still counts in the end.
    assert (stop["limits"], stop["at_us"], stop["spent_us"], stop["spend"]) == (["wall"], 1_000_000, 5, "lower_bound")
    assert stop["observed_us"] >= 1_000_000
    finish(meter, row, outcome(1_200_000, 0, cause="kill", code=-9))
    assert (meter.status()["spent_us"], meter.status()["first_stop"]) == (1_200_000, stop)


@pytest.mark.parametrize("before, spent, spend", [(True, 40_000, "settled"), (False, 0, "lower_bound")])
def test_a_job_reconciled_after_the_elapsed_limit_counts_there_only_if_it_ended_before(new, before, spent, spend):
    meter = new(wall=200_000)
    row = admit(meter)
    if not before:
        time.sleep(0.25)
    ended = {"ended_ns": time.monotonic_ns(), "ended_utc_ns": time.time_ns()}
    time.sleep(0.25)
    assert finish(meter, row, outcome(40_000, 0, **ended))["reason"] == "run_stopped"
    stop = meter.status()["first_stop"]
    assert (stop["at_us"], stop["spent_us"], stop["spend"]) == (200_000, spent, spend)
    assert meter.status()["spent_us"] == 40_000


def test_the_wall_limit_is_noticed_without_a_running_job(new):
    meter = new(wall=1)
    assert code_of(lambda: admit(meter)) == "RUN_STOPPED"
    assert meter.status()["first_stop"]["limits"] == ["wall"]


def test_repeats_conflicts_and_the_single_retry(new):
    meter = new()
    row = admit(meter)
    again = meter.admit(request(remaining_us=5), owner="x", boundary="local", coverage="cgroup")
    assert (again["execution"], again["new"], again["boundary"]) == (row["execution"], False, "strict")
    assert code_of(lambda: admit(meter, request(argv=["false"]))) == "JOB_CONFLICT"
    assert code_of(lambda: admit(meter, request(run_id="other"))) == "RUN_MISMATCH"
    assert code_of(lambda: admit(meter, request(attempt=2))) == "RETRY_DENIED"
    assert finish(meter, row, outcome(10, 0, code=75))["status"] == "transient"
    assert code_of(lambda: admit(meter, request(attempt=2, argv=["false"]))) == "RETRY_DENIED"
    second = admit(meter, request(attempt=2))
    assert second["execution"] != row["execution"]
    assert admit(meter, request(attempt=2))["execution"] == second["execution"]
    finish(meter, second, outcome(20, 0, code=75))
    assert code_of(lambda: admit(meter, request(attempt=3))) == "RETRY_DENIED"
    assert meter.status()["spent_us"] == 30


@pytest.mark.parametrize("result, output, status, reason", [
    (outcome(1, 0, code=3), False, "failed", "exit"),
    (outcome(1, 0, code=75), True, "failed", "exit"),
    (outcome(1, 0, code=0), False, "failed", "no_result"),
    (outcome(1, 0, leftover=1), True, "failed", "descendants_left"),
    (outcome(1, 0, cause="owner_lost", code=-9), False, "transient", "owner_lost"),
    (outcome(1, 0, cause="spawn_error", code=127, error="ENOENT"), False, "failed", "spawn_error"),
    (outcome(1, 0, cause="spawn_error", code=None, error="EAGAIN"), False, "transient", "spawn_error"),
])
def test_only_a_reconciled_failure_without_output_is_transient(new, result, output, status, reason):
    meter = new()
    row = finish(meter, admit(meter), result, has_output=output)
    assert (row["status"], row["reason"]) == (status, reason)


def test_an_earlier_execution_has_to_satisfy_the_named_boundary(new):
    meter = new()
    row, _ = published(meter, admit(meter, mode="cgroup"), outcome(1, 0))

    def again(required):
        return meter.admit(request(), owner="x", boundary=required or "local", coverage="cgroup", required=required)

    for enough in (None, "local", "cgroup"):
        assert again(enough)["execution"] == row["execution"]
    assert code_of(lambda: again("strict")) == "BOUNDARY_MISMATCH"


def test_unknown_spend_blocks_admission_until_the_host_settles_it(new):
    meter = new()
    row = admit(meter)
    meter.sample(row["execution"], (100, 10), receipt_every_us=0)
    done, out = published(meter, row, outcome(100, 10, complete=0))
    assert (done["status"], done["reason"], out) == ("failed", "cpu_incomplete", False)
    last = meter.receipts()[-1]["args"]
    assert (last["reconciled"], last["verified"]) == (False, False)
    assert meter.status()["spend"] == "lower_bound"
    assert code_of(lambda: admit(meter, request("next"))) == "SPEND_UNKNOWN"
    assert code_of(lambda: meter.settle(row["execution"], 99, 10)) == "SPEND_INVALID"
    meter.settle(row["execution"], 150, 10)
    assert code_of(lambda: meter.settle(row["execution"], 150, 10)) == "SETTLED"
    last = meter.receipts()[-1]
    assert (last["args"]["reconciled"], last["args"]["verified"], last["evidence"]["source"]) == (True, True, "host")
    assert meter.status()["spent_us"] == 160 and admit(meter, request("next"))


@pytest.mark.parametrize("state", ["reconciled", "ended", "discarding"])
def test_a_running_job_publishes_nothing_while_other_spend_is_unknown(new, state):
    meter = new()
    lost, row = admit(meter, request("lost")), admit(meter, request("b"))
    broken = outcome(100, 10, complete=0)
    if state == "reconciled":
        finish(meter, lost, broken)
    elif state == "ended":
        meter.measured(lost["execution"], broken)
    else:
        assert meter.sample(lost["execution"], (1, 0), receipt_every_us=0, lossy=True) == "cpu_uncountable"
    assert meter.status()["unsettled"] == [lost["execution"]]
    done, out = published(meter, row, outcome(5, 0))
    assert (done["status"], done["reason"], done["result_sha256"], out) == ("transient", "spend_unknown", None, False)
    finish(meter, lost, broken)
    assert code_of(lambda: admit(meter, request("b", attempt=2))) == "SPEND_UNKNOWN"
    meter.settle(lost["execution"], 200, 20)
    assert published(meter, admit(meter, request("b", attempt=2)), outcome(5, 0))[1]


def finals(meter):
    """The verified final receipt of every execution by job. There is never a second one."""
    rows = [r for r in meter.receipts() if r["args"]["verified"] and r["args"]["status"] in meters.END]
    assert len({r["args"]["execution"] for r in rows}) == len(rows)
    return {r["args"]["job"]: (r["args"]["status"], r["evidence"]["reason"], r["args"]["user_us"],
                               r["args"].get("result_sha256") is not None) for r in rows}


def settled_in(meter, rows, order, attested):
    """Settle in this order. A final receipt that exists stays, whatever is settled afterwards."""
    known = finals(meter)
    for name in order:
        meter.settle(rows[name]["execution"], attested[name], 0)
        now = finals(meter)
        assert known.items() <= now.items()
        known = now
    assert not meter.status()["unattested"] and not list((meter.state / "staging").iterdir())
    for name, row in rows.items():
        done = meter.execution(row["execution"])
        assert (done["status"] == "succeeded") == visible(meter, row) == known[name][3] and done["awaiting"] == []
    return known


@pytest.mark.parametrize("order", list(permutations(["early", "wrong", "later"])), ids="-".join)
def test_a_correction_beyond_the_budget_withdraws_the_same_results_in_every_order(new, order):
    meter, rows = new(budget=100_000), {}
    for name, mode, spent in (("early", "local", 5_000), ("wrong", "local", 80_000), ("later", "local", 5_000),
                              ("sure", "strict", 1_000)):
        rows[name], out = published(meter, admit(meter, request(name, remaining_us=90_000), mode=mode), outcome(spent, 0))
        assert out
    assert settled_in(meter, rows, order, {"early": 5_000, "wrong": 100_000, "later": 5_000}) == {
        "early": ("succeeded", None, 5_000, True), "wrong": ("cancelled", "run_stopped", 100_000, False),
        "later": ("cancelled", "run_stopped", 5_000, False), "sure": ("cancelled", "run_stopped", 1_000, False)}
    assert {r["job"]: r["status"] for r in ledger_receipts(meter.receipts())} == {
        "early": "succeeded", "wrong": "cancelled", "later": "cancelled", "sure": "cancelled"}
    assert meter.status()["first_stop"]["limits"] == ["cpu"] and meter.status()["overrun_us"] == 11_000


@pytest.mark.parametrize("mode", ["local", "cgroup", "strict"])
@pytest.mark.parametrize("corrected, status", [(100_000, "cancelled"), (89_999, "succeeded")])
@pytest.mark.parametrize("order", ["AB", "BA"])
def test_a_success_waits_for_the_earlier_time_it_was_judged_against(new, order, corrected, status, mode):
    """B can be strict or accepted by the host. The spend before it can still be corrected."""
    meter = new(budget=100_000, accept=["cgroup"])
    a, _ = published(meter, admit(meter, request("A"), mode="local"), outcome(80_000, 0))
    b, out = published(meter, admit(meter, request("B"), mode=mode), outcome(10_000, 0))
    open_ = [a["execution"], b["execution"]] if mode == "local" else [a["execution"]]
    assert out and b["status"] == "succeeded" and b["awaiting"] == open_
    last, shown = meter.receipts()[-1], meter.status()
    assert (last["args"]["verified"], last["args"]["reconciled"], last["evidence"]["awaiting"]) == (False, True, open_)
    assert shown["unattested"] == open_ and [e["awaiting_count"] for e in shown["executions"]] == [1, len(open_)]
    with pytest.raises(wc.WorkflowError) as error:
        ledger_receipts(meter.receipts())
    assert error.value.details["executions"] == sorted(open_)  # B itself is not named when it only waits
    order = [name for name in order if name == "A" or mode == "local"]
    result = settled_in(meter, {"A": a, "B": b}, order, {"A": corrected, "B": 10_000})
    reason = "run_stopped" if status == "cancelled" else None
    assert result == {"A": ("cancelled" if corrected == 100_000 else "succeeded", reason, corrected, status == "succeeded"),
                      "B": (status, reason, 10_000, status == "succeeded")}
    taken = meter.receipts()
    assert [r["job"] for r in ledger_receipts(taken)] == ["A", "B"]
    for row in (a, b):  # nothing can be settled again, and no receipt is added
        assert code_of(lambda: meter.settle(row["execution"], 100_000, 0)) == "SETTLED"
    assert meter.receipts() == taken


@pytest.mark.parametrize("mode", ["local", "strict"])
@pytest.mark.parametrize("order", ["AB", "BA"])
def test_a_correction_counts_from_the_charge_and_not_from_the_end_of_the_copy(new, order, mode):
    meter = new(budget=100_000)
    a = admit(meter, request("A"), mode="local")
    meter.measured(a["execution"], outcome(80_000, 0))  # a slow copy starts here
    b, out = published(meter, admit(meter, request("B"), mode=mode), outcome(10_000, 0))
    assert out and b["awaiting"][0] == a["execution"]
    assert code_of(lambda: meter.settle(a["execution"], 100_000, 0)) == "JOB_RUNNING"
    with pytest.raises(wc.WorkflowError) as error:  # A is not finished, and the host has to settle it then
        ledger_receipts(meter.receipts())
    assert a["execution"] in error.value.details["executions"]
    a, out = published(meter, a, outcome(80_000, 0))
    assert out
    order = [name for name in order if name == "A" or mode == "local"]
    assert settled_in(meter, {"A": a, "B": b}, order, {"A": 100_000, "B": 10_000}) == {
        "A": ("cancelled", "run_stopped", 100_000, False), "B": ("cancelled", "run_stopped", 10_000, False)}
    assert [r["job"] for r in ledger_receipts(meter.receipts())] == ["A", "B"]


@pytest.mark.parametrize("order", ["AB", "BA"])
def test_the_reason_of_a_withdrawal_does_not_depend_on_the_order(new, order):
    meter, rows = new(budget=100_000), {}
    for name, spent, own in (("A", 80_000, None), ("B", 5_000, 10_000)):  # B exceeds its own limit and that of the run
        rows[name], _ = published(meter, admit(meter, request(name, remaining_us=own), mode="local"), outcome(spent, 0))
    result = settled_in(meter, rows, order, {"A": 100_000, "B": 10_000})
    assert result["B"] == ("cancelled", "run_stopped", 10_000, False)


def test_a_correction_spares_what_ended_before_a_job_that_was_never_measured(new):
    meter = new(budget=100_000)
    early, _ = published(meter, admit(meter, request("early"), mode="local"), outcome(5_000, 0))
    lost = finish(meter, admit(meter, request("lost"), mode="local"), outcome(0, 0, complete=0))
    meter.settle(lost["execution"], 200_000, 0)
    assert meter.execution(early["execution"])["status"] == "succeeded" and visible(meter, early)


def test_a_correction_beyond_the_limit_of_the_job_withdraws_its_result_only(new):
    meter = new()
    row, out = published(meter, admit(meter, request(remaining_us=100), mode="local"), outcome(90, 0))
    assert out
    done = meter.settle(row["execution"], 100, 0)
    assert (done["status"], done["reason"], visible(meter, row)) == ("cancelled", "job_cpu_limit", False)
    assert meter.status()["first_stop"] is None


def test_a_final_counter_below_the_live_readings_is_incomplete(new):
    meter = new()
    row = admit(meter)
    meter.sample(row["execution"], (300_000, 0), receipt_every_us=0)
    assert published(meter, row, outcome(100_000, 0))[0]["reason"] == "cpu_incomplete"
    assert meter.status()["spent_us"] == 300_000


def test_only_the_host_makes_a_weaker_boundary_verified(new):
    meter = new()
    rows = [published(meter, admit(meter, request(name), mode=mode), outcome(5, 0))[0]
            for name, mode in (("b", "strict"), ("a", "local"))]
    assert [r["args"]["verified"] for r in meter.receipts()] == [True, False]
    assert code_of(lambda: ledger_receipts(meter.receipts())) == "UNVERIFIED_SPEND"
    assert code_of(lambda: meter.settle(rows[0]["execution"], 5, 0)) == "SETTLED"
    meter.settle(rows[1]["execution"], 5, 0)
    assert [r["job"] for r in ledger_receipts(meter.receipts())] == ["b", "a"]


def test_the_host_accepts_boundaries_for_the_whole_run(new):
    meter = new(accept=["cgroup"])
    for mode in ("cgroup", "strict", "local"):
        row, _ = published(meter, admit(meter, request(mode), mode=mode), outcome(5, 0))
        assert row["awaiting"] == ([row["execution"]] if mode == "local" else [])
    assert [r["args"]["verified"] for r in meter.receipts()] == [True, True, False]
    assert code_of(new) == "RUN_EXISTS" and code_of(lambda: new(accept=["mine"])) == "BAD_ARGUMENT"


def test_a_fault_at_the_limit_comes_first_but_not_a_later_one(new):
    meter = new(budget=100)
    meter_row = admit(meter)
    with sqlite3.connect(meter.path) as db:
        db.execute("UPDATE execution SET user_us = 100")
    stop = meter.stop("fatal_fault")
    assert (stop["reason"], stop["limits"]) == ("fatal_fault", ["cpu"])
    assert finish(meter, meter_row, outcome(100, 0))["reason"] == "run_stopped"


def test_a_fault_after_the_elapsed_limit_does_not_replace_it(new):
    meter = new(wall=1)
    stop = meter.stop("fatal_fault")
    assert (stop["reason"], stop["limits"], stop["at_us"]) == ("hard_boundary", ["wall"], 1)


def test_clients_that_create_the_same_run_together_all_succeed(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    def create(_):
        return meters.Meter.create(tmp_path / "run", RUN, Limits(5)).status()["started_utc"]

    with ThreadPoolExecutor(8) as pool:
        assert len(set(pool.map(create, range(16)))) == 1
    assert not list((tmp_path / "run").glob(".*"))


def test_receipts_carry_no_command_path_or_environment(new, tmp_path):
    meter = new()
    row = admit(meter, request(argv=["solver", "private-word"], cwd=tmp_path, env={"KEY": "private-word"}))
    published(meter, row, outcome(1, 0))
    text = json.dumps([meter.receipts(), meter.status()])
    assert "private-word" not in text and str(tmp_path) not in text and "solver" not in text


def test_the_balance_and_clock_survive_a_restart_of_the_machine(new, monkeypatch):
    meter = new()
    finish(meter, admit(meter), outcome(70, 7, code=1))
    before = meter.status()
    with sqlite3.connect(meter.path) as db:  # the recorded boot ended two seconds of wall time ago
        db.execute("UPDATE run SET boot = 'earlier', origin_utc_ns = origin_utc_ns - 2000000000")
    monkeypatch.setattr(meters, "boot_id", lambda: "now")
    after = meters.Meter(meter.state).status()
    assert (after["spent_us"], after["clock"]) == (77, "utc_after_restart")
    assert after["wall_us"] >= before["wall_us"] + 1_900_000


def test_a_run_keeps_its_limits_and_the_host_clock(new, tmp_path):
    origin = time.monotonic_ns() - 3_000_000_000
    assert new(origin_ns=origin).status()["wall_us"] >= 3_000_000
    assert new().status()["wall_us"] >= 3_000_000
    assert code_of(lambda: new(budget=2_000_000)) == "RUN_EXISTS"
    for bad in (-1, 1.5, True, time.monotonic_ns() + 10**12):
        assert code_of(lambda: new(origin_ns=bad)) == "BAD_ARGUMENT"
    assert code_of(lambda: meters.Meter(tmp_path / "none")) == "RUN_MISSING"


def test_a_run_of_an_earlier_meter_version_is_refused(new):
    meter = new()
    with sqlite3.connect(meter.path) as db:
        db.execute("PRAGMA user_version = 2")
    assert code_of(lambda: meters.Meter(meter.state)) == "RUN_UNSUPPORTED" and code_of(new) == "RUN_UNSUPPORTED"


def test_a_machine_that_is_up_for_months_can_state_its_clock(new, monkeypatch):
    now = 200 * 86_400 * 10**9
    monkeypatch.setattr(meters.time, "monotonic_ns", lambda: now)
    assert new(origin_ns=now - 3_000_000_000).status()["wall_us"] == 3_000_000


def test_manifests_and_requests_are_checked():
    manifest = {"schema": "os-optics.run.v1", "run_id": RUN, "budget_us": 1000, "wall_limit_us": 5000,
                "physical_cores": 1, "max_calls": 4, "arm": "B1"}
    assert Limits.from_manifest(manifest) == (RUN, Limits(1000, 5000, 1))
    assert code_of(lambda: Limits.from_manifest({**manifest, "schema": "os-optics.run.v2"})) == "MANIFEST_UNSUPPORTED"
    shared = {"schema": "os-optics.numerical-job.v1", "run_id": RUN, "job": "j", "attempt": 1, "kind": "optics",
              "input_sha256": SHA, "remaining_us": 5, "deadline_us": 9}
    assert JobRequest.from_document(shared, ["x"]).remaining_us == 5
    assert code_of(lambda: JobRequest.from_document({**shared, "argv": ["x"]}, ["x"])) == "REQUEST_UNSUPPORTED"
    for bad in ({"kind": "chat"}, {"input_sha256": "A" * 64}, {"job": "../x"}, {"argv": "true"}, {"argv": []},
                {"attempt": 0}, {"env": {"N": 4}}, {"cores": True}, {"result": "../x"}, {"remaining_us": 1.5}, {"inputs": "file"}):
        assert code_of(lambda: request(**bad)) == "BAD_ARGUMENT"


# --------------------------------------------------------------------------------------------- capability gaps

@pytest.fixture
def fake_cgroup(tmp_path, monkeypatch):
    """A folder with the files of a cgroup. It has no kernel behind it and proves nothing."""
    root = tmp_path / "cgroup"
    root.mkdir()
    (root / "cgroup.procs").write_text("")
    monkeypatch.setattr(boundary.supervisor, "LINUX", True)
    monkeypatch.setattr(boundary, "own_cgroup", lambda: root)
    return root


@pytest.mark.skipif(os.name != "posix", reason="POSIX boundaries")
def test_a_required_boundary_without_proof_is_refused(fake_cgroup, monkeypatch):
    def gaps(mode, **options):
        with pytest.raises(wc.WorkflowError) as error:
            boundary.select(mode, **options)
        assert error.value.code == "BOUNDARY_UNAVAILABLE"
        return error.value.details["gaps"]

    monkeypatch.setattr(boundary.shutil, "which", lambda _: None)
    assert gaps("strict") == ["CGROUP_NOT_DELEGATED", "BUBBLEWRAP_MISSING"]
    assert gaps("strict", cgroup=fake_cgroup) == ["BUBBLEWRAP_MISSING"]
    assert gaps("cgroup", cgroup=fake_cgroup)  # writable files alone are no proof
    monkeypatch.setattr(boundary, "own_cgroup", lambda: None)
    assert gaps("cgroup") == ["CGROUP_V2_MISSING"]
    assert boundary.select("auto").mode == "local"
    report = boundary.capabilities()
    assert report["local"]["available"] and not report["local"]["contained"] and not report["strict"]["contained"]
    monkeypatch.setattr(boundary.supervisor, "LINUX", False)
    assert gaps("strict")[0] == "PLATFORM"
    assert boundary.capabilities()["local"]["coverage"] == "waited_children"


def test_a_rate_quota_is_reported_apart_from_the_cumulative_budget(tmp_path, monkeypatch):
    launch = {"outcome": tmp_path / "o", "folder": tmp_path, "cwd": tmp_path, "grace_s": 1.0, "cpu_limit_s": 7}
    found = boundary.Boundary("cgroup", tmp_path)
    assert found.prepare(["true"], cores=2, **launch).quota == "declared"  # no CPU controller in the leaf

    def mkdir(path, *_, **__):  # the kernel fills a new leaf when the controller is enabled
        os.mkdir(path)
        with open(os.path.join(path, "cpu.max"), "w", encoding="ascii") as handle:
            handle.write("max 100000")

    monkeypatch.setattr(boundary.Path, "mkdir", mkdir)
    limited = found.prepare(["true"], cores=2, **launch)
    assert limited.quota == "enforced"
    with open(os.path.join(limited.leaf, "cpu.max"), encoding="ascii") as handle:
        assert handle.read().startswith("200000 100000")


@pytest.mark.skipif(os.name != "posix", reason="POSIX runner")
def test_receipts_can_be_read_line_by_line(new, capsys):
    meter = new()
    published(meter, admit(meter), outcome(5, 0))
    assert main(["receipts", str(meter.state), "--actor", "host-1", "--ndjson"]) == 0
    (line,) = capsys.readouterr().out.splitlines()
    assert json.loads(line)["source_id"] == "numeric-1"
    assert main(["probe"]) == 0
    assert json.loads(capsys.readouterr().out)["local"]["available"]


def test_help_works_without_the_engine(capsys):
    assert main(["--help"]) == 0
    assert "numerical_jobs" in capsys.readouterr().out
    assert main(["run", "--help"]) == 0
