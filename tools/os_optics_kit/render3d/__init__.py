"""Render verified optical runs and optional checked hardware with a local OS Render executable."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .. import workflow_common as wc
from .client import DENOISERS, PRESETS
from .workflow import pick, render

__all__ = ["render", "pick"]


def _size(text):
    try:
        width, height = text.lower().split("x")
        return int(width), int(height)
    except ValueError:
        raise argparse.ArgumentTypeError("expected WIDTHxHEIGHT") from None


def _parser(select):
    p = wc.ArgumentParser(prog="os-optics-kit render3d" + (" pick" if select else ""),
                          description=pick.__doc__ if select else __doc__,
                          epilog=None if select else "Inspect pixels with os-optics-kit render3d pick DIR X Y --help")
    p.add_argument("--renderer", default="os-render", help="trusted local OS Render executable or interpreter")
    if select:
        p.add_argument("directory", type=Path)
        p.add_argument("x", type=int)
        p.add_argument("y", type=int)
        p.add_argument("--layer", choices=("frame", "paths", "clips"), default="frame")
        return p
    p.add_argument("run", type=Path, help="verified Engine run (one configuration)")
    p.add_argument("--out", type=Path, required=True, help="new export directory outside all inputs")
    p.add_argument("--allow-export", action="store_true", help="confirm rights to export all design and CAD data")
    p.add_argument("--mechanical", type=Path, help="mechanical check directory made with --view --allow-export")
    p.add_argument("--style", choices=("engineering", "section", "product"), default="engineering")
    p.add_argument("--rays", choices=("viewer", "chief", "checked", "none"),
                   help="default viewer, checked with hardware, none in Studio")
    p.add_argument("--path", action="append", dest="paths", default=[], help="beam or checked path ID (repeatable)")
    for flag in ("--hide", "--only"):
        p.add_argument(flag, action="append", default=[], metavar="ID",
                       help="mesh, part, member, surface or part class (repeatable)")
    p.add_argument("--size", type=_size, help="WIDTHxHEIGHT, default 960x540 or saved size")
    p.add_argument("--view", help="Viewer preset, e.g. iso, front, top, path_horizontal, beam_axis")
    p.add_argument("--angles", type=float, nargs=2, metavar=("AXIS", "ELEVATION"), help="Viewer angles in degrees")
    p.add_argument("--roll", type=float, metavar="DEG", help="rotate around the line of sight with --angles")
    p.add_argument("--focus", help="frame one part ID")
    p.add_argument("--zoom", type=float, default=1.0)
    p.add_argument("--perspective", action="store_true")
    p.add_argument("--offset", type=float, default=0, help="section plane offset in mm towards the eye")
    p.add_argument("--camera-from", type=Path, help="lock to a previous render3d directory")
    p.add_argument("--compare", type=Path, help="lock camera and compare visible frame channels with this directory")
    p.add_argument("--device", choices=("cpu", "auto", "cuda"), default="cpu", help="CUDA requires product style")
    p.add_argument("--preset", choices=PRESETS, help="Studio lighting for --style product (default precision)")
    p.add_argument("--denoise", choices=DENOISERS, help="product display smoothing: kit (default), none, "
                   "or native OptiX (requires --device cuda)")
    p.add_argument("--spp", type=int, default=64, help="Studio samples per pixel (default 64)")
    p.add_argument("--exposure", type=float, default=0, help="exposure in EV")
    p.add_argument("--memory-mb", type=int, default=4096, help="OS Render memory budget (default 4096)")
    p.add_argument("--vram-mb", type=int, default=2048, help="Studio CUDA budget (default 2048)")
    return p


def main(argv: list[str] | None = None) -> int:
    def workflow():
        args = list(sys.argv[1:] if argv is None else argv)
        select = args[:1] == ["pick"]
        options = vars(_parser(select).parse_args(args[1:] if select else args))
        try:
            if select:
                return pick(**options)
            manifest = render(**options)
        except (ValueError, OSError) as exc:
            raise wc.WorkflowError("RENDER3D_INVALID", str(exc)) from None
        out = options["out"]
        source = manifest["source"]
        result = dict(status="COMPLETED", manifest=str(out / "render.json"), image=str(out / manifest["image"]),
                      optical_status=source["optical_status"], backend=manifest["backend"], fallback=manifest["fallback"])
        if manifest["style"] == "product":
            result.update(preset=manifest["preset"], denoise=manifest["denoise"])
        if source["mechanical"]:
            result["mechanical"] = {k: source["mechanical"][k] for k in ("status", "by_path", "fit_status")}
        if manifest["comparison"]:
            result["changes"] = manifest["comparison"]["changes"]
        return result

    return wc.emit(workflow, exit_codes={"COMPLETED": 0, "ok": 0, "miss": 1, "ambiguous": 3})
