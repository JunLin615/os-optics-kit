"""The ISO 10110 indications ``0/`` to ``6/`` (``os_optics_kit.iso10110``), on the examples of the public sample pages the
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


def terms(text: str) -> dict:
    return {name: f"{term['value']} {term['unit']}" if term["unit"] else term["value"]
            for name, term in iso.reading(text)["terms"].items()}


class CodeTests(unittest.TestCase):
    """The codes other than ``3/``."""

    def test_examples_of_the_sources(self):
        """Parts 18 (5.3, 6.6), 4 (4.4), 11 (table), 7 and 17 (clause 8), and the drawing of Schwiegerling's slides."""

        for text, written, expected in (
                ("0/2", "0/2", {"path_difference": "2 nm/cm"}),
                ("1/1 × 0,25", "1/1 × 0.25", {"number": "1", "size": "0.25 mm", "total_area": "0.0625 mm²"}),
                ("01/3 × 0,5", "01/3 × 0.5", {"number": "3", "size": "0.5 mm", "total_area": "0.75 mm²"}),
                ("2/3;2", "2/3; 2", {"homogeneity_class": "3", "index_variation_peak_to_valley": "4 1e-6",
                                     "striae_class": "2", "striae_area_30nm": "5 %"}),
                ("2/0;1", "2/0; 1", {"homogeneity_class": "0", "index_variation_peak_to_valley": "100 1e-6",
                                     "striae_class": "1", "striae_area_30nm": "10 %"}),
                ("4/20´", "4/20'", {"tilt": "1200 arcsec"}),
                ("4/0,8' A", "4/0.8' A", {"tilt": "48 arcsec", "datum": "A"}),
                ("5/3x0,16;C3x0,16;L3x0,008;E0,1", "5/3 × 0.16; C3 × 0.16; L3 × 0.008; E0.1",
                 {"number": "3", "size": "0.16 mm", "total_area": "0.0768 mm²", "coating_number": "3",
                  "coating_size": "0.16 mm", "coating_total_area": "0.0768 mm²", "scratch_number": "3",
                  "scratch_width": "0.008 mm", "scratch_total_width": "0.024 mm", "edge_chip_extent": "0.1 mm"}),
                ("6/25 J⋅cm−2; 1 064 nm; 20 ns", "6/25 J/cm²; 1064 nm; 20 ns",
                 {"threshold_energy_density": "25 J/cm²", "wavelength": "1064 nm", "duration": "20 ns"}),
                ("6/10 kW⋅cm−1; 10,6 µm; 1 s", "6/10 kW/cm; 10.6 µm; 1 s",
                 {"threshold_linear_power_density": "10000 W/cm", "wavelength": "10600 nm", "duration": "1 s"})):
            with self.subTest(text=text):
                self.assertEqual((iso.reading(text)["indication"], terms(text)), (written, expected))

    def test_other_forms_are_written_and_read_back(self):
        for text, expected in (
                ("00/ 20 nm/cm", iso.StressBirefringence(Decimal("20"), iso.RAW_MATERIAL)),
                ("11/1x0.25", iso.Bubbles(iso.SizedNumber(1, Decimal("0.25")), iso.ASSEMBLY)),
                ("2/—; 5", iso.Homogeneity(None, "5")),
                ("02/NH010 − F × ⊥ 2; - ", iso.Homogeneity("NH010", None, True, 2, None, iso.RAW_MATERIAL)),
                ("4/1' 30″ (0,05 mm)", iso.Centring(iso.Angle(Decimal(1), Decimal(30)), Decimal("0.05"))),
                ("4/ Δ30''", iso.Centring(cement_wedge=iso.Angle(None, Decimal(30)))),
                ("5/ T3; E0.5", iso.Imperfections(visibility=("T", 3), edge_chip_mm=Decimal("0.5"))),
                ("15/2×0.1; IS", iso.Imperfections(iso.SizedNumber(2, Decimal("0.1")), inspection="IS",
                                                   applies_to=iso.ASSEMBLY)),
                ("6/ 5 GW/cm^2; 1.064 um; 500 ps", iso.LaserDamage((Decimal(5), "GW/cm²"), (Decimal("1.064"), "µm"),
                                                                   (Decimal(500), "ps")))):
            with self.subTest(text=text):
                self.assertEqual(iso.parse(text), expected)
                self.assertEqual(iso.parse(iso.format_indication(expected)), expected)

    def test_unclear_texts_are_refused_with_a_reason(self):
        for text, reason in (("0/<5", iso.UNSUPPORTED_FORM), ("0/1,000", iso.AMBIGUOUS_NUMBER),
                             ("1/3", iso.UNSUPPORTED_FORM), ("1/3 × 0", iso.UNSUPPORTED_FORM),
                             ("2/1", iso.UNSUPPORTED_FORM), ("2/6; 1", iso.UNSUPPORTED_FORM),
                             ("2/NH007; 1", iso.UNSUPPORTED_FORM), ("2/1; SW20", iso.UNSUPPORTED_FORM),
                             ("4/2", iso.NO_UNIT), ("4/2(0.05)", iso.NO_UNIT), ("4/0.1°", iso.UNSUPPORTED_FORM),
                             ("4/1.5' 30\"", iso.UNSUPPORTED_FORM), ("4/A", iso.UNSUPPORTED_FORM),
                             ("5/60-40", iso.UNSUPPORTED_FORM), ("5/T6", iso.UNSUPPORTED_FORM),
                             ("5/T3; C2×0.1", iso.UNSUPPORTED_FORM), ("5/3×0.1; E1; E2", iso.UNSUPPORTED_FORM),
                             ("6/10; 1064 nm; 10 ns", iso.NO_UNIT), ("6/10 J/cm²; 1064 nm", iso.UNSUPPORTED_FORM),
                             ("6/10 J/cm; 1064 nm; 10 ns", iso.UNSUPPORTED_FORM),
                             ("6/10 J/cm²; 1,064 µm; 10 ns", iso.AMBIGUOUS_NUMBER),
                             ("6/10 J/cm²; 1064 µm; 10 ns", iso.BAD_WAVELENGTH), ("7/1", iso.UNSUPPORTED_FORM)):
            with self.subTest(text=text):
                read = iso.reading(text)
                self.assertEqual((read["indication"], read["terms"], read["reason"]), (None, {}, reason))
                self.assertTrue(iso.reading_text(read).startswith("not read: "))

    def test_a_form_names_the_wavelength_its_fringes_were_converted_with(self):
        self.assertEqual(terms("3/ 2(0.5)"), {"power": "546.07 nm", "irregularity": "136.5175 nm"})
        for text, wavelength, stated in (("3/ 2(0.5)", "546.07", False), ("3/2(0.5); λ = 632.8 nm", "632.8", True)):
            read = iso.reading(text)
            self.assertEqual((read["reference_wavelength_nm"], read["wavelength_stated"]), (wavelength, stated))
        self.assertNotIn("reference_wavelength_nm", iso.reading("3/600 nm (300 nm)"))


if __name__ == "__main__":
    unittest.main()
