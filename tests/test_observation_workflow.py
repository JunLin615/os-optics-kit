"""Composition, cost and provenance of the public observe API and its CLI."""

from __future__ import annotations

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from os_optics_kit import cli
from os_optics_kit.observation import (
    ObservationCache, catalog, crossing_rows, evaluate, example, from_run, load_evidence, plan,
)
from os_optics_kit.observation.arrays import build_array
from tests.workflow_fixtures import TempDir, invoke, requires_engine


def _supports_history():
    try:
        from os_optics.local import SampleHistory
    except ImportError:
        return False
    return SampleHistory is not None


def _request(*checks):
    req = example("layers")
    req["array"]["source"]["sample_count"] = 128
    req["checks"] = list(checks)
    return req


class GeometryTests(unittest.TestCase):
    def test_empty_means_no_processing_or_file_read(self):
        result = evaluate({"project": "nonexistent.json", "checks": []})
        self.assertEqual(result["execution"], "skipped")
        self.assertEqual(result["cost"]["operations"], 0)
        self.assertEqual(result["cost"]["traces"], 0)
        self.assertFalse(plan({})["would_trace"])
        self.assertFalse(evaluate({"run": "unreadable"})["checks"])

    def test_placement_is_independent_of_build_and_trace(self):
        with patch("os_optics_kit.observation.arrays.build_array", side_effect=AssertionError):
            report = evaluate(example("placement"))
        self.assertEqual(report["execution"], "completed")
        frames = report["checks"]["placement"]["result"]["frames"]
        self.assertEqual(frames["reference"]["center_mm"], [-3, -2.5, 5])
        self.assertEqual(len(frames["reference"]["corners_mm"]), 4)
        self.assertEqual(report["cost"]["traces"], 0)
        self.assertEqual(report["source"], "none")

    def test_free_plane_and_incomplete_neighbor(self):
        place = {"kind": "placement", "options": {"board": {"normal": [2, 0, 0], "center_mm": [5, 1, 1]},
                                                  "points_mm": [[1, 2, 3]]}}
        r = evaluate({"checks": ["typo", "spot", place]})
        self.assertEqual(r["execution"], "partial")
        self.assertEqual(r["checks"]["typo"]["status"], "invalid")
        self.assertEqual(r["checks"]["spot"]["status"], "unavailable")
        self.assertEqual(r["checks"]["placement"]["result"]["reflected_mm"], [[9, 2, 3]])

    def test_discovery_and_example_roundtrip(self):
        code, results, error = invoke(cli.main, ["observe", "catalog"])
        self.assertEqual((code, results, error), (0, catalog(), ""))
        self.assertEqual(len(results["operations"]), 10)
        for name in catalog()["examples"]:
            code, data, error = invoke(cli.main, ["observe", "example", name])
            self.assertEqual((code, data, error), (0, example(name), ""))

    def test_plan_names_dependencies_but_does_no_physics(self):
        req = _request("power", "flux")
        self.assertEqual(plan(req)["record"]["detail"], "none")
        self.assertEqual(plan(_request("paths"))["record"]["detail"], "crossings")
        self.assertEqual(plan(_request("records"))["record"]["detail"], "summary")
        self.assertEqual(plan(_request("ledger"))["outputs"], ["power_ledger"])
        self.assertFalse(plan(dict(req, budget={"max_samples": 64}))["would_trace"])
        self.assertFalse(plan(dict(req, mode="read_only"))["would_trace"])
        inferred = plan(dict(req, reference_cost={"spectral_launches": 64, "elapsed_s": 1.5}))
        self.assertEqual(inferred["estimate"]["elapsed_s"], 3)
        self.assertEqual(plan(req)["estimate"]["samples"], 128)
        for bad in ({"max_samples": True}, {"time_limit_s": -1}, {"typo": 1}, {"max_crossings": -5}):
            with self.assertRaises(ValueError):
                evaluate(dict(req, budget=bad))

    def test_explicit_duplicate_ids_are_ambiguous(self):
        with self.assertRaisesRegex(ValueError, "duplicate check id"):
            plan(_request("power", "power"))

    def test_build_exports_separate_project_and_physical_map(self):
        with TempDir() as tmp:
            q, p, m = [tmp / f"{n}.json" for n in ("request", "project", "map")]
            q.write_bytes(json.dumps(_request("power")).encode("utf-16"))
            argv = ["observe", "build", str(q), "--out", str(p), "--map", str(m)]
            self.assertEqual(invoke(cli.main, argv)[0], 0)
            model = build_array(_request()["array"])
            self.assertEqual(json.loads(p.read_bytes()), model["project"])
            self.assertEqual(json.loads(m.read_bytes())["groups"], model["groups"])
            self.assertEqual(invoke(cli.main, [*argv[:-1], str(p)])[0], 4)

    def test_missing_plane_lists_choices_without_tracing(self):
        p = build_array(_request()["array"])["project"]
        p["observations"].append(dict(p["observations"][0], observation_id="second"))
        result = evaluate({"project": p, "checks": ["power"]})
        self.assertEqual(result["cost"]["traces"], 0)
        self.assertEqual(result["checks"]["power"]["available"], ["IMG", "second"])
        p["targets"] = [{"observation_id": "second"}]
        self.assertEqual(plan({"project": p, "checks": ["power"]})["planes"], ["second"])

    def test_cancel_and_budget_are_not_zero_power(self):
        r = evaluate(_request("power"), cancel=lambda: True)
        self.assertEqual(r["checks"]["power"]["status"], "cancelled")
        r = evaluate(dict(_request("power", "placement"), budget={"max_traces": 0}))
        self.assertEqual(r["checks"]["power"]["status"], "budget")
        self.assertEqual(r["checks"]["placement"]["status"], "ok")
        self.assertNotIn("result", r["checks"]["power"])
        self.assertEqual(r["cost"]["traces"], 0)


@requires_engine
class ReadingsTests(unittest.TestCase):
    def test_only_ledger_does_not_produce_a_view(self):
        r = evaluate(_request("ledger"))
        self.assertEqual(r["execution"], "completed", r)
        self.assertTrue(r["checks"]["ledger"]["result"]["conserved"])
        self.assertNotIn("view", r["evidence"]["scope"]["executed"])
        self.assertNotIn("record", r["evidence"]["scope"]["executed"])

    def test_existing_run_without_history_stays_unknown(self):
        from os_optics.local import EvaluationSession

        p = build_array(_request()["array"])["project"]
        with TempDir() as tmp:
            ev = EvaluationSession().evaluate(p, outputs=("complete",))
            ev.write_run(tmp / "run")
            artifact = from_run(tmp / "run")
            result = evaluate({"artifact": artifact, "checks": ["paths", "flux", "ledger",
                               {"kind": "flux", "id": "first", "crossing": "first"}]})
            self.assertEqual(result["cost"]["traces"], 0)
            self.assertEqual(result["checks"]["first"]["status"], "unavailable")
            paths = result["checks"]["paths"]["result"]
            self.assertEqual(paths["classes"]["unknown"]["power_W"], paths["total"]["power_W"])
            self.assertIsNone(paths["total"]["branches"])
            self.assertEqual(result["checks"]["flux"]["result"]["power_W"], paths["total"]["power_W"])

    def test_memory_cache_is_local_exact_and_does_not_share_mutable_results(self):
        cache = ObservationCache()
        req = _request("power")
        r = evaluate(req, cache_dir=cache)
        self.assertEqual(r["cost"]["storage_bytes"], 0)
        self.assertGreater(r["cost"]["cache_bytes"], 0)
        expected = r["checks"]["power"]["result"]["frame"]["center_mm"][0]
        r["checks"]["power"]["result"]["frame"]["center_mm"][0] = 1e6
        replay = evaluate(dict(req, mode="read_only"), cache_dir=cache)
        self.assertEqual(replay["cost"]["traces"], 0)
        self.assertEqual(replay["checks"]["power"]["result"]["frame"]["center_mm"][0], expected)
        req["array"]["source"]["seed"] += 1
        self.assertTrue(plan(req, cache_dir=cache)["would_trace"])
        req["array"]["source"]["seed"] -= 1
        cache.clear()
        self.assertTrue(plan(req, cache_dir=cache)["would_trace"])

    def test_budget_does_not_turn_a_failed_save_into_a_failed_scientific_reading(self):
        with TempDir() as tmp:
            r = evaluate(dict(_request("flux"), budget={"max_storage_bytes": 1}), save=tmp / "no.json")
            self.assertEqual(r["execution"], "partial")
            self.assertEqual(r["storage"]["artifact"]["status"], "budget")
            self.assertFalse((tmp / "no.json").exists())
            self.assertEqual(r["checks"]["flux"]["status"], "ok")
            self.assertEqual(r["cost"]["storage_bytes"], 0)
            self.assertFalse(r["evidence"]["history_available"])


@unittest.skipUnless(_supports_history(), "requires Engine optional sample history")
class HistoryTests(unittest.TestCase):
    def test_combination_runs_once_and_no_completion_or_hidden_retrace(self):
        from os_optics.local import EvaluationSession
        from os_optics.local.evaluate import Evaluation

        unchanged = ["power", "paths", "flux", "spot", "views", "ledger"]
        req = _request(*unchanged, {"kind": "spot", "id": "broken", "options": {"fraction": -2}})
        original = deepcopy(req)
        with TempDir() as tmp:
            path = tmp / "evidence.json"
            with patch.object(Evaluation, "run", side_effect=AssertionError), \
                    patch.object(Evaluation, "write_run", side_effect=AssertionError):
                r = evaluate(req, save=path, cache_dir=tmp / "cache")
            self.assertEqual(original, req)
            self.assertEqual(r["execution"], "partial", r)
            self.assertEqual(r["cost"]["executions"]["secondary_rays"], 1)
            self.assertEqual(r["cost"]["traces"], 1)
            self.assertEqual(r["checks"]["broken"]["status"], "invalid")
            self.assertNotIn("solid_check", r["evidence"]["scope"]["executed"])
            self.assertEqual(r["storage"]["artifact"]["bytes"], path.stat().st_size)
            with patch.object(EvaluationSession, "evaluate", side_effect=AssertionError("unexpected retrace")):
                read = evaluate({"artifact": str(path), "checks": unchanged, "mode": "read_only"})
                changed = evaluate(dict(req, checks=["paths"], mode="read_only"), cache_dir=tmp / "cache")
                for check in unchanged:
                    self.assertEqual(r["checks"][check]["status"], "ok", r["checks"][check])
                    self.assertEqual(r["checks"][check], read["checks"][check], check)
                self.assertEqual(changed["source"], "cache")
                self.assertEqual(changed["cost"]["traces"], 0)
            evidence = load_evidence(path)
            rows = list(crossing_rows(evidence, "IMG"))
            self.assertEqual(len(rows), r["checks"]["power"]["result"]["crossings"])
            self.assertTrue(all("events" in row and "origin_mm" in row for row in rows))
            evidence["planes"]["IMG"]["power_W"] = -1
            with self.assertRaisesRegex(ValueError, "checksum"):
                load_evidence(evidence)

    def test_threshold_changes_reuse_changed_sampling_or_geometry_does_not(self):
        with TempDir() as tmp:
            req = _request({"kind": "flux", "test": {"path": "power_W", "min": 0}})
            req["array"]["targets"] = [{"target_id": "T", "observation_id": "IMG", "metric": "power_W",
                                       "minimum": 0.001, "parameters": []}]
            r = evaluate(req, cache_dir=tmp, save=tmp / "evidence.json")
            self.assertEqual(r["checks"]["flux"]["decision"]["state"], "met", r)
            req["checks"][0]["test"]["min"] = 1.0
            req["array"]["targets"][0]["minimum"] = 0.002
            other = evaluate(req, cache_dir=tmp)
            self.assertEqual(other["cost"]["traces"], 0)
            self.assertEqual(other["checks"]["flux"]["decision"]["state"], "missed")
            changed = deepcopy(req)
            changed["array"]["depth_mm"] *= 0.8
            self.assertTrue(plan(changed, cache_dir=tmp)["would_trace"])
            stale = evaluate(dict(changed, artifact=str(tmp / "evidence.json")))
            self.assertEqual(stale["identity"]["currentness"], "historical")
            self.assertEqual(stale["checks"]["flux"]["decision"]["state"], "undecided")

    def test_crossing_cap_cannot_change_native_power_or_turn_unknowns_into_zeros(self):
        a = evaluate(dict(_request("power", "paths"), budget={"max_crossings": 0}))
        b = evaluate(_request("power", "paths"))
        self.assertTrue(a["evidence"]["truncated"], a)
        self.assertEqual(a["checks"]["power"]["result"], b["checks"]["power"]["result"])
        self.assertEqual(a["checks"]["paths"]["applicability"], "partial")
        self.assertEqual(a["checks"]["paths"]["result"]["total"]["power_W"],
                         b["checks"]["paths"]["result"]["total"]["power_W"])

    def test_explicit_no_history_preserves_measured_counts(self):
        a = evaluate(dict(_request("paths", "power", {"kind": "flux", "select": {"classes": ["one_each"]}}),
                          record="none"))
        self.assertEqual(a["checks"]["flux"]["status"], "unavailable")
        self.assertFalse(a["evidence"]["history_available"])
        self.assertGreater(a["checks"]["paths"]["result"]["classes"]["unknown"]["crossings"], 0)

    def test_cli_runs_relative_request_and_replays_only_selected_columns(self):
        with TempDir() as tmp:
            q, e = tmp / "arr.json", tmp / "p.evidence"
            q.write_text(json.dumps(_request("flux", "paths")), encoding="utf-8")
            code, first, err = invoke(cli.main, ["observe", "run", str(q), "--save", str(e)])
            self.assertEqual((code, err), (0, ""), first)
            q.write_text(json.dumps({"artifact": e.name, "checks": ["flux"]}), encoding="utf-8")
            code, second, err = invoke(cli.main, ["observe", "run", str(q), "--read-only"])
            self.assertEqual((code, err), (0, ""), second)
            self.assertEqual(first["checks"]["flux"], second["checks"]["flux"])
            self.assertEqual(second["cost"]["traces"], 0)
