"""Raw file identity, physical ancestry and method reuse have different scopes."""

from __future__ import annotations

from os_optics_kit import node_tool, tree
from os_optics_kit.team import api

from tests import tree_fixtures as tf
from tests.test_team import TeamCase
from tests.workflow_fixtures import invoke, requires_engine


class PrescriptionTests(TeamCase):
    def test_inventory_deduplicates_bytes_without_guessing_architectures(self):
        a = self.write("a.dat", "r=22")
        b = self.write("b.dat", "r=22")
        c = self.write("c.dat", "r=22.0")
        h = tf.sha256(a.read_bytes())
        missing = "0" * 64
        result = tree.audit_prescriptions([
            {"path": a, "sha256": h, "architecture": "doublet", "score": 11},
            {"path": b, "architecture": "doublet"}, {"path": b, "architecture": "doublet"},
            {"path": c, "parents": [h, missing]}])
        self.assertEqual((result["files"], result["unique_prescriptions"]), (3, 2))
        self.assertEqual(result["architecture_labels"], ["doublet"])
        self.assertEqual(result["unclassified"], [tf.sha256(c.read_bytes())])
        self.assertEqual({e["parent_sha256"]: e["parent_state"] for e in result["edges"]},
                         {h: "indexed", missing: "missing"})
        self.assertNotIn("score", result["records"][0])
        labels = tree.audit_prescriptions([{"path": a, "architecture": "a"}, {"path": b, "architecture": "b"}])
        self.assertEqual(labels["conflicting_labels"], {h: ["a", "b"]})
        self.refused("PRESCRIPTION_MISMATCH", tree.audit_prescriptions, [{"path": c, "sha256": h}])
        for invalid in ("prefix", h):
            self.refused("ARGUMENTS_INVALID", tree.audit_prescriptions, [{"path": a, "parents": [invalid]}])

    @requires_engine
    def test_original_bytes_are_evidence_and_never_inferred_from_the_project(self):
        trial = tf.write_json(self.ws / "trial.json", tf.radius_project(12.5))
        a, b = self.write("a.dat", "r=22"), self.write("b.dat", "r=22.0")
        h = tf.sha256(a.read_bytes())
        self.refused("ARGUMENTS_INVALID", tree.commit, trial, architecture="singlet", workspace=self.ws)
        first = tree.commit(trial, prescription=a, workspace=self.ws)["node_id"]
        a.unlink()
        code, out, error = invoke(node_tool.main, ["commit", str(trial), "--prescription", str(b),
                                                  "--physical-parent", h, "--architecture", "singlet",
                                                  "--parent", "none", "--branch", "second", "--workspace", str(self.ws)])
        self.assertEqual(code, 0, error)
        second = out["node_id"]
        self.assertEqual(out["parents"], [])
        result = tree.diff(first, second, workspace=self.ws)
        self.assertTrue(result["same_project"])
        self.assertFalse(result["prescriptions"]["same_bytes"])
        code, report, error = invoke(node_tool.main, ["lineage", "--workspace", str(self.ws)])
        self.assertEqual(code, 0, error)
        self.assertEqual(report["edges"], [{"child_sha256": tf.sha256(b.read_bytes()), "parent_sha256": h,
                                            "parent_state": "indexed"}])
        entry = tree.log(second, workspace=self.ws)["nodes"][0]
        self.assertEqual(entry["prescription"]["architecture"], "singlet")
        node = tree.open_tree(self.ws).read_node(second)
        tf.assert_conforms(self, node, tree.schema("node"), "node")
        self.assertTrue(tree.verify(workspace=self.ws)["ok"])
        tree.open_tree(self.ws).artifact_path(h, "dat").unlink()
        self.refused("TREE_OBJECT_MISSING", tree.lineage, workspace=self.ws)
        self.assertFalse(tree.verify(workspace=self.ws)["ok"])

    @requires_engine
    def test_method_pins_evidence_without_turning_an_old_rule_into_a_requirement(self):
        self.init()
        trial = tf.write_json(self.ws / "trial.json", tf.radius_project(12.5))
        first = tree.commit(trial, workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.ledger_add, "criterion", "pupil", rule="old", workspace=self.ws)
        self.refused("REF_NOT_FOUND", api.ledger_add, "method", "bend", strength="paired", conditions="visible",
                     node="absent", workspace=self.ws)
        code, out, error = self.cli("ledger", "add", "method", "bend", "--conditions", "633 nm",
                                    "--strength", "paired", "--counterexample", "fast stop", "--node", "HEAD",
                                    "--rule", "merit-v1")
        self.assertEqual(code, 0, error)
        tree.commit(trial, message="another note", workspace=self.ws)
        record, = api.ledger_list(["method"], workspace=self.ws)["entries"]
        self.assertEqual(record["node"], {"id": first["node_id"], "requirement": first["requirement"]})
        self.assertEqual(record["rule"], "merit-v1")
        self.assertEqual(api.ledger_list(["criterion", "user-change"], workspace=self.ws)["entries"], [])
        api.skill_new("bend", description="Bend the lens", scope="task", from_entries=[out["id"]], workspace=self.ws)
        text = api.skill_show("bend", workspace=self.ws)["text"]
        for expected in ("633 nm", "fast stop", "merit-v1", first["node_id"]):
            self.assertIn(expected, text)
