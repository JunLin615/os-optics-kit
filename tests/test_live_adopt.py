"""``python -m os_optics_kit.live.adopt``: a finished ordinary ``os-optics project run`` published into the live channel
without running it again (os-optics-agent#31, Kit side): eligibility, idempotence (also against the ``live run`` that
wrote the run), provenance (conversation, design, variant), the design-mode channel, and the viewer verifying it.

Real Engine runs of a fast case in temporary folders; the user's cache is a temporary folder too."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import pytest

from os_optics_kit.live import registry
from os_optics_kit.live.adopt import adopt_run
from os_optics_kit.live.capture import SESSION_ENVS, run_stream
from os_optics_kit.live.channel import CHANNEL_ENV, file_identity

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "cases" / "detector-measurements" / "project.json"
DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")
D_A = "d-0a0a0a0a0a0a"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    """No host variables of the machine running the tests; the user's cache (cache channels, run-dir locks) is a
    temporary folder."""
    for name in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, "OS_OPTICS_KIT_LIVE_AGENT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))


def _engine(project: Path, out_dir: Path) -> Path:
    pytest.importorskip("os_optics")
    done = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(project), "--out-dir", str(out_dir)],
                          capture_output=True, text=True, timeout=300)
    assert done.returncode in (0, 1, 2, 3), done.stderr[-2000:]
    return out_dir


@pytest.fixture(scope="module")
def finished(tmp_path_factory):
    """One finished ordinary run of the detector case: ``(project, run_dir)`` (copied by each test that needs one)."""
    base = tmp_path_factory.mktemp("adopt-run")
    project = base / "p.json"
    shutil.copyfile(PROJECT, project)
    return project, _engine(project, base / "run")


def _workspace(tmp_path: Path, finished, name: str = "run1") -> tuple[Path, Path, Path]:
    """A workspace folder holding the Project and a copy of the finished run (times kept): ``(ws, project, run)``."""
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    project = ws / "p.json"
    shutil.copyfile(finished[0], project)
    run = ws / "runs" / name
    shutil.copytree(finished[1], run)
    return ws, project, run


def _unbound(tmp_path: Path, **extra: str) -> dict:
    return {CHANNEL_ENV: str(tmp_path / "channel"), "DSH_OSO_ROOT_SESSION_ID": "conversation-a", **extra}


def _bound(ws: Path, design: str = D_A, **extra: str) -> dict:
    return {"DSH_OSO_DESIGN_ID": design, "DSH_OSO_DESIGN_WORKSPACE": str(ws), "DSH_OSO_ROOT_SESSION_ID": "conversation-a",
            **extra}


def test_adopt_publishes_a_finished_run_once_as_an_attempt_bound_to_its_result(tmp_path, finished):
    ws, project, run = _workspace(tmp_path, finished)
    env = _unbound(tmp_path, OS_OPTICS_KIT_LIVE_AGENT="lead")
    first = adopt_run(run, project, environ=env)
    assert first["status"] == "PUBLISHED" and first["attempt"] == 1 and "design" not in first, first
    channel = tmp_path / "channel"
    case = first["case"]
    doc = registry.read_attempt(channel, case, 1)
    end = registry.read_end(channel, case, 1)
    assert doc["session"] == "conversation-a" and doc["agent"] == "lead" and doc["adopted"] is True, doc
    assert doc["run_dir"] == run.resolve().as_posix() and doc["project"] == project.resolve().as_posix()
    assert "design" not in doc and "pid" not in doc and "wrapper_pid" not in doc, doc
    assert end["run_manifest"] == file_identity(run / "manifest.json") and end["input_binding"] == "exact", end
    assert end["exit_code"] in (0, 1, 2, 3) and end["execution_outcome"] == "COMPLETED", end
    # the run's own time, not the publication's
    assert abs(end["finished_t"] - (run / "manifest.json").stat().st_mtime) < 0.01, end
    assert registry.result_state(end, end["run_dir"], doc) == "recorded"
    assert registry.attempt_status(doc, end, None, now=time.time())["status"] == "finished"
    # idempotent: a second publication (automatic, then explicit) finds it
    again = adopt_run(run, project, environ=env)
    assert again == {"status": "ALREADY", "case": case, "attempt": 1}, again
    assert registry.attempt_numbers(channel, case) == [1]
    # a later run into the same directory is another result: published as the next attempt of the same version
    _engine(project, run)
    later = adopt_run(run, project, environ=env)
    assert later["status"] == "PUBLISHED" and later["case"] == case and later["attempt"] == 2, later
    assert registry.read_attempt(channel, case, 2)["version_id"] == doc["version_id"]
    assert registry.result_state(registry.read_end(channel, case, 1), run.as_posix(),
                                 registry.read_attempt(channel, case, 1)) == "replaced"


def test_a_publication_does_not_read_the_channels_history(tmp_path, finished, monkeypatch):
    """kit#202: only end files that may be about this run are read, whatever the channel holds from before it."""
    _ws, project, run = _workspace(tmp_path, finished)
    env = _unbound(tmp_path)
    channel = tmp_path / "channel"
    first = adopt_run(run, project, environ=env)
    ends = registry._attempts_dir(channel, first["case"])
    old = (run / "manifest.json").stat().st_mtime - 3600
    for n in range(2, 40):
        doc = {**registry.read_end(channel, first["case"], 1), "attempt": n, "run_dir": "/elsewhere"}
        path = ends / f"end-{n}.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        os.utime(path, (old, old))
    read, real = [], registry.read_end
    monkeypatch.setattr(registry, "read_end", lambda c, case, n: read.append(n) or real(c, case, n))
    again = adopt_run(run, project, environ=env)
    assert again == {"status": "ALREADY", "case": first["case"], "attempt": 1}, again
    assert set(read) == {1}, read


def test_adopt_without_a_project_registers_the_runs_own_copy(tmp_path, finished):
    _ws, _project, run = _workspace(tmp_path, finished)
    found = adopt_run(run, environ=_unbound(tmp_path))
    assert found["status"] == "PUBLISHED", found
    doc = registry.read_attempt(tmp_path / "channel", found["case"], found["attempt"])
    assert doc["project"] == (run / "project.json").resolve().as_posix()


def test_adopt_in_design_mode_records_the_design_and_uses_the_workspace_channel(tmp_path, finished):
    """Bound: the design and variant on the case, version and attempt; the bound workspace's own channel (created,
    though the workspace has no workspace-wide tree), never a cache channel; and a case of the design's own."""
    ws, project, run = _workspace(tmp_path, finished)
    found = adopt_run(run, project, environ=_bound(ws, DSH_OSO_DESIGN_VARIANT="wider"))
    assert found["status"] == "PUBLISHED" and found["design"] == D_A, found
    channel = ws / ".os-optics" / "live"
    case = found["case"]
    assert registry.read_case(channel, case)["design"] == D_A
    doc = registry.read_attempt(channel, case, found["attempt"])
    assert (doc["design"], doc["variant"]) == (D_A, "wider"), doc
    version = registry.read_versions(channel, case)[doc["version_id"]]
    assert (version["design"], version["variant"]) == (D_A, "wider"), version
    assert not (tmp_path / "user-cache" / "os-optics-kit" / "live").exists()
    # an unbound publication of the same Project takes another case (not the design's)
    other = adopt_run(_workspace(tmp_path, finished, "run2")[2], project,
                      environ={CHANNEL_ENV: str(channel)})
    assert other["status"] == "PUBLISHED" and other["case"] != case and "design" not in other, other
    assert "design" not in registry.read_case(channel, other["case"])
    # live case list (bound, no --channel) reads the design's channel
    listing = subprocess.run([sys.executable, "-m", "os_optics_kit", "live", "case", "list"], capture_output=True,
                             text=True, timeout=120, env={**os.environ, **_bound(ws)})
    assert listing.returncode == 0, listing.stderr
    cases = {c["case_key"]: c for c in json.loads(listing.stdout)["cases"]}
    assert cases[case]["design"] == D_A and "design" not in cases[other["case"]], cases


def _edit_json(path: Path, change) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    change(doc)
    path.write_text(json.dumps(doc, indent=1), encoding="utf-8")


def test_adopt_skips_every_run_that_is_not_a_current_result(tmp_path, finished):
    """The eligibility matrix: each refusal names its reason, publishes nothing and never raises."""
    ws, project, run = _workspace(tmp_path, finished)
    env = _unbound(tmp_path)
    channel = tmp_path / "channel"

    def copy(name: str) -> Path:
        return _workspace(tmp_path, finished, name)[2]

    empty = ws / "runs" / "empty"
    empty.mkdir(parents=True)
    assert adopt_run(empty, project, environ=env) == {"status": "SKIPPED", "reason": "no-manifest"}
    assert adopt_run(ws / "runs" / "missing", project, environ=env)["reason"] == "no-manifest"
    assert adopt_run(project, project, environ=env)["reason"] == "no-manifest"   # a file, not a run directory
    cancelled = copy("cancelled")
    _edit_json(cancelled / "simulation_result.json", lambda d: d["outcome"]["execution"].update(outcome="CANCELLED"))
    assert adopt_run(cancelled, project, environ=env)["reason"] == "cancelled"
    failed = copy("failed")
    _edit_json(failed / "simulation_result.json", lambda d: d["outcome"]["execution"].update(outcome="FAILED"))
    assert adopt_run(failed, project, environ=env)["reason"] == "failed"
    unknown = copy("unknown")
    (unknown / "simulation_result.json").unlink()
    assert adopt_run(unknown, project, environ=env)["reason"] == "no-outcome"
    sceneless = copy("sceneless")
    for name in ("optical_scene.json", "optical_scene.glb"):
        (sceneless / name).unlink()
    assert adopt_run(sceneless, project, environ=env)["reason"] == "no-scene"
    torn = copy("torn")
    _edit_json(torn / "project.json", lambda d: d.update(name="other"))
    assert adopt_run(torn, project, environ=env)["reason"] == "inconsistent"
    scratch = ws / ".os-optics" / "work" / "run"
    shutil.copytree(finished[1], scratch)
    assert adopt_run(scratch, project, environ=env)["reason"] == "scratch"
    edited = tmp_path / "edited.json"
    shutil.copyfile(project, edited)
    _edit_json(edited, lambda d: d["components"][0].update(instance_id=d["components"][0]["instance_id"] + "X"))
    assert adopt_run(run, edited, environ=env)["reason"] == "stale"   # the Project changed since the run
    # bound: a run (or Project) outside the bound workspace is another workspace's; a malformed binding refuses
    other_ws = tmp_path / "other-ws"
    other_ws.mkdir()
    assert adopt_run(run, project, environ=_bound(other_ws)) == {"status": "SKIPPED", "reason": "foreign",
                                                                 "design": D_A}
    assert adopt_run(run, edited, environ=_bound(ws))["reason"] == "foreign"
    assert adopt_run(run, project, environ=_bound(ws, "Not A Design"))["reason"] == "refused:DESIGN_ID_INVALID"
    assert not channel.exists() and not (ws / ".os-optics" / "live").exists()   # nothing was published
    # and the run itself publishes
    assert adopt_run(run, project, environ=env)["status"] == "PUBLISHED"


@pytest.fixture(scope="module")
def unmet(tmp_path_factory):
    """One finished run of the detector case with a target it misses (signal power 2 mW, the run gives 0.5 mW): the
    Engine completes it and exits 1 under the requirements contract. ``(project, run_dir)``."""
    pytest.importorskip("os_optics")
    base = tmp_path_factory.mktemp("adopt-unmet")
    project = base / "p.json"
    doc = json.loads(PROJECT.read_text(encoding="utf-8"))
    target = next(t for t in doc["targets"] if t["target_id"] == "signal_power")
    target["target_value"] = 0.002
    project.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(project), "--out-dir",
                           str(base / "run"), "--status-contract", "requirements"], capture_output=True, text=True,
                          timeout=300)
    assert done.returncode == 1, done.stderr[-2000:]
    return project, base / "run"


def test_adopt_publishes_a_completed_run_whose_target_is_not_met(tmp_path, unmet):
    """Round 9 (gap 3b): a run that completed and missed a target (exit 1, manifest valid) is the run's result: it is
    published, with the missed target's exit code on its end record; the same run directory failed or cancelled, or
    without its manifest, or not of its Project, is not."""
    ws, project, run = _workspace(tmp_path, unmet)
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"]["validation_status"] == "FAIL"
    assert json.loads((run / "simulation_result.json").read_text(encoding="utf-8"))["outcome"]["execution"][
        "outcome"] == "COMPLETED"
    env = _unbound(tmp_path)
    channel = tmp_path / "channel"

    def copy(name: str) -> Path:
        return _workspace(tmp_path, unmet, name)[2]

    failed = copy("failed")
    _edit_json(failed / "simulation_result.json", lambda d: d["outcome"]["execution"].update(outcome="FAILED"))
    cancelled = copy("cancelled")
    _edit_json(cancelled / "simulation_result.json", lambda d: d["outcome"]["execution"].update(outcome="CANCELLED"))
    unfinished = copy("unfinished")
    (unfinished / "manifest.json").unlink()
    torn = copy("torn")
    _edit_json(torn / "project.json", lambda d: d.update(name="other"))
    assert [adopt_run(r, project, environ=env).get("reason") for r in (failed, cancelled, unfinished, torn)] == \
        ["failed", "cancelled", "no-manifest", "inconsistent"]
    assert not channel.exists()
    found = adopt_run(run, project, environ=env)
    assert found["status"] == "PUBLISHED", found
    end = registry.read_end(channel, found["case"], found["attempt"])
    assert (end["exit_code"], end["execution_outcome"]) == (1, "COMPLETED"), end
    assert end["run_manifest"] == file_identity(run / "manifest.json")
    doc = registry.read_attempt(channel, found["case"], found["attempt"])
    assert registry.result_state(end, end["run_dir"], doc) == "recorded"


def test_adopt_in_a_working_folder_publishes_its_own_runs_only(tmp_path, finished):
    """Round 9 (Decision 1): a working copy's runs live in its working folder (``DSH_OSO_DESIGN_DIR``); they publish
    with the binding's design and variant into the workspace's channel, and nothing is created in the folder. A run of
    another working copy's folder is foreign; a Project elsewhere in the workspace (a user input) is not."""
    ws = tmp_path / "ws"
    mine = ws / "designs" / "lens-a-0a0a" / "variants" / "wide"
    other = ws / "designs" / "lens-b-0b0b" / "main"
    for folder in (mine, other):
        folder.mkdir(parents=True)
    project = mine / "p.json"
    shutil.copyfile(finished[0], project)
    run = mine / "runs" / "r1"
    shutil.copytree(finished[1], run)
    theirs = other / "run"
    shutil.copytree(finished[1], theirs)
    inputs = ws / "inputs" / "p.json"
    inputs.parent.mkdir()
    shutil.copyfile(finished[0], inputs)
    env = _bound(ws, DSH_OSO_DESIGN_VARIANT="wide", DSH_OSO_DESIGN_DIR=str(mine))
    assert adopt_run(theirs, project, environ=env) == {"status": "SKIPPED", "reason": "foreign", "design": D_A}
    found = adopt_run(run, project, environ=env)
    assert found["status"] == "PUBLISHED" and found["design"] == D_A, found
    doc = registry.read_attempt(ws / ".os-optics" / "live", found["case"], found["attempt"])
    assert (doc["design"], doc["variant"], doc["run_dir"]) == (D_A, "wide", run.resolve().as_posix()), doc
    again = mine / "runs" / "r2"
    shutil.copytree(finished[1], again)
    assert adopt_run(again, inputs, environ=env)["status"] == "PUBLISHED"
    assert not any(part == ".os-optics" for p in mine.rglob("*") for part in p.relative_to(mine).parts)
    assert not (other / ".os-optics").exists()


def test_adopt_after_a_live_run_of_the_same_run_finds_it(tmp_path, finished):
    """A ``live run`` publishes its own run; an adoption of that run directory (the host's automatic one) is ALREADY,
    with the live run's case and attempt; after an ordinary rerun there, it publishes the new result."""
    pytest.importorskip("os_optics")
    ws, project, _run = _workspace(tmp_path, finished)
    channel = tmp_path / "channel"
    run = ws / "runs" / "live"
    err = io.StringIO()
    code = run_stream(project, run, channel=channel, session="conversation-a", stdout=io.StringIO(), stderr=err)
    assert code in (0, 1, 2, 3), err.getvalue()
    live = next(json.loads(line)["live"] for line in err.getvalue().splitlines() if line.startswith('{"live"'))
    found = adopt_run(run, project, environ=_unbound(tmp_path))
    assert found == {"status": "ALREADY", "case": live["case"], "attempt": live["attempt"]}, found
    _engine(project, run)
    after = adopt_run(run, project, environ=_unbound(tmp_path))
    assert after["status"] == "PUBLISHED" and after["case"] == live["case"], after


def test_concurrent_adoptions_publish_one_attempt(tmp_path, finished):
    ws, project, run = _workspace(tmp_path, finished)
    env = _unbound(tmp_path)
    results: list[dict] = []
    threads = [threading.Thread(target=lambda: results.append(adopt_run(run, project, environ=env))) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert sorted(r["status"] for r in results) == ["ALREADY", "ALREADY", "ALREADY", "PUBLISHED"], results
    assert len({(r["case"], r["attempt"]) for r in results}) == 1, results


def test_module_entry_point_prints_one_json_line(tmp_path, finished):
    ws, project, run = _workspace(tmp_path, finished)
    env = {**os.environ, **_unbound(tmp_path)}
    cmd = [sys.executable, "-m", "os_optics_kit.live.adopt"]
    done = subprocess.run([*cmd, str(run), "--project", str(project)], capture_output=True, text=True, timeout=120,
                          env=env)
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["status"] == "PUBLISHED", done.stdout
    again = subprocess.run([*cmd, str(run)], capture_output=True, text=True, timeout=120, env=env)
    assert again.returncode == 0 and json.loads(again.stdout)["status"] in ("ALREADY", "PUBLISHED"), again.stdout
    skipped = subprocess.run([*cmd, str(ws)], capture_output=True, text=True, timeout=120, env=env)
    assert skipped.returncode == 0 and json.loads(skipped.stdout) == {"status": "SKIPPED", "reason": "no-manifest"}
    usage = subprocess.run([*cmd], capture_output=True, text=True, timeout=120, env=env)
    assert usage.returncode == 2 and usage.stdout == "" and json.loads(usage.stderr)["error"]["code"] == "USAGE"
    # no new public command or flag: the Kit's CLI help does not name it
    helped = subprocess.run([sys.executable, "-m", "os_optics_kit", "live", "--help"], capture_output=True, text=True,
                            timeout=120, env=env)
    assert "adopt" not in helped.stdout


def test_the_viewer_verifies_an_adopted_run(tmp_path, finished):
    """The hub takes an adopted attempt like a live run's: pending, then verified, with its design forwarded."""
    from os_optics_kit.viewer import LocalViewerServer, ViewerSession, resolve_target

    ws, project, run = _workspace(tmp_path, finished)
    found = adopt_run(run, project, environ=_bound(ws, DSH_OSO_DESIGN_VARIANT="wider"))
    assert found["status"] == "PUBLISHED", found
    channel = ws / ".os-optics" / "live"
    with ViewerSession(resolve_target(PROJECT), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, port=0, live_channel=channel, stream_poll_interval=0.2) as server:
            hub = server.live_hub
            deadline = time.monotonic() + 120
            while True:
                state = hub.state()
                case = next(c for c in state["cases"] if c["case_key"] == found["case"])
                att = case["attempts"][0]
                if att["result_state"] == "verified" or time.monotonic() > deadline:
                    break
                time.sleep(0.2)
            assert att["result_state"] == "verified", att
            assert att["snapshot"]["is_current_result"] is True, att["snapshot"]
            assert (att["design"], att["variant"], att["session"]) == (D_A, "wider", "conversation-a"), att
            assert case["design"] == D_A and case["designs"] == [D_A], case
            assert case["versions"][0]["design"] == D_A and case["versions"][0]["variant"] == "wider"
