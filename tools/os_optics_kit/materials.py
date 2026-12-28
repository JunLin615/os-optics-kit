"""Discover standalone native materials beside the Kit user settings file.

Place a JSON array of native material records in materials.json there once.
Without options, report only availability, path and count. No catalog lookup.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import stat

from . import design_mode, workflow_common as wc
from ._engine import require_engine


def _load(path: Path) -> dict | None:
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise wc.WorkflowError("MATERIALS_INVALID", f"{path} must be a regular file")
        # Do not round native coefficients through binary floating point.
        rows = json.loads(path.read_bytes(), parse_float=Decimal)
    except FileNotFoundError:
        return None
    except (ValueError, OSError, InvalidOperation) as exc:
        raise wc.WorkflowError("MATERIALS_INVALID", str(exc), source=str(path)) from None
    if not isinstance(rows, list):
        raise wc.WorkflowError("MATERIALS_INVALID", f"{path} must contain an array of native materials")
    require_engine()
    from os_optics.native_library.materials import MaterialResolver

    resolver = MaterialResolver()
    records = {}
    for i, row in enumerate(rows):
        try:
            if not isinstance(row, dict) or "catalog" in row:
                raise ValueError("expected a native material object without a catalog lookup")
            record = resolver.resolve(row, f"materials[{i}]")
            if record.material_id in records:
                raise ValueError(f"duplicate material_id {record.material_id}")
        except (ValueError, ArithmeticError) as exc:
            raise wc.WorkflowError("MATERIALS_INVALID", f"{path} record {i}: {exc}") from None
        records[record.material_id] = record
    return records


def _wavelength(value: str) -> Decimal:
    try:
        nm = Decimal(value)
        if nm.is_finite() and nm > 0:
            return nm
    except InvalidOperation:
        pass
    raise wc.WorkflowError("ARGUMENTS_INVALID", "expected a positive finite wavelength in nm")


def main(argv: list[str] | None = None) -> int:
    def workflow() -> dict:
        parser = wc.ArgumentParser(prog="os-optics-kit materials", description=__doc__)
        action = parser.add_mutually_exclusive_group()
        action.add_argument("--list", action="store_true", help="list IDs, names and bands")
        action.add_argument("--id", help="return one complete material by exact ID")
        parser.add_argument("--nm", nargs="+", help="filter declared bands or evaluate the selected index at these nm")
        parser.add_argument("--offset", type=int, default=0)
        parser.add_argument("--limit", type=int, default=20)
        args = parser.parse_args(argv)
        if args.offset < 0 or not 1 <= args.limit <= 100:
            raise wc.WorkflowError("ARGUMENTS_INVALID", "offset must be nonnegative and limit 1 to 100")
        lines = [_wavelength(value) for value in args.nm or []]
        path = design_mode.settings_path().with_name("materials.json")
        records = _load(path)
        result: dict = {"status": "COMPLETED", "source": str(path), "installed": records is not None,
                        "count": len(records or {})}
        if args.id is not None:
            record = (records or {}).get(args.id)
            if record is None:
                raise wc.WorkflowError("MATERIAL_NOT_FOUND", f"no {args.id!r} in {path}")
            result["material"] = record.material.model_dump(mode="json", exclude_none=True)
            try:
                result["indices"] = [{"wavelength_nm": str(nm), "index": str(record.index(nm))} for nm in lines]
            except (ArithmeticError, ValueError) as exc:
                raise wc.WorkflowError("INDEX_UNAVAILABLE", str(exc), material_id=args.id) from None
        elif args.list or lines:
            matches = [r.material for r in (records or {}).values()
                       if all(r.band[0] <= nm <= r.band[1] for nm in lines)]
            result["matches"] = len(matches)
            result["items"] = [m.model_dump(mode="json", include={"material_id", "display_name", "valid_band_nm"})
                               for m in matches[args.offset:args.offset + args.limit]]
        return result

    return wc.emit(workflow)
