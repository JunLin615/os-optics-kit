"""Team operations on the journal (``store.py``): the mission ledger, routes, tasks, reviews, briefs and status.

Every function takes ``workspace`` (``store.find_workspace``) and returns a JSON-safe dict with ``status``; a refused
request raises ``workflow_common.WorkflowError`` with a stable code. Engine-free: the design tree is read through its
store only (branch heads and node metrics), never re-evaluated.
"""

from __future__ import annotations

from importlib import resources
import os
from pathlib import Path
import re
from typing import Any, Iterable

from .. import _frontmatter as fm
from .. import design_mode, farema
from .. import design_scope
from .. import workflow_common as wc
from . import evidence as review_evidence
from .store import ACTOR_ENV, _ACTOR_MAX as ACTOR_MAX, TeamStore, actor as host_actor

# ------------------------------------------------------------------------------------------------- vocabulary

#: kinds the user owns: their own words, never rewritten by the team; a source (where the user said it) is required
USER_KINDS = ("requirement", "user-change", "constraint")
#: the team's own working assumptions, evaluation criteria and solution strategies
INTERNAL_KINDS = ("assumption", "criterion", "strategy")
#: what the team learned: facts need evidence, views are interpretations, methods are reusable lessons
KNOWLEDGE_KINDS = ("fact", "view", "method")
KINDS = USER_KINDS + INTERNAL_KINDS + KNOWLEDGE_KINDS
LAYERS = ("final", "proxy", "diagnostic")
ORIGINS = ("user", "external", "internal")
EVIDENCE_STRENGTHS = ("anecdotal", "observed", "paired", "controlled")
ROUTE_STATUSES = ("active", "paused", "stopped")
REVIEW_KINDS = ("optical", "mission")
REVIEW_ROLE = {"optical": "optical-staff", "mission": "mission-staff"}
#: Protocol 2 journals the required stage-two read. Protocol 3 pins briefs, optional input views and judgements.
#: Reviews started by older kits keep the rules under which they were opened.
REVIEW_SEQUENCE = 3
#: What can keep a review from counting as independent; ``status`` reports them as facts, no review is refused for them.
#: The first eight show it is not independent; the last two that the record lacks the evidence to say (``null``).
REVIEW_PROBLEMS = ("self-review", "inherited-context", "reviewer-changed", "history-not-read", "not-staff-reviewer",
                   "other-conversation", "context-not-fresh", "reviewer-not-fresh", "unattested",
                   "attestation-incomplete")
#: The preset an independent reviewer runs under (the agent host attests it as ``actor.preset``).
REVIEWER_PRESET = "os-optics-staff"
#: Ledger kinds that define what the design must achieve: one added (or one superseded) after a review started makes
#: that review stale for the current mandate, however few design commits followed.
MANDATE_KINDS = ("requirement", "user-change", "constraint", "criterion")
ROLES = ("lead", "optical-staff", "mission-staff", "tactical-commander", "secretary")
MAX_TEXT = 4000
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
_SAFE_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def _text(value: Any, what: str, *, limit: int = MAX_TEXT) -> str:
    if not isinstance(value, str) or not value.strip():
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"{what} is empty")
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(value) > limit:
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"{what} is {len(value)} characters; at most {limit} (put a "
                               "longer text in a file and pass --file)", limit=limit)
    return value


def _name(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value) or value.endswith((".", "-")):
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"{what} {value!r}: lowercase letters, digits, '.', '_' and '-', "
                               "starting with a letter or digit, at most 63 characters")
    return value


def _choice(value: Any, choices: Iterable[str], what: str) -> str:
    choices = tuple(choices)
    if value not in choices:
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"{what} {value!r}: one of {', '.join(choices)}",
                               choices=list(choices))
    return value


# ------------------------------------------------------------------------------------------------- state

def fold(events: list[dict]) -> dict:
    """The current state of a journal: requirement, ledger (with supersession), routes, tasks and reviews.

    A journal whose ``seq`` has a gap or whose event lacks a field it needs (a hand edit) is refused as
    ``TEAM_JOURNAL_CORRUPT`` rather than folded into a wrong state."""
    where = [0]
    try:
        for number, event in enumerate(events, start=1):
            where[0] = number
            if event["seq"] != number:
                raise KeyError("seq")
        return _fold(events, where)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise wc.WorkflowError("TEAM_JOURNAL_CORRUPT", f"the team journal cannot be read at event {where[0]} "
                               f"({type(error).__name__}: {error}); restore it from a copy or fix it by hand",
                               seq=where[0]) from None


# Fields each journal event needs, by (type, action); a hand edit that drops one is refused, not folded.
_NEEDS: dict[tuple[str, str | None], tuple[str, ...]] = {
    ("ledger", None): ("id", "kind", "text", "origin"),
    ("route", "open"): ("name",), ("route", "status"): ("name", "status"), ("route", "note"): ("name", "text"),
    ("task", "open"): ("name", "mandate"), ("task", "mandate"): ("name", "mandate"),
    ("task", "handoff"): ("name", "note"), ("task", "instance"): ("name", "label", "phase"),
    ("task", "close"): ("name",),
    ("review", "start"): ("id", "kind", "dir"), ("review", "submit"): ("id", "stage", "file"),
    ("review-history", None): ("id",),
}


def _check_fields(event: dict) -> None:
    kind = event.get("type")
    # an event type this kit does not know is skipped (a newer kit's addition); new facts get new types, never new
    # actions of a known type, so an older kit reading a newer journal skips them instead of refusing it
    if kind not in ("ledger", "route", "task", "review", "review-history"):
        return
    key = (kind, None if kind in ("ledger", "review-history") else event.get("action"))
    if key not in _NEEDS:
        raise ValueError(f"unknown {kind} action {event.get('action')!r}")
    for field in _NEEDS[key]:
        value = event.get(field)
        if field == "note":
            if not isinstance(value, dict) or not isinstance(value.get("path"), str):
                raise KeyError(field)
        elif not isinstance(value, str) or not value:
            raise KeyError(field)


def _fold(events: list[dict], where: list[int]) -> dict:
    state: dict = {"requirement": None, "ledger": {}, "order": [], "routes": {}, "tasks": {}, "reviews": {},
                   "last_seq": 0}
    for event in events:
        where[0] = event["seq"]
        _check_fields(event)
        state["last_seq"] = event["seq"]
        kind = event.get("type")
        if kind == "ledger":
            entry = {k: event[k] for k in event if k not in ("schema", "schema_version", "type")}
            entry["superseded_by"] = None
            state["ledger"][entry["id"]] = entry
            state["order"].append(entry["id"])
            if entry.get("kind") == "requirement":
                state["requirement"] = entry
            old = entry.get("supersedes")
            if old in state["ledger"]:
                state["ledger"][old]["superseded_by"] = entry["id"]
        elif kind == "route":
            name = event["name"]
            if event["action"] == "open":
                state["routes"][name] = {"name": name, "branch": event.get("branch"), "intent": event.get("intent"),
                                         "status": "active", "opened_seq": event["seq"], "opened_t": event["t"],
                                         "tree_seq": event.get("tree_seq", 0),
                                         "history": []}
            route = state["routes"].get(name)
            if route is not None:
                if event["action"] == "status":
                    route["status"] = event["status"]
                route["history"].append({k: event.get(k) for k in ("seq", "t", "action", "status", "reason", "text",
                                                                    "spent", "by") if event.get(k) is not None})
        elif kind == "task":
            name = event["name"]
            if event["action"] == "open":
                state["tasks"][name] = {"name": name, "role": event.get("role"), "status": "open",
                                        "mandates": [], "handoffs": [], "instances": [], "result": None,
                                        "opened_seq": event["seq"]}
            task = state["tasks"].get(name)
            if task is None:
                continue
            if event["action"] in ("open", "mandate"):
                task["mandates"].append({"seq": event["seq"], "text": event["mandate"], "by": event.get("by")})
            elif event["action"] == "handoff":
                task["handoffs"].append({"seq": event["seq"], "note": event["note"], "instance": event.get("instance")})
            elif event["action"] == "instance":
                task["instances"].append({"seq": event["seq"], "label": event["label"], "phase": event["phase"],
                                          "reason": event.get("reason")})
            elif event["action"] == "close":
                task["status"] = "closed"
                task["result"] = event.get("result")
        elif kind == "review":
            rid = event["id"]
            if event["action"] == "start":
                state["reviews"][rid] = {"id": rid, "kind": event["kind"], "focus": event.get("focus"),
                                         "dir": event["dir"], "tree_seq": event.get("tree_seq", 0),
                                         "started_seq": event["seq"], "started_t": event["t"], "initial": None,
                                         "final": None, "sequence": event.get("sequence"),
                                         "basis": event["basis"] if isinstance(event.get("basis"), dict) else None,
                                         "started_by": _actor(event), "history": [], "packets": {}}
                if (event.get("sequence") or 0) >= 3:
                    opened = state["reviews"][rid]
                    opened["packets"]["initial"] = review_evidence.recorded_packet(opened, event, "initial")
            review = state["reviews"].get(rid)
            if review is not None and event["action"] == "submit":
                if event["stage"] not in ("initial", "final"):
                    raise ValueError("unknown review stage")
                if review["packets"] and event["file"] != f"{review['dir']}/{event['stage']}.md":
                    raise ValueError("invalid judgement path")
                review[event["stage"]] = {"seq": event["seq"], "file": event["file"], "actor": _actor(event),
                                          "sha256": event.get("sha256"), "scope_sha256": event.get("scope_sha256")}
        elif kind == "review-history":
            review = state["reviews"].get(event["id"])
            if review is not None:
                if review["packets"] and "history" not in review["packets"]:
                    review["packets"]["history"] = review_evidence.recorded_packet(review, event, "history")
                review["history"].append({"seq": event["seq"], "actor": _actor(event)})
    return state


def _actor(event: dict) -> dict | None:
    """The host-attested writer of ``event`` (``store.actor``), or None when unattested."""
    actor = event.get("actor")
    if isinstance(actor, dict) and isinstance(actor.get("session"), str) and actor["session"]:
        return {k: v for k, v in actor.items() if isinstance(v, str)}
    return None


def _current(state: dict, kinds: Iterable[str]) -> list[dict]:
    kinds = tuple(kinds)
    return [state["ledger"][i] for i in state["order"]
            if state["ledger"][i]["kind"] in kinds and state["ledger"][i]["superseded_by"] is None]


def _refuse_foreign(store: TeamStore, state: dict) -> None:
    """Standalone (no design binding): a brief built from a requirement another conversation recorded would hand
    this conversation that conversation's request and ledger. When the requirement's writer attested a conversation
    (``actor.root``) and the calling process attests a different one, refuse (``REQUIREMENT_FOREIGN``); the same
    conversation, or a record or caller without one, is unchanged. A bound design is its own store: no guard."""
    requirement = state["requirement"]
    if store.design is not None or requirement is None:
        return
    owner = _conversation(_actor(requirement))
    here = (os.environ.get(ACTOR_ENV["root"]) or "").strip()[:ACTOR_MAX]  # as recorded (``store.actor``)
    if owner and here and owner != here:
        raise wc.WorkflowError(
            "REQUIREMENT_FOREIGN", f"the requirement {requirement['id']} of the team record in "
            f"{store.workspace.as_posix()} was recorded by another conversation: its brief would carry that "
            "conversation's request and records. Work in a folder of your own (--workspace DIR), or let the host bind "
            "this conversation to a requirement", id=requirement["id"], workspace=store.workspace.as_posix())


def _store(workspace, *, require: bool = True, review: str | None = None) -> TeamStore:
    store = TeamStore(workspace, review=review)
    if require:
        store.require()
    return store


def _read_text(text: str | None, file: str | Path | None, what: str, *, limit: int = MAX_TEXT) -> str:
    if (text is None) == (file is None):
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"give the {what} as text or with --file, not both or neither")
    if file is not None:
        path = Path(file)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise wc.WorkflowError("INPUT_MISSING", f"{path.as_posix()} does not exist", path=path.as_posix()) from None
        except UnicodeDecodeError:
            raise wc.WorkflowError("ARGUMENTS_INVALID", f"{path.as_posix()} is not UTF-8 text",
                                   path=path.as_posix()) from None
    return _text(text, what, limit=limit)


# ------------------------------------------------------------------------------------------------- tree (read-only)

def _tree_store(team: TeamStore):
    """The store of the tree the team's commits go to: the bound design's own; outside a host the tree ``node``
    commands use there (the workspace's current requirement, ``.os-optics/current.json``, else the workspace-wide
    tree). Never creates or refuses anything: the caller checks ``version_path``."""
    from ..tree import store as tree_store

    chosen = design_scope.read_current(team.workspace) if not team.design else None
    store = tree_store.TreeStore(team.workspace, design=chosen["requirement"] if chosen else team.design)
    if chosen:
        store.solution = chosen["solution"]
    return store


def _tree(team: TeamStore, *, projects: bool = False) -> dict:
    """``{branches: {name: {node_id, message, metrics}}, commits, seq}`` of the team's design tree (``_tree_store``),
    read through its store without verification; empty when there is no tree. ``projects``: also the Project hash of
    every version and of HEAD (``commit_projects``, ``head_project``), which reads the nodes whose event lacks it."""
    out: dict = {"branches": {}, "commits": 0, "seq": 0}
    try:
        store = _tree_store(team)
        out["requirement"] = store.design
        if not store.version_path.is_file():
            return out
        events = store.read_events(0)
    except (wc.WorkflowError, OSError, ValueError):
        return out
    out["seq"] = max((e.get("seq", 0) for e in events), default=0)
    out["commit_seqs"] = [e["seq"] for e in events if e.get("type") == "commit"]
    out["commits"] = len(out["commit_seqs"])
    # An explicit checkout changes the reviewed baseline without creating a new commit.
    versions = [e for e in events if e.get("type") in ("commit", "ref", "head")]
    out["versions"] = versions
    out["commit_branches"] = [(e["seq"], e.get("branch")) for e in versions if e["type"] != "head"]
    hashes: dict[str, Any] = {}

    def node_hash(event: dict) -> Any:
        if isinstance(event.get("project_hash"), str):  # events of earlier kits: commits only
            return event["project_hash"]
        node_id = event.get("node_id") or event.get("new")
        if not isinstance(node_id, str):
            return None
        if node_id not in hashes:
            try:
                value = store.read_node(node_id)["identity"]["project"]["hash"]
                hashes[node_id] = value if isinstance(value, str) else None
            except (wc.WorkflowError, OSError, ValueError, KeyError, TypeError):
                hashes[node_id] = None
        return hashes[node_id]

    from ..tree.api import _head

    if projects:
        out["commit_projects"] = {e["seq"]: node_hash(e) for e in versions}
    try:
        branch, node = _head(store)
        out.update(head_branch=branch, head_node=node)
        if projects:
            out["head_project"] = node_hash({"node_id": node})
    except (wc.WorkflowError, OSError, ValueError):
        out["head_unreadable"] = True
    for branch, node_id in store.branches().items():
        info: dict = {"node_id": node_id}
        try:
            identity = store.read_node(node_id)["identity"]
            info["message"] = identity.get("edit", {}).get("message")
            items = (identity.get("metrics") or {}).get("items") or []
            info["metrics"] = [{k: m.get(k) for k in ("id", "metric", "value", "unit", "status", "value_kind") if k in m}
                               for m in items[:12]]
        except (wc.WorkflowError, OSError, ValueError, KeyError, TypeError):
            info["unreadable"] = True
        out["branches"][branch] = info
    return out


def _basis(team: TeamStore) -> dict:
    """What a review starts from (``basis``): the working copy's branch (the bound variant; null: the baseline, which
    is the tree HEAD's branch, also for an unbound workspace), that branch's head node when the review starts (null:
    no tree, or the branch has no commit yet) and that node's Project hash (osc1; null when unknown). Read through
    the tree store without verification, like ``_tree``."""
    binding = design_scope.current()
    branch = binding.variant if binding is not None else None
    from ..tree.api import _head

    node = project_hash = None
    try:
        store = _tree_store(team)
        if store.version_path.is_file():
            node = store.read_ref(branch) if branch else _head(store)[1]
            if node is not None:
                value = store.read_node(node)["identity"]["project"]["hash"]
                project_hash = value if isinstance(value, str) else None
    except (wc.WorkflowError, OSError, ValueError, KeyError, TypeError):
        pass
    return {"branch": branch, "node": node, "project_hash": project_hash}


def _selection(tree: dict, basis: dict) -> dict | None:
    """A workspace solution may be selected without moving the tree's symbolic HEAD."""
    if basis["branch"] is not None or tree.get("requirement") is None:
        return None
    return {"requirement": tree["requirement"], "solution": tree.get("head_branch")}


def _review_versions(review: dict, tree: dict) -> list[str | None]:
    """Projects on the reviewed line since capture, the current one last (None where unknown: ``_tree`` without
    ``projects``). A checkout counts only for baseline reviews."""
    seq = review["tree_seq"]
    basis = review.get("basis")
    hashes = tree.get("commit_projects", {})
    if not isinstance(basis, dict):
        return [hashes.get(s) for s in tree.get("commit_seqs", []) if s > seq]
    branch = basis.get("branch")
    if branch is not None:
        return [hashes.get(s) for s, name in tree.get("commit_branches", []) if s > seq and name == branch]

    versions = [e for e in tree.get("versions", []) if e["seq"] > seq]
    saved = review["packets"].get("initial", {}).get("selection")
    node = basis.get("node")
    if saved is not None and saved.get("requirement") != tree.get("requirement"):
        # Different journals have independent sequence numbers. An identical prescription cannot
        # establish that a review concerned this requirement.
        current = tree.get("head_project")
        return [current if current != basis.get("project_hash") else None]
    prefix = "ref: refs/heads/"
    active = tree.get("head_branch")
    if saved is not None:
        active = saved["solution"]
    elif node is not None:
        # A legacy review did not pin the selected solution. The first checkout records its prior HEAD.
        first = next((e for e in versions if e["type"] == "head"), None)
        if first:
            old = first.get("old") or ""
            active = old[len(prefix):] if old.startswith(prefix) else None

    found: list[str | None] = []
    for event in versions:
        if event["type"] == "head":
            new = event.get("new") or ""
            active = new[len(prefix):] if new.startswith(prefix) else None
        elif event.get("branch") != active or active is None:
            continue
        node = event.get("node_id") or event.get("new")
        found.append(hashes.get(event["seq"]))
    # Changing the current solution can leave no event in this tree. Compare the actual selection
    # once, so a normal checkout isn't counted twice and a detached HEAD ignores unrelated commits.
    if tree.get("head_unreadable") or node != tree.get("head_node") or active != tree.get("head_branch"):
        found.append(tree.get("head_project"))
    return found


# ------------------------------------------------------------------------------------------------- init and ledger

def init(*, brief: str | Path | None = None, text: str | None = None, source: str = "user's original request",
         workspace=None) -> dict:
    """Record the user's original request, verbatim, as the project's requirement (once)."""
    store = _store(workspace, require=False)
    body = _read_text(text, brief, "requirement", limit=200_000)
    with store.locked():
        state = fold(store.events())
        if state["requirement"] is not None:
            raise wc.WorkflowError(
                "REQUIREMENT_EXISTS", "the original requirement is already recorded and never rewritten; record what "
                "the user changed with 'team ledger add user-change TEXT --source WHERE'",
                id=state["requirement"]["id"])
        archived = store.archive(body + "\n")
        record = store.append({"type": "ledger", "id": _next_id(state, "L"), "kind": "requirement",
                               "text": body if len(body) <= 600 else body[:600] + " ...", "file": archived,
                               "source": _text(source, "source", limit=300), "origin": "user"})
    return {"status": "COMPLETED", "id": record["id"], "seq": record["seq"], "file": archived["path"],
            "workspace": store.workspace.as_posix(), **store.trial.metadata()}


def _next_id(state: dict, prefix: str) -> str:
    if prefix == "L":
        return f"L{len(state['ledger']) + 1}"
    if prefix == "R":
        return f"R{len(state['reviews']) + 1}"
    raise AssertionError(prefix)


def ledger_add(kind: str, text: str | None = None, *, file: str | Path | None = None, source: str | None = None,
               origin: str | None = None, layer: str | None = None, evidence: list[str] | None = None,
               supersedes: str | None = None, by: str | None = None, conditions: str | None = None,
               strength: str | None = None, counterexamples: list[str] | None = None, node: str | None = None,
               rule: str | None = None, workspace=None) -> dict:
    """Append one ledger entry (module docstring of ``team_tool`` lists the rules per kind)."""
    _choice(kind, KINDS, "kind")
    if kind == "requirement":
        raise wc.WorkflowError("ARGUMENTS_INVALID", "the original requirement is recorded once with 'team init'; "
                               "use kind user-change for what the user changed")
    store = _store(workspace, require=False)
    body = _read_text(text, file, f"{kind} text")
    entry: dict = {"type": "ledger", "kind": kind, "text": body}
    if origin is None:
        origin = "user" if kind in ("user-change",) else "external" if kind == "constraint" else "internal"
    entry["origin"] = _choice(origin, ORIGINS, "origin")
    if kind in USER_KINDS and origin == "internal":
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"a {kind} comes from the user or an external party, not the team")
    if kind in INTERNAL_KINDS and origin != "internal":
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"a {kind} is the team's own and revisable; record what the user "
                               "or an external party requires as user-change or constraint, with --source")
    if origin in ("user", "external") and not source:
        raise wc.WorkflowError("SOURCE_REQUIRED", f"a {kind} with origin {origin} needs --source (where the user or "
                               "the external party stated it); the team's own choices are origin internal")
    if source:
        entry["source"] = _text(source, "source", limit=300)
    if layer is not None:
        entry["layer"] = _choice(layer, LAYERS, "layer")
    evidence = [_text(e, "evidence", limit=300) for e in (evidence or [])]
    if kind == "fact" and not evidence:
        raise wc.WorkflowError("EVIDENCE_REQUIRED", "a fact needs --evidence (a node id, run folder or file); an "
                               "interpretation without evidence is a view")
    if evidence:
        entry["evidence"] = evidence
    if kind != "method" and (node is not None or rule is not None):
        raise wc.WorkflowError("ARGUMENTS_INVALID", "--node and --rule describe the context of a method only")
    if rule is not None:
        entry["rule"] = _text(rule, "historical evaluation rule", limit=300)
    if kind == "method":
        if not conditions or not strength:
            raise wc.WorkflowError("ARGUMENTS_INVALID", "a method needs --conditions (where it applies) and "
                                   f"--strength ({', '.join(EVIDENCE_STRENGTHS)})")
    if conditions is not None:
        entry["conditions"] = _text(conditions, "conditions", limit=1000)
    if strength is not None:
        entry["strength"] = _choice(strength, EVIDENCE_STRENGTHS, "strength")
    if counterexamples:
        entry["counterexamples"] = [_text(c, "counterexample", limit=1000) for c in counterexamples]
    if by is not None:
        entry["by"] = _text(by, "author", limit=80)
    store.require()
    with store.locked():
        state = fold(store.events())
        if node is not None:
            from .. import tree

            design = _tree_store(store).design
            node_id = tree.resolve(node, workspace=store.workspace, requirement=design)
            verified = tree.verify(node_id, workspace=store.workspace, requirement=design, engine=False)
            if not verified["ok"]:
                raise wc.WorkflowError("METHOD_EVIDENCE_INVALID", "the method's source node did not verify",
                                       node_id=node_id, verification=verified)
            entry["node"] = {"id": node_id, "requirement": design}
        if supersedes is not None:
            old = state["ledger"].get(supersedes)
            if old is None:
                raise wc.WorkflowError("ENTRY_NOT_FOUND", f"no ledger entry {supersedes}", id=supersedes)
            if old["superseded_by"] is not None:
                raise wc.WorkflowError("ENTRY_SUPERSEDED", f"{supersedes} was already superseded by "
                                       f"{old['superseded_by']}; supersede the current entry", id=supersedes,
                                       current=old["superseded_by"])
            if old["kind"] == "requirement":
                raise wc.WorkflowError("REQUIREMENT_IMMUTABLE", "the original requirement is never superseded; record "
                                       "the user's change as kind user-change")
            if old["kind"] in USER_KINDS and (kind not in USER_KINDS or entry["origin"] == "internal"):
                raise wc.WorkflowError("USER_RECORD_PROTECTED", f"{supersedes} is the user's or an external party's "
                                       f"({old['kind']}); only a {old['kind']} or user-change with its own --source "
                                       "can replace it, never a team record", id=supersedes)
            entry["supersedes"] = supersedes
        entry["id"] = _next_id(state, "L")
        record = store.append(entry)
    return {"status": "COMPLETED", "id": record["id"], "kind": kind, "seq": record["seq"],
            **({"supersedes": supersedes} if supersedes else {})}


def ledger_list(kinds: list[str] | None = None, *, all: bool = False, workspace=None) -> dict:
    """Current ledger entries (every entry with ``all``), oldest first, optionally of some kinds."""
    for kind in kinds or ():
        _choice(kind, KINDS, "kind")
    store = _store(workspace)
    state = fold(store.events())
    rows = [state["ledger"][i] for i in state["order"]
            if (all or state["ledger"][i]["superseded_by"] is None)
            and (store.trial.policy.method_inheritance or state["ledger"][i]["kind"] != "method")
            and (not kinds or state["ledger"][i]["kind"] in kinds)]
    return {"status": "COMPLETED", "entries": [{k: v for k, v in row.items() if v is not None} for row in rows]}


# ------------------------------------------------------------------------------------------------- routes

def route_open(name: str, *, intent: str, branch: str | None = None, by: str | None = None, workspace=None) -> dict:
    _name(name, "route")
    branch = _name(branch, "branch") if branch is not None else name
    store = _store(workspace)
    with store.locked():
        state = fold(store.events())
        if name in state["routes"]:
            raise wc.WorkflowError("ROUTE_EXISTS", f"route {name} exists ({state['routes'][name]['status']}); change "
                                   "its status with 'team route set'", route=name)
        record = store.append({"type": "route", "action": "open", "name": name, "branch": branch,
                               "intent": _text(intent, "intent", limit=1000),
                               "tree_seq": _tree(store)["seq"],
                               **({"by": _text(by, "author", limit=80)} if by else {})})
    return {"status": "COMPLETED", "route": name, "branch": branch, "seq": record["seq"]}


def route_set(name: str, *, status: str, reason: str, by: str | None = None, workspace=None) -> dict:
    _choice(status, ROUTE_STATUSES, "status")
    store = _store(workspace)
    with store.locked():
        state = fold(store.events())
        if name not in state["routes"]:
            raise wc.WorkflowError("ROUTE_NOT_FOUND", f"no route {name}", route=name)
        record = store.append({"type": "route", "action": "status", "name": name, "status": status,
                               "reason": _text(reason, "reason", limit=1000),
                               **({"by": _text(by, "author", limit=80)} if by else {})})
    out = {"status": "COMPLETED", "route": name, "route_status": status, "seq": record["seq"]}
    if status == "stopped":
        out["note"] = "stopped records a decision to stop investing; it does not prove the route infeasible"
    return out


def route_note(name: str, text: str, *, spent: str | None = None, by: str | None = None, workspace=None) -> dict:
    store = _store(workspace)
    with store.locked():
        state = fold(store.events())
        if name not in state["routes"]:
            raise wc.WorkflowError("ROUTE_NOT_FOUND", f"no route {name}", route=name)
        record = store.append({"type": "route", "action": "note", "name": name, "text": _text(text, "note"),
                               **({"spent": _text(spent, "spent", limit=300)} if spent else {}),
                               **({"by": _text(by, "author", limit=80)} if by else {})})
    return {"status": "COMPLETED", "route": name, "seq": record["seq"]}


# ------------------------------------------------------------------------------------------------- tasks

def task_open(name: str, *, mandate: str, role: str = "tactical-commander", by: str | None = None,
              workspace=None) -> dict:
    _name(name, "task")
    _choice(role, ROLES[1:], "role")
    store = _store(workspace)
    farema.require(store.trial.policy.allows(role), role)
    with store.locked():
        state = fold(store.events())
        if name in state["tasks"]:
            raise wc.WorkflowError("TASK_EXISTS", f"task {name} exists", task=name)
        record = store.append({"type": "task", "action": "open", "name": name, "role": role,
                               "mandate": _text(mandate, "mandate"), **({"by": by} if by else {})})
    return {"status": "COMPLETED", "task": name, "role": role, "seq": record["seq"]}


def _open_task(state: dict, name: str) -> dict:
    task = state["tasks"].get(name)
    if task is None:
        raise wc.WorkflowError("TASK_NOT_FOUND", f"no task {name}", task=name)
    if task["status"] == "closed":
        raise wc.WorkflowError("TASK_CLOSED", f"task {name} is closed", task=name)
    return task


def task_mandate(name: str, mandate: str, *, by: str | None = None, workspace=None) -> dict:
    store = _store(workspace)
    with store.locked():
        _open_task(fold(store.events()), name)
        record = store.append({"type": "task", "action": "mandate", "name": name, "mandate": _text(mandate, "mandate"),
                               **({"by": by} if by else {})})
    return {"status": "COMPLETED", "task": name, "seq": record["seq"]}


def task_handoff(name: str, file: str | Path, *, instance: str | None = None, workspace=None) -> dict:
    store = _store(workspace)
    farema.require(store.trial.policy.secretary_handoff, "secretary_handoff")
    body = _read_text(None, file, "handoff note", limit=60_000)
    with store.locked():
        _open_task(fold(store.events()), name)
        archived = store.archive(body + "\n")
        record = store.append({"type": "task", "action": "handoff", "name": name, "note": archived,
                               **({"instance": _text(instance, "instance", limit=80)} if instance else {})})
    return {"status": "COMPLETED", "task": name, "note": archived["path"], "seq": record["seq"]}


def task_instance(name: str, label: str, *, phase: str, reason: str | None = None, workspace=None) -> dict:
    _choice(phase, ("start", "end"), "phase")
    store = _store(workspace)
    with store.locked():
        task = _open_task(fold(store.events()), name)
        if phase == "start" and task["instances"]:
            farema.require(store.trial.policy.task_persistence, "task_persistence")
        record = store.append({"type": "task", "action": "instance", "name": name,
                               "label": _text(label, "instance label", limit=80), "phase": phase,
                               **({"reason": _text(reason, "reason", limit=500)} if reason else {})})
    return {"status": "COMPLETED", "task": name, "instance": label, "phase": phase, "seq": record["seq"]}


def task_close(name: str, result: str, *, workspace=None) -> dict:
    store = _store(workspace)
    with store.locked():
        _open_task(fold(store.events()), name)
        record = store.append({"type": "task", "action": "close", "name": name, "result": _text(result, "result")})
    return {"status": "COMPLETED", "task": name, "seq": record["seq"]}


# ------------------------------------------------------------------------------------------------- roles

def _roles_dir():
    return resources.files(__package__).joinpath("roles")


def role_card(name: str) -> tuple[dict, str]:
    _choice(name, ROLES, "role")
    policy = farema.resolve().policy
    farema.require(policy.allows(name), name)
    text = _roles_dir().joinpath(f"{name}.md").read_text(encoding="utf-8")
    fields, body = fm.split(text)
    # Keep the duties shared across conditions. Suppress default instructions that would undo an ablation.
    sections = {"secretary": policy.secretary_handoff, "direct": not policy.secretary_handoff,
                "persistent": policy.task_persistence,
                "handoff": policy.secretary_handoff and policy.task_persistence,
                "reviews": policy.optical_review and policy.mission_review == "staged",
                "methods": policy.method_inheritance, "staged": policy.mission_review == "staged",
                "full_history": policy.mission_review == "full_history"}
    body = re.sub(r"<!-- farema:(\w+) -->\n(.*?)<!-- end -->(?:\n|$)", lambda m: m[2] if sections[m[1]] else "",
                  body, flags=re.DOTALL)
    if name == "mission-staff" and sections["full_history"]:
        fields["description"] = "Mission staff with the project's history available before the first judgement."
    if name == "lead" and not sections["reviews"]:
        kinds = [kind for kind, role in REVIEW_ROLE.items() if policy.allows(role)]
        if kinds:
            for kind in kinds:
                body += f"- Commission a fresh {kind} review using `os-optics-kit team review start {kind}`.\n"
    return fields, body.strip() + "\n"


def role_list() -> dict:
    rows = []
    policy = farema.resolve().policy
    for name in ROLES:
        if not policy.allows(name):
            continue
        fields, body = role_card(name)
        rows.append({"name": name, "description": fields["description"], "tokens": fm.token_estimate(body)})
    return {"status": "COMPLETED", "roles": rows}


def role_show(name: str) -> dict:
    fields, body = role_card(name)
    return {"status": "COMPLETED", "name": name, "description": fields["description"], "card": body}


# ------------------------------------------------------------------------------------------------- briefs

#: what a role's starting brief leaves out, and why (shown to the caller so the omission is visible, not silent)
WITHHELD = {
    "mission-initial": {"criterion": "the team's evaluation criteria", "assumption": "internal assumptions",
                        "strategy": "solution strategies", "view": "interpretations and attributions",
                        "metrics": "solution metrics and rankings (inspect raw results yourself)",
                        "routes": "route statuses and notes", "reviews": "earlier reviews",
                        "commit-messages": "the team's commit messages (they carry its views)",
                        "focus": "the lead's focus (shown at your second stage)"},
    "optical-initial": {"criterion": "the team's evaluation criteria", "assumption": "internal assumptions",
                        "view": "interpretations and attributions", "strategy": "solution strategies",
                        "route-notes": "route notes and stop reasons", "reviews": "earlier reviews"},
}


def _bullets(rows: list[str]) -> str:
    return "\n".join(f"- {row}" for row in rows) if rows else "- (none)"


def _method_context(entry: dict) -> str:
    context = ""
    if entry.get("node"):
        source = entry["node"]
        context += f" (source node: {source['id']}, requirement: {source['requirement'] or 'workspace-wide'})"
    if entry.get("rule"):
        context += f" (historical evaluation rule, for replay only: {entry['rule']})"
    return context


def _entry_line(entry: dict) -> str:
    bits = [f"{entry['id']} {entry['kind']}"]
    for key in ("layer", "origin", "strength"):
        if entry.get(key):
            bits.append(f"{key} {entry[key]}")
    if entry.get("supersedes"):
        bits.append(f"supersedes {entry['supersedes']}")
    line = f"[{', '.join(bits)}] {entry['text']}"
    if entry.get("source"):
        line += f" (source: {entry['source']})"
    if entry.get("evidence"):
        line += f" (evidence: {', '.join(entry['evidence'])})"
    if entry.get("conditions"):
        line += f" (conditions: {entry['conditions']})"
    if entry.get("counterexamples"):
        line += f" (counterexamples: {', '.join(entry['counterexamples'])})"
    return line + _method_context(entry)


def _mission_inputs(store: TeamStore, state: dict) -> str:
    requirement = state["requirement"]
    if requirement is None:
        body = "(no original requirement recorded yet: record it verbatim with `os-optics-kit team init --brief FILE`)"
    else:
        body = store.read_archived(requirement["file"]).rstrip()
    user = _current(state, ("user-change", "constraint"))
    return ("## Mission inputs\n\nThe user's original requirement, verbatim (" +
            (requirement["id"] if requirement else "missing") + "):\n\n" + _quote(body) +
            "\n\nUser-confirmed changes and explicit external constraints, in force:\n\n" +
            _bullets([_entry_line(e) for e in user]) + "\n")


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in text.split("\n"))


def _branch_lines(tree: dict, *, metrics: bool, messages: bool = True) -> list[str]:
    rows = []
    for name, info in sorted(tree["branches"].items()):
        line = f"`{name}` at node `{info['node_id'][:12]}`"
        if messages and info.get("message"):
            line += f": {info['message']}"
        if metrics and info.get("metrics"):
            parts = []
            for m in info["metrics"]:
                value = m.get("value")
                parts.append(f"{m.get('id')}={value if value is not None else m.get('value_kind')}"
                             f"{' ' + m['unit'] if m.get('unit') and value is not None else ''}")
            line += f" [{'; '.join(parts)}]"
        rows.append(line)
    return rows


def _route_lines(state: dict, *, notes: bool, every: bool = False) -> list[str]:
    rows = []
    for route in state["routes"].values():
        line = f"`{route['name']}` ({route['status']}, solution `{route['branch']}`): {route['intent']}"
        if notes:
            extra = [(h.get("reason") or h.get("text")) + (f" (spent: {h['spent']})" if h.get("spent") else "")
                     for h in route["history"] if h.get("reason") or h.get("text")]
            if extra:
                line += " | " + " | ".join(extra if every else extra[-3:])
        rows.append(line)
    return rows


#: Every helper brief includes this: a helper has nobody to ask, whatever the design mode (os-optics-agent#12).
HELPER_UNATTENDED = (
    "## Working unattended\n\nNobody is waiting to answer your questions: not the user, not the lead. Do not ask "
    "the user or the lead to confirm, approve, clarify or choose, or to start, switch or approve something for you, "
    "and do not wait for their reply. Waiting for the result of a helper you started, or asking staff for "
    "a judgement, is part of your work. Settle ordinary ambiguity yourself: take the most reasonable reading, say so "
    "in your result as an assumption and note the other readings. When a tool, helper or host capability is "
    "unavailable, adapt and go on with what you have. Stay within your brief's limits; inside them, difficulty, "
    "missing nonessential detail or a run that missed its target is no reason to stop: call something impossible "
    "only with evidence that a stated limit cannot be met, and blocked only when an essential capability is missing "
    "with no substitute. Choices that are not yours go into your result for the lead, and you finish the rest.\n"
)


#: The lead's section in user-directed mode: helpers still work unattended (``HELPER_UNATTENDED``) and return the
#: choices that are not theirs, so the lead is where a user-owned choice must reach the user (os-optics-agent#12).
LEAD_USER_DIRECTED = (
    "## The user directs this design (design mode user-directed)\n\nFollow the user's direction; the user's explicit "
    "decisions win. Choices that are the user's, including those your helpers return as open, go to the user: do not "
    "settle them as team assumptions or criteria. Record the user's answer with `os-optics-kit team ledger add "
    "user-change TEXT --source WHERE`.\n"
)


def _lead_mode_section() -> str:
    """The lead's section on the design mode: working unattended in autonomous mode (``design_mode.UNATTENDED``),
    routing the user's choices to the user in user-directed mode."""
    if design_mode.current() != design_mode.AUTONOMOUS:
        return LEAD_USER_DIRECTED
    if not farema.resolve().policy.unattended:
        return "## Interactive lead\n\nYou may consult the user for decisions that need their input.\n"
    return ("## Working unattended (design mode autonomous)\n\n" + design_mode.UNATTENDED + " Record each "
            "assumption with `os-optics-kit team ledger add assumption TEXT`.\n")


#: What a mandate is: the lead's instruction, never the user's requirement (os-optics-agent#12 principle 15).
MANDATE_LABEL = ("Mandate from the lead (latest last). It is the lead's, not the user's: a limit or number in it that "
                 "the mission inputs above do not state is a team criterion the lead may revise, not a requirement.")
#: What a handoff note is: orientation from the previous instance, not a fact chain (principles 7, 10 and 11).
HANDOFF_LABEL = ("Written by that instance for orientation. Its rankings, shortlists, thresholds and what it ruled out "
                 "are its views under its criteria, not the user's requirements and not proof of infeasibility. Take "
                 "facts from the ledger, the design tree and the runs it cites.")
#: The heading of the team's own entries wherever a brief lists them next to the mission inputs.
TEAM_VIEWS = "the team's, revisable; the mission inputs above are the user's"


INSPECT_MISSION = ("Raw material you may read yourself: the Project files and run folders in the workspace (each run's "
                   "results and evaluation conditions; `os-optics-kit summary RUN`), `os-optics-kit node show NODE "
                   "--project` for a node's Project alone, and the optical-design skill pages (`os-optics-kit skills "
                   "show optical-design`). Other `node` output carries the team's wording: it waits for "
                   "stage two.")
NO_TEAM_FILES = ("\n\nForm your own judgement first: do not read `.os-optics/team/` beyond this brief until it is "
                 "written down.")


def _no_team_files(store: TeamStore) -> str:
    """``NO_TEAM_FILES`` for ``store``: a bound design's reviewer is pointed at its design's folder, and told that the
    workspace-wide record and the other designs are other work."""
    if store.design is None:
        return NO_TEAM_FILES
    return (NO_TEAM_FILES.replace("`.os-optics/team/`", f"`{store.rel(store.root)}/`") +
            " The workspace's `.os-optics/team/` and the other folders in `.os-optics/designs/` hold other "
            "requirements' records: they are not this requirement's, do not read them.")


INSPECT = ("Raw material you may read yourself: `os-optics-kit node log --all`, `os-optics-kit node show NODE` (a node's "
           "Project, edit and metrics), the Project files and run folders in the workspace, and the optical-design "
           "skill pages (`os-optics-kit skills show optical-design`).")


def _build(store: TeamStore, state: dict, role: str, *, task: str | None, focus: str | None,
           stage: str | None, scoped: bool = False) -> tuple[str, dict]:
    _, card = role_card(role)
    policy = store.trial.policy
    # Share the history renderer with stage two. Full access changes timing only, never the number
    # of submissions, the reviewer or the evidence checks.
    early = stage == "initial" and policy.early_history(role)
    history = early or stage == "history"
    tree = {} if scoped and stage == "initial" and not early else _tree(store)
    parts = [card.rstrip(), _mission_inputs(store, state).rstrip()]
    withheld: dict = {}
    if focus and not (role == "mission-staff" and stage == "initial" and not early):
        parts.append("## Focus from the lead\n\n" + _text(focus, "focus", limit=2000))
    if scoped and stage == "initial" and not early:
        withheld = WITHHELD["mission-initial" if role == "mission-staff" else "optical-initial"]
        parts.append("## Review inputs\n\nUse only the files supplied under `inputs/` with this brief. "
                     "State any missing evidence in your judgement. The host supplies the second view after you submit.")
    elif role == "mission-staff" and stage == "initial" and not early:
        withheld = WITHHELD["mission-initial"]
        parts.append("## Design state (raw)\n\nThe newest node of each solution, without the team's metrics, rankings "
                     "or commit messages:\n\n" + _bullets(_branch_lines(tree, metrics=False, messages=False)) + "\n\n" +
                     INSPECT_MISSION + _no_team_files(store))
    elif role == "optical-staff" and stage == "initial" and not early:
        withheld = WITHHELD["optical-initial"]
        parts.append("## Design state\n\nRoutes (status and intent only; intents and commit messages are the team's "
                     "plans, shown so you can judge the routes: test them against the raw results):\n\n" +
                     _bullets(_route_lines(state, notes=False)) +
                     "\n\nThe newest node of each solution, with its metrics:\n\n" +
                     _bullets(_branch_lines(tree, metrics=True)) + "\n\nFacts on record:\n\n" +
                     _bullets([_entry_line(e) for e in _current(state, ("fact",))]) + "\n\n" + INSPECT +
                     _no_team_files(store))
    elif role == "tactical-commander" or (task is not None and role != "lead"):
        if task is None:
            raise wc.WorkflowError("ARGUMENTS_INVALID", "a tactical-commander brief needs --task NAME "
                                   "(open one with 'team task open NAME --mandate TEXT')")
        record = _open_task(state, task)
        if any(i["phase"] == "end" for i in record["instances"]):
            farema.require(policy.task_persistence, "task_persistence")
        inherit = policy.secretary_handoff and policy.task_persistence
        last = record["handoffs"][-1] if inherit and record["handoffs"] else None
        parts.append(f"## Your task: {task}\n\n{MANDATE_LABEL}\n\n" +
                     _bullets([m["text"] for m in record["mandates"]]) +
                     f"\n\nCurrent criteria and assumptions ({TEAM_VIEWS}):\n\n" +
                     _bullets([_entry_line(e) for e in _current(state, ("criterion", "assumption"))]) +
                     "\n\nThe newest node of each solution:\n\n" + _bullets(_branch_lines(tree, metrics=True)))
        if last is not None:
            parts.append(f"## Handoff from the previous instance\n\n{HANDOFF_LABEL}\n\n" +
                         store.read_archived(last["note"]).rstrip())
    else:
        internal = _current(state, INTERNAL_KINDS)
        if early and scoped:
            parts.append("## Review inputs\n\nUse the record in this brief and the files under `inputs/` only. "
                         "State any missing evidence in your judgement.")
        parts.append("## Team state\n\nRoutes:\n\n" + _bullets(_route_lines(state, notes=True, every=history)) +
                     f"\n\nCriteria, assumptions and strategies in force ({TEAM_VIEWS}):\n\n" +
                     _bullets([_entry_line(e) for e in internal]) + "\n\nThe newest node of each solution:\n\n" +
                     _bullets(_branch_lines(tree, metrics=True)))
        inherit = policy.secretary_handoff and policy.task_persistence
        tasks = [f"`{t['name']}` ({t['role']}): {t['mandates'][-1]['text']}"
                 + (f" (latest handoff `{t['handoffs'][-1]['note']['path']}`)" if inherit and t["handoffs"] else "")
                 for t in state["tasks"].values() if t["status"] == "open"]
        parts.append("## Open tasks\n\nEach with its latest mandate (the lead's, revisable; not the user's "
                     "requirements):\n\n" + _bullets(tasks))
        reviews = [f"{r['id']} {r['kind']}: " + (f"final `{r['dir']}/final.md`" if r["final"] else
                                                   f"initial `{r['dir']}/initial.md`" if r["initial"] else "pending")
                   for r in state["reviews"].values()]
        parts.append("## Reviews\n\n" + _bullets(reviews[-5:]))
        if history:
            title = "Records available at the start" if early else "Records for your second stage"
            subject = "Every ledger entry" if policy.method_inheritance else "Ledger excluding private methods"
            parts.append(f"## {title}\n\n{subject}, superseded ones included (criteria versions and their origins):\n\n" +
                         _bullets([_entry_line(state["ledger"][i]) +
                                   (f" (superseded by {state['ledger'][i]['superseded_by']})"
                                    if state["ledger"][i]["superseded_by"] else "") for i in state["order"]
                                   if policy.method_inheritance or state["ledger"][i]["kind"] != "method"]))
        else:
            knowledge = _current(state, KNOWLEDGE_KINDS if policy.method_inheritance else ("fact", "view"))
            parts.append("## Learned\n\n" + _bullets([_entry_line(e) for e in knowledge][-20:]))
    # the second-stage review material (stage "history") is the lead's view of the record, read by a reviewer who
    # already has the helper section from stage one: it gets neither section
    if stage != "history":
        parts.append(design_mode.lens_instruction(design_mode.resolve()[design_mode.LENS_KEY]))
        parts.append(_lead_mode_section() if role == "lead" else HELPER_UNATTENDED)
    return "\n\n".join(p for p in parts if p).rstrip() + "\n", withheld


def brief(role: str, *, task: str | None = None, focus: str | None = None, out: str | Path | None = None,
          workspace=None) -> dict:
    """Write the starting brief for a fresh instance of ``role``; pass the new instance only the returned ``prompt``."""
    _choice(role, ROLES, "role")
    policy = farema.resolve().policy
    farema.require(policy.allows(role), role)
    if role == "mission-staff" and policy.mission_review == "full_history":
        raise wc.WorkflowError("USE_REVIEW_START", "use 'os-optics-kit team review start mission'", role=role)
    if role == "mission-staff":
        raise wc.WorkflowError("USE_REVIEW_START", "a mission review starts near-blank from 'os-optics-kit team review "
                               "start mission', which records it and holds the team's records until its first "
                               "judgement", role=role)
    if task is not None and role in ("lead", "optical-staff"):
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"a {role} brief takes no --task (tasks belong to commanders and "
                               "secretaries)", role=role)
    store = _store(workspace)
    with store.locked():
        state = fold(store.events())
        _refuse_foreign(store, state)
        # optical staff outside a review get the same independent first-stage view, with --focus as their question
        text, withheld = _build(store, state, role, task=task, focus=focus,
                                stage="initial" if role == "optical-staff" else None)
        if out is not None:
            path = Path(out).absolute()
        else:
            folder = store.root / "briefs"
            stem = f"{role}-{task}" if task else role
            number = 1
            while (folder / f"{stem}-{number}.md").exists():
                number += 1
            path = folder / f"{stem}-{number}.md"
        wc.write_text_atomic(path, text)
    return _brief_result(store, path, text, withheld, role)


def _brief_result(store: TeamStore, path: Path, text: str, withheld: dict, role: str) -> dict:
    """``path`` is relative to the workspace; ``prompt`` names the brief by its full path, because the helper it is given
    to may start in another folder (a host gives each solution a working folder of its own)."""
    shown = store.rel(path) if path.resolve().is_relative_to(store.workspace.resolve()) else path.as_posix()
    return {"status": "COMPLETED", "role": role, "path": shown, "tokens": fm.token_estimate(text),
            "withheld": sorted(withheld),
            "prompt": f"Read {path.as_posix()} and follow it. Work in {store.workspace.as_posix()}."}


# ------------------------------------------------------------------------------------------------- reviews

def _review_prompt(store: TeamStore, path: Path, text: str, withheld: dict, kind: str, packet: dict | None) -> dict:
    result = _brief_result(store, path, text, withheld, REVIEW_ROLE[kind])
    if store.trial.active:
        result.update(store.trial.metadata(), history_at_start=store.trial.policy.early_history(REVIEW_ROLE[kind]))
    if packet and packet["view"]:
        result.update(visible=review_evidence.visible(packet), prompt=f"Read {path.name} in the supplied view.",
                      review_dir=path.parent.parent.as_posix())
    return result


def review_start(kind: str, *, focus: str | None = None, inputs: str | Path | None = None, workspace=None) -> dict:
    """Open an independent review (``optical`` or ``mission``) and write its stage-one brief."""
    _choice(kind, REVIEW_KINDS, "review kind")
    policy = farema.resolve().policy
    farema.require(policy.allows(REVIEW_ROLE[kind]), f"{kind}_review")
    early = policy.early_history(REVIEW_ROLE[kind])
    if focus is not None:
        focus = _text(focus, "focus", limit=2000)
    store = _store(workspace)
    with store.locked():
        state = fold(store.events())
        _refuse_foreign(store, state)
        # a retry (the caller crashed, or a restarted lead runs its plan again) gets the review it already opened, as
        # long as nobody has submitted to it: one review per question, never a duplicate. Only within one
        # conversation: a review another conversation opened is that conversation's, and its delivery record does
        # not count it for this one, so the same question from here opens a review of its own
        # A review of another working copy or project version (``basis``) is another question: never reused.
        here = _conversation(host_actor())
        # The tree has its own lock. Count moves during capture too, especially when copying large review inputs.
        tree = _tree(store)
        tree_seq = tree["seq"]
        basis = _basis(store)
        selection = _selection(tree, basis)
        source = review_evidence.inputs_at(store, inputs)
        for review in state["reviews"].values():
            if (review["kind"] == kind and review.get("focus") == focus and review["initial"] is None
                    and review["final"] is None and _conversation(review.get("started_by")) == here
                    and review.get("basis") == basis and not tree.get("head_unreadable")
                    and review["packets"].get("initial", {}).get("selection") == selection
                    and not _review_versions(review, tree)
                    and review["packets"].get("initial", {}).get("source") == source
                    and not _mandate_changes(state, review["started_seq"])):
                review_evidence.require_intact(store, review)
                initial = review["packets"].get("initial")
                path = (store.workspace / initial["brief"] if initial
                        else store.workspace / review["dir"] / "brief-initial.md")
                if path.is_file():
                    text = path.read_text(encoding="utf-8")
                    withheld = {} if early else WITHHELD[f"{kind}-initial"]
                    out = _review_prompt(store, path, text, withheld, kind, initial)
                    out.update(id=review["id"], kind=kind, seq=review["started_seq"], reused=True, basis=basis)
                    return out
        rid = _next_id(state, "R")
        folder = store.root / "reviews" / rid
        text, withheld = _build(store, state, REVIEW_ROLE[kind], task=None, focus=focus, stage="initial",
                                scoped=source is not None)
        if kind == "mission" and focus and not early:
            text += ("\n## The lead's focus\n\nThe lead gave this review a focus. It is held until your second stage, so "
                     "your first judgement starts from the mission inputs alone.\n")
        text += (f"\n## Submitting\n\nWrite your first independent judgement to `{rid}-initial.md` and run `os-optics-kit "
                 f"team review submit {rid} --stage initial {rid}-initial.md`. Then run `os-optics-kit team review "
                 f"history {rid}` for the team's records (the final judgement is refused until you have read them), "
                 f"compare, and submit `--stage final {rid}-final.md`. Keep the review's id in the file names: another "
                 "reviewer may write in the same folder. Do all three yourself: the record shows who submitted each "
                 "stage.\n")
        packet = review_evidence.freeze(store, folder, "initial", text, source, scoped=source is not None)
        if store.trial.active:
            packet["farema_sha256"] = store.trial.receipt()["sha256"]
            packet["history_at_start"] = early
        if selection is not None:
            packet["selection"] = selection
        record = store.append({"type": "review", "action": "start", "id": rid, "kind": kind, "dir": store.rel(folder),
                               "packet": packet,
                               "tree_seq": tree_seq, "sequence": REVIEW_SEQUENCE, "basis": basis,
                               **({"focus": _text(focus, "focus", limit=2000)} if focus else {})})
    out = _review_prompt(store, store.workspace / packet["brief"], text, withheld, kind, packet)
    out.update(id=rid, kind=kind, seq=record["seq"], reused=False, basis=basis)
    return out


def _review(state: dict, rid: str) -> dict:
    review = state["reviews"].get(rid)
    if review is None:
        raise wc.WorkflowError("REVIEW_NOT_FOUND", f"no review {rid}", id=rid)
    return review


def _judgement_digest(store: TeamStore, submission: dict) -> str | None:
    """SHA-256 of a submitted judgement (reviews of older kits journal none: read from the file)."""
    if submission["sha256"]:
        return submission["sha256"]
    try:
        return wc.sha256_bytes((store.workspace / submission["file"]).read_bytes())
    except OSError:
        return None


def _refuse_copied(store: TeamStore, state: dict, rid: str, stage: str, digest: str) -> None:
    """Two reviews with the very same judgement are one judgement counted twice, usually because two reviewers wrote to
    one file name."""
    for other in state["reviews"].values():
        for held in ("initial", "final"):
            if other["id"] != rid and other[held] and _judgement_digest(store, other[held]) == digest:
                raise wc.WorkflowError(
                    "REVIEW_JUDGEMENT_DUPLICATE", f"this text is already the {held} judgement of {other['id']}. If two "
                    f"reviewers wrote to one file, write {rid}'s own judgement to a file named after it "
                    f"({rid}-{stage}.md) and submit that", id=rid, stage=stage, review=other["id"], review_stage=held)


def review_submit(rid: str, file: str | Path, *, stage: str, workspace=None) -> dict:
    """Record a judgement of review ``rid``. The same writer submitting the same text again gets the recorded
    submission back (``repeated: true``). A text that another review already holds is refused."""
    _choice(stage, ("initial", "final"), "stage")
    store = _store(workspace, review=rid)
    with store.locked():
        state = fold(store.events())
        _refuse_foreign(store, state)  # a review id is no way into another conversation's record
        review = _review(state, rid)
        if design_scope.REVIEW_DIR_ENV in os.environ:
            allowed = store.root / "reviews" / rid / "inbox" / f"{stage}.md"
            if not review["packets"].get("initial", {}).get("view") or Path(file).resolve() != allowed:
                raise wc.WorkflowError("REVIEW_ACCESS_DENIED", "submit only the judgement in the host's inbox")
        done = review[stage]
        if done is not None:
            if done["actor"] == _actor({"actor": host_actor()}) and Path(file).is_file():
                body = _read_text(None, file, f"{stage} judgement", limit=60_000) + "\n"
                if _judgement_digest(store, done) == wc.sha256_bytes(body.encode("utf-8")):
                    return {"status": "COMPLETED", "id": rid, "stage": stage, "file": done["file"], "seq": done["seq"],
                            **{key: done[key] for key in ("sha256", "scope_sha256") if done[key]}, "repeated": True}
            raise wc.WorkflowError("REVIEW_STAGE_SUBMITTED", f"{rid} already has its {stage} judgement", id=rid)
        if stage == "final" and review["initial"] is None:
            raise wc.WorkflowError("INITIAL_JUDGEMENT_MISSING", f"submit {rid}'s initial judgement first", id=rid)
        if stage == "final" and (review.get("sequence") or 0) >= 2 and not _history_read(review, _actor(
                {"actor": host_actor()})):
            raise wc.WorkflowError("HISTORY_NOT_READ", f"read the team's records first: run 'os-optics-kit team review "
                                   f"history {rid}', compare them with your initial judgement, then submit the final "
                                   "one", id=rid)
        review_evidence.require_intact(store, review)
        body = _read_text(None, file, f"{stage} judgement", limit=60_000) + "\n"
        digest = wc.sha256_bytes(body.encode("utf-8"))
        _refuse_copied(store, state, rid, stage, digest)
        target = store.workspace / review["dir"] / f"{stage}.md"
        binding = ({"sha256": digest,
                    "scope_sha256": review_evidence.signature(review, stage)} if review["packets"] else {})
        wc.write_text_atomic(target, body, durable=True)
        record = store.append({"type": "review", "action": "submit", "id": rid, "stage": stage,
                               "file": store.rel(target), **binding})
    return {"status": "COMPLETED", "id": rid, "stage": stage, "file": store.rel(target), "seq": record["seq"],
            **binding}


def review_history(rid: str, *, inputs: str | Path | None = None, workspace=None) -> dict:
    """Release the second view only after stage one. All subsequent readers receive the same frozen view."""
    store = _store(workspace, review=rid)
    with store.locked():
        state = fold(store.events())
        _refuse_foreign(store, state)  # the stage-two material is the whole requirement and ledger
        review = _review(state, rid)
        if review["initial"] is None:
            raise wc.WorkflowError("INITIAL_JUDGEMENT_MISSING", f"submit {rid}'s initial judgement before reading the "
                                   "team's records, so the first judgement stays independent", id=rid)
        review_evidence.require_intact(store, review)
        packet = review["packets"].get("history")
        initial = review["packets"].get("initial")
        scoped = bool(initial and initial["view"])
        if design_scope.REVIEW_DIR_ENV in os.environ and (inputs is not None or not packet):
            raise wc.WorkflowError("REVIEW_ACCESS_DENIED", "the host must release this review's history first")
        if inputs is not None and initial and initial.get("history_at_start"):
            raise wc.WorkflowError("REVIEW_INPUT_INVALID", "include all review inputs at the start of a "
                                   "full-history review")
        if inputs is not None and not scoped:
            raise wc.WorkflowError("REVIEW_INPUT_INVALID", "start a new review with --inputs to freeze both stages")
        if packet:
            if inputs is not None and review_evidence.inputs_at(store, inputs) != packet["source"]:
                raise wc.WorkflowError("REVIEW_INPUTS_FROZEN", "history was already released, open another review")
            path = store.workspace / packet["brief"]
            text = path.read_text(encoding="utf-8")
        else:
            text, _ = _build(store, state, "lead", task=None, focus=None, stage="history")
            text = text.replace(role_card("lead")[1].rstrip(), "# Stage two: the team's records", 1)
            if review.get("focus"):
                text += "\n## The lead's focus for this review\n\n" + review["focus"] + "\n"
            if inputs is not None:
                text += "\n## Additional evidence\n\nThe files in this view's `inputs/` arrived at stage two.\n"
            folder = store.workspace / review["dir"]
            if initial:
                source = review_evidence.inputs_at(store, inputs)
                packet = review_evidence.freeze(store, folder, "history", text, source, scoped=scoped)
                path = store.workspace / packet["brief"]
            else:
                path = folder / "brief-history.md"
                wc.write_text_atomic(path, text)
        # One read per writer. Only the first release journals a new input manifest.
        reader = _actor({"actor": host_actor()})
        if not any(read["actor"] == reader for read in review["history"]):
            store.append({"type": "review-history", "id": rid,
                          **({"packet": packet} if packet and not review["history"] else {})})
    return {"status": "COMPLETED", "id": rid, "path": store.rel(path), "tokens": fm.token_estimate(text),
            # a scoped view is the host's to mount: its place in the workspace is not the reviewer's business
            **({"visible": review_evidence.visible(packet)} if scoped
               else {"prompt": f"Read {path.as_posix()} and compare it with your initial judgement."})}


def review_audit(rid: str, *, compare: str | Path | None = None, workspace=None) -> dict:
    """Reconstruct the input manifests and compare the reviewed bytes with the current files at their sources."""
    store = _store(workspace)
    state = fold(store.events())
    _refuse_foreign(store, state)
    review = _review(state, rid)
    result: dict = {"status": "COMPLETED", "id": rid, "basis": review["basis"], "stages": review["packets"],
                    "judgements": {stage: review[stage] for stage in ("initial", "final")}}
    result.update(store.trial.metadata())
    if review["packets"]:
        result.update(review_evidence.check(store, review, compare=True))
    else:
        result["input_state"] = "untracked"
    if compare is not None:
        proposed = review_evidence.inputs_at(store, compare)
        assert proposed is not None
        covered = {(name, digest) for packet in review["packets"].values()
                   for name, digest in (packet["source"] or {}).get("files", {}).items()}
        if not review["final"] or result["input_state"] == "invalid":
            covered.clear()
        result["outside_scope"] = sorted(name for name, digest in proposed["files"].items()
                                         if (name, digest) not in covered)
    return result


# ------------------------------------------------------------------------------------------------- status

def status(*, workspace=None) -> dict:
    """Observations for the lead: what changed since the last reviews, the route set, open tasks. No thresholds.

    ``design``: the design the process is bound to (its own store and tree), else null; ``unscoped.exists``: the
    workspace holds a workspace-wide journal (earlier kits' record; history, never this design's)."""
    store = _store(workspace)
    events = store.events()
    state = fold(events)
    tree = _tree(store, projects=True)
    commits = tree.get("commit_seqs", [])

    def since(seq: int) -> int:
        return sum(s > seq for s in commits)

    def against_reviewed(review: dict, found: list[str | None]) -> tuple[int | None, bool | None]:
        """How many of ``found`` are not the reviewed Project, and whether the last (the head) is."""
        basis = review.get("basis")
        reviewed = basis.get("project_hash") if isinstance(basis, dict) else None
        if not isinstance(reviewed, str):
            return None, None
        head = found[-1] if found else reviewed
        return (None if None in found else sum(h != reviewed for h in found),
                None if head is None else head == reviewed)

    last = {kind: None for kind in REVIEW_KINDS}
    for review in state["reviews"].values():
        last[review["kind"]] = review
    routes = {s: sorted(r["name"] for r in state["routes"].values() if r["status"] == s) for s in ROUTE_STATUSES}
    newest_route = max(state["routes"].values(), key=lambda r: r["opened_seq"], default=None)
    branch_routes = {r["branch"] for r in state["routes"].values()}
    written = _written_by(events)
    mandate = {review["id"]: _mandate_changes(state, review["started_seq"]) for review in state["reviews"].values()}
    observations: dict[str, Any] = {
        "requirement_recorded": state["requirement"] is not None,
        "design_commits": len(commits),
        "commits_since_review": {k: (since(v["tree_seq"]) if v else None) for k, v in last.items()},
        "mandate_changes_since_review": {k: (len(mandate[v["id"]]) if v else None) for k, v in last.items()},
        "last_review": {k: ({"id": v["id"], "stage": "final" if v["final"] else "initial" if v["initial"] else
                             "pending"} if v else None) for k, v in last.items()},
        "routes": routes,
        "commits_since_newest_route": since(newest_route["tree_seq"]) if newest_route else None,
        "branches_without_route": sorted(b for b in tree["branches"] if b not in branch_routes),
        "requirements_in_force": {k: len(_current(state, (k,))) for k in ("requirement", "user-change",
                                                                          "constraint", "criterion")},
        "open_tasks": sorted(t["name"] for t in state["tasks"].values() if t["status"] == "open"),
        "ledger": {k: len(_current(state, (k,))) for k in KINDS if _current(state, (k,))},
        "reviews": [_review_facts(review, len(versions), written=written,
                                  mandate_changes=mandate[review["id"]],
                                  against_reviewed=against_reviewed(review, versions))
                    for review in state["reviews"].values() for versions in (_review_versions(review, tree),)],
    }
    notes = []
    for facts in observations["reviews"]:
        review = state["reviews"][facts["id"]]
        if store.trial.active:
            facts["history_at_start"] = review["packets"].get("initial", {}).get("history_at_start")
        if review["packets"]:
            audit = review_evidence.check(store, review, compare=True)
            facts["input_state"] = audit["input_state"]
            facts["final_scope_sha256"] = audit["final_scope_sha256"]
        else:
            facts["input_state"] = "untracked"
    if routes["stopped"]:
        notes.append("stopped routes record decisions to stop investing, not proofs of infeasibility")
    mode = design_mode.resolve()
    notes += mode["warnings"]
    return {"status": "COMPLETED", "workspace": store.workspace.as_posix(), "design": store.design,
            "unscoped": {"exists": store.unscoped_exists()}, "design_mode": mode["mode"],
            "observations": observations, "notes": notes, **store.trial.metadata()}


def _mandate_changes(state: dict, after_seq: int) -> list[str]:
    """Ids of the ledger entries after ``after_seq`` that change what the design must achieve (``MANDATE_KINDS``):
    a new requirement, user change, constraint or criterion, or any entry that supersedes one."""
    out = []
    for eid in state["order"]:
        entry = state["ledger"][eid]
        if entry["seq"] <= after_seq:
            continue
        old = state["ledger"].get(entry.get("supersedes") or "")
        if entry["kind"] in MANDATE_KINDS or (old is not None and old["kind"] in MANDATE_KINDS):
            out.append(eid)
    return out


def _written_by(events: list[dict]) -> dict[str, list[dict]]:
    """Every journal event by attested session, in ``seq`` order (unattested events belong to nobody)."""
    out: dict[str, list[dict]] = {}
    for event in events:
        who = _actor(event)
        if who is not None:
            out.setdefault(who["session"], []).append(event)
    return out


def _same(a: dict | None, b: dict | None) -> bool:
    return a is not None and b is not None and a["session"] == b["session"]


def _history_read(review: dict, reader: dict | None) -> bool:
    """Whether ``reader`` (the stage-two writer; None when unattested) read the team's records for ``review``: its own
    read when the host attests who it is, else any read."""
    reads = review["history"]
    return any(_same(r["actor"], reader) for r in reads) if reader is not None else bool(reads)


def _is_starter(actor: dict | None, starter: dict | None) -> bool:
    return actor is not None and starter is not None and actor["session"] in (starter["session"], starter.get("root"))


def _who(actor: dict | None) -> dict | None:
    """The attested facts of an actor that status reports; ``root`` (its conversation) only when the host attested
    it, so a reader can tell which conversation opened a review and never has to guess it from the session."""
    return None if actor is None else {k: actor[k] for k in ("session", "root", "preset", "context", "name",
                                                             "design", "variant") if k in actor}


def _conversation(actor: dict | None) -> str | None:
    """The attested conversation (root) of an actor; None when unattested or attested without one."""
    return None if actor is None else actor.get("root")


def _of_review(event: dict, rid: str) -> bool:
    """Whether a journal event is one of review ``rid``'s own steps (a judgement or a stage-two read)."""
    return event.get("id") == rid and (event.get("type") == "review-history" or
                                       (event.get("type") == "review" and event.get("action") == "submit"))


def _reviewer_problems(writer: dict, starter: dict | None, rid: str, until_seq: int,
                       written: dict[str, list[dict]]) -> list[str]:
    """What keeps one attested stage writer of review ``rid`` from being an independent reviewer: a staff agent the
    host started fresh in the opener's conversation, whose journal, up to the review's last step, is this review alone
    (it read no other review's records, did no task work, wrote no ledger entry before or during it)."""
    found = []
    if not all(writer.get(k) for k in ("preset", "context", "root")):
        found.append("attestation-incomplete")
    if writer.get("preset") and writer["preset"] != REVIEWER_PRESET:
        found.append("not-staff-reviewer")
    if writer.get("context") == "fork":
        found.append("inherited-context")
    elif writer.get("context") and writer["context"] != "fresh":
        found.append("context-not-fresh")
    if starter is not None and writer.get("root") and writer["root"] != (starter.get("root") or starter["session"]):
        found.append("other-conversation")
    own = [e for e in written.get(writer["session"], ()) if e["seq"] <= until_seq]
    if any(not _of_review(e, rid) for e in own):
        found.append("reviewer-not-fresh")
    return found


def _review_facts(review: dict, commits_since_start: int, *, written: dict[str, list[dict]] | None = None,
                  mandate_changes: list[str] | None = None,
                  against_reviewed: tuple[int | None, bool | None] = (None, None)) -> dict:
    """Who did each stage of a review, in which order, and what keeps it from counting as independent (facts only:
    a review with problems was still accepted; the reader decides what it is worth).

    ``independent`` is true only when every step after the start was written by one attested staff agent that the
    host started fresh in the opener's conversation, that is not the opener, read the history itself before its
    final judgement, and whose journal up to its last step holds nothing but this review (``_reviewer_problems``).
    It is null when the record lacks the evidence (no judgement yet, an unattested writer, a writer attested without
    its preset, context or conversation) and false when the record shows a problem."""
    starter = review.get("started_by")
    stages = [s for s in (review["initial"], review["final"]) if s is not None]
    sessions = {s["actor"]["session"] for s in stages if s["actor"] is not None}
    unattested_stage = any(s["actor"] is None for s in stages)
    # only the reviewer's own reads belong to the review: the lead, a later lead or another helper reading a
    # review's stage-two records afterwards does not change who reviewed it
    reads = [r for r in review["history"] if not _is_starter(r["actor"], starter) and
             (r["actor"]["session"] in sessions if r["actor"] is not None else unattested_stage)]
    events = [("initial", review["initial"]), *(("history", r) for r in reads), ("final", review["final"])]
    events = sorted((e for e in events if e[1] is not None), key=lambda e: e[1]["seq"])
    order = ["start", *dict.fromkeys(name for name, _ in events)]
    writers = [e["actor"] for _, e in events]
    problems = []
    if any(_is_starter(w, starter) for w in writers):
        problems.append("self-review")
    if len({w["session"] for w in writers if w is not None}) > 1:
        problems.append("reviewer-changed")
    final = review["final"]
    if final is not None and not _history_read({"history": [r for r in reads if r["seq"] < final["seq"]]},
                                               final["actor"]):
        problems.append("history-not-read")
    until = max((e["seq"] for _, e in events), default=0)
    for session in dict.fromkeys(w["session"] for w in writers if w is not None):
        writer = next(w for w in writers if w is not None and w["session"] == session)
        problems += [p for p in _reviewer_problems(writer, starter, review["id"], until, written or {})
                     if p not in problems]
    if starter is None or any(w is None for w in writers):
        problems.append("unattested")
    problems = [p for p in REVIEW_PROBLEMS if p in problems]
    decisive = [p for p in problems if p not in ("unattested", "attestation-incomplete")]
    independent = (False if decisive else None if problems or review["initial"] is None else True)
    reviewer = (review["final"] or review["initial"] or {}).get("actor")
    mandate_changes = list(mandate_changes or [])
    project_changes, head_is_reviewed = against_reviewed
    return {"id": review["id"], "kind": review["kind"],
            "stage": "final" if review["final"] else "initial" if review["initial"] else "pending",
            "started_by": _who(starter), "reviewer": _who(reviewer), "sequence": ">".join(order),
            "independent": independent, "problems": problems, "basis": review.get("basis"),
            "commits_since_start": commits_since_start, "project_changes_since_start": project_changes,
            "head_is_reviewed_project": head_is_reviewed,
            "mandate_changes_since_start": len(mandate_changes), "mandate_changes": mandate_changes}


# ------------------------------------------------------------------------------------------------- private skills

SKILL_SCOPES = ("task", "project", "user")
#: names that belong to the public skills OS Optics ships; a private skill never shadows them
RESERVED_SKILLS = ("optical-design",)
_YAML_WORDS = {"y", "n", "yes", "no", "true", "false", "on", "off", "null"}
_DEVICES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


def skill_root(scope: str, workspace=None) -> Path:
    """Folder of private skills at ``scope``: task (this design team), project (the workspace, read by the OS Optics
    harness) or user (``OS_OPTICS_USER_SKILLS``, else ``~/.os-optics/skills``; reusable across projects and hosts)."""
    design_scope.guard_delivery("team", workspace=workspace)
    farema.require(farema.resolve().policy.method_inheritance, "method_inheritance")
    _choice(scope, SKILL_SCOPES, "scope")
    if scope == "user":
        env = os.environ.get("OS_OPTICS_USER_SKILLS")
        return Path(env).expanduser() if env else Path.home() / ".os-optics" / "skills"
    root = TeamStore(workspace)
    return root.root / "skills" if scope == "task" else root.workspace / ".os-optics" / "skills"


def _skill_name(name: str) -> str:
    if not isinstance(name, str) or not _SAFE_NAME.fullmatch(name) or len(name) > 64:
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"skill name {name!r}: lowercase words joined by '-', at most "
                               "64 characters")
    if name.split(".")[0] in _DEVICES:
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"skill name {name!r} is a Windows device name")
    if name in RESERVED_SKILLS:
        raise wc.WorkflowError("SKILL_NAME_RESERVED", f"{name} is a public OS Optics skill; give the private skill "
                               "its own name", name=name)
    return name


def skill_new(name: str, *, scope: str, description: str, method: str | None = None,
              from_entries: list[str] | None = None, workspace=None) -> dict:
    """Write a private skill (``SKILL.md`` with provenance, conditions, evidence strength and counterexamples)."""
    _skill_name(name)
    description = _text(description, "description", limit=300)
    if "\n" in description:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "the description is one line")
    if (not description[0].isalpha() or description.lower() in _YAML_WORDS or ":" in description or "#" in description
            or any(not ch.isprintable() for ch in description)):
        # front matter is read as YAML by agent hosts; keep it a plain scalar that every reader takes literally
        raise wc.WorkflowError("ARGUMENTS_INVALID", "the description starts with a letter and holds no ':', '#', tab "
                               "or control character, and is not a YAML word such as yes or null; rephrase it")
    target = skill_root(scope, workspace) / name / "SKILL.md"
    if target.exists():
        raise wc.WorkflowError("SKILL_EXISTS", f"{target.as_posix()} exists; edit it, or choose another name",
                               path=target.as_posix())
    entries: list[dict] = []
    if from_entries:
        store = _store(workspace)
        state = fold(store.events())
        for eid in from_entries:
            entry = state["ledger"].get(eid)
            if entry is None:
                raise wc.WorkflowError("ENTRY_NOT_FOUND", f"no ledger entry {eid}", id=eid)
            entries.append(entry)
    if method is None and not entries:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "give the method text (--method) or the ledger entries it comes "
                               "from (--from ID)")
    methods = [e for e in entries if e["kind"] == "method"]
    if method is None and not methods:
        # a criterion, assumption or strategy is one project's internal choice, a requirement or constraint one user's
        # demand of one project: packaged as a Method a later instance would read it as a rule (os-optics-agent#12)
        raise wc.WorkflowError("METHOD_REQUIRED", "a skill packages a method: --from needs at least one method entry "
                               "(team ledger add method ...), or write the method yourself with --method; the other "
                               "entries are kept as labelled context, never as the method",
                               kinds=sorted({e["kind"] for e in entries}))
    context = [e for e in entries if e["kind"] != "method"]
    lines = ["---", f"name: {name}", f"description: {description}", "---", "", f"# {name}", "",
             "## Method", "", method.strip() if method else "\n\n".join(e["text"] for e in methods), "",
             "## When it applies", "", _bullets([e["conditions"] for e in methods if e.get("conditions")]
                                                or ["(state the conditions before relying on it)"]), "",
             "## Evidence", "", _bullets([f"{e['id']} {e['kind']}, origin {e['origin']}" +
                                          (f", strength {e['strength']}" if e.get("strength") else "") +
                                          _method_context(e) +
                                          (f": {', '.join(e['evidence'])}" if e.get("evidence") else "")
                                          for e in entries] or ["(none recorded; treat as anecdotal)"]), "",
             "## Counterexamples", "", _bullets([c for e in entries for c in e.get("counterexamples", [])]), ""]
    if context:
        lines += ["## Context from the source project", "",
                  "Recorded in the project this skill came from, for context only. The team's criteria, assumptions "
                  "and strategies there were its own revisable choices, and the user's requirements there belonged "
                  "to that project: none of them is a requirement in a project that uses this skill.", "",
                  _bullets([_entry_line(e) for e in context]), ""]
    lines += ["## Provenance", "", f"- created {_store_time()} at scope {scope}",
              f"- workspace `{TeamStore(workspace).workspace.as_posix()}`",
              "- a method with its evidence, not a requirement in any project: check its conditions and "
              "counterexamples before relying on it", ""]
    _create(target, "\n".join(lines))
    return {"status": "COMPLETED", "name": name, "scope": scope, "path": target.as_posix()}


def _create(target: Path, text: str) -> None:
    """Write a new skill file, refusing (never overwriting) one another writer created meanwhile."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(target, "x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        raise wc.WorkflowError("SKILL_EXISTS", f"{target.as_posix()} exists; edit it, or choose another name",
                               path=target.as_posix()) from None


def _store_time() -> str:
    from .store import timestamp
    return timestamp()


def skill_list(*, workspace=None) -> dict:
    rows = []
    for scope in SKILL_SCOPES:
        root = skill_root(scope, workspace)
        for path in sorted(root.glob("*/SKILL.md")) if root.is_dir() else ():
            try:
                fields, _ = fm.split(path.read_text(encoding="utf-8"))
                description = fields.get("description")
            except (fm.FrontMatterError, OSError, UnicodeDecodeError):
                description = None
            rows.append({"name": path.parent.name, "scope": scope, "description": description,
                         "path": path.as_posix()})
    return {"status": "COMPLETED", "skills": rows,
            "roots": {scope: skill_root(scope, workspace).as_posix() for scope in SKILL_SCOPES}}


def _find_skill(name: str, scope: str | None, workspace) -> tuple[str, Path]:
    _skill_name(name)
    for candidate in (scope,) if scope else SKILL_SCOPES:
        path = skill_root(candidate, workspace) / name / "SKILL.md"
        if path.is_file():
            return candidate, path
    raise wc.WorkflowError("SKILL_NOT_FOUND", f"no private skill {name}" + (f" at scope {scope}" if scope else ""),
                           name=name)


def skill_show(name: str, *, scope: str | None = None, workspace=None) -> dict:
    found, path = _find_skill(name, scope, workspace)
    return {"status": "COMPLETED", "name": name, "scope": found, "path": path.as_posix(),
            "text": path.read_text(encoding="utf-8")}


def skill_promote(name: str, *, to: str, workspace=None) -> dict:
    """Copy a private skill to a wider private scope (task -> project -> user); never to a public skill."""
    _choice(to, SKILL_SCOPES[1:], "target scope")
    source_scope = SKILL_SCOPES[SKILL_SCOPES.index(to) - 1]
    _, source = _find_skill(name, source_scope, workspace)
    target = skill_root(to, workspace) / name / "SKILL.md"
    if target.exists():
        raise wc.WorkflowError("SKILL_EXISTS", f"{target.as_posix()} exists; merge by hand", path=target.as_posix())
    text = source.read_text(encoding="utf-8").rstrip() + f"\n- promoted {_store_time()} from {source_scope} to {to}\n"
    _create(target, text)
    return {"status": "COMPLETED", "name": name, "scope": to, "path": target.as_posix(),
            "from": source.as_posix()}
