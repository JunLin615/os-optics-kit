"""``export compare``: what a re-imported file kept of the Project it was exported from.

``PROJECT`` is the source. ``FILE`` is the exported file after its trip: a ``.zmx``, ``.seq`` or ``.len`` prescription
(opened with the Engine's reader), or a Project JSON or run directory that something else imported (``cad import`` of a
STEP lens, say). Both sides are read as the Engine's surface table, matched surface by surface in sequence (element
names may change) and compared:

* **shape**: radius, conic, r^2 term and aspheric coefficients of each surface, with the largest height difference of the
  two profiles over the radius both are curved to (``sag_difference_mm``, sampled) when one of them differs;
* **extent**: the clear diameter, the diameter the curved profile ends at (a flat rim follows when the glass is wider),
  the mechanical diameter, and whether the glass has a side wall;
* **spacing**: the centre thickness of each glass and each air gap at the axis, between surfaces both sides have;
* **walls and gaps**: the smallest and the edge thickness of each glass, and the smallest air gap of each neighbouring
  pair, by the certified search of ``dfx.thickness``: the numbers that show a lost flat rim as a different solid;
* **media** (the index at the source's wavelengths, and at the F and C lines when it has only one; absorption,
  scattering and thermal data),
  **coatings**, **diffractive structures** (the phase per term, the order and the relief), and the
  **system**: stop, aperture, wavelengths, fields, object, image and environment.

A length agrees within ``--tolerance-mm``; any number agrees within 1e-9 of itself (what a file's decimal conversion can
move). Everything else is ``DIFFERENT``. A quantity only one side states, or one no search decides, is ``NOT_COMPARED``
with its reason. A quantity neither side states is listed under ``not_stated``, and what a Project holds beside its surface
table (targets, parts without optics, detector data, ...) under ``not_in_table``. Surfaces that cross are listed under
``surfaces_cross`` even when both sides agree: two equal files can hold the same impossible lens. An unchanged image quality
is not looked at, and proves nothing about the solid.

The comparison is of two readings by the Engine: it does not show how another program reads the file.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, localcontext
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from . import _version, export_manufacturing as em, export_tool as tool, workflow_common as wc

JSON_NAME = "comparison.json"
MD_NAME = "comparison.md"
PRODUCED = (JSON_NAME, MD_NAME)
SCHEMA = "os-optics-kit.export-comparison"
SCHEMA_VERSION = 1

SAME, WITHIN, DIFFERENT, NOT_COMPARED = "SAME", "WITHIN_TOLERANCE", "DIFFERENT", "NOT_COMPARED"
MATCH, INCOMPLETE, REFUSED = "MATCH", "INCOMPLETE", "REFUSED"
EXIT_CODES = {MATCH: 0, DIFFERENT: 1, REFUSED: 1, INCOMPLETE: 2}

DEFAULT_TOLERANCE_MM = "0.000001"
#: Two numbers this close relative to their size agree: a file states a radius as a curvature, a wavelength in air.
RELATIVE = Decimal("1e-9")
#: Refractive indices this close agree: glass catalogues state an index to five or six decimals.
INDEX_TOLERANCE = Decimal("1e-6")
#: Entries of the surface table's report on data the table holds after all, and the comparison reads there.
IN_TABLE = frozenset(("COATING_NOT_EXPORTED", "EDGE_AS_OPAQUE_RIM", "FRAME_ORIGIN"))
#: Radii at which the heights of two differing profiles are compared.
SAG_SAMPLES = 129
#: Findings of each kind on stdout; the files hold all of them.
SHOWN = 10


@dataclass
class _Side:
    """One side of the comparison: its surface table, its Project and the walls and gaps of its glass."""

    role: str
    rows: list[dict]
    table: dict
    materials: dict[str, Any]
    #: what the Project holds and its surface table does not
    left_out: list[dict]
    #: (component, front surface) of a glass -> its smallest and edge thickness (each a ``dfx.thickness.Minimum``, or
    #: the text saying why there is none)
    walls: dict[tuple[str, str], tuple[Any, Any]] = field(default_factory=dict)
    #: the (component, surface) of both ends of an air gap -> its smallest width, in the same form
    gaps: dict[frozenset, Any] = field(default_factory=dict)


@dataclass
class _Log:
    tolerance: Decimal
    findings: list[dict] = field(default_factory=list)
    not_stated: list[str] = field(default_factory=list)
    crossings: list[dict] = field(default_factory=list)
    compared: int = 0

    def add(self, status: str, group: str, name: str, where: str | None, a: Any, b: Any, reason: str | None = None,
            **facts: Any) -> None:
        """One compared quantity; an equal one is only counted."""
        if status != NOT_COMPARED:
            self.compared += 1
        if status != SAME:
            self.findings.append({"status": status, "group": group, "field": name, "where": where, "source": a,
                                  "reopened": b, **facts, **({} if reason is None else {"reason": reason})})

    def number(self, group: str, name: str, where: str | None, a: Any, b: Any, *, length: bool = False,
               **facts: Any) -> str:
        """Compare two decimal texts; a length also agrees within the tolerance."""
        status, difference = _agreement(Decimal(str(a)), Decimal(str(b)), self.tolerance if length else Decimal(0))
        self.add(status, group, name, where, a, b, difference=difference, **facts)
        return status

    def text(self, group: str, name: str, where: str | None, a: Any, b: Any) -> None:
        self.add(SAME if a == b else DIFFERENT, group, name, where, a, b)

    def optional(self, group: str, name: str, a: Any, b: Any, *, length: bool = False) -> None:
        """A system value that a side may not state."""
        if a is None and b is None:
            self.not_stated.append(name)
        elif a is None or b is None:
            self.add(NOT_COMPARED, group, name, None, a, b, _one_side(b))
        elif isinstance(a, str) and _is_number(a) and _is_number(str(b)):
            self.number(group, name, None, a, b, length=length)
        else:
            self.text(group, name, None, a, b)


def _is_number(text: str) -> bool:
    try:
        return Decimal(text).is_finite()
    except InvalidOperation:
        return False


def _agreement(a: Decimal, b: Decimal, tolerance: Decimal) -> tuple[str, str]:
    with localcontext() as context:
        context.prec = 60
        difference = b - a
        if difference == 0:
            return SAME, "0"
        size = abs(difference)
        near = size <= tolerance or size <= RELATIVE * max(abs(a), abs(b))
        return WITHIN if near else DIFFERENT, f"{difference:.6g}"


# --------------------------------------------------------------------------------------------- the two sides

def _walls(document: dict) -> tuple[dict, dict]:
    """The walls and air gaps of a configured Project (``_Side``)."""
    from .cad import lens_source
    from .dfx import air_gaps, surface_metrics as sm, thickness as th

    def found(measure: Callable[[], Any]) -> Any:
        try:
            return measure()
        except sm.Unsupported as exc:
            return f"{exc.code}: {exc.message}"

    selection = lens_source.read_selection(Path("project.json"), [], all_lenses=True, document=document)
    walls: dict[tuple[str, str], tuple[Any, Any]] = {}
    for part in [*selection.parts, *(p.part for p in selection.problems if p.part is not None)]:
        walls[part.source.component_id, part.front.surface_id] = (found(lambda: th.minimum(part)),
                                                                  found(lambda: th.edge(part)))
    gaps: dict[frozenset, Any] = {}
    for gap in air_gaps.between(selection.bodies):
        width = found(lambda: air_gaps.measure(gap))
        gaps[frozenset(gap.ends)] = width if isinstance(width, (th.Minimum, str)) else (
            f"{gap.reason}: the faces are not one coaxial gap")
    return walls, gaps


def _side(role: str, document: dict, configuration: str | None, lens: str | None) -> tuple[_Side | None, list[dict]]:
    """One side, or ``None`` with the Engine's refusals when it is no coaxial sequence."""
    from os_optics.prescription import surface_table

    table, entries = em._extractor()(document, configuration_id=configuration)
    refusals = [{"side": role, **e.as_dict()} for e in entries if e.as_dict()["status"] == "REFUSED"]
    if table is None:
        invalid = next((e for e in refusals if e["code"] in tool.INPUT_ERRORS), None)
        if invalid is not None:
            raise wc.WorkflowError(invalid["code"], f"{role}: {invalid['detail']}", side=role, where=invalid.get("where"))
        return None, refusals
    data = table.as_dict()
    rows = data["surfaces"]
    if lens is not None:
        rows = [row for row in rows if row["element"] == lens]
        if not rows:
            raise wc.WorkflowError("ELEMENT_NOT_FOUND", f"the {role} has no component {lens!r} in its surface table",
                                   elements=sorted({row["element"] for row in data["surfaces"]}))
    project = surface_table.load(document)
    # A lens compared alone is compared without the system, so what the system lacks is not listed.
    left_out = [] if lens is not None else [
        {"side": role, **{k: e[k] for k in ("code", "where", "field", "detail")}} for e in (x.as_dict() for x in entries)
        if e["status"] == "DEGRADED" and e["code"] not in IN_TABLE]
    side = _Side(role, rows, data, {m.material_id: m for m in project.model_materials or ()}, left_out)
    side.walls, side.gaps = _walls(wc.configured(document, configuration))
    return side, []


# --------------------------------------------------------------------------------------------- matching

def _key(row: dict) -> tuple:
    radius = row["radius_mm"]
    return row["kind"], None if radius is None else f"{Decimal(radius):.6g}", row["material"] is None


def match(source: list[dict], reopened: list[dict]) -> tuple[list[tuple[int, int]], list[tuple[int, int]],
                                                            list[int], list[int]]:
    """``(pairs, moved, missing, added)``: the surfaces both sequences hold in the same order, those the file holds
    elsewhere, and those only one side has. Two sequences of the same kinds of surface are matched by position, unless
    they hold the same surfaces in another order."""
    a, b = [_key(r) for r in source], [_key(r) for r in reopened]
    if [k[0::2] for k in a] == [k[0::2] for k in b] and (a == b or Counter(a) != Counter(b)):
        return [(i, i) for i in range(len(a))], [], [], []
    pairs: list[tuple[int, int]] = []
    missing: list[int] = []
    added: list[int] = []
    for op, i0, i1, j0, j1 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        same = i1 - i0 == j1 - j0 and [k[0] for k in a[i0:i1]] == [k[0] for k in b[j0:j1]]
        if op == "equal" or op == "replace" and same and Counter(a) != Counter(b):
            pairs += list(zip(range(i0, i1), range(j0, j1)))
        else:
            missing += range(i0, i1)
            added += range(j0, j1)
    moved = []
    for i in list(missing):
        j = next((j for j in added if b[j] == a[i]), None)
        if j is not None:
            moved.append((i, j))
            missing.remove(i)
            added.remove(j)
    return pairs, moved, missing, added


def _name(row: dict) -> str:
    return f"{row['element']}/{row['element_surface']}"


# --------------------------------------------------------------------------------------------- what is compared

def _sag_difference(a: dict, b: dict) -> float | None:
    """The largest height difference of two profiles over the radius both are curved to, at ``SAG_SAMPLES`` radii."""
    from .cad.lens_model import FRONT, LensSurface

    def profile(row: dict) -> Any:
        surface = LensSurface("S", FRONT, 0.0, row["radius_mm"], row["conic"], tuple(row["aspheric_mm"]))
        quadratic = float(row["r2_coefficient"] or 0)

        def height(rho: float) -> float | None:
            sag = surface.profile_sag(rho)
            return None if sag is None else sag + quadratic * rho * rho

        return height

    reach = min(float(row["profile_semi_diameter_mm"]) for row in (a, b))
    first, second = profile(a), profile(b)
    largest = 0.0
    for k in range(SAG_SAMPLES):
        rho = reach * k / (SAG_SAMPLES - 1)
        za, zb = first(rho), second(rho)
        if za is None or zb is None:
            return None
        largest = max(largest, abs(zb - za))
    return largest


def _surface(log: _Log, a: dict, b: dict, where: str) -> None:
    start = len(log.findings)
    if a["radius_mm"] is None or b["radius_mm"] is None:
        log.text("shape", "radius_mm", where, a["radius_mm"] or "plane", b["radius_mm"] or "plane")
    else:
        log.number("shape", "radius_mm", where, a["radius_mm"], b["radius_mm"], length=True)
    for name in ("conic", "r2_coefficient"):
        log.number("shape", name, where, a[name] or "0", b[name] or "0")
    for i in range(max(len(a["aspheric_mm"]), len(b["aspheric_mm"]))):
        first, second = (row["aspheric_mm"][i] if i < len(row["aspheric_mm"]) else "0" for row in (a, b))
        log.number("shape", f"aspheric_r{2 * i + 4}", where, first, second)
    shapes = [f for f in log.findings[start:] if f["status"] == DIFFERENT]
    if shapes:
        largest = _sag_difference(a, b)
        for finding in shapes:
            finding["sag_difference_mm"] = largest
    for name, key in (("clear_diameter_mm", "clear_semi_diameter_mm"),
                      ("curved_diameter_mm", "profile_semi_diameter_mm"),
                      ("mechanical_diameter_mm", "mechanical_semi_diameter_mm")):
        log.number("extent", name, where, em._double(a[key]), em._double(b[key]), length=True)
    if a["material"] is not None:
        wall = ["none" if row.get("open_side_wall") else "opaque" for row in (a, b)]
        log.text("extent", "side_wall", where, *wall)
    log.text("coating", "coating", where, a["coating_id"], b["coating_id"])
    _diffractive(log, a.get("diffractive"), b.get("diffractive"), where)


def _diffractive(log: _Log, a: dict | None, b: dict | None, where: str) -> None:
    """The phase of a diffractive surface term by term, and the relief. Heights and walls are the base surface's."""
    if a is None or b is None:
        if a is not b:
            log.text("diffractive", "diffractive", where, *("none" if phase is None else "stated" for phase in (a, b)))
        return
    # The same phase can be stated about another normalization radius: compare C_i / r0^(2 i).
    terms = []
    with localcontext() as context:
        context.prec = 60
        for phase in (a, b):
            radius = Decimal(phase["normalization_radius_mm"])
            terms.append([Decimal(c) / radius ** (2 * i) for i, c in enumerate(phase["coefficients_rad"], start=1)])
    for i in range(max(map(len, terms))):
        first, second = (f"{row[i]:.15g}" if i < len(row) else "0" for row in terms)
        log.number("diffractive", f"phase_r{2 * i + 2}", where, first, second)
    log.number("diffractive", "diffraction_order", where, a["order"], b["order"])
    reliefs = [phase.get("relief") or {} for phase in (a, b)]
    for name in ("depth_um", "design_wavelength_nm", "blaze_order", "levels"):
        values = [relief.get(name) for relief in reliefs]
        if None not in values:
            log.number("diffractive", f"relief_{name}", where, values[0], values[1])
        elif values != [None, None]:
            log.add(NOT_COMPARED, "diffractive", f"relief_{name}", where, values[0], values[1],
                    _one_side(values[1]))
    ideal = [bool(phase.get("ideal_efficiency")) for phase in (a, b)]
    if ideal[0] != ideal[1]:
        log.add(NOT_COMPARED, "diffractive", "ideal_efficiency", where, ideal[0] or None, ideal[1] or None,
                _one_side(ideal[1] or None))


def _medium(log: _Log, source: _Side, reopened: _Side, a: dict, b: dict, where: str) -> None:
    from os_optics.native_library.materials import design_index

    names = [row["material"] for row in (a, b)]
    if None in names:
        log.text("medium", "medium", where, *(name or "air" for name in names))
        return
    waves = source.table["wavelengths"]["vacuum_nm"]
    if not waves:
        log.add(NOT_COMPARED, "medium", "refractive_index", where, names[0], names[1],
                reason="the source states no wavelength")
    first, second = source.materials[names[0]], reopened.materials[names[1]]
    for wave in waves:
        try:
            index = [design_index(m, m.dispersion, Decimal(wave)) for m in (first, second)]
        except (ValueError, ArithmeticError) as exc:
            log.add(NOT_COMPARED, "medium", "refractive_index", where, names[0], names[1],
                    reason=f"at {wave} nm: {exc}", wavelength_vacuum_nm=wave)
            continue
        status, difference = _agreement(index[0], index[1], INDEX_TOLERANCE)
        log.add(status, "medium", "refractive_index", where, *(f"{n:.9f}" for n in index), difference=difference,
                wavelength_vacuum_nm=wave, materials=names)
    if len(waves) < 2:
        _dispersion(log, first, second, where)
    glasses = [next(m for m in side.table["materials"] if m["material_id"] == material)
               for side, material in ((source, names[0]), (reopened, names[1]))]
    for name in dict.fromkeys(glasses[0]["loss_fields"] + glasses[1]["loss_fields"]):
        data = [g["definition"].get(name) if name in g["loss_fields"] else None for g in glasses]
        shown = [v if v is None or not isinstance(v, (dict, list)) else "stated" for v in data]
        if None in data:
            log.add(NOT_COMPARED, "medium", name, where, shown[0], shown[1], reason=_one_side(data[1]))
        elif all(_is_number(str(v)) for v in data):
            log.number("medium", name, where, shown[0], shown[1])
        else:
            log.add(SAME if data[0] == data[1] else DIFFERENT, "medium", name, where, shown[0], shown[1])


def _dispersion(log: _Log, a: Any, b: Any, where: str) -> None:
    """The index at the F and C lines. A design at one wavelength does not tell a crown from a flint of the same index
    there."""
    from os_optics.native_library.materials import design_index

    def index(material: Any, wave: Decimal) -> str | None:
        try:
            return f"{design_index(material, material.dispersion, wave):.9f}"
        except (ValueError, ArithmeticError):
            return None

    names = [a.material_id, b.material_id]
    known = "CONSTANT_INDEX" not in (a.dispersion.kind, b.dispersion.kind)
    for line, _, wave in em.standard_lines():
        if line == "d":
            continue
        first, second = index(a, wave), index(b, wave)
        if first is None and second is None:
            known = False
        elif first is None or second is None:
            log.add(NOT_COMPARED, "medium", "refractive_index", where, first, second, reason=f"at the {line} line: "
                    f"{_one_side(second)}", wavelength_vacuum_nm=str(wave))
        else:
            status, difference = _agreement(Decimal(first), Decimal(second), INDEX_TOLERANCE)
            log.add(status, "medium", "refractive_index", where, first, second, difference=difference,
                    wavelength_vacuum_nm=str(wave), materials=names)
    if not known:
        log.not_stated.append(f"dispersion of {where} ({' and '.join(dict.fromkeys(names))})")


def _one_side(reopened: Any) -> str:
    return f"only the {'source' if reopened is None else 'reopened file'} states it"


def _thickness(log: _Log, name: str, where: str, a: Any, b: Any) -> None:
    """Compare two smallest thicknesses (``_Side.walls``, ``_Side.gaps``)."""
    values: list[str | None] = []
    reasons: list[str] = []
    for role, found in (("source", a), ("reopened", b)):
        if isinstance(found, str):
            values.append(None)
            reasons.append(f"{role}: {found}")
            continue
        values.append(f"{found.value:.9g}")
        if found.value <= 0:
            log.crossings.append({"side": role, "where": where, "smallest_mm": values[-1], "at": _place(found)})
        if not found.tight:
            reasons.append(f"{role}: known only to lie between {found.bound:.9g} and {found.value:.9g} mm")
    if reasons:
        log.add(NOT_COMPARED, "wall", name, where, values[0], values[1], reason="; ".join(reasons))
        return
    change = b.value - a.value
    noise = float(RELATIVE) * max(abs(a.value), abs(b.value))
    status = SAME if change == 0 else WITHIN if abs(change) <= max(float(log.tolerance), noise) else DIFFERENT
    log.add(status, "wall", name, where, values[0], values[1], difference=f"{change:.6g}", source_at=_place(a),
            reopened_at=_place(b))


def _place(found: Any) -> dict[str, Any]:
    return {**({"r_mm": found.r_mm} if found.r_mm is not None else {"x_mm": found.x_mm, "y_mm": found.y_mm}),
            "region": found.region}


def _spacings(log: _Log, source: _Side, reopened: _Side, pairs: list[tuple[int, int]]) -> None:
    """Between each two matched surfaces that follow each other: the distance at the axis and the smallest one."""
    none = "no such glass or gap was measured"
    for (i, j), (i2, j2) in zip(pairs, pairs[1:]):
        a, a2, b, b2 = source.rows[i], source.rows[i2], reopened.rows[j], reopened.rows[j2]
        where = f"{_name(a)} to {_name(a2)}"
        with localcontext() as context:
            context.prec = 200
            lengths = [str(Decimal(q["z_mm"]) - Decimal(p["z_mm"])) for p, q in ((a, a2), (b, b2))]
        if i2 == i + 1 and a["material"] is not None:
            log.number("spacing", "centre_thickness_mm", where, *lengths, length=True)
            first = source.walls.get((a["element"], a["element_surface"]), (none, none))
            second = reopened.walls.get((b["element"], b["element_surface"]), (none, none))
            for name, x, y in zip(("smallest_thickness_mm", "edge_thickness_mm"), first, second):
                _thickness(log, name, where, x, y)
            continue
        log.number("spacing", "air_gap_mm", where, *lengths, length=True)
    # Between lenses, whatever aperture stands in the gap.
    lenses = [(source.rows[i], reopened.rows[j]) for i, j in pairs if source.rows[i]["kind"] == "REFRACTIVE"]
    for (a, b), (a2, b2) in zip(lenses, lenses[1:]):
        if a["material"] is None:
            first, second = (side.gaps.get(frozenset(((p["element"], p["element_surface"]),
                                                      (q["element"], q["element_surface"]))), none)
                             for side, p, q in ((source, a, a2), (reopened, b, b2)))
            _thickness(log, "smallest_air_gap_mm", f"{_name(a)} to {_name(a2)}", first, second)


def _system(log: _Log, source: _Side, reopened: _Side, pairs: list[tuple[int, int]]) -> None:
    a, b = source.table, reopened.table
    stops = [next((i for i, row in enumerate(side.rows) if row["stop"]), None) for side in (source, reopened)]
    names = [None if i is None else _name(side.rows[i]) for i, side in zip(stops, (source, reopened))]
    if None in stops:
        log.optional("system", "stop", names[0], names[1])
    else:
        log.add(SAME if tuple(stops) in pairs else DIFFERENT, "system", "stop", None, names[0], names[1])
    log.optional("system", "aperture_kind", a["aperture"]["kind"], b["aperture"]["kind"])
    if a["aperture"]["kind"] == b["aperture"]["kind"]:
        log.optional("system", "aperture_value", a["aperture"]["value"], b["aperture"]["value"])
    log.optional("system", "object_at_infinity", a["object"]["at_infinity"], b["object"]["at_infinity"])
    if not a["object"]["at_infinity"] or not b["object"]["at_infinity"]:
        log.optional("system", "object_distance_mm", a["object"]["distance_mm"], b["object"]["distance_mm"], length=True)
    log.optional("system", "image_distance_mm", a["image"]["distance_mm"], b["image"]["distance_mm"], length=True)
    diameters = [None if v is None else em._double(v) for v in (t["image"]["semi_diameter_mm"] for t in (a, b))]
    log.optional("system", "image_diameter_mm", *diameters, length=True)
    _list(log, "wavelength_vacuum_nm", *(t["wavelengths"]["vacuum_nm"] for t in (a, b)))
    _list(log, "wavelength_weight", *(t["wavelengths"]["weights"] for t in (a, b)))
    log.optional("system", "primary_wavelength", *(t["wavelengths"]["primary_index"] for t in (a, b)))
    log.optional("system", "field_type", a["fields"]["type"], b["fields"]["type"])
    _list(log, "field_point", *([c for point in t["fields"]["points"] for c in point] for t in (a, b)))
    # merit weights per field: the receiving program's merit function reads them (unstated on both sides: not_stated)
    _list(log, "field_weight", *(t["fields"].get("weights") or [] for t in (a, b)))
    for name in ("temperature_c", "pressure_pa", "air_model"):
        log.optional("system", name, a["environment"][name], b["environment"][name])


def _list(log: _Log, name: str, a: list[str], b: list[str]) -> None:
    if not a or not b:
        log.optional("system", name, a or None, b or None)
    elif len(a) != len(b):
        log.text("system", name, None, a, b)
    else:
        for i, (first, second) in enumerate(zip(a, b)):
            log.number("system", name, f"value {i + 1}", first, second)


def compare(source: dict, reopened: dict, *, configuration: str | None = None,
            reopened_configuration: str | None = None, tolerance_mm: Any = DEFAULT_TOLERANCE_MM,
            lens: str | None = None) -> dict[str, Any]:
    """The comparison of two Project documents (module docstring). ``status``: ``MATCH`` (every quantity both sides
    state agrees), ``DIFFERENT``, ``INCOMPLETE`` (nothing differs but a quantity was not compared) or ``REFUSED`` (a
    side is no coaxial sequence: ``refusals``). ``lens``: compare this component of the source alone, without the
    system."""
    tolerance = Decimal(str(tolerance_mm))
    first, refusals = _side("source", source, configuration, lens)
    second, more = _side("reopened file", reopened, reopened_configuration, None)
    base: dict[str, Any] = {"tolerances": {"length_mm": str(tolerance_mm), "relative": "1e-9", "index": "1e-6"},
                            "lens": lens}
    if first is None or second is None:
        return {"status": REFUSED, **base, "refusals": refusals + more, "counts": None, "surfaces": [], "findings": [],
                "not_stated": [], "surfaces_cross": [], "not_in_table": []}
    log = _Log(tolerance)
    pairs, moved, missing, added = match(first.rows, second.rows)
    for i in missing:
        log.add(DIFFERENT, "order", "surface", _name(first.rows[i]), i + 1, None, "the reopened file has no such surface")
    for j in added:
        log.add(DIFFERENT, "order", "surface", _name(second.rows[j]), None, j + 1, "the source has no such surface")
    for i, j in moved:
        log.add(DIFFERENT, "order", "surface", _name(first.rows[i]), i + 1, j + 1, "the surface is at another place in "
                "the sequence")
    for i, j in sorted(pairs + moved):
        a, b = first.rows[i], second.rows[j]
        _surface(log, a, b, _name(a))
        if a["kind"] == b["kind"] == "REFRACTIVE":
            _medium(log, first, second, a, b, _name(a))
    _spacings(log, first, second, pairs)
    if lens is None:
        _system(log, first, second, pairs)
    counts = Counter(f["status"] for f in log.findings)
    status = DIFFERENT if counts[DIFFERENT] else INCOMPLETE if counts[NOT_COMPARED] else MATCH
    rank = {DIFFERENT: 0, NOT_COMPARED: 1, WITHIN: 2}
    return {
        "status": status, **base, "refusals": [],
        "counts": {"compared": log.compared, "different": counts[DIFFERENT], "within_tolerance": counts[WITHIN],
                   "not_compared": counts[NOT_COMPARED]},
        "surfaces": [{"position": i + 1, "source": _name(first.rows[i]), "reopened_position": j + 1,
                      "reopened": _name(second.rows[j])} for i, j in sorted(pairs + moved)],
        "findings": sorted(log.findings, key=lambda f: rank[f["status"]]),
        "not_stated": log.not_stated, "surfaces_cross": log.crossings, "not_in_table": first.left_out + second.left_out,
    }


# --------------------------------------------------------------------------------------------- the command

def _reopen(path: Path, catalog: Path | None) -> tuple[dict, bytes, Path, dict | None]:
    """The Project of the re-imported file, its bytes and what the Engine's reader warned about."""
    from . import import_prescription as ip

    if path.suffix.lower() not in ip.SOURCE_SUFFIXES:
        path = tool.project_file(path)
        return *tool._project(path), path, None
    wc.refuse_unreadable(path, kind="file")
    if not path.is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"File does not exist: {path}")
    report: dict = {}
    project = ip._import_project(path, ip._materials(catalog), report)
    warnings = [{"code": w["code"], "message": w["message"], "location": w.get("location")}
                for w in report.get("warnings") or []] if ip._reader_reports_warnings() else None
    return project.payload(), path.read_bytes(), path, {"suffix": path.suffix.lower(), "warnings": warnings}


def _value(value: Any) -> str:
    if value is None:
        return "-"
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def markdown_text(report: dict) -> str:
    source, reopened = report["inputs"]["source"], report["inputs"]["reopened"]
    lines = ["# Comparison of an exported file with its source", "",
             f"Source `{em._md(source['name'])}` (SHA-256 `{source['sha256']}`), reopened "
             f"`{em._md(reopened['name'])}` (SHA-256 `{reopened['sha256']}`).", "", f"Result: **{report['status']}**."]
    if report["counts"] is not None:
        counts = report["counts"]
        lines[-1] += (f" {counts['compared']} quantities compared: {counts['different']} differ and "
                      f"{counts['within_tolerance']} agree within the tolerance ({report['tolerances']['length_mm']} mm). "
                      f"{counts['not_compared']} could not be compared.")
    if report["refusals"]:
        lines += ["", "## Not comparable", ""]
        lines += [f"- {r['side']}, {_value(r.get('where'))}: {r['code']}, {em._md(r['detail'])}" for r in report["refusals"]]
    for status, title in ((DIFFERENT, "Differences"), (NOT_COMPARED, "Not compared"), (WITHIN, "Within the tolerance")):
        rows = [f for f in report["findings"] if f["status"] == status]
        if not rows:
            continue
        lines += ["", f"## {title}", "", "| Where | Quantity | Source | Reopened | Change | Note |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for f in rows:
            note = f.get("reason") or ""
            if f.get("sag_difference_mm") is not None:
                note = f"profiles up to {f['sag_difference_mm']:.3g} mm apart"
            if f.get("materials"):
                note = f"{' and '.join(f['materials'])} at {f['wavelength_vacuum_nm']} nm in vacuum"
            cells = (f["where"] or "system", f["field"], _value(f["source"]), _value(f["reopened"]),
                     f.get("difference") or "", note)
            lines.append("| " + " | ".join(em._md(c) for c in cells) + " |")
    if report["surfaces_cross"]:
        lines += ["", "## Surfaces that cross", ""]
        lines += [f"- {c['side']}, {em._md(c['where'])}: {c['smallest_mm']} mm" for c in report["surfaces_cross"]]
    if report["not_in_table"]:
        lines += ["", "## Not in the surface table, not compared", ""]
        lines += [f"- {e['side']}, {_value(e['where'])}: {e['code']}, {em._md(e['detail'])}" for e in report["not_in_table"]]
    if report["not_stated"]:
        lines += ["", f"Neither side states: {', '.join(report['not_stated'])}."]
    reader = report["reader"]
    if reader is not None:
        lines += ["", "## Reader warnings", ""]
        if reader["warnings"] is None:
            lines += ["The installed Engine's reader does not report its warnings."]
        else:
            lines += [f"- {w['code']}: {em._md(w['message'])}" for w in reader["warnings"]] or ["None."]
    lines += ["", report["scope"]]
    return "\n".join(lines) + "\n"


SCOPE = ("Both sides are readings by the same Engine. This does not show how another program reads the file, and it "
         "compares nominal data only: no tolerances, image quality or manufacturing specification. Shapes, walls and gaps are "
         "those of the base surfaces, without a diffractive relief.")


def export_compare(args: Any) -> dict:
    out_dir = Path(args.out).absolute()
    try:
        tolerance = Decimal(args.tolerance_mm)
    except InvalidOperation:
        tolerance = Decimal(-1)
    if not tolerance.is_finite() or tolerance < 0:
        raise wc.WorkflowError("BAD_ARGUMENT", f"--tolerance-mm must be a length of 0 or more, got {args.tolerance_mm}")
    project_path = tool.project_file(args.project)
    document, data = tool._project(project_path)
    keep = (project_path, args.file, args.catalog)
    wc.check_output(out_dir, args.overwrite, PRODUCED, keep=keep)
    reopened, other, file, reader = _reopen(Path(args.file).absolute(), args.catalog)
    result = compare(document, reopened, configuration=args.configuration,
                     reopened_configuration=args.file_configuration, tolerance_mm=args.tolerance_mm, lens=args.lens)
    report = {
        "schema": SCHEMA, "schema_version": SCHEMA_VERSION, "status": result.pop("status"),
        "inputs": {"source": {"name": project_path.name, "sha256": wc.sha256_bytes(data),
                              "configuration": args.configuration},
                   "reopened": {"name": file.name, "sha256": wc.sha256_bytes(other),
                                "configuration": args.file_configuration}},
        "producer": {"kit_version": _version.__version__, **wc.engine_identity()},
        "reader": reader, **result, "scope": SCOPE,
    }
    out = wc.prepare_output(out_dir, args.overwrite, PRODUCED, keep=keep)
    wc.write_text_atomic(out / JSON_NAME, wc.json_text(report))
    wc.write_text_atomic(out / MD_NAME, markdown_text(report))

    def brief(status: str) -> dict:
        return wc.bounded([{k: f[k] for k in ("where", "field", "source", "reopened")} for f in report["findings"]
                           if f["status"] == status], SHOWN)

    return {"status": report["status"], "out": out.as_posix(), "files": {"json": JSON_NAME, "md": MD_NAME},
            "counts": report["counts"], "different": brief(DIFFERENT), "not_compared": brief(NOT_COMPARED),
            "surfaces_cross": len(report["surfaces_cross"]),
            "not_in_table": sorted({e["code"] for e in report["not_in_table"]}),
            "refused": wc.bounded([{k: r.get(k) for k in ("side", "code", "where")} for r in report["refusals"]], SHOWN),
            "reader_warnings": None if reader is None or reader["warnings"] is None
            else sorted({w["code"] for w in reader["warnings"]})}


def add_parser(commands: Any) -> None:
    """The ``compare`` subcommand of ``os-optics-kit export``."""
    parser = commands.add_parser(
        "compare", help="compare an exported and re-imported file with its source Project",
        description="Read FILE again and compare it with PROJECT surface by surface: radii, aspheres, thicknesses, air "
        "gaps, clear, curved and mechanical diameters, smallest walls and gaps, glasses, coatings, order and system "
        "data. Writes OUT/comparison.json and OUT/comparison.md. Exit 0 MATCH, 1 DIFFERENT or REFUSED (a side is not "
        "a coaxial sequence), 2 INCOMPLETE (nothing differs, but something could not be compared), 4 invalid input.")
    parser.add_argument("project", type=Path, help="the source Project JSON, or a run directory")
    parser.add_argument("file", type=Path, help="the file to check: .zmx, .seq or .len, or a Project JSON made from it")
    parser.add_argument("--out", type=Path, required=True, help="the output directory (new or empty, or --overwrite)")
    parser.add_argument("--configuration", metavar="ID", help="the configuration of PROJECT that was exported")
    parser.add_argument("--file-configuration", metavar="ID", help="the configuration of FILE, when it has several")
    parser.add_argument("--lens", metavar="ID", help="compare this component of PROJECT alone, without the system: for "
                        "a file of one lens, such as a STEP solid opened with 'cad import'")
    parser.add_argument("--tolerance-mm", default=DEFAULT_TOLERANCE_MM, metavar="MM",
                        help=f"lengths this close agree (default {DEFAULT_TOLERANCE_MM})")
    parser.add_argument("--catalog", type=Path, help="public optical catalog JSON for the glasses FILE names (default: "
                        "the active catalog)")
    parser.add_argument("--overwrite", action="store_true", help="replace this command's outputs in --out")
