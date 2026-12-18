"""``node status`` lists the runs in progress of each solution (plan items P5.3 and P5.5, the data): the attempts of
the workspace's live channel that started, have not ended, still live and name the requirement and the solution.

Engine-free: attempts are written with the registry's own writer, as ``live run`` writes them."""

from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import pytest

from os_optics_kit import design_scope, tree
from os_optics_kit.live import registry
from os_optics_kit.live.capture import SESSION_ENVS
from os_optics_kit.live.channel import CHANNEL_ENV
from os_optics_kit.study.store import process_state
from os_optics_kit.tree import api as tree_api
from tests import tree_fixtures as tf

DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")
OTHER = "d-0b0b0b0b0b0b"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    for name in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, "OS_OPTICS_KIT_LIVE_AGENT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))


@pytest.fixture
def ws(tmp_path) -> Path:
    """A workspace with one current requirement and two started solutions, ``a`` and ``b`` (no node yet)."""
    folder = tmp_path / "ws"
    folder.mkdir()
    record = design_scope.create_requirement(folder, name="Beam expander")
    design_scope.write_current(folder, record["id"], None)
    for name in ("a", "b"):
        tree.solution_start(name, workspace=folder)
    return folder


def _design(ws: Path) -> str:
    return design_scope.read_current(ws)["requirement"]


def _dead_pid() -> int:
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    return done.pid


def _attempt(channel: Path, case: str, *, design: str | None, solution: str | None = None, started_t: float | None = None,
             pid: int | None = None, session: str | None = None, end: bool = False, **fields) -> int:
    """One attempt as ``live run`` starts it (this process is its wrapper unless ``pid`` names another one)."""
    project = channel.parent / f"{case}.json"
    project.write_text('{"schema": "opensci.project", "case": "%s"}' % case, encoding="utf-8")
    registration = registry.register(channel, case, project, project.read_bytes(), session=session, design=design,
                                     solution=solution)
    writer = registry.AttemptWriter(channel, case, registration.version_id)
    pid = os.getpid() if pid is None else pid
    _alive, token = process_state(pid)
    at, t = registry._stamp(time.time() if started_t is None else started_t)
    n = writer.begin({"session": session, "started_at": at, "started_t": t, "wrapper_pid": pid, "pid": pid,
                      "host": socket.gethostname(), "process_started": token,
                      **registry.design_fields(design, None, solution), **fields})
    assert n is not None
    if end:
        writer.end(exit_code=0, run_dir="/nowhere", execution_outcome="COMPLETED")
    return n


def _solutions(document: dict) -> dict:
    return {entry["name"]: entry for entry in document["solutions"]}


def test_status_lists_the_runs_in_progress_of_each_solution(ws):
    design, channel = _design(ws), ws / ".os-optics" / "live"
    now = time.time()
    first = _attempt(channel, "expander", design=design, solution="a", started_t=now - 30, session="conversation-a")
    registry.AttemptWriter(channel, "expander").beat()  # no attempt claimed: writes nothing
    second = _attempt(channel, "expander", design=design, solution="a", started_t=now - 5)
    _attempt(channel, "asphere", design=design, solution="b", started_t=now - 2, activity="tolerance")
    # kept alive by its heartbeat, although it started long ago
    writer = registry.AttemptWriter(channel, "expander")
    writer.attempt = first
    assert writer.beat(now)
    document = tree.status(workspace=ws)
    found = _solutions(document)
    assert found["a"]["running"] == [
        {"case": "expander", "attempt": second, "started_at": registry.read_attempt(channel, "expander", second)[
            "started_at"]},
        {"case": "expander", "attempt": first, "conversation": "conversation-a",
         "started_at": registry.read_attempt(channel, "expander", first)["started_at"]}]
    assert found["a"]["running_count"] == 2
    [analysis] = found["b"]["running"]
    assert (analysis["case"], analysis["activity"]) == ("asphere", "tolerance") and "conversation" not in analysis
    assert document["unassigned"]["running"] == [] and document["unassigned"]["running_count"] == 0
    # only one solution asked for: its own runs
    only = tree.status(solution="b", workspace=ws)
    assert [entry["name"] for entry in only["solutions"]] == ["b"] and only["solutions"][0]["running_count"] == 1
    assert only["unassigned"]["running_count"] == 0


def test_finished_lost_and_foreign_attempts_are_not_running(ws):
    design, channel = _design(ws), ws / ".os-optics" / "live"
    now = time.time()
    _attempt(channel, "done", design=design, solution="a", end=True)
    _attempt(channel, "gone", design=design, solution="a", pid=_dead_pid())            # its process is gone
    _attempt(channel, "silent", design=design, solution="a", started_t=now - 3600,     # no heartbeat for an hour,
             host="another-machine")                                                    # and no process to ask
    _attempt(channel, "other", design=OTHER, solution="a")                             # another requirement's
    _attempt(channel, "unscoped", design=None)                                         # no requirement at all
    found = _solutions(tree.status(workspace=ws))
    assert found["a"]["running"] == [] and found["a"]["running_count"] == 0
    assert registry.running_attempts(channel, OTHER)[0]["case"] == "other"
    assert registry.running_attempts(channel, "d-ffffffffffff") == []


def test_runs_that_name_no_solution_of_the_tree_are_listed_apart(ws):
    design, channel = _design(ws), ws / ".os-optics" / "live"
    _attempt(channel, "early", design=design)                    # the requirement had no solution yet
    _attempt(channel, "new", design=design, solution="c")        # a solution the tree does not have (yet)
    _attempt(channel, "older", design=design, variant="b")       # an earlier kit's record: its working copy
    document = tree.status(workspace=ws)
    found = _solutions(document)
    assert [item["case"] for item in found["b"]["running"]] == ["older"]
    stray = {item["case"]: item for item in document["unassigned"]["running"]}
    assert set(stray) == {"early", "new"} and document["unassigned"]["running_count"] == 2
    assert stray["new"]["solution"] == "c" and "solution" not in stray["early"]


def test_the_list_is_bounded_and_the_count_exact(ws):
    design, channel = _design(ws), ws / ".os-optics" / "live"
    now = time.time()
    for index in range(tree_api.RUNNING_MAX + 5):
        _attempt(channel, "many", design=design, solution="a", started_t=now - index)
    entry = _solutions(tree.status(workspace=ws))["a"]
    assert len(entry["running"]) == tree_api.RUNNING_MAX and entry["running_count"] == tree_api.RUNNING_MAX + 5
    assert [item["attempt"] for item in entry["running"]] == list(range(1, tree_api.RUNNING_MAX + 1))  # the newest


def test_a_missing_or_damaged_channel_never_fails_the_status(ws, monkeypatch):
    assert _solutions(tree.status(workspace=ws))["a"]["running"] == []  # no channel at all
    channel = ws / ".os-optics" / "live"
    design = _design(ws)
    running = _attempt(channel, "expander", design=design, solution="a")
    folder = channel / "designs"
    (folder / "expander" / "attempts" / "7.json").write_text("{ not json", encoding="utf-8")
    (folder / "expander" / "attempts" / "8.json").write_text('["a list"]', encoding="utf-8")
    (folder / "broken").write_text("a file where a case folder belongs", encoding="utf-8")
    (folder / "empty").mkdir()
    (folder / "Not A Case Id").mkdir()
    entry = _solutions(tree.status(workspace=ws))["a"]
    assert [item["attempt"] for item in entry["running"]] == [running]
    # a channel that is a file, and one the registry cannot read at all
    monkeypatch.setenv(CHANNEL_ENV, str(ws / "p.json"))
    (ws / "p.json").write_text("{}", encoding="utf-8")
    assert _solutions(tree.status(workspace=ws))["a"]["running_count"] == 1
    monkeypatch.setattr(registry, "running_attempts", lambda *a, **k: (_ for _ in ()).throw(OSError("unreadable")))
    document = tree.status(workspace=ws)
    assert _solutions(document)["a"]["running"] == [] and document["unassigned"]["running"] == []


def test_the_channel_the_environment_names_is_read_too(ws, monkeypatch, tmp_path):
    design = _design(ws)
    elsewhere = tmp_path / "orchestrator-channel"
    _attempt(elsewhere, "expander", design=design, solution="a")
    assert _solutions(tree.status(workspace=ws))["a"]["running"] == []
    monkeypatch.setenv(CHANNEL_ENV, str(elsewhere))
    assert _solutions(tree.status(workspace=ws))["a"]["running_count"] == 1


def test_the_workspace_wide_tree_has_no_runs_in_progress(tmp_path):
    """A tree of an earlier kit belongs to no requirement: no attempt names it."""
    workspace = tmp_path / "old"
    synthetic = tf.Synthetic(workspace)
    tf.write_ref(workspace, "main", synthetic.node("one"))
    _attempt(workspace / ".os-optics" / "live", "expander", design=None)
    document = tf.wide.status(workspace=workspace)
    assert [entry["running"] for entry in document["solutions"]] == [[]]
    assert document["unassigned"]["running"] == []


def test_node_status_prints_it_and_takes_no_lock(ws):
    design, channel = _design(ws), ws / ".os-optics" / "live"
    n = _attempt(channel, "expander", design=design, solution="a", session="conversation-a")
    store = tree_api.st.open_store(ws, design=design)
    with store.locked():  # a writer holds the tree's lock: the status is read all the same
        code, out, err = tf.run_node("status", workspace=ws, requirement=None, timeout=120)
    assert code == 0, err
    entry = _solutions(out)["a"]
    assert entry["running"] == [{"case": "expander", "attempt": n, "conversation": "conversation-a",
                                 "started_at": registry.read_attempt(channel, "expander", n)["started_at"]}]
    code, out, err = tf.run_node("status", "--solution", "b", workspace=ws, requirement=None)
    assert code == 0 and out["solutions"][0]["running"] == [], err
