"""The viewer's read-only design-tree source (``view --tree [DIR]``, #143): the #137 store of a workspace, browsed by
the command center and opened node by node in the classic inspection page (``/audit?node=<id>``).

Read-only: the store is opened without creating anything, read with the #137 reader (``tree.store``) and never
locked or written (no recovery, no ``tmp/``); selecting a node changes only what a page shows, never a ref or HEAD.

Render sources of a node, in this order (the first that holds wins; each refusal is reported in ``render.tried``):

1. ``run``: the run directory of a live attempt that links the node (``node_id`` in its start or end record), once
   that attempt ended, while the directory holds the attempt's own run (``registry.run_binding``) and the run is the
   node's: its ``manifest.json`` is the archived ``run.manifest`` (when the node archives one) and states the node's
   Project, and its ``project.json`` is the node's object (sha256). The view is the run's computed snapshot (the
   existing ``ViewerSession`` checks: files verify, CURRENT for the node's Project); anything else falls through.
2. ``archived``: the node's hash-verified viewer artifacts, roles ``viewer_scene_json`` (the engine's scene document)
   and ``viewer_snapshot_json`` (the Kit snapshot envelope of ``/api/snapshot``, or its ``snapshot``), each stored
   plain (``.json``) or gzip-compressed (``.gz``: the artifact's ``ext``/``name`` carries the encoding); both must
   state the node's Project and one scene (``scene_content_hash``). Reads and decompression are bounded.
3. ``preview``: the node's Project (verified object and resources) written to a private temporary folder and shown
   as the labeled Project geometry preview. The folder (``os-optics-kit-view-tree-*``) names the Viewer that made
   it (``owner.json``); a Viewer that ended without removing its own (``TerminateProcess``, ``SIGKILL``) leaves it to
   the next tree Viewer to start (``sweep_previews``).

Every view is pinned to one snapshot identity (its scene and evidence are served by ``snapshot_id``); a run view is
checked again (cheap stats): the poller drops a view whose run directory or linked attempts changed (it builds
nothing), and the next request resolves the node again, a preview or archived view becoming the run once a linked
attempt ends.

Changes: a poller reads the journal (``events.jsonl`` and rotated segments) and offers ``("tree", payload)`` to the
SSE subscribers: ``{"kind": "events", "from_seq", "tree_seq", "events", "refs", "head"}``, then ``{"kind": "resync",
"reason", "tree_seq"}`` when a client must re-read ``state``/``nodes``: ``rotation`` (a segment rotated), ``gap`` (the
seqs read are not ``from_seq + 1 .. tree_seq``), ``refs`` (a ref or HEAD move made nodes reachable that no commit in
the stretch added, so ``nodes?after_seq=`` would miss them); alone, ``reset`` (the journal went back),
``unreadable`` and ``tree`` (the viewer opened the current requirement's tree in place of the one it showed:
``ScopedTrees.follow``).

Node documents are checked for the fields used here (hashes, extensions, types) before any path is built from them; a
node that breaks them is ``TREE_OBJECT_CORRUPT`` (422) and left out of ``nodes``.

Scopes (``ScopedTrees``, the routes' ``scope``/``design``/``session``/``lineage``/``store`` query): a workspace holds
the trees of its designs (``.os-optics/designs/<id>/``, ``design_scope``) beside its own workspace-wide tree, which is
unscoped history (store ``~``). ``design``: that design's tree, its whole history; ``conversation``: the nodes the
conversation (and its lineage) committed, by the provenance each commit recorded (``provenance.jsonl`` of each tree,
``tree.store``: a record whose host-attested ``actor.root`` is one of the scope's sessions; helpers share their lead's
root), from every design's tree and the history, never inferred from a Project's name or hash: a node without such a
record is unowned and in no conversation's scope; ``workspace``: every registered design's tree, then the history,
grouped and read-only. A node's summary names the conversations that committed it (``conversations``) and its
document and Inspect envelope carry its recorded commits (``provenance``: ``{"conversations", "records"}``; no
conversation: "no recorded conversation"). A node of a design's tree is named
``<node_id>@<design>`` where one parameter carries it (``/audit?node=``, ``/api/snapshot?node=``).

Requirements and solutions (``tree.solutions``, read-only): a node's summary carries ``solution``, ``ordinal``,
``label`` (the solution, a middle dot, the ordinal), ``milestone``, ``marks`` and ``auto``; the tree's state and every group of a
scope document carry ``requirement`` (``{"id", "name", "statement"}``; None: the workspace-wide tree), ``solutions``
(the ``node status`` overview's list: name, title, status, reason, from, head, nodes, milestone_count, milestones,
last, metrics, conversations, each with ``running``: the live attempts in progress that name this requirement and that
solution), ``chosen``, ``unassigned``, ``counts`` and ``running`` (attempts in progress of the requirement that no
solution takes). These are read once for every state of the tree (``TreeSource.tree_view``: the journal seq, refs,
HEAD, and the provenance, marks and solution-record files), lock-free, and never raise for a damaged file: a tree whose
records cannot be read lists its nodes without labels. A tree without solution records or marks (every tree of an
earlier kit) has derived solutions (``tree.solutions`` module docstring).

A big tree (its journal names more than ``LAZY_NODES`` nodes; every finished run is a node) is opened without reading
every node file first: which nodes its refs reach is read from the commit events (each names its node's parents), and
a background reader then reads and checks every reachable node file, newest first. Until a node's file was read, its
summary comes from its commit event (the message's first line, the time, the Project hash; no metrics, no artifact
roles) and says ``"pending": true``; the node itself (``node/<id>``, its views, its artifacts) is always read and
checked when asked for. When the reader is done the tree's state says ``"pending_nodes": 0``, a node file found
missing or damaged is reported in ``problems`` and left out as in a small tree, the scope documents' fingerprint moves
and the stream sends ``{"kind": "resync", "reason": "checked"}``, so a page reads the complete summaries once. A small
tree is read whole when it is opened, as before. Nothing here replaces ``node verify``, which checks every Project and
artifact against its hash.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import socket
import stat
import tempfile
import threading
import time
from typing import Any, Callable
import zlib

from .. import _tempdir
from .. import design_scope
from .. import workflow_common as wc
from ..interop import json_safe
from ..tree import solutions as sol
from ..tree import store as st
from .snapshot import BuiltSnapshot, SnapshotError, TargetSpec
from .watcher import ViewerSession, ViewerState

TREE_STATE_SCHEMA = "os-optics-kit.viewer.tree.state"
TREE_NODE_SCHEMA = "os-optics-kit.viewer.tree.node"
TREE_NODES_SCHEMA = "os-optics-kit.viewer.tree.nodes"
TREE_SCHEMA_VERSION = 1
SCENE_ROLE = "viewer_scene_json"
SNAPSHOT_ROLE = "viewer_snapshot_json"
RUN_MANIFEST_ROLE = "run.manifest"
#: Largest stored artifact read (served or decoded), and largest decoded (gunzipped) viewer document.
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_DECODED_BYTES = 128 * 1024 * 1024
#: Largest run-directory file hashed to match a run (manifest.json, project.json).
MAX_RUN_FILE_BYTES = 32 * 1024 * 1024
#: Node views kept open: a soft limit (least recently used closed first, never one an open page follows).
NODE_VIEWS = 4
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
POLL_S = 0.2
#: Run views are checked against their directory at most this often by the poller.
CHECK_S = 1.0
_CHUNK = 1024 * 1024
#: Provenance records of a node a document carries (the newest).
PROVENANCE_RECORDS = 20
#: Attempts in progress listed on one solution (``running``), and solutions added for attempts that name one the tree
#: does not hold yet (a run of a solution before its first node).
MAX_RUNNING = 50
MAX_PROVISIONAL = 20
#: The longest requirement name a document carries (a registration's own limit is shorter; a title of an earlier
#: registration may not be).
REQUIREMENT_NAME_MAX = 300
#: The temporary folder of a tree's previews (``_preview_folder``), the record in it of the Viewer that made it, and
#: how long a folder of an older Kit (which names no Viewer) stays unchanged before a later Viewer removes it.
PREVIEW_PREFIX = "os-optics-kit-view-tree-"
PREVIEW_OWNER = "owner.json"
LEGACY_PREVIEW_AGE_S = 7 * 24 * 3600
#: The attempts in progress are read from the live hub at most this often.
RUNNING_TTL_S = 1.0
#: A tree whose journal names more nodes than this is opened from its commit events; its node files are read in the
#: background (module docstring). Up to this many, every reachable node file is read when the tree is opened.
LAZY_NODES = 400
#: Nodes a commit adds to such a tree that are read at once (more than this arriving together: the background reader).
LAZY_EAGER = 64
#: What the first overview of such a tree may read for its solutions' newest metrics before the background reader is
#: done: each solution's newest node and this many before it, and no more than this many nodes in all.
LAZY_TIP_DEPTH = 3
LAZY_TIP_NODES = 96
#: What a node reads as when the tree's records give it no label (a node nothing names is a milestone). ``note``: what
#: was said when the node was marked (``mark_notes``).
NO_LABEL: dict[str, Any] = {"solution": None, "ordinal": None, "label": None, "milestone": True,
                            "marks": ["milestone"], "auto": False, "note": None}
#: An artifact's stored extension (the #137 store's rule).
_EXT = re.compile(r"[a-z0-9]{1,16}")
#: One archived decode at a time (each may hold up to MAX_DECODED_BYTES).
_DECODE_LOCK = threading.Lock()


class TreeSourceError(Exception):
    """A refused tree request: ``code``, an HTTP ``status`` and JSON-safe details."""

    def __init__(self, code: str, message: str, status: int = 404, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return json_safe({"code": self.code, "message": str(self), **self.details})


def valid_node_id(value: Any) -> bool:
    return isinstance(value, str) and bool(st.HEX64.fullmatch(value))


def _size_ok(value: Any) -> bool:
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0)


def _optional(value: Any, kind: type | tuple[type, ...]) -> bool:
    return value is None or isinstance(value, kind)


def node_shape_problem(node: Any) -> str | None:
    """The first field of a node document that this source cannot use as the #137 contract states it (None when
    every field read here holds): hex hashes before any path is built from them, artifact extensions, list and object
    types, artifact roles (the store's role rule: they reach a response header). Extra fields are allowed."""
    identity = node.get("identity") if isinstance(node, dict) else None
    if not isinstance(identity, dict):
        return "identity"
    if not _optional(node.get("recorded"), dict):
        return "recorded"
    project = identity.get("project")
    if not (isinstance(project, dict) and valid_node_id(project.get("hash")) and valid_node_id(project.get("sha256"))
            and _size_ok(project.get("size"))):
        return "identity.project"
    parents = identity.get("parents")
    if not (_optional(parents, list) and all(valid_node_id(p) for p in parents or ())):
        return "identity.parents"
    edit = identity.get("edit")
    if not (_optional(edit, dict) and _optional((edit or {}).get("message"), str)
            and _optional((edit or {}).get("changes"), list)):
        return "identity.edit"
    if not _optional(identity.get("metrics"), dict):
        return "identity.metrics"
    artifacts = identity.get("artifacts")
    if not _optional(artifacts, list):
        return "identity.artifacts"
    for ref in artifacts or ():
        if not (isinstance(ref, dict) and valid_node_id(ref.get("sha256")) and isinstance(ref.get("ext"), str)
                and _EXT.fullmatch(ref["ext"]) and st.role_valid(ref.get("role")) and _optional(ref.get("name"), str)
                and _size_ok(ref.get("size"))):
            return "identity.artifacts"
    resources = identity.get("resources")
    if not _optional(resources, list):
        return "identity.resources"
    for ref in resources or ():
        if not (isinstance(ref, dict) and valid_node_id(ref.get("sha256")) and isinstance(ref.get("path"), str)
                and _size_ok(ref.get("size"))):
            return "identity.resources"
    return None


def _offer(sub: queue.Queue[Any], item: Any) -> None:
    """Put without waiting; a full queue drops its oldest item first (the client sees the seq jump and resyncs)."""
    while True:
        try:
            sub.put_nowait(item)
            return
        except queue.Full:
            try:
                sub.get_nowait()
            except queue.Empty:
                pass


def bounded_read(path: Path, *, limit: int, sha256: str | None = None, size: int | None = None) -> bytes:
    """The bytes of ``path``, refused past ``limit`` (``ARTIFACT_TOO_LARGE``, 413) and checked against ``size`` and
    ``sha256`` when given (``ARTIFACT_CORRUPT``, 422); ``ARTIFACT_MISSING`` (404) when absent, ``ARTIFACT_UNREADABLE``
    (422) when it is not a regular file."""
    # opened without blocking (a FIFO in the store must not hang a reader that holds the build lock) and read only when
    # it is a regular file
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except (FileNotFoundError, NotADirectoryError):
        raise TreeSourceError("ARTIFACT_MISSING", f"{path.name} is missing", 404) from None
    except OSError as exc:
        raise TreeSourceError("ARTIFACT_UNREADABLE", f"{path.name} cannot be read: {exc}", 422) from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise TreeSourceError("ARTIFACT_UNREADABLE", f"{path.name} is not a regular file", 422)
        handle = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with handle:
        length = os.fstat(handle.fileno()).st_size
        if length > limit or (size is not None and size > limit):
            raise TreeSourceError("ARTIFACT_TOO_LARGE", f"{path.name} holds {max(length, size or 0)} bytes, more than "
                                  f"the viewer reads ({limit})", 413, size=max(length, size or 0), limit=limit)
        digest = hashlib.sha256()
        parts = []
        total = 0
        while True:
            chunk = handle.read(_CHUNK)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise TreeSourceError("ARTIFACT_TOO_LARGE", f"{path.name} grew past {limit} bytes while read", 413,
                                      limit=limit)
            digest.update(chunk)
            parts.append(chunk)
    data = b"".join(parts)
    if size is not None and len(data) != size:
        raise TreeSourceError("ARTIFACT_CORRUPT", f"{path.name} holds {len(data)} bytes, not {size}", 422,
                              expected_size=size, size=len(data))
    if sha256 is not None and digest.hexdigest() != sha256:
        raise TreeSourceError("ARTIFACT_CORRUPT", f"{path.name} does not hash to {sha256}", 422, expected=sha256,
                              actual=digest.hexdigest())
    return data


def gzip_encoded(ref: dict) -> bool:
    """Whether an artifact stores gzip-compressed bytes: its ``ext`` (or the name's suffix) is ``gz``."""
    return ref.get("ext") == "gz" or str(ref.get("name") or "").lower().endswith(".gz")


def decode(data: bytes, *, gzip: bool, limit: int = MAX_DECODED_BYTES) -> bytes:
    """``data`` itself, or gunzipped with at most ``limit`` output bytes in all (``ARTIFACT_TOO_LARGE``) and checked
    (``ARTIFACT_CORRUPT`` for a truncated or invalid stream). A multi-member gzip file (members concatenated, as
    ``gzip`` and ``cat`` make them) decodes to its members' bytes in order, as ``gzip.decompress`` does."""
    if not gzip:
        return data
    out = []
    total = 0
    pending = data
    try:
        while True:  # one member per pass; what follows a member's end is the next member
            inflater = zlib.decompressobj(wbits=31)
            # until the member ends: output may still be pending after every input byte was consumed, so a call
            # without input that yields nothing (no progress) is what marks a truncated stream
            while not inflater.eof:
                chunk = inflater.decompress(pending, _CHUNK)
                total += len(chunk)
                if total > limit:
                    raise TreeSourceError("ARTIFACT_TOO_LARGE", f"the decompressed artifact exceeds {limit} bytes",
                                          413, limit=limit)
                out.append(chunk)
                if not chunk and not pending:
                    break
                pending = inflater.unconsumed_tail
            if not inflater.eof:
                raise TreeSourceError("ARTIFACT_CORRUPT", "the gzip stream is truncated", 422)
            pending = inflater.unused_data
            if not pending:
                break
            if not pending.startswith(b"\x1f\x8b"):
                raise TreeSourceError("ARTIFACT_CORRUPT", "the gzip stream has trailing data", 422)
    except zlib.error as exc:
        raise TreeSourceError("ARTIFACT_CORRUPT", f"not a valid gzip stream: {exc}", 422) from None
    return b"".join(out)


def snapshot_of(document: Any) -> dict | None:
    """The Kit snapshot inside an archived ``viewer_snapshot_json``: the envelope's ``snapshot`` (else its
    ``last_valid_snapshot``), or the document itself when it is a snapshot."""
    if not isinstance(document, dict):
        return None
    if isinstance(document.get("snapshot_id"), str) and isinstance(document.get("scene"), dict):
        return document
    for key in ("snapshot", "last_valid_snapshot"):
        inner = document.get(key)
        if isinstance(inner, dict) and isinstance(inner.get("snapshot_id"), str) and isinstance(inner.get("scene"), dict):
            return inner
    return None


def _member(document: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(document, dict):
            return None
        document = document.get(key)
    return document


def _digest(value: Any) -> Any:
    return value.get("digest") if isinstance(value, dict) else value


def _stat(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def conversations_of(records: list[dict]) -> list[str]:
    """The conversations (host-attested ``actor.root``) of provenance records, in the order they first appear."""
    out: dict[str, None] = {}
    for record in records:
        root = (record.get("actor") or {}).get("root") if isinstance(record, dict) else None
        if isinstance(root, str) and root:
            out[root] = None
    return list(out)


def _names(folder: Path) -> list[str]:
    """The sorted entry names of a folder ([] when it cannot be listed)."""
    try:
        return sorted(os.listdir(folder))
    except OSError:
        return []


def _text(document: dict, key: str) -> str | None:
    value = document.get(key)
    return value if isinstance(value, str) and value else None


def in_progress(attempts: Any) -> list[dict]:
    """The attempts that are started and not finished, of attempt documents as the live hub gives them (``status``
    "running", no ``end`` record, not replaced by a retry), each as ``{"attempt_key", "design", "solution", "variant",
    "session", "label", "started_at", "activity", "liveness"}``. ``solution`` is the record's ``solution``, else its
    ``variant`` (an attempt of an earlier kit names neither: None)."""
    out = []
    for attempt in attempts if isinstance(attempts, (list, tuple)) else ():
        if not isinstance(attempt, dict) or attempt.get("end") is not None or attempt.get("status") != "running":
            continue
        if attempt.get("superseded") is True:
            continue
        out.append({"solution": _text(attempt, "solution") or _text(attempt, "variant"),
                    **{key: _text(attempt, key) for key in ("attempt_key", "design", "variant", "session", "label",
                                                            "started_at", "activity", "liveness")}})
    return out


def solutions_document(overview: dict | None, running: list[dict], *, head_branch: str | None = None,
                       default: bool = False) -> dict:
    """What a tree's state and a scope group say of its solutions: ``{"solutions", "chosen", "unassigned", "counts",
    "solutions_truncated", "running"}`` from the ``tree.solutions.overview`` document (None: no tree yet, or one that
    cannot be read) and the attempts in progress of its requirement (``in_progress`` entries).

    Every solution gets ``running``: the attempts that name it. ``default``: an attempt that names no solution is its
    requirement's default one's (the branch HEAD names, else the tree's only solution: where its commit would go). An
    attempt naming a solution the tree does not hold yet adds that solution (``provisional``: no node, no record
    read), so a first run shows before its first node. ``running`` (top level): the attempts no solution takes."""
    read: dict = overview if isinstance(overview, dict) else {}
    entries = [dict(entry) for entry in read.get("solutions") or [] if isinstance(entry, dict)]
    by_name = {entry.get("name"): entry for entry in entries}
    for entry in entries:
        entry["running"] = []
    fallback = None
    if default:
        fallback = head_branch if head_branch in by_name else next(iter(by_name)) if len(by_name) == 1 else None
    unplaced = 0
    provisional = 0
    for attempt in running:
        name = attempt.get("solution") or fallback
        target: dict | None = by_name.get(name) if name is not None else None
        if target is None and attempt.get("solution") and st.branch_problem(name) is None \
                and provisional < MAX_PROVISIONAL:
            provisional += 1
            target = {"name": name, "title": None, "status": "active", "reason": None, "from": None, "head": None,
                      "nodes": 0, "registered": False, "milestone_count": 0, "milestones": [], "last": None,
                      "metrics": None, "conversations": [], "running": [], "provisional": True}
            entries.append(target)
            by_name[name] = target
        if target is None:
            unplaced += 1
        elif len(target["running"]) < MAX_RUNNING:
            target["running"].append({key: attempt.get(key) for key in
                                      ("attempt_key", "label", "session", "started_at", "activity", "liveness")})
    counts: dict = read["counts"] if isinstance(read.get("counts"), dict) else {}
    return {"solutions": entries, "chosen": read.get("chosen"),
            "unassigned": read.get("unassigned") or {"nodes": 0},
            "counts": {"nodes": counts.get("nodes", 0), "solutions": len(entries),
                       "milestones": counts.get("milestones", 0)},
            "solutions_truncated": bool(read.get("truncated")), "running": unplaced}


def requirement_summary(record: Any, design: str | None) -> dict | None:
    """``{"id", "name", "statement", "created_at"}`` of a requirement's registration (``design_scope.requirement_view``; a name or a
    statement it does not give is None), None for the workspace-wide tree. A registration holding more than a
    requirement may (``design_scope.STATEMENT_MAX``) is cut there: a document stays bounded whatever a file holds."""
    if design is None:
        return None
    view = design_scope.requirement_view(record) if isinstance(record, dict) else {}
    name, statement = view.get("name"), view.get("statement")
    created = view.get("created_at")
    return {"id": design, "name": name[:REQUIREMENT_NAME_MAX] if isinstance(name, str) and name else None,
            "statement": statement[:design_scope.STATEMENT_MAX] if isinstance(statement, str) and statement else None,
            # (when it was started: the Live page's history strip marks it)
            "created_at": created[:40] if isinstance(created, str) and created else None}


def mark_notes(marks: sol.Marks) -> dict[str, str]:
    """``{node_id: text}``: what was said when a node got a mark it carries now (the newest such mark's ``message``).
    A run's node that a commit made a milestone keeps the run's message (often none) and this commit's message on its
    mark; ``node status`` lists that milestone by the mark's text, and so does the tree panel."""
    out: dict[str, str] = {}
    for node_id in marks.marked_nodes():
        note = marks.note(node_id)
        if note is not None:
            out[node_id] = note
    return out


def metrics_summary(identity: dict) -> dict | None:
    metrics = identity.get("metrics")
    if not isinstance(metrics, dict):
        return None
    items = metrics.get("items")
    items = [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
    assessments = [item.get("assessment") for item in items]
    provenance = metrics.get("provenance")
    provenance = provenance if isinstance(provenance, dict) else {}
    return {"items": len(items), "met": assessments.count("MET"), "unmet": assessments.count("UNMET"),
            "indeterminate": assessments.count("INDETERMINATE"), "source": provenance.get("source")}


class NodeView:
    """What one node shows: a pinned snapshot state (``state``) from one render source."""

    def __init__(self, node_id: str, source: str, state: ViewerState, *, key: int, label: str,
                 session: ViewerSession | None = None, temp_dir: Path | None = None, run_dir: Path | None = None,
                 run_stats: tuple[Any, ...] | None = None, candidates: tuple[str, ...] = (),
                 tried: list[dict] | None = None, poll_interval: float = 0.4) -> None:
        self.node_id = node_id
        self.source = source
        self.state = state
        self.key = key
        self.label = label
        self.session = session
        self.temp_dir = temp_dir
        self.run_dir = run_dir
        self.run_stats = run_stats
        self.candidates = candidates
        self.tried = tried or []
        self.poll_interval = poll_interval
        self.used = time.monotonic()
        self.closed = False

    @property
    def session_key(self) -> str:
        return f"tree.{self.node_id[:16]}.{self.key}"

    def snapshot(self) -> dict | None:
        envelope = self.state.envelope()
        snap = envelope.get("snapshot") or envelope.get("last_valid_snapshot")
        return snap if isinstance(snap, dict) else None

    def render(self) -> dict:
        snap = self.snapshot() or {}
        return json_safe({"source": self.source, "label": self.label, "snapshot_id": snap.get("snapshot_id"),
                          "result_mode": snap.get("result_mode"), "status": self.state.event_payload()["status"],
                          "run_dir": self.run_dir.as_posix() if self.run_dir is not None else None,
                          "tried": self.tried})

    def in_use(self) -> bool:
        """Whether an open page (an ``/audit?node=`` SSE stream) follows this view: never evicted while it does."""
        return not self.closed and self.state.subscriber_count() > 0

    def stale(self) -> bool:
        """A run view whose run directory changed since it was matched."""
        if self.source != "run" or self.run_dir is None:
            return False
        return run_stats(self.run_dir) != self.run_stats

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.session is not None:
            self.session.close()
        self.state.close()
        if self.temp_dir is not None:
            shutil.rmtree(self.temp_dir, ignore_errors=True)


def run_stats(run_dir: Path) -> tuple[Any, ...]:
    return _stat(run_dir / "manifest.json"), _stat(run_dir / "project.json")


def _project_label(source: str) -> str:
    return {"run": "computed run", "archived": "archived evidence",
            "preview": "Project geometry preview (not a computed result)"}[source]


def open_store_at(root: str | os.PathLike, workspace: str | os.PathLike, *, checked: bool = False) -> st.TreeStore:
    """The store whose store folder (``VERSION``, ``refs``, ``nodes``, ...) is ``root`` itself, read as the #137
    reader reads ``<workspace>/.os-optics``: a design's tree (``design_scope.design_dir``). Never creates anything:
    ``TREE_NOT_FOUND`` without a VERSION, ``TREE_VERSION_UNSUPPORTED`` for another one. ``checked``: the caller already
    knows that no team delivery there is closed to this session."""
    store = st.TreeStore._resolved(workspace)
    root, old = Path(root), store.root
    for name, value in list(vars(store).items()):
        if isinstance(value, Path) and value != store.workspace:
            try:
                setattr(store, name, root / value.relative_to(old))
            except ValueError:
                continue
    store.root = root
    if not checked:
        design_scope.guard_delivery("tree", opened=lambda: store)
    if not store.version_path.is_file():
        raise wc.WorkflowError("TREE_NOT_FOUND", f"no design tree in {root.as_posix()}", workspace=root.as_posix())
    store.check_version()
    return store


def current_requirement(workspace: str | os.PathLike) -> str | None:
    """The requirement a host bound this process to (when the binding is of this workspace), else the workspace's
    current one (``current.json``); None when neither is there."""
    folder = Path(workspace)
    binding = design_scope.current()
    if binding is not None and (binding.workspace or folder).resolve() == folder.resolve():
        return binding.design
    current = design_scope.read_current(folder)
    return current["requirement"] if current is not None else None


def workspace_tree(workspace: str | os.PathLike) -> tuple[Path | None, str | None]:
    """The tree a viewer of ``workspace`` opens first (``view --tree``; its unscoped panel): ``(store_root, design)``
    for ``TreeSource``, ``(None, None)`` for the workspace-wide tree. Read-only, as ``tree.store.open_tree`` chooses,
    but never refused while the workspace holds any tree:

    1. the tree of the requirement a host bound this process to, else of the current one (``current.json``), when it
       has one;
    2. else the workspace-wide tree ``.os-optics/`` when it exists (earlier kits, and a host that made it);
    3. else the newest registered requirement that has a tree.

    A running viewer then follows the first of these (``ScopedTrees.follow``).

    A tree whose team delivery is closed to this session is passed over. ``TREE_NOT_FOUND`` when no tree is left,
    naming what makes the first node."""
    from ..delivery.portfolio import closed

    folder = Path(workspace)
    current = design_scope.read_current(folder)
    trees = [doc["id"] for doc in design_scope.list_designs(folder)
             if (design_scope.design_dir(folder, doc["id"]) / "VERSION").is_file()]
    first = current_requirement(folder)
    choices: list[str | None] = [first] if first in trees else []
    if (folder / st.STORE_DIR / "VERSION").is_file():
        choices.append(None)
    choices.extend(reversed(trees))
    for design in choices:
        if not closed(st.TreeStore._resolved(folder, design=design)):
            return (design_scope.design_dir(folder, design), design) if design is not None else (None, None)
    where = folder.as_posix()
    if choices:
        raise wc.WorkflowError(
            "TREE_NOT_FOUND", f"every design tree in {where} belongs to a team delivery that is closed to this session: "
            "commit a node for this session's own requirement ('os-optics-kit node commit <project.json>'), then start "
            "the viewer again", workspace=where)
    if current is not None:
        raise wc.WorkflowError(
            "TREE_NOT_FOUND", f"requirement {current['requirement']} of {where} has no node yet: run its Project "
            "('os-optics-kit live run <project.json>') or commit it ('os-optics-kit node commit <project.json>'), "
            "then start the viewer again", workspace=where, requirement=current["requirement"])
    raise wc.WorkflowError(
        "TREE_NOT_FOUND", f"no design tree in {where} yet: run a Project there ('os-optics-kit live run "
        "<project.json>') or commit one ('os-optics-kit node commit <project.json>'), then start the viewer again",
        workspace=where)


def open_workspace_tree(workspace: str | os.PathLike, **options: Any) -> "TreeSource":
    """The ``TreeSource`` of the tree ``workspace_tree`` chooses (``options``: ``TreeSource``'s)."""
    root, design = workspace_tree(workspace)
    # (the workspace-wide tree by its folder: a host binding would open the bound requirement's in its place)
    return TreeSource(workspace, store_root=root or Path(workspace) / st.STORE_DIR, design=design, **options)


class _ReadSoFar(st.TreeStore):
    """A store as ``tree.solutions`` reads it while a big tree's node files are still being read in the background:
    ``read_node`` answers for the nodes read before (the store's own cache, shared with the store it was made from) and
    for ``allowed`` ones, and says ``TREE_OBJECT_MISSING`` for any other, which those readers take as "no metrics
    here". So the first overview of a big tree reads a few nodes a solution, not hundreds."""

    allowed: frozenset[str] = frozenset()

    @classmethod
    def of(cls, store: st.TreeStore, allowed: Any) -> "_ReadSoFar":
        view = cls.__new__(cls)
        view.__dict__.update(vars(store))  # the same folders and the same node cache
        view.allowed = frozenset(allowed)
        return view

    def read_node(self, node_id: str) -> dict:
        if node_id in self._node_cache or node_id in self.allowed:
            return super().read_node(node_id)
        raise st.missing("node", self.rel(self.node_path(node_id)))


def _preview_owner() -> dict[str, Any]:
    from ..live.registry import process_namespace
    from ..study.store import process_state

    owner = {"pid": os.getpid(), "started": process_state(os.getpid())[1], "host": socket.gethostname()}
    namespace = process_namespace()
    if namespace is not None:  # unknown (no /proc): left out, and the folder is judged as an older Kit's
        owner["process_namespace"] = namespace
    return owner


def _owner_ended(owner: Any) -> bool:
    """Whether the Viewer an ``owner.json`` names has ended on this machine, in this process namespace
    (``live.registry.process_namespace``: two containers that share a temporary folder and a host name number their
    processes each on their own). A record of another machine or namespace, one whose namespace is unknown on either
    side, or one that cannot be read as one, is never taken for an ended Viewer."""
    from ..live.registry import process_namespace
    from ..study.store import process_state

    if not isinstance(owner, dict) or owner.get("host") != socket.gethostname():
        return False
    namespace = owner.get("process_namespace")
    if not isinstance(namespace, str) or namespace != process_namespace():
        return False
    pid, started = owner.get("pid"), owner.get("started")
    if not isinstance(pid, int) or isinstance(pid, bool):
        return False
    alive, token = process_state(pid)
    return not alive or (token is not None and started is not None and token != started)


def _owner_running(owner: Any) -> bool:
    """Whether the process a record of this machine that names no namespace names may still be its Viewer: its id is
    a running process with the recorded start (or one that cannot be compared). False when no id is recorded."""
    from ..study.store import process_state

    pid = owner.get("pid") if isinstance(owner, dict) else None
    if not isinstance(pid, int) or isinstance(pid, bool):
        return False
    alive, token = process_state(pid)
    started = owner.get("started")
    return alive and (token is None or started is None or token == started)


def sweep_previews(temp_dir: str | os.PathLike | None = None, *, now: float | None = None) -> list[Path]:
    """Remove the preview folders of tree Viewers that have ended (module docstring) from ``temp_dir`` (default: the
    temporary folder previews are made in): one whose owner record names a Viewer process of this machine and process
    namespace that is gone, and one of an older Kit or of a Viewer whose namespace was unknown (no owner record, or one
    of this machine that names no namespace or ``null``) when neither it nor anything directly in it changed for
    LEGACY_PREVIEW_AGE_S and the process the record names, if any, is not running (an idle Viewer of an older Kit
    keeps its folder). A folder of a running Viewer, of another machine or namespace or of another user (unreadable)
    is left. Never raises; returns the folders removed."""
    removed: list[Path] = []
    now = time.time() if now is None else now
    try:
        root = Path(temp_dir if temp_dir is not None else tempfile.gettempdir())
        entries = [entry for entry in os.scandir(root) if entry.name.startswith(PREVIEW_PREFIX)]
    except OSError:
        return removed
    for entry in entries:
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
            folder = Path(entry.path)
            owner_file = folder / PREVIEW_OWNER
            owner = json.loads(owner_file.read_text(encoding="utf-8")) if owner_file.is_file() else None
            if owner_file.is_file() and (not isinstance(owner, dict) or owner.get("host") != socket.gethostname()):
                ended = False  # another machine's, or no record of this Kit's: left
            elif isinstance(owner, dict) and isinstance(owner.get("process_namespace"), str):
                ended = _owner_ended(owner)
            else:  # an older Kit's or an unknown namespace: no record, or one that names none (its id may be another's)
                newest = max([entry.stat(follow_symlinks=False).st_mtime,
                              *(child.stat(follow_symlinks=False).st_mtime for child in os.scandir(folder))])
                ended = now - newest > LEGACY_PREVIEW_AGE_S and not _owner_running(owner)
            if ended:
                shutil.rmtree(folder, ignore_errors=True)
                if not folder.exists():
                    removed.append(folder)
        except (OSError, ValueError):
            continue
    return removed


class TreeSource:
    """One workspace's design tree, read-only, for the viewer's ``/api/tree/*`` routes and SSE stream.

    ``attempts``: a callable giving the live attempts that link a node (``LiveHub.node_attempts``), or None.
    ``store_root``: read the store in that folder instead of the workspace's own (the tree of design ``design``, whose
    nodes the links it gives then name ``<node_id>@<design>`` and ``?store=<design>``)."""

    def __init__(self, workspace: str | os.PathLike, *, poll_interval: float = POLL_S,
                 attempts: Callable[[str], list[dict]] | None = None, node_views: int = NODE_VIEWS,
                 store_root: str | os.PathLike | None = None, design: str | None = None, checked: bool = False) -> None:
        # TREE_NOT_FOUND / TREE_VERSION_UNSUPPORTED; never creates a store
        self.store = (st.open_store(workspace) if store_root is None
                      else open_store_at(store_root, workspace, checked=checked))
        self.workspace = self.store.workspace.resolve()
        self.design = design
        self.node_suffix = f"@{design}" if design else ""
        self.node_query = f"?store={design}" if design else ""
        self.poll_interval = float(poll_interval)
        self.attempts = attempts
        self.node_views = max(1, int(node_views))
        self._lock = threading.RLock()
        self._build_lock = threading.Lock()
        self._subscribers: set[queue.Queue[Any]] = set()
        self._views: dict[str, NodeView] = {}
        self._view_key = 0
        self._seq = 0
        self._segments = 0
        self._first: dict[str, tuple[int, str | None]] = {}  # node_id -> (seq, branch) of the commit that added it
        self._refs: dict[str, str] = {}
        self._head: dict[str, Any] = {"branch": None, "node_id": None, "detached": False}
        self._reachable: dict[str, list[str]] = {}  # node_id -> branches whose history holds it (HEAD as "HEAD")
        self._problems: list[str] = []
        self._temp_root: Path | None = None  # made for the first preview, removed by close()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._checked = 0.0
        self._closed = False
        self._provenance: dict[str, list[dict]] = {}
        self._provenance_stat: tuple[int, int] | None = None
        #: the attempts in progress of this tree's requirement (``in_progress`` entries), or None
        self.running: Callable[[], list[dict]] | None = None
        self._view_lock = threading.Lock()
        self._tree_view: tuple[str, dict] | None = None
        # a big tree (module docstring): what each node's first commit event says of it, the node files this source
        # read and found valid, the ones it found missing or damaged, and the background reader of the rest
        self._journal: dict[str, dict] = {}
        self._read: set[str] = set()
        self._bad: dict[str, str] = {}
        self._lazy = False
        self._pending = 0
        self._check_gen = 0
        self._rewalk = False
        self._reload_lock = threading.RLock()
        self._check_wake = threading.Event()
        self._check_thread: threading.Thread | None = None
        self._settled = threading.Event()
        self._reload()

    # -- lifecycle ------------------------------------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is None:
            sweep_previews()  # what Viewers that were ended without their close() left behind
            self._thread = threading.Thread(target=self._loop, name="os-optics-kit-view-tree", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self.poll_interval):
            try:
                self.poll_once()
            except Exception:  # noqa: BLE001 - a bad read must not end the stream; the next poll retries
                continue

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            views = list(self._views.values())
            self._views.clear()
            subscribers = list(self._subscribers)
            self._subscribers.clear()
        self._stop.set()
        self._check_wake.set()
        self._settled.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        if self._check_thread is not None and self._check_thread.is_alive():
            self._check_thread.join(timeout=2.0)
        for view in views:
            view.close()
        for sub in subscribers:
            _offer(sub, None)
        if self._temp_root is not None:
            shutil.rmtree(self._temp_root, ignore_errors=True)

    def subscribe(self, sub: queue.Queue[Any]) -> None:
        with self._lock:
            if self._closed:
                _offer(sub, None)
            else:
                self._subscribers.add(sub)

    def unsubscribe(self, sub: queue.Queue[Any]) -> None:
        with self._lock:
            self._subscribers.discard(sub)

    def hand_over(self, to: "TreeSource") -> None:
        """Move this tree's subscribers to the tree ``to``, telling them to read it whole."""
        with self._lock:
            moved, self._subscribers = self._subscribers, set()
        with to._lock:
            to._subscribers |= moved
            to._emit_locked({"kind": "resync", "reason": "tree", "tree_seq": to._seq})

    def _emit_locked(self, payload: dict) -> None:
        payload = json_safe({"server_time": time.time(), **payload})
        for sub in list(self._subscribers):
            _offer(sub, ("tree", payload))

    # -- reading the store ----------------------------------------------------------------------------------------

    def _segment_count(self) -> int:
        try:
            return sum(1 for name in os.listdir(self.store.segments) if name.endswith(".jsonl"))
        except OSError:
            return 0

    def _node(self, node_id: str) -> dict:
        """The stored node (the #137 reader's checks), with the fields read here checked too (``node_shape_problem``):
        ``TREE_OBJECT_MISSING`` / ``TREE_OBJECT_CORRUPT`` (``WorkflowError``)."""
        if not valid_node_id(node_id):
            raise wc.WorkflowError("TREE_OBJECT_CORRUPT", f"not a node id: {str(node_id)[:80]!r}")
        try:
            node = self.store.read_node(node_id)
            problem = node_shape_problem(node)
            if problem is not None:
                raise wc.WorkflowError("TREE_OBJECT_CORRUPT", f"node {node_id} has an invalid {problem}", kind="node",
                                       node_id=node_id, field=problem)
        except wc.WorkflowError as exc:
            self._note_read(node_id, f"{exc.code}: {node_id}")
            raise
        self._note_read(node_id, None)
        return node

    def _note_read(self, node_id: str, problem: str | None) -> None:
        """What reading a node file gave: valid (``problem`` None) or not. A node of a big tree that the commit
        events said is there and whose file turns out missing or damaged is left out at the next walk, which the
        background reader makes."""
        with self._lock:
            if problem is None:
                self._read.add(node_id)
                self._bad.pop(node_id, None)
                return
            news = self._bad.get(node_id) != problem
            self._bad[node_id] = problem
            again = news and self._lazy and node_id in self._reachable
            if again:
                self._rewalk = True
        if again:
            self._kick_reader()

    def _parents(self, node_id: str, lazy: bool) -> list[str]:
        """A node's parents: its file's (read and checked now when it was not before); in a big tree (``lazy``) its
        commit event's while its file was not read yet. ``WorkflowError`` for a node that cannot be read."""
        if lazy:
            with self._lock:
                known = None if node_id in self._read or node_id in self._bad else self._journal.get(node_id)
            if known is not None:
                return list(known["parents"])
        return list(self._node(node_id)["identity"].get("parents") or ())

    def _artifact_file(self, sha256: Any, ext: Any) -> Path:
        """The store path of an artifact, built only from a 64-hex sha256 and a valid extension."""
        if not valid_node_id(sha256) or not isinstance(ext, str) or not _EXT.fullmatch(ext):
            raise TreeSourceError("TREE_OBJECT_CORRUPT", "an artifact reference with an invalid sha256 or ext", 422)
        return self.store.artifact_path(sha256, ext)

    def _object_file(self, project_hash: Any) -> Path:
        if not valid_node_id(project_hash):
            raise TreeSourceError("TREE_OBJECT_CORRUPT", "a Project reference with an invalid hash", 422)
        return self.store.object_path(project_hash)

    def _walk(self, starts: list[str], lazy: bool = False) -> tuple[list[str], list[str]]:
        """Nodes reachable from ``starts`` (tolerant: a missing or corrupt node is reported, not raised). ``lazy``:
        a node whose file was not read yet is followed by its commit event's parents (``_parents``)."""
        seen: dict[str, None] = {}
        problems = []
        stack = list(reversed(starts))
        while stack:
            node_id = stack.pop()
            if node_id in seen:
                continue
            try:
                parents = self._parents(node_id, lazy)
            except wc.WorkflowError as exc:
                problems.append(f"{exc.code}: {node_id}")
                continue
            seen[node_id] = None
            stack.extend(reversed([p for p in parents if p not in seen]))
        return list(seen), problems

    def _reload(self, events: list[dict] | None = None, last: int | None = None) -> None:
        """The journal's first-commit seqs from scratch, or (``events`` read after the known seq, ``last`` the journal's
        last seq) updated with those events; then refs, HEAD and reachability.

        The events are read first and the seq is the highest one actually read, so a commit that lands during the
        reload is either in both (events and refs) or only in the refs, never counted in the seq without its event:
        the next poll then reads that event and records the node's seq."""
        with self._reload_lock:  # one reload at a time (the poller, a request's own poll, the background reader)
            self._reload_locked(events, last)

    def _reload_locked(self, events: list[dict] | None, last: int | None) -> None:
        problems: list[str] = []
        if events is not None and last is not None:
            with self._lock:
                first = dict(self._first)
                journal = dict(self._journal)
                seq = max(last, self._seq)
            fresh = True
        else:
            first, journal, fresh = {}, {}, False
            try:
                events, seqs = self.read_journal(0)
                seq = seqs[-1] if seqs else 0
            except wc.WorkflowError as exc:
                events, seq = [], 0
                problems.append(f"{exc.code}: events")
        added = []
        for event in events:
            if self._note_event(first, event, journal):
                added.append(event["node_id"])
        # a big tree: its nodes are followed by their commit events, their files read in the background; the few a
        # commit just added are read at once, so they never show half-read
        lazy = len(journal) > LAZY_NODES
        with self._lock:
            self._journal = journal
        if lazy and fresh and len(added) <= LAZY_EAGER:
            for node_id in added:
                try:
                    self._node(node_id)
                except wc.WorkflowError:
                    continue  # reported by the walk below
        try:
            refs = self.store.branches()
        except wc.WorkflowError as exc:
            refs, problems = {}, [f"{exc.code}: refs"]
        try:
            branch, head_node = self.store.head()
            raw_head = self.store.read_head()
        except wc.WorkflowError as exc:
            branch, head_node, raw_head = None, None, None
            problems.append(f"{exc.code}: HEAD")
        reachable: dict[str, list[str]] = {}
        for name, tip in [*sorted(refs.items()), *([("HEAD", head_node)] if head_node else [])]:
            members, found = self._walk([tip], lazy)
            problems += found
            for member in members:
                reachable.setdefault(member, []).append(name)
        with self._lock:
            self._refs = refs
            self._head = {"branch": branch, "node_id": head_node,
                          "detached": raw_head is not None and not raw_head.startswith("ref: ")}
            self._reachable = reachable
            self._first = first
            self._seq = seq
            self._segments = self._segment_count()
            self._problems = sorted(set(problems))
            self._lazy = lazy
            # a node found damaged while this walk ran (a request read it) is still in it: walk again
            self._rewalk = lazy and any(node_id in self._bad for node_id in reachable)
            self._pending = sum(1 for node_id in reachable if node_id not in self._read) if lazy else 0
            pending = self._pending
            if pending:
                self._settled.clear()
            else:
                self._settled.set()
        if pending:
            self._kick_reader()

    # -- a big tree's background reader ---------------------------------------------------------------------------

    def _kick_reader(self) -> None:
        """Wake the background reader of a big tree's node files (started on its first use)."""
        with self._lock:
            if self._closed:
                return
            if self._check_thread is None:
                self._check_thread = threading.Thread(target=self._read_loop, name="os-optics-kit-view-tree-read",
                                                      daemon=True)
                self._check_thread.start()
        self._check_wake.set()

    def _read_loop(self) -> None:
        while True:
            self._check_wake.wait()
            self._check_wake.clear()
            if self._stop.is_set():
                return
            try:
                self._read_pending()
            except Exception:  # noqa: BLE001 - a bad read must not end the reader; the next wake retries
                continue

    def _read_pending(self) -> None:
        """Read and check every reachable node file not read yet, newest first; then walk again when a file was
        missing, damaged or named other parents than its commit event, and tell the readers (module docstring).
        What is left to read and the end are decided under one hold of the lock, so a reload that made more nodes
        reachable meanwhile is either read here or wakes the reader again; it never reads as done. A wake that finds
        nothing to read tells nobody."""
        did = False
        while not self._stop.is_set():
            with self._lock:
                if self._closed:
                    return
                todo = sorted((node_id for node_id in self._reachable if node_id not in self._read
                               and node_id not in self._bad),
                              key=lambda node_id: self._first.get(node_id, (0, None))[0], reverse=True)
                rewalk = self._rewalk
                journal = self._journal
                if not todo and not rewalk:
                    self._pending = 0
                    if did or not self._settled.is_set():
                        self._check_gen += 1
                        self._emit_locked({"kind": "resync", "reason": "checked", "tree_seq": self._seq})
                    self._settled.set()
                    return
            did = True
            for node_id in todo:
                if self._stop.is_set():
                    return
                try:
                    node = self._node(node_id)
                except wc.WorkflowError:
                    rewalk = True  # noted by ``_node``: left out by the walk below
                    continue
                known = journal.get(node_id)
                if known is not None and list(node["identity"].get("parents") or ()) != known["parents"]:
                    rewalk = True  # the file is the node: its parents, not the event's
            if rewalk:
                with self._lock:
                    seq = self._seq
                self._reload([], seq)  # refs, HEAD and reachability again, with what the files said

    def wait_read(self, timeout: float | None = None) -> bool:
        """Wait until no reachable node of a big tree waits to be read (at once for a small tree); False on a
        timeout."""
        return self._settled.wait(timeout)

    def pending_nodes(self) -> int:
        """Reachable nodes of a big tree whose file was not read yet (0 for a small tree, and once the reader is
        done)."""
        with self._lock:
            return sum(1 for node_id in self._reachable if node_id not in self._read) if self._lazy else 0

    @staticmethod
    def _note_event(first: dict[str, tuple[int, str | None]], event: dict, journal: dict[str, dict] | None = None
                    ) -> bool:
        """Record a commit event: the seq and branch of its node's first commit (``first``) and, for a big tree, what
        the event says of the node (``journal``: parents, the message's first line, the time, the Project hash, the
        number of changes), when its parents are node ids. True for a node first seen here."""
        if event.get("type") != "commit" or not valid_node_id(event.get("node_id")):
            return False
        node_id = event["node_id"]
        new = node_id not in first
        first.setdefault(node_id, (int(event["seq"]), event.get("branch")))
        parents = event.get("parents")
        if journal is not None and node_id not in journal and isinstance(parents, list) \
                and all(valid_node_id(parent) for parent in parents):
            changes = event.get("changes")
            journal[node_id] = {
                "parents": list(parents),
                "message": event.get("summary") if isinstance(event.get("summary"), str) else None,
                "t": event.get("t") if isinstance(event.get("t"), str) else None,
                "project_hash": event.get("project_hash") if valid_node_id(event.get("project_hash")) else None,
                "changes": changes if isinstance(changes, int) and not isinstance(changes, bool) else 0}
        return new

    def read_journal(self, after_seq: int) -> tuple[list[dict], list[int]]:
        """``(events, seqs)`` after ``after_seq``: the events of the known types, as ``TreeStore.read_events`` gives
        them, and the seq of every complete event read, unknown types included (so that a skipped type is no gap)."""
        events: dict[int, dict] = {}
        for _attempt in range(5):  # a rotation during the read is retried, as the store's reader does
            events = {}
            segments = self.store._segment_files()
            files = [path for index, (_first, path) in enumerate(segments)
                     if index + 1 >= len(segments) or segments[index + 1][0] - 1 > after_seq]
            for path in [*files, self.store.events_path]:
                for event in self.store._read_lines(path):
                    events[event["seq"]] = event
            seqs = sorted(events)
            if not seqs or seqs == list(range(seqs[0], seqs[0] + len(seqs))):
                break
        seqs = [seq for seq in sorted(events) if seq > after_seq]
        return [events[seq] for seq in seqs if events[seq].get("type") in st.EVENT_TYPES], seqs

    def poll_once(self) -> None:
        """Read new journal events and offer them to the subscribers (and a resync when a client must re-read the
        state); drop run views that no longer hold."""
        try:
            last = self.store.last_seq()
        except wc.WorkflowError:
            return
        segments = self._segment_count()
        with self._lock:
            known, known_segments = self._seq, self._segments
            reachable_before = set(self._reachable)
        if last < known:
            self._reload()
            with self._lock:
                self._emit_locked({"kind": "resync", "reason": "reset", "tree_seq": self._seq})
        elif last > known:
            try:
                events, seqs = self.read_journal(known)
            except wc.WorkflowError:
                self._reload()
                with self._lock:
                    self._emit_locked({"kind": "resync", "reason": "unreadable", "tree_seq": self._seq})
                return
            last = max([last, *seqs])
            self._reload(events, last)
            committed = {e.get("node_id") for e in events if e.get("type") == "commit"}
            with self._lock:
                self._emit_locked({"kind": "events", "from_seq": known, "tree_seq": self._seq,
                                   "events": [self._event_doc(e) for e in events], "refs": dict(self._refs),
                                   "head": dict(self._head)})
                # what the client cannot follow from this stretch alone: a rotation, seqs that are not exactly
                # known+1 .. last, or nodes reachable again (a ref or HEAD moved back to them) that no commit here added
                reason = ("rotation" if segments != known_segments else
                          "gap" if seqs != list(range(known + 1, last + 1)) else
                          "refs" if set(self._reachable) - reachable_before - committed else None)
                if reason is not None:
                    self._emit_locked({"kind": "resync", "reason": reason, "tree_seq": self._seq})
        elif segments != known_segments:
            with self._lock:
                self._segments = segments
                self._emit_locked({"kind": "resync", "reason": "rotation", "tree_seq": self._seq})
        now = time.monotonic()
        if now - self._checked >= CHECK_S:
            self._checked = now
            self._check_views()

    @staticmethod
    def _event_doc(event: dict) -> dict:
        keys = ("seq", "t", "type", "branch", "node_id", "old", "new", "parents", "summary", "changes")
        return {key: event.get(key) for key in keys if key in event}

    # -- documents ------------------------------------------------------------------------------------------------

    @property
    def tree_seq(self) -> int:
        with self._lock:
            return self._seq

    def hello(self) -> dict:
        """The first ``tree`` message of an SSE connection: which tree it is about and where the stream starts."""
        with self._lock:
            return json_safe({"kind": "hello", "store": self.design or self.store.design or HISTORY,
                              "tree_seq": self._seq, "server_time": time.time()})

    def _refs_locked(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for name, node_id in self._refs.items():
            out.setdefault(node_id, []).append(name)
        if self._head.get("node_id"):
            out.setdefault(self._head["node_id"], []).append("HEAD")
        return out

    def state(self) -> dict:
        solutions = self.solutions()  # read outside the lock (files)
        with self._lock:
            counts = {name: 0 for name in self._refs}
            for branches in self._reachable.values():
                for name in branches:
                    if name in counts:
                        counts[name] += 1
            return json_safe({
                "schema": TREE_STATE_SCHEMA, "schema_version": TREE_SCHEMA_VERSION, "read_only": True,
                "workspace": self.workspace.as_posix(), "tree_seq": self._seq, "head": dict(self._head),
                "refs": dict(self._refs),
                "branches": [{"name": name, "node_id": node_id, "nodes": counts[name]}
                             for name, node_id in sorted(self._refs.items())],
                "node_count": len(self._reachable), "rotated_segments": self._segments,
                "problems": list(self._problems), "pending_nodes": self.pending_nodes(),
                "requirement": self.requirement(), **solutions})

    # -- requirement, solutions and labels --------------------------------------------------------------------------

    def view_basis(self) -> list:
        """Cheap values that change whenever the tree's solutions, marks or node labels may have: the journal seq, the
        refs and HEAD, and the provenance, marks and solution-record files as they stand."""
        with self._lock:
            seq, refs, head = self._seq, sorted(self._refs.items()), dict(self._head)
            read = [self._check_gen, self._pending == 0]  # a big tree: its node files read by now, or not yet
        return [seq, refs, head.get("branch"), head.get("node_id"), _stat(self.store.provenance_path),
                _stat(self.store.marks_path), _names(self.store.solutions_dir), read]

    def _overview_store(self) -> st.TreeStore:
        """The store the solutions' overview reads: the tree's own; while a big tree's node files are still being
        read, one that reads only each solution's newest nodes (``_ReadSoFar``), so the overview comes at once (its
        metrics complete when the reader is done: ``view_basis`` moves then)."""
        with self._lock:
            if not self._pending:
                return self.store
            first, journal = self._first, self._journal
            tips = sorted(set(self._refs.values()), key=lambda node_id: first.get(node_id, (0, None))[0], reverse=True)
        allowed: dict[str, None] = {}
        for tip in tips:
            node_id: str | None = tip
            for _step in range(LAZY_TIP_DEPTH + 1):
                if node_id is None or len(allowed) >= LAZY_TIP_NODES:
                    break
                allowed[node_id] = None
                parents = (journal.get(node_id) or {}).get("parents") or []
                node_id = parents[0] if parents else None
        return _ReadSoFar.of(self.store, allowed)

    def tree_view(self) -> dict:
        """``{"labels": {node_id: {"solution", "ordinal", "label", "milestone", "marks", "auto", "note"}}, "overview":
        tree.solutions.overview | None}``: read once for a state of the tree (``view_basis``), lock-free (the store's
        files only, never its lock), and never raising: records that cannot be read give no labels and no overview."""
        basis = json.dumps(json_safe(self.view_basis()), sort_keys=True)
        with self._view_lock:  # one reader builds it; the others take what it built
            if self._tree_view is not None and self._tree_view[0] == basis:
                return self._tree_view[1]
            try:
                provenance = self.provenance()
                events = sol.read_journal(self.store)
                marks = sol.read_marks(self.store)
                found = sol.lines(self.store, provenance=provenance, events=events)
                labels = sol.node_labels(self.store, provenance=provenance, marks=marks, found=found)
                for node_id, note in mark_notes(marks).items():
                    if node_id in labels:
                        labels[node_id] = {**labels[node_id], "note": note}
                built: dict[str, Any] = {
                    "labels": labels,
                    "overview": sol.overview(self._overview_store(), provenance=provenance, events=events)}
            except Exception:  # noqa: BLE001 - a damaged record must not take the tree's nodes away
                built = {"labels": {}, "overview": None}
            self._tree_view = (basis, built)
            return built

    def requirement(self) -> dict | None:
        """``{"id", "name", "statement"}`` of the requirement whose tree this is; None: the workspace-wide tree."""
        design = self.design or self.store.design
        if not design:
            return None
        return requirement_summary(design_scope.read_design(self.workspace, design), design)

    def in_progress(self) -> list[dict]:
        """The attempts in progress of this tree's requirement (``running``; [] without a live hub)."""
        if self.running is None:
            return []
        try:
            found = self.running()
        except Exception:  # noqa: BLE001 - the hub is closing
            return []
        return [a for a in found if isinstance(a, dict)]

    def solutions(self) -> dict:
        """``solutions_document`` of this tree: its solutions (each with the attempts in progress that name it),
        the chosen one, the unassigned nodes and the counts."""
        with self._lock:
            head_branch = self._head.get("branch")
        return solutions_document(self.tree_view()["overview"], self.in_progress(), head_branch=head_branch,
                                  default=bool(self.design or self.store.design))

    def newest(self, limit: int) -> tuple[list[str], int]:
        """``(node ids, total)``: the reachable nodes, at most ``limit`` of them (the newest by commit seq; the ones
        no commit names count as the oldest), oldest first."""
        with self._lock:
            order = sorted((self._first.get(node_id, (0, None))[0], node_id) for node_id in self._reachable)
        return [node_id for _seq, node_id in order[-limit:]] if limit > 0 else [], len(order)

    def refs(self) -> dict:
        with self._lock:
            return json_safe({"tree_seq": self._seq, "head": dict(self._head), "refs": dict(self._refs)})

    def provenance(self) -> dict[str, list[dict]]:
        """The tree's provenance records by node (``store.read_provenance_file``), read again when the file changed."""
        stat = _stat(self.store.provenance_path)
        with self._lock:
            if stat == self._provenance_stat:
                return self._provenance
        found = st.read_provenance_file(self.store.provenance_path) if stat is not None else {}
        with self._lock:
            self._provenance, self._provenance_stat = found, stat
        return found

    def recorded(self, node_id: str) -> dict:
        """``{"conversations": [root, ...], "records": [...]}``: who committed the node by its provenance (the
        conversations in the order they first did; empty: no recorded conversation) and the newest records."""
        records = self.provenance().get(node_id) or []
        return json_safe({"conversations": conversations_of(records), "records": records[-PROVENANCE_RECORDS:]})

    def summary(self, node_id: str, node: dict | None = None, labels: dict[str, dict] | None = None) -> dict:
        """A node's summary; ``labels``: ``tree_view()["labels"]`` when the caller read it already. A node of a big
        tree whose file was not read yet (module docstring) is summarized from its commit event: ``"pending": true``,
        no metrics and no artifact roles until the background reader read it."""
        if labels is None:
            labels = self.tree_view()["labels"]
        label = labels.get(node_id) or NO_LABEL
        with self._lock:
            seq, branch = self._first.get(node_id, (None, None))
            refs = self._refs_locked().get(node_id, [])
            on = list(self._reachable.get(node_id, []))
            known = None
            if node is None and self._lazy and node_id not in self._read and node_id not in self._bad:
                known = self._journal.get(node_id)
        if known is not None:
            facts = {"parents": list(known["parents"]), "message": known["message"], "t": known["t"],
                     "project_hash": known["project_hash"], "changes": known["changes"], "metrics": None,
                     "artifact_roles": [], "archived_view": False, "pending": True}
        else:
            node = node or self._node(node_id)
            identity = node["identity"]
            roles = [ref.get("role") for ref in identity.get("artifacts") or () if isinstance(ref, dict)]
            facts = {"parents": list(identity.get("parents") or []),
                     "message": (identity.get("edit") or {}).get("message"),
                     "t": (node.get("recorded") or {}).get("t"), "project_hash": identity["project"]["hash"],
                     "changes": len((identity.get("edit") or {}).get("changes") or []),
                     "metrics": metrics_summary(identity), "artifact_roles": sorted(set(r for r in roles if r)),
                     "archived_view": SCENE_ROLE in roles and SNAPSHOT_ROLE in roles, "pending": False}
        return json_safe({
            "node_id": node_id, "parents": facts["parents"], "message": facts["message"], "t": facts["t"],
            "project_hash": facts["project_hash"], "refs": refs, "branches": on, "seq": seq,
            "commit_branch": branch, "changes": facts["changes"], "metrics": facts["metrics"],
            "artifact_roles": facts["artifact_roles"], "archived_view": facts["archived_view"],
            "conversations": conversations_of(self.provenance().get(node_id) or []),
            **{key: label.get(key, NO_LABEL[key]) for key in NO_LABEL}, "pending": facts["pending"],
            "links": {"audit": f"/audit?node={node_id}{self.node_suffix}",
                      "node": f"/api/tree/node/{node_id}{self.node_query}"}})

    def nodes(self, *, after_seq: int = 0, branch: str | None = None, limit: int | None = None,
              offset: int = 0) -> dict:
        """Reachable nodes (of ``branch`` when given) added by a commit after ``after_seq``, oldest first; nodes no
        commit event names (a ref moved to a node written without one) come first, parents first, when ``after_seq``
        is 0, from the ``offset``-th on. ``limit`` caps the page, unsequenced nodes included: ``more``,
        ``next_after_seq`` and ``next_offset`` continue it."""
        if branch is not None and st.branch_problem(branch) is not None:
            raise TreeSourceError("BRANCH_NOT_FOUND", f"no solution {branch[:80]!r} (branch)", 404, branch=branch[:80])
        limit = DEFAULT_LIMIT if limit is None else max(1, min(int(limit), MAX_LIMIT))
        with self._lock:
            if branch is not None and branch not in self._refs:
                raise TreeSourceError("BRANCH_NOT_FOUND", f"no solution {branch!r} (branch)", 404, branch=branch)
            members = [node_id for node_id, names in self._reachable.items() if branch is None or branch in names]
            first = dict(self._first)
            tree_seq = self._seq
            head, refs = dict(self._head), dict(self._refs)
        order = []
        for node_id in members:
            seq = first.get(node_id, (0, None))[0]
            if seq > after_seq or (seq == 0 and after_seq <= 0):
                order.append((seq, node_id))
        order.sort()
        offset = max(0, int(offset))
        unsequenced = [(0, node_id) for node_id in self._parents_first([n for seq, n in order if seq == 0])]
        sequenced = [item for item in order if item[0] > 0]
        first_part = unsequenced[offset:offset + limit]
        second_part = sequenced[:limit - len(first_part)]
        page = first_part + second_part
        more = offset + len(first_part) < len(unsequenced) or len(sequenced) > len(second_part)
        entries = []
        labels = self.tree_view()["labels"]
        for _seq, node_id in page:
            try:
                entries.append(self.summary(node_id, labels=labels))
            except wc.WorkflowError:
                continue  # a node that cannot be read (TREE_OBJECT_CORRUPT): left out, its seq still passed
        if second_part:
            next_after, next_offset = second_part[-1][0], 0
        else:  # still among the unsequenced nodes (after_seq 0): the next page starts after them
            next_after, next_offset = max(after_seq, 0), offset + len(first_part)
        return json_safe({"schema": TREE_NODES_SCHEMA, "schema_version": TREE_SCHEMA_VERSION, "tree_seq": tree_seq,
                          "branch": branch, "after_seq": after_seq, "offset": offset, "limit": limit,
                          "nodes": entries, "more": more, "next_after_seq": next_after, "next_offset": next_offset,
                          "head": head, "refs": refs})

    def _parents_first(self, ids: list[str]) -> list[str]:
        """``ids`` ordered so that a node's parents among them come before it (ties by node id)."""
        wanted, done, out = set(ids), set(), []
        for start in sorted(ids):
            stack = [(start, False)]
            while stack:
                node_id, expanded = stack.pop()
                if node_id in done:
                    continue
                if expanded:
                    done.add(node_id)
                    out.append(node_id)
                    continue
                stack.append((node_id, True))
                try:
                    parents = self._node(node_id)["identity"].get("parents") or []
                except wc.WorkflowError:
                    parents = []
                stack.extend((p, False) for p in sorted(parents, reverse=True) if p in wanted and p not in done)
        return out

    def read_node(self, node_id: str) -> dict:
        if not valid_node_id(node_id):
            raise TreeSourceError("NODE_NOT_FOUND", f"not a node id: {str(node_id)[:80]!r}", 404)
        try:
            return self._node(node_id)
        except wc.WorkflowError as exc:
            if exc.code == "TREE_OBJECT_MISSING":
                raise TreeSourceError("NODE_NOT_FOUND", f"no node {node_id} in the design tree", 404,
                                      node_id=node_id) from None
            raise TreeSourceError(exc.code, str(exc), 422, node_id=node_id) from None

    def node(self, node_id: str) -> dict:
        """The node document with its summary, render source (resolved now) and run status."""
        node = self.read_node(node_id)
        view = self.view(node_id)
        return json_safe({"schema": TREE_NODE_SCHEMA, "schema_version": TREE_SCHEMA_VERSION, "node_id": node_id,
                          "tree_seq": self.tree_seq, "node": node, "summary": self.summary(node_id, node),
                          "render": view.render(), "run_status": self.run_status(node_id),
                          "provenance": self.recorded(node_id),
                          "links": {"audit": f"/audit?node={node_id}{self.node_suffix}",
                                    "scene": f"/api/tree/node/{node_id}/scene{self.node_query}",
                                    "snapshot": f"/api/tree/node/{node_id}/snapshot{self.node_query}"}})

    # -- live attempts --------------------------------------------------------------------------------------------

    def linked_attempts(self, node_id: str) -> list[dict]:
        if self.attempts is None:
            return []
        try:
            found = self.attempts(node_id)
        except Exception:  # noqa: BLE001 - the hub is closing
            return []
        return [a for a in found if isinstance(a, dict)]

    def run_status(self, node_id: str) -> dict:
        attempts = self.linked_attempts(node_id)
        running = [a for a in attempts if a.get("end") is None and a.get("status") == "running"]
        state = "running" if running else "finished" if any(a.get("end") is not None for a in attempts) else "none"
        return json_safe({"state": state, "attempts": [
            {"attempt_key": a.get("attempt_key"), "status": a.get("status"), "result_state": a.get("result_state"),
             "run_dir": a.get("run_dir"), "finished_t": a.get("finished_t"),
             "audit": f"/audit?stream={a.get('attempt_key')}"} for a in attempts]})

    def _run_candidates(self, node_id: str) -> list[dict]:
        """Ended linked attempts with a run directory, newest end first."""
        ended = [a for a in self.linked_attempts(node_id) if a.get("end") is not None and isinstance(a.get("run_dir"),
                                                                                                    str)]
        return sorted(ended, key=lambda a: (a.get("finished_t") or 0.0, a.get("attempt_key") or ""), reverse=True)

    # -- render sources -------------------------------------------------------------------------------------------

    def view(self, node_id: str) -> NodeView:
        """The node's view: the open one while it still holds, else resolved now (run, archived, preview)."""
        node = self.read_node(node_id)
        candidates = self._candidates(node_id)
        with self._lock:
            if self._closed:
                raise TreeSourceError("VIEWER_CLOSING", "the viewer is stopping", 503)
            view = self._views.get(node_id)
            if view is not None and not view.stale() and view.candidates == candidates:
                view.used = time.monotonic()
                return view
        with self._build_lock:
            with self._lock:
                view = self._views.get(node_id)
                if view is not None and not view.stale() and view.candidates == candidates:
                    view.used = time.monotonic()
                    return view
                self._view_key += 1
                key = self._view_key
            built = self._resolve(node_id, node, key, candidates)
            evicted: list[NodeView] = []
            with self._lock:
                if self._closed:
                    evicted.append(built)
                else:
                    old = self._views.pop(node_id, None)
                    if old is not None:
                        evicted.append(old)
                    self._views[node_id] = built
                    # a soft limit: only views no open page follows are evicted (least recently used first), never the
                    # one just built; evicting a followed view would close its stream, whose reconnect would rebuild
                    # it and evict another, a loop with more pages open than the limit
                    while len(self._views) > self.node_views:
                        idle = [k for k, v in self._views.items() if k != node_id and not v.in_use()]
                        if not idle:
                            break
                        lru = min(idle, key=lambda k: self._views[k].used)
                        evicted.append(self._views.pop(lru))
            for item in evicted:
                item.close()
            if built.closed:
                raise TreeSourceError("VIEWER_CLOSING", "the viewer is stopping", 503)
            return built

    def _candidates(self, node_id: str) -> tuple[str, ...]:
        """The linked ended attempts' runs, ends and bindings: a change (a new attempt, an end, a rebind) resolves the
        node again (so a preview or archived view becomes the run once a linked attempt ends)."""
        return tuple(json.dumps(json_safe([a.get("attempt_key"), a.get("run_dir"), a.get("end"),
                                           a.get("bound_sha256")]), sort_keys=True)
                     for a in self._run_candidates(node_id))

    def find_view(self, node_id: str) -> NodeView | None:
        with self._lock:
            return self._views.get(node_id)

    def find_cached(self, snapshot_id: str) -> BuiltSnapshot | None:
        with self._lock:
            views = list(self._views.values())
        for view in views:
            built, _cur, _rev = view.state.get_cached_snapshot(snapshot_id=snapshot_id)
            if built is not None:
                return built
        return None

    def _check_views(self) -> None:
        """Drop the views that no longer hold: a run view whose directory changed, any view whose linked attempts
        changed. Their state closes (an open audit page reconnects) and the next request resolves the node again;
        nothing is built here, so the poller never waits on the build lock and tree events are never delayed."""
        with self._lock:
            views = list(self._views.items())
        dropped = []
        for node_id, view in views:
            if view.stale() or view.candidates != self._candidates(node_id):
                dropped.append((node_id, view))
        with self._lock:
            dropped = [(node_id, view) for node_id, view in dropped if self._views.get(node_id) is view]
            for node_id, _view in dropped:
                del self._views[node_id]
        for _node_id, view in dropped:
            view.close()

    def _resolve(self, node_id: str, node: dict, key: int, candidates: tuple[str, ...]) -> NodeView:
        tried: list[dict] = []
        view = self._run_view(node_id, node, key, tried)
        if view is None:
            view = self._archived_view(node_id, node, key, tried)
        if view is None:
            view = self._preview_view(node_id, node, key, tried)
        view.candidates = candidates
        return view

    def run_problem(self, node: dict, run_dir: Path) -> str | None:
        """Why ``run_dir`` does not hold the node's run (None when it does): its manifest is the archived
        ``run.manifest`` (when archived) and states the node's Project, and its ``project.json`` is the node's
        object, as the manifest lists it."""
        identity = node["identity"]
        project = identity["project"]
        try:
            manifest_bytes = bounded_read(run_dir / "manifest.json", limit=MAX_RUN_FILE_BYTES)
            project_bytes = bounded_read(run_dir / "project.json", limit=MAX_RUN_FILE_BYTES)
        except TreeSourceError as exc:
            return "RUN_MISSING" if exc.code == "ARTIFACT_MISSING" else "RUN_UNREADABLE"
        archived = [ref for ref in identity.get("artifacts") or () if isinstance(ref, dict)
                    and ref.get("role") == RUN_MANIFEST_ROLE]
        if archived and hashlib.sha256(manifest_bytes).hexdigest() not in {ref.get("sha256") for ref in archived}:
            return "RUN_REPLACED"
        try:
            manifest = json.loads(manifest_bytes)
        except (UnicodeDecodeError, ValueError, RecursionError):
            return "RUN_UNREADABLE"
        if _digest(_member(manifest, "project", "project_hash")) != project["hash"]:
            return "RUN_PROJECT_MISMATCH"
        ran = hashlib.sha256(project_bytes).hexdigest()
        files = manifest.get("files") if isinstance(manifest, dict) else None
        listed = next((entry.get("sha256") for entry in files or () if isinstance(entry, dict)
                       and entry.get("name") == "project.json"), None) if isinstance(files, list) else None
        if ran != project["sha256"] or listed != ran:
            return "RUN_PROJECT_MISMATCH"
        return None

    def _run_view(self, node_id: str, node: dict, key: int, tried: list[dict]) -> NodeView | None:
        from ..live.registry import run_binding

        for attempt in self._run_candidates(node_id):
            run_dir = Path(attempt["run_dir"])
            entry: dict[str, Any] = {"source": "run", "run_dir": run_dir.as_posix(),
                                     "attempt_key": attempt.get("attempt_key")}
            binding = run_binding(attempt.get("end"), attempt["run_dir"], attempt.get("bound_sha256"),
                                  attempt.get("bound_document"))
            if binding != "own":
                tried.append({**entry, "code": "RUN_NOT_BOUND", "binding": binding})
                continue
            stats = run_stats(run_dir)
            problem = self.run_problem(node, run_dir)
            if problem is not None:
                tried.append({**entry, "code": problem})
                continue
            copy_path = run_dir / "project.json"
            spec = TargetSpec(kind="project", input_path=copy_path, project_path=copy_path, run_dir=run_dir)
            session = ViewerSession(spec, max_cached_snapshots=2)
            try:
                session.load_initial()
            except Exception as exc:  # noqa: BLE001 - a run that does not build falls through to the next source
                session.close()
                tried.append({**entry, "code": getattr(exc, "code", "RUN_UNREADABLE")})
                continue
            snap = (session.state.envelope().get("snapshot") or {})
            freshness = (snap.get("freshness") or {}).get("state")
            integrity = snap.get("integrity") or {}
            current = (snap.get("result_mode") == "computed_run" and freshness == "CURRENT"
                       and integrity.get("consistent") is True
                       and (snap.get("identity") or {}).get("project_hash") == node["identity"]["project"]["hash"])
            if not current or run_stats(run_dir) != stats:
                session.close()
                tried.append({**entry, "code": "RUN_NOT_CURRENT", "freshness": freshness})
                continue
            return NodeView(node_id, "run", session.state, key=key, label=_project_label("run"), session=session,
                            run_dir=run_dir, run_stats=stats, tried=tried)
        if not tried:
            tried.append({"source": "run", "code": "NO_LINKED_RUN"})
        return None

    def archived_documents(self, node: dict) -> tuple[dict, dict, dict] | str:
        """``(snapshot, scene document, {role: ref})`` of the node's verified viewer artifacts, else a refusal
        code."""
        refs: dict[str, dict] = {}
        for ref in node["identity"].get("artifacts") or ():
            if isinstance(ref, dict) and ref.get("role") in (SCENE_ROLE, SNAPSHOT_ROLE):
                refs.setdefault(ref["role"], ref)
        if set(refs) != {SCENE_ROLE, SNAPSHOT_ROLE}:
            return "NO_ARCHIVED_VIEW"
        documents = {}
        with _DECODE_LOCK:  # one archive decoded at a time: each read and decode is bounded, not their sum
            for role, ref in refs.items():
                try:
                    data = bounded_read(self._artifact_file(ref.get("sha256"), ref.get("ext")),
                                        limit=MAX_ARTIFACT_BYTES, sha256=ref["sha256"], size=ref.get("size"))
                    documents[role] = json.loads(decode(data, gzip=gzip_encoded(ref)))
                except TreeSourceError as exc:
                    return exc.code
                except (UnicodeDecodeError, ValueError, RecursionError):
                    return "ARTIFACT_CORRUPT"
        scene = documents[SCENE_ROLE]
        snapshot = snapshot_of(documents[SNAPSHOT_ROLE])
        if not isinstance(scene, dict) or snapshot is None:
            return "ARCHIVE_INVALID"
        if _member(snapshot, "identity", "project_hash") != node["identity"]["project"]["hash"]:
            return "ARCHIVE_PROJECT_MISMATCH"
        scene_hash = _member(scene, "identity", "scene_content_hash")
        if not isinstance(scene_hash, str) or _member(snapshot, "scene", "scene_content_hash") != scene_hash:
            return "ARCHIVE_SCENE_MISMATCH"
        return snapshot, scene, refs

    def _archived_view(self, node_id: str, node: dict, key: int, tried: list[dict]) -> NodeView | None:
        found = self.archived_documents(node)
        if isinstance(found, str):
            tried.append({"source": "archived", "code": found})
            return None
        snapshot, scene, refs = found
        snapshot = copy.deepcopy(snapshot)
        snap_sha = refs[SNAPSHOT_ROLE]["sha256"]
        snapshot_id = f"tree-{node_id[:16]}-{snap_sha[:12]}"
        snapshot["snapshot_id"] = snapshot_id
        snapshot["revision"] = 1
        scene_block = dict(snapshot["scene"])
        scene_block["document_url"] = f"/api/scene-document?snapshot_id={snapshot_id}"
        scene_block["engine_view_url"] = f"/engine-view/{snapshot_id}/"
        snapshot["scene"] = scene_block
        source = snapshot.get("source")
        source = source if isinstance(source, dict) else {}
        snapshot["source"] = {**source, "kind": "tree_archive", "read_only": True,
                              "tree_node": {"node_id": node_id, "scene_sha256": refs[SCENE_ROLE]["sha256"],
                                            "snapshot_sha256": snap_sha}}
        notices = [n for n in snapshot.get("notices") or () if isinstance(n, dict)]
        notices.append({"level": "info", "code": "TREE_ARCHIVED_EVIDENCE",
                        "message": f"Archived viewer evidence of design-tree node {node_id[:12]} (hash-verified); "
                                   "its run directory is not available."})
        snapshot["notices"] = notices
        state = ViewerState(max_cached_snapshots=1)
        state.publish_snapshot(BuiltSnapshot(snapshot=json_safe(snapshot), scene_document=json_safe(scene),
                                             fingerprint=f"tree-archive:{snap_sha}"))
        return NodeView(node_id, "archived", state, key=key, label=_project_label("archived"), tried=tried)

    def _preview_folder(self, node_id: str) -> Path:
        """A new folder for a node's preview in this tree's temporary folder, which the first preview makes (with the
        record of this Viewer, ``sweep_previews``): a viewer that is killed without one leaves nothing behind."""
        with self._lock:
            if self._closed:
                raise TreeSourceError("VIEWER_CLOSING", "the viewer is stopping", 503)
            if self._temp_root is None:
                root = Path(_tempdir.mkdtemp(prefix=PREVIEW_PREFIX)).resolve()
                try:
                    (root / PREVIEW_OWNER).write_text(json.dumps(_preview_owner()), encoding="utf-8")
                except OSError:
                    shutil.rmtree(root, ignore_errors=True)
                    raise
                self._temp_root = root
            return Path(_tempdir.mkdtemp(prefix=f"{node_id[:12]}-", dir=self._temp_root))

    def _preview_view(self, node_id: str, node: dict, key: int, tried: list[dict]) -> NodeView:
        identity = node["identity"]
        folder = self._preview_folder(node_id)
        state: ViewerState
        session = None
        try:
            project = identity["project"]
            data = bounded_read(self._object_file(project.get("hash")), limit=MAX_ARTIFACT_BYTES,
                                sha256=project["sha256"], size=project.get("size"))
            for resource in identity.get("resources") or ():
                name = resource.get("path") if isinstance(resource, dict) else None
                if not isinstance(name, str) or Path(name).name != name or name in ("", ".", "..", "project.json"):
                    raise TreeSourceError("TREE_OBJECT_CORRUPT", f"resource path {str(name)[:80]!r}", 422)
                blob = bounded_read(self._artifact_file(resource.get("sha256"), st.artifact_ext(name)),
                                    limit=MAX_ARTIFACT_BYTES, sha256=resource["sha256"], size=resource.get("size"))
                (folder / name).write_bytes(blob)
            path = folder / "project.json"
            path.write_bytes(data)
            session = ViewerSession(TargetSpec(kind="project", input_path=path, project_path=path),
                                    max_cached_snapshots=2)
            state = session.state
            try:
                session.load_initial()
            except SnapshotError as exc:
                state.publish_problem(status="error", code=exc.code, message=str(exc), details=exc.details)
            except Exception as exc:  # noqa: BLE001 - reported on the page, like the main session's watcher does
                state.publish_problem(status="error", code="PREVIEW_FAILED", message=str(exc))
        except TreeSourceError as exc:
            state = ViewerState(max_cached_snapshots=1)
            state.publish_problem(status="error", code=exc.code, message=str(exc), details=exc.details)
        return NodeView(node_id, "preview", state, key=key, label=_project_label("preview"), session=session,
                        temp_dir=folder, tried=tried)

    # -- envelopes and artifacts ----------------------------------------------------------------------------------

    def envelope(self, view: NodeView, server_meta: dict) -> dict:
        """The Kit snapshot envelope of a node view, with ``tree`` (node, render source) and, for a preview, a
        labeling notice on its snapshots."""
        envelope = view.state.envelope(server_meta)
        if view.source == "preview":
            for key in ("snapshot", "last_valid_snapshot"):
                snap = envelope.get(key)
                if isinstance(snap, dict):
                    snap = dict(snap)
                    snap["notices"] = [*(snap.get("notices") or []), {
                        "level": "warning", "code": "TREE_GEOMETRY_PREVIEW",
                        "message": f"Project geometry preview of design-tree node {view.node_id[:12]}: no matching "
                                   "run or archived evidence; not a computed result."}]
                    envelope[key] = snap
        envelope["tree"] = {"node_id": view.node_id, "workspace": self.workspace.as_posix(),
                            "tree_seq": self.tree_seq, "render": view.render(),
                            "provenance": self.recorded(view.node_id)}
        return json_safe(envelope)

    @staticmethod
    def _reference(node: dict, sha256: str) -> dict | None:
        """How a node names the artifact (or the resource file) ``sha256``; None when it does not."""
        identity = node["identity"]
        for ref in identity.get("artifacts") or ():
            if ref["sha256"] == sha256:
                return ref
        for ref in identity.get("resources") or ():
            if ref["sha256"] == sha256:
                return {"role": "resource", "sha256": sha256, "size": ref.get("size"),
                        "ext": st.artifact_ext(ref["path"]), "name": ref["path"]}
        return None

    def _artifact_reference(self, sha256: str) -> dict | None:
        """The reference of a stored, valid node that names the artifact ``sha256``; None when no node does. The nodes
        read before are asked first (a client that read the node waits for no other), then the other files, newest
        first, each parsed and checked only when it holds the hash at all."""
        ids = self.store.node_ids()
        with self._lock:
            unread = sorted((node_id for node_id in ids if node_id not in self._read),
                            key=lambda node_id: self._first.get(node_id, (0, None))[0], reverse=True)
            read = [node_id for node_id in ids if node_id in self._read]
        for node_id in [*read, *unread]:
            try:
                if node_id not in self._read:
                    data = self.store._read(self.store.node_path(node_id))
                    if data is None or sha256.encode("ascii") not in data:
                        continue
                ref = self._reference(self._node(node_id), sha256)
            except (OSError, wc.WorkflowError):
                continue  # a node that cannot be read names nothing
            if ref is not None:
                return ref
        return None

    def artifact(self, sha256: str) -> tuple[bytes, dict]:
        """The stored bytes of an artifact a node references (hash-verified, bounded) and its reference."""
        if not valid_node_id(sha256):
            raise TreeSourceError("ARTIFACT_NOT_FOUND", "not an artifact sha256", 404)
        # nothing stored under the hash: refused without looking at a node
        if not any(name.startswith(f"{sha256}.") for name in _names(self.store.artifact_path(sha256, "x").parent)):
            raise TreeSourceError("ARTIFACT_NOT_FOUND", f"artifact {sha256} is not in the store", 404, sha256=sha256)
        ref = self._artifact_reference(sha256)
        if ref is None:
            raise TreeSourceError("ARTIFACT_NOT_FOUND", f"no node references artifact {sha256}", 404, sha256=sha256)
        try:
            data = bounded_read(self._artifact_file(sha256, ref.get("ext")), limit=MAX_ARTIFACT_BYTES,
                                sha256=sha256, size=ref.get("size"))
        except TreeSourceError as exc:
            if exc.code == "ARTIFACT_MISSING":
                raise TreeSourceError("ARTIFACT_NOT_FOUND", f"artifact {sha256} is missing from the store", 404,
                                      sha256=sha256) from None
            raise
        return data, ref


# ------------------------------------------------------------------------------------------------- scopes

#: The store of the workspace's own tree (unscoped history) in ``store`` parameters and group keys.
HISTORY = "~"
SCOPES = ("design", "conversation", "workspace")
TREE_SCOPE_SCHEMA = "os-optics-kit.viewer.tree.scope"
#: Design trees kept open at once (least recently used closed first).
DESIGN_SOURCES = 8
#: Nodes listed per group of a scope document (``truncated`` beyond).
MAX_SCOPE_NODES = 2000
#: A design tree is read again (its journal's last seq) at most this often.
DESIGN_POLL_S = 0.25
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
LINEAGE_MAX = 32


def split_node_ref(value: Any) -> tuple[str, str]:
    """``(node_id, store)`` of a node reference ``<node_id>`` (the workspace's tree: ``HISTORY``) or
    ``<node_id>@<design>``; ``NODE_NOT_FOUND`` for anything else."""
    text = str(value or "")
    node_id, sep, design = text.partition("@")
    if not valid_node_id(node_id) or (sep and not design_scope.DESIGN_ID.fullmatch(design)):
        raise TreeSourceError("NODE_NOT_FOUND", f"not a node reference: {text[:80]!r}", 404)
    return node_id, design if sep else HISTORY


class Scope:
    """A page's scope key: ``scope`` (design | conversation | workspace), ``design`` and the conversation
    (``sessions``: the session and its lineage). ``from_query`` reads it from a request's parameters (None when the
    request names no scope)."""

    def __init__(self, scope: str, design: str | None, sessions: tuple[str, ...]) -> None:
        self.scope, self.design, self.sessions = scope, design, sessions

    @classmethod
    def from_query(cls, params: dict[str, list[str]]) -> "Scope | None":
        scope = next(iter(params.get("scope") or []), None)
        if scope is None:
            return None
        design = next(iter(params.get("design") or []), None) or None
        if scope not in SCOPES:
            raise TreeSourceError("SCOPE_INVALID", f"scope must be one of {', '.join(SCOPES)}", 400)
        if design is not None and not design_scope.DESIGN_ID.fullmatch(design):
            raise TreeSourceError("SCOPE_INVALID", "design= is not a requirement id", 400)
        if scope == "design" and design is None:
            raise TreeSourceError("SCOPE_INVALID", "scope=design names its requirement: add design=<requirement id>", 400)
        sessions = [v for v in [*(params.get("session") or [])[:1], *(params.get("lineage") or [])[:LINEAGE_MAX]]
                    if _SESSION.fullmatch(v)]
        return cls(scope, design, tuple(dict.fromkeys(sessions)))


class ScopedTrees:
    """The design trees of the viewer's workspace by store: ``HISTORY`` (the workspace's own tree, ``base``) and each
    design's (``.os-optics/designs/<id>/``, opened read-only on first use, never created). ``links``: a callable
    giving every live attempt's ``{"session", "design", "node_id"}`` (``LiveHub.links``), or None; the conversation
    scope does not use it (a node is a conversation's by its commit provenance alone).

    ``base``, the tree a request that names no store or scope gets, follows the workspace's current requirement
    (``follow``, checked by the thread ``start`` starts, which also polls ``base``). A page's stream subscribes here, so
    it goes on with the tree that takes its place.

    ``running``: a callable giving the live attempts as the hub's documents (``status``, ``end``, ``design``,
    ``solution``, ``variant``, ...), from which the attempts in progress of each requirement are taken
    (``in_progress``); None: the hub behind ``links`` is asked for its state (``LiveHub.state``), and without a hub no
    attempt is in progress."""

    def __init__(self, base: TreeSource, *, links: Callable[[], list[dict]] | None = None,
                 sources: int = DESIGN_SOURCES, running: Callable[[], list[dict]] | None = None) -> None:
        self.base = base
        self.workspace = base.workspace
        self.links = links
        self.running = running
        self.max_sources = max(1, int(sources))
        self._lock = threading.Lock()
        self._sources: dict[str, TreeSource] = {}  # least recently used first
        self._polled: dict[str, float] = {}
        self._ledgers: dict[str, tuple[Any, bool]] = {}  # store -> its delivery ledger's stat, and whether it is closed
        self._closed = False
        self._provenance: dict[str, tuple[tuple[int, int] | None, dict[str, list[dict]]]] = {}
        self._running: tuple[float, list[dict]] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if base.running is None:
            base.running = self._running_of(base.design or base.store.design or None)

    # -- the tree shown without a scope -------------------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="os-optics-kit-view-tree", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        followed = time.monotonic()
        while not self._stop.wait(self.base.poll_interval):
            try:
                if time.monotonic() - followed >= CHECK_S:
                    followed = time.monotonic()
                    self.follow()
                self.base.poll_once()
            except Exception:  # noqa: BLE001 - a bad read must not end the stream; the next poll retries
                continue

    def follow(self) -> bool:
        """Make the tree of the workspace's current requirement (``current_requirement``) ``base``; True when that
        changed it. The open tree stays while that requirement has no node yet, while its tree cannot be read or its
        team delivery is closed to this session, and when the workspace has no current requirement. The tree that was
        ``base`` stays open as any other tree of the workspace, with the views its Inspect pages follow."""
        design = current_requirement(self.workspace)
        old = self.base
        if design is None or design == (old.design or old.store.design):
            return False
        heads = design_scope.design_dir(self.workspace, design) / "refs" / "heads"
        new = self.source(design) if _names(heads) and not self._closed_to_session(design) else None
        if new is None:
            return False
        with self._lock:
            if self._closed or self._sources.get(design) is not new:
                return False  # stopping, or closed again to make room: the next check opens it
            del self._sources[design]
            new.poll_interval, new.attempts = old.poll_interval, old.attempts
            old.attempts = self._design_attempts(old.design)
            self._sources[old.design or HISTORY] = old
            self.base = new
            old.hand_over(new)
        return True

    def subscribe(self, sub: queue.Queue[Any]) -> None:
        with self._lock:
            self.base.subscribe(sub)

    def unsubscribe(self, sub: queue.Queue[Any]) -> None:
        with self._lock:
            self.base.unsubscribe(sub)

    def hello(self) -> dict:
        return self.base.hello()

    def close(self) -> None:
        """Close every tree but ``base`` (its owner closes it)."""
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        with self._lock:
            self._closed = True
            sources = list(self._sources.values())
            self._sources.clear()
        for source in sources:
            source.close()

    def attempts_in_progress(self) -> list[dict]:
        """Every live attempt that is started and not finished (``in_progress`` entries), read from ``running`` (else
        the hub behind ``links``) at most every ``RUNNING_TTL_S``; [] when neither is there or the read fails."""
        now = time.monotonic()
        with self._lock:
            cached = self._running
        if cached is not None and now - cached[0] < RUNNING_TTL_S:
            return cached[1]
        found: list[dict] = []
        try:
            if self.running is not None:
                found = in_progress(self.running())
            else:
                state = getattr(getattr(self.links, "__self__", None), "state", None)
                if callable(state):
                    cases = (state() or {}).get("cases") or []
                    found = in_progress([attempt for case in cases if isinstance(case, dict)
                                         for attempt in case.get("attempts") or []])
        except Exception:  # noqa: BLE001 - the hub is closing, or a document of another shape: nothing in progress
            found = []
        with self._lock:
            self._running = (now, found)
        return found

    def _running_of(self, design: str | None) -> Callable[[], list[dict]]:
        """The attempts in progress of one requirement (``design`` None: the attempts that name no requirement)."""
        def running() -> list[dict]:
            return [a for a in self.attempts_in_progress() if a.get("design") == design]
        return running

    def _design_attempts(self, design: str | None) -> Callable[[str], list[dict]]:
        def attempts(node_id: str) -> list[dict]:
            found = self.base.attempts(node_id) if self.base.attempts is not None else []
            return [a for a in found if isinstance(a, dict) and a.get("design") == design]
        return attempts

    def source(self, store: str) -> TreeSource | None:
        """The tree of ``store`` (``HISTORY`` or a design id), read up to now; None while that design has no tree (or,
        when ``base`` is a requirement's tree, while the workspace has no workspace-wide tree)."""
        base = self.base
        if store == (base.design or HISTORY):
            return base
        if store != HISTORY and (not isinstance(store, str) or not design_scope.DESIGN_ID.fullmatch(store)):
            raise TreeSourceError("STORE_NOT_FOUND", f"not a requirement id: {str(store)[:80]!r}", 404)
        evicted: list[TreeSource] = []
        with self._lock:
            if self._closed:
                raise TreeSourceError("VIEWER_CLOSING", "the viewer is stopping", 503)
            if store == (self.base.design or HISTORY):  # it took the place of another one meanwhile (``follow``)
                return self.base
            source = self._sources.pop(store, None)
            if source is None:
                root = self._store_root(store)
                if not (root / "VERSION").is_file() or self._closed_to_session(store):
                    return None
                try:
                    # the workspace-wide tree beside a requirement's base: opened as a requirement's is
                    source = TreeSource(self.workspace, store_root=root, design=None if store == HISTORY else store,
                                        attempts=self._design_attempts(None if store == HISTORY else store), checked=True)
                except wc.WorkflowError:
                    return None
                source.running = self._running_of(None if store == HISTORY else store)
                self._polled[store] = time.monotonic()
            self._sources[store] = source
            while len(self._sources) > self.max_sources:
                old = next(iter(self._sources))
                evicted.append(self._sources.pop(old))
                self._polled.pop(old, None)
            due = time.monotonic() - self._polled.get(store, 0.0) >= DESIGN_POLL_S
            if due:
                self._polled[store] = time.monotonic()
        for old_source in evicted:
            old_source.close()
        if due:
            source.poll_once()  # nobody polls a design tree in the background: it is read when asked
        return source

    def sources(self) -> list[TreeSource]:
        with self._lock:
            return [self.base, *self._sources.values()]

    def _closed_to_session(self, store: str) -> bool:
        """Whether a team delivery keeps this viewer's session out of a tree. Showing a page is no attempt to enter it,
        so nothing is recorded there. The answer is kept until the ledger changes: a page asks often."""
        from ..delivery.portfolio import NAME, closed

        stat = _stat(self._store_root(store) / NAME)
        known = self._ledgers.get(store)
        if known is None or known[0] != stat:
            known = self._ledgers[store] = (stat, closed(
                st.TreeStore._resolved(self.workspace, design=None if store == HISTORY else store)))
        return known[1]

    def find_cached(self, snapshot_id: str) -> BuiltSnapshot | None:
        for source in self.sources()[1:]:
            built = source.find_cached(snapshot_id)
            if built is not None:
                return built
        return None

    # -- what a scope holds ----------------------------------------------------------------------------------------

    def _store_root(self, store: str) -> Path:
        if store == (self.base.design or HISTORY):
            return self.base.store.root
        return self.workspace / st.STORE_DIR if store == HISTORY else design_scope.design_dir(self.workspace, store)

    def _history_shown(self) -> bool:
        """Whether the whole-workspace scope lists the workspace-wide tree: always when it is ``base``; beside a
        requirement's base, once it exists."""
        return self.base.design is None or (self._store_root(HISTORY) / "VERSION").is_file()

    def _stores(self) -> list[str]:
        """Every tree of the workspace: ``HISTORY`` and each design folder holding a tree (registered or not)."""
        folder = self.workspace / design_scope.STORE_DIR / design_scope.DESIGNS_DIR
        try:
            names = sorted(name for name in os.listdir(folder) if design_scope.DESIGN_ID.fullmatch(name))
        except OSError:
            names = []
        return [HISTORY, *(name for name in names if (folder / name / "VERSION").is_file())]

    def provenance(self, store: str) -> dict[str, list[dict]]:
        """The provenance records of a store's tree by node, read again when its file changed."""
        path = self._store_root(store) / st.PROVENANCE_FILE
        stat = _stat(path)
        with self._lock:
            cached = self._provenance.get(store)
        if cached is not None and cached[0] == stat:
            return cached[1]
        found = st.read_provenance_file(path) if stat is not None else {}
        with self._lock:
            self._provenance[store] = (stat, found)
        return found

    def _own_links(self, scope: Scope) -> dict[str, set[str]]:
        """store -> the node ids the conversation committed (``conversation`` scope): a provenance record of the node
        whose ``actor.root`` is one of the scope's sessions. Nothing else makes a node a conversation's."""
        out: dict[str, set[str]] = {}
        if not scope.sessions:
            return out
        wanted = set(scope.sessions)
        for store in self._stores():
            for node_id, records in self.provenance(store).items():
                if wanted.intersection(conversations_of(records)):
                    out.setdefault(store, set()).add(node_id)
        return out

    def plan(self, scope: Scope) -> list[dict]:
        """The groups of a scope, in display order: ``{"store", "design", "title", "historical", "only",
        "requirement"}`` (``only``: the node ids listed, None for the store's whole tree; ``requirement``:
        ``requirement_summary``, None for the workspace-wide tree; ``title``: the registration's title, else the
        requirement's name)."""
        def group(store: str, doc: dict | None, only: set[str] | None) -> dict:
            design = None if store == HISTORY else store
            requirement = requirement_summary(doc, design)
            return {"store": store, "design": design,
                    "title": (doc or {}).get("title") or (requirement or {}).get("name"),
                    "historical": store == HISTORY, "only": only, "requirement": requirement}

        if scope.scope == "design":
            return [group(scope.design or "", design_scope.read_design(self.workspace, scope.design or ""), None)]
        if scope.scope == "workspace":
            return [*(group(doc["id"], doc, None) for doc in design_scope.list_designs(self.workspace)),
                    *([group(HISTORY, None, None)] if self._history_shown() else [])]
        own = self._own_links(scope)
        return [group(store, design_scope.read_design(self.workspace, store) if store != HISTORY else None,
                      own[store]) for store in sorted(own, key=lambda k: (k == HISTORY, k))]

    def allowed(self, scope: Scope, store: str, node_id: str | None = None) -> bool:
        """Whether a scope shows ``store`` (and the node ``node_id`` of it)."""
        for group in self.plan(scope):
            if group["store"] == store:
                return node_id is None or group["only"] is None or node_id in group["only"]
        return False

    def _group(self, plan: dict, *, nodes: bool) -> dict:
        source = self.source(plan["store"])
        out = {key: plan[key] for key in ("store", "design", "title", "historical", "requirement")}
        out.update({"read_only": True, "listed": plan["only"] is not None, "exists": source is not None,
                    "tree_seq": 0, "refs": {}, "head": None, "truncated": False, "node_count": 0})
        if source is None:
            # no tree yet: a first run in progress still shows on its solution
            out.update(solutions_document(None, self._running_of(plan["design"])(), default=False))
            out["basis"] = None
            if nodes:
                out["nodes"] = []
            return out
        out.update(source.solutions())
        out["basis"] = source.view_basis()
        refs = source.refs()
        out["tree_seq"] = refs["tree_seq"]
        if plan["only"] is None:
            out["refs"], out["head"] = refs["refs"], refs["head"]
        else:
            out["only"] = sorted(plan["only"])
        window, total = source.newest(MAX_SCOPE_NODES)
        out["node_count"] = len(plan["only"]) if plan["only"] is not None else total
        out["truncated"] = plan["only"] is None and total > MAX_SCOPE_NODES  # with or without the nodes themselves
        if nodes:
            entries: list[dict] = []
            if plan["only"] is not None or total > MAX_SCOPE_NODES:
                # a listed group; or a tree larger than a document holds: its newest nodes (its solutions, their
                # counts and their newest milestones are in ``solutions`` whatever its size)
                labels = source.tree_view()["labels"]
                for node_id in (sorted(plan["only"]) if plan["only"] is not None else window):
                    try:
                        entries.append(source.summary(node_id, labels=labels))
                    except wc.WorkflowError:
                        continue
            else:
                after, offset = 0, 0
                while len(entries) < MAX_SCOPE_NODES:
                    page = source.nodes(after_seq=after, limit=MAX_LIMIT, offset=offset)
                    entries.extend(page["nodes"])
                    if not page["more"]:
                        break
                    after, offset = page["next_after_seq"], page["next_offset"]
            out["truncated"] = out["truncated"] or len(entries) > MAX_SCOPE_NODES
            out["nodes"] = entries[:MAX_SCOPE_NODES]
        return out

    def document(self, scope: Scope, *, nodes: bool = True) -> dict:
        """The scope's tree: ``{"scope", "design", "sessions", "groups", "fingerprint"}``, each group with its refs,
        HEAD, ``requirement``, ``solutions`` (``solutions_document``: also ``chosen``, ``unassigned``, ``counts``,
        ``running``), ``node_count`` and (``nodes``) node summaries: every node of a tree of up to ``MAX_SCOPE_NODES``
        nodes, else its newest ones (``truncated``). ``fingerprint`` changes whenever what the scope shows may have:
        a commit, a ref, a provenance record, a mark, a solution record, the requirement's registration, a run that
        starts or ends."""
        plans = self.plan(scope)
        with self._lock:
            # one document never closes a tree it still has to read: a workspace of more requirements than
            # DESIGN_SOURCES would otherwise reopen every tree on every whole-workspace read
            self.max_sources = max(self.max_sources, sum(plan["store"] != HISTORY for plan in plans))
        groups = [self._group(plan, nodes=nodes) for plan in plans]
        # a provenance record (a repeat commit by another conversation moves no ref) changes what a group shows too;
        # so do a mark, a solution record, the requirement's registration and a run that starts or ends
        basis = [[g["store"], g["title"], g["exists"], g["tree_seq"], g["refs"], g["head"], g.get("only"),
                  _stat(self._store_root(g["store"]) / st.PROVENANCE_FILE), g.pop("basis"), g["requirement"],
                  g["running"], [[s.get("name"), [r.get("attempt_key") for r in s["running"]]]
                                 for s in g["solutions"] if s["running"]]] for g in groups]
        fingerprint = hashlib.sha256(json.dumps(json_safe(basis), sort_keys=True).encode("utf-8")).hexdigest()[:32]
        return json_safe({"schema": TREE_SCOPE_SCHEMA, "schema_version": TREE_SCHEMA_VERSION, "read_only": True,
                          "scope": scope.scope, "design": scope.design, "sessions": list(scope.sessions),
                          "fingerprint": fingerprint, "groups": groups})
