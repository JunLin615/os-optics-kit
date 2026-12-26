"""The ``cad`` command's work: read a CAD file, decide each body's role, build the optical and mechanical models, and
write a Project (standalone, or the parts added to a copy of an existing Project) with a report of what was imported
and how exactly.

Honesty rules (``tools/cad.md``): an optic is written only from analytic faces (or a fit the user asked for, stated as
fitted); its material is the one the user names (never read from the CAD file); a body that cannot be imported is
listed with a code, and the Project is then ``INCOMPLETE``; mechanical facets state their chord deviation.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
from pathlib import Path
from typing import Any, NoReturn

from .. import _engine, geometry3d as g3, pattern_files, workflow_common as wc
from . import mechanics, model as m

REPORT_SCHEMA = "os-optics-kit.cad-report"
REPORT_VERSION = 1
STEP_SUFFIXES = (".step", ".stp")
IGES_SUFFIXES = (".iges", ".igs")
STL_SUFFIXES = (".stl",)
#: Roles whose body is a transmissive optic (needs a material).
TRANSMISSIVE = ("lens", "window", "prism")
#: Recognized optics with a curved optical face: a --material without a body applies to them; a flat plate or polyhedron
#: among other bodies needs its own role or material (it may be glass or metal).
CURVED_KINDS = ("LENS", "CYLINDRICAL_LENS", "AXICON")
#: The Engine traces this many planar patches of one facet surface unless the Project's compute budget says more.
ENGINE_DEFAULT_PATCHES = 1024
#: The probe beam: wavelength (nm, the d line vendors quote focal lengths at), power (W), distance before the first
#: vertex (mm), waist as a share of the smallest clear semi-aperture (the Engine's prescription probe samples 4% of the
#: clear pupil radius; at most 1 mm).
PROBE_WAVELENGTH_NM = 587.6
PROBE_POWER_W = 0.001
PROBE_LEAD_MM = 10.0
PROBE_WAIST_SHARE = 0.04
PROBE_MAX_WAIST_MM = 1.0
#: Where the probe's plane goes when no paraxial focus is found: this far beyond the element's last vertex (mm).
PROBE_PLANE_FALLBACK_MM = 50.0
#: The band of a model with no glass (mirrors, opaque mechanics), nm.
OPEN_BAND_NM = mechanics.OPEN_BAND_NM
OPAQUE_MATERIAL_ID = mechanics.OPAQUE_MATERIAL_ID
LIST_LIMIT = 12


# ---------------------------------------------------------------------------------------------------- reading

def _backend():
    from . import occ

    occ.require()
    return occ


def read_document(path: Path, units: str | None) -> tuple[m.CadDocument, Any]:
    """The file read by the reader its suffix selects, and the backend geometry queries (``None`` for STL)."""

    from ..cad_tool import UNITS

    wc.refuse_unreadable(path, kind="file")  # a closed input is READ_DENIED, not a missing one
    if not path.is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"{path} is not a file")
    suffix = path.suffix.lower()
    scale = UNITS[units] if units else None
    if suffix in STL_SUFFIXES:
        from . import stl

        return stl.read_stl(path, scale_to_mm=scale or 1.0, unit=units), None
    if suffix in STEP_SUFFIXES + IGES_SUFFIXES:
        occ = _backend()
        return occ.load(path, unit=units), occ.OccGeometry()
    raise wc.WorkflowError("CAD_FORMAT_UNSUPPORTED", f"{path.name}: the CAD reader takes .step/.stp, .iges/.igs or .stl files",
                           suffix=suffix)


def _recognize(body: m.Body, geometry: Any, axis_direction: Any) -> Any:
    """The body's ``optics.Candidate`` (its faces make an optic), ``optics.Unrecognized`` (why not), or ``None`` for a
    body without analytic faces (an STL mesh, an open shell)."""

    from . import optics

    if geometry is None or body.kind not in ("SOLID", "CLOSED_SHELL"):
        return None
    return optics.recognize(body, geometry, axis_direction=axis_direction)


def _is_optic(candidate: Any) -> bool:
    from . import optics

    return isinstance(candidate, optics.Candidate)


def _surface_summary(body: m.Body) -> dict[str, int]:
    counts: dict[str, int] = {}
    for face in body.faces:
        key = face.surface.kind if face.surface.basis != "RECOGNIZED" else f"{face.surface.kind} (recognized)"
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def _face_row(face: m.Face) -> dict[str, Any]:
    surface = face.surface
    row: dict[str, Any] = {"face_id": face.face_id, "kind": surface.kind, "basis": surface.basis, "stored_as": surface.source_type,
                           "area_mm2": _clean(face.area_mm2, 6), "point_mm": [_clean(c, 6) for c in face.sample_point],
                           "outward_normal": [_clean(c, 9) for c in face.sample_normal]}
    if surface.basis == "RECOGNIZED":
        row["deviation_mm"] = surface.deviation_mm
    for key in ("origin", "axis"):
        value = getattr(surface, key)
        if value is not None:
            row[f"{key}_mm" if key == "origin" else key] = [_clean(c, 9) for c in value]
    for key in ("radius", "minor_radius"):
        value = getattr(surface, key)
        if value is not None:
            row[f"{key}_mm"] = _clean(value, 9)
    if surface.semi_angle is not None:
        row["semi_angle_deg"] = _clean(math.degrees(surface.semi_angle), 9)
    return row


def _body_row(body: m.Body, candidate: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"body_id": body.body_id, "name": body.name, "path": list(body.path), "kind": body.kind,
                           "faces": len(body.faces), "surface_kinds": _surface_summary(body),
                           "box_mm": [list(body.box[0]), list(body.box[1])], "volume_mm3": body.volume_mm3, "notes": list(body.notes),
                           "face_list": [_face_row(f) for f in body.faces]}
    if candidate is not None:
        row["optic"] = {"recognized": _is_optic(candidate), **candidate.as_dict()}
    return row


def _document_facts(doc: m.CadDocument) -> dict[str, Any]:
    return {"source": doc.source, "format": doc.format, "file_unit": doc.file_unit, "scale_to_mm": doc.scale_to_mm,
            "unit_assumed": doc.unit_assumed, "header": doc.header}


def inspect_file(args: Any) -> dict[str, Any]:
    report_path = args.report
    if report_path is not None:
        _check_new(report_path, args.overwrite, (args.file,))
    doc, geometry = read_document(args.file, args.units)
    rows = []
    for body in doc.bodies:
        candidate = _recognize(body, geometry, args.axis_direction)
        rows.append(_body_row(body, candidate))
    optics = [r for r in rows if r.get("optic", {}).get("recognized")]
    report = {"schema": REPORT_SCHEMA, "schema_version": REPORT_VERSION, "command": "inspect", "status": "INSPECTED",
              **_document_facts(doc), "bodies": rows, "warnings": doc.warnings}
    if report_path is not None:
        _write(report_path, wc.json_text(report), args.overwrite)
    summary = {"status": "INSPECTED", **_document_facts(doc), "body_count": len(rows),
               "bodies": wc.bounded([{k: r[k] for k in ("body_id", "name", "kind", "faces")}
                                     | {"optic": r["optic"]["kind"] if r.get("optic", {}).get("recognized") else None}
                                     for r in rows], LIST_LIMIT),
               "optics": len(optics), "warnings": [w.get("code") for w in doc.warnings]}
    if report_path is not None:
        summary["report"] = str(report_path.resolve())
    summary["next_command"] = ["os-optics-kit", "cad", "import", str(args.file), "--out", "PROJECT.json"] + (
        ["--material", "GLASS"] if optics else [])
    return summary


# ---------------------------------------------------------------------------------------------------- roles and materials

def _known_body(doc: m.CadDocument, option: str, body_id: str, value: str) -> str:
    """``body_id`` as a body id of the file, or ``BODY_NOT_FOUND``: a binding to a body the file does not have is never
    dropped (a typo such as ``B22`` for ``B2`` would otherwise import without it)."""

    key = body_id.upper()
    ids = [b.body_id for b in doc.bodies]
    if key not in ids:
        raise wc.WorkflowError("BODY_NOT_FOUND", f"{option} {body_id}={value}: the file has no body {key}; its bodies are "
                               f"{', '.join(sorted(ids, key=_order)) or 'none'} (see 'cad inspect')", body=body_id, option=option)
    return key


def _bound(doc: m.CadDocument, option: str, pairs: list[tuple[str, str]], *, upper: bool) -> dict[str, str]:
    """``BODY=VALUE`` options as one value per known body; the same body given twice with different values is a
    ``BINDING_CONFLICT`` (never the last one silently)."""

    bound: dict[str, str] = {}
    for body_id, value in pairs:
        key = _known_body(doc, option, body_id, value)
        value = value.upper() if upper else value
        if key in bound and bound[key] != value:
            raise wc.WorkflowError("BINDING_CONFLICT", f"{option} {key}={bound[key]} and {option} {key}={value} name the same body "
                                   "with different values; give one", body=key, option=option, values=[bound[key], value])
        bound[key] = value
    return bound


def _roles(doc: m.CadDocument, args: Any) -> dict[str, str]:
    from ..cad_tool import ROLES

    roles = {b.body_id: args.role for b in doc.bodies}
    for body_id, role in args.body:
        if role not in ROLES:
            raise wc.WorkflowError("BAD_ARGUMENT", f"--body {body_id}={role}: a role is one of {', '.join(ROLES)}")
    roles.update(_bound(doc, "--body", args.body, upper=False))
    return roles


def _order(body_id: str) -> int:
    return int(body_id[1:]) if body_id[1:].isdigit() else 0


def _catalog(path: Path | None) -> Any:
    from os_optics.local import LocalRunError, load_public_catalog

    try:
        return load_public_catalog(path) if path is not None else load_public_catalog()
    except LocalRunError as exc:
        codes = ", ".join(p.code.value if hasattr(p.code, "value") else str(p.code) for p in exc.problems)
        raise wc.WorkflowError("CATALOG_UNAVAILABLE", f"the material catalog could not be read ({codes}): {exc}. Give "
                               "--catalog FILE, or a material JSON file instead of a name") from None


class Materials:
    """The materials named on the command line, resolved once each: ``material(body_id)`` -> the Project material id (or
    ``None`` when none is named for the body); ``documents`` -> the ``model_materials`` entries used."""

    def __init__(self, bindings: list[tuple[str | None, str]], catalog_path: Path | None) -> None:
        self.default: str | None = None
        self.per_body: dict[str, str] = {}
        self._names: dict[str, list[str]] = {}
        self._defaults: list[str] = []
        for body, name in bindings:
            if body is None:
                self.default = self.default or name
                if name not in self._defaults:
                    self._defaults.append(name)
            else:
                body = body.upper()
                self.per_body[body] = name
                self._names.setdefault(body, [])
                if name not in self._names[body]:
                    self._names[body].append(name)
        self.catalog_path = catalog_path
        self._catalog: Any = None
        self._resolved: dict[str, dict[str, Any]] = {}
        self._by_id: dict[str, tuple[str, dict[str, Any]]] = {}
        self.used: dict[str, dict[str, Any]] = {}
        self.sources: dict[str, str] = {}

    def files(self) -> list[Path]:
        """The material files named (inputs: an output never replaces one)."""

        names = self._defaults + [n for names in self._names.values() for n in names]
        return [Path(n) for n in names if n.lower().endswith(".json")]

    def check(self, doc: m.CadDocument) -> None:
        """Every named material resolved before anything is built: each ``BODY=NAME`` names a body of the file and one
        material (two names of one material are one binding, two materials are a ``BINDING_CONFLICT``), and one Project
        material id never stands for two different materials (``MATERIAL_ID_CONFLICT``)."""

        for body, names in self._names.items():
            _known_body(doc, "--material", body, names[0])
            documents = [self._resolve(n) for n in names]
            if any(d != documents[0] for d in documents[1:]):
                listed = " and ".join(f"--material {body}={n}" for n in names)
                raise wc.WorkflowError("BINDING_CONFLICT", f"{listed} name different materials for one body; give one",
                                       body=body, option="--material", values=names)
        documents = [self._resolve(n) for n in self._defaults]
        if any(d != documents[0] for d in documents[1:]):
            raise wc.WorkflowError("BINDING_CONFLICT", f"{' and '.join(f'--material {n}' for n in self._defaults)} name different "
                                   "materials: give one --material without a body (the default) and BODY=NAME for the others",
                                   option="--material", values=self._defaults)

    def named(self, body_id: str) -> str | None:
        return self.per_body.get(body_id, self.default)

    def material(self, body_id: str) -> str | None:
        name = self.named(body_id)
        if name is None:
            return None
        document = self._resolve(name)
        self.used[document["material_id"]] = document
        return document["material_id"]

    def catalog_ids(self) -> set[str]:
        """The Project material ids copied from the catalog (their dispersion is the catalog's)."""

        return {k for k, v in self.sources.items() if v.startswith("catalog ")}

    def band(self, material_ids: list[str]) -> tuple[float, float]:
        low, high = OPEN_BAND_NM
        for material_id in material_ids:
            band = self.used[material_id]["valid_band_nm"]
            low, high = max(low, float(band["min_nm"])), min(high, float(band["max_nm"]))
        if not low < high:
            raise wc.WorkflowError("MATERIAL_BANDS_DISJOINT", f"the materials {', '.join(material_ids)} share no valid band")
        return low, high

    def _resolve(self, name: str) -> dict[str, Any]:
        if name in self._resolved:
            return self._resolved[name]
        if name.lower().endswith(".json"):
            document = self._from_file(Path(name))
        else:
            document = self._from_catalog(name)
        material_id = document["material_id"]
        if material_id == OPAQUE_MATERIAL_ID:
            raise wc.WorkflowError("MATERIAL_ID_CONFLICT", f"material {name!r}: the id {OPAQUE_MATERIAL_ID} is the importer's "
                                   "opaque mechanics material; give the material another material_id", material=name)
        seen = self._by_id.get(material_id)
        if seen is not None and seen[1] != document:
            raise wc.WorkflowError("MATERIAL_ID_CONFLICT", f"materials {seen[0]!r} and {name!r} are different materials with one "
                                   f"material_id {material_id!r}: a Project holds one material per id, so one of them would "
                                   "silently become the other. Give one of them another material_id",
                                   material_id=material_id, materials=[seen[0], name])
        self._by_id.setdefault(material_id, (name, document))
        self._resolved[name] = document
        return document

    def _from_file(self, path: Path) -> dict[str, Any]:
        from os_optics._vendor.shared_contracts.optical_design.optical_model import ProjectModelMaterialV1

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise wc.WorkflowError("MATERIAL_FILE_UNREADABLE", f"{path}: {exc}") from None
        try:
            material = ProjectModelMaterialV1.model_validate(data)
        except Exception as exc:  # pydantic ValidationError: the contract's own message
            raise wc.WorkflowError("MATERIAL_INVALID", f"{path} is not a Project model material: {exc}") from None
        document = material.model_dump(mode="json", by_alias=True, exclude_none=True)
        self.sources.setdefault(document["material_id"], f"file {path.name}")
        return document

    def _from_catalog(self, name: str) -> dict[str, Any]:
        from os_optics.catalog_copy import copy_catalog_material
        from os_optics.catalog_materials import MaterialQueryError, lookup_material

        if self._catalog is None:
            self._catalog = _catalog(self.catalog_path)
        try:
            found = lookup_material(self._catalog, name)
        except MaterialQueryError as exc:
            raise wc.WorkflowError("MATERIAL_UNKNOWN", f"material {name!r}: {exc}") from None
        resolved = found["resolution"]["resolved"]
        if resolved is None:
            candidates = [c.get("material_id") for c in found.get("candidates", [])][:8]
            raise wc.WorkflowError("MATERIAL_UNKNOWN", f"material {name!r} is not one published material: {found.get('next_step')}",
                                   material=name, candidates=candidates)
        published = self._catalog.material(resolved)
        document = copy_catalog_material(published, self._catalog.catalog_version).model_dump(mode="json", by_alias=True,
                                                                                               exclude_none=True)
        self.sources.setdefault(document["material_id"], f"catalog {self._catalog.catalog_version} ({name})")
        return document


# ---------------------------------------------------------------------------------------------------- ids and poses

def _prefix(args: Any) -> str:
    text = args.name if args.name else args.file.stem
    text = re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_-") or "CAD"
    if not text[0].isalpha():
        text = "P" + text
    return text[:40]


def compose(outer: tuple[list[float], list[float]], inner: dict[str, Any]) -> dict[str, Any]:
    """The pose ``outer`` (the CAD frame in the design frame) applied after ``inner`` (a frame in the CAD frame)."""

    position, quaternion = outer
    moved = g3.add(position, g3.rotate(quaternion, inner["position_mm"]))
    turned = g3.qmul(quaternion, inner["quaternion_wxyz"])
    norm = math.sqrt(sum(c * c for c in turned))
    turned = [c / norm for c in turned]
    if turned[0] < 0.0:
        turned = [-c for c in turned]
    return {"position_mm": [_clean(c) for c in moved], "quaternion_wxyz": [_clean(c, 15) for c in turned]}


def _clean(value: float, digits: int = 9) -> float:
    value = round(value, digits)
    return 0.0 if value == 0.0 else value


def _user_pose(args: Any) -> tuple[list[float], list[float]]:
    position = list(args.position) if args.position else [0.0, 0.0, 0.0]
    if args.quaternion:
        q = list(args.quaternion)
        norm = math.sqrt(sum(c * c for c in q))
        if not (math.isfinite(norm) and abs(norm - 1.0) <= 1e-6):
            raise wc.WorkflowError("BAD_ARGUMENT", f"--quaternion must be a unit quaternion W,X,Y,Z (|q| = {norm:.9g})")
        q = [c / norm for c in q]
    else:
        q = [1.0, 0.0, 0.0, 0.0]
    return position, q


# ---------------------------------------------------------------------------------------------------- outputs

def _same(a: Path, b: Path) -> bool:
    """Whether ``a`` and ``b`` are one file (one resolved path, or one existing file under two names: a link, a
    case-insensitive file system)."""

    try:
        if a.resolve() == b.resolve():
            return True
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def _check_new(path: Path, overwrite: bool, inputs: tuple[Path | None, ...]) -> None:
    for source in inputs:
        if source is not None and _same(path, source):
            raise wc.WorkflowError("OUTPUT_IS_INPUT", f"{path} is an input; choose another output")
    if path.is_dir():
        raise wc.WorkflowError("OUTPUT_IS_DIRECTORY", f"{path} is a directory; give a file")
    if path.exists() and not overwrite:
        raise wc.WorkflowError("OUTPUT_EXISTS", f"{path} exists. Choose another output or use --overwrite.")


def _write(path: Path, text: str, overwrite: bool) -> None:
    from ..import_prescription import _save_project

    _save_project(path, text, overwrite)


def _write_together(outputs: list[tuple[Path, str]], overwrite: bool) -> None:
    """Write the files of one result (the Project and its report) all or none: each is staged complete next to its path,
    then published; if any cannot be published, the ones already published are taken back and a file they replaced
    (``--overwrite``) is restored, so a failed write never leaves a new Project beside an old report or the reverse."""

    import tempfile

    from ..import_prescription import _publish_new

    staged: list[Path] = []
    published: list[tuple[Path, Path | None]] = []
    try:
        for path, text in outputs:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".cad-", suffix=".tmp", mode="w", encoding="utf-8",
                                             newline="\n", delete=False) as handle:
                staged.append(Path(handle.name))
                handle.write(text)
        for (path, _), tmp in zip(outputs, staged, strict=True):
            backup = None
            if overwrite and path.exists():
                backup = wc.temporary_beside(path, ".previous")
                wc.move_into_place(path, backup)
            try:
                if overwrite:
                    wc.move_into_place(tmp, path)
                else:
                    try:
                        _publish_new(tmp, path)
                    except FileExistsError as exc:
                        raise wc.WorkflowError("OUTPUT_EXISTS", f"{path} exists. Choose another output or use --overwrite.") from exc
            except BaseException:
                if backup is not None:
                    wc.move_into_place(backup, path)
                raise
            published.append((path, backup))
    except BaseException:
        for path, backup in reversed(published):
            if backup is not None:
                wc.move_into_place(backup, path)
            else:
                path.unlink(missing_ok=True)
        raise
    finally:
        for tmp in staged:
            tmp.unlink(missing_ok=True)
    for _, backup in published:
        if backup is not None:
            backup.unlink(missing_ok=True)


def _report_path(args: Any) -> Path:
    if args.report is not None:
        return args.report
    name = args.out.name[:-5] if args.out.name.lower().endswith(".json") else args.out.name
    if name.lower().endswith(".project"):
        name = name[: -len(".project")]
    return args.out.with_name(f"{name}.cad-report.json")


# ---------------------------------------------------------------------------------------------------- import

def import_file(args: Any) -> dict[str, Any]:
    _engine.require_engine()
    report_path = _report_path(args)
    materials = Materials(args.material, args.catalog)
    # Every file the import reads is an input no output may replace, even with --overwrite.
    inputs = (args.file, args.into, args.catalog, *materials.files())
    _check_new(args.out, args.overwrite, inputs)
    _check_new(report_path, args.overwrite, inputs)
    if _same(args.out, report_path):
        raise wc.WorkflowError("OUTPUT_IS_INPUT", "--report and --out name the same file")
    if args.facets and args.chord_deviation:
        raise wc.WorkflowError("BAD_ARGUMENT", "--facets exact and --chord-deviation exclude each other")
    if args.wavelength_nm is not None and (args.no_probe or args.into is not None):
        raise wc.WorkflowError(
            "BINDING_UNUSED", f"--wavelength-nm {args.wavelength_nm:g} sets the probe beam's wavelength, and no probe is added "
            + ("(--no-probe)" if args.no_probe else "to a bench (--into)") + ". Nothing was written. Drop --wavelength-nm",
            option="--wavelength-nm", value=args.wavelength_nm)
    pose = _user_pose(args)
    bench = _read_bench(args.into) if args.into is not None else None

    doc, geometry = read_document(args.file, args.units)
    roles = _roles(doc, args)
    reflect = _bound(doc, "--reflect", args.reflect, upper=True)
    materials.check(doc)
    _check_unused(doc, roles, materials, reflect)
    prefix = _prefix(args)

    rows: dict[str, dict[str, Any]] = {b.body_id: _body_row(b, None) for b in doc.bodies}
    elements: list[tuple[m.Body, str]] = []
    mechanical: list[m.Body] = []
    missing_material: list[str] = []
    ambiguous: list[str] = []
    candidates: dict[str, Any] = {}
    importable = [b for b in doc.bodies if roles[b.body_id] != "ignore" and b.kind != "OPEN_SHELL"]
    default_takers: list[str] = []  # bodies the --material without a body is applied to
    auto_mechanical: list[str] = []  # bodies made opaque mechanics by role auto (their geometry is no optic)
    for body in doc.bodies:
        role = roles[body.body_id]
        row = rows[body.body_id]
        row["role_asked"] = role
        if role == "ignore":
            row.update(role="ignore", imported=False, code="IGNORED", message="--role/--body ignore")
            continue
        if body.kind == "OPEN_SHELL":
            row.update(role=role, imported=False, code="OPEN_SHELL", message="the body is an open shell (no inside): it is "
                       "neither a solid optic nor an opaque solid; close it in the CAD tool and export it as a solid")
            continue
        candidate = _recognize(body, geometry, args.axis_direction)
        candidates[body.body_id] = candidate
        if candidate is not None:
            row["optic"] = {"recognized": _is_optic(candidate), **candidate.as_dict()}
        if role == "auto":
            # Optical intent the user stated for this body: its own material or mirrored face, or the material without a
            # body when the file has this one body. Such a body is an optic or is refused, never opaque mechanics.
            stated = _stated_optic(body.body_id, materials, reflect, len(importable))
            if not _is_optic(candidate) and stated:
                if body.body_id not in materials.per_body and materials.default is not None:
                    default_takers.append(body.body_id)
                code = candidate.code if candidate is not None else "OPTIC_NOT_ANALYTIC"
                why = candidate.message if candidate is not None else "the body has no analytic faces"
                row.update(role="auto", imported=False, code=code,
                           message=f"{stated} states that the body is an optic, but its faces do not make one ({why}); it is "
                                   f"not imported (never as opaque mechanics). Give --body {body.body_id}=mechanical to import "
                                   "it as opaque mechanics")
                continue
            if not _is_optic(candidate):
                role = "mechanical"
                auto_mechanical.append(body.body_id)
            elif body.body_id in materials.per_body or (materials.default is not None and (
                    candidate.kind in CURVED_KINDS or len(importable) == 1)):
                role = "auto"
            elif materials.default is not None:
                # A flat plate or polyhedron among other bodies may be glass or metal: the user says which.
                ambiguous.append(body.body_id)
                continue
            else:
                missing_material.append(body.body_id)
                continue
        row["role"] = role
        if role == "mechanical":
            mechanical.append(body)
            continue
        if role in TRANSMISSIVE + ("auto",) and materials.named(body.body_id) is None:
            missing_material.append(body.body_id)
            continue
        if role in TRANSMISSIVE + ("auto",) and body.body_id not in materials.per_body:
            default_takers.append(body.body_id)
        elements.append((body, role))
    if ambiguous:
        listed = ", ".join(ambiguous)
        raise wc.WorkflowError(
            "ROLE_REQUIRED", f"bodies {listed} are flat plates or polyhedra that could be glass (a window, a prism) or metal; "
            "a --material without a body is not applied to them. Say which: --body B3=window (or prism) with --material "
            "B3=NAME, or --body B3=mechanical", bodies=ambiguous)
    if missing_material:
        listed = ", ".join(missing_material)
        raise wc.WorkflowError(
            "MATERIAL_REQUIRED", f"bodies {listed} are optics (their faces make an optical element) and no material is named for "
            "them; the CAD file's material is never used. Name the glass (--material N-BK7, or --material B2=N-BK7), or import "
            "them as mirrors (--body B2=mirror) or as opaque mechanics (--body B2=mechanical)", bodies=missing_material)
    if materials.default is not None and not default_takers:
        raise wc.WorkflowError(
            "BINDING_UNUSED", f"--material {materials.default} (without a body) applies to no body: no body is a transmissive "
            "optic (" + "; ".join(f"{b}: {_outcome(rows[b])}" for b in sorted(rows, key=_order)) + "). "
            "Nothing was written. Drop the --material, or give the optic's role (--body Bk=lens|window|prism)",
            option="--material", value=materials.default)
    warnings: list[dict[str, Any]] = []
    if materials.default is not None and auto_mechanical:
        warnings.append({
            "code": "MATERIAL_NOT_APPLIED", "bodies": auto_mechanical,
            "message": f"bodies {', '.join(auto_mechanical)} are not recognized as optics, so --material {materials.default} "
                       "(without a body) is not applied to them and they are imported as opaque mechanics; give an optic its "
                       "role (--body Bk=lens|window|prism) to have it refused, never made opaque, when its geometry is not "
                       "recognized"})

    built = _build_optics(elements, geometry, materials, reflect, args, prefix, rows)
    mech = _build_mechanics(mechanical, doc, args, prefix, rows)

    parts = [e for e in built if e is not None]
    if not parts and not mech:
        reasons = sorted({str(r["code"]) for r in rows.values() if r.get("code")})
        raise wc.WorkflowError("NOTHING_IMPORTED", f"no body of {args.file.name} could be imported ({', '.join(reasons) or 'no bodies'})",
                               bodies=[{k: r.get(k) for k in ("body_id", "code", "message")} for r in rows.values()])
    project, extras = _project(parts, mech, materials, pose, bench, args, prefix)
    past_rim = {e["instance_id"]: w["message"] for e in parts for w in e["element"].warnings if w.get("code") == "EDGE_PAST_RIM"}
    checked = _check(project, bench is not None or extras.get("probe") is not None, {p.instance_id for p in mech},
                     past_rim, args.into.parent if bench is not None else None)
    final = checked.pop("project", project)
    incomplete = any(not r.get("imported", True) and r.get("code") != "IGNORED" for r in rows.values())
    status = "INCOMPLETE" if incomplete else "IMPORTED"
    report = {"schema": REPORT_SCHEMA, "schema_version": REPORT_VERSION, "command": "import", "status": status,
              **_document_facts(doc), "pose": {"position_mm": pose[0], "quaternion_wxyz": pose[1]},
              "into": None if args.into is None else str(args.into.resolve()),
              "bodies": [rows[b.body_id] for b in doc.bodies],
              "elements": [e["report"] for e in parts], "mechanics": [p.report for p in mech],
              "materials": [{"material_id": k, "source": materials.sources.get(k)} for k in sorted(materials.used)],
              "probe": extras.get("probe"), "compute_budget": final.get("compute_budget"), "check": checked,
              "project": str(args.out.resolve()), "warnings": doc.warnings + warnings + extras.get("warnings", [])}
    if bench is not None:
        pattern_files.carry(final, args.into.parent, args.out.parent, overwrite=args.overwrite)
    _write_together([(args.out, _project_text(final)), (report_path, wc.json_text(report))], args.overwrite)
    summary: dict[str, Any] = {
        "status": status, "project": str(args.out.resolve()), "report": str(report_path.resolve()), "format": doc.format,
        "file_unit": doc.file_unit, "unit_assumed": doc.unit_assumed,
        "elements": wc.bounded([{k: e["report"][k] for k in ("instance_id", "kind", "bodies", "accuracy")} for e in parts], LIST_LIMIT),
        "mechanics": wc.bounded([{k: p.report[k] for k in ("instance_id", "bodies", "triangles", "patches", "max_chord_deviation_mm")}
                                 for p in mech], LIST_LIMIT),
        "not_imported": wc.bounded([{k: r.get(k) for k in ("body_id", "code")} for r in rows.values()
                                    if not r.get("imported", True) and r.get("code") != "IGNORED"], LIST_LIMIT),
        "probe": None if extras.get("probe") is None else {k: extras["probe"][k] for k in ("source_id", "observation_id")},
        "engine_check": checked.get("level"), "project_hash": checked.get("project_hash"),
        "warnings": sorted({str(w.get("code")) for w in warnings + [w for e in parts for w in e["report"].get("warnings") or []]
                            + [i for i in checked.get("issues") or [] if i.get("severity") == "WARNING"]}),
        "next_command": ["os-optics", "project", "run", str(args.out.resolve()), "--out-dir", "RUN"]
        if checked.get("level") == "FULL" else ["os-optics-kit", "cad", "import", str(args.file), "--into", "BENCH.json", "--out",
                                                "NEW.json"],
    }
    return summary


def _outcome(row: dict[str, Any]) -> str:
    """A body's role, or its refusal code when it is not imported."""

    return str(row.get("code") if row.get("imported") is False else row.get("role") or row.get("code"))


def _stated_optic(body_id: str, materials: Materials, reflect: dict[str, str], importable: int) -> str | None:
    """The option that states ``body_id`` (role ``auto``) is an optic, or ``None``."""

    if body_id in materials.per_body:
        return f"--material {body_id}={materials.per_body[body_id]}"
    if body_id in reflect:
        return f"--reflect {body_id}={reflect[body_id]}"
    if materials.default is not None and importable == 1:
        return f"--material {materials.default} (the file's only body)"
    return None


def _check_unused(doc: m.CadDocument, roles: dict[str, str], materials: Materials, reflect: dict[str, str]) -> None:
    """``BINDING_UNUSED`` for a body's material or mirrored face its role never uses (nothing is written): a material
    on a mirror, mechanical or ignored body; a mirrored face on a mechanical or ignored body. Bindings on bodies whose
    use depends on their geometry are checked where it is built (an optic that cannot honour them is not imported)."""

    unused: list[str] = []
    for body in doc.bodies:
        role = roles[body.body_id]
        if body.body_id in materials.per_body and role in ("mirror", "mechanical", "ignore"):
            what = "a front-surface mirror has no glass" if role == "mirror" else f"its role is {role}"
            unused.append(f"--material {body.body_id}={materials.per_body[body.body_id]} ({what})")
        if body.body_id in reflect and role in ("mechanical", "ignore"):
            unused.append(f"--reflect {body.body_id}={reflect[body.body_id]} (its role is {role})")
    if unused:
        raise wc.WorkflowError("BINDING_UNUSED", f"{'; '.join(unused)}: the binding would be dropped. Nothing was written. "
                               "Remove it, or give the body the role that uses it", bindings=unused)


def _read_bench(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise (wc.denied_read(exc) if isinstance(exc, OSError) else None) or \
            wc.WorkflowError("PROJECT_UNREADABLE", f"{path}: {exc}") from None
    if not isinstance(data, dict) or data.get("schema") != "opensci.project":
        raise wc.WorkflowError("PROJECT_INVALID", f"{path} is not a native Project (schema opensci.project)")
    return data


def _build_optics(elements: list[tuple[m.Body, str]], geometry: Any, materials: Materials, reflect: dict[str, str], args: Any,
                  prefix: str, rows: dict[str, dict[str, Any]]) -> list[dict[str, Any] | None]:
    """One element per mirror and per cemented group of transmissive bodies (a lone body is its own group). A body whose
    faces do not make the optic is marked not imported (its code in ``rows``); refusals the user must answer (a
    material, a mirror face) are raised."""

    from . import optics

    transmissive = [b for b, role in elements if role != "mirror"]
    role_of = {b.body_id: role for b, role in elements}
    groups = optics.group_cemented(transmissive, geometry, axis_direction=args.axis_direction) if transmissive else []
    ordered: list[tuple[list[m.Body], str]] = [(list(g), "lens" if len(g) > 1 else role_of[g[0].body_id]) for g in groups]
    ordered += [([b], role) for b, role in elements if role == "mirror"]
    ordered.sort(key=lambda item: _order(item[0][0].body_id))
    out: list[dict[str, Any] | None] = []
    for bodies, role in ordered:
        instance_id = f"{prefix}_{'_'.join(b.body_id for b in bodies)}"
        model_id = _model_id(prefix, bodies)
        faces = [f"--reflect {b.body_id}={reflect[b.body_id]}" for b in bodies if b.body_id in reflect]
        if len(bodies) > 1 and faces:  # never dropped because the body is not the group's first
            for b in bodies:
                rows[b.body_id].update(imported=False, code="OPTIC_NOT_RECOGNIZED",
                                       message=f"{', '.join(faces)}: a mirrored face inside the cemented group "
                                               f"{', '.join(x.body_id for x in bodies)} is not modelled")
            out.append(None)
            continue
        try:
            mats: dict[str, str] = {}
            band = OPEN_BAND_NM
            if role != "mirror":
                mats = {b.body_id: materials.material(b.body_id) or "" for b in bodies}
                band = materials.band(list(mats.values()))
            mesh = _prism_mesh(bodies, role, geometry, args)
            element = optics.build_element(bodies, role=role, materials=mats, model_id=model_id, geometry=geometry,
                                           band_nm=band, axis_direction=args.axis_direction,
                                           reflect_face=reflect.get(bodies[0].body_id), fit_aspheres=args.fit_aspheres,
                                           mesh=mesh, catalog_media=materials.catalog_ids())
        except wc.WorkflowError as exc:
            if exc.code not in ("OPTIC_NOT_RECOGNIZED", "OPTIC_NOT_ANALYTIC"):
                raise
            for b in bodies:
                rows[b.body_id].update(imported=False, code=exc.code, message=str(exc))
            out.append(None)
            continue
        stated = [f"{b.body_id}={role_of[b.body_id]}" for b in bodies if role_of[b.body_id] in ("window", "prism")]
        if len(bodies) > 1 and stated:  # a cemented group is a lens whatever role its members were given
            element.warnings.append({"code": "ROLE_KIND_MISMATCH", "message": f"--body {', '.join(stated)}: the bodies are "
                                     f"cemented into one lens ({', '.join(b.body_id for b in bodies)}); it is modelled as its "
                                     "geometry"})
        report = element.as_dict()
        report.update(instance_id=instance_id, materials=mats or None,
                      apertures="the whole face of each optical surface: a CAD solid states no clear aperture")
        for b in bodies:
            rows[b.body_id].update(imported=True, element=instance_id)
        out.append({"instance_id": instance_id, "element": element, "report": report, "role": role})
    return out


def _prism_mesh(bodies: list[m.Body], role: str, geometry: Any, args: Any) -> m.Mesh | None:
    """The backend's tessellation of a polyhedral body (exact: its faces are planes), so a non-convex prism is
    triangulated too; ``None`` for other elements."""

    from . import optics

    if role == "mirror" or len(bodies) != 1 or geometry is None:
        return None
    candidate = optics.recognize(bodies[0], geometry, axis_direction=args.axis_direction)
    if not isinstance(candidate, optics.Candidate) or candidate.kind != "PRISM":
        return None
    from . import occ

    return occ.tessellate([bodies[0]], deflection_mm=mechanics.DEFAULT_DEFLECTION_MM,
                          angular_rad=mechanics.ANGULAR_DEFLECTION_RAD, fuse=False).mesh


def _model_id(prefix: str, bodies: list[m.Body]) -> str:
    text = f"{prefix}-{'-'.join(b.body_id for b in bodies)}"
    return text[:64]


def _build_mechanics(bodies: list[m.Body], doc: m.CadDocument, args: Any, prefix: str,
                     rows: dict[str, dict[str, Any]]) -> list[Any]:
    if not bodies:
        return []
    options = mechanics.Options(prefix=prefix, source_name=Path(doc.source).name, source_format=doc.format,
                                deflection_mm=args.deflection, chord_deviation_mm=args.chord_deviation,
                                facets_exact=args.facets == "exact")
    result = mechanics.build(bodies, options)
    for part in result.parts:
        for body_id in part.bodies:
            rows[body_id].update(imported=True, element=part.instance_id)
    for body_id, (code, message) in result.refused.items():
        rows[body_id].update(imported=False, code=code, message=message)
    return result.parts


# ---------------------------------------------------------------------------------------------------- the Project

def _component(instance_id: str, model_id: str, role: str, description: str, pose: dict[str, Any]) -> dict[str, Any]:
    return {"instance_id": instance_id, "optical_role": role,
            "custom_part": {"custom_part_key": instance_id, "description": description[:1000]},
            "optical_model_id": model_id, "nominal_pose": pose, "selected_parameters": [], "retained_dofs": []}


ROLE_OF_KIND = {"LENS": "lens", "CYLINDRICAL_LENS": "lens", "AXICON": "lens", "CEMENTED": "lens", "WINDOW": "window",
                "MIRROR": "mirror", "PRISM": "prism"}


def _project(parts: list[dict[str, Any]], mech: list[Any], materials: Materials, pose: tuple[list[float], list[float]],
             bench: dict[str, Any] | None, args: Any, prefix: str) -> tuple[dict[str, Any], dict[str, Any]]:
    models: list[dict[str, Any]] = []
    components: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for part in parts:
        element = part["element"]
        placed = compose(pose, element.pose_in_cad)
        part["pose"] = placed
        part["report"]["pose"] = placed
        models.append(element.optical_model)
        components.append(_component(part["instance_id"], element.optical_model["model_id"], ROLE_OF_KIND.get(element.kind, "lens"),
                                     _description(element, args.file.name), placed))
    model_materials = [materials.used[k] for k in sorted(materials.used)]
    patches_needed = 0
    for part in mech:
        placed = compose(pose, {"position_mm": [0.0, 0.0, 0.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]})
        part.report["pose"] = placed
        models.append(part.model)
        components.append(_component(part.instance_id, part.model["model_id"], "other_optical",
                                     f"Opaque mechanics imported from {args.file.name} ({', '.join(part.bodies)}): every face "
                                     "absorbs.", placed))
        patches_needed = max(patches_needed, part.patches)
    if mech:
        model_materials.append(mechanics.opaque_material())
    extras: dict[str, Any] = {"warnings": warnings}
    if bench is None:
        project: dict[str, Any] = {"schema": "opensci.project", "project_schema_version": "2.0", "design_intent": "OPTICAL_SYSTEM",
                                   "components": components, "observations": [], "targets": [], "optical_models": models}
        if model_materials:  # a Project of mirrors declares no material (the contract takes none, not an empty list)
            project["model_materials"] = model_materials
        if patches_needed > ENGINE_DEFAULT_PATCHES:
            project["compute_budget"] = {"max_mesh_patches": patches_needed}
        if not args.no_probe:
            extras["probe"] = _add_probe(project, parts, materials, args, prefix)
            if extras["probe"] is None and args.wavelength_nm is not None:
                raise wc.WorkflowError(
                    "BINDING_UNUSED", f"--wavelength-nm {args.wavelength_nm:g} sets the probe beam's wavelength, and no probe "
                    "is added: no transmissive coaxial element was imported. Nothing was written. Drop --wavelength-nm",
                    option="--wavelength-nm", value=args.wavelength_nm)
        return project, extras
    ops: list[dict[str, Any]] = []
    for model in models:
        used = _materials_of(model, model_materials)
        op: dict[str, Any] = {"op": "add_optical_model", "optical_model": model}
        if used:
            op["model_materials"] = used
        ops.append(op)
    ops += [{"op": "add_component", "component": c} for c in components]
    budget = dict(bench.get("compute_budget") or {})
    if patches_needed > max(int(budget.get("max_mesh_patches", ENGINE_DEFAULT_PATCHES)), ENGINE_DEFAULT_PATCHES):
        budget["max_mesh_patches"] = patches_needed
        ops.append({"op": "set_compute_budget", "compute_budget": budget})
    return _update(bench, ops), extras


def _materials_of(model: dict[str, Any], documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    body = model["model"]
    ids = set(body.get("media", [])) | ({body["medium"]} if "medium" in body else set())
    return [d for d in documents if d["material_id"] in ids]


def _update(document: dict[str, Any], ops: list[dict[str, Any]]) -> dict[str, Any]:
    from os_optics.local.project_ops import ProjectOpError, ProjectUpdateError, update_project

    try:
        update = update_project(document, ops)
    except (ProjectOpError, ProjectUpdateError) as exc:
        details = exc.as_dict() if hasattr(exc, "as_dict") else {"message": str(exc)}
        code = str(details.get("code", "PROJECT_OP_INVALID"))
        raise wc.WorkflowError(code if code.isupper() else "PROJECT_OP_INVALID", f"the parts could not be added to --into: {exc}",
                               engine=details) from None
    project = update.project
    return project.payload() if hasattr(project, "payload") else project


def _description(element: Any, file_name: str) -> str:
    accuracy = element.accuracy
    deviation = accuracy.get("max_deviation_mm")
    how = {"ANALYTIC": "exact analytic faces", "RECOGNIZED": f"faces recognized as analytic within {deviation:.3g} mm",
           "FITTED": f"an even asphere fitted within {deviation:.3g} mm", "FACETED_EXACT": "its exact planar faces"}
    return (f"{element.optical_model.get('display_name', element.kind)} imported from {file_name} ({', '.join(element.bodies)}): "
            f"{how.get(accuracy.get('basis'), accuracy.get('basis'))}; apertures are the whole faces.")


def _surfaces(element: Any) -> list[dict[str, Any]]:
    return list(element.optical_model["model"].get("surfaces", []))


def _clear_semi_aperture(element: Any) -> float:
    values = []
    for surface in _surfaces(element):
        if "clear_radius_mm" in surface:
            values.append(float(surface["clear_radius_mm"]))
        elif "clear_half_widths_mm" in surface:
            values.append(min(float(v) for v in surface["clear_half_widths_mm"]))
    return min(values) if values else 1.0


def _last_vertex_z(element: Any) -> float:
    return max((float(s["vertex_z_mm"]) for s in _surfaces(element)), default=0.0)


def _outline_reach(element: Any) -> float:
    model = element.optical_model["model"]
    if "edge_radius_mm" in model:
        return float(model["edge_radius_mm"])
    if "edge_half_widths_mm" in model:
        return max(float(v) for v in model["edge_half_widths_mm"])
    return 10.0


def _paraxial_axis(element: Any) -> str | None:
    """The meridian with power: a cylindrical lens (straight along local X) focuses in Y."""

    return "Y" if any(s.get("cylinder_axis") == "X" for s in _surfaces(element)) else None


def _add_probe(project: dict[str, Any], parts: list[dict[str, Any]], materials: Materials, args: Any, prefix: str) -> dict[str, Any] | None:
    """A collimated Gaussian probe along the first transmissive coaxial element's axis and a plane at its paraxial focus
    (or beyond it), so the Project runs as written; ``None`` when there is no such element."""

    target = next((p for p in parts if p["element"].optical_model["model"].get("model_kind") == "SURFACE_SEQUENCE"
                   and p["element"].kind != "MIRROR"), None)
    if target is None:
        return None
    element = target["element"]
    model = element.optical_model["model"]
    band = materials.band(list(model.get("media", [])))
    wavelength = args.wavelength_nm or PROBE_WAVELENGTH_NM
    if not band[0] <= wavelength <= band[1]:
        if args.wavelength_nm:
            raise wc.WorkflowError("WAVELENGTH_OUTSIDE_BAND", f"--wavelength-nm {wavelength:g} lies outside the materials' band "
                                   f"{band[0]:g}-{band[1]:g} nm")
        wavelength = round((band[0] + band[1]) / 2.0, 3)
    clear = _clear_semi_aperture(element)
    waist = min(PROBE_MAX_WAIST_MM, PROBE_WAIST_SHARE * clear)
    pose = target["pose"]
    last_z = _last_vertex_z(element)
    source_id, observation_id = f"{prefix}_PROBE", f"{prefix}_FOCUS"
    source_pose = _along(pose, -PROBE_LEAD_MM)
    project["components"].insert(0, {
        "instance_id": source_id, "optical_role": "source",
        "custom_part": {"custom_part_key": source_id, "description": "Collimated probe beam added by the CAD import to check the "
                        "imported optic (not part of the CAD file)."},
        "nominal_pose": source_pose, "selected_parameters": [], "retained_dofs": [],
        "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": wavelength, "power_w": PROBE_POWER_W, "waist_radius_mm": waist,
                         "waist_position_mm": 0.0, "m2": 1.0, "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}})
    focus_z, basis = _focus_z(project, target["instance_id"], wavelength, element, last_z)
    reach = _outline_reach(element)
    project["observations"].append({"observation_id": observation_id, "pose": _along(pose, focus_z),
                                    "aperture": {"shape": "circle", "radius_mm": _clean(max(4.0 * reach, 10.0), 6)},
                                    "absorbing": False, "medium": "air"})
    probe = {"source_id": source_id, "observation_id": observation_id, "wavelength_nm": wavelength, "waist_radius_mm": waist,
             "plane_z_mm": focus_z, "plane_basis": basis, "element": target["instance_id"]}
    if element.kind == "AXICON":
        probe["notes"] = ["the Engine does not model a Gaussian beam behind a cone (GAUSSIAN_UNDEFINED_AFTER_AXICON): a run of "
                          "this probe is OUT_OF_MODEL_SCOPE by design, while its rays and powers are still traced; an axicon "
                          "has no paraxial focus, so the plane is at the fallback distance"]
    return probe


def _along(pose: dict[str, Any], z: float) -> dict[str, Any]:
    q = pose["quaternion_wxyz"]
    shifted = g3.add(pose["position_mm"], g3.rotate(q, (0.0, 0.0, z)))
    return {"position_mm": [_clean(c) for c in shifted], "quaternion_wxyz": list(q)}


def _focus_z(project: dict[str, Any], instance_id: str, wavelength: float, element: Any, last_z: float) -> tuple[float, str]:
    """The element-frame z of the plane: the paraxial rear focal point when the Engine gives one beyond the element, else
    ``PROBE_PLANE_FALLBACK_MM`` beyond its last vertex."""

    from os_optics.local import json_api

    request: dict[str, Any] = {"components": [instance_id], "wavelength_nm": wavelength}
    axis = _paraxial_axis(element)
    if axis is not None:
        request["axis"] = axis
    try:
        answer = json_api.paraxial_analysis(project, request)
    except Exception:  # the paraxial model refuses some elements (axicons): fall back
        answer = {"ok": False}
    if answer.get("ok"):
        system = answer.get("system") or {}
        bfl = system.get("bfl_mm")
        if isinstance(bfl, (int, float)) and math.isfinite(bfl) and bfl > 0.0:
            return _clean(last_z + bfl, 6), f"paraxial back focus {bfl:.6g} mm beyond the last vertex"
    return _clean(last_z + PROBE_PLANE_FALLBACK_MM, 6), f"{PROBE_PLANE_FALLBACK_MM:g} mm beyond the last vertex (no paraxial focus)"


# ---------------------------------------------------------------------------------------------------- checks

def _check(project: dict[str, Any], runnable: bool, mechanical_ids: set[str],
           past_rim: dict[str, str] | None = None, pattern_dir: Path | None = None) -> dict[str, Any]:
    """The Engine's check of the Project: ``FULL`` (contract, lowering and optical solids) when it has a source, else
    ``CONTRACT`` (the contract, and the optical solids of the parts checked with a placeholder source that is not written).
    Refusals are raised (nothing is written); ``past_rim``: per optic instance, why its model reaches past the CAD glass's
    rim (``EDGE_PAST_RIM``), stated with an overlap it is part of. ``pattern_dir``: the folder of the bench's modulator
    pattern files."""

    def _refuse(problems: list[dict[str, Any]], mechanical_ids: set[str]) -> NoReturn:
        _refuse_project(problems, mechanical_ids, past_rim or {})

    from os_optics.local import LocalRunError, json_api, load_project

    if runnable:
        answer = wc.check(project, pattern_dir)
        if not answer.get("ok"):
            _refuse((answer.get("error") or {}).get("problems", []), mechanical_ids)
        solids = answer.get("optical_solids") or {}
        return {"level": "FULL", "project_hash": answer.get("project_hash"), "engine_input_hash": answer.get("engine_input_hash"),
                "optical_solids": solids.get("status"), "issues": _issues(solids),
                "warnings": [w.get("code") if isinstance(w, dict) else w for w in answer.get("warnings", [])][:LIST_LIMIT],
                "project": answer.get("project", project)}
    try:
        parsed = load_project(project)
    except LocalRunError as exc:
        _refuse([{"code": getattr(p.code, "value", str(p.code)), "message": p.message} for p in exc.problems], mechanical_ids)
    placeholder = copy.deepcopy(project)
    placeholder["components"].append(_placeholder_source())
    solids = json_api.inspect_optical_solids(placeholder)
    if not solids.get("ok"):
        _refuse((solids.get("error") or {}).get("problems", []), mechanical_ids)
    if solids.get("status") != "VALID":
        _refuse([i for i in solids.get("issues", []) if i.get("severity") == "ERROR"] or solids.get("issues", []), mechanical_ids)
    return {"level": "CONTRACT", "project_hash": parsed.content_hash(), "optical_solids": solids.get("status"),
            "issues": _issues(solids),
            "note": "no source: the contract and the parts' optical solids are checked; the run checks apply once the parts are "
                    "in a Project with a source (--into)",
            "project": parsed.payload()}


def _placeholder_source() -> dict[str, Any]:
    return {"instance_id": "CAD_CHECK_PLACEHOLDER_SOURCE", "optical_role": "source",
            "custom_part": {"custom_part_key": "CAD_CHECK_PLACEHOLDER_SOURCE", "description": "not written"},
            "nominal_pose": {"position_mm": [0.0, 0.0, -1.0e6], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]},
            "selected_parameters": [], "retained_dofs": [],
            "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": PROBE_WAVELENGTH_NM, "power_w": PROBE_POWER_W,
                             "waist_radius_mm": 0.1, "waist_position_mm": 0.0, "m2": 1.0,
                             "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}}


def _issues(solids: dict[str, Any]) -> list[dict[str, Any]]:
    return [{k: i.get(k) for k in ("code", "severity", "message") if i.get(k) is not None} for i in solids.get("issues", [])][:LIST_LIMIT]


def facet_bodies_checked() -> bool:
    """Whether the installed Engine checks a facet solid as its facets (a lens may sit in a mount), not as their box."""

    import os_optics.optical_solids as solids

    return hasattr(solids, "WITHIN_CHORD_DEVIATION")


def _refuse_project(problems: list[dict[str, Any]], mechanical_ids: set[str], past_rim: dict[str, str]) -> NoReturn:
    text = "; ".join(str(p.get("message")) for p in problems[:4])
    overlap = [p for p in problems if p.get("code") == "OPTICAL_BODIES_OVERLAP"
               and {(p.get("details") or p).get("instance_id"), (p.get("details") or p).get("other_instance_id")} & mechanical_ids]
    modelled = sorted({i for p in overlap for i in ((p.get("details") or p).get("instance_id"),
                                                    (p.get("details") or p).get("other_instance_id")) if i in past_rim})
    if modelled and facet_bodies_checked():
        raise wc.WorkflowError(
            "PROJECT_REJECTED", f"the Engine refuses the Project; nothing was written: {text}. This overlap may be the model's "
            f"and not the CAD parts': {'; '.join(f'{i}: {past_rim[i]}' for i in modelled)}. Import the optic without the part "
            "seated on that rim (--body B=ignore) and place it apart, or give the optic its vendor prescription "
            "(os-optics-kit import-prescription)", problems=problems, model_past_rim=modelled)
    if overlap and mechanical_ids and not facet_bodies_checked():
        raise wc.WorkflowError(
            "ENGINE_FACET_BODIES_REQUIRED", "the installed os-optics checks a mechanical part as the box around its facets, so "
            f"an optic inside it (a lens in its mount) overlaps that box: {text}. An os-optics with facet bodies checks the "
            "facets themselves (os-optics#92); with this one, import the optic and its mount separately (--body B=ignore) "
            "and place them apart, or import the optic alone", problems=problems)
    raise wc.WorkflowError("PROJECT_REJECTED", f"the Engine refuses the Project; nothing was written: {text}", problems=problems)


def _project_text(document: dict[str, Any]) -> str:
    return wc.json_text(document)
