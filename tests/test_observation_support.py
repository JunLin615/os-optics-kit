"""Scope, provenance and measurement decisions when the selected light changes."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from os_optics_kit.observation import evaluate, from_evaluation, from_run, load_evidence
from os_optics_kit.observation.evidence import crossing_rows, digest
from os_optics_kit.observation.search import compare
from tests.test_observation_scope import _comparison, _two_planes
from tests.test_observation_workflow import _request, _supports_history
from tests.workflow_fixtures import TempDir, requires_engine


def _rehash(snapshot):
    body = {k: v for k, v in snapshot.items() if k != "digest"}
    return {**body, "digest": digest(body)}


@requires_engine
class ObservationProvenanceTests(unittest.TestCase):
    def test_scope_findings_survive_direct_and_saved_reading_without_limiting_other_planes(self):
        from os_optics.local import EvaluationSession
        from os_optics.local.validity import ModelScopeIssue
        from os_optics.results import load_run

        ev = EvaluationSession().evaluate(_two_planes(), outputs=("complete",))
        line = from_evaluation(ev)["planes"]["IMG"]["lines"][0]
        issue = ModelScopeIssue("film", "COATING_AOI_OUTSIDE_RANGE", "Outside angular range",
                                affected_observation_ids=("IMG",),
                                affected_sampled_lines=(("IMG", line["source_id"], line["spectral_index"]),))
        direct = SimpleNamespace(**{k: getattr(ev, k) for k in ("project", "identity", "result", "describe_scope")},
                                 model_scope_issues=(issue,))
        with TempDir() as tmp:
            ev.write_run(tmp / "run")
            run = load_run(tmp / "run", verify=True)
            run.manifest["status"]["model_scope_issues"] = [issue.as_dict()]
            with patch("os_optics.results.load_run", return_value=run):
                saved = from_run(tmp / "run")
        for evidence in (saved, from_evaluation(direct)):
            self.assertEqual(load_evidence(evidence)["model_issues"], [issue.as_dict()])
            checks = [{"kind": "flux", "id": p, "plane": p, "test": {"path": "power_W", "min": 0}}
                      for p in ("IMG", "other")]
            r = evaluate({"artifact": evidence, "checks": checks})
            self.assertEqual(r["cost"]["traces"], 0)
            self.assertEqual(r["checks"]["IMG"]["applicability"], "out_of_scope")
            self.assertEqual(r["checks"]["IMG"]["decision"]["state"], "undecided")
            self.assertEqual(r["checks"]["other"]["applicability"], "supported")
            for crossing in crossing_rows(evidence, "IMG"):
                for key in ("trace_hash", "engine_input_hash"):
                    self.assertEqual(crossing[key], evidence["identity"][key])

    def test_same_input_different_build_keeps_readings_without_claiming_current_results(self):
        from os_optics.local import EvaluationSession

        p = _two_planes()
        evidence = from_evaluation(EvaluationSession().evaluate(p))
        check = {"kind": "flux", "test": {"path": "power_W", "min": 0}}
        req = {"project": p, "checks": [check], "mode": "read_only"}
        a = evaluate(dict(req, artifact=evidence))
        evidence["identity"]["engine_build_id"] = "another-build"
        b = evaluate(dict(req, artifact=_rehash(evidence)))
        self.assertEqual(b["cost"]["traces"], 0)
        self.assertEqual(a["checks"]["flux"]["result"], b["checks"]["flux"]["result"])
        self.assertNotEqual(a["conditions"], b["conditions"])
        self.assertEqual(b["identity"]["currentness"], "unverified")
        self.assertEqual(b["checks"]["flux"]["decision"]["state"], "undecided")

    def test_mixed_windows_have_independent_decisions_and_constrain_search(self):
        cone = {"kind": "cone", "coordinates": "local", "axis": [0, 0, 1], "half_angle_deg": 80}
        opts = {"views": [{"id": "narrow", **cone, "half_angle_deg": .001},
                          {"id": "full", **cone}, {"id": "miss", **cone, "region_mm": [99, 99, 101, 101]}]}
        paths = ["views.1.power_W", "views.0.power_W", "views.2.samples", "summary.min_power_W"]
        q = _request(*[{"id": f"eye{i}", "kind": "views", "options": opts, "test": {"path": path, "min": 0}}
                       for i, path in enumerate(paths)])
        a = evaluate(q)
        self.assertEqual(a["cost"]["traces"], 1)
        self.assertEqual([a["checks"][f"eye{i}"]["decision"]["state"] for i in range(len(paths))],
                         ["met", "undecided", "met", "undecided"])
        rows = [{"id": "a", "role": "baseline", "report": a}]
        spec = {"path": "checks.eye0.result.views.1.power_W", "unit": "W", "goal": "max"}
        self.assertEqual(compare(rows, {"W": spec})["best"], "a")
        spec.update(path="checks.eye0.result.views.*.power_W", reduce="min")
        self.assertIsNone(compare(rows, {"W": spec})["best"])

    @unittest.skipUnless(_supports_history(), "requires Engine optional sample history")
    def test_renaming_the_same_mirrors_is_not_an_improvement(self):
        check = {"kind": "flux", "select": {"classes": ["x_only"]}}
        q = _request(check)
        with TempDir() as tmp:
            p = tmp / "e.json"
            a = evaluate(q, save=p)
            e = load_evidence(p)
            groups = e["groups"]
            swapped = {"X": groups["Y"], "Y": groups["X"]}
            b = evaluate({"artifact": e, "checks": [check], "groups": swapped})
            self.assertEqual(b["cost"]["traces"], 0)
            self.assertEqual(_comparison(a, b, "flux")["rows"][1]["comparison"], "incomparable")
            c = evaluate({"artifact": e, "checks": [check, {"kind": "paths", "select": {"axes": ["X", "Y"]},
                                                           "options": {"axes": ["Y", "X"]}}]})
            self.assertEqual(c["conditions"]["group_roles"], a["conditions"]["group_roles"])
            self.assertEqual(c["checks"]["paths"]["status"], "invalid")
            self.assertEqual(c["checks"]["flux"]["status"], "ok")
        smaller = deepcopy(q)
        smaller["array"]["counts"] = [7, 7]
        self.assertEqual(evaluate(smaller)["conditions"], a["conditions"])
