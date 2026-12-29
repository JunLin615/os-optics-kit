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
from urllib.parse import urlsplit
from urllib.request import url2pathname
from zipfile import ZipFile

from ... import workflow_common as wc
from ...design_scope import guard_delivery
from .measurement import UNIT_MODULUS, producer
from .profile import require

SCHEMA = ("os-optics.sensor-imaging", "1.0")
#: Engine loss reasons that are established physics. Any other reason leaves the reading unresolved.
LOST = {"OUTSIDE_CLEAR_APERTURE": "clipped", "OCCULTED": "occulted", "MISSED_ELEMENT": "missed",
        "TOTAL_INTERNAL_REFLECTION": "total_internal_reflection", "TURNED_BACK": "turned_back"}
#: Refusals that name a limit of the Engine model or its data. Any other refusal is an execution error.
SCOPE = {"SEQUENTIAL_OUT_OF_SCOPE", "MATERIAL_OUT_OF_RANGE"}
AXES = ("meridional", "sagittal")
#: The most sensor positions that ``focus`` puts in one Engine request. An interrupted search loses the request that was
#: running, and a longer one would save little more time.
TOGETHER = 8


class _Withheld(Exception):
    """The Engine gives no usable number. ``status`` is the receipt status that says why."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status


def installed_producer(revision: str, wheel: str | Path | None = None) -> dict:
    """Identify the installed Engine by its wheel, after comparing every installed file with that wheel.

    ``wheel`` defaults to the local file the Engine was installed from. The caller states the Git revision the wheel
    was built from. A wheel does not record it."""
    dist = distribution("os-optics")
    if wheel is None:
        url = urlsplit(json.loads(dist.read_text("direct_url.json") or "{}").get("url", ""))
        require(url.scheme == "file" and url.netloc.lower() in ("", "localhost") and url.path.endswith(".whl"),
                "the Engine was not installed from a local wheel, so name its wheel file")
        wheel = url2pathname(url.path)
    path = Path(wheel)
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


def _losses(profile: dict) -> dict:
    return profile.get("losses", {"interfaces": True, "bulk": True})


def _stop(project: dict) -> dict:
    """The stop the Project names. A stop on a lens surface has to be named to the Engine. It finds an iris itself."""
    name = project.get("system_aperture", {}).get("stop_surface_id")
    return {"stop_surface_id": name} if name is not None else {}


def engine_request(sample: dict, *, focal_length_mm: float | None = None, shifts_mm: list[float] | None = None) -> dict:
    """The Engine request for one Kit request: one sensor position and one pupil density, with each colour's terms.

    ``focal_length_mm`` is the centered system's, when the profile measures distortion against that one. ``shifts_mm`` asks
    for several sensor positions instead, counted from the one of ``sample``."""
    spec = sample["labels"]["imaging"]
    p, plane = spec["profile"], spec["sensor"]
    rows = []
    for field in spec["fields"]:
        # The axial axes are the sensor's own u and v. Off axis they follow the field's azimuth in the design frame.
        azimuth = field["azimuth_deg"] if field["r"] else math.degrees(math.atan2(plane["u"][1], plane["u"][0]))
        rows.append({"field_id": field["id"], "angle_deg": math.degrees(field["theta_rad"]), "azimuth_deg": azimuth})
    return {"schema_version": "1.0", "observation_id": plane["id"],
            "spectrum": [{"wavelength_nm": nm, "weight": w}
                         for nm, w in zip(p["wavelengths_nm"], p["incident_weights"], strict=True) if w],
            "reference_wavelength_nm": p["chief_nm"], "optical_axis": [0, 0, 1], "azimuth_axis": [1, 0, 0],
            "fields": rows, "frequencies_cyc_per_mm": [p["frequency_cyc_per_mm"]],
            # One density and no tolerance: the Engine reports the reading. Kit compares densities when asked to.
            "pupil_samples": [spec["pupil_samples"]], "colour_evidence": True,
            "interface_loss": _losses(p)["interfaces"], "bulk_loss": _losses(p)["bulk"], **_stop(sample["project"]),
            **({} if focal_length_mm is None else {"prescribed_focal_length_mm": focal_length_mm}),
            **({} if shifts_mm is None else {"sensor_shifts_mm": shifts_mm})}


def centered_request(sample: dict) -> dict:
    """Focal length and F-number of the centered system. Both come from traced rays near the axis and at the stop's rim,
    so no transfer, illumination or pupil density enters."""
    full = engine_request(sample)
    keep = ("schema_version", "observation_id", "spectrum", "reference_wavelength_nm", "optical_axis", "azimuth_axis",
            "interface_loss", "bulk_loss", "stop_surface_id")
    return {**{k: full[k] for k in keep if k in full}, "fields": full["fields"][:1], "mtf": False, "relative_illumination": False,
            "pupil_samples": [16]}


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


def _blocked(report: dict, shift_mm: float) -> dict | None:
    """A field whose every colour the Engine proves dark at this sensor position, with the bodies that stop it."""
    for field in report["fields"]:
        for trace in field["traces"]:
            if trace["status"] == "BLOCKED" and shift_mm in trace["sensor_shifts_mm"]:
                shares: dict[str, float] = {}
                for colour in trace["colours"]:
                    for name, share in colour["blocked_by"].items():
                        shares[name] = max(share, shares.get(name, 0.0))
                largest = max(sorted(shares), key=shares.__getitem__)
                return {"kind": "INDEPENDENT_PHYSICAL_VETO", "field": field["field_id"], "surface": largest,
                        "evidence": "Engine FIELD_BLOCKED for every colour. Largest share of launch cells stopped by each "
                                    "body: " + ", ".join(f"{k} {v:.6g}" for k, v in sorted(shares.items()))}
    return None


def _row(field: dict, traced: dict, seen: dict, spec: dict, reference: str) -> dict:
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
        largest = max((math.hypot(*pair) for pair in pairs if pair is not None), default=0.0)
        if largest > UNIT_MODULUS:
            raise _Withheld("UNKNOWN", f"{name} {colour['wavelength_nm']:g} nm transfer: a modulus of {largest:.6g} is not "
                                       "resolved at this pupil density")
        lines.append({"wavelength_nm": colour["wavelength_nm"], "dc": colour["transmitted_dc"],
                      "transmitted_mm2": colour["transmitted_dc_mm2"], "origin_uv_mm": [0, 0],
                      "projected_sr": colour["projected_sr"],
                      "otf": None if None in pairs else [[re, sign * im] for sign, (re, im) in zip(signs, pairs)]})
    # Zero by convention on the axis, where the Engine leaves the ratio undefined.
    distortion = 0.0
    if field["r"]:
        _stated(seen["distortion"][reference], f"{name} distortion")
        distortion = seen["distortion"][reference]["magnitude"]
    return {"id": name, "basis_uv": field["basis_uv"], "direction": traced["direction"], "chief_uv_mm": chief,
            "point_xyz_mm": [o + chief[0] * u + chief[1] * v
                             for o, u, v in zip(plane["origin_mm"], plane["u"], plane["v"], strict=True)],
            "lines": lines, "mtf": [min(1.0, _density(entry[axis], samples)) for axis in AXES],
            "relative_illumination": _density(seen["relative_illumination"], samples),
            "distortion": distortion, "lost_rays": {k: n for k, n in lost.items() if n}}


def _project_hash(project: dict) -> str:
    from os_optics import local

    return local.load_project(project).content_hash()


def _refusal(report: dict) -> dict:
    error = report["error"]
    text = error.get("message") or "; ".join(f"{p['code']}: {p['message']}" for p in error.get("problems", []))
    return {"status": "UNSUPPORTED" if error["code"] in SCOPE else "EXECUTION_ERROR", "reason": f"{error['code']}: {text}"}


def _fixed(sample: dict) -> list:
    """All that a request settles except the place of its sensor."""
    spec, project = sample["labels"]["imaging"], sample["project"]
    (sensor,) = project["observations"]
    return [{k: v for k, v in spec.items() if k not in ("shift_mm", "sensor", "project_sha256", "first_order")},
            {**spec["sensor"], "origin_mm": None},
            {**project, "observations": [{**sensor, "pose": {**sensor["pose"], "position_mm": None}}]}]


def _shift(sample: dict, traced: dict) -> float:
    """How far the sensor of ``sample`` stands behind the one of ``traced``, which has the same lens and settings."""
    require(_fixed(sample) == _fixed(traced), "positions measured together differ in more than the sensor")
    return sample["labels"]["imaging"]["shift_mm"] - traced["labels"]["imaging"]["shift_mm"]


def receipt(sample: dict, report: dict, seconds: float, *, centered: dict | None = None, traced: dict | None = None) -> dict:
    """Map one Engine report to the receipt of ``sample``. Raises for a report that answers another request.

    ``centered`` is the Engine report on the request's centered project, when the profile takes its focal length there.
    ``traced`` is the request whose Project the Engine traced, when it measured several sensor positions together."""
    traced = sample if traced is None else traced
    shift = _shift(sample, traced)
    spec = sample["labels"]["imaging"]
    plane, reference = spec["sensor"], spec.get("first_order")
    require((reference is None) == (centered is None), "the focal length needs exactly the reference of the request")
    base = {**{k: spec[k] for k in ("api", "model", "producer", "units", "pupil_samples")},
            "request_hash": sample["request_hash"], "seconds": seconds,
            **({} if reference is None else {"first_order": reference["definition"]})}
    first = traced["labels"]["imaging"].get("first_order", {})
    for answer, project in ((report, traced["project"]), (centered, first.get("project"))):
        if answer is None:
            continue
        if not answer.get("ok"):
            return {**base, **_refusal(answer)}
        require(answer["project"]["project_hash"] == _project_hash(project or {}), "Engine report on another Project")
        require((answer["schema"], answer["schema_version"]) == SCHEMA, "unknown Engine report version")
        require(answer["model"]["throughput"] == {**_losses(spec["profile"]), "clipping": True},
                "Engine losses differ from the request")
    sensor = report["sensor"]
    origin = [z + shift * axis for z, axis in zip(sensor["origin_mm"], report["train"]["optical_axis"], strict=True)]
    require(_near(origin, plane["origin_mm"]) and _near(sensor["u_axis"], plane["u"])
            and _near(sensor["v_axis"], plane["v"]), "Engine sensor frame differs from the request")
    position = next((p for p in report["positions"] if p["sensor_shift_mm"] == shift), None)
    require(position is not None and [r["field_id"] for r in report["fields"]] ==
            [r["field_id"] for r in position["fields"]] == [f["id"] for f in spec["fields"]],
            "Engine fields or sensor position differ from the request")
    assert position is not None
    proof = _blocked(report, shift)
    if proof is not None:
        return {**base, "status": "OBSTRUCTED", "reason": f"{proof['field']}: {proof['evidence']}",
                "proof": proof}
    first_order = report if centered is None else centered
    try:
        # The Engine signs the focal length. The receipt states its size, along the image direction the profile declares.
        signed = _stated(first_order["focal_length"], "focal length")
        sign = spec["profile"]["image_sign"]
        if signed * sign <= 0:
            raise _Withheld("UNSUPPORTED", f"focal length {signed:g} mm forms the image opposite to image_sign {sign}")
        if centered is not None and signed < 0:
            raise _Withheld("UNSUPPORTED", "the Engine gives distortion against a centered focal length for a positive one only")
        focal = abs(signed)
        require(centered is None or report["sensor_request"]["prescribed_focal_length_mm"] == focal,
                "distortion follows another focal length")
        kind = "measured_focal_length" if centered is None else "prescribed_focal_length"
        number = first_order["f_number"]
        f_number = (_stated(number, "F-number") if number["status"] == "MODELED" or "f_number" in spec["profile"] else None)
        return {**base, "status": "MEASURED", "sensor": plane, "chief_nm": report["sensor_request"]["reference_wavelength_nm"],
                "f_eff_mm": focal, "f_number": f_number,
                "incident_area_mm2": report["incident_area_mm2"],
                "fields": [_row(*rows, spec, kind)
                           for rows in zip(spec["fields"], report["fields"], position["fields"], strict=True)]}
    except _Withheld as exc:
        return {**base, "status": exc.status, "reason": str(exc)}


def measure(sample: dict) -> dict:
    """Measure one request with the installed Engine. The request must name this Engine build as its producer."""
    return measure_positions([sample])[0]


def measure_positions(samples: list[dict]) -> list[dict]:
    """Measure requests that differ only in the sensor position with one Engine request. Returns their receipts in order.

    The Engine traces each pupil once for all positions. A receipt states an equal share of the time. Its values agree to
    about 1e-10 with those of the position measured alone. Two answers do not serve every position: a refusal, which is of
    the request as a whole, and separate traces, which the Engine makes when a body of the lens reaches one of the sensors.
    It then reads the focal length and the F-number at the first sensor only. After either, every position is measured alone."""
    guard_delivery("measure")
    from os_optics.local import json_api

    first = samples[0]
    spec = first["labels"]["imaging"]
    source, build = spec["producer"], wc.engine_identity()["engine_build_id"]
    require(source["kind"] == "engine" and source["name"] == build, "the request names a different producer",
            requested=source["name"], installed=build)
    shifts = [_shift(sample, first) for sample in samples]
    if not supported():
        return [{**{k: spec[k] for k in ("api", "model", "producer", "units", "pupil_samples")},
                 "request_hash": sample["request_hash"], "seconds": 0.0, "status": "UNSUPPORTED",
                 "reason": "this Engine has no public sensor-imaging report"} for sample in samples]
    start = time.perf_counter()
    centered = focal = None
    if "first_order" in spec:
        centered = json_api.sensor_imaging(spec["first_order"]["project"], centered_request(first))
        if centered.get("ok"):
            value = centered["focal_length"]["value"]
            focal = value if value is not None and value > 0 else None  # ``receipt`` says why it is unusable
    report = json_api.sensor_imaging(first["project"], engine_request(
        first, focal_length_mm=focal, shifts_mm=shifts if len(samples) > 1 else None))
    if len(samples) > 1 and not (all(answer.get("ok") for answer in (report, centered) if answer is not None)
                                 and all(len(field["traces"]) == 1 for field in report["fields"])):
        return [measure(sample) for sample in samples]
    seconds = (time.perf_counter() - start) / len(samples)
    return [receipt(sample, report, seconds, centered=centered, traced=first) for sample in samples]
