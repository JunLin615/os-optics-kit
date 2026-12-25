"""Read, write and convert the coded tolerance indications of an optical drawing (ISO 10110, codes ``0/`` to ``6/``).

This module uses the standard library only and knows nothing of the DFX checker or the drawings::

    form = parse_form("3/ 2(0.5)")
    form.irregularity.nanometres(form.wavelength)   # Decimal("136.5175")
    format_form(in_nanometres(form))                # '3/546.07 nm (136.5175 nm)'
    parse("5/ 3x0,16; E0,1").text()                 # '5/3 × 0.16; E0.1'
    reading("4/ 2'")["terms"]                       # {'tilt': {'value': '120', 'unit': 'arcsec'}}

``parse`` reads any of the codes and ``reading`` gives its terms in fixed units. A text that is not read raises
``IndicationError``, whose message says why; no part of it is guessed. Reading an indication is no statement that it, the
drawing or the part conforms to the standard.

``0/`` to ``2/`` and ``4/`` to ``6/``
-------------------------------------

=================================  ===================================================================================
``0/A``                            stress birefringence: the largest optical path difference, nm per cm of path
``1/N × A``                        bubbles and inclusions: ``N`` of the largest size ``A``, the square root of the
                                   projected area (mm); all of them together cover at most ``N A²``
``2/A; B``                         homogeneity class ``A`` (0-5, or NH100-NH001) and striae class ``B`` (1-5); a dash:
                                   not specified; ``− F``: without the focus term; ``× ⊥ n``: in n orthogonal directions
``4/σ``, ``4/σ(L)``, ``4/Δτ``      centring: tilt ``σ``, lateral displacement ``L`` (mm), cement wedge ``τ``; angles in
                                   minutes and seconds of arc; datum letters may follow (``4/0,8' A``)
``5/N × A; CN × A; LN × A; EA``    surface imperfections as in ``1/``; ``C`` coating blemishes, ``L`` scratches longer than
                                   2 mm (``A``: their width), ``E`` the extent of edge chips; ``IV``, ``IS``, ``IO``: how it
                                   is inspected. ``5/TV``, ``5/RV``: visibility class 1-5 (the method II of 1996)
``6/H; λ; τ``                      laser damage threshold (J/cm² or W/cm², or W/cm for long pulses and cw), the wavelength
                                   and the pulse duration (cw: the irradiation time)
=================================  ===================================================================================

A zero before ``0/``, ``1/`` and ``2/`` means the raw material (``01/3 × 0,5``), a one a finished assembly, also in ``15/``.

These rest on the sample pages of the iTeh catalogue, except where another source is named:

* ``0/``, ``1/``, ``2/``: 10110-18:2018, clauses 4 to 7.3 (the homogeneity classes are its table 2). Its sample ends
  before the striae tables: the striae classes and the dash are those of 10110-4:1997 (table 2, 4.2), which part 18 says
  it stays compatible with, so its newer striae classes are not read. Also 10110-2:1996 and 10110-3:1996.
* ``4/``: the samples of 10110-6 (2015 and the 2025 final draft) define tilt and lateral displacement but end before the
  notation; the notation and its units are from Schwiegerling (below).
* ``5/``: 10110-7:2008, clause 4, and 10110-7:1996, 4.2 (``5/TV``). The 2017 edition adds a visibility method that was not
  read: a scratch-dig pair (``60-40``) is refused.
* ``6/``: 10110-17:2004, clauses 5, 6 and 8.

18: https://cdn.standards.iteh.ai/samples/68155/30bd5f782685492f82089763b9b86b54/ISO-10110-18-2018.pdf
2: https://cdn.standards.iteh.ai/samples/18089/66ecf3dcfe0844488ff8b29d8a6e7969/ISO-10110-2-1996.pdf
3: https://cdn.standards.iteh.ai/samples/18090/e07ead1f060c497faea5c423c22fdae1/ISO-10110-3-1996.pdf
4: https://cdn.standards.iteh.ai/samples/21004/5234d96a447a486fb597b13358fd7880/ISO-10110-4-1997.pdf
6: https://cdn.standards.iteh.ai/samples/55772/700953134d32405e91868f19e5bdcaf2/ISO-10110-6-2015.pdf
6: https://cdn.standards.iteh.ai/samples/82181/7d489aaa9379455cb8ee2de24bfdd833/ISO-FDIS-10110-6.pdf
7: https://cdn.standards.iteh.ai/samples/42012/9e65d01af353448880b83b068902f2aa/ISO-10110-7-2008.pdf
7: https://cdn.standards.iteh.ai/samples/18093/c489cc899beb427996278c46c8e35277/ISO-10110-7-1996.pdf
17: https://cdn.standards.iteh.ai/samples/30924/05627acfbe6e4ba3968fae9e6f6910ab/ISO-10110-17-2004.pdf

Surface form: ``3/A(B/C) RMSx < D; λ = E``
------------------------------------------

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
from typing import Any, Callable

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
NO_UNIT = "NO_UNIT"


class IndicationError(ValueError):
    """A text that is not read as an indication; the message says why."""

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
                        **dict.fromkeys("\u00a0\u202f", " "), "μ": "µ", "∆": "Δ"})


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


# --------------------------------------------------------------------------------------------- the other codes

#: What an indication applies to: a zero before the code means the raw material, a one a finished assembly.
FINISHED_PART = "FINISHED_PART"
RAW_MATERIAL = "RAW_MATERIAL"
ASSEMBLY = "ASSEMBLY"
_PREFIXES = {"": FINISHED_PART, "0": RAW_MATERIAL, "1": ASSEMBLY}

#: Homogeneity class: its older number and the largest peak-to-valley index variation in 1e-6.
HOMOGENEITY = {"NH100": ("0", 100), "NH040": ("1", 40), "NH010": ("2", 10), "NH004": ("3", 4), "NH002": ("4", 2),
               "NH001": ("5", 1)}
#: Striae class: the largest share (%) of the test area with striae of at least 30 nm. Class 5 has no number.
STRIAE = {"1": 10, "2": 5, "3": 2, "4": 1, "5": None}
INSPECTIONS = ("IV", "IS", "IO")

#: The terms of a reading: name -> (value, unit); a unit of ``None`` is a count, a class or a name.
Terms = dict[str, tuple["Decimal | str", "str | None"]]


def _coded(applies_to: str, code: str, body: str) -> str:
    return next(prefix for prefix, scope in _PREFIXES.items() if scope == applies_to) + f"{code}/{body}"


@dataclass(frozen=True)
class SizedNumber:
    """``N × A``: ``number`` imperfections of the largest size ``size`` (mm: the square root of the area, or the width of a
    long scratch)."""

    number: int
    size: Decimal

    def text(self) -> str:
        return f"{self.number} × {_plain(self.size)}"

    def terms(self, name: str = "") -> Terms:
        with localcontext() as context:
            context.prec = 60
            area = self.number * self.size ** 2
        return {f"{name}number": (Decimal(self.number), None), f"{name}size": (self.size, "mm"),
                f"{name}total_area": (area, "mm²")}


@dataclass(frozen=True)
class StressBirefringence:
    """``0/A``: the largest optical path difference in nm per cm of glass path."""

    nm_per_cm: Decimal
    applies_to: str = FINISHED_PART

    def text(self) -> str:
        return _coded(self.applies_to, "0", _plain(self.nm_per_cm))

    def terms(self) -> Terms:
        return {"path_difference": (self.nm_per_cm, "nm/cm")}


@dataclass(frozen=True)
class Bubbles:
    """``1/N × A``: bubbles and inclusions."""

    allowed: SizedNumber
    applies_to: str = FINISHED_PART

    def text(self) -> str:
        return _coded(self.applies_to, "1", self.allowed.text())

    def terms(self) -> Terms:
        return self.allowed.terms()


@dataclass(frozen=True)
class Homogeneity:
    """``2/A; B``: the homogeneity class (a key of ``HOMOGENEITY`` or its older number, as written) and the striae class
    (``STRIAE``), ``None`` for a dash. ``without_focus``: the ``− F`` term. The directions: the ``n`` of ``× ⊥ n``."""

    homogeneity: str | None
    striae: str | None
    without_focus: bool = False
    homogeneity_directions: int | None = None
    striae_directions: int | None = None
    applies_to: str = FINISHED_PART

    @property
    def index_variation(self) -> Decimal | None:
        """The largest peak-to-valley variation of the refractive index, in 1e-6."""

        return next((Decimal(ppm) for name, (number, ppm) in HOMOGENEITY.items()
                     if self.homogeneity in (name, number)), None)

    def text(self) -> str:
        def term(value: str | None, focus: str, directions: int | None) -> str:
            return ("—" if value is None else value) + focus + ("" if directions is None else f" × ⊥ {directions}")

        return _coded(self.applies_to, "2",
                      term(self.homogeneity, " − F" if self.without_focus else "", self.homogeneity_directions)
                      + "; " + term(self.striae, "", self.striae_directions))

    def terms(self) -> Terms:
        out: Terms = {}
        if self.homogeneity is not None and self.index_variation is not None:
            out.update(homogeneity_class=(self.homogeneity, None),
                       index_variation_peak_to_valley=(self.index_variation, "1e-6"))
        if self.without_focus:
            out["focus_term"] = ("removed", None)
        if self.homogeneity_directions is not None:
            out["homogeneity_directions"] = (Decimal(self.homogeneity_directions), None)
        if self.striae is not None:
            out["striae_class"] = (self.striae, None)
            density = STRIAE[self.striae]
            if density is not None:
                out["striae_area_30nm"] = (Decimal(density), "%")
        if self.striae_directions is not None:
            out["striae_directions"] = (Decimal(self.striae_directions), None)
        return out


@dataclass(frozen=True)
class Angle:
    """An angle as written, in minutes and seconds of arc."""

    minutes: Decimal | None = None
    seconds: Decimal | None = None

    @property
    def arcseconds(self) -> Decimal:
        return (self.minutes or Decimal(0)) * 60 + (self.seconds or Decimal(0))

    def text(self) -> str:
        return "".join(_plain(value) + sign for value, sign in ((self.minutes, "'"), (self.seconds, '"'))
                       if value is not None)


@dataclass(frozen=True)
class Centring:
    """``4/σ``, ``4/σ(L)`` (``tilt``, ``displacement_mm``) or ``4/Δτ`` (``cement_wedge``), with the datum letters."""

    tilt: Angle | None = None
    displacement_mm: Decimal | None = None
    cement_wedge: Angle | None = None
    datum: str | None = None

    def text(self) -> str:
        body = f"Δ{self.cement_wedge.text()}" if self.cement_wedge is not None else self.tilt.text() if self.tilt else ""
        return (f"4/{body}" + ("" if self.displacement_mm is None else f"({_plain(self.displacement_mm)})")
                + ("" if self.datum is None else f" {self.datum}"))

    def terms(self) -> Terms:
        out: Terms = {}
        if self.tilt is not None:
            out["tilt"] = (self.tilt.arcseconds, "arcsec")
        if self.displacement_mm is not None:
            out["lateral_displacement"] = (self.displacement_mm, "mm")
        if self.cement_wedge is not None:
            out["cement_wedge"] = (self.cement_wedge.arcseconds, "arcsec")
        if self.datum is not None:
            out["datum"] = (self.datum, None)
        return out


@dataclass(frozen=True)
class Imperfections:
    """``5/``: surface imperfections by affected area (``general``, with ``coating``, ``scratches``) or by visibility
    (``visibility``: ``T`` or ``R`` for transmission or reflection, and the class), the edge chips and the inspection."""

    general: SizedNumber | None = None
    coating: SizedNumber | None = None
    scratches: SizedNumber | None = None
    edge_chip_mm: Decimal | None = None
    inspection: str | None = None
    visibility: tuple[str, int] | None = None
    applies_to: str = FINISHED_PART

    def text(self) -> str:
        parts = [self.general.text() if self.general is not None else "".join(map(str, self.visibility or ()))]
        parts += [letter + sized.text() for letter, sized in (("C", self.coating), ("L", self.scratches))
                  if sized is not None]
        if self.edge_chip_mm is not None:
            parts.append(f"E{_plain(self.edge_chip_mm)}")
        return _coded(self.applies_to, "5", "; ".join(parts + ([self.inspection] if self.inspection else [])))

    def terms(self) -> Terms:
        out: Terms = {} if self.general is None else self.general.terms()
        if self.visibility is not None:
            test, grade = self.visibility
            out.update(visibility_test=("transmission" if test == "T" else "reflection", None),
                       visibility_class=(Decimal(grade), None))
        if self.coating is not None:
            out.update(self.coating.terms("coating_"))
        if self.scratches is not None:
            number, width = self.scratches.number, self.scratches.size
            out.update(scratch_number=(Decimal(number), None), scratch_width=(width, "mm"),
                       scratch_total_width=(number * width, "mm"))
        if self.edge_chip_mm is not None:
            out["edge_chip_extent"] = (self.edge_chip_mm, "mm")
        if self.inspection is not None:
            out["inspection"] = (self.inspection, None)
        return out


@dataclass(frozen=True)
class LaserDamage:
    """``6/H; λ; τ``: each value with its unit as written. ``duration``: the effective pulse duration, or the
    irradiation time of a cw laser."""

    threshold: tuple[Decimal, str]
    wavelength: tuple[Decimal, str]
    duration: tuple[Decimal, str]

    def text(self) -> str:
        return "6/" + "; ".join(f"{_plain(number)} {unit}" for number, unit in
                                (self.threshold, self.wavelength, self.duration))

    def terms(self) -> Terms:
        number, unit = self.threshold
        prefix, base = _split_unit(unit)
        name = {"J/cm²": "energy_density", "W/cm²": "power_density", "W/cm": "linear_power_density"}[base]
        time, time_unit = self.duration
        seconds = time.scaleb(_POWERS[time_unit[:-1]])
        length, length_unit = self.wavelength
        return {f"threshold_{name}": (number.scaleb(_POWERS[prefix]), base),
                "wavelength": (length * 1000 if length_unit == UM else length, NM),
                "duration": (seconds, "s") if base == "W/cm" else (seconds.scaleb(9), "ns")}


Indication = (StressBirefringence | Bubbles | Homogeneity | FormIndication | Centring | Imperfections | LaserDamage)

_POWERS = {"": 0, "f": -15, "p": -12, "n": -9, "µ": -6, "m": -3, "k": 3, "M": 6, "G": 9, "T": 12}
_DENSITY = re.compile(r"(?P<unit>[mµkMGT]?[JW])\s*(?:/\s*cm(?P<per>\^?2|²)?|[·⋅.\s]\s*cm\s*\^?(?:-(?P<inverse>[12])|⁻(?P<high>[¹²])))")
_SPACED = r"(?:[1-9]\d{0,2}(?: \d{3})+|\d{1,9})(?:[.,]\d{1,9})?"
_SIZED = re.compile(rf"(?P<number>\d{{1,6}})\s*[×xX]\s*(?P<size>{_NUMBER})")
_DIRECTIONS = r"(?:\s*[×xX]\s*⊥\s*(?P<{}>[1-3]))?"
_HOMOGENEITY = re.compile(r"(?P<class>-|[0-5]|NH\d{3})(?P<focus>\s*-\s*F)?" + _DIRECTIONS.format("directions"))
_STRIAE = re.compile(r"(?P<class>-|[1-5])" + _DIRECTIONS.format("directions"))
_ANGLE = rf"(?:(?P<minutes>{_NUMBER})\s*')?\s*(?:(?P<seconds>{_NUMBER})\s*\")?"
_CENTRING = re.compile(rf"(?P<wedge>Δ\s*)?{_ANGLE}\s*(?:\(\s*(?P<displacement>{_NUMBER})\s*(?:mm)?\s*\))?"
                       r"\s*(?P<datum>[A-Z](?:-[A-Z])?)?")
_PRIMES = str.maketrans({**dict.fromkeys("′´’ʹ", "'"), **dict.fromkeys("″”ʺ", '"')})


def _split_unit(unit: str) -> tuple[str, str]:
    """``("k", "W/cm")`` of ``kW/cm``."""

    return (unit[0], unit[1:]) if unit[0] not in "JW" else ("", unit)


def _body(text: str, code: str, prefixes: str, shape: str) -> tuple[str, str]:
    """What the indication applies to, and its text behind ``code/``."""

    match = re.fullmatch(rf"(?P<prefix>[{prefixes}]?){code}\s*/\s*(?P<body>.*)" if prefixes else
                         rf"(?P<prefix>){code}\s*/\s*(?P<body>.*)", text.translate(_SIGNS).strip())
    if match is None:
        raise IndicationError(UNSUPPORTED_FORM, f"an indication {shape} starts with {code}/")
    return _PREFIXES[match["prefix"]], match["body"]


def _unread(term: str, shape: str) -> IndicationError:
    return IndicationError(UNSUPPORTED_FORM, f"{term!r} is not read as {shape}")


def _sized(term: str, shape: str) -> SizedNumber:
    match = _SIZED.fullmatch(term)
    if match is None:
        raise _unread(term, shape)
    size = _number(match["size"])
    if not size:
        raise IndicationError(UNSUPPORTED_FORM, f"{term!r} states the size 0")
    return SizedNumber(int(match["number"]), size)


def parse_stress_birefringence(text: str) -> StressBirefringence:
    """``0/20``; the unit nm/cm may be written."""

    applies_to, body = _body(text, "0", "01", "0/A")
    match = re.fullmatch(rf"(?P<value>{_NUMBER})\s*(?:nm\s*/\s*cm)?", body)
    if match is None:
        raise _unread(body, "the path difference A of 0/A, a number of nm/cm")
    return StressBirefringence(_number(match["value"]), applies_to)


def parse_bubbles(text: str) -> Bubbles:
    """``1/3 × 0,16``."""

    applies_to, body = _body(text, "1", "01", "1/N × A")
    return Bubbles(_sized(body, "N × A of 1/N × A, a number and a size"), applies_to)


def parse_homogeneity(text: str) -> Homogeneity:
    """``2/1; 2``, ``2/—; 3``, ``02/NH010 − F; 2 × ⊥ 2``."""

    applies_to, body = _body(text, "2", "01", "2/A; B")
    terms = [term.strip() for term in body.split(";")]
    if len(terms) != 2:
        raise _unread(body, "the two classes of 2/A; B (a dash: not specified)")
    first, second = _HOMOGENEITY.fullmatch(terms[0]), _STRIAE.fullmatch(terms[1])
    if first is None or (first["class"].startswith("NH") and first["class"] not in HOMOGENEITY):
        raise _unread(terms[0], "a homogeneity class (0 to 5, NH100 to NH001, or a dash)")
    if second is None:
        raise _unread(terms[1], "a striae class (1 to 5, or a dash)")
    if first["class"] == "-" and (first["focus"] or first["directions"]) or second["class"] == "-" and second["directions"]:
        raise _unread(body, "2/A; B: a dash states no class to modify")
    homogeneity, striae = (None if m["class"] == "-" else m["class"] for m in (first, second))
    directions = [None if m["directions"] is None else int(m["directions"]) for m in (first, second)]
    return Homogeneity(homogeneity, striae, bool(first["focus"]), directions[0], directions[1], applies_to)


def parse_centring(text: str) -> Centring:
    """``4/3'``, ``4/1'30" (0,05) A``, ``4/Δ2'``."""

    _, body = _body(text.translate(_PRIMES).replace("''", '"'), "4", "", "4/σ(L)")
    match = _CENTRING.fullmatch(body)
    if match is None or (match["wedge"] and match["displacement"]):
        if re.match(rf"Δ?\s*{_NUMBER}\s*(?:\(|[A-Z]|$)", body):
            raise IndicationError(NO_UNIT, f"the angle of {body!r} has no unit (minutes ' or seconds \" of arc)")
        raise _unread(body, "σ, σ(L) or Δτ of 4/, with an angle in minutes ' and seconds \" of arc")
    minutes, seconds = (None if match[name] is None else _number(match[name]) for name in ("minutes", "seconds"))
    if minutes is None and seconds is None:
        raise _unread(body, "4/σ: it states no angle")
    if minutes is not None and seconds is not None and (minutes % 1 or seconds >= 60):
        raise _unread(body, "whole minutes and less than 60 seconds of arc")
    angle = Angle(minutes, seconds)
    return Centring(None if match["wedge"] else angle,
                    None if match["displacement"] is None else _number(match["displacement"]),
                    angle if match["wedge"] else None, match["datum"])


def parse_imperfections(text: str) -> Imperfections:
    """``5/3 × 0,16; C3 × 0,16; L3 × 0,008; E0,1; IS`` (each of the later terms once) or ``5/T3; E0,1``."""

    applies_to, body = _body(text, "5", "1", "5/N × A")
    first, *others = (term.strip() for term in body.split(";"))
    seen = re.fullmatch(r"(?P<test>[TR])\s*(?P<grade>[1-5])", first)
    general = None if seen else _sized(first, "N × A of 5/N × A, a number and a size (or 5/TV, 5/RV; a scratch-dig pair "
                                              "is another notation)")
    found: dict[str, Any] = {}
    for term in others:
        letter, rest = term[:1], term[1:].strip()
        if letter in found or (seen and letter in "CL"):
            raise _unread(term, "a further term of 5/ here")
        if term in INSPECTIONS:
            found["I"] = term
        elif letter in ("C", "L"):
            found[letter] = _sized(rest, f"N × A of {letter}N × A")
        elif letter == "E" and re.fullmatch(rf"{_NUMBER}\s*(?:mm)?", rest):
            found["E"] = _number(rest.removesuffix("mm").strip())
        else:
            raise _unread(term, "CN × A, LN × A, EA, IV, IS or IO")
    return Imperfections(general, found.get("C"), found.get("L"), found.get("E"), found.get("I"),
                         (seen["test"], int(seen["grade"])) if seen else None, applies_to)


def parse_laser_damage(text: str) -> LaserDamage:
    """``6/25 J·cm⁻²; 1 064 nm; 20 ns``."""

    _, body = _body(text, "6", "", "6/H; λ; τ")
    terms = [term.strip() for term in body.split(";")]
    if len(terms) != 3:
        raise _unread(body, "the three terms of 6/H; λ; τ: threshold, wavelength and pulse duration")

    def value(term: str, what: str) -> tuple[Decimal, str]:
        match = re.match(rf"(?P<number>{_SPACED})(?![\d.,])\s*", term)
        if match is None:
            raise _unread(term, what)
        unit = term[match.end():]
        if not unit:
            raise IndicationError(NO_UNIT, f"{term!r} has no unit: the unit of each term of 6/ must be given")
        return _number(match["number"].replace(" ", "")), re.sub(r"^u(?=[ms]$)", "µ", unit)

    number, unit = value(terms[0], "a threshold")
    density = _DENSITY.fullmatch(unit)
    squared = density is not None and (density["per"] or density["inverse"] == "2" or density["high"] == "²")
    if density is None or (density["unit"][-1] == "J" and not squared):
        raise _unread(terms[0], "a threshold in J/cm², W/cm² or W/cm")
    wavelength, duration = value(terms[1], "a wavelength"), value(terms[2], "a pulse duration")
    if wavelength[1] not in (NM, UM):
        raise _unread(terms[1], "a wavelength in nm or µm")
    if not 100 <= wavelength[0] * (1000 if wavelength[1] == UM else 1) <= 20000:
        raise IndicationError(BAD_WAVELENGTH, f"{terms[1]} is no optical wavelength")
    if not re.fullmatch(r"[fpnµm]?s", duration[1]) or not duration[0]:
        raise _unread(terms[2], "a pulse duration (fs, ps, ns, µs, ms or s)")
    return LaserDamage((number, density["unit"] + ("/cm²" if squared else "/cm")), wavelength, duration)


_PARSERS: dict[str, Callable[[str], Indication]] = {
    "0": parse_stress_birefringence, "1": parse_bubbles, "2": parse_homogeneity, "3": parse_form, "4": parse_centring,
    "5": parse_imperfections, "6": parse_laser_damage}


def parse(text: str) -> Indication:
    """The indication a text states, by its code. ``IndicationError``: the text is not read, as a whole."""

    code = re.match(r"\s*[01]?(?P<code>[0-6])\s*/", text)
    if code is None:
        raise IndicationError(UNSUPPORTED_FORM, "an indication starts with one of the codes 0/ to 6/")
    return _PARSERS[code["code"]](text)


def format_indication(indication: Indication) -> str:
    """The indication as a drawing writes it, with a decimal point; ``parse`` reads it back unchanged (``format_form``
    names the exception)."""

    return format_form(indication) if isinstance(indication, FormIndication) else indication.text()


def _form_terms(form: FormIndication) -> Terms:
    heights = {"power": form.power, "irregularity": form.irregularity, "rotational_irregularity": form.rotational,
               **{{"t": "rms_total", "i": "rms_irregularity", "a": "rms_asymmetric"}[kind]: v for kind, v in form.rms}}
    out: Terms = {name: (value.nanometres(form.wavelength), NM) for name, value in heights.items() if value is not None}
    if form.test_field_mm is not None:
        out["test_field_diameter"] = (form.test_field_mm, "mm")
    return out


def reading(text: str) -> dict[str, Any]:
    """What ``text`` states, in fixed units and as JSON values: ``indication`` (the text rewritten), ``terms`` (name ->
    ``{value, unit}``, exact decimal texts; surface form in nm of surface height, angles in arcsec) and ``applies_to``.
    A form stated in fringe spacings also names the wavelength they were converted with (``reference_wavelength_nm``) and
    whether the text states it. A text that is not read has ``indication`` ``None``, no terms, and the ``reason`` and
    ``message``."""

    try:
        indication = parse(text)
    except IndicationError as exc:
        return unread(exc.code, str(exc))
    form = indication if isinstance(indication, FormIndication) else None
    terms = _form_terms(form) if form is not None else indication.terms()  # type: ignore[union-attr]
    out: dict[str, Any] = {
        "indication": format_indication(indication),
        "terms": {name: {"value": _plain(value) if isinstance(value, Decimal) else value, "unit": unit}
                  for name, (value, unit) in terms.items()},
        "applies_to": getattr(indication, "applies_to", FINISHED_PART)}
    if form is not None and any(value is not None and value.unit == FRINGE for value in
                                (form.power, form.irregularity, form.rotational, *(v for _, v in form.rms))):
        out.update(reference_wavelength_nm=_plain(form.wavelength), wavelength_stated=form.wavelength_stated)
    return out


def unread(reason: str, message: str) -> dict[str, Any]:
    """The ``reading`` of a text that is not read."""

    return {"indication": None, "terms": {}, "reason": reason, "message": message}


def reading_text(read: dict[str, Any]) -> str:
    """A ``reading`` as one line: ``power 546.07 nm; irregularity 136.5175 nm (fringe spacings of λ = 546.07 nm / 2, λ not
    stated)``."""

    if read["indication"] is None:
        return f"not read: {read['message']}"
    text = "; ".join(f"{name.replace('_', ' ')} {term['value']}"
                     + (f" {'× ' if term['unit'] == '1e-6' else ''}{term['unit']}" if term["unit"] else "")
                     for name, term in read["terms"].items()) or "nothing specified"
    if read["applies_to"] != FINISHED_PART:
        text += f" ({read['applies_to'].replace('_', ' ').lower()})"
    if "reference_wavelength_nm" in read:
        text += (f" (fringe spacings of λ = {read['reference_wavelength_nm']} nm / 2, λ "
                 f"{'as stated' if read['wavelength_stated'] else 'not stated'})")
    return text
