"""Read, write and convert the surface form indication of an optical drawing: ISO 10110-5 ``3/A(B/C) RMSx < D; λ = E``.

This module uses the standard library only and knows nothing of the DFX checker or the drawings::

    form = parse_form("3/ 2(0.5)")
    form.irregularity.nanometres(form.wavelength)   # Decimal("136.5175")
    format_form(in_nanometres(form))                # '3/546.07 nm (136.5175 nm)'

What each term is (``None``: a dash or not stated):

* ``power`` (A): the peak-to-valley power deviation, called sagitta error or sagitta deviation before 2015: the
  best-fit sphere's part of the deviation;
* ``irregularity`` (B): the peak-to-valley irregularity, what is left after the power is removed;
* ``rotational`` (C): the peak-to-valley of the rotationally invariant part of the irregularity;
* ``rms`` (D): ``t`` the whole deviation, ``i`` the irregularity, ``a`` the irregularity without its rotationally
  invariant part. An RMS value is never converted to a peak-to-valley value: the ratio depends on the error's shape;
* ``wavelength_nm`` (E) and ``test_field_mm`` (``(all Ø 20)``: every circle of that diameter inside the test area).

The readings and the public sources they rest on. The standard itself is sold; the sample pages the iTeh catalogue
publishes hold these clauses of the 1996, 2007 and 2015 editions. The 2026 edition was not read.

* One fringe spacing is a surface deviation of half the wavelength: 1996 3.3, 2007 4.2 and 2015 4.2 NOTE 1; also
  J. Schwiegerling, "Section 5 - ISO 10110 Drawings" (University of Arizona): 5 fringes = 5 (546.07 nm) / 2.
* A number without a unit is in fringe spacings: 2007 5.1 and 2015 5.1.
* Without ``λ = E`` the wavelength is 546.07 nm, the mercury e line: 1996 6.2 and 2007 4.3. The 2015 edition (4.3)
  wants the wavelength stated with fringe spacings and names 546.07 nm as the earlier rule, so ``wavelength_stated``
  says which of the two it was.
* A value in nanometres (or micrometres, 2015) is the height of the surface itself, not of the wavefront: 2007 4.2, 2015
  introduction.
* The forms, the dash and ``(all Ø ...)``: 1996 7.3, 2007 5.3 and clause 6, 2015 5.2.3.
* With A = 0 the irregularity B holds the power too (2015 5.2.3), and by the earlier texts no power is allowed beside
  it: in both, B then bounds the whole deviation. For the earlier editions this is an inference: they give no code for
  a peak-to-valley tolerance of the total deviation and ask for a note on the drawing (1996 7.3, 2007 5.3).

1996: https://cdn.standards.iteh.ai/samples/18091/bab82f9168ac4fd0ad94e9fc3c170fca/ISO-10110-5-1996.pdf
2007: https://cdn.standards.iteh.ai/samples/42362/31fa7cfd527c4bd58d500c06e15ab7c1/ISO-10110-5-2007.pdf
2015: https://cdn.standards.iteh.ai/samples/57566/28b8c4d8e74f405ebe2f2a23b9d7db6d/ISO-10110-5-2015.pdf
Schwiegerling:
https://wp.optics.arizona.edu/visualopticslab/wp-content/uploads/sites/52/2016/08/Section5Slides.pdf

Not read, with an ``IndicationError`` that says why: the cylindric form ``3/AX;AY(B/CX;CY)``, slope terms, wavelengths
as a unit (``λ/4``; the standard forbids them because surface and wavefront are confused), numbers with and without a
unit in one indication, and a comma that may be a thousands separator (``1,000``).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
import re

FRINGE = "fringe"
NM = "nm"
UM = "µm"
#: The reference wavelength of an indication that states none (the mercury e line).
DEFAULT_WAVELENGTH_NM = Decimal("546.07")
#: The types of RMS deviation: total, irregularity, rotationally varying (asymmetric).
RMS_TYPES = ("t", "i", "a")

#: ``IndicationError.code``.
UNSUPPORTED_FORM = "UNSUPPORTED_FORM"
AMBIGUOUS_NUMBER = "AMBIGUOUS_NUMBER"
MIXED_UNITS = "MIXED_UNITS"
BAD_WAVELENGTH = "BAD_WAVELENGTH"


class IndicationError(ValueError):
    """A text that is not read as a surface form indication; the message says why."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Deviation:
    """One tolerance of an indication, as written: a number of ``FRINGE`` spacings, ``NM`` or ``UM``."""

    number: Decimal
    unit: str = FRINGE

    def nanometres(self, wavelength_nm: Decimal) -> Decimal:
        """The surface height in nm, exactly; the wavelength counts for fringe spacings only."""

        with localcontext() as context:
            context.prec = 60
            if self.unit == FRINGE:
                return self.number * wavelength_nm / 2
            return self.number * 1000 if self.unit == UM else self.number

    def text(self) -> str:
        return _plain(self.number) + ("" if self.unit == FRINGE else f" {self.unit}")


@dataclass(frozen=True)
class FormIndication:
    """A surface form indication (the module docstring says what each term is)."""

    power: Deviation | None = None
    irregularity: Deviation | None = None
    rotational: Deviation | None = None
    rms: tuple[tuple[str, Deviation], ...] = ()
    wavelength_nm: Decimal | None = None
    test_field_mm: Decimal | None = None

    @property
    def wavelength_stated(self) -> bool:
        return self.wavelength_nm is not None

    @property
    def wavelength(self) -> Decimal:
        """The test wavelength in nm: the stated one, else ``DEFAULT_WAVELENGTH_NM``."""

        return DEFAULT_WAVELENGTH_NM if self.wavelength_nm is None else self.wavelength_nm


def _plain(number: Decimal) -> str:
    text = format(number, "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


# --------------------------------------------------------------------------------------------- reading

_NUMBER = r"\d{1,9}(?:[.,]\d{1,9})?"
_VALUE = rf"{_NUMBER}(?:\s*(?:nm|µm))?"
_TERM = rf"(?:-|{_VALUE})"
_RMS = rf"RMS\s*(?P<type>[tia])\s*[<≤]\s*(?P<limit>{_VALUE})"
_FIELD = re.compile(rf"\(\s*all\s*Ø\s*(?P<field>{_NUMBER})\s*(?:mm)?\s*\)$", re.IGNORECASE)
_PV = re.compile(rf"(?P<a>{_TERM})\s*\(\s*(?P<b>{_TERM})\s*(?:/\s*(?P<c>{_TERM})\s*)?\)|-")
_RMS_TERM = re.compile(_RMS, re.IGNORECASE)
_WAVELENGTH = re.compile(rf"λ\s*=\s*(?P<nm>{_NUMBER})\s*(?:nm)?")
#: ``1,000``: a decimal comma or a thousands separator.
_THOUSANDS = re.compile(r"[1-9]\d{0,2},\d{3}")
#: Signs drawings and keyboards use for one another.
_SIGNS = str.maketrans({**dict.fromkeys("‐‑‒–—−", "-"), **dict.fromkeys("∅⌀ø", "Ø"),
                        **dict.fromkeys("\u00a0\u202f", " "), "μ": "µ"})


def _number(text: str) -> Decimal:
    if _THOUSANDS.fullmatch(text):
        raise IndicationError(AMBIGUOUS_NUMBER, f"the comma in {text!r} may be a decimal or a thousands separator")
    return Decimal(text.replace(",", "."))


def _deviation(text: str | None) -> Deviation | None:
    if text is None or text == "-":
        return None
    unit = next((u for u in (NM, UM) if text.endswith(u)), FRINGE)
    return Deviation(_number(text.removesuffix(unit).strip()), unit)


def parse_form(text: str) -> FormIndication:
    """The indication a text such as ``3/ 3(1/0,5) RMSi < 0,05; λ = 632,8 nm (all Ø 20)`` states. A decimal comma or
    point, any dash and any diameter sign are read. ``IndicationError``: the text is not read, as a whole."""

    body = re.sub(r"\bum\b|(?<=\d)um\b", UM, text.translate(_SIGNS)).strip()
    code = re.match(r"3\s*/\s*", body)
    if code is None:
        raise IndicationError(UNSUPPORTED_FORM, "a surface form indication starts with 3/")
    body = body[code.end():]
    field = _FIELD.search(body)
    if field is not None:
        body = body[:field.start()].strip()

    first, *others = (part.strip() for part in body.split(";"))
    head = _PV.match(first)
    if head is not None:
        first = first[head.end():].strip()
    terms = ([first] if first or head is None else []) + others
    rms: dict[str, Deviation] = {}
    wavelength: Decimal | None = None
    for term in terms:
        limit, stated = _RMS_TERM.fullmatch(term), _WAVELENGTH.fullmatch(term)
        if limit is not None and limit["type"].lower() not in rms:
            value = _deviation(limit["limit"])
            assert value is not None
            rms[limit["type"].lower()] = value
        elif stated is not None and wavelength is None:
            wavelength = _number(stated["nm"])
            if not 100 <= wavelength <= 20000:
                raise IndicationError(BAD_WAVELENGTH, f"λ = {_plain(wavelength)} is no optical wavelength in nm")
        else:
            raise IndicationError(UNSUPPORTED_FORM, f"{term!r} is not a part of 3/A(B/C) RMSx < D; λ = E")
    power, irregularity, rotational = ((_deviation(head[name]) for name in "abc") if head is not None
                                       else (None, None, None))
    stated_values = [v for v in (power, irregularity, rotational, *rms.values()) if v is not None and v.number]
    if len({v.unit == FRINGE for v in stated_values}) > 1:
        raise IndicationError(MIXED_UNITS, "some numbers have a unit and some have none (which means fringe spacings)")
    return FormIndication(power, irregularity, rotational,
                          tuple((kind, rms[kind]) for kind in RMS_TYPES if kind in rms), wavelength,
                          None if field is None else _number(field["field"]))


# --------------------------------------------------------------------------------------------- writing

def in_nanometres(form: FormIndication) -> FormIndication:
    """The same indication in nanometres of surface height, the unit the later editions prefer. It needs no
    wavelength."""

    def convert(value: Deviation | None) -> Deviation | None:
        return None if value is None else Deviation(value.nanometres(form.wavelength), NM)

    return replace(form, power=convert(form.power), irregularity=convert(form.irregularity),
                   rotational=convert(form.rotational), wavelength_nm=None,
                   rms=tuple((kind, Deviation(value.nanometres(form.wavelength), NM)) for kind, value in form.rms))


def format_form(form: FormIndication) -> str:
    """The indication as a drawing writes it, with a decimal point. ``parse_form`` reads it back unchanged, except
    numbers of more than 9 digits before or after the point (a conversion can make them), which it does not read."""

    def term(value: Deviation | None) -> str:
        return "—" if value is None else value.text()

    text = term(form.power)
    if form.irregularity is not None or form.rotational is not None or form.power is not None:
        space = " " if text.endswith("m") else ""
        rotational = "" if form.rotational is None else f"/{form.rotational.text()}"
        text += f"{space}({term(form.irregularity)}{rotational})"
    rms = "; ".join(f"RMS{kind} < {value.text()}" for kind, value in form.rms)
    text = f"3/{text}" + (f" {rms}" if rms else "")
    if form.wavelength_nm is not None:
        text += f"; λ = {_plain(form.wavelength_nm)} nm"
    if form.test_field_mm is not None:
        text += f" (all Ø {_plain(form.test_field_mm)})"
    return text
