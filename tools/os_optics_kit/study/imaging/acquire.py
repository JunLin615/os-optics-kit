"""Turn a public Engine sensor-imaging report into a common-plane receipt. No optics are computed here.

The Engine traces the assembly, integrates the pupils and adds the colours. This module sends it a JSON request, checks that
the report answers that request in the same frames, and renames the quantities. ``measurement.consume`` then checks the
receipt by value, as for any other producer. A quantity the Engine withholds never gets a number here.
"""
from __future__ import annotations

from importlib.metadata import distribution
import json
import math
from pathlib import Path
import time
from typing import Any
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

from ... import workflow_common as wc
from ...design_scope import guard_delivery
from .measurement import producer
from .profile import require

SCHEMA = ("os-optics.sensor-imaging", "1.0")
#: Engine loss reasons that are established physics. Any other reason leaves the reading unresolved.
LOST = {"OUTSIDE_CLEAR_APERTURE": "clipped", "OCCULTED": "occulted", "MISSED_ELEMENT": "missed",
        "TOTAL_INTERNAL_REFLECTION": "total_internal_reflection", "TURNED_BACK": "turned_back"}
#: Refusals that name a limit of the Engine model or its data. Any other refusal is an execution error.
SCOPE = {"SEQUENTIAL_OUT_OF_SCOPE", "MATERIAL_OUT_OF_RANGE"}
AXES = ("meridional", "sagittal")


class _Withheld(Exception):
    """The Engine gives no usable number. ``status`` is the receipt status that says why."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status


def installed_producer(revision: str) -> dict:
    """Identify an Engine installed from a local source wheel, after comparing the installed files with that wheel.

    The caller states the Git revision the wheel was built from. A wheel does not record it."""
    dist = distribution("os-optics")
    url = urlsplit(json.loads(dist.read_text("direct_url.json") or "{}").get("url", ""))
    require(url.scheme == "file" and url.path.endswith(".whl"),
            "use an isolated environment with a local Engine source wheel")
    path = Path(unquote(url.path))
    with ZipFile(path) as archive:
        for name in archive.namelist():
            if name.startswith("os_optics/") and not name.endswith("/"):
                require(archive.read(name) == Path(str(dist.locate_file(name))).read_bytes(),
                        "installed Engine differs from its wheel", file=name)
    return producer("engine", wc.engine_identity()["engine_build_id"], revision, wheel_sha256=wc.sha256_file(path))


def supported() -> bool:
    """Whether the installed Engine has the public report this module reads."""
    from os_optics.local import json_api

    return hasattr(json_api, "sensor_imaging")


def engine_request(sample: dict) -> dict:
    """The Engine request for one Kit request: one sensor position and one pupil density, with each colour's terms."""
    spec = sample["labels"]["imaging"]
    p, plane = spec["profile"], spec["sensor"]
    rows = []
    for field in spec["fields"]:
        # The axial axes are the sensor's own u and v. Off axis they follow the field's azimuth in the design frame.
        azimuth = field["azimuth_deg"] if field["r"] else math.degrees(math.atan2(plane["u"][1], plane["u"][0]))
        rows.append({"field_id": field["id"], "angle_deg": math.degrees(field["theta_rad"]), "azimuth_deg": azimuth})
    return {"schema_version": "1.0", "observation_id": plane["id"],
            "spectrum": [{"wavelength_nm": nm, "weight": w}
                         for nm, w in zip(p["wavelengths_nm"], p["incident_weights"], strict=True)],
            "reference_wavelength_nm": p["chief_nm"], "optical_axis": [0, 0, 1], "azimuth_axis": [1, 0, 0],
            "fields": rows, "frequencies_cyc_per_mm": [p["frequency_cyc_per_mm"]],
            "pupil_samples": [spec["pupil_samples"]], "colour_evidence": True,
            # Required by the Engine and without effect at one density. Kit compares the densities itself.
            "convergence": {"mtf_absolute": 0.005, "relative_illumination_absolute": 0.01}}


def _near(a: Any, b: Any, tolerance: float = 1e-9) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= tolerance for x, y in zip(a, b))


def _stated(quantity: dict, name: str) -> Any:
    if quantity["status"] != "MODELED":
        raise _Withheld("UNSUPPORTED" if quantity["cause"] == "MODEL" else "UNKNOWN",
                        f"{name}: {quantity['reason']}: {quantity['message']}")
    return quantity["value"]


def _density(quantity: dict, samples: int) -> float:
    """The combined number the Engine computed at this density. One density alone never has the status MODELED."""
    numerical = quantity.get("numerical") or {}
    if numerical.get("pupil_samples") != [samples] or numerical["values"][0] is None:
        raise _Withheld("UNSUPPORTED" if quantity.get("cause") == "MODEL" else "UNKNOWN",
                        f"{quantity.get('reason')}: {quantity.get('message')}")
    return numerical["values"][0]


def _blocked(report: dict) -> dict | None:
    """A field whose every colour the Engine proves dark, with the bodies that stop it."""
    for field in report["fields"]:
        for trace in field["traces"]:
            if trace["status"] == "BLOCKED":
                shares: dict[str, float] = {}
                for colour in trace["colours"]:
                    for name, share in colour["blocked_by"].items():
                        shares[name] = max(share, shares.get(name, 0.0))
                largest = max(sorted(shares), key=shares.__getitem__)
                return {"kind": "INDEPENDENT_PHYSICAL_VETO", "field": field["field_id"], "surface": largest,
                        "evidence": "Engine FIELD_BLOCKED for every colour. Largest share of launch cells stopped by each "
                                    "body: " + ", ".join(f"{k} {v:.6g}" for k, v in sorted(shares.items()))}
    return None


def _row(field: dict, traced: dict, seen: dict, spec: dict) -> dict:
    """One field in the Kit's axes. A reversed axis conjugates the transfer and leaves its modulus."""
    samples, plane, name = spec["pupil_samples"], spec["sensor"], field["id"]
    require(traced["field_id"] == seen["field_id"] == name and _near(traced["direction"], field["direction"]),
            "Engine field differs from the request", field=name)
    signs = []
    for own, key in zip(field["basis_uv"], ("meridional_axis_uv", "sagittal_axis_uv"), strict=True):
        sign = 1 if _near(traced[key], own) else -1
        require(_near([sign * v for v in traced[key]], own), "Engine axes differ from the request", field=name)
        signs.append(sign)
    chief = _stated(seen["chief_ray"], f"{name} chief ray")
    (level,), (entry,) = seen["levels"], seen["mtf"]
    require(level["pupil_samples"] == samples and entry["frequency_cyc_per_mm"] == spec["profile"]["frequency_cyc_per_mm"],
            "Engine density or frequency differs from the request", field=name)
    lines, lost = [], dict.fromkeys(sorted(set(LOST.values())), 0)
    for colour in level["colours"]:
        for missing in sorted(colour["unavailable"], key=lambda m: m["cause"] != "MODEL"):
            raise _Withheld("UNSUPPORTED" if missing["cause"] == "MODEL" else "UNKNOWN",
                            f"{name} {colour['wavelength_nm']:g} nm {missing['quantity']}: "
                            f"{missing['reason']}: {missing['message']}")
        for loss in colour["rays"]["lost"]:
            if loss["reason"] not in LOST:
                raise _Withheld("UNKNOWN", f"{name}: unresolved rays: {loss['reason']} at {loss['at']}")
            lost[LOST[loss["reason"]]] += loss["rays"]
        (transfer,) = colour["transfer"]
        pairs = [transfer[axis] for axis in AXES]
        lines.append({"wavelength_nm": colour["wavelength_nm"], "dc": colour["transmitted_dc"],
                      "transmitted_mm2": colour["transmitted_dc_mm2"], "origin_uv_mm": [0, 0],
                      "projected_sr": colour["projected_sr"],
                      "otf": None if None in pairs else [[re, sign * im] for sign, (re, im) in zip(signs, pairs)]})
    # Zero by convention on the axis, where the Engine leaves the ratio undefined.
    distortion = 0.0
    if field["r"]:
        _stated(seen["distortion"]["measured_focal_length"], f"{name} distortion")
        distortion = seen["distortion"]["measured_focal_length"]["magnitude"]
    return {"id": name, "basis_uv": field["basis_uv"], "direction": traced["direction"], "chief_uv_mm": chief,
            "point_xyz_mm": [o + chief[0] * u + chief[1] * v
                             for o, u, v in zip(plane["origin_mm"], plane["u"], plane["v"], strict=True)],
            "lines": lines, "mtf": [_density(entry[axis], samples) for axis in AXES],
            "relative_illumination": _density(seen["relative_illumination"], samples),
            "distortion": distortion, "lost_rays": {k: n for k, n in lost.items() if n}}


def receipt(sample: dict, report: dict, seconds: float) -> dict:
    """Map one Engine report to the receipt of ``sample``. Raises for a report that answers another request."""
    spec = sample["labels"]["imaging"]
    plane = spec["sensor"]
    base = {**{k: spec[k] for k in ("api", "model", "producer", "units", "pupil_samples")},
            "request_hash": sample["request_hash"], "seconds": seconds}
    if not report.get("ok"):
        error = report["error"]
        text = error.get("message") or "; ".join(f"{p['code']}: {p['message']}" for p in error.get("problems", []))
        status = "UNSUPPORTED" if error["code"] in SCOPE else "EXECUTION_ERROR"
        return {**base, "status": status, "reason": f"{error['code']}: {text}"}
    require((report["schema"], report["schema_version"]) == SCHEMA, "unknown Engine report version")
    require(report["model"]["throughput"] == {"interfaces": True, "bulk": True, "clipping": True},
            "Engine report leaves out losses")
    sensor = report["sensor"]
    require(_near(sensor["origin_mm"], plane["origin_mm"]) and _near(sensor["u_axis"], plane["u"])
            and _near(sensor["v_axis"], plane["v"]), "Engine sensor frame differs from the request")
    (position,) = report["positions"]
    require(position["sensor_shift_mm"] == 0 and [r["field_id"] for r in report["fields"]] ==
            [r["field_id"] for r in position["fields"]] == [f["id"] for f in spec["fields"]],
            "Engine fields or sensor position differ from the request")
    proof = _blocked(report)
    if proof is not None:
        return {**base, "status": "OBSTRUCTED", "reason": f"{proof['field']}: FIELD_BLOCKED at {proof['surface']}",
                "proof": proof}
    try:
        return {**base, "status": "MEASURED", "sensor": plane, "chief_nm": report["sensor_request"]["reference_wavelength_nm"],
                "f_eff_mm": _stated(report["focal_length"], "focal length"),
                "f_number": _stated(report["f_number"], "F-number"), "incident_area_mm2": report["incident_area_mm2"],
                "fields": [_row(*rows, spec) for rows in zip(spec["fields"], report["fields"], position["fields"], strict=True)]}
    except _Withheld as exc:
        return {**base, "status": exc.status, "reason": str(exc)}


def measure(sample: dict) -> dict:
    """Measure one request with the installed Engine. The request must name this Engine build as its producer."""
    guard_delivery("measure")
    from os_optics.local import json_api

    source = sample["labels"]["imaging"]["producer"]
    build = wc.engine_identity()["engine_build_id"]
    require(source["kind"] == "engine" and source["name"] == build, "the request names a different producer",
            requested=source["name"], installed=build)
    if not supported():
        spec = sample["labels"]["imaging"]
        return {**{k: spec[k] for k in ("api", "model", "producer", "units", "pupil_samples")},
                "request_hash": sample["request_hash"], "seconds": 0.0, "status": "UNSUPPORTED",
                "reason": "this Engine has no public sensor-imaging report"}
    start = time.perf_counter()
    report = json_api.sensor_imaging(sample["project"], engine_request(sample))
    return receipt(sample, report, time.perf_counter() - start)
