"""``VERSION`` and ref files a power loss left empty or full of NUL bytes: what the refusal says, and what ``node verify
--repair`` and ``node ref`` restore from the records. Engine-free, on synthetic trees."""

from __future__ import annotations

import json
import os
import shlex
import unittest
from unittest import mock

from tests import tree_fixtures as tf

from os_optics_kit import design_scope, node_tool, tree
from os_optics_kit import workflow_common as wc
from os_optics_kit.tree import store as st

NULS = b"\0" * 65
VERSION = b'{"schema":"os-optics-kit.tree","schema_version":1}\n'


class RepairCase(unittest.TestCase):
    def setUp(self):
        self._scratch = tf.Scratch()
        self.ws = self._scratch.__enter__()
        self.addCleanup(self._scratch.__exit__, None, None, None)
        self.syn = tf.Synthetic(self.ws)
        self.version = self.syn.root / "VERSION"
        self.a, self.b, self.c = self.syn.chain(3)
        for node_id in (self.a, self.b, self.c):
            tree.set_ref("main", node_id, workspace=self.ws)
        self.main = tf.ref_path(self.ws, "main")

    def records(self) -> dict[str, bytes]:
        """Everything a repair must leave alone."""
        return {path.relative_to(self.syn.root).as_posix(): path.read_bytes() for path in self.syn.root.rglob("*")
                if path.is_file() and path.relative_to(self.syn.root).parts[0] in ("nodes", "objects", "artifacts",
                                                                                  "events", "events.jsonl")}

    def refused(self, code, call, *args, **kwargs) -> wc.WorkflowError:
        with self.assertRaises(wc.WorkflowError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return caught.exception

    def repair(self, **kwargs) -> dict:
        found = tree.verify(workspace=self.ws, engine=False, repair=True, **kwargs)
        return {**found["repair"], "ok": found["ok"]}

    def run_refused(self, message: str) -> dict:
        """Run the ``node`` command a message quotes and return its result."""
        words = shlex.split(message.split("'os-optics-kit node ", 1)[1].split("'", 1)[0])
        fast = ["--no-engine"] if words[0] == "verify" else []  # the synthetic Projects are none to the Engine
        code, out, err = tf.run_node(*words, *fast, cwd=self.ws, requirement=None)
        self.assertIn(code, (0, 1), err)
        return out


class RefusalTests(RepairCase):
    def test_damage_is_shown_short_and_escaped(self):
        for data, said in ((b"", "an empty file"), (NULS, "65 NUL bytes"), (b"\0", "a NUL byte"),
                           (b"\x1b[31m\0" + b"x" * 500, "'\\x1b[31m\\x00xxx")):
            for path, call in ((self.version, tree.status), (self.main, lambda **k: tree.resolve("main", **k))):
                with self.subTest(said=said, path=path.name):
                    good = path.read_bytes()
                    path.write_bytes(data)
                    error = self.refused("TREE_OBJECT_CORRUPT", call, workspace=self.ws)
                    path.write_bytes(good)
                    text = f"{error} {error.details['actual']}"
                    self.assertIn(said, text)
                    self.assertTrue(text.isprintable(), text)
                    self.assertLess(len(str(error)), 500)

    def test_the_named_command_works_from_where_the_refusal_was_read(self):
        """With several requirements in reach, from inside and from outside the workspace."""
        design = design_scope.create_requirement(self.ws, name="R")["id"]
        inner = tf.Synthetic(self.ws / "staged")
        node = inner.node("r")
        for entry in inner.root.iterdir():
            entry.rename(design_scope.design_dir(self.ws, design) / entry.name)
        tree.set_ref("s1", node, workspace=self.ws, requirement=design)
        path = design_scope.design_dir(self.ws, design) / "VERSION"
        for cwd in (self.ws, tf.ROOT):
            for damaged, requirement in ((path, design), (self.version, None)):
                with self.subTest(cwd=str(cwd), requirement=requirement):
                    damaged.write_bytes(NULS)
                    before = os.getcwd()
                    os.chdir(cwd)
                    try:
                        error = self.refused("TREE_OBJECT_CORRUPT", tree.status, workspace=self.ws,
                                             requirement=requirement)
                        words = shlex.split(str(error).split("'os-optics-kit node ", 1)[1].split("'", 1)[0])
                        node_tool.main([*words, "--no-engine"])
                    finally:
                        os.chdir(before)
                    self.assertEqual(damaged.read_bytes(), VERSION)


class VersionTests(RepairCase):
    def test_version_is_written_again(self):
        before = self.records()
        for index, data in enumerate((b"", NULS, VERSION[:30], VERSION[:-2], b"\x93\x01 garbage")):
            with self.subTest(data=data):
                self.version.write_bytes(data)
                found = self.repair()
                self.assertEqual(self.version.read_bytes(), VERSION)
                kept = found["restored"][0]["kept"]
                self.assertEqual((self.ws / kept).read_bytes(), data)
                self.assertEqual(kept, ".os-optics/VERSION~damaged" + (f"-{index + 1}" if index else ""))
                self.assertEqual((found["undecided"], found["ok"]), ([], True))
        self.assertEqual(self.records(), before)
        self.assertEqual(self.repair()["restored"], [], "nothing to do the second time")

    def test_a_version_that_states_another_one_is_never_replaced(self):
        for data, code in ((VERSION.replace(b":1}", b":2}"), "TREE_VERSION_UNSUPPORTED"),
                           (VERSION.replace(b":1}\n", b":2"), "TREE_OBJECT_CORRUPT"),
                           (VERSION.replace(b":1}\n", b":12\0\0\0"), "TREE_OBJECT_CORRUPT"),
                           (b'{"schema":"another.tree"', "TREE_OBJECT_CORRUPT"), (b"{}", "TREE_OBJECT_CORRUPT")):
            with self.subTest(data=data):
                self.version.write_bytes(data)
                error = self.refused(code, self.repair)
                self.assertNotIn("--repair", str(error), "no command that cannot help")
                self.assertEqual(self.version.read_bytes(), data)
        self.assertEqual(list(self.syn.root.glob("VERSION~*")), [])


class BranchTests(RepairCase):
    def test_a_branch_gets_the_node_its_last_event_names(self):
        tree.set_ref("main", self.b, workspace=self.ws)  # moved back: not the newest node, but where the branch was
        before = self.records()
        for data in (b"", NULS, self.c[:20].encode()):
            with self.subTest(data=data):
                self.main.write_bytes(data)
                error = self.refused("TREE_OBJECT_CORRUPT", tree.log, "main", workspace=self.ws)
                self.assertEqual(tree.verify(workspace=self.ws, engine=False)["refs"]["problems"][0]["message"], str(error))
                out = self.run_refused(str(error))
                self.assertEqual((out["ok"], out["repair"]["undecided"]), (True, []))
                self.assertEqual(out["repair"]["restored"][0]["value"], self.b)
                self.assertEqual((self.ws / out["repair"]["restored"][0]["kept"]).read_bytes(), data)
                self.assertEqual(tf.read_ref(self.ws, "main"), self.b)
        self.assertEqual(self.records(), before)
        self.assertEqual(sorted(tree.open_store(self.ws).branches()), ["main"], "a kept file is no branch")

    def test_a_stored_node_that_may_be_newer_leaves_the_choice_open(self):
        newer = self.syn.node("newer", [self.c])  # its commit reached the disk, its event did not
        self.main.write_bytes(NULS)
        found = self.repair()
        self.assertEqual((found["restored"], found["ok"]), ([], False))
        self.assertEqual(found["undecided"][0]["candidates"], [newer, self.c])
        self.assertEqual(self.main.read_bytes(), NULS)
        out = self.run_refused(found["undecided"][0]["message"])
        self.assertEqual((out["new"], out["old"], out["ref_updated"]), (newer, self.c, True))
        self.assertEqual(tf.read_ref(self.ws, "main"), newer)
        self.assertEqual((self.ws / out["kept"]).read_bytes(), NULS)
        self.assertTrue(self.repair()["ok"])
        self.assertEqual([e["seq"] for e in tree.read_events(workspace=self.ws)], [1, 2, 3, 4])

    def interrupted(self, old, new, branch="main"):
        """A writer that stopped after its ref write, and the ref file lost its content."""
        with mock.patch.object(st.TreeStore, "_append", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                tree.set_ref(branch, new, workspace=self.ws)
        self.assertEqual(tf.read_ref(self.ws, branch), new)
        tf.ref_path(self.ws, branch).write_bytes(NULS)

    def test_an_interrupted_change_is_not_guessed_and_its_evidence_is_kept(self):
        for choice in ("old", "new"):
            with self.subTest(choice=choice):
                tree.set_ref("main", self.c, workspace=self.ws)
                seq = len(tree.read_events(workspace=self.ws))
                self.interrupted(self.c, self.a)
                # another writer meanwhile must not drop what says that a change was under way
                self.refused("TREE_OBJECT_CORRUPT", tree.set_ref, "other", self.a, workspace=self.ws)
                found = self.repair()
                self.assertEqual(found["undecided"][0]["candidates"], [self.a, self.c])
                self.assertEqual(self.main.read_bytes(), NULS)
                node = {"old": self.c, "new": self.a}[choice]
                tree.set_ref("main", node, workspace=self.ws)
                events = tree.read_events(workspace=self.ws)
                self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))
                self.assertEqual(len(events), seq + (choice == "new"), "the change is journaled once, if it happened")
                self.assertEqual((tf.read_ref(self.ws, "main"), self.repair()["ok"]), (node, True))

    def test_an_interrupted_first_commit_has_one_possible_node(self):
        self.interrupted(None, self.a, branch="s2")
        found = self.repair()
        self.assertEqual((found["restored"][0]["value"], found["undecided"]), (self.a, []))
        last = tree.read_events(workspace=self.ws)[-1]
        self.assertEqual((last["branch"], last["new"]), ("s2", self.a))

    def test_no_record_or_a_damaged_journal_decides_nothing(self):
        tf.ref_path(self.ws, "hand").write_bytes(b"")
        found = self.repair()
        self.assertEqual((found["restored"], found["undecided"][0]["candidates"]), ([], []))
        tree.set_ref("hand", self.b, workspace=self.ws)
        self.assertEqual(tf.read_ref(self.ws, "hand"), self.b)
        journal = self.syn.root / "events.jsonl"
        lines = journal.read_bytes().split(b"\n")
        journal.write_bytes(b"\n".join([lines[0], *lines[2:]]))  # an event is gone
        self.main.write_bytes(b"")
        self.assertIn("journal is damaged", self.repair()["undecided"][0]["message"])
        self.assertEqual(self.main.read_bytes(), b"")

    def test_a_lost_last_event_leaves_the_choice_open(self):
        """The power loss took the last event with the branch file, and the record of the change was gone already."""
        tree.set_ref("main", self.b, workspace=self.ws)
        journal = self.syn.root / "events.jsonl"
        lines = journal.read_bytes().splitlines(keepends=True)
        for tail in (b"\0" * len(lines[-1]), lines[-1][:40]):
            with self.subTest(tail=tail[:4]):
                journal.write_bytes(b"".join(lines[:-1]) + tail)
                self.main.write_bytes(NULS)
                # another writer must not cut off what says that an event is missing
                self.refused("TREE_OBJECT_CORRUPT", tree.set_ref, "other", self.a, workspace=self.ws)
                for _ in range(2):  # nor may a first repair decide the second
                    found = self.repair()
                    self.assertEqual(found["restored"], [])
                    self.assertIn("journal is damaged", found["undecided"][0]["message"])
                    self.assertEqual(self.main.read_bytes(), NULS)
                tree.set_ref("main", self.b, workspace=self.ws)
                self.assertEqual((tf.read_ref(self.ws, "main"), self.repair()["ok"]), (self.b, True))
                events = tree.read_events(workspace=self.ws)
                self.assertEqual([e["seq"] for e in events], [1, 2, 3, 4])
                self.assertEqual((events[-1]["old"], events[-1]["new"]), (self.c, self.b))

    def test_a_journal_lost_since_its_rotation_decides_nothing(self):
        with mock.patch.dict(os.environ, {tf.ROTATE_ENV: "1"}):
            tree.set_ref("main", self.b, workspace=self.ws)
        (self.syn.root / "events.jsonl").write_bytes(b"")
        self.main.write_bytes(NULS)
        found = self.repair()
        self.assertEqual((found["restored"], len(found["undecided"])), ([], 1))

    def test_expect_never_overwrites_a_damaged_branch(self):
        self.main.write_bytes(NULS)
        self.refused("TREE_OBJECT_CORRUPT", tree.set_ref, "main", self.a, expect=self.c, workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", tree.verify, self.a, workspace=self.ws, repair=True)
        self.assertEqual(self.main.read_bytes(), NULS)


class HeadTests(RepairCase):
    def test_head_of_the_only_solution_is_restored(self):
        head = self.syn.root / "refs" / "HEAD"
        head.write_bytes(NULS)
        found = self.repair()
        self.assertEqual((head.read_bytes(), found["ok"]), (b"ref: refs/heads/main\n", True))

    def test_a_head_the_records_do_not_tell_is_moved_aside(self):
        head = self.syn.root / "refs" / "HEAD"
        tree.set_ref("s2", self.a, workspace=self.ws)
        head.write_bytes(NULS)
        found = self.repair()
        self.assertFalse(head.exists())
        self.assertIn("--branch NAME", found["undecided"][0]["message"])
        self.assertEqual((self.ws / found["undecided"][0]["kept"]).read_bytes(), NULS)
        self.assertEqual(tree.resolve("main", workspace=self.ws), self.c, "the tree is usable")

    def test_the_last_checkout_says_where_head_was_until_head_was_written_without_an_event(self):
        store = tree.open_store(self.ws)
        tree.set_ref("s2", self.a, workspace=self.ws)
        with store.locked():
            store.settle_head("s2", self.a)
            store.transaction(st.HEAD_REF, store.read_head(), "ref: refs/heads/s2",
                              {"type": "head", "old": store.read_head(), "new": "ref: refs/heads/s2", "node_id": self.a})
        head = self.syn.root / "refs" / "HEAD"
        head.write_bytes(NULS)
        self.assertEqual(self.repair()["restored"][0]["value"], "ref: refs/heads/s2")
        head.unlink()
        with store.locked():
            store.settle_head("main", self.c)  # not journaled
        head.write_bytes(NULS)
        self.assertEqual(self.repair()["restored"], [])


class DurabilityTests(RepairCase):
    def test_version_and_refs_reach_the_disk_before_they_are_visible(self):
        """Each file is synced under its temporary name, moved into place, then its folder is synced."""
        steps = []
        fsync, replace, link, folder = os.fsync, os.replace, os.link, wc.sync_directory

        def synced(fd):
            steps.append(("file", os.fstat(fd).st_ino))
            fsync(fd)

        def placed(real):
            def move(source, target, **kwargs):
                steps.append(("move", os.stat(source).st_ino, os.fspath(target)))
                real(source, target, **kwargs)
            return move

        def synced_folder(path):
            steps.append(("folder", os.fspath(path)))
            folder(path)

        fresh = st.TreeStore(self.ws / "fresh")
        with mock.patch.object(os, "fsync", synced), mock.patch.object(os, "replace", placed(replace)), \
                mock.patch.object(os, "link", placed(link)), mock.patch.object(os, "rename", placed(os.rename)), \
                mock.patch.object(wc, "sync_directory", synced_folder):
            fresh.init()
            tree.set_ref("main", self.a, workspace=self.ws)
        for path in (fresh.version_path, self.main):
            with self.subTest(path=path.name):
                at = next(i for i, step in enumerate(steps) if step[0] == "move" and step[2] == os.fspath(path))
                self.assertIn(("file", steps[at][1]), steps[:at])
                self.assertIn(("folder", os.fspath(path.parent)), steps[at:])


class CommandTests(RepairCase):
    def test_the_command_line(self):
        self.main.write_bytes(NULS)
        code, _out, err = tf.run_node("log", "main", workspace=self.ws)
        self.assertEqual(code, 4)
        self.assertNotIn("\0", json.dumps(err, ensure_ascii=False))
        code, out, err = tf.run_node("verify", "--repair", "--no-engine", workspace=self.ws)
        self.assertEqual((code, out["ok"], len(out["repair"]["restored"])), (0, True, 1), err)
        code, out, _err = tf.run_node("verify", "--no-engine", workspace=self.ws)
        self.assertNotIn("repair", out)


if __name__ == "__main__":
    unittest.main()
