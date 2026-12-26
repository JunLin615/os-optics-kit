"""Hand-off exports of a Project's optics: ``export zmx`` writes the whole coaxial system as a sequential ``.zmx`` subset.

The file, the surface table it was written from and every entry of the conversion come from the Engine's prescription
writer (``os_optics.prescription.export_prescription``); this command chooses the output names, records the inputs and
the producer, and turns the Engine's report into a loss log. A refused system writes no ``.zmx`` file at all: the loss
log names each component, surface or field the file could not state, and the command exits 1.

``export tolerance-report`` (``export_tolerance``) writes a tolerance budget, the Monte Carlo yield and the
compensators of saved tolerance and sensitivity studies, with the same loss log; it needs no Engine.

``export compare`` (``export_compare``) reads an exported file again and compares it with its source Project.

``export agf`` (``export_agf``) writes the glasses the Project declares as an AGF glass catalog, read back by the Engine's
AGF reader.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import _engine, _version, workflow_common as wc

ZMX_NAME = "system.zmx"
TABLE_NAME = "surface-table.json"
LOSS_LOG_NAME = "loss-log.json"
LOSS_LOG_SCHEMA = "os-optics-kit.loss-log"
LOSS_LOG_VERSION = 1
#: The command's own outputs: an --overwrite removes exactly these before writing.
PRODUCED = (ZMX_NAME, TABLE_NAME, LOSS_LOG_NAME)
#: Entry statuses, best first (the Engine's vocabulary).
STATUSES = ("EXACT", "DEGRADED", "REFUSED")
EXIT_CODES = {"EXPORTED": 0, "REFUSED": 1}
#: Engine refusals that are input errors, not a system the file cannot state: an invalid Project, an unknown
#: --configuration, or none for a Project that has configurations. They exit 4 with the loss log kept as the diagnosis.
INPUT_ERRORS = ("PROJECT_INVALID", "CONFIGURATION_UNKNOWN", "CONFIGURATION_REQUIRED")


def _writer():
    """The Engine's prescription writer, or ``ENGINE_FEATURE_UNAVAILABLE`` when the installed Engine has none."""
    from os_optics import prescription

    writer = getattr(prescription, "export_prescription", None)
    if writer is None:
        raise wc.WorkflowError(
            "ENGINE_FEATURE_UNAVAILABLE", "The installed os-optics has no prescription writer "
            "(os_optics.prescription.export_prescription); install an os-optics build that provides it to export a .zmx file.",
            installed=_engine.engine_version())
    return writer


def _catalog(path: Path | None) -> tuple[object, dict]:
    """The catalog the writer uses and its identity. ``--catalog``: the file's bytes, loaded from the bytes that are
    hashed (path, SHA-256, size). Otherwise the active catalog, loaded only if the writer needs it: the identity then
    records the release actually used (``used``) beside the store's active release (``active``), filled in after the
    writer runs."""
    if path is None:
        identity: dict = {"path": None, "used": None}

        def active():
            from os_optics.local import load_public_catalog

            catalog = load_public_catalog()
            identity["used"] = {"catalog_version": catalog.catalog_version}
            return catalog

        return active, identity
    wc.refuse_unreadable(path, kind="file")  # a closed input is READ_DENIED, not a missing one
    if not path.is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"Catalog does not exist or is not a file: {path}")
    from os_optics.local import LocalRunError, load_public_catalog

    data = path.read_bytes()
    try:
        catalog = load_public_catalog(data)
    except LocalRunError as exc:
        raise wc.WorkflowError("CATALOG_INVALID", str(exc), catalog=str(path),
                               problems=[p.as_dict() for p in exc.problems]) from exc
    return catalog, {"path": path.absolute().as_posix(), "sha256": wc.sha256_bytes(data), "bytes": len(data)}


def project_file(path: Path) -> Path:
    """The Project a command reads: the file given, or the ``project.json`` of a run directory."""
    path = Path(path).absolute()
    return path / "project.json" if path.is_dir() else path


def _project(path: Path) -> tuple[dict, bytes]:
    wc.refuse_unreadable(path, kind="file")
    if not path.is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"Project does not exist or is not a file: {path}")
    data = path.read_bytes()
    try:
        document = json.loads(data)
    except (UnicodeDecodeError, ValueError) as exc:
        raise wc.WorkflowError("PROJECT_UNREADABLE", f"{path} is not a JSON document: {exc}") from exc
    if not isinstance(document, dict):
        raise wc.WorkflowError("PROJECT_UNREADABLE", f"{path} does not hold a Project object")
    return document, data


def _file(path: Path, data: bytes) -> dict:
    return {"name": path.name, "sha256": wc.sha256_bytes(data), "bytes": len(data)}


def _entries(report: dict) -> list[dict]:
    """The Engine's entries, each marked with its producer (the kit adds its own codes under ``"kit"``)."""
    return [{"source": "engine", **entry} for entry in report.get("entries") or ()]


def _counts(entries: list[dict]) -> dict:
    counts = {status: 0 for status in STATUSES}
    for entry in entries:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    return counts


def refused_entries(entries: list[dict]) -> dict:
    """The refused loss-log entries a command prints: ``shown`` and ``omitted`` (``wc.bounded``), and ``details``, the text
    of each shown entry in the same order: what is wrong and what to do."""
    refused = [e for e in entries if e["status"] == "REFUSED"]
    out = wc.bounded([{"code": e["code"], "where": e.get("where"), "field": e.get("field")} for e in refused], 10)
    return {**out, "details": [e["detail"] for e in refused[:len(out["shown"])]]}


def export_zmx(args) -> dict:
    project_path = project_file(args.project)
    out_dir = Path(args.out).absolute()
    document, data = _project(project_path)
    keep = (project_path, args.catalog)
    wc.check_output(out_dir, args.overwrite, PRODUCED, keep=keep)
    writer = _writer()
    catalog, catalog_input = _catalog(args.catalog)
    result = writer(document, format="zmx", configuration_id=args.configuration, glass=args.glass, catalog=catalog)
    if catalog_input["path"] is None:  # read after the writer, which may have installed the active catalog
        catalog_input["active"] = wc.catalog_identity()
    report = result.report
    entries = _entries(report)
    written = result.text is not None
    files: dict[str, dict] = {}
    out_dir = wc.prepare_output(out_dir, args.overwrite, PRODUCED, keep=keep)
    if written:
        zmx = result.text.encode("utf-8")
        # The writer's text, byte for byte: its CRLF line ends are part of the format.
        wc.write_text_atomic(out_dir / ZMX_NAME, result.text)
        files["zmx"] = _file(out_dir / ZMX_NAME, zmx)
        table = wc.json_text(report["surface_table"])
        wc.write_text_atomic(out_dir / TABLE_NAME, table)
        files["surface_table"] = _file(out_dir / TABLE_NAME, table.encode("utf-8"))
    loss_log = {
        "schema": LOSS_LOG_SCHEMA, "schema_version": LOSS_LOG_VERSION,
        "export": "zmx", "status": report["status"], "written": written,
        "inputs": {"project": {"path": project_path.as_posix(), "sha256": wc.sha256_bytes(data)},
                   "configuration": args.configuration, "glass": args.glass,
                   "catalog": catalog_input},
        "producer": {"kit_version": _version.__version__, **wc.engine_identity(), "writer": report["format"]},
        "files": files,
        "counts": _counts(entries),
        "refused": report.get("refused") or [],
        "entries": entries,
        "read_back": report.get("read_back"),
    }
    wc.write_json_atomic(out_dir / LOSS_LOG_NAME, loss_log)
    invalid = next((e for e in entries if e["status"] == "REFUSED" and e["code"] in INPUT_ERRORS), None)
    if invalid is not None:
        raise wc.WorkflowError(invalid["code"], invalid["detail"], where=invalid.get("where"), field=invalid.get("field"),
                               loss_log=(out_dir / LOSS_LOG_NAME).as_posix())
    summary = {
        "status": "EXPORTED" if written else "REFUSED",
        "export_status": report["status"],
        "out": out_dir.as_posix(),
        "files": {key: value["name"] for key, value in files.items()} | {"loss_log": LOSS_LOG_NAME},
        "counts": loss_log["counts"],
        "refused": refused_entries(entries),
        "degraded": sorted({e["code"] for e in entries if e["status"] == "DEGRADED"}),
    }
    return summary


def build_parser() -> wc.ArgumentParser:
    parser = wc.ArgumentParser(prog="os-optics-kit export", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True, metavar="{zmx,manufacturing,tolerance-report,compare,agf}")
    zmx = commands.add_parser("zmx", help="the whole coaxial system as a sequential .zmx subset, with its loss log",
                              description="Write PROJECT's optics as OUT/system.zmx (a sequential subset), the surface "
                              "table it was written from as OUT/surface-table.json, and every conversion entry as "
                              "OUT/loss-log.json. A refused system writes only the loss log and exits 1; an invalid Project or "
                              "configuration writes only the loss log and exits 4.")
    zmx.add_argument("project", type=Path, help="the native Project JSON, or a run directory")
    zmx.add_argument("--out", type=Path, required=True, help="the output directory (new or empty, or --overwrite)")
    zmx.add_argument("--configuration", metavar="ID", help="the configuration of a Project that has several")
    zmx.add_argument("--glass", choices=("name", "model"), default="name",
                     help="name: a public catalog glass is written by its designation (default); model: every glass "
                          "as a model glass (n_d, V_d)")
    zmx.add_argument("--catalog", type=Path, help="public optical catalog JSON (default: the active catalog)")
    zmx.add_argument("--overwrite", action="store_true", help="replace this command's outputs in --out")
    from . import export_manufacturing

    export_manufacturing.add_parser(commands)
    from . import export_tolerance  # imported here: it reads this module's loss-log constants

    export_tolerance.add_parser(commands)
    from . import export_compare

    export_compare.add_parser(commands)
    from . import export_agf

    export_agf.add_parser(commands)
    return parser


def main(argv: list[str] | None = None) -> int:
    from . import export_compare

    def workflow() -> dict:
        args = build_parser().parse_args(argv)
        if args.command == "manufacturing":
            from . import export_manufacturing

            return export_manufacturing.export_manufacturing(args)
        if args.command == "tolerance-report":
            from . import export_tolerance

            return export_tolerance.export_tolerance_report(args)
        if args.command == "compare":
            return export_compare.export_compare(args)
        if args.command == "agf":
            from . import export_agf

            return export_agf.export_agf(args)
        return export_zmx(args)

    return wc.emit(lambda: wc.refuse_denied_output(workflow), EXIT_CODES | export_compare.EXIT_CODES)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
