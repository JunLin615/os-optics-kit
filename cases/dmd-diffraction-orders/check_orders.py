"""Diffraction orders of a generic digital micromirror device lit at 24 degrees along its tilt diagonal.

    python check_orders.py build --out DIR          # rebuild the case Project with 'os-optics-kit modulator place'
    python check_orders.py check --out DIR          # every check below; one JSON document, status PASS or FAIL
    python check_orders.py figure --out DIR --png images/order-map.png [--language en|zh-CN]

The Project: a 532 nm, 1 mW Gaussian beam (1/e^2 radius 0.2 mm, its waist on the device) travelling along -Z onto the
generic DMD profile dmd-1920x1080-7.56um (1920 x 1080 mirrors at 7.56 um, fill factor 0.92, +/-12 deg about the
in-plane 45 deg diagonal), with a generic mirror reflectance of 0.88 stated at placement. 'modulator place
--face-beam 0,0,-1 --aoi-deg 24 --tilt-axis-deg 45' turns the device so the light arrives 24 deg off its normal along
the diagonal plane: on mirrors (+12 deg) send it along the device normal, off mirrors (-12 deg) 48 deg from it, a flat
face would reflect it at 24 deg. The device shows stripes of 8 columns, 4 on and 4 off (BINARY, regenerated from
patterns.json); the planes ON and OFF face the on and off directions 100 mm away.

The checks (references computed here with NumPy only, no engine code):

* uniform: all on and all off (UNIFORM patterns): the run's beam directions against the law of reflection about the
  mirror normals turned by Rodrigues' formula from the device pose; its power stated only as an upper bound
  (power_W none, power_upper_bound_W = fill x reflectance x the incident power: the trace does not follow the pixel
  lattice's orders); the strongest lattice order of the analysis the one nearest that direction;
* split: the left half of the mirrors on, the right half off (a 1920-column binary grating), the beam centred on
  the boundary: each state's cluster of lattice orders carries the half of the light its mirrors receive
  (0.5 x fill each), within the leakage the uniform patterns show across the boundary (flux conserved per state);
* orders: the stripes' order directions against the 2D grating equation and the ten strongest orders' relative
  powers within 1 % of a plane-wave array factor x tilted-mirror envelope in which each mirror state alone sends
  into the propagating orders the power its mirrors receive and the states add coherently;
* collection: in the far field (3000 mm, more than 10 Rayleigh ranges of the beam on the device, an active radius of
  9 mm), an observation plane on the strongest order collects that order's power, half-way to the next order almost
  nothing, on the next order that order's power (within 0.1 %), all KNOWN; the old near geometry (0.3 mm at 120 mm,
  inside the Rayleigh range) is OUT_OF_MODEL_SCOPE (COLLECTION_NOT_FAR_FIELD); an absorbing plane put between device
  and plane refuses the analysis;
* planes: on the ON and OFF planes the trace states each beam's power as an upper bound; with the planes moved along
  their axes into the far field (3000 mm, the same 0.05 angular radius) the diffraction analysis collects at most
  that bound for all on, all off and the stripes (KNOWN), and below 1e-6 of the light where the trace sends no beam
  (lattice side lobes, part of the light the trace leaves without a stated fate); the planes as placed (100 mm) are
  near-field for COLLECTION (OUT_OF_MODEL_SCOPE);
* reflectance: the mirror reflectance removed (set_value null): absolute powers become bounds with the reason
  REFLECTANCE_NOT_STATED, relative powers are unchanged;
* build: the Project rebuilt with 'modulator place' equals project.json (numbers within 1e-9; the bytes are also
  compared and reported: derived positions come from math.sin / cos, whose last digit may differ by platform);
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

from os_optics_kit import cases, modulator_place as mp, workflow_common as wc

HERE = Path(__file__).resolve().parent
DEVICE = "DMD"
PROFILE = "dmd-1920x1080-7.56um"
WAVELENGTH_NM, WAIST_MM, POWER_W = 532.0, 0.2, 0.001
PITCH_MM, FILL, REFLECTANCE, PERIOD_PX = 0.00756, 0.92, 0.88, 8
TILT_DEG, AXIS_DEG, AOI_DEG = 12.0, 45.0, 24.0
INCOMING = (0.0, 0.0, -1.0)
STRIPES = {"kind": "binary-grating", "params": {"period_px": PERIOD_PX}, "file_name": "dmd-stripes.npy"}
ORDERS = {"output": {"kind": "ORDERS", "period_px": [PERIOD_PX, 1], "max_order": [40, 6]}}
LATTICE = {"output": {"kind": "ORDERS", "period_px": [1, 1], "max_order": 5}}
SPLIT = {"output": {"kind": "ORDERS", "period_px": [1, 1], "max_order": 20}}  # every propagating lattice order
SPLIT_WAIST_MM = 0.05  # (6.6 pitches: a narrower beam keeps the full lattice table within the engine's bin budget)
DISTANCE_MM, PLANE_RADIUS_MM = 100.0, 5.0  # the ON / OFF planes of the Project (the trace's directions)
FAR_MM = 3000.0  # the far field of the 0.2 mm beam on the device (z_R about 283 mm along the footprint)
COLLECT_RADIUS_MM = 9.0  # the collecting aperture at FAR_MM (the order spacing there is 26.4 mm)
NEAR_MM, NEAR_RADIUS_MM = 120.0, 0.3  # inside the Rayleigh range: COLLECTION is out of its model there


# ------------------------------------------------------------------------------------------------ geometry (independent)

def unit(v):
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v)


def axes_of(quaternion):
    """The device's +X, +Y, +Z in the design frame from its pose quaternion (w, x, y, z)."""
    w, x, y, z = unit(quaternion)
    matrix = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                       [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                       [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])
    return matrix[:, 0], matrix[:, 1], matrix[:, 2]


def rodrigues(v, axis, angle_deg):
    t = math.radians(angle_deg)
    return v * math.cos(t) + np.cross(axis, v) * math.sin(t) + axis * float(np.dot(axis, v)) * (1.0 - math.cos(t))


def reflect(d, n):
    return d - 2.0 * float(np.dot(d, n)) * n


def angle_deg(a, b):
    return math.degrees(math.atan2(float(np.linalg.norm(np.cross(a, b))), float(np.dot(a, b))))


def plane_pose(centre, normal, x_hint):
    """An observation pose at ``centre`` facing ``normal``, its u axis along ``x_hint`` made perpendicular. The
    position is rounded to 1e-9 mm and the quaternion to 12 decimals, so a last-digit difference of math.sin / cos
    between platforms rarely reaches the Project's bytes (the build check compares numbers within 1e-9 anyway)."""
    n = unit(normal)
    u = unit(np.asarray(x_hint) - float(np.dot(x_hint, n)) * n)
    return {"position_mm": [round(float(c), 9) + 0.0 for c in centre],
            "quaternion_wxyz": [round(c, 12) + 0.0 for c in mp.quaternion_of(u, np.cross(n, u), n)]}


def device_frame(document):
    component = next(c for c in document["components"] if c["instance_id"] == DEVICE)
    x, y, n = axes_of(component["nominal_pose"]["quaternion_wxyz"])
    axis = math.cos(math.radians(AXIS_DEG)) * x + math.sin(math.radians(AXIS_DEG)) * y
    return x, y, n, rodrigues(n, axis, TILT_DEG), rodrigues(n, axis, -TILT_DEG)


def orders_reference(d_local, states):
    """Relative powers of the orders of stripes ``states`` (one period of columns, every row alike) lit by a plane
    wave along ``d_local`` (device frame): order (p, q) at alpha_0 + p lambda / (P pitch), beta_0 + q lambda / pitch.
    State s contributes A_s = E_s sum_{j in s} exp(-i k (alpha - alpha_0) x_j) / P with E_s = sinc(a (alpha -
    alpha_s) / lambda) sinc(a (beta - beta_s) / lambda), a = pitch sqrt(fill), (alpha_s, beta_s) the reflection about
    state s's mirror normal. Flux is conserved per state: A_s is scaled so that state s alone sends into the
    propagating orders (power gamma |A_s|^2) the light its mirrors receive, fill x its share of the columns; the
    states add coherently, power gamma |sum_s A_s|^2, and the propagating orders hold the fill factor."""
    lam = WAVELENGTH_NM * 1e-6
    a = PITCH_MM * math.sqrt(FILL)
    z, axis = np.array([0.0, 0.0, 1.0]), np.array([math.cos(math.radians(AXIS_DEG)), math.sin(math.radians(AXIS_DEG)), 0.0])
    spec = reflect(d_local, z)
    on, off = reflect(d_local, rodrigues(z, axis, TILT_DEG)), reflect(d_local, rodrigues(z, axis, -TILT_DEG))
    gx, gy = lam / (states.size * PITCH_MM), lam / PITCH_MM
    p, q = np.meshgrid(np.arange(-math.ceil(2 / gx) - 1, math.ceil(2 / gx) + 2), np.arange(-math.ceil(2 / gy) - 1, math.ceil(2 / gy) + 2))
    alpha, beta = spec[0] + p * gx, spec[1] + q * gy
    gamma2 = 1.0 - alpha * alpha - beta * beta
    gamma = np.where(gamma2 > 0.0, np.sqrt(np.maximum(gamma2, 0.0)), 0.0)  # (evanescent orders carry nothing)
    amplitude = np.zeros(alpha.shape, dtype=complex)
    for state, centre in ((1, on), (0, off)):
        columns = np.flatnonzero(np.asarray(states) == state)
        if columns.size == 0:
            continue
        envelope = np.sinc(a * (alpha - centre[0]) / lam) * np.sinc(a * (beta - centre[1]) / lam)
        array = sum(np.exp(-2j * math.pi / lam * (alpha - spec[0]) * j * PITCH_MM) for j in columns) / states.size
        alone = envelope * array
        amplitude += alone * math.sqrt(FILL * columns.size / states.size / float(np.sum(gamma * np.abs(alone) ** 2)))
    weight = gamma * np.abs(amplitude) ** 2
    relative = FILL * weight / weight.sum()
    grating = {(int(pi), int(qi)): (float(spec[0] + pi * gx), float(spec[1] + qi * gy)) for pi, qi in zip(p.ravel(), q.ravel())}
    return {(int(pi), int(qi)): float(r) for pi, qi, r in zip(p.ravel(), q.ravel(), relative.ravel()) if r > 0.0}, grating, spec


# ------------------------------------------------------------------------------------------------ the Project

def source():
    return {"instance_id": "LASER", "optical_role": "source",
            "custom_part": {"custom_part_key": "declared-532nm-tem00", "description": "532 nm TEM00 source"},
            "nominal_pose": {"position_mm": [0.0, 0.0, DISTANCE_MM], "quaternion_wxyz": [0.0, 1.0, 0.0, 0.0]},
            "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": WAVELENGTH_NM, "power_w": POWER_W,
                             "waist_radius_mm": WAIST_MM, "waist_position_mm": DISTANCE_MM, "m2": 1.0,
                             "polarization": {"kind": "LINEAR", "angle_deg": 0.0}},
            "retained_dofs": [], "selected_parameters": []}


def build(out):
    """``out/project.json`` (and its pattern) made the normal way: a source, 'modulator place', then the ON / OFF
    planes on the directions the placement reports and the targets (engine operations)."""
    from os_optics.local.project_ops import update_project

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    wc.write_json(out / "base.json", {"schema": "opensci.project", "project_schema_version": "2.0",
                                      "design_intent": "OPTICAL_SYSTEM", "environment": {"pressure_pa": "0"},
                                      "components": [source()], "observations": [], "targets": []})
    placed = mp.place(out / "base.json", DEVICE, profile=PROFILE, reflectance=REFLECTANCE, face_beam=INCOMING,
                      aoi_deg=AOI_DEG, tilt_axis_deg=AXIS_DEG, pattern=STRIPES, out=out / "project.json",
                      overwrite=True)
    x_axis = placed["facing"]["x_axis"]
    planes, targets = [], []
    for name, state in (("ON", "on"), ("OFF", "off")):
        direction = np.asarray(placed["mirror_directions"][state]["direction"])
        planes.append({"op": "add_observation", "observation": {
            "observation_id": name, "aperture": {"shape": "circle", "radius_mm": PLANE_RADIUS_MM},
            "pose": plane_pose(DISTANCE_MM * direction, direction, x_axis)}})
        # directions only: the trace states the power of a beam behind a micromirror array as an upper bound (the
        # pixel lattice diffracts it into orders the trace does not follow) and leaves the light it does not deliver
        # without a stated fate, so no power target on a plane can be decided; 'check' compares the bounds with the
        # diffraction analysis instead
        for axis in ("u", "v"):
            targets.append({"op": "add_target", "target": {
                "target_id": f"{state}_direction_{axis}", "metric": f"direction_cosine_{axis}", "observation_id": name,
                "unit": "1", "minimum": -1e-6, "maximum": 1e-6}})
    edited = update_project(out / "project.json", planes + targets).project
    (out / "project.json").write_text(mp.project_text(edited), encoding="utf-8")
    return placed


# ------------------------------------------------------------------------------------------------ engine calls

def engine(*args):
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


def edited_copy(source_dir, dest, ops):
    """A copy of ``source_dir/project.json`` with its pattern files, edited with engine operations."""
    from os_optics.local.project_ops import update_project

    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for npy in Path(source_dir).glob("*.npy"):
        shutil.copyfile(npy, dest / npy.name)
    document = wc.read_json(Path(source_dir) / "project.json")
    if ops:
        document = update_project(document, ops).project
    (dest / "project.json").write_text(mp.project_text(document), encoding="utf-8")
    return dest / "project.json"


def analysis(run_dir, request):
    return mp.analysis_document(run_dir, DEVICE, request)


def quantity(document, quantity_id):
    return next(q for q in document["quantities"] if q["quantity_id"] == quantity_id)


def same_physics(a, b):
    return a["quantities"] == b["quantities"] and a["arrays"] == b["arrays"]


def arrival(run_dir, plane):
    """The one beam the trace sends to ``plane`` (direction, power_W, power_upper_bound_W), or None."""
    monitor = engine("results", "monitor", run_dir, plane)[1]
    rows = [a for a in monitor.get("arrivals") or () if a["beam"].get("power_W") or a.get("power_upper_bound_W")]
    if len(rows) != 1:
        return None
    return {"direction": rows[0]["beam"]["direction"], "power_W": rows[0]["beam"]["power_W"],
            "power_upper_bound_W": rows[0].get("power_upper_bound_W")}


def trace_bound(run_dir, plane):
    """The most power the trace lets reach ``plane``: its beams' stated powers or upper bounds (0 if none arrives)."""
    monitor = engine("results", "monitor", run_dir, plane)[1]
    return math.fsum(a["power_upper_bound_W"] if a.get("power_upper_bound_W") is not None else (a["beam"]["power_W"] or 0.0)
                     for a in monitor.get("arrivals") or ())


def collection(run_dir, plane):
    return analysis(run_dir, {"output": {"kind": "COLLECTION", "observation_id": plane}})


def far_field_of(document):
    """The collected power's state and the collection's far-field bound (arrays.collection.far_field): the most the
    straight projection may differ from Gaussian propagation, its limit and whether it holds."""
    entry = quantity(document, "collected_relative_power")
    far = ((document.get("arrays") or {}).get("collection") or {}).get("far_field") or {}
    return {"state": entry["state"], "reason": entry.get("reason"), "error_bound": far.get("error_bound"),
            "limit": far.get("limit"), "within": far.get("in_domain")}


def numbers_equal(a, b, tolerance=1e-9):
    """``a`` and ``b`` (parsed JSON) equal, numbers within ``tolerance``: the build check across platforms."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(numbers_equal(a[k], b[k], tolerance) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(numbers_equal(x, y, tolerance) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= tolerance
    return a == b


def rayleigh_mm():
    """The Rayleigh range of the beam leaving the device, independently: the 0.2 mm waist on the device stretched
    along the footprint axis by 1 / cos(24 deg) (the light leaving along the normal sees the footprint's width)."""
    lam = WAVELENGTH_NM * 1e-6
    w = WAIST_MM / math.cos(math.radians(AOI_DEG))
    return math.pi * w * w / lam


# ------------------------------------------------------------------------------------------------ checks

def check(out):
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError("choose a new or empty --out directory")
    checks = {}
    lam = WAVELENGTH_NM * 1e-6
    bound_W = POWER_W * FILL * REFLECTANCE

    build(out / "build")
    built, committed = (out / "build" / "project.json").read_bytes(), (HERE / "project.json").read_bytes()
    checks["build"] = {"bytes_equal": built == committed,
                       "numbers_equal": numbers_equal(json.loads(built), json.loads(committed))}
    checks["build"]["ok"] = checks["build"]["numbers_equal"]

    case = out / "stripes"
    case.mkdir(parents=True)
    shutil.copyfile(HERE / "project.json", case / "project.json")
    _entries, differences = cases.materialize_patterns(HERE, case)
    if differences:
        raise RuntimeError(f"regenerated pattern differs from project.json: {differences}")
    document = wc.read_json(case / "project.json")
    x, y, n, n_on, n_off = device_frame(document)
    d = np.asarray(INCOMING)
    local = np.array([[*x], [*y], [*n]])  # design -> device frame
    on_local, off_local = local @ reflect(d, n_on), local @ reflect(d, n_off)

    def clusters(rows):
        """Relative power of the lattice orders nearer the on direction and of those nearer the off one."""
        on = off = 0.0
        for r in rows:
            to_on = (r["alpha"] - on_local[0]) ** 2 + (r["beta"] - on_local[1]) ** 2
            to_off = (r["alpha"] - off_local[0]) ** 2 + (r["beta"] - off_local[1]) ** 2
            on, off = (on + r["relative_power"], off) if to_on < to_off else (on, off + r["relative_power"])
        return on, off

    uniform = {}
    for name, value, normal, plane, from_normal in (("all_on", "1", n_on, "ON", 0.0), ("all_off", "0", n_off, "OFF", 48.0)):
        directory = out / name
        edited_copy(case, directory, [{"op": "set_value", "address": f"components/{DEVICE}/modulator_pattern",
                                       "value": {"kind": "UNIFORM", "content": "BINARY", "value": value}}])
        run(directory / "project.json", directory / "RUN")
        beam = arrival(directory / "RUN", plane)
        expected = reflect(d, normal)
        rows = analysis(directory / "RUN", LATTICE)["arrays"]["orders"]["rows"]
        strongest = max(rows, key=lambda r: r["relative_power"])
        spec_local, expected_local = local @ reflect(d, n), local @ expected
        nearest = [round((expected_local[0] - spec_local[0]) / (lam / PITCH_MM)),
                   round((expected_local[1] - spec_local[1]) / (lam / PITCH_MM))]
        direction = np.asarray(beam["direction"]) if beam else np.zeros(3)
        uniform[name] = {"run_direction": direction.tolist(), "reference_direction": expected.tolist(),
                         "angle_to_reference_deg": angle_deg(direction, expected),
                         "angle_from_normal_deg": angle_deg(direction, n), "run_power_W": beam and beam["power_W"],
                         "run_power_upper_bound_W": beam and beam["power_upper_bound_W"],
                         "reference_upper_bound_W": bound_W,
                         "strongest_lattice_order": [strongest["p"], strongest["q"]], "nearest_lattice_order": nearest,
                         "strongest_lattice_order_relative_power": strongest["relative_power"]}
        uniform[name]["ok"] = (beam is not None and uniform[name]["angle_to_reference_deg"] < 1e-6
                               and abs(uniform[name]["angle_from_normal_deg"] - from_normal) < 1e-6
                               and beam["power_W"] is None and beam["power_upper_bound_W"] is not None
                               and abs(beam["power_upper_bound_W"] / bound_W - 1.0) < 1e-6
                               and uniform[name]["strongest_lattice_order"] == nearest)
    checks["uniform"] = {**uniform, "flat_reflection_deg": angle_deg(reflect(d, n), n),
                         "ok": all(u["ok"] for u in uniform.values())}

    # half on, half off: columns 0-959 (at -X) on, the beam centred on the boundary; all on and all off with the same
    # beam give the light that crosses into the other state's cluster without any split (the leakage)
    split = {}
    for name, pattern in (("half", {"kind": "binary-grating", "params": {"period_px": 1920}, "file_name": "dmd-half.npy"}),
                          ("all_on", {"kind": "uniform", "value": 1}), ("all_off", {"kind": "uniform", "value": 0})):
        project = edited_copy(case, out / f"split_{name}", [{"op": "set_value", "value": SPLIT_WAIST_MM,
                                                             "address": "components/LASER/source_model/waist_radius_mm"}])
        mp.set_pattern(project, DEVICE, pattern)
        run(project, project.parent / "RUN")
        table = analysis(project.parent / "RUN", SPLIT)
        split[name] = {"clusters": clusters(table["arrays"]["orders"]["rows"]),
                       "table_relative_power": quantity(table, "table_relative_power")["value"]}
    on_cluster, off_cluster = split["half"]["clusters"]
    leakage = max(split["all_on"]["clusters"][1], split["all_off"]["clusters"][0])
    checks["split"] = {"beam_waist_mm": SPLIT_WAIST_MM, "on_cluster": on_cluster, "off_cluster": off_cluster,
                       "reference_each": 0.5 * FILL, "uniform_leakage": leakage, "on_over_off": on_cluster / off_cluster,
                       "runs": split}
    checks["split"]["ok"] = (leakage < 0.01 and abs(on_cluster - 0.5 * FILL) <= leakage
                             and abs(off_cluster - 0.5 * FILL) <= leakage
                             and all(abs(v["table_relative_power"] / FILL - 1.0) < 1e-3 for v in split.values()))

    manifest, summary = run(case / "project.json", case / "RUN")
    targets = {t["target_id"]: t.get("assessment") for t in summary["targets"]}
    orders = analysis(case / "RUN", ORDERS)
    rows = {(r["p"], r["q"]): r for r in orders["arrays"]["orders"]["rows"]}
    states = (np.arange(PERIOD_PX) < PERIOD_PX // 2).astype(int)
    reference, grating, _spec = orders_reference(local @ d, states)
    top = sorted(reference, key=lambda k: -reference[k])[:10]
    table = [{"p": p, "q": q, "relative_power": rows[(p, q)]["relative_power"], "reference": reference[(p, q)],
              "relative_difference": rows[(p, q)]["relative_power"] / reference[(p, q)] - 1.0,
              "alpha": rows[(p, q)]["alpha"], "beta": rows[(p, q)]["beta"], "grating_alpha": grating[(p, q)][0],
              "grating_beta": grating[(p, q)][1]} for p, q in top]
    kit = mp.analyze(case / "RUN", DEVICE, ORDERS, top=3)["summary"]
    checks["orders"] = {"targets": targets, "rows": table, "kit_top_orders": [[o["p"], o["q"]] for o in kit["orders"]],
                        "table_relative_power": quantity(orders, "table_relative_power")["value"],
                        "table_power_W": quantity(orders, "table_power_W")}
    checks["orders"]["ok"] = (all(abs(r["alpha"] - r["grating_alpha"]) < 1e-9 and abs(r["beta"] - r["grating_beta"]) < 1e-9
                                  and abs(r["relative_difference"]) < 0.01 for r in table)
                              and checks["orders"]["kit_top_orders"] == [[r["p"], r["q"]] for r in table[:3]]
                              and set(targets.values()) == {"MET"})

    p0, q0 = top[0]
    direction = {}
    for key, (p, q) in (("order", (p0, q0)), ("next", (p0 + 1, q0))):
        a_, b_ = grating[(p, q)]
        local_dir = np.array([a_, b_, math.sqrt(1.0 - a_ * a_ - b_ * b_)])
        direction[key] = local_dir[0] * x + local_dir[1] * y + local_dir[2] * n
    centre = FAR_MM * direction["order"]
    hit_next = direction["next"] * FAR_MM / float(np.dot(direction["next"], direction["order"]))
    collect = edited_copy(case, out / "collect", [{"op": "add_observation", "observation": {
        "observation_id": "C", "aperture": {"shape": "circle", "radius_mm": COLLECT_RADIUS_MM},
        "pose": plane_pose(centre, direction["order"], x)}}])
    scan = []
    for fraction in (0.0, 0.5, 1.0):
        position = centre + fraction * (hit_next - centre)
        directory = out / f"collect_{fraction:.1f}"
        edited_copy(collect.parent, directory, [{"op": "set_observation_pose", "observation_id": "C",
                                                 "position_mm": [float(v) for v in position]}])
        run(directory / "project.json", directory / "RUN")
        collected = collection(directory / "RUN", "C")
        scan.append({"fraction_to_next_order": fraction, "offset_mm": float(np.linalg.norm(position - centre)),
                     "collected_relative_power": quantity(collected, "collected_relative_power")["value"],
                     "collected_power_W": {k: quantity(collected, "collected_power_W").get(k) for k in ("state", "value")},
                     "far_field": far_field_of(collected)})
    near = edited_copy(collect.parent, out / "collect_near", [
        {"op": "set_observation_pose", "observation_id": "C", "position_mm": [float(v) for v in NEAR_MM * direction["order"]]},
        {"op": "set_observation", "observation_id": "C", "changes": {"aperture": {"shape": "circle", "radius_mm": NEAR_RADIUS_MM}}}])
    run(near, near.parent / "RUN")
    near_field = far_field_of(collection(near.parent / "RUN", "C"))
    blocked = edited_copy(collect.parent, out / "collect_blocked", [{"op": "add_observation", "observation": {
        "observation_id": "B", "absorbing": True, "aperture": {"shape": "circle", "radius_mm": 5.0},
        "pose": plane_pose(0.5 * centre, direction["order"], x)}}])
    run(blocked, blocked.parent / "RUN")
    try:
        collection(blocked.parent / "RUN", "C")
        obstructed = None
    except wc.WorkflowError as exc:
        obstructed = exc.code
    order_power, next_power = rows[(p0, q0)]["relative_power"], rows[(p0 + 1, q0)]["relative_power"]
    checks["collection"] = {"order": [p0, q0], "order_relative_power": order_power, "next_order_relative_power": next_power,
                            "aperture_radius_mm": COLLECT_RADIUS_MM, "distance_mm": FAR_MM,
                            "rayleigh_range_mm": rayleigh_mm(), "distance_over_rayleigh_range": FAR_MM / rayleigh_mm(),
                            "scan": scan, "near": {"distance_mm": NEAR_MM, "aperture_radius_mm": NEAR_RADIUS_MM, **near_field},
                            "obstructed": obstructed}
    checks["collection"]["ok"] = (FAR_MM > 10.0 * rayleigh_mm()
                                  and abs(scan[0]["collected_relative_power"] / order_power - 1.0) < 1e-3
                                  and scan[1]["collected_relative_power"] < 1e-3 * order_power
                                  and abs(scan[2]["collected_relative_power"] / next_power - 1.0) < 1e-3
                                  and all(e["collected_power_W"]["state"] == "KNOWN" and e["far_field"]["within"] is True
                                          and e["far_field"]["state"] == "KNOWN" for e in scan)
                                  and near_field["state"] == "OUT_OF_MODEL_SCOPE"
                                  and near_field["reason"] == "COLLECTION_NOT_FAR_FIELD" and near_field["within"] is False
                                  and obstructed == "MODULATOR_FIELD_COLLECTION_OBSTRUCTED")

    # the trace's bounds on ON / OFF against the diffraction analysis: the planes moved along their axes into the far
    # field with the same angular radius (the bounds are the trace's beams, the same at any distance along them)
    planes = {"near": {}}
    for name, source_dir in (("all_on", out / "all_on"), ("all_off", out / "all_off"), ("stripes", case)):
        ops = []
        for plane in ("ON", "OFF"):
            normal = n_on if plane == "ON" else n_off
            ops += [{"op": "set_observation_pose", "observation_id": plane,
                     "position_mm": [float(v) for v in FAR_MM * reflect(d, normal)]},
                    {"op": "set_observation", "observation_id": plane,
                     "changes": {"aperture": {"shape": "circle", "radius_mm": PLANE_RADIUS_MM * FAR_MM / DISTANCE_MM}}}]
        far = edited_copy(source_dir, out / f"planes_{name}", ops)
        run(far, far.parent / "RUN")
        planes[name] = {}
        for plane in ("ON", "OFF"):
            collected = collection(far.parent / "RUN", plane)
            power = quantity(collected, "collected_power_W")
            bound = trace_bound(far.parent / "RUN", plane)
            planes[name][plane] = {"trace_upper_bound_W": bound, "near_trace_upper_bound_W": trace_bound(source_dir / "RUN", plane),
                                   "collected_power_W": power["value"], "collected_state": power["state"],
                                   "collected_relative_power": quantity(collected, "collected_relative_power")["value"],
                                   "far_field": far_field_of(collected)}
            # within the bound of the beam the trace sends there; where it sends none, only lattice side lobes the
            # trace does not follow (part of the light it leaves without a stated fate): below 1e-6 of the light
            within = (power["value"] <= bound * (1.0 + 1e-9) if bound > 0.0
                      else planes[name][plane]["collected_relative_power"] < 1e-6)
            planes[name][plane]["ok"] = (power["state"] == "KNOWN" and planes[name][plane]["far_field"]["within"] is True
                                         and bound == planes[name][plane]["near_trace_upper_bound_W"] and within)
        planes["near"][name] = far_field_of(collection(source_dir / "RUN", "ON"))
    checks["planes"] = {**planes, "ok": all(e["ok"] for k, v in planes.items() if k != "near" for e in v.values())
                        and all(v["state"] == "OUT_OF_MODEL_SCOPE" and v["reason"] == "COLLECTION_NOT_FAR_FIELD"
                                for v in planes["near"].values())}

    bare = edited_copy(case, out / "no_reflectance", [{"op": "set_value", "address": "optical_models/dmd/model/mirror_reflectance",
                                                       "value": None}])
    _, bare_summary = run(bare, bare.parent / "RUN")
    bare_orders = analysis(bare.parent / "RUN", ORDERS)
    bounded, known = quantity(bare_orders, "table_power_W"), quantity(orders, "table_power_W")
    checks["reflectance"] = {"relative_equal": [r["relative_power"] for r in bare_orders["arrays"]["orders"]["rows"]]
                             == [r["relative_power"] for r in orders["arrays"]["orders"]["rows"]],
                             "table_power_W": {k: bounded.get(k) for k in ("state", "reason", "value", "interval")},
                             "with_reflectance_table_power_W": known["value"],
                             "targets": {t["target_id"]: t.get("assessment") for t in bare_summary["targets"]}}
    checks["reflectance"]["ok"] = (checks["reflectance"]["relative_equal"] and bounded["state"] == "BOUNDED"
                                   and bounded.get("reason") == "REFLECTANCE_NOT_STATED" and bounded["value"] is None
                                   and abs(bounded["interval"]["upper"] * REFLECTANCE / known["value"] - 1.0) < 1e-9)

    again, _ = run(case / "RUN" / "project.json", case / "RUN_AGAIN")
    rerun = analysis(case / "RUN_AGAIN", ORDERS)
    checks["rerun"] = {"engine_input_hash_equal": again["engine_run"]["input_hash"] == manifest["engine_run"]["input_hash"],
                       "result_hash_equal": again["engine_run"]["result_hash"] == manifest["engine_run"]["result_hash"],
                       "analysis_identity_equal": rerun["identity"]["physical"] == orders["identity"]["physical"],
                       "analysis_equal": same_physics(rerun, orders)}
    checks["rerun"]["ok"] = all(checks["rerun"].values())

    catalog = out / "test-catalog.json"
    wc.write_json(catalog, mp.test_catalog([PROFILE]))
    sku = mp.TEST_PRODUCTS[PROFILE]
    switched = edited_copy(case, out / "catalog", [{"op": "set_component_product", "instance_id": DEVICE,
                                                     "optical_sku": sku, "catalog_version": mp.TEST_CATALOG_VERSION}])
    catalog_manifest, catalog_summary = run(switched, switched.parent / "RUN", "--catalog", catalog)
    catalog_orders = analysis(switched.parent / "RUN", ORDERS)
    budgets = [engine("results", "power-budget", r)[1]["lines"] for r in (case / "RUN", switched.parent / "RUN")]
    models = [next(m for m in doc["element_models"] if m["instance_id"] == DEVICE) for doc in (manifest, catalog_manifest)]
    checks["catalog"] = {"analysis_equal": same_physics(catalog_orders, orders), "power_budget_equal": budgets[0] == budgets[1],
                         "targets_equal": {t["target_id"]: t.get("assessment") for t in catalog_summary["targets"]} == targets,
                         "declared": {"element_model": models[0], "simulated_parts": manifest["simulated_parts"]},
                         "catalog": {"element_model": models[1], "simulated_parts": catalog_manifest["simulated_parts"]}}
    checks["catalog"]["ok"] = (checks["catalog"]["analysis_equal"] and checks["catalog"]["power_budget_equal"]
                               and checks["catalog"]["targets_equal"] and models[1].get("optical_sku") == sku
                               and manifest["simulated_parts"] == []
                               and [p["optical_sku"] for p in catalog_manifest["simulated_parts"]] == [sku])
    status = "PASS" if all(c["ok"] for c in checks.values()) else "FAIL"
    return {"status": status, "case": "dmd-diffraction-orders", "checks": checks}


# ------------------------------------------------------------------------------------------------ figure

def figure(out, png, language="en"):
    """The order map of the stripes: each order's relative power at its direction cosines, the reference's circles."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out = Path(out)
    case = out / "stripes"
    if not (case / "RUN" / "manifest.json").is_file():
        case.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE / "project.json", case / "project.json")
        cases.materialize_patterns(HERE, case)
        run(case / "project.json", case / "RUN")
    rows = analysis(case / "RUN", ORDERS)["arrays"]["orders"]["rows"]
    x, y, n, _on, _off = device_frame(wc.read_json(case / "project.json"))
    reference, grating, _spec = orders_reference(np.array([[*x], [*y], [*n]]) @ np.asarray(INCOMING),
                                                 (np.arange(PERIOD_PX) < PERIOD_PX // 2).astype(int))
    shown = [r for r in rows if r["propagating"] and r["relative_power"] > 1e-5]
    zh = language == "zh-CN"
    if zh:
        plt.rcParams["font.sans-serif"] = ["Noto Sans CJK SC", "Noto Sans CJK JP", "DejaVu Sans"]
    fig, ax = plt.subplots(figsize=(6.0, 4.2), dpi=110, layout="constrained")
    power = np.array([r["relative_power"] for r in shown])
    dots = ax.scatter([r["alpha"] for r in shown], [r["beta"] for r in shown], c=np.log10(power), s=8 + 400 * power / power.max(),
                      cmap="viridis", label="引擎级次" if zh else "engine orders")
    top = sorted(reference, key=lambda k: -reference[k])[:10]
    ax.scatter([grating[k][0] for k in top], [grating[k][1] for k in top], s=[8 + 400 * reference[k] / power.max() for k in top],
               facecolors="none", edgecolors="#d62728", lw=0.8, label="独立参照（前 10）" if zh else "independent reference (top 10)")
    ax.plot([0.0], [0.0], "+", color="k", ms=10, label="器件法线（ON）" if zh else "device normal (ON)")
    ax.set_xlabel("α (器件 +X 方向余弦)" if zh else "α (direction cosine along device +X)")
    ax.set_ylabel("β (器件 +Y 方向余弦)" if zh else "β (direction cosine along device +Y)")
    ax.set_title("8 列条纹（4 开 4 关）的衍射级次" if zh else "Orders of 8-column stripes (4 on, 4 off)", fontsize=10)
    ax.set_aspect("equal")
    ax.legend(loc="lower left", fontsize=7)
    fig.colorbar(dots, ax=ax, label="log10 相对功率" if zh else "log10 relative power")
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
        placed = build(args.out)
        document = {"status": "PASS", "project": (Path(args.out) / "project.json").as_posix(),
                    "modulator_pattern": placed["modulator_pattern"], "mirror_directions": placed["mirror_directions"]}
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
