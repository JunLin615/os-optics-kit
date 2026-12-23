"""Hand receipts to a host: as observation events, or as arguments of the delivery ledger's ``receipt`` operation."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

from .model import token


def event(receipt: dict, *, actor: str, role: str = "host", causes: Iterable[str] = ()) -> dict[str, Any]:
    """One observation event. The host names itself as the actor. ``source_id`` repeats when the receipt is resent."""
    return {"run_id": receipt["args"]["run_id"], "source_id": f"numeric-{receipt['seq']}", "at_us": receipt["at_us"],
            "actor": token(actor, "actor"), "role": token(role, "role"), "action": "receipt",
            "args": dict(receipt["args"]), "causes": list(causes)}


def ledger_receipts(receipts: Iterable[dict]) -> Iterator[dict[str, Any]]:
    """The arguments a delivery ledger accepts, in order. Submit each once and keep the last ``seq`` as the cursor.

    Unverified receipts are left out: the ledger refuses them, and only the host can settle or accept them."""
    for receipt in receipts:
        if receipt["args"]["verified"]:
            yield dict(receipt["args"])
