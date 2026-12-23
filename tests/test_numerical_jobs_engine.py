"""One real Engine calculation under the numerical job runner, in every boundary this machine can prove."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import subprocess
import sys

import pytest

from os_optics_kit import workflow_common as wc
from os_optics_kit.delivery import Portfolio, replay
from os_optics_kit.numerical_jobs import JobRequest, Limits, Runner, boundary, ledger_receipts
from tests.test_tree_portfolio import commit, outside_a_host  # noqa: F401
from tests.workflow_fixtures import ENGINE_MISSING, HAS_ENGINE, ROOT

pytestmark = [pytest.mark.skipif(not HAS_ENGINE, reason=ENGINE_MISSING),
              pytest.mark.skipif(os.name != "posix", reason="numerical jobs need a POSIX system")]
PROJECT = ROOT / "cases/achromatic-imaging/project.json"
OPTIONS = {"components": ["OBJ"], "wavelength_nm": 587.56}
CODE = """
import json, sys
from os_optics.local import json_api
with open(sys.argv[1], encoding="utf-8") as file:
    result = json_api.paraxial_analysis(json.load(file), json.loads(sys.argv[2]))
print(json.dumps(result["system"]["efl_mm"]))
"""


@pytest.mark.parametrize("mode", ["local", "cgroup", "strict"])
def test_a_measured_optical_result_equals_the_direct_one(tmp_path, mode):
    from os_optics.local import json_api

    root = None if mode == "local" else boundary.own_cgroup()
    found, gaps = boundary.examine(mode, root)
    if found is None:
        pytest.skip(f"no {mode} boundary here: {', '.join(gaps)}")
    direct = json_api.paraxial_analysis(wc.read_json(PROJECT), OPTIONS)["system"]["efl_mm"]
    limits = Limits(budget_us=120_000_000, wall_limit_us=300_000_000)
    with Runner.create(tmp_path / "run", "optics", limits, boundary=mode, cgroup=root, grace_s=5) as runner:
        row = runner.run(JobRequest(run_id="optics", job="efl", kind="optics", input_sha256=wc.sha256_file(PROJECT),
                                    argv=[sys.executable, "-B", "-c", CODE, str(PROJECT), json.dumps(OPTIONS)]))
        assert row["status"] == "succeeded", (tmp_path / "run/executions" / row["execution"] / "stderr").read_text()
        value = json.loads(runner.result(row["execution"]).read_text())
        assert math.isfinite(value) and value == direct
        assert row["user_us"] + row["system_us"] > 100_000  # the Engine import alone costs more
        assert runner.status()["spent_us"] == row["user_us"] + row["system_us"]


def test_a_missed_or_undecided_design_is_a_result_and_a_refusal_is_not(tmp_path):
    """The documented form of the Kit's and the Engine's own commands, whose exit code is a verdict (0 to 3)."""
    project = wc.read_json(PROJECT)
    for target in project["targets"]:
        if "maximum" in target:
            target["maximum"] = 1e-9
    wc.write_json(tmp_path / "missed.json", project)
    engine = Path(sys.executable).with_name("os-optics")
    run = [sys.executable, "-m", "os_optics_kit.numerical_jobs"]

    def call(name, *command, code=0):
        done = subprocess.run([*run, "run", "cpu", "--job", name, "--kind", "optics", "--input", "missed.json", "--cwd", ".",
                               "--result-exits", "1,2,3", "--boundary", "local", "--", *map(str, command)],
                              cwd=tmp_path, capture_output=True, text=True, timeout=120)
        assert done.returncode == code, done.stdout + done.stderr
        return json.loads(done.stdout)

    subprocess.run([*run, "init", "cpu", "--run-id", "demo", "--budget-us", "300000000", "--cores", "1"], cwd=tmp_path,
                   check=True, capture_output=True)
    missed = call("missed", engine, "project", "run", "missed.json", "--out-dir", "out")
    assert (missed["status"], missed["exit_code"]) == ("succeeded", 1) and wc.read_json(missed["result"])
    refused = call("refused", engine, "project", "run", "absent.json", "--out-dir", "none", code=1)
    assert (refused["status"], refused["result"]) == ("failed", None) and refused["exit_code"] not in (1, 2, 3)


def test_both_settlement_orders_leave_the_same_delivery_ledger(tmp_path):
    """The host corrects one of three measured jobs beyond the budget and hands every receipt to the real ledger."""
    seen = {}
    for order in (("first", "second", "third"), ("third", "first", "second"), ("second", "third", "first")):
        folder = tmp_path / "-".join(order)
        folder.mkdir()
        node = commit(folder)
        lead, host = (Portfolio(workspace=folder, instance=name) for name in ("one", "meter"))
        issued = lead.init(node, task="lens", budget_us=20_000_000, host="meter", meter="synthetic")
        run_id, rows = lead.list()["run_id"], {}
        with Runner.create(folder / "run", run_id, Limits(20_000_000), boundary="local", receipt_s=0.05) as runner:
            for name in ("first", "second", "third"):
                sha = wc.canonical_digest(name)
                decision = lead.event("decision", {"decision": name}, causes=(issued["id"],))
                lead.event("job", {"job": name, "kind": "external", "input_sha256": sha}, causes=(decision["id"],))
                rows[name] = runner.run(JobRequest(run_id=run_id, job=name, kind="external", input_sha256=sha,
                                                   argv=[sys.executable, "-I", "-S", "-c", f"print({name!r})"]), 30)
                assert rows[name]["status"] == "succeeded"
            for name in order:  # fixed figures, so the ledgers can be compared
                runner.meter.settle(rows[name]["execution"], {"second": 19_000_000}.get(name, 900_000), 100_000)
            cursor = 0
            for _ in range(2):  # the second round finds nothing new after the cursor
                receipts = runner.receipts(after=cursor)
                for args in ledger_receipts(receipts):
                    host.event("receipt", args)
                cursor = max([cursor, *(r["seq"] for r in receipts)])
            assert runner.status()["spent_us"] == lead.list()["spent_us"] == 21_100_000
            visible = sorted(p.read_text().strip() for p in (runner.state / "results").iterdir())
        view = replay(lead.ledger())
        accepted = [e["args"] for e in lead.ledger()["events"] if e["action"] == "receipt" and e["accepted"]]
        seen[order] = ([(a["job"], a["status"], a["user_us"], a.get("result_sha256")) for a in accepted],
                       {name: job["status"] for name, job in view["jobs"].items()}, view["stop"], view["stop_spent"], visible)
    assert len({json.dumps(found) for found in seen.values()}) == 1
    receipts, jobs, stop, stop_spent, visible = seen["first", "second", "third"]
    assert jobs == {"first": "succeeded", "second": "cancelled", "third": "cancelled"} and visible == ["first"]
    assert [r[0] for r in receipts] == ["first", "second", "third"] and (stop, stop_spent) == ("hard_boundary", 20_000_000)
