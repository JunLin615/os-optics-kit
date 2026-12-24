"""The design a host bound the current process to: which design's records a command reads and writes.

A host (the OS Optics workbench) registers every design and binds each conversation to one. It passes the binding to
the commands it runs in the environment (``DSH_*`` names, the only ones a DSH shell contributor may set):

    DSH_OSO_DESIGN_ID         the design's stable id (``DESIGN_ID``); unset: no binding, the workspace-wide stores
    DSH_OSO_DESIGN_WORKSPACE  the absolute workspace folder that holds the design (``<workspace>/.os-optics/designs/<id>``)
    DSH_OSO_DESIGN_VARIANT    the working copy (a branch of the design's tree) this agent writes; unset: the design's
    DSH_OSO_DESIGN_BASE       the node the variant started from (a node id), informative
    DSH_OSO_DESIGN_SOURCE     ``<design_id>[@<node_id>]`` a derived design was made from (provenance only, never a target)
    DSH_OSO_DESIGN_DIR        the absolute working folder of the working copy (``<workspace>/designs/<folder>/main`` or
                              ``.../variants/<variant>``): where its project files, runs, pending records and deliverable
                              go by default (``data_root``); unset: the workspace itself, as before bindings

Layout of a bound design (the same layout as the workspace-wide stores, one level down; the live channel stays the
workspace's own ``.os-optics/live``, its records name the design):

    <workspace>/.os-optics/designs/<id>/design.json   the registration (``DESIGN_SCHEMA``): the host's, read-only for
                                                      a bound process; the Kit's own outside a host (below)
    <workspace>/.os-optics/designs/<id>/VERSION ...    the design's tree (tree/store.py layout)
    <workspace>/.os-optics/designs/<id>/team/          the design's team store (team/store.py layout)

The workspace-wide ``.os-optics/VERSION`` tree and ``.os-optics/team`` of earlier kits are unscoped history: a bound
command never writes them and never reads them as its own design's.

The values are the host's word, like the team's actor: they keep honest agents apart, they are not a security boundary.

What is registered is a *requirement* (what is to be designed; "design" is its name in storage: ``designs/``,
``design.json``, ``d-...`` ids, ``DSH_OSO_DESIGN_*``). Its registration (schema ``os-optics.design``, ``v`` 1) holds
``name`` (short, at most ``NAME_MAX`` characters), ``requirement`` (the full statement, at most ``STATEMENT_MAX``),
``revisions`` (``[{"at", "requirement", "by"}]``: the earlier statements, oldest first, ``at`` the time each was
replaced and ``by`` who replaced it; the newest ``REVISIONS_MAX`` kept) and ``original`` (``{"requirement", "by"}``:
the first statement and who wrote it, never dropped). ``by`` is one of ``AUTHORS`` and absent where nobody recorded
it. Writers keep ``title`` equal to the name and ``spec`` to the start of the statement, and a reader of a
registration written before these fields takes ``title`` and ``spec`` in their place (``requirement_view``). What a
host writes: ``docs/design-tree/README.md``.

Outside a host (no binding in the environment) the workspace names its own current requirement and solution in
``<workspace>/.os-optics/current.json`` (``{"schema": "os-optics-kit.current", "v": 1, "requirement": "d-...",
"solution": NAME | null, "updated_at"}``, replaced atomically under ``current.lock``), and the Kit registers
requirements itself (``create_requirement``: id ``d-`` and 12 hex characters, ``created_by`` ``{"root": <the attested
session, else "kit">}``, ``source`` null, no ``workdir``). Inside a host both belong to the host: the functions that
write refuse with ``REQUIREMENT_HOST_OWNED``.

Standard library and the Kit's own file helpers only.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Iterator, Mapping
import uuid

from ._filelock import WriteDenied, open_lock, sharing_retry, try_lock, unlock
from .workflow_common import WRITE_DENIED_ERRNOS, WorkflowError, write_denied, write_text_atomic

REVIEW_DIR_ENV = "OS_OPTICS_REVIEW_DIR"


def guard_review(directory: Path | None = None) -> None:
    """A host may bind a review broker to one review. The host also controls the files and commands it exposes."""
    allowed = os.environ.get(REVIEW_DIR_ENV)
    if allowed is not None and (directory is None or not Path(allowed).is_absolute()
                                or directory.resolve() != Path(allowed).resolve()):
        raise WorkflowError("REVIEW_ACCESS_DENIED", "the host restricted this command to one review")


def guard_delivery(operation: str, **where: Any) -> None:
    """Check the host-bound delivery at a public operation, before reading paths or dispatching work."""
    guard_review()
    if os.environ.get("DSH_SESSION_ID"):
        from .delivery.portfolio import guard_access

        guard_access(operation, **where)


DESIGN_ENV = "DSH_OSO_DESIGN_ID"
WORKSPACE_ENV = "DSH_OSO_DESIGN_WORKSPACE"
VARIANT_ENV = "DSH_OSO_DESIGN_VARIANT"
BASE_ENV = "DSH_OSO_DESIGN_BASE"
SOURCE_ENV = "DSH_OSO_DESIGN_SOURCE"
DIR_ENV = "DSH_OSO_DESIGN_DIR"
#: Every variable of a binding (a host clears them all for an unbound call).
BINDING_ENVS = (DESIGN_ENV, WORKSPACE_ENV, VARIANT_ENV, BASE_ENV, SOURCE_ENV, DIR_ENV)

STORE_DIR = ".os-optics"
DESIGNS_DIR = "designs"
DESIGN_FILE = "design.json"
DESIGN_SCHEMA = "os-optics.design"
#: A design id and a variant name (the tree's branch grammar).
DESIGN_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
_SOURCE = re.compile(r"([a-z0-9][a-z0-9._-]{0,62})(?:@([0-9a-f]{6,64}))?")


@dataclass(frozen=True)
class Binding:
    """The design this process is bound to (``current``)."""

    design: str
    workspace: Path | None
    variant: str | None = None
    base: str | None = None
    source_design: str | None = None
    source_node: str | None = None
    #: The working copy's own folder (``DIR_ENV``), absolute; None on a host that predates working folders.
    dir: Path | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"design": self.design}
        if self.workspace is not None:
            out["workspace"] = self.workspace.as_posix()
        if self.variant:
            out["variant"] = self.variant
        if self.base:
            out["base"] = self.base
        if self.source_design:
            out["source"] = {"design": self.source_design, **({"node": self.source_node} if self.source_node else {})}
        if self.dir is not None:
            out["dir"] = self.dir.as_posix()
        return out


def _value(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name)
    return value.strip() if isinstance(value, str) and value.strip() else None


def current(environ: Mapping[str, str] | None = None) -> Binding | None:
    """The binding in the environment, or None when no design id is set. A malformed value is refused
    (``DESIGN_ID_INVALID``), never ignored: an unreadable binding must not fall back to the workspace-wide stores."""
    env = os.environ if environ is None else environ
    design = _value(env, DESIGN_ENV)
    if design is None:
        return None
    if not DESIGN_ID.fullmatch(design):
        raise WorkflowError("DESIGN_ID_INVALID", f"{DESIGN_ENV}={design!r} is not a requirement id "
                            "([a-z0-9][a-z0-9._-]{0,62})", variable=DESIGN_ENV)
    variant = _value(env, VARIANT_ENV)
    if variant is not None and not DESIGN_ID.fullmatch(variant):
        raise WorkflowError("DESIGN_ID_INVALID", f"{VARIANT_ENV}={variant!r} is not a solution name",
                            variable=VARIANT_ENV)
    workspace = _value(env, WORKSPACE_ENV)
    if workspace is not None and not Path(workspace).is_absolute():
        raise WorkflowError("DESIGN_ID_INVALID", f"{WORKSPACE_ENV} must be an absolute folder", variable=WORKSPACE_ENV)
    source_design = source_node = None
    source = _value(env, SOURCE_ENV)
    if source is not None:
        match = _SOURCE.fullmatch(source)
        if match is None:
            raise WorkflowError("DESIGN_ID_INVALID", f"{SOURCE_ENV}={source!r} is not <design>[@<node>]",
                                variable=SOURCE_ENV)
        source_design, source_node = match.group(1), match.group(2)
    folder = _value(env, DIR_ENV)
    if folder is not None:
        if not Path(folder).is_absolute():
            raise WorkflowError("DESIGN_ID_INVALID", f"{DIR_ENV} must be an absolute folder", variable=DIR_ENV)
        if workspace is not None and not _inside(Path(folder), Path(workspace)):
            raise WorkflowError("DESIGN_ID_INVALID", f"{DIR_ENV} must be a folder inside {WORKSPACE_ENV}",
                                variable=DIR_ENV)
    return Binding(design=design, workspace=Path(workspace) if workspace else None, variant=variant,
                   base=_value(env, BASE_ENV), source_design=source_design, source_node=source_node,
                   dir=Path(folder) if folder else None)


def _inside(child: Path, parent: Path) -> bool:
    """Whether ``child`` is ``parent`` or below it (lexically, case-insensitive where the platform is)."""
    a = os.path.normcase(os.path.abspath(child))
    b = os.path.normcase(os.path.abspath(parent))
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)


def data_root(binding: Binding | None, fallback: str | os.PathLike) -> Path:
    """Where a command's default outputs go (project files, ``results/``, pending records, ``deliverable/``): the
    binding's working folder (``DIR_ENV``) when the host gave one, else ``fallback`` (the workspace: unbound, or a
    host that predates working folders)."""
    if binding is not None and binding.dir is not None:
        return binding.dir
    return Path(fallback)


def _same_folder(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def bound_workspace(binding: Binding, explicit: str | os.PathLike | None = None) -> Path:
    """The workspace a bound command uses: ``explicit`` (``--workspace``), else the binding's, else the current
    directory. An explicit folder other than the binding's is refused (``DESIGN_WORKSPACE_MISMATCH``): a bound agent
    never writes another workspace's design by pointing a command elsewhere."""
    if explicit is not None:
        folder = Path(explicit)
        if binding.workspace is not None and not _same_folder(folder, binding.workspace):
            raise WorkflowError("DESIGN_WORKSPACE_MISMATCH", f"requirement {binding.design} lives in "
                                f"{binding.workspace.as_posix()}, not {folder.as_posix()}: leave --workspace out (this "
                                "process is bound to that requirement by its host)", design=binding.design,
                                workspace=binding.workspace.as_posix())
        return folder
    return binding.workspace if binding.workspace is not None else Path.cwd()


#: Seconds a read of ``design.json`` or ``current.json`` is retried while Windows refuses it (``_read_text``).
READ_RETRY_S = 2.0


def _read_text(path: Path) -> str:
    """The UTF-8 text of a record another process replaces atomically (``design.json``, ``current.json``). On Windows
    a read that coincides with the replacement is refused with ``PermissionError`` for a moment: it is retried for up
    to ``READ_RETRY_S`` seconds, so a writer never makes a record read as absent (a command would then see "no current
    requirement" and refuse, or use another tree). A file that is not there is not retried."""
    return sharing_retry(lambda: path.read_text(encoding="utf-8"), READ_RETRY_S)


def design_dir(workspace: str | os.PathLike, design: str) -> Path:
    """``<workspace>/.os-optics/designs/<design>``: the design's tree root and the parent of its team store."""
    if not DESIGN_ID.fullmatch(design):
        raise WorkflowError("DESIGN_ID_INVALID", f"{design!r} is not a design id")
    return Path(workspace) / STORE_DIR / DESIGNS_DIR / design


def read_design(workspace: str | os.PathLike, design: str) -> dict[str, Any] | None:
    """The host's registration of a design (``design.json``), or None when absent or unreadable. A read that meets
    the file's replacement by another process is retried (``_read_text``), never taken for an absent record."""
    try:
        doc = json.loads(_read_text(design_dir(workspace, design) / DESIGN_FILE))
    except (OSError, ValueError, WorkflowError):
        return None
    if not isinstance(doc, dict) or doc.get("schema") != DESIGN_SCHEMA or doc.get("id") != design:
        return None
    return doc


def list_designs(workspace: str | os.PathLike) -> list[dict[str, Any]]:
    """Every registered design of a workspace (``read_design``), oldest first; folders without a valid registration
    are skipped."""
    root = Path(workspace) / STORE_DIR / DESIGNS_DIR
    try:
        names = sorted(entry.name for entry in root.iterdir() if entry.is_dir() and DESIGN_ID.fullmatch(entry.name))
    except OSError:
        return []
    docs = [doc for doc in (read_design(workspace, name) for name in names) if doc is not None]
    return sorted(docs, key=lambda doc: (str(doc.get("created_at") or ""), str(doc["id"])))


# --------------------------------------------------------------------------------------------- requirement record

#: Bounds of a requirement's fields (``requirement_view``): the short name, the full statement, the ``spec`` an older
#: reader shows, and the earlier statements kept.
NAME_MAX = 60
STATEMENT_MAX = 4000
SPEC_MAX = 300
REVISIONS_MAX = 20
#: Who wrote a statement: the person (in the host's own interface) or the assistant (a tool or a command).
AUTHORS = ("user", "assistant")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def requirement_name(record: Mapping[str, Any]) -> str:
    """A requirement's short name: ``name``, else the ``title`` of a registration written before names."""
    for key in ("name", "title"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def requirement_statement(record: Mapping[str, Any]) -> str:
    """A requirement's full statement: ``requirement``, else the one-line ``spec`` of an earlier registration."""
    for key in ("requirement", "spec"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _author(entry: Mapping[str, Any]) -> dict[str, str]:
    """``{"by"}`` when the entry records one of ``AUTHORS``, else nothing: a missing author is never guessed."""
    return {"by": entry["by"]} if entry.get("by") in AUTHORS else {}


def requirement_revisions(record: Mapping[str, Any]) -> list[dict[str, str]]:
    """The earlier statements of a requirement, oldest first (``[{"at", "requirement", "by"}]``, ``by`` only where it
    was recorded); entries of another shape are skipped."""
    found = record.get("revisions")
    if not isinstance(found, list):
        return []
    return [{"at": entry["at"], "requirement": entry["requirement"], **_author(entry)} for entry in found
            if isinstance(entry, dict) and isinstance(entry.get("at"), str)
            and isinstance(entry.get("requirement"), str)]


def requirement_original(record: Mapping[str, Any]) -> dict[str, str] | None:
    """The first statement of a requirement (``{"requirement", "by"}``, ``by`` only where it was recorded). A
    registration without ``original`` still holds it while its ``revisions`` are all there; once they are full or
    damaged the oldest one may not be the first, and the answer is None, as it is without any statement."""
    kept = record.get("original")
    if isinstance(kept, dict) and isinstance(kept.get("requirement"), str) and kept["requirement"].strip():
        return {"requirement": kept["requirement"], **_author(kept)}
    listed, revisions = record.get("revisions") or [], requirement_revisions(record)
    if not isinstance(listed, list) or len(listed) != len(revisions) or len(listed) >= REVISIONS_MAX:
        return None
    first = revisions[0]["requirement"] if revisions else requirement_statement(record)
    return {"requirement": first} if first else None


def requirement_view(record: Mapping[str, Any]) -> dict[str, Any]:
    """What a reader shows of a registration (``read_design``), whichever kit or host wrote it: ``{"id", "name",
    "statement", "revisions", "original", "created_at", "updated_at"}``. ``name`` falls back to ``title`` and
    ``statement`` to ``spec``; ``updated_at`` to ``created_at``; ``original``: ``requirement_original``."""
    created = record.get("created_at") if isinstance(record.get("created_at"), str) else None
    updated = record.get("updated_at") if isinstance(record.get("updated_at"), str) else created
    return {"id": record.get("id"), "name": requirement_name(record), "statement": requirement_statement(record),
            "revisions": requirement_revisions(record), "original": requirement_original(record),
            "created_at": created, "updated_at": updated}


# --------------------------------------------------------------------------------------------- outside a host

#: ``<workspace>/.os-optics/current.json``: the current requirement (and solution) of a workspace used outside a host.
CURRENT_FILE = "current.json"
CURRENT_SCHEMA = "os-optics-kit.current"
CURRENT_VERSION = 1
#: The byte lock every change of ``current.json`` holds (never removed).
CURRENT_LOCK = "current.lock"
CURRENT_LOCK_WAIT_S = 30.0
#: What marks a folder as a workspace for a command without a host binding (inside ``.os-optics/``).
WORKSPACE_MARKERS = (CURRENT_FILE, "VERSION", DESIGNS_DIR)
_KIT_ACTOR = "kit"


def timestamp() -> str:
    """UTC time of a record: ``SOURCE_DATE_EPOCH`` when set (reproducible output), else now."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    seconds = float(epoch) if epoch and epoch.strip().lstrip("-").isdigit() else time.time()
    return time.strftime(TIME_FORMAT, time.gmtime(seconds))


def host_owned(what: str) -> WorkflowError:
    """The refusal of a requirement change inside a host binding: the host keeps the registration and the binding."""
    return WorkflowError(
        "REQUIREMENT_HOST_OWNED", f"{what}: this process is bound to a requirement by its host "
        f"({DESIGN_ENV} is set), which keeps the registration and the binding; use the host's `requirement` tool "
        "(actions new, continue, solution, rename) instead of this command", variable=DESIGN_ENV)


def is_workspace(folder: str | os.PathLike) -> bool:
    """Whether ``folder`` holds a workspace's records: ``.os-optics/current.json``, ``.os-optics/VERSION`` or
    ``.os-optics/designs/``."""
    store = Path(folder) / STORE_DIR
    return (store / CURRENT_FILE).is_file() or (store / "VERSION").is_file() or (store / DESIGNS_DIR).is_dir()


def unbound_workspace(explicit: str | os.PathLike | None = None) -> Path:
    """The workspace of a command without a host binding: ``explicit`` (``--workspace``), else the nearest of the
    current directory and its ancestors that ``is_workspace``, else the current directory."""
    if explicit is not None:
        return Path(explicit)
    here = Path.cwd()
    return next((folder for folder in (here, *here.parents) if is_workspace(folder)), here)


def current_path(workspace: str | os.PathLike) -> Path:
    return Path(workspace) / STORE_DIR / CURRENT_FILE


def read_current(workspace: str | os.PathLike) -> dict[str, Any] | None:
    """``{"requirement", "solution", "updated_at"}`` of the workspace's ``current.json`` when it names a registered
    requirement, else None (no file, an unreadable one, or one naming a requirement that is not registered: a stale
    pointer chooses nothing)."""
    try:
        doc = json.loads(_read_text(current_path(workspace)))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("schema") != CURRENT_SCHEMA or doc.get("v") != CURRENT_VERSION:
        return None
    requirement, solution = doc.get("requirement"), doc.get("solution")
    if not isinstance(requirement, str) or not DESIGN_ID.fullmatch(requirement):
        return None
    if solution is not None and not (isinstance(solution, str) and DESIGN_ID.fullmatch(solution)):
        solution = None
    if read_design(workspace, requirement) is None:
        return None
    return {"requirement": requirement, "solution": solution,
            "updated_at": doc.get("updated_at") if isinstance(doc.get("updated_at"), str) else None}


def write_current(workspace: str | os.PathLike, requirement: str, solution: str | None) -> dict[str, Any]:
    """Replace ``current.json`` atomically; returns ``{"requirement", "solution"}``. Callers hold ``current_lock``
    when the new value depends on the old one."""
    if not DESIGN_ID.fullmatch(requirement) or (solution is not None and not DESIGN_ID.fullmatch(solution)):
        raise WorkflowError("DESIGN_ID_INVALID", f"{requirement!r} / {solution!r} do not name a requirement and a "
                            "solution")
    doc = {"schema": CURRENT_SCHEMA, "v": CURRENT_VERSION, "requirement": requirement, "solution": solution,
           "updated_at": timestamp()}
    write_text_atomic(current_path(workspace), json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n")
    return {"requirement": requirement, "solution": solution}


@contextlib.contextmanager
def current_lock(workspace: str | os.PathLike, wait_s: float | None = None) -> Iterator[None]:
    """Hold the workspace's ``current.lock`` (an operating-system byte lock that ends with its process): one writer
    at a time reads and replaces ``current.json`` or creates the workspace's first requirement. A process that may
    not write the workspace (a read-only sandbox or folder) is refused at once with ``WRITE_DENIED``."""
    path = Path(workspace) / STORE_DIR / CURRENT_LOCK
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        if isinstance(exc, PermissionError) or exc.errno in WRITE_DENIED_ERRNOS:
            raise write_denied(path.parent, exc) from None
        raise
    try:
        fd = open_lock(path)
    except WriteDenied as exc:  # a read-only sandbox or folder: refused at once (a reader goes on without it)
        raise write_denied(path, exc) from None
    except OSError as exc:
        if isinstance(exc, PermissionError):  # a Windows sharing violation that outlasted its retries
            raise write_denied(path, exc, sure=False) from None
        raise WorkflowError("TREE_LOCK_UNAVAILABLE", f"{path.as_posix()} cannot be opened ({exc.strerror or exc}); "
                            "use a workspace on a local disk", path=path.as_posix()) from None
    try:
        budget = CURRENT_LOCK_WAIT_S if wait_s is None else float(wait_s)
        deadline = time.monotonic() + budget
        while True:
            try:
                try_lock(fd)
                break
            except (BlockingIOError, PermissionError):
                if time.monotonic() >= deadline:
                    raise WorkflowError("TREE_LOCK_BUSY", f"another process held {path.as_posix()} for more than "
                                        f"{budget:g} s; try again", wait_s=budget) from None
                time.sleep(0.01)
            except OSError as exc:
                raise WorkflowError("TREE_LOCK_UNAVAILABLE", f"{path.as_posix()} cannot be locked "
                                    f"({exc.strerror or exc}); use a workspace on a local disk",
                                    path=path.as_posix()) from None
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                unlock(fd)
    finally:
        os.close(fd)


def check_name(name: Any) -> str:
    """A requirement's name: one line of 1 to ``NAME_MAX`` characters (``ARGUMENTS_INVALID`` otherwise)."""
    text = name.strip() if isinstance(name, str) else ""
    if not text or len(text) > NAME_MAX or "\n" in text or "\r" in text:
        raise WorkflowError("ARGUMENTS_INVALID", f"a requirement's name is one line of 1 to {NAME_MAX} characters "
                            f"(this one has {len(text)}); put the detail in the statement", chars=len(text),
                            limit=NAME_MAX)
    return text


def check_statement(statement: Any) -> str:
    """A requirement's statement: at most ``STATEMENT_MAX`` characters (``ARGUMENTS_INVALID`` otherwise)."""
    text = statement.replace("\r\n", "\n").replace("\r", "\n").strip() if isinstance(statement, str) else ""
    if len(text) > STATEMENT_MAX:
        raise WorkflowError("ARGUMENTS_INVALID", f"a requirement's statement has at most {STATEMENT_MAX} characters "
                            f"(this one has {len(text)}); shorten it, or keep the long text in a file of the "
                            "workspace and name that file in the statement", chars=len(text), limit=STATEMENT_MAX)
    return text


def check_author(by: Any) -> str:
    """Who wrote a statement, one of ``AUTHORS`` (``ARGUMENTS_INVALID`` otherwise)."""
    if by not in AUTHORS:
        raise WorkflowError("ARGUMENTS_INVALID", f"by {by!r}: one of {', '.join(AUTHORS)}", choices=list(AUTHORS))
    return by


def default_name(text: Any) -> str:
    """A name made from any text (a Project's name, a file stem): its first line, cut to ``NAME_MAX`` characters."""
    lines = text.strip().splitlines() if isinstance(text, str) else []
    return (lines[0].strip()[:NAME_MAX].strip() if lines else "") or "Requirement"


def _spec(statement: str) -> str:
    return " ".join(statement.split())[:SPEC_MAX]


def _write_design(workspace: str | os.PathLike, record: dict[str, Any]) -> None:
    path = design_dir(workspace, record["id"]) / DESIGN_FILE
    write_text_atomic(path, json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def create_requirement(workspace: str | os.PathLike, *, name: str, statement: str = "", by: str = "assistant",
                       environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Register a new requirement in a workspace used outside a host and return its record. The id is ``d-`` and 12
    hex characters; ``created_by`` is the session the environment attests, else ``kit``; ``title`` and ``spec`` repeat
    the name and the start of the statement for a reader that predates ``name`` and ``requirement``; ``original`` keeps
    a statement given here and who wrote it (``by``). It is not made current (``write_current``)."""
    if current(environ) is not None:
        raise host_owned("a new requirement")
    name, statement, by = check_name(name), check_statement(statement), check_author(by)
    env = os.environ if environ is None else environ
    session = _value(env, "DSH_OSO_ROOT_SESSION_ID") or _value(env, "DSH_SESSION_ID") or _KIT_ACTOR
    at = timestamp()
    for _attempt in range(16):
        design = f"d-{uuid.uuid4().hex[:12]}"
        folder = design_dir(workspace, design)
        try:
            folder.mkdir(parents=True, exist_ok=False)  # a taken id (another writer's, this instant) is never reused
        except FileExistsError:
            continue
        record: dict[str, Any] = {
            "schema": DESIGN_SCHEMA, "v": 1, "id": design, "name": name, "requirement": statement, "revisions": [],
            "title": name, "spec": _spec(statement), "created_at": at, "updated_at": at,
            "created_by": {"root": session[:200]}, "source": None}
        if statement:
            record["original"] = {"requirement": statement, "by": by}
        _write_design(workspace, record)
        return record
    raise WorkflowError("REQUIREMENT_NOT_CREATED", "no free requirement id was found in 16 tries; try again")


def update_requirement(workspace: str | os.PathLike, design: str, *, name: str | None = None,
                       statement: str | None = None, by: str = "assistant",
                       environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Change a requirement's name and/or statement (outside a host) and return the registration as it is now. A
    changed statement moves the earlier one to ``revisions`` (``{"at": <time of this change>, "requirement": <the
    earlier text>, "by": <who made this change>}``, oldest first, the newest ``REVISIONS_MAX`` kept) and leaves the
    first one in ``original``, which a registration that still knows it gains here. Every other member of the
    registration is kept as it is; nothing is written when nothing changes."""
    if current(environ) is not None:
        raise host_owned("a requirement's name and statement")
    by = check_author(by)
    record = read_design(workspace, design)
    if record is None:
        raise requirement_not_found(workspace, design)
    updated = dict(record)
    at = timestamp()
    if name is not None:
        updated["name"] = updated["title"] = check_name(name)
    elif "name" not in updated:
        updated["name"] = requirement_name(record)
    if statement is not None:
        new, old = check_statement(statement), requirement_statement(record)
        if new != old:
            original, found = requirement_original(record), record.get("revisions")
            # entries stay as they are, also one this Kit cannot read: without it a later statement looks like the first
            revisions = list(found) if isinstance(found, list) else []
            if old or revisions:  # a cleared statement is a revision too: its successor has another author
                revisions.append({"at": at, "requirement": old, "by": by})
            else:
                original = {"requirement": new, "by": by}
            updated["revisions"] = revisions[-REVISIONS_MAX:]
            if original is not None and record.get("original") is None:
                updated["original"] = original
        updated["requirement"], updated["spec"] = new, _spec(new)
    if updated != record:
        updated["updated_at"] = at
        _write_design(workspace, updated)
    return updated


def requirement_not_found(workspace: str | os.PathLike, design: Any) -> WorkflowError:
    """``REQUIREMENT_NOT_FOUND`` naming the requirements the workspace does hold and the next step."""
    known = [{"id": doc["id"], "name": requirement_name(doc)} for doc in list_designs(workspace)][:50]
    step = ("choose one with 'os-optics-kit requirement use ID'" if known else
            "start one with 'os-optics-kit requirement new --name NAME'")
    return WorkflowError("REQUIREMENT_NOT_FOUND", f"no requirement {design!r} in {Path(workspace).as_posix()}; "
                         f"{step} ('os-optics-kit requirement list' shows them)", requirement=design,
                         requirements=known, workspace=Path(workspace).as_posix())
