"""Pure observation operations on one receiver and one saved set of crossings."""

from __future__ import annotations

import math

from ._support import model_limits, selected_lines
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
    if isinstance(board, dict) and "z_range_mm" in board and "size_mm" in board:
        selection.setdefault("board", board)
    if groups:
        selection.setdefault("surface_groups", groups)
    if item["kind"] == "paths":
        for key in ("axes", "surface_groups", "board"):
            if key in item.get("options", {}):
                if key in item.get("select", {}) and selection[key] != item["options"][key]:
                    raise ValueError(f"select.{key} and options.{key} must use the same interpretation")
                selection[key] = item["options"][key]
    return selection


def _counted_only(item):
    return item.get("counted", item.get("select", {}).get("counted", True))


def _check_identifiers(item, selection, plane, evidence):
    """Reject unknown *declared* IDs. A valid spatial or angular window can still have zero crossings."""
    lines = plane["lines"]
    available = {
        "observation_ids": {item["plane"]},
        "source_ids": {line["source_id"] for line in lines},
        "spectral_indices": {line["spectral_index"] for line in lines},
    }
    history = evidence.get("history") or {}
    groups = set((history.get("selection") or {}).get("surface_groups", {}))
    groups.update(selection.get("surface_groups", {}))
    if groups:
        available.update(groups=groups, axes=groups)
    for key, known in available.items():
        if key in selection and (not selection[key] or set(selection[key]).difference(known)):
            raise ValueError(f"{key} must select from {sorted(known)} on {item['plane']}")
    if "source_ids" in selection and "spectral_indices" in selection:
        if not any(line["source_id"] in selection["source_ids"] and
                   line["spectral_index"] in selection["spectral_indices"] for line in lines):
            raise ValueError("selected sources have no such spectral lines")


def _restrict(rows, item, selection, coverage):
    from .paths import MissingEvidence, select
    from .paths.history import CLASSES

    rule = item.get("crossing", "all")
    if rule != "all":
        key = "crossing_index" if rule == "first" else "is_last"
        if any(row.get(key) is None for row in rows):
            raise Missing(f"{rule} crossing needs complete same-plane history before filtering")
        rows = [row for row in rows if row[key] == (0 if rule == "first" else True)]
    if _counted_only(item):
        rows = [row for row in rows if row["counted"]]
    if "view" in item:
        from .views import window

        view = window(item["view"])
        rows = [row for row in rows if view.accepts(row)]
    opts = item.get("options", {})
    labels = []
    if item["kind"] == "views":
        labels.extend(opts.get("main_classes", []))
    if item["kind"] == "chart":
        for names in opts.get("layers", {}).values():
            labels.extend(names)
    if set(labels) - set(CLASSES):
        raise ValueError(f"unknown path classes, select from {list(CLASSES)}")
    if item.get("select") or labels:
        try:
            rows = select(rows, selection, coverage=coverage)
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

        # The recorded receiver and filters constrain which portion of a requested window is known.
        if frame:
            opts["frame"] = frame
        opts["counted_only"] = _counted_only(item)
        if "region_mm" in selection:
            opts["selection_region_mm"] = selection["region_mm"]
        if "view" in item:
            opts["selection_view"] = item["view"]
        if selection.get("counted") is False:
            opts["selection_unaccepted"] = True
        return view_metrics(rows, opts)
    from .imaging import focus_scan, spot_metrics

    if board and not set(opts).intersection({"target_uv_mm", "target_mm", "targets"}):
        opts.setdefault("board", board)
    if not rows:
        raise Missing(f"no selected rays to measure {kind}")
    return (spot_metrics if kind == "spot" else focus_scan)(rows, opts)


def _population(item, evidence, frames, groups, by_plane):
    pid = item["plane"]
    plane = evidence["planes"][pid]
    if not plane["lines"]:
        raise Missing("this receiver has no sampled-source lines, consult beam readings or imaging when applicable")
    if not evidence.get("crossing_columns", True):
        raise Missing("this snapshot did not retain individual crossing columns")
    selection = _common_selection(item, frames, groups)
    _check_identifiers(item, selection, plane, evidence)
    if pid not in by_plane:
        by_plane[pid] = list(crossing_rows(evidence, pid))
    coverage: dict = {}
    rows = _restrict(by_plane[pid], item, selection, coverage)
    lines = list(selected_lines(plane, selection))
    if any(line.get("power_out_of_scope_at") for line in lines):
        coverage["power_out_of_scope"] = True
    if issues := model_limits(evidence, pid, lines):
        coverage["model_limits"] = issues
    return rows, selection, coverage


def _via(item, rows, coverage, evidence, frames, groups, by_plane):
    """Constrain the destination by a proven earlier visit. Only destination weights contribute."""
    from .paths import join_paths

    prior = {"kind": "flux", **item["via"]}
    history = evidence.get("history") or {}
    if (not {item["plane"], prior["plane"]}.issubset(history.get("observation_ids", ()))
            or (history.get("selection") or {}).get("detail") not in ("crossings", "events")):
        raise Missing("via needs crossing history on both receiver planes from one trace")
    if history.get("crossings") and "preceding_observation_id" not in history["crossings"][0]:
        raise Missing("snapshot has no cross-plane predecessors")
    earlier, _, gaps = _population(prior, evidence, frames, groups, by_plane)
    pairs = join_paths(rows, earlier, history=history)
    missing = [r["index"] for r in pairs["unmatched_left"] if r["status"] == "unresolved"]
    coverage["via"] = {
        "plane": prior["plane"], "selected_upstream": len(earlier), "upstream_coverage": gaps,
        "matched": len(pairs["matches"]), "unmatched": len(pairs["unmatched_left"]) - len(missing),
        "unresolved": len(missing), "unresolved_power_W": math.fsum(rows[i]["power_W"] for i in missing),
        "basis": "nearest matching ancestor before each selected destination, destination power only",
    }
    return [rows[m["left"]] for m in pairs["matches"]]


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
        return evidence["ledger"], {"basis": "Engine power balance, all sources",
                                    "model_limits": model_limits(evidence)}
    if kind == "records":
        history = evidence.get("history")
        if history is None:
            raise Missing("no sampled history in this snapshot")
        summary = {k: v for k, v in history.items() if k not in {"crossings", "paths", "surface_groups"}}
        if "plane" in item:
            if item["plane"] not in summary["observation_ids"]:
                raise Missing(f"no recorded history on {item['plane']!r}")
            summary["observation_ids"] = [item["plane"]]
            for name in ("coverage", "summaries", "representatives"):
                summary[name] = [r for r in summary.get(name, ()) if r["observation_id"] == item["plane"]]
        return summary, {"basis": "selected planes, launch and termination counts are global",
                         "truncated": history.get("truncated", False)}
    pid = item["plane"]
    plane = evidence["planes"].get(pid)
    if plane is None:
        raise Missing(f"receiver {pid!r} was not recorded")
    if kind == "power":
        info = plane_info(plane)
        if item.get("options", {}).get("bounds") and not info["bounds_computed"]:
            info["bounds_issue"] = "saved evidence did not compute plane_bounds"
        return info, {"plane": pid, "basis": "whole registered plane", "model_limits": model_limits(evidence, pid)}
    rows, selection, unresolved = _population(item, evidence, frames, groups, by_plane)
    if "via" in item:
        rows = _via(item, rows, unresolved, evidence, frames, groups, by_plane)
    frame = plane["frame"]
    coverage = {
        **unresolved,
        "plane": pid, "basis": "sampled sources only", "crossing": item.get("crossing", "all"),
        "counted_only": _counted_only(item), "raw_crossings": len(by_plane[pid]),
        "selected_crossings": len(rows), "with_history": sum(r.get("events") is not None for r in rows),
        "selected_power_W": math.fsum(r["power_W"] for r in rows),
        "excluded_beam_arrivals": plane["beam_arrivals"], "convergence": "unchecked",
        "policy": {k: item[k] for k in ("select", "view", "via", "options") if k in item},
    }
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
