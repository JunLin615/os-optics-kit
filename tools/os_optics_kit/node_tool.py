"""The design tree of a requirement: record Projects as nodes of a solution with their metrics and evidence, start
and mark solutions, compare, verify and check out nodes.

  os-optics-kit node commit P.json [--branch SOLUTION] [--parent REF|HEAD|none]... [-m MSG]
                                   [--metrics M.json | --run RUN_DIR] [--artifact ROLE=FILE]... [--expect-head ID]
                                   [--no-mark] [--mark delivery]
                                   [--prescription FILE [--physical-parent SHA256]... [--architecture LABEL]]
  os-optics-kit node portfolio {init,add,remove,replace,restore,list,snapshot,close,event,export,replay}
  os-optics-kit node lineage
  os-optics-kit node status [--solution NAME]
  os-optics-kit node solution start NAME [--from REF|requirement] [--title T]
  os-optics-kit node solution list
  os-optics-kit node solution status NAME active|abandoned|chosen [--reason TEXT]
  os-optics-kit node solution title NAME TITLE
  os-optics-kit node mark REF milestone|delivery [-m MSG]
  os-optics-kit node unmark REF milestone|delivery
  os-optics-kit node verify [REF] [--solution NAME] [--no-engine] [--all-nodes] [--repair]
  os-optics-kit node reproduce REF [--keep DIR]
  os-optics-kit node log [REF] [--all] [--graph] [--limit N]
  os-optics-kit node show REF [--project]
  os-optics-kit node diff A B [--metrics-only]
  os-optics-kit node checkout REF --out P.json [--overwrite]
  os-optics-kit node ref BRANCH NODE [--expect OLD]
  os-optics-kit node gc [--dry-run] [--grace 1h]
  os-optics-kit node layout docked|floating|minimized [--reason TEXT]
  os-optics-kit node schema node|event|artifact|tree

A requirement owns one tree; a solution is a named line of nodes in it (a solution and its branch are one thing); a
node is one recorded state: the Project, its metrics and evidence, its parent. A milestone is a mark on a node.

Which tree a command uses: the requirement a host bound the process to; else --requirement ID ('none': the
workspace-wide tree .os-optics/ of earlier kits); else the workspace's current requirement
(.os-optics/current.json, 'os-optics-kit requirement use ID'); else the workspace-wide tree when it holds nodes. With
none of these, 'commit' and 'solution start' start a requirement, make it current and say so
("requirement_created"); every other command refuses with TREE_NOT_FOUND. The workspace is --workspace DIR, else the
nearest of the current directory and its ancestors holding .os-optics/current.json, .os-optics/VERSION or
.os-optics/designs/, else the current directory.

A REF is HEAD, a solution (branch), a node id or a unique node-id prefix (6+ hex), with an optional ~N (N first
parents back). HEAD is the newest node of the solution this process works on: the one its host bound it to, else the
workspace's current one, else the one the tree's HEAD names (before a solution's first node: the node it starts
from). Solution names are lowercase. A commit without --branch writes the bound or current solution, else the
solution HEAD names, else the tree's only solution; the first commit of a tree starts solution 's1'. A solution
that has no record yet is registered by its first commit; 'solution start' registers one up front and says where
it starts (--from REF, default the requirement: a root). A name that is taken gets a suffix (NAME-2, ...), in
'solution start' and for the first commit of a new solution that finds its branch taken by another writer: nobody
is refused, the result names the solution actually used ("solution", "renamed_from").

A commit records the canonical Project (its osc1 hash), the change from its first parent, its FILE modulator
patterns (beside the Project file) and, with --run, the metrics of a saved run that is CURRENT for the Project
(the run's manifest, validation record and result are archived, so the evidence verifies after RUN_DIR is deleted).
Committing the same content to the same solution again returns the existing node. A commit or ref update whose
expected head (--expect-head / --expect, or the head the commit's parent was taken from) has moved is refused with
REF_CHANGED. A node committed with this command is a milestone (--no-mark: it is not); --mark delivery also marks
it as what was delivered. 'mark' and 'unmark' set and withdraw a mark later; 'solution status' records that a
solution is abandoned (with the reason) or chosen. Marks are appended beside the tree; no node is rewritten.

'status' is the state of the whole requirement in one bounded document: its solutions with status, newest node,
milestones and metrics. 'verify' checks a node, a solution or the whole tree (every Project and artifact against its
hash, every parent, every solution record and mark) and exits 1 when something is wrong. 'verify --repair' first
writes a VERSION, branch or HEAD file again that a power loss left empty or unreadable, when the records leave one
possible content; the damaged file stays beside it (NAME~damaged), and where several nodes are possible it names the
'node ref' commands to choose from. 'reproduce' runs a node's design again in a private folder (removed afterwards;
--keep DIR keeps it) and compares the new result with the metrics the node records: "status" is REPRODUCED, DIFFERENT
(exit 1; "items" lists each metric: recorded, got, difference) or NOT_COMPARABLE (the node has no metrics, they come
from another Engine build or catalog release, or a file of the node is missing; "reason" says what to do). It writes
nothing to the tree.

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
#: Exit code of ``verify`` when it found something wrong (the document is still printed on stdout).
VERIFY_FAILED_EXIT = 1
#: Exit codes of ``reproduce`` by its answer (the document is printed on stdout for all three).
REPRODUCE_EXIT_CODES = {"REPRODUCED": 0, "NOT_COMPARABLE": 0, "DIFFERENT": 1}
NODE_MARKS = ("milestone", "delivery")
SOLUTION_STATUSES = ("active", "abandoned", "chosen")


def grace_seconds(text: str) -> float:
    """``90s``, ``30m``, ``1h``, ``2d`` or plain seconds."""
    match = _DURATION.fullmatch(text.strip().lower())
    if match is None:
        raise ValueError(f"invalid duration {text!r}: use 90s, 30m, 1h, 2d or seconds")
    return float(match.group(1)) * _UNIT_S[match.group(2)]


def _shared(command: argparse.ArgumentParser) -> argparse.ArgumentParser:
    command.add_argument("--workspace", type=Path, metavar="DIR", help="the workspace (default: the nearest of the "
                         "current directory and its ancestors that holds .os-optics/)")
    command.add_argument("--requirement", metavar="ID|none", help="the requirement whose tree to use (default: the "
                         "bound or current one); 'none': the workspace-wide tree .os-optics/ of earlier kits")
    return command


def build_parser() -> argparse.ArgumentParser:
    parser = wc.ArgumentParser(prog="os-optics-kit node", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(
        dest="command", required=True,
        metavar="{commit,portfolio,lineage,status,solution,mark,unmark,verify,reproduce,log,show,diff,checkout,ref,gc,layout,schema}")

    def sub(name: str, help_text: str) -> argparse.ArgumentParser:
        return _shared(commands.add_parser(name, help=help_text, description=help_text))

    from .delivery import command as delivery

    delivery.register(commands, _shared)
    commit = sub("commit", "record a Project as the newest node of a solution")
    commit.add_argument("project", type=Path, metavar="P.json")
    commit.add_argument("--branch", "--solution", dest="branch", metavar="SOLUTION", help="the solution to write "
                        "(default: the bound or current solution, else the solution HEAD names, else the tree's only "
                        "solution; a tree's first commit starts 's1')")
    commit.add_argument("--parent", action="append", metavar="REF|HEAD|none", help="a parent (repeatable; default "
                        "the solution's newest node; for a new solution the node it was started from, else HEAD's "
                        "node; 'none' makes a root)")
    commit.add_argument("-m", "--message", metavar="MSG")
    # --metrics and --run are exclusive: the API refuses both (ARGUMENTS_INVALID)
    commit.add_argument("--metrics", type=Path, metavar="M.json", help="metrics computed for this Project: "
                        '{"project_hash": ..., "metrics": [{id, value, unit, ...}]}')
    commit.add_argument("--run", type=Path, metavar="RUN_DIR", help="a saved run CURRENT for this Project: its "
                        "target metrics, with the run's files archived as evidence (not with --metrics)")
    commit.add_argument("--artifact", action="append", default=[], metavar="ROLE=FILE", help="archive FILE with "
                        "ROLE (a-z, 0-9, '_', '.', '-'); repeatable")
    commit.add_argument("--prescription", type=Path, metavar="FILE", help="archive original prescription bytes")
    commit.add_argument("--physical-parent", action="append", default=[], metavar="SHA256",
                        help="declared parent prescription digest, independent of --parent (repeatable)")
    commit.add_argument("--architecture", metavar="LABEL", help="explicit architecture label of this prescription")
    sub("lineage", "verify archived prescriptions and list their physical parents, aliases and architecture labels")
    commit.add_argument("--expect-head", metavar="ID", help="refuse (REF_CHANGED) unless the solution's newest node "
                        "is this one ('none': the solution must have no node yet)")
    commit.add_argument("--no-mark", action="store_true", help="do not make the node a milestone")
    commit.add_argument("--mark", action="append", default=[], choices=NODE_MARKS, metavar="delivery",
                        help="also set this mark on the node (delivery: what was delivered); repeatable")

    status = sub("status", "the state of the requirement in one bounded document: solutions, milestones, metrics")
    status.add_argument("--solution", metavar="NAME", help="only this solution")

    solution = commands.add_parser("solution", help="start, list, title and set the status of solutions",
                                   description="start, list, title and set the status of solutions")
    actions = solution.add_subparsers(dest="action", required=True, metavar="{start,list,status,title}")

    def action(name: str, help_text: str) -> argparse.ArgumentParser:
        return _shared(actions.add_parser(name, help=help_text, description=help_text))

    start = action("start", "register a new solution (a taken name gets a suffix: NAME-2, ...)")
    start.add_argument("name", metavar="NAME")
    start.add_argument("--from", dest="start", default="requirement", metavar="REF|requirement", help="the node the "
                       "solution starts from (default: the requirement, its first node is a root)")
    start.add_argument("--title", metavar="T", help="what the solution is, one line")
    action("list", "the solutions of the tree, oldest first, with status and where each starts")
    state = action("status", "record a solution's status: active, abandoned (with --reason) or chosen")
    state.add_argument("name", metavar="NAME")
    state.add_argument("state", choices=SOLUTION_STATUSES, metavar="active|abandoned|chosen")
    state.add_argument("--reason", metavar="TEXT", help="why (required for abandoned)")
    title = action("title", "give a solution a title")
    title.add_argument("name", metavar="NAME")
    title.add_argument("title", metavar="TITLE")

    mark = sub("mark", "mark a node: milestone (worth a person's attention) or delivery (what was delivered)")
    mark.add_argument("ref", metavar="REF")
    mark.add_argument("mark", choices=NODE_MARKS, metavar="milestone|delivery")
    mark.add_argument("-m", "--message", metavar="MSG", help="why it is marked, one line")
    unmark = sub("unmark", "withdraw a mark of a node")
    unmark.add_argument("ref", metavar="REF")
    unmark.add_argument("mark", choices=NODE_MARKS, metavar="milestone|delivery")

    verify = sub("verify", "check a node, a solution or the whole tree against its hashes; exit 1 when something "
                 "is wrong")
    verify.add_argument("ref", nargs="?", metavar="REF", help="one node (default: every node, ref, solution record "
                        "and mark of the tree)")
    verify.add_argument("--solution", metavar="NAME", help="the nodes and the record of one solution")
    verify.add_argument("--no-engine", action="store_true", help="do not re-read each Project with the Engine "
                        "(hashes only)")
    verify.add_argument("--all-nodes", action="store_true", help="list every verified node, not only those with a "
                        "problem")
    verify.add_argument("--repair", action="store_true", help="first restore a damaged VERSION, branch or HEAD file "
                        "whose content the records leave no doubt about, keeping the damaged file beside it")

    reproduce = sub("reproduce", "run a node's design again and compare the result with the metrics it records; "
                    "exit 1 when they differ")
    reproduce.add_argument("ref", metavar="REF")
    reproduce.add_argument("--keep", type=Path, metavar="DIR", help="keep the checked-out Project (DIR/project.json) "
                           "and the new run (DIR/run) in this new or empty folder (default: a temporary folder, "
                           "removed afterwards)")

    log = sub("log", "nodes reachable from a ref, children before parents")
    log.add_argument("ref", nargs="?", default="HEAD", metavar="REF")
    log.add_argument("--all", action="store_true", help="from every solution and HEAD")
    log.add_argument("--graph", action="store_true", help="add edges, refs and head")
    log.add_argument("--limit", type=int, metavar="N", help="at most N nodes, the newest first ('truncated' says how "
                     "many more there are)")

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

    ref = sub("ref", "point a solution at a node (its newest node from then on)")
    ref.add_argument("branch", metavar="BRANCH")
    ref.add_argument("node", metavar="NODE")
    ref.add_argument("--expect", metavar="OLD", help="refuse (REF_CHANGED) unless the solution is at OLD ('none': it "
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
    from . import design_scope, tree
    from .tree import api

    design_scope.guard_review()  # before even a commit's input files are opened
    where: dict[str, Any] = {"workspace": args.workspace}
    if args.requirement is not None:  # left out: the bound or current requirement
        where["requirement"] = None if args.requirement.strip().lower() == "none" else args.requirement.strip()
    if args.command != "portfolio" or args.action == "replay":
        from .delivery.portfolio import guard_access

        guard_access(args.command if args.command in ("checkout", "reproduce", "verify", "gc") else "tree", **where)
    if args.command == "commit":
        return tree.commit(args.project, branch=args.branch, parents=args.parent, message=args.message,
                           metrics=args.metrics, run=args.run, artifacts=args.artifact,
                           prescription=args.prescription, physical_parents=args.physical_parent,
                           architecture=args.architecture, expect_head=args.expect_head, mark=not args.no_mark,
                           marks=args.mark, **where)
    if args.command == "portfolio":
        from .delivery import command as delivery

        return delivery.dispatch(args, where)
    if args.command == "lineage":
        return tree.lineage(**where)
    if args.command == "status":
        return tree.status(solution=args.solution, **where)
    if args.command == "solution":
        if args.action == "start":
            return tree.solution_start(args.name, start=args.start, title=args.title, **where)
        if args.action == "list":
            return tree.solution_list(**where)
        if args.action == "status":
            return tree.solution_status(args.name, args.state, reason=args.reason, **where)
        return tree.solution_title(args.name, args.title, **where)
    if args.command in ("mark", "unmark"):
        return api.mark(args.ref, args.mark, on=args.command == "mark", message=getattr(args, "message", None),
                        **where)
    if args.command == "verify":
        return tree.verify(args.ref, solution=args.solution, engine=not args.no_engine,
                           failures_only=not args.all_nodes, repair=args.repair, **where)
    if args.command == "reproduce":
        return api.reproduce(args.ref, keep=args.keep, **where)
    if args.command == "log":
        return tree.log(args.ref, all=args.all, graph=args.graph, limit=args.limit, **where)
    if args.command == "show":
        return tree.show(args.ref, project=args.project, **where)
    if args.command == "diff":
        return tree.diff(args.a, args.b, metrics_only=args.metrics_only, **where)
    if args.command == "checkout":
        wc.refuse_directory(args.out)
        return tree.checkout(args.ref, args.out, overwrite=args.overwrite, **where)
    if args.command == "ref":
        return tree.set_ref(args.branch, args.node, expect=args.expect, **where)
    if args.command == "gc":
        return tree.gc(dry_run=args.dry_run, grace_s=args.grace, **where)
    if args.command == "layout":
        return tree.layout(args.chat_mode, reason=args.reason, **where)
    return tree.schema(args.name)


#: The commands that write (the tree, the workspace or a file they name; ``solution`` except ``list``): a write the
#: operating system refuses for good is refused with ``WRITE_DENIED`` (``wc.refuse_denied_writes``). The other
#: commands only read: they take no lock and write nothing, so they answer in a read-only sandbox.
WRITES = frozenset({"commit", "mark", "unmark", "checkout", "ref", "gc", "layout", "reproduce"})


def _writes(args: argparse.Namespace) -> bool:
    if args.command == "portfolio":
        return args.action not in ("list", "snapshot", "replay")
    return args.command in WRITES or (args.command == "solution" and args.action != "list")


def _emit_document(produce: Callable[[], Any]) -> int:
    """``wc.emit`` for a command whose output is a document of its own (a Project, a schema): errors and exit codes
    as every tool, the document printed as compact JSON with sorted keys: its canonical form, the same bytes whatever
    the stream, so names beyond ASCII stay JSON escapes here."""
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
    if args.command == "verify":
        found: dict = {}

        def verify() -> dict:
            found.update(wc.refuse_denied_writes(lambda: _dispatch(args)) if args.repair else _dispatch(args))
            return found

        code = wc.emit(verify)
        return VERIFY_FAILED_EXIT if code == 0 and found.get("ok") is False else code
    if args.command == "reproduce":
        return wc.emit(lambda: wc.refuse_denied_writes(lambda: _dispatch(args)), REPRODUCE_EXIT_CODES)
    if _writes(args):
        return wc.emit(lambda: wc.refuse_denied_writes(lambda: _dispatch(args)))
    return wc.emit(lambda: _dispatch(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
