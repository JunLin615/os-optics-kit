"""Check recorded optical paths and fit against a posed OS Mech assembly."""

from __future__ import annotations

from pathlib import Path

from .. import workflow_common as wc
from ..optical_paths import OpticalPathError
from .bridge import pick
from .workflow import check, read_object

__all__ = ["check", "pick"]


def main(argv: list[str] | None = None) -> int:
    def workflow():
        parser = wc.ArgumentParser(prog="os-optics-kit mechanical", description=__doc__)
        commands = parser.add_subparsers(dest="command", required=True)
        example = commands.add_parser("example", help="generate a traced singlet, sliding baffle and two bore options")
        example.add_argument("out", type=Path, help="new example directory")
        run = commands.add_parser("check", help="measure one operating pose, optionally compare an earlier check")
        run.add_argument("run", type=Path, help="verified Engine run directory (one configuration)")
        run.add_argument("assembly", type=Path, help="os-mech/assembly/1 JSON")
        run.add_argument("scene", type=Path, help="JSON with state, DESIGN to world frame, roles, optional positions, "
                         "requirements, gauges and plan bindings")
        run.add_argument("--out", type=Path, required=True, help="new evidence directory")
        face = commands.add_parser("pick", help="project a viewer selection onto the original CAD face")
        face.add_argument("assembly", type=Path, help="original os-mech/assembly/1 JSON")
        face.add_argument("directory", type=Path, help="check output directory with observation.json")
        face.add_argument("selection", type=Path, help="Display mesh pick JSON copied from the viewer")
        for operation in (run, face):
            operation.add_argument("--mech", default="os-mech", help="trusted OS Mech executable or Python interpreter")
            operation.add_argument("--timeout", type=float, default=120, help="seconds per OS Mech command (default 120)")
        run.add_argument("--ray-index", dest="ray_indices", type=int, action="append", help="0 chief, repeatable")
        run.add_argument("--per-group", type=int, help="sample limit per route and wavelength")
        run.add_argument("--view", action="store_true", help="write registered 3D view and visual report")
        run.add_argument("--allow-export", action="store_true",
                         help="confirm rights to export the observation mesh, views and their contents")
        run.add_argument("--compare", type=Path, help="previous evidence directory for the same optical sample")
        args = vars(parser.parse_args(argv))
        command = args.pop("command")
        if command == "example":
            from .example import create_example

            create_example(args["out"])
            return dict(status="COMPLETED", out=str(args["out"]))
        try:
            args["assembly"] = read_object(args["assembly"])
            if command == "pick":
                args["observation"] = read_object(args.pop("directory") / "observation.json")
                args["selection"] = read_object(args["selection"])
                return pick(**args)
            args["scene"] = read_object(args["scene"])
            report = check(**args)
        except OpticalPathError as exc:
            raise wc.WorkflowError("NO_OPTICAL_PATHS", str(exc), metadata=exc.metadata) from None
        except ValueError as exc:
            raise wc.WorkflowError("MECHANICAL_CHECK_INVALID", str(exc)) from None
        keys = ("status", "state", "by_path", "fit_status", "gauge_status", "unresolved_pairs", "optical_status",
                "query_id")
        return dict(report=str(args["out"] / "report.json"), **{k: report[k] for k in keys if k in report})

    return wc.emit(workflow, exit_codes={"COMPLETED": 0, "CLEAR": 0, "BLOCKED": 1, "FAIL": 1, "UNKNOWN": 3,
                                         "ok": 0, "unknown": 3})
