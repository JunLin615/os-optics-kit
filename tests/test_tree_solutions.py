"""Solutions, marks and the two assistant views of a tree (plan P3.1-P3.4, P3.7, P4.3, P5.5, P5.6, P6.1): solution
records and their automatic registration, ``node solution start|list|status|title``, ``node mark`` / ``unmark``,
``marks.jsonl``, the HEAD rule, the suffix a taken name gets, the solutions derived for a tree without records,
``node status`` and ``node verify``, and what ``gc`` keeps."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import time
import unittest
from unittest import mock

from tests import tree_fixtures as tf
from tests.test_tree_requirement import files_of
from tests.workflow_fixtures import TempDir, invoke, requires_engine

from os_optics_kit import design_scope as ds, node_tool, tree
from os_optics_kit import workflow_common as wc
from os_optics_kit.tree import api, solutions as sol, store as st

DOT = "\u00b7"


class Hand:
    """A hand-made workspace-wide tree with a journal and provenance, as an earlier kit left it: engine-free nodes
    (``tf.Synthetic``), each recorded by a ``commit`` event and a provenance line, no solution records."""

    def __init__(self, workspace: Path):
        self.workspace = Path(workspace)
        self.synthetic = tf.Synthetic(self.workspace)
        self.root = tf.store_dir(self.workspace)
        self.seq = 0
        self.heads: dict[str, str] = {}

    def time(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(1767225600 + 60 * self.seq))

    def node(self, label: str, parents=(), metrics=None) -> str:
        if metrics is None:
            return self.synthetic.node(label, list(parents))
        project = self.synthetic.object(label)
        identity = {"parents": list(parents), "project": project,
                    "edit": {"message": label, "base": parents[0] if parents else None, "changes": []},
                    "metrics": {"items": metrics, "provenance": {"source": "file", "project_hash": project["hash"],
                                                                  "evidence": []}},
                    "engine": {"version": "0.0.0", "build_id": "0.0.0+synthetic"},
                    "catalog": {"pinned_version": None, "active_version": None, "active_sha256": None},
                    "artifacts": [], "resources": []}
        node_id = tf.canonical_digest(identity)
        document = {"schema": tf.NODE_SCHEMA, "schema_version": 1, "node_id": node_id, "identity": identity,
                    "recorded": {"t": self.time(), "host": None, "pid": None, "kit_version": "0"}}
        tf.node_path(self.workspace, node_id).write_bytes(
            (json.dumps(document, sort_keys=True, indent=2) + "\n").encode("ascii"))
        return node_id

    def commit(self, branch: str, label: str, parent: str | None = "branch", *, journal=True, provenance=True,
               root="ses_lead", auto=None, metrics=None) -> str:
        """A node on ``branch`` (``parent``: "branch" -> the branch's head, None -> a root, else a node id)."""
        old = self.heads.get(branch)
        first = old if parent == "branch" else parent
        node_id = self.node(label, [first] if first else [], metrics)
        self.seq += 1
        if journal:
            event = {"schema": tf.EVENT_SCHEMA, "v": 1, "seq": self.seq, "t": self.time(), "type": "commit",
                     "branch": branch, "old": old, "new": node_id, "node_id": node_id,
                     "parents": [first] if first else [], "project_hash": "0" * 64, "summary": label, "changes": 0}
            with open(self.root / "events.jsonl", "ab") as handle:
                handle.write((tf.canonical_json(event) + "\n").encode("ascii"))
        else:
            self.seq -= 1
        if provenance:
            record = {"v": 1, "node": node_id, "branch": branch, "run": None, "at": self.time(),
                      "actor": {"session": root, "root": root} if root else None}
            if auto is not None:
                record.update({"auto": auto, "kind": "run"})
            with open(self.root / "provenance.jsonl", "ab") as handle:
                handle.write((tf.canonical_json(record) + "\n").encode("ascii"))
        tf.write_ref(self.workspace, branch, node_id)
        self.heads[branch] = node_id
        return node_id


class SolutionCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        saved = {name: os.environ.get(name) for name in (*ds.BINDING_ENVS, "SOURCE_DATE_EPOCH", "DSH_SESSION_ID",
                                                         "DSH_OSO_ROOT_SESSION_ID", tf.CRASH_ENV, tf.ROTATE_ENV)}
        self.addCleanup(lambda: [os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)
                                 for n, v in saved.items()])
        for name in saved:
            os.environ.pop(name, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.root = tf.store_dir(self.ws)

    def refused(self, code: str, fn, *args, **kwargs) -> wc.WorkflowError:
        kwargs.setdefault("workspace", self.ws)
        with self.assertRaises(wc.WorkflowError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return caught.exception

    def cli(self, *args) -> tuple[int, dict | None, dict | None]:
        code, out, err = invoke(node_tool.main, [*map(str, args), "--workspace", str(self.ws)])
        return code, out, (json.loads(err) if err.strip() else None)

    def marks_lines(self) -> list[dict]:
        path = self.root / "marks.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []

    def family(self) -> tuple[Hand, dict[str, str]]:
        """``main`` m1-m2-m3, ``cand`` c1-c2 forked from m2, ``tag`` pointed at m1 by ``node ref`` (no node of its
        own), and one node nothing names."""
        hand = Hand(self.ws)
        ids = {"m1": hand.commit("main", "m1")}
        ids["m2"] = hand.commit("main", "m2")
        ids["c1"] = hand.commit("cand", "c1", ids["m2"], root="ses_other")
        ids["m3"] = hand.commit("main", "m3")
        ids["c2"] = hand.commit("cand", "c2", root="ses_other")
        tf.write_ref(self.ws, "tag", ids["m1"])
        ids["stray"] = hand.synthetic.node("stray")
        return hand, ids


# --------------------------------------------------------------------------------------------- derived (P6.1)

class DerivedSolutionTests(SolutionCase):
    def test_a_tree_without_records_has_its_solutions_derived_on_read(self):
        _hand, ids = self.family()
        before = files_of(self.ws)
        store = st.open_tree(self.ws)
        self.assertEqual(sol.read_solutions(store), {}, "no stored record")
        known = sol.solutions_of(store)
        self.assertEqual(list(known), ["main", "cand", "tag"], "oldest first; one without a node of its own last")
        self.assertEqual({name: info["node_ids"] for name, info in known.items()},
                         {"main": [ids["m1"], ids["m2"], ids["m3"]], "cand": [ids["c1"], ids["c2"]], "tag": []})
        self.assertEqual({name: info["from"] for name, info in known.items()},
                         {"main": None, "cand": {"node": ids["m2"], "solution": "main"},
                          "tag": {"node": ids["m1"], "solution": "main"}})
        self.assertEqual({name: (info["head"], info["registered"], info["status"], info["title"])
                          for name, info in known.items()},
                         {"main": (ids["m3"], False, "active", None), "cand": (ids["c2"], False, "active", None),
                          "tag": (ids["m1"], False, "active", None)})
        labels = sol.node_labels(store)
        self.assertEqual({key: labels[ids[key]]["label"] for key in ids},
                         {"m1": f"main{DOT}1", "m2": f"main{DOT}2", "m3": f"main{DOT}3", "c1": f"cand{DOT}1",
                          "c2": f"cand{DOT}2", "stray": None})
        self.assertEqual(labels[ids["c2"]], {"solution": "cand", "ordinal": 2, "label": f"cand{DOT}2",
                                              "milestone": True, "marks": ["milestone"], "auto": False})
        self.assertEqual(labels[ids["stray"]], {"solution": None, "ordinal": None, "label": None, "milestone": True,
                                                 "marks": ["milestone"], "auto": False},
                         "a node of an earlier kit was committed on purpose: a milestone, though no line claims it")
        listed = tree.solution_list(workspace=self.ws)
        self.assertEqual([(s["name"], s["nodes"], s["registered"]) for s in listed["solutions"]],
                         [("main", 3, False), ("cand", 2, False), ("tag", 0, False)])
        document = tree.status(workspace=self.ws)
        self.assertEqual((document["counts"], document["unassigned"], document["requirement"]),
                         ({"nodes": 6, "solutions": 3, "milestones": 5}, {"nodes": 1}, None))
        self.assertEqual([c for s in document["solutions"] for c in s["conversations"]], ["ses_lead", "ses_other"])
        self.assertEqual(files_of(self.ws), before, "reading derives; it writes nothing")

    def test_a_node_only_the_provenance_names_is_placed_by_its_first_record(self):
        hand = Hand(self.ws)
        m1 = hand.commit("main", "m1")
        lost = hand.commit("main", "lost-event", journal=False)  # its event was never journaled
        m3 = hand.commit("main", "m3")
        found = sol.lines(st.open_tree(self.ws))
        self.assertEqual(found.nodes, {"main": [m1, lost, m3]})
        self.assertEqual((found.label(lost), found.first[lost]["parents"]), (f"main{DOT}2", None))
        nothing = hand.commit("main", "unnamed", journal=False, provenance=False)
        self.assertIsNone(sol.lines(st.open_tree(self.ws)).label(nothing))

    def test_a_removed_node_keeps_its_number(self):
        hand, ids = self.family()
        tf.node_path(self.ws, ids["c1"]).unlink()
        store = st.open_tree(self.ws)
        self.assertEqual(sol.node_labels(store)[ids["c2"]]["label"], f"cand{DOT}2")
        cand = next(s for s in tree.status(workspace=self.ws)["solutions"] if s["name"] == "cand")
        self.assertEqual((cand["nodes"], cand["last"]["label"]), (1, f"cand{DOT}2"))

    def test_damaged_files_are_skipped_not_refused(self):
        _hand, ids = self.family()
        with open(self.root / "events.jsonl", "ab") as handle:
            handle.write(b'not json\n{"seq": "x"}\n[1]\n{"schema":"os-optics-kit.tree.event","v":1,"seq":99,"t":1,'
                         b'"type":"commit","branch":"Bad Name","node_id":"zz"}\n{"seq": 100, "type": "comm')
        (self.root / "solutions").mkdir()
        (self.root / "solutions" / "main.json").write_bytes(b"{broken")
        (self.root / "solutions" / "other.json").write_bytes(sol.solution_bytes(sol.solution_record(
            "elsewhere", title=None, start=None, actor=None, origin="start")))
        (self.root / "marks.jsonl").write_bytes(b"\xff\xfe\n")
        store = st.open_tree(self.ws)
        self.assertEqual(sol.read_solutions(store), {}, "a record that is no record of its file's name is skipped")
        self.assertEqual(list(sol.solutions_of(store)), ["main", "cand", "tag"])
        self.assertEqual(sol.read_marks(store).count, 0)
        self.assertEqual(sol.overview(store)["counts"]["nodes"], 6)
        self.assertEqual(sol.node_labels(store)[ids["m3"]]["label"], f"main{DOT}3")


class FixtureTests(SolutionCase):
    """The committed fixture is a tree as kit 0.7.0 left it (no provenance, no solution records, no marks)."""

    def test_the_fixture_of_an_earlier_kit_reads_as_three_solutions(self):
        fixture = tf.ROOT / "docs" / "design-tree"
        shutil.copytree(fixture / "fixture" / tf.STORE, self.root)
        index = json.loads((fixture / "fixture-index.json").read_bytes())
        ids = {label: entry["node_id"] for label, entry in index["nodes"].items()}
        before = files_of(self.ws)
        document = tree.status(workspace=self.ws)
        self.assertEqual((document["requirement"], document["counts"], document["unassigned"], document["chosen"]),
                         (None, {"nodes": 20, "solutions": 3, "milestones": 20}, {"nodes": 0}, None))
        by_name = {s["name"]: s for s in document["solutions"]}
        self.assertEqual(list(by_name), ["main", "cand-a", "cand-b"], "oldest first")
        self.assertEqual({name: (s["nodes"], s["milestone_count"], s["registered"], s["status"], s["head"])
                          for name, s in by_name.items()},
                         {"main": (8, 8, False, "active", ids["m08"]), "cand-a": (6, 6, False, "active", ids["a06"]),
                          "cand-b": (6, 6, False, "active", ids["b06"])})
        start = {"node": ids["m03"], "solution": "main"}
        self.assertEqual({name: s["from"] for name, s in by_name.items()},
                         {"main": None, "cand-a": start, "cand-b": start},
                         "cand-a forked by --parent, cand-b made by 'node ref': both start from m03")
        labels = sol.node_labels(st.open_tree(self.ws))
        self.assertEqual({label: labels[node_id]["label"] for label, node_id in ids.items()},
                         {label: f"{ {'m': 'main', 'a': 'cand-a', 'b': 'cand-b'}[label[0]] }{DOT}{int(label[1:])}"
                          for label in ids})
        self.assertEqual(by_name["main"]["last"]["label"], f"main{DOT}8")
        spot = next(i for i in by_name["cand-a"]["metrics"]["items"] if i["id"] == "spot_radius")
        values = {}
        for n in range(1, 7):
            items = {i["id"]: i for i in (tf.read_node(self.ws, ids[f"a0{n}"])["identity"].get("metrics") or {})
                     .get("items") or ()}
            if items.get("spot_radius", {}).get("value_kind") in (None, "EXACT") and "spot_radius" in items:
                values[ids[f"a0{n}"]] = items["spot_radius"]["value"]
        self.assertEqual((spot["better"], spot["best"]["node_id"]), ("lower", min(values, key=values.__getitem__)),
                         "an upper bound only: the smallest exact spot of cand-a is the best")
        verified = tree.verify(workspace=self.ws, engine=False)
        self.assertEqual((verified["ok"], verified["checked"]), (True, 20), verified)
        self.assertEqual(files_of(self.ws), before, "no file of an existing tree is rewritten or added by a read")
        # editing it adds beside it: a mark, and a record when something commits (engine tests)
        api.mark("cand-a", "delivery", workspace=self.ws)
        added = sorted(set(files_of(self.ws)) - set(before))
        self.assertEqual(added, [f"{tf.STORE}/marks.jsonl"])
        self.assertEqual({k: v for k, v in files_of(self.ws).items() if k in before}, before)


# --------------------------------------------------------------------------------------------- marks (P3.4)

class MarkTests(SolutionCase):
    def test_marks_fold_in_file_order_and_unusable_lines_are_skipped(self):
        node, other = "a" * 64, "b" * 64
        lines = [
            {"v": 1, "kind": "solution.status", "solution": "a", "status": "chosen", "reason": None, "actor": None,
             "at": "t1"},
            {"v": 1, "kind": "solution.status", "solution": "b", "status": "abandoned", "reason": "too long",
             "actor": {"session": "s"}, "at": "t2"},
            {"v": 1, "kind": "solution.status", "solution": "b", "status": "chosen", "reason": None, "actor": None,
             "at": "t3"},
            {"v": 1, "kind": "solution.title", "solution": "a", "title": "Catalog Galilean", "actor": None, "at": "t4"},
            {"v": 1, "kind": "node.mark", "node": node, "mark": "milestone", "on": False, "message": None,
             "actor": None, "at": "t5"},
            {"v": 1, "kind": "node.mark", "node": node, "mark": "delivery", "on": True, "message": "delivered",
             "actor": None, "at": "t6"},
            {"v": 2, "kind": "node.mark", "node": other, "mark": "delivery", "on": True, "message": None,
             "actor": None, "at": "t7"},
            {"v": 1, "kind": "node.mark", "node": other, "mark": "starred", "on": True, "message": None,
             "actor": None, "at": "t8"},
            {"v": 1, "kind": "node.mark", "node": "short", "mark": "delivery", "on": True, "message": None,
             "actor": None, "at": "t9"},
            {"v": 1, "kind": "solution.status", "solution": "c", "status": "paused", "reason": None, "actor": None,
             "at": "t10"},
            {"v": 1, "kind": "future.kind", "at": "t11"},
        ]
        path = self.tmp / "marks.jsonl"
        path.write_bytes(b"".join((json.dumps(line) + "\n").encode() for line in lines) + b"garbage\n"
                         + b'{"v": 1, "kind": "solution.status", "solution": "a", "status": "aband')
        marks = sol.read_marks_file(path)
        self.assertEqual(marks.count, 6)
        self.assertEqual((marks.chosen, marks.status("a"), marks.status("b"), marks.status("c"), marks.status("z")),
                         ("b", "active", "chosen", "active", "active"),
                         "the newest chosen record wins and the earlier chosen solution reads active again")
        self.assertEqual((marks.reason("b"), marks.title("a"), marks.title("b")), (None, "Catalog Galilean", None))
        self.assertEqual({mark: record["on"] for mark, record in marks.marks(node).items()},
                         {"milestone": False, "delivery": True})
        self.assertEqual((marks.marks(other), marks.marked_nodes(), marks.named_solutions()),
                         ({}, [node], ["a", "b"]))
        self.assertEqual(sol.node_marks(marks, node, [{"auto": True}]), (False, ["delivery"]))
        # a status after 'chosen' ends the choice
        marks.add({"v": 1, "kind": "solution.status", "solution": "b", "status": "abandoned", "reason": "r",
                   "actor": None, "at": "t12"})
        self.assertEqual((marks.chosen, marks.status("b"), marks.reason("b")), (None, "abandoned", "r"))
        self.assertEqual(sol.read_marks_file(self.tmp / "absent.jsonl").count, 0)

    def test_the_milestone_rule(self):
        marks = sol.Marks()
        node = "c" * 64
        self.assertEqual(sol.node_marks(marks, node, None), (True, ["milestone"]), "no record at all: an old node")
        self.assertEqual(sol.node_marks(marks, node, [{"auto": True}, {"auto": True}]), (False, []))
        self.assertEqual(sol.node_marks(marks, node, [{"auto": True}, {}]), (True, ["milestone"]),
                         "committed on purpose once: a milestone")
        self.assertEqual((sol.is_auto([{"auto": True}]), sol.is_auto([{"auto": True}, {}]), sol.is_auto([])),
                         (True, False, False))
        marks.add({"v": 1, "kind": "node.mark", "node": node, "mark": "milestone", "on": True, "message": None,
                   "actor": None, "at": "t"})
        self.assertEqual(sol.node_marks(marks, node, [{"auto": True}]), (True, ["milestone"]), "marked afterwards")

    def test_mark_and_unmark(self):
        _hand, ids = self.family()
        self.assertFalse((self.root / "marks.jsonl").exists())
        code, out, err = self.cli("mark", "main", "delivery", "-m", "delivered to the customer\nsecond line")
        self.assertEqual(code, 0, err)
        self.assertEqual({key: out[key] for key in ("node_id", "label", "mark", "on", "changed", "milestone", "marks")},
                         {"node_id": ids["m3"], "label": f"main{DOT}3", "mark": "delivery", "on": True,
                          "changed": True, "milestone": True, "marks": ["milestone", "delivery"]})
        self.assertEqual(self.marks_lines(), [{"v": 1, "kind": "node.mark", "node": ids["m3"], "mark": "delivery",
                                               "on": True, "message": "delivered to the customer", "actor": None,
                                               "at": self.marks_lines()[0]["at"]}])
        self.assertEqual(self.cli("mark", ids["m3"][:10], "delivery")[1]["changed"], False, "already set")
        self.assertEqual(self.cli("mark", "main", "milestone")[1]["changed"], False, "a milestone by default")
        self.assertEqual(len(self.marks_lines()), 1)
        code, out, err = self.cli("unmark", "main", "milestone")
        self.assertEqual((code, out["changed"], out["milestone"], out["marks"]), (0, True, False, ["delivery"]), err)
        self.assertEqual(self.cli("unmark", "main", "delivery")[1]["marks"], [])
        self.assertEqual(self.cli("unmark", "main", "delivery")[1]["changed"], False)
        self.assertEqual(self.cli("mark", "main~1", "milestone", "-m", "accepted")[1]["changed"], True,
                         "a message is recorded even where the default already says milestone")
        self.assertEqual([(line["mark"], line["on"]) for line in self.marks_lines()],
                         [("delivery", True), ("milestone", False), ("delivery", False), ("milestone", True)])
        labels = sol.node_labels(st.open_tree(self.ws))
        self.assertEqual((labels[ids["m3"]]["milestone"], labels[ids["m3"]]["marks"], labels[ids["m2"]]["marks"]),
                         (False, [], ["milestone"]))
        # refusals name what to do
        self.assertEqual(self.cli("mark", "nope", "delivery")[2]["error"]["code"], "REF_NOT_FOUND")
        self.refused("ARGUMENTS_INVALID", api.mark, "main", "starred")
        self.refused("ARGUMENTS_INVALID", api.mark, "main", "delivery", on=False, message="why")
        os.environ["DSH_SESSION_ID"] = "ses_worker"
        os.environ["DSH_OSO_ROOT_SESSION_ID"] = "ses_lead"
        api.mark("cand", "delivery", workspace=self.ws)
        self.assertEqual(self.marks_lines()[-1]["actor"], {"session": "ses_worker", "root": "ses_lead"})

    def test_a_mark_never_joins_an_unfinished_line(self):
        _hand, _ids = self.family()
        (self.root / "marks.jsonl").write_bytes(b'{"v": 1, "kind": "node.mark", "node": "')
        api.mark("main", "delivery", workspace=self.ws)
        self.assertEqual(len(self.marks_lines()), 1)
        self.assertEqual(sol.read_marks(st.open_tree(self.ws)).count, 1)

    def test_solution_status_and_title(self):
        _hand, _ids = self.family()
        error = self.refused("ARGUMENTS_INVALID", tree.solution_status, "cand", "abandoned")
        self.assertIn("--reason", str(error))
        self.refused("ARGUMENTS_INVALID", tree.solution_status, "cand", "paused")
        error = self.refused("SOLUTION_NOT_FOUND", tree.solution_status, "nope", "chosen")
        self.assertEqual(error.details["solutions"], ["cand", "main", "tag"])
        self.assertIn("solution list", str(error))
        self.assertFalse((self.root / "marks.jsonl").exists(), "a refusal records nothing")

        code, out, err = self.cli("solution", "status", "cand", "abandoned", "--reason", "length floor reached")
        self.assertEqual(code, 0, err)
        self.assertEqual({key: out[key] for key in ("solution", "solution_status", "reason", "previous", "changed",
                                                    "chosen")},
                         {"solution": "cand", "solution_status": "abandoned", "reason": "length floor reached",
                          "previous": "active", "changed": True, "chosen": None})
        self.assertEqual(self.cli("solution", "status", "main", "chosen")[1]["chosen"], "main")
        self.assertEqual(self.cli("solution", "status", "main", "chosen")[1]["changed"], False)
        self.assertEqual(self.cli("solution", "status", "tag", "chosen")[1]["previous"], "active")
        self.assertEqual(self.cli("solution", "title", "main", "Catalog Galilean")[1]["previous"], None)
        self.assertEqual(self.cli("solution", "title", "main", "Catalog Galilean")[1]["changed"], False)
        self.assertEqual(self.cli("solution", "title", "nope", "x")[2]["error"]["code"], "SOLUTION_NOT_FOUND")
        self.assertEqual(self.cli("solution", "title", "main", "two\nlines")[2]["error"]["code"], "ARGUMENTS_INVALID")
        self.assertEqual([(line["kind"], line.get("status")) for line in self.marks_lines()],
                         [("solution.status", "abandoned"), ("solution.status", "chosen"),
                          ("solution.status", "chosen"), ("solution.title", None)])
        code, listed, err = self.cli("solution", "list")
        self.assertEqual(code, 0, err)
        self.assertEqual([(s["name"], s["title"], s["status"], s["reason"]) for s in listed["solutions"]],
                         [("main", "Catalog Galilean", "active", None), ("cand", None, "abandoned",
                                                                         "length floor reached"),
                          ("tag", None, "chosen", None)])
        self.assertEqual(listed["chosen"], "tag", "one chosen solution: main reads active again")
        self.assertEqual(tree.status(workspace=self.ws)["chosen"], "tag")


# --------------------------------------------------------------------------------------------- start (P3.1, P3.7)

class SolutionStartTests(SolutionCase):
    def test_start_publishes_the_record_and_a_taken_name_gets_a_suffix(self):
        _hand, ids = self.family()
        os.environ["SOURCE_DATE_EPOCH"] = "1767225600"
        os.environ["DSH_SESSION_ID"] = "ses_1"
        code, out, err = self.cli("solution", "start", "b", "--from", "cand", "--title", "Custom asphere")
        self.assertEqual(code, 0, err)
        self.assertEqual({key: out[key] for key in ("solution", "requested", "renamed", "from", "title",
                                                    "requirement", "current")},
                         {"solution": "b", "requested": "b", "renamed": False, "from": {"node": ids["c2"]},
                          "title": "Custom asphere", "requirement": None, "current": True})
        self.assertEqual(tf.read_head(self.ws), "ref: refs/heads/b\n",
                         "the workspace-wide tree has no current.json: its HEAD names the started solution, so the "
                         "next commit writes it")
        stored = json.loads((self.root / "solutions" / "b.json").read_bytes())
        self.assertEqual(stored, {"schema": "os-optics-kit.tree.solution", "v": 1, "name": "b",
                                  "title": "Custom asphere", "from": {"node": ids["c2"]},
                                  "created_by": {"session": "ses_1"}, "created_at": "2026-01-01T00:00:00Z",
                                  "origin": "start"})
        self.assertIsNone(tf.read_ref(self.ws, "b"), "the branch appears with the first node")
        second = tree.solution_start("b", workspace=self.ws)
        self.assertEqual((second["solution"], second["requested"], second["renamed"], second["from"]),
                         ("b-2", "b", True, None))
        self.assertEqual(tree.solution_start("b", workspace=self.ws)["solution"], "b-3")
        self.assertEqual(tree.solution_start("main", workspace=self.ws)["solution"], "main-2", "a branch has it")
        self.assertEqual(json.loads((self.root / "solutions" / "b.json").read_bytes()), stored, "never rewritten")
        long = "x" * 63
        self.assertEqual(tree.solution_start(long, workspace=self.ws)["solution"], long)
        self.assertEqual(tree.solution_start(long, workspace=self.ws)["solution"], "x" * 61 + "-2")
        listed = {s["name"]: s for s in tree.solution_list(workspace=self.ws)["solutions"]}
        self.assertEqual((listed["b"]["from"], listed["b"]["title"], listed["b"]["nodes"], listed["b"]["head"],
                          listed["b"]["registered"]),
                         ({"node": ids["c2"], "solution": "cand"}, "Custom asphere", 0, None, True))
        self.refused("BRANCH_NAME_INVALID", tree.solution_start, "Not A Name")
        self.refused("REF_NOT_FOUND", tree.solution_start, "c", start="nope")
        self.refused("ARGUMENTS_INVALID", tree.solution_start, "c", title="t" * 201)
        self.assertFalse((self.root / "solutions" / "c.json").exists())

    def test_two_writers_never_get_one_name(self):
        """The record's no-clobber publish is the claim: a writer that finds the name taken at the last moment (here:
        between its check and its publish) takes the next one."""
        _hand, _ids = self.family()
        store = st.open_tree(self.ws)
        real = sol.read_solution
        raced = []

        def check_then_lose(found_store, name):
            answer = real(found_store, name)
            if name == "b" and not raced:  # another writer publishes 'b' right after this one saw it free
                raced.append(name)
                found_store.publish(found_store.solution_path("b"), sol.solution_bytes(sol.solution_record(
                    "b", title="theirs", start=None, actor=None, origin="start")),
                    lambda data: sol.solution_valid(data, "b"))
            return answer

        with mock.patch.object(sol, "read_solution", side_effect=check_then_lose):
            mine = tree.solution_start("b", title="mine", workspace=self.ws)
        self.assertEqual((mine["solution"], mine["renamed"]), ("b-2", True))
        records = sol.read_solutions(store)
        self.assertEqual((records["b"]["title"], records["b-2"]["title"]), ("theirs", "mine"))


# --------------------------------------------------------------------------------------------- status (P5.5)

class StatusTests(SolutionCase):
    def test_status_is_one_bounded_document(self):
        hand, ids = self.family()
        for index in range(30):
            hand.commit("many", f"k{index}", ids["m1"] if index == 0 else "branch")
        api.mark("many", "delivery", message="shipped", workspace=self.ws)
        tree.solution_status("cand", "abandoned", reason="worse", workspace=self.ws)
        code, document, err = self.cli("status")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(document), ["chosen", "counts", "current", "requirement", "solutions", "status",
                                            "truncated", "unassigned", "workspace"])
        self.assertEqual((document["status"], document["truncated"], document["counts"]),
                         ("COMPLETED", False, {"nodes": 36, "solutions": 4, "milestones": 35}))
        many = next(s for s in document["solutions"] if s["name"] == "many")
        self.assertEqual(sorted(many), ["conversations", "from", "head", "last", "metrics", "milestone_count",
                                        "milestones", "name", "nodes", "reason", "registered", "running", "status",
                                        "title"])
        self.assertEqual((many["nodes"], many["milestone_count"], len(many["milestones"]), many["running"]),
                         (30, 30, 20, []))
        self.assertEqual([m["label"] for m in many["milestones"]], [f"many{DOT}{n}" for n in range(30, 10, -1)],
                         "the newest 20, newest first; the count stays exact")
        self.assertEqual(many["milestones"][0], {"node_id": hand.heads["many"], "label": f"many{DOT}30",
                                                 "message": "shipped", "t": many["milestones"][0]["t"],
                                                 "marks": ["milestone", "delivery"]})
        self.assertEqual((many["milestones"][1]["message"], many["last"]["message"], many["last"]["label"]),
                         ("k28", "k29", f"many{DOT}30"))
        self.assertEqual(many["from"], {"node": ids["m1"], "solution": "main"})
        cand = next(s for s in document["solutions"] if s["name"] == "cand")
        self.assertEqual((cand["status"], cand["reason"], cand["conversations"]), ("abandoned", "worse", ["ses_other"]))
        code, one, err = self.cli("status", "--solution", "cand")
        self.assertEqual((code, [s["name"] for s in one["solutions"]], one["counts"]["solutions"]), (0, ["cand"], 4))
        self.assertEqual(self.cli("status", "--solution", "nope")[2]["error"]["code"], "SOLUTION_NOT_FOUND")
        brief = sol.overview(st.open_tree(self.ws), milestones=3)
        self.assertEqual([s["name"] for s in brief["solutions"]], ["main", "cand", "many", "tag"],
                         "oldest first; a branch without a node of its own last")
        self.assertEqual(([m["label"] for m in brief["solutions"][2]["milestones"]],
                          brief["solutions"][2]["milestone_count"]),
                         ([f"many{DOT}30", f"many{DOT}29", f"many{DOT}28"], 30))
        self.assertNotIn("running", brief["solutions"][0], "the reader's document; 'node status' adds the runs")

    def test_the_metric_scan_is_bounded_across_the_document(self):
        hand = Hand(self.ws)
        item = [{"id": "spot", "metric": "spot_radius", "value": 0.02, "unit": "mm", "bounds": {"maximum": 0.03},
                 "value_kind": "EXACT", "status": "PASS"}]
        for name in ("a", "b", "c"):
            for index in range(4):
                hand.commit(name, f"{name}{index}", metrics=item if index == 0 else None)
        store = st.open_tree(self.ws)
        full = {s["name"]: s["metrics"] for s in sol.overview(store)["solutions"]}
        self.assertEqual({name: m["scanned"] for name, m in full.items()}, {"a": 4, "b": 4, "c": 4})
        with mock.patch.object(sol, "METRIC_READS", 6), mock.patch.object(sol, "METRIC_NODES", 4):
            entries = {s["name"]: s for s in sol.overview(store)["solutions"]}
            alone = sol.overview(store, only="a")["solutions"]
        bounded = {name: entry["metrics"] for name, entry in entries.items()}
        self.assertEqual((bounded["c"]["scanned"], bounded["b"], bounded["a"]), (4, None, None),
                         "the most recently active solution first: 'b' gets the two reads left (its metrics are "
                         "older than that), 'a' none")
        self.assertEqual({name: entry.get("metrics_skipped") for name, entry in entries.items()},
                         {"a": True, "b": None, "c": None}, "a solution the budget did not reach says so")
        self.assertEqual(([s["name"] for s in alone], alone[0]["metrics"]["scanned"]), (["a"], 4),
                         "asked for alone, a solution gets its own scan")

    def test_automatic_nodes_are_counted_but_are_no_milestones(self):
        hand = Hand(self.ws)
        base = hand.commit("s1", "base")
        for index in range(5):
            hand.commit("s1", f"run{index}", auto=True)
        kept = hand.commit("s1", "accepted")
        document = tree.status(workspace=self.ws)
        (s1,) = document["solutions"]
        self.assertEqual((s1["nodes"], s1["milestone_count"], [m["node_id"] for m in s1["milestones"]]),
                         (7, 2, [kept, base]))
        labels = sol.node_labels(st.open_tree(self.ws))
        self.assertEqual(sorted((entry["auto"], entry["milestone"]) for entry in labels.values()),
                         [(False, True)] * 2 + [(True, False)] * 5)

    def test_metrics_newest_and_best_only_where_the_metric_states_a_direction(self):
        def items(spot, length, note):
            return [{"id": "spot", "metric": "spot_radius", "value": spot, "unit": "mm", "bounds": {"maximum": 0.03},
                     "value_kind": "EXACT", "status": "PASS"},
                    {"id": "length", "metric": "length", "value": length, "unit": "mm", "bounds": {"min": 50.0},
                     "value_kind": "EXACT", "status": None},
                    {"id": "window", "metric": "waist_offset", "value": note, "unit": "mm",
                     "bounds": {"target_value": 1.0, "tolerance": 0.5}, "value_kind": "EXACT", "status": None},
                    {"id": "free", "metric": "power", "value": note, "unit": "mW", "bounds": None,
                     "value_kind": "EXACT", "status": None}]

        hand = Hand(self.ws)
        n1 = hand.commit("s1", "n1", metrics=items(0.020, 60.0, 1.4))
        n2 = hand.commit("s1", "n2", metrics=items(0.010, 55.0, 1.1))
        hand.commit("s1", "n3")  # no metrics
        bad = items(0.001, 99.0, 1.0)
        bad[0]["value_kind"], bad[1]["unit"] = "INDETERMINATE", "m"
        n4 = hand.commit("s1", "n4", metrics=bad)
        n5 = hand.commit("s1", "n5", metrics=items(0.015, 52.0, 0.7))
        n6 = hand.commit("s1", "n6")
        (s1,) = tree.status(workspace=self.ws)["solutions"]
        metrics = s1["metrics"]
        self.assertEqual((metrics["node_id"], metrics["label"], metrics["scanned"]), (n5, f"s1{DOT}5", 6))
        by_id = {item["id"]: item for item in metrics["items"]}
        self.assertEqual((by_id["spot"]["value"], by_id["spot"]["better"], by_id["spot"]["best"]),
                         (0.015, "lower", {"node_id": n2, "label": f"s1{DOT}2", "value": 0.010,
                                           "margin": by_id["spot"]["best"]["margin"]}),
                         "an inexact value is no best")
        self.assertAlmostEqual(by_id["spot"]["margin"], 0.015)
        self.assertEqual((by_id["length"]["better"], by_id["length"]["best"]["node_id"],
                          by_id["length"]["best"]["value"]), ("higher", n1, 60.0), "another unit is not compared")
        self.assertEqual((by_id["window"]["better"], by_id["window"]["best"]["node_id"]), ("margin", n4),
                         "both bounds: the value farthest inside them")
        self.assertAlmostEqual(by_id["window"]["best"]["margin"], 0.5)
        self.assertAlmostEqual(by_id["window"]["margin"], 0.2)
        self.assertEqual(sorted(by_id["free"]), ["id", "metric", "status", "unit", "value", "value_kind"],
                         "no bound: no direction is invented, so no best")
        self.assertEqual(s1["last"]["node_id"], n6)
        self.assertIsNone(sol.solution_metrics(st.open_tree(self.ws), [n6], lambda node_id: None))


# --------------------------------------------------------------------------------------------- verify (P5.6)

class VerifyTests(SolutionCase):
    def test_a_sound_tree_verifies_and_the_cli_lists_only_failures(self):
        _hand, ids = self.family()
        tree.solution_start("b", start="cand", workspace=self.ws)
        api.mark("main", "delivery", workspace=self.ws)
        result = tree.verify(workspace=self.ws, engine=False)
        self.assertEqual((result["ok"], result["scope"], result["checked"], result["failed"], len(result["nodes"])),
                         (True, "tree", 6, 0, 6))
        self.assertEqual((result["refs"], result["solutions"], result["marks"]),
                         ({"ok": True, "problems": []},) * 3)
        self.assertEqual(result["nodes"][0]["parents"]["ok"], True)
        code, out, err = self.cli("verify", "--no-engine")
        self.assertEqual((code, out["ok"], out["checked"], out["nodes"]), (0, True, 6, []), err)
        code, out, err = self.cli("verify", "--no-engine", "--all-nodes")
        self.assertEqual((code, len(out["nodes"])), (0, 6), err)
        code, out, err = self.cli("verify", "cand", "--no-engine")
        self.assertEqual((code, out["scope"], out["checked"]), (0, "node", 1), err)
        code, out, err = self.cli("verify", "--solution", "cand", "--no-engine")
        self.assertEqual((code, out["scope"], out["checked"], out["ok"]), (0, "solution", 2, True), err)
        code, out, err = self.cli("verify", "--solution", "tag", "--no-engine")
        self.assertEqual((code, out["checked"]), (0, 1), "a branch without a node of its own: the node it names")
        self.assertEqual(self.cli("verify", "--solution", "nope")[2]["error"]["code"], "SOLUTION_NOT_FOUND")
        self.assertEqual(self.cli("verify", "main", "--solution", "main")[2]["error"]["code"], "ARGUMENTS_INVALID")
        self.assertEqual(sorted(item["node_id"] for item in result["nodes"]), sorted(ids.values()))

    def test_what_verify_finds(self):
        hand, ids = self.family()
        started = tree.solution_start("b", start="cand", workspace=self.ws)["solution"]
        api.mark("cand", "delivery", workspace=self.ws)
        api.mark("cand~1", "delivery", workspace=self.ws)
        api.mark("cand~1", "delivery", on=False, workspace=self.ws)
        tree.solution_status("cand", "abandoned", reason="r", workspace=self.ws)
        marks = self.root / "marks.jsonl"
        with open(marks, "ab") as handle:
            handle.write((json.dumps({"v": 1, "kind": "solution.title", "solution": "ghost", "title": "t",
                                      "actor": None, "at": "t"}) + "\n").encode())
        # damage: c2 loses its object, c1 (the parent of c2, with a withdrawn mark) is removed, m2 is corrupted
        node = tf.read_node(self.ws, ids["c2"])
        tf.object_path(self.ws, node["identity"]["project"]["hash"]).unlink()
        tf.node_path(self.ws, ids["c1"]).unlink()
        tf.node_path(self.ws, ids["m2"]).write_bytes(b"{}")
        (self.root / "solutions" / "broken.json").write_bytes(b"{")
        (self.root / "solutions" / "Bad Name.json").write_bytes(b"{}")
        (self.root / "refs" / "HEAD").write_bytes(b"ref: refs/heads/gone\n")
        tf.write_ref(self.ws, "dangling", "d" * 64)
        code, out, err = self.cli("verify", "--no-engine")
        self.assertEqual(code, 1, err)
        self.assertEqual((out["status"], out["ok"], out["checked"], out["failed"]), ("COMPLETED", False, 5, 2))
        failed = {item["node_id"]: item for item in out["nodes"]}
        self.assertEqual(sorted(failed), sorted([ids["c2"], ids["m2"]]), "only the nodes with a problem are listed")
        self.assertEqual((failed[ids["c2"]]["object"], failed[ids["c2"]]["parents"]),
                         ("TREE_OBJECT_MISSING", {"ok": False, "missing": [ids["c1"]]}))
        self.assertEqual(failed[ids["m2"]]["node"], "TREE_OBJECT_CORRUPT")
        self.assertEqual(sorted((p["code"], p.get("ref")) for p in out["refs"]["problems"]),
                         [("HEAD_DANGLING", "HEAD"), ("TREE_OBJECT_MISSING", "dangling")])
        self.assertIn("next commit", next(p for p in out["refs"]["problems"] if p["code"] == "HEAD_DANGLING")[
            "message"])
        self.assertEqual(sorted((p["code"], p.get("solution") or p.get("file")) for p in
                                out["solutions"]["problems"]),
                         [("SOLUTION_RECORD_INVALID", "Bad Name.json"), ("SOLUTION_RECORD_INVALID", "broken")])
        self.assertEqual(out["marks"]["problems"], [{"code": "MARK_SOLUTION_MISSING", "solution": "ghost"}],
                         "a withdrawn mark of a removed node is history, not a problem")
        self.assertEqual(started, "b")
        # the node a solution starts from, and a node carrying a mark, must be stored
        tf.node_path(self.ws, ids["c2"]).unlink()
        out = tree.verify(workspace=self.ws, engine=False)
        self.assertIn({"code": "SOLUTION_FROM_MISSING", "solution": "b", "node_id": ids["c2"]},
                      out["solutions"]["problems"])
        self.assertIn({"code": "MARK_NODE_MISSING", "node_id": ids["c2"], "marks": ["delivery"]},
                      out["marks"]["problems"])
        self.assertIn({"code": "TREE_OBJECT_MISSING", "ref": "cand", "node_id": ids["c2"]}, out["refs"]["problems"])
        one = tree.verify(solution="b", workspace=self.ws, engine=False)
        self.assertEqual((one["ok"], one["checked"], one["solutions"]["problems"]),
                         (False, 0, [{"code": "SOLUTION_FROM_MISSING", "solution": "b", "node_id": ids["c2"]}]))
        self.assertIs(tree.verify(solution="tag", workspace=self.ws, engine=False)["ok"], True)
        self.assertEqual(hand.heads["cand"], ids["c2"])

    def test_an_unborn_head_of_an_empty_tree_is_no_problem(self):
        tf.make_store(self.ws)  # an earlier kit's empty tree: HEAD names 'main', which has no node
        result = tree.verify(workspace=self.ws, requirement=None, engine=False)
        self.assertEqual((result["ok"], result["checked"]), (True, 0))


# --------------------------------------------------------------------------------------------- gc

class GcTests(SolutionCase):
    def test_gc_keeps_records_marks_and_what_they_name(self):
        hand, ids = self.family()
        tree.solution_start("b", start="cand", title="next", workspace=self.ws)
        api.mark("cand~1", "milestone", message="accepted", workspace=self.ws)
        api.mark("main", "delivery", workspace=self.ws)
        tree.solution_status("cand", "abandoned", reason="r", workspace=self.ws)
        # rewind the branches: c1, c2, m2 and m3 are unreachable from any ref now
        tf.write_ref(self.ws, "cand", ids["m1"])
        tf.write_ref(self.ws, "main", ids["m1"])
        tf.age_store(self.ws)
        kept = {"solutions/b.json": (self.root / "solutions" / "b.json").read_bytes(),
                "marks.jsonl": (self.root / "marks.jsonl").read_bytes(),
                "provenance.jsonl": (self.root / "provenance.jsonl").read_bytes()}
        report = tree.gc(grace_s=0, workspace=self.ws)
        self.assertEqual((report["removed"]["nodes"], report["pinned"]), (1, 4),
                         "only the stray node goes: 'b' starts from c2, c1 and m3 carry a mark, and every node "
                         "committed on purpose is a milestone by its provenance (pinned: the four no ref reaches)")
        self.assertEqual(sorted(tf.node_path(self.ws, ids[k]).is_file() for k in ("m1", "m2", "m3", "c1", "c2")),
                         [True] * 5)
        self.assertFalse(tf.node_path(self.ws, ids["stray"]).exists())
        for name, data in kept.items():
            self.assertEqual((self.root / name).read_bytes(), data, name)
        self.assertIs(tree.verify(workspace=self.ws, engine=False)["ok"], True)
        for node_id in (ids["c2"], ids["m3"]):
            tf.check_node_blobs(self.ws, node_id)
        # a withdrawn mark pins nothing: m3 goes with the next gc (its parent m2 stays a milestone)
        api.mark(ids["m3"], "delivery", on=False, workspace=self.ws)
        api.mark(ids["m3"], "milestone", on=False, workspace=self.ws)
        tf.age_store(self.ws)
        report = tree.gc(grace_s=0, workspace=self.ws)
        self.assertEqual((report["removed"]["nodes"], report["pinned"]), (1, 3))
        self.assertFalse(tf.node_path(self.ws, ids["m3"]).exists())
        self.assertTrue(tf.node_path(self.ws, ids["m2"]).is_file(), "a milestone, and c1's parent")
        self.assertIs(tree.verify(workspace=self.ws, engine=False)["ok"], True)
        self.assertEqual(hand.heads["main"], ids["m3"])

    def test_a_record_or_mark_naming_a_missing_node_does_not_stop_gc(self):
        _hand, ids = self.family()
        tree.solution_start("b", start="cand", workspace=self.ws)
        api.mark("cand", "delivery", workspace=self.ws)
        tf.write_ref(self.ws, "cand", ids["m1"])
        tf.node_path(self.ws, ids["c2"]).unlink()
        tf.age_store(self.ws)
        report = tree.gc(grace_s=0, workspace=self.ws)
        self.assertEqual(report["pinned"], 1, "c1, a milestone no ref reaches; the record and the mark naming the "
                         "removed c2 pin nothing")
        self.assertEqual(report["status"], "COMPLETED")


# --------------------------------------------------------------------------------------------- commits (engine)

@requires_engine
class CommitSolutionTests(SolutionCase):
    def project(self, name: str, radius_mm: float = 12.5) -> Path:
        return tf.write_json(self.tmp / "in" / f"{name}.json", tf.radius_project(radius_mm))

    def commit(self, name: str, radius_mm: float, **kwargs) -> dict:
        kwargs.setdefault("workspace", self.ws)
        kwargs.setdefault("message", name)
        return tree.commit(str(self.project(name, radius_mm)), **kwargs)

    def tree_root(self) -> Path:
        return st.open_tree(self.ws).root

    def rival(self, action):
        """A patch of the store's crash point that runs ``action`` once, right after the commit under test published
        its node and before it takes the lock: another writer getting in first. ``.nodes`` holds what it returned."""
        done: list = []
        started: list = []

        def hook(point: str) -> None:
            if point == "after-publish-node" and not started:
                started.append(point)  # the rival's own commit passes this point too
                done.append(action())

        patch = mock.patch.object(st, "crash_point", side_effect=hook)
        patch.nodes = done
        return patch

    def record(self, name: str) -> dict:
        return json.loads((self.tree_root() / "solutions" / f"{name}.json").read_bytes())

    def test_a_commit_registers_its_solution(self):
        os.environ["DSH_SESSION_ID"] = "ses_a"
        base = self.commit("base", 12.5, branch="a")
        self.assertEqual({k: self.record("a")[k] for k in ("name", "title", "from", "created_by", "origin")},
                         {"name": "a", "title": None, "from": None, "created_by": {"session": "ses_a"},
                          "origin": "commit"})
        first = self.record("a")
        self.commit("a2", 11.0)
        self.assertEqual(self.record("a"), first, "a record is written once")
        fork = self.commit("b1", 10.0, branch="b", parents=[base["node_id"]])
        self.assertEqual((self.record("b")["from"], fork["label"]), ({"node": base["node_id"]}, f"b{DOT}1"))
        # a new solution named without a parent forks from HEAD's node, as a new branch always did
        head = tree.resolve("HEAD", workspace=self.ws)
        self.assertEqual(self.commit("c1", 9.0, branch="c")["parents"], [head])
        self.assertEqual(self.record("c")["from"], {"node": head})
        listed = tree.solution_list(workspace=self.ws)
        self.assertEqual([(s["name"], s["nodes"], s["registered"], (s["from"] or {}).get("solution"))
                          for s in listed["solutions"]],
                         [("a", 2, True, None), ("b", 1, True, "a"), ("c", 1, True, "a")])
        self.assertEqual(listed["current"], "a")

    def test_a_started_solution_continues_where_it_starts(self):
        base = self.commit("base", 12.5)
        root_start = tree.solution_start("fresh", workspace=self.ws)
        self.assertEqual((root_start["from"], root_start["current"]), (None, True))
        first = self.commit("fresh1", 11.0)
        self.assertEqual((first["solution"], first["parents"], first["label"]), ("fresh", [], f"fresh{DOT}1"),
                         "it starts from the requirement: a root, whatever HEAD shows")
        tree.solution_start("deep", start=base["node_id"][:12], workspace=self.ws)
        second = self.commit("deep1", 10.0)
        self.assertEqual((second["solution"], second["parents"]), ("deep", [base["node_id"]]))
        self.assertEqual(self.record("deep")["origin"], "start")
        document = tree.status(workspace=self.ws)
        self.assertEqual([(s["name"], s["from"]) for s in document["solutions"]],
                         [("s1", None), ("fresh", None), ("deep", {"node": base["node_id"], "solution": "s1"})])
        self.assertEqual(document["current"], "deep")

    def test_a_first_commit_can_lose_its_name_before_reading_the_journal(self):
        self.commit("base", 12.5)
        tree.solution_start("race", workspace=self.ws)
        lines = sol.lines
        rival = []

        def race(store, **kwargs):
            # The ref was absent when read. A rival now writes both the ref and its journal entry.
            if not rival:
                with mock.patch.object(sol, "lines", lines):
                    rival.append(self.commit("rival", 7.0, branch="race")["node_id"])
            return lines(store, **kwargs)

        with mock.patch.object(sol, "lines", race):
            mine = self.commit("mine", 8.0, branch="race")
        self.assertEqual((mine["renamed_from"], mine["solution"]), ("race", "race-2"))
        self.assertEqual(tree.resolve("race", workspace=self.ws), rival[0])
        self.assertEqual(tree.resolve("race-2", workspace=self.ws), mine["node_id"])

    def test_a_first_commit_that_loses_its_name_takes_the_next_one(self):
        base = self.commit("base", 12.5)
        rival = self.project("rival", 7.0)
        # another writer creates 'b' after this commit read it absent
        race = self.rival(lambda: tree.commit(str(rival), workspace=self.ws, branch="b", parents=[base["node_id"]],
                                              message="rival")["node_id"])
        raced = race.nodes
        with race:
            mine = self.commit("mine", 8.0, branch="b", parents=[base["node_id"]])
        self.assertEqual((mine["solution"], mine["branch"], mine["renamed_from"], mine["label"]),
                         ("b-2", "b-2", "b", f"b-2{DOT}1"))
        self.assertEqual((mine["created"], mine["ref_updated"], mine["old"]), (True, True, None))
        root = self.tree_root()
        self.assertEqual((root / "refs" / "heads" / "b").read_text(encoding="ascii").strip(), raced[0])
        self.assertEqual((root / "refs" / "heads" / "b-2").read_text(encoding="ascii").strip(), mine["node_id"])
        self.assertEqual((self.record("b-2")["from"], self.record("b-2")["origin"]),
                         ({"node": base["node_id"]}, "commit"))
        self.assertIs(tree.verify(workspace=self.ws)["ok"], True)
        self.assertEqual(self.commit("mine2", 8.5, branch="b-2")["parents"], [mine["node_id"]])

        # the caller pinned the name (--expect-head none): refused as asked, nothing renamed
        with self.rival(lambda: tree.commit(str(rival), workspace=self.ws, branch="c", parents=[base["node_id"]],
                                            message="rival c")):
            self.refused("REF_CHANGED", tree.commit, str(self.project("pinned", 6.0)), branch="c",
                         expect_head="none", message="pinned")
        self.assertFalse((root / "refs" / "heads" / "c-2").exists())
        self.assertFalse((root / "solutions" / "c-2.json").exists())

        # a 'solution start' of the same name gets in first: the commit's solution takes the next name too
        with self.rival(lambda: tree.solution_start("e", title="theirs", workspace=self.ws)):
            late = self.commit("late", 6.5, branch="e", parents=[base["node_id"]])
        self.assertEqual((late["solution"], late["renamed_from"]), ("e-2", "e"))
        self.assertEqual((self.record("e")["title"], self.record("e")["origin"], self.record("e-2")["origin"]),
                         ("theirs", "start", "commit"))
        self.assertFalse((root / "refs" / "heads" / "e").exists())

        # the same node committed by both is one node on the one name
        same = self.project("same", 5.0)
        race = self.rival(lambda: tree.commit(str(same), workspace=self.ws, branch="d", parents=[base["node_id"]],
                                              message="same")["node_id"])
        with race:
            again = tree.commit(str(same), workspace=self.ws, branch="d", parents=[base["node_id"]], message="same")
        self.assertEqual((again["node_id"], again["solution"], again["ref_updated"]), (race.nodes[0], "d", False))
        self.assertNotIn("renamed_from", again)

    def test_a_default_commit_that_loses_its_solution_continues_it(self):
        """A commit that named no solution never starts one nobody asked for (KREVIEW store-4): losing the first
        commit of the current solution is REF_CHANGED, and the retry continues that solution. A solution the caller
        named that is renamed does not take the current solution away."""
        base = self.commit("base", 12.5)
        tree.solution_start("next", start="s1", workspace=self.ws)
        rival = self.project("rival", 7.0)
        race = self.rival(lambda: tree.commit(str(rival), workspace=self.ws, branch="next",
                                              message="rival")["node_id"])
        with race:
            error = self.refused("REF_CHANGED", tree.commit, str(self.project("mine", 8.0)), message="mine")
        self.assertIn("retry", str(error))
        mine = self.commit("mine", 8.0)
        self.assertEqual((mine["solution"], mine["parents"], mine.get("renamed_from")), ("next", race.nodes, None))
        self.assertEqual(ds.read_current(self.ws)["solution"], "next")
        self.assertFalse((self.tree_root() / "solutions" / "next-2.json").exists())
        # an automatic commit that loses is refused the same way (the live recorder retries it)
        with self.rival(lambda: tree.commit(str(self.project("rival2", 6.0)), workspace=self.ws, branch="auto",
                                            parents=[base["node_id"]], message="rival")):
            self.refused("REF_CHANGED", tree.commit, str(self.project("run", 5.5)), branch="auto",
                         parents=None, auto=True, kind="run")
        # a solution the caller named and lost is renamed, and the current solution stays where it is
        with self.rival(lambda: tree.commit(str(self.project("rival3", 5.0)), workspace=self.ws, branch="z",
                                            parents=[base["node_id"]], message="rival")):
            named = self.commit("named", 4.5, branch="z", parents=[base["node_id"]])
        self.assertEqual((named["solution"], named["renamed_from"]), ("z-2", "z"))
        self.assertEqual(ds.read_current(self.ws)["solution"], "next")

    def test_a_bound_variant_is_never_renamed(self):
        design = "d-aaaaaaaaaaaa"
        os.environ[ds.DESIGN_ENV], os.environ[ds.WORKSPACE_ENV], os.environ[ds.VARIANT_ENV] = design, str(self.ws), "v1"
        rival = self.project("rival", 7.0)
        race = self.rival(lambda: tree.commit(str(rival), message="rival")["node_id"])
        with race:
            error = self.refused("REF_CHANGED", tree.commit, str(self.project("mine", 8.0)), workspace=None)
        self.assertIn("retry", str(error))
        retried = tree.commit(str(self.project("mine", 8.0)), message="mine")
        self.assertEqual((retried["solution"], retried["parents"]), ("v1", race.nodes))
        self.assertEqual(sorted(p.name for p in (ds.design_dir(self.ws, design) / "solutions").iterdir()), ["v1.json"])

    def test_marks_of_a_commit(self):
        plain = self.commit("plain", 12.5)
        self.assertEqual((plain["milestone"], plain["marks"]), (True, ["milestone"]))
        self.assertFalse((self.tree_root() / "marks.jsonl").exists(), "a commit on purpose needs no mark record")
        quiet = self.commit("quiet", 11.0, mark=False)
        self.assertEqual((quiet["milestone"], quiet["marks"]), (False, []))
        delivered = self.commit("delivered", 10.0, marks=["delivery"])
        self.assertEqual(delivered["marks"], ["milestone", "delivery"])
        lines = [json.loads(line) for line in (self.tree_root() / "marks.jsonl").read_text().splitlines()]
        self.assertEqual([(line["node"], line["mark"], line["on"], line["message"]) for line in lines],
                         [(quiet["node_id"], "milestone", False, None),
                          (delivered["node_id"], "delivery", True, "delivered")])
        # repeating a commit keeps what the node is: --no-mark does not withdraw a milestone that was one before
        self.assertEqual(self.commit("delivered", 10.0, mark=False)["marks"], ["milestone", "delivery"])
        self.assertEqual(self.commit("delivered", 10.0, marks=["delivery"])["created"], False)
        self.assertEqual(len((self.tree_root() / "marks.jsonl").read_text().splitlines()), 2)
        code, out, err = self.cli("commit", self.project("cli", 9.0), "-m", "cli", "--no-mark", "--mark", "delivery")
        self.assertEqual((code, out["marks"]), (0, ["delivery"]), err)
        code, out, err = self.cli("commit", self.project("cli2", 8.0), "-m", "cli2", "--solution", "other")
        self.assertEqual((code, out["solution"]), (0, "other"), "--solution is --branch")
        self.refused("ARGUMENTS_INVALID", tree.commit, str(self.project("x", 7.0)), marks=["starred"])
        self.refused("ARGUMENTS_INVALID", tree.commit, str(self.project("x", 7.0)), mark=False, marks=["milestone"])

    def test_an_automatic_commit_is_recorded_as_one_and_marks_nothing(self):
        self.commit("base", 12.5)
        auto = self.commit("run", 11.0, auto=True, kind="run")
        self.assertEqual((auto["milestone"], auto["marks"], auto["label"]), (False, [], f"s1{DOT}2"))
        store = st.open_tree(self.ws)
        (record,) = store.read_provenance()[auto["node_id"]]
        self.assertEqual((record["auto"], record["kind"], record["branch"]), (True, "run", "s1"))
        self.assertNotIn("auto", store.read_provenance()[tree.resolve("s1~1", workspace=self.ws)][0])
        self.assertFalse(store.marks_path.exists())
        study = self.commit("study", 10.0, auto=True, kind="study")
        self.assertEqual(store.read_provenance()[study["node_id"]][0]["kind"], "study")
        # the same content committed on purpose afterwards is a milestone; the node is the same
        again = self.commit("study", 10.0)
        self.assertEqual((again["node_id"], again["created"], again["milestone"]), (study["node_id"], False, True))
        self.assertEqual([r.get("auto") for r in store.read_provenance()[study["node_id"]]], [True, None])
        # withdrawn, then committed on purpose again: marked again
        api.mark(study["node_id"], "milestone", on=False, workspace=self.ws)
        self.assertEqual(self.commit("study", 10.0)["milestone"], True)
        self.assertEqual(self.commit("study", 10.0, auto=True, kind="run")["milestone"], True, "it stays one")
        self.refused("ARGUMENTS_INVALID", tree.commit, str(self.project("x", 7.0)), kind="run")
        self.refused("ARGUMENTS_INVALID", tree.commit, str(self.project("x", 7.0)), auto=True, kind="sweep")
        self.refused("ARGUMENTS_INVALID", tree.commit, str(self.project("x", 7.0)), auto=True, marks=["delivery"])
        document = tree.status(workspace=self.ws)
        self.assertEqual((document["counts"]["nodes"], document["counts"]["milestones"]), (3, 2))

    def test_a_commit_on_purpose_takes_over_the_node_a_run_left(self):
        """One state, one node: the node an automatic commit made is marked by the commit somebody makes of the same
        state, not recorded a second time; an automatic commit of an unchanged state adds nothing."""
        self.commit("base", 12.5)
        project = self.project("edit", 11.0)
        facts = tf.project_facts(project)
        measured = tf.metrics_file(self.tmp / "m.json", facts["hash"], [{"id": "spot", "value": 0.02, "unit": "mm"}])
        ran = tree.commit(str(project), workspace=self.ws, auto=True, kind="run", message="run 3", metrics=measured)
        self.assertEqual((ran["created"], ran["milestone"], ran["label"]), (True, False, f"s1{DOT}2"))
        events = len(sol.read_journal(st.open_tree(self.ws)))
        kept = tree.commit(str(project), workspace=self.ws, message="accepted: 11 mm aperture")
        self.assertEqual((kept["node_id"], kept["created"], kept["ref_updated"], kept["adopted"], kept["milestone"],
                          kept["label"], kept["metrics"]),
                         (ran["node_id"], False, False, True, True, f"s1{DOT}2", 1),
                         "no metrics offered: the node the run left, with the run's metrics, is the one marked")
        store = st.open_tree(self.ws)
        self.assertEqual(len(sol.read_journal(store)), events, "no event: nothing moved")
        self.assertEqual([r.get("auto") for r in store.read_provenance()[ran["node_id"]]], [True, None])
        (line,) = [json.loads(text) for text in store.marks_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual((line["node"], line["mark"], line["on"], line["message"]),
                         (ran["node_id"], "milestone", True, "accepted: 11 mm aperture"))
        (s1,) = tree.status(workspace=self.ws)["solutions"]
        self.assertEqual((s1["nodes"], s1["milestones"][0]["message"], s1["milestones"][0]["node_id"]),
                         (2, "accepted: 11 mm aperture", ran["node_id"]))
        # the same again changes nothing; a node somebody committed is not taken over: another message, another node
        again = tree.commit(str(project), workspace=self.ws, message="accepted: 11 mm aperture", metrics=measured)
        self.assertEqual((again["node_id"], again["created"]), (ran["node_id"], False))
        self.assertEqual(len(store.marks_path.read_text(encoding="utf-8").splitlines()), 1)
        other = tree.commit(str(project), workspace=self.ws, message="second thoughts", metrics=measured)
        self.assertEqual((other["created"], other["parents"], other["changes"]), (True, [ran["node_id"]], 0))
        self.assertNotIn("adopted", other)
        # a run that changed nothing adds no node, whatever it calls itself
        rerun = tree.commit(str(project), workspace=self.ws, auto=True, kind="run", message="run 4", metrics=measured)
        self.assertEqual((rerun["node_id"], rerun["created"], rerun["milestone"]), (other["node_id"], False, True))
        self.assertNotIn("adopted", rerun)
        # other metrics are another state: a new node, for a run and for a person
        remeasured = tf.metrics_file(self.tmp / "m2.json", facts["hash"], [{"id": "spot", "value": 0.01, "unit": "mm"}])
        newer = tree.commit(str(project), workspace=self.ws, auto=True, kind="run", message="run 5", metrics=remeasured)
        self.assertEqual((newer["created"], newer["parents"]), (True, [other["node_id"]]))
        different = tree.commit(str(project), workspace=self.ws, message="with the first metrics", metrics=measured)
        self.assertEqual((different["created"], different["parents"]), (True, [newer["node_id"]]))
        # --no-mark on a run's node: taken over without making it a milestone
        quiet_project = self.project("quiet", 10.0)
        quiet_run = tree.commit(str(quiet_project), workspace=self.ws, auto=True, kind="run", message="run 6")
        quiet = tree.commit(str(quiet_project), workspace=self.ws, message="just recorded", mark=False)
        self.assertEqual((quiet["node_id"], quiet["adopted"], quiet["milestone"]), (quiet_run["node_id"], True, False))

    def test_head_names_an_existing_solution(self):
        # a tree of an earlier kit whose HEAD names 'main', which was never committed (finding F6)
        tf.make_store(self.ws)
        first = self.commit("a1", 12.5, requirement=None, branch="catalog")
        self.assertEqual(tf.read_head(self.ws), "ref: refs/heads/catalog\n")
        events = tf.check_consistent(self.ws)
        self.assertEqual([(e["type"], e.get("old"), e.get("new")) for e in events],
                         [("commit", None, first["node_id"]),
                          ("head", "ref: refs/heads/main", "ref: refs/heads/catalog")])
        self.commit("b1", 11.0, branch="asphere", parents=[])
        self.assertEqual(tf.read_head(self.ws), "ref: refs/heads/catalog\n", "an existing solution: left alone")
        self.assertEqual(len(tf.check_consistent(self.ws)), 3)

    def test_an_earlier_kits_main_is_kept(self):
        tf.make_store(self.ws)
        made = self.commit("m1", 12.5, requirement=None)
        self.assertEqual((made["solution"], tf.read_head(self.ws)), ("main", "ref: refs/heads/main\n"))
        self.assertEqual([e["type"] for e in tf.check_consistent(self.ws)], ["commit"])

    def test_a_tree_gets_its_head_with_its_first_node(self):
        store = st.open_store(self.ws, create=True, design=None)
        self.assertFalse(store.head_path.exists(), "a new tree has no HEAD (and no main)")
        self.assertEqual(store.head(), (None, None))
        self.assertEqual(tree.log(workspace=self.ws, requirement=None)["nodes"], [])
        made = self.commit("n1", 12.5, requirement=None)
        self.assertEqual((made["solution"], tf.read_head(self.ws)), ("s1", "ref: refs/heads/s1\n"))
        self.assertEqual([e["type"] for e in tf.check_consistent(self.ws)], ["commit"], "written without an event")
        # a commit stopped between its ref write and the HEAD: the next commit writes it
        store.head_path.unlink()
        self.commit("n2", 11.0)
        self.assertEqual(tf.read_head(self.ws), "ref: refs/heads/s1\n")
        # several solutions and no HEAD: a commit must say which
        self.commit("o1", 10.0, branch="other", parents=[])
        store.head_path.unlink()
        error = self.refused("SOLUTION_REQUIRED", tree.commit, str(self.project("x", 9.0)))
        self.assertEqual(error.details["solutions"], ["other", "s1"])
        self.assertIn("--branch", str(error))

    def test_an_unregistered_solution_is_registered_by_its_next_commit(self):
        os.environ["DSH_SESSION_ID"] = "ses_then"
        base = self.commit("base", 12.5, requirement=None, branch="main")
        fork = self.commit("f1", 11.0, branch="fork", parents=[base["node_id"]])
        root = self.tree_root()
        shutil.rmtree(root / "solutions")  # as an earlier kit left it
        tree.set_ref("moved", fork["node_id"], expect="none", workspace=self.ws)
        before = files_of(self.ws)
        self.assertEqual([s["registered"] for s in tree.solution_list(workspace=self.ws)["solutions"]],
                         [False, False, False])
        self.assertEqual(files_of(self.ws), before)
        os.environ["DSH_SESSION_ID"] = "ses_now"
        self.commit("f2", 10.0, branch="fork")
        self.assertEqual(sorted(p.name for p in (root / "solutions").iterdir()), ["fork.json"],
                         "only the solution committed to")
        record = self.record("fork")
        first_at = st.open_tree(self.ws).read_provenance()[fork["node_id"]][0]["at"]
        self.assertEqual((record["from"], record["origin"], record["created_by"], record["created_at"]),
                         ({"node": base["node_id"]}, "commit", {"session": "ses_then"}, first_at))
        moved = self.commit("m1", 9.0, branch="moved")
        self.assertEqual(moved["parents"], [fork["node_id"]])
        self.assertEqual(self.record("moved")["from"], {"node": fork["node_id"]})
        self.assertEqual([(s["name"], s["registered"]) for s in tree.solution_list(workspace=self.ws)["solutions"]],
                         [("main", False), ("fork", True), ("moved", True)])
        self.assertIs(tree.verify(workspace=self.ws)["ok"], True)


if __name__ == "__main__":
    unittest.main()
