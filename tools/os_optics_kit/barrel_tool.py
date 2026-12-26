"""Put a provisional barrel around a coaxial lens or lens group, and measure which light it takes.

  os-optics-kit barrel generate PROJECT --lens ID [--lens ID ...] --out HOUSED.json [--report R.json]
  os-optics-kit barrel compare HOUSED.json --out COMPARE.json [--project PROJECT]
  os-optics-kit barrel check HOUSED.json [--project PROJECT]

``generate`` sizes an opaque, perfectly absorbing tube from the outer dimensions of the named lenses (their glass or stop
plate, never their clear apertures) and writes a *derived* Project: a copy of PROJECT with the tube as one more part. PROJECT
is not changed; the glass, the stop and the light sources are the same in the copy. ``--style stepped`` gives each lens its
own bore. Lips at the ends and baffles in the gaps narrow the bore where you ask. A bore smaller than the glass is refused
with the radius it needs; it is never enlarged for you. Generated again, the earlier barrel is replaced.

``compare`` traces the same launched rays through HOUSED.json without and with its barrel and states, per light source and
wavelength, how much of the launched light reaches the observation planes on either side, and which wall of the barrel stops
the rest. A barrel whose lenses or configuration changed after it was generated is refused as stale; ``check`` says whether
it is.

The barrel is not a mechanical design: no threads, seats, tolerances or stresses. Lengths are in mm; places along the axis are
measured from the first named lens's origin, along its local +Z.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from . import workflow_common as wc

EXIT_CODES = {"GENERATED": 0, "CURRENT": 0, "STALE": 2, "COMPARED": 0, "INCOMPLETE": 2}
REPORT_SCHEMA = "os-optics-kit.barrel-report"
REPORT_VERSION = 1


def _numbers(text: str, least: int, most: int, form: str) -> tuple[float, ...]:
    try:
        values = tuple(float(v) for v in text.split(","))
    except ValueError:
        values = ()
    if not least <= len(values) <= most or any(v != v or abs(v) > 1e6 for v in values):
        raise argparse.ArgumentTypeError(f"{form} in mm, got {text!r}")
    return values


def _length(text: str) -> float:
    return _numbers(text, 1, 1, "a length")[0]


def _lip(text: str) -> tuple[float, float]:
    values = _numbers(text, 1, 2, "RADIUS or RADIUS,THICKNESS")
    return values[0], values[1] if len(values) == 2 else 1.0


def _baffle(text: str) -> tuple[float, float, float]:
    values = _numbers(text, 2, 3, "Z,RADIUS or Z,RADIUS,THICKNESS")
    return values[0], values[1], values[2] if len(values) == 3 else 1.0


def _bore(text: str) -> tuple[str | None, float]:
    lens, equals, value = text.rpartition("=")
    return (lens if equals else None), _length(value)


def build_parser() -> argparse.ArgumentParser:
    parser = wc.ArgumentParser(prog="os-optics-kit barrel", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True, metavar="{generate,compare,check}")
    gen = commands.add_parser("generate", help="write a copy of a Project with a barrel around the named lenses",
                              description="Write a copy of a Project with an opaque, absorbing barrel around the named lenses.")
    gen.add_argument("project", type=Path, help="the Project JSON (it is not changed)")
    gen.add_argument("--lens", action="append", required=True, metavar="ID",
                     help="a lens, a stop or a compound unit to house; repeat for a group. The first one sets the axis")
    gen.add_argument("--configuration", metavar="ID", help="the configuration to house, for a Project with several")
    gen.add_argument("--out", type=Path, required=True, metavar="HOUSED.json", help="the derived Project to write")
    gen.add_argument("--report", type=Path, metavar="R.json", help="also write the dimensions, assumptions and warnings as JSON")
    gen.add_argument("--name", default="BARREL", help="the barrel's part id (default BARREL)")
    gen.add_argument("--style", choices=("straight", "stepped"), default="straight",
                     help="one bore for all lenses (default), or a bore per lens with the steps in the gaps")
    gen.add_argument("--clearance", type=_length, default=0.1, metavar="MM",
                     help="radial gap between the glass and a bore you do not state (default 0.1)")
    gen.add_argument("--bore-radius", type=_bore, action="append", default=[], metavar="[ID=]MM",
                     help="state the bore radius, for the whole bore or (stepped) for one lens; refused when the glass does not fit")
    gen.add_argument("--wall", type=_length, default=2.0, metavar="MM", help="thinnest wall (default 2)")
    gen.add_argument("--front-extension", type=_length, default=2.0, metavar="MM",
                     help="how far the barrel reaches before the first lens (default 2)")
    gen.add_argument("--back-extension", type=_length, default=2.0, metavar="MM",
                     help="how far it reaches behind the last lens (default 2)")
    gen.add_argument("--front-lip", type=_lip, metavar="R[,T]", help="a lip of inner radius R and thickness T (default 1) at the front")
    gen.add_argument("--back-lip", type=_lip, metavar="R[,T]", help="the same at the back")
    gen.add_argument("--baffle", type=_baffle, action="append", default=[], metavar="Z,R[,T]",
                     help="a ring of inner radius R from Z on, T thick (default 1), in a gap between the lenses; repeatable")
    gen.add_argument("--facet-error", type=_length, default=0.02, metavar="MM",
                     help="how far the flat facets may stand outside the round walls (default 0.02; never inside)")
    gen.add_argument("--overwrite", action="store_true", help="replace existing outputs")

    com = commands.add_parser("compare", help="trace the same rays without and with the barrel",
                              description="Trace the same launched rays without and with a Project's generated barrel.")
    com.add_argument("housed", type=Path, help="a Project written by 'barrel generate'")
    com.add_argument("--out", type=Path, required=True, metavar="COMPARE.json", help="the comparison to write")
    com.add_argument("--project", type=Path, metavar="PROJECT.json", help="the source Project: also refuse a barrel it has outgrown")
    com.add_argument("--monitor", action="append", default=[], metavar="ID",
                     help="count light on this observation plane only (default: every plane behind the lenses and the barrel)")
    com.add_argument("--source", action="append", default=[], metavar="ID", help="compare this light source only; repeatable")
    com.add_argument("--beam-diameter", type=_length, metavar="MM",
                     help="fill a parallel beam of this diameter along each source's axis, for a Project that declares no "
                     "system_aperture (default: the source's own Gaussian profile)")
    com.add_argument("--rays", type=int, default=96, metavar="N", help="rays per source and wavelength (default 96)")
    com.add_argument("--overwrite", action="store_true", help="replace an existing output")

    chk = commands.add_parser("check", help="say whether a barrel still fits its lenses",
                              description="Say whether a generated barrel still fits the lenses it was generated for.")
    chk.add_argument("housed", type=Path, help="a Project written by 'barrel generate'")
    chk.add_argument("--project", type=Path, metavar="PROJECT.json", help="the source Project, compared as it is now")
    return parser


def _read(path: Path) -> dict[str, Any]:
    wc.refuse_unreadable(path, kind="file")  # a closed input is READ_DENIED, not a missing one
    if not path.is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"{path} is not a file")
    try:
        document = wc.read_json(path)
    except (OSError, ValueError) as exc:
        raise wc.WorkflowError("PROJECT_INVALID", f"{path} is not a Project JSON: {exc}") from None
    if not isinstance(document, dict) or not isinstance(document.get("components"), list):
        raise wc.WorkflowError("PROJECT_INVALID", f"{path} is not a Project (it has no components)")
    return document


def _generate(args: argparse.Namespace) -> dict[str, Any]:
    from . import pattern_files
    from .barrel import derive
    from .cad import assemble

    for path in filter(None, (args.out, args.report)):
        assemble._check_new(path, args.overwrite, (args.project,))
    if args.report is not None and assemble._same(args.out, args.report):
        raise wc.WorkflowError("BAD_ARGUMENT", "--out and --report are one file")
    options = derive.Options(
        lenses=tuple(args.lens), name=args.name, style=args.style, clearance=args.clearance, wall=args.wall,
        front_extension=args.front_extension, back_extension=args.back_extension, bore_radius=tuple(args.bore_radius),
        front_lip=args.front_lip, back_lip=args.back_lip, baffles=tuple(args.baffle), facet_error=args.facet_error)
    document = _read(args.project)
    housed, facts = derive.generate(document, options, configuration=args.configuration, pattern_dir=args.project.parent)
    report = {"schema": REPORT_SCHEMA, "schema_version": REPORT_VERSION, "command": "generate", "status": "GENERATED",
              "source_project": args.project.name, "housed_project": args.out.name, **facts}
    outputs = [(args.out, assemble._project_text(housed))]
    if args.report is not None:
        outputs.append((args.report, wc.json_text(report)))
    pattern_files.carry(housed, args.project.parent, args.out.parent, overwrite=args.overwrite)
    assemble._write_together(outputs, args.overwrite)
    return {"status": "GENERATED", "out": str(args.out.resolve()),
            **({"report": str(args.report.resolve())} if args.report is not None else {}),
            **{k: facts[k] for k in ("barrel_id", "lenses", "configuration_id", "dimensions", "assumptions", "replaced", "warnings")},
            "wall_excess_mm": facts["geometry"]["wall_excess_mm"],
            "next_command": ["os-optics-kit", "barrel", "compare", str(args.out), "--out", "compare.json"]}


def _states(args: argparse.Namespace) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from .barrel import derive

    housed = _read(args.housed)
    barrels = derive.find(housed)
    if not barrels:
        raise wc.WorkflowError("NO_BARREL", f"{args.housed.name} has no generated barrel; write one with 'os-optics-kit barrel "
                               "generate'")
    source = _read(args.project) if args.project is not None else None
    return housed, [derive.state(housed, b, source) for b in barrels]


def _check(args: argparse.Namespace) -> dict[str, Any]:
    _, states = _states(args)
    return {"status": "STALE" if any(s["status"] == "STALE" for s in states) else "CURRENT", "barrels": states,
            "source_compared": args.project is not None}


def _compare(args: argparse.Namespace) -> dict[str, Any]:
    from .barrel import compare
    from .cad import assemble

    assemble._check_new(args.out, args.overwrite, (args.housed, args.project))
    housed, states = _states(args)
    stale = [r for s in states for r in s["reasons"]]
    if stale:
        raise wc.WorkflowError("BARREL_STALE", f"{stale[0]['message']}: generate the barrel again before comparing", reasons=stale)
    found = compare.compare(housed, monitors=args.monitor, sources=args.source, rays=args.rays,
                            beam_diameter=args.beam_diameter)
    report = {"schema": REPORT_SCHEMA, "schema_version": REPORT_VERSION, "command": "compare", "housed_project": args.housed.name,
              "engine": wc.engine_identity(), "barrels": states, **found}
    assemble._write_together([(args.out, wc.json_text(report))], args.overwrite)
    keys = ("wavelength_nm", "bare_fraction", "housed_fraction", "lost_fraction", "blocked_by")
    rows = [{k: f[k] for k in ("source_id", "field_angle_deg", "object_height_mm", "status", "code", "message") if k in f}
            | ({"wavelengths": [{k: w[k] for k in keys if k in w} for w in f["wavelengths"]]} if "wavelengths" in f else {})
            for f in found["fields"]]
    return {"status": found["status"], "out": str(args.out.resolve()), "fields": wc.bounded(rows, 12)}


def main(argv: list[str] | None = None) -> int:
    def workflow() -> dict[str, Any]:
        args = build_parser().parse_args(argv)
        return {"generate": _generate, "compare": _compare, "check": _check}[args.command](args)

    return wc.emit(lambda: wc.refuse_denied_output(workflow), EXIT_CODES)


if __name__ == "__main__":
    raise SystemExit(main())
