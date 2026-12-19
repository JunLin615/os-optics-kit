"""Crash injection at every crash point of the design-tree store (#137 spec section 5), then reopen from a new process.

A child process runs one operation with ``OS_OPTICS_KIT_TREE_CRASH_AT=<point>`` and must die there with exit 86
(``os._exit``). A second, new process then reads the store (``read_events``, ``resolve``) and takes the lock once
(``gc --dry-run``: every lock acquisition recovers first). The test process finally checks the consistent view:
every ref resolves to a valid node whose closure exists and verifies, event seqs are gap-free 1..N with no partial
last line, ``tmp/intent.json`` was consumed, and the interrupted change is either fully visible with exactly one
event or absent.

Engine-free cases drive ``set_ref`` and ``gc`` on synthetic nodes (ref transaction and gc points); Engine cases drive
``node commit`` (every publication point and the ref transaction points, rotation included). The direct-retry cases
repeat the crashed commit at once, with no reader or gc in between: the retry itself must recover the pending
transaction (one event, no intent left).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import unittest

from tests import tree_fixtures as tf
from tests.workflow_fixtures import requires_engine

tree = tf.wide  # the workspace-wide tree, by name (tree_fixtures module docstring); the children find it by its nodes


PUBLICATION_POINTS = ("after-publish-artifacts", "after-publish-object", "after-publish-node")
TRANSACTION_POINTS = ("after-intent", "after-ref", "mid-event", "after-event", "after-rotate")
#: the change is visible after recovery (the ref was written before the crash)
VISIBLE = {"after-ref", "mid-event", "after-event", "after-rotate"}
ROLLED_FORWARD = {"after-ref", "mid-event", "after-rotate"}

SET_REF_CHILD = """import sys
from os_optics_kit import tree
workspace, branch, node, expect = sys.argv[1:5]
tree.set_ref(branch, node, expect=None if expect == "-" else expect, workspace=workspace)
print("finished")
"""

GC_CHILD = """import json, sys
from os_optics_kit import tree
print(json.dumps(tree.gc(grace_s=float(sys.argv[2]), workspace=sys.argv[1])))
"""

#: the reopening process: read first (no lock), then take the lock once
REOPEN_CHILD = """import json, sys
from os_optics_kit import tree
workspace, branch = sys.argv[1:3]
seen = {"read_seqs": [e["seq"] for e in tree.read_events(workspace=workspace)]}
seen["resolved_before"] = tree.resolve(branch, workspace=workspace)
seen["gc"] = tree.gc(dry_run=True, workspace=workspace)
seen["resolved_after"] = tree.resolve(branch, workspace=workspace)
print(json.dumps(seen))
"""


class CrashCase(unittest.TestCase):
    def setUp(self):
        self._scratch = tf.Scratch()
        self.tmp = self._scratch.__enter__()
        self.addCleanup(self._scratch.__exit__, None, None, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        for key in (tf.ROTATE_ENV, tf.CRASH_ENV, "SOURCE_DATE_EPOCH"):
            self.addCleanup(os.environ.pop, key, None)
            os.environ.pop(key, None)

    def crashed(self, done, point):
        self.assertEqual(done.returncode, tf.CRASH_EXIT,
                         f"crash point {point} was not reached (exit {done.returncode}): {done.stderr[-2000:]}")
        self.assertNotIn("finished", done.stdout)

    def reopen(self, branch) -> dict:
        done = tf.run_python(REOPEN_CHILD, self.ws, branch)
        self.assertEqual(done.returncode, 0, done.stderr)
        seen = json.loads(done.stdout)
        reads = seen["read_seqs"]
        self.assertEqual(reads, list(range(1, len(reads) + 1)), "a reader before recovery sees gap-free seqs")
        return seen

    def assert_outcome(self, point, branch, old, new, events_before, seen):
        events = tf.check_consistent(self.ws)
        head = tf.read_ref(self.ws, branch)
        about_new = [e for e in tf.ref_events(events) if e.get("new") == new and e.get("branch") == branch
                     and e["seq"] > len(events_before)]
        if point in VISIBLE:
            self.assertEqual(head, new, f"{point}: the ref was written, the change stays visible")
            self.assertEqual(len(about_new), 1, f"{point}: exactly one event for the visible change: {about_new}")
            self.assertEqual(len(events), len(events_before) + 1)
        else:
            self.assertEqual(head, old, f"{point}: the change is absent")
            self.assertEqual(about_new, [])
            self.assertEqual(len(events), len(events_before))
        self.assertEqual(events[: len(events_before)], events_before, "earlier events are untouched")
        recovered = seen["gc"].get("recovered") or {}
        if point in ROLLED_FORWARD:
            self.assertEqual(recovered, {"rolled_forward": len(events_before) + 1}, seen["gc"])
        elif point == "after-intent":
            self.assertEqual(recovered, {"rolled_back": len(events_before) + 1}, seen["gc"])
        elif point == "after-event":
            self.assertNotIn("rolled_forward", recovered)
        self.assertEqual(seen["resolved_after"], head)
        return events


# --------------------------------------------------------------------------------------------- engine-free

class RefTransactionCrashTests(CrashCase):
    """``set_ref`` on synthetic nodes, crashed at every ref-transaction point."""

    def setUp(self):
        super().setUp()
        self.syn = tf.Synthetic(self.ws)
        self.a, self.b = self.syn.chain(2)
        tree.set_ref("main", self.a, workspace=self.ws)
        tree.set_ref("side", self.b, workspace=self.ws)

    def check_point(self, point):
        events_before = tf.check_consistent(self.ws)
        env = {tf.CRASH_ENV: point}
        if point == "after-rotate":
            env[tf.ROTATE_ENV] = "1"
        done = tf.run_python(SET_REF_CHILD, self.ws, "main", self.b, self.a, env=env)
        self.crashed(done, point)
        root = tf.store_dir(self.ws)
        if point == "mid-event":
            data = (root / "events.jsonl").read_bytes()
            self.assertFalse(data.endswith(b"\n"), "mid-event leaves half a line")
        if point == "after-rotate":
            self.assertFalse((root / "events.jsonl").exists(), "the crash came after the rename, before the append")
            self.assertTrue((root / "events" / f"{1:020d}.jsonl").is_file())
        if point != "after-intent":
            self.assertEqual(tf.read_ref(self.ws, "main"), self.b)
        self.assertTrue((root / "tmp" / "intent.json").is_file(), "the crash left the intent")
        seen = self.reopen("main")
        self.assert_outcome(point, "main", self.a, self.b, events_before, seen)
        c = self.syn.node("c", [self.b])
        tree.set_ref("main", c, workspace=self.ws)  # the store goes on: the next seq follows without a gap
        events = tf.check_consistent(self.ws)
        self.assertEqual(events[-1]["new"], c)

    def test_after_intent(self):
        self.check_point("after-intent")

    def test_after_ref(self):
        self.check_point("after-ref")

    def test_mid_event(self):
        self.check_point("mid-event")

    def test_after_event(self):
        self.check_point("after-event")

    def test_after_rotate(self):
        self.check_point("after-rotate")

    def test_crash_after_rotate_then_rotate_again(self):
        self.check_point("after-rotate")
        os.environ[tf.ROTATE_ENV] = "1"
        for node in (self.a, self.b, self.a):
            tree.set_ref("side", node, workspace=self.ws)
        os.environ.pop(tf.ROTATE_ENV)
        events = tf.check_consistent(self.ws)
        self.assertEqual([e["seq"] for e in tree.read_events(workspace=self.ws)], list(range(1, len(events) + 1)))
        segments = sorted((tf.store_dir(self.ws) / "events").glob("*.jsonl"))
        self.assertGreaterEqual(len(segments), 3)

    def test_gc_after_nodes(self):
        orphan_obj = self.syn.object("orphan")
        orphan_art = self.syn.artifact(b"orphan evidence\n")
        orphan = self.syn.node("orphan", [self.b], project=orphan_obj, artifacts=[orphan_art])
        orphan_child = self.syn.node("orphan-child", [orphan])
        tf.age_store(self.ws)
        events_before = tf.check_consistent(self.ws)
        done = tf.run_python(GC_CHILD, self.ws, "0", env={tf.CRASH_ENV: "gc-after-nodes"})
        self.crashed(done, "gc-after-nodes")
        self.assertFalse(tf.node_path(self.ws, orphan).exists(), "nodes go first")
        self.assertFalse(tf.node_path(self.ws, orphan_child).exists())
        self.assertEqual(tf.check_consistent(self.ws), events_before, "refs' closures intact, no gc event yet")
        done = tf.run_python(GC_CHILD, self.ws, "0")
        self.assertEqual(done.returncode, 0, done.stderr)
        result = json.loads(done.stdout)
        self.assertEqual((result["removed"]["objects"], result["removed"]["artifacts"]), (2, 1), result)
        self.assertFalse(tf.object_path(self.ws, orphan_obj["hash"]).exists())
        self.assertFalse(tf.artifact_path(self.ws, orphan_art["sha256"], "txt").exists())
        events = tf.check_consistent(self.ws)
        self.assertEqual(events[-1]["type"], "gc")


# --------------------------------------------------------------------------------------------- engine

COMMIT_POINTS = PUBLICATION_POINTS + TRANSACTION_POINTS


@requires_engine
class CommitCrashTests(CrashCase):
    """``node commit`` crashed at every publication and ref-transaction point."""

    def setUp(self):
        super().setUp()
        base = tf.write_json(self.tmp / "base.json", tf.radius_project())
        self.root = tree.commit(str(base), message="base", workspace=self.ws, branch="main")["node_id"]
        self.edited = tf.write_json(self.tmp / "edited.json", tf.radius_project(9.5))
        self.notes = self.tmp / "notes.txt"
        self.notes.write_bytes(b"candidate notes\n")
        self.facts = tf.project_facts(self.edited)

    def check_point(self, point):
        events_before = tf.check_consistent(self.ws)
        nodes_before = {p.stem for p in (tf.store_dir(self.ws) / "nodes").glob("*.json")}
        env = {tf.CRASH_ENV: point}
        if point == "after-rotate":
            env[tf.ROTATE_ENV] = "1"
        done = tf.run_node_raw("commit", self.edited, "-m", "edited", "--artifact", f"notes={self.notes}",
                               workspace=self.ws, env=env)
        self.crashed(done, point)
        root = tf.store_dir(self.ws)
        object_file = tf.object_path(self.ws, self.facts["hash"])
        notes_file = tf.artifact_path(self.ws, tf.sha256(self.notes.read_bytes()), "txt")
        # Publication order (section 4 step 7): resources/evidence/artifacts, object, node.
        self.assertTrue(notes_file.is_file(), f"{point}: artifacts are published first")
        if point != "after-publish-artifacts":
            self.assertTrue(object_file.is_file(), f"{point}: the object is published before the node")
        new_nodes = {p.stem for p in (root / "nodes").glob("*.json")} - nodes_before
        if point in PUBLICATION_POINTS[:2]:
            self.assertEqual(new_nodes, set(), f"{point}: no node yet")
        else:
            self.assertEqual(len(new_nodes), 1, f"{point}: the node is published before the ref transaction")
        seen = self.reopen("main")
        new = next(iter(new_nodes)) if new_nodes else None
        if point in VISIBLE:
            self.assertEqual(seen["resolved_before"], new, "the ref write made the commit visible")
        else:
            self.assertEqual(seen["resolved_before"], self.root)
        self.assert_outcome(point, "main", self.root, new, events_before, seen)
        code, out, err = tf.run_node("commit", self.edited, "-m", "edited", "--artifact", f"notes={self.notes}",
                                     workspace=self.ws)
        self.assertEqual(code, 0, err)
        if new is not None:
            self.assertEqual(out["node_id"], new, "the retried commit is the same node")
        events = tf.check_consistent(self.ws)
        commits = [e for e in events if e["type"] == "commit" and e["node_id"] == out["node_id"]]
        self.assertEqual(len(commits), 1, commits)
        self.assertEqual(tf.read_ref(self.ws, "main"), out["node_id"])
        self.assertIs(tree.show("main", workspace=self.ws)["verification"]["ok"], True)

    def test_after_publish_object(self):
        self.check_point("after-publish-object")

    def test_after_publish_artifacts(self):
        self.check_point("after-publish-artifacts")

    def test_after_publish_node(self):
        self.check_point("after-publish-node")

    def test_after_intent(self):
        self.check_point("after-intent")

    def test_after_ref(self):
        self.check_point("after-ref")

    def test_mid_event(self):
        self.check_point("mid-event")

    def test_after_event(self):
        self.check_point("after-event")

    def test_after_rotate(self):
        self.check_point("after-rotate")

    def check_direct_retry(self, point, *parent_args):
        """Crash a commit at ``point``, then retry the identical commit at once (no reader, no gc, no other write in
        between): the retry itself recovers the pending transaction, so the commit ends visible with exactly one
        event, no intent left and gap-free seqs."""
        events_before = tf.check_consistent(self.ws)
        nodes_before = {p.stem for p in (tf.store_dir(self.ws) / "nodes").glob("*.json")}
        args = ("commit", self.edited, "-m", "edited", "--artifact", f"notes={self.notes}", *parent_args)
        env = {tf.CRASH_ENV: point}
        if point == "after-rotate":
            env[tf.ROTATE_ENV] = "1"
        self.crashed(tf.run_node_raw(*args, workspace=self.ws, env=env), point)
        intent = tf.store_dir(self.ws) / "tmp" / "intent.json"
        self.assertTrue(intent.is_file(), f"{point}: the crash left the intent")
        (new,) = {p.stem for p in (tf.store_dir(self.ws) / "nodes").glob("*.json")} - nodes_before
        code, out, err = tf.run_node(*args, workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(out["node_id"], new, "the retry is the crashed commit's node")
        self.assertFalse(intent.exists(), f"{point}: the retry consumed the intent")
        seq = len(events_before) + 1
        if point in ROLLED_FORWARD:
            self.assertEqual(out.get("recovered"), {"rolled_forward": seq}, out)
            self.assertEqual((out["ref_updated"], out["seq"]), (False, None), out)
        elif point == "after-intent":  # rolled back, then this retry moves the branch with the freed seq
            self.assertEqual(out.get("recovered"), {"rolled_back": seq}, out)
            self.assertEqual((out["ref_updated"], out["seq"]), (True, seq), out)
        else:  # after-event: complete but for the intent, which is dropped
            self.assertNotIn("rolled_forward", out.get("recovered") or {}, out)
        events = tf.check_consistent(self.ws)
        self.assertEqual(events[: len(events_before)], events_before)
        self.assertEqual(len(events), len(events_before) + 1, events)
        commits = [e for e in events if e["type"] == "commit" and e["node_id"] == new]
        self.assertEqual(len(commits), 1, commits)
        self.assertEqual((commits[0]["seq"], commits[0]["old"], commits[0]["new"]), (seq, self.root, new))
        self.assertEqual(tf.read_ref(self.ws, "main"), new)
        self.assertIs(tree.show("main", workspace=self.ws)["verification"]["ok"], True)
        code, again, err = tf.run_node(*args, workspace=self.ws)  # a further repeat changes nothing
        self.assertEqual((code, again["node_id"], again["seq"], again.get("recovered")), (0, new, None, None), err)
        self.assertEqual(tf.check_consistent(self.ws), events)

    def test_direct_retry_after_ref(self):
        """Reviewed head: the retry returned COMPLETED with seq null, the intent stayed and the event was missing."""
        self.check_direct_retry("after-ref")

    def test_direct_retry_after_ref_explicit_parent(self):
        self.check_direct_retry("after-ref", "--parent", self.root)

    def test_direct_retry_mid_event(self):
        self.check_direct_retry("mid-event")

    def test_direct_retry_after_rotate(self):
        self.check_direct_retry("after-rotate")

    def test_direct_retry_after_intent(self):
        self.check_direct_retry("after-intent")

    def test_direct_retry_after_event(self):
        self.check_direct_retry("after-event")

    def test_checkout_head_crash_between_ref_and_event(self):
        events_before = tf.check_consistent(self.ws)
        done = tf.run_node_raw("checkout", self.root, "--out", self.tmp / "co.json", workspace=self.ws,
                               env={tf.CRASH_ENV: "after-ref"})
        self.crashed(done, "after-ref")
        self.assertEqual(tf.read_head(self.ws), f"{self.root}\n")
        seen = self.reopen("main")
        self.assertEqual(seen["gc"].get("recovered"), {"rolled_forward": len(events_before) + 1}, seen["gc"])
        events = tf.check_consistent(self.ws)
        self.assertEqual((events[-1]["type"], events[-1]["old"], events[-1]["new"], events[-1]["node_id"]),
                         ("head", "ref: refs/heads/main", self.root, self.root))

    def test_gc_after_nodes_keeps_every_closure(self):
        side = tree.commit(str(self.edited), branch="side", workspace=self.ws)["node_id"]
        # committed without a milestone (a milestone is never collected): gc takes it once nothing reaches it
        dropped = tree.commit(str(tf.write_json(self.tmp / "d.json", tf.radius_project(4.0))), branch="side",
                              workspace=self.ws, mark=False)
        tree.set_ref("side", side, workspace=self.ws)
        done = tf.run_node_raw("gc", "--grace", "0", workspace=self.ws, env={tf.CRASH_ENV: "gc-after-nodes"})
        self.crashed(done, "gc-after-nodes")
        self.assertFalse(tf.node_path(self.ws, dropped["node_id"]).exists())
        self.assertTrue(tf.object_path(self.ws, dropped["project_hash"]).exists(), "objects go after nodes")
        tf.check_consistent(self.ws)
        for ref in ("main", "side"):
            self.assertIs(tree.show(ref, workspace=self.ws)["verification"]["ok"], True)
        code, out, err = tf.run_node("gc", "--grace", "0", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertFalse(tf.object_path(self.ws, dropped["project_hash"]).exists())
        tf.check_consistent(self.ws)
        tree.checkout("side", Path(self.tmp / "side.json"), workspace=self.ws)


if __name__ == "__main__":
    unittest.main()
