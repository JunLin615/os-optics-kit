"""The user's design mode, shared by every agent host: how far the agent organises a design on its own.

  os-optics-kit mode [show]        the mode in force, where it comes from, and what it asks of the agent
  os-optics-kit mode set MODE      save MODE as the user's setting: autonomous (自主设计) or user-directed (用户主导)
  os-optics-kit mode clear         remove the saved setting (autonomous applies)

autonomous, the default: lead the design and finish it on your own, deciding per task how to organise it; adopt
the design team (workflows/design-team.md) when the work is long or hard. user-directed: follow the user's
direction and do not start a team record, helpers or independent reviews on your own; every tool, skill and team
command stays available. In both modes the user's explicit request wins.

The mode in force is OS_OPTICS_DESIGN_MODE (a host's session override), else design_mode in the user settings file
$OS_OPTICS_USER_SETTINGS (default ~/.os-optics/settings.json), else autonomous. An agent reads it at the start of
each new brief. Output: one compact JSON document on stdout (exit 0). A refusal prints {"error": {"code",
"message", ...}} on stderr and exits 4.
"""

from __future__ import annotations

import argparse

from . import design_mode
from . import workflow_common as wc
from .result_summary import exit_status


def build_parser() -> argparse.ArgumentParser:
    parser = wc.ArgumentParser(prog="os-optics-kit mode", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="action", metavar="{show,set,clear}")
    actions.add_parser("show", help="the mode in force (the default action)")
    chosen = actions.add_parser("set", help="save the user's design mode")
    chosen.add_argument("mode", help="autonomous | user-directed (also 自主设计 | 用户主导)")
    actions.add_parser("clear", help="remove the saved setting")
    return parser


def _dispatch(args) -> dict:
    if args.action == "set":
        return design_mode.save(args.mode)
    if args.action == "clear":
        return design_mode.clear()
    return design_mode.describe()


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return exit_status(exc)
    if args.action in ("set", "clear"):  # a settings file this process may not write: WRITE_DENIED
        return wc.emit(lambda: wc.refuse_denied_writes(lambda: _dispatch(args)))
    return wc.emit(lambda: _dispatch(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
