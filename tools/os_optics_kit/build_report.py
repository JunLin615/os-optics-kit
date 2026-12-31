"""Assemble a factual report (report.md + report.json) from a sweep study or saved runs, without rerunning.

Usage:
  os-optics-kit report --evidence INDEX.csv [--bundle FILE.zip] [--out DIR]
  os-optics-kit report --verify FILE.zip|EXTRACTED_DIR [--sha256 DIGEST]
  os-optics-kit report [RUN_DIR ...] --radiometry FILE [--radiometry FILE] --disk-radius-mm R
  os-optics-kit report STUDY_DIR [--project CURRENT.json] [--plots PNG_OR_DIR ...] [--changes NEW.changes.json]
                       [--out DIR]
  os-optics-kit report RUN_DIR [RUN_DIR ...] [--project CURRENT.json] [--plots ...] [--changes ...] [--out DIR]

Contents: Engine and catalog identity; inputs (base project file and hash, sweep parameters with units, targets,
constraints and objective, or the compared runs' input differences); the edit's change record (every operation with
before / after values) when --changes is given; target outcomes with units and statuses; outcome counts with their
denominators; best sample or the no-feasible outcome; diagnostics (issue codes, model-scope issues, warnings,
refusal codes); freshness against --project: of every run (a historical PASS is labelled HISTORICAL PASS), or for a
study one record (compare_runs.study_freshness: CURRENT when its base Project or a sample is the current Project, the
Engine's run freshness for such a sample; the best sample is labelled HISTORICAL when the study is); plots as
relative links; and the artifact list with relative paths and sha256. Numbers are copied from the saved files;
nothing is interpreted beyond the computed comparisons. From Python, ``build_report(..., sections=[{"title",
"lines"}], artifacts=[(path, role)])`` adds the caller's own sections (Markdown lines, e.g. an independent reference
comparison) after Diagnostics and lists the caller's files with the other artifacts.

Output (default DIR: STUDY_DIR/report, or ./report for run directories): report.md, report.json. The report links
use paths relative to DIR. Stdout: one JSON document with the paths and counts. Exit 0, 4 on invalid input.
"""

from __future__ import annotations

import argparse
from html import escape
from pathlib import Path
from urllib.parse import quote

from . import report_evidence as evidence_tools
from . import workflow_common as wc
from .compare_runs import compare, study_freshness, study_project

PROG = "os-optics-kit report"
MAX_SAMPLE_ROWS = 40


def _is_study(path):
    return (Path(path) / "summary.json").is_file() and (Path(path) / "study.json").is_file()


def _artifact(path, out_dir, role):
    path = Path(path)
    return {"role": role, "path": wc.relative(path, out_dir), "sha256": wc.sha256_file(path),
            "bytes": path.stat().st_size}


def _plot_files(plots):
    files = []
    for item in plots or []:
        item = Path(item)
        wc.refuse_unreadable(item)  # a closed plot is READ_DENIED, not a missing one
        if item.is_dir():
            files.extend(sorted(p for p in item.iterdir() if p.suffix in (".png", ".svg")))
        elif item.is_file():
            files.append(item)
            svg = item.with_suffix(".svg")
            if item.suffix == ".png" and svg.is_file() and svg not in files:
                files.append(svg)
        else:
            raise wc.WorkflowError("PLOT_NOT_FOUND", f"{item} does not exist", path=item.as_posix())
    return files


def _fmt(value):
    if isinstance(value, float):
        return f"{value:.9g}"
    if value is None:
        return "-"
    return str(value)


def _table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(" --- " for _ in header) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(_fmt(v).replace("|", "/") for v in row) + " |")
    return lines


def _check_study(study, summary):
    """Check the saved population before emitting any fractions or naming a best sample."""
    from .study.aggregate import counts, target_units

    rows = summary["rows"]
    calculated = counts(rows)
    saved = summary["counts"]
    if (any(saved.get(key) != calculated[key] for key in ("requested", "by_outcome", "by_execution"))
            or any(saved.get(key, {}).get(part) != calculated[key][part]
                   for key in ("pass_fraction", "pass_fraction_among_evaluable")
                   for part in ("numerator", "denominator", "value"))):
        raise wc.WorkflowError("STUDY_COUNTS", "summary counts or denominators differ from the sample rows")
    by_id = {row["sample_id"]: row for row in rows}
    base = (study.get("base_project") or {}).get("project_hash")
    identity = summary.get("identity") or {}
    if len(by_id) != len(rows) or identity.get("base_project_hash", base) != base:
        raise wc.WorkflowError("STUDY_IDENTITY", "duplicate sample or different base Project in summary")
    if identity.get("engine") != study.get("engine"):
        raise wc.WorkflowError("STUDY_IDENTITY", "summary and study name different Engines")
    if summary.get("targets", {}) != target_units(rows):
        raise wc.WorkflowError("STUDY_IDENTITY", "summary target units differ from the sample rows")
    if summary.get("feasible") is not None and summary["feasible"] != sum(r.get("feasible") is True for r in rows):
        raise wc.WorkflowError("STUDY_COUNTS", "feasible count differs from the sample rows")
    best = summary.get("best")
    if best:
        chosen = by_id.get(best["sample_id"], {})
        objective = best.get("objective") or {}
        params = best.get("parameters") or {}
        if (chosen.get("outcome") != best["outcome"] or chosen.get("feasible") is False
                or any(chosen.get(f"param:{k}") != p["value"] or chosen.get(f"param:{k}:unit") != p["unit"]
                       for k, p in params.items())
                or (objective and chosen.get(objective["column"]) != objective.get("value"))):
            raise wc.WorkflowError("STUDY_IDENTITY", "best sample differs from the saved feasible row")


def study_section(study_dir, out_dir, project=None):
    from .study.report_records import checked_records

    study_dir = Path(study_dir)
    study = wc.read_json(study_dir / "study.json")
    summary = wc.read_json(study_dir / "summary.json")
    _check_study(study, summary)
    normalized = study.get("normalized") or {}
    artifacts = [_artifact(study_dir / name, out_dir, role) for name, role in (
        ("study.json", "study"), ("summary.json", "summary"), ("table.csv", "table"))]
    samples = []
    for row, record, verification, binding in checked_records(study_dir, study, summary):
        sample_dir = study_dir / "samples" / row["sample_id"]
        entry = {"sample_id": row["sample_id"], "outcome": row["outcome"], "status": row["status"],
                 "state": record.get("state"), "verification": verification,
                 "parameters": record.get("parameters"), "targets": record.get("targets", []),
                 "execution": record.get("execution"), "requirements": record.get("requirements"),
                 "model_scope_issues": record.get("model_scope_issues", []),
                 "out_of_model_issues": record.get("out_of_model_issues", []), "warnings": record.get("warnings", []),
                 "error": record.get("error"), "identity": record.get("identity"),
                 "run_dir": None if row.get("run_dir") is None else wc.relative(study_dir / row["run_dir"], out_dir)}
        if binding:
            entry["result_binding"] = binding
        if record.get("project_file_sha256"):
            project_item = _artifact(sample_dir / "project.json", out_dir, f"sample project {row['sample_id']}")
            if project_item["sha256"] != record["project_file_sha256"]:
                raise wc.WorkflowError("STUDY_IDENTITY", f"{row['sample_id']}: sample Project changed while reading")
            artifacts.append(project_item)
        if verification != "NOT_RUN":
            artifacts.append(_artifact(sample_dir / "sample.json", out_dir, f"sample record {row['sample_id']}"))
        if entry["run_dir"]:
            artifacts.append(_artifact(sample_dir / "run/manifest.json", out_dir, f"run manifest {row['sample_id']}"))
        samples.append(entry)
    freshness = None
    if project is not None:  # one Project check for the study; the Engine's run freshness for a current sample
        freshness = study_freshness(study, [(s["sample_id"], s["identity"]) for s in samples], project)
        studied = study_project(study, project)
        for entry in samples:
            if entry["sample_id"] in freshness["current_samples"]:
                entry["freshness"] = wc.freshness(studied, study_dir / "samples" / entry["sample_id"] / "run") \
                    if entry["run_dir"] else {"freshness": "HISTORICAL", "reasons": ["RUN_UNVERIFIED"]}
    best = summary["best"]
    if best is not None and freshness is not None and freshness["freshness"] == "HISTORICAL":
        best = {**best, "outcome_label": f"HISTORICAL {best['outcome']}"}
    return {"kind": "study", "study_dir": wc.relative(study_dir, out_dir),
            "base_project": study.get("base_project"),
            "parameters": normalized.get("parameters", study.get("parameters")) or [],
            "selected_targets": normalized.get("targets", summary.get("selected_targets")),
            "constraints": summary["constraints"],
            "objective": summary["objective"], "budget": study.get("budget"), "stop_on": study.get("stop_on"),
            "counts": summary["counts"], "feasible": summary["feasible"], "best": best,
            "no_feasible": summary["no_feasible"], "stopped_by": summary.get("stopped_by"),
            "target_units": summary["targets"], "engine": study["engine"], "catalog": study["catalog"],
            "environment": study.get("environment"), "freshness": freshness, "samples": samples}, artifacts


def runs_section(paths, out_dir, project=None):
    document = compare(paths, project=project)
    artifacts = []
    for run in document["runs"]:
        if run["run_dir"]:
            for name, role in (("manifest.json", "run manifest"), ("project.json", "run project"),
                               ("local_validation.json", "local validation")):
                if (Path(run["run_dir"]) / name).is_file():
                    artifacts.append(_artifact(Path(run["run_dir"]) / name, out_dir, f"{role} {run['label']}"))
            run["run_dir"] = wc.relative(run["run_dir"], out_dir)
    return {"kind": "runs", **{k: v for k, v in document.items() if k not in ("status", "kind")}}, artifacts


def _diagnostics(section):
    issues, scope, warnings, errors = {}, {}, {}, {}
    entries = section["samples"] if section["kind"] == "study" else section["runs"]
    for entry in entries:
        for item in [*(entry.get("model_scope_issues") or []), *(entry.get("out_of_model_issues") or [])]:
            code = item.get("code") if isinstance(item, dict) else item
            scope[code] = scope.get(code, 0) + 1
        for code in entry.get("warnings") or []:
            warnings[code] = warnings.get(code, 0) + 1
        if (entry.get("result_binding") or {}).get("status") == "MISSING":
            warnings["RESULT_BINDING_MISSING"] = warnings.get("RESULT_BINDING_MISSING", 0) + 1
        error = entry.get("error")
        if error:
            for problem in error.get("problems") or [{"code": error.get("code")}]:
                errors[problem.get("code")] = errors.get(problem.get("code"), 0) + 1
        for target in entry.get("targets") or []:
            for code in target.get("issue_codes") or []:
                issues[code] = issues.get(code, 0) + 1
        for codes in (entry.get("target_issue_codes") or {}).values():  # compared runs: {target id: codes}
            for code in codes:
                issues[code] = issues.get(code, 0) + 1
    unverified = [entry.get("sample_id") or entry.get("label") for entry in entries
                  if (entry.get("integrity") or {}).get("checked") and not entry["integrity"].get("consistent")]
    return {"target_issue_codes": issues, "model_scope_issues": scope, "warnings": warnings, "refusals": errors,
            "runs_not_verified": unverified}


def build_report(paths, *, out_dir=None, project=None, plots=None, changes=None, sections=None, artifacts=None,
                 evidence=None, bundle=None, radiometry=None, disk_radius_mm=None):
    """Write report.md and report.json; returns the report document.

    ``sections``: extra report sections ``{"title": str, "lines": [Markdown lines]}`` placed after Diagnostics
    (links in the lines are relative to the report directory). ``artifacts``: extra files ``(path, role)`` listed,
    with sha256, among the report's artifacts. An evidence CSV can stand alone or bind to run/sample labels.
    Only an evidence-only report can be bundled. No run directory is copied."""
    from .study import progress

    paths = [Path(p) for p in paths]
    if not paths and (not (evidence or radiometry) or project or changes):
        raise wc.WorkflowError("BAD_ARGUMENT", "give a study, runs or saved evidence (project/changes need runs)")
    if bool(radiometry) != (disk_radius_mm is not None):
        raise wc.WorkflowError("BAD_ARGUMENT", "--radiometry and --disk-radius-mm go together")
    if bundle and (not evidence or paths or radiometry or plots or sections or artifacts):
        raise wc.WorkflowError("BAD_ARGUMENT", "--bundle takes only --evidence and optional --out")
    if bundle and Path(bundle).exists():
        raise wc.WorkflowError("OUTPUT_EXISTS", f"choose a new bundle path: {bundle}")
    for path in paths:  # a planned study not executed (or in part) names the command to run
        progress.require_results(path)
    study = len(paths) == 1 and _is_study(paths[0])
    if not study and any(_is_study(p) for p in paths):
        raise wc.WorkflowError("BAD_ARGUMENT", "give one study directory, or run directories only")
    out_dir = Path(out_dir) if out_dir else (paths[0] / "report" if study else Path("report"))
    if study and radiometry:
        raise wc.WorkflowError("BAD_ARGUMENT", "--radiometry accepts saved runs or standalone files")
    if paths:
        section, found = study_section(paths[0], out_dir, project) if study else runs_section(paths, out_dir, project)
    else:
        section, found = {"kind": "artifacts", "runs": [], "targets": []}, []
    report = {"kind": "opensci-example.report", "generated": wc.utc_now(),
              "engine": wc.engine_identity() if paths else None, "catalog": wc.catalog_identity() if paths else None,
              "section": section, "diagnostics": _diagnostics(section)}
    if evidence:
        prefix = "sample project " if study else "run project "
        subjects = {a["role"][len(prefix):]: a["sha256"] for a in found if a["role"].startswith(prefix)}
        for label in report["diagnostics"]["runs_not_verified"]:
            subjects.pop(label, None)
        report["evidence"], evidence_files = evidence_tools.collect(
            evidence, out_dir, subjects=subjects if paths else None)
        found.extend(evidence_files)
    if radiometry:
        from .light_report import add_light_diagnostics, light_report

        report["radiometry"] = light_report(radiometry, disk_radius_mm, runs=section["runs"] if paths else None)
        add_light_diagnostics(report["diagnostics"], report["radiometry"])
        found.extend(_artifact(path, out_dir, f"radiometry {i}") for i, path in enumerate(radiometry, 1))
    if project is not None:
        found.append(_artifact(project, out_dir, "current project"))
        report["current_project"] = wc.relative(project, out_dir)
    if changes is not None:
        record = wc.read_json(changes)
        report["changes"] = {"file": wc.relative(changes, out_dir), "base": record.get("base"),
                             "result": record.get("result"), "ops_digest": record.get("ops_digest"),
                             "warnings": record.get("warnings"), "changes": record.get("changes")}
        found.append(_artifact(changes, out_dir, "change record"))
        output = (record.get("output") or {}).get("file")
        if output and Path(output).is_file():
            found.append(_artifact(output, out_dir, "edited project"))
    report["sections"] = [{"title": str(item["title"]), "lines": [str(line) for line in item.get("lines") or []]}
                          for item in sections or []]
    for path, role in artifacts or []:
        if not Path(path).is_file():
            raise wc.WorkflowError("ARTIFACT_NOT_FOUND", f"{path} does not exist", path=Path(path).as_posix())
        found.append(_artifact(path, out_dir, role))
    report["plots"] = [_artifact(p, out_dir, "plot") for p in _plot_files(plots)]
    found.extend(report["plots"])
    report["artifacts"] = found
    text = "\n".join(render_markdown(report)) + "\n"
    if evidence or radiometry:
        outputs = ("report.json", "report.md")
        wc.check_output(out_dir, True, outputs, keep=[out_dir / file["path"] for file in found])
        if bundle and any(Path(bundle).resolve() == (out_dir / name).resolve() for name in outputs):
            raise wc.WorkflowError("OUTPUT_EXISTS", "a report output conflicts with the bundle")
    wc.write_json(out_dir / "report.json", report)
    with open(out_dir / "report.md", "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    if bundle:
        report["bundle"] = {"path": Path(bundle).as_posix(), **evidence_tools.write_bundle(report, out_dir, bundle)}
    report["paths"] = {"markdown": (out_dir / "report.md").as_posix(), "json": (out_dir / "report.json").as_posix()}
    return report


def _target_cells(targets):
    return "; ".join(f"{t['id']} {_fmt(t.get('value'))} {t.get('unit') or ''} {t.get('assessment')} ({t.get('status')}; quantity {t.get('quantity_state') or 'see metric'})".strip()
                     for t in targets) or "-"


def _text(value):
    text = escape(value or "-").replace("[", "&#91;").replace("]", "&#93;").replace("|", "&#124;")
    return text.replace("\n", " ").replace("\r", " ")


def _link(name, label=None):
    return f"[{_text(label or name)}]({quote(name)})"


def _evidence_section(evidence):
    counts = evidence["counts"]
    parent = Path(evidence["index"]).parent
    lines = ["## Evidence", "", f"{_link(evidence['index'])} covers {counts['items']} items, "
             f"{counts['missing']} missing, {counts['sources']} distinct source files. "
             "Assessments are copied from the index. Commands are recorded only.", ""]
    fields = ["id", "subject", "metric", "stage", "grid", "cohort", "scope", "value", "unit", "status",
              "assessment", "access", "command"]
    rows = []
    for item in evidence["items"]:
        sources = " ".join(_link((parent / path).as_posix(), str(i)) for i, path in enumerate(item["sources"], 1))
        cells = [_text(item.get(key)) for key in fields]
        cells[1] = _link((parent / item["project"]).as_posix(), item["subject"])
        rows.append([*cells, sources or "-"])
    return lines + _table([*fields, "sources"], rows) + [""]


def _result_sections(report):
    section = report["section"]
    lines = ["# OpenSci result report", "",
             f"Generated {report['generated']} with os-optics {report['engine']['engine_version']} "
             f"(build {report['engine']['engine_build_id']}); active catalog "
             f"{report['catalog']['catalog_version'] or 'none'}.", ""]
    lines += ["## Inputs", ""]
    if section["kind"] == "study":
        base = section.get("base_project") or {}
        lines.append(f"Study summary: [{section['study_dir']}/summary.json]({section['study_dir']}/summary.json)")
        if base:
            lines.append(f"Base project: {base.get('file') or '-'}, project hash `{base.get('project_hash')}`")
        lines.append("")
        lines += _table(["parameter", "unit", "values"], [
            [p["name"], p.get("unit") or "-", ", ".join(_fmt(v) for v in p.get("values") or []) or "-"]
            for p in section["parameters"]])
        lines += ["", f"Selected targets: {section['selected_targets'] or 'all'}; constraints: "
                      f"{wc.canonical_json(section['constraints'])}; objective: "
                      f"{wc.canonical_json(section['objective'])}; budget: "
                      f"{wc.canonical_json(section['budget'])}.", ""]
    else:
        lines.append(f"Compared runs: {', '.join(r['label'] for r in section['runs'])} (reference "
                     f"{section['reference']}).")
        lines.append("")
        compared = section.get("inputs_compared") or {}
        if section["input_differences"]:
            labels = [r["label"] for r in section["runs"]]
            lines.append(f"Inputs that differ ({len(section['input_differences'])} of {compared.get('fields')} "
                         "compared fields of the runs' project.json files):")
            lines.append("")
            lines += _table(["input", "unit", *labels], [
                [d["input"], d["unit"] or "-", *[wc.canonical_json(d["values"].get(lab)) for lab in labels]]
                for d in section["input_differences"]])
        elif compared.get("project_hashes_equal"):
            lines.append(f"Inputs: the runs' Projects are identical ({compared.get('fields')} fields compared, equal "
                         "project hashes).")
        else:
            hashes = ", ".join(f"{label} `{digest}`"
                               for label, digest in (compared.get("project_hashes") or {}).items())
            lines.append(f"Inputs: the project hashes differ ({hashes}) although no field of the runs' project.json "
                         f"files differs ({compared.get('fields')} fields compared).")
        lines.append("")
    if "changes" in report:
        changes = report["changes"]
        lines += ["## Changes", "",
                  f"Change record [{changes['file']}]({changes['file']}); base project hash "
                  f"`{(changes['base'] or {}).get('project_hash')}` -> `{(changes['result'] or {}).get('project_hash')}`.",
                  ""]
        rows = []
        for change in changes["changes"] or []:
            for obj in change["affected"]:
                for field in obj["fields"]:
                    rows.append([change["op_index"], change["op"], f"{obj['kind']} {obj['id']}", field["path"],
                                 wc.canonical_json(field["before"]), wc.canonical_json(field["after"])])
        lines += _table(["op", "name", "object", "field", "before", "after"], rows) + [""]
        for warning in changes.get("warnings") or []:
            lines.append(f"- {warning['code']}: {warning['message']}")
        lines.append("")
    lines += ["## Outcomes", "", "Outcome shorthand describes selected requirements. Execution completion, quantity evidence, and individual assessments remain separate in the JSON records.", ""]
    if section["kind"] == "study":
        counts = section["counts"]
        lines += _table(["outcome", "samples"], [[k, v] for k, v in counts["by_outcome"].items()])
        pf, pe = counts["pass_fraction"], counts["pass_fraction_among_evaluable"]
        lines += ["", f"PASS fraction: {pf['numerator']}/{pf['denominator']} of all requested samples; among "
                      f"evaluable samples (PASS + FAIL): {pe['numerator']}/{pe['denominator']}.", ""]
        if section["best"]:
            best = section["best"]
            objective = best.get("objective") or {}
            lines.append(f"Best sample: {best['sample_id']} ({best.get('outcome_label', best['outcome'])}), parameters "
                         f"{wc.canonical_json(best['parameters'])}, {objective.get('column')} = "
                         f"{_fmt(objective.get('value'))} {objective.get('unit') or ''} ({objective.get('sense')}).")
        elif section["no_feasible"]:
            lines.append(f"No feasible sample. Failed constraints (samples): "
                         f"{wc.canonical_json(section['no_feasible']['failed_constraints'])}.")
        lines.append(f"Feasible samples: {section['feasible']}.")
        lines.append("")
        lines += ["SAVED_RUN compares the sample with a verified saved run. SESSION_ATTACHMENT checks a separate "
                  "complete run attached to a selective evaluation. RECORD_ONLY checks the saved record against "
                  "the summary. NOT_RUN marks a missing evaluation. No evaluations were rerun.", ""]
        bindings = [sample["result_binding"]["status"] for sample in section["samples"] if "result_binding" in sample]
        if bindings:
            lines += [f"Samples with verified execution-time result bindings: {bindings.count('VERIFIED')}"
                      f"/{len(bindings)}. A missing binding leaves the original measurements unconfirmed by this "
                      "check, even when a saved run verifies.", ""]
        shown = section["samples"][:MAX_SAMPLE_ROWS]
        rows = []
        for s in shown:
            params = ", ".join(f"{k}={_fmt(v['value'])} {v['unit'] or ''}".strip()
                               for k, v in (s["parameters"] or {}).items())
            run = f"[run]({s['run_dir']})" if s["run_dir"] else "-"
            verification = s["verification"]
            if "result_binding" in s:
                verification += f", binding {s['result_binding']['status']}"
            rows.append([s["sample_id"], s.get("outcome_label", s["outcome"]), s.get("state"), params,
                         _target_cells(s["targets"]),
                         (s["error"] or {}).get("code") or "-", verification, run])
        lines += _table(["sample", "outcome", "job state", "parameters", "targets (value unit status)", "error",
                         "verification", "run"], rows)
        if len(section["samples"]) > MAX_SAMPLE_ROWS:
            lines.append(f"\n{len(section['samples']) - MAX_SAMPLE_ROWS} more samples in "
                         f"[table.csv]({section['study_dir']}/table.csv).")
        lines.append("")
    else:
        rows = []
        for t in section["targets"]:
            for label, cell in t["runs"].items():
                rows.append([t["id"], label, _fmt(cell.get("value")) if not cell.get("missing") else "missing",
                             t.get("unit") or "-", cell.get("assessment") or "-", cell.get("quantity_state") or "see metric",
                             _fmt(cell.get("power_lower_bound_W")), _fmt(cell.get("power_upper_bound_W")),
                             cell.get("status") or "-", _fmt(cell.get("delta"))])
        lines += _table(["target", "run", "value", "unit", "assessment", "quantity", "plane power lower bound (W)",
                         "plane power upper bound (W)", "status", f"delta vs {section['reference']}"], rows)
        lines += [""] + _table(["run", "outcome", "status", "model scope issues", "run directory"], [
            [r["label"], r.get("outcome_label", r["outcome"]), r["status"],
             ", ".join([*r["model_scope_issues"], *r.get("out_of_model_issues", [])]) or "-",
             f"[{r['run_dir']}]({r['run_dir']})" if r["run_dir"] else "-"] for r in section["runs"]]) + [""]
    diag = report["diagnostics"]
    lines += ["## Diagnostics", ""]
    for name, title in (("model_scope_issues", "Model-scope issues"), ("target_issue_codes", "Target issue codes"),
                        ("warnings", "Warnings"), ("refusals", "Refusals / not run")):
        values = diag[name]
        lines.append(f"- {title}: " + (", ".join(f"{k} x{v}" for k, v in values.items()) if values else "none"))
    lines.append("- Runs whose files do not match their recorded hashes: "
                 + (", ".join(diag.get("runs_not_verified") or []) or "none"))
    lines.append("")
    return lines


def render_markdown(report):
    section = report["section"]
    if section["kind"] == "artifacts":
        lines = ["# OpenSci result report", "", f"Generated {report['generated']} from supplied files.", ""]
    else:
        lines = _result_sections(report)
    if "evidence" in report:
        lines += _evidence_section(report["evidence"])
    if "radiometry" in report:
        from .light_report import render_light

        lines += render_light(report["radiometry"]) + [""]
    for extra in report.get("sections") or []:
        lines += [f"## {extra['title']}", "", *extra["lines"], ""]
    if report.get("current_project") and section["kind"] == "study":
        record = section["freshness"]
        if record["base_is_current"]:
            basis = "the study's base Project is the current Project"
        elif record["current_samples"]:
            basis = "samples that are the current Project: " + ", ".join(record["current_samples"])
        else:
            basis = "neither the study's base Project nor a sample is the current Project"
        lines += ["## Freshness", "", f"Against [{report['current_project']}]({report['current_project']}): "
                  f"{record['freshness']} ({basis}).", ""]
        checked = [s for s in section["samples"] if s.get("freshness")]
        if checked:
            lines += _table(["sample", "freshness", "reasons", "outcome"], [
                [s["sample_id"], s["freshness"]["freshness"], ", ".join(s["freshness"]["reasons"]) or "-",
                 s["outcome"]] for s in checked])
            lines.append("")
    elif report.get("current_project"):
        lines += ["## Freshness", "", f"Against [{report['current_project']}]({report['current_project']}):", ""]
        entries = section["runs"]
        lines += _table(["run", "freshness", "reasons", "outcome"], [
            [e.get("sample_id") or e.get("label"), e["freshness"]["freshness"],
             ", ".join(e["freshness"]["reasons"]) or "-", e.get("outcome_label", e["outcome"])] for e in entries])
        lines.append("")
    if report["plots"]:
        lines += ["## Plots", ""]
        for plot in report["plots"]:
            if plot["path"].endswith(".png"):
                lines += [f"![{Path(plot['path']).stem}]({plot['path']})", ""]
            else:
                lines += [f"Vector version: [{plot['path']}]({plot['path']})", ""]
    lines += ["## Artifacts", ""]
    lines += _table(["role", "path", "sha256", "bytes"], [
        [a["role"], _link(a["path"]), a["sha256"][:16], a["bytes"]] for a in report["artifacts"]])
    return lines


def main(argv=None):
    def workflow():
        parser = wc.ArgumentParser(prog=PROG, description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
        parser.add_argument("paths", nargs="*", type=Path, help="One study directory, or run directories")
        parser.add_argument("--evidence", type=Path, help="CSV with measured or missing items and source hashes")
        parser.add_argument("--bundle", type=Path, help="New ZIP for standalone evidence and its declared files")
        parser.add_argument("--verify", type=Path, help="Check a ZIP or its extracted directory without rerunning")
        parser.add_argument("--sha256", help="Expected ZIP hash (extracted directory: report.json hash)")
        parser.add_argument("--radiometry", action="append", type=Path, help="Saved radiometry file per run, in order")
        parser.add_argument("--disk-radius-mm", type=float, help="Integration radius in mm for --radiometry")
        parser.add_argument("--project", type=Path, help="Current Project JSON for freshness")
        parser.add_argument("--plots", nargs="*", type=Path, help="Plot files or directories to link")
        parser.add_argument("--changes", type=Path, help="Change record of an edit (os-optics-kit edit)")
        parser.add_argument("--out", type=Path, help="Report directory")
        args = parser.parse_args(argv)
        if args.verify:
            if any(v is not None for k, v in vars(args).items() if k not in ("verify", "sha256", "paths")) or args.paths:
                raise wc.WorkflowError("BAD_ARGUMENT", "--verify takes only an optional --sha256")
            return evidence_tools.verify_bundle(args.verify, sha256=args.sha256)
        if args.sha256 is not None:
            raise wc.WorkflowError("BAD_ARGUMENT", "--sha256 needs --verify")
        report = build_report(args.paths, out_dir=args.out, project=args.project, plots=args.plots,
                              changes=args.changes, evidence=args.evidence, bundle=args.bundle,
                              radiometry=args.radiometry, disk_radius_mm=args.disk_radius_mm)
        section = report["section"]
        return {"status": "COMPLETED", "kind": section["kind"], "paths": report["paths"],
                "counts": section.get("counts"), "best": section.get("best"),
                "no_feasible": section.get("no_feasible"), "diagnostics": report["diagnostics"],
                "artifacts": len(report["artifacts"]), "plots": len(report["plots"]),
                **({"evidence": report["evidence"]["counts"]} if "evidence" in report else {}),
                **({"bundle": report["bundle"]} if "bundle" in report else {})}

    return wc.emit(lambda: wc.refuse_denied_output(workflow))


if __name__ == "__main__":
    raise SystemExit(main())
