"""``os-optics-kit export manufacturing``: the Engine's surface table joined with the kit's lens parts, specs and
requirements, as a manufacturing table with a loss log.

The command logic (refusals, exit codes, output protection) is tested with a stand-in extraction, so it runs on any
Engine. The tests marked ``requires_extraction`` read real Projects with the installed Engine's
``os_optics.prescription.extract_surface_table``: the prescriptions of ``tests/data/prescription`` (copied from the
os-optics round-trip fixtures, MIT) and the golden files of ``tests/data/manufacturing``. Set
``OS_OPTICS_KIT_UPDATE_GOLDEN=1`` to rewrite the golden files after an intended change, then review their diff.
"""

import copy
import csv
from decimal import Decimal
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from os_optics_kit import cli, export_manufacturing as em, import_prescription
from tests.test_cli import run_blocked
from tests.workflow_fixtures import HAS_ENGINE, TempDir, invoke, requires_engine

DATA = Path(__file__).parent / "data"
PRESCRIPTIONS = DATA / "prescription"
MANUFACTURING = DATA / "manufacturing"
GOLDEN = MANUFACTURING / "golden"
IDENTITY = {"engine_version": "test", "engine_build_id": "test"}
OUTPUTS = ["loss-log.json", "manufacturing.csv", "manufacturing.json", "manufacturing.md"]
#: (fixture, its glass catalog, configuration, glass elements in table order)
FIXTURES = {
    "5000548a": (PRESCRIPTIONS / "5000548a.zmx", PRESCRIPTIONS / "microscope-glasses.json", None,
                 ["L1", "L2", "L3", "L4"]),
    "US04384765-1": (PRESCRIPTIONS / "US04384765-1.zmx", PRESCRIPTIONS / "microscope-glasses.json", None,
                     ["L1", "L2:G1", "L2:G2", "L3:G1", "L3:G2", "L4:G1", "L4:G2", "L5:G1", "L5:G2", "L6"]),
}
ZOOM = (PRESCRIPTIONS / "zoom" / "US20130335830_Example01P.zmx", PRESCRIPTIONS / "zoom" / "catalog.json")
ZOOM_ELEMENTS = ["L1:G1", "L1:G2", "L2", "L3", "L4", "L5", "L6", "L7:G1", "L7:G2", "L8", "L9", "L10", "L11", "L12",
                 "L13"]


def _has_extraction() -> bool:
    if not HAS_ENGINE:
        return False
    from os_optics import prescription

    return hasattr(prescription, "extract_surface_table")


requires_extraction = unittest.skipUnless(
    _has_extraction(), "the installed os-optics has no surface table extraction (os_optics.prescription.extract_surface_table)")

PROJECT = {"schema": "opensci.project", "project_schema_version": "2.0", "components": []}


class _Entry:
    def __init__(self, code, status, where=None, field=None, detail="stand-in"):
        self.entry = {"code": code, "status": status, "where": where, "field": field, "detail": detail}

    def as_dict(self):
        return dict(self.entry)


class ExportManufacturingCommandTests(unittest.TestCase):
    """The command around a stand-in extraction: no Engine computation."""

    def setUp(self):
        self.temp = self.enterContext(TempDir())
        self.project = self.temp / "lens.json"
        self.project.write_text(json.dumps(PROJECT), encoding="utf-8")
        self.out = self.temp / "out"

    def run_with(self, table, entries, *args):
        calls = []

        def extract(document, **options):
            calls.append((document, options))
            return table, entries

        with patch.object(em, "_extractor", return_value=extract), \
                patch.object(em.wc, "engine_identity", return_value=IDENTITY):
            code, reply, err = invoke(cli.main, ["export", "manufacturing", str(self.project), "--out", str(self.out),
                                                 *map(str, args)])
        return code, reply, err, calls

    def test_help_without_engine(self):
        done = run_blocked(["os_optics"], "export", "manufacturing", "--help")
        self.assertEqual(done.returncode, 0, done.stderr)
        for text in ("--out", "--configuration", "--spec", "--requirements", "--overwrite", "SPEC_FIELD_MISSING"):
            self.assertIn(text, done.stdout)
        done = run_blocked(["os_optics"], "export", "--help")
        self.assertIn("manufacturing", done.stdout)

    def test_a_refused_system_writes_only_the_loss_log_and_exits_1(self):
        refusal = _Entry("NON_COAXIAL_POSE", "REFUSED", "L1", "nominal_pose")
        code, reply, err, calls = self.run_with(None, [refusal], "--configuration", "wide")
        self.assertEqual((code, err, reply["status"]), (1, "", "REFUSED"))
        self.assertEqual(calls, [(PROJECT, {"configuration_id": "wide"})])
        self.assertEqual(reply["refused"]["shown"], [{"code": "NON_COAXIAL_POSE", "where": "L1", "field": "nominal_pose"}])
        self.assertEqual([p.name for p in self.out.iterdir()], ["loss-log.json"])
        log = json.loads((self.out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual((log["schema"], log["schema_version"], log["export"]), ("os-optics-kit.loss-log", 1, "manufacturing"))
        self.assertEqual((log["written"], log["refused"], log["files"], log["status"]),
                         (False, ["NON_COAXIAL_POSE"], {}, "REFUSED"))
        self.assertEqual(log["entries"], [{"source": "engine", **refusal.as_dict()}])
        self.assertEqual(log["inputs"]["configuration"], "wide")
        self.assertEqual(log["producer"]["writer"], em.WRITER)

    def test_an_invalid_project_or_configuration_is_an_input_error(self):
        for name in ("PROJECT_INVALID", "CONFIGURATION_UNKNOWN", "CONFIGURATION_REQUIRED"):
            code, reply, err, _ = self.run_with(None, [_Entry(name, "REFUSED")], "--overwrite")
            self.assertEqual((code, reply, json.loads(err)["error"]["code"]), (4, None, name))
            self.assertEqual([p.name for p in self.out.iterdir()], ["loss-log.json"])  # kept as the diagnosis

    def test_outputs_are_protected(self):
        self.out.mkdir()
        (self.out / "notes.txt").write_text("keep", encoding="utf-8")
        code, reply, err, calls = self.run_with(None, [_Entry("NON_COAXIAL_POSE", "REFUSED")])
        self.assertEqual((code, reply, json.loads(err)["error"]["code"], calls), (4, None, "OUTPUT_EXISTS", []))
        code, *_ = self.run_with(None, [_Entry("NON_COAXIAL_POSE", "REFUSED")], "--overwrite")
        self.assertEqual(code, 1)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["loss-log.json", "notes.txt"])
        code, reply, err, _ = self.run_with(None, [], "--overwrite", "--spec", self.out / "loss-log.json")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "OUTPUT_IS_INPUT"))

    def test_unreadable_inputs_are_refused_before_anything_is_written(self):
        self.project.write_text("not json", encoding="utf-8")
        code, reply, err, calls = self.run_with(None, [])
        self.assertEqual((code, reply, json.loads(err)["error"]["code"], calls), (4, None, "PROJECT_UNREADABLE", []))
        self.project.write_text(json.dumps(PROJECT), encoding="utf-8")
        bad = self.temp / "spec.json"
        bad.write_text('{"schema": "os-optics-kit.lens-spec", "schema_version": 2}', encoding="utf-8")
        code, reply, err, calls = self.run_with(None, [], "--spec", bad)
        self.assertEqual((code, json.loads(err)["error"]["code"], calls), (4, "SPEC_INVALID", []))
        code, reply, err, calls = self.run_with(None, [], "--requirements", self.temp / "missing.json")
        self.assertEqual((code, json.loads(err)["error"]["code"], calls), (4, "REQUIREMENTS_UNREADABLE", []))
        self.assertFalse(self.out.exists())

    @requires_engine
    def test_an_engine_without_the_extraction_says_so(self):
        from os_optics import prescription

        with patch.object(prescription, "extract_surface_table", None, create=True):  # what an Engine without it gives
            code, reply, err = invoke(cli.main, ["export", "manufacturing", str(self.project), "--out", str(self.out)])
        self.assertEqual((code, reply, json.loads(err)["error"]["code"]), (4, None, "ENGINE_FEATURE_UNAVAILABLE"))
        self.assertFalse(self.out.exists())


def _import(source: Path, catalog: Path, target: Path) -> Path:
    import_prescription.convert(source, target, catalog=catalog)
    return target


def _export(project: Path, out: Path, *args) -> tuple[int, dict | None, str]:
    return invoke(cli.main, ["export", "manufacturing", str(project), "--out", str(out), *map(str, args)])


def _read(out: Path) -> tuple[dict, dict, list[dict]]:
    model = json.loads((out / "manufacturing.json").read_text(encoding="utf-8"))
    log = json.loads((out / "loss-log.json").read_text(encoding="utf-8"))
    rows = list(csv.DictReader(io.StringIO((out / "manufacturing.csv").read_text(encoding="utf-8"))))
    return model, log, rows


def _double(text: str) -> str:
    value = Decimal(text) * 2
    plain = format(value, "f")
    return plain.rstrip("0").rstrip(".") if "." in plain else plain


@requires_extraction
class ManufacturingTableTests(unittest.TestCase):
    """The table of real imported prescriptions, compared field by field with the Engine's surface table and the
    kit's lens parts, computed here independently of the command."""

    @classmethod
    def setUpClass(cls):
        cls.temp_dir = TempDir()
        cls.temp = cls.temp_dir.__enter__()
        cls.projects = {name: _import(source, catalog, cls.temp / f"{name}.json")
                        for name, (source, catalog, _, _) in FIXTURES.items()}
        cls.projects["zoom"] = _import(*ZOOM, cls.temp / "zoom.json")
        cls.projects["Keck_f13"] = _import(PRESCRIPTIONS / "Keck_f13.zmx", PRESCRIPTIONS / "microscope-glasses.json",
                                           cls.temp / "Keck_f13.json")

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.__exit__(None, None, None)

    def check_against_engine(self, name: str, configuration: str | None, expected_ids: list[str]) -> None:
        from os_optics.prescription import extract_surface_table
        from os_optics_kit.cad import lens_source

        project = self.projects[name]
        out = self.temp / f"out-{name}-{configuration}"
        args = () if configuration is None else ("--configuration", configuration)
        code, reply, err = _export(project, out, *args)
        self.assertEqual((code, err, reply["status"]), (0, "", "EXPORTED"))
        self.assertEqual(sorted(p.name for p in out.iterdir()), OUTPUTS)
        model, log, rows = _read(out)

        document = json.loads(project.read_text(encoding="utf-8"))
        table, _ = extract_surface_table(document, configuration_id=configuration)
        table = table.as_dict()
        parts = {p.element_id: p for p in lens_source.read_selection(project, [], configuration=configuration,
                                                                     all_lenses=True).parts}
        # one row per glass element, in table order, in the JSON and the CSV
        self.assertEqual([e["element_id"] for e in model["elements"]], expected_ids)
        self.assertEqual([r["element_id"] for r in rows], expected_ids)
        self.assertEqual(sorted(parts), sorted(expected_ids))
        self.assertEqual(reply["elements"], len(expected_ids))
        materials = {m["material_id"]: m for m in table["materials"]}
        for element, row in zip(model["elements"], rows):
            part = parts[element["element_id"]]
            front, back = (table["surfaces"][i] for i in element["table_surfaces"])
            self.assertEqual((front["element"], front["element_surface"], back["element_surface"]),
                             (part.source.component_id, part.front.surface_id, part.back.surface_id))
            # R, CT: the surface table's decimal strings, equal to the lens part's
            for surface, row_surface, side in ((part.front, front, "front"), (part.back, back, "back")):
                entry = next(s for s in element["surfaces"] if s["surface_id"] == surface.surface_id)
                self.assertEqual(entry["radius"]["value"], row_surface["radius_mm"])
                if surface.radius_text is None:  # a plane: no radius, ISO 10110 "PL"
                    self.assertEqual((entry["radius"]["value"], entry["radius"]["iso10110"]), (None, "PL"))
                else:
                    self.assertEqual(Decimal(entry["radius"]["value"]), Decimal(surface.radius_text))
                self.assertEqual(row[f"{side}_radius_mm"], row_surface["radius_mm"] or "")
                self.assertEqual(entry["clear_aperture_diameter"]["value"], _double(row_surface["clear_semi_diameter_mm"]))
                self.assertEqual(Decimal(entry["clear_aperture_diameter"]["value"]),
                                 2 * Decimal(surface.clear_aperture.half_widths_text[0]))
                self.assertEqual(entry["mechanical_diameter"]["value"],
                                 _double(row_surface["mechanical_semi_diameter_mm"]))
                self.assertEqual(row[f"{side}_clear_aperture_diameter_mm"], entry["clear_aperture_diameter"]["value"])
                self.assertEqual(entry["sag_at_clear_aperture"]["value"],
                                 f"{surface.sag(surface.clear_aperture.half_widths[0], 0.0):.6f}".replace("-0.000000",
                                                                                                         "0.000000"))
            self.assertEqual(element["centre_thickness"]["value"], front["thickness_mm"])
            self.assertEqual(Decimal(element["centre_thickness"]["value"]), Decimal(part.centre_thickness_text))
            self.assertEqual(row["centre_thickness_mm"], front["thickness_mm"])
            # ET: the lens part's, to 1e-6 mm
            self.assertEqual(element["edge_thickness"]["value"], f"{part.edge_thickness_mm():.6f}")
            self.assertEqual(row["edge_thickness_mm"], element["edge_thickness"]["value"])
            # mechanical (outline) diameter: the larger mechanical semi-diameter of the two surfaces, the part outline
            semi = max(Decimal(front["mechanical_semi_diameter_mm"]), Decimal(back["mechanical_semi_diameter_mm"]))
            self.assertEqual(Decimal(element["outline_diameter"]["value"]), 2 * semi)
            self.assertEqual(Decimal(element["outline_diameter"]["value"]), 2 * Decimal(part.outline.half_widths_text[0]))
            # glass: as the surface table states it
            material = materials[front["material"]]
            self.assertEqual(element["material"]["material_id"], part.material.material_id)
            self.assertEqual((element["material"]["material_id"], element["material"]["name"],
                              element["material"]["catalog"], element["material"]["nd"]["value"],
                              element["material"]["vd"]["value"]),
                             (material["material_id"], material["display_name"], material["catalog"], material["nd"],
                              material["vd"]))
            self.assertEqual((row["nd"], row["vd"]), (material["nd"], material["vd"]))
            self.assertEqual(element["cemented_to"], list(part.group))
        # every missing field: one SPEC_FIELD_MISSING entry per element and field, in table order
        missing = [(e["where"], e["field"]) for e in log["entries"] if e["code"] == "SPEC_FIELD_MISSING"]
        self.assertEqual(missing, [(e["element_id"], path) for e in model["elements"] for path in e["missing"]])
        for element in model["elements"]:
            for path, field in em.fields(element):
                self.assertEqual(path in element["missing"], field["value"] is None and field["iso10110"] is None, path)
            self.assertIn("centre_thickness_tolerance", element["missing_required"])
        self.assertEqual(log["counts"]["REFUSED"], 0)
        self.assertEqual({e["source"] for e in log["entries"]}, {"engine", "kit"})

    def test_microscope_objective(self):
        self.check_against_engine("5000548a", None, FIXTURES["5000548a"][3])

    def test_cemented_lenses_and_a_separate_stop(self):
        self.check_against_engine("US04384765-1", None, FIXTURES["US04384765-1"][3])
        model, _, _ = _read(self.temp / "out-US04384765-1-None")
        doublet = {e["element_id"]: e for e in model["elements"]}
        self.assertEqual((doublet["L2:G1"]["cemented_to"], doublet["L2:G1"]["glass_index"]), (["L2:G2"], 1))
        self.assertEqual([(a["element"], a["stop"]) for a in model["apertures"]], [("STOP", True)])

    def test_each_zoom_configuration(self):
        for configuration in ("config-1", "config-2", "config-3"):
            with self.subTest(configuration):
                self.check_against_engine("zoom", configuration, ZOOM_ELEMENTS)
        model, _, _ = _read(self.temp / "out-zoom-config-2")
        aspheric = [s for e in model["elements"] for s in e["surfaces"] if "asphere" in s]
        self.assertTrue(aspheric)
        self.assertTrue(all(s["asphere"]["value"]["coefficients_mm"] for s in aspheric))

    def test_a_zoom_project_needs_its_configuration(self):
        code, reply, err = _export(self.projects["zoom"], self.temp / "zoom-none")
        self.assertEqual((code, reply, json.loads(err)["error"]["code"]), (4, None, "CONFIGURATION_REQUIRED"))
        self.assertEqual([p.name for p in (self.temp / "zoom-none").iterdir()], ["loss-log.json"])
        code, reply, err = _export(self.projects["zoom"], self.temp / "zoom-wide", "--configuration", "wide")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "CONFIGURATION_UNKNOWN"))

    def test_a_folded_or_decentred_system_writes_no_table(self):
        out = self.temp / "keck"
        code, reply, err = _export(self.projects["Keck_f13"], out)
        self.assertEqual((code, err, reply["status"]), (1, "", "REFUSED"))
        self.assertEqual([p.name for p in out.iterdir()], ["loss-log.json"])
        log = json.loads((out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertIn("NON_COAXIAL_POSE", log["refused"])
        self.assertFalse(log["written"])

        document = json.loads(self.projects["5000548a"].read_text(encoding="utf-8"))
        next(c for c in document["components"] if c["instance_id"] == "L3")["nominal_pose"]["position_mm"][0] = 0.05
        decentred = self.temp / "decentred.json"
        decentred.write_text(json.dumps(document), encoding="utf-8")
        out = self.temp / "decentred"
        code, reply, err = _export(decentred, out)
        self.assertEqual((code, err), (1, ""))
        self.assertIn({"code": "NON_COAXIAL_POSE", "where": "L3", "field": "nominal_pose"}, reply["refused"]["shown"])
        self.assertEqual([p.name for p in out.iterdir()], ["loss-log.json"])

    def test_a_lens_the_kit_cannot_represent_refuses_the_whole_table(self):
        from os_optics_kit.cad import lens_source
        from os_optics_kit.cad.lens_model import ElementProblem

        real = lens_source.read_selection

        def without_l2(*args, **kwargs):
            selection = real(*args, **kwargs)
            problem = ElementProblem("L2", "GLASS_BODY_INVALID", "the glass is -0.5 mm thick at (4.4, 0) mm")
            return SimpleNamespace(parts=[p for p in selection.parts if p.element_id != "L2"], problems=[problem],
                                   lens_ids=selection.lens_ids)

        out = self.temp / "problem"
        with patch.object(lens_source, "read_selection", without_l2):
            code, reply, err = _export(self.projects["5000548a"], out)
        self.assertEqual((code, err, reply["status"]), (1, "", "REFUSED"))
        self.assertEqual(reply["refused"]["shown"], [{"code": "GLASS_BODY_INVALID", "where": "L2", "field": None}])
        self.assertEqual([p.name for p in out.iterdir()], ["loss-log.json"])
        log = json.loads((out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual([e["source"] for e in log["entries"] if e["status"] == "REFUSED"], ["kit"])

    def test_a_model_coating_is_performance_data_only(self):
        from tests.lens_export_fixtures import AR_COATING, COATINGS, COATED_APPROXIMATIONS

        document = json.loads(self.projects["5000548a"].read_text(encoding="utf-8"))
        document["model_coatings"] = copy.deepcopy(COATINGS)
        model = next(m for m in document["optical_models"] if m["model_id"] == "prescription-L1")["model"]
        model["surfaces"][0]["coating_id"] = AR_COATING
        model["approximations"] = sorted(set(model["approximations"]) | set(COATED_APPROXIMATIONS))
        coated = self.temp / "coated.json"
        coated.write_text(json.dumps(document), encoding="utf-8")
        out = self.temp / "coated"
        code, reply, err = _export(coated, out)
        self.assertEqual((code, err), (0, ""))
        model_doc, log, rows = _read(out)
        surface = model_doc["elements"][0]["surfaces"][0]
        self.assertEqual(surface["model_coating"]["value"], AR_COATING)
        self.assertEqual(rows[0]["front_model_coating"], AR_COATING)
        self.assertIn("surfaces.S1.coating", model_doc["elements"][0]["missing_required"])
        entries = [(e["code"], e["where"], e["status"]) for e in log["entries"] if e["code"] == "COATING_PERFORMANCE_ONLY"]
        self.assertEqual(entries, [("COATING_PERFORMANCE_ONLY", "L1/S1", "DEGRADED")])

    def test_spec_and_requirements_fill_fields_with_their_sources(self):
        out = self.temp / "spec"
        code, reply, err = _export(MANUFACTURING / "5000548a.json", out, "--spec", MANUFACTURING / "spec.json",
                                   "--requirements", MANUFACTURING / "requirements.json")
        self.assertEqual((code, err), (0, ""))
        model, log, rows = _read(out)
        elements = {e["element_id"]: e for e in model["elements"]}
        l1, l2 = elements["L1"], elements["L2"]
        self.assertEqual(l1["part_number"], {"value": "MS-1001", "unit": None, "iso10110": None,
                                             "source": "spec:parts.L1.part_number"})
        self.assertEqual(elements["L2"]["part_number"]["source"], "element_id")
        self.assertEqual(l1["material"]["designation"]["value"], "LAC7 (HOYA)")
        self.assertEqual(l1["centering"], {"value": "4/ 2'", "unit": None, "iso10110": "4/ 2'",
                                           "source": "spec:defaults.centering"})
        self.assertEqual(l1["surfaces"][0]["radius_tolerance"],
                         {"value": {"plus": "0.1", "minus": "0.1"}, "unit": "%", "iso10110": "±0.1%",
                          "source": "spec:parts.L1.surfaces.S1.radius_tolerance"})
        self.assertEqual(l1["missing_required"], [])
        # the requirements file replaces the spec's value of a field
        self.assertEqual(l2["centre_thickness_tolerance"]["source"], "requirements:parts.L2.centre_thickness_tolerance_mm")
        self.assertEqual(l2["centre_thickness_tolerance"]["iso10110"], "±0.02")
        form = l2["surfaces"][0]["form"]
        self.assertEqual((form["value"]["pv"], form["value"]["definition"], form["iso10110"]),
                         ({"value": "100", "unit": "nm"}, "IRREGULARITY", None))
        self.assertEqual(l2["surfaces"][0]["slope_error"]["value"],
                         {"slope": {"value": "1", "unit": "um/mm"}, "window_mm": "1"})
        self.assertEqual(rows[0]["part_number"], "MS-1001")
        self.assertEqual(log["inputs"]["spec"]["sha256"], em.wc.sha256_file(MANUFACTURING / "spec.json"))
        self.assertEqual(model["inputs"]["requirements"]["name"], "requirements.json")
        missing = [(e["where"], e["field"]) for e in log["entries"] if e["code"] == "SPEC_FIELD_MISSING"]
        self.assertEqual(missing, [(e["element_id"], p) for e in model["elements"] for p in e["missing"]])
        self.assertIn(("L1", "surfaces.S1.slope_error"), missing)
        self.assertNotIn(("L1", "centering"), missing)

    def test_a_spec_part_that_names_no_lens_is_refused(self):
        spec = json.loads((MANUFACTURING / "spec.json").read_text(encoding="utf-8"))
        spec["parts"]["L9"] = {"part_number": "X"}
        path = self.temp / "unknown-spec.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        out = self.temp / "unknown-spec"
        code, reply, err = _export(MANUFACTURING / "5000548a.json", out, "--spec", path)
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "SPEC_PART_UNKNOWN"))
        self.assertFalse(out.exists())

    def test_golden_files(self):
        """The bytes of manufacturing.json, .csv and .md: deterministic, LF line ends, the same on every platform."""
        out = self.temp / "golden"
        with patch.object(em.wc, "engine_identity", return_value=IDENTITY), \
                patch.object(em._version, "__version__", "test"):
            code, reply, err = _export(MANUFACTURING / "5000548a.json", out, "--spec", MANUFACTURING / "spec.json",
                                       "--requirements", MANUFACTURING / "requirements.json")
        self.assertEqual((code, err), (0, ""))
        for name in ("manufacturing.json", "manufacturing.csv", "manufacturing.md"):
            written = (out / name).read_bytes()
            self.assertNotIn(b"\r", written)
            if os.environ.get("OS_OPTICS_KIT_UPDATE_GOLDEN") == "1":
                (GOLDEN / name).write_bytes(written)
            with self.subTest(name):
                self.assertEqual(written, (GOLDEN / name).read_bytes())
        log = json.loads((out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual(log["files"]["json"]["sha256"], em.wc.sha256_bytes((GOLDEN / "manufacturing.json").read_bytes()))


if __name__ == "__main__":
    unittest.main()
