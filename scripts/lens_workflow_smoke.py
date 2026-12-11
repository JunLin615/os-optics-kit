"""Run the lens starting-point workflow example end to end and check its facts.

python scripts/lens_workflow_smoke.py OUT_DIR

Executes the worked example of skills/optical-design/workflows/lens-starting-point/example.md in a new directory
OUT_DIR (an existing path is refused): a brief as a specification and a starting-point search, a comparison, the
inspection of the chosen record (configurations, prescription, evidence, provenance), the native Project hand-off
with its SHA-256, the engine baseline (project check, paraxial, evaluate), the field-points refusal, an editable
working copy with its source record, `os-optics-kit edit --describe`, one brief target added and assessed by a run,
and the reference-layout record with its facts. Uses the os-optics-lens, os-optics and os-optics-kit executables next
to this Python, else on PATH, and the license metadata of the os-optics-lens distribution installed with this Python
(its `License-Expression` and the PEP 639 license file `licenses/attributions.json`); standard library only.
Every command's output is kept in OUT_DIR/steps/ and listed in OUT_DIR/transcript.jsonl.

Two kinds of quoted facts:

- STABLE: facts of fixed record revisions (the chosen record's revision 1 and its native Project bytes, the
  reference's revision 2) and what the engine and kit compute from those bytes. A different value fails the run.
- VOLATILE: facts that depend on the whole collection (snapshot, search totals, the chosen record's rank and outcome,
  the listed candidates, the compared rows). A different value is reported in `drift`; it does not fail the run.

Prints one compact JSON summary (versions, lens snapshot, record ids, SHA-256, statuses, `failures`, `drift`).
Exit 0 when every command and STABLE fact holds (drift allowed), 1 when one fails, 4 when the request is refused
(OUT_DIR exists, an executable is missing; JSON error on stderr).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

#: neutral record ids of os-optics-lens main (its records carry no source-encoded ids or aliases)
CHOSEN = "lens-42d6d39d6c43"  # 35 mm f/1 full-frame retrofocus lens
CHOSEN_SHA256 = "f8aac8295255fba6a150247ef5260e8b8372631fda1c5cb3c9fbc77efda4150c"
REFERENCE = "lens-713cf6863c44"  # 35.06 mm f/1.24 full-frame wide angle (US20250258361A1, Numerical Example 3)
REFERENCE_SHA256 = "9aaa4eec99cd194c9bda06613274777e527ae1581a5dbec47f4bb743bb5e9c2e"
COMPARED = (CHOSEN, "lens-a121a83626ae", "lens-6748f12b47ea", "lens-fe4a8c8dea8c")
#: the PEP 639 license file of the os-optics-lens distribution that names each record's attribution and notices
ATTRIBUTIONS = "licenses/attributions.json"
#: the brief: a full-frame mirrorless 35 mm f/2 prime for the visible band
BRIEF = {
    "title": "35 mm f/2 full-frame mirrorless prime, visible",
    "hard": {"first_order.effective_focal_length_mm": "between_inclusive [33, 37] mm",
             "aperture.entrance_pupil_f_number": "lte 2.0 (on-axis, infinite conjugate)",
             "spectrum.sampling_wavelengths_nm": "includes_all [486.1, 587.6, 656.3] nm, tolerance 0.5 nm",
             "image_format.image_circle_diameter_mm": "gte 43.27 mm (36 x 24 mm), checked after retrieval"},
    "targets": {"first_order.effective_focal_length_mm": "35 mm, tolerance 2 mm",
                "focus_d": "axial focus (waist_distance_x_mm at the sensor, d line) 0 mm, tolerance 0.05 mm"},
    "preferences": {"first_order.final_powered_vertex_to_sensor_mm": "descending (mirrorless back focus >= 16 mm)"},
}
STARTING_POINT = {
    "mode": "starting_point",
    "filters": {"facets": {"design_type": ["camera_lens"], "image_format": ["full_frame"]}},
    "constraints": [
        {"id": "efl_hard", "fact": "first_order.effective_focal_length_mm", "op": "between_inclusive",
         "value": [33, 37]},
        {"id": "fno", "fact": "aperture.entrance_pupil_f_number", "op": "lte", "value": 2.0},
        {"id": "fdc", "fact": "spectrum.sampling_wavelengths_nm", "op": "includes_all", "value": [486.1, 587.6, 656.3],
         "tolerance": 0.5}],
    "targets": [{"id": "efl", "fact": "first_order.effective_focal_length_mm", "target": 35, "tolerance": 2}],
    "preferences": [{"fact": "first_order.final_powered_vertex_to_sensor_mm", "direction": "descending"}],
    "fields": ["first_order.effective_focal_length_mm", "aperture.entrance_pupil_f_number",
               "first_order.final_powered_vertex_to_sensor_mm", "first_order.total_track_mm",
               "spectrum.sampling_span_nm"],
    "limit": 6,
}
COMPARE_FIELDS = ("first_order.effective_focal_length_mm", "aperture.entrance_pupil_f_number",
                  "first_order.final_powered_vertex_to_sensor_mm", "first_order.total_track_mm",
                  "spectrum.sampling_wavelengths_nm")
REFERENCE_FIELDS = COMPARE_FIELDS
EXECUTABLES = ("os-optics-lens", "os-optics", "os-optics-kit")
EXIT_OK, EXIT_FAILED, EXIT_REFUSED = 0, 1, 4


class Near:
    """A number within ``tolerance`` of ``value``."""

    def __init__(self, value: float, tolerance: float):
        self.value, self.tolerance = value, tolerance

    def holds(self, observed) -> bool:
        return isinstance(observed, (int, float)) and not isinstance(observed, bool) \
            and abs(observed - self.value) <= self.tolerance

    def __repr__(self) -> str:
        return f"{self.value} +/- {self.tolerance}"


class AtMost:
    """A number whose magnitude is at most ``limit``."""

    def __init__(self, limit: float):
        self.limit = limit

    def holds(self, observed) -> bool:
        return isinstance(observed, (int, float)) and not isinstance(observed, bool) and abs(observed) <= self.limit

    def __repr__(self) -> str:
        return f"|value| <= {self.limit}"


#: facts of fixed record revisions and of what the engine and kit compute from their bytes: a change fails the run
STABLE = {
    "starting_point.chosen_listed": True,
    "chosen.revision": 1,
    "chosen.native_project_sha256": CHOSEN_SHA256,
    "chosen.written_sha256": CHOSEN_SHA256,
    "chosen.file_sha256": CHOSEN_SHA256,
    "chosen.configurations": [None],
    "chosen.provenance_type": "self_built",
    "chosen.provenance_reference": "OpenSci",
    "chosen.license_notices": ["LICENSE"],
    "lens.license_expression": "MIT",
    "baseline.project_check": "ACCEPTED",
    "baseline.paraxial_efl_mm": Near(35.0027, 1e-3),
    "baseline.evaluate_execution": "COMPLETED",
    "baseline.targets_declared": False,
    "baseline.field_points_error": "STOP_AMBIGUOUS",
    "edit.describe_ids": ["Objective", "AxialSource", "Sensor"],
    "targets.focus_d": "MET",
    "targets.focus_d_value_mm": AtMost(0.05),
    "reference.revision": 2,
    "reference.publication": "US20250258361A1",
    "reference.original_reference": {"type": "patent", "reference": "US20250258361A1",
                                     "locator": "Numerical Example 3"},
    "reference.native_project_sha256": REFERENCE_SHA256,
    "reference.members": ["L1", "L2", "L3", "L4", "L5", "STOP", "L6", "L7", "L8", "L9", "L10", "L11", "L12"],
    "reference.effective_focal_length_mm": Near(35.0635, 1e-3),
    "reference.entrance_pupil_f_number": Near(1.3034, 1e-3),
    "reference.final_powered_vertex_to_sensor_mm": Near(17.7164, 1e-3),
    "reference.vertex_to_sensor_includes_cover_glass": False,
    "reference.total_track_mm": Near(125.7864, 1e-3),
    "reference.sampling_wavelengths_nm": [587.72],
}
#: facts that depend on the whole collection (snapshot 5bbbd918fdb9d13b): a change is reported as drift only
VOLATILE = {
    "lens_snapshot.id": "5bbbd918fdb9d13b",
    "lens_snapshot.records": 2803,
    "image_circle_records": 2,
    "specification.total": {"evaluated": 944, "MATCH": 0, "UNCONFIRMED": 29, "DOES_NOT_MATCH": 915},
    "starting_point.total": {"evaluated": 944, "MATCH": 5, "UNCONFIRMED": 3, "DOES_NOT_MATCH": 0,
                             "hard_shortfall": 936},
    "starting_point.listed": [CHOSEN, "lens-6748f12b47ea", "lens-0b7386b81511", "lens-fe4a8c8dea8c",
                              "lens-2e4e1d1cfd18", "lens-a121a83626ae"],
    "starting_point.chosen_position": 1,
    "starting_point.chosen_outcome": "MATCH",
    "compare.first_order.effective_focal_length_mm": {
        "comparable": False, "missing": [], "values": [35.0, 35.0, 35.0, 35.41]},
    "compare.aperture.entrance_pupil_f_number": {
        "comparable": False, "missing": [], "values": [0.96, 1.95, 1.4, 1.85]},
    "compare.first_order.final_powered_vertex_to_sensor_mm": {
        "comparable": False, "missing": [1], "values": [18.77, None, 37.27, 19.57]},
    "compare.first_order.total_track_mm": {
        "comparable": True, "missing": [1], "values": [144.34, None, 103.67, 102.53]},
    "compare.spectrum.sampling_wavelengths_nm": {
        "comparable": True, "missing": [1],
        "values": [[486.27, 587.72, 656.45], None, [486.13, 587.56, 656.27], [486.13, 587.56, 656.27]]},
}


def _holds(expected, observed) -> bool:
    if isinstance(expected, (Near, AtMost)):
        return expected.holds(observed)
    return expected == observed and type(expected) is type(observed)


def _shown(value):
    return repr(value) if isinstance(value, (Near, AtMost)) else value


def assess(observed: dict) -> tuple[list[dict], list[dict]]:
    """``(failures, drift)``: STABLE facts that differ (a missing fact differs) and VOLATILE facts that differ."""
    failures = [{"check": f"stable fact {name}", "fact": name, "expected": _shown(expected),
                 "observed": observed.get(name)}
                for name, expected in STABLE.items() if not _holds(expected, observed.get(name))]
    drift = [{"fact": name, "expected": expected, "observed": observed.get(name)}
             for name, expected in VOLATILE.items() if not _holds(expected, observed.get(name))]
    return failures, drift


def rounded(value, digits: int = 2):
    """``value`` with every float rounded (compared rows are quoted to two decimals)."""
    if isinstance(value, float):
        return round(value, digits)
    if isinstance(value, list):
        return [rounded(item, digits) for item in value]
    return value


class Refused(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.details = code, details


def find_executable(name: str) -> str:
    """``name`` next to this Python (a virtual environment's scripts), else on PATH."""
    folder = Path(sys.executable).parent
    for candidate in (folder / name, folder / f"{name}.exe"):
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name)
    if found is None:
        raise Refused("EXECUTABLE_MISSING", f"{name} is neither next to {sys.executable} nor on PATH", name=name)
    return found


class Runner:
    def __init__(self, out: Path, executables: dict[str, str]):
        self.out, self.executables, self.count = out, executables, 0
        (out / "steps").mkdir()
        self.transcript = (out / "transcript.jsonl").open("w", encoding="utf-8", newline="\n")
        self.failures: list[dict] = []

    def run(self, step: str, argv: list[str], ok_exits=(0,)) -> dict:
        """Run one command in OUT_DIR; its stdout (else, on a refusal, its stderr) is one JSON document."""
        self.count += 1
        command = [self.executables[argv[0]], *argv[1:]]
        start = time.monotonic()
        done = subprocess.run(command, cwd=self.out, capture_output=True, text=True, encoding="utf-8",
                              stdin=subprocess.DEVNULL, check=False)
        seconds = round(time.monotonic() - start, 2)
        name = f"{self.count:02d}-{step}"
        (self.out / "steps" / f"{name}.json").write_text(done.stdout, encoding="utf-8", newline="\n")
        if done.stderr:
            (self.out / "steps" / f"{name}.stderr.txt").write_text(done.stderr, encoding="utf-8", newline="\n")
        self.transcript.write(json.dumps({"step": name, "argv": argv, "exit": done.returncode, "seconds": seconds})
                              + "\n")
        document = {}
        for text in (done.stdout, done.stderr):
            try:
                document = json.loads(text)
                break
            except ValueError:
                continue
        self.check(done.returncode in ok_exits, f"{step}: exit", exit=done.returncode, stderr=done.stderr[-400:])
        return document if isinstance(document, dict) else {"_list": document}

    def check(self, condition, name, **detail):
        if not condition:
            self.failures.append({"check": name, **detail})
        return bool(condition)


def _write_json(path: Path, document) -> None:
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8", newline="\n")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _candidate_ids(document: dict) -> list[str]:
    return [c.get("record_id") for c in document.get("result", {}).get("candidates", [])]


def lens_license(record_id: str) -> dict:
    """The os-optics-lens distribution's license metadata for ``record_id``: ``{expression, notices, attribution,
    redistribution}`` (``None`` for what the installed distribution does not state)."""
    try:
        distribution = importlib.metadata.distribution("os-optics-lens")
    except importlib.metadata.PackageNotFoundError:
        return {"expression": None, "notices": None, "attribution": None, "redistribution": None}
    entry = {}
    if ATTRIBUTIONS in (distribution.metadata.get_all("License-File") or []):
        try:
            attributions = json.loads(distribution.read_text(f"licenses/{ATTRIBUTIONS}") or "{}")
        except ValueError:
            attributions = {}
        found = attributions.get(record_id) if isinstance(attributions, dict) else None
        entry = found if isinstance(found, dict) else {}
    return {"expression": distribution.metadata.get("License-Expression"), "notices": entry.get("notice_paths"),
            "attribution": entry.get("attribution"), "redistribution": entry.get("redistribution")}


def _field_value(document: dict, fact: str):
    """``(value, conditions)`` of one fact of ``inspect --fields``; ``(None, {})`` when the record lacks it."""
    field = document.get("result", {}).get("fields", {}).get(fact) or {}
    value = field.get("value")
    if isinstance(value, dict):
        value = value.get("value")
    return value, field.get("conditions") or {}


def run_example(out: Path, executables: dict[str, str]) -> tuple[dict, list[dict], list[dict]]:
    r = Runner(out, executables)
    summary: dict = {"records": {"chosen": CHOSEN, "reference": REFERENCE, "compared": list(COMPARED)}}
    observed: dict = {}

    # 0. versions and the lens snapshot
    info = r.run("lens-info", ["os-optics-lens", "info"])
    versions = {"os-optics-lens": info.get("result", {}).get("package", {}).get("version")}
    for name in ("os-optics", "os-optics-kit"):
        done = subprocess.run([executables[name], "--version"], capture_output=True, text=True, check=False)
        versions[name] = done.stdout.strip().rsplit(" ", 1)[-1] if done.returncode == 0 else None
    snapshot = info.get("snapshot", {})
    summary["versions"] = versions
    summary["lens_snapshot"] = {"id": snapshot.get("id"), "records": snapshot.get("records"),
                                "index_source": info.get("result", {}).get("index", {}).get("source")}
    r.check(snapshot.get("id"), "lens snapshot id")
    observed["lens_snapshot.id"], observed["lens_snapshot.records"] = snapshot.get("id"), snapshot.get("records")

    # 1. the brief against the collection: facets, fields, specification search
    _write_json(out / "brief.json", BRIEF)
    facets = r.run("facets", ["os-optics-lens", "facets", "--facet", "design_type", "--facet", "image_format",
                              "--facet", "band"])
    r.check(facets.get("ok"), "facets ok")
    circle = r.run("fields-image-circle", ["os-optics-lens", "fields", "--filter", "design_type=camera_lens",
                                           "--fact", "image_format.image_circle_diameter_mm"])
    summary["image_circle_records"] = observed["image_circle_records"] = circle.get("result", {}).get("records")
    spec = r.run("search-specification", [
        "os-optics-lens", "search", "--mode", "specification", "--filter", "design_type=camera_lens",
        "--filter", "image_format=full_frame",
        "--where", "first_order.effective_focal_length_mm between_inclusive [33,37]",
        "--where", "aperture.entrance_pupil_f_number lte 2.0",
        "--where", "image_format.image_circle_diameter_mm gte 43.27", "--limit", "5"])
    total = spec.get("result", {}).get("total", {})
    summary["specification"] = {k: total.get(k) for k in VOLATILE["specification.total"]}
    observed["specification.total"] = summary["specification"]
    r.check(spec.get("ok") and total.get("evaluated"), "specification search evaluated records")

    # 2. starting points, comparison
    _write_json(out / "brief-start.json", STARTING_POINT)
    start = r.run("search-starting-point", ["os-optics-lens", "search", "--request", "brief-start.json"])
    listed = _candidate_ids(start)
    total = start.get("result", {}).get("total", {})
    start_total = {k: (total.get("excluded", {}).get(k) if k == "hard_shortfall" else total.get(k))
                   for k in VOLATILE["starting_point.total"]}
    chosen_row = next((c for c in start.get("result", {}).get("candidates", []) if c.get("record_id") == CHOSEN), {})
    summary["starting_point"] = {"total": start_total, "listed": listed,
                                 "chosen_position": chosen_row.get("rank", {}).get("position"),
                                 "chosen_outcome": chosen_row.get("outcome")}
    observed.update({"starting_point.total": start_total, "starting_point.listed": listed,
                     "starting_point.chosen_listed": CHOSEN in listed,
                     "starting_point.chosen_position": summary["starting_point"]["chosen_position"],
                     "starting_point.chosen_outcome": summary["starting_point"]["chosen_outcome"]})
    compare = r.run("compare", ["os-optics-lens", "compare", *COMPARED, "--fields", ",".join(COMPARE_FIELDS)])
    rows = compare.get("result", {}).get("rows", [])
    summary["compare"] = {}
    for row in rows:
        values = [cell.get("value") if isinstance(cell, dict) else cell for cell in row.get("values", [])]
        summary["compare"][row.get("fact")] = {"comparable": row.get("comparable"), "missing": row.get("missing", []),
                                               "values": rounded(values)}
        observed[f"compare.{row.get('fact')}"] = summary["compare"][row.get("fact")]
    r.check(len(rows) == len(COMPARE_FIELDS), "compare returns one row per field", rows=len(rows))

    # 3. inspect the chosen record
    record = r.run("inspect", ["os-optics-lens", "inspect", CHOSEN])
    native = record.get("result", {}).get("native_project", {})
    configurations = record.get("result", {}).get("configurations", [])
    r.check(native.get("sha256") and configurations, "inspect: native_project and configurations")
    structure = r.run("inspect-prescription", ["os-optics-lens", "inspect", CHOSEN, "--prescription", "summary"])
    models = structure.get("result", {}).get("prescription", {}).get("optical_models", [])
    evidence = r.run("inspect-evidence", ["os-optics-lens", "inspect", CHOSEN, "--evidence", "all"])
    provenance = r.run("inspect-provenance", ["os-optics-lens", "inspect", CHOSEN, "--provenance"])
    source = provenance.get("result", {}).get("provenance", {})
    r.check(source.get("type") and source.get("reference"), "provenance: type and reference")
    license_ = lens_license(CHOSEN)
    r.check(license_["notices"], "license: the record's notices in the os-optics-lens distribution")
    summary["chosen"] = {"revision": record.get("result", {}).get("revision"), "configurations": len(configurations),
                         "optical_models": len(models),
                         "evidence_refs": len(evidence.get("result", {}).get("evidence", {}).get("refs", [])),
                         "provenance": {key: source.get(key) for key in ("type", "reference", "locator")},
                         "license": license_}
    observed.update({
        "chosen.revision": summary["chosen"]["revision"], "chosen.native_project_sha256": native.get("sha256"),
        "chosen.configurations": [c.get("configuration_id") if isinstance(c, dict) else c for c in configurations],
        "chosen.provenance_type": source.get("type"), "chosen.provenance_reference": source.get("reference"),
        "chosen.license_notices": license_["notices"], "lens.license_expression": license_["expression"]})

    # 4. native Project hand-off and its SHA-256
    project_file = f"{CHOSEN}.project.json"
    handoff = r.run("project", ["os-optics-lens", "project", CHOSEN, "--out", project_file])
    written = handoff.get("result", {}).get("written_sha256")
    on_disk = _sha256(out / project_file) if (out / project_file).is_file() else None
    summary["sha256"] = {"record": native.get("sha256"), "written": written, "file": on_disk}
    observed.update({"chosen.written_sha256": written, "chosen.file_sha256": on_disk})

    # 5. engine baseline
    check = r.run("project-check", ["os-optics", "project", "check", project_file])
    project = json.loads((out / project_file).read_text(encoding="utf-8")) if on_disk else {}
    lens_ids = [c["instance_id"] for c in project.get("components", []) if c.get("optical_role") == "lens"]
    sources = [c for c in project.get("components", []) if c.get("optical_role") == "source"]
    lines = sources[0].get("source_model", {}).get("spectral_lines", []) if sources else []
    primary = max(lines, key=lambda line: line.get("power_w", 0)).get("wavelength_nm") if lines else None
    paraxial = r.run("paraxial", ["os-optics", "project", "paraxial", project_file, "--components", *lens_ids,
                                  "--wavelength-nm", repr(primary)])
    system = paraxial.get("system", {})
    evaluate = r.run("evaluate", ["os-optics", "project", "evaluate", project_file])
    requirements = evaluate.get("requirements", {})
    observations = [o.get("observation_id") for o in project.get("observations", [])]
    plane = observations[0] if observations else "Sensor"
    refused = r.run("field-points", ["os-optics-kit", "field-points", project_file, "--plane", plane,
                                     "--out", "field-points", "--angles-deg", "0,10"], ok_exits=(4,))
    summary["baseline"] = {"check": check.get("status"), "catalog_version": check.get("catalog_version"),
                           "paraxial_efl_mm": system.get("efl_mm"), "wavelength_nm": primary,
                           "evaluate_execution": evaluate.get("execution", {}).get("outcome"),
                           "targets_declared": requirements.get("declared"),
                           "field_points_error": refused.get("error", {}).get("code")}
    observed.update({"baseline.project_check": check.get("status"),
                     "baseline.paraxial_efl_mm": system.get("efl_mm"),
                     "baseline.evaluate_execution": summary["baseline"]["evaluate_execution"],
                     "baseline.targets_declared": requirements.get("declared"),
                     "baseline.field_points_error": summary["baseline"]["field_points_error"]})

    # 6. editable working copy with its source record (without the hand-off file the edit steps fail by name)
    if r.check(on_disk, "project: the hand-off file exists", path=project_file):
        shutil.copyfile(out / project_file, out / "work.json")
    _write_json(out / "work.source.json", {
        "record_id": CHOSEN, "revision": record.get("result", {}).get("revision"),
        "native_project_sha256": native.get("sha256"), "lens_snapshot": snapshot.get("id"),
        "lens_version": versions["os-optics-lens"], "provenance": source, "license": license_,
        "brief": "brief.json"})
    describe = r.run("edit-describe", ["os-optics-kit", "edit", "work.json", "--describe"])
    ids = [o.get("id") for o in describe.get("objects", [])]
    r.check(describe.get("status") == "DESCRIBED", "edit --describe DESCRIBED", status=describe.get("status"))
    target = {"target_id": "focus_d", "metric": "waist_distance_x_mm",
              "observation_id": observations[0] if observations else None,
              "source_id": sources[0]["instance_id"] if sources else None, "wavelength_nm": primary,
              "target_value": 0.0, "tolerance_abs": 0.05, "unit": "mm", "parameters": []}
    _write_json(out / "targets.json", [{"op": "add_target", "target": target}])
    edited = r.run("edit-target-run", ["os-optics-kit", "edit", "work.json", "--edits", "targets.json",
                                       "--out", "work-targets.json", "--run", "run-targets"], ok_exits=(0, 1, 2, 3))
    run = edited.get("run", {})
    assessed = {t.get("id"): t.get("assessment") for t in run.get("targets", [])}
    value = next((t.get("value") for t in run.get("targets", []) if t.get("id") == "focus_d"), None)
    summary["targets"] = {"ids": ids, "assessed": assessed, "requirement_outcome": run.get("outcome"),
                          "value_mm": value}
    observed.update({"edit.describe_ids": ids, "targets.focus_d": assessed.get("focus_d"),
                     "targets.focus_d_value_mm": value})

    # 7. reference layout: structure, provenance and the facts the filled record quotes
    reference = r.run("reference-prescription", ["os-optics-lens", "inspect", REFERENCE, "--prescription", "summary"])
    members = [m for m in reference.get("result", {}).get("prescription", {}).get("optical_models", [])
               if m.get("kind") == "COMPOUND"]
    ref_source = r.run("reference-provenance", ["os-optics-lens", "inspect", REFERENCE, "--provenance"])
    publication = ref_source.get("result", {}).get("provenance", {})
    ref_facts = r.run("reference-fields", ["os-optics-lens", "inspect", REFERENCE, "--fields",
                                           ",".join(REFERENCE_FIELDS)])
    facts = {fact: _field_value(ref_facts, fact) for fact in REFERENCE_FIELDS}
    summary["reference"] = {"revision": reference.get("result", {}).get("revision"),
                            "native_project_sha256": ref_facts.get("result", {}).get("native_project", {}).get(
                                "sha256"),
                            "members": [m.get("member_id") for m in members[0].get("members", [])] if members else [],
                            "publication": publication.get("reference"),
                            "original_reference": reference.get("result", {}).get("original_reference"),
                            "facts": {fact: value for fact, (value, _) in facts.items()}}
    observed.update({f"reference.{key}": summary["reference"][key]
                     for key in ("revision", "native_project_sha256", "members", "publication", "original_reference")})
    observed.update({f"reference.{fact.split('.', 1)[1]}": value for fact, (value, _) in facts.items()})
    observed["reference.sampling_wavelengths_nm"] = rounded(observed["reference.sampling_wavelengths_nm"])
    observed["reference.vertex_to_sensor_includes_cover_glass"] = \
        facts["first_order.final_powered_vertex_to_sensor_mm"][1].get("includes_cover_glass")
    r.transcript.close()
    summary["commands"] = r.count
    failures, drift = assess(observed)
    return summary, r.failures + failures, drift


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="lens_workflow_smoke.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("out", type=Path, help="a new output directory (refused when it exists)")
    args = parser.parse_args(argv)
    start = time.monotonic()
    try:
        if args.out.exists():
            raise Refused("OUTPUT_EXISTS", f"{args.out} exists; name a new directory", path=str(args.out))
        executables = {name: find_executable(name) for name in EXECUTABLES}
    except Refused as exc:
        print(json.dumps({"error": {"code": exc.code, "message": str(exc), **exc.details}}), file=sys.stderr)
        return EXIT_REFUSED
    args.out.mkdir(parents=True)
    summary, failures, drift = run_example(args.out.resolve(), executables)
    document = {"status": "FAILED" if failures else "OK", **summary, "failures": failures, "drift": drift,
                "seconds": round(time.monotonic() - start, 1), "out": os.fspath(args.out)}
    print(json.dumps(document, separators=(",", ":")))
    return EXIT_FAILED if failures else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
