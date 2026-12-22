"""Read explicit companion inputs to import-prescription. Only the Engine reads AGF data."""

from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path

from . import workflow_common as wc


def read_mapping(data: bytes) -> dict:
    """Avoid rounding a sag coefficient or silently losing a repeated focus key or catalog tag."""
    def unique(pairs):
        values = {}
        for key, value in pairs:
            if key in values:
                raise ValueError(f"duplicate key {key!r}")
            values[key] = value
        return values

    def invalid(value):
        raise ValueError(f"invalid JSON number {value!r}")

    document = json.loads(data, object_pairs_hook=unique, parse_float=Decimal, parse_int=Decimal,
                          parse_constant=invalid)
    if not isinstance(document, dict):
        raise ValueError("expected a JSON object")
    return document


def _keys(item: dict, field: str, required: set[str], optional: set[str]):
    if not isinstance(item, dict) or required - item.keys() or item.keys() - required - optional:
        raise ValueError(f"{field} requires {', '.join(sorted(required))}, optional: {', '.join(sorted(optional))}")


def agf_catalog(path: Path, prescription) -> tuple[object, tuple[Path, ...]]:
    """Load one pinned catalog for the entire batch, protecting the map and all its source files from overwrite."""
    if not hasattr(prescription, "read_agf_catalog") or not hasattr(prescription, "AgfSource"):
        raise wc.WorkflowError("ENGINE_UNSUPPORTED", "--agf-map requires an Engine with read_agf_catalog and AgfSource.")
    inputs = [path]
    try:
        spec = read_mapping(path.read_bytes())
        _keys(spec, "AGF map", {"sources", "catalog_version", "materials"}, {"substitutions"})
        if not isinstance(spec["catalog_version"], str):
            raise ValueError("catalog_version must be a string")
        for key in ("materials", "substitutions"):
            names = spec.get(key, {})
            if not isinstance(names, dict) or not all(isinstance(value, str) for value in names.values()):
                raise ValueError(f"{key} must map names to strings")
        if not isinstance(spec["sources"], dict) or not spec["sources"]:
            raise ValueError("sources must map catalog tags to AGF files")
        sources = {}
        for tag, record in spec["sources"].items():
            _keys(record, f"sources.{tag}", {"path", "sha256"}, {"manufacturer", "encoding"})
            if not all(isinstance(value, str) and value.strip() for value in record.values()):
                raise ValueError(f"sources.{tag} entries must be nonempty strings")
            relative = Path(record["path"])
            if relative.anchor or ".." in relative.parts:
                raise ValueError(f"sources.{tag}.path must be relative to the map directory")
            source = path.parent / relative
            if not source.resolve().is_relative_to(path.parent.resolve()):
                raise ValueError(f"sources.{tag}.path points outside the map directory")
            inputs.append(source)
            sources[tag] = prescription.AgfSource(
                data=source.read_bytes(), sha256=record["sha256"],
                manufacturer=record.get("manufacturer"), encoding=record.get("encoding"),
            )
        catalog = prescription.read_agf_catalog(
            sources, catalog_version=spec["catalog_version"], materials=spec["materials"],
            substitutions=spec.get("substitutions"),
        )
        return catalog, tuple(inputs)
    except prescription.PrescriptionImportError as exc:
        raise wc.WorkflowError("CATALOG_INVALID", str(exc), catalog=str(path),
                               problems=exc.as_dict()["problems"]) from exc
    except (ValueError, ArithmeticError, OSError) as exc:
        raise wc.WorkflowError("CATALOG_INVALID", f"Cannot load AGF map {path}: {exc}", catalog=str(path)) from exc
