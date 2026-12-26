"""The requirements of a workspace used outside a host: list them, start one, choose the current one, edit its name
and statement.

  os-optics-kit requirement list
  os-optics-kit requirement new --name NAME [--statement TEXT | --statement-file F] [--by WHO] [--solution NAME]
  os-optics-kit requirement use ID [--solution NAME]
  os-optics-kit requirement set [ID] [--name NAME] [--statement TEXT | --statement-file F] [--by WHO]

A requirement is what is to be designed. It owns one design tree (.os-optics/designs/<id>/ in the workspace) and
is its root; its solutions are the tree's named lines ('os-optics-kit node solution ...') and its nodes the recorded
states ('os-optics-kit node commit'). The workspace's current requirement and solution are in
.os-optics/current.json: 'node' commands use them when no host binds the process and no --requirement is given.

Inside a host (the OS Optics app binds every conversation to a requirement, DSH_OSO_DESIGN_ID) the host keeps the
registration and the binding: 'new', 'use' and 'set' are refused with REQUIREMENT_HOST_OWNED (use the host's
requirement tool); 'list' works everywhere.

The workspace is --workspace DIR, else the nearest of the current directory and its ancestors holding
.os-optics/current.json, .os-optics/VERSION or .os-optics/designs/, else the current directory. NAME is one line of
at most 60 characters; the statement has at most 4000 characters. 'set' with a new statement keeps the earlier one as a
dated revision with who made the change (--by user|assistant, default assistant); the first statement is always kept.
A first 'node commit' in a workspace that has no requirement and no workspace-wide tree starts a requirement by
itself, so 'new' is only needed to name it up front or to start a second one.

Output: one compact JSON document on stdout (exit 0). A refusal prints {"error": {"code", "message", ...}} on stderr
and exits 4.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from . import design_scope
from . import workflow_common as wc
from .result_summary import exit_status

#: Characters of a statement that ``list`` shows of each requirement (the document stays bounded).
LIST_STATEMENT = 300
PathLike = str | os.PathLike


def _workspace(workspace: PathLike | None) -> Path:
    binding = design_scope.current()
    if binding is not None:
        return design_scope.bound_workspace(binding, workspace)
    return design_scope.unbound_workspace(workspace)


def _summary(record: dict) -> dict:
    view = design_scope.requirement_view(record)
    return {key: view[key] for key in ("id", "name", "statement", "created_at", "updated_at")}


def _tree_counts(workspace: Path, design: str | None) -> dict:
    """``{"solutions", "nodes"}`` of a tree, from its folders alone (no journal is read). The counts of a team
    delivery show too: its contents stay closed."""
    from .tree import solutions as sol
    from .tree import store as st

    store = st.TreeStore._resolved(workspace, design=design)
    names = set(sol.read_solutions(store)) | set(sol._branches(store))
    return {"solutions": len(names), "nodes": len(store.node_ids())}


def list_requirements(*, workspace: PathLike | None = None) -> dict:
    """Every registered requirement of the workspace, oldest first, with the current one marked (the bound one inside
    a host), and what the workspace-wide tree of earlier kits holds (``history``)."""
    design_scope.guard_delivery("requirement")
    folder = _workspace(workspace)
    binding = design_scope.current()
    chosen = design_scope.read_current(folder) if binding is None else None
    active = binding.design if binding is not None else (chosen or {}).get("requirement")
    entries = []
    for record in design_scope.list_designs(folder):
        entry = _summary(record)
        entry["statement"] = entry["statement"][:LIST_STATEMENT]
        entry.update(_tree_counts(folder, record["id"]))
        entry["current"] = record["id"] == active
        entries.append(entry)
    history = _tree_counts(folder, None)
    return {"status": "COMPLETED", "requirements": entries,
            "current": ({"requirement": binding.design, "solution": binding.variant, "bound": True}
                        if binding is not None else {**chosen, "bound": False} if chosen else None),
            "history": {"nodes": history["nodes"]} if history["nodes"] else None, "workspace": folder.as_posix()}


def _statement(statement: str | None, statement_file: PathLike | None) -> str | None:
    if statement is not None and statement_file is not None:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "--statement and --statement-file are exclusive: give one")
    if statement_file is None:
        return statement
    path = Path(statement_file)
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise (wc.denied_read(exc) if isinstance(exc, OSError) else None) or wc.WorkflowError(
            "INPUT_NOT_FOUND", f"cannot read the statement file {path.as_posix()} ({exc}); give "
                               "a UTF-8 text file, or --statement TEXT", path=path.as_posix()) from None


def new(name: str, *, statement: str | None = None, statement_file: PathLike | None = None,
        by: str = "assistant", solution: str | None = None, workspace: PathLike | None = None) -> dict:
    """Register a requirement and make it the workspace's current one. ``by``: who wrote the statement (``user`` or
    ``assistant``). ``solution``: also start its first solution
    under that name (from the requirement) and make it current; without one the first commit starts ``s1`` (or the
    name its ``--branch`` gives)."""
    from .tree import api, store as st

    if design_scope.current() is not None:
        raise design_scope.host_owned("'requirement new'")
    if solution is not None:
        st.check_branch(solution)
    text = _statement(statement, statement_file)
    folder = design_scope.unbound_workspace(workspace)
    with design_scope.current_lock(folder):
        record = design_scope.create_requirement(folder, name=name, statement=text or "", by=by)
        design_scope.write_current(folder, record["id"], None)
    started = None
    if solution is not None:
        started = api.solution_start(solution, workspace=folder, requirement=record["id"])["solution"]
    return {"status": "COMPLETED", "requirement": {**_summary(record), "created": True}, "solution": started,
            "current": design_scope.read_current(folder), "workspace": folder.as_posix()}


def use(requirement: str, *, solution: str | None = None, workspace: PathLike | None = None) -> dict:
    """Make ``requirement`` the workspace's current one. ``solution``: its current solution (one it has); default the
    solution its tree's HEAD names, else its only solution, else none yet (the next commit starts one)."""
    from .tree import api, store as st

    if design_scope.current() is not None:
        raise design_scope.host_owned("'requirement use'")
    folder = design_scope.unbound_workspace(workspace)
    record = design_scope.read_design(folder, requirement) if isinstance(requirement, str) and \
        design_scope.DESIGN_ID.fullmatch(requirement) else None
    if record is None:
        raise design_scope.requirement_not_found(folder, requirement)
    store = st.TreeStore(folder, design=record["id"])
    known = api.solution_names(store)
    if solution is not None:
        st.check_branch(solution)
        if solution not in known:
            raise api.solution_not_found(store, solution, known)
    else:
        solution = api.default_solution(store, known)
    with design_scope.current_lock(folder):
        chosen = design_scope.write_current(folder, record["id"], solution)
    return {"status": "COMPLETED", "requirement": _summary(record), "solution": solution, "current": chosen,
            "workspace": folder.as_posix()}


def set_requirement(requirement: str | None = None, *, name: str | None = None, statement: str | None = None,
                    statement_file: PathLike | None = None, by: str = "assistant",
                    workspace: PathLike | None = None) -> dict:
    """Change the name and/or the statement of ``requirement`` (default: the workspace's current one). A changed
    statement keeps the earlier one as a dated revision that records who made the change (``by``: ``user`` or
    ``assistant``)."""
    if design_scope.current() is not None:
        raise design_scope.host_owned("'requirement set'")
    text = _statement(statement, statement_file)
    if name is None and text is None:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "give --name NAME and/or --statement TEXT (or --statement-file F)")
    folder = design_scope.unbound_workspace(workspace)
    if requirement is None:
        chosen = design_scope.read_current(folder)
        if chosen is None:
            raise wc.WorkflowError(
                "REQUIREMENT_NOT_FOUND", f"{folder.as_posix()} has no current requirement: name one ('os-optics-kit "
                "requirement set ID ...'; 'os-optics-kit requirement list' shows them)", workspace=folder.as_posix())
        requirement = chosen["requirement"]
    elif not design_scope.DESIGN_ID.fullmatch(requirement):
        raise design_scope.requirement_not_found(folder, requirement)
    design_scope.guard_delivery("requirement", workspace=folder, requirement=requirement)
    with design_scope.current_lock(folder):
        before = design_scope.read_design(folder, requirement)
        record = design_scope.update_requirement(folder, requirement, name=name, statement=text, by=by)
    return {"status": "COMPLETED", "requirement": _summary(record), "changed": record != before,
            "revisions": len(design_scope.requirement_revisions(record)), "workspace": folder.as_posix()}


def build_parser() -> argparse.ArgumentParser:
    parser = wc.ArgumentParser(prog="os-optics-kit requirement", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True, metavar="{list,new,use,set}")

    def sub(name: str, help_text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text, description=help_text)
        command.add_argument("--workspace", type=Path, metavar="DIR", help="the workspace (default: the nearest of "
                             "the current directory and its ancestors holding .os-optics/)")
        return command

    def statement_options(command: argparse.ArgumentParser) -> None:
        command.add_argument("--statement", metavar="TEXT", help="the full statement of what is to be designed (at "
                             "most 4000 characters)")
        command.add_argument("--statement-file", type=Path, metavar="F", help="read the statement from a UTF-8 text "
                             "file (not with --statement)")
        command.add_argument("--by", choices=design_scope.AUTHORS, default="assistant", help="who wrote the "
                             "statement: user for the person's own words (default: assistant)")

    sub("list", "the workspace's requirements, oldest first, and the current one")
    new_command = sub("new", "register a requirement and make it the current one (refused inside a host)")
    new_command.add_argument("--name", required=True, metavar="NAME", help="a short name, one line of at most 60 "
                             "characters")
    statement_options(new_command)
    new_command.add_argument("--solution", metavar="NAME", help="also start its first solution under this name")
    use_command = sub("use", "make a requirement the workspace's current one (refused inside a host)")
    use_command.add_argument("id", metavar="ID")
    use_command.add_argument("--solution", metavar="NAME", help="its current solution (default: the one its tree's "
                             "HEAD names, else its only one)")
    set_command = sub("set", "change a requirement's name and/or statement (refused inside a host)")
    set_command.add_argument("id", nargs="?", metavar="ID", help="default: the current requirement")
    set_command.add_argument("--name", metavar="NAME")
    statement_options(set_command)
    return parser


def _dispatch(args: argparse.Namespace) -> Any:
    if args.command == "list":
        return list_requirements(workspace=args.workspace)
    if args.command == "new":
        return new(args.name, statement=args.statement, statement_file=args.statement_file, by=args.by,
                   solution=args.solution, workspace=args.workspace)
    if args.command == "use":
        return use(args.id, solution=args.solution, workspace=args.workspace)
    return set_requirement(args.id, name=args.name, statement=args.statement, statement_file=args.statement_file,
                           by=args.by, workspace=args.workspace)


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
    if args.command == "list":  # a read: no lock, nothing written
        return wc.emit(lambda: _dispatch(args))
    return wc.emit(lambda: wc.refuse_denied_writes(lambda: _dispatch(args)))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
