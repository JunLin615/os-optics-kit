"""``python -m os_optics_kit.live.auto``: a product's ``os-optics`` command whose ordinary ``project run`` feeds the
live channel while it runs, and is otherwise the Engine's own command.

The command-line reading and the fall-backs need no Engine; the last tests run a fast case for real, in temporary
folders (the user's cache is a temporary folder too)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from os_optics_kit.live import auto, registry
from os_optics_kit.live.adopt import adopt_run
from os_optics_kit.live.capture import SESSION_ENVS
from os_optics_kit.live.channel import CHANNEL_ENV

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "cases" / "detector-measurements" / "project.json"
DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")
ON = {auto.AUTO_ENV: "1"}


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    for name in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, "OS_OPTICS_KIT_LIVE_AGENT", auto.AUTO_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))


# ------------------------------------------------------------------------------------------- reading the command line

@pytest.mark.parametrize("argv, expected", [
    (["project", "run", "p.json", "--out-dir", "runs/a"], ("p.json", "runs/a", [])),
    (["project", "run", "--out-dir=runs/a", "p.json"], ("p.json", "runs/a", [])),
    (["project", "run", "p.json", "--out-dir", "r", "--ray-data", "summary", "--no-preflight", "--configuration=c1"],
     ("p.json", "r", ["--ray-data", "summary", "--no-preflight", "--configuration", "c1"])),
    (["project", "run", "--status-contract", "requirements", "a b/p.json", "--out-dir", "a b/run 1"],
     ("a b/p.json", "a b/run 1", ["--status-contract", "requirements"])),
    # a caller that asked for no progress output is fed all the same: it reads none either way
    (["project", "run", "p.json", "--out-dir", "r", "--progress", "none"], ("p.json", "r", [])),
    (["project", "run", "p.json", "--progress=auto", "--out-dir", "r", "--no-preflight"],
     ("p.json", "r", ["--no-preflight"])),
])
def test_a_plain_run_with_a_run_directory_is_wrapped(argv, expected):
    assert auto.plan(argv, ON) == expected


@pytest.mark.parametrize("argv", [
    ["project", "run", "p.json"],                                        # no run directory: nothing to show
    ["project", "run", "p.json", "--out-dir", "r", "--progress", "json"],  # the caller reads the progress itself
    ["project", "run", "p.json", "--out-dir", "r", "--progress=text"],
    ["project", "run", "p.json", "--out-dir", "r", "--progress"],
    ["project", "run", "p.json", "--out-dir", "r", "-o", "summary.json"],
    ["project", "run", "p.json", "--out-dir", "r", "--help"],
    ["project", "run", "p.json", "--out", "r"],                          # an abbreviation: the Engine's to read
    ["project", "run", "p.json", "--out-dir", "r", "--newer-option", "x"],
    ["project", "run", "p.json", "q.json", "--out-dir", "r"],
    ["project", "run", "p.json", "--out-dir", "r", "--out-dir", "s"],
    ["project", "run", "p.json", "--out-dir"],
    ["project", "run", "--out-dir", "r"],
    ["project", "check", "p.json"],
    ["doctor"],
    ["--version"],
    [],
])
def test_any_other_command_line_is_left_to_the_engine(argv):
    assert auto.plan(argv, ON) is None


@pytest.mark.parametrize("value", [None, "", "0", "false", "No", " off "])
def test_nothing_is_wrapped_unless_the_environment_asks(value):
    environ = {} if value is None else {auto.AUTO_ENV: value}
    assert auto.plan(["project", "run", "p.json", "--out-dir", "r"], environ) is None


# ------------------------------------------------------------------------------------------- fall-backs

@pytest.fixture
def calls(monkeypatch):
    """main() with the Engine and the feed replaced: what each was asked."""
    seen = {"engine": [], "live": []}
    monkeypatch.setattr(auto, "_engine", lambda argv: seen["engine"].append(list(argv)) or 7)
    return seen


def test_without_the_request_every_command_is_the_engines(calls, monkeypatch):
    monkeypatch.setattr(auto, "_live", lambda *a: pytest.fail("no feed was asked for"))
    assert auto.main(["project", "run", "p.json", "--out-dir", "r"]) == 7
    assert calls["engine"] == [["project", "run", "p.json", "--out-dir", "r"]]


def test_a_wrapped_run_returns_the_engines_exit_code_and_starts_no_second_engine(calls, monkeypatch):
    monkeypatch.setenv(auto.AUTO_ENV, "1")
    monkeypatch.setattr(auto, "_live", lambda *a: calls["live"].append(a) or 2)
    assert auto.main(["project", "run", "p.json", "--out-dir", "r", "--no-preflight"]) == 2
    assert calls == {"engine": [], "live": [("p.json", "r", ["--no-preflight"])]}


def test_a_feed_that_refuses_before_anything_started_leaves_the_run_to_the_engine(calls, monkeypatch, tmp_path):
    """A missing Project is the Engine's error to report; a busy run directory must not cost the run. ``run_stream`` raises LiveRunError for each before it starts anything."""
    monkeypatch.setenv(auto.AUTO_ENV, "1")
    argv = ["project", "run", str(tmp_path / "missing.json"), "--out-dir", str(tmp_path / "run")]
    assert auto.main(argv) == 7  # INPUT_NOT_FOUND from the real run_stream
    assert calls["engine"] == [argv]
    assert not (tmp_path / "run").exists()


def test_the_wrappers_own_lines_are_not_printed(monkeypatch, tmp_path, capsys):
    from os_optics_kit.live import capture

    def fake_run_stream(project, out_dir, *, engine_args, notices, **rest):
        print(json.dumps({"live": {"case": "x"}}), file=notices, flush=True)
        capture._warn(notices, "LIVE_CHANNEL_UNWRITABLE", "no")
        return 0

    monkeypatch.setenv(auto.AUTO_ENV, "1")
    monkeypatch.setattr(capture, "run_stream", fake_run_stream)
    assert auto.main(["project", "run", "p.json", "--out-dir", "r"]) == 0
    assert capsys.readouterr() == ("", "")


# ------------------------------------------------------------------------------------------- real runs

def _module(argv, cwd, env):
    return subprocess.run([sys.executable, "-m", "os_optics_kit.live.auto", *argv], cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", timeout=600, env=env)


def test_an_ordinary_run_is_fed_live_and_reads_like_the_engines(tmp_path):
    """The same command line twice: once as the Engine's, once with the request. Same exit code, same kind of summary
    on stdout, the Engine's stderr only; and the channel holds an attempt with progress records, which the host's
    later adoption of that run finds published."""
    pytest.importorskip("os_optics")
    ws = tmp_path / "ws"
    ws.mkdir()
    shutil.copyfile(PROJECT, ws / "p.json")
    channel = tmp_path / "channel"
    env = {**os.environ, CHANNEL_ENV: str(channel), "DSH_OSO_ROOT_SESSION_ID": "conversation-a"}
    plain = _module(["project", "run", "p.json", "--out-dir", "runs/plain"], ws, env)
    assert plain.returncode in (0, 1, 2, 3), plain.stderr[-2000:]
    assert not channel.exists()
    fed = _module(["project", "run", "p.json", "--out-dir", "runs/fed"], ws, {**env, auto.AUTO_ENV: "1"})
    assert fed.returncode == plain.returncode, fed.stderr[-2000:]
    assert fed.stderr == plain.stderr
    assert '"live"' not in fed.stderr and '"warning"' not in fed.stderr
    assert sorted(json.loads(fed.stdout)) == sorted(json.loads(plain.stdout))
    assert ".live-" not in fed.stdout  # the private copy the Engine ran is named as the Project
    assert [p.name for p in ws.iterdir() if p.name != "runs"] == ["p.json"]  # and is gone
    events = list(channel.rglob("events-*.jsonl"))
    assert len(events) == 1 and events[0].read_text(encoding="utf-8").strip(), events
    records = [json.loads(line) for line in events[0].read_text(encoding="utf-8").splitlines()]
    end = json.loads(next(channel.rglob("end-*.json")).read_text(encoding="utf-8"))
    assert end["events"] == len(records) > 0 and end["input_binding"] == "exact"
    found = adopt_run(ws / "runs" / "fed", ws / "p.json",
                      environ={CHANNEL_ENV: str(channel), "DSH_OSO_ROOT_SESSION_ID": "conversation-a"})
    assert found["status"] == "ALREADY", found


def test_an_edit_whose_base_is_gone_is_still_fed(tmp_path):
    """kit#205: the run was dropped from the Live page without a word. It is an attempt of a version of unknown
    ancestry, and still reads like the Engine's."""
    pytest.importorskip("os_optics")
    shutil.copyfile(PROJECT, tmp_path / "p.json")
    (tmp_path / "p.changes.json").write_text(json.dumps({
        "kind": "os-optics-kit.edit", "ops": [], "base": {"document_sha256": "0" * 64, "file": "gone.json"},
        "output": {"sha256": hashlib.sha256((tmp_path / "p.json").read_bytes()).hexdigest()}}), encoding="utf-8")
    channel = tmp_path / "channel"
    done = _module(["project", "run", "p.json", "--out-dir", "run"], tmp_path,
                   {**os.environ, CHANNEL_ENV: str(channel), auto.AUTO_ENV: "1"})
    assert done.returncode in (0, 1, 2, 3) and '"warning"' not in done.stderr, done.stderr[-2000:]
    [case_id] = registry.list_case_ids(channel)
    [version] = registry.read_versions(channel, case_id).values()
    assert (version["parent"], version["parent_basis"]) == (None, "unknown")
    assert version["changes"]["base_document_sha256"] == "0" * 64
    assert registry.read_end(channel, case_id, 1)["events"] > 0


def test_other_commands_pass_through_unchanged(tmp_path):
    pytest.importorskip("os_optics")
    env = {**os.environ, auto.AUTO_ENV: "1"}
    version = _module(["--version"], tmp_path, env)
    direct = subprocess.run([sys.executable, "-m", "os_optics", "--version"], cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8", timeout=120, env=env)
    assert (version.returncode, version.stdout.split()[1:]) == (direct.returncode, direct.stdout.split()[1:])
    assert version.stdout.startswith("os-optics ")
    bad = _module(["project", "run", str(tmp_path / "missing.json"), "--out-dir", str(tmp_path / "r")], tmp_path, env)
    assert bad.returncode not in (0, 1, 2, 3) and bad.stdout + bad.stderr  # the Engine's own refusal


# ------------------------------------------------------------------------------------------- the Kit's own runs

def test_the_kits_own_runs_take_the_feed_only_where_asked(monkeypatch):
    from os_optics_kit import cases

    monkeypatch.setattr(cases, "engine_command", lambda: ["python", "-m", "os_optics"])
    assert auto.engine_module({}) == "os_optics" and auto.fed_run("p.json", "r", environ={}) is None
    assert cases.run_command({}) == ["python", "-m", "os_optics"]
    assert cases.run_command(ON) == ["python", "-m", "os_optics_kit.live.auto"]


def test_edit_run_is_fed_live_and_reports_what_it_reported(tmp_path, monkeypatch):
    """``os-optics-kit edit ... --run RUN``: the same result document with and without the request, and with it the
    run is an attempt with progress records on the channel (it was not on the Live page at all)."""
    pytest.importorskip("os_optics")
    from os_optics_kit import edit_project

    ws = tmp_path / "ws"
    ws.mkdir()
    shutil.copyfile(PROJECT, ws / "p.json")
    channel = tmp_path / "channel"
    monkeypatch.setenv(CHANNEL_ENV, str(channel))
    plain = edit_project.run_edited(ws / "p.json", ws / "runs" / "plain")
    assert not channel.exists()
    monkeypatch.setenv(auto.AUTO_ENV, "1")
    fed = edit_project.run_edited(ws / "p.json", ws / "runs" / "fed")
    assert {k: v for k, v in fed.items() if k not in ("run_dir", "identity")} == \
        {k: v for k, v in plain.items() if k not in ("run_dir", "identity")}
    assert fed["reused"] is False
    end = json.loads(next(channel.rglob("end-*.json")).read_text(encoding="utf-8"))
    assert end["events"] > 0 and end["input_binding"] == "exact", end
    again = edit_project.run_edited(ws / "p.json", ws / "runs" / "fed")  # a current run is reused: no second attempt
    assert again["reused"] is True and len(list(channel.rglob("end-*.json"))) == 1


def test_a_refused_project_is_still_reported_by_edit_run(tmp_path, monkeypatch):
    pytest.importorskip("os_optics")
    from os_optics_kit import edit_project

    bad = json.loads(PROJECT.read_text(encoding="utf-8"))
    bad["components"] = "not a list"
    (tmp_path / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
    monkeypatch.setenv(CHANNEL_ENV, str(tmp_path / "channel"))
    monkeypatch.setenv(auto.AUTO_ENV, "1")
    try:
        result = edit_project.run_edited(tmp_path / "bad.json", tmp_path / "run")
    except Exception as exc:  # noqa: BLE001 - whatever the run without a feed raises for this Project
        monkeypatch.delenv(auto.AUTO_ENV)
        with pytest.raises(type(exc)):
            edit_project.run_edited(tmp_path / "bad.json", tmp_path / "run2")
    else:
        assert result["status"] == "RUN_REFUSED" and result["problems"], result
