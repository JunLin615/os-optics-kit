"""The explicit repair of a tree whose ``VERSION`` or ref files a power loss damaged (``node verify --repair``).

Only small mutable files are written again, each only when the records leave one possible content:

* ``VERSION`` has one possible content. A file that readably states another schema or version is refused.
* ``refs/heads/<name>``: the last journal event of the branch says where it was. That is not enough when a stopped
  writer left an unfinished change of this ref (it held the old or the new node), when a stored node that no event
  names continues the branch (the end of the journal may be lost too), when the journal cannot be read or its end was
  cut off, or when the node is not stored. Then nothing is written: the possible nodes are named and ``node ref NAME NODE`` decides
  (``choose``).
* ``refs/HEAD``: the only solution of the tree, or the last ``head`` event. Otherwise the file is moved aside: a tree
  without HEAD is sound, and the next commit that names its solution writes it.

The damaged bytes are kept beside the file (``TreeStore.set_aside``). Nodes, objects, artifacts and the journal are
only read, except that finishing an interrupted change (``TreeStore.recover``) appends the event it still lacks."""

from __future__ import annotations

from typing import Any

from .. import workflow_common as wc
from . import solutions as sol
from . import store as st

_HEADS = "refs/heads/"
#: Possible nodes a repair names for one branch.
CANDIDATES = 10


def version(store: st.TreeStore, lock_wait_s: float | None = None) -> dict | None:
    """Write a damaged ``VERSION`` again; None when it is sound. Refused as ``check_version`` does when it states
    another schema or version (no lock is taken then: that tree is another kit's)."""
    if not st.version_damaged(store._read(store.version_path) or b""):
        store.check_version()
        return None
    with store.locked(lock_wait_s, recover=False):
        if not st.version_damaged(store._read(store.version_path) or b""):
            return None  # another process repaired it meanwhile
        kept = store.set_aside(store.version_path)
        wc.write_text_atomic(store.version_path, st.VERSION_TEXT, durable=True)
    return {"path": store.rel(store.version_path), "kind": "version", "kept": kept}


def _events(store: st.TreeStore) -> list[dict] | None:
    """Every journal event in seq order, None when the journal is damaged: a line that is no event, a gap, or nothing
    in ``events.jsonl`` although a rotation is always followed by an event."""
    events: dict[int, dict] = {}
    try:
        segments = [path for _first, path in store._segment_files()]
        if segments and not store._read(store.events_path):
            return None
        for path in [*segments, store.events_path]:
            events.update((event["seq"], event) for event in store._read_lines(path))
    except (wc.WorkflowError, OSError):
        return None
    ordered = [events[seq] for seq in sorted(events)]
    return ordered if [event["seq"] for event in ordered] == list(range(1, len(ordered) + 1)) else None


def _recorded(events: list[dict], branch: str) -> str | None:
    """The node the last event of ``branch`` moved it to."""
    event = next((e for e in reversed(events) if e.get("branch") == branch), None)
    value = event.get("new") if event is not None and event.get("type") in ("commit", "ref") else None
    return value if isinstance(value, str) and st.HEX64.fullmatch(value) else None


def _later(store: st.TreeStore, events: list[dict], branch: str, head: str | None) -> list[str]:
    """Stored nodes no event names that may be a later head of ``branch``: a child of ``head``, or a node whose
    provenance says it was committed to the branch."""
    known = {event.get("node_id") for event in events}
    provenance = store.read_provenance()
    found = []
    for node_id in store.node_ids():
        if node_id in known:
            continue
        try:
            parents = store.read_node(node_id)["identity"].get("parents") or ()
        except (wc.WorkflowError, KeyError, TypeError):
            parents = ()
        if (head is not None and head in parents) or any(
                record.get("branch") == branch for record in provenance.get(node_id) or ()):
            found.append(node_id)
    return found


def _branch(store: st.TreeStore, branch: str, events: list[dict] | None, pending: dict | None) \
        -> tuple[str | None, list[str], str]:
    """``(node, possible nodes, why there is not one)`` of a damaged branch file."""
    head = _recorded(events or [], branch)
    if pending and pending["ref"] == _HEADS + branch:
        old, new = pending.get("old"), pending.get("new")
        if old is not None:
            return None, [n for n in (new, old) if n], ("a change of this solution was interrupted, so its branch held "
                                                        "the node before or after it")
        head = new  # the file exists, so the interrupted commit had written its first node
    elif pending == {}:
        return None, [head] if head else [], "an interrupted change left a record that cannot be read"
    elif events is None:
        provenance = store.read_provenance()
        named = [node_id for node_id, records in provenance.items() if store.has_node(node_id)
                 and any(record.get("branch") == branch for record in records)]
        return None, named[::-1], "the event journal is damaged"
    else:
        later = _later(store, events, branch, head)
        if later:
            return None, [*later, *([head] if head else [])], ("stored nodes that no event names may be newer than "
                                                              "the last recorded one")
    if head is None:
        return None, [], "no event names a node of this solution"
    try:
        store.require_closure(head, ancestors=False)  # an ancestor gone missing is verify's finding
    except wc.WorkflowError as exc:
        return None, [], f"its last recorded node {head[:12]} cannot be used ({exc})"
    return head, [head], ""


def _head(store: st.TreeStore, events: list[dict] | None, pending: dict | None) -> str | None:
    """The value ``refs/HEAD`` certainly had, else None. A tree's first HEAD and the one ``solution start`` sets in the
    workspace-wide tree are not journaled, nor is the one written after an earlier repair moved HEAD aside. So with
    several solutions only a ``head`` event that nothing of this can follow tells."""
    if events is None or pending == {} or (pending and pending["ref"] == st.HEAD_REF):
        return None
    records = sol.read_solutions(store)
    names = {ref[len(_HEADS):] for ref in store.ref_names() if ref != st.HEAD_REF} | set(records)
    moves = [event.get("new") for event in events if event.get("type") == "head"]
    if not moves:
        return f"ref: {_HEADS}{names.pop()}" if len(names) == 1 else None
    if any(store.refs.glob("HEAD~damaged*")) or (store.design is None and any(
            record.get("origin") == "start" for record in records.values())):
        return None
    value = moves[-1]
    if not isinstance(value, str) or st.ref_value_problem(f"{value}\n", head=True):
        return None
    return value if value.startswith("ref: ") or store.has_node(value) else None


def refs(store: st.TreeStore, lock_wait_s: float | None = None) -> dict:
    """Restore the damaged refs of ``store`` whose content is certain: ``{"restored": [...], "undecided": [...]}``."""
    restored: list[dict] = []
    undecided: list[dict] = []
    with store.locked(lock_wait_s, recover=False):
        damaged = [ref for ref in store.ref_names() if store.ref_damaged(ref)]
        if not damaged:
            store.recover()
            return {"restored": restored, "undecided": undecided}
        pending = store.pending()
        # an unfinished last line that no intent explains is a lost event: it may have moved any of these refs
        events = None if pending is None and store.partial_line() else _events(store)
        for ref in damaged:
            path, name = store.ref_path(ref), "HEAD" if ref == st.HEAD_REF else ref[len(_HEADS):]
            entry: dict[str, Any] = {"path": store.rel(path), "kind": "ref", "ref": name}
            if ref == st.HEAD_REF:
                value = _head(store, events, pending)
            else:
                value, possible, reason = _branch(store, name, events, pending)
            if value is None and ref != st.HEAD_REF:
                stored = [node_id for node_id in dict.fromkeys(possible) if store.has_node(node_id)][:CANDIDATES]
                commands = [store.command(f"ref {name} {node_id[:12]}") for node_id in stored] or \
                    [store.command(f"ref {name} NODE")]
                undecided.append({**entry, "candidates": stored, "message":
                                  f"{entry['path']} is left as it is: {reason}. Choose its newest node (compare them "
                                  "with 'node show NODE'): " + " or ".join(f"'{command}'" for command in commands)})
                continue
            entry["kept"] = store.set_aside(path)
            store._write_ref(ref, value)
            if value is not None:
                restored.append({**entry, "value": value})
            else:
                undecided.append({**entry, "message": "the records do not say what HEAD named. The tree has no HEAD "
                                  "now: the next commit that names its solution (--branch NAME) writes it"})
        if not any(store.ref_damaged(ref) for ref in damaged):  # else what an interrupted change left is evidence
            store.recover()
    return {"restored": restored, "undecided": undecided}


def choose(store: st.TreeStore, branch: str, node_id: str) -> tuple[str, bool]:
    """``node ref BRANCH NODE`` on a damaged branch file, under the lock and before ``recover``: put back what the
    records say it held, so that the caller's own change is journaled from there. Returns where the damaged file is
    kept, and whether the branch has a value now (false: the records name none, and it is still damaged)."""
    ref = _HEADS + branch
    pending = store.pending()
    if pending and pending["ref"] != ref:
        store.recover()  # another ref's unfinished change comes first (refused when that ref is damaged too)
        pending = None
    elif not pending:  # what is left of an unreadable intent or a lost event: this explicit choice settles it
        store.intent_path.unlink(missing_ok=True)
        store._truncate_partial()
    kept = store.set_aside(store.ref_path(ref))
    if pending:
        before = node_id if node_id in (pending.get("old"), pending.get("new")) else pending.get("old") or \
            pending.get("new")
    else:
        before = _recorded(_events(store) or [], branch)
    if before is not None:
        store._write_ref(ref, before)
    return kept, before is not None
