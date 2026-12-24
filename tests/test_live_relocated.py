"""A workspace that is moved, or copied into a new one, keeps its Live results (``registry.former_workspace``): the
records name absolute paths, the runs lie where the workspace lies now, and their identity decides as before."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import queue
import shutil
from unittest import mock

import pytest

from os_optics_kit.live import adopt, hub, registry
from os_optics_kit.live.capture import SESSION_ENVS
from os_optics_kit.live.channel import CHANNEL_ENV, workspace_channel
from os_optics_kit.live.provider import FED_ENV

DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    for name in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, FED_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))


def _run(run: Path, project: bytes, note: str = "") -> None:
    """A finished run of ``project`` as the Engine leaves it (what the live channel reads of one)."""
    shutil.rmtree(run, ignore_errors=True)
    run.mkdir(parents=True)
    (run / "project.json").write_bytes(project)
    (run / "optical_scene.json").write_text("{}", encoding="utf-8")
    (run / "simulation_result.json").write_text(json.dumps({"execution": {"outcome": "COMPLETED"}}), encoding="utf-8")
    (run / "manifest.json").write_text(json.dumps({"note": note, "status": {"validation_status": "PASS"}, "files": [
        {"role": "project", "name": "project.json", "sha256": hashlib.sha256(project).hexdigest()}]}),
        encoding="utf-8")


@pytest.fixture
def old(tmp_path) -> Path:
    """A workspace with one published run, ``runs/r1`` of ``lens/p.json``."""
    ws = tmp_path / "old" / "ws"
    (ws / ".os-optics" / "designs").mkdir(parents=True)
    (ws / "lens").mkdir()
    (ws / "lens" / "p.json").write_text('{"schema": "opensci.project"}', encoding="utf-8")
    _run(ws / "runs" / "r1", (ws / "lens" / "p.json").read_bytes())
    assert adopt.adopt_run(ws / "runs" / "r1", ws / "lens" / "p.json")["status"] == "PUBLISHED"
    return ws


def _seen(ws: Path) -> tuple[dict, dict, hub.LiveHub]:
    """The one attempt as the Viewer and as ``live case`` show it."""
    home = mock.Mock()
    home.state.subscribe.return_value = queue.Queue()
    home.state.envelope.return_value = {}
    live = hub.LiveHub(workspace_channel(ws), home)
    live._plan_locked = lambda: None  # type: ignore[method-assign]  # no session builds: only what the hub reads
    try:
        live.poll_once()
        [case] = live.state()["cases"]
        [attempt] = case["attempts"]
        [entry] = registry.case_attempts(workspace_channel(ws), case["case_key"])
        return attempt, entry, live
    finally:
        live.close()


def _files(folder: Path) -> dict[str, tuple[int, bytes]]:
    return {path.relative_to(folder).as_posix(): (path.stat().st_mtime_ns, path.read_bytes())
            for path in sorted(folder.rglob("*")) if path.is_file()}


@pytest.mark.parametrize("source_left", [False, True])
def test_a_relocated_run_is_still_its_attempts_result(tmp_path, old, source_left):
    new = tmp_path / "new" / "place"
    new.parent.mkdir()
    if source_left:
        shutil.copytree(old, new)
    else:
        old.rename(new)
    before = _files(old) if source_left else {}
    attempt, entry, live = _seen(new)
    assert (attempt["result_state"], entry["result"]) == ("pending", "recorded")  # (pending: still to be verified)
    assert attempt["run_dir"] == entry["run_dir"] == (new / "runs" / "r1").as_posix()
    assert attempt["project"] == (new / "lens" / "p.json").as_posix()
    # the command to run it again names nothing of the old place
    code, answer = live.recompute(attempt["attempt_key"].rpartition("/")[0], attempt["attempt"])
    assert code == "ok" and answer is not None and old.as_posix() not in answer["command"]
    assert answer["run_dir"] == (new / "runs" / "r1-recomputed").as_posix()
    assert adopt.adopt_run(new / "runs" / "r1", new / "lens" / "p.json")["status"] == "ALREADY"
    if source_left:
        assert _files(old) == before


@pytest.mark.parametrize("source_left", [False, True])
def test_a_run_replaced_after_the_move_is_replaced(tmp_path, old, source_left):
    new = tmp_path / "new"
    if source_left:
        shutil.copytree(old, new)
    else:
        old.rename(new)
    _run(new / "runs" / "r1", (new / "lens" / "p.json").read_bytes(), "another run")
    attempt, entry, _live = _seen(new)
    assert (attempt["result_state"], entry["result"]) == ("replaced", "replaced")
    assert attempt["result_reasons"] == []  # another run is there; none at all would be RUN_MISSING
    assert attempt["run_dir"] == (new / "runs" / "r1").as_posix()


def test_a_run_missing_after_the_move_is_missing(tmp_path, old):
    new = tmp_path / "new"
    old.rename(new)
    shutil.rmtree(new / "runs")
    attempt, _entry, _live = _seen(new)
    assert (attempt["result_state"], attempt["result_reasons"]) == ("replaced", ["RUN_MISSING"])


def test_an_older_place_that_may_not_be_read_is_no_error(tmp_path, old):
    """The workspace of another account: its folder is there, and closed."""
    new = tmp_path / "new"
    old.rename(new)
    old.parent.chmod(0)
    try:
        attempt, entry, _live = _seen(new)
    finally:
        old.parent.chmod(0o700)
    assert (attempt["result_state"], entry["result"]) == ("pending", "recorded")
    assert attempt["run_dir"] == (new / "runs" / "r1").as_posix()


def test_a_run_in_another_workspace_with_a_case_of_the_same_name_stays_there(tmp_path, old):
    """Case ids and attempt numbers repeat from workspace to workspace: only the same record is the same attempt."""
    other = tmp_path / "other"
    shutil.copytree(old, other)
    shutil.rmtree(workspace_channel(old))
    _run(other / "runs" / "r2", (old / "lens" / "p.json").read_bytes(), "far")
    assert adopt.adopt_run(other / "runs" / "r2", old / "lens" / "p.json")["status"] == "PUBLISHED"
    assert registry.list_case_ids(workspace_channel(other)) == registry.list_case_ids(workspace_channel(old))
    attempt, entry, _live = _seen(old)
    assert (attempt["result_state"], entry["result"]) == ("pending", "recorded")
    assert attempt["run_dir"] == (other / "runs" / "r2").as_posix()


def test_a_run_outside_its_workspace_stays_where_it_was_recorded(tmp_path, old):
    """Not every path outside the workspace is one of a former place, also where the workspace has one like it."""
    project = (old / "lens" / "p.json").read_bytes()
    shutil.rmtree(workspace_channel(old))
    outside = tmp_path / "scratch" / "runs" / "r1"
    _run(outside, project, "outside")
    assert adopt.adopt_run(outside, old / "lens" / "p.json")["status"] == "PUBLISHED"
    attempt, entry, _live = _seen(old)
    assert (attempt["result_state"], entry["result"]) == ("pending", "recorded")
    assert attempt["run_dir"] == outside.as_posix()
