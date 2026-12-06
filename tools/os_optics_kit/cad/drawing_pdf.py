"""A small, dependency-free, byte-deterministic PDF writer for the lens part drawing (``lens_drawing``).

The page is drawn in paper millimetres with the origin at the lower left corner (y up). Text uses the PDF base-14
fonts without embedding: Helvetica and Helvetica-Bold with the WinAnsi encoding (the Windows-1252 characters, so
``Ø ± ° µ ×`` print and a text extractor such as ``pdftotext`` reads them back) and Symbol for the Greek letters
U+0391..U+03C9 that the Symbol font has (not the accented ones) and the signs ``∞ ≤ ≥ ≈ ≠ √ − → ∅ ′ ″ ⊥ ∠``. Any
other character prints as ``?`` (``can_print`` states which ones do).

Text sizes are ISO 3098 nominal heights: the height of the capital letters, not the font's em size (Helvetica's
capitals are 0.718 em high). Widths come from the fonts' Adobe metrics, so ``text_width`` measures what a viewer draws.

The output holds no date, no random ``/ID`` and no machine path, and the content stream is not compressed (zlib
implementations differ in their output), so the same drawing gives the same bytes on every platform.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:  # pragma: no cover
    from .lens_drawing import Sheet

Point = tuple[float, float]

#: PDF points per millimetre
PT_PER_MM = 72.0 / 25.4
#: Helvetica's capital height in em: a text of ISO height ``h`` mm is set at ``h / CAP_HEIGHT`` mm
CAP_HEIGHT = 0.718
#: Helvetica's descender (below the baseline) in em
DESCENDER = 0.207

# Adobe Helvetica and Helvetica-Bold advance widths (1/1000 em) of the Windows-1252 bytes 32..255 (0: no character).
_HELVETICA = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556,
    556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833,
    722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556,
    556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334,
    260, 334, 584, 0, 556, 0, 222, 556, 333, 1000, 556, 556, 333, 1000, 667, 333, 1000, 0, 611, 0, 0, 222, 222, 333,
    333, 350, 556, 1000, 333, 1000, 500, 333, 944, 0, 500, 667, 278, 333, 556, 556, 556, 556, 260, 556, 333, 737, 370,
    556, 584, 333, 737, 333, 400, 584, 333, 333, 333, 556, 537, 278, 333, 333, 365, 556, 834, 834, 834, 611, 667, 667,
    667, 667, 667, 667, 1000, 722, 667, 667, 667, 667, 278, 278, 278, 278, 722, 722, 778, 778, 778, 778, 778, 584, 778,
    722, 722, 722, 722, 667, 667, 611, 556, 556, 556, 556, 556, 556, 889, 500, 556, 556, 556, 556, 278, 278, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 584, 611, 556, 556, 556, 556, 500, 556, 500)
_HELVETICA_BOLD = (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556,
    556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833,
    722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556, 611,
    556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389,
    280, 389, 584, 0, 556, 0, 278, 556, 500, 1000, 556, 556, 333, 1000, 667, 333, 1000, 0, 611, 0, 0, 278, 278, 500,
    500, 350, 556, 1000, 333, 1000, 556, 333, 944, 0, 500, 667, 278, 333, 556, 556, 556, 556, 280, 556, 333, 737, 370,
    556, 584, 333, 737, 333, 400, 584, 333, 333, 333, 611, 556, 278, 333, 333, 365, 556, 834, 834, 834, 611, 722, 722,
    722, 722, 722, 722, 1000, 722, 667, 667, 667, 667, 278, 278, 278, 278, 722, 722, 778, 778, 778, 778, 778, 584, 778,
    722, 722, 722, 722, 667, 667, 611, 556, 556, 556, 556, 556, 556, 889, 556, 556, 556, 556, 556, 278, 278, 278, 278,
    611, 611, 611, 611, 611, 611, 611, 584, 611, 611, 611, 611, 611, 556, 611, 556)
# Greek letters and a few signs -> (Symbol font code, advance width), from Adobe's Symbol metrics.
_SYMBOL = {
    0x391: (65, 722), 0x392: (66, 667), 0x393: (71, 603), 0x394: (68, 612), 0x395: (69, 611), 0x396: (90, 611),
    0x397: (72, 722), 0x398: (81, 741), 0x399: (73, 333), 0x39A: (75, 722), 0x39B: (76, 686), 0x39C: (77, 889),
    0x39D: (78, 722), 0x39E: (88, 645), 0x39F: (79, 722), 0x3A0: (80, 768), 0x3A1: (82, 556), 0x3A3: (83, 592),
    0x3A4: (84, 611), 0x3A5: (85, 690), 0x3A6: (70, 763), 0x3A7: (67, 722), 0x3A8: (89, 795), 0x3A9: (87, 768),
    0x3B1: (97, 631), 0x3B2: (98, 549), 0x3B3: (103, 411), 0x3B4: (100, 494), 0x3B5: (101, 439), 0x3B6: (122, 494),
    0x3B7: (104, 603), 0x3B8: (113, 521), 0x3B9: (105, 329), 0x3BA: (107, 549), 0x3BB: (108, 549), 0x3BC: (109, 576),
    0x3BD: (110, 521), 0x3BE: (120, 493), 0x3BF: (111, 549), 0x3C0: (112, 549), 0x3C1: (114, 549), 0x3C2: (86, 439),
    0x3C3: (115, 603), 0x3C4: (116, 439), 0x3C5: (117, 576), 0x3C6: (102, 521), 0x3C7: (99, 549), 0x3C8: (121, 686),
    0x3C9: (119, 686),
    # a few mathematical signs of the Symbol font: ∞ ≤ ≥ ≈ ≠ √ − → ∅ ′ ″ ⊥ ∠
    0x221E: (165, 713), 0x2264: (163, 549), 0x2265: (179, 549), 0x2248: (187, 549), 0x2260: (185, 549),
    0x221A: (214, 549), 0x2212: (45, 549), 0x2192: (174, 987), 0x2205: (198, 823), 0x2032: (162, 247),
    0x2033: (178, 411), 0x22A5: (94, 658), 0x2220: (208, 768)}
_FONTS = {False: "F1", True: "F2"}
_SYMBOL_FONT = "F3"


def _winansi(ch: str) -> int | None:
    """The Windows-1252 byte of a character Helvetica prints, else ``None``."""

    try:
        code = ch.encode("cp1252")[0]
    except UnicodeEncodeError:
        return None
    return code if code >= 32 and _HELVETICA[code - 32] else None


def can_print(ch: str) -> bool:
    """Whether the writer prints the character (Windows-1252 text, or a Greek letter or sign of the Symbol font)."""

    return _winansi(ch) is not None or ord(ch) in _SYMBOL


def printable(text: str) -> str:
    """The text with every character the PDF cannot print replaced by ``?`` (line breaks and tabs become spaces)."""

    text = text.replace("\r\n", " ").replace("\n", " ").replace("\t", " ")
    return "".join(ch if can_print(ch) else "?" for ch in text)


def _runs(text: str, bold: bool) -> list[tuple[str, bytes, int]]:
    """The text as runs of (font, encoded bytes, width in 1/1000 em)."""

    runs: list[tuple[str, bytes, int]] = []
    widths = _HELVETICA_BOLD if bold else _HELVETICA
    for ch in printable(text):
        code = _winansi(ch)
        if code is not None:
            font, byte, width = _FONTS[bold], code, widths[code - 32]
        else:
            font, (byte, width) = _SYMBOL_FONT, _SYMBOL[ord(ch)]
        if runs and runs[-1][0] == font:
            last = runs[-1]
            runs[-1] = (font, last[1] + bytes([byte]), last[2] + width)
        else:
            runs.append((font, bytes([byte]), width))
    return runs


def font_size(height: float) -> float:
    """The em size (mm) of a text whose capitals are ``height`` mm high."""

    return height / CAP_HEIGHT


def text_width(text: str, height: float, bold: bool = False) -> float:
    """The advance width (mm) of a single-line text of ISO height ``height`` (capital height, mm)."""

    return sum(width for _, _, width in _runs(text, bold)) / 1000.0 * font_size(height)


def _num(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _string(data: bytes) -> str:
    out = []
    for byte in data:
        ch = chr(byte)
        if ch in "()\\":
            out.append("\\" + ch)
        elif 32 <= byte < 127:
            out.append(ch)
        else:
            out.append(f"\\{byte:03o}")
    return "(" + "".join(out) + ")"


def _arc_points(center: Point, radius: float, start_deg: float,
                end_deg: float) -> list[tuple[Point, Point, Point, Point]]:
    """Cubic Bezier segments (each ``(p0, c1, c2, p3)``) of a counter-clockwise arc, at most 45 degrees each."""

    sweep = (end_deg - start_deg) % 360.0 or 360.0
    count = max(1, math.ceil(sweep / 45.0))
    step = math.radians(sweep / count)
    k = 4.0 / 3.0 * math.tan(step / 4.0)
    cx, cy = center
    segments: list[tuple[Point, Point, Point, Point]] = []
    for i in range(count):
        a0 = math.radians(start_deg) + i * step
        a1 = a0 + step
        p0 = (cx + radius * math.cos(a0), cy + radius * math.sin(a0))
        p3 = (cx + radius * math.cos(a1), cy + radius * math.sin(a1))
        c1 = (p0[0] - k * radius * math.sin(a0), p0[1] + k * radius * math.cos(a0))
        c2 = (p3[0] + k * radius * math.sin(a1), p3[1] - k * radius * math.cos(a1))
        segments.append((p0, c1, c2, p3))
    return segments


class PdfCanvas:
    """One PDF page in paper millimetres (origin lower left, y up), drawn in call order."""

    def __init__(self, width_mm: float, height_mm: float) -> None:
        self.width = width_mm
        self.height = height_mm
        self._ops: list[str] = []
        self._state: tuple[float, tuple[float, ...], float, float] | None = None

    def _p(self, point: Point) -> str:
        return f"{_num(point[0] * PT_PER_MM)} {_num(point[1] * PT_PER_MM)}"

    def _stroke_state(self, width: float, dash: Sequence[float], gray: float) -> None:
        state = (width, tuple(dash), gray, gray)
        if state == self._state:
            return
        self._state = state
        pattern = " ".join(_num(d * PT_PER_MM) for d in dash)
        self._ops.append(f"{_num(width * PT_PER_MM)} w [{pattern}] 0 d {_num(gray)} G {_num(gray)} g")

    def polyline(self, points: Sequence[Point], *, width: float, dash: Sequence[float] = (), gray: float = 0.0,
                 closed: bool = False) -> None:
        if len(points) < 2:
            return
        self._stroke_state(width, dash, gray)
        path = [f"{self._p(points[0])} m"] + [f"{self._p(p)} l" for p in points[1:]]
        self._ops.append(" ".join(path) + (" s" if closed else " S"))

    def arc(self, center: Point, radius: float, start_deg: float, end_deg: float, *, width: float,
            dash: Sequence[float] = (), gray: float = 0.0) -> None:
        self._stroke_state(width, dash, gray)
        segments = _arc_points(center, radius, start_deg, end_deg)
        path = [f"{self._p(segments[0][0])} m"]
        path += [f"{self._p(c1)} {self._p(c2)} {self._p(p3)} c" for _, c1, c2, p3 in segments]
        self._ops.append(" ".join(path) + " S")

    def fill(self, points: Sequence[Point], *, gray: float = 0.0) -> None:
        if len(points) < 3:
            return
        self._stroke_state(0.0, (), gray)
        path = [f"{self._p(points[0])} m"] + [f"{self._p(p)} l" for p in points[1:]]
        self._ops.append(" ".join(path) + " h f")

    def hatch(self, boundary: Sequence[Point], *, angle_deg: float, spacing: float, width: float,
              gray: float = 0.0) -> None:
        """Parallel lines at ``angle_deg`` every ``spacing`` mm (on a sheet-fixed grid) clipped to the polygon."""

        if len(boundary) < 3:
            return
        a = math.radians(angle_deg)
        d = (math.cos(a), math.sin(a))
        n = (-d[1], d[0])
        offsets = [p[0] * n[0] + p[1] * n[1] for p in boundary]
        along = [p[0] * d[0] + p[1] * d[1] for p in boundary]
        lo, hi = min(along) - 1.0, max(along) + 1.0
        first, last = math.floor(min(offsets) / spacing), math.ceil(max(offsets) / spacing)
        self._ops.append("q " + " ".join([f"{self._p(boundary[0])} m"] + [f"{self._p(p)} l" for p in boundary[1:]])
                         + " h W n")
        self._state = None
        self._stroke_state(width, (), gray)
        lines = []
        for i in range(first, last + 1):
            o = i * spacing
            p0 = (n[0] * o + d[0] * lo, n[1] * o + d[1] * lo)
            p1 = (n[0] * o + d[0] * hi, n[1] * o + d[1] * hi)
            lines.append(f"{self._p(p0)} m {self._p(p1)} l")
        self._ops.append(" ".join(lines) + " S Q")
        self._state = None

    def text(self, position: Point, text: str, *, height: float, bold: bool = False, align: str = "left",
             rotation: float = 0.0, gray: float = 0.0) -> None:
        """A single line whose baseline starts (``left``), centres (``center``) or ends (``right``) at ``position``,
        turned counter-clockwise by ``rotation`` degrees about it."""

        runs = _runs(text, bold)
        if not runs:
            return
        size = font_size(height)
        width = sum(w for _, _, w in runs) / 1000.0 * size
        shift = {"left": 0.0, "center": -0.5 * width, "right": -width}[align]
        a = math.radians(rotation)
        c, s = math.cos(a), math.sin(a)
        if abs(c) < 1e-12:
            c = 0.0
        if abs(s) < 1e-12:
            s = 0.0
        x = position[0] + shift * c
        y = position[1] + shift * s
        self._stroke_state(0.0, (), gray)
        parts = [f"BT {_num(c)} {_num(s)} {_num(-s)} {_num(c)} {self._p((x, y))} Tm"]
        for font, data, _ in runs:
            parts.append(f"/{font} {_num(size * PT_PER_MM)} Tf {_string(data)} Tj")
        parts.append("ET")
        self._ops.append(" ".join(parts))

    def to_bytes(self, *, title: str = "") -> bytes:
        """The PDF file: one page, the three base-14 fonts, no date and no ``/ID``."""

        content = ("\n".join(self._ops) + "\n").encode("latin-1")
        width, height = _num(self.width * PT_PER_MM), _num(self.height * PT_PER_MM)
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] /Contents 4 0 R "
             "/Resources << /Font << /F1 5 0 R /F2 6 0 R /F3 7 0 R >> >> >>").encode("ascii"),
            b"<< /Length " + str(len(content)).encode("ascii") + b" >>\nstream\n" + content + b"endstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Symbol >>",
            (b"<< /Title " + _string(printable(title).encode("cp1252", "replace")).encode("ascii")
             + b" /Producer (os-optics-kit) >>"),
        ]
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for number, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
        for offset in offsets:
            out += f"{offset:010d} 00000 n \n".encode("ascii")
        out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info {len(objects)} 0 R >>\n"
                f"startxref\n{xref}\n%%EOF\n").encode("ascii")
        return bytes(out)


def render(sheet: Sheet) -> bytes:
    """The PDF of a drawing model (``lens_drawing.Sheet``)."""

    from . import lens_drawing as ld

    canvas = PdfCanvas(sheet.width, sheet.height)

    def draw(item: ld.Primitive, transform: ld.Transform) -> None:
        if isinstance(item, ld.Polyline):
            style = ld.LAYER_STYLES[item.layer]
            canvas.polyline([transform(p) for p in item.points], width=item.width or style.width,
                            dash=style.dash, gray=style.gray, closed=item.closed)
        elif isinstance(item, ld.Arc):
            style = ld.LAYER_STYLES[item.layer]
            scale = transform.scale
            canvas.arc(transform(item.center), item.radius * scale, item.start_deg, item.end_deg,
                       width=style.width, dash=style.dash, gray=style.gray)
        elif isinstance(item, ld.Fill):
            canvas.fill([transform(p) for p in item.points], gray=item.gray)
        elif isinstance(item, ld.Hatch):
            style = ld.LAYER_STYLES[item.layer]
            canvas.hatch([transform(p) for p in item.boundary], angle_deg=item.angle_deg, spacing=item.spacing,
                         width=style.width, gray=style.gray)
        elif isinstance(item, ld.Text):
            canvas.text(transform(item.position), item.text, height=item.height, bold=item.bold, align=item.align,
                        rotation=item.rotation, gray=item.gray)
        else:  # pragma: no cover - the model has no other primitive
            raise TypeError(f"unknown drawing primitive {type(item).__name__}")

    paper = ld.Transform.identity()
    for item in sheet.underlay:
        draw(item, paper)
    for view in sheet.views:
        for item in view.geometry:
            draw(item, view.transform)
        for annotation in view.annotations:
            for item in annotation.graphics:
                draw(item, paper)
    for item in sheet.items:
        draw(item, paper)
    return canvas.to_bytes(title=sheet.title)
