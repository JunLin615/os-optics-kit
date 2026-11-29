"""Convert a sequential optical prescription to a native OS Optics Project."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

from . import _engine, workflow_common as wc


def _read_project(source: Path, catalog: Path | None):
    from os_optics import prescription

    reader = getattr(prescription, "read_prescription_project", None)
    if reader is None:
        raise wc.WorkflowError(
            "ENGINE_UNSUPPORTED", "Install a matching os-optics build that provides "
            "os_optics.prescription.read_prescription_project to import .zmx, .seq or .len files.",
            installed=_engine.engine_version(),
        )
    materials = None
    if catalog is not None:
        from os_optics.local import LocalRunError, load_public_catalog

        try:
            materials = load_public_catalog(catalog)
        except LocalRunError as exc:
            raise wc.WorkflowError("CATALOG_INVALID", str(exc), catalog=str(catalog),
                                   problems=[p.as_dict() for p in exc.problems]) from exc
    try:
        return reader(source, catalog=materials)
    except prescription.PrescriptionImportError as exc:
        error = exc.as_dict()
        raise wc.WorkflowError(error["code"], str(exc), source=str(source), problems=error["problems"]) from exc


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


def main(argv=None) -> int:
    def workflow():
        parser = wc.ArgumentParser(prog="os-optics-kit import-prescription", description=__doc__)
        parser.add_argument("source", type=Path, help="Source prescription (.zmx, .seq or .len)")
        parser.add_argument("--out", type=Path, help="Project JSON path (default: <stem>.project.json next to the source)")
        parser.add_argument("--catalog", type=Path, help="Public optical catalog JSON for material resolution (default: active catalog)")
        parser.add_argument("--overwrite", action="store_true", help="Replace an existing output after a successful import")
        args = parser.parse_args(argv)
        return convert(args.source, args.out, catalog=args.catalog, overwrite=args.overwrite)

    return wc.emit(workflow, {"IMPORTED": 0})
