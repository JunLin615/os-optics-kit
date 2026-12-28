"""Convert a sequential optical prescription, or a directory of them, to native OS Optics Projects."""

from __future__ import annotations

import errno
import inspect
import math
import os
from pathlib import Path
import re
import tempfile
import unicodedata

from . import _engine, workflow_common as wc

#: Source formats the Engine readers open (the suffix selects the reader).
SOURCE_SUFFIXES = (".zmx", ".seq", ".len")
GENERATIVE = "generative-optical-design"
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
    wc.refuse_unreadable(catalog, kind="file")
    if not Path(catalog).is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"Catalog does not exist or is not a file: {catalog}")
    from os_optics.local import LocalRunError, load_public_catalog

    try:
        return load_public_catalog(catalog)
    except LocalRunError as exc:
        raise wc.WorkflowError("CATALOG_INVALID", str(exc), catalog=str(catalog),
                               problems=[p.as_dict() for p in exc.problems]) from exc


def _reports_warnings(reader) -> bool:
    """Whether ``reader`` offers its own import report (``read_prescription_project(..., report=)``).

    A reader without it opens the same files but never says what it had to read differently, so an empty warning list
    from it means "not reported", not "none raised"."""
    try:
        return "report" in inspect.signature(reader).parameters
    except (TypeError, ValueError):  # no introspectable signature: never pass an argument it may not take
        return False


def _reader_reports_warnings() -> bool:
    """Whether the installed Engine's reader reports its warnings (``ENGINE_UNSUPPORTED`` without a reader)."""
    return _reports_warnings(_reader()[1])


def _inputs(catalog, agf_map, unknown_glass, require_full_rims):
    """Check Engine support before an overwrite can remove earlier results."""
    options = {}
    if agf_map is not None:
        if catalog is not None or unknown_glass not in (None, "refuse"):
            raise wc.WorkflowError("OPTIONS_INVALID", "Use --agf-map alone or with --unknown-glass refuse. "
                                   "State any explicit substitutions in the map.")
        unknown_glass = "refuse"
    if unknown_glass is not None:
        options["unknown_glass"] = unknown_glass
    if require_full_rims:
        options["require_full_rims"] = True
    if options:
        prescription, reader = _reader()
        try:
            supported = inspect.signature(reader).parameters
        except (TypeError, ValueError):
            supported = {}
        missing = options.keys() - supported.keys()
        if missing:
            raise wc.WorkflowError("ENGINE_UNSUPPORTED", "Install an Engine whose prescription reader supports "
                                   + ", ".join(sorted(missing)) + ".")
        if agf_map is not None:
            from .prescription_inputs import agf_catalog

            materials, inputs = agf_catalog(agf_map, prescription)
            return materials, inputs, options
    return _materials(catalog), (() if catalog is None else (catalog,)), options


def _audit(project, report: dict) -> dict:
    """An Engine that cannot extract one state must not imply it verified that state's prescription."""
    prescription, _ = _reader()
    identity = getattr(prescription, "prescription_identity", None)
    states = [state.configuration_id for state in project.configurations or ()] or [None]
    identities = []
    for state in states:
        entry = {"configuration_id": state, "prescription_hash": None}
        if identity is not None:
            try:
                entry = identity(project, configuration_id=state)
            except prescription.PrescriptionImportError as exc:
                entry["problems"] = exc.as_dict()["problems"]
        identities.append(entry)
    return {"reader": report or None, "project_hash": project.content_hash(), "identities": identities}


def _import_project(source: Path, catalog, report: dict | None = None, *, rx_focus=None, source_format=None, **options):
    """The Engine's import of ``source`` with materials already loaded (``catalog``: catalog or None).

    ``report`` is filled with the reader's own report when the installed Engine offers it (``read_prescription_project(
    ..., report=)``): the warnings it raised, which is what says which Projects need a look. A reader without it leaves
    ``report`` untouched (``_reader_reports_warnings`` tells the two apart)."""
    prescription, reader = _reader()
    try:
        if source_format == GENERATIVE:
            from .prescription_generative import generative_project

            return generative_project(source, report if report is not None else {}, **options)
        if rx_focus is not None:
            from .prescription_case import case_project

            return case_project(source, rx_focus, report if report is not None else {}, **options)
        if report is not None and _reports_warnings(reader):
            options["report"] = report
        return reader(source, catalog=catalog, **options)
    except prescription.PrescriptionImportError as exc:
        error = exc.as_dict()
        raise wc.WorkflowError(error["code"], str(exc), source=str(source), problems=error["problems"]) from exc


def _read_project(source: Path, catalog: Path | None):
    return _import_project(source, _materials(catalog))


#: ``os.link`` errors that mean the file system has no hard links (FAT, exFAT, some network shares), not a refusal.
_NO_HARD_LINKS = frozenset({errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP, errno.ENOSYS})


def _publish_new(staged: Path, output: Path) -> None:
    """Move the complete file ``staged`` to ``output`` only if the destination has no entry by that name.

    The destination file system decides which names are the same (``Demo.json`` and ``demo.json`` are one name on a
    case-insensitive one), so an existing entry under any spelling it does not tell apart raises ``FileExistsError``
    and is left as it is."""
    if os.name == "nt":
        os.rename(staged, output)  # Windows rename refuses to replace an existing file.
        return
    try:
        os.link(staged, output)
    except FileExistsError:
        raise
    except OSError as exc:
        if exc.errno not in _NO_HARD_LINKS:
            raise
        # Claim the name exclusively, then move the complete file onto the claim.
        os.close(os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
        try:
            os.replace(staged, output)
        except BaseException:
            output.unlink(missing_ok=True)
            raise


def _save_project(output: Path, text: str, overwrite: bool) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=output.parent, prefix=".prescription-", suffix=".tmp",
                                         mode="w", encoding="utf-8", newline="\n", delete=False)
    staged = Path(handle.name)
    try:
        with handle:
            handle.write(text)
        if overwrite:
            wc.move_into_place(staged, output)
        else:
            # Publish only a complete file and only if this process wins the destination name.
            try:
                _publish_new(staged, output)
            except FileExistsError as exc:
                raise wc.WorkflowError("OUTPUT_EXISTS", f"{output} exists. Choose another --out or use --overwrite.") from exc
    finally:
        staged.unlink(missing_ok=True)


def in_working_folder(default: Path) -> Path:
    """A default output path beside a source, kept in the working folder of a process a host bound to a design
    (``design_scope.data_root``: ``DSH_OSO_DESIGN_DIR``) when it would land outside it: a user's input elsewhere in the
    workspace is read, its imported Project goes to the working copy (same name). Unbound, or a binding without a
    working folder: ``default`` unchanged."""
    from . import design_scope

    binding = design_scope.current()
    if binding is None or binding.dir is None:
        return default
    root = design_scope.data_root(binding, default.parent)
    if design_scope._inside(default.resolve(), root.resolve()):
        return default
    return root / default.name


def convert(source: Path, output: Path | None, *, catalog: Path | None = None, overwrite: bool = False,
            audit: bool = False, agf_map: Path | None = None, unknown_glass: str | None = None,
            require_full_rims: bool = False, rx_focus: str | None = None, source_format: str | None = None,
            scale: float | None = None, stop_radius_mm: float | None = None) -> dict:
    if source_format not in (None, GENERATIVE):
        raise wc.WorkflowError("OPTIONS_INVALID", f"Unknown prescription format {source_format!r}.")
    if source_format == GENERATIVE and rx_focus is not None:
        raise wc.WorkflowError("OPTIONS_INVALID", "Choose either --format or --rx-focus for a single JSON file.")
    for flag, value in (("--scale", scale), ("--stop-radius-mm", stop_radius_mm)):
        if value is not None:
            if source_format != GENERATIVE:
                raise wc.WorkflowError("OPTIONS_INVALID", f"{flag} requires --format {GENERATIVE}.")
            if not math.isfinite(value) or value <= 0:
                raise wc.WorkflowError("OPTIONS_INVALID", f"{flag} must be positive and finite.")
    json_adapter = source_format == GENERATIVE or rx_focus is not None
    if json_adapter and (source.suffix.lower() != ".json" or catalog is not None or agf_map is not None
                         or unknown_glass is not None):
        raise wc.WorkflowError("OPTIONS_INVALID", "Camera imports require a single JSON file with inline indices. "
                               "Omit --catalog, --agf-map and --unknown-glass.")
    output = (output or in_working_folder(source.absolute().with_suffix(".project.json"))).absolute()
    for path in (source, catalog, agf_map):
        if path is None:
            continue
        wc.refuse_unreadable(path, kind="file")  # a closed input is READ_DENIED, not a missing one
        if not path.is_file():
            raise wc.WorkflowError("INPUT_NOT_FOUND", f"Input does not exist or is not a file: {path}")
        if output.exists() and path.samefile(output):
            raise wc.WorkflowError("OUTPUT_IS_INPUT", f"Choose an output different from the input file {path}.")
    if output.is_dir():
        raise wc.WorkflowError("OUTPUT_IS_DIRECTORY", f"Choose a Project file path for --out: {output} is a directory.")
    if source.suffix.lower() == ".json" and not json_adapter:
        raise wc.WorkflowError("OPTIONS_INVALID", f"Specify --format {GENERATIVE} for spherical camera JSON "
                               "or --rx-focus KEY for a five-line camera case.")
    reply: dict = {"status": "IMPORTED", "project": str(output), "next_command": ["os-optics", "project", "check", str(output)]}
    if audit or agf_map is not None or unknown_glass is not None or require_full_rims or json_adapter:
        materials, inputs, options = _inputs(catalog, agf_map, unknown_glass, require_full_rims)
        if output.exists() and any(path.samefile(output) for path in inputs):
            raise wc.WorkflowError("OUTPUT_IS_INPUT", "Choose an output different from the material inputs.")
        report: dict = {}
        if source_format == GENERATIVE:
            options.update(source_format=source_format, scale=1.0 if scale is None else scale, stop_radius_mm=stop_radius_mm)
        project = _import_project(source, materials, report, rx_focus=rx_focus, **options)
        reply["audit"] = _audit(project, report)
    else:
        project = _read_project(source, catalog)
    _save_project(output, wc.json_text(project.payload()), overwrite)
    return reply


def sources(directory: Path) -> list[Path]:
    """Every prescription in ``directory``, sorted by name (a Project is not a source; names that differ only in case
    keep one order whatever the directory listing order)."""
    return sorted((path for path in Path(directory).iterdir()
                   if path.is_file() and path.suffix.lower() in SOURCE_SUFFIXES),
                  key=lambda path: (path.name.lower(), path.name))


def _file_id(path: Path) -> tuple[int, int] | None:
    """The identity of the file at ``path`` as the file system resolves the name, or None when there is none."""
    try:
        status = os.stat(path)
    except OSError:
        return None
    return status.st_dev, status.st_ino


def _folded(name: str) -> str:
    """``name`` as a case- and normalization-insensitive file system compares it (NTFS, APFS, ext4 casefold)."""
    return unicodedata.normalize("NFC", name).casefold()


def _taken(target: Path, published: dict[tuple[int, int], str], claimed: dict[str, str]) -> str | None:
    """The source whose Project this batch already published under a name the destination does not tell apart from
    ``target``, or None: ``Demo.project.json`` and ``demo.project.json`` are one file on a case-insensitive file system
    (Windows and macOS by default) and two on a case-sensitive one."""
    identity = _file_id(target)
    if identity is None:
        return None
    if identity in published:
        return published[identity]
    # Some file systems number a file by the name it was looked up with (network shares, FUSE): a name that opens a
    # file without being in the listing is another spelling of a listed one.
    listed = {entry.name for entry in target.parent.iterdir()}
    if target.name in listed:
        return None
    return next((source for name, source in claimed.items() if name in listed and _folded(name) == _folded(target.name)),
                None)


def _clash(source: Path, name: str, earlier: str) -> dict:
    taken = (f"{source.name} and {earlier} would both become {name}" if f"{Path(earlier).stem}{PROJECT_SUFFIX}" == name
             else f"{source.name} would become {name}, which this output directory does not tell apart from the "
                  f"Project of {earlier}")
    return {"code": "TARGET_NAME_CLASH", "message": f"{taken}; rename one of them"}


def convert_directory(source_dir: Path, out_dir: Path, *, catalog: Path | None = None, overwrite: bool = False,
                      audit: bool = False, agf_map: Path | None = None, unknown_glass: str | None = None,
                      require_full_rims: bool = False) -> dict:
    """Import every prescription in ``source_dir`` into ``out_dir``, one Project per source, and keep going.

    A refused source is recorded in the report and in stdout, never as a command failure: the batch is worth
    finishing for the sources that do import. The index table lists only the imported ones, because it is the join
    between a source and the Project it became."""
    source_dir, out_dir = Path(source_dir).absolute(), Path(out_dir).absolute()
    wc.refuse_unreadable(source_dir, kind="dir")
    if not source_dir.is_dir():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"Input does not exist or is not a directory: {source_dir}")
    if out_dir == source_dir or (out_dir.is_dir() and out_dir.samefile(source_dir)):  # also another case or a link
        raise wc.WorkflowError("OUTPUT_IS_INPUT", f"Choose an output directory other than the source directory "
                                                   f"{source_dir}: sources are never replaced.")
    found = sources(source_dir)
    if not found:
        raise wc.WorkflowError("NO_SOURCES", f"No {' or '.join(SOURCE_SUFFIXES)} file in {source_dir}",
                               source_dir=str(source_dir), suffixes=list(SOURCE_SUFFIXES))
    materials, inputs, options = _inputs(catalog, agf_map, unknown_glass, require_full_rims)
    # Whether the reader says what it had to read differently: without it, no warning codes means "not reported".
    warnings_available = _reader_reports_warnings()
    produced = [re.compile(r".*" + re.escape(PROJECT_SUFFIX)), INDEX_NAME, REPORT_NAME]
    if overwrite and out_dir.is_dir():
        # --overwrite removes this command's own entries by their exact names. A name that opens an entry without
        # being in the listing is another spelling of it (Import-Index.CSV on a case-insensitive file system): not an
        # output of this command, and writing the index would replace it.
        listed = {entry.name for entry in out_dir.iterdir()}
        for name in (INDEX_NAME, REPORT_NAME):
            if name not in listed and os.path.lexists(out_dir / name):
                spelled = sorted(entry for entry in listed if _folded(entry) == _folded(name)) or ["another spelling"]
                raise wc.WorkflowError("OUTPUT_EXISTS", f"{(out_dir / spelled[0]).as_posix()} is not an output of "
                                       f"this command, but this directory does not tell its name apart from {name}; "
                                       "rename it or choose another --out", out=out_dir.as_posix())
    out_dir = wc.prepare_output(out_dir, overwrite, produced, keep=(source_dir, *inputs))

    rows: list[dict] = []
    claimed: dict[str, str] = {}  # Project name -> the source it was published for
    published: dict[tuple[int, int], str] = {}  # the published file's identity -> the source it was published for
    for source in found:
        name = f"{source.stem}{PROJECT_SUFFIX}"
        row = {"source": wc.relative(source, source_dir)}
        target = out_dir / name
        clash = claimed.get(name) or _taken(target, published, claimed)
        if clash is not None:
            row.update({"status": "REFUSED", "error": _clash(source, name, clash)})
            rows.append(row)
            continue
        reader_report: dict = {}
        try:
            project = _import_project(source, materials, reader_report, **options)
            details = _audit(project, reader_report) if audit or options else None
        except wc.WorkflowError as exc:
            if exc.code == "ENGINE_UNSUPPORTED":
                raise
            row.update({"status": "REFUSED", "error": exc.as_dict()})
            rows.append(row)
            continue
        # Publish without replacing anything: prepare_output has already removed this command's earlier outputs, so an
        # existing entry is either a Project of this batch under a name the destination does not tell apart from this
        # one (Demo and demo on a case-insensitive file system) or an entry this batch did not write. Both stay.
        try:
            _save_project(target, wc.json_text(project.payload()), overwrite=False)
        except wc.WorkflowError as exc:
            if exc.code != "OUTPUT_EXISTS":
                raise
            clash = _taken(target, published, claimed)
            row.update({"status": "REFUSED", "error": _clash(source, name, clash) if clash is not None else {
                "code": "OUTPUT_EXISTS",
                "message": f"{target.as_posix()} already exists and was not written by this import; it is left as it "
                           "is. Remove or rename it, or choose another --out."}})
            rows.append(row)
            continue
        except OSError as exc:  # this one name cannot be written (too long, refused): the batch goes on
            row.update({"status": "REFUSED", "error": {
                "code": "OUTPUT_NOT_WRITABLE", "message": f"cannot write {target.as_posix()}: {exc.strerror or exc}"}})
            rows.append(row)
            continue
        claimed[name] = source.name
        identity = _file_id(target)
        if identity is not None:
            published[identity] = source.name
        row.update({"status": "IMPORTED", "project": name})
        if details is not None:
            row["audit"] = details
        # What the reader had to read differently to open the file: a warning is why a Project needs a look, and it is
        # the part of the outcome a refusal used to hide. [] is a reader that raised none; None, one that does not say.
        row["warnings"] = sorted({str(warning["code"]) for warning in reader_report.get("warnings") or ()
                                  if isinstance(warning, dict) and warning.get("code")}) if warnings_available else None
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
        "schema": REPORT_SCHEMA, "schema_version": 3,
        "source_dir": source_dir.as_posix(), "out": out_dir.as_posix(),
        "counts": {"sources": len(rows), "imported": len(imported), "refused": len(refused)},
        "refusal_codes": dict(sorted(refusal_codes.items())),
        "warnings_available": warnings_available,
        # null when the reader does not report its warnings: an empty histogram would claim that it raised none
        "warning_codes": dict(sorted(warning_codes.items())) if warnings_available else None,
        "formats": {suffix: sum(1 for source in found if source.suffix.lower() == suffix) for suffix in SOURCE_SUFFIXES},
        "sources": rows,
    }
    wc.write_json(out_dir / REPORT_NAME, report)
    return {
        "status": "IMPORTED" if not refused else "INCOMPLETE",
        "counts": report["counts"], "refusal_codes": report["refusal_codes"],
        "warnings_available": warnings_available, "warning_codes": report["warning_codes"],
        "index": str(out_dir / INDEX_NAME), "report": str(out_dir / REPORT_NAME),
        "refused": wc.bounded([{"source": row["source"], "code": (row.get("error") or {}).get("code")}
                               for row in refused], 10),
        "next_command": [] if not imported else ["os-optics", "project", "check", str(out_dir / imported[0]["project"])],
    }


def main(argv=None) -> int:
    def workflow():
        parser = wc.ArgumentParser(prog="os-optics-kit import-prescription", description=__doc__)
        parser.add_argument("source", type=Path, help="Source prescription (.zmx, .seq or .len), a directory of "
                                                      "them, or one camera JSON with --format or --rx-focus")
        parser.add_argument("--out", type=Path, help="Project JSON path (a file), or the output directory for a source "
                                                    "directory (default: <stem>.project.json beside the source, or "
                                                    "<directory>-projects beside it; bound to a design, in its "
                                                    "working folder when the source lies outside it)")
        catalogs = parser.add_mutually_exclusive_group()
        catalogs.add_argument("--catalog", type=Path, help="Public catalog JSON (default: active catalog)")
        catalogs.add_argument("--agf-map", type=Path, help="JSON map of local AGF files, checksums and material ids")
        parser.add_argument("--unknown-glass", choices=("refuse", "substitute", "substitute_any_maker"),
                            help="Engine material policy (default: Engine setting, refuse with --agf-map)")
        parser.add_argument("--require-full-rims", action="store_true", help="Refuse unmodelled mechanical rims")
        parser.add_argument("--audit", action="store_true", help="Include Engine report and identities when available "
                            "(automatic for camera JSON, --agf-map, --unknown-glass and --require-full-rims)")
        parser.add_argument("--format", choices=(GENERATIVE,), help="Import spherical generative_optical_design JSON")
        parser.add_argument("--scale", type=float, help="Uniform length multiplier for --format (default: 1)")
        parser.add_argument("--stop-radius-mm", type=float, help="Physical stop radius before scaling for --format "
                            "(default: paraxial estimate)")
        parser.add_argument("--rx-focus", metavar="KEY", help="Adapt one five-line rx.json case at its exact focus "
                            "key (inf or object distance in mm), verifying the native surface table")
        parser.add_argument("--overwrite", action="store_true", help="Replace an existing output after a successful import")
        args = parser.parse_args(argv)
        options = dict(catalog=args.catalog, overwrite=args.overwrite, audit=args.audit, agf_map=args.agf_map,
                       unknown_glass=args.unknown_glass, require_full_rims=args.require_full_rims)
        if args.source.is_dir():
            if any(v is not None for v in (args.rx_focus, args.format, args.scale, args.stop_radius_mm)):
                raise wc.WorkflowError("OPTIONS_INVALID", "--rx-focus, --format, --scale and --stop-radius-mm "
                                       "require a single JSON file.")
            out_dir = args.out or in_working_folder(args.source.absolute().with_name(f"{args.source.name}-projects"))
            return convert_directory(args.source, out_dir, **options)
        return convert(args.source, args.out, rx_focus=args.rx_focus, source_format=args.format,
                       scale=args.scale, stop_radius_mm=args.stop_radius_mm, **options)

    return wc.emit(lambda: wc.refuse_denied_output(workflow), {"IMPORTED": 0, "INCOMPLETE": 2})
