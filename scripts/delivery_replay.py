"""Small J2 rehearsal. Real native Projects and real CLI, synthetic CPU and independent optical labels.

Pass --reference the trusted FAREMA reference/fig2 directory to exercise its own snapshots and scoring.
The reference reads the export only. Nothing writes scores to the ledger.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
import io
import json
from pathlib import Path
import subprocess
import sys

from os_optics_kit import cli, tree, workflow_common as wc
from os_optics_kit.delivery import Portfolio, replay

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "docs/farema/delivery-v0.3.json"


def run(out: Path, *, interface: str = "cli") -> dict:
    out = wc.prepare_output(out, False)
    fixture = wc.read_json(FIXTURE)
    workspace = out / "search"
    project = wc.read_json(ROOT / "cases/achromatic-imaging/project.json")
    issued = project["observations"][0]["pose"]["position_mm"]
    x = issued[0]

    def command(*argv: str, refused: str | None = None) -> dict:
        args = ["node", *map(str, argv), "--workspace", str(workspace)]
        if interface == "process":
            result = subprocess.run([sys.executable, "-m", "os_optics_kit", *args], capture_output=True, text=True)
            status, stdout, stderr = result.returncode, result.stdout, result.stderr
        else:
            output, errors = io.StringIO(), io.StringIO()
            with redirect_stdout(output), redirect_stderr(errors):
                status = cli.main(args)
            stdout, stderr = output.getvalue(), errors.getvalue()
        if refused and status == 4 and not stdout and json.loads(stderr)["error"]["code"] == refused:
            return json.loads(stderr)["error"]
        if status != 0 or refused:
            raise RuntimeError((argv, status, stderr))
        return json.loads(stdout)

    def candidate(i: int) -> str:
        issued[0] = x + i / 1000
        path = wc.write_json(out / "input.json", project)
        if interface == "python":
            return tree.commit(path, workspace=workspace, mark=False)["node_id"]
        return command("commit", str(path), "--no-mark")["node_id"]

    root = candidate(0)
    api = Portfolio(workspace=workspace)
    capacity = fixture["capacity"]
    budget = fixture["budget_us"]
    first = (api.init(root, task="synthetic", capacity=capacity, budget_us=budget, host="meter", meter="synthetic")
             if interface == "python"
             else command("portfolio", "init", root, "--task", "synthetic", "--capacity", str(capacity),
                          "--budget-us", str(budget), "--host", "meter", "--meter", "synthetic"))
    rev = first["revision"]
    seed = first["after"][0]

    host = Portfolio(workspace=workspace, instance="meter")
    clock = fixture["spend_us"]
    elapsed, observation = 0, first["id"]

    def event(action, data, cause=None, *, ref=None):
        causes = (cause,) if cause else ()
        if interface == "python":
            return (host if action == "receipt" else api).event(action, data, causes=causes, ref=ref)
        return command("portfolio", "event", action, "--data", json.dumps(data),
                       *(("--instance", "meter") if action == "receipt" else ()),
                       *(("--cause", cause) if cause else ()), *(("--ref", ref) if ref else ()))

    def edit(action: str, *items: str, spent: int, stale: bool = False) -> dict:
        nonlocal rev, elapsed, observation
        if spent > elapsed:
            job = f"job-{spent}"
            digest = wc.canonical_digest([fixture["schema"], job])
            decision = event("decision", {"decision": f"choose-{spent}"}, observation)
            event("job", {"job": job, "kind": "optics", "input_sha256": digest}, decision["id"])
            cpu = spent - elapsed
            receipt = event("receipt", {"run_id": first["args"]["config"]["run_id"], "job": job, "attempt": 1,
                                        "execution": job, "input_sha256": digest, "verified": True, "started_us": elapsed,
                                        "wall_us": cpu, "user_us": cpu - cpu // 4, "system_us": cpu // 4,
                                        "status": "succeeded", "result_sha256": wc.canonical_digest([job, spent])})
            observation = event("observe", {}, receipt["id"])["id"]
            elapsed = spent
        cause = observation
        if action in ("add", "replace"):
            cause = event("candidate", {}, observation, ref=items[-1])["id"]
        expected = rev - int(stale)
        rejected = "REVISION_CHANGED" if stale else None
        if interface == "python":
            try:
                reply = getattr(api, action)(*items, expect=expected, spent_us=spent, causes=(cause,))
            except wc.WorkflowError as exc:
                if exc.code == rejected:
                    return exc.as_dict()
                raise
        else:
            reply = command("portfolio", action, *items, "--expect", str(expected), "--spent-us", str(spent),
                            "--cause", cause, refused=rejected)
        if stale:
            if reply.get("code") != rejected:
                raise AssertionError("stale write accepted")
        else:
            rev += 1
            if reply["revision"] != rev or (reply["stop"] is not None) != (action == "close"):
                raise AssertionError("an edit was lost or ended the run")
        return reply

    for i in range(1, capacity):
        edit("add", candidate(i), spent=clock["fill"])
    full = api.list() if interface == "python" else command("portfolio", "list")
    if len(full["keys"]) != capacity:
        raise AssertionError(full)
    replacement = edit("replace", seed, candidate(capacity), spent=clock["replace"])
    robust = replacement["after"][0]
    edit("remove", robust, spent=clock["replace"], stale=True)
    removed = full["keys"][-1]
    edit("remove", removed, spent=clock["remove"])
    restored = edit("restore", removed, spent=clock["restore"])
    if restored["after"] != replacement["after"]:
        raise AssertionError("recovery changed the portfolio")
    fragile = edit("replace", robust, candidate(capacity + 1), spent=clock["fragile"])["after"][0]
    for key in full["keys"][1:]:
        edit("remove", key, spent=clock["trim"])
    edit("close", spent=clock["close"])
    package = out / "closed"
    if interface == "python":
        result = api.export(package, projects=True)
        view = replay(wc.read_json(package / "ledger.json"), head=result["head"])
    else:
        result = command("portfolio", "export", "--out", str(package), "--projects")
        view = command("portfolio", "replay", str(package / "ledger.json"), "--head", result["head"])
    if view["snapshots"]["50"]["keys"] != restored["after"] or view["keys"] != [fragile]:
        raise AssertionError("membership differs from raw events")
    receipts = [e["args"] for e in wc.read_json(package / "ledger.json")["events"] if e["action"] == "receipt"]
    if sum(r["user_us"] + r["system_us"] for r in receipts) != view["spent_us"] or len(receipts) != len(clock):
        raise AssertionError("raw meter reconciliation failed")
    labels = {"seed": seed, "robust": robust, "fragile": fragile}
    wc.write_json(out / "synthetic-labels.json", labels)
    return {"fixture": fixture["schema"], "interface": interface, "head": result["head"],
            "receipts": len(receipts), "spent_us": view["spent_us"], "projects": result["projects"], "revision": rev, "sizes": {
                c: len(v["keys"]) for c, v in view["snapshots"].items()}}


def reference(out: Path, directory: Path) -> dict:
    """Exercise the external reference as supplied, without importing a scoring implementation into Kit."""
    spec = spec_from_file_location("fig2_scoring", directory / "scoring.py")
    if spec is None or spec.loader is None:
        raise ValueError("missing scoring.py")
    ref = module_from_spec(spec)
    spec.loader.exec_module(ref)
    fixture = wc.read_json(FIXTURE)
    labels = wc.read_json(out / "synthetic-labels.json")
    path = out / "closed/ledger.json"
    previous = wc.sha256_file(path)
    membership = wc.read_json(out / "closed/membership.json")
    verified = replay(wc.read_json(path))
    if verified["versions"] != membership["versions"]:
        raise AssertionError("export differs from raw ledger")
    versions = [ref.Version(v["seq"], v["spent"], tuple(v["keys"])) for v in verified["versions"]]
    views = ref.snapshots(versions, membership["budget"], membership["stop_spent"])
    if views != {int(c): tuple(v["keys"]) for c, v in verified["snapshots"].items()}:
        raise AssertionError("reference chose different membership")
    readings = {key: ref.Reading(False) for key in ref.blind_keys(views)}
    readings.update({labels[name]: ref.Reading(**values) for name, values in fixture["readings"].items()})
    score = ref.score(fixture["task"], views, readings)
    threshold = fixture["task"]["min_passes_128"]
    bounds = [ref.flags(p, u, threshold)[1] for p, u in ((threshold, 0), (threshold - 1, 0), (threshold - 1, 1))]
    if not (score["mid_rob"] and score["S_nom"] and not score["S_rob"] and score["regret"]
            and score["G"] < 0 and score["late"] < 0 and bounds == [True, False, None]
            and wc.sha256_file(path) == previous):
        raise AssertionError("reference result or evidence changed")
    return {**{k: score[k] for k in ("mid_rob", "S_nom", "S_rob", "regret", "G", "late", "new", "lost")},
            "threshold": threshold, "boundary_cases": bounds}


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--interface", choices=("cli", "python", "process"), default="cli")
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--engine-revision", help="record the development Engine source and local wheel identity")
    args = parser.parse_args()
    report = run(args.out, interface=args.interface)
    if args.reference:
        report["reference"] = reference(args.out, args.reference)
    if args.engine_revision:
        if __package__:
            from .imaging_probe import installed_wheel, kit_source
        else:
            from imaging_probe import installed_wheel, kit_source
        report.update(kit=kit_source(), producer=installed_wheel(args.engine_revision))
    wc.write_json(args.out / "report.json", report)
    print(json.dumps(report))
