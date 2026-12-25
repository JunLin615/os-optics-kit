"""Design-tree store behaviour without the Engine (#137 spec sections 1, 2, 5, 6 and 8).

Every test builds its store by hand from the published layout (``tests/tree_fixtures.py``: VERSION, refs/HEAD,
synthetic nodes whose ``node_id`` is the canonical digest of their ``identity``), then drives the public API
(``os_optics_kit.tree``) or the ``node`` CLI and reads the files back: lock busy/unavailable, immutable publication
(no-clobber, freshen, repair), ref/HEAD validation and resolution, branch-name rules, the event envelope, sequence,
rotation, partial and unknown lines, intent recovery and gc. Nothing here imports ``os_optics``.
"""

from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests import tree_fixtures as tf

from os_optics_kit import tree
from os_optics_kit.tree import store as tree_store

from os_optics_kit import workflow_common as wc


def code_of(caught) -> str:
    return caught.exception.code


def ref_event(seq, branch, old, new, t="2026-12-11T00:00:00Z"):
    return {"schema": tf.EVENT_SCHEMA, "v": 1, "seq": seq, "t": t, "type": "ref", "branch": branch, "old": old,
            "new": new, "node_id": new}


def append_line(workspace, text: str):
    with open(tf.store_dir(workspace) / "events.jsonl", "ab") as handle:
        handle.write(text.encode("utf-8"))


class StoreCase(unittest.TestCase):
    def setUp(self):
        self._scratch = tf.Scratch()
        self.ws = self._scratch.__enter__()
        self.addCleanup(self._scratch.__exit__, None, None, None)
        self.syn = tf.Synthetic(self.ws)
        for key in (tf.ROTATE_ENV, tf.CRASH_ENV, "SOURCE_DATE_EPOCH"):
            self.addCleanup(os.environ.pop, key, None)
            os.environ.pop(key, None)

    def refuse(self, code, call, *args, **kwargs) -> dict:
        with self.assertRaises(wc.WorkflowError) as caught:
            call(*args, **kwargs)
        self.assertEqual(code_of(caught), code, caught.exception.as_dict())
        return caught.exception.as_dict()

    def events(self, **kwargs):
        return tree.read_events(workspace=self.ws, **kwargs)


# --------------------------------------------------------------------------------------------- open / version

class OpenTests(StoreCase):
    def test_public_surface(self):
        for name in ("commit", "checkout", "diff", "log", "show", "resolve", "set_ref", "gc", "verify", "read_events",
                     "schema", "open_store", "TreeStore"):
            self.assertTrue(hasattr(tree, name), name)
        self.assertEqual((tree.STORE_DIR, tree.SCHEMA_VERSION, tree.ROTATE_BYTES), (".os-optics", 1, 8 * 1024 * 1024))

    def test_store_module_imports_no_engine(self):
        done = subprocess.run([sys.executable, "-c", (
            "import sys; import os_optics_kit.tree, os_optics_kit.tree.store, os_optics_kit.tree.api; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] == 'os_optics'))")], capture_output=True,
            text=True, timeout=120, env=tf.child_env(), cwd=str(tf.ROOT))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "[]")

    def test_missing_store_is_tree_not_found(self):
        with tf.Scratch() as empty:
            self.refuse("TREE_NOT_FOUND", tree.resolve, "HEAD", workspace=empty)
            self.refuse("TREE_NOT_FOUND", tree.gc, dry_run=True, workspace=empty)
            self.refuse("TREE_NOT_FOUND", tree.log, workspace=empty)
            self.assertFalse((empty / tf.STORE).exists(), "a read command created a store")

    def test_unsupported_version(self):
        (self.syn.root / "VERSION").write_bytes(b'{"schema":"os-optics-kit.tree","schema_version":2}\n')
        error = self.refuse("TREE_VERSION_UNSUPPORTED", tree.resolve, "HEAD", workspace=self.ws)
        self.assertEqual(error.get("found"), 2, error)
        self.assertIn(error.get("supported"), (1, [1]), error)  # the spec names the detail, not its shape

    def test_wrong_schema_name_is_refused(self):
        (self.syn.root / "VERSION").write_bytes(b'{"schema":"something.else","schema_version":1}\n')
        with self.assertRaises(wc.WorkflowError) as caught:
            tree.resolve("HEAD", workspace=self.ws)
        self.assertIn(code_of(caught), {"TREE_VERSION_UNSUPPORTED", "TREE_OBJECT_CORRUPT"})

    def test_workspace_is_the_nearest_ancestor_holding_a_store(self):
        node = self.syn.node("root")
        tf.write_ref(self.ws, "main", node)
        deeper = self.ws / "a" / "b"
        deeper.mkdir(parents=True)
        code, out, err = tf.run_node("log", "--all", cwd=deeper)
        self.assertEqual(code, 0, err)
        self.assertEqual([n["node_id"] for n in out["nodes"]], [node])
        with tf.Scratch() as elsewhere:
            code, out, err = tf.run_node("log", cwd=elsewhere)
            self.assertEqual(code, 4)
            self.assertEqual(tf.error_of(err)["code"], "TREE_NOT_FOUND")
            code, out, err = tf.run_node("log", "--all", workspace=self.ws, cwd=elsewhere)
            self.assertEqual(code, 0, err)


# --------------------------------------------------------------------------------------------- lock

LOCK_HOLDER = r"""import os, sys
fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR)
if sys.platform == "win32":
    import msvcrt
    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
else:
    import fcntl
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
print("locked", flush=True)
sys.stdin.readline()
"""


class LockTests(StoreCase):
    def test_lock_unavailable(self):
        """A file system that cannot lock (ENOLCK) is refused at once with the stable code."""
        from os_optics_kit import _filelock

        node = self.syn.node("root")

        def no_locks(fd):
            raise OSError(errno.ENOLCK, "No locks available")

        patches = [mock.patch.object(_filelock, "try_lock", no_locks)]
        if hasattr(tree_store, "try_lock"):
            patches.append(mock.patch.object(tree_store, "try_lock", no_locks))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        started = time.monotonic()
        error = self.refuse("TREE_LOCK_UNAVAILABLE", tree.set_ref, "main", node, workspace=self.ws)
        self.assertLess(time.monotonic() - started, 5.0, "an unavailable lock is refused at once, not waited for")
        self.assertIn("local disk", error["message"])
        self.refuse("TREE_LOCK_UNAVAILABLE", tree.gc, dry_run=True, workspace=self.ws)
        self.assertIsNone(tf.read_ref(self.ws, "main"))
        self.assertEqual(tf.raw_events(self.ws), [])

    def test_lock_busy_past_the_budget(self):
        node = self.syn.node("root")
        holder = subprocess.Popen([sys.executable, "-c", LOCK_HOLDER, str(self.syn.root / "lock")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait, 30)
        self.addCleanup(holder.stdin.close)
        self.assertEqual(holder.stdout.readline().strip(), "locked")
        patch = mock.patch.object(tree_store, "TREE_LOCK_WAIT_S", 0.3)
        patch.start()
        self.addCleanup(patch.stop)
        started = time.monotonic()
        self.refuse("TREE_LOCK_BUSY", tree.set_ref, "main", node, workspace=self.ws)
        self.assertLess(time.monotonic() - started, 10.0, "the lock budget is the module constant TREE_LOCK_WAIT_S")
        self.assertIsNone(tf.read_ref(self.ws, "main"))
        holder.stdin.write("\n")
        holder.stdin.flush()
        holder.wait(30)
        tree.set_ref("main", node, workspace=self.ws)  # released with its process
        self.assertEqual(tf.read_ref(self.ws, "main"), node)

    def test_lock_file_is_never_removed(self):
        node = self.syn.node("root")
        tree.set_ref("main", node, workspace=self.ws)
        tree.gc(grace_s=0, workspace=self.ws)
        self.assertTrue((self.syn.root / "lock").is_file())


# --------------------------------------------------------------------------------------------- publication

def _publisher(workspace):
    """The spec's ``publish(final_path, data, validate)``: a TreeStore method or a store function."""
    opened = tree.open_store(workspace=workspace)
    if hasattr(opened, "publish"):
        return opened.publish
    if hasattr(tree_store, "publish"):
        return tree_store.publish
    raise unittest.SkipTest("spec section 2 publish(final_path, data, validate) is neither a TreeStore method nor a "
                            "store function")


class PublishTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.publish = _publisher(self.ws)
        self.data = b"artifact bytes\n"
        self.digest = tf.sha256(self.data)
        self.final = tf.artifact_path(self.ws, self.digest, "txt")
        self.final.parent.mkdir(parents=True, exist_ok=True)
        self.valid = lambda data: tf.sha256(data) == self.digest

    def tmp_leftovers(self):
        return sorted(p.name for p in (self.syn.root / "tmp").iterdir())

    def test_new_publication(self):
        self.publish(self.final, self.data, self.valid)
        self.assertEqual(self.final.read_bytes(), self.data)
        self.assertEqual(self.tmp_leftovers(), [])

    def test_existing_valid_file_is_kept_and_freshened(self):
        self.final.write_bytes(self.data)
        inode = os.stat(self.final).st_ino
        tf.age(self.final, 7200)
        old = os.path.getmtime(self.final)
        result = self.publish(self.final, self.data, self.valid)
        self.assertEqual(self.final.read_bytes(), self.data)
        self.assertGreater(os.path.getmtime(self.final), old + 3600, "a reused file is freshened (os.utime)")
        if os.name != "nt":
            self.assertEqual(os.stat(self.final).st_ino, inode, "an existing valid file is not replaced")
        if isinstance(result, dict):
            self.assertFalse(result.get("repaired", False), result)
        self.assertEqual(self.tmp_leftovers(), [])

    def test_existing_corrupt_file_is_repaired(self):
        self.final.write_bytes(b"rotten\n")
        result = self.publish(self.final, self.data, self.valid)
        self.assertEqual(self.final.read_bytes(), self.data)
        if isinstance(result, dict):
            self.assertIs(result.get("repaired"), True, result)
        self.assertEqual(self.tmp_leftovers(), [])

    def test_no_hard_links_fall_back_to_replace(self):
        def no_links(src, dst):
            raise OSError(errno.EPERM, "Operation not permitted")

        with mock.patch.object(os, "link", no_links):
            self.publish(self.final, self.data, self.valid)
            self.assertEqual(self.final.read_bytes(), self.data)
            self.publish(self.final, self.data, self.valid)  # existing valid file accepted
        self.assertEqual(self.final.read_bytes(), self.data)
        self.assertEqual(self.tmp_leftovers(), [])

    def test_failure_leaves_no_temporary_file(self):
        def broken(src, dst):
            raise OSError(errno.EIO, "I/O error")

        with mock.patch.object(os, "link", broken), mock.patch.object(os, "replace", broken), \
                mock.patch.object(os, "rename", broken):
            with self.assertRaises(OSError):
                self.publish(self.final, self.data, self.valid)
        self.assertEqual(self.tmp_leftovers(), [])


# --------------------------------------------------------------------------------------------- refs, HEAD, resolution

class ResolveTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.c = self.syn.chain(3)
        tf.write_ref(self.ws, "main", self.c)

    def resolve(self, ref):
        return tree.resolve(ref, workspace=self.ws)

    def test_names_ids_prefixes_and_ancestry(self):
        self.assertEqual(self.resolve("HEAD"), self.c)
        self.assertEqual(self.resolve("main"), self.c)
        self.assertEqual(self.resolve(self.a), self.a)
        self.assertEqual(self.resolve(self.b[:6]), self.b)
        self.assertEqual(self.resolve(self.b[:12]), self.b)
        self.assertEqual(self.resolve("main~1"), self.b)
        self.assertEqual(self.resolve("main~2"), self.a)
        self.assertEqual(self.resolve("HEAD~2"), self.a)
        self.assertEqual(self.resolve(f"{self.c[:8]}~1"), self.b)
        self.assertEqual(self.resolve("main~0"), self.c)
        self.refuse("REF_NOT_FOUND", self.resolve, "main~3")
        self.refuse("REF_NOT_FOUND", self.resolve, self.b[:5])
        self.refuse("REF_NOT_FOUND", self.resolve, "nosuchbranch")
        with self.assertRaises(wc.WorkflowError) as caught:  # a well-formed id of no node
            self.resolve("0" * 64)
        self.assertIn(code_of(caught), {"REF_NOT_FOUND", "NODE_NOT_FOUND"})

    def test_unborn_head(self):
        (self.syn.root / "refs" / "HEAD").write_bytes(b"ref: refs/heads/unborn\n")
        self.refuse("REF_NOT_FOUND", self.resolve, "HEAD")

    def test_detached_head(self):
        (self.syn.root / "refs" / "HEAD").write_bytes(f"{self.a}\n".encode())
        self.assertEqual(self.resolve("HEAD"), self.a)

    def test_branch_name_wins_over_a_prefix(self):
        tf.write_ref(self.ws, self.a[:6], self.c)
        self.assertEqual(self.resolve(self.a[:6]), self.c)
        self.assertEqual(self.resolve(self.a[:7]), self.a)

    def test_ambiguous_prefix(self):
        """Two synthetic nodes whose ids share their first 6 hex digits (a birthday search over the message)."""
        project = self.syn.object("shared")

        def identity(message):
            return {"parents": [], "project": project,
                    "edit": {"message": message, "base": None, "changes": []}, "metrics": None,
                    "engine": {"version": "0.0.0", "build_id": "0.0.0+synthetic"},
                    "catalog": {"pinned_version": None, "active_version": None, "active_sha256": None},
                    "artifacts": [], "resources": []}

        seen = {}
        for i in range(2_000_000):
            message = f"y{i}"
            node_id = tf.canonical_digest(identity(message))
            if node_id[:6] in seen:
                break
            seen[node_id[:6]] = message
        else:
            self.skipTest("no 6-hex collision found")
        first = self.syn.node("same", message=seen[node_id[:6]], project=project)
        second = self.syn.node("same", message=message, project=project)
        self.assertEqual((first[:6], second), (node_id[:6], node_id))
        error = self.refuse("REF_AMBIGUOUS", self.resolve, node_id[:6])
        self.assertEqual(sorted(error.get("candidates") or []), sorted({first, second}), error)
        self.assertEqual(self.resolve(second), second)
        self.assertEqual(self.resolve(first), first)

    def test_corrupt_refs(self):
        cases = {
            "uppercase": self.c.upper() + "\n",
            "no newline": self.c,
            "CRLF": self.c + "\r\n",
            "short": self.c[:63] + "\n",
            "spaces": self.c + " \n",
        }
        for label, text in cases.items():
            with self.subTest(label):
                tf.ref_path(self.ws, "main").write_bytes(text.encode("ascii"))
                error = self.refuse("TREE_OBJECT_CORRUPT", self.resolve, "main")
                self.assertEqual(error.get("kind"), "ref", error)
                self.assertEqual(error.get("path"), ".os-optics/refs/heads/main", error)

    def test_corrupt_head(self):
        for text in ("ref: refs/heads/Main\n", "ref: refs/heads/main", "garbage\n", f"{self.c.upper()}\n",
                     "ref: refs/heads/a..b\n"):
            with self.subTest(text):
                (self.syn.root / "refs" / "HEAD").write_bytes(text.encode("ascii"))
                error = self.refuse("TREE_OBJECT_CORRUPT", self.resolve, "HEAD")
                self.assertEqual((error.get("kind"), error.get("path")), ("ref", ".os-optics/refs/HEAD"), error)

    def test_tampered_node(self):
        path = tf.node_path(self.ws, self.b)
        document = json.loads(path.read_bytes())
        document["identity"]["edit"]["message"] = "tampered"
        path.write_bytes(json.dumps(document).encode())
        error = self.refuse("TREE_OBJECT_CORRUPT", self.resolve, self.b)
        self.assertEqual((error.get("kind"), error.get("path")), ("node", f".os-optics/nodes/{self.b}.json"), error)
        self.refuse("TREE_OBJECT_CORRUPT", self.resolve, "main~1")
        path.write_bytes(b"{not json")
        self.assertEqual(self.refuse("TREE_OBJECT_CORRUPT", self.resolve, self.b).get("kind"), "node")
        document["identity"]["edit"]["message"] = "b"
        document["schema_version"] = 2
        path.write_bytes(json.dumps(document).encode())
        self.assertEqual(self.refuse("TREE_OBJECT_CORRUPT", self.resolve, self.b).get("kind"), "node")

    def test_ref_to_a_missing_node(self):
        tf.write_ref(self.ws, "gone", "ab" * 32)
        with self.assertRaises(wc.WorkflowError) as caught:
            self.resolve("gone")
        self.assertIn(code_of(caught), {"REF_NOT_FOUND", "TREE_OBJECT_MISSING", "NODE_NOT_FOUND"})


class BranchNameTests(StoreCase):
    INVALID = ["Main", "MAIN", "", "-x", ".x", "_x", "a/b", "a\\b", "a b", "a..b", "x.", "x.lock", "x.tmp", "head",
               "HEAD", "Head", "con", "prn", "aux", "nul", "com1", "com9", "lpt1", "lpt9", "con.txt", "nul.x.y",
               "a" * 64, "0123456789abcdef" * 4, "é", "a:b", "a~1", "a*"]
    VALID = ["main", "a", "0", "cand-a", "feature_1.x", "a" * 63, "abcdef", "com10", "lpt0x", "console", "headx",
             "x.lockfile", "a.b.c", "nulx"]

    def test_rules(self):
        node = self.syn.node("root")
        for name in self.INVALID:
            with self.subTest(invalid=name):
                error = self.refuse("BRANCH_NAME_INVALID", tree.set_ref, name, node, workspace=self.ws)
                if name and name.lower() != name:  # the character rule explains why only lowercase
                    self.assertIn("lowercase", error["message"].lower())
        for name in self.VALID:
            with self.subTest(valid=name):
                tree.set_ref(name, node, workspace=self.ws)
                self.assertEqual(tf.read_ref(self.ws, name), node)
                self.assertEqual(tree.resolve(name, workspace=self.ws), node)
        self.assertEqual(sorted(tf.branches(self.ws)), sorted(self.VALID))


# --------------------------------------------------------------------------------------------- set_ref

class SetRefTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.syn.chain(2)

    def test_create_move_noop_and_events(self):
        tree.set_ref("main", self.a, expect="none", workspace=self.ws)
        tree.set_ref("main", self.b, expect=self.a, workspace=self.ws)
        before = tf.raw_events(self.ws)
        tree.set_ref("main", self.b, workspace=self.ws)  # same value: no-op, no event
        tree.set_ref("main", self.b, expect=self.b, workspace=self.ws)
        self.assertEqual(tf.raw_events(self.ws), before)
        events = self.events()
        self.assertEqual([e["seq"] for e in events], [1, 2])
        for event, (old, new) in zip(events, ((None, self.a), (self.a, self.b))):
            self.assertEqual({k: event[k] for k in ("schema", "v", "type", "branch", "old", "new", "node_id")},
                             {"schema": tf.EVENT_SCHEMA, "v": 1, "type": "ref", "branch": "main", "old": old,
                              "new": new, "node_id": new})
            self.assertEqual(event["project_hash"], tree.show(new, workspace=self.ws)["identity"]["project"]["hash"])
            self.assertRegex(event["t"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(tf.raw_events(self.ws), events)
        self.assertFalse((self.syn.root / "tmp" / "intent.json").exists())

    def test_ref_by_prefix_and_ancestry(self):
        tree.set_ref("main", self.b, workspace=self.ws)
        tree.set_ref("other", "main~1", workspace=self.ws)
        self.assertEqual(tf.read_ref(self.ws, "other"), self.a)
        tree.set_ref("other", self.b[:8], expect=self.a[:8], workspace=self.ws)
        self.assertEqual(tf.read_ref(self.ws, "other"), self.b)

    def test_stale_expectation_is_ref_changed(self):
        tree.set_ref("main", self.a, workspace=self.ws)
        before = (tf.store_dir(self.ws) / "events.jsonl").read_bytes()
        error = self.refuse("REF_CHANGED", tree.set_ref, "main", self.b, expect=self.b, workspace=self.ws)
        self.assertEqual((error.get("branch"), error.get("expected"), error.get("actual")), ("main", self.b, self.a))
        error = self.refuse("REF_CHANGED", tree.set_ref, "main", self.b, expect="none", workspace=self.ws)
        self.assertEqual(error.get("actual"), self.a)
        self.refuse("REF_CHANGED", tree.set_ref, "fresh", self.b, expect=self.a, workspace=self.ws)
        self.assertEqual(tf.read_ref(self.ws, "main"), self.a)
        self.assertIsNone(tf.read_ref(self.ws, "fresh"))
        self.assertEqual((tf.store_dir(self.ws) / "events.jsonl").read_bytes(), before)

    def test_unknown_node(self):
        self.refuse("REF_NOT_FOUND", tree.set_ref, "main", "nosuch", workspace=self.ws)

    def test_cli_ref(self):
        code, out, err = tf.run_node("ref", "main", self.a, "--expect", "none", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(out["status"], "COMPLETED")
        code, out, err = tf.run_node("ref", "main", self.b, "--expect", self.b, workspace=self.ws)
        self.assertEqual(code, 4)
        error = tf.error_of(err)
        self.assertEqual((error["code"], error["expected"], error["actual"]), ("REF_CHANGED", self.b, self.a))
        self.assertIsNone(out)
        code, out, err = tf.run_node("ref", "main", self.b, "--expect", self.a, workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(tf.read_ref(self.ws, "main"), self.b)

    def test_reproducible_timestamps(self):
        os.environ["SOURCE_DATE_EPOCH"] = "86400"
        tree.set_ref("main", self.a, workspace=self.ws)
        self.assertEqual(self.events()[-1]["t"], "1970-01-02T00:00:00Z")


# --------------------------------------------------------------------------------------------- events

class EventTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.nodes = self.syn.chain(4)

    def test_partial_last_line_is_held_then_truncated(self):
        tree.set_ref("main", self.nodes[0], workspace=self.ws)
        tree.set_ref("main", self.nodes[1], workspace=self.ws)
        line = tf.canonical_json(ref_event(3, "main", self.nodes[1], self.nodes[2]))
        append_line(self.ws, line[: len(line) // 2])
        self.assertEqual([e["seq"] for e in self.events()], [1, 2], "an unfinished last line is not returned")
        tree.set_ref("main", self.nodes[3], workspace=self.ws)  # the lock's recovery truncates the cut append
        self.assertEqual([e["seq"] for e in self.events()], [1, 2, 3])
        self.assertEqual(self.events()[-1]["new"], self.nodes[3])
        tf.check_consistent(self.ws)

    def test_unknown_types_are_skipped_and_counted(self):
        tree.set_ref("main", self.nodes[0], workspace=self.ws)
        future = {"schema": tf.EVENT_SCHEMA, "v": 1, "seq": 2, "t": "2026-12-11T00:00:00Z", "type": "x-future",
                  "payload": [1, 2]}
        append_line(self.ws, tf.canonical_json(future) + "\n")
        self.assertEqual([e["seq"] for e in self.events()], [1])
        tree.set_ref("main", self.nodes[1], workspace=self.ws)
        self.assertEqual([(e["seq"], e["type"]) for e in self.events()], [(1, "ref"), (3, "ref")])
        self.assertEqual([e["seq"] for e in tf.raw_events(self.ws)], [1, 2, 3])

    def test_malformed_complete_line_is_corrupt(self):
        tree.set_ref("main", self.nodes[0], workspace=self.ws)
        append_line(self.ws, "{this is not json}\n")
        error = self.refuse("TREE_OBJECT_CORRUPT", self.events)
        self.assertEqual(error.get("kind"), "event", error)

    def test_after_seq(self):
        for node in self.nodes:
            tree.set_ref("main", node, workspace=self.ws)
        self.assertEqual([e["seq"] for e in self.events(after_seq=2)], [3, 4])
        self.assertEqual(self.events(after_seq=4), [])

    def test_rotation_continues_the_sequence(self):
        os.environ[tf.ROTATE_ENV] = "700"
        count = 0
        for round_ in range(5):
            for node in self.nodes:
                tree.set_ref("main" if round_ % 2 == 0 else "other", node, workspace=self.ws)
                count += 1
        segments = sorted((self.syn.root / "events").glob("*.jsonl"))
        self.assertGreaterEqual(len(segments), 3, "small OS_OPTICS_KIT_TREE_ROTATE_BYTES rotates the log")
        events = tf.check_consistent(self.ws)
        self.assertEqual(len(events), len(self.events()))
        for segment in segments:
            self.assertLessEqual(segment.stat().st_size, 700 + 400, segment.name)
        firsts = [int(s.stem) for s in segments]
        self.assertEqual(firsts[0], 1)
        current = tf.raw_events_of(self.syn.root / "events.jsonl")
        last_rotated = tf.raw_events_of(segments[-1])[-1]["seq"]
        self.assertEqual(current[0]["seq"], last_rotated + 1, "the successor sequence continues across rotation")
        self.assertEqual([e["seq"] for e in self.events(after_seq=3)], list(range(4, len(events) + 1)))

    def test_rotation_constant_is_read_at_call_time(self):
        tree.set_ref("main", self.nodes[0], workspace=self.ws)
        os.environ[tf.ROTATE_ENV] = "1"
        tree.set_ref("main", self.nodes[1], workspace=self.ws)
        self.assertEqual(sorted(p.name for p in (self.syn.root / "events").glob("*.jsonl")),
                         [f"{1:020d}.jsonl"])
        self.assertEqual([e["seq"] for e in tf.raw_events_of(self.syn.root / "events.jsonl")], [2])

    def test_newest_segment_continues_when_the_current_log_is_missing(self):
        os.environ[tf.ROTATE_ENV] = "1"
        tree.set_ref("main", self.nodes[0], workspace=self.ws)
        tree.set_ref("main", self.nodes[1], workspace=self.ws)  # rotates 1, appends 2
        os.replace(self.syn.root / "events.jsonl", self.syn.root / "events" / f"{2:020d}.jsonl")  # a crash's view
        os.environ.pop(tf.ROTATE_ENV)
        tree.set_ref("main", self.nodes[2], workspace=self.ws)
        self.assertEqual([e["seq"] for e in self.events()], [1, 2, 3])
        tf.check_consistent(self.ws)


# --------------------------------------------------------------------------------------------- recovery

class RecoveryTests(StoreCase):
    """``tmp/intent.json`` left by an interrupted ref transaction, resolved by the next lock acquisition."""

    def setUp(self):
        super().setUp()
        self.a, self.b = self.syn.chain(2)
        tree.set_ref("main", self.a, workspace=self.ws)  # seq 1

    def intent(self, old, new, seq=2):
        event = ref_event(seq, "main", old, new)
        intent = {"seq": seq, "ref": "refs/heads/main", "old": old, "new": new, "event": event}
        (self.syn.root / "tmp" / "intent.json").write_text(json.dumps(intent), encoding="utf-8")
        return event

    def reopen(self):
        return tree.gc(dry_run=True, workspace=self.ws)

    def test_roll_forward(self):
        event = self.intent(self.a, self.b)
        tf.write_ref(self.ws, "main", self.b)  # the ref was replaced, the event was not appended
        result = self.reopen()
        self.assertEqual(result.get("recovered"), {"rolled_forward": 2}, result)
        events = tf.check_consistent(self.ws)
        self.assertEqual(events[-1], event)
        self.assertEqual(len(events), 2)

    def test_roll_back(self):
        self.intent(self.a, self.b)
        result = self.reopen()
        self.assertEqual(result.get("recovered"), {"rolled_back": 2}, result)
        self.assertEqual(len(tf.check_consistent(self.ws)), 1)
        self.assertEqual(tf.read_ref(self.ws, "main"), self.a)
        tree.set_ref("main", self.b, workspace=self.ws)
        self.assertEqual([e["seq"] for e in self.events()], [1, 2], "a rolled-back seq stays free")

    def test_already_appended(self):
        event = self.intent(self.a, self.b)
        tf.write_ref(self.ws, "main", self.b)
        append_line(self.ws, tf.canonical_json(event) + "\n")
        self.reopen()
        self.assertEqual(len(tf.check_consistent(self.ws)), 2, "the intent's event is not appended twice")

    def test_cut_append_then_roll_forward(self):
        event = self.intent(self.a, self.b)
        tf.write_ref(self.ws, "main", self.b)
        line = tf.canonical_json(event)
        append_line(self.ws, line[:20])
        result = self.reopen()
        self.assertEqual(result.get("recovered"), {"rolled_forward": 2}, result)
        events = tf.check_consistent(self.ws)
        self.assertEqual(events[-1], event)

    def test_external_change_drops_the_intent(self):
        c = self.syn.node("c")
        self.intent(self.a, self.b)
        tf.write_ref(self.ws, "main", c)
        self.reopen()
        self.assertEqual(len(tf.check_consistent(self.ws)), 1)
        self.assertEqual(tf.read_ref(self.ws, "main"), c)

    def test_head_intent(self):
        old, new = "ref: refs/heads/main", self.b
        event = {"schema": tf.EVENT_SCHEMA, "v": 1, "seq": 2, "t": "2026-12-11T00:00:00Z", "type": "head",
                 "old": old, "new": new, "node_id": self.b}
        (self.syn.root / "tmp" / "intent.json").write_text(json.dumps(
            {"seq": 2, "ref": "refs/HEAD", "old": old, "new": new, "event": event}), encoding="utf-8")
        (self.syn.root / "refs" / "HEAD").write_bytes(f"{self.b}\n".encode())
        self.reopen()
        self.assertEqual(tf.check_consistent(self.ws)[-1], event)

    def test_every_write_runs_recovery_first(self):
        self.intent(self.a, self.b)
        tf.write_ref(self.ws, "main", self.b)
        tree.set_ref("other", self.a, workspace=self.ws)
        events = tf.check_consistent(self.ws)
        self.assertEqual([(e["seq"], e["branch"], e["new"]) for e in events],
                         [(1, "main", self.a), (2, "main", self.b), (3, "other", self.a)])


# --------------------------------------------------------------------------------------------- gc

class GcTests(StoreCase):
    def setUp(self):
        super().setUp()
        syn = self.syn
        self.shared = syn.artifact(b"shared evidence\n", role="run.record", ext="json", name="local_validation.json")
        self.kept_art = syn.artifact(b"kept\n")
        self.root_node = syn.node("root")
        self.tip = syn.node("tip", [self.root_node], artifacts=[self.kept_art, self.shared])
        self.side = syn.node("side", [self.root_node])
        self.orphan_art = syn.artifact(b"orphan evidence\n")
        self.orphan_obj = syn.object("orphan")
        self.orphan = syn.node("orphan", [self.tip], project=self.orphan_obj,
                               artifacts=[self.orphan_art, self.shared])
        tf.write_ref(self.ws, "main", self.tip)
        (self.syn.root / "refs" / "HEAD").write_bytes(f"{self.side}\n".encode())  # detached HEAD keeps side
        (self.syn.root / "tmp" / "stale.tmp").write_bytes(b"x")
        (self.syn.root / "refs" / "heads" / ".main.123-abc.tmp").write_bytes(b"x")
        tf.age_store(self.ws)
        tf.age(self.syn.root / "refs" / "heads" / ".main.123-abc.tmp", 7200)
        self.recent_obj = syn.object("recent")
        self.recent = syn.node("recent", project=self.recent_obj)  # just published by a concurrent writer

    def test_dry_run_lists_eligible_data(self):
        before = sorted(str(p.relative_to(self.ws)) for p in self.syn.root.rglob("*") if p.is_file())
        result = tree.gc(dry_run=True, workspace=self.ws)
        self.assertEqual((result["status"], result["dry_run"], result["grace_s"]), ("COMPLETED", True, 3600.0))
        eligible = result["eligible"]
        self.assertEqual(eligible["nodes"], [self.orphan])
        self.assertEqual(eligible["objects"], [self.orphan_obj["hash"]])
        self.assertEqual(eligible["artifacts"], [self.orphan_art["sha256"]])
        self.assertEqual(eligible["tmp"], 2)
        self.assertEqual(result["reachable"], {"nodes": 3, "objects": 3, "artifacts": 2})
        self.assertEqual(result["kept_recent"].get("nodes"), 1, result)
        self.assertNotIn(self.recent_obj["hash"], eligible["objects"], "a recent node's object is not eligible")
        self.assertFalse(any(result["removed"].values()), result)
        after = sorted(str(p.relative_to(self.ws)) for p in self.syn.root.rglob("*") if p.is_file())
        self.assertEqual(after, before)
        self.assertEqual(tf.raw_events(self.ws), [], "a dry run appends no event")

    def test_collect(self):
        result = tree.gc(workspace=self.ws)
        self.assertEqual(result["removed"], {"nodes": 1, "objects": 1, "artifacts": 1, "tmp": 2})
        self.assertFalse(tf.node_path(self.ws, self.orphan).exists())
        self.assertFalse(tf.object_path(self.ws, self.orphan_obj["hash"]).exists())
        self.assertFalse(tf.artifact_path(self.ws, self.orphan_art["sha256"], "txt").exists())
        self.assertTrue(tf.artifact_path(self.ws, self.shared["sha256"], "json").exists(), "shared evidence kept")
        self.assertTrue(tf.node_path(self.ws, self.recent).exists(), "recent data kept by the grace period")
        self.assertTrue(tf.object_path(self.ws, self.recent_obj["hash"]).exists())
        for node in (self.root_node, self.tip, self.side):
            tf.check_node_blobs(self.ws, node)
        events = tf.check_consistent(self.ws)
        self.assertEqual(events[-1]["type"], "gc")
        self.assertEqual(events[-1]["removed"], {"nodes": 1, "objects": 1, "artifacts": 1, "tmp": 2})
        self.assertEqual(events[-1]["grace_s"], 3600.0)
        again = tree.gc(workspace=self.ws)
        self.assertFalse(any(again["removed"].values()), again)
        self.assertEqual(len(tf.raw_events(self.ws)), 1, "nothing removed -> no gc event")

    def test_gc_uses_the_node_scan_for_pins_but_still_walks_their_closure(self):
        store = tree_store.open_store(self.ws)
        child = self.syn.node("milestone", [self.orphan])
        with store.locked():
            for node_id in (child, self.tip, "f" * 64):  # off-ref, reachable, missing
                store.append_provenance({"v": 1, "node": node_id, "branch": "main", "actor": None, "run": None,
                                         "at": "2026-12-11T00:00:00Z"})
        self.assertCountEqual(store.pinned(), [child, self.tip])
        probes = []
        pinned_paths = {store.node_path(child), store.node_path(self.tip)}
        real_stat, real_is_file = Path.stat, Path.is_file

        def stat(path, *args, **kwargs):
            if path in pinned_paths:
                probes.append(path)
            return real_stat(path, *args, **kwargs)

        def is_file(path, *args, **kwargs):
            if path in pinned_paths:
                probes.append(path)
            return real_is_file(path, *args, **kwargs)

        with mock.patch.object(Path, "stat", stat), mock.patch.object(Path, "is_file", is_file):
            result = store.gc(grace_s=0)
        self.assertEqual(probes, [], "no extra path queries per pinned node under the writer lock")
        self.assertEqual((result["pinned"], result["eligible"]["nodes"]), (1, [self.recent]))
        for node_id in (child, self.orphan):
            tf.check_node_blobs(self.ws, node_id)

    def test_gc_rechecks_mtime_before_unlink(self):
        # Both groups are old and unreachable. A writer reuses the orphan just after the blob scan.
        art = self.syn.artifact(b"unused evidence\n")
        obj = self.syn.object("unused")
        node = self.syn.node("unused", project=obj, artifacts=[art])
        unused = (tf.node_path(self.ws, node), tf.object_path(self.ws, obj["hash"]),
                  tf.artifact_path(self.ws, art["sha256"], "txt"))
        for path in unused:
            tf.age(path, 7200)
        refreshed = (tf.node_path(self.ws, self.orphan), tf.object_path(self.ws, self.orphan_obj["hash"]),
                     tf.artifact_path(self.ws, self.orphan_art["sha256"], "txt"))
        stray = tree_store.TreeStore._stray

        def refresh_after_scan(store):
            leftovers = stray(store)
            for path in refreshed:
                os.utime(path)
            return leftovers

        with mock.patch.object(tree_store.TreeStore, "_stray", refresh_after_scan):
            result = tree.gc(workspace=self.ws)
        for kind, refreshed_key, unused_key in (("nodes", self.orphan, node),
                                                 ("objects", self.orphan_obj["hash"], obj["hash"]),
                                                 ("artifacts", self.orphan_art["sha256"], art["sha256"])):
            self.assertCountEqual(result["eligible"][kind], [refreshed_key, unused_key])
        self.assertEqual(result["removed"], {"nodes": 1, "objects": 1, "artifacts": 1, "tmp": 2})
        for path in refreshed:
            self.assertTrue(path.is_file(), path)
        for path in unused:
            self.assertFalse(path.exists(), path)
        tf.check_node_blobs(self.ws, self.orphan)

    def test_grace_zero_collects_recent_unreachable_data(self):
        tree.gc(grace_s=0, workspace=self.ws)
        self.assertFalse(tf.node_path(self.ws, self.recent).exists())
        tf.check_consistent(self.ws)

    def test_grace_zero_collects_data_whose_mtime_is_a_little_ahead_of_the_clock(self):
        """On Windows a file written a moment ago may carry an mtime a little ahead of time.time() (the two clocks
        differ): with no grace it is collected all the same (this test flaked when it was not)."""
        real = time.time
        with mock.patch("time.time", lambda: real() - 1.0):
            tree.gc(grace_s=0, workspace=self.ws)
        self.assertFalse(tf.node_path(self.ws, self.recent).exists())
        tf.check_consistent(self.ws)

    def test_recent_unreachable_node_keeps_its_ancestors(self):
        """A recent node nothing references yet (a commit about to set its ref) keeps its old unreachable parent and
        the parent's data: gc must not leave it pointing at a removed parent."""
        old_obj = self.syn.object("old-parent")
        old_parent = self.syn.node("old-parent", project=old_obj)
        tf.age(tf.node_path(self.ws, old_parent), 7200)
        tf.age(tf.object_path(self.ws, old_obj["hash"]), 7200)
        child = self.syn.node("new-child", [old_parent])
        result = tree.gc(workspace=self.ws)
        self.assertNotIn(old_parent, result["eligible"]["nodes"])
        self.assertNotIn(old_obj["hash"], result["eligible"]["objects"])
        for node in (old_parent, child):
            tf.check_node_blobs(self.ws, node)

    def test_cli_grace_units(self):
        for text, seconds in (("90s", 90.0), ("30m", 1800.0), ("1h", 3600.0), ("2d", 172800.0), ("45", 45.0)):
            with self.subTest(text):
                code, out, err = tf.run_node("gc", "--dry-run", "--grace", text, workspace=self.ws)
                self.assertEqual(code, 0, err)
                self.assertEqual((out["grace_s"], out["dry_run"]), (seconds, True))
        code, out, err = tf.run_node("gc", "--dry-run", "--grace", "soon", workspace=self.ws)
        self.assertNotEqual(code, 0)
        self.assertTrue(self.syn.root.joinpath("nodes", f"{self.orphan}.json").exists())


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------------------------- review regressions

class ReviewRegressionTests(StoreCase):
    def test_set_ref_refuses_a_node_gc_removed_after_it_was_resolved(self):
        """``node ref`` resolves outside the lock; a gc that removes the node before the lock is taken must not leave
        a ref to a missing node (NODE_NOT_FOUND, the ref unchanged)."""
        from os_optics_kit.tree import api

        tip = self.syn.node("tip")
        tf.write_ref(self.ws, "main", tip)
        stale = self.syn.node("stale")  # unreachable
        tf.age_store(self.ws)
        real = api._resolve

        def resolve_then_gc(store, ref):
            node_id = real(store, ref)
            tree.gc(grace_s=0, workspace=self.ws)
            return node_id

        with mock.patch.object(api, "_resolve", resolve_then_gc):
            self.refuse("NODE_NOT_FOUND", tree.set_ref, "side", stale, workspace=self.ws)
        self.assertIsNone(tf.read_ref(self.ws, "side"))
        tf.check_consistent(self.ws)

    def test_an_intent_already_journaled_is_not_journaled_again(self):
        a = self.syn.node("a")
        b = self.syn.node("b")
        tree.set_ref("main", a, workspace=self.ws)
        tree.set_ref("main", b, workspace=self.ws)
        first = self.events()[0]
        # an intent left behind after its event was journaled, with later events after it
        (self.syn.root / "tmp" / "intent.json").write_text(json.dumps(
            {"seq": first["seq"], "ref": "refs/heads/side", "old": None, "new": a, "event": first}), encoding="utf-8")
        tf.write_ref(self.ws, "side", a)
        result = tree.set_ref("other", a, workspace=self.ws)
        self.assertNotIn("recovered", result)
        self.assertEqual([e["seq"] for e in self.events()], [1, 2, 3])
        self.assertFalse((self.syn.root / "tmp" / "intent.json").exists())

    def test_a_missing_head_is_written_by_the_next_commit_not_by_opening(self):
        """Opening a store for writing never invents a HEAD (it would name a branch that may not exist): a tree has
        none until a solution gets a node, and the commit that moves a branch writes it (``settle_head``)."""
        (self.syn.root / "refs" / "HEAD").unlink()
        store = tree_store.open_store(self.ws, create=True)
        self.assertFalse(store.head_path.exists())
        self.assertEqual(store.head(), (None, None))
        self.assertEqual(tree.log(workspace=self.ws)["nodes"], [], "no HEAD reads as no node yet")
        a, b = self.syn.chain(2)
        tf.write_ref(self.ws, "side", a)
        with store.locked():
            self.assertIsNone(store.settle_head("side", a), "written without a journal event")
        self.assertEqual(tf.read_head(self.ws), "ref: refs/heads/side\n")
        self.assertEqual(self.events(), [])
        # a HEAD naming a branch that does not exist moves to the committed solution, journaled; any other stays
        (self.syn.root / "refs" / "HEAD").write_bytes(b"ref: refs/heads/main\n")
        with store.locked():
            self.assertEqual(store.settle_head("side", a), 1)
            self.assertIsNone(store.settle_head("side", a))
        tf.write_ref(self.ws, "other", b)
        with store.locked():
            self.assertIsNone(store.settle_head("other", b), "HEAD names an existing solution: left alone")
        self.assertEqual(tf.read_head(self.ws), "ref: refs/heads/side\n")
        self.assertEqual([(e["type"], e["old"], e["new"], e["node_id"]) for e in self.events()],
                         [("head", "ref: refs/heads/main", "ref: refs/heads/side", a)])
        (self.syn.root / "refs" / "HEAD").write_bytes(f"{a}\n".encode())
        with store.locked():
            self.assertIsNone(store.settle_head("other", b), "a detached HEAD is the user's: left alone")
        self.assertEqual(tf.read_head(self.ws), f"{a}\n")
