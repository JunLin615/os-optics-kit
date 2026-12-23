"""Real child processes for the numerical job tests."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from os_optics_kit.numerical_jobs import JobRequest, boundary

linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs a Linux child subreaper")
CLI = [sys.executable, "-m", "os_optics_kit.numerical_jobs"]
SHA = "a" * 64
BURN = """
import os, signal, sys, time
def burn(seconds):
    end = time.process_time() + seconds
    while time.process_time() < end:
        pass
"""


def job(name, code, **options):
    return JobRequest(**{"run_id": "demo", "job": name, "kind": "external", "input_sha256": SHA,
                         "argv": [sys.executable, "-I", "-S", "-c", BURN + code], **options})


def until(condition, timeout_s=10.0):
    due = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < due, "timed out"
        time.sleep(0.01)


def alive(pid):
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
        return state != "Z"
    except OSError:
        return False


def folder(runner, row):
    return runner.state / "executions" / row["execution"]


def spent(row):
    return row["user_us"] + row["system_us"]


def bound(mode):
    """The mode and cgroup for a runner, in the test process's own scope when it may write there. Skips without proof."""
    root = None if mode == "local" else boundary.own_cgroup()
    found, gaps = boundary.examine(mode, root)
    if found is None:
        pytest.skip(f"no {mode} boundary here: {', '.join(gaps)}")
    return {"boundary": mode, "cgroup": root}


def _words(process):
    try:
        return (process / "cmdline").read_bytes()
    except OSError:
        return b""


def cli(*argv, code=0, **options):
    done = subprocess.run([*CLI, *map(str, argv)], capture_output=True, text=True, timeout=60, **options)
    assert done.returncode == code, done.stderr
    return json.loads(done.stdout) if code != 4 else json.loads(done.stderr)["error"]


def supervisor_of(row):
    return next(int(p.name) for p in Path("/proc").iterdir() if p.name.isdigit()
                and f"{row['execution']}.json".encode() in _words(p))


def client(state, name, code, *options, **popen):
    """A command-line client that runs one job."""
    return subprocess.Popen([*CLI, "run", str(state), "--job", name, "--kind", "external", "--input-sha256", SHA,
                             "--boundary", "local", *options, "--", sys.executable, "-I", "-S", "-c", BURN + code],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **popen)
