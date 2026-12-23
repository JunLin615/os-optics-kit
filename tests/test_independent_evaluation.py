"""The independent evaluation queue with synthetic readings (no Engine): sharing, resume, honest states, anonymity."""

from __future__ import annotations

import contextlib
from copy import deepcopy
import functools
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from tests.workflow_fixtures import ROOT, TempDir

from os_optics_kit import independent_evaluation as ie, workflow_common as wc
from os_optics_kit._filelock import open_lock, try_lock
from os_optics_kit.independent_evaluation import __main__ as cli, contract, store
from os_optics_kit.independent_evaluation.contract import blank, check_reading

EXAMPLE = ROOT / "docs" / "examples" / "independent-evaluation"


def _load():
    spec = importlib.util.spec_from_file_location("independent_rehearsal", EXAMPLE / "rehearsal.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


rehearsal = _load()
Planned = rehearsal.Planned


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.root = Path(self._tmp.__enter__())
        self.addCleanup(self._tmp.__exit__, None, None, None)
        clean = patch.dict(os.environ)
        clean.start()
        self.addCleanup(clean.stop)
        for name in store.SESSION_ENVS:
            os.environ.pop(name, None)

    def refused(self, code, fn, *args, **kwargs):
        with self.assertRaises(wc.WorkflowError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return caught.exception

    def queue(self, conditions, plans, rows=None, name="evaluation"):
        """An evaluation of ``len(plans)`` Projects under every condition: (folder, keys, reader)."""
        projects = rehearsal.submissions(self.root / "in", len(plans))
        keys = list(projects)
        reader = rehearsal.SyntheticReader({wc.canonical_digest(projects[k]): p for k, p in zip(keys, plans)})
        rows = rows(keys) if rows else [(k, c) for c in conditions for k in keys]
        ie.create(rehearsal.manifest(conditions, rows), self.root / "in", self.root / name, reader)
        return self.root / name, keys, reader

    def small(self, count=4, steps=4, **changes):
        return {**rehearsal.condition("wide", "development", steps, count=count), **changes}


class QueueTests(Case):
    def test_equal_work_is_shared_and_different_conditions_are_not(self):
        base = self.small()
        other_materials = {"version": "2026-01-01.1", "sha256": "a" * 64}
        conditions = {"base": base, "same": deepcopy(base), "gate": {**base, "min_passes": 2},
                      "finer": self.small(steps=8), "catalog": {**base, "materials": other_materials},
                      "draws": {**base, "batch": {**base["batch"], "table": {**base["batch"]["table"], "seed": 9}}},
                      "task": {**base, "task": {"id": "wide", "revision": "2"}}}
        folder, keys, reader = self.queue(conditions, [Planned(passed=2)] * 2,
                                          rows=lambda keys: [(k, c) for c in conditions for k in keys] * 3)
        state = ie.run(folder, reader)
        # base, same and gate read one evaluation. Two designs, five different conditions.
        self.assertEqual((state["queued"], state["entries"], state["evaluations"]), (42, 14, 10))
        self.assertEqual(len(reader.calls), 10 * 5)
        ids = {name: ie.result(folder, keys[0], name)["evaluation"] for name in conditions}
        self.assertEqual(ids["base"], ids["same"])
        self.assertEqual(ids["base"], ids["gate"])
        self.assertEqual(len(set(ids.values())), 5)
        self.assertEqual(ie.result(folder, keys[0], "gate")["robust"]["gate"], "PASS")
        self.assertEqual(ie.result(folder, keys[0], "base")["robust"]["gate"], "UNKNOWN")  # no threshold was stated

    def test_two_keys_of_one_design_share_it_whatever_their_order_and_text(self):
        projects = rehearsal.submissions(self.root / "in", 1)
        (key, project), = projects.items()
        (self.root / "in" / "again").mkdir()
        (self.root / "in" / "again" / "project.json").write_text(json.dumps(project, sort_keys=True), encoding="utf-8")
        reader = rehearsal.SyntheticReader({})
        seen = []
        for i, rows in enumerate(([(key, "c"), ("again", "c")], [("again", "c"), (key, "c")])):
            out = self.root / f"e{i}"
            state = ie.create(rehearsal.manifest({"c": self.small()}, rows), self.root / "in", out, reader)
            self.assertEqual((state["entries"], state["evaluations"], state["shared"]), (2, 1, 1))
            seen.append(store.load(out)["jobs"].keys())
        self.assertEqual(*seen)

    def test_a_stopped_run_continues_without_repeating_or_counting_twice(self):
        folder, (key,), reader = self.queue({"c": self.small(count=6)}, [Planned(passed=4)])
        state = ie.run(folder, reader, max_steps=3)
        self.assertEqual((state["status"], state["steps"]), ("INCOMPLETE", {"planned": 7, "finished": 3}))
        partial = ie.result(folder, key, "c")
        self.assertEqual(partial["state"], "INCOMPLETE")
        self.assertEqual(partial["robust"]["counts"], {"planned": 6, "passed": 2, "failed": 0, "unknown": 4})
        self.assertEqual(partial["robust"]["unknown_by"], {"NOT_MEASURED_YET": 4})
        self.assertEqual(partial["joint"]["delivery"], "UNKNOWN")
        self.assertEqual(ie.run(folder, reader)["status"], "COMPLETED")
        self.assertEqual(ie.run(folder, reader)["steps_done"], 0)
        self.assertEqual([index for _, index in reader.calls], [None, *range(6)])
        self.assertEqual(ie.result(folder, key, "c")["robust"]["counts"],
                         {"planned": 6, "passed": 4, "failed": 2, "unknown": 0})

    def test_an_interrupted_step_is_measured_again_and_its_lost_cost_is_stated(self):
        folder, (key,), reader = self.queue({"c": self.small()}, [Planned(passed=4)])
        original, crashed = reader.unit, []

        def unit(project, condition, index):
            if index == 1 and not crashed:
                crashed.append(index)
                raise KeyboardInterrupt
            return original(project, condition, index)

        with patch.object(reader, "unit", unit):
            with self.assertRaises(KeyboardInterrupt):
                ie.run(folder, reader)
            ie.run(folder, reader)
        done = ie.result(folder, key, "c")
        self.assertEqual(done["robust"]["counts"], {"planned": 4, "passed": 4, "failed": 0, "unknown": 0})
        self.assertEqual((done["cost"]["attempts"], done["cost"]["interrupted_attempts"], done["cost"]["complete"]),
                         (6, 1, False))

    def test_a_step_that_always_kills_its_process_ends_as_unknown(self):
        folder, (key,), reader = self.queue({"c": self.small(count=1)}, [Planned()])
        with patch.object(reader, "unit", side_effect=KeyboardInterrupt) as unit:
            for _ in range(store.MAX_ATTEMPTS):
                self.assertRaises(KeyboardInterrupt, ie.run, folder, reader)
            self.assertEqual(ie.run(folder, reader)["status"], "COMPLETED")
            self.assertEqual(unit.call_count, store.MAX_ATTEMPTS)
        row = ie.result(folder, key, "c")["units"][0]
        self.assertEqual((row["status"], row["outcome"], row["reasons"]),
                         ("EXECUTION_ERROR", "UNKNOWN", ["INTERRUPTED_REPEATEDLY"]))

    def test_an_error_is_unknown_and_is_retried_only_on_request(self):
        folder, (key,), reader = self.queue({"c": self.small()}, [Planned(passed=4)])
        original, failing = reader.unit, [2]

        def unit(project, condition, index):
            if index in failing:
                raise TimeoutError("/private/evaluator/path")
            return original(project, condition, index)

        with patch.object(reader, "unit", unit):
            ie.run(folder, reader)
            before = ie.result(folder, key, "c")
            self.assertEqual(before["robust"]["counts"], {"planned": 4, "passed": 3, "failed": 0, "unknown": 1})
            self.assertEqual(before["robust"]["unknown_by"], {"EXECUTION_ERROR": 1})
            self.assertEqual(before["units"][2]["reasons"], ["EXECUTION_ERROR", "TIMEOUT_ERROR"])
            self.assertNotIn("/private", json.dumps(before))
            self.assertEqual(ie.run(folder, reader)["steps_done"], 0)
            self.assertEqual(ie.run(folder, reader, retry_errors=True)["steps_done"], 1)
            failing.clear()
            self.assertEqual(ie.run(folder, reader, retry_errors=True)["steps_done"], 1)
        after = ie.result(folder, key, "c")
        self.assertEqual(after["robust"]["counts"], {"planned": 4, "passed": 4, "failed": 0, "unknown": 0})
        self.assertEqual(after["cost"]["attempts"], 7)

    def test_a_nominal_error_retried_leaves_finished_units_alone(self):
        folder, (key,), reader = self.queue({"c": self.small()}, [Planned(passed=4)])
        with patch.object(reader, "nominal", side_effect=OSError("no")) as nominal:
            ie.run(folder, reader)
            self.assertEqual(ie.run(folder, reader, retry_errors=True)["steps_done"], 1)
            self.assertEqual(nominal.call_count, 2)
        self.assertEqual(ie.run(folder, reader, retry_errors=True)["steps_done"], 1)
        self.assertEqual([i for _, i in reader.calls if i is not None], list(range(4)))
        self.assertEqual(ie.result(folder, key, "c")["joint"]["nominal"], "PASS")

    def test_a_job_another_process_holds_is_left_to_it(self):
        folder, _, reader = self.queue({"c": self.small()}, [Planned(), Planned()])
        job = next(iter(store.load(folder)["jobs"]))
        (folder / "jobs" / job).mkdir(parents=True)
        fd = open_lock(folder / "jobs" / job / "lock")
        try:
            try_lock(fd)
            state = ie.run(folder, reader)
        finally:
            os.close(fd)
        self.assertEqual((state["jobs_held_elsewhere"], state["steps_done"], state["open"]), (1, 5, 1))
        self.assertEqual(ie.run(folder, reader)["status"], "COMPLETED")

    def test_edited_files_and_other_software_are_refused(self):
        folder, (key,), reader = self.queue({"c": self.small()}, [Planned()])
        ie.run(folder, reader, max_steps=2)
        record = next((folder / "jobs").glob("*/steps/u0000.1.json"))
        text = record.read_text(encoding="utf-8")
        record.write_text(text.replace('"PASS"', '"FAIL"'), encoding="utf-8")
        self.refused("RECORD_CHANGED", ie.result, folder, key, "c")
        record.write_text(text[:40], encoding="utf-8")
        self.refused("RECORD_CHANGED", ie.run, folder, reader)
        record.write_text(text, encoding="utf-8")
        project = next((folder / "inputs").iterdir())
        project.write_text(project.read_text(encoding="utf-8") + " ", encoding="utf-8")
        self.refused("INPUT_CHANGED", ie.run, folder, reader)
        with patch.object(rehearsal.SyntheticReader, "producer", {**rehearsal.SYNTHETIC, "revision": "2"}):
            self.refused("PRODUCER_MISMATCH", ie.run, folder, reader)
        queue = folder / store.FILE
        text = queue.read_text(encoding="utf-8")
        queue.write_text(text.replace('"min_passes": null', '"min_passes": 1'), encoding="utf-8")
        self.refused("EVALUATION_CHANGED", ie.run, folder, reader)

    def test_declared_software_must_be_installed(self):
        rehearsal.submissions(self.root / "in", 1)
        key = next((self.root / "in").iterdir()).name
        manifest = rehearsal.manifest({"c": self.small()}, [(key, "c")])
        reader = rehearsal.SyntheticReader({})
        manifest["software"] = {**ie.software(), "kit_source_sha256": "0" * 64}
        error = self.refused("SOFTWARE_MISMATCH", ie.create, manifest, self.root / "in", self.root / "e", reader)
        self.assertEqual(error.details["fields"], ["kit_source_sha256"])
        manifest["software"] = ie.software()
        self.assertEqual(ie.create(manifest, self.root / "in", self.root / "e", reader)["entries"], 1)

    def test_an_interrupted_repetition_leaves_the_error_before_it_in_force(self):
        folder, (key,), reader = self.queue({"c": self.small(count=1)}, [Planned()])
        with patch.object(reader, "unit", side_effect=TimeoutError):
            ie.run(folder, reader)
            ie.run(folder, reader, retry_errors=True)
        with patch.object(reader, "unit", side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, ie.run, folder, reader, retry_errors=True)
        self.assertEqual(ie.run(folder, reader)["steps_done"], 0)
        self.assertEqual(ie.run(folder, reader, retry_errors=True)["steps_done"], 0)  # three attempts are the limit
        done = ie.result(folder, key, "c")
        self.assertEqual(done["units"][0]["reasons"], ["EXECUTION_ERROR", "TIMEOUT_ERROR"])
        self.assertEqual((done["cost"]["attempts"], done["cost"]["interrupted_attempts"]), (4, 1))

    def test_no_failure_of_a_reader_stops_the_queue(self):
        class _Odd9(Exception):
            pass

        folder, keys, reader = self.queue({"c": self.small(count=3)}, [Planned()] * 2)
        with patch.object(reader, "unit", side_effect=[_Odd9(), SystemExit(0), wc.WorkflowError("LICENCE", "no")] * 2):
            self.assertEqual(ie.run(folder, reader)["status"], "COMPLETED")
        for key in keys:
            self.assertEqual([u["reasons"][-1] for u in ie.result(folder, key, "c")["units"]],
                             ["ODD9", "SYSTEM_EXIT", "LICENCE"])

    def test_a_run_continues_only_with_its_reader_and_measurement(self):
        folder, _, reader = self.queue({"c": self.small()}, [Planned()])

        class Other(rehearsal.SyntheticReader):
            pass

        self.refused("READER_MISMATCH", ie.run, folder, Other({}))
        reader.measure = example_reader
        self.refused("READER_MISMATCH", ie.run, folder, reader)
        wrapped = functools.wraps(example_reader)(lambda request, setting=1: {"setting": setting})
        for hidden in (len, lambda request: {}, functools.partial(example_reader, {}), Other({}), reader.unit, wrapped):
            reader.measure = hidden
            self.refused("READER_UNIDENTIFIED", ie.run, folder, reader)
        rows = []
        for setting in (1, 2):
            reader.measure = Other({})
            reader.measure.configuration = {"setting": setting}
            rows.append(store.made_by(reader)["measure"])
        self.assertEqual(rows[0]["source_sha256"], rows[1]["source_sha256"])
        self.assertNotEqual(rows[0]["configuration_sha256"], rows[1]["configuration_sha256"])

    def test_every_condition_reaches_the_check_of_the_reader(self):
        seen = []

        class Checking(rehearsal.SyntheticReader):
            def identify(self, project, condition):
                seen.append(condition["min_passes"])
                return super().identify(project, condition)

        key, = rehearsal.submissions(self.root / "in", 1)
        conditions = {name: self.small(min_passes=n) for name, n in (("a", 1), ("b", 2), ("c", 2))}
        ie.create(rehearsal.manifest(conditions, [(key, name) for name in conditions]), self.root / "in",
                  self.root / "e", Checking({}))
        self.assertEqual(sorted(seen), [1, 2])

    def test_a_missing_attempt_is_noticed(self):
        folder, (key,), reader = self.queue({"c": self.small(count=1)}, [Planned()])
        with patch.object(reader, "unit", side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, ie.run, folder, reader)
        ie.run(folder, reader)
        next((folder / "jobs").glob("*/steps/u0000.1.json")).unlink()
        self.refused("RECORD_CHANGED", ie.result, folder, key, "c")

    def test_a_missing_finished_step_is_noticed_unless_it_was_the_last(self):
        folder, (key,), reader = self.queue({"c": self.small(count=3)}, [Planned()])
        ie.run(folder, reader)
        records = {p.name: p for p in (folder / "jobs").glob("*/steps/*.json")}
        kept = records["u0001.1.json"].read_bytes()
        records["u0001.1.json"].unlink()
        self.refused("RECORD_CHANGED", ie.run, folder, reader)
        records["u0001.1.json"].write_bytes(kept)
        records["u0002.1.json"].unlink()
        self.assertEqual(ie.result(folder, key, "c")["state"], "INCOMPLETE")

    def test_kept_evidence_is_checked_and_dropped_evidence_is_only_named(self):
        for keep in (True, False):
            self.root = self.root / str(keep)
            folder, (key,), reader = self.queue({"c": self.small(count=1)}, [Planned()])
            original = reader.unit
            with patch.object(reader, "unit", lambda p, c, i: {**original(p, c, i), "evidence": {"raw": [1, 2]}}):
                ie.run(folder, reader, keep_evidence=keep)
            files = list((folder / "jobs").glob("*/evidence/*"))
            cited = ie.result(folder, key, "c")["units"][0]["evidence_sha256"]
            self.assertEqual(cited, wc.sha256_bytes(wc.json_text({"raw": [1, 2]}).encode("ascii")))
            self.assertEqual([wc.sha256_file(f) for f in files], [cited] if keep else [])
            for change in ((lambda: files[0].write_text("{}", encoding="utf-8")), (lambda: files[0].unlink())):
                if keep:
                    change()
                    self.refused("EVIDENCE_CHANGED", ie.export, folder, self.root / "out" / "r")

    def test_evidence_that_is_no_json_is_an_error_of_the_reader(self):
        folder, (key,), reader = self.queue({"c": self.small(count=2)}, [Planned()])
        original = reader.unit
        with patch.object(reader, "unit", lambda p, c, i: {**original(p, c, i), "evidence": {"raw": {1, 2}}}):
            self.assertEqual(ie.run(folder, reader)["status"], "COMPLETED")
        self.assertEqual([u["reasons"] for u in ie.result(folder, key, "c")["units"]],
                         [["EXECUTION_ERROR", "TYPE_ERROR"]] * 2)

    def test_records_are_flushed_unless_told_otherwise(self):
        for durable in (True, False):
            self.root = self.root / str(durable)
            folder, _, reader = self.queue({"c": self.small(count=1)}, [Planned()])
            with patch.object(store.wc, "write_json_atomic", wraps=wc.write_json_atomic) as write:
                ie.run(folder, reader, durable=durable)
            self.assertEqual([call.kwargs["durable"] for call in write.call_args_list], [durable] * 4)

    def test_the_time_limit_starts_no_further_step(self):
        folder, _, reader = self.queue({"c": self.small()}, [Planned()])
        ticks = iter(range(100))
        self.assertEqual(ie.run(folder, reader, time_limit_s=3, clock=lambda: next(ticks))["steps_done"], 1)


class ReadingTests(Case):
    def test_a_confirmed_veto_fails_and_an_unknown_does_not(self):
        plans = [Planned(nominal="FAIL"), Planned(nominal="UNKNOWN", passed=4), Planned(target="FAIL", passed=4)]
        folder, keys, reader = self.queue({"c": self.small(min_passes=2)}, plans)
        ie.run(folder, reader)
        vetoed, unknown, missed = (ie.result(folder, key, "c") for key in keys)
        self.assertEqual(vetoed["state"], "COMPLETE")
        self.assertEqual((vetoed["nominal"]["status"], vetoed["joint"]["delivery"]), ("PHYSICAL_VETO", "FAIL"))
        self.assertEqual(vetoed["robust"]["counts"], {"planned": 4, "passed": 0, "failed": 0, "unknown": 4})
        self.assertEqual(vetoed["robust"]["unknown_by"], {"NOMINAL_FAILED": 4})  # not measured is not failed
        self.assertEqual((unknown["joint"]["nominal"], unknown["robust"]["gate"], unknown["joint"]["delivery"]),
                         ("UNKNOWN", "PASS", "UNKNOWN"))
        self.assertEqual((missed["joint"]["nominal"], missed["robust"]["gate"], missed["joint"]["delivery"]),
                         ("PASS", "PASS", "FAIL"))

    def test_the_gate_belongs_to_one_design_at_52_of_128(self):
        condition = rehearsal.condition("wide", "sealed", 4)
        folder, keys, reader = self.queue({"c": condition}, [
            Planned(passed=52, target="FAIL"), Planned(passed=51, unknown=1), Planned(passed=51)])
        ie.run(folder, reader, durable=False)
        rows = [ie.result(folder, key, "c") for key in keys]
        self.assertEqual([r["robust"]["gate"] for r in rows], ["PASS", "UNKNOWN", "FAIL"])
        self.assertEqual([r["robust"]["pass_bounds"] for r in rows], [[52, 52], [51, 52], [51, 51]])
        # The second and third reach the target, the first the yield. No design has both, so none is delivered.
        self.assertEqual([r["joint"]["nominal_target"] for r in rows], ["FAIL", "PASS", "PASS"])
        self.assertEqual([r["joint"]["delivery"] for r in rows], ["FAIL", "UNKNOWN", "FAIL"])

    def test_an_unsupported_nominal_ends_the_job_with_every_unit_unknown(self):
        folder, (key,), reader = self.queue({"c": self.small(min_passes=1)}, [Planned()])
        absent = blank("UNSUPPORTED", ["DIFFRACTION_UNAVAILABLE"], self.small(), unit=False)
        with patch.object(reader, "nominal", return_value=absent):
            self.assertEqual(ie.run(folder, reader)["steps_done"], 1)
        row = ie.result(folder, key, "c")
        self.assertEqual((row["state"], row["joint"]["delivery"]), ("COMPLETE", "UNKNOWN"))
        self.assertEqual(row["robust"]["unknown_by"], {"NOMINAL_UNSUPPORTED": 4})
        self.assertEqual(row["coverage"]["positions_measured"], 0)

    def test_a_reading_cannot_claim_more_than_its_status(self):
        condition = self.small()
        reader = rehearsal.SyntheticReader({})
        good, nominal = reader.unit({}, condition, 0), reader.nominal({}, condition)
        check_reading(good, condition, unit=True)
        check_reading(nominal, condition, unit=False)
        moved, error = good["compensated"], blank("EXECUTION_ERROR", ["X"], condition, unit=True)
        bad = {
            "a pass without a measurement": {**good, "status": "UNKNOWN"},
            "a pass without pupil samples": {**good, "numerical": {**good["numerical"], "pupil_samples": []}},
            "a failure with open positions": {**good, "outcome": "FAIL", "reasons": ["MTF"], "compensated": {
                **moved, "outcome": "FAIL", "reasons": ["MTF"]}, "numerical": {**good["numerical"], "positions": {
                    "planned": 9, "measured": 1, "vetoed": 0, "unknown": 8}}},
            "an optimum with open positions": {**good, "numerical": {**good["numerical"], "positions": {
                "planned": 9, "measured": 1, "vetoed": 0, "unknown": 8}}},
            "positions that did not converge": {**good, "numerical": {**good["numerical"], "converged": False}},
            "the same with an open optimum": {**good, "numerical": {**good["numerical"], "converged": False},
                                              "compensated": {**moved, "certainty": "UNKNOWN"}},
            "the same with a failure": {**good, "outcome": "FAIL", "reasons": ["MTF"], "compensated": {
                **moved, "outcome": "FAIL", "reasons": ["MTF"], "certainty": "UNKNOWN"},
                "numerical": {**good["numerical"], "converged": False}},
            "two densities never compared": {**good, "numerical": {**good["numerical"], "converged": None}},
            "one density that converged": {**good, "numerical": {**good["numerical"], "pupil_samples": [64]}},
            "an original outcome of nothing": {**error, "original": {**error["original"], "outcome": "FAIL"}},
            "a veto of some positions": {**blank("PHYSICAL_VETO", ["X"], condition, unit=True), "numerical": {
                **good["numerical"], "positions": {"planned": 9, "measured": 1, "vetoed": 8, "unknown": 0}}},
            "a failure without evidence": {**blank("UNKNOWN", ["X"], condition, unit=True), "outcome": "FAIL"},
            "a pass without an MTF": {**good, "compensated": {**moved, "values": {}}},
            "another position than allowed": {**good, "compensated": {**moved, "shift_mm": 0.05}},
            "beyond the travel": {**good, "compensated": {**moved, "shift_mm": 0.15}},
            "a wrong limit flag": {**good, "compensated": {**moved, "at_limit": True}},
            "known without a position": {**good, "compensated": {**moved, "shift_mm": None}},
            "infeasible with a pass": {**good, "compensated": {**moved, "shift_mm": None, "certainty": "INFEASIBLE"}},
            "no compensation": {**good, "compensated": None},
            "another outcome than the judged position": {**good, "outcome": "FAIL", "reasons": ["MTF"]},
            "not finite": {**good, "compensated": {**moved, "values": {"min_mtf": float("nan")}}},
            "an unknown quantity": {**good, "compensated": {**moved, "values": {"min_mtf": 0.3, "score": 1}}},
            "free text as a reason": {**good, "reasons": ["team Full"]},
            "an extra field": {**good, "rank": 1},
            "missing positions": {**good, "numerical": rehearsal._numerical(5)},
            "passes unmoved, fails moved": {**good, "outcome": "FAIL", "reasons": ["MTF"], "original": {
                **moved_out(moved), "outcome": "PASS", "reasons": []}, "compensated": {**moved, "outcome": "FAIL",
                                                                                      "reasons": ["MTF"]}},
        }
        for name, row in bad.items():
            with self.subTest(name), self.assertRaises(contract.ReadingRefused):
                check_reading(row, condition, unit=True)
        for name, row in {"target without base": {**nominal, "outcome": "UNKNOWN", "reasons": ["X"], "original": {
                **nominal["original"], "outcome": "UNKNOWN", "reasons": ["X"]}},
                "a target missed without a measurement": {
                    **blank("EXECUTION_ERROR", ["X"], condition, unit=False), "target": "FAIL"},
                "a veto that passes": {**nominal, "status": "PHYSICAL_VETO"},
                "a pass that did not converge": {**nominal, "numerical": {**nominal["numerical"], "converged": False}},
                "two densities never compared": {**nominal, "numerical": {**nominal["numerical"], "converged": None}},
                "a target missed by two densities never compared": {
                    **nominal, "outcome": "UNKNOWN", "target": "FAIL", "reasons": ["X"],
                    "original": {**nominal["original"], "outcome": "UNKNOWN", "reasons": ["X"]},
                    "numerical": {**nominal["numerical"], "converged": None}},
                }.items():
            with self.subTest(name), self.assertRaises(contract.ReadingRefused):
                check_reading(row, condition, unit=False)

    def test_one_pupil_density_is_enough_when_the_reader_says_so(self):
        """A study may check its sampling with ``compare`` between two conditions instead of within a reading."""
        condition = self.small()
        nominal = rehearsal.SyntheticReader({}).nominal({}, condition)
        single = {**nominal, "numerical": {**nominal["numerical"], "converged": None, "pupil_samples": [64]}}
        self.assertEqual(check_reading(single, condition, unit=False)["outcome"], "PASS")

    def test_unsettled_units_decide_no_delivery(self):
        """Whatever a reader calls them, grids that disagree or were not compared pass and fail nothing."""
        for i, (converged, passed) in enumerate(((False, 4), (False, 0), (None, 4), (None, 0))):
            with self.subTest(converged=converged, passed=passed):
                self.root = self.root / str(i)
                folder, (key,), reader = self.queue(
                    {"c": {**self.small(count=4), "min_passes": 2}}, [Planned(passed=passed)])
                settled = reader.unit

                def unit(project, condition, index, settled=settled, converged=converged):
                    row = settled(project, condition, index)
                    return {**row, "numerical": {**row["numerical"], "converged": converged}}

                with patch.object(reader, "unit", unit):
                    ie.run(folder, reader)
                row = ie.result(folder, key, "c")
                self.assertEqual((row["robust"]["counts"]["unknown"], row["joint"]["delivery"]), (4, "UNKNOWN"))

    def test_an_impossible_reading_is_recorded_as_an_error(self):
        folder, (key,), reader = self.queue({"c": self.small(count=2)}, [Planned()])
        first = reader.unit({}, self.small(count=2), 0)
        with patch.object(reader, "unit", side_effect=[first, first]):
            ie.run(folder, reader)
        self.assertEqual([u["reasons"] for u in ie.result(folder, key, "c")["units"]], [[], ["SAMPLE_REPEATED"]])


def moved_out(state):
    return {k: state[k] for k in ("values", "worst")}


class IsolationTests(Case):
    def test_the_manifest_refuses_what_belongs_to_the_study(self):
        rows = [("k", "c")]
        good = rehearsal.manifest({"c": self.small()}, rows)
        contract.check_manifest(good)
        condition = good["conditions"]["c"]
        cases = [
            {**good, "arm": "B1"}, {**good, "queue": [{"key": "k", "condition": "c", "rank": 1}]},
            {**good, "conditions": {"c": {**condition, "profile": {"deep": [{"Score": 0.5}]}}}},
            {**good, "conditions": {"c": {**condition, "batch": {**condition["batch"], "table": {"membership": []}}}}},
            {**good, "conditions": {"arm": condition}, "queue": [{"key": "k", "condition": "arm"}]},
            {**good, "conditions": {"c": {**condition, "profile": {"trialArm": 1}}}},
            {**good, "conditions": {"arm-b1": condition}, "queue": [{"key": "k", "condition": "arm-b1"}]},
            {**good, "queue": [{"key": "full-run03", "condition": "c"}]},
            {**good, "schema": "os-optics-kit.independent-evaluation.v2"},
            {**good, "queue": [{"key": "../k", "condition": "c"}]}, {**good, "queue": [{"key": "k", "condition": "d"}]},
            {**good, "conditions": {"c": {**condition, "profile": {"x": float("inf")}}}},
            {**good, "conditions": {"c": {**condition, "min_passes": 5}}},
            {**good, "producer": {**good["producer"], "kind": "engine"}},
        ]
        for i, manifest in enumerate(cases):
            with self.subTest(i):
                self.refused("EVALUATION_INVALID", contract.check_manifest, manifest)

    def test_one_table_cannot_serve_development_and_sealed_evaluation(self):
        a, b = self.small(), self.small()
        b["batch"] = {**b["batch"], "namespace": "sealed", "table": {**b["batch"]["table"], "namespace": "sealed"}}
        self.refused("EVALUATION_INVALID", contract.check_manifest, rehearsal.manifest({"a": a, "b": b}, [("k", "a")]))

    def test_only_cleared_files_are_read(self):
        projects = rehearsal.submissions(self.root / "in", 1)
        key, reader = next(iter(projects)), rehearsal.SyntheticReader({})
        manifest = rehearsal.manifest({"c": self.small()}, [(key, "c")])

        def create():
            return ie.create(manifest, self.root / "in", self.root / "out", reader)

        (self.root / "in" / "unqueued").mkdir()
        (self.root / "in" / "unqueued" / "project.json").write_text("{}", encoding="utf-8")
        for path in (self.root / "in" / key / "result.json", self.root / "in" / "unqueued" / "membership.json",
                     self.root / "in" / "membership.json",
                     self.root / "in" / key / ("notice-" + "0" * 64)):
            path.write_text("{}", encoding="utf-8")
            self.refused("INPUT_NOT_CLEARED", create)
            path.unlink()
        notice = b"licence"
        (self.root / "in" / key / f"notice-{wc.sha256_bytes(notice)}").write_bytes(notice)
        create()
        self.assertEqual(ie.result(self.root / "out", key, "c")["identity"]["notices"], [wc.sha256_bytes(notice)])
        self.refused("OUTPUT_IS_INPUT", ie.export, self.root / "out", self.root / "in" / "results")

    def test_a_search_session_and_its_workspace_are_refused(self):
        folder, (key,), reader = self.queue({"c": self.small()}, [Planned()])
        with patch.dict(os.environ, {"DSH_SESSION_ID": "team"}):
            for call in (lambda: ie.run(folder, reader), lambda: ie.status(folder), lambda: ie.result(folder, key, "c"),
                         lambda: ie.export(folder, self.root / "r"), lambda: ie.compare(folder, "c", "d")):
                self.refused("EVALUATION_DENIED", call)
        (self.root / "ws" / ".os-optics" / "designs").mkdir(parents=True)
        self.refused("SEARCH_WORKSPACE", ie.export, folder, self.root / "ws" / "results")
        self.refused("OUTPUT_IS_INPUT", ie.export, folder, folder / "results")
        manifest = rehearsal.manifest({"c": self.small()}, [(key, "c")])
        self.refused("OUTPUT_IS_INPUT", ie.create, manifest, self.root / "in", self.root / "in" / "out", reader)

    def test_results_name_no_text_path_or_sibling(self):
        """Two texts of one design share the measurement. Each document still describes its own Project."""
        (key, project), = rehearsal.submissions(self.root / "in", 1).items()
        keys, texts = [key, "p-other"], {}
        for i, name in enumerate(keys):
            text = f"SECRET-ARM-{i}" * (i + 1)
            project["components"][0]["custom_part"] = {"custom_part_key": "x", "description": text}
            texts[name] = wc.sha256_file(wc.write_json(self.root / "in" / name / "project.json", project))

        class OneDesign(rehearsal.SyntheticReader):
            def identify(self, project, condition):
                own = wc.canonical_digest(project)
                return {**super().identify(project, condition), "prescription": "d" * 64, "method": "PHYSICAL_KEY",
                        "physical_key": "e" * 64, "project_hash": own, "engine_input_hash": own}

        reader = OneDesign({})
        made = ie.create(rehearsal.manifest({"c": self.small()}, [(k, "c") for k in keys] * 2), self.root / "in",
                         self.root / "e", reader)
        self.assertEqual((made["entries"], made["evaluations"]), (2, 1))
        ie.run(self.root / "e", reader)
        ie.export(self.root / "e", self.root / "r")
        rows = []
        for i, key in enumerate(keys):
            path = self.root / "r" / "c" / f"{key}.json"
            text = path.read_text(encoding="utf-8")
            for word in ("SECRET", str(self.root), self.root.as_posix(), keys[1 - i], texts[keys[1 - i]]):
                self.assertNotIn(word, text)
            rows.append(wc.read_json(path))
            own = wc.read_json(self.root / "in" / key / "project.json")
            self.assertEqual(rows[-1]["identity"]["project_sha256"], texts[key])
            self.assertEqual(rows[-1]["identity"]["project_hash"], wc.canonical_digest(own))
            self.assertEqual(rows[-1]["cost"]["import"]["bytes_read"],
                             (self.root / "in" / key / "project.json").stat().st_size)
        self.assertEqual(rows[0]["evaluation"], rows[1]["evaluation"])
        self.assertEqual(rows[0]["units"], rows[1]["units"])
        summary = wc.read_json(self.root / "r" / "summary.json")
        self.assertEqual(summary["cost"]["attempts"], 5)  # measured once, counted once

    def test_no_live_channel_hears_of_a_run(self):
        folder, _, reader = self.queue({"c": self.small(count=1)}, [Planned()])
        seen = []
        original = reader.nominal
        with patch.object(reader, "nominal", lambda p, c: seen.append(os.environ.get(store.FED_ENV)) or original(p, c)):
            ie.run(folder, reader)
        self.assertEqual(seen, ["1"])
        self.assertIsNone(os.environ.get(store.FED_ENV))


class CompareTests(Case):
    def conditions(self):
        return {"coarse": rehearsal.condition("wide", "development", 4),
                "fine": rehearsal.condition("wide", "development", 8)}

    def compared(self, plans, change=None, policy=None):
        folder, keys, reader = self.queue(self.conditions(), plans)
        original = reader.unit

        def unit(project, condition, index):
            row = original(project, condition, index)
            return change(row, condition, index) if change else row

        with patch.object(reader, "unit", unit):
            ie.run(folder, reader, durable=False)
        report = ie.compare(folder, "coarse", "fine", policy)
        return report, report["prescriptions"][keys[0]]

    def test_grids_that_agree(self):
        report, row = self.compared([Planned(passed=20)])
        self.assertEqual((report["state"], report["synthetic"]), ("AGREES", True))
        self.assertEqual((row["units"]["comparable"], row["units"]["within"]), (32, 32))
        self.assertAlmostEqual(row["units"]["largest_mtf_difference"], 0.002)

    def test_one_open_unit_prevents_agreement(self):
        report, row = self.compared([Planned(passed=20, unknown=1)])
        self.assertEqual((report["state"], row["open"]), ("UNRESOLVED", ["UNITS_UNRESOLVED"]))

    def test_one_flip_and_a_shifted_mtf_differ(self):
        def flip(row, condition, index):
            if condition["compensation"]["steps_per_side"] == 8 and index == 0:
                state = {**row["compensated"], "outcome": "FAIL", "reasons": ["MTF"]}
                return {**row, "outcome": "FAIL", "reasons": ["MTF"], "compensated": state}
            return row

        def drift(row, condition, index):
            if condition["compensation"]["steps_per_side"] == 8 and index < 2:  # 30 of 32 within: below 95%
                values = {**row["compensated"]["values"], "min_mtf": 0.31}
                return {**row, "compensated": {**row["compensated"], "values": values, "best_mtf_bounds": [0.31, 0.31]}}
            return row

        _, row = self.compared([Planned(passed=20)], flip)
        self.assertEqual((row["state"], row["differs"], row["units"]["decisions"]["loss"]),
                         ("DIFFERS", ["UNIT_FLIPS"], 1))
        wc_root, self.root = self.root, self.root / "second"
        try:
            _, row = self.compared([Planned(passed=20)], drift)
        finally:
            self.root = wc_root
        self.assertEqual((row["state"], row["differs"], row["units"]["within"]), ("DIFFERS", ["UNIT_MTF"], 30))

    def test_a_shortfall_that_open_units_could_mend_is_not_a_difference(self):
        def drift(row, condition, index):
            if condition["compensation"]["steps_per_side"] == 8 and index == 0:
                values = {**row["compensated"]["values"], "min_mtf": 0.31}
                return {**row, "compensated": {**row["compensated"], "values": values, "best_mtf_bounds": [0.31, 0.31]}}
            return row

        _, row = self.compared([Planned(passed=10, unknown=22)], drift)  # 9 of 10 within, but 31 of 32 are possible
        self.assertEqual((row["state"], row["differs"], row["units"]["within"]), ("UNRESOLVED", [], 9))

    def fixed(self, plans, batch=True):
        """Two conditions without focus travel, for a check of the sampling itself."""
        conditions = {}
        for name, density in (("coarse", 1), ("fine", 2)):
            condition = {**self.small(count=20), "compensation": None, "profile": {"density": density}}
            conditions[name] = condition if batch else {**condition, "batch": None, "min_passes": None}

        class Fixed(rehearsal.SyntheticReader):
            def unit(self, project, condition, index):
                travel = {"half_stroke_um": 120, "steps_per_side": 1}
                row = super().unit(project, {**condition, "compensation": travel}, index)
                if index == 0:
                    return blank("PHYSICAL_VETO", ["TTL"], condition, unit=True, sample=row["sample"],
                                 assembly=row["assembly"])
                state = {**moved_out(row["compensated"]), "outcome": row["outcome"], "reasons": row["reasons"]}
                return {**row, "original": state, "compensated": None, "numerical": rehearsal._numerical(1)}

        projects = rehearsal.submissions(self.root / "in", 1)
        key, = projects
        reader = Fixed({wc.canonical_digest(projects[key]): plans})
        ie.create(rehearsal.manifest(conditions, [(key, name) for name in conditions]), self.root / "in",
                  self.root / "e", reader)
        ie.run(self.root / "e", reader, durable=False)
        return ie.compare(self.root / "e", "coarse", "fine")["prescriptions"][key]

    def test_a_veto_on_both_sides_is_settled_without_travel(self):
        row = self.fixed(Planned(passed=20))
        self.assertEqual((row["state"], row["units"]["infeasible"], row["units"]["comparable"]), ("AGREES", 1, 19))

    def nominal_pair(self, fine):
        """Two conditions without a batch whose nominal readings are the rehearsed one and ``fine`` of it."""
        original = rehearsal.SyntheticReader.nominal

        def nominal(reader, project, condition):
            row = original(reader, project, condition)
            return fine(row) if condition["profile"]["density"] == 2 else row

        with patch.object(rehearsal.SyntheticReader, "nominal", nominal):
            return self.fixed(Planned(), batch=False)

    def test_only_settled_nominal_readings_make_a_difference(self):
        def low(row, **changes):
            values = {**row["original"]["values"], "min_mtf": 0.1}
            return {**row, "original": {**row["original"], "values": values}, **changes}

        self.assertEqual(self.nominal_pair(low)["differs"], ["NOMINAL_MIN_MTF"])
        open_ = {"outcome": "UNKNOWN", "target": "UNKNOWN", "reasons": ["X"]}
        unread = {"converged": None, "pupil_samples": [], "positions": {
            "planned": 1, "measured": 0, "vetoed": 0, "unknown": 1}}
        for i, numerical in enumerate((unread, {**unread, "converged": False, "pupil_samples": [64, 128]})):
            self.root = self.root / str(i)

            def fine(row, numerical=numerical):
                row = low(row, **open_, status="UNKNOWN", numerical=numerical)
                return {**row, "original": {**row["original"], "outcome": "UNKNOWN", "reasons": ["X"]}}

            row = self.nominal_pair(fine)
            self.assertEqual((row["state"], row["differs"]), ("UNRESOLVED", []))

    def test_a_missing_nominal_value_prevents_agreement(self):
        def dark(row):
            return {**row, "original": {**row["original"], "values": {"min_mtf": 0.45}}}

        row = self.nominal_pair(dark)
        self.assertEqual((row["state"], row["open"]), ("UNRESOLVED", ["NOMINAL_UNRESOLVED"]))

    def test_one_draw_with_two_assemblies_is_refused(self):
        folder, _, reader = self.queue(self.conditions(), [Planned()])
        original = reader.unit

        def unit(project, condition, index):
            mark = str(condition["compensation"]["steps_per_side"])
            return {**original(project, condition, index), "assembly": mark * 64}

        with patch.object(reader, "unit", unit):
            ie.run(folder, reader, durable=False)
        self.refused("PAIR_MISMATCH", ie.compare, folder, "coarse", "fine")

    def test_two_vetoed_designs_compare_nothing(self):
        row = self.fixed(Planned(nominal="FAIL"), batch=False)
        self.assertEqual((row["state"], row["open"]), ("UNRESOLVED", ["NO_COMPARABLE_READING"]))
        self.root = self.root / "good"
        self.assertEqual(self.fixed(Planned(), batch=False)["state"], "AGREES")

    def test_one_project_speaks_for_a_design_under_every_condition(self):
        """A second text of the design queued under one condition only must not break the pairing."""
        projects = rehearsal.submissions(self.root / "in", 2)

        class OneDesign(rehearsal.SyntheticReader):
            def identify(self, project, condition):
                return {**super().identify(project, condition), "prescription": "d" * 64}

        conditions = self.conditions()
        for i, keys in enumerate((list(projects), list(projects)[::-1])):
            rows = [(keys[0], "coarse"), (keys[1], "coarse"), (keys[1], "fine")]
            reader, folder = OneDesign({}), self.root / f"e{i}"
            ie.create(rehearsal.manifest(conditions, rows), self.root / "in", folder, reader)
            ie.run(folder, reader, durable=False)
            self.assertEqual(ie.compare(folder, "coarse", "fine")["state"], "AGREES")

    def test_nothing_comparable_is_not_agreement(self):
        _, row = self.compared([Planned(passed=0, unknown=32)])
        self.assertEqual(row["state"], "UNRESOLVED")
        self.assertIn("NO_COMPARABLE_READING", row["open"])


class CommandTests(Case):
    def call(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main([str(a) for a in argv])
        return code, json.loads(out.getvalue() or err.getvalue())

    def test_the_example_manifest_through_every_command(self):
        manifest = wc.read_json(EXAMPLE / "manifest.json")
        rehearsal.submissions(self.root / "in", 3)
        name = "tests.test_independent_evaluation:example_reader"
        code, made = self.call("create", EXAMPLE / "manifest.json", "--inputs", self.root / "in", "--out",
                               self.root / "e", "--reader", name)
        self.assertEqual((code, made["queued"], made["entries"], made["evaluations"]),
                         (0, len(manifest["queue"]), 4, 4))
        self.assertEqual(self.call("run", self.root / "e", "--reader", name, "--max-steps", 5)[0], 2)
        self.assertEqual(self.call("status", self.root / "e")[0], 2)
        code, run = self.call("run", self.root / "e", "--reader", name, "--drop-evidence")
        self.assertEqual((code, run["status"]), (0, "COMPLETED"))
        self.assertEqual(self.call("export", self.root / "e", "--out", self.root / "r")[0], 0)
        self.assertEqual(self.call("compare", self.root / "e", *sorted(manifest["conditions"]))[0], 0)
        again = self.call("export", self.root / "e", "--out", self.root / "r")[1]
        self.assertEqual(again["error"]["code"], "OUTPUT_EXISTS")
        # The published example is what the commands write, apart from what the machine measured.
        shown = wc.read_json(EXAMPLE / "result.json")
        made = wc.read_json(self.root / "r" / shown["condition"] / f"{shown['key']}.json")
        for row in (shown, made):
            row.pop("cost")
        self.assertEqual(shown, made)

    def test_refusals_are_json_with_exit_4(self):
        code, error = self.call("run", self.root / "missing")
        self.assertEqual((code, error["error"]["code"]), (4, "EVALUATION_MISSING"))
        code, row = self.call("software")
        self.assertEqual((code, set(row["software"])), (0, set(contract.SOFTWARE)))


def example_reader(producer, **_options):
    return rehearsal.SyntheticReader({})


if __name__ == "__main__":
    unittest.main()
