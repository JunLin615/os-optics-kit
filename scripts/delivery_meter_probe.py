"""Local POSIX rehearsal with two sequential Engine children. Host events are simulated, child CPU is measured."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time

from os_optics_kit import study, tree, workflow_common as wc
from os_optics_kit.delivery import Portfolio, replay

PROJECT = Path(__file__).resolve().parents[1] / "docs/farema/optics/probe.json"
OPTIONS = {"components": ["L1", "L2"], "wavelength_nm": 587.56}
CHILD = """
import json, sys
from os_optics.local import json_api
with open(sys.argv[1], encoding="utf-8") as file:
    value = json_api.paraxial_analysis(json.load(file), json.loads(sys.argv[2]))["system"]["efl_mm"]
if sys.argv[3] == "cancel":
    print("ready", flush=True)
    sys.stdin.readline()
print(json.dumps({"efl_mm": value}))
"""


def run(out: Path) -> dict:
    """Use in a standalone process. No other children may finish during either RUSAGE_CHILDREN interval."""
    import resource

    out = wc.prepare_output(out, False)
    workspace = out / "search"
    node = tree.commit(PROJECT, workspace=workspace, mark=False)["node_id"]
    lead = Portfolio(workspace=workspace, instance="first")
    host = Portfolio(workspace=workspace, instance="meter")
    issued = lead.init(node, task="probe", capacity=1, budget_us=60_000_000,
                       arm="Full", host="meter", meter="synthetic",
                       public={"brief": "Read the effective focal length.", "constraints": "Use 587.56 nm."})
    lead.event("delegate", {"task_id": "check", "post": "lead"})
    cause = issued["id"]
    origin = time.monotonic_ns()
    idle = dict.fromkeys(("fatal", "hard", "pending", "authority_ended", "waiting", "returned"), False)
    elapsed = []
    for name in ("complete", "cancel"):
        decision = lead.event("decision", {"decision": name, "task_id": "check"}, causes=(cause,))
        job = {"job": name, "input_sha256": wc.canonical_digest([wc.sha256_file(PROJECT), OPTIONS, CHILD, name])}
        lead.event("job", {**job, "kind": "external", "task_id": "check"}, causes=(decision["id"],))
        command = [sys.executable, "-B", "-c", CHILD, str(PROJECT), json.dumps(OPTIONS), name]
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        start = time.monotonic_ns()
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
            try:
                if name == "complete":
                    stdout, _ = child.communicate(timeout=60)
                    if child.returncode != 0:
                        raise RuntimeError("Engine child failed")
                    answer = json.loads(stdout)
                    row = {"quantity": "efl", "value": answer["efl_mm"], "unit": "mm", "wavelength_nm": 587.56}
                    result = {"status": "succeeded", "measurements": [row], "result_sha256": wc.canonical_digest(answer)}
                else:
                    if not select.select([child.stdout], [], [], 60)[0] or child.stdout.readline().strip() != "ready":
                        raise RuntimeError("child did not reach cancellation point")
                    host.event("signal", {"kind": "request", "logical_id": "q", "transmission": "sent",
                                          "recipient": "user", "text": "Which field matters?"})
                    host.event("signal", {"kind": "blocked", "logical_id": "b", "transmission": "filtered",
                                          "request_id": "q", "recipient": "host"})
                    host.event("signal", {"kind": "reply", "logical_id": "r", "transmission": "neutral",
                                          "recipient": "team", "request_id": "q", "sender": "host",
                                          "text": "User unavailable."})
                    boundary = host.event("boundary", {**idle, "pending": True, "waiting": True, "request_id": "q"})
                    if child.poll() is not None or boundary["boundary"] != "running" or boundary["stop"]:
                        raise RuntimeError("expected running work at the blocked request")
                    lead.event("cancel", {"job": name})
                    child.terminate()
                    if child.wait(timeout=10) != -signal.SIGTERM:
                        raise RuntimeError("child did not acknowledge cancellation")
                    result = {"status": "cancelled"}
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        wall = (time.monotonic_ns() - start) // 1000
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        counters = {"user_us": round((after.ru_utime - before.ru_utime) * 1e6),
                    "system_us": round((after.ru_stime - before.ru_stime) * 1e6), "wall_us": wall}
        elapsed.append({"job": name, **counters})
        receipt = host.event("receipt", {**job, "execution": name, "attempt": 1, "verified": True,
                                         "run_id": issued["args"]["config"]["run_id"],
                                         "started_us": (start - origin) // 1000, **counters, **result})
        if name == "complete":
            cause = lead.event("observe", {"task_id": "check"}, causes=(receipt["id"],))["id"]

    host.event("boundary", idle)
    spent = lead.list()["spent_us"]
    lead.event("assign", {"post": "lead", "previous": "first", "instance": "second"})
    successor = Portfolio(workspace=workspace, instance="second")
    successor.event("finish-task", {"task_id": "check"})
    successor.event("invite", {"review": "o", "kind": "optical", "instance": "reader"})
    try:
        Portfolio(workspace=workspace, instance="reader").remove(issued["after"][0], expect=0, spent_us=spent)
    except wc.WorkflowError as exc:
        if exc.code != "DELIVERY_DENIED":
            raise
    else:
        raise RuntimeError("reviewer obtained write access")
    host.event("signal", {"kind": "final", "logical_id": "offer", "transmission": "output",
                          "recipient": "user", "text": "Reply to continue."})
    successor.close(expect=0, spent_us=spent)
    export = successor.export(out / "closed")
    document = wc.read_json(out / "closed/ledger.json")
    audit = study.study_budget(delivery=document)
    history = replay(document, head=export["head"])
    if (audit["spent_us"] != spent or spent != sum(c["user_us"] + c["system_us"] for c in elapsed)
            or audit["attempts"] != 2 or audit["status"] != "DESCRIBED" or history["stop"] != "closed"):
        raise RuntimeError("handoff or receipt mismatch")
    return {"meter": "synthetic", "cpu_source": "RUSAGE_CHILDREN", "jobs": elapsed, "spent_us": spent,
            "remaining_us": audit["remaining_us"], "efl_mm": answer["efl_mm"], "stop": history["stop"],
            "signals": history["signals"], "human_replies": history["human_replies"], "head": export["head"]}


if __name__ == "__main__":
    if __package__:
        from .imaging_probe import installed_wheel, kit_source
    else:
        from imaging_probe import installed_wheel, kit_source
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--engine-revision", required=True)
    args = parser.parse_args()
    if os.name != "posix":
        parser.error("the local child meter requires POSIX")
    report = {"kit": kit_source(), "producer": installed_wheel(args.engine_revision), **run(args.out)}
    wc.write_json(args.out / "report.json", report)
    print(json.dumps(report))
