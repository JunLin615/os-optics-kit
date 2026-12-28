"""The live channel (the legacy stream writer and reader) and ``os-optics-kit live run`` against a stand-in Engine:
no Engine needed. The design-case registry has its own tests (test_live_registry.py).

The stand-in is a package named ``os_optics`` on the child's PYTHONPATH whose ``__main__`` prints progress records
on stderr and a summary on stdout, as ``os-optics project run --progress json`` does (and moves a manifest into the
run directory when it completes).
"""

from __future__ import annotations

import hashlib
import io
import contextlib
import json
import os
import shutil
from pathlib import Path
import signal
import socket
import subprocess
import sys
import textwrap
import time
import unittest
from unittest import mock

from os_optics_kit import live_tool
from os_optics_kit.live import capture, registry
from os_optics_kit.live.capture import SESSION_ENVS
from os_optics_kit.live import channel as live_channel
from os_optics_kit.live.channel import (
    CHANNEL_ENV,
    END_SCHEMA,
    STREAM_SCHEMA,
    ChannelReader,
    ChannelWriter,
    atomic_write_json,
    channels_root,
    default_channel,
    default_label,
    default_stream_id,
    folder_channel,
    valid_stream_id,
)
from tests.workflow_fixtures import ROOT, TempDir, requires_engine

FAKE_ENGINE = textwrap.dedent('''
    import hashlib, json, os, sys, time
    def rec(event, phase, done=0):
        line = {"event": event, "phase": phase, "phases": [phase], "completed_phases": [], "done": done,
                "total": None, "unit": "beam paths", "elapsed_s": 0.0, "memory_bytes": 1, "peak_memory_bytes": 1}
        sys.stderr.write(json.dumps(line) + "\\n"); sys.stderr.flush()
    args = sys.argv[1:]
    assert args[:2] == ["project", "run"] and "--progress" in args, args
    out_dir = args[args.index("--out-dir") + 1]
    mode = os.environ.get("FAKE_ENGINE_MODE", "ok")
    if mode == "echo":  # a refusal that names the Project path it was given, in the forms an Engine may print it
        sys.stderr.write("error: cannot read the project: " + repr(args[2]) + "\\n")
        print(json.dumps({"status": "ERROR", "given": args[2], "absolute": os.path.abspath(args[2])}))
        print(json.dumps({"raw": os.path.abspath(args[2])}, ensure_ascii=False))
        raise SystemExit(64)
    rec("phase_started", "lower")
    sys.stderr.write("a plain warning line\\n" + json.dumps({"warning": {"code": "W"}}) + "\\n"); sys.stderr.flush()
    if mode == "hold":  # waits until the test's release file exists (bounded), then ends as a cancelled run
        rec("phase_started", "untraced_light")
        if os.environ.get("FAKE_ENGINE_PID_FILE"):  # this interpreter's own id (a venv's python.exe is a launcher)
            with open(os.environ["FAKE_ENGINE_PID_FILE"] + ".tmp", "w") as handle:
                handle.write(str(os.getpid()))
            os.replace(os.environ["FAKE_ENGINE_PID_FILE"] + ".tmp", os.environ["FAKE_ENGINE_PID_FILE"])
        release, give_up = os.environ["FAKE_ENGINE_RELEASE"], time.monotonic() + 120
        while not os.path.exists(release) and time.monotonic() < give_up:
            time.sleep(0.05)
        print(json.dumps({"status": "CANCELLED", "execution": {"outcome": "CANCELLED"}}, indent=1))
        raise SystemExit(130)
    if mode == "wait":
        try:
            rec("phase_started", "untraced_light")
            give_up = time.monotonic() + 120  # (no test that fails leaves it behind for good)
            while time.monotonic() < give_up:
                time.sleep(0.05)
        except KeyboardInterrupt:
            print(json.dumps({"status": "CANCELLED", "execution": {"outcome": "CANCELLED"}}, indent=1))
            raise SystemExit(130)
    for done in (1, 2, 3):
        rec("progress", "untraced_light", done)
    os.makedirs(out_dir, exist_ok=True)
    # As the Engine does: the Project it read (here as read: already the Engine's form) and the manifest naming it.
    with open(args[2], "rb") as handle:
        project = handle.read()
    with open(os.path.join(out_dir, "project.json"), "wb") as handle:
        handle.write(project)
    tmp = os.path.join(out_dir, "manifest.json.tmp")
    with open(tmp, "w") as handle:
        handle.write(json.dumps({"run": time.time_ns(), "pid": os.getpid(), "files": [
            {"name": "project.json", "role": "project", "sha256": hashlib.sha256(project).hexdigest()}]}))
    os.replace(tmp, os.path.join(out_dir, "manifest.json"))
    print(json.dumps({"status": "FAIL", "execution": {"outcome": "COMPLETED"}, "extra": sys.argv[-1]}, indent=1))
    raise SystemExit(1)
''')


#: ``live_tool.main`` in a child process with the Engine check passed (the stand-in Engine is not a real one).
RUN_LIVE_TOOL = ("import sys\nfrom unittest import mock\nfrom os_optics_kit import live_tool\n"
                 "with mock.patch('os_optics_kit.live.capture.require_engine'):\n"
                 "    raise SystemExit(live_tool.main(sys.argv[1:]))")


def _fake_engine(root: Path) -> Path:
    package = root / "fake_engine" / "os_optics"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "__main__.py").write_text(FAKE_ENGINE, encoding="utf-8")
    return package.parent


def fake_env(tmp: Path, mode: str) -> dict:
    """The environment of a child that runs the stand-in Engine (``mode``: ok | wait | hold, which also needs
    ``FAKE_ENGINE_RELEASE``) and this kit's sources."""
    env = dict(os.environ)
    engine = tmp / "fake_engine"
    if not engine.is_dir():
        _fake_engine(tmp)
    env["PYTHONPATH"] = os.pathsep.join([str(engine), str(ROOT / "tools"), env.get("PYTHONPATH", "")])
    env["FAKE_ENGINE_MODE"] = mode
    env.pop(CHANNEL_ENV, None)
    for name in SESSION_ENVS:  # a run records the conversation its caller names, none here (not the shell's)
        env.pop(name, None)
    # The per-user run-directory locks (channels_root's parent) of the test, not of the user running it.
    env["XDG_CACHE_HOME"] = env["LOCALAPPDATA"] = str(tmp / "user-cache")
    return env


def _project(root: Path, name: str = "project.json") -> Path:
    folder = root / "bench"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    sources = [{"instance_id": f"S{i}", "source_model": {"wavelength_nm": w}}
               for i, w in enumerate((532, {"value": 0.6328, "unit": "um"}, 532))]
    path.write_text(json.dumps({"schema": "opensci.project", "compute_budget": {"max_paths": 64},
                                "components": sources}), encoding="utf-8")
    return path


def _line(seq, rec=None, t=1.0) -> bytes:
    return (json.dumps({"seq": seq, "t": t, "rec": rec if rec is not None else {"event": "progress", "done": seq}})
            + "\n").encode()


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _stream_doc(stream_id: str, attempt: int, **extra) -> dict:
    return {"schema": STREAM_SCHEMA, "schema_version": 1, "stream_id": stream_id, "attempt": attempt,
            "started_at": extra.pop("started_at", "2026-01-01T00:00:00.000Z"), **extra}


class NamesTests(unittest.TestCase):
    def test_stream_id_grammar(self):
        for good in ("a", "0", "sonnar-1a2b3c", "x.y_z-1", "a" * 64):
            self.assertTrue(valid_stream_id(good), good)
        for bad in ("", "A", "-a", ".a", "a/b", "..", "a" * 65, "a b", None, 3):
            self.assertFalse(valid_stream_id(bad), bad)

    def test_defaults_follow_the_project(self):
        with TempDir() as tmp, mock.patch.dict(os.environ, {CHANNEL_ENV: ""}):
            usual = _project(tmp)
            named = _project(tmp, "My Lens (v2).json")
            self.assertEqual(default_label(usual), "bench")
            self.assertEqual(default_label(named), "My Lens (v2)")
            self.assertRegex(default_stream_id(usual), r"^bench-[0-9a-f]{6}$")
            self.assertRegex(default_stream_id(named), r"^my-lens-v2-[0-9a-f]{6}$")
            self.assertTrue(valid_stream_id(default_stream_id(named)))
            # Every Project of one folder shares one channel, in the user's own cache folder (never a shared /tmp).
            self.assertEqual(default_channel(usual), default_channel(named))
            self.assertEqual(default_channel(usual).parent, channels_root())
            self.assertEqual(channels_root().parts[-2:], ("os-optics-kit", "live"))
            self.assertNotEqual(default_channel(usual), default_channel(tmp / "elsewhere" / "p.json"))
            # The environment names one channel for every Project (an orchestrator's workers in many folders).
            with mock.patch.dict(os.environ, {CHANNEL_ENV: str(tmp / "shared")}):
                self.assertEqual(default_channel(usual), tmp / "shared")
                self.assertEqual(default_channel(tmp / "elsewhere" / "p.json"), tmp / "shared")
                self.assertEqual(folder_channel(usual).parent, channels_root())

    def test_a_project_in_a_workspace_uses_the_workspace_channel(self):
        """A Project anywhere in a workspace (a design tree's ``.os-optics/VERSION`` in its folder or above) and that
        workspace's Viewer meet in ``<workspace>/.os-optics/live``: a folder a run confined to its workspace (an agent's
        sandboxed shell) can write. Outside a workspace the user's cache keeps one channel per folder."""
        from os_optics_kit.tree import store as tree_store

        with TempDir() as tmp, mock.patch.dict(os.environ, {CHANNEL_ENV: "", "XDG_CACHE_HOME": str(tmp / "cache"),
                                                            "LOCALAPPDATA": str(tmp / "cache")}):
            workspace = tmp / "ws"
            tree_store.open_store(workspace, create=True)
            channel = workspace.resolve() / ".os-optics" / "live"
            for inside in (workspace / "a.json", workspace / "designs" / "x" / "p.json",
                           workspace / "results" / "r1"):  # a run directory stands where its Project would
                self.assertEqual(default_channel(inside), channel, inside)
                self.assertEqual(live_channel.store_workspace(inside), workspace.resolve())
            self.assertEqual(live_channel.workspace_channel(workspace), workspace / ".os-optics" / "live")
            self.assertEqual(live_channel.run_dirs_lock_roots(workspace / "results" / "r1"),
                             [channels_root().parent / "run-dirs", channel / "run-dirs"])
            outside = tmp / "elsewhere" / "p.json"
            self.assertEqual(default_channel(outside), folder_channel(outside))
            self.assertEqual(default_channel(outside).parent, channels_root())
            self.assertEqual(live_channel.run_dirs_lock_roots(tmp / "elsewhere" / "r"),
                             [channels_root().parent / "run-dirs"])
            # The nearest workspace wins (a workspace inside another).
            inner = workspace / "sub"
            tree_store.open_store(inner, create=True)
            self.assertEqual(default_channel(inner / "p.json"), inner.resolve() / ".os-optics" / "live")
            # The environment still names one channel for every Project, in a workspace or not.
            with mock.patch.dict(os.environ, {CHANNEL_ENV: str(tmp / "shared")}):
                self.assertEqual(default_channel(workspace / "a.json"), (tmp / "shared").resolve())
            # What an earlier kit published for the folder stays in the cache and is named, never moved.
            self.assertIsNone(live_channel.earlier_channel(workspace / "a.json"))
            folder_channel(workspace / "a.json").mkdir(parents=True)
            self.assertEqual(live_channel.earlier_channel(workspace / "a.json"), folder_channel(workspace / "a.json"))
            self.assertIsNone(live_channel.earlier_channel(outside))

    def test_a_folder_keeps_the_cache_channel_it_used_before_a_workspace_was_created_around_it(self):
        """``view P --live`` and ``live run`` in a folder without a design tree use its cache channel; the first ``node
        commit`` then creates the workspace around the folder. The folder keeps that channel, so the Viewer started
        before still receives the later runs and a case's versions and attempts go on in one channel. Other folders
        of the workspace, and a folder whose cache channel only an earlier kit used, get the workspace's channel."""
        from os_optics_kit.tree import store as tree_store

        with TempDir() as tmp, mock.patch.dict(os.environ, {CHANNEL_ENV: "", "XDG_CACHE_HOME": str(tmp / "cache"),
                                                            "LOCALAPPDATA": str(tmp / "cache")}):
            project = tmp / "bench" / "p.json"
            cache = folder_channel(project)
            self.assertEqual(default_channel(project), cache)
            live_channel.keep_folder_channel(tmp / "shared", project)  # not the folder's channel: nothing to keep
            self.assertFalse((tmp / "shared").exists())
            live_channel.keep_folder_channel(cache, project)  # what view --live and live run do with it
            self.assertEqual(_read(cache / live_channel.FOLDER_MARK)["folder"], project.parent.resolve().as_posix())
            if os.name != "nt":
                self.assertEqual(cache.stat().st_mode & 0o777, 0o700)
            tree_store.open_store(tmp / "bench", create=True)  # the first node commit
            workspace_channel = (tmp / "bench").resolve() / ".os-optics" / "live"
            self.assertEqual(default_channel(project), cache)
            self.assertEqual(default_channel(tmp / "bench" / "sub" / "q.json"), workspace_channel)
            self.assertIsNone(live_channel.earlier_channel(project))  # it is the channel, not an earlier one
            older = tmp / "older" / "p.json"
            folder_channel(older).mkdir(parents=True)  # an earlier kit's channel: never marked
            tree_store.open_store(older.parent, create=True)
            self.assertEqual(default_channel(older), older.parent.resolve() / ".os-optics" / "live")
            self.assertEqual(live_channel.earlier_channel(older), folder_channel(older))


class WriterReaderTests(unittest.TestCase):
    """The stream layout earlier kits wrote (``streams/``), which the viewer still reads."""

    def test_attempts_events_and_end(self):
        with TempDir() as channel:
            reader = ChannelReader(channel)
            self.assertEqual(reader.poll(), [])  # no channel folder yet
            writer = ChannelWriter(channel, "s1")
            self.assertEqual(writer.begin({"label": "S", "started_at": "t0"}), 1)
            writer.event({"event": "phase_started", "phase": "lower"})
            writer.event({"event": "progress", "phase": "trace", "done": 5})
            events = reader.poll()
            self.assertEqual([e["kind"] for e in events], ["stream", "progress", "progress"])
            self.assertEqual(events[0]["stream"]["label"], "S")
            self.assertEqual([e["seq"] for e in events[1:]], [1, 2])
            self.assertEqual(events[2]["rec"]["done"], 5)
            writer.end(exit_code=0, run_dir="/r", execution_outcome="COMPLETED")
            events = reader.poll()
            self.assertEqual([e["kind"] for e in events], ["end"])
            self.assertEqual(events[0]["end"]["schema"], END_SCHEMA)
            self.assertEqual(events[0]["end"]["events"], 2)
            self.assertEqual(reader.poll(), [])

            # The next run of the stream is attempt 2; the reader follows it from its first record.
            second = ChannelWriter(channel, "s1")
            self.assertEqual(second.begin({"label": "S"}), 2)
            second.event({"event": "progress", "done": 1})
            events = reader.poll()
            self.assertEqual([(e["kind"], e["attempt"]) for e in events], [("stream", 2), ("progress", 2)])
            self.assertEqual(reader.streams["s1"].counters(), {"events": 1, "gaps": 0, "malformed": 0, "last_seq": 1})

    def test_an_attempt_is_claimed_exclusively(self):
        with TempDir() as channel:
            first, second = ChannelWriter(channel, "s"), ChannelWriter(channel, "s")
            self.assertEqual((first.begin({}), second.begin({})), (1, 2))

    def test_partial_malformed_gap_duplicate_and_truncated_end(self):
        with TempDir() as channel:
            folder = channel / "streams" / "s"
            folder.mkdir(parents=True)
            reader = ChannelReader(channel)
            (folder / "stream.json").write_text('{"schema": "os-optics-kit.live.str', encoding="utf-8")
            self.assertEqual(reader.poll(), [])  # a stream.json that does not parse waits
            atomic_write_json(folder / "stream.json", _stream_doc("s", 1))
            events_file = folder / "events-1.jsonl"
            with open(events_file, "ab") as handle:
                handle.write(_line(1) + _line(2)[:9])  # a line cut in the middle of its write
            events = reader.poll()
            self.assertEqual([(e["kind"], e.get("seq")) for e in events], [("stream", None), ("progress", 1)])
            with open(events_file, "ab") as handle:
                handle.write(_line(2)[9:])  # the rest of the line
                handle.write(b"not json\n")
                handle.write(b'{"seq": 3}\n')  # no rec
                handle.write(b'{"seq": 3, "t": NaN, "rec": {}}\n')  # not strict JSON
                handle.write(_line(2))  # duplicate
                handle.write(_line(5))  # 3 and 4 never arrive
                handle.write(b'{"seq": 6, "t": 1e999, "rec": {}}\n')  # parses, but no finite time
            events = reader.poll()
            self.assertEqual([(e["kind"], e.get("seq")) for e in events],
                             [("progress", 2), ("gap", None), ("progress", 5), ("progress", 6)])
            self.assertEqual((events[1]["missing_from"], events[1]["missing_to"]), (3, 4))
            self.assertIsNone(events[3]["t"])
            self.assertEqual(reader.streams["s"].counters(), {"events": 4, "gaps": 1, "malformed": 3, "last_seq": 6})

            end_file = folder / "end-1.json"
            end_file.write_text('{"schema": "os-optics-kit.live.end", "attem', encoding="utf-8")
            self.assertEqual(reader.poll(), [])  # a truncated end is not an end
            atomic_write_json(end_file, {"schema": END_SCHEMA, "schema_version": 1, "stream_id": "s", "attempt": 1,
                                         "exit_code": 0})
            with open(events_file, "ab") as handle:
                handle.write(_line(7))
            # The last records come before the end that follows them.
            self.assertEqual([e["kind"] for e in reader.poll()], ["progress", "end"])

    def test_streams_found_together_are_listed_in_start_order(self):
        with TempDir() as channel:
            for stream_id, started in (("a", "2026-01-01T00:00:02Z"), ("b", "2026-01-01T00:00:01Z")):
                folder = channel / "streams" / stream_id
                folder.mkdir(parents=True)
                atomic_write_json(folder / "stream.json", _stream_doc(stream_id, 1, started_at=started))
            (channel / "streams" / "Not-A-Stream").mkdir()
            events = ChannelReader(channel).poll()
            self.assertEqual([e["stream_id"] for e in events], ["b", "a"])

    def test_new_attempt_drains_the_old_one_first(self):
        with TempDir() as channel:
            reader = ChannelReader(channel)
            first = ChannelWriter(channel, "s")
            first.begin({})
            first.event({"done": 1})
            reader.poll()
            first.event({"done": 2})
            first.end(exit_code=130, run_dir="/r", execution_outcome="CANCELLED")
            second = ChannelWriter(channel, "s")
            second.begin({})
            second.event({"done": 1})
            events = reader.poll()
            self.assertEqual([(e["kind"], e["attempt"]) for e in events],
                             [("progress", 1), ("end", 1), ("stream", 2), ("progress", 2)])

    def test_a_new_attempt_in_the_same_tick_of_the_file_clock_is_seen(self):
        """kit#220 item 9: the flaky drain test on Windows, made certain. Two attempts that write stream.json within one
        tick of the file clock (often 15.6 ms there) at the same size give it the same time; it is still a new file."""
        with TempDir() as channel:
            reader = ChannelReader(channel)
            first = ChannelWriter(channel, "s")
            first.begin({})
            first.event({"done": 1})
            stream = channel / "streams" / "s" / "stream.json"
            before = stream.stat()
            self.assertEqual([e["kind"] for e in reader.poll()], ["stream", "progress"])
            first.end(exit_code=0, run_dir="/r", execution_outcome=None)
            second = ChannelWriter(channel, "s")
            second.begin({})
            os.utime(stream, ns=(before.st_atime_ns, before.st_mtime_ns))  # the same tick
            after = stream.stat()
            self.assertEqual((after.st_mtime_ns, after.st_size), (before.st_mtime_ns, before.st_size))
            self.assertEqual([(e["kind"], e["attempt"]) for e in reader.poll()], [("end", 1), ("stream", 2)])

    def test_a_vanished_stream_folder_is_tolerated(self):
        with TempDir() as channel:
            writer = ChannelWriter(channel, "s")
            writer.begin({})
            reader = ChannelReader(channel)
            reader.poll()
            writer.end(exit_code=0, run_dir="/r", execution_outcome=None)  # Windows removes no file that is open
            for path in sorted((channel / "streams" / "s").iterdir()):
                path.unlink()
            (channel / "streams" / "s").rmdir()
            self.assertEqual(reader.poll(), [])

    def test_writer_failures_never_raise(self):
        with TempDir() as tmp:
            blocker = tmp / "file"
            blocker.write_text("x", encoding="utf-8")
            writer = ChannelWriter(blocker / "channel", "s")  # a channel under a file cannot be created
            self.assertIsNone(writer.begin({}))
            self.assertIsNotNone(writer.error)
            writer.event({"done": 1})
            writer.end(exit_code=0, run_dir="/r", execution_outcome=None)
            self.assertFalse(writer.active)
            odd = ChannelWriter(tmp / "channel", "s")
            self.assertIsNone(odd.begin({"compute_budget": float("nan")}))  # not strict JSON: no channel, no error
            odd.event({"done": 1})


class ChangesTests(unittest.TestCase):
    def test_edit_record_only_when_it_describes_the_project(self):
        with TempDir() as tmp:
            project = _project(tmp, "variant.json")
            sha = capture.hashlib.sha256(project.read_bytes()).hexdigest()
            ops = [{"op": "set_source_model", "instance_id": "SRC0", "changes": {}},
                   {"op": "set_optical_model_value", "model_id": "M1", "path": "/x", "value": 1},
                   {"op": "transform", "selector": {"ids": ["L1", "L2"], "groups": ["G"]}},
                   {"op": "set_target", "target_id": "spot"}, {"op": "set_pose", "instance_id": "SRC0"}]
            record = project.with_name("variant.changes.json")
            record.write_text(json.dumps({"ops": ops, "output": {"sha256": sha}}), encoding="utf-8")
            changes = capture._changes(project, sha)
            self.assertEqual(changes["targets"], ["SRC0", "M1", "L1", "L2", "G", "spot"])
            self.assertEqual(changes["ops"], ops)
            self.assertIsNone(changes["base_document_sha256"])  # a record without its base links nothing
            self.assertIsNone(capture._changes(project, "0" * 64))  # an edit of other bytes is not this Project's
            # The base the edit started from (``base.document_sha256``) is what links the version to its parent.
            record.write_text(json.dumps({"ops": ops, "output": {"sha256": sha},
                                          "base": {"document_sha256": "b" * 64}}), encoding="utf-8")
            self.assertEqual(capture._changes(project, sha)["base_document_sha256"], "b" * 64)
            record.write_text("[1, 2", encoding="utf-8")
            self.assertIsNone(capture._changes(project, sha))


class LiveRunTests(unittest.TestCase):
    def _env(self, tmp: Path, mode: str) -> dict:
        return fake_env(tmp, mode)

    def test_a_run_confined_to_its_workspace_publishes_without_options(self):
        """The failure an agent met (os-optics-kit live run through the DSH shell tool's workspace-write sandbox):
        nothing but the workspace may be written, here the user's cache folder is a file. The run publishes to the
        workspace's channel, its run-directory lock included, and ``live case`` finds it from the Project."""
        from os_optics_kit.tree import store as tree_store

        with TempDir() as tmp:
            workspace = tmp / "ws"
            tree_store.open_store(workspace, create=True)
            project = _project(workspace / "designs")
            blocker = tmp / "cache-not-writable"
            blocker.write_text("x", encoding="utf-8")
            env = {**self._env(tmp, "ok"), "XDG_CACHE_HOME": str(blocker), "LOCALAPPDATA": str(blocker)}
            with mock.patch("os_optics_kit.live.capture.require_engine"):
                code, out, _err, lines = _live_run([str(project), "--out-dir", str(workspace / "results" / "r1"),
                                                    "--case", "bench"], env)
            self.assertEqual((code, json.loads(out)["status"]), (1, "FAIL"))
            self.assertEqual(_warnings(lines), {"W": {"code": "W"}})  # the stand-in's own warning only
            channel = workspace.resolve() / ".os-optics" / "live"
            self.assertEqual(next(x["live"] for x in lines if "live" in x)["channel"], channel.as_posix())
            self.assertEqual(_read(channel / "designs" / "bench" / "attempts" / "end-1.json")["input_binding"],
                             "exact")
            self.assertEqual(len(list((channel / "run-dirs").glob("*.lock"))), 1)
            if os.name != "nt":
                self.assertEqual(channel.stat().st_mode & 0o777, 0o700)  # never more readable than its owner's
            out_buf = io.StringIO()
            with mock.patch.dict(os.environ, env), mock.patch("sys.stdout", out_buf):
                self.assertEqual(live_tool.main(["case", "list", "--project", str(project)]), 0)
            listing = json.loads(out_buf.getvalue())
            self.assertEqual((listing["channel"], [c["case_key"] for c in listing["cases"]]),
                             (channel.as_posix(), ["bench"]))
            self.assertNotIn("earlier_channel", listing)
            # The cache channel an earlier kit used for this folder is named, so what it published can be read.
            cache = tmp / "cache"
            with mock.patch.dict(os.environ, {**env, "XDG_CACHE_HOME": str(cache), "LOCALAPPDATA": str(cache)}):
                folder_channel(project).mkdir(parents=True)
                out_buf = io.StringIO()
                with mock.patch("sys.stdout", out_buf):
                    self.assertEqual(live_tool.main(["case", "list", "--project", str(project)]), 0)
                self.assertEqual(json.loads(out_buf.getvalue())["earlier_channel"], folder_channel(project).as_posix())

    def test_refused_input_exits_4_before_anything_runs(self):
        with TempDir() as tmp:
            project = _project(tmp)
            cases = [
                ([str(tmp / "missing.json"), "--out-dir", str(tmp / "run")], "INPUT_NOT_FOUND"),
                ([str(project), "--out-dir", str(tmp / "ch" / "run"), "--channel", str(tmp / "ch")], "CHANNEL_IN_RUN"),
                ([str(project), "--out-dir", str(tmp / "run"), "--channel", str(tmp / "run" / "ch")], "CHANNEL_IN_RUN"),
                ([str(project), "--out-dir", str(tmp / "run"), "--stream-id", "Bad/Id"], "CASE_ID_INVALID"),
                ([str(project), "--out-dir", str(tmp / "run"), "--case", "Bad/Id"], "CASE_ID_INVALID"),
                ([str(project), "--out-dir", str(tmp / "run"), "--case", "a", "--stream-id", "b"], "USAGE"),
                ([str(project), "--out-dir", str(tmp / "run"), "--version", "V1"], "VERSION_ID_INVALID"),
                ([str(project), "--out-dir", str(tmp / "run"), "--parent", "../v1"], "VERSION_ID_INVALID"),
                # <id>.project.json is the Project copy of version <id>: no version id ends in .project
                ([str(project), "--out-dir", str(tmp / "run"), "--version", "v1.project"], "VERSION_ID_INVALID"),
                ([str(project), "--out-dir", str(tmp / "run"), "--parent", "v1.project"], "VERSION_ID_INVALID"),
                ([str(project), "--out-dir", str(tmp / "run"), "--root", "--parent", "v1"], "USAGE"),
                ([str(project), "--out-dir", str(tmp / "run"), "--root", "--parent-project", str(project)], "USAGE"),
                ([str(project), "--out-dir", str(tmp / "run"), "--parent-project", str(tmp / "nope.json")],
                 "PARENT_NOT_FOUND"),
                ([str(project), "--out-dir", str(tmp / "run"), "--case-title", " "], "NAME_INVALID"),
            ]
            for argv, code in cases:
                out, err = io.StringIO(), io.StringIO()
                with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
                    status = live_tool.main(["run", *argv])
                self.assertEqual((status, out.getvalue()), (4, ""), code)
                self.assertEqual(json.loads(err.getvalue())["error"]["code"], code)
            self.assertFalse((tmp / "run").exists())
            for argv in ([], ["run"], ["nope"]):
                with mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
                    self.assertEqual(live_tool.main(argv), 4, argv)

    def test_demo_is_reached_lazily(self):
        missing = ModuleNotFoundError("No module named 'os_optics_kit.live.demo'", name="os_optics_kit.live.demo")
        err = io.StringIO()
        with mock.patch("sys.stderr", err), mock.patch("importlib.import_module", side_effect=missing):
            self.assertEqual(live_tool.main(["demo", "--streams", "2"]), 4)
        self.assertEqual(json.loads(err.getvalue())["error"]["code"], "LIVE_DEMO_UNAVAILABLE")
        demo = mock.Mock()
        demo.main.return_value = 0
        with mock.patch("importlib.import_module", return_value=demo):
            self.assertEqual(live_tool.main(["demo", "--streams", "2"]), 0)
        demo.main.assert_called_once_with(["--streams", "2"])

    def test_help(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertEqual(live_tool.main(["--help"]), 0)
        self.assertTrue(out.getvalue().startswith("usage: os-optics-kit live"))

    def test_output_exit_code_and_channel(self):
        with TempDir() as tmp:
            project, channel, run = _project(tmp), tmp / "channel", tmp / "run"
            done = subprocess.run(
                [sys.executable, "-c", RUN_LIVE_TOOL,
                 "run", str(project), "--out-dir", str(run), "--channel", str(channel), "--label", "Bench",
                 "--", "--ray-data", "summary"],
                capture_output=True, text=True, timeout=60, env=self._env(tmp, "ok"))
            # The agent sees the Engine's stdout and exit code and its plain stderr lines, nothing about progress;
            # one "live" line first names the case, version and attempt the run was recorded as.
            self.assertEqual(done.returncode, 1, done.stderr)
            self.assertEqual(json.loads(done.stdout)["extra"], "summary")
            first, rest = done.stderr.split("\n", 1)
            self.assertEqual(rest, 'a plain warning line\n{"warning": {"code": "W"}}\n')
            case_id = default_stream_id(project)  # no --case: the old per-Project-file id
            self.assertEqual(json.loads(first), {"live": {
                "case": case_id, "version": "v1", "number": 1, "parent": None, "parent_basis": "root",
                "attempt": 1, "created": True, "registered_bases": [], "channel": channel.as_posix(), "session": None}})
            self.assertEqual([p.name for p in channel.iterdir()], ["designs"])  # nothing writes streams/ any more
            folder = channel / "designs" / case_id
            case = _read(folder / "case.json")
            self.assertEqual((case["schema"], case["case_id"], case["title"], case["created_by"]),
                             (registry.CASE_SCHEMA, case_id, "bench", None))
            version = _read(folder / "versions" / "v1.json")
            self.assertEqual((version["label"], version["parent"], version["project"]),
                             ("Bench", None, project.resolve().as_posix()))
            self.assertEqual((folder / "versions" / "v1.project.json").read_bytes(), project.read_bytes())
            self.assertEqual(_read(folder / "current.json")["version_id"], "v1")
            attempt = _read(folder / "attempts" / "1.json")
            self.assertEqual((attempt["schema"], attempt["case_id"], attempt["attempt"], attempt["version_id"]),
                             (registry.ATTEMPT_SCHEMA, case_id, 1, "v1"))
            self.assertEqual((attempt["label"], attempt["agent"]), ("Bench", None))
            self.assertEqual(attempt["project"], project.resolve().as_posix())
            self.assertEqual(attempt["document_sha256"], version["document_sha256"])
            self.assertEqual(attempt["run_dir"], run.resolve().as_posix())
            self.assertEqual(attempt["compute_budget"], {"max_paths": 64})
            self.assertEqual(attempt["wavelengths_nm"], [532.0, 632.8])  # distinct, in nm, the tab's colours
            self.assertEqual(attempt["engine_args"], ["--ray-data", "summary"])
            self.assertIsNone(attempt["changes"])
            self.assertNotEqual(attempt["pid"], attempt["wrapper_pid"])  # the Engine child and the live run
            self.assertEqual(attempt["host"], socket.gethostname())
            self.assertEqual(attempt["process_namespace"], registry.process_namespace())
            self.assertIsInstance(attempt["started_t"], float)
            lines = [json.loads(x) for x in (folder / "attempts" / "events-1.jsonl").read_text(
                encoding="utf-8").splitlines()]
            self.assertEqual([x["seq"] for x in lines], [1, 2, 3, 4])
            self.assertEqual([x["rec"]["event"] for x in lines], ["phase_started", "progress", "progress", "progress"])
            end = _read(folder / "attempts" / "end-1.json")
            self.assertEqual((end["exit_code"], end["execution_outcome"], end["events"]), (1, "COMPLETED", 4))
            self.assertEqual((end["case_id"], end["version_id"], end["attempt"]), (case_id, "v1", 1))
            self.assertGreaterEqual(end["finished_t"], attempt["started_t"])
            self.assertEqual(end["run_manifest"], capture.file_identity(run / "manifest.json"))
            # The Engine ran a private copy of the registered bytes beside the Project, gone once it exited; the run
            # directory holds a run of exactly those bytes.
            engine_project = Path(attempt["engine_project"])
            self.assertEqual(engine_project.parent, project.resolve().parent)
            self.assertRegex(engine_project.name, r"^\.project\.live-[0-9a-f]{6}-\d+-[0-9a-f]{8}\.json$")
            self.assertEqual(sorted(p.name for p in project.parent.iterdir()), ["project.json"])
            sha = capture.hashlib.sha256(project.read_bytes()).hexdigest()
            self.assertEqual((end["run_project_sha256"], end["input_binding"]), (sha, "exact"))
            self.assertEqual(registry.case_tree(channel, case_id)["case"]["versions"][0]["attempts"][0]["result"],
                             "recorded")
            beat = _read(folder / "attempts" / "beat-1.json")
            self.assertEqual(beat["wrapper_pid"], attempt["wrapper_pid"])
            self.assertEqual(sorted(p.name for p in (folder / "attempts").iterdir()),
                             ["1.json", "beat-1.json", "end-1.json", "events-1.jsonl"])  # no claim left behind

    def test_seat_and_case_names(self):
        with TempDir() as tmp:
            project, channel = _project(tmp), tmp / "channel"
            env = {**self._env(tmp, "ok"), capture.AGENT_ENV: "worker 7"}
            with mock.patch.dict(os.environ, env), mock.patch("os_optics_kit.live.capture.require_engine"):
                for sid, extra in (("a", {}), ("b", {"agent": " A1 ", "project_name": "Sonnar  f/2.4"}),
                                   ("c", {"agent": "A2", "case_title": "Zoom", "label": "wide end"})):
                    capture.run_stream(project, tmp / f"run-{sid}", channel=channel, stream_id=sid,
                                       stdout=io.StringIO(), stderr=io.StringIO(), **extra)
            docs = {sid: (_read(channel / "designs" / sid / "case.json"),
                          _read(channel / "designs" / sid / "attempts" / "1.json")) for sid in "abc"}
            # The environment names the seat when --agent does not; names are trimmed; no label unless given.
            self.assertEqual((docs["a"][1]["agent"], docs["a"][0]["title"], docs["a"][1]["label"]),
                             ("worker 7", "bench", None))
            self.assertEqual((docs["b"][1]["agent"], docs["b"][0]["title"], docs["b"][0]["created_by"]),
                             ("A1", "Sonnar f/2.4", "A1"))
            self.assertEqual((docs["c"][0]["title"], docs["c"][1]["label"]), ("Zoom", "wide end"))
            for bad in ({"agent": ""}, {"agent": "x" * 49}, {"project_name": "a\tb\x00"}, {"label": " "},
                        {"case_title": "y" * 49}):
                with self.subTest(bad=bad), mock.patch("os_optics_kit.live.capture.require_engine"):
                    with self.assertRaises(capture.LiveRunError) as caught:
                        capture.run_stream(project, tmp / "run-x", channel=channel, case="x", **bad)
                    self.assertEqual(caught.exception.code, "NAME_INVALID")
            self.assertFalse((channel / "designs" / "x").exists())
            # A later run with another title renames the case; one without a title leaves it.
            with mock.patch.dict(os.environ, env), mock.patch("os_optics_kit.live.capture.require_engine"):
                capture.run_stream(project, tmp / "run-c2", channel=channel, case="c", case_title="Zoom II",
                                   stdout=io.StringIO(), stderr=io.StringIO())
                capture.run_stream(project, tmp / "run-c3", channel=channel, case="c",
                                   stdout=io.StringIO(), stderr=io.StringIO())
            self.assertEqual(_read(channel / "designs" / "c" / "case.json")["title"], "Zoom II")
            # Defaults are made to fit, never refused: a long folder name, an odd character, a blank seat variable.
            long_dir = tmp / ("lens-" + "x" * 60)
            long_dir.mkdir()
            shutil.copy(project, long_dir / "project.json")
            with mock.patch.dict(os.environ, {**env, capture.AGENT_ENV: "  "}), \
                    mock.patch("os_optics_kit.live.capture.require_engine"):
                capture.run_stream(long_dir / "project.json", tmp / "run-long", channel=channel, case="long",
                                   stdout=io.StringIO(), stderr=io.StringIO())
            self.assertIsNone(_read(channel / "designs" / "long" / "attempts" / "1.json")["agent"])
            title = _read(channel / "designs" / "long" / "case.json")["title"]
            self.assertEqual(len(title), capture.NAME_MAX)
            self.assertTrue(title.startswith("lens-xxx") and title.endswith("…"))
            self.assertEqual(capture.fitted_name("a‍b\tc"), "a b c")
            self.assertEqual(capture.fitted_name("\x00"), "Project")

    def test_run_stream_in_process(self):
        with TempDir() as tmp:
            project, channel = _project(tmp), tmp / "channel"
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, self._env(tmp, "ok")), \
                    mock.patch("os_optics_kit.live.capture.require_engine"):
                code = capture.run_stream(project, tmp / "run", channel=channel, case="bench", stdout=out,
                                          stderr=err)
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out.getvalue())["status"], "FAIL")
            self.assertTrue((channel / "designs" / "bench" / "attempts" / "end-1.json").is_file())

    def test_a_claimed_attempt_beats_and_ends_when_its_events_file_fails(self):
        """The attempt was claimed but its events file cannot be opened: the live line names the attempt, and it
        beats (so it is not judged lost while the run goes on) and ends like any other."""
        real_open = open

        def refuse_events(file, *args, **kwargs):
            if Path(file).name.startswith("events-"):
                raise OSError(24, "Too many open files")
            return real_open(file, *args, **kwargs)

        with TempDir() as tmp:
            project, channel = _project(tmp), tmp / "channel"
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, self._env(tmp, "ok")), \
                    mock.patch("os_optics_kit.live.capture.require_engine"), \
                    mock.patch("os_optics_kit.live.registry.open", side_effect=refuse_events, create=True):
                code = capture.run_stream(project, tmp / "run", channel=channel, case="bench", stdout=out,
                                          stderr=err)
            self.assertEqual(code, 1)
            lines = [json.loads(line) for line in err.getvalue().splitlines() if line.startswith("{")]
            self.assertEqual(lines[0]["warning"]["code"], "LIVE_CHANNEL_UNWRITABLE")
            self.assertEqual(next(x["live"] for x in lines if "live" in x)["attempt"], 1)
            attempts = channel / "designs" / "bench" / "attempts"
            self.assertEqual(sorted(p.name for p in attempts.iterdir()), ["1.json", "beat-1.json", "end-1.json"])
            self.assertEqual(_read(attempts / "end-1.json")["events"], 0)

    def test_the_channel_never_fails_the_run(self):
        with TempDir() as tmp:
            project = _project(tmp)
            blocker = tmp / "file"
            blocker.write_text("x", encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, self._env(tmp, "ok")), \
                    mock.patch("os_optics_kit.live.capture.require_engine"):
                code = capture.run_stream(project, tmp / "run", channel=blocker / "channel", case="bench",
                                          stdout=out, stderr=err)
            # The Engine ran and its answer is the agent's; the channel only warned.
            self.assertEqual((code, json.loads(out.getvalue())["status"]), (1, "FAIL"))
            warning = json.loads(err.getvalue().splitlines()[0])["warning"]
            self.assertEqual(warning["code"], "LIVE_CHANNEL_UNWRITABLE")
            self.assertNotIn('"live"', err.getvalue())
            # A writer that cannot claim an attempt (or write a value JSON cannot hold) never raises either.
            writer = registry.AttemptWriter(blocker / "channel", "s", "v1")
            self.assertIsNone(writer.begin({}))
            self.assertIsNotNone(writer.error)
            writer.event({"done": 1})
            self.assertFalse(writer.beat())
            writer.end(exit_code=0, run_dir="/r", execution_outcome=None)
            odd = registry.AttemptWriter(tmp / "channel", "s", "v1")
            self.assertIsNone(odd.begin({"compute_budget": object()}))
            self.assertFalse(odd.active)

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def _stopped(self, signum: int, tool: str = RUN_LIVE_TOOL) -> tuple[subprocess.Popen, str, dict]:
        with TempDir() as tmp:
            project, channel = _project(tmp), tmp / "channel"
            proc = subprocess.Popen(
                [sys.executable, "-c", tool,
                 "run", str(project), "--out-dir", str(tmp / "run"), "--channel", str(channel), "--case", "s"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self._env(tmp, "wait"))
            events = channel / "designs" / "s" / "attempts" / "events-1.jsonl"
            try:
                deadline = time.monotonic() + 30
                while not (events.is_file() and events.read_text(encoding="utf-8").count("\n") >= 2):
                    self.assertLess(time.monotonic(), deadline, "the run never reached its wait")
                    time.sleep(0.05)
                proc.send_signal(signum)
                out, _err = proc.communicate(timeout=30)
            finally:
                if proc.poll() is None:  # a failed wait: stop the run (and its Engine) as Ctrl-C would
                    proc.send_signal(signal.SIGINT)
                    try:
                        proc.communicate(timeout=30)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.communicate()
            end = _read(channel / "designs" / "s" / "attempts" / "end-1.json")
            self.assertEqual([p.name for p in project.parent.iterdir()], [project.name])  # its private copy is gone
            return proc, out, end

    def test_ctrl_c_cancels_the_run_as_it_cancels_a_plain_run(self):
        proc, out, end = self._stopped(signal.SIGINT)
        self.assertEqual(proc.returncode, 130)
        self.assertEqual(json.loads(out)["status"], "CANCELLED")
        self.assertEqual((end["exit_code"], end["execution_outcome"], end["run_manifest"]), (130, "CANCELLED", None))
        self.assertEqual(registry.attempt_status(None, end, None, now=time.time())["status"], "cancelled")

    def test_sigterm_ends_the_run_as_it_ends_a_plain_run(self):
        # The signal is passed on unchanged: a run started in the background (SIGINT ignored) still stops.
        proc, out, end = self._stopped(signal.SIGTERM)
        self.assertEqual((proc.returncode, out), (128 + signal.SIGTERM, ""))
        self.assertEqual((end["exit_code"], end["execution_outcome"]), (128 + signal.SIGTERM, None))

    @unittest.skipIf(os.name == "nt", "POSIX signals (SIGUSR1 plays Ctrl-Break)")
    def test_ctrl_break_ends_the_attempt_and_leaves_nothing_behind(self):
        """Windows' Ctrl-Break, played by a signal a POSIX system can send."""
        played = "import signal\nsignal.SIGBREAK = signal.SIGUSR1\n" + RUN_LIVE_TOOL
        proc, _out, end = self._stopped(signal.SIGUSR1, played)
        self.assertEqual((proc.returncode, end["exit_code"]), (128 + signal.SIGUSR1,) * 2)

    def test_an_engine_windows_ended_for_ctrl_break_is_a_cancelled_run(self):
        self.assertEqual(capture._exit_code(0xC000013A), 130)  # STATUS_CONTROL_C_EXIT, no exit code sys.exit takes



def _live_run(argv: list[str], env: dict) -> tuple[int, str, str, list[dict]]:
    """``live_tool.main(["run", *argv])`` in this process: exit code, stdout, stderr and its JSON stderr lines."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, env), mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
        code = live_tool.main(["run", *argv])
    lines = [json.loads(x) for x in err.getvalue().splitlines() if x.startswith("{")]
    return code, out.getvalue(), err.getvalue(), lines


def _warnings(lines: list[dict]) -> dict:
    return {line["warning"]["code"]: line["warning"] for line in lines if "warning" in line}


def _engine_env(tmp: Path) -> dict:
    """This process's environment for a real Engine child, with the test's own per-user lock folder."""
    env = {key: value for key, value in os.environ.items() if key != CHANNEL_ENV}
    env["XDG_CACHE_HOME"] = env["LOCALAPPDATA"] = str(tmp / "user-cache")
    return env


@requires_engine
class PinnedInputTests(unittest.TestCase):
    """The Engine runs the bytes ``live run`` registered (a private copy beside the Project), and the end record
    says whether the run directory holds a run of them. With the real Engine."""

    SOURCE = ROOT / "cases" / "ideal-lens-focus" / "project.json"

    def _projects(self, tmp: Path) -> tuple[Path, bytes, bytes]:
        """``projects/project.json`` (532 nm, the case's bytes) and the bytes of the same design at 633 nm, written
        as the Engine writes a Project (so a run of them holds exactly these bytes)."""
        original = self.SOURCE.read_bytes()
        document = json.loads(original)
        self.assertEqual((json.dumps(document, indent=2, sort_keys=True) + "\n").encode(), original)
        document["components"][0]["source_model"]["wavelength_nm"] = 633.0
        other = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode()
        folder = tmp / "projects"
        folder.mkdir()
        (folder / "project.json").write_bytes(original)
        return folder / "project.json", original, other

    @staticmethod
    def _rewriting(project: Path, data: bytes):
        """Popen as capture uses it, rewriting the original Project file just before the real child starts."""
        real_popen = subprocess.Popen

        def popen(*args, **kwargs):
            project.write_bytes(data)
            return real_popen(*args, **kwargs)

        return mock.patch("os_optics_kit.live.capture.subprocess.Popen", side_effect=popen)

    def test_an_edit_before_the_engine_starts_does_not_reach_the_run(self):
        with TempDir() as tmp:
            project, original, other = self._projects(tmp)
            channel, run = tmp / "channel", tmp / "run"
            with self._rewriting(project, other):
                code, _out, _err, lines = _live_run([str(project), "--out-dir", str(run), "--channel", str(channel),
                                                     "--case", "c"], _engine_env(tmp))
            self.assertEqual(code, 0)
            self.assertEqual(project.read_bytes(), other)  # the file did change before the child started
            folder = channel / "designs" / "c"
            self.assertEqual((run / "project.json").read_bytes(), (folder / "versions" / "v1.project.json").read_bytes())
            self.assertEqual((run / "project.json").read_bytes(), original)  # 532 nm: the registered design
            end = _read(folder / "attempts" / "end-1.json")
            self.assertEqual((end["input_binding"], end["run_project_sha256"]),
                             ("exact", hashlib.sha256(original).hexdigest()))
            self.assertNotIn("LIVE_INPUT_CHANGED", _warnings(lines))
            attempt = registry.case_tree(channel, "c")["case"]["versions"][0]["attempts"][0]
            self.assertEqual(attempt["result"], "recorded")
            engine_project = Path(_read(folder / "attempts" / "1.json")["engine_project"])
            self.assertEqual(engine_project.parent, project.resolve().parent)
            self.assertTrue(engine_project.name.startswith(".project.live-"))
            self.assertEqual(sorted(p.name for p in project.parent.iterdir()), ["project.json"])  # copy removed

    def test_without_a_private_copy_the_change_is_detected(self):
        with TempDir() as tmp:
            project, original, other = self._projects(tmp)
            channel, run = tmp / "channel", tmp / "run"
            unwritable = mock.patch("os_optics_kit.live.capture._private_copy",
                                    side_effect=OSError(30, "Read-only file system"))
            with self._rewriting(project, other), unwritable:
                code, _out, _err, lines = _live_run([str(project), "--out-dir", str(run), "--channel", str(channel),
                                                     "--case", "c"], _engine_env(tmp))
            self.assertEqual(code, 0)  # the Engine's own exit code
            warnings = _warnings(lines)
            self.assertEqual(warnings["LIVE_INPUT_UNPINNED"]["project"], project.resolve().as_posix())
            folder = channel / "designs" / "c"
            end = _read(folder / "attempts" / "end-1.json")
            sha_other = hashlib.sha256(other).hexdigest()
            self.assertEqual((end["input_binding"], end["run_project_sha256"]), ("changed", sha_other))
            changed = warnings["LIVE_INPUT_CHANGED"]
            self.assertEqual((changed["case_id"], changed["version"], changed["attempt"], changed["project_sha256"],
                              changed["run_project_sha256"]),
                             ("c", "v1", 1, hashlib.sha256(original).hexdigest(), sha_other))
            self.assertEqual(_read(folder / "attempts" / "1.json")["engine_project"], project.resolve().as_posix())
            attempt = registry.case_tree(channel, "c")["case"]["versions"][0]["attempts"][0]
            self.assertEqual(attempt["result"], "other-input")

    def test_a_project_not_in_the_engines_form_is_bound_exactly(self):
        """``edit`` and hand-written Projects are not the Engine's canonical form, which the Engine writes into
        RUN/project.json: the binding compares the Engine's reading of the registered bytes, not raw bytes."""
        with TempDir() as tmp:
            project, original, _other = self._projects(tmp)
            document = json.loads(original)
            document["components"][0]["source_model"]["wavelength_nm"] = 532  # an integer, written as edit writes
            project.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
            channel, run = tmp / "channel", tmp / "run"
            code, _out, _err, lines = _live_run([str(project), "--out-dir", str(run), "--channel", str(channel),
                                                 "--case", "c"], _engine_env(tmp))
            self.assertEqual(code, 0)
            end = _read(channel / "designs" / "c" / "attempts" / "end-1.json")
            run_bytes = (run / "project.json").read_bytes()
            self.assertNotEqual(run_bytes, project.read_bytes())
            self.assertEqual((end["input_binding"], end["run_project_sha256"]),
                             ("exact", hashlib.sha256(run_bytes).hexdigest()))
            self.assertEqual(registry.manifest_project_sha256(run / "manifest.json"), end["run_project_sha256"])
            self.assertEqual(_warnings(lines), {})
            attempt = registry.case_tree(channel, "c")["case"]["versions"][0]["attempts"][0]
            self.assertEqual(attempt["result"], "recorded")

    def test_pattern_files_resolve_beside_the_project(self):
        """A FILE modulator pattern is read from the Project's folder: the private copy sits there, so ``live run``
        runs exactly what ``os-optics project run`` runs."""
        import numpy as np  # an Engine dependency

        with TempDir() as tmp:
            folder = tmp / "dmd"
            folder.mkdir()
            source = (ROOT / "cases" / "dmd-diffraction-orders" / "project.json").read_text(encoding="utf-8")
            (pattern,) = [c["modulator_pattern"] for c in json.loads(source)["components"]
                          if c.get("modulator_pattern")]
            self.assertEqual((pattern["kind"], pattern["file_name"]), ("FILE", "dmd-stripes.npy"))
            # The case's pattern written with NumPy alone (no kit pattern code, no Engine helper): 8-mirror stripes
            # on its 1920 x 1080 mirrors. The Project binds the SHA-256 of the file as written here.
            stripes = (np.mod(np.arange(1920) / 8, 1.0) < 0.5).astype(np.uint8)
            np.save(folder / "dmd-stripes.npy", np.broadcast_to(stripes, (1080, 1920)).copy())
            digest = hashlib.sha256((folder / "dmd-stripes.npy").read_bytes()).hexdigest()
            (folder / "project.json").write_text(source.replace(pattern["sha256"], digest), encoding="utf-8")
            plain = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(folder / "project.json"),
                                    "--out-dir", str(tmp / "plain")], capture_output=True, timeout=300,
                                   env=_engine_env(tmp))
            self.assertEqual(plain.returncode, 0, plain.stderr)
            code, out, _err, _lines = _live_run([str(folder / "project.json"), "--out-dir", str(tmp / "live"),
                                                 "--channel", str(tmp / "channel"), "--case", "dmd"], _engine_env(tmp))
            self.assertEqual(code, 0)

            def files(run: Path) -> dict:
                return {f["name"]: f["sha256"] for f in _read(run / "manifest.json")["files"]}

            self.assertIn("dmd-stripes.npy", files(tmp / "live"))
            self.assertEqual(files(tmp / "live"), files(tmp / "plain"))
            self.assertEqual(json.loads(out)["project_hash"], json.loads(plain.stdout)["project_hash"])
            attempt = _read(tmp / "channel" / "designs" / "dmd" / "attempts" / "1.json")
            self.assertEqual(Path(attempt["engine_project"]).parent, folder.resolve())
            self.assertEqual(_read(tmp / "channel" / "designs" / "dmd" / "attempts" / "end-1.json")["input_binding"],
                             "exact")
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["dmd-stripes.npy", "project.json"])

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "an unreadable file needs POSIX permissions and a user other than root")
    def test_a_refusal_names_the_project_not_the_copy(self):
        """The Engine cannot read what it was given and says so with the path: the agent reads its own path."""
        with TempDir() as tmp:
            project, _original, _other = self._projects(tmp)
            real_copy = capture._private_copy

            def unreadable_copy(given, data):
                copy = real_copy(given, data)
                os.chmod(copy, 0)
                return copy

            with mock.patch("os_optics_kit.live.capture._private_copy", side_effect=unreadable_copy):
                code, out, err, _lines = _live_run([str(project), "--out-dir", str(tmp / "run"),
                                                    "--channel", str(tmp / "channel"), "--case", "c"],
                                                   _engine_env(tmp))
            self.assertEqual(code, 64, err)
            self.assertIn(f"cannot read the project: [Errno 13] Permission denied: '{project}'", err)
            self.assertNotIn(".live-", out + err)
            self.assertEqual(sorted(p.name for p in project.parent.iterdir()), ["project.json"])


class PrivateCopySweepTests(unittest.TestCase):
    def test_a_copy_a_killed_run_left_is_removed_by_the_next_run_beside_it(self):
        """Only this host's copies of a process that is gone, older than STALE_COPY_S: a running run's copy, a fresh
        one, another host's or another Project's stay."""
        with TempDir() as tmp:
            gone = subprocess.Popen([sys.executable, "-c", "pass"])
            gone.wait()
            tag = capture._host_tag()
            old = time.time() - capture.STALE_COPY_S - 60
            files = {
                "stale": f".p.live-{tag}-{gone.pid}-00000000.json",
                "running": f".p.live-{tag}-{os.getpid()}-00000001.json",
                "fresh": f".p.live-{tag}-{gone.pid}-00000002.json",
                "other-host": f".p.live-{'0' * 6 if tag != '0' * 6 else '1' * 6}-{gone.pid}-00000003.json",
                "other-project": f".q.live-{tag}-{gone.pid}-00000004.json",
            }
            for key, name in files.items():
                (tmp / name).write_text("{}", encoding="utf-8")
                if key != "fresh":
                    os.utime(tmp / name, (old, old))
            copy = capture._private_copy(str(tmp / "p.json"), b"{}")
            try:
                left = {key for key, name in files.items() if (tmp / name).exists()}
                self.assertEqual(left, {"running", "fresh", "other-host", "other-project"})
                self.assertRegex(Path(copy).name, rf"^\.p\.live-{tag}-{os.getpid()}-[0-9a-f]{{8}}\.json$")
            finally:
                os.remove(copy)


class PathMapTests(unittest.TestCase):
    def test_the_engines_output_names_the_project_as_given(self):
        """Every form of the private copy's path the Engine prints (as given, absolute, JSON-escaped, raw) reads as
        the Project's path; the stand-in Engine echoes the path it was given."""
        with TempDir() as tmp:
            folder = tmp / "bench"
            folder.mkdir()
            project = folder / "lentille-é.json"
            project.write_text(json.dumps({"schema": "opensci.project"}), encoding="utf-8")
            given = os.path.join("bench", project.name)
            done = subprocess.run(
                [sys.executable, "-c", RUN_LIVE_TOOL, "run", given, "--out-dir", "run", "--channel", "channel",
                 "--case", "c"], capture_output=True, timeout=60, cwd=tmp,
                env={**fake_env(tmp, "echo"), "PYTHONIOENCODING": "utf-8"})  # else the locale's codec writes the é
            self.assertEqual(done.returncode, 64)
            stdout, stderr = done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
            self.assertNotIn(".live-", stdout + stderr)
            self.assertNotIn(".live-", json.dumps(stdout))
            first, second = (json.loads(line) for line in stdout.splitlines())
            self.assertEqual((first["given"], first["absolute"]), (given, str(tmp / given)))
            self.assertIn("\\u00e9", stdout.splitlines()[0])  # the JSON-escaped form was mapped too
            self.assertEqual(second["raw"], str(tmp / given))
            self.assertIn(f"error: cannot read the project: {given!r}", stderr)
            attempt = _read(tmp / "channel" / "designs" / "c" / "attempts" / "1.json")
            self.assertRegex(Path(attempt["engine_project"]).name, r"^\.lentille-é\.live-[0-9a-f]{6}-\d+-[0-9a-f]{8}\.json$")
            self.assertEqual(sorted(p.name for p in folder.iterdir()), [project.name])

    def test_the_engines_summary_shows_names_where_the_stream_can(self):
        """The Engine escapes them; the numbers, the order and the layout of its summary stay as it printed them."""
        for encoding, readable in (("utf-8", True), ("gbk", False)):
            with self.subTest(encoding=encoding), TempDir() as tmp:
                done = subprocess.run(
                    [sys.executable, "-c", RUN_LIVE_TOOL, "run", str(_project(tmp)), "--out-dir", "run", "--channel",
                     "channel", "--", "镜头"], capture_output=True, timeout=60, cwd=tmp,
                    env={**fake_env(tmp, "ok"), "PYTHONIOENCODING": encoding})
                self.assertEqual(done.returncode, 1, done.stderr)
                summary = {"status": "FAIL", "execution": {"outcome": "COMPLETED"}, "extra": "镜头"}
                self.assertEqual(done.stdout.decode(encoding).replace("\r\n", "\n"),
                                 json.dumps(summary, indent=1, ensure_ascii=not readable) + "\n")

    def test_the_engines_output_in_another_code_page_names_the_project_as_given(self):
        """The Engine writes in the locale's code page (a Chinese Windows: GBK), not in the file system's encoding,
        and escapes on stderr what that page does not hold."""
        for encoding, name in (("gbk", "透镜.json"), ("ascii:backslashreplace", "é透镜.json"),
                               ("latin-1:replace", "é透镜.json")):
            with self.subTest(encoding=encoding), TempDir() as tmp:
                (tmp / name).write_text(json.dumps({"schema": "opensci.project"}), encoding="utf-8")
                done = subprocess.run(
                    [sys.executable, "-c", RUN_LIVE_TOOL, "run", name, "--out-dir", "run", "--channel", "channel",
                     "--case", "c"], capture_output=True, timeout=60, cwd=tmp,
                    env={**fake_env(tmp, "echo"), "PYTHONIOENCODING": encoding})
                self.assertEqual(done.returncode, 64)
                self.assertNotIn(b".live-", done.stdout + done.stderr)
                codec, _, errors = encoding.partition(":")
                self.assertIn(b"error: cannot read the project: '" + name.encode(codec, "backslashreplace") + b"'",
                              done.stderr)
                self.assertIn(b"/" + name.encode(codec, errors or "strict") + b'"}',
                              done.stdout.replace(b"\\\\", b"/"))

    def test_the_code_page_of_the_locale_is_mapped(self):
        with mock.patch.dict(os.environ), mock.patch("locale.getencoding", return_value="cp936"):
            os.environ.pop("PYTHONIOENCODING", None)
            pairs = capture._path_map(".透镜.live-0123456789ab.json", "透镜.json")
        self.assertEqual(capture._mapped("x .透镜.live-0123456789ab.json".encode("gbk"), pairs),
                         "x 透镜.json".encode("gbk"))

    def test_mapping_pairs(self):
        pairs = capture._path_map(os.path.join("d", ".a b.live-0123456789ab.json"), os.path.join("d", "a b.json"))
        self.assertEqual(capture._mapped(b'x "d/.a b.live-0123456789ab.json" y', pairs), b'x "d/a b.json" y')
        pairs = capture._path_map(".q\"é.live-0123456789ab.json", "q\"é.json")
        text = json.dumps({"p": "/x/.q\"é.live-0123456789ab.json"}).encode()
        self.assertEqual(json.loads(capture._mapped(text, pairs)), {"p": "/x/q\"é.json"})


class RunDirLockTests(unittest.TestCase):
    """One live run at a time writes a run directory: another is refused (RUN_DIR_BUSY) before it writes anything;
    one after another is fine, and the later result replaces the earlier."""

    def test_a_busy_run_directory_is_refused_and_free_again_afterwards(self):
        with TempDir() as tmp:
            project, channel, run = _project(tmp), tmp / "channel", tmp / "run"
            other = _project(tmp, "other.json")
            other.write_text(json.dumps({"schema": "opensci.project", "components": []}), encoding="utf-8")
            # The first run's stand-in Engine holds until the release file exists (no signal, so on Windows too);
            # it gives up by itself after 120 s should the test never write it.
            release = tmp / "release-first"
            first = subprocess.Popen(
                [sys.executable, "-c", RUN_LIVE_TOOL, "run", str(project), "--out-dir", str(run), "--channel",
                 str(channel), "--case", "s"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                env={**fake_env(tmp, "hold"), "FAKE_ENGINE_RELEASE": str(release)})
            events = channel / "designs" / "s" / "attempts" / "events-1.jsonl"
            try:
                deadline = time.monotonic() + 30
                while not (events.is_file() and events.read_text(encoding="utf-8").count("\n") >= 2):
                    self.assertLess(time.monotonic(), deadline, "the first run never reached its wait")
                    time.sleep(0.05)
                before = sorted(p.relative_to(channel).as_posix() for p in channel.rglob("*"))
                with mock.patch("os_optics_kit.live.capture.require_engine"):
                    for argv in ([str(other), "--case", "s"], [str(other), "--case", "t"],
                                 [str(project), "--case", "s"]):
                        code, out, err, _lines = _live_run([*argv, "--out-dir", str(run), "--channel", str(channel)],
                                                           fake_env(tmp, "ok"))
                        self.assertEqual((code, out), (4, ""), argv)
                        error = json.loads(err)["error"]
                        self.assertEqual((error["code"], error["out_dir"]), ("RUN_DIR_BUSY", run.resolve().as_posix()))
                        self.assertIn("give another --out-dir", error["message"])
                # nothing was written: no version, no case, no attempt, no run
                self.assertEqual(sorted(p.relative_to(channel).as_posix() for p in channel.rglob("*")), before)
                self.assertFalse(run.exists())
            finally:
                release.write_text("go", encoding="utf-8")  # first, so the Engine ends even if the wrapper is killed
                try:
                    first.communicate(timeout=60)
                except subprocess.TimeoutExpired:
                    first.kill()
                    first.communicate()
            self.assertEqual(first.returncode, 130)
            end = _read(channel / "designs" / "s" / "attempts" / "end-1.json")
            self.assertEqual((end["exit_code"], end["execution_outcome"], end["run_manifest"]), (130, "CANCELLED", None))
            # free again: one run after another into the same directory; the later result replaces the earlier
            with mock.patch("os_optics_kit.live.capture.require_engine"):
                for argv in ([str(project), "--case", "s"], [str(other), "--case", "s"]):
                    code, _out, _err, _lines = _live_run([*argv, "--out-dir", str(run), "--channel", str(channel)],
                                                         fake_env(tmp, "ok"))
                    self.assertEqual(code, 1)
            results = {(a["version_id"], a["attempt"]): a["result"] for v in
                       registry.case_tree(channel, "s")["case"]["versions"] for a in v["attempts"]}
            self.assertEqual(results, {("v1", 1): "none", ("v1", 2): "replaced", ("v2", 3): "recorded"})

    def test_a_lock_that_cannot_be_taken_never_stops_the_run(self):
        with TempDir() as tmp:
            project = _project(tmp)
            blocker = tmp / "not-a-folder"
            blocker.write_text("x", encoding="utf-8")
            env = {**fake_env(tmp, "ok"), "XDG_CACHE_HOME": str(blocker), "LOCALAPPDATA": str(blocker)}
            with mock.patch("os_optics_kit.live.capture.require_engine"):
                code, out, _err, lines = _live_run([str(project), "--out-dir", str(tmp / "run"),
                                                    "--channel", str(tmp / "channel"), "--case", "s"], env)
            self.assertEqual((code, json.loads(out)["status"]), (1, "FAIL"))
            self.assertEqual(_warnings(lines), {"W": {"code": "W"}})  # the stand-in's own warning line only
            self.assertEqual(_read(tmp / "channel" / "designs" / "s" / "attempts" / "end-1.json")["input_binding"],
                             "exact")

    def test_the_lock_is_per_folder(self):
        with TempDir() as tmp, mock.patch.dict(os.environ, fake_env(tmp, "ok")):
            first = capture._run_dir_lock(tmp / "a")
            try:
                self.assertTrue(first)
                second = capture._run_dir_lock(tmp / "b")  # another folder: its own lock
                capture._release(second)
                with self.assertRaises(capture.LiveRunError) as caught:
                    capture._run_dir_lock(tmp / "a")
                self.assertEqual(caught.exception.code, "RUN_DIR_BUSY")
                self.assertTrue((channels_root().parent / "run-dirs").is_dir())
            finally:
                capture._release(first)
            capture._release(capture._run_dir_lock(tmp / "a"))  # released: free again

    @unittest.skipIf(os.name == "nt", "a child inherits the lock only on POSIX")
    def test_the_engine_a_killed_live_run_leaves_behind_keeps_the_directory_busy(self):
        """kit#148: SIGKILL ends the wrapper, not the Engine that is still writing the run directory."""
        with TempDir() as tmp, mock.patch.dict(os.environ, fake_env(tmp, "hold")):
            project, channel, run = _project(tmp), tmp / "channel", (tmp / "run").resolve()
            release = tmp / "release"
            wrapper = subprocess.Popen(
                [sys.executable, "-c", RUN_LIVE_TOOL, "run", str(project), "--out-dir", str(run), "--channel",
                 str(channel), "--case", "s"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={**os.environ, "FAKE_ENGINE_RELEASE": str(release)})
            events = channel / "designs" / "s" / "attempts" / "events-1.jsonl"
            try:
                deadline = time.monotonic() + 30
                while not (events.is_file() and events.read_text(encoding="utf-8").count("\n") >= 2):
                    self.assertLess(time.monotonic(), deadline, "the run never reached its wait")
                    time.sleep(0.05)
                wrapper.kill()
                wrapper.wait(timeout=30)
                with self.assertRaises(capture.LiveRunError) as caught:
                    capture._run_dir_lock(run)
                self.assertEqual(caught.exception.code, "RUN_DIR_BUSY")
            finally:
                release.write_text("go", encoding="utf-8")
                wrapper.kill()
                wrapper.wait(timeout=30)
            deadline = time.monotonic() + 30
            while True:  # free once that Engine has ended
                try:
                    capture._release(capture._run_dir_lock(run))
                    break
                except capture.LiveRunError:
                    self.assertLess(time.monotonic(), deadline, "the directory stayed busy after the Engine ended")
                    time.sleep(0.05)

    @unittest.skipUnless(os.name == "nt", "the Engine's job object is Windows'")
    def test_the_engine_ends_with_a_killed_live_run_on_windows(self):
        """kit#148: TerminateProcess ends the wrapper, and the job it put its Engine in ends the Engine (and the
        interpreter a venv's python.exe launcher started for it); the directory is then free, with nothing left
        writing it. Without the job (the control) the Engine outlives its wrapper."""
        for bound in (True, False):
            with self.subTest(job=bound):
                self._kill_wrapper_on_windows(bound)

    def _kill_wrapper_on_windows(self, bound: bool) -> None:
        from os_optics_kit.study.store import process_state

        with TempDir() as tmp, mock.patch.dict(os.environ, fake_env(tmp, "hold")):
            project, channel, run = _project(tmp), tmp / "channel", (tmp / "run").resolve()
            release, engine_pid, wrapper_pid = tmp / "release", tmp / "engine.pid", tmp / "wrapper.pid"
            # the wrapper's own interpreter is the one ended (a venv's python.exe launcher holds its child in a job of
            # its own, which would end the whole tree, fix or not)
            code = ("import os, sys\nmark = sys.argv.pop(1)\nopen(mark + '.tmp', 'w').write(str(os.getpid()))\n"
                    "os.replace(mark + '.tmp', mark)\n"
                    + ("" if bound else "from unittest import mock\nfrom os_optics_kit import _winjob\n"
                       "mock.patch.object(_winjob, 'kill_with_this_process', return_value=None).start()\n")
                    + RUN_LIVE_TOOL)
            wrapper = subprocess.Popen(
                [sys.executable, "-c", code, str(wrapper_pid), "run", str(project), "--out-dir", str(run),
                 "--channel", str(channel), "--case", "s"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={**os.environ, "FAKE_ENGINE_RELEASE": str(release), "FAKE_ENGINE_PID_FILE": str(engine_pid)})
            engine = None
            try:
                deadline = time.monotonic() + 60
                while not (engine_pid.is_file() and wrapper_pid.is_file()):
                    self.assertLess(time.monotonic(), deadline, "the run never reached its wait")
                    self.assertIsNone(wrapper.poll(), "the wrapper ended before its Engine waited")
                    time.sleep(0.05)
                engine = int(engine_pid.read_text(encoding="utf-8"))
                self.assertTrue(process_state(engine)[0])
                os.kill(int(wrapper_pid.read_text(encoding="utf-8")), signal.SIGTERM)  # TerminateProcess
                wrapper.wait(timeout=30)
                deadline = time.monotonic() + 15
                while process_state(engine)[0] and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual(not process_state(engine)[0], bound,
                                 "the Engine outlived its killed wrapper" if bound else "the control Engine ended")
                if bound:
                    capture._release(capture._run_dir_lock(run))  # free, and nothing is writing it
            finally:
                release.write_text("go", encoding="utf-8")  # a surviving Engine ends by itself
                if wrapper.poll() is None:
                    wrapper.kill()
                    wrapper.wait(timeout=30)
                deadline = time.monotonic() + 30
                while engine is not None and process_state(engine)[0] and time.monotonic() < deadline:
                    time.sleep(0.05)

    def test_one_folder_has_one_lock_whatever_the_case_of_its_path(self):
        """kit#148: also where the file system ignores case but is not Windows (macOS by default), and also before the
        run directory exists."""
        with TempDir() as tmp, mock.patch.dict(os.environ, fake_env(tmp, "ok")):
            if capture._ignores_case(tmp / "bench" / "R1"):
                patched = contextlib.nullcontext()
            else:  # a stand-in: every existing folder is found by its name in the other case
                patched = mock.patch.object(capture.os.path, "samefile", return_value=True)
                other = capture._run_dir_lock(tmp / "bench" / "R1")
                capture._release(capture._run_dir_lock(tmp / "bench" / "r1"))  # two folders here, two locks
                capture._release(other)
            with patched:
                first = capture._run_dir_lock(tmp / "bench" / "R1")
                try:
                    with self.assertRaises(capture.LiveRunError) as caught:
                        capture._run_dir_lock(tmp / "bench" / "r1")
                    self.assertEqual(caught.exception.code, "RUN_DIR_BUSY")
                finally:
                    capture._release(first)

    def test_run_directory_case_aliases_on_a_case_insensitive_volume(self):
        """Use the actual volume's case rule independently of the Kit's detection (kit#148)."""
        def assert_busy(path):
            with self.assertRaises(capture.LiveRunError) as caught:
                capture._release(capture._run_dir_lock(path.resolve()))
            self.assertEqual(caught.exception.code, "RUN_DIR_BUSY")

        with TempDir() as tmp, mock.patch.dict(os.environ, fake_env(tmp, "ok")):
            (tmp / "Bench").mkdir()
            if not (tmp / "bench").is_dir():
                self.skipTest("the temporary directory is on a case-sensitive volume")
            run, alias = tmp / "Bench" / "R1", tmp / "bench" / "r1"
            first = capture._run_dir_lock(run.resolve())
            try:
                self.assertTrue(first)
                assert_busy(alias)
                self.assertFalse(run.exists())
                run.mkdir()  # the Engine creates its output while the lock is held
                self.assertTrue(run.samefile(alias))
                assert_busy(alias)
            finally:
                capture._release(first)
            second = capture._run_dir_lock(alias.resolve())  # an existing folder at acquisition
            try:
                self.assertTrue(second)
                assert_busy(run)
            finally:
                capture._release(second)

    def test_the_lock_holds_across_a_workspace_created_between_two_runs(self):
        """A run that began before the first ``node commit`` created a workspace around its folder still makes a later
        run of the same directory RUN_DIR_BUSY, and a run that may write only its workspace (the cache unwritable, as
        in an agent's sandboxed shell) still meets a run that may write both."""
        from os_optics_kit.tree import store as tree_store

        with TempDir() as tmp, mock.patch.dict(os.environ, fake_env(tmp, "ok")):
            run_dir = (tmp / "bench" / "r0").resolve()
            first = capture._run_dir_lock(run_dir)
            try:
                self.assertTrue(first)
                tree_store.open_store(tmp / "bench", create=True)
                with self.assertRaises(capture.LiveRunError) as caught:
                    capture._run_dir_lock(run_dir)
                self.assertEqual(caught.exception.code, "RUN_DIR_BUSY")
            finally:
                capture._release(first)
            blocker = tmp / "cache-not-writable"
            blocker.write_text("x", encoding="utf-8")
            second = capture._run_dir_lock(run_dir)
            try:
                self.assertEqual(len(second), 2)  # the cache's and the workspace's
                with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(blocker), "LOCALAPPDATA": str(blocker)}):
                    with self.assertRaises(capture.LiveRunError) as caught:
                        capture._run_dir_lock(run_dir)
                    self.assertEqual(caught.exception.code, "RUN_DIR_BUSY")
            finally:
                capture._release(second)
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(blocker), "LOCALAPPDATA": str(blocker)}):
                confined = capture._run_dir_lock(run_dir)
                self.assertEqual(len(confined), 1)  # the workspace's only
                capture._release(confined)


class SpotDiagramTests(unittest.TestCase):
    @staticmethod
    def _run(root: Path, *, crossing: bool = True) -> Path:
        """A run directory with two fields (on axis and tilted) of two wavelengths on a plane at x = 10."""
        def ray(y: float, z: float, direction: tuple[float, float, float]) -> dict:
            surfaces = [None, "L/S1", "observation/image"] + ([] if crossing else ["L/S2"])
            points = [[0.0, 0.0, 0.0], [5.0, y, z], [10.0, y, z]] + ([] if crossing else [[12.0, y, z]])
            if not crossing:
                surfaces[2] = "L/S9"
            return {"surface_ids": surfaces, "points_mm": points, "directions": [list(direction)] * len(points)}

        def path(wavelength: float, direction: tuple[float, float, float], offset: float) -> dict:
            rays = [ray(offset + 0.001 * k, 0.002 * (k % 3), direction) for k in range(30)]
            return {"wavelength_nm": wavelength, "chief": {"directions": [list(direction)]}, "pupil": {"rays": rays}}

        tilted = (0.9961946980917455, 0.08715574274765817, 0.0)  # 5 deg
        paths = [path(w, d, o) for d, o in (((1.0, 0.0, 0.0), 0.0), (tilted, 0.9)) for w in (486.1, 656.3)]
        root.mkdir(parents=True, exist_ok=True)
        (root / "ray_data.json").write_text(json.dumps({"paths": paths}), encoding="utf-8")
        plane = {"normal": [1.0, 0.0, 0.0], "origin_mm": [10.0, 0.0, 0.0], "u_axis": [0.0, 1.0, 0.0],
                 "v_axis": [0.0, 0.0, 1.0]}
        (root / "simulation_result.json").write_text(json.dumps(
            {"observations": [{"observation_id": "image", "plane": plane}]}), encoding="utf-8")
        return root

    def test_fields_wavelengths_and_plane_axes(self):
        from os_optics_kit.live.results import spot_diagrams, thinned

        with TempDir() as tmp:
            spots = spot_diagrams(self._run(tmp / "run"))
            self.assertEqual([f["field_deg"] for f in spots], [0.0, 5.0])
            for field in spots:
                self.assertEqual(field["observation_id"], "image")
                self.assertEqual([r["wavelength_nm"] for r in field["rays"]], [486.1, 656.3])
                self.assertEqual([len(r["points"]) for r in field["rays"]], [30, 30])
                # relative to the field's centroid, in the plane's (u, v) axes: u spans 0.029 mm, v 0.004 mm
                us = [p[0] for r in field["rays"] for p in r["points"]]
                self.assertAlmostEqual(min(us) + max(us), 0.0, places=3)
                self.assertGreater(field["extent_mm"], 0.01)
                self.assertGreater(field["rms_mm"], 0.0)
            self.assertEqual([len(r["points"]) for r in thinned(spots, 5)[0]["rays"]], [5, 5])
            self.assertEqual([len(r["points"]) for r in spot_diagrams(tmp / "run", max_points=12)[1]["rays"]],
                             [12, 12])
            self.assertEqual(spot_diagrams(self._run(tmp / "miss", crossing=False)), [])
            self.assertEqual(spot_diagrams(tmp / "absent"), [])


class DemoPlanTests(unittest.TestCase):
    def test_variants_of_the_sonnar_case(self):
        from os_optics_kit.live import demo

        document = json.loads((ROOT / "cases" / "sonnar-telephoto-lens" / "project.json").read_text(encoding="utf-8"))
        plan = demo.plan_variants(document, 3, 2)
        self.assertEqual([v["id"] for v in plan], ["d-line", "f-line", "c-line"])
        self.assertIsNone(plan[0]["rounds"][0])  # the case as it is
        self.assertEqual({op["changes"]["wavelength_nm"] for op in plan[1]["rounds"][0]}, {486.1327})
        self.assertEqual({op["instance_id"] for op in plan[2]["rounds"][0]}, {"SRC0", "SRC1", "SRC2"})
        second = [v["rounds"][1][0] for v in plan]  # every variant is edited again: a lens radius or the image plane
        self.assertEqual({op["op"] for op in second}, {"set_optical_model_value", "set_observation_pose"})

    def test_a_folder_the_demo_did_not_write_is_refused(self):
        from os_optics_kit.live import demo

        with TempDir() as tmp:
            (tmp / "mine.txt").write_text("keep", encoding="utf-8")
            with self.assertRaises(demo.DemoError):
                demo._prepare_dest(tmp)
            self.assertEqual((tmp / "mine.txt").read_text(encoding="utf-8"), "keep")
            fresh = tmp / "demo"
            demo._prepare_dest(fresh)
            (fresh / "runs").mkdir()
            demo._prepare_dest(fresh)  # its own folder: cleared and reused
            self.assertFalse((fresh / "runs").exists())

if __name__ == "__main__":
    unittest.main()
