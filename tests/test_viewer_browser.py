"""Real-browser live-viewer regressions (Playwright + Chromium).

Verifies under the shipped strict Content-Security-Policy (no ``unsafe-eval``):
1. A delayed valid scene B arriving after a newer on-disk integrity failure commits coherent B
   WITHOUT clearing the newer ``RUN_INTEGRITY_FAILED`` waiting warning, and clears the warning
   only once valid input returns.
2. A slow-but-valid scene load (16.5 s) is NOT restarted on an arbitrary timer and finishes
   cleanly in one request.
3. Under continuous rapid writes (every 0.45 s) with a 1.1 s scene load, a newly opened page
   still renders a coherent first frame *during* the burst and converges to the final revision.
4. Navigating to ``/engine-view/?rev=1`` redirects to the canonical snapshot-bound URL and
   renders rev-1's actual 2-beam WebGL document even after rev-2 (1 beam) is published.
5. An iframe whose engine script is held on a barrier until its snapshot is evicted (cold and warm
   start) does not stall the page: after release and a final valid B, scene and ledger reach B.
6. A frame whose engine script or page fails to load (HTTP 503) releases the in-flight slot and is
   retried, so the page reaches the valid latest run without a refresh.
7. A viewer restarted on the same port (state numbering from 1 again) is followed by the open page,
   scene and ledger together, instead of being ignored as older than the previous process.
8. A failed ``/api/snapshot`` read (HTTP 503) is retried on its own: once the API answers again the page
   shows the latest run, clears the read error and is live again, with no refresh and no further write.

Missing optional dependencies skip these checks locally unless
``OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1`` is set (as in CI); ordinary users of
``os-optics-kit view`` never need Playwright. ``OS_OPTICS_KIT_VIEWER_SWEEP=full`` visits every combination of frame
size, theme, language and bench where the ordinary run visits a smaller set (``_sweep``).
"""

from __future__ import annotations

import contextlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable
from urllib.parse import urlsplit

import pytest

from os_optics_kit import render_views as render
from os_optics_kit.viewer import LocalViewerServer, ViewerSession, resolve_target

ROOT = Path(__file__).resolve().parents[1]
DETECTOR_CASE_PROJECT = ROOT / "cases" / "detector-measurements" / "project.json"
REQUIRE_BROWSER = os.environ.get("OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER") == "1"
#: "full" visits every combination of frame size, theme, language and bench in these files. The ordinary run visits a
#: smaller set that still has every value of each, and the states where a regression was found before.
FULL_SWEEP = os.environ.get("OS_OPTICS_KIT_VIEWER_SWEEP") == "full"


def _sweep(ordinary, full):
    """The states a test visits: ``full`` with ``OS_OPTICS_KIT_VIEWER_SWEEP=full``, else ``ordinary``."""
    return full if FULL_SWEEP else ordinary


class _DelayingProxy:
    """Thread-per-request loopback HTTP/SSE proxy that injects delays without blocking Playwright."""

    def __init__(
        self,
        upstream_host: str,
        upstream_port: int,
        on_request: Callable[[str], tuple[int, bytes] | None] | None = None,
    ) -> None:
        self.upstream_host = upstream_host
        self.upstream_port = upstream_port
        self.on_request = on_request
        self._stop = threading.Event()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.url = ""

    def __enter__(self) -> _DelayingProxy:
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                self._forward("GET")

            def do_HEAD(self) -> None:  # noqa: N802
                self._forward("HEAD")

            def _forward(self, method: str) -> None:
                if proxy.on_request is not None:
                    override = proxy.on_request(self.path)
                    if override is not None:
                        # The hook answers this request itself (an injected failure), without forwarding it.
                        status, body = override
                        self.send_response(status)
                        self.send_header("Content-Type", "text/plain; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Connection", "close")
                        self.end_headers()
                        if method != "HEAD":
                            self.wfile.write(body)
                        self.wfile.flush()
                        return
                conn =http.client.HTTPConnection(proxy.upstream_host, proxy.upstream_port, timeout=30)
                try:
                    fwd_headers = {
                        k: v
                        for k, v in self.headers.items()
                        if k.lower() not in ("host", "connection", "accept-encoding")
                    }
                    fwd_headers["Host"] = f"{proxy.upstream_host}:{proxy.upstream_port}"
                    fwd_headers["Connection"] = "close"
                    conn.request(method, self.path, headers=fwd_headers)
                    resp = conn.getresponse()
                    ctype = resp.getheader("Content-Type", "")
                    is_sse = ctype.lower().startswith("text/event-stream")

                    self.send_response(resp.status, resp.reason)
                    for k, v in resp.getheaders():
                        if k.lower() in ("transfer-encoding", "connection"):
                            continue
                        self.send_header(k, v)
                    self.send_header("Connection", "close")
                    self.end_headers()

                    if method == "HEAD":
                        return
                    if is_sse:
                        while not proxy._stop.is_set():
                            line = resp.fp.readline()
                            if not line:
                                break
                            self.wfile.write(line)
                            self.wfile.flush()
                    else:
                        body = resp.read()
                        self.wfile.write(body)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return
                finally:
                    try:
                        conn.close()
                    except OSError:
                        pass

        class _Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._httpd = _Server(("127.0.0.1", 0), Handler)
        port = self._httpd.server_address[1]
        self.url = f"http://127.0.0.1:{port}/"
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._stop.set()
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=3.0)


def _fixture_a() -> dict:
    """Fixture A: 1 mW, completed, 2 traced branches."""
    doc = json.loads(DETECTOR_CASE_PROJECT.read_text(encoding="utf-8"))
    for comp in doc["components"]:
        if comp["instance_id"] == "SRC":
            comp["source_model"]["power_w"] = 0.001
    for obs in doc["observations"]:
        if obs["observation_id"] == "reference":
            obs["absorbing"] = False
        if obs["observation_id"] == "signal":
            obs["aperture"]["radius_mm"] = 0.4
    return doc


def _fixture_b() -> dict:
    """Fixture B: 3 mW, scientifically PARTIAL (max_paths=1), 1 traced branch."""
    doc = json.loads(DETECTOR_CASE_PROJECT.read_text(encoding="utf-8"))
    for comp in doc["components"]:
        if comp["instance_id"] == "SRC":
            comp["source_model"]["power_w"] = 0.003
    doc["compute_budget"] = {
        "max_paths": 1,
        "max_trace_steps": 2048,
        "max_interactions_per_path": 64,
        "max_interference_pairs": 256,
    }
    return doc


def _replace_dir_from_subprocess(src_dir: Path, dst_dir: Path) -> None:
    # On Windows a directory cannot be renamed while the watcher has one of its files open, so the swap is retried
    # briefly; it is an atomic replacement either way, and nothing a test asserts depends on which attempt succeeds.
    code = """
from pathlib import Path
import shutil
import sys
import time


def swap(a, b):
    for attempt in range(100):
        try:
            return a.rename(b)
        except PermissionError:
            if attempt == 99:
                raise
            time.sleep(0.02)


src, dst = Path(sys.argv[1]), Path(sys.argv[2])
staging = dst.parent / (dst.name + ".staging")
shutil.rmtree(staging, ignore_errors=True)
shutil.copytree(src, staging)
old = dst.parent / (dst.name + ".old")
shutil.rmtree(old, ignore_errors=True)
if dst.exists():
    swap(dst, old)
swap(staging, dst)
shutil.rmtree(old, ignore_errors=True)
"""
    done =subprocess.run([sys.executable, "-c", code, str(src_dir), str(dst_dir)], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        raise RuntimeError(f"subprocess replace failed: {done.stderr}")


def _copy_file_from_subprocess(src: Path, dst: Path) -> None:
    code = "from pathlib import Path; import shutil, sys; shutil.copy2(Path(sys.argv[1]), Path(sys.argv[2]))"
    done = subprocess.run([sys.executable, "-c", code, str(src), str(dst)], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        raise RuntimeError(f"subprocess copy failed: {done.stderr}")


def _observe_visible_state(page) -> dict:
    """Inspect BOTH the visible host panel AND the active visible WebGL 3D iframe together.

    Uses Playwright's CDP function invocation (no ``eval`` / ``new Function``), safe under strict CSP.
    """
    return page.evaluate(
        """() => {
            const app = document.getElementById('app');
            const activeFrame = document.querySelector('iframe.engine-frame.active');
            const errBanner = document.getElementById('banner-error');
            const powerText = (document.getElementById('power-body')?.textContent || '').trim();
            const sceneMeta = (document.getElementById('scene-meta')?.textContent || '').trim();
            const revText = (document.getElementById('badge-rev')?.textContent || '').trim();
            let sceneInfo = null;
            try {
                const win = activeFrame && activeFrame.contentWindow;
                const v = win && win.__opensciViewer;
                if (v && v.doc) {
                    sceneInfo = {
                        project_hash: v.doc.identity?.project_hash || null,
                        scene_content_hash: v.doc.identity?.scene_content_hash || null,
                        beam_count: Array.isArray(v.doc.beams) ? v.doc.beams.length : 0,
                        part_count: Array.isArray(v.doc.parts) ? v.doc.parts.length : 0,
                        rendered_beam_objects: Array.isArray(v.beamObjects) ? v.beamObjects.length : 0,
                        frame_snapshot_id: activeFrame.getAttribute('data-snapshot-id') || '',
                        frame_src: activeFrame.getAttribute('src') || '',
                    };
                }
            } catch (e) {
                sceneInfo = { error: String(e) };
            }
            return {
                app_revision: app?.getAttribute('data-revision') || '',
                app_snapshot_id: app?.getAttribute('data-snapshot-id') || '',
                app_status: app?.getAttribute('data-status') || '',
                app_state_seq: app?.getAttribute('data-state-seq') || '',
                rev_text: revText,
                power_text: powerText,
                scene_meta: sceneMeta,
                banner_visible: !!(errBanner && !errBanner.classList.contains('hidden')),
                banner_text: (errBanner?.textContent || '').trim(),
                scene: sceneInfo,
            };
        }"""
    )


def _assert_coherent_a_or_b(obs: dict, *, hash_a: str, hash_b: str) -> None:
    """Assert that the visible panel and active 3D WebGL scene ALWAYS agree on either A or B."""
    scene = obs["scene"]
    assert scene is not None and "error" not in scene, f"active 3D scene unavailable: {obs}"
    assert obs["app_snapshot_id"] == scene["frame_snapshot_id"], f"panel/iframe snapshot mismatch: {obs}"

    if scene["project_hash"] == hash_a:
        assert scene["beam_count"] == 2, f"A scene must have 2 beams: {obs}"
        assert "1 mW" in obs["power_text"], f"A scene shown beside non-A power panel: {obs}"
        assert "3 mW" not in obs["power_text"], f"B power leaked onto A scene: {obs}"
        assert "2 branches" in obs["scene_meta"], f"A scene meta mismatch: {obs}"
    elif scene["project_hash"] == hash_b:
        assert scene["beam_count"] == 1, f"B scene must have 1 beam: {obs}"
        assert "3 mW" in obs["power_text"], f"B scene shown beside non-B power panel: {obs}"
        assert "1 mW" not in obs["power_text"], f"A power leaked onto B scene: {obs}"
        assert "1 branches" in obs["scene_meta"], f"B scene meta mismatch: {obs}"
    else:
        raise AssertionError(f"unexpected project_hash in visible scene: {obs}")


@pytest.fixture(scope="module")
def browser_env(tmp_path_factory):
    if REQUIRE_BROWSER:
        import os_optics  # noqa: F401
        import playwright.sync_api  # noqa: F401
    else:
        pytest.importorskip("os_optics")
        pytest.importorskip("playwright.sync_api")

    browser_path = render.find_browser(None)
    if not browser_path:
        if REQUIRE_BROWSER:
            pytest.fail("Chrome/Chromium is required when OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1")
        pytest.skip("Chrome/Chromium is not installed")

    from os_optics.local import run_optical_project
    from os_optics.results import load_run

    base = tmp_path_factory.mktemp("viewer-browser")
    run_a = base / "run_a"
    run_b = base / "run_b"
    run_optical_project(_fixture_a(), output_dir=run_a)
    run_optical_project(_fixture_b(), output_dir=run_b)
    hash_a = load_run(run_a, verify=True).identity()["project_hash"]
    hash_b = load_run(run_b, verify=True).identity()["project_hash"]
    assert hash_a != hash_b
    return browser_path, run_a, run_b, hash_a, hash_b


def test_delayed_valid_scene_preserves_newer_waiting_warning_and_recovers(browser_env, tmp_path):
    """Counterexample 1.1: delayed valid scene B must not clear a newer RUN_INTEGRITY_FAILED warning."""
    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, run_b, hash_a, hash_b = browser_env
    watched = tmp_path / "watched_run"
    shutil.copytree(run_a, watched)

    b_scene_started = threading.Event()
    release_b_scene = threading.Event()

    def on_request(path: str) -> None:
        if "/engine-view/rev-2-" in path and path.endswith("/view.json"):
            b_scene_started.set()
            release_b_scene.wait(timeout=20.0)

    with ViewerSession(resolve_target(watched), poll_interval=0.08) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            with _DelayingProxy(server.host, server.port, on_request=on_request) as proxy:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                    try:
                        page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                        console_errors: list[str] = []
                        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

                        page.goto(f"{proxy.url}?lang=en", wait_until="domcontentloaded")
                        expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)
                        expect(page.locator("#app")).to_have_attribute("data-status", "ok", timeout=10000)
                        obs_a = _observe_visible_state(page)
                        _assert_coherent_a_or_b(obs_a, hash_a=hash_a, hash_b=hash_b)
                        assert obs_a["scene"]["project_hash"] == hash_a

                        # 1) Replace A with valid B; pause B's scene response while staging.
                        _replace_dir_from_subprocess(run_b, watched)
                        assert b_scene_started.wait(timeout=15.0), "rev-2 view.json was never requested"

                        # While B is still staging, visible UI MUST remain coherent on A (never mixed).
                        obs_mid = _observe_visible_state(page)
                        _assert_coherent_a_or_b(obs_mid, hash_a=hash_a, hash_b=hash_b)
                        assert obs_mid["scene"]["project_hash"] == hash_a

                        # 2) Before B finishes staging, corrupt B by replacing ray_data.json with A's.
                        _copy_file_from_subprocess(run_a / "ray_data.json", watched / "ray_data.json")
                        expect(page.locator("#app")).to_have_attribute("data-status", "waiting", timeout=15000)
                        expect(page.locator("#banner-error")).to_be_visible(timeout=15000)
                        expect(page.locator("#banner-error")).to_contain_text("RUN_INTEGRITY_FAILED", timeout=15000)

                        # 3) Release valid B's delayed scene response -> B commits atomically,
                        #    AND the newer RUN_INTEGRITY_FAILED waiting warning MUST SURVIVE the swap!
                        release_b_scene.set()
                        expect(page.locator("#app")).to_have_attribute("data-revision", "2", timeout=20000)
                        obs_b_warn = _observe_visible_state(page)
                        _assert_coherent_a_or_b(obs_b_warn, hash_a=hash_a, hash_b=hash_b)
                        assert obs_b_warn["scene"]["project_hash"] == hash_b
                        assert obs_b_warn["app_status"] == "waiting", f"delayed B cleared waiting status: {obs_b_warn}"
                        assert obs_b_warn["banner_visible"], f"delayed B cleared waiting banner: {obs_b_warn}"
                        assert "RUN_INTEGRITY_FAILED" in obs_b_warn["banner_text"]

                        # 4) Restore clean A -> waiting warning clears ONLY after valid input returns.
                        _replace_dir_from_subprocess(run_a, watched)
                        expect(page.locator("#app")).to_have_attribute("data-revision", "3", timeout=20000)
                        expect(page.locator("#app")).to_have_attribute("data-status", "ok", timeout=15000)
                        expect(page.locator("#banner-error")).to_be_hidden(timeout=15000)

                        obs_rec = _observe_visible_state(page)
                        _assert_coherent_a_or_b(obs_rec, hash_a=hash_a, hash_b=hash_b)
                        assert obs_rec["scene"]["project_hash"] == hash_a
                        assert console_errors == [], f"unexpected browser console errors: {console_errors}"
                    finally:
                        release_b_scene.set()
                        browser.close()


def test_slow_valid_scene_does_not_restart_and_completes(browser_env, tmp_path):
    """Counterexample 1.2a: a stable valid scene delayed 16.5 s must finish without restarting."""
    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, run_b, hash_a, hash_b = browser_env
    watched = tmp_path / "watched_slow"
    shutil.copytree(run_a, watched)

    rev2_requests: list[str] = []
    lock = threading.Lock()

    def on_request(path: str) -> None:
        if "/engine-view/rev-2-" in path and path.endswith("/view.json"):
            with lock:
                rev2_requests.append(path)
            time.sleep(16.5)

    with ViewerSession(resolve_target(watched), poll_interval=0.1) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            with _DelayingProxy(server.host, server.port, on_request=on_request) as proxy:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                    try:
                        page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                        console_errors: list[str] = []
                        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

                        page.goto(f"{proxy.url}?lang=en", wait_until="domcontentloaded")
                        expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)

                        _replace_dir_from_subprocess(run_b, watched)
                        expect(page.locator("#app")).to_have_attribute("data-revision", "2", timeout=35000)
                        obs_b = _observe_visible_state(page)
                        _assert_coherent_a_or_b(obs_b, hash_a=hash_a, hash_b=hash_b)
                        assert obs_b["scene"]["project_hash"] == hash_b
                        with lock:
                            assert len(rev2_requests) == 1, f"slow valid scene was restarted: {rev2_requests}"
                        assert console_errors == [], f"unexpected browser console errors: {console_errors}"
                    finally:
                        browser.close()


def test_continuous_burst_shows_first_frame_during_burst_and_converges(browser_env, tmp_path):
    """Counterexample 1.2b: rapid writes (0.45 s) with slower scene loads (1.1 s) must not starve first frame."""
    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, run_b, hash_a, hash_b = browser_env
    watched = tmp_path / "watched_burst"
    shutil.copytree(run_a, watched)

    def on_request(path: str) -> None:
        if path.startswith("/engine-view/") and path.endswith("/view.json"):
            time.sleep(1.1)

    with ViewerSession(resolve_target(watched), poll_interval=0.08) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            with _DelayingProxy(server.host, server.port, on_request=on_request) as proxy:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                    try:
                        page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                        console_errors: list[str] = []
                        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

                        writer_done = threading.Event()
                        writer_errors: list[Exception] = []

                        def burst_writer():
                            try:
                                # 7 alternating replacements every 0.5 s (~3.5 s total), ending on Fixture B.
                                for idx in range(7):
                                    time.sleep(0.5)
                                    src = run_b if (idx % 2 == 0) else run_a
                                    _replace_dir_from_subprocess(src, watched)
                            except Exception as exc:  # noqa: BLE001
                                writer_errors.append(exc)
                            finally:
                                writer_done.set()

                        writer_thread = threading.Thread(target=burst_writer, daemon=True)
                        writer_thread.start()

                        page.goto(f"{proxy.url}?lang=en", wait_until="domcontentloaded")

                        # Verify a coherent first frame appears *during* the active burst (before writer_done!).
                        saw_frame_during_burst = False
                        deadline = time.monotonic() + 15.0
                        while time.monotonic() < deadline and not writer_done.is_set():
                            rev_attr = page.locator("#app").get_attribute("data-revision") or "0"
                            if int(rev_attr) >= 1:
                                obs = _observe_visible_state(page)
                                _assert_coherent_a_or_b(obs, hash_a=hash_a, hash_b=hash_b)
                                saw_frame_during_burst = True
                                break
                            time.sleep(0.1)

                        writer_thread.join(timeout=20.0)
                        assert not writer_errors, f"burst writer failed: {writer_errors}"
                        assert saw_frame_during_burst, "newly opened page starved and displayed no first frame during burst"

                        # Wait for server to settle on final revision and verify browser converges to exact latest rev (B).
                        time.sleep(0.35)
                        final_rev = session.state.envelope()["revision"]
                        expect(page.locator("#app")).to_have_attribute("data-revision", str(final_rev), timeout=20000)
                        obs_final = _observe_visible_state(page)
                        _assert_coherent_a_or_b(obs_final, hash_a=hash_a, hash_b=hash_b)
                        assert obs_final["scene"]["project_hash"] == hash_b
                        assert console_errors == [], f"unexpected browser console errors: {console_errors}"
                    finally:
                        browser.close()


def test_canonical_engine_view_redirect_renders_exact_requested_revision(browser_env, tmp_path):
    """Counterexample 1.3: /engine-view/?rev=1 redirects to canonical snapshot URL and draws rev 1 after rev 2 exists."""
    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, run_b, hash_a, hash_b = browser_env
    watched = tmp_path / "watched_redirect"
    shutil.copytree(run_a, watched)

    with ViewerSession(resolve_target(watched), poll_interval=0.08) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            snap_a_id = session.state.envelope()["snapshot"]["snapshot_id"]
            # Advance disk to B (rev 2) BEFORE opening /engine-view/?rev=1!
            _replace_dir_from_subprocess(run_b, watched)
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline and session.state.envelope()["revision"] < 2:
                time.sleep(0.05)
            assert session.state.envelope()["revision"] >= 2

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page = browser.new_page(viewport={"width": 960, "height": 640}, locale="en-US")
                    page.goto(f"{server.url}engine-view/?rev=1", wait_until="domcontentloaded")
                    assert page.url.endswith(f"/engine-view/{snap_a_id}/"), f"expected canonical redirect, got {page.url}"
                    expect(page.locator("#footer")).to_contain_text(hash_a[:12], timeout=15000)
                    doc_info = page.evaluate(
                        """() => ({
                            project_hash: window.__opensciViewer?.doc?.identity?.project_hash || null,
                            beam_count: window.__opensciViewer?.doc?.beams?.length || 0,
                        })"""
                    )
                    assert doc_info["project_hash"] == hash_a
                    assert doc_info["beam_count"] == 2
                finally:
                    browser.close()


def _is_engine_bootstrap_script(path: str) -> bool:
    """The engine viewer script an engine-view iframe loads (never the host page's own /assets/viewer.js)."""
    bare = path.split("?", 1)[0]
    return bare.startswith("/engine-") and bare.endswith("/viewer.js")


def _wait_for_revision(session: ViewerSession, revision: int, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if session.state.envelope()["revision"] >= revision and session.state.event_payload()["status"] == "ok":
            return
        time.sleep(0.02)
    raise AssertionError(f"watcher never published revision {revision}: {session.state.event_payload()}")


@pytest.mark.parametrize("warm", [False, True], ids=["cold-start", "warm-start"])
def test_bootstrap_script_delayed_past_cache_eviction_still_reaches_latest(browser_env, tmp_path, warm):
    """An iframe whose engine script is held until its snapshot is evicted must not stall the page.

    The engine script request is held on a barrier while an external process publishes more valid runs than the
    snapshot cache holds; it is released, a final valid B is published, and writing stops. Without a refresh, the
    active WebGL scene and the visible power ledger must both reach B.
    """
    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, run_b, hash_a, hash_b = browser_env
    watched = tmp_path / ("watched_warm" if warm else "watched_cold")
    shutil.copytree(run_a, watched)

    gate_armed = threading.Event()
    gate_reached = threading.Event()
    release_gate = threading.Event()
    gated_paths: list[str] = []

    if not warm:
        gate_armed.set()

    def on_request(path: str) -> None:
        if gate_armed.is_set() and not gate_reached.is_set() and _is_engine_bootstrap_script(path):
            gated_paths.append(path)
            gate_reached.set()
            release_gate.wait(timeout=60.0)
        return None

    with ViewerSession(resolve_target(watched), poll_interval=0.05) as session:
        session.load_initial()
        session.start()
        cache_depth = session.state._max_cached_snapshots
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            with _DelayingProxy(server.host, server.port, on_request=on_request) as proxy:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                    try:
                        page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                        console_errors: list[str] = []
                        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                        page.goto(f"{proxy.url}?lang=en", wait_until="domcontentloaded")

                        revision = 1
                        if warm:
                            expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)
                            obs_a = _observe_visible_state(page)
                            _assert_coherent_a_or_b(obs_a, hash_a=hash_a, hash_b=hash_b)
                            assert obs_a["scene"]["project_hash"] == hash_a
                            gate_armed.set()
                            _replace_dir_from_subprocess(run_b, watched)
                            revision += 1
                            _wait_for_revision(session, revision)

                        assert gate_reached.wait(timeout=20.0), "the engine-view iframe never requested its engine script"
                        gated_snapshot = session.state.envelope()["snapshot"]["snapshot_id"]

                        # Publish more valid runs than the cache holds, each one observed by the watcher (a barrier,
                        # not a sleep), so the gated iframe's own snapshot is evicted before its script is released.
                        showing_b = warm
                        for _ in range(cache_depth + 1):
                            showing_b = not showing_b
                            _replace_dir_from_subprocess(run_b if showing_b else run_a, watched)
                            revision += 1
                            _wait_for_revision(session, revision)
                        if showing_b:
                            # End the burst on A so the final write below is a real change to B.
                            _replace_dir_from_subprocess(run_a, watched)
                            revision += 1
                            _wait_for_revision(session, revision)
                        built, _cur_id, _cur_rev = session.state.get_cached_snapshot(snapshot_id=gated_snapshot)
                        assert built is None, "the gated snapshot should have been evicted before release"
                        if warm:
                            # While held, the page keeps the verified previous frame (A) rather than another run's data.
                            obs_held = _observe_visible_state(page)
                            _assert_coherent_a_or_b(obs_held, hash_a=hash_a, hash_b=hash_b)
                            assert obs_held["scene"]["project_hash"] == hash_a, obs_held

                        release_gate.set()
                        # A final valid B, then no more writes.
                        _replace_dir_from_subprocess(run_b, watched)
                        revision += 1
                        _wait_for_revision(session, revision)
                        final = session.state.envelope()["snapshot"]
                        assert final["identity"]["project_hash"] == hash_b

                        expect(page.locator("#app")).to_have_attribute("data-snapshot-id", final["snapshot_id"], timeout=30000)
                        obs = _observe_visible_state(page)
                        _assert_coherent_a_or_b(obs, hash_a=hash_a, hash_b=hash_b)
                        assert obs["scene"]["project_hash"] == hash_b, obs
                        assert obs["scene"]["frame_snapshot_id"] == final["snapshot_id"], obs
                        assert obs["app_revision"] == str(revision), obs
                        assert gated_paths, "the bootstrap script was never gated"
                        # The evicted scene is refused (409) by design; nothing else may fail.
                        unexpected = [e for e in console_errors if "409" not in e]
                        assert unexpected == [], f"unexpected browser console errors: {console_errors}"
                    finally:
                        release_gate.set()
                        browser.close()


@pytest.mark.parametrize("failure", ["engine-script", "page"], ids=["engine-script-503", "engine-page-503"])
def test_failed_engine_bootstrap_is_abandoned_and_retried(browser_env, tmp_path, failure):
    """A scene frame whose engine script (or page) fails to load must release the single in-flight slot.

    The page keeps the verified previous frame (A) while it retries, then shows the valid latest run (B) with its
    ledger, without a refresh and without another write.
    """
    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, run_b, hash_a, hash_b = browser_env
    watched = tmp_path / f"watched_failed_{failure}"
    shutil.copytree(run_a, watched)

    armed = threading.Event()
    failed_paths: list[str] = []
    lock = threading.Lock()

    def on_request(path: str):
        if not armed.is_set():
            return None
        bare = path.split("?", 1)[0]
        hit = _is_engine_bootstrap_script(path) if failure == "engine-script" else (
            bare.startswith("/engine-view/rev-2-") and bare.endswith("/")
        )
        with lock:
            if hit and not failed_paths:
                failed_paths.append(path)
                return 503, b"injected failure"
        return None

    with ViewerSession(resolve_target(watched), poll_interval=0.05) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            with _DelayingProxy(server.host, server.port, on_request=on_request) as proxy:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                    try:
                        page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                        page.goto(f"{proxy.url}?lang=en", wait_until="domcontentloaded")
                        expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)

                        armed.set()
                        _replace_dir_from_subprocess(run_b, watched)
                        _wait_for_revision(session, 2)
                        final = session.state.envelope()["snapshot"]

                        expect(page.locator("#app")).to_have_attribute("data-snapshot-id", final["snapshot_id"], timeout=30000)
                        obs = _observe_visible_state(page)
                        _assert_coherent_a_or_b(obs, hash_a=hash_a, hash_b=hash_b)
                        assert obs["scene"]["project_hash"] == hash_b, obs
                        assert obs["scene"]["frame_snapshot_id"] == final["snapshot_id"], obs
                        with lock:
                            assert len(failed_paths) == 1, f"the injected failure was not exercised: {failed_paths}"
                    finally:
                        browser.close()


def test_viewer_restarted_on_same_port_is_followed_without_refresh(browser_env, tmp_path):
    """A viewer restarted on the same address numbers its states from 1 again: the open page must follow the new
    process (scene and ledger) instead of discarding its envelopes as older than the previous process's."""
    import socket

    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, run_b, hash_a, hash_b = browser_env
    watched = tmp_path / "watched_restart"
    shutil.copytree(run_a, watched)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
            with ViewerSession(resolve_target(watched), poll_interval=0.05) as session:
                session.load_initial()
                session.start()
                with LocalViewerServer(session, host="127.0.0.1", port=port, heartbeat_interval=1.0) as server:
                    page.goto(f"{server.url}?lang=en", wait_until="domcontentloaded")
                    expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)
                    # Advance the first process to B at rev 3, so its state_seq is ahead of a fresh process's.
                    for revision, src in ((2, run_b), (3, run_a), (4, run_b)):
                        _replace_dir_from_subprocess(src, watched)
                        _wait_for_revision(session, revision)
                    expect(page.locator("#app")).to_have_attribute("data-revision", "4", timeout=20000)
                    obs_old = _observe_visible_state(page)
                    assert obs_old["scene"]["project_hash"] == hash_b, obs_old

            # A new viewer process on the same port, now watching A again (rev 1, state_seq 1).
            _replace_dir_from_subprocess(run_a, watched)
            with ViewerSession(resolve_target(watched), poll_interval=0.05) as session:
                new_snap = session.load_initial().snapshot
                session.start()
                with LocalViewerServer(session, host="127.0.0.1", port=port, heartbeat_interval=1.0):
                    expect(page.locator("#app")).to_have_attribute("data-snapshot-id", new_snap["snapshot_id"], timeout=30000)
                    obs_new = _observe_visible_state(page)
                    _assert_coherent_a_or_b(obs_new, hash_a=hash_a, hash_b=hash_b)
                    assert obs_new["scene"]["project_hash"] == hash_a, obs_new
                    assert obs_new["app_revision"] == "1", obs_new
                    # Later edits on the new process are followed too.
                    _replace_dir_from_subprocess(run_b, watched)
                    _wait_for_revision(session, 2)
                    expect(page.locator("#app")).to_have_attribute("data-revision", "2", timeout=20000)
                    obs_next = _observe_visible_state(page)
                    _assert_coherent_a_or_b(obs_next, hash_a=hash_a, hash_b=hash_b)
                    assert obs_next["scene"]["project_hash"] == hash_b, obs_next
        finally:
            browser.close()


def test_snapshot_api_failure_is_retried_until_it_recovers(browser_env, tmp_path):
    """A failed /api/snapshot read (HTTP 503) must be retried on its own: once the API answers again the page shows
    the latest run (scene and ledger), clears the read error and is live again, without a refresh or another write."""
    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, run_b, hash_a, hash_b = browser_env
    watched = tmp_path / "watched_api_503"
    shutil.copytree(run_a, watched)

    failing = threading.Event()
    failed_reads: list[str] = []

    def on_request(path: str):
        if failing.is_set() and path.split("?", 1)[0] == "/api/snapshot":
            failed_reads.append(path)
            return 503, b"injected failure"
        return None

    with ViewerSession(resolve_target(watched), poll_interval=0.05) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=1.0) as server:
            with _DelayingProxy(server.host, server.port, on_request=on_request) as proxy:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                    try:
                        page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                        page.goto(f"{proxy.url}?lang=en", wait_until="domcontentloaded")
                        expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)

                        failing.set()
                        _replace_dir_from_subprocess(run_b, watched)
                        _wait_for_revision(session, 2)
                        expect(page.locator("#banner-error")).to_contain_text("/api/snapshot", timeout=15000)
                        obs_held = _observe_visible_state(page)
                        _assert_coherent_a_or_b(obs_held, hash_a=hash_a, hash_b=hash_b)
                        assert obs_held["scene"]["project_hash"] == hash_a, obs_held

                        # The API recovers; nothing is written any more, so no new event will arrive.
                        failing.clear()
                        final = session.state.envelope()["snapshot"]
                        expect(page.locator("#app")).to_have_attribute("data-snapshot-id", final["snapshot_id"], timeout=20000)
                        expect(page.locator("#banner-error")).to_be_hidden(timeout=10000)
                        expect(page.locator("#badge-live")).not_to_have_class(re.compile(r"\berr\b"), timeout=10000)
                        obs = _observe_visible_state(page)
                        _assert_coherent_a_or_b(obs, hash_a=hash_a, hash_b=hash_b)
                        assert obs["scene"]["project_hash"] == hash_b, obs
                        assert failed_reads, "the injected API failure was not exercised"
                    finally:
                        failing.clear()
                        browser.close()


# ------------------------------------------------------------------------------------------------------------------
# Project + saved run followed through a Project edit (stale) and a re-run (current again): kit #45 V1 and V2.

_HIDDEN_STATE_JS = """() => {
    const app = document.getElementById('app');
    const pill = (id) => {
        const n = document.getElementById(id);
        return {
            hidden: n.classList.contains('hidden'),
            text: n.textContent,
            aria_hidden: n.getAttribute('aria-hidden'),
            class_name: n.className,
        };
    };
    const hiddenWithText = [];
    document.querySelectorAll('.pill.hidden, #frame-updating.hidden').forEach((n) => {
        if ((n.textContent || '') !== '' || n.getAttribute('aria-hidden') !== 'true') {
            hiddenWithText.push(n.id || n.className);
        }
    });
    const attrs = {};
    for (const a of app.attributes) {
        if (a.name.startsWith('data-')) attrs[a.name] = a.value;
    }
    return {
        attrs: attrs,
        conserved: pill('badge-conserved'),
        freshness: pill('badge-freshness'),
        mode: pill('badge-mode'),
        geom_only: pill('badge-geom-only'),
        schematic: pill('badge-schematic'),
        updating: pill('frame-updating'),
        hidden_with_text: hiddenWithText,
        body_text: document.body.textContent,
        power_text: (document.getElementById('power-body')?.textContent || '').trim(),
    };
}"""

_CAMERA_JS = """() => {
    const f = document.querySelector('iframe.engine-frame.active');
    const v = f && f.contentWindow && f.contentWindow.__opensciViewer;
    if (!v) return null;
    const c = v.camera;
    return {
        orthographic: !!c.isOrthographicCamera,
        position: c.position.toArray(),
        target: v.controls.target.toArray(),
        up: c.up.toArray(),
        zoom: c.zoom,
        stage: [v.width, v.height],
        auto_framed: v.autoFrame !== null && v.autoFrame !== undefined,
        beams: Array.isArray(v.doc.beams) ? v.doc.beams.length : 0,
        frame_snapshot_id: f.getAttribute('data-snapshot-id') || '',
        camera_attr: f.getAttribute('data-camera') || '',
        iso_view_direction: (v.doc.camera_presets && v.doc.camera_presets.iso) ? v.doc.camera_presets.iso.view_direction : null,
    };
}"""

_STRINGS = {
    "en": {
        "conserved": "Power conserved",
        "not_conserved": "Residual outside tolerance",
        "current": "Current",
        "historical": "Historical",
        "geom_only": "Geometry Only",
        "stale_mode": "Stale Run · Project Updated",
        "computed_mode": "Computed Result",
    },
    "zh": {
        "conserved": "功率守恒",
        "not_conserved": "残差超容差",
        "current": "最新匹配",
        "historical": "历史过期",
        "geom_only": "仅几何预览",
        "stale_mode": "结果已过期 · 工程已更新",
        "computed_mode": "已计算结果",
    },
}


def _fixture_a_power(power_w: float) -> dict:
    doc = _fixture_a()
    for comp in doc["components"]:
        if comp["instance_id"] == "SRC":
            comp["source_model"]["power_w"] = power_w
    return doc


def _write_json_from_subprocess(path: Path, doc: dict) -> None:
    staged = path.parent / (path.name + ".src")
    staged.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    _copy_file_from_subprocess(staged, path)
    staged.unlink()


@pytest.fixture(scope="module")
def stale_env(browser_env, tmp_path_factory):
    """Fixture A at 1 mW (the saved run) and at 3 mW (the Project edit and its re-run): same geometry, new physics."""
    from os_optics.local import run_optical_project
    from os_optics.results import load_run

    browser_path, run_a, _run_b, hash_a, _hash_b = browser_env
    base = tmp_path_factory.mktemp("viewer-stale")
    run_3mw = base / "run_3mw"
    run_optical_project(_fixture_a_power(0.003), output_dir=run_3mw)
    hash_3mw = load_run(run_3mw, verify=True).identity()["project_hash"]
    assert hash_3mw != hash_a
    return browser_path, run_a, hash_a, run_3mw, hash_3mw


def _snapshot_api(page, server_url: str) -> dict:
    response = page.request.get(f"{server_url}api/snapshot")
    assert response.ok, response.status
    return response.json()["snapshot"]


def _expected_attrs(snap: dict) -> dict:
    """The #app state attributes the page must show for an /api/snapshot snapshot (setStateAttributes in viewer.js)."""
    power = snap["power_ledger"]
    fresh = snap["freshness"] or {}
    scene = snap["scene"] or {}
    execution = snap["execution"] or {}

    def flag(value):
        return "true" if value is True else ("false" if value is False else "")

    return {
        "data-revision": str(snap["revision"]),
        "data-snapshot-id": snap["snapshot_id"],
        "data-result-mode": snap["result_mode"],
        "data-computed": flag(snap["is_computed_result"] is True),
        "data-freshness": str(fresh.get("state") or "") if fresh.get("checked") else "",
        "data-project-hash": snap["identity"].get("project_hash") or "",
        "data-execution-outcome": execution.get("outcome") or "",
        "data-requirement-outcome": (execution.get("requirement_outcome")
                                     or snap["target_summary"]["requirement_outcome"] or ""),
        "data-power-available": flag(power["available"] is True),
        "data-power-conserved": flag(power["conserved"]) if power["available"] else "",
        "data-branch-count": str(len(snap["branches"])),
        "data-geometry-only": flag(scene.get("geometry_only") is True),
        "data-drawable-ray-count": str(scene["drawable_ray_count"]),
    }


def _assert_attrs_match_api(state: dict, snap: dict) -> None:
    expected = _expected_attrs(snap)
    shown = {k: state["attrs"].get(k) for k in expected}
    assert shown == expected, f"#app state attributes disagree with /api/snapshot: {shown} != {expected}"


def _assert_hidden_pill_empty(pill: dict, name: str) -> None:
    assert pill["hidden"], f"{name} should be hidden: {pill}"
    assert pill["text"] == "", f"hidden {name} keeps text in the DOM: {pill}"
    assert pill["aria_hidden"] == "true", f"hidden {name} is not aria-hidden: {pill}"
    assert pill["class_name"] == "pill hidden", f"hidden {name} keeps a tone class: {pill}"


def _assert_shown_pill(pill: dict, text: str, name: str) -> None:
    assert not pill["hidden"], f"{name} should be shown: {pill}"
    assert pill["text"] == text, f"{name} text: {pill}"
    assert pill["aria_hidden"] is None, f"shown {name} is aria-hidden: {pill}"


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_stale_project_hides_badges_without_text_and_states_agree(stale_env, tmp_path, lang):
    """Kit #45 V2: computed -> stale (Project edit) -> current (re-run). A hidden badge carries no text, no tone and is
    aria-hidden; the #app data attributes state the shown snapshot exactly as /api/snapshot does."""
    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, hash_a, run_3mw, hash_3mw = stale_env
    words = _STRINGS[lang]
    project = tmp_path / "project.json"
    project.write_text(json.dumps(_fixture_a_power(0.001), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    run_dir = tmp_path / "run"
    shutil.copytree(run_a, run_dir)

    with ViewerSession(resolve_target(project, run=run_dir), poll_interval=0.05) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                    console_errors: list[str] = []
                    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                    page.goto(f"{server.url}?lang={lang}", wait_until="domcontentloaded")

                    # rev 1: the saved run, computed and current.
                    expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)
                    expect(page.locator("#app")).to_have_attribute("data-status", "ok", timeout=10000)
                    s1 = page.evaluate(_HIDDEN_STATE_JS)
                    api1 = _snapshot_api(page, server.url)
                    assert api1["result_mode"] == "computed_run" and api1["power_ledger"]["conserved"] is True, api1
                    _assert_shown_pill(s1["conserved"], words["conserved"], "#badge-conserved")
                    _assert_shown_pill(s1["freshness"], words["current"], "#badge-freshness")
                    _assert_shown_pill(s1["mode"], words["computed_mode"], "#badge-mode")
                    _assert_hidden_pill_empty(s1["geom_only"], "#badge-geom-only")
                    _assert_hidden_pill_empty(s1["schematic"], "#badge-schematic")
                    assert s1["hidden_with_text"] == [], s1["hidden_with_text"]
                    assert words["geom_only"] not in s1["body_text"]
                    _assert_attrs_match_api(s1, api1)
                    assert s1["attrs"]["data-project-hash"] == hash_a

                    # rev 2: the Project is edited (3 mW), the run is historical: rays, ledger and verdict withheld.
                    _write_json_from_subprocess(project, _fixture_a_power(0.003))
                    expect(page.locator("#app")).to_have_attribute("data-revision", "2", timeout=20000)
                    expect(page.locator("#app")).to_have_attribute("data-result-mode", "stale_run", timeout=10000)
                    s2 = page.evaluate(_HIDDEN_STATE_JS)
                    api2 = _snapshot_api(page, server.url)
                    assert api2["result_mode"] == "stale_run", api2["result_mode"]
                    assert api2["power_ledger"]["available"] is False and api2["power_ledger"]["conserved"] is None
                    _assert_hidden_pill_empty(s2["conserved"], "#badge-conserved")
                    _assert_shown_pill(s2["freshness"], words["historical"], "#badge-freshness")
                    _assert_shown_pill(s2["mode"], words["stale_mode"], "#badge-mode")
                    _assert_shown_pill(s2["geom_only"], words["geom_only"], "#badge-geom-only")
                    assert s2["hidden_with_text"] == [], s2["hidden_with_text"]
                    for stale_word in (words["conserved"], words["not_conserved"],
                                       _STRINGS["en"]["conserved"], _STRINGS["zh"]["conserved"]):
                        assert stale_word not in s2["body_text"], f"stale text {stale_word!r} left in the DOM"
                    assert "mW" not in s2["power_text"], s2["power_text"]
                    _assert_attrs_match_api(s2, api2)
                    assert s2["attrs"]["data-project-hash"] == hash_3mw
                    assert s2["attrs"]["data-power-available"] == "false"
                    assert s2["attrs"]["data-power-conserved"] == ""
                    assert s2["attrs"]["data-freshness"] == "HISTORICAL"

                    # rev 3: the edited Project is re-run into the same directory: current again.
                    _replace_dir_from_subprocess(run_3mw, run_dir)
                    expect(page.locator("#app")).to_have_attribute("data-revision", "3", timeout=20000)
                    expect(page.locator("#app")).to_have_attribute("data-result-mode", "computed_run", timeout=10000)
                    s3 = page.evaluate(_HIDDEN_STATE_JS)
                    api3 = _snapshot_api(page, server.url)
                    assert abs(api3["power_ledger"]["total_input_W"] - 0.003) < 1e-12
                    assert "3 mW" in s3["power_text"], s3["power_text"]
                    _assert_shown_pill(s3["conserved"], words["conserved"], "#badge-conserved")
                    _assert_shown_pill(s3["freshness"], words["current"], "#badge-freshness")
                    _assert_hidden_pill_empty(s3["geom_only"], "#badge-geom-only")
                    assert s3["hidden_with_text"] == [], s3["hidden_with_text"]
                    assert words["geom_only"] not in s3["body_text"]
                    _assert_attrs_match_api(s3, api3)
                    assert s3["attrs"]["data-project-hash"] == hash_3mw
                    assert console_errors == [], f"unexpected browser console errors: {console_errors}"
                finally:
                    browser.close()


def _direction(pose: dict) -> list[float]:
    d = [p - t for p, t in zip(pose["position"], pose["target"], strict=True)]
    n = sum(x * x for x in d) ** 0.5
    return [x / n for x in d]


def _max_diff(a: list[float], b: list[float]) -> float:
    return max(abs(x - y) for x, y in zip(a, b, strict=True))


def _assert_same_pose(pose: dict, ref: dict, label: str) -> None:
    """Same camera: projection, line of sight, aim point and screen up. The eye position is the same too, except for a
    camera still framed by the viewer (never moved by the reader) on a drawing area of another size: the engine frames
    the same box again for the new area (its resize rule), which only moves the eye along the same line of sight."""
    assert pose is not None and ref is not None, (label, pose, ref)
    assert pose["orthographic"] == ref["orthographic"], (label, pose, ref)
    assert _max_diff(_direction(pose), _direction(ref)) <= 1e-9, f"{label}: line of sight turned: {pose} != {ref}"
    assert _max_diff(pose["target"], ref["target"]) <= 1e-6, f"{label}: aim point moved: {pose} != {ref}"
    assert _max_diff(pose["up"], ref["up"]) <= 1e-9, f"{label}: screen up turned: {pose} != {ref}"
    if pose["auto_framed"] and ref["auto_framed"] and pose["stage"] != ref["stage"]:
        return
    assert _max_diff(pose["position"], ref["position"]) <= 1e-6, f"{label}: eye moved: {pose} != {ref}"
    assert abs(pose["zoom"] - ref["zoom"]) <= 1e-9, (label, pose, ref)


def _assert_displayed_revision(page, server_url: str, pose: dict, *, revision: int, traced_mw: str | None) -> None:
    """The frame on screen, the power ledger and the status badges all show revision REVISION, as /api/snapshot does:
    traced rays with TRACED_MW of input power and "Power conserved", or (TRACED_MW None) the stale run's geometry only,
    with the ledger withheld and the conserved badge cleared (hidden, empty, aria-hidden)."""
    words = _STRINGS["en"]
    state = page.evaluate(_HIDDEN_STATE_JS)
    api = _snapshot_api(page, server_url)
    assert api["revision"] == revision, api["revision"]
    assert state["attrs"]["data-snapshot-id"] == api["snapshot_id"] == pose["frame_snapshot_id"], (state, pose)
    _assert_attrs_match_api(state, api)
    assert state["hidden_with_text"] == [], state["hidden_with_text"]
    if traced_mw is not None:
        assert api["result_mode"] == "computed_run" and api["power_ledger"]["conserved"] is True, api
        assert pose["beams"] > 0, pose
        assert f"{traced_mw} mW" in state["power_text"], state["power_text"]
        _assert_shown_pill(state["conserved"], words["conserved"], "#badge-conserved")
        _assert_shown_pill(state["freshness"], words["current"], "#badge-freshness")
        _assert_shown_pill(state["mode"], words["computed_mode"], "#badge-mode")
        _assert_hidden_pill_empty(state["geom_only"], "#badge-geom-only")
    else:
        assert api["result_mode"] == "stale_run" and api["power_ledger"]["available"] is False, api
        assert pose["beams"] == 0, pose
        assert "mW" not in state["power_text"], state["power_text"]
        _assert_hidden_pill_empty(state["conserved"], "#badge-conserved")
        _assert_shown_pill(state["freshness"], words["historical"], "#badge-freshness")
        _assert_shown_pill(state["mode"], words["stale_mode"], "#badge-mode")
        _assert_shown_pill(state["geom_only"], words["geom_only"], "#badge-geom-only")
        assert words["conserved"] not in state["body_text"] and words["not_conserved"] not in state["body_text"]


@pytest.mark.parametrize("moved", [False, True], ids=["auto-framed", "user-moved"])
def test_camera_pose_survives_rays_to_geometry_only_and_back(stale_env, tmp_path, moved):
    """Kit #45 V1: the camera the reader looks through is kept when the view goes from traced rays (computed run) to
    geometry only (stale run) and back (re-run), whether the reader moved it or left the engine's framing. At each
    revision the rays, the power ledger and the status shown are those of the displayed revision: the conserved badge
    of the traced run is cleared on the stale one and comes back with the re-run's 3 mW."""
    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, hash_a, run_3mw, hash_3mw = stale_env
    project = tmp_path / "project.json"
    project.write_text(json.dumps(_fixture_a_power(0.001), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    run_dir = tmp_path / "run"
    shutil.copytree(run_a, run_dir)

    with ViewerSession(resolve_target(project, run=run_dir), poll_interval=0.05) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                    console_errors: list[str] = []
                    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                    page.goto(f"{server.url}?lang=en", wait_until="domcontentloaded")
                    expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)
                    expect(page.locator("#app")).to_have_attribute("data-status", "ok", timeout=10000)
                    pose1 = page.evaluate(_CAMERA_JS)
                    assert pose1 is not None and pose1["beams"] > 0, pose1
                    _assert_displayed_revision(page, server.url, pose1, revision=1, traced_mw="1")

                    if moved:
                        # Orbit like a reader: a real drag on the 3D view (OrbitControls), then a wheel zoom.
                        box = page.locator("iframe.engine-frame.active").bounding_box()
                        cx, cy = box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5
                        page.mouse.move(cx, cy)
                        page.mouse.down()
                        for step in range(1, 11):
                            page.mouse.move(cx + 14 * step, cy + 6 * step)
                        page.mouse.up()
                        page.mouse.wheel(0, -240)
                        page.wait_for_timeout(300)
                        moved_pose = page.evaluate(_CAMERA_JS)
                        assert not moved_pose["auto_framed"], moved_pose
                        assert _max_diff(moved_pose["position"], pose1["position"]) > 1.0, (moved_pose, pose1)
                        assert _max_diff(_direction(moved_pose), _direction(pose1)) > 1e-3, (moved_pose, pose1)
                        reference = moved_pose
                    else:
                        reference = pose1

                    # rev 2: geometry only (stale run).
                    _write_json_from_subprocess(project, _fixture_a_power(0.003))
                    expect(page.locator("#app")).to_have_attribute("data-revision", "2", timeout=20000)
                    expect(page.locator("#app")).to_have_attribute("data-status", "ok", timeout=10000)
                    pose2 = page.evaluate(_CAMERA_JS)
                    assert pose2["beams"] == 0 and pose2["frame_snapshot_id"] != pose1["frame_snapshot_id"], pose2
                    _assert_displayed_revision(page, server.url, pose2, revision=2, traced_mw=None)
                    _assert_same_pose(pose2, reference, "rays -> geometry only")
                    assert pose2["auto_framed"] == (not moved), pose2

                    # rev 3: traced rays again (re-run).
                    _replace_dir_from_subprocess(run_3mw, run_dir)
                    expect(page.locator("#app")).to_have_attribute("data-revision", "3", timeout=20000)
                    expect(page.locator("#app")).to_have_attribute("data-status", "ok", timeout=10000)
                    pose3 = page.evaluate(_CAMERA_JS)
                    assert pose3["beams"] > 0, pose3
                    _assert_displayed_revision(page, server.url, pose3, revision=3, traced_mw="3")
                    assert "1 mW" not in page.evaluate(_HIDDEN_STATE_JS)["power_text"]
                    _assert_same_pose(pose3, reference, "geometry only -> rays")

                    # A resize keeps the line of sight: an auto-framed camera is framed again on the same box, a camera
                    # the reader moved stays aimed where it was.
                    page.set_viewport_size({"width": 1180, "height": 800})
                    page.wait_for_timeout(300)
                    pose4 = page.evaluate(_CAMERA_JS)
                    assert _max_diff(_direction(pose4), _direction(reference)) <= 1e-6, (pose4, reference)
                    if moved:
                        assert _max_diff(pose4["target"], reference["target"]) <= 1e-6, (pose4, reference)

                    if not moved:
                        # Nothing to carry (a page opened on a stale revision): the geometry-only view still starts on
                        # the traced view's direction, as it is framed like the historical run's view.
                        _write_json_from_subprocess(project, _fixture_a_power(0.002))
                        expect(page.locator("#app")).to_have_attribute("data-revision", "4", timeout=20000)
                        fresh = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                        fresh.goto(f"{server.url}?lang=en", wait_until="domcontentloaded")
                        expect(fresh.locator("#app")).to_have_attribute("data-result-mode", "stale_run", timeout=20000)
                        expect(fresh.locator("#app")).to_have_attribute("data-status", "ok", timeout=10000)
                        fresh_pose = fresh.evaluate(_CAMERA_JS)
                        assert fresh_pose["beams"] == 0 and fresh_pose["camera_attr"] == "default", fresh_pose
                        assert fresh_pose["iso_view_direction"] == pose3["iso_view_direction"], (fresh_pose, pose3)
                        assert _max_diff(_direction(fresh_pose), _direction(pose1)) <= 1e-6, (fresh_pose, pose1)
                        assert _max_diff(fresh_pose["up"], pose1["up"]) <= 1e-6, (fresh_pose, pose1)
                    # The page states which frames took the reader's camera: the first frame keeps the engine's framing.
                    assert (pose1["camera_attr"], pose2["camera_attr"], pose3["camera_attr"]) == (
                        "default", "carried", "carried"), (pose1, pose2, pose3)
                    assert console_errors == [], f"unexpected browser console errors: {console_errors}"
                finally:
                    browser.close()


def _moved_plane_fixture() -> dict:
    """Fixture A with its ``reference`` plane on the other side of the beam splitter: another box to frame. (Farther out
    on the same side it would leave the default framing, which skips far planes.)"""
    doc = _fixture_a()
    plane = next(o for o in doc["observations"] if o["observation_id"] == "reference")
    plane["pose"]["position_mm"][1] *= -1.0
    return doc


_CORNERS_JS = """() => {
    const v = document.querySelector('iframe.engine-frame.active').contentWindow.__opensciViewer;
    const b = v.focusBox, out = [];
    v.camera.updateMatrixWorld();
    for (let i = 0; i < 8; i++) {
        const p = b.min.clone();
        if (i & 1) p.x = b.max.x;
        if (i & 2) p.y = b.max.y;
        if (i & 4) p.z = b.max.z;
        const q = p.clone().project(v.camera);
        out.push([q.x, q.y]);
    }
    return {corners: out, y: [b.min.y, b.max.y]};
}"""


@pytest.mark.parametrize("moved", [False, True], ids=["auto-framed", "user-moved"])
def test_a_revision_that_moves_parts_is_framed_whole_unless_the_reader_moved_the_camera(stale_env, tmp_path, moved):
    """Kit #69: a camera the reader never moved keeps its line of sight and frames the new revision's own design; one
    the reader moved stays where it is."""
    from playwright.sync_api import expect, sync_playwright

    project = tmp_path / "project.json"
    project.write_text(json.dumps(_fixture_a()), encoding="utf-8")
    with ViewerSession(resolve_target(project), poll_interval=0.05) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=stale_env[0], headless=True)
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                    page.goto(f"{server.url}?lang=en", wait_until="domcontentloaded")
                    expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)
                    before = page.evaluate(_CAMERA_JS)
                    assert page.evaluate(_CORNERS_JS)["y"][1] > 90.0
                    if moved:
                        box = page.locator("iframe.engine-frame.active").bounding_box()
                        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                        page.mouse.down()
                        page.mouse.move(box["x"] + box["width"] / 2 + 90, box["y"] + box["height"] / 2 + 40, steps=6)
                        page.mouse.up()
                        before = page.evaluate(_CAMERA_JS)
                        assert not before["auto_framed"], before
                    _write_json_from_subprocess(project, _moved_plane_fixture())
                    expect(page.locator("#app")).to_have_attribute("data-revision", "2", timeout=20000)
                    after, view = page.evaluate(_CAMERA_JS), page.evaluate(_CORNERS_JS)
                    assert view["y"][0] < -90.0, view
                    if moved:
                        _assert_same_pose(after, before, "the reader's camera")
                    else:
                        assert after["auto_framed"]
                        assert _max_diff(_direction(after), _direction(before)) <= 1e-9, (after, before)
                        assert _max_diff(after["up"], before["up"]) <= 1e-9, (after, before)
                        assert max(abs(c) for corner in view["corners"] for c in corner) <= 1.0, view
                finally:
                    browser.close()


def test_a_project_with_a_mistyped_key_names_it_beside_the_result_status(browser_env, tmp_path):
    """The page only counted the problems; the key was inside the folded snapshot details."""
    from playwright.sync_api import expect, sync_playwright

    project = tmp_path / "project.json"
    project.write_text(json.dumps(_fixture_a()).replace('"wavelength_nm"', '"wavelenght_nm"', 1), encoding="utf-8")
    with ViewerSession(resolve_target(project), poll_interval=0.05) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_env[0], headless=True)
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                    page.goto(f"{server.url}?lang=en", wait_until="domcontentloaded")
                    expect(page.locator(".inline-alert.err")).to_contain_text("wavelenght_nm", timeout=20000)
                finally:
                    browser.close()


def test_the_syncing_overlay_follows_the_language(browser_env, tmp_path):
    """Kit #72: switching the language while a revision loads writes the overlay again in the new language."""
    from playwright.sync_api import expect, sync_playwright

    project = tmp_path / "project.json"
    project.write_text(json.dumps(_fixture_a()), encoding="utf-8")
    held: list = []
    with ViewerSession(resolve_target(project), poll_interval=0.05) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_env[0], headless=True)
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 840}, locale="en-US")
                    page.goto(f"{server.url}?lang=en", wait_until="domcontentloaded")
                    expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)
                    holding = [True]
                    page.route("**/view.json*", lambda route: held.append(route) if holding else route.continue_())
                    _write_json_from_subprocess(project, _fixture_a_power(0.003))
                    overlay = page.locator("#frame-updating")
                    expect(overlay).to_have_text("Syncing Rev #2\u2026", timeout=20000)
                    page.locator("#btn-lang-zh").click()
                    expect(overlay).to_have_text("\u6b63\u5728\u540c\u6b65 Rev #2\u2026")
                    holding.clear()
                    for route in held:
                        route.continue_()
                    expect(page.locator("#app")).to_have_attribute("data-revision", "2", timeout=20000)
                    expect(overlay).to_have_text("")
                finally:
                    browser.close()


# ------------------------------------------------------------------------------------------------------------------
# scripts/released_viewer_check.py end to end in this environment (its package setup replaced; the published-wheel
# check is run by hand with that script): a fresh evidence directory receives the record and the screenshots.


def _released_check_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("released_viewer_check_e2e", ROOT / "scripts" / "released_viewer_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_released_viewer_check_writes_its_evidence_into_a_fresh_directory(browser_env, tmp_path, monkeypatch, capsys,
                                                                         request):
    import os_optics
    import os_optics_kit

    browser_path = browser_env[0]
    rvc = _released_check_module()
    bindir = Path(sys.executable).parent
    tools = {name: shutil.which(name, path=str(bindir)) for name in ("os-optics", "os-optics-kit")}
    if not all(tools.values()):
        if REQUIRE_BROWSER:
            pytest.fail(f"the os-optics and os-optics-kit commands are required next to {sys.executable}: {tools}")
        pytest.skip("the os-optics and os-optics-kit commands are not installed next to this interpreter")

    def this_environment(work, args, record):  # instead of the PyPI wheels: the engine and kit under test here
        record["packages"] = {"kit_from": "test-environment", "wheels": [], "freeze": [],
                              "os_optics_version_output": "", "os_optics_kit_version_output": "",
                              "imported": {"os_optics": os_optics.__file__, "os_optics_kit": os_optics_kit.__file__,
                                           "engine_version": os_optics.__version__,
                                           "kit_version": os_optics_kit.__version__},
                              "imported_from_product_venv": False}
        return {"venv": sys.prefix, "python": sys.executable, "os_optics": tools["os-optics"],
                "os_optics_kit": tools["os-optics-kit"]}

    def this_harness(work, args, record):
        record["harness"] = {"venv": sys.prefix, "playwright": None, "engine_importable": True, "kit_importable": True}
        return {"venv": sys.prefix, "python": sys.executable}

    monkeypatch.setattr(rvc, "setup_product", this_environment)
    monkeypatch.setattr(rvc, "setup_harness", this_harness)
    monkeypatch.setenv("OPENSCI_CATALOG_URL", "http://127.0.0.1:9/api/v1/catalog")  # no catalog service is needed
    # The script refuses an evidence or work directory inside the checkout, and CI puts pytest's basetemp there
    # (--basetemp=run-alignment/viewer-proof): then the run goes to a new temporary directory outside the checkout.
    area = tmp_path
    if rvc.within(rvc.real_path(tmp_path), rvc.real_path(rvc.REPO_ROOT)):
        area = Path(tempfile.mkdtemp(prefix="released-viewer-check-e2e-"))
        request.addfinalizer(lambda: shutil.rmtree(area, ignore_errors=True))
        assert not rvc.within(rvc.real_path(area), rvc.real_path(rvc.REPO_ROOT)), area
        # the refusal itself, in this layout: nothing is created inside the checkout or outside it
        assert rvc.main([str(tmp_path / "in-checkout"), "--work-dir", str(area / "refused-work")]) == rvc.SETUP_ERROR
        assert "is the checkout" in json.loads(capsys.readouterr().out.strip().splitlines()[-1])["message"]
        assert not (tmp_path / "in-checkout").exists() and not (area / "refused-work").exists()
    (area / "sibling.txt").write_text("sibling sentinel\n", encoding="utf-8")
    out = area / "new" / "evidence"

    status = rvc.main([str(out), "--work-dir", str(area / "work"), "--browser", browser_path,
                       "--engine-version", os_optics.__version__, "--kit-version", os_optics_kit.__version__,
                       "--no-known-defects"])

    printed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    record = json.loads((out / "released-viewer-check.json").read_text(encoding="utf-8"))
    assert status in (0, 1) and record.get("setup_error") is None, (printed, record.get("setup_error"))
    assert record["evidence_dir"]["was"] == "new"
    # the setup checks are about the PyPI wheels and the isolated harness, which this run replaces
    drive_checks = {c["id"]: c["outcome"] for c in record["checks"] if c["step"] != "setup"}
    assert drive_checks.get("D.sequence_completed") == "pass", record["checks"]
    assert all(outcome in ("pass", "not_applicable") for outcome in drive_checks.values()), [
        (c["id"], c["outcome"], c["details"]) for c in record["checks"] if c["step"] != "setup"
        and c["outcome"] not in ("pass", "not_applicable")]
    assert {"R1.rays_ledger_status_together", "R2.stale_withheld", "R3.rays_ledger_status_together",
            "R2.camera_kept", "R3.camera_kept", "W.one_page_load"} <= set(drive_checks)
    screenshots = {rev: record["revisions"][rev]["screenshot"] for rev in ("rev1", "rev2", "rev3")}
    assert [shot["file"] for shot in screenshots.values()] == [
        "rev1-saved-run.png", "rev2-project-edit-stale.png", "rev3-rerun-current.png"]
    for shot in screenshots.values():
        assert (out / shot["file"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        assert rvc.sha256_file(out / shot["file"]) == shot["sha256"]
    index = json.loads((out / rvc.EVIDENCE_INDEX).read_text(encoding="utf-8"))
    written = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()
                     and p.name != rvc.EVIDENCE_INDEX)
    assert sorted(index["files"]) == written and index["dirs"] == ["engine"], (index, written)
    assert (area / "sibling.txt").read_text(encoding="utf-8") == "sibling sentinel\n"


# ------------------------------------------------------------------------------------------------ live: shared helpers
def _live_browser_path() -> str:
    """Chromium for the live page tests (skips, or fails under OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1, without it)."""
    if REQUIRE_BROWSER:
        import os_optics  # noqa: F401
        import playwright.sync_api  # noqa: F401
    else:
        pytest.importorskip("os_optics")
        pytest.importorskip("playwright.sync_api")
    browser_path = render.find_browser(None)
    if not browser_path:
        if REQUIRE_BROWSER:
            pytest.fail("Chrome/Chromium is required when OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1")
        pytest.skip("Chrome/Chromium is not installed")
    return browser_path


@contextlib.contextmanager
def _live_server(channel: Path, *, lost_s: float | None = None, port: int = 0, tree: Path | None = None):
    """A real ``view --live`` server (the zoom case as its home scene) over ``channel`` (``port`` 0: a free one;
    ``tree``: a design-tree workspace, as ``--tree DIR``)."""
    project = ROOT / "cases" / "three-group-zoom" / "project.json"
    with ViewerSession(resolve_target(project), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=port, heartbeat_interval=2.0, live_channel=channel,
                               live_lost_s=lost_s, tree=tree) as server:
            yield server


def _live_project(path: Path, power_w: float, *, compute_budget: dict | None = None) -> Path:
    """A small Project (the detector case at ``power_w``): every power is another content, so another version."""
    doc = _fixture_a()
    for comp in doc["components"]:
        if comp["instance_id"] == "SRC":
            comp["source_model"]["power_w"] = power_w
    if compute_budget is not None:
        doc["compute_budget"] = compute_budget
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


def _live_run(channel: Path, project: Path, out_dir: Path, **options) -> dict:
    """``live run`` of ``project`` (the Engine for real, a verified result); returns its ``{"live": ...}`` identity."""
    import io

    from os_optics_kit.live.capture import run_stream
    from tests.workflow_fixtures import catalog_available, pinned_catalog

    release = pinned_catalog(project)
    if release is not None and not catalog_available(release):
        pytest.skip(f"catalog release {release}, which {project.name} pins, is not stored here")
    err = io.StringIO()
    code = run_stream(project, out_dir, channel=channel, stdout=io.StringIO(), stderr=err, **options)
    assert code in (0, 1, 2, 3), (code, err.getvalue())
    found = [json.loads(line)["live"] for line in err.getvalue().splitlines() if line.startswith('{"live"')]
    assert len(found) == 1 and found[0]["attempt"], err.getvalue()
    return found[0]


def _undetermined_project(path: Path, *, targets: int | None = 1) -> Path:
    """A catalog-free Project that the Engine completes with every target met and its status undetermined (``UNKNOWN``):
    the cylindrical light sheet, whose glass states no bulk loss here (``BULK_LOSS_NOT_ESTABLISHED``), with its first
    ``targets`` targets (all of them for None)."""
    doc = json.loads((ROOT / "cases" / "cylindrical-light-sheet" / "project.json").read_text(encoding="utf-8"))
    for material in doc["model_materials"]:
        material.pop("absorption_coefficient_per_mm", None)
    doc["targets"] = doc["targets"][:targets]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


def _on_bench(channel: Path, *cases: str) -> None:
    """Draws these designs on a laboratory bench whatever ``auto`` makes of them (``live case style CASE bench``)."""
    from os_optics_kit.live import scene_style

    for case in cases:
        scene_style.write_setting(channel, case, "bench")


class _LiveAttempt:
    """An attempt written the way ``live run`` writes one (registration, the attempt claim, heartbeats every second
    from a thread, progress records on demand), with no Engine behind it. ``wrapper_pid``: the process it names as its
    wrapper (default this one: alive); ``host``: the machine it names (another one: judged by heartbeats only);
    ``started_ago``: how long ago it says it started; ``run_dir``: the run directory it names; ``project_sha256``: the
    registered bytes' digest it names (as this kit's ``live run`` does; default none, as earlier kits wrote)."""

    def __init__(self, channel: Path, case: str, project: Path, *, beat: bool = True, wrapper_pid: int | None = None,
                 host: str | None = None, wavelengths: tuple[float, ...] = (550.0,), started_ago: float = 0.0,
                 run_dir: Path | None = None, project_sha256: str | None = None, **options) -> None:
        import socket
        from datetime import datetime, timezone

        from os_optics_kit.live import registry
        from os_optics_kit.study.store import process_state

        self.reg = registry.register(channel, case, project, Path(project).read_bytes(), **options)
        self.writer = registry.AttemptWriter(channel, case, self.reg.version_id)
        pid = os.getpid() if wrapper_pid is None else wrapper_pid
        token = process_state(pid)[1]
        now = time.time() - started_ago
        self.n = self.writer.begin({
            "label": options.get("label"), "agent": options.get("agent"), "project": Path(project).as_posix(),
            "run_dir": (Path(run_dir) if run_dir is not None else Path(project).parent / f"run-{case}").as_posix(),
            "started_at": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "started_t": now, "pid": pid, "wrapper_pid": pid, "host": host or socket.gethostname(),
            "process_started": token, "compute_budget": None, "wavelengths_nm": list(wavelengths), "changes": None,
            "engine_args": [], **({"project_sha256": project_sha256} if project_sha256 else {})})
        assert self.n is not None, self.writer.error
        self.key = f"{case}/{self.n}"
        self.version = self.reg.version_id
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if beat:
            self.writer.beat()
            self._thread = threading.Thread(target=self._beat, daemon=True)
            self._thread.start()

    def _beat(self) -> None:
        while not self._stop.wait(1.0):
            self.writer.beat()

    def progress(self, done: int, total: int = 20) -> None:
        self.writer.event({"event": "progress", "phase": "trace", "done": done, "total": total, "unit": "paths"})

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def end(self, exit_code: int = 0, *, run_dir: Path | None = None, manifest: bool = False,
            finished_ago: float = 0.0) -> None:
        """The end record: with ``manifest``, naming the manifest ``run_dir`` holds now as this attempt's result (as
        ``live run`` does after the Engine moved it into place); ``finished_ago``: its finish time that long ago."""
        from unittest import mock

        from os_optics_kit.live import registry
        from os_optics_kit.live.channel import file_identity

        self.stop()
        folder = Path(run_dir) if run_dir is not None else Path(self.writer.channel).parent / "no-run"
        identity = file_identity(folder / "manifest.json") if manifest else None
        if manifest:
            assert identity is not None, folder
        stamp = registry._stamp
        with mock.patch.object(registry, "_stamp", lambda t=None: stamp(time.time() - finished_ago if t is None else t)):
            self.writer.end(exit_code=exit_code, run_dir=folder.as_posix(), execution_outcome=None, run_manifest=identity)


def _dead_pid() -> int:
    """The id of a process that has exited (and been reaped) on this machine."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


# one row per tab: its case key (from the toggle's case), classes, texts, accent; the seats' heads
_LIVE_TABS_JS = """() => { const L = window.__live;
  const tabs = Array.from(document.querySelectorAll('#tabs-track .tabw')).map(w => { const t = w.querySelector('.tab');
    return {cls: t.className, title: t.querySelector('.label').textContent, who: t.querySelector('.who').textContent,
            act: t.querySelector('.act').textContent, st: t.querySelector('.st').textContent,
            accent: w.style.getPropertyValue('--accent'), toggle: w.querySelector('.vt-toggle').getAttribute('aria-label')}; });
  return {order: L.live.caseOrder.slice(), tabs: tabs,
          seats: Array.from(document.querySelectorAll('#seats .seat .seat-name')).map(e => e.textContent),
          seatRows: L.panels.debug().seats.map(s => [s[3], s[1]]), nums: L.panels.debug().nums,
          show: {caseKey: L.show.caseKey, attemptKey: L.show.attemptKey, pinned: L.show.pinned, auto: L.selector.auto}}; }"""
# the version tree: open, its rows (version, level, badges, attempts), where focus is
_LIVE_TREE_JS = """() => { const v = document.getElementById('vtree'), a = document.activeElement;
  return {open: !v.hidden, label: v.getAttribute('aria-label'), role: v.getAttribute('role'),
          tree: !!v.querySelector('[role=tree]'), focus: a ? (a.getAttribute('data-f') || a.className) : null,
          inside: v.contains(a), focusTag: a ? a.tagName : null,
          rows: Array.from(v.querySelectorAll('[role=treeitem]')).map(r => ({v: r.getAttribute('data-v'),
            level: r.getAttribute('aria-level'), expanded: r.getAttribute('aria-expanded'),
            selected: r.getAttribute('aria-selected'), guide: (r.querySelector('.vt-g') || {}).textContent || '',
            badges: Array.from(r.querySelectorAll('.vt-b')).map(b => b.textContent),
            score: (r.querySelector('.vt-score') || {}).textContent || '',
            atts: Array.from(r.querySelectorAll('.vt-att')).map(b => [b.getAttribute('data-a'), b.textContent]),
            audits: Array.from(r.querySelectorAll('a.vt-audit')).map(u => [u.getAttribute('href'), u.target])}))}; }"""


# ------------------------------------------------------------------------------------------------ live camera direction
_LIVE_CAM_JS = """() => { const L = window.__live, d = L.director, e = L.stage.camera.position, b = document.getElementById('camdir');
  return {cam: L.camera(), eye: [e.x, e.y, e.z], fitD: d.fitCur ? d.fitCur.D : null, shot: d.shot && d.shot.kind,
          mode: d.mode, layoutK: d.layoutK, from: !!d.from, auto: L.selector.auto,
          btnOn: b.classList.contains('on'), pressed: b.getAttribute('aria-pressed'), text: b.textContent}; }"""
# samples the camera in the page every 100 ms for `ms`: the largest eye travel relative to the HOME distance, the shots,
# the largest layoutK seen
_LIVE_SAMPLE_JS = """(ms) => new Promise(res => { const L = window.__live, d = L.director, c = L.stage.camera.position;
  const e0 = c.clone(); let dev = 0, k = 0; const shots = new Set();
  const iv = setInterval(() => { dev = Math.max(dev, c.distanceTo(e0) / d.fitCur.D); k = Math.max(k, d.layoutK); shots.add(d.shot.kind); }, 100);
  setTimeout(() => { clearInterval(iv); res({dev: dev, layoutK: k, shots: Array.from(shots)}); }, ms); })"""


def test_live_camera_direction_toggles_between_directed_and_fixed_wide(tmp_path):
    """Kit #116: `D` and the #camdir control switch the live camera between directed and fixed wide, independent of the
    stream selection (AUTO stays on). Fixed wide holds the camera still (no drift, no close-up); a result is revealed in
    place and handed to the page without camera motion; an edit glows in place. Toggling mid close-up eases back to
    HOME; toggling back to direction with an edit pending eases onto the edit. ?camera=wide starts fixed wide."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    # one running design case without geometry (its Project is no Project: no preview, no scene): it is on air (the
    # page leaves the director's mode alone) over the home bench, which the director frames
    blank = tmp_path / "blank.json"
    blank.write_text('{"note": "not a Project"}', encoding="utf-8")
    attempt = _LiveAttempt(tmp_path / "channel", "s1", blank, label="S")
    with _live_server(tmp_path / "channel") as server:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="en-US")
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(server.url, wait_until="domcontentloaded")
                page.wait_for_function("() => { const L = window.__live; return !!(L && L.director.model && L.director.fitCur "
                                       "&& L.show.caseKey === 's1'); }", timeout=30000)
                st = page.evaluate(_LIVE_CAM_JS)
                assert (st["cam"], st["btnOn"], st["pressed"], st["text"], st["auto"]) == ("directed", True, "true", "DIRECT", True), st

                # a close-up on air, then D: an ease back to HOME, and the camera stays there
                page.evaluate("() => { const d = window.__live.director; d.mode = 'compute'; "
                              "d.play(d.shotFor('glass', {hold: [60, 60]}), 'ease', 0.4); }")
                page.wait_for_function("() => window.__live.director.layoutK > 0.99", timeout=15000)
                page.keyboard.press("d")
                st = page.evaluate(_LIVE_CAM_JS)
                assert (st["cam"], st["btnOn"], st["pressed"], st["auto"]) == ("wide", False, "false", True), st
                page.wait_for_function("() => { const d = window.__live.director; return d.layoutK === 0 && !d.from; }",
                                       timeout=15000)
                still = page.evaluate(_LIVE_SAMPLE_JS, 1500)
                assert still["dev"] < 1e-6 and still["shots"] == ["home"] and still["layoutK"] == 0, still

                # a drag still turns the camera; after a pause it eases back to the same fixed wide view
                wide = page.evaluate(_LIVE_CAM_JS)
                page.mouse.move(640, 420)
                page.mouse.down()
                for step in range(1, 11):
                    page.mouse.move(640 + step * 14, 420 + step * 3)
                page.mouse.up()
                dragged = page.evaluate(_LIVE_CAM_JS)
                assert max(abs(a - b) for a, b in zip(dragged["eye"], wide["eye"])) > 0.01 * wide["fitD"], dragged
                page.wait_for_function("() => { const d = window.__live.director; return !d.paused && !d.from; }",
                                       timeout=20000)
                back = page.evaluate(_LIVE_CAM_JS)
                assert max(abs(a - b) for a, b in zip(back["eye"], wide["eye"])) < 1e-6 * wide["fitD"], (back, wide)

                # a result: the light runs in place, the page gets the hand-over, the camera never moves
                page.evaluate("() => { const d = window.__live.director; window.__got = []; const f = d.onReturnHome; "
                              "d.onReturnHome = r => { window.__got.push(r); if (f) f(r); }; d.onResult(false); }")
                st = page.evaluate(_LIVE_CAM_JS)
                assert st["mode"] == "reveal", st
                still = page.evaluate(_LIVE_SAMPLE_JS, 5500)
                assert still["dev"] < 1e-6 and still["shots"] == ["home"] and still["layoutK"] == 0, still
                assert page.evaluate("() => window.__got") == ["result"]
                assert page.evaluate("() => window.__live.director.revealHead") == 1.2

                # an edit: glows in place (mode edit), no ease onto it
                page.evaluate("() => { const d = window.__live.director, f = d.model.frame; "
                              "d.onAttempt({point: f.center.clone(), radius: f.radius}, true); }")
                still = page.evaluate(_LIVE_SAMPLE_JS, 2500)
                assert still["dev"] < 1e-6 and still["shots"] == ["home"] and still["layoutK"] == 0, still
                assert page.evaluate(_LIVE_CAM_JS)["mode"] == "edit"

                # back to direction (the control): the pending edit gets its ease
                page.click("#camdir")
                st = page.evaluate(_LIVE_CAM_JS)
                assert (st["cam"], st["btnOn"], st["pressed"], st["auto"]) == ("directed", True, "true", True), st
                page.wait_for_function("() => { const d = window.__live.director; return d.shot.kind === 'edit' && d.layoutK > 0.5; }",
                                       timeout=20000)
                page.keyboard.press("D")
                page.wait_for_function("() => { const d = window.__live.director; return d.layoutK === 0 && !d.from && d.shot.kind === 'home'; }",
                                       timeout=15000)
                assert page.evaluate(_LIVE_CAM_JS)["cam"] == "wide"

                # ?camera=wide starts fixed wide
                page2 = browser.new_page(viewport={"width": 1024, "height": 768}, locale="en-US")
                page2.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
                page2.wait_for_function("() => { const L = window.__live; return !!(L && L.director.model && L.director.fitCur); }",
                                        timeout=30000)
                st = page2.evaluate(_LIVE_CAM_JS)
                assert (st["cam"], st["btnOn"], st["pressed"]) == ("wide", False, "false"), st
                still = page2.evaluate(_LIVE_SAMPLE_JS, 1500)
                assert still["dev"] < 1e-6 and still["shots"] == ["home"], still
                assert not errors, errors
            finally:
                browser.close()
    attempt.stop()


# the camera exactly as it renders, and what the hold control says; the page clock moved on by `s` seconds, two frames each
_LIVE_HOLD_JS = """() => { const L = window.__live, c = L.stage.camera, b = document.getElementById('holdview');
  return {pose: [...c.position.toArray(), ...L.orbit.target.toArray(), c.fov, c.zoom], fitD: L.director.fitCur.D,
          home: L.director.fitCur.eye.toArray(), pressed: b.getAttribute('aria-pressed'), on: b.classList.contains('on'),
          caseKey: L.show.caseKey, attemptKey: L.show.attemptKey, bench: L.show.model.attemptKey,
          owner: L.show.model.owner, auto: L.selector.auto, head: L.director.revealHead}; }"""
_LIVE_PASS_JS = """async s => { const frame = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  for (let t = 0; t < s; t += 5) { window.__live.advance(5); await frame(); } }"""


def _assert_same_view(st: dict, ref: dict) -> None:
    assert max(abs(a - b) for a, b in zip(st["pose"], ref["pose"])) < 1e-9 * ref["fitD"], (st, ref)


#: every camera plan the page went through once a design is on air (mode, shot), from its first script on
_LIVE_PLANS_JS = """(() => { const seen = window.__plans = [];
  const look = () => { const L = window.__live, d = L && L.director;
    if (L && L.show && L.show.attempt && d.shot) { const p = d.mode + ' ' + d.shot.kind; if (seen[seen.length - 1] !== p) seen.push(p); }
    requestAnimationFrame(look); };
  requestAnimationFrame(look); })();"""


def test_live_page_built_again_in_its_tab_shows_a_seen_result_at_once(tmp_path):
    """A result's close-ups play when a tab first shows it. The page built again in that tab (the workbench back from
    its chat, a reload) opens on the bench with the whole light on it, the result in place, the camera at HOME. A newer
    result still gets its own show there, and another tab still gets the first one."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    with _live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="en-US")
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script(_LIVE_PLANS_JS)
            page.goto(server.url, wait_until="domcontentloaded")
            page.wait_for_function(_LIVE_READY_JS, timeout=30000)
            _live_run(channel, _live_project(tmp_path / "a" / "lens.json", 0.001), tmp_path / "run-1", case="lens",
                      case_title="Lens relay")
            page.wait_for_function("() => window.__plans.includes('reveal follow')", timeout=30000)

            page.reload(wait_until="domcontentloaded")
            page.wait_for_function(_LIVE_READY_JS, timeout=30000)
            page.wait_for_function("() => window.__live.show.attempt === 'lens/1'", timeout=30000)
            back = page.evaluate("() => { const L = window.__live, a = L.live.atts['lens/1']; "
                                 "return {head: L.director.revealHead, landed: a.landed}; }")
            assert back == {"head": 1.2, "landed": True}, back
            page.evaluate(_LIVE_PASS_JS, 15)
            assert page.evaluate("() => window.__plans") == ["settled home"]

            _live_run(channel, _live_project(tmp_path / "a" / "lens.json", 0.002), tmp_path / "run-2", case="lens")
            page.wait_for_function("() => window.__live.show.attempt === 'lens/2' && window.__plans.includes('reveal follow')",
                                   timeout=30000)
            assert not errors, errors

            other = browser.new_page(viewport={"width": 1280, "height": 800}, locale="en-US")
            other.add_init_script(_LIVE_PLANS_JS)
            other.goto(server.url, wait_until="domcontentloaded")
            other.wait_for_function("() => window.__plans.includes('reveal follow')", timeout=30000)
        finally:
            browser.close()


def test_live_hold_keeps_the_viewers_framing_until_released(tmp_path):
    """Kit #251: "Hold this view" keeps position, target and zoom exactly while time passes, a result of the design is
    revealed and lands and its next version comes on air; orbit and zoom still work and stay; AUTO waits. Releasing
    returns to the automatic camera. Going to another design ends the hold (its bench needs its own framing)."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    project = _live_project(tmp_path / "a" / "lens.json", 0.001)
    run = _engine_run(project, tmp_path / "run-a")
    beta = _LiveAttempt(channel, "beta", _live_project(tmp_path / "b" / "beta.json", 0.004), title="Beta")
    alpha = _LiveAttempt(channel, "alpha", project, title="Alpha", run_dir=run)
    newer = None

    def orbit_and_zoom(page):
        page.mouse.move(720, 400)
        page.mouse.down()
        page.mouse.move(860, 430, steps=5)
        page.mouse.up()
        page.mouse.wheel(0, -300)
        page.evaluate(_TWO_FRAMES_JS)
        return page.evaluate(_LIVE_HOLD_JS)

    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page, errors = _live_page(browser, server.url)
                    page.wait_for_function("() => window.__live.show.model && window.__live.show.model.owner === 'alpha'",
                                           timeout=30000)
                    before = page.evaluate(_LIVE_HOLD_JS)
                    assert (before["pressed"], before["on"], before["auto"]) == ("false", False, True), before
                    orbit_and_zoom(page)
                    page.click("#holdview")
                    held = page.evaluate(_LIVE_HOLD_JS)
                    assert (held["pressed"], held["on"]) == ("true", True), held
                    assert max(abs(a - b) for a, b in zip(held["pose"], before["pose"])) > 0.05 * held["fitD"], held

                    # two minutes: past the resume delay, close-ups and AUTO's rotation to the other running design
                    page.evaluate(_LIVE_PASS_JS, 120)
                    st = page.evaluate(_LIVE_HOLD_JS)
                    _assert_same_view(st, held)
                    assert (st["caseKey"], st["auto"], st["pressed"]) == ("alpha", True, "true"), st

                    # the viewer still orbits and zooms, and that framing stays
                    moved = orbit_and_zoom(page)
                    assert max(abs(a - b) for a, b in zip(moved["pose"], held["pose"])) > 0.05 * held["fitD"], moved
                    page.evaluate(_LIVE_PASS_JS, 30)
                    _assert_same_view(page.evaluate(_LIVE_HOLD_JS), moved)

                    # the design's result is revealed and lands, then its next version is on air: the same view
                    alpha.end(0, run_dir=run, manifest=True)
                    _wait_atts(page, "A['alpha/1'].landed && L.director.revealHead === 1.2", 60000)
                    _assert_same_view(page.evaluate(_LIVE_HOLD_JS), moved)
                    newer = _LiveAttempt(channel, "alpha", _live_project(tmp_path / "a2" / "lens.json", 0.002))
                    _wait_atts(page, "A['alpha/2'] && A['alpha/2'].snapshot")
                    page.evaluate(_LIVE_PASS_JS, 40)
                    page.wait_for_function("() => window.__live.show.model.attemptKey === 'alpha/2'", timeout=30000)
                    st = page.evaluate(_LIVE_HOLD_JS)
                    _assert_same_view(st, moved)
                    assert (st["caseKey"], st["pressed"]) == ("alpha", "true"), st

                    # released from the keyboard: back to the wide shot, then the director's close-ups
                    page.evaluate("() => document.getElementById('auto').focus()")
                    page.keyboard.press("h")
                    assert page.evaluate(_LIVE_HOLD_JS)["pressed"] == "false"
                    page.wait_for_function("() => { const d = window.__live.director; return !d.from && d.shot.kind === 'home'; }",
                                           timeout=15000)
                    st = page.evaluate(_LIVE_HOLD_JS)
                    assert max(abs(a - b) for a, b in zip(st["pose"], st["home"])) < 0.15 * st["fitD"], st
                    page.wait_for_function("() => { const L = window.__live; L.advance(1); return L.director.layoutK > 0.5; }",
                                           timeout=30000)

                    # held again (Space on the control), then the other design's tab: its bench, framed whole
                    page.focus("#holdview")
                    page.keyboard.press("Space")
                    orbit_and_zoom(page)
                    st = page.evaluate(_LIVE_HOLD_JS)
                    assert st["pressed"] == "true" and st["owner"] == st["caseKey"], st
                    other = {"alpha": "beta", "beta": "alpha"}[st["caseKey"]]
                    page.click(f"#tabs-track .tab:has-text('{other.title()}')")
                    page.wait_for_function("o => window.__live.show.model.owner === o", arg=other, timeout=30000)
                    page.evaluate(_TWO_FRAMES_JS)
                    st = page.evaluate(_LIVE_HOLD_JS)
                    assert (st["pressed"], st["on"], st["caseKey"]) == ("false", False, other), st
                    assert max(abs(a - b) for a, b in zip(st["pose"], st["home"])) < 0.15 * st["fitD"], st
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        for attempt in (alpha, beta, newer):
            if attempt is not None:
                attempt.stop()


# ------------------------------------------------------------------------------------------------- live rate instrument
_LIVE_DECK_JS = """() => { const L = window.__live, d = L.panels.debug().deck;
  return {events: d.events, commands: d.commands, rows: d.rows, big: document.querySelector('#rate-v b').textContent,
          total: document.getElementById('rate-n').textContent,
          unit: document.querySelector('.dp-rate .dp-h em').textContent}; }"""


def test_live_rate_counts_observed_events_and_keeps_commands_apart(tmp_path):
    """Kit #116: the deck's 03 RATE instrument reads ev/s and counts every live interaction on the channel by its seat
    (a dispatch, each Engine progress record, a run's end): the events total rises by exactly those and the big number
    leaves 0, while the command total (and "Σ 1 cmd") counts the one dispatch only, before and after more progress."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"  # empty when the page connects: nothing is backfilled as a command
    blank = tmp_path / "blank.json"
    blank.write_text('{"note": "not a Project"}', encoding="utf-8")
    writer = None
    with _live_server(channel) as server:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="en-US")
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(server.url, wait_until="domcontentloaded")
                page.wait_for_function("() => { const L = window.__live; return !!(L && L.panels && L.live.connected "
                                       "&& L.live.liveSeq !== null && !L.live.resyncing && L.panels.backfilled); }",
                                       timeout=30000)
                st = page.evaluate(_LIVE_DECK_JS)
                assert (st["unit"], st["events"], st["commands"], st["total"]) == ("ev/s", 0, 0, ""), st

                def wait_for_deck(events):
                    # Events count immediately. The command row appears on the log's next beat.
                    page.wait_for_function("""n => {
                        const deck = window.__live.panels.debug().deck;
                        return deck.events >= n && deck.rows >= 1;
                    }""", arg=events, timeout=15000)

                # one dispatch and three Engine progress records, seen live: four events, one command
                writer = _LiveAttempt(channel, "s1", blank, label="S", agent="agent-a", title="zoom")
                assert writer.n == 1
                for done in range(1, 4):
                    writer.progress(done)
                wait_for_deck(4)
                page.wait_for_function("() => document.querySelector('#rate-v b').textContent !== '0'",
                                       timeout=5000)
                st = page.evaluate(_LIVE_DECK_JS)
                assert (st["events"], st["commands"], st["rows"], st["total"]) == (4, 1, 1, "Σ 1 cmd"), st
                assert float(st["big"]) > 0, st

                # more progress: more events, still the one command
                for done in range(4, 9):
                    writer.progress(done)
                wait_for_deck(9)
                st = page.evaluate(_LIVE_DECK_JS)
                assert (st["events"], st["commands"], st["rows"], st["total"]) == (9, 1, 1, "Σ 1 cmd"), st
                assert float(st["big"]) > 0, st

                # the run's end is one more event, not a command
                writer.stop()
                writer.writer.end(exit_code=0, run_dir=str(tmp_path / "run"), execution_outcome="COMPLETED")
                wait_for_deck(10)
                page.wait_for_function("() => window.__live.live.atts['s1/1'].status === 'finished'", timeout=5000)
                st = page.evaluate(_LIVE_DECK_JS)
                assert (st["events"], st["commands"], st["rows"], st["total"]) == (10, 1, 1, "Σ 1 cmd"), st
                assert not errors, errors
            finally:
                browser.close()


# ------------------------------------------------------------------------------------------------- live brand corner
# the brand corner, the tab row and the seats: rects, the line's text boxes and baselines, the links' texts/targets, and
# what sits at each link's centre. A baseline is where a zero-size inline-block on the element sits
_LIVE_BRAND_JS = """() => { const r = el => { const b = el.getBoundingClientRect();
    return {left: b.left, top: b.top, right: b.right, bottom: b.bottom, width: b.width, height: b.height}; };
  const words = el => { const g = document.createRange(); g.selectNodeContents(el); return r(g); };
  const base = el => { if (!el) return null; const m = document.createElement('span');
    m.style.cssText = 'display:inline-block;width:0;height:0;padding:0;border:0;vertical-align:baseline';
    el.appendChild(m); const y = m.getBoundingClientRect().bottom; m.remove(); return y; };
  const brand = document.getElementById('brand'), links = Array.from(brand.querySelectorAll('a'));
  const tab = document.querySelector('#tabs-track .tab'), seat = document.querySelector('#seats .seat');
  const top = document.getElementById('top'), name = brand.querySelector('.brand-name'), url = brand.querySelector('.brand-url');
  const cs = getComputedStyle(brand), gh = brand.querySelector('.brand-gh'), us = getComputedStyle(url);
  return {brand: r(brand), opacity: cs.opacity, visibility: cs.visibility, slim: brand.classList.contains('slim'),
          frame: [cs.borderTopColor, cs.backgroundImage], gh: [getComputedStyle(gh).visibility, gh.inert],
          name: words(name), dot: words(brand.querySelector('.brand-dot')), urlText: words(url),
          urlFont: [us.fontSize, us.letterSpacing],
          base: {name: base(name), url: base(url), label: base(tab && tab.querySelector('.label'))},
          texts: Array.from(brand.querySelectorAll('.brand-name, a')).map(e => e.textContent.trim()),
          brandText: brand.innerText.replace(/\\s+/g, ' ').trim(),
          links: links.map(a => { const b = a.getBoundingClientRect(), x = b.left + b.width / 2, y = b.top + b.height / 2;
            return {cls: a.className, text: a.textContent.trim(), href: a.href, target: a.target, rel: a.rel, rect: r(a),
                    hit: document.elementFromPoint(x, y) === a}; }),
          top: r(top), padLeft: getComputedStyle(top).paddingLeft,
          tabs: r(document.getElementById('tabs')), tab: tab && r(tab),
          ntabs: document.querySelectorAll('#tabs-track .tab').length,
          seats: r(document.getElementById('seats')), seat: seat && r(seat),
          nseats: document.querySelectorAll('#seats .seat').length,
          connected: window.__live.live.connected}; }"""
_TWO_FRAMES_JS = "() => new Promise(res => requestAnimationFrame(() => requestAnimationFrame(() => res(true))))"
# the director's layout has settled at k (0 HOME, 1 close-up) and the brand's words have stopped gliding
_LIVE_SETTLED_JS = """(k) => window.__live.show.k === k
  && !document.getAnimations().some(a => a.id === 'brand-glide' && a.playState !== 'finished')"""
# the viewport is (w, h) and nothing in the brand corner is still moving (glides, fades, transitions)
_BRAND_STILL_JS = """([w, h]) => window.innerWidth === w && window.innerHeight === h
  && !document.getElementById('brand').getAnimations({subtree: true}).some(a => a.playState === 'running')"""
# the close-up's layout and line where no director gets there (a stream with no bench of its own holds show.k at 0):
# what the page sets past halfway (--k, .slim, an inert GitHub link), without the glide
_LIVE_CLOSE_UP_JS = """(on) => { document.getElementById('live-app').style.setProperty('--k', on ? '1' : '0');
  const brand = document.getElementById('brand'); brand.classList.toggle('slim', on);
  brand.querySelector('.brand-gh').inert = on; }"""


def _assert_brand_line(cu: dict, wide: dict, where: str) -> None:
    """The close-up's one line, against the wide corner at the same viewport."""
    b, w, top = cu["brand"], wide["brand"], cu["top"]
    assert cu["slim"] and cu["brandText"] == "OS Optics · opensci-optics.com", (where, cu)
    alphas = re.findall(r"rgba\([^)]*,\s*([\d.]+)\)", " ".join(cu["frame"]))
    assert len(alphas) == 3 and all(float(a) == 0 for a in alphas), (where, cu["frame"])
    # the corner keeps its left, top and width; it ends at the tab row's bottom
    assert (b["left"], b["top"], b["width"]) == (w["left"], w["top"], w["width"]), (where, b, w)
    assert abs(b["bottom"] - top["bottom"]) < 0.5, (where, b, top)
    # the words lie inside it and the top row, in order, with room to spare at the right; the name stays put
    for part in ("name", "dot", "urlText"):
        t = cu[part]
        assert t["width"] > 0 and t["left"] >= b["left"] and t["right"] <= b["right"] - 2, (where, part, t, b)
        assert t["top"] >= top["top"] and t["bottom"] <= top["bottom"], (where, part, t, top)
    assert cu["name"]["right"] <= cu["dot"]["left"] and cu["dot"]["right"] <= cu["urlText"]["left"], (where, cu)
    assert abs(cu["name"]["left"] - wide["name"]["left"]) <= 4, (where, cu["name"], wide["name"])
    # on the tab labels' baseline, when there are tabs; the address no smaller than in the wide corner
    if cu["base"]["label"] is not None:
        for part in ("name", "url"):
            assert abs(cu["base"][part] - cu["base"]["label"]) <= 1, (where, part, cu["base"])
    assert cu["urlFont"] == wide["urlFont"], (where, cu["urlFont"], wide["urlFont"])
    # the tab row does not move
    assert (cu["padLeft"], cu["tabs"], cu["tab"]) == (wide["padLeft"], wide["tabs"], wide["tab"]), (where, cu, wide)
    # only the website takes clicks; the GitHub link is hidden and inert
    gh, url = ({a["cls"]: a for a in cu["links"]}[c] for c in ("brand-gh", "brand-url"))
    assert cu["gh"] == ["hidden", True] and not gh["hit"] and url["hit"], (where, cu)


def test_live_brand_corner_reserves_the_upper_left_and_opens_links_in_new_tabs(tmp_path):
    """Kit #116: the live page's brand corner sits at the upper left (1920x1080, where it is at least 240 px wide; 1280x720;
    900x700): the workstream tabs start right of it and the agent seats below it; it reads "OS Optics", "GitHub" and
    "opensci-optics.com", both links fit inside it and are the element at their own centre. In a close-up its frame and
    background are gone and it is one line at the left end of the tab row, "OS Optics · opensci-optics.com": the same
    left and width, its bottom at the tab row's, the words inside it on the tab labels' baseline, the address as large as
    in the wide corner; the tabs stay where they were. The website is still a link, the GitHub link takes no click and
    no focus. `D` back to the fixed wide view restores the corner exactly, with its GitHub link. Each link opens in a new
    page (no opener), while the live page keeps its URL and its connection."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    channel.mkdir()
    sites = {"https://opensci-optics.com/": "brand-url", "https://github.com/JunLin615/os-optics": "brand-gh"}
    blank = tmp_path / "blank.json"
    blank.write_text('{"note": "not a Project"}', encoding="utf-8")
    attempts: list = []
    with _live_server(channel) as server:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1920, "height": 1080}, locale="en-US")
                # the two sites never leave this machine: each answers with a tiny local page
                routed: list[str] = []

                def fulfill(route):
                    routed.append(route.request.url)
                    route.fulfill(status=200, content_type="text/html",
                                  body="<!doctype html><title>stand-in</title><p>stand-in</p>")
                context.route("https://opensci-optics.com/**", fulfill)
                context.route("https://github.com/**", fulfill)
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))

                def opens(click, url, where):
                    with context.expect_page(timeout=10000) as opened:
                        click()
                    popup = opened.value
                    popup.wait_for_load_state("domcontentloaded", timeout=10000)
                    assert popup.url == url, (where, popup.url)
                    assert popup.evaluate("() => window.opener") is None, (where, url)
                    popup.close()
                    assert page.evaluate("() => window.__live.live.connected") is True, (where, url)

                def measure(width, height):
                    page.set_viewport_size({"width": width, "height": height})
                    page.evaluate(_TWO_FRAMES_JS)
                    page.wait_for_function(_BRAND_STILL_JS, arg=[width, height], timeout=10000)
                    return page.evaluate(_LIVE_BRAND_JS)

                # no stream yet: the director frames the home bench, the wide corner at both sizes...
                page.goto(server.url, wait_until="domcontentloaded")
                page.wait_for_function("() => { const L = window.__live; return !!(L && L.live.connected "
                                       "&& L.director.fitCur && L.camera() === 'directed'); }", timeout=30000)
                page.wait_for_function(_LIVE_SETTLED_JS, arg=0, timeout=10000)
                wide = {(w, h): measure(w, h) for w, h in ((900, 700), (1920, 1080))}
                st = wide[(1920, 1080)]
                assert (st["slim"], st["brandText"], st["gh"]) == (False, "OS Optics GitHub opensci-optics.com",
                                                                   ["visible", False]), st
                # ...and pushes into a close-up: the one line in the tab row, the GitHub link hidden and inert
                page.evaluate("() => { const d = window.__live.director; d.mode = 'compute'; "
                              "d.play(d.shotFor('glass', {hold: [60, 60]}), 'ease', 0.6); }")
                page.wait_for_function(_LIVE_SETTLED_JS, arg=1, timeout=15000)
                for (width, height), ref in wide.items():
                    cu = measure(width, height)
                    _assert_brand_line(cu, ref, f"close-up {width}x{height}")
                gh = {a["cls"]: a for a in cu["links"]}["brand-gh"]
                # keyboard focus passes the GitHub link by; a click where it was opens nothing
                page.evaluate("() => document.activeElement && document.activeElement.blur()")
                focused = []
                for _ in range(4):
                    page.keyboard.press("Tab")
                    focused.append(page.evaluate("() => document.activeElement.className"))
                assert focused[0] == "brand-url" and not any("brand-gh" in f for f in focused), focused
                page.evaluate("() => document.activeElement.blur()")
                page.mouse.click(gh["rect"]["left"] + gh["rect"]["width"] / 2, gh["rect"]["top"] + gh["rect"]["height"] / 2)
                page.wait_for_timeout(800)
                assert len(context.pages) == 1, [p.url for p in context.pages]
                opens(lambda: page.click("#brand a.brand-url"), "https://opensci-optics.com/", "close-up")
                # D: back to the fixed wide view, the corner whole again with its GitHub link
                page.keyboard.press("d")
                page.wait_for_function(_LIVE_SETTLED_JS, arg=0, timeout=15000)
                back = measure(1920, 1080)
                assert (back["slim"], back["brandText"], back["gh"]) == (False, st["brandText"], ["visible", False]), back
                for part in ("brand", "frame", "links", "name", "urlText", "tabs"):
                    assert back[part] == st[part], (part, back[part], st[part])
                opens(lambda: page.click("#brand a.brand-gh"), "https://github.com/JunLin615/os-optics", "wide")

                # four running design cases of two agents: a tab and a seat per case
                for sid, agent in (("s1", "agent-a"), ("s2", "agent-a"), ("s3", "agent-b"), ("s4", "agent-b")):
                    attempts.append(_LiveAttempt(channel, sid, blank, label=sid.upper(), agent=agent,
                                                 title="zoom " + sid))
                live_url = server.url + "?camera=wide"
                page.goto(live_url, wait_until="domcontentloaded")
                page.wait_for_function("() => { const L = window.__live; return !!(L && L.live.connected "
                                       "&& document.querySelectorAll('#tabs-track .tab').length === 4 "
                                       "&& document.querySelectorAll('#seats .seat').length === 4); }",
                                       timeout=30000)

                for width, height in ((1920, 1080), (1280, 720), (900, 700)):
                    size = f"{width}x{height}"
                    st = measure(width, height)
                    assert (st["ntabs"], st["nseats"], st["opacity"], st["visibility"]) == (4, 4, "1", "visible"), (size, st)
                    assert st["texts"] == ["OS Optics", "GitHub", "opensci-optics.com"], (size, st["texts"])
                    assert st["brandText"] == "OS Optics GitHub opensci-optics.com", (size, st["brandText"])
                    assert {a["href"]: a["cls"] for a in st["links"]} == sites, (size, st["links"])
                    b = st["brand"]
                    for a in st["links"]:
                        assert a["target"] == "_blank" and "noopener" in a["rel"].split(), (size, a)
                        # the link fits inside the corner, and nothing covers its centre
                        assert (a["rect"]["left"] >= b["left"] and a["rect"]["right"] <= b["right"]
                                and a["rect"]["top"] >= b["top"] and a["rect"]["bottom"] <= b["bottom"]), (size, a, b)
                        assert a["rect"]["width"] > 0 and a["rect"]["height"] > 0 and a["hit"], (size, a)
                    # The four short labels fit even when AUTO follows the last case. A clipped
                    # first tab can go unnoticed when AUTO happens to stay on the first one.
                    overflow = page.locator("#tabs").evaluate("n => n.scrollWidth - n.clientWidth")
                    assert overflow <= 1, (size, overflow)
                    # tabs start right of the corner, seats below it
                    assert st["tabs"]["left"] >= b["right"] and st["tab"]["left"] >= b["right"], (size, st)
                    assert st["seats"]["top"] >= b["bottom"] and st["seat"]["top"] >= b["bottom"], (size, st)
                    # the close-up: the seats move away, the line sits among the live tabs, the website opens
                    page.evaluate(_LIVE_CLOSE_UP_JS, True)
                    cu = measure(width, height)
                    assert cu["seats"]["left"] < st["seats"]["left"] - 20, (size, cu["seats"], st["seats"])
                    _assert_brand_line(cu, st, f"close-up {size}")
                    if width == 1920:  # 240 px, as before, unless these fonts make the line longer: then just enough
                        slack = cu["brand"]["right"] - cu["urlText"]["right"]
                        assert abs(b["width"] - 240) < 0.5 or (b["width"] > 240 and slack < 4.5), (size, b, slack)
                    assert cu["tab"]["left"] >= b["right"], (size, cu["tab"], b)
                    opens(lambda: page.click("#brand a.brand-url"), "https://opensci-optics.com/", f"close-up {size}")
                    assert page.url == live_url, (size, page.url)
                    # back to the wide corner, exactly as it was
                    page.evaluate(_LIVE_CLOSE_UP_JS, False)
                    back = measure(width, height)
                    for part in ("brand", "frame", "gh", "links", "name", "urlText", "tabs", "tab", "seats"):
                        assert back[part] == st[part], (size, part, back[part], st[part])

                    # each link opens a new page; the broadcast stays on its own URL, connected
                    for url, cls in sites.items():
                        opens(lambda: page.click(f"#brand a.{cls}"), url, size)
                        assert page.url == live_url, (size, page.url)
                # the website: once in the close-up, then per size in the close-up and the wide corner; GitHub: wide
                url, gh_url = sites
                assert sorted(routed) == sorted([url] * 7 + [gh_url] * 4), routed
                assert len(context.pages) == 1, [p.url for p in context.pages]
                assert not errors, errors
            finally:
                browser.close()


# ------------------------------------------------------------------------------------------- live design cases and history
# a page with the live hub connected and its state read
_LIVE_READY_JS = """() => { const L = window.__live; return !!(L && L.live.connected && L.live.liveSeq !== null
  && !L.live.resyncing && L.director.fitCur); }"""
# every attempt the page holds: status, liveness, version, verified, when its result counts from, page clock
_LIVE_ATTS_JS = """() => { const L = window.__live, out = {};
  Object.keys(L.live.atts).forEach(k => { const a = L.live.atts[k];
    out[k] = {status: a.status, liveness: a.liveness, version: a.versionId, current: L.isCurrent(a), resultAt: a.resultAt,
              landed: a.landed, superseded: a.superseded}; });
  return {atts: out, now: L.now()}; }"""
# records every flight the flows layer starts from the page's first script on (a result's hand-over flies 'R:<attempt>')
_LIVE_FLIGHT_LOG_JS = """(() => { window.__flights = []; let v;
  Object.defineProperty(window, 'LiveFlows', {configurable: true, get: () => v, set: x => { v = x;
    const f = x.Flows.prototype.flight;
    x.Flows.prototype.flight = function (key) { window.__flights.push(key); return f.apply(this, arguments); }; }}); })();"""


def _live_page(browser, url: str, *, width: int = 1440, height: int = 900, flights: bool = False):
    """A live page at ``url`` with its errors collected (``flights``: every flight recorded in ``window.__flights``)."""
    page = browser.new_page(viewport={"width": width, "height": height}, locale="en-US")
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    if flights:
        page.add_init_script(_LIVE_FLIGHT_LOG_JS)
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_function(_LIVE_READY_JS, timeout=30000)
    return page, errors


def _wait_atts(page, condition: str, timeout: float = 30000) -> dict:
    """Waits until ``condition`` (a JS expression over ``A``, the page's attempts by key) holds; returns the attempts."""
    page.wait_for_function("() => { const L = window.__live, A = L.live.atts; try { return !!(" + condition + "); } "
                           "catch (e) { return false; } }", timeout=timeout)
    return page.evaluate(_LIVE_ATTS_JS)["atts"]


def test_live_page_keeps_one_tab_and_one_seat_per_design_case(tmp_path):
    """One tab and one seat per design case, whatever its versions, attempts, agents and Project file names: a case
    that gets new versions (other files, a branch, another agent) and a second running attempt keeps its one tab (same
    place, same accent) and its one seat; the attempts list under the case; the deck counts attempts and results."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    first = _live_run(channel, _live_project(tmp_path / "w1" / "alpha.json", 0.001), tmp_path / "run-a1",
                      case="alpha", case_title="Alpha lens", agent="agent-a")
    assert (first["version"], first["attempt"]) == ("v1", 1), first
    beta = _LiveAttempt(channel, "beta", _live_project(tmp_path / "b1" / "beta.json", 0.004), title="Beta",
                        agent="agent-b")
    beta2 = None
    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page, errors = _live_page(browser, server.url)
                    _wait_atts(page, "A['alpha/1'] && L.isCurrent(A['alpha/1']) && A['beta/1']")
                    before = page.evaluate(_LIVE_TABS_JS)
                    assert before["order"] == ["alpha", "beta"], before
                    assert [t["title"] for t in before["tabs"]] == ["Alpha lens", "Beta"], before

                    # while the page watches: two more versions of alpha from other files (the second a branch from
                    # v1, by another agent), and a second attempt of beta on a new version from another file
                    second = _live_run(channel, _live_project(tmp_path / "w2" / "alpha-wider.json", 0.002),
                                       tmp_path / "run-a2", case="alpha", agent="agent-a")
                    third = _live_run(channel, _live_project(tmp_path / "w3" / "project.json", 0.003),
                                      tmp_path / "run-a3", case="alpha", parent="v1", agent="agent-c")
                    assert [(r["version"], r["parent"], r["attempt"]) for r in (second, third)] == [
                        ("v2", "v1", 2), ("v3", "v1", 3)], (second, third)
                    beta2 = _LiveAttempt(channel, "beta", _live_project(tmp_path / "b2" / "beta-next.json", 0.005),
                                         agent="agent-b")
                    assert (beta2.version, beta2.n) == ("v2", 2)
                    atts = _wait_atts(page, "A['alpha/3'] && L.isCurrent(A['alpha/3']) && L.isCurrent(A['alpha/2']) "
                                            "&& A['beta/2'] && A['beta/2'].status === 'running'")
                    assert sorted(atts) == ["alpha/1", "alpha/2", "alpha/3", "beta/1", "beta/2"], atts
                    assert [atts[k]["version"] for k in ("alpha/1", "alpha/2", "alpha/3", "beta/1", "beta/2")] == [
                        "v1", "v2", "v3", "v1", "v2"], atts
                    page.wait_for_function("() => window.__live.panels.debug().nums.done === '3'", timeout=15000)
                    after = page.evaluate(_LIVE_TABS_JS)
                    # still two tabs, two seats, in place, same accents
                    assert after["order"] == ["alpha", "beta"], after
                    assert [(t["title"], t["accent"]) for t in after["tabs"]] == [
                        (t["title"], t["accent"]) for t in before["tabs"]], (before, after)
                    assert len({t["accent"] for t in after["tabs"]}) == 2, after
                    assert [t["toggle"] for t in after["tabs"]] == ["Version history of Alpha lens",
                                                                   "Version history of Beta"], after
                    assert after["seats"] == ["Alpha lens", "Beta"], after
                    assert sorted(k for k, _rows in after["seatRows"]) == ["alpha", "beta"], after
                    assert page.evaluate("() => document.querySelectorAll('#tabs-track .tab').length") == 2
                    assert page.evaluate("() => document.querySelectorAll('#seats .seat').length") == 2
                    # the attempts sit under their case; its agents are the seat's
                    cases = page.evaluate("""() => { const C = window.__live.live.cases;
                      return Object.keys(C).sort().map(k => [k, C[k].attList.map(a => a.id), Object.keys(C[k].versions).sort(),
                                                             C[k].current, C[k].agents.slice().sort()]); }""")
                    assert cases == [["alpha", ["alpha/1", "alpha/2", "alpha/3"], ["v1", "v2", "v3"], "v3",
                                      ["agent-a", "agent-c"]],
                                     ["beta", ["beta/1", "beta/2"], ["v1", "v2"], "v2", ["agent-b"]]], cases
                    # beta runs two attempts (two versions) on one tab; the deck: two running, three done
                    assert after["tabs"][1]["act"] == "2 runs in progress", after
                    assert (after["nums"]["running"], after["nums"]["done"]) == ("2", "3"), after
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        beta.stop()
        if beta2 is not None:
            beta2.stop()


def test_live_version_tree_opens_and_moves_with_the_keyboard(tmp_path):
    """The version-tree disclosure beside a case's tab: Tab from the tab reaches its toggle, Enter opens the popover
    (a dialog holding a tree) with focus on the version on air. The tree shows the branch (v2 and v3 both from v1),
    CURRENT on v3, IN PROGRESS and ON AIR on v2 (a running attempt), each version's attempts (verified, running, lost) and
    an audit link per attempt opening in a new page. Up/Down/Home/End move between versions, Left collapses then goes
    to the parent, Right enters the attempts and moves along them, Escape closes and puts focus back on the toggle
    without touching the selection."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    projects = [_live_project(tmp_path / f"p{k}" / "lens.json", 0.001 * k) for k in (1, 2, 3)]
    _live_run(channel, projects[0], tmp_path / "run-1", case="alpha", case_title="Alpha lens", agent="agent-a")
    _live_run(channel, projects[1], tmp_path / "run-2", case="alpha", agent="agent-a")
    _live_run(channel, projects[2], tmp_path / "run-3", case="alpha", parent="v1", agent="agent-b")
    # results from before the page (a fresh one would be revealed on air first)
    _age_channel_results(channel, 300.0)
    # v2 runs again (v3 stays current); a v1 attempt whose wrapper is gone is lost
    running = _LiveAttempt(channel, "alpha", projects[1], keep_current=True, agent="agent-a")
    lost = _LiveAttempt(channel, "alpha", projects[0], keep_current=True, beat=False, wrapper_pid=_dead_pid())
    assert (running.key, running.version, lost.key, lost.version) == ("alpha/4", "v2", "alpha/5", "v1")
    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page, errors = _live_page(browser, server.url)
                    _wait_atts(page, "L.isCurrent(A['alpha/3']) && L.isCurrent(A['alpha/2']) && L.isCurrent(A['alpha/1']) "
                                     "&& A['alpha/4'].status === 'running' && A['alpha/5'].status === 'lost' "
                                     "&& L.show.attemptKey === 'alpha/4'")
                    toggle = "#tabs-track .tabw .vt-toggle"
                    assert page.get_attribute(toggle, "aria-expanded") == "false"
                    assert page.get_attribute(toggle, "aria-controls") == "vtree"
                    page.focus("#tabs-track .tab")
                    page.keyboard.press("Tab")
                    assert page.evaluate("() => document.activeElement.classList.contains('vt-toggle')")
                    page.keyboard.press("Enter")
                    page.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=5000)
                    tree = page.evaluate(_LIVE_TREE_JS)
                    assert page.get_attribute(toggle, "aria-expanded") == "true"
                    assert (tree["role"], tree["label"], tree["tree"], tree["inside"]) == (
                        "dialog", "Version history of Alpha lens", True, True), tree
                    assert tree["focus"] == "v:v2", tree
                    rows = {r["v"]: r for r in tree["rows"]}
                    assert [r["v"] for r in tree["rows"]] == ["v1", "v2", "v3"], tree
                    assert [(r["level"], r["guide"]) for r in tree["rows"]] == [("1", ""), ("2", "├─"), ("2", "└─")], tree
                    assert rows["v3"]["badges"] == ["CURRENT"], rows
                    assert rows["v2"]["badges"] == ["IN PROGRESS", "ON AIR"] and rows["v2"]["selected"] == "true", rows
                    assert rows["v1"]["badges"] == [] and rows["v1"]["selected"] == "false", rows
                    assert [a for a, _ in rows["v1"]["atts"]] == ["alpha/1", "alpha/5"], rows
                    assert [a for a, _ in rows["v2"]["atts"]] == ["alpha/2", "alpha/4"], rows
                    assert [a for a, _ in rows["v3"]["atts"]] == ["alpha/3"], rows
                    chips = {a: t for r in tree["rows"] for a, t in r["atts"]}
                    assert chips["alpha/4"] == "a4 ⟳" and chips["alpha/5"] == "a5 lost", chips
                    for key, version in (("alpha/1", "v1"), ("alpha/2", "v2"), ("alpha/3", "v3")):
                        # a verified attempt: its score (or a tick); its version shows its latest verified score
                        assert chips[key].startswith(key.replace("alpha/", "a") + " ") and chips[key][-1] != "⟳", chips
                        assert rows[version]["score"] and rows[version]["score"] == chips[key].split(" ", 1)[1], rows
                    assert rows["v1"]["audits"][0] == ["/audit?stream=alpha%2F1", "_blank"], rows

                    # moving through the versions
                    def press(key):
                        page.keyboard.press(key)
                        return page.evaluate(_LIVE_TREE_JS)
                    assert press("ArrowDown")["focus"] == "v:v3"
                    assert press("ArrowDown")["focus"] == "v:v3"
                    assert press("ArrowUp")["focus"] == "v:v2"
                    assert press("Home")["focus"] == "v:v1"
                    assert press("End")["focus"] == "v:v3"
                    t = press("ArrowLeft")      # v3's attempts fold away
                    assert t["focus"] == "v:v3" and {r["v"]: r for r in t["rows"]}["v3"]["expanded"] == "false", t
                    assert press("ArrowLeft")["focus"] == "v:v1"   # then to its parent
                    assert press("ArrowRight")["focus"] == "a:alpha/1"
                    assert press("ArrowRight")["focus"] == "u:alpha/1"
                    assert press("ArrowRight")["focus"] == "a:alpha/5"
                    assert press("ArrowLeft")["focus"] == "u:alpha/1"
                    t = press("Escape")
                    assert (t["open"], t["focusTag"], t["inside"]) == (False, "BUTTON", False), t
                    assert page.evaluate("() => document.activeElement.classList.contains('vt-toggle')")
                    assert page.get_attribute(toggle, "aria-expanded") == "false"
                    show = page.evaluate(_LIVE_TABS_JS)["show"]
                    assert (show["auto"], show["pinned"], show["attemptKey"]) == (True, None, "alpha/4"), show
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        running.stop()


def test_live_historical_pin_holds_against_new_activity_until_auto(tmp_path):
    """Picking a historical version in the tree pins the stage to that attempt (the case's tab held, marked as
    history; AUTO off). New activity elsewhere (progress, a new case starting, a fresh verified result) and minutes of
    page time never take the stage from it; closing the tree keeps it. The AUTO button returns to automatic selection:
    the case shows its own current result, and the selector moves on to other cases again."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    _live_run(channel, _live_project(tmp_path / "p1" / "lens.json", 0.001), tmp_path / "run-1", case="alpha",
              case_title="Alpha lens", agent="agent-a")
    _live_run(channel, _live_project(tmp_path / "p2" / "lens.json", 0.002), tmp_path / "run-2", case="alpha",
              agent="agent-a")
    beta = _LiveAttempt(channel, "beta", _live_project(tmp_path / "b" / "beta.json", 0.004), title="Beta",
                        agent="agent-b")
    gamma = None
    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page, errors = _live_page(browser, server.url)
                    _wait_atts(page, "L.isCurrent(A['alpha/1']) && L.isCurrent(A['alpha/2']) && A['beta/1']")
                    # the tree of alpha, by pointer this time; its v1 row picks v1's verified attempt
                    page.click("#tabs-track .tabw:first-child .vt-toggle")
                    page.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=5000)
                    page.click("#vtree [role=treeitem][data-v='v1'] .vt-id")
                    page.wait_for_function("() => window.__live.show.attemptKey === 'alpha/1'", timeout=10000)
                    st = page.evaluate(_LIVE_TABS_JS)
                    assert (st["show"]["caseKey"], st["show"]["pinned"], st["show"]["auto"]) == ("alpha", "alpha/1", False), st
                    assert {"held", "hist", "on"} <= set(st["tabs"][0]["cls"].split()), st
                    assert page.evaluate("() => document.getElementById('auto').classList.contains('on')") is False
                    assert page.evaluate("() => !!document.querySelector(\"#vtree .vt-att.pin[data-a='alpha/1']\")")
                    page.wait_for_function("() => /history/.test(document.getElementById('tag').textContent)",
                                           timeout=10000)
                    # Escape closes the tree; the pin stays
                    page.keyboard.press("Escape")
                    assert page.evaluate("() => document.getElementById('vtree').hidden") is True
                    assert page.evaluate(_LIVE_TABS_JS)["show"]["pinned"] == "alpha/1"

                    # activity elsewhere: progress on beta, a new case starting, a fresh verified result in another
                    for done in range(1, 6):
                        beta.progress(done)
                    gamma = _LiveAttempt(channel, "gamma", _live_project(tmp_path / "g" / "gamma.json", 0.006),
                                         title="Gamma", agent="agent-c")
                    _live_run(channel, _live_project(tmp_path / "d" / "delta.json", 0.007), tmp_path / "run-d",
                              case="delta", case_title="Delta", agent="agent-d")
                    _wait_atts(page, "A['gamma/1'] && A['delta/1'] && L.isCurrent(A['delta/1']) "
                                     "&& A['delta/1'].resultAt !== null")
                    seen = page.evaluate("""() => { const L = window.__live, out = [];
                      for (let i = 0; i < 60; i++) { L.advance(5); out.push([L.show.caseKey, L.show.attemptKey, L.selector.featured]); }
                      return out; }""")
                    assert all(s == ["alpha", "alpha/1", "alpha"] for s in seen), seen
                    st = page.evaluate(_LIVE_TABS_JS)
                    assert (st["show"]["pinned"], st["show"]["auto"]) == ("alpha/1", False), st
                    assert st["order"] == ["alpha", "beta", "gamma", "delta"], st

                    # AUTO: the case shows its own current result, and the stage moves on again
                    page.click("#auto")
                    st = page.evaluate(_LIVE_TABS_JS)
                    assert (st["show"]["pinned"], st["show"]["auto"]) == (None, True), st
                    assert st["show"]["caseKey"] != "alpha" or st["show"]["attemptKey"] == "alpha/2", st
                    assert "hist" not in st["tabs"][0]["cls"].split(), st
                    moved = page.evaluate("""() => { const L = window.__live, out = [];
                      for (let i = 0; i < 40; i++) { L.advance(5); out.push(L.show.caseKey); }
                      return out; }""")
                    assert {"beta", "gamma"} <= set(moved), moved
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        beta.stop()
        if gamma is not None:
            gamma.stop()


def _age_channel_results(channel: Path, seconds: float) -> None:
    """Moves every ended attempt's start and finish times ``seconds`` into the past (old results, before the page)."""
    from datetime import datetime, timezone

    def stamp(t: float) -> str:
        return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    for end_path in sorted(channel.glob("designs/*/attempts/end-*.json")):
        n = end_path.stem.split("-", 1)[1]
        end = json.loads(end_path.read_text(encoding="utf-8"))
        end["finished_t"] -= seconds
        end["finished_at"] = stamp(end["finished_t"])
        end_path.write_text(json.dumps(end), encoding="utf-8")
        doc_path = end_path.with_name(f"{n}.json")
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        doc["started_t"] -= seconds
        doc["started_at"] = stamp(doc["started_t"])
        doc_path.write_text(json.dumps(doc), encoding="utf-8")


def test_live_page_shows_as_current_only_what_the_restarted_viewer_verified(tmp_path):
    """A page that reconnects to a restarted viewer takes that viewer's word on every result: a run directory another
    run rewrote while no viewer ran is not current on the page (its earlier verification is not carried over), and an
    untouched result is current again once the new viewer has verified it, without a new result flight."""
    browser_path = _live_browser_path()
    import socket

    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    one = _live_project(tmp_path / "p" / "one.json", 0.001)
    two = _live_project(tmp_path / "p" / "two.json", 0.002)
    _live_run(channel, one, tmp_path / "run-1", case="solo", case_title="Solo")
    _live_run(channel, two, tmp_path / "run-2", case="solo")
    _age_channel_results(channel, 300.0)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=browser_path)
        try:
            with _live_server(channel, port=port) as server:
                page, errors = _live_page(browser, server.url, flights=True)
                _wait_atts(page, "A['solo/1'] && L.isCurrent(A['solo/1']) && A['solo/2'] && L.isCurrent(A['solo/2'])",
                           90000)
            page.wait_for_function("() => !window.__live.live.connected", timeout=20000)
            # no viewer runs: an ordinary run of another Project replaces attempt 1's run directory
            done = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(two), "--out-dir",
                                   str(tmp_path / "run-1")], capture_output=True, text=True, timeout=300)
            assert done.returncode in (0, 1, 2, 3), done.stderr[-2000:]
            with _live_server(channel, port=port) as server:
                page.wait_for_function("() => window.__live.live.connected && !window.__live.live.resyncing",
                                       timeout=30000)
                atts = page.evaluate(_LIVE_ATTS_JS)["atts"]
                assert atts["solo/1"]["current"] is False, atts
                atts = _wait_atts(page, "A['solo/2'] && L.isCurrent(A['solo/2'])", 90000)
                assert atts["solo/1"]["current"] is False, atts
                import urllib.request

                with urllib.request.urlopen(server.url + "api/live/state", timeout=30) as reply:
                    state = json.loads(reply.read().decode("utf-8"))
                kept = {a["attempt_key"]: a["result_state"] for c in state["cases"] for a in c["attempts"]}
                assert kept == {"solo/1": "replaced", "solo/2": "verified"}, kept
                assert not [f for f in page.evaluate("() => window.__flights") if f.startswith("R:")]
                assert errors == [], errors
        finally:
            browser.close()


def test_live_reload_keeps_tab_order_and_accents_and_does_not_replay_old_results(tmp_path):
    """Tabs keep the order cases were created in (not their names') and their accents across a reload; results that
    finished longer ago than the page's freshness window (NEW_RESULT_S) are in place on load and on reload: no result
    flight, no pending result in the selector, each result counted from its durable finish time."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    _live_run(channel, _live_project(tmp_path / "z" / "zeta.json", 0.001), tmp_path / "run-z", case="zeta",
              case_title="Zeta", agent="agent-z")
    _live_run(channel, _live_project(tmp_path / "a" / "alpha.json", 0.002), tmp_path / "run-a", case="alpha",
              case_title="Alpha", agent="agent-a")
    _age_channel_results(channel, 300.0)
    mid = _LiveAttempt(channel, "mid", _live_project(tmp_path / "m" / "mid.json", 0.003), title="Mid",
                       agent="agent-m")
    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    looks = []
                    page, errors = _live_page(browser, server.url, flights=True)
                    for round_ in ("load", "reload"):
                        if round_ == "reload":
                            page.reload(wait_until="domcontentloaded")
                            page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                        _wait_atts(page, "L.isCurrent(A['zeta/1']) && L.isCurrent(A['alpha/1']) && A['mid/1']")
                        page.evaluate("() => new Promise(r => setTimeout(r, 2500))")   # flights would start now
                        st = page.evaluate(_LIVE_TABS_JS)
                        looks.append([(t["title"], t["accent"]) for t in st["tabs"]])
                        assert st["order"] == ["zeta", "alpha", "mid"], (round_, st)
                        info = page.evaluate("""() => { const L = window.__live, A = L.live.atts;
                          return {now: L.now(), skew: L.live.skew, flights: window.__flights.slice(),
                                  pending: L.selector.pending.map(p => [p.kind, p.attempt]),
                                  res: ['zeta/1', 'alpha/1'].map(k => [k, A[k].resultAt, A[k].finishedT, A[k].landed])}; }""")
                        assert not [f for f in info["flights"] if f.startswith(("R:", "B:"))], (round_, info)
                        assert not [p for p in info["pending"] if p[0] == "result"], (round_, info)
                        for key, result_at, finished_t, landed in info["res"]:
                            # in place, counted from when it finished (about five minutes before the page's clock)
                            assert landed is True, (round_, key, info)
                            assert abs(result_at - (finished_t - info["skew"])) < 1.0, (round_, key, info)
                            assert info["now"] - result_at > 250, (round_, key, info)
                    assert looks[0] == looks[1], looks
                    assert [title for title, _accent in looks[0]] == ["Zeta", "Alpha", "Mid"], looks
                    assert len({accent for _title, accent in looks[0]}) == 3, looks
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        mid.stop()


def test_live_lost_attempts_are_never_rotated_on_air_while_quiet_runs_stay(tmp_path):
    """A lost attempt (its wrapper gone) is never a candidate: its case is not rotated on air, and a case whose newer
    attempt is lost keeps showing its running one. A quiet attempt that beats without progress, and a late one (another
    machine, no heartbeat for a while, not yet lost), stay running and take their turns."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    project = {k: _live_project(tmp_path / k / "lens.json", p) for k, p in
               (("gone", 0.001), ("quiet", 0.002), ("late", 0.003), ("m1", 0.004), ("m2", 0.005))}
    attempts = [
        _LiveAttempt(channel, "gone", project["gone"], title="Gone", beat=False, wrapper_pid=_dead_pid()),
        _LiveAttempt(channel, "quiet", project["quiet"], title="Quiet"),
        _LiveAttempt(channel, "late", project["late"], title="Late", beat=False, host="another-machine.invalid",
                     started_ago=30.0),
        _LiveAttempt(channel, "mixed", project["m1"], title="Mixed"),
        _LiveAttempt(channel, "mixed", project["m2"], beat=False, wrapper_pid=_dead_pid()),
    ]
    assert [a.key for a in attempts] == ["gone/1", "quiet/1", "late/1", "mixed/1", "mixed/2"]
    try:
        with _live_server(channel, lost_s=120.0) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page, errors = _live_page(browser, server.url)
                    atts = _wait_atts(page, "A['gone/1'] && A['gone/1'].status === 'lost' && A['mixed/2'] "
                                            "&& A['mixed/2'].status === 'lost' && A['late/1'] "
                                            "&& A['late/1'].liveness === 'late' && A['quiet/1'] && A['mixed/1']")
                    assert (atts["quiet/1"]["status"], atts["quiet/1"]["liveness"]) == ("running", "alive"), atts
                    assert (atts["mixed/1"]["status"], atts["mixed/1"]["liveness"]) == ("running", "alive"), atts
                    assert atts["late/1"]["status"] == "running", atts
                    cases = {c["id"]: c for c in page.evaluate("() => window.__live.cases()")}
                    assert (cases["gone"]["running"], cases["gone"]["atts"]) == (False, {}), cases
                    assert (cases["quiet"]["running"], cases["quiet"]["fresh"]) == (True, True), cases
                    assert (cases["late"]["running"], cases["late"]["fresh"]) == (True, False), cases
                    assert cases["mixed"]["atts"] == {"mixed/1": "running"}, cases
                    assert page.evaluate("() => window.__live.autoPick('mixed')") == "mixed/1"
                    tabs = {t["title"]: t["cls"].split() for t in page.evaluate(_LIVE_TABS_JS)["tabs"]}
                    assert "lost" in tabs["Gone"] and "running" in tabs["Quiet"] and "running" in tabs["Mixed"], tabs

                    # ten minutes of page time: the stage rotates among the running cases, never onto a lost attempt
                    seen = page.evaluate("""() => { const L = window.__live, out = [];
                      for (let i = 0; i < 120; i++) { L.advance(5); out.push([L.show.caseKey, L.show.attemptKey]); }
                      return out; }""")
                    on_air = {case for case, _att in seen}
                    assert "gone" not in on_air and ["mixed", "mixed/2"] not in seen, seen
                    assert {"quiet", "late", "mixed"} <= on_air, seen
                    assert all(att == case + "/1" for case, att in seen), seen
                    # the same rule from a fresh selector over the page's cases (no camera to wait for)
                    picks = page.evaluate("""() => { const L = window.__live, S = new window.LiveDirector.Selector(), out = [];
                      S.camera = {isBusy: () => false, editBusy: () => false, atHome: () => true};
                      const cases = L.cases();
                      for (let t = 0; t < 900; t += 3) out.push(S.tick(t, cases, false, false));
                      return out; }""")
                    assert "gone" not in picks and {"quiet", "late", "mixed"} <= set(picks), picks
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        for attempt in attempts:
            attempt.stop()


def _engine_run(project: Path, out_dir: Path) -> Path:
    """An ordinary Engine run of ``project`` into ``out_dir`` (a real, verifiable result); returns ``out_dir``."""
    done = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(project), "--out-dir", str(out_dir)],
                          capture_output=True, text=True, timeout=300)
    assert done.returncode in (0, 1, 2, 3), done.stderr[-2000:]
    return out_dir


# the stage as the page shows it: the attempt on air, whose bench is on the stage, the curtain, the note
_LIVE_STAGE_JS = """() => { const L = window.__live, m = L.show.model;
  return {caseKey: L.show.caseKey, attemptKey: L.show.attemptKey, pinned: L.show.pinned,
          bench: m ? m.attemptKey : null, owner: m ? m.owner : null, revealedFor: L.show.revealedFor,
          hold: document.getElementById('curtain').classList.contains('hold'),
          note: document.getElementById('note').textContent}; }"""


def test_live_parallel_branch_result_on_the_case_on_air_is_revealed_and_lands(tmp_path):
    """A verified result of another attempt of the case on air (a parallel branch that was never on air while it ran)
    is shown there at the next calm moment: the stage switches to it with nothing landed yet, reveals it, and it lands
    from the stage (one result flight); then AUTO goes back to the case's running attempt."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    branch_project = _live_project(tmp_path / "b" / "lens-branch.json", 0.002)
    run_b = _engine_run(branch_project, tmp_path / "run-b")
    # the trunk runs; the branch (v2 from v1) started earlier, before the page, so AUTO shows the trunk
    trunk = _LiveAttempt(channel, "alpha", _live_project(tmp_path / "t" / "lens.json", 0.001), title="Alpha")
    branch = _LiveAttempt(channel, "alpha", branch_project, parent="v1", keep_current=True, started_ago=30.0,
                          run_dir=run_b)
    assert (trunk.key, branch.key, branch.version) == ("alpha/1", "alpha/2", "v2")
    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page, errors = _live_page(browser, server.url + "?camera=wide", flights=True)
                    for done in range(1, 4):
                        trunk.progress(done)
                    _wait_atts(page, "A['alpha/2'] && A['alpha/2'].status === 'running' && L.show.attemptKey === 'alpha/1' "
                                     "&& L.show.model && L.show.model.attemptKey === 'alpha/1'")
                    branch.end(0, run_dir=run_b, manifest=True)
                    # the first frame the branch is on air: verified, nothing landed or flown yet
                    first = page.wait_for_function("""() => { const L = window.__live, a = L.live.atts['alpha/2'];
                      if (L.show.attemptKey !== 'alpha/2') return false;
                      return {current: L.isCurrent(a), landed: a.landed, resultAt: a.resultAt, caseKey: L.show.caseKey,
                              flights: window.__flights.filter(f => f === 'R:alpha/2').length}; }""",
                                                   timeout=60000).json_value()
                    assert first == {"current": True, "landed": False, "resultAt": first["resultAt"],
                                     "caseKey": "alpha", "flights": 0}, first
                    assert first["resultAt"] is not None, first
                    # revealed on its own bench, then landed from the stage: one result flight
                    _wait_atts(page, "A['alpha/2'].landed && L.show.revealedFor === 'alpha/2'", 60000)
                    flights = page.evaluate("() => window.__flights.filter(f => f.startsWith('R:'))")
                    assert flights == ["R:alpha/2"], flights
                    # AUTO goes back to the running trunk; the case never left the stage
                    page.wait_for_function("() => window.__live.show.attemptKey === 'alpha/1'", timeout=30000)
                    st = page.evaluate(_LIVE_STAGE_JS)
                    assert (st["caseKey"], st["pinned"]) == ("alpha", None), st
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        trunk.stop()
        branch.stop()


def test_live_result_verified_long_after_a_live_end_is_still_new(tmp_path):
    """A result whose end the page saw live is new however long its verification took (here the end names a finish
    two minutes back): it is revealed and flies to its card, and the director hears of it, instead of being placed as
    history the way a result read from the state is."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    project = _live_project(tmp_path / "p" / "lens.json", 0.001)
    run = _engine_run(project, tmp_path / "run")
    solo = _LiveAttempt(channel, "solo", project, title="Solo", run_dir=run)
    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page, errors = _live_page(browser, server.url + "?camera=wide", flights=True)
                    _wait_atts(page, "A['solo/1'] && L.show.attemptKey === 'solo/1'")
                    solo.end(0, run_dir=run, manifest=True, finished_ago=120.0)
                    got = page.wait_for_function("""() => { const L = window.__live, a = L.live.atts['solo/1'];
                      if (!L.isCurrent(a)) return false;
                      return {endedLive: a.endedLive, landed: a.landed, resultAt: a.resultAt, age: L.serverNow() - a.finishedT,
                              revealed: L.selector.lastReveal['solo'] !== undefined}; }""", timeout=60000).json_value()
                    assert got["endedLive"] is True and got["age"] > 100, got
                    assert got["resultAt"] is not None and got["landed"] is False and got["revealed"] is True, got
                    _wait_atts(page, "A['solo/1'].landed && L.show.revealedFor === 'solo/1'", 60000)
                    assert page.evaluate("() => window.__flights.filter(f => f.startsWith('R:'))") == ["R:solo/1"]
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        solo.stop()


def test_live_finished_attempts_without_a_result_say_why_and_the_case_strip_is_not_a_tablist(tmp_path):
    """A finished attempt without a current result is never shown as verified: its version-tree chip, its case's tab
    line and its seat row say why ("no result", "replaced", "not current"), dimmed, and the tab is not left "pending".
    A case with no attempt is idle (no running glyph). Escape closes an open version tree wherever focus is, and an
    empty one. The case strip is a group of buttons (aria-current on the case on air), not a tablist holding other
    controls. Starts read from the state on a reconnect are not counted as observed events."""
    browser_path = _live_browser_path()
    import urllib.request

    from playwright.sync_api import sync_playwright

    from os_optics_kit.live import registry

    channel = tmp_path / "channel"
    blank = tmp_path / "blank.json"
    blank.write_text('{"note": "not a Project"}', encoding="utf-8")
    project = _live_project(tmp_path / "m" / "lens.json", 0.001)
    # three finished attempts of one case: no manifest; a manifest another run replaced; (v2) a run with no Project left
    # to check it against (its file, the run directory's copy and the version's copy are gone)
    none = _LiveAttempt(channel, "mixed", project, title="Mixed")
    none.end(0)
    rd2, rd3 = tmp_path / "rd2", tmp_path / "rd3"
    for folder in (rd2, rd3):
        folder.mkdir()
        (folder / "manifest.json").write_text('{"run": 1}', encoding="utf-8")
    replaced = _LiveAttempt(channel, "mixed", project, run_dir=rd2)
    replaced.end(0, run_dir=rd2, manifest=True)
    (rd2 / "manifest.json").write_text('{"run": 2, "another": true}', encoding="utf-8")
    gone = _live_project(tmp_path / "m2" / "lens.json", 0.002)
    stale = _LiveAttempt(channel, "mixed", gone, run_dir=rd3)
    assert stale.version == "v2"
    stale.end(0, run_dir=rd3, manifest=True)
    gone.unlink()
    (channel / "designs" / "mixed" / "versions" / "v2.project.json").unlink()
    plain = _LiveAttempt(channel, "plain", project, title="Plain")
    plain.end(0)
    # a case registered with no attempt yet, and a bare case with no version either
    registry.register(channel, "idle", project, project.read_bytes(), title="Idle")
    bare = channel / "designs" / "bare"
    bare.mkdir(parents=True)
    at, t = registry._stamp()
    (bare / "case.json").write_text(json.dumps({"schema": registry.CASE_SCHEMA, "schema_version": 1, "case_id": "bare",
                                                "title": "Bare", "created_at": at, "created_t": t,
                                                "created_by": None}), encoding="utf-8")
    late = None
    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page, errors = _live_page(browser, server.url)
                    _wait_atts(page, "A['mixed/3'] && A['mixed/3'].resultState === 'not-current' "
                                     "&& A['mixed/2'].resultState === 'replaced' && A['mixed/1'].resultState === 'none' "
                                     "&& A['plain/1'] && L.live.cases['idle'] && L.live.cases['bare']")
                    st = page.evaluate(_LIVE_TABS_JS)
                    tabs = {t["title"]: t for t in st["tabs"]}
                    assert sorted(tabs) == ["Bare", "Idle", "Mixed", "Plain"], tabs
                    for title, act in (("Mixed", "v2 not current"), ("Plain", "v1 no result")):
                        cls = tabs[title]["cls"].split()
                        assert {"finished", "stale"} <= set(cls) and "pending" not in cls, (title, tabs[title])
                        assert (tabs[title]["act"], tabs[title]["st"]) == (act, ""), (title, tabs[title])
                    for title in ("Idle", "Bare"):
                        cls = tabs[title]["cls"].split()
                        assert "idle" in cls and "running" not in cls, (title, tabs[title])
                    # the seat rows of the ended attempts (shown a while after their end) say why too
                    rows = page.evaluate("() => Array.from(document.querySelectorAll('#seats .run.stale')).map(r => r.title)")
                    assert rows and all(re.search(r" · (no result|replaced|not current): \w", r) for r in rows), rows

                    # the strip: a labelled group of case buttons, one current (on air), toggles beside them
                    aria = page.evaluate("""() => ({tablists: document.querySelectorAll('[role=tablist], [role=tab]').length,
                      track: document.getElementById('tabs-track').getAttribute('role'),
                      label: document.getElementById('tabs').getAttribute('aria-label'),
                      roles: Array.from(document.querySelectorAll('#tabs-track .tab')).map(t => t.getAttribute('role')),
                      selected: document.querySelectorAll('#tabs-track [aria-selected]').length,
                      current: Array.from(document.querySelectorAll('#tabs-track .tab[aria-current=true]'))
                        .map(t => t.querySelector('.label').textContent),
                      onAir: window.__live.live.cases[window.__live.show.caseKey].title})""")
                    assert (aria["tablists"], aria["track"], aria["label"], aria["selected"]) == (
                        0, "group", "Design cases", 0), aria
                    assert aria["roles"] == ["button"] * 4 and aria["current"] == [aria["onAir"]], aria
                    # Enter on a case button still holds it
                    # (Idle and Bare are found by the hub in either order: the button is found by its case)
                    page.locator("#tabs-track .tabw").filter(has_text="Bare").locator(".tab").focus()
                    page.keyboard.press("Enter")
                    st = page.evaluate(_LIVE_TABS_JS)["show"]
                    assert (st["caseKey"], st["auto"]) == ("bare", False), st
                    page.click("#auto")

                    # the tree of Mixed: every chip says why there is no result, none is a tick
                    page.click("#tabs-track .tabw:nth-child(1) .vt-toggle")
                    page.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=5000)
                    chips = page.evaluate("""() => Array.from(document.querySelectorAll('#vtree .vt-att'))
                      .map(b => [b.getAttribute('data-a'), b.textContent, b.className])""")
                    assert [(k, text) for k, text, _cls in chips] == [
                        ("mixed/1", "a1 no result"), ("mixed/2", "a2 replaced"), ("mixed/3", "a3 not current")], chips
                    assert all("stale" in cls.split() and "✓" not in text for _k, text, cls in chips), chips
                    # Escape closes it with focus outside it (AUTO keeps its choice)
                    page.focus("#auto")
                    page.keyboard.press("Escape")
                    assert page.evaluate("() => document.getElementById('vtree').hidden") is True
                    assert page.evaluate("() => document.activeElement.classList.contains('vt-toggle')")
                    assert page.evaluate(_LIVE_TABS_JS)["show"]["auto"] is True
                    # the bare case's tree has no row: focus is in the dialog, which Escape closes
                    page.locator("#tabs-track .tabw").filter(has_text="Bare").locator(".vt-toggle").click()
                    page.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=5000)
                    tree = page.evaluate(_LIVE_TREE_JS)
                    assert tree["rows"] == [] and tree["inside"] is True, tree
                    assert page.evaluate("() => document.querySelector('#vtree .vt-empty').hidden") is False
                    page.keyboard.press("Escape")
                    tree = page.evaluate(_LIVE_TREE_JS)
                    assert (tree["open"], tree["focusTag"]) == (False, "BUTTON"), tree

                    # a reconnect: a start the page reads from the state is no observed event
                    page.evaluate("() => window.__live.live.es.close()")
                    late = _LiveAttempt(channel, "late", project, title="Late")
                    deadline = time.time() + 30
                    while True:
                        with urllib.request.urlopen(server.url + "api/live/state", timeout=30) as reply:
                            state = json.loads(reply.read().decode("utf-8"))
                        if any(c["case_key"] == "late" and c["attempts"] for c in state["cases"]):
                            break
                        assert time.time() < deadline, state
                        time.sleep(0.2)
                    before = page.evaluate("() => window.__live.panels.debug().deck.events")
                    page.evaluate("() => window.__live.resync()")
                    _wait_atts(page, "A['late/1'] && !L.live.resyncing")
                    assert page.evaluate("() => window.__live.panels.debug().deck.events") == before
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        if late is not None:
            late.stop()


def test_live_featured_attempt_without_a_view_asks_for_it_and_never_holds_the_stage_curtained(tmp_path):
    """A featured attempt with no snapshot is asked for at once (a version-tree pin, a held tab) and again while it has
    none, so its view comes in seconds, not at the next keep-alive. An attempt that cannot get one (its Project is no
    Project) or does not get one within the wait never keeps the stage curtained: the stage shows the home bench and a note
    says why."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    blank = tmp_path / "blank.json"
    blank.write_text('{"note": "not a Project"}', encoding="utf-8")
    beta = _LiveAttempt(channel, "beta", _live_project(tmp_path / "b" / "beta.json", 0.004), title="Beta")
    # finished attempts with no result (so no session of their own): a Project; no Project; no file at all
    ended = []
    for case, project in (("alpha", _live_project(tmp_path / "a" / "alpha.json", 0.001)), ("gamma", blank),
                          ("delta", _live_project(tmp_path / "d" / "delta.json", 0.003))):
        attempt = _LiveAttempt(channel, case, project, title=case.title())
        attempt.end(0)
        ended.append(attempt)
    (tmp_path / "d" / "delta.json").unlink()
    (channel / "designs" / "delta" / "versions" / "v1.project.json").unlink()
    asked: list[tuple[str, float]] = []
    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page, errors = _live_page(browser, server.url + "?camera=wide")
                    page.on("request", lambda r: asked.append((r.url, time.monotonic()))
                            if r.url.endswith("/snapshot") else None)

                    def asks(case: str) -> list[float]:
                        return [t for url, t in asked if f"/cases/{case}/attempts/1/snapshot" in url]
                    _wait_atts(page, "A['alpha/1'] && A['gamma/1'] && A['delta/1'] && L.show.caseKey === 'beta' "
                                     "&& L.show.model && L.show.model.attemptKey === 'beta/1'")
                    assert page.evaluate("() => window.__live.live.atts['alpha/1'].snapshot") is None

                    # a version-tree pin of an attempt with no view yet: asked for at once, its own bench in seconds
                    t0 = time.monotonic()
                    page.evaluate("() => window.__live.pin('alpha/1')")
                    page.wait_for_function("() => { const L = window.__live; return !!(L.live.atts['alpha/1'].snapshot "
                                           "&& L.show.model && L.show.model.attemptKey === 'alpha/1'); }", timeout=20000)
                    assert asks("alpha") and asks("alpha")[0] - t0 < 2.0, (asks("alpha"), t0)
                    st = page.evaluate(_LIVE_STAGE_JS)
                    assert (st["attemptKey"], st["hold"], st["note"]) == ("alpha/1", False, ""), st

                    # a held tab whose attempt's Project is no Project: asked for at once; no curtained stage, a note
                    t0 = time.monotonic()
                    page.evaluate("() => window.__live.hold('gamma')")
                    page.wait_for_function("""() => !document.getElementById('curtain').classList.contains('hold')
                      && /cannot be shown/.test(document.getElementById('note').textContent)""", timeout=15000)
                    assert asks("gamma") and asks("gamma")[0] - t0 < 2.0, (asks("gamma"), t0)
                    st = page.evaluate(_LIVE_STAGE_JS)
                    assert (st["caseKey"], st["attemptKey"], st["owner"]) == ("gamma", "gamma/1", "~home"), st
                    assert st["note"] == "Gamma · v1 · a1: its Project cannot be shown · showing the home bench", st

                    # a hub that keeps preparing: dark while the view may still come, asked for again, then the home
                    # bench with a note
                    page.route("**/cases/delta/attempts/1/snapshot", lambda route: route.fulfill(
                        status=503, json={"error": {"code": "STREAM_SESSION_PENDING", "message": "preparing"}}))
                    page.evaluate("() => window.__live.hold('delta')")
                    page.wait_for_function("() => document.getElementById('curtain').classList.contains('hold')",
                                           timeout=5000)
                    page.wait_for_function("() => window.__live.show.view && window.__live.show.view.key === 'delta/1' "
                                           "&& window.__live.show.view.askedAt > -1e9", timeout=5000)
                    n = len(asks("delta"))
                    assert n >= 1, asked
                    page.evaluate("() => window.__live.advance(4)")
                    page.wait_for_function(f"() => window.__live.show.view.askedAt > {page.evaluate('() => window.__live.now()') - 2}",
                                           timeout=5000)
                    page.wait_for_timeout(500)
                    assert len(asks("delta")) > n, asked
                    assert page.evaluate(_LIVE_STAGE_JS)["hold"] is True
                    page.evaluate("() => window.__live.advance(16)")
                    page.wait_for_function("() => !document.getElementById('curtain').classList.contains('hold')",
                                           timeout=5000)
                    st = page.evaluate(_LIVE_STAGE_JS)
                    assert st["note"] == "Delta · v1 · a1: no view yet · showing the home bench", st
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        beta.stop()


# ------------------------------------------------------------------------------------------- live archived cases (Earlier)
# the Earlier picker: its button, its list (open, options), where focus is
_LIVE_EARLIER_JS = """() => { const b = document.getElementById('earlier'), d = document.getElementById('earlier-list'),
    a = document.activeElement;
  return {shown: !b.hidden, text: b.textContent, expanded: b.getAttribute('aria-expanded'), on: b.classList.contains('on'),
          open: !d.hidden, role: d.getAttribute('role'), listbox: !!d.querySelector('[role=listbox]'),
          options: Array.from(d.querySelectorAll('[role=option]')).map(o => [o.getAttribute('data-k'),
            o.querySelector('.ea-title').textContent, o.querySelector('.ea-meta').textContent]),
          focus: a ? (a.id || a.getAttribute('data-k') || a.getAttribute('data-f') || a.className) : null,
          inPicker: d.contains(a)}; }"""


def _archive_case(channel: Path, case: str, seconds: float) -> None:
    """Back-dates every file of design case ``case`` (and its folders) ``seconds`` into the past: a viewer started now
    archives it (the retention rule reads file times)."""
    folder = channel / "designs" / case
    t = time.time() - seconds
    for path in sorted([*folder.rglob("*"), folder], key=lambda p: len(p.parts), reverse=True):
        os.utime(path, (t, t))


def test_live_archived_case_is_browsed_from_the_earlier_picker_and_never_aired_by_auto(tmp_path):
    """A case with no file newer than the retention window before the viewer started is archived: no tab, no seat, not
    counted by the deck, never featured by AUTO and no result flight. "Earlier 1" at the end of the case strip opens,
    by keyboard (Enter/Space, Up/Down, Escape back to the button) and by pointer, a list of it; its entry opens its
    version tree, whose attempt pins it as history (the stage shows it, the caption says so) without moving its current
    version, until AUTO returns to the live case. A reload lists it again and replays nothing. A new attempt in it
    un-archives it: it leaves the picker and gets its tab and seat."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.live.registry import RETENTION_S

    channel = tmp_path / "channel"
    olden_project = _live_project(tmp_path / "o" / "olden.json", 0.001)
    olden = _live_run(channel, olden_project, tmp_path / "run-o", case="olden", case_title="Olden lens", agent="agent-o")
    assert (olden["version"], olden["attempt"]) == ("v1", 1), olden
    # its attempt started and finished, and every file of it was written, more than the window before the viewer
    _age_channel_results(channel, RETENTION_S + 3600.0)
    _archive_case(channel, "olden", RETENTION_S + 3600.0)
    fresh = _LiveAttempt(channel, "fresh", _live_project(tmp_path / "f" / "fresh.json", 0.004), title="Fresh",
                         agent="agent-f")
    again = None
    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    page, errors = _live_page(browser, server.url + "?camera=wide", flights=True)
                    _wait_atts(page, "A['olden/1'] && L.isCurrent(A['olden/1']) && A['fresh/1'] "
                                     "&& A['fresh/1'].status === 'running' && L.show.caseKey === 'fresh'", 120000)
                    st = page.evaluate(_LIVE_TABS_JS)
                    assert page.evaluate("() => window.__live.live.cases['olden'].archived") is True
                    assert (st["order"], [t["title"] for t in st["tabs"]], st["seats"]) == (
                        ["fresh"], ["Fresh"], ["Fresh"]), st
                    assert st["nums"]["done"] == "0", st          # its ended attempt is not counted
                    deck = page.evaluate("() => window.__live.panels.debug()")
                    assert deck["deck"]["commands"] == 1 and "olden" not in deck["recentCases"], deck
                    ea = page.evaluate(_LIVE_EARLIER_JS)
                    assert (ea["shown"], ea["text"], ea["expanded"], ea["open"], ea["on"]) == (
                        True, "Earlier 1", "false", False, False), ea
                    assert [c["id"] for c in page.evaluate("() => window.__live.cases()")] == ["fresh"]
                    # minutes of page time: AUTO never puts it on air
                    seen = page.evaluate("""() => { const L = window.__live, out = [];
                      for (let i = 0; i < 40; i++) { L.advance(5); out.push(L.show.caseKey); } return out; }""")
                    assert set(seen) == {"fresh"}, seen

                    # the keyboard: Enter opens the list on its one entry; Up/Down stay on it; Escape returns to the
                    # button; Space opens it again
                    page.focus("#earlier")
                    page.keyboard.press("Enter")
                    page.wait_for_function("() => !document.getElementById('earlier-list').hidden", timeout=5000)
                    ea = page.evaluate(_LIVE_EARLIER_JS)
                    assert (ea["role"], ea["listbox"], ea["expanded"], ea["focus"], ea["inPicker"]) == (
                        "dialog", True, "true", "olden", True), ea
                    assert [(k, title) for k, title, _meta in ea["options"]] == [("olden", "Olden lens")], ea
                    meta = ea["options"][0][2]
                    assert re.fullmatch(r"agent-o · \d{4}-\d\d-\d\d \d\d:\d\d · current v1", meta), meta
                    for key in ("ArrowDown", "ArrowUp", "End", "Home"):
                        page.keyboard.press(key)
                        assert page.evaluate(_LIVE_EARLIER_JS)["focus"] == "olden", key
                    page.keyboard.press("d")                     # its keys only: no camera toggle from inside
                    assert page.evaluate("() => window.__live.camera()") == "wide"
                    page.keyboard.press("Escape")
                    ea = page.evaluate(_LIVE_EARLIER_JS)
                    assert (ea["open"], ea["focus"], ea["expanded"]) == (False, "earlier", "false"), ea
                    assert page.evaluate(_LIVE_TABS_JS)["show"]["auto"] is True
                    # Tab out of the open list closes it (the next press of the button opens it again)
                    page.keyboard.press("Enter")
                    page.wait_for_function("() => !document.getElementById('earlier-list').hidden", timeout=5000)
                    page.keyboard.press("Tab")
                    ea = page.evaluate(_LIVE_EARLIER_JS)
                    assert (ea["open"], ea["expanded"]) == (False, "false"), ea
                    page.focus("#earlier")
                    page.keyboard.press(" ")
                    page.wait_for_function("() => !document.getElementById('earlier-list').hidden", timeout=5000)
                    assert page.evaluate(_LIVE_EARLIER_JS)["focus"] == "olden"

                    # Enter on it: its version tree, focus on its current version; Right reaches its attempt, Enter pins
                    page.keyboard.press("Enter")
                    page.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=5000)
                    tree = page.evaluate(_LIVE_TREE_JS)
                    assert page.evaluate(_LIVE_EARLIER_JS)["open"] is False
                    assert (tree["label"], tree["inside"], tree["focus"]) == ("Version history of Olden lens", True,
                                                                             "v:v1"), tree
                    assert [(r["v"], r["badges"]) for r in tree["rows"]] == [("v1", ["CURRENT"])], tree
                    assert [a for a, _text in tree["rows"][0]["atts"]] == ["olden/1"], tree
                    page.keyboard.press("ArrowRight")
                    assert page.evaluate(_LIVE_TREE_JS)["focus"] == "a:olden/1"
                    page.keyboard.press("Enter")
                    page.wait_for_function("() => window.__live.show.attemptKey === 'olden/1'", timeout=10000)
                    st = page.evaluate(_LIVE_TABS_JS)
                    assert (st["show"]["caseKey"], st["show"]["pinned"], st["show"]["auto"]) == (
                        "olden", "olden/1", False), st
                    assert st["order"] == ["fresh"] and "on" not in st["tabs"][0]["cls"].split(), st
                    assert page.evaluate(_LIVE_EARLIER_JS)["on"] is True
                    # Escape closes the tree and returns focus to the Earlier button; the pin stays
                    page.keyboard.press("Escape")
                    tree = page.evaluate(_LIVE_TREE_JS)
                    assert tree["open"] is False and page.evaluate(_LIVE_EARLIER_JS)["focus"] == "earlier", tree
                    # the stage shows it (its own bench and result), captioned as history; the card is its own
                    page.wait_for_function("""() => { const L = window.__live, m = L.show.model;
                      return !!(m && m.attemptKey === 'olden/1' && L.show.revealedFor === 'olden/1'
                                && /Olden lens/.test(document.getElementById('tag-k').textContent)
                                && /history/.test(document.getElementById('tag-k').textContent)); }""", timeout=60000)
                    card = page.evaluate("""() => { const f = document.querySelector('#results .feat');
                      return {cls: f.className, proj: (f.querySelector('.f-proj') || {}).textContent,
                              att: (f.querySelector('.f-att') || {}).textContent}; }""")
                    assert "hist" in card["cls"].split() and card["proj"] == "Olden lens", card
                    assert card["att"] == "a1 · history", card
                    held = page.evaluate("""() => { const L = window.__live, out = [];
                      for (let i = 0; i < 20; i++) { L.advance(5); out.push(L.show.attemptKey); } return out; }""")
                    assert set(held) == {"olden/1"}, held
                    assert page.evaluate("() => window.__live.live.cases['olden'].current") == "v1"
                    # AUTO: back to the live case, and never to the archived one
                    page.click("#auto")
                    page.wait_for_function("() => window.__live.show.caseKey === 'fresh'", timeout=10000)
                    seen = page.evaluate("""() => { const L = window.__live, out = [];
                      for (let i = 0; i < 40; i++) { L.advance(5); out.push(L.show.caseKey); } return out; }""")
                    assert set(seen) == {"fresh"}, seen
                    assert page.evaluate(_LIVE_EARLIER_JS)["on"] is False
                    flights = page.evaluate("() => window.__flights.filter(f => /^[RB]:/.test(f))")
                    assert flights == [], flights
                    assert not errors, errors

                    # a reload: listed again, no tab, nothing replayed; the pointer opens it and its tree
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                    _wait_atts(page, "A['olden/1'] && L.isCurrent(A['olden/1']) && A['fresh/1']")
                    page.evaluate("() => new Promise(r => setTimeout(r, 2500))")   # flights would start now
                    st = page.evaluate(_LIVE_TABS_JS)
                    assert (st["order"], st["seats"]) == (["fresh"], ["Fresh"]), st
                    page.click("#earlier")
                    page.wait_for_function("() => !document.getElementById('earlier-list').hidden", timeout=5000)
                    ea = page.evaluate(_LIVE_EARLIER_JS)
                    assert (ea["text"], [k for k, _t, _m in ea["options"]]) == ("Earlier 1", ["olden"]), ea
                    page.click("#earlier-list [role=option][data-k='olden']")
                    page.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=5000)
                    assert page.evaluate(_LIVE_TREE_JS)["label"] == "Version history of Olden lens"
                    page.mouse.click(700, 500)                     # outside: closes
                    assert page.evaluate("() => document.getElementById('vtree').hidden") is True
                    flights = page.evaluate("() => window.__flights.filter(f => /^[RB]:/.test(f))")
                    assert flights == [] and not page.evaluate("() => window.__live.selector.pending.length"), flights

                    # a new attempt in it: un-archived, it leaves the picker and gets its tab and seat
                    page.click("#earlier")
                    page.wait_for_function("() => !document.getElementById('earlier-list').hidden", timeout=5000)
                    again = _LiveAttempt(channel, "olden", olden_project, agent="agent-o")
                    assert again.key == "olden/2"
                    _wait_atts(page, "A['olden/2'] && L.live.caseOrder.indexOf('olden') >= 0 && !L.live.cases['olden'].archived")
                    st = page.evaluate(_LIVE_TABS_JS)
                    assert (st["order"], [t["title"] for t in st["tabs"]]) == (["fresh", "olden"], ["Fresh", "Olden lens"]), st
                    # focus that was in the list moves to the case's new tab, not to nothing
                    held = page.evaluate("() => { const a = document.activeElement, w = a && a.closest('.tabw');"
                                         " return w ? w.querySelector('.label').textContent : (a ? a.tagName : null); }")
                    assert held == "Olden lens", held
                    page.wait_for_function("() => document.querySelectorAll('#seats .seat').length === 2", timeout=5000)
                    assert page.evaluate(_LIVE_TABS_JS)["seats"] == ["Fresh", "Olden lens"]
                    ea = page.evaluate(_LIVE_EARLIER_JS)
                    assert (ea["shown"], ea["open"], ea["options"]) == (False, False, []), ea
                    page.evaluate("() => new Promise(r => setTimeout(r, 1500))")
                    flights = page.evaluate("() => window.__flights.filter(f => /^[RB]:/.test(f))")
                    assert flights == [], flights               # its old result stays in place
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        fresh.stop()
        if again is not None:
            again.stop()


def test_live_attempt_whose_run_holds_other_input_says_so_and_is_never_its_result(tmp_path):
    """A finished attempt whose run directory holds a run of other Project content than its version's (result_state
    "other-input") has no result: its tab line, version-tree chip, seat row, featured card and caption say "other
    input", dimmed, with a title that explains it; never a tick or a score, never current (whatever a snapshot says),
    never the result the selector or the deck counts."""
    browser_path = _live_browser_path()
    import hashlib

    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    registered = _live_project(tmp_path / "p" / "lens.json", 0.001)
    other = _live_project(tmp_path / "q" / "other.json", 0.002)
    run = _engine_run(other, tmp_path / "run")
    # the version is registered with one content; the run directory it names holds the Engine's run of another
    mixed = _LiveAttempt(channel, "mixed", registered, title="Mixed", agent="agent-m", run_dir=run,
                         project_sha256=hashlib.sha256(registered.read_bytes()).hexdigest())
    mixed.end(0, run_dir=run, manifest=True)
    _age_channel_results(channel, 300.0)
    why = "the run directory holds a run of other Project content"
    with _live_server(channel) as server:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page, errors = _live_page(browser, server.url + "?camera=wide")
                # the hub's own verdict (the run is bound to the Project the attempt registered), never injected
                _wait_atts(page, "A['mixed/1'] && A['mixed/1'].resultState === 'other-input'", 90000)
                page.evaluate("() => window.__live.hold('mixed')")
                got = page.wait_for_function("""() => { const L = window.__live, a = L.live.atts['mixed/1'];
                  const f = document.querySelector('#results .feat .f-phase.stale'), tag = document.getElementById('tag-v');
                  if (!f || tag.textContent !== 'other input') return false;
                  const t = document.querySelector('#tabs-track .tab'), row = document.querySelector('#seats .run');
                  return {current: L.isCurrent(a), forced: L.isCurrent(Object.assign({}, a,
                            {snapshot: {is_current_result: true, snapshot_id: 'x', targets: []}})),
                          tabCls: t.className, act: t.querySelector('.act').textContent, st: t.querySelector('.st').textContent,
                          tabTitle: t.title, row: [row.className, row.title], card: [f.textContent, f.title],
                          sel: L.cases()[0], met: L.panels.debug().nums.met}; }""", timeout=20000).json_value()
                assert (got["current"], got["forced"]) == (False, False), got
                assert {"finished", "stale"} <= set(got["tabCls"].split()) and "pending" not in got["tabCls"], got
                assert (got["act"], got["st"]) == ("v1 other input", ""), got
                assert got["tabTitle"].endswith("v1 other input: " + why), got
                assert "stale" in got["row"][0].split() and got["row"][1].endswith(" · other input: " + why), got
                assert got["card"] == [
                    "other input", "The run folder holds a run of a different Project, so its beam is not shown."], got
                assert (got["sel"]["id"], got["sel"]["atts"], got["sel"]["resultAt"]) == ("mixed", {}, None), got
                assert got["met"] == "—", got
                page.click("#tabs-track .tabw:first-child .vt-toggle")
                page.wait_for_function("() => !document.getElementById('vtree').hidden", timeout=5000)
                chip = page.evaluate("""() => { const b = document.querySelector("#vtree .vt-att[data-a='mixed/1']");
                  return [b.textContent, b.className, b.title,
                          document.querySelector("#vtree [data-v='v1'] .vt-score") === null]; }""")
                assert chip[0] == "a1 other input" and "stale" in chip[1].split(), chip
                assert "(result other input: " + why + ")" in chip[2] and chip[3] is True, chip
                assert not errors, errors
            finally:
                browser.close()


def test_live_design_tree_browses_selects_follows_commits_and_opens_audit(tmp_path):
    """``view --live --tree``: the TREE button opens the design tree (the shared fixture: 20 nodes on three branches,
    each branch a solution of the tree, a node named by its solution and its place on it); clicking a node selects it
    (aria-selected) and shows its render source with an Inspect
    link to ``/audit?node=<id>``; a commit made while the page is open appears without a reload; the audit page of a
    node loads that node's envelope; nothing the page does writes the store."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit import tree as design_tree

    index = json.loads((ROOT / "docs" / "design-tree" / "fixture-index.json").read_text(encoding="utf-8"))
    m02 = index["nodes"]["m02"]["node_id"]
    workspace = tmp_path / "ws"
    shutil.copytree(ROOT / "docs" / "design-tree" / "fixture", workspace)
    refs_before = {p.name: p.read_text(encoding="utf-8") for p in (workspace / ".os-optics" / "refs" / "heads").iterdir()}
    with _live_server(tmp_path / "channel", tree=workspace) as server:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page, errors = _live_page(browser, server.url)
                page.wait_for_function("() => { const t = window.OSOpticsTree && window.OSOpticsTree.state(); "
                                       "return t && t.enabled && t.nodes === 20 && t.seq === 23; }", timeout=20000)
                assert page.is_visible("#treebtn")
                page.click("#treebtn")
                page.wait_for_function("() => !document.getElementById('dtree').hidden", timeout=5000)
                rows = page.evaluate("""() => Array.from(document.querySelectorAll('#dtree [role=treeitem]')).map(r =>
                  ({id: r.getAttribute('data-node'), label: r.querySelector('.rt-label').textContent,
                    link: r.querySelector('.vt-audit').getAttribute('href')}))""")
                assert len(rows) == 20, rows
                solutions = page.evaluate("() => Array.from(document.querySelectorAll('#dtree .rt-sol'))"
                                          ".map(s => s.getAttribute('data-solution'))")
                assert solutions == ["main", "cand-a", "cand-b"], solutions
                assert {r["label"] for r in rows} == {f"{name}\u00b7{i}" for name, count in (
                    ("main", 8), ("cand-a", 6), ("cand-b", 6)) for i in range(1, count + 1)}, rows
                assert all(r["link"] == f"/audit?node={r['id']}" for r in rows), rows
                page.click(f"#dtree [data-node='{m02}'] .vt-line")
                page.wait_for_function(f"() => document.querySelector(\"#dtree [data-node='{m02}']\")"
                                       ".getAttribute('aria-selected') === 'true'", timeout=5000)
                page.wait_for_function("() => { const a = document.querySelector('#dtree .dt-open'); "
                                       f"return a && a.getAttribute('href') === '/audit?node={m02}'; }}", timeout=20000)
                assert page.evaluate("() => window.OSOpticsTree.state().selected") == m02

                project = tmp_path / "edit" / "project.json"
                design_tree.checkout(m02, project, move_head=False, workspace=workspace)
                doc = json.loads(project.read_text(encoding="utf-8"))
                doc["observations"][0]["pose"]["position_mm"][0] += 1.0
                project.write_text(json.dumps(doc, indent=1), encoding="utf-8")
                done = design_tree.commit(project, workspace=workspace, branch="side", message="from m02")
                # visible within about one second of the commit (the tree poll, the SSE event and one nodes read)
                page.wait_for_function(f"() => {{ const t = window.OSOpticsTree.state(); return t.nodes === 21 "
                                       f"&& t.seq === {done['seq']} && !!document.querySelector(\"#dtree "
                                       f"[data-node='{done['node_id']}']\"); }}", timeout=1500)
                assert page.evaluate("() => window.OSOpticsTree.state().selected") == m02

                audit = browser.new_page(viewport={"width": 1280, "height": 800}, locale="en-US")
                with audit.expect_response(lambda r: f"/api/snapshot?node={m02}" in r.url, timeout=30000) as got:
                    audit.goto(f"{server.url}audit?node={m02}", wait_until="domcontentloaded")
                response = got.value
                assert response.status == 200
                envelope = response.json()
                assert envelope["tree"]["node_id"] == m02 and envelope["tree"]["render"]["source"] == "preview"
                assert not errors, errors
            finally:
                browser.close()
    refs_after = {p.name: p.read_text(encoding="utf-8") for p in (workspace / ".os-optics" / "refs" / "heads").iterdir()}
    assert refs_after == {**refs_before, "side": refs_after["side"]}


def _tree_rows(page) -> list[str]:
    """The node ids of the design-tree rows the command center draws, in order."""
    return page.evaluate("() => Array.from(document.querySelectorAll('#dtree [role=treeitem]'))"
                         ".map(r => r.getAttribute('data-node'))")


def _audit_node(browser, url: str, node_id: str, *, page=None):
    """``/audit?node=<id>`` opened (or reloaded in ``page``); returns the page, its errors and the envelope it read."""
    errors: list[str] = []
    if page is None:
        page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="en-US")
        page.on("pageerror", lambda e: errors.append(str(e)))
    with page.expect_response(lambda r: f"/api/snapshot?node={node_id}" in r.url, timeout=30000) as got:
        if page.url.startswith(url + "audit"):
            page.reload(wait_until="domcontentloaded")
        else:
            page.goto(f"{url}audit?node={node_id}", wait_until="domcontentloaded")
    response = got.value
    assert response.status == 200, response.status
    return page, errors, response.json()


def test_live_design_tree_run_and_archived_sources_in_both_pages(tmp_path):
    """A node linked by an ended live attempt whose run still matches shows as the computed run in the command
    center's tree and in ``/audit?node=<id>`` (the page's state attributes are the node envelope's); once the run
    directory is removed, both show the node's hash-verified archived evidence: the same Project and scene under the
    archive's pinned snapshot id. (The preview source is exercised by the browse test above.)"""
    browser_path = _live_browser_path()
    from playwright.sync_api import expect, sync_playwright

    from tests.test_live_viewer import _Case
    from tests.test_viewer import _http_get_status_json
    from tests.test_viewer_tree import build_viewer_workspace

    built = build_viewer_workspace(tmp_path / "tree")
    node = built["node"]
    linked_run = tmp_path / "run-linked"
    shutil.copytree(built["run_dir"], linked_run)
    channel = tmp_path / "channel"
    case = _Case(channel, "alpha", title="Alpha")
    project = linked_run / "project.json"
    case.version("v1", 1, project.read_bytes())
    case.attempt(1, "v1", project=project, run_dir=linked_run, node_id=node)
    case.end(1, "v1", linked_run, recorded=True)
    source_js = ("() => { const i = document.querySelector('#dtree .dt-d-info'); "
                 "return i ? i.getAttribute('data-source') : null; }")
    with _live_server(channel, tree=built["ws"]) as server:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page, errors = _live_page(browser, server.url)
                _wait_atts(page, f"A['alpha/1'] && A['alpha/1'].end && A['alpha/1'].nodeId === '{node}'")
                page.wait_for_function("() => { const t = window.OSOpticsTree && window.OSOpticsTree.state(); "
                                       "return t && t.enabled && t.nodes === 22; }", timeout=20000)
                page.evaluate(f"() => window.OSOpticsTree.select('{node}')")
                page.wait_for_function(f"() => ({source_js})() === 'run'", timeout=30000)

                audit, audit_errors, envelope = _audit_node(browser, server.url, node)
                run_snap = envelope["snapshot"]
                assert envelope["tree"]["node_id"] == node, envelope["tree"]
                assert envelope["tree"]["render"]["source"] == "run", envelope["tree"]["render"]
                assert run_snap["result_mode"] == "computed_run", run_snap["result_mode"]
                app = audit.locator("#app")
                expect(app).to_have_attribute("data-snapshot-id", run_snap["snapshot_id"], timeout=30000)
                expect(app).to_have_attribute("data-result-mode", "computed_run", timeout=10000)
                expect(app).to_have_attribute("data-project-hash", run_snap["identity"]["project_hash"],
                                              timeout=10000)

                # the run directory removed: the poller drops the run view, the next read falls back to the archive
                shutil.rmtree(linked_run)
                deadline = time.time() + 20
                while True:
                    status, doc, _ = _http_get_status_json(f"{server.url}api/tree/node/{node}")
                    if status == 200 and doc["render"]["source"] == "archived":
                        break
                    assert time.time() < deadline, (status, doc)
                    time.sleep(0.2)
                assert [t["source"] for t in doc["render"]["tried"]] == ["run"], doc["render"]["tried"]
                audit, _more, envelope = _audit_node(browser, server.url, node, page=audit)
                archived_snap = envelope["snapshot"]
                assert envelope["tree"]["render"]["source"] == "archived", envelope["tree"]["render"]
                assert archived_snap["snapshot_id"].startswith(f"tree-{node[:16]}-"), archived_snap["snapshot_id"]
                assert archived_snap["identity"]["project_hash"] == run_snap["identity"]["project_hash"]
                assert archived_snap["scene"]["scene_content_hash"] == built["scene_hash"]
                expect(app).to_have_attribute("data-snapshot-id", archived_snap["snapshot_id"], timeout=30000)
                expect(app).to_have_attribute("data-project-hash", run_snap["identity"]["project_hash"],
                                              timeout=10000)
                page.evaluate(f"() => window.OSOpticsTree.select('{node}')")  # the panel resolves the node again
                page.wait_for_function(f"() => ({source_js})() === 'archived'", timeout=30000)
                assert not errors, errors
                assert not audit_errors, audit_errors
            finally:
                browser.close()


def test_live_design_tree_resyncs_after_a_dropped_stream_rotation_and_lost_messages(tmp_path):
    """Commits made while the page's stream is down arrive on reconnect; a journal rotation (with a branch moved back
    and forward again) and a message chain the page does not hold make it re-read the tree; every node is drawn once
    and the selected node stays selected."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit import tree as design_tree
    from os_optics_kit.tree import store as tree_store
    from tests.tree_fixtures import ROTATE_ENV

    index = json.loads((ROOT / "docs" / "design-tree" / "fixture-index.json").read_text(encoding="utf-8"))
    m02 = index["nodes"]["m02"]["node_id"]
    workspace = tmp_path / "ws"
    shutil.copytree(ROOT / "docs" / "design-tree" / "fixture", workspace)

    def commit(n: int) -> dict:
        project = tmp_path / f"edit-{n}" / "project.json"
        design_tree.checkout(m02 if n == 1 else "side", project, move_head=False, workspace=workspace)
        doc = json.loads(project.read_text(encoding="utf-8"))
        doc["observations"][0]["pose"]["position_mm"][0] += 1.0
        project.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        return design_tree.commit(project, workspace=workspace, branch="side", message=f"edit {n}")

    def settled(nodes: int) -> str:
        seq = tree_store.open_store(workspace).last_seq()
        return (f"() => {{ const t = window.OSOpticsTree.state(); return t.nodes === {nodes} && t.seq === {seq} "
                f"&& document.querySelectorAll('#dtree [role=treeitem]').length === {nodes}; }}")

    with _live_server(tmp_path / "channel", tree=workspace) as server:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page, errors = _live_page(browser, server.url)
                page.wait_for_function("() => { const t = window.OSOpticsTree && window.OSOpticsTree.state(); "
                                       "return t && t.enabled && t.nodes === 20 && t.seq === 23; }", timeout=20000)
                page.click("#treebtn")
                page.wait_for_function("() => !document.getElementById('dtree').hidden", timeout=5000)
                page.click(f"#dtree [data-node='{m02}'] .vt-line")
                page.wait_for_function("() => window.OSOpticsTree.state().selected === '" + m02 + "'", timeout=5000)

                # the stream drops; two commits land meanwhile; the reconnect re-reads the tree
                page.evaluate("() => window.__live.live.es.close()")
                first, second = commit(1), commit(2)
                time.sleep(0.6)  # past a tree poll: the events went to a stream nobody reads
                assert page.evaluate("() => window.OSOpticsTree.state().nodes") == 20
                page.evaluate("() => window.__live.connect()")
                page.wait_for_function(settled(22), timeout=10000)
                rows = _tree_rows(page)
                assert len(rows) == len(set(rows)) == 22, rows
                assert {first["node_id"], second["node_id"]} <= set(rows)

                # a rotation, with the branch moved back and then forward to its old tip
                os.environ[ROTATE_ENV] = "64"
                try:
                    design_tree.set_ref("side", first["node_id"], workspace=workspace)
                    design_tree.set_ref("side", second["node_id"], workspace=workspace)
                finally:
                    os.environ.pop(ROTATE_ENV, None)
                assert tree_store.open_store(workspace)._segment_files(), "the journal did not rotate"
                page.wait_for_function(settled(22), timeout=10000)
                rows = _tree_rows(page)
                assert len(rows) == len(set(rows)) == 22, rows

                # a chain the page does not hold (dropped messages): it re-reads rather than guess
                page.evaluate("() => window.OSOpticsTree.message({kind: 'events', from_seq: 1, tree_seq: 99999, "
                              "events: [], refs: {}, head: null})")
                page.wait_for_function(settled(22), timeout=10000)
                rows = _tree_rows(page)
                assert len(rows) == len(set(rows)) == 22, rows
                assert page.evaluate("() => window.OSOpticsTree.state().selected") == m02
                assert page.evaluate(f"() => document.querySelector(\"#dtree [data-node='{m02}']\")"
                                     ".getAttribute('aria-selected')") == "true"
                assert not errors, errors
            finally:
                browser.close()
# ------------------------------------------------------------------------------------------------ embedded viewer (#143)
_EMBED_PARENT_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>workbench</title></head><body>
<iframe id="viewer" src="{viewer_url}" style="width:{frame_w}px;height:{frame_h}px;border:0"></iframe>
<iframe id="sibling" src="{sibling_url}" style="width:10px;height:10px"></iframe>
<script>
window.__msgs = []; window.__viewerLoaded = false;
const viewer = document.getElementById('viewer');
viewer.addEventListener('load', () => {{ window.__viewerLoaded = true; }});
window.addEventListener('message', e => {{
  window.__msgs.push({{data: e.data, origin: e.origin, fromViewer: e.source === viewer.contentWindow}});
}});
window.toViewer = msg => viewer.contentWindow.postMessage(msg, {viewer_origin!r});
</script></body></html>"""
_EMBED_SIBLING_HTML = "<!doctype html><html><head><title>sibling</title></head><body>sibling</body></html>"
#: Approved parent origins of a test workbench on loopback, given explicitly: the default admits only DSH Desktop's
#: dsh-app://app.
_LOOPBACK_PARENTS = ("http://127.0.0.1:*", "http://localhost:*", "dsh-app:")


def _free_port() -> int:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextlib.contextmanager
def _workbench_pages(viewer_url: str, sibling_url_of, *, port: int = 0, frame: tuple[int, int] = (900, 600)):
    """A stand-in workbench on its own loopback port: /parent.html frames the Viewer (``frame``: its width and height,
    CSS px) and a cross-origin sibling; /sandboxed.html is the same page served as a sandboxed document (an opaque
    "null" origin)."""
    pages: dict[str, bytes] = {}
    sandboxed = {"/sandboxed.html"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            body = pages.get(self.path.split("?")[0])
            if body is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if self.path.split("?")[0] in sandboxed:
                self.send_header("Content-Security-Policy", "sandbox allow-scripts")
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    parts = urlsplit(viewer_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    pages["/parent.html"] = _EMBED_PARENT_HTML.format(viewer_url=viewer_url, sibling_url=sibling_url_of(port),
                                                      viewer_origin=origin, frame_w=frame[0], frame_h=frame[1]).encode()
    pages["/sandboxed.html"] = pages["/parent.html"]
    pages["/sibling.html"] = _EMBED_SIBLING_HTML.encode()
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        httpd.shutdown()
        httpd.server_close()


@contextlib.contextmanager
def _embedded_viewer(origins=None, *, embedded: bool = True, port: int = 0):
    from os_optics_kit.viewer import embed, endpoint

    with ViewerSession(resolve_target(DETECTOR_CASE_PROJECT), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        config = None
        if embedded:
            instance_id, secret = endpoint.new_identity()
            config = embed.EmbedConfig(instance_id=instance_id, workspace="/ws", secret=secret,
                                       parent_origins=tuple(origins or embed.DEFAULT_PARENT_ORIGINS))
        with LocalViewerServer(session, host="127.0.0.1", port=port, heartbeat_interval=2.0, embed=config) as server:
            descriptor = None
            if config is not None:
                descriptor = endpoint.build_descriptor(port=server.port, config=config, tree_root=None, channel=None,
                                                       started_at=endpoint.utc_now())
            yield server, descriptor


def _viewer_frame(page, origin: str):
    """The frame showing the Viewer at ``origin``, or None when the browser refused to frame it."""
    for frame in page.main_frame.child_frames:  # the workbench's own iframes, not the Viewer's engine frames
        try:
            if frame.evaluate("() => location.origin") == origin:
                return frame
        except Exception:  # noqa: BLE001 - an error page in place of a refused frame
            continue
    return None


def _open_workbench(browser, workbench_origin: str, port: int, page_name: str = "parent.html"):
    page = browser.new_page(viewport={"width": 1200, "height": 800}, locale="en-US")
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{workbench_origin}:{port}/{page_name}", wait_until="load")
    page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
    page.wait_for_timeout(500)
    return page, errors


def test_embedded_viewer_is_framed_only_by_approved_parents():
    """#143: --embed admits only the approved workbench origins through frame-ancestors: by default only dsh-app://app
    (no loopback page is implied), an exact http://127.0.0.1:<port> or an explicit :* port when given; a parent outside
    the list, and every parent of an ordinary viewer, is refused."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    workbench_port = _free_port()
    exact = (f"http://127.0.0.1:{workbench_port}",)
    cases = [  # (viewer embedded?, approved origins, workbench origin, framed?)
        (True, None, "http://127.0.0.1", False),  # the default: dsh-app://app only
        (True, None, "http://localhost", False),
        (True, exact, "http://127.0.0.1", True),
        (True, exact, "http://localhost", False),
        (True, _LOOPBACK_PARENTS, "http://127.0.0.1", True),
        (True, _LOOPBACK_PARENTS, "http://localhost", True),
        (True, ("http://localhost:*",), "http://127.0.0.1", False),
        (False, None, "http://127.0.0.1", False),
    ]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for embedded, origins, workbench, framed in cases:
                with _embedded_viewer(origins, embedded=embedded) as (server, _descriptor), \
                        _workbench_pages(server.url, lambda port: f"http://127.0.0.1:{port}/sibling.html",
                                         port=workbench_port) as port:
                    page, errors = _open_workbench(browser, workbench, port)
                    frame = _viewer_frame(page, server.url.rstrip("/"))
                    assert (frame is not None) == framed, (embedded, origins, workbench)
                    if frame is not None:
                        assert frame.evaluate("() => !!window.__osOpticsEmbed"), "the bridge is on the embedded page"
                    assert not errors, errors
                    page.close()
        finally:
            browser.close()


def test_the_workbench_stays_responsive_while_the_embedded_viewer_is_busy():
    """The Viewer has a process of its own beside a workbench page of the same host (``Origin-Agent-Cluster``): while
    the Viewer's page works for 1.5 s without a break, the workbench's timers go on."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    with _embedded_viewer(_LOOPBACK_PARENTS) as (server, _descriptor), \
            _workbench_pages(server.url, lambda port: f"http://127.0.0.1:{port}/sibling.html") as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = _open_workbench(browser, "http://127.0.0.1", port)
            frame = _viewer_frame(page, server.url.rstrip("/"))
            assert frame is not None and frame.evaluate("() => window.originAgentCluster") is True
            page.evaluate("""() => { window.__gap = 0; window.__ticks = 0; let last = performance.now();
              setInterval(() => { const now = performance.now(); window.__ticks++;
                window.__gap = Math.max(window.__gap, now - last); last = now; }, 20); }""")
            frame.evaluate("""() => new Promise(done => setTimeout(() => { const t = performance.now();
              while (performance.now() - t < 1500) { /* busy */ } done(); }, 100))""")
            page.wait_for_function("() => window.__ticks > 5", timeout=10000)
            assert page.evaluate("() => window.__gap") < 1000
            assert not errors, errors
        finally:
            browser.close()


def test_embedded_viewer_answers_only_its_parent_and_only_after_the_proof():
    """#143: the Viewer answers os-optics.auth.challenge from its parent window with a proof the reference verifier
    accepts, sent to the parent's exact origin; it ignores challenges from another window or for another instance,
    application messages before the proof and from any other window, and never sends the secret."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.viewer import embed_auth

    with _embedded_viewer(_LOOPBACK_PARENTS) as (server, descriptor), \
            _workbench_pages(server.url, lambda port: f"http://localhost:{port}/sibling.html") as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, errors = _open_workbench(browser, "http://127.0.0.1", port)
            viewer_origin = server.url.rstrip("/")
            workbench_origin = f"http://127.0.0.1:{port}"
            frame = _viewer_frame(page, viewer_origin)
            assert frame is not None
            sibling = next(f for f in page.frames if f.url.endswith("/sibling.html"))
            frame.wait_for_function("() => window.__osOpticsEmbed && window.__osOpticsEmbed.instanceId()", timeout=10000)
            # what the host decided (prefs.js): nothing until an authenticated parent sends it
            theme_js = "() => window.OSOPrefs.theme.hostValue()"
            locale_js = "() => window.OSOPrefs.locale.hostValue()"
            hp_js = "() => document.documentElement.getAttribute('data-host-prefs')"
            assert frame.evaluate(hp_js) is None   # its own controls stay until the host speaks
            assert frame.evaluate("() => document.documentElement.getAttribute('data-os-optics-theme')") in (
                "light", "dark")  # the system's, before the host speaks: never a missing theme

            def nonce() -> str:
                return embed_auth.b64u_encode(os.urandom(32))

            def challenge(n: str, instance_id: str | None = None) -> dict:
                return {"type": "os-optics.auth.challenge", "v": 1, "nonce": n,
                        "instance_id": instance_id or descriptor["instance_id"]}

            # before any proof: application messages from the parent are ignored, nothing is sent
            page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "dark"})
            page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "zh-CN"})
            # a challenge from another window (a cross-origin sibling on an approved origin pattern), and one for
            # another instance, get no proof
            sibling.evaluate("m => parent.frames[0].postMessage(m, '*')", challenge(nonce()))
            page.evaluate("m => window.toViewer(m)", challenge(nonce(), "0" * 32))
            page.wait_for_timeout(1500)
            assert page.evaluate("() => window.__msgs.filter(m => m.fromViewer).length") == 0
            assert frame.evaluate(theme_js) is None
            assert frame.evaluate(locale_js) is None
            assert frame.evaluate("() => window.__osOpticsEmbed.authenticated()") is False

            # the parent's challenge: a proof to the parent's exact origin, then ready and the selection
            n = nonce()
            page.evaluate("m => window.toViewer(m)", challenge(n))
            page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.ready')",
                                   timeout=READY_TIMEOUT_MS)
            msgs = page.evaluate("() => window.__msgs.filter(m => m.fromViewer)")
            proof = next(m for m in msgs if m["data"]["type"] == "os-optics.auth.proof")
            assert proof["origin"] == viewer_origin
            assert (proof["data"]["v"], proof["data"]["nonce"], proof["data"]["instance_id"]) == (
                1, n, descriptor["instance_id"])
            assert embed_auth.verify_descriptor_proof(descriptor, n, viewer_origin, proof["data"]["proof"])
            assert not embed_auth.verify_descriptor_proof(descriptor, nonce(), viewer_origin, proof["data"]["proof"])
            types = [m["data"]["type"] for m in msgs]
            assert types[0] == "os-optics.auth.proof" and "os-optics.ready" in types, types
            assert frame.evaluate("() => window.__osOpticsEmbed.parentOrigin()") == workbench_origin

            # after the proof: the sibling still cannot drive the Viewer; the parent can
            sibling.evaluate("m => parent.frames[0].postMessage(m, '*')",
                             {"type": "os-optics.theme", "v": 1, "theme": "light"})
            page.wait_for_timeout(500)
            assert frame.evaluate(theme_js) is None
            sibling.evaluate("m => parent.frames[0].postMessage(m, '*')",
                             {"type": "os-optics.locale", "v": 1, "locale": "zh-CN"})
            page.wait_for_timeout(500)
            assert frame.evaluate(locale_js) is None
            page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "dark"})
            page.evaluate("m => window.toViewer(m)", {"type": "os-optics.insets", "v": 1, "top": 12, "left": 300})
            frame.wait_for_function("() => document.documentElement.getAttribute('data-os-optics-theme') === 'dark'",
                                    timeout=5000)
            assert frame.evaluate(theme_js) == "dark"
            assert frame.evaluate(hp_js) == "1"   # the host decides now: the page's own controls step aside
            # the host's language: applied in place, never stored, and an unknown locale is ignored
            page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "fr"})
            page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "zh-CN"})
            frame.wait_for_function("() => document.documentElement.lang === 'zh-CN'", timeout=5000)
            assert frame.evaluate(locale_js) == "zh-CN"
            frame.wait_for_function("() => document.getElementById('app-title').textContent === 'OS Optics 本地查看器'",
                                    timeout=5000)
            assert frame.evaluate("() => localStorage.getItem('os-optics.viewer.locale')") is None
            page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "en"})
            frame.wait_for_function("() => document.documentElement.lang === 'en'", timeout=5000)
            assert frame.evaluate("() => document.documentElement.style.getPropertyValue('--os-optics-inset-left')") \
                == "300px"
            frame.evaluate("() => window.addEventListener('os-optics:select', e => { window.__selected = e.detail; })")
            page.evaluate("m => window.toViewer(m)", {"type": "os-optics.select", "v": 1, "node_id": "a" * 64})
            frame.wait_for_function("() => window.__selected && window.__selected.node_id", timeout=5000)
            frame.evaluate("() => window.dispatchEvent(new CustomEvent('os-optics:selection-changed', "
                           "{detail: {node_id: 'b'.repeat(64)}}))")
            page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.selection' "
                                   "&& m.data.node_id === 'b'.repeat(64))", timeout=5000)
            every = page.evaluate("() => JSON.stringify(window.__msgs)")
            assert descriptor["secret"] not in every
            assert all(m["origin"] == viewer_origin for m in page.evaluate("() => window.__msgs.filter(m => m.fromViewer)"))

            # a challenge for another instance is not answered and leaves the authentication as it was
            page.evaluate("m => window.toViewer(m)", challenge(nonce(), "1" * 32))
            page.wait_for_timeout(300)
            assert frame.evaluate("() => window.__osOpticsEmbed.authenticated()") is True
            assert not errors, errors
        finally:
            browser.close()


def _nonce() -> str:
    from os_optics_kit.viewer import embed_auth

    return embed_auth.b64u_encode(os.urandom(32))


def _challenge(nonce: str, instance_id: str) -> dict:
    return {"type": "os-optics.auth.challenge", "v": 1, "nonce": nonce, "instance_id": instance_id}


def test_embedded_viewer_refuses_an_opaque_null_parent():
    """#143: a sandboxed workbench document (an opaque "null" origin) is unauthenticated in v1: the viewer is either
    not framed at all (frame-ancestors matches no opaque origin) or never answers its challenge. Desktop must keep the
    workbench, and the viewer iframe, on real origins (dsh-app registered as a standard, secure scheme; the iframe
    sandbox with allow-same-origin)."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    with _embedded_viewer(_LOOPBACK_PARENTS) as (server, descriptor), \
            _workbench_pages(server.url, lambda port: f"http://127.0.0.1:{port}/sibling.html") as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            page, _errors = _open_workbench(browser, "http://127.0.0.1", port, "sandboxed.html")
            assert page.evaluate("() => self.origin") == "null"
            frame = _viewer_frame(page, server.url.rstrip("/"))
            for _ in range(2):
                page.evaluate("m => window.toViewer(m)", _challenge(_nonce(), descriptor["instance_id"]))
            page.wait_for_timeout(2000)
            assert page.evaluate("() => window.__msgs.filter(m => m.fromViewer).length") == 0
            if frame is not None:
                assert frame.evaluate("() => !!window.__osOpticsEmbed && window.__osOpticsEmbed.authenticated()") \
                    is False
        finally:
            browser.close()


# In the frame: hold /api/embed/config requests for `delay` ms (forever when null), honouring an abort signal, and
# count how many are in flight at once.
_SLOW_CONFIG_JS = """delay => {
  const real = window.fetch.bind(window);
  window.__cfg = {inflight: 0, max: 0, total: 0, aborted: 0};
  window.fetch = (url, opts) => {
    if (String(url).indexOf('/api/embed/config') < 0) return real(url, opts);
    const c = window.__cfg; c.inflight++; c.total++; c.max = Math.max(c.max, c.inflight);
    return new Promise((resolve, reject) => {
      const done = () => { c.inflight--; };
      const sig = opts && opts.signal;
      if (sig) sig.addEventListener('abort', () => { done(); c.aborted++; reject(new DOMException('aborted', 'AbortError')); });
      if (delay !== null) setTimeout(() => { real(url, opts).then(r => { done(); resolve(r); }, e => { done(); reject(e); }); }, delay);
    });
  };
}"""


def test_embedded_viewer_sends_one_config_request_at_a_time_to_a_slow_server():
    """A slow Viewer server (a busy machine) is not sent a new /api/embed/config request every second on top of the
    ones it has not answered: the instance poll and the messages share the one in flight, a slow answer keeps the
    authentication, and a request that never answers fails after CONFIG_TIMEOUT_MS and ends it (the parent's next
    challenge restores it)."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    viewer_port = _free_port()
    viewer_origin = f"http://127.0.0.1:{viewer_port}"
    with _workbench_pages(viewer_origin + "/", lambda port: f"http://127.0.0.1:{port}/sibling.html") as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            with _embedded_viewer(_LOOPBACK_PARENTS, port=viewer_port) as (_server, descriptor):
                page, errors = _open_workbench(browser, "http://127.0.0.1", port)
                frame = _viewer_frame(page, viewer_origin)
                assert frame is not None
                frame.wait_for_function("() => window.__osOpticsEmbed && window.__osOpticsEmbed.instanceId()",
                                        timeout=10000)
                page.evaluate("m => window.toViewer(m)", _challenge(_nonce(), descriptor["instance_id"]))
                frame.wait_for_function("() => window.__osOpticsEmbed.authenticated()", timeout=10000)

                # slow (3 s) answers: polls and messages wait for the one request instead of piling up
                frame.evaluate(_SLOW_CONFIG_JS, 3000)
                for i in range(6):
                    frame.evaluate("i => window.dispatchEvent(new CustomEvent('os-optics:selection-changed', "
                                   "{detail: {node_id: String(i).repeat(64)}}))", i)
                    page.wait_for_timeout(1000)
                stats = frame.evaluate("() => window.__cfg")
                assert stats["total"] >= 2 and stats["max"] == 1, stats
                assert frame.evaluate("() => window.__osOpticsEmbed.authenticated()") is True

                # no answer at all: the request fails after its timeout and the authentication ends
                frame.evaluate(_SLOW_CONFIG_JS, None)
                frame.wait_for_function("() => !window.__osOpticsEmbed.authenticated()", timeout=20000)
                stats = frame.evaluate("() => window.__cfg")
                assert stats["aborted"] >= 1 and stats["max"] == 1, stats
                assert not errors, errors
        finally:
            browser.close()


def test_embedded_viewer_drops_its_authentication_when_restarted_on_the_same_port():
    """#143: a viewer restarted on the same port is a new instance: the open page stops speaking for the old one at
    once (every message to the parent re-checks the instance first), answers no challenge for the old instance, and
    a reloaded frame authenticates as the new one."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.viewer import embed_auth

    viewer_port = _free_port()
    viewer_origin = f"http://127.0.0.1:{viewer_port}"
    with _workbench_pages(viewer_origin + "/", lambda port: f"http://127.0.0.1:{port}/sibling.html") as port, \
            sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            with _embedded_viewer(_LOOPBACK_PARENTS, port=viewer_port) as (_server, old):
                page, errors = _open_workbench(browser, "http://127.0.0.1", port)
                frame = _viewer_frame(page, viewer_origin)
                assert frame is not None
                frame.wait_for_function("() => window.__osOpticsEmbed && window.__osOpticsEmbed.instanceId()",
                                        timeout=10000)
                page.evaluate("m => window.toViewer(m)", _challenge(_nonce(), old["instance_id"]))
                page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && "
                                       "m.data.type === 'os-optics.ready')", timeout=READY_TIMEOUT_MS)
                assert frame.evaluate("() => window.__osOpticsEmbed.authenticated()") is True

            for _ in range(50):  # the same port, a new instance (id and secret)
                try:
                    restarted = _embedded_viewer(_LOOPBACK_PARENTS, port=viewer_port)
                    server, new = restarted.__enter__()
                    break
                except Exception:  # noqa: BLE001 - the port is not free yet
                    time.sleep(0.1)
            else:
                pytest.skip("the viewer port was not free again")
            try:
                assert new["instance_id"] != old["instance_id"]
                before = page.evaluate("() => window.__msgs.filter(m => m.fromViewer).length")
                # at once after the restart: the old page must not send a selection for the old instance
                frame.evaluate("() => window.dispatchEvent(new CustomEvent('os-optics:selection-changed', "
                               "{detail: {node_id: 'c'.repeat(64)}}))")
                frame.wait_for_function("() => !window.__osOpticsEmbed.authenticated()", timeout=5000)
                page.evaluate("m => window.toViewer(m)", _challenge(_nonce(), old["instance_id"]))
                page.wait_for_timeout(1500)
                assert page.evaluate("() => window.__msgs.filter(m => m.fromViewer).length") == before
                assert frame.evaluate("() => window.__osOpticsEmbed.authenticated()") is False

                # the workbench reloads the frame: it now proves the new instance, which the old secret cannot verify
                page.evaluate("() => { window.__viewerLoaded = false; const f = document.getElementById('viewer'); "
                              "f.src = f.src; }")
                page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
                frame = _viewer_frame(page, viewer_origin)
                assert frame is not None
                frame.wait_for_function(f"() => window.__osOpticsEmbed && "
                                        f"window.__osOpticsEmbed.instanceId() === {new['instance_id']!r}",
                                        timeout=10000)
                n = _nonce()
                page.evaluate("m => window.toViewer(m)", _challenge(n, new["instance_id"]))
                page.wait_for_function("() => window.__msgs.filter(m => m.fromViewer && "
                                       "m.data.type === 'os-optics.auth.proof').length === 2", timeout=10000)
                proof = page.evaluate("() => window.__msgs.filter(m => m.fromViewer && "
                                      "m.data.type === 'os-optics.auth.proof')[1].data")
                assert embed_auth.verify_descriptor_proof(new, n, viewer_origin, proof["proof"])
                assert not embed_auth.verify_descriptor_proof(old, n, viewer_origin, proof["proof"])
                assert not errors, errors
            finally:
                restarted.__exit__(None, None, None)
        finally:
            browser.close()


_LIVE_LANG_JS = """() => ({
  lang: document.documentElement.lang, title: document.title,
  commands: document.querySelector('[data-i18n="commands"]').textContent,
  run: document.querySelector('#nums .n-run span').textContent,
  btn: document.getElementById('langbtn').textContent, btnHidden: document.getElementById('langbtn').hidden,
  hostPrefs: document.documentElement.getAttribute('data-host-prefs'),
  theme: document.documentElement.getAttribute('data-os-optics-theme'),
  stored: localStorage.getItem('os-optics.viewer.locale'),
  caseKey: window.__live.show.caseKey, cam: window.__live.camera(),
})"""


def test_live_page_switches_language_in_place_and_honours_reduced_motion(tmp_path):
    """v1.0 UX: the Live page speaks English or Simplified Chinese. Standalone, its language button switches in place
    (no reload: the case on air and the camera mode stay) and the choice is stored; ?lang=zh starts in Chinese. With
    the system's reduced motion set and no ?camera=, the camera starts fixed wide. Its stage keeps its dark theme."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    blank = tmp_path / "blank.json"
    blank.write_text('{"note": "not a Project"}', encoding="utf-8")
    _LiveAttempt(tmp_path / "channel", "s1", blank, label="S")
    ready = ("() => { const L = window.__live; return !!(L && L.live.connected && L.show.caseKey === 's1' "
             "&& document.querySelector('#nums .n-run span')); }")
    with _live_server(tmp_path / "channel") as server:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="en-US")
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(server.url, wait_until="domcontentloaded")
                page.wait_for_function(ready, timeout=30000)
                st = page.evaluate(_LIVE_LANG_JS)
                assert (st["lang"], st["title"], st["commands"], st["run"], st["btn"], st["btnHidden"]) == (
                    "en", "OS Optics Live", "commands", "in progress", "中文", False), st
                assert st["hostPrefs"] is None and st["theme"] in ("light", "dark"), st
                cam = st["cam"]
                page.evaluate("() => { window.__marker = 1; }")
                page.click("#langbtn")
                page.wait_for_function("() => document.documentElement.lang === 'zh-CN'", timeout=5000)
                st = page.evaluate(_LIVE_LANG_JS)
                assert (st["title"], st["commands"], st["run"], st["btn"], st["stored"]) == (
                    "OS Optics 实时", "命令", "进行中", "EN", "zh-CN"), st
                assert st["caseKey"] == "s1" and st["cam"] == cam, st
                assert page.evaluate("() => window.__marker") == 1   # switched in place, not reloaded
                page.click("#langbtn")
                page.wait_for_function("() => document.documentElement.lang === 'en'", timeout=5000)
                assert page.evaluate(_LIVE_LANG_JS)["commands"] == "commands"
                page.close()

                # ?lang=zh starts in Chinese (a fresh context: nothing stored)
                ctx = browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US", reduced_motion="reduce")
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(server.url + "?lang=zh", wait_until="domcontentloaded")
                page.wait_for_function(ready, timeout=30000)
                st = page.evaluate(_LIVE_LANG_JS)
                assert (st["lang"], st["commands"], st["run"]) == ("zh-CN", "命令", "进行中"), st
                assert st["cam"] == "wide", st   # reduced motion: the camera starts fixed wide
                ctx.close()
                assert not errors, errors
            finally:
                browser.close()


def test_classic_viewer_theme_follows_system_persists_a_choice_and_relabels_in_chinese(browser_env, tmp_path):
    """v1.0 UX: the classic Viewer follows the system theme by default, keeps a chosen Light or Dark theme across a
    reload (localStorage, applied before first paint by prefs.js), and its appearance control is labelled in Chinese."""
    from playwright.sync_api import expect, sync_playwright

    browser_path, run_a, _run_b, _hash_a, _hash_b = browser_env
    watched = tmp_path / "watched_theme"
    shutil.copytree(run_a, watched)
    theme = "() => document.documentElement.getAttribute('data-os-optics-theme')"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 840}, locale="en-US", color_scheme="dark")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            with ViewerSession(resolve_target(watched), poll_interval=0.05) as session:
                session.load_initial()
                session.start()
                with LocalViewerServer(session, host="127.0.0.1", port=0) as server:
                    page.goto(server.url, wait_until="domcontentloaded")
                    expect(page.locator("#app")).to_have_attribute("data-revision", "1", timeout=20000)
                    assert page.evaluate(theme) == "dark"           # follows the system
                    assert page.input_value("#theme-select") == "system"
                    bg = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
                    page.select_option("#theme-select", "light")
                    assert page.evaluate(theme) == "light"
                    assert page.evaluate("() => getComputedStyle(document.body).backgroundColor") != bg
                    page.reload(wait_until="domcontentloaded")
                    assert page.evaluate(theme) == "light"          # kept across a reload
                    assert page.input_value("#theme-select") == "light"
                    page.goto(f"{server.url}?lang=zh", wait_until="domcontentloaded")
                    expect(page.locator("#theme-select option[value=system]")).to_have_text("跟随系统", timeout=10000)
                    assert page.evaluate("() => document.documentElement.lang") == "zh-CN"
            ctx.close()
            assert not errors, errors
        finally:
            browser.close()


# ------------------------------------------------------------------------------------------- Live page themes (#145)
#: what the Live page shows of its theme: the resolved theme, the control, the stored choice and the colours of the
#: places the tests compare (computed styles); the seats' and the results' ::before, which would draw a panel behind
#: either column (none in either theme: they float on the stage)
_LIVE_THEME_JS = """() => {
  const q = s => document.querySelector(s), cs = e => e ? getComputedStyle(e) : null;
  const sel = q('#themesel'), seats = q('#seats'), tab = q('.tab.on');
  return {
    theme: document.documentElement.getAttribute('data-os-optics-theme'),
    scheme: getComputedStyle(document.documentElement).colorScheme,
    hostPrefs: document.documentElement.getAttribute('data-host-prefs'),
    sel: sel.value, selShown: !sel.hidden && getComputedStyle(sel).display !== 'none',
    stored: localStorage.getItem('os-optics.viewer.theme'),
    body: cs(document.body).backgroundColor, ink: cs(document.body).color,
    top: cs(q('#top')).backgroundImage, deck: cs(q('.dp')).backgroundImage, deckText: cs(q('.dp-h span')).color,
    card: getComputedStyle(seats, '::before').backgroundColor, cardContent: getComputedStyle(seats, '::before').content,
    seatName: q('.seat-name') ? cs(q('.seat-name')).color : null,
    featLabel: q('.f-label') ? cs(q('.f-label')).color : null,
    tabOn: tab ? {color: cs(tab).color, bg: cs(tab).backgroundImage} : null,
    canvas: window.LiveTheme ? window.LiveTheme.get().blend : null,
    resultsCard: getComputedStyle(q('#results'), '::before').backgroundColor,
    resultsCardContent: getComputedStyle(q('#results'), '::before').content,
  };
}"""

#: the seats' and the results' texts the light theme must keep legible on the stage behind them: the seat's name, the
#: agent on it or, while the seat is acting, its action's value (in its place: a seat's colour as text), the featured
#: result's title and its seat (read as drawn: _StagePixels.texts)
_LIVE_SEAT_TEXTS = "#seats .seat-name, #seats .seat-who, #seats .seat-act .v, #results .f-label, #results .f-seat"

#: the Live page settled with a result on air: the tab, a seat and the featured result shown, the spot plots drawn
#: whole (none left blank) in the theme now applied, the stage's curtain up on the case's own bench, and no finite
#: animation or transition still running on the tab bar, the seats, the results or the curtain (the endless ones, a
#: breathing beat or a blinking mark, never end and are not waited for)
_LIVE_ON_AIR_SETTLED_JS = """() => {
  const q = s => document.querySelector(s), L = window.__live, root = document.documentElement;
  if (!L || !q('.tab.on') || !q('#seats .seat-name') || !q('#results .f-label') || !q('#results .f-spots canvas')) {
    return false;
  }
  if (!window.LiveTheme || window.LiveTheme.get().name !== root.getAttribute('data-os-optics-theme')) return false;
  if (L.panels.feat.drawnU !== 1) return false;
  // the stage shows the case's own bench (its curtain is up)
  const curtain = q('#curtain');
  if (curtain && (curtain.classList.contains('down') || curtain.classList.contains('hold'))) return false;
  // every spot plot holds a drawing (not a canvas left blank)
  for (const c of document.querySelectorAll('#results .f-spots canvas')) {
    const blank = document.createElement('canvas');
    blank.width = c.width; blank.height = c.height;
    if (c.toDataURL() === blank.toDataURL()) return false;
  }
  return !document.getAnimations().some(a => {
    const t = a.effect && a.effect.target;
    return a.playState === 'running' && t && t.closest && t.closest('#top, #seats, #results, #curtain')
      && isFinite(a.effect.getComputedTiming().endTime);
  });
}"""

# The spot plot is static between redraws; the activity lanes scroll with time, so their check reads only the first
# lane's seat bar at the left edge (x 0..1, drawn in the theme's seat colour every frame), which time doesn't move.
_LIVE_CANVASES_JS = """() => {
  const t = document.querySelector('#trace');
  const bar = t.getContext('2d').getImageData(0, Math.max(0, Math.floor(t.height * 0.1)), 1, 1).data;
  return {
    spots: document.querySelector('#results .f-spots canvas').toDataURL(),
    trace: Array.from(bar).join(','),
  };
}"""


#: How long a host waits for os-optics.ready after its challenge: the page's own bounds (embed-bridge.js) after the
#: proof are the example list's EXAMPLE_TIMEOUT_MS (5 s), then the fresh config check of every message, which may
#: wait for the request in flight and then one more (2 x CONFIG_TIMEOUT_MS, 20 s): 25 s, and a margin.
READY_TIMEOUT_MS = 30000


def _colors(css: str) -> list[tuple[float, float, float]]:
    """The rgb() / rgba() colours in a computed CSS value, in order (0..255)."""
    return [tuple(float(v) for v in m.groups()[:3])
            for m in re.finditer(r"rgba?\(\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)(?:,\s*[\d.]+)?\s*\)", css or "")]


def _rgba(css: str) -> tuple[float, float, float, float]:
    """A computed CSS colour as 0..255 channels and its alpha: rgb() / rgba(), or color(srgb r g b [/ a]) with 0..1
    channels (what a color-mix() in srgb computes to)."""
    css = (css or "").strip()
    m = re.fullmatch(r"rgba?\(\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)(?:,\s*([\d.]+))?\s*\)", css)
    if m:
        return (float(m[1]), float(m[2]), float(m[3]), float(m[4]) if m[4] is not None else 1.0)
    m = re.fullmatch(r"color\(srgb\s+([\d.e-]+)\s+([\d.e-]+)\s+([\d.e-]+)(?:\s*/\s*([\d.e-]+))?\s*\)", css)
    assert m, css
    return (float(m[1]) * 255.0, float(m[2]) * 255.0, float(m[3]) * 255.0, float(m[4]) if m[4] is not None else 1.0)


def _over(fg: tuple[float, float, float], alpha: float, bg: tuple[float, float, float]) -> tuple[float, float, float]:
    """``fg`` drawn at ``alpha`` over ``bg``."""
    return tuple(f * alpha + b * (1.0 - alpha) for f, b in zip(fg, bg))


def _luminance(rgb: tuple[float, float, float]) -> float:
    def lin(c: float) -> float:
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg: str, bg: tuple[float, float, float]) -> float:
    (text,) = _colors(fg)
    hi, lo = sorted((_luminance(text), _luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _screenshot_dir(tmp_path: Path) -> Path:
    """Where the Live theme screenshots go: $OS_OPTICS_KIT_SCREENSHOT_DIR (CI uploads it), else the test's own."""
    out = Path(os.environ.get("OS_OPTICS_KIT_SCREENSHOT_DIR") or tmp_path / "screenshots")
    out.mkdir(parents=True, exist_ok=True)
    return out


# ------------------------------------------------------------------------------------ the Live stage as rendered (pixels)
# A theme must reach what the page draws, not only its CSS: a light body can sit behind a dark or blank canvas. These
# helpers read a screenshot's pixels (decoded by the browser in a blank page of the same context: no image library is
# needed) where the page says its parts are: the open stage between the panels, the traced rays (each beam's path),
# the schematic light and the bench's hardware.

#: the open stage between the panels (CSS px): right of the seats, left of the results, below the tab bar, above the
#: deck; and the boxes that cover it (none of the samples is taken under them)
_LIVE_STAGE_RECT_JS = """() => {
  const r = s => { const e = document.querySelector(s); if (!e) return null;
    const b = e.getBoundingClientRect(); return b.width && b.height ? {x0: b.left, y0: b.top, x1: b.right, y1: b.bottom} : null; };
  const seats = r('#seats'), results = r('#results'), deck = r('#status'), top = r('#top');
  const x0 = Math.ceil((seats ? seats.x1 : 0) + 16), x1 = Math.floor((results ? results.x0 : innerWidth) - 16);
  const y0 = Math.ceil((top ? top.y1 : 0) + 24), y1 = Math.floor((deck ? deck.y0 : innerHeight) - 12);
  const covers = ['#seats', '#results', '#status', '#top', '#brand', '#note', '#tag', '#gl-note', '#dtree', '#vtree',
    '.top-end'].map(r).filter(Boolean);
  return {x0, y0, x1, y1, covers, dpr: devicePixelRatio, w: innerWidth, h: innerHeight};
}"""

#: where the bench's light and hardware are on screen (CSS px), from the scene the stage drew: per traced beam, points
#: on its traced path itself (along its PRIMARY rays' segments, where the scene document puts them: a drawing that
#: moved a ray aside would miss them), its wavelength, its scene colour and its stroke's nesting; points on the
#: schematic light's rays; points on the hardware (none when the design is drawn as optics alone)
_LIVE_STAGE_POINTS_JS = """() => {
  const L = window.__live, st = L.stage, m = st.model, T = window.OPENSCI_THREE;
  if (!m) return null;
  const out = {beams: [], schematic: [], hardware: []};
  const P = (v) => { const s = st.toScreen(v); return s.visible ? [s.x, s.y] : null; };
  (m.tracedGroups || []).forEach(g => {
    const pts = [], normals = [];
    (g.beam.runs || []).forEach(r => {
      if ((r.role || 'PRIMARY') !== 'PRIMARY' || !r.points || r.points.length < 2) return;
      for (let i = 0; i + 1 < r.points.length; i++) {
        const a = new T.Vector3(...r.points[i]), b = new T.Vector3(...r.points[i + 1]);
        if (b.clone().sub(a).lengthSq() < 1e-10) continue;
        const sa = P(a), sb = P(b);
        let nx = 0, ny = 0;
        if (sa && sb) { const dx = sb[0] - sa[0], dy = sb[1] - sa[1], l = Math.hypot(dx, dy); if (l > 1e-6) { nx = -dy / l; ny = dx / l; } }
        for (const u of [0.3, 0.5, 0.7]) {
          const q = P(a.clone().lerp(b, u));
          if (q) { pts.push(q); normals.push([nx, ny]); }
        }
      }
    });
    out.beams.push({nm: g.beam.wavelength_nm, rgb: g.beam.rgb, nest: g.nest, drawn: g.color.toArray(), points: pts,
      normals});
  });
  (m.schematicLines || []).forEach(ln => {
    for (let i = 1; i + 1 < ln.points.length; i++) { const q = P(ln.points[i]); if (q) out.schematic.push(q); }
  });
  (m.style === 'bench' ? m.benchMarks : []).forEach(v => { const q = P(v); if (q) out.hardware.push(q); });
  return out;
}"""

#: a screenshot's pixels (PNG, base64): the stage rectangle's luminance (median, p10, p90, the share of dark and of
#: light pixels); per point the pixel of greatest contrast against the stage's median in a window of +-win CSS px (its
#: contrast and colour); per hardware point the contrast its window's stronger quarter of pixels reaches (a thin rail
#: fills that much of a 7 CSS px window); in the region within 3 CSS px of the ``region`` points, the pixels that
#: stand at 2:1 or more (contrast and colour) and how many pixels the region has; per box of ``boxes`` the median
#: pixel of a 2 CSS px ring around it (what a text in the box is read against)
_PIXELS_JS = """async ({png, rect, sets, win, hw, region, boxes}) => {
  const bytes = Uint8Array.from(atob(png), c => c.charCodeAt(0));
  const bmp = await createImageBitmap(new Blob([bytes], {type: 'image/png'}));
  const cv = new OffscreenCanvas(bmp.width, bmp.height), g = cv.getContext('2d', {willReadFrequently: true});
  g.drawImage(bmp, 0, 0);
  const W = bmp.width, H = bmp.height, d = g.getImageData(0, 0, W, H).data, k = W / rect.w;
  const LUT = new Float64Array(256);
  for (let i = 0; i < 256; i++) { const c = i / 255; LUT[i] = c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
  const lum = i => 0.2126 * LUT[d[i]] + 0.7152 * LUT[d[i + 1]] + 0.0722 * LUT[d[i + 2]];
  const inCover = (x, y) => rect.covers.some(c => x >= c.x0 && x <= c.x1 && y >= c.y0 && y <= c.y1);
  const ls = [];
  const step = Math.max(1, Math.round(k));
  for (let y = Math.round(rect.y0 * k); y < Math.round(rect.y1 * k); y += step) {
    for (let x = Math.round(rect.x0 * k); x < Math.round(rect.x1 * k); x += step) {
      if (inCover(x / k, y / k)) continue;
      ls.push(lum((y * W + x) * 4));
    }
  }
  ls.sort((a, b) => a - b);
  const q = f => ls.length ? ls[Math.min(ls.length - 1, Math.floor(f * ls.length))] : null;
  const ref = q(0.5);
  const contrast = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  const stage = {median: ref, p10: q(0.1), p90: q(0.9), n: ls.length,
    dark: ls.filter(v => v < 0.05).length / Math.max(ls.length, 1), light: ls.filter(v => v > 0.6).length / Math.max(ls.length, 1)};
  const out = {};
  for (const name of Object.keys(sets)) {
    out[name] = sets[name].map(([x, y]) => {
      if (inCover(x, y)) return null;
      let best = null;
      for (let dy = -win; dy <= win; dy += 1 / k) for (let dx = -win; dx <= win; dx += 1 / k) {
        const px = Math.round((x + dx) * k), py = Math.round((y + dy) * k);
        if (px < 0 || py < 0 || px >= W || py >= H) continue;
        const i = (py * W + px) * 4, c = contrast(lum(i), ref);
        if (!best || c > best.c) best = {c, rgb: [d[i], d[i + 1], d[i + 2]]};
      }
      return best;
    }).filter(Boolean);
  }
  const hardware = (hw || []).map(([x, y]) => {
    if (inCover(x, y)) return null;
    const v = [], r = Math.max(3, Math.round(3 * k));
    for (let dy = -r; dy <= r; dy++) for (let dx = -r; dx <= r; dx++) {
      const px = Math.round(x * k) + dx, py = Math.round(y * k) + dy;
      if (px >= 0 && py >= 0 && px < W && py < H) v.push(contrast(lum((py * W + px) * 4), ref));
    }
    v.sort((a, b) => a - b);
    return {c: v[Math.floor(v.length * 0.75)]};
  }).filter(Boolean);
  const seen = new Set(), pixels = [];
  (region || []).forEach(([x, y]) => {
    if (inCover(x, y)) return;
    const r = Math.round(3 * k);
    for (let dy = -r; dy <= r; dy++) for (let dx = -r; dx <= r; dx++) {
      const px = Math.round(x * k) + dx, py = Math.round(y * k) + dy, j = py * W + px;
      if (px < 0 || py < 0 || px >= W || py >= H || seen.has(j)) continue;
      seen.add(j);
      const i = j * 4, c = contrast(lum(i), ref);
      if (c >= 2) pixels.push([c, d[i], d[i + 1], d[i + 2]]);
    }
  });
  const backs = (boxes || []).map(b => {
    const v = [], X0 = Math.round(b.x0 * k), X1 = Math.round(b.x1 * k), Y0 = Math.round(b.y0 * k), Y1 = Math.round(b.y1 * k);
    const m = Math.max(2, Math.round(2 * k));
    for (let y = Y0 - m; y < Y1 + m; y++) for (let x = X0 - m; x < X1 + m; x++) {
      if (x >= X0 && x < X1 && y >= Y0 && y < Y1) continue;
      if (x >= 0 && y >= 0 && x < W && y < H) { const i = (y * W + x) * 4; v.push([lum(i), d[i], d[i + 1], d[i + 2]]); }
    }
    v.sort((a, b) => a[0] - b[0]);
    return v.length ? v[Math.floor(v.length / 2)].slice(1) : null;
  });
  return {stage, points: out, hardware, region: {n: seen.size, pixels}, backs};
}"""


def _hue(rgb) -> float | None:
    """The HSV hue (degrees) of a 0..1 or 0..255 colour, or None for a grey."""
    top = max(rgb)
    r, g, b = (c / top for c in rgb) if top > 0 else (0.0, 0.0, 0.0)
    hi, lo = max(r, g, b), min(r, g, b)
    if top <= 0 or hi - lo < 0.12:
        return None
    if hi == r:
        h = ((g - b) / (hi - lo)) % 6
    elif hi == g:
        h = (b - r) / (hi - lo) + 2
    else:
        h = (r - g) / (hi - lo) + 4
    return h * 60.0


def _hue_gap(a: float | None, b: float | None) -> float:
    if a is None or b is None:
        return 180.0
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


class _StagePixels:
    """Reads the Live stage's rendered pixels for ``page`` (a blank page of the same browser context decodes them)."""

    def __init__(self, context, *, hold_frame: bool = False) -> None:
        self.hold_frame = hold_frame
        self.reader = context.new_page()
        self.reader.goto("about:blank")

    def measure(self, page, *, frame=None, clip_to=None, win: float = 1.0, beams: bool = True, shot: Path | None = None,
                keep_png: bool = False):
        """The stage's luminance, each traced beam's path (contrast and hue of its strongest pixel within ``win`` CSS
        px), the schematic light's and the traced light's strongest pixels within 4 CSS px, the hardware's contrast,
        the traced bundle's pixels (``bundle``: those within 3 CSS px of any beam's path that stand at 2:1 or more).
        ``frame``: the Live page's frame when it is embedded (its pixels are read from a screenshot of ``clip_to``, the
        iframe element's locator on ``page``)."""
        target = frame or page
        out = None
        for attempt in range(3):
            # a headless capture now and then holds a frame without the 3D stage's drawing (the backdrop, floor and
            # bench all missing, the canvases over it drawn): a stage with no drawn pixel at any hardware point (or
            # beam, for optics alone) is captured again, two frames later
            if not self.hold_frame:
                target.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            out = self._measure(page, target, clip_to, win, beams)
            drawn = out["hardware"] or [q for b in out["beams"] for q in b["path"]]
            if any(q["c"] >= 1.1 for q in drawn) or not drawn:
                break
        out["captures"] = attempt + 1
        if shot is not None:
            shot.write_bytes(out["png"])
        if not keep_png:
            out.pop("png")
        return out

    def _measure(self, page, target, clip_to, win, beams):
        import base64

        # Sample projected positions and the compositor's pixels from the very same rendered frame.
        held = target.wait_for_function(_HOLD_STAGE_JS, timeout=60000) if self.hold_frame else None
        try:
            rect = target.evaluate(_LIVE_STAGE_RECT_JS)
            pts = target.evaluate(_LIVE_STAGE_POINTS_JS) if beams else None
            png = clip_to.screenshot() if clip_to is not None else page.screenshot()
        finally:
            if held is not None:
                initial, before, after = held.evaluate("resume => resume()")
                held.dispose()
        if held is not None:
            assert initial < before == after, ("expected one fresh, stable frame", initial, before, after)
        sets: dict[str, list] = {}
        if pts:
            for i, b in enumerate(pts["beams"]):
                sets[f"path{i}"] = b["points"]
                sets[f"near{i}"] = b["points"]
            sets["schematic"] = pts["schematic"]
        tight = self.reader.evaluate(_PIXELS_JS, {"png": base64.b64encode(png).decode(), "rect": rect,
                                                  "sets": {k: v for k, v in sets.items() if k.startswith("path")},
                                                  "win": win, "hw": pts["hardware"] if pts else [],
                                                  "region": [q for b in pts["beams"] for q in b["points"]] if pts else []})
        wide = self.reader.evaluate(_PIXELS_JS, {"png": base64.b64encode(png).decode(), "rect": rect,
                                                 "sets": {k: v for k, v in sets.items() if not k.startswith("path")},
                                                 "win": 4, "hw": []}) if sets else {"points": {}}
        out = {"rect": rect, "stage": tight["stage"], "hardware": tight["hardware"], "bundle": tight["region"],
               "beams": [], "png": png}
        if pts:
            for i, b in enumerate(pts["beams"]):
                out["beams"].append({**{k: b[k] for k in ("nm", "rgb", "nest", "drawn")},
                                     "path": tight["points"][f"path{i}"], "near": wide["points"][f"near{i}"],
                                     "_points": b["points"], "_normals": b["normals"]})
            out["schematic"] = wide["points"]["schematic"]
        return out

    def each_beam(self, page, *, frame=None, clip_to=None, shots: Path | None = None) -> list[dict]:
        """Each traced beam drawn alone (the others' meshes hidden for the capture, then shown again), measured on its
        own traced path within 1 CSS px: whether every wavelength reads in its colour where the scene puts it."""
        target = frame or page
        n = target.evaluate("() => window.__live.stage.model.tracedGroups.length")
        import base64

        out = []
        try:
            for i in range(n):
                target.evaluate(_LIVE_SOLO_JS, i)
                shot = shots.with_name(f"{shots.stem}-beam{i}.png") if shots is not None else None
                m = self.measure(page, frame=frame, clip_to=clip_to, shot=shot, keep_png=True)
                b = m["beams"][i]
                b["offsets"] = self.reader.evaluate(_CENTRE_JS, {
                    "png": base64.b64encode(m["png"]).decode(), "rect": m["rect"], "points": b["_points"],
                    "normals": b["_normals"], "ref": m["stage"]["median"], "r": 8})
                out.append({**b, "stage": m["stage"]})
        finally:
            target.evaluate(_LIVE_SOLO_JS, -1)
        return out

    def texts(self, page, selector: str) -> list[dict]:
        """Each shown text matching ``selector`` as read: its colour (its alpha and the opacity it is drawn at) over
        what is drawn around it in a screenshot (the median pixel of a ring around its box), the contrast that makes, and the contrast
        it must reach (4.5, or 3 for large text)."""
        import base64

        items = page.evaluate(_LIVE_TEXTS_JS, selector)
        rect = page.evaluate(_LIVE_STAGE_RECT_JS)
        png = page.screenshot()
        got = self.reader.evaluate(_PIXELS_JS, {"png": base64.b64encode(png).decode(), "rect": rect, "sets": {},
                                                "win": 1, "hw": [], "region": [], "boxes": [t["box"] for t in items]})
        out = []
        for t, back in zip(items, got["backs"]):
            if back is None:
                continue
            r, g, b, a = _rgba(t["color"])
            seen = _over((r, g, b), a * t["opacity"], tuple(back))
            large = t["size"] >= 24 or (t["size"] >= 18.66 and t["weight"] >= 700)
            out.append({**t, "back": back, "contrast": _contrast(f"rgb({seen[0]}, {seen[1]}, {seen[2]})", tuple(back)),
                        "needs": 3.0 if large else 4.5})
        return out

    def close(self) -> None:
        self.reader.close()


#: per point on a beam's traced path (CSS px, with the path's screen normal), where the drawn stroke's centre is: the
#: centroid, across the path within +-r CSS px, of each pixel's contrast against the stage above 1 (CSS px along the
#: normal; null where nothing is drawn or a panel covers it). A sample's luminance is read where the sample is, between
#: the four pixels around it (a pixel's value stands at its centre, i + 0.5): the pixel a sample rounds to lies up to a
#: pixel further along +x and +y, which put the centre found 0.5 (nx + ny) px to one side on average
_CENTRE_JS = """async ({png, rect, points, normals, ref, r}) => {
  const bytes = Uint8Array.from(atob(png), c => c.charCodeAt(0));
  const bmp = await createImageBitmap(new Blob([bytes], {type: 'image/png'}));
  const cv = new OffscreenCanvas(bmp.width, bmp.height), g = cv.getContext('2d', {willReadFrequently: true});
  g.drawImage(bmp, 0, 0);
  const W = bmp.width, H = bmp.height, d = g.getImageData(0, 0, W, H).data, k = W / rect.w;
  const lin = c => { c /= 255; return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
  const inCover = (x, y) => rect.covers.some(c => x >= c.x0 && x <= c.x1 && y >= c.y0 && y <= c.y1);
  const lum = (px, py) => {
    const i = (py * W + px) * 4;
    return 0.2126 * lin(d[i]) + 0.7152 * lin(d[i + 1]) + 0.0722 * lin(d[i + 2]);
  };
  return points.map(([x, y], j) => {
    const [nx, ny] = normals[j];
    if (!nx && !ny) return null;
    let sw = 0, sx = 0;
    for (let t = -r; t <= r; t += 1 / k) {
      const X = x + nx * t, Y = y + ny * t;
      if (inCover(X, Y)) return null;
      const u = X * k - 0.5, v = Y * k - 0.5, px = Math.floor(u), py = Math.floor(v), fu = u - px, fv = v - py;
      if (px < 0 || py < 0 || px + 1 >= W || py + 1 >= H) return null;
      const l = (1 - fv) * ((1 - fu) * lum(px, py) + fu * lum(px + 1, py))
        + fv * ((1 - fu) * lum(px, py + 1) + fu * lum(px + 1, py + 1));
      const w = Math.max(0, (Math.max(l, ref) + 0.05) / (Math.min(l, ref) + 0.05) - 1.15);
      sw += w; sx += w * t;
    }
    return sw > 1 ? sx / sw : null;
  });
}"""


#: show only the traced beam ``i`` (all of them for -1): the other beams' meshes are hidden, nothing else changes
_LIVE_SOLO_JS = """(i) => { (window.__live.stage.model.tracedGroups || []).forEach((g, j) =>
  g.meshes.forEach(x => { x.visible = i < 0 || i === j; })); }"""


#: Live queues a new WebGL draw every frame. Waiting for a draw to finish still lets later frames
#: compete with the screenshot on a software compositor (kit#353). Let two real frames run, holding
#: callbacks scheduled by the second until the screenshot finishes. Keep browser compositing, clocks
#: and timers live. Resume through native rAF so each subsequent sample gets a fresh animated frame.
_HOLD_STAGE_JS = """async () => {
  await new Promise(requestAnimationFrame);
  const native = window.requestAnimationFrame, next = native.bind(window);
  let release;
  const held = new Promise(resolve => { release = resolve; });
  window.requestAnimationFrame = fn => next(() => held.then(() => next(fn)));
  const renderer = window.__live.stage.renderer, initial = renderer.info.render.frame;
  const resume = () => { window.requestAnimationFrame = native; release(); };
  try {
    await new Promise(next);
    const frame = renderer.info.render.frame, gl = renderer.getContext();
    const fence = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
    if (!fence) throw new Error('Could not fence stage draw');
    try {
      gl.flush();
      while (true) {
        await new Promise(next);
        const result = gl.clientWaitSync(fence, 0, 0);
        if (result === gl.WAIT_FAILED) throw new Error('Stage draw failed');
        if (result !== gl.TIMEOUT_EXPIRED) break;
      }
    } finally { gl.deleteSync(fence); }
    return () => { resume(); return [initial, frame, renderer.info.render.frame]; };
  } catch (error) { resume(); throw error; }
}"""


#: the shown texts matching a selector: text, colour, the opacity they are drawn at (theirs and their ancestors'),
#: size, weight, box (CSS px)
_LIVE_TEXTS_JS = """(sel) => {
  const out = [];
  document.querySelectorAll(sel).forEach(e => {
    const text = (e.textContent || '').trim(), cs = getComputedStyle(e), b = e.getBoundingClientRect();
    if (!text || cs.visibility === 'hidden' || cs.display === 'none' || b.width < 2 || b.height < 2) return;
    if (b.right <= 0 || b.bottom <= 0 || b.left >= innerWidth || b.top >= innerHeight) return;
    let op = 1;
    for (let p = e; p && p !== document.documentElement; p = p.parentElement) op *= +getComputedStyle(p).opacity;
    if (op < 0.05) return;
    out.push({sel: e.id ? '#' + e.id : e.className, text: text.slice(0, 48), color: cs.color, opacity: op,
      size: parseFloat(cs.fontSize), weight: +cs.fontWeight, box: {x0: b.left, y0: b.top, x1: b.right, y1: b.bottom}});
  });
  return out;
}"""

#: the Live page's texts that change while it runs: the command log's current rows (its four newest: the older ones
#: recede on purpose, the log's history), the panels' headers and figures, the stage's note and its caption, the
#: no-WebGL note
_LIVE_DYNAMIC_TEXTS = ("#cmdlog .lr:not(.old):nth-child(-n+4) > span, .dp-h span, .dp-h em, #rate-v b, #rate-n, "
                       "#nums .num b, #nums .num span, #note, #tag-k, #tag-v, #tag-n, #gl-note")


def _assert_texts_read(texts: list[dict], where: str, *, min_count: int = 1) -> None:
    """Every text reaches its contrast (4.5, 3 for large text) against what is drawn behind it."""
    assert len(texts) >= min_count, (where, texts)
    low = [(t["sel"], t["text"], t["color"], t["opacity"], t["back"], round(t["contrast"], 2)) for t in texts
           if t["contrast"] < t["needs"]]
    assert not low, (where, low)


def _median(values: list[float]) -> float:
    values = sorted(values)
    return values[len(values) // 2] if values else 0.0


def _assert_stage_theme(m: dict, theme: str, where: str) -> None:
    """The open stage as drawn: paper in the light theme, dark in the dark one."""
    st = m["stage"]
    assert st["n"] > 500, (where, st)
    if theme == "light":
        assert st["median"] >= 0.6 and st["dark"] <= 0.05, (where, st)
    else:
        assert st["median"] <= 0.05 and st["light"] <= 0.05, (where, st)


def _assert_on_path(b: dict, where: str) -> None:
    """A beam drawn alone reads on its own traced path (within 1 CSS px) in the Engine's wavelength colour (NIR/UV false
    colours included) at its hue within 15 degrees and at 3:1 or more against the stage: three in four of its points."""
    want = _hue(b["rgb"])
    good = [s for s in b["path"] if s["c"] >= 3.0 and _hue_gap(_hue(s["rgb"]), want) <= 15.0]
    assert len(good) >= 0.75 * len(b["path"]), (where, b["nm"], b["rgb"], want, len(good), len(b["path"]),
                                                 [(round(s["c"], 2), s["rgb"], _hue(s["rgb"])) for s in b["path"][:12]])


def _assert_centred(b: dict, where: str) -> None:
    """A beam drawn alone is centred on its traced path: across the path (the normal's side kept), its stroke's centre
    (_CENTRE_JS) is within 0.75 CSS px of the path at the median of its points. A ray's neighbours in the same beam pull
    single points either way; a stroke moved aside for display moves all of them to one side and fails."""
    off = [o for o in b["offsets"] if o is not None]
    assert off and len(off) >= 0.5 * len(b["offsets"]), (where, b["nm"], b["offsets"][:12])
    assert abs(_median(off)) <= 0.75, (where, b["nm"], round(_median(off), 2), [round(o, 2) for o in off[:16]])


def _assert_traced_light(m: dict, theme: str, where: str, *, min_points: int = 6) -> None:
    """Every traced beam reads in its own colour (_assert_on_path). A lone beam is checked along its path. Where beams
    share a bundle they are drawn on their own paths one over another, the lower ones with wider strokes (normal
    blending on paper, the cores covering on the dark stage), so each one's hue is looked for in the bundle's pixels:
    at least 1% of them (and 12 pixels) each; each_beam() then checks every beam on its own path."""
    assert m["beams"], (where, m)
    hues = [_hue(b["rgb"]) for b in m["beams"]]
    for b in m["beams"]:
        assert len(b["path"]) >= min_points, (where, b["nm"], len(b["path"]))
    if len(m["beams"]) == 1:
        _assert_on_path(m["beams"][0], where)
        return
    bundle = m["bundle"]
    strong = [(_hue(p[1:]), p) for p in bundle["pixels"] if p[0] >= 3.0]
    for b, want in zip(m["beams"], hues):
        own = [p for h, p in strong if _hue_gap(h, want) <= 15.0]
        assert len(own) >= max(12, 0.01 * bundle["n"]), (where, theme, b["nm"], b["rgb"], want, len(own), bundle["n"])


def _assert_hardware(m: dict, theme: str, where: str) -> None:
    """The bench's hardware (the rail's top face where it is drawn) stands out from the stage: 3:1 or more."""
    hw = m["hardware"]
    assert len(hw) >= 2, (where, hw)
    assert _median([h["c"] for h in hw]) >= 3.0, (where, theme, hw)


def _assert_live_dark(st: dict) -> None:
    """The dark theme is the page's original look, token for token."""
    assert (st["theme"], st["scheme"], st["canvas"]) == ("dark", "dark", "lighter"), st
    assert st["body"] == "rgb(2, 3, 6)" and st["ink"] == "rgb(216, 230, 242)", st
    assert "rgba(2, 4, 8, 0.7)" in st["top"], st
    assert "rgba(10, 17, 26, 0.74)" in st["deck"] and "rgba(4, 7, 12, 0.66)" in st["deck"], st
    assert st["deckText"] == "rgb(127, 147, 166)", st
    assert st["cardContent"] == "none", st   # the seats float on the stage
    assert st["seatName"] == "rgb(230, 240, 248)", st
    assert st["featLabel"] == "rgb(240, 247, 252)", st


def _assert_live_light(st: dict, texts: list[dict]) -> None:
    """Light instruments around a light stage, every key text at a contrast of 4.5 or more on what is behind it. The
    seats and the results float on the stage as in the dark theme (no panel behind either column), so their texts
    (``texts``: _StagePixels.texts / _frame_texts of _LIVE_SEAT_TEXTS) are read against the stage as drawn."""
    assert (st["theme"], st["scheme"], st["canvas"]) == ("light", "light", "source-over"), st
    (body,) = _colors(st["body"])
    assert _luminance(body) > 0.85, st   # the stage's backdrop: paper
    deck, top = _colors(st["deck"]), _colors(st["top"])
    assert deck and all(_luminance(c) > 0.85 for c in deck), st
    assert top and all(_luminance(c) > 0.85 for c in top), st
    # the seats float on the stage, and so do the results: neither column's ::before draws a panel
    assert st["cardContent"] == "none" and st["resultsCardContent"] == "none", st
    assert st["seatName"] and st["featLabel"] and st["tabOn"], st
    tab_bg = _colors(st["tabOn"]["bg"])
    assert tab_bg, st
    pairs = [("deck header", st["deckText"], deck), ("tab on air", st["tabOn"]["color"], tab_bg)]
    for name, fg, bgs in pairs:
        for bg in bgs:
            assert _contrast(fg, bg) >= 4.5, (name, fg, bg, _contrast(fg, bg))
    # the seat's name, the agent on it or its action's value (a seat's colour as text, deepened for the light stage),
    # the result's title and its seat, each read as drawn (its colour's alpha and the opacity it is drawn at) over the
    # stage around it
    for classes in (("seat-name",), ("seat-who", "v"), ("f-label",), ("f-seat",)):
        assert any(set(classes) & set(t["sel"].split()) for t in texts), (classes, texts)
    low = [(t["sel"], t["text"], t["color"], t["opacity"], t["back"], round(t["contrast"], 2)) for t in texts
           if t["contrast"] < 4.5]
    assert not low, low


#: what a theme switch must leave as it was on the Live page: the bench on the stage (the same object), the 3D stage's
#: compiled programs, the camera, the attempt on air, the selection mode, the held case, the running attempt
_LIVE_KEEP_JS = """() => {
  const L = window.__live, m = L.show.model, gl = L.stage.renderer.info.programs;
  if (m && !m.__keep) m.__keep = 1 + Math.random();
  const run = Object.keys(L.live.atts).filter(k => L.live.atts[k].status === 'running').sort();
  return {model: m ? m.__keep : null, owner: m ? m.owner : null, programs: gl.map(p => p.id).sort((a, b) => a - b),
    cam: L.stage.camera.position.toArray(), attempt: L.show.attempt, auto: L.selector.auto, running: run};
}"""


# the director's camera is at rest: no ease from another pose, no layout animation, and the framing has reached the
# fit of the current stage and safe rect (updateFit glides there exponentially after a resize or a panel's change)
_LIVE_CAMERA_AT_REST_JS = """() => {
  const d = window.__live && window.__live.director;
  if (!d || !d.fitCur || !d.fitGoal || d.from || d.layoutAnim || d.paused) return false;
  const c = d.fitCur, g = d.fitGoal, tol = 1e-4 * (g.D || 1);
  return c.eye.distanceTo(g.eye) <= tol && c.target.distanceTo(g.target) <= tol && Math.abs(c.D - g.D) <= tol
    && Math.abs(c.fov - g.fov) <= 1e-3;
}"""


def _assert_kept(before: dict, after: dict, where: str) -> None:
    """A theme switch went in place: the same bench object, no program compiled or dropped, the camera where it was
    (within a thousandth of its distance: the director may breathe), the same attempt, selection and running work."""
    for key in ("model", "owner", "programs", "attempt", "auto", "running"):
        assert after[key] == before[key], (where, key, before[key], after[key])
    dist = sum(c * c for c in before["cam"]) ** 0.5 or 1.0
    moved = sum((a - b) ** 2 for a, b in zip(after["cam"], before["cam"])) ** 0.5
    assert moved <= 1e-3 * dist, (where, before["cam"], after["cam"])


def test_live_page_theme_follows_the_system_keeps_a_choice_and_carries_it_to_the_classic_page(tmp_path):
    """#145: standalone, the Live page follows the system's light or dark scheme (live, while it watches), keeps a
    picked Light or Dark across a reload and on the linked classic page (the same stored choice), and System hands it
    back to the system. Dark is the page's original look; light puts light panels with readable text around a light
    stage: paper, the bench in grey, the traced light inked in its wavelength's hue (read from the rendered pixels).
    The switch is in place: the same bench, no shader compiled, the camera, the attempt on air, the selection and the
    running attempt as they were. Screenshots in English and Chinese, light and dark, with a real result on air."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _screenshot_dir(tmp_path)
    channel = tmp_path / "channel"
    _live_run(channel, _live_project(tmp_path / "w1" / "alpha.json", 0.001), tmp_path / "run-a1",
              case="alpha", case_title="Alpha lens", agent="agent-a")
    _live_run(channel, _live_project(tmp_path / "w2" / "beta.json", 0.002), tmp_path / "run-b1",
              case="beta", case_title="Beta relay", agent="agent-b")
    gamma = _LiveAttempt(channel, "gamma", _live_project(tmp_path / "w3" / "gamma.json", 0.003), title="Gamma",
                         agent="agent-c")
    _on_bench(channel, "alpha", "beta", "gamma")
    theme = "() => document.documentElement.getAttribute('data-os-optics-theme')"
    try:
        with _live_server(channel) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US",
                                              color_scheme="dark")
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
                    page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                    _wait_atts(page, "A['alpha/1'] && L.isCurrent(A['alpha/1']) && A['beta/1'] && A['gamma/1']")
                    for i in range(1, 9):
                        gamma.progress(i)
                    page.evaluate("() => window.__live.hold('alpha')")
                    page.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)

                    # the system is dark: the page follows it, as it always looked
                    st = page.evaluate(_LIVE_THEME_JS)
                    assert (st["sel"], st["selShown"], st["stored"], st["hostPrefs"]) == ("system", True, None, None), st
                    _assert_live_dark(st)
                    px = _StagePixels(ctx)
                    m = px.measure(page, shot=shots / "live-standalone-en-dark.png")
                    _assert_stage_theme(m, "dark", "standalone dark")
                    _assert_traced_light(m, "dark", "standalone dark", min_points=3)   # one ray, one segment
                    _assert_hardware(m, "dark", "standalone dark")
                    page.click("#langbtn")
                    page.wait_for_function("() => document.documentElement.lang === 'zh-CN'", timeout=5000)
                    page.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
                    page.screenshot(path=str(shots / "live-standalone-zh-dark.png"))

                    # the system turns light: so does the page, in place, and its canvases are drawn again in the
                    # light theme's colours (the spot plots and the activity lanes)
                    page.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
                    before = page.evaluate(_LIVE_CANVASES_JS)
                    kept = page.evaluate(_LIVE_KEEP_JS)
                    page.evaluate("() => { window.__marker = 1; }")
                    page.emulate_media(color_scheme="light")
                    page.wait_for_function(theme + " === 'light'", timeout=5000)
                    page.wait_for_function(f"b => {{ const c = ({_LIVE_CANVASES_JS})(); "
                                           "return c.spots !== b.spots && c.trace !== b.trace; }",
                                           arg=before, timeout=10000, polling=100)
                    page.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
                    st = page.evaluate(_LIVE_THEME_JS)
                    assert st["sel"] == "system" and st["stored"] is None, st
                    _assert_live_light(st, px.texts(page, _LIVE_SEAT_TEXTS))
                    assert page.evaluate("() => window.__marker") == 1
                    _assert_kept(kept, page.evaluate(_LIVE_KEEP_JS), "system dark -> light")
                    m = px.measure(page, shot=shots / "live-standalone-zh-light.png")
                    _assert_stage_theme(m, "light", "standalone light")
                    _assert_traced_light(m, "light", "standalone light", min_points=3)   # one ray, one segment
                    _assert_hardware(m, "light", "standalone light")
                    page.click("#langbtn")
                    page.wait_for_function("() => document.documentElement.lang === 'en'", timeout=5000)
                    page.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
                    page.screenshot(path=str(shots / "live-standalone-en-light.png"))

                    # a picked Dark wins over the light system and is kept across a reload
                    page.select_option("#themesel", "dark")
                    page.wait_for_function(theme + " === 'dark'", timeout=5000)
                    assert page.evaluate(_LIVE_THEME_JS)["stored"] == "dark"
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                    st = page.evaluate(_LIVE_THEME_JS)
                    assert (st["theme"], st["sel"], st["stored"]) == ("dark", "dark", "dark"), st

                    # a picked Light wins over a dark system, after a reload and on the classic (audit) page too
                    page.select_option("#themesel", "light")
                    page.wait_for_function(theme + " === 'light'", timeout=5000)
                    page.emulate_media(color_scheme="dark")
                    page.wait_for_timeout(300)
                    assert page.evaluate(theme) == "light"
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                    st = page.evaluate(_LIVE_THEME_JS)
                    assert (st["theme"], st["sel"], st["stored"], st["scheme"]) == ("light", "light", "light", "light"), st
                    audit = ctx.new_page()
                    audit.on("pageerror", lambda e: errors.append(str(e)))
                    audit.goto(server.url + "audit?stream=alpha/1", wait_until="domcontentloaded")
                    audit.wait_for_selector("#theme-select", state="attached", timeout=20000)
                    assert audit.evaluate(theme) == "light"
                    assert audit.input_value("#theme-select") == "light"
                    audit.close()

                    # System hands the theme back to the (dark) system
                    page.select_option("#themesel", "system")
                    page.wait_for_function(theme + " === 'dark'", timeout=5000)
                    st = page.evaluate(_LIVE_THEME_JS)
                    assert (st["sel"], st["stored"]) == ("system", "system"), st

                    # the page's keys (A: audit, F: full screen, Escape: back to AUTO, D: camera) belong to the theme
                    # control while it has focus: none of them leaves the page, goes full screen, resumes AUTO or
                    # turns the camera
                    navigations: list[str] = []
                    page.on("framenavigated", lambda f: navigations.append(f.url) if f == page.main_frame else None)
                    url = page.url
                    page.evaluate("() => { window.__marker = 2; }")
                    camera = page.evaluate("() => window.__live.camera()")
                    page.evaluate("() => window.__live.hold('alpha')")   # held again (the reloads went back to AUTO)
                    page.wait_for_function("() => window.__live.selector.auto === false", timeout=5000)
                    page.focus("#themesel")
                    for key in ("a", "f", "Escape", "d"):
                        page.keyboard.press(key)
                    assert page.evaluate("() => document.activeElement.id") == "themesel"
                    # the same keys still work off the control (keys are handled in order: once D off the control has
                    # turned the camera, the ones pressed in the control are behind it)
                    page.evaluate("() => document.activeElement.blur()")
                    page.keyboard.press("d")
                    page.wait_for_function("c => window.__live.camera() !== c", arg=camera, timeout=5000)
                    assert navigations == [] and page.url == url, navigations
                    assert page.evaluate("() => window.__marker") == 2
                    assert page.evaluate("() => document.fullscreenElement") is None
                    assert page.evaluate("() => window.__live.selector.auto") is False
                    ctx.close()
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        gamma.stop()


#: framed, per frame of the page: whether it waits for the host's first theme (data-host-pending) and whether the Live
#: page shows (until the wait ends; at most 600 frames)
_HOST_PENDING_LOG_JS = """(() => {
  if (window === window.top) return;
  const log = window.__pendingLog = [];
  const tick = () => {
    const root = document.documentElement, app = document.getElementById('live-app');
    if (app) log.push({pending: root.getAttribute('data-host-pending') === '1',
                       shown: getComputedStyle(app).visibility !== 'hidden'});
    if (log.length < 600 && (!app || root.hasAttribute('data-host-pending'))) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
})();"""


def test_live_page_embedded_follows_the_host_theme_and_never_stores_it(tmp_path):
    """#145: framed by the workbench (view --live --embed), the Live page takes the host's theme over the system's,
    applies a change in place, never stores it and hides its own appearance control. Until the host's first theme
    arrives (or prefs.js's short wait ends) the page is held, never shown in a theme the host may not have; then the
    stage follows the host's theme as drawn (paper or dark, the traced light and the bench legible: the frame's
    pixels). Screenshots, light and dark. The host shows it as the presentation (os-optics.layout): these are the
    presentation's tokens; the embedded default, the workspace, is checked in test_live_workspace_browser.py."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.viewer import embed, endpoint

    shots = _screenshot_dir(tmp_path)
    channel = tmp_path / "channel"
    _live_run(channel, _live_project(tmp_path / "w1" / "alpha.json", 0.001), tmp_path / "run-a1",
              case="alpha", case_title="Alpha lens", agent="agent-a")
    _on_bench(channel, "alpha")
    project = ROOT / "cases" / "three-group-zoom" / "project.json"
    instance_id, secret = endpoint.new_identity()
    config = embed.EmbedConfig(instance_id=instance_id, workspace="/ws", secret=secret, parent_origins=_LOOPBACK_PARENTS)
    with ViewerSession(resolve_target(project), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0, live_channel=channel,
                               embed=config) as server, \
                _workbench_pages(server.url + "?camera=wide", lambda port: f"http://localhost:{port}/sibling.html",
                                 frame=(1280, 800)) as port, \
                sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                ctx = browser.new_context(viewport={"width": 1300, "height": 820}, locale="en-US", color_scheme="dark")
                ctx.add_init_script(_HOST_PENDING_LOG_JS)
                px = _StagePixels(ctx)
                errors: list[str] = []
                # first a standalone choice on the Viewer's own origin: Light, stored by the page's control
                standalone = ctx.new_page()
                standalone.on("pageerror", lambda e: errors.append(str(e)))
                standalone.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
                standalone.wait_for_function(_LIVE_READY_JS, timeout=30000)
                standalone.select_option("#themesel", "light")
                standalone.wait_for_function("() => document.documentElement.getAttribute('data-os-optics-theme') "
                                             "=== 'light' "
                                             "&& localStorage.getItem('os-optics.viewer.theme') === 'light'",
                                             timeout=5000)
                standalone.close()
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/parent.html", wait_until="load")
                page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
                frame = _viewer_frame(page, server.url.rstrip("/"))
                assert frame is not None
                frame.wait_for_function(_LIVE_READY_JS, timeout=30000)
                frame.wait_for_function("() => window.__osOpticsEmbed && window.__osOpticsEmbed.instanceId()",
                                        timeout=10000)
                # framed, the page never offers its own control, and follows the (dark) system until the host speaks,
                # not the standalone choice stored on its origin
                st = frame.evaluate(_LIVE_THEME_JS)
                assert (st["theme"], st["selShown"], st["stored"]) == ("dark", False, "light"), st
                # held from its first frame while it waited (the host speaks below, after the wait), shown after it
                frame.wait_for_function("() => !document.documentElement.hasAttribute('data-host-pending')",
                                        timeout=10000)
                log = frame.evaluate("() => window.__pendingLog")
                assert log and log[0]["pending"] and not log[-1]["pending"], log
                assert not [e for e in log if e["pending"] and e["shown"]], log
                assert log[-1]["shown"], log
                page.evaluate("m => window.toViewer(m)", _challenge(_nonce(), instance_id))
                page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.ready')",
                                       timeout=READY_TIMEOUT_MS)
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.layout", "v": 1, "layout": "presentation"})
                frame.wait_for_function("() => document.documentElement.getAttribute('data-os-optics-layout') "
                                        "=== 'presentation'", timeout=5000)
                frame.wait_for_function("() => window.__live.live.atts['alpha/1'] "
                                        "&& window.__live.isCurrent(window.__live.live.atts['alpha/1'])", timeout=30000)
                frame.evaluate("() => window.__live.hold('alpha')")
                frame.wait_for_function("() => document.querySelector('#results .f-spots canvas')", timeout=20000)

                # the host's light wins over the dark system: applied, never stored, the control stays hidden
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "light"})
                frame.wait_for_function("() => document.documentElement.getAttribute('data-os-optics-theme') "
                                        "=== 'light'", timeout=5000)
                frame.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
                st = frame.evaluate(_LIVE_THEME_JS)
                assert (st["hostPrefs"], st["selShown"], st["stored"]) == ("1", False, "light"), st
                _assert_live_light(st, _frame_texts(px, frame, page.locator("#viewer"), _LIVE_SEAT_TEXTS))
                assert frame.evaluate("() => window.OSOPrefs.theme.hostValue()") == "light"
                m = px.measure(page, frame=frame, clip_to=page.locator("#viewer"),
                               shot=shots / "live-embedded-en-light.png")
                _assert_stage_theme(m, "light", "embedded light")
                _assert_traced_light(m, "light", "embedded light", min_points=3)
                _assert_hardware(m, "light", "embedded light")

                # and its dark, in place: the original look, and the stored standalone Light stays as it was
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "dark"})
                frame.wait_for_function("() => document.documentElement.getAttribute('data-os-optics-theme') "
                                        "=== 'dark'", timeout=5000)
                frame.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
                st = frame.evaluate(_LIVE_THEME_JS)
                assert (st["theme"], st["stored"]) == ("dark", "light"), st
                _assert_live_dark(st)
                m = px.measure(page, frame=frame, clip_to=page.locator("#viewer"),
                               shot=shots / "live-embedded-en-dark.png")
                _assert_stage_theme(m, "dark", "embedded dark")
                _assert_traced_light(m, "dark", "embedded dark", min_points=3)
                _assert_hardware(m, "dark", "embedded dark")
                # the system turning light does not move a host-decided theme
                page.emulate_media(color_scheme="light")
                page.wait_for_timeout(500)
                assert frame.evaluate("() => document.documentElement.getAttribute('data-os-optics-theme')") == "dark"
                # standalone again, the page opens in the user's own Light
                standalone = ctx.new_page()
                standalone.on("pageerror", lambda e: errors.append(str(e)))
                standalone.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
                standalone.wait_for_function(_LIVE_READY_JS, timeout=30000)
                st = standalone.evaluate(_LIVE_THEME_JS)
                assert (st["theme"], st["sel"], st["stored"]) == ("light", "light", "light"), st
                standalone.close()
                ctx.close()
                assert not errors, errors
            finally:
                browser.close()


#: real benches for the stage's pixels: a lens system traced at F, d and C (three wavelengths sharing one bundle), a
#: beam expander in the near infrared (780 nm: a false colour) and a light-sheet at 488 nm (a blue that needs its value
#: changed to read on both stages)
_REAL_BENCHES = ("achromatic-imaging", "beam-expander", "cylindrical-light-sheet")
#: a bench is on the stage, its traced light revealed, the spot plots in
_REVEALED_JS = """(c) => { const m = window.__live.show.model; return !!(m && m.owner === c && m.hasTraced()
  && m.state.traced > 0.98 && m.state.head >= 1 && m.state.spot > 0.95); }"""
#: the bench on the stage shows its schematic light only (an attempt still computing)
_SCHEMATIC_JS = """(c) => { const m = window.__live.show.model; return !!(m && m.owner === c && m.schematicLines
  && m.schematicLines.length && m.state.schem > 0.95); }"""


def test_live_stage_draws_real_benches_legibly_in_both_themes(tmp_path):
    """D1 (light = ink on paper, dark = the broadcast look, both legible): real benches on the Live stage, read from
    its rendered pixels in each theme. The stage is paper in light and dark in dark; every traced wavelength reads at
    3:1 or more in its own hue (the Engine's colour, the NIR false colour included), each of F, d and C findable in
    their shared bundle and, drawn alone, on its own traced path (no beam is moved aside to show it; their strokes
    nest, the longest wavelength widest and lowest); the bench's hardware stands at 3:1; the schematic light of an attempt still computing stays
    weaker than the traced light of the same system. Screenshots per bench and theme."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _screenshot_dir(tmp_path) / "live-stage"
    shots.mkdir(parents=True, exist_ok=True)
    channel = tmp_path / "channel"
    for name in _REAL_BENCHES:
        dst = tmp_path / "w" / name / "project.json"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "cases" / name / "project.json", dst)
        _live_run(channel, dst, tmp_path / f"run-{name}", case=name, case_title=name, agent="agent-a")
    sketch_project = tmp_path / "w" / "sketch" / "project.json"
    sketch_project.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "cases" / "achromatic-imaging" / "project.json", sketch_project)
    sketch = _LiveAttempt(channel, "sketch", sketch_project, title="Sketch", agent="agent-b",
                          wavelengths=(486.1327, 587.5618, 656.2725))
    _on_bench(channel, *_REAL_BENCHES, "sketch")
    try:
        with _live_server(channel) as server, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                for theme in ("light", "dark"):
                    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US",
                                              color_scheme=theme)
                    px = _StagePixels(ctx, hold_frame=True)
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
                    page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                    _wait_atts(page, " && ".join(f"A['{c}/1'] && L.isCurrent(A['{c}/1'])" for c in _REAL_BENCHES)
                               + " && A['sketch/1']")
                    traced: dict[str, dict] = {}
                    for name in _REAL_BENCHES:
                        page.evaluate("c => window.__live.hold(c)", name)
                        page.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=60000, polling=100)
                        page.wait_for_function(_REVEALED_JS, arg=name, timeout=60000, polling=100)
                        m = px.measure(page, shot=shots / f"{name}-{theme}.png")
                        where = f"{name} {theme}"
                        _assert_stage_theme(m, theme, where)
                        _assert_traced_light(m, theme, where)
                        _assert_hardware(m, theme, where)
                        if theme == "dark" and name == "beam-expander":
                            # The NIR beam crosses two lenses. Overlapping pupil rays can clip one colour
                            # channel as the glow changes. Each frame must meet the same hue and contrast limits.
                            for sample in range(2):
                                later = px.measure(page)
                                _assert_traced_light(later, theme, f"{where} follow-up {sample + 1}")
                        alone = px.each_beam(page, shots=shots / f"{name}-{theme}.png")
                        for b in alone:
                            _assert_on_path(b, f"{where} {round(b['nm'])} nm alone")
                            _assert_centred(b, f"{where} {round(b['nm'])} nm alone")
                        if len(alone) > 1:   # nested strokes: the longest wavelength widest, the top one as drawn alone
                            by_nm = sorted(alone, key=lambda b: -b["nm"])
                            assert [b["nest"] for b in by_nm] == sorted((b["nest"] for b in alone), reverse=True), by_nm
                            assert len({b["nest"] for b in alone}) == len(alone), by_nm
                        # Check the slow-GPU floor irrespective of the runner's frame rate. Resampling
                        # can erase a wavelength or lift the floor's shadow over a narrow rail.
                        previous = page.evaluate("() => window.__live.stage.quality")
                        for quality in ((0.8, 0.55) if len(alone) > 1 else (0.55,)):
                            page.evaluate("q => window.__live.stage.setQuality(q)", quality)
                            reduced = px.measure(page)
                            _assert_traced_light(reduced, theme, f"{where} at {quality}")
                            _assert_hardware(reduced, theme, f"{where} at {quality}")
                        page.evaluate("q => window.__live.stage.setQuality(q)", previous)
                        traced[name] = m
                    nms = sorted(round(b["nm"]) for b in traced["achromatic-imaging"]["beams"])
                    assert nms == [486, 588, 656], nms
                    page.evaluate("() => window.__live.hold('sketch')")
                    page.wait_for_function(_SCHEMATIC_JS, arg="sketch", timeout=60000, polling=100)
                    m = px.measure(page, shot=shots / f"sketch-{theme}.png")
                    _assert_stage_theme(m, theme, f"sketch {theme}")
                    schematic = _median([p["c"] for p in m["schematic"]])
                    observed = _median([p["c"] for b in traced["achromatic-imaging"]["beams"] for p in b["near"]])
                    assert len(m["schematic"]) >= 6 and schematic > 1.5, (theme, m["schematic"])
                    assert observed >= 1.5 * schematic, (theme, observed, schematic)
                    ctx.close()
                    assert not errors, errors
            finally:
                browser.close()
    finally:
        sketch.stop()


def test_live_stage_without_webgl_takes_the_theme_and_says_why_it_is_empty(tmp_path):
    """A browser without WebGL: the Live page still runs; the empty stage takes the theme (paper in light, dark in
    dark: its pixels) and its note says why, readable at 4.5:1 in English and Chinese."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _screenshot_dir(tmp_path) / "live-stage"
    shots.mkdir(parents=True, exist_ok=True)
    channel = tmp_path / "channel"
    _live_run(channel, _live_project(tmp_path / "w1" / "alpha.json", 0.001), tmp_path / "run-a1",
              case="alpha", case_title="Alpha lens", agent="agent-a")
    with _live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True,
                                             args=["--disable-webgl", "--disable-webgl2", "--disable-3d-apis"])
        try:
            ctx = browser.new_context(viewport={"width": 1366, "height": 820}, locale="en-US")
            px = _StagePixels(ctx)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
            page.wait_for_function("() => window.__live && window.__live.stage.noGL "
                                   "&& !document.getElementById('gl-note').hidden", timeout=30000)
            _wait_atts(page, "A['alpha/1'] && L.isCurrent(A['alpha/1'])")
            for lang, theme in _COMPACT_SHOT_COMBOS:
                page.evaluate("([l, t]) => { window.OSOPrefs.locale.set(l); window.OSOPrefs.theme.set(t); }",
                              [lang, theme])
                page.wait_for_function("([l, t]) => document.documentElement.lang === l && document"
                                       ".documentElement.getAttribute('data-os-optics-theme') === t",
                                       arg=[lang, theme], timeout=5000)
                page.evaluate(_TWO_FRAMES_JS)
                where = f"no WebGL {lang} {theme}"
                m = px.measure(page, beams=False, shot=shots / f"no-webgl-{lang.split('-')[0]}-{theme}.png")
                _assert_stage_theme(m, theme, where)
                notes = px.texts(page, "#gl-note")
                _assert_texts_read(notes, where)
                assert ("WebGL" in notes[0]["text"]), notes
            ctx.close()
            assert not errors, errors
        finally:
            browser.close()


#: (device scale factor, CSS zoom, theme): the ordinary run has each scaling and each theme once
_SCALING_STATES = _sweep(
    ((2, None, "light"), (1, "1.25", "dark")),
    tuple((scale, zoom, theme) for scale, zoom in ((2, None), (1, "1.25")) for theme in ("light", "dark")))


def test_live_stage_theme_holds_at_device_scale_and_css_zoom(tmp_path):
    """The theme as drawn at a device scale factor of 2 and under CSS zoom on the page (125 %). This is Chromium's
    simulation of a high-density display and of a zoomed page, not a test on native displays or OS scaling: the stage
    is paper in light and dark in dark, the traced light and the bench stand at 3:1, the dynamic texts at 4.5:1."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    shots = _screenshot_dir(tmp_path) / "live-stage"
    shots.mkdir(parents=True, exist_ok=True)
    channel = tmp_path / "channel"
    _live_run(channel, _live_project(tmp_path / "w1" / "alpha.json", 0.001), tmp_path / "run-a1",
              case="alpha", case_title="Alpha lens", agent="agent-a")
    _on_bench(channel, "alpha")
    with _live_server(channel) as server, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
        try:
            for scale, zoom, theme in _SCALING_STATES:
                ctx = browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US",
                                          color_scheme=theme, device_scale_factor=scale)
                px = _StagePixels(ctx)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
                page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                _wait_atts(page, "A['alpha/1'] && L.isCurrent(A['alpha/1'])")
                if zoom:
                    page.evaluate("z => { document.documentElement.style.zoom = z; "
                                  "window.dispatchEvent(new Event('resize')); }", zoom)
                page.evaluate("() => window.__live.hold('alpha')")
                page.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
                page.wait_for_function(_REVEALED_JS, arg="alpha", timeout=30000, polling=100)
                where = f"scale {scale} zoom {zoom} {theme}"
                m = px.measure(page, shot=shots / f"alpha-x{scale}-zoom{zoom or 1}-{theme}.png")
                _assert_stage_theme(m, theme, where)
                _assert_traced_light(m, theme, where, min_points=3)
                _assert_hardware(m, theme, where)
                _assert_texts_read(px.texts(page, _LIVE_DYNAMIC_TEXTS), where, min_count=6)
                ctx.close()
                assert not errors, errors
        finally:
            browser.close()


# ---------------------------------------------------------------------------------------------------------------------
# The standalone page's appearance and language at every width: the full controls where they fit, else the compact
# settings menu (#prefsbtn, #prefsmenu); never either while a host decides.

_PREFS_WIDTHS = (375, 640, 768, 900, 1024, 1366, 1920)


def _prefs_height(width: int) -> int:
    return 760 if width < 600 else 820


#: where the Live page offers its appearance and language now (the full controls or the gear: each one's box and
#: whether it is the element at its own centre), and the boxes of everything around it that it must not cover
_LIVE_PREFS_LAYOUT_JS = """() => {
  const vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
  const shown = e => !!e && !e.hidden && e.getClientRects().length > 0 && getComputedStyle(e).display !== 'none'
    && getComputedStyle(e).visibility !== 'hidden';
  const box = e => { const r = e.getBoundingClientRect(); return {x: r.left, y: r.top, w: r.width, h: r.height}; };
  const hit = e => { const r = e.getBoundingClientRect();
    const t = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!t && e.contains(t); };
  const ctl = id => { const e = document.getElementById(id); return shown(e) ? {box: box(e), hit: hit(e)} : null; };
  const others = {};
  for (const [name, sel] of [['tree', '#treebtn'], ['auto', '#auto'], ['camdir', '#camdir'], ['hold', '#holdview'],
      ['onair', '#onair'],
      ['earlier', '#earlier'], ['brand', '#brand'], ['tabs', '#tabs'], ['note', '#note'], ['seats', '#seats'],
      ['results', '#results'], ['deck', '#status'], ['tag', '#tag'], ['dtree', '#dtree']]) {
    const e = document.querySelector(sel);
    if (shown(e) && e.getBoundingClientRect().width > 0 && (name !== 'note' || e.textContent)) others[name] = box(e);
  }
  const menu = document.getElementById('prefsmenu');
  return {vw, vh, lang: ctl('langbtn'), theme: ctl('themesel'), gear: ctl('prefsbtn'), others,
          menu: shown(menu) ? box(menu) : null, host: document.documentElement.getAttribute('data-host-prefs')};
}"""

#: the classic page's appearance select and language buttons, and the top-bar parts around them
_CLASSIC_PREFS_LAYOUT_JS = """() => {
  const vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
  const shown = e => !!e && e.getClientRects().length > 0 && getComputedStyle(e).display !== 'none'
    && getComputedStyle(e).visibility !== 'hidden';
  const box = e => { const r = e.getBoundingClientRect(); return {x: r.left, y: r.top, w: r.width, h: r.height}; };
  const hit = e => { const r = e.getBoundingClientRect();
    const t = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!t && e.contains(t); };
  const ctl = sel => { const e = document.querySelector(sel); return shown(e) ? {box: box(e), hit: hit(e)} : null; };
  const others = {};
  for (const [name, sel] of [['title', '#app-title'], ['pills', '.status-pills'], ['source', '#source-path']]) {
    const e = document.querySelector(sel);
    if (shown(e) && e.getBoundingClientRect().width > 0) others[name] = box(e);
  }
  return {vw, vh, theme: ctl('#theme-select'), en: ctl('#btn-lang-en'), zh: ctl('#btn-lang-zh'), others};
}"""


def _overlap(a: dict, b: dict) -> bool:
    """Two boxes share more than a hairline."""
    return (a["x"] < b["x"] + b["w"] - 0.5 and b["x"] < a["x"] + a["w"] - 0.5
            and a["y"] < b["y"] + b["h"] - 0.5 and b["y"] < a["y"] + a["h"] - 0.5)


def _inside(a: dict, vw: float, vh: float) -> bool:
    return a["x"] >= -0.5 and a["y"] >= -0.5 and a["x"] + a["w"] <= vw + 0.5 and a["y"] + a["h"] <= vh + 0.5


def _assert_live_prefs_reachable(st: dict, width: int) -> None:
    """At 900 px or less the gear, else the language button and the appearance select: shown, inside the window, the
    element at their own centre, and clear of every other control, status mark and panel; the TREE button, AUTO, the
    hold control and the on-air mark stay inside the window too."""
    where = f"Live page at {width} px: {st}"
    if width <= 900:
        assert st["gear"] and st["lang"] is None and st["theme"] is None, where
        controls = {"gear": st["gear"]}
    else:
        assert st["lang"] and st["theme"] and st["gear"] is None, where
        controls = {"lang": st["lang"], "theme": st["theme"]}
    for name in ("tree", "auto", "hold", "onair"):
        assert name in st["others"] and _inside(st["others"][name], st["vw"], st["vh"]), (name, where)
    names = list(controls)
    for name, c in controls.items():
        assert c["hit"] and _inside(c["box"], st["vw"], st["vh"]), (name, where)
        for other, b in st["others"].items():
            assert not _overlap(c["box"], b), (name, other, where)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            assert not _overlap(controls[a]["box"], controls[b]["box"]), (a, b, where)


def _tree_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "ws"
    shutil.copytree(ROOT / "docs" / "design-tree" / "fixture", workspace)
    return workspace


def test_live_and_classic_pages_offer_language_and_appearance_at_every_width(tmp_path):
    """v1.0 UX: standalone, the Live page offers a way to change its language and appearance at 375, 640, 768, 900,
    1024, 1366 and 1920 px: the full controls above 900 px, the gear of the compact settings menu at 900 px or less;
    either is inside the window, clickable (the element at its centre) and covers neither the TREE button, AUTO, the
    camera control, the on-air mark, the brand corner, the tabs, the seats, the results, the deck nor the stage note,
    and the menu it opens fits the window. The classic page's appearance select and both language buttons are on
    screen at every width too. Once a host decides (data-host-prefs), neither form is offered, narrow or wide."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    channel = tmp_path / "channel"
    _live_run(channel, _live_project(tmp_path / "w1" / "alpha.json", 0.001), tmp_path / "run-a1",
              case="alpha", case_title="Alpha lens", agent="agent-a")
    with _live_server(channel, tree=_tree_workspace(tmp_path)) as server:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                ctx = browser.new_context(viewport={"width": 1366, "height": 820}, locale="en-US")
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
                page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                page.wait_for_function("() => window.OSOpticsTree && window.OSOpticsTree.state().enabled "
                                       "&& !document.getElementById('treebtn').hidden", timeout=20000)
                _wait_atts(page, "A['alpha/1'] && L.isCurrent(A['alpha/1'])")
                page.evaluate("() => window.__live.hold('alpha')")
                for width in _PREFS_WIDTHS:
                    page.set_viewport_size({"width": width, "height": _prefs_height(width)})
                    page.evaluate(_TWO_FRAMES_JS)
                    page.wait_for_timeout(150)
                    st = page.evaluate(_LIVE_PREFS_LAYOUT_JS)
                    _assert_live_prefs_reachable(st, width)
                    if width <= 900:
                        page.click("#prefsbtn")
                        page.wait_for_function("() => !document.getElementById('prefsmenu').hidden", timeout=5000)
                        st = page.evaluate(_LIVE_PREFS_LAYOUT_JS)
                        assert st["menu"] and _inside(st["menu"], st["vw"], st["vh"]), (width, st)
                        assert page.get_attribute("#prefsbtn", "aria-expanded") == "true"
                        assert page.locator("#prefsmenu [role=menuitemradio]").count() == 5
                        page.keyboard.press("Escape")
                        page.wait_for_function("() => document.getElementById('prefsmenu').hidden", timeout=5000)

                # the classic page: its appearance select and language buttons are on screen at every width
                audit = ctx.new_page()
                audit.on("pageerror", lambda e: errors.append(str(e)))
                audit.goto(server.url + "audit?stream=alpha/1", wait_until="domcontentloaded")
                audit.wait_for_selector("#theme-select", state="attached", timeout=20000)
                for width in _PREFS_WIDTHS:
                    audit.set_viewport_size({"width": width, "height": _prefs_height(width)})
                    audit.evaluate(_TWO_FRAMES_JS)
                    st = audit.evaluate(_CLASSIC_PREFS_LAYOUT_JS)
                    controls = {k: st[k] for k in ("theme", "en", "zh")}
                    for name, c in controls.items():
                        assert c and c["hit"] and _inside(c["box"], st["vw"], st["vh"]), (width, name, st)
                        for other, b in st["others"].items():
                            assert not _overlap(c["box"], b), (width, name, other, st)
                    assert not _overlap(st["theme"]["box"], st["en"]["box"]), (width, st)
                    assert not _overlap(st["theme"]["box"], st["zh"]["box"]), (width, st)
                audit.close()

                # a host decides (as the workbench's bridge does): neither form is offered, narrow or wide
                page.evaluate("() => window.OSOPrefs.theme.host('dark')")
                assert page.evaluate("() => document.documentElement.getAttribute('data-host-prefs')") == "1"
                for width in (375, 768, 1366):
                    page.set_viewport_size({"width": width, "height": _prefs_height(width)})
                    page.evaluate(_TWO_FRAMES_JS)
                    st = page.evaluate(_LIVE_PREFS_LAYOUT_JS)
                    assert (st["gear"], st["lang"], st["theme"], st["menu"]) == (None, None, None, None), (width, st)
                ctx.close()
                assert not errors, errors
            finally:
                browser.close()


#: the state a preference switch must leave alone, and the menu's own
_LIVE_PREFS_STATE_JS = """() => {
  const L = window.__live, m = document.getElementById('prefsmenu'), b = document.getElementById('prefsbtn');
  const a = document.activeElement;
  return {
    marker: window.__marker || null, caseKey: L.show.caseKey, auto: L.selector.auto, camera: L.camera(),
    selected: window.OSOpticsTree ? window.OSOpticsTree.state().selected : null,
    running: !!(L.live.atts['gamma/1'] && L.isRunning(L.live.atts['gamma/1'])),
    lang: document.documentElement.lang, theme: document.documentElement.getAttribute('data-os-optics-theme'),
    storedTheme: localStorage.getItem('os-optics.viewer.theme'),
    storedLocale: localStorage.getItem('os-optics.viewer.locale'),
    open: !m.hidden, expanded: b.getAttribute('aria-expanded'), title: b.title, label: b.getAttribute('aria-label'),
    focus: a ? (a.id || (a.getAttribute('data-pref') ? a.getAttribute('data-pref') + ':' + a.getAttribute('data-value')
      : a.tagName)) : null,
    checked: [...m.querySelectorAll('[aria-checked=true]')].map(e => e.getAttribute('data-value')),
    heads: [...m.querySelectorAll('.pm-h')].map(e => e.textContent),
    items: [...m.querySelectorAll('[role=menuitemradio]')].map(e => e.textContent),
    stage: getComputedStyle(document.body).backgroundColor,
  };
}"""


def test_live_compact_settings_menu_switches_in_place_persists_and_closes_with_escape(tmp_path):
    """v1.0 UX: at 375 px the gear opens the compact settings menu from the keyboard (Enter: the first item; arrows
    move; Enter chooses and the menu stays open). Choosing Dark and 简体中文 applies both in place (no reload: a window
    marker survives; the case on air, the selection mode, the camera, the selected design-tree node and the running
    attempt stay; the same bench and no shader compiled), stores them, relabels the menu and the gear's tooltip in
    Chinese, and turns the 3D stage from paper to dark (its pixels); the page's D shortcut belongs to the menu while it has focus. Escape closes the menu and returns focus to the gear; a
    press outside closes it. Both choices hold after a reload and on the classic page."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    index = json.loads((ROOT / "docs" / "design-tree" / "fixture-index.json").read_text(encoding="utf-8"))
    m02 = index["nodes"]["m02"]["node_id"]
    channel = tmp_path / "channel"
    _live_run(channel, _live_project(tmp_path / "w1" / "alpha.json", 0.001), tmp_path / "run-a1",
              case="alpha", case_title="Alpha lens", agent="agent-a")
    gamma = _LiveAttempt(channel, "gamma", _live_project(tmp_path / "w3" / "gamma.json", 0.003), title="Gamma",
                         agent="agent-c")
    try:
        with _live_server(channel, tree=_tree_workspace(tmp_path)) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    ctx = browser.new_context(viewport={"width": 375, "height": 760}, locale="en-US",
                                              color_scheme="light")
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
                    page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                    page.wait_for_function("() => window.OSOpticsTree && window.OSOpticsTree.state().nodes === 20",
                                           timeout=20000)
                    _wait_atts(page, "A['alpha/1'] && L.isCurrent(A['alpha/1']) && A['gamma/1']")
                    gamma.progress(3)
                    page.evaluate("() => window.__live.hold('alpha')")
                    page.evaluate("id => { window.OSOpticsTree.select(id); window.OSOpticsTree.close(); }", m02)
                    page.wait_for_function("id => window.OSOpticsTree.state().selected === id", arg=m02, timeout=5000)
                    # The case is selected before its scene loads. The home bench can already have a resting
                    # camera, so wait for the selected attempt's own model before sampling the stage and its pose.
                    page.wait_for_function("() => window.__live.show.model?.attemptKey === 'alpha/1'", timeout=30000)
                    page.evaluate("() => { window.__marker = 7; }")
                    before = page.evaluate(_LIVE_PREFS_STATE_JS)
                    assert (before["lang"], before["theme"], before["storedTheme"], before["storedLocale"]) == (
                        "en", "light", None, None), before
                    assert before["running"] and before["caseKey"] == "alpha" and before["selected"] == m02, before
                    assert (before["title"], before["label"]) == ("Settings: appearance and language",) * 2, before
                    assert _luminance(_colors(before["stage"])[0]) > 0.85, before   # the stage's backdrop: paper
                    px = _StagePixels(ctx)
                    _assert_stage_theme(px.measure(page, beams=False), "light", "375 light")
                    # the camera has come to rest (closing the design tree moved the stage's safe rect: the framing
                    # glides there for seconds on a slow runner) before it is compared across the switch
                    page.wait_for_function(_LIVE_CAMERA_AT_REST_JS, timeout=30000, polling=100)
                    kept = page.evaluate(_LIVE_KEEP_JS)

                    # from the keyboard: Enter opens on the first item (System, checked)
                    page.focus("#prefsbtn")
                    page.keyboard.press("Enter")
                    page.wait_for_function("() => !document.getElementById('prefsmenu').hidden", timeout=5000)
                    st = page.evaluate(_LIVE_PREFS_STATE_JS)
                    assert (st["expanded"], st["focus"], st["checked"]) == ("true", "theme:system", ["system", "en"]), st
                    assert st["heads"] == ["Appearance", "Language"], st
                    assert st["items"] == ["System", "Light", "Dark", "English", "简体中文"], st
                    page.keyboard.press("ArrowUp")   # wraps to the last item
                    assert page.evaluate(_LIVE_PREFS_STATE_JS)["focus"] == "locale:zh-CN"
                    page.keyboard.press("Home")
                    page.keyboard.press("ArrowDown")
                    page.keyboard.press("ArrowDown")
                    assert page.evaluate(_LIVE_PREFS_STATE_JS)["focus"] == "theme:dark"
                    page.keyboard.press("Enter")
                    page.wait_for_function("() => document.documentElement.getAttribute('data-os-optics-theme') "
                                           "=== 'dark'", timeout=5000)
                    page.keyboard.press("d")   # the camera shortcut belongs to the menu while it has focus
                    page.keyboard.press("End")
                    page.keyboard.press("Enter")
                    page.wait_for_function("() => document.documentElement.lang === 'zh-CN'", timeout=5000)
                    st = page.evaluate(_LIVE_PREFS_STATE_JS)
                    assert (st["open"], st["focus"], st["checked"]) == (True, "locale:zh-CN", ["dark", "zh-CN"]), st
                    assert (st["storedTheme"], st["storedLocale"]) == ("dark", "zh-CN"), st
                    assert st["heads"] == ["外观", "语言"], st
                    assert st["items"] == ["跟随系统", "浅色", "深色", "English", "简体中文"], st
                    assert (st["title"], st["label"]) == ("设置：外观与语言",) * 2, st
                    # in place: nothing reloaded or moved
                    assert st["marker"] == 7 and st["stage"] == "rgb(2, 3, 6)", st
                    for key in ("caseKey", "auto", "camera", "selected", "running"):
                        assert st[key] == before[key], (key, st, before)
                    _assert_kept(kept, page.evaluate(_LIVE_KEEP_JS), "menu light -> dark")
                    _assert_stage_theme(px.measure(page, beams=False), "dark", "375 dark")

                    # Escape closes it and gives the focus back to the gear
                    page.keyboard.press("Escape")
                    page.wait_for_function("() => document.getElementById('prefsmenu').hidden", timeout=5000)
                    st = page.evaluate(_LIVE_PREFS_STATE_JS)
                    assert (st["open"], st["expanded"], st["focus"]) == (False, "false", "prefsbtn"), st
                    assert st["auto"] == before["auto"], st   # that Escape was the menu's, not the page's (AUTO)
                    # a press outside closes it
                    page.click("#prefsbtn")
                    page.wait_for_function("() => !document.getElementById('prefsmenu').hidden", timeout=5000)
                    page.mouse.click(187, 330)   # the stage, between the seats and the results
                    page.wait_for_function("() => document.getElementById('prefsmenu').hidden", timeout=5000)
                    assert page.get_attribute("#prefsbtn", "aria-expanded") == "false"

                    # kept: after a reload and on the classic page
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                    st = page.evaluate(_LIVE_PREFS_STATE_JS)
                    assert (st["lang"], st["theme"], st["marker"]) == ("zh-CN", "dark", None), st
                    assert page.is_visible("#prefsbtn")
                    audit = ctx.new_page()
                    audit.on("pageerror", lambda e: errors.append(str(e)))
                    audit.goto(server.url + "audit?stream=alpha/1", wait_until="domcontentloaded")
                    audit.wait_for_selector("#theme-select", state="attached", timeout=20000)
                    audit.wait_for_function("() => document.documentElement.lang === 'zh-CN' "
                                            "&& document.documentElement.getAttribute('data-os-optics-theme') === 'dark' "
                                            "&& document.getElementById('theme-select').value === 'dark' "
                                            "&& document.getElementById('btn-lang-zh').getAttribute('aria-pressed') "
                                            "=== 'true'", timeout=10000)
                    audit.close()
                    ctx.close()
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        gamma.stop()


def test_live_page_embedded_offers_no_standalone_preference_controls_at_any_width(tmp_path):
    """Framed by the workbench (view --live --embed), the Live page offers neither its full preference controls nor
    the compact settings menu, narrow or wide, before and after the host sends its theme and language, and it follows
    the host's language in place."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.viewer import embed, endpoint

    channel = tmp_path / "channel"
    channel.mkdir()
    project = ROOT / "cases" / "three-group-zoom" / "project.json"
    instance_id, secret = endpoint.new_identity()
    config = embed.EmbedConfig(instance_id=instance_id, workspace="/ws", secret=secret, parent_origins=_LOOPBACK_PARENTS)
    with ViewerSession(resolve_target(project), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0, live_channel=channel,
                               embed=config) as server, \
                _workbench_pages(server.url + "?camera=wide", lambda port: f"http://localhost:{port}/sibling.html",
                                 frame=(375, 700)) as port, \
                sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page = browser.new_page(viewport={"width": 1500, "height": 900}, locale="en-US")
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/parent.html", wait_until="load")
                page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
                frame = _viewer_frame(page, server.url.rstrip("/"))
                assert frame is not None
                frame.wait_for_function(_LIVE_READY_JS, timeout=30000)

                def check(where: str) -> None:
                    for width in (375, 768, 1366):
                        page.evaluate("w => { document.getElementById('viewer').style.width = w + 'px'; }", width)
                        frame.wait_for_function("w => window.innerWidth === w", arg=width,
                                                timeout=5000)
                        frame.evaluate(_TWO_FRAMES_JS)
                        st = frame.evaluate(_LIVE_PREFS_LAYOUT_JS)
                        assert (st["gear"], st["lang"], st["theme"], st["menu"]) == (None, None, None, None), (
                            where, width, st)

                check("before the host speaks")
                page.evaluate("m => window.toViewer(m)", _challenge(_nonce(), instance_id))
                page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.ready')",
                                       timeout=READY_TIMEOUT_MS)
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "light"})
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "zh-CN"})
                frame.wait_for_function("() => document.documentElement.lang === 'zh-CN' "
                                        "&& document.documentElement.getAttribute('data-os-optics-theme') === 'light' "
                                        "&& document.documentElement.getAttribute('data-host-prefs') === '1'",
                                        timeout=5000)
                check("after the host's theme and language")
                assert frame.evaluate("() => localStorage.getItem('os-optics.viewer.locale')") is None
                assert not errors, errors
            finally:
                browser.close()


#: the compact and the wide Live page, in English and Chinese, light and dark (review screenshots)
_COMPACT_SHOT_COMBOS = (("en", "light"), ("en", "dark"), ("zh-CN", "light"), ("zh-CN", "dark"))
#: (width, language, theme): the ordinary run has each width and each pair of language and theme once. 375 px in English
#: and light stays (a command-log name read at 4.11:1 there), and both end in Chinese and dark (the menu's picture)
_PREFS_SHOT_STATES = _sweep(
    ((375, "en", "light"), (768, "en", "dark"), (1366, "zh-CN", "light"), (1920, "zh-CN", "dark")),
    tuple((width, lang, theme) for width in (375, 768, 1366, 1920) for lang, theme in _COMPACT_SHOT_COMBOS))


def test_live_page_preference_controls_screenshots_narrow_and_wide(tmp_path):
    """Review screenshots of the Live page from 375 px (the compact settings menu, and once with it open) to 1920 px
    (the full controls), in English and Chinese, light and dark (``_PREFS_SHOT_STATES``), with a result on air, an
    attempt running and the design tree on (OS_OPTICS_KIT_SCREENSHOT_DIR/compact-prefs/live-<width>-<lang>-<theme>.png).
    At each one the theme reaches the stage as drawn (paper in light, dark in dark: its pixels) and the texts that
    change as it runs (the command log's rows, the panels' figures, the stage's note) read at 4.5:1 (3:1 large) against
    what is drawn behind them."""
    browser_path = _live_browser_path()
    from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright

    shots = _screenshot_dir(tmp_path) / "compact-prefs"
    shots.mkdir(parents=True, exist_ok=True)
    channel = tmp_path / "channel"
    _live_run(channel, _live_project(tmp_path / "w1" / "alpha.json", 0.001), tmp_path / "run-a1",
              case="alpha", case_title="Alpha lens", agent="agent-a")
    _live_run(channel, _live_project(tmp_path / "w2" / "beta.json", 0.002), tmp_path / "run-b1",
              case="beta", case_title="Beta relay", agent="agent-b")
    gamma = _LiveAttempt(channel, "gamma", _live_project(tmp_path / "w3" / "gamma.json", 0.003), title="Gamma",
                         agent="agent-c")
    try:
        with _live_server(channel, tree=_tree_workspace(tmp_path)) as server:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
                try:
                    ctx = browser.new_context(viewport={"width": 1366, "height": 820}, locale="en-US")
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(server.url + "?camera=wide", wait_until="domcontentloaded")
                    page.wait_for_function(_LIVE_READY_JS, timeout=30000)
                    _wait_atts(page, "A['alpha/1'] && L.isCurrent(A['alpha/1']) && A['beta/1'] && A['gamma/1']")
                    page.wait_for_function("() => window.OSOpticsTree && window.OSOpticsTree.state().enabled "
                                           "&& !document.getElementById('treebtn').hidden", timeout=20000)
                    for i in range(1, 6):
                        gamma.progress(i)
                    page.evaluate("() => window.__live.hold('alpha')")

                    def settle() -> None:
                        page.evaluate(_TWO_FRAMES_JS)
                        try:
                            page.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=15000, polling=100)
                        except PlaywrightTimeout:
                            page.wait_for_timeout(800)   # a review picture: taken as it stands

                    px = _StagePixels(ctx)
                    for width, lang, theme in _PREFS_SHOT_STATES:
                        page.set_viewport_size({"width": width, "height": _prefs_height(width)})
                        page.evaluate("([l, t]) => { window.OSOPrefs.locale.set(l); window.OSOPrefs.theme.set(t); }",
                                      [lang, theme])
                        page.wait_for_function("([l, t]) => document.documentElement.lang === l && document"
                                               ".documentElement.getAttribute('data-os-optics-theme') === t",
                                               arg=[lang, theme], timeout=5000)
                        settle()
                        st = page.evaluate(_LIVE_PREFS_LAYOUT_JS)
                        _assert_live_prefs_reachable(st, width)
                        where = f"{width} {lang} {theme}"
                        m = px.measure(page, beams=False,
                                       shot=shots / f"live-{width}-{lang.split('-')[0]}-{theme}.png")
                        _assert_stage_theme(m, theme, where)
                        _assert_texts_read(px.texts(page, _LIVE_DYNAMIC_TEXTS), where, min_count=8)
                    # the compact menu open (Chinese, dark)
                    page.set_viewport_size({"width": 375, "height": _prefs_height(375)})
                    settle()
                    page.click("#prefsbtn")
                    page.wait_for_function("() => !document.getElementById('prefsmenu').hidden", timeout=5000)
                    page.evaluate(_TWO_FRAMES_JS)
                    page.screenshot(path=str(shots / "live-375-zh-dark-menu.png"))
                    page.keyboard.press("Escape")
                    ctx.close()
                    assert not errors, errors
                finally:
                    browser.close()
    finally:
        gamma.stop()


# ------------------------------------------------------------------------------------ a bundled example (See an example)
def _tree_state(root: Path) -> dict[str, str]:
    """Every file and folder under ``root``: relative path -> content hash ('dir' for a folder)."""
    import hashlib

    out: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        out[rel] = "dir" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def _frame_texts(px: _StagePixels, frame, clip, selector: str) -> list[dict]:
    """_StagePixels.texts for a framed page: each shown text matching ``selector`` in ``frame`` against what is drawn
    around it in a screenshot of the iframe element ``clip``."""
    import base64

    items = frame.evaluate(_LIVE_TEXTS_JS, selector)
    rect = frame.evaluate(_LIVE_STAGE_RECT_JS)
    png = clip.screenshot()
    got = px.reader.evaluate(_PIXELS_JS, {"png": base64.b64encode(png).decode(), "rect": rect, "sets": {}, "win": 1,
                                          "hw": [], "region": [], "boxes": [t["box"] for t in items]})
    out = []
    for t, back in zip(items, got["backs"]):
        if back is None:
            continue
        r, g, b, a = _rgba(t["color"])
        seen = _over((r, g, b), a * t["opacity"], tuple(back))
        large = t["size"] >= 24 or (t["size"] >= 18.66 and t["weight"] >= 700)
        out.append({**t, "back": back, "contrast": _contrast(f"rgb({seen[0]}, {seen[1]}, {seen[2]})", tuple(back)),
                    "needs": 3.0 if large else 4.5})
    return out


_EXAMPLE_STATE_JS = "() => window.__live.example.state()"
#: the example bar's texts on the bar itself (read against the bar as drawn); its badge and Back button are chips of
#: their own solid colour (_assert_example_chips)
_EXAMPLE_TEXTS = ".example-bar .ex-text span"
_EXAMPLE_CHIPS_JS = """() => Array.from(document.querySelectorAll('.example-bar .ex-badge, .example-bar .ex-back')).map(e => {
  const cs = getComputedStyle(e); return {cls: e.className, color: cs.color, bg: cs.backgroundColor, text: e.textContent};
})"""


def _assert_example_chips(frame, where: str) -> None:
    """The example badge and the Back button: their text at 4.5:1 or more on their own solid fill."""
    chips = frame.evaluate(_EXAMPLE_CHIPS_JS)
    assert len(chips) == 2, (where, chips)
    for c in chips:
        r, g, b, a = _rgba(c["bg"])
        assert a == 1.0, (where, c)
        assert _contrast(c["color"], (r, g, b)) >= 4.5, (where, c, round(_contrast(c["color"], (r, g, b)), 2))
#: the example holds the stage, its light whole, the theme applied to the stage, the curtain up
_EXAMPLE_SHOWN_JS = """() => {
  const L = window.__live, s = L && L.example.state(), m = L && L.stage.model, c = document.getElementById('curtain');
  return !!(s && s.state === 'shown' && s.onStage && m && m.owner === '~example' && m.hasTraced() && m.state.traced > 0.97
    && !c.classList.contains('down') && !c.classList.contains('hold') && window.LiveTheme
    && window.LiveTheme.get().name === document.documentElement.getAttribute('data-os-optics-theme'));
}"""
_EXAMPLE_BAR_JS = """() => {
  const bar = document.getElementById('example-bar'), q = s => bar && bar.querySelector(s);
  const vis = s => { const e = document.querySelector(s); return e ? getComputedStyle(e).visibility : null; };
  return {shown: !!bar && !bar.hidden && getComputedStyle(bar).display !== 'none',
    badge: q('.ex-badge') && q('.ex-badge').textContent, title: q('.ex-title') && q('.ex-title').textContent,
    sub: q('.ex-sub') && q('.ex-sub').textContent, res: q('.ex-res') && q('.ex-res').textContent,
    back: q('.ex-back') && q('.ex-back').textContent, label: bar && bar.getAttribute('aria-label'),
    seats: vis('#seats'), results: vis('#results'), deck: vis('#status')};
}"""


def test_live_page_embedded_shows_a_bundled_example_only_after_the_proof_and_returns_to_the_project(tmp_path):
    """The workbench's "See an example" (os-optics.example.show, announced by the capability "examples" in ready):
    the Live page ignores it before the host's proof, from another window and when malformed; after the proof it
    shows a bundled, catalog-free case (the Viewer's default, computed by the Viewer server) on the stage, read-only,
    labelled as an example in English and Chinese with a way back, as real geometry and traced light in Light and in
    Dark (the frame's pixels); nothing is written into the workspace; Back (and a selection of the project's own)
    returns the stage and the panels to the project. Screenshots, light and dark, English and Chinese."""
    browser_path = _live_browser_path()
    from playwright.sync_api import sync_playwright

    from os_optics_kit.viewer import embed, endpoint

    shots = _screenshot_dir(tmp_path)
    ws = tmp_path / "ws"
    channel = ws / "channel"
    project = _live_project(ws / "alpha.json", 0.001)
    _live_run(channel, project, ws / "run-a1", case="alpha", case_title="Alpha lens", agent="agent-a")
    _on_bench(channel, "alpha")
    instance_id, secret = endpoint.new_identity()
    config = embed.EmbedConfig(instance_id=instance_id, workspace=str(ws), secret=secret,
                               parent_origins=_LOOPBACK_PARENTS)
    temp_root = Path(tempfile.gettempdir())
    temp_before = {p.name for p in temp_root.glob("os-optics-kit-example-*")}
    with ViewerSession(resolve_target(project), poll_interval=0.2) as session:
        session.load_initial()
        session.start()
        # (a busy machine's lower resolution pales the beam: this check reads its colour at the full one)
        with LocalViewerServer(session, host="127.0.0.1", port=0, heartbeat_interval=2.0, live_channel=channel,
                               embed=config) as server, \
                _workbench_pages(server.url + "?camera=wide&quality=fixed", lambda port: f"http://localhost:{port}/sibling.html",
                                 frame=(1280, 800)) as port, \
                sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                ctx = browser.new_context(viewport={"width": 1300, "height": 820}, locale="en-US", color_scheme="light")
                px = _StagePixels(ctx)
                errors: list[str] = []
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/parent.html", wait_until="load")
                page.wait_for_function("() => window.__viewerLoaded", timeout=30000)
                frame = _viewer_frame(page, server.url.rstrip("/"))
                assert frame is not None
                sibling = next(f for f in page.frames if f.url.endswith("/sibling.html"))
                frame.wait_for_function(_LIVE_READY_JS, timeout=30000)
                frame.wait_for_function("() => window.__osOpticsEmbed && window.__osOpticsEmbed.instanceId()",
                                        timeout=10000)
                frame.wait_for_function("() => window.__live.live.atts['alpha/1'] "
                                        "&& window.__live.isCurrent(window.__live.live.atts['alpha/1'])", timeout=30000)
                workspace_before = _tree_state(ws)
                show = {"type": "os-optics.example.show", "v": 1}

                # before the proof: ignored, nothing on its way
                page.evaluate("m => window.toViewer(m)", show)
                page.wait_for_timeout(1200)
                assert frame.evaluate(_EXAMPLE_STATE_JS)["state"] == "off"

                # the proof: ready announces the capability
                page.evaluate("m => window.toViewer(m)", _challenge(_nonce(), instance_id))
                page.wait_for_function("() => window.__msgs.some(m => m.fromViewer && m.data.type === 'os-optics.ready')",
                                       timeout=READY_TIMEOUT_MS)
                ready = page.evaluate("() => window.__msgs.find(m => m.fromViewer "
                                      "&& m.data.type === 'os-optics.ready').data")
                assert ready["page"] == "live" and "examples" in ready.get("capabilities", []), ready

                # after the proof: another window (a sibling on an approved origin pattern), a malformed message and
                # one for another instance are ignored
                sibling.evaluate("m => parent.frames[0].postMessage(m, '*')", show)
                for bad in ({**show, "case": 7}, {**show, "case": "../ideal-lens-focus"}, {**show, "case": "Ideal Lens"},
                            {**show, "case": "x" * 65}, {**show, "v": 2}, {"type": "os-optics.example.show"},
                            {**show, "instance_id": "0" * 32}):
                    page.evaluate("m => window.toViewer(m)", bad)
                page.wait_for_timeout(1200)
                assert frame.evaluate(_EXAMPLE_STATE_JS)["state"] == "off"
                assert frame.evaluate(_EXAMPLE_BAR_JS)["shown"] is False

                # the host's light theme, then its example: the default bundled case on the stage, labelled
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "light"})
                frame.wait_for_function("() => document.documentElement.getAttribute('data-os-optics-theme') "
                                        "=== 'light'", timeout=5000)
                page.evaluate("m => window.toViewer(m)", show)
                frame.wait_for_function(_EXAMPLE_SHOWN_JS, timeout=60000, polling=100)
                state = frame.evaluate(_EXAMPLE_STATE_JS)
                assert (state["name"], state["title"]) == ("ideal-lens-focus", "Gaussian focus of an ideal thin lens"), state
                bar = frame.evaluate(_EXAMPLE_BAR_JS)
                assert bar["shown"] and bar["badge"] == "EXAMPLE" and bar["label"] == "Example", bar
                assert bar["title"] == "Gaussian focus of an ideal thin lens", bar
                assert "not part of your project" in bar["sub"] and "read-only" in bar["sub"], bar
                assert bar["res"].startswith("1 of 1 targets met"), bar
                assert bar["back"] == "← Back to your project", bar
                # the project's panels step aside while the example holds the stage
                assert (bar["seats"], bar["results"], bar["deck"]) == ("hidden", "hidden", "hidden"), bar
                clip = page.locator("#viewer")
                m = px.measure(page, frame=frame, clip_to=clip, shot=shots / "live-example-en-light.png")
                _assert_stage_theme(m, "light", "example light")
                _assert_traced_light(m, "light", "example light", min_points=3)
                assert m["hardware"] == [], m["hardware"]  # a lens example: optics alone, unlike the project's bench
                _assert_texts_read(_frame_texts(px, frame, clip, _EXAMPLE_TEXTS), "example bar light", min_count=3)
                _assert_example_chips(frame, "example bar light")

                # Dark, in place
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": "dark"})
                frame.wait_for_function("() => document.documentElement.getAttribute('data-os-optics-theme') "
                                        "=== 'dark'", timeout=5000)
                frame.wait_for_function(_EXAMPLE_SHOWN_JS, timeout=30000, polling=100)
                m = px.measure(page, frame=frame, clip_to=clip, shot=shots / "live-example-en-dark.png")
                _assert_stage_theme(m, "dark", "example dark")
                _assert_traced_light(m, "dark", "example dark", min_points=3)
                assert m["hardware"] == [], m["hardware"]
                _assert_texts_read(_frame_texts(px, frame, clip, _EXAMPLE_TEXTS), "example bar dark", min_count=3)
                _assert_example_chips(frame, "example bar dark")

                # Chinese, in place (the case's own Chinese title)
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "zh-CN"})
                frame.wait_for_function("() => document.documentElement.lang === 'zh-CN'", timeout=5000)
                bar = frame.evaluate(_EXAMPLE_BAR_JS)
                assert (bar["badge"], bar["label"], bar["back"]) == ("示例", "示例", "← 返回你的项目"), bar
                assert bar["title"] == "理想薄透镜的高斯聚焦" and "不属于你的项目" in bar["sub"], bar
                assert bar["res"].startswith("1 个目标中 1 个达标"), bar
                for theme in ("dark", "light"):
                    page.evaluate("m => window.toViewer(m)", {"type": "os-optics.theme", "v": 1, "theme": theme})
                    frame.wait_for_function(f"() => document.documentElement.getAttribute('data-os-optics-theme') "
                                            f"=== '{theme}'", timeout=5000)
                    frame.wait_for_function(_EXAMPLE_SHOWN_JS, timeout=30000, polling=100)
                    m = px.measure(page, frame=frame, clip_to=clip, shot=shots / f"live-example-zh-{theme}.png")
                    _assert_stage_theme(m, theme, f"example zh {theme}")
                    _assert_traced_light(m, theme, f"example zh {theme}", min_points=3)
                    _assert_texts_read(_frame_texts(px, frame, clip, _EXAMPLE_TEXTS), f"example bar zh {theme}",
                                       min_count=3)
                    _assert_example_chips(frame, f"example bar zh {theme}")

                # Back: the project's bench and panels return
                frame.click("#example-bar .ex-back")
                frame.wait_for_function("() => window.__live.example.state().state === 'off' "
                                        "&& window.__live.stage.model && window.__live.stage.model.owner !== '~example'",
                                        timeout=10000)
                frame.evaluate("() => window.__live.hold('alpha')")
                frame.wait_for_function(_LIVE_ON_AIR_SETTLED_JS, timeout=30000, polling=100)
                assert frame.evaluate("() => window.__live.stage.model.owner") == "alpha"
                bar = frame.evaluate(_EXAMPLE_BAR_JS)
                assert not bar["shown"] and (bar["seats"], bar["results"], bar["deck"]) == ("visible",) * 3, bar
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.locale", "v": 1, "locale": "en"})
                m = px.measure(page, frame=frame, clip_to=clip, shot=shots / "live-example-back-en-light.png")
                _assert_stage_theme(m, "light", "back to the project")
                _assert_hardware(m, "light", "back to the project")

                # a well-formed name that is no example: a notice with the way back, the project's bench kept
                page.evaluate("m => window.toViewer(m)", {**show, "case": "no-such-example"})
                frame.wait_for_function("() => window.__live.example.state().state === 'failed'", timeout=30000)
                bar = frame.evaluate(_EXAMPLE_BAR_JS)
                assert bar["shown"] and bar["sub"] == "The example could not be shown." and bar["back"], bar
                assert frame.evaluate("() => window.__live.stage.model.owner") == "alpha"
                frame.locator("#example-bar .ex-back").press("Escape")   # Escape also goes back
                frame.wait_for_function("() => window.__live.example.state().state === 'off'", timeout=10000)

                # shown again, a selection of the project's own (the host picks its attempt) also returns to it
                page.evaluate("m => window.toViewer(m)", {**show, "case": "ideal-lens-focus"})
                frame.wait_for_function(_EXAMPLE_SHOWN_JS, timeout=30000, polling=100)
                page.evaluate("m => window.toViewer(m)", {"type": "os-optics.select", "v": 1, "attempt": "alpha/1"})
                frame.wait_for_function("() => window.__live.example.state().state === 'off'", timeout=10000)
                frame.wait_for_function("() => window.__live.stage.model && window.__live.stage.model.owner === 'alpha'",
                                        timeout=30000)

                # nothing was written into the workspace, and the example's private evaluation folder is gone
                assert _tree_state(ws) == workspace_before
                assert {p.name for p in temp_root.glob("os-optics-kit-example-*")} == temp_before
                ctx.close()
                assert not errors, errors
            finally:
                browser.close()
