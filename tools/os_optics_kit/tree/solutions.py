"""Solutions, marks and the state of a requirement's tree: the read side. Read-only, lock-free, engine-free, and never
raising for a damaged file (a record or a line that cannot be used is skipped). ``tree.api`` holds the writers.

A *solution* is a named line of development of a requirement; it and the branch ``refs/heads/<name>`` are the same
thing. Beside the store's own files (``store`` module docstring) a tree root holds::

    solutions/<name>.json   one immutable solution record, published no-clobber like a node (``SOLUTION_SCHEMA``)
    marks.jsonl             append-only marks, one JSON object per line, appended under the tree lock

Solution record::

    {"schema": "os-optics-kit.tree.solution", "v": 1, "name": "b2", "title": "Custom asphere" | null,
     "from": {"node": "<node id>"} | null, "created_by": <provenance actor> | null, "created_at": "<ISO>Z",
     "origin": "start" | "commit"}

``from`` null: the solution starts from the requirement (its first node has no parent). A record is never rewritten:
a new title or a status is a mark. A tree without records (every tree of an earlier kit) has *derived* solutions, on
read only: every branch in ``refs/heads`` and every branch a ``commit`` event or a provenance record names; ``from``
is the first parent of the solution's first node when that parent belongs to another solution (for a branch that has
no node of its own yet, the node the branch points at). A derived solution is written as a record when something
commits to it, never by a read.

A node's solution is the branch of its first commit (the journal's ``commit`` event, else its first provenance record);
a node nothing names is unassigned. Its *ordinal* is its 1-based position among the nodes of its solution, oldest
first, counted over every node the journal names (a node a gc removed keeps its number, so labels never shift), and
its *label* is ``<solution>·<ordinal>``.

Marks (``marks.jsonl``), folded in file order::

    {"v": 1, "kind": "solution.status", "solution": N, "status": "active|abandoned|chosen", "reason": T|null,
     "actor": A|null, "at": TS}
    {"v": 1, "kind": "solution.title", "solution": N, "title": T, "actor": A|null, "at": TS}
    {"v": 1, "kind": "node.mark", "node": ID, "mark": "milestone|delivery", "on": true|false, "message": T|null,
     "actor": A|null, "at": TS}

Status: the newest record of a solution wins; none: ``active``. At most one solution is ``chosen``: the newest
``chosen`` record wins and an earlier chosen solution reads ``active`` again. Milestone of a node: its newest
``node.mark milestone`` record when it has one; without one, a node is a milestone unless every provenance record of
it is automatic (``"auto": true``: a commit the Kit made for a finished run, nobody asked for). So every node
committed on purpose, the nodes of earlier kits included, is a milestone, and the mark can be withdrawn.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from typing import Any, Iterable

from .. import design_scope
from .. import workflow_common as wc
from .._filelock import sharing_retry
from . import store as st

SOLUTION_SCHEMA = "os-optics-kit.tree.solution"
SOLUTION_VERSION = 1
MARK_VERSION = 1
#: A solution's states (``solution.status`` marks); none recorded: ``active``.
STATUSES = ("active", "abandoned", "chosen")
#: The marks a node can carry (``node.mark``).
NODE_MARKS = ("milestone", "delivery")
ORIGINS = ("start", "commit")
#: The name a tree's first solution takes when none is given.
FIRST_SOLUTION = "s1"
TITLE_MAX = 200
REASON_MAX = 1000
MESSAGE_MAX = 1000
#: Largest marks file a reader reads (a larger one reads as no marks).
MAX_MARKS_BYTES = 16 * 1024 * 1024
#: Largest journal (all segments together) the solution readers read; past it the newest bytes are not read.
MAX_JOURNAL_BYTES = 512 * 1024 * 1024
#: ``overview`` bounds: solutions listed, milestones a solution, metric items a solution, nodes scanned for metrics,
#: conversations a solution.
MAX_SOLUTIONS = 200
MILESTONES = 20
METRIC_ITEMS = 24
METRIC_NODES = 200
#: Node documents ``overview`` reads for metrics in all (each solution gets what is left, at most ``METRIC_NODES``).
METRIC_READS = 2000
CONVERSATIONS = 50
LABEL_SEPARATOR = "\u00b7"


# --------------------------------------------------------------------------------------------- solution records

def solution_problem(record: Any, name: str | None = None) -> str | None:
    """The first field of a solution record that breaks its shape (None when it holds); ``name``: the name its file
    gives it."""
    if not isinstance(record, dict) or record.get("schema") != SOLUTION_SCHEMA or record.get("v") != SOLUTION_VERSION:
        return "schema"
    if st.branch_problem(record.get("name")) is not None or (name is not None and record["name"] != name):
        return "name"
    title = record.get("title")
    if title is not None and not (isinstance(title, str) and len(title) <= TITLE_MAX):
        return "title"
    start = record.get("from")
    if start is not None and not (isinstance(start, dict) and isinstance(start.get("node"), str)
                                  and st.HEX64.fullmatch(start["node"])):
        return "from"
    actor = record.get("created_by")
    if actor is not None and not (isinstance(actor, dict) and isinstance(actor.get("session"), str)):
        return "created_by"
    if not isinstance(record.get("created_at"), str):
        return "created_at"
    if record.get("origin") not in ORIGINS:
        return "origin"
    return None


def solution_record(name: str, *, title: str | None, start: str | None, actor: dict | None, origin: str,
                    created_at: str | None = None) -> dict:
    """A solution record (module docstring); ``start``: the node it starts from, None: the requirement."""
    return {"schema": SOLUTION_SCHEMA, "v": SOLUTION_VERSION, "name": name, "title": title,
            "from": {"node": start} if start else None, "created_by": actor,
            "created_at": created_at or st.timestamp(), "origin": origin}


def solution_bytes(record: dict) -> bytes:
    """The stored form of a solution record: canonical JSON and a final LF."""
    return (wc.canonical_json(record) + "\n").encode("utf-8")


def _parse_solution(data: bytes | None, name: str) -> dict | None:
    if data is None:
        return None
    try:
        record = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return record if solution_problem(record, name) is None else None


def solution_valid(data: bytes, name: str) -> bool:
    """Whether ``data`` is a valid record of solution ``name`` (the validator of its no-clobber publish)."""
    return _parse_solution(data, name) is not None


def read_solution(store: st.TreeStore, name: str) -> dict | None:
    """The stored record of solution ``name``, or None when there is none (or it cannot be used)."""
    if st.branch_problem(name) is not None:
        return None
    try:
        return _parse_solution(store._read(store.solution_path(name)), name)
    except OSError:
        return None


def read_solutions(store: st.TreeStore) -> dict[str, dict]:
    """``{name: record}`` of the stored solution records, sorted by name (the derived solutions of a tree without
    records are ``solutions_of``'s)."""
    try:
        names = sorted(os.listdir(store.solutions_dir))
    except OSError:
        return {}
    out = {}
    for file_name in names:
        if not file_name.endswith(".json"):
            continue
        record = read_solution(store, file_name[:-5])
        if record is not None:
            out[record["name"]] = record
    return out


# --------------------------------------------------------------------------------------------- marks

def _text(value: Any, limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit


def mark_problem(record: Any) -> str | None:
    """The first field of a mark that breaks its shape (None when it holds)."""
    if not isinstance(record, dict) or record.get("v") != MARK_VERSION:
        return "v"
    kind = record.get("kind")
    if kind in ("solution.status", "solution.title"):
        if st.branch_problem(record.get("solution")) is not None:
            return "solution"
        if kind == "solution.status":
            if record.get("status") not in STATUSES:
                return "status"
            if record.get("reason") is not None and not _text(record["reason"], REASON_MAX):
                return "reason"
        elif not _text(record.get("title"), TITLE_MAX):
            return "title"
    elif kind == "node.mark":
        if not (isinstance(record.get("node"), str) and st.HEX64.fullmatch(record["node"])):
            return "node"
        if record.get("mark") not in NODE_MARKS:
            return "mark"
        if not isinstance(record.get("on"), bool):
            return "on"
        if record.get("message") is not None and not _text(record["message"], MESSAGE_MAX):
            return "message"
    else:
        return "kind"
    actor = record.get("actor")
    if actor is not None and not (isinstance(actor, dict) and isinstance(actor.get("session"), str)):
        return "actor"
    if not isinstance(record.get("at"), str):
        return "at"
    return None


class Marks:
    """The fold of a tree's marks (module docstring). ``status``, ``reason`` and ``title`` of a solution, ``marks``
    of a node, and ``chosen``, the one chosen solution."""

    def __init__(self, records: Iterable[dict] = ()):
        self._status: dict[str, dict] = {}
        self._title: dict[str, dict] = {}
        self._node: dict[str, dict[str, dict]] = {}
        self._chosen: str | None = None
        #: marks folded (lines that could be used)
        self.count = 0
        for record in records:
            self.add(record)

    def add(self, record: dict) -> None:
        """Fold one valid mark (file order)."""
        self.count += 1
        kind = record["kind"]
        if kind == "solution.status":
            name = record["solution"]
            self._status[name] = record
            if record["status"] == "chosen":
                self._chosen = name
            elif self._chosen == name:
                self._chosen = None
        elif kind == "solution.title":
            self._title[record["solution"]] = record
        else:
            found = self._node.setdefault(record["node"], {})
            found.pop(record["mark"], None)  # re-inserted: the marks of a node stay in the order of their records
            found[record["mark"]] = record

    @property
    def chosen(self) -> str | None:
        """The chosen solution (the newest ``chosen`` record, unless that solution got another status since)."""
        return self._chosen

    def status_record(self, name: str) -> dict | None:
        """The record that gives solution ``name`` its status now, None when it reads ``active`` by default."""
        record = self._status.get(name)
        if record is None or (record["status"] == "chosen" and self._chosen != name):
            return None
        return record

    def status(self, name: str) -> str:
        """``active``, ``abandoned`` or ``chosen``."""
        record = self.status_record(name)
        return "active" if record is None else record["status"]

    def reason(self, name: str) -> str | None:
        record = self.status_record(name)
        return None if record is None else record.get("reason")

    def title(self, name: str) -> str | None:
        """The newest title mark of a solution, None when it has none (its record's title then stands)."""
        record = self._title.get(name)
        return None if record is None else record["title"]

    def marks(self, node_id: str) -> dict[str, dict]:
        """``{mark: its newest record}`` of a node (``on`` true or false), in the order of those records (the mark
        recorded last comes last); a mark without a record is absent."""
        return dict(self._node.get(node_id) or {})

    def note(self, node_id: str) -> str | None:
        """What was said when the node got a mark it carries now: the ``message`` of the newest such mark by its
        ``at`` (a milestone and a delivery mark that both have words: the later one's; of one time, the one recorded
        last), None when none has words."""
        said = [(str(record.get("at") or ""), index, record["message"])
                for index, record in enumerate((self._node.get(node_id) or {}).values())
                if record.get("on") and isinstance(record.get("message"), str) and record["message"].strip()]
        return max(said)[2] if said else None

    def marked_nodes(self) -> list[str]:
        """Every node a mark names that has a mark set now (``on`` true)."""
        return [node_id for node_id, found in self._node.items() if any(record["on"] for record in found.values())]

    def named_nodes(self) -> list[str]:
        """Every node a ``node.mark`` record names."""
        return list(self._node)

    def named_solutions(self) -> list[str]:
        """Every solution a status or title mark names."""
        return list(dict.fromkeys([*self._status, *self._title]))


def read_marks_file(path: str | os.PathLike) -> Marks:
    """The fold of a marks file; a missing, unreadable or oversized file reads as no marks."""
    try:
        with sharing_retry(lambda: open(path, "rb")) as handle:
            size = os.fstat(handle.fileno()).st_size
            if size > MAX_MARKS_BYTES:
                return Marks()
            data = handle.read(size)  # the size it has now (never the bound: that much memory would be reserved)
    except OSError:
        return Marks()
    marks = Marks()
    for raw in data.split(b"\n")[:-1]:  # the part after the last newline is unfinished
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if mark_problem(record) is None:
            marks.add(record)
    return marks


def read_marks(store: st.TreeStore) -> Marks:
    """The fold of the tree's ``marks.jsonl`` (``Marks``); no file: no marks."""
    return read_marks_file(store.marks_path)


def node_marks(marks: Marks, node_id: str, records: list[dict] | None) -> tuple[bool, list[str]]:
    """``(milestone, marks set now)`` of a node from the marks and its provenance records (module docstring)."""
    found = marks.marks(node_id)
    explicit = found.get("milestone")
    if explicit is not None:
        milestone = bool(explicit["on"])
    else:
        milestone = not (records and all(record.get("auto") is True for record in records))
    active = [mark for mark in NODE_MARKS
              if (milestone if mark == "milestone" else bool((found.get(mark) or {}).get("on")))]
    return milestone, active


def is_auto(records: list[dict] | None) -> bool:
    """Whether a node was only ever committed automatically (it has provenance and every record is ``auto``)."""
    return bool(records) and all(record.get("auto") is True for record in records or ())


# --------------------------------------------------------------------------------------------- journal

def read_journal(store: st.TreeStore) -> list[dict]:
    """Every complete journal line that is an event object with an integer ``seq``, in seq order (all types). The
    tolerant reader of the solution views: a line that is no event is skipped, never refused."""
    events: dict[int, dict] = {}
    budget = MAX_JOURNAL_BYTES
    try:
        files = [path for _first, path in store._segment_files()]
    except OSError:
        files = []
    for path in [*files, store.events_path]:
        try:
            data = store._read(path)
        except OSError:
            continue
        if not data or len(data) > budget:
            continue
        budget -= len(data)
        for line in data.split(b"\n")[:-1]:
            if not line:
                continue
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                continue
            seq = event.get("seq") if isinstance(event, dict) else None
            if isinstance(seq, int) and not isinstance(seq, bool):
                events[seq] = event
    return [events[seq] for seq in sorted(events)]


@dataclass
class Lines:
    """Which solution each node belongs to (module docstring), from the journal and the provenance."""

    #: node id -> its solution
    solution_of: dict[str, str] = field(default_factory=dict)
    #: solution -> its node ids, oldest first (index + 1 is a node's ordinal)
    nodes: dict[str, list[str]] = field(default_factory=dict)
    #: node id -> {"t", "message", "parents"} of its first commit (parents None when only the provenance names it)
    first: dict[str, dict] = field(default_factory=dict)
    #: solution -> the conversations (``actor.root``) that committed to it, in the order they first did
    conversations: dict[str, list[str]] = field(default_factory=dict)

    def ordinal(self, node_id: str) -> int | None:
        name = self.solution_of.get(node_id)
        return None if name is None else self.nodes[name].index(node_id) + 1

    def label(self, node_id: str) -> str | None:
        name = self.solution_of.get(node_id)
        return None if name is None else f"{name}{LABEL_SEPARATOR}{self.nodes[name].index(node_id) + 1}"


def lines(store: st.TreeStore, *, provenance: dict[str, list[dict]] | None = None,
          events: list[dict] | None = None) -> Lines:
    """The solution of every node the journal or the provenance names. ``provenance`` (``store.read_provenance()``)
    and ``events`` (journal events in seq order) may be passed by a caller that read them already."""
    if provenance is None:
        provenance = store.read_provenance()
    if events is None:
        events = read_journal(store)
    found: dict[str, tuple[tuple[float, int, int], str, dict]] = {}
    clock = 0.0
    for event in events:
        if not isinstance(event, dict) or event.get("type") != "commit":
            continue
        node_id, branch = event.get("node_id"), event.get("branch")
        if not (isinstance(node_id, str) and st.HEX64.fullmatch(node_id)) or st.branch_problem(branch) is not None:
            continue
        clock = max(clock, st.parse_timestamp(event.get("t")))  # journal order is seq order, whatever the clock did
        if node_id in found:
            continue
        parents = event.get("parents")
        seq = event.get("seq")
        found[node_id] = ((clock, 0, seq if isinstance(seq, int) else 0), str(branch), {
            "t": event.get("t") if isinstance(event.get("t"), str) else None,
            "message": event.get("summary") if isinstance(event.get("summary"), str) else None,
            "parents": [p for p in parents if isinstance(p, str)] if isinstance(parents, list) else None})
    for index, (node_id, records) in enumerate(provenance.items()):
        if node_id in found or not records:
            continue
        record = next((r for r in records if isinstance(r.get("branch"), str)), None)
        if record is None:
            continue
        found[node_id] = ((st.parse_timestamp(record.get("at")), 1, index), record["branch"],
                          {"t": record.get("at"), "message": None, "parents": None})
    out = Lines()
    for node_id in sorted(found, key=lambda item: found[item][0]):
        _key, branch, info = found[node_id]
        out.solution_of[node_id] = branch
        out.nodes.setdefault(branch, []).append(node_id)
        out.first[node_id] = info
    for node_id, records in provenance.items():
        name = out.solution_of.get(node_id)
        if name is None:
            continue
        seen = out.conversations.setdefault(name, [])
        for record in records:
            root = (record.get("actor") or {}).get("root")
            if isinstance(root, str) and root and root not in seen and len(seen) < CONVERSATIONS:
                seen.append(root)
    return out


def _node(store: st.TreeStore, node_id: str) -> dict | None:
    """A node document, None when it is missing or damaged."""
    try:
        return store.read_node(node_id)
    except (wc.WorkflowError, OSError, ValueError, KeyError, TypeError):
        return None


def _branches(store: st.TreeStore) -> dict[str, str]:
    """``{branch: node_id}`` of the readable refs (a damaged ref is skipped)."""
    try:
        names = sorted(os.listdir(store.heads))
    except OSError:
        return {}
    out = {}
    for name in names:
        if st.branch_problem(name) is not None:
            continue
        try:
            node_id = store.read_ref(name)
        except (wc.WorkflowError, OSError):
            continue
        if node_id is not None:
            out[name] = node_id
    return out


def _parents(store: st.TreeStore, found: Lines, node_id: str) -> list[str] | None:
    """The parents of a node: what its commit event says, else the stored node; None when neither can be read."""
    parents = (found.first.get(node_id) or {}).get("parents")
    if parents is None:
        node = _node(store, node_id)
        try:
            parents = node["identity"]["parents"] if node is not None else None
        except (KeyError, TypeError):
            parents = None
    return [parent for parent in parents if isinstance(parent, str)] if isinstance(parents, list) else None


def _first_parent(store: st.TreeStore, found: Lines, node_id: str) -> str | None:
    parents = _parents(store, found, node_id)
    return parents[0] if parents else None


def line_of(store: st.TreeStore, found: Lines, head: str | None) -> set[str] | None:
    """The nodes on the line of a branch at ``head``: ``head`` and its ancestors over every parent, from the commit
    events (a stored node is read only where no event names its parents). None when the branch names no node."""
    if not head:
        return None
    seen: set[str] = set()
    stack = [head]
    while stack:
        node_id = stack.pop()
        if node_id in seen:
            continue
        seen.add(node_id)
        stack.extend(parent for parent in _parents(store, found, node_id) or () if parent not in seen)
    return seen


def solutions_of(store: st.TreeStore, *, provenance: dict[str, list[dict]] | None = None,
                 events: list[dict] | None = None, marks: Marks | None = None,
                 found: Lines | None = None) -> dict[str, dict]:
    """Every solution of the tree, stored and derived (module docstring), oldest first::

        {name: {"name", "title", "status", "reason", "from": {"node", "solution"} | None, "head", "registered",
                "origin", "created_at", "created_by", "node_ids": [oldest first, removed ones included]}}

    ``title``: the newest title mark, else the record's; ``head``: the branch's node (None: no node yet);
    ``registered``: whether a record is stored (false: derived); ``from``: where the solution starts: the first
    parent of its first node when that belongs to another line, and before its first node what its record says."""
    if found is None:
        found = lines(store, provenance=provenance, events=events)
    if marks is None:
        marks = read_marks(store)
    records = read_solutions(store)
    refs = _branches(store)
    out: dict[str, dict] = {}
    for name in dict.fromkeys([*records, *refs, *found.nodes]):
        record = records.get(name)
        node_ids = found.nodes.get(name) or []
        head = refs.get(name)
        if record is not None:
            # where a registered solution starts is what its first node says (its first parent, when that is no node
            # of its own): a first commit may name another parent than the record planned (--parent, or the base of a
            # host's working copy), and the record is never rewritten. Without a node yet, or with a first node whose
            # parents cannot be read, the record's ``from`` stands
            start = (record.get("from") or {}).get("node")
            parents = _parents(store, found, node_ids[0]) if node_ids else None
            if parents is not None:
                start = parents[0] if parents and found.solution_of.get(parents[0]) != name else None
            created_at, created_by, origin = record["created_at"], record.get("created_by"), record["origin"]
        else:
            start = _first_parent(store, found, node_ids[0]) if node_ids else head
            if start is not None and found.solution_of.get(start) in (None, name):
                start = None  # a parent of its own line, or of no known line: it starts from the requirement
            created_at = (found.first.get(node_ids[0]) or {}).get("t") if node_ids else None
            created_by, origin = None, None
        out[name] = {
            "name": name, "title": marks.title(name) or (record or {}).get("title"), "status": marks.status(name),
            "reason": marks.reason(name),
            "from": {"node": start, "solution": found.solution_of.get(start)} if start else None, "head": head,
            "registered": record is not None, "origin": origin, "created_at": created_at, "created_by": created_by,
            "node_ids": list(node_ids)}
    position = {node_id: index for index, node_id in enumerate(found.solution_of)}  # commit order, all solutions

    def age(name: str) -> tuple:
        info = out[name]
        first = position.get(info["node_ids"][0], len(position)) if info["node_ids"] else len(position)
        return info["created_at"] is None, str(info["created_at"] or ""), first, name

    return {name: out[name] for name in sorted(out, key=age)}


# --------------------------------------------------------------------------------------------- node labels

def node_labels(store: st.TreeStore, *, provenance: dict[str, list[dict]] | None = None,
                events: list[dict] | None = None, marks: Marks | None = None,
                found: Lines | None = None) -> dict[str, dict]:
    """``{node_id: {"solution", "ordinal", "label", "milestone", "marks", "auto"}}`` of every stored node and every
    node the journal or the provenance names. ``solution``, ``ordinal`` and ``label`` are None for an unassigned
    node; ``marks``: the marks set now (``milestone`` among them when the node is one); ``auto``: the node was only
    ever committed automatically."""
    if provenance is None:
        provenance = store.read_provenance()
    if found is None:
        found = lines(store, provenance=provenance, events=events)
    if marks is None:
        marks = read_marks(store)
    out: dict[str, dict] = {}
    ordinals = {node_id: index + 1 for ids in found.nodes.values() for index, node_id in enumerate(ids)}
    for node_id in dict.fromkeys([*store.node_ids(), *found.solution_of]):
        records = provenance.get(node_id)
        milestone, active = node_marks(marks, node_id, records)
        name = found.solution_of.get(node_id)
        ordinal = ordinals.get(node_id)
        out[node_id] = {"solution": name, "ordinal": ordinal,
                        "label": f"{name}{LABEL_SEPARATOR}{ordinal}" if name is not None else None,
                        "milestone": milestone, "marks": active, "auto": is_auto(records)}
    return out


# --------------------------------------------------------------------------------------------- overview

def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _limits(item: dict) -> tuple[float | None, float | None]:
    """``(lower bound, upper bound)`` a stored metric states (a run's ``minimum``/``maximum`` or ``target_value`` +-
    ``tolerance``; a metrics file's ``min``/``max``)."""
    bounds = item.get("bounds")
    if not isinstance(bounds, dict):
        return None, None
    low: Any = bounds.get("minimum", bounds.get("min"))
    high: Any = bounds.get("maximum", bounds.get("max"))
    target: Any = bounds.get("target_value")
    tolerance: Any = bounds.get("tolerance")
    if _number(target) and _number(tolerance):
        low = target - tolerance if not _number(low) else low
        high = target + tolerance if not _number(high) else high
    return (float(low) if _number(low) else None), (float(high) if _number(high) else None)


def _margin(item: dict, limits: tuple[float | None, float | None] | None = None) -> float | None:
    """How far inside its bounds a metric's value lies (negative: outside), None without a value or bounds.
    ``limits``: the bounds to measure against instead of the item's own."""
    value: Any = item.get("value")
    low, high = _limits(item) if limits is None else limits
    if not _number(value):
        return None
    margins = [*([value - low] if low is not None else []), *([high - value] if high is not None else [])]
    return min(margins) if margins else None


def _better(item: dict) -> str | None:
    """Which direction the stored metric says is better: ``lower`` (only an upper bound), ``higher`` (only a lower
    bound), ``margin`` (both: the larger distance inside the bounds), None when it states no bound."""
    low, high = _limits(item)
    if low is None and high is None:
        return None
    return "margin" if low is not None and high is not None else "lower" if high is not None else "higher"


def _comparable(item: dict) -> bool:
    return _number(item.get("value")) and item.get("value_kind") in (None, "EXACT")


def solution_metrics(store: st.TreeStore, node_ids: list[str], label: Any, *, scan: int = METRIC_NODES) -> dict | None:
    """The target metrics of a solution from its nodes (oldest first; the newest ``scan`` are read)::

        {"node_id", "label", "items": [{"id", "metric", "unit", "value", "value_kind", "status", "better",
                                        "margin", "best": {"node_id", "label", "value", "margin"}}], "scanned"}

    Each item is the metric at the newest node that has metrics. ``better`` and ``best`` are there only where the
    stored metric states a bound (``_better``): ``best`` is the scanned node whose exact value is best in that
    direction, measured against the bounds the newest node states (a target that was changed between two nodes
    does not make an older value under the earlier, looser target the best one); ``best.margin`` is against those
    bounds too. None when no scanned node has metrics."""
    scanned = 0
    newest: tuple[str, list[dict]] | None = None
    history: list[tuple[str, dict[str, dict]]] = []
    for node_id in reversed(node_ids[-scan:] if scan > 0 else node_ids):
        node = _node(store, node_id)
        if node is None:
            continue
        scanned += 1
        try:
            raw = (node["identity"].get("metrics") or {}).get("items") or []
        except (KeyError, TypeError, AttributeError):
            continue
        items = [item for item in raw if isinstance(item, dict) and isinstance(item.get("id"), str)]
        if not items:
            continue
        if newest is None:
            newest = (node_id, items)
        history.append((node_id, {item["id"]: item for item in items}))
    if newest is None:
        return None
    out = []
    for item in newest[1][:METRIC_ITEMS]:
        entry: dict = {key: item.get(key) for key in ("id", "metric", "unit", "value", "value_kind", "status")}
        direction = _better(item)
        if direction is not None:
            limits = _limits(item)
            entry["better"], entry["margin"] = direction, _margin(item)
            best: tuple[float, str, dict] | None = None
            for node_id, items_by_id in history:  # newest first: a tie keeps the newer node
                other = items_by_id.get(item["id"])
                if other is None or not _comparable(other) or other.get("unit") != item.get("unit"):
                    continue
                if direction == "margin":
                    margin = _margin(other, limits)
                    if margin is None:
                        continue
                    score = margin
                else:
                    score = -other["value"] if direction == "lower" else other["value"]
                if best is None or score > best[0]:
                    best = (score, node_id, other)
            if best is not None:
                entry["best"] = {"node_id": best[1], "label": label(best[1]), "value": best[2].get("value"),
                                 "margin": _margin(best[2], limits)}
        out.append(entry)
    return {"node_id": newest[0], "label": label(newest[0]), "items": out, "scanned": scanned}


def requirement_of(store: st.TreeStore) -> dict | None:
    """``{"id", "name", "statement", "created_at", "updated_at"}`` of the requirement whose tree this is, None for the
    workspace-wide tree (and for a requirement whose registration cannot be read)."""
    if not store.design:
        return None
    record = design_scope.read_design(store.workspace, store.design)
    if record is None:
        return None
    view = design_scope.requirement_view(record)
    return {key: view[key] for key in ("id", "name", "statement", "created_at", "updated_at")}


def overview(store: st.TreeStore, *, provenance: dict[str, list[dict]] | None = None,
             events: list[dict] | None = None, milestones: int = MILESTONES, only: str | None = None,
             keep: Iterable[str | None] = ()) -> dict:
    """The state of a requirement's tree in one bounded document (``os-optics-kit node status`` prints it, with the
    runs in progress added)::

        {"status": "COMPLETED", "requirement": {"id", "name", "statement", "created_at", "updated_at"} | None,
         "solutions": [{"name", "title", "status", "reason", "from": {"node", "solution"} | None, "head", "nodes",
                        "registered", "milestone_count", "milestones": [{"node_id", "label", "message", "t",
                        "marks"}], "last": {"node_id", "label", "t", "message"} | None, "metrics": {...} | None,
                        "conversations": [...]}],
         "chosen": NAME | None, "unassigned": {"nodes": n}, "counts": {"nodes", "solutions", "milestones"},
         "truncated": bool, "workspace": "..."}

    ``nodes``: the stored nodes of the solution; ``milestones``: its newest ``milestones`` marked nodes (a milestone
    or a delivery), newest first, ``milestone_count`` the exact number; ``last``: the newest node on the solution's
    line; ``metrics``: ``solution_metrics`` of that line (its ``scanned`` says how many of the newest nodes were
    read: at most ``METRIC_NODES`` a solution and ``METRIC_READS`` a document, handed out to the most recently
    active solutions first; None when none of them has metrics, and with ``"metrics_skipped": true`` on the entry
    when the document's budget was used up before this solution: ask for it alone, ``only``); ``unassigned``: stored
    nodes no solution holds (the nodes of an earlier kit that no commit event names, and what a refused or
    interrupted commit left, until ``gc``); ``conversations``: the conversations (host-attested ``actor.root``) that
    committed to it.

    The line of a solution is its branch's node and that node's ancestors. A node first committed on the solution
    that is not on its line any more (the branch was moved back past it with ``node ref`` or ``node commit
    --parent``) is still counted in ``nodes`` and listed among the milestones with ``"off_line": true``, but it is
    never ``last`` and its metrics are not the solution's; the entry then carries ``"off_line": <how many>``. A
    solution whose line holds no node of its own and whose branch names a node of another solution (``node ref``,
    or a first commit of a state another solution already recorded) has that node as ``last``, with
    ``"shared_with": <that solution>``; ``nodes`` counts its own nodes only.

    At most ``MAX_SOLUTIONS`` solutions are listed (the most recently active, and always those named in ``keep``:
    the caller's current solution; ``truncated`` then, ``counts`` stays exact). ``only``: list that solution alone,
    whatever the bound (the counts stay the whole tree's; an unknown name lists none)."""
    if provenance is None:
        provenance = store.read_provenance()
    found = lines(store, provenance=provenance, events=events)
    marks = read_marks(store)
    known = solutions_of(store, marks=marks, found=found)
    stored = set(store.node_ids())
    labels = {node_id: f"{name}{LABEL_SEPARATOR}{index + 1}" for name, ids in found.nodes.items()
              for index, node_id in enumerate(ids)}

    def when(node_id: str) -> Any:
        return (found.first.get(node_id) or {}).get("t")

    def message(node_id: str) -> Any:
        text = (found.first.get(node_id) or {}).get("message")
        if text is None:
            node = _node(store, node_id)
            try:
                text = node["identity"]["edit"].get("message") if node is not None else None
            except (KeyError, TypeError, AttributeError):
                text = None
            text = text.strip().splitlines()[0][:200] if isinstance(text, str) and text.strip() else None
        return text

    # what every solution holds (from the journal and the marks alone: no node is read here)
    facts: dict[str, dict] = {}
    total_milestones = 0
    for name, info in known.items():
        present = [node_id for node_id in info["node_ids"] if node_id in stored]
        marked = []
        for node_id in present:
            _milestone, active = node_marks(marks, node_id, provenance.get(node_id))
            if active:
                marked.append((node_id, active))
        total_milestones += len(marked)
        head = info["head"] if info["head"] in stored else None
        on_line = line_of(store, found, head)
        line = present if on_line is None else [node_id for node_id in present if node_id in on_line]
        shared = None
        if not line and head is not None and found.solution_of.get(head) not in (None, name):
            line, shared = [head], found.solution_of[head]  # no node of its own on its line: the node it names
        last = line[-1] if line else None
        facts[name] = {"present": present, "marked": marked, "line": line, "last": last, "shared": shared,
                       "off": set(present) - (on_line if on_line is not None else set(present)),
                       "activity": str((when(last) if last else None) or info["created_at"] or "")}

    listed = [name for name in known if only is None or name == only]
    truncated = only is None and len(listed) > MAX_SOLUTIONS
    if truncated:
        kept = [name for name in dict.fromkeys(keep) if name in facts]
        ranked = sorted(listed, key=lambda name: facts[name]["activity"], reverse=True)
        chosen = set([*kept, *(name for name in ranked if name not in kept)][:MAX_SOLUTIONS])
        listed = [name for name in listed if name in chosen]

    # the document's metric reads go to the most recently active solutions first
    budget = METRIC_READS
    metrics_of: dict[str, dict | None] = {}
    skipped: set[str] = set()
    for name in sorted(listed, key=lambda name: facts[name]["activity"], reverse=True):
        scan = min(METRIC_NODES, budget)
        if scan <= 0:
            skipped.add(name)
            continue
        metrics_of[name] = solution_metrics(store, facts[name]["line"], labels.get, scan=scan)
        budget -= (metrics_of[name] or {}).get("scanned", min(scan, len(facts[name]["line"])))

    entries = []
    for name in listed:
        info, fact = known[name], facts[name]
        shown = []
        for node_id, active in reversed(fact["marked"][-milestones:] if milestones > 0 else []):
            note = marks.note(node_id)
            shown.append({"node_id": node_id, "label": labels.get(node_id), "message": note if note is not None
                          else message(node_id), "t": when(node_id), "marks": active,
                          **({"off_line": True} if node_id in fact["off"] else {})})
        last = fact["last"]
        entry = {
            "name": name, "title": info["title"], "status": info["status"], "reason": info["reason"],
            "from": info["from"], "head": info["head"], "nodes": len(fact["present"]),
            "registered": info["registered"], "milestone_count": len(fact["marked"]), "milestones": shown,
            "last": {"node_id": last, "label": labels.get(last), "t": when(last), "message": message(last)}
            if last else None,
            "metrics": metrics_of.get(name),
            "conversations": list(found.conversations.get(name) or [])}
        if name in skipped:
            entry["metrics_skipped"] = True
        if fact["off"]:
            entry["off_line"] = len(fact["off"])
        if fact["shared"]:
            entry["shared_with"] = fact["shared"]
        entries.append(entry)
    assigned = sum(1 for node_id in stored if node_id in found.solution_of)
    return {"status": "COMPLETED", "requirement": requirement_of(store), "solutions": entries,
            "chosen": marks.chosen if marks.chosen in known else None,
            "unassigned": {"nodes": len(stored) - assigned},
            "counts": {"nodes": len(stored), "solutions": len(known), "milestones": total_milestones},
            "truncated": truncated, "workspace": store.workspace.as_posix()}
