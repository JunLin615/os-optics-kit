"""Adapter for a five-line camera example. The Engine owns the prescription IR, lowering and read-back."""

from __future__ import annotations

from decimal import Decimal
import hashlib
import math
from pathlib import Path
import re

from . import workflow_common as wc
from .prescription_inputs import read_mapping

# The case writes five relative indices per surface in this order, with the middle line primary.
_LINES = tuple(map(Decimal, (436, 486, 546, 587, 656)))
_WEIGHTS = tuple(map(Decimal, (1, 2, 3, 2, 1)))
_ZERO = Decimal(0)


def _number(value, field: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or not math.isfinite(float(value)):
        raise ValueError(f"{field} must be a finite JSON number")
    if value and float(value) == 0:
        raise ValueError(f"{field} is too small to represent in a native ray trace")
    return value


def _vector(row: dict, key: str) -> tuple[Decimal, ...]:
    field = f"{row['id']}.{key}"
    if not isinstance(row.get(key), list):
        raise ValueError(f"{field} must be an array")
    return tuple(_number(value, field) for value in row[key])


def _focus(data: dict, key: str) -> Decimal | None:
    focus = data.get("focus")
    if not isinstance(focus, dict) or focus.get("inf") != 0:
        raise ValueError("focus must give a zero offset at inf")
    distances: set[Decimal] = set()
    for name, offset in focus.items():
        _number(offset, f"focus.{name}")
        if name != "inf":
            if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", name) or not 0 < float(name) < math.inf:
                raise ValueError(f"focus key {name!r} must be inf or a positive distance in mm")
            if Decimal(name) in distances:
                raise ValueError(f"duplicate focus distance {name} mm")
            distances.add(Decimal(name))
    if key not in focus:
        raise ValueError(f"no focus entry for {key!r}. Choose one of {', '.join(focus)}")
    return None if key == "inf" else Decimal(key)


def _adapt(data: dict, raw: bytes, key: str):
    from os_optics.prescription import SourceLocation, ir

    if any(data.get(k, "mm") != "mm" for k in ("unit", "units")):
        raise ValueError("this case uses mm, signed 1/mm curvature and even sag from A4")
    if (_number(data.get("temperature_c", Decimal(20)), "temperature_c") != 20
            or _number(data.get("pressure_pa", _ZERO), "pressure_pa") != 0):
        raise ValueError("the five relative indices in this case require the 20 C and 0 Pa convention")
    if "wavelengths_nm" in data and data["wavelengths_nm"] != list(_LINES):
        raise ValueError("this case expects 436, 486, 546, 587 and 656 nm, in order")
    distance = _focus(data, key)
    offset = data["focus"][key]
    angle = _number(data.get("half_angle"), "half_angle")
    if not 0 < angle < 90:
        raise ValueError("half_angle must be between 0 and 90 degrees")
    image = _number(data.get("image_z"), "image_z")
    rows = data.get("surfaces")
    if not isinstance(rows, list) or len(rows) < 5 or not all(isinstance(row, dict) for row in rows):
        raise ValueError("surfaces must list lens pairs, one stop and a final cover pair")
    kinds = [row.get("type") for row in rows]
    if (kinds[-2:] != ["cover", "cover"] or kinds.count("stop") != 1 or kinds.index("stop") % 2
            or any(kind not in ("lens", "stop") for kind in kinds[:-2]) or len(rows) % 2 == 0):
        raise ValueError("expected separate lens pairs with one standalone stop, then two cover planes")
    z = [_number(row.get("z"), f"surfaces[{i}].z") for i, row in enumerate(rows)] + [image]
    # Anchor the first vertex. Only the last air gap before the cover changes.
    vertices = z[:-3] + [value + offset for value in z[-3:]]
    if any(a >= b for a, b in zip(vertices, vertices[1:])) or z[-4] >= z[-3]:
        raise ValueError("the vertices and image must be strictly ordered, including at the selected focus")

    stop_index = kinds.index("stop")
    surfaces = []
    materials: dict = {}
    labels = set()
    for i, row in enumerate(rows):
        label = row.get("id")
        if not isinstance(label, str) or not label.strip() or label in labels:
            raise ValueError(f"surfaces[{i}].id must be a unique, nonempty string")
        labels.add(label)
        where = SourceLocation(surface=label, section=f"surfaces[{i}]")
        extra = row.keys() - {"id", "type", "z", "c", "k", "a", "n", "mat", "sd", "profile_end", "edge", "vendor", "gmo"}
        if extra:
            raise ValueError(f"{label}: unsupported surface fields {', '.join(sorted(extra))}")
        curvature = _number(row.get("c"), f"{label}.c")
        conic = _number(row.get("k"), f"{label}.k")
        terms = _vector(row, "a")
        clear = _number(row.get("sd"), f"{label}.sd")
        profile = _number(row.get("profile_end", clear), f"{label}.profile_end")
        edge = _number(row.get("edge", profile), f"{label}.edge")
        if not 0 < clear <= profile <= edge:
            raise ValueError(f"{label}: require 0 < sd <= profile_end <= edge (radii in mm)")
        if row["type"] != "lens" and (curvature or conic or any(terms)):
            raise ValueError(f"{label}: a stop or cover must be planar")
        name = row.get("mat")
        indices = _vector(row, "n")
        if not isinstance(name, str) or not name or name != name.strip().upper() or len(indices) != len(_LINES):
            raise ValueError(f"{label}: give an uppercase material id and five indices")
        stop = row["type"] == "stop"
        in_air = stop or (i - int(i > stop_index)) % 2 == 1
        material = None
        if in_air:
            if name != "AIR" or any(n != 1 for n in indices):
                raise ValueError(f"{label}: expected AIR with five unit indices")
        else:
            if name in ("AIR", "VACUUM") or any(n <= 1 for n in indices):
                raise ValueError(f"{label}: expected a refracting material before the back surface")
            dispersion = ir.TabulatedIndexDefinition(_LINES, indices)
            if name in materials and materials[name].dispersion != dispersion:
                raise ValueError(f"{label}: conflicting indices for {name}")
            materials.setdefault(name, ir.MaterialDefinition(
                name, dispersion, _LINES[0], _LINES[-1], where, absorption_per_mm=_ZERO,
                basis="Five supplied index samples with surrounding n=1. No bulk loss model.",
            ))
            material = ir.MaterialRef(name, where)
        dimensions: dict = {}
        if stop:
            if "profile_end" in row or ("edge" in row and edge <= clear):
                raise ValueError(f"{label}: a stop takes a plate radius larger than sd and no profile_end")
            dimensions["mechanical_semi_diameter_mm"] = row.get("edge")
        elif "edge" in row or "profile_end" in row:
            dimensions.update(profile_semi_diameter_mm=profile, mechanical_semi_diameter_mm=row.get("edge"))
        surfaces.append(ir.IrSurface(
            label, where, clear, radius_mm=ir.reciprocal(curvature)[0] if curvature else None,
            conic=conic or None, aspheric_mm=terms if any(terms) else (), is_stop=stop,
            thickness_mm=vertices[i + 1] - vertices[i], material=material,
            **dimensions,
        ))

    # The finite case defines the field at the first vertex, independently of entrance-pupil location.
    outer = angle if distance is None else -distance * Decimal(str(math.tan(math.radians(float(angle)))))
    return ir.Prescription(
        source_format="five-line camera case", source_sha256=hashlib.sha256(raw).hexdigest(), input_unit="mm",
        surfaces=tuple(surfaces), materials=tuple(materials.values()),
        object=ir.ObjectSpace(SourceLocation(section="focus"), distance_mm=distance, infinite=distance is None),
        image=SourceLocation(section="image_z"), band_nm=(_LINES[0], _LINES[-1]),
        environment=ir.ReferenceEnvironment(Decimal(20), _ZERO,
                                            tuple(k for k in ("temperature_c", "pressure_pa") if k in data)),
        wavelengths_nm=_LINES, wavelength_weights=_WEIGHTS, primary_wavelength_index=2,
        field_type="angle" if distance is None else "height", fields=((_ZERO, _ZERO), (_ZERO, outer)),
    )


def _verify(project, data: dict, key: str, rx, report: dict) -> dict:
    """Compare the native payload to the *source* quantities, including tiny nonzero higher-order terms."""
    from os_optics.prescription import extract_surface_table

    table, entries = extract_surface_table(project.payload())
    if table is None:
        raise wc.WorkflowError("READBACK_FAILED", "The native Project has no unambiguous sequential surface table.",
                               problems=[entry.as_dict() for entry in entries])
    differences = []

    def check(field, actual, expected, *, pose=False):
        # Component positions, fields and spectral powers pass through binary floating point.
        if pose and actual is not None and expected is not None:
            if math.isclose(actual, expected, abs_tol=1e-11, rel_tol=1e-13):
                return
        if actual != expected:
            differences.append({"field": field, "expected": str(expected), "actual": str(actual)})

    rows = data["surfaces"]
    offset = data["focus"][key]
    first = rows[0]["z"]
    index = {label: member["member_id"] for member in report["members"] for label in member["surfaces"]}
    edges = {edge["surface"]: edge for member in report["members"] for edge in member.get("profiled_edges", ())}
    # Check grouping independently of the Engine's source-label to component mapping.
    groups: list[list[str]] = []
    for row in rows:
        if row["type"] == "stop" or row["mat"] != "AIR":
            groups.append([row["id"]])
        else:
            groups[-1].append(row["id"])
    check("members", [member["surfaces"] for member in report["members"]], groups)
    check("surfaces", len(table.surfaces), len(rows))
    check("pressure_pa", table.pressure_pa, 0)
    check("temperature_c", table.temperature_c, 20)
    check("aperture", table.aperture_kind, "FLOAT_BY_STOP")
    check("object.at_infinity", table.object_at_infinity, key == "inf")
    check("object.distance_mm", table.object_distance_mm, rx.object.distance_mm, pose=True)
    check("fields.type", table.field_type, rx.field_type)
    check("fields.count", len(table.fields), len(rx.fields))
    for i, ((x, y), (u, v)) in enumerate(zip(table.fields, rx.fields)):
        check(f"fields[{i}].x", x, u, pose=True)
        check(f"fields[{i}].y", y, v, pose=True)
    check("wavelengths_nm", table.wavelengths_vacuum_nm, _LINES)
    check("primary_index", table.primary_wavelength_index, 2)
    check("weights.count", len(table.wavelength_weights), len(_WEIGHTS))
    for i, (weight, expected) in enumerate(zip(table.wavelength_weights, _WEIGHTS)):
        check(f"weights[{i}]", weight, expected / max(_WEIGHTS), pose=True)
    for i, (surface, row) in enumerate(zip(table.surfaces, rows)):
        name = row["id"]
        after = rows[i + 1]["z"] if i + 1 < len(rows) else data["image_z"]
        check(f"{name}.element", surface.element, index.get(name))
        check(f"{name}.z", surface.z_mm, row["z"] - first + (offset if row["type"] == "cover" else 0), pose=True)
        check(f"{name}.spacing", surface.thickness_mm,
              after - row["z"] + (offset if i == len(rows) - 3 else 0), pose=True)
        check(f"{name}.stop", surface.stop, row["type"] == "stop")
        check(f"{name}.sd", surface.clear_semi_diameter_mm, row["sd"])
        if surface.stop and "edge" in row:
            check(f"{name}.edge", surface.mechanical_semi_diameter_mm, row["edge"])
        elif "profile_end" in row or "edge" in row:
            check(f"{name}.profile_end", Decimal(surface.as_dict()["profile_semi_diameter_mm"]),
                  row.get("profile_end", row["sd"]))
            edge = edges.get(name, {})
            declared = edge.get("mechanical_semi_diameter_mm")
            check(f"{name}.edge", Decimal(declared) if declared is not None else None, row.get("edge"))
            check(f"{name}.outline", surface.mechanical_semi_diameter_mm,
                  Decimal(edge["model_outline_radius_mm"]) if edge else None)
        curvature = 1 / surface.radius_mm if surface.radius_mm else _ZERO
        if abs(curvature - row["c"]) > abs(row["c"]) * Decimal("1e-26"):
            check(f"{name}.c", curvature, row["c"])
        check(f"{name}.k", surface.conic or 0, row["k"])
        check(f"{name}.A2", surface.r2 or 0, 0)
        check(f"{name}.A4+", surface.aspheric_mm, tuple(row["a"]) if any(row["a"]) else ())
        check(f"{name}.mat", surface.material or "AIR", row["mat"])
        if surface.material:
            law = table.materials_by_id[surface.material].definition["dispersion"]
            check(f"{name}.wavelength_nm", tuple(map(Decimal, law.get("wavelength_nm", ()))), _LINES)
            check(f"{name}.n", tuple(map(Decimal, law.get("refractive_index", ()))), tuple(row["n"]))
    if differences:
        raise wc.WorkflowError("READBACK_DIFFERS", "The native Project differs from the camera prescription.",
                               differences=differences)

    return {
        "focus_offsets_mm": {name: str(value) for name, value in data["focus"].items()},
        "selected_focus": key, "source_first_vertex_z_mm": str(first),
        "cover": [row["id"] for row in rows[-2:]], "image_z_mm": str(data["image_z"] + offset - first),
        "fields": table.as_dict()["fields"], "probes": "Paraxial stop aim. No ray arrival or performance is implied.",
        "other_source_fields": sorted(data.keys() - {"unit", "units", "wavelengths_nm", "focus", "image_z",
                                                     "half_angle", "surfaces", "temperature_c", "pressure_pa"}),
        "other_surface_fields": sorted({k for row in rows for k in ("vendor", "gmo") if k in row}),
        "readback": {"surfaces_checked": len(rows), "materials_checked": len(table.materials),
                     "diagnostics": [e.as_dict() for e in entries if e.status != "EXACT"]},
    }


def case_project(source: Path, key: str, report: dict, *, require_full_rims: bool = False):
    from os_optics.prescription import project as engine

    build = getattr(engine, "project_from_prescription", None)
    if build is None:
        raise wc.WorkflowError("ENGINE_UNSUPPORTED", "--rx-focus requires an Engine with project_from_prescription.")
    try:
        raw = source.read_bytes()
        data = read_mapping(raw)
        rx = _adapt(data, raw, key)
    except (ValueError, ArithmeticError) as exc:
        raise wc.WorkflowError("CASE_INVALID", f"Invalid camera case {source}: {exc}", source=str(source)) from exc
    project = build(rx, report=report, unknown_glass="refuse", require_full_rims=require_full_rims)
    report["assumptions"].append("This camera example uses the five relative indices directly at 20 C and 0 Pa "
                                 "(surrounding n=1). Zero bulk absorption is a geometric probe convention.")
    report["case"] = _verify(project, data, key, rx, report)
    return project
