"""The design team: the mission record, routes, delegated tasks, independent reviews and private skills of a long
optical-design job, kept in .os-optics/team/ beside the design tree so any agent host (and any later instance) can
pick the work up.

  os-optics-kit team init (--brief FILE | --text TEXT) [--source WHERE]
  os-optics-kit team ledger add KIND (TEXT | --file F) [--source WHERE] [--origin user|external|internal]
                                [--layer final|proxy|diagnostic] [--evidence REF]... [--supersedes ID] [--by ROLE]
                                [--conditions TEXT] [--strength anecdotal|observed|paired|controlled]
                                [--counterexample TEXT]... [--node REF] [--rule VERSION]
  os-optics-kit team ledger list [--kind KIND]... [--all]
  os-optics-kit team route open NAME --intent TEXT [--branch BRANCH]
  os-optics-kit team route set NAME --status active|paused|stopped --reason TEXT
  os-optics-kit team route note NAME TEXT [--spent TEXT]
  os-optics-kit team task open NAME --mandate TEXT [--role ROLE]
  os-optics-kit team task mandate|close NAME TEXT
  os-optics-kit team task handoff NAME FILE [--instance LABEL]
  os-optics-kit team task instance NAME LABEL --start|--end [--reason TEXT]
  os-optics-kit team role list | show ROLE
  os-optics-kit team brief ROLE [--task NAME] [--focus TEXT] [--out FILE]
  os-optics-kit team review start optical|mission [--focus TEXT] [--inputs DIR]
  os-optics-kit team review submit ID --stage initial|final FILE
  os-optics-kit team review history ID [--inputs DIR]
  os-optics-kit team review audit ID [--compare DIR]
  os-optics-kit team skill new NAME --scope task|project|user --description TEXT (--method TEXT | --from ID...)
  os-optics-kit team skill list | show NAME [--scope S] | promote NAME --to project|user
  os-optics-kit team status

Ledger kinds: requirement (the user's original words, recorded once by init, never rewritten), user-change and
constraint (the user's or an external party's, with --source; only another such record supersedes them),
assumption, criterion and strategy (the team's own, revisable), fact (needs --evidence), view (an interpretation)
and method (a reusable lesson: needs --conditions and --strength). --layer marks a metric-bearing entry as the final
goal, a proxy or a diagnostic.

A brief is a starting prompt for a fresh instance of a role, written by the kit from the record so the lead passes
only the returned 'prompt' line, not its own conclusions. A review is two-stage: the stage-one brief withholds the
team's criteria, views and rankings ('withheld' lists them); 'history' is refused until the initial judgement is in.
Name a judgement's FILE after its review (R1-initial.md, R1-final.md), since reviewers may share a folder: 'submit'
refuses a text that another review already holds. Submitting the same text to the same review again changes nothing.
Private skills: task scope in .os-optics/team/skills, project scope in .os-optics/skills, user scope in
$OS_OPTICS_USER_SKILLS (default ~/.os-optics/skills). Nothing here publishes a skill.

The workspace is --workspace DIR, else the nearest of the current directory and its ancestors holding .os-optics/team
or a design tree, else the current directory. When the agent host binds the conversation to a design
(DSH_OSO_DESIGN_ID), the record is that design's own, .os-optics/designs/ID/team in the host's workspace, and the
workspace-wide .os-optics/team is history this command never writes ('status' reports whether it exists). Without
a binding, a brief or review built from a requirement another conversation recorded is refused (REQUIREMENT_FOREIGN).
Output: one compact JSON document on stdout (exit 0). A refusal prints
{"error": {"code", "message", ...}} on stderr and exits 4.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from . import design_scope
from . import workflow_common as wc
from .result_summary import exit_status
from .team import api


def build_parser() -> argparse.ArgumentParser:
    parser = wc.ArgumentParser(prog="os-optics-kit team", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    groups = parser.add_subparsers(dest="group", required=True,
                                   metavar="{init,ledger,route,task,role,brief,review,skill,status}")

    def sub(container, name: str, help_text: str) -> argparse.ArgumentParser:
        command = container.add_parser(name, help=help_text, description=help_text)
        command.add_argument("--workspace", type=Path, metavar="DIR", help="the directory holding .os-optics/")
        return command

    def nested(name: str, help_text: str):
        group = groups.add_parser(name, help=help_text, description=help_text)
        return group.add_subparsers(dest="command", required=True)

    init = sub(groups, "init", "record the user's original requirement verbatim (once)")
    source = init.add_mutually_exclusive_group(required=True)
    source.add_argument("--brief", type=Path, metavar="FILE")
    source.add_argument("--text")
    init.add_argument("--source", default="user's original request", metavar="WHERE")

    ledger = nested("ledger", "the mission ledger: requirements, criteria, facts, views and methods")
    add = sub(ledger, "add", "append one ledger entry")
    add.add_argument("kind", choices=api.KINDS[1:])
    add.add_argument("text", nargs="?")
    add.add_argument("--file", type=Path)
    add.add_argument("--source", metavar="WHERE")
    add.add_argument("--origin", choices=api.ORIGINS)
    add.add_argument("--layer", choices=api.LAYERS)
    add.add_argument("--evidence", action="append", metavar="REF")
    add.add_argument("--supersedes", metavar="ID")
    add.add_argument("--by", metavar="ROLE")
    add.add_argument("--conditions")
    add.add_argument("--strength", choices=api.EVIDENCE_STRENGTHS)
    add.add_argument("--counterexample", action="append")
    add.add_argument("--node", metavar="REF", help="method only: verify and pin its source node")
    add.add_argument("--rule", metavar="VERSION", help="method only: historical evaluation rule, for replay")
    lst = sub(ledger, "list", "current ledger entries")
    lst.add_argument("--kind", action="append", choices=api.KINDS)
    lst.add_argument("--all", action="store_true", help="include superseded entries")

    route = nested("route", "design routes: open, change status, note")
    r_open = sub(route, "open", "open a route")
    r_open.add_argument("name")
    r_open.add_argument("--intent", required=True)
    r_open.add_argument("--branch")
    r_open.add_argument("--by", metavar="ROLE")
    r_set = sub(route, "set", "change a route's status")
    r_set.add_argument("name")
    r_set.add_argument("--status", required=True, choices=api.ROUTE_STATUSES)
    r_set.add_argument("--reason", required=True)
    r_set.add_argument("--by", metavar="ROLE")
    r_note = sub(route, "note", "add a note to a route")
    r_note.add_argument("name")
    r_note.add_argument("text")
    r_note.add_argument("--spent", help="what the route has cost so far, in your own terms")
    r_note.add_argument("--by", metavar="ROLE")

    task = nested("task", "delegated tasks: mandate, handoffs, instances, close")
    t_open = sub(task, "open", "open a task with a mandate")
    t_open.add_argument("name")
    t_open.add_argument("--mandate", required=True)
    t_open.add_argument("--role", default="tactical-commander", choices=api.ROLES[1:])
    t_open.add_argument("--by", metavar="ROLE")
    for name, help_text in (("mandate", "revise a task's mandate"), ("close", "close a task with its result")):
        command = sub(task, name, help_text)
        command.add_argument("name")
        command.add_argument("text")
    t_hand = sub(task, "handoff", "archive a handoff note for the next instance")
    t_hand.add_argument("name")
    t_hand.add_argument("file", type=Path)
    t_hand.add_argument("--instance", metavar="LABEL")
    t_inst = sub(task, "instance", "record an instance starting or ending on a task")
    t_inst.add_argument("name")
    t_inst.add_argument("label")
    phase = t_inst.add_mutually_exclusive_group(required=True)
    phase.add_argument("--start", dest="phase", action="store_const", const="start")
    phase.add_argument("--end", dest="phase", action="store_const", const="end")
    t_inst.add_argument("--reason")

    role = nested("role", "the role cards")
    sub(role, "list", "list the roles")
    show = sub(role, "show", "print a role card")
    show.add_argument("role", choices=api.ROLES)

    brief = sub(groups, "brief", "write a starting brief for a fresh instance of a role")
    brief.add_argument("role", choices=api.ROLES)
    brief.add_argument("--task")
    brief.add_argument("--focus")
    brief.add_argument("--out", type=Path)

    review = nested("review", "independent two-stage reviews")
    v_start = sub(review, "start", "open a review and write its stage-one brief")
    v_start.add_argument("kind", choices=api.REVIEW_KINDS)
    v_start.add_argument("--focus")
    v_start.add_argument("--inputs", type=Path, metavar="DIR", help="freeze an initial view for the host to isolate")
    v_submit = sub(review, "submit", "submit a stage's judgement")
    v_submit.add_argument("id")
    v_submit.add_argument("file", type=Path)
    v_submit.add_argument("--stage", required=True, choices=("initial", "final"))
    v_hist = sub(review, "history", "write the stage-two records (after the initial judgement)")
    v_hist.add_argument("id")
    v_hist.add_argument("--inputs", type=Path, metavar="DIR", help="freeze additional files on the first release")
    audit = sub(review, "audit", "verify frozen views and report changes to the original input folders")
    audit.add_argument("id")
    audit.add_argument("--compare", type=Path, metavar="DIR", help="report delivery files outside the frozen inputs")

    skill = nested("skill", "private skills: task, project or user scope")
    s_new = sub(skill, "new", "write a private skill")
    s_new.add_argument("name")
    s_new.add_argument("--scope", required=True, choices=api.SKILL_SCOPES)
    s_new.add_argument("--description", required=True)
    s_new.add_argument("--method")
    s_new.add_argument("--from", dest="from_entries", action="append", metavar="ID")
    sub(skill, "list", "list private skills")
    s_show = sub(skill, "show", "print a private skill")
    s_show.add_argument("name")
    s_show.add_argument("--scope", choices=api.SKILL_SCOPES)
    s_prom = sub(skill, "promote", "copy a private skill to a wider private scope")
    s_prom.add_argument("name")
    s_prom.add_argument("--to", required=True, choices=api.SKILL_SCOPES[1:])

    sub(groups, "status", "observations for the lead")
    return parser


def _dispatch(args: argparse.Namespace) -> dict:
    ws = getattr(args, "workspace", None)
    group, command = args.group, getattr(args, "command", None)
    if group != "review" or command not in ("submit", "history"):
        design_scope.guard_review()
    if group == "init":
        return api.init(brief=args.brief, text=args.text, source=args.source, workspace=ws)
    if group == "ledger" and command == "add":
        return api.ledger_add(args.kind, args.text, file=args.file, source=args.source, origin=args.origin,
                              layer=args.layer, evidence=args.evidence, supersedes=args.supersedes, by=args.by,
                              conditions=args.conditions, strength=args.strength,
                              counterexamples=args.counterexample, node=args.node, rule=args.rule, workspace=ws)
    if group == "ledger":
        return api.ledger_list(args.kind, all=args.all, workspace=ws)
    if group == "route":
        if command == "open":
            return api.route_open(args.name, intent=args.intent, branch=args.branch, by=args.by, workspace=ws)
        if command == "set":
            return api.route_set(args.name, status=args.status, reason=args.reason, by=args.by, workspace=ws)
        return api.route_note(args.name, args.text, spent=args.spent, by=args.by, workspace=ws)
    if group == "task":
        if command == "open":
            return api.task_open(args.name, mandate=args.mandate, role=args.role, by=args.by, workspace=ws)
        if command == "mandate":
            return api.task_mandate(args.name, args.text, workspace=ws)
        if command == "close":
            return api.task_close(args.name, args.text, workspace=ws)
        if command == "handoff":
            return api.task_handoff(args.name, args.file, instance=args.instance, workspace=ws)
        return api.task_instance(args.name, args.label, phase=args.phase, reason=args.reason, workspace=ws)
    if group == "role":
        return api.role_list() if command == "list" else api.role_show(args.role)
    if group == "brief":
        wc.refuse_directory(args.out)
        return api.brief(args.role, task=args.task, focus=args.focus, out=args.out, workspace=ws)
    if group == "review":
        if command == "start":
            return api.review_start(args.kind, focus=args.focus, inputs=args.inputs, workspace=ws)
        if command == "submit":
            return api.review_submit(args.id, args.file, stage=args.stage, workspace=ws)
        if command == "audit":
            return api.review_audit(args.id, compare=args.compare, workspace=ws)
        return api.review_history(args.id, inputs=args.inputs, workspace=ws)
    if group == "skill":
        if command == "new":
            return api.skill_new(args.name, scope=args.scope, description=args.description, method=args.method,
                                 from_entries=args.from_entries, workspace=ws)
        if command == "list":
            return api.skill_list(workspace=ws)
        if command == "show":
            return api.skill_show(args.name, scope=args.scope, workspace=ws)
        return api.skill_promote(args.name, to=args.to, workspace=ws)
    return api.status(workspace=ws)


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return exit_status(exc)
    except ValueError as exc:
        error = exc

        def refuse() -> dict:
            raise error

        return wc.emit(refuse)
    return wc.emit(lambda: _dispatch(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
