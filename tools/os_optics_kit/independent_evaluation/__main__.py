"""Evaluate cleared native Projects under conditions the evaluator owns.

    python -m os_optics_kit.independent_evaluation software
    python -m os_optics_kit.independent_evaluation clear PROJECT.json --key KEY --out prescriptions
    python -m os_optics_kit.independent_evaluation create MANIFEST.json --inputs prescriptions --out evaluation
    python -m os_optics_kit.independent_evaluation run evaluation [--max-steps N] [--time-limit-s S] [--retry-errors]
    python -m os_optics_kit.independent_evaluation status evaluation
    python -m os_optics_kit.independent_evaluation export evaluation --out results
    python -m os_optics_kit.independent_evaluation compare evaluation LEFT RIGHT [--policy RULE.json]

Prints one JSON document. Exit 0: done (whatever the optical outcomes), or the two conditions agree. 1: they differ.
2: steps are left, or the comparison is unresolved. 4: refused. 130: interrupted; the same ``run`` continues.
Give ``run`` the same --reader and --measure as ``create``.
"""

from __future__ import annotations

import argparse
import importlib
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from .contract import Reader, refuse

READER = "os_optics_kit.independent_evaluation.kit_reader:reader"
EXIT = {"COMPLETED": 0, "INCOMPLETE": 2, "AGREES": 0, "DIFFERS": 1, "UNRESOLVED": 2}


def named(path: str) -> Any:
    """``module:name`` from an importable module."""
    module, _, name = path.partition(":")
    try:
        return getattr(importlib.import_module(module), name)
    except (ImportError, AttributeError, ValueError) as exc:
        raise refuse("BAD_ARGUMENT", f"cannot load {path}; give an importable module:name") from exc


def _reader(args: argparse.Namespace, manifest: dict) -> Reader:
    options = {"measure": named(args.measure)} if args.measure else {}
    return named(args.reader)(manifest["producer"], **options)


def build_parser() -> argparse.ArgumentParser:
    parser = wc.ArgumentParser(prog="python -m os_optics_kit.independent_evaluation", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("software", help="the installed software in the manifest's form")
    clear = commands.add_parser("clear", help="write a Project with neutral descriptions to an input folder")
    clear.add_argument("project", type=Path)
    clear.add_argument("--key", required=True, help="opaque key of the prescription")
    clear.add_argument("--out", type=Path, required=True, metavar="DIR", help="the folder of prescriptions")
    create = commands.add_parser("create", help="check the inputs and write a queue; measures nothing")
    create.add_argument("manifest", type=Path)
    create.add_argument("--inputs", type=Path, required=True, metavar="DIR", help="one folder per prescription key")
    create.add_argument("--out", type=Path, required=True, metavar="DIR", help="new evaluation folder")
    run = commands.add_parser("run", help="work on the queue; run it again to continue")
    run.add_argument("evaluation", type=Path)
    run.add_argument("--max-steps", type=int, metavar="N")
    run.add_argument("--time-limit-s", type=float, metavar="S", help="start no step after S seconds")
    run.add_argument("--retry-errors", action="store_true", help="repeat steps that ended in an execution error")
    run.add_argument("--drop-evidence", action="store_true", help="keep the digest of raw evidence, not the evidence")
    for sub in (create, run):
        sub.add_argument("--reader", default=READER, metavar="MODULE:NAME", help="factory called with the producer")
        sub.add_argument("--measure", metavar="MODULE:NAME", help="measurement function passed to the reader")
    status = commands.add_parser("status", help="progress, without any reading")
    status.add_argument("evaluation", type=Path)
    export = commands.add_parser("export", help="write the anonymous results to a new folder")
    export.add_argument("evaluation", type=Path)
    export.add_argument("--out", type=Path, required=True, metavar="DIR")
    compare = commands.add_parser("compare", help="pair two conditions of the same prescriptions")
    compare.add_argument("evaluation", type=Path)
    compare.add_argument("left")
    compare.add_argument("right")
    compare.add_argument("--policy", type=Path, metavar="FILE", help="JSON overriding the agreement rule")
    return parser


def _run(argv: list[str] | None) -> dict:
    from . import clearance, comparison, contract, results, store

    args = build_parser().parse_args(argv)
    if args.command == "software":
        return {"status": "COMPLETED", "software": store.software()}
    if args.command == "clear":
        return {"status": "COMPLETED", **clearance.write_cleared(args.project, args.key, args.out)}
    if args.command == "create":
        store.guard(args.inputs, args.out)
        manifest = contract.check_manifest(wc.read_json(args.manifest))
        report = store.create(manifest, args.inputs, args.out, _reader(args, manifest))
        return {**report, "status": "COMPLETED", "out": args.out.as_posix()}
    if args.command == "run":
        store.guard(args.evaluation)
        manifest = store.load(args.evaluation)["manifest"]
        return store.run(args.evaluation, _reader(args, manifest), max_steps=args.max_steps,
                         time_limit_s=args.time_limit_s, retry_errors=args.retry_errors,
                         keep_evidence=not args.drop_evidence)
    if args.command == "status":
        return store.status(args.evaluation)
    if args.command == "export":
        return results.export(args.evaluation, args.out)
    report = comparison.compare(args.evaluation, args.left, args.right,
                                wc.read_json(args.policy) if args.policy else None)
    return {"status": report["state"], **report}


def main(argv: list[str] | None = None) -> int:
    return wc.emit(lambda: wc.refuse_denied_output(lambda: _run(argv)), EXIT)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
