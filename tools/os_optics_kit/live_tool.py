"""Opt-in live telemetry for ``os-optics-kit view --live``: Project runs with a progress feed, kept as design cases.

Usage:
  os-optics-kit live run PROJECT.json --out-dir RUN [--case ID] [--case-title TEXT] [--version ID]
                         [--parent VERSION | --parent-project FILE | --root] [--keep-current] [--label TEXT]
                         [--agent NAME] [--session ID] [--channel DIR] [-- EXTRA ENGINE ARGS]
  os-optics-kit live case list [--channel DIR | --project P.json]
  os-optics-kit live case show CASE [--channel DIR | --project P.json]
  os-optics-kit live case current CASE VERSION [--channel DIR | --project P.json] [--agent NAME]
  os-optics-kit live case style CASE|P.json|RUN [auto|optical|bench] [--channel DIR | --project P.json]
  os-optics-kit live demo [DEMO ARGS]   (os-optics-kit live demo --help)

``live run`` runs ``os-optics project run PROJECT.json --out-dir RUN --progress json [EXTRA]`` and appends the
Engine's progress records to a live channel, a folder outside RUN that ``os-optics-kit view PROJECT.json --live``
reads. Its stdout is the run's own summary JSON, its exit code the run's exit code; on stderr one line
{"live": {"case", "version", "number", "parent", "parent_basis", "attempt", "created", "registered_bases",
"session", "channel"}} names what the run was recorded as. A run of a requirement also records "design", "variant"
and "solution" there, and when it finishes with a result it becomes a node of its solution: one more line on stderr,
{"node": {"node_id", "label", "solution", "requirement", "created"}}, names it (stdout stays the run's summary, byte for
byte as without a requirement). A run the design tree cannot record (a Project with configurations) is no node and
warns about nothing; a commit that fails prints one NODE_NOT_RECORDED warning, the exit code unchanged. Ctrl-C (or SIGTERM) stops the run as it stops ``os-optics project
run`` (exit 130). A run never waits on a viewer, and continues when the channel cannot be written.

The Engine runs the bytes the version records: a private copy of them (.NAME.live-*.json beside the Project,
removed when the Engine exits, its name shown as the Project's in what the Engine prints), so an edit of the file
during the run never reaches it. A folder that takes no new file runs the file itself, with a LIVE_INPUT_UNPINNED
warning; a run of other content is then told by a LIVE_INPUT_CHANGED warning, and ``live case show`` gives that
attempt the result "other-input" (else "recorded", "replaced" once another run moved into RUN, or "none"). One
live run at a time writes RUN: another is refused (RUN_DIR_BUSY); runs one after another may share it.

A design case (``--case ID``, [a-z0-9][a-z0-9._-]{0,63}) is one lens design: one tab of the broadcast, whatever the
file names of its Projects. Keep the same --case for every revision of a design. Each distinct Project content is a
version of the case (v1, v2, ... or ``--version ID``, the same grammar but not ending in .project); each run is an
attempt of its version. A new version's parent is ``--parent VERSION`` (an id or vN), the version holding the content
of ``--parent-project FILE``, none with ``--root``; else the version the ``os-optics-kit edit`` record beside the
Project (NAME.changes.json) started from (its base file is registered as a version first when the case does not
hold that content: BASE_REGISTERED; a base file that is gone takes a copy of the version of another case of the
requirement holding that content, parent_basis other-case; else it refuses: BASE_NOT_REGISTERED, declare the
parent), else the case's current version. Running a version makes it the case's
current version unless ``--keep-current``. ``--case-title`` names the case (default: the Project's folder for
project.json, else its file name); ``--label`` notes this run's version; ``--agent`` names the seat that started the
run (default: the OS_OPTICS_KIT_LIVE_AGENT environment variable). Names take 1 to 48 printable characters.
``--session`` names the conversation that publishes the run, an id [A-Za-z0-9][A-Za-z0-9._:-]{0,127} (default: the
OS_OPTICS_KIT_LIVE_SESSION environment variable, else the agent host's DSH_OSO_ROOT_SESSION_ID, else DSH_SESSION_ID,
else none): a viewer embedded for one conversation shows that conversation's cases as its own and every other result
as a reference. A new design takes its own ``--case``; reusing a case continues that design (CURRENT_FROM_OTHER_SESSION
warns when its current version came from another conversation).
``--stream-id`` and ``--project-name`` are kept as older names of ``--case`` and ``--case-title``. A run that names no
case joins the case its edit record's base belongs to, else a case named after the Project file and a hash of its path
(one per Project file, as before).
A process an OS Optics host bound to a requirement (DSH_OSO_DESIGN_ID, DSH_OSO_DESIGN_WORKSPACE, DSH_OSO_DESIGN_VARIANT)
records the requirement and its solution on its case, version and attempt and publishes into that workspace's channel
(.os-optics/live). Outside a host, a run of a Project in a workspace that has a current requirement records that
requirement and its current solution.

Examples (the stderr "live" line shows the version and attempt each run got):
  serial revisions with new file names, one case:
    os-optics-kit live run sonnar-1.json --out-dir runs/1 --case sonnar --case-title "Sonnar f/2.4"
    os-optics-kit edit sonnar-1.json --edits ops.json --out sonnar-2.json
    os-optics-kit live run sonnar-2.json --out-dir runs/2 --case sonnar          (v2, parent v1: edit record)
  retry (the same content again is another attempt of the same version):
    os-optics-kit live run sonnar-2.json --out-dir runs/2b --case sonnar         (v2 again, attempt 3)
  branch from an earlier version:
    os-optics-kit live run sonnar-f.json --out-dir runs/f --case sonnar --parent v1 --keep-current
    os-optics-kit live run sonnar-c.json --out-dir runs/c --case sonnar --parent-project sonnar-1.json
  parallel cases (one agent, several designs at once, each its own tab):
    os-optics-kit live run mwir.json --out-dir runs/mwir --case mwir --agent A1 &
    os-optics-kit live run zoom.json --out-dir runs/zoom --case zoom --agent A1 &
  history (versions, parents, attempts and results) and the current version:
    os-optics-kit live case list --project sonnar-1.json
    os-optics-kit live case show sonnar --project sonnar-1.json
    os-optics-kit live case current sonnar v1 --project sonnar-1.json

How the page draws a design (``live case style``): ``optical`` shows its optics, stops, light, planes and modelled
equipment alone; ``bench`` adds a table, rail, posts, holders and source housings, which no Project declares; ``auto``
(the setting of a design nobody chose one for) takes one of the two from the design's title, requirement and layout.
The command sets one design, named by its case, its Project file (also before its first run) or a run directory;
without a style it only reads. It prints {"case_id", "setting", "style", "why"} (``style``: the one drawn; ``why``: what
decided it), with "previous" (the setting before) when it set one. Pages that are open follow within a second. No
Project, hash, run or design node changes, and nothing is computed.

The channel: ``--channel DIR``; else the OS_OPTICS_KIT_LIVE_CHANNEL environment variable; else, for a Project in a
workspace (the nearest folder from the Project's folder up holding a workspace's records: ``.os-optics/current.json``,
``.os-optics/VERSION`` or ``.os-optics/designs/``), the
workspace's channel ``.os-optics/live``, which a run allowed to write only in its workspace (an agent's sandboxed shell)
can write; else the channel shared by every Project of one folder (a folder under your own cache folder named by a hash
of the Project's folder), which a folder keeps when a workspace is created around it later. So ``live run DIR/a.json`` and ``view DIR/b.json --live`` meet without options, and so do
any two Projects of one workspace. ``live case`` reads ``--channel DIR``, else the channel ``live run P.json`` uses for
``--project P.json``, else OS_OPTICS_KIT_LIVE_CHANNEL; it prints one JSON document on stdout; ``case list`` marks
``archived`` a case with no file newer than 12 hours (the viewer gives it no tab until its next run), and with
``--project`` names in ``earlier_channel`` the cache channel earlier kits used for that Project's folder when it exists
(read it with ``--channel``). ``case show ~ID`` shows a stream an earlier kit wrote.

Exit codes: ``live run``: the run's (0-3 and 130 as ``os-optics project run``); 4 refused input before anything
started (missing Project, invalid id or name, SESSION_INVALID, --out-dir and the channel nested, PARENT_NOT_FOUND, PARENT_IS_SELF,
VERSION_CONFLICT, BASE_NOT_REGISTERED, RUN_DIR_BUSY, USAGE, missing Engine), as a JSON error on stderr. ``live case``: 0, or 4 (CASE_NOT_FOUND,
VERSION_NOT_FOUND, VERSION_ID_INVALID, SCENE_STYLE_INVALID, USAGE, DELIVERY_DENIED: a team delivery closes the case to this session).
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import sys
from typing import Any

from .live.capture import AGENT_ENV, LiveRunError, clean_name, fitted_name, run_stream
from .live.registry import ChannelUnavailable
from .result_summary import ERROR_EXIT, ArgumentParser, error_document, exit_status

PROG = "os-optics-kit live"


def build_parser() -> argparse.ArgumentParser:
    parser = ArgumentParser(prog=PROG, description=__doc__.split("\n")[0] if __doc__ else "",
                            formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = parser.add_subparsers(dest="action", metavar="{run,case,demo}")
    examples = __doc__[__doc__.index("Examples"):__doc__.index("The channel:")] if __doc__ else ""
    run = sub.add_parser("run", help="run a Project with a progress feed for 'view --live'",
                         description="Run a Project with a progress feed for 'view --live' (extra Engine arguments "
                                     "after --).", formatter_class=argparse.RawDescriptionHelpFormatter,
                         epilog=examples)
    run.add_argument("project", type=Path, help="native Project JSON file")
    run.add_argument("--out-dir", type=Path, required=True, help="run directory (as os-optics project run)")
    run.add_argument("--channel", type=Path, default=None, help="live channel folder (default: "
                     "$OS_OPTICS_KIT_LIVE_CHANNEL, else the workspace's .os-optics/live, else shared by the Project's "
                     "folder)")
    run.add_argument("--case", default=None, help="design case id [a-z0-9][a-z0-9._-]{0,63}; keep it for every "
                     "revision of a design (default: the edit record's case, else from the Project's name and path)")
    run.add_argument("--stream-id", default=None, help="older name of --case")
    run.add_argument("--case-title", default=None, help="the case's display name (default on creation: the "
                     "Project's folder or file name)")
    run.add_argument("--project-name", default=None, help="older name of --case-title")
    run.add_argument("--version", default=None, help="id of this content's version (default: the version of the "
                     "same content, else v<N>)")
    run.add_argument("--parent", default=None, help="parent of a new version: a version id or vN")
    run.add_argument("--parent-project", type=Path, default=None, help="parent of a new version: the version of "
                     "this Project file's content")
    run.add_argument("--root", action="store_true", help="a new version without a parent")
    run.add_argument("--keep-current", action="store_true", help="leave the case's current version where it is")
    run.add_argument("--label", default=None, help="short note of this run's version (default: none)")
    run.add_argument("--agent", default=None, help="the seat (agent or worker) running it (default: "
                     "$OS_OPTICS_KIT_LIVE_AGENT)")
    run.add_argument("--session", default=None, help="the conversation publishing it (default: "
                     "$OS_OPTICS_KIT_LIVE_SESSION, else $DSH_OSO_ROOT_SESSION_ID, else $DSH_SESSION_ID)")
    case = sub.add_parser("case", help="list a channel's design cases, show one's versions, set its current version "
                          "or how the page draws it",
                          description="Design cases of a live channel (one JSON document on stdout).")
    case_sub = case.add_subparsers(dest="case_action", metavar="{list,show,current,style}")
    listing = case_sub.add_parser("list", help="every case of the channel")
    show = case_sub.add_parser("show", help="one case's versions, parents and attempts")
    show.add_argument("case", help="case id (~ID: a stream an earlier kit wrote)")
    current = case_sub.add_parser("current", help="set a case's current version")
    current.add_argument("case", help="case id")
    current.add_argument("version", help="version id or vN")
    current.add_argument("--agent", default=None, help="who sets it (default: $OS_OPTICS_KIT_LIVE_AGENT)")
    style = case_sub.add_parser("style", help="read or set how the page draws a design: as optics alone or on a bench")
    style.add_argument("case", help="case id, else a Project file or run directory of the design")
    style.add_argument("style", nargs="?", default=None, metavar="{auto,optical,bench}",
                       help="the setting to give it (default: only read it)")
    for each in (listing, show, current, style):
        each.add_argument("--channel", type=Path, default=None, help="live channel folder")
        each.add_argument("--project", type=Path, default=None, help="the channel 'live run' uses for this Project")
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


def _case_channel(args: argparse.Namespace) -> Path:
    """``--channel``, else the channel ``live run`` uses for ``--project`` (the environment's when it is set, else
    the Project folder's), else $OS_OPTICS_KIT_LIVE_CHANNEL, else the bound design's workspace channel; USAGE when
    nothing names one."""
    from .live.capture import resolve_design
    from .live.channel import default_channel, design_channel, env_channel

    if args.channel is not None and args.project is not None:
        raise LiveRunError("USAGE", "give --channel or --project, not both")
    if args.channel is not None:
        return args.channel.resolve()
    resolve_design()  # DESIGN_ID_INVALID as a refusal
    if args.project is not None:
        return default_channel(args.project)
    configured = env_channel() or design_channel()
    if configured is None:
        raise LiveRunError("USAGE", "name the channel: --channel DIR, --project P.json or the "
                           "OS_OPTICS_KIT_LIVE_CHANNEL environment variable")
    return configured


def _no_case(channel: Path, case: str) -> LiveRunError:
    from .live import registry

    known = [row["case_id"] for row in registry.case_list(channel)["cases"] if not row["legacy"]]
    return LiveRunError("CASE_NOT_FOUND", f"the channel has no case {case!r}", case=case, channel=channel.as_posix(),
                        cases=known[:50])


def _style(channel: Path, design: str, setting: str | None) -> dict[str, Any]:
    """Read or set the scene style of ``design``: a case of the channel, else a Project file or run directory."""
    from .live import registry, scene_style
    from .live.access import Access
    from .live.follow import valid_case_key

    path = None if valid_case_key(design) and registry._case_meta(channel, design) else Path(design)
    if path is not None and not path.exists():
        raise _no_case(channel, design)
    key = design if path is None else scene_style.design_key(channel, path)
    Access(channel).require(key)
    found = scene_style.describe(channel, key, path)
    if setting is None:
        return found
    scene_style.write_setting(channel, key, setting)
    return {**scene_style.describe(channel, key, path), "previous": found["setting"]}


def _case(args: argparse.Namespace) -> int:
    from .live import registry
    from .live.channel import earlier_channel

    if args.case_action is None:
        raise LiveRunError("USAGE", "choose an action: list, show, current or style (os-optics-kit live case --help)")
    if args.case_action == "style" and args.channel is None and args.project is None and os.path.exists(args.case):
        args.project = Path(args.case)  # a design named by its file: the channel that file's runs use
    channel = _case_channel(args)
    document: dict[str, Any] | None
    if args.case_action == "list":
        document = registry.case_list(channel)
        earlier = earlier_channel(args.project) if args.project is not None and args.channel is None else None
        if earlier is not None and earlier != channel:
            document["earlier_channel"] = earlier.as_posix()  # what earlier kits published for this folder
    elif args.case_action == "show":
        document = registry.case_tree(channel, args.case)
        if document is None and not args.case.startswith("~") and registry.legacy_stream(channel, args.case):
            document = registry.case_tree(channel, f"~{args.case}")  # a stream an earlier kit wrote
        if document is None:
            raise _no_case(channel, args.case)
    elif args.case_action == "style":
        document = _style(channel, args.case, args.style)
    else:
        agent = clean_name(args.agent, "--agent")
        if agent is None and (os.environ.get(AGENT_ENV) or "").strip():
            agent = fitted_name(os.environ[AGENT_ENV])
        document = registry.set_current(channel, args.case, args.version, agent)
    sys.stdout.write(json.dumps(document, ensure_ascii=True, indent=1) + "\n")
    sys.stdout.flush()
    return 0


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
        if args.action == "case":
            if engine_args:
                raise LiveRunError("USAGE", "live case takes no Engine arguments")
            return _case(args)
        if args.action != "run":
            raise LiveRunError("USAGE", "choose an action: run, case or demo (os-optics-kit live --help)")
        return run_stream(args.project, args.out_dir, channel=args.channel, case=args.case,
                          stream_id=args.stream_id, case_title=args.case_title, project_name=args.project_name,
                          version=args.version, parent=args.parent, parent_project=args.parent_project,
                          root=args.root, keep_current=args.keep_current, label=args.label, agent=args.agent,
                          session=args.session, engine_args=engine_args)
    except SystemExit as exc:
        return exit_status(exc)
    except LiveRunError as exc:
        return _error(exc.as_dict())
    except ChannelUnavailable as exc:  # a channel that cannot be written or locked (live case current)
        return _error({"code": "LIVE_CHANNEL_UNWRITABLE", "message": f"{type(exc).__name__}: {exc}"})
    except Exception as exc:  # noqa: BLE001 - every refusal is a JSON error with exit 4
        return _error(error_document(exc))


if __name__ == "__main__":
    raise SystemExit(main())
