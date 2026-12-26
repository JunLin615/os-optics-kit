"""The team journal: ``.os-optics/team/`` beside the design tree, append-only and engine-free.

Layout (inside the workspace's ``.os-optics/``)::

    team/journal.jsonl   one JSON event per line, gap-free ``seq`` from 1; the state is the fold of the events
    team/LOCK            the writer lock (never removed)
    team/files/          archived texts by SHA-256 (requirements, handoff notes, review judgements)
    team/briefs/         start prompts written by ``brief``
    team/reviews/RN/     one folder per review: its briefs and the judgements submitted to it
    team/skills/NAME/    task-scope private skills (no agent host reads them; ``team skill show`` does)

A process a host bound to a design (``design_scope``: ``DSH_OSO_DESIGN_ID``) uses that design's own team store,
``.os-optics/designs/<id>/team/`` (the same layout), in the binding's workspace; the workspace-wide
``.os-optics/team`` is then unscoped history it never reads or writes as its own.

A writer holds LOCK, reads the journal, checks its request against the folded state and appends one complete line.
A reader skips a final line without its newline (a writer was interrupted); the next writer cuts it. No event is
ever rewritten: a correction is a new event (``supersedes``), so every earlier record stays readable for tracing.

Each event carries ``actor``, who wrote it, when the agent host attests it in the environment of the command
(``ACTOR_ENV``: the session id is required, the rest optional). A host that sets none writes events without
``actor``; readers then report the writer as unattested. The values are the host's word, not a proof: a guard
against honest mistakes (a lead submitting its own "independent" review), not a security boundary.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Iterator

from .. import design_scope, farema
from .. import workflow_common as wc
from .._filelock import WriteDenied, open_lock, try_lock, unlock

STORE_DIR = ".os-optics"
TEAM_DIR = "team"
JOURNAL = "journal.jsonl"
SCHEMA = "os-optics-kit.team.event"
SCHEMA_VERSION = 1
LOCK_WAIT_S = 30.0
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
#: host attestation of the writing agent: actor field -> environment variable (any agent host may set them; OS Optics
#: Agent does for every shell call). ``session`` is required for an actor; the others are recorded when present.
ACTOR_ENV = {"session": "DSH_SESSION_ID", "root": "DSH_OSO_ROOT_SESSION_ID", "parent": "DSH_OSO_PARENT_SESSION_ID",
             "preset": "DSH_OSO_PRESET", "name": "DSH_OSO_AGENT_NAME", "context": "DSH_OSO_CONTEXT",
             "design": design_scope.DESIGN_ENV, "variant": design_scope.VARIANT_ENV}
_ACTOR_MAX = 200


def timestamp() -> str:
    """UTC now, or ``SOURCE_DATE_EPOCH`` when set (reproducible test journals)."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    seconds = float(epoch) if epoch and epoch.strip().isdigit() else time.time()
    return time.strftime(TIME_FORMAT, time.gmtime(seconds))


def actor(environ=None) -> dict | None:
    """The host-attested writer of an event (``ACTOR_ENV``), or None when the host attests no session."""
    env = os.environ if environ is None else environ
    out: dict = {}
    for field, variable in ACTOR_ENV.items():
        value = env.get(variable)
        if isinstance(value, str) and value.strip():
            out[field] = value.strip()[:_ACTOR_MAX]
    return out if "session" in out else None


def find_workspace(workspace: str | os.PathLike | None = None) -> Path:
    """``workspace`` as given, else the nearest of the current directory and its ancestors holding ``.os-optics/team``
    or a workspace's records (``design_scope.is_workspace``: ``.os-optics/current.json``, the workspace-wide tree
    ``.os-optics/VERSION`` or requirements ``.os-optics/designs/``; a workspace whose first commit started a
    requirement has only those), else the current directory. A process bound to a requirement uses the binding's
    workspace instead, never the ancestor walk (``design_scope.bound_workspace``)."""
    binding = design_scope.current()
    if binding is not None:
        return design_scope.bound_workspace(binding, workspace)
    if workspace is not None:
        return Path(workspace)
    here = Path.cwd()
    for folder in (here, *here.parents):
        if (folder / STORE_DIR / TEAM_DIR).is_dir() or design_scope.is_workspace(folder):
            return folder
    return here


class TeamStore:
    """The ``.os-optics/team`` folder of one workspace, or ``.os-optics/designs/<id>/team`` of the design the process
    is bound to (``design``; None: the workspace-wide store)."""

    def __init__(self, workspace: str | os.PathLike | None = None, *, review: str | None = None):
        binding = design_scope.current()
        self.workspace = find_workspace(workspace).resolve()
        self.design = binding.design if binding is not None else None
        self.root = (design_scope.design_dir(self.workspace, self.design) / TEAM_DIR if self.design
                     else self.workspace / STORE_DIR / TEAM_DIR)
        if review and design_scope.REVIEW_DIR_ENV in os.environ:
            # The original review broker is restricted to its one assigned review directory.
            design_scope.guard_review(self.root / "reviews" / review)
        else:
            design_scope.guard_delivery("team", workspace=self.workspace)
        self.trial = farema.resolve()
        farema.require(self.trial.policy.team_arch == "farema", "team_arch")
        self.journal = self.root / JOURNAL
        self.lock_path = self.root / "LOCK"

    # ------------------------------------------------------------------------------------------------- paths

    def rel(self, path: Path) -> str:
        """``path`` relative to the workspace, POSIX spelling (absolute when outside it)."""
        try:
            return Path(path).resolve().relative_to(self.workspace).as_posix()
        except ValueError:
            return Path(path).resolve().as_posix()

    def exists(self) -> bool:
        return self.journal.is_file()

    def unscoped_exists(self) -> bool:
        """Whether the workspace holds the workspace-wide (unscoped) journal: earlier kits' record, history for a
        bound design (a fact only; nothing of it is read)."""
        return (self.workspace / STORE_DIR / TEAM_DIR / JOURNAL).is_file()

    def require(self) -> None:
        wc.refuse_unreadable(self.journal)  # a closed workspace is READ_DENIED, not one without a team
        if not self.exists():
            where = f"design {self.design}" if self.design else self.workspace.as_posix()
            raise wc.WorkflowError(
                "TEAM_NOT_FOUND", f"no team journal in {where}: start one with "
                "'os-optics-kit team init --brief FILE' (the user's original request), or pass --workspace DIR",
                workspace=self.workspace.as_posix(),
                **({"design": self.design, "unscoped": {"exists": self.unscoped_exists()}} if self.design else {}))

    # ------------------------------------------------------------------------------------------------- lock

    @contextlib.contextmanager
    def locked(self, wait_s: float | None = None) -> Iterator[None]:
        lock_file = self.rel(self.lock_path)
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except PermissionError as exc:  # a read-only sandbox or folder
            raise wc.write_denied(exc.filename or self.root, exc) from None
        try:
            fd = open_lock(self.lock_path)
        except WriteDenied as exc:  # a read-only sandbox or folder: refused at once
            raise wc.write_denied(self.lock_path, exc) from None
        except PermissionError as exc:  # a Windows sharing violation that outlasted its retries
            raise wc.write_denied(self.lock_path, exc, sure=False) from None
        except OSError as exc:
            raise wc.WorkflowError("TEAM_LOCK_UNAVAILABLE", f"{lock_file} cannot be opened ({exc.strerror or exc})",
                                   path=lock_file) from None
        try:
            budget = LOCK_WAIT_S if wait_s is None else float(wait_s)
            deadline = time.monotonic() + budget
            while True:
                try:
                    try_lock(fd)
                    break
                except (BlockingIOError, PermissionError):
                    if time.monotonic() >= deadline:
                        raise wc.WorkflowError("TEAM_LOCK_BUSY", f"another process held {lock_file} for more than "
                                               f"{budget:g} s; try again", wait_s=budget) from None
                    time.sleep(0.01)
                except OSError as exc:
                    raise wc.WorkflowError(
                        "TEAM_LOCK_UNAVAILABLE", f"{lock_file} cannot be locked ({exc.strerror or exc}): use a "
                        "workspace on a local disk", path=lock_file) from None
            try:
                yield
            finally:
                with contextlib.suppress(OSError):
                    unlock(fd)
        finally:
            os.close(fd)

    # ------------------------------------------------------------------------------------------------- journal

    def events(self) -> list[dict]:
        """Every complete event, in ``seq`` order; a final line without its newline is skipped."""
        try:
            data = self.journal.read_bytes()
        except FileNotFoundError:
            return []
        out = []
        for number, line in enumerate(data.split(b"\n")[:-1], start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                event = None
            if not isinstance(event, dict) or not isinstance(event.get("seq"), int):
                raise wc.WorkflowError("TEAM_JOURNAL_CORRUPT", f"{self.rel(self.journal)} line {number} is not a "
                                       "journal event", path=self.rel(self.journal), line=number)
            out.append(event)
        # Bind the entire journal, including incomplete reviews, to one assignment. Old unlabelled
        # journals keep their old semantics. No appending a different experiment to an existing design.
        if out and out[0].get("farema") != self.trial.metadata().get("farema"):
            raise wc.WorkflowError("FAREMA_PROFILE_MISMATCH",
                                   "this team record belongs to a different FAREMA configuration. Restore its "
                                   "configuration or use a fresh design or workspace for this trial")
        return out

    def append(self, event: dict) -> dict:
        """Append ``event`` (caller holds the lock and passed its checks); returns it with ``seq``, ``t`` and the
        host-attested ``actor`` when there is one."""
        previous = self.events()
        record = {"schema": SCHEMA, "schema_version": SCHEMA_VERSION, "seq": len(previous) + 1, "t": timestamp(),
                  **event}
        if not previous:
            record.update(self.trial.metadata())
        writer = actor()
        if writer is not None and "actor" not in record:
            record["actor"] = writer
        line = json.dumps(wc.json_safe(record), ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"
        self.root.mkdir(parents=True, exist_ok=True)
        if self.journal.is_file():
            data = self.journal.read_bytes()
            if data and not data.endswith(b"\n"):
                # an interrupted writer left half a line (never part of the record): cut it before appending
                with open(self.journal, "r+b") as handle:
                    handle.truncate(data.rfind(b"\n") + 1)
                    handle.flush()
                    os.fsync(handle.fileno())
        with open(self.journal, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
        return record

    # ------------------------------------------------------------------------------------------------- files

    def archive(self, text: str) -> dict:
        """Store ``text`` (UTF-8, LF) under ``files/<sha256>.md``; returns ``{sha256, path, chars}``."""
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        path = self.root / "files" / f"{digest}.md"
        if not path.is_file():
            wc.write_text_atomic(path, text, durable=True)
        return {"sha256": digest, "path": self.rel(path), "chars": len(text)}

    def read_archived(self, ref: dict) -> str:
        path = self.workspace / ref["path"]
        try:
            text = path.read_bytes().decode("utf-8")
        except FileNotFoundError:
            raise wc.WorkflowError("TEAM_FILE_MISSING", f"{ref['path']} is recorded but missing",
                                   path=ref["path"]) from None
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != ref["sha256"]:
            raise wc.WorkflowError("TEAM_FILE_CORRUPT", f"{ref['path']} does not match its recorded SHA-256",
                                   path=ref["path"])
        return text
