"""The DFX report (``os-optics-kit.dfx-report`` version 1) and its three files: ``dfx.json`` (canonical: sorted keys,
indent 1, ASCII, trailing newline; no timestamp, so the same inputs give the same bytes), ``dfx.md`` (for a person) and
``dfx.csv`` (UTF-8 with a BOM, one line per report row).

``build_report`` and the ``render_*`` functions are pure; ``write_report`` writes the files into a prepared directory.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .. import iso10110, workflow_common as wc
from . import profile as pf
from .model import FAMILIES

SCHEMA = "os-optics-kit.dfx-report"
SCHEMA_VERSION = 1
JSON_FILE, MARKDOWN_FILE, CSV_FILE = "dfx.json", "dfx.md", "dfx.csv"
#: The entries ``dfx check`` writes in its output directory.
PRODUCED = (JSON_FILE, MARKDOWN_FILE, CSV_FILE)
CSV_COLUMNS = ("family", "rule_id", "subject_kind", "subject_id", "element_id", "surface_id", "domain", "metric_id",
               "measurement_state", "value", "lower", "upper", "unit", "location", "comparator", "limit_value",
               "limit_unit", "limit_id", "scope", "policy", "basis", "source_refs", "outcome", "status", "reason",
               "profile_id", "profile_version", "profile_status", "message", "notice")
#: Markdown cell length before it is shortened (the JSON keeps everything).
MD_CELL_LIMIT = 240
#: Significant digits of a number shown in ``dfx.md`` (``dfx.json`` and ``dfx.csv`` keep the exact text).
MD_DIGITS = 6


def build_report(body: Mapping[str, Any], inputs: Mapping[str, Any], tool: Mapping[str, Any]) -> dict[str, Any]:
    """The report document: ``evaluate``'s ``body`` with the ``inputs`` record and the ``tool`` identity."""

    return {"schema": SCHEMA, "schema_version": SCHEMA_VERSION, "tool": dict(tool), "inputs": dict(inputs),
            "profile": body["profile"], "selection": body["selection"], "summary": body["summary"],
            "coverage": body["coverage"], "rows": body["rows"], "spec_texts": list(body.get("spec_texts") or []),
            "sources": body["sources"],
            "notices": body["notices"]}


def render_json(report: Mapping[str, Any]) -> str:
    return json.dumps(wc.json_safe(report), indent=1, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n"


# --------------------------------------------------------------------------------------------- CSV

def _csv_row(row: Mapping[str, Any]) -> dict[str, Any]:
    subject, metric, limit = row["subject"], row["metric"], row.get("limit") or {}
    return {
        "family": row["family"], "rule_id": row["rule_id"], "subject_kind": subject.get("kind"),
        "subject_id": subject.get("id"), "element_id": subject.get("element_id"),
        "surface_id": subject.get("surface_id"), "domain": subject.get("domain"), "metric_id": metric["id"],
        "measurement_state": metric["state"], "value": metric.get("value"), "lower": metric.get("lower"),
        "upper": metric.get("upper"), "unit": metric["unit"],
        "location": wc.canonical_json(metric["location"]) if metric.get("location") else None,
        "comparator": limit.get("comparator"), "limit_value": limit.get("value"), "limit_unit": limit.get("unit"),
        "limit_id": limit.get("limit_id"), "scope": pf.scope_text(limit.get("scope")) or None,
        "policy": limit.get("policy"), "basis": limit.get("basis"),
        "source_refs": "|".join(limit.get("source_refs") or []) or None, "outcome": row["outcome"],
        "status": row["status"], "reason": row.get("reason"), "profile_id": row["profile"]["profile_id"],
        "profile_version": row["profile"]["profile_version"], "profile_status": row["profile"].get("profile_status"),
        "message": row.get("message"),
    }


def render_csv(report: Mapping[str, Any]) -> str:
    """One line per report row (``CSV_COLUMNS``), ``\\n`` line ends; ``write_report`` adds the BOM."""

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    # Keep the profile context when a reader filters the spreadsheet or copies a single row.
    notice = " ".join(" ".join(text.splitlines()) for text in report.get("notices") or [])
    if notice.lstrip().startswith(("=", "+", "-", "@")):
        notice = "'" + notice  # a user-supplied profile statement is spreadsheet text
    for row in report["rows"]:
        values = _csv_row(row)
        values["notice"] = notice
        writer.writerow(["" if values[c] is None else str(values[c]) for c in CSV_COLUMNS])
    return buffer.getvalue()


# --------------------------------------------------------------------------------------------- Markdown

def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    return text if len(text) <= MD_CELL_LIMIT else text[:MD_CELL_LIMIT - 3] + "..."


def _table(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(_cell(value) for value in row) + " |" for row in rows]
    return [*lines, ""]


def _shown(value: Any) -> str:
    """A number rounded to ``MD_DIGITS`` significant digits for the Markdown report; other values unchanged."""

    if value is None:
        return ""
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return str(value)
    if not number.is_finite() or len(number.as_tuple().digits) <= MD_DIGITS:
        return str(value)
    return format(number, f".{MD_DIGITS}g")


def _with_unit(value: Any, unit: Any) -> str:
    return _shown(value) if unit in (None, "", "1") else f"{_shown(value)} {unit}"


def _measured(row: Mapping[str, Any]) -> str:
    metric = row["metric"]
    if metric.get("value") is None:
        text = metric["state"]
    else:
        text = _with_unit(metric["value"], metric["unit"])
        if metric.get("lower") is not None or metric.get("upper") is not None:
            low = _shown(metric.get("lower")) or "-inf"
            high = _shown(metric.get("upper")) or "+inf"
            text += f" in [{low}, {high}]"
    location = metric.get("location") or {}
    if location:
        text += " at " + ", ".join(f"{k}={_shown(v) if not isinstance(v, (list, dict)) else v}"
                                   for k, v in sorted(location.items()))
    details = row.get("details") or {}
    for note in (details.get("conversion"), details.get("covers") and f"holds for {details['covers']}"):
        if note:
            text += f"; {note}"
    return text


def _limit(row: Mapping[str, Any]) -> str:
    limit = row.get("limit")
    if not limit:
        return ""
    text = (f"{limit['comparator']} {_with_unit(limit.get('value'), limit.get('unit'))} "
            f"({limit['limit_id']}, {limit['policy']})")
    scope = pf.scope_text(limit.get("scope"))
    return f"{text}; scope {scope}" if scope else text


def _not_applicable(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """NOT_APPLICABLE rows of one family, grouped by rule and reason (the JSON and CSV list each)."""

    groups: dict[tuple[str, str], list[str]] = {}
    for row in rows:
        groups.setdefault((row["rule_id"], row.get("reason") or ""), []).append(row["subject"]["id"])
    return _table(("rule", "reason", "subjects"),
                  [(rule_id, reason, ", ".join(subjects)) for (rule_id, reason), subjects in sorted(groups.items())])


def render_markdown(report: Mapping[str, Any]) -> str:
    """The person's report: profile banner and notices, summary, one table per selected family, coverage and
    sources."""

    profile = report["profile"]
    summary = report["summary"]
    inputs = report.get("inputs") or {}
    source = inputs.get("source") or {}
    lines = ["# DFX screening report", "",
             f"Profile **{profile['profile_id']} {profile['profile_version']}**, status **{profile['status']}**. "
             "This is a screening against stated limits, not an approval of the design by any supplier. Numbers are "
             f"shown to {MD_DIGITS} significant digits; dfx.json and dfx.csv hold the exact values.", ""]
    lines += [f"> {_cell(notice)}" for notice in report.get("notices") or []]
    lines += ["", f"Source: {source.get('name')} ({source.get('kind')}, sha256 {source.get('sha256')})", ""]
    run = inputs.get("run")
    if run:
        lines += [f"Saved run freshness: {run.get('freshness')} {', '.join(run.get('reasons') or [])}".rstrip(), ""]
    lines += ["## Summary", "", f"Worst status of the selected families: **{summary['status']}**.", ""]
    families = report["coverage"]["families"]
    lines += _table(("family", "selected", "rows", "status") + tuple(summary["counts"]),
                    [(f["family"], "yes" if f["selected"] else "no", f["rows"], f["status"] or "-",
                      *((summary["by_family"].get(f["family"]) or {}).get("counts", {}).get(outcome, "-")
                        for outcome in summary["counts"])) for f in families])
    sources = {source["source_id"]: source for source in report.get("sources") or []}
    for family in FAMILIES:
        if not any(f["family"] == family and f["selected"] for f in families):
            continue
        rows = [row for row in report["rows"] if row["family"] == family]
        lines += [f"## {family}", ""]
        if not rows:
            lines += ["No rows.", ""]
            continue
        shown = [row for row in rows if row["outcome"] != "NOT_APPLICABLE"]
        if shown:
            lines += _table(("rule", "subject", "measured", "limit", "outcome", "reason", "sources"),
                            [(row["rule_id"], row["subject"]["id"], _measured(row), _limit(row), row["outcome"],
                              row.get("reason") or "", ", ".join((row.get("limit") or {}).get("source_refs") or []))
                             for row in shown])
        skipped = [row for row in rows if row["outcome"] == "NOT_APPLICABLE"]
        if skipped:
            lines += [f"Not applicable ({len(skipped)} rows):", ""]
            lines += _not_applicable(skipped)
    texts = report.get("spec_texts") or []
    if texts:
        lines += ["## Texts of the lens spec", "", "Converted to fixed units. A text is compared with a limit only where a rule "
                  "of the profile uses centring_tilt_arcsec (4/) or imperfection_size_mm (5/).", ""]
        lines += _table(("element", "field", "text", "states"),
                        [(text["element_id"], text["field"], text["text"],
                          iso10110.reading_text(text["reading"]) if "reading" in text else "not converted: no ISO 10110 code")
                         for text in texts])
    lines += ["## Coverage", ""]
    unselected = [f["family"] for f in families if not f["selected"]]
    lines += [f"Families not selected: {', '.join(unselected) if unselected else 'none'}.", ""]
    other = [rule for rule in report["coverage"]["rules"] if rule["state"] != "EVALUATED" or rule["disabled_subjects"]]
    if other:
        lines += _table(("rule", "family", "metric", "state", "disabled subjects"),
                        [(r["rule_id"], r["family"], r["metric"], r["state"], ", ".join(r["disabled_subjects"]))
                         for r in other])
    unevaluated = [row for row in report["rows"] if row["outcome"] == "NOT_EVALUATED"]
    if unevaluated:
        lines += ["Rows not evaluated:", ""]
        lines += _table(("rule", "subject", "status", "reason", "message"),
                        [(row["rule_id"], row["subject"]["id"], row["status"], row.get("reason"), row["message"])
                         for row in unevaluated])
    unused = report["coverage"].get("metrics_without_rules") or []
    if unused:
        lines += [f"Measured metrics no enabled rule uses: {', '.join(unused)}.", ""]
    lines += ["## Sources", ""]
    if sources:
        lines += _table(("source", "evidence", "title", "publisher", "url", "accessed"),
                        [(s["source_id"], s.get("evidence_type"), s.get("title"), s.get("publisher"), s.get("url"),
                          s.get("accessed")) for s in sources.values()])
    else:
        lines += ["No limit row was applied, so no source is cited.", ""]
    return "\n".join(lines).rstrip("\n") + "\n"


# --------------------------------------------------------------------------------------------- writing

def write_report(report: Mapping[str, Any], out_dir: Path) -> dict[str, str]:
    """Write ``dfx.json``, ``dfx.md`` and ``dfx.csv`` into ``out_dir`` (an existing, prepared directory); return their
    paths."""

    out_dir = Path(out_dir)
    wc.write_text_atomic(out_dir / JSON_FILE, render_json(report))
    wc.write_text_atomic(out_dir / MARKDOWN_FILE, render_markdown(report))
    wc.write_text_atomic(out_dir / CSV_FILE, "﻿" + render_csv(report))
    return {"dir": out_dir.as_posix(), "json": (out_dir / JSON_FILE).as_posix(),
            "md": (out_dir / MARKDOWN_FILE).as_posix(), "csv": (out_dir / CSV_FILE).as_posix()}
