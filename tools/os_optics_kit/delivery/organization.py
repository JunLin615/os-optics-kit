"""The operation boundary for an optional fixed or reorganizable delivery team."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .validation import fields, integer, require, token

if TYPE_CHECKING:
    from .ledger import State

ROSTER = {"assign", "delegate", "reassign", "finish-task", "call-start", "call-end"}
RESERVED = {"host", "designer", "mission", "optical"}


def _open(state: State, role: str | None, post: str) -> None:
    require(post in state.posts or role == state.owner and state.rights["reorganize"] and post not in RESERVED,
            "DELIVERY_DENIED", "only the lead of a reorganizable team can add a post")


def change(state: State, action: str, actor: str, data: dict, available_us: int) -> None:
    role = state.role(actor)
    if action == "assign":
        fields(data, "post previous instance")
        post, new = token(data["post"]), token(data["instance"])
        _open(state, role, post)
        require(data["previous"] == state.posts.get(post), "POST_CHANGED", "name the current instance being replaced")
        require(new not in state.instances, "INSTANCE_USED", "a successor must be a fresh instance")
        require(not any(c["instance"] == data["previous"] and "ended" not in c for c in state.calls.values()),
                "CALL_ACTIVE", "reconcile the current call before replacement")
        state.posts[post] = new
        state.instances.add(new)
    elif action in ("delegate", "reassign"):
        fields(data, "task_id post")
        name, post = token(data["task_id"]), token(data["post"])
        _open(state, role, post)
        if action == "delegate":
            require(name not in state.tasks, "TASK_EXISTS", "a persistent task already has this ID")
        else:
            require(state.rights["reorganize"] and name in state.tasks and not state.tasks[name]["done"],
                    "DELIVERY_DENIED", "only a reorganizable team can move a live task")
        state.posts.setdefault(post, None)  # a task may come before the first instance of a new post
        state.tasks[name] = {"post": post, "done": False}
    elif action == "finish-task":
        fields(data, "task_id")
        item = state.task(data["task_id"], role)
        item["done"] = True
    elif action == "call-start":
        fields(data, "call model started_us", "task_id inputs")
        key = token(data["call"])
        if "task_id" in data:
            state.task(data["task_id"], role)
        require(integer(data["started_us"]) >= available_us, "INTERVAL_INVALID",
                "call starts before its cited inputs")
        token(data["model"])
        if role in ("mission", "optical"):
            require(not data.get("inputs"), "DISCLOSURE_DENIED", "review inputs come only from frozen packets")
        active = [c for c in state.calls.values() if "ended" not in c or c["ended"] > data["started_us"]]
        require(key not in state.calls and len(active) < state.rights["max_calls"] and
                all(c["started_us"] <= data["started_us"] for c in state.calls.values()) and
                not any(c["instance"] == actor or c["role"] == role and role in state.posts for c in active),
                "CALL_LIMIT", "inference slots unavailable")
        state.calls[key] = {**data, "instance": actor, "role": role}
    elif action == "call-end":
        fields(data, "call ended_us provider_us")
        current = state.calls.get(token(data["call"]))
        require(current and (current["instance"] == actor or role == "host") and "ended" not in current,
                "DELIVERY_DENIED", "not this instance's live call")
        assert current is not None
        require(integer(data["ended_us"]) >= current["started_us"], "DELIVERY_INVALID", "inverted call interval")
        require(data["ended_us"] >= max(available_us, state.call_floor_us[data["call"]]),
                "INTERVAL_INVALID", "call ends before its observed inputs")
        if data["provider_us"] is not None:
            integer(data["provider_us"])
        current.update(ended=data["ended_us"], provider_us=data["provider_us"])
