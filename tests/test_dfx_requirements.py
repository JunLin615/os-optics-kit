"""The DFX requirements file (``dfx.requirements``): strict validation with every problem listed, part keys against
the Project, layering (part surface, part ``*``, defaults ``*``; ``null`` hides), merging with a lens spec (numeric
tolerances used, ISO texts carried as declarations, the requirements file wins per field) and the recorded sources."""

from __future__ import annotations

from decimal import Decimal
import json
import unittest

from tests import dfx_fixtures_dft as fx
from tests.dfx_fixtures_dft import SPEC, parse, spec_document
from tests.workflow_fixtures import TempDir

from os_optics_kit import workflow_common as wc
from os_optics_kit.cad import lens_model as lm
from os_optics_kit.dfx import requirements as rq


def refusal(data: bytes) -> wc.WorkflowError:
    try:
        rq.parse(data, "req.json")
    except wc.WorkflowError as exc:
        return exc
    raise AssertionError("no refusal")


def problems(document) -> list[dict]:
    exc = refusal(json.dumps(document).encode("utf-8"))
    assert exc.code == "REQUIREMENTS_INVALID", exc.code
    return exc.details["problems"]


class LoadTests(unittest.TestCase):
    def test_valid_document_reads_numbers_exactly(self):
        doc = parse(fx.requirements(
            {"L1": {"centre_thickness_tolerance_mm": "0.050", "outline_tolerance_mm": {"plus": 0, "minus": "0.05"},
                    "surfaces": {"S1": {"form": {"pv": {"value": "100", "unit": "nm"}, "rms": None,
                                                 "test_domain": {"diameter_mm": 36}},
                                        "slope_error": {"value": "1", "unit": "um/mm", "window_mm": "1"},
                                        "radius_tolerance": {"percent": "0.1"}}}}},
            {"surfaces": {"*": {"form": {"text": "3/ 2(0.5)"}}}}))
        entry = doc.parts["L1"]
        self.assertEqual(entry["centre_thickness_tolerance_mm"], {"plus": Decimal("0.050"), "minus": Decimal("0.050")})
        self.assertEqual(entry["outline_tolerance_mm"], {"plus": Decimal(0), "minus": Decimal("0.05")})
        form = entry["surfaces"]["S1"]["form"]
        self.assertEqual(form["pv"], {"value": Decimal("100"), "unit": "nm"})
        self.assertEqual(form["test_domain"], {"diameter_mm": Decimal(36)})
        self.assertEqual(doc.defaults["surfaces"]["*"]["form"], {"text": "3/ 2(0.5)"})
        self.assertEqual(len(doc.sha256), 64)
        self.assertEqual(doc.name, "req.json")

    def test_json_floats_are_read_as_exact_decimals(self):
        doc = rq.parse(b'{"schema": "os-optics-kit.dfx-requirements", "schema_version": 1, '
                       b'"parts": {"L1": {"centre_thickness_tolerance_mm": 0.1}}}', "r.json")
        self.assertEqual(doc.parts["L1"]["centre_thickness_tolerance_mm"]["plus"], Decimal("0.1"))

    def test_every_problem_is_listed_with_code_and_path(self):
        found = problems({
            "schema": "os-optics-kit.dfx-requirements", "schema_version": 2, "extra": 1,
            "defaults": {"surfaces": {"S1": {"form": None}}},
            "parts": {"L1": {
                "centre_thickness_tolerance_mm": "-0.1",
                "outline_tolerance_mm": {"plus": 0, "minus": 0},
                "colour": "red",
                "surfaces": {"S1": {"form": {"pv": {"value": "1", "unit": "waves"}, "test_domain": "EVERYWHERE"},
                                    "slope_error": {"value": "NaN", "unit": "um/mm"},
                                    "radius_tolerance": {"percent": 100}},
                             "S2": {"form": {"rms": None}, "radius_tolerance": {"mm": 0.1, "percent": 1}},
                             "*": {"slope_error": {"value": "1", "unit": "deg"}}}}}})
        pairs = {(p["code"], p["path"]) for p in found}
        expected = {
            ("SCHEMA_MISMATCH", "schema_version"), ("UNKNOWN_FIELD", "extra"),
            ("BAD_WILDCARD", "defaults.surfaces.S1"),
            ("NOT_POSITIVE", "parts.L1.centre_thickness_tolerance_mm"),
            ("NOT_POSITIVE", "parts.L1.outline_tolerance_mm"),
            ("UNKNOWN_FIELD", "parts.L1.colour"),
            ("WRONG_UNIT", "parts.L1.surfaces.S1.form.pv.unit"),
            ("BAD_TEST_DOMAIN", "parts.L1.surfaces.S1.form.test_domain"),
            ("BAD_NUMBER", "parts.L1.surfaces.S1.slope_error.value"),
            ("NOT_POSITIVE", "parts.L1.surfaces.S1.radius_tolerance.percent"),
            ("MISSING_FIELD", "parts.L1.surfaces.S2.form"),
            ("BAD_TYPE", "parts.L1.surfaces.S2.radius_tolerance"),
            ("WRONG_UNIT", "parts.L1.surfaces.*.slope_error.unit"),
        }
        self.assertEqual(pairs, expected)
        for problem in found:
            self.assertTrue(problem["message"].startswith(problem["path"]), problem)

    def test_bad_values(self):
        cases = {"abc": "BAD_NUMBER", " 1": "BAD_NUMBER", "": "BAD_NUMBER", "Infinity": "BAD_NUMBER",
                 "NaN": "BAD_NUMBER", "0": "NOT_POSITIVE", "-0.1": "NOT_POSITIVE"}
        for text, code in cases.items():
            with self.subTest(text=text):
                found = problems(fx.requirements({"L1": {"centre_thickness_tolerance_mm": text}}))
                self.assertEqual([p["code"] for p in found], [code])
        for value in (True, None, [1], {"x": 1}):
            with self.subTest(value=value):
                document = fx.requirements({"L1": {"surfaces": {"S1": {"form": {"pv": {"value": value,
                                                                                        "unit": "nm"}}}}}})
                codes = [p["code"] for p in problems(document)]
                self.assertTrue(codes and set(codes) <= {"BAD_TYPE", "MISSING_FIELD"}, codes)

    def test_numbers_out_of_range_are_refused(self):
        # A number is read exactly; one with a huge exponent would be written out in full in every report.
        for text in ("1e999999", "1E+12", "1e-13", "-1e999999"):
            with self.subTest(text=text):
                slope = {"value": "0.36", "unit": "um/mm", "window_mm": text}
                found = problems(fx.requirements({"L1": {"surfaces": {"S1": {"slope_error": slope}}}}))
                self.assertEqual([(p["code"], p["path"]) for p in found][:1],
                                 [("BAD_NUMBER", "parts.L1.surfaces.S1.slope_error.window_mm")])
        for text in ("1e11", "999999999999", "1e-12", "0.000001"):
            with self.subTest(text=text):
                doc = parse(fx.requirements({"L1": {"centre_thickness_tolerance_mm": text}}))
                self.assertEqual(doc.parts["L1"]["centre_thickness_tolerance_mm"]["plus"], Decimal(text))
        found = problems(fx.requirements({"L1": {"outline_tolerance_mm": {"plus": "0", "minus": "1e999999"}}}))
        self.assertEqual([(p["code"], p["path"]) for p in found],
                         [("BAD_NUMBER", "parts.L1.outline_tolerance_mm.minus")])

    def test_form_definition(self):
        for definition in ("IRREGULARITY", "TOTAL"):
            doc = parse(fx.requirements({"L1": {"surfaces": {"S1": {"form": {
                "pv": {"value": "0.5", "unit": "um"}, "definition": definition}}}}}))
            form = rq.for_parts([fx.sphere_part()], doc)["L1"].surface("S1").form
            self.assertEqual(form.definition, definition)
            self.assertEqual(form.as_dict()["definition"], definition)
        doc = parse(fx.requirements({"L1": {"surfaces": {"S1": {"form": {"pv": {"value": "0.5", "unit": "um"}}}}}}))
        self.assertIsNone(rq.for_parts([fx.sphere_part()], doc)["L1"].surface("S1").form.definition)
        for bad in ("POWER", "irregularity", 1):
            found = problems(fx.requirements({"L1": {"surfaces": {"S1": {"form": {
                "pv": {"value": "0.5", "unit": "um"}, "definition": bad}}}}}))
            self.assertEqual([(p["code"], p["path"]) for p in found],
                             [("BAD_DEFINITION", "parts.L1.surfaces.S1.form.definition")], bad)

    def test_unreadable_files(self):
        self.assertEqual(refusal(b'{"schema": NaN}').code, "REQUIREMENTS_UNREADABLE")
        self.assertEqual(refusal(b'{"a": 1, "a": 2}').code, "REQUIREMENTS_UNREADABLE")
        self.assertEqual(refusal(b"\xff\xfe\x00").code, "REQUIREMENTS_UNREADABLE")
        with TempDir() as tmp:
            with self.assertRaises(wc.WorkflowError) as caught:
                rq.load_requirements(tmp / "missing.json")
            self.assertEqual(caught.exception.code, "REQUIREMENTS_UNREADABLE")
            path = fx.write_json(tmp, "r.json", fx.requirements({"L1": {"centre_thickness_tolerance_mm": "0.1"}}))
            self.assertEqual(rq.load_requirements(path).name, "r.json")

    def test_schema_is_required(self):
        found = problems({"parts": {}})
        self.assertEqual({(p["code"], p["path"]) for p in found},
                         {("MISSING_FIELD", "schema"), ("MISSING_FIELD", "schema_version")})


class PartKeyTests(unittest.TestCase):
    LENS_IDS = frozenset({"L1", "L2", "D1", "D1:G1", "D1:G2", "OBJ", "OBJ/L1"})

    def test_known_parts_pass(self):
        rq.check_part_keys(parse(fx.requirements({"L1": {}, "D1:G1": {}, "OBJ/L1": {}})), self.LENS_IDS)

    def test_unknown_part_and_group_are_refused(self):
        with self.assertRaises(wc.WorkflowError) as caught:
            rq.check_part_keys(parse(fx.requirements({"L9": {}, "D1": {}, "OBJ": {}})), self.LENS_IDS)
        exc = caught.exception
        self.assertEqual(exc.code, "REQUIREMENTS_INVALID")
        self.assertEqual({(p["code"], p["path"]) for p in exc.details["problems"]},
                         {("UNKNOWN_PART", "parts.L9"), ("PART_IS_GROUP", "parts.D1"), ("PART_IS_GROUP", "parts.OBJ")})

    def test_wildcard_part_key_is_refused(self):
        self.assertEqual([p["code"] for p in problems(fx.requirements({"*": {}}))], ["UNKNOWN_PART"])


class ResolutionTests(unittest.TestCase):
    def test_layers_and_sources(self):
        doc = parse(fx.requirements(
            {"L1": {"centre_thickness_tolerance_mm": "0.05",
                    "surfaces": {"S1": {"form": {"pv": {"value": "100", "unit": "nm"}}},
                                 "*": {"slope_error": {"value": "2", "unit": "um/mm"}}}}},
            {"outline_tolerance_mm": "0.1",
             "surfaces": {"*": {"form": {"pv": {"value": "0.5", "unit": "um"},
                                         "test_domain": {"diameter_mm": "15"}},
                                "slope_error": {"value": "5", "unit": "um/mm"},
                                "radius_tolerance": {"percent": "0.5"}}}}))
        part = fx.sphere_part()
        req = rq.for_parts([part], doc)["L1"]
        self.assertEqual(req.centre_thickness_tolerance,
                         rq.Tolerance(Decimal("0.05"), Decimal("0.05"), "mm",
                                      "requirements:parts.L1.centre_thickness_tolerance_mm"))
        self.assertEqual(req.outline_tolerance.source, "requirements:defaults.outline_tolerance_mm")
        s1, s2 = req.surface("S1"), req.surface("S2")
        self.assertEqual(s1.form.pv, rq.Quantity(Decimal("100"), "nm"))
        self.assertEqual(s1.form.source, "requirements:parts.L1.surfaces.S1.form")
        self.assertEqual(s1.form.domain, rq.FormDomain(rq.CLEAR_APERTURE, None, "default"))
        self.assertEqual(s2.form.pv, rq.Quantity(Decimal("0.5"), "um"))
        self.assertEqual(s2.form.domain.kind, rq.DIAMETER)
        self.assertEqual(s2.form.domain.diameter_mm, Decimal("15"))
        self.assertEqual(s2.form.source, "requirements:defaults.surfaces.*.form")
        self.assertEqual(s1.slope_error.source, "requirements:parts.L1.surfaces.*.slope_error")
        self.assertEqual(s1.radius_tolerance.unit, "%")
        self.assertIsNone(s2.radius_tolerance, "a wildcard radius tolerance is not applied to a plane")

    def test_null_hides_lower_layers(self):
        doc = parse(fx.requirements({"L1": {"outline_tolerance_mm": None, "surfaces": {"S1": {"form": None}}}},
                                    {"outline_tolerance_mm": "0.1",
                                     "surfaces": {"*": {"form": {"pv": {"value": "1", "unit": "um"}}}}}))
        req = rq.for_parts([fx.sphere_part()], doc)["L1"]
        self.assertIsNone(req.outline_tolerance)
        self.assertIsNone(req.surface("S1").form)
        self.assertIsNotNone(req.surface("S2").form)

    def test_unknown_surface_and_plane_radius_tolerance_are_refused(self):
        for entry, code in (({"S9": {"form": None}}, "UNKNOWN_SURFACE"),
                            ({"S2": {"radius_tolerance": {"mm": "0.1"}}}, "NO_RADIUS")):
            with self.subTest(code=code):
                doc = parse(fx.requirements({"L1": {"surfaces": entry}}))
                with self.assertRaises(wc.WorkflowError) as caught:
                    rq.for_parts([fx.sphere_part()], doc)
                self.assertEqual(caught.exception.code, "REQUIREMENTS_INVALID")
                self.assertEqual(caught.exception.details["problems"][0]["code"], code)

    def test_text_only_form_is_a_declaration(self):
        doc = parse(fx.requirements({"L1": {"surfaces": {"S1": {"form": {"text": "3/ 2(0.5)"}}}}}))
        form = rq.for_parts([fx.sphere_part()], doc)["L1"].surface("S1").form
        self.assertIsNone(form.pv)
        self.assertEqual(form.text, "3/ 2(0.5)")

    def test_indication_states_the_form_tolerance_alone(self):
        s1 = lambda form: fx.requirements({"L1": {"surfaces": {"S1": {"form": form}}}})  # noqa: E731
        form = rq.for_parts([fx.sphere_part()], parse(s1({"indication": "3/ 2(0.5)"})))["L1"].surface("S1").form
        self.assertEqual((form.pv, form.text), (None, "3/ 2(0.5)"), "pv is the stated number")
        self.assertEqual((form.pv_tolerance, form.pv_definition),
                         (rq.Quantity(Decimal("136.5175"), "nm"), "IRREGULARITY"))
        for bad in ({"indication": "2 fringes"}, {"indication": "3/ 2(0.5)", "pv": {"value": 1, "unit": "um"}},
                    {"indication": "3/ 2(0.5)", "definition": "TOTAL"}, {"indication": "3/ 2(0.5)", "text": "x"}):
            with self.subTest(form=bad):
                self.assertEqual([(p["code"], p["path"]) for p in problems(s1(bad))],
                                 [("BAD_INDICATION", "parts.L1.surfaces.S1.form.indication")])

    def test_no_inputs_give_empty_requirements(self):
        req = rq.for_parts([fx.sphere_part()], None)["L1"]
        self.assertEqual(req, rq.PartRequirements("L1", surfaces=req.surfaces))
        self.assertTrue(all(s == rq.SurfaceRequirements(s.surface_id) for s in req.surfaces.values()))
        self.assertEqual(rq.lookup({}, "L7"), rq.PartRequirements("L7"))

    def test_as_dict_is_json_safe(self):
        doc = parse(fx.requirements({"L1": {"centre_thickness_tolerance_mm": "0.05",
                                            "surfaces": {"S1": {"form": {"pv": {"value": "100", "unit": "nm"}},
                                                                "slope_error": {"text": "1 arcsec"}}}}}))
        req = rq.for_parts([fx.part()], doc, spec_document(SPEC))["L1"]
        text = json.dumps(req.as_dict(), sort_keys=True)
        self.assertIn('"plus": "0.05"', text)


class SpecMergeTests(unittest.TestCase):
    def part(self) -> lm.LensPart:
        return fx.part()  # biconvex R 50 / -50, CT 5, Ø20

    def test_spec_values_and_declarations(self):
        req = rq.for_parts([self.part()], None, spec_document(SPEC))["L1"]
        self.assertEqual(req.centre_thickness_tolerance,
                         rq.Tolerance(Decimal("0.1"), Decimal("0.1"), "mm", "spec:defaults.centre_thickness_tolerance"))
        self.assertEqual(req.outline_tolerance,
                         rq.Tolerance(Decimal("0"), Decimal("0.05"), "mm", "spec:parts.L1.outline_tolerance"))
        s1, s2 = req.surface("S1"), req.surface("S2")
        self.assertEqual(s1.radius_tolerance,
                         rq.Tolerance(Decimal("0.2"), Decimal("0.2"), "%", "spec:parts.L1.surfaces.S1.radius_tolerance"))
        self.assertEqual(s2.radius_tolerance.unit, "mm")
        self.assertIsNone(s1.form.pv)
        self.assertEqual(s1.form.text, "3/ 2(0.5)")
        self.assertEqual(s1.form.source, "spec:defaults.surfaces.*.form")
        self.assertEqual(s1.form.domain.kind, rq.CLEAR_APERTURE)
        self.assertEqual([(d.field, d.text, d.source) for d in s2.declarations],
                         [("surfaces.S2.imperfections", "5/ 3×0.16", "spec:defaults.surfaces.*.imperfections"),
                          ("surfaces.S2.roughness", "Rq 2 nm", "spec:parts.L1.surfaces.S2.roughness")])
        self.assertEqual([(d.field, d.text, d.source) for d in req.declarations],
                         [("centering", "4/ 3'", "spec:defaults.centering"),
                          ("material.bubbles", "1/ 3×0.16", "spec:defaults.material.bubbles")])

    def test_requirements_file_overrides_the_spec_per_field(self):
        doc = parse(fx.requirements({"L1": {"centre_thickness_tolerance_mm": "0.02",
                                            "surfaces": {"S1": {"form": {"pv": {"value": "63", "unit": "nm"}},
                                                                "radius_tolerance": None},
                                                         "S2": {"form": None}}}}))
        req = rq.for_parts([self.part()], doc, spec_document(SPEC))["L1"]
        self.assertEqual(req.centre_thickness_tolerance.plus, Decimal("0.02"))
        self.assertEqual(req.centre_thickness_tolerance.source, "requirements:parts.L1.centre_thickness_tolerance_mm")
        self.assertEqual(req.outline_tolerance.source, "spec:parts.L1.outline_tolerance")
        s1, s2 = req.surface("S1"), req.surface("S2")
        self.assertEqual(s1.form.pv, rq.Quantity(Decimal("63"), "nm"))
        self.assertIsNone(s1.form.text)
        self.assertIsNone(s1.radius_tolerance, "null in the requirements file hides the spec's radius tolerance")
        self.assertIsNone(s2.form, "null in the requirements file hides the spec's 3/ text")
        self.assertEqual(s2.radius_tolerance.source, "spec:parts.L1.surfaces.S2.radius_tolerance")

    def test_chamfer_and_overrun(self):
        spec = json.loads(json.dumps(SPEC))
        spec["defaults"]["surfaces"]["*"]["chamfer"] = {"width_mm": 0.3, "angle_deg": 45, "width_tolerance_mm": 0.1}
        doc = parse(fx.requirements({"L1": {"surfaces": {
            "S1": {"chamfer": {"width_mm": "0.50", "angle_deg": 30}, "polishing_overrun_mm": "1.5"}}}}))
        req = rq.for_parts([self.part()], doc, spec_document(spec))["L1"]
        s1, s2 = req.surface("S1"), req.surface("S2")
        self.assertEqual((s1.chamfer.chamfer.text(), s1.chamfer.source),
                         ("0.5 × 30°", "requirements:parts.L1.surfaces.S1.chamfer"))
        self.assertEqual((s2.chamfer.chamfer.width_text, s2.chamfer.source), ("0.3", "spec:defaults.surfaces.*.chamfer"))
        self.assertEqual((s1.polishing_overrun.width_mm, s2.polishing_overrun), (Decimal("1.5"), None))
        json.dumps(req.as_dict())
        hidden = parse(fx.requirements({"L1": {"surfaces": {"*": {"chamfer": None}}}}))
        self.assertIsNone(rq.for_parts([self.part()], hidden, spec_document(spec))["L1"].surface("S1").chamfer)

    def test_bad_chamfer_and_overrun(self):
        found = problems(fx.requirements({"L1": {"surfaces": {
            "S1": {"chamfer": {"width_mm": 0, "angle_deg": 90}, "polishing_overrun_mm": "-1"},
            "S2": {"chamfer": {"width_mm": 1, "leg": 1}}, "S3": {"chamfer": "small"}}}}))
        self.assertEqual({(p["path"].split("surfaces.")[1], p["code"]) for p in found},
                         {("S1.chamfer.width_mm", "NOT_POSITIVE"), ("S1.chamfer.angle_deg", "BAD_NUMBER"),
                          ("S1.polishing_overrun_mm", "NOT_POSITIVE"), ("S2.chamfer.leg", "UNKNOWN_FIELD"),
                          ("S2.chamfer.angle_deg", "MISSING_FIELD"), ("S3.chamfer", "BAD_TYPE")})

    def test_spec_refusals_pass_through(self):
        bad = {"schema": "os-optics-kit.lens-spec", "schema_version": 1,
               "parts": {"L1": {"surfaces": {"S7": {"form": "3/ 1"}}}}}
        with self.assertRaises(wc.WorkflowError) as caught:
            rq.for_parts([self.part()], None, spec_document(bad))
        self.assertEqual(caught.exception.code, "SPEC_INVALID")


if __name__ == "__main__":
    unittest.main()
