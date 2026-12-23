"""Requests, limits and their checks. Identifiers and digests follow the delivery contract."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import re
from typing import Any

from .. import workflow_common as wc

REQUEST_SCHEMA = "os-optics.numerical-job.v1"
RECEIPT_SCHEMA = "os-optics.numerical-receipt.v1"
MANIFEST_SCHEMA = "os-optics.run.v1"
#: Every boundary, weakest first. A host always accepts the last one.
MODES = ("local", "cgroup", "strict")
KINDS = ("optics", "external", "optimizer", "proxy", "tolerance", "cache")
#: Terminal states of an execution. ``transient`` allows the one retry.
END = ("succeeded", "failed", "cancelled", "transient")
STOP_REASONS = ("fatal_fault", "hard_boundary", "authority_ended", "closed")
#: Exit code by which a command reports a temporary condition (``EX_TEMPFAIL``).
TEMPORARY_EXIT = 75
SHARED_FIELDS = ("run_id", "job", "attempt", "kind", "input_sha256", "remaining_us", "deadline_us")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_SAFE_INTEGER = 2**53 - 1


def refuse(code: str, message: str, **details: Any) -> wc.WorkflowError:
    return wc.WorkflowError(code, message, **details)


def token(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise refuse("BAD_ARGUMENT", f"{name} must be a short ASCII identifier")
    return value


def digest(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise refuse("BAD_ARGUMENT", f"{name} must be 64 lowercase hexadecimal digits")
    return value


def integer(value: Any, name: str, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value <= _SAFE_INTEGER:
        raise refuse("BAD_ARGUMENT", f"{name} must be an integer of at least {minimum}")
    return value


def seconds(value: Any, name: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise refuse("BAD_ARGUMENT", f"{name} must be a positive number of seconds")
    return float(value)


@dataclass(frozen=True)
class Limits:
    """Independent limits of one run.

    ``budget_us`` is cumulative user plus system CPU time over every execution. ``wall_limit_us`` is elapsed time since
    the run began. ``cores`` bounds how many cores the running jobs reserve together: a rate, never a CPU budget."""

    budget_us: int
    wall_limit_us: int | None = None
    cores: int = 1

    def __post_init__(self):
        integer(self.budget_us, "budget_us", 1)
        integer(self.cores, "cores", 1)
        if self.wall_limit_us is not None:
            integer(self.wall_limit_us, "wall_limit_us", 1)

    @classmethod
    def from_manifest(cls, document: Any) -> tuple[str, Limits]:
        """The run ID and limits of an ``os-optics.run.v1`` manifest supplied by the host."""
        if not isinstance(document, dict) or document.get("schema") != MANIFEST_SCHEMA:
            raise refuse("MANIFEST_UNSUPPORTED", f"expected a {MANIFEST_SCHEMA} manifest")
        missing = [k for k in ("run_id", "budget_us", "wall_limit_us", "physical_cores") if k not in document]
        if missing:
            raise refuse("MANIFEST_UNSUPPORTED", "the manifest lacks required fields", missing=missing)
        return token(document["run_id"], "run_id"), cls(
            document["budget_us"], document["wall_limit_us"], document["physical_cores"])


@dataclass(frozen=True)
class JobRequest:
    """One authorized execution request. ``argv``, ``cwd`` and ``env`` stay local and never enter a receipt.

    ``result`` names the file the command writes in its own directory (``$OS_OPTICS_JOB_DIR``), or ``stdout``.
    ``remaining_us`` and ``deadline_us`` (run-relative) limit this job alone. ``temporary_exits`` lists exit codes that
    report a temporary condition. ``writable`` lists extra directories a strict job may write."""

    run_id: str
    job: str
    kind: str
    input_sha256: str
    argv: Sequence[str]
    attempt: int = 1
    remaining_us: int | None = None
    deadline_us: int | None = None
    cores: int = 1
    result: str = "stdout"
    cwd: str | Path | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    temporary_exits: Sequence[int] = (TEMPORARY_EXIT,)
    writable: Sequence[str | Path] = ()

    def __post_init__(self):
        token(self.run_id, "run_id")
        token(self.job, "job")
        digest(self.input_sha256, "input_sha256")
        integer(self.attempt, "attempt", 1)
        integer(self.cores, "cores", 1)
        for name in ("remaining_us", "deadline_us"):
            if getattr(self, name) is not None:
                integer(getattr(self, name), name)
        if self.kind not in KINDS:
            raise refuse("BAD_ARGUMENT", f"kind must be one of {', '.join(KINDS)}")
        if isinstance(self.argv, (str, bytes)) or not self.argv or not all(
                isinstance(word, str) and "\0" not in word for word in self.argv):
            raise refuse("BAD_ARGUMENT", "argv must be a non-empty list of strings")
        token(self.result, "result")
        if self.result == "stderr":
            raise refuse("BAD_ARGUMENT", "stderr holds diagnostics, not a result")
        for code in self.temporary_exits:
            if integer(code, "temporary_exits", 1) > 255:
                raise refuse("BAD_ARGUMENT", "an exit code is at most 255")
        if not all(isinstance(word, str) and "\0" not in word for item in self.env.items() for word in item) or any(
                not name or "=" in name for name in self.env):
            raise refuse("BAD_ARGUMENT", "env maps variable names to strings")
        object.__setattr__(self, "argv", tuple(self.argv))
        object.__setattr__(self, "env", dict(self.env))
        object.__setattr__(self, "temporary_exits", tuple(sorted(set(self.temporary_exits))))
        object.__setattr__(self, "writable", tuple(os.path.abspath(p) for p in self.writable))
        object.__setattr__(self, "cwd", None if self.cwd is None else str(Path(self.cwd).resolve()))

    @classmethod
    def from_document(cls, document: Any, argv: Sequence[str], **local: Any) -> JobRequest:
        """The shared fields of an ``os-optics.numerical-job.v1`` request with the local command."""
        if not isinstance(document, dict) or document.get("schema") != REQUEST_SCHEMA:
            raise refuse("REQUEST_UNSUPPORTED", f"expected a {REQUEST_SCHEMA} request")
        unknown = sorted(set(document) - {"schema", *SHARED_FIELDS})
        missing = sorted({"run_id", "job", "attempt", "kind", "input_sha256"} - set(document))
        if unknown or missing:
            raise refuse("REQUEST_UNSUPPORTED", "unexpected or missing request fields", unknown=unknown, missing=missing)
        return cls(argv=argv, **{k: v for k, v in document.items() if k != "schema"}, **local)

    def digest(self) -> str:
        """What a repeated submission or a retry must keep. Allowances may differ."""
        return wc.canonical_digest([self.run_id, self.job, self.kind, self.input_sha256, list(self.argv), self.cores,
                                    self.result, self.cwd, dict(self.env), list(self.temporary_exits),
                                    list(self.writable)])
