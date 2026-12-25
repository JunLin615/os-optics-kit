"""The team record of a bound design (os-optics-kit#193): every design of a shared workspace has its own team store
(``.os-optics/designs/<id>/team``), so a brief, ledger or review of one design never carries another's requirement.

Covers two designs in one workspace, a nested uninitialized folder under a workspace-wide record, sibling folders,
concurrent distinct designs (separate processes), deliberate continuation of one design by a second conversation,
the unscoped workspace-wide record (reported, never written), a malformed binding, a ``--workspace`` that is not the
binding's, and the standalone guard against another conversation's requirement. Synthetic data, no Engine.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from tests import tree_fixtures as tf
from tests.workflow_fixtures import TempDir, invoke, requires_engine

from os_optics_kit import design_scope as ds, team_tool, tree
from os_optics_kit import workflow_common as wc
from os_optics_kit.team import api
from os_optics_kit.team.store import ACTOR_ENV, TeamStore
from os_optics_kit.tree.store import TreeStore

A_TEXT = "Design A: a 45 mm focal length singlet for 633 nm, f/4."
B_TEXT = "Design B: a 50 mm focal length achromat for 550 nm, f/5."
LEGACY_TEXT = "Legacy request: a 4x beam expander (recorded before designs existed)."
A, B = "d-aaaaaaaaaaaa", "d-bbbbbbbbbbbb"
VARIABLES = (*ACTOR_ENV.values(), *ds.BINDING_ENVS, "SOURCE_DATE_EPOCH", "OS_OPTICS_DESIGN_MODE",
             "OS_OPTICS_USER_SETTINGS", "OS_OPTICS_USER_SKILLS")


def lead(root: str) -> dict:
    return {"session": root, "root": root, "preset": "os-optics-lead", "context": "root"}


def staff(session: str, root: str) -> dict:
    return {"session": session, "root": root, "parent": root, "preset": "os-optics-staff", "name": session,
            "context": "fresh"}


class DesignCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        saved = {name: os.environ.get(name) for name in VARIABLES}

        def restore():
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

        self.addCleanup(restore)
        for name in VARIABLES:
            os.environ.pop(name, None)
        os.environ["OS_OPTICS_USER_SETTINGS"] = str(self.tmp / "user-settings.json")
        os.environ["OS_OPTICS_USER_SKILLS"] = str(self.tmp / "user-skills")
        self.ws = self.tmp / "ws"
        self.ws.mkdir()

    @contextlib.contextmanager
    def bound(self, design: str | None, actor: dict | None = None, *, workspace: Path | str | None = "ws",
              variant: str | None = None):
        """Run as the host runs a command: ``design`` (None: unbound) in ``workspace`` ("ws": this test's
        workspace; None: no workspace variable), attested as ``actor`` (``ACTOR_ENV`` fields)."""
        saved = {name: os.environ.get(name) for name in (*ACTOR_ENV.values(), *ds.BINDING_ENVS)}
        for name in saved:
            os.environ.pop(name, None)
        if design is not None:
            os.environ[ds.DESIGN_ENV] = design
            if workspace is not None:
                os.environ[ds.WORKSPACE_ENV] = str(self.ws if workspace == "ws" else workspace)
            if variant is not None:
                os.environ[ds.VARIANT_ENV] = variant
        for field, value in (actor or {}).items():
            os.environ[ACTOR_ENV[field]] = value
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

    def text(self, result: dict, workspace: Path | None = None) -> str:
        return ((workspace or self.ws) / result["path"]).read_text(encoding="utf-8")

    def write(self, name: str, text: str) -> Path:
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return path

    def legacy(self, workspace: Path | None = None, root: str = "r-legacy") -> bytes:
        """A workspace-wide record of an earlier kit (no binding), with a review; returns its journal bytes."""
        workspace = workspace or self.ws
        with self.bound(None, lead(root)):
            api.init(text=LEGACY_TEXT, workspace=workspace)
            api.ledger_add("criterion", "legacy criterion: length under 80 mm", workspace=workspace)
            api.review_start("optical", workspace=workspace)
        return (workspace / ".os-optics" / "team" / "journal.jsonl").read_bytes()

    def journal_of(self, design: str, workspace: Path | None = None) -> Path:
        return ds.design_dir(workspace or self.ws, design) / "team" / "journal.jsonl"


class TwoDesignsTests(DesignCase):
    def test_two_designs_in_one_workspace_keep_their_own_requirement(self):
        """#193 step 2-3: B's init succeeds next to A's, and B's mission and optical briefs quote only B."""
        with self.bound(A, lead("rA")):
            self.assertEqual(api.init(text=A_TEXT)["id"], "L1")
            api.ledger_add("criterion", "A criterion: spot under 5 um")
        with self.bound(B, lead("rB")):
            made = api.init(text=B_TEXT)
            self.assertEqual((made["id"], made["seq"]), ("L1", 1), "each design numbers its own record")
            self.assertTrue(made["file"].startswith(f".os-optics/designs/{B}/team/files/"))
            mission = api.review_start("mission", focus="the 50 mm request")
            optical = api.review_start("optical", focus="the 50 mm request")
            lead_brief = api.brief("lead")
            entries = api.ledger_list(all=True)["entries"]
            status = api.status()
        for result in (mission, optical, lead_brief):
            text = self.text(result)
            self.assertIn(B_TEXT, text)
            self.assertNotIn("Design A", text)
            self.assertNotIn("A criterion", text)
            self.assertTrue(result["path"].startswith(f".os-optics/designs/{B}/team/"), result["path"])
        # stage-one isolation is kept: the mission reviewer's first brief withholds the lead's focus
        self.assertNotIn("the 50 mm request", self.text(mission))
        self.assertIn("focus", mission["withheld"])
        self.assertIn("the 50 mm request", self.text(optical))
        for result in (mission, optical):  # the reviewer is pointed at this design's folder, the rest is other work
            self.assertIn(f"do not read `.os-optics/designs/{B}/team/` beyond this brief", self.text(result))
            self.assertIn("The workspace's `.os-optics/team/`", self.text(result))
        self.assertEqual([e["text"] for e in entries], [B_TEXT])
        self.assertEqual((mission["id"], optical["id"]), ("R1", "R2"))
        self.assertEqual((status["design"], status["unscoped"]), (B, {"exists": False}))
        self.assertEqual([r["id"] for r in status["observations"]["reviews"]], ["R1", "R2"])
        self.assertEqual(status["observations"]["reviews"][0]["started_by"],
                         {**lead("rB"), "design": B})
        with self.bound(A, lead("rA")):
            text = self.text(api.review_start("mission"))
            self.assertEqual(api.status()["observations"]["reviews"][0]["id"], "R1")
        self.assertIn(A_TEXT, text)
        self.assertNotIn("Design B", text)
        # nothing went to the workspace-wide record
        self.assertFalse((self.ws / ".os-optics" / "team").exists())
        for design in (A, B):
            events = [json.loads(line) for line in self.journal_of(design).read_text(encoding="utf-8").splitlines()]
            self.assertEqual({e["actor"]["design"] for e in events}, {design})

    def test_design_branch_heads_reach_only_that_designs_briefs(self):
        """The optical brief lists the design tree's branch heads: the bound design's tree, never the workspace's."""
        legacy = tf.Synthetic(self.ws)
        tf.write_ref(self.ws, "main", legacy.node("legacy", message="legacy workspace head"))
        staging = self.tmp / "staging"
        synthetic = tf.Synthetic(staging)
        node = synthetic.node("b-start", message="design B head")
        tf.write_ref(staging, "main", node)
        target = ds.design_dir(self.ws, B)
        target.parent.mkdir(parents=True)
        tf.store_dir(staging).rename(target)
        with self.bound(B, lead("rB")):
            api.init(text=B_TEXT)
            text = self.text(api.review_start("optical"))
            observations = api.status()["observations"]
        self.assertIn("design B head", text)
        self.assertIn(node[:12], text)
        self.assertNotIn("legacy workspace head", text)
        # the reviewer of a bound requirement is told, in the words people read, whose the other records are
        self.assertIn("hold other requirements' records: they are not this requirement's, do not read them.", text)
        self.assertEqual(observations["branches_without_route"], ["main"])
        self.assertEqual(observations["design_commits"], 0, "commit events of the design's tree only")

    @requires_engine
    def test_commit_counts_come_from_the_designs_tree(self):
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        wider = tf.write_json(self.tmp / "q.json", tf.radius_project(radius_mm=13.0))
        for design, root in ((A, "rA"), (B, "rB")):
            with self.bound(design, lead(root)):
                api.init(text=f"requirement of {design}")
                api.review_start("optical")
        with self.bound(A, lead("rA")):
            tree.commit(str(project), message="A base")
        with self.bound(None):
            tree.commit(str(project), workspace=self.ws, message="workspace-wide")
            tree.commit(str(wider), workspace=self.ws, message="workspace-wide 2")
        for design, root, commits in ((A, "rA", 1), (B, "rB", 0)):
            with self.bound(design, lead(root)):
                observations = api.status()["observations"]
            self.assertEqual((observations["design_commits"], observations["reviews"][0]["commits_since_start"],
                              observations["commits_since_review"]["optical"]), (commits, commits, commits))

    def test_concurrent_distinct_designs(self):
        """Four processes, each its own design in the same workspace, writing at once: each journal is gap-free and
        holds only its design's entries (one LOCK per design)."""
        script = (
            "import json, sys\n"
            "from os_optics_kit.team import api\n"
            "design = sys.argv[1]\n"
            "api.init(text=f'requirement of {design}')\n"
            "for i in range(12):\n"
            "    api.ledger_add('fact', f'{design} fact {i}', evidence=[f'{design}-run-{i}'])\n"
            "rid = api.review_start('mission')['id']\n"
            "print(json.dumps({'design': design, 'review': rid}))\n")
        path = self.write("worker.py", script)
        designs = [f"d-{i:012x}" for i in range(4)]
        procs = []
        for i, design in enumerate(designs):
            env = tf.child_env({ds.DESIGN_ENV: design, ds.WORKSPACE_ENV: str(self.ws), ACTOR_ENV["session"]: f"r{i}",
                                ACTOR_ENV["root"]: f"r{i}"})
            procs.append(subprocess.Popen([sys.executable, str(path), design], cwd=str(self.tmp), env=env,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                          stdin=subprocess.DEVNULL))
        for proc in procs:
            out, err = proc.communicate(timeout=300)
            self.assertEqual(proc.returncode, 0, err)
            self.assertEqual(json.loads(out)["review"], "R1")
        for i, design in enumerate(designs):
            events = [json.loads(line) for line in self.journal_of(design).read_text(encoding="utf-8").splitlines()]
            self.assertEqual([e["seq"] for e in events], list(range(1, 15)))
            texts = [e.get("text", "") for e in events if e["type"] == "ledger"]
            self.assertTrue(all(design in text for text in texts), texts)
            self.assertEqual({e["actor"]["root"] for e in events}, {f"r{i}"})
        self.assertFalse((self.ws / ".os-optics" / "team").exists())


class PlacementTests(DesignCase):
    def test_a_nested_folder_never_finds_an_ancestor_team(self):
        """#193 step 5: from an uninitialized nested folder of a workspace with a workspace-wide record, a bound
        command does not walk up to it: without a workspace in the binding it works in the folder itself."""
        before = self.legacy()
        nested = self.ws / "nested" / "deeper"
        nested.mkdir(parents=True)
        with contextlib.chdir(nested), self.bound(A, lead("rA"), workspace=None):
            error = self.refused("TEAM_NOT_FOUND", api.status)
            self.assertEqual(Path(error.details["workspace"]), nested.resolve())
            api.init(text=A_TEXT)
            text = self.text(api.review_start("mission"), nested)
            self.assertEqual(Path(api.status()["workspace"]), nested.resolve())
        self.assertIn(A_TEXT, text)
        self.assertNotIn("Legacy", text)
        self.assertTrue(self.journal_of(A, nested).is_file())
        self.assertEqual((self.ws / ".os-optics" / "team" / "journal.jsonl").read_bytes(), before)
        # with the workspace in the binding (the host always sets it) the nested folder is irrelevant
        with contextlib.chdir(nested), self.bound(B, lead("rB")):
            api.init(text=B_TEXT)
            self.assertEqual(Path(api.status()["workspace"]), self.ws.resolve())
        self.assertTrue(self.journal_of(B).is_file())

    def test_sibling_folders_are_separate(self):
        left, right = self.tmp / "left", self.tmp / "right"
        left.mkdir()
        right.mkdir()
        with self.bound(A, lead("rA"), workspace=left):
            api.init(text=A_TEXT)
        with self.bound(A, lead("rA2"), workspace=right):
            api.init(text=B_TEXT)  # the same id in another workspace is another store
            text = self.text(api.review_start("mission"), right)
        self.assertIn(B_TEXT, text)
        self.assertNotIn(A_TEXT, text)
        self.assertTrue(self.journal_of(A, left).is_file() and self.journal_of(A, right).is_file())

    def test_an_explicit_other_workspace_is_refused(self):
        other = self.tmp / "other"
        other.mkdir()
        with self.bound(A, lead("rA")):
            error = self.refused("DESIGN_WORKSPACE_MISMATCH", api.init, text=A_TEXT, workspace=other)
            self.assertEqual(error.details["design"], A)
            code, _out, err = invoke(team_tool.main, ["init", "--text", A_TEXT, "--workspace", str(other)])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "DESIGN_WORKSPACE_MISMATCH"))
            self.assertEqual(api.init(text=A_TEXT, workspace=self.ws)["id"], "L1")  # the binding's own folder
        self.assertFalse((other / ".os-optics").exists())

    def test_a_malformed_binding_is_refused(self):
        for bad in ("../escape", "D-UPPER", "a/b"):
            with self.subTest(bad=bad), self.bound(bad, lead("rA")):
                self.refused("DESIGN_ID_INVALID", api.init, text=A_TEXT)
                self.refused("DESIGN_ID_INVALID", api.status)
                code, _out, err = invoke(team_tool.main, ["status"])
                self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "DESIGN_ID_INVALID"))
        with self.bound(A, lead("rA"), workspace="relative/ws"):
            self.refused("DESIGN_ID_INVALID", api.init, text=A_TEXT)
        self.assertEqual(list(self.ws.iterdir()), [])


class ContinuationTests(DesignCase):
    def test_a_second_conversation_continues_the_same_design(self):
        """Deliberate continuation: the host binds a new conversation to an existing design; it sees the design's
        requirement and record (no REQUIREMENT_FOREIGN inside a design), and its own pending reviews stay its own."""
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            api.ledger_add("user-change", "A change: f/4.5 is acceptable", source="user, turn 3")
            first = api.review_start("optical", focus="same question")
        with self.bound(A, lead("rA2")):
            self.refused("REQUIREMENT_EXISTS", api.init, text=A_TEXT)
            text = self.text(api.review_start("mission"))
            other = api.review_start("optical", focus="same question")
            self.assertEqual(api.review_start("optical", focus="same question")["id"], other["id"])
            status = api.status()
        self.assertIn(A_TEXT, text)
        self.assertIn("A change: f/4.5", text)
        self.assertNotEqual(other["id"], first["id"])
        self.assertEqual({r["id"]: r["started_by"]["root"] for r in status["observations"]["reviews"]},
                         {first["id"]: "rA", "R2": "rA2", other["id"]: "rA2"})

    def test_distinct_fresh_reviewers_per_kind(self):
        """Independence inside a design is the Kit's rule unchanged: one staff session for both reviews is flagged
        reviewer-not-fresh; two distinct fresh reviewers both count."""
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            rids = [api.review_start(kind)["id"] for kind in ("optical", "mission")]

        def review(rid: str, session: str):
            with self.bound(A, staff(session, "rA")):
                api.review_submit(rid, self.write(f"{rid}-initial.md", f"first of {rid}"), stage="initial")
                api.review_history(rid)
                api.review_submit(rid, self.write(f"{rid}-final.md", f"second of {rid}"), stage="final")

        review(rids[0], "st-same")
        review(rids[1], "st-same")
        with self.bound(A, lead("rA")):
            rows = {r["id"]: r for r in api.status()["observations"]["reviews"]}
        self.assertEqual((rows[rids[0]]["independent"], rows[rids[1]]["independent"]), (True, False))
        self.assertIn("reviewer-not-fresh", rows[rids[1]]["problems"])
        with self.bound(A, lead("rA")):
            again = [api.review_start(kind)["id"] for kind in ("optical", "mission")]
        review(again[0], "st-1")
        review(again[1], "st-2")
        with self.bound(A, lead("rA")):
            rows = {r["id"]: r for r in api.status()["observations"]["reviews"]}
        for rid in again:
            row = rows[rid]
            self.assertEqual((row["stage"], row["independent"], row["problems"], row["commits_since_start"],
                              row["mandate_changes_since_start"]), ("final", True, [], 0, 0))
            self.assertEqual(row["reviewer"]["design"], A)


class ReviewBasisTests(DesignCase):
    """Round 9 (Decision 2): ``team review start`` records what it reviews (``basis``: the working copy's branch, its
    head node and that node's Project hash) and ``team status`` counts commits since the start on that branch only."""

    def rows(self, design: str | None, actor: dict, **kwargs) -> dict:
        with self.bound(design, actor, **kwargs):
            return {r["id"]: r for r in api.status(**({} if design else {"workspace": self.ws}))["observations"][
                "reviews"]}

    @requires_engine
    def test_baseline_and_variant_bases_and_branch_scoped_counts(self):
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        wider = tf.write_json(self.tmp / "q.json", tf.radius_project(radius_mm=13.0))
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            base = tree.commit(str(project), message="A base")
            baseline = api.review_start("optical")
        self.assertEqual(baseline["basis"], {"branch": None, "node": base["node_id"],
                                             "project_hash": base["project_hash"]})
        self.assertTrue(base["project_hash"])
        with self.bound(A, lead("rA2"), variant="aspheric"):
            fresh = api.review_start("optical")  # the variant has no commit yet: nothing of its own to review
            self.assertEqual(fresh["basis"], {"branch": "aspheric", "node": None, "project_hash": None})
            self.assertFalse(fresh["reused"])
            wide = tree.commit(str(wider), message="aspheric: wider")
            self.assertEqual(wide["branch"], "aspheric")
            variant = api.review_start("optical")
        self.assertNotEqual(variant["id"], fresh["id"], "another basis is another review, never a reused one")
        self.assertEqual(variant["basis"], {"branch": "aspheric", "node": wide["node_id"],
                                            "project_hash": wide["project_hash"]})
        rows = self.rows(A, lead("rA"))
        self.assertEqual(rows[baseline["id"]]["basis"], baseline["basis"])
        # the variant's commit is not on the baseline: the baseline review still covers its branch
        self.assertEqual(rows[baseline["id"]]["commits_since_start"], 0)
        self.assertEqual(rows[fresh["id"]]["commits_since_start"], 1)
        self.assertEqual(rows[variant["id"]]["commits_since_start"], 0)
        with self.bound(A, lead("rA")):
            observations = api.status()["observations"]
            self.assertEqual(observations["design_commits"], 2)
            tree.commit(str(wider), message="baseline: wider too")
        rows = self.rows(A, lead("rA"))
        self.assertEqual([rows[r["id"]]["commits_since_start"] for r in (baseline, fresh, variant)], [1, 1, 0])
        # the fresh review had no Project to compare with: never a guess
        self.assertEqual([rows[r["id"]]["project_changes_since_start"] for r in (baseline, fresh, variant)],
                         [1, None, 0])
        self.assertEqual([rows[r["id"]]["head_is_reviewed_project"] for r in (baseline, fresh, variant)],
                         [False, None, True])

    @requires_engine
    def test_project_changes_count_only_commits_that_change_the_reviewed_project(self):
        """os-optics-harness#58: a commit after the review that keeps the reviewed Project (a report or README edit,
        a ledger entry) is a commit since the start but no project change; a design commit is both, and a commit that
        restores the reviewed Project counts no change."""
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        wider = tf.write_json(self.tmp / "q.json", tf.radius_project(radius_mm=13.0))
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            tree.commit(str(project), message="A base")
            rid = api.review_start("optical")["id"]
            report = tree.commit(str(project), message="report: final write-up")
        self.assertTrue(report["created"], report)
        row = self.rows(A, lead("rA"))[rid]
        self.assertEqual((row["commits_since_start"], row["project_changes_since_start"]), (1, 0))
        with self.bound(A, lead("rA")):
            tree.commit(str(wider), message="A wider")
        row = self.rows(A, lead("rA"))[rid]
        self.assertEqual((row["commits_since_start"], row["project_changes_since_start"]), (2, 1))
        self.assertIs(row["head_is_reviewed_project"], False)
        with self.bound(A, lead("rA")):
            tree.commit(str(project), message="A back to the reviewed radius")
        row = self.rows(A, lead("rA"))[rid]
        self.assertEqual((row["commits_since_start"], row["project_changes_since_start"]), (3, 1))
        self.assertIs(row["head_is_reviewed_project"], True, "the count stays, the head is the reviewed Project again")

    @requires_engine
    def test_project_changes_are_null_when_a_commit_project_cannot_be_read(self):
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            tree.commit(str(project), message="A base")
            rid = api.review_start("optical")["id"]
            later = tree.commit(str(project), message="report")["node_id"]
        read_events, read_node = TreeStore.read_events, TreeStore.read_node

        def events(store, after_seq=0):  # a commit recorded without its Project hash
            return [{k: v for k, v in e.items() if k != "project_hash"} for e in read_events(store, after_seq)]

        def node(store, node_id):
            if node_id == later:
                raise wc.WorkflowError("TREE_OBJECT_MISSING", "gone")
            return read_node(store, node_id)

        with mock.patch.object(TreeStore, "read_events", events), mock.patch.object(TreeStore, "read_node", node):
            row = self.rows(A, lead("rA"))[rid]
        self.assertEqual((row["commits_since_start"], row["project_changes_since_start"]), (1, None))
        with mock.patch.object(TreeStore, "read_events", events):  # the node's own hash stands in for the event's
            row = self.rows(A, lead("rA"))[rid]
        self.assertEqual((row["commits_since_start"], row["project_changes_since_start"]), (1, 0))

    @requires_engine
    def test_unbound_basis_is_the_workspace_head(self):
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        with self.bound(None, lead("rU")):
            api.init(text=LEGACY_TEXT, workspace=self.ws)
            empty = api.review_start("mission", workspace=self.ws)
            node = tree.commit(str(project), workspace=self.ws, message="first")
            started = api.review_start("optical", workspace=self.ws)
        self.assertEqual(empty["basis"], {"branch": None, "node": None, "project_hash": None})
        self.assertEqual(started["basis"], {"branch": None, "node": node["node_id"],
                                            "project_hash": node["project_hash"]})
        rows = self.rows(None, lead("rU"))
        self.assertEqual((rows[empty["id"]]["commits_since_start"], rows[started["id"]]["commits_since_start"]),
                         (1, 0))

    @requires_engine
    def test_a_retry_reuses_its_review_only_on_the_same_basis(self):
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        wider = tf.write_json(self.tmp / "q.json", tf.radius_project(radius_mm=13.0))
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            tree.commit(str(project), message="A base")
            first = api.review_start("optical")
            again = api.review_start("optical")
            tree.commit(str(wider), message="A wider")
            moved = api.review_start("optical")
        self.assertEqual((again["id"], again["reused"]), (first["id"], True))
        self.assertEqual(moved["reused"], False)
        self.assertNotEqual(moved["basis"]["node"], first["basis"]["node"])

    @requires_engine
    def test_moving_the_branch_to_another_version_is_a_change_since_the_review(self):
        """A roll-back or fast-forward (``node ref``) puts another version on the reviewed branch without a commit: the
        review no longer covers the branch."""
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        wider = tf.write_json(self.tmp / "q.json", tf.radius_project(radius_mm=13.0))
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            first = tree.commit(str(project), message="A base")["node_id"]
            tree.commit(str(wider), message="A wider")
            rid = api.review_start("optical")["id"]
        self.assertEqual(self.rows(A, lead("rA"))[rid]["commits_since_start"], 0)
        with self.bound(A, lead("rA")):
            tree.set_ref("s1", first)
        row = self.rows(A, lead("rA"))[rid]
        self.assertEqual((row["commits_since_start"], row["project_changes_since_start"]), (1, 1))

    @requires_engine
    def test_a_move_keeps_its_project_when_its_node_can_no_longer_be_read(self):
        """The branch and HEAD moved through a node that is gone: their events still say which Project that was."""
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        wider = tf.write_json(self.tmp / "q.json", tf.radius_project(radius_mm=13.0))
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            other = tree.commit(str(wider), message="wider")["node_id"]
            first = tree.commit(str(project), message="base")["node_id"]
            named = tree.commit(str(project), branch="named", message="named")["node_id"]
            baseline = api.review_start("optical")["id"]
        with self.bound(A, lead("rA2"), variant="named"):
            variant = api.review_start("optical")["id"]
        with self.bound(A, lead("rA")):
            tree.set_ref("named", other)
            tree.set_ref("named", named)
            tree.checkout(other, self.tmp / "detached.json")
            tree.checkout("s1", self.tmp / "back.json")
        read_node = TreeStore.read_node

        def node(store, node_id):
            if node_id == other:
                raise wc.WorkflowError("TREE_OBJECT_MISSING", "gone")
            return read_node(store, node_id)

        with mock.patch.object(TreeStore, "read_node", node):
            rows = self.rows(A, lead("rA"))
        self.assertNotEqual(first, other)
        for rid in (baseline, variant):
            row = rows[rid]
            self.assertEqual((row["commits_since_start"], row["project_changes_since_start"],
                              row["head_is_reviewed_project"]), (2, 1, True), rid)

    @requires_engine
    def test_a_side_variant_is_no_change_of_a_detached_baseline(self):
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        wider = tf.write_json(self.tmp / "q.json", tf.radius_project(radius_mm=13.0))
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            node = tree.commit(str(project), message="base")["node_id"]
            tree.checkout(node, self.tmp / "detached.json")
            rid = api.review_start("optical")["id"]
        with self.bound(A, lead("rA2"), variant="side"):
            tree.commit(str(wider), message="a side variant")
        row = self.rows(A, lead("rA"))[rid]
        self.assertEqual((row["commits_since_start"], row["project_changes_since_start"],
                          row["head_is_reviewed_project"]), (0, 0, True))

    @requires_engine
    def test_only_status_reads_the_projects_of_past_versions(self):
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            past = tree.commit(str(project), message="base")["node_id"]
            tree.commit(str(project), message="report")
        read_events, read_node, seen = TreeStore.read_events, TreeStore.read_node, []

        def events(store, after_seq=0):  # an earlier kit's: a version is known by its node only
            return [{k: v for k, v in e.items() if k != "project_hash"} for e in read_events(store, after_seq)]

        def node(store, node_id):
            seen.append(node_id)
            return read_node(store, node_id)

        with mock.patch.object(TreeStore, "read_events", events), mock.patch.object(TreeStore, "read_node", node), \
                self.bound(A, lead("rA")):
            api.review_start("optical")
            api.route_open("wide", intent="wider plane")
            self.assertNotIn(past, seen)
            api.status()
            self.assertIn(past, seen)

    @requires_engine
    def test_a_review_recorded_before_bases_counts_every_commit(self):
        project = tf.write_json(self.tmp / "p.json", tf.radius_project())
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            rid = api.review_start("optical")["id"]
        journal = self.journal_of(A)
        lines = []
        for line in journal.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            event.pop("basis", None)
            lines.append(json.dumps(event, sort_keys=True, separators=(",", ":")))
        journal.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with self.bound(A, lead("rA"), variant="other"):
            tree.commit(str(project), message="on a variant")
        row = self.rows(A, lead("rA"))[rid]
        self.assertEqual((row["basis"], row["commits_since_start"], row["project_changes_since_start"]), (None, 1, None))


class UnscopedTests(DesignCase):
    def test_the_workspace_wide_record_is_reported_never_written(self):
        before = self.legacy()
        with self.bound(A, lead("rA")):
            error = self.refused("TEAM_NOT_FOUND", api.status)
            self.assertEqual((error.details["design"], error.details["unscoped"]), (A, {"exists": True}))
            api.init(text=A_TEXT)
            api.ledger_add("criterion", "A criterion")
            api.route_open("kep", intent="two groups")
            api.task_open("t1", mandate="explore kep")
            texts = [self.text(api.review_start(kind)) for kind in ("optical", "mission")]
            texts.append(self.text(api.brief("lead")))
            entries = [e["text"] for e in api.ledger_list(all=True)["entries"]]
            status = api.status()
        for text in texts:
            self.assertNotIn("Legacy", text)
            self.assertNotIn("legacy criterion", text)
        self.assertEqual(entries, [A_TEXT, "A criterion"])
        self.assertEqual((status["design"], status["unscoped"]), (A, {"exists": True}))
        self.assertEqual([r["id"] for r in status["observations"]["reviews"]], ["R1", "R2"])
        self.assertEqual((self.ws / ".os-optics" / "team" / "journal.jsonl").read_bytes(), before)
        # unbound, the workspace-wide record is the store, as before
        with self.bound(None, lead("r-legacy")):
            status = api.status(workspace=self.ws)
        self.assertEqual((status["design"], status["unscoped"]), (None, {"exists": True}))
        self.assertEqual(status["observations"]["requirements_in_force"]["requirement"], 1)

    def test_task_skills_belong_to_the_design(self):
        with self.bound(A, lead("rA")):
            api.init(text=A_TEXT)
            made = api.skill_new("a-tip", scope="task", description="A tip", method="do a")
            project = api.skill_new("shared-tip", scope="project", description="Shared tip", method="do s")
        self.assertTrue(Path(made["path"]).is_relative_to(ds.design_dir(self.ws, A) / "team" / "skills"))
        self.assertTrue(Path(project["path"]).is_relative_to(self.ws / ".os-optics" / "skills"))
        with self.bound(B, lead("rB")):
            names = {(row["scope"], row["name"]) for row in api.skill_list()["skills"]}
        self.assertEqual(names, {("project", "shared-tip")})


class ForeignRequirementTests(DesignCase):
    """Standalone (no design binding): another conversation's requirement never reaches a brief."""

    def test_another_conversation_is_refused_briefs(self):
        self.legacy(root="rA")
        with self.bound(None, lead("rB")):
            for fn, args in ((api.review_start, ("mission",)), (api.review_start, ("optical",)),
                             (api.brief, ("lead",)), (api.brief, ("optical-staff",))):
                error = self.refused("REQUIREMENT_FOREIGN", fn, *args, workspace=self.ws)
                self.assertEqual(error.details["id"], "L1")
                self.assertNotIn("Legacy", str(error))
            code, _out, err = invoke(team_tool.main, ["review", "start", "mission", "--workspace", str(self.ws)])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "REQUIREMENT_FOREIGN"))
            api.status(workspace=self.ws)  # observations and the ledger are not briefs
        reviews = api.status(workspace=self.ws)["observations"]["reviews"]
        self.assertEqual(len(reviews), 1)
        for actor in (lead("rA"), staff("st-1", "rA"), {"session": "s-only"}, None):
            with self.subTest(actor=actor), self.bound(None, actor):
                self.assertEqual(api.brief("lead", workspace=self.ws)["status"], "COMPLETED")

    def test_another_conversation_cannot_reach_the_history_through_a_review_id(self):
        """A review id from ``team status`` is no way in: submitting to it and its stage-two history (the whole
        requirement and ledger) are refused to another conversation, and nothing is recorded."""
        journal = self.legacy(root="rA")
        judgement = self.write("initial.md", "B's initial judgement")
        with self.bound(None, lead("rB")):
            rid = api.status(workspace=self.ws)["observations"]["reviews"][0]["id"]
            self.refused("REQUIREMENT_FOREIGN", api.review_submit, rid, judgement, stage="initial", workspace=self.ws)
            self.refused("REQUIREMENT_FOREIGN", api.review_history, rid, workspace=self.ws)
            code, _out, err = invoke(team_tool.main, ["review", "history", rid, "--workspace", str(self.ws)])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "REQUIREMENT_FOREIGN"))
        self.assertEqual((self.ws / ".os-optics" / "team" / "journal.jsonl").read_bytes(), journal)
        self.assertFalse(list((self.ws / ".os-optics" / "team").rglob("brief-history.md")))
        self.assertFalse(list((self.ws / ".os-optics" / "team").rglob("initial.md")))
        with self.bound(None, staff("st-1", "rA")):  # the owning conversation's reviewer is unchanged
            api.review_submit(rid, judgement, stage="initial", workspace=self.ws)
            self.assertIn(LEGACY_TEXT, self.text(api.review_history(rid, workspace=self.ws)))

    def test_a_requirement_without_a_conversation_is_unchanged(self):
        with self.bound(None, {"session": "s-old"}):
            api.init(text=LEGACY_TEXT, workspace=self.ws)
        with self.bound(None, lead("rB")):
            self.assertIn(LEGACY_TEXT, self.text(api.review_start("mission", workspace=self.ws)))


class StoreTests(DesignCase):
    def test_store_paths(self):
        with self.bound(A, lead("rA")):
            store = TeamStore()
        self.assertEqual((store.design, store.workspace), (A, self.ws.resolve()))
        self.assertEqual(store.root, ds.design_dir(self.ws.resolve(), A) / "team")
        self.assertEqual(store.lock_path, store.root / "LOCK")
        store = TeamStore(self.ws)
        self.assertEqual((store.design, store.root), (None, self.ws.resolve() / ".os-optics" / "team"))


if __name__ == "__main__":
    unittest.main()
