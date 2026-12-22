"""Read the spectral sum as an Engine quantity, including phase, evidence and refused inputs."""

from __future__ import annotations

import copy
import json
import unittest

from os_optics_kit import imaging_results as ir
from os_optics_kit import mtf
from tests.test_mtf import read, run_mtf
from tests.workflow_fixtures import TempDir, requires_matplotlib, requires_numpy

SOURCE = "camera.left"
POLY = SOURCE + "#poly"


def _document():
    """Synthetic overlapping axes. Two high-contrast lines cancel at one tangential frequency."""
    arrays, quantities = {}, []
    doc = {"schema": ir.SCHEMA, "analysis": ir.ANALYSIS, "analysis_version": "1.3",
           "settings": {"monitor": "image", "request": {"polychromatic": True, "fields": [SOURCE]}},
           "arrays": arrays, "quantities": quantities}

    def add(line_id, key, values, wavelength=None):
        name = line_id + "." + key
        quantities.append({"quantity_id": name, "state": "KNOWN", "values_ref": name,
                           "scope": {"source_id": SOURCE, "observation_id": "image", "wavelength_nm": wavelength},
                           "convergence": {"converged": True, "difference": 0.01}})
        arrays[name] = values

    spectrum = []
    for index, wavelength in enumerate((500, 600)):
        line = f"{SOURCE}#{index}"
        spectrum.append({"line_id": line, "weight": 0.5, "wavelength_nm": wavelength})
        arrays[line + ir.FREQUENCY_SUFFIX] = [0, 50]
        for direction in ir.DIRECTIONS:
            add(line, "mtf_" + direction, [0.97, 0.81], wavelength)
    arrays[POLY + ".spectrum"] = {"lines": spectrum, "normalization": "PER_LINE_DC", "pixel_response": "NONE",
                                   "weight_basis": "SOURCE_POWER"}
    arrays[POLY + ".rays"] = {"reference_line_id": SOURCE + "#0", "image_axis": [1, 0, 0],
                               "tangential_axis": [0, 1, 0], "sagittal_axis": [0, 0, 1]}
    arrays[POLY + ir.FREQUENCY_SUFFIX] = [0, 25, 50, 1000]
    coarse, fine = ({"launch_grid": n, "lines": [{"line_id": entry["line_id"]} for entry in spectrum]}
                    for n in (32, 64))
    arrays[POLY + ".sampling"] = [coarse, fine]
    delta = arrays[POLY + ".absolute_difference"] = {}
    for direction, contrast in zip(ir.DIRECTIONS, (0.0, 0.8)):
        for key, values, first in (("mtf_" + direction, [1.0, 0.5, contrast, None], 0.49),
                                   ("otf_" + direction, [[1, 0], [-0.3, -0.4], [contrast, 0], None], [-0.294, -0.392])):
            add(POLY, key, values)
            fine[key] = copy.deepcopy(values)
            coarse[key] = [values[0], first, values[2], None]
            delta[key] = [0, 0.01, 0, None]
    return doc


def _quantity(doc, key):
    return next(q for q in doc["quantities"] if q["quantity_id"] == POLY + "." + key)


class SpectralAnalysisTests(unittest.TestCase):
    def test_reader_preserves_sign_phase_frequency_and_source(self):
        doc = ir.load(_document())
        self.assertEqual([line["line_id"] for line in ir.lines(doc)], [SOURCE + "#0", SOURCE + "#1", POLY])
        line = ir.lines(doc)[-1]
        self.assertEqual((line["source_id"], line["wavelength_nm"], line["spectral_index"]), (SOURCE, None, None))
        self.assertEqual(line["spectrum"], doc["arrays"][POLY + ".spectrum"])
        self.assertIsNone(ir.line_of_path(POLY))
        otf = ir.curve(doc, POLY, "otf")
        self.assertEqual(otf["value_kind"], "EXACT")
        self.assertEqual(ir.otf_at(otf, 25), (-0.3 - 0.4j, "KNOWN"))
        self.assertEqual(ir.otf_at(otf, 1000), (None, "BEYOND_NYQUIST"))
        self.assertEqual(ir.otf_at(otf, 30), (None, "FREQUENCY_NOT_SAMPLED"))
        self.assertEqual(ir.value_at(ir.curve(doc, SOURCE + "#0"), 50), (0.81, "KNOWN"))
        self.assertEqual(ir.value_at(ir.curve(doc, POLY), 50), (0.0, "KNOWN"))
        self.assertEqual(ir.value_at(ir.curve(doc, SOURCE), 50), (None, "ABSENT"))
        with self.assertRaises(ValueError):
            ir.value_at(otf, 25)
        with self.assertRaises(ValueError):
            ir.otf_at(ir.curve(doc, POLY), 25)

    def test_saved_json_and_csv_keep_the_grid_comparison_and_blank_wavelength(self):
        doc = _document()
        with TempDir() as tmp:
            saved = tmp / "imaging.json"
            saved.write_text(json.dumps(doc), encoding="utf-8")
            out = tmp / "out"
            code, summary, err = run_mtf("--imaging", saved, "--out", out, "--no-figures")
            self.assertEqual(code, 0, err)
            self.assertEqual(summary["counts"]["curves"], 14)
            records = mtf.read_csv(out / "mtf.csv")
            self.assertEqual(records, mtf.rows(doc))
            rows = [row for row in records if row["field"] == POLY and row["direction"] == "tangential"]
            self.assertEqual([row["mtf"] for row in rows], [1, 0.5, 0, None])
            self.assertTrue(all(row["wavelength_nm"] is None and row["source_id"] == SOURCE for row in rows))
            self.assertTrue(all(row["diffraction_limited_mtf_status"] == row["geometric_mtf_status"] == "ABSENT"
                                for row in rows))
            self.assertEqual(rows[-1]["mtf_status"], "BEYOND_NYQUIST")
            report = read(out / "mtf.json")
            item = report["lines"][-1]
            self.assertEqual(item["image_point"]["reference_line_id"], SOURCE + "#0")
            self.assertEqual(item["image_point"]["sagittal_axis"], [0, 0, 1])
            self.assertEqual(item["otf"][0]["values"], doc["arrays"][POLY + ".otf_tangential"])
            for key in ("spectrum", "sampling", "absolute_difference"):
                self.assertEqual(item[key], doc["arrays"][POLY + "." + key])
            self.assertNotIn("no polychromatic", report["conventions"]["spectrum"])

    def test_refused_values_never_escape_via_secondary_arrays(self):
        doc = _document()
        for key in ("mtf_tangential", "otf_tangential"):
            _quantity(doc, key).update(state="OUT_OF_MODEL_SCOPE", reason="COATING_OUT_OF_RANGE")
        _quantity(doc, "mtf_sagittal")["convergence"]["converged"] = False
        for level in doc["arrays"][POLY + ".sampling"]:
            level["lines"][0]["otf_tangential"] = level["otf_tangential"]
        report = mtf.build(doc, source={})
        self.assertEqual(report["status"], "INCOMPLETE")
        item = report["lines"][-1]
        self.assertEqual(item["tangential_status"], "OUT_OF_MODEL_SCOPE")
        self.assertEqual(item["sagittal_status"], "NOT_CONVERGED")
        self.assertIsNone(item["otf"][0]["values"])
        self.assertEqual(ir.otf_at(ir.curve(doc, POLY, "otf"), 25), (None, "OUT_OF_MODEL_SCOPE"))
        for level in [*item["sampling"], item["absolute_difference"]]:
            self.assertNotIn("mtf_tangential", level)
            self.assertNotIn("otf_tangential", level)
            self.assertIn("mtf_sagittal", level)
        self.assertNotIn("otf_tangential", item["sampling"][0]["lines"][0])

    def test_refused_or_missing_sum_does_not_fall_back_to_a_line(self):
        doc = _document()
        del doc["arrays"][POLY + ir.FREQUENCY_SUFFIX]
        for key in ("mtf_tangential", "mtf_sagittal", "otf_tangential", "otf_sagittal"):
            _quantity(doc, key).update(state="OUT_OF_MODEL_SCOPE", reason="COATING_OUT_OF_RANGE", values_ref=None)
        report = mtf.build(doc, source={})
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["not_analysed"][0]["reason"], "COATING_OUT_OF_RANGE")
        doc["quantities"] = [q for q in doc["quantities"] if not q["quantity_id"].startswith(POLY)]
        doc["arrays"] = {k: v for k, v in doc["arrays"].items() if not k.startswith(POLY)}
        report = mtf.build(doc, source={})
        self.assertEqual(report["not_analysed"][0]["reason"], "POLYCHROMATIC_MISSING")
        self.assertEqual(ir.value_at(ir.curve(doc, POLY), 50), (None, "ABSENT"))

    def test_saved_spectrum_is_bound_to_the_requested_monitor_lines_weights_and_fine_grid(self):
        doc = _document()
        request = doc["settings"]["request"]
        request.update(wavelengths_nm=[600, 500], spectral_weights=[9, 1], frequencies_cyc_per_mm=[0, 25, 50, 1000])
        spectrum = doc["arrays"][POLY + ".spectrum"]
        spectrum["weight_basis"] = "REQUEST"
        for line, weight in zip(spectrum["lines"], [0.1, 0.9]):
            line["weight"] = weight
        self.assertEqual(ir.curve(doc, POLY)["status"], "KNOWN")
        for fault in ("missing", "weights", "wavelength", "component", "monitor", "scope", "axes", "samples",
                      "line", "duplicate", "reference"):
            with self.subTest(fault=fault):
                damaged = copy.deepcopy(doc)
                arrays = damaged["arrays"]
                lines = arrays[POLY + ".spectrum"]["lines"]
                fine = arrays[POLY + ".sampling"][-1]
                if fault == "missing":
                    del arrays[POLY + ".spectrum"]
                elif fault == "weights":
                    lines[0]["weight"], lines[1]["weight"] = lines[1]["weight"], lines[0]["weight"]
                elif fault == "wavelength":
                    lines[0]["wavelength_nm"] = 501
                elif fault == "component":
                    fine["lines"].pop()
                elif fault == "monitor":
                    _quantity(damaged, "mtf_tangential")["scope"]["observation_id"] = "elsewhere"
                elif fault == "scope":
                    damaged["quantities"][0]["scope"]["source_id"] = "elsewhere"
                elif fault == "axes":
                    arrays[POLY + ir.FREQUENCY_SUFFIX][1] = 26
                elif fault == "samples":
                    fine["mtf_tangential"][1] = 0.6
                elif fault == "line":
                    lines[0]["line_id"] = "other#0"
                elif fault == "duplicate":
                    lines[1].update(lines[0])
                elif fault == "reference":
                    arrays[POLY + ".rays"]["reference_line_id"] = "other#0"
                record = ir.curve(damaged, POLY)
                self.assertEqual(ir.value_at(record, 25), (None, "NO_CURVE"))
                self.assertEqual(record["value_kind"], "NO_VALUE")
                self.assertEqual(mtf.build(damaged, source={})["status"], "INCOMPLETE")
                self.assertEqual(ir.value_at(ir.curve(damaged, SOURCE + "#1"), 50), (0.81, "KNOWN"))

    def test_sum_checks_the_archived_complex_contributions_before_taking_the_modulus(self):
        doc = _document()
        fine = doc["arrays"][POLY + ".sampling"][-1]
        for entry, sign in zip(fine["lines"], [-1, 1]):
            entry["otf_tangential"] = [[1, 0], [-0.3, -0.4], [0, sign], None]
        self.assertEqual(ir.value_at(ir.curve(doc, POLY), 50), (0.0, "KNOWN"))
        fine["lines"][1]["otf_tangential"][2][1] = -1
        self.assertEqual(ir.value_at(ir.curve(doc, POLY), 50), (None, "NO_CURVE"))
        self.assertEqual(ir.otf_at(ir.curve(doc, POLY, "otf"), 50), (None, "NO_CURVE"))
        self.assertEqual(ir.value_at(ir.curve(doc, POLY, direction="sagittal"), 50), (0.8, "KNOWN"))

    @requires_numpy
    def test_sfr_refuses_a_saved_sum_with_a_missing_spectrum(self):
        from os_optics_kit import sfr

        doc = _document()
        del doc["arrays"][POLY + ".spectrum"]
        with TempDir() as tmp:
            saved = tmp / "imaging.json"
            saved.write_text(json.dumps(doc), encoding="utf-8")
            with self.assertRaises(sfr.SfrError):
                sfr.read_design(saved, line=POLY)

    def test_malformed_or_cross_wired_arrays_are_unusable(self):
        for ref in (None, SOURCE + "#0.mtf_tangential", POLY + ".mtf_sagittal"):
            doc = _document()
            _quantity(doc, "mtf_tangential")["values_ref"] = ref
            self.assertEqual(ir.curve(doc, POLY)["status"], "NO_CURVE")
            self.assertEqual(mtf.build(doc, source={})["status"], "INCOMPLETE")
        for value in ([1], [1, float("nan")], True, 0.7):
            doc = _document()
            doc["arrays"][POLY + ".otf_tangential"][0] = value
            self.assertEqual(ir.otf_at(ir.curve(doc, POLY, "otf"), 0), (None, "NO_CURVE"))

    @requires_numpy
    def test_sfr_requires_an_explicit_spectral_selection_and_keeps_the_weights(self):
        from os_optics_kit import sfr

        doc = _document()
        with TempDir() as tmp:
            saved = tmp / "imaging.json"
            saved.write_text(json.dumps(doc), encoding="utf-8")
            with self.assertRaises(sfr.SfrError) as caught:
                sfr.read_design(saved, line=SOURCE)
            self.assertIn(POLY + " (polychromatic)", str(caught.exception))
            self.assertNotIn("None nm", str(caught.exception))
            design = sfr.read_design(saved, line=POLY)
            self.assertEqual(design["spectrum"], doc["arrays"][POLY + ".spectrum"])
            self.assertEqual(design["curves"]["tangential"][1].tolist(), [1, 0.5, 0])
            self.assertEqual(design["dropped_null_frequencies"]["tangential"], [1000])

    @requires_matplotlib
    def test_figure_names_the_spectral_sum_and_its_coarse_grid(self):
        with TempDir() as tmp:
            saved = tmp / "imaging.json"
            saved.write_text(json.dumps(_document()), encoding="utf-8")
            out = tmp / "out"
            code, _, err = run_mtf("--imaging", saved, "--out", out)
            self.assertEqual(code, 0, err)
            svg = (out / "mtf-camera.left-poly.svg").read_text(encoding="utf-8")
            self.assertIn("Polychromatic MTF", svg)
            self.assertIn("grid 32", svg)
            self.assertIn("grid 64", svg)
            self.assertIn("|ΔMTF|", svg)
            self.assertNotIn("None nm", svg)
            self.assertTrue((out / "mtf-camera.left-poly.png").stat().st_size > 10_000)
