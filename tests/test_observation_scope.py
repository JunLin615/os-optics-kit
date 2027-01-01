"""Native vs saved identity, optional sampling and resource limits on an observation."""

from __future__ import annotations

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from os_optics_kit import cli
from os_optics_kit.observation import ObservationCache, evaluate, example, from_evaluation, from_run, load_evidence, plan
from os_optics_kit.observation.arrays import build_array
from os_optics_kit.observation.search import compare
from tests.test_observation_workflow import _request, _supports_history
from tests.workflow_fixtures import BEAM_ALONG_X, TempDir, invoke, plane, requires_engine, source


def _two_planes():
    model = build_array(_request()["array"])["project"]
    model["targets"] = [{"target_id": "test", "observation_id": "IMG", "metric": "power_W",
                         "minimum": 1e-12, "unit": "W"}]
    second = deepcopy(model["observations"][0])
    second["observation_id"] = "other"
    second["pose"]["position_mm"][2] = -1.0
    model["observations"].append(second)
    return model


def _beam():
    return {"schema": "opensci.project", "project_schema_version": "2.0",
            "design_intent": "OPTICAL_SYSTEM", "materials": [], "targets": [],
            "components": [source(wavelength_nm=488.0)], "observations": [plane("D", 10.0)]}


def _flux(name, **kw):
    return dict(id=name, kind="flux", test={"path": "power_W", "max": 0}, **kw)


def _comparison(a, b, kind):
    rows = [{"id": "a", "report": a, "role": "baseline"}, {"id": "b", "report": b}]
    return compare(rows, {"W": {"path": f"checks.{kind}.result.power_W", "unit": "W", "goal": "max"}})


class OutputTests(unittest.TestCase):
    def test_user_outputs_need_overwrite_and_inputs_are_never_outputs(self):
        with TempDir() as tmp:
            path = tmp / "original.json"
            path.write_bytes(b"{}")
            cmd = ["observe", "example", "layers", "--out", str(path)]
            self.assertEqual(invoke(cli.main, cmd)[0], 4)
            self.assertEqual(path.read_bytes(), b"{}")
            self.assertEqual(invoke(cli.main, [*cmd, "--overwrite"])[0], 0)
            original = path.read_bytes()
            self.assertIn("array", json.loads(original))
            cmd = ["observe", "build", str(path), "--out", str(path), "--overwrite"]
            self.assertEqual(invoke(cli.main, cmd)[0], 4)
            self.assertEqual(original, path.read_bytes())

    def test_scope_only_reports_recorded_losses_once(self):
        from os_optics_kit.observation.evidence import report_scope

        evidence = dict(scope={}, planes={}, issues=[], model_issues=[])
        self.assertEqual(report_scope(evidence)["recorded_limits"], {})
        loss = {"kind": "TERMINATED_OUT_OF_MODEL", "power_W": .125}
        evidence["history"] = {"sinks": [loss, loss, {"kind": "ESCAPED", "power_W": .5}]}
        limits = {"global_terminated_out_of_model_W": .25}
        self.assertEqual(report_scope(evidence)["recorded_limits"], limits)
        evidence["ledger"] = {"total_sinks": {"TERMINATED_OUT_OF_MODEL": .25}}
        self.assertEqual(report_scope(evidence)["recorded_limits"], limits)

    def test_run_directory_is_read_only_even_when_overwrite_requested(self):
        with TempDir() as tmp:
            for flag in ("--out", "--save", "--cache-dir"):
                code, _, _ = invoke(cli.main, ["observe", "run", str(tmp), "--read-only", "--overwrite",
                                                 flag, str(tmp / "new")])
                self.assertEqual(code, 4)
                self.assertFalse((tmp / "new").exists())


@requires_engine
class NativeTests(unittest.TestCase):
    def test_unique_target_missing_from_projection_does_not_fall_back(self):
        project = _two_planes()
        with TempDir() as tmp:
            path = tmp / "one.json"
            r = evaluate({"project": project, "plane": "other", "checks": ["flux"]}, save=path)
            self.assertEqual(r["execution"], "completed", r)
            for inputs in ({}, {"project": project}):
                r = evaluate({"artifact": path, "checks": ["flux"], **inputs})
                self.assertEqual(r["checks"]["flux"]["status"], "unavailable")
                self.assertEqual(r["checks"]["flux"]["requested_plane"], "IMG")
                self.assertEqual(r["cost"]["traces"], 0)
            project["targets"] = []
            self.assertEqual(evaluate({"artifact": path, "project": project, "checks": ["flux"]})[
                "checks"]["flux"]["status"], "unavailable")

    def test_same_project_defaults_are_recognized_in_real_run_and_in_memory(self):
        from os_optics.local import EvaluationSession

        p = _two_planes()
        ev = EvaluationSession().evaluate(p, outputs=("complete",))
        with TempDir() as tmp:
            ev.write_run(tmp / "run")
            conditions = []
            for evidence in (from_evaluation(ev), from_run(tmp / "run")):
                report = evaluate({"artifact": evidence, "project": p, "checks": ["flux"]})
                self.assertEqual(report["identity"]["currentness"], "current")
                self.assertEqual(report["cost"]["traces"], 0)
                conditions.append(report["conditions"])
            self.assertEqual(*conditions)

    def test_partial_power_keeps_its_field_basis_in_memory_and_on_disk(self):
        from os_optics.local import EvaluationSession

        spec = example("channels")["array"]
        spec.update(counts=[1, 1], opening_mm=.5)
        # Part of the collimated footprint reaches the wall above the incidence limit.
        spec["source"].update(angular_law="COLLIMATED", sample_count=16, center_mm=[.245, 0, -5],
                              normal=[.001, 0, 1], size_mm=[.002, .01])
        doc = build_array(spec)["project"]
        test = dict(kind="power", options={"bounds": True}, test={"path": "power_W", "min": .0001})
        ev = EvaluationSession().evaluate(doc, outputs=("complete",))
        native = ev.result.observations[0].model_dump(mode="json", exclude_none=True)
        basis = native["value_basis"]
        self.assertEqual(basis["total_power_W"]["kind"], "LOWER_BOUND")
        self.assertEqual(basis["total_power_W"]["omitted"][0]["code"], "OUT_OF_MODEL_SCOPE")
        with TempDir() as tmp:
            run = tmp / "run"
            ev.write_run(run)
            for snap in (from_evaluation(ev), from_run(run)):
                self.assertEqual(snap["planes"]["IMG"]["value_basis"], basis)
                self.assertEqual(load_evidence(json.loads(json.dumps(snap))), snap)
            checks = [test, "flux", "ledger"]
            path = tmp / "bounded.json"
            fresh = evaluate({"project": doc, "checks": checks}, save=path)
            saved = evaluate({"mode": "read_only", "artifact": path, "checks": checks})
            replay = evaluate({"mode": "read_only", "run": run, "checks": checks + ["records"]})
            self.assertEqual([r["cost"]["traces"] for r in (fresh, saved, replay)], [1, 0, 0])
            self.assertEqual(replay["execution"], "partial")
            self.assertEqual(replay["checks"]["records"]["status"], "unavailable")
            for r in (fresh, saved, replay):
                power = r["checks"]["power"]
                self.assertEqual(power["result"]["value_basis"], basis)
                self.assertFalse(power["result"]["power_complete"])
                self.assertEqual(power["applicability"], "partial")
                self.assertEqual(power["decision"]["state"], "undecided")
                self.assertEqual(r["checks"]["flux"]["result"]["power_W"], native["total_power_W"])
                limits = r["evidence"]["recorded_limits"]
                self.assertEqual(limits["planes"]["IMG"]["value_basis"], basis)
                for bound in ("power_lower_bound_W", "power_upper_bound_W"):
                    self.assertEqual(limits["planes"]["IMG"][bound], power["result"][bound])
                self.assertGreater(limits["global_terminated_out_of_model_W"], 0)

    def test_change_target_on_saved_data_and_cache_replays_current_target(self):
        project = _two_planes()
        req = {"project": project, "checks": [{"kind": "flux", "plane": "IMG"},
                                            {"kind": "flux", "plane": "other", "id": "other"}]}
        with TempDir() as tmp:
            for i, cache in enumerate((tmp / "cache", ObservationCache())):
                project["targets"][0]["observation_id"] = "IMG"
                original = tmp / f"original{i}.json"
                switched = tmp / f"new{i}.json"
                r = evaluate(req, cache_dir=cache, save=original)
                self.assertEqual(r["cost"]["traces"], 1)
                project["targets"][0]["observation_id"] = "other"
                want = {"project": project, "mode": "read_only", "checks": ["flux"]}
                r = evaluate(want, cache_dir=cache, save=switched)
                self.assertEqual(r["source"], "cache")
                for replay in (r, evaluate(dict(want, artifact=original)),
                               evaluate({"artifact": switched, "checks": ["flux"]})):
                    self.assertEqual(replay["conditions"]["plane"], "other")
                    self.assertEqual(replay["cost"]["traces"], 0)
                self.assertEqual(load_evidence(original)["target_planes"], ["IMG"])
                self.assertEqual(load_evidence(switched)["target_planes"], ["other"])

    def test_source_pose_and_gaussian_power_are_conditions(self):
        for project, kind in ((_two_planes(), "flux"), (_beam(), "power")):
            req = {"project": project, "checks": ["flux" if kind == "flux" else
                                                   {"kind": "power", "options": {"bounds": True}}]}
            a = evaluate(req)
            emitter = project["components"][0]
            if kind == "flux":
                emitter["nominal_pose"]["position_mm"][0] += 1.0
            else:
                emitter["source_model"]["power_w"] *= 1000
            b = evaluate(req)
            changed = _comparison(a, b, kind)["rows"][1]
            self.assertEqual(changed["comparison"], "incomparable")
            self.assertEqual(changed["condition_match"], "different")

    def test_power_without_retention_skips_column_copy_and_plan_reports_evidence_gaps(self):
        readings = evaluate(_request("power"))
        self.assertFalse(readings["evidence"]["crossing_columns"])
        with TempDir() as tmp:
            path = tmp / "reading.json"
            r = evaluate(_request("power"), save=path)
            self.assertEqual(r["checks"], readings["checks"])
            self.assertTrue(r["evidence"]["crossing_columns"])
            p = plan({"artifact": path, "checks": ["ledger", "records", "flux", "paths",
                                                   {"kind": "power", "options": {"bounds": True}}]})
            self.assertFalse(p["would_trace"])
            self.assertEqual(set(p["evidence_gaps"]), {"power", "records", "ledger", "paths"})
            self.assertFalse(p["saved_scope"]["history_available"])

    def test_derived_emission_reserves_excitation_and_counts_its_spectral_launches(self):
        model = _beam()
        model["observations"].append(plane("excitation", -1, 5))
        fl = {"model_kind": "FLUORESCENCE", "excitation": {"observation_id": "excitation", "wavelength_nm": 488.0},
              "absorbance": 0.01, "quantum_yield": 0.9,
              "emission_lines": [{"wavelength_nm": 520.0, "photon_fraction": 0.6},
                                 {"wavelength_nm": 540.0, "photon_fraction": 0.4}],
              "emitting_surface": {"shape": "DISC", "diameter_mm": 0.02}, "angular_law": "ISOTROPIC",
              "sampling": {"sample_count": 64, "seed": 1}}
        model["components"].append({"instance_id": "DYE", "optical_role": "source", "source_model": fl,
                                    "custom_part": {"custom_part_key": "dye", "description": "Test cuvette"},
                                    "nominal_pose": {"position_mm": [0, 0, 0], "quaternion_wxyz": list(BEAM_ALONG_X)}})
        req = {"project": model, "plane": "D", "checks": ["power", "flux"],
               "budget": {"max_traces": 1, "max_samples": 64}}
        proposal = plan(req)
        self.assertFalse(proposal["would_trace"])
        self.assertEqual(proposal["estimate"]["trace_passes"], 2)
        self.assertEqual(evaluate(req)["cost"]["traces"], 0)
        req["budget"]["max_traces"] = 2
        r = evaluate(req)
        self.assertEqual(r["execution"], "completed", r)
        self.assertEqual(r["cost"]["traces"], 2)
        self.assertEqual(r["cost"]["spectral_launches"], 128)

    def test_only_one_serialization_for_multiple_destinations(self):
        from os_optics_kit.observation.evidence import compact

        with TempDir() as tmp, patch("os_optics_kit.observation.evaluate.compact", wraps=compact) as encode:
            r = evaluate(_request("power"), cache_dir=tmp / "cache", save=tmp / "evidence.json")
            self.assertEqual(r["execution"], "completed", r)
            self.assertEqual(encode.call_count, 1)
            self.assertEqual(len(r["storage"]), 2)
            r = evaluate(dict(_request("power"), budget={"max_storage_bytes": 0}), save=tmp / "denied.json")
            self.assertEqual(r["storage"]["artifact"]["status"], "budget")
            self.assertEqual(encode.call_count, 1)


@unittest.skipUnless(_supports_history(), "requires Engine optional sample history")
class HistoryTests(unittest.TestCase):
    def test_prior_filter_weights_only_the_destination_and_does_not_require_other_checks(self):
        request = _request("flux", _flux("prior", via={"plane": "before"}),
                           _flux("small", via={"plane": "before", "select": {"region_mm": [-1, -1, 1, 1]}}),
                           _flux("later", plane="before", via={"plane": "IMG"}),
                           _flux("absent", via={"plane": "absent"}))
        request["array"]["monitors"] = [{"id": "before", "center_mm": [0, 0, -2], "size_mm": [100, 100]}]
        self.assertEqual(plan(request)["planes"], ["IMG", "before"])
        self.assertEqual(plan(request)["record"]["detail"], "crossings")
        with TempDir() as tmp:
            path = tmp / "both.json"
            r = evaluate(request, save=path)
            self.assertEqual(r["cost"]["traces"], 1)
            c = r["checks"]
            self.assertEqual(c["absent"]["status"], "unavailable")
            self.assertEqual(c["prior"]["status"], "ok", c["prior"])
            self.assertEqual(c["prior"]["coverage"]["via"]["unresolved"], 0)
            self.assertGreater(c["prior"]["result"]["power_W"], 0)
            self.assertLessEqual(c["prior"]["result"]["power_W"], c["flux"]["result"]["power_W"])
            self.assertLess(c["small"]["result"]["power_W"], c["prior"]["result"]["power_W"])
            self.assertEqual(c["later"]["result"]["power_W"], 0)
            rr = evaluate({"artifact": path, "plane": "IMG", "checks": request["checks"]})
            self.assertEqual(rr["checks"], c)
            self.assertEqual(rr["cost"]["traces"], 0)
        partial = evaluate(dict(request, budget={"max_crossings": 1}))
        self.assertEqual(partial["checks"]["prior"]["decision"]["state"], "undecided")
        no_history = evaluate(dict(request, record="none"))
        self.assertEqual(no_history["checks"]["prior"]["status"], "unavailable")
        self.assertEqual(no_history["checks"]["flux"]["status"], "ok")

    def test_photometry_example_normalizes_total_and_selected_powers(self):
        import math

        r = evaluate(example("photometry"))
        v = r["checks"]["views"]["result"]["views"][0]
        self.assertGreater(v["main_power_W"], 0)
        extent = 4e-6 * math.pi * math.sin(math.radians(35)) ** 2
        for prefix in ("", "main_"):
            self.assertAlmostEqual(v[prefix + "power_W"] * 683 / extent,
                                   v["photometry"][prefix + "luminance_cd_m2"])

    def test_uncounted_only_does_not_apply_default_first_and_invalid_ids_are_not_zero(self):
        r = evaluate(_request(
            _flux("outside", select={"counted": False}),
            _flux("outside2", select={"counted": False}, counted=False),
            _flux("conflict", select={"counted": False}, counted=True),
            _flux("plane", select={"observation_ids": ["other"]}), _flux("id", select={"source_ids": ["typo"]}),
            _flux("line", select={"spectral_indices": [99]}), _flux("group", select={"groups": ["typo"]}),
            _flux("axes", select={"classes": ["one_each"], "axes": ["X", "Z"]}),
            _flux("empty_window", select={"region_mm": [90, 90, 100, 100]}),
        ))
        checks = r["checks"]
        self.assertEqual(r["cost"]["traces"], 1)
        self.assertEqual(checks["outside"]["result"], checks["outside2"]["result"])
        self.assertGreater(checks["outside"]["result"]["power_W"], 0)
        self.assertEqual(checks["empty_window"]["result"]["power_W"], 0)
        self.assertEqual(checks["empty_window"]["decision"]["state"], "undecided")
        for key in ("plane", "id", "line", "group", "axes", "conflict"):
            self.assertEqual(checks[key]["status"], "invalid", key)

    def test_bad_optional_inputs_do_not_erase_other_readings(self):
        cases = [{"record": {"detail": "bad"}}, {"groups": {"x": [1]}}, {"plane": "unknown"},
                 {"frames": {"image": None, "board": None}}]
        for kw in cases:
            r = evaluate(dict(_request("records", "paths", {"kind": "flux", "plane": "IMG"}), **kw))
            self.assertEqual(r["checks"]["flux"]["status"], "ok", r)
            self.assertEqual(r["cost"]["traces"], 1, kw)
        r = evaluate(_request("power", {"kind": "views", "options": {"main_classes": ["one_eac"]}}))
        self.assertEqual(r["checks"]["power"]["status"], "ok")
        self.assertEqual(r["checks"]["views"]["status"], "invalid")

    def test_history_projection_keeps_global_denominators_but_only_requested_plane_rows(self):
        with TempDir() as tmp:
            p = tmp / "summary.json"
            r = evaluate({"project": _two_planes(), "checks": ["records"]}, save=p)
            s = evaluate({"artifact": p, "plane": "IMG", "checks": ["records"]})
            a, b = (item["checks"]["records"]["result"] for item in (r, s))
            self.assertEqual(set(a["observation_ids"]), {"IMG", "other"})
            self.assertEqual(b["observation_ids"], ["IMG"])
            self.assertEqual(a["lines"], b["lines"])
            self.assertTrue(all(row["observation_id"] == "IMG" for row in b["summaries"]))

    def test_truncated_counts_and_open_native_power_cannot_certify_a_limit(self):
        req = _request(_flux("selected", select={"classes": ["one_each"], "missing": "exclude"}),
                       {"kind": "power", "test": {"path": "power_W", "max": 1}},
                       {"kind": "views", "options": {"main_classes": ["one_each"]}})
        r = evaluate(dict(req, budget={"max_crossings": 0}))
        for key in ("selected", "power", "views"):
            self.assertEqual(r["checks"][key]["applicability"], "partial")
        for key in ("selected", "power"):
            self.assertEqual(r["checks"][key]["decision"]["state"], "undecided")

    def test_changed_reference_rebinds_cached_observation_without_retracing(self):
        req = _request("spot")
        cache = ObservationCache()
        a = evaluate(req, cache_dir=cache)
        req["frames"] = {"board": {"center_mm": [0, 0, 7], "normal": [0, 0, 1]}}
        with TempDir() as tmp:
            b = evaluate(req, cache_dir=cache, save=tmp / "other.json")
            c = evaluate({"artifact": tmp / "other.json", "checks": ["spot"]})
        self.assertEqual(b["cost"]["traces"], 0)
        self.assertNotEqual(a["identity"]["evidence_digest"], b["identity"]["evidence_digest"])
        self.assertEqual(b["checks"], c["checks"])
