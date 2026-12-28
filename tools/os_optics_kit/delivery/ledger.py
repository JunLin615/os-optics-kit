"""The portable delivery record. Reapply every accepted transition, including equal-spend edits."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .. import farema, workflow_common as wc
from ..team import delivery_review
from . import observations, organization, resources
from .validation import digest, fields, integer, public_text, require, token

SCHEMA = "os-optics-kit.delivery.v1"
EDITS = ("init", "add", "remove", "replace", "restore", "close")
EVENTS = organization.ROSTER | resources.WORK | observations.HOST | delivery_review.ACTIONS


@dataclass
class State:
    """Derived state only. No mutable membership, clock, or revision lives beside the ledger."""

    config: dict = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    indexed: dict[str, dict] = field(default_factory=dict)
    observed_us: dict[str, int] = field(default_factory=dict)
    call_floor_us: dict[str, int] = field(default_factory=dict)
    active: list[str] = field(default_factory=list)
    retained: dict[str, dict] = field(default_factory=dict)
    versions: list[dict] = field(default_factory=list)
    spent: int = 0
    stop: str | None = None
    posts: dict[str, str | None] = field(default_factory=dict)

    rights: dict = field(default_factory=dict)
    instances: set[str] = field(default_factory=set)
    tasks: dict[str, dict] = field(default_factory=dict)
    calls: dict[str, dict] = field(default_factory=dict)
    jobs: dict[str, dict] = field(default_factory=dict)
    decisions: set[str] = field(default_factory=set)
    reviews: dict[str, dict] = field(default_factory=dict)
    executions: dict[str, dict] = field(default_factory=dict)
    transmissions: set[str] = field(default_factory=set)
    signals: dict[str, dict] = field(default_factory=dict)
    stop_spent: int | None = None
    scheduler: str | None = None
    external_pending: bool | None = False

    @property
    def owner(self) -> str:
        return self.rights["owner"]

    @property
    def revision(self) -> int:
        return len(self.versions) - 1

    @property
    def reconciled(self) -> bool:
        return not observations.pending(self) and self.external_pending is False and self.scheduler != "unknown"

    @property
    def separated(self) -> bool:
        """Whether the caller asked for separate actors, with a host or a team. Otherwise there is one designer, whichever
        session does the work, and nobody to keep out."""
        return bool(self.config.get("host")) or self.config["arm"] != "B0" or "assignment" in self.config

    def role(self, instance: str) -> str | None:
        if self.config and not self.separated:
            return self.owner
        if instance == self.config.get("host"):
            return "host"
        for review in self.reviews.values():
            if review["instance"] == instance:
                return review["kind"]
        return next((r for r, who in self.posts.items() if who == instance), None)

    def task(self, name: str, role: str | None) -> dict:
        item = self.tasks.get(token(name))
        require(item and item["post"] == role and not item["done"], "DELIVERY_DENIED", "not this post's live task")
        assert item is not None
        return item

    def initialize(self, config: dict, actor: str) -> None:
        token(config["task"])
        for limit in ("capacity", "budget_us"):
            if config[limit] is not None:
                integer(config[limit], 1)
        fields(config, "arm task capacity budget_us run_id farema", "host meter public assignment")
        token(config["run_id"])
        self.config = config
        if "assignment" in config:
            self.rights = organization.capabilities(config["arm"], config["farema"], config["assignment"])
        else:
            self.rights = farema.delivery_capabilities(config["arm"], config["farema"])
        self.posts = dict.fromkeys(self.rights["posts"])
        self.posts[self.owner] = actor
        self.instances.add(actor)
        if config.get("host"):
            require(config["budget_us"] is not None, "BUDGET_MISSING", "a host meters against a CPU budget")
            host = token(config["host"])
            require(host != actor and config["meter"] in ("host", "synthetic"),
                    "DELIVERY_INVALID", "bind a separate meter")
            self.instances.add(host)
            if config["meter"] == "host":
                self.external_pending = None
        else:
            require(config.get("meter", "manual") == "manual", "DELIVERY_INVALID", "provide a host for metering")
        if config.get("public") is not None:
            fields(config["public"], "brief constraints")
            for value in config["public"].values():
                public_text(value)

    def authorize(self, action: str, actor: str) -> None:
        role = self.role(actor)
        require(action != "access", "DELIVERY_DENIED", "this session has no design post in the team delivery here. "
                "Bind it to another requirement to do other work")
        require(action in EVENTS or action in EDITS, "DELIVERY_INVALID", "unknown operation")
        if action in observations.HOST:
            allowed = role == "host"
        elif action in ("packet", "judgment"):
            allowed = role in ("mission", "optical")
        elif action in ("call-start", "call-end"):
            allowed = role in self.posts or role in ("mission", "optical") or action == "call-end" and role == "host"
        elif action == "record":
            allowed = role == "secretary" and self.rights.get("secretary", False)
        elif action in ("job", "retry"):
            allowed = role in self.posts and organization.executes(self, role)
        elif action in ("decision", "observe", "cancel", "candidate", "finish-task"):
            allowed = role in self.posts
            if "assignment" in self.config and role == "secretary":
                allowed = action in ("observe", "finish-task")
        else:
            allowed = role == self.owner or action == "assign" and role == "host"
        require(allowed, "DELIVERY_DENIED", "operation denied for this live instance")
        require(not self.stop or action in ("receipt", "call-end", "signal", "settle"),
                "DELIVERY_CLOSED", "delivery has already ended")
        require(action != "init", "DELIVERY_EXISTS", "this requirement already has a portfolio")

    def edit(self, action: str, args: dict, seq: int) -> None:
        fields(args, {
            "init": "config candidate", "add": "candidate expect", "replace": "key candidate expect",
            "restore": "key expect", "remove": "key expect", "close": "expect",
        }[action], "spent_us")
        if action != "init":
            require(integer(args["expect"]) == self.revision, "REVISION_CHANGED",
                    "read the latest portfolio before trying again", actual=self.revision)
        member = args.get("candidate", {})
        old = args.get("key", "")
        updated = list(self.active)
        index = len(updated)
        if action in ("remove", "replace"):
            require(digest(old) in updated, "MEMBER_MISSING", "the member is not active")
            index = updated.index(old)
            updated.pop(index)
        if action == "restore":
            require(digest(old) in self.retained, "MEMBER_MISSING", "no such historical member")
            member = self.retained[old]
        if action in ("init", "add", "replace", "restore"):
            require(isinstance(member, dict) and "key" in member, "DELIVERY_INVALID", "a node is required")
            key = digest(member["key"])
            digest(member["node_id"])
            digest(member["project_hash"])
            require(key not in self.active, "DUPLICATE_PRESCRIPTION", "this prescription is already active", key=key)
            capacity = self.config["capacity"]
            require(capacity is None or len(updated) < capacity, "PORTFOLIO_FULL", "use replace or remove at capacity")
            updated.insert(index, key)
            self.retained[key] = member
        if action == "close":
            require(self.reconciled, "WORK_PENDING", "reconcile outstanding work before closure")
            self.stop = "closed"
        self.active = updated
        self.versions.append({"seq": seq, "spent": self.spent, "keys": list(updated)})

    def apply(self, action: str, args: dict, actor: str, causes: list[str], rejection: str | None = None) -> dict:
        """Build the canonical event body from the request, independently of the writer's clock and disk."""
        token(actor)
        seq = len(self.events)
        before, role = self.active, self.role(actor)
        extra = {}
        if rejection is None:
            if seq == 0:
                require(action == "init", "DELIVERY_INVALID", "need issue-time membership")
                self.initialize(args["config"], actor)
                role = self.role(actor)
            else:
                self.authorize(action, actor)
            require(isinstance(causes, list) and all(digest(c) in self.indexed and
                    self.indexed[c]["accepted"] for c in causes), "CAUSE_MISSING", "cite earlier accepted event IDs")
            if role in ("mission", "optical"):
                require(not causes, "DISCLOSURE_DENIED", "reviewers use only their own packets")
            if "call" in args and action not in ("call-start", "call-end"):
                call = self.calls.get(token(args["call"]))
                require(call and call["instance"] == actor and "ended" not in call,
                        "DELIVERY_DENIED", "not this instance's active call")
            if action in EDITS:
                budget, host = self.config["budget_us"], self.config.get("host")
                # With a host its receipts are the reading, and a running job moves it between two commands.
                require("spent_us" in args or budget is None or host, "SPEND_INVALID",
                        "give the cumulative optical CPU reading")
                spent = integer(args.get("spent_us", self.spent))
                # Without a host the closing reading is the only record of an overrun.
                final = action == "close" and not host
                require(self.spent <= spent and (budget is None or spent < budget or final) and (seq or spent == 0)
                        and (not host or spent == self.spent),
                        "SPEND_INVALID", "use the current optical CPU reading before the hard boundary")
                self.spent = spent
                for c in causes:
                    event = self.indexed[c]
                    if event["action"] == "candidate" and action in ("add", "replace"):
                        require(event["args"]["candidate"]["node_id"] == args["candidate"]["node_id"],
                                "CAUSE_MISSING", "candidate differs from this selection")
                self.edit(action, args, seq)
            elif action in organization.ROSTER:
                if action == "call-start" and "inputs" in args:
                    require(isinstance(args["inputs"], list) and all(digest(i) for i in args["inputs"]),
                            "DELIVERY_INVALID", "use digests of observed inputs")
                organization.change(self, action, actor, args, self.available_us(causes))
            elif action in delivery_review.ACTIONS:
                packet = delivery_review.review(self, action, actor, args)
                if packet is not None:
                    extra["delivery_sha256"] = wc.canonical_digest(packet)
            elif action in resources.WORK:
                resources.work(self, action, actor, args, causes)
            elif action in observations.HOST:
                result = observations.host_event(self, action, args)
                if result:
                    self.scheduler = result
                    self.external_pending = args["pending"]
                    extra["boundary"] = result
            if self.stop and self.stop_spent is None:
                # A final counter can arrive beyond the limit. Keep the entire charge in spent_us
                # and take the membership cut at the first boundary of the original allowance.
                budget = self.config["budget_us"]
                self.stop_spent = self.spent if budget is None else min(self.spent, budget)
        else:
            token(rejection)
            if rejection == "HOST_SESSION_REQUIRED":
                role = None
            require(seq > 0, "DELIVERY_INVALID", "no initial membership")
            fields(args, "request_sha256", "key attempted_key spent_us expect operation")
            require(not causes and action in EVENTS | set(EDITS) | {"access"},
                    "DELIVERY_INVALID", "invalid denied request")
            if "operation" in args:
                token(args["operation"])
            for name in ("request_sha256", "key", "attempted_key"):
                if name in args:
                    digest(args[name])
        return {"seq": seq, "previous": self.events[-1]["id"] if seq else None,
                "task": self.config["task"], "role": role, "instance": actor,
                "spent_us": self.spent, "action": action, "args": args, "causes": causes,
                "accepted": rejection is None, "reason": rejection, "revision": self.revision,
                "before": before, "after": self.active, "stop": self.stop, **extra}

    def available_us(self, causes: list[str]) -> int:
        return max((self.observed_us[c] for c in causes), default=0)

    def append(self, body: dict, timestamp: str) -> dict:
        clock = datetime.fromisoformat(timestamp)
        require(clock.utcoffset() is not None, "DELIVERY_INVALID", "event clock needs a UTC offset")
        event = {**body, "timestamp": timestamp}
        event["id"] = wc.canonical_digest(event)
        if event["accepted"]:
            # A causal chain carries its latest observed time. Unrelated jobs may run concurrently
            # and their final receipts can arrive in either order.
            earliest = self.available_us(event["causes"])
            args = event["args"]
            call = args.get("call")
            if event["action"] == "receipt":
                earliest = max(earliest, args["started_us"] + args["wall_us"])
            elif event["action"] in ("packet", "judgment"):
                review = self.reviews[args["review"]]
                call = next(k for k, c in self.calls.items()
                            if c["instance"] == event["instance"] and "ended" not in c)
                earliest = max(earliest, review["available_us"])
            if call is not None:
                earliest = max(earliest, self.call_floor_us.get(call, 0),
                               args.get("ended_us", self.calls[call]["started_us"]))
                self.call_floor_us[call] = earliest
            if event["action"] in ("packet", "judgment"):
                self.reviews[args["review"]]["available_us"] = earliest
            self.observed_us[event["id"]] = earliest
        self.events.append(event)
        self.indexed[event["id"]] = event
        return event

    def document(self) -> dict:
        return {"schema": SCHEMA, "events": self.events, "head": self.events[-1]["id"]}

    def view(self) -> dict:
        assignment = {"assignment": self.config["assignment"]} if "assignment" in self.config else {}
        return {**assignment, "status": "COMPLETED", "task": self.config["task"], "capacity": self.config["capacity"],
                "revision": self.revision, "spent_us": self.spent, "budget_us": self.config["budget_us"],
                "stop": self.stop, "event_id": self.events[-1]["id"], "keys": self.active,
                "members": [self.retained[k] for k in self.active],
                "historical": sorted(set(self.retained) - set(self.active)), "run_id": self.config["run_id"],
                "meter": self.config.get("meter", "manual"), "roles": self.posts, "capabilities": self.rights,
                "tasks": self.tasks, "calls": self.calls, "jobs": self.jobs, "reviews": delivery_review.audit(self),
                "stop_spent": self.stop_spent, "scheduler": self.scheduler, "external_pending": self.external_pending}

    def snapshots(self, cuts: tuple[int, ...] | None = None) -> dict:
        """Exact integer cuts, by default 50 and 100. Zero always means issue, even if there were later edits at zero."""
        budget = self.config["budget_us"]
        if budget is None:
            require(not cuts, "BUDGET_MISSING", "percentage cuts need a CPU budget")
            return {}
        views = {}
        for cut in (0, *((50, 100) if cuts is None else cuts)):
            require(integer(cut) <= 100, "DELIVERY_INVALID", "percentages must be between 0 and 100")
            item = next(v for v in reversed(self.versions) if v["spent"] * 100 <= budget * cut)
            if cut == 0:
                item = self.versions[0]
            # While open, another edit can still land at the current reading and change this cut.
            if cut and not self.stop and self.spent * 100 <= budget * cut:
                views[str(cut)] = {"state": "unknown", "keys": None}
            else:
                views[str(cut)] = {"state": "active" if item["keys"] else "empty", **item}
        return views


def fold(document: dict, known: State | None = None) -> State:
    """Recognize a whole, ordered ledger. The recipient should retain the terminal head independently.

    ``known`` is the state of an earlier reading. It is continued, and must not be used after a failure, when the
    ledger still begins with the same events."""
    state = State()
    try:
        if document["schema"] != SCHEMA or not isinstance(document["events"], list) or not document["events"]:
            raise ValueError
        if known is not None and document["events"][:len(known.events)] == known.events:
            state = known
        for item in document["events"][len(state.events):]:
            body = state.apply(item["action"], item["args"], item["instance"], item["causes"], item["reason"])
            rebuilt = state.append(body, item["timestamp"])
            if wc.canonical_json(rebuilt) != wc.canonical_json(item):
                raise ValueError
        if document["head"] != state.events[-1]["id"]:
            raise ValueError
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, wc.WorkflowError):
        raise wc.WorkflowError("DELIVERY_CORRUPT", "cannot verify the ordered delivery ledger",
                               checked=len(state.events)) from None
    return state


def replay(document: dict, *, cuts: tuple[int, ...] | None = None, head: str | None = None) -> dict:
    """Replay exported evidence without a workspace, Engine, or evaluation."""
    from ..design_scope import guard_delivery

    guard_delivery("replay")
    state = fold(document)
    require(head is None or head == document["head"], "DELIVERY_CORRUPT", "different terminal event")
    return {**state.view(), "versions": state.versions, "snapshots": state.snapshots(cuts),
            **resources.telemetry(state), **observations.history(state)}
