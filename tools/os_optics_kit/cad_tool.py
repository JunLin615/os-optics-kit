"""Import STEP, IGES or STL parts into a native OS Optics Project (optics as exact surfaces, mechanics as opaque facets),
and export a Project's lens elements as STEP solids with ISO 10110 drawings (PDF and DXF).

  os-optics-kit cad inspect FILE [--report R.json]
  os-optics-kit cad import FILE --out P.json [--material NAME] [--into BENCH.json --position X,Y,Z --quaternion W,X,Y,Z]
  os-optics-kit cad export PROJECT --lens ID [--lens ID ...] --out DIR [--spec SPEC.json]
  os-optics-kit cad spec PROJECT --out SPEC.json [--from FILE]

``inspect`` reads the file and states its unit, bodies, faces and the optic each body's analytic faces make (if any),
without writing a Project. ``import`` writes a Project: each recognized optic becomes a declared model traced on its exact
surfaces (spheres, planes, cylinders, cones, tori) with the material you name; the mechanical bodies become one opaque
facet solid (every face absorbs); with ``--into`` the parts are added to a copy of an existing Project. A report beside
the Project states, per body, its role, the surfaces and how exactly each was established, and what was not imported.

Roles (``--role``, ``--body BODY=ROLE``): ``auto`` (default: a recognized optic with a named material is that optic, a
recognized optic without one is refused, anything else is mechanical), ``lens``, ``window``, ``prism``, ``mirror``,
``mechanical``, ``ignore``. Materials are never read from the CAD file: name a catalog glass (``--material N-BK7``,
``--material B2=N-SF5``) or a material file (``--material B1=glass.json``).

Bindings (``--body``, ``--material [BODY=]``, ``--reflect``) are honoured or refused, never dropped: an unknown body, two
different values for one body, or a binding the role never uses (a glass on a mirror, mechanical or ignored body, a
mirrored face on a mechanical or ignored body, a glass without a body that no body takes) is refused with nothing
written; a body bound to a glass or a mirrored face that its geometry cannot honour is not imported (``INCOMPLETE``),
never made opaque mechanics. With several bodies the glass without a body goes to the recognized optics only, the
others become mechanics (warning ``MATERIAL_NOT_APPLIED``); a role the geometry does not match is modelled as the
geometry (warning ``ROLE_KIND_MISMATCH``). No output replaces an input (the CAD file, ``--into``, ``--catalog``, a
material file).

``export`` writes, per selected glass element (``L1``; ``UNIT/MEMBER``; ``UNIT/MEMBER:G2`` for one glass of a cemented
group; a unit id for all its lenses), a millimetre STEP solid of the nominal lens and one dimensioned drawing as PDF and
DXF, named by part number, plus ``export.json``. Tolerances, ISO 10110 codes, coatings, chamfers and part numbers come
from ``--spec`` only; a part missing a required value is a ``QUOTATION_DRAFT`` listing the missing fields, and an
element whose geometry cannot be exported is ``UNSUPPORTED`` with its problems and no files. One whose drawing cannot
be laid out keeps its checked STEP file alone and is ``INCOMPLETE``.

``spec`` writes a spec file with one entry per lens and the part ID each entry was written for. With ``--from`` it takes an
existing spec or a ``dfx check`` requirements file: after an edit, each entry goes to the lens it was written for, and one
whose lens has changed is listed (``INCOMPLETE``) for you to check. ``export`` refuses a spec whose part IDs do not match.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from . import workflow_common as wc

#: Statuses of this tool and their exit codes: a Project of every part, or of some parts (the report lists the rest);
#: export: every part exported for production, or drafts, some elements unsupported or without their drawing, nothing
#: exported.
EXIT_CODES = {"INSPECTED": 0, "IMPORTED": 0, "INCOMPLETE": 2,
              "EXPORTED": 0, "QUOTATION_DRAFT": 2, "NOTHING_EXPORTED": 2, "SPEC_WRITTEN": 0}
ROLES = ("auto", "lens", "window", "prism", "mirror", "mechanical", "ignore")
UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "um": 0.001, "in": 25.4}


def _triple(text: str) -> list[float]:
    try:
        values = [float(v) for v in text.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError(f"three numbers separated by commas, got {text!r}") from None
    if len(values) != 3:
        raise argparse.ArgumentTypeError(f"three numbers separated by commas, got {text!r}")
    return values


def _quaternion(text: str) -> list[float]:
    try:
        values = [float(v) for v in text.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError(f"four numbers W,X,Y,Z, got {text!r}") from None
    if len(values) != 4:
        raise argparse.ArgumentTypeError(f"four numbers W,X,Y,Z, got {text!r}")
    return values


def _positive(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"a positive number, got {text!r}") from None
    if not (value > 0.0 and math.isfinite(value)):
        raise argparse.ArgumentTypeError(f"a positive number, got {text!r}")
    return value


def _binding(text: str) -> tuple[str, str]:
    body, equals, value = text.partition("=")
    if not equals or not body.strip() or not value.strip():
        raise argparse.ArgumentTypeError(f"BODY=VALUE (a body id from 'cad inspect', e.g. B2=mechanical), got {text!r}")
    return body.strip(), value.strip()


def _material(text: str) -> tuple[str | None, str]:
    body, equals, value = text.partition("=")
    if equals and body.strip() and value.strip() and body.strip()[:1] in "Bb" and body.strip()[1:].isdigit():
        return body.strip().upper(), value.strip()
    if not text.strip():
        raise argparse.ArgumentTypeError("a material name or file, optionally BODY=NAME")
    return None, text.strip()


def build_parser() -> argparse.ArgumentParser:
    parser = wc.ArgumentParser(prog="os-optics-kit cad", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True, metavar="{inspect,import,export,spec}")

    def common(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("file", type=Path, help="a .step/.stp, .iges/.igs or .stl file")
        sub.add_argument("--units", choices=sorted(UNITS), help="length unit of an STL file (STL states none; default mm, "
                         "stated as assumed); for STEP or IGES it overrides the unit the file states")
        sub.add_argument("--report", type=Path, help="JSON report to write (inspect: optional; import: default "
                         "<out stem>.cad-report.json beside --out)")
        sub.add_argument("--overwrite", action="store_true", help="replace existing outputs")
        sub.add_argument("--axis-direction", type=_triple, metavar="X,Y,Z",
                         help="the light direction along the optical axes, in the CAD frame (default: the axis sign whose "
                         "largest component is positive)")

    inspect = commands.add_parser("inspect", help="state the file's unit, bodies, faces and recognized optics",
                                  description="Read a CAD file and state its unit, bodies, analytic faces and recognized optics.")
    common(inspect)
    imp = commands.add_parser("import", help="write a Project of the file's parts",
                              description="Write a native Project of a CAD file's parts (optics exact, mechanics as opaque facets).")
    common(imp)
    imp.add_argument("--out", type=Path, required=True, help="the Project JSON to write")
    imp.add_argument("--into", type=Path, metavar="BENCH.json", help="add the parts to a copy of this Project (it is not modified)")
    imp.add_argument("--position", type=_triple, metavar="X,Y,Z", help="where the CAD origin goes in the design frame (mm, "
                     "default 0,0,0)")
    imp.add_argument("--quaternion", type=_quaternion, metavar="W,X,Y,Z", help="rotation of the CAD frame into the design "
                     "frame (default 1,0,0,0)")
    imp.add_argument("--name", help="instance id prefix of the imported components (default: from the file name)")
    imp.add_argument("--role", choices=ROLES, default="auto", help="role of every body not named by --body (default auto)")
    imp.add_argument("--body", type=_binding, action="append", default=[], metavar="BODY=ROLE",
                     help="role of one body (ids from 'cad inspect'); repeatable")
    imp.add_argument("--material", type=_material, action="append", default=[], metavar="[BODY=]NAME",
                     help="glass of the transmissive optics: a catalog name (N-BK7, CDGM:H-K9L) or a material JSON file; "
                     "BODY=NAME for one body; repeatable")
    imp.add_argument("--catalog", type=Path, help="public optical catalog JSON to resolve material names in (default: the "
                     "local catalog store)")
    imp.add_argument("--reflect", type=_binding, action="append", default=[], metavar="BODY=FACE",
                     help="the reflecting face of a mirror body (face id from 'cad inspect'); repeatable")
    imp.add_argument("--fit-aspheres", action="store_true", help="fit an even asphere to a free-form optical face (stated "
                     "as fitted, with its residual); without it such a face is refused")
    imp.add_argument("--wavelength-nm", type=_positive, help="probe wavelength (default 587.6 nm, inside the materials' band)")
    imp.add_argument("--no-probe", action="store_true", help="add no probe beam and observation plane")
    imp.add_argument("--deflection", type=_positive, metavar="MM", help="largest distance of the mechanical facets from the "
                     "CAD faces (default 0.05 mm; made coarser when the facets exceed the Engine's limits)")
    imp.add_argument("--chord-deviation", type=_positive, metavar="MM", help="STL: the largest distance of its facets from the "
                     "part they approximate (the export tolerance)")
    imp.add_argument("--facets", choices=("exact",), help="STL: the facets are the part itself (a polyhedral part)")
    exp = commands.add_parser("export", help="write STEP solids and ISO 10110 drawings (PDF, DXF) of a Project's lenses",
                              description="Write, per selected glass element, a millimetre STEP solid of the nominal "
                              "lens and a dimensioned, toleranced drawing (PDF and DXF), plus export.json.")
    exp.add_argument("project", type=Path, help="a Project JSON file or a saved run directory")
    exp.add_argument("--lens", action="append", required=True, metavar="ID",
                     help="a lens element id: L1, UNIT/MEMBER, UNIT/MEMBER:G1 (one glass of a cemented group) or a unit "
                     "id (all its lenses); repeatable or comma-separated")
    exp.add_argument("--out", type=Path, required=True, help="the output directory (new or empty, or --overwrite)")
    exp.add_argument("--spec", type=Path, metavar="SPEC.json", help="manufacturing values per part: part numbers, "
                     "tolerances, ISO 10110 codes, coatings, chamfers (without it every drawing is a quotation draft)")
    exp.add_argument("--configuration", metavar="ID", help="the configuration of a Project that has several")
    exp.add_argument("--catalog", type=Path, help="public optical catalog JSON for catalog parts (default: the local "
                     "catalog store)")
    exp.add_argument("--max-deviation", type=_positive, metavar="MM", help="largest distance a surface the STEP file "
                     "approximates may lie from the exact one (default 0.0001 mm)")
    exp.add_argument("--overwrite", action="store_true", help="replace the outputs of an earlier export in --out")
    spec = commands.add_parser("spec", help="write a spec file with the part ID of each lens, or bring one up to date",
                               description="Write a manufacturing spec with one entry per lens of the Project and the part "
                               "ID it is for. With --from, write an existing spec or requirements file with each entry at "
                               "the lens it was written for.")
    spec.add_argument("project", type=Path, help="a Project JSON file or a saved run directory")
    spec.add_argument("--from", dest="source_file", type=Path, metavar="FILE", help="a spec of 'cad export' or a "
                      "requirements file of 'dfx check' (it is not modified)")
    spec.add_argument("--out", type=Path, required=True, metavar="SPEC.json", help="the file to write")
    spec.add_argument("--configuration", metavar="ID", help="the configuration of a Project that has several")
    spec.add_argument("--catalog", type=Path, help="public optical catalog JSON for catalog parts (default: the local "
                      "catalog store)")
    spec.add_argument("--overwrite", action="store_true", help="replace an existing --out")
    return parser


def main(argv: list[str] | None = None) -> int:
    def workflow() -> dict:
        # Parsed inside emit: a usage error (``--position -1,0,0`` reads as an option; give ``--position=-1,0,0``) is a
        # JSON error with exit 4, not a traceback.
        args = build_parser().parse_args(argv)
        if args.command == "export":
            from .cad import lens_export

            return lens_export.export_lenses(args)
        if args.command == "spec":
            from .cad import part_ids

            return part_ids.write_spec(args)
        from .cad import assemble

        wc.refuse_directory(args.report)
        return assemble.inspect_file(args) if args.command == "inspect" else assemble.import_file(args)

    return wc.emit(lambda: wc.refuse_denied_output(workflow), EXIT_CODES)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
