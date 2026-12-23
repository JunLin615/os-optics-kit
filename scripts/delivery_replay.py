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


def scenario(fixture: dict) -> tuple[list[dict], dict]:
    """The edits in order, and the names that each cut must keep. v0.3 gives its readings only: the edits follow here."""
    if "steps" in fixture:
        return fixture["steps"], fixture["expect"]
    fill = [f"d{i}" for i in range(1, fixture["capacity"])]
    edits = [*(("fill", "add", n) for n in fill), ("replace", "replace", "seed", "robust"), ("replace", "remove", "robust"),
             ("remove", "remove", fill[-1]), ("restore", "restore", fill[-1]), ("fragile", "replace", "robust", "fragile"),
             *(("trim", "remove", n) for n in fill), ("close", "close")]
    steps = [{"at": fixture["spend_us"][at], "do": do, "designs": list(names)} for at, do, *names in edits]
    steps[len(fill) + 1]["refused"] = "REVISION_CHANGED"
    return steps, {"0": ["seed"], "50": ["robust", *fill], "100": ["fragile"]}


def run(out: Path, *, interface: str = "cli", example: Path = FIXTURE) -> dict:
    out = wc.prepare_output(out, False)
    fixture = wc.read_json(example)
    steps, expect = scenario(fixture)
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

    nodes: dict[str, str] = {}
    keys: dict[str, str] = {}

    def node(name: str) -> str:
        """The committed design of this name. Each new name moves the detector one step further."""
        if name not in nodes:
            issued[0] = x + len(nodes) / 1000
            path = wc.write_json(out / "input.json", project)
            nodes[name] = (tree.commit(path, workspace=workspace, mark=False) if interface == "python"
                           else command("commit", str(path), "--no-mark"))["node_id"]
        return nodes[name]

    root = node("seed")
    api = Portfolio(workspace=workspace)
    capacity = fixture["capacity"]
    budget = fixture["budget_us"]
    first = (api.init(root, task="synthetic", capacity=capacity, budget_us=budget, host="meter", meter="synthetic")
             if interface == "python"
             else command("portfolio", "init", root, "--task", "synthetic", "--capacity", str(capacity),
                          "--budget-us", str(budget), "--host", "meter", "--meter", "synthetic"))
    rev = first["revision"]
    keys["seed"], = first["after"]

    host = Portfolio(workspace=workspace, instance="meter")
    elapsed, observation = 0, first["id"]

    def event(action, data, cause=None, *, ref=None):
        causes = (cause,) if cause else ()
        if interface == "python":
            return (host if action == "receipt" else api).event(action, data, causes=causes, ref=ref)
        return command("portfolio", "event", action, "--data", json.dumps(data),
                       *(("--instance", "meter") if action == "receipt" else ()),
                       *(("--cause", cause) if cause else ()), *(("--ref", ref) if ref else ()))

    def edit(action: str, names: list[str], *, spent: int, refused: str | None = None) -> None:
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
        chosen = action in ("add", "replace")
        items = [keys[n] for n in (names[:-1] if chosen else names)] + ([node(names[-1])] if chosen else [])
        if chosen:
            cause = event("candidate", {}, observation, ref=items[-1])["id"]
        expected = rev - (refused == "REVISION_CHANGED")
        if interface == "python":
            try:
                reply = getattr(api, action)(*items, expect=expected, spent_us=spent, causes=(cause,))
            except wc.WorkflowError as exc:
                if exc.code != refused:
                    raise
                return
        else:
            reply = command("portfolio", action, *items, "--expect", str(expected), "--spent-us", str(spent),
                            "--cause", cause, refused=refused)
        if refused:
            if reply.get("code") != refused:
                raise AssertionError(f"{action} was accepted: expected {refused}")
            return
        rev += 1
        if reply["revision"] != rev or (reply["stop"] is not None) != (action == "close"):
            raise AssertionError("an edit was lost or ended the run")
        if chosen:
            keys[names[-1]], = set(reply["after"]) - set(reply["before"])

    def named(views: dict, wanted: dict) -> dict:
        """The members of the wanted cuts by name. None is missing evidence, [] a known empty set."""
        names = {key: name for name, key in keys.items()}
        found = {c: None if views[c]["keys"] is None else [names[k] for k in views[c]["keys"]] for c in wanted}
        if found != wanted:
            raise AssertionError((found, wanted))
        return found

    for step in steps:
        edit(step["do"], step["designs"], spent=step["at"], refused=step.get("refused"))
        if "open" in step:
            view = (api.snapshot(*map(int, step["open"])) if interface == "python"
                    else command("portfolio", "snapshot", "--cuts", *step["open"]))
            named(view["snapshots"], step["open"])
    package = out / "closed"
    cuts = [c for c in expect if c != "0"]
    if interface == "python":
        result = api.export(package, projects=True)
        view = replay(wc.read_json(package / "ledger.json"), head=result["head"], cuts=tuple(map(int, cuts)))
    else:
        result = command("portfolio", "export", "--out", str(package), "--projects")
        view = command("portfolio", "replay", str(package / "ledger.json"), "--head", result["head"], "--cuts", *cuts)
    members = named(view["snapshots"], expect)
    if view["keys"] != view["snapshots"]["100"]["keys"]:
        raise AssertionError("the early stop did not carry the last set forward")
    receipts = [e["args"] for e in wc.read_json(package / "ledger.json")["events"] if e["action"] == "receipt"]
    if (sum(r["user_us"] + r["system_us"] for r in receipts) != view["spent_us"]
            or len(receipts) != len({s["at"] for s in steps})):
        raise AssertionError("raw meter reconciliation failed")
    wc.write_json(out / "synthetic-labels.json", keys)
    return {"fixture": fixture["schema"], "interface": interface, "head": result["head"],
            "receipts": len(receipts), "spent_us": view["spent_us"], "projects": result["projects"], "revision": rev,
            "sizes": {c: len(names) for c, names in members.items()}, "members": members}


def reference(out: Path, directory: Path, *, example: Path = FIXTURE) -> dict:
    """Exercise the external reference as supplied, without importing a scoring implementation into Kit."""
    spec = spec_from_file_location("fig2_scoring", directory / "scoring.py")
    if spec is None or spec.loader is None:
        raise ValueError("missing scoring.py")
    ref = module_from_spec(spec)
    spec.loader.exec_module(ref)
    fixture = wc.read_json(example)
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
            and (score["G"] < 0) == (labels["seed"] not in views[100]) and score["late"] < 0 and bounds == [True, False, None]
            and wc.sha256_file(path) == previous):
        raise AssertionError("reference result or evidence changed")
    return {**{k: score[k] for k in ("mid_rob", "S_nom", "S_rob", "regret", "G", "late", "new", "lost")},
            "threshold": threshold, "boundary_cases": bounds}


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--example", type=Path, default=FIXTURE, help="the versioned example (default: %(default)s)")
    parser.add_argument("--interface", choices=("cli", "python", "process"), default="cli")
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--engine-revision", help="record the development Engine source and local wheel identity")
    args = parser.parse_args()
    report = run(args.out, interface=args.interface, example=args.example)
    if args.reference:
        report["reference"] = reference(args.out, args.reference, example=args.example)
    if args.engine_revision:
        if __package__:
            from .imaging_probe import installed_wheel, kit_source
        else:
            from imaging_probe import installed_wheel, kit_source
        report.update(kit=kit_source(), producer=installed_wheel(args.engine_revision))
    wc.write_json(args.out / "report.json", report)
    print(json.dumps(report))
