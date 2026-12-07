"""``os-optics-kit view --live``: channel to SSE latency and order, gaps, truncated ends, read-only routes, per-stream
sessions and the current-result rule, with real ``os-optics-kit live run`` runs of a fast case."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import time
import unittest

from os_optics_kit.live.channel import END_SCHEMA, STREAM_SCHEMA, atomic_write_json
from os_optics_kit.viewer import LocalViewerServer, ViewerSession, resolve_target
from tests.test_viewer import _http_get_bytes, _http_get_status_json, _SSEClient
from tests.workflow_fixtures import KIT, ROOT, TempDir, quiet_environment, requires_engine

FAST_PROJECT = ROOT / "cases" / "three-group-zoom" / "project.json"  # about 1.3 s per run
LATENCY_LIMIT_S = 1.0


def _request(url_host: str, port: int, method: str, path: str) -> tuple[int, dict]:
    conn = http.client.HTTPConnection(url_host, port, timeout=10)
    try:
        conn.request(method, path, body=b"{}" if method != "GET" else None)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, (json.loads(body) if body else {})
    finally:
        conn.close()


class _Live:
    """The live messages of one SSE connection, kept in arrival order with their arrival time."""

    def __init__(self, sse: _SSEClient) -> None:
        self.sse = sse
        self.seen: list[tuple[float, dict]] = []

    def until(self, predicate, timeout: float = 20.0) -> dict:
        for _arrived, message in self.seen:
            if predicate(message):
                return message
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(f"no matching live message; last ones: {[m for _t, m in self.seen[-5:]]}")
            try:
                name, data = self.sse.events.get(timeout=remaining)
            except queue.Empty:
                continue
            if name != "live":
                continue
            self.seen.append((time.monotonic(), data))
            if predicate(data):
                return data

    def arrival(self, message: dict) -> float:
        return next(t for t, m in self.seen if m is message)


def _stream_doc(stream_id: str, attempt: int, project: Path, run_dir: Path) -> dict:
    return {"schema": STREAM_SCHEMA, "schema_version": 1, "stream_id": stream_id, "attempt": attempt, "label": "S",
            "project": project.as_posix(), "project_sha256": "0" * 64, "run_dir": run_dir.as_posix(),
            "started_at": "2026-01-01T00:00:00.000Z", "pid": 1, "compute_budget": None, "changes": None,
            "engine_args": []}


def _append(path: Path, *lines: bytes) -> None:
    with open(path, "ab") as handle:
        for line in lines:
            handle.write(line)
            handle.flush()


def _event(seq: int, event: str, phase: str, completed: list[str], done: int = 0) -> bytes:
    rec = {"event": event, "phase": phase, "phases": [phase], "completed_phases": completed, "done": done,
           "total": None, "unit": "beam paths", "elapsed_s": 0.1 * seq, "memory_bytes": 1, "peak_memory_bytes": 1}
    return (json.dumps({"seq": seq, "t": time.time(), "rec": rec}) + "\n").encode()


def _live_run(project: Path, run_dir: Path, channel: Path, stream_id: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, *KIT, "live", "run", str(project), "--out-dir", str(run_dir),
                             "--channel", str(channel), "--stream-id", stream_id],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


@requires_engine
class LiveViewerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        quiet_environment()

    def _server(self, channel: Path | None, *, stream_poll: float = 0.2) -> LocalViewerServer:
        session = ViewerSession(resolve_target(FAST_PROJECT), poll_interval=0.2)
        session.load_initial()
        session.start()
        server = LocalViewerServer(session, port=0, heartbeat_interval=2.0, live_channel=channel,
                                   stream_poll_interval=stream_poll)
        self.addCleanup(server.close)
        return server

    def _sse(self, server: LocalViewerServer, path: str = "/api/events") -> _SSEClient:
        sse = _SSEClient(server.host, server.port, path)
        self.addCleanup(sse.close)
        name, _data = sse.events.get(timeout=10)
        self.assertEqual(name, "state")
        return sse

    def test_channel_to_page_order_gaps_ends_and_routes(self):
        with TempDir() as tmp:
            channel = tmp / "channel"
            server = self._server(channel)
            live = _Live(self._sse(server))
            status, state, _ = _http_get_status_json(f"{server.url}api/live/state")
            self.assertEqual((status, state["streams"], state["channel"]), (200, [], channel.as_posix()))
            self.assertEqual(state["home"]["result_mode"], "geometry_preview")
            self.assertFalse(state["home"]["is_current_result"])

            folder = channel / "streams" / "s1"
            folder.mkdir(parents=True)
            run_dir = tmp / "run"
            events = folder / "events-1.jsonl"
            events.touch()
            atomic_write_json(folder / "stream.json", _stream_doc("s1", 1, FAST_PROJECT, run_dir))
            started = live.until(lambda m: m["kind"] == "stream")
            self.assertEqual((started["stream_id"], started["attempt"], started["stream"]["status"]),
                             ("s1", 1, "running"))

            # Ordered phase updates, each delivered within the latency limit.
            phases = [("phase_started", "lower", []), ("phase_ended", "lower", ["lower"]),
                      ("phase_started", "trace", ["lower"]), ("progress", "trace", ["lower"])]
            latencies = []
            for seq, (event, phase, completed) in enumerate(phases, start=1):
                written = time.monotonic()
                _append(events, _event(seq, event, phase, completed, done=seq))
                message = live.until(lambda m, s=seq: m["kind"] == "progress" and m["seq"] == s)
                latencies.append(live.arrival(message) - written)
                self.assertEqual((message["rec"]["event"], message["rec"]["phase"]), (event, phase))
                time.sleep(0.05)
            self.assertLess(max(latencies), LATENCY_LIMIT_S, latencies)
            progress = [m["seq"] for _t, m in live.seen if m["kind"] == "progress"]
            self.assertEqual(progress, [1, 2, 3, 4])
            live_seqs = [m["live_seq"] for _t, m in live.seen]
            self.assertEqual(live_seqs, sorted(live_seqs))

            # A malformed line, a duplicate and a jump: counted, ignored and reported as a gap before the record.
            _append(events, b"{broken\n", _event(3, "progress", "trace", ["lower"]),
                    _event(7, "progress", "trace", ["lower"], done=7))
            gap = live.until(lambda m: m["kind"] == "gap")
            self.assertEqual((gap["missing_from"], gap["missing_to"]), (5, 6))
            after = live.until(lambda m: m["kind"] == "progress" and m["seq"] == 7)
            self.assertGreater(after["live_seq"], gap["live_seq"])
            _status, state, _ = _http_get_status_json(f"{server.url}api/live/state")
            [stream] = state["streams"]
            self.assertEqual(stream["counters"], {"events": 5, "gaps": 1, "malformed": 1, "last_seq": 7})
            self.assertEqual((stream["phase"], stream["completed_phases"], stream["last"]["done"]),
                             ("trace", ["lower"], 7))

            # A truncated end record is not an end until it parses.
            end_file = folder / "end-1.json"
            end_file.write_text('{"schema": "os-optics-kit.live.end", "exit_co', encoding="utf-8")
            time.sleep(0.5)
            _status, state, _ = _http_get_status_json(f"{server.url}api/live/state")
            self.assertEqual((state["streams"][0]["status"], state["streams"][0]["end"]), ("running", None))
            atomic_write_json(end_file, {"schema": END_SCHEMA, "schema_version": 1, "stream_id": "s1", "attempt": 1,
                                         "exit_code": 0, "run_dir": run_dir.as_posix(), "events": 7})
            end = live.until(lambda m: m["kind"] == "end")
            self.assertEqual(end["end"]["exit_code"], 0)
            _status, state, _ = _http_get_status_json(f"{server.url}api/live/state")
            self.assertEqual(state["streams"][0]["status"], "finished")

            # The stream's own session: a geometry preview (its run directory has no run), never a result.
            snap = live.until(lambda m: m["kind"] == "snapshot" and m["stream_id"] == "s1")
            self.assertEqual(snap["snapshot"]["result_mode"], "geometry_preview")
            self.assertFalse(snap["snapshot"]["is_current_result"])
            snap_id = snap["snapshot"]["snapshot_id"]
            status, envelope, _ = _http_get_status_json(f"{server.url}api/live/streams/s1/snapshot")
            self.assertEqual((status, envelope["snapshot"]["snapshot_id"]), (200, snap_id))
            self.assertIn(".s1.", envelope["server"]["instance_id"])
            status, same, _ = _http_get_status_json(f"{server.url}api/snapshot?stream=s1")
            self.assertEqual((status, same["snapshot"]["snapshot_id"]), (200, snap_id))
            scene_url = f"{server.url}api/live/streams/s1/scene?snapshot_id={snap_id}"
            status, scene, headers = _http_get_status_json(scene_url)
            self.assertEqual((status, headers["x-viewer-snapshot-id"]), (200, snap_id))
            self.assertTrue(scene["parts"])
            status, err, _ = _http_get_status_json(f"{server.url}api/live/streams/s1/scene?snapshot_id=rev-9-x")
            self.assertEqual((status, err["error"]["code"]), (409, "SNAPSHOT_SUPERSEDED"))
            status, _view, _ = _http_get_status_json(f"{server.url}engine-view/{snap_id}/view.json")
            self.assertEqual(status, 200)
            home_id = state["home"]["snapshot_id"]
            status, _scene, _ = _http_get_status_json(f"{server.url}api/live/home/scene?snapshot_id={home_id}")
            self.assertEqual(status, 200)
            stream_sse = _SSEClient(server.host, server.port, "/api/events?stream=s1")
            self.addCleanup(stream_sse.close)
            self.assertEqual(stream_sse.events.get(timeout=10)[0], "state")

            # Pages and unknown streams.
            status, page, _ = _http_get_bytes(server.url)
            self.assertEqual(page, (ROOT / "tools/os_optics_kit/viewer/assets/live.html").read_bytes())
            status, audit, _ = _http_get_bytes(f"{server.url}audit?stream=s1")
            self.assertIn(b"OS Optics Local Viewer", audit)
            for asset in ("live.css", "live.js", "live-scene.js", "live-director.js", "live-scene-worker.js"):
                self.assertEqual(_http_get_bytes(f"{server.url}assets/{asset}")[0], 200, asset)
            for path in ("api/live/streams/nope/scene", "api/live/streams/nope/snapshot", "api/snapshot?stream=nope",
                         "api/events?stream=nope", "api/live/streams/..%2Fx/scene", "api/live/streams/s1/other"):
                status, err, _ = _http_get_status_json(f"{server.url}{path}")
                self.assertEqual(status, 404, path)

            # Strictly read-only.
            for method in ("POST", "PUT", "DELETE", "PATCH"):
                for path in ("/", "/api/live/state", "/api/live/streams/x/scene", "/api/live/streams/s1/snapshot"):
                    status, body = _request(server.host, server.port, method, path)
                    self.assertEqual((status, body["error"]["code"]), (405, "METHOD_NOT_ALLOWED"), (method, path))
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["end-1.json", "events-1.jsonl", "stream.json"])

    def test_classic_mode_is_unchanged(self):
        server = self._server(None)
        status, page, _ = _http_get_bytes(server.url)
        self.assertIn(b"OS Optics Local Viewer", page)
        for path in ("audit", "api/live/state", "api/live/streams/s/scene"):
            self.assertEqual(_http_get_status_json(f"{server.url}{path}")[0], 404, path)
        self.assertNotIn("live", server.startup_info())

    def test_real_runs_of_one_stream(self):
        with TempDir() as tmp:
            # The plain Engine run: what the agent sees without live mode.
            plain = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(FAST_PROJECT),
                                    "--out-dir", str(tmp / "plain")], capture_output=True, text=True, timeout=300)
            plain_summary = json.loads(plain.stdout)

            # No viewer attached: the run completes as usual and its channel holds the whole record.
            lonely = _live_run(FAST_PROJECT, tmp / "lonely", tmp / "lonely-channel", "zoom")
            out, err = lonely.communicate(timeout=300)
            self.assertEqual(lonely.returncode, plain.returncode, err)
            self.assertEqual(set(json.loads(out)), set(plain_summary))
            self.assertNotIn('"event"', err)  # progress goes to the channel only
            end = json.loads((tmp / "lonely-channel/streams/zoom/end-1.json").read_text(encoding="utf-8"))
            self.assertEqual(end["exit_code"], plain.returncode)
            self.assertGreater(end["events"], 3)

            channel = tmp / "channel"
            server = self._server(channel)
            live = _Live(self._sse(server))
            leaver = _SSEClient(server.host, server.port)  # a viewer that disconnects mid-run

            first = _live_run(FAST_PROJECT, tmp / "run1", channel, "zoom")
            live.until(lambda m: m["kind"] == "progress" and m["attempt"] == 1)
            leaver.close()
            out1, err1 = first.communicate(timeout=300)
            self.assertEqual(first.returncode, plain.returncode, err1)
            self.assertEqual(set(json.loads(out1)), set(plain_summary))
            live.until(lambda m: m["kind"] == "end" and m["attempt"] == 1)
            result = live.until(lambda m: m["kind"] == "snapshot" and m["attempt"] == 1
                                and m["snapshot"]["is_current_result"], timeout=60)
            self.assertEqual(result["snapshot"]["result_mode"], "computed_run")
            self.assertTrue(result["snapshot"]["targets"])
            snap_id = result["snapshot"]["snapshot_id"]
            status, scene, _ = _http_get_status_json(f"{server.url}api/live/streams/zoom/scene?snapshot_id={snap_id}")
            self.assertEqual(status, 200)
            self.assertTrue(scene["beams"])
            progress = [m for _t, m in live.seen if m["kind"] == "progress" and m["attempt"] == 1]
            self.assertEqual([m["seq"] for m in progress], list(range(1, len(progress) + 1)))

            # Attempt 2 into another run directory: attempt 1's result is no longer current while it runs.
            second = _live_run(FAST_PROJECT, tmp / "run2", channel, "zoom")
            live.until(lambda m: m["kind"] == "stream" and m["attempt"] == 2)
            _status, state, _ = _http_get_status_json(f"{server.url}api/live/state")
            [stream] = state["streams"]
            self.assertEqual((stream["attempt"], stream["status"]), (2, "running"))
            self.assertFalse((stream["snapshot"] or {}).get("is_current_result"))
            out2, err2 = second.communicate(timeout=300)
            self.assertEqual(second.returncode, plain.returncode, err2)
            end2 = live.until(lambda m: m["kind"] == "end" and m["attempt"] == 2)
            current = live.until(lambda m: m["kind"] == "snapshot" and m["attempt"] == 2
                                 and m["snapshot"]["is_current_result"], timeout=60)
            during = [m for _t, m in live.seen if m["kind"] == "snapshot" and m["attempt"] == 2
                      and m["live_seq"] < end2["live_seq"]]
            self.assertFalse(any(m["snapshot"]["is_current_result"] for m in during))
            self.assertFalse(any(m["kind"] == "snapshot" and m["attempt"] == 1 and m["live_seq"] > end2["live_seq"]
                                 for _t, m in live.seen))
            status, envelope, _ = _http_get_status_json(f"{server.url}api/live/streams/zoom/snapshot")
            self.assertEqual(envelope["snapshot"]["snapshot_id"], current["snapshot"]["snapshot_id"])
            self.assertEqual(Path(envelope["snapshot"]["source"]["run_dir"]), (tmp / "run2").resolve())

    def test_a_result_belongs_to_the_attempt_that_wrote_it(self):
        with TempDir() as tmp:
            channel, run = tmp / "channel", tmp / "run"
            server = self._server(channel)
            live = _Live(self._sse(server))
            first = _live_run(FAST_PROJECT, run, channel, "zoom")
            first.communicate(timeout=300)
            result = live.until(lambda m: m["kind"] == "snapshot" and m["attempt"] == 1
                                and m["snapshot"]["is_current_result"], timeout=60)
            # The accepted result's spot diagrams follow from its own run directory: the run's pupil rays on its plane.
            spotted = live.until(lambda m: m["kind"] == "snapshot" and m["attempt"] == 1
                                 and m["snapshot"].get("spots"), timeout=60)
            self.assertEqual(spotted["snapshot"]["snapshot_id"], result["snapshot"]["snapshot_id"])
            for field in spotted["snapshot"]["spots"]:
                self.assertEqual(field["observation_id"], "image")
                self.assertTrue(field["rays"] and all(ray["points"] for ray in field["rays"]))
            end1 = json.loads((channel / "streams/zoom/end-1.json").read_text(encoding="utf-8"))
            self.assertEqual(end1["run_manifest"]["sha256"],
                             hashlib.sha256((run / "manifest.json").read_bytes()).hexdigest())

            # Another process writes a different run into the same directory afterwards (an agent's plain run of an
            # edited Project): the stream keeps its own attempt's result, never the newcomer.
            edited = tmp / "edited.json"
            document = json.loads(FAST_PROJECT.read_text(encoding="utf-8"))
            document["observations"][0]["pose"]["position_mm"][0] += 1.0
            edited.write_text(json.dumps(document), encoding="utf-8")
            plain = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(edited), "--out-dir",
                                    str(run)], capture_output=True, text=True, timeout=300)
            self.assertIn(plain.returncode, (0, 1, 2), plain.stderr)
            time.sleep(2.0)  # several watcher polls
            _status, state, _ = _http_get_status_json(f"{server.url}api/live/state")
            [stream] = state["streams"]
            self.assertEqual(stream["snapshot"]["snapshot_id"], result["snapshot"]["snapshot_id"])
            self.assertEqual(stream["snapshot"]["targets"], result["snapshot"]["targets"])

            # Attempt 2 stops before it writes anything (a memory limit): the run there is not its result.
            second = subprocess.Popen([sys.executable, *KIT, "live", "run", str(FAST_PROJECT), "--out-dir", str(run),
                                       "--channel", str(channel), "--stream-id", "zoom", "--", "--max-memory-mib", "1"],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            second.communicate(timeout=300)
            end2 = live.until(lambda m: m["kind"] == "end" and m["attempt"] == 2)
            self.assertIsNone(end2["end"]["run_manifest"])
            time.sleep(2.0)
            _status, state, _ = _http_get_status_json(f"{server.url}api/live/state")
            [stream] = state["streams"]
            self.assertEqual(stream["attempt"], 2)
            self.assertFalse((stream["snapshot"] or {}).get("is_current_result"))
            # Attempt 1's result stays in the stream's history, as it was accepted.
            [earlier] = stream["history"]
            self.assertEqual((earlier["attempt"], earlier["targets"]), (1, result["snapshot"]["targets"]))
            self.assertEqual(len(earlier["spots"]), len(spotted["snapshot"]["spots"]))
            self.assertFalse(any(m["kind"] == "snapshot" and m["attempt"] == 2 and m["snapshot"]["is_current_result"]
                                 for _t, m in live.seen))

    def test_view_live_command(self):
        with TempDir() as tmp:
            channel = tmp / "channel"
            proc = subprocess.Popen([sys.executable, *KIT, "view", str(FAST_PROJECT), "--live", "--channel",
                                     str(channel), "--no-open"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, env={**os.environ, "OPENSCI_CATALOG_CHECK_INTERVAL": "0"})
            try:
                ready = json.loads(proc.stdout.readline())
                self.assertEqual(ready["live"], {"channel": channel.resolve().as_posix(), "url": ready["url"]})
                status, state, _ = _http_get_status_json(f"{ready['url']}api/live/state")
                self.assertEqual((status, state["schema"]), (200, "os-optics-kit.live.state"))
            finally:
                proc.terminate()
                proc.communicate(timeout=30)
            for args in (["--channel", str(channel)], ["--live", "--once"]):
                done = subprocess.run([sys.executable, *KIT, "view", str(FAST_PROJECT), *args], capture_output=True,
                                      text=True, timeout=120)
                self.assertEqual(done.returncode, 4, args)
                self.assertEqual(json.loads(done.stderr)["error"]["code"], "USAGE")


if __name__ == "__main__":
    unittest.main()
