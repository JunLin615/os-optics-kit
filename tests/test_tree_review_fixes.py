"""The defects the review of the requirement tree found (KREVIEW: store-1 ... store-4, contract-1 ... contract-10,
logic-1 ... logic-11), one test each, and what HEAD means for a process bound to a solution: each test fails on the
tree core as it was merged (e2a4134) and passes now."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest import mock

from tests import tree_fixtures as tf
from tests.test_tree_solutions import Hand
from tests.workflow_fixtures import TempDir, invoke, requires_engine

from os_optics_kit import design_scope as ds, node_tool, requirement_tool, tree, viewer_tool
from os_optics_kit import workflow_common as wc
from os_optics_kit.team import store as team_store
from os_optics_kit.tree import api, solutions as sol, store as st

DOT = "\u00b7"
A = "d-aaaaaaaaaaaa"


class ReviewCase(unittest.TestCase):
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
        self.wide = tf.store_dir(self.ws)

    @contextlib.contextmanager
    def bound(self, design: str = A, *, variant: str | None = None, session: str = "ses_lead"):
        saved = {name: os.environ.get(name) for name in (*ds.BINDING_ENVS, "DSH_SESSION_ID")}
        for name in ds.BINDING_ENVS:
            os.environ.pop(name, None)
        os.environ[ds.DESIGN_ENV], os.environ[ds.WORKSPACE_ENV] = design, str(self.ws)
        os.environ["DSH_SESSION_ID"] = session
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

    def project(self, name: str, radius_mm: float = 12.5) -> Path:
        return tf.write_json(self.tmp / "in" / f"{name}.json", tf.radius_project(radius_mm))

    def commit(self, name: str, radius_mm: float, **kwargs) -> dict:
        kwargs.setdefault("message", name)
        return tree.commit(str(self.project(name, radius_mm)), **kwargs)

    def cli(self, *args) -> tuple[int, dict | None, dict | None]:
        code, out, err = invoke(node_tool.main, [*map(str, args)])
        return code, out, (json.loads(err) if err.strip() else None)

    def legacy_design(self, design: str = A) -> st.TreeStore:
        """A requirement's tree as an earlier kit's init left it: HEAD names 'main', which has no node."""
        store = st.TreeStore(self.ws, design=design)
        store.init()
        store.head_path.parent.mkdir(parents=True, exist_ok=True)
        store.head_path.write_bytes(b"ref: refs/heads/main\n")
        return store

    def hand(self) -> tuple[Hand, dict[str, str]]:
        """A workspace-wide tree by hand: s1 a1-a2-a3, b2 one node from a2 with a record (engine-free)."""
        hand = Hand(self.ws)
        ids = {"a1": hand.commit("s1", "a1")}
        ids["a2"] = hand.commit("s1", "a2")
        ids["a3"] = hand.commit("s1", "a3")
        store = st.open_store(self.ws, design=None)
        api._publish_record(store, sol.solution_record("b2", title=None, start=ids["a2"], actor=None,
                                                       origin="start"))
        ids["b1"] = hand.commit("b2", "b1", ids["a2"])
        (self.wide / "refs" / "HEAD").write_bytes(b"ref: refs/heads/s1\n")
        return hand, ids


# --------------------------------------------------------------------------------------------- store

class ReadRetryTests(ReviewCase):
    def test_a_record_read_while_another_process_replaces_it_is_read_again(self):
        """store-1: on Windows a read that meets the atomic replace of current.json or design.json is refused for a
        moment; it was taken for "no current requirement"."""
        record = ds.create_requirement(self.ws, name="Alpha")
        ds.write_current(self.ws, record["id"], "s1")
        real = Path.read_text
        refused: list[str] = []

        def flaky(path, *args, **kwargs):
            if path.name in (ds.CURRENT_FILE, ds.DESIGN_FILE) and len(refused) < 4:
                refused.append(path.name)
                raise PermissionError(13, "The process cannot access the file", str(path))
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", flaky):
            chosen = ds.read_current(self.ws)
            store = st.open_tree(self.ws, empty=True)
        self.assertEqual((chosen or {}).get("requirement"), record["id"])
        self.assertEqual((store.design, store.solution), (record["id"], "s1"))
        self.assertGreaterEqual(len(refused), 4)
        self.assertIsNone(ds.read_current(self.tmp / "elsewhere"), "an absent file still reads as none at once")


@requires_engine
class VariantHeadTests(ReviewCase):
    def test_a_variant_commit_leaves_an_existing_head_alone(self):
        """store-2 (1): an earlier kit's tree, HEAD -> main with no node. A variant's commit moved HEAD to its own
        branch, and the baseline conversation (no variant) then committed onto the variant's solution."""
        self.legacy_design()
        with self.bound(variant="b2", session="ses_b"):
            variant = self.commit("b2 first", 11.0)
        store = st.TreeStore(self.ws, design=A)
        self.assertEqual((variant["solution"], store.read_head()), ("b2", "ref: refs/heads/main"))
        with self.bound(session="ses_a"):
            baseline = self.commit("baseline", 12.5)
        self.assertEqual((baseline["solution"], baseline["parents"]), ("main", []))
        self.assertEqual(sorted(store.branches()), ["b2", "main"])
        with self.bound(session="ses_a"):
            verified = tree.verify(engine=False)
        self.assertIs(verified["ok"], True, verified)

    def test_the_baseline_is_refused_the_solution_another_conversation_was_bound_to(self):
        """store-2 (2): a new tree whose first node a variant made: HEAD names that solution, and a conversation
        bound without a solution of its own would continue it. Refused, with the --branch to give."""
        with self.bound(variant="b2", session="ses_b"):
            self.commit("b2 first", 11.0)
        with self.bound(session="ses_a"):
            error = self.refused("VARIANT_BASELINE_PROTECTED", self.commit, "baseline", 12.5)
            self.assertIn("--branch main", str(error))
            self.assertEqual(error.details["suggested"], "main")
            made = self.commit("baseline", 12.5, branch="main")
            self.assertEqual((made["solution"], made["forked_from"]["solution"]), ("main", "b2"),
                             "a new solution named without a parent forks from HEAD's node, and says so")
            again = self.commit("baseline 2", 12.0, branch="main")
            self.assertEqual(again["parents"], [made["node_id"]])


class MilestoneGcTests(ReviewCase):
    def test_a_milestone_left_behind_by_a_rewind_is_not_collected(self):
        """store-3: a node committed on purpose is a milestone by its provenance alone; gc removed it once its
        solution was moved back past it."""
        hand = Hand(self.ws)
        a1 = hand.commit("s1", "a1")
        a2 = hand.commit("s1", "a2")
        a3 = hand.commit("s1", "a3 accepted design")
        run = hand.commit("s1", "a run", auto=True)
        tf.write_ref(self.ws, "s1", a2)  # moved back: a3 and the run are on no line now
        (self.wide / "refs" / "HEAD").write_bytes(b"ref: refs/heads/s1\n")
        tf.age_store(self.ws)
        report = tree.gc(grace_s=0, workspace=self.ws, requirement=None)
        self.assertEqual(report["removed"]["nodes"], 1)
        self.assertFalse(tf.node_path(self.ws, run).exists(), "a node only a run made goes")
        self.assertTrue(tf.node_path(self.ws, a3).exists(), "the milestone stays")
        status = tree.status(workspace=self.ws, requirement=None)
        self.assertIn(f"s1{DOT}3", [m["label"] for m in status["solutions"][0]["milestones"]])
        api.mark(a3, "milestone", on=False, workspace=self.ws, requirement=None)
        tf.age_store(self.ws)
        self.assertEqual(tree.gc(grace_s=0, workspace=self.ws, requirement=None)["removed"]["nodes"], 1,
                         "withdrawn, it is collected like any other unreachable node")
        self.assertFalse(tf.node_path(self.ws, a3).exists())
        self.assertTrue(tf.node_path(self.ws, a1).exists())


# --------------------------------------------------------------------------------------------- contract

@requires_engine
class LinkTests(ReviewCase):
    def test_an_unbound_commit_links_the_attempt_that_published_its_run(self):
        """contract-1: outside a host the attempt names no requirement, the commit's tree is a requirement's; the
        attempt was never linked."""
        from os_optics_kit.live import adopt

        project = tf.write_json(self.ws / "beam" / "project.json", tf.radius_project(12.5))
        run = tf.run_project(project, self.ws / "beam" / "output")
        published = adopt.adopt_run(run, project, environ={k: v for k, v in os.environ.items()
                                                           if not k.startswith("DSH_")})
        self.assertEqual(published["status"], "PUBLISHED", published)
        made = tree.commit(str(project), run=str(run), workspace=self.ws, message="baseline")
        self.assertTrue(made["requirement_created"]["created"])
        self.assertEqual(made["linked_attempt"], f"{published['case']}/{published['attempt']}")

    def test_a_run_of_a_moved_or_copied_workspace_is_linked_too(self):
        """The attempt records its run by an absolute path, which names the workspace's former place."""
        from os_optics_kit.live import adopt, registry
        from os_optics_kit.live.channel import workspace_channel

        old = self.ws / "old"
        (old / ".os-optics" / "designs").mkdir(parents=True)
        project = tf.write_json(old / "beam" / "project.json", tf.radius_project(12.5))
        run = tf.run_project(project, old / "beam" / "output")
        published = adopt.adopt_run(run, project, environ={k: v for k, v in os.environ.items()
                                                           if not k.startswith("DSH_")})
        self.assertEqual(published["status"], "PUBLISHED", published)
        case, attempt = published["case"], published["attempt"]
        shutil.copytree(old, self.ws / "copy")
        old.rename(self.ws / "moved")
        for name in ("moved", "copy"):
            with self.subTest(workspace=name):
                ws = self.ws / name
                made = tree.commit(str(ws / "beam" / "project.json"), run=str(ws / "beam" / "output"), workspace=ws,
                                   message="baseline")
                self.assertEqual(made["linked_attempt"], f"{case}/{attempt}")
                self.assertEqual(registry.read_end(workspace_channel(ws), case, attempt)["node_id"], made["node_id"])

    def test_a_copy_commits_the_run_left_in_the_workspace_it_was_copied_from(self):
        """The run named by the very path its attempt recorded is still that attempt's, also when the copy did not
        take it along; the former workspace is only read."""
        from os_optics_kit.live import adopt, registry
        from os_optics_kit.live.channel import workspace_channel

        old, copy = self.ws / "old", self.ws / "copy"
        (old / ".os-optics" / "designs").mkdir(parents=True)
        project = tf.write_json(old / "beam" / "project.json", tf.radius_project(12.5))
        run = tf.run_project(project, old / "beam" / "output")
        published = adopt.adopt_run(run, project, environ={k: v for k, v in os.environ.items()
                                                           if not k.startswith("DSH_")})
        case, attempt = published["case"], published["attempt"]
        shutil.copytree(old, copy, ignore=shutil.ignore_patterns("output"))
        made = tree.commit(str(copy / "beam" / "project.json"), run=str(run), workspace=copy, message="baseline")
        self.assertEqual(made["linked_attempt"], f"{case}/{attempt}")
        self.assertEqual(registry.read_end(workspace_channel(copy), case, attempt)["node_id"], made["node_id"])
        self.assertIsNone(registry.read_end(workspace_channel(old), case, attempt).get("node_id"))


class WorkspaceFindingTests(ReviewCase):
    @requires_engine
    def test_a_workspace_that_only_has_requirements_is_found_from_a_subfolder(self):
        """contract-2: a first commit outside a host writes current.json and designs/, never .os-optics/VERSION;
        `viewer --tree` and the team store looked for VERSION only, and the refusal sent the caller back to the
        commit that had just worked."""
        record = ds.create_requirement(self.ws, name="Alpha")
        ds.write_current(self.ws, record["id"], None)
        st.open_store(self.ws, create=True, design=record["id"])
        sub = self.ws / "beam" / "deep"
        sub.mkdir(parents=True)
        project = tf.write_json(sub / "project.json", tf.radius_project(12.5))
        spec = mock.Mock(project_path=project, input_path=project)
        self.assertEqual(viewer_tool._tree_workspace("", spec), self.ws.resolve())
        with contextlib.chdir(sub):
            self.assertEqual(team_store.find_workspace().resolve(), self.ws.resolve())
        empty = self.tmp / "empty"
        empty.mkdir()
        with contextlib.chdir(empty):
            error = self.refused("TREE_NOT_FOUND", viewer_tool._tree_workspace, str(empty), spec)
            self.assertIn("node commit <project.json>", str(error))
            self.assertIn("live run <project.json>", str(error))
            # PATH outside any workspace: the workspace of the current directory (none here: refused, not created)
            outside = tf.write_json(self.tmp / "loose" / "project.json", tf.radius_project(12.5))
            loose = mock.Mock(project_path=outside, input_path=outside)
            self.refused("TREE_NOT_FOUND", viewer_tool._tree_workspace, "", loose)
            self.assertFalse((empty / ".os-optics").exists())
        with contextlib.chdir(sub):  # ... and from inside the workspace, that workspace
            self.assertEqual(viewer_tool._tree_workspace("", loose), self.ws.resolve())
        # a read in a workspace with requirements and no current one names how to choose, not 'node commit'
        ds.current_path(self.ws).unlink()
        # the viewer still opens it: requirement trees only, no current one, no workspace-wide tree (the newest)
        self.assertFalse((self.ws / ".os-optics" / "VERSION").exists())
        self.assertEqual(viewer_tool._tree_workspace("", spec), self.ws.resolve())
        self.assertEqual(viewer_tool._tree_workspace(str(self.ws), spec), self.ws.resolve())
        # a requirement registered with no node yet: refused with the step that makes the first node
        bare = self.tmp / "bare"
        bare.mkdir()
        ds.create_requirement(bare, name="Bare")
        error = self.refused("TREE_NOT_FOUND", viewer_tool._tree_workspace, str(bare), spec)
        self.assertIn("node commit <project.json>", str(error))
        # under a host the binding's workspace is the default, wherever PATH is
        with mock.patch.dict(os.environ, {"DSH_OSO_DESIGN_ID": record["id"],
                                          "DSH_OSO_DESIGN_WORKSPACE": str(self.ws.resolve())}):
            self.assertEqual(viewer_tool._tree_workspace("", loose), self.ws.resolve())
        error = self.refused("TREE_NOT_FOUND", tree.status, workspace=self.ws)
        self.assertIn("requirement use", str(error))
        self.assertNotIn("creates one", str(error))


class StartedSolutionTests(ReviewCase):
    def test_a_solution_started_on_the_workspace_wide_tree_is_the_one_the_next_commit_writes(self):
        """contract-3: the workspace-wide tree has no current.json; `solution start` said nothing and the next
        commit landed on the solution HEAD named."""
        _hand, ids = self.hand()
        started = tree.solution_start("c3", start="s1", workspace=self.ws)
        self.assertEqual((started["current"], started.get("next")), (True, None))
        self.assertEqual(tf.read_head(self.ws), "ref: refs/heads/c3\n")
        self.assertEqual(api._default_target(st.open_tree(self.ws)), "c3")
        self.assertEqual(tree.log(workspace=self.ws)["nodes"][0]["node_id"], ids["a3"],
                         "before its first node HEAD is the node it starts from")
        verified = tree.verify(workspace=self.ws, engine=False)
        self.assertIs(verified["ok"], True, verified)
        self.assertEqual(tree.solution_list(workspace=self.ws)["current"], "c3")

    def test_a_started_requirement_that_is_not_current_says_how_to_commit_to_it(self):
        record = ds.create_requirement(self.ws, name="Other")
        started = tree.solution_start("x", workspace=self.ws, requirement=record["id"])
        self.assertIs(started["current"], False)
        self.assertIn(f"--branch x --requirement {record['id']}", started["next"])
        self.assertIn(f"requirement use {record['id']} --solution x", started["next"])


@requires_engine
class BoundStartTests(ReviewCase):
    def test_a_bound_conversation_is_told_it_stays_on_its_solution(self):
        """contract-4: inside a host bound to s1, `solution start` succeeded with no guidance; the refusal of a later
        commit to it called the conversation's own new solution another working copy's baseline."""
        with self.bound(variant="s1"):
            self.commit("s1 base", 12.5)
            started = tree.solution_start("asphere", start="s1", title="Custom asphere")
            self.assertEqual((started["current"], started["bound"]), (False, "s1"))
            self.assertIn("stays bound to solution 's1'", started["next"])
            self.assertIn("`requirement` tool (action solution)", started["next"])
            self.assertEqual(self.commit("s1 next", 12.0)["solution"], "s1")
            self.commit("asphere 1", 11.0, branch="asphere")
            error = self.refused("VARIANT_BASELINE_PROTECTED", self.commit, "asphere 2", 10.5, branch="asphere")
        self.assertEqual(str(error), f"you are bound to solution 's1' of requirement {A}; 'asphere' is another "
                                     "solution: commit without --branch, or change solution with the host's "
                                     "`requirement` tool (action solution)")


class StatusBoundsTests(ReviewCase):
    def many(self, solutions: int, nodes: int, metrics: bool = True) -> Hand:
        item = [{"id": "spot", "metric": "spot_radius", "value": 0.02, "unit": "mm", "bounds": {"maximum": 0.03},
                 "value_kind": "EXACT", "status": "PASS"}]
        hand = Hand(self.ws)
        for index in range(solutions):
            for step in range(nodes):
                hand.commit(f"x{index:03d}", f"x{index}-{step}", metrics=item if metrics else None)
        return hand

    def test_the_newest_solutions_get_the_metric_reads_first(self):
        """contract-5: the document's read budget went to the oldest solutions; the newest (the current one among
        them) read metrics: null, and asking for one solution did not help."""
        self.many(4, 3)
        with mock.patch.object(sol, "METRIC_READS", 6), mock.patch.object(sol, "METRIC_NODES", 3):
            document = tree.status(workspace=self.ws)
            alone = tree.status(solution="x000", workspace=self.ws)
        by = {s["name"]: s for s in document["solutions"]}
        self.assertEqual({name: (s["metrics"] or {}).get("scanned") for name, s in by.items()},
                         {"x000": None, "x001": None, "x002": 3, "x003": 3})
        self.assertEqual({name: s.get("metrics_skipped", False) for name, s in by.items()},
                         {"x000": True, "x001": True, "x002": False, "x003": False})
        self.assertEqual(alone["solutions"][0]["metrics"]["scanned"], 3)

    def test_a_solution_past_the_bound_of_the_document_is_found_by_name(self):
        """contract-6 / logic-7: a tree of more than 200 solutions; asking for one that was cut said it did not
        exist while listing it; the current solution could be missing from the document."""
        self.many(203, 1, metrics=False)
        document = tree.status(workspace=self.ws)
        self.assertEqual((document["truncated"], document["counts"]["solutions"], len(document["solutions"])),
                         (True, 203, 200))
        listed = {s["name"] for s in document["solutions"]}
        cut = sorted({f"x{index:03d}" for index in range(203)} - listed)
        self.assertEqual(cut, ["x000", "x001", "x002"], "the least recently active ones")
        one = tree.status(solution="x000", workspace=self.ws)
        self.assertEqual([s["name"] for s in one["solutions"]], ["x000"])
        (self.wide / "refs" / "HEAD").write_bytes(b"ref: refs/heads/x001\n")
        kept = tree.status(workspace=self.ws)
        self.assertEqual(kept["current"], "x001")
        self.assertIn("x001", {s["name"] for s in kept["solutions"]}, "the current solution is always listed")
        self.refused("SOLUTION_NOT_FOUND", tree.status, solution="nope", workspace=self.ws)


class VerifyDamageTests(ReviewCase):
    def test_verify_reports_damage_and_never_raises_for_it(self):
        """logic-1 / contract-7: a branch file that is not 64 hex and LF, and a damaged node named by REF, made
        verify exit 4 with no report; `requirement use` refused on one damaged ref."""
        _hand, ids = self.hand()
        tf.ref_path(self.ws, "s1").write_bytes(b"garbage\n")
        whole = tree.verify(workspace=self.ws, engine=False)
        self.assertIs(whole["ok"], False)
        self.assertIn(("TREE_OBJECT_CORRUPT", "s1"), [(p["code"], p.get("ref")) for p in whole["refs"]["problems"]])
        self.assertEqual(whole["checked"], 4)
        one = tree.verify(solution="s1", workspace=self.ws, engine=False)
        self.assertIs(one["ok"], False, "a damaged branch is no solution without a node")
        code, out, err = self.cli("verify", "--no-engine", "--workspace", self.ws)
        self.assertEqual((code, out["ok"]), (1, False), err)
        tf.ref_path(self.ws, "s1").write_bytes(f"{ids['a3']}\n".encode())
        tf.node_path(self.ws, ids["a2"]).write_bytes(b"{}")
        for ref in (ids["a2"], ids["a2"][:10], "s1~1", "s1~2"):
            with self.subTest(ref=ref):
                found = tree.verify(ref, workspace=self.ws, engine=False)
                self.assertIs(found["ok"], False)
                self.assertEqual(found["nodes"][-1]["node"], "TREE_OBJECT_CORRUPT")
        self.refused("REF_NOT_FOUND", tree.verify, "nope", workspace=self.ws, engine=False)
        # a label is no reference: the refusal says what to give instead
        error = self.refused("REF_NOT_FOUND", tree.show, f"s1{DOT}3", workspace=self.ws)
        self.assertIn(f"a label such as s1{DOT}3 is not a reference: give the node_id that 'node log SOLUTION' "
                      "lists beside it (SOLUTION~N counts back from the solution's newest node)", str(error))
        # requirement use names the solutions it can read, whatever one damaged ref holds
        record = ds.create_requirement(self.ws, name="R")
        staged = self.tmp / "staged"
        synthetic = tf.Synthetic(staged)
        node = synthetic.node("r1")
        tf.write_ref(staged, "s1", node)
        tf.write_ref(staged, "bad", node)
        tf.ref_path(staged, "bad").write_bytes(b"")
        target = ds.design_dir(self.ws, record["id"])
        for entry in tf.store_dir(staged).iterdir():
            entry.rename(target / entry.name)
        code, out, err = invoke(requirement_tool.main, ["use", record["id"], "--workspace", str(self.ws)])
        self.assertEqual(code, 0, err)

    @requires_engine
    def test_a_lost_or_damaged_branch_is_found_and_never_restarted_silently(self):
        """logic-2: verify --solution said ok for a solution whose branch file was corrupt or gone; a lost branch
        went unnoticed and the next commit restarted the line, cutting its nodes out."""
        _hand, ids = self.hand()
        tf.ref_path(self.ws, "b2").unlink()
        for scope in ({}, {"solution": "b2"}):
            with self.subTest(scope=scope):
                found = tree.verify(workspace=self.ws, engine=False, **scope)
                self.assertIs(found["ok"], False)
                (lost,) = [p for p in found["refs"]["problems"] if p["code"] == "SOLUTION_BRANCH_MISSING"]
                self.assertEqual((lost["solution"], lost["last"]), ("b2", ids["b1"]))
                self.assertIn(f"node ref b2 {ids['b1'][:12]}", lost["message"])
        project = tf.write_json(self.tmp / "p.json", tf.radius_project(11.0))
        error = self.refused("SOLUTION_BRANCH_MISSING", tree.commit, str(project), branch="b2", workspace=self.ws,
                             requirement=None)
        self.assertIn(f"node ref b2 {ids['b1'][:12]}", str(error))
        (self.wide / "refs" / "HEAD").unlink()
        tf.write_ref(self.ws, "b2", ids["b1"])
        found = tree.verify(workspace=self.ws, engine=False)
        self.assertEqual([p["code"] for p in found["refs"]["problems"]], ["HEAD_MISSING"])

    def test_verify_output_is_bounded(self):
        """contract-10: every failing node was listed in full; a problem all nodes share made megabytes."""
        hand = Hand(self.ws)
        for index in range(60):
            hand.commit("s1", f"n{index}")
        for path in (self.wide / "objects").rglob("*.json"):
            path.unlink()
        found = tree.verify(workspace=self.ws, engine=False, failures_only=True)
        self.assertEqual((found["checked"], found["failed"], len(found["nodes"]), found["nodes_truncated"]),
                         (60, 60, api.VERIFY_NODES, True))
        self.assertEqual(found["failures"], {"TREE_OBJECT_MISSING": 60})
        self.assertEqual(len(tree.verify(workspace=self.ws, engine=False)["nodes"]), 60, "--all-nodes lists all")


class FromTests(ReviewCase):
    def test_where_a_solution_starts_is_what_its_first_node_says(self):
        """logic-3: a started solution's record said where it would start; a first commit that named another
        parent (or ran from a host's base) left status, the Viewer and gc with the record's word."""
        hand, ids = self.hand()
        store = st.open_store(self.ws, design=None)
        api._publish_record(store, sol.solution_record("fork", title=None, start=None, actor=None, origin="start"))
        fork = hand.commit("fork", "f1", ids["a1"])
        api._publish_record(store, sol.solution_record("deep", title=None, start=ids["a2"], actor=None,
                                                       origin="start"))
        hand.commit("deep", "d1", None)
        listed = {s["name"]: s for s in tree.solution_list(workspace=self.ws)["solutions"]}
        self.assertEqual((listed["fork"]["from"], listed["deep"]["from"]),
                         ({"node": ids["a1"], "solution": "s1"}, None))
        verified = tree.verify(workspace=self.ws, engine=False)
        self.assertIs(verified["ok"], True)
        self.assertEqual(sorted((n["solution"], n["record"], n["node"]) for n in verified["solutions"]["notes"]),
                         [("deep", ids["a2"], None), ("fork", None, ids["a1"])])
        self.assertTrue(tf.node_path(self.ws, fork).exists())


# --------------------------------------------------------------------------------------------- minor ones

class SmallFixTests(ReviewCase):
    def test_status_follows_the_line_of_a_branch_moved_back(self):
        """logic-4: after `node ref` moved a branch back, the left-behind node was still the solution's newest node
        and its metrics the solution's."""
        item = [{"id": "spot", "metric": "spot_radius", "value": 0.0, "unit": "mm", "bounds": {"maximum": 0.03},
                 "value_kind": "EXACT", "status": "PASS"}]
        hand = Hand(self.ws)
        for label, value in (("n1", 0.020), ("n2", 0.010), ("n3", 0.029)):
            hand.commit("s1", label, metrics=[{**item[0], "value": value}])
        n2 = tree.resolve("s1~1", workspace=self.ws)
        tf.write_ref(self.ws, "s1", n2)
        (s1,) = tree.status(workspace=self.ws)["solutions"]
        self.assertEqual((s1["last"]["node_id"], s1["metrics"]["node_id"], s1["metrics"]["items"][0]["value"]),
                         (n2, n2, 0.010))
        self.assertEqual((s1["nodes"], s1["off_line"], [m.get("off_line", False) for m in s1["milestones"]]),
                         (3, 1, [True, False, False]))

    def test_a_node_another_solution_recorded_first_is_shown_as_shared(self):
        """logic-5: the same root node committed to a second solution read as the first one's; the second solution
        read as empty."""
        hand = Hand(self.ws)
        base = hand.commit("s1", "base")
        tf.write_ref(self.ws, "b2", base)
        by = {s["name"]: s for s in tree.status(workspace=self.ws)["solutions"]}
        self.assertEqual((by["b2"]["nodes"], by["b2"]["last"]["node_id"], by["b2"]["shared_with"]), (0, base, "s1"))

    def test_best_is_measured_against_the_newest_bounds(self):
        """logic-6: each node's own bounds made an older value under a looser target the best one."""
        def window(value, tolerance):
            return [{"id": "w", "metric": "waist", "value": value, "unit": "mm", "value_kind": "EXACT",
                     "bounds": {"target_value": 1.0, "tolerance": tolerance}, "status": None}]

        hand = Hand(self.ws)
        hand.commit("s1", "loose", metrics=window(1.30, 0.5))
        tight = hand.commit("s1", "tight", metrics=window(1.05, 0.1))
        (s1,) = tree.status(workspace=self.ws)["solutions"]
        best = s1["metrics"]["items"][0]["best"]
        self.assertEqual(best["node_id"], tight)
        self.assertAlmostEqual(best["margin"], 0.05)

    def test_an_earlier_kits_unborn_main_is_no_damage(self):
        """logic-8: HEAD -> main as an earlier kit's init wrote it, every commit on other branches."""
        hand = Hand(self.ws)
        hand.commit("cand-a", "a")
        hand.commit("cand-b", "b")
        (self.wide / "refs" / "HEAD").write_bytes(b"ref: refs/heads/main\n")
        found = tree.verify(workspace=self.ws, engine=False)
        self.assertIs(found["ok"], True, found)
        self.assertEqual([n["code"] for n in found["refs"]["notes"]], ["HEAD_UNBORN"])
        (self.wide / "refs" / "HEAD").write_bytes(b"ref: refs/heads/gone\n")
        self.assertEqual([p["code"] for p in tree.verify(workspace=self.ws, engine=False)["refs"]["problems"]],
                         ["HEAD_DANGLING"])

    def test_the_note_of_a_milestone_is_its_newest_mark_message(self):
        """logic-9: with both marks on a node the note shown was the older kind's."""
        hand = Hand(self.ws)
        hand.commit("s1", "n1")
        for mark, message in (("milestone", "accepted"), ("delivery", "shipped"),
                              ("milestone", "re-accepted after review")):
            api.mark("s1", mark, message=message, workspace=self.ws)
        (s1,) = tree.status(workspace=self.ws)["solutions"]
        self.assertEqual(s1["milestones"][0]["message"], "re-accepted after review")

    def test_the_note_of_a_milestone_is_the_newest_mark_by_its_time_not_by_its_line(self):
        """The newest mark by ``at`` (as the tree panel reads it, ``tree_source.mark_notes``), also when a line of an
        earlier time comes later in the file (another writer's clock): a milestone and a delivery mark with words."""
        from os_optics_kit.viewer import tree_source

        hand = Hand(self.ws)
        node = hand.commit("s1", "n1")
        api.mark("s1", "milestone", message="accepted", workspace=self.ws)
        api.mark("s1", "delivery", message="shipped", workspace=self.ws)
        marks_file = self.wide / "marks.jsonl"
        lines = [json.loads(line) for line in marks_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        newest = max(line["at"] for line in lines if line.get("mark"))
        # a milestone mark written later in the file, with a time before every other mark
        early = {**next(line for line in lines if line.get("mark") == "milestone"),
                 "message": "written late, said early", "at": "2000-01-01T00:00:00Z"}
        with marks_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(early) + "\n")
        (s1,) = tree.status(workspace=self.ws)["solutions"]
        self.assertEqual(s1["milestones"][0]["message"], "shipped")
        marks = sol.read_marks_file(marks_file)
        self.assertEqual(marks.note(node), "shipped")
        self.assertEqual(tree_source.mark_notes(marks)[node], "shipped")
        self.assertGreater(newest, early["at"])
        # a mark withdrawn says nothing any more: the note is the one of the mark the node still carries
        api.mark("s1", "delivery", on=False, workspace=self.ws)
        (s1,) = tree.status(workspace=self.ws)["solutions"]
        self.assertEqual(s1["milestones"][0]["message"], "written late, said early")

    def test_reads_of_a_requirement_without_a_node(self):
        """contract-8: a registered requirement with no node yet: reads refused with TREE_NOT_FOUND and a hint that
        is wrong under a binding."""
        record = ds.create_requirement(self.ws, name="780 nm expander", statement="2x, shortest")
        ds.write_current(self.ws, record["id"], None)
        document = tree.status(workspace=self.ws)
        self.assertEqual((document["requirement"]["name"], document["solutions"], document["counts"]["nodes"]),
                         ("780 nm expander", [], 0))
        self.assertEqual(tree.solution_list(workspace=self.ws)["solutions"], [])
        self.assertEqual(tree.log(workspace=self.ws)["nodes"], [])
        self.assertIs(tree.verify(workspace=self.ws, engine=False)["ok"], True)
        self.assertFalse(ds.design_dir(self.ws, record["id"]).joinpath("VERSION").exists(), "a read creates nothing")
        with self.bound(design="d-host00000001"):
            ds.design_dir(self.ws, "d-host00000001").mkdir(parents=True)
            ds.design_dir(self.ws, "d-host00000001").joinpath(ds.DESIGN_FILE).write_text(json.dumps({
                "schema": ds.DESIGN_SCHEMA, "v": 1, "id": "d-host00000001", "title": "host", "spec": "",
                "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z",
                "created_by": {"root": "lead"}, "source": None}), encoding="utf-8")
            self.assertEqual(tree.status()["solutions"], [])
            error = self.refused("TREE_NOT_FOUND", tree.show, "HEAD")
        self.assertIn("has no node yet", str(error))
        self.assertNotIn("--workspace", str(error))

    @requires_engine
    def test_a_refused_first_write_starts_no_requirement(self):
        """contract-9: `commit --parent nope` in a fresh folder registered a requirement and made it current."""
        project = tf.write_json(self.tmp / "a.json", tf.radius_project(12.5))
        self.refused("REF_NOT_FOUND", tree.commit, str(project), parents=["nope"], workspace=self.ws)
        self.refused("REF_NOT_FOUND", tree.commit, str(project), expect_head="nope", workspace=self.ws)
        self.refused("REF_NOT_FOUND", tree.solution_start, "x", start="nope", workspace=self.ws)
        self.assertEqual(ds.list_designs(self.ws), [])
        self.assertIsNone(ds.read_current(self.ws))

    @requires_engine
    def test_a_new_solution_named_without_a_parent_says_where_it_forked(self):
        """logic-10: a first commit of a new, unrecorded solution without --parent forks from HEAD's node, which
        depends on who wrote HEAD; the result now says so (forked_from), and a root says nothing."""
        base = self.commit("base", 12.5, branch="b0", workspace=self.ws, requirement=None)
        fork = self.commit("fork", 11.0, branch="b1", workspace=self.ws, requirement=None)
        self.assertEqual((fork["parents"], fork["forked_from"]), ([base["node_id"]], {"node": base["node_id"],
                                                                                      "solution": "b0"}))
        root = self.commit("root", 10.0, branch="b2", parents=["none"], workspace=self.ws, requirement=None)
        self.assertNotIn("forked_from", root)
        later = self.commit("later", 9.5, branch="b1", workspace=self.ws, requirement=None)
        self.assertNotIn("forked_from", later)


# --------------------------------------------------------------------------------------------- HEAD (item 2)

@requires_engine
class BoundHeadTests(ReviewCase):
    def test_head_is_the_line_of_the_bound_solution(self):
        """HREVIEW windows-and-kit-6: HEAD, `node log`, `node show`, `node diff` and `--parent HEAD` of a process
        bound to a solution read the tree's refs/HEAD, which stays on the first solution for ever under a host."""
        with self.bound(variant="s1"):
            s1 = self.commit("s1 baseline", 12.5)
            started = tree.solution_start("b2", start="requirement")["solution"]
        self.assertEqual(st.TreeStore(self.ws, design=A).read_head(), "ref: refs/heads/s1")
        with self.bound(variant=started, session="ses_b"):
            self.assertEqual(tree.log()["nodes"], [], "b2 has no node yet and starts from the requirement")
            self.refused("REF_NOT_FOUND", tree.show, "HEAD")
            first = self.commit("b2 first", 11.0)
            self.assertEqual(first["parents"], [], "its record says it starts from the requirement")
            second = self.commit("b2 second", 10.0, parents=["HEAD"])
            self.assertEqual(second["parents"], [first["node_id"]])
            self.assertEqual([n["node_id"] for n in tree.log()["nodes"]], [second["node_id"], first["node_id"]])
            self.assertEqual(tree.show("HEAD")["node_id"], second["node_id"])
            self.assertIn("HEAD", tree.show("HEAD")["refs"])
            self.assertEqual((tree.diff("HEAD~1", "HEAD")["a"], tree.resolve("HEAD~1")), (first["node_id"],) * 2)
        with self.bound(variant="b3", session="ses_c"):
            tree.solution_start("b3x", start="s1")
        with self.bound(variant="b3x", session="ses_c"):
            self.assertEqual([n["node_id"] for n in tree.log()["nodes"]], [s1["node_id"]],
                             "a solution without a node yet: the line it starts from")
        with self.bound(variant="s1"):
            self.assertEqual(tree.show("HEAD")["node_id"], s1["node_id"])


# --------------------------------------------------------------------------------------------- the second review

@requires_engine
class LogTests(ReviewCase):
    def test_the_log_tells_runs_from_milestones_and_is_bounded(self):
        """Second review, node log: with every run a node, a log entry had no label, no milestone and no auto flag,
        and the log had no bound."""
        ids = []
        for index in range(4):
            ids.append(self.commit(f"run{index}", 12.0 - index, auto=True, kind="run", message=None,
                                   workspace=self.ws)["node_id"])
        marked = self.commit("chosen", 7.0, workspace=self.ws, message="the chosen one")["node_id"]
        log = tree.log(workspace=self.ws)
        entries = {entry["node_id"]: entry for entry in log["nodes"]}
        self.assertEqual([entry["node_id"] for entry in log["nodes"]], [marked, *ids[::-1]])
        self.assertEqual({key: entries[marked][key] for key in ("label", "milestone", "marks", "auto", "kind")},
                         {"label": f"s1{DOT}5", "milestone": True, "marks": ["milestone"], "auto": False,
                          "kind": None})
        self.assertEqual({key: entries[ids[0]][key] for key in ("label", "milestone", "marks", "auto", "kind")},
                         {"label": f"s1{DOT}1", "milestone": False, "marks": [], "auto": True, "kind": "run"})
        self.assertNotIn("truncated", log)
        short = tree.log(workspace=self.ws, limit=2, graph=True)
        self.assertEqual(([entry["node_id"] for entry in short["nodes"]], short["truncated"]),
                         ([marked, ids[3]], 3))
        self.assertEqual(short["edges"], [[marked, ids[3]]], "only the edges between the entries listed")
        code, out, _err = self.cli("log", "--limit", "1", "--workspace", self.ws)
        self.assertEqual((code, [entry["label"] for entry in out["nodes"]], out["truncated"]), (0, [f"s1{DOT}5"], 4))
        code, _out, err = self.cli("log", "--limit", "0", "--workspace", self.ws)
        self.assertEqual((code, err["error"]["code"]), (4, "ARGUMENTS_INVALID"))


if __name__ == "__main__":
    unittest.main()
