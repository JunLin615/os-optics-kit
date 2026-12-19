"""Design-tree commands with the Engine (#137 spec sections 3, 4, 6, 7, 9 and 10), headless.

From new processes (``python -m os_optics_kit node ...``) and through the Python API (``os_optics_kit.tree``): a
baseline and two sibling candidates are committed, inspected, compared and checked out; a one-radius edit is exactly
one RFC 6901 pointer; a repeated commit returns the same node; stale runs and metrics files for another Project are
refused; archived run evidence verifies after the run directory is gone; a FILE modulator pattern is archived and
restored beside the checkout; corrupt and missing blobs, stale compare-and-swap and the published schema snapshots.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from tests import tree_fixtures as tf
from tests.workflow_fixtures import requires_engine

from os_optics_kit import workflow_common as wc

tree = tf.wide  # the workspace-wide tree, by name (tree_fixtures module docstring)

RUN_ROLES = ("run.manifest", "run.record", "run.result")


class TreeCase(unittest.TestCase):
    def setUp(self):
        self._scratch = tf.Scratch()
        self.tmp = self._scratch.__enter__()
        self.addCleanup(self._scratch.__exit__, None, None, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        for key in (tf.ROTATE_ENV, tf.CRASH_ENV, "SOURCE_DATE_EPOCH"):
            self.addCleanup(os.environ.pop, key, None)
            os.environ.pop(key, None)

    # helpers
    def project(self, name, radius_mm=12.5, **kwargs) -> Path:
        return tf.write_json(self.tmp / "in" / f"{name}.json", tf.radius_project(radius_mm, **kwargs))

    def commit(self, project, **kwargs) -> dict:
        kwargs.setdefault("workspace", self.ws)
        result = tree.commit(str(project), **kwargs)
        self.assertEqual(result["status"], "COMPLETED", result)
        return result

    def refuse(self, code, call, *args, **kwargs) -> dict:
        kwargs.setdefault("workspace", self.ws)
        with self.assertRaises(wc.WorkflowError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.as_dict())
        return caught.exception.as_dict()

    def node(self, node_id) -> dict:
        return tf.read_node(self.ws, node_id)

    def events(self):
        return tf.raw_events(self.ws)


# --------------------------------------------------------------------------------------------- headless journey

@requires_engine
class HeadlessJourneyTests(TreeCase):
    def test_baseline_two_candidates_inspect_compare_checkout(self):
        base, cand_a, cand_b = self.project("base"), self.project("a", 10.0), self.project("b", 8.0)
        code, out, err = tf.run_node("commit", base, "-m", "baseline", workspace=self.ws)
        self.assertEqual(code, 0, err)
        root = out["node_id"]
        self.assertEqual({k: out[k] for k in ("status", "created", "ref_updated", "branch", "old", "parents",
                                              "changes", "metrics", "seq")},
                         {"status": "COMPLETED", "created": True, "ref_updated": True, "branch": "s1", "old": None,
                          "parents": [], "changes": 0, "metrics": None, "seq": 1})
        self.assertEqual(out["project_hash"], tf.project_facts(base)["hash"])
        self.assertEqual((tf.store_dir(self.ws) / "VERSION").read_bytes(),
                         b'{"schema":"os-optics-kit.tree","schema_version":1}\n')
        self.assertEqual(tf.read_head(self.ws), "ref: refs/heads/s1\n")
        ids = {}
        for label, path in (("cand-a", cand_a), ("cand-b", cand_b)):
            code, out, err = tf.run_node("commit", path, "--branch", label, "--parent", root, "-m", label,
                                         workspace=self.ws)
            self.assertEqual(code, 0, err)
            self.assertEqual((out["parents"], out["branch"], out["changes"]), ([root], label, 1))
            ids[label] = out["node_id"]
        self.assertEqual(tf.read_ref(self.ws, "s1"), root, "siblings on their own branches leave s1")

        code, out, err = tf.run_node("log", "--all", "--graph", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(out["status"], "COMPLETED")
        order = [n["node_id"] for n in out["nodes"]]
        self.assertEqual(sorted(order), sorted([root, *ids.values()]))
        self.assertEqual(order[-1], root, "children before parents")
        self.assertEqual(sorted(map(tuple, out["edges"])), sorted((i, root) for i in ids.values()))
        self.assertEqual(out["refs"], {"s1": root, **ids})
        entry = next(n for n in out["nodes"] if n["node_id"] == ids["cand-a"])
        self.assertEqual((entry["parents"], entry["message"]), ([root], "cand-a"))
        self.assertIn("cand-a", entry["refs"])

        code, shown, err = tf.run_node("show", ids["cand-a"], workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(shown["node_id"], ids["cand-a"])
        self.assertEqual([c["pointer"] for c in shown["identity"]["edit"]["changes"]], [tf.RADIUS_POINTER])
        self.assertEqual(shown["identity"]["edit"]["base"], root)
        self.assertIs(shown["verification"]["ok"], True, shown["verification"])
        self.assertIn("cand-a", shown["refs"])

        code, diff, err = tf.run_node("diff", root, "cand-a", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(diff["status"], "COMPLETED")
        self.assertIs(diff["same_project"], False)
        self.assertEqual([(c["pointer"], c["before"], c["after"]) for c in diff["project"]["changes"]],
                         [(tf.RADIUS_POINTER, 12.5, 10.0)])
        code, diff, err = tf.run_node("diff", "cand-a", "cand-b", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual([(c["pointer"], c["before"], c["after"]) for c in diff["project"]["changes"]],
                         [(tf.RADIUS_POINTER, 10.0, 8.0)])

        out_path = self.tmp / "checkout" / "selected.json"
        code, checked, err = tf.run_node("checkout", "cand-a", "--out", out_path, workspace=self.ws)
        self.assertEqual(code, 0, err)
        facts = tf.project_facts(cand_a)
        self.assertEqual((checked["status"], checked["node_id"], checked["project_hash"]),
                         ("COMPLETED", ids["cand-a"], facts["hash"]))
        self.assertEqual(out_path.read_bytes(), facts["bytes"])
        self.assertEqual(tf.project_facts(out_path)["hash"], shown["identity"]["project"]["hash"])
        self.assertEqual(tf.read_head(self.ws), "ref: refs/heads/cand-a\n")
        code, again, err = tf.run_node("checkout", "cand-a", "--out", out_path, workspace=self.ws)
        self.assertEqual(code, 0, err)  # identical bytes are fine

        code, payload, err = tf.run_node("show", "cand-a", "--project", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(payload, json.loads(facts["bytes"]))

        code, checked, err = tf.run_node("checkout", ids["cand-b"], "--out", self.tmp / "b.json", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(tf.read_head(self.ws), f"{ids['cand-b']}\n", "a node id detaches HEAD")

        events = tf.check_consistent(self.ws)
        self.assertEqual([e["type"] for e in events], ["commit", "commit", "commit", "head", "head"])
        self.assertEqual([e["node_id"] for e in events], [root, ids["cand-a"], ids["cand-b"], ids["cand-a"],
                                                          ids["cand-b"]])
        head_events = events[3:]
        self.assertEqual([(e["old"], e["new"]) for e in head_events],
                         [("ref: refs/heads/s1", "ref: refs/heads/cand-a"),
                          ("ref: refs/heads/cand-a", ids["cand-b"])])
        commit = events[1]
        self.assertEqual({k: commit[k] for k in ("branch", "old", "new", "parents", "project_hash", "summary",
                                                 "changes")},
                         {"branch": "cand-a", "old": None, "new": ids["cand-a"], "parents": [root],
                          "project_hash": facts["hash"], "summary": "cand-a", "changes": 1})

    def test_repeat_commit_returns_the_same_node(self):
        base = self.project("base")
        code, first, err = tf.run_node("commit", base, "-m", "same", workspace=self.ws)
        self.assertEqual(code, 0, err)
        before = self.events()
        code, again, err = tf.run_node("commit", base, "-m", "same", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(again["node_id"], first["node_id"])
        self.assertEqual((again["created"], again["ref_updated"], again["seq"]), (False, False, None))
        self.assertEqual(self.events(), before, "a repeated commit writes no event")
        self.assertEqual(len(list((tf.store_dir(self.ws) / "nodes").iterdir())), 1)

    def test_reproducible_recorded_block(self):
        code, out, err = tf.run_node("commit", self.project("base"), workspace=self.ws,
                                     env={"SOURCE_DATE_EPOCH": "0"})
        self.assertEqual(code, 0, err)
        recorded = self.node(out["node_id"])["recorded"]
        self.assertEqual((recorded["t"], recorded["host"], recorded["pid"]), ("1970-01-01T00:00:00Z", None, None))
        self.assertEqual(self.events()[0]["t"], "1970-01-01T00:00:00Z")
        code, out, err = tf.run_node("commit", self.project("other", 9.0), workspace=self.ws)
        recorded = self.node(out["node_id"])["recorded"]
        self.assertIsNotNone(recorded["host"])
        self.assertIsInstance(recorded["pid"], int)

    def test_commit_creates_the_store_in_the_current_directory(self):
        base = self.project("base")
        nested = self.ws / "deep"
        nested.mkdir()
        code, out, err = tf.run_node("commit", base, cwd=self.ws)
        self.assertEqual(code, 0, err)
        self.assertTrue((self.ws / tf.STORE / "VERSION").is_file())
        code, out, err = tf.run_node("log", cwd=nested)  # found from a subdirectory
        self.assertEqual(code, 0, err)
        self.assertEqual(len(out["nodes"]), 1)

    def test_concurrent_first_commits_initialise_one_store(self):
        procs = [subprocess.Popen([sys.executable, *tf.KIT, "node", "commit", str(self.project(f"p{i}", 5.0 + i)),
                                   "--branch", f"b{i}", "--parent", "none", "--workspace", str(self.ws),
                                   "--requirement", tf.WIDE],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=tf.child_env(),
                                  stdin=subprocess.DEVNULL)
                 for i in range(4)]
        for proc in procs:
            out, err = proc.communicate(timeout=300)
            self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(sorted(tf.branches(self.ws)), [f"b{i}" for i in range(4)])
        events = tf.check_consistent(self.ws)
        self.assertEqual([e["type"] for e in events], ["commit"] * 4)
        self.assertIn(tf.read_head(self.ws), [f"ref: refs/heads/b{i}\n" for i in range(4)],
                      "HEAD names an existing solution: the one whose commit came first")


# --------------------------------------------------------------------------------------------- commit semantics

@requires_engine
class CommitTests(TreeCase):
    def test_one_radius_edit_is_one_pointer(self):
        root = self.commit(self.project("base"))["node_id"]
        result = self.commit(self.project("edited", 11.0), message="radius")
        self.assertEqual((result["parents"], result["changes"]), ([root], 1))
        changes = self.node(result["node_id"])["identity"]["edit"]["changes"]
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["pointer"], tf.RADIUS_POINTER)
        self.assertEqual(changes[0]["path"], "observations[collimated].aperture.radius_mm")
        self.assertNotIn("before", changes[0])
        self.assertNotIn("after", changes[0])
        diff = tree.diff(root, result["node_id"], workspace=self.ws)
        self.assertEqual([c["pointer"] for c in diff["project"]["changes"]], [tf.RADIUS_POINTER])

    def test_idempotence_rules(self):
        base = self.project("base")
        first = self.commit(base, message="m")
        again = self.commit(base, message="m")
        self.assertEqual((again["node_id"], again["created"], again["ref_updated"]),
                         (first["node_id"], False, False))
        other = self.commit(base, message="another message")
        self.assertNotEqual(other["node_id"], first["node_id"], "a different message is a new node")
        self.assertEqual(other["parents"], [first["node_id"]])
        explicit = self.commit(base, message="m", parents=[], branch="side")
        self.assertEqual(explicit["node_id"], first["node_id"], "identical identity -> same node_id")
        self.assertIs(explicit["ref_updated"], True)
        events = self.events()
        explicit_again = self.commit(base, message="m", parents=[], branch="side")
        self.assertEqual((explicit_again["node_id"], explicit_again["ref_updated"]), (first["node_id"], False))
        self.assertEqual(self.events(), events)

    def test_parents(self):
        root = self.commit(self.project("base"))["node_id"]
        a = self.commit(self.project("a", 10.0), branch="cand-a")
        self.assertEqual(a["parents"], [root], "a new branch starts from the node HEAD resolves to")
        b = self.commit(self.project("b", 9.0), branch="cand-b", parents=[])
        self.assertEqual(b["parents"], [])
        merged = self.commit(self.project("m", 7.0), branch="merge", parents=["cand-a", root, "cand-a", "cand-b"])
        self.assertEqual(merged["parents"], [a["node_id"], root, b["node_id"]])
        identity = self.node(merged["node_id"])["identity"]
        self.assertEqual((identity["parents"], identity["edit"]["base"]), (merged["parents"], a["node_id"]))
        tilde = self.commit(self.project("t", 6.0), branch="cand-a", parents=["cand-a~1"])
        self.assertEqual(tilde["parents"], [root])
        with self.assertRaises(wc.WorkflowError) as caught:
            tree.commit(str(self.project("x", 5.0)), parents=["ab" * 32], workspace=self.ws)
        self.assertIn(caught.exception.code, {"NODE_NOT_FOUND", "REF_NOT_FOUND"})

    def test_cli_parent_none_is_a_root(self):
        self.commit(self.project("base"))
        code, out, err = tf.run_node("commit", self.project("r", 3.0), "--parent", "none", "--branch", "r",
                                     workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(out["parents"], [])
        self.assertIsNone(self.node(out["node_id"])["identity"]["edit"]["base"])

    def test_head_names_the_target_branch_and_detached_head_refuses(self):
        root = self.commit(self.project("base"))["node_id"]
        a = self.commit(self.project("a", 10.0), branch="cand-a")["node_id"]
        tree.checkout("cand-a", self.tmp / "co.json", workspace=self.ws)
        follow = self.commit(self.project("a2", 9.5))
        self.assertEqual((follow["branch"], follow["parents"]), ("cand-a", [a]))
        tree.checkout(root, self.tmp / "co2.json", workspace=self.ws)
        self.assertEqual(tf.read_head(self.ws), f"{root}\n")
        self.refuse("HEAD_DETACHED", tree.commit, str(self.project("d", 4.0)))
        self.commit(self.project("d", 4.0), branch="from-detached")

    def test_invalid_project_and_branch(self):
        bad = tf.write_json(self.tmp / "bad.json", {"schema": "opensci.project", "components": "nope"})
        with self.assertRaises(wc.WorkflowError) as caught:
            tree.commit(str(bad), workspace=self.ws)
        self.assertNotIn(caught.exception.code, {"TREE_OBJECT_CORRUPT"})
        self.refuse("BRANCH_NAME_INVALID", tree.commit, str(self.project("base")), branch="Main")

    def test_artifacts_roles_and_files(self):
        notes = self.tmp / "notes.txt"
        notes.write_bytes(b"why this candidate\n")
        blob = self.tmp / "blob"
        blob.write_bytes(b"\x00\x01")
        code, out, err = tf.run_node("commit", self.project("base"), "--artifact", f"review.notes={notes}",
                                     "--artifact", f"x-custom_role.v2={blob}", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(out["artifacts"], 2)
        artifacts = self.node(out["node_id"])["identity"]["artifacts"]
        self.assertEqual([(a["role"], a["ext"], a["name"]) for a in artifacts],
                         sorted([("review.notes", "txt", "notes.txt"), ("x-custom_role.v2", "bin", "blob")]))
        for artifact in artifacts:
            path = tf.artifact_path(self.ws, artifact["sha256"], artifact["ext"])
            self.assertEqual(tf.sha256(path.read_bytes()), artifact["sha256"])
        for role in ("Review", "1x", "_x", "a b", "a" * 65):
            with self.subTest(role=role):
                code, out, err = tf.run_node("commit", self.project("base"), "--artifact", f"{role}={notes}",
                                             workspace=self.ws)
                self.assertEqual((code, tf.error_of(err)["code"]), (4, "ARTIFACT_ROLE_INVALID"))
        code, out, err = tf.run_node("commit", self.project("base"), "--artifact", f"notes={self.tmp / 'nope.txt'}",
                                     workspace=self.ws)
        self.assertEqual((code, tf.error_of(err)["code"]), (4, "INPUT_NOT_FOUND"))


# --------------------------------------------------------------------------------------------- metrics

@requires_engine
class MetricsTests(TreeCase):
    def test_run_metrics_and_evidence_survive_the_run_directory(self):
        base = self.project("base")
        run = tf.run_project(base, self.tmp / "run")
        _summary, fields = wc.read_saved_run(run, require_integrity=True)
        result = self.commit(base, run=str(run), message="with run")
        self.assertEqual(result["metrics"], len(fields["targets"]))
        identity = self.node(result["node_id"])["identity"]
        metrics = identity["metrics"]
        self.assertEqual([i["id"] for i in metrics["items"]], sorted(t["id"] for t in fields["targets"]))
        for item in metrics["items"]:
            target = next(t for t in fields["targets"] if t["id"] == item["id"])
            self.assertEqual({k: item[k] for k in ("metric", "value", "unit", "bounds", "status", "assessment")},
                             {k: target.get(k) for k in ("metric", "value", "unit", "bounds", "status", "assessment")})
            self.assertEqual(item["value_kind"], wc.target_value_use(target)["kind"])
        provenance = metrics["provenance"]
        self.assertEqual((provenance["source"], provenance["freshness"], provenance["project_hash"]),
                         ("run", "CURRENT", result["project_hash"]))
        self.assertEqual(provenance["engine_build_id"], fields["identity"]["engine_build_id"])
        self.assertEqual(provenance["result_hash"], fields["identity"]["result_hash"])
        by_role = {a["role"]: a for a in identity["artifacts"]}
        self.assertTrue(set(RUN_ROLES) <= set(by_role), by_role)
        self.assertEqual(sorted(provenance["evidence"]), sorted(by_role[r]["sha256"] for r in RUN_ROLES))
        names = {"run.manifest": "manifest.json", "run.record": "local_validation.json",
                 "run.result": "simulation_result.json"}
        for role, name in names.items():
            self.assertEqual(by_role[role]["sha256"], tf.sha256((run / name).read_bytes()), role)
        shutil.rmtree(run)
        shown = tree.show(result["node_id"], workspace=self.ws)
        self.assertIs(shown["verification"]["ok"], True, shown["verification"])
        self.assertEqual(shown["verification"]["object"], "ok")
        self.assertTrue(all(a["ok"] for a in shown["verification"]["artifacts"]), shown["verification"])
        checked = tree.checkout(result["node_id"], self.tmp / "out.json", workspace=self.ws)
        self.assertGreaterEqual(checked["evidence"]["verified"], len(RUN_ROLES))
        verified = tree.verify(result["node_id"], workspace=self.ws)
        if isinstance(verified, dict) and "ok" in verified:
            self.assertIs(verified["ok"], True, verified)
        code, out, err = tf.run_node("show", result["node_id"], workspace=self.ws)
        self.assertEqual((code, out["verification"]["ok"]), (0, True), err)

    def test_stale_run_is_refused(self):
        base = self.project("base")
        run = tf.run_project(base, self.tmp / "run")
        edited = self.project("edited", 10.0)
        before = list((tf.store_dir(self.ws) / "nodes").glob("*")) if tf.store_dir(self.ws).exists() else []
        error = self.refuse("METRICS_STALE", tree.commit, str(edited), run=str(run))
        self.assertNotEqual(error.get("freshness"), "CURRENT", error)
        self.assertIn("reasons", error)
        self.assertEqual(error.get("project_hash"), tf.project_facts(edited)["hash"], error)
        after = list((tf.store_dir(self.ws) / "nodes").glob("*")) if tf.store_dir(self.ws).exists() else []
        self.assertEqual(after, before)
        code, out, err = tf.run_node("commit", edited, "--run", run, workspace=self.ws)
        self.assertEqual((code, tf.error_of(err)["code"]), (4, "METRICS_STALE"))
        self.refuse("RUN_NOT_READABLE", tree.commit, str(base), run=str(self.tmp / "no-run"))

    def test_metrics_file(self):
        base = self.project("base")
        facts = tf.project_facts(base)
        items = [{"id": "z_bounded", "value": 2.5, "unit": "mm", "bounds": {"maximum": 3.0},
                  "value_kind": "BOUNDED", "value_basis": {"upper": 2.5, "why": "test"}, "metric": "m"},
                 {"id": "a_exact", "value": 1.25, "unit": "um", "value_kind": "EXACT", "future_field": 1}]
        path = tf.metrics_file(self.tmp / "m.json", facts["hash"], items, engine_build_id="eb-1",
                               catalog_version="c-1", engine_input_hash="eih")
        result = self.commit(base, metrics=str(path))
        self.assertEqual(result["metrics"], 2)
        identity = self.node(result["node_id"])["identity"]
        got = identity["metrics"]["items"]
        self.assertEqual([i["id"] for i in got], ["a_exact", "z_bounded"])
        self.assertEqual({k: got[1][k] for k in ("value", "unit", "bounds", "value_kind", "value_basis", "metric")},
                         {k: items[0][k] for k in ("value", "unit", "bounds", "value_kind", "value_basis", "metric")})
        self.assertEqual((got[0]["unit"], got[0]["value_kind"]), ("um", "EXACT"))
        provenance = identity["metrics"]["provenance"]
        self.assertEqual((provenance["source"], provenance["project_hash"], provenance["engine_build_id"],
                          provenance["catalog_version"], provenance["engine_input_hash"]),
                         ("file", facts["hash"], "eb-1", "c-1", "eih"))
        metrics_artifact = [a for a in identity["artifacts"] if a["role"] == "metrics"]
        self.assertEqual([a["sha256"] for a in metrics_artifact], [tf.sha256(path.read_bytes())])
        self.assertIn(metrics_artifact[0]["sha256"], provenance["evidence"])

        as_map = tf.metrics_file(self.tmp / "map.json", facts["hash"],
                                 {"a_exact": {"value": 1.25, "unit": "um", "value_kind": "EXACT"}})
        mapped = self.commit(base, metrics=str(as_map), branch="mapped")
        self.assertEqual([i["id"] for i in self.node(mapped["node_id"])["identity"]["metrics"]["items"]], ["a_exact"])

    def test_metrics_file_for_another_project_is_stale(self):
        base, edited = self.project("base"), self.project("edited", 10.0)
        path = tf.metrics_file(self.tmp / "m.json", tf.project_facts(base)["hash"], [{"id": "x", "value": 1.0}])
        error = self.refuse("METRICS_STALE", tree.commit, str(edited), metrics=str(path))
        self.assertEqual(error.get("reasons"), ["PROJECT_CHANGED"], error)
        code, out, err = tf.run_node("commit", edited, "--metrics", path, workspace=self.ws)
        self.assertEqual((code, tf.error_of(err)["code"]), (4, "METRICS_STALE"))
        anonymous = tf.metrics_file(self.tmp / "n.json", None, [{"id": "x", "value": 1.0}])
        self.refuse("METRICS_INVALID", tree.commit, str(base), metrics=str(anonymous))
        run = tf.run_project(base, self.tmp / "run")
        self.refuse("ARGUMENTS_INVALID", tree.commit, str(base), metrics=str(path), run=str(run))

    def test_metric_comparability(self):
        def node(name, radius, build, catalog, value, kind="EXACT", unit="mm"):
            project = self.project(name, radius)
            path = tf.metrics_file(self.tmp / f"{name}-m.json", tf.project_facts(project)["hash"],
                                   [{"id": "spot", "value": value, "unit": unit, "value_kind": kind},
                                    {"id": "bound", "value": value, "unit": "mm", "value_kind": "BOUNDED"}],
                                   engine_build_id=build, catalog_version=catalog)
            return self.commit(project, metrics=str(path), branch=name, parents=[])["node_id"]

        a = node("a", 10.0, "eb-1", "c-1", 1.0)
        b = node("b", 9.0, "eb-1", "c-1", 1.5)
        c = node("c", 8.0, "eb-1", "c-2", 2.0)
        d = node("d", 7.0, "eb-2", "c-1", 2.0)
        e = node("e", 6.0, "eb-1", "c-1", 2.0, unit="um")
        bare = self.commit(self.project("bare", 5.0), branch="bare", parents=[])["node_id"]

        same = tree.diff(a, b, workspace=self.ws)
        self.assertIs(same["metrics"]["comparable"], True, same["metrics"])
        items = {i["id"]: i for i in same["metrics"]["items"]}
        self.assertEqual((items["spot"]["a"], items["spot"]["b"], items["spot"]["delta"]), (1.0, 1.5, 0.5))
        self.assertIs(items["spot"]["comparable"], True)
        self.assertIsNone(items["bound"].get("delta"), "only EXACT values have a delta")
        units = {i["id"]: i for i in tree.diff(a, e, workspace=self.ws)["metrics"]["items"]}
        self.assertIsNone(units["spot"].get("delta"), "different units have no delta")

        catalog = tree.diff(a, c, workspace=self.ws)["metrics"]
        self.assertIs(catalog["comparable"], False)
        self.assertIn("CATALOG_DIFFERS", catalog["reasons"])
        self.assertTrue(all(i.get("delta") is None for i in catalog["items"]), catalog)
        build = tree.diff(a, d, workspace=self.ws)["metrics"]
        self.assertIs(build["comparable"], False, build)
        self.assertIn("ENGINE_BUILD_DIFFERS", build["reasons"])
        none = tree.diff(a, bare, workspace=self.ws)["metrics"]
        self.assertIs(none["comparable"], False)
        self.assertIn("NO_METRICS", none["reasons"])

        only = tree.diff(a, b, metrics_only=True, workspace=self.ws)
        self.assertNotIn("project", only)
        code, out, err = tf.run_node("diff", a, b, "--metrics-only", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertNotIn("project", out)
        self.assertIs(out["metrics"]["comparable"], True)

    def test_run_metrics_of_two_nodes_are_comparable(self):
        nodes = []
        for name, radius in (("a", 12.5), ("b", 10.0)):
            project = self.project(name, radius)
            run = tf.run_project(project, self.tmp / f"run-{name}")
            nodes.append(self.commit(project, run=str(run), branch=name, parents=[])["node_id"])
        diff = tree.diff(*nodes, workspace=self.ws)
        self.assertIs(diff["metrics"]["comparable"], True, diff["metrics"])
        self.assertTrue(all(i["delta"] is not None for i in diff["metrics"]["items"] if i["comparable"]), diff)
        self.assertEqual(sorted(diff["artifacts"]), ["added", "removed"])
        self.assertEqual(len(diff["artifacts"]["added"]), len(diff["artifacts"]["removed"]))


# --------------------------------------------------------------------------------------------- resources

@requires_engine
class ResourceTests(TreeCase):
    def test_file_pattern_is_archived_and_restored_beside_the_checkout(self):
        project, facts = tf.dmd_project(self.tmp / "src")
        result = self.commit(project, message="dmd")
        self.assertEqual(result["resources"], 1)
        identity = self.node(result["node_id"])["identity"]
        self.assertEqual(identity["resources"], [{"path": tf.PATTERN_NAME, "sha256": facts["sha256"],
                                                  "size": len(facts["pattern"]), "kind": "modulator_pattern",
                                                  "pointer": facts["pointer"]}])
        resource_artifacts = [a for a in identity["artifacts"] if a["role"] == "resource"]
        self.assertEqual([(a["sha256"], a["ext"]) for a in resource_artifacts], [(facts["sha256"], "npy")])
        shutil.rmtree(self.tmp / "src")
        out = self.tmp / "elsewhere" / "deep" / "checkout.json"
        checked = tree.checkout(result["node_id"], out, workspace=self.ws)
        self.assertEqual(checked["resources"], [{"path": tf.PATTERN_NAME, "sha256": facts["sha256"]}])
        self.assertEqual((out.parent / tf.PATTERN_NAME).read_bytes(), facts["pattern"])
        self.assertEqual(tf.project_facts(out)["hash"], result["project_hash"])
        tree.checkout(result["node_id"], out, workspace=self.ws)  # identical files: fine
        (out.parent / tf.PATTERN_NAME).write_bytes(b"other")
        self.refuse("OUTPUT_EXISTS", tree.checkout, result["node_id"], out)
        tree.checkout(result["node_id"], out, overwrite=True, workspace=self.ws)
        self.assertEqual((out.parent / tf.PATTERN_NAME).read_bytes(), facts["pattern"])
        code, cli, err = tf.run_node("checkout", result["node_id"], "--out", self.tmp / "cli" / "p.json",
                                     workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual((self.tmp / "cli" / tf.PATTERN_NAME).read_bytes(), facts["pattern"])

    def test_checkout_refuses_a_resource_path_outside_the_output_folder(self):
        """A node (self-consistent digest, e.g. from a copied store) naming a resource outside the output folder is
        refused before anything is written."""
        project, _facts = tf.dmd_project(self.tmp / "src")
        node_id = self.commit(project)["node_id"]
        document = self.node(node_id)
        identity = tf.deepcopy(document["identity"])
        identity["resources"][0]["path"] = "../escaped.npy"
        forged = tf.canonical_digest(identity)
        tf.node_path(self.ws, forged).write_bytes((json.dumps(
            {**document, "node_id": forged, "identity": identity}, sort_keys=True, indent=1) + "\n").encode("ascii"))
        out = self.tmp / "out" / "p.json"
        error = self.refuse("TREE_OBJECT_CORRUPT", tree.checkout, forged, out)
        self.assertEqual(error.get("kind"), "node", error)
        self.assertFalse(out.exists())
        self.assertFalse((self.tmp / "escaped.npy").exists())

    def test_missing_pattern_at_commit(self):
        project, facts = tf.dmd_project(self.tmp / "src", write_pattern=False)
        error = self.refuse("RESOURCE_MISSING", tree.commit, str(project))
        self.assertEqual((error.get("path"), error.get("pointer")), (tf.PATTERN_NAME, facts["pointer"]), error)
        self.assertIn("base", error)
        code, out, err = tf.run_node("commit", project, workspace=self.ws)
        self.assertEqual((code, tf.error_of(err)["code"]), (4, "RESOURCE_MISSING"))

    def test_pattern_with_other_bytes_at_commit(self):
        project, _facts = tf.dmd_project(self.tmp / "src")
        (self.tmp / "src" / tf.PATTERN_NAME).write_bytes(b"not the bound pattern")
        self.refuse("RESOURCE_HASH_MISMATCH", tree.commit, str(project))

    def test_unsupported_file_names(self):
        """The tree's own checks, called directly (the Engine already refuses these names in a Project): a FILE pattern
        name that is not a plain file name, and any other string member named like a file reference."""
        from os_optics_kit.tree import nodes

        def refused(call, *args):
            with self.assertRaises(wc.WorkflowError) as caught:
                call(*args)
            self.assertEqual(caught.exception.code, "RESOURCE_UNSUPPORTED", caught.exception.as_dict())

        for name in ("sub/stripes.npy", "../stripes.npy", "/abs/stripes.npy", "sub\\stripes.npy", "C:x.npy", ".."):
            with self.subTest(name):
                payload = {"components": [{"modulator_pattern": {"kind": "FILE", "file_name": name, "sha256": "0"}}]}
                refused(nodes.resources, payload, self.tmp)
        for payload in ({"components": [{"mesh_file": "part.stl"}]}, {"x": {"path": "a/b.npy"}}):
            with self.subTest(payload=payload):
                refused(nodes.refuse_other_references, payload, set())
        nodes.refuse_other_references({"x": {"url": "https://example.org/a.npy"}, "max_interactions_per_path": 3},
                                       set())

    def test_checkout_out_named_like_a_resource(self):
        project, _facts = tf.dmd_project(self.tmp / "src")
        node_id = self.commit(project)["node_id"]
        out = self.tmp / "co" / tf.PATTERN_NAME
        error = self.refuse("ARGUMENTS_INVALID", tree.checkout, node_id, out)
        self.assertEqual(error.get("resource"), tf.PATTERN_NAME, error)
        self.assertFalse(out.parent.exists())

    def test_missing_stored_pattern_at_checkout(self):
        project, facts = tf.dmd_project(self.tmp / "src")
        result = self.commit(project)
        tf.artifact_path(self.ws, facts["sha256"], "npy").unlink()
        head = tf.read_head(self.ws)
        error = self.refuse("RESOURCE_MISSING", tree.checkout, result["node_id"], self.tmp / "out" / "p.json")
        self.assertEqual((error.get("path"), error.get("sha256")), (tf.PATTERN_NAME, facts["sha256"]), error)
        self.assertEqual(tf.read_head(self.ws), head, "a refused checkout does not move HEAD")
        code, out, err = tf.run_node("checkout", result["node_id"], "--out", self.tmp / "o2" / "p.json",
                                     workspace=self.ws)
        self.assertEqual((code, tf.error_of(err)["code"]), (4, "RESOURCE_MISSING"))
        shown = tree.show(result["node_id"], workspace=self.ws)
        self.assertIs(shown["verification"]["ok"], False)


# --------------------------------------------------------------------------------------------- integrity

@requires_engine
class IntegrityTests(TreeCase):
    def setUp(self):
        super().setUp()
        base = self.project("base")
        run = tf.run_project(base, self.tmp / "run")
        notes = self.tmp / "notes.txt"
        notes.write_bytes(b"notes\n")
        code, out, err = tf.run_node("commit", base, "--run", run, "--artifact", f"notes={notes}", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.result = out
        self.identity = self.node(out["node_id"])["identity"]
        self.object = tf.object_path(self.ws, out["project_hash"])
        self.notes = next(a for a in self.identity["artifacts"] if a["role"] == "notes")
        self.notes_path = tf.artifact_path(self.ws, self.notes["sha256"], self.notes["ext"])

    def checkout_refused(self, code) -> dict:
        error = self.refuse(code, tree.checkout, self.result["node_id"], self.tmp / "out.json")
        cli_code, _out, err = tf.run_node("checkout", self.result["node_id"], "--out", self.tmp / "o.json",
                                          workspace=self.ws)
        self.assertEqual((cli_code, tf.error_of(err)["code"]), (4, code))
        return error

    def test_tampered_object(self):
        original = self.object.read_bytes()
        self.object.write_bytes(original.replace(b"12.5", b"12.6"))
        error = self.checkout_refused("TREE_OBJECT_CORRUPT")
        self.assertEqual(error.get("kind"), "object", error)
        self.assertEqual(error.get("path"), self.object.relative_to(self.ws).as_posix(), error)
        shown = tree.show(self.result["node_id"], workspace=self.ws)  # reports, never raises
        self.assertIs(shown["verification"]["ok"], False)
        self.assertNotEqual(shown["verification"]["object"], "ok")
        self.assertFalse((self.tmp / "out.json").exists())
        # A commit that publishes the same object again repairs the stored blob (content-addressed).
        self.commit(self.tmp / "in" / "base.json", parents=[], branch="repair")
        self.assertEqual(self.object.read_bytes(), original)
        self.assertIs(tree.show(self.result["node_id"], workspace=self.ws)["verification"]["ok"], True)

    def test_missing_object(self):
        self.object.unlink()
        error = self.checkout_refused("TREE_OBJECT_MISSING")
        self.assertEqual(error.get("kind"), "object", error)
        self.assertIs(tree.show(self.result["node_id"], workspace=self.ws)["verification"]["ok"], False)

    def test_tampered_artifact(self):
        self.notes_path.write_bytes(b"other notes\n")
        error = self.checkout_refused("TREE_OBJECT_CORRUPT")
        self.assertEqual(error.get("kind"), "artifact", error)
        verification = tree.show(self.result["node_id"], workspace=self.ws)["verification"]
        self.assertIs(verification["ok"], False)
        bad = [a for a in verification["artifacts"] if not a["ok"]]
        self.assertEqual([(a["role"], a["sha256"]) for a in bad], [("notes", self.notes["sha256"])])

    def test_tampered_evidence(self):
        record = next(a for a in self.identity["artifacts"] if a["role"] == "run.record")
        path = tf.artifact_path(self.ws, record["sha256"], record["ext"])
        path.write_bytes(path.read_bytes() + b" ")
        self.assertEqual(self.checkout_refused("TREE_OBJECT_CORRUPT").get("kind"), "artifact")

    def test_missing_artifact(self):
        self.notes_path.unlink()
        self.assertEqual(self.checkout_refused("TREE_OBJECT_MISSING").get("kind"), "artifact")

    def test_tampered_node(self):
        path = tf.node_path(self.ws, self.result["node_id"])
        document = json.loads(path.read_bytes())
        document["identity"]["edit"]["message"] = "rewritten"
        path.write_text(json.dumps(document), encoding="utf-8")
        for call in (lambda: tree.show(self.result["node_id"], workspace=self.ws),
                     lambda: tree.checkout(self.result["node_id"], self.tmp / "n.json", workspace=self.ws),
                     lambda: tree.resolve("s1", workspace=self.ws)):
            with self.assertRaises(wc.WorkflowError) as caught:
                call()
            self.assertEqual(caught.exception.code, "TREE_OBJECT_CORRUPT")
            self.assertEqual(caught.exception.details.get("kind"), "node")
        code, out, err = tf.run_node("show", "s1", workspace=self.ws)
        self.assertEqual((code, tf.error_of(err)["code"]), (4, "TREE_OBJECT_CORRUPT"))

    def test_verify_every_node(self):
        result = tree.verify(workspace=self.ws)
        if isinstance(result, dict) and "ok" in result:
            self.assertIs(result["ok"], True, result)
        self.notes_path.write_bytes(b"x")
        try:
            result = tree.verify(workspace=self.ws)
        except wc.WorkflowError as exc:
            self.assertEqual(exc.code, "TREE_OBJECT_CORRUPT")
        else:
            self.assertIs(result.get("ok") if isinstance(result, dict) else False, False, result)


# --------------------------------------------------------------------------------------------- CAS

@requires_engine
class CompareAndSwapTests(TreeCase):
    def test_commit_expect_head(self):
        root = self.commit(self.project("base"))["node_id"]
        head = self.commit(self.project("next", 11.0))["node_id"]  # root is now a stale expectation
        a = self.project("a", 10.0)
        before = self.events()
        code, out, err = tf.run_node("commit", a, "--expect-head", root, workspace=self.ws)
        self.assertEqual(code, 4)
        self.assertIsNone(out)
        error = tf.error_of(err)
        self.assertEqual((error["code"], error["branch"], error["expected"], error["actual"]),
                         ("REF_CHANGED", "s1", root, head))
        code, out, err = tf.run_node("commit", a, "--expect-head", "none", workspace=self.ws)
        self.assertEqual((code, tf.error_of(err)["code"]), (4, "REF_CHANGED"))
        self.assertEqual((tf.read_ref(self.ws, "s1"), self.events()), (head, before), "nothing written")
        code, out, err = tf.run_node("commit", a, "--expect-head", head, workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(out["old"], head)
        code, out, err = tf.run_node("commit", a, "--branch", "new", "--expect-head", "none", workspace=self.ws)
        self.assertEqual(code, 0, err)
        error = self.refuse("REF_CHANGED", tree.commit, str(self.project("b", 9.0)), expect_head=root)
        self.assertEqual(error["expected"], root)

    def test_defaulted_parent_is_the_expectation(self):
        """A head observed at parent resolution that moves before the ref update is REF_CHANGED (section 4 step 8),
        not silently overwritten: simulated by moving the branch from inside the commit's publication."""
        root = self.commit(self.project("base"))["node_id"]
        other = self.commit(self.project("o", 9.0), branch="o", parents=[])["node_id"]
        from unittest import mock

        from os_optics_kit.tree import api, store
        hook = "crash_point"
        real = getattr(store, hook)
        moved = []

        def interleave(name):
            if name == "after-publish-node" and not moved:
                moved.append(tree.set_ref("s1", other, workspace=self.ws))
            return real(name)

        for module in (store, api):
            if hasattr(module, hook):
                patch = mock.patch.object(module, hook, interleave)
                patch.start()
                self.addCleanup(patch.stop)
        error = self.refuse("REF_CHANGED", tree.commit, str(self.project("a", 10.0)))
        self.assertEqual(len(moved), 1, "the after-publish-node crash point was not reached")
        self.assertEqual((error.get("expected"), error.get("actual")), (root, other), error)
        self.assertEqual(tf.read_ref(self.ws, "s1"), other)

    def test_a_first_commit_that_loses_its_new_branch_takes_the_next_name(self):
        """Two first commits of one new branch: the one that loses the race never overwrites the other's head. It is
        not refused either: its solution takes the next free name (``new-2``). A caller that pinned the name
        (``--expect-head none``) is refused with REF_CHANGED (expected absent) as before."""
        base = self.commit(self.project("base"))["node_id"]
        from unittest import mock

        from os_optics_kit.tree import store
        real = store.crash_point
        created = []

        def interleave(name):
            if name == "after-publish-node" and not created:
                created.append(tree.set_ref("new", base, workspace=self.ws))
            return real(name)

        patch = mock.patch.object(store, "crash_point", interleave)
        patch.start()
        self.addCleanup(patch.stop)
        mine = self.commit(self.project("a", 10.0), branch="new")
        self.assertEqual((mine["solution"], mine["renamed_from"], mine["old"], mine["ref_updated"]),
                         ("new-2", "new", None, True))
        self.assertEqual((tf.read_ref(self.ws, "new"), tf.read_ref(self.ws, "new-2")), (base, mine["node_id"]))
        created.clear()

        def interleave_pinned(name):
            if name == "after-publish-node" and not created:
                created.append(tree.set_ref("pinned", base, workspace=self.ws))
            return real(name)

        with mock.patch.object(store, "crash_point", interleave_pinned):
            error = self.refuse("REF_CHANGED", tree.commit, str(self.project("b", 9.0)), branch="pinned",
                                expect_head="none")
        self.assertEqual((error.get("expected"), error.get("actual")), (None, base), error)
        self.assertEqual(tf.read_ref(self.ws, "pinned"), base)
        self.assertIsNone(tf.read_ref(self.ws, "pinned-2"))

    def test_node_ref_expect(self):
        root = self.commit(self.project("base"))["node_id"]
        a = self.commit(self.project("a", 10.0))["node_id"]
        code, out, err = tf.run_node("ref", "s1", root, "--expect", root, workspace=self.ws)
        self.assertEqual(code, 4)
        error = tf.error_of(err)
        self.assertEqual((error["code"], error["expected"], error["actual"]), ("REF_CHANGED", root, a))
        code, out, err = tf.run_node("ref", "s1", root, "--expect", a, workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(tf.read_ref(self.ws, "s1"), root)
        self.assertEqual(self.events()[-1]["type"], "ref")
        code, out, err = tf.run_node("ref", "keep", "s1~0", "--expect", "none", workspace=self.ws)
        self.assertEqual(code, 0, err)
        code, out, err = tf.run_node("ref", "keep", a, "--expect", "none", workspace=self.ws)
        self.assertEqual((code, tf.error_of(err)["code"]), (4, "REF_CHANGED"))


# --------------------------------------------------------------------------------------------- log, show, gc

@requires_engine
class ReadSideTests(TreeCase):
    def test_log_orders_children_before_parents(self):
        root = self.commit(self.project("base"))["node_id"]
        a = self.commit(self.project("a", 10.0), branch="cand-a")["node_id"]
        a2 = self.commit(self.project("a2", 9.0), branch="cand-a")["node_id"]
        b = self.commit(self.project("b", 8.0), branch="cand-b", parents=[root])["node_id"]
        log = tree.log("cand-a", workspace=self.ws)
        self.assertEqual([n["node_id"] for n in log["nodes"]], [a2, a, root])
        everything = tree.log(all=True, graph=True, workspace=self.ws)
        order = [n["node_id"] for n in everything["nodes"]]
        self.assertEqual(sorted(order), sorted([root, a, a2, b]))
        position = {n: i for i, n in enumerate(order)}
        for child, parent in everything["edges"]:
            self.assertLess(position[child], position[parent])
        self.assertEqual(sorted(map(tuple, everything["edges"])), sorted([(a, root), (a2, a), (b, root)]))
        self.assertEqual(everything["refs"], {"s1": root, "cand-a": a2, "cand-b": b})
        self.assertIn("head", everything)
        default = tree.log(workspace=self.ws)  # HEAD = s1
        self.assertEqual([n["node_id"] for n in default["nodes"]], [root])
        entry = default["nodes"][0]
        self.assertEqual(sorted(entry), sorted(["node_id", "label", "parents", "project_hash", "message", "t", "refs",
                                                "milestone", "marks", "auto", "kind", "metrics"]))
        self.assertEqual(sorted(entry["refs"]), ["HEAD", "s1"])
        shown = tree.show("HEAD", workspace=self.ws)
        self.assertEqual(sorted(shown["refs"]), ["HEAD", "s1"])
        payload = tree.show(a, project=True, workspace=self.ws)
        self.assertEqual(payload, json.loads(tf.project_facts(self.tmp / "in" / "a.json")["bytes"]))

    def test_gc_keeps_reachable_nodes_and_evidence(self):
        p1, p2 = self.project("one"), self.project("two", 10.0)
        run1, run2 = tf.run_project(p1, self.tmp / "run1"), tf.run_project(p2, self.tmp / "run2")
        c1 = self.commit(p1, run=str(run1), branch="x")
        c2 = self.commit(p2, run=str(run2), branch="x", mark=False)  # no milestone: collected once unreachable
        shutil.rmtree(run1)
        shutil.rmtree(run2)
        tree.set_ref("x", c1["node_id"], expect=c2["node_id"], workspace=self.ws)
        tf.age_store(self.ws)
        dry = tree.gc(dry_run=True, workspace=self.ws)
        self.assertEqual(dry["eligible"]["nodes"], [c2["node_id"]])
        self.assertEqual(dry["eligible"]["objects"], [c2["project_hash"]])
        unique = {a["sha256"] for a in self.node(c2["node_id"])["identity"]["artifacts"]} - \
            {a["sha256"] for a in self.node(c1["node_id"])["identity"]["artifacts"]}
        self.assertEqual(sorted(dry["eligible"]["artifacts"]), sorted(unique))
        self.assertTrue(tf.node_path(self.ws, c2["node_id"]).exists())
        result = tree.gc(workspace=self.ws)
        self.assertEqual(result["removed"]["nodes"], 1)
        self.assertFalse(tf.node_path(self.ws, c2["node_id"]).exists())
        shown = tree.show(c1["node_id"], workspace=self.ws)
        self.assertIs(shown["verification"]["ok"], True, shown["verification"])
        tree.checkout("x", self.tmp / "x.json", workspace=self.ws)
        tf.check_consistent(self.ws)
        with self.assertRaises(wc.WorkflowError) as caught:
            tree.resolve(c2["node_id"], workspace=self.ws)
        self.assertIn(caught.exception.code, {"REF_NOT_FOUND", "NODE_NOT_FOUND"})
        code, out, err = tf.run_node("gc", "--dry-run", workspace=self.ws)
        self.assertEqual((code, out["eligible"]["nodes"]), (0, []), err)


# --------------------------------------------------------------------------------------------- schemas and CLI

class SchemaTests(unittest.TestCase):
    def test_schema_api(self):
        for name in tf.SCHEMA_NAMES:
            with self.subTest(name):
                schema = tree.schema(name)
                self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
                self.assertEqual(schema["$id"],
                                 f"https://github.com/JunLin615/os-optics-kit/schemas/tree/{name}-v1.json")
                self.assertTrue(schema.get("title") and schema.get("description"))
                schema["title"] = "mutated"
                self.assertNotEqual(tree.schema(name)["title"], "mutated", "schema() returns a deep copy")
        version = {"schema": "os-optics-kit.tree", "schema_version": 1}
        self.assertEqual(tf.schema_errors(version, tree.schema("tree")), [])
        self.assertTrue(tf.schema_errors({"schema": "os-optics-kit.tree", "schema_version": "1"},
                                         tree.schema("tree")))
        event = tree.schema("event")
        future = {"schema": tf.EVENT_SCHEMA, "v": 1, "seq": 9, "t": "2026-12-11T00:00:00Z", "type": "x-future"}
        self.assertEqual(tf.schema_errors(future, event), [], "unknown event types are allowed")
        commit = dict(future, type="commit")
        self.assertTrue(tf.schema_errors(commit, event), "a commit event without its members is refused")
        self.assertTrue(tf.schema_errors({k: v for k, v in future.items() if k != "seq"}, event))
        artifact = {"role": "run.record", "sha256": "a" * 64, "size": 3, "ext": "json", "name": "x.json"}
        self.assertEqual(tf.schema_errors(artifact, tree.schema("artifact")), [])
        self.assertTrue(tf.schema_errors(dict(artifact, role="Bad"), tree.schema("artifact")))
        self.assertIn("artifacts/", json.dumps(tree.schema("artifact")["description"]))

    def test_cli_schema_is_compact_sorted_json(self):
        for name in tf.SCHEMA_NAMES:
            with self.subTest(name):
                done = tf.run_node_raw("schema", name)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(done.stdout, tf.canonical_json(tree.schema(name)) + "\n")
        done = tf.run_node_raw("schema", "nope")
        self.assertNotEqual(done.returncode, 0)

    def test_published_snapshots(self):
        missing = [n for n in tf.SCHEMA_NAMES if not (tf.SCHEMA_SNAPSHOTS / f"{n}.schema.json").is_file()]
        self.assertEqual(missing, [], "the published schema snapshots are committed (scripts/design_tree_fixture.py)")
        for name in tf.SCHEMA_NAMES:
            with self.subTest(name):
                done = subprocess.run([sys.executable, *tf.KIT, "node", "schema", name], capture_output=True,
                                      timeout=120, env=tf.child_env(), cwd=str(tf.ROOT))
                self.assertEqual(done.returncode, 0, done.stderr)
                stdout = done.stdout.replace(b"\r\n", b"\n")
                printed = stdout if stdout.endswith(b"\n") else stdout + b"\n"
                self.assertEqual(printed, (tf.SCHEMA_SNAPSHOTS / f"{name}.schema.json").read_bytes())
                self.assertEqual(tf.published_schema(name), tree.schema(name))

    def test_help_needs_no_engine(self):
        for args in (["node", "--help"], *(["node", sub, "--help"] for sub in
                                           ("commit", "log", "show", "diff", "checkout", "ref", "gc", "layout", "schema"))):
            with self.subTest(args):
                done = tf.run_blocked(["os_optics"], *args)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("usage", done.stdout.lower())

    def test_schema_needs_no_engine(self):
        done = tf.run_blocked(["os_optics"], "node", "schema", "node")
        self.assertEqual(done.returncode, 0, done.stderr)


@requires_engine
class ConformanceTests(TreeCase):
    def test_written_documents_conform_to_the_schemas(self):
        project, _facts = tf.dmd_project(self.tmp / "src")
        self.commit(project, message="dmd\nsecond line")
        base = self.project("base")
        run = tf.run_project(base, self.tmp / "run")
        runs = self.commit(base, run=str(run), branch="runs")["node_id"]
        self.commit(self.project("dropped", 3.0), branch="runs", mark=False)
        tree.set_ref("runs", runs, workspace=self.ws)  # the child (no milestone) becomes unreachable: gc removes it
        tree.set_ref("copy", "runs", workspace=self.ws)
        tree.checkout("runs", self.tmp / "co.json", workspace=self.ws)
        tree.gc(grace_s=0, workspace=self.ws)
        schemas = {name: tree.schema(name) for name in tf.SCHEMA_NAMES}
        tf.assert_conforms(self, json.loads((tf.store_dir(self.ws) / "VERSION").read_bytes()), schemas["tree"],
                           "VERSION")
        for path in sorted((tf.store_dir(self.ws) / "nodes").glob("*.json")):
            document = json.loads(path.read_bytes())
            tf.assert_conforms(self, document, schemas["node"], path.name)
            for artifact in document["identity"]["artifacts"]:
                tf.assert_conforms(self, artifact, schemas["artifact"], f"{path.name} artifact")
        events = tf.raw_events(self.ws)
        self.assertEqual(sorted({e["type"] for e in events}), ["commit", "gc", "head", "ref"])
        for event in events:
            tf.assert_conforms(self, event, schemas["event"], f"event {event['seq']}")
        self.assertEqual(events[0]["summary"], "dmd")
        broken = dict(events[0])
        del broken["node_id"]
        self.assertTrue(tf.schema_errors(broken, schemas["event"]), "a commit event needs its node_id")


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------------------------- review regressions

@requires_engine
class ReviewRegressionTests(TreeCase):
    def _unreachable(self, name, radius):
        """A node committed on a side branch that then moves away (unreachable), its files aged past the grace. It is
        committed without a milestone: a milestone is never collected."""
        base = self.commit(self.project("base"))["node_id"]
        node = self.commit(self.project(name, radius), branch="side", parents=[base], mark=False)["node_id"]
        tree.set_ref("side", base, workspace=self.ws)
        tf.age_store(self.ws)
        return base, node

    def test_checkout_refuses_a_node_gc_removed_before_head_moved(self):
        from unittest import mock

        from os_optics_kit.tree import api

        _base, gone = self._unreachable("gone", 9.0)
        head = tf.read_head(self.ws)
        real = api._move_head

        def gc_then_move(*args, **kwargs):
            tree.gc(grace_s=0, workspace=self.ws)
            return real(*args, **kwargs)

        with mock.patch.object(api, "_move_head", gc_then_move):
            self.refuse("NODE_NOT_FOUND", tree.checkout, gone, self.tmp / "co" / "p.json")
        self.assertEqual(tf.read_head(self.ws), head)
        tf.check_consistent(self.ws)

    def test_explicit_parent_collected_while_committing(self):
        """An old unreachable explicit parent: a gc with the default grace keeps it (the new node is recent and names
        it); a gc with grace 0 removes it, and the commit is refused instead of pointing a ref at a lost parent."""
        from unittest import mock

        from os_optics_kit.tree import store

        _base, parent = self._unreachable("parent", 9.0)
        real = store.crash_point

        def collect(grace_s):
            def hook(name):
                if name == "after-publish-node":
                    tree.gc(grace_s=grace_s, workspace=self.ws)
                return real(name)
            return hook

        with mock.patch.object(store, "crash_point", collect(3600.0)):
            # on the existing branch 'side': a new solution's record would name the parent as where it starts, and gc
            # keeps such a node (tests/test_tree_solutions.py)
            kept = self.commit(self.project("child", 8.0), branch="side", parents=[parent], mark=False)
        self.assertTrue(tf.node_path(self.ws, parent).is_file())
        tf.check_node_blobs(self.ws, kept["node_id"])
        tree.set_ref("side", _base, workspace=self.ws)  # parent and child unreachable again
        tf.age_store(self.ws)
        with mock.patch.object(store, "crash_point", collect(0.0)):
            self.refuse("NODE_NOT_FOUND", tree.commit, str(self.project("child2", 7.0)), branch="lost",
                        parents=[parent])
        self.assertIsNone(tf.read_ref(self.ws, "lost"))
        self.assertFalse((tf.store_dir(self.ws) / "solutions" / "lost.json").exists(),
                         "a refused first commit leaves no solution record naming the lost parent")
        tf.check_consistent(self.ws)

    def test_metrics_file_bounds_is_an_object(self):
        project = self.project("b", 10.0)
        path = tf.metrics_file(self.tmp / "m.json", tf.project_facts(project)["hash"],
                               [{"id": "spot", "value": 1.0, "unit": "mm", "bounds": [0, 0.03]}])
        self.refuse("METRICS_INVALID", tree.commit, str(project), metrics=str(path))

    def test_catalog_free_runs_compare_across_active_catalogs(self):
        """Two catalog-free runs (catalog_version null) stay comparable when the active catalog release differs
        between their commits: the run's own catalog identity counts."""
        from unittest import mock

        from os_optics_kit.tree import nodes

        ids = []
        for name, radius, active in (("a", 12.5, "2026-01-01.1"), ("b", 10.0, "2026-02-01.1")):
            project = self.project(name, radius)
            run = tf.run_project(project, self.tmp / f"run-{name}")
            block = {"pinned_version": None, "active_version": active, "active_sha256": "0" * 64}
            with mock.patch.object(nodes, "catalog_block", lambda _pinned, block=block: dict(block)):
                ids.append(self.commit(project, run=str(run), branch=name, parents=[])["node_id"])
        metrics = tree.diff(*ids, metrics_only=True, workspace=self.ws)["metrics"]
        self.assertIs(metrics["comparable"], True, metrics)


# --------------------------------------------------------------------------------------------- run binding (#157 review)

def _swap_run(source: Path, target: Path):
    """Replace every file of the run ``target`` with the file of the same name of the run ``source`` (atomically
    per file), as another run written over it would."""
    for path in sorted(source.iterdir()):
        if path.is_file():
            staged = target / f".{path.name}.swap"
            shutil.copyfile(path, staged)
            os.replace(staged, target / path.name)


@requires_engine
class RunBindingTests(TreeCase):
    """The node's Project, the freshness answer, the metrics and the archived evidence are one Project and one
    generation of one run, whatever happens to the Project file and the run directory while ``commit`` reads them."""

    def setUp(self):
        super().setUp()
        self.a = self.project("a", 12.5)
        self.b_document = tf.radius_project(9.5)
        self.b = tf.write_json(self.tmp / "in" / "b.json", self.b_document)
        self.facts_a, self.facts_b = tf.project_facts(self.a), tf.project_facts(self.b)
        self.assertNotEqual(self.facts_a["hash"], self.facts_b["hash"])

    def replaced_after_load(self):
        """Patch: the Project file is replaced by Project B right after ``commit`` loaded it."""
        from unittest import mock

        from os_optics_kit.tree import nodes

        real = nodes.load_project_file

        def load_then_replace(path):
            loaded = real(path)
            staged = tf.write_json(Path(path).with_name("staged.json"), self.b_document)
            os.replace(staged, path)
            return loaded

        return mock.patch.object(nodes, "load_project_file", load_then_replace)

    def binding(self, node_id, run_files):
        """Assert the node's metrics, provenance and evidence are the run whose files are ``run_files``."""
        identity = self.node(node_id)["identity"]
        provenance = identity["metrics"]["provenance"]
        record = json.loads(run_files["local_validation.json"])
        self.assertEqual(provenance["project_hash"], identity["project"]["hash"])
        self.assertEqual(record["project"]["project_hash"]["digest"], identity["project"]["hash"])
        self.assertEqual(provenance["engine_input_hash"], record["input_hash"]["digest"])
        self.assertEqual(provenance["result_hash"], record["result_hash"]["digest"])
        by_role = {a["role"]: a for a in identity["artifacts"]}
        for role, name in (("run.manifest", "manifest.json"), ("run.record", "local_validation.json"),
                           ("run.result", "simulation_result.json")):
            self.assertEqual(by_role[role]["sha256"], tf.sha256(run_files[name]), role)
        shown = tree.show(node_id, workspace=self.ws)["verification"]
        self.assertEqual(shown["metrics"], {"ok": True, "problems": []}, shown)
        self.assertIs(shown["ok"], True, shown)
        return identity

    @staticmethod
    def files_of(run: Path) -> dict:
        return {p.name: p.read_bytes() for p in run.iterdir() if p.is_file()}

    def test_matching_run_binds_project_run_and_evidence(self):
        run = tf.run_project(self.a, self.tmp / "run-a")
        files = self.files_of(run)
        result = self.commit(self.a, run=str(run))
        self.assertEqual(result["project_hash"], self.facts_a["hash"])
        self.binding(result["node_id"], files)

    def test_project_replaced_after_load_refuses_the_other_designs_run(self):
        """Reviewed head: the run of B was CURRENT for A's node (freshness re-read the replaced file)."""
        run_b = tf.run_project(self.b, self.tmp / "run-b")
        with self.replaced_after_load():
            error = self.refuse("METRICS_STALE", tree.commit, str(self.a), run=str(run_b))
        self.assertEqual(error["project_hash"], self.facts_a["hash"], error)
        self.assertEqual(error["run_project_hash"], self.facts_b["hash"], error)
        self.assertIsNone(tf.read_ref(self.ws, "s1"))

    def test_project_replaced_after_load_keeps_the_loaded_projects_run(self):
        run_a = tf.run_project(self.a, self.tmp / "run-a")
        files = self.files_of(run_a)
        with self.replaced_after_load():
            result = self.commit(self.a, run=str(run_a))
        self.assertEqual(result["project_hash"], self.facts_a["hash"])
        self.assertEqual(json.loads(self.a.read_text(encoding="utf-8")), self.b_document)  # the file was replaced; the node is the Project commit loaded
        self.binding(result["node_id"], files)

    def test_run_replaced_after_it_was_read_is_not_mixed_in(self):
        """Reviewed head: freshness read run A, the summary and the evidence read the run of B written over it."""
        from unittest import mock

        from os_optics_kit.tree import nodes

        run_a = tf.run_project(self.a, self.tmp / "run-a")
        run_b = tf.run_project(self.b, self.tmp / "run-b")
        files = self.files_of(run_a)
        real = nodes.run_files

        def read_then_replace(run_dir):
            read = real(run_dir)
            _swap_run(run_b, Path(run_dir))
            return read

        with mock.patch.object(nodes, "run_files", read_then_replace):
            result = self.commit(self.a, run=str(run_a))
        replaced = (run_b / "local_validation.json").read_bytes()
        self.assertEqual(self.files_of(run_a)["local_validation.json"], replaced, "the run directory was replaced")
        self.assertNotEqual(files["local_validation.json"], replaced)
        self.binding(result["node_id"], files)

    def test_run_replaced_while_it_is_read_is_refused(self):
        """The run is replaced right after its manifest was read: the files read next are another generation, which
        does not verify against that manifest, so the run is refused and nothing is committed."""
        from unittest import mock

        run_a = tf.run_project(self.a, self.tmp / "run-a")
        run_b = tf.run_project(tf.write_json(self.tmp / "in" / "a2.json", tf.radius_project(12.5, focus_max_mm=0.5)),
                               self.tmp / "run-a2")
        real = Path.read_bytes
        swapped = []

        def read_bytes(path):
            data = real(path)
            if path == run_a / "manifest.json" and not swapped:
                swapped.append(path)
                _swap_run(run_b, run_a)
            return data

        with mock.patch.object(Path, "read_bytes", read_bytes):
            error = self.refuse("METRICS_STALE", tree.commit, str(self.a), run=str(run_a))
        self.assertEqual(swapped, [run_a / "manifest.json"])
        self.assertIn("RUN_UNVERIFIED", error["reasons"], error)
        self.assertIsNone(tf.read_ref(self.ws, "s1"))

    def test_verification_reports_metrics_of_another_project_or_run(self):
        """A node whose metrics name another Project, or whose archived record is another run's, fails ``show`` and
        ``verify`` (engine-free binding check), with the run directories gone."""
        from os_optics_kit.tree import nodes, store as st

        run_a = tf.run_project(self.a, self.tmp / "run-a")
        run_b = tf.run_project(self.b, self.tmp / "run-b")
        good = self.commit(self.a, run=str(run_a))["node_id"]
        record_b = (run_b / "local_validation.json").read_bytes()
        shutil.rmtree(run_a)
        shutil.rmtree(run_b)
        tree_store = st.open_store(self.ws)

        def forged(change) -> str:
            identity = json.loads(json.dumps(self.node(good)["identity"]))
            change(identity)
            document = nodes.node_document(identity)
            tree_store.publish(tree_store.node_path(document["node_id"]), nodes.node_bytes(document),
                               lambda data: True)
            return document["node_id"]

        def other_project(identity):
            identity["metrics"]["provenance"]["project_hash"] = self.facts_b["hash"]

        def other_record(identity):
            blob = nodes.Blob("run.record", "local_validation.json", record_b)
            tree_store.publish(tree_store.artifact_path(blob.sha256, blob.ext), blob.data, lambda data: True)
            old = next(a for a in identity["artifacts"] if a["role"] == "run.record")
            identity["artifacts"] = [a for a in identity["artifacts"] if a is not old] + [blob.ref()]
            identity["metrics"]["provenance"]["evidence"] = [
                blob.sha256 if d == old["sha256"] else d for d in identity["metrics"]["provenance"]["evidence"]]

        for change, expected in ((other_project, "computed for Project"),
                                 (other_record, "not the one the archived manifest.json lists")):
            node_id = forged(change)
            shown = tree.show(node_id, workspace=self.ws)["verification"]
            self.assertIs(shown["ok"], False, shown)
            self.assertIs(shown["metrics"]["ok"], False, shown)
            self.assertTrue(any(expected in p for p in shown["metrics"]["problems"]), shown["metrics"])
            self.assertTrue(all(a["ok"] for a in shown["artifacts"]), "every blob itself verifies")
            self.assertIs(tree.verify(node_id, workspace=self.ws)["ok"], False)
        self.assertIs(tree.show(good, workspace=self.ws)["verification"]["ok"], True)

    def test_run_of_configurations_is_not_readable(self):
        from tests import lens_export_fixtures as lf
        from os_optics.local import json_api

        project = tf.write_json(self.tmp / "in" / "configured.json", lf.configured_project())
        reply = json_api.run_project(str(project), output_dir=str(self.tmp / "run-c"))
        self.assertTrue(reply.get("ok"), reply)
        self.refuse("RUN_NOT_READABLE", tree.commit, str(project), run=str(self.tmp / "run-c"))

    def forge(self, good, change) -> str:
        """Publish a copy of node ``good`` with ``change(identity, publish)`` applied (a new node id) and return it;
        ``publish(role, name, data)`` archives bytes and returns their artifact reference."""
        from os_optics_kit.tree import nodes, store as st

        tree_store = st.open_store(self.ws)

        def publish(role, name, data):
            blob = nodes.Blob(role, name, data)
            tree_store.publish(tree_store.artifact_path(blob.sha256, blob.ext), blob.data, lambda _data: True)
            return blob.ref()

        identity = json.loads(json.dumps(self.node(good)["identity"]))
        change(identity, publish)
        document = nodes.node_document(identity)
        tree_store.publish(tree_store.node_path(document["node_id"]), nodes.node_bytes(document), lambda _data: True)
        return document["node_id"]

    @staticmethod
    def replace_evidence(role, data):
        """A change that swaps the evidence of ``role`` for ``data`` (artifact and provenance)."""
        def change(identity, publish):
            old = next(a for a in identity["artifacts"] if a["role"] == role)
            new = publish(role, old["name"], data)
            identity["artifacts"] = [a for a in identity["artifacts"] if a is not old] + [new]
            provenance = identity["metrics"]["provenance"]
            provenance["evidence"] = [new["sha256"] if d == old["sha256"] else d for d in provenance["evidence"]]
        return change

    def test_verification_never_raises_on_evidence_of_another_shape(self):
        run = tf.run_project(self.a, self.tmp / "run-a")
        good = self.commit(self.a, run=str(run))["node_id"]
        forged = [self.forge(good, self.replace_evidence(role, data)) for role, data in (
            ("run.manifest", b'{"files": 5}'), ("run.manifest", b'{"files": [{"name": []}]}'),
            ("run.manifest", b"[1, 2]"), ("run.record", b'{"project": [1]}'), ("run.record", b'"text"'),
            ("run.record", b"not json"))]
        for node_id in forged:
            shown = tree.show(node_id, workspace=self.ws)["verification"]
            self.assertIs(shown["ok"], False, shown)
            self.assertTrue(shown["metrics"]["problems"], shown)
            code, out, err = tf.run_node("show", node_id, workspace=self.ws)
            self.assertEqual((code, out["verification"]["ok"]), (0, False), err)
        everything = tree.verify(workspace=self.ws)
        by_id = {item["node_id"]: item["ok"] for item in everything["nodes"]}
        self.assertEqual(by_id, {good: True, **dict.fromkeys(forged, False)}, everything)

    def test_verification_requires_the_run_evidence_a_commit_archives(self):
        run = tf.run_project(self.a, self.tmp / "run-a")
        good = self.commit(self.a, run=str(run))["node_id"]
        manifest_b = (tf.run_project(self.b, self.tmp / "run-b") / "manifest.json").read_bytes()

        def drop(*roles):
            def change(identity, _publish):
                gone = {a["sha256"] for a in identity["artifacts"] if a["role"] in roles}
                identity["artifacts"] = [a for a in identity["artifacts"] if a["role"] not in roles]
                provenance = identity["metrics"]["provenance"]
                provenance["evidence"] = [d for d in provenance["evidence"] if d not in gone]
            return change

        for change, expected in ((drop("run.record"), "lack their archived local_validation.json"),
                                 (drop(*RUN_ROLES), "lack their archived manifest.json"),
                                 (self.replace_evidence("run.manifest", manifest_b), "manifest.json states project_hash")):
            shown = tree.show(self.forge(good, change), workspace=self.ws)["verification"]
            self.assertIs(shown["metrics"]["ok"], False, shown)
            self.assertTrue(any(expected in p for p in shown["metrics"]["problems"]), shown["metrics"])

    def test_caller_artifact_reusing_an_evidence_role_verifies(self):
        """A caller's --artifact with an evidence role (here the run's own files under the wrong role) is kept as
        given; the node commit wrote still verifies."""
        run = tf.run_project(self.a, self.tmp / "run-a")
        files = self.files_of(run)
        for index, artifact in enumerate((f"run.manifest={run / 'local_validation.json'}",
                                          f"run.manifest={run / 'simulation_result.json'}",
                                          f"run.record={run / 'manifest.json'}")):
            result = self.commit(self.a, run=str(run), artifacts=[artifact], branch=f"b{index}", parents=[])
            identity = self.node(result["node_id"])["identity"]
            self.assertEqual(len(identity["artifacts"]), 4, identity["artifacts"])
            shown = tree.show(result["node_id"], workspace=self.ws)["verification"]
            self.assertEqual(shown["metrics"], {"ok": True, "problems": []}, shown)
            self.assertIs(tree.verify(result["node_id"], workspace=self.ws)["ok"], True)
        self.assertTrue(files)
