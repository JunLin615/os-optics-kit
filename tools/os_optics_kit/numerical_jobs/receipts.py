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

    Raises ``UNVERIFIED_SPEND`` before the first one when a finished execution has no verified receipt. It names the
    executions the host has to settle: their boundary is not accepted by this run, or their measurement is incomplete.
    Results that only wait for them get their verified receipt with the last one. Then read the same receipts again."""
    receipts = list(receipts)
    awaited = {receipt["args"]["execution"]: receipt["evidence"]["awaiting"]
               for receipt in receipts if receipt["args"]["status"] in END}
    # A finished one that names itself is unattested. One without a final receipt is not finished yet.
    open_ = {name for names in awaited.values() for name in names if name in awaited.get(name, [name])}
    if open_:
        raise refuse("UNVERIFIED_SPEND", "the host has to settle these executions first", executions=sorted(open_))
    return (dict(receipt["args"]) for receipt in receipts if receipt["args"]["verified"])
