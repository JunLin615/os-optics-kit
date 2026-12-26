"""Saved, traceable plot inputs for present: design-tree graphs, sections and optical MTF envelopes.

A node links to a Project by osc1 content hash. Only an explicit prescription record links to original
file bytes. A table belongs to a run by input and result hash. Neither labels nor paths establish identity.
"""

from __future__ import annotations

from graphlib import CycleError, TopologicalSorter
import math

from . import compose_figures as cf
from . import imaging_results as ir
from . import mtf
from . import presentation as pres
from . import workflow_common as wc
from .tree.store import HEX64

PLOTS = {
    "lineage": {"source": "node-log source (path: JSON from node log --graph, optional sha256)",
                "relation": "node (default) or prescription (recorded SHA-256 parents only)"},
    "sections": {"sources": "[run or project source ids] (project: path to Project JSON, optional sha256)",
                 "plane": "XZ (default) or YZ", "reference": "element id (default ALL, one optical axis)"},
    "mtf-envelope": {"series": "[{source: run id, table: mtf source id}]",
                     "table": "mtf source: path to mtf RUN output directory, optional sha256 of mtf.csv"},
}


def file_source(source_id, path, entry):
    """Pin the bytes used by both the figure and its build fingerprint, including every table companion."""
    kind = entry["kind"]
    files = {"sha256": path}
    if kind == "mtf":
        files = {"sha256": path / mtf.CSV_FILE, "report_sha256": path / mtf.JSON_FILE,
                 "imaging_sha256": path / mtf.IMAGING_FILE}
    try:
        identity = {key: wc.sha256_file(file) for key, file in files.items()}
    except OSError as exc:
        raise wc.denied_read(exc) or pres.PresentationError("SOURCE_MISSING", f"{source_id}: {exc}",
                                     recovery=f"check the {kind} source path and its files") from None
    if "sha256" in entry and str(entry["sha256"]).lower() != identity["sha256"]:
        raise pres.PresentationError("SOURCE_HASH_MISMATCH", f"{source_id}: SHA-256 differs from the pinned input",
                                     expected=entry["sha256"], actual=identity["sha256"])
    return pres.Source(source_id, kind, path, entry.get("label"), identity)


def _source(ctx, name, *kinds):
    if not isinstance(name, str) or ctx.source(name).kind not in kinds:
        raise pres.PresentationError("SPEC_INVALID", f"{name!r}: expected a source of kind {' or '.join(kinds)}")
    return ctx.source(name)


def _digest(value):
    if not isinstance(value, str) or HEX64.fullmatch(value) is None:
        raise pres.PresentationError("SOURCE_UNREADABLE", "expected a full lowercase 64-digit hash")
    return value


def _graph(snapshot, relation):
    """Edges retain the log's [child, parent] convention. Never link two designs by label or order."""
    if relation not in ("node", "prescription"):
        raise pres.PresentationError("SPEC_INVALID", "lineage relation must be node or prescription")
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("nodes"), list) or not snapshot["nodes"] \
            or not isinstance(snapshot.get("edges"), list) or snapshot.get("status") != "COMPLETED":
        raise pres.PresentationError("SOURCE_UNREADABLE", "lineage needs a nonempty node log --graph snapshot")
    nodes: dict[str, dict] = {}
    for row in snapshot["nodes"]:
        if not isinstance(row, dict) or not isinstance(row.get("parents"), list):
            raise pres.PresentationError("SOURCE_UNREADABLE", "incomplete node record")
        key = _digest(row.get("node_id"))
        if key in nodes:
            raise pres.PresentationError("SOURCE_UNREADABLE", "duplicate node in graph")
        nodes[key] = {"label": row.get("label"), "project_hash": _digest(row.get("project_hash")),
                      "parents": [_digest(p) for p in row["parents"]]}
        if row.get("prescription") is not None:
            rx = row["prescription"]
            if not isinstance(rx, dict) or not isinstance(rx.get("parents"), list):
                raise pres.PresentationError("SOURCE_UNREADABLE", "incomplete prescription record")
            nodes[key]["prescription"] = {"sha256": _digest(rx.get("sha256")), "architecture": rx.get("architecture"),
                                           "parents": [_digest(p) for p in rx["parents"]]}
    listed = [[child, p] for child, row in nodes.items() for p in row["parents"] if p in nodes]
    if any(not isinstance(edge, list) or len(edge) != 2 or not all(isinstance(v, str) for v in edge)
           for edge in snapshot["edges"]) or sorted(listed) != sorted(snapshot["edges"]):
        raise pres.PresentationError("SOURCE_UNREADABLE", "graph edges disagree with the listed node parents")

    records = dict(nodes)
    unknown = []
    if relation == "prescription":
        records = {}
        for node_id, row in nodes.items():
            rx = row.get("prescription")
            if rx is None:
                unknown.append(node_id)
                continue
            key = rx["sha256"]
            record = records.setdefault(key, {"parents": rx["parents"], "node_ids": [], "label": rx["architecture"]})
            if set(record["parents"]) != set(rx["parents"]):
                raise pres.PresentationError("SOURCE_UNREADABLE", "conflicting parents for the same prescription")
            record["node_ids"].append(node_id)
    edges = [[key, p] for key, record in records.items() for p in record["parents"]]
    for _, parent in edges:
        if parent not in records:
            records[parent] = {"unlisted": True, "parents": []}
    try:
        order = list(TopologicalSorter({key: rec["parents"] for key, rec in records.items()}).static_order())
    except CycleError:
        raise pres.PresentationError("SOURCE_UNREADABLE", "cycle in the recorded lineage") from None
    return {"relation": relation, "nodes": nodes, "edges": edges, "order": order,
            "records": records, "unknown_prescription": unknown, "truncated": snapshot.get("truncated", 0)}


def _sections(asset, ctx, theme):
    from os_optics.local.json_api import optical_section
    from os_optics.optical_view.section import section_box

    from .tree.nodes import load_project_file

    names = asset.get("sources")
    if not isinstance(names, list) or not names:
        raise pres.PresentationError("SPEC_INVALID", "sections needs a list of run or project sources")
    reference, plane = asset.get("reference", "ALL"), asset.get("plane", "XZ")
    panels, boxes = [], []
    for name in names:
        source = _source(ctx, name, "project", "run")
        path = source.path / "project.json" if source.kind == "run" else source.path
        project = load_project_file(path)
        digest = wc.sha256_file(path)
        if digest != source.identity.get("project_sha256", source.identity.get("sha256")) or (
                source.kind == "run" and project.project_hash != source.identity.get("project_hash")):
            raise pres.PresentationError("SOURCE_HASH_MISMATCH", f"{name}: Project does not match its source")
        reply = optical_section(project.payload, reference, plane)
        if not reply["ok"]:
            raise pres.PresentationError("SECTION_INVALID", f"{name}: {reply['error']}")
        if reply.get("other_axes"):
            raise pres.PresentationError("SECTION_INVALID", f"{name}: several optical axes",
                                         recovery="set reference to the element whose axis to compare")
        section = reply["section"]
        boxes.append(section_box(section))
        panels.append({"source": name, "label": source.display(theme), "project_hash": project.project_hash,
                       "project_sha256": digest, "section": section, "issues": source.identity.get("issues", [])})
    z0, z1, t0, t1 = zip(*boxes)
    return {"panels": panels, "plane": plane, "bounds_mm": [min(z0), max(z1), min(t0), max(t1)]}


def _table(ctx, series, theme):
    """Check the rows and the analysis against a saved run and the MTF export."""
    from os_optics.results import load_run

    if not isinstance(series, dict):
        raise pres.PresentationError("SPEC_INVALID", "each series needs source and table ids")
    run = _source(ctx, series.get("source"), "run")
    table = _source(ctx, series.get("table"), "mtf")
    report = wc.read_json(table.path / mtf.JSON_FILE)
    document = ir.load(table.path / mtf.IMAGING_FILE)
    analysis = ir.identity(document)
    mtf.check_run(document, run.identity)
    identity = report.get("identity") or {}
    saved = identity.get("run") or {}
    run_keys = ("project_hash", "engine_input_hash", "result_hash")
    if (report.get("schema") != mtf.SCHEMA or report.get("schema_version") != mtf.SCHEMA_VERSION
            or (report.get("input") or {}).get("imaging_sha256") != table.identity["imaging_sha256"]
            or identity.get("analysis") != analysis
            or any(not saved.get(k) or saved[k] != run.identity.get(k) for k in run_keys)):
        raise pres.PresentationError("SOURCE_HASH_MISMATCH", f"{table.id}: MTF report, imaging and run disagree")
    try:
        rows = mtf.read_csv(table.path / mtf.CSV_FILE)
    except (TypeError, ValueError, KeyError) as exc:
        raise pres.PresentationError("SOURCE_UNREADABLE", f"{table.id}: {exc}") from None
    if rows != mtf.rows(document):
        raise pres.PresentationError("SOURCE_HASH_MISMATCH", f"{table.id}: mtf.csv disagrees with imaging.json")
    results = load_run(run.path)
    monitor = results.monitor(analysis["monitor"])
    missing = report.get("not_analysed")
    # reports up to Kit 0.10 also list a clipped line of a wavelength that the request leaves out
    if missing not in [mtf.not_analysed(document, mtf.clipped_fields(monitor, document, paths))
                       for paths in (results.paths(), None)]:
        raise pres.PresentationError("SOURCE_HASH_MISMATCH", f"{table.id}: inconsistent unanalysed fields")
    curves = ir.curves(document, kinds=["mtf"])
    return {"source": run.id, "label": run.display(theme), "project_hash": _digest(run.identity["project_hash"]),
            "table": table.id, "hashes": table.identity, "analysis": analysis, "not_analysed": missing,
            "run_issues": run.identity["issues"], "analysis_issues": document.get("issues") or [],
            "run_execution": run.identity.get("execution"), "rows": rows,
            "curves": [{k: curve[k] for k in ("line_id", "wavelength_nm", "direction", "state", "reason", "status",
                                             "converged", "value_kind")} for curve in curves]}


def _envelope(series, frequencies):
    """One weakest stored line and direction per frequency, only across a complete set of exact values."""
    by_key = {(r["field"], r["direction"], r["frequency_cyc_per_mm"]): r for r in series["rows"]}
    if len(by_key) != len(series["rows"]):
        raise pres.PresentationError("SOURCE_UNREADABLE", "duplicate field, direction and frequency in mtf.csv")
    partial = series["run_execution"] != "COMPLETED" or series["analysis"]["execution_outcome"] != "COMPLETED"
    points = []
    for f in frequencies:
        values, invalid = [], []
        for curve in series["curves"]:
            key = (curve["line_id"], curve["direction"])
            row = by_key.get((*key, f))
            if row is None:
                reason = "FREQUENCY_NOT_SAMPLED"
            elif row["mtf"] is None or row["mtf_status"] != ir.KNOWN:
                reason = row["mtf_status"]
            elif curve["value_kind"] != "EXACT":
                reason = curve["value_kind"]
            else:
                values.append(row)
                continue
            invalid.append({"field": key[0], "direction": key[1], "reason": reason})
        usable = values and not (invalid or partial or series["not_analysed"])
        worst = min(values, key=lambda row: row["mtf"]) if usable else None
        points.append({"frequency_cyc_per_mm": f, "minimum": worst["mtf"] if worst else None, "invalid": invalid,
                       "limiting": {k: worst[k] for k in ("field", "direction", "wavelength_nm")} if worst else None})
    return points


def _envelopes(asset, ctx, theme):
    specs = asset.get("series")
    if not isinstance(specs, list) or not specs:
        raise pres.PresentationError("SPEC_INVALID", "mtf-envelope needs a list of {source, table} pairs")
    series = [_table(ctx, item, theme) for item in specs]
    axis = set()
    for entry in series:
        axis.update(row["frequency_cyc_per_mm"] for row in entry["rows"])
        axis.update((entry["analysis"].get("request") or {}).get("frequencies_cyc_per_mm") or [])
    if any(not cf._number(f) or f < 0 for f in axis):
        raise pres.PresentationError("SOURCE_UNREADABLE", "invalid spatial frequency")
    for entry in series:
        entry["points"] = _envelope(entry, sorted(axis))
    return {"series": series, "unit": mtf.UNIT, "frequency_unit": "cyc/mm"}


def _text(theme, en, zh):
    return zh if theme.language == "zh-CN" else en


def _label(entry):
    label, source = entry["label"], entry["source"]
    name = label if label == source else f"{label} ({source})"
    return f"{name}   {entry['project_hash'][:10]}"


def _draw_sections(fig, data, theme, ctx):
    from os_optics.optical_view.section import section_polygons

    z0, z1, t0, t1 = data["bounds_mm"]
    count = len(data["panels"])

    # Choose a grid for the aspect of the *shared* box. Every cell keeps both physical scales.
    def scale(cols):
        return min(theme.size[0] / (cols * (z1 - z0)), theme.size[1] / (math.ceil(count / cols) * (t1 - t0)))

    columns = max(range(1, count + 1), key=scale)
    axes = fig.subplots(math.ceil(count / columns), columns, squeeze=False, sharex=True, sharey=True)
    for index, ax in enumerate(axes.flat):
        if index >= count:
            ax.set_visible(False)
            continue
        panel = data["panels"][index]
        section = panel["section"]
        color = theme.series_color(cf._source_index(ctx, panel["source"]))
        muted = theme.colors["muted"]
        ax.set(xlim=(z0, z1), ylim=(t0, t1), aspect="equal")
        ax.axhline(0, color=muted, lw=0.6, ls="-.")
        # Engine polylines are [transverse, axial] in mm, including any explicit rim spans.
        for element in section["elements"]:
            polygons = [m["polygon"] for m in element["media"]]
            for key in ("substrate", "plate"):
                polygons.extend(section_polygons(element, key))
            for polygon in polygons:
                t, z = zip(*polygon)
                ax.fill(z, t, color=color, alpha=0.20)
                ax.plot((*z, z[0]), (*t, t[0]), color=muted, lw=0.7)
            for surface in element["surfaces"]:
                for span in surface["segments"]:
                    t, z = zip(*span["points"])
                    clear = span["zone"] == "CLEAR_APERTURE"
                    ax.plot(z, t, color=color if clear else muted, lw=1.5 if clear else 0.8)
            for line in element.get("symbol", ()):
                t, z = zip(*line)
                ax.plot(z, t, color=color)
        label = _label(panel) + f"   ·   {section['reference_element_id']}"
        if section["excluded"]:
            n = len(section["excluded"])
            label += _text(theme, f"   ! {n} excluded", f"   ! 排除 {n} 项")
        if panel["issues"]:
            label += _text(theme, "   ! run notice", "   ! 运行提示")
        label = cf._wrap(label, theme.size[0] * 0.88 / columns, theme.font_pt("small"), fig.dpi)
        ax.set_title(label, fontsize=theme.font_pt("small"))
        ax.set_xlabel("z [mm]")
        ax.set_ylabel(f"{data['plane'][0].lower()} [mm]")
        ax.label_outer()
    fig.canvas.draw()
    fig.set_layout_engine("none")  # keep these physical scales on the file backends as well
    scales = [[float(abs(ax.transData.get_matrix()[i, i])) for i in range(2)] for ax in axes.flat if ax.get_visible()]
    if any(not math.isclose(s, scales[0][0], rel_tol=1e-7) for pair in scales for s in pair):
        raise pres.PresentationError("SECTION_INVALID", "unequal physical scales in the rendered sections")
    return {"pixels_per_mm": scales[0][0], "bounds_mm": data["bounds_mm"], "plane": data["plane"]}


def _draw_envelopes(fig, data, theme, ctx):
    ax = fig.subplots()
    missing = {}
    seen = set()
    for i, entry in enumerate(data["series"]):
        # Two analyses of one run can coincide. Keep the first in the section colour and ring later samples.
        repeated = entry["source"] in seen
        seen.add(entry["source"])
        key = entry["table"] if repeated else entry["source"]
        color = theme.series_color(cf._source_index(ctx, key))
        points = entry["points"]
        gaps = [p["frequency_cyc_per_mm"] for p in points if p["minimum"] is None]
        missing[entry["table"]] = len(gaps)
        warns = entry["analysis_issues"]
        label = _label(entry) + f"   ·   {entry['table']} / {entry['analysis']['monitor']}"
        if entry["run_issues"]:
            label += _text(theme, "   ! run notice", "   ! 运行提示")
        if warns:
            label += _text(theme, "   ! analysis warning", "   ! 分析告警")
        if any(c["converged"] is False for c in entry["curves"]):
            label += _text(theme, "   ! not converged", "   ! 未收敛")
        if entry["run_execution"] != "COMPLETED" or entry["analysis"]["execution_outcome"] != "COMPLETED":
            label += _text(theme, "   ! incomplete", "   ! 未完成")
        if entry["not_analysed"] or not points:
            label += _text(theme, "   not analysed", "   未测")
        if gaps:
            reasons = {r["reason"] for p in points for r in p["invalid"]}
            if reasons.intersection({"FREQUENCY_NOT_SAMPLED", "BEYOND_NYQUIST", "ABSENT", "NOT_COMPUTED"}):
                label += _text(theme, "   unsampled", "   未采样")
            if reasons.intersection({"OUT_OF_MODEL_SCOPE", "OUTSIDE_MODEL"}):
                label += _text(theme, "   ! out of model", "   ! 越域")
            label += _text(theme, f"   × {len(gaps)} unknown", f"   × {len(gaps)} 未知")
            ax.plot(gaps, [-0.05 * (i + 1)] * len(gaps), color=color, marker="x", ls="none")
        label = cf._wrap(label, theme.size[0] * 0.84, theme.font_pt("small"), fig.dpi)
        ax.plot([p["frequency_cyc_per_mm"] for p in points],
                [p["minimum"] if p["minimum"] is not None else math.nan for p in points],
                marker="os^DvP"[i % 6], markersize=7 if repeated else 4, mfc="none" if repeated else color,
                color=color, ls="--" if warns else "-", label=label)
    # Gap markers sit below the plotting range, separate from a known zero.
    ax.set_ylim(-0.05 * len(data["series"]) - 0.03 if any(missing.values()) else 0, max(1.04, ax.get_ylim()[1]))
    ax.set_yticks([i / 5 for i in range(6)])
    ax.axhline(0, color=theme.colors["muted"], lw=0.7)
    ax.set_xlabel(_text(theme, "Spatial frequency [cyc/mm]", "空间频率 [cyc/mm]"))
    ax.set_ylabel(_text(theme, "Minimum optical MTF [1]", "最低光学 MTF [1]"))
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1), borderaxespad=0)
    return {"missing_frequencies": missing}


def _draw_graph(fig, data, theme):
    ax = fig.subplots()
    ax.set_axis_off()
    records = data["records"]
    rank: dict[str, int] = {}
    levels: dict[int, list] = {}
    for key in data["order"]:
        rank[key] = 1 + max((rank[p] for p in records[key]["parents"]), default=-1)
        levels.setdefault(rank[key], []).append(key)
    positions = {key: (depth, (len(level) - 1) / 2 - i)
                 for depth, level in levels.items() for i, key in enumerate(level)}
    height = max((len(level) for level in levels.values()), default=1)
    width = max(len(levels), 1)
    ax.set(xlim=(-0.55, width - 0.45), ylim=(-height / 2, height / 2))
    dense = width * theme.font_pt("small") * 12 > float(fig.get_figwidth()) * 72 or (
        height * theme.font_pt("body") * 6 > float(fig.get_figheight()) * 72)
    size = max(2, min(6, 360 / width, 180 / height)) if dense else 10
    # An overview keeps every edge and point. Name a few leaves and publish every point's coordinates by id.
    parents = {parent for _, parent in data["edges"]}
    tips = [key for key in reversed(data["order"]) if key not in parents][:min(len(theme.palette), 4)]
    muted = theme.colors["muted"]
    for child, parent in data["edges"]:
        ax.annotate("", positions[child], positions[parent],
                    arrowprops={"arrowstyle": "-|>", "lw": 0.65 if dense else 1.2, "color": muted,
                                "shrinkA": size * 0.8, "shrinkB": size * 0.8, "mutation_scale": size * 1.35,
                                "connectionstyle": "arc3,rad=0.2" if rank[child] - rank[parent] > 1 else "arc3"})
    for key, (x, y) in positions.items():
        record = records[key]
        missing = record.get("unlisted", False)
        color = muted if missing or dense else theme.series_color(0)
        ax.plot(x, y, "o", markersize=size, color=color, fillstyle="none" if missing else "full")
        label = record.get("label") or _text(theme, "Unknown", "未知")
        if missing:
            label = _text(theme, "Unlisted parent", "未列入的父项")
        detail = key[:10] if data["relation"] == "prescription" else (
            f"{key[:8]}   ·   P {record['project_hash'][:8]}" if not missing else key[:10])
        if dense:
            if key in tips:
                ax.plot(x, y, "os^D"[tips.index(key)], markersize=8, color=theme.series_color(tips.index(key)),
                        zorder=3, label=f"{label}   {detail}")
            continue
        ax.annotate(label, (x, y), (0, 13), textcoords="offset points", ha="center", fontweight="bold")
        ax.annotate(detail, (x, y), (0, -13), textcoords="offset points", ha="center", va="top",
                    fontsize=theme.font_pt("small"), color=muted)
    if dense and tips:
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1), borderaxespad=0, ncol=min(2, len(tips)))
    unknown, truncated = len(data["unknown_prescription"]), data["truncated"]
    if unknown or truncated:
        ax.text(0.5, 0 if positions else 0.5,
                _text(theme, f"Unknown prescriptions: {unknown}   ·   Outside log: {truncated}",
                      f"处方未知 {unknown}   ·   日志截断 {truncated}"),
                transform=ax.transAxes, ha="center", fontsize=theme.font_pt("small"))
    data["positions"] = positions
    data["labelled"] = tips if dense else data["order"]
    return {"relation": data["relation"], "unknown_prescription": unknown, "truncated": truncated, "overview": dense}


def build(asset, ctx, theme, out):
    """Draw only the submitted evidence, with the usual present captions, data and provenance."""
    kind = asset["type"]
    if kind == "lineage":
        source = _source(ctx, asset.get("source"), "node-log")
        data = _graph(wc.read_json(source.path), asset.get("relation", "node"))
        data.update(source=source.id, sha256=source.identity["sha256"])
        if data["relation"] == "node":
            title = {"en": "Design history", "zh-CN": "设计节点谱系"}
            caption = {"en": "Arrows follow recorded node parents. P identifies the Project hash.",
                       "zh-CN": "箭头从父节点指向子节点。P 标识项目哈希。"}
        else:
            title = {"en": "Prescription file lineage", "zh-CN": "处方文件谱系"}
            caption = {"en": "Arrows follow prescription SHA-256 parents. Hollow circles mark unlisted parents.",
                       "zh-CN": "箭头按处方文件 SHA-256 标出的来源连线。空心点表示日志未列出的父项。"}
    elif kind == "sections":
        data = _sections(asset, ctx, theme)
        title = {"en": f"{data['plane']} sections at a common scale", "zh-CN": f"{data['plane']} 同尺度剖面"}
        caption = {"en": "Nominal geometry in each reference element's frame. Both axes use the same scale.",
                   "zh-CN": "名义几何采用各自参考元件的局部坐标，轴向与横向等比例。"}
    else:
        data = _envelopes(asset, ctx, theme)
        title = {"en": "Simulated optical MTF envelope", "zh-CN": "仿真光学 MTF 包络"}
        caption = {"en": "The minimum covers every spectral line and both directions at each saved frequency. "
                         "Crosses below zero mark unavailable minima.",
                   "zh-CN": "每个已存频点对全部谱线的子午和弧矢方向取最低值。零线下的叉号表示缺少可用的包络值。"}
    with cf.drawing(theme) as plt:
        fig = cf.new_figure(plt, theme)
        if kind == "lineage":
            details = _draw_graph(fig, data, theme)
        path = wc.write_json(out / "data.json", data)
        provenance = cf._provenance(path, out, [], theme.language)
        cf.frame(fig, theme, pres.title_text(asset, theme, title),
                 cf.footer_text(theme, pres.caption_text(asset, theme, caption), provenance))
        if kind == "sections":
            details = _draw_sections(fig, data, theme, ctx)
        elif kind == "mtf-envelope":
            details = _draw_envelopes(fig, data, theme, ctx)
        overflow = cf.text_overflow(fig)
        details.update(text_fits=not overflow)
        written = cf.save_figure(fig, out, asset["id"], theme)
    return {"files": {"image": written.pop("png"), **written}, "data_files": [path],
            "title": title, "caption": caption, "details": details}
