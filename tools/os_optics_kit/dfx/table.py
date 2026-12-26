"""The table form of a capability profile: CSV files a person can edit in a spreadsheet, and their import.

``export_tables(profile_doc)`` returns ``{file name: text}``; ``import_tables(directory)`` reads such a directory back
into a profile document. The files are UTF-8 with a BOM, ``\\n`` line ends, RFC 4180 quoting, a fixed column order and
rows sorted by id (limits by rule, then id):

* ``profile.csv``: ``field,value`` rows (schema, schema_version, kind, profile_id, profile_version, status, title,
  statement, vendor_name, vendor_site);
* ``sources.csv``, ``processes.csv``, ``rules.csv``: one column per field;
* ``methods.csv``: one column per field, ``envelope_<key>`` per envelope key and ``expanded_uncertainty_<field>``
  (``expanded_uncertainty_applies_to`` holds scope predicates as ``attribute=predicate`` pairs separated by ``;``,
  for example ``surface_shape=CONIC|EVEN_ASPHERE;test_diameter_mm=[0,40]``);
* ``method_specs.csv``: the methods' published specs (method_id, quantity, value, unit, source_refs, note), in each
  method's order;
* ``method_configurations.csv``: the methods' configurations (method_id, configuration_id, title, ``envelope_<key>``
  per envelope key, source_refs, note), one row per (method, configuration), in each method's order;
* ``limits.csv``: limit_id, rule_id, one column per scope attribute (``model.SCOPE_ATTRIBUTES`` order), value, unit,
  policy, basis, source_refs, assumption, note;
* ``PROFILE.md``: a generated view of every table and the profile's notices (never read on import).

A list in a cell is ``|``-separated; booleans are ``true`` / ``false``; an empty cell is an absent value. Import refuses
(``TABLE_INVALID``, nothing written) an unknown or missing column, an unknown ``.csv`` file, a malformed cell, and -
with ``load_validated`` - every profile validation problem, each with ``file``, ``row`` (1-based data row), ``column``,
``code`` and ``message``. A table exported before a column existed may lack it (``LATER_COLUMNS``). Export -> import -> export is byte-identical.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from . import profile as pf
from .model import SCOPE_ATTRIBUTES

PROFILE_FIELDS = ("schema", "schema_version", "kind", "profile_id", "profile_version", "status", "title", "statement",
                  "vendor_name", "vendor_site")
UNCERTAINTY_COLUMNS = tuple(f"expanded_uncertainty_{key}" for key in pf.UNCERTAINTY_FIELDS)
ENVELOPE_COLUMNS = tuple(f"envelope_{key}" for key in pf.ENVELOPE_KEYS)
COLUMNS: dict[str, tuple[str, ...]] = {
    "sources.csv": pf.SOURCE_FIELDS,
    "processes.csv": pf.PROCESS_FIELDS,
    "methods.csv": ("method_id", "title", "characteristics", "coverage", "dedicated_tooling", *ENVELOPE_COLUMNS,
                    *UNCERTAINTY_COLUMNS, "source_refs", "note"),
    "method_specs.csv": ("method_id", *pf.SPEC_FIELDS),
    "method_configurations.csv": ("method_id", "configuration_id", "title", *ENVELOPE_COLUMNS, "source_refs", "note"),
    "rules.csv": pf.RULE_FIELDS,
    "limits.csv": ("limit_id", "rule_id", *SCOPE_ATTRIBUTES, "value", "unit", "policy", "basis", "source_refs",
                   "assumption", "note"),
}
#: Columns an export of an earlier Kit does not have. Without one, its cells count as empty: they constrain nothing.
LATER_COLUMNS = {"limits.csv": ("coating_kind", "access_purpose")}
LIST_FILES = {"sources": "sources.csv", "processes": "processes.csv", "methods": "methods.csv", "rules": "rules.csv",
              "limits": "limits.csv"}
PROFILE_FILE = "profile.csv"
SPECS_FILE = "method_specs.csv"
CONFIGURATIONS_FILE = "method_configurations.csv"
MARKDOWN_FILE = "PROFILE.md"
#: Every file an export writes.
TABLE_FILES = (PROFILE_FILE, *COLUMNS, MARKDOWN_FILE)
LIST_COLUMNS = {
    "processes.csv": ("default_for_shapes", "source_refs"),
    "methods.csv": ("characteristics", "envelope_shapes", "envelope_forms", "envelope_requires",
                    "expanded_uncertainty_subjects", "expanded_uncertainty_source_refs", "source_refs"),
    "method_specs.csv": ("source_refs",),
    "method_configurations.csv": ("envelope_shapes", "envelope_forms", "envelope_requires", "source_refs"),
    "limits.csv": ("source_refs",),
}
BOOL_COLUMNS = {"methods.csv": ("dedicated_tooling", "envelope_inflection_allowed"), "rules.csv": ("enabled",),
                "method_configurations.csv": ("envelope_inflection_allowed",)}
#: Columns holding scope predicates as ``attribute=predicate`` pairs separated by ``;``.
SCOPE_COLUMNS = {"methods.csv": ("expanded_uncertainty_applies_to",)}
BOM = "\ufeff"


# --------------------------------------------------------------------------------------------- export

def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return "|".join(str(item) for item in value)
    return str(value)


def _csv_text(columns: Sequence[str], rows: Sequence[Mapping[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_cell(row.get(column)) for column in columns])
    return BOM + buffer.getvalue()


def _method_row(method: Mapping[str, Any]) -> dict[str, Any]:
    row = {key: method.get(key) for key in ("method_id", "title", "characteristics", "coverage", "dedicated_tooling",
                                             "source_refs", "note")}
    for key, value in (method.get("envelope") or {}).items():
        row[f"envelope_{key}"] = value
    for key, value in (method.get("expanded_uncertainty") or {}).items():
        row[f"expanded_uncertainty_{key}"] = pf.scope_text(value) if key == "applies_to" else value
    return row


def _configuration_rows(methods: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for method in methods:
        for configuration in method.get("configurations") or []:
            row = {"method_id": method["method_id"], **{k: v for k, v in configuration.items() if k != "envelope"}}
            for key, value in (configuration.get("envelope") or {}).items():
                row[f"envelope_{key}"] = value
            rows.append(row)
    return rows


def _limit_row(limit: Mapping[str, Any]) -> dict[str, Any]:
    row = {key: value for key, value in limit.items() if key != "scope"}
    row.update(limit.get("scope") or {})
    return row


def export_tables(profile_doc: Mapping[str, Any], base: Mapping[str, Any] | None = None, *,
                  effective: bool = False) -> dict[str, str]:
    """``{file name: text}`` of a valid profile document (a BASE, or an OVERLAY that validates on ``base``, default
    the bundled default profile; ``effective``: a merged profile, ``pf.validate``); ``PROFILE_INVALID`` otherwise."""

    problems = pf.validate(profile_doc, base, effective=effective)
    if problems:
        raise pf.refusal(problems, "the profile does not validate")
    doc = pf.normalize(profile_doc)
    vendor = doc.get("vendor") or {}
    values = {**{key: doc.get(key) for key in PROFILE_FIELDS}, "vendor_name": vendor.get("name"),
              "vendor_site": vendor.get("site")}
    files = {PROFILE_FILE: _csv_text(("field", "value"), [{"field": key, "value": values.get(key)}
                                                          for key in PROFILE_FIELDS])}
    specs: list[dict[str, Any]] = []
    configurations: list[dict[str, Any]] = []
    for list_name, file_name in LIST_FILES.items():
        entries = doc.get(list_name) or []
        if list_name == "methods":
            rows = [_method_row(method) for method in entries]
            specs = [{"method_id": method["method_id"], **spec} for method in entries
                     for spec in method.get("published_specs") or []]
            configurations = _configuration_rows(entries)
        elif list_name == "limits":
            rows = [_limit_row(limit) for limit in entries]
        else:
            rows = list(entries)
        files[file_name] = _csv_text(COLUMNS[file_name], rows)
    files[SPECS_FILE] = _csv_text(COLUMNS[SPECS_FILE], specs)
    files[CONFIGURATIONS_FILE] = _csv_text(COLUMNS[CONFIGURATIONS_FILE], configurations)
    files[MARKDOWN_FILE] = render_markdown(doc)
    return {name: files[name] for name in TABLE_FILES}


def _md(value: Any) -> str:
    text = _cell(value)
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _md_table(columns: Sequence[str], rows: Sequence[Mapping[str, Any]]) -> list[str]:
    if not rows:
        return ["(none)", ""]
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(_md(row.get(column)) for column in columns) + " |" for row in rows]
    return [*lines, ""]


def render_markdown(doc: Mapping[str, Any]) -> str:
    """A person's view of a normalized profile document (generated; import never reads it)."""

    lines = [f"# {_md(doc.get('title') or doc.get('profile_id'))}", "",
             f"Profile `{doc.get('profile_id')}` version `{doc.get('profile_version')}`, kind {doc.get('kind')}, "
             f"status **{doc.get('status') or '(inherited)'}**.", ""]
    if doc.get("statement"):
        lines += [f"> {_md(doc['statement'])}", ""]
    if doc.get("status") == pf.PUBLIC_SCREENING:
        lines += ["> " + pf.PUBLIC_NOTICE.format(profile_id=doc.get("profile_id"),
                                                 profile_version=doc.get("profile_version")), ""]
    lines += ["This file is generated from the CSV tables beside it (`os-optics-kit dfx profile export`); edit the CSV "
              "files and import them with `os-optics-kit dfx profile import`.", ""]
    vendor = doc.get("vendor") or {}
    if vendor.get("name") or vendor.get("site"):
        lines += [f"Vendor: {_md(vendor.get('name'))} {_md(vendor.get('site'))}".rstrip(), ""]
    tables = export_rows(doc)
    for title, file_name in (("Rules", "rules.csv"), ("Limits", "limits.csv"), ("Processes", "processes.csv"),
                             ("Test methods", "methods.csv"), ("Test method configurations", CONFIGURATIONS_FILE),
                             ("Published method specifications", SPECS_FILE),
                             ("Sources", "sources.csv")):
        rows = tables[file_name]
        columns = [c for c in COLUMNS[file_name] if any(row.get(c) not in (None, "", []) for row in rows)] or \
            list(COLUMNS[file_name][:1])
        lines += [f"## {title}", "", *_md_table(columns, rows)]
    return "\n".join(lines).rstrip("\n") + "\n"


def export_rows(doc: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The rows of every list table of a normalized document."""

    methods = doc.get("methods") or []
    return {"sources.csv": list(doc.get("sources") or []), "processes.csv": list(doc.get("processes") or []),
            "methods.csv": [_method_row(m) for m in methods],
            SPECS_FILE: [{"method_id": m["method_id"], **s} for m in methods for s in m.get("published_specs") or []],
            CONFIGURATIONS_FILE: _configuration_rows(methods),
            "rules.csv": list(doc.get("rules") or []),
            "limits.csv": [_limit_row(limit) for limit in doc.get("limits") or []]}


def write_tables(files: Mapping[str, str], out_dir: Path) -> None:
    for name, text in files.items():
        data = text.encode("utf-8")
        (Path(out_dir) / name).write_bytes(data)


# --------------------------------------------------------------------------------------------- import

class _TableProblems:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, file: str | None, row: int | None, column: str | None, code: str, message: str,
            path: str | None = None) -> None:
        item: dict[str, Any] = {"file": file, "row": row, "column": column, "code": code, "message": message}
        if path is not None:
            item["path"] = path
        self.items.append(item)


class _Locator:
    """Where each imported value came from: list entry id -> data row, published spec -> row of method_specs.csv,
    profile field -> row of profile.csv."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, int]] = {name: {} for name in LIST_FILES}
        self.index_rows: dict[str, list[int]] = {name: [] for name in LIST_FILES}
        self.spec_rows: dict[tuple[str, int], int] = {}
        self.configuration_rows: dict[tuple[str, str], int] = {}
        self.field_rows: dict[str, int] = {}

    def locate(self, path: str) -> tuple[str | None, int | None, str | None]:
        match = re.fullmatch(r"(\w+)\[([^\]]*)\](?:\.(.*))?", path)
        if match is None:
            key = path.split(".")[0]
            column_key = {"vendor.name": "vendor_name", "vendor.site": "vendor_site"}.get(path, key)
            return PROFILE_FILE, self.field_rows.get(column_key), "value"
        list_name, ident, rest = match.groups()
        file_name = LIST_FILES.get(list_name)
        if file_name is None:
            return None, None, None
        if ident.startswith("#") and ident[1:].isdigit():
            index = int(ident[1:])
            rows = self.index_rows[list_name]
            row = rows[index] if index < len(rows) else None
        else:
            row = self.rows[list_name].get(ident)
        column = None
        if rest:
            configuration = re.fullmatch(r"configurations\[([^\]]*)\](?:\.(.*))?", rest)
            if configuration is not None:
                field, _, key = (configuration.group(2) or "").partition(".")
                column = (f"envelope_{key.split('.')[0]}" if field == "envelope" and key else field) or None
                return CONFIGURATIONS_FILE, self.configuration_rows.get((ident, configuration.group(1))), column
            head, _, tail = rest.partition(".")
            spec = re.fullmatch(r"published_specs\[(\d+)\]", head)
            if spec is not None:
                return SPECS_FILE, self.spec_rows.get((ident, int(spec.group(1)))), tail or None
            if head == "scope":
                column = tail or None
            elif head in ("envelope", "expanded_uncertainty"):
                column = (f"{head}_{tail.split('.')[0]}" if tail
                          else (f"{head}_value" if head == "expanded_uncertainty" else None))
            else:
                column = head
        return file_name, row, column


def _read_csv(path: Path, problems: _TableProblems) -> tuple[list[str], list[tuple[int, list[str]]]] | None:
    name = path.name
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except OSError as exc:
        problems.add(name, None, None, "FILE_UNREADABLE", f"cannot read {name}: {exc.strerror or exc}")
        return None
    except UnicodeDecodeError as exc:
        problems.add(name, None, None, "FILE_UNREADABLE", f"{name} is not UTF-8: {exc}")
        return None
    try:
        records = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except csv.Error as exc:
        problems.add(name, None, None, "BAD_CSV", f"{name} is not valid CSV: {exc}")
        return None
    if not records:
        problems.add(name, None, None, "MISSING_COLUMN", f"{name} has no header row")
        return None
    header, rows = records[0], []
    for number, record in enumerate(records[1:], start=1):
        if not record:
            continue
        rows.append((number, record))
    return header, rows


def _check_header(name: str, header: Sequence[str], expected: Sequence[str], problems: _TableProblems) -> bool:
    ok = True
    seen: set[str] = set()
    for column in header:
        if column in seen:
            problems.add(name, None, column, "DUPLICATE_COLUMN", f"{name}: the column {column!r} appears twice")
            ok = False
        seen.add(column)
        if column not in expected:
            problems.add(name, None, column, "UNKNOWN_COLUMN", f"{name}: {column!r} is not a column of this table "
                         f"(columns: {', '.join(expected)})")
            ok = False
    for column in expected:
        if column not in seen and column not in LATER_COLUMNS.get(name, ()):
            problems.add(name, None, column, "MISSING_COLUMN", f"{name}: the column {column!r} is missing")
            ok = False
    return ok


def _cells(name: str, header: Sequence[str], number: int, record: Sequence[str],
           problems: _TableProblems) -> dict[str, Any] | None:
    if len(record) != len(header):
        problems.add(name, number, None, "BAD_ROW", f"{name} row {number} has {len(record)} cells, the header "
                     f"{len(header)}")
        return None
    out: dict[str, Any] = {}
    lists, bools, scopes = LIST_COLUMNS.get(name, ()), BOOL_COLUMNS.get(name, ()), SCOPE_COLUMNS.get(name, ())
    for column, text in zip(header, record):
        if text == "":
            continue
        if column in scopes:
            scope = _scope_cell(text)
            if scope is None:
                problems.add(name, number, column, "BAD_SCOPE", f"{name} row {number}, {column}: {text!r} must be "
                             "attribute=predicate pairs separated by ';' (each attribute once)")
                continue
            out[column] = scope
        elif column in lists:
            items = text.split("|")
            if any(item == "" or item != item.strip() for item in items):
                problems.add(name, number, column, "BAD_LIST", f"{name} row {number}, {column}: {text!r} must be "
                             "values separated by '|' without spaces or empty values")
                continue
            out[column] = items
        elif column in bools:
            if text not in ("true", "false"):
                problems.add(name, number, column, "BAD_BOOLEAN", f"{name} row {number}, {column}: {text!r} must be "
                             "true or false")
                continue
            out[column] = text == "true"
        else:
            out[column] = text
    return out


def _scope_cell(text: str) -> dict[str, str] | None:
    """``attribute=predicate`` pairs separated by ``;`` as a dict (``None`` when malformed); the predicates' grammar is
    checked by profile validation."""

    out: dict[str, str] = {}
    for part in text.split(";"):
        attribute, sep, predicate = part.partition("=")
        if not sep or not attribute or attribute != attribute.strip() or attribute in out or not predicate:
            return None
        out[attribute] = predicate
    return out


def _import_profile_fields(directory: Path, problems: _TableProblems, locator: _Locator) -> dict[str, Any]:
    path = directory / PROFILE_FILE
    if not path.is_file():
        problems.add(PROFILE_FILE, None, None, "MISSING_FILE", f"the table directory holds no {PROFILE_FILE}")
        return {}
    read = _read_csv(path, problems)
    if read is None:
        return {}
    header, rows = read
    if not _check_header(PROFILE_FILE, header, ("field", "value"), problems):
        return {}
    values: dict[str, str] = {}
    for number, record in rows:
        cells = _cells(PROFILE_FILE, header, number, record, problems)
        if cells is None:
            continue
        key = cells.get("field", "")
        if key not in PROFILE_FIELDS:
            problems.add(PROFILE_FILE, number, "field", "UNKNOWN_FIELD", f"{PROFILE_FILE} row {number}: {key!r} is not "
                         f"a profile field (fields: {', '.join(PROFILE_FIELDS)})")
            continue
        if key in locator.field_rows:
            problems.add(PROFILE_FILE, number, "field", "DUPLICATE_FIELD", f"{PROFILE_FILE}: the field {key!r} "
                         "appears twice")
            continue
        locator.field_rows[key] = number
        if "value" in cells:
            values[key] = cells["value"]
    doc: dict[str, Any] = {}
    for key in PROFILE_FIELDS[:8]:
        if key in values:
            doc[key] = values[key]
    if "schema_version" in doc:
        text = doc["schema_version"]
        if not text.isdigit():
            problems.add(PROFILE_FILE, locator.field_rows.get("schema_version"), "value", "BAD_NUMBER",
                         f"schema_version {text!r} must be an integer")
        else:
            doc["schema_version"] = int(text)
    if "vendor_name" in values or "vendor_site" in values or doc.get("kind") == pf.BASE:
        doc["vendor"] = {"name": values.get("vendor_name"), "site": values.get("vendor_site")}
    return doc


def _list_entry(name: str, cells: dict[str, Any]) -> dict[str, Any]:
    if name == "methods.csv":
        entry = {k: v for k, v in cells.items() if not k.startswith(("envelope_", "expanded_uncertainty_"))}
        envelope = {k[len("envelope_"):]: v for k, v in cells.items() if k.startswith("envelope_")}
        entry["envelope"] = envelope
        uncertainty = {k[len("expanded_uncertainty_"):]: v for k, v in cells.items()
                       if k.startswith("expanded_uncertainty_")}
        if uncertainty:
            entry["expanded_uncertainty"] = uncertainty
        return entry
    if name == "limits.csv":
        entry = {k: v for k, v in cells.items() if k not in SCOPE_ATTRIBUTES}
        entry["scope"] = {k: v for k, v in cells.items() if k in SCOPE_ATTRIBUTES}
        return entry
    return dict(cells)


def _import(directory: Path) -> tuple[dict[str, Any], _Locator, _TableProblems]:
    directory = Path(directory)
    problems = _TableProblems()
    locator = _Locator()
    if not directory.is_dir():
        problems.add(None, None, None, "MISSING_FILE", f"{directory.name} is not a directory")
        return {}, locator, problems
    known = {PROFILE_FILE, *COLUMNS}
    for path in sorted(directory.iterdir()):
        if path.suffix.lower() == ".csv" and path.name not in known:
            problems.add(path.name, None, None, "UNKNOWN_FILE", f"{path.name} is not a profile table (tables: "
                         f"{', '.join(sorted(known))})")
    doc = _import_profile_fields(directory, problems, locator)
    for list_name, file_name in LIST_FILES.items():
        path = directory / file_name
        if not path.is_file():
            continue
        read = _read_csv(path, problems)
        if read is None or not _check_header(file_name, read[0], COLUMNS[file_name], problems):
            continue
        header, rows = read
        entries: list[dict[str, Any]] = []
        id_field = pf.LISTS[list_name]
        for number, record in rows:
            cells = _cells(file_name, header, number, record, problems)
            if cells is None:
                continue
            entry = _list_entry(file_name, cells)
            ident = entry.get(id_field)
            if isinstance(ident, str):
                locator.rows[list_name].setdefault(ident, number)
            locator.index_rows[list_name].append(number)
            entries.append(entry)
        doc[list_name] = entries
    path = directory / SPECS_FILE
    if path.is_file():
        read = _read_csv(path, problems)
        if read is not None and _check_header(SPECS_FILE, read[0], COLUMNS[SPECS_FILE], problems):
            header, rows = read
            methods = {m.get("method_id"): m for m in doc.get("methods") or []}
            for number, record in rows:
                cells = _cells(SPECS_FILE, header, number, record, problems)
                if cells is None:
                    continue
                method = methods.get(cells.pop("method_id", None))
                if method is None:
                    problems.add(SPECS_FILE, number, "method_id", "UNKNOWN_METHOD", f"{SPECS_FILE} row {number}: no "
                                 "method of methods.csv has this method_id")
                    continue
                specs = method.setdefault("published_specs", [])
                locator.spec_rows[(str(method.get("method_id")), len(specs))] = number
                specs.append(cells)
    path = directory / CONFIGURATIONS_FILE
    if path.is_file():
        read = _read_csv(path, problems)
        if read is not None and _check_header(CONFIGURATIONS_FILE, read[0], COLUMNS[CONFIGURATIONS_FILE], problems):
            header, rows = read
            methods = {m.get("method_id"): m for m in doc.get("methods") or []}
            for number, record in rows:
                cells = _cells(CONFIGURATIONS_FILE, header, number, record, problems)
                if cells is None:
                    continue
                method = methods.get(cells.pop("method_id", None))
                if method is None:
                    problems.add(CONFIGURATIONS_FILE, number, "method_id", "UNKNOWN_METHOD", f"{CONFIGURATIONS_FILE} "
                                 f"row {number}: no method of methods.csv has this method_id")
                    continue
                entry = {k: v for k, v in cells.items() if not k.startswith("envelope_")}
                entry["envelope"] = {k[len("envelope_"):]: v for k, v in cells.items() if k.startswith("envelope_")}
                configurations = method.setdefault("configurations", [])
                method_id = str(method.get("method_id"))
                locator.configuration_rows.setdefault((method_id, f"#{len(configurations)}"), number)
                if isinstance(entry.get("configuration_id"), str):
                    locator.configuration_rows.setdefault((method_id, entry["configuration_id"]), number)
                configurations.append(entry)
    return doc, locator, problems


def _refuse(problems: Sequence[Mapping[str, Any]], directory: Path) -> wc.WorkflowError:
    first = problems[0]
    where = ", ".join(str(part) for part in (first.get("file"), first.get("row") and f"row {first['row']}",
                                              first.get("column")) if part)
    return wc.WorkflowError("TABLE_INVALID", f"the profile tables in {Path(directory).name} have {len(problems)} "
                            f"problem(s); first: {first['code']} ({where or 'directory'}): {first['message']}",
                            problems=list(problems))


def import_tables(directory: Path) -> dict[str, Any]:
    """The profile document of a table directory (not yet validated as a profile); ``TABLE_INVALID`` for problems of
    the tables themselves."""

    doc, _, problems = _import(directory)
    if problems.items:
        raise _refuse(problems.items, directory)
    return doc


def load_validated(directory: Path, base: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The normalized, validated profile document of a table directory (an OVERLAY is validated merged onto ``base``,
    default the bundled default profile); ``TABLE_INVALID`` with every table and profile problem located by file, row
    and column."""

    doc, locator, problems = _import(directory)
    if problems.items:
        raise _refuse(problems.items, directory)
    found = pf.validate(doc, base)
    if found:
        for problem in found:
            file_name, row, column = locator.locate(problem.path) if problem.layer in (None, "profile") else \
                (None, None, None)
            problems.add(file_name, row, column, problem.code, problem.message, problem.path)
        raise _refuse(problems.items, directory)
    return pf.normalize(doc)
