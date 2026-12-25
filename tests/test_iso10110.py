"""The ISO 10110-5 surface form indication (``os_optics_kit.iso10110``), on the examples of the public sample pages the
module cites."""

from __future__ import annotations

from decimal import Decimal
import unittest

from os_optics_kit import iso10110 as iso


def fringes(number: str) -> iso.Deviation:
    return iso.Deviation(Decimal(number))


class ParseTests(unittest.TestCase):
    def test_examples_of_the_standard(self):
        for text, expected in (
                ("3/3(1)", iso.FormIndication(fringes("3"), fringes("1"))),
                ("3/5(—) RMSi < 0,05", iso.FormIndication(fringes("5"), rms=(("i", fringes("0.05")),))),
                ("3/3(1/0,5); λ = 632,8 nm (all ∅ 20)",
                 iso.FormIndication(fringes("3"), fringes("1"), fringes("0.5"), wavelength_nm=Decimal("632.8"),
                                    test_field_mm=Decimal("20"))),
                ("3/—(1)", iso.FormIndication(None, fringes("1"))),
                ("3/—RMSt < 0,07; RMSa < 0,035; λ = 405 nm",
                 iso.FormIndication(rms=(("t", fringes("0.07")), ("a", fringes("0.035"))),
                                    wavelength_nm=Decimal("405"))),
                ("3/ 600 nm (300 nm/150 nm) (all ∅ 20)",
                 iso.FormIndication(*(iso.Deviation(Decimal(n), "nm") for n in ("600", "300", "150")),
                                    test_field_mm=Decimal("20"))),
                ("3/0 nm (100 nm/0 nm)",
                 iso.FormIndication(*(iso.Deviation(Decimal(n), "nm") for n in ("0", "100", "0")))),
                ("3/RMSi < 12 nm", iso.FormIndication(rms=(("i", iso.Deviation(Decimal("12"), "nm")),))),
                ("3/—", iso.FormIndication())):
            with self.subTest(text=text):
                form = iso.parse_form(text)
                self.assertEqual(form, expected)
                self.assertEqual(iso.parse_form(iso.format_form(form)), form, "written and read back")

    def test_signs_and_spelling(self):
        same = iso.parse_form("3/ -(0.5 µm/-); λ=632.8")
        for text in ("3 / −( 0,5um / – ); λ = 632,8 nm", "3/—(0.5 \u03bcm); λ = 632.8 nm"):
            self.assertEqual(iso.parse_form(text), same)

    def test_refused_texts(self):
        for text, code in (("λ/4", iso.UNSUPPORTED_FORM), ("3/2", iso.UNSUPPORTED_FORM),
                           ("3/", iso.UNSUPPORTED_FORM), ("3/2(λ/4)", iso.UNSUPPORTED_FORM),
                           ("3/2;1(0.5/0.2;0.2)", iso.UNSUPPORTED_FORM),
                           ("3/2(0.5); 0.2 mrad", iso.UNSUPPORTED_FORM),
                           ("3/2(0.5); λ = 633 nm; λ = 546 nm", iso.UNSUPPORTED_FORM),
                           ("3/1,000 nm (500 nm)", iso.AMBIGUOUS_NUMBER),
                           ("3/600 nm (300/150)", iso.MIXED_UNITS),
                           ("3/2(0.5) RMSi < 10 nm", iso.MIXED_UNITS),
                           ("3/2(0.5); λ = 0.6328", iso.BAD_WAVELENGTH)):
            with self.subTest(text=text), self.assertRaises(iso.IndicationError) as caught:
                iso.parse_form(text)
            self.assertEqual(caught.exception.code, code)


class ConversionTests(unittest.TestCase):
    def test_fringe_spacing_is_half_the_wavelength(self):
        self.assertEqual(fringes("5").nanometres(iso.DEFAULT_WAVELENGTH_NM), Decimal("1365.175"))
        self.assertEqual(iso.Deviation(Decimal("0.3"), iso.UM).nanometres(Decimal("405")), Decimal("300"))

    def test_nanometre_note_of_example_3(self):
        """2007, example 3: ``3/3(1/0,5)`` at 632.8 nm is given as 949,4 nm (316,4 nm/158,2 nm). 3 x 316.4 is 949.2: the
        first number of that note is a slip."""

        form = iso.in_nanometres(iso.parse_form("3/3(1/0,5) RMSi < 0,05; λ = 632,8 nm (all Ø 20)"))
        self.assertEqual(iso.format_form(form), "3/949.2 nm (316.4 nm/158.2 nm) RMSi < 15.82 nm (all Ø 20)")
        no_power = iso.in_nanometres(iso.parse_form("3/0(1)"))
        self.assertEqual(iso.format_form(no_power), "3/0 nm (273.035 nm)")
        self.assertEqual(iso.parse_form(iso.format_form(no_power)), no_power)

    def test_default_wavelength_is_marked(self):
        self.assertEqual((iso.parse_form("3/2(1)").wavelength, iso.parse_form("3/2(1)").wavelength_stated),
                         (Decimal("546.07"), False))
        self.assertTrue(iso.parse_form("3/2(1); λ = 546.07 nm").wavelength_stated)


if __name__ == "__main__":
    unittest.main()
