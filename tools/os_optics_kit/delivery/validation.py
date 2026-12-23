"""Strict, portable event vocabulary."""
from __future__ import annotations

import re
from typing import Any

from .. import workflow_common as wc

TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
DIGEST = re.compile(r"[a-f0-9]{64}")


def require(ok: Any, code: str, message: str, **details: Any) -> None:
    if not ok:
        raise wc.WorkflowError(code, message, **details)


def token(value: Any) -> str:
    require(isinstance(value, str) and TOKEN.fullmatch(value), "DELIVERY_INVALID", "expected a short opaque identifier")
    return value


def integer(value: Any, minimum: int = 0) -> int:
    require(type(value) is int and value >= minimum, "DELIVERY_INVALID", f"expected an integer >= {minimum}")
    return value


def digest(value: Any) -> str:
    require(isinstance(value, str) and DIGEST.fullmatch(value), "DELIVERY_INVALID", "expected a SHA-256 identifier")
    return value


def fields(record: dict, required: str = "", optional: str = "") -> None:
    keys = set(required.split())
    require(isinstance(record, dict) and keys <= record.keys() <= keys | set(optional.split()),
            "DELIVERY_INVALID", "unexpected or missing fields")


def public_text(text: Any) -> str:
    require(isinstance(text, str) and 0 < len(text.strip()) <= 16384 and "\x00" not in text,
            "DELIVERY_INVALID", "provide public material only")
    return text
