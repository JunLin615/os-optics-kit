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
import time
import unittest
from unittest.mock import patch

from tests.workflow_fixtures import ROOT, TempDir

from os_optics_kit import independent_evaluation as ie, workflow_common as wc
from os_optics_kit._filelock import open_lock, try_lock
from os_optics_kit.independent_evaluation import __main__ as cli, clearance, contract, store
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
        self._base = Path(self._tmp.__enter__())
        self.root = self._base
        self._roots = 0
        self.addCleanup(self._tmp.__exit__, None, None, None)
        clean = patch.dict(os.environ)
        clean.start()
        self.addCleanup(clean.stop)
        for name in store.SESSION_ENVS:
            os.environ.pop(name, None)

    def next_root(self):
        """Point ``self.root`` at a fresh sibling directory under the test's temporary root."""
        self._roots += 1
        self.root = self._base / str(self._roots)
        return self.root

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
        folder, keys, reader = self.queue(conditions, [Planned(passed=2), Planned(passed=2, unknown=0)],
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
        for hidden in (len, lambda request: {}, functools.partial(example_reader, {}), Silent(), reader.unit, wrapped):
            reader.measure = hidden
            self.refused("READER_UNIDENTIFIED", ie.run, folder, reader)
        rows = []
        for setting in (1, 2):
            reader.measure = Silent()
            reader.measure.configuration = {"setting": setting}
            rows.append(store.made_by(reader)["measure"])
        self.assertEqual(rows[0]["source_sha256"], rows[1]["source_sha256"])
        self.assertNotEqual(rows[0]["configuration_sha256"], rows[1]["configuration_sha256"])

    def test_a_run_continues_only_with_the_settings_of_its_reader(self):
        folder, _, reader = self.queue({"c": self.small()}, [Planned(passed=4)])
        ie.run(folder, reader, max_steps=2)
        before = sorted((folder / "jobs").glob("*/steps/*"))
        changed = rehearsal.SyntheticReader({digest: Planned(passed=0) for digest in reader.planned})
        self.refused("READER_MISMATCH", ie.run, folder, changed)
        self.assertEqual(sorted((folder / "jobs").glob("*/steps/*")), before)
        self.refused("READER_UNIDENTIFIED", store.made_by, Silent())
        # The same plans in a new object with another history of calls are the same reader.
        self.assertEqual(ie.run(folder, rehearsal.SyntheticReader(dict(reader.planned)))["status"], "COMPLETED")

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

    def test_a_catalog_that_changed_or_went_missing_stops_the_next_step(self):
        for code in ("CATALOG_MISMATCH", "CATALOG_UNAVAILABLE", None, "UNCHECKED"):
            for done in (0, 2):  # between create and run, and on a resume
                with self.subTest(code=code, done=done):
                    self.next_root()
                    folder, _, reader = self.queue({"c": self.small()}, [Planned()])
                    verified = {**reader.identify({}, {}), "materials_checked": True}
                    evaluation = store.load(folder)
                    for entry in evaluation["entries"]:
                        entry["materials_checked"] = True
                    item, = evaluation["jobs"].values()
                    verified["prescription"] = item["prescription"]
                    now = {**verified, "materials_checked": False} if code == "UNCHECKED" else {
                        **verified, "prescription": "f" * 64}
                    with patch.object(store, "load", lambda _: evaluation):
                        with patch.object(reader, "identify", return_value=verified):
                            ie.run(folder, reader, max_steps=done) if done else None
                        files = sorted((folder / "jobs").glob("*/*/*"))
                        calls = len(reader.calls)
                        failure = {"side_effect": wc.WorkflowError(code, "no")} if code and "CAT" in code else {
                            "return_value": now}
                        with patch.object(reader, "identify", **failure):
                            self.refused(code if code and "CAT" in code else "IDENTITY_CHANGED", ie.run, folder, reader)
                        self.assertEqual((sorted((folder / "jobs").glob("*/*/*")), len(reader.calls)), (files, calls))
                        with patch.object(reader, "identify", return_value=verified):
                            self.assertEqual(ie.run(folder, reader)["status"], "COMPLETED")
                            self.assertEqual(ie.run(folder, reader)["steps_done"], 0)

    def test_cost_covers_the_work_around_a_reading_and_every_written_byte(self):
        folder, (key,), reader = self.queue({"c": self.small(count=2)}, [Planned()])
        original = reader.unit
        with patch.object(reader, "unit", lambda p, c, i: {**original(p, c, i), "evidence": {"raw": list(range(99))}}):
            with patch.object(store, "_repeated", side_effect=lambda *_: time.sleep(0.02)):
                ie.run(folder, reader)
        cost = ie.result(folder, key, "c")["cost"]
        self.assertGreater(cost["wall_us"], cost["reader_wall_us"] + 3 * 20_000 - 1)
        self.assertGreaterEqual(cost["cpu_us"], cost["reader_cpu_us"])
        records = [wc.read_json(p) for p in (folder / "jobs").glob("*/steps/*.json")]
        started = [{k: v for k, v in r.items() if k not in ("reading", "detail", "evidence", "cost", "sha256")}
                   for r in records]
        begun = [{**r, "state": "STARTED"} for r in started]
        on_disk = sum(p.stat().st_size for p in (folder / "jobs").glob("*/*/*.json"))
        self.assertEqual(cost["bytes_written"], on_disk + sum(
            len(wc.json_text({**r, "sha256": wc.canonical_digest(r)})) for r in begun))

    def test_an_immediate_exception_reached_no_position(self):
        folder, (key,), reader = self.queue({"c": self.small(count=2)}, [Planned()])
        with patch.object(reader, "nominal", side_effect=OSError), patch.object(reader, "unit", side_effect=OSError):
            ie.run(folder, reader)
        row = ie.result(folder, key, "c")
        self.assertEqual(row["coverage"], {"units_measured": 0, "units_planned": 2, "positions": {
            "planned": 19, "reached": 0, "measured": 0, "vetoed": 0, "unknown": 0}})
        self.assertGreater(row["cost"]["bytes_written"], 0)

    def test_coverage_plans_steps_that_were_not_taken(self):
        folder, (key,), reader = self.queue({"c": self.small()}, [Planned(passed=2, unknown=1)])
        ie.run(folder, reader, max_steps=4)
        self.assertEqual(ie.result(folder, key, "c")["coverage"], {
            "units_measured": 2, "units_planned": 4,
            "positions": {"planned": 37, "reached": 28, "measured": 19, "vetoed": 0, "unknown": 9}})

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
            self.next_root()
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
            self.next_root()
            folder, _, reader = self.queue({"c": self.small(count=1)}, [Planned()])
            with patch.object(store.wc, "write_json_atomic", wraps=wc.write_json_atomic) as write:
                ie.run(folder, reader, durable=durable)
            self.assertEqual([call.kwargs["durable"] for call in write.call_args_list], [durable] * 4)

    def test_the_time_limit_starts_no_further_step(self):
        folder, _, reader = self.queue({"c": self.small()}, [Planned()])
        ticks = iter(range(100))
        self.assertEqual(ie.run(folder, reader, time_limit_s=3, clock=lambda: next(ticks))["steps_done"], 1)

    def test_subtest_roots_are_siblings_under_the_temporary_root(self):
        roots = [self.next_root() for _ in range(7)]
        self.assertEqual(len(set(roots)), 7)
        self.assertEqual({root.parent for root in roots}, {self._base})


def two_grids(condition):
    """The condition with two pupil densities that every reading has to compare."""
    return {**condition, "profile": {**condition["profile"], "pupil_samples": [64, 128]}}


def edited(row, edit):
    """A reading whose grid was edited, and whose stated positions follow the edited grid."""
    grid = deepcopy(row["grid"])
    for position in grid["positions"]:
        edit(grid["directions"], position)
    states = [rehearsal.state(grid, position) for position in grid["positions"]]
    row = {**row, "grid": grid, "original": states[len(states) // 2]}
    if row.get("compensated"):
        best = max(range(len(states)), key=lambda i: states[i]["values"]["min_mtf"])
        mtf = states[best]["values"]["min_mtf"]
        row["compensated"] = {**row["compensated"], **states[best], "best_mtf_bounds": [mtf, mtf],
                              "shift_mm": grid["positions"][best]["shift_mm"], "at_limit": best in (0, len(states) - 1)}
    judged = row.get("compensated") or row["original"]
    return {**row, "outcome": judged["outcome"], "reasons": judged["reasons"]}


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
        self.assertEqual(row["coverage"]["positions"]["reached"], 0)

    def test_a_reading_cannot_claim_more_than_its_status(self):
        condition = two_grids(self.small())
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
                    "planned": 9, "measured": 1, "vetoed": 0, "unknown": 8, "unreached": 0}}},
            "an optimum with open positions": {**good, "numerical": {**good["numerical"], "positions": {
                "planned": 9, "measured": 1, "vetoed": 0, "unknown": 8, "unreached": 0}}},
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
                **good["numerical"], "positions": {"planned": 9, "measured": 1, "vetoed": 8, "unknown": 0,
                                                  "unreached": 0}}},
            "a failure without evidence": {**blank("UNKNOWN", ["X"], condition, unit=True), "outcome": "FAIL"},
            "a pass without an MTF": {**good, "compensated": {**moved, "values": {}}, "grid": None},
            "another position than allowed": {**good, "compensated": {**moved, "shift_mm": 0.05}},
            "beyond the travel": {**good, "compensated": {**moved, "shift_mm": 0.15}},
            "a wrong limit flag": {**good, "compensated": {**moved, "at_limit": True}},
            "known without a position": {**good, "compensated": {**moved, "shift_mm": None}},
            "infeasible with a pass": {**good, "compensated": {**moved, "shift_mm": None, "certainty": "INFEASIBLE"}},
            "a pass that names no position": {**good, "grid": None, "compensated": {
                **moved, "shift_mm": None, "certainty": "UNKNOWN"}},
            "no compensation": {**good, "compensated": None},
            "another outcome than the judged position": {**good, "outcome": "FAIL", "reasons": ["MTF"]},
            "not finite": {**good, "compensated": {**moved, "values": {"min_mtf": float("nan")}}},
            "an unknown quantity": {**good, "compensated": {**moved, "values": {"min_mtf": 0.3, "score": 1}}},
            "free text as a reason": {**good, "reasons": ["team Full"]},
            "an extra field": {**good, "rank": 1},
            "missing positions": {**good, "numerical": rehearsal._numerical(5, condition["profile"])},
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
        self.assertEqual((nominal["numerical"]["converged"], nominal["numerical"]["pupil_samples"]), (None, [64]))
        self.assertEqual(check_reading(nominal, condition, unit=False)["outcome"], "PASS")
        with self.assertRaises(contract.ReadingRefused):  # nor may a reading use a density the profile does not name
            check_reading({**nominal, "numerical": {**nominal["numerical"], "pupil_samples": [128]}}, condition,
                          unit=False)

    def test_the_grid_must_hold_every_direction_and_agree_with_the_reading(self):
        condition = self.small()
        good = rehearsal.SyntheticReader({}).unit({}, condition, 0)
        check_reading(good, condition, unit=True)
        check_reading({**good, "grid": None}, condition, unit=True)

        def grid(change):
            made = deepcopy(good["grid"])
            change(made)
            return {**good, "grid": made}

        def put(where, **values):
            return lambda made: made["positions"][where].update(values)

        veto = {"state": "VETOED", "outcome": "FAIL", "reasons": ["TTL"], "pupil_samples": None, "mtf": None,
                "relative_illumination": None, "distortion": None}
        bad = {
            "a missing direction": lambda g: g["directions"].pop(),
            "another direction than the profile's": lambda g: g["directions"][3].update(azimuth_deg=45),
            "a missing position": lambda g: g["positions"].pop(),
            "a repeated position": lambda g: g["positions"].append(g["positions"][0]),
            "a position that is not allowed": put(0, shift_mm=0.001),
            "a missing value": lambda g: g["positions"][2]["mtf"].pop(),
            "an MTF above one": lambda g: g["positions"][2]["mtf"].__setitem__(0, [1.2, 0.5]),
            "a lower value than the stated minimum": lambda g: g["positions"][6]["mtf"].__setitem__(1, [0.1, 0.5]),
            "darker than stated": put(4, relative_illumination=[0.2] * 17),
            "a veto the counts do not hold": put(0, **veto),
            "another density than the reading's": put(0, pupil_samples=128),
            "an original position with another outcome": put(4, outcome="UNKNOWN", reasons=["X"]),
            "a veto with values": put(0, state="VETOED"),
            "an extra field": put(0, note=1),
        }
        for name, change in bad.items():
            with self.subTest(name), self.assertRaises(contract.ReadingRefused):
                check_reading(grid(change), condition, unit=True)
        self.assertEqual(len(good["grid"]["directions"]), 17)
        dark = grid(lambda g: [p.update(outcome="FAIL", reasons=["ILLUMINATION"]) for p in g["positions"]])
        moved = {**good["compensated"], "outcome": "FAIL", "reasons": ["MTF"]}
        for name, row in {"a pass where the grid fails": dark,
                          "a failure where the grid passes": {**good, "outcome": "FAIL", "reasons": ["MTF"],
                                                              "compensated": moved}}.items():
            with self.subTest(name), self.assertRaises(contract.ReadingRefused):
                check_reading(row, condition, unit=True)

    def test_a_failure_needs_every_position(self):
        """Also when the best position is openly called unknown, and for positions that were never tried."""
        condition = self.small()
        good = rehearsal.SyntheticReader({}).unit({}, condition, 0)
        moved = {**good["compensated"], "outcome": "FAIL", "reasons": ["MTF"], "certainty": "UNKNOWN"}
        failed = {**good, "outcome": "FAIL", "reasons": ["MTF"], "compensated": moved, "grid": None}
        check_reading(failed, condition, unit=True)
        for name in ("unknown", "unreached"):
            counts = {**good["numerical"]["positions"], "measured": 8, name: 1}
            with self.subTest(name), self.assertRaises(contract.ReadingRefused):
                check_reading({**failed, "numerical": {**good["numerical"], "positions": counts}}, condition, unit=True)

    def test_the_track_length_alone_misses_the_target_and_nothing_else_does(self):
        base = self.small(min_passes=1)
        condition = {**base, "profile": {**base["profile"], "target_max_ttl_mm": 95.1}}
        cases = {95.10000001: "FAIL", 95.1: "UNKNOWN", 95: "UNKNOWN", None: "UNKNOWN"}
        for ttl, target in cases.items():
            with self.subTest(ttl=ttl):
                absent = blank("UNSUPPORTED", ["DIFFRACTION_UNAVAILABLE"], condition, unit=False,
                               values={"ttl_mm": ttl})
                self.assertEqual(absent["target"], target)
                other = {**absent, "target": "FAIL" if target == "UNKNOWN" else "UNKNOWN"}
                self.assertRaises(contract.ReadingRefused, check_reading, other, condition, unit=False)
                self.next_root()
                folder, (key,), reader = self.queue({"c": condition}, [Planned()])
                with patch.object(reader, "nominal", return_value=absent):
                    ie.run(folder, reader)
                row = ie.result(folder, key, "c")
                self.assertEqual((row["nominal"]["status"], row["joint"]["nominal"], row["joint"]["nominal_target"],
                                  row["joint"]["delivery"]), ("UNSUPPORTED", "UNKNOWN", target, target))
        without = blank("UNSUPPORTED", ["X"], base, unit=False, values={"ttl_mm": 500})
        self.assertEqual(check_reading(without, base, unit=False)["target"], "UNKNOWN")  # no limit was declared
        nominal = rehearsal.SyntheticReader({}).nominal({}, condition)
        nominal["original"]["values"]["ttl_mm"] = 95.2
        self.assertRaises(contract.ReadingRefused, check_reading, nominal, condition, unit=False)

    def batch_of_128(self, last):
        """51 passes, 76 failures, and ``last(first unit's reading, sample, assembly)`` as the last unit."""
        folder, (key,), reader = self.queue({"c": rehearsal.condition("wide", "sealed", 4)}, [Planned(passed=51)])
        original = reader.unit

        def unit(project, condition, index):
            row = original(project, condition, index)
            return row if index < 127 else last(condition, original(project, condition, 126), row)

        with patch.object(reader, "unit", unit):
            ie.run(folder, reader, durable=False)
        row = ie.result(folder, key, "c")
        return row["robust"]["pass_bounds"], row["robust"]["gate"], row["units"][-1]["reasons"]

    def test_only_an_identified_veto_decides_a_unit(self):
        def veto(**named):
            return lambda condition, other, row: blank("PHYSICAL_VETO", ["TTL"], condition, unit=True, **{
                k: (row if v == "own" else other)[k] for k, v in named.items()})

        cases = {
            "identified": (veto(sample="own", assembly="own"), ([51, 51], "FAIL", ["TTL"])),
            "unidentified": (veto(), ([51, 52], "UNKNOWN", ["READING_INVALID"])),
            "no assembly": (veto(sample="own"), ([51, 52], "UNKNOWN", ["READING_INVALID"])),
            "no draw": (veto(assembly="own"), ([51, 52], "UNKNOWN", ["READING_INVALID"])),
            "a draw used before": (veto(sample="other", assembly="own"), ([51, 52], "UNKNOWN", ["SAMPLE_REPEATED"])),
            "an assembly used before": (veto(sample="own", assembly="other"),
                                        ([51, 52], "UNKNOWN", ["ASSEMBLY_REPEATED"])),
        }
        for name, (last, expected) in cases.items():
            with self.subTest(name):
                self.next_root()
                self.assertEqual(self.batch_of_128(last), expected)

    def test_a_unit_that_its_own_grid_contradicts_decides_nothing(self):
        """No claim against the grid or, without one, against the original position settles 51 of 128."""
        undecided = {"outcome": "UNKNOWN", "reasons": ["X"]}

        def passing(row, **moved):
            return {**row, "outcome": "PASS", "reasons": [], "grid": None, "compensated": {
                **row["compensated"], "outcome": "PASS", "reasons": [], **moved}}

        def unmoved_pass(condition, other, row):
            self.assertEqual((row["original"]["outcome"], row["original"]["values"]["min_mtf"]), ("FAIL", 0.04))
            return passing(row, shift_mm=0.0, values={"min_mtf": 0.3}, best_mtf_bounds=[0.3, 0.3])

        def unmoved_pass_undecided(condition, other, row):
            return {**passing(row, shift_mm=0.0), "original": {**row["original"], **undecided}}

        def pass_of_the_one_failed_position(condition, other, row):
            counts = {"planned": 9, "measured": 1, "vetoed": 0, "unknown": 8, "unreached": 0}
            return {**passing(row, certainty="UNKNOWN"), "numerical": {**row["numerical"], "positions": counts}}

        def pass_of_the_one_undecided_position(condition, other, row):
            """The eight others are vetoed, so the original is the measured one and no position is left to pass."""
            counts = {"planned": 9, "measured": 1, "vetoed": 8, "unknown": 0, "unreached": 0}
            return {**passing(row, certainty="UNKNOWN"), "original": {**row["original"], **undecided},
                    "numerical": {**row["numerical"], "positions": counts}}

        def undecided_original(condition, other, row):
            return {**row, "grid": None, "original": {**row["original"], **undecided}}

        def unnamed_pass(condition, other, row):
            self.assertEqual({p["outcome"] for p in row["grid"]["positions"]}, {"FAIL"})
            return {**row, "outcome": "PASS", "reasons": [], "compensated": {
                **row["compensated"], "outcome": "PASS", "reasons": [], "shift_mm": None, "certainty": "UNKNOWN"}}

        def undecided_failure(condition, other, row):
            row = deepcopy(row)
            position = row["grid"]["positions"][0]
            self.assertEqual((position["state"], row["outcome"]), ("MEASURED", "FAIL"))
            position.update(outcome="UNKNOWN", reasons=["X"])
            return row

        for last in (unnamed_pass, undecided_failure, unmoved_pass, unmoved_pass_undecided,
                     pass_of_the_one_failed_position, pass_of_the_one_undecided_position, undecided_original):
            with self.subTest(last.__name__):
                self.next_root()
                self.assertEqual(self.root.parent, self._base)
                self.assertEqual(self.batch_of_128(last), ([51, 52], "UNKNOWN", ["READING_INVALID"]))

    def test_a_decimal_residual_of_the_original_position_decides_nothing(self):
        """A position is its step. Zero with a rounding residual is still the original position, in both directions."""
        def unmoved_pass(shift):
            def last(condition, other, row):
                self.assertEqual(row["original"]["outcome"], "FAIL")
                return {**row, "outcome": "PASS", "reasons": [], "grid": None, "compensated": {
                    **row["compensated"], "outcome": "PASS", "reasons": [], "shift_mm": shift,
                    "values": {"min_mtf": 0.3}, "best_mtf_bounds": [0.3, 0.3]}}
            return last

        def unresolved(condition, other, row):
            return blank("UNKNOWN", ["NOT_CONVERGED"], condition, unit=True, sample=row["sample"],
                         assembly=row["assembly"], reached=True)

        for i, (last, reason) in enumerate([(unmoved_pass(0.0), "READING_INVALID"),
                                            (unmoved_pass(1e-17), "READING_INVALID"),
                                            (unmoved_pass(-1e-17), "READING_INVALID"), (unresolved, "NOT_CONVERGED")]):
            with self.subTest(i):
                self.next_root()
                self.assertEqual(self.batch_of_128(last), ([51, 52], "UNKNOWN", [reason]))

        condition = self.small()
        good = rehearsal.SyntheticReader({}).unit({}, condition, 0)
        passed = {**good["original"], "outcome": "PASS", "reasons": [],
                  "values": {**good["original"]["values"], "min_mtf": 0.3}}
        rows = []
        for shift in (0.0, 1e-17, -1e-17):  # the one measured position passes and the eight others stay open
            row = {**good, "grid": None, "original": passed, "compensated": {
                **passed, "shift_mm": shift, "certainty": "UNKNOWN", "at_limit": False, "best_mtf_bounds": [0.3, 1.0]},
                "numerical": {**good["numerical"], "positions": {
                    "planned": 9, "measured": 1, "vetoed": 0, "unknown": 8, "unreached": 0}}}
            rows.append(check_reading(row, condition, unit=True))
        self.assertEqual((rows[0]["outcome"], rows[0]["compensated"]["shift_mm"]), ("PASS", 0.0))
        self.assertEqual([wc.canonical_digest(row) for row in rows], [wc.canonical_digest(rows[0])] * 3)

    def test_a_position_is_kept_by_its_step_without_the_residual_of_the_reader(self):
        moving = self.small()
        still = {**moving, "compensation": None}
        reader = rehearsal.SyntheticReader({})
        for condition, unit in ((moving, True), (still, True), (moving, False)):
            exact = reader.unit({}, condition, 0) if unit else reader.nominal({}, condition)
            rough = deepcopy(exact)
            for position in rough["grid"]["positions"]:
                position["shift_mm"] += 1e-13
            if rough.get("compensated"):
                rough["compensated"]["shift_mm"] -= 1e-13
            kept = [check_reading(row, condition, unit=unit) for row in (exact, rough)]
            self.assertEqual(wc.canonical_digest(kept[0]), wc.canonical_digest(kept[1]))
            self.assertNotEqual(rough["grid"], exact["grid"])  # the reader's own reading is not edited
        shifts = [p["shift_mm"] for p in check_reading(reader.unit({}, moving, 0), moving, unit=True)["grid"]["positions"]]
        self.assertEqual(shifts, [-0.12, -0.09, -0.06, -0.03, 0.0, 0.03, 0.06, 0.09, 0.12])
        self.assertEqual((contract.step_of(1e-17, None), contract.step_of(0.001, None)), (0, None))
        twice = deepcopy(reader.unit({}, moving, 0))
        twice["grid"]["positions"][3]["shift_mm"] = 1e-17
        self.assertRaises(contract.ReadingRefused, check_reading, twice, moving, unit=True)

    def test_a_settled_optimum_fits_every_stated_position(self):
        """``compare`` takes the best MTF from it."""
        condition = self.small()
        good = rehearsal.SyntheticReader({}).unit({}, condition, 0)
        moved = good["compensated"]

        def grid(**values):
            made = deepcopy(good["grid"])
            next(p for p in made["positions"] if p["shift_mm"] == 0).update(values)
            return {**good, "grid": made, "original": rehearsal.state(made, made["positions"][4])}

        undecided = {"outcome": "UNKNOWN", "reasons": ["X"]}
        bright = grid(outcome="PASS", reasons=[], mtf=[[0.5, 0.5]] * 17)
        nowhere = {**good, **undecided, "grid": None, "compensated": {
            **moved, **undecided, "values": {}, "shift_mm": None, "certainty": "INFEASIBLE", "at_limit": False,
            "best_mtf_bounds": [None, None]}}
        cases = {"an undecided position": grid(**undecided), "a better one that passes": bright,
                 "an undecided original": {**grid(**undecided), "grid": None},
                 "a better original": {**bright, "grid": None},
                 "nowhere, with an undecided original": {**nowhere, "original": {**good["original"], **undecided}}}
        for name, row in cases.items():
            with self.subTest(name):
                self.assertRaises(contract.ReadingRefused, check_reading, row, condition, unit=True)
                if row["outcome"] == "PASS":  # the pass itself stands when the optimum is called open
                    row = {**row, "compensated": {**moved, "certainty": "UNKNOWN"}}
                    self.assertEqual(check_reading(row, condition, unit=True)["outcome"], "PASS")

    def test_a_consistent_reading_needs_no_grid(self):
        condition = self.small()
        project = {}
        for passed in (0, 1):
            reader = rehearsal.SyntheticReader({wc.canonical_digest(project): Planned(passed=passed)})
            row = {**reader.unit(project, condition, 0), "grid": None}
            self.assertEqual(check_reading(row, condition, unit=True)["outcome"], "PASS" if passed else "FAIL")
            row["original"] = {**row["original"], "outcome": "UNKNOWN", "reasons": ["X"]}
            row["compensated"] = {**row["compensated"], "certainty": "UNKNOWN"}
            if passed:  # another position passes, whatever the original one is
                self.assertEqual(check_reading(row, condition, unit=True)["outcome"], "PASS")
                failed = {"outcome": "FAIL", "reasons": ["TTL"], "values": {}}
                for original, decided in (({}, (2, 7, 0)), ({}, (1, 7, 1)), (failed, (1, 8, 0)), (failed, (1, 1, 7))):
                    with self.subTest(original=original, decided=decided):
                        counts = dict(zip(("measured", "vetoed", "unknown"), decided), planned=9, unreached=0)
                        partly = {**row, "original": {**row["original"], **original},
                                  "numerical": {**row["numerical"], "positions": counts}}
                        self.assertEqual(check_reading(partly, condition, unit=True)["outcome"], "PASS")

    def test_unsettled_units_decide_no_delivery(self):
        """Whatever a reader calls them, grids that disagree or were not compared pass and fail nothing."""
        for converged, passed in ((False, 4), (False, 0), (None, 4), (None, 0)):
            with self.subTest(converged=converged, passed=passed):
                self.next_root()
                folder, (key,), reader = self.queue(
                    {"c": {**two_grids(self.small(count=4)), "min_passes": 2}}, [Planned(passed=passed)])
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

    def test_a_project_that_names_the_study_reaches_no_reader(self):
        (key, project), = rehearsal.submissions(self.root / "in", 1).items()
        reader = rehearsal.SyntheticReader({})
        manifest = rehearsal.manifest({"c": self.small()}, [(key, "c")])
        cases = [
            ("arm", lambda p: p.update(arm="B1")),
            ("submitted_score", lambda p: p.update(submitted_score=0.5)),
            ("ARMName", lambda p: p.update(ARMName="x")),
            ("components[0].sessionId", lambda p: p["components"][0].update(sessionId="x")),
            ("optical_models[0].model.search.lineage", lambda p: p["optical_models"][0]["model"].update(
                search={"lineage": 3})),
            ("components[0].custom_part.description", lambda p: p["components"][0].update(
                custom_part={"custom_part_key": "x", "description": "best of trial 7"})),
            ("components[0].instance_id", lambda p: p["components"][0].update(instance_id="team-b-lamp")),
            ("is_seed", lambda p: p.update(is_seed=True)),
            ("components[0].seed_status", lambda p: p["components"][0].update(seed_status="original")),
            ("optical_models[0].model.seedIndex", lambda p: p["optical_models"][0]["model"].update(seedIndex=3)),
            ("components[0].seed", lambda p: p["components"][0].update(seed=True)),
            ("seed", lambda p: p.update(seed=3)),
        ]
        for i, (field, change) in enumerate(cases):
            for name in (key, "unqueued"):  # an unqueued folder is checked as well
                with self.subTest(field, name=name):
                    bad = deepcopy(project)
                    change(bad)
                    wc.write_json(self.root / "in" / key / "project.json", project)
                    wc.write_json(self.root / "in" / name / "project.json", bad)
                    with patch.object(reader, "identify") as identify:
                        error = self.refused("INPUT_NOT_CLEARED", ie.create, manifest, self.root / "in",
                                             self.root / f"e{i}", reader)
                    self.assertEqual((error.details["field"], error.details["key"]), (field, name))
                    self.assertNotIn("trial 7", str(error))
                    identify.assert_not_called()
                    self.assertFalse((self.root / f"e{i}").exists())

    def test_no_field_of_a_public_case_is_refused(self):
        cases = sorted((ROOT / "cases").glob("*/project.json"))
        self.assertGreater(len(cases), 10)
        for path in cases:
            with self.subTest(path.parent.name):
                clearance.check_cleared(wc.read_json(path), "k")
        for seed in (7, None):  # an extended source and a rough surface draw rays
            clearance.check_cleared({"source_model": {"sampling": {"seed": seed}}}, "k")
        clearance.check_cleared({"components": [{"instance_id": "seed-laser"}]}, "k")

    def test_a_repeated_key_hides_nothing(self):
        (key, _), = rehearsal.submissions(self.root / "in", 1).items()
        path = self.root / "in" / key / "project.json"
        path.write_text('{"note": "trial arm B1", "note": "", ' + path.read_text(encoding="utf-8").lstrip()[1:],
                        encoding="utf-8")
        reader = rehearsal.SyntheticReader({})
        with patch.object(reader, "identify") as identify:
            self.refused("INPUT_INVALID", ie.create, rehearsal.manifest({"c": self.small()}, [(key, "c")]),
                         self.root / "in", self.root / "e", reader)
        identify.assert_not_called()
        self.assertFalse((self.root / "e").exists())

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
            text = f"SECRET-NOTE-{i}" * (i + 1)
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

    def compared(self, plans, change=None, policy=None, conditions=None):
        folder, keys, reader = self.queue(conditions or self.conditions(), plans)
        original = reader.unit

        def unit(project, condition, index):
            row = original(project, condition, index)
            return change(row, condition, index) if change else row

        with patch.object(reader, "unit", unit):
            ie.run(folder, reader, durable=False)
        report = ie.compare(folder, "coarse", "fine", policy)
        return report, report["prescriptions"][keys[0]]

    def sampled(self, change=None, *, fine=None, **sampling):
        """17 directions and 64 pupil samples against another sampling. ``change`` edits unit 5 of the fine side."""
        conditions = {"coarse": self.small(count=8), "fine": fine or rehearsal.condition(
            "wide", "development", 4, count=8, **sampling)}

        def unit(row, condition, index):
            return change(row) if change and index == 5 and condition == conditions["fine"] else row

        self.next_root()
        return self.compared([Planned(passed=4)], unit, conditions=conditions)

    def test_more_field_directions_or_pupil_samples_that_agree(self):
        report, row = self.sampled(fields=37)
        self.assertEqual((report["state"], report["varied"]), ("AGREES", ["FIELDS"]))
        # Nine positions of eight units and the nominal. The added field at 0.95 becomes the worst one.
        self.assertEqual((row["grid"]["positions"], row["grid"]["worst_field_moved"]), (73, 73))
        self.assertAlmostEqual(row["grid"]["largest_mtf_difference"], 0.001)
        report, row = self.sampled(pupil=128)
        self.assertEqual((report["state"], report["varied"], row["grid"]["worst_field_moved"]), ("AGREES", ["PUPIL"], 0))
        report, _ = self.sampled(fine=rehearsal.condition("wide", "development", 8, count=8, fields=37, pupil=128))
        self.assertEqual((report["state"], report["varied"]), ("AGREES", ["FIELDS", "FOCUS", "PUPIL"]))

    def test_one_changed_direction_differs_although_every_minimum_agrees(self):
        def brighter(directions, position):
            i = next(i for i, d in enumerate(directions) if (d["r"], d["azimuth_deg"]) == (0.4, 90))
            position["mtf"][i] = [position["mtf"][i][0] + 0.02, position["mtf"][i][1]]

        def darker(directions, position):
            position["relative_illumination"] = [0.55 if d["r"] == 1 else v for d, v in zip(
                directions, position["relative_illumination"])]

        def dip(directions, position):
            i = next(i for i, d in enumerate(directions) if (d["r"], d["azimuth_deg"]) == (0.95, 90))
            position["mtf"][i] = [max(0, min(map(min, position["mtf"])) - 0.02), position["mtf"][i][1]]

        for kind, sampling in (("field", {"fields": 37}), ("pupil", {"pupil": 128})):
            for name, edit, code in (("a direction that does not limit", brighter, "FIELD_MTF"),
                                     ("illumination alone", darker, "FIELD_RELATIVE_ILLUMINATION")):
                with self.subTest(name, kind=kind):
                    _, row = self.sampled(lambda reading, edit=edit: edited(reading, edit), **sampling)
                    self.assertEqual((row["state"], row["differs"]), ("DIFFERS", [code]))
                    self.assertEqual(row["units"]["within"], 8)  # the best minima alone would agree
        _, row = self.sampled(lambda reading: edited(reading, dip), fields=37)
        self.assertEqual((row["state"], "FIELD_MTF" in row["differs"]), ("DIFFERS", True))

    def test_another_requirement_that_changes_at_one_position_differs(self):
        def dark(directions, position):
            if position["shift_mm"] < 0:
                position.update(outcome="FAIL", reasons=["ILLUMINATION", "MTF"])

        _, row = self.sampled(lambda reading: edited(reading, dark), pupil=128)
        self.assertEqual((row["state"], row["differs"]), ("DIFFERS", ["REQUIREMENTS"]))

    def test_a_threshold_crossed_at_a_common_position_differs(self):
        """0.200 and 0.199 lie within the tolerance and on two sides of the limit, away from the best position."""
        conditions = {"coarse": self.small(count=8), "fine": rehearsal.condition(
            "wide", "development", 4, count=8, fields=37)}
        for item in conditions.values():
            item["profile"]["base_min_mtf"] = 0.2
        _, row = self.compared([Planned(passed=4)], conditions=conditions)
        self.assertEqual((row["state"], row["differs"]), ("DIFFERS", ["REQUIREMENTS"]))
        self.assertEqual((row["units"]["decisions"]["gain"], row["units"]["decisions"]["loss"]), (0, 0))
        self.assertAlmostEqual(row["grid"]["largest_mtf_difference"], 0.001)

    def test_a_crossing_behind_another_failed_requirement_differs(self):
        conditions = {"coarse": self.small(count=8), "fine": rehearsal.condition(
            "wide", "development", 4, count=8, pupil=128)}

        def change(row, condition, index):
            codes = ["ILLUMINATION", "MTF"] if index == 5 and condition == conditions["fine"] else ["ILLUMINATION"]
            return edited(row, lambda _, position: position.update(outcome="FAIL", reasons=codes))

        _, row = self.compared([Planned()], change, conditions=conditions)
        self.assertEqual((row["state"], row["differs"]), ("DIFFERS", ["REQUIREMENTS"]))

    def test_too_little_evidence_on_directions_is_unresolved(self):
        def hide(name):
            return lambda reading: edited(reading, lambda _, position: position.update({name: [
                0.0] * 17 if name == "distortion" else position[name]}))

        def unlit(reading):
            row = deepcopy(reading)
            for position in row["grid"]["positions"]:
                position["relative_illumination"] = None
            return row

        self.assertEqual(self.sampled(hide("distortion"), pupil=128)[1]["state"], "AGREES")  # reported, no limit
        _, row = self.sampled(lambda reading: {**reading, "grid": None}, pupil=128)
        self.assertEqual((row["state"], row["open"]), ("UNRESOLVED", ["GRID_MISSING"]))
        _, row = self.sampled(unlit, pupil=128)
        self.assertEqual((row["state"], row["open"]), ("UNRESOLVED", ["RELATIVE_ILLUMINATION_MISSING"]))
        dense = self.small(count=8)
        dense["profile"] = {**dense["profile"], "pupil_samples": [32, 64]}  # ends at the density of the other side
        _, row = self.sampled(fine=dense)
        self.assertEqual((row["state"], row["open"]), ("UNRESOLVED", ["PUPIL_NOT_AS_STATED"]))

    def test_conditions_that_differ_in_more_than_sampling_never_agree(self):
        base = self.small(count=8)
        cases = {
            "materials": {"materials": {"version": "2026-01-01.1", "sha256": "a" * 64}},
            "profile.chief_nm": {"profile": {**base["profile"], "chief_nm": 550}},
            "compensation.half_stroke_um": {"compensation": {"half_stroke_um": 60, "steps_per_side": 4}},
            "min_passes": {"min_passes": 2},
            "task": {"task": {"id": "wide", "revision": "2"}},
        }
        for name, change in cases.items():
            with self.subTest(name):
                report, row = self.sampled(fine={**rehearsal.condition("wide", "development", 4, count=8), **change})
                self.assertEqual((report["not_comparable"], row["state"]), ([name], "UNRESOLVED"))
                self.assertIn("CONDITIONS_NOT_COMPARABLE", row["open"])
        report, _ = self.sampled(fine=self.small(count=8))
        self.assertEqual((report["varied"], report["state"]), ([], "UNRESOLVED"))

    def test_the_table_of_another_sampling_holds_the_same_draws(self):
        """An error table names the digest of its profile. The draws do not depend on it."""
        fine = rehearsal.condition("wide", "development", 4, count=8, pupil=128)
        fine["batch"]["table"]["profile_sha256"] = "1" * 64
        self.assertEqual(self.sampled(fine=fine)[0]["state"], "AGREES")
        fine["batch"]["table"]["law"] = "another"
        self.assertEqual(self.sampled(fine=fine)[0]["not_comparable"], ["batch"])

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
                return {**row, "outcome": "FAIL", "reasons": ["MTF"], "compensated": state, "grid": None}
            return row

        def drift(row, condition, index):
            if condition["compensation"]["steps_per_side"] == 8 and index < 2:  # 30 of 32 within: below 95%
                values = {**row["compensated"]["values"], "min_mtf": 0.31}
                return {**row, "grid": None, "compensated": {**row["compensated"], "values": values,
                                                             "best_mtf_bounds": [0.31, 0.31]}}
            return row

        _, row = self.compared([Planned(passed=20)], flip)
        self.assertEqual((row["state"], row["differs"], row["units"]["decisions"]["loss"]),
                         ("DIFFERS", ["UNIT_FLIPS"], 1))
        self.next_root()
        _, row = self.compared([Planned(passed=20)], drift)
        self.assertEqual((row["state"], row["differs"], row["units"]["within"]), ("DIFFERS", ["UNIT_MTF"], 30))

    def test_a_shortfall_that_open_units_could_mend_is_not_a_difference(self):
        def drift(row, condition, index):
            if condition["compensation"]["steps_per_side"] == 8 and index == 0:
                values = {**row["compensated"]["values"], "min_mtf": 0.31}
                return {**row, "grid": None, "compensated": {**row["compensated"], "values": values,
                                                             "best_mtf_bounds": [0.31, 0.31]}}
            return row

        _, row = self.compared([Planned(passed=10, unknown=22)], drift)  # 9 of 10 within, but 31 of 32 are possible
        self.assertEqual((row["state"], row["differs"], row["units"]["within"]), ("UNRESOLVED", [], 9))

    def fixed(self, plans, batch=True, causes=("TTL", "TTL")):
        """Two conditions without focus travel, for a check of the sampling itself."""
        conditions = {}
        for name, pupil in (("coarse", 64), ("fine", 128)):
            condition = {**rehearsal.condition("wide", "development", 4, count=20, pupil=pupil), "compensation": None}
            conditions[name] = condition if batch else {**condition, "batch": None, "min_passes": None}

        class Fixed(rehearsal.SyntheticReader):
            def unit(self, project, condition, index):
                row = super().unit(project, condition, index)
                if index == 0:
                    cause = causes[condition["profile"]["pupil_samples"] == [128]]
                    return blank("PHYSICAL_VETO", [cause], condition, unit=True, sample=row["sample"],
                                 assembly=row["assembly"])
                return row

        projects = rehearsal.submissions(self.root / "in", 1)
        key, = projects
        reader = Fixed({wc.canonical_digest(projects[key]): plans})
        ie.create(rehearsal.manifest(conditions, [(key, name) for name in conditions]), self.root / "in",
                  self.root / "e", reader)
        ie.run(self.root / "e", reader, durable=False)
        return ie.compare(self.root / "e", "coarse", "fine")["prescriptions"][key]

    def test_a_usable_position_on_one_side_only_is_no_agreement(self):
        """Coarse steps can miss a narrow window between two requirements. Both sides fail, for different reasons."""
        def narrow(finer):
            def change(row, condition, index):
                fine = condition["compensation"]["steps_per_side"] == 8
                if index == 0 or fine and finer == "KNOWN":
                    return row
                if fine and finer == "UNKNOWN":
                    return blank("UNKNOWN", ["X"], condition, unit=True, sample=row["sample"], assembly=row["assembly"])
                return blank("PHYSICAL_VETO", ["TTL"], condition, unit=True, sample=row["sample"],
                             assembly=row["assembly"])
            return change

        cases = {"KNOWN": ("DIFFERS", ["UNIT_FEASIBILITY"], (0, 31, 0)), "UNKNOWN": ("UNRESOLVED", [], (0, 0, 31)),
                 "INFEASIBLE": ("AGREES", [], (31, 0, 0))}
        for finer, (state, differs, counts) in cases.items():
            with self.subTest(finer):
                self.next_root()
                _, row = self.compared([Planned(passed=1)], narrow(finer))
                units = row["units"]
                self.assertEqual((row["state"], row["differs"], units["comparable"]), (state, differs, 1))
                self.assertEqual((units["infeasible"], units["infeasible_on_one_side"], units["unresolved"]), counts)
        self.next_root()
        _, row = self.compared([Planned(passed=1)], narrow("KNOWN"), {"max_flips": 31})
        self.assertEqual(row["state"], "AGREES")  # only when the evaluator says so
        self.refused("BAD_ARGUMENT", ie.compare, self.root / "evaluation", "coarse", "fine", [])

    def test_a_field_check_needs_other_directions_and_common_ones(self):
        base = self.small(count=8)
        turned = {**base, "profile": {**base["profile"], "azimuths_deg": [90, 0, 180, 270]}}
        report, _ = self.sampled(fine=turned)
        self.assertEqual((report["state"], report["not_comparable"]), ("UNRESOLVED", ["profile.azimuths_deg"]))
        apart = {**base, "profile": {**base["profile"], "field_radii": [0.41, 0.99]}}
        conditions = {"coarse": {**base, "profile": {**base["profile"], "field_radii": [0.4, 1]}}, "fine": apart}
        self.next_root()
        _, row = self.compared([Planned(passed=4)], conditions=conditions)
        self.assertEqual((row["state"], "NO_COMMON_DIRECTION" in row["open"]), ("UNRESOLVED", True))

    def test_a_veto_on_both_sides_is_settled_without_travel(self):
        row = self.fixed(Planned(passed=20))
        self.assertEqual((row["state"], row["units"]["infeasible"], row["units"]["comparable"]), ("AGREES", 1, 19))
        self.next_root()
        row = self.fixed(Planned(passed=20), causes=("TTL", "OBSTRUCTED"))
        self.assertEqual((row["state"], row["differs"], row["units"]["infeasible"]), ("DIFFERS", ["VETO_CAUSES"], 1))

    def test_vetoes_agree_only_for_the_same_causes_at_the_shared_positions(self):
        def veto(row, condition, codes=("TTL",), grid=None):
            made = blank("PHYSICAL_VETO", sorted(set(codes)), condition, unit=True, sample=row["sample"],
                         assembly=row["assembly"])
            if grid is None:
                return made
            made["grid"] = deepcopy(row["grid"])
            for p in made["grid"]["positions"]:
                p.update({k: None for k in ("pupil_samples", "mtf", "relative_illumination", "distortion")},
                         state="VETOED", outcome="FAIL", reasons=[grid(p["shift_mm"])])
            return made

        def near(shift):
            return "TTL" if shift > 0 else "OBSTRUCTED"

        def mirrored(shift):
            return "TTL" if shift < 0 else "OBSTRUCTED"

        def untold(row, condition):
            """No usable position, although one was measured, and no word about which position failed why."""
            state = {"outcome": "FAIL", "reasons": ["OBSTRUCTED", "TTL"]}
            return {**row, **state, "grid": None, "original": {**row["original"], **state}, "compensated": {
                **row["compensated"], **state, "values": {}, "shift_mm": None, "certainty": "INFEASIBLE",
                "at_limit": False, "best_mtf_bounds": [None, None]}}

        both = ("OBSTRUCTED", "TTL")
        cases = {
            "the same causes": (lambda r, c: veto(r, c, both, near), "AGREES", [], []),
            "the same codes elsewhere": (lambda r, c: veto(r, c, both, mirrored), "DIFFERS", ["VETO_CAUSES"], []),
            "one cause for all positions": (lambda r, c: veto(r, c), "DIFFERS", ["VETO_CAUSES"], []),
            "no cause by position": (untold, "UNRESOLVED", [], ["VETO_CAUSE_MISSING"]),
        }
        for name, (fine, state, differs, open_) in cases.items():
            def change(row, condition, index, fine=fine):
                if index == 0:
                    return row
                steps = condition["compensation"]["steps_per_side"]
                return fine(row, condition) if steps == 8 else veto(row, condition, both, near)

            with self.subTest(name):
                self.next_root()
                _, row = self.compared([Planned(passed=1)], change)
                self.assertEqual((row["state"], row["differs"], row["open"]), (state, differs, open_))
                self.assertEqual((row["units"]["infeasible"], row["units"]["comparable"]), (31, 1))

    def nominal_pair(self, fine):
        """Two conditions without a batch whose nominal readings are the rehearsed one and ``fine`` of it."""
        original = rehearsal.SyntheticReader.nominal

        def nominal(reader, project, condition):
            row = original(reader, project, condition)
            return fine(row) if condition["profile"]["pupil_samples"] == [128] else row

        with patch.object(rehearsal.SyntheticReader, "nominal", nominal):
            return self.fixed(Planned(), batch=False)

    def test_only_settled_nominal_readings_make_a_difference(self):
        def low(directions, position):
            position["mtf"][16] = [0.1, 0.1]

        def lowered(row):
            return {**edited(row, low), "outcome": "PASS"}

        self.assertEqual(self.nominal_pair(lowered)["differs"], ["FIELD_MTF", "NOMINAL_MIN_MTF"])
        open_ = {"outcome": "UNKNOWN", "reasons": ["X"]}
        for levels in ([], [64, 128]):
            self.next_root()

            def fine(row, levels=levels):
                counts = {"planned": 1, "measured": 0, "vetoed": 0, "unknown": 1, "unreached": 0}
                values = {**row["original"]["values"], "min_mtf": 0.1}
                return {**row, **open_, "target": "UNKNOWN", "status": "UNKNOWN", "grid": None,
                        "original": {**row["original"], **open_, "values": values},
                        "numerical": {"converged": False if levels else None, "pupil_samples": levels, "positions": counts}}

            row = self.nominal_pair(fine)
            self.assertEqual((row["state"], row["differs"]), ("UNRESOLVED", []))

    def test_nominal_designs_vetoed_for_different_causes_differ(self):
        """Both fail. That alone is no agreement."""
        for cause, differs in (("REHEARSED", []), ("TTL", ["VETO_CAUSES"])):
            self.next_root()
            original = rehearsal.SyntheticReader.nominal

            def nominal(reader, project, condition, cause=cause, original=original):
                fine = condition["profile"]["pupil_samples"] == [128]
                row = original(reader, project, condition)
                return blank("PHYSICAL_VETO", [cause if fine else "REHEARSED"], condition, unit=False,
                             assembly=row["assembly"])

            with patch.object(rehearsal.SyntheticReader, "nominal", nominal):
                self.assertEqual(self.fixed(Planned(), batch=False)["differs"], differs)

    def test_a_missing_nominal_value_prevents_agreement(self):
        def dark(row):
            row = deepcopy(row)
            row["original"]["values"] = {"min_mtf": row["original"]["values"]["min_mtf"]}
            row["grid"]["positions"][0]["relative_illumination"] = None
            return row

        row = self.nominal_pair(dark)
        self.assertEqual((row["state"], row["open"]), ("UNRESOLVED", [
            "NOMINAL_UNRESOLVED", "RELATIVE_ILLUMINATION_MISSING"]))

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
        self.next_root()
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


class Silent:
    """An object that measures and does not state its settings."""


def example_reader(producer, **_options):
    return rehearsal.SyntheticReader({})


if __name__ == "__main__":
    unittest.main()
