"""A small ``.xlsx`` writer for tables: text and number cells, one bold header row per sheet, nothing else.

It uses the standard library only, so a spreadsheet needs no extra package, and the same tables give the same bytes on
every platform (no dates, uncompressed parts). A number is stored with the digits it is given; a spreadsheet program
shows and computes with 15 of them.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
import io
import re
from xml.sax.saxutils import escape, quoteattr
import zipfile

_DATE = (1980, 1, 1, 0, 0, 0)
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml"
_NUMBER = re.compile(r"-?\d+(\.\d+)?([eE][+-]?\d+)?")
#: Characters XML 1.0 cannot hold.
_FORBIDDEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")

Sheet = tuple[str, Sequence[str], Sequence[Sequence[str]], Collection[str]]


def _column(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _cell(place: str, text: str, number: bool, style: int = 0) -> str:
    if not text:
        return ""
    if number and _NUMBER.fullmatch(text):
        return f'<c r="{place}"><v>{text}</v></c>'
    kept = escape(_FORBIDDEN.sub("\ufffd", text))
    return f'<c r="{place}" t="inlineStr"{" s=" + quoteattr(str(style)) if style else ""}><is><t xml:space="preserve">{kept}</t></is></c>'


def _sheet(columns: Sequence[str], rows: Sequence[Sequence[str]], numbers: Collection[str]) -> str:
    lines = ['<row r="1">' + "".join(_cell(f"{_column(i)}1", c, False, 1) for i, c in enumerate(columns)) + "</row>"]
    for n, row in enumerate(rows, 2):
        lines.append(f'<row r="{n}">' + "".join(
            _cell(f"{_column(i)}{n}", text, column in numbers) for i, (column, text) in enumerate(zip(columns, row)))
            + "</row>")
    return (f'{_XML}<worksheet xmlns="{_MAIN}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" '
            'topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetData>'
            + "".join(lines) + "</sheetData></worksheet>")


def workbook(sheets: Sequence[Sheet]) -> bytes:
    """The bytes of a workbook. A sheet is ``(name, columns, rows, numbers)``: every cell is a text, and a cell of a
    column named in ``numbers`` that reads as a decimal number is stored as one."""
    ids = range(1, len(sheets) + 1)
    parts = {
        "[Content_Types].xml": f'{_XML}<Types xmlns="{_PACKAGE}/content-types"><Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" '
        f'ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{_TYPE}.sheet.main+xml"/>'
        f'<Override PartName="/xl/styles.xml" ContentType="{_TYPE}.styles+xml"/>'
        + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{_TYPE}.worksheet+xml"/>' for i in ids)
        + "</Types>",
        "_rels/.rels": f'{_XML}<Relationships xmlns="{_PACKAGE}/relationships"><Relationship Id="rId1" '
        f'Type="{_RELS}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'{_XML}<workbook xmlns="{_MAIN}" xmlns:r="{_RELS}"><sheets>'
        + "".join(f'<sheet name={quoteattr(sheet[0])} sheetId="{i}" r:id="rId{i}"/>' for i, sheet in zip(ids, sheets))
        + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'{_XML}<Relationships xmlns="{_PACKAGE}/relationships">'
        + "".join(f'<Relationship Id="rId{i}" Type="{_RELS}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in ids)
        + f'<Relationship Id="rId{len(sheets) + 1}" Type="{_RELS}/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": f'{_XML}<styleSheet xmlns="{_MAIN}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/>'
        '</font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill '
        'patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1">'
        '<border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" '
        'fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" '
        'borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>',
        **{f"xl/worksheets/sheet{i}.xml": _sheet(*sheet[1:]) for i, sheet in zip(ids, sheets)},
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in parts.items():
            info = zipfile.ZipInfo(name, date_time=_DATE)
            info.create_system = 3  # the same bytes on Windows
            info.external_attr = 0o100644 << 16
            archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()
