"""Run the lens starting-point workflow example end to end and check its key facts.

python scripts/lens_workflow_smoke.py OUT_DIR

Executes the worked example of skills/optical-design/workflows/lens-starting-point/example.md in a new directory
OUT_DIR (an existing path is refused): a brief as a specification and a starting-point search, a comparison, the
inspection of the chosen record (configurations, prescription, evidence, provenance), the native Project hand-off
with its SHA-256, the engine baseline (project check, paraxial, evaluate), an editable working copy with its source
record, `os-optics-kit edit --describe`, one brief target added and assessed by a run, and the reference-layout
record. Uses the os-optics-lens, os-optics and os-optics-kit executables next to this Python, else on PATH; standard
library only. Every command's output is kept in OUT_DIR/steps/ and listed in OUT_DIR/transcript.jsonl.

Prints one compact JSON summary (versions, lens snapshot, record ids, SHA-256, statuses, failed checks).
Exit 0 when every check holds, 1 when one fails, 4 when the request is refused (OUT_DIR exists, an executable is
missing; JSON error on stderr). Results change as the lens collection grows: a failed check names the fact.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

CHOSEN = "retrofocus-35-f1"
REFERENCE = "patent-us20250258361a1-ex03"
COMPARED = (CHOSEN, "pancake-28-f2-trial", "patent-us4018512-ex01", "nikon-fx-nikon-35mm-f1p85-if-nikkor-z-35mm-f1p8-s")
#: the brief: a full-frame mirrorless 35 mm f/2 prime for the visible band
BRIEF = {
    "title": "35 mm f/2 full-frame mirrorless prime, visible",
    "hard": {"first_order.effective_focal_length_mm": "between_inclusive [33, 37] mm",
             "aperture.entrance_pupil_f_number": "lte 2.0 (on-axis, infinite conjugate)",
             "spectrum.sampling_wavelengths_nm": "includes_all [486.1, 587.6, 656.3] nm, tolerance 0.5 nm",
             "image_format.image_circle_diameter_mm": "gte 43.27 mm (36 x 24 mm)"},
    "targets": {"first_order.effective_focal_length_mm": "35 mm, tolerance 2 mm",
                "focus_d": "axial focus (waist_distance_x_mm at the sensor, d line) 0 mm, tolerance 0.05 mm"},
    "preferences": {"first_order.final_powered_vertex_to_sensor_mm": "descending (mirrorless back focus >= 16 mm)"},
}
STARTING_POINT = {
    "mode": "starting_point",
    "filters": {"facets": {"design_type": ["camera_lens"], "image_format": ["full_frame"]}},
    "constraints": [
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
COMPARE_FIELDS = ("first_order.effective_focal_length_mm,aperture.entrance_pupil_f_number,"
                  "first_order.final_powered_vertex_to_sensor_mm,first_order.total_track_mm,"
                  "spectrum.sampling_wavelengths_nm")
EXECUTABLES = ("os-optics-lens", "os-optics", "os-optics-kit")
EXIT_OK, EXIT_FAILED, EXIT_REFUSED = 0, 1, 4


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
        """Run one command in OUT_DIR; its stdout is one JSON document (kept in steps/)."""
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
        try:
            document = json.loads(done.stdout)
        except ValueError:
            document = {}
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


def run_example(out: Path, executables: dict[str, str]) -> tuple[dict, list[dict]]:
    r = Runner(out, executables)
    summary: dict = {"records": {"chosen": CHOSEN, "reference": REFERENCE, "compared": list(COMPARED)}}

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

    # 1. the brief against the collection: facets, fields, specification search
    _write_json(out / "brief.json", BRIEF)
    facets = r.run("facets", ["os-optics-lens", "facets", "--facet", "design_type", "--facet", "image_format",
                              "--facet", "band"])
    r.check(facets.get("ok"), "facets ok")
    circle = r.run("fields-image-circle", ["os-optics-lens", "fields", "--filter", "design_type=camera_lens",
                                           "--fact", "image_format.image_circle_diameter_mm"])
    summary["image_circle_records"] = circle.get("result", {}).get("records")
    spec = r.run("search-specification", [
        "os-optics-lens", "search", "--mode", "specification", "--filter", "design_type=camera_lens",
        "--filter", "image_format=full_frame",
        "--where", "first_order.effective_focal_length_mm between_inclusive [33,37]",
        "--where", "aperture.entrance_pupil_f_number lte 2.0",
        "--where", "image_format.image_circle_diameter_mm gte 43.27", "--limit", "5"])
    total = spec.get("result", {}).get("total", {})
    summary["specification"] = {k: total.get(k) for k in ("evaluated", "MATCH", "UNCONFIRMED", "DOES_NOT_MATCH")}
    r.check(spec.get("ok") and total.get("evaluated"), "specification search evaluated records")

    # 2. starting points, comparison
    _write_json(out / "brief-start.json", STARTING_POINT)
    start = r.run("search-starting-point", ["os-optics-lens", "search", "--request", "brief-start.json"])
    listed = _candidate_ids(start)
    chosen_row = next((c for c in start.get("result", {}).get("candidates", []) if c.get("record_id") == CHOSEN), {})
    summary["starting_point"] = {"listed": listed, "chosen_position": chosen_row.get("rank", {}).get("position"),
                                 "chosen_outcome": chosen_row.get("outcome")}
    r.check(CHOSEN in listed, "chosen record listed by the starting-point search", listed=listed)
    compare = r.run("compare", ["os-optics-lens", "compare", *COMPARED, "--fields", COMPARE_FIELDS])
    rows = compare.get("result", {}).get("rows", [])
    summary["compare"] = {row.get("fact"): {"comparable": row.get("comparable"), "missing": row.get("missing", [])}
                          for row in rows}
    r.check(len(rows) == 5, "compare returns one row per field", rows=len(rows))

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
    r.check(source.get("source") and source.get("license"), "provenance: source and license")
    summary["chosen"] = {"revision": record.get("result", {}).get("revision"), "configurations": len(configurations),
                         "optical_models": len(models),
                         "evidence_refs": len(evidence.get("result", {}).get("evidence", {}).get("refs", [])),
                         "provenance_source": source.get("source")}

    # 4. native Project hand-off and its SHA-256
    project_file = f"{CHOSEN}.project.json"
    handoff = r.run("project", ["os-optics-lens", "project", CHOSEN, "--out", project_file])
    written = handoff.get("result", {}).get("written_sha256")
    on_disk = _sha256(out / project_file) if (out / project_file).is_file() else None
    summary["sha256"] = {"record": native.get("sha256"), "written": written, "file": on_disk}
    r.check(native.get("sha256") and native.get("sha256") == written == on_disk, "project SHA-256 equals the record's")

    # 5. engine baseline
    check = r.run("project-check", ["os-optics", "project", "check", project_file])
    r.check(check.get("status") == "ACCEPTED", "project check ACCEPTED", status=check.get("status"))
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
    r.check(evaluate.get("execution", {}).get("outcome") == "COMPLETED", "evaluate COMPLETED")
    r.check(requirements.get("declared") is False, "the retrieved Project declares no target")
    summary["baseline"] = {"check": check.get("status"), "catalog_version": check.get("catalog_version"),
                           "paraxial_efl_mm": system.get("efl_mm"), "wavelength_nm": primary,
                           "evaluate_execution": evaluate.get("execution", {}).get("outcome"),
                           "targets_declared": requirements.get("declared")}

    # 6. editable working copy with its source record
    shutil.copyfile(out / project_file, out / "work.json")
    _write_json(out / "work.source.json", {
        "record_id": CHOSEN, "revision": record.get("result", {}).get("revision"),
        "native_project_sha256": native.get("sha256"), "lens_snapshot": snapshot.get("id"),
        "lens_version": versions["os-optics-lens"], "provenance": source, "brief": "brief.json"})
    describe = r.run("edit-describe", ["os-optics-kit", "edit", "work.json", "--describe"])
    ids = [o.get("id") for o in describe.get("objects", [])]
    r.check(describe.get("status") == "DESCRIBED" and lens_ids and set(lens_ids) <= set(ids),
            "edit --describe lists the lens IDs", ids=ids)
    observations = [o.get("observation_id") for o in project.get("observations", [])]
    target = {"target_id": "focus_d", "metric": "waist_distance_x_mm",
              "observation_id": observations[0] if observations else None,
              "source_id": sources[0]["instance_id"] if sources else None, "wavelength_nm": primary,
              "target_value": 0.0, "tolerance_abs": 0.05, "unit": "mm", "parameters": []}
    _write_json(out / "targets.json", [{"op": "add_target", "target": target}])
    edited = r.run("edit-target-run", ["os-optics-kit", "edit", "work.json", "--edits", "targets.json",
                                       "--out", "work-targets.json", "--run", "run-targets"], ok_exits=(0, 1, 2, 3))
    run = edited.get("run", {})
    assessed = {t.get("id"): t.get("assessment") for t in run.get("targets", [])}
    r.check(assessed.get("focus_d") in ("MET", "UNMET"), "the brief target was assessed by a run", assessed=assessed)
    summary["targets"] = {"ids": ids, "assessed": assessed, "requirement_outcome": run.get("outcome"),
                          "value_mm": next((t.get("value") for t in run.get("targets", [])), None)}

    # 7. reference layout
    reference = r.run("reference-prescription", ["os-optics-lens", "inspect", REFERENCE, "--prescription", "summary"])
    members = [m for m in reference.get("result", {}).get("prescription", {}).get("optical_models", [])
               if m.get("kind") == "COMPOUND"]
    ref_source = r.run("reference-provenance", ["os-optics-lens", "inspect", REFERENCE, "--provenance"])
    publication = ref_source.get("result", {}).get("provenance", {}).get("original_publication", {})
    r.check(members and publication.get("id"), "reference: members and publication")
    summary["reference"] = {"revision": reference.get("result", {}).get("revision"),
                            "members": [m.get("member_id") for m in members[0].get("members", [])] if members else [],
                            "publication": publication.get("id")}
    r.transcript.close()
    summary["commands"] = r.count
    return summary, r.failures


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
    summary, failures = run_example(args.out.resolve(), executables)
    document = {"status": "FAILED" if failures else "OK", **summary, "failures": failures,
                "seconds": round(time.monotonic() - start, 1), "out": os.fspath(args.out)}
    print(json.dumps(document, separators=(",", ":")))
    return EXIT_FAILED if failures else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
