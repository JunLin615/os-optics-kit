"""The design-tree store: a workspace-local ``.os-optics/`` directory of content-addressed Projects, immutable nodes,
branch refs and an append-only event journal. Engine-free: nothing here imports the Engine.

Layout (``STORE_DIR`` in the workspace)::

    VERSION                         {"schema":"os-optics-kit.tree","schema_version":1}
    lock                            byte-lock file (never removed)
    objects/ab/<project_hash>.json  canonical Project bytes
    nodes/<node_id>.json            immutable node documents
    refs/heads/<branch>             "<node_id>\\n";  refs/HEAD: "ref: refs/heads/<branch>\\n" or "<node_id>\\n"
    artifacts/cd/<sha256>.<ext>     caller-supplied bytes (run evidence, metrics files, resources, ...)
    events.jsonl                    current event segment;  events/<first_seq:020d>.jsonl: rotated segments
    provenance.jsonl                who committed each node (``append_provenance``): one line per commit
    solutions/<name>.json           one immutable record per solution (``solutions`` module), published like a node
    marks.jsonl                     append-only marks: a solution's status and title, a node's milestone and delivery
    tmp/                            staging; tmp/intent.json: the pending ref transaction

A tree root is ``<workspace>/.os-optics/designs/<id>/`` for a requirement (``design_scope``) and
``<workspace>/.os-optics/`` for the workspace-wide tree of earlier kits. ``open_tree`` chooses the one a command
uses; ``open_store`` opens one named by the caller.

HEAD and the first solution: a tree created by this kit has no ``refs/HEAD`` until its first solution gets its first
node; the commit that creates that node writes HEAD (``ref: refs/heads/<solution>``) under the lock, after its ref
transaction, without a journal event (as the first ``init`` of earlier kits did). A HEAD that names a branch which
does not exist is moved to the solution of the next commit by a journaled ``head`` transaction, in the same lock
hold. So a HEAD written from now on names an existing solution; a tree of an earlier kit keeps the HEAD it has
(``main`` included) until a commit settles it. A reader treats an absent HEAD as "no node yet". Two exceptions keep
HEAD where it is: the commit of a process a host bound to a solution of its own never moves an existing HEAD (it
writes its own branch; the tree's HEAD is the line of the conversations that have no solution of their own), and a
HEAD that names a started solution without a node yet is no dangling HEAD (``node solution start`` outside a host
points the workspace-wide tree's HEAD at the solution it started, ``TreeStore.point_head``, so the next commit
writes that solution).

Writers and readers:

* Immutable files (objects, artifacts, nodes) are published without the lock (``publish``): a temporary file in
  ``tmp/`` (flushed to disk), then a no-clobber move (POSIX hard link, Windows rename). A file that is already there
  is validated: valid -> reused and its mtime freshened (so gc's grace period counts from its last use); invalid ->
  replaced (content-addressed: ours is right) and reported as repaired. A reader never sees half a file.
* Mutable state (refs, HEAD, the journal) changes only under the workspace lock (``locked``), an operating-system
  byte lock on ``lock`` that ends with its process. A file system that cannot lock refuses with
  ``TREE_LOCK_UNAVAILABLE``; a lock held past the wait budget refuses with ``TREE_LOCK_BUSY``; a process that may
  not write the workspace (a read-only sandbox or folder) refuses at once with ``WRITE_DENIED``.
* Reads take no lock and write nothing (no lock file, temporary file or index), so every read answers in a
  read-only sandbox; ``gc --dry-run`` there reports without the lock (``read_only``).

Recovery model. A ref change is one transaction under the lock: (1) ``seq`` = last journaled seq + 1; (2) the intent
record ``tmp/intent.json`` ``{seq, ref, old, new, event}`` is written durably; (3) the ref file is replaced durably
-- **this write makes the change visible**; (4) the event line is appended (one write, flushed and synced); (5) the
intent is removed. Every lock acquisition first runs ``recover``: an ``events.jsonl`` not ending in a newline (an
append cut short) is truncated to its last newline, so readers never see a partial line (readers skip an unfinished
last line themselves until then); a remaining intent is then finished: its event already journaled -> nothing to
do; the ref holds ``new`` -> the event is appended (rolled forward); the ref holds ``old`` -> rolled back (no event,
the seq stays free); anything else (changed from outside) -> dropped. So the journal is gap-free and holds exactly
the visible ref changes. An unfinished intent whose ref file is damaged is evidence of what the ref held: it is kept,
and the writer is refused, until the ref is repaired. So is an unfinished last line without an intent while any ref is
damaged (only a power loss leaves that: the lost event may have moved the damaged ref).

Damage: a power loss can leave ``VERSION`` or a ref file empty or full of NUL bytes on a disk that does not honour a
flush (they are written durably, as nodes are). A reader refuses such a file, and ``node verify --repair``
(``repair`` module) restores it where the records leave one possible content. The damaged bytes stay beside it as
``<name>~damaged`` (``set_aside``; no branch can have that name).

Rotation: before an append that would grow a non-empty ``events.jsonl`` past ``ROTATE_BYTES`` (the environment
variable ``OS_OPTICS_KIT_TREE_ROTATE_BYTES``, read at each append, overrides it: a testing aid), the file is renamed
to ``events/<its first seq:020d>.jsonl`` and the event starts a new ``events.jsonl``. The successor sequence
continues: the next seq is the rotated segment's last seq + 1, because ``last_seq`` reads the newest segment when
``events.jsonl`` is absent or empty (a crash right after the rename leaves exactly that).

GC safety: ``gc`` runs under the lock and removes only unreachable files older than the grace period (re-checking
each file's mtime right before removing it). Writers publish before they take the lock (recent, so kept), a reused
file is freshened, and a commit re-checks its whole closure under the lock and republishes what is missing, so even
a zero grace period never leaves a ref to a missing node, object or artifact. Reachable means: from a branch head,
from HEAD, from the node a solution record starts from (``from``; so a solution started from a node keeps that node
until its own first commit names it as a parent, and after it), from a node that carries a mark set now (a
milestone or a delivery), and from a node that is a milestone because somebody committed it on purpose (its
provenance says so; such a node carries no mark record). So a milestone is never collected, also when its solution
was moved back past it (``node commit --parent``, ``node ref``): ``node unmark REF milestone`` releases it. A node
only automatic commits made (a finished run's), and one no provenance record names, is collected once nothing reaches
it. ``gc`` never touches ``solutions/``, ``marks.jsonl`` or ``provenance.jsonl``.

Provenance: every ``node commit`` (a repeat of the same content included) appends one line to ``provenance.jsonl``
under the lock, after its ref transaction: ``{"v": 1, "node", "branch", "actor", "run", "at"}`` with ``actor`` the
host-attested writer (``team.store.actor``: session, root, preset, name, design, variant; null when unattested) and
``run`` the ``--run`` directory (workspace-relative POSIX, absolute when outside the workspace; null without one). A
commit the Kit made by itself for a finished run or study, which nobody asked for, also carries ``"auto": true`` and
``"kind": "run" | "study"``; a commit somebody made on purpose carries neither. It
is a separate file, not the event journal (a workbench tails that one), and no part of the tree schema: a reader
skips a line it cannot use, and a node without a record has no recorded conversation (it is unowned). A crash between
the ref write and the provenance line leaves the node unowned, never attributed to anyone else.

Testing aid: ``OS_OPTICS_KIT_TREE_CRASH_AT=<name>`` (``CRASH_POINTS``) ends the process with exit code 86 at that
point, to test recovery.
"""

from __future__ import annotations

import calendar
import contextlib
import itertools
import json
import os
from pathlib import Path
import re
import socket
import time
from typing import Any, Callable, Iterator
import uuid

from .. import design_scope
from .. import workflow_common as wc
from .._filelock import WriteDenied, open_lock, sharing_retry, try_lock, unlock
from .._version import __version__

STORE_DIR = ".os-optics"
SCHEMA_VERSION = 1
TREE_SCHEMA = "os-optics-kit.tree"
#: The one content of ``VERSION``.
VERSION_TEXT = wc.canonical_json({"schema": TREE_SCHEMA, "schema_version": SCHEMA_VERSION}) + "\n"
NODE_SCHEMA = "os-optics-kit.tree.node"
EVENT_SCHEMA = "os-optics-kit.tree.event"
EVENT_VERSION = 1
#: Event types readers return (others are skipped: a newer writer's types).
EVENT_TYPES = ("commit", "ref", "head", "gc", "ui.layout")
#: ``chat_mode`` values of a ``ui.layout`` event (a hint to a workbench; it changes no ref).
CHAT_MODES = ("docked", "floating", "minimized")
#: Size past which ``events.jsonl`` is rotated (module docstring).
ROTATE_BYTES = 8 * 1024 * 1024
ROTATE_ENV = "OS_OPTICS_KIT_TREE_ROTATE_BYTES"
CRASH_ENV = "OS_OPTICS_KIT_TREE_CRASH_AT"
CRASH_POINTS = ("after-publish-object", "after-publish-artifacts", "after-publish-node", "after-intent", "after-ref",
                "mid-event", "after-event", "after-rotate", "gc-after-nodes")
CRASH_EXIT = 86
#: Times ``publish`` stages a file again when a concurrent gc removed its staging file.
PUBLISH_ATTEMPTS = 8
#: Seconds a writer waits for the workspace lock before ``TREE_LOCK_BUSY``.
TREE_LOCK_WAIT_S = 30.0
#: The branch the HEAD of a tree of an earlier kit names from its creation (a tree created now has no HEAD until its
#: first node, and its first solution is the name given, else ``solutions.FIRST_SOLUTION``).
DEFAULT_BRANCH = "main"
HEAD_REF = "refs/HEAD"
INTENT_FILE = "intent.json"
EVENTS_FILE = "events.jsonl"
PROVENANCE_FILE = "provenance.jsonl"
SOLUTIONS_DIR = "solutions"
MARKS_FILE = "marks.jsonl"
PROVENANCE_VERSION = 1
#: ``kind`` of an automatic commit's provenance record (``"auto": true``).
PROVENANCE_KINDS = ("run", "study")
#: The host-attested actor fields a provenance record keeps (``team.store.ACTOR_ENV``).
PROVENANCE_ACTOR = ("session", "root", "preset", "name", "design", "variant")
#: Largest provenance file a reader reads (a larger one reads as no records: every node unowned).
MAX_PROVENANCE_BYTES = 64 * 1024 * 1024
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

HEX64 = re.compile(r"[0-9a-f]{64}")
#: ``TIME_FORMAT`` as ``timestamp`` writes it (zero-padded ASCII digits).
_STAMP = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z")
_BRANCH = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
_ROLE = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
_EXT = re.compile(r"[a-z0-9]{1,16}")
_SEGMENT = re.compile(r"([0-9]{20})\.jsonl")
_DEVICES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_READ_CHUNK = 8192


# --------------------------------------------------------------------------------------------- names and time

def branch_problem(name: Any) -> str | None:
    """Why ``name`` cannot name a branch, or None (portable on case-sensitive and case-insensitive disks)."""
    if not isinstance(name, str) or not _BRANCH.fullmatch(name):
        return ("use 1-63 characters a-z, 0-9, '.', '_' or '-', starting with a letter or digit (lowercase only, so "
                "two solution names never collide on a case-insensitive disk)")
    if ".." in name or name.endswith((".", ".lock", ".tmp")):
        return "a solution name has no '..' and does not end in '.', '.lock' or '.tmp'"
    if name.split(".", 1)[0] in _DEVICES:
        return "a solution name's stem cannot be a Windows device name (con, prn, aux, nul, com1-9, lpt1-9)"
    if name == "head":
        return "'head' would clash with HEAD on a case-insensitive disk"
    if HEX64.fullmatch(name):
        return "64 hex characters would read as a node id"
    return None


def check_branch(name: Any) -> str:
    """``name`` if it is a valid branch name, else ``BRANCH_NAME_INVALID``."""
    problem = branch_problem(name)
    if problem is not None:
        raise wc.WorkflowError("BRANCH_NAME_INVALID", f"invalid solution name {name!r}: {problem}", branch=name)
    return name


def role_valid(role: Any) -> bool:
    return isinstance(role, str) and bool(_ROLE.fullmatch(role))


def artifact_ext(name: str) -> str:
    """The stored extension of an artifact named ``name``: its lowercase suffix if ``[a-z0-9]{1,16}``, else bin."""
    suffix = Path(name).suffix[1:].lower()
    return suffix if _EXT.fullmatch(suffix) else "bin"


def epoch_override() -> int | None:
    """``SOURCE_DATE_EPOCH`` as an integer, or None when unset."""
    value = os.environ.get("SOURCE_DATE_EPOCH")
    if value is None or not value.strip():
        return None
    try:
        return int(value.strip())
    except ValueError:
        raise wc.WorkflowError("SOURCE_DATE_EPOCH_INVALID", f"SOURCE_DATE_EPOCH must be an integer, not {value!r}",
                               value=value) from None


def timestamp() -> str:
    """UTC time of a record: ``SOURCE_DATE_EPOCH`` when set (reproducible output), else now."""
    epoch = epoch_override()
    return time.strftime(TIME_FORMAT, time.gmtime(time.time() if epoch is None else epoch))


def parse_timestamp(text: Any) -> float:
    """Seconds since the epoch of a ``timestamp`` text (0 for anything else).

    Every reader of a tree's solutions parses the time of every journal event (``solutions.lines``, once a commit),
    so the form ``timestamp`` writes is read directly; any other text takes ``time.strptime``, with the same answer."""
    match = _STAMP.fullmatch(text) if isinstance(text, str) else None
    if match is not None:
        year, month, day, hour, minute, second = map(int, match.groups())
        # the ranges time.strptime accepts without looking at the calendar; anything else is left to it
        if year >= 1 and 1 <= month <= 12 and 1 <= day <= 28 and hour <= 23 and minute <= 59 and second <= 59:
            return float(calendar.timegm((year, month, day, hour, minute, second, 0, 0, 0)))
    try:
        return float(calendar.timegm(time.strptime(text, TIME_FORMAT)))
    except (TypeError, ValueError):
        return 0.0


def recorded_block() -> dict:
    """A node's ``recorded`` member (outside its identity): time, host, process and kit version."""
    if epoch_override() is not None:
        return {"t": timestamp(), "host": None, "pid": None, "kit_version": __version__}
    return {"t": timestamp(), "host": socket.gethostname(), "pid": os.getpid(), "kit_version": __version__}


def crash_point(name: str) -> None:
    """Testing aid: end the process at once (exit ``CRASH_EXIT``) when ``OS_OPTICS_KIT_TREE_CRASH_AT`` names this
    point."""
    if os.environ.get(CRASH_ENV) == name:
        os._exit(CRASH_EXIT)


def rotate_limit() -> int:
    """``ROTATE_BYTES``, or the positive integer in ``OS_OPTICS_KIT_TREE_ROTATE_BYTES`` (read at each call)."""
    value = os.environ.get(ROTATE_ENV)
    if value:
        try:
            limit = int(value)
        except ValueError:
            limit = 0
        if limit > 0:
            return limit
    return ROTATE_BYTES


# --------------------------------------------------------------------------------------------- validation

def corrupt(kind: str, path: str, expected: Any, actual: Any, message: str | None = None) -> wc.WorkflowError:
    return wc.WorkflowError("TREE_OBJECT_CORRUPT", message or f"{path} is corrupt: expected {expected}, found {actual}",
                            kind=kind, path=path, expected=expected, actual=actual)


def shown(data: bytes) -> str:
    """The bytes of a damaged file for a message: short, and nothing unprintable."""
    if not data:
        return "an empty file"
    if not data.strip(b"\0"):
        return f"{len(data)} NUL bytes" if len(data) > 1 else "a NUL byte"
    text = ascii(data[:40].decode("utf-8", errors="replace"))
    return text if len(data) <= 40 else f"{text}... ({len(data)} bytes)"


def missing(kind: str, path: str) -> wc.WorkflowError:
    return wc.WorkflowError("TREE_OBJECT_MISSING", f"{path} is missing from the design tree", kind=kind, path=path)


def node_problem(data: bytes, node_id: str) -> tuple[str, str] | None:
    """``(expected, actual)`` of the first rule the node file bytes break, or None for a valid node ``node_id``."""
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "a JSON node document", "unparseable bytes"
    if not isinstance(doc, dict):
        return "a JSON object", type(doc).__name__
    if doc.get("schema") != NODE_SCHEMA or doc.get("schema_version") != 1:
        return f"schema {NODE_SCHEMA} v1", f"{doc.get('schema')} v{doc.get('schema_version')}"
    if doc.get("node_id") != node_id:
        return f"node_id {node_id}", f"node_id {doc.get('node_id')}"
    identity = doc.get("identity")
    if not isinstance(identity, dict):
        return "an identity object", type(identity).__name__
    try:
        digest = wc.canonical_digest(identity)
    except (TypeError, ValueError):
        return f"identity digest {node_id}", "an identity that cannot be hashed"
    if digest != node_id:
        return f"identity digest {node_id}", f"identity digest {digest}"
    return None


def version_damaged(data: bytes) -> bool:
    """Whether the bytes of a VERSION file are damage: no JSON document, and nothing in them states another schema or
    schema version. (The file of a newer kit is not damage, not even when it was cut short.)"""
    try:
        json.loads(data)
        return False
    except (ValueError, RecursionError):
        text = data.replace(b"\0", b"")
    if VERSION_TEXT.encode().startswith(text):
        return True
    stated = {"schema": TREE_SCHEMA, "schema_version": str(SCHEMA_VERSION)}
    return all(value.decode("ascii", errors="replace") == stated[key.decode()] for key, value in
               re.findall(rb'"(schema|schema_version)"\s*:\s*"?([^\s",}]+)', text))


def ref_value_problem(text: str, head: bool) -> bool:
    """Whether a ref file's text (with its newline) is invalid."""
    if not text.endswith("\n"):
        return True
    value = text[:-1]
    if HEX64.fullmatch(value):
        return False
    if head and value.startswith("ref: refs/heads/"):
        return branch_problem(value[len("ref: refs/heads/"):]) is not None
    return True


def find_workspace(workspace: str | os.PathLike | None = None) -> Path:
    """``workspace`` as given, else the nearest of the current directory and its ancestors holding
    ``.os-optics/VERSION``, else the current directory. A process a host bound to a design (``design_scope``) uses
    the binding's workspace instead, never the ancestor walk (``design_scope.bound_workspace``)."""
    binding = design_scope.current()
    if binding is not None:
        return design_scope.bound_workspace(binding, workspace)
    return Path(workspace) if workspace is not None else _ancestor_walk()


_FROM_ENV: Any = object()


def tree_not_found(store: "TreeStore") -> wc.WorkflowError:
    """``TREE_NOT_FOUND`` for a tree that is not there, with the step that helps: a requirement has no node yet (its
    first commit makes the tree); a workspace without the workspace-wide tree of earlier kits either holds
    requirements (choose one) or nothing yet (the first commit starts a requirement)."""
    workspace = store.workspace.as_posix()
    if store.design:
        return wc.WorkflowError(
            "TREE_NOT_FOUND", f"requirement {store.design} has no node yet; 'os-optics-kit node commit FILE' records "
            "the first one ('os-optics-kit node status' shows the requirement)", workspace=workspace,
            design=store.design)
    known = design_scope.list_designs(store.workspace)
    if known:
        return wc.WorkflowError(
            "TREE_NOT_FOUND", f"{workspace} has no workspace-wide design tree (no {store.rel(store.version_path)}); "
            f"it has {len(known)} requirement(s): 'os-optics-kit requirement list' shows them, 'os-optics-kit "
            "requirement use ID' makes one current, or pass --requirement ID", workspace=workspace,
            requirements=[{"id": doc["id"], "name": design_scope.requirement_name(doc)} for doc in known][:50])
    return wc.WorkflowError(
        "TREE_NOT_FOUND", f"no design tree in {workspace} (no {store.rel(store.version_path)}); 'os-optics-kit node "
        "commit FILE' creates one, or pass --workspace DIR", workspace=workspace)


def open_store(workspace: str | os.PathLike | None = None, *, create: bool = False,
               design: str | None = _FROM_ENV, empty: bool = False) -> "TreeStore":
    """The store of a workspace (``find_workspace``). A missing store is created only with ``create`` (commit),
    else refused with ``TREE_NOT_FOUND``; its VERSION is validated. ``empty``: a registered requirement that has no
    tree yet (no node was committed) is not refused: its store is returned as it is, with nothing created, and reads
    as an empty tree (``node status`` of a requirement that was just registered).

    The store is the tree of the design the process is bound to (``design_scope.current``: ``<workspace>/.os-optics/
    designs/<id>``, its ``variant`` set from the binding), else the workspace-wide tree. ``design`` names the tree
    explicitly instead (an id, or None for the workspace-wide tree) and ignores the binding: a read-only reader such
    as a viewer that browses several designs; ``workspace`` is then taken as given (None: the ancestor walk for the
    workspace-wide tree, the current directory for a design)."""
    design_scope.guard_delivery("tree", opened=lambda: _named(workspace, design))
    return _open_store(workspace, create=create, design=design, empty=empty)


def _place(workspace: str | os.PathLike | None, design: str | None) -> tuple[Path, str | None, str | None]:
    """The folder, design and variant that ``open_store`` names, before anything is read there."""
    binding = design_scope.current() if design is _FROM_ENV else None
    if binding is not None:
        return design_scope.bound_workspace(binding, workspace), binding.design, binding.variant
    design = None if design is _FROM_ENV else design
    return Path(workspace) if workspace is not None else Path.cwd() if design else _ancestor_walk(), design, None


def _named(workspace: str | os.PathLike | None, design: str | None) -> "TreeStore":
    folder, design, _ = _place(workspace, design)
    return TreeStore._resolved(folder, design=design)


def _open_store(workspace: str | os.PathLike | None, *, create: bool,
                design: str | None = _FROM_ENV, empty: bool = False) -> "TreeStore":
    folder, design, variant = _place(workspace, design)
    if variant is not None and branch_problem(variant) is not None:
        raise wc.WorkflowError("DESIGN_ID_INVALID", f"{design_scope.VARIANT_ENV}={variant!r} is not a solution "
                               f"name: {branch_problem(variant)}", variable=design_scope.VARIANT_ENV)
    store = TreeStore._resolved(folder, design=design)
    store.variant = variant
    if not store.version_path.is_file():
        # a closed workspace is READ_DENIED, not a missing tree; a VERSION that is no file is no tree, readable or not
        wc.raise_if_unreadable(store.version_path, kind="file")
        if not create:
            if empty and design and design_scope.read_design(store.workspace, design) is not None:
                return store
            raise tree_not_found(store)
        store.init()
    else:
        store.check_version()
        if create:
            store.init()  # idempotent: restores the folders an interrupted first init did not make
    return store


def open_tree(workspace: str | os.PathLike | None = None, *, create: bool | str = False,
              requirement: Any = _FROM_ENV, name: str | None = None, empty: bool = False) -> "TreeStore":
    """The store of the tree a command uses.

    1. A host binding in the environment (``design_scope.current``) wins: the bound requirement's tree, in the
       binding's workspace (``open_store``). ``requirement`` naming anything else is refused
       (``REQUIREMENT_HOST_OWNED``).
    2. No binding. The workspace is ``workspace``, else the nearest of the current directory and its ancestors
       holding ``.os-optics/current.json``, ``.os-optics/VERSION`` or ``.os-optics/designs/``, else the current
       directory (``design_scope.unbound_workspace``). Then, in this order:

       * ``requirement`` given: that registered requirement's tree (an id; ``REQUIREMENT_NOT_FOUND`` otherwise), or
         with None the workspace-wide tree ``<workspace>/.os-optics/`` of earlier kits;
       * ``current.json`` names a registered requirement: its tree, ``store.solution`` its current solution;
       * the workspace-wide tree holds at least one node: that tree, as before requirements (nothing is moved);
       * ``create="requirement"`` (``node commit``, ``node solution start``): a requirement is registered (named
         from ``name``, else the workspace folder; an empty statement), made current, and its tree created;
         ``store.created`` then holds ``{"id", "name", "created": True}``;
       * otherwise the workspace-wide tree: ``TREE_NOT_FOUND`` when there is none (a read), created with ``create``
         true (``node layout``).

    ``store.current``: the tree is the workspace's current requirement (no binding). ``empty``: a registered
    requirement without a tree yet is returned as an empty store instead of ``TREE_NOT_FOUND`` (``open_store``)."""
    design_scope.guard_delivery("tree", workspace=workspace, requirement=requirement)
    return _open_tree(workspace, create=create, requirement=requirement, name=name, empty=empty)


def _chosen(folder: Path) -> dict | None:
    chosen = design_scope.read_current(folder)
    if chosen is None and design_scope.current_path(folder).is_file():
        # the pointer is there and chose nothing: read it once more under the lock its writers hold, so a
        # replacement going on at this moment is never taken for "no current requirement" (a stale pointer still
        # chooses nothing)
        with contextlib.suppress(wc.WorkflowError, OSError):
            with design_scope.current_lock(folder, wait_s=5.0):
                chosen = design_scope.read_current(folder)
    return chosen


def locate(workspace: str | os.PathLike | None = None, requirement: Any = _FROM_ENV) -> "TreeStore":
    """The paths of the tree that ``open_tree`` would use. Nothing has to exist there, nothing is created, and a
    requirement other than the bound one is no error: this only says where to look for a delivery."""
    binding = design_scope.current()
    if binding is not None:
        folder = Path(workspace) if workspace is not None else binding.workspace or Path.cwd()
        return TreeStore._resolved(folder, design=binding.design if requirement is _FROM_ENV else requirement)
    folder = design_scope.unbound_workspace(workspace)
    if requirement is _FROM_ENV:
        requirement = (_chosen(folder) or {}).get("requirement")
    return TreeStore._resolved(folder, design=requirement)


def _open_tree(workspace: str | os.PathLike | None = None, *, create: bool | str = False,
               requirement: Any = _FROM_ENV, name: str | None = None, empty: bool = False) -> "TreeStore":
    """Resolve the store for an authorized tree operation or for the delivery broker to check its ledger."""
    design_scope.guard_review()
    binding = design_scope.current()
    if binding is not None:
        if requirement is not _FROM_ENV and requirement != binding.design:
            raise wc.WorkflowError(
                "REQUIREMENT_HOST_OWNED", f"--requirement {requirement or 'none'}: this process is bound to requirement "
                f"{binding.design} by its host ({design_scope.DESIGN_ENV}); leave --requirement out, or switch with the "
                "host's `requirement` tool (action continue)", requirement=binding.design,
                variable=design_scope.DESIGN_ENV)
        return _open_store(workspace, create=bool(create), empty=empty)
    folder = design_scope.unbound_workspace(workspace)
    chosen = _chosen(folder)
    if requirement is not _FROM_ENV:
        if requirement is None:
            return _open_store(folder, create=bool(create), design=None, empty=empty)
        if not (isinstance(requirement, str) and design_scope.DESIGN_ID.fullmatch(requirement)
                and design_scope.read_design(folder, requirement) is not None):
            raise design_scope.requirement_not_found(folder, requirement)
        store = _open_store(folder, create=bool(create), design=requirement, empty=empty)
        if chosen is not None and chosen["requirement"] == requirement:
            store.solution, store.current = chosen["solution"], True
        return store
    if chosen is None:
        wide = TreeStore._resolved(folder)
        if wide.version_path.is_file() and wide.node_ids():
            return _open_store(folder, create=bool(create), design=None, empty=empty)
        if create != "requirement":
            if not create and not wide.version_path.is_file():
                known = design_scope.list_designs(folder)
                if known:
                    raise wc.WorkflowError(
                        "TREE_NOT_FOUND", f"{folder.as_posix()} has {len(known)} requirement(s) and no current one: "
                        "choose one with 'os-optics-kit requirement use ID' ('os-optics-kit requirement list' shows "
                        "them), or pass --requirement ID", workspace=folder.as_posix(),
                        requirements=[{"id": doc["id"], "name": design_scope.requirement_name(doc)}
                                      for doc in known][:50])
            return _open_store(folder, create=bool(create), design=None, empty=empty)
        created = None
        with design_scope.current_lock(folder):
            chosen = design_scope.read_current(folder)  # another writer may have started one meanwhile
            if chosen is None:
                record = design_scope.create_requirement(folder, name=design_scope.default_name(name or folder.name))
                chosen = design_scope.write_current(folder, record["id"], None)
                created = {"id": record["id"], "name": record["name"], "created": True}
        store = _open_store(folder, create=True, design=chosen["requirement"])
        store.solution, store.current, store.created = chosen["solution"], True, created
        return store
    store = _open_store(folder, create=bool(create), design=chosen["requirement"], empty=empty)
    store.solution, store.current = chosen["solution"], True
    return store


def _ancestor_walk() -> Path:
    here = Path.cwd()
    return next((folder for folder in (here, *here.parents) if (folder / STORE_DIR / "VERSION").is_file()), here)


def _last_newline(handle: Any, size: int) -> int:
    """The offset just past the last newline of an open file (0 when it holds none)."""
    end = size
    while end > 0:
        start = max(0, end - _READ_CHUNK)
        handle.seek(start)
        chunk = handle.read(end - start)
        cut = chunk.rfind(b"\n")
        if cut >= 0:
            return start + cut + 1
        end = start
    return 0


def provenance_actor(environ: Any = None) -> dict | None:
    """The host-attested writer of a commit (``team.store.actor``) with the fields a provenance record keeps, or None
    when the host attests no session."""
    from ..team import store as team_store

    found = team_store.actor(environ)
    return {key: found[key] for key in PROVENANCE_ACTOR if key in found} if found else None


def provenance_problem(record: Any) -> str | None:
    """The first field of a provenance record that breaks its shape (None when it holds)."""
    if not isinstance(record, dict) or record.get("v") != PROVENANCE_VERSION:
        return "v"
    if not (isinstance(record.get("node"), str) and HEX64.fullmatch(record["node"])):
        return "node"
    if record.get("branch") is not None and branch_problem(record["branch"]) is not None:
        return "branch"
    actor = record.get("actor")
    if actor is not None and not (isinstance(actor, dict) and isinstance(actor.get("session"), str)
                                  and all(isinstance(actor.get(k), str) for k in actor if k in PROVENANCE_ACTOR)):
        return "actor"
    if record.get("run") is not None and not isinstance(record["run"], str):
        return "run"
    if not isinstance(record.get("at"), str):
        return "at"
    if record.get("auto") is not None and not isinstance(record["auto"], bool):
        return "auto"
    if record.get("kind") is not None and not isinstance(record["kind"], str):
        return "kind"
    return None


def read_provenance_file(path: str | os.PathLike) -> dict[str, list[dict]]:
    """``{node_id: [record, ...]}`` of a provenance file (``TreeStore.read_provenance``), bounded by
    ``MAX_PROVENANCE_BYTES``; never raises for a missing or unreadable file. A record keeps ``v``, ``node``,
    ``branch``, ``run``, ``at`` and ``actor``, and ``auto`` and ``kind`` when it carries them (an automatic commit)."""
    try:
        with sharing_retry(lambda: open(path, "rb")) as handle:
            size = os.fstat(handle.fileno()).st_size
            if size > MAX_PROVENANCE_BYTES:
                return {}
            # the size it has now, not the bound: a read of the bound reserves that much memory on every call (64 MiB
            # a commit, a MemoryError with a few writers at once); lines appended meanwhile are the next read's
            data = handle.read(size)
    except OSError:
        return {}
    out: dict[str, list[dict]] = {}
    for raw in data.split(b"\n")[:-1]:  # the part after the last newline is unfinished
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if provenance_problem(record) is None:
            keep = {key: record.get(key) for key in ("v", "node", "branch", "run", "at")}
            actor = record.get("actor")
            keep["actor"] = {k: actor[k] for k in PROVENANCE_ACTOR if k in actor} if actor else None
            if record.get("auto") is not None:  # an automatic commit (a finished run or study)
                keep["auto"] = record["auto"]
            if record.get("kind") is not None:
                keep["kind"] = record["kind"]
            out.setdefault(record["node"], []).append(keep)
    return out


# --------------------------------------------------------------------------------------------- store

class TreeStore:
    """One workspace's ``.os-optics`` store (module docstring). Methods that change refs or the journal must be
    called inside ``locked()``."""

    def __init__(self, workspace: str | os.PathLike, *, design: str | None = None):
        self._paths(workspace, design)
        design_scope.guard_delivery("tree", opened=lambda: self)

    @classmethod
    def _resolved(cls, workspace: str | os.PathLike, *, design: str | None = None) -> "TreeStore":
        """Used by the resolver itself, including while locating the ledger for the access check."""
        store = cls.__new__(cls)
        store._paths(workspace, design)
        return store

    def _paths(self, workspace: str | os.PathLike, design: str | None) -> None:
        self.workspace = Path(workspace)
        #: the design whose tree this is (``<workspace>/.os-optics/designs/<design>``), None: the workspace-wide tree
        self.design = design
        #: the branch a variant-bound process writes (``open_store`` sets it from the binding; None: no variant)
        self.variant: str | None = None
        #: outside a host: the workspace's current solution (``open_tree``, from ``current.json``; None: none yet)
        self.solution: str | None = None
        #: outside a host: whether this tree is the workspace's current requirement (``open_tree``)
        self.current = False
        #: the requirement ``open_tree`` registered for this call (``{"id", "name", "created": True}``), else None
        self.created: dict | None = None
        self.root = design_scope.design_dir(self.workspace, design) if design else self.workspace / STORE_DIR
        self.version_path = self.root / "VERSION"
        self.lock_path = self.root / "lock"
        self.objects = self.root / "objects"
        self.nodes = self.root / "nodes"
        self.refs = self.root / "refs"
        self.heads = self.refs / "heads"
        self.head_path = self.refs / "HEAD"
        self.artifacts = self.root / "artifacts"
        self.events_path = self.root / EVENTS_FILE
        self.provenance_path = self.root / PROVENANCE_FILE
        self.solutions_dir = self.root / SOLUTIONS_DIR
        self.marks_path = self.root / MARKS_FILE
        self.segments = self.root / "events"
        self.tmp = self.root / "tmp"
        self.intent_path = self.tmp / INTENT_FILE
        self._node_cache: dict[str, dict] = {}

    # ----------------------------------------------------------------------------------------- paths

    def rel(self, path: Path) -> str:
        """``path`` relative to the workspace, POSIX (for error details)."""
        try:
            return Path(path).relative_to(self.workspace).as_posix()
        except ValueError:
            return Path(path).as_posix()

    def object_path(self, project_hash: str) -> Path:
        return self.objects / project_hash[:2] / f"{project_hash}.json"

    def node_path(self, node_id: str) -> Path:
        return self.nodes / f"{node_id}.json"

    def artifact_path(self, sha256: str, ext: str) -> Path:
        return self.artifacts / sha256[:2] / f"{sha256}.{ext}"

    def solution_path(self, name: str) -> Path:
        """The record file of solution ``name`` (a branch name)."""
        return self.solutions_dir / f"{check_branch(name)}.json"

    def ref_path(self, ref: str) -> Path:
        """The file of ``refs/HEAD`` or ``refs/heads/<branch>`` (checked)."""
        if ref == HEAD_REF:
            return self.head_path
        if ref.startswith("refs/heads/") and branch_problem(ref[len("refs/heads/"):]) is None:
            return self.heads / ref[len("refs/heads/"):]
        raise ValueError(f"not a ref name: {ref!r}")

    def command(self, words: str) -> str:
        """``os-optics-kit node <words>`` with the options that make it use this tree from the current directory (none
        inside a host, whose binding chooses it)."""
        here = None
        with contextlib.suppress(wc.WorkflowError, OSError):  # an unreadable binding, a deleted current directory
            if design_scope.current() is not None:
                return f"os-optics-kit node {words}"
            here = design_scope.unbound_workspace().resolve()
        where, workspace = "", self.workspace.resolve()
        if here != workspace:
            text = workspace.as_posix()
            where = f" --workspace {text}" if re.fullmatch(r"[\w./:-]+", text) else f' --workspace "{text}"'
        return f"os-optics-kit node {words}{where} --requirement {self.design or 'none'}"

    # ----------------------------------------------------------------------------------------- init / version

    def make_dirs(self) -> None:
        for folder in (self.root, self.objects, self.nodes, self.heads, self.artifacts, self.segments, self.tmp):
            folder.mkdir(parents=True, exist_ok=True)

    def init(self) -> None:
        """Create the layout and VERSION (idempotent; safe under concurrent inits: VERSION is published no-clobber and
        an existing one is validated). No ``refs/HEAD`` is written: the first commit writes it, naming its solution
        (``settle_head``; module docstring). An existing HEAD is kept."""
        self.make_dirs()
        if not self.version_path.is_file():
            self.publish(self.version_path, VERSION_TEXT.encode(), lambda data: True)
        self.check_version()

    def settle_head(self, branch: str, node_id: str, *, move: bool = True) -> int | None:
        """Make HEAD name an existing solution after a commit to ``branch`` (which exists now, at ``node_id``); under
        the lock. No HEAD: it is written, naming ``branch``, without a journal event. A HEAD naming a branch that
        does not exist and that no solution record names: moved to ``branch`` by a ``head`` transaction (its seq is
        returned), unless ``move`` is false (the commit of a process a host bound to its own solution: the tree's
        HEAD is the line the conversations without a solution of their own commit to, and stays theirs). Any other
        HEAD is left alone: an existing branch, a detached HEAD, and a started solution that has no node yet
        (``point_head``)."""
        value = self.read_head()
        target = f"ref: refs/heads/{branch}"
        if value is None:
            self.publish(self.head_path, f"{target}\n".encode(), lambda data: not ref_value_problem(
                data.decode("ascii", errors="replace"), head=True))
            return None
        if move and value.startswith("ref: refs/heads/") and value != target:
            named = value[len("ref: refs/heads/"):]
            if self.read_ref(named) is None and not self.started(named):
                return self.transaction(HEAD_REF, value, target, {
                    "type": "head", "old": value, "new": target, "node_id": node_id,
                    "project_hash": self.project_hash(node_id)})
        return None

    def started(self, branch: str) -> bool:
        """Whether a valid solution record names ``branch`` (a solution exists from its start, before its first
        node)."""
        from . import solutions as sol

        return sol.read_solution(self, branch) is not None

    def point_head(self, branch: str) -> bool:
        """Make HEAD name the started solution ``branch`` (``ref: refs/heads/<branch>``), which may have no node
        yet; under the lock. Whether HEAD changed. Written durably and, like a tree's first HEAD, without a journal
        event: a ``head`` event names the node HEAD moved to, and a solution that was only started has none. The
        commit that gives the solution its first node finds HEAD on it already."""
        value = f"ref: refs/heads/{check_branch(branch)}"
        if self.read_head() == value:
            return False
        self._write_ref(HEAD_REF, value)
        return True

    def check_version(self) -> None:
        path = self.rel(self.version_path)
        data = self._read(self.version_path) or b""
        try:
            doc = json.loads(data)
        except (UnicodeDecodeError, ValueError):
            way_out = (f"'{self.command('verify --repair')}' writes it again (it has one possible content) and keeps the "
                       "damaged file beside it" if version_damaged(data) else
                       "it states another schema or version, so nothing replaces it: use the kit that wrote it")
            raise corrupt("version", path, VERSION_TEXT.strip(), shown(data), f"{path} is corrupt: it holds "
                          f"{shown(data)}; {way_out}") from None
        if not isinstance(doc, dict) or doc.get("schema") != TREE_SCHEMA:
            raise corrupt("version", path, f"schema {TREE_SCHEMA}",
                          doc.get("schema") if isinstance(doc, dict) else type(doc).__name__)
        if doc.get("schema_version") != SCHEMA_VERSION:
            raise wc.WorkflowError(
                "TREE_VERSION_UNSUPPORTED", f"{path} declares schema_version {doc.get('schema_version')!r}; this kit "
                f"reads schema_version {SCHEMA_VERSION}", found=doc.get("schema_version"), supported=[SCHEMA_VERSION])

    # ----------------------------------------------------------------------------------------- files

    @staticmethod
    def _read(path: Path) -> bytes | None:
        """The bytes of ``path`` or None when it does not exist (retried while Windows holds it for a moment)."""
        try:
            return sharing_retry(Path(path).read_bytes)
        except (FileNotFoundError, NotADirectoryError):
            return None

    def publish(self, final: Path, data: bytes, validate: Callable[[bytes], bool]) -> dict:
        """Publish immutable ``data`` at ``final`` without clobbering (module docstring). Returns ``{"created",
        "repaired", "data"}``: ``data`` is the bytes now stored (an existing valid file is kept as it is). A staging
        file or an existing file removed meanwhile (a concurrent gc with zero grace) is staged again."""
        final = Path(final)
        final.parent.mkdir(parents=True, exist_ok=True)
        self.tmp.mkdir(parents=True, exist_ok=True)
        for _attempt in range(PUBLISH_ATTEMPTS):
            tmp = self.tmp / f"{os.getpid()}-{uuid.uuid4().hex[:12]}.tmp"
            try:
                with open(tmp, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                if self._place(tmp, final, validate):
                    wc.sync_directory(final.parent)
                    return {"created": True, "repaired": False, "data": data}
                existing = self._read(final)
                if existing is None:
                    continue  # removed since the move was refused: publish again
                if validate(existing):
                    with contextlib.suppress(OSError):
                        os.utime(final)  # freshen: gc's grace counts from the last use
                    return {"created": False, "repaired": False, "data": existing}
                sharing_retry(lambda: os.replace(tmp, final))  # the stored file is corrupt: ours is right
                wc.sync_directory(final.parent)
                return {"created": False, "repaired": True, "data": data}
            except FileNotFoundError:
                if tmp.exists() or not final.parent.is_dir():
                    raise
                # the staging file was removed by a concurrent gc: stage it again
            finally:
                with contextlib.suppress(OSError):
                    tmp.unlink(missing_ok=True)
        raise wc.WorkflowError("TREE_PUBLISH_FAILED", f"{self.rel(final)} could not be published: its staging file "
                               f"was removed {PUBLISH_ATTEMPTS} times (a gc with --grace 0 running in a loop?)",
                               path=self.rel(final))

    def _place(self, tmp: Path, final: Path, validate: Callable[[bytes], bool]) -> bool:
        """Move ``tmp`` to ``final`` unless ``final`` exists: True when ``tmp`` was placed."""
        if os.name == "nt":
            try:
                sharing_retry(lambda: os.rename(tmp, final))  # no-clobber on Windows
                return True
            except FileExistsError:
                return False
        try:
            os.link(tmp, final)
            return True
        except FileExistsError:
            return False
        except FileNotFoundError:  # the staging file is gone (publish stages it again)
            raise
        except OSError:  # a file system without hard links: accept a valid file, else replace atomically
            existing = self._read(final)
            if existing is not None and validate(existing):
                return False
            sharing_retry(lambda: os.replace(tmp, final))
            return True

    def write_bytes(self, path: Path, data: bytes) -> None:
        """Replace ``path`` with ``data`` atomically (a temporary file beside it, then ``os.replace``)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}-{uuid.uuid4().hex[:12]}.tmp")
        try:
            with open(tmp, "wb") as handle:
                handle.write(data)
            sharing_retry(lambda: os.replace(tmp, path))
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)

    # ----------------------------------------------------------------------------------------- nodes / blobs

    def has_node(self, node_id: str) -> bool:
        return bool(HEX64.fullmatch(node_id)) and self.node_path(node_id).is_file()

    def read_node(self, node_id: str) -> dict:
        """The validated node document (``TREE_OBJECT_MISSING`` / ``TREE_OBJECT_CORRUPT``); cached per store."""
        cached = self._node_cache.get(node_id)
        if cached is not None:
            return cached
        path = self.node_path(node_id)
        data = self._read(path)
        if data is None:
            raise missing("node", self.rel(path))
        problem = node_problem(data, node_id)
        if problem is not None:
            raise corrupt("node", self.rel(path), *problem)
        doc = json.loads(data.decode("utf-8"))
        self._node_cache[node_id] = doc
        return doc

    def project_hash(self, node_id: str) -> str:
        """The Project hash of a stored node. A ``ref`` or ``head`` event records it, as a ``commit`` event does, so
        the event still says which Project the ref moved to after the node is collected."""
        return self.read_node(node_id)["identity"]["project"]["hash"]

    def node_ids(self) -> list[str]:
        """Every stored node id (sorted)."""
        try:
            names = os.listdir(self.nodes)
        except (FileNotFoundError, NotADirectoryError):
            return []
        return sorted(name[:-5] for name in names if name.endswith(".json") and HEX64.fullmatch(name[:-5]))

    def read_blob(self, kind: str, path: Path, sha256: str, size: int | None) -> bytes:
        """Bytes of an object or artifact file, checked against its sha256 and size (engine-free)."""
        data = self._read(path)
        if data is None:
            raise missing(kind, self.rel(path))
        actual = wc.sha256_bytes(data)
        if actual != sha256:
            raise corrupt(kind, self.rel(path), f"sha256 {sha256}", f"sha256 {actual}")
        if size is not None and len(data) != size:
            raise corrupt(kind, self.rel(path), f"{size} bytes", f"{len(data)} bytes")
        return data

    def read_object(self, project: dict) -> bytes:
        """The object bytes of a node's ``identity.project`` (sha256 and size checked, engine-free)."""
        return self.read_blob("object", self.object_path(project["hash"]), project["sha256"], project.get("size"))

    def read_artifact(self, ref: dict) -> bytes:
        return self.read_blob("artifact", self.artifact_path(ref["sha256"], ref["ext"]), ref["sha256"], ref.get("size"))

    # ----------------------------------------------------------------------------------------- refs

    def _read_ref_text(self, path: Path, expected: str | None = None) -> str | None:
        """The text of a ref file, None when there is none. ``expected``: refuse a damaged one, saying so."""
        data = self._read(path)
        if data is None:
            return None
        text = data.decode("ascii", errors="replace")
        if expected and ref_value_problem(text, head=path == self.head_path):
            found = shown(data)
            raise corrupt("ref", self.rel(path), expected, found, f"{self.rel(path)} is corrupt: it holds {found} "
                          f"instead of {expected}; '{self.command('verify --repair')}' restores it from the stored "
                          "nodes and events where they leave one possible content, and keeps the damaged file beside it")
        return text

    def read_ref(self, branch: str) -> str | None:
        """The node id a branch points to, or None when the branch does not exist."""
        text = self._read_ref_text(self.heads / check_branch(branch), "64 lowercase hex characters and LF")
        return None if text is None else text[:-1]

    def read_head(self) -> str | None:
        """Raw HEAD value without its newline (``ref: refs/heads/<branch>`` or a node id), None when absent."""
        text = self._read_ref_text(self.head_path, "'ref: refs/heads/<branch>' or a node id, and LF")
        return None if text is None else text[:-1]

    def ref_damaged(self, ref: str) -> bool:
        """Whether the file of ``ref`` is there and holds no value a ref can have."""
        text = self._read_ref_text(self.ref_path(ref))
        return text is not None and ref_value_problem(text, head=ref == HEAD_REF)

    def ref_names(self) -> list[str]:
        """``refs/heads/<branch>`` of every branch file, readable or not (sorted), then ``refs/HEAD``."""
        try:
            names = os.listdir(self.heads)
        except (FileNotFoundError, NotADirectoryError):
            names = []
        return [*(f"refs/heads/{name}" for name in sorted(names) if branch_problem(name) is None), HEAD_REF]

    def set_aside(self, path: Path) -> str:
        """Keep the bytes of the damaged file ``path`` beside it as ``<name>~damaged`` (``~damaged-2``, ... when that
        holds other bytes); under the lock, before ``path`` is replaced. Returns the workspace-relative path."""
        data = self._read(path) or b""
        for number in itertools.count(1):
            kept = path.with_name(f"{path.name}~damaged" + (f"-{number}" if number > 1 else ""))
            there = self._read(kept)
            if there is None:
                self.publish(kept, data, lambda _data: True)
            if there is None or there == data:
                break
        return self.rel(kept)

    def head(self) -> tuple[str | None, str | None]:
        """``(branch, node_id)`` of HEAD: symbolic -> (branch, its head or None when unborn); detached -> (None,
        id); absent -> (None, None)."""
        value = self.read_head()
        if value is None:
            return None, None
        if value.startswith("ref: refs/heads/"):
            branch = value[len("ref: refs/heads/"):]
            return branch, self.read_ref(branch)
        return None, value

    def branches(self) -> dict[str, str]:
        """``{branch: node_id}`` of every branch (sorted)."""
        try:
            names = os.listdir(self.heads)
        except (FileNotFoundError, NotADirectoryError):
            return {}
        out = {}
        for name in sorted(names):
            if branch_problem(name) is None:
                node_id = self.read_ref(name)
                if node_id is not None:
                    out[name] = node_id
        return out

    def raw_ref(self, ref: str) -> str | None:
        """The value of a ref file without its newline, unvalidated (recovery compares it with an intent)."""
        text = self._read_ref_text(self.ref_path(ref))
        return None if text is None else text.rstrip("\n")

    def _write_ref(self, ref: str, value: str | None) -> None:
        path = self.ref_path(ref)
        if value is None:
            sharing_retry(lambda: path.unlink(missing_ok=True))
            wc.sync_directory(path.parent)
            return
        wc.write_text_atomic(path, f"{value}\n", durable=True)

    # ----------------------------------------------------------------------------------------- lock

    @contextlib.contextmanager
    def locked(self, wait_s: float | None = None, *, recover: bool = True) -> Iterator[dict]:
        """Hold the workspace lock; runs ``recover`` first and yields what it did (``{}`` when nothing). ``recover``
        false: a repair, which looks at what a stopped writer left and calls ``recover`` itself."""
        lock_file = self.rel(self.lock_path)

        def unavailable(exc: OSError) -> wc.WorkflowError:
            return wc.WorkflowError(
                "TREE_LOCK_UNAVAILABLE", f"{lock_file} cannot be locked ({exc.strerror or exc}): the file system of "
                "the workspace does not support file locks; use a workspace on a local disk",
                workspace=self.workspace.as_posix(), path=lock_file)

        try:
            fd = open_lock(self.lock_path)
        except WriteDenied as exc:  # a read-only sandbox or folder: refused at once (readers take no lock)
            raise wc.write_denied(self.lock_path, exc) from None
        except PermissionError as exc:  # a Windows sharing violation that outlasted its retries
            raise wc.write_denied(self.lock_path, exc, sure=False) from None
        except OSError as exc:
            raise unavailable(exc) from None
        try:
            budget = TREE_LOCK_WAIT_S if wait_s is None else float(wait_s)
            deadline = time.monotonic() + budget
            while True:
                try:
                    try_lock(fd)
                    break
                except (BlockingIOError, PermissionError):  # held (flock: EWOULDBLOCK; msvcrt: EACCES)
                    if time.monotonic() >= deadline:
                        raise wc.WorkflowError(
                            "TREE_LOCK_BUSY", f"another process held {lock_file} for more than {budget:g} s; try "
                            "again", workspace=self.workspace.as_posix(), wait_s=budget) from None
                    time.sleep(0.01)
                except OSError as exc:  # ENOLCK, ENOSYS, ENOTSUP, ...: the file system cannot lock
                    raise unavailable(exc) from None
            try:
                yield self.recover() if recover else {}
            finally:
                with contextlib.suppress(OSError):
                    unlock(fd)
        finally:
            os.close(fd)

    # ----------------------------------------------------------------------------------------- journal

    def _tail(self, path: Path) -> tuple[bytes, int] | None:
        """``(last complete line without its newline, offset just past it)`` of a journal file, None when it holds
        no complete line (or does not exist). An unfinished last line is ignored."""
        try:
            handle = sharing_retry(lambda: open(path, "rb"))
        except (FileNotFoundError, NotADirectoryError):
            return None
        with handle:
            end = handle.seek(0, os.SEEK_END)
            pos, buf = end, b""
            while pos > 0:
                step = min(_READ_CHUNK, pos)
                pos -= step
                handle.seek(pos)
                buf = handle.read(step) + buf
                cut = buf.rfind(b"\n")
                if cut >= 0 and (buf.rfind(b"\n", 0, cut) >= 0 or pos == 0):
                    break
            cut = buf.rfind(b"\n")
            if cut < 0:
                return None
            start = buf.rfind(b"\n", 0, cut) + 1
            return buf[start:cut], pos + cut + 1

    def _segment_files(self) -> list[tuple[int, Path]]:
        """``[(first seq, path)]`` of the rotated segments, in seq order."""
        try:
            names = os.listdir(self.segments)
        except (FileNotFoundError, NotADirectoryError):
            return []
        found = [(int(m.group(1)), self.segments / name) for name in names if (m := _SEGMENT.fullmatch(name))]
        return sorted(found)

    def _seq_of(self, line: bytes, path: Path) -> int:
        try:
            event = json.loads(line.decode("utf-8"))
            seq = event["seq"]
        except (UnicodeDecodeError, ValueError, TypeError, KeyError):
            raise corrupt("event", self.rel(path), "a JSON event with an integer seq", line[:80].decode(
                "utf-8", errors="replace")) from None
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise corrupt("event", self.rel(path), "an integer seq", repr(seq))
        return seq

    def last_seq(self) -> int:
        """Seq of the last complete event (``events.jsonl``, else the newest segment), 0 when there is none."""
        tail = self._tail(self.events_path)
        if tail is not None:
            return self._seq_of(tail[0], self.events_path)
        segments = self._segment_files()
        if segments:
            tail = self._tail(segments[-1][1])
            if tail is not None:
                return self._seq_of(tail[0], segments[-1][1])
        return 0

    def _rotate(self, extra: int) -> None:
        try:
            size = self.events_path.stat().st_size
        except FileNotFoundError:
            return
        if size == 0 or size + extra <= rotate_limit():
            return
        with sharing_retry(lambda: open(self.events_path, "rb")) as handle:
            first_line = handle.readline()
        first = self._seq_of(first_line.rstrip(b"\n"), self.events_path)
        self.segments.mkdir(parents=True, exist_ok=True)
        target = self.segments / f"{first:020d}.jsonl"
        sharing_retry(lambda: os.replace(self.events_path, target))
        wc.sync_directory(self.segments)
        wc.sync_directory(self.root)
        crash_point("after-rotate")

    def _append(self, event: dict) -> None:
        line = (wc.canonical_json(event) + "\n").encode("utf-8")
        self._rotate(len(line))
        created = not self.events_path.exists()
        with sharing_retry(lambda: open(self.events_path, "ab")) as handle:
            if os.environ.get(CRASH_ENV) == "mid-event":
                handle.write(line[: len(line) // 2])
                handle.flush()
                os._exit(CRASH_EXIT)
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
        if created:
            wc.sync_directory(self.root)

    def event(self, seq: int, body: dict) -> dict:
        """The full event document of ``body`` (``type`` and its members) at ``seq``."""
        return {"schema": EVENT_SCHEMA, "v": EVENT_VERSION, "seq": seq, "t": timestamp(), **body}

    def append_event(self, body: dict) -> int:
        """Journal an event that changes no ref (gc, ui.layout); under the lock. Returns its seq."""
        seq = self.last_seq() + 1
        self._append(self.event(seq, body))
        return seq

    def append_provenance(self, record: dict) -> None:
        """Append one provenance record (module docstring) as one complete line; under the lock. An unfinished last
        line (an append cut short) is cut first, so the new line never joins it."""
        self._append_line(self.provenance_path, record)

    def append_mark(self, record: dict) -> None:
        """Append one mark (``solutions`` module docstring) to ``marks.jsonl`` as one complete line; under the lock,
        like a provenance record."""
        self._append_line(self.marks_path, record)

    def _append_line(self, path: Path, record: dict) -> None:
        line = (wc.canonical_json(record) + "\n").encode("utf-8")
        created = not path.exists()
        with sharing_retry(lambda: open(path, "ab+")) as handle:
            size = handle.seek(0, os.SEEK_END)
            if size:
                handle.seek(size - 1)
                if handle.read(1) != b"\n":
                    handle.truncate(_last_newline(handle, size))
                handle.seek(0, os.SEEK_END)
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
        if created:
            wc.sync_directory(self.root)

    def read_provenance(self) -> dict[str, list[dict]]:
        """``{node_id: [record, ...]}`` in file order: the provenance records that hold the documented fields (others,
        and an unfinished last line, are skipped). No file: ``{}``."""
        return read_provenance_file(self.provenance_path)

    def transaction(self, ref: str, old: str | None, new: str | None, body: dict) -> int:
        """Change ``ref`` (``refs/HEAD`` or ``refs/heads/<branch>``) from ``old`` to ``new`` and journal ``body``;
        under the lock (module docstring). Returns the event's seq."""
        self.ref_path(ref)  # checked before anything is written
        seq = self.last_seq() + 1
        event = self.event(seq, body)
        self.tmp.mkdir(parents=True, exist_ok=True)
        wc.write_text_atomic(self.intent_path, wc.canonical_json(
            {"seq": seq, "ref": ref, "old": old, "new": new, "event": event}) + "\n", durable=True)
        crash_point("after-intent")
        self._write_ref(ref, new)
        crash_point("after-ref")
        self._append(event)
        crash_point("after-event")
        sharing_retry(lambda: self.intent_path.unlink(missing_ok=True))
        return seq

    def partial_line(self) -> bool:
        """Whether ``events.jsonl`` ends in an unfinished line."""
        try:
            with sharing_retry(lambda: open(self.events_path, "rb")) as handle:
                if handle.seek(0, os.SEEK_END) == 0:
                    return False
                handle.seek(-1, os.SEEK_END)
                return handle.read(1) != b"\n"
        except FileNotFoundError:
            return False

    def _truncate_partial(self) -> None:
        if not self.partial_line():
            return
        with sharing_retry(lambda: open(self.events_path, "r+b")) as handle:
            tail = self._tail(self.events_path)
            handle.truncate(0 if tail is None else tail[1])
            handle.flush()
            os.fsync(handle.fileno())

    def pending(self) -> dict | None:
        """The ref transaction a stopped writer left unfinished: its intent record, None when there is none (no
        record, or one whose event is journaled) and ``{}`` when the record cannot be read."""
        data = self._read(self.intent_path)
        if data is None:
            return None
        try:
            intent = json.loads(data.decode("utf-8"))
            seq, ref, event = intent["seq"], intent["ref"], intent["event"]
            self.ref_path(ref)
            if not (isinstance(seq, int) and isinstance(event, dict) and event.get("seq") == seq):
                return {}
        except (UnicodeDecodeError, ValueError, TypeError, KeyError):
            return {}
        # every append happens under the lock after recovery, so a journal at or past the intent's seq already
        # holds its event; only a journal exactly one short of it can lack it
        return intent if self.last_seq() == seq - 1 else None

    def recover(self) -> dict:
        """Finish what a stopped writer left (module docstring); under the lock. Returns ``{"rolled_forward":
        seq}``, ``{"rolled_back": seq}`` or ``{}``. Refused while a ref the unfinished transaction may have changed is
        damaged."""
        recorded = self._read(self.intent_path) is not None
        intent, partial = self.pending(), self.partial_line()
        if intent is not None or partial:
            for ref in [intent["ref"]] if intent else self.ref_names():
                # refused when damaged: the intent, or the event that was lost, tells that the ref may have moved, so
                # this evidence is kept for the repair
                self.read_head() if ref == HEAD_REF else self.read_ref(ref[len("refs/heads/"):])
        self._truncate_partial()
        if not recorded:
            return {}
        done: dict = {}
        if intent:
            current = self.raw_ref(intent["ref"])
            if current == intent.get("new"):
                self._append(intent["event"])
                done = {"rolled_forward": intent["seq"]}
            elif current == intent.get("old"):
                done = {"rolled_back": intent["seq"]}
        sharing_retry(lambda: self.intent_path.unlink(missing_ok=True))
        wc.sync_directory(self.tmp)
        return done

    def read_events(self, after_seq: int = 0) -> list[dict]:
        """Every complete event with ``seq > after_seq``, in seq order; unknown types are skipped; a malformed
        complete line is ``TREE_OBJECT_CORRUPT`` kind ``event``. A rotation during the read is retried."""
        for _attempt in range(5):
            events: dict[int, dict] = {}
            segments = self._segment_files()
            files = [path for index, (first, path) in enumerate(segments)
                     if index + 1 >= len(segments) or segments[index + 1][0] - 1 > after_seq]
            for path in [*files, self.events_path]:
                for event in self._read_lines(path):
                    events[event["seq"]] = event
            seqs = sorted(events)
            if not seqs or seqs == list(range(seqs[0], seqs[0] + len(seqs))):
                break
        return [events[s] for s in seqs if s > after_seq and events[s].get("type") in EVENT_TYPES]

    def _read_lines(self, path: Path) -> list[dict]:
        data = self._read(path)
        if not data:
            return []
        out = []
        lines = data.split(b"\n")
        for line in lines[:-1]:  # the last piece is "" or an unfinished line
            if not line:
                continue
            try:
                event = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                event = None
            if not isinstance(event, dict) or isinstance(event.get("seq"), bool) or not isinstance(event.get("seq"),
                                                                                                    int):
                raise corrupt("event", self.rel(path), "one JSON event per line with an integer seq",
                              line[:80].decode("utf-8", errors="replace"))
            out.append(event)
        return out

    # ----------------------------------------------------------------------------------------- reachability / gc

    def closure(self, node: dict) -> tuple[str, set[str]]:
        """``(project hash, artifact sha256s)`` a node references (artifacts, resources and evidence)."""
        identity = node["identity"]
        shas = {ref["sha256"] for ref in identity.get("artifacts") or ()}
        shas |= {ref["sha256"] for ref in identity.get("resources") or ()}
        provenance = (identity.get("metrics") or {}).get("provenance") or {}
        shas |= set(provenance.get("evidence") or ())
        return identity["project"]["hash"], shas

    def tips(self) -> list[str]:
        """Node ids of every branch head and of HEAD (deduplicated, in that order)."""
        tips = list(self.branches().values())
        _branch, node_id = self.head()
        if node_id is not None:
            tips.append(node_id)
        return list(dict.fromkeys(tips))

    def ancestry(self, starts: list[str]) -> list[str]:
        """Every node reachable from ``starts`` over all parents (validated; a missing one is
        ``TREE_OBJECT_MISSING``), in visit order."""
        seen: dict[str, None] = {}
        stack = list(reversed(starts))
        while stack:
            node_id = stack.pop()
            if node_id in seen:
                continue
            node = self.read_node(node_id)
            seen[node_id] = None
            stack.extend(reversed([p for p in node["identity"].get("parents") or () if p not in seen]))
        return list(seen)

    def require_closure(self, node_id: str, *, ancestors: bool = True) -> None:
        """Under the lock, before a ref or HEAD is pointed at ``node_id``: the node, every ancestor (``ancestors``)
        and their objects, and the node's artifacts are present. ``NODE_NOT_FOUND`` for a node a concurrent gc
        removed after it was resolved; ``TREE_OBJECT_MISSING`` for a missing ancestor or blob (an interrupted gc of
        unreachable data)."""
        if not self.has_node(node_id):
            raise wc.WorkflowError("NODE_NOT_FOUND", f"node {node_id} is no longer in the design tree (removed by a "
                                   "gc after it was resolved)", node_id=node_id)
        for ancestor in self.ancestry([node_id]) if ancestors else [node_id]:
            path = self.object_path(self.read_node(ancestor)["identity"]["project"]["hash"])
            if not path.is_file():
                raise missing("object", self.rel(path))
        for ref in self.read_node(node_id)["identity"].get("artifacts") or ():
            path = self.artifact_path(ref["sha256"], ref["ext"])
            if not path.is_file():
                raise missing("artifact", self.rel(path))

    def _tolerant_ancestry(self, starts: list[str]) -> set[str]:
        """``ancestry`` that skips a missing or corrupt node instead of refusing (gc's protection of recent nodes)."""
        seen: set[str] = set()
        stack = list(starts)
        while stack:
            node_id = stack.pop()
            if node_id in seen:
                continue
            seen.add(node_id)
            try:
                parents = self.read_node(node_id)["identity"].get("parents") or ()
            except (wc.WorkflowError, KeyError, TypeError, AttributeError):
                continue
            stack.extend(p for p in parents if isinstance(p, str) and p not in seen)
        return seen

    def _files(self, folder: Path, pattern: re.Pattern) -> list[tuple[str, Path]]:
        """``[(key, path)]`` of the files under the two-character fan-out folders of ``folder`` whose name matches
        ``pattern`` (group 1 is the key)."""
        out: list[tuple[str, Path]] = []
        try:
            fans = sorted(os.listdir(folder))
        except (FileNotFoundError, NotADirectoryError):
            return out
        for fan in fans:
            try:
                names = sorted(os.listdir(folder / fan))
            except (FileNotFoundError, NotADirectoryError):
                continue
            out += [(m.group(1), folder / fan / name) for name in names if (m := pattern.fullmatch(name))]
        return out

    def pinned(self, *, entries: dict[str, os.DirEntry[str]] | None = None) -> list[str]:
        """The stored nodes gc keeps whatever the refs say (module docstring): the node each solution record starts
        from, every node that carries a mark set now, and every node that is a milestone by its provenance (somebody
        committed it on purpose and the milestone was not withdrawn: what ``node status`` and a commit's result
        report as ``marks: ["milestone"]``). A node no provenance record names is not pinned by that rule (what a
        refused or interrupted commit left stays collectable). A record or a mark naming a node that is not stored
        pins nothing (``verify`` reports it)."""
        from . import solutions as sol

        marks = sol.read_marks(self)
        named = [(record.get("from") or {}).get("node") for record in sol.read_solutions(self).values()]
        named += marks.marked_nodes()
        from ..delivery.portfolio import pins

        named += pins(self)  # Historical deliveries must remain recoverable after branches move.
        named += [node_id for node_id, records in self.read_provenance().items()
                  if not sol.is_auto(records) and sol.node_marks(marks, node_id, records)[0]]

        def stored(node_id: str) -> bool:
            # A directory scan already knows the file type on Windows and most local file systems. A writer
            # can publish without the lock, so still check a name that was absent from the scan.
            if entries is not None and node_id in entries:
                return entries[node_id].is_file()
            return self.has_node(node_id)

        return [node_id for node_id in dict.fromkeys(named) if isinstance(node_id, str) and stored(node_id)]

    def _gc_nodes(self, reachable: set[str]) -> tuple[list[str], set[str]]:
        """Off-ref nodes and the subset kept by pins. Only gc needs file types along with node ids."""
        try:
            with os.scandir(self.nodes) as entries:
                nodes = {entry.name[:-5]: entry for entry in entries
                         if entry.name.endswith(".json") and HEX64.fullmatch(entry.name[:-5])}
        except (FileNotFoundError, NotADirectoryError):
            nodes = {}
        return sorted(nodes.keys() - reachable), set(self.pinned(entries=nodes)) - reachable

    def _stray(self) -> list[Path]:
        """Staging leftovers: ``tmp/`` entries (not the intent) and ``.*.tmp`` files under ``refs/``."""
        out = []
        with contextlib.suppress(FileNotFoundError, NotADirectoryError):
            out += [self.tmp / name for name in sorted(os.listdir(self.tmp)) if name != INTENT_FILE]
        for folder in (self.refs, self.heads):
            with contextlib.suppress(FileNotFoundError, NotADirectoryError):
                out += [folder / n for n in sorted(os.listdir(folder)) if n.startswith(".") and n.endswith(".tmp")]
        return [path for path in out if path.is_file()]

    def gc(self, *, dry_run: bool = False, grace_s: float = 3600.0, lock_wait_s: float | None = None) -> dict:
        """Remove unreachable nodes, objects and artifacts and staging leftovers older than ``grace_s`` seconds
        (module docstring); ``dry_run`` only reports. A dry run in a workspace this process may not write (a read-only
        sandbox or folder: ``WRITE_DENIED``) reports without the lock and without finishing what a stopped writer
        left (``read_only`` true in its result); a real gc there is refused."""
        grace_s = float(grace_s)
        read_only = False
        with contextlib.ExitStack() as hold:
            try:
                recovered = hold.enter_context(self.locked(lock_wait_s))
            except wc.WorkflowError as exc:
                if not dry_run or exc.code != "WRITE_DENIED":
                    raise
                recovered, read_only = {}, True
            reachable = self.ancestry(self.tips())
            objects, shas = set(), set()
            for node_id in reachable:
                project_hash, used = self.closure(self.read_node(node_id))
                objects.add(project_hash)
                shas |= used
            reachable_set, reachable_counts = set(reachable), {"objects": len(objects), "artifacts": len(shas)}
            cutoff = time.time() - grace_s

            def recent(path: Path) -> bool | None:
                try:
                    # no grace: nothing is recent (a file written a moment ago may carry an mtime a little ahead of
                    # time.time() on Windows, where the two clocks differ)
                    return path.stat().st_mtime > cutoff and grace_s > 0
                except FileNotFoundError:
                    return None

            eligible: dict[str, list] = {"nodes": [], "objects": [], "artifacts": [], "tmp": []}
            kept = {"nodes": 0, "objects": 0, "artifacts": 0, "tmp": 0}
            # A pinned file stays whatever its mtime. Removal candidates still get fresh checks here
            # and just before unlink.
            unreachable, pinned = self._gc_nodes(reachable_set)
            states = {node_id: recent(self.node_path(node_id)) for node_id in unreachable if node_id not in pinned}
            # a recent unreachable node (a commit not yet referenced, or kept by grace) keeps its ancestors and
            # everything they reference: a ref may still be set to it. So does a pinned one (a solution starts from
            # it, or it carries a mark), however old
            protected = self._tolerant_ancestry([*(node_id for node_id, state in states.items() if state), *pinned])
            node_paths = {}
            for node_id in unreachable:
                state = states.get(node_id)
                if state or node_id in protected:
                    kept["nodes"] += 1
                    with contextlib.suppress(wc.WorkflowError, KeyError, TypeError):
                        project_hash, used = self.closure(self.read_node(node_id))
                        objects.add(project_hash)
                        shas |= used
                elif state is not None:
                    eligible["nodes"].append(node_id)
                    node_paths[node_id] = self.node_path(node_id)
            blob_paths: dict[str, dict[str, Path]] = {"objects": {}, "artifacts": {}}
            for kind, folder, pattern, keep in (
                    ("objects", self.objects, re.compile(r"([0-9a-f]{64})\.json"), objects),
                    ("artifacts", self.artifacts, re.compile(r"([0-9a-f]{64})\.[a-z0-9]{1,16}"), shas)):
                for key, path in self._files(folder, pattern):
                    if key in keep:
                        continue
                    state = recent(path)
                    if state:
                        kept[kind] += 1
                    elif state is not None:
                        eligible[kind].append(key)
                        blob_paths[kind][path.name] = path
            for path in self._stray():
                state = recent(path)
                if state:
                    kept["tmp"] += 1
                elif state is not None:
                    eligible["tmp"].append(path)
            removed = {"nodes": 0, "objects": 0, "artifacts": 0, "tmp": 0}
            seq = None
            if not dry_run:
                def remove(kind: str, paths: list[Path]) -> None:
                    for path in paths:
                        if recent(path) is not False:  # became recent (reused) or already gone
                            continue
                        try:
                            sharing_retry(path.unlink)
                        except FileNotFoundError:
                            continue
                        removed[kind] += 1

                remove("nodes", list(node_paths.values()))
                for node_id in node_paths:
                    self._node_cache.pop(node_id, None)
                crash_point("gc-after-nodes")
                remove("objects", list(blob_paths["objects"].values()))
                remove("artifacts", list(blob_paths["artifacts"].values()))
                remove("tmp", eligible["tmp"])
                if any(removed.values()):
                    seq = self.append_event({"type": "gc", "removed": dict(removed), "grace_s": grace_s})
        report = {"status": "COMPLETED", "dry_run": bool(dry_run), "grace_s": grace_s,
                  "reachable": {"nodes": len(reachable), **reachable_counts},
                  "eligible": {"nodes": eligible["nodes"], "objects": eligible["objects"],
                               "artifacts": eligible["artifacts"], "tmp": len(eligible["tmp"])},
                  "kept_recent": kept, "pinned": len(pinned), "removed": removed, "seq": seq,
                  "workspace": self.workspace.as_posix()}
        if recovered:
            report["recovered"] = recovered
        if read_only:
            report["read_only"] = True
        return report
