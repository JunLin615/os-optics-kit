"""Host-attested work, once-per-execution charging and passive interval reconstruction."""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

from .validation import digest, fields, integer, require, token

if TYPE_CHECKING:
    from .ledger import State

WORK = {"decision", "observe", "job", "cancel", "retry", "receipt", "candidate"}
ACTIVE = {"pending", "running", "cancelling"}
END = {"succeeded", "failed", "cancelled", "transient"}
KINDS = {"optics", "external", "optimizer", "proxy", "tolerance", "cache"}
OPERATIONS = {"nominal", "search", "edit", "dfx", "tolerance-sampling", "tolerance-evaluation", "report"}
UNITS = {"mtf": "1", "illumination": "1", "distortion": "1", "ttl": "mm", "rear": "mm", "efl": "mm",
         "f_number": "1", "yield": "1", "throughput": "1"}


def _metrics(rows: list) -> None:
    """Only typed raw readings can cross into a blind packet. No free text or filenames."""
    require(isinstance(rows, list), "DELIVERY_INVALID", "provide a list of readings")
    for row in rows:
        fields(row, "quantity unit value", "field axis wavelength_nm")
        require(row["quantity"] in UNITS and row["unit"] == UNITS[row["quantity"]] and
                row.get("axis") in (None, "radial", "perpendicular", "x", "y"),
                "DELIVERY_INVALID", "unknown quantity, unit or axis")
        if "field" in row:
            integer(row["field"])
        if "wavelength_nm" in row:
            require(type(row["wavelength_nm"]) in (int, float) and math.isfinite(row["wavelength_nm"])
                    and row["wavelength_nm"] > 0, "DELIVERY_INVALID", "invalid wavelength")
        x = row["value"]
        require(x is None or type(x) in (int, float) and math.isfinite(x), "DELIVERY_INVALID", "raw numbers only")


def _source(state: State, data: dict) -> None:
    fields(data, "action origin operation", "design_sha256 parent_job")
    token(data["action"])
    require(data["origin"] in ("team", "host", "automatic")
            and token(data["operation"]) in OPERATIONS | {"mixed", "other"},
            "DELIVERY_INVALID", "unknown job source or operation")
    if "parent_job" in data:
        require(token(data["parent_job"]) in state.jobs, "JOB_MISSING", "unknown parent job")
    if "design_sha256" in data:
        digest(data["design_sha256"])


def _evidence(data: dict) -> None:
    fields(data, "evaluated passed unknown", "conditions_sha256 sample_set_sha256")
    require(integer(data["passed"]) + integer(data["unknown"]) <= integer(data["evaluated"]),
            "DELIVERY_INVALID", "inconsistent outcome counts")
    for key in ("conditions_sha256", "sample_set_sha256"):
        if key in data:
            digest(data[key])


def _receipt(state: State, data: dict, job: dict) -> None:
    fields(data, "run_id job attempt execution input_sha256 status verified started_us wall_us user_us system_us",
           "result_sha256 measurements step reconciled evidence exclusive_us")
    status = data["status"]
    require(data["verified"] is True and data["run_id"] == state.config["run_id"]
            and data["input_sha256"] == job["input_sha256"], "UNMETERED", "need a matching verified host receipt")
    require(integer(data["attempt"], 1) == job["attempt"] and job["status"] in ACTIVE and
            status in END | {"running"}, "ATTEMPT_INVALID", "unknown or already reconciled attempt")
    require("reconciled" not in data or data["reconciled"] is (status in END), "ATTEMPT_INVALID",
            "reconcile a terminal execution before submitting its final receipt")
    require(status != "running" or "result_sha256" not in data, "ATTEMPT_INVALID",
            "a live counter cannot publish a result")
    if status == "transient":
        require(data.get("reconciled") is True and "result_sha256" not in data and "measurements" not in data,
                "ATTEMPT_INVALID", "reconcile partial actions and confirm no result before retry")
    if "result_sha256" in data or status == "succeeded":
        digest(data.get("result_sha256"))
    if "measurements" in data:
        require(status == "succeeded", "DELIVERY_INVALID", "raw evidence needs a completed result")
        _metrics(data["measurements"])
    if "evidence" in data:
        require(status == "succeeded", "DELIVERY_INVALID", "outcome counts need a completed result")
        _evidence(data["evidence"])
    if "exclusive_us" in data:
        parts = data["exclusive_us"]
        require(status in END and isinstance(parts, dict) and parts.keys() <= OPERATIONS
                and sum(integer(x) for x in parts.values()) <= integer(data["user_us"]) + integer(data["system_us"]),
                "DELIVERY_INVALID", "exclusive operation charges must fit one final execution")
    if "step" in data:
        integer(data["step"])
    key = token(data["execution"])
    previous = state.executions.get(key)
    require((previous is None and job.get("execution") is None) or
            previous is not None and key == job.get("execution") and previous["job"] == data["job"] and
            previous["attempt"] == data["attempt"] and previous["started_us"] == data["started_us"]
            and previous["status"] == "running", "EXECUTION_REUSED", "one execution per attempt")
    dispatch = state.events[job["attempt_seq"]]
    require(integer(data["started_us"]) >= state.observed_us[dispatch["id"]], "INTERVAL_INVALID",
            "execution predates its observed inputs or prior attempt")
    delta = {}
    for k in ("user_us", "system_us", "wall_us"):
        delta[k] = integer(data[k]) - (previous or {}).get(k, 0)
        require(delta[k] >= 0, "SPEND_INVALID", "receipt counter decreased")
    state.spent += delta["user_us"] + delta["system_us"]
    state.executions[key] = data
    job["execution"] = key
    if job["status"] != "cancelling" or status != "running":
        job["status"] = status
    job["last_seq"] = len(state.events)
    if state.spent >= state.config["budget_us"] and not state.stop:
        state.stop = "hard_boundary"


def work(state: State, action: str, actor: str, data: dict, causes: list[str]) -> None:
    role = state.role(actor)
    refs = [state.indexed[c] for c in causes]
    if action == "receipt":
        job = state.jobs.get(token(data.get("job")))
        require(job, "JOB_MISSING", "unknown job")
        assert job is not None
        _receipt(state, data, job)
        return
    if "task_id" in data:
        state.task(data["task_id"], role)
    if action == "observe":
        fields(data, "", "task_id call")
        require(refs and all(e["action"] == "receipt" and e["args"]["status"] == "succeeded" for e in refs),
                "CAUSE_MISSING", "observe earlier completed receipts")
    elif action == "decision":
        fields(data, "decision", "task_id call")
        name = token(data["decision"])
        require(name not in state.decisions and refs and all(e["action"] in (
            "init", "observe", "delegate", "reassign", "judgment", "candidate", "decision") for e in refs),
            "CAUSE_MISSING", "name a new decision and its observed inputs")
        state.decisions.add(name)
    elif action == "job":
        fields(data, "job kind input_sha256", "task_id revises call attribution")
        if "assignment" in state.config and role != state.owner:
            require("task_id" in data, "DELIVERY_DENIED", "a post needs a live delegated task")
        if "attribution" in data:
            _source(state, data["attribution"])
        key = token(data["job"])
        digest(data["input_sha256"])
        require(state.config.get("host") and data["kind"] in KINDS, "UNMETERED", "bind a host before dispatch")
        require(key not in state.jobs and len(refs) == 1 and refs[0]["action"] == "decision",
                "CAUSE_MISSING", "link a new job to its decision")
        if "revises" in data:
            require(token(data["revises"]) in state.jobs, "JOB_MISSING", "unknown earlier job")
        state.jobs[key] = {**data, "attempt": 1, "role": role, "instance": actor, "status": "pending",
                           "issued_seq": len(state.events), "attempt_seq": len(state.events), "decision": causes[0]}
    elif action in ("retry", "cancel"):
        fields(data, "job")
        job = state.jobs.get(token(data["job"]))
        require(job and role in (state.owner, job["role"]), "DELIVERY_DENIED", "not the owning post")
        assert job is not None
        if action == "retry":
            if "assignment" in state.config and role != state.owner:
                state.task(job["task_id"], role)
            require(job["attempt"] == 1 and job["status"] == "transient" and
                    causes == [state.events[job["last_seq"]]["id"]],
                    "RETRY_DENIED", "one retry for a reconciled transient no-result fault")
            job.update(attempt=2, status="pending", instance=actor, execution=None, attempt_seq=len(state.events))
        else:
            require(job["status"] in ("pending", "running"), "ATTEMPT_INVALID", "no live job")
            job["status"] = "cancelling"
    elif action == "candidate":
        fields(data, "candidate", "task_id call")
        require(refs and all(e["action"] in ("decision", "observe") for e in refs),
                "CAUSE_MISSING", "link a reconstructible candidate to observations or decisions")
        member = data["candidate"]
        digest(member["key"])
        digest(member["node_id"])
        digest(member["project_hash"])


def intervals(state: State) -> list[dict]:
    """Exact and bracketed CPU cuts. An absent step is never imputed. Equal readings use event order."""
    budget = state.config["budget_us"]
    if budget is None:
        return []
    trace = [e for e in state.events if e["accepted"] and e["action"] in ("init", "receipt")]
    results = []
    for pct in range(1, 101):
        target = budget * pct
        before = next(e for e in reversed(trace) if e["spent_us"] * 100 <= target)
        after = next((e for e in trace if e["spent_us"] * 100 > target), None)
        exact = before["spent_us"] * 100 == target
        end = before if exact else after
        results.append({"percent": pct, "state": "exact" if exact else "bracketed" if after else "missing",
                        "from_seq": before["seq"], "to_seq": end and end["seq"],
                        "from_spent_us": before["spent_us"], "to_spent_us": end and end["spent_us"],
                        "execution": before["args"].get("execution") if exact else None,
                        "step": before["args"].get("step") if exact else None})
    return results


def attribution(state: State) -> list[dict]:
    """One row per execution from its last accepted counter. Never add a child split to the total."""
    rows = []
    attempts = {}
    last = {e["args"]["execution"]: e["seq"] for e in state.events if e["accepted"] and e["action"] == "receipt"}
    for event in state.events:
        if not event["accepted"] or event["action"] not in ("job", "retry", "receipt"):
            continue
        data = event["args"]
        name = data["job"]
        if event["action"] != "receipt":
            attempts[name] = event
            continue
        if last[data["execution"]] != event["seq"]:
            continue
        job, dispatch = state.jobs[name], attempts[name]
        source = job.get("attribution", {})
        total = data["user_us"] + data["system_us"]
        # An operation label alone cannot partition a mixed job or a running counter.
        split = data.get("exclusive_us", {})
        if "exclusive_us" not in data and source.get("operation") in OPERATIONS and data["status"] in END:
            split = {source["operation"]: total}
        rows.append({"run_id": data["run_id"], "task": event["task"], "task_id": job.get("task_id"),
                     "role": dispatch["role"], "instance": dispatch["instance"], "dispatch_id": dispatch["id"],
                     "decision_id": job["decision"], "receipt_id": event["id"], "kind": job["kind"],
                     **{k: source.get(k) for k in ("action", "origin", "operation", "design_sha256", "parent_job")},
                     **{k: data.get(k) for k in ("job", "attempt", "execution", "status", "input_sha256",
                                                "result_sha256", "started_us", "user_us", "system_us", "evidence")},
                     "ended_us": data["started_us"] + data["wall_us"] if data["status"] in END else None,
                     "inclusive_us": total, "exclusive_us": split, "unattributed_us": total - sum(split.values())})
    return rows


def telemetry(state: State) -> dict:
    rows = intervals(state)
    counts = {value: sum(r["state"] == value for r in rows) for value in ("exact", "bracketed", "missing")}
    annotated = ("assignment" in state.config or any("attribution" in j for j in state.jobs.values())
                 or any("exclusive_us" in e or "evidence" in e for e in state.executions.values()))
    return {**({"attribution": attribution(state)} if annotated else {}),
            "cpu_intervals": rows, "interval_counts": {**counts, "with_step": sum(r["step"] is not None for r in rows)}}
