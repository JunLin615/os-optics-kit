"""Measure what a design tree costs when every finished run is a node: bytes per node and the time of a commit, in
a workspace of a few thousand nodes built here. Checks that identical evidence is stored once.

    python scripts/tree_storage_check.py                       # 3000 nodes, in a temporary folder (removed)
    python scripts/tree_storage_check.py --nodes 500 --real-runs 3
    python scripts/tree_storage_check.py --nodes 3000 --out DIR --keep --json

What it builds: one requirement with ``--solutions`` solutions (default 3); ``--nodes`` commits spread over them, one
after another, each as the Kit commits a finished run by itself (``tree.commit(..., auto=True, kind="run")``): a
Project that differs from its parent's in one number (so every node has its own Project object), a metrics file of
its own (three values) and the same evidence files for every node (``--evidence-bytes`` in all, default 76 000: the
size of one real run's result). No Engine run is made for these nodes; the Engine only reads each Project, as every
commit does. ``--real-runs N`` (default 0) then adds N nodes of real Engine runs of the same Project with one number
changed, each with its own evidence, to show what a real node weighs.

What it reports (text, or one JSON document with ``--json``):

* the tree's size on disk, per node and by folder (``nodes/``, ``objects/``, ``artifacts/``, the journal,
  ``provenance.jsonl``, ``solutions/``, ``marks.jsonl``), and the number of files in each;
* the time of a commit: median and 95th percentile of the first ``--window`` commits (default 100; the very first
  commit, which creates the tree, is left out) and of the last ``--window``, and the medians in between;
* where a commit's time goes when the tree is large: the parts of a commit that read the whole journal and the
  whole provenance file, timed on the finished tree;
* with ``--real-runs``: the bytes one real run adds (its evidence, its Project object, its node document).

What it asserts (exit 1 with the reason when one fails): the shared evidence is stored exactly once (one file per
distinct content under ``artifacts/``, whatever the number of nodes that reference it); every node verifies
(``tree.verify``: every Project and artifact against its hash, every parent present); the tree holds exactly the
nodes committed. ``--max-growth X`` (default: no limit) also fails when the median commit time of the last window
is more than X times the first window's.

Needs the Engine (os-optics) and this repository's Kit (run from the repository root, or with ``tools`` on
PYTHONPATH). Exit 0: measured and all assertions hold; 1: an assertion failed; 2: it could not run.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BASE_PROJECT = ROOT / "cases" / "detector-measurements" / "project.json"
#: The run evidence roles a real run archives, with the share of ``--evidence-bytes`` each stand-in gets.
EVIDENCE = (("run.manifest", "manifest.json", 0.04), ("run.record", "local_validation.json", 0.06),
            ("run.result", "simulation_result.json", 0.90))
FOLDERS = ("nodes", "objects", "artifacts", "events", "solutions", "refs", "tmp")
FILES = ("events.jsonl", "provenance.jsonl", "marks.jsonl")


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))]


def _timing(values: list[float]) -> dict[str, float]:
    return {"commits": len(values), "median_ms": round(1000 * statistics.median(values), 2),
            "p95_ms": round(1000 * _percentile(values, 0.95), 2), "max_ms": round(1000 * max(values), 2)}


def _sizes(root: Path) -> dict[str, dict[str, int]]:
    """``{part: {"bytes", "files"}}`` of a tree root: its folders, its top-level files, and ``total``."""
    found: dict[str, dict[str, int]] = {}

    def add(part: str, path: Path) -> None:
        entry = found.setdefault(part, {"bytes": 0, "files": 0})
        entry["bytes"] += path.stat().st_size
        entry["files"] += 1

    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        part = relative.parts[0] if len(relative.parts) > 1 else relative.name
        add(part if part in FOLDERS or part in FILES else "other", path)
        add("total", path)
    return found


def _project(base: dict, index: int) -> dict:
    """The base Project with one number changed: every index gives another Project (another object)."""
    document = copy.deepcopy(base)
    document["observations"][0]["aperture"]["radius_mm"] = round(2.5 + index * 1e-4, 6)
    return document


def _evidence(folder: Path, total_bytes: int) -> list[tuple[str, Path]]:
    """The shared evidence set: three files of fixed pseudo-random text (the same bytes for every node)."""
    out = []
    for role, name, share in EVIDENCE:
        size = max(64, int(total_bytes * share))
        seed = hashlib.sha256(name.encode("ascii")).hexdigest()
        text = (seed * (size // len(seed) + 1))[:size]
        path = folder / name
        path.write_text(text, encoding="ascii")
        out.append((role, path))
    return out


def build(workspace: Path, *, nodes: int, solutions: int, evidence_bytes: int, progress: bool) -> dict[str, Any]:
    """Commit ``nodes`` nodes into a new requirement of ``workspace``; returns the commit times and what was made."""
    from os_optics.local import load_project

    from os_optics_kit import design_scope, tree

    workspace.mkdir(parents=True, exist_ok=True)
    requirement = design_scope.create_requirement(workspace, name="Storage check",
                                                  statement="A tree of many small nodes, to measure what it costs")
    design_scope.write_current(workspace, requirement["id"], None)
    scratch = workspace / "inputs"
    scratch.mkdir()
    shared = _evidence(scratch, evidence_bytes)
    base = json.loads(BASE_PROJECT.read_text(encoding="utf-8"))
    names = [f"s{index + 1}" for index in range(solutions)]
    project_file, metrics_file = scratch / "project.json", scratch / "metrics.json"
    seconds: list[float] = []
    node_ids: list[str] = []
    started = time.perf_counter()
    for index in range(nodes):
        document = _project(base, index)
        project_file.write_text(json.dumps(document), encoding="utf-8")
        project_hash = load_project(str(project_file)).content_hash()
        metrics_file.write_text(json.dumps({"project_hash": project_hash, "metrics": [
            {"id": "signal_power", "value": 1e-3 + index * 1e-9, "unit": "W", "value_kind": "EXACT"},
            {"id": "reference_power", "value": 5e-4, "unit": "W", "value_kind": "EXACT"},
            {"id": "ratio", "value": 2.0 + index * 1e-6, "value_kind": "EXACT"}]}), encoding="utf-8")
        begin = time.perf_counter()
        done = tree.commit(project_file, workspace=workspace, requirement=requirement["id"],
                           branch=names[index % solutions], metrics=metrics_file, artifacts=shared, auto=True,
                           kind="run")
        seconds.append(time.perf_counter() - begin)
        node_ids.append(done["node_id"])
        if progress and (index + 1) % max(1, nodes // 10) == 0:
            print(f"  {index + 1} nodes, {time.perf_counter() - started:.0f} s", file=sys.stderr, flush=True)
    return {"requirement": requirement["id"], "seconds": seconds, "node_ids": node_ids, "shared": shared,
            "base": base, "scratch": scratch, "total_s": time.perf_counter() - started}


def real_runs(workspace: Path, made: dict[str, Any], count: int) -> dict[str, Any] | None:
    """``count`` nodes of real Engine runs on a solution of their own: what one real node adds, on average."""
    if count <= 0:
        return None
    from os_optics.local import json_api

    from os_optics_kit import tree
    from os_optics_kit.tree import store as st

    store = st.open_store(workspace, design=made["requirement"])
    before = _sizes(store.root)
    evidence = []
    for index in range(count):
        project = made["scratch"] / f"real-{index}.json"
        project.write_text(json.dumps(_project(made["base"], 100_000 + index)), encoding="utf-8")
        run_dir = made["scratch"] / f"real-run-{index}"
        reply = json_api.run_project(str(project), output_dir=str(run_dir))
        if not reply.get("ok"):
            raise RuntimeError(f"the Engine did not run {project.name}: {reply}")
        done = tree.commit(project, run=run_dir, workspace=workspace, requirement=made["requirement"], branch="real",
                           auto=True, kind="run")
        made["node_ids"].append(done["node_id"])
        identity = store.read_node(done["node_id"])["identity"]
        evidence.append({ref["name"]: ref["size"] for ref in identity["artifacts"]})
    after = _sizes(store.root)
    added = {part: after.get(part, {"bytes": 0})["bytes"] - before.get(part, {"bytes": 0})["bytes"]
             for part in ("total", "artifacts", "objects", "nodes")}
    return {"runs": count, "bytes_per_node": {part: round(value / count) for part, value in added.items()},
            "evidence_files": evidence[0]}


def read_costs(workspace: Path, requirement: str) -> dict[str, Any]:
    """The parts of a commit whose time grows with the tree, timed on the finished tree (milliseconds, the median
    of five reads): after its lock, a commit reads the whole provenance file and the whole journal once, to give its
    node's label (``<solution>.<ordinal>``) and marks."""
    from os_optics_kit.tree import solutions as sol
    from os_optics_kit.tree import store as st

    store = st.open_store(workspace, design=requirement)

    def timed(action: Any) -> float:
        samples = []
        for _ in range(5):
            begin = time.perf_counter()
            action()
            samples.append(time.perf_counter() - begin)
        return round(1000 * statistics.median(samples), 2)

    provenance = store.read_provenance()
    return {"read_provenance_ms": timed(store.read_provenance), "read_journal_ms": timed(lambda: sol.read_journal(store)),
            "lines_ms": timed(lambda: sol.lines(store, provenance=provenance)),
            "label_and_marks_ms": timed(lambda: sol.lines(store, provenance=store.read_provenance())),
            "journal_bytes": store.events_path.stat().st_size if store.events_path.is_file() else 0,
            "provenance_bytes": store.provenance_path.stat().st_size if store.provenance_path.is_file() else 0}


def check(workspace: Path, made: dict[str, Any]) -> list[str]:
    """What does not hold (empty: everything does)."""
    from os_optics_kit import tree
    from os_optics_kit.tree import store as st

    problems: list[str] = []
    store = st.open_store(workspace, design=made["requirement"])
    stored = set(store.node_ids())
    wanted = set(made["node_ids"])
    if stored != wanted:
        problems.append(f"the tree holds {len(stored)} nodes, {len(wanted)} were committed")
    files: dict[str, int] = {}
    for path in store.artifacts.rglob("*"):
        if path.is_file():
            digest = path.name.split(".", 1)[0]
            files[digest] = files.get(digest, 0) + 1
    for _role, path in made["shared"]:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if files.get(digest) != 1:
            problems.append(f"the shared evidence {path.name} is stored {files.get(digest, 0)} times, not once")
    repeated = [digest for digest, count in files.items() if count != 1]
    if repeated:
        problems.append(f"{len(repeated)} artifact contents are stored more than once")
    referenced = set()
    for node_id in stored:
        referenced |= {ref["sha256"] for ref in store.read_node(node_id)["identity"]["artifacts"]}
    if set(files) != referenced:
        problems.append(f"{len(files)} artifact files for {len(referenced)} distinct contents the nodes reference")
    verified = tree.verify(workspace=workspace, requirement=made["requirement"], engine=False, failures_only=True)
    if not verified["ok"]:
        problems.append(f"verify: {verified['failed']} of {verified['checked']} nodes have a problem")
    return problems


def measure(workspace: Path, *, nodes: int, solutions: int, evidence_bytes: int, window: int, real: int,
            progress: bool) -> dict[str, Any]:
    from os_optics_kit.tree import store as st

    made = build(workspace, nodes=nodes, solutions=solutions, evidence_bytes=evidence_bytes, progress=progress)
    seconds = made["seconds"]
    window = max(1, min(window, max(1, (len(seconds) - 1) // 2)))
    first, last = seconds[1:1 + window] or seconds, seconds[-window:]
    steps = max(1, len(seconds) // 10)
    curve = [{"at_node": start + steps, "median_ms": round(1000 * statistics.median(seconds[start:start + steps]), 2)}
             for start in range(0, len(seconds) - steps + 1, steps)]
    store = st.open_store(workspace, design=made["requirement"])
    sizes = _sizes(store.root)
    costs = read_costs(workspace, made["requirement"])
    total = sizes["total"]["bytes"]
    shared_bytes = sum(path.stat().st_size for _role, path in made["shared"])
    report: dict[str, Any] = {
        "nodes": nodes, "solutions": solutions, "seconds": round(made["total_s"], 1),
        "size": {"total_bytes": total, "bytes_per_node": round(total / nodes),
                 "by_part": {part: sizes[part] for part in (*FOLDERS, *FILES, "other") if part in sizes},
                 "shared_evidence_bytes": shared_bytes,
                 "if_evidence_were_stored_per_node_bytes": total + shared_bytes * (nodes - 1)},
        "commit": {"first": _timing(first), "last": _timing(last),
                   "growth": round(statistics.median(last) / statistics.median(first), 2), "curve": curve},
        "read_costs_at_end": costs,
    }
    report["real_runs"] = real_runs(workspace, made, real)
    report["problems"] = check(workspace, made)
    return report


def _text(report: dict[str, Any]) -> str:
    size, commit, costs = report["size"], report["commit"], report["read_costs_at_end"]
    lines = [f"{report['nodes']} nodes on {report['solutions']} solutions, built in {report['seconds']} s",
             "",
             f"size on disk: {size['total_bytes']:,} bytes, {size['bytes_per_node']:,} bytes a node",
             *(f"  {part:<18}{entry['bytes']:>14,} bytes  {entry['files']:>7,} files"
               for part, entry in size["by_part"].items()),
             f"  the same evidence ({size['shared_evidence_bytes']:,} bytes) is referenced by every node and stored "
             f"once; stored per node the tree would take {size['if_evidence_were_stored_per_node_bytes']:,} bytes",
             "",
             f"commit time, first {commit['first']['commits']} commits: median {commit['first']['median_ms']} ms, "
             f"95th percentile {commit['first']['p95_ms']} ms",
             f"commit time, last {commit['last']['commits']} commits:  median {commit['last']['median_ms']} ms, "
             f"95th percentile {commit['last']['p95_ms']} ms",
             f"growth of the median from the first to the last: {commit['growth']} times",
             "  medians on the way: " + ", ".join(f"{point['at_node']}: {point['median_ms']} ms"
                                                    for point in commit["curve"]),
             "",
             "what grows with the tree (read once by every commit, after its lock, for the node's label and marks):",
             f"  provenance file ({costs['provenance_bytes']:,} bytes): {costs['read_provenance_ms']} ms; journal "
             f"({costs['journal_bytes']:,} bytes): {costs['read_journal_ms']} ms; both, folded into the solutions' "
             f"lines: {costs['label_and_marks_ms']} ms"]
    real = report.get("real_runs")
    if real:
        per = real["bytes_per_node"]
        lines += ["", f"a node of a real Engine run ({real['runs']} measured): {per['total']:,} bytes "
                      f"(evidence {per['artifacts']:,}, Project object {per['objects']:,}, node document "
                      f"{per['nodes']:,}); its evidence files: "
                      + ", ".join(f"{name} {size_:,}" for name, size_ in real["evidence_files"].items())]
    lines += ["", "all assertions hold: identical evidence is stored once, every node verifies"
              if not report["problems"] else "FAILED: " + "; ".join(report["problems"])]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--nodes", type=int, default=3000, help="nodes to commit (default 3000)")
    parser.add_argument("--solutions", type=int, default=3, help="solutions they are spread over (default 3)")
    parser.add_argument("--evidence-bytes", type=int, default=76_000, help="bytes of the evidence every node shares "
                        "(default 76000)")
    parser.add_argument("--window", type=int, default=100, help="commits in the first and the last timing window "
                        "(default 100)")
    parser.add_argument("--real-runs", type=int, default=0, help="also commit this many real Engine runs and report "
                        "what one adds (default 0)")
    parser.add_argument("--max-growth", type=float, default=None, help="fail when the last window's median commit "
                        "time is more than this many times the first window's")
    parser.add_argument("--out", type=Path, default=None, help="build the workspace in this new or empty folder "
                        "(default: a temporary folder)")
    parser.add_argument("--keep", action="store_true", help="keep the workspace (default: removed)")
    parser.add_argument("--json", action="store_true", help="print one JSON document instead of text")
    args = parser.parse_args(argv)
    if args.nodes < 2 or args.solutions < 1 or args.evidence_bytes < 0 or args.window < 1 or args.real_runs < 0:
        parser.error("--nodes is at least 2; --solutions and --window at least 1; the others are not negative")
    sys.path[:0] = [str(ROOT / "tools")]
    os.environ.setdefault("OPENSCI_CATALOG_CHECK_INTERVAL", "0")
    for name in [name for name in os.environ if name.startswith("DSH_OSO_DESIGN_")]:
        del os.environ[name]  # this script builds its own requirement, whatever the caller is bound to
    temporary = args.out is None
    workspace = Path(tempfile.mkdtemp(prefix="os-optics-tree-storage-")) if temporary else args.out
    if not temporary and workspace.exists() and any(workspace.iterdir()):
        parser.error(f"--out {workspace} is not empty")
    try:
        report = measure(workspace, nodes=args.nodes, solutions=args.solutions, evidence_bytes=args.evidence_bytes,
                         window=args.window, real=args.real_runs, progress=not args.json)
    except ImportError as exc:
        print(f"tree_storage_check: cannot run: {exc} (install os-optics, and run from the repository)",
              file=sys.stderr)
        return 2
    finally:
        if not args.keep:
            shutil.rmtree(workspace, ignore_errors=True)
    if args.keep:
        report["workspace"] = workspace.as_posix()
    growth = report["commit"]["growth"]
    if args.max_growth is not None and growth > args.max_growth:
        report["problems"].append(f"the median commit time grew {growth} times (limit {args.max_growth})")
    print(json.dumps(report, indent=1) if args.json else _text(report))
    return 1 if report["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
