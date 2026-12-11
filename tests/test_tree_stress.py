"""Design-tree stress (#137 acceptance): 8 processes x ``OS_OPTICS_KIT_TREE_STRESS_COMMITS`` (default 300) operations.

Each worker process uses the Python API in-process (one Engine import per process) and mixes, in turn:

* a sibling commit on its own branch ``w<k>`` from the shared baseline (explicit parent, no expectation);
* a compare-and-swap commit on the shared branch ``shared``: parent and ``expect_head`` = the head it just read;
* a compare-and-swap ``set_ref("shared", <its latest node>, expect=<the head it just read>)``.

A ninth process runs ``gc(grace_s=0)`` in a loop meanwhile. Afterwards every ref resolves to a valid node whose
closure (node files, objects, artifacts, parents) exists and verifies, event seqs are gap-free, the number of
``commit`` + ``ref`` events equals the ref changes the workers report, and stale requests were refused with
``REF_CHANGED`` (counted, > 0). Workers are separate interpreters started from a script file (no fork assumption),
so the test runs the same way on Windows. The wall time is printed on stderr.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

from tests import tree_fixtures as tf
from tests.workflow_fixtures import requires_engine

try:
    from os_optics_kit import tree
    IMPORT_ERROR = None
except ImportError as exc:  # the implementation lane has not landed yet
    tree = None
    IMPORT_ERROR = f"os_optics_kit.tree is not importable: {exc}"

requires_tree = unittest.skipIf(IMPORT_ERROR is not None, IMPORT_ERROR or "")

WORKERS = 8
COMMITS = int(os.environ.get("OS_OPTICS_KIT_TREE_STRESS_COMMITS", "300"))

WORKER = r"""import json, sys, time, traceback
from pathlib import Path
from os_optics_kit import tree
from os_optics_kit import workflow_common as wc

workspace, worker, count, baseline, inputs = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], Path(sys.argv[5])
template = json.loads((inputs / "template.json").read_text(encoding="utf-8"))
own = f"w{worker}"
stats = {"worker": worker, "ref_changes": 0, "stale": 0, "vanished": 0, "noop": 0, "errors": [],
         "kinds": {"own": 0, "cas_commit": 0, "cas_ref": 0}}
latest = None
(inputs / f"ready-{worker}").write_text("1")
while not (inputs / "go").exists():
    time.sleep(0.01)


def shared_head():
    try:
        return tree.resolve("shared", workspace=workspace)
    except wc.WorkflowError as exc:
        if exc.code == "REF_NOT_FOUND":
            return None
        raise


for i in range(count):
    template["observations"][0]["aperture"]["radius_mm"] = round(1.0 + 0.5 * worker + 0.001 * i, 6)
    path = inputs / f"w{worker}.json"
    path.write_text(json.dumps(template), encoding="utf-8")
    kind = ("own", "cas_commit", "cas_ref")[i % 3]
    if kind == "cas_ref" and latest is None:
        kind = "own"
    try:
        if kind == "own":
            result = tree.commit(str(path), branch=own, parents=[baseline], message=f"{own} {i}", workspace=workspace)
            latest = result["node_id"]
            stats["ref_changes"] += bool(result["ref_updated"])
        elif kind == "cas_commit":
            head = shared_head()
            result = tree.commit(str(path), branch="shared", parents=[head] if head else [],
                                 expect_head=head or "none", message=f"{own} cas {i}", workspace=workspace)
            stats["ref_changes"] += bool(result["ref_updated"])
        else:
            head = shared_head()
            tree.set_ref("shared", latest, expect=head or "none", workspace=workspace)
            if head == latest:
                stats["noop"] += 1
            else:
                stats["ref_changes"] += 1
        stats["kinds"][kind] += 1
    except wc.WorkflowError as exc:
        if exc.code == "REF_CHANGED":
            stats["stale"] += 1
        elif kind != "own" and exc.code in ("NODE_NOT_FOUND", "REF_NOT_FOUND"):
            stats["vanished"] += 1  # the head read a moment ago was moved away and collected (grace 0): refused
        else:
            stats["errors"].append({"i": i, "kind": kind, **exc.as_dict()})
    except Exception as exc:  # noqa: BLE001 - every other failure is a finding
        stats["errors"].append({"i": i, "kind": kind, "exception": repr(exc),
                                "where": traceback.format_exc().splitlines()[-6:]})
print(json.dumps(stats))
"""

COLLECTOR = r"""import json, sys, time
from pathlib import Path
from os_optics_kit import tree

workspace, stop = sys.argv[1], Path(sys.argv[2])
runs, removed, errors = 0, 0, []
while not stop.exists():
    try:
        result = tree.gc(grace_s=0, workspace=workspace)
        runs += 1
        removed += sum(result["removed"].values())
    except Exception as exc:  # noqa: BLE001
        errors.append(repr(exc))
    time.sleep(0.25)
print(json.dumps({"runs": runs, "removed": removed, "errors": errors}))
"""


def _script(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


@requires_engine
@requires_tree
class StressTests(unittest.TestCase):
    def test_mixed_commits_and_ref_updates_with_concurrent_gc(self):
        started = time.monotonic()
        with tf.Scratch() as tmp:
            ws, inputs = tmp / "ws", tmp / "inputs"
            ws.mkdir()
            inputs.mkdir()
            template = tf.radius_project(0.5)
            tf.write_json(inputs / "template.json", template)
            baseline = tree.commit(str(tf.write_json(inputs / "baseline.json", template)), message="baseline",
                                   workspace=ws)["node_id"]
            tree.set_ref("shared", baseline, expect="none", workspace=ws)
            setup_events = len(tf.ref_events(tf.raw_events(ws)))
            self.assertEqual(setup_events, 2)
            worker_script = _script(tmp, "worker.py", WORKER)
            collector_script = _script(tmp, "collector.py", COLLECTOR)
            env = tf.child_env()
            procs = [subprocess.Popen([sys.executable, str(worker_script), str(ws), str(k), str(COMMITS), baseline,
                                       str(inputs)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                      env=env, cwd=str(tf.ROOT), stdin=subprocess.DEVNULL)
                     for k in range(WORKERS)]
            deadline = time.monotonic() + 120
            while not all((inputs / f"ready-{k}").exists() for k in range(WORKERS)):
                self.assertTrue(all(p.poll() is None for p in procs), "a worker died while starting")
                self.assertLess(time.monotonic(), deadline, "workers did not start")
                time.sleep(0.05)
            stop = tmp / "stop-gc"
            collector = subprocess.Popen([sys.executable, str(collector_script), str(ws), str(stop)],
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                                         cwd=str(tf.ROOT), stdin=subprocess.DEVNULL)
            work_started = time.monotonic()
            (inputs / "go").write_text("1")
            stats = []
            try:
                for proc in procs:
                    out, err = proc.communicate(timeout=900)
                    self.assertEqual(proc.returncode, 0, err[-4000:])
                    stats.append(json.loads(out.strip().splitlines()[-1]))
            finally:
                stop.write_text("1")
                gc_out, gc_err = collector.communicate(timeout=300)
                for proc in procs:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
            work_s = time.monotonic() - work_started
            self.assertEqual(collector.returncode, 0, gc_err[-4000:])
            gc_stats = json.loads(gc_out.strip().splitlines()[-1])

            errors = [e for s in stats for e in s["errors"]]
            sys.stderr.write(f"\ndesign-tree stress run: {COMMITS} operations x {WORKERS} workers in {work_s:.1f} s "
                             f"(wall {time.monotonic() - started:.1f} s), {len(errors)} failed operations, "
                             f"{sum(s['stale'] for s in stats)} REF_CHANGED, gc runs {gc_stats['runs']}\n")
            self.assertEqual(errors, [], f"{len(errors)} unexpected refusals or failures, first: {errors[:3]}")
            self.assertEqual(gc_stats["errors"], [])
            self.assertGreater(gc_stats["runs"], 0)

            events = tf.check_consistent(ws)  # refs' closures exist and match their sha256; seqs gap-free
            refs = tf.branches(ws)
            self.assertEqual(sorted(refs), sorted(["main", "shared", *(f"w{k}" for k in range(WORKERS))]))
            for branch, node_id in refs.items():
                self.assertEqual(tree.resolve(branch, workspace=ws), node_id)
                verification = tree.show(branch, workspace=ws)["verification"]
                self.assertIs(verification["ok"], True, (branch, verification))
            reported = sum(s["ref_changes"] for s in stats)
            self.assertEqual(len(tf.ref_events(events)), setup_events + reported,
                             "commit + ref events == the ref changes the workers saw succeed")
            self.assertEqual([e["seq"] for e in tree.read_events(workspace=ws)], list(range(1, len(events) + 1)))
            stale = sum(s["stale"] for s in stats)
            self.assertGreater(stale, 0, "concurrent compare-and-swap requests must meet REF_CHANGED")
            own = [e for e in events if e["type"] == "commit" and e["branch"].startswith("w")]
            self.assertEqual(len(own), sum(s["kinds"]["own"] for s in stats))
            self.assertFalse((tf.store_dir(ws) / "tmp" / "intent.json").exists())
            summary = {"workers": WORKERS, "operations_per_worker": COMMITS, "ref_changes": reported,
                       "ref_changed": stale, "vanished": sum(s["vanished"] for s in stats),
                       "noop": sum(s["noop"] for s in stats), "events": len(events), "gc": gc_stats,
                       "work_s": round(work_s, 1), "wall_s": round(time.monotonic() - started, 1)}
            sys.stderr.write(f"\ndesign-tree stress: {json.dumps(summary)}\n")


if __name__ == "__main__":
    unittest.main()
