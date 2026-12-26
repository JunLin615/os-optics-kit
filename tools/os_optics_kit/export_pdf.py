"""A PDF of a Markdown document the kit writes (``export manufacturing --pdf``), typeset with matplotlib: the ``plot`` extra.

The document is the export's own Markdown, read line by line: ``#`` and ``##`` headings, paragraphs, ``- `` items and
tables (``| a | b |`` rows; the ``| --- |`` rule is dropped). Every text is set in one monospaced font, DejaVu Sans Mono,
which matplotlib ships, on A4 landscape pages: a column is as wide as its longest cell, the widest ones are narrowed
until the table fits the page, and a cell that is too long wraps inside its column. A table that runs over a page goes
on with its header repeated. Nothing is left out: every character of the Markdown, less its markup, is on a page.

A character the font does not hold (a Chinese glass name, say) is printed as ``?`` and returned in ``replaced``; the
export lists it in its loss log. The same document gives the same bytes on every platform: the PDF has no creation
date, producer or creator, and the fonts are embedded from matplotlib's own files (TrueType, so the text can be
selected and searched).
"""

from __future__ import annotations

import io
import re
import textwrap
from dataclasses import dataclass
from typing import Any, Iterable

from . import _engine, workflow_common as wc

FONT = "DejaVu Sans Mono"
#: A4 landscape, in inches, and the margins in points.
PAGE_IN = (11.69, 8.27)
MARGIN_PT = 36.0
#: Text sizes in points: body (tables, paragraphs), ``##`` and ``#`` headings, the footer.
SIZES = {"body": 7.0, "h2": 9.0, "h1": 11.0, "footer": 6.0}
LEADING = 1.3
#: The narrowest a table column is made (characters).
MIN_COLUMN = 4
GAP = " | "


def check_available() -> None:
    """Refuse before any output is written when matplotlib (the ``plot`` extra) is not installed."""

    try:
        import matplotlib  # noqa: F401
    except ImportError:
        raise wc.WorkflowError("PLOT_EXTRA_MISSING", "--pdf typesets the table with matplotlib, which is not installed: "
                               f'python -m pip install "{_engine.PLOT_EXTRA}"',
                               recovery=f'python -m pip install "{_engine.PLOT_EXTRA}"') from None


@dataclass(frozen=True)
class Line:
    """One printed line: its text, its style (``body``, ``bold``, ``h1``, ``h2``) and the space before it in lines."""

    text: str
    style: str = "body"
    space_before: float = 0.0


def _cells(row: str) -> list[str]:
    """The cells of a Markdown table row as the kit writes it (``\\|`` and ``\\\\`` escaped)."""

    cells, cell, escaped = [], [], False
    for char in row.strip()[1:]:
        if escaped:
            cell.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "|":
            cells.append("".join(cell).strip())
            cell = []
        else:
            cell.append(char)
    return [c.replace("`", "") for c in cells]


def _plain(text: str) -> str:
    """Text without its inline markup: code spans lose their backticks, escapes their backslash."""

    return re.sub(r"\\(.)", r"\1", text.replace("`", ""))


def _wrap(text: str, width: int, indent: str = "") -> list[str]:
    return textwrap.wrap(text, width=width, subsequent_indent=indent, break_long_words=True, break_on_hyphens=False,
                         drop_whitespace=True) or [""]


def _widths(rows: list[list[str]], width: int) -> list[int]:
    """Column widths: each column's longest cell, the widest narrowed one character at a time until the row fits."""

    count = max(len(r) for r in rows)
    widths = [max(max((len(r[i]) for r in rows if i < len(r)), default=0), 1) for i in range(count)]
    room = width - len(GAP) * (count - 1)
    while sum(widths) > room:
        widest = max(range(count), key=lambda i: (widths[i], -i))
        if widths[widest] <= MIN_COLUMN:
            break
        widths[widest] -= 1
    return widths


def _table_lines(rows: list[list[str]], width: int) -> list[list[Line]]:
    """A table as blocks of lines, one per row (a row's lines stay on one page); the first block is the header and
    its rule."""

    widths = _widths(rows, width)
    blocks = []
    for number, row in enumerate(rows):
        cells = [_wrap(row[i] if i < len(row) else "", w) for i, w in enumerate(widths)]
        height = max(len(c) for c in cells)
        style = "bold" if number == 0 else "body"
        lines = [Line(GAP.join(c[k].ljust(w) if k < len(c) else " " * w for c, w in zip(cells, widths)).rstrip(), style)
                 for k in range(height)]
        if number == 0:
            lines.append(Line("-" * (sum(widths) + len(GAP) * (len(widths) - 1))))
        blocks.append(lines)
    return blocks


def layout(markdown: str, width: int) -> list[Any]:
    """The document as a list of items: a ``Line`` list (a block kept on one page) or ``("table", blocks)``."""

    items: list[Any] = []
    table: list[list[str]] = []
    paragraph: list[str] = []
    space = 0.0

    def flush() -> None:
        nonlocal space
        if paragraph:
            items.append([Line(text, space_before=space if i == 0 else 0) for i, text in
                          enumerate(_wrap(_plain(" ".join(paragraph)), width))])
            paragraph.clear()
            space = 0.0
        if table:
            items.append(("table", space, _table_lines(table, width)))
            table.clear()
            space = 0.0

    for raw in markdown.splitlines():
        line = raw.rstrip()
        if line.startswith("|"):
            if paragraph:
                flush()
            if not re.fullmatch(r"\|( *:?-+:? *\|)+", line):
                table.append(_cells(line))
            continue
        if table:
            flush()
        if not line:
            flush()
            space = 0.6
        elif line.startswith("#"):
            flush()
            level = len(line) - len(line.lstrip("#"))
            items.append([Line(_plain(line[level:].strip()), "h1" if level == 1 else "h2", space_before=0.8)])
            space = 0.3
        elif line.startswith("- "):
            flush()
            items.append([Line(text, space_before=space if i == 0 else 0)
                          for i, text in enumerate(_wrap("- " + _plain(line[2:]), width, "  "))])
            space = 0.0
        else:
            paragraph.append(line)
    flush()
    return items


def _height(line: Line) -> float:
    size = SIZES.get(line.style, SIZES["body"])
    return (line.space_before * SIZES["body"] + size) * LEADING


def paginate(items: list[Any], height: float) -> list[list[Line]]:
    """Lines on pages of ``height`` points: a block stays on one page where it fits; a table's header comes again on
    each page it runs onto."""

    pages: list[list[Line]] = [[]]
    used = 0.0

    def place(block: list[Line]) -> None:
        nonlocal used
        needed = sum(_height(line) for line in block)
        if used and used + needed > height:
            pages.append([])
            used = 0.0
        for line in block:
            if not pages[-1] and line.space_before:  # no space at the top of a page
                line = Line(line.text, line.style)
            pages[-1].append(line)
            used += _height(line)

    for item in items:
        if isinstance(item, tuple):
            _, space, blocks = item
            header = blocks[0]
            first = [Line(header[0].text, header[0].style, space), *header[1:]]
            place(first + (blocks[1] if len(blocks) > 1 else []))
            for block in blocks[2:]:
                before = len(pages)
                place(block)
                if len(pages) != before:  # the row went to a new page: the header comes first
                    pages[-1][:0] = header
                    used += sum(_height(line) for line in header)
        else:
            place(item)
    return [page for page in pages if page]


def _charmap(bold: bool) -> frozenset[int]:
    from matplotlib import font_manager, ft2font

    path = font_manager.findfont(font_manager.FontProperties(family=FONT, weight="bold" if bold else "normal"),
                                 fallback_to_default=False)
    return frozenset(ft2font.FT2Font(path).get_charmap())


def _printable(text: str, held: frozenset[int], replaced: set[str]) -> str:
    out = []
    for char in text:
        if ord(char) in held or char == " ":
            out.append(char)
        else:
            replaced.add(char)
            out.append("?")
    return "".join(out)


def _advance() -> float:
    """The advance of one character of the font, in ems (every glyph of a monospaced font has the same)."""

    from matplotlib import font_manager, ft2font

    font = ft2font.FT2Font(font_manager.findfont(font_manager.FontProperties(family=FONT), fallback_to_default=False))
    font.set_size(1000, 72)
    return font.load_char(ord("M")).linearHoriAdvance / 65536 / 1000


def pdf_bytes(markdown: str, title: str) -> tuple[bytes, list[str]]:
    """The PDF of ``markdown`` and the characters it printed as ``?`` (sorted). ``title`` is the footer's left text."""

    import matplotlib
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.figure import Figure

    width_pt, height_pt = PAGE_IN[0] * 72, PAGE_IN[1] * 72
    columns = int((width_pt - 2 * MARGIN_PT) / (SIZES["body"] * _advance()))
    footer = SIZES["footer"] * LEADING * 2
    pages = paginate(layout(markdown, columns), height_pt - 2 * MARGIN_PT - footer)
    held = {False: _charmap(False), True: _charmap(True)}
    replaced: set[str] = set()
    buffer = io.BytesIO()
    with matplotlib.rc_context({"pdf.fonttype": 42, "pdf.compression": 6, "font.family": FONT}):
        with PdfPages(buffer, metadata={"Creator": None, "Producer": None, "CreationDate": None}) as document:
            for number, lines in enumerate(pages, start=1):
                figure = Figure(figsize=PAGE_IN)
                y = height_pt - MARGIN_PT
                for line in lines:
                    bold = line.style != "body"
                    size = SIZES.get(line.style, SIZES["body"])
                    y -= line.space_before * SIZES["body"] * LEADING
                    figure.text(MARGIN_PT / width_pt, y / height_pt, _printable(line.text, held[bold], replaced),
                                fontsize=size, fontweight="bold" if bold else "normal", va="top", ha="left")
                    y -= size * LEADING
                for text, x, align in ((_printable(title, held[False], replaced), MARGIN_PT, "left"),
                                       (f"{number} / {len(pages)}", width_pt - MARGIN_PT, "right")):
                    figure.text(x / width_pt, MARGIN_PT / height_pt, text, fontsize=SIZES["footer"], va="bottom",
                                ha=align)
                document.savefig(figure)
    return buffer.getvalue(), sorted(replaced)


def page_count(data: bytes) -> int:
    """The pages of a PDF this module wrote."""

    return len(re.findall(rb"/Type /Page\b(?!s)", data))


def replaced_entry(replaced: Iterable[str], name: str) -> dict:
    """The loss-log entry of characters printed as ``?``."""

    chars = list(replaced)
    shown = ", ".join(f"{c!r} (U+{ord(c):04X})" for c in chars[:10]) + (f" and {len(chars) - 10} more" if len(chars) > 10 else "")
    return {"source": "kit", "code": "PDF_CHARACTER_REPLACED", "status": "DEGRADED", "where": name, "field": None,
            "detail": f"{name} prints {shown} as ?: the font {FONT} does not hold them. The Markdown, CSV and JSON files "
                      "keep them."}
