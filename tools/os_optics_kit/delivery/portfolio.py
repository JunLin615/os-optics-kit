"""One delivery per tree. The tree lock covers node resolution, authorization and atomic publication."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import threading
from typing import Any, Callable
from uuid import uuid4

from .. import farema, workflow_common as wc
from ..team.store import actor as host_actor
from ..tree import api, store
from . import native, organization
from .ledger import EVENTS, State, fold
from .validation import require, token

NAME = "delivery.json"


def _bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        raise wc.WorkflowError("DELIVERY_MISSING", "no portfolio was issued for this requirement") from None


def _verified(data: bytes, known: State | None = None) -> State:
    try:
        return fold(json.loads(data), known)
    except ValueError:
        raise wc.WorkflowError("DELIVERY_CORRUPT", "unreadable delivery ledger") from None


def read(path: Path) -> State:
    return _verified(_bytes(path))


_followed: dict[Path, tuple[bytes, State]] = {}
_following = threading.Lock()


def follow(path: Path) -> State:
    """The verified state for a decision on access, for reading only. A study asks before every measurement, and the
    work it measures must not pay for the length of the ledger. So a ledger with the same bytes is not verified again, and
    of a longer one only the new events are. The bytes are compared at every call, because the size and times of a file
    can stay the same when its content changes."""
    with _following:
        data = _bytes(path)
        seen, state = _followed.pop(path, (None, None))
        if state is None or data != seen:
            state = _verified(data, state)
        _followed[path] = data, state
        return state


def pins(tree: store.TreeStore) -> list[str]:
    """GC must keep even superseded nodes, their ancestors, notices and resources."""
    path = tree.root / NAME
    if not path.exists():
        return []
    return [e["args"]["candidate"]["node_id"] for e in read(path).events
            if e["accepted"] and "candidate" in e["args"]]


def guard_access(operation: str, *, evaluator_only: bool = False, opened: Callable[[], store.TreeStore] | None = None,
                 **where: Any) -> None:
    """Check a host-bound session in the current requirement before opening user-supplied inputs.

    A portfolio without a host or a team separates nobody, so it restricts no other command. Without any portfolio the
    check changes nothing: a missing tree, another requirement or a bad binding is left to the operation to report."""
    if not host_actor():
        return
    # A caller can give a different workspace to the Python tree API. Check the session's current
    # delivery first, before resolving that argument, as the CLI does before parsing paths.
    places: list[Callable[[], store.TreeStore]] = [store.locate]
    if opened is not None or where:
        places.append(opened or (lambda: store.locate(**where)))
    checked: Path | None = None
    for place in places:
        try:
            tree = place()
        except (wc.WorkflowError, TypeError, FileNotFoundError):  # the last: a deleted current directory
            continue
        root = tree.root.resolve()
        if root != checked:
            _check(tree, operation, evaluator_only=evaluator_only)
        checked = root


def _check(tree: store.TreeStore, operation: str, *, evaluator_only: bool = False) -> None:
    """Refuse a session that is no current designer of the separated delivery on this tree."""
    path = tree.root / NAME
    if not path.exists():
        return
    state = follow(path)
    if state.separated:
        portfolio = Portfolio._in(tree)
        role = state.role(portfolio.instance)
        if (not organization.executes(state, role)
                and operation not in ("node", "tree", "history", "summary", "read_record", "read_study", "replay",
                                      "portfolio", "requirement", "team", "mode", "skills")):
            portfolio._write("access", operation=operation)
        if evaluator_only or portfolio._outside(portfolio._assigned(state)):
            portfolio._visible(operation, evaluator_only=evaluator_only)  # reads the ledger anew and records the refusal


def closed(tree: store.TreeStore) -> bool:
    """Whether the delivery on this tree keeps the current session out. For a reader that chooses among several trees:
    nothing was attempted, so nothing is recorded."""
    if not host_actor() or not (tree.root / NAME).exists():
        return False
    try:
        state = follow(tree.root / NAME)
        if not state.separated:
            return False
        portfolio = Portfolio._in(tree)
        return portfolio._outside(portfolio._assigned(state))
    except wc.WorkflowError:
        return True


class Portfolio:
    """Issue, edit and inspect a portfolio. Inputs to add and replace are ordinary node references."""

    def __init__(self, *, instance: str | None = None, **where: Any):
        tree = store._open_tree(**where)
        # The methods below hold the rights in this delivery. A session with a delivery of its own, a reviewer for
        # instance, must be a designer there before it opens a different one.
        if host_actor():
            own = None
            with contextlib.suppress(wc.WorkflowError, FileNotFoundError):  # the last: a deleted current directory
                own = store.locate()
            if own is not None and own.root.resolve() != tree.root.resolve():
                _check(own, "portfolio")
        self._bind(tree, instance)

    @classmethod
    def _in(cls, tree: store.TreeStore) -> Portfolio:
        portfolio = cls.__new__(cls)
        portfolio._bind(tree, None)
        return portfolio

    def _bind(self, tree: store.TreeStore, instance: str | None) -> None:
        self._tree = tree
        self.path = tree.root / NAME
        session = (host_actor() or {}).get("session")
        self._bound = session is not None
        require(not session or instance is None or session == instance, "DELIVERY_DENIED",
                "the host assigned another live instance")
        self.instance = token(session or instance or "local")

    def _state(self) -> State:
        return self._assigned(read(self.path))

    @staticmethod
    def _assigned(state: State) -> State:
        require(state.config["farema"] == farema.resolve().metadata(), "FAREMA_PROFILE_MISMATCH",
                "restore this delivery's original process assignment")
        return state

    def _member(self, ref: str) -> dict:
        node_id = api._resolve(self._tree, ref)
        member, _, _ = native.read_node(self._tree, node_id)
        records = self._tree.read_provenance().get(node_id, [])
        return {**member, "branch": records[0].get("branch") if records else None}

    def _verify(self, state: State, key: str, *, history: bool = False) -> tuple[dict, dict]:
        require(key in state.retained, "MEMBER_MISSING", "no such historical member")
        archived = state.retained[key]
        nodes = {archived["node_id"]: archived}
        if history:
            # Two different nodes can deliver the same physical lens on different cuts.
            # Keep obligations from every delivered lineage when merging the measurement queue.
            for event in state.events:
                other = event["args"].get("candidate")
                if (event["accepted"] and event["action"] in ("init", "add", "replace")
                        and other["key"] == key):
                    nodes[other["node_id"]] = other
        notices = {}
        for node_id, expected in nodes.items():
            member, doc, attribution = native.read_node(self._tree, node_id)
            for name in ("project_hash", "catalog", "notices"):
                require(member[name] == expected[name], "PROJECT_CHANGED", "cannot recover the issued prescription")
            require(member["key"] == expected["key"], "PROJECT_CHANGED",
                    "cannot recover the issued prescription: physical key differs despite matching Project, catalog "
                    "and notices. Check the issuing Kit and Engine versions. For a historical export, use the original "
                    "builds on a workspace copy and a new output directory. Do not edit the ledger or reassign keys.")
            if node_id == archived["node_id"]:
                project = doc
            notices.update(attribution)
        return project, notices

    def _write(self, action: str, *, ref: str | None = None, causes: tuple[str, ...] = (),
               payload: dict | None = None, **args: Any) -> dict:
        with self._tree.locked():
            state = self._state() if self.path.exists() or action != "init" else State()
            rejected = None
            if args.get("spent_us", 0) is None:
                del args["spent_us"]
            submitted = payload if action in EVENTS else dict(args)
            session = (host_actor() or {}).get("session")
            try:
                if (state.config or args.get("config", {})).get("meter") == "host":
                    require(session is not None, "HOST_SESSION_REQUIRED", "a live host session is required")
                require(session == self.instance or not self._bound and session is None,
                        "DELIVERY_DENIED", "session changed since this client was opened")
                if state.events:
                    state.authorize(action, self.instance)
                if action == "packet":
                    binding = host_actor()
                    if binding is not None:
                        context = binding.get("context")
                        require(context == "fresh" or context is None and state.config.get("meter") != "host",
                                "DISCLOSURE_DENIED", "require a fresh host context for review")
                if action in EVENTS:
                    require(isinstance(payload, dict), "DELIVERY_INVALID", "pass an event object")
                    assert isinstance(payload, dict)
                    args = dict(payload)
                    require("candidate" not in args and (action == "candidate") == (ref is not None),
                            "DELIVERY_INVALID", "use a tree reference for candidate events only")
                if ref is not None:
                    args["candidate"] = self._member(ref)
                if action == "restore":
                    self._verify(state, args["key"])
                if action == "close":
                    for active in state.active:
                        self._verify(state, active)
                body = state.apply(action, args, self.instance, list(causes))
            except (wc.WorkflowError, KeyError, TypeError, ValueError, OverflowError) as exc:
                if not state.events:
                    raise
                rejected = exc if isinstance(exc, wc.WorkflowError) else wc.WorkflowError(
                    "DELIVERY_INVALID", "invalid event fields")
                state = self._state()
                # No free-form input, workspace paths or exception text in the portable denial.
                attempt: dict = {k: args[k] for k in ("expect", "spent_us") if type(args.get(k)) is int}
                if action == "access":
                    attempt["operation"] = token(args["operation"])
                if isinstance(args.get("key"), str) and store.HEX64.fullmatch(args["key"]):
                    attempt["key"] = args["key"]
                if isinstance(args.get("candidate"), dict):
                    attempted = args["candidate"].get("key")
                    if isinstance(attempted, str) and store.HEX64.fullmatch(attempted):
                        attempt["attempted_key"] = attempted
                attempt["request_sha256"] = wc.canonical_digest([action, submitted, causes, ref])
                body = state.apply(action, attempt, session or self.instance, [], rejected.code)
            event = state.append(body, wc.utc_now())
            wc.write_text_atomic(self.path, wc.canonical_json(state.document()) + "\n", durable=True)
            if rejected is not None:
                rejected.details["event_id"] = event["id"]
                raise rejected
            if event["role"] in ("optical", "mission"):
                # Never return the ledger envelope (clock, job history, spend, portfolio) to the reviewer.
                response: dict = {"status": "COMPLETED"}
                if action == "packet":
                    item = state.reviews[args["review"]]
                    response.update(packet=item["packets"][args["stage"]], delivery_sha256=event["delivery_sha256"])
                return response
            return {"status": "COMPLETED", **event, "event_id": event["id"]}

    def init(self, ref: str, *, task: str = "delivery", capacity: int | None = None, budget_us: int | None = None,
             arm: str = "B0", host: str | None = None, meter: str = "manual", public: dict | None = None,
             assignment: dict | None = None) -> dict:
        """Issue one design. Capacity, a CPU budget with its percentage cuts, an arm and a host are independent options."""
        guard_access("init")
        return self._write("init", ref=ref, spent_us=0, config={
            "task": task, "capacity": capacity, "budget_us": budget_us, "arm": arm, "run_id": uuid4().hex,
            "farema": farema.resolve().metadata(), "host": host, "meter": meter, "public": public,
            **({"assignment": assignment} if assignment is not None else {})})

    def event(self, action: str, data: dict, *, causes: tuple[str, ...] = (), ref: str | None = None) -> dict:
        """Apply a typed operation. The host binds the actor, supplies receipts and delivers isolated views."""
        require(action in EVENTS, "DELIVERY_INVALID", "use the typed portfolio methods for selection")
        return self._write(action, ref=ref, causes=causes, payload=data)

    def add(self, ref: str, *, expect: int, spent_us: int | None = None, causes: tuple[str, ...] = ()) -> dict:
        return self._write("add", ref=ref, expect=expect, spent_us=spent_us, causes=causes)

    def remove(self, key: str, *, expect: int, spent_us: int | None = None, causes: tuple[str, ...] = ()) -> dict:
        return self._write("remove", key=key, expect=expect, spent_us=spent_us, causes=causes)

    def replace(self, key: str, ref: str, *, expect: int, spent_us: int | None = None, causes: tuple[str, ...] = ()) -> dict:
        return self._write("replace", key=key, ref=ref, expect=expect, spent_us=spent_us, causes=causes)

    def restore(self, key: str, *, expect: int, spent_us: int | None = None, causes: tuple[str, ...] = ()) -> dict:
        return self._write("restore", key=key, expect=expect, spent_us=spent_us, causes=causes)

    def close(self, *, expect: int, spent_us: int | None = None, causes: tuple[str, ...] = ()) -> dict:
        return self._write("close", expect=expect, spent_us=spent_us, causes=causes)

    def _outside(self, state: State) -> bool:
        session = (host_actor() or {}).get("session")
        return (session is None and state.config.get("meter") == "host"
                or session != self.instance and (self._bound or session is not None)
                or state.role(self.instance) not in state.posts)

    def _visible(self, operation: str = "history", *, evaluator_only: bool = False) -> State:
        state = self._state()
        if evaluator_only or self._outside(state):
            self._write("access", operation=operation)
            raise wc.WorkflowError("DELIVERY_DENIED", "not a current designer")
        return state

    def list(self) -> dict:
        return self._visible().view()

    def snapshot(self, *cuts: int) -> dict:
        state = self._visible()
        return {"status": "COMPLETED", "snapshots": state.snapshots(cuts or None), "stop": state.stop}

    def ledger(self) -> dict:
        return self._visible().document()

    def export(self, out: str | Path, *, cuts: tuple[int, ...] | None = None, projects: bool = False) -> dict:
        """Keep the analyst's membership and raw ledger separate from the anonymous measurement queue.

        A budgeted run is exported once it has ended, with the designs of its cuts. Without a budget, export the
        active designs at any time.
        """
        state = self._visible()
        budget = state.config["budget_us"]
        require(state.stop or budget is None, "DELIVERY_OPEN", "export only after a terminal event")
        snapshots = state.snapshots(cuts)
        queue = sorted(state.active if budget is None else {k for v in snapshots.values() for k in v["keys"]})
        members = {key: self._verify(state, key, history=True) for key in queue}
        anonymous = {k: native.anonymous_project(p) for k, (p, _) in members.items()} if projects else {}
        folder = wc.prepare_output(out, False)
        wc.write_json(folder / "ledger.json", state.document())
        membership = {"schema": "os-optics-kit.membership.v1", "budget": budget,
                      "unit": "cpu_us", "stop_spent": state.stop_spent, "spent_us": state.spent,
                      "versions": state.versions, "snapshots": snapshots}
        wc.write_json(folder / "membership.json", membership)
        for key, doc in anonymous.items():
            member_dir = folder / "prescriptions" / key
            wc.write_json(member_dir / "project.json", doc)
            for sha, data in members[key][1].items():
                (member_dir / f"notice-{sha}").write_bytes(data)
        return {"status": "COMPLETED", "head": state.events[-1]["id"], "out": folder.as_posix(),
                "snapshots": snapshots, "projects": len(anonymous)}
