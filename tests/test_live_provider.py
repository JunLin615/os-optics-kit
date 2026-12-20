"""``live.provider``: the Kit's provider of the Engine's default monitor (entry point ``os_optics.monitor_providers``).

The Engine hook is called here as the Engine calls it (``provide(kind, origin_dir)``, then the monitor's ``enter``,
``step``, ``leave`` and, where it has it, ``finished(summary)``), so the tests hold with an Engine that has no hook
yet; the real-evaluation tests run a fast case under the provided monitor, and one runs a script in its own process
that ends its attempt when it exits."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
import time

import pytest

from os_optics_kit import cli
from os_optics_kit.live import activity, auto, provider, registry
from os_optics_kit.live.capture import SESSION_ENVS
from os_optics_kit.live.channel import CHANNEL_ENV

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "cases" / "detector-measurements" / "project.json"
DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    for name in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, "OS_OPTICS_KIT_LIVE_AGENT", auto.AUTO_ENV,
                 provider.FED_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))
    monkeypatch.setattr(provider, "_FEEDS", {})
    monkeypatch.setattr(provider, "_CHANNELS", {})
    monkeypatch.setattr(provider, "_STATE", {"published": False, "exit_code": None, "hooked": True})


def _workspace(tmp_path: Path, *, viewer: bool = True) -> tuple[Path, Path]:
    """A workspace (its records folder) and its channel, made as the first ``view --live`` there makes it."""
    ws = tmp_path / "ws"
    (ws / ".os-optics" / "designs").mkdir(parents=True)
    channel = ws / ".os-optics" / "live"
    if viewer:
        channel.mkdir()
    return ws, channel


def _summary(status="COMPLETED", met=1, declared=2, merit=None, **extra):
    return {"kind": "evaluate", "status": status, "merit": merit, "project_hash": None, "duration_s": 0.01,
            "targets": {"declared": declared, "met": met, "unmet": declared - met, "indeterminate": 0}, **extra}


def _drive(monitor, phases=("lower", "trace"), steps=3) -> None:
    """One evaluation as the Engine reports it to its monitor."""
    for name in phases:
        monitor.enter(name, steps, "steps")
        for _ in range(steps):
            monitor.step(1)
        monitor.leave(name)


def _records(channel: Path) -> list[dict]:
    lines = next(channel.rglob("events-1.jsonl")).read_text(encoding="utf-8").splitlines()
    return [json.loads(line)["rec"] for line in lines]


# ------------------------------------------------------------------------------------------- when there is no feed

def test_without_a_channel_or_the_request_nothing_is_written(tmp_path):
    ws, channel = _workspace(tmp_path, viewer=False)
    pytest.importorskip("os_optics")
    assert provider.provide("evaluate", ws) is None
    assert provider.provide("run", ws) is None
    assert provider.provide("command", ws) is None
    assert not channel.exists()
    assert provider.feed_channel(ws) is None


def test_a_fed_process_or_an_unknown_kind_gets_no_monitor(tmp_path, monkeypatch):
    ws, channel = _workspace(tmp_path)
    monkeypatch.setenv(provider.FED_ENV, "1")
    assert provider.provide("evaluate", ws) is None
    monkeypatch.delenv(provider.FED_ENV)
    assert provider.provide("something-new", ws) is None
    assert list(channel.iterdir()) == []


def test_a_provider_that_fails_gives_no_monitor(tmp_path, monkeypatch):
    ws, channel = _workspace(tmp_path)
    monkeypatch.setattr(provider, "ScriptFeed", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    assert provider.provide("evaluate", ws) is None


def test_the_channel_is_the_one_live_run_uses_where_it_exists_or_the_request_asks(tmp_path, monkeypatch):
    ws, channel = _workspace(tmp_path)
    (ws / "sub" / "deeper").mkdir(parents=True)
    assert provider.feed_channel(ws / "sub" / "deeper") == channel.resolve()  # searched upward to the workspace
    elsewhere = tmp_path / "loose"
    elsewhere.mkdir()
    assert provider.feed_channel(elsewhere) is None
    monkeypatch.setenv(auto.AUTO_ENV, "1")
    assert provider.feed_channel(elsewhere) is not None  # the request: the folder's channel, made by the first write
    monkeypatch.delenv(auto.AUTO_ENV)
    monkeypatch.setenv(CHANNEL_ENV, str(tmp_path / "named"))
    assert provider.feed_channel(elsewhere) is None
    (tmp_path / "named").mkdir()
    assert provider.feed_channel(elsewhere) == (tmp_path / "named").resolve()


def test_the_channel_question_is_asked_once_every_couple_of_seconds_not_at_every_evaluation(tmp_path, monkeypatch):
    """The Engine asks at every evaluation of a tight loop: the folder's channel lookups (a few ms of file system
    calls) are made once per ``CHANNEL_TTL_S`` per folder and environment, with or without a channel."""
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path, viewer=False)
    (ws / "deep" / "er" / "still").mkdir(parents=True)
    calls: list[object] = []
    original = provider.feed_channel

    def counted(folder, environ=None):
        calls.append(folder)
        return original(folder, environ)

    monkeypatch.setattr(provider, "feed_channel", counted)
    monkeypatch.setattr(sys, "argv", [str(ws / "opt.py")])
    folder = ws / "deep" / "er" / "still"
    for _ in range(200):  # no channel: no monitor, and one lookup
        assert provider.provide("evaluate", folder) is None
    assert len(calls) == 1
    channel.mkdir()  # the Viewer opens while the script runs: found once the answer is older than CHANNEL_TTL_S
    assert provider.provide("evaluate", folder) is None and len(calls) == 1
    (key, (until, _answer)), = provider._CHANNELS.items()
    assert 0 < until - time.monotonic() <= provider.CHANNEL_TTL_S
    provider._CHANNELS[key] = (time.monotonic() - 1, None)  # (the answer's time is up)
    monitors = [provider.provide("evaluate", folder) for _ in range(200)]
    assert all(m is not None for m in monitors) and len(calls) == 2
    assert len({type(m) for m in monitors}) == 1  # one class of monitor, not one made per evaluation
    monkeypatch.setenv(CHANNEL_ENV, str(tmp_path / "named"))  # another environment is another question
    assert provider.provide("evaluate", folder) is None and len(calls) == 3
    provider.provide("command", folder)
    assert len(calls) == 3
    provider.close_all()


def test_entry_labels_name_the_script_or_the_command():
    assert provider.entry_label(["C:/work/opt_asphere.py", "--fast"]) == "python opt_asphere.py"
    assert provider.entry_label(["/x/os_optics/__main__.py", "evaluate", "p.json"]) == "python -m os_optics evaluate"
    assert provider.entry_label(["os-optics-kit field-points", "project.json"]) == "os-optics-kit field-points"
    assert provider.entry_label(["os-optics-kit cases", "images", "aspheric-lens"]) == "os-optics-kit cases images"
    assert provider.entry_label(["-c"]) == "python -c"
    assert provider.entry_label([""]) == "python"
    assert len(provider.entry_label(["/x/" + "a" * 80 + ".py"])) <= provider.LABEL_MAX


# ------------------------------------------------------------------------------------------- a script's evaluations

def test_a_scripts_evaluations_are_one_attempt_with_a_best_line(tmp_path, monkeypatch):
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    monkeypatch.setenv("DSH_OSO_ROOT_SESSION_ID", "conversation-a")
    monkeypatch.setattr(activity, "MAX_RECORDS_S", float("inf"))
    monkeypatch.setattr(sys, "argv", [str(ws / "opt_asphere.py")])
    outcomes = [_summary(met=1, merit=0.5), _summary(met=1, merit=0.2), _summary(status="ERROR", met=0),
                _summary(met=2, merit=0.9), _summary(met=2, merit=0.95)]
    for outcome in outcomes:
        monitor = provider.provide("evaluate", ws)
        assert monitor is not None and not hasattr(monitor, "stopped_by_interrupt")
        _drive(monitor)
        monitor.finished(outcome)
    provider.close_all()
    cases = registry.list_case_ids(channel)
    assert len(cases) == 1 and cases[0].startswith("script-opt_asphere")
    case = registry.read_case(channel, cases[0])
    assert (case["title"], case["activity"]) == ("python opt_asphere.py", "script")
    assert registry.read_versions(channel, cases[0]) == {}  # no version: a script is exploration
    start = registry.read_attempt(channel, cases[0], 1)
    assert (start["label"], start["activity"], start["project"], start["session"]) == \
        ("python opt_asphere.py", "script", None, "conversation-a")
    assert registry.attempt_numbers(channel, cases[0]) == [1]  # one attempt for the whole process
    end = registry.read_end(channel, cases[0], 1)
    assert end["exit_code"] == 0 and end["run_manifest"] is None
    evaluated = [r for r in _records(channel) if r.get("event") == "evaluated"]
    assert [r["evaluations"] for r in evaluated] == [1, 2, 3, 4, 5]
    assert [r["best"]["evaluation"] for r in evaluated] == [1, 2, 2, 4, 4]
    assert evaluated[-1]["best"]["targets"] == {"declared": 2, "met": 2, "unmet": 0, "indeterminate": 0}
    assert evaluated[-1]["best"]["merit"] == 0.9
    progress = [r for r in _records(channel) if r.get("event") != "evaluated"]
    assert {"phase_started", "phase_ended"} <= {r["event"] for r in progress}


def test_a_scripts_records_are_thinned_but_its_best_is_never_lost(tmp_path, monkeypatch):
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(ws / "opt.py")])
    for k in range(200):
        monitor = provider.provide("evaluate", ws)
        _drive(monitor, phases=("trace",), steps=5)
        monitor.finished(_summary(met=1, merit=1.0 / (k + 1)))
    provider.close_all()
    records = _records(channel)
    assert len(records) < 40  # 8 a second at most, and these took well under a few seconds
    last = records[-1]
    assert last["event"] == "evaluated" and last["evaluations"] == 200 and last["best"]["evaluation"] == 200


def test_the_attempt_of_a_failed_script_ends_failed(tmp_path, monkeypatch):
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(ws / "opt.py")])
    _drive(provider.provide("evaluate", ws))
    provider._STATE["exit_code"] = 1  # what sys.excepthook notes for an uncaught exception
    provider.close_all()
    case = registry.list_case_ids(channel)[0]
    assert registry.read_end(channel, case, 1)["exit_code"] == 1


def test_a_real_evaluation_under_the_provided_monitor(tmp_path, monkeypatch):
    """What the Engine does with the hook: the evaluation runs under the provider's monitor (the same numbers as
    without it) and reports its progress to the script's attempt."""
    pytest.importorskip("os_optics")
    from os_optics.local import EvaluationSession, load_project
    from os_optics.run_control import monitored

    ws, channel = _workspace(tmp_path)
    shutil.copyfile(PROJECT, ws / "p.json")
    monkeypatch.setattr(sys, "argv", [str(ws / "opt.py")])
    monkeypatch.setattr(activity, "MAX_RECORDS_S", float("inf"))
    document = json.loads((ws / "p.json").read_text(encoding="utf-8"))
    plain = EvaluationSession().evaluate(load_project(document))
    monitor = provider.provide("evaluate", ws)
    with monitored(monitor):
        fed = EvaluationSession().evaluate(load_project(document))
    monitor.finished(_summary(met=0, declared=0))
    provider.close_all()
    assert fed.identity == plain.identity if hasattr(plain, "identity") else True
    records = _records(channel)
    assert {"phase_started", "phase_ended", "evaluated"} <= {r["event"] for r in records}


_SCRIPT = textwrap.dedent("""
    import json, sys
    from os_optics.local import EvaluationSession, load_project
    from os_optics.run_control import monitored
    from os_optics_kit.live import provider

    # the Engine's hook, as an Engine with it calls it for every evaluation that has no monitor
    document = json.loads(open(sys.argv[1], encoding="utf-8").read())
    session = EvaluationSession()
    for k in range(3):
        monitor = provider.provide("evaluate", None)
        if monitor is None:
            continue
        with monitored(monitor):
            session.evaluate(load_project(document))
        monitor.finished({"kind": "evaluate", "status": "COMPLETED", "merit": 1.0 / (k + 1), "duration_s": 0.1})
    if len(sys.argv) > 2:
        raise RuntimeError("the script failed")
""")


@pytest.mark.parametrize("fails", [False, True])
def test_a_script_process_is_an_attempt_that_ends_with_the_process(tmp_path, fails):
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    shutil.copyfile(PROJECT, ws / "p.json")
    (ws / "opt_conic.py").write_text(_SCRIPT, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, auto.AUTO_ENV)}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), str(ROOT), env.get("PYTHONPATH", "")])
    done = subprocess.run([sys.executable, "opt_conic.py", "p.json", *(["fail"] if fails else [])], cwd=ws, env=env,
                          capture_output=True, text=True, timeout=600)
    assert done.returncode == (1 if fails else 0), done.stderr[-2000:]
    case = registry.list_case_ids(channel)[0]
    assert registry.read_attempt(channel, case, 1)["label"] == "python opt_conic.py"
    assert registry.read_end(channel, case, 1)["exit_code"] == (1 if fails else 0)
    evaluated = [r for r in _records(channel) if r.get("event") == "evaluated"]
    assert evaluated[-1]["evaluations"] == 3 and evaluated[-1]["best"]["merit"] == pytest.approx(1 / 3)


def test_a_script_outside_any_channel_writes_nothing(tmp_path):
    pytest.importorskip("os_optics")
    loose = tmp_path / "loose"
    loose.mkdir()
    shutil.copyfile(PROJECT, loose / "p.json")
    (loose / "opt.py").write_text(_SCRIPT, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, auto.AUTO_ENV)}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), str(ROOT), env.get("PYTHONPATH", "")])
    env["LOCALAPPDATA"] = env["XDG_CACHE_HOME"] = str(tmp_path / "user-cache")
    done = subprocess.run([sys.executable, "opt.py", "p.json"], cwd=loose, env=env, capture_output=True, text=True,
                          timeout=600)
    assert done.returncode == 0, done.stderr[-2000:]
    assert not (tmp_path / "user-cache").exists() or not list((tmp_path / "user-cache").rglob("*.json"))


# ------------------------------------------------------------------------------------------- commands

def test_an_engine_command_is_one_line_of_the_channels_commands(tmp_path, monkeypatch):
    ws, channel = _workspace(tmp_path)
    monkeypatch.setenv("DSH_OSO_ROOT_SESSION_ID", "conversation-a")
    monitor = provider.provide("command", ws)
    for name in ("enter", "leave", "unwind", "step"):
        assert callable(getattr(monitor, name))
    monitor.finished({"kind": "command", "argv": ["catalog", "list"], "exit_code": 0, "duration_s": 0.42})
    records, offset = provider.read_commands(channel)
    assert offset == (channel / provider.COMMANDS_FILE).stat().st_size
    assert len(records) == 1
    record = records[0]
    assert (record["label"], record["argv"], record["exit_code"], record["duration_s"], record["session"]) == \
        ("os-optics catalog list", ["catalog", "list"], 0, 0.42, "conversation-a")
    # a half-written line waits; one that is not a record is skipped
    with open(channel / provider.COMMANDS_FILE, "ab") as handle:
        handle.write(b"not json\n{\"schema\": \"os-optics-kit.live.command\", \"t\": 1")
    more, offset2 = provider.read_commands(channel, offset)
    assert more == [] and offset2 > offset


def test_the_kits_own_commands_are_command_records_unless_they_published_an_attempt(tmp_path, monkeypatch, capsys):
    ws, channel = _workspace(tmp_path)
    monkeypatch.chdir(ws)
    assert cli.main(["--help"]) == 0
    assert cli.main(["skills", "list"]) in (0, 1)
    capsys.readouterr()
    labels = [r["label"] for r in provider.read_commands(channel)[0]]
    assert labels == ["os-optics-kit --help", "os-optics-kit skills list"]
    provider._STATE["published"] = True  # e.g. an analysis fed as an attempt
    cli.main(["skills", "list"])
    assert len(provider.read_commands(channel)[0]) == 2
    provider._STATE["published"] = False
    cli.main(["view", "--help"])  # the Viewer itself is no work to show
    assert len(provider.read_commands(channel)[0]) == 2


def test_an_analysis_is_fed_where_a_channel_exists_without_the_request(tmp_path, monkeypatch):
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    shutil.copyfile(PROJECT, ws / "p.json")
    with activity.command_feed("field-points", [str(ws / "p.json")]) as feed:
        assert feed is not None
        assert os.environ.get(provider.FED_ENV) == "1"  # its workers are its own
        assert provider.provide("evaluate", ws) is None
    assert provider.FED_ENV not in os.environ
    assert registry.read_attempt(channel, registry.list_case_ids(channel)[0], 1)["activity"] == "field-points"


# ------------------------------------------------------------------------------------------- os-optics project run

def test_a_cli_run_is_the_attempt_live_run_makes(tmp_path, monkeypatch):
    """``os-optics project run`` in a process with the hook: registered with its bytes, its end names the run."""
    pytest.importorskip("os_optics")
    from os_optics.local import run_optical_project, load_project

    ws, channel = _workspace(tmp_path)
    shutil.copyfile(PROJECT, ws / "p.json")
    out = ws / "runs" / "r1"
    monkeypatch.setattr(sys, "argv", ["os-optics", "project", "run", str(ws / "p.json"), "--out-dir", str(out)])
    assert provider.run_plan() == ((ws / "p.json").resolve(), out.resolve())
    monitor = provider.provide("run", ws)
    run = run_optical_project(load_project(json.loads((ws / "p.json").read_text(encoding="utf-8"))),
                              output_dir=out, monitor=monitor)
    monitor.finished({"kind": "run", "status": "COMPLETED", "merit": None, "duration_s": 1.0,
                      "targets": {"declared": 0, "met": 0, "unmet": 0, "indeterminate": 0}})
    provider.close_all()
    case = registry.list_case_ids(channel)[0]
    assert list(registry.read_versions(channel, case))  # a version of the Project's bytes
    start, end = registry.read_attempt(channel, case, 1), registry.read_end(channel, case, 1)
    assert start["run_dir"] == out.resolve().as_posix() and start.get("activity") is None
    assert end["exit_code"] == 0 and end["run_manifest"] is not None, end
    assert end["input_binding"] == "exact" and end["execution_outcome"] == "COMPLETED"
    assert run is not None


def test_run_plans_and_exit_codes():
    assert provider.run_plan(["os-optics", "project", "check", "p.json"]) is None
    assert provider.run_plan(["os-optics", "project", "run", "missing.json", "--out-dir", "r"]) is None
    assert provider._exit_code(None) == 4
    assert provider._exit_code({"status": "STOPPED"}) == 130
    assert provider._exit_code({"status": "COMPLETED", "targets": {"unmet": 1}}) == 1
    assert provider._exit_code({"status": "COMPLETED", "targets": {"indeterminate": 2}}) == 2
    assert provider._exit_code({"status": "COMPLETED"}) == 0


def test_better_prefers_more_targets_met_then_lower_merit():
    best = None
    for outcome, expect in ((dict(status="COMPLETED", targets={"met": 1}, merit=2.0), True),
                            (dict(status="COMPLETED", targets={"met": 1}, merit=3.0), False),
                            (dict(status="COMPLETED", targets={"met": 1}, merit=1.0), True),
                            (dict(status="ERROR", targets={"met": 5}, merit=0.0), False),
                            (dict(status="COMPLETED", targets={"met": 2}, merit=9.0), True)):
        assert provider.better(outcome, best) is expect
        if expect:
            best = outcome


# ------------------------------------------------------------------------------------------- what the hub makes of it

def _hub(channel):
    import queue
    from unittest import mock

    from os_optics_kit.live import hub

    home = mock.Mock()
    home.state.subscribe.return_value = queue.Queue()
    home.state.envelope.return_value = {}
    live = hub.LiveHub(channel, home)
    live._plan_locked = lambda: None  # no session builds: only what the hub reads
    return live


def test_the_hub_keeps_the_sessions_history_the_best_line_and_the_commands(tmp_path, monkeypatch):
    import queue

    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(ws / "opt.py")])
    monkeypatch.setattr(activity, "MAX_RECORDS_S", float("inf"))
    for merit in (0.5, 0.7, 0.2):
        monitor = provider.provide("evaluate", ws)
        _drive(monitor, phases=("trace",), steps=2)
        monitor.finished(_summary(met=1, merit=merit))
    provider.record_command(channel, "os-optics schema project", ["schema", "project"], 0, 0.3, folder=ws)
    live = _hub(channel)
    try:
        live.poll_once()
        state = live.state()
        [case] = state["cases"]
        [attempt] = case["attempts"]
        assert attempt["activity"] == "script" and attempt["evaluations"] == 3
        assert [step["evaluation"] for step in attempt["bests"]] == [1, 3] and attempt["best"]["merit"] == 0.2
        [command] = state["commands"]
        assert (command["label"], command["exit_code"]) == ("os-optics schema project", 0)
        series = state["history"]["series"][attempt["attempt_key"]]
        assert sum(series[1::2]) == 1 + len(_records(channel))  # its start and every record (it still runs)
        page: queue.Queue = queue.Queue()
        live.subscribe(page)
        provider.record_command(channel, "os-optics catalog list", ["catalog", "list"], 0, 0.1, folder=ws)
        provider.close_all()
        live.poll_once()
        kinds = []
        while not page.empty():
            kinds.append(page.get_nowait()[1]["kind"])
        assert "command" in kinds and "end" in kinds
        series = live.state()["history"]["series"][attempt["attempt_key"]]
        assert sum(series[1::2]) == 2 + len(_records(channel))  # and its end
    finally:
        live.close()


def test_declared_targets_nobody_assessed_are_no_best_and_no_step(tmp_path, monkeypatch):
    """An evaluation that declares targets but assessed none (``met + unmet + indeterminate == 0``: the script asked
    for no requirements) is "targets not assessed", never "0 of N met": it is no best and draws no step of 04's line;
    the first evaluation that assessed them is."""
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(ws / "opt.py")])
    monkeypatch.setattr(activity, "MAX_RECORDS_S", float("inf"))
    unassessed = {"declared": 4, "met": 0, "unmet": 0, "indeterminate": 0}
    assert provider.assessed(unassessed) is False
    assert provider.assessed({**unassessed, "indeterminate": 1}) is True
    assert provider.assessed(None) is None and provider.assessed({"declared": 0}) is None
    assert not provider.better({"status": "COMPLETED", "targets": unassessed, "merit": None}, None)
    for _ in range(3):
        monitor = provider.provide("evaluate", ws)
        _drive(monitor, phases=("trace",), steps=1)
        monitor.finished(_summary(targets=dict(unassessed)))  # (the Engine summary of `evaluate(p)` alone)
    evaluated = [r for r in _records(channel) if r.get("event") == "evaluated"]
    assert [r["best"] for r in evaluated] == [None, None, None]
    live = _hub(channel)
    try:
        live.poll_once()
        [attempt] = live.state()["cases"][0]["attempts"]
        assert (attempt["evaluations"], attempt["best"], attempt["bests"], attempt["targets_assessed"]) == \
            (3, None, [], False)
        monitor = provider.provide("evaluate", ws)
        _drive(monitor, phases=("trace",), steps=1)
        monitor.finished(_summary(met=1, declared=4))
        live.poll_once()
        [attempt] = live.state()["cases"][0]["attempts"]
        assert attempt["targets_assessed"] is True and attempt["best"]["evaluation"] == 4
        assert [(step["evaluation"], step["met"], step["declared"]) for step in attempt["bests"]] == [(4, 1, 4)]
    finally:
        provider.close_all()
        live.close()
