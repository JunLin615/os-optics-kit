"""Applicability of a named quantity, shared by threshold tests and search reductions."""

from __future__ import annotations

_COUNTS = frozenset(("samples", "crossings", "branches", "effective_samples", "main_samples", "main_crossings",
                     "main_effective_samples", "inside_count", "outside_count", "coverage_threshold_W"))


def selected_lines(plane, selection):
    """Select emission lines even if a window had no hits. Non-spectral filters cannot prove model validity."""
    low, high = selection.get("wavelength_nm", (0, float("inf")))
    for line in plane["lines"]:
        if (("source_ids" not in selection or line["source_id"] in selection["source_ids"])
                and ("spectral_indices" not in selection or line["spectral_index"] in selection["spectral_indices"])
                and low <= line["wavelength_nm"] <= high):
            yield line


def model_limits(evidence, pid=None, lines=None):
    """Respect native findings on the affected light. Preserve limited measurements as estimates."""
    findings = [item for item in evidence.get("model_issues") or ()
                if pid is None or pid in item.get("affected_observation_ids", ())]
    if not findings:
        return []
    try:
        from os_optics.local.validity import finding_quantity_kinds
        from os_optics.results.handoff import model_scope
    except ImportError:
        # A portable snapshot is still readable without its originating model-scope implementation.
        return sorted({item["code"] for item in findings})
    relevant = {"GEOMETRY", "POWER"}
    if lines is None:
        return sorted({item["code"] for item in findings
                       if relevant.intersection(t.value for t in finding_quantity_kinds(item["code"]))})
    codes: set[str] = set()
    for line in lines:
        keys = {(pid, line["source_id"], line["spectral_index"])}
        reached = model_scope(findings, pid, set(), keys, wavelength_nm=line["wavelength_nm"])
        codes.update(f["code"] for f in reached if relevant.intersection(f["touches"]))
    return sorted(codes)


def _supports_view(view, field):
    if field in _COUNTS:
        return True
    if view.get("status") == "missing_geometry":
        return False
    main = field.startswith("main_")
    if main and view.get("main_issue"):
        return False
    quality = view.get("quality") or {}
    # A signal fraction also needs its total-power denominator to meet the requested limits.
    if field == "main_share" and quality.get("sampling_policy") and not quality.get("decision_supported"):
        return False
    flag = "main_decision_supported" if main else "decision_supported"
    return quality.get(flag, True)


def _supports_summary(summary, field):
    if field in _COUNTS:
        return True
    flag = {"outside_max_power_W": "outside_decision_supported",
            "outside_max_main_power_W": "outside_main_decision_supported"}.get(field, "inside_decision_supported")
    return (summary.get("quality") or {}).get(flag, True)


def _sampled_support(node, parts):
    """Keep zero observed power as a measurement, without certifying extinction from no launches."""
    if not isinstance(node, dict) or not parts:
        return True
    head, *tail = parts
    if head == "*":
        return all(_sampled_support(v, tail) for v in node.values())
    if not tail and head in ("power_W", "share") and {"samples", "effective_samples"} <= node.keys():
        return (node["samples"] or 0) >= 2 and (node["effective_samples"] or 0) > 1
    return _sampled_support(node.get(head), tail)


def measurement_support(node, path):
    """Return support for a path relative to one check. Never upgrade a global limitation.

    A dim or unsupported eye position must not prevent a decision about a different one.
    Numerical reductions over a wildcard, however, need evidence for every contributing position.
    """
    status = node.get("applicability", "supported")
    parts = tuple(map(str, path))
    # All requested main-class windows may be limited even while counts and total flux remain known.
    if (status == "partial" and (node.get("coverage") or {}).get("limited_views")
            and len(parts) >= 3 and parts[0] == "result" and parts[1] in ("views", "summary")):
        status = "supported"
    if status != "supported" or len(parts) < 2 or parts[0] != "result":
        return status
    result = node.get("result")
    if not _sampled_support(result, parts[1:]):
        return "partial"
    if len(parts) < 3 or not isinstance(result, dict) or not isinstance(result.get("views"), list):
        return status
    if parts[1] == "summary":
        return status if _supports_summary(result.get("summary", {}), parts[-1]) else "partial"
    if parts[1] == "views" and len(parts) >= 4:
        views = result["views"]
        try:
            selected = views if parts[2] == "*" else [views[int(parts[2])]]
        except (ValueError, IndexError):
            return "partial"
        fields = [parts[3] if parts[3].startswith("main_") else parts[-1]]
        if len(parts) >= 7 and parts[3:5] == ("quality", "sampling_policy"):
            # Search accepts both a check object and its .value. Preserve the underlying population and counts.
            population, criterion = parts[5:7]
            field = criterion.removeprefix("min_")
            fields = ["main_" + field] if population == "main" else [field]
            if population == "*" and result.get("main_classes"):
                fields.append("main_" + field)
        if not selected or not all(_supports_view(view, field) for view in selected for field in fields):
            return "partial"
    return status
