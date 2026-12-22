"""Cost follows work performed, including failed attempts. Reservations and wrapper clocks never become usage."""

import csv
import json

import pytest

from os_optics_kit import study_tool, workflow_common as wc
from os_optics_kit.study import execute_study, plan_study, store, study_budget
from tests.test_study import FAKE, INTERRUPTING, fake_requests, header
from tests.workflow_fixtures import expander, invoke, requires_engine


DIGEST = wc.canonical_digest({"input": 1})


def _job(code="measure", **changes):
    return {"code": code, "request_hash": DIGEST, "attempt": 1, "start": "2025-01-01T10:00:00Z",
            "end": "2025-01-01T10:01:00Z", "wall_s": 60, "exit": 0, **changes}


def _csv(path, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_serial_csv_duplicate_and_wrapper_clocks_do_not_add_charges(tmp_path):
    path = tmp_path / "serial.csv"
    # A receipt's file digest and command do not identify a job's complete inputs.
    base = {"code": "batch", "category": "ZOS", "start": "2025-01-01T10:00:00Z", "end": "2025-01-01T10:01:00Z",
            "exit": 1, "wall_s": 60, "sha": DIGEST, "argv": '["worker", "a,b"]'}
    rows = [base, {**base, "code": "outer", "category": "wrapper", "exit": 0, "wall_s": 90},
            {**base, "code": "inner", "category": "wrapper", "exit": 0},
            {**base, "code": "before", "category": "preparation", "exit": 0}]
    _csv(path, rows)
    code, report, err = invoke(study_tool.main, ["budget", "--receipt", str(path), "--receipt", str(path),
                                                 "--quota-exclusive-min", "2", "--reserve-exclusive-min", "0.5"])
    assert code == 0, err
    external = report["external"]
    assert (external["native_attempts"], external["wrappers_ignored"], external["duplicates"]) == (1, 2, 4)
    assert external["preparations_without_cpu"] == 1
    assert external["failed"]["shown"] == [{"code": "batch", "category": "native", "attempt": 1, "exit": 1}]
    assert report["core"]["booked_min"] == 0
    assert report["exclusive"] == {"booked_min": 1, "reserved_min": 0.5, "accounted_min": 1.5,
                                   "quota_min": 2, "remaining_min": 0.5}
    assert external["without_request_hash"] == 4
    code, report, err = invoke(study_tool.main, ["budget", "--receipt", str(path), "--check-resume", "batch", DIGEST])
    assert code == 4 and report is None and json.loads(err)["error"]["code"] == "STUDY_IDENTITY_CHANGED"


def test_receipts_survive_retry_and_reservations_are_not_spend(tmp_path):
    failed = _job(exit=2, status="TIMED_OUT")
    success = _job(attempt=2, start="2025-01-01T11:01:00+01:00", end="2025-01-01T11:01:15+01:00",
                   wall_s=15, status="COMPLETED")
    path = wc.write_json(tmp_path / "measure.run.json", failed)
    code, report, err = invoke(study_tool.main, ["budget", "--receipt", str(path), "--check-resume", "measure", DIGEST])
    assert code == 0, err
    assert report["external"]["resume"]["action"] == "RETRY"
    receipts = [success, path, failed, _job("prep", category="preparation", cpu_s=30),
                _job("join", category="workflow", cpu_s=60), _job("parent", category="wrapper", cpu_s=90)]
    report = study_budget(receipts=receipts, check_resume=("measure", DIGEST), quota_core_min=2,
                          reserve_core_min=1, quota_exclusive_min=1.25)
    assert report["status"] == "OVER_BUDGET"
    assert report["core"] == {"booked_min": 1.5, "reserved_min": 1, "accounted_min": 2.5,
                              "quota_min": 2, "remaining_min": -0.5}
    assert report["exclusive"]["booked_min"] == 1.25 and report["exclusive"]["remaining_min"] == 0
    external = report["external"]
    assert external["failed"]["total"] == 1 and external["duplicates"] == 1
    assert external["resume"] == {"code": "measure", "attempt": 2, "category": "native", "action": "CHECK_OUTPUTS"}


def test_queued_and_running_are_unsettled_then_count_once_even_with_snapshots_in_reverse_order():
    running = _job(end=None, exit=None, wall_s=None, status="RUNNING")
    queued = {**running, "start": None, "status": "QUEUED"}
    for snapshot in (queued, running):
        report = study_budget(receipts=[snapshot], check_resume=("measure", DIGEST))
        assert report["status"] == "INCOMPLETE"
        assert report["external"]["resume"]["action"] == "WAIT"
        assert report["external"]["outstanding"]["shown"][0]["state"] == snapshot["status"]
        assert report["exclusive"]["booked_min"] == 0
    for snapshots in ([queued, running, _job()], [_job(), running, queued]):
        report = study_budget(receipts=snapshots)
        assert report["status"] == "DESCRIBED"
        assert report["external"]["duplicates"] == 2 and report["exclusive"]["booked_min"] == 1


@pytest.mark.parametrize("jobs,code", [
    ([_job(), _job(request_hash="a" * 64, attempt=2)], "STUDY_IDENTITY_CHANGED"),
    ([_job(), _job(exit=1)], "BUDGET_INVALID"),
    ([_job(), _job(wall_s=61)], "BUDGET_INVALID"),
    ([_job(), _job("other", start="2025-01-01T11:00:30+01:00")], "BUDGET_OVERLAP"),
    ([_job(end=None, exit=None, wall_s=None), _job("other")], "BUDGET_OVERLAP"),
])
def test_ambiguous_or_overlapping_jobs_are_refused(jobs, code):
    with pytest.raises(wc.WorkflowError) as error:
        study_budget(receipts=jobs)
    assert error.value.code == code


@pytest.mark.parametrize("changes", [
    {"attempt": 0}, {"attempt": True}, {"exit": False}, {"wall_s": -1}, {"wall_s": "nan"}, {"cpu_s": "inf"},
    {"end": None}, {"end": "2025-01-01T09:59:00Z"}, {"start": "2025-01-01T10:00:00"},
    {"status": "FAILED"}, {"code": " "}, {"category": "unknown"}, {"request_hash": "abc"},
    {"wall_s": None}, {"category": "workflow"},
])
def test_malformed_receipts_are_not_billed_as_zero(changes):
    with pytest.raises(wc.WorkflowError) as error:
        study_budget(receipts=[_job(**changes)])
    assert error.value.code == "BUDGET_INVALID"


def test_lock_timeout_with_zero_occupancy_inside_another_job():
    locked = _job("waiting", exit=1, status="FAILED", queue_s=15, wall_s=0,
                  start="2025-01-01T10:00:30Z", end="2025-01-01T10:00:30Z")
    report = study_budget(receipts=[_job(), locked])
    assert report["exclusive"]["booked_min"] == 1
    assert report["external"]["failed"]["shown"][0]["code"] == "waiting"


def test_retry_links_match_the_actual_bytes_of_the_preceding_receipt(tmp_path):
    first = wc.write_json(tmp_path / "first.run.json", _job(exit=1))
    retry = _job(attempt=2, previous_record_sha256=wc.sha256_file(first),
                 start="2025-01-01T10:01:00Z", end="2025-01-01T10:02:00Z")
    latest = wc.write_json(tmp_path / "next.run.json", retry)
    missing = study_budget(receipts=[latest])
    assert missing["status"] == "INCOMPLETE" and missing["external"]["unchecked_predecessors"] == 1
    serial = tmp_path / "serial.csv"
    _csv(serial, [{**_job(exit=1), "category": "native", "sha": wc.sha256_file(first)}])
    claimed = study_budget(receipts=[latest, serial])
    assert claimed["status"] == "INCOMPLETE" and claimed["external"]["unchecked_predecessors"] == 1
    complete = study_budget(receipts=[latest, first])
    assert complete["status"] == "DESCRIBED" and complete["exclusive"]["booked_min"] == 2
    first.write_bytes(first.read_bytes() + b" ")
    with pytest.raises(wc.WorkflowError) as error:
        study_budget(receipts=[first, latest])
    assert error.value.code == "STUDY_IDENTITY_CHANGED"


def test_missing_attempts_are_unsettled_without_explicit_predecessor_links():
    later = _job(attempt=3, start="2025-01-01T10:02:00Z", end="2025-01-01T10:03:00Z")
    for jobs, gap in (([later], 2), ([_job(exit=1), later], 1)):
        report = study_budget(receipts=jobs)
        assert report["status"] == "INCOMPLETE"
        assert report["external"]["unchecked_predecessors"] == gap
        assert report["exclusive"]["booked_min"] == len(jobs)


def test_a_later_attempt_cannot_predate_an_earlier_attempt():
    with pytest.raises(wc.WorkflowError) as error:
        study_budget(receipts=[_job(attempt=2), _job(start="2025-01-01T10:02:00Z", end="2025-01-01T10:03:00Z")])
    assert error.value.code == "BUDGET_INVALID"


def test_invalid_arguments_and_mismatched_resume_have_cli_errors(tmp_path):
    path = wc.write_json(tmp_path / "measure.run.json", _job())
    for args in ([], ["--receipt", str(path), "--quota-core-min", "-1"],
                 ["--receipt", str(path), "--reserve-exclusive-min", "inf"],
                 ["--receipt", str(path), "--check-resume", "measure", "0" * 64]):
        code, report, err = invoke(study_tool.main, ["budget", *args])
        assert code == 4 and report is None
        if "--check-resume" in args:
            assert json.loads(err)["error"]["code"] == "STUDY_IDENTITY_CHANGED"
    code, report, err = invoke(study_tool.main, ["budget", "--receipt", str(path), "--quota-exclusive-min", "0"])
    assert code == 1 and report["status"] == "OVER_BUDGET", err


@pytest.mark.parametrize("scheduler", ["serial", "process"])
def test_worker_failure_and_retry_survive_record_replacement_and_healthy_resume(tmp_path, scheduler):
    plan_study(tmp_path, header(), fake_requests([1, 2], fail=("s0002",)))
    execute_study(tmp_path, scheduler=scheduler, evaluator=FAKE)
    plan_study(tmp_path, header(), fake_requests([1, 2]), resume=True)
    summary = execute_study(tmp_path, evaluator=FAKE, resume=True)
    assert (summary.reused, summary.ran) == (1, 1)
    before = study_budget(tmp_path)
    attempts = [e for e in store.read_journal(tmp_path) if e["event"] in ("finished", "failed")]
    assert [event["attempt"] for event in attempts] == [1, 1, 2]
    assert all(event["execution"] and event["request_hash"] and event["worker_s"] > 0 for event in attempts)
    worker = before["worker"]
    assert worker["core_min"] == pytest.approx(sum(event["worker_s"] for event in attempts) / 60)
    assert worker["attempts"] == 3 and worker["unmetered"] == 0
    assert worker["failed"]["shown"] == [{"sample_id": "s0002", "attempt": 1, "code": "WORKER_EXCEPTION"}]
    execute_study(tmp_path, evaluator=FAKE, resume=True)
    assert study_budget(tmp_path) == before
    report = study_budget(tmp_path, receipts=[_job("post", category="workflow", cpu_s=120)], reserve_core_min=1)
    assert report["core"]["booked_min"] == pytest.approx(2 + worker["core_min"])
    assert report["core"]["accounted_min"] == pytest.approx(3 + worker["core_min"])


@requires_engine
def test_session_charges_an_extra_full_run_once(tmp_path):
    from os_optics_kit.study import keep, make_request

    plan_study(tmp_path, header(), [make_request("a", expander())], evaluator="session")
    execute_study(tmp_path, evaluator="session")
    assert keep.keep_runs(tmp_path, "all")["made"] == ["a"]
    report = study_budget(tmp_path)
    assert report["worker"]["attempts"] == 2 and report["worker"]["unmetered"] == 0
    assert keep.keep_runs(tmp_path, "all")["reused"] == ["a"]
    assert study_budget(tmp_path) == report


def test_legacy_record_fallback_and_missing_costs_are_explicit(tmp_path):
    plan_study(tmp_path, header(), fake_requests([1]))
    execute_study(tmp_path, evaluator=FAKE)
    path = store.sample_path(tmp_path, "s0001")
    record = wc.read_json(path)
    record["timing"] = {"run_s": 90}
    record["attempts"] = 2
    wc.write_json(path, record)
    journal = tmp_path / store.JOURNAL_FILE
    journal.write_text("", encoding="utf-8")
    store.append_journal(tmp_path, "started", "s0001", attempt=1)
    store.append_journal(tmp_path, "failed", "s0001", state="FAILED", code="WORKER_LOST")
    store.append_journal(tmp_path, "started", "s0001", attempt=2)
    store.append_journal(tmp_path, "finished", "s0001", state="COMPLETED")
    code, report, err = invoke(study_tool.main, ["budget", str(tmp_path)])
    assert code == 2 and report["status"] == "INCOMPLETE", err
    assert report["core"]["booked_min"] == 1.5
    assert report["worker"]["legacy_run_times"] == 1 and report["worker"]["unmetered"] == 1
    journal.write_text("{", encoding="utf-8")
    assert store.read_journal(tmp_path) == []
    with pytest.raises(wc.WorkflowError) as error:
        study_budget(tmp_path)
    assert error.value.code == "BUDGET_INVALID"


@pytest.mark.parametrize("journal", [(), (3,), (1, 3), (1,)])
def test_missing_worker_retries_do_not_erase_unknown_costs_or_the_surviving_measurement(tmp_path, journal):
    plan_study(tmp_path, header(), fake_requests([1]))
    execute_study(tmp_path, evaluator=FAKE)
    path = store.sample_path(tmp_path, "s0001")
    record = wc.read_json(path)
    wc.write_json(path, {**record, "attempts": 3, "timing": {"run_s": 90}})
    (tmp_path / store.JOURNAL_FILE).write_text("", encoding="utf-8")
    for attempt in journal:
        store.append_journal(tmp_path, "started", "s0001", attempt=attempt)
        if attempt == 1:
            store.append_journal(tmp_path, "failed", "s0001", state="FAILED", worker_s=30)
        else:
            store.append_journal(tmp_path, "finished", "s0001", state="COMPLETED")
    report = study_budget(tmp_path)
    assert report["status"] == "INCOMPLETE"
    worker = report["worker"]
    assert worker["attempts"] == 3
    assert worker["legacy_run_times"] == 1
    assert worker["unmetered"] == (1 if 1 in journal else 2)
    assert worker["core_min"] == (2 if 1 in journal else 1.5)


def test_missing_journal_preserves_failure_without_billing_a_placeholder_duration(tmp_path):
    plan_study(tmp_path, header(), fake_requests([1, 2], fail=("s0001",), refuse=("s0002",)))
    execute_study(tmp_path, evaluator=FAKE)
    (tmp_path / store.JOURNAL_FILE).write_text("", encoding="utf-8")
    report = study_budget(tmp_path)
    assert report["status"] == "INCOMPLETE"
    worker = report["worker"]
    assert worker["attempts"] == worker["unmetered"] == 1 and worker["core_min"] == 0
    assert worker["failed"]["shown"] == [{"sample_id": "s0001", "attempt": 1, "code": "WORKER_EXCEPTION"}]


@pytest.mark.parametrize("state,event", [("KEPT", "kept"), ("FAILED", "kept_run_failed")])
def test_legacy_kept_run_only_recovers_the_latest_measurement(tmp_path, state, event):
    plan_study(tmp_path, header(), fake_requests([1]), evaluator="session")
    request = store.read_request(tmp_path, "s0001")
    record = {"sample_id": "s0001", "state": "COMPLETED", "outcome": "PASS", "attempts": 1,
              "request_hash": request["request_hash"], "worker": "pid-123", "timing": {"run_s": 90},
              "kept_run": {"state": state, "seconds": 60}}
    wc.write_json(store.sample_path(tmp_path, "s0001"), record)
    store.append_journal(tmp_path, "started", "s0001", attempt=1)
    store.append_journal(tmp_path, "finished", "s0001", state="COMPLETED")
    store.append_journal(tmp_path, "kept_run_failed", "s0001")
    store.append_journal(tmp_path, event, "s0001")
    if state == "KEPT":
        store.append_journal(tmp_path, "kept_run_reused", "s0001")
    report = study_budget(tmp_path)
    assert report["status"] == "INCOMPLETE"
    worker = report["worker"]
    assert worker["attempts"] == 3 and worker["unmetered"] == 1
    assert worker["legacy_run_times"] == 2 and worker["core_min"] == 2.5
    assert worker["failed"]["total"] == (2 if state == "FAILED" else 1)


def test_kept_runs_of_two_evaluations_are_distinct_when_the_journal_loses_its_tail(tmp_path):
    request = fake_requests([1])[0]
    plan_study(tmp_path, header(), [request], evaluator="session")
    store.append_journal(tmp_path, "started", "s0001", attempt=1)
    store.append_journal(tmp_path, "finished", "s0001", state="COMPLETED", worker_s=60)
    store.append_journal(tmp_path, "kept", "s0001", worker_s=60)
    record = {"sample_id": "s0001", "state": "COMPLETED", "outcome": "PASS", "attempts": 2,
              "request_hash": request["request_hash"], "worker": "pid-123", "timing": {"worker_s": 60},
              "kept_run": {"state": "KEPT", "seconds": 60}}
    wc.write_json(store.sample_path(tmp_path, "s0001"), record)
    worker = study_budget(tmp_path)["worker"]
    assert worker["attempts"] == 4 and worker["core_min"] == 4
    assert worker["unmetered"] == 0 and worker["legacy_run_times"] == 1


@pytest.mark.parametrize("first,second", [("a", "b"), ("b", "a")])
def test_rounded_native_timestamps_at_an_interval_boundary_are_independent_of_job_names(first, second):
    # The monotonic wall clock measures a short job even when both timestamps round to the same second.
    short = _job(first, end="2025-01-01T10:00:00Z", wall_s=0.2)
    later = _job(second, start="2025-01-01T11:00:00+01:00", end="2025-01-01T10:00:01Z", wall_s=0.8)
    for receipts in ([short, later], [later, short]):
        assert study_budget(receipts=receipts)["exclusive"]["booked_min"] == pytest.approx(1 / 60)
    # A positive occupation strictly inside another interval still conflicts.
    with pytest.raises(wc.WorkflowError) as error:
        study_budget(receipts=[short, dict(later, start="2025-01-01T09:59:59Z")])
    assert error.value.code == "BUDGET_OVERLAP"


def test_contradictory_terminal_snapshots_are_not_identical_retries():
    failed = _job(exit=124, status="FAILED")
    with pytest.raises(wc.WorkflowError) as error:
        study_budget(receipts=[failed, _job(exit=124), dict(failed, status="TIMED_OUT")])
    assert error.value.code == "BUDGET_INVALID"


def test_cancel_resume_and_replan_only_charge_started_work(tmp_path):
    plan_study(tmp_path, header(), fake_requests([1, 2], extra={"s0001": {"interrupt": True}}))
    execute_study(tmp_path, evaluator=INTERRUPTING)
    first = study_budget(tmp_path)["worker"]
    assert first["cancelled"] == first["attempts"] == 1 and first["unmetered"] == 0
    execute_study(tmp_path, resume=True, evaluator=INTERRUPTING)
    plan_study(tmp_path, header(), fake_requests([3, 2]), resume=True)
    execute_study(tmp_path, resume=True, evaluator=INTERRUPTING)
    final = study_budget(tmp_path)["worker"]
    assert final["attempts"] == 4 and final["unmetered"] == 0 and final["cancelled"] == 1
    assert final["core_min"] == pytest.approx(sum(e.get("worker_s", 0) for e in store.read_journal(tmp_path)) / 60)


def test_quota_rounding_does_not_hide_a_nonzero_charge_against_zero():
    post = _job(category="workflow", cpu_s=6)
    report = study_budget(receipts=[post], reserve_core_min=0.2, quota_core_min=0.3)
    assert report["status"] == "DESCRIBED" and report["core"]["remaining_min"] == 0
    report = study_budget(receipts=[_job()], reserve_core_min=1e-13, quota_core_min=0)
    assert report["status"] == "OVER_BUDGET" and report["core"]["remaining_min"] == -1e-13
