"""Operation-level authorization, observable reviews and replay under synthetic host receipts."""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import queue
import time
from unittest import mock

import pytest

from os_optics_kit import workflow_common as wc
from os_optics_kit.delivery import Portfolio, ledger, portfolio as portfolios, replay
from os_optics_kit.design_scope import guard_delivery
from tests.test_tree_portfolio import commit, outside_a_host, refuse  # noqa: F401
from tests.workflow_fixtures import ENGINE_MISSING, HAS_ENGINE

pytestmark = pytest.mark.skipif(not HAS_ENGINE, reason=ENGINE_MISSING)
BRIEF = {"brief": "Design one imaging lens.", "constraints": "Fixed mechanical datum."}
READING = {"quantity": "mtf", "unit": "1", "value": .36, "field": 0, "axis": "x"}


class Run:
    def __init__(self, folder, arm="Full", budget=1000, assignment=None):
        self.folder = folder
        self.lead = self.client("one")
        self.host = self.client("meter")
        self.root = self.lead.init(commit(folder), task="lens", capacity=2, budget_us=budget, arm=arm,
                                   host="meter", meter="synthetic", public=BRIEF, assignment=assignment)
        self.run_id = self.lead.list()["run_id"]

    def client(self, name):
        return Portfolio(workspace=self.folder, instance=name)

    def assign(self, role, name, previous=None):
        self.lead.event("assign", {"post": role, "previous": previous, "instance": name})
        return self.client(name)

    def job(self, name, who=None, cause=None, **args):
        who = who or self.lead
        decision = who.event("decision", {"decision": "choose-" + name}, causes=((cause or self.root)["id"],))
        return who.event("job", {"job": name, "kind": "external", "input_sha256": wc.canonical_digest(name), **args},
                         causes=(decision["id"],))

    def data(self, job, cpu, status="succeeded", attempt=1, **kwargs):
        data = {"job": job, "run_id": self.run_id, "execution": f"{job}-{attempt}", "attempt": attempt,
                "input_sha256": wc.canonical_digest(job), "status": status, "started_us": 10,
                "user_us": cpu - cpu // 4, "system_us": cpu // 4, "wall_us": cpu + 20, "verified": True}
        if status == "succeeded":
            data.update(result_sha256=wc.canonical_digest([job]), measurements=[READING])
        return {**data, **kwargs}

    def receipt(self, *args, **kwargs):
        return self.host.event("receipt", self.data(*args, **kwargs))


def assignment(roster="fixed", reviews=False, secretary=False):
    return {"schema": "os-optics.assignment.v1", "roster": roster,
            "execution": "owner" if roster == "single" else "posts",
            "reviews": ["optical", "mission"] if reviews else [], "secretary": secretary}


@pytest.mark.parametrize("reviews,secretary", [(False, False), (True, False), (False, True), (True, True)])
def test_fixed_assignment_keeps_execution_separate_from_optional_support(tmp_path, monkeypatch, reviews, secretary):
    from os_optics_kit import cli

    commit(tmp_path)
    config = assignment(reviews=reviews, secretary=secretary)
    r = Run(tmp_path, "B1", assignment=config)
    roles = r.lead.list()["capabilities"]
    assert roles["mission"] == roles["optical"] == reviews and roles["secretary"] == secretary
    assert not roles["reorganize"] and not roles["owner_executes"]
    refuse("DELIVERY_DENIED", r.job, "lead")
    refuse("DELIVERY_DENIED", r.assign, "helper", "third")
    worker = r.assign("executor", "worker")
    refuse("DELIVERY_DENIED", r.job, "orphan", worker)
    r.lead.event("delegate", {"task_id": "lens", "post": "executor"})
    refuse("DELIVERY_DENIED", r.lead.event, "reassign", {"task_id": "lens", "post": "helper"})
    if secretary:
        clerk = r.assign("secretary", "clerk")
        clerk.event("record", {"kind": "brief", "sha256": "a" * 64})
        refuse("DELIVERY_DENIED", clerk.event, "job", {})
        refuse("DELIVERY_DENIED", clerk.close, expect=0)
    else:
        refuse("DELIVERY_DENIED", r.assign, "secretary", "clerk")
    invite = {"kind": "optical", "review": "review", "instance": "reviewer"}
    if reviews:
        r.lead.event("invite", invite)
    else:
        refuse("DELIVERY_DENIED", r.lead.event, "invite", invite)
    r.job("measure", worker, task_id="lens")
    r.receipt("measure", 20)
    candidate = commit(tmp_path, delta=0.01)
    refuse("DELIVERY_DENIED", worker.add, candidate, expect=0)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DSH_SESSION_ID", "one")
    assert cli.main(["edit", "--help"]) == 4
    assert cli.main(["jobs", "--help"]) == 4
    assert cli.main(["node", "reproduce", "HEAD"]) == 4
    r.lead.add(candidate, expect=0)
    r.lead.close(expect=1)
    result = replay(r.lead.ledger())
    assert result["assignment"] == config and result["spent_us"] == 20
    assert result["attribution"][0]["task_id"] == "lens"
    assert result["attribution"][0]["unattributed_us"] == 20


def test_flexible_assignment_moves_task_and_refuses_retry_by_previous_post(tmp_path):
    commit(tmp_path)
    r = Run(tmp_path, assignment=assignment("flexible", True, True))
    worker = r.assign("executor", "worker")
    r.lead.event("delegate", {"task_id": "shape", "post": "executor"})
    r.job("work", worker, task_id="shape")
    transient = r.receipt("work", 1, "transient", reconciled=True)
    r.lead.event("reassign", {"task_id": "shape", "post": "helper"})
    helper = r.assign("helper", "next")
    refuse("DELIVERY_DENIED", worker.event, "retry", {"job": "work"}, causes=(transient["id"],))
    r.job("next", helper, task_id="shape")
    r.receipt("next", 5)
    assert r.lead.list()["spent_us"] == 6


def test_assignment_cli_solo_replays_once_per_attempt_including_interrupted_work(tmp_path, capsys):
    from os_optics_kit import cli

    commit(tmp_path)
    config = assignment("single")
    assert cli.main(["node", "portfolio", "init", "HEAD", "--workspace", str(tmp_path), "--assignment",
                     json.dumps(config), "--budget-us", "1000", "--meter", "synthetic", "--host", "meter",
                     "--instance", "one"]) == 0
    issued = json.loads(capsys.readouterr().out)
    p = Portfolio(workspace=tmp_path, instance="one")
    host = Portfolio(workspace=tmp_path, instance="meter")
    decision = p.event("decision", {"decision": "choose"}, causes=(issued["id"],))
    for name, design, operation in [("measure", "a", "nominal"), ("combine", "b", "mixed")]:
        source = {"action": "action-" + name, "origin": "team", "operation": operation, "design_sha256": design * 64}
        if name == "combine":
            source.update(origin="automatic", parent_job="measure")
        p.event("job", {"job": name, "kind": "external", "input_sha256": "a" * 64, "attribution": source},
                causes=(decision["id"],))
    args = {"run_id": p.list()["run_id"], "job": "measure", "execution": "first", "attempt": 1,
            "input_sha256": "a" * 64, "started_us": 0, "user_us": 5, "system_us": 2, "wall_us": 10, "verified": True}
    host.event("receipt", dict(args, status="running"))
    first = host.event("receipt", dict(args, status="transient", user_us=6, reconciled=True))
    p.event("retry", {"job": "measure"}, causes=(first["id"],))
    host.event("receipt", dict(args, attempt=2, execution="second", started_us=10, status="cancelled"))
    final = dict(args, job="combine", execution="mix", status="succeeded", result_sha256="c" * 64)
    refuse("DELIVERY_INVALID", host.event, "receipt", dict(final, exclusive_us={"nominal": 5, "search": 5}))
    refuse("DELIVERY_INVALID", host.event, "receipt", dict(final, evidence={"evaluated": 2, "passed": 2, "unknown": 1}))
    evidence = {"evaluated": 5, "passed": 2, "unknown": 1, "sample_set_sha256": "d" * 64}
    host.event("receipt", dict(final, exclusive_us={"tolerance-evaluation": 4}, evidence=evidence))
    p.close(expect=0)
    view = replay(p.ledger())
    rows = view["attribution"]
    assert [x["status"] for x in rows] == ["transient", "cancelled", "succeeded"]
    assert sum(x["inclusive_us"] for x in rows) == view["spent_us"] == 22
    assert [x["unattributed_us"] for x in rows] == [0, 0, 3]
    assert rows[-1]["parent_job"] == "measure" and rows[-1]["evidence"] == evidence
    assert rows[0]["design_sha256"] != rows[-1]["design_sha256"]


def start(person, name, at=1):
    return person.event("call-start", {"call": name, "model": "synthetic", "started_us": at})


def end(person, name, at=20):
    return person.event("call-end", {"call": name, "ended_us": at, "provider_us": None})


def boundary(host, **signals):
    data = dict.fromkeys(("fatal", "hard", "pending", "waiting", "returned", "authority_ended"), False)
    return host.event("boundary", {**data, **signals})


def test_solo_serial_calls_parallel_jobs_replacement_and_partial_charges(tmp_path):
    commit(tmp_path)
    r = Run(tmp_path, "B0")
    lead = r.lead
    refuse("DELIVERY_DENIED", r.assign, "assistant", "another")
    start(lead, "c1")
    refuse("CALL_LIMIT", start, lead, "c2")
    r.job("a")
    r.job("b")
    refuse("CALL_ACTIVE", r.assign, "designer", "two", "one")
    end(lead, "c1")
    refuse("WORK_PENDING", lead.close, expect=0, spent_us=0)
    refuse("DELIVERY_DENIED", lead.event, "receipt", r.data("a", 100))
    refuse("UNMETERED", r.receipt, "a", 100, verified=False)
    refuse("ATTEMPT_INVALID", r.receipt, "a", 50, "running", result_sha256="a" * 64)
    refuse("ATTEMPT_INVALID", r.receipt, "a", 50, "succeeded", reconciled=False)
    assert lead.list()["spent_us"] == 0
    r.receipt("a", 77, "running", step=2)
    first = r.receipt("a", 100, "running", step=3)
    assert first["spent_us"] == 100
    refuse("SPEND_INVALID", r.receipt, "a", 90, "running")
    refuse("EXECUTION_REUSED", r.receipt, "b", 120, "running", execution="a-1")
    refuse("SPEND_INVALID", lead.remove, r.root["after"][0], expect=0, spent_us=121)
    other = r.assign("designer", "two", "one")
    refuse("DELIVERY_DENIED", lead.list)
    refuse("CALL_LIMIT", start, other, "c2", 19)
    start(other, "c2", 20)
    end(other, "c2")
    other.event("cancel", {"job": "b"})
    r.receipt("b", 32, "cancelled")
    refuse("ATTEMPT_INVALID", r.receipt, "b", 32, "cancelled")
    refuse("ATTEMPT_INVALID", r.receipt, "a", 120, "transient", reconciled=False)
    failed = r.receipt("a", 120, "transient", reconciled=True)
    other.event("retry", {"job": "a"}, causes=(failed["id"],))
    refuse("INTERVAL_INVALID", r.receipt, "a", 14, "transient", attempt=2, reconciled=True, started_us=149)
    refused = r.receipt("a", 14, "transient", attempt=2, reconciled=True, started_us=150)
    refuse("RETRY_DENIED", other.event, "retry", {"job": "a"}, causes=(refused["id"],))
    r.job("cache", other, kind="cache")
    r.receipt("cache", 10, "failed")
    assert other.list()["spent_us"] == 120 + 32 + 14 + 10
    other.close(expect=0, spent_us=176)
    out = replay(other.ledger())
    assert out["calls"]["c1"]["provider_us"] is None and out["calls"]["c2"]["role"] == "designer"
    assert out["stop_spent"] == 176 and out["roles"] == {"designer": "two"}
    pct = out["cpu_intervals"]
    assert len(pct) == 100 and pct[9]["step"] == 3 and pct[9]["state"] == "exact"
    assert pct[9]["execution"] == "a-1" and pct[9]["from_spent_us"] == pct[9]["to_spent_us"] == 100
    assert pct[5]["state"] == "bracketed" and pct[17]["state"] == "missing"
    assert (pct[5]["from_spent_us"], pct[5]["to_spent_us"]) == (0, 77)
    assert pct[17]["to_spent_us"] is None
    assert out["interval_counts"] == {"exact": 1, "bracketed": 16, "missing": 83, "with_step": 1}


def test_call_cannot_end_before_its_observations_or_delay_an_unrelated_job(tmp_path):
    commit(tmp_path)
    r = Run(tmp_path, "B0")
    r.job("prior")
    r.job("independent")
    raw = r.receipt("prior", 90)  # available at 120
    r.receipt("independent", 300)  # an unrelated execution with a later end
    refuse("INTERVAL_INVALID", r.lead.event, "call-start", {"call": "c", "model": "m", "started_us": 119},
           causes=(raw["id"],))
    start(r.lead, "c")
    seen = r.lead.event("observe", {"call": "c"}, causes=(raw["id"],))
    decision = r.lead.event("decision", {"call": "c", "decision": "use"}, causes=(seen["id"],))
    assert decision["accepted"]
    refuse("INTERVAL_INVALID", end, r.lead, "c", 20)
    refuse("INTERVAL_INVALID", end, r.host, "c", 119)
    event = end(r.lead, "c", 120)
    ledger = r.lead.ledger()
    assert replay(ledger)["calls"]["c"]["ended"] == 120
    forged = ledger["events"][-1]
    assert forged["id"] == event["id"]
    forged["args"]["ended_us"] = 119
    ledger["head"] = forged["id"] = wc.canonical_digest({k: v for k, v in forged.items() if k != "id"})
    refuse("DELIVERY_CORRUPT", replay, ledger)
    start(r.lead, "next", 120)


def test_fixed_posts_tasks_and_full_reassignment(tmp_path):
    commit(tmp_path)
    r = Run(tmp_path, "B1")
    people = [r.assign(post, post + "-1") for post in ("lens-designer", "imaging-optimizer", "assembly-verifier")]
    staff = people[0]
    for i, person in enumerate([r.lead, *people]):
        start(person, str(i))
    refuse("POST_CHANGED", r.assign, "lens-designer", "duplicate")
    refuse("DELIVERY_DENIED", r.assign, "other", "new")
    refuse("DELIVERY_DENIED", staff.close, expect=0, spent_us=0)
    for i, person in enumerate([r.lead, *people]):
        end(person, str(i))
    for name in ("shape", "compare"):
        r.lead.event("delegate", {"task_id": name, "post": "lens-designer"})
    refuse("DELIVERY_DENIED", r.lead.event, "delegate", {"task_id": "other", "post": "other"})
    refuse("DELIVERY_DENIED", r.lead.event, "reassign", {"task_id": "shape", "post": "assembly-verifier"})
    successor = r.assign("lens-designer", "two", "lens-designer-1")
    assert successor.list()["tasks"] == people[1].list()["tasks"]
    refuse("DELIVERY_DENIED", staff.event, "finish-task", {"task_id": "shape"})
    successor.event("finish-task", {"task_id": "shape"})
    r.job("verify", successor, task_id="compare")
    r.receipt("verify", 23)
    assert people[2].list()["spent_us"] == 23
    refuse("DELIVERY_DENIED", r.lead.event, "invite", {"review": "r", "kind": "optical", "instance": "x"})

    other = tmp_path / "other"
    other.mkdir()
    commit(other)
    f = Run(other)
    refuse("DELIVERY_DENIED", f.host.event, "assign", {"post": "analyst", "previous": None, "instance": "new"})
    analyst = f.assign("analyst", "new")
    f.lead.event("delegate", {"task_id": "shape", "post": "lead"})
    f.lead.event("reassign", {"task_id": "shape", "post": "analyst"})
    analyst.event("finish-task", {"task_id": "shape"})
    # A task may name a new post before its first instance. The order of cause and effect is then delegate, assign.
    for post in ("designer", "mission"):
        refuse("DELIVERY_DENIED", f.lead.event, "delegate", {"task_id": "heat", "post": post})
    refuse("DELIVERY_DENIED", analyst.event, "delegate", {"task_id": "heat", "post": "thermal"})
    refuse("DELIVERY_DENIED", f.lead.event, "reassign", {"task_id": "unknown", "post": "thermal"})
    assert "thermal" not in f.lead.list()["roles"]
    asked = f.lead.event("delegate", {"task_id": "heat", "post": "thermal"})
    assert f.lead.list()["roles"]["thermal"] is None
    f.host.event("assign", {"post": "thermal", "previous": None, "instance": "warm"}, causes=(asked["id"],))
    f.client("warm").event("finish-task", {"task_id": "heat"})
    f.lead.event("delegate", {"task_id": "cool", "post": "lead"})
    f.lead.event("reassign", {"task_id": "cool", "post": "airflow"})
    f.assign("airflow", "wind").event("finish-task", {"task_id": "cool"})
    f.lead.close(expect=0, spent_us=0)
    assert not f.lead.list()["reviews"]


def test_mission_is_frozen_no_path_summary_history_or_spend_then_same_cut_disclosure(tmp_path):
    commit(tmp_path)
    r = Run(tmp_path)
    r.job("early")
    raw = r.receipt("early", 123)
    r.job("late")
    invite = {"kind": "mission", "review": "m", "instance": "fresh", "rules": "Team rules.",
              "rank": [raw["id"]], "explanations": "First by the internal ranking."}
    refuse("INSTANCE_USED", r.lead.event, "invite", {**invite, "instance": "one"})
    r.lead.event("invite", invite)
    reviewer = r.client("fresh")
    for denied in (reviewer.list, reviewer.ledger, reviewer.snapshot):
        refuse("DELIVERY_DENIED", denied)
    refuse("DELIVERY_DENIED", reviewer.event, "job", {})
    refuse("DELIVERY_DENIED", reviewer.event, "job", {"job": "another"})
    denials = r.lead.ledger()["events"][-2:]
    assert len({e["args"]["request_sha256"] for e in denials}) == 2
    refuse("DELIVERY_DENIED", reviewer.event, "assign", {"post": "lead", "instance": "fresh"})
    refuse("DELIVERY_DENIED", reviewer.event, "candidate", {}, ref="../../undisclosed")
    refuse("DELIVERY_DENIED", reviewer.remove, r.root["after"][0], expect=0, spent_us=123)
    refuse("DELIVERY_DENIED", reviewer.close, expect=0, spent_us=123)
    packet = {"review": "m", "stage": "initial", "fresh": True}
    refuse("CALL_REQUIRED", reviewer.event, "packet", packet)
    start(reviewer, "review-first")
    for extra in ("path", "summary", "inherited_context", "rank", "private_reasoning", "credentials"):
        refuse("DELIVERY_INVALID", reviewer.event, "packet", {**packet, extra: "secret-payload"})
    refuse("DISCLOSURE_DENIED", reviewer.event, "packet", {**packet, "fresh": False})
    disclosure = {**packet, "stage": "disclosure"}
    refuse("DISCLOSURE_DENIED", reviewer.event, "packet", disclosure)
    initial = reviewer.event("packet", packet)
    assert initial.keys() == {"status", "packet", "delivery_sha256"}
    assert initial["packet"] == {**BRIEF, "raw": [{"case": "case-0", "readings": [READING]}]}
    assert initial["delivery_sha256"] == wc.canonical_digest(initial["packet"])
    finish = r.receipt("late", 75, measurements=[{**READING, "value": .42}])
    judgment = {"review": "m", "stage": "initial", "delivery_sha256": initial["delivery_sha256"],
                "verdict": "reject", "finding": "Check the edge."}
    refuse("DISCLOSURE_DENIED", reviewer.event, "judgment", {**judgment, "delivery_sha256": "b" * 64})
    assert reviewer.event("judgment", judgment) == {"status": "COMPLETED"}
    refuse("JUDGMENT_SEALED", reviewer.event, "judgment", {**judgment, "verdict": "accept"})
    refuse("INTERVAL_INVALID", end, reviewer, "review-first", 152)
    end(reviewer, "review-first", 153)
    start(reviewer, "review-second", 153)
    second = reviewer.event("packet", disclosure)
    assert second["packet"] == {"rules": invite["rules"], "rank": ["case-0"], "explanations": invite["explanations"],
                                "initial_sha256": initial["delivery_sha256"], "spent_us": 123}
    reviewer.event("judgment", {**judgment, "stage": "disclosure", "delivery_sha256": second["delivery_sha256"]})
    end(reviewer, "review-second", 170)
    records = r.lead.ledger()
    assert "secret-payload" not in json.dumps(records)
    audit = replay(records)["reviews"]["m"]
    assert audit["late_result_ids"] == [finish["id"]]
    assert audit["delivered"] == {"initial": initial["delivery_sha256"], "disclosure": second["delivery_sha256"]}
    receipt = records["events"][audit["judgments"]["disclosure"]["seq"]]["id"]
    decision = r.lead.event("decision", {"decision": "keep"}, causes=(receipt,))
    r.lead.close(expect=0, spent_us=198, causes=(decision["id"],))
    assert r.lead.list()["calls"]["review-second"]["role"] == "mission"


def test_optical_history_and_raw_type_allowlist(tmp_path):
    commit(tmp_path)
    r = Run(tmp_path)
    r.job("early")
    for illegal in ({**READING, "summary": "blind"}, {**READING, "value": "blind"}, {**READING, "quantity": "rank"}):
        refuse("DELIVERY_INVALID", r.receipt, "early", 25, measurements=[illegal])
    r.receipt("early", 25)
    r.lead.event("invite", {"review": "o", "instance": "reader", "kind": "optical"})
    reader = r.client("reader")
    start(reader, "check")
    view = reader.event("packet", {"review": "o", "stage": "initial", "fresh": True})
    assert [e["action"] for e in view["packet"]["technical_history"]] == ["decision", "job", "receipt"]
    refuse("DELIVERY_DENIED", reader.event, "job", {})
    refuse("DELIVERY_DENIED", reader.replace, "a" * 64, "not-a-path", expect=0, spent_us=25)
    refuse("DELIVERY_DENIED", reader.event, "receipt", {})


def test_actual_reviewer_cli_cannot_read_or_write_tree_or_start_study(tmp_path, monkeypatch):
    from os_optics_kit import cli, edit_project, mtf, result_summary, study, tree
    from os_optics_kit.study.imaging.measurement import evaluate
    from tests.workflow_fixtures import invoke

    commit(tmp_path)
    r = Run(tmp_path)
    r.lead.event("invite", {"review": "o", "instance": "reader", "kind": "optical"})
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DSH_SESSION_ID", "reader")
    path = str(tmp_path / "withheld.json")
    for argv in (["node", "commit", path], ["node", "show", "HEAD"], ["node", "portfolio", "replay", path],
                 ["study", "imaging", "consume", path, path, "--out", "result.json"], ["study", "run", path],
                 ["edit", path], ["summary", path], ["node", "show", "HEAD", "--workspace", "other"]):
        code, out, err = invoke(cli.main, argv)
        assert code == 4 and out is None and json.loads(err)["error"]["code"] == "DELIVERY_DENIED"
        assert "withheld" not in err
    refuse("DELIVERY_DENIED", tree.commit, path, workspace=tmp_path)
    refuse("DELIVERY_DENIED", tree.commit, path, workspace=tmp_path / "other")
    refuse("DELIVERY_DENIED", result_summary.summarize_run, path)
    assert not (tmp_path / "result.json").exists()
    refuse("DELIVERY_DENIED", tree.show, "HEAD", project=True)
    refuse("DELIVERY_DENIED", tree.mark, "HEAD", "delivery")
    refuse("DELIVERY_DENIED", tree.status)
    refuse("DELIVERY_DENIED", tree.open_tree, workspace=tmp_path)
    refuse("DELIVERY_DENIED", tree.TreeStore, tmp_path)
    refuse("DELIVERY_DENIED", study.study_budget, delivery=r.lead.path)
    refuse("DELIVERY_DENIED", study.execute_study, tmp_path / "missing")
    refuse("DELIVERY_DENIED", study.read_record, tmp_path / "missing", "s0000")
    refuse("DELIVERY_DENIED", study.evaluators.run_session, {}, tmp_path / "missing")
    refuse("DELIVERY_DENIED", study.write_table, tmp_path, [])
    refuse("DELIVERY_DENIED", study.write_summary, tmp_path, {"rank": [1]})
    refuse("DELIVERY_DENIED", study.finish_study, tmp_path, [])
    refuse("DELIVERY_DENIED", study.aggregate_generic, tmp_path)
    refuse("DELIVERY_DENIED", mtf.run_imaging, tmp_path / "missing", "image")
    refuse("DELIVERY_DENIED", mtf.analyse, tmp_path / "mtf", imaging=path, figures=False)
    assert not any((tmp_path / name).exists() for name in ("mtf", "table.csv", "summary.json", "study.json"))
    code, out, err = invoke(cli.main, ["node", "portfolio", "event", "call-start", "--data", "null",
                                       "--ref", "HEAD~999"])
    assert code == 4 and out is None and json.loads(err)["error"]["code"] == "DELIVERY_INVALID"
    assert "HEAD" not in err and r.root["args"]["candidate"]["node_id"] not in err
    refuse("DELIVERY_DENIED", edit_project.edit_file, path, [], tmp_path / "written")
    refuse("DELIVERY_DENIED", edit_project.run_edited, path, tmp_path / "written")
    refuse("DELIVERY_DENIED", evaluate, {}, 0, {}, lambda req: pytest.fail("executed"))
    refuse("DELIVERY_DENIED", r.lead.ledger)
    refuse("DELIVERY_DENIED", r.lead.remove, r.root["after"][0], expect=0, spent_us=0)
    monkeypatch.delenv("DSH_SESSION_ID")
    denials = [e for e in r.lead.ledger()["events"] if e["action"] == "access" and not e["accepted"]]
    assert len(denials) == 30 and all(e["instance"] == "reader" for e in denials)
    assert {e["args"]["operation"] for e in denials} >= {"edit", "summary", "study"}
    assert r.lead.list()["revision"] == 0
    monkeypatch.setenv("DSH_SESSION_ID", "reader")
    reader = Portfolio()
    start(reader, "c1")
    packet = {"review": "o", "stage": "initial", "fresh": True}
    monkeypatch.setenv("DSH_OSO_CONTEXT", "fork")
    refuse("DISCLOSURE_DENIED", reader.event, "packet", packet)
    monkeypatch.setenv("DSH_OSO_CONTEXT", "fresh")
    assert reader.event("packet", packet)["packet"]["brief"] == BRIEF["brief"]


def test_mission_cannot_read_or_edit_the_legacy_team_journal(tmp_path, monkeypatch):
    from os_optics_kit.team import api, store

    commit(tmp_path)
    r = Run(tmp_path)
    api.init(text="Original", workspace=tmp_path)
    api.ledger_add("strategy", "Frozen ranking", workspace=tmp_path)
    r.lead.event("invite", {"review": "m", "instance": "reader", "kind": "mission",
                            "rules": "Rules", "rank": [], "explanations": "Choices"})
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DSH_SESSION_ID", "reader")
    monkeypatch.setenv("DSH_OSO_CONTEXT", "fresh")
    refuse("DELIVERY_DENIED", store.TeamStore, tmp_path)
    refuse("DELIVERY_DENIED", api.ledger_list)
    refuse("DELIVERY_DENIED", api.ledger_add, "strategy", "Overwrite", workspace=tmp_path)
    refuse("DELIVERY_DENIED", api.ledger_add, "strategy", file=tmp_path / "private.txt")
    refuse("DELIVERY_DENIED", api.skill_root, "user")
    monkeypatch.setenv("DSH_SESSION_ID", "one")
    assert [e["text"] for e in api.ledger_list()["entries"]] == ["Original", "Frozen ranking"]
    denied = [e for e in Portfolio().ledger()["events"] if not e["accepted"]]
    assert len(denied) == 5 and all(e["args"]["operation"] == "team" for e in denied)
    assert "private.txt" not in json.dumps(denied)


def test_missing_pending_evidence_cannot_clear_external_work(tmp_path):
    from os_optics_kit.study import study_budget

    commit(tmp_path)
    r = Run(tmp_path)
    for flag in (True, None):
        boundary(r.host, pending=flag)
        refuse("WORK_PENDING", r.lead.close, expect=0, spent_us=0)
        evidence = study_budget(delivery=r.lead.ledger())
        assert evidence["external_pending"] == flag and evidence["status"] == "INCOMPLETE"
    boundary(r.host, pending=False)
    r.lead.close(expect=0, spent_us=0)


def test_bound_search_cannot_open_or_create_evaluator_batches(tmp_path, monkeypatch):
    from os_optics_kit import cli
    from os_optics_kit.study.imaging.assemblies import assemble, batch, commit_sealed, sealed_batch
    from tests.test_study_assemblies import fixture
    from tests.workflow_fixtures import invoke

    search, evaluator = tmp_path / "search", tmp_path / "evaluator"
    search.mkdir()
    evaluator.mkdir()
    commit(search)
    r = Run(search)
    d = fixture()
    p = d["profile"]
    monkeypatch.chdir(evaluator)
    monkeypatch.setenv("DSH_SESSION_ID", "evaluator")
    path = evaluator / "private.json"
    # An artificial holdout exercises the evaluator path without involving a study.
    sealed = commit_sealed(p, "synthetic", path, [2])
    table = sealed_batch(p, wc.read_json(path), sealed["commitment_sha256"])
    assert assemble(d, table, 0)["batch"]["namespace"] == "sealed"
    monkeypatch.chdir(search)
    monkeypatch.setenv("DSH_SESSION_ID", "one")
    assert assemble(d, batch(p, "development", "demo", 2), 0)["batch"]["namespace"] == "development"
    refuse("DELIVERY_DENIED", commit_sealed, p, "other", search / "other.json", [2])
    refuse("DELIVERY_DENIED", assemble, d, table, 0)
    code, out, err = invoke(cli.main, ["study", "imaging", "assemble", "unknown-design.json",
                                       "--commitment", "withheld.json", "--out", "other.json"])
    assert code == 4 and out is None and json.loads(err)["error"]["code"] == "DELIVERY_DENIED"
    assert "withheld" not in err and not (search / "other.json").exists()
    ledger = r.lead.ledger()
    assert [e["args"]["operation"] for e in ledger["events"] if not e["accepted"]] == [
        "commit_sealed", "sealed_batch", "sealed_batch"]
    assert sealed["commitment_sha256"] not in json.dumps(ledger)


def test_live_meter_cannot_be_claimed_by_name_or_assume_an_idle_scheduler(tmp_path, monkeypatch):
    from os_optics_kit.study import study_budget

    root = commit(tmp_path)
    config = {"task": "lens", "capacity": 2, "budget_us": 100, "host": "supervisor", "meter": "host"}
    unbound = Portfolio(workspace=tmp_path, instance="designer")
    refuse("HOST_SESSION_REQUIRED", unbound.init, root, **config)
    monkeypatch.setenv("DSH_SESSION_ID", "designer")
    designer = Portfolio(workspace=tmp_path)
    issued = designer.init(root, **config)
    decision = designer.event("decision", {"decision": "read"}, causes=(issued["id"],))
    job = {"job": "external", "input_sha256": "a" * 64}
    designer.event("job", {**job, "kind": "external"}, causes=(decision["id"],))
    receipt = {**job, "execution": "x", "attempt": 1, "run_id": designer.list()["run_id"], "verified": True,
               "started_us": 0, "wall_us": 10, "user_us": 4, "system_us": 1, "status": "cancelled"}
    monkeypatch.delenv("DSH_SESSION_ID")
    impostor = Portfolio(workspace=tmp_path, instance="supervisor")
    refuse("HOST_SESSION_REQUIRED", impostor.event, "receipt", receipt)
    refuse("HOST_SESSION_REQUIRED", unbound.ledger)
    monkeypatch.setenv("DSH_SESSION_ID", "designer")
    denied = designer.ledger()["events"][-2:]
    assert all(e["role"] is None and e["spent_us"] == 0 for e in denied)
    monkeypatch.setenv("DSH_SESSION_ID", "supervisor")
    host = Portfolio(workspace=tmp_path)
    host.event("receipt", receipt)
    monkeypatch.setenv("DSH_SESSION_ID", "designer")
    refuse("WORK_PENDING", designer.close, expect=0, spent_us=5)
    monkeypatch.setenv("DSH_SESSION_ID", "supervisor")
    boundary(host, fatal=None)
    monkeypatch.setenv("DSH_SESSION_ID", "designer")
    assert study_budget(delivery=designer.ledger())["status"] == "INCOMPLETE"
    refuse("WORK_PENDING", designer.close, expect=0, spent_us=5)
    monkeypatch.setenv("DSH_SESSION_ID", "supervisor")
    boundary(host)
    monkeypatch.setenv("DSH_SESSION_ID", "designer")
    designer.close(expect=0, spent_us=5)
    assert designer.list()["stop"] == "closed"
    assert study_budget(delivery=designer.ledger())["status"] == "DESCRIBED"


def test_a_delivery_without_a_budget_is_audited_without_a_margin(tmp_path):
    from os_optics_kit.study import study_budget

    root = commit(tmp_path)
    portfolio = Portfolio(workspace=tmp_path, instance="designer")
    portfolio.init(root)
    audit = study_budget(delivery=portfolio.ledger())
    assert (audit["status"], audit["budget_us"], audit["remaining_us"]) == ("INCOMPLETE", None, None)
    assert audit["core"]["quota_min"] is None and audit["core"]["remaining_min"] is None


def test_a_team_delivery_is_closed_to_a_session_bound_to_another_requirement(tmp_path, monkeypatch):
    from os_optics_kit import design_scope, tree
    from os_optics_kit.tree import store

    names = [design_scope.create_requirement(tmp_path, name=n)["id"] for n in ("Lens one", "Lens two")]
    for name in names:
        design_scope.write_current(tmp_path, name, None)
        node = commit(tmp_path)
        if name == names[1]:
            Portfolio(workspace=tmp_path, instance="lead").init(node, arm="Full")
    monkeypatch.setenv("DSH_SESSION_ID", "other")
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", names[0])
    monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert tree.status()["status"] == "COMPLETED"
    assert store.open_store(tmp_path, design=names[0]).node_ids()
    refuse("DELIVERY_DENIED", store.open_store, tmp_path, design=names[1])
    refuse("DELIVERY_DENIED", store.TreeStore, tmp_path, design=names[1])
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", names[1])
    refuse("DELIVERY_DENIED", tree.status)
    refuse("DELIVERY_DENIED", store.open_store, tmp_path, design=names[0])  # its own delivery comes first


def test_readers_check_the_delivery_they_open(tmp_path, monkeypatch):
    """The viewer and the requirement list look at several trees of one workspace from one session."""
    from os_optics_kit import design_scope, requirement_tool
    from os_optics_kit.viewer import tree_source

    open_id, team_id = (design_scope.create_requirement(tmp_path, name=n)["id"] for n in ("Open", "Team"))
    for name in (open_id, team_id):
        design_scope.write_current(tmp_path, name, None)
        node = commit(tmp_path)
    Portfolio(workspace=tmp_path, instance="lead").init(node, arm="Full")
    ledger = design_scope.design_dir(tmp_path, team_id) / "delivery.json"
    design_scope.write_current(tmp_path, open_id, None)
    monkeypatch.setenv("DSH_SESSION_ID", "reader")

    def opened(name):
        source = tree_source.TreeSource(tmp_path, store_root=design_scope.design_dir(tmp_path, name), design=name)
        source.close()
        return source.design

    assert opened(open_id) == open_id
    refuse("DELIVERY_DENIED", opened, team_id)
    listed = {row["id"]: row["nodes"] for row in requirement_tool.list_requirements(workspace=tmp_path)["requirements"]}
    assert listed == {open_id: 1, team_id: 1}
    before = ledger.read_bytes()
    record = design_scope.read_design(tmp_path, team_id)
    refuse("DELIVERY_DENIED", requirement_tool.set_requirement, team_id, statement="Another task", workspace=tmp_path)
    assert design_scope.read_design(tmp_path, team_id) == record and ledger.read_bytes() != before
    assert requirement_tool.set_requirement(open_id, statement="Mine", workspace=tmp_path)["changed"]

    before = ledger.read_bytes()
    scoped = tree_source.ScopedTrees(tree_source.open_workspace_tree(tmp_path))
    try:
        assert scoped.source(team_id) is None
        whole = tree_source.Scope("workspace", None, ())
        for _ in range(3):  # a page asks again and again
            groups = {g["store"]: g for g in scoped.document(whole)["groups"]}
        assert groups[open_id]["node_count"] == 1
        assert not groups[team_id]["exists"] and groups[team_id]["nodes"] == []
        assert ledger.read_bytes() == before
        # The viewer runs on when the workspace moves to the team's requirement, and shows the tree once it may.
        design_scope.write_current(tmp_path, team_id, None)
        third = design_scope.create_requirement(tmp_path, name="Third")["id"]
        commit(tmp_path, requirement=third)
        assert scoped.source(third) is not None and ledger.read_bytes() == before
        monkeypatch.delenv("DSH_SESSION_ID")
        Portfolio(workspace=tmp_path, instance="lead").event("assign", {
            "post": "lens-designer", "previous": None, "instance": "reader"})
        monkeypatch.setenv("DSH_SESSION_ID", "reader")
        assert scoped.source(team_id) is not None
        design_scope.write_current(tmp_path, open_id, None)
    finally:
        scoped.close()
        scoped.base.close()

    # The team's own designer has the opposite view, and a delivery on the workspace-wide tree closes no requirement.
    monkeypatch.setenv("DSH_SESSION_ID", "lead")
    assert opened(team_id) == team_id
    monkeypatch.delenv("DSH_SESSION_ID")
    wide = commit(tmp_path, requirement=None)
    Portfolio(workspace=tmp_path, requirement=None, instance="wide-lead").init(wide, arm="B1")
    monkeypatch.setenv("DSH_SESSION_ID", "reader")
    assert opened(open_id) == open_id
    assert requirement_tool.list_requirements(workspace=tmp_path)["history"] == {"nodes": 1}


@pytest.mark.parametrize("place", ["newest", "wide"])
def test_the_viewer_passes_over_a_closed_delivery_to_the_sessions_open_tree(tmp_path, monkeypatch, place):
    """Without a current.json, as under a host, the viewer would open the workspace-wide or the newest tree first."""
    from os_optics_kit import design_scope, viewer_tool
    from os_optics_kit.viewer import tree_source

    for name in ("Open", "Newer"):
        design_scope.create_requirement(tmp_path, name=name)
    names = [doc["id"] for doc in design_scope.list_designs(tmp_path)]  # oldest first
    team = names[1] if place == "newest" else None
    for name in [names[0], team]:
        node = commit(tmp_path, requirement=name)
    design_scope.current_path(tmp_path).unlink(missing_ok=True)
    lead = Portfolio(workspace=tmp_path, requirement=team, instance="lead")
    lead.init(node, arm="B1")
    before = lead.path.read_bytes()
    monkeypatch.setenv("DSH_SESSION_ID", "solo")
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", names[0])
    monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert tree_source.workspace_tree(tmp_path)[1] == names[0]
    assert viewer_tool._tree_workspace(str(tmp_path), None) == tmp_path.resolve()
    source = tree_source.open_workspace_tree(tmp_path)
    source.close()
    assert source.design == names[0] and lead.path.read_bytes() == before
    monkeypatch.setenv("DSH_SESSION_ID", "lead")
    monkeypatch.delenv("DSH_OSO_DESIGN_ID")
    assert tree_source.workspace_tree(tmp_path)[1] == team


def test_a_viewer_shows_the_plain_set_of_another_process_profile_and_the_bound_requirement(tmp_path, monkeypatch):
    from os_optics_kit import design_scope
    from os_optics_kit.viewer import tree_source

    mine, newer = (design_scope.create_requirement(tmp_path, name=n)["id"] for n in ("Mine", "Newer"))
    nodes = {name: commit(tmp_path, i, requirement=name) for i, name in enumerate((mine, newer, None))}
    design_scope.current_path(tmp_path).unlink(missing_ok=True)
    Portfolio(workspace=tmp_path, requirement=mine).init(nodes[mine])
    monkeypatch.setenv("DSH_SESSION_ID", "solo")
    monkeypatch.setenv("OS_OPTICS_FAREMA", '{"team_arch":"off"}')  # the set was made without one
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", mine)
    monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(tmp_path))
    base = tree_source.open_workspace_tree(tmp_path)
    scoped = tree_source.ScopedTrees(base)
    try:
        assert base.design == mine
        shown = {g["store"]: [n["node_id"] for n in g["nodes"]]
                 for g in scoped.document(tree_source.Scope("workspace", None, ()))["groups"]}
        assert shown == {name or tree_source.HISTORY: [node] for name, node in nodes.items()}
    finally:
        scoped.close()
        base.close()


def test_live_records_no_access_attempt_of_its_own(tmp_path, monkeypatch):
    from os_optics_kit import design_scope
    from os_optics_kit.live import record

    name = design_scope.create_requirement(tmp_path, name="Team")["id"]
    design_scope.write_current(tmp_path, name, None)
    node = commit(tmp_path)
    lead = Portfolio(workspace=tmp_path, instance="lead")
    lead.init(node, arm="Full")
    before = lead.path.read_bytes()
    monkeypatch.setenv("DSH_SESSION_ID", "reviewer")
    assert record._tree_solution(tmp_path, name) is not None
    assert lead.path.read_bytes() == before


def test_a_deleted_current_directory_stops_no_command(tmp_path, monkeypatch):
    from os_optics_kit.delivery.portfolio import guard_access

    monkeypatch.setenv("DSH_SESSION_ID", "one")
    node = commit(tmp_path)
    monkeypatch.setattr("pathlib.Path.cwd", lambda: (_ for _ in ()).throw(FileNotFoundError()))
    guard_access("cases")
    assert Portfolio(workspace=tmp_path).init(node)["revision"] == 0


def test_a_reviewer_cannot_open_another_workspaces_set(tmp_path, monkeypatch):
    from os_optics_kit import cli
    from tests.workflow_fixtures import invoke

    team, other = tmp_path / "team", tmp_path / "other"
    for folder in (team, other):
        folder.mkdir()
    team_node = commit(team)
    lead = Portfolio(workspace=team, instance="lead")
    lead.init(team_node, arm="Full", public={"brief": "lens", "constraints": "none"})
    lead.event("invite", {"review": "look", "kind": "optical", "instance": "reviewer"})
    other_node = commit(other)
    plain = Portfolio(workspace=other)
    issued = plain.init(other_node)
    before = plain.path.read_bytes()
    monkeypatch.chdir(team)
    monkeypatch.setenv("DSH_SESSION_ID", "reviewer")
    refuse("DELIVERY_DENIED", Portfolio, workspace=other)
    code, _, _ = invoke(cli.main, ["node", "portfolio", "event", "decision", "--data", '{"decision":"x"}',
                                   "--cause", issued["id"], "--workspace", str(other)])
    assert code == 4 and plain.path.read_bytes() == before
    monkeypatch.setenv("DSH_OSO_CONTEXT", "fresh")
    own = Portfolio(workspace=team)
    start(own, "reading")
    assert own.event("packet", {"review": "look", "stage": "initial", "fresh": True})["status"] == "COMPLETED"
    monkeypatch.setenv("DSH_SESSION_ID", "lead")  # a designer keeps access to a set that separates nobody
    assert Portfolio(workspace=other).list()["revision"] == 0


def test_a_plain_set_locks_no_session_out_of_the_kit_or_the_set(tmp_path, monkeypatch):
    from os_optics_kit import cli
    from tests.workflow_fixtures import invoke

    first, second = commit(tmp_path), commit(tmp_path, .01)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DSH_SESSION_ID", "one")
    Portfolio().init(first)
    monkeypatch.setenv("DSH_SESSION_ID", "two")

    def usable():
        for argv in (["skills", "index", "--check"], ["node", "status"], ["node", "show", first], ["node", "portfolio", "list"]):
            code, out, err = invoke(cli.main, argv)
            assert code == 0 and out, (argv, err)
        assert replay(Portfolio().ledger())["roles"] == {"designer": "one"}

    usable()
    added = Portfolio().add(second, expect=0)
    assert (added["role"], added["instance"]) == ("designer", "two")
    Portfolio().close(expect=1)
    usable()
    assert [e["action"] for e in Portfolio().ledger()["events"]] == ["init", "add", "close"]
    refuse("DELIVERY_CLOSED", Portfolio().remove, added["after"][0], expect=2)


@pytest.mark.parametrize("scheduler_pending", [None, True])
def test_live_host_can_settle_after_hitting_the_exact_boundary(tmp_path, monkeypatch, scheduler_pending):
    from os_optics_kit.study import study_budget

    root = commit(tmp_path)
    monkeypatch.setenv("DSH_SESSION_ID", "designer")
    owner = Portfolio(workspace=tmp_path)
    initial = owner.init(root, task="lens", capacity=2, budget_us=100, host="meter", meter="host")
    decision = owner.event("decision", {"decision": "read"}, causes=(initial["id"],))
    job = {"job": "worker", "input_sha256": "a" * 64}
    owner.event("job", {**job, "kind": "external"}, causes=(decision["id"],))
    receipt = {**job, "execution": "ex", "attempt": 1, "run_id": owner.list()["run_id"], "verified": True,
               "started_us": 5, "wall_us": 110, "user_us": 90, "system_us": 10, "status": "running"}
    clear = {"pending": False}
    monkeypatch.setenv("DSH_SESSION_ID", "meter")
    host = Portfolio(workspace=tmp_path)
    if scheduler_pending:
        boundary(host, pending=True)
    refuse("DELIVERY_INVALID", host.event, "settle", clear)
    stopped = host.event("receipt", receipt)
    assert stopped["stop"] == "hard_boundary"
    refuse("WORK_PENDING", host.event, "settle", clear)
    host.event("receipt", {**receipt, "status": "cancelled"})
    monkeypatch.setenv("DSH_SESSION_ID", "designer")
    assert study_budget(delivery=owner.ledger())["status"] == "INCOMPLETE"
    refuse("DELIVERY_DENIED", owner.event, "settle", clear)
    monkeypatch.setenv("DSH_SESSION_ID", "meter")
    refuse("WORK_PENDING", host.event, "settle", {"pending": None})
    host.event("settle", clear)
    refuse("DELIVERY_CLOSED", boundary, host, fatal=True)
    monkeypatch.setenv("DSH_SESSION_ID", "designer")
    refuse("DELIVERY_CLOSED", owner.remove, initial["after"][0], expect=0, spent_us=100)
    audit = study_budget(delivery=owner.ledger())
    assert audit["status"] == "DESCRIBED" and audit["remaining_us"] == 0
    out = replay(owner.ledger())
    assert out["scheduler"] == "settled" and out["stop"] == "hard_boundary" and out["stop_spent"] == 100
    assert out["revision"] == 0 and out["snapshots"]["100"]["keys"] == initial["after"]


def test_last_receipt_past_limit_keeps_the_full_charge_and_original_cut(tmp_path):
    commit(tmp_path)
    r = Run(tmp_path, budget=100)
    r.job("over")
    r.receipt("over", 141)
    out = r.lead.export(tmp_path / "closed")
    m = wc.read_json(tmp_path / "closed/membership.json")
    assert m["stop_spent"] == m["budget"] == 100 and m["spent_us"] == 141
    assert out["snapshots"]["100"]["keys"] == r.root["after"]
    assert replay(r.lead.ledger())["stop"] == "hard_boundary"


def test_events_link_observation_job_candidate_and_late_choice_before_hard_stop(tmp_path):
    commit(tmp_path)
    r = Run(tmp_path)
    r.job("prior")
    r.job("still-running")
    raw = r.receipt("prior", 90)
    observed = r.lead.event("observe", {}, causes=(raw["id"],))
    job = r.job("revised", cause=observed, revises="prior")
    refuse("INTERVAL_INVALID", r.receipt, "revised", 100, started_us=119)
    result = r.receipt("revised", 100, started_us=120)
    seen = r.lead.event("observe", {}, causes=(result["id"],))
    node = commit(tmp_path, 3)
    candidate = r.lead.event("candidate", {}, ref=node, causes=(seen["id"],))
    r.receipt("still-running", 250, "running")
    refuse("CAUSE_MISSING", r.lead.add, commit(tmp_path, 10), expect=0, spent_us=440, causes=(candidate["id"],))
    selected = r.lead.add(node, expect=0, spent_us=440, causes=(candidate["id"],))
    r.receipt("still-running", 810, "running")
    key = selected["after"][-1]
    refuse("DELIVERY_CLOSED", r.lead.remove, key, expect=1, spent_us=1000)
    r.receipt("still-running", 870, "cancelled")
    ledger = r.lead.ledger()
    out = replay(ledger)
    assert out["stop"] == "hard_boundary" and out["stop_spent"] == 1000 and out["spent_us"] == 1060
    assert out["snapshots"]["50"] == out["snapshots"]["100"]
    assert out["designs"][key] == {"first_reconstructible": candidate["seq"], "first_retained": selected["seq"],
                                    "restored": []}
    trace = out["timeline"]
    assert trace[candidate["seq"]]["node_id"] == node and job["args"]["revises"] == "prior"
    assert trace[selected["seq"]]["causes"] == [candidate["id"]]
    assert out["jobs"]["still-running"]["issued_seq"] < observed["seq"]
    # Even replacing the chain identifiers cannot turn an invalid attempt into a valid receipt.
    forged = deepcopy(ledger)
    forged["events"][result["seq"]]["args"]["attempt"] = 2
    refuse("DELIVERY_CORRUPT", replay, forged)


def test_suppression_while_running_mirrors_and_first_terminal(tmp_path):
    commit(tmp_path)
    r = Run(tmp_path)
    r.job("prior")
    request = {"kind": "request", "logical_id": "q", "transmission": "tx", "recipient": "user",
               "text": "Which field matters?"}
    r.host.event("signal", request)
    r.host.event("signal", {**request, "transmission": "mirror"})
    r.host.event("signal", {"kind": "blocked", "logical_id": "b", "transmission": "tx2",
                            "request_id": "q", "recipient": "host"})
    r.host.event("signal", {"kind": "reply", "logical_id": "r", "transmission": "tx3",
                            "request_id": "q", "recipient": "team", "sender": "host", "text": "User unavailable."})
    assert boundary(r.host, pending=True, waiting=True)["boundary"] == "running"
    assert r.lead.list()["stop"] is None
    out = replay(r.lead.ledger())
    assert out["human_replies"] == 0
    assert out["signals"]["request"] == 1 and out["signals"]["blocked"] == 1
    r.receipt("prior", 40)
    r.host.event("signal", {**request, "logical_id": "q2", "transmission": "tx4", "text": "Reply to continue."})
    assert boundary(r.host, hard=None, waiting=True)["boundary"] == "unknown"
    assert r.lead.list()["stop"] is None
    assert boundary(r.host, waiting=True)["boundary"] == "unknown"
    assert boundary(r.host, waiting=True, request_id="q2", returned=True)["boundary"] == "terminal_request"
    refuse("DELIVERY_CLOSED", boundary, r.host, fatal=True)
    assert replay(r.lead.ledger())["signals"]["request"] == 2


@pytest.mark.skipif(os.name != "posix", reason="POSIX child process accounting")
def test_measured_engine_children_outside_kit(tmp_path):
    from scripts.delivery_meter_probe import run

    out = tmp_path / "measured"
    report = run(out)
    records = wc.read_json(out / "closed/ledger.json")
    events = records["events"]
    history = replay(records)
    assert report["meter"] == "synthetic" and report["cpu_source"] == "RUSAGE_CHILDREN"
    assert report["efl_mm"] == pytest.approx(22.274863314354427, abs=1e-9)
    assert [event["args"]["status"] for event in events if event["action"] == "receipt"] == ["succeeded", "cancelled"]
    assert all(job["user_us"] + job["system_us"] > 0 for job in report["jobs"])
    assert history["spent_us"] == sum(job["user_us"] + job["system_us"] for job in report["jobs"])
    assert history["tasks"]["check"]["done"] and history["roles"]["lead"] == "second"
    assert report["signals"]["request"] == report["signals"]["final"] == 1 and report["human_replies"] == 0
    assert all(event["stop"] is None for event in events[:-1]) and history["stop"] == "closed"
    denied, = [event for event in events if not event["accepted"]]
    assert denied["role"] == "optical" and denied["reason"] == "DELIVERY_DENIED"
    assert denied["before"] == denied["after"] == history["keys"]


@pytest.mark.parametrize("flags,expected", [({"fatal": True, "hard": True, "pending": True}, "fatal_fault"),
                                             ({"hard": True, "pending": True}, "hard_boundary"),
                                             ({"authority_ended": True, "waiting": True}, "authority_ended"),
                                             ({"returned": True}, "other_return")])


def test_boundary_precedence(tmp_path, flags, expected):
    commit(tmp_path)
    r = Run(tmp_path)
    assert boundary(r.host, **flags)["boundary"] == expected
    assert r.lead.list()["stop"] == expected


def test_the_access_check_of_measured_work_does_not_grow_with_the_ledger(tmp_path, monkeypatch):
    """Optical work pays for its CPU time. Asking for access again must not charge it for the length of the history."""
    commit(tmp_path)
    r = Run(tmp_path, "B1")
    r.job("long")
    for spent in range(1, 40):
        r.receipt("long", spent, status="running")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DSH_SESSION_ID", "one")
    applied = []
    apply = ledger.State.apply
    monkeypatch.setattr(ledger.State, "apply", lambda self, *args: applied.append(args[0]) or apply(self, *args))
    portfolios._followed.clear()
    for _ in range(20):
        guard_delivery("measure")
    whole = len(applied)
    assert whole == len(r.lead.ledger()["events"])
    monkeypatch.delenv("DSH_SESSION_ID")
    r.receipt("long", 40, status="running")
    r.lead.event("assign", {"post": "lead", "previous": "one", "instance": "successor"})
    monkeypatch.setenv("DSH_SESSION_ID", "successor")
    applied.clear()
    for _ in range(20):
        guard_delivery("measure")
    assert applied == ["receipt", "assign"]
    monkeypatch.setenv("DSH_SESSION_ID", "one")  # the replaced instance is refused at once, and the refusal recorded
    refuse("DELIVERY_DENIED", guard_delivery, "measure")
    document = wc.read_json(r.lead.path)
    assert document["events"][-1]["reason"] == "DELIVERY_DENIED"
    document["events"][3]["args"]["job"] = "other"
    r.lead.path.write_text(wc.canonical_json(document))
    refuse("DELIVERY_CORRUPT", guard_delivery, "measure")


def test_an_edit_that_keeps_size_and_times_of_the_ledger_is_still_read(tmp_path, monkeypatch):
    commit(tmp_path)
    r = Run(tmp_path, "B1")
    r.job("long")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DSH_SESSION_ID", "one")
    path = r.lead.path
    before, stat = path.stat(), Path.stat
    # As on a file system with coarse times, or on one that lets a program set them back.
    monkeypatch.setattr(Path, "stat", lambda self, **how: before if self.name == path.name else stat(self, **how))
    guard_delivery("measure")
    data = path.read_bytes()
    path.write_bytes(data.replace(b"choose-long", b"choose-song"))
    assert len(path.read_bytes()) == before.st_size and path.read_bytes() != data
    refuse("DELIVERY_CORRUPT", guard_delivery, "measure")


def test_the_optical_history_holds_the_last_report_of_running_work(tmp_path):
    commit(tmp_path)
    r = Run(tmp_path)
    r.job("done")
    r.job("open")
    for spent in range(1, 6):
        r.receipt("done", spent, status="running")
        r.receipt("open", spent, status="running")
    r.receipt("done", 6)
    r.lead.event("invite", {"review": "optics", "kind": "optical", "instance": "o"})
    start(r.client("o"), "check")
    packet = r.client("o").event("packet", {"review": "optics", "stage": "initial", "fresh": True})["packet"]
    receipts = [(e["args"]["job"], e["args"]["status"], e["args"]["user_us"] + e["args"]["system_us"])
                for e in packet["technical_history"] if e["action"] == "receipt"]
    assert receipts == [("open", "running", 5), ("done", "succeeded", 6)]
    replay(r.lead.ledger())


def test_live_cases_of_a_team_delivery_are_closed_to_other_sessions(tmp_path, monkeypatch):
    """One channel holds the runs of every requirement of a workspace."""
    from os_optics_kit import design_scope, live_tool
    from os_optics_kit.live import channel as live_channel, hub, provider, registry

    open_id, team_id = (design_scope.create_requirement(tmp_path, name=n)["id"] for n in ("Open", "Team"))
    commit(tmp_path, requirement=open_id)
    node = commit(tmp_path, requirement=team_id)
    lead = Portfolio(workspace=tmp_path, requirement=team_id, instance="lead")
    lead.init(node, arm="Full")
    channel = live_channel.workspace_channel(tmp_path)
    elsewhere = tmp_path.parent / f"{tmp_path.name}-channel"  # a shared channel does not say whose workspace it serves
    project = tmp_path / "lens-0.json"
    data = project.read_bytes()
    commit(tmp_path, 1, requirement=open_id)
    moved = (tmp_path / "lens-1.json").read_bytes()

    def run(where, case, design, content=data, session="lead"):
        done = registry.register(where, case, project, content, design=design, session=session)
        registry.AttemptWriter(where, case, done.version_id).begin(
            {"design": design, "session": session, "project": project.as_posix()})

    for where in (channel, elsewhere):
        run(where, "mine", open_id, session="reader")
        run(where, "team", team_id)
        run(where, "team", team_id, moved)
        run(where, "mixed", open_id)
        run(where, "mixed", team_id)
    line = {"schema": provider.COMMAND_SCHEMA, "t": time.time(), "label": "study", "session": "lead"}
    commands = channel / provider.COMMANDS_FILE
    commands.write_text("".join(json.dumps({**line, "design": d}) + "\n" for d in (open_id, team_id)))

    def keys(where):
        return {row["case_key"] for row in registry.case_list(where)["cases"]}

    everything = {"mine", "team", "mixed"}
    assert keys(channel) == keys(elsewhere) == everything  # outside a host nothing is closed
    monkeypatch.setenv("DSH_SESSION_ID", "reader")
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", open_id)
    monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    before = lead.path.read_bytes()
    assert keys(channel) == keys(elsewhere) == {"mine"}
    home = mock.Mock()
    home.state.subscribe.return_value = queue.Queue()
    home.state.envelope.return_value = {}
    viewer = hub.LiveHub(channel, home, stream_poll_interval=60)
    monkeypatch.setattr(viewer, "_plan_locked", lambda: None)  # no scene is built: only what the hub tells
    sent = queue.Queue()
    viewer.subscribe(sent)
    try:
        viewer.poll_once()
        state = viewer.state()
        assert [case["case_key"] for case in state["cases"]] == ["mine"]
        assert [each["design"] for each in state["commands"]] == [open_id]
        assert all(key.startswith("mine/") for key in state["history"]["series"])
        assert viewer.version_project("mine", "v1") == ("ok", data)
        for case in ("team", "mixed"):
            assert viewer.version_project(case, "v1") == ("CASE_NOT_FOUND", None)
            assert viewer.attempt_session(case, 1)[0] == "CASE_NOT_FOUND"
            assert viewer.case_doc(case) is viewer.resolve(case) is viewer.resolve(f"{case}/1") is None
        assert {link["attempt_key"] for link in viewer.links()} == {"mine/1"}
        heard = [sent.get_nowait()[1] for _ in range(sent.qsize())]
        assert heard and {m.get("case_key", "mine") for m in heard} == {"mine"}
        assert lead.path.read_bytes() == before  # a viewer attempts nothing, so nothing is recorded

        # Naming a closed case is an attempt: it is refused, changes nothing and is recorded.
        for argv in (["show", "team"], ["current", "team", "v1"], ["style", "team", "bench"]):
            before = lead.path.read_bytes()
            assert live_tool.main(["case", *argv, "--channel", str(channel)]) == 4
            assert lead.path.read_bytes() != before
        for where in (channel, elsewhere):
            with pytest.raises(registry.LiveRunError) as refused:
                run(where, "team", open_id, session="reader")
            assert refused.value.code == "DELIVERY_DENIED"
            assert registry.read_current(where, "team")["version_id"] == "v2"
            assert registry.attempt_numbers(where, "team") == [1, 2]
        run(channel, "mine", open_id, moved, session="reader")

        # With a post the session sees them, and an open page hears of them.
        monkeypatch.delenv("DSH_SESSION_ID")
        lead.event("assign", {"post": "lens-designer", "previous": None, "instance": "reader"})
        monkeypatch.setenv("DSH_SESSION_ID", "reader")
        assert {case["case_key"] for case in viewer.state()["cases"]} == everything  # a page may ask before the poll
        viewer.poll_once()
        heard = [sent.get_nowait()[1] for _ in range(sent.qsize())]
        assert {(m["kind"], m["case_key"]) for m in heard} >= {("case", "team"), ("attempt", "team")}
        assert keys(channel) == everything
    finally:
        viewer.close()


def test_a_running_viewer_is_reused_only_for_the_same_view(tmp_path, monkeypatch):
    """``view --embed --ensure`` hands out the address of a running viewer, which applies its own session's rights."""
    from os_optics_kit import design_scope
    from os_optics_kit.live import channel as live_channel
    from os_optics_kit.viewer import endpoint
    from os_optics_kit.viewer.embed import EmbedConfig

    open_id, team_id = (design_scope.create_requirement(tmp_path, name=n)["id"] for n in ("Open", "Team"))
    commit(tmp_path, requirement=open_id)
    node = commit(tmp_path, requirement=team_id)
    channel = str(live_channel.workspace_channel(tmp_path))
    config = EmbedConfig(instance_id="a" * 32, workspace=str(tmp_path), parent_origins=(), secret=b"s" * 32)
    monkeypatch.setattr(endpoint, "probe", lambda descriptor, **_options: True)

    def session(name):
        if name is None:
            monkeypatch.delenv("DSH_SESSION_ID", raising=False)
        else:
            monkeypatch.setenv("DSH_SESSION_ID", name)

    def reused(owner, caller):
        session(owner)
        running = endpoint.build_descriptor(port=1, config=config, tree_root=None, channel=channel, started_at="")
        session(caller)
        return endpoint.reusable(running, workspace=str(tmp_path), parent_origins=(), channel=channel)

    pairs = [(a, b) for a in ("lead", "reader", None) for b in ("lead", "reader", None)]
    assert all(reused(*pair) for pair in pairs)
    session(None)
    Portfolio(workspace=tmp_path, requirement=team_id, instance="lead").init(node, arm="Full")
    assert {pair for pair in pairs if reused(*pair)} == {
        ("lead", "lead"), ("reader", "reader"), (None, None), (None, "lead")}
