"""Bounded J1 reproducer and file exchange. Legacy Engine diagnostics never fill a common-plane gate."""
from __future__ import annotations

import argparse
from copy import deepcopy
from importlib.metadata import distribution
import json
from pathlib import Path
import sys
import time
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

from os_optics_kit import geometry3d as geo, mtf, workflow_common as wc
from os_optics_kit.study.imaging import fields, import_prescription, prepare, task_profile
from os_optics_kit.study.imaging.assemblies import assemble, batch
from os_optics_kit.study.imaging.measurement import consume, producer, request

if __package__:
    from . import imaging_exchange as exchange
    from . import mains_provenance
    from .common_plane_fixture import FIXTURE, SYNTHETIC, measured
else:
    import imaging_exchange as exchange
    import mains_provenance
    from common_plane_fixture import FIXTURE, SYNTHETIC, measured

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "docs/farema"


def kit_source() -> dict:
    """A development checkout can have an uncommitted diff. Record both identities without paths."""
    paths = mains_provenance.git(ROOT, "diff", "--name-only", "--no-renames", "-z", "HEAD").split("\0")
    paths += mains_provenance.git(ROOT, "ls-files", "-o", "--exclude-standard", "-z").split("\0")
    changed = {name: wc.sha256_file(ROOT / name) if (ROOT / name).is_file() else None for name in paths if name}
    return {**mains_provenance.source(ROOT), "changed_files": len(changed),
            "changes_sha256": wc.canonical_digest(changed)}


def installed_wheel(revision: str) -> dict:
    dist = distribution("os-optics")
    url = urlsplit(json.loads(dist.read_text("direct_url.json") or "{}").get("url", ""))
    if url.scheme != "file" or not url.path.endswith(".whl"):
        raise ValueError("use an isolated environment with a local Engine source wheel")
    path = Path(unquote(url.path))
    with ZipFile(path) as archive:
        for name in archive.namelist():
            if name.startswith("os_optics/") and not name.endswith("/"):
                if archive.read(name) != Path(dist.locate_file(name)).read_bytes():
                    raise ValueError(f"installed bytes differ at {name}")
    return producer("engine", wc.engine_identity()["engine_build_id"], revision, wheel_sha256=wc.sha256_file(path))


def probe_sources(doc: dict, p: dict) -> list[str]:
    """Separate Gaussian launch probes at the physical stop. Never move the image detector."""
    initial = doc["components"][0]
    initial["source_model"]["waist_radius_mm"] = .45
    names = [initial["instance_id"]]
    for i, f in enumerate(fields(p)[-4:]):
        source = deepcopy(initial)
        source["instance_id"] = f"F{i}"
        source["nominal_pose"]["quaternion_wxyz"] = geo.turn_between((0, 0, 1), f["direction"])
        source["nominal_pose"]["position_mm"] = [-x / f["direction"][2] for x in f["direction"]]
        doc["components"].append(source)
        names.append(source["instance_id"])
    return names


def radiometry(doc: dict, p: dict, rows: int) -> dict:
    from os_optics import local
    from os_optics.results.radiometry import RadiometryError, relative_illumination

    lowered = local.lower_project(local.load_project(doc))
    try:
        return relative_illumination(
            lowered.request, "image", radii_mm=[0, .2], spectrum=list(zip(p["wavelengths_nm"], p["incident_weights"])),
            rows=rows, chord_segments=96, quadrature_order=8, boundary_iterations=20, half_angle_deg=6)
    except RadiometryError as exc:
        return {"status": "UNSUPPORTED", "message": str(exc), "code": str(exc.code)}


def diagnostic(folder: Path, assembly: dict, names: list[str], grid: int) -> dict:
    from os_optics import local

    p = assembly["profile"]
    start = time.perf_counter()
    run = folder / "legacy-run"
    local.run_optical_project(assembly["project"], output_dir=run)
    options = {"fields": names, "launch_grid": grid, "frequencies_cyc_per_mm": [0, p["frequency_cyc_per_mm"]],
               "psf_samples": 64, "psf_half_width_um": 100, "polychromatic": True,
               "wavelengths_nm": p["wavelengths_nm"], "spectral_weights": p["incident_weights"]}
    result, _, _ = mtf.run_imaging(run, "image", options)
    wc.write_json(folder / "legacy-analysis.json", result)
    arrays = result["arrays"]
    readings = mtf.rows(result)
    summary = {}
    for name in names:
        prefix = name + "#poly"
        summary[name] = {
            "normalization": arrays.get(prefix + ".spectrum", {}).get("normalization"),
            "arrivals_by_line": [arrays.get(name + f"#{i}.rays", {}).get("rays_arrived")
                                 for i in range(len(p["wavelengths_nm"]))],
            "reference_point_mm": arrays.get(name + "#1.rays", {}).get("reference_point_mm"),
            "mtf": {r["direction"]: [r["mtf"], r["mtf_status"]] for r in readings
                    if r["field"] == prefix and r["frequency_cyc_per_mm"] == p["frequency_cyc_per_mm"]},
            "reasons": sorted({q["reason"] for q in result["quantities"] if q.get("reason") and
                               q["quantity_id"].startswith(prefix + ".")})}
    return {"settings": options, "seconds": time.perf_counter() - start, "fields": summary}


def stop_diagnostic(folder: Path, sample: dict) -> dict:
    """Count the losses in a public native run. A blocked launch alone cannot certify a pupil veto."""
    from os_optics import local

    start = time.perf_counter()
    local.run_optical_project(sample["project"], output_dir=folder)
    result = wc.read_json(folder / "simulation_result.json")
    power = result["power_budget"]
    return {"request_hash": sample["request_hash"], "seconds": time.perf_counter() - start,
            "run_status": result["status"], "issues": result["summary"]["issue_counts"],
            "arrivals": len(result["observations"][0]["arrivals"]), "input_W": power["total_input_W"],
            "clipped_W": power["total_sinks"].get("CLIPPED", 0), "conserved": power["conserved"],
            "lines": power["lines"], "common_plane": "UNASSESSED"}


def run(folder: Path, revision: str, catalog: str, grid: int, receipts: Path | None = None,
        *, requests_only: bool = False) -> dict:
    from os_optics.local import json_api

    source = installed_wheel(revision)
    folder = wc.prepare_output(folder, False)
    # The short demonstration doublet clips the wide task's edge. Keep every azimuth and radius,
    # but use the public lens's own paraxial scale and a smaller, explicit field for the positive check.
    p = {**task_profile(DATA / "optics-v0.3.json", FIXTURE["task"]), **FIXTURE["probe_overrides"]}
    d = import_prescription(DATA / "optics/probe.zmx", p, catalog)
    names = probe_sources(d["project"], p)
    d = prepare(d["project"], p, catalog)
    table = batch(p, "development", FIXTURE["batch"], FIXTURE["seed"])
    unit = assemble(d, table, FIXTURE["unit"])
    turn = exchange.rotated(unit)
    wc.write_json(folder / "engine.json", source)
    exchange.write_inputs(folder, unit, turn, source)
    report = {"producer": source, "kit": kit_source(), "catalog": d["catalog"], "profile": FIXTURE["probe_overrides"],
              "assembly_sha256": unit["assembly_sha256"], "rotated_sha256": turn["assembly_sha256"]}
    if requests_only or receipts is not None:
        if receipts is None:
            report.update(status="REQUESTS_WRITTEN")
        else:
            comparison, results = exchange.check(receipts, unit, turn, source)
            wc.write_json(folder / "measurement.json", results)
            report.update(status="COMPARED", comparison=comparison, common_plane={
                k: results["original"][k] for k in ("status", "outcome", "reason", "min_mtf", "limiting")})
        wc.write_json(folder / "report.json", report)
        return report

    fixture = folder / "synthetic"
    exchange.write_inputs(fixture, unit, turn, SYNTHETIC)
    exchange.synthetic_responses(fixture, unit, turn)
    arithmetic, _ = exchange.check(fixture, unit, turn, SYNTHETIC)

    example = request(unit, 0, p["pupil_samples"][0], SYNTHETIC)
    raw = measured(example)
    unequal = consume(example, raw)["min_mtf"]
    equal = consume(example, measured(example, equal_dc=True))["min_mtf"]
    if (unequal, equal) != (FIXTURE["expected_mtf"], FIXTURE["expected_equal_dc"]):
        raise ValueError("consumer arithmetic differs")
    wc.write_json(folder / "synthetic-request.json", example)
    wc.write_json(folder / "synthetic-receipt.json", raw)
    paraxial = json_api.paraxial_analysis(d["project"], {"components": ["L1", "L2"], "wavelength_nm": p["chief_nm"]})
    centered = radiometry(d["project"], p, 192)
    displaced = radiometry(unit["project"], p, 192)
    wc.write_json(folder / "radiometry.json", {"centered": centered, "displaced": displaced})
    blocked = stop_diagnostic(folder / "obstruction/run", wc.read_json(folder / "obstruction/request.json"))
    legacy = diagnostic(folder, unit, names, grid)
    rotated_legacy = diagnostic(folder / "turned", turn, names, grid)
    report.update(status="UNSUPPORTED", legacy_fields=[fields(p)[0], *fields(p)[-4:]], synthetic=arithmetic,
                  paraxial=paraxial["system"], axis_acceptance=centered.get("axis_acceptance"),
                  off_axis=[s["relative_illumination"] for s in centered.get("samples", [])[1:]],
                  displaced=displaced, blocked_launch=blocked, legacy_diagnostic=legacy, legacy_rotated=rotated_legacy,
                  common_plane={"status": "UNSUPPORTED", "outcome": "UNKNOWN",
                                "reason": "need transmitted DC per incident power and asymmetric pupil receipts"})
    wc.write_json(folder / "report.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--engine-revision", required=True)
    parser.add_argument("--catalog-version", required=True)
    parser.add_argument("--launch-grid", type=int, default=56)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--requests-only", action="store_true", help="export native inputs without tracing")
    mode.add_argument("--receipts", type=Path, help="compare independent responses without rerunning legacy diagnostics")
    args = parser.parse_args()
    try:
        result = run(args.out, args.engine_revision, args.catalog_version, args.launch_grid, args.receipts,
                     requests_only=args.requests_only)
    except (wc.WorkflowError, KeyError, TypeError, ValueError, OSError) as exc:
        error = exc.as_dict() if isinstance(exc, wc.WorkflowError) else {"code": type(exc).__name__, "message": str(exc)}
        print(wc.json_text({"status": "ERROR", "error": error}), file=sys.stderr)
        raise SystemExit(4) from None
    print(wc.json_text(result))
    if result["status"] == "UNSUPPORTED":
        raise SystemExit(3)


if __name__ == "__main__":
    main()
