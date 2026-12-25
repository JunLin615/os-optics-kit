"""``os-optics-kit cad export``: the command end to end on Projects with several lenses.

One lens chosen from several, two lenses in one run, a cemented doublet, quotation drafts that name the missing
production data, unsupported geometry reported against its element id, refusals that write nothing, ``--overwrite``
and byte-identical repeats. The STEP files are also read as text (no Open CASCADE): the product, unit and analytic
surfaces they state. Needs the Engine, Open CASCADE and ezdxf (installed with the Kit); ``OS_OPTICS_KIT_REQUIRE_CAD=1``
fails instead of skipping when the CAD backends are missing.
"""

from __future__ import annotations

import json
import os
import re
import unittest
from decimal import Decimal
from importlib.util import find_spec
from pathlib import Path

from tests import lens_export_fixtures as fx
from tests.workflow_fixtures import ROOT, TempDir, invoke, requires_engine

HAS_CAD = find_spec("OCP") is not None and find_spec("ezdxf") is not None
requires_cad = unittest.skipUnless(HAS_CAD or os.environ.get("OS_OPTICS_KIT_REQUIRE_CAD") == "1",
                                   "Open CASCADE (OCP) or ezdxf is not installed: python -m pip install os-optics-kit")

SPEC = {
    "schema": "os-optics-kit.lens-spec", "schema_version": 1,
    "defaults": {"revision": "B", "centre_thickness_tolerance": 0.05, "outline_tolerance": {"plus": 0, "minus": 0.05},
                 "centering": "4/ 3'",
                 "surfaces": {"*": {"form": "3/ 3(1)", "imperfections": "5/ 3×0.16", "radius_tolerance": {"percent": 0.2},
                                    "coating": "AR 400-700 nm, Ravg < 0.5%"}}},
    "parts": {
        "L1": {"part_number": "OSK-1001", "title": "Biconvex lens", "material": {"designation": "N-BK7 (SCHOTT)"},
               "surfaces": {"S1": {"chamfer": {"width_mm": 0.3, "angle_deg": 45}}}},
        "L3": {"part_number": "OSK-1003", "centre_thickness_tolerance": {"plus": 0.1, "minus": 0.02},
               "surfaces": {"S1": {"radius_tolerance": {"mm": 0.02}}}},
    },
}


def cad_main(argv):
    from os_optics_kit import cad_tool

    return invoke(cad_tool.main, argv)


def write(path: Path, document) -> Path:
    path.write_text(json.dumps(document, indent=1, ensure_ascii=False), encoding="utf-8")
    return path


def pdf_texts(data: bytes) -> list[str]:
    """The strings the PDF shows (``(...) Tj``), decoded from WinAnsi; the Symbol font's strings come out as Latin."""
    texts = []
    for raw in re.findall(rb"\(((?:\\.|[^\\)])*)\)\s*Tj", data):
        out = bytearray()
        i = 0
        while i < len(raw):
            if raw[i:i + 1] == b"\\":
                octal = re.match(rb"[0-7]{1,3}", raw[i + 1:i + 4])
                if octal:
                    out.append(int(octal.group(0), 8))
                    i += 1 + len(octal.group(0))
                    continue
                out += raw[i + 1:i + 2]
                i += 2
                continue
            out += raw[i:i + 1]
            i += 1
        texts.append(out.decode("cp1252", errors="replace"))
    return texts


def step_entities(text: str, name: str) -> list[str]:
    return re.findall(rf"=\s*{name}\s*\(([^;]*)\)\s*;", text)


class ExportCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.project = write(self.tmp / "bench.json", fx.several_lenses_project())
        self.spec = write(self.tmp / "spec.json", SPEC)

    def tearDown(self):
        self._tmp.__exit__(None, None, None)

    def export(self, *argv, out="out"):
        return cad_main(["export", str(self.project), "--out", str(self.tmp / out), *argv])

    def report(self, out="out"):
        return json.loads((self.tmp / out / "export.json").read_text(encoding="utf-8"))


@requires_engine
@requires_cad
class OneLensOfSeveral(ExportCase):
    def test_the_files_describe_the_selected_lens_only(self):
        code, summary, err = self.export("--lens", "L1", "--spec", str(self.spec))
        self.assertEqual((code, summary["status"]), (0, "EXPORTED"), err)
        out = self.tmp / "out"
        self.assertEqual(sorted(p.name for p in out.iterdir()),
                         ["OSK-1001.dxf", "OSK-1001.pdf", "OSK-1001.step", "export.json"])
        report = self.report()
        self.assertEqual([e["element_id"] for e in report["elements"]], ["L1"])
        entry = report["elements"][0]
        self.assertEqual((entry["status"], entry["part_number"], entry["source"]["component_id"]),
                         ("EXPORTED", "OSK-1001", "L1"))
        self.assertEqual(entry["geometry"]["outline"], {"shape": "CIRCLE", "diameter_mm": 25.4})
        self.assertEqual(entry["geometry"]["centre_thickness_mm"], "5")
        self.assertTrue(entry["geometry"]["step_check"]["ok"])
        self.assertEqual(entry["geometry"]["approximations"], [])

        # STEP, read as text: the part's product, millimetres, two spheres of R 50 and the rim cylinder of R 12.7.
        step = (out / "OSK-1001.step").read_text(encoding="ascii")
        self.assertIn("PRODUCT('OSK-1001'", step)
        self.assertRegex(step, r"SI_UNIT\(\.MILLI\.,\.METRE\.\)")
        self.assertEqual(len(step_entities(step, "MANIFOLD_SOLID_BREP")), 1)
        spheres = sorted(float(args.rsplit(",", 1)[1]) for args in step_entities(step, "SPHERICAL_SURFACE"))
        self.assertEqual(spheres, [50.0, 50.0])
        cylinders = [float(args.rsplit(",", 1)[1]) for args in step_entities(step, "CYLINDRICAL_SURFACE")]
        self.assertEqual(cylinders, [12.7])
        self.assertNotIn("B_SPLINE", step)

        # Drawing: the part, its element, the specified tolerances; no other lens of the Project.
        texts = pdf_texts((out / "OSK-1001.pdf").read_bytes())
        joined = "\n".join(texts)
        for expected in ("OSK-1001", "L1", "Biconvex lens", "5 ±0.05", "Ø25.4 +0/-0.05", "PRODUCTION"):
            self.assertIn(expected, joined)
        self.assertNotIn("QUOTATION", joined)
        for other in ("L2", "L3", "D1", "C1"):
            self.assertNotIn(other, texts)
        callouts = {c["feature"]: c for c in entry["drawing"]["callouts"]}
        self.assertEqual(callouts["centre_thickness"]["value_mm"], 5.0)
        self.assertEqual(callouts["outline_diameter"]["value_mm"], 25.4)
        self.assertIn("chamfer:S1", callouts)

        import ezdxf

        doc = ezdxf.readfile(out / "OSK-1001.dxf")
        self.assertEqual(doc.header["$INSUNITS"], 4)
        self.assertFalse(doc.audit().has_errors)
        measured = sorted(round(d.get_measurement(), 9) for d in doc.modelspace().query("DIMENSION"))
        self.assertIn(5.0, measured)
        self.assertIn(25.4, measured)
        texts = [t.dxf.text for t in doc.modelspace().query("TEXT")]
        self.assertIn("OSK-1001", texts)


    def test_the_part_id_is_on_the_drawing_and_in_the_step_file(self):
        code, _, err = self.export("--lens", "L1", "--spec", str(self.spec))
        self.assertEqual(code, 0, err)
        out, part_id = self.tmp / "out", self.report()["elements"][0]["part_id"]
        self.assertRegex(part_id, r"^P-[0-9A-F]{10}$")
        self.assertIn(f"PRODUCT('OSK-1001','OSK-1001','part {part_id}, element L1'",
                      (out / "OSK-1001.step").read_text(encoding="ascii"))
        self.assertIn(part_id, pdf_texts((out / "OSK-1001.pdf").read_bytes()))
        self.assertIn(part_id, dxf_visible_texts(out / "OSK-1001.dxf"))

    def test_the_part_id_is_the_one_of_the_manufacturing_table(self):
        data = ROOT / "tests/data/manufacturing"
        self.project = data / "5000548a.json"
        code, _, err = self.export("--lens", "L1,L4")
        self.assertEqual(code, 2, err)  # drafts: no spec
        table = json.loads((data / "golden/manufacturing.json").read_text(encoding="utf-8"))["elements"]
        self.assertEqual({e["element_id"]: e["part_id"] for e in self.report()["elements"]},
                         {e["element_id"]: e["part_id"] for e in table if e["element_id"] in ("L1", "L4")})

    def test_iso_10110_texts_are_stated_in_fixed_units_or_reported_as_not_read(self):
        document = json.loads(json.dumps(SPEC))
        document["parts"]["L1"].update(centering="4/ 2", material={"stress_birefringence": "00/ 20"})
        code, summary, err = self.export("--lens", "L1", "--spec", str(write(self.tmp / "codes.json", document)))
        self.assertEqual((code, summary["status"]), (0, "EXPORTED"), err)
        indications = self.report()["elements"][0]["specification"]["indications"]
        self.assertEqual({path: read["text"] for path, read in indications.items()}["centering"], "4/ 2")
        self.assertEqual(indications["material.stress_birefringence"]["terms"],
                         {"path_difference": {"value": "20", "unit": "nm/cm"}})
        self.assertIn("irregularity", indications["surfaces.S1.form"]["terms"])
        self.assertEqual([(item["field"], item["text"]) for item in summary["elements"][0]["indications_not_read"]],
                         [("centering", "4/ 2")])
        self.assertIn("4/ 2", pdf_texts((self.tmp / "out" / "OSK-1001.pdf").read_bytes()))


@requires_engine
@requires_cad
class SeveralLensesInOneRun(ExportCase):
    def test_each_lens_gets_its_own_step_and_drawing(self):
        code, summary, err = self.export("--lens", "L1,L3", "--spec", str(self.spec))
        self.assertEqual((code, summary["status"]), (0, "EXPORTED"), err)
        report = self.report()
        entries = {e["element_id"]: e for e in report["elements"]}
        self.assertEqual(list(entries), ["L1", "L3"])
        out = self.tmp / "out"
        expected = {"L1": ("OSK-1001", 25.4, 5.0, ("0.05", "0.05")), "L3": ("OSK-1003", 20.0, 5.0, ("0.1", "0.02"))}
        import ezdxf

        for element_id, (stem, diameter, thickness, (plus, minus)) in expected.items():
            entry = entries[element_id]
            self.assertEqual({f["name"] for f in entry["files"].values()},
                             {f"{stem}.step", f"{stem}.pdf", f"{stem}.dxf"})
            callouts = {c["feature"]: c for c in entry["drawing"]["callouts"]}
            self.assertEqual(callouts["outline_diameter"]["value_mm"], diameter)
            self.assertEqual(callouts["centre_thickness"]["value_mm"], thickness)
            ct_text = f"±{plus}" if plus == minus else f"+{plus}/-{minus}"
            self.assertEqual(callouts["centre_thickness"]["tolerance"], ct_text)
            joined = "\n".join(pdf_texts((out / f"{stem}.pdf").read_bytes()))
            self.assertIn(f"5 {ct_text}", joined)
            self.assertIn(stem, joined)
            doc = ezdxf.readfile(out / f"{stem}.dxf")
            dims = {round(d.get_measurement(), 9): d for d in doc.modelspace().query("DIMENSION")}
            self.assertIn(diameter, dims)
            override = dims[thickness].override()  # the tolerance of the DIMENSION entity itself
            # the text states the tolerance (DIMTOL off); the entity records it as data (DIMTP, DIMTM)
            self.assertEqual((override.get("dimtol"), override.get("dimtp"), override.get("dimtm")),
                             (0, float(plus), float(minus)))
            step = (out / f"{stem}.step").read_text(encoding="ascii")
            self.assertIn(f"PRODUCT('{stem}'", step)
        # The asphere is the one approximated surface, within the limit, and stated as such.
        approximations = entries["L3"]["geometry"]["approximations"]
        self.assertEqual([a["surface_id"] for a in approximations], ["S1"])
        self.assertLessEqual(approximations[0]["max_deviation_mm"], report["settings"]["max_deviation_mm"])
        self.assertIn("B_SPLINE", (out / "OSK-1003.step").read_text(encoding="ascii"))
        self.assertIn("Asphere S1 (ISO 10110-12)", pdf_texts((out / "OSK-1003.pdf").read_bytes()))

    def test_dxf_dimension_texts_clear_their_lines(self):
        """Each DIMENSION's text sits where the layout checked it (the PDF's place): never on its own extension lines
        (the cemented D1:G2's centre thickness "2.5 ±0.05" is wider than the space between them)."""

        code, _, err = self.export("--lens", "L1,L3,D1,C1", "--spec", str(self.spec))
        self.assertEqual(code, 0, err)
        entries = self.report()["elements"]
        self.assertEqual([e["element_id"] for e in entries], ["L1", "L3", "D1:G1", "D1:G2", "C1"])
        for entry in entries:
            a, b = entry["drawing"]["scale"].split(":")
            with self.subTest(element=entry["element_id"]):
                self.assertEqual(dxf_text_crossings(self.tmp / "out" / entry["files"]["dxf"]["name"],
                                                    float(a) / float(b)), [])

    def test_a_cemented_doublet_gives_one_part_per_glass(self):
        code, summary, err = self.export("--lens", "D1")
        self.assertEqual(code, 2, err)
        self.assertEqual([e["element_id"] for e in summary["elements"]], ["D1:G1", "D1:G2"])
        report = self.report()
        for entry, other in zip(report["elements"], ("D1:G2", "D1:G1")):
            self.assertEqual(entry["geometry"]["cemented_with"], [other])
            self.assertEqual(entry["status"], "QUOTATION_DRAFT")
        self.assertEqual(report["elements"][1]["geometry"]["material"]["material_id"], "F2")

    def test_repeat_is_byte_identical(self):
        self.export("--lens", "L1,L3,C1", "--spec", str(self.spec), out="a")
        self.export("--lens", "L1,L3,C1", "--spec", str(self.spec), out="b")
        a, b = self.tmp / "a", self.tmp / "b"
        self.assertEqual(sorted(p.name for p in a.iterdir()), sorted(p.name for p in b.iterdir()))
        for path in a.iterdir():
            self.assertEqual(path.read_bytes(), (b / path.name).read_bytes(), path.name)


@requires_engine
@requires_cad
class QuotationDrafts(ExportCase):
    def test_without_a_spec_every_required_value_is_missing(self):
        code, summary, err = self.export("--lens", "L2")
        self.assertEqual((code, summary["status"]), (2, "QUOTATION_DRAFT"), err)
        entry = self.report()["elements"][0]
        self.assertEqual(entry["status"], "QUOTATION_DRAFT")
        self.assertEqual(entry["drawing"]["status"], "QUOTATION DRAFT")
        missing = entry["specification"]["missing"]
        for field in ("outline_tolerance", "centre_thickness_tolerance", "centering", "surfaces.S1.radius_tolerance",
                      "surfaces.S1.form", "surfaces.S1.imperfections", "surfaces.S2.form", "surfaces.S2.imperfections"):
            self.assertIn(field, missing)
        self.assertNotIn("surfaces.S2.radius_tolerance", missing)  # a plane has no radius
        joined = "\n".join(pdf_texts((self.tmp / "out" / "L2.pdf").read_bytes()))
        self.assertIn("QUOTATION DRAFT - NOT FOR PRODUCTION", joined)
        self.assertIn("MISSING PRODUCTION DATA", joined)
        # No tolerance is invented: the centre thickness is drawn without one.
        callouts = {c["feature"]: c for c in entry["drawing"]["callouts"]}
        self.assertIsNone(callouts["centre_thickness"]["tolerance"])
        self.assertEqual(callouts["centre_thickness"]["text"], "4")

    def test_one_missing_tolerance_is_named_on_the_draft(self):
        spec = json.loads(json.dumps(SPEC))
        spec["parts"]["L1"]["centre_thickness_tolerance"] = None
        write(self.spec, spec)
        code, summary, err = self.export("--lens", "L1,L3", "--spec", str(self.spec))
        self.assertEqual((code, summary["status"]), (2, "QUOTATION_DRAFT"), err)
        statuses = {e["element_id"]: (e["status"], e.get("missing", [])) for e in summary["elements"]}
        self.assertEqual(statuses, {"L1": ("QUOTATION_DRAFT", ["centre_thickness_tolerance"]), "L3": ("EXPORTED", [])})
        joined = "\n".join(pdf_texts((self.tmp / "out" / "OSK-1001.pdf").read_bytes()))
        self.assertIn("MISSING PRODUCTION DATA", joined)
        self.assertIn("centre_thickness_tolerance", joined)
        self.assertNotIn("MISSING PRODUCTION DATA", "\n".join(pdf_texts((self.tmp / "out" / "OSK-1003.pdf").read_bytes())))


@requires_engine
@requires_cad
class UnsupportedGeometry(ExportCase):
    def test_reported_against_the_element_and_the_others_exported(self):
        self.project = write(self.tmp / "bench.json", fx.unsupported_project())
        code, summary, err = self.export("--lens", "L1,Z1,TR1")
        self.assertEqual((code, summary["status"]), (2, "INCOMPLETE"), err)
        entries = {e["element_id"]: e for e in self.report()["elements"]}
        self.assertEqual(entries["L1"]["status"], "QUOTATION_DRAFT")
        for element_id, shape in (("Z1", "ZERNIKE"), ("TR1", "TOROIDAL")):
            entry = entries[element_id]
            self.assertEqual(entry["status"], "UNSUPPORTED")
            self.assertNotIn("files", entry)
            self.assertEqual(entry["problems"][0]["code"], "SURFACE_SHAPE_UNSUPPORTED")
            self.assertEqual(entry["problems"][0]["shape"], shape)
        names = sorted(p.name for p in (self.tmp / "out").iterdir())
        self.assertEqual(names, ["L1.dxf", "L1.pdf", "L1.step", "export.json"])

    def test_a_thin_lens_has_no_body(self):
        code, summary, err = self.export("--lens", "T1")
        self.assertEqual((code, summary["status"]), (2, "NOTHING_EXPORTED"), err)
        self.assertEqual(summary["elements"], [{"element_id": "T1", "status": "UNSUPPORTED",
                                                "problems": ["THIN_LENS_HAS_NO_BODY"]}])
        self.assertEqual([p.name for p in (self.tmp / "out").iterdir()], ["export.json"])


@requires_engine
@requires_cad
class Refusals(ExportCase):
    def refused(self, code_expected, *argv, out="out"):
        code, summary, err = self.export(*argv, out=out)
        self.assertEqual(code, 4, err)
        self.assertIsNone(summary)
        self.assertEqual(json.loads(err)["error"]["code"], code_expected)
        return json.loads(err)["error"]

    def test_unknown_element(self):
        error = self.refused("ELEMENT_NOT_FOUND", "--lens", "L1,L9")
        self.assertEqual(error["unknown"], ["L9"])
        self.assertFalse((self.tmp / "out").exists())

    def test_spec_naming_no_lens(self):
        spec = json.loads(json.dumps(SPEC))
        spec["parts"]["L7"] = {"part_number": "X"}
        write(self.spec, spec)
        self.refused("SPEC_PART_UNKNOWN", "--lens", "L1", "--spec", str(self.spec))
        self.assertFalse((self.tmp / "out").exists())

    def test_two_parts_with_one_part_number(self):
        spec = json.loads(json.dumps(SPEC))
        spec["parts"]["L3"]["part_number"] = "osk-1001"
        write(self.spec, spec)
        self.refused("PART_FILE_CONFLICT", "--lens", "L1,L3", "--spec", str(self.spec))
        self.assertFalse((self.tmp / "out").exists())

    def test_existing_output_needs_overwrite_which_replaces_earlier_parts(self):
        self.assertEqual(self.export("--lens", "L1,L3", "--spec", str(self.spec))[0], 0)
        (self.tmp / "out" / "notes.txt").write_text("kept", encoding="utf-8")
        self.refused("OUTPUT_EXISTS", "--lens", "L1")
        code, summary, err = self.export("--lens", "L1", "--spec", str(self.spec), "--overwrite")
        self.assertEqual(code, 0, err)
        names = sorted(p.name for p in (self.tmp / "out").iterdir())
        self.assertEqual(names, ["OSK-1001.dxf", "OSK-1001.pdf", "OSK-1001.step", "export.json", "notes.txt"])

    def test_the_spec_is_an_input_never_replaced(self):
        out = self.tmp / "o2"
        out.mkdir()
        spec = write(out / "spec.step", SPEC)
        error = self.refused("OUTPUT_IS_INPUT", "--lens", "L1", "--spec", str(spec), "--overwrite", out="o2")
        self.assertIn("input", error)
        self.assertEqual(json.loads(spec.read_text(encoding="utf-8")), SPEC)

    def test_the_catalog_is_an_input_never_replaced(self):
        out = self.tmp / "o3"
        out.mkdir()
        catalog = out / "export.json"
        catalog.write_text("{}", encoding="utf-8")
        self.refused("OUTPUT_IS_INPUT", "--lens", "L1", "--catalog", str(catalog), "--overwrite", out="o3")
        self.assertEqual(catalog.read_text(encoding="utf-8"), "{}")

    def test_overwrite_replaces_no_file_an_export_did_not_write(self):
        out = self.tmp / "o4"
        (out / "archive.dxf").mkdir(parents=True)
        (out / "archive.dxf" / "inner.txt").write_text("kept", encoding="utf-8")
        for name in ("housing.step", "datasheet.pdf"):
            (out / name).write_text("kept", encoding="utf-8")
        self.assertEqual(self.export("--lens", "L1,L3", "--spec", str(self.spec), "--overwrite", out="o4")[0], 0)
        code, _, err = self.export("--lens", "L1", "--spec", str(self.spec), "--overwrite", out="o4")
        self.assertEqual(code, 0, err)
        names = sorted(p.name for p in out.iterdir())
        # the earlier export's OSK-1003.* are replaced (its report lists them); the user's files are not
        self.assertEqual(names, ["OSK-1001.dxf", "OSK-1001.pdf", "OSK-1001.step", "archive.dxf", "datasheet.pdf",
                                 "export.json", "housing.step"])
        self.assertEqual((out / "archive.dxf" / "inner.txt").read_text(encoding="utf-8"), "kept")

    def test_a_directory_in_the_place_of_a_part_file_is_refused(self):
        (self.tmp / "o5" / "OSK-1001.step").mkdir(parents=True)
        self.refused("OUTPUT_EXISTS", "--lens", "L1", "--spec", str(self.spec), "--overwrite", out="o5")
        self.assertTrue((self.tmp / "o5" / "OSK-1001.step").is_dir())

    def test_an_id_two_elements_share_is_refused(self):
        document = fx.several_lenses_project()
        document["components"].append(fx.component("D1:G1", "L1", 140.0))
        write(self.project, document)
        error = self.refused("ELEMENT_ID_AMBIGUOUS", "--lens", "D1")
        self.assertEqual(error["ambiguous"], ["D1:G1"])
        self.refused("ELEMENT_ID_AMBIGUOUS", "--lens", "D1:G1")
        self.assertFalse((self.tmp / "out").exists())
        code, _, err = self.export("--lens", "L1", "--spec", str(self.spec))  # the other lenses still export
        self.assertEqual(code, 0, err)


@requires_engine
@requires_cad
class IllegibleDrawing(ExportCase):
    def write_too_many_notes(self):
        spec = json.loads(json.dumps(SPEC))
        spec["defaults"]["notes"] = [f"Note {i}: " + "x" * 230 for i in range(12)]
        spec["parts"]["L1"]["notes"] = [f"Part note {i}: " + "y" * 225 for i in range(12)]
        write(self.spec, spec)

    def test_a_drawing_that_does_not_fit_leaves_the_step_file_alone(self):
        self.write_too_many_notes()
        code, summary, err = self.export("--lens", "L1", "--spec", str(self.spec))
        self.assertEqual(code, 2, err)
        self.assertEqual(summary["status"], "INCOMPLETE")
        self.assertEqual(summary["elements"][0]["missing_files"], ["OSK-1001.pdf", "OSK-1001.dxf"])
        (element,) = self.report()["elements"]
        self.assertEqual(element["status"], "INCOMPLETE")
        self.assertEqual([p["code"] for p in element["problems"]], ["DRAWING_DOES_NOT_FIT"])
        self.assertTrue(element["problems"][0]["details"]["layout"], element["problems"][0])  # what does not fit
        # the STEP file is there, checked as ever; the drawing is named as missing and nothing claims production
        self.assertEqual(element["missing_files"], ["OSK-1001.pdf", "OSK-1001.dxf"])
        self.assertEqual({k: f["name"] for k, f in element["files"].items()}, {"step": "OSK-1001.step"})
        self.assertTrue(element["geometry"]["step_check"]["ok"])
        self.assertEqual(element["specification"]["missing"], [])
        self.assertNotIn("drawing", element)
        self.assertNotIn("PRODUCTION", json.dumps(element))
        self.assertEqual(sorted(p.name for p in (self.tmp / "out").iterdir()),
                         ["OSK-1001.step", "export.json"])

    def test_an_earlier_production_drawing_does_not_stay_beside_the_lone_step_file(self):
        self.assertEqual(self.export("--lens", "L1", "--spec", str(self.spec))[0], 0)
        self.assertTrue((self.tmp / "out" / "OSK-1001.pdf").is_file())
        self.write_too_many_notes()
        code, summary, err = self.export("--lens", "L1", "--spec", str(self.spec), "--overwrite")
        self.assertEqual((code, summary["status"]), (2, "INCOMPLETE"), err)
        self.assertEqual(sorted(p.name for p in (self.tmp / "out").iterdir()), ["OSK-1001.step", "export.json"])


def model_of(document: dict, model_id: str) -> dict:
    (entry,) = [m for m in document["optical_models"] if m["model_id"] == model_id]
    return entry["model"]


def dxf_visible_texts(path: Path, *, regenerate: bool = False) -> list[str]:
    """What a DXF shows: each DIMENSION's rendered text (its block's MTEXT) and every TEXT entity. ``regenerate``: the
    DIMENSION blocks rebuilt from the entities first, as a CAD program may."""

    import ezdxf

    doc = ezdxf.readfile(path)
    texts = [t.dxf.text for t in doc.modelspace().query("TEXT")]
    for dim in doc.modelspace().query("DIMENSION"):
        if regenerate:
            dim.render()
        block = doc.blocks.get(dim.dxf.geometry)
        texts += [m.plain_text() for m in block.query("MTEXT")]
    return texts


def dxf_text_crossings(path: Path, scale: float) -> list[str]:
    """The DIMENSION texts of a DXF that a line of their own dimension (its block's lines and the dimension line
    extension the export adds) crosses, in paper mm. A text's box: its width as the PDF measures it and its capital
    height, about its middle-centre insert. A text on more than one row (an MTEXT stack or paragraph) is reported: it
    is not the one line the layout checked."""

    import math

    import ezdxf

    from os_optics_kit.cad import drawing_pdf
    from os_optics_kit.cad.lens_drawing import segment_hits_box

    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    extensions = [((e.dxf.start.x * scale, e.dxf.start.y * scale), (e.dxf.end.x * scale, e.dxf.end.y * scale))
                  for e in msp.query("LINE[layer=='DIMENSION']")]
    crossings = []
    for dim in msp.query("DIMENSION"):
        block = doc.blocks.get(dim.dxf.geometry)
        lines = [((e.dxf.start.x * scale, e.dxf.start.y * scale), (e.dxf.end.x * scale, e.dxf.end.y * scale))
                 for e in block.query("LINE")] + extensions
        for m in block.query("MTEXT"):
            assert m.dxf.attachment_point == 5, m.dxf.attachment_point  # middle centre
            h = m.dxf.char_height * scale
            raw = m.plain_text(split=False, fast=False)
            if "\\S" in m.text or "\\P" in m.text:
                crossings.append(f"{m.text!r} is on more than one row")
                continue
            w = drawing_pdf.text_width(raw, h, False)
            a = math.radians(m.dxf.get("rotation", 0.0))
            c, s = math.cos(a), math.sin(a)
            ix, iy = m.dxf.insert.x * scale, m.dxf.insert.y * scale
            corners = [(ix + x * c - y * s, iy + x * s + y * c) for x in (-w / 2, w / 2) for y in (-h / 2, h / 2)]
            box = (min(p[0] for p in corners) + 0.05, min(p[1] for p in corners) + 0.05,
                   max(p[0] for p in corners) - 0.05, max(p[1] for p in corners) - 0.05)
            crossings += [f"{raw!r} crosses {p}-{q}" for p, q in lines if segment_hits_box(p, q, box)]
    return crossings


#: Open CASCADE pads a bounding box by up to 1e-7 mm per side (B-spline faces)
BOX_GAP_MM = 1e-7


def step_nominals(entry: dict) -> dict[str, tuple[float, float]]:
    """The STEP read-back's measures of the toleranced features: (value, how closely it states the solid, mm). A
    round outline is the rim cylinder's diameter; rectangular widths are the bounding box's (padded)."""

    check = entry["geometry"]["step_check"]
    box = check["bounding_box_mm"]
    padded = 2 * BOX_GAP_MM + 1e-9
    values = {"centre_thickness": (check["centre_thickness_mm"], 1e-9),
              "outline_width_x": (box["x"][1] - box["x"][0], padded),
              "outline_width_y": (box["y"][1] - box["y"][0], padded)}
    if "radius_mm" in check.get("rim", {}):
        values["outline_diameter"] = (2 * check["rim"]["radius_mm"], 1e-9)
    for sid, surface in check["surfaces"].items():
        if "radius_mm" in surface:
            values[f"radius:{sid}"] = (surface["radius_mm"], 1e-9)
    return values


@requires_engine
@requires_cad
class TolerancedNominals(ExportCase):
    """A toleranced dimension prints the model's exact nominal: the printed limits (PDF, DXF, ``limits_mm``) always
    hold the STEP solid's nominal (review of #114: ``5 ±0.00001`` printed for a 5.000049 mm thick solid)."""

    def assert_limits_hold_the_solid(self, entry: dict) -> None:
        step = step_nominals(entry)
        toleranced = [c for c in entry["drawing"]["callouts"] if c.get("limits_mm")]
        self.assertTrue(toleranced)
        for callout in entry["drawing"]["callouts"]:
            if callout["feature"].startswith("edge_thickness"):
                self.assertIsNone(callout["nominal"])  # computed: rounded on the drawing, no model nominal
        for callout in toleranced:
            with self.subTest(element=entry["element_id"], feature=callout["feature"]):
                lower, upper = (Decimal(callout["limits_mm"][k]) for k in ("lower", "upper"))
                nominal = Decimal(callout["nominal"])
                self.assertTrue(lower <= nominal <= upper, callout)
                self.assertIn(callout["nominal"], callout["text"])
                self.assertEqual(float(nominal), callout["value_mm"])
                if callout["feature"] in step:
                    measured, within = step[callout["feature"]]
                    self.assertLessEqual(abs(measured - float(nominal)), within, (measured, callout))

    def test_a_tight_tolerance_keeps_the_nominal_in_a_batch(self):
        document = fx.several_lenses_project()
        model_of(document, "L1")["surfaces"][1]["vertex_z_mm"] = "5.000049"
        write(self.project, document)
        spec = json.loads(json.dumps(SPEC))
        spec["parts"]["L1"]["centre_thickness_tolerance"] = 0.00001
        write(self.spec, spec)
        code, summary, err = self.export("--lens", "L1", "--lens", "L3", "--spec", str(self.spec))
        self.assertEqual((code, summary["status"]), (0, "EXPORTED"), err)
        l1, l3 = self.report()["elements"]
        self.assertEqual((l1["status"], l1["drawing"]["status"]), ("EXPORTED", "PRODUCTION"))
        self.assertEqual(l1["geometry"]["centre_thickness_mm"], "5.000049")
        self.assertAlmostEqual(l1["geometry"]["step_check"]["centre_thickness_mm"], 5.000049, places=9)
        callout = {c["feature"]: c for c in l1["drawing"]["callouts"]}["centre_thickness"]
        self.assertEqual((callout["text"], callout["nominal"], callout["value_mm"]),
                         ("5.000049 ±0.00001", "5.000049", 5.000049))
        self.assertEqual(callout["limits_mm"], {"lower": "5.000039", "upper": "5.000059"})
        self.assertIn("5.000049 ±0.00001", pdf_texts((self.tmp / "out" / "OSK-1001.pdf").read_bytes()))
        dxf = self.tmp / "out" / "OSK-1001.dxf"
        self.assertIn("5.000049 ±0.00001", dxf_visible_texts(dxf))
        # a CAD program regenerating the dimensions shows the same: the nominal is never formatted again
        self.assertEqual(dxf_visible_texts(dxf, regenerate=True), dxf_visible_texts(dxf))
        for entry in (l1, l3):
            self.assert_limits_hold_the_solid(entry)

    def test_asymmetric_tolerances_keep_the_nominal(self):
        document = fx.several_lenses_project()
        l1 = model_of(document, "L1")
        l1["edge_radius_mm"] = "12.700005"
        l1["surfaces"][0]["radius_mm"] = "50.00004"
        l1["surfaces"][1]["vertex_z_mm"] = "5.000049"
        model_of(document, "C1")["edge_half_widths_mm"] = ["10.0000049", "6.000005"]
        write(self.project, document)
        spec = json.loads(json.dumps(SPEC))
        spec["parts"]["L1"].update({"outline_tolerance": {"plus": 0, "minus": 0.00002},
                                    "centre_thickness_tolerance": {"plus": 0.00002, "minus": 0.00001}})
        spec["parts"]["L1"]["surfaces"]["S1"]["radius_tolerance"] = {"plus": 0.001, "minus": 0.0005}
        spec["parts"]["C1"] = {"part_number": "OSK-1005", "outline_tolerance": {"plus": 0.00001, "minus": 0.00003}}
        write(self.spec, spec)
        code, summary, err = self.export("--lens", "L1,C1", "--spec", str(self.spec))
        self.assertEqual((code, summary["status"]), (0, "EXPORTED"), err)
        entries = {e["element_id"]: e for e in self.report()["elements"]}
        out = self.tmp / "out"
        pdf = pdf_texts((out / "OSK-1001.pdf").read_bytes())
        dxf = dxf_visible_texts(out / "OSK-1001.dxf")
        for text in ("Ø25.40001 +0/-0.00002", "5.000049 +0.00002/-0.00001"):
            self.assertIn(text, pdf)
            self.assertIn(text, dxf)
        for text in ("S1  R 50.00004 +0.001/-0.0005 CX", "S2  R 50 ±0.2% CX"):
            self.assertIn(text, pdf)
            self.assertIn(text, dxf)
        callouts = {c["feature"]: c for c in entries["L1"]["drawing"]["callouts"]}
        self.assertEqual(callouts["outline_diameter"]["limits_mm"], {"lower": "25.39999", "upper": "25.40001"})
        self.assertEqual(callouts["radius:S1"]["limits_mm"], {"lower": "49.99954", "upper": "50.00104"})
        self.assertEqual(callouts["radius:S2"]["limits_mm"], {"lower": "49.9", "upper": "50.1"})
        pdf = pdf_texts((out / "OSK-1005.pdf").read_bytes())
        dxf = dxf_visible_texts(out / "OSK-1005.dxf")
        for text in ("20.0000098 +0.00001/-0.00003", "12.00001 +0.00001/-0.00003"):
            self.assertIn(text, pdf)
            self.assertIn(text, dxf)
        for entry in entries.values():
            self.assertEqual(entry["drawing"]["status"], "PRODUCTION")
            self.assert_limits_hold_the_solid(entry)

    def test_more_decimals_than_a_dxf_dimension_formats(self):
        document = fx.several_lenses_project()
        model_of(document, "L1")["surfaces"][1]["vertex_z_mm"] = "5.0000000049"
        write(self.project, document)
        spec = json.loads(json.dumps(SPEC))
        spec["parts"]["L1"]["centre_thickness_tolerance"] = 0.000000001
        write(self.spec, spec)
        code, summary, err = self.export("--lens", "L1", "--spec", str(self.spec))
        self.assertEqual((code, summary["status"]), (0, "EXPORTED"), err)
        (entry,) = self.report()["elements"]
        self.assertIn("5.0000000049 ±0.000000001", pdf_texts((self.tmp / "out" / "OSK-1001.pdf").read_bytes()))
        dxf = self.tmp / "out" / "OSK-1001.dxf"
        self.assertIn("5.0000000049 ±0.000000001", dxf_visible_texts(dxf))
        self.assertEqual(dxf_visible_texts(dxf, regenerate=True), dxf_visible_texts(dxf))
        import ezdxf

        doc = ezdxf.readfile(dxf)
        self.assertFalse(doc.audit().has_errors)
        (dim,) = [d for d in doc.modelspace().query("DIMENSION") if d.dxf.text.startswith("5.0000000049")]
        override = dim.override()
        # DIMDEC and DIMTDEC record at most 8 decimals (the DXF range); the text states all 10 and 9
        self.assertEqual((override.get("dimdec"), override.get("dimtdec")), (8, 8))
        self.assertEqual(dim.dxf.text, "5.0000000049 ±0.000000001")
        self.assert_limits_hold_the_solid(entry)

    def test_a_shipped_case_keeps_every_nominal(self):
        """``cases/aspheric-lens``: centre thicknesses and radii with ten decimals, every one printed exactly."""

        spec = {"schema": "os-optics-kit.lens-spec", "schema_version": 1, "defaults": SPEC["defaults"]}
        write(self.spec, spec)
        self.project = ROOT / "cases" / "aspheric-lens" / "project.json"
        code, summary, err = self.export("--lens", "AS", "--spec", str(self.spec))
        self.assertEqual(summary["status"], "EXPORTED", err)
        exported = 0
        for entry in self.report()["elements"]:
            exported += 1
            callouts = {c["feature"]: c for c in entry["drawing"]["callouts"]}
            self.assertEqual(callouts["centre_thickness"]["nominal"], entry["geometry"]["centre_thickness_mm"])
            for surface in entry["geometry"]["surfaces"]:
                radius = surface["radius_mm"]
                if radius is not None and f"radius:{surface['surface_id']}" in callouts:
                    self.assertEqual(callouts[f"radius:{surface['surface_id']}"]["nominal"], radius.lstrip("-"))
            self.assert_limits_hold_the_solid(entry)
        self.assertGreater(exported, 0)


class HelpWithoutBackends(unittest.TestCase):
    def test_max_deviation_must_be_finite(self):
        import argparse

        from os_optics_kit import cad_tool

        for text in ("inf", "1e400", "nan", "0", "-1"):
            with self.subTest(text), self.assertRaises(argparse.ArgumentTypeError):
                cad_tool._positive(text)  # noqa: SLF001
        self.assertEqual(cad_tool._positive("0.001"), 0.001)  # noqa: SLF001

    def test_help_names_the_export(self):
        from os_optics_kit import cad_tool

        text = cad_tool.build_parser().format_help()
        self.assertIn("export", text)
        sub = cad_tool.build_parser()._subparsers._group_actions[0].choices["export"].format_help()  # noqa: SLF001
        for option in ("--lens", "--out", "--spec", "--max-deviation", "--overwrite"):
            self.assertIn(option, sub)


if __name__ == "__main__":
    unittest.main()
