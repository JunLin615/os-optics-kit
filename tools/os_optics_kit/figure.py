"""Draw an optical section from a computed run or a section document, using the Viewer compositor.

  os-optics-kit figure RUN_DIR --out figures --editor
  os-optics-kit figure PROJECT.json --evaluate --out figures --plane paired --width-mm 90
  os-optics-kit figure geometry_2d.json --out figures --preset all --layers
  os-optics-kit figure a.scene.json b.scene.json --layout paper.layout.json --out figures

The output directory must be new or empty. Each source produces a layout and SVG/PNG
from one immutable result. --editor also packages the input data into a local HTML
editor. --format html packages only, without a browser or a render check. Drawing
requires the render extra and a local Chromium browser. No web service is used.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
from importlib import resources
import json
import math
from pathlib import Path
import re
import shutil

from . import __version__, _tempdir, workflow_common as wc


PRESETS = ("paper", "article", "video")
GEOMETRY = ("figure-geometry", "figure-section", "figure-state")
DRAW = ("figure-paths", "figure-labels", "figure-render")
SCENE = "opensci.local_viewer.scene"
SECTION = "opensci.optical_section"
TRACE_MM = 0.00011  # the compositor's planarity tolerance (figure-geometry.js): a path that leaves it gets an oblique cut
CUT_MARGIN_MM = 0.001  # wider than the compositor's plane tolerance within 14 m of the origin


def build_parser() -> argparse.ArgumentParser:
    p = wc.ArgumentParser(prog="os-optics-kit figure", description=__doc__,
                          formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("inputs", type=Path, nargs="+", metavar="SOURCE",
                   help="saved run, Project, Viewer scene, optical section or single-section geometry_2d.json")
    p.add_argument("--out", type=Path, required=True, metavar="DIR")
    p.add_argument("--evaluate", action="store_true", help="explicitly evaluate Project inputs in temporary storage")
    p.add_argument("--configuration", metavar="ID", help="select a configuration of a saved run")
    p.add_argument("--section-index", type=int, metavar="N", help="select one section of a wrapper, zero based")
    p.add_argument("--preset", choices=(*PRESETS, "all"), help="default: saved layout preset or paper")
    p.add_argument("--format", choices=("svg", "png", "both", "html"), default="both")
    p.add_argument("--editor", action="store_true", help="also package one standalone HTML editor per source")
    p.add_argument("--layout", type=Path, metavar="FILE", help="reapply a .layout.json by element and member ID")
    p.add_argument("--plane", choices=("auto", "XY", "XZ", "YZ", "UV", "paired"), metavar="auto|XY|XZ|YZ|UV|paired",
                   type=lambda name: name.upper() if name.lower() in ("xy", "xz", "yz", "uv") else name.lower())
    p.add_argument("--wavelength-nm", metavar="NM|all", help="a traced wavelength in nm, or all")
    p.add_argument("--detail", metavar="MEMBER|waist", help="enlarge an element or a crossing of marginal rays")
    p.add_argument("--input-mm", type=float, metavar="N",
                   help="draw only the last N mm of the incoming light before the first part, for a long object space")
    p.add_argument("--magnification", type=int, choices=(2, 4, 8, 16, 32, 64, 128))
    p.add_argument("--width-mm", type=int, choices=(90, 180), help="paper column width")
    p.add_argument("--dpi", type=int, choices=(300, 600), dest="png_dpi",
                   help="paper density; 300/600 selects 1200/2400 px article or HD/UHD video")
    p.add_argument("--stroke-percent", type=int, metavar="N", help="line weight, 60 to 180")
    p.add_argument("--fields", choices=("all", "three", "five"),
                   help="show all or evenly sample a single-wavelength fan by angle")
    p.add_argument("--labels", choices=("auto", "numbers", "ids", "off"), dest="label_mode")
    p.add_argument("--arrows", action="store_true", default=None, help="mark the direction of travel on long paths")
    p.add_argument("--font-percent", type=int, metavar="N", help="text size, 80 to 135 percent")
    p.add_argument("--mono", action="store_true", default=None, help="monochrome with line patterns")
    p.add_argument("--transparent", action="store_true", default=None)
    p.add_argument("--no-pupils", action="store_false", dest="pupils", default=None)
    p.add_argument("--no-scale", action="store_false", dest="scale", default=None)
    p.add_argument("--no-annotations", action="store_false", dest="annotate", default=None)
    p.add_argument("--lock-frame", action="store_true", help="store the physical frame for matching subsequent shots")
    p.add_argument("--layers", action="store_true", help="also export registered transparent optics, rays and labels")
    p.add_argument("--language", choices=("en", "zh-CN"), default="en", help="editor language")
    p.add_argument("--browser", help="local Chromium executable")
    return p


def _options(args) -> dict:
    if args.layout and args.plane not in (None, "auto"):
        raise wc.WorkflowError("USAGE", "the layout already selects its section; omit --plane")
    if args.section_index is not None and args.section_index < 0:
        raise wc.WorkflowError("USAGE", "--section-index must be zero or greater")
    if args.format == "html" and (args.layers or args.preset == "all"):
        raise wc.WorkflowError("USAGE", "--format html creates one editable page; omit --layers and --preset all")
    if args.stroke_percent is not None and not 60 <= args.stroke_percent <= 180:
        raise wc.WorkflowError("USAGE", "--stroke-percent must be between 60 and 180")
    if args.font_percent is not None and not 80 <= args.font_percent <= 135:
        raise wc.WorkflowError("USAGE", "--font-percent must be between 80 and 135")
    if args.input_mm is not None and not (math.isfinite(args.input_mm) and args.input_mm > 0):
        raise wc.WorkflowError("USAGE", "--input-mm takes a positive length")
    if args.detail == "waist" and args.pupils is False:
        raise wc.WorkflowError("USAGE", "a ray crossing needs visible pupil samples")
    keys = ("plane", "detail", "magnification", "width_mm", "png_dpi", "label_mode", "fields", "stroke_percent",
            "annotate", "mono", "transparent", "scale", "pupils", "lock_frame", "arrows", "font_percent", "input_mm")
    values = {k: getattr(args, k) for k in keys if getattr(args, k) is not None}
    if args.wavelength_nm == "all":
        values["wavelength_nm"] = "all"
    elif args.wavelength_nm is not None:
        try:
            nm = float(args.wavelength_nm)
            if not (math.isfinite(nm) and nm > 0):
                raise ValueError
        except ValueError:
            raise wc.WorkflowError("USAGE", "--wavelength-nm takes a positive number or all") from None
        values["wavelength_nm"] = nm
    return values


def _read_source(path: Path, args) -> tuple[dict, str]:
    if not path.exists():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"no such source: {path}")
    if path.is_file():
        doc = wc.read_json(path)
        if not isinstance(doc, dict):
            raise wc.WorkflowError("INVALID_SOURCE", f"expected an object in {path.name}")
        schema = doc.get("schema")
        if schema in (SCENE, SECTION) or isinstance(doc.get("sections"), list):
            if args.configuration is not None:
                raise wc.WorkflowError("USAGE", "--configuration requires a saved run")
            if isinstance(doc.get("sections"), list):
                rows = doc["sections"]
                index = args.section_index
                if index is None and len(rows) == 1:
                    index = 0
                if index is None or not 0 <= index < len(rows):
                    raise wc.WorkflowError("SECTION_REQUIRED", f"{len(rows)} sections; select --section-index N")
                if not isinstance(rows[index], dict) or rows[index].get("schema") != SECTION:
                    raise wc.WorkflowError("INVALID_SOURCE", "expected opensci.optical_section")
                return {"sections": [rows[index]], "angles": doc.get("angles")}, "section"
            if args.section_index is not None:
                raise wc.WorkflowError("USAGE", "--section-index requires a sections array")
            return doc, "scene" if schema == SCENE else "section"
        if not args.evaluate:
            raise wc.WorkflowError("EVALUATION_REQUIRED",
                                   "use a computed run, a Viewer scene, an optical section, or --evaluate for a Project")
    if args.section_index is not None:
        raise wc.WorkflowError("USAGE", "--section-index requires a sections array")
    from dataclasses import replace

    from .viewer.snapshot import build_snapshot, resolve_target, run_explicit_local_evaluation

    spec = resolve_target(path, configuration=args.configuration)
    if spec.kind == "run":
        built = build_snapshot(spec)
        kind = "run"
    else:
        if not args.evaluate:
            raise wc.WorkflowError("EVALUATION_REQUIRED", "use --evaluate for a Project")
        with _tempdir.TemporaryDirectory(prefix="os-optics-figure-") as temp:
            run, digest = run_explicit_local_evaluation(path.resolve(), Path(temp))
            built = build_snapshot(replace(spec, run_dir=run, evaluation_mode="explicit_local_temp",
                                           evaluated_project_hash=digest))
        kind = "evaluation"
    if not built.snapshot["is_computed_result"] or not built.scene_document:
        raise wc.WorkflowError("NO_COMPUTED_RESULT", f"no computed optical scene in {path.name}")
    return built.scene_document, kind


def _cut_only(scene: dict) -> dict:
    """The scene with only the mesh facets a section through its chief rays can cross. A section reads no others and no
    3D outlines, and a large lens has millions of both. A scene without a plane along two design axes, or a mesh
    that does not decode, stays whole."""
    import numpy as np

    try:
        chief = np.array([p for beam in scene["beams"] for run in beam["runs"] if run["role"] == "PRIMARY"
                          for p in run["points"]], dtype=float).reshape(-1, 3)
        low, high = chief.min(0), chief.max(0)
        planes = [(axis, (low[axis] + high[axis]) / 2) for axis in range(3) if high[axis] - low[axis] <= TRACE_MM]
        if not planes:
            return scene
        parts = []
        for part in scene["parts"]:
            meshes = []
            for mesh in part["meshes"]:
                xyz = np.frombuffer(base64.b64decode(mesh["positions"]), "<f4").reshape(-1, 3)
                index = np.frombuffer(base64.b64decode(mesh["indices"]), "<u4").reshape(-1, 3)
                if not np.isfinite(xyz).all():
                    return scene
                keep = np.zeros(len(index), bool)
                for axis, offset in planes:
                    across = xyz[index, axis]
                    keep |= (across.min(1) <= offset + CUT_MARGIN_MM) & (across.max(1) >= offset - CUT_MARGIN_MM)
                keep[:1] = True  # a mesh the section misses is still a mesh
                used, local = np.unique(index[keep], return_inverse=True)
                small = {**mesh, "indices": base64.b64encode(local.astype("<u4").tobytes()).decode("ascii")}
                for name in {"positions", "normals"} & mesh.keys():
                    rows = np.frombuffer(base64.b64decode(mesh[name]), np.uint8).reshape(len(xyz), -1)
                    small[name] = base64.b64encode(rows[used].tobytes()).decode("ascii")
                meshes.append(small)
            parts.append({**part, "meshes": meshes, "outlines": []})
        return {**scene, "parts": parts}
    except (KeyError, TypeError, ValueError, IndexError):
        return scene  # the compositor reports what is wrong with it


def _asset(name: str) -> str:
    return resources.files("os_optics_kit.viewer").joinpath("assets", name).read_text(encoding="utf-8")


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def portable_page(payload: dict) -> str:
    """Inline trusted package resources only. Even a literal closing script tag in a label is inert data."""
    html = _asset("figure.html")
    css = _asset("figure.css")
    html = html.replace('<link rel="stylesheet" href="/assets/figure.css">', f"<style>{css}</style>")
    for module in (*GEOMETRY, *DRAW, "figure"):
        script = _asset(module + ".js")
        html = html.replace(f'<script src="/assets/{module}.js"></script>', f"<script>{script}</script>")
    data = _json(payload).replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    csp = ("default-src 'none'; img-src data: blob:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
           "base-uri 'none'; form-action 'none'")
    html = html.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n  '
                        f'<meta http-equiv="Content-Security-Policy" content="{csp}">')
    return html.replace("<!--FIGURE-DATA-->", f'<script type="application/json" id="figure-input">{data}</script>')


def _browser(args, stack):
    from .render_views import browser_failure, capture_install_hint, find_browser

    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        raise wc.WorkflowError("CAPTURE_NOT_INSTALLED", "SVG and PNG figures need the render extra: "
                               f"{capture_install_hint()}; or use --format html") from None
    pw = stack.enter_context(sync_playwright())
    path = find_browser(args.browser)
    if not path and (args.browser or not Path(pw.chromium.executable_path).is_file()):
        raise wc.WorkflowError("BROWSER_NOT_FOUND", "no Chrome/Chromium found; pass its executable with --browser PATH, or "
                               "use --format html")
    try:
        chrome = stack.enter_context(pw.chromium.launch(executable_path=path, headless=True, timeout=30000))
        page = chrome.new_page(offline=True, service_workers="block")
        page.set_content('<!doctype html><html><body></body></html>')
    except Error as error:
        raise wc.WorkflowError("CAPTURE_FAILED",
                               f"Chrome/Chromium could not start: {browser_failure(error)}") from None
    for module in (*GEOMETRY, *DRAW):
        page.add_script_tag(content=_asset(module + ".js"))
    return page


_PREPARE = """({file, options, locale}) => {
    const state = OSOFigureState.setup(window.cuts, file, options, locale);
    const sheet = window.sheet = OSOFigureRender.composition(state.view, state.layout, locale);
    return {
        layout:state.layout, width_px:sheet.pixels, height_px:sheet.rows,
        width_mm:sheet.width, height_mm:sheet.height, section:state.view.pl.name,
        matched:state.matched, overlaps:sheet.risk, visible:sheet.visible, ray_groups:sheet.channels.rays.length,
        elements:state.view.optics.length,
        omitted:[...new Set((state.view.sides || [state.view]).flatMap(s => s.omitted || []))],
    };
}"""

_PNG = """async layer => {
    const data = await OSOFigureRender.png(window.sheet, layer);
    return await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(reader.error);
        reader.onload = () => resolve(reader.result.split(',')[1]);
        reader.readAsDataURL(data);
    });
}"""


def _draw(page, args, file, options, folder: Path) -> dict:
    record = page.evaluate(_PREPARE, {"file": file, "options": options, "locale": args.language})
    layout = record.pop("layout")
    name = layout["preset"]
    wc.write_json(folder / f"{name}.layout.json", layout)
    record.update(preset=name, layout=f"{name}.layout.json", files={})
    for layer in ("", *record["visible"]) if args.layers else ("",):
        base = f"{name}.{layer}" if layer else name
        files = record["files"][layer or "composite"] = {}
        if args.format in ("svg", "both"):
            svg = page.evaluate("layer => window.sheet.svg(layer)", layer)
            files["svg"] = f"{base}.svg"
            (folder / files["svg"]).write_bytes(svg.encode("utf-8"))
        if args.format in ("png", "both"):
            blob = base64.b64decode(page.evaluate(_PNG, layer), validate=True)
            files["png"] = f"{base}.png"
            (folder / files["png"]).write_bytes(blob)
    return record


def _recovery(kind: str, path: Path, configuration: str | None, scene: dict) -> str:
    """The 3D view of a system without a section. ``render`` reads a saved run, not a Project or a scene, and needs another
    up direction than +Z for a system along Z."""
    axis = scene.get("main_axis") or (0, 0, 0)
    options = "--out DIR --camera 55,22 --beams" + (" --up-axis 0,1,0" if abs(axis[2]) > 0.9 else "")
    if kind == "run":
        run = (path / "configurations" / configuration if configuration else path).as_posix()
        run = f'"{run}"' if " " in run else run
        return f"draw this system in 3D: os-optics-kit render {run} {options}"
    first = "run this Project with os-optics project run, then draw the run" if kind == "evaluation" else "draw its run"
    return f"{first} in 3D: os-optics-kit render RUN {options}"


def _source(page, args, path: Path, file, options, folder: Path) -> dict:
    doc, kind = _read_source(path, args)
    encoded = _json(doc)
    result: dict = {"source": path.name, "kind": kind, "data_sha256": hashlib.sha256(encoded.encode("ascii")).hexdigest(),
              "outputs": []}
    if doc.get("schema") == SCENE:
        doc = _cut_only(doc)
        encoded = _json(doc)
    cut = False
    presets = PRESETS if args.preset == "all" else (args.preset,)
    if page:
        try:
            page.evaluate("""([data, language]) => {
                window.sheet = null;
                window.cuts = OSOFigureState.views(JSON.parse(data), language);
            }""", [encoded, args.language])
            cut = True
            for preset in presets:
                settings = {**options, "preset": preset}
                result["outputs"].append(_draw(page, args, file, settings, folder))
        except Exception as error:
            if isinstance(error, (wc.WorkflowError, OSError)):
                raise
            reason = str(error).splitlines()[0].removeprefix("Page.evaluate: ").removeprefix("Error: ")
            # The section, not its layout, is missing. A section document has no 3D view behind it.
            details = {} if cut or kind == "section" else {"recovery": _recovery(kind, path, args.configuration, doc)}
            raise wc.WorkflowError("FIGURE_FAILED", f"{path.name}: {reason}", **details) from error
    if args.editor or not page:
        result["editor"] = "figure.html"
        data = {"scene": doc, "name": path.name, "layout": file,
                "options": {**options, "preset": presets[0]}, "locale": args.language}
        (folder / "figure.html").write_bytes(portable_page(data).encode("utf-8"))
    return result


def _publish(staged: Path, out: Path) -> None:
    wc.check_output(out, False)
    if not out.exists():
        staged.rename(out)
        return
    # An existing empty directory may itself be a mounted output. Create files
    # exclusively there and always publish the manifest last.
    for child in sorted(staged.iterdir(), key=lambda p: p.name == "manifest.json"):
        if child.is_dir():
            shutil.copytree(child, out / child.name)
        else:
            with child.open("rb") as src, (out / child.name).open("xb") as dst:
                shutil.copyfileobj(src, dst)


def run(args) -> dict:
    from contextlib import ExitStack

    options = _options(args)
    dest = args.out.resolve()
    wc.check_output(dest, False)
    for source in args.inputs:  # before a missing browser is reported
        if not source.exists():
            raise wc.WorkflowError("INPUT_NOT_FOUND", wc.not_a_run(source, "a run, a scene or a section document"),
                                   path=source.as_posix())
    file = wc.read_json(args.layout) if args.layout else None
    if args.layout and (not isinstance(file, dict) or file.get("schema") != "os-optics.figure.layout"):
        raise wc.WorkflowError("INVALID_LAYOUT", "expected an os-optics.figure.layout JSON file")
    manifest: dict = {"schema": "os-optics.figure.manifest", "version": 1, "kit_version": __version__,
                "status": "WRITTEN", "rendered": args.format != "html", "sources": []}
    dest.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        temp = stack.enter_context(_tempdir.TemporaryDirectory(prefix=".figure-", dir=dest.parent))
        staged = Path(temp) / "figures"
        staged.mkdir()
        page = None if args.format == "html" else _browser(args, stack)
        for i, source in enumerate(args.inputs, 1):
            folder = staged
            if len(args.inputs) > 1:
                stub = re.sub(r"[^\w.-]", "_", source.stem).strip(" .")[:56] or "source"
                folder = staged / f"{i:03d}-{stub}"
                folder.mkdir()
            row = _source(page, args, source, file, options, folder)
            row["directory"] = folder.relative_to(staged).as_posix()
            manifest["sources"].append(row)
        wc.write_json(staged / "manifest.json", manifest)
        _publish(staged, dest)
    return {**manifest, "manifest": (dest / "manifest.json").as_posix()}


def main(argv: list[str] | None = None) -> int:
    return wc.emit(lambda: wc.refuse_denied_output(lambda: run(build_parser().parse_args(argv))), {"WRITTEN": 0})


if __name__ == "__main__":
    raise SystemExit(main())
