"""The answer of a ``delivery`` mark names what the design is judged by now and was not at first (#229): a changed or
dropped criterion with its original, the step that changed it, the reason recorded there and the result under the
original. Real runs of the catalog-free expander Project."""

from __future__ import annotations

from pathlib import Path
import unittest

from os_optics_kit import tree
from os_optics_kit.tree import criteria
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


def tolerance_summary(*, passes: int = 18, samples: int = 20, goal: dict | None = None, sigma: float = 0.02,
                      compensated_passes: int | None = None, zero: bool = False) -> dict:
    """The parts of a tolerance study's ``summary.json`` that say what it judged by and what it found."""
    summary = {
        "kind": "opensci-example.tolerance-study-summary", "status": "COMPLETED",
        "sampling": {"generator": "numpy.random.Generator(PCG64)", "seed": 7, "samples": samples,
                     "zero_tolerance": zero},
        "parameters": [{"name": "L2_axial", "unit": "mm", "nominal": 0,
                        "distribution": {"kind": "normal", "sigma": sigma, "mean_offset": 0, "bounds": [-0.06, 0.06]},
                        "description": f"normal sigma {sigma}"}],
        "selected_targets": ["spot_radius"],
        "counts": {"requested": samples, "pass_fraction": {"numerator": passes, "denominator": samples}},
    }
    if goal is not None:
        summary["yield_goal"] = {**goal, "definition": "..."}
    if compensated_passes is not None:
        summary["compensation"] = {
            "objective": [{"target": "spot_radius", "unit": "mm", "goal": 0, "scale": 0.02}],
            "compensators": [{"name": "refocus", "unit": "mm", "nominal": 0, "bounds": [-2, 2], "tolerance": 0.002}],
            "solver": {"solver": "coordinate", "max_evaluations": 100, "max_sweeps": 4, "cost_tolerance": 1e-6},
            "requested": samples, "compensated_or_as_built": {"by_outcome": {"PASS": compensated_passes}}}
    return summary


@requires_engine
class DeliveryStudyCriteriaTests(SolutionCase):
    """A tolerance study's yield goal, compensation and method, compared at delivery (#229 item 1)."""

    def setUp(self):
        super().setUp()
        self.project = tf.write_json(self.tmp / "in" / "p.json", tf.radius_project())
        self.count = 0

    def study(self, summary: dict, message: str | None = None, **kwargs) -> dict:
        self.count += 1
        path = tf.write_json(self.tmp / "studies" / f"{self.count}.json", summary)
        return tree.commit(str(self.project), artifacts=[f"study.result={path}"], message=message,
                           workspace=self.ws, **kwargs)

    def delivered(self) -> dict:
        return tree.mark("s1", "delivery", workspace=self.ws)["criteria_changes"]

    def test_a_lowered_yield_goal_is_judged_again_under_the_original(self):
        """S3: 95 % was the agent's own goal; the study reached 18 of 20, and the goal became 85 %."""
        self.study(tolerance_summary(goal={"pass_fraction": 0.95, "stage": "as_built"}), "tolerance study")
        lowered = self.study(tolerance_summary(goal={"pass_fraction": 0.85, "stage": "as_built"}),
                             "95 % is out of reach without a focus adjustment")
        found = self.delivered()
        self.assertEqual(found["targets"], [])
        (row,) = found["studies"]
        self.assertEqual((row["id"], row["change"], row["changes"]),
                         ("tolerance", "changed", [{"path": "yield_goal.pass_fraction", "before": 0.95, "after": 0.85}]))
        self.assertEqual([(s["node_id"], s["message"]) for s in row["nodes"]],
                         [(lowered["node_id"], "95 % is out of reach without a focus adjustment")])
        self.assertEqual((row["study"]["node_id"], row["study"]["same_project"]), (lowered["node_id"], True))
        result = row["original_result"]["yields"]["as_built"]
        # 18 / 20 = 0.9: the Wilson 95 % interval (0.699, 0.972) holds 0.95, so the original goal is not decided
        self.assertEqual((result["passes"], result["samples"], result["fraction"], result["status"]),
                         (18, 20, 0.9, "UNKNOWN"))
        self.assertAlmostEqual(result["wilson_95"]["low"], 0.6990, places=3)
        self.assertEqual(row["original_result"]["node_id"], lowered["node_id"])

    def test_a_tightened_budget_or_an_added_compensation_finds_the_original_result_where_it_was_evaluated(self):
        first = self.study(tolerance_summary(passes=8, goal={"pass_fraction": 0.9, "stage": "as_built"}))
        self.study(tolerance_summary(passes=19, sigma=0.01, compensated_passes=20,
                                     goal={"pass_fraction": 0.9, "stage": "compensated"}), "tighter spacing, refocus")
        (row,) = self.delivered()["studies"]
        paths = [c["path"] for c in row["changes"]]
        self.assertEqual(paths, ["yield_goal.stage", "compensation", "method.parameters.L2_axial.distribution.sigma"])
        self.assertEqual(row["changes"][0], {"path": "yield_goal.stage", "before": "as_built", "after": "compensated"})
        self.assertIsNone(row["changes"][1]["before"])
        original = row["original_result"]
        self.assertEqual(original["node_id"], first["node_id"])
        self.assertEqual((original["yields"]["as_built"]["fraction"], original["yields"]["as_built"]["status"]),
                         (0.4, "FAIL"))

    def test_no_change_no_study_and_a_zero_tolerance_study(self):
        self.study(tolerance_summary())
        self.study(tolerance_summary(passes=15))  # another result under the same criteria: nothing to tell
        self.assertEqual(self.delivered()["studies"], [])
        tree.solution_start("fresh", workspace=self.ws)
        self.study(tolerance_summary(zero=True), branch="fresh")
        (row,) = tree.mark("fresh", "delivery", workspace=self.ws)["criteria_changes"]["studies"]
        self.assertEqual(row["changes"], [{"path": "method.zero_tolerance", "before": False, "after": True}])
        self.assertEqual(set(row["original_result"]["yields"]), {"as_built"})
        moved = tf.radius_project()
        by_id(moved["components"], "instance_id", "L2")["nominal_pose"]["position_mm"][0] += 0.5
        project = tf.write_json(self.tmp / "in" / "q.json", moved)
        tree.solution_start("bare", workspace=self.ws)
        tree.commit(str(project), message="a design without a study", branch="bare", workspace=self.ws)
        (absent,) = tree.mark("bare", "delivery", workspace=self.ws)["criteria_changes"]["studies"]
        self.assertEqual((absent["change"], absent["criterion"]["yield_goal"]), ("absent", None))
        self.assertEqual(absent["original_result"]["same_project"], False)

    def test_a_tree_without_studies_answers_as_before(self):
        tree.commit(str(self.project), message="baseline", workspace=self.ws)
        self.assertNotIn("studies", self.delivered())

    def loosen(self, name: str = "loose.json") -> None:
        """The Project from now on: ``spot_radius`` allowed 50 um instead of 20 um."""
        loose = tf.radius_project()
        by_id(loose["targets"], "target_id", "spot_radius")["maximum"] = 0.05
        self.project = tf.write_json(self.tmp / "in" / name, loose)

    def test_a_target_loosened_before_a_later_study_is_a_change_of_its_criteria(self):
        """Review of #339: a study run after its selected target was loosened is no result under the original."""
        first = self.study(tolerance_summary(passes=10, goal={"pass_fraction": 0.6, "stage": "as_built"}), "first study")
        self.loosen()
        later = self.study(tolerance_summary(passes=20, goal={"pass_fraction": 0.5, "stage": "as_built"}),
                           "loosened spot, lowered goal")
        (row,) = self.delivered()["studies"]
        self.assertEqual(row["changes"], [
            {"path": "yield_goal.pass_fraction", "before": 0.6, "after": 0.5},
            {"path": "method.acceptance.spot_radius.maximum", "before": 0.02, "after": 0.05}])
        self.assertEqual([s["node_id"] for s in row["nodes"]], [later["node_id"]])
        original = row["original_result"]
        result = original["yields"]["as_built"]
        # 10 / 20 under the 20 um bound: the Wilson 95 % interval (0.299, 0.701) holds 0.6
        self.assertEqual((original["node_id"], original["same_project"], result["passes"], result["status"]),
                         (first["node_id"], False, 10, "UNKNOWN"))
        # the goal kept: the loosened bound alone is the change
        tree.solution_start("kept", workspace=self.ws)
        self.project = tf.write_json(self.tmp / "in" / "p2.json", tf.radius_project())
        kept = self.study(tolerance_summary(passes=10, goal={"pass_fraction": 0.6, "stage": "as_built"}), branch="kept")
        self.loosen("loose2.json")
        self.study(tolerance_summary(passes=20, goal={"pass_fraction": 0.6, "stage": "as_built"}), "loosened spot",
                   branch="kept")
        (row,) = tree.mark("kept", "delivery", workspace=self.ws)["criteria_changes"]["studies"]
        self.assertEqual(row["changes"], [{"path": "method.acceptance.spot_radius.maximum", "before": 0.02,
                                           "after": 0.05}])
        # the newest study under the original bound is this line's own first: 10 of 20 again, not the 20 of 20
        self.assertEqual((row["original_result"]["node_id"], row["original_result"]["same_project"]),
                         (kept["node_id"], False))
        self.assertEqual(row["original_result"]["yields"]["as_built"]["passes"], 10)

    def test_changed_light_is_a_change_of_a_study_criteria(self):
        self.study(tolerance_summary(goal={"pass_fraction": 0.8}))
        red = tf.radius_project()
        by_id(red["components"], "instance_id", "SRC")["source_model"]["wavelength_nm"] = 633.0
        self.project = tf.write_json(self.tmp / "in" / "red.json", red)
        self.study(tolerance_summary(passes=20, goal={"pass_fraction": 0.8}), "another laser")
        (row,) = self.delivered()["studies"]
        self.assertEqual(row["changes"], [{"path": "method.conditions.sources.SRC.wavelength_nm", "before": 780.0,
                                           "after": 633.0}])
        self.assertEqual(row["original_result"]["yields"]["as_built"]["passes"], 18)

    def test_the_original_result_is_the_study_with_the_most_samples(self):
        self.study(tolerance_summary(passes=18, samples=20, goal={"pass_fraction": 0.8}), "first")
        more = self.study(tolerance_summary(passes=190, samples=200, goal={"pass_fraction": 0.8}), "more samples")
        self.study(tolerance_summary(passes=19, samples=20, goal={"pass_fraction": 0.7}), "goal lowered")
        (row,) = self.delivered()["studies"]
        self.assertEqual([c["path"] for c in row["changes"]], ["yield_goal.pass_fraction"])
        original = row["original_result"]
        self.assertEqual((original["node_id"], original["samples"]), (more["node_id"], 200))
        # 190 / 200: the Wilson 95 % interval (0.910, 0.973) lies above the original goal 0.8
        self.assertEqual(original["yields"]["as_built"]["status"], "PASS")

    def test_another_designs_larger_study_does_not_stand_for_the_delivered_one(self):
        # a study of another design on an abandoned branch has more samples, but the delivered Project's own
        # studies under the original criteria are what the original result reports
        first = self.study(tolerance_summary(passes=10, samples=20, goal={"pass_fraction": 0.8}), "first")
        tree.solution_start("other", workspace=self.ws)
        self.project = tf.write_json(self.tmp / "in" / "other.json", tf.radius_project(f2=151.0))
        self.study(tolerance_summary(passes=190, samples=200, goal={"pass_fraction": 0.8}), "other design",
                   branch="other")
        self.project = tf.write_json(self.tmp / "in" / "again.json", tf.radius_project())
        low = self.study(tolerance_summary(passes=10, samples=20, goal={"pass_fraction": 0.4}), "goal lowered",
                         branch="s1")
        (row,) = self.delivered()["studies"]
        original = row["original_result"]
        # both of the delivered Project, on its line and of 20 samples: the newest of the two
        self.assertNotEqual(first["node_id"], low["node_id"])
        self.assertEqual(original["node_id"], low["node_id"])
        self.assertTrue(original["same_project"])
        self.assertEqual(original["samples"], 20)
        # 10 / 20: the Wilson 95 % interval (0.30, 0.70) lies below the original goal 0.8
        self.assertEqual(original["yields"]["as_built"]["status"], "FAIL")

    def test_a_goal_without_a_stage_is_the_as_built_one(self):
        self.study(tolerance_summary(goal={"pass_fraction": 0.9}))
        self.study(tolerance_summary(passes=17, goal={"pass_fraction": 0.9, "stage": "as_built"}))
        self.assertEqual(self.delivered()["studies"], [])

    def test_an_unreadable_study_result(self):
        """A study result that is no tolerance summary is another study's; a missing one is counted only beside a
        tolerance study, so a tree without one answers as before."""
        text = self.tmp / "notes.txt"
        text.write_text("not JSON", encoding="utf-8")
        tree.commit(str(self.project), artifacts=[f"study.result={text}"], message="sweep notes", workspace=self.ws)
        missing = self.study({"kind": "opensci-example.sweep-summary"}, "another study")
        tree.commit(str(self.project), message="delivered", workspace=self.ws)  # a marked node's artifacts must exist
        before = self.delivered()
        store = st.open_tree(self.ws)
        (ref,) = store.read_node(missing["node_id"])["identity"]["artifacts"]
        store.artifact_path(ref["sha256"], ref["ext"]).unlink()
        self.assertEqual(self.delivered(), before)
        self.assertEqual(set(before), {"targets", "conditions", "planes"})
        self.study(tolerance_summary())
        found = self.delivered()
        self.assertEqual((found["studies"], found["studies_unread"]), ([], 1))
        self.assertNotIn("unread", found)


class StudyCriteriaPartsTests(unittest.TestCase):
    def test_an_unknown_delivered_project_is_no_study_of_it(self):
        """A node that records no Project hash: no study counts as one of the delivered Project (it ranks first in
        the original result), not even another node that records none either."""
        def entry(project):
            return criteria._Entry("n", criteria._Stated({}, {}, {}), {}, {}, None, project)

        self.assertFalse(criteria._same_project(entry(None), entry(None)))
        self.assertFalse(criteria._same_project(entry("a"), entry(None)))
        self.assertTrue(criteria._same_project(entry("a"), entry("a")))
        self.assertFalse(criteria._same_project(entry("b"), entry("a")))

    def test_a_repeated_name_keeps_the_list(self):
        """A compensation objective may name a target twice (study/compensation.py): neither term is dropped."""
        terms = [{"target": "spot_radius", "goal": 0, "scale": 0.02}, {"target": "spot_radius", "goal": 0, "scale": 1}]
        self.assertEqual(criteria._by(terms, "target"), terms)
        self.assertEqual(criteria._by(terms[:1], "target"), {"spot_radius": {"goal": 0, "scale": 0.02}})
