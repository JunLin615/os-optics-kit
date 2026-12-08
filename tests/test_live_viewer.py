"""``os-optics-kit view --live``: design cases with versions and attempts, from the channel to the SSE page.

Channel files written here in the channel's layout (order, gaps, truncated ends, liveness, routes) and real
``os-optics-kit live run`` runs of a fast case (parallel branches, a retry, results that belong to their own attempt,
a viewer restart and an earlier kit's ``streams/`` channel)."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import time
import unittest

from os_optics_kit.live import registry
from os_optics_kit.live.channel import ChannelWriter, atomic_write_json, file_identity
from os_optics_kit.live.hub import LiveHub
from os_optics_kit.study.store import process_state
from os_optics_kit.viewer import LocalViewerServer, ViewerSession, resolve_target
from tests.test_viewer import _http_get_bytes, _http_get_status_json, _SSEClient
from tests.workflow_fixtures import KIT, ROOT, TempDir, quiet_environment, requires_engine

FAST_PROJECT = ROOT / "cases" / "three-group-zoom" / "project.json"  # about 1.3 s per run
LATENCY_LIMIT_S = 1.0
STATE_SCHEMA = "os-optics-kit.live.state"
CASE_KEYS = {"case_key", "case_id", "legacy", "archived", "title", "created_at", "created_t", "order", "agents",
             "current_version", "current_set_at", "versions", "attempts"}
ATTEMPT_KEYS = {"attempt_key", "attempt", "version_id", "label", "agent", "project", "run_dir", "started_at",
                "started_t", "compute_budget", "wavelengths_nm", "changes", "engine_args", "status", "liveness",
                "lost_reason", "superseded", "phase", "completed_phases", "last", "counters", "first_t", "last_t",
                "beat_t", "end", "finished_t", "snapshot", "result_state"}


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

    def until(self, predicate, timeout: float = 30.0) -> dict:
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

    def of(self, kind: str, case_key: str | None = None, attempt: int | None = None) -> list[dict]:
        return [m for _t, m in self.seen if m["kind"] == kind and (case_key is None or m.get("case_key") == case_key)
                and (attempt is None or m.get("attempt") == attempt)]


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t * 1000) % 1000:03d}Z"


class _Case:
    """Writes one design case as ``live run`` does (``designs/<case_id>/``), for tests that need exact control."""

    def __init__(self, channel: Path, case_id: str, *, title: str = "T", created_t: float | None = None) -> None:
        self.case_id = case_id
        self.folder = channel / "designs" / case_id
        (self.folder / "versions").mkdir(parents=True, exist_ok=True)
        (self.folder / "attempts").mkdir(parents=True, exist_ok=True)
        t = time.time() if created_t is None else created_t
        atomic_write_json(self.folder / "case.json", {
            "schema": "os-optics-kit.live.case", "schema_version": 1, "case_id": case_id, "title": title,
            "created_at": _iso(t), "created_t": t, "created_by": None})

    def version(self, version_id: str, number: int, project_bytes: bytes, *, parent: str | None = None) -> None:
        (self.folder / "versions" / f"{version_id}.project.json").write_bytes(project_bytes)
        t = time.time()
        digest = hashlib.sha256(project_bytes).hexdigest()
        atomic_write_json(self.folder / "versions" / f"{version_id}.json", {
            "schema": "os-optics-kit.live.version", "schema_version": 1, "case_id": self.case_id,
            "version_id": version_id, "number": number, "parent": parent,
            "parent_basis": "explicit" if parent else "root", "document_sha256": digest, "project_sha256": digest,
            "project": None, "project_copy": f"versions/{version_id}.project.json", "label": None, "agent": None,
            "created_at": _iso(t), "created_t": t, "changes": None})
        atomic_write_json(self.folder / "current.json", {
            "schema": "os-optics-kit.live.current", "schema_version": 1, "case_id": self.case_id,
            "version_id": version_id, "set_at": _iso(t), "set_t": t, "by": None, "reason": "run"})

    def attempt(self, n: int, version_id: str | None, *, project: Path | None, run_dir: Path, host: str = "elsewhere",
                wrapper_pid: int | None = None, started_t: float | None = None, agent: str | None = None,
                namespace: str | None = None) -> Path:
        """``namespace``: the process namespace its wrapper ran in (default: this process's, as ``live run``)."""
        t = time.time() if started_t is None else started_t
        data = project.read_bytes() if project is not None else b""
        events = self.folder / "attempts" / f"events-{n}.jsonl"
        atomic_write_json(self.folder / "attempts" / f"{n}.json", {
            "schema": "os-optics-kit.live.attempt", "schema_version": 1, "case_id": self.case_id, "attempt": n,
            "version_id": version_id, "label": None, "agent": agent,
            "project": project.as_posix() if project is not None else None,
            "project_sha256": hashlib.sha256(data).hexdigest(), "document_sha256": None,
            "run_dir": run_dir.as_posix(), "started_at": _iso(t), "started_t": t, "pid": None,
            "wrapper_pid": wrapper_pid, "host": host,
            "process_namespace": registry.process_namespace() if namespace is None else namespace,
            "process_started": process_state(wrapper_pid)[1] if wrapper_pid else None, "compute_budget": None,
            "wavelengths_nm": [], "changes": None, "engine_args": []})
        events.touch()
        return events

    def beat(self, n: int) -> None:
        atomic_write_json(self.folder / "attempts" / f"beat-{n}.json", {"t": time.time(), "wrapper_pid": 1})

    def end(self, n: int, version_id: str | None, run_dir: Path, *, exit_code: int = 0, events: int = 0) -> None:
        t = time.time()
        atomic_write_json(self.folder / "attempts" / f"end-{n}.json", {
            "schema": "os-optics-kit.live.end", "schema_version": 1, "case_id": self.case_id,
            "version_id": version_id, "attempt": n, "exit_code": exit_code, "finished_at": _iso(t), "finished_t": t,
            "run_dir": run_dir.as_posix(), "execution_outcome": None, "run_manifest": None, "events": events})


def _append(path: Path, *lines: bytes) -> None:
    with open(path, "ab") as handle:
        for line in lines:
            handle.write(line)
            handle.flush()


def _event(seq: int, event: str, phase: str, completed: list[str], done: int = 0) -> bytes:
    rec = {"event": event, "phase": phase, "phases": [phase], "completed_phases": completed, "done": done,
           "total": None, "unit": "beam paths", "elapsed_s": 0.1 * seq, "memory_bytes": 1, "peak_memory_bytes": 1}
    return (json.dumps({"seq": seq, "t": time.time(), "rec": rec}) + "\n").encode()


def _live_run(project: Path, run_dir: Path, channel: Path, case: str, *extra: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, *KIT, "live", "run", str(project), "--out-dir", str(run_dir),
                             "--channel", str(channel), "--case", case, *extra],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _identity(stderr: str) -> dict:
    """The ``{"live": {...}}`` line ``live run`` prints on stderr."""
    for line in stderr.splitlines():
        if line.startswith('{"live"'):
            return json.loads(line)["live"]
    raise AssertionError(f"no live line in {stderr!r}")


def _edited(tmp: Path, name: str, shift_mm: float) -> Path:
    """A revision of the fast Project: its image plane moved by ``shift_mm`` (another content, so another version)."""
    document = json.loads(FAST_PROJECT.read_text(encoding="utf-8"))
    document["observations"][0]["pose"]["position_mm"][0] += shift_mm
    path = tmp / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _attempts(state: dict, case_key: str) -> dict[int, dict]:
    case = next(c for c in state["cases"] if c["case_key"] == case_key)
    return {a["attempt"]: a for a in case["attempts"]}


@requires_engine
class LiveViewerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        quiet_environment()

    def _server(self, channel: Path | None, *, lost_s: float | None = None) -> LocalViewerServer:
        session = ViewerSession(resolve_target(FAST_PROJECT), poll_interval=0.2)
        session.load_initial()
        session.start()
        server = LocalViewerServer(session, port=0, heartbeat_interval=2.0, live_channel=channel,
                                   stream_poll_interval=0.2, live_lost_s=lost_s)
        self.addCleanup(server.close)
        return server

    def _sse(self, server: LocalViewerServer, path: str = "/api/events") -> _SSEClient:
        sse = _SSEClient(server.host, server.port, path)
        self.addCleanup(sse.close)
        name, _data = sse.events.get(timeout=10)
        self.assertEqual(name, "state")
        return sse

    def _state(self, server: LocalViewerServer) -> dict:
        status, state, _ = _http_get_status_json(f"{server.url}api/live/state")
        self.assertEqual(status, 200)
        return state

    def _wait_state(self, server: LocalViewerServer, predicate, timeout: float = 120.0) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            state = self._state(server)
            if predicate(state):
                return state
            if time.monotonic() > deadline:
                raise AssertionError(f"the state never matched: {json.dumps(state)[:4000]}")
            time.sleep(0.2)

    def _envelope(self, server: LocalViewerServer, path: str, timeout: float = 60.0) -> dict:
        """The snapshot envelope of a live route, once the attempt's session (built on request) is there."""
        deadline = time.monotonic() + timeout
        while True:
            status, envelope, _ = _http_get_status_json(f"{server.url}{path}")
            if status != 503 or time.monotonic() > deadline:
                break
            time.sleep(0.2)
        self.assertEqual(status, 200, (path, envelope))
        return envelope

    def _run_dir_of(self, server: LocalViewerServer, path: str) -> Path:
        return Path(self._envelope(server, path)["snapshot"]["source"]["run_dir"])

    def test_channel_to_page_order_gaps_ends_and_routes(self):
        with TempDir() as tmp:
            channel = tmp / "channel"
            server = self._server(channel)
            live = _Live(self._sse(server))
            state = self._state(server)
            self.assertEqual((state["schema"], state["schema_version"], state["cases"], state["channel"]),
                             (STATE_SCHEMA, 2, [], channel.as_posix()))
            self.assertLess(abs(state["server_time"] - time.time()), 5.0)
            self.assertEqual(state["home"]["result_mode"], "geometry_preview")
            self.assertFalse(state["home"]["is_current_result"])

            case = _Case(channel, "s1", title="Zoom study")
            case.version("v1", 1, FAST_PROJECT.read_bytes())
            run_dir = tmp / "run"
            events = case.attempt(1, "v1", project=FAST_PROJECT, run_dir=run_dir, agent="A1")
            case.beat(1)
            announced = live.until(lambda m: m["kind"] == "case")
            self.assertEqual((announced["case_key"], announced["case"]["title"], announced["case"]["current_version"]),
                             ("s1", "Zoom study", "v1"))
            self.assertNotIn("attempts", announced["case"])
            started = live.until(lambda m: m["kind"] == "attempt")
            self.assertEqual((started["case_key"], started["attempt"], started["data"]["attempt_key"],
                              started["data"]["status"], started["data"]["version_id"]),
                             ("s1", 1, "s1/1", "running", "v1"))
            self.assertEqual(set(started["data"]), ATTEMPT_KEYS)

            # Ordered phase updates, each delivered within the latency limit.
            phases = [("phase_started", "lower", []), ("phase_ended", "lower", ["lower"]),
                      ("phase_started", "trace", ["lower"]), ("progress", "trace", ["lower"])]
            latencies = []
            for seq, (event, phase, completed) in enumerate(phases, start=1):
                written = time.monotonic()
                _append(events, _event(seq, event, phase, completed, done=seq))
                message = live.until(lambda m, s=seq: m["kind"] == "progress" and m["seq"] == s)
                latencies.append(live.arrival(message) - written)
                self.assertEqual((message["case_key"], message["attempt"], message["rec"]["event"],
                                  message["rec"]["phase"]), ("s1", 1, event, phase))
                time.sleep(0.05)
            self.assertLess(max(latencies), LATENCY_LIMIT_S, latencies)
            self.assertEqual([m["seq"] for m in live.of("progress")], [1, 2, 3, 4])
            live_seqs = [m["live_seq"] for _t, m in live.seen]
            self.assertEqual(live_seqs, sorted(live_seqs))
            self.assertTrue(all(isinstance(m["server_time"], float) for _t, m in live.seen))

            # A malformed line, a duplicate and a jump: counted, ignored and reported as a gap before the record.
            _append(events, b"{broken\n", _event(3, "progress", "trace", ["lower"]),
                    _event(7, "progress", "trace", ["lower"], done=7))
            gap = live.until(lambda m: m["kind"] == "gap")
            self.assertEqual((gap["case_key"], gap["attempt"], gap["missing_from"], gap["missing_to"]),
                             ("s1", 1, 5, 6))
            after = live.until(lambda m: m["kind"] == "progress" and m["seq"] == 7)
            self.assertGreater(after["live_seq"], gap["live_seq"])
            state = self._state(server)
            [doc] = state["cases"]
            self.assertEqual(set(doc), CASE_KEYS)
            self.assertEqual((doc["case_key"], doc["case_id"], doc["legacy"], doc["archived"], doc["agents"],
                              doc["order"]), ("s1", "s1", False, False, ["A1"], 1))
            self.assertEqual([(v["version_id"], v["parent"], v["children"]) for v in doc["versions"]],
                             [("v1", None, [])])
            [attempt] = doc["attempts"]
            self.assertEqual(attempt["counters"], {"events": 5, "gaps": 1, "malformed": 1, "last_seq": 7})
            self.assertEqual((attempt["phase"], attempt["completed_phases"], attempt["last"]["done"],
                              attempt["status"], attempt["liveness"], attempt["result_state"]),
                             ("trace", ["lower"], 7, "running", "alive", "none"))
            self.assertIsNotNone(attempt["beat_t"])

            # A truncated end record is not an end until it parses.
            end_file = case.folder / "attempts" / "end-1.json"
            end_file.write_text('{"schema": "os-optics-kit.live.end", "exit_co', encoding="utf-8")
            time.sleep(0.5)
            attempt = _attempts(self._state(server), "s1")[1]
            self.assertEqual((attempt["status"], attempt["end"]), ("running", None))
            case.end(1, "v1", run_dir, events=7)
            end = live.until(lambda m: m["kind"] == "end")
            self.assertEqual((end["case_key"], end["attempt"], end["end"]["exit_code"]), ("s1", 1, 0))
            ended = live.until(lambda m: m["kind"] == "attempt" and m["data"]["status"] == "finished")
            self.assertGreater(ended["live_seq"], end["live_seq"])
            self.assertEqual(ended["data"]["result_state"], "none")  # it recorded no run of its own

            # The attempt's session: a geometry preview (its run directory has no run of its own), never a result.
            snap = live.until(lambda m: m["kind"] == "snapshot" and m["attempt"] == 1)
            self.assertEqual(snap["snapshot"]["result_mode"], "geometry_preview")
            self.assertFalse(snap["snapshot"]["is_current_result"])
            # Ended without a run, it has no session until a request pins it.
            envelope = self._envelope(server, "api/live/cases/s1/attempts/1/snapshot")
            self.assertIn(".s1.1.", envelope["server"]["instance_id"])
            snap_id = envelope["snapshot"]["snapshot_id"]
            for path in ("api/snapshot?stream=s1/1", "api/snapshot?stream=s1", "api/live/streams/s1/snapshot",
                         "api/live/streams/s1%2F1/snapshot"):
                status, same, _ = _http_get_status_json(f"{server.url}{path}")
                self.assertEqual((status, same["snapshot"]["snapshot_id"]), (200, snap_id), path)
            scene_url = f"{server.url}api/live/cases/s1/attempts/1/scene?snapshot_id={snap_id}"
            status, scene, headers = _http_get_status_json(scene_url)
            self.assertEqual((status, headers["x-viewer-snapshot-id"]), (200, snap_id))
            self.assertTrue(scene["parts"])
            status, _scene, _ = _http_get_status_json(f"{server.url}api/live/streams/s1/scene?snapshot_id={snap_id}")
            self.assertEqual(status, 200)
            status, err, _ = _http_get_status_json(f"{server.url}api/live/cases/s1/attempts/1/scene?snapshot_id=x")
            self.assertEqual((status, err["error"]["code"]), (409, "SNAPSHOT_SUPERSEDED"))
            status, _view, _ = _http_get_status_json(f"{server.url}engine-view/{snap_id}/view.json")
            self.assertEqual(status, 200)
            home_id = state["home"]["snapshot_id"]
            status, _scene, _ = _http_get_status_json(f"{server.url}api/live/home/scene?snapshot_id={home_id}")
            self.assertEqual(status, 200)
            attempt_sse = _SSEClient(server.host, server.port, "/api/events?stream=s1/1")
            self.addCleanup(attempt_sse.close)
            self.assertEqual(attempt_sse.events.get(timeout=10)[0], "state")

            # The case document and the version's Project copy.
            status, doc, _ = _http_get_status_json(f"{server.url}api/live/cases/s1")
            self.assertEqual((status, doc["case_key"], [a["attempt_key"] for a in doc["attempts"]]),
                             (200, "s1", ["s1/1"]))
            status, copy, headers = _http_get_bytes(f"{server.url}api/live/cases/s1/versions/v1/project")
            self.assertEqual((status, copy, headers["content-type"]),
                             (200, FAST_PROJECT.read_bytes(), "application/json; charset=utf-8"))

            # An attempt with no Project to show never gets a session: 503 for its snapshot, 404 for its scene.
            case.attempt(2, None, project=None, run_dir=tmp / "run2")
            live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 2)
            time.sleep(0.5)
            status, err, _ = _http_get_status_json(f"{server.url}api/live/cases/s1/attempts/2/snapshot")
            self.assertEqual((status, err["error"]["code"]), (503, "STREAM_SESSION_PENDING"))
            status, err, _ = _http_get_status_json(f"{server.url}api/live/cases/s1/attempts/2/scene")
            self.assertEqual((status, err["error"]["code"]), (404, "SCENE_UNAVAILABLE"))

            # Pages, unknown names and ids outside the grammars.
            status, page, _ = _http_get_bytes(server.url)
            self.assertEqual(page, (ROOT / "tools/os_optics_kit/viewer/assets/live.html").read_bytes())
            status, audit, _ = _http_get_bytes(f"{server.url}audit?stream=s1/1")
            self.assertIn(b"OS Optics Local Viewer", audit)
            for asset in ("live.css", "live.js", "live-scene.js", "live-director.js", "live-scene-worker.js"):
                self.assertEqual(_http_get_bytes(f"{server.url}assets/{asset}")[0], 200, asset)
            not_found = {
                "api/live/cases/nope": "CASE_NOT_FOUND", "api/live/cases/S1": "CASE_NOT_FOUND",
                "api/live/cases/~s1": "CASE_NOT_FOUND", "api/live/cases/..%2Fx": "CASE_NOT_FOUND",
                "api/live/cases/nope/attempts/1/scene": "CASE_NOT_FOUND",
                "api/live/cases/s1/attempts/9/scene": "ATTEMPT_NOT_FOUND",
                "api/live/cases/s1/attempts/01/snapshot": "ATTEMPT_NOT_FOUND",
                "api/live/cases/s1/attempts/x/snapshot": "ATTEMPT_NOT_FOUND",
                "api/live/cases/s1/versions/v9/project": "VERSION_NOT_FOUND",
                "api/live/cases/s1/versions/..%2Fcase/project": "VERSION_NOT_FOUND",
                "api/live/cases/nope/versions/v1/project": "CASE_NOT_FOUND",
                "api/live/cases/s1/attempts/1/other": "NOT_FOUND", "api/live/cases/s1/x": "NOT_FOUND",
                "api/live/streams/nope/scene": "STREAM_NOT_FOUND", "api/live/streams/nope/snapshot": "STREAM_NOT_FOUND",
                "api/snapshot?stream=nope": "STREAM_NOT_FOUND", "api/events?stream=nope": "STREAM_NOT_FOUND",
                "api/snapshot?stream=s1/9": "STREAM_NOT_FOUND", "api/snapshot?stream=s1/0": "STREAM_NOT_FOUND",
                "api/live/streams/..%2Fx/scene": "STREAM_NOT_FOUND", "api/live/streams/s1/other": "NOT_FOUND",
                "api/live/other": "NOT_FOUND",
            }
            for path, code in not_found.items():
                status, err, _ = _http_get_status_json(f"{server.url}{path}")
                self.assertEqual((status, err["error"]["code"]), (404, code), path)

            # Strictly read-only.
            for method in ("POST", "PUT", "DELETE", "PATCH"):
                for path in ("/", "/api/live/state", "/api/live/cases/s1", "/api/live/cases/s1/attempts/1/scene",
                             "/api/live/cases/s1/versions/v1/project", "/api/live/streams/s1/snapshot"):
                    status, body = _request(server.host, server.port, method, path)
                    self.assertEqual((status, body["error"]["code"]), (405, "METHOD_NOT_ALLOWED"), (method, path))
            self.assertEqual(sorted(p.name for p in (case.folder / "attempts").iterdir()),
                             ["1.json", "2.json", "beat-1.json", "end-1.json", "events-1.jsonl", "events-2.jsonl"])

    def test_classic_mode_is_unchanged(self):
        server = self._server(None)
        status, page, _ = _http_get_bytes(server.url)
        self.assertIn(b"OS Optics Local Viewer", page)
        for path in ("audit", "api/live/state", "api/live/cases/s", "api/live/streams/s/scene"):
            self.assertEqual(_http_get_status_json(f"{server.url}{path}")[0], 404, path)
        self.assertNotIn("live", server.startup_info())

    def test_liveness_lost_quiet_superseded_and_archived(self):
        with TempDir() as tmp:
            channel = tmp / "channel"
            data = FAST_PROJECT.read_bytes()
            # A case idle since long before the viewer started is archived: listed, no tab, no session.
            stale = time.time() - 30 * 3600
            old = _Case(channel, "old", created_t=stale)
            old.version("v1", 1, data)
            old.attempt(1, "v1", project=FAST_PROJECT, run_dir=tmp / "r-old", started_t=stale)
            old.end(1, "v1", tmp / "r-old")
            for path in [*old.folder.rglob("*"), old.folder]:
                os.utime(path, (stale, stale))

            case = _Case(channel, "c")
            case.version("v1", 1, data)
            case.version("v2", 2, data + b"\n", parent="v1")
            case.version("v3", 3, data + b"\n\n", parent="v1")
            dead = subprocess.Popen([sys.executable, "-c", "pass"])
            dead.wait()
            # 1: its wrapper ran on this machine and is gone: lost at once, whatever its heartbeat says.
            case.attempt(1, "v1", project=FAST_PROJECT, run_dir=tmp / "r1", host=socket.gethostname(),
                         wrapper_pid=dead.pid)
            case.beat(1)
            # 2: a quiet run on this machine: its wrapper lives and beats, the Engine reports nothing.
            case.attempt(2, "v3", project=FAST_PROJECT, run_dir=tmp / "r2", host=socket.gethostname(),
                         wrapper_pid=os.getpid())
            case.beat(2)
            # 6: the same host name in another process namespace (WSL beside Windows, a sandbox): its pid names
            # nothing here, so it is judged by its heartbeat, which is fresh.
            case.attempt(6, None, project=FAST_PROJECT, run_dir=tmp / "r6", host=socket.gethostname(),
                         wrapper_pid=dead.pid, namespace="linux:pid:[1]:another-boot")
            case.beat(6)
            # 3: a run on another machine that stops beating (with no version: written by a kit that could not
            # register it); 4 and 5: two attempts of v2 there that keep beating (the retry 5 supersedes 4).
            case.attempt(3, None, project=FAST_PROJECT, run_dir=tmp / "r3")
            case.attempt(4, "v2", project=None, run_dir=tmp / "r4")
            case.attempt(5, "v2", project=None, run_dir=tmp / "r5")
            for n in (3, 4, 5):
                case.beat(n)

            server = self._server(channel, lost_s=6.0)
            live = _Live(self._sse(server))
            state = self._state(server)
            self.assertEqual([(c["case_key"], c["archived"]) for c in state["cases"]], [("old", True), ("c", False)])
            attempts = _attempts(state, "c")
            self.assertEqual((attempts[1]["status"], attempts[1]["lost_reason"]), ("lost", "process-gone"))
            self.assertEqual((attempts[2]["status"], attempts[2]["liveness"]), ("running", "alive"))
            self.assertEqual((attempts[3]["status"], attempts[3]["liveness"]), ("running", "alive"))
            self.assertEqual((attempts[6]["status"], attempts[6]["liveness"]), ("running", "alive"))
            self.assertEqual([attempts[n]["superseded"] for n in (1, 2, 3, 4, 5)], [False, False, False, True, False])

            # Ten seconds later: 2, 4, 5 and 6 kept beating and stay running however quiet; 3 is lost.
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                for n in (2, 4, 5, 6):
                    case.beat(n)
                time.sleep(1.0)
            lost = live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 3 and m["data"]["status"] == "lost")
            self.assertEqual(lost["data"]["lost_reason"], "no-heartbeat")
            attempts = _attempts(self._state(server), "c")
            self.assertEqual([attempts[n]["status"] for n in (1, 2, 3, 4, 5, 6)],
                             ["lost", "running", "lost", "running", "running", "running"])
            self.assertEqual(attempts[2]["counters"]["events"], 0)
            self.assertFalse(any(m["attempt"] in (2, 4, 5, 6) and m["data"]["status"] != "running"
                                 for m in live.of("attempt", "c")))
            # A preview session per running attempt, of its version's copy (2: v3, 4 and 5: v2; 6 has no version,
            # so its own Project); none for a lost attempt or an archived case.
            hub = server.live_hub
            assert hub is not None
            expected = ["project.json", "v2.project.json", "v2.project.json", "v3.project.json"]
            deadline = time.monotonic() + 30
            while sorted(s.spec.input_path.name for s in hub.sessions()) != expected and time.monotonic() < deadline:
                time.sleep(0.2)
            self.assertEqual(sorted(s.spec.input_path.name for s in hub.sessions()), expected)

            # The end record wins over a lost verdict; a new attempt brings the archived case back.
            case.end(1, "v1", tmp / "r1", exit_code=130)
            live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 1 and m["data"]["status"] == "cancelled")
            old.attempt(2, "v1", project=FAST_PROJECT, run_dir=tmp / "r-old2")
            back = live.until(lambda m: m["kind"] == "case" and m["case_key"] == "old" and not m["case"]["archived"])
            self.assertEqual(back["case"]["order"], 1)

    def test_parallel_branches_retry_and_restart(self):
        with TempDir() as tmp:
            channel = tmp / "channel"
            server = self._server(channel)
            live = _Live(self._sse(server))

            # v1, then two branches of it running at the same time, then a retry of one branch.
            first = _live_run(FAST_PROJECT, tmp / "r1", channel, "zoom", "--case-title", "Zoom", "--agent", "A1")
            _out, err = first.communicate(timeout=300)
            self.assertEqual(_identity(err)["version"], "v1")
            branch = {"a": _edited(tmp, "zoom-a.json", 1.0), "b": _edited(tmp, "zoom-b.json", 2.0)}
            runs = [_live_run(branch["a"], tmp / "ra", channel, "zoom", "--parent", "v1", "--agent", "A1"),
                    _live_run(branch["b"], tmp / "rb", channel, "zoom", "--parent", "v1", "--agent", "A2")]
            run_dirs, versions = {1: tmp / "r1"}, {1: "v1"}
            for proc, name in zip(runs, "ab"):
                _out, err = proc.communicate(timeout=300)
                self.assertIn(proc.returncode, (0, 1, 2, 3), err)
                found = _identity(err)
                self.assertEqual(found["parent"], "v1")
                run_dirs[found["attempt"]], versions[found["attempt"]] = tmp / f"r{name}", found["version"]
            self.assertEqual(sorted(run_dirs), [1, 2, 3])
            self.assertEqual(sorted(versions.values()), ["v1", "v2", "v3"])
            retried = "a" if run_dirs[2] == tmp / "ra" else "b"
            retry = _live_run(branch[retried], tmp / "rr", channel, "zoom")
            _out, err = retry.communicate(timeout=300)
            found = _identity(err)
            self.assertEqual((found["version"], found["attempt"], found["created"]), (versions[2], 4, False))
            run_dirs[4], versions[4] = tmp / "rr", versions[2]

            for n in (1, 2, 3, 4):
                live.until(lambda m, n=n: m["kind"] == "end" and m["attempt"] == n, timeout=60)
            state = self._wait_state(server, lambda s: all(a["result_state"] == "verified"
                                                           for a in _attempts(s, "zoom").values()))

            # The two branches ran at the same time, each with its own ordered progress and its own end.
            starts: dict[int, int] = {}
            for m in live.of("attempt", "zoom"):
                starts.setdefault(m["attempt"], m["live_seq"])
            ends = {m["attempt"]: m["live_seq"] for m in live.of("end", "zoom")}
            self.assertLess(max(starts[2], starts[3]), min(ends[2], ends[3]))
            for n in (1, 2, 3, 4):
                progress = live.of("progress", "zoom", n)
                self.assertEqual([m["seq"] for m in progress], list(range(1, len(progress) + 1)))
                self.assertGreater(len(progress), 3)
                self.assertTrue(all(starts[n] < m["live_seq"] < ends[n] for m in progress))
            [case] = state["cases"]
            self.assertEqual((case["title"], sorted(case["agents"])), ("Zoom", ["A1", "A2"]))
            self.assertEqual([(v["version_id"], v["parent"], v["children"]) for v in case["versions"]],
                             [("v1", None, ["v2", "v3"]), ("v2", "v1", []), ("v3", "v1", [])])
            attempts = _attempts(state, "zoom")
            for n in (1, 2, 3, 4):
                self.assertEqual((attempts[n]["version_id"], attempts[n]["status"], attempts[n]["superseded"]),
                                 (versions[n], "finished", False))
                self.assertTrue(attempts[n]["snapshot"]["is_current_result"], n)
                self.assertEqual(Path(attempts[n]["run_dir"]), run_dirs[n].resolve())

            # Every result is reachable on its own: each attempt's session shows its own run directory.
            def every_result_reachable(srv: LocalViewerServer) -> None:
                for n in (1, 2, 3, 4):
                    for path in (f"api/live/cases/zoom/attempts/{n}/snapshot", f"api/snapshot?stream=zoom/{n}"):
                        envelope = self._envelope(srv, path)
                        self.assertEqual(Path(envelope["snapshot"]["source"]["run_dir"]), run_dirs[n].resolve(), path)
                        self.assertEqual(envelope["snapshot"]["result_mode"], "computed_run")
                    self.assertEqual(_http_get_bytes(f"{srv.url}audit?stream=zoom/{n}")[0], 200)
                # The case key names its newest result: the retry.
                self.assertEqual(self._run_dir_of(srv, "api/snapshot?stream=zoom"), run_dirs[4].resolve())

            every_result_reachable(server)

            # A restarted viewer verifies every recorded result again and reaches each one on its own.
            server.close()
            again = self._server(channel)
            state = self._wait_state(again, lambda s: all(a["result_state"] == "verified" and a["snapshot"].get("spots")
                                                          for a in _attempts(s, "zoom").values()))
            for n, attempt in _attempts(state, "zoom").items():
                self.assertTrue(attempt["snapshot"]["is_current_result"], n)
                self.assertTrue(attempt["snapshot"]["targets"], n)
            every_result_reachable(again)

    def test_a_result_belongs_to_the_attempt_that_wrote_it(self):
        with TempDir() as tmp:
            channel, run = tmp / "channel", tmp / "run"
            server = self._server(channel)
            live = _Live(self._sse(server))
            first = _live_run(FAST_PROJECT, run, channel, "zoom")
            first.communicate(timeout=300)
            result = live.until(lambda m: m["kind"] == "snapshot" and m["attempt"] == 1
                                and m["snapshot"]["is_current_result"], timeout=60)
            live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 1
                       and m["data"]["result_state"] == "verified")
            # The accepted result's spot diagrams follow from its own run directory: the run's pupil rays on its plane.
            spotted = live.until(lambda m: m["kind"] == "snapshot" and m["attempt"] == 1
                                 and m["snapshot"].get("spots"), timeout=60)
            self.assertEqual(spotted["snapshot"]["snapshot_id"], result["snapshot"]["snapshot_id"])
            for field in spotted["snapshot"]["spots"]:
                self.assertEqual(field["observation_id"], "image")
                self.assertTrue(field["rays"] and all(ray["points"] for ray in field["rays"]))
            end1 = json.loads((channel / "designs/zoom/attempts/end-1.json").read_text(encoding="utf-8"))
            self.assertEqual(end1["run_manifest"]["sha256"],
                             hashlib.sha256((run / "manifest.json").read_bytes()).hexdigest())

            # Attempt 2 stops before it writes anything (a memory limit): the run there is not its result.
            second = _live_run(FAST_PROJECT, run, channel, "zoom", "--", "--max-memory-mib", "1")
            second.communicate(timeout=300)
            end2 = live.until(lambda m: m["kind"] == "end" and m["attempt"] == 2)
            self.assertIsNone(end2["end"]["run_manifest"])
            time.sleep(1.5)
            attempts = _attempts(self._state(server), "zoom")
            self.assertEqual((attempts[2]["result_state"], attempts[1]["result_state"]), ("none", "verified"))
            self.assertFalse((attempts[2]["snapshot"] or {}).get("is_current_result"))
            self.assertFalse(any(m["attempt"] == 2 and m["snapshot"]["is_current_result"]
                                 for m in live.of("snapshot", "zoom")))
            # The case shows its newest verified result: attempt 1's.
            self.assertEqual(self._run_dir_of(server, "api/snapshot?stream=zoom"), run.resolve())

            # Another process writes a different run into the same directory (an agent's plain run of an edited
            # Project): attempt 1's result is replaced, and the newcomer is nobody's result.
            edited = _edited(tmp, "edited.json", 1.0)
            plain = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(edited), "--out-dir",
                                    str(run)], capture_output=True, text=True, timeout=300)
            self.assertIn(plain.returncode, (0, 1, 2), plain.stderr)
            replaced = live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 1
                                  and m["data"]["result_state"] == "replaced", timeout=10)
            self.assertFalse(replaced["data"]["snapshot"]["is_current_result"])
            self.assertNotIn("spots", replaced["data"]["snapshot"])
            time.sleep(1.0)
            attempts = _attempts(self._state(server), "zoom")
            self.assertEqual(attempts[1]["result_state"], "replaced")
            self.assertFalse(any(a["snapshot"] and a["snapshot"]["is_current_result"] for a in attempts.values()))

            # A restarted viewer agrees.
            server.close()
            again = self._server(channel)
            time.sleep(1.0)
            attempts = _attempts(self._state(again), "zoom")
            self.assertEqual((attempts[1]["result_state"], attempts[2]["result_state"]), ("replaced", "none"))

    def test_streams_of_earlier_kits(self):
        with TempDir() as tmp:
            channel = tmp / "channel"
            # Two attempts of one stream as an earlier kit wrote them, each with its own run, then a case this kit
            # writes under the same id.
            for n in (1, 2):
                writer = ChannelWriter(channel, "zoom")
                writer.begin({"label": "zoom", "agent": "A9", "project_name": "Zoom (old)",
                              "project": FAST_PROJECT.as_posix(),
                              "project_sha256": hashlib.sha256(FAST_PROJECT.read_bytes()).hexdigest(),
                              "run_dir": (tmp / f"old{n}").as_posix(), "started_at": _iso(time.time()), "pid": 1})
                done = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(FAST_PROJECT),
                                       "--out-dir", str(tmp / f"old{n}")], capture_output=True, text=True, timeout=300)
                self.assertIn(done.returncode, (0, 1, 2, 3), done.stderr)
                writer.end(exit_code=done.returncode, run_dir=(tmp / f"old{n}").as_posix(), execution_outcome=None,
                           run_manifest=file_identity(tmp / f"old{n}" / "manifest.json"))
            new = _live_run(FAST_PROJECT, tmp / "new", channel, "zoom")
            new.communicate(timeout=300)

            server = self._server(channel)
            state = self._wait_state(server, lambda s: all(a["result_state"] == "verified"
                                                           for c in s["cases"] for a in c["attempts"]))
            self.assertEqual([c["case_key"] for c in state["cases"]], ["~zoom", "zoom"])
            legacy = state["cases"][0]
            self.assertEqual((legacy["case_id"], legacy["legacy"], legacy["title"], legacy["versions"],
                              legacy["agents"]), ("zoom", True, "Zoom (old)", [], ["A9"]))
            self.assertEqual([(a["attempt_key"], a["version_id"], a["status"]) for a in legacy["attempts"]],
                             [("~zoom/1", None, "finished"), ("~zoom/2", None, "finished")])
            for n in (1, 2):
                self.assertEqual(self._run_dir_of(server, f"api/live/cases/~zoom/attempts/{n}/snapshot"),
                                 (tmp / f"old{n}").resolve())
                self.assertEqual(self._run_dir_of(server, f"api/snapshot?stream=%7Ezoom/{n}"),
                                 (tmp / f"old{n}").resolve())
            # A plain id names the case being written (after an upgrade the earlier stream has the same id); the
            # earlier stream is ~id, or the plain id when no case has it.
            self.assertEqual(self._run_dir_of(server, "api/snapshot?stream=zoom"), (tmp / "new").resolve())
            self.assertEqual(self._run_dir_of(server, "api/live/streams/zoom/snapshot"), (tmp / "new").resolve())
            self.assertEqual(self._run_dir_of(server, "api/snapshot?stream=zoom/1"), (tmp / "new").resolve())
            lone = ChannelWriter(channel, "lone")
            lone.begin({"label": "lone", "project": FAST_PROJECT.as_posix(), "run_dir": (tmp / "old1").as_posix(),
                        "started_at": _iso(time.time()), "pid": 1})
            lone.end(exit_code=0, run_dir=(tmp / "old1").as_posix(), execution_outcome=None,
                     run_manifest=file_identity(tmp / "old1" / "manifest.json"))
            self._wait_state(server, lambda s: any(c["case_key"] == "~lone" for c in s["cases"]))
            for path in ("api/snapshot?stream=lone", "api/live/streams/lone/snapshot"):
                self.assertEqual(self._run_dir_of(server, path), (tmp / "old1").resolve(), path)
            status, err, _ = _http_get_status_json(f"{server.url}api/live/cases/~zoom/versions/v1/project")
            self.assertEqual((status, err["error"]["code"]), (404, "VERSION_NOT_FOUND"))
            self.assertEqual(sorted(p.name for p in (channel / "streams" / "zoom").iterdir()),
                             ["end-1.json", "end-2.json", "events-1.jsonl", "events-2.jsonl", "stream.json"])

    def test_a_running_preview_shows_its_version_not_later_edits(self):
        """The agent edits its Project file while its attempt runs: the attempt's preview keeps showing the version
        the attempt registered (the channel's copy), never the edited file."""
        with TempDir() as tmp:
            project = tmp / "p.json"
            project.write_bytes(FAST_PROJECT.read_bytes())
            case = _Case(tmp / "channel", "z")
            case.version("v1", 1, project.read_bytes())
            case.attempt(1, "v1", project=project, run_dir=tmp / "run")
            case.beat(1)
            home = ViewerSession(resolve_target(FAST_PROJECT), poll_interval=0.2)
            home.load_initial()
            self.addCleanup(home.close)
            hub = LiveHub(tmp / "channel", home, stream_poll_interval=0.2)
            self.addCleanup(hub.close)
            hub.start()
            deadline = time.monotonic() + 60
            while True:
                session = hub.attempt_session("z", 1, pin=False)[1]
                envelope = session.state.envelope() if session is not None else {}
                if envelope.get("status") == "ok" or time.monotonic() > deadline:
                    break
                case.beat(1)
                time.sleep(0.2)
            assert session is not None
            self.assertEqual(envelope.get("status"), "ok", envelope)
            self.assertEqual(session.spec.input_path, case.folder / "versions" / "v1.project.json")
            before = json.dumps(envelope["snapshot"])
            edited = _edited(tmp, "p.json", 7.25)  # rewritten in place, as an agent's next edit would
            marker = json.dumps(json.loads(edited.read_text(encoding="utf-8"))["observations"][0]["pose"])
            for _ in range(10):  # well past the session's poll interval
                case.beat(1)
                time.sleep(0.3)
            self.assertIs(hub.attempt_session("z", 1, pin=False)[1], session)
            after = session.state.envelope()
            self.assertEqual((after.get("status"), after.get("revision")), ("ok", envelope.get("revision")))
            self.assertEqual(json.dumps(after["snapshot"]), before)
            self.assertNotIn(marker, json.dumps(after["snapshot"]))

    def test_view_live_command(self):
        with TempDir() as tmp:
            channel = tmp / "channel"
            env = {**os.environ, "OPENSCI_CATALOG_CHECK_INTERVAL": "0", "OS_OPTICS_KIT_LIVE_CHANNEL": str(channel),
                   "OS_OPTICS_KIT_LIVE_LOST_S": "7"}
            for args, expected in (([], channel), (["--channel", str(tmp / "other")], tmp / "other")):
                proc = subprocess.Popen([sys.executable, *KIT, "view", str(FAST_PROJECT), "--live", "--no-open", *args],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
                try:
                    ready = json.loads(proc.stdout.readline())
                    self.assertEqual(ready["live"], {"channel": expected.resolve().as_posix(), "url": ready["url"]})
                    status, state, _ = _http_get_status_json(f"{ready['url']}api/live/state")
                    self.assertEqual((status, state["schema"], state["schema_version"]), (200, STATE_SCHEMA, 2))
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
