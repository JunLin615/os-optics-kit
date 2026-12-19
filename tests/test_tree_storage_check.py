"""``scripts/tree_storage_check.py`` (plan item P4.6) at a small size: it builds a tree of automatic nodes, reports
bytes per node and commit times, and holds its assertions (identical evidence stored once, every node verifies)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tests.workflow_fixtures import HAS_ENGINE, ROOT

pytestmark = pytest.mark.skipif(not HAS_ENGINE, reason="os-optics (the engine) is not installed")

SCRIPT = ROOT / "scripts" / "tree_storage_check.py"


def _run(*argv: str, cwd: Path) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if not key.startswith("DSH_OSO_DESIGN_")}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), env.get("PYTHONPATH", "")])
    return subprocess.run([sys.executable, str(SCRIPT), *argv], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", timeout=600, env=env, stdin=subprocess.DEVNULL)


def test_a_small_tree_is_measured_and_its_evidence_is_stored_once(tmp_path):
    out = tmp_path / "ws"
    done = _run("--nodes", "24", "--solutions", "2", "--window", "5", "--evidence-bytes", "20000", "--out", str(out),
                "--keep", "--json", cwd=tmp_path)
    assert done.returncode == 0, done.stderr[-2000:]
    report = json.loads(done.stdout)
    assert report["problems"] == [] and (report["nodes"], report["solutions"]) == (24, 2)
    size = report["size"]
    parts = size["by_part"]
    assert parts["nodes"]["files"] == parts["objects"]["files"] == 24
    # one metrics file a node, and the three shared evidence files once for all of them
    assert parts["artifacts"]["files"] == 24 + 3
    assert 19_000 < size["shared_evidence_bytes"] <= 20_000
    assert size["if_evidence_were_stored_per_node_bytes"] == size["total_bytes"] + 23 * size["shared_evidence_bytes"]
    assert size["bytes_per_node"] == round(size["total_bytes"] / 24)
    commit = report["commit"]
    assert commit["first"]["commits"] == commit["last"]["commits"] == 5
    assert commit["first"]["median_ms"] > 0 and commit["growth"] > 0 and len(commit["curve"]) >= 10
    assert report["read_costs_at_end"]["journal_bytes"] > 0 and report["real_runs"] is None
    # the workspace it kept is an ordinary one: its requirement's tree reads with the Kit's own commands
    from os_optics_kit import tree

    status = tree.status(workspace=out)
    assert [(entry["name"], entry["nodes"], entry["milestone_count"]) for entry in status["solutions"]] == [
        ("s1", 12, 0), ("s2", 12, 0)]


def test_usage_errors_and_the_growth_limit(tmp_path):
    assert _run("--nodes", "1", cwd=tmp_path).returncode == 2
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "file").write_text("x", encoding="utf-8")
    assert _run("--nodes", "4", "--out", str(tmp_path / "full"), cwd=tmp_path).returncode == 2
    # a limit no tree can meet: the measurement is printed, and the script fails
    done = _run("--nodes", "8", "--window", "2", "--max-growth", "0.0001", cwd=tmp_path)
    assert done.returncode == 1 and "FAILED: the median commit time grew" in done.stdout
