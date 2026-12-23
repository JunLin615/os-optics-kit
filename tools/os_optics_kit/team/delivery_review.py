"""Frozen inline review packets. A host delivers only the returned value into a fresh read-only view."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .. import workflow_common as wc

if TYPE_CHECKING:
    from ..delivery.ledger import State

ACTIONS = {"invite", "packet", "judgment"}


def _freeze(state: State, data: dict) -> None:
    from ..delivery.validation import fields, public_text, require, token

    fields(data, "review kind instance", "rules rank explanations")
    key, instance, kind = token(data["review"]), token(data["instance"]), token(data["kind"])
    require(kind in ("mission", "optical") and state.rights[kind], "DELIVERY_DENIED", "review capability absent")
    require(key not in state.reviews and instance not in state.instances,
            "INSTANCE_USED", "a review needs its own fresh instance and review ID")
    evidence = {e["id"]: e["args"]["measurements"] for e in state.events
                if e["accepted"] and e["action"] == "receipt" and e["args"].get("measurements")}
    # Stable aliases from the numeric content alone. Exclude job order, names, paths, timestamps and hashes.
    aliases = {eid: f"case-{i}" for i, eid in enumerate(sorted(evidence, key=lambda k: wc.canonical_digest(evidence[k])))}
    public = state.config.get("public")
    require(public is not None, "REVIEW_INVALID", "freeze the original brief and public constraints at issue")
    assert public is not None
    initial = {**public, "raw": [{"case": alias, "readings": evidence[eid]} for eid, alias in aliases.items()]}
    packets = {"initial": initial}
    if kind == "mission":
        fields(data, "review kind instance rules rank explanations")
        rank = data["rank"]
        require(isinstance(rank, list) and len(rank) == len(aliases) and set(rank) == set(aliases),
                "REVIEW_INVALID", "rank exactly the frozen result IDs")
        packets["disclosure"] = {"initial_sha256": wc.canonical_digest(initial), "rules": public_text(data["rules"]),
                                 "rank": [aliases[r] for r in rank], "explanations": public_text(data["explanations"]),
                                 "spent_us": state.spent}
    else:
        fields(data, "review kind instance")
        events = [e for e in state.events if e["accepted"] and e["action"] in
                  ("decision", "job", "receipt", "observe", "candidate", "retry", "cancel", "add", "replace",
                   "restore")]
        # A meter reports running work about once a second. Each report contains the one before, so the last says all.
        last = {e["args"]["execution"]: e["id"] for e in events if e["action"] == "receipt"}
        initial["technical_history"] = [
            {"seq": e["seq"], "action": e["action"], "args": e["args"], "causes": e["causes"], "id": e["id"]}
            for e in events if e["action"] != "receipt" or e["args"]["status"] != "running"
            or last[e["args"]["execution"]] == e["id"]]
    state.instances.add(instance)
    visible = list(evidence) if kind == "mission" else [e["id"] for e in initial["technical_history"]]
    state.reviews[key] = {"kind": kind, "instance": instance, "cut_seq": len(state.events) - 1,
                          "available_us": state.available_us(visible),
                          "packets": packets, "delivered": {}, "judgments": {}}


def review(state: State, action: str, actor: str, data: dict) -> dict | None:
    from ..delivery.validation import fields, public_text, require, token

    if action == "invite":
        _freeze(state, data)
        return None
    item = state.reviews.get(token(data.get("review")))
    require(item and actor == item["instance"], "DELIVERY_DENIED", "not this review's instance")
    assert item is not None
    require(any(c["instance"] == actor and "ended" not in c for c in state.calls.values()),
            "CALL_REQUIRED", "review delivery and judgment require a shared call slot")
    stage = token(data.get("stage"))
    require(stage in item["packets"] and (stage == "initial" or "initial" in item["judgments"]),
            "DISCLOSURE_DENIED", "seal the initial mission judgment first")
    require(stage not in item["judgments"], "JUDGMENT_SEALED", "this review stage is sealed")
    if action == "packet":
        fields(data, "review stage fresh")
        require(data["fresh"] is True and stage not in item["delivered"], "DISCLOSURE_DENIED",
                "one fresh delivery per stage, without inherited material")
        packet = item["packets"][stage]
        item["delivered"][stage] = wc.canonical_digest(packet)
        return packet
    fields(data, "review stage delivery_sha256 verdict finding")
    require(stage in item["delivered"] and data["delivery_sha256"] == item["delivered"][stage],
            "DISCLOSURE_DENIED", "seal only the material actually delivered")
    require(data["verdict"] in ("accept", "reject", "unknown"), "REVIEW_INVALID", "invalid judgment")
    public_text(data["finding"])
    item["judgments"][stage] = {"seq": len(state.events), "sha256": wc.canonical_digest(data)}
    return None


def audit(state: State) -> dict:
    return {name: {"kind": item["kind"], "cut_seq": item["cut_seq"], "delivered": item["delivered"],
                   "judgments": item["judgments"], "late_result_ids": [
                       e["id"] for e in state.events[item["cut_seq"] + 1:]
                       if e["accepted"] and e["action"] == "receipt" and e["args"]["status"] == "succeeded"]}
            for name, item in state.reviews.items()}
