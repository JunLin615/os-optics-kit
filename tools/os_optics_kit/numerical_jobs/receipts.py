"""Hand receipts to a host: as observation events, or as arguments of the delivery ledger's ``receipt`` operation."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

from .model import END, refuse, token


def event(receipt: dict, *, actor: str, role: str = "host", causes: Iterable[str] = ()) -> dict[str, Any]:
    """One observation event. The host names itself as the actor. ``source_id`` repeats when the receipt is resent."""
    return {"run_id": receipt["args"]["run_id"], "source_id": f"numeric-{receipt['seq']}", "at_us": receipt["at_us"],
            "actor": token(actor, "actor"), "role": token(role, "role"), "action": "receipt",
            "args": dict(receipt["args"]), "causes": list(causes)}


def ledger_receipts(receipts: Iterable[dict]) -> Iterator[dict[str, Any]]:
    """The arguments a delivery ledger accepts, in order. Submit each once and keep the last ``seq`` as the cursor.

    Raises ``UNVERIFIED_SPEND`` before the first one when a finished execution has no verified receipt: its boundary is
    not accepted by this run, or its measurement is incomplete. The host settles it and reads the same receipts again."""
    rows = [receipt["args"] for receipt in receipts]
    verified = {row["execution"] for row in rows if row["verified"] and row["status"] in END}
    open_ = sorted({row["execution"] for row in rows if row["status"] in END} - verified)
    if open_:
        raise refuse("UNVERIFIED_SPEND", "the host has to settle these executions first", executions=open_)
    return (dict(row) for row in rows if row["verified"])
