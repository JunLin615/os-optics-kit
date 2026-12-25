"""The derived Project: a copy of the source Project with one opaque facet solid added, and the record that says from what.

The record stands in the barrel model's own ``source`` text, so a housed Project moved without its report still says which
lenses it houses, in which configuration, on which prescription, and with which walls. ``state`` compares that record with
the Project as it is now: a barrel around a lens that has changed since is ``STALE``."""

from __future__ import annotations

import copy
import functools
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from .. import workflow_common as wc
from ..cad import assemble, mechanics, meshes
from ..dfx.dfa import project_hash
from . import envelope, wall
from .wall import Step

RECORD = "os-optics-kit.barrel/1"
#: The longest text a model's ``source`` takes in a Project.
RECORD_LENGTH = 1000
LIST_LIMIT = 20


@dataclass(frozen=True)
class Options:
    """What the user asked for (mm)."""

    lenses: tuple[str, ...]
    name: str = "BARREL"
    style: str = "straight"
    clearance: float = 0.1
    wall: float = 2.0
    front_extension: float = 2.0
    back_extension: float = 2.0
    #: explicit bore radius: ``None`` for the whole bore, or per lens id (stepped).
    bore_radius: tuple[tuple[str | None, float], ...] = ()
    front_lip: tuple[float, float] | None = None  # radius, thickness
    back_lip: tuple[float, float] | None = None
    baffles: tuple[tuple[float, float, float], ...] = ()  # z of the front side, radius, thickness
    facet_error: float = 0.02


@dataclass(frozen=True)
class Barrel:
    """A generated barrel found in a Project: its component id and its record."""

    instance_id: str
    record: dict[str, Any]

    @property
    def lenses(self) -> list[str]:
        return list(self.record["lenses"])

    @property
    def segments(self) -> int:
        return int(self.record["facets_around"])

    @property
    def outer_radius(self) -> float:
        return float(self.record["outer_radius_mm"])

    @property
    def steps(self) -> list[Step]:
        return [Step(name, float(a), float(b), float(r)) for name, a, b, r in self.record["bore"]]

    @functools.cached_property
    def zones(self) -> list[wall.Zone]:
        return wall.build(self.steps, self.outer_radius, self.segments)[1]


# ------------------------------------------------------------------------------------------------------ the bore

def _clean(value: float) -> float:
    return round(value, meshes.DECIMALS) + 0.0


def bore_steps(layout: envelope.Layout, options: Options) -> list[Step]:
    """The bore along the axis, or the refusal that says which dimension does not work and what would."""

    if min(options.wall, options.facet_error) <= 0.0 or min(options.clearance, options.front_extension, options.back_extension) < 0:
        raise wc.WorkflowError("BAD_ARGUMENT", "the wall and the facet error are positive, the clearance and the extensions are "
                               "not negative")
    groups: list[list[envelope.Housed]] = []
    for item in layout.housed:
        if groups and (options.style == "straight" or item.extent.z0 <= max(h.extent.z1 for h in groups[-1])):
            groups[-1].append(item)
        else:
            groups.append([item])
    wanted = dict(options.bore_radius)
    unknown = sorted(k for k in wanted if k is not None and k not in options.lenses)
    if unknown:
        raise wc.WorkflowError("BAD_ARGUMENT", f"--bore-radius {unknown[0]}=...: {unknown[0]} is not one of the lenses to house "
                               f"({', '.join(options.lenses)})")
    if options.style == "straight" and any(k is not None for k in wanted):
        raise wc.WorkflowError("BAD_ARGUMENT", "a bore radius per lens needs --style stepped")
    front = _clean(layout.housed[0].extent.z0 - options.front_extension)
    back = _clean(max(h.extent.z1 for h in layout.housed) + options.back_extension)
    steps: list[Step] = []
    for k, group in enumerate(groups):
        needed = max(h.extent.outer_radius for h in group)
        stated = [wanted[h.lens_id] for h in group if h.lens_id in wanted] or ([wanted[None]] if None in wanted else [])
        radius = min(stated) if stated else math.ceil((needed + options.clearance) * 1000.0 - 1e-6) / 1000.0
        for h in group:
            if radius < h.extent.outer_radius - 1e-9:
                what = f"the envelope of the unit {h.lens_id}" if h.unit else h.lens_id
                raise wc.WorkflowError(
                    "BORE_INSIDE_GLASS", f"a bore of radius {radius:g} mm does not take {what}, whose outer radius is "
                    f"{h.extent.outer_radius:g} mm. Give --bore-radius at least {needed:g} (the glass is never cut and the bore "
                    "is never enlarged for you)", element_id=h.lens_id, bore_radius_mm=radius, needed_radius_mm=needed)
        start = front if k == 0 else steps[-1].z1
        end = back if k == len(groups) - 1 else _clean(
            (max(h.extent.z1 for h in group) + groups[k + 1][0].extent.z0) / 2.0)
        name = "bore" if options.style == "straight" else "bore_" + "+".join(h.lens_id for h in group)
        steps.append(Step(name, start, end, radius))
    rings = []
    if options.front_lip is not None:
        radius, thickness = options.front_lip
        rings.append(Step("front_lip", front, _clean(front + thickness), radius))
    if options.back_lip is not None:
        radius, thickness = options.back_lip
        rings.append(Step("back_lip", _clean(back - thickness), back, radius))
    rings += [Step(f"baffle_{k}", _clean(z), _clean(z + thickness), radius) for k, (z, radius, thickness) in
              enumerate(sorted(options.baffles), 1)]
    for ring in rings:
        steps = _add_ring(steps, ring, rings, layout, (front, back))
    return wall.merged(steps)


def _add_ring(steps: list[Step], ring: Step, rings: Sequence[Step], layout: envelope.Layout,
              ends: tuple[float, float]) -> list[Step]:
    label = ring.zone.replace("_", " ")
    if ring.radius <= 0.0 or ring.z1 <= ring.z0:
        raise wc.WorkflowError("BAD_ARGUMENT", f"the {label} needs a positive radius and a positive thickness")
    if ring.z0 < ends[0] or ring.z1 > ends[1]:
        raise wc.WorkflowError("RING_OUTSIDE_BARREL", f"the {label} ({ring.z0:g} to {ring.z1:g} mm) reaches outside the barrel "
                               f"({ends[0]:g} to {ends[1]:g} mm); give a longer extension or another place", zone=ring.zone)
    for other in rings:
        if other is not ring and other.z0 < ring.z1 and ring.z0 < other.z1:
            raise wc.WorkflowError("RINGS_OVERLAP", f"the {label} and the {other.zone.replace('_', ' ')} overlap along the axis",
                                   zone=ring.zone)
    for h in layout.housed:
        if ring.z0 < h.extent.z1 - 1e-9 and ring.z1 > h.extent.z0 + 1e-9 and ring.radius < h.extent.outer_radius:
            what = f"the envelope of the unit {h.lens_id}" if h.unit else h.lens_id
            raise wc.WorkflowError(
                "RING_MEETS_ELEMENT", f"the {label} (radius {ring.radius:g} mm, {ring.z0:g} to {ring.z1:g} mm) would stand in {what} "
                f"(radius {h.extent.outer_radius:g} mm, {h.extent.z0:g} to {h.extent.z1:g} mm, as a cylinder). Move it into a gap"
                + (", give a longer extension or a thinner lip" if "lip" in ring.zone else "")
                + ("; a ring between the members of one unit cannot be generated" if h.unit else ""),
                zone=ring.zone, element_id=h.lens_id)
    narrowest = min(s.radius for s in steps if s.z0 < ring.z1 and ring.z0 < s.z1)
    if ring.radius >= narrowest:
        raise wc.WorkflowError("RING_NOT_INSIDE_BORE", f"the {label}'s radius {ring.radius:g} mm is not smaller than the bore's "
                               f"{narrowest:g} mm there", zone=ring.zone)
    return wall.with_ring(steps, ring)


# ------------------------------------------------------------------------------------------------------ the record

def find(document: dict[str, Any]) -> list[Barrel]:
    """The generated barrels of a Project."""

    records = {}
    for entry in document.get("optical_models") or ():
        text = (entry.get("model") or {}).get("source")
        if isinstance(text, str) and text.startswith(RECORD + " "):
            try:
                records[entry.get("model_id")] = json.loads(text[len(RECORD) + 1:])
            except ValueError:
                raise wc.WorkflowError("BARREL_RECORD_UNREADABLE", f"the record of the generated barrel {entry.get('model_id')} was "
                                       "edited: remove the part and generate it again") from None
    return [Barrel(c["instance_id"], records[c["optical_model_id"]]) for c in document.get("components") or ()
            if c.get("optical_model_id") in records]


def without(document: dict[str, Any], barrels: Iterable[Barrel]) -> dict[str, Any]:
    """The Project without ``barrels`` (and the opaque material, when no other part is made of it)."""

    names = {b.instance_id for b in barrels}
    out = copy.deepcopy(document)
    models = {c.get("optical_model_id") for c in out["components"] if c["instance_id"] in names}
    out["components"] = [c for c in out["components"] if c["instance_id"] not in names]
    models -= {c.get("optical_model_id") for c in out["components"]}
    out["optical_models"] = [m for m in out.get("optical_models") or () if m["model_id"] not in models]
    if names and mechanics.OPAQUE_MATERIAL_ID not in _texts(out["optical_models"]):
        out["model_materials"] = [m for m in out.get("model_materials") or ()
                                  if m["material_id"] != mechanics.OPAQUE_MATERIAL_ID]
    return out


def _texts(value: Any) -> set[str]:
    if isinstance(value, dict):
        return {t for v in value.values() for t in _texts(v)}
    if isinstance(value, (list, tuple)):
        return {t for v in value for t in _texts(v)}
    return {value} if isinstance(value, str) else set()


def prescription(document: dict[str, Any], lenses: Sequence[str]) -> str:
    """The digest of what a barrel is built on: the housed components' poses and parts, every declared model, material and
    coating they use (a catalog part names its own release). Descriptions and names do not count."""

    parts: list[Any] = []
    for component in document.get("components") or ():
        if component["instance_id"] in lenses:
            parts.append({k: v for k, v in component.items() if k not in ("custom_part", "retained_dofs")})
    tables = [("optical_models", "model_id"), ("model_materials", "material_id"), ("model_coatings", "coating_id")]
    known = _texts(parts)
    used: dict[tuple[str, str], Any] = {}
    grown = True
    while grown:
        grown = False
        for table, key in tables:
            for entry in document.get(table) or ():
                if entry[key] in known and (table, entry[key]) not in used:
                    used[table, entry[key]] = {k: v for k, v in entry.items() if k != "display_name"}
                    known |= _texts(entry)
                    grown = True
    facts = {"components": sorted(parts, key=lambda c: c["instance_id"]),
             "used": [[*k, used[k]] for k in sorted(used)]}
    return wc.canonical_digest(facts).removeprefix("sha256:")[:32]


def _shape(document: dict[str, Any], barrel_id: str) -> str:
    component = next(c for c in document["components"] if c["instance_id"] == barrel_id)
    entry = next(m for m in document["optical_models"] if m["model_id"] == component["optical_model_id"])
    model = {k: entry["model"].get(k) for k in ("vertices_mm", "triangles", "facet_groups")}
    return wc.canonical_digest([model, component["nominal_pose"]]).removeprefix("sha256:")[:16]


def state(housed: dict[str, Any], barrel: Barrel, source: dict[str, Any] | None = None) -> dict[str, Any]:
    """Whether the barrel still fits what it was generated for: ``CURRENT``, or ``STALE`` with the reasons. ``source``: the
    Project it was derived from, read again (its recorded configuration is used)."""

    reasons = []
    bare = without(housed, find(housed))
    if prescription(bare, barrel.lenses) != barrel.record["prescription"]:
        reasons.append({"code": "PRESCRIPTION_CHANGED", "where": "housed", "message":
                        f"{', '.join(barrel.lenses)} changed in this Project after {barrel.instance_id} was generated"})
    if _shape(housed, barrel.instance_id) != barrel.record["shape"]:
        reasons.append({"code": "BARREL_EDITED", "where": "housed", "message":
                        f"{barrel.instance_id}'s facets or position were changed by hand, so its record no longer describes it"})
    out: dict[str, Any] = {"barrel": barrel.instance_id, "lenses": barrel.lenses, "configuration_id": barrel.record["configuration"]}
    if source is not None:
        try:
            now = wc.configured(source, barrel.record["configuration"])
        except wc.WorkflowError as exc:
            reasons.append({"code": "CONFIGURATION_CHANGED", "where": "source", "message":
                            f"the source Project no longer gives the configuration it was generated in: {exc}"})
        else:
            now = without(now, find(now))
            if prescription(now, barrel.lenses) != barrel.record["prescription"]:
                reasons.append({"code": "PRESCRIPTION_CHANGED", "where": "source", "message":
                                f"{', '.join(barrel.lenses)} changed in the source Project after {barrel.instance_id} was generated"})
            #: anything else (a source, a detector, another part): the barrel still fits, the compared light differs
            out["source_changed_elsewhere"] = project_hash(now) != barrel.record["source"] and not reasons
    return {**out, "status": "STALE" if reasons else "CURRENT", "reasons": reasons}


# ------------------------------------------------------------------------------------------------------ generation

def generate(document: dict[str, Any], options: Options, *, configuration: str | None = None,
             pattern_dir: Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(housed Project, report)``; the given document is not changed. A generated barrel around any of the same lenses, or
    under the same name, is replaced."""

    earlier = find(document)
    replaced = [b for b in earlier if b.instance_id == options.name or set(b.lenses) & set(options.lenses)]
    recorded = {b.record["configuration"] for b in replaced}
    bare = without(wc.configured(document, configuration), replaced)
    if configuration is None and len(recorded) == 1:
        configuration = recorded.pop()  # a housed Project is one configuration already: it keeps its name
    layout = envelope.read(bare, options.lenses)
    if options.name in {c["instance_id"] for c in bare["components"]} | {m["model_id"] for m in bare.get("optical_models") or ()}:
        raise wc.WorkflowError("NAME_IN_USE", f"the Project has another part named {options.name}: give --name")
    steps = bore_steps(layout, options)
    outer = _clean(max(s.radius for s in steps) + options.wall)
    segments = wall.segments_for(outer, options.facet_error, len(steps), assemble.ENGINE_DEFAULT_PATCHES)
    mesh, zones = wall.build(steps, outer, segments)
    excess = mechanics.round_up(wall.excess(outer, segments))
    record: dict[str, Any] = {
        "lenses": list(options.lenses), "configuration": configuration, "prescription": prescription(bare, options.lenses),
        "source": project_hash(bare), "outer_radius_mm": outer, "facets_around": segments,
        "bore": [[s.zone, s.z0, s.z1, s.radius] for s in steps], "shape": "0" * 16}
    if len(_record_text(record)) > RECORD_LENGTH:
        raise wc.WorkflowError("RECORD_TOO_LONG", "the barrel has too many steps and names for the record a Project part takes "
                               f"({RECORD_LENGTH} characters): house fewer lenses at a time, or use --style straight")
    model = meshes.facet_solid_model(options.name, mesh, approximation="TESSELLATED_FROM_CAD", max_chord_deviation_mm=excess,
                                     source=_record_text(record), medium=mechanics.OPAQUE_MATERIAL_ID,
                                     band_nm=mechanics.OPEN_BAND_NM, display_name="Provisional lens barrel")
    housed = copy.deepcopy(bare)
    material = mechanics.opaque_material()
    present = next((m for m in housed.get("model_materials") or () if m["material_id"] == material["material_id"]), None)
    if present is None:
        housed["model_materials"] = [*(housed.get("model_materials") or ()), material]
    elif present != material:
        raise wc.WorkflowError("MATERIAL_ID_CONFLICT", f"the Project has another material named {material['material_id']}, the id of "
                               "the kit's opaque parts: rename it")
    housed["optical_models"] = [*(housed.get("optical_models") or ()), model]
    housed["components"] = [*housed["components"], assemble._component(
        options.name, options.name, "aperture",
        f"Provisional barrel around {', '.join(options.lenses)}, generated from their outer dimensions; opaque and perfectly "
        "absorbing; not a mechanical design"[:900], layout.frame.pose())]
    record["shape"] = _shape(housed, options.name)
    model["model"]["source"] = _record_text(record)
    runnable = any(c.get("optical_role") == "source" for c in housed["components"])
    checked = assemble._check(housed, runnable, {options.name}, None, pattern_dir)
    report = {
        "barrel_id": options.name, "lenses": list(options.lenses), "configuration_id": configuration,
        "source_project_hash": record["source"], "project_hash": checked["project_hash"],
        "elements": [e.as_dict() for e in layout.elements],
        "units": [{"lens_id": h.lens_id, "envelope_radius_mm": h.extent.outer_radius, "z_mm": [h.extent.z0, h.extent.z1]}
                  for h in layout.housed if h.unit],
        "dimensions": _dimensions(steps, outer, layout, options),
        "zones": [z.as_dict() for z in zones],
        "frame": {"origin_and_axis_of": options.lenses[0], **layout.frame.pose()},
        "geometry": {"facets_around": segments, "triangles": len(mesh.triangles), "wall_excess_mm": excess,
                     "basis": "each round wall is a regular polygon around its stated radius: nowhere inside it, at most "
                              "wall_excess_mm outside it"},
        "assumptions": _assumptions(options),
        "check": {k: checked[k] for k in ("level", "optical_solids", "issues")},
        "warnings": layout.warnings + _surroundings(layout, steps, bare, options),
        "replaced": [b.instance_id for b in replaced],
        "validity": ["provisional: no threads, seats, tolerances, material or mounting stress",
                     "every wall absorbs all light: scattering, reflection and ghosts from the walls are not modelled"]}
    return housed, report


def _record_text(record: dict[str, Any]) -> str:
    return f"{RECORD} {json.dumps(record, separators=(',', ':'))}"


def _dimensions(steps: list[Step], outer: float, layout: envelope.Layout, options: Options) -> dict[str, Any]:
    clearances = {}
    for h in layout.housed:
        beside = [s.radius for s in steps if s.z0 < h.extent.z1 and h.extent.z0 < s.z1] or [outer]
        clearances[h.lens_id] = _clean(min(beside) - h.extent.outer_radius)
    return {"style": options.style, "outer_radius_mm": outer, "length_mm": _clean(steps[-1].z1 - steps[0].z0),
            "z_mm": [steps[0].z0, steps[-1].z1], "thinnest_wall_mm": _clean(outer - max(s.radius for s in steps)),
            "bore": [{"zone": s.zone, "z_mm": [s.z0, s.z1], "radius_mm": s.radius} for s in steps],
            "radial_clearance_mm": clearances}


def _assumptions(options: Options) -> dict[str, Any]:
    stated: dict[str, Any] = {"wall_mm": options.wall, "front_extension_mm": options.front_extension,
                              "back_extension_mm": options.back_extension, "facet_error_mm": options.facet_error}
    if not any(k is None for k, _ in options.bore_radius) and len(options.bore_radius) < len(options.lenses):
        stated["clearance_mm"] = options.clearance
    return stated


def _surroundings(layout: envelope.Layout, steps: list[Step], bare: dict[str, Any], options: Options) -> list[dict[str, Any]]:
    """Warnings about what else stands around the housed lenses, and about a bore no lens could be put into."""

    front, back, bore = steps[0].z0, steps[-1].z1, max(s.radius for s in steps)
    out = []
    for name, kind, extent in layout.others:
        if extent.z1 <= front or extent.z0 >= back:
            continue
        if kind == "FACET_SOLID":
            out.append({"code": "EXISTING_HOUSING", "element_id": name, "message":
                        f"{name} is a faceted part beside the housed lenses already: check that the two barrels are both meant"})
        elif extent.outer_radius <= bore:
            out.append({"code": "ELEMENT_NOT_LISTED", "element_id": name, "message":
                        f"{name} stands inside the barrel and was not named with --lens, so the bore was not sized for it"})
    for component in bare["components"]:
        if component.get("optical_role") == "source":
            x, y, z = layout.frame.local(component["nominal_pose"]["position_mm"])
            if front <= z <= back and x * x + y * y <= bore * bore:
                out.append({"code": "SOURCE_INSIDE_BARREL", "element_id": component["instance_id"], "message":
                            f"the light of {component['instance_id']} starts inside the barrel, behind its front opening"})
    for before, step, after in zip(steps, steps[1:], steps[2:], strict=False):
        if step.zone.startswith("bore_") and before.radius < step.radius > after.radius:
            held = step.zone.removeprefix("bore_")
            outer = max(h.extent.outer_radius for h in layout.housed if h.lens_id in held.split("+"))
            if max(before.radius, after.radius) < outer:
                out.append({"code": "ELEMENT_CANNOT_BE_INSERTED", "element_id": held, "message":
                            f"the bore is narrower than {held} on both sides of it: a real barrel would have to be split there"})
    return out
