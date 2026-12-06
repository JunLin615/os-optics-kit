"""The DXF writer of the lens part drawing (``lens_drawing``), through ``ezdxf`` (imported inside the functions).

The file is AutoCAD R2013 in millimetres (``$INSUNITS`` 4, ``$MEASUREMENT`` 1). The part is drawn in model space at
true size (1:1 mm): its section outline, hatching and axis, and its dimensions as real DIMENSION entities that measure
that geometry, each with the drawing's own text written out (the model's exact nominal and the specified tolerance, as
on the PDF), so no program that regenerates a dimension can round its nominal. The sheet (frame, title block, tables,
notes) is the same sheet as the PDF, scaled by 1/scale around the part, so plotting model space at the drawing's scale
gives the paper drawing. Dimension styles carry ``DIMSCALE`` = 1/scale, so dimension texts and arrows plot at their
paper size. Layers: OUTLINE, HATCH, CENTER, DIMENSION, TEXT, TABLE, FRAME, DRAFT (the quotation-draft watermark,
light gray and partly transparent). Text uses the style ``OS_OPTICS`` with Arial, whose widths are Helvetica's (the
widths the layout measured).

The output is byte-deterministic: ezdxf's fixed metadata option is set (and restored) around the write, and the
handles follow the drawing order.
"""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
import io
from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:  # pragma: no cover
    from .lens_drawing import Annotation, Primitive, Sheet, View

#: the drawing's text style and dimension style names
TEXT_STYLE = "OS_OPTICS"
DIM_STYLE = "OS_OPTICS"
#: the TrueType font CAD programs use for the text style (Helvetica's metrics)
FONT = "arial.ttf"
#: the centre line's linetype (the CENTER layer's dash pattern, paper mm; ``$LTSCALE`` = 1/scale)
CENTER_LINETYPE = "OS_CENTER"


@contextmanager
def _fixed_metadata() -> Iterator[None]:
    import ezdxf

    previous = ezdxf.options.write_fixed_meta_data_for_testing
    ezdxf.options.write_fixed_meta_data_for_testing = True
    try:
        yield
    finally:
        ezdxf.options.write_fixed_meta_data_for_testing = previous


def _decimals(text: str) -> int:
    return len(text.split(".", 1)[1]) if "." in text else 0


#: the most decimals a DIMENSION's DIMDEC and DIMTDEC can record (0 to 8); its text states every decimal
DIM_DECIMALS = 8


def _setup(doc: Any, scale: float) -> None:
    from . import lens_drawing as ld

    doc.header["$MEASUREMENT"] = 1
    doc.header["$LTSCALE"] = 1.0 / scale
    doc.header["$LUNITS"] = 2
    doc.header["$DIMDSEP"] = ord(".")
    dash = ld.LAYER_STYLES["CENTER"].dash
    doc.linetypes.add(CENTER_LINETYPE, pattern=[sum(dash)] + [d if i % 2 == 0 else -d for i, d in enumerate(dash)],
                      description="Center ____ _ ____ _")
    for name, style in ld.LAYER_STYLES.items():
        doc.layers.add(name, color=style.dxf_color, linetype=style.dxf_linetype, lineweight=style.dxf_lineweight)
    doc.styles.add(TEXT_STYLE, font=FONT)
    doc.dimstyles.add(DIM_STYLE, dxfattribs={
        "dimscale": 1.0 / scale, "dimlfac": 1.0, "dimtxt": ld.TEXT_HEIGHT, "dimasz": ld.ARROW, "dimblk": "",
        "dimexe": ld.EXTENSION, "dimexo": 0.0, "dimdle": 0.0, "dimgap": ld.TEXT_GAP, "dimtad": 1, "dimtih": 0,
        "dimtoh": 0, "dimtix": 0, "dimtmove": 0, "dimtfac": 1.0, "dimdsep": ord("."), "dimtxsty": TEXT_STYLE,
        "dimzin": 8, "dimtzin": 8, "dimdec": 4, "dimtdec": 4, "dimclrd": 256, "dimclre": 256, "dimclrt": 256,
        "dimlwd": -2, "dimlwe": -2})


class _Mapper:
    """Paper to DXF model space (paper / scale), and a view's part coordinates to model space (true size)."""

    def __init__(self, scale: float) -> None:
        self.scale = scale

    def paper(self, point: tuple[float, float]) -> tuple[float, float]:
        return _round(point[0] / self.scale), _round(point[1] / self.scale)

    def part(self, view: View, point: tuple[float, float]) -> tuple[float, float]:
        ox, oy = view.transform.origin
        return _round(ox / self.scale + point[0]), _round(oy / self.scale + point[1])


def _round(value: float) -> float:
    """Coordinates at 1e-9 mm: the last bits of the trigonometry behind them do not reach the file."""

    return round(value, 9) + 0.0


def _dxf_text(text: str) -> str:
    """A TEXT value: the characters the PDF prints (the same ``?`` for the others), ``%%`` kept literal and every ``^``
    written as the DXF literal caret ``^ `` (a bare ``^`` and the next character encode a control character:
    ``h^4`` would read ``h`` and a control code)."""

    from .drawing_pdf import printable

    return printable(text).replace("%%", "%%%%%%").replace("^", "^ ")


def _text(msp: Any, item: Any, mapper: _Mapper) -> None:
    from ezdxf.enums import TextEntityAlignment

    align = {"left": TextEntityAlignment.LEFT, "center": TextEntityAlignment.CENTER,
             "right": TextEntityAlignment.RIGHT}[item.align]
    attribs: dict[str, Any] = {"layer": item.layer, "height": item.height / mapper.scale, "style": TEXT_STYLE,
                               "rotation": item.rotation}
    if item.bold:
        attribs["width"] = 1.05
    text = msp.add_text(_dxf_text(item.text), dxfattribs=attribs)
    text.set_placement(mapper.paper(item.position), align=align)
    if item.gray > 0.5:
        # the draft watermark: light, and see-through where a CAD program plots transparency
        text.transparency = item.gray


def _primitive(msp: Any, item: Primitive, to: Any, scale: float, mapper: _Mapper) -> None:
    """Write one primitive; ``to`` maps its points to model space and ``scale`` is paper mm per model unit."""

    from . import lens_drawing as ld

    if isinstance(item, ld.Polyline):
        attribs: dict[str, Any] = {"layer": item.layer}
        if item.width is not None:
            attribs["lineweight"] = int(round(item.width * 100))
        msp.add_lwpolyline([to(p) for p in item.points], close=item.closed, dxfattribs=attribs)
    elif isinstance(item, ld.Arc):
        msp.add_arc(to(item.center), _round(item.radius), _round(item.start_deg), _round(item.end_deg),
                    dxfattribs={"layer": item.layer})
    elif isinstance(item, ld.Fill):
        hatch = msp.add_hatch(dxfattribs={"layer": item.layer})
        hatch.paths.add_polyline_path([to(p) for p in item.points], is_closed=True)
    elif isinstance(item, ld.Hatch):
        hatch = msp.add_hatch(dxfattribs={"layer": item.layer})
        # ANSI31: 45-degree lines every 3.175 units at scale 1; spacing on paper = item.spacing
        hatch.set_pattern_fill("ANSI31", scale=item.spacing / scale / 3.175, angle=item.angle_deg - 45.0)
        hatch.paths.add_polyline_path([to(p) for p in item.boundary], is_closed=True)
    elif isinstance(item, ld.Text):
        _text(msp, item, mapper)


def _dimension(msp: Any, view: View, annotation: Annotation, mapper: _Mapper) -> None:
    p1 = mapper.part(view, annotation.p1)
    p2 = mapper.part(view, annotation.p2)
    origin = mapper.part(view, (0.0, 0.0))
    if annotation.direction == "V":
        base = (origin[0] + annotation.line_at, p1[1])
        angle = 90.0
    else:
        base = (p1[0], origin[1] + annotation.line_at)
        angle = 0.0
    # The text is always written out, the drawing's own text (the PDF's): the model's exact nominal and the tolerance
    # as specified. A measured text ``<>`` would be formatted again by whatever regenerates the DIMENSION, with its
    # own reading of DIMDEC (ezdxf's regeneration ignores the entity's override and prints "5" for 5.000049), and a
    # regenerated nominal is a different limit. The entity still measures the true geometry, and its
    # overrides record the precision (DIMDEC, DIMTDEC, at most 8) and the tolerance (DIMTP, DIMTM) as data.
    # The text sits where the layout placed (and checked) it: DIMTMOVE 2 keeps a user text location without a leader.
    override: dict[str, Any] = {"dimdec": min(annotation.decimals, DIM_DECIMALS), "dimtol": 0, "dimtmove": 2}
    tolerance = annotation.tolerance
    body = _dxf_text(annotation.prefix + annotation.nominal)
    if tolerance is not None and tolerance.unit == "mm":
        override.update({"dimtp": tolerance.plus, "dimtm": tolerance.minus,
                         "dimtdec": min(max(_decimals(tolerance.plus_text), _decimals(tolerance.minus_text)),
                                        DIM_DECIMALS)})
        text = body + (f"±{tolerance.plus_text}" if tolerance.symmetric
                       else f"\\S+{tolerance.plus_text}^ -{tolerance.minus_text};")
    elif tolerance is not None:
        text = _dxf_text(annotation.text)
    else:
        text = body
    if annotation.reference:
        text = f"({text})"
    dim = msp.add_linear_dim(base=base, p1=p1, p2=p2, location=mapper.paper(_text_middle(annotation.label)),
                             angle=angle, text=text, dimstyle=DIM_STYLE, override=override,
                             dxfattribs={"layer": "DIMENSION"})
    dim.render()
    if annotation.text_line is not None:
        start, end = (mapper.paper(p) for p in annotation.text_line.points)
        msp.add_line(start, end, dxfattribs={"layer": "DIMENSION"})


def _text_middle(label: Any) -> tuple[float, float]:
    """The paper middle of a text line (half its capital height above the middle of its baseline): where a
    DIMENSION's middle-centred text goes."""

    import math

    width = label.width
    along = {"left": 0.5 * width, "center": 0.0, "right": -0.5 * width}[label.align]
    a = math.radians(label.rotation)
    c, s = math.cos(a), math.sin(a)
    up = 0.5 * label.height
    return label.position[0] + along * c - up * s, label.position[1] + along * s + up * c


def _leader(msp: Any, view: View, annotation: Annotation, mapper: _Mapper) -> None:
    points = [mapper.part(view, p) for p in annotation.points]
    msp.add_leader(points, dimstyle=DIM_STYLE, dxfattribs={"layer": "DIMENSION"})
    _text(msp, annotation.label, mapper)


def render(sheet: Sheet) -> bytes:
    """The DXF of a drawing model (``lens_drawing.Sheet``), audited: an audit error raises ``RuntimeError``."""

    import ezdxf

    with _fixed_metadata():
        doc = ezdxf.new("R2013", setup=False, units=ezdxf.units.MM)
        _setup(doc, sheet.scale)
        msp = doc.modelspace()
        mapper = _Mapper(sheet.scale)
        for item in sheet.underlay:
            _primitive(msp, item, mapper.paper, 1.0, mapper)
        for view in sheet.views:
            for item in view.geometry:
                _primitive(msp, item, lambda p, v=view: mapper.part(v, p), sheet.scale, mapper)
            for annotation in view.annotations:
                if annotation.kind == "LINEAR":
                    _dimension(msp, view, annotation, mapper)
                else:
                    _leader(msp, view, annotation, mapper)
        for item in sheet.items:
            _primitive(msp, item, mapper.paper, 1.0, mapper)
        auditor = doc.audit()
        if auditor.has_errors:
            raise RuntimeError(f"the DXF audit found {len(auditor.errors)} errors")
        # ezdxf registers the CLASS entries of the entity types in use in set order (hash-seed dependent): register
        # them now, in name order; the write keeps that order
        doc.classes.add_required_classes(doc.dxfversion)
        doc.classes.classes = OrderedDict(sorted(doc.classes.classes.items()))
        stream = io.StringIO()
        doc.write(stream)
    return stream.getvalue().replace("\r\n", "\n").encode("utf-8")

