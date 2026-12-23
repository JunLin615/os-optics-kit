"""The design tree of a bound design (os-optics-kit#193): ``<workspace>/.os-optics/designs/<id>/`` with the same
layout as the workspace-wide tree, found from the binding (never the ancestor walk), and variant protection: a
process bound to a variant writes its own branch, never the design's baseline or another working copy."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import unittest
import unittest.mock

from tests import tree_fixtures as tf
from tests.workflow_fixtures import TempDir, invoke, requires_engine

from os_optics_kit import cli, design_scope as ds, node_tool, tree
from os_optics_kit import workflow_common as wc
from os_optics_kit.tree import store as st

A, B = "d-aaaaaaaaaaaa", "d-bbbbbbbbbbbb"


class DesignTreeCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        saved = {name: os.environ.get(name) for name in ds.BINDING_ENVS}
        self.addCleanup(lambda: [os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)
                                 for n, v in saved.items()])
        for name in ds.BINDING_ENVS:
            os.environ.pop(name, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()

    @contextlib.contextmanager
    def bound(self, design: str | None, *, variant: str | None = None, workspace: Path | str | None = "ws"):
        saved = {name: os.environ.get(name) for name in ds.BINDING_ENVS}
        for name in ds.BINDING_ENVS:
            os.environ.pop(name, None)
        if design is not None:
            os.environ[ds.DESIGN_ENV] = design
            if workspace is not None:
                os.environ[ds.WORKSPACE_ENV] = str(self.ws if workspace == "ws" else workspace)
            if variant is not None:
                os.environ[ds.VARIANT_ENV] = variant
        try:
            yield
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

    def refused(self, code: str, fn, *args, **kwargs) -> wc.WorkflowError:
        with self.assertRaises(wc.WorkflowError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return caught.exception

    def design_tree(self, design: str, labels=("n1", "n2", "n3")) -> list[str]:
        """Engine-free synthetic nodes in ``design``'s tree, ``main`` at the first; returns the node ids."""
        staging = self.tmp / f"staging-{design}"
        synthetic = tf.Synthetic(staging)
        ids = [synthetic.node(label) for label in labels]
        tf.write_ref(staging, "main", ids[0])
        target = ds.design_dir(self.ws, design)
        target.parent.mkdir(parents=True, exist_ok=True)
        tf.store_dir(staging).rename(target)
        return ids

    def ref(self, design: str, branch: str) -> str | None:
        path = ds.design_dir(self.ws, design) / "refs" / "heads" / branch
        return path.read_text(encoding="ascii").strip() if path.is_file() else None


class PlacementTests(DesignTreeCase):
    def test_the_bound_design_has_its_own_tree(self):
        legacy = tf.Synthetic(self.ws)
        legacy_node = legacy.node("legacy")
        tf.write_ref(self.ws, "main", legacy_node)
        a_ids, b_ids = self.design_tree(A), self.design_tree(B, ("m1", "m2"))
        with self.bound(A):
            store = st.open_store()
            self.assertEqual((store.design, store.root), (A, ds.design_dir(self.ws, A)))
            self.assertEqual(tree.resolve("main"), a_ids[0])
            self.refused("REF_NOT_FOUND", tree.resolve, legacy_node[:12])
            self.refused("REF_NOT_FOUND", tree.resolve, b_ids[0][:12])
            moved = tree.set_ref("alt", a_ids[1], expect="none")
            self.assertEqual(moved["workspace"], self.ws.as_posix())
        self.assertEqual(self.ref(A, "alt"), a_ids[1])
        self.assertIsNone(self.ref(B, "alt"))
        self.assertEqual(tf.branches(self.ws), {"main": legacy_node}, "the workspace-wide tree is untouched")
        with self.bound(None):
            self.assertEqual(tree.resolve("main", workspace=self.ws), legacy_node)
        # a reader names a design explicitly, whatever the binding (a viewer browsing several designs)
        with self.bound(A):
            self.assertEqual(st.open_store(self.ws, design=B).read_ref("main"), b_ids[0])
            self.assertEqual(st.open_store(self.ws, design=None).read_ref("main"), legacy_node)

    def test_a_bound_session_without_a_portfolio_keeps_every_reader(self):
        from os_optics_kit import requirement_tool
        from os_optics_kit.viewer.tree_source import TreeSource

        legacy_node = tf.Synthetic(self.ws).node("legacy")
        tf.write_ref(self.ws, "main", legacy_node)
        a_ids, b_ids = self.design_tree(A), self.design_tree(B, ("m1", "m2"))
        for name in (A, B):
            folder = ds.design_dir(self.ws, name)
            (folder / "design.json").write_text(json.dumps({"schema": ds.DESIGN_SCHEMA, "v": 1, "id": name}))
        with unittest.mock.patch.dict(os.environ, {"DSH_SESSION_ID": "reader"}), self.bound(A):
            for design, head in ((A, a_ids[0]), (B, b_ids[0]), (None, legacy_node)):
                store = st.open_store(self.ws, design=design)
                self.assertEqual(st.TreeStore(self.ws, design=design).root, store.root)
                self.assertEqual(store.read_ref("main"), head)
            code, out, err = invoke(requirement_tool.main, ["list", "--workspace", str(self.ws)])
            self.assertEqual(code, 0, err)
            self.assertEqual({row["id"] for row in out["requirements"]}, {A, B})
            TreeSource(self.ws, store_root=ds.design_dir(self.ws, B), design=B)
            self.refused("REQUIREMENT_HOST_OWNED", tree.log, workspace=self.ws, requirement=B)
            self.assertTrue(st.open_store(self.ws, design="another", create=True).version_path.is_file())
        with unittest.mock.patch.dict(os.environ, {"DSH_SESSION_ID": "reader"}):
            self.assertEqual(st.TreeStore(self.ws, design="unregistered").design, "unregistered")
        # A binding that names nothing usable stops the tree commands only.
        with unittest.mock.patch.dict(os.environ, {"DSH_SESSION_ID": "reader"}), self.bound("Bad/Id"):
            self.assertEqual(invoke(cli.main, ["cases", "list"])[0], 0)
            self.refused("DESIGN_ID_INVALID", st.open_store)

    def test_no_ancestor_walk_and_no_other_workspace(self):
        tf.Synthetic(self.ws)  # a workspace-wide tree above the nested folder
        nested = self.ws / "nested"
        nested.mkdir()
        with contextlib.chdir(nested), self.bound(A, workspace=None):
            self.assertEqual(st.find_workspace(), nested)
            error = self.refused("TREE_NOT_FOUND", tree.resolve, "main")
            self.assertEqual(error.details["design"], A)
        with contextlib.chdir(nested), self.bound(A):
            self.assertEqual(st.find_workspace(), self.ws)
            self.refused("DESIGN_WORKSPACE_MISMATCH", tree.resolve, "main", workspace=self.tmp)
            code, _out, err = invoke(node_tool.main, ["log", "--workspace", str(self.tmp)])
            self.assertEqual(code, 4, err)
            self.assertIn("DESIGN_WORKSPACE_MISMATCH", err)
        with self.bound("Bad/Id"):
            self.refused("DESIGN_ID_INVALID", st.open_store)

    @requires_engine
    def test_a_bound_commit_creates_the_design_tree_only(self):
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        with self.bound(A):
            made = tree.commit(str(project), message="A base")
            log = tree.log(all=True)
        self.assertEqual((made["branch"], made["workspace"]), ("s1", self.ws.as_posix()),
                         "a tree created now has no main: its first solution is s1 unless the host names one")
        self.assertTrue((ds.design_dir(self.ws, A) / "VERSION").is_file())
        self.assertFalse((self.ws / ".os-optics" / "VERSION").exists())
        self.assertEqual([n["node_id"] for n in log["nodes"]], [made["node_id"]])
        self.assertFalse((self.ws / ".os-optics" / "events.jsonl").exists())
        with self.bound(B):
            self.refused("TREE_NOT_FOUND", tree.log, all=True)

    def test_a_bound_layout_hint_lands_in_the_design_journal(self):
        """``node layout`` of a bound process journals ``ui.layout`` in ``.os-optics/designs/<id>/events.jsonl``
        (the design's tree journal), never in the workspace-wide ``.os-optics/events.jsonl``: a workbench tails the
        bound design's journal (the workspace one only when unbound)."""
        with self.bound(A):
            code, out, err = invoke(node_tool.main, ["layout", "floating", "--reason", "long study"])
            self.assertEqual(code, 0, err)
            self.assertEqual(tree.read_events()[-1]["type"], "ui.layout")
        journal = ds.design_dir(self.ws, A) / "events.jsonl"
        lines = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(e["type"], e["chat_mode"], e["seq"]) for e in lines], [("ui.layout", "floating", 1)])
        self.assertEqual(out["seq"], 1)
        self.assertFalse((self.ws / ".os-optics" / "events.jsonl").exists())
        self.assertFalse((self.ws / ".os-optics" / "VERSION").exists())
        # next to a workspace-wide tree: its journal is untouched, and an unbound hint still lands there
        tf.Synthetic(self.ws)
        workspace_journal = self.ws / ".os-optics" / "events.jsonl"
        before = workspace_journal.read_bytes() if workspace_journal.exists() else b""
        with self.bound(A):
            tree.layout("docked")
        self.assertEqual(workspace_journal.read_bytes() if workspace_journal.exists() else b"", before)
        self.assertEqual(len(journal.read_text(encoding="utf-8").splitlines()), 2)
        with self.bound(None):
            tree.layout("minimized", workspace=self.ws)
        self.assertEqual(json.loads(workspace_journal.read_bytes().splitlines()[-1])["chat_mode"], "minimized")


class VariantTests(DesignTreeCase):
    def test_a_variant_moves_only_its_own_branch(self):
        n1, n2, n3 = self.design_tree(A)
        with self.bound(A, variant="v-alt"):
            error = self.refused("VARIANT_BASELINE_PROTECTED", tree.set_ref, "main", n2)
            self.assertEqual((error.details["branch"], error.details["variant"]), ("main", "v-alt"))
            self.assertEqual(tree.set_ref("v-alt", n1, expect="none")["node_id"], n1)
            self.assertEqual(tree.set_ref("v-alt", n2, expect=n1)["node_id"], n2)
            # the tree's concurrent-update guard is unchanged
            self.refused("REF_CHANGED", tree.set_ref, "v-alt", n3, expect=n1)
            # pointing a ref where it already is moves nothing, so nothing is refused
            self.assertFalse(tree.set_ref("main", n1)["ref_updated"])
        with self.bound(A, variant="v-other"):
            self.refused("VARIANT_BASELINE_PROTECTED", tree.set_ref, "v-alt", n3)
        self.assertEqual((self.ref(A, "main"), self.ref(A, "v-alt")), (n1, n2))
        # the lead (bound to the design, no variant) still moves the baseline
        with self.bound(A):
            self.assertTrue(tree.set_ref("main", n3)["ref_updated"])
        with self.bound(A, variant="head"):
            self.refused("DESIGN_ID_INVALID", tree.set_ref, "v1", n1)

    def test_variant_refusal_over_the_cli(self):
        n1, n2, _ = self.design_tree(A)
        with self.bound(A, variant="v1"):
            code, _out, err = invoke(node_tool.main, ["ref", "main", n2])
            self.assertEqual(code, 4)
            self.assertIn("VARIANT_BASELINE_PROTECTED", err)
            code, out, err = invoke(node_tool.main, ["ref", "v1", n1, "--expect", "none"])
            self.assertEqual(code, 0, err)
        self.assertEqual((self.ref(A, "main"), self.ref(A, "v1")), (n1, n1))

    @requires_engine
    def test_a_variant_commit_goes_to_its_branch(self):
        base = tf.write_json(self.tmp / "base.json", tf.radius_project())
        with self.bound(A):
            root = tree.commit(str(base), message="baseline")["node_id"]
        edited = tf.write_json(self.tmp / "edit.json", tf.radius_project(radius_mm=13.0))
        with self.bound(A, variant="v-wide"):
            first = tree.commit(str(edited), parents=[root], message="wider")
            self.assertEqual((first["branch"], first["parents"], first["old"]), ("v-wide", [root], None))
            again = tf.write_json(self.tmp / "again.json", tf.radius_project(radius_mm=14.0))
            second = tree.commit(str(again), message="wider still")
            self.assertEqual((second["branch"], second["parents"]), ("v-wide", [first["node_id"]]))
            self.refused("VARIANT_BASELINE_PROTECTED", tree.commit, str(again), branch="s1",
                         message="onto the baseline")
            # checking out a node leaves the design's HEAD (the baseline the lead commits to) alone
            head = (ds.design_dir(self.ws, A) / "refs" / "HEAD").read_text(encoding="ascii")
            self.assertIsNone(tree.checkout("v-wide", self.tmp / "out.json")["head"])
            self.assertEqual((ds.design_dir(self.ws, A) / "refs" / "HEAD").read_text(encoding="ascii"), head)
        self.assertEqual((self.ref(A, "s1"), self.ref(A, "v-wide")), (root, second["node_id"]))


    @requires_engine
    def test_a_variants_first_commit_continues_the_node_it_started_from(self):
        """The host seeds a variant's working folder from its base (DSH_OSO_DESIGN_BASE), which need not be HEAD: the
        variant's first commit without --parent continues that node, not whatever HEAD shows now."""
        with self.bound(A):
            n1 = tree.commit(str(tf.write_json(self.tmp / "n1.json", tf.radius_project(radius_mm=10.0))),
                             message="n1")["node_id"]
            n2 = tree.commit(str(tf.write_json(self.tmp / "n2.json", tf.radius_project(radius_mm=30.0))),
                             message="n2")["node_id"]
        self.assertEqual(self.ref(A, "s1"), n2)
        edited = tf.write_json(self.tmp / "old.json", tf.radius_project(radius_mm=11.0))
        with self.bound(A, variant="old"):
            os.environ[ds.BASE_ENV] = n1
            first = tree.commit(str(edited), message="from n1")
            self.assertEqual((first["branch"], first["parents"]), ("old", [n1]))
            self.assertEqual(tree.show(first["node_id"])["identity"]["edit"]["base"], n1)
            # later commits continue the branch itself
            second = tree.commit(str(tf.write_json(self.tmp / "old2.json", tf.radius_project(radius_mm=12.0))),
                                 message="again")
            self.assertEqual(second["parents"], [first["node_id"]])
        with self.bound(A, variant="other"):
            # a base this design's tree does not hold changes nothing (HEAD, as before)
            os.environ[ds.BASE_ENV] = "abcdef123456"
            third = tree.commit(str(edited), message="unknown base")
            self.assertEqual(third["parents"], [n2])


if __name__ == "__main__":
    unittest.main()
