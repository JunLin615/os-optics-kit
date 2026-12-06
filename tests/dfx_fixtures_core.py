"""Synthetic metrics, profiles and measurements for the DFX core tests (profile, table, evaluate, report, CLI).

The tests patch ``os_optics_kit.dfx.metrics.catalog`` with ``CATALOG`` (``CatalogPatched``), so they do not depend on
the family modules' metrics."""

from __future__ import annotations

import copy
from decimal import Decimal
import json
from pathlib import Path
from typing import Any
import unittest
from unittest.mock import patch

from os_optics_kit.dfx.model import (
    BODY_PAIR, EXACT, LENS_ELEMENT, SURFACE, Measurement, MetricDef, Subject,
)

CATALOG: dict[str, MetricDef] = {m.metric_id: m for m in (
    MetricDef("thick_mm", "DFM", LENS_ELEMENT, "mm", "Centre thickness", "Synthetic: a thickness.",
              ("material", "element_shape", "outline_diameter_mm")),
    MetricDef("slope_deg", "DFM", SURFACE, "deg", "Maximum slope", "Synthetic: a slope angle.",
              ("surface_shape", "surface_form", "domain", "material", "outline_diameter_mm", "clear_diameter_mm")),
    MetricDef("unused_mm", "DFM", LENS_ELEMENT, "mm", "Unused", "Synthetic: no rule uses it.", ()),
    MetricDef("overlap_count", "DFA", BODY_PAIR, "count", "Overlaps", "Synthetic: overlapping bodies.", ()),
    MetricDef("test_ratio", "DFT", SURFACE, "1", "Test ratio", "Synthetic: T / 2U.",
              ("surface_shape", "characteristic", "test_diameter_mm", "domain")),
)}


class CatalogPatched(unittest.TestCase):
    """A test case whose metric catalog is ``CATALOG`` beside the real metrics (so the bundled profile, a base of
    some commands, still validates)."""

    def setUp(self) -> None:
        from os_optics_kit.dfx import metrics

        real = metrics.catalog()
        assert not set(real) & set(CATALOG), sorted(set(real) & set(CATALOG))
        patcher = patch("os_optics_kit.dfx.metrics.catalog", return_value={**real, **CATALOG})
        patcher.start()
        self.addCleanup(patcher.stop)


def base_profile() -> dict[str, Any]:
    """A complete, valid PUBLIC_SCREENING BASE profile over ``CATALOG``."""

    return copy.deepcopy({
        "schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "BASE",
        "profile_id": "test-base", "profile_version": "1.0", "status": "PUBLIC_SCREENING",
        "title": "Test base", "statement": "Synthetic screening limits for tests, not approved by any supplier.",
        "vendor": {"name": None, "site": None},
        "sources": [
            {"source_id": "S-1", "title": "Vendor table", "publisher": "Vendor", "url": "https://example.com/t",
             "accessed": "2026-12-01", "evidence_type": "VENDOR_CAPABILITY", "locator": "table 2",
             "excerpt": "Centre thickness >= 1 mm, \"typical\"", "note": "line one\nline two"},
            {"source_id": "S-2", "title": "Ratio convention", "evidence_type": "CONVENTION"},
            {"source_id": "S-3", "title": "Unused source", "evidence_type": "PAPER"},
        ],
        "processes": [
            {"process_id": "P-POLISH", "kind": "FABRICATION", "title": "Pitch polishing",
             "default_for_shapes": ["SPHERE", "PLANE"], "source_refs": ["S-1"]},
            {"process_id": "P-ASPH", "kind": "FABRICATION", "title": "CNC aspheric polishing",
             "default_for_shapes": ["CONIC", "EVEN_ASPHERE"], "materials": "glass, not crystals"},
        ],
        "methods": [
            {"method_id": "M-FIZ", "title": "Fizeau interferometer", "characteristics": ["SURFACE_FORM"],
             "coverage": "FULL_AREAL", "dedicated_tooling": False,
             "envelope": {"shapes": ["SPHERE", "PLANE"], "max_test_diameter_mm": "100", "min_r_number": "0.8",
                          "inflection_allowed": False, "requires": ["max_slope_deg"]},
             "published_specs": [{"quantity": "repeatability", "value": "0.5", "unit": "nm RMS",
                                  "source_refs": ["S-1"]},
                                 {"quantity": "aperture", "value": 100, "unit": "mm"}],
             "expanded_uncertainty": None, "source_refs": ["S-1"], "note": "a note"},
        ],
        "rules": [
            {"rule_id": "R-THICK", "family": "DFM", "metric": "thick_mm", "comparator": ">=", "enabled": True,
             "title": "Centre thickness"},
            {"rule_id": "R-SLOPE", "family": "DFM", "metric": "slope_deg", "comparator": "<=",
             "title": "Slope"},
            {"rule_id": "R-OFF", "family": "DFM", "metric": "thick_mm", "comparator": ">=", "enabled": False,
             "title": "Disabled rule"},
            {"rule_id": "R-OVERLAP", "family": "DFA", "metric": "overlap_count", "comparator": "<=",
             "title": "No overlap"},
            {"rule_id": "R-RATIO", "family": "DFT", "metric": "test_ratio", "comparator": ">=",
             "title": "Test uncertainty ratio"},
        ],
        "limits": [
            {"limit_id": "L-THICK", "rule_id": "R-THICK", "scope": {}, "value": "1.0", "unit": "mm",
             "policy": "ADVISORY", "basis": "PUBLISHED_TYPICAL", "source_refs": ["S-1"]},
            {"limit_id": "L-THICK-SMALL", "rule_id": "R-THICK", "scope": {"outline_diameter_mm": "[0,10)"},
             "value": "500", "unit": "um", "policy": "HARD", "basis": "PUBLISHED_TYPICAL", "source_refs": ["S-1"]},
            {"limit_id": "L-THICK-CAF2", "rule_id": "R-THICK", "scope": {"material": "CAF2",
                                                                        "outline_diameter_mm": "[0,10)"},
             "policy": "DISABLED", "basis": "PUBLISHED_TYPICAL"},
            {"limit_id": "L-SLOPE", "rule_id": "R-SLOPE", "scope": {"process": "P-POLISH"}, "value": "30",
             "unit": "deg", "policy": "ADVISORY", "basis": "PUBLISHED_TYPICAL", "source_refs": ["S-1"]},
            {"limit_id": "L-SLOPE-ASPH", "rule_id": "R-SLOPE", "scope": {"process": "P-ASPH"}, "value": "1200",
             "unit": "arcmin", "policy": "HARD", "basis": "DERIVED_SCREENING", "source_refs": ["S-1"],
             "assumption": "Aspheric polishing tools reach 20 degrees."},
            {"limit_id": "L-OFF", "rule_id": "R-OFF", "scope": {}, "value": "1", "unit": "mm", "policy": "HARD",
             "basis": "PUBLISHED_TYPICAL", "source_refs": ["S-1"]},
            {"limit_id": "L-OVERLAP", "rule_id": "R-OVERLAP", "scope": {}, "value": "0", "unit": "count",
             "policy": "HARD", "basis": "CONVENTION", "source_refs": ["S-2"]},
            {"limit_id": "L-RATIO", "rule_id": "R-RATIO", "scope": {}, "value": "4", "unit": "1",
             "policy": "MANUAL", "basis": "CONVENTION", "source_refs": ["S-2"]},
        ],
    })


def overlay(**fields: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {"schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "OVERLAY",
                           "profile_id": "test-overlay", "profile_version": "1"}
    doc.update(fields)
    return doc


def by_id(entries: list[dict[str, Any]], key: str, ident: str) -> dict[str, Any]:
    return next(entry for entry in entries if entry[key] == ident)


def write_json(path: Path, document: Any) -> Path:
    path.write_text(json.dumps(document, indent=1), encoding="utf-8")
    return path


def element(element_id: str, value: str | None, *, metric: str = "thick_mm", state: str = EXACT,
            reason: str | None = None, **context: Any) -> Measurement:
    ctx = {k: (Decimal(v) if k.endswith("_mm") else v) for k, v in context.items()}
    return Measurement(metric, Subject(LENS_ELEMENT, element_id, element_id=element_id), state,
                       None if value is None else Decimal(value), reason=reason, context=ctx)


def surface(subject_id: str, value: str | None, *, metric: str = "slope_deg", state: str = EXACT,
            lower: str | None = None, upper: str | None = None, reason: str | None = None,
            location: dict | None = None, details: dict | None = None, **context: Any) -> Measurement:
    element_id, _, rest = subject_id.partition("/")
    surface_id, _, domain = rest.partition("@")
    ctx = {k: (Decimal(v) if k.endswith("_mm") else v) for k, v in context.items()}
    return Measurement(metric, Subject(SURFACE, subject_id, element_id=element_id, surface_id=surface_id,
                                       domain=domain or None), state,
                       None if value is None else Decimal(value),
                       lower=None if lower is None else Decimal(lower), upper=None if upper is None else Decimal(upper),
                       reason=reason, location=location or {}, context=ctx, details=details or {})


def pair(pair_id: str, value: str | None, *, state: str = EXACT, reason: str | None = None) -> Measurement:
    return Measurement("overlap_count", Subject(BODY_PAIR, pair_id), state, None if value is None else Decimal(value),
                       reason=reason)


def standard_measurements() -> list[Measurement]:
    """One measurement set over all three families: PASS, WARNING, FAIL, UNKNOWN and NOT_APPLICABLE rows."""

    return [
        element("L1", "2.5", outline_diameter_mm="25", material="N-BK7"),             # PASS (>= 1.0 mm)
        element("L2", "0.8", outline_diameter_mm="25", material="N-BK7"),             # ADVISORY (< 1.0 mm)
        element("L3", "0.4", outline_diameter_mm="8", material="N-BK7"),             # FAIL (< 500 um, HARD)
        element("L4", "0.4", outline_diameter_mm="8", material="CAF2"),     # DISABLED row: no report row
        element("L5", None, state="OUT_OF_MODEL_SCOPE", reason="THIN_LENS_HAS_NO_BODY"),
        element("L1", "3", metric="unused_mm"),
        surface("L1/S1@CLEAR", "12.5", surface_shape="SPHERE", location={"r_mm": "12", "region": "RIM"}),
        surface("L1/S2@CLEAR", "25", surface_shape="CONIC"),                # FAIL (> 20 deg, HARD)
        surface("L2/S1@CLEAR", None, state="NOT_APPLICABLE", reason="PLANE", surface_shape="PLANE"),
        pair("L1+L2", "0"),                                                  # PASS
        pair("L2+L3", "1"),                                                  # FAIL
        surface("L1/S1@CLEAR", "3.5", metric="test_ratio", surface_shape="SPHERE",
                details={"candidates": [{"method_id": "M-FIZ", "verdict": "FEASIBLE", "source_refs": []}]}),
        surface("L1/S2@CLEAR", None, metric="test_ratio", state="MISSING_INPUT", reason="NO_FORM_REQUIREMENT",
                surface_shape="CONIC"),
    ]
