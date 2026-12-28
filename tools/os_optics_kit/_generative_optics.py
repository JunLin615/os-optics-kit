"""Inline glasses and stop sizing for generative_optical_design prescriptions."""

from __future__ import annotations

from decimal import Decimal
from itertools import count
import math
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ._generative_geometry import Geometry

# F, d, C in increasing wavelength order. Upstream lens/rt.py gives the lines
# and gui/export.py gives the relative weights, with d as the primary.
LINES_NM = tuple(map(Decimal, ("486.1327", "587.5618", "656.2725")))
WEIGHTS = tuple(map(Decimal, (1, 2, 1)))


def materials(elements: tuple[dict, ...]) -> tuple[tuple, list[dict]]:
    """Keep the source name on each glass, including when it cannot serve as a native identifier."""
    from os_optics.prescription import SourceLocation, ir

    definitions: dict = {}
    mapping = []
    # Reserve all native IDs before assigning IDs to names outside the Engine's alphabet.
    reserved = {row["glass"] for row in elements}
    spare_ids = (f"GLASS-{i}" for i in count(1) if f"GLASS-{i}" not in reserved)
    for i, row in enumerate(elements):
        name = row["glass"]
        if len(name) > 200 or name != name.strip() or not name.isprintable():
            raise ValueError(f"element {i + 1}: glass must be a printable name of up to 200 characters without padding")
        if name.upper() in {"AIR", "VACUUM"}:
            raise ValueError(f"element {i + 1}: {name!r} is reserved for a surrounding medium")
        samples = {key: row[key] for key in ("nF", "nd", "nC")}
        dispersion = ir.TabulatedIndexDefinition(LINES_NM, tuple(samples.values()))
        if name not in definitions:
            identifier = name if re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]{0,63}", name) else next(spare_ids)
            definitions[name] = ir.MaterialDefinition(
                identifier, dispersion, LINES_NM[0], LINES_NM[-1], SourceLocation(section=f"element {i + 1}"),
                display_name=name, absorption_per_mm=Decimal(0),
                basis="Supplied F, d, C indices with surrounding n=1 and zero bulk loss assumed.",
            )
        elif definitions[name].dispersion != dispersion:
            raise ValueError(f"element {i + 1}: conflicting nF, nd or nC for glass {name!r}")
        mapping.append({"id": definitions[name].name, "glass": name, **{k: str(n) for k, n in samples.items()}})
    return tuple(definitions.values()), mapping


def physical_stop(geometry: Geometry, stop_radius_mm: float | None) -> tuple[Decimal, dict]:
    """Size the hole at the actual stop plane. An explicit radius is in source millimetres."""
    before = geometry.surfaces[:geometry.stop_index]
    report: dict = {"z_mm": math.fsum(s.thickness_mm for s in before)}
    if stop_radius_mm is None:
        # A collimated d-line ray entering at EFL/(2N) reaches a height
        # scaled by the front group's signed paraxial transfer to the stop.
        entrance = geometry.efl_mm / (2 * float(geometry.source["f_number"]))
        radius = abs(geometry.stop_height_ratio) * entrance
        if not 0 < radius < math.inf:
            raise ValueError("cannot estimate the physical stop radius, supply --stop-radius-mm")
        source_radius = radius / geometry.scale
        if not 0 < source_radius < math.inf:
            raise ValueError("estimated source stop radius is out of range, supply --stop-radius-mm")
        scaled_radius = Decimal(str(radius))
        report.update(method="paraxial_estimate", entrance_radius_mm=entrance,
                      stop_height_ratio=geometry.stop_height_ratio)
    else:
        if isinstance(stop_radius_mm, bool) or not 0 < stop_radius_mm < math.inf:
            raise ValueError("stop_radius_mm must be a finite positive radius in source mm")
        source_radius = stop_radius_mm
        scaled_radius = Decimal(str(geometry.scale)) * Decimal(str(stop_radius_mm))
        radius = float(scaled_radius)
        if not 0 < radius < math.inf:
            raise ValueError("scaled stop_radius_mm must be finite and positive")
        report.update(method="override")
    report.update(radius_mm=radius, source_radius_mm=source_radius)
    return scaled_radius, report
