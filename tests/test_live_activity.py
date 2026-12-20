"""``live.activity``: the Kit's long analyses (``field-points``, ``optimize``, ``tolerance``, ...) as live attempts
of their Project while they run, where a product asks for it (OS_OPTICS_KIT_LIVE_AUTO).

The command-line reading, the thinning and the fall-backs need no Engine; the last tests evaluate a fast case for
real, in temporary folders (the user's cache is a temporary folder too)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from os_optics_kit import cli
from os_optics_kit.live import activity, auto
from os_optics_kit.live.capture import SESSION_ENVS
from os_optics_kit.live.channel import CHANNEL_ENV

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "cases" / "detector-measurements" / "project.json"
DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    for name in (*SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, "OS_OPTICS_KIT_LIVE_AGENT", auto.AUTO_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))


# ------------------------------------------------------------------------------------------- the command's Project

def test_the_project_is_the_first_json_positional_or_the_one_its_specification_names(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "p.json").write_text(json.dumps({"schema": "opensci.project"}), encoding="utf-8")
    (tmp_path / "work" / "spec.json").write_text(json.dumps({"schema": "os-optics-kit.optimize-spec",
                                                             "project": "p.json"}), encoding="utf-8")
    (tmp_path / "other.json").write_text(json.dumps({"schema": "something.else"}), encoding="utf-8")
    project = Path("work/p.json")
    assert activity.project_of(["work/p.json", "--plane", "image", "--out", "fp"]) == (project, Path("fp"))
    assert activity.project_of(["--plane", "image", "work/p.json", "--out=fp 2"]) == (project, Path("fp 2"))
    assert activity.project_of(["work/spec.json", "--out", "opt", "--workers", "1"]) == (project, Path("opt"))
    assert activity.project_of(["work/spec.json"]) == (project, None)
    # nothing certain: no feed
    assert activity.project_of(["other.json"]) is None
    assert activity.project_of(["missing.json", "--out", "x"]) is None
    assert activity.project_of(["--edits", "work/p.json"]) is None  # an option's value, not the positional
    assert activity.project_of(["--help"]) is None


def test_a_study_spec_names_its_project_by_base_project_and_base_overrides_it(tmp_path, monkeypatch):
    """sweep, sensitivity and tolerance specs name their Project ``base_project`` (a path relative to the spec, or an
    object with ``file``); ``--base`` overrides it, as those commands do. So an OS_OPTICS_KIT_LIVE_AUTO sweep shows as
    running on its Project's case."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "base.json").write_text(json.dumps({"schema": "opensci.project"}), encoding="utf-8")
    (tmp_path / "alt.json").write_text(json.dumps({"schema": "opensci.project"}), encoding="utf-8")
    (tmp_path / "work" / "sweep.json").write_text(json.dumps({"base_project": "base.json", "parameters": []}),
                                                  encoding="utf-8")
    (tmp_path / "work" / "planned.json").write_text(json.dumps({"base_project": {"file": "base.json"}}),
                                                    encoding="utf-8")
    (tmp_path / "work" / "nobase.json").write_text(json.dumps({"base_project": "gone.json"}), encoding="utf-8")
    base = Path("work/base.json")
    assert activity.project_of(["work/sweep.json", "--out", "s"]) == (base, Path("s"))
    assert activity.project_of(["work/planned.json"]) == (base, None)
    assert activity.project_of(["work/sweep.json", "--base", "alt.json", "--out", "s"]) == (Path("alt.json"), Path("s"))
    assert activity.project_of(["work/sweep.json", "--base=alt.json"]) == (Path("alt.json"), None)
    assert activity.project_of(["work/nobase.json", "--out", "s"]) is None
    assert activity.project_of(["work/nobase.json", "--base", "alt.json"]) == (Path("alt.json"), None)


# ------------------------------------------------------------------------------------------- no feed, no difference

def test_without_the_request_a_command_runs_as_before(tmp_path, monkeypatch):
    shutil.copyfile(PROJECT, tmp_path / "p.json")
    monkeypatch.setenv(CHANNEL_ENV, str(tmp_path / "channel"))
    with activity.command_feed("field-points", [str(tmp_path / "p.json")]) as feed:
        assert feed is None
    with cli._live_feed("field-points", [str(tmp_path / "p.json")]) as feed:
        assert feed is None
    assert not (tmp_path / "channel").exists()


def test_only_the_analyses_are_fed_and_only_with_a_project(tmp_path, monkeypatch):
    shutil.copyfile(PROJECT, tmp_path / "p.json")
    monkeypatch.setenv(CHANNEL_ENV, str(tmp_path / "channel"))
    monkeypatch.setenv(auto.AUTO_ENV, "1")
    with cli._live_feed("summary", [str(tmp_path / "p.json")]) as feed:  # not an analysis
        assert feed is None
    with cli._live_feed("optimize", ["--help"]) as feed:  # no Project on the command line
        assert feed is None
    assert not (tmp_path / "channel").exists()


def test_a_feed_that_cannot_start_never_stops_the_command(tmp_path, monkeypatch):
    shutil.copyfile(PROJECT, tmp_path / "p.json")
    monkeypatch.setenv(auto.AUTO_ENV, "1")
    monkeypatch.setattr(activity, "_open", lambda *a: (_ for _ in ()).throw(OSError("no channel")))
    ran = []
    with activity.command_feed("field-points", [str(tmp_path / "p.json")]) as feed:
        ran.append(feed)
    assert ran == [None]


def test_the_bodys_exception_passes_through(tmp_path, monkeypatch):
    with pytest.raises(ZeroDivisionError):
        with activity.command_feed("optimize", ["nothing.json"]):
            1 / 0


# ------------------------------------------------------------------------------------------- thinning

class Writer:
    def __init__(self):
        self.events, self.ended = [], None

    def event(self, record):
        self.events.append(record)

    def end(self, **fields):
        self.ended = fields


class Beater:
    def stop(self):
        pass


def test_a_burst_of_reports_is_thinned_and_the_analysis_names_the_gaps(monkeypatch):
    writer = Writer()
    clock = iter([10.0 + 0.001 * i for i in range(400)] + [20.0, 30.0])
    monkeypatch.setattr(activity.time, "monotonic", lambda: next(clock))
    feed = activity.Feed(writer, Beater(), "runs/x", "optimize")
    for index in range(400):  # 0.4 s of reports
        feed.record({"event": "progress", "phase": "trace" if index else None, "phases": ["trace"] if index else []})
    assert 1 <= len(writer.events) <= 1 + int(0.4 * activity.MAX_RECORDS_S) + 1
    assert writer.events[0]["phase"] == "optimize" and writer.events[0]["phases"] == ["optimize"]
    assert feed.dropped == 400 - len(writer.events)
    feed.record({"event": "progress", "phase": "trace"})  # later: written again
    assert writer.events[-1]["phase"] == "trace"
    feed.close(0)
    feed.close(1)  # the first verdict stays
    assert writer.ended == {"exit_code": 0, "run_dir": "runs/x", "execution_outcome": None}
    written = len(writer.events)
    feed.record({"event": "progress", "phase": "trace"})  # after the end: dropped
    assert len(writer.events) == written


def test_a_writer_that_fails_never_reaches_the_evaluation():
    class Broken(Writer):
        def event(self, record):
            raise OSError("disk full")

    feed = activity.Feed(Broken(), Beater(), "r", "sweep")
    feed.record({"event": "progress"})
    feed.close(0)


# ------------------------------------------------------------------------------------------- real evaluations

def test_an_analysis_is_a_live_attempt_with_the_engines_progress_and_no_run(tmp_path, monkeypatch):
    """What ``cli.main`` does for ``field-points``: the evaluations of the command's process report to the channel
    as an attempt that names the command and ends without a run; the Project's version does not take its case over."""
    pytest.importorskip("os_optics")
    from os_optics.local import EvaluationSession, load_project

    ws = tmp_path / "ws"
    ws.mkdir()
    shutil.copyfile(PROJECT, ws / "p.json")
    channel = tmp_path / "channel"
    monkeypatch.setenv(CHANNEL_ENV, str(channel))
    monkeypatch.setenv("DSH_OSO_ROOT_SESSION_ID", "conversation-a")
    monkeypatch.setenv(auto.AUTO_ENV, "1")
    monkeypatch.setattr(activity, "MAX_RECORDS_S", 1000.0)
    with cli._live_feed("field-points", [str(ws / "p.json"), "--out", str(ws / "fp")]) as feed:
        assert feed is not None
        document = json.loads((ws / "p.json").read_text(encoding="utf-8"))
        EvaluationSession().evaluate(load_project(document))
        start = json.loads(next(channel.rglob("attempts/1.json")).read_text(encoding="utf-8"))
        assert not list(channel.rglob("end-1.json"))  # running
        feed.close(0)
    assert (start["activity"], start["session"]) == ("field-points", "conversation-a")
    assert start["run_dir"] == (ws / "fp").resolve().as_posix()
    end = json.loads(next(channel.rglob("end-1.json")).read_text(encoding="utf-8"))
    assert end["exit_code"] == 0 and end["run_manifest"] is None and end["events"] > 0, end
    records = [json.loads(line)["rec"] for line in
               next(channel.rglob("events-1.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert len(records) == end["events"] and all(r.get("phase") for r in records)
    assert {"phase_started", "phase_ended"} <= {r["event"] for r in records}


def test_a_failed_analysis_ends_as_failed_and_an_interrupt_stays_an_interrupt(tmp_path, monkeypatch):
    pytest.importorskip("os_optics")
    shutil.copyfile(PROJECT, tmp_path / "p.json")
    channel = tmp_path / "channel"
    monkeypatch.setenv(CHANNEL_ENV, str(channel))
    monkeypatch.setenv(auto.AUTO_ENV, "1")
    with pytest.raises(RuntimeError):
        with activity.command_feed("tolerance", [str(tmp_path / "p.json")]):
            raise RuntimeError("the analysis failed")
    with pytest.raises(KeyboardInterrupt):
        with activity.command_feed("tolerance", [str(tmp_path / "p.json")]):
            raise KeyboardInterrupt
    codes = sorted(json.loads(p.read_text(encoding="utf-8"))["exit_code"] for p in channel.rglob("end-*.json"))
    assert codes == [1, 130]


def test_a_studys_own_monitor_reports_to_the_feed(tmp_path, monkeypatch):
    """Study evaluations bring their own monitor (limits, cancellation), so the Engine's active monitor is not
    theirs: their reports are tapped."""
    pytest.importorskip("os_optics")
    import time

    from os_optics_kit.study import evaluators

    seen = []
    previous = evaluators.set_progress_tap(seen.append)
    try:
        monitor = evaluators._monitor({"time_limit_s": None, "max_memory_mib": None}, time.monotonic(), {})
        monitor.on_progress({"event": "progress", "phase": "trace"})
        evaluators.set_progress_tap(lambda report: 1 / 0)  # a listener that fails is dropped
        monitor.on_progress({"event": "progress", "phase": "trace"})
    finally:
        assert evaluators.set_progress_tap(previous) is not None
    assert seen == [{"event": "progress", "phase": "trace"}]
    assert evaluators._PROGRESS_TAP is previous
