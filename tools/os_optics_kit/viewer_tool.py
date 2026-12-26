"""Local read-only live viewer for native OS Optics Projects and saved run directories.

Usage:
  os-optics-kit view PATH [--host 127.0.0.1] [--port 0]
                          [--project PROJECT.json] [--run RUN_DIR]
                          [--configuration ID] [--poll-interval 0.4]
                          [--no-open] [--evaluate] [--once]
                          [--live [--channel DIR]] [--tree [DIR]]
                          [--embed [--parent-origin ORIGIN ...] [--endpoint-file FILE] [--ensure]]

PATH is a native Project JSON file or a saved run directory written by ``os-optics project run``.
The viewer is strictly read-only: it binds loopback only, serves GET/HEAD only, and never modifies
input files.

A Project file with no ``--run`` shows a nominal geometry preview (never presented as a computed
optical result). Pass ``--run RUN_DIR`` to view a saved run alongside its Project with live
freshness checking, or pass ``--evaluate`` to perform one explicit local evaluation into a
temporary directory (without rewriting the input Project and without re-running on file edits).

When serving, prints one compact JSON startup record on stdout, opens the default browser unless
``--no-open`` is set, live-follows updates over Server-Sent Events, and stops cleanly on Ctrl-C /
SIGTERM (Windows: also Ctrl-Break). Pass ``--once`` to print one snapshot envelope JSON on stdout and exit without serving.
In that envelope, "status", "exit_code" and "scene_available" describe the viewer. Check the snapshot's
"result_mode", "execution", "target_summary", "quantities" and "notices" for the optical result.

``--live`` serves the broadcast page at / and the classic page at /audit (``/audit?stream=CASE/N`` for one attempt
of a design case, ``?stream=CASE`` for the attempt the case shows; an id that names no case, an earlier kit's stream
``~ID``), and follows the live channel that ``os-optics-kit live run`` writes: ``--channel DIR``, else the folder in
the environment variable OS_OPTICS_KIT_LIVE_CHANNEL, else the channel ``live run`` uses for PATH (for a run directory,
for --project, else for a file in the run directory's parent): its workspace's ``.os-optics/live`` when it lies in a
workspace with a design tree, else the channel of its folder (which the folder keeps when a workspace is created
around it while this Viewer follows it). PATH is the home scene shown before any attempt starts.
The startup record then holds "live": {"channel", "url"}.

``--tree [DIR]`` adds the read-only design tree (``os-optics-kit node``) of the workspace DIR (default: the bound
workspace under a host; else the nearest workspace from PATH's folder, a folder whose ``.os-optics/`` holds a
requirement, a current requirement or the workspace-wide tree; else the workspace of the current directory). It opens
the current requirement's tree, else the workspace-wide tree, else the newest requirement's; a workspace with no tree
yet is refused with TREE_NOT_FOUND and the step that makes its first node: ``/api/tree/state``,
``/refs``, ``/nodes?after_seq=&branch=&limit=``, ``/node/<id>`` (its render source and run status),
``/node/<id>/scene|snapshot`` and ``/artifact/<sha256>``; tree changes on ``/api/events`` (``tree`` events with
``tree_seq``) and in ``/api/live/state``; ``/audit?node=<id>`` opens a node in the classic page. Selecting a node never
moves a ref or HEAD. Write ``--tree`` after PATH (or ``--tree=DIR``). The startup record then holds "tree".
``--embed`` serves the Viewer for an OS Optics workbench iframe (docs/en/viewer-embedding.md): it binds an explicit
IPv4 socket at 127.0.0.1 (port 0 unless --port), sends ``frame-ancestors`` for the approved parent origins
(``--parent-origin``, repeatable; default only DSH Desktop's exact dsh-app://app, so a Web workbench passes its
exact origin such as http://127.0.0.1:5173; the scheme source dsh-app: is still accepted for older launchers) instead of X-Frame-Options, answers the parent's postMessage identity challenge, and publishes
an owner-only endpoint descriptor (``--endpoint-file``, default .os-optics/run/viewer.json in the workspace: that of
--tree when given, else that of PATH) with a per-instance secret once it is ready; a ``:*`` parent origin prints a
JSON warning line on stderr. It never opens a browser (--embed implies --no-open). Any --host but
127.0.0.1, a failed IPv4 loopback bind or a descriptor that cannot be kept private exits 4 before a descriptor is
published; a failed start removes a descriptor whose viewer is dead. ``--ensure`` first reuses a running Viewer of the
same workspace, design tree (--tree) and input (PATH, --project, --run, --configuration, --live, --evaluate) when
its authenticated health check passes (prints its record with "reused": true and exits 0), else starts one with a new identity.

Exit codes: 0 clean stop or snapshot printed, 4 invalid input, refused host, or missing engine.
"""

from __future__ import annotations

import argparse
import contextlib
import math
from pathlib import Path
import signal
import sys
import threading
import time
from typing import Any

from . import _output
from ._engine import require_engine
from .interop import json_safe
from .result_summary import ArgumentParser, ERROR_EXIT, error_document, exit_status, json_cli_stdout

PROG = "os-optics-kit view"


def build_parser() -> argparse.ArgumentParser:
    parser = ArgumentParser(
        prog=PROG,
        description=__doc__.split("\n")[0] if __doc__ else "",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("path", type=Path, help="Native Project JSON file or saved local run directory")
    parser.add_argument("--host", default=None, help="Loopback bind host (127.0.0.1, localhost, ::1; default 127.0.0.1; "
                        "--embed accepts only 127.0.0.1)")
    parser.add_argument("--port", type=int, default=0, help="Loopback TCP port (default: 0 for an ephemeral free port)")
    parser.add_argument("--project", type=Path, default=None, help="Optional Project JSON file for freshness tracking when PATH is a run directory")
    parser.add_argument("--run", type=Path, default=None, help="Optional saved run directory when PATH is a Project JSON file")
    parser.add_argument("--configuration", default=None, help="Configuration ID when viewing a multi-configuration run directory")
    parser.add_argument("--poll-interval", type=float, default=0.4, help="Live-follow poll interval in seconds (default: 0.4)")
    parser.add_argument("--no-open", action="store_true", help="Do not open the default web browser automatically")
    parser.add_argument(
        "--evaluate",
        action="store_true",
        help="Explicit one-shot local evaluation for a Project JSON with no --run (writes to a temporary directory; never modifies input or auto-reruns on edits)",
    )
    parser.add_argument("--live", action="store_true",
                        help="broadcast mode: follow the live channel of 'os-optics-kit live run' "
                             "(classic page at /audit)")
    parser.add_argument("--channel", type=Path, default=None,
                        help="live channel folder (with --live; default: $OS_OPTICS_KIT_LIVE_CHANNEL, else the "
                             "workspace's .os-optics/live, else the channel of PATH's folder)")
    parser.add_argument("--tree", nargs="?", const="", default=None, metavar="DIR",
                        help="read-only design tree of workspace DIR (default: the bound workspace, else the nearest "
                             "workspace from PATH's folder, else from the current directory): the current "
                             "requirement's tree, else the workspace-wide one, else the newest requirement's; "
                             "/audit?node=<id> opens a node")
    parser.add_argument("--embed", action="store_true",
                        help="serve for an OS Optics workbench iframe: IPv4 127.0.0.1 only, frame-ancestors for the "
                             "approved parent origins, postMessage identity bridge and an endpoint descriptor")
    parser.add_argument("--parent-origin", action="append", default=None, metavar="ORIGIN",
                        help="with --embed: an approved parent origin, the exact http://127.0.0.1:PORT or "
                             "http://localhost:PORT of a Web workbench (a :* port admits every port of that host), "
                             "another http(s)://HOST[:PORT], the exact dsh-app://app, or the legacy dsh-app: "
                             "(repeatable; replaces the default dsh-app://app)")
    parser.add_argument("--endpoint-file", type=Path, default=None, metavar="FILE",
                        help="with --embed: the endpoint descriptor (default: .os-optics/run/viewer.json in the "
                             "workspace of --tree, else of PATH)")
    parser.add_argument("--ensure", action="store_true",
                        help="with --embed: reuse a healthy, authenticated viewer of the same workspace, design "
                             "tree and input, else start one")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Build one snapshot envelope, print compact JSON to stdout, and exit without starting an HTTP server",
    )
    return parser


def _print_json_error(exc: Exception) -> None:
    error = exc.as_dict() if hasattr(exc, "as_dict") and callable(exc.as_dict) else error_document(exc)
    _output.print_json({"error": json_safe(error)}, sys.stderr)


def _warn_wildcard_parents(launch: Any) -> None:
    """One JSON warning line on stderr when a ``:*`` parent origin admits every loopback page of a host."""
    warning = launch.wildcard_warning()
    if warning is not None:
        _output.print_json({"warning": warning}, sys.stderr)


#: The signals that stop a Viewer cleanly. SIGBREAK (Windows: Ctrl-Break) is the one a process in a group of its own
#: can be sent there.
STOP_SIGNALS = ("SIGINT", "SIGTERM", "SIGBREAK")
#: How often a serving Viewer looks whether it was asked to stop (a signal also cuts its sleep short).
STOP_POLL_S = 0.1


@contextlib.contextmanager
def _stop_signals(stop_event: threading.Event) -> Any:
    """While open, the ``STOP_SIGNALS`` set ``stop_event`` (main thread only; the handlers before are restored on
    exit). Opened before the endpoint descriptor is published (kit#335), and so before the startup line is printed: a
    host may stop the Viewer the moment it finds that descriptor or reads that line, and a SIGTERM with its default
    action then would end the process without retracting the descriptor."""

    previous: dict[int, Any] = {}

    def _handle_signal(_signum: int, _frame: Any) -> None:
        stop_event.set()

    try:
        if threading.current_thread() is threading.main_thread():
            for name in STOP_SIGNALS:
                signum = getattr(signal, name, None)
                if signum is not None:
                    previous[signum] = signal.signal(signum, _handle_signal)
        yield
    finally:
        for signum, handler in previous.items():
            if handler is not None:
                signal.signal(signum, handler)


def _wait_until_stopped(stop_event: threading.Event) -> None:
    with _stop_signals(stop_event):
        try:
            # Polled, never ``stop_event.wait()`` (kit#337): the stop signals' handler sets the event in this thread,
            # and a signal that lands while ``wait()`` holds the event's lock waits in the handler for that lock
            # forever: the Viewer hangs, is killed, and leaves its descriptor behind.
            while not stop_event.is_set():
                time.sleep(STOP_POLL_S)
        except KeyboardInterrupt:
            stop_event.set()


def _open_channel(channel: Path, spec: Any, *, default: bool) -> None:
    """The live channel of a Viewer that serves (a start that fails marks none): it exists from now on, so the work
    of any agent here is fed to it (the Engine's monitor provider, ``live.provider``), not only ``live run``.
    ``default``: a folder's cache channel this Viewer follows stays the folder's channel when a workspace is created
    around the folder while it runs (the first ``node commit``), so later runs still reach it."""
    from .live.channel import keep_folder_channel, make_channel

    with contextlib.suppress(OSError):
        if default:
            keep_folder_channel(channel, spec.project_path or spec.input_path)
    with contextlib.suppress(OSError):
        make_channel(channel)


def _tree_workspace(value: str, spec: Any) -> Path:
    """The workspace of ``--tree``: DIR; else, in a process a host bound to a requirement, the binding's workspace;
    else the nearest of PATH's folder and its ancestors that holds a workspace's records (``design_scope.is_workspace``:
    ``.os-optics/current.json``, the workspace-wide tree ``.os-optics/VERSION`` or requirements
    ``.os-optics/designs/``; a workspace whose first run or ``node commit`` started a requirement has only those),
    else the workspace of the current directory (``design_scope.unbound_workspace``). Validated now, creating
    nothing, by the tree the viewer opens (``viewer.tree_source.workspace_tree``: the current requirement's, else
    the workspace-wide one, else the newest requirement's): a folder with no tree at all is refused with
    ``TREE_NOT_FOUND`` and the step that makes its first node, a tree of a later kit with
    ``TREE_VERSION_UNSUPPORTED``."""
    from . import design_scope
    from .tree import store as tree_store
    from .viewer.tree_source import open_store_at, workspace_tree

    if value:
        workspace = Path(value).resolve()
    else:
        binding = design_scope.current()
        if binding is not None:
            workspace = design_scope.bound_workspace(binding).resolve()
        else:
            start = Path(spec.project_path or spec.input_path).resolve()
            start = start if start.is_dir() else start.parent
            workspace = next((folder for folder in (start, *start.parents) if design_scope.is_workspace(folder)),
                             None) or design_scope.unbound_workspace(None).resolve()
    root, _design = workspace_tree(workspace)
    open_store_at(root if root is not None else workspace / tree_store.STORE_DIR, workspace)  # its VERSION
    return workspace


def main(argv: list[str] | None = None) -> int:
    stopped = threading.Event()
    with contextlib.ExitStack() as stop_handling:  # the stop signals, from before the descriptor is published
        return _main(argv, stopped, stop_handling)


def _main(argv: list[str] | None, stopped: threading.Event, stop_handling: contextlib.ExitStack) -> int:
    stdout = sys.stdout
    launch = None
    server = None
    try:
        with json_cli_stdout(), contextlib.ExitStack() as stack:
            args = build_parser().parse_args(argv)
            from .viewer.server import LocalViewerServer, validate_loopback_host
            from .viewer.snapshot import SnapshotError, resolve_target
            from .viewer.watcher import ViewerSession

            # Validate engine-independent CLI arguments and input paths BEFORE requiring os-optics.
            from .viewer.endpoint import EmbeddedLaunch

            launch = EmbeddedLaunch.from_args(args)  # None without --embed; refuses --embed options alone
            host = launch.host if launch is not None else validate_loopback_host(args.host or "127.0.0.1")
            if not (0 <= args.port <= 65535):
                raise SnapshotError("USAGE", f"--port must be an integer between 0 and 65535, got {args.port!r}")
            if not math.isfinite(args.poll_interval) or args.poll_interval <= 0:
                raise SnapshotError("USAGE", "--poll-interval must be a positive number of seconds")
            spec = resolve_target(
                args.path,
                project=args.project,
                run=args.run,
                configuration=args.configuration,
            )
            if args.channel is not None and not args.live:
                raise SnapshotError("USAGE", "--channel can only be used with --live")
            if args.live and args.once:
                raise SnapshotError("USAGE", "--live serves a broadcast and cannot be combined with --once")
            live_channel = None
            if args.live:
                from .live.channel import default_channel

                if args.channel is not None:
                    live_channel = args.channel.resolve()
                else:
                    # $OS_OPTICS_KIT_LIVE_CHANNEL when set; else the workspace's channel, else the folder's; a run
                    # directory stands where its Project would (in its parent folder).
                    live_channel = default_channel(spec.project_path or spec.input_path)
            tree_workspace = None
            if args.tree is not None:
                if args.once:
                    raise SnapshotError("USAGE", "--tree serves the design tree and cannot be combined with --once")
                tree_workspace = _tree_workspace(args.tree, spec)
            if launch is not None:
                # the workspace (and so the default descriptor) is the tree's when --tree is given, else PATH's
                launch.resolve(args.path, tree_workspace)
            if args.evaluate:
                if spec.kind != "project":
                    raise SnapshotError("USAGE", "--evaluate can only be used with a Project JSON file (not a run directory)")
                if spec.run_dir is not None:
                    raise SnapshotError("USAGE", "--evaluate cannot be combined with --run")

            require_engine()
            if launch is not None:
                from .viewer.endpoint import input_record

                # held until the descriptor is published: a second --ensure start waits, then reuses this one; a
                # failed start retracts a dead descriptor under it
                stack.enter_context(launch.locked(channel=live_channel,
                                                  input_spec=input_record(spec, live=args.live,
                                                                          evaluate=args.evaluate)))
                reused = launch.reusable_record() if args.ensure else None
                if reused is not None:
                    if live_channel is not None:
                        _open_channel(live_channel, spec, default=args.channel is None)
                    _warn_wildcard_parents(launch)
                    _output.print_json(json_safe(reused), stdout)
                    return 0
            if live_channel is not None and args.evaluate:  # its own evaluation is fed to a channel that exists
                from .live.channel import make_channel

                with contextlib.suppress(OSError):
                    make_channel(live_channel)
            session = ViewerSession(
                spec,
                poll_interval=args.poll_interval,
                evaluate=args.evaluate,
            )
            try:
                session.load_initial()
                if args.once:
                    envelope = session.state.envelope({"read_only": True, "once": True})
                    session.close()
                    payload = {**envelope, "exit_code": 0,
                               "scene_available": bool((envelope.get("snapshot") or {}).get("scene"))}
                else:
                    session.start()
                    live_options: dict[str, Any] = {}
                    if live_channel is not None:
                        from .live.hub import lost_s_from_env

                        live_options["live_lost_s"] = lost_s_from_env()
                    if launch is not None:
                        live_options["embed"] = launch.config
                    server = LocalViewerServer(session, host=host, port=args.port, live_channel=live_channel,
                                               tree=tree_workspace, **live_options)
                    # Before the descriptor is published (kit#335): a host that finds this Viewer by it and stops
                    # it before the startup line is printed stops it cleanly, its descriptor retracted.
                    stop_handling.enter_context(_stop_signals(stopped))
                    payload = server.startup_info()
                    if launch is not None:
                        payload = launch.publish(server, payload)  # closes the server if it cannot publish
                    if live_channel is not None:
                        _open_channel(live_channel, spec, default=args.channel is None)
            except Exception:
                if server is not None:
                    server.close()
                session.close()
                raise  # a published descriptor is retracted as the start lock is left (``EmbeddedLaunch.locked``)
    except SystemExit as exc:
        return exit_status(exc)
    except Exception as exc:  # noqa: BLE001
        _print_json_error(exc)
        return ERROR_EXIT

    if args.once:
        _output.print_json(json_safe(payload), allow_nan=False)
        return 0

    assert server is not None
    try:  # the stop signals are this Viewer's already: a stop that follows the startup line at once is a clean stop
        if launch is not None:
            _warn_wildcard_parents(launch)
        _output.print_json(json_safe(payload), allow_nan=False)
        if not args.no_open and launch is None:  # --embed implies --no-open: the workbench frames the viewer
            server.open_browser()
        _wait_until_stopped(stopped)
    finally:
        if launch is not None:
            launch.retract()
        server.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
