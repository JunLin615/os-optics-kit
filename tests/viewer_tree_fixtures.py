"""Design trees written by hand for the Viewer's tree tests (tests/test_viewer_tree_solutions.py and the browser test
of the tree panel): a tree root in the published formats (nodes, objects, refs, the journal, provenance records,
marks, solution records, a requirement's registration), written file by file with no Kit writer and no lock, so a tree
of a few thousand nodes takes a second and every record is exactly what the test says.

``HandTree(root)`` writes the tree whose folder is ``root``: ``<workspace>/.os-optics`` (the workspace-wide tree) or
``<workspace>/.os-optics/designs/<id>`` (a requirement's). ``write()`` puts the journal, the refs and the records on
disk; until then nothing but nodes and objects is there.
"""

from __future__ import annotations

import json
from pathlib import Path
import time

from os_optics_kit.tree import solutions as sol
from tests.tree_fixtures import NODE_SCHEMA, canonical_digest, sha256

EVENT_SCHEMA = "os-optics-kit.tree.event"
T0 = 1797552000  # 2026-12-18T00:00:00Z: the first node's time; each later record is a minute on


def stamp(seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def metric(name: str, value: float, *, low: float | None = None, high: float | None = None, unit: str = "mm",
           status: str | None = None) -> dict:
    """One target metric of a node as a run records it (``status`` default: PASS inside the bounds, else FAIL)."""
    bounds = {**({"minimum": low} if low is not None else {}), **({"maximum": high} if high is not None else {})}
    inside = (low is None or value >= low) and (high is None or value <= high)
    return {"id": name, "metric": f"{name}_{unit}", "unit": unit, "value": value, "value_kind": "EXACT",
            "value_basis": None, "bounds": bounds, "status": status or ("PASS" if inside else "FAIL"),
            "assessment": "MET" if inside else "UNMET"}


def register(workspace: Path, design: str, *, name: str | None = None, statement: str | None = None,
             title: str | None = None, spec: str | None = None, created_at: str = "2026-12-18T00:00:00Z") -> Path:
    """A requirement's registration (``design.json``); ``title``/``spec`` alone: one written before names and
    statements. Returns the requirement's tree root."""
    folder = Path(workspace) / ".os-optics" / "designs" / design
    folder.mkdir(parents=True, exist_ok=True)
    record = {"schema": "os-optics.design", "v": 1, "id": design, "title": title if title is not None else name,
              "spec": spec if spec is not None else (statement or "")[:300], "created_at": created_at,
              "updated_at": created_at, "created_by": {"root": "conversation-x"}, "source": None}
    if name is not None:
        record["name"] = name
    if statement is not None:
        record["requirement"] = statement
    (folder / "design.json").write_text(json.dumps(record), encoding="utf-8")
    return folder


class HandTree:
    """One tree written by hand (module docstring). ``commit`` adds a node to a solution (its parent: the solution's
    newest node, else ``parent``) and journals it; ``solution`` stores a solution record; ``status``, ``title`` and
    ``mark`` append marks; ``write`` puts everything on disk."""

    def __init__(self, root: Path, *, head: str | None = None) -> None:
        self.root = Path(root)
        self.head = head
        self.events: list[dict] = []
        self.provenance: list[dict] = []
        self.marks: list[dict] = []
        self.tips: dict[str, str] = {}
        self.clock = float(T0)
        for sub in ("objects", "nodes", "refs/heads", "artifacts", "events", "tmp", "solutions"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "VERSION").write_bytes(b'{"schema":"os-optics-kit.tree","schema_version":1}\n')
        (self.root / "lock").touch()

    def tick(self) -> str:
        self.clock += 60
        return stamp(self.clock)

    def node(self, label: str, parents: list[str], *, message: str | None, metrics: list[dict] | None) -> str:
        """A stored node (a made-up Project object) that no event names yet."""
        data = (json.dumps({"synthetic": label}, sort_keys=True, indent=2) + "\n").encode("ascii")
        project_hash = sha256(b"osc1-fake:" + data)
        path = self.root / "objects" / project_hash[:2] / f"{project_hash}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        identity = {
            "parents": list(parents),
            "project": {"hash": project_hash, "sha256": sha256(data), "size": len(data)},
            "edit": {"message": message, "base": parents[0] if parents else None, "changes": []},
            "metrics": {"items": metrics, "provenance": {"source": "run"}} if metrics is not None else None,
            "engine": {"version": "0.0.0", "build_id": "0.0.0+synthetic"},
            "catalog": {"pinned_version": None, "active_version": None, "active_sha256": None},
            "artifacts": [], "resources": []}
        node_id = canonical_digest(identity)
        document = {"schema": NODE_SCHEMA, "schema_version": 1, "node_id": node_id, "identity": identity,
                    "recorded": {"t": stamp(self.clock), "host": None, "pid": None, "kit_version": "0"}}
        (self.root / "nodes" / f"{node_id}.json").write_bytes(
            (json.dumps(document, sort_keys=True, indent=2) + "\n").encode("ascii"))
        return node_id

    def commit(self, branch: str, message: str | None = None, *, parent: str | None = None, auto: bool = False,
               conversation: str | None = None, metrics: list[dict] | None = None, record: bool = True) -> str:
        """One commit on ``branch``: a node whose parent is the branch's newest node (else ``parent``), its ``commit``
        event and (``record``) its provenance record: ``auto`` for one the Kit made for a finished run,
        ``conversation`` the conversation that wrote it."""
        at = self.tick()
        old = self.tips.get(branch)
        base = old if old is not None else parent
        node_id = self.node(f"{branch}-{len(self.events)}", [base] if base else [], message=message, metrics=metrics)
        self.events.append({"schema": EVENT_SCHEMA, "v": 1, "seq": len(self.events) + 1, "t": at, "type": "commit",
                            "branch": branch, "old": old, "new": node_id, "node_id": node_id,
                            "parents": [base] if base else [], "summary": message, "changes": 0})
        self.tips[branch] = node_id
        if self.head is None:
            self.head = branch
        if record:
            actor = {"session": conversation, "root": conversation} if conversation else None
            self.provenance.append({"v": 1, "node": node_id, "branch": branch, "run": None, "at": at, "actor": actor,
                                    **({"auto": True, "kind": "run"} if auto else {})})
        return node_id

    def solution(self, name: str, *, title: str | None = None, start: str | None = None,
                 origin: str = "start") -> None:
        """The stored record of solution ``name`` (``start``: the node it starts from; None: the requirement)."""
        record = sol.solution_record(name, title=title, start=start, actor=None, origin=origin,
                                     created_at=self.tick())
        (self.root / "solutions" / f"{name}.json").write_bytes(sol.solution_bytes(record))

    def status(self, name: str, status: str, reason: str | None = None) -> None:
        self.marks.append({"v": 1, "kind": "solution.status", "solution": name, "status": status, "reason": reason,
                           "actor": None, "at": self.tick()})

    def title(self, name: str, title: str) -> None:
        self.marks.append({"v": 1, "kind": "solution.title", "solution": name, "title": title, "actor": None,
                           "at": self.tick()})

    def mark(self, node_id: str, mark: str = "milestone", *, on: bool = True, message: str | None = None) -> None:
        self.marks.append({"v": 1, "kind": "node.mark", "node": node_id, "mark": mark, "on": on, "message": message,
                           "actor": None, "at": self.tick()})

    def write(self) -> "HandTree":
        """The journal, the refs, HEAD, the provenance and the marks as they stand (every call writes them whole)."""
        lines = "".join(canonical(event) + "\n" for event in self.events)
        (self.root / "events.jsonl").write_bytes(lines.encode("ascii"))
        for branch, node_id in self.tips.items():
            (self.root / "refs" / "heads" / branch).write_bytes((node_id + "\n").encode("ascii"))
        if self.head is not None:
            (self.root / "refs" / "HEAD").write_bytes(f"ref: refs/heads/{self.head}\n".encode("ascii"))
        if self.provenance:
            (self.root / "provenance.jsonl").write_bytes(
                "".join(canonical(r) + "\n" for r in self.provenance).encode("utf-8"))
        return self.write_marks()

    def write_marks(self) -> "HandTree":
        """The marks alone (nothing else of the tree is touched)."""
        if self.marks:
            (self.root / "marks.jsonl").write_bytes("".join(canonical(r) + "\n" for r in self.marks).encode("utf-8"))
        return self


STATEMENT = ("780 nm beam expander: 3 mm input beam, 2x expansion, collimated output. Shortest overall length that "
             "keeps the wavefront error under a twentieth of a wave. Catalog lenses first; a custom asphere only when "
             "the catalog cannot meet the length.\nDeliver the lens list, the spacing and the tolerance budget.")


def two_solutions(workspace: Path, design: str = "d-aaaaaaaaaaaa", *, mine: str = "conversation-a",
                  other: str = "conversation-b") -> dict:
    """A requirement with a statement and two solutions and a third hanging from the second, as a host and the Kit
    leave them:

    * ``galilean`` (title "Catalog Galilean"), abandoned with a reason: a baseline milestone by ``other``, four
      automatic nodes, one milestone;
    * ``asphere`` ("Custom asphere"), started from the Galilean baseline, chosen: a milestone by ``mine``, six automatic
      nodes of ``mine``, a milestone, three automatic nodes, a delivered milestone;
    * ``asphere-short`` (no title), started from the asphere's second milestone, active: two automatic nodes of
      ``other`` and a milestone.

    Returns ``{"root", "ids": {name: [node ids, oldest first]}, "tree"}``."""
    root = register(workspace, design, name="780 nm 2x beam expander", statement=STATEMENT)
    tree = HandTree(root, head="galilean")
    ids: dict[str, list[str]] = {"galilean": [], "asphere": [], "asphere-short": []}

    def add(branch: str, message: str | None, **options) -> str:
        node_id = tree.commit(branch, message, **options)
        ids[branch].append(node_id)
        return node_id

    tree.solution("galilean", title="Catalog Galilean")
    add("galilean", "baseline: catalog Galilean pair", conversation=other,
        metrics=[metric("length", 148.0, high=120.0), metric("wavefront", 0.031, high=0.05, unit="waves")])
    for step in range(4):
        add("galilean", None, auto=True, conversation=other,
            metrics=[metric("length", 141.0 - step, high=120.0), metric("wavefront", 0.034, high=0.05, unit="waves")])
    add("galilean", "shortest catalog pair that still collimates", conversation=other,
        metrics=[metric("length", 132.5, high=120.0), metric("wavefront", 0.047, high=0.05, unit="waves")])
    tree.status("galilean", "abandoned", "No catalog pair gets under 120 mm")

    tree.solution("asphere", title="Custom asphere", start=ids["galilean"][0])
    add("asphere", "asphere on the first lens", parent=ids["galilean"][0], conversation=mine,
        metrics=[metric("length", 118.0, high=120.0), metric("wavefront", 0.044, high=0.05, unit="waves")])
    for step in range(6):
        add("asphere", None, auto=True, conversation=mine,
            metrics=[metric("length", 117.0 - step, high=120.0), metric("wavefront", 0.04, high=0.05, unit="waves")])
    add("asphere", "conic and spacing re-optimized", conversation=mine,
        metrics=[metric("length", 109.2, high=120.0), metric("wavefront", 0.021, high=0.05, unit="waves")])
    for step in range(3):
        add("asphere", None, auto=True, conversation=mine,
            metrics=[metric("length", 109.0 - step / 10, high=120.0),
                     metric("wavefront", 0.02, high=0.05, unit="waves")])
    delivered = add("asphere", "tolerance budget closed", conversation=mine,
                    metrics=[metric("length", 108.6, high=120.0), metric("wavefront", 0.019, high=0.05, unit="waves"),
                             metric("yield", 0.97, low=0.9, unit="")])
    tree.mark(delivered, "delivery")
    tree.status("asphere", "chosen")

    tree.solution("asphere-short", start=ids["asphere"][7])
    for step in range(2):
        add("asphere-short", None, parent=ids["asphere"][7], auto=True, conversation=other,
            metrics=[metric("length", 104.0 - step, high=120.0), metric("wavefront", 0.058, high=0.05, unit="waves")])
    add("asphere-short", "shorter, wavefront over the limit", conversation=other,
        metrics=[metric("length", 101.3, high=120.0), metric("wavefront", 0.056, high=0.05, unit="waves")])
    tree.write()
    return {"root": root, "ids": ids, "tree": tree}


def large(root: Path, *, solutions: int = 6, nodes: int = 3000, every: int = 150) -> HandTree:
    """A tree of ``nodes`` nodes spread over ``solutions`` solutions (round-robin, so their commits interleave):
    automatic nodes, with a milestone every ``every`` nodes of a solution. Each later solution starts from the first
    one's first node."""
    tree = HandTree(root, head="s1")
    first: str | None = None
    counts = [0] * solutions
    for index in range(nodes):
        which = index % solutions
        name = f"s{which + 1}"
        counts[which] += 1
        milestone = counts[which] % every == 1
        node_id = tree.commit(name, f"milestone {counts[which] // every + 1} of {name}" if milestone else None,
                              parent=None if which == 0 else first, auto=not milestone,
                              metrics=[metric("length", 150.0 - index / 100, high=140.0)])
        if first is None:
            first = node_id
    return tree.write()
