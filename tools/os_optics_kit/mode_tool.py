"""The user's design mode, shared by every agent host: how far the agent organises a design on its own.

  os-optics-kit mode [show]        the mode in force, where it comes from, and what it asks of the agent
  os-optics-kit mode set MODE      save MODE as the user's setting: autonomous (自主设计) or user-directed (用户主导)
  os-optics-kit mode lens on|off   save optional Lens guidance (OS_OPTICS_LENS_GUIDANCE > lens_guidance > on)
  os-optics-kit mode farema [--config FILE]  inspect the process controls or preview a JSON file without saving
  os-optics-kit mode clear         remove the saved setting (autonomous applies)

autonomous, the default: lead the design and finish it on your own, deciding per task how to organise it; adopt
the design team (workflows/design-team.md) when the work is long or hard. user-directed: follow the user's
direction and do not start a team record, helpers or independent reviews on your own; every tool, skill and team
command stays available. In both modes the user's explicit request wins.

The mode in force is OS_OPTICS_DESIGN_MODE (a host's session override), else design_mode in the user settings file
$OS_OPTICS_USER_SETTINGS (default ~/.os-optics/settings.json), else autonomous. An agent reads it at the start of
each new brief. Output: one compact JSON document on stdout (exit 0). A refusal prints {"error": {"code",
"message", ...}} on stderr and exits 4: WRITE_DENIED when this process may not write the settings file (inside OS
Optics Agent's sandbox it may not unless the person chose Full access: the person changes the mode with Design mode
in the workbench header, or the host's OS_OPTICS_DESIGN_MODE decides it). set MODE writes nothing when MODE is
already saved, or is autonomous with nothing saved (a note says so). While OS_OPTICS_DESIGN_MODE decides the mode,
set and clear still save, and a note says the saved mode applies once the override is unset.
"""

from __future__ import annotations

import argparse
import os

from . import design_mode, farema
from . import workflow_common as wc


def build_parser() -> argparse.ArgumentParser:
    parser = wc.ArgumentParser(prog="os-optics-kit mode", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="action", metavar="{show,set,clear,lens,farema}")
    actions.add_parser("show", help="the mode in force (the default action)")
    chosen = actions.add_parser("set", help="save the user's design mode")
    chosen.add_argument("mode", help="autonomous | user-directed (also 自主设计 | 用户主导)")
    actions.add_parser("clear", help="remove the saved setting")
    lens = actions.add_parser("lens", help="save proactive Lens guidance without changing design mode")
    lens.add_argument("value", choices=tuple(design_mode.LENS_GUIDANCE))
    trial = actions.add_parser("farema", help="inspect OS_OPTICS_FAREMA (a JSON object) or preview a file")
    trial.add_argument("--config", metavar="FILE", help="preview this UTF-8 JSON file without activating it")
    return parser


def _dispatch(args) -> dict:
    if args.action == "farema":
        return farema.describe(args.config)
    if args.action == "lens":
        return design_mode.save_lens(args.value)
    if args.action == "set":
        return design_mode.save(args.mode)
    if args.action == "clear":
        return design_mode.clear()
    return design_mode.describe()


#: What an OS Optics host gives every shell call of its agents (``DSH_OSO_ROOT_SESSION_ID``), and the binding of a
#: conversation that has a requirement (``DSH_OSO_DESIGN_ID``).
HOST_ENVS = ("DSH_OSO_ROOT_SESSION_ID", "DSH_OSO_DESIGN_ID")
#: The person's own control for the mode in OS Optics Agent: the workbench header's select, with the labels the
#: app shows (as ``mode show`` gives ``label``).
HOST_CONTROL: dict = {"en": "Design mode", "zh": "设计模式", "where": "workbench header",
                      "choices": [design_mode.LABELS[mode] for mode in design_mode.MODES]}


def _in_host() -> bool:
    return any((os.environ.get(name) or "").strip() for name in HOST_ENVS)


def _write(args) -> dict:
    """``mode set`` / ``mode clear``: a settings file this process may not write is ``WRITE_DENIED``. In an OS Optics
    host the file lies outside the folders its sandbox lets a shell write (read-only and workspace-write alike) unless
    the person chose Full access, and the person changes the mode in the app instead: the refusal says so, or, while
    the host's ``OS_OPTICS_DESIGN_MODE`` decides the mode (the app's control is locked then), says that."""
    try:
        return wc.refuse_denied_writes(lambda: _dispatch(args))
    except wc.WorkflowError as exc:
        if exc.code != "WRITE_DENIED" or not _in_host():
            raise
        where = design_mode.settings_path().as_posix()
        if args.action == "lens":
            raise wc.WorkflowError(
                "WRITE_DENIED", f"Cannot save lens_guidance in {where}. The user can run "
                f"os-optics-kit mode lens {args.value} in their terminal or set "
                f"{design_mode.ENV_LENS}={args.value} for the session", path=where) from None
        state = design_mode.resolve()
        cannot = f"cannot write {where}: the design mode is the person's setting and this process may not write it here"
        if state["source"] == "env":
            raise wc.WorkflowError(
                "WRITE_DENIED", f"{cannot}; in this session the host's {design_mode.ENV_MODE} decides the mode "
                f"({state['mode']}), whatever is saved. Tell the person; do not retry", path=where,
                override=design_mode.ENV_MODE, mode=state["mode"]) from None
        choices = " or ".join(f"{label['en']} ({label['zh']})" for label in HOST_CONTROL["choices"])
        raise wc.WorkflowError(
            "WRITE_DENIED", f"{cannot}; in OS Optics Agent the person changes it with {HOST_CONTROL['en']} "
            f"({HOST_CONTROL['zh']}) in the {HOST_CONTROL['where']}: {choices}. Tell the person; do not retry",
            path=where, control=HOST_CONTROL) from None


def main(argv: list[str] | None = None) -> int:
    def workflow() -> dict:
        args = build_parser().parse_args(argv)
        return _write(args) if args.action in ("set", "clear", "lens") else _dispatch(args)

    return wc.emit(workflow)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
