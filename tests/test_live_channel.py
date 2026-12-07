"""The live channel (writer and reader) and ``os-optics-kit live run`` against a stand-in Engine: no Engine needed.

The stand-in is a package named ``os_optics`` on the child's PYTHONPATH whose ``__main__`` prints progress records
on stderr and a summary on stdout, as ``os-optics project run --progress json`` does.
"""

from __future__ import annotations

import io
import json
import os
import shutil
from pathlib import Path
import signal
import subprocess
import sys
import textwrap
import time
import unittest
from unittest import mock

from os_optics_kit import live_tool
from os_optics_kit.live import capture
from os_optics_kit.live.channel import (
    END_SCHEMA,
    STREAM_SCHEMA,
    ChannelReader,
    ChannelWriter,
    atomic_write_json,
    channels_root,
    default_channel,
    default_label,
    default_stream_id,
    valid_stream_id,
)
from tests.workflow_fixtures import ROOT, TempDir

FAKE_ENGINE = textwrap.dedent('''
    import json, os, sys, time
    def rec(event, phase, done=0):
        line = {"event": event, "phase": phase, "phases": [phase], "completed_phases": [], "done": done,
                "total": None, "unit": "beam paths", "elapsed_s": 0.0, "memory_bytes": 1, "peak_memory_bytes": 1}
        sys.stderr.write(json.dumps(line) + "\\n"); sys.stderr.flush()
    args = sys.argv[1:]
    assert args[:2] == ["project", "run"] and "--progress" in args, args
    out_dir = args[args.index("--out-dir") + 1]
    mode = os.environ.get("FAKE_ENGINE_MODE", "ok")
    rec("phase_started", "lower")
    sys.stderr.write("a plain warning line\\n" + json.dumps({"warning": {"code": "W"}}) + "\\n"); sys.stderr.flush()
    if mode == "wait":
        try:
            rec("phase_started", "untraced_light")
            while True:
                time.sleep(0.05)
        except KeyboardInterrupt:
            print(json.dumps({"status": "CANCELLED", "execution": {"outcome": "CANCELLED"}}, indent=1))
            raise SystemExit(130)
    for done in (1, 2, 3):
        rec("progress", "untraced_light", done)
    os.makedirs(out_dir, exist_ok=True)
    print(json.dumps({"status": "FAIL", "execution": {"outcome": "COMPLETED"}, "extra": sys.argv[-1]}, indent=1))
    raise SystemExit(1)
''')


def _fake_engine(root: Path) -> Path:
    package = root / "fake_engine" / "os_optics"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "__main__.py").write_text(FAKE_ENGINE, encoding="utf-8")
    return package.parent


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
        with TempDir() as tmp:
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


class WriterReaderTests(unittest.TestCase):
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

    def test_a_vanished_stream_folder_is_tolerated(self):
        with TempDir() as channel:
            writer = ChannelWriter(channel, "s")
            writer.begin({})
            reader = ChannelReader(channel)
            reader.poll()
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
            self.assertIsNone(capture._changes(project, "0" * 64))  # an edit of other bytes is not this Project's


class LiveRunTests(unittest.TestCase):
    def _env(self, tmp: Path, mode: str) -> dict:
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(_fake_engine(tmp)), str(ROOT / "tools"),
                                             env.get("PYTHONPATH", "")])
        env["FAKE_ENGINE_MODE"] = mode
        return env

    def test_refused_input_exits_4_before_anything_runs(self):
        with TempDir() as tmp:
            project = _project(tmp)
            cases = [
                ([str(tmp / "missing.json"), "--out-dir", str(tmp / "run")], "INPUT_NOT_FOUND"),
                ([str(project), "--out-dir", str(tmp / "ch" / "run"), "--channel", str(tmp / "ch")], "CHANNEL_IN_RUN"),
                ([str(project), "--out-dir", str(tmp / "run"), "--channel", str(tmp / "run" / "ch")], "CHANNEL_IN_RUN"),
                ([str(project), "--out-dir", str(tmp / "run"), "--stream-id", "Bad/Id"], "STREAM_ID_INVALID"),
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
                [sys.executable, "-c", "import sys\nfrom unittest import mock\nfrom os_optics_kit import live_tool\n"
                 "with mock.patch('os_optics_kit.live.capture.require_engine'):\n"
                 "    raise SystemExit(live_tool.main(sys.argv[1:]))",
                 "run", str(project), "--out-dir", str(run), "--channel", str(channel), "--label", "Bench",
                 "--", "--ray-data", "summary"],
                capture_output=True, text=True, timeout=60, env=self._env(tmp, "ok"))
            # The agent sees the Engine's stdout and exit code and its plain stderr lines, nothing about progress.
            self.assertEqual(done.returncode, 1, done.stderr)
            self.assertEqual(json.loads(done.stdout)["extra"], "summary")
            self.assertEqual(done.stderr, 'a plain warning line\n{"warning": {"code": "W"}}\n')
            [stream_dir] = (channel / "streams").iterdir()
            stream = json.loads((stream_dir / "stream.json").read_text(encoding="utf-8"))
            self.assertEqual(stream["stream_id"], default_stream_id(project))
            self.assertEqual((stream["attempt"], stream["label"]), (1, "Bench"))
            self.assertEqual(stream["project"], project.resolve().as_posix())
            self.assertEqual(stream["run_dir"], run.resolve().as_posix())
            self.assertEqual(stream["compute_budget"], {"max_paths": 64})
            self.assertEqual(stream["wavelengths_nm"], [532.0, 632.8])  # distinct, in nm, the tab's colours
            self.assertEqual(stream["engine_args"], ["--ray-data", "summary"])
            self.assertIsNone(stream["changes"])
            self.assertEqual((stream["agent"], stream["project_name"]), (None, "bench"))
            lines = [json.loads(x) for x in (stream_dir / "events-1.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([x["seq"] for x in lines], [1, 2, 3, 4])
            self.assertEqual([x["rec"]["event"] for x in lines], ["phase_started", "progress", "progress", "progress"])
            end = json.loads((stream_dir / "end-1.json").read_text(encoding="utf-8"))
            self.assertEqual((end["exit_code"], end["execution_outcome"], end["events"]), (1, "COMPLETED", 4))

    def test_seat_and_project_names(self):
        with TempDir() as tmp:
            project, channel = _project(tmp), tmp / "channel"
            env = {**self._env(tmp, "ok"), capture.AGENT_ENV: "worker 7"}
            with mock.patch.dict(os.environ, env), mock.patch("os_optics_kit.live.capture.require_engine"):
                for sid, extra in (("a", {}), ("b", {"agent": " A1 ", "project_name": "Sonnar  f/2.4"})):
                    capture.run_stream(project, tmp / f"run-{sid}", channel=channel, stream_id=sid,
                                       stdout=io.StringIO(), stderr=io.StringIO(), **extra)
            docs = {sid: json.loads((channel / "streams" / sid / "stream.json").read_text(encoding="utf-8"))
                    for sid in ("a", "b")}
            # The environment names the seat when --agent does not; names are trimmed, the label follows the project.
            self.assertEqual((docs["a"]["agent"], docs["a"]["project_name"], docs["a"]["label"]),
                             ("worker 7", "bench", "bench"))
            self.assertEqual((docs["b"]["agent"], docs["b"]["project_name"], docs["b"]["label"]),
                             ("A1", "Sonnar f/2.4", "Sonnar f/2.4"))
            for bad in ({"agent": ""}, {"agent": "x" * 49}, {"project_name": "a\tb\x00"}, {"label": " "}):
                with self.subTest(bad=bad), mock.patch("os_optics_kit.live.capture.require_engine"):
                    with self.assertRaises(capture.LiveRunError) as caught:
                        capture.run_stream(project, tmp / "run-x", channel=channel, stream_id="x", **bad)
                    self.assertEqual(caught.exception.code, "NAME_INVALID")
            self.assertFalse((channel / "streams" / "x").exists())
            # Defaults are made to fit, never refused: a long folder name, an odd character, a blank seat variable.
            long_dir = tmp / ("lens-" + "x" * 60)
            long_dir.mkdir()
            shutil.copy(project, long_dir / "project.json")
            with mock.patch.dict(os.environ, {**env, capture.AGENT_ENV: "  "}), \
                    mock.patch("os_optics_kit.live.capture.require_engine"):
                capture.run_stream(long_dir / "project.json", tmp / "run-long", channel=channel, stream_id="long",
                                   stdout=io.StringIO(), stderr=io.StringIO())
            doc = json.loads((channel / "streams" / "long" / "stream.json").read_text(encoding="utf-8"))
            self.assertIsNone(doc["agent"])
            self.assertEqual(len(doc["project_name"]), capture.NAME_MAX)
            self.assertTrue(doc["project_name"].startswith("lens-xxx") and doc["project_name"].endswith("\u2026"))
            self.assertEqual(capture.fitted_name("a\u200db\tc"), "a b c")
            self.assertEqual(capture.fitted_name("\x00"), "Project")

    def test_run_stream_in_process(self):
        with TempDir() as tmp:
            project, channel = _project(tmp), tmp / "channel"
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, self._env(tmp, "ok")), \
                    mock.patch("os_optics_kit.live.capture.require_engine"):
                code = capture.run_stream(project, tmp / "run", channel=channel, stream_id="bench", stdout=out,
                                          stderr=err)
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out.getvalue())["status"], "FAIL")
            self.assertTrue((channel / "streams" / "bench" / "end-1.json").is_file())

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def _stopped(self, signum: int) -> tuple[subprocess.Popen, str, dict]:
        with TempDir() as tmp:
            project, channel = _project(tmp), tmp / "channel"
            proc = subprocess.Popen(
                [sys.executable, "-c", "import sys\nfrom unittest import mock\nfrom os_optics_kit import live_tool\n"
                 "with mock.patch('os_optics_kit.live.capture.require_engine'):\n"
                 "    raise SystemExit(live_tool.main(sys.argv[1:]))",
                 "run", str(project), "--out-dir", str(tmp / "run"), "--channel", str(channel),
                 "--stream-id", "s"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self._env(tmp, "wait"))
            events = channel / "streams" / "s" / "events-1.jsonl"
            deadline = time.monotonic() + 30
            while not (events.is_file() and events.read_text(encoding="utf-8").count("\n") >= 2):
                self.assertLess(time.monotonic(), deadline, "the run never reached its wait")
                time.sleep(0.05)
            proc.send_signal(signum)
            out, _err = proc.communicate(timeout=30)
            end = json.loads((channel / "streams" / "s" / "end-1.json").read_text(encoding="utf-8"))
            return proc, out, end

    def test_ctrl_c_cancels_the_run_as_it_cancels_a_plain_run(self):
        proc, out, end = self._stopped(signal.SIGINT)
        self.assertEqual(proc.returncode, 130)
        self.assertEqual(json.loads(out)["status"], "CANCELLED")
        self.assertEqual((end["exit_code"], end["execution_outcome"], end["run_manifest"]), (130, "CANCELLED", None))

    def test_sigterm_ends_the_run_as_it_ends_a_plain_run(self):
        # The signal is passed on unchanged: a run started in the background (SIGINT ignored) still stops.
        proc, out, end = self._stopped(signal.SIGTERM)
        self.assertEqual((proc.returncode, out), (128 + signal.SIGTERM, ""))
        self.assertEqual((end["exit_code"], end["execution_outcome"]), (128 + signal.SIGTERM, None))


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
