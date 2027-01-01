"""Loopback-only, read-only HTTP + SSE server for ``os-optics-kit view``.

Uses only the Python standard library (``http.server.ThreadingHTTPServer``) plus the
published ``os-optics`` viewer assets (bundled Three.js + interactive 3D Optical Simulation
View). Serves GET and HEAD only; refuses non-loopback binds and mutating HTTP methods.
"""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
import json
from pathlib import Path
import queue
import socket
import sys
import threading
import time
from typing import TYPE_CHECKING, Any, Callable
import uuid
from urllib.parse import parse_qs, quote, unquote, urlsplit
import webbrowser

from .._engine import engine_version
from .._version import __version__ as KIT_VERSION
from ..workflow_common import WorkflowError
from . import embed as embedding
from . import examples as bundled_examples
from .snapshot import SnapshotError, receiver_summary
from .watcher import ViewerSession

if TYPE_CHECKING:
    from ..live.hub import LiveHub
    from .tree_source import NodeView, ScopedTrees, TreeSource

ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
ASSET_MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
}
KIT_ASSETS = (
    "figure-entry.css", "figure-launcher.js", "figure.html", "figure.css", "figure.js",
    "figure-geometry.js", "figure-section.js", "figure-state.js", "figure-paths.js", "figure-labels.js", "figure-render.js",
    "index.html", "viewer.css", "viewer.js", "engine-boot.js", "engine-save.js", "engine-theme.js", "engine-theme.css",
    "prefs.js",
    "live-appearance.json", "live-instruments.json",
    "live.html", "live.css", "live.js", "live-scene.js", "live-director.js", "live-panels.js", "live-flows.js",
    "live-scene-worker.js", "live-tree.js", "live-i18n.js", "live-theme.js", "live-settings.js", "live-example.css",
    "live-workspace.css", "live-embedded.css", "live-tree.css", "live-inspect.js", "live-inspect.css", "live-history.js",
    embedding.BRIDGE_ASSET,
)
#: SSE queue of a live-mode connection: state events and live messages share it, the oldest dropped when full.
LIVE_SSE_QUEUE_SIZE = 512
#: An open event stream of one live attempt renews the attempt's pin this often (well inside the hub's PIN_TTL_S).
SSE_KEEPALIVE_S = 10.0
#: The live design cases: ``<route>/<case_key>``, ``.../attempts/<n>/scene|snapshot``, ``.../versions/<id>/project``.
LIVE_CASES_ROUTE = "/api/live/cases"
#: The design tree's read-only routes (``--tree``): ``state``, ``refs``, ``nodes``, ``node/<id>[/scene|snapshot|events]``,
#: ``artifact/<sha256>``, and ``scope`` (a page's scoped tree, tree_source.ScopedTrees). Every one takes ``store``
#: (``~`` the workspace's own tree, else a design id) and the page's scope key (``scope``, ``design``, ``session``,
#: ``lineage``): a scoped request is answered from that scope only.
TREE_ROUTE = "/api/tree"
# The engine's viewer code is the same for every snapshot, so it is served from /engine-assets/ independently of the
# bounded snapshot cache: evicting a run must never stop an engine-view page that is still starting from running.
# Only the page under /engine-view/<snapshot_id>/ and its view.json are bound to a snapshot.
ENGINE_ASSETS = ("viewer.css", "viewer.js", "three.bundle.js", "THREE_LICENSE.txt")
ENGINE_ASSET_PREFIX = "/engine-assets/"

COMMON_SECURITY_HEADERS = (
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "SAMEORIGIN"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    # a process of its own beside another page of the same host: a workbench on 127.0.0.1 answers clicks and typing
    # while a heavy scene is drawn
    ("Origin-Agent-Cluster", "?1"),
)
APP_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data: blob:; frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
)


def _media_type(name: str) -> str:
    dot = name.rfind(".")
    return ASSET_MEDIA_TYPES.get(name[dot:] if dot >= 0 else "", "application/octet-stream")


def _kit_asset_bytes(name: str) -> bytes:
    if name not in KIT_ASSETS:
        raise KeyError(name)
    return resources.files(__package__).joinpath("assets", name).read_bytes()


def _engine_asset_bytes(name: str) -> bytes:
    from os_optics.viewer.page import asset_bytes

    return asset_bytes(name)


def _engine_index_html() -> bytes:
    """The engine's page for one snapshot: its code from ``/engine-assets/``, its scene from the relative ``view.json``.

    ``/assets/engine-boot.js`` loads first and records a script or style that failed to load (or an error raised while
    the engine started), so the host page can tell a failed start from a slow scene and never waits on it forever.
    ``/assets/engine-save.js`` hands the page's downloads (its Save PNG) to the host when the Viewer is embedded (the
    workbench's frame has no downloads; embed-bridge.js sends them as ``os-optics.download``).
    ``/assets/engine-theme.js`` follows it, before any stylesheet: it puts the classic page's resolved theme on the
    frame's ``<html>`` (``data-os-optics-theme``) before the first paint. ``/assets/engine-theme.css`` comes after the
    engine's stylesheet and themes the engine's panels for an engine that does not theme itself. Both are served files:
    the page's CSP (``style-src 'self'``) refuses inline styles.
    """
    html = _engine_asset_bytes("index.html").decode("utf-8")
    html = html.replace(
        "<!--STYLE-->",
        '<script src="/assets/engine-boot.js"></script>\n'
        '<script src="/assets/engine-save.js"></script>\n'
        '<script src="/assets/engine-theme.js"></script>\n'
        f'<link rel="stylesheet" href="{ENGINE_ASSET_PREFIX}viewer.css">\n'
        '<link rel="stylesheet" href="/assets/engine-theme.css">',
    )
    html = html.replace("<!--DOCUMENT-->", "")
    html = html.replace(
        "<!--SCRIPTS-->",
        f'<script src="{ENGINE_ASSET_PREFIX}three.bundle.js"></script>\n'
        f'<script src="{ENGINE_ASSET_PREFIX}viewer.js"></script>',
    )
    return html.encode("utf-8")


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _hub_attempts(hub: LiveHub) -> Callable[[], list[dict[str, Any]]]:
    """A callable giving every attempt document of the live hub (``LiveHub.state``: the attempts of every case), as
    ``tree_source.ScopedTrees.running`` reads them."""
    def attempts() -> list[dict[str, Any]]:
        cases = hub.state().get("cases") or []
        return [attempt for case in cases if isinstance(case, dict) for attempt in case.get("attempts") or []]
    return attempts


def _url_host(host: str) -> str:
    """The host as written in a URL: an IPv6 literal such as ``::1`` goes in brackets."""
    return f"[{host}]" if ":" in host else host


def validate_loopback_host(host: str) -> str:
    normalized = host.strip().lower()
    if normalized not in ALLOWED_LOOPBACK_HOSTS:
        raise SnapshotError(
            "HOST_NOT_LOOPBACK",
            f"local viewer only binds loopback addresses (127.0.0.1, localhost, ::1), refused --host {host!r}",
            host=host,
        )
    return normalized


class _ViewerHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    # The listen backlog. socketserver's default is 5; a page opens a dozen or so asset requests at once (live.html
    # loads ~11 scripts and its styles), and Windows refuses connections outright when the backlog is full
    # (ERR_CONNECTION_REFUSED) where Linux queues them, so the Live page in a workbench sometimes never started.
    request_queue_size = 128

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        *,
        session: ViewerSession,
        host_label: str,
        heartbeat_interval: float = 10.0,
        exclusive: bool = False,
    ) -> None:
        self.viewer_session = session
        # embedded mode (embed.py): the instance's frame policy and bridge routes; None in ordinary mode
        self.embed: embedding.EmbedConfig | None = None
        self.security_headers = embedding.security_headers(COMMON_SECURITY_HEADERS, APP_CSP, None)
        self.page_headers = self.security_headers
        if exclusive:
            # the embedded listener on Windows: no SO_REUSEADDR (which there lets another socket take the port) but
            # an exclusive bind; POSIX keeps SO_REUSEADDR, which only lets a restart rebind a port in TIME_WAIT
            self.exclusive_bind = sys.platform == "win32"
            self.allow_reuse_address = not self.exclusive_bind
        self.live_hub: LiveHub | None = None
        self.scoped_trees: ScopedTrees | None = None
        # the bundled examples (examples.py): read-only, computed on their first request, never from the workspace
        self.examples = bundled_examples.ExampleLibrary()
        self.host_label = host_label
        self.heartbeat_interval = heartbeat_interval
        self.engine_version_str = engine_version()
        # Identifies this server process. A restarted viewer numbers its states from 1 again, so an open page uses this
        # to tell a new server on the same port from a stale response of the one it was following.
        self.instance_id = uuid.uuid4().hex
        if ":" in server_address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(server_address, handler_cls)

    @property
    def tree_source(self) -> TreeSource | None:
        """The tree shown without a scope (it follows the current requirement: ``ScopedTrees.follow``)."""
        return self.scoped_trees.base if self.scoped_trees is not None else None

    def server_bind(self) -> None:
        if getattr(self, "exclusive_bind", False):
            self.socket.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE"), 1)
        super().server_bind()

    def server_metadata(self, session: ViewerSession | None = None, session_key: str | None = None) -> dict[str, Any]:
        port = self.server_address[1]
        session = session or self.viewer_session
        meta = {
            "host": self.host_label,
            "port": port,
            "url": f"http://{_url_host(self.host_label)}:{port}/",
            "instance_id": self.instance_id,
            "read_only": True,
            "poll_interval_s": session.poll_interval,
            "kit_version": KIT_VERSION,
            "engine_version": self.engine_version_str,
        }
        if session_key is not None:
            # A live attempt's session is replaced (preview, then its run; closed and built again) and numbers its
            # revisions from 1 again; a distinct instance id makes an open audit page start over instead of taking
            # the new revisions for stale ones.
            meta["instance_id"] = f"{self.instance_id}.{session_key}"
            meta["stream_session"] = session_key
        return meta

    def find_cached(self, snapshot_id: str) -> Any:
        """A snapshot by id in the main session, then (live mode) in every live attempt's session."""
        built, _cur_id, _cur_rev = self.viewer_session.state.get_cached_snapshot(snapshot_id=snapshot_id)
        if built is None and self.live_hub is not None:
            for session in self.live_hub.sessions():
                built, _cur_id, _cur_rev = session.state.get_cached_snapshot(snapshot_id=snapshot_id)
                if built is not None:
                    break
        if built is None and self.tree_source is not None:
            built = self.tree_source.find_cached(snapshot_id)
        if built is None and self.scoped_trees is not None:
            built = self.scoped_trees.find_cached(snapshot_id)
        return built

    def designs(self) -> list[dict[str, Any]] | None:
        """The requirements registered in the viewer's workspace (``design_scope.list_designs``), for a page grouping
        its cases by requirement: ``id``, ``name`` and ``statement`` (``design_scope.requirement_view``: the record's
        own, else its ``title`` and ``spec``; bounded as the tree documents bound them), and ``title`` and ``spec`` as
        the record holds them (what an earlier page reads). None without a workspace (no ``--tree``)."""
        from ..design_scope import list_designs
        from .tree_source import requirement_summary

        if self.tree_source is None:
            return None
        out = []
        for doc in list_designs(self.tree_source.workspace):
            view = requirement_summary(doc, doc.get("id")) or {}
            out.append({"id": doc.get("id"), "title": doc.get("title"), "spec": doc.get("spec"),
                        "name": view.get("name"), "statement": view.get("statement")})
        return out


class _ViewerHandler(BaseHTTPRequestHandler):
    server_version = "OsOpticsKitViewer"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    server: _ViewerHTTPServer  # type: ignore[assignment]

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        if self.server.embed is not None:
            # an embedded viewer is addressed only by its published canonical origin http://127.0.0.1:<port>
            return host == f"127.0.0.1:{port}"
        if not host:
            return True
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}", "127.0.0.1", "localhost", "[::1]"}
        return host in allowed

    def _page(self, name: str) -> bytes:
        """A Kit page; in embedded mode with the parent-window bridge (embed.py)."""
        return embedding.page_bytes(_kit_asset_bytes(name), self.server.embed)

    def _send_bytes(
        self,
        status: HTTPStatus,
        body: bytes,
        content_type: str,
        *,
        head: bool = False,
        extra_headers: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        # an embedded page (not the raw /assets/ copies) may be read by the workbench's liveness probe (embed.py)
        page = content_type.startswith("text/html") and not self.path.startswith("/assets/")
        for name, value in (self.server.page_headers if page else self.server.security_headers):
            self.send_header(name, value)
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        if not head:
            self.wfile.write(body)
        self.wfile.flush()

    def _send_json(
        self,
        status: HTTPStatus,
        payload: Any,
        *,
        head: bool = False,
        extra_headers: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self._send_bytes(status, _json_bytes(payload), "application/json; charset=utf-8", head=head, extra_headers=extra_headers)

    def _send_redirect(
        self,
        location: str,
        *,
        extra_headers: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self.send_response(HTTPStatus.TEMPORARY_REDIRECT)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        for name, value in self.server.page_headers:
            self.send_header(name, value)
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.flush()

    def _send_superseded(
        self,
        *,
        requested_snapshot_id: str | None,
        requested_revision: int | None,
        current_snapshot_id: str | None,
        current_revision: int,
        head: bool,
    ) -> None:
        self._send_json(
            HTTPStatus.CONFLICT,
            {
                "error": {
                    "code": "SNAPSHOT_SUPERSEDED",
                    "message": "requested snapshot is no longer available in the viewer cache (superseded or unknown)",
                    "requested_snapshot_id": requested_snapshot_id,
                    "requested_revision": requested_revision,
                    "current_snapshot_id": current_snapshot_id,
                    "current_revision": current_revision,
                }
            },
            head=head,
        )

    def _parse_snapshot_query(self, query: str) -> tuple[str | None, int | None, bool]:
        """Parse optional ``snapshot_id`` and ``rev`` query parameters. Returns ``(snapshot_id, rev, ok)``."""
        params = parse_qs(query, keep_blank_values=False)
        req_snap_id = params.get("snapshot_id", [None])[0]
        req_rev_raw = params.get("rev", [None])[0]
        req_rev: int | None = None
        if req_rev_raw is not None:
            try:
                req_rev = int(req_rev_raw)
            except ValueError:
                return req_snap_id, None, False
        return req_snap_id, req_rev, True

    def _serve_sse(self, session: ViewerSession | NodeView | None = None,
                   keepalive: Callable[[], Any] | None = None) -> None:
        """The state events of ``session`` (default: the main session; in live mode with the hub's ``live`` messages).
        ``keepalive`` is called about every 10 s while the connection lasts (a live attempt's pin)."""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        # The stream has no length, so it ends only when the connection closes: once the session stops, the browser
        # sees the end and reconnects (to a restarted viewer) instead of waiting on a socket held open for another
        # request. Set after the headers, because sending "Connection: keep-alive" resets this flag.
        self.close_connection = True

        hub = self.server.live_hub if session is None else None
        tree = self.server.scoped_trees if session is None else None
        state = (session or self.server.viewer_session).state
        sub = state.subscribe(queue.Queue(maxsize=LIVE_SSE_QUEUE_SIZE)
                              if hub is not None or tree is not None else None)
        if hub is not None:
            hub.subscribe(sub)
        if tree is not None:
            tree.subscribe(sub)
        kept = time.monotonic()
        try:
            initial = state.event_payload()
            self._write_sse_event("state", initial)
            if tree is not None:
                self._write_sse_event("tree", tree.hello())
            while True:
                if keepalive is not None and time.monotonic() - kept >= SSE_KEEPALIVE_S:
                    kept = time.monotonic()
                    keepalive()
                try:
                    item = sub.get(timeout=min(self.server.heartbeat_interval, SSE_KEEPALIVE_S))
                except queue.Empty:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
                    continue
                if item is None:
                    break
                event_name, payload = item
                self._write_sse_event(event_name, payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return
        finally:
            state.unsubscribe(sub)
            if hub is not None:
                hub.unsubscribe(sub)
            if tree is not None:
                tree.unsubscribe(sub)

    def _cached(self, snapshot_id: str | None, revision: int | None = None) -> tuple[Any, str | None, int]:
        """``get_cached_snapshot`` of the main session; in live mode an id it lacks is looked up in the attempts."""
        built, cur_id, cur_rev = self.server.viewer_session.state.get_cached_snapshot(
            snapshot_id=snapshot_id, revision=revision)
        if built is None and snapshot_id is not None and revision is None and (
                self.server.live_hub is not None or self.server.tree_source is not None):
            built = self.server.find_cached(snapshot_id)
        return built, cur_id, cur_rev

    def _send_not_found(self, code: str, message: str, *, head: bool) -> None:
        self._send_json(HTTPStatus.NOT_FOUND, {"error": {"code": code, "message": message}}, head=head)

    def _send_scene(self, session: ViewerSession | NodeView, query: str, *, head: bool) -> None:
        """The scene document of exactly ``?snapshot_id=`` (409 once evicted), else of the session's latest."""
        req_snap_id, req_rev, query_ok = self._parse_snapshot_query(query)
        if not query_ok:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": {
                "code": "INVALID_REVISION", "message": "rev query parameter must be an integer"}}, head=head)
            return
        built, cur_id, cur_rev = session.state.get_cached_snapshot(snapshot_id=req_snap_id, revision=req_rev)
        if built is None or built.scene_document is None:
            if req_snap_id is None and req_rev is None:
                self._send_not_found("SCENE_UNAVAILABLE", "no valid scene document available yet", head=head)
            else:
                self._send_superseded(requested_snapshot_id=req_snap_id, requested_revision=req_rev,
                                      current_snapshot_id=cur_id, current_revision=cur_rev, head=head)
            return
        doc = built.scene_document
        # Keep the Engine document and the channel's repeated status messages unchanged. Only
        # the requesting page gets these facts, bound to the same cached snapshot as its meshes.
        if parse_qs(query).get("receivers") == ["1"]:
            doc = {**doc, "receivers": receiver_summary(built.snapshot)}
            if built.counted_uv:
                for row in doc["receivers"]:
                    if row["id"] in built.counted_uv:
                        row["marker_count"] = len(built.counted_uv[row["id"]])
            # Never take optical declarations from an arbitrary archived scene document.
            doc.pop("mirror_sides", None)
            if built.mirror_sides:
                doc["mirror_sides"] = built.mirror_sides
        self._send_json(HTTPStatus.OK, doc, head=head, extra_headers=(
            ("X-Viewer-Revision", str(built.snapshot["revision"])),
            ("X-Viewer-Snapshot-Id", str(built.snapshot["snapshot_id"])),
        ))

    def _send_envelope(self, session: ViewerSession, session_key: str | None, *, head: bool) -> None:
        envelope = session.state.envelope(self.server.server_metadata(session, session_key))
        active = envelope.get("snapshot") or envelope.get("last_valid_snapshot")
        snap_headers: list[tuple[str, str]] = [("X-Viewer-Revision", str(envelope["revision"]))]
        if isinstance(active, dict) and active.get("snapshot_id"):
            snap_headers.append(("X-Viewer-Snapshot-Id", str(active["snapshot_id"])))
        self._send_json(HTTPStatus.OK, envelope, head=head, extra_headers=tuple(snap_headers))

    def _handle_live(self, path: str, query: str, *, head: bool) -> bool:
        """Live-mode routes; False leaves the request to the classic routes."""
        hub = self.server.live_hub
        assert hub is not None
        if path == "/":
            self._send_bytes(HTTPStatus.OK, self._page("live.html"), "text/html; charset=utf-8", head=head)
            return True
        if path == "/audit":
            self._send_bytes(HTTPStatus.OK, self._page("index.html"), "text/html; charset=utf-8", head=head)
            return True
        if path == "/api/live/state":
            state = hub.state()
            if self.server.tree_source is not None:
                state["tree"] = self.server.tree_source.state()
                state["designs"] = self.server.designs()
            self._send_json(HTTPStatus.OK, state, head=head)
            return True
        if path == "/api/live/home/scene":
            self._send_scene(self.server.viewer_session, query, head=head)
            return True
        if path.startswith(LIVE_CASES_ROUTE + "/"):
            self._handle_case_route(hub, path[len(LIVE_CASES_ROUTE) + 1:], query, head=head)
            return True
        stream_param = parse_qs(query).get("stream", [None])[0]
        if path.startswith("/api/live/streams/"):
            # Kept from the first live viewer: resolved as ?stream=<id>.
            parts = path[len("/api/live/streams/"):].split("/")
            if len(parts) != 2 or parts[1] not in ("scene", "snapshot"):
                self._send_not_found("NOT_FOUND", f"not found: {path}", head=head)
                return True
            ref, leaf = unquote(parts[0]), parts[1]
        elif path in ("/api/snapshot", "/api/events") and stream_param is not None:
            ref, leaf = stream_param, ("snapshot" if path == "/api/snapshot" else "events")
        elif path.startswith("/api/live/"):
            self._send_not_found("NOT_FOUND", f"not found: {path}", head=head)
            return True
        else:
            return False
        # An attempt key <case_key>/<n>, a case key or an earlier stream id, checked against the grammars before it
        # names anything.
        target = hub.resolve(ref)
        if target is None:
            self._send_not_found("STREAM_NOT_FOUND", f"no live attempt, case or stream {ref[:200]!r}", head=head)
            return True
        self._serve_attempt(hub, target[0], target[1], leaf, query, head=head)
        return True

    def _handle_case_route(self, hub: LiveHub, rest: str, query: str, *, head: bool) -> None:
        """``<case_key>``, ``<case_key>/attempts/<n>/scene|snapshot|recompute``,
        ``<case_key>/versions/<version_id>/project``."""
        parts = [unquote(part) for part in rest.split("/")]  # split before unquoting: %2F never makes a segment
        case_key = parts[0]
        if len(parts) == 1:
            doc = hub.case_doc(case_key)
            if doc is None:
                self._send_not_found("CASE_NOT_FOUND", f"no live case {case_key[:200]!r}", head=head)
            else:
                self._send_json(HTTPStatus.OK, doc, head=head)
            return
        if len(parts) == 4 and parts[1] == "attempts" and parts[3] in ("scene", "snapshot", "recompute"):
            number = parts[2]
            if not (number.isascii() and number.isdigit() and not number.startswith("0") and len(number) <= 9):
                self._send_not_found("ATTEMPT_NOT_FOUND", f"no attempt {number[:20]!r}", head=head)
                return
            if parts[3] == "recompute":
                found, answer = hub.recompute(case_key, int(number))
                if answer is None:
                    self._send_not_found(found, f"no Project to run again for {case_key[:200]}/{number}", head=head)
                else:
                    self._send_json(HTTPStatus.OK, answer, head=head)
                return
            self._serve_attempt(hub, case_key, int(number), parts[3], query, head=head)
            return
        if len(parts) == 4 and parts[1] == "versions" and parts[3] == "project":
            found, body = hub.version_project(case_key, parts[2])
            if body is None:
                self._send_not_found(found, f"no Project copy of version {parts[2][:80]!r} of {case_key[:80]!r}",
                                     head=head)
            else:
                self._send_bytes(HTTPStatus.OK, body, "application/json; charset=utf-8", head=head)
            return
        self._send_not_found("NOT_FOUND", f"not found: {LIVE_CASES_ROUTE}/{rest[:200]}", head=head)

    def _serve_attempt(self, hub: LiveHub, case_key: str, n: int, leaf: str, query: str, *, head: bool) -> None:
        """``scene``, ``snapshot`` or ``events`` of one attempt's session (the request pins the attempt)."""
        found, session, session_key = hub.attempt_session(case_key, n)
        if found == "PROJECT_UNAVAILABLE" and leaf == "snapshot":  # for good, unlike STREAM_SESSION_PENDING below
            self._send_not_found(found, f"no Project of {case_key[:200]}/{n} is left to show", head=head)
            return
        if found not in ("ok", "PROJECT_UNAVAILABLE"):
            self._send_not_found(found, f"no live attempt {case_key[:200]}/{n}", head=head)
            return
        if leaf == "events":
            if session is None or head:
                # An attempt between sessions: an empty event stream, which the browser reconnects to shortly.
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                if not head:
                    self.wfile.write(b"retry: 1000\n\n")
                    self.wfile.flush()
                return
            self._serve_sse(session, keepalive=lambda: hub.attempt_session(case_key, n))
            return
        if session is None:
            if leaf == "scene":
                self._send_not_found("SCENE_UNAVAILABLE", "the attempt has no scene yet", head=head)
            else:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": {
                    "code": "STREAM_SESSION_PENDING", "message": "the attempt's view is being prepared"}}, head=head)
            return
        if leaf == "scene":
            params = parse_qs(query, keep_blank_values=True)
            if "counted_plane" in params:
                # A separate, bounded read on this exact attempt. Never reopen a frozen run
                # directory or substitute another result (even from the same Project).
                planes = params["counted_plane"]
                requested = params.get("snapshot_id")
                built, sid, _ = session.state.get_cached_snapshot()
                case = hub.case_doc(case_key) or {}
                attempt: dict = next((a for a in case.get("attempts", []) if a["attempt"] == n), {})
                summary = attempt.get("snapshot") or {}
                points = (built.counted_uv or {}).get(planes[0]) if built and len(planes) == 1 else None
                if (not points or requested != [sid] or summary.get("snapshot_id") != sid
                        or attempt.get("result_state") != "verified" or not summary.get("is_current_result")
                        or session.state.event_payload()["status"] != "ok"):
                    self._send_not_found("CROSSINGS_UNAVAILABLE", "no matching counted crossings", head=head)
                    return
                self._send_json(HTTPStatus.OK, {"snapshot_id": sid, "observation_id": planes[0],
                                               "uv_mm": points}, head=head)
                return
            self._send_scene(session, query, head=head)
        else:
            self._send_envelope(session, session_key, head=head)

    def _handle_examples(self, rest: str, *, head: bool) -> None:
        """``/api/examples``, ``/api/examples/<name>`` and ``/api/examples/<name>/scene`` (examples.py)."""
        library = self.server.examples
        if rest in ("", "/"):
            self._send_json(HTTPStatus.OK, library.listing(), head=head)
            return
        parts = [unquote(part) for part in rest[1:].split("/")]  # split before unquoting: %2F never makes a segment
        if len(parts) > 2 or (len(parts) == 2 and parts[1] != "scene"):
            self._send_not_found("NOT_FOUND", f"not found: {bundled_examples.EXAMPLES_ROUTE}{rest[:200]}", head=head)
            return
        try:
            built = library.get(parts[0])
        except SnapshotError as exc:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": {
                "code": exc.code, "message": str(exc)}}, head=head)
            return
        except Exception as exc:  # noqa: BLE001 - an Engine failure on a bundled case is an answer, not a dropped request
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": {
                "code": "EXAMPLE_FAILED", "message": f"the example could not be computed: {type(exc).__name__}"}},
                head=head)
            return
        if built is None:
            self._send_not_found("EXAMPLE_NOT_FOUND", f"no bundled example {parts[0][:80]!r}", head=head)
            return
        self._send_json(HTTPStatus.OK, built.scene_document if len(parts) == 2 else built.summary, head=head)

    def _handle_tree(self, path: str, query: str, *, head: bool) -> bool:
        """Design-tree routes (``--tree``); False leaves the request to the live and classic routes. Read-only:
        nothing here writes the store or moves a ref."""
        from ..tree.store import role_valid
        from .tree_source import HISTORY, Scope, TreeSourceError, split_node_ref

        tree = self.server.tree_source
        scoped = self.server.scoped_trees
        assert tree is not None and scoped is not None
        params = parse_qs(query, keep_blank_values=True)
        node_param = params.get("node", [None])[0]
        node_ref = None
        if node_param is not None and path in ("/audit", "/api/snapshot", "/api/events"):
            try:
                # <node_id>@<design>: a design's tree; with a scope key, refused outside that scope (as the tree
                # routes are): the Inspect page of a node is never served under a scope that does not show it
                node_ref = split_node_ref(node_param)
                scope = Scope.from_query(params)
                if scope is not None and not scoped.allowed(scope, node_ref[1], node_ref[0]):
                    raise TreeSourceError("NOT_IN_SCOPE", "node not in this scope", 404)
            except TreeSourceError as exc:
                if path == "/audit" and exc.code == "NODE_NOT_FOUND":
                    node_ref = None  # the audit page itself reports a node it cannot read, as before
                else:
                    self._send_json(HTTPStatus(exc.status), {"error": exc.as_dict()}, head=head)
                    return True
        if path == "/audit" and self.server.live_hub is None:
            # as served everywhere else: embedded, with the bridge (the host's theme and language reach it)
            self._send_bytes(HTTPStatus.OK, self._page("index.html"), "text/html; charset=utf-8", head=head)
            return True
        if not (path.startswith(TREE_ROUTE + "/") or (
                node_param is not None and path in ("/api/snapshot", "/api/events"))):
            return False
        try:
            if path == "/api/snapshot" or path == "/api/events":
                node_id, store = node_ref if node_ref is not None else split_node_ref(node_param)
                source = scoped.source(store)
                if source is None:
                    raise TreeSourceError("NODE_NOT_FOUND", f"no node {node_id} in the design tree", 404)
                self._serve_node(source.view(node_id), "snapshot" if path == "/api/snapshot" else "events",
                                 query, head=head, tree=source)
                return True
            parts = [unquote(part) for part in path[len(TREE_ROUTE) + 1:].split("/")]
            scope = Scope.from_query(params)
            # (store and node_id were bound as str for the node routes above; here each may be absent)
            store = params.get("store", [None])[0]  # type: ignore[assignment]
            if parts == ["scope"]:
                if scope is None:
                    raise TreeSourceError("SCOPE_INVALID", "name the scope: scope=design|conversation|workspace", 400)
                self._send_json(HTTPStatus.OK, scoped.document(scope, nodes=params.get("probe", [""])[0] != "1"),
                                head=head)
                return True
            if store is not None or scope is not None:
                # a scoped request: the store it names (default: the scope's design, else the workspace's), refused
                # outside the scope; a design without a tree yet reads as an empty one
                store = store or (scope.design if scope is not None and scope.scope == "design"  # type: ignore[assignment]
                                  else HISTORY)
                node_id = parts[1] if len(parts) >= 2 and parts[0] == "node" else None  # type: ignore[assignment]
                if scope is not None and not scoped.allowed(scope, store, node_id):
                    raise TreeSourceError("NOT_IN_SCOPE", f"{'node' if node_id else 'store'} not in this scope", 404)
                found = scoped.source(store)
                if found is None:
                    raise TreeSourceError("TREE_NOT_FOUND", "this workspace has no workspace-wide tree (History); "
                                          "its requirements' trees are store=<requirement id>" if store == HISTORY
                                          else f"requirement {store} has no node yet", 404, store=store)
                tree = found
            if parts == ["state"]:
                self._send_json(HTTPStatus.OK, tree.state(), head=head)
            elif parts == ["refs"]:
                self._send_json(HTTPStatus.OK, tree.refs(), head=head)
            elif parts == ["nodes"]:
                numbers = {}
                for name in ("after_seq", "limit", "offset"):
                    raw = params.get(name, [None])[0]
                    if raw is not None and not (raw.isascii() and raw.isdigit() and len(raw) <= 12):
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": {
                            "code": "INVALID_QUERY", "message": f"{name} must be a non-negative integer"}}, head=head)
                        return True
                    numbers[name] = int(raw) if raw is not None else None
                branch = params.get("branch", [None])[0]
                self._send_json(HTTPStatus.OK, tree.nodes(after_seq=numbers["after_seq"] or 0, branch=branch or None,
                                                          limit=numbers["limit"], offset=numbers["offset"] or 0),
                                head=head)
            elif len(parts) == 2 and parts[0] == "node":
                self._send_json(HTTPStatus.OK, tree.node(parts[1]), head=head)
            elif len(parts) == 3 and parts[0] == "node" and parts[2] in ("scene", "snapshot", "events"):
                self._serve_node(tree.view(parts[1]), parts[2], query, head=head, tree=tree)
            elif len(parts) == 2 and parts[0] == "artifact":
                data, ref = tree.artifact(parts[1])
                ext = ref.get("ext")
                media = ("application/json; charset=utf-8" if ext == "json" else "application/gzip" if ext == "gz"
                         else "text/plain; charset=utf-8" if ext in ("txt", "md") else "application/octet-stream")
                disposition = "inline" if ext == "json" else "attachment"
                headers = [("Content-Disposition", disposition), ("X-Tree-Artifact-Sha256", parts[1])]
                role = ref.get("role")
                # the store's role rule (every node read checks it too): never CR/LF or non-ASCII in a header
                if isinstance(role, str) and role_valid(role):
                    headers.append(("X-Tree-Artifact-Role", role))
                self._send_bytes(HTTPStatus.OK, data, media, head=head, extra_headers=tuple(headers))
            else:
                self._send_not_found("NOT_FOUND", f"not found: {path[:200]}", head=head)
        except TreeSourceError as exc:
            self._send_json(HTTPStatus(exc.status), {"error": exc.as_dict()}, head=head)
        except (SnapshotError, WorkflowError) as exc:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": {
                "code": exc.code, "message": str(exc), **getattr(exc, "details", {})}}, head=head)
        return True

    def _serve_node(self, view: NodeView, leaf: str, query: str, *, head: bool,
                    tree: TreeSource | None = None) -> None:
        """``scene``, ``snapshot`` (the Kit envelope with its ``tree`` block) or ``events`` of one node's view
        (``tree``: the source it came from; default the workspace's)."""
        tree = tree if tree is not None else self.server.tree_source
        assert tree is not None
        if leaf == "scene":
            self._send_scene(view, query, head=head)
        elif leaf == "snapshot":
            envelope = tree.envelope(view, self.server.server_metadata(None, view.session_key))
            active = envelope.get("snapshot") or envelope.get("last_valid_snapshot")
            headers: list[tuple[str, str]] = [("X-Viewer-Revision", str(envelope["revision"])),
                                              ("X-Tree-Render-Source", view.source)]
            if isinstance(active, dict) and active.get("snapshot_id"):
                headers.append(("X-Viewer-Snapshot-Id", str(active["snapshot_id"])))
            self._send_json(HTTPStatus.OK, envelope, head=head, extra_headers=tuple(headers))
        elif head:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("Connection", "close")
            self.end_headers()
        else:
            self._serve_sse(view)

    def _write_sse_event(self, event_name: str, payload: dict[str, Any]) -> None:
        seq = payload.get("state_seq")
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        lines = []
        if seq is not None:
            lines.append(f"id: {seq}")
        lines.append(f"event: {event_name}")
        lines.append(f"data: {data}")
        chunk = ("\n".join(lines) + "\n\n").encode("utf-8")
        self.wfile.write(chunk)
        self.wfile.flush()

    def _handle(self, *, head: bool) -> None:
        if not self._host_ok():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": {"code": "FORBIDDEN_HOST", "message": "host header not allowed"}}, head=head)
            return

        parsed = urlsplit(self.path)
        path = parsed.path

        if self.server.tree_source is not None:
            if self._handle_tree(path, parsed.query, head=head):
                return
        elif path == TREE_ROUTE or path.startswith(TREE_ROUTE + "/") or (
                path in ("/audit", "/api/snapshot", "/api/events")
                and "node" in parse_qs(parsed.query, keep_blank_values=True)):
            # a design-tree link (/audit?node=, the ◆ of an attempt) in a viewer started without --tree: refused, never
            # answered with the home session
            self._send_not_found("TREE_NOT_ENABLED", "this viewer has no design tree (start it with --tree)", head=head)
            return
        if self.server.embed is not None and path.startswith("/api/embed/"):
            embedding.handle_request(self, path, parsed.query, head=head)
            return
        if path == bundled_examples.EXAMPLES_ROUTE or path.startswith(bundled_examples.EXAMPLES_ROUTE + "/"):
            self._handle_examples(path[len(bundled_examples.EXAMPLES_ROUTE):], head=head)
            return

        if self.server.live_hub is not None and self._handle_live(path, parsed.query, head=head):
            return

        if path in ("/", "/index.html"):
            self._send_bytes(HTTPStatus.OK, self._page("index.html"), "text/html; charset=utf-8", head=head)
            return

        if path.startswith("/assets/"):
            name = path[len("/assets/"):]
            if name in KIT_ASSETS and name != "index.html":
                self._send_bytes(HTTPStatus.OK, _kit_asset_bytes(name), _media_type(name), head=head)
                return
            if name == "three.bundle.js":
                self._send_bytes(HTTPStatus.OK, _engine_asset_bytes("three.bundle.js"), _media_type(name), head=head)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": {"code": "NOT_FOUND", "message": f"unknown asset: {name}"}}, head=head)
            return

        if path.startswith(ENGINE_ASSET_PREFIX):
            name = path[len(ENGINE_ASSET_PREFIX):]
            if name in ENGINE_ASSETS:
                self._send_bytes(HTTPStatus.OK, _engine_asset_bytes(name), _media_type(name), head=head)
                return
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": {"code": "NOT_FOUND", "message": f"unknown engine asset: {name}"}},
                head=head,
            )
            return

        if path == "/api/health":
            ev = self.server.viewer_session.state.event_payload()
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "status": ev["status"],
                    "revision": ev["revision"],
                    "state_seq": ev["state_seq"],
                    "result_mode": ev["result_mode"],
                    "read_only": True,
                    "kit_version": KIT_VERSION,
                    "engine_version": self.server.engine_version_str,
                },
                head=head,
            )
            return

        if path == "/api/snapshot":
            self._send_envelope(self.server.viewer_session, None, head=head)
            return

        if path == "/api/scene-document":
            req_snap_id, req_rev, query_ok = self._parse_snapshot_query(parsed.query)
            if not query_ok:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": {"code": "INVALID_REVISION", "message": "rev query parameter must be an integer"}},
                    head=head,
                )
                return
            state = self.server.viewer_session.state
            if req_snap_id is not None or req_rev is not None:
                built, cur_id, cur_rev = self._cached(req_snap_id, req_rev)
                if built is None or built.scene_document is None:
                    self._send_superseded(
                        requested_snapshot_id=req_snap_id,
                        requested_revision=req_rev,
                        current_snapshot_id=cur_id,
                        current_revision=cur_rev,
                        head=head,
                    )
                    return
                doc_headers: tuple[tuple[str, str], ...] = (
                    ("X-Viewer-Revision", str(built.snapshot["revision"])),
                    ("X-Viewer-Snapshot-Id", str(built.snapshot["snapshot_id"])),
                )
                self._send_json(HTTPStatus.OK, built.scene_document, head=head, extra_headers=doc_headers)
                return

            doc, rev, snap_id = state.scene_document()
            if doc is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": {"code": "SCENE_UNAVAILABLE", "message": "no valid scene document available yet"}}, head=head)
                return
            doc_headers = (
                ("X-Viewer-Revision", str(rev)),
                ("X-Viewer-Snapshot-Id", snap_id or ""),
            )
            self._send_json(HTTPStatus.OK, doc, head=head, extra_headers=doc_headers)
            return

        if path == "/api/events":
            if head:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            self._serve_sse()
            return

        if path in ("/engine-view", "/engine-view/"):
            req_snap_id, req_rev, query_ok = self._parse_snapshot_query(parsed.query)
            if not query_ok:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": {"code": "INVALID_REVISION", "message": "rev query parameter must be an integer"}},
                    head=head,
                )
                return
            state = self.server.viewer_session.state
            if req_snap_id is not None or req_rev is not None:
                built, cur_id, cur_rev = state.get_cached_snapshot(snapshot_id=req_snap_id, revision=req_rev)
                if built is None or built.scene_document is None:
                    self._send_superseded(
                        requested_snapshot_id=req_snap_id,
                        requested_revision=req_rev,
                        current_snapshot_id=cur_id,
                        current_revision=cur_rev,
                        head=head,
                    )
                    return
            else:
                built, _cur_id, _cur_rev = state.get_cached_snapshot()
                if built is None or built.scene_document is None:
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": {"code": "SCENE_UNAVAILABLE", "message": "no valid scene document available yet"}},
                        head=head,
                    )
                    return
            exact_id = str(built.snapshot["snapshot_id"])
            exact_rev = str(built.snapshot["revision"])
            self._send_redirect(
                f"/engine-view/{quote(exact_id, safe='')}/",
                extra_headers=(
                    ("X-Viewer-Revision", exact_rev),
                    ("X-Viewer-Snapshot-Id", exact_id),
                ),
            )
            return

        if path.startswith("/engine-view/"):
            rest = path[len("/engine-view/"):]
            state = self.server.viewer_session.state
            if "/" in rest:
                raw_snap_id, asset = rest.split("/", 1)
                req_snap_id = unquote(raw_snap_id)
                asset = asset or "index.html"
                if asset not in ("index.html", "view.json"):
                    # The engine's code is served under /engine-assets/, never under a snapshot.
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": {"code": "NOT_FOUND", "message": f"unknown engine-view asset: {asset}"}},
                        head=head,
                    )
                    return
                built, cur_id, cur_rev = self._cached(req_snap_id)
                if built is None or built.scene_document is None:
                    self._send_superseded(
                        requested_snapshot_id=req_snap_id,
                        requested_revision=None,
                        current_snapshot_id=cur_id,
                        current_revision=cur_rev,
                        head=head,
                    )
                    return
                pinned_headers: tuple[tuple[str, str], ...] = (
                    ("X-Viewer-Revision", str(built.snapshot["revision"])),
                    ("X-Viewer-Snapshot-Id", str(built.snapshot["snapshot_id"])),
                )
                if asset == "index.html":
                    self._send_bytes(
                        HTTPStatus.OK,
                        _engine_index_html(),
                        "text/html; charset=utf-8",
                        head=head,
                        extra_headers=pinned_headers,
                    )
                    return
                self._send_json(HTTPStatus.OK, built.scene_document, head=head, extra_headers=pinned_headers)
                return

            # Unversioned page, scene and asset paths under /engine-view/ are never served.
            if rest in (*ENGINE_ASSETS, "index.html", "view.json"):
                self._send_json(
                    HTTPStatus.NOT_FOUND,
                    {
                        "error": {
                            "code": "NOT_FOUND",
                            "message": f"unversioned /engine-view/{rest} is not served; use /engine-view/<snapshot_id>/",
                        }
                    },
                    head=head,
                )
                return

            # Bare /engine-view/<snapshot_id> without trailing slash: validate cache before redirecting.
            req_snap_id = unquote(rest)
            built, cur_id, cur_rev = self._cached(req_snap_id)
            if built is None or built.scene_document is None:
                self._send_superseded(
                    requested_snapshot_id=req_snap_id,
                    requested_revision=None,
                    current_snapshot_id=cur_id,
                    current_revision=cur_rev,
                    head=head,
                )
                return
            exact_id = str(built.snapshot["snapshot_id"])
            exact_rev = str(built.snapshot["revision"])
            self._send_redirect(
                f"/engine-view/{quote(exact_id, safe='')}/",
                extra_headers=(
                    ("X-Viewer-Revision", exact_rev),
                    ("X-Viewer-Snapshot-Id", exact_id),
                ),
            )
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": {"code": "NOT_FOUND", "message": f"not found: {path}"}}, head=head)

    def do_GET(self) -> None:  # noqa: N802
        self._handle(head=False)

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle(head=True)

    def _refuse(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if 0 < length <= 65536:
            try:
                self.rfile.read(length)
            except OSError:
                pass
        self._send_json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            {"error": {"code": "METHOD_NOT_ALLOWED", "message": "local viewer is strictly read-only (GET/HEAD only)"}},
        )

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse  # noqa: N815

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class LocalViewerServer:
    """Loopback read-only HTTP + SSE server backed by a live ``ViewerSession``."""

    def __init__(
        self,
        session: ViewerSession,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        heartbeat_interval: float = 10.0,
        live_channel: str | Path | None = None,
        live_poll_interval: float = 0.1,
        stream_poll_interval: float = 0.4,
        live_lost_s: float | None = None,
        tree: str | Path | None = None,
        tree_poll_interval: float = 0.2,
        embed: embedding.EmbedConfig | None = None,
    ) -> None:
        if embed is not None and host != embedding.EMBED_HOST:
            raise SnapshotError("EMBED_HOST_INCOMPATIBLE", f"an embedded viewer binds only {embedding.EMBED_HOST}, "
                                f"refused host {host!r}", host=host)
        host_ok = validate_loopback_host(host)
        if not isinstance(port, int) or not (0 <= port <= 65535):
            raise SnapshotError("USAGE", f"--port must be an integer between 0 and 65535, got {port!r}")
        bind_host = "127.0.0.1" if host_ok == "localhost" else host_ok
        self.session = session
        try:
            self._httpd = _ViewerHTTPServer(
                (bind_host, port),
                _ViewerHandler,
                session=session,
                host_label=host_ok,
                heartbeat_interval=heartbeat_interval,
                exclusive=embed is not None,
            )
        except OSError as exc:
            if embed is None:
                raise
            # never retried with a hostname, a wildcard or IPv6: the embedded contract is IPv4 loopback
            raise SnapshotError("EMBED_BIND_FAILED", f"cannot bind the embedded viewer to {embedding.EMBED_HOST} "
                                f"port {port}: {exc.strerror or exc}; IPv4 loopback is required", host=bind_host,
                                port=port, errno=exc.errno) from None
        if embed is not None:
            bound = self._httpd.socket.getsockname()[:2]
            if bound[0] != embedding.EMBED_HOST:
                self._httpd.server_close()
                raise SnapshotError("EMBED_BIND_FAILED", f"the embedded viewer bound {bound[0]!r}, not "
                                    f"{embedding.EMBED_HOST}", host=bound[0])
            self._httpd.embed = embed
            self._httpd.instance_id = embed.instance_id
            self._httpd.security_headers = embedding.security_headers(COMMON_SECURITY_HEADERS, APP_CSP, embed)
            self._httpd.page_headers = embedding.page_headers(self._httpd.security_headers, embed)
        self.live_hub: LiveHub | None = None
        self.scoped_trees: ScopedTrees | None = None
        if tree is not None:
            from .tree_source import ScopedTrees, open_workspace_tree

            try:
                # the current requirement's tree, else the workspace-wide one (tree_source.workspace_tree)
                self.scoped_trees = ScopedTrees(open_workspace_tree(tree, poll_interval=tree_poll_interval))
            except Exception:
                self._httpd.server_close()
                raise
            self._httpd.scoped_trees = self.scoped_trees
        if live_channel is not None:
            from ..live.hub import LiveHub

            options: dict[str, Any] = {} if live_lost_s is None else {"lost_s": live_lost_s}
            self.live_hub = LiveHub(live_channel, session, poll_interval=live_poll_interval,
                                    stream_poll_interval=stream_poll_interval, **options)
            self._httpd.live_hub = self.live_hub
            if self.tree_source is not None:
                self.tree_source.attempts = self.live_hub.node_attempts
            if self.scoped_trees is not None:
                self.scoped_trees.links = self.live_hub.links
                # the runs in progress the tree shows on their solutions: the hub's own attempt documents
                self.scoped_trees.running = _hub_attempts(self.live_hub)
            self.live_hub.start()
        if self.scoped_trees is not None:
            self.scoped_trees.start()
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="os-optics-kit-viewer-http", daemon=True)
        self._thread.start()
        self._closed = False

    @property
    def tree_source(self) -> TreeSource | None:
        return self._httpd.tree_source

    @property
    def host(self) -> str:
        return self._httpd.host_label

    @property
    def port(self) -> int:
        return self._httpd.server_address[1]

    @property
    def url(self) -> str:
        return f"http://{_url_host(self.host)}:{self.port}/"

    def startup_info(self) -> dict[str, Any]:
        ev = self.session.state.event_payload()
        snap = self.session.state.envelope().get("snapshot") or {}
        info: dict[str, Any] = {
            "status": "READY",
            "url": self.url,
            "host": self.host,
            "port": self.port,
            "read_only": True,
            "revision": ev["revision"],
            "snapshot_id": ev["snapshot_id"],
            "result_mode": ev["result_mode"],
            "is_computed_result": ev["is_computed_result"],
            "freshness_state": ev["freshness_state"],
            "source": snap.get("source"),
            "endpoints": {
                "ui": self.url,
                "snapshot": f"{self.url}api/snapshot",
                "events": f"{self.url}api/events",
                "scene_document": f"{self.url}api/scene-document",
                "engine_view": f"{self.url}engine-view/",
                "health": f"{self.url}api/health",
            },
        }
        if self._httpd.embed is not None:
            info["embed"] = {"instance_id": self._httpd.embed.instance_id,
                             "parent_origins": list(self._httpd.embed.parent_origins)}
        if self.live_hub is not None:
            info["live"] = {"channel": self.live_hub.channel.as_posix(), "url": self.url}
            info["endpoints"].update({"audit": f"{self.url}audit", "live_state": f"{self.url}api/live/state"})
        if self.tree_source is not None:
            info["tree"] = {"workspace": self.tree_source.workspace.as_posix(),
                            "tree_seq": self.tree_source.tree_seq}
            info["endpoints"].update({"audit": f"{self.url}audit", "tree_state": f"{self.url}api/tree/state",
                                      "tree_nodes": f"{self.url}api/tree/nodes"})
        return info

    def open_browser(self) -> bool:
        try:
            return bool(webbrowser.open(self.url, new=2))
        except webbrowser.Error:
            return False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.scoped_trees is not None:
            self.scoped_trees.close()
        if self.tree_source is not None:
            self.tree_source.close()
        if self.live_hub is not None:
            self.live_hub.close()
        self.session.close()
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def __enter__(self) -> LocalViewerServer:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
