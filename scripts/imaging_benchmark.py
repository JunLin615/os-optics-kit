"""Generate reproducible timing inputs, or run a bounded diagnostic or supplied in-process producer."""
from __future__ import annotations

import argparse
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from os_optics_kit import workflow_common as wc
from os_optics_kit.cad.lens_model import decimal_text
from os_optics_kit.delivery.native import physical_key
from os_optics_kit.study.evaluators import load_evaluator
from os_optics_kit.study.imaging import import_prescription, prepare, task_profile
from os_optics_kit.study.imaging.assemblies import assemble
from os_optics_kit.study.imaging.focus import focus, offsets
from os_optics_kit.study.imaging.geometry import geometry
from os_optics_kit.study.imaging.measurement import consume, evaluate, request
from os_optics_kit.study.imaging.workload import manifest, replay_cycles, write_inputs

if __package__:
    from .imaging_probe import installed_wheel, kit_source
else:
    from imaging_probe import installed_wheel, kit_source

DATA = Path(__file__).resolve().parents[1] / "docs/farema"


def timing_template(p, catalog, probe):
    """Adapt this public probe to the track and rear-clearance envelope, without optimizing it."""
    d = import_prescription(DATA / "optics/probe.zmx", p, catalog)
    doc = d["project"]
    scale = Decimal(str(probe["scale"][p["task"]]))

    def size(value):
        return Decimal(str(value)) * scale

    source, _, front, rear = doc["components"]
    stop, doublet, singlet = [entry["model"] for entry in doc["optical_models"]]
    detector = doc["observations"][0]["pose"]["position_mm"]
    last = rear["nominal_pose"]["position_mm"]
    sensor_distance = size(detector[2]) - size(last[2])
    start = size(probe["stop_gap_mm"])
    end = start + size(doublet["surfaces"][-1]["vertex_z_mm"]) + size(probe["air_gap_mm"])
    front["nominal_pose"]["position_mm"][2] = float(start)
    last[2] = float(end)
    detector[2] = float(end + sensor_distance)
    source["nominal_pose"]["position_mm"][2] = float(size(source["nominal_pose"]["position_mm"][2]))
    source["source_model"]["waist_radius_mm"] = float(size(source["source_model"]["waist_radius_mm"]))
    source["custom_part"]["description"] = "Gaussian alignment source for the non-study timing probe."
    aperture = doc["system_aperture"]
    aperture["value"] = float(size(aperture["value"]))
    for name in ("opening_radius_mm", "edge_radius_mm"):
        stop[name] = decimal_text(size(stop[name]))
    for model, clear in zip((doublet, singlet), probe["clear_radius_mm"], strict=True):
        model["edge_radius_mm"] = decimal_text(size(clear) + size(probe["rim_mm"]))
        for face in model["surfaces"]:
            face["clear_radius_mm"] = decimal_text(size(clear))
            for name in ("radius_mm", "vertex_z_mm"):
                if name in face:
                    face[name] = decimal_text(size(face[name]))
            # A coefficient of r^k has units mm^(1-k). The conic constant is dimensionless.
            if "aspheric_coefficients" in face:
                face["aspheric_coefficients"] = [
                    decimal_text(Decimal(a) / scale ** (3 + 2 * i))
                    for i, a in enumerate(face["aspheric_coefficients"])]
    return prepare(doc, p, catalog)


def run(args):
    from os_optics.local import json_api

    p = task_profile(args.profiles, args.task)
    spec = wc.read_json(args.spec)
    probe = spec["probe"]
    scale = probe["scale"][args.task]
    plan = manifest(p, spec, args.phase, smoke=args.smoke, radius_scale=scale)
    base = timing_template(p, args.catalog_version, probe)
    source = installed_wheel(args.engine_revision)
    plan.update(template=base, producer=source, kit=kit_source(), n=args.steps, evaluator=args.evaluator)

    def build(item):
        d = deepcopy(base)
        del d["project_hash"]
        project = d["project"]
        if item.get("expected_failure"):
            last = project["components"][-1]["nominal_pose"]["position_mm"]
            last[2] += scale * (probe["failed_gap_mm"] - probe["air_gap_mm"])
        else:
            first = project["optical_models"][1]["model"]["surfaces"][0]
            first["radius_mm"] = decimal_text(item["radius_mm"])
        d["key"] = physical_key(project, d["catalog"])
        return d

    plan["case_projects"] = [build(a)["project"] for a in plan["actions"] if a["action"] == "read"]
    if args.manifest_only:
        write_inputs(plan, args.out)
        return {"phase": args.phase, "steps": args.steps, "actions": len(plan["actions"]), "measured": False,
                "order_sha256": plan["order_sha256"]}
    if not args.evaluator and not args.smoke:
        raise ValueError("full timing needs --evaluator module:function for the common-plane producer")
    measure = load_evaluator(args.evaluator) if args.evaluator else None

    def worker(item):
        kind = item["action"]
        if kind == "read":
            case = wc.read_json(args.out / "inputs" / f"{item['case']}.json")
            if case != plan["case_projects"][item["case"]]:
                raise ValueError("case differs from timing manifest")
            report = json_api.check_project(case)
            if report["ok"] == item["expected_failure"]:
                raise ValueError("unexpected case status")
            return {"status": "READ" if report["ok"] else "EXPECTED_FAILURE", "error": report.get("error"),
                    "project_hash": report.get("project_hash")}
        d = build(item)
        unit = assemble(d, plan["table"], item["unit"]) if kind == "unit" else assemble(d)
        if measure is None:
            # Time only supported work. These are not common-plane values or full-grid costs.
            result = {"status": "UNSUPPORTED", "measurement": "common_plane", "geometry": geometry(unit["project"], p, made=unit["unit"] is not None),
                      "sample_id": unit["sample_id"], "assembly_sha256": unit["assembly_sha256"]}
            if kind != "unit":
                result["paraxial"] = [json_api.paraxial_analysis(unit["project"], {
                    "components": ["L1", "L2"], "wavelength_nm": nm})["system"] for nm in p["wavelengths_nm"]]
            return result
        if kind == "quick":
            sample = request(unit, 0, p["pupil_samples"][0], source, quick=plan["spec"]["quick_radii"])
            return consume(sample, measure(sample))
        if kind == "nominal":
            return evaluate(unit, 0, source, measure)
        if args.phase == "refinement":
            extra = offsets(p["half_stroke_um"], 2 * args.steps)[1::2]
            rows = [evaluate(unit, m, source, measure) for m in extra]
            return {"status": "UNKNOWN" if any(r["outcome"] == "UNKNOWN" for r in rows) else "EXTRA",
                    "positions": rows}
        focused = focus(unit, args.steps, source, measure)
        return {**focused, "status": focused["outcome"]}

    return replay_cycles(plan, args.out, worker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--profiles", type=Path, default=DATA / "optics-v0.3.json")
    parser.add_argument("--spec", type=Path, default=DATA / "optics/benchmark-v0.3.json")
    parser.add_argument("--phase", choices=("search", "validation", "refinement"), required=True)
    parser.add_argument("--steps", required=True, type=int)
    parser.add_argument("--catalog-version", required=True)
    parser.add_argument("--engine-revision", required=True)
    parser.add_argument("--evaluator", help="in-process module:function accepting one serialized request")
    parser.add_argument("--manifest-only", action="store_true")
    parser.add_argument("--smoke", action="store_true", help="two quick reads per sequence and one paired unit")
    args = parser.parse_args()
    if args.steps < 1:
        parser.error("--steps must be positive")
    result = run(args)
    print(wc.json_text(result))
    if not args.smoke and not args.manifest_only and result["optical_evidence"] != "MEASURED":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
