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
import re
import shlex
import socket
import subprocess
import sys
import time
import unittest

from os_optics_kit.live import registry
from os_optics_kit.live.channel import ChannelWriter, atomic_write_json, file_identity
from os_optics_kit.live.hub import LiveHub, run_binding
from os_optics_kit.study.store import process_state
from os_optics_kit.viewer import LocalViewerServer, ViewerSession, resolve_target
from tests.test_viewer import _http_get_bytes, _http_get_status_json, _SSEClient
from tests.workflow_fixtures import KIT, ROOT, TempDir, quiet_environment, requires_engine

FAST_PROJECT = ROOT / "cases" / "three-group-zoom" / "project.json"  # about 1.3 s per run
LASER_PROJECT = ROOT / "cases" / "ideal-lens-focus" / "project.json"  # one 532 nm beam
LATENCY_LIMIT_S = 1.0
STATE_SCHEMA = "os-optics-kit.live.state"
CASE_KEYS = {"case_key", "case_id", "legacy", "archived", "title", "created_at", "created_t", "order", "agents",
             "sessions", "created_session", "current_version", "current_set_at", "versions", "attempts", "design",
             "designs", "solution", "solutions", "scene_style"}
ATTEMPT_KEYS = {"attempt_key", "attempt", "version_id", "label", "agent", "session", "design", "variant", "solution",
                "project",
                "run_dir", "started_at",
                "started_t", "compute_budget", "wavelengths_nm", "changes", "engine_args", "activity", "status",
                "liveness",
                "lost_reason", "superseded", "phase", "completed_phases", "last", "counters", "first_t", "last_t",
                "beat_t", "end", "finished_t", "snapshot", "result_state", "result_reasons", "node_id",
                # a script's evaluations (live.provider): count, best so far, its steps
                "evaluations", "best", "bests", "targets_assessed"}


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
        atomic_write_json(self.folder / "versions" / f"{version_id}.json", {
            "schema": "os-optics-kit.live.version", "schema_version": 1, "case_id": self.case_id,
            "version_id": version_id, "number": number, "parent": parent,
            "parent_basis": "explicit" if parent else "root", "document_sha256": registry.document_digest(project_bytes),
            "project_sha256": hashlib.sha256(project_bytes).hexdigest(),
            "project": None, "project_copy": f"versions/{version_id}.project.json", "label": None, "agent": None,
            "created_at": _iso(t), "created_t": t, "changes": None})
        atomic_write_json(self.folder / "current.json", {
            "schema": "os-optics-kit.live.current", "schema_version": 1, "case_id": self.case_id,
            "version_id": version_id, "set_at": _iso(t), "set_t": t, "by": None, "reason": "run"})

    def attempt(self, n: int, version_id: str | None, *, project: Path | None, run_dir: Path, host: str = "elsewhere",
                wrapper_pid: int | None = None, started_t: float | None = None, agent: str | None = None,
                namespace: str | None = None, project_bytes: bytes | None = None, node_id: str | None = None) -> Path:
        """``namespace``: the process namespace its wrapper ran in (default: this process's, as ``live run``);
        ``project_bytes``: the bytes it registered (default: the Project file's); ``node_id``: the design-tree node it
        links (``view --tree``)."""
        t = time.time() if started_t is None else started_t
        data = project_bytes if project_bytes is not None else project.read_bytes() if project is not None else b""
        events = self.folder / "attempts" / f"events-{n}.jsonl"
        atomic_write_json(self.folder / "attempts" / f"{n}.json", {
            "schema": "os-optics-kit.live.attempt", "schema_version": 1, "case_id": self.case_id, "attempt": n,
            "version_id": version_id, "label": None, "agent": agent,
            "project": project.as_posix() if project is not None else None,
            "project_sha256": hashlib.sha256(data).hexdigest(), "document_sha256": registry.document_digest(data),
            "engine_project": project.as_posix() if project is not None else None,
            "run_dir": run_dir.as_posix(), "started_at": _iso(t), "started_t": t, "pid": None,
            "wrapper_pid": wrapper_pid, "host": host,
            "process_namespace": registry.process_namespace() if namespace is None else namespace,
            "process_started": process_state(wrapper_pid)[1] if wrapper_pid else None, "compute_budget": None,
            "wavelengths_nm": [], "changes": None, "engine_args": [], **({"node_id": node_id} if node_id else {})})
        events.touch()
        return events

    def beat(self, n: int) -> None:
        atomic_write_json(self.folder / "attempts" / f"beat-{n}.json", {"t": time.time(), "wrapper_pid": 1})

    def end(self, n: int, version_id: str | None, run_dir: Path, *, exit_code: int = 0, events: int = 0,
            recorded: bool = False, binding: dict | None = None) -> None:
        """``recorded``: the end names the manifest the run directory holds now, with ``run_project_sha256`` and
        ``input_binding`` against this attempt's registered Project ("exact": the run's project.json holds its bytes
        or, canonically formatted by the Engine, its document); ``binding`` overrides those two fields (``{}``: an
        earlier wrapper's end without them)."""
        t = time.time()
        manifest = file_identity(run_dir / "manifest.json") if recorded else None
        if manifest is not None:
            registered = json.loads((self.folder / "attempts" / f"{n}.json").read_text(encoding="utf-8"))
            data = (run_dir / "project.json").read_bytes()
            exact = (hashlib.sha256(data).hexdigest() == registered["project_sha256"]
                     or registry.document_digest(data) == registered["document_sha256"])
            fields: dict = {"run_project_sha256": hashlib.sha256(data).hexdigest(),
                            "input_binding": "exact" if exact else "changed"}
        else:
            fields = {"run_project_sha256": None, "input_binding": None}
        if binding is not None:
            fields = binding
        atomic_write_json(self.folder / "attempts" / f"end-{n}.json", {
            "schema": "os-optics-kit.live.end", "schema_version": 1, "case_id": self.case_id,
            "version_id": version_id, "attempt": n, "exit_code": exit_code, "finished_at": _iso(t), "finished_t": t,
            "run_dir": run_dir.as_posix(), "execution_outcome": None, "run_manifest": manifest, "events": events,
            **fields})


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _engine_run(project: Path, run_dir: Path) -> None:
    """A real Engine run (``os-optics project run``: the run's project.json holds the file's exact bytes)."""
    done = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(project), "--out-dir",
                           str(run_dir)], capture_output=True, text=True, timeout=300)
    assert done.returncode in (0, 1, 2, 3), done.stderr


def _pair(tmp: Path) -> tuple[Path, Path]:
    """The reviewer's two revisions: a 532 nm Project and the same Project at 633 nm."""
    p532 = tmp / "p532.json"
    p532.write_bytes(LASER_PROJECT.read_bytes())
    document = json.loads(LASER_PROJECT.read_text(encoding="utf-8"))

    def retune(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "wavelength_nm" and value == 532.0:
                    node[key] = 633.0
                else:
                    retune(value)
        elif isinstance(node, list):
            for item in node:
                retune(item)

    retune(document)
    p633 = tmp / "p633.json"
    p633.write_text(json.dumps(document, indent=2), encoding="utf-8")
    assert b"633" in p633.read_bytes() and p532.read_bytes() != p633.read_bytes()
    return p532, p633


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


def outdate(run_dir: Path) -> None:
    """Makes the run one of another Engine build that read the Project otherwise (in its Local Validation record):
    HISTORICAL for the installed Engine."""
    path = run_dir / "local_validation.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["input_hash"]["digest"] = hashlib.sha256(b"another Engine input").hexdigest()
    record["runtime"]["engine_build_id"] = "0.18.0+0000000000000000"
    path.write_text(json.dumps(record), encoding="utf-8")


def _attempts(state: dict, case_key: str) -> dict[int, dict]:
    case = next(c for c in state["cases"] if c["case_key"] == case_key)
    return {a["attempt"]: a for a in case["attempts"]}


def _command_words(command: str) -> list[str]:
    """The words of a command line the Viewer gives for this machine's shell (``hub._command_line``): POSIX shell
    quoting, or on Windows the quoting of ``subprocess.list2cmdline``, read back as Windows itself reads it."""
    if os.name != "nt":
        return shlex.split(command)
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.WinDLL("shell32")  # type: ignore[attr-defined]
    kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    shell32.CommandLineToArgvW.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int))
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    count = ctypes.c_int()
    argv = shell32.CommandLineToArgvW(command, ctypes.byref(count))
    try:
        return [argv[index] for index in range(count.value)]
    finally:
        kernel32.LocalFree(argv)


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
            self.assertNotIn("receivers", scene)
            status, enriched, headers = _http_get_status_json(scene_url + "&receivers=1")
            self.assertEqual((status, headers["x-viewer-snapshot-id"]), (200, snap_id))
            self.assertTrue(enriched.pop("receivers"))
            self.assertEqual(scene, enriched)  # same cached scene, with the requested design frames alongside it
            self.assertNotIn("receivers", _http_get_status_json(scene_url)[1])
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

            # An attempt with no Project to show never gets a session: its snapshot says so for good (not the 503 of
            # one that is still being built), and it has no scene and nothing to run again.
            case.attempt(2, None, project=None, run_dir=tmp / "run2")
            live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 2)
            time.sleep(0.5)
            for leaf in ("snapshot", "recompute"):
                status, err, _ = _http_get_status_json(f"{server.url}api/live/cases/s1/attempts/2/{leaf}")
                self.assertEqual((status, err["error"]["code"]), (404, "PROJECT_UNAVAILABLE"), leaf)
            status, err, _ = _http_get_status_json(f"{server.url}api/live/cases/s1/attempts/2/scene")
            self.assertEqual((status, err["error"]["code"]), (404, "SCENE_UNAVAILABLE"))

            # Pages, unknown names and ids outside the grammars.
            status, page, _ = _http_get_bytes(server.url)
            self.assertEqual(page, (ROOT / "tools/os_optics_kit/viewer/assets/live.html").read_bytes())
            status, audit, _ = _http_get_bytes(f"{server.url}audit?stream=s1/1")
            self.assertIn(b"OS Optics Local Viewer", audit)
            # every script and style sheet the page names is served (the CSP allows only same-origin assets, and
            # the server serves only its whitelist)
            named = re.findall(rb'(?:src|href)="/assets/([\w.-]+)"', page)
            self.assertIn(b"live-settings.js", named)
            for asset in {"live-appearance.json", "live-instruments.json", "live-scene-worker.js",
                          *(n.decode() for n in named if n != b"three.bundle.js")}:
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

    def _preview_of(self, server: LocalViewerServer, path: str, copy: Path) -> dict:
        """The envelope of ``path``: a geometry preview of the version copy ``copy``, never a run."""
        envelope = self._envelope(server, path)
        source = envelope["snapshot"]["source"]
        self.assertEqual((envelope["snapshot"]["result_mode"], source["input_path"], source["run_dir"]),
                         ("geometry_preview", copy.as_posix(), None), path)
        return envelope

    def test_a_run_of_other_project_content_is_never_the_versions_result(self):
        """The review's case: an attempt of v1 (the 532 nm bytes) whose run directory holds a real run of the 633 nm
        revision. Whatever its end record says (nothing, a wrong "exact", "changed"), the run is other-input: never
        verified, never a run session or snapshot, never what the case shows; its routes serve v1's preview."""
        with TempDir() as tmp:
            channel = tmp / "channel"
            p532, p633 = _pair(tmp)
            run633, run532, good = tmp / "run633", tmp / "run532", tmp / "good"
            _engine_run(p633, run633)
            _engine_run(p532, run532)
            _engine_run(p532, good)
            sha532 = _sha256(p532)
            self.assertEqual((_sha256(run532 / "project.json"), _sha256(good / "project.json")), (sha532, sha532))
            self.assertNotEqual(_sha256(run633 / "project.json"), sha532)
            case = _Case(channel, "r")
            case.version("v1", 1, p532.read_bytes())
            copy = case.folder / "versions" / "v1.project.json"
            # 1 failed before running; 2-4 name the 633 nm run (an earlier wrapper's end without the binding
            # fields, a lying "exact", the truthful "changed"); 5 names a run of its own bytes, but its end says the
            # Engine read other content, whose bytes the directory no longer holds ("changed" alone decides).
            runs = {1: tmp / "none", 2: run633, 3: run633, 4: run633, 5: run532}
            ends = {2: {}, 3: {"run_project_sha256": sha532, "input_binding": "exact"},
                    4: {"run_project_sha256": _sha256(run633 / "project.json"), "input_binding": "changed"},
                    5: {"run_project_sha256": _sha256(run633 / "project.json"), "input_binding": "changed"}}
            for n, run_dir in runs.items():
                case.attempt(n, "v1", project=p532, run_dir=run_dir)
                case.beat(n)

            server = self._server(channel)
            live = _Live(self._sse(server))
            live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 5)
            case.end(1, "v1", runs[1], exit_code=4)
            for n in (2, 3, 4, 5):
                case.end(n, "v1", runs[n], recorded=True, binding=ends[n])
            for n in (2, 3, 4, 5):
                live.until(lambda m, n=n: m["kind"] == "attempt" and m["attempt"] == n
                           and m["data"]["result_state"] == "other-input")
            time.sleep(2.0)  # the background verifier and the liveness pass had their turns

            def never_a_result(srv: LocalViewerServer, seen: list[dict], shows: int = 1) -> None:
                attempts = _attempts(self._state(srv), "r")
                self.assertEqual([attempts[n]["result_state"] for n in (1, 2, 3, 4, 5)],
                                 ["none", "other-input", "other-input", "other-input", "other-input"])
                self.assertFalse(any((attempts[n]["snapshot"] or {}).get("is_current_result") for n in range(1, 6)))
                self.assertFalse(any(m["kind"] == "attempt" and m["attempt"] in (2, 3, 4, 5)
                                     and m["data"]["result_state"] in ("pending", "verified") for m in seen))
                self.assertFalse(any(m["kind"] == "snapshot" and m["attempt"] in (2, 3, 4, 5)
                                     and m["snapshot"]["is_current_result"] for m in seen))
                # Its routes serve v1's preview (pinned on request), never the run of the other content.
                for n in (2, 3, 4, 5):
                    for path in (f"api/live/cases/r/attempts/{n}/snapshot", f"api/snapshot?stream=r/{n}"):
                        envelope = self._preview_of(srv, path, copy)
                        self.assertNotIn(runs[n].as_posix(), json.dumps(envelope))
                    snap_id = self._envelope(srv, f"api/live/cases/r/attempts/{n}/snapshot")["snapshot"]["snapshot_id"]
                    status, scene, _ = _http_get_status_json(
                        f"{srv.url}api/live/cases/r/attempts/{n}/scene?snapshot_id={snap_id}")
                    self.assertEqual(status, 200)
                    self.assertTrue(scene["parts"])
                    self.assertEqual(_http_get_bytes(f"{srv.url}audit?stream=r/{n}")[0], 200)
                hub = srv.live_hub
                assert hub is not None
                self.assertFalse([s.spec.run_dir for s in hub.sessions()
                                  if s.spec.run_dir is not None and s.spec.run_dir.name in ("run633", "run532")])
                # The case shows its newest result, else its newest attempt that is not a run of other content.
                self.assertEqual(hub.resolve("r"), ("r", shows))

            never_a_result(server, [m for _t, m in live.seen])
            self._preview_of(server, "api/snapshot?stream=r", copy)
            # A restarted viewer reads the same ends the same way.
            server.close()
            again = self._server(channel)
            live = _Live(self._sse(again))
            never_a_result(again, [])

            # (b) A run bound to its bytes is still verified, and becomes what the case shows.
            case.attempt(6, "v1", project=p532, run_dir=good)
            case.end(6, "v1", good, recorded=True)
            self._wait_state(again, lambda s: _attempts(s, "r").get(6, {}).get("result_state") == "verified")
            self.assertEqual(self._run_dir_of(again, "api/snapshot?stream=r"), good.resolve())
            never_a_result(again, [m for _t, m in live.seen], shows=6)

            # Its project.json rewritten in place (the manifest unchanged): bound again, now other content.
            (good / "project.json").write_bytes(p633.read_bytes())
            gone = live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 6
                              and m["data"]["result_state"] == "other-input", timeout=10)
            self.assertFalse(gone["data"]["snapshot"]["is_current_result"])
            self.assertNotIn("spots", gone["data"]["snapshot"])
            self._preview_of(again, "api/live/cases/r/attempts/6/snapshot", copy)
            self.assertEqual(again.live_hub.resolve("r") if again.live_hub else None, ("r", 1))

    def test_a_project_the_engine_rewrites_is_still_its_versions_result(self):
        """The Engine writes the Project it ran in its own form (defaults, numbers as it holds them), which neither the
        input's bytes nor its document digest match for a hand-written file. ``live run`` binds the run to the
        registered bytes by the Engine's reading of them; the viewer and ``live case`` accept that one verdict alike:
        the result is verified and recorded, never other-input."""
        with TempDir() as tmp:
            doc = json.loads(LASER_PROJECT.read_text(encoding="utf-8"))
            doc["environment"]["temperature_c"] = "20.0"  # the Engine writes "20"
            project = tmp / "hand.json"
            project.write_text(json.dumps(doc, indent=3), encoding="utf-8")
            channel = tmp / "channel"
            server = self._server(channel)
            proc = _live_run(project, tmp / "run", channel, "hand")
            _out, err = proc.communicate(timeout=300)
            self.assertEqual(proc.returncode, 0, err)
            self.assertNotIn("LIVE_INPUT_CHANGED", err)
            ran = (tmp / "run" / "project.json").read_bytes()
            self.assertNotEqual(registry.document_digest(ran), registry.document_digest(project.read_bytes()))
            end = registry.read_end(channel, "hand", 1)
            self.assertEqual((end["input_binding"], end["run_project_sha256"]),
                             ("exact", hashlib.sha256(ran).hexdigest()))
            state = self._wait_state(server, lambda s: _attempts(s, "hand").get(1, {}).get("result_state")
                                     not in (None, "pending"))
            self.assertEqual(_attempts(state, "hand")[1]["result_state"], "verified")
            self.assertEqual(registry.result_state(end, (tmp / "run").as_posix(),
                                                   registry.read_attempt(channel, "hand", 1)), "recorded")
            [entry] = registry.case_attempts(channel, "hand")
            self.assertEqual(registry.case_tree(channel, "hand")["case"]["versions"][0]["attempts"][0]["result"],
                             "recorded", entry)

    def test_two_attempts_sharing_a_run_directory(self):
        """Sequential reuse of one out-dir: the earlier result is replaced, the later verified. Two revisions racing
        on one out-dir, the earlier's end naming the later's manifest: the earlier is other-input, not verified."""
        with TempDir() as tmp:
            channel = tmp / "channel"
            p532, p633 = _pair(tmp)
            case = _Case(channel, "s")
            case.version("v1", 1, p532.read_bytes())
            case.version("v2", 2, p633.read_bytes(), parent="v1")
            server = self._server(channel)
            live = _Live(self._sse(server))

            shared = tmp / "shared"
            case.attempt(1, "v1", project=p532, run_dir=shared)
            _engine_run(p532, shared)
            case.end(1, "v1", shared, recorded=True)
            live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 1
                       and m["data"]["result_state"] == "verified", timeout=60)
            case.attempt(2, "v2", project=p633, run_dir=shared)
            _engine_run(p633, shared)
            case.end(2, "v2", shared, recorded=True)
            live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 1
                       and m["data"]["result_state"] == "replaced", timeout=10)
            live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 2
                       and m["data"]["result_state"] == "verified", timeout=60)

            race = tmp / "race"
            case.attempt(3, "v1", project=p532, run_dir=race)
            case.attempt(4, "v2", project=p633, run_dir=race)
            _engine_run(p532, race)
            _engine_run(p633, race)  # the later run overwrote the directory before the earlier's wrapper looked
            case.end(3, "v1", race, recorded=True, binding={})  # an end without the binding fields
            case.end(4, "v2", race, recorded=True)
            live.until(lambda m: m["kind"] == "attempt" and m["attempt"] == 4
                       and m["data"]["result_state"] == "verified", timeout=60)
            time.sleep(1.5)
            attempts = _attempts(self._state(server), "s")
            self.assertEqual([attempts[n]["result_state"] for n in (1, 2, 3, 4)],
                             ["replaced", "verified", "other-input", "verified"])
            self.assertEqual(attempts[3]["end"]["run_manifest"], attempts[4]["end"]["run_manifest"])
            self.assertFalse(any(m["kind"] == "attempt" and m["attempt"] == 3
                                 and m["data"]["result_state"] in ("pending", "verified") for _t, m in live.seen))
            self.assertEqual(self._run_dir_of(server, "api/live/cases/s/attempts/4/snapshot"), race.resolve())
            self._preview_of(server, "api/live/cases/s/attempts/3/snapshot",
                             case.folder / "versions" / "v1.project.json")
            self.assertEqual(self._run_dir_of(server, "api/snapshot?stream=s"), race.resolve())

    def test_run_binding_rules(self):
        """``run_binding`` on hand-made run directories: (i) the manifest named, (ii) the end's input_binding,
        (iii) project.json and the manifest's project entry against the registered Project (its bytes, or its
        document as the Engine writes it back canonically formatted)."""
        with TempDir() as tmp:
            run = tmp / "run"
            run.mkdir()
            data = b'{"p": 1,  "q": [1.5]}'  # not in the Engine's canonical form
            canonical = (json.dumps(json.loads(data), indent=2, sort_keys=True) + "\n").encode()
            sha, doc = hashlib.sha256(data).hexdigest(), registry.document_digest(data)
            other = b'{"p": 2, "q": [1.5]}'

            def write(project: bytes | None, listed: str | None = "match") -> dict:
                time.sleep(0.01)  # a new manifest time
                if project is None:
                    (run / "project.json").unlink(missing_ok=True)
                else:
                    (run / "project.json").write_bytes(project)
                if listed == "match":
                    listed = hashlib.sha256(project or b"").hexdigest()
                files = [] if listed is None else [{"name": "project.json", "role": "project", "sha256": listed}]
                (run / "manifest.json").write_text(json.dumps({"files": files}), encoding="utf-8")
                identity = file_identity(run / "manifest.json")
                assert identity is not None
                return identity

            def binding(end: dict, *registered) -> str:
                return run_binding(end, run.as_posix(), *registered)

            ours = (sha, doc)
            self.assertEqual(binding({"run_manifest": None}, *ours), "none")
            for project, expected in ((data, "own"), (canonical, "own"), (other, "other-input"),
                                      (None, "other-input")):
                end = {"run_manifest": write(project)}
                self.assertEqual(binding(end, *ours), expected, project)
                self.assertEqual(binding(end), "own", project)  # an earlier kit's attempt: (iii) does not apply
                self.assertEqual(binding({**end, "input_binding": "exact"}, *ours), expected, project)
            # The manifest must list exactly the project.json the directory holds.
            for listed in (hashlib.sha256(other).hexdigest(), None):
                self.assertEqual(binding({"run_manifest": write(canonical, listed)}, *ours), "other-input", listed)
            # (ii): "changed" (live run's own comparison, made as the Engine reads both) always makes it other-input.
            end = {"run_manifest": write(canonical), "input_binding": "changed"}
            for ran in (hashlib.sha256(canonical).hexdigest(), hashlib.sha256(other).hexdigest(), None):
                for registered in (ours, ()):
                    self.assertEqual(binding({**end, "run_project_sha256": ran}, *registered), "other-input", ran)
            # (iii) by live run's "exact" verdict: the Engine's form of the Project (defaults filled in) matches
            # neither the registered bytes nor their document digest; it binds only the very bytes it judged.
            filled = b'{"p": 1, "q": [1.5], "r": "default"}'
            end = {"run_manifest": write(filled), "input_binding": "exact"}
            self.assertEqual(binding(end, *ours), "other-input")
            self.assertEqual(binding({**end, "run_project_sha256": hashlib.sha256(filled).hexdigest()}, *ours), "own")
            self.assertEqual(binding({**end, "run_project_sha256": hashlib.sha256(other).hexdigest()}, *ours),
                             "other-input")
            # (i): another manifest, none, or no run directory named.
            manifest = write(data)
            self.assertEqual(binding({"run_manifest": {**manifest, "mtime_ns": 1}}, *ours), "replaced")
            self.assertEqual(run_binding({"run_manifest": manifest}, None, *ours), "replaced")
            (run / "manifest.json").unlink()
            self.assertEqual(binding({"run_manifest": manifest}, *ours), "replaced")

    def test_a_result_is_bound_again_where_it_is_accepted(self):
        """Every path that accepts a result checks the binding itself: the background verification and the run
        session's Project (``_session_spec``) refuse a run directory whose project.json is no longer the attempt's
        bytes, although its end was bound when read."""
        with TempDir() as tmp:
            p532, p633 = _pair(tmp)
            run = tmp / "run"
            _engine_run(p532, run)
            case = _Case(tmp / "channel", "z")
            case.version("v1", 1, p532.read_bytes())
            case.attempt(1, "v1", project=p532, run_dir=run)
            case.end(1, "v1", run, recorded=True)
            home = ViewerSession(resolve_target(FAST_PROJECT), poll_interval=0.2)
            home.load_initial()
            self.addCleanup(home.close)
            hub = LiveHub(tmp / "channel", home, stream_poll_interval=0.2)
            self.addCleanup(hub.close)
            hub._plan_locked = lambda: None  # type: ignore[method-assign]  # no session builds: the steps by hand
            hub.poll_once()  # not started: no verifier thread
            with hub._lock:
                att = hub._cases["z"].attempts[1]
                self.assertEqual(att.result_state, "pending")
                job = hub._next_to_verify()
            assert job is not None
            inputs = job[1]
            spec = LiveHub._session_spec(inputs)
            assert spec is not None
            self.assertEqual(spec.input_path, run / "project.json")
            (run / "project.json").write_bytes(p633.read_bytes())  # the manifest is left as it was
            self.assertIsNone(LiveHub._session_spec(inputs))
            self.assertIsNotNone(LiveHub._session_spec({**inputs, "kind": "preview"}))
            hub._verify(job[0], inputs)
            self.assertEqual(att.result_state, "other-input")
            self.assertFalse((att.summary or {}).get("is_current_result"))

    def test_a_verified_attempt_always_shows_the_result_that_was_verified(self):
        """The background verification may finish while the attempt still has another session: the preview it showed
        while it ran (the verifier was quicker than the hub's next plan), or its run session, built meanwhile and not
        read yet (a restarted viewer). "verified" then stood beside the preview, or beside no snapshot at all."""
        with TempDir() as tmp:
            run = tmp / "run"
            _engine_run(LASER_PROJECT, run)
            for kind in ("preview", "run"):
                with self.subTest(session=kind):
                    case = _Case(tmp / kind, "z")
                    case.version("v1", 1, LASER_PROJECT.read_bytes())
                    case.attempt(1, "v1", project=LASER_PROJECT, run_dir=run)
                    home = ViewerSession(resolve_target(LASER_PROJECT), poll_interval=60)
                    home.load_initial()
                    self.addCleanup(home.close)
                    hub = LiveHub(tmp / kind, home, stream_poll_interval=60)
                    self.addCleanup(hub.close)
                    hub._plan_locked = lambda: None  # type: ignore[method-assign]  # its steps are taken by hand
                    hub.poll_once()  # not started: no verifier thread

                    def build(att, wanted):
                        with hub._lock:
                            att.token, att.building = att.token + 1, wanted
                            inputs = hub._session_inputs(att, wanted)
                        hub._build_session("z", 1, att.token, inputs)

                    att = hub._cases["z"].attempts[1]
                    if kind == "preview":
                        build(att, "preview")
                    case.end(1, "v1", run, recorded=True)
                    hub.poll_once()
                    with hub._lock:
                        job = hub._next_to_verify()
                    assert job is not None
                    if kind == "run":
                        build(att, "run")
                    hub._verify(*job)
                    self.assertEqual(att.session_kind, kind)
                    [shown] = _attempts(hub.state(), "z").values()
                    self.assertEqual(shown["result_state"], "verified")
                    self.assertTrue((shown["snapshot"] or {}).get("is_current_result"), shown["snapshot"])
                    self.assertTrue(shown["snapshot"]["spots"])
                    hub.poll_once()  # the session's own word, read later, takes nothing of it back
                    [shown] = _attempts(hub.state(), "z").values()
                    self.assertTrue(shown["snapshot"]["is_current_result"])

    def test_an_attempt_found_not_current_shows_its_run_and_not_its_running_preview(self):
        """The same, for a run the background verification finds stale (another Engine made it)."""
        with TempDir() as tmp:
            run = tmp / "run"
            _engine_run(LASER_PROJECT, run)
            outdate(run)
            case = _Case(tmp / "channel", "z")
            case.version("v1", 1, LASER_PROJECT.read_bytes())
            case.attempt(1, "v1", project=LASER_PROJECT, run_dir=run)
            home = ViewerSession(resolve_target(LASER_PROJECT), poll_interval=60)
            home.load_initial()
            self.addCleanup(home.close)
            hub = LiveHub(tmp / "channel", home, stream_poll_interval=60)
            self.addCleanup(hub.close)
            hub._plan_locked = lambda: None  # type: ignore[method-assign]  # its steps are taken by hand
            hub.poll_once()  # not started: no verifier thread
            att = hub._cases["z"].attempts[1]
            with hub._lock:
                att.token, att.building = att.token + 1, "preview"
                inputs = hub._session_inputs(att, "preview")
            hub._build_session("z", 1, att.token, inputs)
            case.end(1, "v1", run, recorded=True)
            hub.poll_once()
            with hub._lock:
                job = hub._next_to_verify()
            assert job is not None
            hub._verify(*job)
            [shown] = _attempts(hub.state(), "z").values()
            self.assertEqual((shown["result_state"], shown["snapshot"]["result_mode"],
                              shown["snapshot"]["is_current_result"]), ("not-current", "stale_run", False))

    def test_a_run_that_cannot_be_shown_gets_a_verdict_with_its_reason(self):
        """A recorded run whose Project no viewer can show, or whose files fail the integrity check, is ``not-current``
        with the reason, not pending for good, whether its case shows it or it is verified in the background; once its
        files are whole again it is verified."""
        with TempDir() as tmp:
            channel = tmp / "channel"
            blank = b'{"schema": "something.else"}'
            case = _Case(channel, "blank")
            case.version("v1", 1, blank)
            for n in (1, 2):  # 2 is the one its case shows, 1 is verified in the background
                run = tmp / f"blank{n}"
                run.mkdir()
                (run / "project.json").write_bytes(blank)
                (run / "manifest.json").write_text(json.dumps({"files": [
                    {"role": "project", "sha256": hashlib.sha256(blank).hexdigest()}]}), encoding="utf-8")
                case.attempt(n, "v1", project=None, project_bytes=blank, run_dir=run)
                case.end(n, "v1", run, recorded=True)
            whole = tmp / "whole"
            _engine_run(LASER_PROJECT, whole)
            result = (whole / "simulation_result.json").read_bytes()
            (whole / "simulation_result.json").write_bytes(result + b" ")
            damaged = _Case(channel, "damaged")
            damaged.version("v1", 1, LASER_PROJECT.read_bytes())
            damaged.attempt(1, "v1", project=LASER_PROJECT, run_dir=whole)
            damaged.end(1, "v1", whole, recorded=True)

            server = self._server(channel)
            state = self._wait_state(server, lambda s: all(
                a["result_state"] != "pending" for key in ("blank", "damaged") for a in _attempts(s, key).values()),
                timeout=30)
            found = {a["attempt_key"]: (a["result_state"], a["result_reasons"])
                     for key in ("blank", "damaged") for a in _attempts(state, key).values()}
            self.assertEqual(found, {"blank/1": ("not-current", ["PROJECT_SCHEMA_UNSUPPORTED"]),
                                     "blank/2": ("not-current", ["PROJECT_SCHEMA_UNSUPPORTED"]),
                                     "damaged/1": ("not-current", ["RUN_INTEGRITY_FAILED"])})
            envelope = self._envelope(server, "api/live/cases/blank/attempts/2/snapshot")
            self.assertEqual((envelope["snapshot"], envelope["error"]["code"]), (None, "PROJECT_SCHEMA_UNSUPPORTED"))

            (whole / "simulation_result.json").write_bytes(result)
            state = self._wait_state(server, lambda s: _attempts(s, "damaged")[1]["result_state"] == "verified", 30)
            self.assertEqual(_attempts(state, "damaged")[1]["result_reasons"], [])
            self.assertTrue(_attempts(state, "damaged")[1]["snapshot"]["is_current_result"])

    def test_a_result_that_fails_a_later_check_is_withdrawn(self):
        """A verified result whose run no longer passes when its session is built again is ``not-current`` and no
        longer the current result of anything."""
        with TempDir() as tmp:
            run = tmp / "run"
            _engine_run(LASER_PROJECT, run)
            case = _Case(tmp / "channel", "z")
            case.version("v1", 1, LASER_PROJECT.read_bytes())
            case.attempt(1, "v1", project=LASER_PROJECT, run_dir=run)
            case.end(1, "v1", run, recorded=True)
            server = self._server(tmp / "channel")
            self._wait_state(server, lambda s: _attempts(s, "z")[1]["result_state"] == "verified", 60)
            with open(run / "simulation_result.json", "ab") as handle:
                handle.write(b" ")
            hub = server.live_hub
            assert hub is not None
            with hub._lock:
                hub._detach_locked(hub._cases["z"].attempts[1])
            state = self._wait_state(server, lambda s: _attempts(s, "z")[1]["result_state"] == "not-current", 30)
            attempt = _attempts(state, "z")[1]
            self.assertEqual(attempt["result_reasons"], ["RUN_INTEGRITY_FAILED"])
            self.assertFalse(attempt["snapshot"]["is_current_result"])

    def test_a_stale_result_names_its_reason_and_the_command_that_recomputes_it(self):
        """A run another Engine made is ``not-current`` with that reason; the command the viewer gives runs its
        version's recorded Project again, whatever its file holds now, as a new attempt with a current result: the old
        run and the case's current version stay as they are, and the next command names another run directory."""
        with TempDir() as tmp:
            channel = tmp / "channel"
            project = _edited(tmp, "lens a.json", 0.0)
            registered = project.read_bytes()
            run = tmp / "run a"
            _engine_run(project, run)
            outdate(run)
            case = _Case(channel, "z")
            case.version("v1", 1, registered)
            case.attempt(1, "v1", project=project, run_dir=run)
            case.end(1, "v1", run, recorded=True)
            server = self._server(channel)
            state = self._wait_state(server, lambda s: _attempts(s, "z")[1]["result_state"] != "pending")
            old = _attempts(state, "z")[1]
            self.assertEqual(old["result_state"], "not-current")
            self.assertIn("ENGINE_CHANGED", old["result_reasons"])

            route = f"{server.url}api/live/cases/z/attempts/1/recompute"
            first = _http_get_status_json(route)[1]
            words = _command_words(first["command"])
            # the same command as a list, for a workbench that runs it with its own Kit (embed-bridge.js)
            self.assertEqual(first["argv"], words[1:])
            self.assertEqual(words, ["os-optics-kit", "live", "run", str(project), "--out-dir",
                                     f"{run.as_posix()}-recomputed", "--case", "z", "--version", "v1",
                                     "--channel", str(channel.resolve())])
            # The Project was edited since (the command already given does not run it as if it were the recorded one),
            # and the design moved on to another version.
            project.write_bytes(_edited(tmp, "next.json", 0.01).read_bytes())
            refused = subprocess.run([sys.executable, *KIT, *words[1:]], capture_output=True, text=True, timeout=300)
            self.assertEqual(refused.returncode, 4, refused.stderr)
            self.assertIn("VERSION_CONFLICT", refused.stdout + refused.stderr)
            case.version("v2", 2, project.read_bytes(), parent="v1")
            self._wait_state(server, lambda s: s["cases"][0]["current_version"] == "v2")
            status, answer, _ = _http_get_status_json(route)
            words = _command_words(answer["command"])
            self.assertEqual(answer["argv"], words[1:])
            self.assertEqual((status, words[3], words[-1]),
                             (200, str(channel / "designs/z/versions/v1.project.json"), "--keep-current"))
            before = {path.name: path.read_bytes() for path in run.iterdir() if path.is_file()}
            done = subprocess.run([sys.executable, *KIT, *words[1:]], capture_output=True, text=True, timeout=300)
            self.assertIn(done.returncode, (0, 1, 2, 3), done.stderr)
            state = self._wait_state(server, lambda s: _attempts(s, "z").get(2, {}).get("result_state") == "verified")
            attempts = _attempts(state, "z")
            self.assertEqual((attempts[2]["version_id"], attempts[2]["run_dir"]), ("v1", answer["run_dir"]))
            self.assertEqual((attempts[1]["result_state"], state["cases"][0]["current_version"]), ("not-current", "v2"))
            self.assertEqual({path.name: path.read_bytes() for path in run.iterdir() if path.is_file()}, before)
            self.assertEqual(_http_get_status_json(route)[1]["run_dir"], f"{run.as_posix()}-recomputed-2")

    def test_archived_cases_stay_browsable(self):
        """A case idle for longer than the retention before the viewer started is archived, and still complete:
        listed with its versions and attempts, its result verified in the background, its case, attempt and
        version routes and ``?stream=`` (case or attempt key) served, a pinned attempt given its run session."""
        with TempDir() as tmp:
            channel = tmp / "channel"
            run = tmp / "r-old"
            stale = time.time() - registry.RETENTION_S - 3600
            old = _Case(channel, "old", title="Old design", created_t=stale)
            old.version("v1", 1, FAST_PROJECT.read_bytes())
            old.attempt(1, "v1", project=FAST_PROJECT, run_dir=run, started_t=stale, agent="A7")
            _engine_run(FAST_PROJECT, run)
            old.end(1, "v1", run, recorded=True)
            for path in [*old.folder.rglob("*"), old.folder]:
                os.utime(path, (stale, stale))
            now = _Case(channel, "now", title="Live design")
            now.version("v1", 1, FAST_PROJECT.read_bytes())
            now.attempt(1, "v1", project=FAST_PROJECT, run_dir=tmp / "r-now")
            now.beat(1)

            server = self._server(channel)
            state = self._wait_state(server, lambda s: _attempts(s, "old")[1]["result_state"] == "verified")
            docs = {c["case_key"]: c for c in state["cases"]}
            self.assertEqual((docs["old"]["archived"], docs["now"]["archived"]), (True, False))
            self.assertEqual(([v["version_id"] for v in docs["old"]["versions"]], docs["old"]["current_version"],
                              docs["old"]["title"], docs["old"]["agents"]), (["v1"], "v1", "Old design", ["A7"]))
            [attempt] = docs["old"]["attempts"]
            self.assertEqual((attempt["attempt_key"], attempt["status"]), ("old/1", "finished"))
            self.assertTrue(attempt["snapshot"]["is_current_result"])  # verified without a session kept open
            hub = server.live_hub
            assert hub is not None
            self.assertFalse([s for s in hub.sessions() if s.spec.run_dir is not None])

            status, doc, _ = _http_get_status_json(f"{server.url}api/live/cases/old")
            self.assertEqual((status, doc["archived"], [a["attempt_key"] for a in doc["attempts"]]),
                             (200, True, ["old/1"]))
            status, copy, _ = _http_get_bytes(f"{server.url}api/live/cases/old/versions/v1/project")
            self.assertEqual((status, copy), (200, FAST_PROJECT.read_bytes()))
            for path in ("api/live/cases/old/attempts/1/snapshot", "api/snapshot?stream=old/1",
                         "api/snapshot?stream=old", "api/live/streams/old/snapshot"):
                envelope = self._envelope(server, path)
                self.assertEqual((Path(envelope["snapshot"]["source"]["run_dir"]),
                                  envelope["snapshot"]["result_mode"]), (run.resolve(), "computed_run"), path)
            snap_id = self._envelope(server, "api/live/cases/old/attempts/1/snapshot")["snapshot"]["snapshot_id"]
            status, scene, _ = _http_get_status_json(
                f"{server.url}api/live/cases/old/attempts/1/scene?snapshot_id={snap_id}")
            self.assertEqual(status, 200)
            self.assertTrue(scene["parts"])
            for ref in ("old", "old/1"):
                sse = _SSEClient(server.host, server.port, f"/api/events?stream={ref}")
                self.addCleanup(sse.close)
                self.assertEqual(sse.events.get(timeout=10)[0], "state", ref)
            self.assertEqual(_http_get_bytes(f"{server.url}audit?stream=old/1")[0], 200)
            # The pin gave the archived attempt its run session; browsing never brings the case back.
            self.assertEqual([Path(s.spec.run_dir).resolve() for s in hub.sessions() if s.spec.run_dir is not None],
                             [run.resolve()])
            self.assertTrue(next(c for c in self._state(server)["cases"] if c["case_key"] == "old")["archived"])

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

    def test_a_failed_start_leaves_no_channel_behind(self):
        """A folder's mark sends every later Viewer and run of the folder to its cache channel, so only a Viewer that
        serves may leave one."""
        with TempDir() as tmp:
            project = tmp / "p.json"
            project.write_bytes(FAST_PROJECT.read_bytes())
            damaged = tmp / "damaged.json"
            damaged.write_text("{not json", encoding="utf-8")
            empty = tmp / "empty"
            empty.mkdir()
            env = {key: value for key, value in os.environ.items() if key != "OS_OPTICS_KIT_LIVE_CHANNEL"}
            env.update({"OPENSCI_CATALOG_CHECK_INTERVAL": "0", "XDG_CACHE_HOME": str(tmp / "cache"),
                        "LOCALAPPDATA": str(tmp / "cache")})
            for args in ([str(project), "--tree", str(empty)], [str(damaged)]):
                done = subprocess.run([sys.executable, *KIT, "view", *args, "--live", "--no-open"],
                                      capture_output=True, text=True, env=env, cwd=tmp, timeout=120)
                self.assertEqual((done.returncode, done.stdout), (4, ""), done.stderr)
                self.assertFalse((tmp / "cache" / "os-optics-kit" / "live").exists(), args)
            # its own evaluation needs the channel before the Viewer serves, but not the mark
            with socket.create_server(("127.0.0.1", 0)) as taken:
                done = subprocess.run([sys.executable, *KIT, "view", str(project), "--live", "--evaluate", "--no-open",
                                       "--port", str(taken.getsockname()[1])],
                                      capture_output=True, text=True, env=env, cwd=tmp, timeout=120)
            self.assertEqual((done.returncode, done.stdout), (4, ""), done.stderr)
            self.assertEqual(list(tmp.glob("cache/os-optics-kit/live/*/folder.json")), [])

    def test_the_viewers_own_evaluation_shows_in_a_new_channel(self):
        with TempDir() as tmp:
            project = tmp / "p.json"
            project.write_bytes(FAST_PROJECT.read_bytes())
            env = {key: value for key, value in os.environ.items() if key != "OS_OPTICS_KIT_LIVE_CHANNEL"}
            env.update({"OPENSCI_CATALOG_CHECK_INTERVAL": "0", "XDG_CACHE_HOME": str(tmp / "cache"),
                        "LOCALAPPDATA": str(tmp / "cache")})
            viewer = subprocess.Popen([sys.executable, *KIT, "view", str(project), "--live", "--evaluate", "--no-open"],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=tmp)
            try:
                channel = Path(json.loads(viewer.stdout.readline())["live"]["channel"])
                self.assertEqual(len(list(channel.glob("designs/*/attempts/1.json"))), 1)
                self.assertTrue((channel / "folder.json").is_file())  # it serves, so the folder keeps the channel
            finally:
                viewer.terminate()
                viewer.communicate(timeout=30)

    def test_a_run_that_may_write_only_its_workspace_reaches_the_running_viewer(self):
        """An agent's sandboxed shell may write only in its workspace (DSH workspace-write: bwrap, Seatbelt, a Windows
        restricted token): its ``live run`` publishes to the workspace's channel, which the workspace's running Viewer
        already follows, so the run shows without a restart. The user's cache folder is unwritable here."""
        from os_optics_kit.tree import store as tree_store

        with TempDir() as tmp:
            workspace = tmp / "workspace"
            tree_store.open_store(workspace, create=True)
            design = workspace / "designs" / "zoom"
            design.mkdir(parents=True)
            project = design / "project.json"
            project.write_bytes(FAST_PROJECT.read_bytes())
            home = workspace / "home.json"
            home.write_bytes(FAST_PROJECT.read_bytes())
            blocker = tmp / "cache-not-writable"
            blocker.write_text("x", encoding="utf-8")
            env = {key: value for key, value in os.environ.items() if key != "OS_OPTICS_KIT_LIVE_CHANNEL"}
            env.update({"OPENSCI_CATALOG_CHECK_INTERVAL": "0", "XDG_CACHE_HOME": str(blocker),
                        "LOCALAPPDATA": str(blocker)})
            channel = workspace / ".os-optics" / "live"
            viewer = subprocess.Popen([sys.executable, *KIT, "view", str(home), "--live", "--no-open"],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=tmp)
            try:
                ready = json.loads(viewer.stdout.readline())
                self.assertEqual(ready["live"]["channel"], channel.resolve().as_posix())
                run = subprocess.run([sys.executable, *KIT, "live", "run", str(project), "--out-dir",
                                      str(workspace / "results" / "r1"), "--case", "zoom"],
                                     capture_output=True, text=True, env=env, cwd=workspace, timeout=300)
                self.assertIn(run.returncode, (0, 1), run.stderr)
                self.assertNotIn("LIVE_CHANNEL_UNWRITABLE", run.stderr)
                self.assertEqual(_identity(run.stderr)["channel"], channel.resolve().as_posix())
                if os.name != "nt":
                    self.assertEqual(channel.stat().st_mode & 0o777, 0o700)  # never wider than its owner
                deadline = time.monotonic() + 120
                while True:  # the same Viewer process, never restarted
                    _status, state, _ = _http_get_status_json(f"{ready['url']}api/live/state")
                    cases = {case["case_key"]: case for case in state.get("cases", [])}
                    attempts = {a["attempt"]: a for a in cases.get("zoom", {}).get("attempts", [])}
                    if attempts.get(1, {}).get("result_state") == "verified":
                        break
                    self.assertLess(time.monotonic(), deadline, json.dumps(state)[:4000])
                    time.sleep(0.2)
                self.assertIsNone(viewer.poll())
            finally:
                viewer.terminate()
                viewer.communicate(timeout=30)


    def test_a_workspace_created_under_a_running_viewer_keeps_its_runs_on_its_channel(self):
        """The documented order of a standalone session: ``view P --live`` in a folder without a design tree, a
        ``live run``, the first ``node commit`` (which creates the design tree there), another ``live run``. The second
        run still publishes to the channel the running Viewer follows, as attempt 2 of the same version."""
        with TempDir() as tmp:
            work = tmp / "bench"
            work.mkdir()
            project = work / "p.json"
            project.write_bytes(FAST_PROJECT.read_bytes())
            env = {key: value for key, value in os.environ.items() if key != "OS_OPTICS_KIT_LIVE_CHANNEL"}
            env.update({"OPENSCI_CATALOG_CHECK_INTERVAL": "0", "XDG_CACHE_HOME": str(tmp / "cache"),
                        "LOCALAPPDATA": str(tmp / "cache")})
            viewer = subprocess.Popen([sys.executable, *KIT, "view", "p.json", "--live", "--no-open"],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=work)
            try:
                ready = json.loads(viewer.stdout.readline())
                channel = ready["live"]["channel"]
                identities = []
                for n, before in enumerate(("r0", "commit", "r1")):
                    if before == "commit":
                        done = subprocess.run([sys.executable, *KIT, "node", "commit", "p.json", "--branch", "main",
                                               "-m", "baseline", "--run", "r0"],
                                              capture_output=True, text=True, env=env, cwd=work, timeout=300)
                        self.assertEqual(done.returncode, 0, done.stderr)
                        # outside a host the first commit starts a requirement: its tree, and the workspace's pointer
                        made = json.loads(done.stdout)["requirement"]
                        self.assertTrue((work / ".os-optics" / "designs" / made / "VERSION").is_file())
                        self.assertTrue((work / ".os-optics" / "current.json").is_file())
                        continue
                    run = subprocess.run([sys.executable, *KIT, "live", "run", "p.json", "--out-dir", before,
                                          "--case", "zoom"], capture_output=True, text=True, env=env, cwd=work,
                                         timeout=300)
                    self.assertIn(run.returncode, (0, 1), (n, run.stderr))
                    identities.append(_identity(run.stderr))
                self.assertEqual([(i["channel"], i["version"], i["attempt"], i["created"]) for i in identities],
                                 [(channel, "v1", 1, True), (channel, "v1", 2, False)])
                deadline = time.monotonic() + 120
                while True:  # the same Viewer process, never restarted
                    _status, state, _ = _http_get_status_json(f"{ready['url']}api/live/state")
                    cases = {case["case_key"]: case for case in state.get("cases", [])}
                    attempts = {a["attempt"]: a.get("result_state") for a in cases.get("zoom", {}).get("attempts", [])}
                    if attempts.get(2) == "verified":
                        break
                    self.assertLess(time.monotonic(), deadline, json.dumps(state)[:4000])
                    time.sleep(0.2)
                self.assertEqual(set(attempts), {1, 2})
                self.assertIsNone(viewer.poll())
            finally:
                viewer.terminate()
                viewer.communicate(timeout=30)


class LivePageAssetsTests(unittest.TestCase):
    """The Live page's scripts and style sheets are all on the server's asset whitelist (the CSP is script-src
    'self', and the server serves only KIT_ASSETS), its compact settings menu among them."""

    def test_every_asset_the_live_page_names_is_whitelisted(self) -> None:
        from os_optics_kit.viewer.server import KIT_ASSETS

        html = (ROOT / "tools/os_optics_kit/viewer/assets/live.html").read_text(encoding="utf-8")
        named = re.findall(r'(?:src|href)="/assets/([\w.-]+)"', html)
        self.assertIn("live-settings.js", named)
        # three.bundle.js is the Engine's (served from the installed Engine, not from the kit's assets)
        self.assertEqual(sorted(set(named) - set(KIT_ASSETS) - {"three.bundle.js"}), [])
        for name in named:
            if name != "three.bundle.js":
                self.assertTrue((ROOT / "tools/os_optics_kit/viewer/assets" / name).is_file(), name)
        self.assertNotIn("<script>", html)   # no inline script under the CSP


if __name__ == "__main__":
    unittest.main()
