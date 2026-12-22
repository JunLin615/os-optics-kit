"""Evidence rows for report: bind saved values to input bytes and sources without evaluating them."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import ntpath
from pathlib import Path, PureWindowsPath
import re
import stat
from urllib.parse import unquote
import zipfile

from . import workflow_common as wc

_REQUIRED = {"id", "subject", "project", "project_sha256", "metric", "stage", "grid", "status", "access"}
_OPTIONAL = {"scope", "assessment", "command", "notes", "cohort", "numerator", "denominator"}
_COLUMNS = _REQUIRED | {"value", "unit", "sources", "sha256"}
_reserved = getattr(ntpath, "isreserved", lambda name: PureWindowsPath(name).is_reserved())


def _require(condition, message, code="EVIDENCE_INVALID"):
    if not condition:
        raise wc.WorkflowError(code, message)


def _safe(name):
    """One unambiguous file name relative to the index, including on Windows."""
    _require(isinstance(name, str) and not re.search(r'[\x00-\x1f<>:"\\|?*]', name)
             and all(p and not p.endswith((" ", ".")) and not _reserved(p)
                     for p in name.split("/")), f"unsafe evidence path {name!r}", "EVIDENCE_PATH")
    return name


def _source(root, name):
    path = root / _safe(name)
    _require(path.resolve() == path and path.is_file(), f"missing or external evidence file {name!r}",
             "EVIDENCE_PATH")
    return path


def _check_count(row):
    """Count fractions are unit counts. Optical ratios or energy denominators belong in separate metrics."""
    value = row["value"]
    n, d = row.get("numerator"), row.get("denominator")
    fraction = re.fullmatch(r"(\d+)\s*/\s*(\d+)", value)
    if not (n or d or fraction):
        return
    if not n and not d and fraction:
        n, d = fraction.groups()
        row.update(numerator=n, denominator=d)
    _require(n and d and n.isdecimal() and d.isdecimal() and 0 <= int(n) <= int(d) and int(d) > 0
             and fraction and tuple(map(int, fraction.groups())) == (int(n), int(d)),
             f"{row['id']}: inconsistent count {value!r} ({n}/{d})", "EVIDENCE_COUNT")


def _parse(data, lookup, subjects=None):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    names = reader.fieldnames or []
    _require(len(names) == len(set(names)) and _COLUMNS <= set(names) <= _COLUMNS | _OPTIONAL,
             f"expected unique columns {sorted(_COLUMNS)}, optional {sorted(_OPTIONAL)}")
    items, ids, sources, aliases, cohorts = [], set(), set(), {}, {}
    missing = 0
    for raw in reader:
        _require(None not in raw and None not in raw.values(), f"row {reader.line_num}: wrong column count")
        row = {key: value.strip() for key, value in raw.items()}
        key, subject = row["id"], row["subject"]
        _require(all(row[k] for k in _REQUIRED) and key not in ids,
                 f"row {reader.line_num}: empty required field or duplicate id {key!r}")
        ids.add(key)
        _require(row["access"] in ("engine", "external", "archive"), f"{key}: unknown access")
        digest = row["project_sha256"]
        _require(lookup(_safe(row["project"]), "project") == digest
                 and aliases.setdefault(subject, digest) == digest
                 and (subjects is None or subjects.get(subject) == digest),
                 f"{key}: project bytes or subject {subject!r} differ", "EVIDENCE_IDENTITY")
        _require(row["status"] in ("MEASURED", "MISSING"), f"{key}: expected MEASURED or MISSING")
        absent = row["status"] == "MISSING"
        missing += int(absent)
        _require(all(bool(row[k]) != absent for k in ("value", "sources", "sha256"))
                 and not (absent and row.get("assessment")), f"{key}: value, sources or assessment contradict status")
        _check_count(row)
        if row.get("cohort") and row.get("denominator"):
            cohort = (row["stage"], row["cohort"])
            _require(cohorts.setdefault(cohort, row["denominator"]) == row["denominator"],
                     f"{key}: denominator changed within the same cohort", "EVIDENCE_COUNT")
        sources_cell, digest_cell = row.pop("sources"), row.pop("sha256")
        paths = [p.strip() for p in sources_cell.split("|")] if not absent else []
        hashes = [h.strip() for h in digest_cell.split("|")] if not absent else []
        _require(len(paths) == len(hashes) and len(set(paths)) == len(paths),
                 f"{key}: expected one hash per distinct source")
        for path, expected in zip(paths, hashes):
            _require(lookup(_safe(path), "source") == expected, f"{key}: SHA-256 differs for {path}",
                     "EVIDENCE_HASH")
            sources.add(path)
        items.append({**row, "sources": paths})
    _require(items, "empty evidence index")
    return {"items": items, "counts": {"items": len(items), "missing": missing, "sources": len(sources),
                                       "subjects": len(aliases)}}


def evidence_index(data, root, *, subjects=None):
    """Validate a UTF-8 CSV against a directory. Paths inside items and returned artifacts are relative to root."""
    root = Path(root).resolve()
    files = {}

    def lookup(name, role):
        if name not in files:
            path = _source(root, name)
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            files[name] = {"role": f"evidence {role}", "path": name, "sha256": digest, "bytes": path.stat().st_size}
        return files[name]["sha256"]

    index = _parse(data, lookup, subjects)
    return index, list(files.values())


def collect(index, out_dir, *, subjects=None):
    """Return a report section and artifacts. One source may support any number of measurements."""
    index = Path(index).resolve()
    data = index.read_bytes()
    section, files = evidence_index(data, index.parent, subjects=subjects)
    section["index"] = wc.relative(index, out_dir)
    files.insert(0, {"role": "evidence index", "path": _safe(index.name),
                     "sha256": wc.sha256_bytes(data), "bytes": len(data)})
    for artifact in files:
        artifact["path"] = wc.relative(index.parent / artifact["path"], out_dir)
    return section, files


def _portable_markdown(report):
    """One deterministic presentation of the standalone evidence and its artifact list."""
    from .build_report import render_markdown

    _require(report.get("kind") == "opensci-example.report"
             and report.get("section") == {"kind": "artifacts", "runs": [], "targets": []}
             and report.get("sections") == [] and report.get("plots") == []
             and not {"current_project", "changes", "radiometry"}.intersection(report)
             and isinstance(report.get("generated"), str)
             and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", report["generated"]),
             "expected a standalone evidence report", "BUNDLE_INVALID")
    return ("\n".join(render_markdown(report)) + "\n").encode("utf-8")


def write_bundle(report, out_dir, dest):
    """Write only the evidence index, the files it names and the two portable reports."""
    dest = Path(dest)
    root = (out_dir / report["evidence"]["index"]).resolve().parent
    files = []
    for artifact in report["artifacts"]:
        name = (out_dir / artifact["path"]).resolve().relative_to(root).as_posix()
        files.append({**artifact, "path": "evidence/" + _safe(name)})
    _distinct([f["path"] for f in files])
    portable = {**report, "artifacts": files, "evidence": {**report["evidence"], "index": files[0]["path"]}}
    markdown = _portable_markdown(portable)
    portable["markdown_sha256"] = wc.sha256_bytes(markdown)
    dest.parent.mkdir(parents=True, exist_ok=True)
    stream = dest.open("xb")
    try:
        with stream, zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("report.md", markdown)
            archive.writestr("report.json", wc.json_text(portable))
            for file in files:
                archive.write(_source(root, file["path"].removeprefix("evidence/")), file["path"])
        return verify_bundle(dest)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def _distinct(names):
    _require(len({name.casefold() for name in names}) == len(names),
             "duplicate or case-colliding file names", "EVIDENCE_PATH")


def _verify(names, open_file):
    from .cases import linked_files

    _distinct(names)
    members = set(names)
    _require({"report.json", "report.md"} <= members, "missing report", "BUNDLE_INVALID")
    with open_file("report.json") as handle:
        raw = handle.read()
        report = json.loads(raw)
    with open_file("report.md") as handle:
        markdown = handle.read()
    _require(wc.sha256_bytes(markdown) == report.get("markdown_sha256"),
             "report.md differs", "EVIDENCE_HASH")
    links = linked_files(markdown.decode("utf-8"))
    for link in links:
        _require(_safe(unquote(link)) in members, f"unresolved link {link!r}", "BUNDLE_INVALID")

    files = report["artifacts"]
    paths = [_safe(f["path"]) for f in files]
    _distinct(paths)
    index = report["evidence"]["index"]
    _require(index in paths and index.startswith("evidence/") and index.count("/") == 1
             and members == {"report.json", "report.md", *paths},
             "bundle members differ from the report", "BUNDLE_INVALID")
    digests = {}
    with open_file(index) as handle:
        data = handle.read()
    for file in files:
        name = file["path"]
        if name == index:
            digest, size = wc.sha256_bytes(data), len(data)
        else:
            with open_file(name) as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
                size = handle.tell()
        _require(digest == file["sha256"] and size == file["bytes"], f"changed artifact {name}", "EVIDENCE_HASH")
        digests[name] = digest
    used = {index: "evidence index"}

    def lookup(name, role):
        used.setdefault("evidence/" + name, f"evidence {role}")
        return digests.get("evidence/" + name)

    expected = {"index": index, **_parse(data, lookup)}
    _require(expected == report["evidence"] and used == {f["path"]: f["role"] for f in files},
             "evidence rows or artifacts differ from the index", "BUNDLE_INVALID")
    # The digest in report.json can belong to a different, internally hashed
    # Markdown page. Rebuild it only after the rows and sources have verified.
    _require(_portable_markdown(report) == markdown, "report.md differs from the verified evidence", "BUNDLE_INVALID")
    return {"status": "COMPLETED", "files": len(members), "links": len(links), "counts": expected["counts"],
            "report_sha256": wc.sha256_bytes(raw)}


def verify_bundle(path, *, sha256=None):
    """Read every ZIP member to EOF (CRC) or check the extracted tree. Never extract or execute any input."""
    path = Path(path).resolve()
    if path.is_dir():
        files = [p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()]
        result = _verify(files, lambda name: _source(path, name).open("rb"))
        digest = result["report_sha256"]
        result["crc"] = None
    else:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        with zipfile.ZipFile(path) as archive:
            names = []
            for info in archive.infolist():
                _require(info.filename == info.orig_filename and not stat.S_ISLNK(info.external_attr >> 16),
                         "ambiguous ZIP entry or symbolic link", "EVIDENCE_PATH")
                names.append(_safe(info.filename))
            result = _verify(names, archive.open)
        result.update(zip_sha256=digest, crc=True)
    _require(sha256 is None or sha256 == digest, "external SHA-256 differs", "EVIDENCE_HASH")
    return result
