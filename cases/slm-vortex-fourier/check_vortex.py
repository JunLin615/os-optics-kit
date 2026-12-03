"""A charge +5 vortex on a generic LCOS phase modulator, analysed in the back focal plane of an ideal lens.

    python check_vortex.py build --out DIR          # rebuild the case Project with 'os-optics-kit modulator place'
    python check_vortex.py check --out DIR          # every check below; one JSON document, status PASS or FAIL
    python check_vortex.py figure --out DIR --png images/focal-ring.png [--language en|zh-CN]

The Project: a 532 nm, 1 mW Gaussian beam (1/e^2 radius 0.5 mm, its waist on the device) at normal incidence on the
generic LCOS profile lcos-phase-1920x1200-8um (1920 x 1200 pixels at 8 um, fill factor 0.9555, a LINEAR 2 pi response
over 256 levels, no stated reflectance), showing the charge +5 vortex 5 atan2(y, x) as drive levels (LEVELS through the
profile's response). Its pattern file is regenerated from patterns.json, never stored.

The checks (references computed here with NumPy / SciPy only, no engine code):

* ring: the ring diameter in the back focal plane of an ideal f = 100 mm lens (the engine's FOURIER_LENS analysis,
  through 'os-optics-kit modulator analyze') within 1 % of the Hankel integral
  E(rho) ~ int exp(-r^2/w^2) J_5(2 pi r rho / (lambda f)) r dr (about 183.5 um);
* winding: the signed phase winding of the focal field around the ring, +5, and -5 for the reversed vortex;
* blaze: an 8-pixel blaze rising along +X puts its first order at u = +lambda f / (8 pitch) within one focal sample;
  the reversed blaze puts it at -u;
* historical: the same vortex on the 1920 x 1080 profile (a separate device, the historical test dimensions) gives the
  same ring within 1 %;
* rerun: the saved RUN/project.json, rerun, gives identical Engine input and result hashes and analysis;
* catalog: the same instance switched with set_component_product to a synthetic test product with the same model
  (os_optics_kit.modulator_place.test_catalog, never product data) gives identical physics and power accounting, and
  the run's provenance names the product.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
from pathlib import Path
import shutil
import sys

import numpy as np
from scipy import integrate, optimize, special

from os_optics_kit import cases, modulator_place as mp, workflow_common as wc

HERE = Path(__file__).resolve().parent
DEVICE = "SLM"
PROFILE = "lcos-phase-1920x1200-8um"
HISTORICAL_PROFILE = "lcos-phase-1920x1080-8um"
WAVELENGTH_NM, WAIST_MM, POWER_W, F_MM, CHARGE = 532.0, 0.5, 0.001, 100.0, 5
PITCH_MM, BLAZE_PX = 0.008, 8
VORTEX = {"kind": "vortex", "params": {"charge": CHARGE, "wavelength_nm": WAVELENGTH_NM}, "response": "model",
          "file_name": "slm-vortex.npy"}
LINE = {"output": {"kind": "FOURIER_LENS", "focal_length_mm": F_MM, "half_extent_mm": [0.15, 0.0005],
                   "samples": [1501, 3]}}
SQUARE = {"output": {"kind": "FOURIER_LENS", "focal_length_mm": F_MM, "half_extent_mm": 0.15, "samples": 61},
          "include_complex_field": True}
MAP = {"output": {"kind": "FOURIER_LENS", "focal_length_mm": F_MM, "half_extent_mm": 0.15, "samples": 201}}
BLAZE_LINE = {"output": {"kind": "FOURIER_LENS", "focal_length_mm": F_MM, "half_extent_mm": [1.2, 0.0005],
                         "samples": [481, 3]}}


# ------------------------------------------------------------------------------------------------ the Project

def base_project():
    """The source, the plane the reflected light crosses and the targets, without the modulator."""
    return {
        "schema": "opensci.project", "project_schema_version": "2.0", "design_intent": "OPTICAL_SYSTEM",
        "environment": {"pressure_pa": "0"},
        "components": [{
            "instance_id": "LASER", "optical_role": "source",
            "custom_part": {"custom_part_key": "declared-532nm-tem00", "description": "532 nm TEM00 source"},
            "nominal_pose": {"position_mm": [0.0, 0.0, 100.0], "quaternion_wxyz": [0.0, 1.0, 0.0, 0.0]},
            "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": WAVELENGTH_NM, "power_w": POWER_W,
                             "waist_radius_mm": WAIST_MM, "waist_position_mm": 100.0, "m2": 1.0,
                             "polarization": {"kind": "LINEAR", "angle_deg": 0.0}},
            "retained_dofs": [], "selected_parameters": []}],
        "observations": [{"observation_id": "OUT", "aperture": {"shape": "circle", "radius_mm": 25.0},
                          "pose": {"position_mm": [0.0, 0.0, 150.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]}}],
        "targets": [
            {"target_id": "reflected_direction_u", "metric": "direction_cosine_u", "observation_id": "OUT",
             "minimum": -0.001, "maximum": 0.001, "unit": "1"},
            {"target_id": "reflected_direction_v", "metric": "direction_cosine_v", "observation_id": "OUT",
             "minimum": -0.001, "maximum": 0.001, "unit": "1"},
            {"target_id": "reflected_power", "metric": "power_W", "observation_id": "OUT", "minimum": 0.0009,
             "maximum": 0.001, "unit": "W"}],
    }


def build(out, profile=PROFILE):
    """``out/project.json`` (and its pattern) made the normal way: the base Project, then 'modulator place'."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    wc.write_json(out / "base.json", base_project())
    return mp.place(out / "base.json", DEVICE, profile=profile, face_beam=(0.0, 0.0, -1.0), pattern=VORTEX,
                    out=out / "project.json", overwrite=True)


# ------------------------------------------------------------------------------------------------ engine calls

def engine(*args):
    """``os-optics ARGS`` in this process: (exit code, JSON output)."""
    from os_optics.cli import main

    text = io.StringIO()
    with contextlib.redirect_stdout(text):
        code = main([str(a) for a in args])
    try:
        return code, json.loads(text.getvalue())
    except ValueError:
        return code, text.getvalue()


def run(project, run_dir, *extra):
    code, summary = engine("project", "run", project, "--out-dir", run_dir, "--progress", "none", *extra)
    if code not in (0, 1, 2, 3):
        raise RuntimeError(f"project run {project}: exit {code}: {str(summary)[:2000]}")
    return json.loads((Path(run_dir) / "manifest.json").read_text(encoding="utf-8")), summary


def case_copy(dest):
    """The case's project.json with its pattern regenerated beside it (os-optics-kit cases patterns)."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(HERE / "project.json", dest / "project.json")
    entries, differences = cases.materialize_patterns(HERE, dest)
    if differences:
        raise RuntimeError(f"regenerated pattern differs from project.json: {differences}")
    return dest / "project.json"


def analysis(run_dir, request):
    return mp.analysis_document(run_dir, DEVICE, request)


def quantity(document, quantity_id):
    return next(q for q in document["quantities"] if q["quantity_id"] == quantity_id)


def same_physics(a, b):
    return a["quantities"] == b["quantities"] and a["arrays"] == b["arrays"]


# ------------------------------------------------------------------------------------------------ references

def hankel_ring_diameter_um(w_mm, wavelength_nm, f_mm, charge):
    """Diameter of the brightest ring of exp(-r^2/w^2) exp(i l phi) in the back focal plane: the maximum over rho of
    |int_0^inf exp(-r^2/w^2) J_l(2 pi r rho / (lambda f)) r dr|^2."""
    scale = 2.0 * math.pi / (wavelength_nm * 1e-6 * f_mm)

    def minus_irradiance(rho):
        value, _ = integrate.quad(lambda r: math.exp(-(r / w_mm) ** 2) * special.jv(abs(charge), scale * r * rho) * r,
                                  0.0, 6.0 * w_mm, limit=400)
        return -value * value

    rhos = np.linspace(0.01, 0.2, 191)
    start = float(rhos[int(np.argmin([minus_irradiance(r) for r in rhos]))])
    best = optimize.minimize_scalar(minus_irradiance, bounds=(start - 0.002, start + 0.002), method="bounded",
                                    options={"xatol": 1e-9})
    return 2.0 * float(best.x) * 1000.0


def winding(field, centre, half):
    """The phase winding of ``field`` (rows v, columns u) around a square of half side ``half`` samples, counter-
    clockwise in (u, v): the sum of the wrapped phase steps over 2 pi."""
    lo, hi = centre - half, centre + half
    loop = ([(lo, c) for c in range(lo, hi)] + [(r, hi) for r in range(lo, hi)]
            + [(hi, c) for c in range(hi, lo, -1)] + [(r, lo) for r in range(hi, lo, -1)])
    values = np.array([field[r, c] for r, c in loop] + [field[lo, lo]])
    return float(np.sum(np.angle(values[1:] / values[:-1])) / (2.0 * math.pi))


def peak_position(u, values):
    i = int(np.argmax(values))
    if 0 < i < values.size - 1:
        a, b, c = values[i - 1], values[i], values[i + 1]
        return float(u[i] + 0.5 * (a - c) / (a - 2.0 * b + c) * (u[1] - u[0]))
    return float(u[i])


def ring_diameter_um(run_dir):
    """The ring diameter along u from the line analysis: the brightest point on each side of the axis."""
    document = analysis(run_dir, LINE)
    focal = document["arrays"]["focal_plane"]
    u, row = np.asarray(focal["u_mm"]), np.asarray(focal["relative_irradiance_per_mm2"])[1]
    middle = u.size // 2
    return (peak_position(u[middle:], row[middle:]) - peak_position(u[:middle + 1], row[:middle + 1])) * 1000.0, document


def field_winding(run_dir):
    document = analysis(run_dir, SQUARE)
    entry = document["arrays"]["focal_plane"]["field_a"]  # [beam][row v][column u]
    return winding((np.asarray(entry["re"]) + 1j * np.asarray(entry["im"]))[0], 30, 18)


# ------------------------------------------------------------------------------------------------ checks

def check(out):
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError("choose a new or empty --out directory")
    checks = {}
    reference = hankel_ring_diameter_um(WAIST_MM, WAVELENGTH_NM, F_MM, CHARGE)

    built = build(out / "build")
    checks["build"] = {"ok": (out / "build" / "project.json").read_bytes() == (HERE / "project.json").read_bytes(),
                       "modulator_pattern": built["modulator_pattern"]}

    project = case_copy(out / "vortex")
    manifest, summary = run(project, out / "vortex" / "RUN")
    targets = {t["target_id"]: t.get("assessment") for t in summary["targets"]}
    diameter, line = ring_diameter_um(out / "vortex" / "RUN")
    summary_kit = mp.analyze(out / "vortex" / "RUN", DEVICE, MAP)["summary"]
    delivered = quantity(line, "delivered_power_W")
    checks["ring"] = {"ring_diameter_um": diameter, "reference_um": reference,
                      "relative_difference": diameter / reference - 1.0,
                      "kit_summary_ring_diameter_um": summary_kit["focal_plane"].get("ring_diameter_um"),
                      "delivered_relative_power": quantity(line, "delivered_relative_power")["value"],
                      "delivered_power_W": {"state": delivered["state"], "reason": delivered.get("reason"),
                                            "interval": delivered.get("interval")},
                      "targets": targets}
    checks["ring"]["ok"] = (abs(diameter / reference - 1.0) < 0.01
                            and abs(summary_kit["focal_plane"]["ring_diameter_um"] / reference - 1.0) < 0.01
                            and delivered["state"] == "BOUNDED" and delivered.get("reason") == "REFLECTANCE_NOT_STATED"
                            and targets == {"reflected_direction_u": "MET", "reflected_direction_v": "MET",
                                            "reflected_power": "INDETERMINATE"})

    forward = field_winding(out / "vortex" / "RUN")
    reversed_dir = out / "reversed"
    reversed_dir.mkdir()
    shutil.copyfile(project, reversed_dir / "project.json")
    mp.set_pattern(reversed_dir / "project.json", DEVICE, {**VORTEX, "params": {**VORTEX["params"], "charge": -CHARGE},
                                                          "file_name": "slm-vortex-reversed.npy"})
    run(reversed_dir / "project.json", reversed_dir / "RUN")
    backward = field_winding(reversed_dir / "RUN")
    reversed_diameter, _ = ring_diameter_um(reversed_dir / "RUN")
    checks["winding"] = {"winding": forward, "reversed_winding": backward, "reversed_ring_diameter_um": reversed_diameter,
                         "ok": abs(forward - CHARGE) < 1e-6 and abs(backward + CHARGE) < 1e-6
                         and abs(reversed_diameter / diameter - 1.0) < 1e-9}

    expected_u = WAVELENGTH_NM * 1e-6 * F_MM / (BLAZE_PX * PITCH_MM)
    blaze = {}
    for name, sign in (("rising_x", 1), ("falling_x", -1)):
        directory = out / f"blaze_{name}"
        directory.mkdir()
        shutil.copyfile(project, directory / "project.json")
        mp.set_pattern(directory / "project.json", DEVICE,
                       {"kind": "blaze", "params": {"period_px": BLAZE_PX, "sign": sign, "wavelength_nm": WAVELENGTH_NM},
                        "response": "model", "file_name": f"slm-blaze-{name}.npy"})
        run(directory / "project.json", directory / "RUN")
        focal = analysis(directory / "RUN", BLAZE_LINE)["arrays"]["focal_plane"]
        u = np.asarray(focal["u_mm"])
        peak = float(u[int(np.argmax(np.asarray(focal["relative_irradiance_per_mm2"])[1]))])
        blaze[name] = {"first_order_u_mm": peak, "reference_u_mm": sign * expected_u, "focal_sample_mm": float(u[1] - u[0])}
    checks["blaze"] = {**blaze, "ok": all(abs(b["first_order_u_mm"] - b["reference_u_mm"]) <= b["focal_sample_mm"]
                                          and math.copysign(1, b["first_order_u_mm"]) == math.copysign(1, b["reference_u_mm"])
                                          for b in blaze.values())}

    historical = build(out / "historical", HISTORICAL_PROFILE)
    run(out / "historical" / "project.json", out / "historical" / "RUN")
    historical_diameter, _ = ring_diameter_um(out / "historical" / "RUN")
    checks["historical"] = {"profile": HISTORICAL_PROFILE, "pixel_count": historical["device"]["pixel_count"],
                            "case_pixel_count": built["device"]["pixel_count"], "ring_diameter_um": historical_diameter,
                            "reference_um": reference, "relative_difference": historical_diameter / reference - 1.0,
                            "ok": historical["device"]["pixel_count"] == [1920, 1080]
                            and abs(historical_diameter / reference - 1.0) < 0.01}

    again, _ = run(out / "vortex" / "RUN" / "project.json", out / "vortex" / "RUN_AGAIN")
    rerun_diameter, rerun_line = ring_diameter_um(out / "vortex" / "RUN_AGAIN")
    checks["rerun"] = {"engine_input_hash_equal": again["engine_run"]["input_hash"] == manifest["engine_run"]["input_hash"],
                       "result_hash_equal": again["engine_run"]["result_hash"] == manifest["engine_run"]["result_hash"],
                       "analysis_identity_equal": rerun_line["identity"]["physical"] == line["identity"]["physical"],
                       "analysis_equal": same_physics(rerun_line, line), "ring_diameter_um": rerun_diameter}
    checks["rerun"]["ok"] = all(v is True for k, v in checks["rerun"].items() if k != "ring_diameter_um")

    catalog = out / "test-catalog.json"
    wc.write_json(catalog, mp.test_catalog([PROFILE]))
    switched_dir = out / "catalog"
    switched_dir.mkdir()
    shutil.copyfile(out / "vortex" / "slm-vortex.npy", switched_dir / "slm-vortex.npy")
    from os_optics.local.project_ops import update_project

    sku = mp.TEST_PRODUCTS[PROFILE]
    switched = update_project(wc.read_json(project), [{"op": "set_component_product", "instance_id": DEVICE,
                                                       "optical_sku": sku, "catalog_version": mp.TEST_CATALOG_VERSION}])
    (switched_dir / "project.json").write_text(mp.project_text(switched.project), encoding="utf-8")
    catalog_manifest, _ = run(switched_dir / "project.json", switched_dir / "RUN", "--catalog", catalog)
    _, catalog_line = ring_diameter_um(switched_dir / "RUN")
    budgets = [engine("results", "power-budget", d)[1]["lines"] for d in (out / "vortex" / "RUN", switched_dir / "RUN")]
    models = [next(m for m in doc["element_models"] if m["instance_id"] == DEVICE) for doc in (manifest, catalog_manifest)]
    checks["catalog"] = {"analysis_equal": same_physics(catalog_line, line), "power_budget_equal": budgets[0] == budgets[1],
                         "declared": {"element_model": models[0], "simulated_parts": manifest["simulated_parts"]},
                         "catalog": {"element_model": models[1], "simulated_parts": catalog_manifest["simulated_parts"]}}
    checks["catalog"]["ok"] = (checks["catalog"]["analysis_equal"] and checks["catalog"]["power_budget_equal"]
                               and models[1].get("optical_sku") == sku and manifest["simulated_parts"] == []
                               and [p["optical_sku"] for p in catalog_manifest["simulated_parts"]] == [sku])
    status = "PASS" if all(c["ok"] for c in checks.values()) else "FAIL"
    return {"status": status, "case": "slm-vortex-fourier", "checks": checks}


# ------------------------------------------------------------------------------------------------ figure

def figure(out, png, language="en"):
    """The focal-plane irradiance of the case's vortex with the Hankel reference ring."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out = Path(out)
    run_dir = out / "vortex" / "RUN"
    if not (run_dir / "manifest.json").is_file():
        project = case_copy(out / "vortex")
        run(project, run_dir)
    focal = analysis(run_dir, MAP)["arrays"]["focal_plane"]
    u, v = np.asarray(focal["u_mm"]) * 1000.0, np.asarray(focal["v_mm"]) * 1000.0
    image = np.asarray(focal["relative_irradiance_per_mm2"])
    radius = hankel_ring_diameter_um(WAIST_MM, WAVELENGTH_NM, F_MM, CHARGE) / 2.0
    zh = language == "zh-CN"
    if zh:
        plt.rcParams["font.sans-serif"] = ["Noto Sans CJK SC", "Noto Sans CJK JP", "DejaVu Sans"]
    fig, ax = plt.subplots(figsize=(5.2, 4.4), dpi=110, layout="constrained")
    shown = ax.imshow(image, origin="lower", extent=[u[0], u[-1], v[0], v[-1]], cmap="magma")
    t = np.linspace(0.0, 2.0 * math.pi, 361)
    ax.plot(radius * np.cos(t), radius * np.sin(t), "--", color="#7fd3ff", lw=1.0,
            label="Hankel 参照环" if zh else "Hankel reference ring")
    ax.set_xlabel("u (µm)")
    ax.set_ylabel("v (µm)")
    ax.set_title("焦平面辐照度，l = +5，f = 100 mm" if zh else "Back focal plane, l = +5, f = 100 mm", fontsize=10)
    ax.legend(loc="upper right", fontsize=8)
    fig.colorbar(shown, ax=ax, label="相对辐照度 (1/mm²)" if zh else "relative irradiance (1/mm²)")
    Path(png).parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(png, metadata={"Software": None})
    plt.close(fig)
    return {"status": "WRITTEN", "png": Path(png).as_posix()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["build", "check", "figure"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--png", type=Path, help="figure: the PNG to write")
    parser.add_argument("--language", choices=["en", "zh-CN"], default="en")
    args = parser.parse_args(argv)
    if args.command == "build":
        document = build(args.out)
        document = {"status": "PASS", "project": document["project"], "modulator_pattern": document["modulator_pattern"]}
    elif args.command == "check":
        document = check(args.out)
    else:
        if args.png is None:
            parser.error("figure needs --png")
        document = figure(args.out, args.png, args.language)
    json.dump(document, sys.stdout, indent=1, default=float)
    print()
    return 0 if document["status"] in ("PASS", "WRITTEN") else 1


if __name__ == "__main__":
    raise SystemExit(main())
