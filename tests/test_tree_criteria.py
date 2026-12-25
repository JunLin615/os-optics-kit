"""The answer of a ``delivery`` mark names what the design is judged by now and was not at first (#229): a changed or
dropped criterion with its original, the step that changed it, the reason recorded there and the result under the
original. Real runs of the catalog-free expander Project."""

from __future__ import annotations

from pathlib import Path

from os_optics_kit import tree
from os_optics_kit.tree import store as st
from tests import tree_fixtures as tf
from tests.test_tree_solutions import DOT, SolutionCase
from tests.workflow_fixtures import by_id, requires_engine


@requires_engine
class DeliveryCriteriaTests(SolutionCase):
    def setUp(self):
        super().setUp()
        self.document = tf.radius_project()
        self.count = 0

    def target(self, name: str) -> dict:
        return by_id(self.document["targets"], "target_id", name)

    def save(self) -> Path:
        self.count += 1
        return tf.write_json(self.tmp / "in" / f"{self.count}.json", self.document)

    def commit(self, message: str, **kwargs) -> dict:
        """The Project as it stands, run with the Engine and committed with its run."""
        project = self.save()
        run = tf.run_project(project, self.tmp / "runs" / str(self.count))
        return tree.commit(str(project), run=str(run), message=message, workspace=self.ws, **kwargs)

    def delivered(self, ref: str = "s1") -> dict:
        return tree.mark(ref, "delivery", workspace=self.ws)["criteria_changes"]

    def test_a_target_replaced_after_it_was_missed(self):
        """The regression case: a waist within 1 % was missed, a beam radius within 2 % took its place."""
        waist = {"target_id": "waist", "metric": "waist_radius_x_mm", "observation_id": "collimated",
                 "target_value": 1.0, "tolerance_rel": 0.01, "unit": "mm", "parameters": []}
        beam = self.document["targets"].pop(0)
        self.document["targets"].insert(0, waist)
        first = self.commit("baseline")
        self.document["targets"][0] = beam
        second = self.commit("a collimated beam has its waist far away; judge the radius on the plane")
        (row,) = self.delivered()["targets"]
        self.assertEqual((row["id"], row["change"], row["criterion"]["metric"], row["criterion"]["tolerance_rel"]),
                         ("waist", "absent", "waist_radius_x_mm", 0.01))
        (step,) = row["nodes"]
        self.assertEqual((step["node_id"], step["message"]),
                         (second["node_id"], "a collimated beam has its waist far away; judge the radius on the plane"))
        self.assertEqual([(a["id"], a["metric"], a["tolerance_rel"]) for a in step["added"]],
                         [("expanded_radius", "beam_radius_mm", 0.02)])
        missed = row["original_result"]
        self.assertEqual((missed["status"], missed["node_id"], missed["label"]), ("FAIL", first["node_id"], f"s1{DOT}1"))
        self.assertIsInstance(missed["value"], float)

    def test_a_loosened_bound_is_judged_again_under_the_original(self):
        self.target("spot_radius")["maximum"] = 0.01
        self.commit("baseline")
        self.target("spot_radius")["maximum"] = 0.012
        self.commit("allow 12 um")
        self.target("spot_radius")["maximum"] = 0.05
        done = self.commit("allow 50 um", marks=["delivery"])
        (row,) = done["criteria_changes"]["targets"]
        self.assertEqual((row["id"], row["change"], row["changes"]),
                         ("spot_radius", "changed", [{"path": "maximum", "before": 0.01, "after": 0.05}]))
        self.assertEqual([step["message"] for step in row["nodes"]], ["allow 12 um", "allow 50 um"])
        result = row["original_result"]
        self.assertEqual((result["status"], result["node_id"]), ("FAIL", done["node_id"]))
        self.assertTrue(0.01 < result["value"] < 0.05, result)
        # back to the original: nothing to tell
        self.target("spot_radius")["maximum"] = 0.01
        self.commit("back to 10 um")
        self.assertEqual(self.delivered(), {"targets": [], "conditions": [], "planes": []})

    def test_another_plane_aperture_or_source_is_told(self):
        self.commit("baseline")
        self.document["observations"][1]["aperture"]["radius_mm"] = 5.0
        self.document["observations"][1]["pose"]["position_mm"][0] += 1.0
        source = by_id(self.document["components"], "instance_id", "SRC")["source_model"]
        source["waist_radius_mm"] = 0.4
        self.commit("smaller detector and beam")
        found = self.delivered()
        self.assertEqual([(row["id"], row["changes"]) for row in found["targets"]],
                         [(name, [{"path": "plane.aperture.radius_mm", "before": 12.5, "after": 5.0}])
                          for name in ("spot_radius", "waist_on_plane")])
        self.assertEqual(found["conditions"],
                         [{"path": "sources[SRC].waist_radius_mm", "before": 0.5, "after": 0.4}])
        self.assertEqual([(entry["path"], entry["after"] - entry["before"]) for entry in found["planes"]],
                         [("focus.position_mm[0]", 1.0)])

    def test_a_design_change_and_an_added_or_steering_target_are_not_listed(self):
        self.document["targets"].append({"target_id": "assumed_waist", "metric": "waist_radius_x_mm",
                                         "observation_id": "focus", "maximum": 0.1, "unit": "mm", "parameters": []})
        added = self.document["targets"].pop(0)
        self.commit("baseline")
        self.document["targets"] = [added, *self.document["targets"][:-1]]
        lens = by_id(self.document["components"], "instance_id", "L2")
        lens["nominal_pose"]["position_mm"][0] += 0.5
        self.commit("move L2")
        self.assertEqual(self.delivered(), {"targets": [], "conditions": [], "planes": []})

    def test_starting_over_does_not_hide_the_first_criterion(self):
        self.commit("baseline")
        tree.solution_start("fresh", workspace=self.ws)
        self.target("spot_radius")["maximum"] = 0.05
        fresh = self.commit("a new start", branch="fresh")
        self.assertEqual(fresh["parents"], [])
        (row,) = self.delivered("fresh")["targets"]
        self.assertEqual(row["changes"], [{"path": "maximum", "before": 0.02, "after": 0.05}])
        self.assertEqual([step["node_id"] for step in row["nodes"]], [fresh["node_id"]])
        # what came later does not count against an earlier delivery
        self.assertEqual(self.delivered("s1")["targets"], [])

    def test_a_run_gives_no_reason_and_a_metrics_file_criterion_counts(self):
        project = self.save()
        digest = tf.project_facts(project)["hash"]

        def record(limit: float, **kwargs) -> dict:
            path = tf.metrics_file(self.tmp / f"m{limit}.json", digest, [
                {"id": "mtf_50", "metric": "mtf", "value": 0.35, "unit": "1", "bounds": {"min": limit}}])
            return tree.commit(str(project), metrics=str(path), workspace=self.ws, **kwargs)

        record(0.4, message="baseline")
        record(0.3, message="run 2", auto=True, kind="run")
        (row,) = self.delivered()["targets"]
        self.assertEqual(row["changes"], [{"path": "min", "before": 0.4, "after": 0.3}])
        self.assertEqual([step["message"] for step in row["nodes"]], [None], "a run's label is no reason")
        self.assertEqual((row["original_result"]["value"], row["original_result"]["status"]), (0.35, "FAIL"))
        # the same Project recorded again with other metrics is still judged by it; a changed one was not evaluated
        self.commit("same design, its run")
        self.assertEqual([row["change"] for row in self.delivered()["targets"]], ["changed"])
        self.document["observations"][0]["pose"]["position_mm"][0] += 1.0
        self.commit("moved plane")
        self.assertEqual([(row["id"], row["change"]) for row in self.delivered()["targets"]], [("mtf_50", "absent")])

    def test_a_node_that_cannot_be_read_is_counted_and_only_a_delivery_answers(self):
        first = self.commit("baseline")
        self.target("spot_radius")["maximum"] = 0.05
        self.commit("allow 50 um")
        self.assertNotIn("criteria_changes", tree.mark("s1", "milestone", workspace=self.ws))
        (st.open_tree(self.ws).root / "nodes" / f"{first['node_id']}.json").write_text("{}", encoding="utf-8")
        found = self.delivered()
        self.assertEqual((found["unread"], found["targets"]), (1, []))
        self.assertNotIn("criteria_changes", tree.mark("s1", "delivery", on=False, workspace=self.ws))
