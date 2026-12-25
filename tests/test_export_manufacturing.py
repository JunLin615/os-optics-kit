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
from tests.test_export_tolerance import edit_json, write_study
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
        self.assertEqual(reply["refused"]["details"], [refusal.as_dict()["detail"]])  # why, and what to do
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


def _vacuum_lines() -> dict[str, Decimal]:
    """The d, F and C lines as the Engine's surface table evaluates n_d and V_d: its standard air lines in vacuum."""
    from os_optics.prescription import surface_table as st

    return {name: st.air_to_vacuum_nm(air, st.STANDARD_TEMPERATURE_C, st.STANDARD_PRESSURE_PA)
            for name, air in (("d", st.D_LINE_AIR_NM), ("F", st.F_LINE_AIR_NM), ("C", st.C_LINE_AIR_NM))}


def _expected_glass(material: dict) -> tuple[str | None, str | None]:
    """The n_d and V_d a manufacturing table may state for a surface-table material: the table's own, where the
    material's declared band (closed, vacuum nm) holds the d line (n_d) and the d, F and C lines (V_d)."""
    band = material["definition"]["valid_band_nm"]
    low, high = Decimal(str(band["min_nm"])), Decimal(str(band["max_nm"]))
    holds = {name: low <= wavelength <= high for name, wavelength in _vacuum_lines().items()}
    return (material["nd"] if holds["d"] else None, material["vd"] if all(holds.values()) else None)


def _bounded_glass(material_id: str, max_nm: str) -> dict:
    """The microscope objective of ``tests/data/manufacturing`` with ``material_id`` a Project-resident index law (its
    catalog copy removed) whose declared band ends at ``max_nm``: the material, every optical model of that glass and
    the sources' spectral lines are bounded there (each band keeps its ``min_nm`` and ``status``), so the Project stays
    valid at its design wavelengths."""
    document = json.loads((MANUFACTURING / "5000548a.json").read_text(encoding="utf-8"))
    material = next(m for m in document["model_materials"] if m["material_id"] == material_id)
    material["valid_band_nm"]["max_nm"] = max_nm
    del material["copied_from"]
    for entry in document["optical_models"]:
        if material_id in (entry["model"].get("media") or []):
            entry["model"]["valid_band_nm"]["max_nm"] = max_nm
    for component in document["components"]:
        source = component.get("source_model")
        if source and "spectral_lines" in source:
            source["spectral_lines"] = [line for line in source["spectral_lines"]
                                        if Decimal(str(line["wavelength_nm"])) <= Decimal(max_nm)]
    return document


def _sheets(data: bytes) -> dict[str, list[list[tuple[str, bool]]]]:
    """``{sheet: rows of (text, is a number)}`` of a workbook, read by its XML."""
    from xml.etree import ElementTree
    import zipfile

    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = [s.get("name") for s in ElementTree.fromstring(archive.read("xl/workbook.xml")).iter(f"{ns}sheet")]
        out = {}
        for i, name in enumerate(names, 1):
            rows = []
            for row in ElementTree.fromstring(archive.read(f"xl/worksheets/sheet{i}.xml")).iter(f"{ns}row"):
                cells = {c.get("r").rstrip("0123456789"): c for c in row}
                width = rows and len(rows[0]) or len(cells)
                letters = [(chr(64 + k // 26) if k >= 26 else "") + chr(65 + k % 26) for k in range(width)]
                rows.append([("", False) if cells.get(at) is None else ("".join(cells[at].itertext()),
                                                                        cells[at].get("t") is None) for at in letters])
            out[name] = rows
    return out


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
            # A glass outline spans the two profiles, even when a cemented neighbour is wider.
            semi = max(Decimal(face.get("profile_semi_diameter_mm", face["mechanical_semi_diameter_mm"]))
                       for face in (front, back))
            self.assertEqual(Decimal(element["outline_diameter"]["value"]), 2 * semi)
            self.assertEqual(Decimal(element["outline_diameter"]["value"]), 2 * Decimal(part.outline.half_widths_text[0]))
            # glass: as the surface table states it
            material = materials[front["material"]]
            self.assertEqual(element["material"]["material_id"], part.material.material_id)
            nd, vd = _expected_glass(material)
            self.assertEqual((element["material"]["material_id"], element["material"]["name"],
                              element["material"]["catalog"], element["material"]["nd"]["value"],
                              element["material"]["vd"]["value"]),
                             (material["material_id"], material["display_name"], material["catalog"], nd, vd))
            self.assertEqual((row["nd"], row["vd"]), (nd or "", vd or ""))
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

    def test_cemented_face_and_smaller_glass_have_distinct_diameters(self):
        from os_optics.prescription import extract_surface_table

        project = self.projects["zoom"]
        table, _ = extract_surface_table(json.loads(project.read_text(encoding="utf-8")), configuration_id="config-2")
        if "profile_semi_diameter_mm" not in table.as_dict()["surfaces"][0]:
            self.skipTest("this Engine does not distinguish surface profiles from mechanical envelopes")
        out = self.temp / "cemented"
        code, reply, err = _export(project, out, "--configuration", "config-2")
        self.assertEqual((code, err, reply["status"]), (0, "", "EXPORTED"))
        model, _, _ = _read(out)
        elements = {e["element_id"]: e for e in model["elements"]}
        for lens, diameter, envelope in (("L1", 32.8, 34.95), ("L7", 10.7, 10.95)):
            front, rear = elements[lens + ":G1"], elements[lens + ":G2"]
            self.assertAlmostEqual(float(rear["outline_diameter"]["value"]), diameter)
            self.assertTrue(rear["outline_diameter"]["source"].endswith(".profile_semi_diameter_mm"))
            self.assertAlmostEqual(float(front["outline_diameter"]["value"]), envelope)
            shared = rear["surfaces"][0]["mechanical_diameter"]
            self.assertEqual(shared, front["surfaces"][1]["mechanical_diameter"])
            self.assertAlmostEqual(float(shared["value"]), envelope)

    def test_a_wrong_cemented_diameter_still_refuses_the_whole_table(self):
        from os_optics.prescription import extract_surface_table

        project = self.projects["zoom"]
        table, entries = extract_surface_table(json.loads(project.read_text(encoding="utf-8")), configuration_id="config-2")
        for key in ("profile_semi_diameter_mm", "mechanical_semi_diameter_mm"):
            with self.subTest(key):
                data = table.as_dict()
                shared = next(s for s in data["surfaces"] if s["element"] == "L1" and s["element_surface"] == "S2")
                if key not in shared:
                    continue
                shared[key] = "18"
                out = self.temp / ("bad-" + key)
                altered = SimpleNamespace(as_dict=lambda: data)
                with patch.object(em, "_extractor", return_value=lambda *a, **kw: (altered, entries)):
                    code, reply, err = _export(project, out, "--configuration", "config-2")
                self.assertEqual((code, err, reply["status"]), (1, "", "REFUSED"))
                self.assertIn("L1:G2", [e["where"] for e in reply["refused"]["shown"]
                                        if e["code"] == "TABLE_PART_MISMATCH"])
                self.assertEqual([p.name for p in out.iterdir()], ["loss-log.json"])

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
        self.assertIn("REFLECTION_UNSUPPORTED", log["refused"])  # the reason a mirror has no row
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
        self.assertEqual(l1["centering"], {
            "value": "4/ 2'", "unit": None, "iso10110": "4/ 2'", "source": "spec:defaults.centering",
            "reading": {"indication": "4/2'", "terms": {"tilt": {"value": "120", "unit": "arcsec"}},
                        "applies_to": "FINISHED_PART"}})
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

    def test_iso_10110_texts_are_converted_or_named_as_not_read(self):
        spec = self.temp / "codes.json"
        spec.write_text(json.dumps({
            "schema": "os-optics-kit.lens-spec", "schema_version": 1,
            "parts": {"L1": {"centering": "4/ 2", "material": {"bubbles": "01/ 2×0.1"},
                             "surfaces": {"S1": {"form": "3/ 2(0.5); λ = 632.8 nm", "imperfections": "5/ 60-40"}}},
                      "L2": {"centering": "4/ Δ1'"}}}), encoding="utf-8")
        out = self.temp / "codes"
        code, reply, err = _export(MANUFACTURING / "5000548a.json", out, "--spec", spec, "--xlsx")
        self.assertEqual((code, err, reply["status"]), (0, "", "EXPORTED"))
        model, log, rows = _read(out)
        l1 = model["elements"][0]
        form = l1["surfaces"][0]["form"]
        self.assertEqual((form["iso10110"], form["reading"]["terms"]["irregularity"],
                          form["reading"]["reference_wavelength_nm"]),
                         ("3/ 2(0.5); λ = 632.8 nm", {"value": "158.2", "unit": "nm"}, "632.8"))
        self.assertEqual(l1["material"]["bubbles"]["reading"]["applies_to"], "RAW_MATERIAL")
        self.assertIn("irregularity 158.2 nm", rows[0]["front_form_converted"])
        self.assertIn("irregularity 158.2 nm", (out / "manufacturing.md").read_text(encoding="utf-8"))
        # a text that is not read is kept and named
        self.assertEqual((l1["centering"]["iso10110"], l1["centering"]["reading"]["reason"], rows[0]["centering"]),
                         ("4/ 2", "NO_UNIT", "4/ 2"))
        self.assertEqual([(e["where"], e["field"], e["status"]) for e in log["entries"]
                          if e["code"] == "INDICATION_NOT_READ"],
                         [("L1", "centering", "DEGRADED"), ("L1", "surfaces.S1.imperfections", "DEGRADED"),
                          ("L2", "centering", "DEGRADED")])
        header, *lines = _sheets((out / "manufacturing.xlsx").read_bytes())["Indications"]
        table = [dict(zip([name for name, _ in header], line)) for line in lines]
        power = next(row for row in table if row["term"][0] == "power")
        self.assertEqual([power[c] for c in ("element_id", "field", "value", "unit", "reference_wavelength_nm")],
                         [("L1", False), ("surfaces.S1.form", False), ("632.8", True), ("nm", False), ("632.8", True)])

    def test_a_part_id_survives_renumbering_and_changes_with_the_part(self):
        def ids(document, name):
            path = self.temp / f"{name}.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            self.assertEqual(_export(path, self.temp / name)[0], 0)
            return {e["element_id"]: e["part_id"] for e in _read(self.temp / name)[0]["elements"]}

        document = json.loads((MANUFACTURING / "5000548a.json").read_text(encoding="utf-8"))
        before = ids(document, "numbered")
        text = json.dumps(document)
        renumbered = ids(json.loads(text.replace('"L3"', '"L9"').replace('"L2"', '"L3"').replace('"L9"', '"L2"')),
                         "renumbered")
        self.assertEqual(renumbered, {"L1": before["L1"], "L2": before["L3"], "L3": before["L2"], "L4": before["L4"]})
        lens = next(c for c in document["components"] if c["instance_id"] == "L4")
        model = next(m for m in document["optical_models"] if m["model_id"] == lens["optical_model_id"])
        model["model"]["surfaces"][1]["radius_mm"] = "-14.25"
        changed = ids(document, "changed")
        self.assertNotEqual(changed.pop("L4"), before.pop("L4"))
        self.assertEqual(changed, before)

    def test_a_chamfer_of_the_requirements_replaces_the_specs(self):
        requirements = self.temp / "chamfer-requirements.json"
        requirements.write_text(json.dumps({
            "schema": "os-optics-kit.dfx-requirements", "schema_version": 1,
            "parts": {"L1": {"surfaces": {"S1": {"chamfer": {"width_mm": "0.15", "angle_deg": "30"}},
                                          "S2": {"chamfer": None}}}}}), encoding="utf-8")
        out = self.temp / "chamfer"
        code, _, err = _export(MANUFACTURING / "5000548a.json", out, "--spec", MANUFACTURING / "spec.json",
                               "--requirements", requirements)
        self.assertEqual((code, err), (0, ""))
        surfaces = {e["element_id"]: e["surfaces"] for e in _read(out)[0]["elements"]}
        self.assertEqual(surfaces["L1"][0]["chamfer"]["source"], "requirements:parts.L1.surfaces.S1.chamfer")
        self.assertEqual(surfaces["L1"][0]["chamfer"]["value"]["width"], "0.15")
        self.assertIsNone(surfaces["L1"][1]["chamfer"]["value"])
        self.assertEqual(surfaces["L2"][0]["chamfer"]["source"], "spec:defaults.surfaces.*.chamfer")

    def test_a_form_indication_of_the_requirements_is_converted_or_named_as_not_read(self):
        requirements = self.temp / "indication-requirements.json"
        requirements.write_text(json.dumps({
            "schema": "os-optics-kit.dfx-requirements", "schema_version": 1,
            "parts": {"L1": {"surfaces": {"S1": {"form": {"indication": "3 / 2(0.5)"}},
                                          "S2": {"form": {"indication": "3 / λ/4"}}}}}}), encoding="utf-8")
        out = self.temp / "indication"
        code, _, err = _export(MANUFACTURING / "5000548a.json", out, "--requirements", requirements)
        self.assertEqual((code, err), (0, ""))
        model, log, _ = _read(out)
        front, back = (surface["form"] for surface in model["elements"][0]["surfaces"])
        self.assertEqual((front["iso10110"], front["reading"]["terms"]["irregularity"]["value"]), ("3 / 2(0.5)", "136.5175"))
        self.assertEqual((back["iso10110"], back["reading"]["terms"]), ("3 / λ/4", {}))
        entry, = (e for e in log["entries"] if e["code"] == "INDICATION_NOT_READ")
        self.assertIn("L1 states '3 / λ/4' for surfaces.S2.form", entry["detail"])

    def test_a_test_diameter_stated_with_a_form_indication_reaches_the_table(self):
        requirements = self.temp / "domain-requirements.json"
        requirements.write_text(json.dumps({
            "schema": "os-optics-kit.dfx-requirements", "schema_version": 1,
            "parts": {"L1": {"surfaces": {
                "S1": {"form": {"indication": "3/ 2(0.5)", "test_domain": {"diameter_mm": "3.5"}}},
                "S2": {"form": {"indication": "3/ λ/4", "test_domain": {"diameter_mm": "3.25"}}}}}}}), encoding="utf-8")
        out = self.temp / "domain"
        code, _, err = _export(MANUFACTURING / "5000548a.json", out, "--requirements", requirements, "--xlsx")
        self.assertEqual((code, err), (0, ""))
        model, _, rows = _read(out)
        front, back = (surface["form"] for surface in model["elements"][0]["surfaces"])
        self.assertEqual((front["value"], back["value"]),
                         tuple({"test_domain": {"kind": "DIAMETER", "diameter_mm": d}} for d in ("3.5", "3.25")))
        self.assertTrue(rows[0]["front_form_converted"].endswith("; test diameter 3.5 mm"), rows[0]["front_form_converted"])
        self.assertTrue(rows[0]["back_form_converted"].endswith("; test diameter 3.25 mm"))
        self.assertIn("test diameter 3.5 mm", (out / "manufacturing.md").read_text(encoding="utf-8"))
        header, *lines = _sheets((out / "manufacturing.xlsx").read_bytes())["Indications"]
        names = [name for name, _ in header]
        diameters = [(line[names.index("field")][0], line[names.index("value")], line[names.index("unit")][0])
                     for line in lines if line[names.index("term")][0] == "test_diameter"]
        self.assertEqual(diameters, [("surfaces.S1.form", ("3.5", True), "mm"), ("surfaces.S2.form", ("3.25", True), "mm")])

    def test_a_spec_part_that_names_no_lens_is_refused(self):
        spec = json.loads((MANUFACTURING / "spec.json").read_text(encoding="utf-8"))
        spec["parts"]["L9"] = {"part_number": "X"}
        path = self.temp / "unknown-spec.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        out = self.temp / "unknown-spec"
        code, reply, err = _export(MANUFACTURING / "5000548a.json", out, "--spec", path)
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "SPEC_PART_UNKNOWN"))
        self.assertFalse(out.exists())

    def check_glass_withheld(self, document: dict, name: str, withheld: dict[str, list[str]],
                             constant: bool = False) -> None:
        """Export ``document`` with the CLI: the glass numbers of ``withheld`` (element -> ``nd``/``vd``) are null and
        missing in the JSON, empty in the CSV, missing in the Markdown and explained in the loss log, by the glass's
        band and the lines outside it or (``constant``) by its constant index; every other glass number is the surface
        table's, and the golden table's for a glass of the in-band microscope objective."""
        from os_optics.prescription import extract_surface_table

        project = self.temp / f"{name}.json"
        project.write_text(json.dumps(document), encoding="utf-8")
        out = self.temp / name
        code, reply, err = _export(project, out)
        self.assertEqual((code, err, reply["status"]), (0, "", "EXPORTED"))
        self.assertEqual(sorted(p.name for p in out.iterdir()), OUTPUTS)
        model, log, rows = _read(out)
        markdown = (out / "manufacturing.md").read_text(encoding="utf-8")
        sections = {block.split("\n", 1)[0]: block for block in markdown.split("\n## ")[1:]}
        golden = {e["element_id"]: e["material"] for e in
                  json.loads((GOLDEN / "manufacturing.json").read_text(encoding="utf-8"))["elements"]}
        table, _ = extract_surface_table(document)
        materials = {m["material_id"]: m for m in table.as_dict()["materials"]}
        details = {(e["where"], e["field"]): e["detail"] for e in log["entries"] if e["code"] == "SPEC_FIELD_MISSING"}
        lines = _vacuum_lines()
        for element, row in zip(model["elements"], rows):
            eid, material = element["element_id"], element["material"]
            record = materials[material["material_id"]]
            position = list(materials).index(material["material_id"])
            band = record["definition"]["valid_band_nm"]
            for symbol in ("nd", "vd"):
                with self.subTest(element=eid, field=symbol):
                    path = f"material.{symbol}"
                    if symbol in withheld.get(eid, []):
                        self.assertEqual(material[symbol],
                                         {"value": None, "unit": None, "iso10110": None, "source": None})
                        self.assertIn(path, element["missing"])
                        self.assertEqual(row[symbol], "")
                        self.assertIn(f"| {path} | missing |  |  |  |", sections[eid])
                        detail = details[(eid, path)]
                        if constant:
                            self.assertEqual(record["dispersion_kind"], "CONSTANT_INDEX")
                            self.assertIn("has a constant index (CONSTANT_INDEX), with no dispersion of its own",
                                          detail)
                        else:
                            self.assertIn(f"{band['min_nm']}-{band['max_nm']} nm (vacuum)", detail)
                            needed = ("d",) if symbol == "nd" else ("d", "F", "C")
                            low, high = Decimal(band["min_nm"]), Decimal(band["max_nm"])
                            for line in needed:  # the lines outside the band are named with their vacuum wavelength
                                named = f"{line} ({lines[line].quantize(Decimal('0.0001'))} nm in vacuum"
                                self.assertEqual(named in detail, not low <= lines[line] <= high, (line, detail))
                        if record[symbol] is not None:  # the table states a value: withheld, and said so
                            self.assertIn("is not written", detail)
                    else:
                        self.assertEqual(material[symbol], {"value": record[symbol], "unit": None, "iso10110": None,
                                                            "source": f"surface_table:materials[{position}].{symbol}"})
                        self.assertIsNotNone(record[symbol])
                        if golden[eid]["material_id"] == material["material_id"]:
                            self.assertEqual(material[symbol], golden[eid][symbol])
                        self.assertNotIn(path, element["missing"])
                        self.assertNotIn(f"| {path} | missing |", sections[eid])
                        self.assertEqual(row[symbol], record[symbol])
                        self.assertNotIn((eid, path), details)
            self.assertEqual(row["missing_fields"], str(len(element["missing"])))
            summary = next(line for line in markdown.splitlines() if line.startswith(f"| {eid} |"))
            self.assertEqual(summary.split(" | ")[2:4], [material["nd"]["value"] or "", material["vd"]["value"] or ""])
        missing = [(e["where"], e["field"]) for e in log["entries"] if e["code"] == "SPEC_FIELD_MISSING"]
        self.assertEqual(missing, [(e["element_id"], path) for e in model["elements"] for path in e["missing"]])
        self.assertEqual(reply["missing_fields"]["total"], len(missing))

    def test_a_glass_band_without_the_c_line_withholds_v_d(self):
        """The band holds the d and F lines but ends before C (656.45 nm in vacuum): n_d stays, V_d is not written."""
        document = _bounded_glass("HOYA_LAC7", "620")
        self.assertEqual(sorted({line["wavelength_nm"] for c in document["components"]
                                 for line in (c.get("source_model") or {}).get("spectral_lines", [])}),
                         [486.266176, 587.721865])
        self.check_glass_withheld(document, "band-620", {"L1": ["vd"], "L3": ["vd"]})

    def test_a_glass_band_without_the_d_line_withholds_n_d_and_v_d(self):
        """The band ends at 560 nm, before the d line: neither n_d nor V_d is written. The sources keep the F line and
        gain an e line (546.07 nm) as the in-band primary wavelength; the stop is named (FLOAT_BY_STOP), since the
        Project's OBJECT_NA entrance-pupil plane is the paraxial pupil at the d line."""
        document = _bounded_glass("HOYA_LAC7", "560")
        for component in document["components"]:
            source = component.get("source_model")
            if source and "spectral_lines" in source:
                source["spectral_lines"].append({**source["spectral_lines"][0], "wavelength_nm": 546.07})
        document["system_aperture"] = {"kind": "FLOAT_BY_STOP", "stop_surface_id": "L3/S2",
                                       "object_conjugate": "FINITE", "primary_wavelength_nm": 546.07}
        self.check_glass_withheld(document, "band-560", {"L1": ["nd", "vd"], "L3": ["nd", "vd"]})

    def test_a_constant_index_glass_has_no_v_d(self):
        """A .zmx whose glass names no catalog holds is imported with constant indices (CONSTANT_INDEX): such a glass
        has no dispersion of its own, so its V_d is not written (the table's value, relative to air, differs between the
        F and C lines only by the air's dispersion); its n_d is the table's."""
        text = (PRESCRIPTIONS / "5000548a.zmx").read_bytes().decode("utf-16")
        renamed = text.replace("GLAS LAC7 ", "GLAS NOCAT7 ").replace("GLAS CAF2 ", "GLAS NOCAF2 ")
        self.assertEqual(renamed.count("GLAS NOCAT7 ") + renamed.count("GLAS NOCAF2 "), 4)
        source = self.temp / "constant.zmx"
        source.write_bytes(renamed.encode("utf-16"))
        document = json.loads(_import(source, PRESCRIPTIONS / "microscope-glasses.json",
                                      self.temp / "constant-import.json").read_text(encoding="utf-8"))
        self.assertEqual({m["dispersion"]["kind"] for m in document["model_materials"]}, {"CONSTANT_INDEX"})
        self.check_glass_withheld(document, "constant", {e: ["vd"] for e in FIXTURES["5000548a"][3]}, constant=True)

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


    def studies(self, name: str) -> tuple[Path, Path]:
        """The small studies of ``test_export_tolerance`` on the microscope objective: ``R2`` bends L1/S2,
        ``L1_decentre_x`` moves L1 and ``pair_shift`` moves two lenses, which binds it to none."""
        document = json.loads((MANUFACTURING / "5000548a.json").read_text(encoding="utf-8"))
        model = next(c["optical_model_id"] for c in document["components"] if c["instance_id"] == "L1")
        tol, sens = write_study(self.temp / name, project=document)

        def rebase(study):
            for parameter in [*study["normalized"]["parameters"], *study.get("spec", {}).get("parameters", [])]:
                for op in parameter["ops"]:
                    if "model_id" in op:
                        op["model_id"] = model
            study["base_project"]["document_sha256"] = em.wc.canonical_digest(document)

        edit_json(tol / "study.json", rebase)
        edit_json(sens / "study.json", rebase)
        return tol, sens

    def test_simulated_tolerances_are_listed_with_the_lens_they_perturb(self):
        tol, sens = self.studies("joined")
        out = self.temp / "joined-out"
        code, reply, err = _export(MANUFACTURING / "5000548a.json", out, "--tolerance", tol, "--sensitivity", sens)
        self.assertEqual((code, err, reply["status"]), (0, "", "EXPORTED"))
        self.assertEqual(sorted(p.name for p in out.iterdir()), sorted([*OUTPUTS, "manufacturing-tolerances.csv"]))
        model, log, rows = _read(out)
        elements = {e["element_id"]: e for e in model["elements"]}
        radius, decentre = elements["L1"]["tolerances"]
        self.assertEqual((radius["parameter"], radius["surface"], radius["field"], radius["low"], radius["high"]),
                         ("R2", "S2", "R", -0.1, 0.1))
        self.assertEqual((decentre["surface"], decentre["field"], decentre["unit"]), (None, "decentre_x", "um"))
        # |0.3 mm/mm x 0.1 mm| and |-1 mm/mm x 40 um|
        contributions = [entry["targets"][0]["contribution"] for entry in (radius, decentre)]
        self.assertEqual([round(c, 12) for c in contributions], [0.03, 0.04])
        self.assertAlmostEqual(decentre["targets"][0]["rss_share"], 0.04 ** 2 / (0.03 ** 2 + 0.04 ** 2))
        self.assertEqual(elements["L2"]["tolerances"], [])
        # a simulated offset is no drawing tolerance: that field stays missing
        self.assertIn("surfaces.S2.radius_tolerance", elements["L1"]["missing"])
        self.assertIsNone(elements["L1"]["surfaces"][1]["radius_tolerance"]["value"])
        left = {(r["surface"], r["field"]) for r in elements["L1"]["not_simulated"]}
        self.assertIn(("S1", "R"), left)
        self.assertNotIn(("S2", "R"), left)
        (other,) = model["other_tolerances"]
        self.assertEqual((other["parameter"], other["element"]), ("pair_shift", None))
        codes = {(e["code"], e["where"]) for e in log["entries"]}
        self.assertIn(("PARAM_UNBOUND", "parameter:pair_shift"), codes)
        self.assertIn(("TOLERANCE_NOT_SIMULATED", "L2/S1"), codes)
        table = list(csv.DictReader(io.StringIO((out / "manufacturing-tolerances.csv").read_text(encoding="utf-8"))))
        self.assertEqual([(r["element_id"], r["parameter"]) for r in table],
                         [("L1", "R2"), ("L1", "L1_decentre_x"), ("", "pair_shift")])
        self.assertEqual((table[2]["contribution"], table[2]["note"] != ""), ("", True))
        self.assertIn("| S2 | R | -0.1 to 0.1 mm | R2 | spot | 0.03 mm | 0.36 |",
                      (out / "manufacturing.md").read_text(encoding="utf-8"))

    def test_a_study_of_another_design_is_not_joined(self):
        tol, sens = self.studies("other")
        edit_json(sens / "study.json", lambda s: s["base_project"].update(project_hash="b" * 64))
        out = self.temp / "other-out"
        code, reply, err = _export(MANUFACTURING / "5000548a.json", out, "--tolerance", tol, "--sensitivity", sens)
        self.assertEqual((code, reply["status"]), (1, "REFUSED"))  # written, with the contributions missing
        model, log, _ = _read(out)
        self.assertEqual(log["refused"], ["SENSITIVITY_STUDY_MISMATCH"])
        self.assertIsNone(model["elements"][0]["tolerances"][0]["targets"][0]["contribution"])
        edit_json(tol / "study.json", lambda s: s["base_project"].update(document_sha256="c" * 64))
        for args, expected in ((("--tolerance", tol), "PROJECT_MISMATCH"), (("--sensitivity", sens), "BAD_ARGUMENT")):
            code, _, err = _export(MANUFACTURING / "5000548a.json", self.temp / "never", *args)
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, expected))
        self.assertFalse((self.temp / "never").exists())

    def test_a_zero_tolerance_study_is_named(self):
        tol, _ = self.studies("zero")
        edit_json(tol / "summary.json", lambda s: s["sampling"].update(zero_tolerance=True))
        out = self.temp / "zero-out"
        code, reply, _ = _export(MANUFACTURING / "5000548a.json", out, "--tolerance", tol)
        self.assertEqual((code, reply["status"]), (1, "REFUSED"))
        self.assertEqual(_read(out)[1]["refused"], ["ZERO_TOLERANCE_STUDY"])

    def test_the_workbook_holds_the_same_cells(self):
        tol, sens = self.studies("book")
        args = ("--tolerance", tol, "--sensitivity", sens, "--spec", MANUFACTURING / "spec.json", "--xlsx")
        books = []
        for name in ("book-1", "book-2"):
            code, reply, err = _export(MANUFACTURING / "5000548a.json", self.temp / name, *args)
            self.assertEqual((code, err, reply["files"]["xlsx"]), (0, "", "manufacturing.xlsx"))
            books.append((self.temp / name / "manufacturing.xlsx").read_bytes())
        self.assertEqual(*books)
        sheets = _sheets(books[0])
        self.assertEqual(list(sheets), ["Elements", "Indications", "Tolerances", "Losses", "Limitations"])
        for sheet, file in (("Elements", "manufacturing.csv"), ("Tolerances", "manufacturing-tolerances.csv")):
            text = (self.temp / "book-1" / file).read_text(encoding="utf-8")
            self.assertEqual([[value for value, _ in row] for row in sheets[sheet]], list(csv.reader(io.StringIO(text))))
        header, first = sheets["Elements"][:2]
        kinds = {name: number for (name, _), (_, number) in zip(header, first)}
        self.assertTrue(kinds["front_radius_mm"] and kinds["nd"])
        self.assertFalse(kinds["part_number"] or kinds["front_radius_iso10110"])
        log = json.loads((self.temp / "book-1" / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual(len(sheets["Losses"]), 1 + len(log["entries"]))


class JoinTests(unittest.TestCase):
    """Which element a parameter belongs to, without an Engine."""

    def test_a_cemented_face_belongs_to_both_glasses_and_a_component_to_all(self):
        def glass(element_id, component, *surfaces):
            return {"element_id": element_id, "component": component, "surfaces": [{"surface_id": s} for s in surfaces]}

        def parameter(name, element, surface):
            return {"name": name, "unit": "mm", "nominal": 0.0, "low": -1.0, "high": 1.0, "tolerance": 1.0,
                    "distribution": "uniform", "binds": {"element": element, "surface": surface, "field": "R"},
                    "binds_source": "spec", "unbound_reason": None}

        body = {"elements": [glass("L2:G1", "L2", "S1", "S2"), glass("L2:G2", "L2", "S2", "S3")]}
        em.join_tolerances(body, {"budgets": [], "not_simulated": [], "parameters": [
            parameter("face", "L2", "S2"), parameter("rim", "L2", "S3"), parameter("tilt", "L2", None),
            parameter("stop", "STOP", None)]})
        self.assertEqual([[(t["parameter"], t["also"]) for t in e["tolerances"]] for e in body["elements"]],
                         [[("face", ["L2:G2"]), ("tilt", ["L2:G2"])],
                          [("face", ["L2:G1"]), ("rim", []), ("tilt", ["L2:G1"])]])
        self.assertEqual([(t["parameter"], t["reason"]) for t in body["other_tolerances"]],
                         [("stop", "STOP is not a glass element of this table")])


@requires_extraction
class GlassLineTests(unittest.TestCase):
    """The band rule on one surface-table material: closed bands of vacuum wavelengths against the surface table's d,
    F and C lines."""

    def record(self, low="450", high="700", nd="1.5", vd="60.5"):
        band = None if low is None else {"min_nm": low, "max_nm": high, "status": "SPECIFIED"}
        definition = {} if band is None else {"valid_band_nm": band}
        return {"material_id": "GLASS", "nd": nd, "vd": vd, "definition": definition}

    def test_the_lines_are_the_surface_tables_air_lines_in_vacuum(self):
        lines = {name: (air, vacuum) for name, air, vacuum in em.standard_lines()}
        self.assertEqual(sorted(lines), ["C", "F", "d"])
        self.assertEqual({name: air for name, (air, _) in lines.items()},
                         {"d": Decimal("587.5618"), "F": Decimal("486.1327"), "C": Decimal("656.2725")})
        self.assertEqual({name: vacuum for name, (_, vacuum) in lines.items()}, _vacuum_lines())
        for name, (air, vacuum) in lines.items():
            self.assertTrue(Decimal("0.1") < vacuum - air < Decimal("0.2"), name)

    def test_a_band_is_closed_and_in_vacuum_wavelengths(self):
        d, f, c = (_vacuum_lines()[name] for name in ("d", "F", "C"))
        cases = [
            (self.record(), ("1.5", "60.5")),
            (self.record(str(f), str(c)), ("1.5", "60.5")),  # the band's ends are the F and C lines: held
            (self.record("486.2", "656.3"), ("1.5", None)),  # past both air lines, short of both vacuum lines
            (self.record(str(f + Decimal("1E-20")), "700"), ("1.5", None)),
            (self.record("450", str(c - Decimal("1E-20"))), ("1.5", None)),
            (self.record("590", "700"), (None, None)),
            (self.record(str(d), str(d)), ("1.5", None)),
            (self.record(None), (None, None)),  # no band: nothing to check the numbers against
        ]
        for record, expected in cases:
            with self.subTest(band=record["definition"].get("valid_band_nm")):
                self.assertEqual((em._glass_number(record, "nd"), em._glass_number(record, "vd")), expected)

    def test_the_detail_names_only_what_the_table_shows(self):
        held = em._glass_detail("L1", "vd", self.record(vd=None))
        self.assertEqual(held, "the surface table states no V_d for the glass GLASS of L1; its declared band "
                         "450-700 nm (vacuum) holds the d, F and C lines")
        unstated = em._glass_detail("L1", "vd", self.record("450", "620", vd=None))
        self.assertIn("does not hold the C (656.4507 nm in vacuum, 656.2725 nm in standard air) line", unstated)
        self.assertIn("the surface table states no value", unstated)
        self.assertNotIn("not written", unstated)
        withheld = em._glass_detail("L1", "nd", self.record("450", "560"))
        self.assertIn("does not hold the d (587.7219 nm in vacuum, 587.5618 nm in standard air) line that n_d",
                      withheld)
        self.assertIn("is not written", withheld)
        self.assertIn("declares no validity band", em._glass_detail("L1", "nd", self.record(None)))
        for value in ("NaN", "Infinity"):  # not a band: nothing to check against
            self.assertIsNone(em._glass_number(self.record(value, "700"), "nd"))
        # a line printed inside the band beside it would contradict the detail: more decimals, never a contradiction
        low = _vacuum_lines()["F"].quantize(Decimal("0.00001")) + Decimal("0.00001")  # just above F: F is outside
        edge = em._glass_detail("L1", "vd", self.record(str(low), "700"))
        printed = Decimal(edge.split("the F (", 1)[1].split(" nm in vacuum", 1)[0])
        self.assertLess(printed, low, edge)

    def test_a_constant_index_has_no_v_d(self):
        record = {**self.record(), "dispersion_kind": "CONSTANT_INDEX", "vd": "-129186.31479374"}
        self.assertEqual((em._glass_number(record, "nd"), em._glass_number(record, "vd")), ("1.5", None))
        self.assertEqual(em._glass_detail("L1", "vd", record), "the glass GLASS of L1 has a constant index "
                         "(CONSTANT_INDEX), with no dispersion of its own: V_d is not defined; the surface table's "
                         "value is not written")

    def test_an_engine_without_the_standard_lines_says_so(self):
        from os_optics.prescription import surface_table

        em.standard_lines.cache_clear()
        self.addCleanup(em.standard_lines.cache_clear)
        with patch.object(surface_table, "C_LINE_AIR_NM", None):
            delattr(surface_table, "C_LINE_AIR_NM")
            with self.assertRaises(em.wc.WorkflowError) as raised:
                em.standard_lines()
        self.assertEqual(raised.exception.code, "ENGINE_FEATURE_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
