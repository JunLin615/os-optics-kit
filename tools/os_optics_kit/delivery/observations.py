"""Structured host observations. Classification of public text and study outcomes remain external."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .resources import ACTIVE
from .validation import fields, public_text, require, token

if TYPE_CHECKING:
    from .ledger import State

HOST = {"boundary", "signal", "receipt", "settle"}
SIGNALS = {"request", "blocked", "unblocked", "reply", "automatic-continuation", "queue", "final", "internal"}
FLAGS = ("fatal", "hard", "pending", "authority_ended", "waiting", "returned")


def pending(state: State) -> bool:
    return (any(job["status"] in ACTIVE for job in state.jobs.values()) or
            any("ended" not in call for call in state.calls.values()))


def _signal(state: State, data: dict) -> None:
    fields(data, "kind logical_id transmission recipient", "text request_id sender")
    key, transmission = token(data["logical_id"]), token(data["transmission"])
    kind, recipient = data["kind"], data["recipient"]
    require(kind in SIGNALS and recipient in ("user", "team", "host") and transmission not in state.transmissions,
            "DELIVERY_INVALID", "unknown signal or repeated transmission")
    if kind in ("request", "reply", "final", "automatic-continuation"):
        public_text(data.get("text"))
    else:
        require("text" not in data, "DELIVERY_INVALID", "do not log private messages")
    if kind == "reply":
        require(data.get("sender") in ("human", "host"), "DELIVERY_INVALID", "distinguish host and human replies")
    else:
        require("sender" not in data, "DELIVERY_INVALID", "sender is only for replies")
    if kind == "request":
        require(recipient == "user", "DELIVERY_INVALID", "internal questions are separate")
    if kind in ("blocked", "unblocked", "reply"):
        request = state.signals.get(token(data.get("request_id")))
        require(request and request["kind"] == "request", "CAUSE_MISSING", "name a recorded request")
    else:
        require("request_id" not in data, "DELIVERY_INVALID", "unexpected request reference")
    observation = {k: v for k, v in data.items() if k != "transmission"}
    require(state.signals.get(key, observation) == observation, "DELIVERY_INVALID", "conflicting logical action")
    state.signals[key] = observation
    state.transmissions.add(transmission)


def host_event(state: State, action: str, data: dict) -> str | None:
    if action == "signal":
        _signal(state, data)
        return None
    if action == "settle":
        # A terminal CPU receipt can establish the first stop before the scheduler drains.
        # Confirm the outstanding balance without replacing that stop or moving its cut.
        fields(data, "pending")
        require(state.stop and not state.reconciled, "DELIVERY_INVALID", "no unsettled stop")
        require(data["pending"] is False and not pending(state), "WORK_PENDING", "outstanding work remains")
        state.external_pending = False
        state.scheduler = "settled"
        return None
    fields(data, " ".join(FLAGS), "request_id")
    require(all(data[k] is None or type(data[k]) is bool for k in FLAGS), "DELIVERY_INVALID", "boolean or unknown flags")
    if "request_id" in data:
        token(data["request_id"])
    for flag in FLAGS:
        value = data[flag]
        if flag == "pending" and pending(state):
            value = True
        if value is None:
            return "unknown"
        if value:
            if flag == "pending":
                return "running"
            if flag == "waiting":
                request = data.get("request_id")
                if (not isinstance(request, str) or state.signals.get(request, {}).get("kind") != "request" or any(
                        o.get("request_id") == request and o.get("sender") == "human" for o in state.signals.values())):
                    return "unknown"
            state.stop = {"fatal": "fatal_fault", "hard": "hard_boundary", "authority_ended": "authority_ended",
                          "waiting": "terminal_request", "returned": "other_return"}[flag]
            return state.stop
    return "running"


def history(state: State) -> dict:
    """Keep first reconstructible and first retained distinct from later restoration or delayed selection."""
    designs: dict[str, dict] = {}
    timeline = []
    for event in state.events:
        args, seq = event["args"], event["seq"]
        item = {k: event[k] for k in ("seq", "id", "timestamp", "spent_us", "action", "accepted", "role", "instance",
                                      "task", "causes", "revision", "reason")}
        if event["accepted"]:
            if "candidate" in args:
                member = args["candidate"]
                designs.setdefault(member["key"], {"first_reconstructible": seq, "restored": []})
                item.update(key=member["key"], node_id=member["node_id"], branch=member.get("branch"))
            for key in set(event["after"]) - set(event["before"]):
                designs[key].setdefault("first_retained", seq)
                if event["action"] == "restore":
                    designs[key]["restored"].append(seq)
            if "key" in args:
                item["replaced" if event["action"] == "replace" else "key"] = args["key"]
            for name in ("job", "execution", "call", "attempt", "task_id", "decision", "revises", "step"):
                if name in args:
                    item[name] = args[name]
        timeline.append(item)
    return {"designs": designs, "timeline": timeline,
            "human_replies": sum(v.get("sender") == "human" for v in state.signals.values()),
            "signals": {k: sum(o["kind"] == k for o in state.signals.values()) for k in sorted(SIGNALS)}}
