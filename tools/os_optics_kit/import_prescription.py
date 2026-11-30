"""Convert a sequential optical prescription, or a directory of them, to native OS Optics Projects."""

from __future__ import annotations

import inspect
import os
from pathlib import Path
import re
import tempfile

from . import _engine, workflow_common as wc

#: Source formats the Engine readers open (the suffix selects the reader).
SOURCE_SUFFIXES = (".zmx", ".seq", ".len")
#: The Project this tool writes for a source named ``<stem>.<suffix>``.
PROJECT_SUFFIX = ".project.json"
#: The table of a directory import: the source that was read, the Project it became, and the reader's codes for what it
#: had to read differently to open it (empty when the file was read exactly as written).
INDEX_NAME = "import-index.csv"
INDEX_COLUMNS = ("source", "project", "warnings")
#: The per-source record of a directory import, including the sources it refused and why.
REPORT_NAME = "import-report.json"
REPORT_SCHEMA = "os-optics-kit.prescription-import"


def _reader():
    from os_optics import prescription

    reader = getattr(prescription, "read_prescription_project", None)
    if reader is None:
        raise wc.WorkflowError(
            "ENGINE_UNSUPPORTED", "Install a matching os-optics build that provides "
            "os_optics.prescription.read_prescription_project to import .zmx, .seq or .len files.",
            installed=_engine.engine_version(),
        )
    return prescription, reader


def _materials(catalog: Path | None):
    """The public catalog's materials, or None for the active catalog (loaded once per command)."""
    if catalog is None:
        return None
    if not Path(catalog).is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"Catalog does not exist or is not a file: {catalog}")
    from os_optics.local import LocalRunError, load_public_catalog

    try:
        return load_public_catalog(catalog)
    except LocalRunError as exc:
        raise wc.WorkflowError("CATALOG_INVALID", str(exc), catalog=str(catalog),
                               problems=[p.as_dict() for p in exc.problems]) from exc


def _import_project(source: Path, catalog, report: dict | None = None):
    """The Engine's import of ``source`` with materials already loaded (``catalog``: catalog or None).

    ``report`` is filled with the reader's own report when the installed Engine offers it (``read_prescription_project(
    ..., report=)``): the warnings it raised, which is what says which Projects need a look."""
    prescription, reader = _reader()
    try:
        if report is not None and "report" in inspect.signature(reader).parameters:
            return reader(source, catalog=catalog, report=report)
        return reader(source, catalog=catalog)
    except prescription.PrescriptionImportError as exc:
        error = exc.as_dict()
        raise wc.WorkflowError(error["code"], str(exc), source=str(source), problems=error["problems"]) from exc


def _read_project(source: Path, catalog: Path | None):
    return _import_project(source, _materials(catalog))


def _save_project(output: Path, text: str, overwrite: bool) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=output.parent, prefix=".prescription-", suffix=".tmp",
                                         mode="w", encoding="utf-8", newline="\n", delete=False)
    staged = Path(handle.name)
    try:
        with handle:
            handle.write(text)
        if overwrite:
            os.replace(staged, output)
        else:
            # Publish only a complete file and only if this process wins the destination name.
            try:
                if os.name == "nt":
                    os.rename(staged, output)  # Windows rename refuses to replace an existing file.
                else:
                    os.link(staged, output)
            except FileExistsError as exc:
                raise wc.WorkflowError("OUTPUT_EXISTS", f"{output} exists. Choose another --out or use --overwrite.") from exc
    finally:
        staged.unlink(missing_ok=True)


def convert(source: Path, output: Path | None, *, catalog: Path | None = None, overwrite: bool = False) -> dict:
    output = (output or source.with_suffix(".project.json")).absolute()
    for path in (source,) if catalog is None else (source, catalog):
        if not path.is_file():
            raise wc.WorkflowError("INPUT_NOT_FOUND", f"Input does not exist or is not a file: {path}")
        if output.exists() and path.samefile(output):
            raise wc.WorkflowError("OUTPUT_IS_INPUT", f"Choose an output different from the input file {path}.")
    if output.is_dir():
        raise wc.WorkflowError("OUTPUT_IS_DIRECTORY", f"Choose a Project file path for --out: {output} is a directory.")
    project = _read_project(source, catalog)
    _save_project(output, wc.json_text(project.payload()), overwrite)
    return {"status": "IMPORTED", "project": str(output), "next_command": ["os-optics", "project", "check", str(output)]}


def sources(directory: Path) -> list[Path]:
    """Every prescription in ``directory``, sorted by name (a Project is not a source)."""
    return sorted((path for path in Path(directory).iterdir()
                   if path.is_file() and path.suffix.lower() in SOURCE_SUFFIXES), key=lambda path: path.name.lower())


def convert_directory(source_dir: Path, out_dir: Path, *, catalog: Path | None = None,
                      overwrite: bool = False) -> dict:
    """Import every prescription in ``source_dir`` into ``out_dir``, one Project per source, and keep going.

    A refused source is recorded in the report and in stdout, never as a command failure: the batch is worth
    finishing for the sources that do import. The index table lists only the imported ones, because it is the join
    between a source and the Project it became."""
    source_dir, out_dir = Path(source_dir).absolute(), Path(out_dir).absolute()
    if not source_dir.is_dir():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"Input does not exist or is not a directory: {source_dir}")
    if out_dir == source_dir:
        raise wc.WorkflowError("OUTPUT_IS_INPUT", f"Choose an output directory other than the source directory "
                                                   f"{source_dir}: sources are never replaced.")
    found = sources(source_dir)
    if not found:
        raise wc.WorkflowError("NO_SOURCES", f"No {' or '.join(SOURCE_SUFFIXES)} file in {source_dir}",
                               source_dir=str(source_dir), suffixes=list(SOURCE_SUFFIXES))
    materials = _materials(catalog)  # once, before any work: a rejected catalog refuses the batch, not each source
    produced = [re.compile(r".*" + re.escape(PROJECT_SUFFIX)), INDEX_NAME, REPORT_NAME]
    out_dir = wc.prepare_output(out_dir, overwrite, produced, keep=(source_dir, catalog))

    rows: list[dict] = []
    claimed: dict[str, str] = {}
    for source in found:
        name = f"{source.stem}{PROJECT_SUFFIX}"
        row = {"source": wc.relative(source, source_dir)}
        if name in claimed:
            row.update({"status": "REFUSED", "error": {
                "code": "TARGET_NAME_CLASH",
                "message": f"{source.name} and {claimed[name]} would both become {name}; rename one of them"}})
            rows.append(row)
            continue
        reader_report: dict = {}
        try:
            project = _import_project(source, materials, reader_report)
        except wc.WorkflowError as exc:
            if exc.code == "ENGINE_UNSUPPORTED":
                raise
            row.update({"status": "REFUSED", "error": exc.as_dict()})
            rows.append(row)
            continue
        target = out_dir / name
        _save_project(target, wc.json_text(project.payload()), overwrite=True)  # prepare_output decided the policy
        claimed[name] = source.name
        row.update({"status": "IMPORTED", "project": name})
        raised = sorted({str(warning["code"]) for warning in reader_report.get("warnings") or ()
                         if isinstance(warning, dict) and warning.get("code")})
        if raised:
            # What the reader had to read differently to open the file: a warning is why a Project needs a look, and it
            # is the part of the outcome a refusal used to hide.
            row["warnings"] = raised
        rows.append(row)

    imported = [row for row in rows if row["status"] == "IMPORTED"]
    refused = [row for row in rows if row["status"] != "IMPORTED"]
    # What refused the batch, by the reader's own codes: a source counts once per distinct code it raised.
    refusal_codes: dict[str, int] = {}
    for row in refused:
        error = row.get("error") or {}
        codes = sorted({str(problem["code"]) for problem in error.get("problems") or ()
                        if isinstance(problem, dict) and problem.get("code")})
        if not codes and error.get("code"):
            codes = [str(error["code"])]
        for code in codes:
            refusal_codes[code] = refusal_codes.get(code, 0) + 1
    # What the imported sources had to be read differently for, by the reader's own codes: a source counts once per code.
    warning_codes: dict[str, int] = {}
    for row in imported:
        for code in row.get("warnings") or ():
            warning_codes[code] = warning_codes.get(code, 0) + 1
    wc.write_csv(out_dir / INDEX_NAME, imported, INDEX_COLUMNS)
    report = {
        "schema": REPORT_SCHEMA, "schema_version": 2,
        "source_dir": source_dir.as_posix(), "out": out_dir.as_posix(),
        "counts": {"sources": len(rows), "imported": len(imported), "refused": len(refused)},
        "refusal_codes": dict(sorted(refusal_codes.items())),
        "warning_codes": dict(sorted(warning_codes.items())),
        "formats": {suffix: sum(1 for source in found if source.suffix.lower() == suffix) for suffix in SOURCE_SUFFIXES},
        "sources": rows,
    }
    wc.write_json(out_dir / REPORT_NAME, report)
    return {
        "status": "IMPORTED" if not refused else "INCOMPLETE",
        "counts": report["counts"], "refusal_codes": report["refusal_codes"],
        "warning_codes": report["warning_codes"],
        "index": str(out_dir / INDEX_NAME), "report": str(out_dir / REPORT_NAME),
        "refused": wc.bounded([{"source": row["source"], "code": (row.get("error") or {}).get("code")}
                               for row in refused], 10),
        "next_command": [] if not imported else ["os-optics", "project", "check", str(out_dir / imported[0]["project"])],
    }


def main(argv=None) -> int:
    def workflow():
        parser = wc.ArgumentParser(prog="os-optics-kit import-prescription", description=__doc__)
        parser.add_argument("source", type=Path, help="Source prescription (.zmx, .seq or .len), or a directory of them")
        parser.add_argument("--out", type=Path, help="Project JSON path (a file), or the output directory for a source "
                                                    "directory (default: <stem>.project.json beside the source, or "
                                                    "<directory>-projects beside it)")
        parser.add_argument("--catalog", type=Path, help="Public optical catalog JSON for material resolution (default: active catalog)")
        parser.add_argument("--overwrite", action="store_true", help="Replace an existing output after a successful import")
        args = parser.parse_args(argv)
        if args.source.is_dir():
            out_dir = args.out or args.source.absolute().with_name(f"{args.source.name}-projects")
            return convert_directory(args.source, out_dir, catalog=args.catalog, overwrite=args.overwrite)
        return convert(args.source, args.out, catalog=args.catalog, overwrite=args.overwrite)

    return wc.emit(workflow, {"IMPORTED": 0, "INCOMPLETE": 2})
