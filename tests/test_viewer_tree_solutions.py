"""The Viewer's tree documents as the summary-first tree panel reads them (``viewer/tree_source.py``): a node's
``solution``, ``ordinal``, ``label``, ``milestone``, ``marks`` and ``auto``; a tree's and a scope group's
``requirement`` and ``solutions`` (status, reason, title, start, counts, milestones, metrics, conversations, the runs in
progress).

With records (a requirement's registration, solution records, marks, automatic commits: ``viewer_tree_fixtures``) and
without (the committed fixture of an earlier kit, ``docs/design-tree/fixture``: its solutions are derived); marks, an
abandoned and a chosen solution; attempts in progress from a callable, from a stand-in hub and from a real live hub;
the fingerprint moving with a mark, a solution record, the registration and a run; damaged records; a tree larger than
a document holds. Nothing here writes a store.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import queue
import re
import shutil
import threading
import time
import unittest
from unittest import mock

from os_optics_kit import workflow_common as wc
from os_optics_kit.tree import store as st
from os_optics_kit.viewer import LocalViewerServer, ViewerSession, resolve_target
from os_optics_kit.viewer import tree_source as ts
from tests import viewer_tree_fixtures as vf
from tests.test_live_viewer import _Case
from tests.test_viewer import _http_get_status_json, _SSEClient
from tests.workflow_fixtures import ROOT, TempDir, quiet_environment, requires_engine

FIXTURE = ROOT / "docs" / "design-tree" / "fixture"
INDEX = json.loads((ROOT / "docs" / "design-tree" / "fixture-index.json").read_text(encoding="utf-8"))
HOME_PROJECT = ROOT / "cases" / "ideal-lens-focus" / "project.json"
A, B = "d-aaaaaaaaaaaa", "d-bbbbbbbbbbbb"
LABEL_KEYS = ("solution", "ordinal", "label", "milestone", "marks", "auto")


def _without_time(requirement):
    """A requirement summary without its ``created_at`` (when the fixture wrote it: the Live page's strip marks it)."""
    return None if requirement is None else {k: v for k, v in requirement.items() if k != "created_at"}


def _digest(folder: Path) -> dict[str, str]:
    return {path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(folder.rglob("*")) if path.is_file()}


def _attempt(key: str, design: str | None, **fields) -> dict:
    """An attempt as the live hub lists it: started, not finished."""
    return {"attempt_key": key, "status": "running", "end": None, "design": design, "superseded": False, **fields}


class _Workspace(unittest.TestCase):
    """A workspace with its own (empty) tree, as the launcher leaves it, and the sources over it."""

    def setUp(self) -> None:
        tmp = TempDir()
        self.tmp = tmp.__enter__()
        self.addCleanup(tmp.__exit__, None, None, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        st.open_store(self.ws, create=True, design=None)
        patch = mock.patch.object(ts, "RUNNING_TTL_S", 0.0)  # every read asks for the attempts again
        patch.start()
        self.addCleanup(patch.stop)

    def scoped(self, **options) -> ts.ScopedTrees:
        base = ts.TreeSource(self.ws, poll_interval=60)
        scoped = ts.ScopedTrees(base, **options)
        self.addCleanup(base.close)
        self.addCleanup(scoped.close)
        return scoped

    @staticmethod
    def group(scoped: ts.ScopedTrees, design: str = A, *, nodes: bool = True, sessions: tuple[str, ...] = ()) -> dict:
        return scoped.document(ts.Scope("design", design, sessions), nodes=nodes)["groups"][0]


class WithoutRecordsTests(unittest.TestCase):
    """The committed fixture: a tree of an earlier kit (no solution record, no mark, no provenance)."""

    def test_the_fixture_reads_as_history_with_derived_solutions(self) -> None:
        before = _digest(FIXTURE)
        source = ts.TreeSource(FIXTURE, poll_interval=60)
        scoped = ts.ScopedTrees(source)
        try:
            state = source.state()
            self.assertIsNone(state["requirement"])
            got = {s["name"]: s for s in state["solutions"]}
            self.assertEqual(list(got), ["main", "cand-a", "cand-b"])  # oldest first
            self.assertEqual([(s["status"], s["title"], s["reason"], s["registered"]) for s in got.values()],
                             [("active", None, None, False)] * 3)
            self.assertIsNone(got["main"]["from"])
            m03 = INDEX["nodes"]["m03"]["node_id"]
            for name in ("cand-a", "cand-b"):
                self.assertEqual(got[name]["from"], {"node": m03, "solution": "main"})
            # every node an earlier kit committed was committed on purpose: a milestone
            self.assertEqual({name: (s["nodes"], s["milestone_count"]) for name, s in got.items()},
                             {"main": (8, 8), "cand-a": (6, 6), "cand-b": (6, 6)})
            self.assertEqual(got["main"]["last"]["label"], "main\u00b78")
            self.assertEqual([i["id"] for i in got["main"]["metrics"]["items"]],
                             ["pupil_radius", "spot_radius", "waist_offset"])
            self.assertTrue(all(s["running"] == [] and s["conversations"] == [] for s in got.values()))
            self.assertEqual((state["chosen"], state["unassigned"], state["running"]), (None, {"nodes": 0}, 0))
            self.assertEqual(state["counts"], {"nodes": 20, "solutions": 3, "milestones": 20})

            nodes = {n["node_id"]: n for n in source.nodes()["nodes"]}
            labels = {key: {k: nodes[entry["node_id"]][k] for k in LABEL_KEYS} for key, entry in INDEX["nodes"].items()}
            self.assertEqual(labels["m01"], {"solution": "main", "ordinal": 1, "label": "main\u00b71",
                                             "milestone": True, "marks": ["milestone"], "auto": False})
            self.assertEqual((labels["m08"]["label"], labels["a01"]["label"], labels["b06"]["label"]),
                             ("main\u00b78", "cand-a\u00b71", "cand-b\u00b76"))
            self.assertTrue(all(entry["milestone"] and not entry["auto"] for entry in labels.values()))

            # the same tree as the whole-workspace scope lists it: one group, the history
            doc = scoped.document(ts.Scope("workspace", None, ()))
            self.assertEqual([(g["store"], g["historical"], g["requirement"]) for g in doc["groups"]],
                             [(ts.HISTORY, True, None)])
            group = doc["groups"][0]
            self.assertEqual([s["name"] for s in group["solutions"]], ["main", "cand-a", "cand-b"])
            self.assertEqual((group["node_count"], len(group["nodes"]), group["truncated"]), (20, 20, False))
            self.assertNotIn("basis", group)
        finally:
            scoped.close()
            source.close()
        self.assertEqual(_digest(FIXTURE), before)


class WithRecordsTests(_Workspace):
    """A requirement with a statement, three solutions (one abandoned, one chosen, one hanging from the chosen one),
    automatic nodes and a delivery mark."""

    def test_a_run_s_node_made_a_milestone_reads_by_what_was_said_when_it_was_marked(self) -> None:
        """A commit of the Project a run recorded makes that node a milestone and keeps its words on the mark (the
        node keeps the run's message, here none): the node's ``note`` is the newest such text, as ``node status``
        lists the milestone; a mark without words leaves it; a node nobody marked has none."""
        root = vf.register(self.ws, A, name="Notes", statement="marks and their words")
        tree = vf.HandTree(root, head="s1")
        run = tree.commit("s1", None, auto=True)
        quiet = tree.commit("s1", None, auto=True)
        tree.mark(run, "milestone", message="baseline: catalog pair")
        tree.mark(run, "delivery")
        tree.write()
        by_id = {n["node_id"]: n for n in self.group(self.scoped())["nodes"]}
        self.assertEqual((by_id[run]["message"], by_id[run]["note"], by_id[run]["marks"]),
                         (None, "baseline: catalog pair", ["milestone", "delivery"]))
        self.assertEqual((by_id[quiet]["note"], by_id[quiet]["milestone"]), (None, False))

    def test_requirement_solutions_and_node_labels(self) -> None:
        made = vf.two_solutions(self.ws, A)
        before = _digest(self.ws)
        ids = made["ids"]
        group = self.group(self.scoped())
        self.assertEqual(_without_time(group["requirement"]), {"id": A, "name": "780 nm 2x beam expander", "statement": vf.STATEMENT})
        self.assertEqual((group["title"], group["historical"], group["exists"]),
                         ("780 nm 2x beam expander", False, True))
        got = {s["name"]: s for s in group["solutions"]}
        self.assertEqual(list(got), ["galilean", "asphere", "asphere-short"])
        self.assertEqual([(s["title"], s["status"], s["reason"]) for s in got.values()],
                         [("Catalog Galilean", "abandoned", "No catalog pair gets under 120 mm"),
                          ("Custom asphere", "chosen", None), (None, "active", None)])
        self.assertEqual(group["chosen"], "asphere")
        self.assertEqual((got["galilean"]["from"], got["asphere"]["from"], got["asphere-short"]["from"]),
                         (None, {"node": ids["galilean"][0], "solution": "galilean"},
                          {"node": ids["asphere"][7], "solution": "asphere"}))
        self.assertEqual({name: (s["nodes"], s["milestone_count"]) for name, s in got.items()},
                         {"galilean": (6, 2), "asphere": (12, 3), "asphere-short": (3, 1)})
        # a solution's milestones, newest first; the delivered node carries both marks
        self.assertEqual([(m["label"], m["marks"], m["message"]) for m in got["asphere"]["milestones"]],
                         [("asphere\u00b712", ["milestone", "delivery"], "tolerance budget closed"),
                          ("asphere\u00b78", ["milestone"], "conic and spacing re-optimized"),
                          ("asphere\u00b71", ["milestone"], "asphere on the first lens")])
        self.assertEqual(got["asphere"]["last"]["label"], "asphere\u00b712")
        self.assertEqual([(i["id"], i["value"], i["status"]) for i in got["asphere"]["metrics"]["items"]],
                         [("length", 108.6, "PASS"), ("wavefront", 0.019, "PASS"), ("yield", 0.97, "PASS")])
        self.assertEqual([(i["id"], i["status"]) for i in got["galilean"]["metrics"]["items"]],
                         [("length", "FAIL"), ("wavefront", "PASS")])
        self.assertEqual((got["galilean"]["conversations"], got["asphere"]["conversations"]),
                         (["conversation-b"], ["conversation-a"]))
        self.assertEqual(group["counts"], {"nodes": 21, "solutions": 3, "milestones": 6})
        self.assertEqual((group["unassigned"], group["running"], group["node_count"]), ({"nodes": 0}, 0, 21))

        nodes = {n["node_id"]: n for n in group["nodes"]}
        self.assertEqual(len(nodes), 21)

        def label(node_id: str) -> dict:
            return {key: nodes[node_id][key] for key in LABEL_KEYS}

        self.assertEqual(label(ids["galilean"][0]), {"solution": "galilean", "ordinal": 1,
                                                     "label": "galilean\u00b71", "milestone": True,
                                                     "marks": ["milestone"], "auto": False})
        # a node the Kit committed for a finished run: no milestone, no mark
        self.assertEqual(label(ids["asphere"][3]), {"solution": "asphere", "ordinal": 4, "label": "asphere\u00b74",
                                                    "milestone": False, "marks": [], "auto": True})
        self.assertEqual(label(ids["asphere"][11])["marks"], ["milestone", "delivery"])
        self.assertEqual(nodes[ids["asphere-short"][2]]["conversations"], ["conversation-b"])
        self.assertEqual(nodes[ids["asphere-short"][0]]["parents"], [ids["asphere"][7]])
        self.assertEqual(sum(1 for n in nodes.values() if n["milestone"]), 6)
        self.assertEqual(_digest(self.ws), before)  # read-only

    def test_a_registration_written_before_names_and_a_requirement_without_a_tree(self) -> None:
        vf.register(self.ws, B, title="Fiber collimator", spec="collimate a 1550 nm fiber output")
        scoped = self.scoped()
        group = self.group(scoped, B)
        self.assertEqual(_without_time(group["requirement"]), {"id": B, "name": "Fiber collimator",
                                                "statement": "collimate a 1550 nm fiber output"})
        self.assertEqual((group["exists"], group["nodes"], group["solutions"], group["node_count"]),
                         (False, [], [], 0))
        self.assertEqual((group["chosen"], group["unassigned"], group["running"]), (None, {"nodes": 0}, 0))
        # a requirement nobody registered: named by its id alone
        unknown = self.group(scoped, "d-cccccccccccc")
        self.assertEqual(_without_time(unknown["requirement"]), {"id": "d-cccccccccccc", "name": None, "statement": None})
        self.assertIsNone(unknown["title"])
        # a registration holding more than a requirement may: the document carries the allowed length
        vf.register(self.ws, "d-dddddddddddd", name="n" * 500, statement="s" * 9000)
        long = self.group(scoped, "d-dddddddddddd")["requirement"]
        self.assertEqual((len(long["name"]), len(long["statement"])), (ts.REQUIREMENT_NAME_MAX, 4000))
        shutil.rmtree(self.ws / ".os-optics" / "designs" / "d-dddddddddddd")
        # the whole workspace: each requirement, then the workspace's own tree, which has no requirement
        doc = scoped.document(ts.Scope("workspace", None, ()))
        self.assertEqual([(g["store"], (g["requirement"] or {}).get("name")) for g in doc["groups"]],
                         [(B, "Fiber collimator"), (ts.HISTORY, None)])
        self.assertIsNone(doc["groups"][-1]["requirement"])

    def test_the_conversation_scope_lists_its_nodes_with_the_tree_s_solutions(self) -> None:
        made = vf.two_solutions(self.ws, A)
        scoped = self.scoped()
        doc = scoped.document(ts.Scope("conversation", None, ("conversation-b",)))
        self.assertEqual([g["store"] for g in doc["groups"]], [A])
        group = doc["groups"][0]
        self.assertTrue(group["listed"])
        theirs = [*made["ids"]["galilean"], *made["ids"]["asphere-short"]]
        self.assertEqual(sorted(n["node_id"] for n in group["nodes"]), sorted(theirs))
        self.assertEqual(group["node_count"], len(theirs))
        self.assertEqual({n["solution"] for n in group["nodes"]}, {"galilean", "asphere-short"})
        self.assertEqual([s["name"] for s in group["solutions"]], ["galilean", "asphere", "asphere-short"])
        self.assertEqual(group["requirement"]["name"], "780 nm 2x beam expander")

    def test_marks_records_and_the_registration_move_the_fingerprint(self) -> None:
        made = vf.two_solutions(self.ws, A)
        tree, ids = made["tree"], made["ids"]
        scoped = self.scoped()
        scope = ts.Scope("design", A, ())

        def read() -> tuple[str, dict]:
            doc = scoped.document(scope)
            probe = scoped.document(scope, nodes=False)
            self.assertEqual(probe["fingerprint"], doc["fingerprint"])
            self.assertNotIn("nodes", probe["groups"][0])
            self.assertEqual(probe["groups"][0]["solutions"], doc["groups"][0]["solutions"])
            return doc["fingerprint"], doc["groups"][0]

        seen = [read()[0]]
        self.assertEqual(read()[0], seen[0])  # nothing changed: the same fingerprint

        def changed() -> dict:
            fingerprint, group = read()
            self.assertNotIn(fingerprint, seen)
            seen.append(fingerprint)
            return group

        # a milestone withdrawn, another node marked: marks only (no ref moves, no commit)
        tree.mark(ids["asphere"][7], "milestone", on=False)
        tree.mark(ids["asphere"][3], "milestone", message="worth a look")
        tree.write_marks()
        group = changed()
        nodes = {n["node_id"]: n for n in group["nodes"]}
        self.assertEqual((nodes[ids["asphere"][7]]["milestone"], nodes[ids["asphere"][7]]["marks"]), (False, []))
        self.assertEqual((nodes[ids["asphere"][3]]["milestone"], nodes[ids["asphere"][3]]["marks"]),
                         (True, ["milestone"]))
        asphere = next(s for s in group["solutions"] if s["name"] == "asphere")
        self.assertEqual([(m["label"], m["message"]) for m in asphere["milestones"]],
                         [("asphere\u00b712", "tolerance budget closed"), ("asphere\u00b74", "worth a look"),
                          ("asphere\u00b71", "asphere on the first lens")])
        # a status and a title: the chosen solution is given up, the third one chosen and named
        tree.status("asphere", "abandoned", "too costly to make")
        tree.status("asphere-short", "chosen")
        tree.title("asphere-short", "Short asphere")
        tree.write_marks()
        group = changed()
        self.assertEqual([(s["name"], s["title"], s["status"], s["reason"]) for s in group["solutions"]][1:],
                         [("asphere", "Custom asphere", "abandoned", "too costly to make"),
                          ("asphere-short", "Short asphere", "chosen", None)])
        self.assertEqual(group["chosen"], "asphere-short")
        # a solution record alone (a solution started, no node yet)
        tree.solution("mirror", title="Off-axis mirrors", start=ids["galilean"][0])
        group = changed()
        mirror = group["solutions"][-1]
        self.assertEqual((mirror["name"], mirror["title"], mirror["nodes"], mirror["registered"]),
                         ("mirror", "Off-axis mirrors", 0, True))
        self.assertEqual(mirror["from"], {"node": ids["galilean"][0], "solution": "galilean"})
        # the requirement renamed and restated
        vf.register(self.ws, A, name="780 nm 2x expander, under 110 mm", statement="2x at 780 nm in 110 mm")
        group = changed()
        self.assertEqual(_without_time(group["requirement"]), {"id": A, "name": "780 nm 2x expander, under 110 mm",
                                                "statement": "2x at 780 nm in 110 mm"})

    def test_damaged_records_never_take_the_tree_away(self) -> None:
        made = vf.two_solutions(self.ws, A)
        root = made["root"]
        with open(root / "marks.jsonl", "ab") as handle:
            handle.write(b'{"v": 1, "kind": "node.mark", "node": "nope"}\nnot json at all\n{"v":1,"kind":"solution.st')
        (root / "solutions" / "asphere.json").write_bytes(b"{ broken")
        (root / "solutions" / "notes.txt").write_bytes(b"not a record")
        with open(root / "provenance.jsonl", "ab") as handle:
            handle.write(b'{"v": 1, "node": 7}\n{"v":1,"node":"')
        (root / "design.json").write_bytes(b"\xff\xfe not a registration")
        group = self.group(self.scoped())
        self.assertEqual(len(group["nodes"]), 21)
        got = {s["name"]: s for s in group["solutions"]}
        # the marks before the damage still hold; the solution whose record is unreadable is derived from its commits
        self.assertEqual((got["galilean"]["status"], got["asphere"]["status"]), ("abandoned", "chosen"))
        self.assertEqual((got["asphere"]["registered"], got["asphere"]["title"], got["asphere"]["nodes"]),
                         (False, None, 12))
        self.assertEqual(got["asphere"]["from"], {"node": made["ids"]["galilean"][0], "solution": "galilean"})
        self.assertEqual(_without_time(group["requirement"]), {"id": A, "name": None, "statement": None})
        self.assertEqual({n["label"] for n in group["nodes"] if n["solution"] == "asphere-short"},
                         {f"asphere-short\u00b7{i}" for i in (1, 2, 3)})

    def test_records_that_cannot_be_read_at_all_leave_the_nodes(self) -> None:
        vf.two_solutions(self.ws, A)
        scoped = self.scoped()
        with mock.patch.object(ts.sol, "node_labels", side_effect=RuntimeError("boom")):
            group = self.group(scoped)
        self.assertEqual(len(group["nodes"]), 21)
        self.assertEqual({key: group["nodes"][0][key] for key in (*LABEL_KEYS, "note")}, ts.NO_LABEL)
        self.assertEqual((group["solutions"], group["chosen"]), ([], None))


class RunsInProgressTests(_Workspace):
    """Attempts that are started and not finished show on the solution they name."""

    def test_attempts_are_placed_by_solution_variant_and_default(self) -> None:
        vf.two_solutions(self.ws, A)
        vf.register(self.ws, B, name="Fiber collimator", statement="collimate")
        attempts = [
            _attempt("c1/1", A, solution="asphere-short", session="conversation-b", label="shorter",
                     started_at="2026-12-18T04:00:00Z", activity=None, liveness="alive"),
            _attempt("c1/2", A, variant="asphere-short"),          # an earlier record: the variant names it
            _attempt("c1/3", A, solution="asphere", variant="x"),  # the solution wins over the variant
            _attempt("c2/1", A),                                   # neither: the branch HEAD names (galilean)
            _attempt("c3/1", A, solution="mirror"),                # a solution the tree does not hold yet
            _attempt("c4/1", B, solution="s1"),                    # another requirement's, without a tree yet
            _attempt("c5/1", None),                                # no requirement: the workspace's own
            {**_attempt("c6/1", A, solution="asphere"), "end": {"exit_code": 0}, "status": "finished"},
            {**_attempt("c6/2", A, solution="asphere"), "status": "lost"},
            {**_attempt("c6/3", A, solution="asphere"), "superseded": True},
            "not an attempt",
        ]
        scoped = self.scoped(running=lambda: attempts)
        group = self.group(scoped)
        got = {s["name"]: [r["attempt_key"] for r in s["running"]] for s in group["solutions"]}
        self.assertEqual(got, {"galilean": ["c2/1"], "asphere": ["c1/3"], "asphere-short": ["c1/1", "c1/2"],
                               "mirror": ["c3/1"]})
        short = next(s for s in group["solutions"] if s["name"] == "asphere-short")
        self.assertEqual(short["running"][0], {"attempt_key": "c1/1", "label": "shorter", "session": "conversation-b",
                                               "started_at": "2026-12-18T04:00:00Z", "activity": None,
                                               "liveness": "alive"})
        mirror = group["solutions"][-1]
        self.assertEqual((mirror["provisional"], mirror["nodes"], mirror["status"], mirror["registered"]),
                         (True, 0, "active", False))
        self.assertEqual(group["running"], 0)
        # a requirement that has no tree yet shows its first run on the solution it names
        other = self.group(scoped, B)
        self.assertEqual((other["exists"], [(s["name"], len(s["running"])) for s in other["solutions"]]),
                         (False, [("s1", 1)]))
        # the workspace's own tree: a run that names no requirement is nobody's solution
        history = scoped.document(ts.Scope("workspace", None, ()))["groups"][-1]
        self.assertEqual((history["store"], history["running"], history["solutions"]), (ts.HISTORY, 1, []))
        self.assertEqual(scoped.base.state()["running"], 1)

    def test_a_run_that_starts_or_ends_moves_the_fingerprint(self) -> None:
        vf.two_solutions(self.ws, A)
        attempts: list[dict] = []
        scoped = self.scoped(running=lambda: list(attempts))
        scope = ts.Scope("design", A, ())

        def probe() -> str:
            return scoped.document(scope, nodes=False)["fingerprint"]

        idle = probe()
        attempts.append(_attempt("c1/1", A, solution="asphere"))
        one = probe()
        attempts.append(_attempt("c1/2", A, solution="asphere"))
        two = probe()
        self.assertEqual(len({idle, one, two}), 3)
        attempts[0] = {**attempts[0], "status": "finished", "end": {"exit_code": 0}}
        self.assertNotIn(probe(), (idle, one, two))
        attempts.clear()
        self.assertEqual(probe(), idle)

    def test_the_hub_behind_links_is_asked_and_a_failing_one_is_nothing_in_progress(self) -> None:
        vf.two_solutions(self.ws, A)

        class Hub:
            """What the server gives ``ScopedTrees.links``: a bound method of the live hub."""

            fail = False

            def links(self) -> list[dict]:
                return []

            def state(self) -> dict:
                if self.fail:
                    raise RuntimeError("closing")
                return {"cases": [{"case_key": "c1", "attempts": [_attempt("c1/1", A, variant="asphere"),
                                                                 _attempt("c1/2", "d-other", variant="asphere")]},
                                  {"case_key": "c2"}, "junk"]}

        hub = Hub()
        scoped = self.scoped(links=hub.links)
        running = {s["name"]: [r["attempt_key"] for r in s["running"]] for s in self.group(scoped)["solutions"]}
        self.assertEqual(running, {"galilean": [], "asphere": ["c1/1"], "asphere-short": []})
        hub.fail = True
        self.assertTrue(all(s["running"] == [] for s in self.group(scoped)["solutions"]))
        # without a hub (``view --tree`` alone) nothing is in progress
        self.assertTrue(all(s["running"] == [] for s in self.group(self.scoped())["solutions"]))

    def test_the_attempts_are_read_at_most_once_in_a_while(self) -> None:
        vf.two_solutions(self.ws, A)
        calls = []
        scoped = self.scoped(running=lambda: calls.append(1) or [])
        with mock.patch.object(ts, "RUNNING_TTL_S", 60.0):
            for _ in range(5):
                scoped.document(ts.Scope("workspace", None, ()), nodes=False)
        self.assertEqual(len(calls), 1)


class LargeTreeTests(_Workspace):
    """A tree larger than a scope document holds: the newest nodes, every solution with its exact counts."""

    def test_a_large_tree_sends_its_newest_nodes_and_every_solution(self) -> None:
        root = vf.register(self.ws, A, name="Large", statement="many nodes")
        vf.large(root, solutions=6, nodes=600, every=40)
        scoped = self.scoped()
        with mock.patch.object(ts, "MAX_SCOPE_NODES", 200):
            started = time.perf_counter()
            group = self.group(scoped)
            probe = scoped.document(ts.Scope("design", A, ()), nodes=False)
            elapsed = time.perf_counter() - started
        self.assertEqual((group["truncated"], group["node_count"], len(group["nodes"])), (True, 600, 200))
        self.assertEqual(sorted(n["seq"] for n in group["nodes"]), list(range(401, 601)))  # the newest 200
        self.assertEqual([(s["name"], s["nodes"], s["milestone_count"]) for s in group["solutions"]],
                         [(f"s{i}", 100, 3) for i in range(1, 7)])
        first = next(n for n in sorted(group["nodes"], key=lambda n: n["seq"]) if n["solution"] == "s2")
        self.assertEqual((first["ordinal"], first["label"], first["milestone"], first["auto"]),
                         (68, "s2\u00b768", False, True))
        # a milestone outside the nodes sent is still in its solution's own list
        sent = {n["node_id"] for n in group["nodes"]}
        s1 = group["solutions"][0]
        self.assertEqual([m["label"] for m in s1["milestones"]], ["s1\u00b781", "s1\u00b741", "s1\u00b71"])
        self.assertEqual([m["node_id"] in sent for m in s1["milestones"]], [True, False, False])
        self.assertEqual(group["counts"], {"nodes": 600, "solutions": 6, "milestones": 18})
        self.assertNotIn("nodes", probe["groups"][0])
        self.assertEqual((probe["groups"][0]["truncated"], probe["groups"][0]["node_count"]), (True, 600))
        # the probe is what the page's tabs and cards read: the requirement and every solution are in it too
        self.assertEqual(_without_time(probe["groups"][0]["requirement"]), {"id": A, "name": "Large", "statement": "many nodes"})
        self.assertEqual([(s["name"], s["status"], s["nodes"], s["milestone_count"], s["running"])
                          for s in probe["groups"][0]["solutions"]],
                         [(f"s{i}", "active", 100, 3, []) for i in range(1, 7)])
        self.assertEqual(probe["groups"][0]["counts"], group["counts"])
        self.assertLess(len(json.dumps(probe)), 40_000)  # the summary: bounded whatever the tree holds
        self.assertLess(elapsed, 30.0)
        # a tree a document holds whole is sent whole, as before
        whole = self.group(scoped)
        self.assertEqual((whole["truncated"], len(whole["nodes"]), whole["node_count"]), (False, 600, 600))


class WorkspaceTreeTests(unittest.TestCase):
    """The tree a viewer of a workspace opens first (``tree_source.workspace_tree``): the current requirement's, else
    the workspace-wide one, else the newest requirement's; a workspace this round's Kit made (requirement trees only, no
    ``.os-optics/VERSION``) opens, and an older one with both shows its current requirement unscoped and its history
    beside it."""

    def setUp(self) -> None:
        tmp = TempDir()
        self.tmp = tmp.__enter__()
        self.addCleanup(tmp.__exit__, None, None, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()

    def requirement(self, design: str, *, current: bool = False, nodes: int = 2) -> list[str]:
        from os_optics_kit import design_scope

        root = vf.register(self.ws, design, name=f"Requirement {design[-4:]}",
                           created_at=f"2026-12-18T00:0{len(design_scope.list_designs(self.ws))}:00Z")
        ids = []
        if nodes:
            tree = vf.HandTree(root, head="s1")
            ids = [tree.commit("s1", "first")] + [tree.commit("s1", None, auto=True) for _ in range(nodes - 1)]
            tree.write()
        if current:
            design_scope.write_current(self.ws, design, None)
        return ids

    def opened(self) -> ts.TreeSource:
        source = ts.open_workspace_tree(self.ws, poll_interval=60)
        self.addCleanup(source.close)
        return source

    def test_a_workspace_with_requirement_trees_only_opens_on_its_current_requirement(self) -> None:
        self.requirement(A, current=True, nodes=3)
        self.requirement(B, nodes=1)
        self.assertFalse((self.ws / ".os-optics" / "VERSION").exists())
        self.assertEqual(ts.workspace_tree(self.ws), (self.ws / ".os-optics" / "designs" / A, A))
        base = self.opened()
        scoped = ts.ScopedTrees(base)
        self.addCleanup(scoped.close)
        state = base.state()
        self.assertEqual((state["requirement"]["id"], state["counts"]["nodes"]), (A, 3))
        self.assertTrue(all(n["node_id"] for n in base.nodes()["nodes"]))
        # the whole workspace: each requirement once (the base is not opened a second time), no empty history group
        doc = scoped.document(ts.Scope("workspace", None, ()))
        self.assertEqual([(g["store"], g["exists"], g["node_count"]) for g in doc["groups"]],
                         [(A, True, 3), (B, True, 1)])
        self.assertIs(scoped.source(A), base)
        self.assertIsNone(scoped.source(ts.HISTORY))
        self.assertEqual(scoped.document(ts.Scope("design", A, ()))["groups"][0]["node_count"], 3)
        # no current requirement: the newest one's tree
        (self.ws / ".os-optics" / "current.json").unlink()
        self.assertEqual(ts.workspace_tree(self.ws), (self.ws / ".os-optics" / "designs" / B, B))

    def test_an_older_workspace_shows_its_current_requirement_and_its_history_beside_it(self) -> None:
        history = vf.HandTree(self.ws / ".os-optics", head="main")
        old = history.commit("main", "before requirements")
        history.write()
        self.requirement(A, nodes=2)
        # no current requirement: the workspace-wide tree, as before
        self.assertEqual(ts.workspace_tree(self.ws), (None, None))
        self.requirement(B, current=True, nodes=2)
        base = self.opened()
        self.assertEqual(base.design, B)
        scoped = ts.ScopedTrees(base)
        self.addCleanup(scoped.close)
        doc = scoped.document(ts.Scope("workspace", None, ()))
        self.assertEqual([(g["store"], g["historical"], g["node_count"]) for g in doc["groups"]],
                         [(A, False, 2), (B, False, 2), (ts.HISTORY, True, 1)])
        wide = scoped.source(ts.HISTORY)
        self.assertIsNot(wide, base)
        self.assertEqual(wide.node(old)["node_id"], old)

    def older(self) -> str:
        """A workspace-wide tree of an earlier kit, one node."""
        history = vf.HandTree(self.ws / ".os-optics", head="main")
        old = history.commit("main", "before requirements")
        history.write()
        return old

    def test_an_open_viewer_follows_the_current_requirement_once_it_has_a_node(self) -> None:
        from os_optics_kit import design_scope

        old = self.older()
        self.requirement(A, current=True, nodes=0)
        base = self.opened()
        attempts = [{"attempt_key": "a/1", "design": None}, {"attempt_key": "b/1", "design": B}]
        base.attempts = lambda _node_id: list(attempts)
        scoped = ts.ScopedTrees(base)
        self.addCleanup(lambda: scoped.base.close())
        self.addCleanup(scoped.close)
        sub: queue.Queue = queue.Queue()
        scoped.subscribe(sub)
        self.assertEqual(scoped.hello()["store"], ts.HISTORY)
        # registered, and its tree made but empty: History stays
        self.assertFalse(scoped.follow())
        vf.HandTree(self.ws / ".os-optics" / "designs" / A).write()
        self.assertFalse(scoped.follow())
        self.assertIs(scoped.base, base)
        self.assertTrue(sub.empty())
        # its first node
        tree = vf.HandTree(self.ws / ".os-optics" / "designs" / A, head="s1")
        first = tree.commit("s1", "first")
        tree.write()
        self.assertTrue(scoped.follow())
        self.assertEqual((scoped.base.design, scoped.hello()["store"]), (A, A))
        self.assertEqual([n["node_id"] for n in scoped.base.nodes()["nodes"]], [first])
        name, message = sub.get_nowait()
        self.assertEqual((name, message["kind"], message["reason"], message["tree_seq"]), ("tree", "resync", "tree", 1))
        self.assertEqual(len(scoped.base.linked_attempts(first)), 2)
        self.assertFalse(scoped.follow())  # settled
        # the stream goes on with the new tree
        second = tree.commit("s1", "second")
        tree.write()
        scoped.base.poll_once()
        name, message = sub.get_nowait()
        self.assertEqual((message["kind"], message["events"][0]["node_id"]), ("events", second))
        # History is another tree of the workspace now: the same open source, with its own attempts only
        self.assertIs(scoped.source(ts.HISTORY), base)
        self.assertEqual(base.node(old)["node_id"], old)
        self.assertEqual([a["attempt_key"] for a in base.linked_attempts(old)], ["a/1"])
        doc = scoped.document(ts.Scope("workspace", None, ()))
        self.assertEqual([(g["store"], g["node_count"]) for g in doc["groups"]], [(A, 2), (ts.HISTORY, 1)])
        # another requirement is chosen: its tree once it has a node, and back; no current one: what is open stays
        self.requirement(B, current=True, nodes=0)
        self.assertFalse(scoped.follow())
        self.requirement(B, nodes=1)
        self.assertTrue(scoped.follow())
        self.assertEqual(scoped.base.design, B)
        design_scope.write_current(self.ws, A, None)
        self.assertTrue(scoped.follow())
        self.assertEqual(scoped.base.design, A)
        (self.ws / ".os-optics" / "current.json").unlink()
        self.assertFalse(scoped.follow())
        scoped.unsubscribe(sub)
        while not sub.empty():
            sub.get_nowait()
        tree.commit("s1", "third")
        tree.write()
        scoped.base.poll_once()
        self.assertTrue(sub.empty())  # unsubscribed from the tree its subscription moved to

    @requires_engine
    def test_the_server_shows_a_requirement_whose_first_node_comes_after_the_start(self) -> None:
        quiet_environment()
        old = self.older()
        self.requirement(A, current=True, nodes=0)
        with ViewerSession(resolve_target(HOME_PROJECT), poll_interval=0.2) as session:
            session.load_initial()
            with LocalViewerServer(session, host="127.0.0.1", port=0, tree=self.ws) as server:
                _status, state, _h = _http_get_status_json(f"{server.url}api/tree/state")
                self.assertEqual((state["requirement"], state["node_count"]), (None, 1))
                sse = _SSEClient(server.host, server.port, "/api/events")
                self.addCleanup(sse.close)
                self.assertEqual(sse.events.get(timeout=10)[0], "state")
                self.assertEqual(sse.events.get(timeout=10)[1]["store"], ts.HISTORY)
                ids = self.requirement(A, nodes=2)
                name, message = sse.events.get(timeout=10)
                self.assertEqual((name, message["kind"], message["reason"]), ("tree", "resync", "tree"))
                _status, state, _h = _http_get_status_json(f"{server.url}api/tree/state")
                self.assertEqual((state["requirement"]["id"], state["node_count"]), (A, 2))
                status, _node, _h = _http_get_status_json(f"{server.url}api/tree/node/{ids[0]}")
                self.assertEqual(status, 200)
                status, _node, _h = _http_get_status_json(f"{server.url}api/tree/node/{old}?store=~")
                self.assertEqual(status, 200)

    def test_a_workspace_without_a_tree_is_refused_with_what_makes_its_first_node(self) -> None:
        with self.assertRaises(wc.WorkflowError) as caught:
            ts.workspace_tree(self.ws)
        self.assertEqual(caught.exception.code, "TREE_NOT_FOUND")
        self.assertIn("os-optics-kit live run <project.json>", str(caught.exception))
        self.assertIn("os-optics-kit node commit <project.json>", str(caught.exception))
        self.requirement(A, current=True, nodes=0)
        with self.assertRaises(wc.WorkflowError) as caught:
            ts.workspace_tree(self.ws)
        self.assertIn(f"requirement {A} of", str(caught.exception))
        self.assertIn("then start the viewer again", str(caught.exception))

    @requires_engine
    def test_the_viewer_serves_a_workspace_with_requirement_trees_only(self) -> None:
        quiet_environment()
        ids = self.requirement(A, current=True, nodes=2)
        with ViewerSession(resolve_target(HOME_PROJECT), poll_interval=0.2) as session:
            session.load_initial()
            with LocalViewerServer(session, host="127.0.0.1", port=0, tree=self.ws) as server:
                status, state, _h = _http_get_status_json(f"{server.url}api/tree/state")
                self.assertEqual((status, state["requirement"]["id"]), (200, A))
                status, node, _h = _http_get_status_json(f"{server.url}api/tree/node/{ids[0]}")
                self.assertEqual((status, node["node_id"]), (200, ids[0]))
                # the node is found in its requirement's tree (a hand-written Project may not render: 422, not 404)
                status, snap, _h = _http_get_status_json(f"{server.url}api/snapshot?node={ids[0]}@{A}")
                self.assertNotEqual(status, 404, snap)
                status, err, _h = _http_get_status_json(f"{server.url}api/tree/state?store=~")
                self.assertEqual((status, err["error"]["code"]), (404, "TREE_NOT_FOUND"))
                self.assertIn("store=<requirement id>", err["error"]["message"])


class ManyRequirementsTests(_Workspace):
    """A workspace of more requirements than ``DESIGN_SOURCES`` trees kept open: a whole-workspace read opens each
    tree once, and the next reads open none again (none is closed while the same document still needs it)."""

    def test_repeated_whole_workspace_reads_reopen_no_tree(self) -> None:
        count = ts.DESIGN_SOURCES + 1
        for index in range(count):
            design = f"d-{index:012x}"
            tree = vf.HandTree(vf.register(self.ws, design, name=f"Requirement {index}"), head="s1")
            tree.commit("s1", "first")
            tree.commit("s1", None, auto=True)
            tree.write()
        opened: list[str] = []
        real = ts.TreeSource

        def counting(*args, **kwargs):
            opened.append(kwargs.get("design") or "~")
            return real(*args, **kwargs)

        scoped = self.scoped()
        with mock.patch.object(ts, "TreeSource", side_effect=counting):
            per_read = []
            for probe in (True, True, False):
                before = len(opened)
                doc = scoped.document(ts.Scope("workspace", None, ()), nodes=not probe)
                per_read.append(len(opened) - before)
                self.assertEqual(len(doc["groups"]), count + 1)
                self.assertTrue(all(g["exists"] for g in doc["groups"]))
        self.assertEqual(per_read, [count, 0, 0])


class BigTreeTests(_Workspace):
    """A tree too big to read whole when it is opened (more nodes than ``LAZY_NODES``): its first documents come from
    its commit events, a background reader reads and checks every node file, and what the tree shows then is exactly
    what a tree read whole shows: a damaged node file, a missing one and a commit event that names other parents than
    its node file included. A node asked for by itself is read and checked at once."""

    def _tree(self) -> dict:
        root = vf.register(self.ws, A, name="Big", statement="many nodes")
        tree = vf.large(root, solutions=3, nodes=240, every=40)
        line: dict[str, list[str]] = {}
        for event in tree.events:
            line.setdefault(event["branch"], []).append(event["node_id"])
        corrupt, gone, lied = line["s2"][9], line["s3"][19], line["s1"][29]
        (root / "nodes" / f"{corrupt}.json").write_bytes(b"{not a node")
        (root / "nodes" / f"{gone}.json").unlink()
        # the commit event of s1's 30th node names s1's 5th as its parent; its file (the node) names the 29th
        event = next(e for e in tree.events if e["node_id"] == lied)
        event["parents"] = [line["s1"][4]]
        tree.write()
        return {"root": root, "tree": tree, "line": line, "corrupt": corrupt, "gone": gone, "lied": lied}

    def test_the_first_documents_read_few_node_files_and_the_checked_tree_is_the_tree_read_whole(self) -> None:
        made = self._tree()
        line = made["line"]
        gate = threading.Event()
        real = ts.TreeSource._read_pending

        def held(source: ts.TreeSource) -> None:  # the background reader waits until the test lets it go
            gate.wait(60)
            real(source)

        node_reads: list[str] = []
        read = st.TreeStore._read

        def counted(path: Path) -> bytes | None:
            if Path(path).parent.name == "nodes":
                node_reads.append(Path(path).stem)
            return read(path)

        scope = ts.Scope("design", A, ())
        with mock.patch.object(ts, "LAZY_NODES", 100), mock.patch.object(ts.TreeSource, "_read_pending", held), \
                mock.patch.object(st.TreeStore, "_read", staticmethod(counted)):
            scoped = self.scoped()
            probe = scoped.document(scope, nodes=False)
            first = scoped.document(scope)
            # opening the tree and its first two documents read each solution's newest few nodes, nothing more
            self.assertLessEqual(len(set(node_reads)), 3 * (ts.LAZY_TIP_DEPTH + 1), len(node_reads))
            source = scoped.source(A)
            assert source is not None
            events: queue.Queue = queue.Queue()
            source.subscribe(events)
            group = first["groups"][0]
            self.assertEqual(probe["groups"][0]["counts"], group["counts"])
            self.assertGreater(source.state()["pending_nodes"], 100)
            by_id = {n["node_id"]: n for n in group["nodes"]}
            # a node not read yet: from its commit event, labelled, without metrics, and saying so
            waiting = by_id[line["s2"][3]]
            self.assertEqual((waiting["pending"], waiting["metrics"], waiting["label"], waiting["parents"]),
                             (True, None, "s2\u00b74", [line["s2"][2]]))
            self.assertIn(made["corrupt"], by_id)  # what its commit event says, until its file is read
            # a node asked for by itself is read and checked now: the damaged one is refused before the reader came
            with self.assertRaises(ts.TreeSourceError) as refused:
                source.read_node(made["corrupt"])
            self.assertEqual((refused.exception.code, refused.exception.status), ("TREE_OBJECT_CORRUPT", 422))
            source.read_node(line["s1"][0])
            self.assertEqual(source.summary(line["s1"][0])["pending"], False)
            gate.set()
            self.assertTrue(source.wait_read(60))
            checked = scoped.document(scope)
            told = []
            while not events.empty():
                item = events.get_nowait()
                if item is not None:
                    told.append(item[1])
            self.assertIn(("resync", "checked"), [(m.get("kind"), m.get("reason")) for m in told])
            self.assertNotEqual(checked["fingerprint"], first["fingerprint"])
            state = source.state()
            self.assertEqual(state["pending_nodes"], 0)
            self.assertEqual([n["node_id"] for n in checked["groups"][0]["nodes"] if n["pending"]], [])
            # the same tree read whole when it is opened (as every tree was before): the very same group and state
            with mock.patch.object(ts, "LAZY_NODES", 10 ** 9):
                eager = self.scoped()
                whole = eager.document(scope)
                whole_source = eager.source(A)
                assert whole_source is not None
                whole_state = whole_source.state()
            self.assertEqual(checked["groups"][0], whole["groups"][0])
            self.assertEqual((state["node_count"], state["problems"], state["branches"]),
                             (whole_state["node_count"], whole_state["problems"], whole_state["branches"]))
            self.assertEqual(state["problems"], sorted([f"TREE_OBJECT_CORRUPT: {made['corrupt']}",
                                                        f"TREE_OBJECT_MISSING: {made['gone']}"]))
            ids = {n["node_id"] for n in checked["groups"][0]["nodes"]}
            # s1 follows its node files (its 6th to 29th nodes are there); s2 and s3 stop at the node that cannot be
            # read
            self.assertTrue(set(line["s1"]) <= ids)
            self.assertEqual((set(line["s2"][:10]) & ids, set(line["s3"][:20]) & ids), (set(), set()))
            self.assertTrue(set(line["s2"][10:]) <= ids and set(line["s3"][20:]) <= ids)
            # nodes a commit adds to the checked tree are read at once: never shown half-read
            tree = made["tree"]
            added = [tree.commit("s2", None, auto=True, metrics=[vf.metric("length", 99.0, high=140.0)])
                     for _ in range(3)]
            tree.write()
            source.poll_once()
            after = {n["node_id"]: n for n in scoped.document(scope)["groups"][0]["nodes"]}
            self.assertEqual([(after[n]["pending"], after[n]["metrics"] is not None) for n in added],
                             [(False, True)] * 3)
            self.assertEqual(source.state()["pending_nodes"], 0)


@requires_engine
class LiveHubTests(unittest.TestCase):
    """A real Viewer over a live channel: an attempt in progress that names a requirement and a solution shows on
    that solution in ``/api/tree/scope``, and leaves it when it ends."""

    def test_an_attempt_in_progress_shows_on_its_solution_until_it_ends(self) -> None:
        quiet_environment()
        with TempDir() as tmp, mock.patch.object(ts, "RUNNING_TTL_S", 0.0):
            ws = tmp / "ws"
            ws.mkdir()
            st.open_store(ws, create=True, design=None)
            vf.two_solutions(ws, A)
            channel = ws / ".os-optics" / "live"
            project = tmp / "p" / "project.json"
            project.parent.mkdir()
            shutil.copyfile(HOME_PROJECT, project)
            case = _Case(channel, "case-one", title="Short asphere")
            case.version("v1", 1, project.read_bytes())
            case.attempt(1, "v1", project=project, run_dir=tmp / "run1")
            start = channel / "designs" / "case-one" / "attempts" / "1.json"
            record = json.loads(start.read_text(encoding="utf-8"))
            record.update({"design": A, "variant": "asphere-short", "session": "conversation-b"})
            start.write_text(json.dumps(record), encoding="utf-8")
            case.beat(1)
            with ViewerSession(resolve_target(HOME_PROJECT), poll_interval=0.2) as session:
                session.load_initial()
                with LocalViewerServer(session, host="127.0.0.1", port=0, live_channel=channel, tree=ws,
                                       live_poll_interval=0.05) as server:
                    url = f"{server.url}api/tree/scope?scope=design&design={A}"
                    # the server hands the tree the hub's own attempt documents (not the hub behind ``links``)
                    self.assertIsNotNone(server.scoped_trees.running)
                    self.assertEqual([a["attempt_key"] for a in server.scoped_trees.running()], ["case-one/1"])
                    # and the page's list of requirements carries each one's name and whole statement
                    status, live, _headers = _http_get_status_json(f"{server.url}api/live/state")
                    self.assertEqual((status, live["designs"]), (200, [{
                        "id": A, "title": "780 nm 2x beam expander", "spec": vf.STATEMENT[:300],
                        "name": "780 nm 2x beam expander", "statement": vf.STATEMENT}]))

                    def running() -> tuple[dict, str]:
                        status, doc, _headers = _http_get_status_json(url)
                        self.assertEqual(status, 200)
                        return ({s["name"]: [r["attempt_key"] for r in s["running"]]
                                 for s in doc["groups"][0]["solutions"]}, doc["fingerprint"])

                    deadline = time.monotonic() + 20
                    found, during = running()
                    while not found["asphere-short"] and time.monotonic() < deadline:
                        time.sleep(0.1)
                        found, during = running()
                    self.assertEqual(found, {"galilean": [], "asphere": [], "asphere-short": ["case-one/1"]})
                    status, state, _headers = _http_get_status_json(f"{server.url}api/tree/state")
                    self.assertEqual((status, state["requirement"], state["solutions"]), (200, None, []))
                    case.end(1, "v1", tmp / "run1", exit_code=1)
                    found, after = running()
                    while found["asphere-short"] and time.monotonic() < deadline:
                        time.sleep(0.1)
                        found, after = running()
                    self.assertEqual(found["asphere-short"], [])
                    self.assertNotEqual(after, during)


class PanelWordsTests(unittest.TestCase):
    """The tree panel's words (live-tree.js) are the page's: each has its Chinese entry (live-i18n.js), and the
    panel's own style sheet is a file the page can load."""

    def test_every_text_of_the_tree_panel_has_a_chinese_entry(self) -> None:
        assets = Path(ts.__file__).resolve().parent / "assets"
        js = (assets / "live-tree.js").read_text(encoding="utf-8")
        i18n = (assets / "live-i18n.js").read_text(encoding="utf-8")
        quoted = r"'((?:[^'\\]|\\.)*)'"
        words = set(re.findall(r"\bLT\(" + quoted, js))
        for pair in re.findall(r"\bplural\([^,()]+,\s*" + quoted + r",\s*" + quoted + r"\)", js):
            words.update(pair)
        for name in ("EMPTY_WHY", "SCOPE_LABEL", "STATUS_TEXT", "MARK_TEXT"):
            block = re.search(r"\b" + name + r" = \{(.*?)\};", js, re.S)
            self.assertIsNotNone(block, name)
            words.update(re.findall(r":\s*" + quoted, block.group(1)))
        words.update(re.findall(r"\bNARROW_WHY = " + quoted, js))
        self.assertGreater(len(words), 50)
        for expected in ("History", "Current requirement", "In progress", "Abandoned", "Chosen", "{n} solutions",
                         "{n} milestones", "This conversation only", "from {label}", "In progress · {n} runs"):
            self.assertIn(expected, words)
        missing = sorted(word for word in words if f"'{word}':" not in i18n)
        self.assertEqual(missing, [])
        # the container is a requirement everywhere a person reads it
        self.assertEqual(sorted(word for word in words if "design" in word.lower() and "design tree" not in word.lower()
                                and "design-tree" not in word.lower() and "designs saved" not in word.lower()), [])

    def test_every_word_of_the_page_has_one_chinese_entry_and_none_of_the_earlier_container_words(self) -> None:
        """The page (live.js, live-panels.js) and the tree panel share one table: a text has one entry, so the two
        never say one thing in two ways; the words of the container before it was a requirement are gone."""
        assets = Path(ts.__file__).resolve().parent / "assets"
        i18n = (assets / "live-i18n.js").read_text(encoding="utf-8")
        table = i18n[i18n.index("var ZH = {"):i18n.index("\n  };", i18n.index("var ZH = {"))]
        table = re.sub(r"//[^\n]*", "", table)
        text = r"""'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*\""""
        keys = [re.sub(r"\\(.)", r"\1", token[1:-1]) for token, colon in re.findall(rf"({text})\s*(:?)", table)
                if colon]
        self.assertGreater(len(keys), 200)
        self.assertEqual(sorted(key for key in set(keys) if keys.count(key) > 1), [])
        for gone in ("Current design", "Untitled design", "This conversation", "{n} branch", "{n} branches",
                     "read-only"):
            self.assertNotIn(gone, keys)
        for kept in ("Current requirement", "Whole workspace", "This conversation only", "Untitled requirement",
                     "Show the whole workspace", "History"):
            self.assertIn(kept, keys)
        self.assertNotIn("工作目录", i18n)   # the workspace is 工作区 everywhere the page speaks

    def test_the_page_links_the_panels_style_sheet_and_the_server_serves_it(self) -> None:
        from os_optics_kit.viewer.server import KIT_ASSETS

        assets = Path(ts.__file__).resolve().parent / "assets"
        self.assertTrue((assets / "live-tree.css").is_file())
        self.assertIn("live-tree.css", KIT_ASSETS)
        self.assertIn('<link rel="stylesheet" href="/assets/live-tree.css">',
                      (assets / "live.html").read_text(encoding="utf-8"))
        # the page links it: the panel no longer adds a <link> of its own
        self.assertNotIn("live-tree.css'", (assets / "live-tree.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
