"""Opt-in live telemetry for ``os-optics-kit view --live``: a Project run with a progress feed, and a demo broadcast.

Usage:
  os-optics-kit live run PROJECT.json --out-dir RUN [--channel DIR] [--stream-id ID] [--label TEXT]
                         [--agent NAME] [--project-name TEXT] [-- EXTRA ENGINE ARGS]
  os-optics-kit live demo [DEMO ARGS]   (os-optics-kit live demo --help)

``live run`` runs ``os-optics project run PROJECT.json --out-dir RUN --progress json [EXTRA]`` and appends the
Engine's progress records to a live channel, a folder outside RUN that ``os-optics-kit view PROJECT.json --live``
reads. Its stdout is the run's own summary JSON, its exit code the run's exit code; nothing about progress is
printed. Ctrl-C (or SIGTERM) stops the run as it stops ``os-optics project run`` (exit 130). A run never waits on a
viewer, and continues when the channel cannot be written.

The default channel is shared by every Project of one folder (a folder under your own cache folder named by
a hash of the Project's folder), so ``live run DIR/a.json`` and ``view DIR/b.json --live`` meet without options;
``--channel DIR`` on both overrides it. The default stream id is the Project's name and a short hash of its path;
each run of a stream is a new attempt. A Project written by ``os-optics-kit edit`` carries its edit
(``NAME.changes.json``) into the stream. ``--agent`` names the seat that started the run (default: the
OS_OPTICS_KIT_LIVE_AGENT environment variable), so the broadcast shows who works on what; ``--project-name`` groups
variants of one design (default: the Project's folder for project.json, else its file name). Names given take 1 to 48
printable characters; default names are shortened to fit.

Exit codes: the run's (0-3 and 130 as ``os-optics project run``); 4 refused input (missing Project, invalid stream
id or name, --out-dir and the channel nested, missing Engine), as a JSON error on stderr.
"""

from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
import sys

from .live.capture import LiveRunError, run_stream
from .result_summary import ERROR_EXIT, ArgumentParser, error_document, exit_status

PROG = "os-optics-kit live"


def build_parser() -> argparse.ArgumentParser:
    parser = ArgumentParser(prog=PROG, description=__doc__.split("\n")[0] if __doc__ else "",
                            formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = parser.add_subparsers(dest="action", metavar="{run,demo}")
    run = sub.add_parser("run", help="run a Project with a progress feed for 'view --live'",
                         description="Run a Project with a progress feed for 'view --live' (extra Engine arguments "
                                     "after --).")
    run.add_argument("project", type=Path, help="native Project JSON file")
    run.add_argument("--out-dir", type=Path, required=True, help="run directory (as os-optics project run)")
    run.add_argument("--channel", type=Path, default=None, help="live channel folder (default: shared by the "
                     "Project's folder)")
    run.add_argument("--stream-id", default=None, help="stream id [a-z0-9][a-z0-9._-]{0,63} (default: from the "
                     "Project's name and path)")
    run.add_argument("--label", default=None, help="short workstream label (default: the Project name)")
    run.add_argument("--agent", default=None, help="the seat (agent or worker) running it (default: "
                     "$OS_OPTICS_KIT_LIVE_AGENT)")
    run.add_argument("--project-name", default=None, help="the design it works on (default: the Project's folder "
                     "or file name)")
    sub.add_parser("demo", help="a demo broadcast of several live runs (os-optics-kit live demo --help)",
                   add_help=False)
    return parser


def _error(payload: dict) -> int:
    print(json.dumps({"error": payload}, ensure_ascii=True, separators=(",", ":")), file=sys.stderr, flush=True)
    return ERROR_EXIT


def _demo(argv: list[str]) -> int:
    try:
        demo = importlib.import_module(".live.demo", __package__)
    except ModuleNotFoundError as exc:
        if exc.name not in (f"{__package__}.live.demo",):
            raise
        return _error({"code": "LIVE_DEMO_UNAVAILABLE", "message": "the live demo is not part of this installation"})
    return int(demo.main(argv) or 0)


def main(argv: list[str] | None = None) -> int:
    args_in = list(sys.argv[1:] if argv is None else argv)
    if args_in[:1] == ["demo"]:
        return _demo(args_in[1:])
    # Everything after the first "--" goes to the Engine unchanged.
    engine_args: list[str] = []
    if "--" in args_in:
        cut = args_in.index("--")
        args_in, engine_args = args_in[:cut], args_in[cut + 1:]
    try:
        args = build_parser().parse_args(args_in)
        if args.action != "run":
            raise LiveRunError("USAGE", "choose an action: run or demo (os-optics-kit live --help)")
        return run_stream(args.project, args.out_dir, channel=args.channel, stream_id=args.stream_id,
                          label=args.label, agent=args.agent, project_name=args.project_name,
                          engine_args=engine_args)
    except SystemExit as exc:
        return exit_status(exc)
    except LiveRunError as exc:
        return _error(exc.as_dict())
    except Exception as exc:  # noqa: BLE001 - every refusal is a JSON error with exit 4
        return _error(error_document(exc))


if __name__ == "__main__":
    raise SystemExit(main())
