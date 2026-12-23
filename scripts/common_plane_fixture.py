"""Artificial common-plane receipts for orchestration tests only. No ray or pupil model."""
from __future__ import annotations

import math
from pathlib import Path

from os_optics_kit import workflow_common as wc
from os_optics_kit.study.imaging.measurement import producer

FIXTURE = wc.read_json(Path(__file__).resolve().parents[1] / "docs/farema/optics/j1-v1.json")
SYNTHETIC = producer("synthetic", FIXTURE["schema"], "1")


def envelope(sample, status="MEASURED", **diagnostics):
    spec = sample["labels"]["imaging"]
    assert spec["producer"] == SYNTHETIC
    return {**{k: spec[k] for k in ("api", "model", "producer", "units", "pupil_samples")},
            "request_hash": sample["request_hash"], "status": status, "seconds": 0.0, **diagnostics}


def measured(sample, *, rotation_deg=0, mtf=None, equal_dc=False, illumination_delta=0.0):
    """An arbitrary field table with independently specified coordinates, spectral data and MTFs."""
    spec = sample["labels"]["imaging"]
    p, sensor = spec["profile"], spec["sensor"]
    f = FIXTURE
    if p["task"] == f["probe_overrides"]["task"]:
        f = {**f, **f["probe_readings"]}
    rows = []
    for field in spec["fields"]:
        r, angle = field["r"], math.radians(field["azimuth_deg"] - rotation_deg)
        modulation = f["azimuthal_modulation"] * math.cos(angle) * r
        ratio = 1 - (1 - f["edge_fraction"]) * r + modulation + (illumination_delta if r else 0)
        distortion = f["distortion_amplitude"] * r * math.sin(angle)
        ideal = f["f_eff_mm"] * math.tan(field["theta_rad"])
        chief = [v + a * ideal * (1 + distortion) for v, a in zip(f["axis_uv_mm"], field["basis_uv"][0])]
        point = [o + u * chief[0] + v * chief[1] for o, u, v in zip(sensor["origin_mm"], sensor["u"], sensor["v"])]
        pair = [f["expected_equal_dc" if equal_dc else "expected_mtf"], 0.4 + modulation]
        if mtf is not None:
            pair = mtf(field) if callable(mtf) else list(mtf)
        lines = []
        for j, nm in enumerate(p["wavelengths_nm"]):
            # A different spectrum at the edge. A weighted mean of the line ratios would be wrong.
            change = r * (0.01, -0.005, 0)[j]
            dc = 1 if equal_dc else f["dc"][j]
            lines.append({"wavelength_nm": nm, "dc": dc, "transmitted_mm2": dc * f["incident_area_mm2"], "origin_uv_mm": [0, 0],
                          "projected_sr": ratio * f["projected_sr_axis"][j] + change,
                          "otf": [[pair[0] if mtf is not None else f["otf_real"][j], 0], [pair[1], 0]]})
        rows.append({**{k: field[k] for k in ("id", "basis_uv", "direction")}, "chief_uv_mm": chief,
                     "point_xyz_mm": point, "distortion": abs(distortion), "relative_illumination": ratio,
                     "lines": lines, "mtf": pair, "lost_rays": {"clipped": 1 if r else 0}})
    return envelope(sample, f_eff_mm=f["f_eff_mm"], f_number=f["f_number"], chief_nm=p["chief_nm"],
                    sensor=sensor, fields=rows,
                    **({"first_order": spec["first_order"]["definition"]} if "first_order" in spec else {}))


def nested(profile, table, n, *, curve=None):
    """Lightweight scalar fixture for paired comparison arithmetic. No assembly or optical work."""
    from os_optics_kit.study.imaging.assemblies import sample_id
    from os_optics_kit.study.imaging.focus import offsets
    from os_optics_kit.study.imaging.grids import SCHEMA

    sig = wc.canonical_digest(profile)
    designs = []
    moves = offsets(profile["half_stroke_um"], n)
    for i in range(profile["grid"]["designs"]):
        key = wc.canonical_digest(["artificial-design", i])
        identity = {"key": key, "profile_sha256": sig, "producer": SYNTHETIC,
                    "catalog": {"version": "synthetic"}, "ordinals": {"group": 1}}
        nominal = {**identity, "sample_id": "nominal", "assembly_sha256": wc.canonical_digest([key, "nominal"]),
                   "shift_mm": 0, "min_mtf": .48, "admissible": "PASS", "outcome": "PASS", "reason": None,
                   "ttl_mm": "85", "rear_mm": "18"}
        units = []
        for j in range(table["count"]):
            sample = sample_id(table, j)
            unit = {**identity, "sample_id": sample, "assembly_sha256": wc.canonical_digest([key, sample])}
            positions = []
            for move in moves:
                value = .4 if j < profile["min_passes"] else .15
                if curve:
                    value = curve(i, j, move, value)
                reason = None if value is not None and value >= profile["base_min_mtf"] else "MTF"
                positions.append({**unit, "shift_mm": move, "ttl_mm": 85 + move, "rear_mm": 18 + move,
                                  "min_mtf": value, "admissible": "UNKNOWN" if value is None else "PASS",
                                  "outcome": "UNKNOWN" if value is None else "FAIL" if reason else "PASS",
                                  "reason": reason})
            units.append({"unit": j, "positions": positions})
        designs.append({"nominal": nominal, "units": units, "ordinals": identity["ordinals"]})
    return {"schema": SCHEMA, "producer": SYNTHETIC, "batch": table, "n": n, "designs": designs}
