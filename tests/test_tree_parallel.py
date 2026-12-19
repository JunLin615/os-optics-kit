"""Parallel writers of one requirement (plan P5.8, P3.7): many worker processes commit at once to different
solutions, to the same solution, and to solutions they all try to give the same name.

``OS_OPTICS_KIT_TREE_PARALLEL_WORKERS`` (default 8) worker processes start together. Each, through the Python API
in its own interpreter (one Engine import per process, started from a script file: no fork assumption, the same on
Windows):

* commits to the solution ``race``, which is registered and has no node yet (all race for its branch: a worker
  whose first commit finds the branch taken since it read it gets ``race-2``, ``race-3``, ...; one that reads it
  after the first commit continues it), and commits once more to the name it got;
* starts a solution it asks to call ``lane`` (``solution_start``: all ask for the same name) and commits
  ``OS_OPTICS_KIT_TREE_PARALLEL_COMMITS`` (default 6) nodes to the name it got, then marks the last one a delivery
  and records a status or a title of its solution;
* commits ``COMMITS // 2`` nodes to the one solution ``shared`` that all workers write, continuing the head it read
  and retrying when another worker moved it first (``REF_CHANGED``: the only refusal a worker may meet).

Afterwards: no worker met another refusal or failure; the ``lane`` names are all different, one per worker, and
each holds exactly its worker's nodes, in a line, labelled 1..n; every ``race`` solution is one line holding exactly
the nodes committed to it; ``shared`` is one line holding every worker's commits (no commit was lost or overwrote
another); the journal is gap-free, the provenance has one record per commit, the marks one
line per mark; ``node verify`` and ``node status`` agree. A second test starts the workers in a workspace that has no
requirement yet: exactly one is created. The measured numbers go to stderr.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import unittest

from tests import tree_fixtures as tf
from tests.workflow_fixtures import requires_engine

from os_optics_kit import design_scope as ds, requirement_tool, tree
from os_optics_kit.tree import solutions as sol, store as st

WORKERS = int(os.environ.get("OS_OPTICS_KIT_TREE_PARALLEL_WORKERS", "8"))
COMMITS = int(os.environ.get("OS_OPTICS_KIT_TREE_PARALLEL_COMMITS", "6"))

WORKER = r"""import json, sys, time, traceback
from pathlib import Path
from os_optics_kit import tree
from os_optics_kit import workflow_common as wc
from os_optics_kit.tree import api

workspace, requirement, worker, count, mode = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
inputs = Path(sys.argv[6])
where = {"workspace": workspace}
if requirement != "-":
    where["requirement"] = requirement
template = json.loads((inputs / "template.json").read_text(encoding="utf-8"))
stats = {"worker": worker, "commits": 0, "refusals": {}, "errors": [], "lane": None, "race": None, "renamed": [],
         "created": [], "requirements": [], "lane_nodes": [], "race_nodes": [], "shared_nodes": [], "seconds": []}
serial = [0]


def project() -> str:
    serial[0] += 1
    template["observations"][0]["aperture"]["radius_mm"] = round(1.0 + worker + 0.001 * serial[0], 6)
    path = inputs / f"w{worker}.json"
    path.write_text(json.dumps(template), encoding="utf-8")
    return str(path)


def commit(retry=False, **kwargs):
    path = project()
    for _attempt in range(1000):
        started = time.perf_counter()
        try:
            done = tree.commit(path, message=f"w{worker} {serial[0]}", **where, **kwargs)
        except wc.WorkflowError as exc:
            stats["refusals"][exc.code] = stats["refusals"].get(exc.code, 0) + 1
            if retry and exc.code == "REF_CHANGED":
                continue
            raise
        stats["seconds"].append(round(time.perf_counter() - started, 4))
        stats["commits"] += 1
        stats["requirements"].append(done["requirement"])
        if done.get("renamed_from"):
            stats["renamed"].append([done["renamed_from"], done["solution"]])
        if done.get("requirement_created"):
            stats["created"].append(done["requirement_created"]["id"])
        return done
    raise RuntimeError("a commit to the shared solution did not get through in 1000 tries")


from os_optics_kit.tree import nodes
nodes.load_project_file(project())  # the Engine is loaded before the start, so the workers really start together
nodes.engine_block()
serial[0] = 0
(inputs / f"ready-{worker}").write_text("1")
while not (inputs / "go").exists():
    time.sleep(0.002)
try:
    if mode == "fresh":
        done = commit(branch=f"f{worker}", parents=[])
        stats["lane"] = done["solution"]
        stats["lane_nodes"].append(done["node_id"])
    else:
        first = commit(retry=True, branch="race")
        stats["race"] = first["solution"]
        second = commit(retry=True, branch=stats["race"])
        stats["race_nodes"] = [[first["solution"], first["node_id"]], [second["solution"], second["node_id"]]]
        stats["lane"] = tree.solution_start("lane", title=f"worker {worker}", **where)["solution"]
        for _ in range(count):
            stats["lane_nodes"].append(commit(branch=stats["lane"])["node_id"])
        for _ in range(count // 2):
            stats["shared_nodes"].append(commit(retry=True, branch="shared")["node_id"])
        api.mark(stats["lane_nodes"][-1], "delivery", message=f"w{worker} delivered", **where)
        if worker % 2:
            tree.solution_status(stats["lane"], "abandoned", reason="odd worker", **where)
        else:
            tree.solution_title(stats["lane"], f"lane of worker {worker}", **where)
except Exception as exc:  # noqa: BLE001 - every failure is a finding
    stats["errors"].append({"exception": repr(exc), "where": traceback.format_exc().splitlines()[-6:]})
print(json.dumps(stats))
"""


def _chain(store: st.TreeStore, head: str) -> list[str]:
    """The first-parent chain from ``head`` to its root, newest first."""
    out = []
    node_id: str | None = head
    while node_id is not None:
        out.append(node_id)
        parents = store.read_node(node_id)["identity"]["parents"]
        node_id = parents[0] if parents else None
    return out


@requires_engine
class ParallelWriterTests(unittest.TestCase):
    def setUp(self):
        self._scratch = tf.Scratch(prefix="kit-tree-parallel-")
        self.tmp = self._scratch.__enter__()
        self.addCleanup(self._scratch.__exit__, None, None, None)
        saved = {name: os.environ.get(name) for name in (*ds.BINDING_ENVS, "SOURCE_DATE_EPOCH", tf.CRASH_ENV)}
        self.addCleanup(lambda: [os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)
                                 for n, v in saved.items()])
        for name in saved:
            os.environ.pop(name, None)
        self.ws, self.inputs = self.tmp / "ws", self.tmp / "inputs"
        self.ws.mkdir()
        self.inputs.mkdir()
        tf.write_json(self.inputs / "template.json", tf.radius_project(0.5))
        self.script = self.tmp / "worker.py"
        self.script.write_text(WORKER, encoding="utf-8")

    def run_workers(self, requirement: str, mode: str) -> tuple[list[dict], float]:
        # one numeric thread a worker: the test is about the tree's writers, and a BLAS thread pool per process
        # reserves memory a busy machine may not have
        env = tf.child_env({**{name: None for name in ds.BINDING_ENVS}, "OPENBLAS_NUM_THREADS": "1",
                            "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"})
        procs = [subprocess.Popen([sys.executable, str(self.script), str(self.ws), requirement, str(k), str(COMMITS),
                                   mode, str(self.inputs)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=env, cwd=str(tf.ROOT), stdin=subprocess.DEVNULL)
                 for k in range(WORKERS)]
        try:
            deadline = time.monotonic() + 180
            while not all((self.inputs / f"ready-{k}").exists() for k in range(WORKERS)):
                self.assertTrue(all(p.poll() is None for p in procs), "a worker died while starting")
                self.assertLess(time.monotonic(), deadline, "workers did not start")
                time.sleep(0.05)
            started = time.monotonic()
            (self.inputs / "go").write_text("1")
            stats = []
            for proc in procs:
                out, err = proc.communicate(timeout=900)
                self.assertEqual(proc.returncode, 0, err[-4000:])
                stats.append(json.loads(out.strip().splitlines()[-1]))
            return stats, time.monotonic() - started
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def test_many_workers_on_their_own_solutions_one_shared_solution_and_one_contested_name(self):
        design = requirement_tool.new("Parallel writers", statement="P5.8", workspace=self.ws)["requirement"]["id"]
        base = tree.commit(str(tf.write_json(self.inputs / "base.json", tf.radius_project(0.4))), workspace=self.ws,
                           branch="shared", message="baseline")["node_id"]
        self.assertEqual(tree.solution_start("race", workspace=self.ws)["solution"], "race")
        stats, work_s = self.run_workers(design, "work")
        errors = [e for s in stats for e in s["errors"]]
        self.assertEqual(errors, [], f"{len(errors)} failures, first: {errors[:2]}")
        refusals: dict[str, int] = {}
        for s in stats:
            for code, n in s["refusals"].items():
                refusals[code] = refusals.get(code, 0) + n
        self.assertEqual(sorted(set(refusals) - {"REF_CHANGED"}), [], "REF_CHANGED on the shared solution is the "
                         f"only refusal a worker may meet: {refusals}")
        store = st.open_tree(self.ws, requirement=design)

        # 'solution start': one name each, though all asked for the same one; nobody was refused
        lanes = [s["lane"] for s in stats]
        self.assertEqual(sorted(lanes), sorted(["lane", *(f"lane-{n}" for n in range(2, WORKERS + 1))]))
        # the first commits of 'race': whoever found the branch taken since it read it got a name of its own
        renamed = [pair for s in stats for pair in s["renamed"]]
        self.assertEqual({pair[0] for pair in renamed}, {"race"} if renamed else set())
        self.assertEqual(sorted(pair[1] for pair in renamed), sorted(f"race-{n}" for n in range(2, len(renamed) + 2)),
                         "the renamed solutions are all different")
        race_nodes: dict[str, list[str]] = {}
        for s in stats:
            for name, node_id in s["race_nodes"]:
                race_nodes.setdefault(name, []).append(node_id)
        races = sorted(race_nodes)
        self.assertEqual(races, sorted(["race", *(pair[1] for pair in renamed)]))
        self.assertTrue(all(re.fullmatch(r"race(-[0-9]+)?", name) for name in races), races)
        records = sol.read_solutions(store)
        self.assertEqual(sorted(records), sorted(["shared", *lanes, *races]))
        self.assertEqual({records[name]["origin"] for name in lanes}, {"start"})
        self.assertEqual({name: records[name]["origin"] for name in races},
                         {name: "start" if name == "race" else "commit" for name in races})

        # every solution is one line holding exactly the nodes committed to it, labelled 1..n
        found = sol.lines(store)
        labels = sol.node_labels(store)
        refs = store.branches()
        for s in stats:
            name, nodes = s["lane"], s["lane_nodes"]
            self.assertEqual(found.nodes[name], nodes, name)
            self.assertEqual(_chain(store, refs[name]), nodes[::-1], f"{name} is one line, root first committed")
            self.assertEqual([labels[n]["label"] for n in nodes],
                             [f"{name}{sol.LABEL_SEPARATOR}{i}" for i in range(1, len(nodes) + 1)])
        self.assertEqual(sum(len(nodes) for nodes in race_nodes.values()), 2 * WORKERS)
        for name, nodes in race_nodes.items():
            chain = _chain(store, refs[name])
            self.assertEqual(sorted(chain), sorted(nodes), f"{name}: no commit lost, none overwrote another")
            self.assertEqual(found.nodes[name], chain[::-1], name)
        shared = [node for s in stats for node in s["shared_nodes"]]
        self.assertEqual(len(shared), WORKERS * (COMMITS // 2))
        chain = _chain(store, refs["shared"])
        self.assertEqual(sorted(chain), sorted([base, *shared]), "every commit to the shared solution is on its one "
                         "line: none was lost, none overwrote another")
        self.assertEqual(found.nodes["shared"], chain[::-1])

        # the journal, the provenance and the marks hold exactly what happened
        commits = sum(s["commits"] for s in stats) + 1
        self.assertEqual(commits, 1 + WORKERS * (COMMITS + 2 + COMMITS // 2))
        solutions = 1 + WORKERS + len(races)
        events = sol.read_journal(store)
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)), "gap-free")
        self.assertEqual(sum(1 for e in events if e["type"] == "commit"), commits)
        self.assertEqual(sum(len(r) for r in store.read_provenance().values()), commits)
        # a refused attempt had published its node before it took the lock: stored, on no line, gc's to remove
        refused = refusals.get("REF_CHANGED", 0)
        self.assertEqual(len(store.node_ids()), commits + refused)
        self.assertFalse(store.intent_path.exists())
        marks = sol.read_marks(store)
        self.assertEqual(marks.count, 2 * WORKERS, "a delivery mark and a status or title per worker")
        self.assertEqual(sorted(marks.marked_nodes()), sorted(s["lane_nodes"][-1] for s in stats))
        for s in stats:
            self.assertEqual((marks.status(s["lane"]), marks.title(s["lane"])),
                             ("abandoned", None) if s["worker"] % 2 else ("active", f"lane of worker {s['worker']}"))

        verified = tree.verify(workspace=self.ws, requirement=design, failures_only=True)
        self.assertEqual((verified["ok"], verified["checked"], verified["nodes"]), (True, commits + refused, []),
                         verified)
        document = tree.status(workspace=self.ws, requirement=design)
        self.assertEqual((document["counts"]["nodes"], document["counts"]["solutions"], document["unassigned"]),
                         (commits + refused, solutions, {"nodes": refused}))
        self.assertEqual((document["counts"]["milestones"], sum(s["nodes"] for s in document["solutions"])),
                         (commits, commits))
        tf.age(store.root / "nodes", 0)  # (the folder itself; its files are aged below)
        for path in (store.root / "nodes").iterdir():
            tf.age(path, 7200.0)
        self.assertEqual(tree.gc(grace_s=3600.0, workspace=self.ws, requirement=design)["removed"]["nodes"], refused)
        self.assertEqual(tree.status(workspace=self.ws, requirement=design)["unassigned"], {"nodes": 0})
        self.assertIs(tree.verify(workspace=self.ws, requirement=design, engine=False)["ok"], True)
        self.assertEqual(ds.read_current(self.ws)["requirement"], design)
        self.assertIn(ds.read_current(self.ws)["solution"], lanes, "the last 'solution start' is the current one")
        seconds = sorted(t for s in stats for t in s["seconds"])
        summary = {"workers": WORKERS, "commits": commits - 1, "work_s": round(work_s, 1),
                   "commits_per_s": round((commits - 1) / work_s, 1), "refusals": refusals,
                   "commit_s": {"median": seconds[len(seconds) // 2], "p95": seconds[int(len(seconds) * 0.95)],
                                "max": seconds[-1]},
                   "solutions": solutions, "renamed_first_commits": len(renamed)}
        sys.stderr.write(f"\ndesign-tree parallel writers: {json.dumps(summary)}\n")

    def test_first_commits_at_once_start_one_requirement(self):
        stats, work_s = self.run_workers("-", "fresh")
        errors = [e for s in stats for e in s["errors"]]
        self.assertEqual(errors, [], errors[:2])
        self.assertEqual([s["refusals"] for s in stats], [{}] * WORKERS)
        designs = ds.list_designs(self.ws)
        self.assertEqual(len(designs), 1, "one requirement, however many first commits came at once")
        design = designs[0]["id"]
        self.assertEqual({r for s in stats for r in s["requirements"]}, {design})
        self.assertEqual(sum(len(s["created"]) for s in stats), 1, "exactly one commit says it started it")
        self.assertEqual(ds.read_current(self.ws)["requirement"], design)
        store = st.open_tree(self.ws)
        self.assertEqual(sorted(store.branches()), sorted(f"f{k}" for k in range(WORKERS)))
        head_branch, head_node = store.head()
        self.assertIn(head_branch, store.branches(), "HEAD names an existing solution")
        self.assertEqual(ds.read_current(self.ws)["solution"], head_branch,
                         "the current solution is the one HEAD names")
        self.assertIsNotNone(head_node)
        self.assertFalse((self.ws / ".os-optics" / "VERSION").exists())
        self.assertIs(tree.verify(workspace=self.ws)["ok"], True)
        sys.stderr.write(f"\ndesign-tree parallel first commits: {json.dumps({'workers': WORKERS, 'work_s': round(work_s, 1)})}\n")


if __name__ == "__main__":
    unittest.main()
