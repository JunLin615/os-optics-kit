"""``os-optics-kit export compare``: an exported and re-imported file against its source Project.

The flat-rim lens is the public two-surface example of JunLin615/os-optics#226: front ``-0.1 min(r^2, 1)``, back
``d - 0.2 r^2 + 0.05 r^4`` out to r = 2 mm, so its smallest thickness is ``d - 0.1`` at ``r = sqrt(2)``. The other
prescriptions are the round-trip fixtures of ``tests/data/prescription``.
"""

import json
import math
from pathlib import Path
import unittest

from os_optics_kit import cli, export_compare as ec, import_prescription
from tests.workflow_fixtures import HAS_ENGINE, TempDir, invoke

PRESCRIPTIONS = Path(__file__).parent / "data" / "prescription"
GLASSES = PRESCRIPTIONS / "microscope-glasses.json"
FLAT_RIM = """MODE SEQ
UNIT MM
ENPD 1
FTYP 0 0 1 1 0 0 0
XFLN 0
YFLN 0
WAVM 1 0.546 1
PWAV 1
SURF 0
DISZ INFINITY
SURF 1
STOP
TYPE EVENASPH
CURV -0.2
CONI -1
DISZ 0.16
GLAS ___BLANK 1 0 1.5 60
DIAM 1 1 0 0 1
MEMA 2 1
SURF 2
TYPE EVENASPH
CURV -0.4
CONI -1
PARM 2 0.05
DISZ 5
DIAM 2 1 0 0 1
MEMA 2 1
SURF 3
DIAM 2 0
"""


def _row(kind, radius, material=None):
    return {"kind": kind, "radius_mm": radius, "material": material}


class MatchTests(unittest.TestCase):
    """The surfaces of the two sequences, without an Engine."""

    LENSES = [_row("REFRACTIVE", "50", "A"), _row("REFRACTIVE", "-50"), _row("APERTURE", None),
              _row("REFRACTIVE", "20", "B"), _row("REFRACTIVE", None)]

    def test_the_same_sequence_is_matched_by_position_whatever_its_radii(self):
        other = [dict(r, radius_mm="7") if i == 0 else r for i, r in enumerate(self.LENSES)]
        for rows in (self.LENSES, other):
            self.assertEqual(ec.match(self.LENSES, rows), ([(i, i) for i in range(5)], [], [], []))

    def test_a_dropped_and_an_added_surface_are_named(self):
        short = self.LENSES[:2] + self.LENSES[3:]
        self.assertEqual(ec.match(self.LENSES, short), ([(0, 0), (1, 1), (3, 2), (4, 3)], [], [2], []))
        self.assertEqual(ec.match(short, self.LENSES), ([(0, 0), (1, 1), (2, 3), (3, 4)], [], [], [2]))

    def test_swapped_lenses_are_moved_not_missing(self):
        a, b = self.LENSES[:2], self.LENSES[3:]
        pairs, moved, missing, added = ec.match(a + b, b + a)
        self.assertEqual((missing, added), ([], []))
        self.assertEqual(sorted(pairs + moved), [(0, 2), (1, 3), (2, 0), (3, 1)])
        self.assertTrue(moved)


@unittest.skipUnless(HAS_ENGINE, "os_optics is not importable")
class ExportCompareTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TempDir())

    def compare(self, project, file, *args):
        out = self.temp / "out"
        code, reply, err = invoke(cli.main, ["export", "compare", str(project), str(file), "--out", str(out),
                                             "--overwrite", *map(str, args)])
        report = json.loads((out / "comparison.json").read_text(encoding="utf-8")) if code != 4 else None
        return code, reply, report, err

    def differences(self, report, status="DIFFERENT"):
        return {(f["where"], f["field"]): f for f in report["findings"] if f["status"] == status}

    def imported(self, source, name, catalog=None):
        target = self.temp / name
        import_prescription.convert(source, target, catalog=catalog)
        return target

    def flat_rim(self):
        """The flat-rim lens as a Project and as the text the Engine's .seq writer makes of it."""
        from os_optics.prescription import export_prescription

        source = self.temp / "rim.zmx"
        source.write_text(FLAT_RIM, encoding="utf-8")
        project = self.imported(source, "rim.json")
        text = export_prescription(json.loads(project.read_text(encoding="utf-8")), format="seq").text
        return project, text

    def file(self, text, name="edited.seq"):
        path = self.temp / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_a_flat_rim_survives_a_round_trip(self):
        project, text = self.flat_rim()
        code, reply, report, _ = self.compare(project, self.file(text))
        self.assertEqual((code, reply["status"]), (0, "MATCH"))
        self.assertEqual((report["counts"]["different"], report["counts"]["not_compared"]), (0, 0))
        self.assertEqual(report["reader"]["warnings"], [])

    def test_a_lost_flat_rim_is_another_solid(self):
        """Only the extent of the curve changes: every radius, thickness and outline is still the same."""
        project, text = self.flat_rim()
        code, reply, report, _ = self.compare(project, self.file(text.replace("CIR EDG 1\n", "CIR EDG 2\n")))
        self.assertEqual((code, reply["status"]), (1, "DIFFERENT"))
        found = self.differences(report)
        glass = "L1/S1 to L1/S2"
        self.assertEqual(set(found), {("L1/S1", "curved_diameter_mm"), (glass, "smallest_thickness_mm"),
                                      (glass, "edge_thickness_mm")})
        wall = found[glass, "smallest_thickness_mm"]
        self.assertAlmostEqual(float(wall["source"]), 0.16 - 0.1, places=9)
        self.assertAlmostEqual(wall["source_at"]["r_mm"], math.sqrt(2), places=6)
        self.assertAlmostEqual(float(wall["reopened"]), 0.16 - 0.05, places=9)  # curved on: 0.16 - 0.1 u + 0.05 u^2
        self.assertAlmostEqual(wall["reopened_at"]["r_mm"], 1, places=6)
        self.assertIn("| L1/S1 | curved_diameter_mm | 2 | 4 | 2 |", (self.temp / "out" / "comparison.md").read_text(
            encoding="utf-8"))

    def test_each_changed_quantity_is_named_and_a_small_one_is_within_the_tolerance(self):
        project, text = self.flat_rim()
        cases = {
            ("S -5 0.16", "S -5.1 0.16"): ("L1/S1", "radius_mm"),
            ("  A 0.05", "  A 0.051"): ("L1/S2", "aspheric_r4"),
            ("CIR 1\n", "CIR 0.9\n"): ("L1/S1", "clear_diameter_mm"),
            ("S -5 0.16", "S -5 0.17"): ("L1/S1 to L1/S2", "centre_thickness_mm"),
            ("S -2.5 5", "S -2.5 5.5"): (None, "image_distance_mm"),
            ("EPD 1", "EPD 0.8"): (None, "aperture_value"),
        }
        for (old, new), key in cases.items():
            with self.subTest(new):
                self.assertEqual(text.count(old), 1)
                code, _, report, _ = self.compare(project, self.file(text.replace(old, new)))
                self.assertEqual(code, 1)
                self.assertIn(key, self.differences(report))
        code, _, report, _ = self.compare(project, self.file(text.replace("S -5 0.16", "S -5 0.1600004")))
        self.assertEqual(code, 0)
        self.assertIn(("L1/S1 to L1/S2", "centre_thickness_mm"), self.differences(report, "WITHIN_TOLERANCE"))
        code, _, report, _ = self.compare(project, self.temp / "edited.seq", "--tolerance-mm", "0")
        self.assertEqual(code, 1)

    def test_field_weights_are_compared(self):
        """Two fields with merit weights: another weight differs, a file without weights is not compared (#430)."""
        text = FLAT_RIM.replace("FTYP 0 0 1 1 0 0 0\nXFLN 0\nYFLN 0\n", "FTYP 0 0 2 1 0 0 0\nXFLN 0 0\nYFLN 0 5\nFWGN 1 1\n")
        self.assertNotEqual(text, FLAT_RIM)
        project = self.imported(self.file(text, "weighted.zmx"), "weighted.json")
        code, reply, report, _ = self.compare(project, self.file(text, "same.zmx"))
        self.assertEqual((code, reply["status"]), (0, "MATCH"))
        self.assertNotIn("field_weight", report["not_stated"])
        code, reply, report, _ = self.compare(project, self.file(text.replace("FWGN 1 1", "FWGN 1 9"), "other.zmx"))
        self.assertEqual((code, reply["status"]), (1, "DIFFERENT"))
        self.assertEqual({k for k in self.differences(report)}, {("value 2", "field_weight")})
        code, reply, report, _ = self.compare(project, self.file(text.replace("FWGN 1 1\n", ""), "unweighted.zmx"))
        self.assertEqual(reply["status"], "INCOMPLETE")
        self.assertIn("field_weight", {f["field"] for f in report["findings"] if f["status"] == "NOT_COMPARED"})
        code, _, report, _ = self.compare(self.imported(self.file(FLAT_RIM, "plain.zmx"), "plain.json"),
                                          self.file(FLAT_RIM, "plain-again.zmx"))
        self.assertEqual(code, 0)
        self.assertIn("field_weight", report["not_stated"])

    def test_an_exported_zmx_matches_its_project(self):
        catalogs = {"5000548a": GLASSES, "US04384765-1": GLASSES}
        for name, catalog in catalogs.items():
            with self.subTest(name):
                project = self.imported(PRESCRIPTIONS / f"{name}.zmx", f"{name}.json", catalog)
                out = self.temp / f"{name}-zmx"
                code, _, err = invoke(cli.main, ["export", "zmx", str(project), "--catalog", str(catalog), "--out", str(out)])
                self.assertEqual((code, err), (0, ""))
                code, reply, report, _ = self.compare(project, out / "system.zmx", "--catalog", catalog)
                self.assertEqual((code, reply["status"], report["findings"]), (0, "MATCH", []))
                self.assertGreater(report["counts"]["compared"], 100)

    def test_the_configuration_that_was_exported_is_the_one_compared(self):
        project = self.imported(PRESCRIPTIONS / "zoom" / "US20130335830_Example01P.zmx", "zoom.json",
                                PRESCRIPTIONS / "zoom" / "catalog.json")
        args = ("--file-configuration", "config-2", "--catalog", PRESCRIPTIONS / "zoom" / "catalog.json")
        self.assertEqual(self.compare(project, project, "--configuration", "config-2", *args)[0], 0)
        code, _, report, _ = self.compare(project, project, "--configuration", "config-1", *args)
        self.assertEqual(code, 1)
        self.assertIn(("L1/S3 to L2/S1", "air_gap_mm"), self.differences(report))
        code, _, _, err = self.compare(project, project, *args)
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "CONFIGURATION_REQUIRED"))

    def test_another_glass_is_found_by_its_index(self):
        project, _ = self.flat_rim()
        code, _, report, _ = self.compare(project, self.file(FLAT_RIM.replace("1.5 60", "1.51 60"), "glass.zmx"))
        self.assertEqual(code, 1)
        (found,) = self.differences(report).values()
        self.assertEqual((found["where"], found["field"]), ("L1/S1", "refractive_index"))
        self.assertAlmostEqual(float(found["reopened"]) - float(found["source"]), 0.01, places=4)

    def test_a_flat_rim_survives_the_zmx_export(self):
        source = self.temp / "sk11.zmx"
        source.write_text(FLAT_RIM.replace("___BLANK 1 0 1.5 60", "N-SK11 0 0 1.56384 60.8"), encoding="utf-8")
        project, out = self.imported(source, "sk11.json", GLASSES), self.temp / "zmx"
        for glass, expected in (("name", (0, "MATCH")), ("model", (1, "DIFFERENT"))):
            code, _, err = invoke(cli.main, ["export", "zmx", str(project), "--catalog", str(GLASSES), "--glass", glass,
                                             "--out", str(out), "--overwrite"])
            self.assertEqual((code, err), (0, ""))
            code, reply, report, _ = self.compare(project, out / "system.zmx", "--catalog", GLASSES)
            self.assertEqual((code, reply["status"]), expected)
        # a model glass is read back as a constant index, without the dispersion of the glass
        self.assertEqual(set(self.differences(report)), {("L1/S1", "refractive_index")})
        self.assertEqual(sum(f["status"] == "DIFFERENT" for f in report["findings"]), 3)  # 546 nm, F and C

    def test_an_unknown_dispersion_is_stated(self):
        """1.5/30 for 1.5/60 at the d line alone: neither Project keeps the dispersion, so the report names both glasses."""
        text = FLAT_RIM.replace("0.546", "0.5875618")
        source = self.file(text, "crown.zmx")
        project = self.imported(source, "crown.json")
        _, _, report, _ = self.compare(project, self.file(text.replace("1.5 60", "1.5 30"), "flint.zmx"))
        self.assertEqual(report["findings"], [])
        self.assertIn("dispersion of L1/S1 (MODEL-1.5-60 and MODEL-1.5-30)", report["not_stated"])

    def test_lost_absorption_is_not_compared(self):
        project, text = self.flat_rim()
        document = json.loads(project.read_text(encoding="utf-8"))
        document["model_materials"][0]["absorption_coefficient_per_mm"] = "0.5"
        code, _, report, _ = self.compare(self.file(json.dumps(document), "absorbing.json"), self.file(text))
        self.assertEqual(code, 2)
        self.assertEqual(set(self.differences(report, "NOT_COMPARED")), {("L1/S1", "absorption_coefficient_per_mm")})

    def test_the_smallest_gap_is_compared_across_a_stop(self):
        project = self.imported(PRESCRIPTIONS / "US04384765-1.zmx", "source.json", GLASSES)
        document = json.loads(project.read_text(encoding="utf-8"))
        for component in document["components"]:
            if component["instance_id"] in ("L4", "L5", "L6"):
                component["nominal_pose"]["position_mm"][2] += 0.01
        code, _, report, _ = self.compare(project, self.file(json.dumps(document), "moved.json"))
        found = self.differences(report)
        self.assertIn(("STOP/stop to L4/S1", "air_gap_mm"), found)
        gap = found["L3/S3 to L4/S1", "smallest_air_gap_mm"]
        self.assertAlmostEqual(float(gap["source"]), 0.5, places=9)
        self.assertAlmostEqual(float(gap["reopened"]), 0.51, places=9)

    def test_crossing_surfaces_are_listed_although_both_sides_agree(self):
        project = self.imported(PRESCRIPTIONS / "5000548a.zmx", "source.json", GLASSES)
        document = json.loads(project.read_text(encoding="utf-8"))
        del document["system_aperture"]
        first = next(c for c in document["components"] if c["instance_id"] == "L1")
        first["nominal_pose"]["position_mm"][2] += 0.1  # the gap is 0.131 mm on the axis, 0.079 mm at the rim
        crossing = self.file(json.dumps(document), "crossing.json")
        code, reply, report, _ = self.compare(crossing, crossing)
        self.assertEqual((code, reply["status"], reply["surfaces_cross"]), (0, "MATCH", 2))
        self.assertEqual([(c["side"], c["where"]) for c in report["surfaces_cross"]],
                         [("source", "L1/S2 to L2/S1"), ("reopened", "L1/S2 to L2/S1")])
        self.assertAlmostEqual(float(report["surfaces_cross"][0]["smallest_mm"]), 0.07906969798655 - 0.1, places=9)
        self.assertIn("## Surfaces that cross", (self.temp / "out" / "comparison.md").read_text(encoding="utf-8"))

    def test_what_the_surface_table_leaves_out_is_listed(self):
        project, text = self.flat_rim()
        document = json.loads(project.read_text(encoding="utf-8"))
        document["observations"][0]["acceptance_half_angle_deg"] = 10
        code, reply, report, _ = self.compare(self.file(json.dumps(document), "detector.json"), self.file(text))
        self.assertEqual((code, reply["not_in_table"]), (0, ["IMAGE_DETAIL_NOT_EXPORTED"]))
        (entry,) = report["not_in_table"]
        self.assertEqual((entry["side"], entry["where"]), ("source", document["observations"][0]["observation_id"]))
        self.assertIn("acceptance_half_angle_deg", (self.temp / "out" / "comparison.md").read_text(encoding="utf-8"))

    def test_what_only_one_side_states_is_not_compared(self):
        project, _ = self.flat_rim()
        document = json.loads(project.read_text(encoding="utf-8"))
        del document["system_aperture"]
        code, reply, report, _ = self.compare(project, self.file(json.dumps(document), "edited.json"))
        self.assertEqual((code, reply["status"], report["counts"]["different"]), (2, "INCOMPLETE", 0))
        self.assertIn("only the source states it", self.differences(report, "NOT_COMPARED")[None, "aperture_kind"]["reason"])

    def test_one_lens_is_compared_without_the_system(self):
        project = self.imported(PRESCRIPTIONS / "5000548a.zmx", "source.json", GLASSES)
        document = json.loads(project.read_text(encoding="utf-8"))
        lens = next(c for c in document["components"] if c["instance_id"] == "L2")
        document["components"] = [c for c in document["components"] if c["instance_id"] == "L2" or c.get("source_model")]
        document.pop("system_aperture", None)
        document["optical_models"] = [m for m in document["optical_models"] if m["model_id"] == lens["optical_model_id"]]
        code, _, report, err = self.compare(project, self.file(json.dumps(document), "one.json"), "--lens", "L2")
        self.assertEqual((code, report["lens"], [s["source"] for s in report["surfaces"]]), (0, "L2", ["L2/S1", "L2/S2"]))
        code, _, _, err = self.compare(project, self.temp / "one.json", "--lens", "L9")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "ELEMENT_NOT_FOUND"))

    def test_a_mirror_system_is_refused_by_name(self):
        project = self.imported(PRESCRIPTIONS / "Keck_f13.zmx", "keck.json", GLASSES)
        code, reply, report, _ = self.compare(project, project)
        self.assertEqual((code, reply["status"], report["counts"]), (1, "REFUSED", None))
        self.assertIn(("source", "NON_COAXIAL_POSE", "M1"),
                      [(r["side"], r["code"], r["where"]) for r in report["refusals"]])

    def test_changed_mirror_opening_or_placement_cannot_match(self):
        project = self.imported(PRESCRIPTIONS / "Keck_f13.zmx", "keck.json", GLASSES)
        for change in ("opening", "shift"):
            with self.subTest(change):
                doc = json.loads(project.read_bytes())
                if change == "opening":
                    doc["optical_models"][0]["model"]["surfaces"][0]["holes"][0]["radius_mm"] = "1580"
                else:
                    primary = next(c for c in doc["components"] if c["instance_id"] == "M1")
                    primary["nominal_pose"]["position_mm"][0] += 1
                other = self.temp / f"{change}.json"
                other.write_text(json.dumps(doc), encoding="utf-8")
                code, reply, report, err = self.compare(project, other)
                self.assertEqual((code, reply["status"]), (1, "REFUSED"), err)
                self.assertIn("REFLECTION_UNSUPPORTED", [r["code"] for r in report["refusals"]])

    def test_a_run_directory_is_read_and_inputs_are_protected(self):
        project, text = self.flat_rim()
        run = self.temp / "run"
        run.mkdir()
        (run / "project.json").write_bytes(project.read_bytes())
        self.assertEqual(self.compare(run, self.file(text))[0], 0)
        code, _, err = invoke(cli.main, ["export", "compare", str(project), str(self.temp / "none.seq"), "--out",
                                         str(self.temp / "other")])
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "INPUT_NOT_FOUND"))
        code, _, _, err = self.compare(project, self.temp / "edited.seq", "--tolerance-mm", "-1")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "BAD_ARGUMENT"))


if __name__ == "__main__":
    unittest.main()
