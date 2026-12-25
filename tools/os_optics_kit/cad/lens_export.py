"""``os-optics-kit cad export``: STEP solids and ISO 10110 drawings (PDF, DXF) of a Project's lens elements.

For every selected glass element the command writes, into a new output directory:

* ``<stem>.step``: the nominal solid in millimetres (part frame: +Z along the element's model axis, S1 vertex at the origin), read
  back and checked before it is kept (one valid closed solid; centre thickness, outline and volume against the
  Project's geometry; approximated surfaces re-measured);
* ``<stem>.pdf`` and ``<stem>.dxf``: the same dimensioned, toleranced drawing (printable and editable);
* ``export.json``: per element its status, files and hashes, geometry facts, approximations, the read-back check, the
  callouts drawn, missing production data, what each ISO 10110 text states in fixed units (or why it is not read),
  what the Project states and the files leave out (``omitted``, by ``lens_fields``) and problems. A diffractive
  structure is data on the drawing and in the report, never in the solid.

``<stem>`` is the part number (the spec's ``part_number``, else a safe form of the element id). Manufacturing values
come only from ``--spec``: the Engine's Project states geometry, material, clear apertures and coatings' optical
performance, never a tolerance. A part whose spec lacks a required value is exported as a ``QUOTATION_DRAFT`` (its
drawing says so and lists the missing fields); an element whose geometry cannot be exported is ``UNSUPPORTED`` with
its problems and gets no files. An element whose drawing cannot be made (``DRAWING_DOES_NOT_FIT``,
``DIMENSION_NOT_EXACT``) keeps its checked STEP file alone: it is ``INCOMPLETE``, ``missing_files`` names the drawing's
files, and nothing in its entry claims production. Everything is built in memory first; nothing is written when the
request is refused.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from . import lens_model as lm

#: Overall statuses and their exit codes (``cad_tool.EXIT_CODES`` includes them).
EXIT_CODES = {"EXPORTED": 0, "QUOTATION_DRAFT": 2, "INCOMPLETE": 2, "NOTHING_EXPORTED": 2}
REPORT = "export.json"
REPORT_SCHEMA = "os-optics-kit.lens-export"
REPORT_SCHEMA_VERSION = 1
#: The entries an export can write: the report and the part files. ``--overwrite`` replaces only the entries this run
#: writes and the files an earlier report in ``--out`` lists (``_replaced``), never another file of these types.
PRODUCED = (REPORT, re.compile(r".+\.(step|pdf|dxf)", re.IGNORECASE))
SUFFIXES = (".step", ".pdf", ".dxf")


def _replaced(out: Path, writes: list[str]) -> list[str]:
    """The entries ``--overwrite`` replaces: ``writes`` and the part files an earlier ``export.json`` in ``out``
    lists. An entry to replace that is a directory is refused (``OUTPUT_EXISTS``): only files are replaced."""

    names = list(writes)
    try:
        earlier = json.loads((out / REPORT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        earlier = None
    if isinstance(earlier, dict) and earlier.get("schema") == REPORT_SCHEMA:
        for element in earlier.get("elements") or []:
            files = element.get("files") if isinstance(element, dict) else None
            for entry in (files or {}).values() if isinstance(files, dict) else []:
                name = entry.get("name") if isinstance(entry, dict) else None
                if (isinstance(name, str) and name not in names and Path(name).name == name
                        and PRODUCED[1].fullmatch(name)):
                    names.append(name)
    for name in names:
        path = out / name
        if path.is_dir() and not path.is_symlink():
            raise wc.WorkflowError("OUTPUT_EXISTS", f"{path.as_posix()} is a directory; --overwrite replaces only "
                                   "files: choose another --out", out=out.as_posix())
    return names


def _requested(values: list[str]) -> list[str]:
    ids: list[str] = []
    for value in values:
        for item in value.split(","):
            item = item.strip()
            if not item:
                raise wc.WorkflowError("BAD_ARGUMENT", f"--lens {value!r} names an empty element id")
            if item not in ids:
                ids.append(item)
    return ids


def _require_backends() -> None:
    from . import occ

    occ.require()
    try:
        import ezdxf  # noqa: F401
    except ImportError:
        raise wc.WorkflowError("DXF_BACKEND_MISSING", "writing DXF drawings needs the ezdxf package, a dependency of "
                               "os-optics-kit: python -m pip install os-optics-kit") from None


def _file_entry(name: str, data: bytes) -> dict[str, Any]:
    return {"name": name, "sha256": wc.sha256_bytes(data), "bytes": len(data)}


def _surface_facts(surface: lm.LensSurface, written: str | None) -> dict[str, Any]:
    entry: dict[str, Any] = {"surface_id": surface.surface_id, "role": surface.role,
                             "vertex_z_mm": surface.vertex_z_mm,
                             "radius_mm": surface.radius_text, "convexity": surface.convexity}
    if surface.conic_text is not None:
        entry["conic"] = surface.conic_text
    if surface.coefficients_text:
        entry["aspheric_coefficients"] = {f"A{4 + 2 * i}": a for i, a in enumerate(surface.coefficients_text)}
    if surface.linear_text is not None:
        entry["linear_sag_coefficient"] = surface.linear_text
    if surface.cylinder_axis is not None:
        entry["cylinder_axis"] = surface.cylinder_axis
    if surface.clear_aperture is not None:
        entry["clear_aperture"] = surface.clear_aperture.as_dict()
    if surface.edge is not None:
        entry["own_edge"] = surface.edge.as_dict()
    if surface.coating is not None:
        entry["model_coating"] = {k: v for k, v in (("coating_id", surface.coating.coating_id),
                                                     ("kind", surface.coating.kind),
                                                     ("display_name", surface.coating.display_name)) if v is not None}
    if surface.diffractive is not None:
        entry["diffractive"] = {**surface.diffractive.as_dict(), "in_solid": False}
    if written is not None:
        entry["step_surface"] = written
    return entry


def _source_facts(part: lm.LensPart) -> dict[str, Any]:
    s = part.source
    entry = {"component_id": s.component_id, "member_id": s.member_id, "kind": s.kind, "model_id": s.model_id,
             "optical_sku": s.optical_sku, "display_name": s.display_name, "custom_part_key": s.custom_part_key,
             "catalog_version": s.catalog_version}
    return {k: v for k, v in entry.items() if v is not None}


def _geometry(part: lm.LensPart, step: Any) -> dict[str, Any]:
    edge = part.edge_thickness_mm()
    material = {"material_id": part.material.material_id}
    if part.material.display_name:
        material["display_name"] = part.material.display_name
    if part.material.maker:
        material["maker"] = part.material.maker
    facts: dict[str, Any] = {
        "frame": "part: +Z = the element's model axis (S1 to its last surface), S1 vertex at the origin, mm",
        "model_front_vertex_z_mm": part.model_vertex_z_mm,
        "outline": part.outline.as_dict(),
        "centre_thickness_mm": part.centre_thickness_text,
        "edge_thickness_mm": None if edge is None else round(edge, 9),
        "material": material,
        "surfaces": [_surface_facts(s, None if step is None else step.surfaces.get(s.surface_id))
                     for s in part.surfaces],
    }
    if part.group:
        facts["cemented_with"] = list(part.group)
    return facts


def _unread(entry: dict[str, Any]) -> list[dict[str, str]]:
    """The ISO 10110 texts of an element's specification that are not read, with the reason."""

    indications = entry.get("specification", {}).get("indications", {})
    return [{"field": path, "text": read["text"], "message": read["message"]} for path, read in indications.items()
            if read["indication"] is None]


def export_lenses(args: Any) -> dict[str, Any]:
    from .. import _version
    from . import lens_drawing, lens_source, lens_spec, lens_step

    requested = _requested(args.lens)
    source = Path(args.project)
    spec_path = None if args.spec is None else Path(args.spec)
    out = Path(args.out)
    inputs = [source, spec_path, None if args.catalog is None else Path(args.catalog)]
    wc.check_output(out, args.overwrite, PRODUCED, keep=inputs)
    _require_backends()
    max_deviation = lens_step.DEFAULT_MAX_DEVIATION_MM if args.max_deviation is None else float(args.max_deviation)

    spec = None if spec_path is None else lens_spec.load_spec(spec_path)
    selection = lens_source.read_selection(source, requested, configuration=args.configuration, catalog=args.catalog)
    not_selected: list[str] = []
    if spec is not None:
        lens_spec.check_part_keys(spec, selection.lens_ids)
        exported = {part.element_id for part in selection.parts} | {p.element_id for p in selection.problems}
        not_selected = sorted(key for key in spec.parts if key not in exported)

    # Every part's spec first: a spec that does not fit a part (a surface it does not have) refuses the request.
    specs = {part.element_id: lens_spec.resolve(part, spec) for part in selection.parts}
    stems: dict[str, str] = {}
    seen: dict[str, str] = {}
    for part in selection.parts:
        stem = lens_spec.file_stem(specs[part.element_id].part_number)
        other = seen.get(stem.casefold())
        if other is not None:
            raise wc.WorkflowError("PART_FILE_CONFLICT", f"the parts {other} and {part.element_id} would both be written "
                                   f"as {stem}.*; give them distinct part numbers in --spec",
                                   elements=[other, part.element_id], stem=stem)
        seen[stem.casefold()] = part.element_id
        stems[part.element_id] = stem

    identity = wc.engine_identity()
    context = lens_drawing.DrawingContext(project_name=selection.project.get("name", source.name),
                                          project_sha256=selection.project.get("sha256", ""),
                                          kit_version=_version.__version__,
                                          engine_version=identity["engine_version"])
    files: dict[str, bytes] = {}
    entries: dict[str, dict[str, Any]] = {}
    for part in selection.parts:
        pspec = specs[part.element_id]
        stem = stems[part.element_id]
        entry: dict[str, Any] = {"element_id": part.element_id, "part_id": part.part_id,
                                 "part_number": pspec.part_number, "source": _source_facts(part)}
        try:
            step = lens_step.build_step(part, product_name=pspec.part_number, file_name=f"{stem}.step",
                                        max_deviation_mm=max_deviation)
        except lens_step.StepUnsupported as exc:
            problem = lm.ElementProblem(part.element_id, exc.code, str(exc), surface_id=exc.surface_id)
            entry.update(status=lm.UNSUPPORTED, geometry=_geometry(part, None), problems=[problem.as_dict()])
            entries[part.element_id] = entry
            continue
        geometry = _geometry(part, step)
        geometry["approximations"] = [a.as_dict() for a in step.approximations]
        geometry["step_check"] = step.check
        if not step.check.get("ok", False):
            entry.update(status=lm.UNSUPPORTED, geometry=geometry,
                         problems=[{"code": "STEP_CHECK_FAILED", "message": "the STEP solid read back does not match "
                                    "the Project's geometry: " + "; ".join(map(str, step.check.get("problems", [])))}])
            entries[part.element_id] = entry
            continue
        names = {"step": f"{stem}.step", "pdf": f"{stem}.pdf", "dxf": f"{stem}.dxf"}
        datas = {"step": step.data}
        specification = {"missing": list(pspec.missing), "sources": dict(sorted(pspec.sources.items())),
                         "indications": lens_spec.indications(part, pspec)}
        tables = lens_spec.drawing_tables(part, pspec)
        try:
            drawing = lens_drawing.build_drawing(part, pspec, tables, context)
        except lens_drawing.DrawingDoesNotFit as exc:
            entry.update(status=lm.INCOMPLETE, missing_files=[names["pdf"], names["dxf"]], geometry=geometry,
                         specification=specification,
                         problems=[{"code": exc.code, "message": str(exc), "details": {"layout": exc.problems}}])
        else:
            datas.update(pdf=drawing.pdf, dxf=drawing.dxf)
            entry.update(status=lm.EXPORTED if pspec.complete else lm.QUOTATION_DRAFT, geometry=geometry,
                         drawing={"sheet": drawing.sheet, "scale": drawing.scale,
                                  "status": "PRODUCTION" if pspec.complete else "QUOTATION DRAFT",
                                  "callouts": list(drawing.callouts)},
                         specification=specification, problems=[])
        entry["files"] = {kind: _file_entry(names[kind], data) for kind, data in datas.items()}
        files.update((names[kind], data) for kind, data in datas.items())
        if part.notes:
            entry["notes"] = list(part.notes)
        entry["omitted"] = [o.as_dict() for o in part.omissions]
        entries[part.element_id] = entry
    for problem in selection.problems:
        entry = entries.setdefault(problem.element_id, {"element_id": problem.element_id, "status": lm.UNSUPPORTED,
                                                        "problems": []})
        entry["status"] = lm.UNSUPPORTED
        entry.setdefault("problems", []).append(problem.as_dict())

    # Report order: the requested order, each request's elements as the selection expanded them.
    ordered: list[dict[str, Any]] = []
    for request in selection.selected:
        for element_id in request["element_ids"]:
            if element_id in entries:
                entry = entries.pop(element_id)
                entry["requested"] = request["requested"]
                ordered.append(entry)
    ordered.extend(entries.values())

    statuses = [entry["status"] for entry in ordered]
    if not files:
        status = "NOTHING_EXPORTED"
    elif lm.UNSUPPORTED in statuses or lm.INCOMPLETE in statuses:
        status = "INCOMPLETE"
    elif lm.QUOTATION_DRAFT in statuses:
        status = "QUOTATION_DRAFT"
    else:
        status = "EXPORTED"
    report = {
        "schema": REPORT_SCHEMA, "schema_version": REPORT_SCHEMA_VERSION, "status": status,
        "inputs": {"project": selection.project,
                   "spec": None if spec is None else {"name": spec.name, "sha256": spec.sha256},
                   "requested": requested},
        "producer": {"kit_version": _version.__version__, **identity},
        "settings": {"max_deviation_mm": max_deviation, "units": "mm",
                     "dimension_text": lens_drawing.ROUNDING_RULE},
        "elements": ordered,
        "spec_parts_not_selected": not_selected,
    }
    writes = [*files, REPORT]
    replaced = _replaced(out, writes) if args.overwrite and out.is_dir() else writes
    out_dir = wc.prepare_output(out, args.overwrite, replaced, keep=inputs, writes=writes)
    for name, data in files.items():
        (out_dir / name).write_bytes(data)
    wc.write_text_atomic(out_dir / REPORT, wc.json_text(report))
    omitted = {part.element_id: part.omissions for part in selection.parts}
    return {"status": status, "out": out_dir.as_posix(), "report": REPORT,
            "elements": [{"element_id": e["element_id"], "status": e["status"],
                          **({"part_number": e["part_number"]} if "part_number" in e else {}),
                          **({"files": [f["name"] for f in e["files"].values()]} if "files" in e else {}),
                          **({"missing_files": e["missing_files"]} if "missing_files" in e else {}),
                          **({"missing": e["specification"]["missing"]} if e.get("specification", {}).get("missing")
                             else {}),
                          **({"indications_not_read": unread} if (unread := _unread(e)) else {}),
                          **({"not_in_solid": hidden} if (hidden := [
                              f"{s['surface_id']}.diffractive" for s in e.get("geometry", {}).get("surfaces", [])
                              if "diffractive" in s]) else {}),
                          **({"omitted": drawn} if (drawn := [
                              f"{o.where}.{o.field}" for o in omitted.get(e["element_id"], ()) if o.drawn]) else {}),
                          **({"problems": [p["code"] for p in e["problems"]]} if e.get("problems") else {})}
                         for e in ordered]}
