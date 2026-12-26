"""STEP and IGES through Open CASCADE (the ``OCP`` package, ``cadquery-ocp-novtk``).

``load`` reads a file into a ``model.CadDocument``: the assembly tree with each leaf's accumulated placement, names
from the file's products and labels, the file's length unit converted exactly to millimetres, one body per solid,
closed shells made solids, free faces and open shells sewn, and each face's analytic surface (stored by the file, or
recognized under a free-form surface within a stated deviation). ``OccGeometry`` answers the optical recognizer's
line queries on those bodies and ``tessellate`` turns bodies into one closed, welded, outward triangle mesh with a
measured deviation from the B-Rep faces.

``OCP`` is imported inside the functions only; ``available()`` says whether it can be.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import itertools
import math
from pathlib import Path
import platform
import sys
from typing import Any, Iterator, Sequence

from .. import workflow_common as wc
from . import model

STEP_SUFFIXES = (".step", ".stp")
IGES_SUFFIXES = (".iges", ".igs")
#: the units a caller may state for a file's lengths (``load(unit=...)``), in millimetres
UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "um": 0.001}
#: where ``cadquery-ocp-novtk`` has wheels
SUPPORTED_PLATFORMS = ("CPython 3.11 to 3.14 on Linux x86_64 or aarch64 (glibc 2.28 or later), macOS arm64 or x86_64, "
                       "Windows AMD64")
#: free-form faces are tested against planes, spheres, cylinders and cones at these tolerances, tightest first (mm)
RECOGNITION_TOLERANCES_MM = (1e-7, 1e-6, 1e-5, 1e-4)
#: largest distance between a face's sampled boundary and its edges (mm)
BOUNDARY_DEFLECTION_MM = 1e-4
#: sewing tolerances, in multiples of the file's precision, tried in order until no free edge is left
SEWING_STEPS = (1.0, 10.0, 100.0, 1000.0)
#: least sewing tolerance (mm), for files that state a finer precision than their edges hold
SEWING_FLOOR_MM = 1e-6
#: the fuzzy value of the Boolean fusion of touching bodies (mm)
FUZZY_MM = 1e-5
#: mesh vertices closer than this are one vertex (mm)
WELD_MM = 1e-6
#: A Boolean fusion that completes with a valid B-Rep can still be wrong (an inside-out fragment, a body or a prong of
#: one left out, material where no body is). ``_union_problem`` checks it against its bodies: each solid's volume is
#: positive; the total lies between the largest body's volume and the bodies' sum, within this share of the sum; and
#: points just inside and just outside each body are classified against the union.
UNION_VOLUME_TOLERANCE = 1e-3
#: the probes of a body: one point inside and one outside each of up to this many of its faces (every k-th face when it
#: has more) ...
UNION_PROBE_FACES = 256
#: ... at this share of the body's box diagonal from the face (not less than ``UNION_PROBE_FLOOR_MM``; a point that the
#: body does not classify as inside or outside is tried at a hundredth of that, then left out) ...
UNION_PROBE_DEPTH = 1e-3
UNION_PROBE_FLOOR_MM = 10 * FUZZY_MM
#: ... and the points of an n x n x n lattice over its box that lie inside it
UNION_PROBE_LATTICE = 4

_IGES_UNITS = {1: ("in", 25.4), 2: ("mm", 1.0), 4: ("ft", 304.8), 5: ("mi", 1609344.0), 6: ("m", 1000.0),
               7: ("km", 1e6), 8: ("mil", 0.0254), 9: ("um", 0.001), 10: ("cm", 10.0), 11: ("uin", 2.54e-5)}
_SI_PREFIXES = {"Exa": 18, "Peta": 15, "Tera": 12, "Giga": 9, "Mega": 6, "Kilo": 3, "Hecto": 2, "Deca": 1, "Deci": -1,
                "Centi": -2, "Milli": -3, "Micro": -6, "Nano": -9, "Pico": -12, "Femto": -15, "Atto": -18}
_UNIT_NAMES = {1.0: "mm", 10.0: "cm", 1000.0: "m", 0.001: "um", 25.4: "in", 304.8: "ft", 1e6: "km", 1e-6: "nm",
               100.0: "dm", 0.0254: "mil"}


def available() -> bool:
    """Whether the Open CASCADE backend can be imported here."""
    try:
        import OCP.TopoDS  # noqa: F401
    except (ImportError, OSError):
        return False
    return True


def require() -> None:
    """Refuse (``CAD_BACKEND_MISSING``) when the backend cannot be imported."""
    if not available():
        python = f"{platform.python_implementation()} {platform.python_version()}"
        here = f"{python} on {sys.platform} {platform.machine()}"
        raise wc.WorkflowError(
            "CAD_BACKEND_MISSING",
            f"reading STEP and IGES needs Open CASCADE (the cadquery-ocp-novtk package), which is not importable "
            f"here ({here}); it has wheels for {SUPPORTED_PLATFORMS}, where python -m pip install os-optics-kit "
            f"installs it; STL files need no backend",
            python=python, platform=sys.platform, machine=platform.machine(), supported=SUPPORTED_PLATFORMS)


# --------------------------------------------------------------------------------------------------
# Reading


def load(path: str | Path, *, unit: str | None = None) -> model.CadDocument:
    """Read a STEP (``.step``, ``.stp``) or IGES (``.iges``, ``.igs``) file.

    Lengths come out in millimetres: the file's own unit is converted exactly. ``unit`` (a key of ``UNITS``) states
    the unit the file's numbers are in instead, for files that state a wrong one (a ``UNIT_OVERRIDDEN`` warning
    names both)."""
    require()
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix not in STEP_SUFFIXES + IGES_SUFFIXES:
        raise wc.WorkflowError("CAD_FORMAT_UNSUPPORTED", f"{source.name}: the OCP backend reads "
                               f"{', '.join(STEP_SUFFIXES + IGES_SUFFIXES)} files", source=str(source))
    if unit is not None and unit not in UNITS:
        raise wc.WorkflowError("UNIT_UNKNOWN", f"unit {unit!r} is not one of {', '.join(UNITS)}", unit=unit)
    wc.refuse_unreadable(source, kind="file")  # a closed input is READ_DENIED, not a missing one
    if not source.is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"{source} is not a file", source=str(source))
    fmt = "STEP" if suffix in STEP_SUFFIXES else "IGES"
    with _quiet():
        doc, facts = _read(source, fmt)
        warnings = list(facts.warnings)
        scale = 1.0
        if unit is not None:
            scale = UNITS[unit] / facts.factor
            if facts.unit != unit:
                warnings.append({"code": "UNIT_OVERRIDDEN", "message": f"the file states {facts.unit or 'no unit'}; "
                                 f"its lengths are read as {unit} as asked", "file_unit": facts.unit, "unit": unit})
        pieces, ignored = _pieces(doc, scale)
        bodies = _bodies(pieces, facts.precision_mm * scale)
    if ignored:
        warnings.append({"code": "CAD_WIREFRAME_IGNORED", "message": f"{ignored} edges that bound no face (wireframe) "
                         "are not bodies and were not read", "edges": ignored})
    if not bodies:
        warnings.append({"code": "CAD_NO_BODIES", "message": f"{source.name} holds no solid, shell or face"})
    return model.CadDocument(source=str(source), format=fmt, file_unit=unit or facts.unit,
                             scale_to_mm=UNITS[unit] if unit else facts.factor,
                             unit_assumed=facts.unit is None and unit is None, header=facts.header, bodies=bodies,
                             warnings=warnings)


@contextmanager
def _quiet() -> Iterator[None]:
    """Keep Open CASCADE's messages (transfer statistics, written to the process's stdout) off the output."""
    from OCP.Message import Message

    messenger = Message.DefaultMessenger_s()
    printers = [messenger.Printers().Value(i) for i in range(1, messenger.Printers().Length() + 1)]
    for printer in printers:
        messenger.RemovePrinter(printer)
    try:
        yield
    finally:
        for printer in printers:
            messenger.AddPrinter(printer)


@dataclass
class _Facts:
    header: dict[str, str]
    unit: str | None  # short name; None: the file states none
    factor: float  # mm per file unit (1 when unstated: Open CASCADE then reads millimetres)
    precision_mm: float
    warnings: list[dict[str, Any]] = field(default_factory=list)


def _read(source: Path, fmt: str):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    doc = TDocStd_Document(TCollection_ExtendedString("XmlXCAF"))
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)  # metres per document unit: the shapes come out in mm
    if fmt == "STEP":
        from OCP.STEPCAFControl import STEPCAFControl_Reader

        reader = STEPCAFControl_Reader()
        reader.SetMatMode(True)
    else:
        from OCP.IGESCAFControl import IGESCAFControl_Reader

        reader = IGESCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(False)
    reader.SetLayerMode(False)
    status = reader.ReadFile(str(source))
    if status != IFSelect_RetDone:
        raise wc.WorkflowError("CAD_READ_FAILED", f"{source.name} is not a readable {fmt} file ({status.name})",
                               source=str(source), format=fmt)
    facts = _step_facts(reader.ChangeReader().StepModel()) if fmt == "STEP" else _iges_facts(reader.IGESModel())
    if not reader.Transfer(doc):
        raise wc.WorkflowError("CAD_READ_FAILED", f"{source.name}: Open CASCADE could not transfer the {fmt} "
                               "geometry", source=str(source), format=fmt)
    return doc, facts


def _text(value) -> str:
    """A handle to a TCollection string as text ('' for a null handle)."""
    return value.ToCString().strip() if value is not None else ""


def _step_facts(step) -> _Facts:
    from OCP.APIHeaderSection import APIHeaderSection_MakeHeader

    made = APIHeaderSection_MakeHeader(step)
    header = {"schema": _text(made.SchemaIdentifiersValue(1)) if made.NbSchemaIdentifiers() else "",
              "name": _text(made.Name()), "time_stamp": _text(made.TimeStamp()),
              "author": _text(made.AuthorValue(1)) if made.NbAuthor() else "",
              "organization": _text(made.OrganizationValue(1)) if made.NbOrganization() else "",
              "preprocessor": _text(made.PreprocessorVersion()), "originating_system": _text(made.OriginatingSystem()),
              "authorisation": _text(made.Authorisation())}
    units: list[tuple[str, float]] = []
    precisions: list[float] = []
    for index in range(1, step.NbEntities() + 1):
        entity = step.Value(index)
        if not hasattr(entity, "NbUnits"):
            continue
        for k in range(1, entity.NbUnits() + 1):
            length = _step_length(entity.UnitsValue(k))
            if length and length not in units:
                units.append(length)
        if hasattr(entity, "NbUncertainty"):
            for k in range(1, entity.NbUncertainty() + 1):
                uncertainty = entity.UncertaintyValue(k)
                length = _step_length(uncertainty.UnitComponent().NamedUnit())
                if length:
                    precisions.append(uncertainty.ValueComponent() * length[1])
    warnings: list[dict[str, Any]] = []
    if len(units) > 1:
        warnings.append({"code": "MIXED_UNITS", "message": "the file's parts state different length units; each is "
                         "converted to mm; the first is reported", "units": [name for name, _ in units]})
    name, factor = units[0] if units else (None, 1.0)
    if not units:
        warnings.append({"code": "UNIT_NOT_STATED", "message": "the file states no length unit; millimetres are "
                         "assumed"})
    return _Facts({k: v for k, v in header.items() if v}, name, factor, min(precisions) if precisions else 1e-7,
                  warnings)


def _step_length(unit) -> tuple[str, float] | None:
    """(short name, mm per unit) of a STEP length unit; ``None`` for other units."""
    kind = type(unit).__name__
    if "LengthUnit" not in kind:
        return None
    if hasattr(unit, "ConversionFactor"):
        measure = unit.ConversionFactor()
        base = _step_length(measure.UnitComponent().NamedUnit())
        factor = measure.ValueComponent() * (base[1] if base else 1.0)
        return _unit_name(factor, _text(unit.Name()).lower()), factor
    exponent = _SI_PREFIXES[unit.Prefix().name.removeprefix("StepBasic_sp")] if unit.HasPrefix() else 0
    factor = 1000.0 * 10.0 ** exponent
    return _unit_name(factor, "unknown"), factor


def _unit_name(factor: float, fallback: str) -> str:
    for value, name in _UNIT_NAMES.items():
        if math.isclose(factor, value, rel_tol=1e-9):
            return name
    return fallback


def _iges_facts(iges) -> _Facts:
    section = iges.GlobalSection()
    header = {"name": _text(section.FileName()), "sender": _text(section.SendName()),
              "author": _text(section.AuthorName()), "organization": _text(section.CompanyName()),
              "originating_system": _text(section.SystemId()), "preprocessor": _text(section.InterfaceVersion()),
              "date": _text(section.Date()), "iges_version": str(section.IGESVersion())}
    flag = section.UnitFlag()
    if flag in _IGES_UNITS:
        name, factor = _IGES_UNITS[flag]
    else:  # 3: the unit is named in the global section
        factor = section.UnitValue()
        name = _unit_name(factor, _text(section.UnitName()).lower())
    return _Facts({k: v for k, v in header.items() if v}, name, factor, section.Resolution() * factor)


@dataclass
class _Piece:
    """A solid, shell or face of a leaf of the assembly tree, placed in the CAD frame."""

    shape: Any
    name: str | None
    path: tuple[str, ...]
    notes: list[str]


def _pieces(doc, scale: float) -> tuple[list[_Piece], int]:
    """Every solid, shell outside solids and face outside shells of the document's leaves (accumulated placements
    applied, lengths times ``scale``), and the number of edges that bound no face."""
    from OCP.collections import Sequence_TDF_Label
    from OCP.TDF import TDF_Label
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    pieces: list[_Piece] = []
    wire_edges = 0

    def visit(label, location, path, instance_name):
        nonlocal wire_edges
        name = _label_name(label) or instance_name
        if XCAFDoc_ShapeTool.IsAssembly_s(label):
            components = Sequence_TDF_Label()
            XCAFDoc_ShapeTool.GetComponents_s(label, components, False)
            for i in range(1, components.Length() + 1):
                component = components.Value(i)
                referred = TDF_Label()
                XCAFDoc_ShapeTool.GetReferredShape_s(component, referred)
                placed = location.Multiplied(XCAFDoc_ShapeTool.GetLocation_s(component))
                visit(referred, placed, path + ((name or ""),), _label_name(component))
            return
        shape = XCAFDoc_ShapeTool.GetShape_s(label)
        path = path + ((name or ""),)
        notes = [f"file_material={material}"] if (material := _material(label)) else []
        named = _subshape_names(label)
        for kind, avoid in ((TopAbs_SOLID, None), (TopAbs_SHELL, TopAbs_SOLID), (TopAbs_FACE, TopAbs_SHELL)):
            for sub in _explore(shape, kind, avoid):
                piece = _scaled(sub.Moved(location), scale)
                pieces.append(_Piece(piece, _named(named, sub) or name, path, list(notes)))
        wire_edges += len(_explore(shape, TopAbs_EDGE, TopAbs_FACE))

    roots = Sequence_TDF_Label()
    tool.GetFreeShapes(roots)
    for i in range(1, roots.Length() + 1):
        visit(roots.Value(i), TopLoc_Location(), (), None)
    return pieces, wire_edges


def _explore(shape, kind, avoid=None) -> list:
    """The distinct sub-shapes of a kind (not inside an ``avoid`` kind), in exploration order."""
    from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as ShapeMap
    from OCP.TopExp import TopExp_Explorer

    seen = ShapeMap()
    found: list = []
    explorer = TopExp_Explorer(shape, kind, avoid) if avoid is not None else TopExp_Explorer(shape, kind)
    while explorer.More():
        current = explorer.Current()
        if seen.Add(current) > len(found):
            found.append(current)
        explorer.Next()
    return found


def _label_name(label) -> str | None:
    from OCP.TDataStd import TDataStd_Name

    attribute = TDataStd_Name()
    # (look before finding: FindAttribute crashes on some labels that lack the attribute)
    if label.IsAttribute(TDataStd_Name.GetID_s()) and label.FindAttribute(TDataStd_Name.GetID_s(), attribute):
        text = attribute.Get().ToExtString().strip()
        return text or None
    return None


def _material(label) -> str | None:
    """The STEP material name the file assigns to a part (a hint for the report only)."""
    from OCP.TDataStd import TDataStd_TreeNode
    from OCP.XCAFDoc import XCAFDoc, XCAFDoc_Material

    node = TDataStd_TreeNode()
    # (look before finding: FindAttribute crashes on labels that lack the attribute)
    if not label.IsAttribute(XCAFDoc.MaterialRefGUID_s()) or not label.FindAttribute(XCAFDoc.MaterialRefGUID_s(), node) \
            or not node.HasFather():
        return None
    material = XCAFDoc_Material()
    holder = node.Father().Label()
    if not holder.IsAttribute(XCAFDoc_Material.GetID_s()) or not holder.FindAttribute(XCAFDoc_Material.GetID_s(),
                                                                                       material):
        return None
    return _text(material.GetName()) or None


def _subshape_names(label) -> list[tuple[Any, str]]:
    """Names the file gives to sub-shapes of a part (STEP named solids and shells)."""
    from OCP.collections import Sequence_TDF_Label
    from OCP.XCAFDoc import XCAFDoc_ShapeTool

    labels = Sequence_TDF_Label()
    XCAFDoc_ShapeTool.GetSubShapes_s(label, labels)
    named = []
    for i in range(1, labels.Length() + 1):
        name = _label_name(labels.Value(i))
        if name:
            named.append((XCAFDoc_ShapeTool.GetShape_s(labels.Value(i)), name))
    return named


def _named(named, shape) -> str | None:
    for other, name in named:
        if other.IsSame(shape):
            return name
    return None


def _scaled(shape, scale: float):
    if scale == 1.0:
        return shape
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Pnt, gp_Trsf

    trsf = gp_Trsf()
    trsf.SetScale(gp_Pnt(0.0, 0.0, 0.0), scale)
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def _bodies(pieces: list[_Piece], precision_mm: float) -> list[model.Body]:
    """Solids as they are; closed shells made solids; open shells and free faces sewn together, then made solids when
    the sewing closes them."""
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID

    made: list[tuple[Any, str, _Piece]] = []
    loose: list[_Piece] = []
    for piece in pieces:
        kind = piece.shape.ShapeType()
        if kind == TopAbs_SOLID:
            made.append((piece.shape, "SOLID", piece))
        elif kind == TopAbs_SHELL and _free_edges(piece.shape) == 0:
            made.append((*_closed(piece.shape, piece.notes), piece))
        elif kind in (TopAbs_SHELL, TopAbs_FACE):
            loose.append(piece)
    if loose:
        made.extend(_sewn(loose, precision_mm))
    bodies = []
    for index, (shape, kind, piece) in enumerate(made, 1):
        if kind != "OPEN_SHELL":
            shape = _valid_solid(shape, piece.notes)
        bodies.append(_body(f"B{index}", shape, kind, piece))
    return bodies


def _free_edges(shape) -> int:
    """Edges of a shell that bound one face only (seams and degenerate edges excluded)."""
    from OCP.BRep import BRep_Tool
    from OCP.collections import IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher as EdgeFaces
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS

    faces = EdgeFaces()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, faces)
    free = 0
    for i in range(1, faces.Extent() + 1):
        edge = TopoDS.Edge(faces.FindKey(i))
        around = faces.FindFromIndex(i)
        if around.Extent() == 1 and not BRep_Tool.Degenerated_s(edge) \
                and not BRep_Tool.IsClosed_s(edge, TopoDS.Face(around.First())):
            free += 1
    return free


def _closed(shell, notes: list[str]) -> tuple[Any, str]:
    """A closed shell as a solid (``CLOSED_SHELL``) oriented so its volume is positive; one that encloses no volume (a
    sheet modelled as faces back to back) stays a shell (``OPEN_SHELL``)."""
    from OCP.ShapeFix import ShapeFix_Solid
    from OCP.TopoDS import TopoDS

    solid = ShapeFix_Solid().SolidFromShell(TopoDS.Shell(shell))
    low, high = _box(solid)
    if abs(_volume(solid)[0]) <= 1e-9 * math.dist(low, high) ** 3:
        notes.append("closed shell enclosing no volume (faces back to back): not a solid")
        return shell, "OPEN_SHELL"
    notes.append("closed shell made a solid")
    return solid, "CLOSED_SHELL"


def _sewn(loose: list[_Piece], precision_mm: float) -> list[tuple[Any, str, _Piece]]:
    """Sew open shells and free faces at the least tolerance of the ladder that leaves no free edge (else at the one
    that leaves fewest); each resulting closed shell becomes a solid."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID

    base = max(precision_mm, SEWING_FLOOR_MM)
    attempts = []
    for order, step in enumerate(SEWING_STEPS):
        sewing = BRepBuilderAPI_Sewing(base * step)
        for piece in loose:
            sewing.Add(piece.shape)
        sewing.Perform()
        attempts.append((sewing.NbFreeEdges(), order, sewing, base * step))
        if attempts[-1][0] == 0:
            break
    _, _, sewing, tolerance = min(attempts, key=lambda attempt: attempt[:2])
    result = sewing.SewedShape()
    faces_in = sum(len(_explore(piece.shape, TopAbs_FACE)) for piece in loose)
    made = []
    parts = _explore(result, TopAbs_SHELL, TopAbs_SOLID) + _explore(result, TopAbs_FACE, TopAbs_SHELL)
    for part in parts:
        origin = _origin(sewing, loose, part)
        notes = [f"sewn from {faces_in} faces at tolerance {tolerance:.3g} mm"]
        open_edges = _free_edges(part)
        if part.ShapeType() == TopAbs_SHELL and open_edges == 0:
            made.append((*_closed(part, notes), _Piece(part, origin.name, origin.path, notes)))
        else:
            notes.append(f"open: {open_edges} edges bound one face only")
            made.append((part, "OPEN_SHELL", _Piece(part, origin.name, origin.path, notes)))
    return made


def _origin(sewing, loose: list[_Piece], part) -> _Piece:
    """The name and path of a sewn shell: those of its input pieces when they agree, else none."""
    from OCP.TopAbs import TopAbs_FACE

    faces = _explore(part, TopAbs_FACE)
    names = set()
    paths = set()
    for piece in loose:
        for face in _explore(piece.shape, TopAbs_FACE):
            sewn = sewing.Modified(face) if sewing.IsModified(face) else face
            if any(sewn.IsSame(other) for other in faces):
                names.add(piece.name)
                paths.add(piece.path)
                break
    name = names.pop() if len(names) == 1 else None
    path = paths.pop() if len(paths) == 1 else ()
    return _Piece(part, name, path, [])


def _valid_solid(shape, notes: list[str]):
    """The solid, repaired by ShapeFix when Open CASCADE finds it invalid."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.ShapeFix import ShapeFix_Shape

    if not BRepCheck_Analyzer(shape).IsValid():
        fix = ShapeFix_Shape(shape)
        fix.Perform()
        fixed = fix.Shape()
        if BRepCheck_Analyzer(fixed).IsValid():
            notes.append("invalid B-Rep repaired by ShapeFix")
            shape = _first_solid(fixed) or shape
        else:
            notes.append("invalid B-Rep: ShapeFix could not repair it")
    return shape


def _first_solid(shape):
    from OCP.TopAbs import TopAbs_SOLID

    solids = _explore(shape, TopAbs_SOLID)
    return solids[0] if len(solids) == 1 else None


def _volume(shape) -> tuple[float, model.Vec3]:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass(), _xyz(props.CentreOfMass())


def _area(shape) -> tuple[float, model.Vec3]:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, props)
    return props.Mass(), _xyz(props.CentreOfMass())


def _box(shape) -> tuple[model.Vec3, model.Vec3]:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return _xyz(box.CornerMin()), _xyz(box.CornerMax())


def _xyz(point) -> model.Vec3:
    return (point.X(), point.Y(), point.Z())


def _body(body_id: str, shape, kind: str, piece: _Piece) -> model.Body:
    """The body's record; a solid that is inside out (negative volume) is turned outward."""
    from OCP.BRepLib import BRepLib

    BRepLib.BuildCurves3d_s(shape)
    if kind == "OPEN_SHELL":
        volume, centroid = 0.0, _area(shape)[1]
    else:
        volume, centroid = _volume(shape)
        if volume < 0:
            piece.notes.append("inside-out solid reversed")
            shape, volume = shape.Reversed(), -volume
    faces = _faces(shape)
    return model.Body(body_id=body_id, name=piece.name, path=piece.path, kind=kind, faces=faces, volume_mm3=volume,
                      area_mm2=sum(face.area_mm2 for face in faces), box=_box(shape), centroid=centroid,
                      notes=piece.notes, handle=shape)


# --------------------------------------------------------------------------------------------------
# Faces


def _face_map(shape):
    """The body's distinct faces (as oriented in the body); face ``F<k>`` is entry ``k``."""
    from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as ShapeMap
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp

    faces = ShapeMap()
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    return faces


def _faces(shape) -> tuple[model.Face, ...]:
    """The body's faces; normals point out of the solid (Open CASCADE orients a solid's faces outward; an open shell's
    faces keep their own side)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.collections import IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher as EdgeFaces
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_WIRE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS

    faces = _face_map(shape)
    edges = EdgeFaces()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edges)
    records = []
    for index in range(1, faces.Extent() + 1):
        face = TopoDS.Face(faces.FindKey(index))
        adaptor = BRepAdaptor_Surface(face)
        u, v = _inside_uv(face)
        point = _xyz(adaptor.Value(u, v))
        normal = _normal(face, adaptor, u, v)
        neighbours = set()
        for edge in _explore(face, TopAbs_EDGE):
            for other in edges.FindFromKey(edge):
                k = faces.FindIndex(other)
                if k and k != index:
                    neighbours.add(k)
        records.append(model.Face(
            face_id=f"F{index}", surface=_surface(face, adaptor, point), area_mm2=_area(face)[0], sample_point=point,
            sample_normal=normal, boundary=_boundary(face), loops=len(_explore(face, TopAbs_WIRE)),
            neighbours=tuple(f"F{k}" for k in sorted(neighbours))))
    return tuple(records)


_SOURCE_TYPES = {"Plane": "PLANE", "Cylinder": "CYLINDER", "Cone": "CONE", "Sphere": "SPHERE", "Torus": "TORUS",
                 "BezierSurface": "BEZIER", "BSplineSurface": "B_SPLINE", "SurfaceOfRevolution": "REVOLUTION",
                 "SurfaceOfExtrusion": "EXTRUSION", "OffsetSurface": "OFFSET"}


def _surface(face, adaptor, point: model.Vec3) -> model.Surface:
    """The analytic surface of a face: the file's own, or one recognized under a free-form surface (a torus whose
    major radius is within the recognition tolerance is the sphere about its centre: a sphere revolved about an axis
    a hair off its centre)."""
    source = _SOURCE_TYPES.get(adaptor.GetType().name.removeprefix("GeomAbs_"), "OTHER")
    if source == "TORUS" and adaptor.Torus().MajorRadius() <= RECOGNITION_TOLERANCES_MM[-1]:
        torus = adaptor.Torus()
        # every point of the torus is within its major radius of the sphere of its minor radius about its centre
        return model.Surface("sphere", "RECOGNIZED", source, origin=_xyz(torus.Location()), radius=torus.MinorRadius(),
                             deviation_mm=torus.MajorRadius())
    getter = {"PLANE": adaptor.Plane, "SPHERE": adaptor.Sphere, "CYLINDER": adaptor.Cylinder, "CONE": adaptor.Cone,
              "TORUS": adaptor.Torus}.get(source)
    if getter is not None:
        return _analytic(source.lower(), getter(), "ANALYTIC", source, point)
    from OCP.gp import gp_Cone, gp_Cylinder, gp_Pln, gp_Sphere
    from OCP.ShapeAnalysis import ShapeAnalysis_CanonicalRecognition

    recognition = ShapeAnalysis_CanonicalRecognition(face)
    for tolerance in RECOGNITION_TOLERANCES_MM:
        for kind, test, empty in (("plane", recognition.IsPlane, gp_Pln), ("sphere", recognition.IsSphere, gp_Sphere),
                                  ("cylinder", recognition.IsCylinder, gp_Cylinder),
                                  ("cone", recognition.IsCone, gp_Cone)):
            found = empty()
            try:
                matched = test(tolerance, found)
            except Exception:  # Open CASCADE raises on surfaces it cannot sample (its exceptions share no base)
                matched = False
            if matched:
                return _analytic(kind, found, "RECOGNIZED", source, point, max(recognition.GetGap(), 0.0))
    torus = _revolved_circle(adaptor, point) if source == "REVOLUTION" else None
    return torus or _converted(face, source, point) or model.Surface(kind="other", basis="NONE", source_type=source)


#: points per parameter direction at which a converted face's distance from its analytic surface is measured
_CONVERSION_SAMPLES = 33


def _converted(face, source: str, point: model.Vec3) -> model.Surface | None:
    """The analytic surface Open CASCADE converts a B-spline or Bezier face's surface to over the face's parameter
    range (its canonical recognition misses some faces, such as cylinders on cubic B-splines that run past the face),
    kept when the largest distance of the face's surface from it (Open CASCADE's and the one measured on a grid over
    that range: the whole parameter box, so the measure errs large, never small) is within
    ``RECOGNITION_TOLERANCES_MM``; the first of plane, sphere, cylinder, cone at the tightest tolerance that holds.
    ``None`` for other surfaces, or when no kind is within."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere
    from OCP.GeomConvert import GeomConvert_ConvType, GeomConvert_SurfToAnaSurf

    surface = BRep_Tool.Surface_s(face)
    while type(surface).__name__ == "Geom_RectangularTrimmedSurface":  # (the conversion crashes on a trimmed surface)
        surface = surface.BasisSurface()
    if type(surface).__name__ not in ("Geom_BSplineSurface", "Geom_BezierSurface"):
        return None
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    n = _CONVERSION_SAMPLES - 1
    grid = [_xyz(surface.Value(u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n)) for i in range(n + 1)
            for j in range(n + 1)]
    found: list[tuple[float, int, str, Any]] = []
    for order, (kind, target, read) in enumerate((("plane", GeomAbs_Plane, "Pln"), ("sphere", GeomAbs_Sphere, "Sphere"),
                                                  ("cylinder", GeomAbs_Cylinder, "Cylinder"),
                                                  ("cone", GeomAbs_Cone, "Cone"))):
        conversion = GeomConvert_SurfToAnaSurf(surface)
        conversion.SetConvType(GeomConvert_ConvType.GeomConvert_Target)
        conversion.SetTarget(target)
        try:
            result = conversion.ConvertToAnalytical(RECOGNITION_TOLERANCES_MM[-1], u0, u1, v0, v1)
        except Exception:  # Open CASCADE raises on surfaces it cannot sample (its exceptions share no base)
            result = None
        if result is None:
            continue
        analytic = getattr(result, read)()
        gap = max([conversion.Gap()] + [_distance(kind, analytic, p) for p in grid])
        found.append((gap, order, kind, analytic))
    for tolerance in RECOGNITION_TOLERANCES_MM:
        within = [f for f in found if f[0] <= tolerance]
        if within:
            gap, _, kind, analytic = min(within, key=lambda f: f[1])
            return _analytic(kind, analytic, "RECOGNIZED", source, point, gap)
    refit = _refit_cylinder(surface, (u0, u1, v0, v1))
    if refit is not None:
        return _analytic("cylinder", refit[0], "RECOGNIZED", source, point, refit[1])
    return None


#: a refitted cylinder's distance from the face's surface is measured on grids over the face's whole parameter box:
#: (along the curved direction, along the straight one) for a swept face, both ways for another; the first grids only
#: reject (a fit no better on a subset is no better on the whole)
_REFIT_GRIDS = ((9, 3), (33, 5), (513, 9))
_REFIT_GRID_OTHER = ((9, 9), (33, 33), (129, 129))
#: linearizations of the minimax circle fit (each a linear program; the fit stops when the centre moves less)
_REFIT_ROUNDS = 8
#: grid points (largest distance first) from which the largest distance is sought between the grid points
_REFIT_PEAKS = 24
#: fits with the points found between the grid points added
_REFIT_EXCHANGES = 4


def _ruled_direction(surface) -> tuple[model.Vec3, str] | None:
    """The direction of a B-spline surface's straight parameter lines and which parameter runs along them (``"u"``,
    ``"v"``) when it is of degree 1 with two poles in that parameter (a surface swept along a line, as translated CAD
    writes a cylinder): from the first to the second pole of its middle row; ``None`` for other surfaces (a surface
    whose rows are not parallel is then no cylinder along it, which the fit finds)."""
    if type(surface).__name__ != "Geom_BSplineSurface":
        return None
    if surface.VDegree() == 1 and surface.NbVPoles() == 2:
        middle = (surface.NbUPoles() + 1) // 2
        first, second, along = surface.Pole(middle, 1), surface.Pole(middle, 2), "v"
    elif surface.UDegree() == 1 and surface.NbUPoles() == 2:
        middle = (surface.NbVPoles() + 1) // 2
        first, second, along = surface.Pole(1, middle), surface.Pole(2, middle), "u"
    else:
        return None
    d = _sub(_xyz(second), _xyz(first))
    return (_unit(d), along) if _dot(d, d) > 0.0 else None


def _refit_cylinder(surface, box: tuple[float, float, float, float]):
    """The cylinder nearest a B-spline face in the largest distance (minimax), for faces that Open CASCADE's conversion
    leaves at more than the loosest recognition tolerance (its cylinder is built from iso-curves, not fitted, and it
    finds none for some exact sweeps). Its axis runs along the face's straight lines (``_ruled_direction``) or else
    along the axis of Open CASCADE's cylinder within ten times that tolerance; its position and radius make the largest
    distance of the surface's points from it least (``_minimax_circle``): on the grids of ``_REFIT_GRIDS`` over the
    whole parameter box (so the measure errs large, never small, against the trimmed face), and at the largest
    distances found between the grid points from the ``_REFIT_PEAKS`` worst of them, which join the fit when they lie
    further out (``_REFIT_EXCHANGES`` times). ``(gp_Cylinder, largest distance found)`` when that distance is within
    ``RECOGNITION_TOLERANCES_MM``, else ``None``."""
    import numpy as np
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.GeomConvert import GeomConvert_ConvType, GeomConvert_SurfToAnaSurf
    from OCP.gp import gp_Ax3, gp_Cylinder, gp_Dir, gp_Pnt
    from scipy.optimize import minimize

    tolerance = RECOGNITION_TOLERANCES_MM[-1]
    u0, u1, v0, v1 = box
    ruled = _ruled_direction(surface)
    if ruled is not None:
        axis, along = ruled
        grids = tuple((curved, straight) if along == "v" else (straight, curved) for curved, straight in _REFIT_GRIDS)
    else:
        conversion = GeomConvert_SurfToAnaSurf(surface)
        conversion.SetConvType(GeomConvert_ConvType.GeomConvert_Target)
        conversion.SetTarget(GeomAbs_Cylinder)
        try:
            result = conversion.ConvertToAnalytical(10 * tolerance, u0, u1, v0, v1)
        except Exception:  # Open CASCADE raises on surfaces it cannot sample (its exceptions share no base)
            result = None
        if result is None:
            return None
        axis = _xyz(result.Cylinder().Axis().Direction())
        grids = _REFIT_GRID_OTHER
    origin = _xyz(surface.Value((u0 + u1) / 2, (v0 + v1) / 2))
    e1 = _unit(_cross(axis, (1.0, 0.0, 0.0) if abs(axis[0]) < 0.9 else (0.0, 1.0, 0.0)))
    e2 = _cross(axis, e1)

    def flat(u: float, v: float) -> tuple[float, float]:
        d = _sub(_xyz(surface.Value(u, v)), origin)
        return _dot(d, e1), _dot(d, e2)

    def grid(nu: int, nv: int):
        params = [(u0 + (u1 - u0) * i / (nu - 1), v0 + (v1 - v0) * j / (nv - 1)) for i in range(nu) for j in range(nv)]
        return np.asarray(params), np.asarray([flat(u, v) for u, v in params])

    fitted = None
    for nu, nv in grids:
        params, points = grid(nu, nv)
        if fitted is None:
            centre = _least_squares_centre(points)
            if centre is None:
                return None
            d = np.hypot(points[:, 0] - centre[0], points[:, 1] - centre[1])
            # the least-squares residuals are no larger (2-norm) than sqrt(n) times the minimax distance: far beyond
            # that bound no circle is near (a cheap first rejection; erring only rejects, as without the refit)
            if float(np.linalg.norm(d - d.mean())) > 3 * math.sqrt(len(d)) * tolerance:
                return None
        fitted = _minimax_circle(points, fitted[0] if fitted else centre)
        if fitted is None or fitted[1] > tolerance:
            return None
    assert fitted is not None
    step = np.array([(u1 - u0) / (grids[-1][0] - 1), (v1 - v0) / (grids[-1][1] - 1)])
    for exchange in range(_REFIT_EXCHANGES + 1):
        (cx, cy), half, radius = fitted

        def distance(uv, cx=cx, cy=cy, radius=radius) -> float:
            x, y = flat(float(uv[0]), float(uv[1]))
            return abs(math.hypot(x - cx, y - cy) - radius)

        found = []
        far = np.abs(np.hypot(points[:, 0] - cx, points[:, 1] - cy) - radius)
        for n in np.argsort(far)[::-1][:_REFIT_PEAKS]:
            low = np.maximum(params[n] - step, (u0, v0))
            high = np.minimum(params[n] + step, (u1, v1))
            peak = minimize(lambda uv: -distance(uv), params[n], method="L-BFGS-B", bounds=list(zip(low, high)))
            if -peak.fun > half:
                found.append((tuple(peak.x), flat(*(float(t) for t in peak.x)), -float(peak.fun)))
        deviation = max([half] + [f[2] for f in found])
        if not found or exchange == _REFIT_EXCHANGES:
            break  # (the last round measures the fit, the others refit with what they found)
        params = np.vstack([params, [f[0] for f in found]])
        points = np.vstack([points, [f[1] for f in found]])
        fitted = _minimax_circle(points, fitted[0])
        if fitted is None or fitted[1] > tolerance:
            return None
    if deviation > tolerance:
        return None
    location = _add(origin, _add(_scale(e1, cx), _scale(e2, cy)))
    return gp_Cylinder(gp_Ax3(gp_Pnt(*location), gp_Dir(*axis)), radius), deviation


def _least_squares_centre(points) -> tuple[float, float] | None:
    """The centre of the least-squares circle through 2-D points (``x^2 + y^2 = 2 a x + 2 b y + c``), ``None`` when
    they fix none (collinear)."""
    import numpy as np

    design = np.column_stack([2 * points[:, 0], 2 * points[:, 1], np.ones(len(points))])
    solved, _, rank, _ = np.linalg.lstsq(design, (points ** 2).sum(axis=1), rcond=None)
    if rank < 3 or not np.all(np.isfinite(solved)):
        return None
    return float(solved[0]), float(solved[1])


def _minimax_circle(points, centre: tuple[float, float] | None
                    ) -> tuple[tuple[float, float], float, float] | None:
    """The thinnest annulus holding 2-D points, from ``centre`` on: ``(centre, half width, mid radius)``. Each round
    solves the linear program (HiGHS) of the distances linearized about the centre (``|p - c - d| ~ |p - c| - u . d``,
    ``u`` the unit vector from ``c`` to ``p``: least ``h`` with every ``|p - c| - u . d - r`` within ``h``), the step
    held within a tenth of the radius; the half width returned is measured on the exact distances. ``None`` when no
    centre is found (collinear points, a failed program)."""
    import numpy as np
    from scipy.optimize import linprog

    if centre is None:
        return None
    c = np.asarray(centre, dtype=float)
    n = len(points)
    for _ in range(_REFIT_ROUNDS):
        d = points - c
        r = np.hypot(d[:, 0], d[:, 1])
        if np.any(r == 0.0):
            return None
        u = d / r[:, None]
        step = 0.1 * float(np.median(r))
        ones = np.ones((n, 1))
        rows = np.vstack([np.hstack([-u, -ones, -ones]), np.hstack([u, ones, -ones])])
        found = linprog([0.0, 0.0, 0.0, 1.0], A_ub=rows, b_ub=np.concatenate([-r, r]),
                        bounds=[(-step, step), (-step, step), (None, None), (0.0, None)], method="highs")
        if not found.success:
            return None
        c = c + found.x[:2]
        if float(np.hypot(*found.x[:2])) <= 1e-9:
            break
    d = points - c
    r = np.hypot(d[:, 0], d[:, 1])
    return (float(c[0]), float(c[1])), float(r.max() - r.min()) / 2, float(r.max() + r.min()) / 2


def _distance(kind: str, surface, p: model.Vec3) -> float:
    """The distance of a point from an Open CASCADE plane, sphere, cylinder or (double) cone."""
    origin = _xyz(surface.Apex() if kind == "cone" else surface.Location())
    v = _sub(p, origin)
    if kind == "sphere":
        return abs(math.sqrt(_dot(v, v)) - surface.Radius())
    h = _dot(v, _xyz(surface.Axis().Direction()))
    if kind == "plane":
        return abs(h)
    rho = math.sqrt(max(_dot(v, v) - h * h, 0.0))
    if kind == "cylinder":
        return abs(rho - surface.Radius())
    angle = abs(surface.SemiAngle())
    return abs(rho * math.cos(angle) - abs(h) * math.sin(angle))


def _revolved_circle(adaptor, point: model.Vec3) -> model.Surface | None:
    """The torus a surface of revolution is when its basis curve is a circle in a plane through the revolution axis (an
    IGES type 120 surface of a type 100 arc, as trimmed-face IGES stores a torus): exact, so its deviation is how far the
    face's sample point lies from it. ``None`` when the surface is no such torus."""
    from OCP.GeomAbs import GeomAbs_Circle

    try:
        curve = adaptor.BasisCurve()
        if curve.GetType() != GeomAbs_Circle:
            return None
        circle, axis = curve.Circle(), adaptor.AxeOfRevolution()
    except Exception:  # Open CASCADE raises on surfaces it cannot evaluate (its exceptions share no base)
        return None
    origin, direction = _xyz(axis.Location()), _unit(_xyz(axis.Direction()))
    centre, normal, minor = _xyz(circle.Location()), _unit(_xyz(circle.Axis().Direction())), circle.Radius()
    # the circle's plane holds the axis (within a direction tolerance and the loosest recognition tolerance, which
    # bound how far the surface leaves the torus): else no torus
    off_plane = abs(_dot(_sub(origin, centre), normal)) + minor * abs(_dot(normal, direction))
    if abs(_dot(normal, direction)) > 1e-6 or off_plane > RECOGNITION_TOLERANCES_MM[-1]:
        return None
    torus_centre = _add(origin, _scale(direction, _dot(_sub(centre, origin), direction)))
    major = math.dist(centre, torus_centre)
    if major <= RECOGNITION_TOLERANCES_MM[-1] or minor <= 0.0:
        return None  # centred on the axis: a sphere, recognized as such above
    v = _sub(point, torus_centre)
    height = _dot(v, direction)
    radial = math.sqrt(max(_dot(v, v) - height * height, 0.0))
    # the meridian circle through the point: on its side of the axis, or across it (a spindle torus's inner sheet)
    deviation = max(off_plane, min(abs(math.hypot(radial - major, height) - minor),
                                   abs(math.hypot(radial + major, height) - minor)))
    if deviation > RECOGNITION_TOLERANCES_MM[-1]:
        return None
    return model.Surface("torus", "RECOGNIZED", "REVOLUTION", origin=torus_centre, axis=direction, radius=major,
                         minor_radius=minor, deviation_mm=deviation)


def _analytic(kind: str, surface, basis: str, source: str, point: model.Vec3, deviation: float = 0.0) -> model.Surface:
    if kind == "plane":
        return model.Surface(kind, basis, source, origin=_xyz(surface.Location()),
                             axis=_xyz(surface.Axis().Direction()), deviation_mm=deviation)
    if kind == "sphere":
        return model.Surface(kind, basis, source, origin=_xyz(surface.Location()), radius=surface.Radius(),
                             deviation_mm=deviation)
    if kind == "cylinder":
        return model.Surface(kind, basis, source, origin=_xyz(surface.Location()),
                             axis=_xyz(surface.Axis().Direction()), radius=surface.Radius(), deviation_mm=deviation)
    if kind == "cone":
        # axis from the apex toward the nappe the face lies on
        apex = _xyz(surface.Apex())
        axis = _xyz(surface.Axis().Direction())
        if _dot(_sub(point, apex), axis) < 0:
            axis = _neg(axis)
        return model.Surface(kind, basis, source, origin=apex, axis=axis, semi_angle=abs(surface.SemiAngle()),
                             deviation_mm=deviation)
    return model.Surface(kind, basis, source, origin=_xyz(surface.Location()), axis=_xyz(surface.Axis().Direction()),
                         radius=surface.MajorRadius(), minor_radius=surface.MinorRadius(), deviation_mm=deviation)


def _inside_uv(face) -> tuple[float, float]:
    """A parameter pair inside the face: its parameter box's centre if inside, else the grid point nearest to it, else
    the centre of the largest triangle of a coarse mesh."""
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_IN
    from OCP.gp import gp_Pnt2d

    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    candidates = [(0.5, 0.5)] + sorted(((i / 16, j / 16) for i in range(1, 16) for j in range(1, 16)),
                                       key=lambda p: (p[0] - 0.5) ** 2 + (p[1] - 0.5) ** 2)
    for fu, fv in candidates:
        u, v = u0 + fu * (u1 - u0), v0 + fv * (v1 - v0)
        if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1e-9).State() == TopAbs_IN:
            return u, v
    return _mesh_uv(face)


def _mesh_uv(face) -> tuple[float, float]:
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepTools import BRepTools
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    copy = TopoDS.Face(BRepBuilderAPI_Copy(face, True, False).Shape())
    BRepMesh_IncrementalMesh(copy, 0.01, True, 0.5, False)
    triangulation = BRep_Tool.Triangulation_s(copy, TopLoc_Location())
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    best: tuple[float, tuple[float, float]] = (-1.0, ((u0 + u1) / 2, (v0 + v1) / 2))
    if triangulation is None or not triangulation.HasUVNodes():
        return best[1]
    for i in range(1, triangulation.NbTriangles() + 1):
        corners = [triangulation.UVNode(n) for n in triangulation.Triangle(i).Get()]
        (au, av), (bu, bv), (cu, cv) = ((p.X(), p.Y()) for p in corners)
        size = abs((bu - au) * (cv - av) - (bv - av) * (cu - au))
        if size > best[0]:
            best = (size, ((au + bu + cu) / 3, (av + bv + cv) / 3))
    return best[1]


def _normal(face, adaptor, u: float, v: float) -> model.Vec3:
    """The unit normal of the face at (u, v) on its outer side (the face's orientation applied); at a singular point
    (a pole, such as the vertex of a revolved free-form face) the mean of the normals at regular points around it."""
    from OCP.TopAbs import TopAbs_REVERSED

    sign = -1.0 if face.Orientation() == TopAbs_REVERSED else 1.0
    spans = (adaptor.FirstUParameter(), adaptor.LastUParameter(), adaptor.FirstVParameter(), adaptor.LastVParameter())
    u0, u1, v0, v1 = spans
    n = _regular_normal(adaptor, u, v, spans)
    if n is not None:
        return _scale(n, sign)
    total = (0.0, 0.0, 0.0)
    for step in (1e-6, 1e-4, 1e-2):
        for k in range(8):
            a = 2 * math.pi * k / 8
            pu = min(max(u + step * (u1 - u0) * math.cos(a), u0), u1)
            pv = min(max(v + step * (v1 - v0) * math.sin(a), v0), v1)
            around = _regular_normal(adaptor, pu, pv, spans)
            if around is not None:
                total = _add(total, around)
        if total != (0.0, 0.0, 0.0):
            break
    return _scale(_unit(total), sign)


def _regular_normal(adaptor, u: float, v: float, spans: tuple[float, float, float, float]) -> model.Vec3 | None:
    """The surface's unit normal ``dS/du x dS/dv`` at (u, v); ``None`` at a singular point: where the cross product
    vanishes against the derivatives scaled by the parameter spans (a pole, where one derivative is zero, gives
    Open CASCADE's normal an arbitrary sign)."""
    from OCP.gp import gp_Pnt, gp_Vec

    point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
    adaptor.D1(u, v, point, du, dv)
    su, sv = (b - a if math.isfinite(b - a) else 1.0 for a, b in (spans[:2], spans[2:]))
    lu, lv = du.Magnitude() * su, dv.Magnitude() * sv
    n = _cross(_xyz(du), _xyz(dv))
    if math.sqrt(_dot(n, n)) * su * sv <= 1e-9 * (lu + lv) ** 2:
        return None
    return _unit(n)


def _boundary(face) -> tuple[model.Vec3, ...]:
    """Points along every edge of the face, within ``BOUNDARY_DEFLECTION_MM`` of the edges."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GCPnts import GCPnts_QuasiUniformDeflection
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS

    points: list[model.Vec3] = []
    for shape in _explore(face, TopAbs_EDGE):
        edge = TopoDS.Edge(shape)
        if BRep_Tool.Degenerated_s(edge):
            continue
        curve = BRepAdaptor_Curve(edge)
        sampler = GCPnts_QuasiUniformDeflection(curve, BOUNDARY_DEFLECTION_MM)
        if sampler.IsDone():
            points.extend(_xyz(sampler.Value(i)) for i in range(1, sampler.NbPoints() + 1))
        else:
            points.extend(_xyz(curve.Value(t)) for t in (curve.FirstParameter(), curve.LastParameter()))
    return tuple(points)


# --------------------------------------------------------------------------------------------------
# Line queries


class OccGeometry:
    """``model.Geometry`` on bodies whose handle is an Open CASCADE shape (bodies from ``load``)."""

    #: intersection tolerance (mm)
    TOLERANCE_MM = 1e-7

    def __init__(self) -> None:
        self._cache: dict[int, tuple[model.Body, Any]] = {}

    def _faces_of(self, body: model.Body):
        entry = self._cache.get(id(body))
        if entry is None or entry[0] is not body:
            entry = (body, _face_map(body.handle))
            self._cache[id(body)] = entry
        return entry[1]

    def pierce(self, body: model.Body, origin: Sequence[float], direction: Sequence[float]) -> list[model.Hit]:
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
        from OCP.TopoDS import TopoDS

        faces = self._faces_of(body)
        reach = _reach(body, origin)
        with _quiet():
            intersector = IntCurvesFace_ShapeIntersector()
            intersector.Load(body.handle, self.TOLERANCE_MM)
            intersector.Perform(_line(origin, direction), -reach, reach)
            hits = []
            for i in range(1, intersector.NbPnt() + 1):
                index = faces.FindIndex(intersector.Face(i))
                face = TopoDS.Face(faces.FindKey(index))
                normal = _normal(face, BRepAdaptor_Surface(face), intersector.UParameter(i), intersector.VParameter(i))
                hits.append(model.Hit(t=intersector.WParameter(i), point=_xyz(intersector.Pnt(i)),
                                      face_id=f"F{index}", normal=normal))
        return _distinct(hits, _unit(tuple(direction)))

    def faces_crossed(self, body: model.Body, origins: Sequence[Sequence[float]], direction: Sequence[float]
                      ) -> list[set[str]]:
        """For each line ``origin + t direction``: the ids of the faces it crosses (one intersector for all lines)."""
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

        faces = self._faces_of(body)
        out: list[set[str]] = []
        with _quiet():
            intersector = IntCurvesFace_ShapeIntersector()
            intersector.Load(body.handle, self.TOLERANCE_MM)
            for origin in origins:
                reach = _reach(body, origin)
                intersector.Perform(_line(origin, direction), -reach, reach)
                out.append({f"F{faces.FindIndex(intersector.Face(i))}" for i in range(1, intersector.NbPnt() + 1)})
        return out

    def meridian(self, body: model.Body, face_id: str, origin: Sequence[float], axis: Sequence[float],
                 toward: Sequence[float], radii: Sequence[float]) -> list[float | None]:
        from OCP.IntCurvesFace import IntCurvesFace_Intersector
        from OCP.TopoDS import TopoDS

        faces = self._faces_of(body)
        index = int(face_id.removeprefix("F"))
        if not 1 <= index <= faces.Extent():
            raise KeyError(face_id)
        reach = _reach(body, origin)
        heights: list[float | None] = []
        with _quiet():
            intersector = IntCurvesFace_Intersector(TopoDS.Face(faces.FindKey(index)), self.TOLERANCE_MM)
            for r in radii:
                start = tuple(o + r * w for o, w in zip(origin, toward))
                intersector.Perform(_line(start, axis), -reach, reach)
                found = [intersector.WParameter(i) for i in range(1, intersector.NbPnt() + 1)]
                heights.append(min(found, key=abs) if found else None)
        return heights


def _reach(body: model.Body, origin: Sequence[float]) -> float:
    low, high = body.box
    centre = tuple((a + b) / 2 for a, b in zip(low, high))
    return 2.0 * (math.dist(origin, centre) + math.dist(low, high)) + 1.0


def _line(origin: Sequence[float], direction: Sequence[float]):
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

    return gp_Lin(gp_Pnt(*map(float, origin)), gp_Dir(*map(float, direction)))


def _distinct(hits: list[model.Hit], direction: model.Vec3) -> list[model.Hit]:
    """Hits by ``t``; where the line crosses an edge (several faces at one point) the face it crosses most squarely."""
    hits.sort(key=lambda hit: hit.t)
    kept: list[model.Hit] = []
    for hit in hits:
        if kept and abs(hit.t - kept[-1].t) <= 1e3 * OccGeometry.TOLERANCE_MM:
            if abs(_dot(hit.normal, direction)) > abs(_dot(kept[-1].normal, direction)):
                kept[-1] = hit
            continue
        kept.append(hit)
    return kept


# --------------------------------------------------------------------------------------------------
# Tessellation


def tessellate(bodies: Sequence[model.Body], *, deflection_mm: float, angular_rad: float = 0.35,
               fuse: bool = True) -> model.Tessellation:
    """One closed, welded, outward triangle mesh of solid bodies (``SOLID`` or ``CLOSED_SHELL``).

    With ``fuse`` (and several bodies) the mesh is that of the bodies' union (``union``: touching and overlapping bodies
    become one solid); when the fusion fails, or the union's mesh is not a solid surface, the bodies are meshed as they
    are and a note says so. Each solid is meshed by ``mesh_solid``; ``measured_deviation_mm`` is the largest of theirs."""
    _require_solids(bodies, deflection_mm)
    notes: list[str] = []
    ids = ", ".join(body.body_id for body in bodies)
    result = None
    if fuse and len(bodies) > 1:
        solids, why = union(bodies)
        if solids is not None:
            try:
                result = _joined([mesh_solid(solid, deflection_mm=deflection_mm, angular_rad=angular_rad)
                                  for solid, _ids in solids])
            except wc.WorkflowError as exc:
                why = f"the union could not be meshed: {exc}"
            else:
                problem = _mesh_problem(result[0].vertices, result[0].triangles)
                if problem:
                    why, result = f"the union's mesh is not a solid surface: {problem}", None
        if result is None:
            notes.append(f"fusion of {ids} failed ({why}): the bodies are meshed separately")
        else:
            count = len(solids or ())
            notes.append(f"fused {ids} (touching or overlapping bodies merged): {count} "
                         f"{'solid' if count == 1 else 'separate solids'}")
    if result is None:
        result = _joined([mesh_solid(body.handle, deflection_mm=deflection_mm, angular_rad=angular_rad) for body in bodies])
    mesh, deviation, mesh_notes = result
    problem = _mesh_problem(mesh.vertices, mesh.triangles)
    if problem:
        raise wc.WorkflowError("CAD_TESSELLATION_INVALID", f"the mesh of {ids} is not a closed outward solid surface: "
                               f"{problem}", bodies=[b.body_id for b in bodies], problem=problem)
    return model.Tessellation(mesh=mesh, deflection_mm=deflection_mm, measured_deviation_mm=deviation,
                              bodies=tuple(body.body_id for body in bodies), notes=tuple(notes + mesh_notes))


def _require_solids(bodies: Sequence[model.Body], deflection_mm: float) -> None:
    require()
    refused = [body.body_id for body in bodies if body.kind not in ("SOLID", "CLOSED_SHELL")]
    if refused or not bodies:
        raise wc.WorkflowError("CAD_BODY_NOT_SOLID", "only solids can be tessellated into a closed mesh; "
                               f"not solids: {', '.join(refused) or 'none given'}", bodies=refused)
    if not deflection_mm > 0:
        raise wc.WorkflowError("BAD_ARGUMENT", f"the deflection must be positive, not {deflection_mm}")


def _joined(results: list[tuple[model.Mesh, float, list[str]]]) -> tuple[model.Mesh, float, list[str]]:
    """Meshes of separate solids as one (their vertices kept apart), the largest deviation, all notes."""
    vertices: list[model.Vec3] = []
    triangles: list[tuple[int, int, int]] = []
    notes: list[str] = []
    for mesh, _deviation, mesh_notes in results:
        base = len(vertices)
        vertices += mesh.vertices
        triangles += [(a + base, b + base, c + base) for a, b, c in mesh.triangles]
        notes += mesh_notes
    return (model.Mesh(vertices=tuple(vertices), triangles=tuple(triangles)), max(r[1] for r in results), notes)


def union(bodies: Sequence[model.Body]) -> tuple[list[tuple[Any, tuple[str, ...]]] | None, str]:
    """The solids of the bodies' union (a Boolean fusion: touching and overlapping bodies become one solid), each with
    the ids of the bodies it holds (the solid around a point inside the body; else the nearest), or ``(None, why)`` when the
    fusion fails."""
    from OCP.TopAbs import TopAbs_SOLID

    _require_solids(bodies, 1.0)
    with _quiet():
        fused, why = _fused([_copy(body.handle) for body in bodies])
        if fused is None:
            return None, why
        solids = _explore(fused, TopAbs_SOLID)
        problem, holders = _union_problem(bodies, solids)
        if problem:
            return None, f"the Boolean fusion completed but its result is not the bodies' union: {problem}"
        holds: list[list[str]] = [[] for _ in solids]
        for body in bodies:
            holds[holders[body.body_id]].append(body.body_id)
        for k, solid in enumerate(solids):
            if not holds[k]:  # (a solid around no body's inner point: the bodies it came from are the nearest)
                holds[k] = [min(bodies, key=lambda body: _gap(body.handle, solid)).body_id]
    return [(solid, tuple(ids)) for solid, ids in zip(solids, holds)], ""


#: a ray along which ``_Classifier`` counts crossings is turned this far off the axis toward the nearest side of the
#: shape's box (fixed: deterministic; off every axis and diagonal: not along a plane face of a machined part)
RAY_SKEW = (0.3183, 0.1732)
#: a crossing this close to the ray's start (mm), on a face's boundary or tangent leaves the ray undecided
RAY_START_MM = 1e-6


class _Classifier:
    """Whether points are inside a solid.

    ``state`` casts two rays from the point, toward the two nearest sides of the solid's box (``RAY_SKEW``), and finds
    where each crosses the faces whose boxes it passes (one ``IntCurvesFace_Intersector`` per face, made when first
    needed). A ray decides when every crossing is inside a face, not tangent and not at its start, and the crossings
    alternate leaving and entering the solid, the last leaving it: the point is inside when the first crossing leaves.
    When a ray is undecided (or an intersection fails), or the two rays disagree, the point is classified by
    ``BRepClass3d_SolidClassifier`` (``exact``)."""

    def __init__(self, shape) -> None:
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.TopAbs import TopAbs_FACE
        from OCP.TopoDS import TopoDS

        self.shape = shape
        self.low, self.high = _box(shape)
        self.faces: list[tuple[Any, model.Vec3, model.Vec3]] = []
        for face in _explore(shape, TopAbs_FACE):
            box = Bnd_Box()
            BRepBndLib.Add_s(face, box, False)  # from the geometry, not a triangulation: never smaller than the face
            box.Enlarge(OccGeometry.TOLERANCE_MM + RAY_START_MM)
            self.faces.append((TopoDS.Face(face), _xyz(box.CornerMin()), _xyz(box.CornerMax())))
        self.intersectors: dict[int, Any] = {}
        self.classifier: Any = None

    def state(self, point: Sequence[float]) -> str:
        """``"IN"``, ``"OUT"`` or ``"ON"`` (within ``WELD_MM`` of the boundary; ``"UNKNOWN"`` when undecided)."""
        if any(not lo - WELD_MM <= x <= hi + WELD_MM for x, lo, hi in zip(point, self.low, self.high)):
            return "OUT"
        found = {self._ray(point, direction, reach) for direction, reach in self._directions(point)}
        if len(found) == 1 and None not in found:
            return "IN" if found.pop() else "OUT"
        return self.exact(point)

    def exact(self, point: Sequence[float]) -> str:
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT
        from OCP.gp import gp_Pnt

        if self.classifier is None:
            self.classifier = BRepClass3d_SolidClassifier(self.shape)
        self.classifier.Perform(gp_Pnt(*map(float, point)), WELD_MM)
        return {TopAbs_IN: "IN", TopAbs_OUT: "OUT", TopAbs_ON: "ON"}.get(self.classifier.State(), "UNKNOWN")

    def _directions(self, point: Sequence[float]) -> list[tuple[model.Vec3, float]]:
        """Two directions, toward the two nearest sides of the box on different axes, with the distance to leave it."""
        sides = sorted((min(p - lo, hi - p), axis, 1.0 if hi - p < p - lo else -1.0)
                       for axis, (p, lo, hi) in enumerate(zip(point, self.low, self.high)))
        out = []
        for _gap_mm, axis, sign in sides[:2]:
            direction = [0.0, 0.0, 0.0]
            direction[axis] = sign
            direction[(axis + 1) % 3], direction[(axis + 2) % 3] = RAY_SKEW
            norm = math.sqrt(sum(c * c for c in direction))
            unit = (direction[0] / norm, direction[1] / norm, direction[2] / norm)
            leave = min((hi - p if c > 0 else lo - p) / c for c, p, lo, hi in zip(unit, point, self.low, self.high))
            out.append((unit, leave + 1.0))
        return out

    def _ray(self, point: Sequence[float], direction: model.Vec3, reach: float) -> bool | None:
        """Whether the point is inside, from the crossings of the ray ``point + t direction``, ``0 <= t <= reach``
        (``None``: undecided)."""
        from OCP.IntCurveSurface import IntCurveSurface_TransitionOnCurve
        from OCP.IntCurvesFace import IntCurvesFace_Intersector
        from OCP.TopAbs import TopAbs_IN

        line = _line(point, direction)
        crossings: list[tuple[float, bool]] = []
        for k, (face, low, high) in enumerate(self.faces):
            if not _segment_meets_box(point, direction, -RAY_START_MM, reach, low, high):
                continue
            if k not in self.intersectors:
                self.intersectors[k] = IntCurvesFace_Intersector(face, OccGeometry.TOLERANCE_MM)
            hits = self.intersectors[k]
            hits.Perform(line, -RAY_START_MM, reach)
            if not hits.IsDone():
                return None
            for i in range(1, hits.NbPnt() + 1):
                transition = hits.Transition(i)
                if (abs(hits.WParameter(i)) <= RAY_START_MM or hits.State(i) != TopAbs_IN
                        or transition == IntCurveSurface_TransitionOnCurve.IntCurveSurface_Tangent):
                    return None
                crossings.append((hits.WParameter(i), transition == IntCurveSurface_TransitionOnCurve.IntCurveSurface_Out))
        crossings.sort()
        leaving = [out for _t, out in crossings]
        if any(a == b for a, b in zip(leaving, leaving[1:])) or (leaving and not leaving[-1]):
            return None  # crossings that do not alternate, or a last one entering the solid: not a closed count
        return bool(leaving) and leaving[0]


def _segment_meets_box(origin: Sequence[float], direction: Sequence[float], t0: float, t1: float,
                       low: Sequence[float], high: Sequence[float]) -> bool:
    """Whether ``origin + t direction``, ``t0 <= t <= t1``, meets the box."""
    for o, d, lo, hi in zip(origin, direction, low, high):
        if abs(d) < 1e-15:
            if not lo <= o <= hi:
                return False
            continue
        a, b = (lo - o) / d, (hi - o) / d
        if a > b:
            a, b = b, a
        t0, t1 = max(t0, a), min(t1, b)
        if t0 > t1:
            return False
    return True


def _probes(body: model.Body, own: _Classifier) -> tuple[list[model.Vec3], list[model.Vec3]]:
    """Points just inside and just outside the body (``UNION_PROBE_FACES``, ``UNION_PROBE_LATTICE``), each classified
    against the body itself (a face's sample point and normal are only where to look: a trimmed face may hold neither)."""
    low, high = body.box
    depth = max(UNION_PROBE_DEPTH * math.dist(low, high), UNION_PROBE_FLOOR_MM)
    inside: list[model.Vec3] = []
    outside: list[model.Vec3] = []
    stride = max(1, math.ceil(len(body.faces) / UNION_PROBE_FACES))
    for face in body.faces[::stride]:
        for side, found, want in ((-1.0, inside, "IN"), (1.0, outside, "OUT")):
            for step in (depth, depth / 100.0):
                point = _add(face.sample_point, _scale(face.sample_normal, side * step))
                if own.state(point) == want:
                    found.append(point)
                    break
    n = UNION_PROBE_LATTICE
    for i, j, k in itertools.product(range(n), repeat=3):
        x, y, z = (lo + (c + 0.5) * (hi - lo) / n for c, lo, hi in zip((i, j, k), low, high))
        if own.state((x, y, z)) == "IN":
            inside.append((x, y, z))
    return inside, outside


def _union_problem(bodies: Sequence[model.Body], solids: list) -> tuple[str, dict[str, int]]:
    """What is wrong with ``solids`` as the union of ``bodies`` (``""``: nothing found), and for each body the index of
    a solid holding a point inside it: a solid inside out or empty, a total volume below the largest body's or above
    the bodies' sum (``UNION_VOLUME_TOLERANCE``), a point inside a body outside every solid (a body, or part of one,
    left out), or a point outside every body inside a solid (material added). The probes are ``_probes``: a lost or
    added piece is found when it holds one of them; one smaller than the probes' spacing may go unseen, but not unless
    the rest of the union is right. A probe that contradicts the union is classified again by ``BRepClass3d`` against
    the body and the union (``_Classifier.exact``) before it counts; one the exact classifiers do not bear out is no
    evidence either way and is left out. The solid named as holding a body is one around a probe inside the body that
    both exact classifiers bear out; a body with none is reported ("no point inside")."""
    holders: dict[str, int] = {}
    if not solids:
        return "it holds no solid", holders
    volumes = [_volume(solid)[0] for solid in solids]
    for k, value in enumerate(volumes):
        if not value > 0.0:
            return (f"solid {k + 1} of {len(solids)} is inside out or empty (volume {value:.4g} mm^3), a fragment of the "
                    "bodies rather than their union"), holders
    total, largest = sum(volumes), max(bodies, key=lambda body: body.volume_mm3)
    whole = sum(body.volume_mm3 for body in bodies)
    slack = UNION_VOLUME_TOLERANCE * whole
    if total < largest.volume_mm3 - slack:
        return (f"its volume, {total:.6g} mm^3, is less than that of body {largest.body_id} alone "
                f"({largest.volume_mm3:.6g} mm^3)"), holders
    if total > whole + slack:
        return f"its volume, {total:.6g} mm^3, is more than the bodies' sum ({whole:.6g} mm^3)", holders
    parts = [_Classifier(solid) for solid in solids]
    own = {body.body_id: _Classifier(body.handle) for body in bodies}

    def holder(point: Sequence[float], classify: str) -> int | None:
        return next((k for k, part in enumerate(parts) if getattr(part, classify)(point) in ("IN", "ON")), None)

    for body in bodies:
        mine = own[body.body_id]
        inside, outside = _probes(body, mine)
        for point in inside:
            found = holder(point, "state")
            if found is None and mine.exact(point) == "IN":
                found = holder(point, "exact")
                if found is None:
                    return (f"the point ({_coordinates(point)}) mm inside body {body.body_id} is outside the union: the "
                            f"fusion left out body {body.body_id} or part of it"), holders
            # the solid that holds the body: at a point both exact classifiers bear out
            if (found is not None and body.body_id not in holders and mine.exact(point) == "IN"
                    and parts[found].exact(point) in ("IN", "ON")):
                holders[body.body_id] = found
        if body.body_id not in holders:
            return f"no point inside body {body.body_id} could be found to check that the union holds it", holders
        others = [other for other_id, other in own.items() if other_id != body.body_id]
        for point in outside:
            if not any(part.state(point) == "IN" for part in parts):
                continue
            if any(other.state(point) in ("IN", "ON") for other in others):
                continue  # in another body: the union holds it
            if (mine.exact(point) == "OUT" and not any(other.exact(point) in ("IN", "ON") for other in others)
                    and any(part.exact(point) == "IN" for part in parts)):
                return (f"the point ({_coordinates(point)}) mm outside every body (beside body {body.body_id}) is inside "
                        "the union: the fusion added material"), holders
    return "", holders


def _coordinates(point: Sequence[float]) -> str:
    return ", ".join(f"{x:.6g}" for x in point)


def _gap(a, b) -> float:
    """The least distance between two shapes (mm; ``inf`` when not found)."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    extrema = BRepExtrema_DistShapeShape(a, b)
    return extrema.Value() if extrema.IsDone() else math.inf


def mesh_solid(shape, *, deflection_mm: float, angular_rad: float) -> tuple[model.Mesh, float, list[str]]:
    """``(mesh, measured_deviation_mm, notes)``: the welded triangle mesh of a solid (each solid of a compound welded on
    its own), slivers removed, and the largest distance from a triangle's centroid or edge midpoint to the face it was cut
    from. The mesher's chord deflection is ``deflection_mm`` (absolute) and ``angular_rad``. A face of no area the mesher
    leaves without triangles is skipped (noted); ``CAD_TESSELLATION_FAILED`` when the mesher fails or leaves another face
    without triangles. Whether the mesh closes is the caller's check (``meshes.problems``). The shape is not changed."""
    require()
    with _quiet():
        raw = _mesh(_copy(shape), deflection_mm, angular_rad)
        deviation = _deviation(raw)
    vertices, triangles = _weld(raw)
    vertices, triangles = _compact(vertices, _clean(vertices, triangles))
    return model.Mesh(vertices=tuple(vertices), triangles=tuple(triangles)), deviation, raw.notes


def _copy(shape):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

    return BRepBuilderAPI_Copy(shape, True, False).Shape()


def _fused(shapes):
    """The union of the shapes with coplanar faces merged, or ``(None, reason)``."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.collections import List_TopoDS_Shape
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain

    arguments, tools = List_TopoDS_Shape(), List_TopoDS_Shape()
    arguments.Append(shapes[0])
    for shape in shapes[1:]:
        tools.Append(shape)
    fusion = BRepAlgoAPI_Fuse()
    fusion.SetArguments(arguments)
    fusion.SetTools(tools)
    fusion.SetFuzzyValue(FUZZY_MM)
    fusion.SetRunParallel(True)
    fusion.Build()
    if not fusion.IsDone():
        return None, "the Boolean fusion did not complete"
    unify = ShapeUpgrade_UnifySameDomain(fusion.Shape(), True, True, True)
    unify.Build()
    result = unify.Shape()
    if not BRepCheck_Analyzer(result).IsValid():
        return None, "the fused shape is not a valid B-Rep"
    return result, ""


@dataclass
class _RawMesh:
    """The mesher's triangles before welding: points (CAD frame), the solid each belongs to and its face parameters,
    triangles (outward), the face of each triangle, each face's distance function, and notes."""

    points: list[model.Vec3]
    solids: list[int]
    uvs: list[tuple[float, float] | None]
    triangles: list[tuple[int, int, int]]
    owners: list[int]
    distances: list[_Distance]
    notes: list[str]


def _mesh(shape, deflection: float, angular: float) -> _RawMesh:
    """Mesh the shape's solids; a face shared by two solids (touching after fusion) is taken once for each."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.IMeshTools import IMeshTools_Parameters
    from OCP.TopAbs import TopAbs_REVERSED, TopAbs_SOLID
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    parameters = IMeshTools_Parameters()
    parameters.Deflection = deflection
    parameters.Angle = angular
    parameters.InParallel = True
    # check the deflection on every surface kind (by default analytic ones, such as small fillet tori, are not)
    parameters.EnableControlSurfaceDeflectionAllSurfaces = True
    mesher = BRepMesh_IncrementalMesh(shape, parameters)
    if not mesher.IsDone():
        raise wc.WorkflowError("CAD_TESSELLATION_FAILED", "the Open CASCADE mesher failed")
    raw = _RawMesh([], [], [], [], [], [], [])
    for solid_index, solid in enumerate(_explore(shape, TopAbs_SOLID)):
        faces = _face_map(solid)
        for index in range(1, faces.Extent() + 1):
            face = TopoDS.Face(faces.FindKey(index))
            location = TopLoc_Location()
            triangulation = BRep_Tool.Triangulation_s(face, location)
            if triangulation is None:
                width = _width(face)
                if width > WELD_MM:
                    raise wc.WorkflowError("CAD_TESSELLATION_FAILED", f"the mesher left face {index} of solid "
                                           f"{solid_index + 1} without triangles (about {width:.3g} mm wide)")
                raw.notes.append(f"face {index} of solid {solid_index + 1} has no area (about {width:.1g} mm wide): "
                                 "left out of the mesh")
                continue
            trsf = location.Transformation()
            base = len(raw.points)
            nodes = range(1, triangulation.NbNodes() + 1)
            raw.points.extend(_xyz(triangulation.Node(i).Transformed(trsf)) for i in nodes)
            raw.solids.extend(solid_index for _ in nodes)
            if triangulation.HasUVNodes():
                raw.uvs.extend((triangulation.UVNode(i).X(), triangulation.UVNode(i).Y()) for i in nodes)
            else:
                raw.uvs.extend(None for _ in nodes)
            reverse = face.Orientation() == TopAbs_REVERSED
            for i in range(1, triangulation.NbTriangles() + 1):
                a, b, c = (base + k - 1 for k in triangulation.Triangle(i).Get())
                raw.triangles.append((a, c, b) if reverse else (a, b, c))
                raw.owners.append(len(raw.distances))
            raw.distances.append(_Distance(face, BRepAdaptor_Surface(face)))
    return raw


def _width(face) -> float:
    """A face's area over half its perimeter (mm): about its width when it is a sliver."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    area, length = GProp_GProps(), GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, area)
    BRepGProp.LinearProperties_s(face, length)
    return abs(area.Mass()) / (length.Mass() / 2.0) if length.Mass() > 0.0 else 0.0


def _weld(raw: _RawMesh) -> tuple[list[model.Vec3], list[tuple[int, int, int]]]:
    """Merge the points of one solid closer than ``WELD_MM`` (a grid of that cell size, neighbouring cells
    searched); points of different solids stay apart, so solids that touch stay separate closed surfaces."""
    cells: dict[tuple[int, int, int, int], list[int]] = {}
    vertices: list[model.Vec3] = []
    index_of: list[int] = []
    for p, solid in zip(raw.points, raw.solids):
        key = (solid, math.floor(p[0] / WELD_MM), math.floor(p[1] / WELD_MM), math.floor(p[2] / WELD_MM))
        found = _near(cells, vertices, key, p)
        if found < 0:
            found = len(vertices)
            vertices.append(p)
            cells.setdefault(key, []).append(found)
        index_of.append(found)
    return vertices, [(index_of[a], index_of[b], index_of[c]) for a, b, c in raw.triangles]


def _near(cells, vertices, key, p) -> int:
    """The vertex within ``WELD_MM`` of ``p`` in its grid cell or the neighbouring ones, or -1."""
    solid, x, y, z = key
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for k in cells.get((solid, x + dx, y + dy, z + dz), ()):
                    if math.dist(vertices[k], p) <= WELD_MM:
                        return k
    return -1


def _degenerate(vertices, triangle) -> bool:
    """The Engine's test: |cross|^2 <= (1e-12 longest^2)^2."""
    a, b, c = (vertices[i] for i in triangle)
    ab, ac, bc = _sub(b, a), _sub(c, a), _sub(c, b)
    cross = _cross(ab, ac)
    longest = max(_dot(ab, ab), _dot(ac, ac), _dot(bc, bc))
    return _dot(cross, cross) <= (1e-12 * longest) ** 2


def _clean(vertices, triangles) -> list[tuple[int, int, int]]:
    """Drop triangles that welding collapsed; remove slivers (no area: a corner on the opposite edge) by flipping
    their longest edge with the neighbour across it."""
    tris: list[tuple[int, int, int] | None] = [t for t in triangles if len(set(t)) == 3]
    across: dict[tuple[int, int], int] = {}
    for k, t in enumerate(tris):
        for edge in _edges(t):
            across[edge] = k
    pending = [k for k, t in enumerate(tris) if _degenerate(vertices, t)]
    for _ in range(8 * len(pending)):
        if not pending:
            break
        i = pending.pop()
        sliver = tris[i]
        if sliver is None or not _degenerate(vertices, sliver):
            continue
        a, b, c = sliver
        # the longest edge p -> q of the sliver and its third corner r, which lies on that edge
        p, q, r = max(((a, b, c), (b, c, a), (c, a, b)), key=lambda e: math.dist(vertices[e[0]], vertices[e[1]]))
        j = across.get((q, p))
        neighbour = tris[j] if j is not None and j != i else None
        if j is None or neighbour is None:
            continue
        s = next(v for v in neighbour if v not in (p, q))
        for k in (i, j):
            for edge in _edges(tris[k]):
                if across.get(edge) == k:
                    del across[edge]
        if s == r:  # two slivers on the same corners close on each other: drop both
            tris[i] = tris[j] = None
            continue
        # the quadrilateral p, s, q, r cut along r - s
        tris[i], tris[j] = (p, s, r), (s, q, r)
        for k in (i, j):
            for edge in _edges(tris[k]):
                across[edge] = k
            pending.append(k)
    return [t for t in tris if t is not None]


def _edges(t):
    return ((t[0], t[1]), (t[1], t[2]), (t[2], t[0]))


def _compact(vertices, triangles):
    used = sorted({v for t in triangles for v in t})
    new = {old: k for k, old in enumerate(used)}
    return [vertices[v] for v in used], [(new[a], new[b], new[c]) for a, b, c in triangles]


def _mesh_problem(vertices, triangles) -> str | None:
    """Why the mesh does not bound a solid (open or non-manifold edge, inconsistent orientation, sliver, inward), or
    ``None``."""
    directed: dict[tuple[int, int], int] = {}
    for t in triangles:
        for edge in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            if edge in directed:
                return f"edge {edge[0]}-{edge[1]} is run twice in one direction (non-manifold or flipped facets)"
            directed[edge] = 1
    for a, b in directed:
        if (b, a) not in directed:
            return f"edge {a}-{b} belongs to one facet only (open surface)"
    for k, t in enumerate(triangles):
        if _degenerate(vertices, t):
            return f"triangle {k} has no area"
    volume = sum(_dot(vertices[a], _cross(vertices[b], vertices[c])) for a, b, c in triangles) / 6.0
    if volume <= 0:
        return "the facets face inward (the enclosed volume is not positive)"
    return None


class _Distance:
    """Distance from points to the (untrimmed) surface of a face: closed forms for analytic surfaces, a projection
    seeded near the point otherwise."""

    def __init__(self, face, adaptor):
        self.kind = _SOURCE_TYPES.get(adaptor.GetType().name.removeprefix("GeomAbs_"), "OTHER")
        self.adaptor = adaptor
        self.face = face
        self._projector = None
        if self.kind == "PLANE":
            plane = adaptor.Plane()
            self.origin, self.axis = _xyz(plane.Location()), _xyz(plane.Axis().Direction())
        elif self.kind in ("SPHERE", "CYLINDER"):
            surface = adaptor.Sphere() if self.kind == "SPHERE" else adaptor.Cylinder()
            self.origin, self.axis, self.radius = (_xyz(surface.Location()), _xyz(surface.Position().Direction()),
                                                   surface.Radius())
        elif self.kind == "CONE":
            cone = adaptor.Cone()
            self.origin, self.axis, self.angle = _xyz(cone.Apex()), _xyz(cone.Axis().Direction()), cone.SemiAngle()
        elif self.kind == "TORUS":
            torus = adaptor.Torus()
            self.origin, self.axis = _xyz(torus.Location()), _xyz(torus.Axis().Direction())
            self.radius, self.minor = torus.MajorRadius(), torus.MinorRadius()

    def __call__(self, p: model.Vec3, seed: tuple[float, float] | None) -> float:
        """The distance from ``p``; ``seed``: face parameters near ``p``'s projection (``None``: unknown)."""
        if self.kind not in ("PLANE", "SPHERE", "CYLINDER", "CONE", "TORUS"):
            return self._projected(p, seed)
        d = _sub(p, self.origin)
        if self.kind == "PLANE":
            return abs(_dot(d, self.axis))
        if self.kind == "SPHERE":
            return abs(math.sqrt(_dot(d, d)) - self.radius)
        h = _dot(d, self.axis)
        rho = math.sqrt(max(_dot(d, d) - h * h, 0.0))
        if self.kind == "CYLINDER":
            return abs(rho - self.radius)
        if self.kind == "CONE":
            # distance in the meridian half-plane to the generator line through the apex
            return abs(rho * math.cos(self.angle) - abs(h) * math.sin(abs(self.angle)))
        return abs(math.hypot(rho - self.radius, h) - self.minor)

    def _projected(self, p: model.Vec3, seed: tuple[float, float] | None) -> float:
        from OCP.BRep import BRep_Tool
        from OCP.ShapeAnalysis import ShapeAnalysis_Surface
        from OCP.gp import gp_Pnt, gp_Pnt2d

        if self._projector is None:
            self._projector = ShapeAnalysis_Surface(BRep_Tool.Surface_s(self.face))
        if seed is None:
            self._projector.ValueOfUV(gp_Pnt(*p), 1e-9)
        else:  # Newton from the seed; a global search when that lands farther than 1 mm
            self._projector.NextValueOfUV(gp_Pnt2d(*seed), gp_Pnt(*p), 1e-9, 1.0)
        return self._projector.Gap()


def _deviation(raw: _RawMesh) -> float:
    """The largest distance from a triangle's centroid or edge midpoint to the face it was cut from."""
    worst = 0.0
    for triangle, owner in zip(raw.triangles, raw.owners):
        distance = raw.distances[owner]
        a, b, c = (raw.points[k] for k in triangle)
        ua, ub, uc = (raw.uvs[k] for k in triangle)
        for wa, wb, wc_ in ((0.5, 0.5, 0.0), (0.0, 0.5, 0.5), (0.5, 0.0, 0.5), (1 / 3, 1 / 3, 1 / 3)):
            point = (wa * a[0] + wb * b[0] + wc_ * c[0], wa * a[1] + wb * b[1] + wc_ * c[1],
                     wa * a[2] + wb * b[2] + wc_ * c[2])
            seed = None
            if ua is not None and ub is not None and uc is not None:
                seed = (wa * ua[0] + wb * ub[0] + wc_ * uc[0], wa * ua[1] + wb * ub[1] + wc_ * uc[1])
            worst = max(worst, distance(point, seed))
    return worst


# --------------------------------------------------------------------------------------------------
# Vectors


def _add(a, b) -> model.Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a, b) -> model.Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _neg(a) -> model.Vec3:
    return (-a[0], -a[1], -a[2])


def _scale(a, s: float) -> model.Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b) -> model.Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a) -> model.Vec3:
    length = math.sqrt(_dot(a, a))
    return _scale(a, 1.0 / length) if length else (0.0, 0.0, 0.0)


