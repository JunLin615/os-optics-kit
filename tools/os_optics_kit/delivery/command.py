"""CLI binding of the opt-in portfolio workflow."""
from __future__ import annotations

import argparse
import json

from .. import workflow_common as wc
from .ledger import EDITS, EVENTS, replay
from .portfolio import Portfolio


def register(commands, shared) -> None:
    group = commands.add_parser("portfolio", help="an editable, versioned delivery separate from tree history")
    actions = group.add_subparsers(dest="action", required=True)
    for name in (*EDITS, "event", "list", "snapshot", "export", "replay"):
        parser = shared(actions.add_parser(name))
        if name != "replay":
            parser.add_argument("--instance", help="live instance ID (the host session when set)")
        if name in ("remove", "replace", "restore"):
            parser.add_argument("key", help="physical key reported by list")
        if name in ("init", "add", "replace"):
            parser.add_argument("ref", help="a tree node or solution")
        if name == "init":
            parser.add_argument("--capacity", type=int, help="largest number of active designs (default: no limit)")
            parser.add_argument("--task", default="delivery", help="short name of the task")
            parser.add_argument("--budget-us", type=int, help="optical CPU allowance in microseconds (default: none)")
            parser.add_argument("--arm", default="B0", choices=("B0", "B1", "Full"))
            parser.add_argument("--assignment", type=json.loads, help="inline os-optics.assignment.v1 JSON")
            parser.add_argument("--host", help="separate host instance authorized to submit resource receipts")
            parser.add_argument("--meter", choices=("manual", "host", "synthetic"), default="manual")
            parser.add_argument("--public", type=json.loads, help="inline JSON with original brief and constraints")
        elif name == "event":
            parser.add_argument("operation", choices=sorted(EVENTS))
            parser.add_argument("--data", type=json.loads, required=True, help="inline typed JSON, never a path")
            parser.add_argument("--ref", help="tree reference for a candidate")
            parser.add_argument("--cause", dest="causes", action="append", default=[])
        elif name in EDITS:
            parser.add_argument("--expect", type=int, required=True, help="last observed portfolio revision")
            parser.add_argument("--spent-us", type=int,
                                help="cumulative optical CPU in microseconds, required under a budget without a host")
            parser.add_argument("--cause", dest="causes", action="append", default=[])
        if name in ("snapshot", "export", "replay"):
            parser.add_argument("--cuts", nargs="+", type=int,
                                help="percentages of the CPU budget (default: 50 100)")
        if name == "export":
            parser.add_argument("--out", required=True)
            parser.add_argument("--projects", action="store_true", help="separate anonymous native measurement queue")
        if name == "replay":
            parser.add_argument("ledger")
            parser.add_argument("--head", help="separately retained terminal event ID")


def dispatch(args: argparse.Namespace, where: dict) -> dict:
    if args.action == "replay":
        return replay(wc.read_json(args.ledger), head=args.head, cuts=args.cuts and tuple(args.cuts))
    portfolio = Portfolio(instance=args.instance, **where)
    if args.action == "event":
        return portfolio.event(args.operation, args.data, ref=args.ref, causes=args.causes)
    if args.action == "snapshot":
        return portfolio.snapshot(*args.cuts or ())
    fields = {k: v for k, v in vars(args).items()
              if k not in ("command", "action", "workspace", "requirement", "instance")}
    return getattr(portfolio, args.action)(**fields)
