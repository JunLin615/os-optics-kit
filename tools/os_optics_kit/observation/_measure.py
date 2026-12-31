"""Pure observation operations on one receiver and one saved set of crossings."""

from __future__ import annotations

import math

from .evidence import crossing_rows, plane_info


class Missing(ValueError):
    """A requested quantity cannot be supported by this evidence."""


def placement(frames, options):
    if extra := set(options) - {"points_mm", "board"}:
        raise ValueError(f"unknown placement options {sorted(extra)}")
    result = {"frames": frames, "basis": "geometric reference only"}
    if "points_mm" in options:
        from .imaging import mirror_point

        board = options.get("board", frames.get("board"))
        if not board:
            raise Missing("supply a board with center_mm and normal for reflection")
        points = options["points_mm"]
        result["points_mm"] = points
        result["reflected_mm"] = [mirror_point(point, board) for point in points]
    elif not frames:
        raise Missing("supply array geometry, frames or points_mm with a board")
    return result


def _common_selection(item, frames, groups):
    selection = dict(item.get("select", {}))
    board = frames.get("board")
    if board and "z_range_mm" in board and "size_mm" in board:
        selection.setdefault("board", board)
    if groups:
        selection.setdefault("surface_groups", groups)
    if item["kind"] == "paths":
        for key in ("axes", "surface_groups", "board"):
            if key in item.get("options", {}):
                selection[key] = item["options"][key]
    return selection


def _restrict(rows, item, selection):
    from .paths import MissingEvidence, select

    rule = item.get("crossing", "all")
    if rule != "all":
        key = "crossing_index" if rule == "first" else "is_last"
        if any(row.get(key) is None for row in rows):
            raise Missing(f"{rule} crossing needs complete same-plane history before filtering")
        rows = [row for row in rows if row[key] == (0 if rule == "first" else True)]
    if item.get("counted", True):
        rows = [row for row in rows if row["counted"]]
    if "view" in item:
        from .views import window

        view = window(item["view"])
        rows = [row for row in rows if view.accepts(row)]
    labels = item["kind"] in ("chart", "views") and (
        item.get("options", {}).get("layers") or item.get("options", {}).get("main_classes"))
    if item.get("select") or labels:
        try:
            rows = select(rows, selection)
        except MissingEvidence as exc:
            raise Missing(str(exc)) from exc
    return rows


def _measure(rows, item, frame, frames, selection):
    kind, opts = item["kind"], dict(item.get("options", {}))
    board = frames.get("board")
    if kind == "flux":
        from .paths import crossing_stats

        return crossing_stats(rows)
    if kind == "paths":
        from .paths import path_metrics

        for name in ("board", "axes", "surface_groups"):
            if name in selection:
                opts.setdefault(name, selection[name])
        return path_metrics(rows, opts)
    if kind == "chart":
        from .charts import chart_metrics

        if frame:
            opts.setdefault("image", frame)
        if "source" in frames:
            opts.setdefault("source", frames["source"])
        if board and "image_to_source" not in opts:
            opts.setdefault("board", board)
        return chart_metrics(rows, opts)
    if frame:
        opts.setdefault("frame", frame)
    if kind == "views":
        from .views import view_metrics

        return view_metrics(rows, opts)
    from .imaging import focus_scan, spot_metrics

    if board and not set(opts).intersection({"target_uv_mm", "target_mm", "targets"}):
        opts.setdefault("board", board)
    if not rows:
        raise Missing(f"no selected rays to measure {kind}")
    return (spot_metrics if kind == "spot" else focus_scan)(rows, opts)


def measure(item, evidence, frames, groups, by_plane):
    """Return a result plus the observation population that actually supported it."""
    kind = item["kind"]
    if kind == "placement":
        return placement(frames, item.get("options", {})), {"basis": "geometry"}
    if evidence is None:
        raise Missing("no evidence supplied or available within the selected computation policy")
    if kind == "ledger":
        if evidence.get("ledger") is None:
            raise Missing("this snapshot did not compute power_ledger")
        return evidence["ledger"], {"basis": "Engine power balance, all sources"}
    if kind == "records":
        history = evidence.get("history")
        if history is None:
            raise Missing("no sampled history in this snapshot")
        summary = {k: v for k, v in history.items() if k not in {"crossings", "paths", "surface_groups"}}
        return summary, {"basis": "recorded samples", "truncated": history.get("truncated", False)}
    pid = item["plane"]
    plane = evidence["planes"].get(pid)
    if plane is None:
        raise Missing(f"receiver {pid!r} was not recorded")
    if kind == "power":
        return plane_info(plane), {"plane": pid, "basis": "whole registered plane"}
    if not plane["lines"]:
        raise Missing("this receiver has no sampled-source lines, consult beam readings or imaging when applicable")
    if pid not in by_plane:
        by_plane[pid] = list(crossing_rows(evidence, pid))
    all_rows = by_plane[pid]
    selection = _common_selection(item, frames, groups)
    rows = _restrict(all_rows, item, selection)
    frame = plane["frame"]
    coverage = {
        "plane": pid, "basis": "sampled sources only", "crossing": item.get("crossing", "all"),
        "counted_only": item.get("counted", True), "raw_crossings": len(all_rows),
        "selected_crossings": len(rows), "with_history": sum(r.get("events") is not None for r in rows),
        "selected_power_W": math.fsum(r["power_W"] for r in rows),
        "excluded_beam_arrivals": plane["beam_arrivals"], "convergence": "unchecked",
        "policy": {k: item[k] for k in ("select", "view", "options") if k in item},
    }
    if any(line.get("power_out_of_scope_at") for line in plane["lines"]):
        coverage["power_out_of_scope"] = True
    return _measure(rows, item, frame, frames, selection), coverage


def decision(result, test):
    """Optional scalar threshold decision. Preserve the measurement even when its test cannot be made."""
    if test is None:
        return {"state": "not_requested"}
    try:
        if not isinstance(test, dict) or set(test) - {"path", "min", "max"} or not {"min", "max"} & test.keys():
            raise ValueError("test takes a result path and min and/or max")
        value = result
        for key in test["path"].split("."):
            value = value[int(key)] if isinstance(value, list) else value[key]
        for x in (value, *(test[k] for k in ("min", "max") if k in test)):
            if type(x) not in (int, float) or not math.isfinite(x):
                raise ValueError("test needs a finite available scalar and finite limits in its units")
        lo, hi = test.get("min", -math.inf), test.get("max", math.inf)
        if lo > hi:
            raise ValueError("minimum exceeds maximum")
        return {"state": "met" if lo <= value <= hi else "missed", "test": test, "value": value}
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        return {"state": "undecided", "test": test, "reason": str(exc)}
