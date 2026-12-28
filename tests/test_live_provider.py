"""``live.provider``: the Kit's provider of the Engine's default monitor (entry point ``os_optics.monitor_providers``).

The Engine hook is called here as the Engine calls it (``provide(kind, origin_dir)``, then the monitor's ``enter``,
``step``, ``leave`` and, where it has it, ``finished(summary)``), so the tests hold with an Engine that has no hook
yet; the real-evaluation tests run a fast case under the provided monitor, and one runs a script in its own process
that ends its attempt when it exits."""

from __future__ import annotations

import json
import multiprocessing
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import textwrap
import time

import pytest

from os_optics_kit import cli
from os_optics_kit.live import activity, auto, provider, registry
from os_optics_kit.live.capture import SESSION_ENVS
from os_optics_kit.live.channel import CHANNEL_ENV, folder_channel, keep_folder_channel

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
    monkeypatch.setattr(provider, "_STATE", {"published": False, "exit_code": None, "hooked": True, "root": None})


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


def test_a_kept_folder_feeds_itself_and_the_folders_directly_in_it_only(tmp_path):
    """A home folder or a drive root the Viewer was opened in once takes no part of the work far below it."""
    home = tmp_path / "home"
    (home / "work" / "lens").mkdir(parents=True)
    kept = folder_channel(home / "project.json")
    keep_folder_channel(kept, home / "project.json")
    assert provider.feed_channel(home) == kept
    assert provider.feed_channel(home / "work") == kept
    assert provider.feed_channel(home / "work" / "lens") is None


def test_the_folders_asked_about_last_are_remembered(tmp_path, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(provider, "feed_channel", lambda folder: calls.append(Path(folder).name))
    monkeypatch.setattr(provider, "CHANNEL_TTL_S", 1000.0)
    for name in range(100):
        provider._cached_channel(tmp_path / str(name))
    for name in range(100):
        provider._cached_channel(tmp_path / str(name))
    assert len(calls) == 100
    for name in range(100, 400):
        provider._cached_channel(tmp_path / "0")  # in use all along: never the one forgotten
        provider._cached_channel(tmp_path / str(name))
    assert calls.count("0") == 1 and len(provider._CHANNELS) == 256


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


def _attempts(channel: Path) -> list[dict]:
    [case] = registry.list_case_ids(channel)
    return registry.case_attempts(channel, case)


def test_an_idle_script_ends_its_attempt_and_the_next_evaluation_opens_another(tmp_path, monkeypatch):
    """A notebook or a REPL never exits: its attempt ends as of its last evaluation once it is idle."""
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(ws / "notebook.py")])
    provider.provide("evaluate", ws).finished(_summary(merit=0.5))
    [feed] = provider._FEEDS.values()
    provider._end_idle(feed)
    assert [a["status"] for a in _attempts(channel)] == ["running"]  # it worked just now
    monitor = provider.provide("evaluate", ws)
    monkeypatch.setattr(provider, "IDLE_S", 0.0)
    provider._end_idle(feed)
    assert [a["status"] for a in _attempts(channel)] == ["running"]  # a long evaluation is no idle time
    before = time.time()
    monitor.finished(_summary(merit=0.4))
    after = time.time()
    provider._end_idle(feed)
    [first] = _attempts(channel)
    assert (first["status"], first["exit_code"]) == ("finished", 0)
    assert before - 0.01 <= first["finished_t"] <= after + 0.01
    provider.provide("evaluate", ws).finished(_summary(merit=0.3))
    provider.close_all()
    assert [(a["attempt"], a["status"]) for a in _attempts(channel)] == [(1, "finished"), (2, "finished")]


_POOL = textwrap.dedent("""
    import concurrent.futures, multiprocessing, sys
    from os_optics_kit.live import provider
    provider.WRITE_WAIT_S = 10.0  # (a loaded machine)

    def evaluate(k):
        monitor = provider.provide("evaluate", None)
        monitor.enter("trace", 1, "steps")
        monitor.step(1)
        monitor.leave("trace")
        monitor.finished({"kind": "evaluate", "status": "COMPLETED", "merit": 1.0 / (k + 1), "duration_s": 0.1})

    def start(barrier):
        barrier.wait(60)  # every worker evaluates
        evaluate(0)
        barrier.wait(60)  # (a pool waits for the results it asked for, not for this)

    if __name__ == "__main__":
        method, pool, parent = sys.argv[1:]
        context = multiprocessing.get_context(method)
        if parent == "evaluates":
            evaluate(0)
        barrier = context.Barrier(2)
        if pool == "executor":
            with concurrent.futures.ProcessPoolExecutor(2, context, start, (barrier,)) as executor:
                list(executor.map(evaluate, range(1, 7)))
        else:
            with context.Pool(2, start, (barrier,)) as workers:  # it kills its workers at the end
                workers.map(evaluate, range(1, 7))
""")


def _script(ws: Path, text: str, *args: str, name: str = "opt.py") -> subprocess.CompletedProcess:
    (ws / name).write_text(text, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, auto.AUTO_ENV)}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), str(ROOT), env.get("PYTHONPATH", "")])
    return subprocess.run([sys.executable, name, *args], cwd=ws, env=env, capture_output=True, text=True, timeout=600)


@pytest.mark.parametrize("method, pool, parent", [("spawn", "executor", "waits"), ("spawn", "executor", "evaluates"),
                                                  ("fork", "executor", "evaluates"), ("spawn", "pool", "evaluates")])
def test_the_workers_of_a_script_share_its_attempt(tmp_path, method, pool, parent):
    pytest.importorskip("os_optics")
    if method not in multiprocessing.get_all_start_methods():
        pytest.skip(f"no {method} here")
    ws, channel = _workspace(tmp_path)
    done = _script(ws, _POOL, method, pool, parent)
    assert done.returncode == 0, done.stderr[-2000:]
    [attempt] = _attempts(channel)
    assert (attempt["status"], attempt["exit_code"]) == ("finished", 0)
    lines: dict[int, dict] = {}
    for line in map(json.loads, next(channel.rglob("events-1.jsonl")).read_text(encoding="utf-8").splitlines()):
        lines.setdefault(line["seq"], line["rec"])  # (as the reader: a killed worker's last line may come twice)
    assert list(lines) == list(range(1, len(lines) + 1))
    evaluated = [rec for rec in lines.values() if rec["event"] == "evaluated"]
    counts = [rec["evaluations"] for rec in evaluated]
    assert counts == sorted(counts)
    assert counts[-1] == 8 + (parent == "evaluates") and evaluated[-1]["best"]["merit"] == pytest.approx(1 / 7)


_UNJOINED = textwrap.dedent("""
    import multiprocessing, sys
    from os_optics_kit.live import provider

    def evaluate(count):
        for _ in range(count):
            provider.provide("evaluate", None).finished({"kind": "evaluate", "status": "COMPLETED"})

    if __name__ == "__main__":
        evaluate(1)
        multiprocessing.get_context(sys.argv[1]).Process(target=evaluate, args=(3,)).start()
        sys.exit(3)
""")


@pytest.mark.parametrize("method", ["spawn", "fork"])
def test_an_attempt_lasts_as_long_as_the_workers_its_script_never_joined(tmp_path, method):
    pytest.importorskip("os_optics")
    if method not in multiprocessing.get_all_start_methods():
        pytest.skip(f"no {method} here")
    ws, channel = _workspace(tmp_path)
    assert _script(ws, _UNJOINED, method).returncode == 3
    [attempt] = _attempts(channel)
    assert (attempt["status"], attempt["exit_code"]) == ("finished", 3)
    last = next(channel.rglob("events-1.jsonl")).read_text(encoding="utf-8").splitlines()[-1]
    assert json.loads(last)["rec"]["evaluations"] == 4


def test_a_worker_killed_while_it_writes_leaves_the_shared_state_whole(tmp_path, monkeypatch):
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(ws / "opt.py")])
    provider.provide("evaluate", ws).finished(_summary(merit=0.5))
    state = next(channel.rglob(provider.OPEN_FILE))
    os.link(state, tmp_path / "before")  # a write moves the new state into place: this one is never cut short
    before = state.read_bytes()
    provider.close_all()
    assert (tmp_path / "before").read_bytes() == before != state.read_bytes()


_LEAVING = textwrap.dedent("""
    import sys, threading
    from os_optics_kit.live import provider

    def main(status="COMPLETED"):
        provider.provide("evaluate", None).finished({"kind": "evaluate", "status": status})
        return 64

""")


@pytest.mark.parametrize("ending, code", [
    ("main()", 0), ("main(); sys.exit(3)", 3), ("main(); sys.exit('no such target')", 1),
    ("main(); sys.exit(True)", 1), ("main(); t = threading.Thread(target=sys.exit, args=(3,)); t.start(); t.join()", 0),
    ("main('ERROR')", 4), ("main('ERROR'); sys.exit(5)", 5), ("main('ERROR'); main()", 0),
    # kit#336: before Python 3.12 the code of a sys.exit looked up before the first evaluation is not seen; the
    # attempt then says that it does not know it, never 0
    ("sys.exit(main())", 64 if sys.version_info >= (3, 12) else None),
    ("main()\ntry:\n    sys.exit(3)\nexcept SystemExit:\n    pass", 0),
])
def test_an_attempt_ends_with_the_exit_code_of_its_process(tmp_path, ending, code):
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    _script(ws, _LEAVING + ending + "\n")
    [attempt] = _attempts(channel)
    assert_exit_code(attempt, code)


#: The expectation of a failed last evaluation whose real exit code is unknown (kit#361 review).
UNKNOWN_FAILED = "failed, exit code unknown"


def assert_exit_code(attempt, code):
    """``code`` an int, or None: the attempt states that its exit code is unknown, and is finished; or ``UNKNOWN_FAILED``:
    a failed attempt keeps its error exit code and states that the real one is unknown."""
    if code == UNKNOWN_FAILED:
        assert (attempt["exit_code"], attempt.get("exit_code_known"), attempt["status"]) == (4, False, "failed")
        assert "(exit code unknown)" in registry._brief({**attempt, "liveness": None, "superseded": False})
    elif code is None:
        assert (attempt["exit_code"], attempt.get("exit_code_known"), attempt["status"]) == (None, False, "finished")
        assert "(exit code unknown)" in registry._brief({**attempt, "liveness": None, "superseded": False})
    else:
        assert attempt["exit_code"] == code and type(attempt["exit_code"]) is int and "exit_code_known" not in attempt


#: The first lines of a script that has the provider watch its exit as before Python 3.12 (``_watch_exit``).
_LEGACY = textwrap.dedent("""
    import functools
    from os_optics_kit.live import provider as _provider

    _provider._watch_exit = functools.partial(_provider._watch_exit, legacy=True)
""")


@pytest.mark.parametrize("ending, code", [
    ("main()", 0), ("main(); sys.exit(3)", 3), ("main(); sys.exit('no such target')", 1), ("main('ERROR')", 4),
    ("main('ERROR'); sys.exit(5)", 5), ("main()\ntry:\n    sys.exit(3)\nexcept SystemExit:\n    pass", 0),
    ("main(); raise RuntimeError('the script failed')", 1),
    ("sys.exit(main())", None),  # the issue's example: a console script's sys.exit(main()) on Python 3.11
    ("main(); raise SystemExit(64)", None), ("main('ERROR'); raise SystemExit(64)", UNKNOWN_FAILED),
])
def test_before_python_3_12_an_attempt_ends_with_its_exit_code_or_says_it_is_unknown(tmp_path, ending, code):
    """kit#336: on Python 3.11 (here on any Python) a ``SystemExit`` whose code the wrapped ``sys.exit`` did not note
    ends the attempt with an unknown exit code; before, 0. After a failed last evaluation the attempt stays failed."""
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    _script(ws, _LEGACY + _LEAVING + ending + "\n")
    [attempt] = _attempts(channel)
    assert_exit_code(attempt, code)


_EXIT_SEEN = textwrap.dedent("""
    import atexit, json, sys
    from os_optics_kit.live import provider

    def main():
        provider._watch_exit(legacy=True)  # as the first evaluation hooks it
        return 64

    atexit.register(lambda: print(json.dumps(provider.exit_code())))
""")


@pytest.mark.parametrize("ending, code", [
    ("main()", 0), ("main(); sys.exit(3)", 3), ("main(); sys.exit()", 0), ("main(); sys.exit('x')", 1),
    ("main()\ntry:\n    sys.exit(3)\nexcept SystemExit:\n    pass", 0), ("sys.exit(main())", None),
    ("main(); raise SystemExit(5)", None),
    ("import threading\nmain(); t = threading.Thread(target=sys.exit, args=(3,)); t.start(); t.join()", 0),
])
def test_the_exit_code_watched_as_before_python_3_12(tmp_path, ending, code):
    """``provider.exit_code`` as the attempts end with it, without the Engine (kit#336)."""
    ws, _ = _workspace(tmp_path, viewer=False)
    done = _script(ws, _EXIT_SEEN + ending + "\n")
    assert json.loads(done.stdout.strip().splitlines()[-1]) == code, done.stderr[-2000:]


@pytest.mark.parametrize("typed, code", [("main()\nsys.exit(5)\n", 5), ("main()\n", None)])
def test_the_exit_code_watched_in_an_interactive_session(tmp_path, typed, code):
    """kit#361 review. Failed before: under ``python -i`` (or a REPL) the frame watched is the statement that ran the
    first evaluation, which returns at once, so a later ``sys.exit(5)`` at the prompt was recorded as 0. Only a noted
    code counts there; without one the code is unknown."""
    ws, _ = _workspace(tmp_path, viewer=False)
    (ws / "s.py").write_text(_EXIT_SEEN, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, auto.AUTO_ENV)}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), str(ROOT), env.get("PYTHONPATH", "")])
    done = subprocess.run([sys.executable, "-i", "-q", "s.py"], cwd=ws, env=env, input=typed, capture_output=True,
                          text=True, timeout=600)
    assert json.loads(done.stdout.strip().splitlines()[-1]) == code, done.stderr[-2000:]


_EXCEPT_SEEN = textwrap.dedent("""
    import atexit, functools, json, os, sys
    from os_optics_kit.live import provider

    def main():
        if os.environ.get("LEGACY"):
            provider._watch_exit = functools.partial(provider._watch_exit, legacy=True)
        provider._hook_exit()  # as the first evaluation hooks it: sys.excepthook and the exit watch

    atexit.register(lambda: print(json.dumps(provider.exit_code())))
""")


@pytest.mark.parametrize("typed, legacy, code", [
    ("main()\n1/0\n", False, 0 if sys.version_info >= (3, 12) else None), ("main()\n1/0\n", True, None),
    ("main()\n1/0\nsys.exit(5)\n", False, 5), ("main()\n1/0\nsys.exit(5)\n", True, 5),
])
def test_an_exception_at_an_interactive_prompt_is_not_the_exit_code(tmp_path, typed, legacy, code):
    """kit#362. Failed before: the kit's ``sys.excepthook`` noted exit code 1 for an exception typed at the prompt of
    ``python -i``, though the session goes on and here exits 0. Now only how the session ends counts: 0 (or unknown
    as before Python 3.12) at the end of input, the code of a later ``sys.exit``."""
    ws, _ = _workspace(tmp_path, viewer=False)
    (ws / "s.py").write_text(_EXCEPT_SEEN, encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k not in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, auto.AUTO_ENV, "LEGACY")}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), str(ROOT), env.get("PYTHONPATH", "")])
    if legacy:
        env["LEGACY"] = "1"
    done = subprocess.run([sys.executable, "-i", "-q", "s.py"], cwd=ws, env=env, input=typed, capture_output=True,
                          text=True, timeout=600)
    assert "ZeroDivisionError" in done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == code, done.stderr[-2000:]
    if code is not None:
        assert done.returncode == code


def _run_script(tmp_path: Path, how: str, source: str, typed: str, *options: str,
                legacy: bool = False) -> tuple[subprocess.CompletedProcess, int | None]:
    """Run ``source`` as a file, ``-c`` or ``-m`` (``how``), after ``options`` (``-i``), with ``typed`` as its input:
    the process and the exit code the Kit recorded (the last word ``_EXCEPT_SEEN`` prints, after any prompts)."""
    ws, _ = _workspace(tmp_path, viewer=False)
    (ws / "s.py").write_text(source, encoding="utf-8")
    (ws / "pkgci").mkdir()
    (ws / "pkgci" / "__main__.py").write_text(source, encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k not in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, auto.AUTO_ENV, "LEGACY")}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), str(ROOT), env.get("PYTHONPATH", "")])
    if legacy:
        env["LEGACY"] = "1"
    args = {"file": ["s.py"], "-c": ["-c", source], "-m": ["-m", "pkgci"]}[how]
    done = subprocess.run([sys.executable, *options, *args], cwd=ws, env=env, input=typed, capture_output=True,
                          text=True, timeout=600)
    return done, json.loads(done.stdout.split()[-1])


#: A script that opens a console (``code.interact``) after its first evaluation, then goes on.
_CONSOLE = _EXCEPT_SEEN + "main()\nimport code\ncode.interact(local={}, banner='', exitmsg='')\n"


@pytest.mark.parametrize("how", ["file", "-c", "-m"])
@pytest.mark.parametrize("ending, code", [("1/0", 1), ("pass", 0)])
def test_an_exception_after_a_console_the_script_opened_still_ends_it(tmp_path, how, ending, code):
    """kit#362 (review of its fix): ``code.interact`` leaves ``sys.ps1`` set; an exception typed in the console is no
    exit code, but an uncaught exception later in the script itself, run as a file, ``-c`` or ``-m``, still ends the
    process with 1, and the kit notes it."""
    done, recorded = _run_script(tmp_path, how, _CONSOLE + ending + "\n", "1/0\n")
    assert done.returncode == code, done.stderr[-2000:]
    # before Python 3.12 a script run by -c or -m ends by a frame the exit watch may not see: unknown, never wrong
    assert recorded == code or (recorded is None and sys.version_info < (3, 12) and how != "file"), done.stdout


@pytest.mark.parametrize("how", ["file", "-c", "-m"])
def test_a_syntax_error_typed_in_a_console_the_script_opened_is_not_the_exit_code(tmp_path, how):
    """kit#365. Failed before on Python 3.13, whose console shows a ``SyntaxError`` typed there with no traceback: the
    Kit's ``sys.excepthook`` took it for one that left the script and noted exit code 1, though the script then
    ends with 0. (Before 3.13 the console passes a traceback; the test holds there as well.)"""
    done, recorded = _run_script(tmp_path, how, _CONSOLE + "pass\n", "1 1\n")
    assert "SyntaxError" in done.stderr and done.returncode == 0, done.stderr[-2000:]
    assert recorded == 0 or (recorded is None and sys.version_info < (3, 12) and how != "file"), done.stdout


_INTERRUPTED = textwrap.dedent("""
    import atexit, functools, json, os, sys
    from pathlib import Path
    from os_optics_kit.live import provider

    fresh = []

    def imported(event, args):
        if event == "import" and getattr(sys, "exiting", False):  # raised for a module not imported yet
            fresh.append(args[0])

    sys.addaudithook(imported)
    atexit.register(lambda: print(json.dumps([provider.exit_code(), fresh])))  # (after the Kit's, which comes later)
    if os.environ.get("LEGACY"):
        provider._watch_exit = functools.partial(provider._watch_exit, legacy=True)
    if os.environ.get("FEED"):  # an attempt to end (its modules are imported as it begins)
        feed = provider._FEEDS["script"] = provider.ScriptFeed(Path(".os-optics", "live").resolve(), Path.cwd())
        feed.finished({"kind": "evaluate", "status": "COMPLETED", "merit": 1.0, "targets": None})
    provider._hook_exit()  # as the first evaluation hooks it
    atexit.register(lambda: setattr(sys, "exiting", True))  # (before the Kit's)
    raise KeyboardInterrupt
""")


@pytest.mark.parametrize("feed", [False, True])
@pytest.mark.parametrize("legacy", [False, True])
def test_an_interrupted_script_still_dies_by_sigint(tmp_path, monkeypatch, legacy, feed):
    """kit#365. Failed before on Python 3.11 (and with the exit watch of 3.11 on 3.12 and 3.13): a module imported
    afresh at exit after an uncaught ``KeyboardInterrupt`` (one that evaluates a string, as ``dis`` does) makes Python
    exit with 1 instead of dying by SIGINT (130 in a shell), and the Kit imported ``dis`` there. Now the process dies by SIGINT, the Kit notes 130,
    and nothing is imported afresh while the attempts end, on any Python (the Engine is not needed)."""
    ws, channel = _workspace(tmp_path)
    for name, on in (("LEGACY", legacy), ("FEED", feed)):
        if on:
            monkeypatch.setenv(name, "1")
        else:
            monkeypatch.delenv(name, raising=False)
    done = _script(ws, _INTERRUPTED)
    assert "KeyboardInterrupt" in done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == [130, []], done.stdout
    if os.name == "posix":
        assert done.returncode == -signal.SIGINT, done.stderr[-2000:]
    if feed:
        [attempt] = _attempts(channel)
        assert_exit_code(attempt, 130)


@pytest.mark.parametrize("how", ["file", "-c", "-m"])
@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("typed, code, code_before_3_12", [
    ("", 0, None), ("sys.exit(5)\n", 5, 5), ("1/0\n", 0, None),
    ("try:\n    sys.exit(3)\nexcept SystemExit:\n    pass\n\n", 0, None),
])
def test_a_sys_exit_that_leaves_the_script_of_python_i_is_not_the_exit_code(tmp_path, how, legacy, typed, code,
                                                                              code_before_3_12):
    """kit#365. Failed before: under ``python -i`` a ``sys.exit(4)`` that leaves the script (a file, ``-c`` or ``-m``)
    was noted as the exit code, though the session goes on to its prompt and its end decides: 0 at the end of input
    (unknown before Python 3.12), the code of a later ``sys.exit``. Also failed before Python 3.12: a ``sys.exit(3)``
    caught at the prompt was noted as the exit code."""
    done, recorded = _run_script(tmp_path, how, _EXCEPT_SEEN + "main()\nsys.exit(4)\n", typed, "-i", "-q",
                                 legacy=legacy)
    assert done.returncode == code, done.stderr[-2000:]
    assert recorded == (code_before_3_12 if legacy or sys.version_info < (3, 12) else code), done.stderr[-2000:]


@pytest.mark.parametrize("legacy", [False, True])
def test_a_sys_exit_in_a_file_the_script_of_python_i_runs_is_not_the_exit_code(tmp_path, legacy):
    """kit#367, 1(a). Failed before Python 3.12 (and with its exit watch on 3.12 and 3.13): under ``python -i`` a
    ``sys.exit(4)`` in a file that the script runs with ``runpy.run_path(..., run_name="__main__")`` was noted as the
    exit code, since ``__main__`` was runpy's module while it ran; it leaves the script, and the session exits 0."""
    source = _EXCEPT_SEEN + "main()\nimport runpy\nrunpy.run_path('inner.py', run_name='__main__')\n"
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "inner.py").write_text("import sys\nsys.exit(4)\n", encoding="utf-8")
    done, recorded = _run_script(tmp_path, "file", source, "", "-i", "-q", legacy=legacy)
    assert done.returncode == 0, done.stderr[-2000:]
    assert recorded == (None if legacy or sys.version_info < (3, 12) else 0), done.stderr[-2000:]


@pytest.mark.parametrize("existing", [True, False])
def test_legacy_exit_watch_preserves_a_scripts_trace(tmp_path, existing):
    """Leave a trace installed before or after sys.exit in place when the script ends."""
    source = _EXCEPT_SEEN + textwrap.dedent(f"""
        main()

        def trace(frame, event, arg):
            return trace

        atexit.register(lambda: print("TRACE", sys.gettrace() is trace))
        if {existing}:
            sys.settrace(trace)
        try:
            sys.exit(3)
        except SystemExit:
            if not {existing}:
                sys.settrace(trace)
    """)
    done, recorded = _run_script(tmp_path, "file", source, "", legacy=True)
    assert done.returncode == recorded == 0, done.stderr[-2000:]
    assert "TRACE True" in done.stdout


def test_legacy_exit_watch_releases_the_trace_before_the_next_prompt(tmp_path):
    typed = "try:\n    sys.exit(3)\nexcept SystemExit:\n    pass\n\nprint('FREE', sys.gettrace() is None)\nsys.exit(7)\n"
    done, recorded = _run_script(tmp_path, "file", _EXCEPT_SEEN + "main()\n", typed, "-i", "-q", legacy=True)
    assert done.returncode == recorded == 7, done.stderr[-2000:]
    assert "FREE True" in done.stdout


@pytest.mark.parametrize("legacy", [False, True])
def test_a_prompt_error_after_a_caught_sys_exit_does_not_revive_its_code(tmp_path, legacy):
    """kit#367, 1(b). The same prompt statement catches the exit and fails. EOF ends the session."""
    typed = "try:\n    sys.exit(3)\nexcept SystemExit:\n    1/0\n\n"
    done, recorded = _run_script(tmp_path, "file", _EXCEPT_SEEN + "main()\n", typed, "-i", "-q", legacy=legacy)
    assert "ZeroDivisionError" in done.stderr and done.returncode == 0, done.stderr[-2000:]
    assert recorded == (None if legacy or sys.version_info < (3, 12) else 0), done.stderr[-2000:]


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("handler, code", [("pass", 0), ("saved = exc", 5)])
def test_a_new_system_exit_after_a_caught_sys_exit_has_its_own_code(tmp_path, legacy, handler, code):
    """kit#367, 1(c). Only the new exception counts, even if the first is still alive."""
    source = _EXCEPT_SEEN + textwrap.dedent(f"""
        main()
        try:
            sys.exit(3)
        except SystemExit as exc:
            {handler}
        raise SystemExit({code})
    """)
    done, recorded = _run_script(tmp_path, "file", source, "", legacy=legacy)
    assert done.returncode == code, done.stderr[-2000:]
    assert recorded == code, done.stderr[-2000:]


@pytest.mark.parametrize("how", ["file", "-c", "-m"])
@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("ending", [
    "try:\n    sys.exit(3)\nexcept SystemExit:\n    try: raise SystemExit(5)\n    except SystemExit: pass\n    raise\n",
    "try:\n    sys.exit(3)\nexcept SystemExit as exc:\n    saved = exc\nraise saved\n",
    "try:\n    sys.exit(3)\nexcept SystemExit as e:\n    raise e\n",
    "try:\n    sys.exit(3)\nexcept SystemExit as e:\n    raise e from None\n",
    "def f():\n    try:\n        sys.exit(3)\n    except SystemExit as e:\n        raise e\nf()\n",
    "def g():\n    sys.exit(3)\ntry:\n    g()\nexcept BaseException as exc:\n    raise exc\n",
    "for i in range(2):\n    try:\n        sys.exit(3)\n    except SystemExit as e:\n        if i:\n            raise e\n",
    "try:\n    sys.exit(3)\nexcept SystemExit:\n    raise\n",
    "def f():\n    try:\n        sys.exit(3)\n    except SystemExit:\n        raise\nf()\n",
    "try:\n    sys.exit(3)\nfinally:\n    x = 1\n",
    "import contextlib\nwith contextlib.suppress(ValueError):\n    sys.exit(3)\n",
])
def test_a_caught_system_exit_raised_again_keeps_its_code(tmp_path, how, legacy, ending):
    """kit#367 (review of its first fix): a ``SystemExit`` of ``sys.exit(3)`` that the script catches and raises
    again, by name (``raise e``, ``raise e from None``, also in a loop or a function), bare, or past a ``finally`` or
    a ``with``, ends the process with 3, and the Kit notes 3 on any Python and with the exit watch of Python 3.11."""
    done, recorded = _run_script(tmp_path, how, _EXCEPT_SEEN + "main()\n" + ending, "", legacy=legacy)
    assert done.returncode == 3, done.stderr[-2000:]
    assert recorded == 3, done.stderr[-2000:]


@pytest.mark.parametrize("legacy", [False, True])
def test_a_caught_system_exit_raised_again_by_name_at_the_prompt_keeps_its_code(tmp_path, legacy):
    """kit#367 (review of its first fix): the same at the prompt of ``python -i``: the session ends with 3."""
    typed = "try:\n    sys.exit(3)\nexcept SystemExit as e:\n    raise e\n\n"
    done, recorded = _run_script(tmp_path, "file", _EXCEPT_SEEN + "main()\n", typed, "-i", "-q", legacy=legacy)
    assert done.returncode == 3, done.stderr[-2000:]
    assert recorded == 3, done.stderr[-2000:]


@pytest.mark.parametrize("legacy", [False, True])
def test_a_caught_sys_exit_keeps_no_locals_of_its_caller_alive(tmp_path, legacy):
    """kit#367 (review of its first fix): once the ``SystemExit`` of a ``sys.exit`` is caught, the Kit keeps nothing
    of the function that called it (also with the exit watch of Python 3.11, which wraps ``sys.exit``): an object local
    to that function is freed."""
    source = _EXCEPT_SEEN + "main()\n" + textwrap.dedent("""
        import gc, weakref

        class Design:
            pass

        refs = []

        def run_one():
            design = Design()
            refs.append(weakref.ref(design))
            sys.exit(1)

        for _ in range(3):
            try:
                run_one()
            except SystemExit:
                pass
            gc.collect()
            print("ALIVE", refs[-1]() is not None)
    """)
    done, recorded = _run_script(tmp_path, "file", source, "", legacy=legacy)
    assert done.returncode == 0 and done.stdout.count("ALIVE False") == 3, (done.stdout, done.stderr[-2000:])
    assert recorded == 0, done.stderr[-2000:]


@pytest.mark.skipif(sys.version_info < (3, 12), reason="sys.monitoring is new in Python 3.12")
def test_the_exit_watch_never_lets_an_error_of_its_own_reach_the_script(tmp_path):
    """kit#367 (review of its first fix): the ``sys.monitoring`` callbacks are total: an error inside them (here made
    by breaking the helpers they call) is never raised into the code being run, and an id another tool took over since
    keeps that tool's events."""
    source = _EXCEPT_SEEN + "main()\n" + textwrap.dedent("""
        def broken(*_args):
            raise RuntimeError("the Kit's own error")

        def interrupted():
            raise KeyboardInterrupt

        helpers = provider._interactive, provider._evaluated
        provider._interactive = provider._evaluated = broken
        try:
            interrupted()
        except KeyboardInterrupt:
            print("UNWIND ok")
        provider._interrupted(True)
        exec("x = 1")
        print("START ok")
        provider._interactive, provider._evaluated = helpers
        monitoring = sys.monitoring
        tool = provider._STATE["tool"]
        monitoring.set_events(tool, 0)
        monitoring.free_tool_id(tool)
        monitoring.use_tool_id(tool, "another tool")
        monitoring.set_events(tool, monitoring.events.CALL)
        provider._interrupted(False)
        print("EVENTS", monitoring.get_events(tool) == monitoring.events.CALL)
        monitoring.set_events(tool, 0)
    """)
    done, recorded = _run_script(tmp_path, "file", source, "")
    assert done.returncode == 0, done.stderr[-2000:]
    for line in ("UNWIND ok", "START ok", "EVENTS True"):
        assert line in done.stdout, (done.stdout, done.stderr[-2000:])
    assert recorded == 0, done.stderr[-2000:]


def _sigint_code(returncode: int) -> int:
    """A process's exit code as a shell gives it: 130 where it died by SIGINT."""
    return 128 + signal.SIGINT if os.name == "posix" and returncode == -signal.SIGINT else returncode


#: From Python 3.14 the end of an interactive session after a KeyboardInterrupt CPython showed, or after a SystemExit at
#: the prompt of the REPL that follows a script, differs between patch releases (3.14.6 and 3.14.11 do not agree): the
#: Kit records it as unknown or as the real code, never another number (kit#371).
STICKY = sys.version_info >= (3, 14)


def _unknown_or_real(recorded, real) -> bool:
    return recorded is None or recorded == real


@pytest.mark.skipif(sys.version_info < (3, 12), reason="before Python 3.12 the end of a session is not seen")
@pytest.mark.parametrize("typed, code, code_from_3_14", [
    ("raise KeyboardInterrupt\n", 130, 130), ("raise KeyboardInterrupt\n1 +\n", 130, 130),
    ("def f():\n    raise KeyboardInterrupt\n\nf()\n", 130, 130),
    ("exec('raise KeyboardInterrupt')\n", 130, 130),
    # before Python 3.14 a KeyboardInterrupt that ends an ``exec`` of a string counts, also where it is caught
    ("try:\n    exec('raise KeyboardInterrupt')\nexcept KeyboardInterrupt:\n    pass\n\n", 130, 0),
    # what undoes it: any later statement before Python 3.14, also an empty one; from 3.14 nothing but an exit
    ("raise KeyboardInterrupt\npass\n", 0, 130), ("raise KeyboardInterrupt\n\n", 0, 130),
    ("raise KeyboardInterrupt\n1/0\n", 0, 130), ("raise KeyboardInterrupt\nsys.exit(5)\n", 5, 5),
    ("raise KeyboardInterrupt\nsys.exit(0)\n", 0, 0),
    # a subclass counts from Python 3.14 (CPython shows it); before, the statement that defines it undoes it
    ("class K(KeyboardInterrupt): pass\n\nraise K\n", 0, 130),
    ("1/0\n", 0, 0), ("try:\n    raise KeyboardInterrupt\nexcept KeyboardInterrupt:\n    pass\n\n", 0, 0),
])
@pytest.mark.parametrize("how", ["file", "-m"])
def test_an_interrupted_statement_at_the_prompt_ends_the_session_by_sigint(tmp_path, how, typed, code,
                                                                          code_from_3_14):
    """kit#367, 2. Failed before on Python 3.12 and later: when the last statement typed at the prompt of
    ``python -i`` (or a REPL) was ended by a ``KeyboardInterrupt``, CPython dies by SIGINT at the end of input (130
    in a shell), but the Kit noted 0. Before Python 3.14 a later statement, also an empty one, undoes it (a syntax
    error does not); from 3.14 only an exit does, and only a ``KeyboardInterrupt`` that CPython shows counts."""
    done, recorded = _run_script(tmp_path, how, _EXCEPT_SEEN + "main()\n", typed, "-i", "-q")
    if STICKY:
        assert _unknown_or_real(recorded, _sigint_code(done.returncode) if os.name == "posix" else code_from_3_14), \
            done.stderr[-2000:]
        return
    if os.name == "posix":
        assert _sigint_code(done.returncode) == code, done.stderr[-2000:]
    assert recorded == code, done.stderr[-2000:]


@pytest.mark.skipif(sys.version_info < (3, 12), reason="before Python 3.12 the end of a session is not seen")
@pytest.mark.parametrize("how", ["file", "-c", "-m"])
@pytest.mark.parametrize("site", [True, False])
def test_an_interrupted_script_of_python_i_is_the_exit_code_unless_the_prompt_undoes_it(tmp_path, how, site):
    """kit#367, 2. The script of ``python -i`` ended by a ``KeyboardInterrupt`` counts as an interrupted statement
    too, and what CPython does before the first prompt decides: before Python 3.14 the readline set-up of ``site``
    evaluates strings as it imports ``rlcompleter``, which undoes it (exit 0); without ``site`` (``-S``), or from
    Python 3.14, where nothing undoes it, the process dies by SIGINT, which the Kit noted as 0 before."""
    options = ("-i", "-q") if site else ("-S", "-i", "-q")
    done, recorded = _run_script(tmp_path, how, _EXCEPT_SEEN + "main()\nraise KeyboardInterrupt\n", "", *options)
    assert "KeyboardInterrupt" in done.stderr
    if STICKY:
        assert _unknown_or_real(recorded, _sigint_code(done.returncode) if os.name == "posix" else 130), \
            done.stderr[-2000:]
        return
    if not site:
        assert recorded == 130, done.stderr[-2000:]
    assert recorded in (0, 130), done.stderr[-2000:]
    if os.name == "posix":
        assert recorded == _sigint_code(done.returncode), done.stderr[-2000:]


@pytest.mark.skipif(sys.version_info < (3, 12), reason="before Python 3.12 the end of a session is not seen")
@pytest.mark.parametrize("typed, code_from_3_14, recorded_from_3_14", [
    # shown before the exit is first watched: what CPython noted then cannot be told on Python 3.14
    ("1/0\nmain()\n", 0, None), ("raise KeyboardInterrupt\nmain()\n", 130, None),
    # a sys.excepthook of the session's own: a Ctrl-C at the basic prompt would reach it alone
    ("main()\nsys.excepthook = lambda *args: None\n", 0, None),
    ("main()\ndef h(*args):\n    raise KeyboardInterrupt\n\nsys.excepthook = h\n1/0\n", 130, 130),
    # a console of ``code`` shows its own, which CPython does not note
    ("main()\nimport code\ncode.InteractiveConsole().push('raise KeyboardInterrupt')\n", 0, 0),
])
def test_what_the_kit_cannot_see_of_an_interrupted_session_is_unknown(tmp_path, typed, code_from_3_14,
                                                                      recorded_from_3_14):
    """kit#367, 2, on Python 3.14, where nothing but an exit undoes a ``KeyboardInterrupt`` that CPython showed: one
    shown before the Kit watched the exit, or while a ``sys.excepthook`` of the session's own was in place, leaves
    the exit code unknown, never a wrong 0. Before Python 3.14 the later statements undo it, as the Kit notes."""
    sticky = sys.version_info >= (3, 14)
    done, recorded = _run_script(tmp_path, "file", _EXCEPT_SEEN, typed, "-i", "-q")
    code = code_from_3_14 if sticky else 0
    if sticky:
        assert _unknown_or_real(recorded, _sigint_code(done.returncode) if os.name == "posix" else code), \
            done.stderr[-2000:]
        return
    if os.name == "posix":
        assert _sigint_code(done.returncode) == code, done.stderr[-2000:]
    assert recorded == (recorded_from_3_14 if sticky else code), done.stderr[-2000:]


#: A script that hooks the exit watch as the first evaluation does, and writes the exit code the Kit noted to the file
#: ``OUT`` names when the process exits (a terminal holds no clean output to read it from).
_EXIT_TO_FILE = textwrap.dedent("""
    import atexit, json, os, sys
    from os_optics_kit.live import provider

    atexit.register(lambda: open(os.environ["OUT"], "w").write(json.dumps(provider.exit_code())))
    provider._hook_exit()
""")


def _on_a_terminal(tmp_path: Path, steps: list, *, basic: bool, tail: str = "", options: tuple = ("-i",),
                   inspect: bool = False) -> tuple[int, int | None]:
    """Run ``_EXIT_TO_FILE`` and ``tail`` under ``python -i`` (``options``, ``PYTHONINSPECT`` where ``inspect``) on a
    pseudo-terminal, its basic REPL (``basic``) or the one of Python 3.13: type each step, a line, at the prompt, or
    send SIGINT (``"SIGINT"``) to the line before as it runs; then end the input (Ctrl-D). The exit code as a shell
    gives it, and the one the Kit noted."""
    import pty
    import select

    try:
        leader, follower = pty.openpty()
    except OSError as error:
        pytest.skip(f"no pseudo-terminal here: {error}")
    ws, _ = _workspace(tmp_path, viewer=False)
    (ws / "s.py").write_text(_EXIT_TO_FILE + tail, encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k not in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, auto.AUTO_ENV, "PYTHON_BASIC_REPL", "PYTHONINSPECT")}
    env.update(PYTHONPATH=os.pathsep.join([str(ROOT / "tools"), str(ROOT), env.get("PYTHONPATH", "")]),
               OUT=str(ws / "out.json"), TERM="xterm")
    if basic:
        env["PYTHON_BASIC_REPL"] = "1"
    if inspect:
        env["PYTHONINSPECT"] = "1"
    process = subprocess.Popen([sys.executable, "-q", *options, "s.py"], stdin=follower, stdout=follower,
                               stderr=follower, cwd=ws, env=env, close_fds=True)
    os.close(follower)
    seen = bytearray()

    def settle(prompt: bool, wait_s: float = 30.0) -> None:
        """Read until the terminal is quiet for a moment, after a prompt where ``prompt``."""
        end, quiet = time.monotonic() + wait_s, time.monotonic() + 0.5
        while time.monotonic() < end and (time.monotonic() < quiet or prompt and b">>> " not in seen):
            if select.select([leader], [], [], 0.05)[0]:
                try:
                    seen.extend(os.read(leader, 65536))
                except OSError:
                    return
                quiet = time.monotonic() + 0.5

    try:
        settle(True)
        for step in steps:
            assert step == "SIGINT" or b">>> " in seen, bytes(seen[-2000:])  # (a line that runs shows none)
            del seen[:]
            if step == "SIGINT":
                process.send_signal(signal.SIGINT)
            else:
                os.write(leader, (step + "\r").encode())
            settle(step == "SIGINT" or not step.startswith("import time"))
        for _ in range(3):  # (a REPL may take a moment before it reads the end of input)
            os.write(leader, b"\x04")
            try:
                process.wait(5)
                break
            except subprocess.TimeoutExpired:
                settle(False, 1.0)
        process.wait(10)
    finally:
        if process.poll() is None:
            process.kill()
        os.close(leader)
    return _sigint_code(process.returncode), json.loads((ws / "out.json").read_text(encoding="utf-8"))


@pytest.mark.skipif(os.name != "posix", reason="a pseudo-terminal")
@pytest.mark.skipif(sys.version_info < (3, 12), reason="before Python 3.12 the end of a session is not seen")
@pytest.mark.parametrize("repl", ["basic", "3.13"])
@pytest.mark.parametrize("steps, basic_code, basic_code_from_3_14", [
    (["raise KeyboardInterrupt"], 130, 130), (["import time; time.sleep(60)", "SIGINT"], 130, 130),
    (["import time; time.sleep(60)", "SIGINT", "pass"], 0, 130), (["raise KeyboardInterrupt", "1/0"], 0, 130),
    # Ctrl-C at the prompt itself, while no statement runs
    (["SIGINT"], 0, 130), (["SIGINT", "sys.exit(0)"], 0, 0),
])
def test_an_interrupted_statement_at_the_prompt_of_a_terminal(tmp_path, repl, steps, basic_code,
                                                              basic_code_from_3_14):
    """kit#367, 2, on a terminal: the basic REPL dies by SIGINT when the input ends right after a statement that a
    typed ``raise KeyboardInterrupt`` or a real Ctrl-C (SIGINT) ended, and the Kit noted 0 before; from Python 3.14
    also after a Ctrl-C at the prompt, and whatever ran since, unless an exit. The REPL of Python 3.13 runs each
    statement itself and exits 0 then, as the Kit notes."""
    if repl == "3.13" and sys.version_info < (3, 13):
        pytest.skip("no such REPL before Python 3.13")
    code, recorded = _on_a_terminal(tmp_path, steps, basic=repl == "basic", tail="import sys\n")
    if STICKY:
        assert _unknown_or_real(recorded, code)
        return
    assert code == (basic_code if repl == "basic" else 0)
    assert recorded == code


@pytest.mark.skipif(os.name != "posix", reason="a pseudo-terminal")
@pytest.mark.skipif(sys.version_info < (3, 12), reason="before Python 3.12 the end of a session is not seen")
@pytest.mark.parametrize("repl", ["basic", "3.13"])
@pytest.mark.parametrize("tail, step, code, repl_code_from_3_14", [
    ("", "sys.exit(5)", 5, 1), ("", "sys.exit('no')", 1, 1), ("", "sys.exit(0)", 0, 0),
    ("raise KeyboardInterrupt\n", "sys.exit(5)", 5, 130),
])
def test_a_system_exit_at_the_prompt_after_the_script_of_python_i(tmp_path, repl, tail, step, code,
                                                                  repl_code_from_3_14):
    """kit#367, 2, on a terminal: a ``SystemExit`` at the prompt that follows the script of ``python -i`` ends the
    session with its code, but from Python 3.14 the REPL of Python 3.13 returns on it: the process exits 1 (0 for
    code 0), or dies by SIGINT after a ``KeyboardInterrupt`` that CPython showed, such as one that left the script;
    the Kit noted the ``SystemExit``'s code before."""
    if repl == "3.13" and sys.version_info < (3, 13):
        pytest.skip("no such REPL before Python 3.13")
    real, recorded = _on_a_terminal(tmp_path, [step], basic=repl == "basic", tail="import sys\n" + tail)
    if STICKY:
        assert _unknown_or_real(recorded, real)
        return
    assert real == code
    assert recorded == code


@pytest.mark.skipif(os.name != "posix", reason="a pseudo-terminal")
@pytest.mark.parametrize("inspect, tail, steps, code, code_before_3_12", [
    (True, "sys.exit(4)\n", [], 0, None), (True, "sys.exit(4)\n", ["sys.exit(5)"], 5, 5),
    (True, "pass\n", ["raise KeyboardInterrupt"], 130, None),
    (False, "os.environ['PYTHONINSPECT'] = '1'\n1/0\n", [], 0, None),
    # set by the script, it opens the prompt once the script is done; from Python 3.13 a SystemExit goes on to it too
    (False, "os.environ['PYTHONINSPECT'] = '1'\nsys.exit(4)\n", [], 0 if (3, 13) <= sys.version_info < (3, 14) else 4, 4),
    # from Python 3.14 that SystemExit ends the process from a file, as before 3.13, but not after the prompt opened
    (False, "os.environ['PYTHONINSPECT'] = '1'\n", ["sys.exit(6)"], 6, 6),
    (False, "os.environ['PYTHONINSPECT'] = '1'\n", [], 0, None),
])
def test_pythoninspect_opens_the_prompt_after_the_script_as_python_i_does(tmp_path, inspect, tail, steps, code,
                                                                          code_before_3_12):
    """kit#367, 3. Failed before: with ``PYTHONINSPECT`` and a terminal for input, the prompt follows the script as
    under ``python -i``, so a ``sys.exit(4)`` that leaves the script, or an exception, ends no process; the Kit, which
    looked at ``-i`` alone, noted 1 though the session then exits 0. Also where the script sets it."""
    recorded_code = code if sys.version_info >= (3, 12) else code_before_3_12
    real, recorded = _on_a_terminal(tmp_path, steps, basic=True, tail="import os, sys\n" + tail, options=(),
                                    inspect=inspect)
    if STICKY:
        assert _unknown_or_real(recorded, real)
        return
    assert real == code
    assert recorded == recorded_code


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


def test_the_commands_file_is_bounded_and_the_reader_follows_the_change_of_files(tmp_path, monkeypatch):
    ws, channel = _workspace(tmp_path)
    with open(channel / provider.COMMANDS_FILE, "wb") as handle:  # an earlier kit's, never trimmed
        line = {"schema": provider.COMMAND_SCHEMA, "t": 1.0}
        for k in range(200):
            handle.write(json.dumps({**line, "label": f"old {k}"}).encode() + b"\n")
    monkeypatch.setattr(provider, "COMMANDS_MAX_BYTES", 2000)
    tail = provider.CommandTail(channel)
    first = [record["label"] for record in tail.read()]
    assert first == [f"old {k}" for k in range(200 - len(first), 200)] and 10 < len(first) < 40
    read: list[str] = []
    for k in range(60):
        assert provider.record_command(channel, f"new {k}", [], 0, 0.1, folder=ws)
        assert provider.read_commands(channel)[0][-1]["label"] == f"new {k}"  # shown at once, also the last of a file
        if k % 3 == 0:
            read += [record["label"] for record in tail.read()]
    read += [record["label"] for record in tail.read()]
    assert read == [f"new {k}" for k in range(60)]  # none lost, none twice
    files = sorted(path.name for path in channel.glob("commands*"))
    assert files == ["commands.1.jsonl", "commands.jsonl"]
    assert all((channel / name).stat().st_size < 2500 for name in files)
    later = [record["label"] for record in provider.CommandTail(channel).read()]
    assert later == [f"new {k}" for k in range(60 - len(later), 60)] and len(later) >= 5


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


def test_an_analysis_that_exits_ends_with_its_exit_code(tmp_path):
    pytest.importorskip("os_optics")
    ws, channel = _workspace(tmp_path)
    shutil.copyfile(PROJECT, ws / "p.json")
    with pytest.raises(SystemExit), activity.command_feed("field-points", [str(ws / "p.json")]):
        raise SystemExit(64)
    assert registry.read_end(channel, registry.list_case_ids(channel)[0], 1)["exit_code"] == 64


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
