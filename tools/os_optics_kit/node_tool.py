"""The design tree: record Projects as nodes with their metrics and evidence, branch, compare and check them out.

  os-optics-kit node commit P.json [--branch BRANCH] [--parent REF|HEAD|none]... [-m MSG]
                                   [--metrics M.json | --run RUN_DIR] [--artifact ROLE=FILE]... [--expect-head ID]
  os-optics-kit node log [REF] [--all] [--graph]
  os-optics-kit node show REF [--project]
  os-optics-kit node diff A B [--metrics-only]
  os-optics-kit node checkout REF --out P.json [--overwrite]
  os-optics-kit node ref BRANCH NODE [--expect OLD]
  os-optics-kit node gc [--dry-run] [--grace 1h]
  os-optics-kit node layout docked|floating|minimized [--reason TEXT]
  os-optics-kit node schema node|event|artifact|tree

The store is .os-optics/ in the workspace: --workspace DIR, else the nearest of the current directory and its
ancestors that holds one, else the current directory (only commit creates it). A REF is HEAD, a branch, a node id
or a unique node-id prefix (6+ hex), with an optional ~N (N first parents back). Branch names are lowercase.

A commit records the canonical Project (its osc1 hash), the change from its first parent, its FILE modulator
patterns (beside the Project file) and, with --run, the metrics of a saved run that is CURRENT for the Project
(the run's manifest, validation record and result are archived, so the evidence verifies after RUN_DIR is deleted).
Committing the same content to the same branch again returns the existing node. A commit or ref update whose
expected head (--expect-head / --expect, or the head the commit's parent was taken from) has moved is refused with
REF_CHANGED.

Output: one compact JSON document on stdout (exit 0); 'show --project' prints the Project and 'schema' the JSON
Schema (compact, sorted keys). A refusal prints {"error": {"code", "message", ...}} on stderr and exits 4.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
from pathlib import Path
import re
from typing import Any, Callable

from . import workflow_common as wc
from .result_summary import exit_status

_DURATION = re.compile(r"([0-9]+(?:\.[0-9]*)?|\.[0-9]+)([smhd]?)")
_UNIT_S = {"": 1.0, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}


def grace_seconds(text: str) -> float:
    """``90s``, ``30m``, ``1h``, ``2d`` or plain seconds."""
    match = _DURATION.fullmatch(text.strip().lower())
    if match is None:
        raise ValueError(f"invalid duration {text!r}: use 90s, 30m, 1h, 2d or seconds")
    return float(match.group(1)) * _UNIT_S[match.group(2)]


def build_parser() -> argparse.ArgumentParser:
    parser = wc.ArgumentParser(prog="os-optics-kit node", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True,
                                     metavar="{commit,log,show,diff,checkout,ref,gc,layout,schema}")

    def sub(name: str, help_text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text, description=help_text)
        command.add_argument("--workspace", type=Path, metavar="DIR", help="the directory holding .os-optics/ "
                             "(default: the nearest of the current directory and its ancestors that holds one)")
        return command

    commit = sub("commit", "record a Project as a node and move a branch to it")
    commit.add_argument("project", type=Path, metavar="P.json")
    commit.add_argument("--branch", metavar="BRANCH", help="the branch to move (default: the branch HEAD names)")
    commit.add_argument("--parent", action="append", metavar="REF|HEAD|none", help="a parent (repeatable; default "
                        "the branch's head, else HEAD's node; 'none' makes a root)")
    commit.add_argument("-m", "--message", metavar="MSG")
    # --metrics and --run are exclusive: the API refuses both (ARGUMENTS_INVALID)
    commit.add_argument("--metrics", type=Path, metavar="M.json", help="metrics computed for this Project: "
                        '{"project_hash": ..., "metrics": [{id, value, unit, ...}]}')
    commit.add_argument("--run", type=Path, metavar="RUN_DIR", help="a saved run CURRENT for this Project: its "
                        "target metrics, with the run's files archived as evidence (not with --metrics)")
    commit.add_argument("--artifact", action="append", default=[], metavar="ROLE=FILE", help="archive FILE with "
                        "ROLE (a-z, 0-9, '_', '.', '-'); repeatable")
    commit.add_argument("--expect-head", metavar="ID", help="refuse (REF_CHANGED) unless the branch head is this "
                        "node ('none': the branch must not exist)")

    log = sub("log", "nodes reachable from a ref, children before parents")
    log.add_argument("ref", nargs="?", default="HEAD", metavar="REF")
    log.add_argument("--all", action="store_true", help="from every branch and HEAD")
    log.add_argument("--graph", action="store_true", help="add edges, refs and head")

    show = sub("show", "a node with its refs and the verification of everything it references")
    show.add_argument("ref", metavar="REF")
    show.add_argument("--project", action="store_true", help="print the node's Project instead")

    diff = sub("diff", "Project changes, metrics and artifacts from node A to node B")
    diff.add_argument("a", metavar="A")
    diff.add_argument("b", metavar="B")
    diff.add_argument("--metrics-only", action="store_true", help="leave the Project changes out")

    checkout = sub("checkout", "write a node's Project (and its resources beside it), verified, and move HEAD")
    checkout.add_argument("ref", metavar="REF")
    checkout.add_argument("--out", type=Path, required=True, metavar="P.json")
    checkout.add_argument("--overwrite", action="store_true", help="replace an existing file with other content")

    ref = sub("ref", "point a branch at a node")
    ref.add_argument("branch", metavar="BRANCH")
    ref.add_argument("node", metavar="NODE")
    ref.add_argument("--expect", metavar="OLD", help="refuse (REF_CHANGED) unless the branch is at OLD ('none': it "
                     "must not exist)")

    gc = sub("gc", "remove unreachable nodes, objects and artifacts older than the grace period")
    gc.add_argument("--dry-run", action="store_true", help="only report what would be removed")
    gc.add_argument("--grace", type=grace_seconds, default=3600.0, metavar="DURATION",
                    help="keep anything newer than this (90s, 30m, 1h, 2d or seconds; default 1h)")

    layout = sub("layout", "journal a ui.layout hint for a workbench showing the conversation (changes no ref)")
    layout.add_argument("chat_mode", choices=("docked", "floating", "minimized"), metavar="docked|floating|minimized")
    layout.add_argument("--reason", metavar="TEXT", help="why, one line of at most 200 characters")

    schema = sub("schema", "print a JSON Schema of the store")
    schema.add_argument("name", choices=("node", "event", "artifact", "tree"))
    return parser


def _dispatch(args: argparse.Namespace) -> Any:
    from . import tree

    workspace = args.workspace
    if args.command == "commit":
        return tree.commit(args.project, workspace=workspace, branch=args.branch, parents=args.parent,
                           message=args.message, metrics=args.metrics, run=args.run, artifacts=args.artifact,
                           expect_head=args.expect_head)
    if args.command == "log":
        return tree.log(args.ref, all=args.all, graph=args.graph, workspace=workspace)
    if args.command == "show":
        return tree.show(args.ref, project=args.project, workspace=workspace)
    if args.command == "diff":
        return tree.diff(args.a, args.b, metrics_only=args.metrics_only, workspace=workspace)
    if args.command == "checkout":
        return tree.checkout(args.ref, args.out, overwrite=args.overwrite, workspace=workspace)
    if args.command == "ref":
        return tree.set_ref(args.branch, args.node, expect=args.expect, workspace=workspace)
    if args.command == "gc":
        return tree.gc(dry_run=args.dry_run, grace_s=args.grace, workspace=workspace)
    if args.command == "layout":
        return tree.layout(args.chat_mode, reason=args.reason, workspace=workspace)
    return tree.schema(args.name)


def _emit_document(produce: Callable[[], Any]) -> int:
    """``wc.emit`` for a command whose output is a document of its own (a Project, a schema): errors and exit codes
    as every tool, the document printed as compact JSON with sorted keys."""
    holder: dict = {}

    def workflow() -> dict:
        holder["document"] = produce()
        return {"status": "COMPLETED"}

    with contextlib.redirect_stdout(io.StringIO()):  # emit's own {"status"} line
        code = wc.emit(workflow)
    if code == 0:
        print(json.dumps(wc.json_safe(holder["document"]), sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                         allow_nan=False))
    return code


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:  # --help
        return exit_status(exc)
    except ValueError as exc:  # a usage error: refused like every tool's (exit 4)
        error = exc

        def refuse() -> dict:
            raise error

        return wc.emit(refuse)
    if args.command == "schema" or (args.command == "show" and args.project):
        return _emit_document(lambda: _dispatch(args))
    return wc.emit(lambda: _dispatch(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
