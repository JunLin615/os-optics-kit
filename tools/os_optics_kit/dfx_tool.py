"""Opt-in design-for-manufacture (DFM), design-for-assembly (DFA) and design-for-test (DFT) screening of a Project
against a capability profile. All checks leave the inputs unchanged.

  os-optics-kit dfx check SOURCE [--family dfm,dfa,dft|all] [--rule ID] [--skip ID] [--lens ID]
                              [--plan PLAN_DIR] [--requirements REQ.json] [--spec SPEC.json]
                              [--profile NAME|FILE|DIR] [--overlay FILE|DIR] [--process ID]
                              [--out DIR] [--overwrite] [--fail-on none|warning|unknown|fail]
  os-optics-kit dfx geometry PROJECT [--configuration ID] [--profile NAME|FILE|DIR] [--process ID]
  os-optics-kit dfx pose PROJECT.json --identity | --assembly A.json --focus-mm F [--profile NAME|FILE|DIR]
  os-optics-kit dfx rules list [--family F] | rules show RULE_ID | rules validate PACK.json|DIR
  os-optics-kit dfx profile validate NAME|FILE|DIR [--base NAME|FILE]
  os-optics-kit dfx profile show [--format json|md] [--out FILE]
  os-optics-kit dfx profile tolerance SPEC.json --mapping MAPPING.json --out STUDY.json
  os-optics-kit dfx profile export --out DIR | profile import DIR --out PROFILE.json
  os-optics-kit dfx metrics

SOURCE is a Project JSON, a saved run directory (with --project P the checker checks P and records the run's
freshness against it) or an assembly plan directory (the Project of its head revision, or --plan-revision N; the DFA
family then uses that plan). Every row compares one measured value of one subject (an element, a surface over a
domain, a body pair, a plan item) with the limit row of the profile that applies to it, and states the outcome: PASS,
ADVISORY, MANUAL_REVIEW, FAIL, NOT_EVALUATED (with the reason: no data, no limit in scope, outside the model, an
unresolved boundary) or NOT_APPLICABLE. Nothing missing is ever reported as PASS.

The bundled default profile (public-screening) holds published typical capabilities and stated assumptions: a
screening, never a supplier's approval. Give your own limits with --overlay (a JSON overlay or an edited table
directory from 'dfx profile export') or a complete --profile.

The report (dfx.json, dfx.md, dfx.csv in --out, default ./dfx) is written whatever the outcome and the command exits 0;
--fail-on makes it exit 1 when the worst status of the selected families reaches that level (warning, unknown - which
includes OUT_OF_MODEL_SCOPE - or fail). A refused request exits 4 with {"error": ...} on stderr.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from . import workflow_common as wc

#: Statuses of this tool and their exit codes (a refusal is 4).
EXIT_CODES = {"REPORTED": 0, "GATED": 1, "LISTED": 0, "SHOWN": 0, "WRITTEN": 0, "VALID": 0, "EXPORTED": 0,
              "IMPORTED": 0}
FAIL_ON = ("none", "warning", "unknown", "fail", "error")


def _profile_options(parser: argparse.ArgumentParser, default: str = "public-screening, the default") -> None:
    parser.add_argument("--profile", metavar="NAME|FILE|DIR", help=f"the base profile: a bundled name ({default}), a "
                        "profile JSON or a table directory")
    parser.add_argument("--overlay", action="append", default=[], type=Path, metavar="FILE|DIR",
                        help="an OVERLAY profile (JSON or table directory) layered on the base; repeatable, later "
                        "ones win")


def build_parser() -> argparse.ArgumentParser:
    parser = wc.ArgumentParser(prog="os-optics-kit dfx", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True, metavar="{check,geometry,pose,rules,profile,metrics}")

    check = commands.add_parser("check", help="screen a Project and write dfx.json, dfx.md and dfx.csv",
                                description="Screen a Project's lens elements, optical bodies and assembly plan "
                                "against the profile; write the report.")
    check.add_argument("source", type=Path, metavar="SOURCE", help="a Project JSON, a saved run directory or an "
                       "assembly plan directory")
    check.add_argument("--project", type=Path, metavar="P.json", help="with a saved run SOURCE: the Project to check "
                       "(the run's freshness against it is recorded)")
    check.add_argument("--family", action="append", metavar="dfm,dfa,dft|all", help="the families to check "
                       "(default all); repeatable or comma-separated")
    check.add_argument("--select", action="append", metavar="family:F|rule:ID", help="select a family or a rule; "
                       "repeatable")
    check.add_argument("--rule", dest="rule_ids", action="append", metavar="ID", help="check only these rules; "
                       "repeatable or comma-separated")
    check.add_argument("--skip", action="append", metavar="ID", help="leave these rules out; repeatable")
    check.add_argument("--lens", action="append", metavar="ID", help="only these lens elements (default every lens "
                       "of the Project); repeatable or comma-separated")
    check.add_argument("--configuration", metavar="ID", help="the configuration of a Project that has several")
    check.add_argument("--catalog", type=Path, help="public optical catalog JSON for catalog parts (default: the local "
                       "catalog store)")
    check.add_argument("--plan", type=Path, metavar="PLAN_DIR", help="an assembly plan directory of this Project "
                       "for the DFA family (read only)")
    check.add_argument("--plan-revision", type=int, metavar="N", help="the plan revision (default the head)")
    check.add_argument("--requirements", type=Path, metavar="REQ.json", help="structured requirements per part and "
                       "surface (os-optics-kit.dfx-requirements)")
    check.add_argument("--spec", type=Path, metavar="SPEC.json", help="the lens spec of 'cad export' (its numeric "
                       "tolerances and its 3/ form are used; its other ISO 10110 code texts are stated in fixed units)")
    _profile_options(check)
    check.add_argument("--rules", dest="packs", action="append", default=[], type=Path, metavar="PACK.json",
                       help="a rule pack: the same as --overlay")
    check.add_argument("--process", metavar="ID", help="a declared process id forced on every measurement (default: "
                       "the profile's default process for each surface shape)")
    check.add_argument("--out", type=Path, default=Path("dfx"), help="the output directory (default ./dfx; new or "
                       "empty, or --overwrite)")
    check.add_argument("--overwrite", action="store_true", help="replace an earlier report in --out")
    check.add_argument("--fail-on", choices=FAIL_ON, default="none", help="exit 1 when the worst selected status "
                       "reaches this level (default none: a written report exits 0)")

    geometry = commands.add_parser("geometry", help="the thinnest glass and the closest air gap of a Project, tilted, "
                                   "decentred and folded layouts included", description="Measure every glass element's "
                                   "smallest thickness and the smallest gap between neighbouring lenses and mirrors; "
                                   "print what is not sound and the limiting pair. Writes nothing.")
    geometry.add_argument("source", type=Path, metavar="PROJECT", help="a Project JSON or a saved run directory")
    geometry.add_argument("--configuration", metavar="ID", help="the configuration of a Project that has several")
    geometry.add_argument("--catalog", type=Path, help="public optical catalog JSON for catalog parts (default: the "
                          "local catalog store)")
    geometry.add_argument("--process", metavar="ID", help="a declared process id whose limits apply")
    _profile_options(geometry, "public-screening; without a profile no limit applies")

    pose = commands.add_parser("pose", help="recheck named clearances at one signed focus command",
                               description="Check finite rims, air gaps, seats and a hood against this Project.")
    pose.add_argument("source", type=Path, metavar="PROJECT.json", help="Project before the focus command")
    mode = pose.add_mutually_exclusive_group(required=True)
    mode.add_argument("--identity", action="store_true", help="show the Project hash for binding this assembly")
    mode.add_argument("--assembly", type=Path, metavar="A.json", help="assembly inputs bound to this Project")
    pose.add_argument("--focus-mm", type=float, help="actual displacement of the moving group along design +Z, in mm")
    _profile_options(pose)

    rules = commands.add_parser("rules", help="list, show or validate rules", description="The profile's rules.")
    rule_commands = rules.add_subparsers(dest="rules_command", required=True, metavar="{list,show,validate}")
    rules_list = rule_commands.add_parser("list", help="every rule with its metric, comparator and limit rows")
    rules_list.add_argument("--family", metavar="F", help="only this family (dfm, dfa or dft)")
    _profile_options(rules_list)
    rules_show = rule_commands.add_parser("show", help="one rule: its metric definition, limit rows and sources")
    rules_show.add_argument("rule_id", metavar="RULE_ID")
    _profile_options(rules_show)
    rules_validate = rule_commands.add_parser("validate", help="validate a rule pack (as 'profile validate')")
    rules_validate.add_argument("target", type=Path, metavar="PACK.json|DIR")
    rules_validate.add_argument("--base", metavar="NAME|FILE", help="the base an overlay is validated on (default "
                                "the bundled profile)")

    profile = commands.add_parser("profile", help="validate, show, export or import a capability profile",
                                  description="Capability profiles and their table form.")
    profile_commands = profile.add_subparsers(dest="profile_command", required=True,
                                              metavar="{validate,show,tolerance,export,import}")
    tolerance = profile_commands.add_parser("tolerance", help="fill tolerance distributions under explicit assumptions")
    tolerance.add_argument("target", type=Path, metavar="SPEC.json")
    tolerance.add_argument("--mapping", type=Path, required=True, help="parameter bindings and coverage by basis")
    tolerance.add_argument("--out", type=Path, required=True, help="new tolerance spec")
    _profile_options(tolerance)
    validate = profile_commands.add_parser("validate", help="validate a bundled profile, a profile file or a table "
                                           "directory")
    validate.add_argument("target", type=Path, metavar="NAME|FILE|DIR")
    validate.add_argument("--base", metavar="NAME|FILE", help="the base an overlay is validated on (default the "
                          "bundled profile)")
    show = profile_commands.add_parser("show", help="the resolved rule table (rules x limit rows, with sources)")
    _profile_options(show)
    show.add_argument("--format", choices=("json", "md"), default="json")
    show.add_argument("--out", type=Path, metavar="FILE", help="write the table to this file instead of the JSON "
                      "output")
    show.add_argument("--overwrite", action="store_true")
    export = profile_commands.add_parser("export", help="write the effective profile as editable CSV tables")
    _profile_options(export)
    export.add_argument("--out", type=Path, required=True, metavar="DIR")
    export.add_argument("--overwrite", action="store_true")
    imp = profile_commands.add_parser("import", help="read a table directory into a validated profile JSON")
    imp.add_argument("directory", type=Path, metavar="DIR")
    imp.add_argument("--out", type=Path, required=True, metavar="PROFILE.json")
    imp.add_argument("--base", metavar="NAME|FILE", help="the base an overlay table is validated on (default the "
                     "bundled profile)")
    imp.add_argument("--overwrite", action="store_true")

    commands.add_parser("metrics", help="the metric catalog with each metric's definition")
    return parser


def main(argv: list[str] | None = None) -> int:
    def workflow() -> dict:
        args = build_parser().parse_args(argv)
        from .dfx import command

        if args.command == "check":
            return command.run_check(args)
        if args.command == "geometry":
            return command.run_geometry(args)
        if args.command == "pose":
            return command.run_pose(args)
        if args.command == "metrics":
            return command.metrics_list(args)
        if args.command == "rules":
            if args.rules_command == "list":
                return command.rules_list(args)
            if args.rules_command == "show":
                return command.rules_show(args)
            return command.profile_validate(args)
        if args.profile_command == "validate":
            return command.profile_validate(args)
        if args.profile_command == "show":
            return command.profile_show(args)
        if args.profile_command == "tolerance":
            return command.profile_tolerance(args)
        if args.profile_command == "export":
            return command.profile_export(args)
        return command.profile_import(args)

    return wc.emit(lambda: wc.refuse_denied_output(workflow), EXIT_CODES)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
