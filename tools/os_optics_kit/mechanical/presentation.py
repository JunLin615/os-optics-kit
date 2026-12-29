"""Offline design review built from the Engine viewer and OS Mech solid measurements."""

from __future__ import annotations

from html import escape
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np
    from os_optics.viewer import ViewerScene


_STYLE = """
*{box-sizing:border-box}
body{margin:0 auto;padding:2rem 3%;max-width:1440px;background:#f1f5f7;color:#162e42;
 font:16px/1.45 system-ui,sans-serif;font-variant-numeric:tabular-nums}
header,nav{display:flex;align-items:center;justify-content:space-between;gap:.9rem;flex-wrap:wrap}
h1{font-size:clamp(1.7rem,4vw,2.4rem);letter-spacing:-.035em;margin:1.3rem 0 .4rem}
h2{font-size:1.12rem;margin:0 0 .4rem}
p{margin:.25rem 0;color:#475f72}
header{border-bottom:1px solid #bdd0d8;padding-bottom:1rem}
header strong,small{font-weight:700;text-transform:uppercase;letter-spacing:.1em;font-size:.75rem}
a{color:#085878;font-weight:650;text-underline-offset:.24em}
nav a{color:white;background:#0b5269;padding:.5rem .8rem;border-radius:.4rem;text-decoration:none}
nav a:hover,nav a:focus{background:#17374d}
.grid{display:grid;gap:1rem;grid-template-columns:repeat(auto-fit,minmax(min(480px,100%),1fr));margin:1.4rem 0}
article,section{min-width:0;border-radius:.8rem;padding:1.1rem;background:white;border:1px solid #d4e0e6}
section{margin:1rem 0}
img{width:100%;max-width:780px;display:block;margin:.7rem auto}
.metrics{display:flex;justify-content:space-between;gap:.5rem;background:#f2f7f9;padding:.8rem 1rem;border-radius:.5rem}
.metrics b{font-size:1.35rem;display:block}
small{color:#486275}
mark{display:inline-block;padding:.2rem .5rem;border-radius:.3rem;font-size:.78rem;
 text-transform:uppercase;background:#fff2c9;color:#775417;font-weight:750}
mark.good{color:#09624d;background:#d3f6e8}mark.bad{color:#982b20;background:#fce2dc}
.info{margin-top:.8rem;font-size:.92rem;overflow-wrap:anywhere}
.scroll{overflow:auto;max-height:26rem}
table{border-collapse:collapse;width:100%;font-size:.9rem;text-align:left}
td,th{padding:.65rem .7rem;white-space:nowrap;border-bottom:1px solid #dce7ed}
th{position:sticky;top:0;background:#f2f7f9;color:#315063;font-size:.82rem}
code{font-size:.9rem}
@media (max-width:510px){.metrics small{font-size:.65rem}.metrics{padding:.5rem}}
@media print{.scroll{max-height:none}nav a{color:#162e42}article{break-inside:avoid}}
"""


def _text(value) -> str:
    return "—" if value is None else escape(str(value))


def _badge(status: str) -> str:
    tone = {"CLEAR": "good", "PASS": "good", "BLOCKED": "bad", "FAIL": "bad"}.get(status.upper(), "")
    return f'<mark class="{tone}">{_text(status)}</mark>'


def _number(value) -> str:
    return "—" if value is None else f"{value:.7g}"


def _point(point) -> str:
    return "—" if point is None else ", ".join(map(_number, point))


def _pose(positions: dict) -> str:
    return ", ".join(f"{key} = {_number(value)}" for key, value in positions.items()) or "Fixed"


def _events(report):
    for event in report["events"]:
        for span in event["intervals"] or [{}]:
            yield (event["status"], event["instance"], event["path_id"], event["ray_index"], event["segment"],
                   _number(span.get("thickness_mm")), _point(span.get("entry_mm")), _point(span.get("exit_mm")),
                   event.get("reason"))


def _fit(report):
    for check in report["checks"]:
        measured = check.get("witness", check)
        detail = check["reason"]
        if check["kind"] == "path":
            detail += f' · {check["coverage"]} · {len(check["samples"])} samples'
            if "witness" in check:
                detail += f' · {_pose(measured["positions"])}'
        yield (check["status"], check["id"], check["left"], check["right"], _number(check["minimum_mm"]),
               _number(measured.get("gap_mm")), _number(measured.get("interference_mm3")), detail)
    for gauge in report["gauge_checks"]:
        for row in gauge["instances"]:
            gap = _number(row.get("gap_mm"))
            if "lower_bound_mm" in row:
                gap = "≥ " + str(row["lower_bound_mm"])
            yield (row["status"], gauge["id"], "Gauge", row["instance"], _number(gauge["minimum_mm"]),
                   gap, _number(row.get("interference_mm3")), row["reason"])


def _table(title, columns, records):
    # The machine-readable reports keep every row, including all motion samples.
    rows = list(islice(records, 201))
    if not rows:
        return ""
    heads = "".join(f"<th>{col}</th>" for col in columns)
    body = []
    for status, *cells in rows[:200]:
        body.append(f"<tr><td>{_badge(status)}</td>" + "".join(f"<td>{_text(v)}</td>" for v in cells) + "</tr>")
    notice = "<p>Showing the first 200 rows. See the full JSON evidence for the rest.</p>" if len(rows) > 200 else ""
    return (f'<section><h2>{title}</h2>{notice}<div class="scroll"><table><thead><tr>{heads}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div></section>')


def _tables(label, report):
    return _table(f"{label} · Fit, travel and gauges",
                  ("Result", "Check", "First", "Second", "Required mm", "Gap mm", "Overlap mm³", "Evidence"),
                  _fit(report)) + _table(
        f"{label} · Path events in assembly world",
        ("Result", "Instance", "Path", "Ray", "Segment", "Thickness mm", "Entry XYZ mm", "Exit XYZ mm", "Reason"),
        _events(report))


def _card(label, report, name, viewer):
    counts = report["by_path"]
    metrics = "".join(f"<div><small>{key} paths</small><b>{_text(counts[key])}</b></div>"
                      for key in ("blocked", "unknown", "clear"))
    blocked = next((e for e in report["events"] if e["status"] == "blocked"), None)
    if blocked:
        finding = f'Inspect <b>{_text(blocked["instance"])}</b> on path {_text(blocked["path_id"])}'
        finding += f' · Segment {_text(blocked["segment"])}'
    else:
        finding = "No confirmed material crossings in these paths."
    return f"""<article>
<nav><h2>{label} &nbsp; {_badge(report['status'])}</h2><a href="{viewer}">Explore in 3D ↗</a></nav>
<a href="{name}.png"><img src="{name}.png" alt="{label} optical path and CAD overlay"></a>
<div class="metrics">{metrics}</div>
<div class="info">{finding}
<p>Fit <b>{_text(report['fit_status'].replace('_', ' '))}</b>
 · Gauges <b>{_text(report['gauge_status'].replace('_', ' '))}</b>
 · Unresolved segment pairs <b>{_text(report['unresolved_pairs'])}</b></p>
<p>State <b>{_text(report['state'])}</b> · Joints {_text(_pose(report['positions']))}</p>
<p>Optical run <b>{_text(report['optical_status'])}</b> · Pose <code>{_text(report['pose_id'].removeprefix('sha256:')[:12])}</code></p>
</div></article>"""


def write_views(out: Path, scene: ViewerScene, report: dict, *,
                previous: tuple[ViewerScene, dict] | None = None) -> None:
    """Write linked standalone viewers, matched mechanical framing and solid-query diagnostics."""
    from os_optics.viewer import Shot, snapshot_images, standalone_html, view_document

    cases = [("After" if previous else "Current", "current", "view.html", scene, report)]
    if previous:
        cases.insert(0, ("Before", "previous", "previous.html", *previous))
    bounds: list[tuple[np.ndarray, np.ndarray]] = []
    for _, _, _, view, result in cases:
        evidence = view.identity.get("mechanical", {})
        if evidence.get("export_authorized") is not True:
            raise ValueError("mechanical export requires authorization for each scene")
        if any(evidence[key] != result[key] for key in ("query_id", "assembly_id", "pose_id", "observation_id")):
            raise ValueError("mechanical report does not match the view")
        if view.identity["scene_content_hash"] != scene.identity["scene_content_hash"]:
            raise ValueError("compare views of the same optical run")
        bounds.extend(p.bounds for p in view.parts if p.part_class == "MECHANICAL" and p.meshes)
    if not bounds:
        raise ValueError("no mechanical parts to frame")
    # Frame the union of the hardware extents so a distant observation plane cannot shrink the aperture.
    frame = tuple(float(fn(b[end][axis] for b in bounds)) for end, fn in enumerate((min, max)) for axis in range(3))
    shot = Shot("hardware", angle_to_axis_deg=148, elevation_deg=16)
    cards, tables = [], []
    for label, name, viewer, view, result in cases:
        (out / viewer).write_bytes(standalone_html(view_document(view)))
        image, _ = snapshot_images(view, views=(), shots=[shot], labels=False, frame=frame,
                                   width=1120, height=840, size_mode="exact")["hardware"]
        (out / f"{name}.png").write_bytes(image)
        cards.append(_card(label, result, name, viewer))
        tables.append(_tables(label, result))

    coverage = report["coverage"]
    page = f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Optomechanical review</title><style>{_STYLE}</style>
<header><strong>OS Optics &nbsp; / &nbsp; OS Mech</strong><a href="report.json">Current evidence · JSON</a></header>
<main><h1>Optical paths and mechanical fit</h1>
<p>Checked {_text(coverage['delivered'])} finite paths against designated obstacles.
Excluded {_text(coverage['excluded'])} records from the {_text(report['recording'])} trace.
Only requested fit checks apply. Continuous beam clearance and throughput remain unchecked.</p>
<div class="grid">{''.join(cards)}</div>
<p>Select a part in 3D to inspect it. Meshes are for display. Distances use mm and joint values use mm or degrees.
Ray and segment indices start at zero. Dashes indicate unavailable values.</p>
{''.join(tables)}</main></html>"""
    (out / "index.html").write_text(page, encoding="utf-8")
