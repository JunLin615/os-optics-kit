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
"message", ...}} on stderr and exits 4: WRITE_DENIED when this process may not write the settings file (inside OS
Optics Agent's sandbox it never may: the person changes the mode with Design mode in the workbench header).
"""

from __future__ import annotations

import argparse
import os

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


#: What an OS Optics host gives every shell call of its agents (``DSH_OSO_ROOT_SESSION_ID``), and the binding of a
#: conversation that has a requirement (``DSH_OSO_DESIGN_ID``).
HOST_ENVS = ("DSH_OSO_ROOT_SESSION_ID", "DSH_OSO_DESIGN_ID")
#: The person's own control for the mode in OS Optics Agent (the workbench header's select, 设计模式 in Chinese).
HOST_CONTROL = "Design mode in the workbench header"


def _in_host() -> bool:
    return any((os.environ.get(name) or "").strip() for name in HOST_ENVS)


def _write(args) -> dict:
    """``mode set`` / ``mode clear``: a settings file this process may not write is ``WRITE_DENIED``. In an OS Optics
    host the file lies outside the folders its sandbox lets a shell write (read-only and workspace-write alike), and
    the person changes the mode in the app instead: the refusal says so."""
    try:
        return wc.refuse_denied_writes(lambda: _dispatch(args))
    except wc.WorkflowError as exc:
        if exc.code != "WRITE_DENIED" or not _in_host():
            raise
        where = design_mode.settings_path().as_posix()
        raise wc.WorkflowError(
            "WRITE_DENIED", f"cannot write {where}: the design mode is the person's setting and this process may not "
            f"write it here; in OS Optics Agent the person changes it with {HOST_CONTROL} (Autonomous or "
            f"User-Directed). Tell the person; do not retry", path=where, control=HOST_CONTROL) from None


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return exit_status(exc)
    if args.action in ("set", "clear"):
        return wc.emit(lambda: _write(args))
    return wc.emit(lambda: _dispatch(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
