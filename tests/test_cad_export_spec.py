"""The manufacturing spec of the lens part export (``os_optics_kit.cad.lens_spec``): the spec file, the rule of the
required fields, the resolved ``PartSpec`` and the drawing's table texts.

Pure Python: the parts are built by hand (``LensPart`` records), no Engine or CAD backend is needed. The Engine-backed
check at the end resolves the fixture Projects' parts as ``lens_source`` reads them.
"""

from __future__ import annotations

from decimal import Decimal
import hashlib
import json
from pathlib import Path
import unittest

from os_optics_kit import workflow_common as wc
from os_optics_kit.cad import lens_model as lm
from os_optics_kit.cad import lens_spec as ls
from tests.workflow_fixtures import TempDir, requires_engine

AR = lm.Coating("AR-VIS", "ANTI_REFLECTION", "Visible AR R=0.5%")
BK7 = lm.Material("N-BK7", "N-BK7", "SCHOTT")
DECLARED = lm.PartSource("L1", None, "DECLARED", model_id="L1")


def circle(radius: str) -> lm.Outline:
    return lm.Outline(lm.CIRCLE, (float(radius), float(radius)), (radius, radius))


def rectangle(hx: str, hy: str) -> lm.Outline:
    return lm.Outline(lm.RECTANGLE, (float(hx), float(hy)), (hx, hy))


def surface(sid: str, role: str, z: float = 0.0, radius: str | None = None, **extra) -> lm.LensSurface:
    return lm.LensSurface(sid, role, z, radius_text=radius, **extra)


def part(element_id: str = "L1", front: lm.LensSurface | None = None, back: lm.LensSurface | None = None, *,
         outline: lm.Outline | None = None, ct: str = "5", group: tuple[str, ...] = (),
         notes: tuple[str, ...] = ()) -> lm.LensPart:
    front = front or surface("S1", lm.FRONT, 0.0, "50", clear_aperture=circle("10"), coating=AR)
    back = back or surface("S2", lm.BACK, float(ct), "-50", clear_aperture=circle("10"))
    return lm.LensPart(element_id, DECLARED, BK7, outline or circle("12.7"), front, back, ct, group=group,
                       notes=notes)


def biconvex() -> lm.LensPart:
    return part()


def plano_convex_annulus() -> lm.LensPart:
    return part("L2", surface("S1", lm.FRONT, 0.0, "30", clear_aperture=circle("8"), edge=circle("9")),
                surface("S2", lm.BACK, 4.0, None, clear_aperture=circle("11")), ct="4")


def asphere() -> lm.LensPart:
    return part("L3", surface("S1", lm.FRONT, 0.0, "31.3825470238", conic_text="-1.77523262751",
                              coefficients_text=("0.00000206374318835", "-0.000000001"), clear_aperture=circle("10")),
                surface("S2", lm.BACK, 6.0, None), ct="6")


def doublet() -> tuple[lm.LensPart, lm.LensPart]:
    g1 = part("D1:G1", surface("S1", lm.FRONT, 0.0, "60", coating=AR), surface("S2", lm.BACK, 6.0, "-40"),
              ct="6", group=("D1:G2",))
    g2 = part("D1:G2", surface("S2", lm.FRONT, 0.0, "-40"), surface("S3", lm.BACK, 2.5, "-150", coating=AR),
              ct="2.5", group=("D1:G1",))
    return g1, g2


def cylinder() -> lm.LensPart:
    return part("C1", surface("S1", lm.FRONT, 0.0, "25.979142", cylinder_axis="X",
                              clear_aperture=rectangle("9", "4.5")),
                surface("S2", lm.BACK, 5.0, None), outline=rectangle("10", "5"))


def axicon() -> lm.LensPart:
    return part("AX", surface("S1", lm.FRONT, 0.0, None, linear_text="0.0873"), surface("S2", lm.BACK, 5.0, None))


FULL_SURFACE = {"radius_tolerance": {"mm": 0.05}, "form": "3/ 2(0.5)", "imperfections": "5/ 3×0.16",
                "coating": "AR 400-700 nm, Ravg < 0.5%"}


def spec_document(defaults=None, parts=None, **top) -> dict:
    document = {"schema": ls.SCHEMA, "schema_version": ls.SCHEMA_VERSION, **top}
    if defaults is not None:
        document["defaults"] = defaults
    if parts is not None:
        document["parts"] = parts
    return document


def complete_defaults() -> dict:
    return {"centre_thickness_tolerance": 0.1, "outline_tolerance": {"plus": 0, "minus": 0.05},
            "centering": "4/ 3'", "surfaces": {"*": dict(FULL_SURFACE)}}


class SpecFile:
    """Write a spec (dict or raw text/bytes) to a temporary file and load it."""

    def __init__(self, content):
        self.content = content

    def __enter__(self) -> Path:
        self._dir = TempDir()
        path = self._dir.__enter__() / "spec.json"
        content = self.content
        if isinstance(content, dict):
            content = json.dumps(content, ensure_ascii=False)
        if isinstance(content, str):
            content = content.encode("utf-8")
        path.write_bytes(content)
        return path

    def __exit__(self, *exc):
        self._dir.__exit__(*exc)


def load(content) -> ls.SpecDocument:
    with SpecFile(content) as path:
        return ls.load_spec(path)


class LoadSpecTests(unittest.TestCase):
    def refused(self, content, code="SPEC_INVALID") -> wc.WorkflowError:
        with self.assertRaises(wc.WorkflowError) as caught:
            load(content)
        self.assertEqual(caught.exception.code, code, caught.exception.as_dict())
        return caught.exception

    def test_documented_example_loads(self):
        doc = ls.__doc__ or ""
        start = doc.index("    {")
        end = doc.index("\n    }\n", start) + 6
        example = "\n".join(line[4:] for line in doc[start:end].splitlines())
        spec = load(example)
        self.assertEqual(spec.name, "spec.json")
        self.assertEqual(set(spec.parts), {"L1", "D1:G1"})
        self.assertEqual(spec.defaults["centering"], "4/ 3'")

    def test_identity_and_bom(self):
        data = json.dumps(spec_document()).encode("utf-8")
        spec = load(b"\xef\xbb\xbf" + data)
        self.assertEqual(spec.sha256, hashlib.sha256(b"\xef\xbb\xbf" + data).hexdigest())
        self.assertEqual((spec.defaults, spec.parts), ({}, {}))

    def test_unreadable(self):
        with TempDir() as tmp:
            for path in (tmp / "absent.json", tmp):
                with self.assertRaises(wc.WorkflowError) as caught:
                    ls.load_spec(path)
                self.assertEqual(caught.exception.code, "SPEC_UNREADABLE")
        self.refused(b"{not json", "SPEC_UNREADABLE")
        self.refused(b"\xff\xfe{}", "SPEC_UNREADABLE")
        self.refused('{"schema": "os-optics-kit.lens-spec", "schema_version": 1, "defaults": {"centering": NaN}}',
                     "SPEC_UNREADABLE")
        self.refused('{"schema": "os-optics-kit.lens-spec", "schema": "x", "schema_version": 1}', "SPEC_UNREADABLE")

    def test_header(self):
        self.assertEqual(self.refused({"schema_version": 1}).details["field"], "schema")
        self.assertEqual(self.refused({"schema": "other", "schema_version": 1}).details["field"], "schema")
        for version in (2, True, "1"):
            error = self.refused({"schema": ls.SCHEMA, "schema_version": version})
            self.assertEqual(error.details["field"], "schema_version")
        self.assertEqual(self.refused(spec_document(extra=1)).details["field"], "extra")
        self.assertEqual(self.refused(spec_document(parts=[])).details["field"], "parts")

    def test_field_paths_of_problems(self):
        cases = [
            ({"parts": {"L1": {"colour": "red"}}}, "parts.L1.colour"),
            ({"parts": {"L1": {"centre_thickness_tolerance": -0.1}}}, "parts.L1.centre_thickness_tolerance"),
            ({"parts": {"L1": {"centre_thickness_tolerance": "0.1"}}}, "parts.L1.centre_thickness_tolerance"),
            ({"parts": {"L1": {"centre_thickness_tolerance": True}}}, "parts.L1.centre_thickness_tolerance"),
            ({"parts": {"L1": {"centre_thickness_tolerance": 0}}}, "parts.L1.centre_thickness_tolerance"),
            ({"parts": {"L1": {"outline_tolerance": {"plus": 0.1}}}}, "parts.L1.outline_tolerance.minus"),
            ({"parts": {"L1": {"outline_tolerance": {"plus": 0.1, "minus": -1}}}}, "parts.L1.outline_tolerance.minus"),
            ({"parts": {"L1": {"centering": "3/ 2'"}}}, "parts.L1.centering"),
            ({"parts": {"L1": {"centering": "4/"}}}, "parts.L1.centering"),
            ({"parts": {"L1": {"surfaces": {"S1": {"form": "5/ 3×0.16"}}}}}, "parts.L1.surfaces.S1.form"),
            ({"parts": {"L1": {"surfaces": {"S1": {"imperfections": "3×0.16"}}}}},
             "parts.L1.surfaces.S1.imperfections"),
            ({"parts": {"L1": {"surfaces": {"S1": {"laser_damage": "10 J/cm²"}}}}},
             "parts.L1.surfaces.S1.laser_damage"),
            ({"parts": {"L1": {"surfaces": {"S1": {"radius_tolerance": {"percent": 100}}}}}},
             "parts.L1.surfaces.S1.radius_tolerance.percent"),
            ({"parts": {"L1": {"surfaces": {"S1": {"radius_tolerance": {"mm": 0.1, "percent": 1}}}}}},
             "parts.L1.surfaces.S1.radius_tolerance"),
            ({"parts": {"L1": {"surfaces": {"S1": {"chamfer": {"width_mm": 0.3, "angle_deg": 90}}}}}},
             "parts.L1.surfaces.S1.chamfer.angle_deg"),
            ({"parts": {"L1": {"surfaces": {"S1": {"chamfer": {"width_mm": 0.3}}}}}},
             "parts.L1.surfaces.S1.chamfer.angle_deg"),
            ({"parts": {"L1": {"surfaces": {"S1": {"chamfer": "small"}}}}}, "parts.L1.surfaces.S1.chamfer"),
            ({"parts": {"L1": {"surfaces": {"S1": {"coating": "AR\nV"}}}}}, "parts.L1.surfaces.S1.coating"),
            ({"parts": {"L1": {"surfaces": {"S1": {"coating": "增透膜"}}}}}, "parts.L1.surfaces.S1.coating"),
            ({"parts": {"L1": {"title": "lens ☃"}}}, "parts.L1.title"),
            ({"parts": {"L1": {"title": "x" * 81}}}, "parts.L1.title"),
            ({"parts": {"L1": {"title": "  "}}}, "parts.L1.title"),
            ({"parts": {"L1": {"material": {"bubbles": "2/ 1;1"}}}}, "parts.L1.material.bubbles"),
            ({"parts": {"L1": {"material": {"grade": "A"}}}}, "parts.L1.material.grade"),
            ({"parts": {"L1": {"notes": "one"}}}, "parts.L1.notes"),
            ({"parts": {"L1": {"notes": ["x"] * 13}}}, "parts.L1.notes"),
            ({"parts": {"L1": {"surfaces": None}}}, "parts.L1.surfaces"),
            ({"parts": {"L1": []}}, "parts.L1"),
            ({"defaults": {"part_number": "P-1"}}, "defaults.part_number"),
            ({"defaults": {"surfaces": {"S1": {"form": "3/ 2(0.5)"}}}}, "defaults.surfaces.S1"),
        ]
        for extra, field in cases:
            with self.subTest(field=field, extra=extra):
                self.assertEqual(self.refused(spec_document(**extra)).details["field"], field)

    def test_greek_and_windows_1252_accepted(self):
        spec = load(spec_document(parts={"L1": {
            "title": "Lens λ/4 Ø25.4 ±0.1 µm σ", "centering": "4/ 1'",
            "surfaces": {"S1": {"laser_damage": "6/ 10 J/cm²; 1064 nm; 10 ns", "form": " 3/ 2(0.5/0.2) RMSi < 0.1 "}},
            "material": "N-BK7 (SCHOTT) – Grade A"}}))
        entry = spec.parts["L1"]
        self.assertEqual(entry["surfaces"]["S1"]["form"], "3/ 2(0.5/0.2) RMSi < 0.1")
        self.assertEqual(entry["material"], {"designation": "N-BK7 (SCHOTT) – Grade A"})

    def test_numbers_keep_their_decimal_text(self):
        spec = load('{"schema": "os-optics-kit.lens-spec", "schema_version": 1, '
                    '"defaults": {"centre_thickness_tolerance": 0.050, "outline_tolerance": 5E-2}}')
        resolved = ls.resolve(biconvex(), spec)
        self.assertEqual(resolved.centre_thickness_tolerance, lm.Tolerance("0.050", "0.050"))
        self.assertEqual(resolved.outline_tolerance, lm.Tolerance("0.05", "0.05"))
        self.assertEqual(resolved.centre_thickness_tolerance.text(), "±0.050")


class PartKeyTests(unittest.TestCase):
    IDS = ("L1", "L2", "D1", "D1:G1", "D1:G2", "SN", "SN/L4", "SN/L4:G1", "SN/L4:G2", "SN/L5", "T1")

    def check(self, *keys):
        ls.check_part_keys(load(spec_document(parts={key: {} for key in keys})), self.IDS)

    def test_part_keys(self):
        self.check("L1", "D1:G2", "SN/L4:G1", "SN/L5", "T1")
        with self.assertRaises(wc.WorkflowError) as caught:
            self.check("L1", "L9")
        self.assertEqual(caught.exception.code, "SPEC_PART_UNKNOWN")
        self.assertEqual(caught.exception.details["part"], "L9")
        self.assertIn("SN/L4:G1", caught.exception.details["parts"])
        self.assertNotIn("SN", caught.exception.details["parts"])
        for key, inside in (("D1", ["D1:G1", "D1:G2"]), ("SN/L4", ["SN/L4:G1", "SN/L4:G2"]),
                            ("SN", ["SN/L4:G1", "SN/L4:G2", "SN/L5"])):
            with self.subTest(key=key), self.assertRaises(wc.WorkflowError) as caught:
                self.check(key)
            self.assertEqual(caught.exception.code, "SPEC_PART_UNKNOWN")
            self.assertEqual(caught.exception.details["parts"], inside)


class RequiredFieldTests(unittest.TestCase):
    def test_rule(self):
        self.assertEqual(ls.required_fields(biconvex()), (
            "outline_tolerance", "centre_thickness_tolerance", "centering",
            "surfaces.S1.radius_tolerance", "surfaces.S1.form", "surfaces.S1.imperfections", "surfaces.S1.coating",
            "surfaces.S2.radius_tolerance", "surfaces.S2.form", "surfaces.S2.imperfections"))
        plane = ls.required_fields(plano_convex_annulus())
        self.assertNotIn("surfaces.S2.radius_tolerance", plane)
        self.assertIn("surfaces.S2.form", plane)
        self.assertNotIn("surfaces.S1.radius_tolerance", ls.required_fields(axicon()))
        self.assertIn("surfaces.S1.radius_tolerance", ls.required_fields(asphere()))
        self.assertIn("surfaces.S1.radius_tolerance", ls.required_fields(cylinder()))


class ResolveTests(unittest.TestCase):
    def test_without_spec_everything_required_is_missing(self):
        resolved = ls.resolve(doublet()[0], None)
        self.assertEqual(resolved.missing, ls.required_fields(doublet()[0]))
        self.assertFalse(resolved.complete)
        self.assertEqual(resolved.part_number, "D1-G1")
        self.assertEqual(resolved.sources, {"part_number": "element_id"})
        self.assertIsNone(resolved.surface("S1").form)

    def test_complete_from_defaults(self):
        spec = load(spec_document(defaults=complete_defaults(), parts={"L1": {"part_number": "OSK-1001"}}))
        resolved = ls.resolve(biconvex(), spec)
        self.assertEqual(resolved.missing, ())
        self.assertTrue(resolved.complete)
        self.assertEqual(resolved.part_number, "OSK-1001")
        self.assertEqual(resolved.outline_tolerance, lm.Tolerance("0", "0.05"))
        self.assertEqual(resolved.surface("S2").radius_tolerance, lm.Tolerance("0.05", "0.05"))
        self.assertEqual(resolved.sources["part_number"], "spec:parts.L1")
        self.assertEqual(resolved.sources["surfaces.S1.form"], "spec:defaults.surfaces.*")
        self.assertEqual(resolved.sources["centering"], "spec:defaults")

    def test_precedence_and_null(self):
        defaults = complete_defaults()
        defaults["material"] = {"stress_birefringence": "0/ 20", "bubbles": "1/ 3×0.16"}
        defaults["notes"] = ["Shared note."]
        parts = {"L1": {"centering": "4/ 1'", "material": {"designation": "N-BK7 (SCHOTT)", "bubbles": None},
                        "notes": ["Own note."],
                        "surfaces": {"*": {"form": "3/ 1(0.5)", "imperfections": None},
                                     "S2": {"form": "3/ 5(1)", "radius_tolerance": {"percent": 0.5},
                                            "chamfer": "none"}}}}
        resolved = ls.resolve(biconvex(), load(spec_document(defaults=defaults, parts=parts)))
        self.assertEqual(resolved.centering, "4/ 1'")
        self.assertEqual(resolved.surface("S1").form, "3/ 1(0.5)")
        self.assertEqual(resolved.surface("S2").form, "3/ 5(1)")
        self.assertEqual(resolved.sources["surfaces.S1.form"], "spec:parts.L1.surfaces.*")
        self.assertEqual(resolved.sources["surfaces.S2.form"], "spec:parts.L1.surfaces.S2")
        self.assertEqual(resolved.surface("S2").radius_tolerance, lm.Tolerance("0.5", "0.5", "%"))
        self.assertEqual(resolved.surface("S2").chamfer, lm.Chamfer(none=True))
        self.assertEqual(resolved.material_designation, "N-BK7 (SCHOTT)")
        self.assertEqual(resolved.stress_birefringence, "0/ 20")
        self.assertIsNone(resolved.bubbles)
        self.assertNotIn("material.bubbles", resolved.sources)
        self.assertEqual(resolved.missing, ("surfaces.S1.imperfections", "surfaces.S2.imperfections"))
        self.assertEqual(resolved.notes, ("Shared note.", "Own note."))

    def test_other_parts_entries_do_not_apply(self):
        spec = load(spec_document(parts={"L2": {"centering": "4/ 1'"}}))
        self.assertIsNone(ls.resolve(biconvex(), spec).centering)

    def test_surface_not_in_part(self):
        spec = load(spec_document(parts={"D1:G2": {"surfaces": {"S1": {"form": "3/ 2(0.5)"}}}}))
        with self.assertRaises(wc.WorkflowError) as caught:
            ls.resolve(doublet()[1], spec)
        self.assertEqual(caught.exception.code, "SPEC_INVALID")
        self.assertEqual(caught.exception.details["field"], "parts.D1:G2.surfaces.S1")
        self.assertEqual(caught.exception.details["surfaces"], ["S2", "S3"])
        ls.resolve(doublet()[0], spec)  # an entry for another part is not checked against this one

    def test_a_tolerance_must_leave_a_positive_lower_limit(self):
        """``5 ±6`` or ``R 50 ±60`` specify limits through zero (a radius into the other sign): refused, naming the
        field where the tolerance was stated."""

        cases = [
            ({"defaults": {"centre_thickness_tolerance": 6}}, "defaults.centre_thickness_tolerance", "-1"),
            ({"parts": {"L1": {"centre_thickness_tolerance": {"plus": 0, "minus": 5}}}},
             "parts.L1.centre_thickness_tolerance", "0"),
            ({"parts": {"L1": {"outline_tolerance": {"plus": 0, "minus": 30}}}}, "parts.L1.outline_tolerance", "-4.6"),
            ({"defaults": {"surfaces": {"*": {"radius_tolerance": 60}}}}, "defaults.surfaces.*.radius_tolerance",
             "-10"),
            ({"parts": {"L1": {"surfaces": {"S2": {"radius_tolerance": {"mm": 50}}}}}},
             "parts.L1.surfaces.S2.radius_tolerance", "0"),
            ({"parts": {"L1": {"surfaces": {"S1": {"chamfer": {"width_mm": 0.1, "angle_deg": 45,
                                                               "width_tolerance_mm": 0.2}}}}}},
             "parts.L1.surfaces.S1.chamfer", "-0.1"),
        ]
        for document, field, lower in cases:
            with self.subTest(field):
                with self.assertRaises(wc.WorkflowError) as caught:
                    ls.resolve(biconvex(), load(spec_document(**document)))
                self.assertEqual(caught.exception.code, "SPEC_INVALID")
                self.assertEqual(caught.exception.details["field"], field)
                self.assertEqual(caught.exception.details["lower_mm"], lower)
        # a tight tolerance that leaves a positive lower limit is accepted, a rectangle's smaller width counts
        ls.resolve(biconvex(), load(spec_document(defaults={"centre_thickness_tolerance": 4.999})))
        with self.assertRaises(wc.WorkflowError):
            ls.resolve(cylinder(), load(spec_document(defaults={"outline_tolerance": {"plus": 0, "minus": 100}})))

    def test_radius_tolerance_on_a_plane(self):
        spec = load(spec_document(parts={"L2": {"surfaces": {"S2": {"radius_tolerance": 0.1}}}}))
        with self.assertRaises(wc.WorkflowError) as caught:
            ls.resolve(plano_convex_annulus(), spec)
        self.assertEqual(caught.exception.details["field"], "parts.L2.surfaces.S2.radius_tolerance")
        resolved = ls.resolve(plano_convex_annulus(), load(spec_document(defaults=complete_defaults())))
        self.assertIsNone(resolved.surface("S2").radius_tolerance)
        self.assertNotIn("surfaces.S2.radius_tolerance", resolved.sources)
        self.assertEqual(resolved.missing, ())

    def test_coating_rule(self):
        defaults = complete_defaults()
        del defaults["surfaces"]["*"]["coating"]
        g1, g2 = doublet()
        spec = load(spec_document(defaults=defaults))
        self.assertEqual(ls.resolve(g1, spec).missing, ("surfaces.S1.coating",))
        self.assertEqual(ls.resolve(g2, spec).missing, ("surfaces.S3.coating",))
        # a "*" coating coats the air surfaces, not the cemented one; stated on it, it stays
        spec = load(spec_document(defaults=complete_defaults(), parts={"D1:G2": {"surfaces": {"S2": {
            "coating": "Dichroic, see spec DC-1"}}}}))
        self.assertIsNone(ls.resolve(g1, spec).surface("S2").coating)
        self.assertEqual(ls.resolve(g1, spec).surface("S1").coating, FULL_SURFACE["coating"])
        self.assertEqual(ls.resolve(g2, spec).surface("S2").coating, "Dichroic, see spec DC-1")
        self.assertEqual(ls.cemented_surfaces(g1), ("S2",))
        self.assertEqual(ls.cemented_surfaces(g2), ("S2",))
        self.assertEqual(ls.cemented_surfaces(biconvex()), ())


class TableTests(unittest.TestCase):
    def tables(self, lens: lm.LensPart, spec: dict | None = None) -> dict:
        return ls.drawing_tables(lens, ls.resolve(lens, None if spec is None else load(spec)))

    def rows(self, tables: dict) -> dict[str, list[str]]:
        return {row[0]: row[1:] for row in tables["iso_table"]["rows"]}

    def assert_printable(self, value):
        if isinstance(value, str):
            self.assertTrue(all(ls.printable_char(ch) for ch in value), value)
        elif isinstance(value, dict):
            for item in value.values():
                self.assert_printable(item)
        else:
            for item in value:
                self.assert_printable(item)

    def test_complete_biconvex(self):
        defaults = complete_defaults()
        defaults["surfaces"]["*"]["chamfer"] = {"width_mm": 0.3, "angle_deg": 45, "width_tolerance_mm": 0.1}
        defaults["material"] = {"designation": "N-BK7 (SCHOTT)", "stress_birefringence": "0/ 20"}
        tables = self.tables(biconvex(), spec_document(defaults=defaults))
        self.assertEqual(set(tables), {"iso_table", "asphere_tables", "diffractive_tables", "notes", "missing"})
        self.assertEqual(tables["iso_table"]["columns"], ["Left surface S1", "Material", "Right surface S2"])
        rows = self.rows(tables)
        self.assertEqual(rows["R"], ["50 CX ±0.05", "", "50 CX ±0.05"])
        self.assertEqual(rows["Øe"], ["20", "", "20"])
        self.assertEqual(rows["Protective chamfer"], ["0.3 ±0.1 × 45°", "", "0.3 ±0.1 × 45°"])
        self.assertEqual(rows["Coating"][0], "AR 400-700 nm, Ravg < 0.5%")
        self.assertEqual(rows["Surface texture"], ["-", "", "-"])
        self.assertEqual(rows["3/ Surface form"], ["3/ 2(0.5)", "", "3/ 2(0.5)"])
        self.assertEqual(rows["4/ Centering"], ["4/ 3'", "", "4/ 3'"])
        self.assertEqual(rows["5/ Surface imperfections"], ["5/ 3×0.16", "", "5/ 3×0.16"])
        self.assertEqual(rows["6/ Laser damage threshold"], ["-", "", "-"])
        self.assertEqual(rows["Material"], ["", "N-BK7 (SCHOTT)", ""])
        self.assertEqual(rows["0/ Stress birefringence"], ["", "0/ 20", ""])
        self.assertEqual(rows["1/ Bubbles and inclusions"], ["", "-", ""])
        self.assertEqual(tables["asphere_tables"], [])
        self.assertEqual(tables["diffractive_tables"], [])
        self.assertEqual(tables["missing"], [])
        notes = "\n".join(tables["notes"])
        self.assertIn("Dimensions in mm", notes)
        self.assertIn("numbered along the model axis: S1 (left)", notes)
        self.assertIn("S1: design model coating Visible AR R=0.5% (AR-VIS), ANTI_REFLECTION; design information", notes)
        self.assertNotIn("Material: the design model", notes)
        self.assert_printable(tables)
        self.assertEqual(tables, self.tables(biconvex(), spec_document(defaults=defaults)))

    def test_a_datum_the_drawing_does_not_mark_is_noted(self):
        defaults = {**complete_defaults(), "centering": "4/ 3' A"}
        notes = self.tables(biconvex(), spec_document(defaults=defaults))["notes"]
        self.assertIn("4/: datum A is not marked on this drawing.", notes)
        self.assertFalse([note for note in notes if "axis of the outline" in note])

    def test_draft_marks_missing_and_unspecified(self):
        tables = self.tables(biconvex())
        rows = self.rows(tables)
        self.assertEqual(rows["R"], ["50 CX, tolerance missing", "", "50 CX, tolerance missing"])
        self.assertEqual(rows["Coating"], ["missing", "", "-"])
        self.assertEqual(rows["3/ Surface form"], ["missing", "", "missing"])
        self.assertEqual(rows["4/ Centering"], ["missing", "", "missing"])
        self.assertEqual(rows["Protective chamfer"], ["-", "", "-"])
        self.assertEqual(rows["Material"], ["", "N-BK7 (SCHOTT)", ""])
        self.assertIn("Material: the design model's N-BK7 (SCHOTT); no designation specified.", tables["notes"])
        self.assertEqual(tables["missing"][0], "outline_tolerance: outline tolerance (diameter)")
        self.assertIn("surfaces.S1.coating: S1 coating (the model coats it with Visible AR R=0.5% (AR-VIS))",
                      tables["missing"])
        self.assertEqual(len(tables["missing"]), len(ls.required_fields(biconvex())))

    def test_plane_and_flat_annulus(self):
        tables = self.tables(plano_convex_annulus())
        rows = self.rows(tables)
        self.assertEqual(rows["R"], ["30 CX, tolerance missing", "", "PL"])
        self.assertEqual(rows["Øe"], ["16", "", "22"])
        self.assertIn("S1: optical surface within Ø18, then a flat annulus (perpendicular to the axis) out to the "
                      "outline.", tables["notes"])

    def test_concave_surfaces(self):
        lens = part("N1", surface("S1", lm.FRONT, 0.0, "-80"), surface("S2", lm.BACK, 3.0, "80"), ct="3")
        self.assertEqual(self.rows(self.tables(lens))["R"][::2], ["80 CC, tolerance missing"] * 2)
        g2 = doublet()[1]
        self.assertEqual(self.rows(self.tables(g2))["R"][::2], ["40 CC, tolerance missing", "150 CX, tolerance missing"])

    def test_asphere_table(self):
        tables = self.tables(asphere())
        self.assertEqual(self.rows(tables)["R"][0], "31.3825470238 CX ASPH, tolerance missing")
        [table] = tables["asphere_tables"]
        self.assertEqual(table["surface_id"], "S1")
        self.assertEqual(table["title"], "Asphere S1 (ISO 10110-12)")
        self.assertEqual(table["equation"], "z(h) = h²/(R·(1 + sqrt(1 - (1 + k)·h²/R²))) + A4·h^4 + A6·h^6")
        rows = {row[0]: row[1:] for row in table["rows"]}
        self.assertEqual(rows["R"], ["31.3825470238", "mm"])
        self.assertEqual(rows["k"], ["-1.77523262751", "-"])
        self.assertEqual(rows["A4"], ["2.06374318835E-6", "mm^-3"])
        self.assertEqual(rows["A6"], ["-1E-9", "mm^-5"])
        self.assertIn("into the glass", rows["z"][0])
        self.assertIn("S1: aspheric surface, see the table Asphere S1.", tables["notes"])
        self.assert_printable(tables)

    def test_axicon_and_cylinder(self):
        tables = self.tables(axicon())
        self.assertEqual(self.rows(tables)["R"][0], "ASPH, no base radius")
        [table] = tables["asphere_tables"]
        self.assertEqual(table["equation"], "z(h) = A1·h")
        self.assertEqual({row[0]: row[1] for row in table["rows"]}["A1"], "0.0873")
        tables = self.tables(cylinder())
        rows = self.rows(tables)
        self.assertEqual(rows["R"][0], "25.979142 CX cyl. X, tolerance missing")
        self.assertEqual(rows["Øe"][0], "18 × 9")
        self.assertEqual(tables["asphere_tables"], [])
        self.assertIn("S1: cylindrical surface, straight along X.", tables["notes"])
        self.assertIn("Outline 20 × 10; the outline tolerance applies to both widths.", tables["notes"])
        self.assertEqual(tables["missing"][0], "outline_tolerance: outline tolerance (both widths)")
        acyl = part("C2", surface("S1", lm.FRONT, 0.0, "20", conic_text="-1", cylinder_axis="Y"),
                    surface("S2", lm.BACK, 5.0, None), outline=rectangle("10", "5"))
        [table] = self.tables(acyl)["asphere_tables"]
        self.assertIn("|x|, cylindrical surface straight along Y", {row[0]: row[1] for row in table["rows"]}["h"])

    def test_cemented_element(self):
        g1, _ = doublet()
        tables = self.tables(g1, spec_document(defaults=complete_defaults()))
        self.assertEqual(self.rows(tables)["Coating"], [FULL_SURFACE["coating"], "", "cemented"])
        self.assertIn("Cemented group: cemented to D1:G2 (cemented surface S2).", tables["notes"])

    def test_texts_from_the_project_are_made_printable(self):
        lens = lm.LensPart("透镜", DECLARED, lm.Material("H-K9L", "成都光明 H-K9L"), circle("5"),
                           surface("S1", lm.FRONT, 0.0, "20", coating=lm.Coating("AR", None, "增透")),
                           surface("S2", lm.BACK, 2.0, None), "2", notes=("阵列 2 × 1",))
        resolved = ls.resolve(lens, None)
        self.assertEqual(resolved.part_number, "__")
        self.assert_printable(ls.drawing_tables(lens, resolved))

    def test_spec_notes_and_part_notes(self):
        lens = part(notes=("Array member: 1 of 2 cells.",))
        tables = self.tables(lens, spec_document(defaults={"notes": ["Edges fine ground."]}))
        self.assertEqual(tables["notes"][-2:], ["Array member: 1 of 2 cells.", "Edges fine ground."])
        spec = spec_document(parts={"L1": {"surfaces": {"S2": {"coating": "Protective SiO2"}}}})
        self.assertIn("S2: coating specified; the design model has no coating on this surface.",
                      self.tables(biconvex(), spec)["notes"])


class TextHelperTests(unittest.TestCase):
    def test_file_stem(self):
        cases = {"OSK-1001": "OSK-1001", "SN-L4-G1": "SN-L4-G1", "A/B:C": "A_B_C", "  lens 1  ": "lens_1",
                 "..hidden": "hidden", "Ø25 lens": "25_lens", "λ/4": "4", "αβ": "part", "CON": "CON_",
                 "com1.v2": "com1.v2_", "LPT9": "LPT9_", "CONSOLE": "CONSOLE", "x" * 80: "x" * 64,
                 "P.1.": "P.1"}
        for number, stem in cases.items():
            with self.subTest(number=number):
                self.assertEqual(ls.file_stem(number), stem)

    def test_coefficient_text_is_exact(self):
        cases = {"0.00000206374318835": "2.06374318835E-6", "-0.000000001": "-1E-9", "0.0873": "0.0873",
                 "0": "0", "0.001": "0.001", "1500000": "1.5E6", "-12.50": "-12.5", "1E-20": "1E-20",
                 "0.00012300": "1.23E-4"}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(ls.coefficient_text(text), expected)
                self.assertEqual(Decimal(ls.coefficient_text(text)), Decimal(text))

    def test_printable(self):
        self.assertEqual(ls.printable("Ø±°×µλΩω€"), "Ø±°×µλΩω€")
        self.assertEqual(ls.printable("a☃b\tc增"), "a?b?c?")
        self.assertEqual(ls.printable("≤≥≈∞ ά"), "≤≥≈∞ ?")  # exactly what the PDF prints


@requires_engine
class EngineFixtureTests(unittest.TestCase):
    """The fixture Projects' parts as ``lens_source`` reads them: every part resolves, the rule fits its surfaces and
    every table text is printable."""

    def test_fixture_parts(self):
        try:
            from os_optics_kit.cad import lens_source
        except ImportError as exc:  # pragma: no cover - the Engine side ships with this module
            self.fail(f"lens_source is not importable: {exc}")
        from tests import lens_export_fixtures as fx

        with TempDir() as tmp:
            checked = 0
            for name, requested in (("several_lenses_project", ["L1", "L2", "L3", "D1", "C1"]),
                                    ("compound_project", ["OBJ"])):
                path = tmp / f"{name}.json"
                path.write_text(json.dumps(getattr(fx, name)()), encoding="utf-8")
                selection = lens_source.read_selection(path, requested)
                for lens in selection.parts:
                    spec = load(spec_document(defaults=complete_defaults(),
                                              parts={lens.element_id: {"part_number": f"P-{checked}"}}))
                    ls.check_part_keys(spec, selection.lens_ids)
                    resolved = ls.resolve(lens, spec)
                    self.assertEqual(resolved.missing, (), lens.element_id)
                    draft = ls.resolve(lens, None)
                    self.assertEqual(draft.missing, ls.required_fields(lens))
                    for tables in (ls.drawing_tables(lens, resolved), ls.drawing_tables(lens, draft)):
                        TableTests().assert_printable(tables)
                        self.assertEqual(len(tables["asphere_tables"]), sum(s.is_aspheric for s in lens.surfaces))
                    checked += 1
            self.assertGreaterEqual(checked, 6)


if __name__ == "__main__":
    unittest.main()
