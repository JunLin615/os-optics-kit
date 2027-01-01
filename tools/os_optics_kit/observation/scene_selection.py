"""Choose bounded examples of counted receiver crossings without requesting a trace or completing a run."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator
from itertools import islice, zip_longest
import math

from .._path_records import index, number, text, vector
from ._measure import _check_identifiers, _common_selection
from .evidence import COLUMNS, _xyz, crossing_rows
from .paths import MissingEvidence, select as select_paths
from .paths.history import CLASSES
from .paths.statistics import source_key
from .views import window

_BATCH = 2048


def _address(row: dict) -> tuple:
    return text(row["source_id"], "source_id"), index(row["spectral_index"]), index(row["row_index"])


def _attach(row: dict, example: dict) -> dict:
    """Join a representative only to its native crossing, never by emission number alone."""
    fields = (*COLUMNS, "observation_id", "wavelength_nm", "path_id", "parent_path_id", "crossing_index",
              "history_complete", "origin_mm", "launch_direction", "launch_power_W", "termination",
              "previous_row_index", "is_last", "source_owner_id", "on_area", "accepted")
    if any(k in row and row[k] != example.get(k) for k in fields):
        raise ValueError("representative disagrees with its recorded crossing")
    if "events" in row:
        # Compact crossing events lack positions. Shared interactions still have to agree in order.
        a, b = row["events"], example.get("events")
        if not isinstance(b, list) or len(a) != len(b) or any(
                any(detail.get(k) != v for k, v in event.items()) for event, detail in zip(a, b)):
            raise ValueError("representative disagrees with recorded interactions")
    return {**row, **example, "_example": True}


def _records(evidence: dict, plane_id: str, columns: bool) -> Iterator[dict]:
    history, identity = evidence.get("history") or {}, evidence.get("identity") or {}
    for field in ("engine_input_hash", "trace_hash", "project_hash", "result_hash", "engine_build_id"):
        if history.get(field) and identity.get(field) and history[field] != identity[field]:
            raise ValueError(f"sample history has a different {field}")
    plane = evidence["planes"][plane_id]
    lines = plane["lines"]
    positions = {}
    for i, line in enumerate(lines):
        if line.get("scatter_surface_id") is None:
            line_key = line["source_id"], line["spectral_index"]
            if line_key in positions:
                raise ValueError("ambiguous native sampled line")
            positions[line_key] = i
    representatives: dict[tuple, dict] = {}
    for row in history.get("representatives", ()):
        if row["observation_id"] != plane_id:
            continue
        key = _address(row)
        if key in representatives or key[:2] not in positions or row["counted"] is not True:
            raise ValueError("invalid or ambiguous receiver representative")
        representatives[key] = row

    if columns:
        rows = crossing_rows(evidence, plane_id)
    else:
        # The representative list is an illustration only, never the entire measured population.
        rows = ({**row, "line_index": positions[key[:2]]} for key, row in list(representatives.items()))
    counts: Counter = Counter()
    visits = set()
    for row in rows:
        i = row["line_index"]
        line = lines[i]
        if not isinstance(row["counted"], bool):
            raise ValueError("counted must be boolean")
        if not row["counted"]:
            continue
        if row.get("scatter_surface_id") is None:
            example = representatives.pop(_address(row), None)
            if example is not None:
                row = _attach(row, example)
        if (row["wavelength_nm"] != line["wavelength_nm"] or index(row["row_index"]) >= line["crossing_count"]
                or index(row["sample_index"]) >= line["sample_count"]):
            raise ValueError("record is inconsistent with its sampled line")
        if row.get("path_id") is not None and row.get("crossing_index") is not None:
            visit = i, row["sample_index"], text(row["path_id"], "path_id"), index(row["crossing_index"])
            if visit in visits:
                raise ValueError("duplicate receiver visit for one sampled branch")
            visits.add(visit)
        counts[i] += 1
        point = row.get("point_mm")
        if point is None:
            raise MissingEvidence("a recorded crossing needs a receiver frame or a world-space point")
        if plane["frame"] and row.get("path_id") is not None:
            # A representative adds position information. Its end must be this plane's actual hit.
            expected, direction = _xyz(plane["frame"], row)
            scale = max(1., *map(abs, expected), *map(abs, plane["frame"]["center_mm"]))
            if (math.dist(expected, vector(point)) > max(1e-8, 128 * math.ulp(scale)) or
                    ("direction" in row and math.dist(direction, vector(row["direction"])) > 1e-8)):
                raise ValueError("recorded point or direction disagrees with its receiver frame")
        yield row
    if representatives:
        raise ValueError("representative has no matching counted crossing")
    for i, line in enumerate(lines):
        n = line["counted_crossing_count"]
        if counts[i] > n or columns and counts[i] != n:
            raise ValueError("inconsistent counted crossing total")
    if not columns and not counts and any(line["counted_crossing_count"] for line in lines):
        raise MissingEvidence("no individual crossing columns or counted examples on this receiver")


def _basis(row: dict) -> str:
    # The path list can extend beyond the receiver. Only the history prefix on this exact visit is usable.
    events = row.get("events")
    if (row.get("history_complete") is not True or events is None or row.get("origin_mm") is None
            or row.get("path_id") is None or any(e.get("point_mm") is None for e in events)):
        return "point"
    if not events:
        return "direct" if row.get("parent_path_id") is None else "point"
    if events[-1].get("path_id", row["path_id"]) != row["path_id"]:
        raise ValueError("recorded final interaction belongs to a different branch")
    return "representative" if row.get("_example") else "events"


def _item(row: dict) -> dict:
    item = {k: row.get(k) for k in ("class", "orders", "source_id", "spectral_index", "wavelength_nm", "sample_index",
                                   "row_index", "line_index", "path_id", "crossing_index", "power_W", "basis")}
    point = vector(row["point_mm"])
    points, events = [], []
    if row["basis"] != "point":
        points.append(vector(row["origin_mm"]))
        for e in row["events"]:
            vertex = vector(e["point_mm"])
            events.append(dict(surface_id=e.get("surface_id"), event=e.get("event"), kind=e.get("kind"),
                               groups=list(e.get("groups") or ()), point_mm=vertex))
            points.append(vertex)
        points.append(point)
    return dict(item, point_mm=point, points_mm=points, events=events)


def _shortlist(rows: list[dict], limit: int) -> list[dict]:
    """Within a class prefer full paths, then distinct emissions, power and stable native identity."""
    first: list[dict] = []
    other: list[dict] = []
    launches, endpoints, seen = set(), set(), set()
    for row in sorted(rows, key=lambda r: (
        r["basis"] == "point", -r["power_W"], r["source_id"], r["sample_index"], r["spectral_index"],
        r["line_index"], r["row_index"],
    )):
        # Shared spectra can carry the same geometry. A return to the same point in another
        # direction, or a separate recorded visit on the branch, is still a distinct crossing.
        launch = source_key(row) or row["line_index"], row["sample_index"]
        endpoint = (launch, row.get("crossing_index"), tuple(row["point_mm"]),
                    row["direction_u"], row["direction_v"], row["direction_n"])
        if row["basis"] == "point":
            if endpoint in endpoints:
                continue
        else:
            geometry = endpoint, tuple(row["origin_mm"]), tuple(tuple(e["point_mm"]) for e in row["events"])
            if geometry in seen:
                continue
            seen.add(geometry)
        endpoints.add(endpoint)
        (other if launch in launches else first).append(row)
        launches.add(launch)
    return sorted(first + other, key=lambda r: r["basis"] == "point")[:limit]


def select_scene(evidence: dict, plane_id: str, *, limit: int = 32, select: dict | None = None,
                 view: dict | None = None) -> dict:
    """Select true hits from validated evidence. Paths require explicit physical interaction positions.

    Counts describe the entire matched set before display sampling. With no native columns the only
    selectable rows are the recorded examples, reported separately from the plane-wide count.
    """
    if not 1 <= index(limit) <= 512:
        raise ValueError("limit must be an integer in [1, 512]")
    plane = evidence["planes"].get(text(plane_id, "plane"))
    if plane is None:
        raise ValueError(f"receiver {plane_id!r} was not retained in this evidence")
    if not plane["lines"]:
        raise MissingEvidence("this receiver has no sampled-source lines")
    if select is not None and not isinstance(select, dict):
        raise ValueError("select must be an object")
    if (select or {}).get("counted", True) is not True:
        raise ValueError("scene selection includes only counted crossings")
    request = dict(kind="paths", plane=plane_id, select=select or {})
    opts = _common_selection(request, evidence.get("frames", {}), evidence.get("groups", {}))
    _check_identifiers(request, opts, plane, evidence)
    gate = window(view) if view is not None else None
    columns = evidence.get("crossing_columns", True)
    eligible = (r for r in _records(evidence, plane_id, columns) if gate is None or gate.accepts(r))
    buckets: dict[str, list[dict]] = defaultdict(list)
    classes: Counter = Counter()
    samples = set()
    samples_known = True
    unresolved = available = 0
    omitted = []
    # Avoid a second full copy of a large sampled run. Only a batch, launch identities and
    # up to limit candidates per class need to survive the ordinary path filters.
    while True:
        batch = list(islice(eligible, _BATCH))
        gaps: dict = {}
        for row in select_paths(batch, opts, coverage=gaps):
            if number(row["power_W"]) < 0:
                raise ValueError("power_W must be nonnegative")
            source = source_key(row)
            samples_known &= source is not None
            samples.add((source, row["sample_index"]))
            row["basis"] = _basis(row)
            available += row["basis"] != "point"
            classes[row["class"]] += 1
            buckets[row["class"]].append(row)
        unresolved += gaps["unresolved_crossings"]
        omitted.append(gaps["unresolved_power_W"])
        for label, rows in buckets.items():
            buckets[label] = _shortlist(rows, limit)
        if len(batch) < _BATCH:
            break
    turns = zip_longest(*(buckets[k] for k in CLASSES if k in buckets))
    chosen = (row for turn in turns for row in turn if row is not None)
    items = [_item(row) for row in islice(chosen, limit)]
    paths = sum(bool(item["points_mm"]) for item in items)
    history = evidence.get("history") or {}
    return dict(
        observation_id=plane_id, limit=limit, coverage="crossings" if columns else "representatives",
        counted_crossings=sum(line["counted_crossing_count"] for line in plane["lines"]),
        matched_crossings=sum(classes.values()), matched_samples=len(samples) if samples_known else None,
        classes=dict(classes), available_paths=available,
        shown_paths=paths, shown_points=len(items) - paths, items=items,
        history_truncated=any(history.get(k) for k in ("truncated", "crossings_truncated", "paths_truncated")),
        unresolved_crossings=unresolved, unresolved_power_W=None if None in omitted else math.fsum(omitted),
    )
