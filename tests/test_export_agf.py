"""``os-optics-kit export agf``: the glasses a Project declares as an AGF glass catalog (``os_optics_kit.export_agf``),
checked against the Engine's AGF reader, against the AGF formulas evaluated here independently, and against a golden
file."""

from __future__ import annotations

import copy
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from os_optics_kit import cli, export_agf as ea
from tests.workflow_fixtures import TempDir, invoke, requires_engine

DATA = Path(__file__).resolve().parent / "data" / "manufacturing"
GOLDEN = DATA / "golden" / "glasses.agf"
IDENTITY = {"engine_version": "test", "engine_build_id": "test"}
#: Air wavelengths (nm) inside every test glass's band.
WAVES = ("460", "486.1327", "587.5618", "656.2725", "690")


def _export(project: Path, out: Path, *args) -> tuple[int, dict | None, str]:
    return invoke(cli.main, ["export", "agf", str(project), "--out", str(out), *map(str, args)])


def agf_index(formula: int, cd: list[float], air_nm: float) -> float:
    """The relative index an AGF record states at an air wavelength: the formulas as the format defines them."""

    lam = air_nm / 1000
    if formula == 1:  # Schott
        return math.sqrt(sum(a * lam ** e for a, e in zip(cd, (0, 2, -2, -4, -6, -8))))
    if formula == 2:  # Sellmeier 1
        return math.sqrt(1 + sum(k * lam ** 2 / (lam ** 2 - l) for k, l in zip(cd[::2], cd[1::2])))
    if formula == 3:  # Herzberger
        big_l = 1 / (lam ** 2 - 0.028)
        a, b, c, d, e, f = cd
        return a + b * big_l + c * big_l ** 2 + d * lam ** 2 + e * lam ** 4 + f * lam ** 6
    raise AssertionError(formula)


def records(text: str) -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, list[str]]] = {}
    for line in filter(None, text.split("\r\n")):
        key, *words = line.split()
        if key == "NM":
            current = out.setdefault(words[0], {"NM": words, "IT": []})
        elif key == "IT":
            current["IT"].append(words)
        elif key != "CC":
            current[key] = words
    return out


def project_with(*materials: dict) -> dict:
    document = json.loads((DATA / "5000548a.json").read_text(encoding="utf-8"))
    document["model_materials"] += list(materials)
    return document


def glass(material_id: str, display_name: str | None = None, **changes) -> dict:
    """The fixture's CaF2 (a catalog copy: air wavelengths, relative to air at 20 C) as another declared material."""

    base = json.loads((DATA / "5000548a.json").read_text(encoding="utf-8"))["model_materials"][1]
    material = {**copy.deepcopy(base), "material_id": material_id, "display_name": display_name or material_id}
    material.pop("copied_from")
    for key, value in changes.items():
        if value is None:
            material.pop(key, None)
        else:
            material[key] = value
    return material


THERMO = {"kind": "SCHOTT_DN_DT", "d0": "-0.0000206", "d1": "0.0000000023", "d2": "0", "e0": "0.00000042",
          "e1": "0.00000000035", "lambda_tk_um": "0.1", "reference_temperature_c": "20", "valid_temperature_c": ["-40", "80"],
          "basis": "test"}
LOSS = {"kind": "INTERNAL_TRANSMITTANCE", "wavelength_nm": ["460", "600", "690"], "internal_transmittance": ["0.98", "0.99",
        "0.995"], "thickness_mm": ["10", "10", "25"], "basis": "test"}
MIXED = (
    glass("TWO_TERM", "Two term", dispersion={"kind": "SELLMEIER", "b": ["1.03961212", "0.231792344"],
                                              "c_um2": ["0.00600069867", "0.0200179144"]}),
    glass("HERZ", dispersion={"kind": "HERZBERGER", "coefficients": ["1.5", "0.004", "0.0001", "-0.002", "0.00001", "0"]}),
    glass("ABSOLUTE", index_reference=None, valid_band_nm={"min_nm": "450", "max_nm": "700", "status": "SPECIFIED"}),
    glass("FOUR", dispersion={"kind": "SELLMEIER", "b": ["1", "0.2", "1", "0.1"], "c_um2": ["0.006", "0.02", "103", "200"]}),
    glass("CONSTANT", dispersion={"kind": "CONSTANT_INDEX", "refractive_index": "1.5"}),
    glass("WARM", valid_band_nm={"min_nm": "451", "max_nm": "699", "status": "SPECIFIED"},
          index_reference={"wavelength": "AIR", "index": "RELATIVE_TO_AIR", "source_band_nm": ["450", "700"],
                           "stated_by": "CATALOGUE_FORMAT",
                           "reference_air": {"temperature_c": "25", "pressure_pa": "101325"}}),
    glass("THERMO", "CAF2", thermo_optic=THERMO, bulk_loss=LOSS, scattering_coefficient_per_mm="0.001"),
    glass("NARROW", valid_band_nm={"min_nm": "500", "max_nm": "650", "status": "SPECIFIED"}),
)


@requires_engine
class ExportAgfTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TempDir())

    def write(self, name: str, document: dict) -> Path:
        path = self.temp / name
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def run_mixed(self) -> tuple[int, dict, dict, str]:
        code, reply, err = _export(self.write("mixed.json", project_with(*MIXED)), self.temp / "mixed")
        self.assertEqual(err, "")
        log = json.loads((self.temp / "mixed" / "loss-log.json").read_text(encoding="utf-8"))
        return code, reply, log, (self.temp / "mixed" / ea.AGF_NAME).read_bytes().decode("ascii")

    def test_golden_file(self):
        """The bytes of glasses.agf of the microscope objective: ASCII, CRLF, the same on every platform."""
        out = self.temp / "golden"
        with patch.object(ea.wc, "engine_identity", return_value=IDENTITY):
            code, reply, err = _export(DATA / "5000548a.json", out)
        self.assertEqual((code, err, reply["status"], reply["export_status"]), (0, "", "EXPORTED", "DEGRADED"))
        self.assertEqual((reply["degraded"], reply["glasses"]), (["AGF_ED_NOT_STATED"], {"written": 2, "declared": 2}))
        written = (out / ea.AGF_NAME).read_bytes()
        if os.environ.get("OS_OPTICS_KIT_UPDATE_GOLDEN") == "1":
            GOLDEN.write_bytes(written)
        self.assertEqual(written, GOLDEN.read_bytes())
        log = json.loads((out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual((log["export"], log["read_back"]["status"], log["files"]["agf"]["sha256"]),
                         ("agf", "EQUAL", ea.wc.sha256_bytes(written)))
        self.assertEqual([(m["material_id"], m["name"], m["formula"]) for m in log["materials"]],
                         [("HOYA_LAC7", "LAC7", 1), ("INFRARED_CAF2", "CAF2", 2)])

    def test_each_record_states_the_project_index_by_the_format_formulas(self):
        from os_optics.native_library.materials import dispersion_index
        from os_optics.project_document import parse_project_document

        code, reply, log, text = self.run_mixed()
        materials = {m.material_id: m for m in parse_project_document(project_with(*MIXED)).model_materials}
        found = records(text)
        self.assertEqual(sorted(found), sorted(["LAC7", "CAF2", "TWO_TERM", "HERZ", "THERMO", "NARROW"]))
        for row in log["materials"]:
            if not row["written"]:
                continue
            record = found[row["name"]]
            self.assertEqual(record["GC"], [row["material_id"]])
            cd = [float(v) for v in record["CD"]]
            for wave in WAVES:
                with self.subTest(glass=row["name"], wave=wave):
                    expected = float(dispersion_index(materials[row["material_id"]].dispersion, Decimal(wave)))
                    self.assertAlmostEqual(agf_index(int(record["NM"][1]), cd, float(wave)), expected, places=12)
            nd = agf_index(int(record["NM"][1]), cd, 587.5618)
            vd = (nd - 1) / (agf_index(int(record["NM"][1]), cd, 486.1327) - agf_index(int(record["NM"][1]), cd, 656.2725))
            self.assertAlmostEqual(float(record["NM"][3]), nd, places=9)
            self.assertAlmostEqual(float(record["NM"][4]), vd, places=6)
            self.assertEqual(record["NM"][2], f"{round((nd - 1) * 1000):03d}{round(vd * 10):03d}")

    def test_what_the_format_cannot_state_is_refused_or_said(self):
        code, reply, log, text = self.run_mixed()
        self.assertEqual((code, reply["status"], log["read_back"]["status"]), (1, "REFUSED", "EQUAL"))
        refused = {e["where"]: e["code"] for e in log["entries"] if e["status"] == "REFUSED"}
        self.assertEqual(refused, {"ABSOLUTE": "AGF_INDEX_CONVENTION", "FOUR": "AGF_LAW_UNREPRESENTABLE",
                                   "CONSTANT": "AGF_LAW_UNREPRESENTABLE", "WARM": "AGF_INDEX_CONVENTION"})
        degraded = {(e["where"], e["field"]): e["code"] for e in log["entries"] if e["status"] == "DEGRADED"}
        self.assertEqual(degraded, {("THERMO", "thermo_optic.valid_temperature_c"): "AGF_FIELD_NOT_WRITTEN",
                                    ("THERMO", "scattering_coefficient_per_mm"): "AGF_FIELD_NOT_WRITTEN",
                                    ("NARROW", "valid_band_nm"): "AGF_BAND_ROUNDED", (None, "ED"): "AGF_ED_NOT_STATED"})
        found = records(text)
        self.assertEqual(found["THERMO"]["TD"], ["-0.0000206", "0.0000000023", "0", "0.00000042", "0.00000000035", "0.1", "20"])
        self.assertEqual(found["THERMO"]["IT"], [["0.46", "0.98", "10"], ["0.6", "0.99", "10"], ["0.69", "0.995", "25"]])
        self.assertEqual(found["TWO_TERM"]["CD"][4:], ["0", "0"])
        self.assertEqual(found["NARROW"]["LD"], ["0.499863", "0.649823"])  # inside 500-650 nm (vacuum)
        self.assertEqual((found["CAF2"]["LD"], found["CAF2"]["ED"]), (["0.45", "0.7"], ["0", "0", "0", "0", "1"]))
        # the display name CAF2 is taken by the fixture's glass: the second one is named by its material id
        self.assertEqual({m["material_id"]: m["name"] for m in log["materials"] if m["written"]}["THERMO"], "THERMO")

    def test_a_dn_dt_at_another_reference_temperature_is_degraded(self):
        """AGF takes CD relative to air at TD's reference temperature: a dn/dT referred to 25 C on a law relative to air
        at 20 C states another index there, so the glass is DEGRADED, not EXACT; at 20 C nothing is said."""
        warm = glass("WARM_TD", thermo_optic={**THERMO, "reference_temperature_c": "25", "valid_temperature_c": None})
        cool = glass("COOL_TD", thermo_optic={**THERMO, "valid_temperature_c": None})
        code, reply, err = _export(self.write("td.json", project_with(warm, cool)), self.temp / "td")
        self.assertEqual((code, err, reply["status"], reply["export_status"]), (0, "", "EXPORTED", "DEGRADED"))
        self.assertIn("AGF_TD_REFERENCE_AIR", reply["degraded"])
        log = json.loads((self.temp / "td" / "loss-log.json").read_text(encoding="utf-8"))
        flagged = [e for e in log["entries"] if e["code"] == "AGF_TD_REFERENCE_AIR"]
        self.assertEqual([(e["status"], e["where"], e["field"]) for e in flagged],
                         [("DEGRADED", "WARM_TD", "thermo_optic.reference_temperature_c")])
        shift = float(flagged[0]["detail"].split("about ")[1].split()[0])
        self.assertTrue(4e-6 < shift < 9e-6, shift)  # n ~ 1.43, air's refractivity ~ 2.7e-4 x 5 / 298
        found = records((self.temp / "td" / ea.AGF_NAME).read_bytes().decode("ascii"))
        self.assertEqual((found["WARM_TD"]["TD"][-1], found["COOL_TD"]["TD"][-1]), ("25", "20"))

    def test_without_a_glass_to_write_only_the_loss_log_is_written(self):
        document = project_with()
        for material in document["model_materials"]:  # vacuum wavelengths and absolute indices: not the AGF convention
            material.pop("index_reference")
            material["valid_band_nm"] = {"min_nm": "450", "max_nm": "700", "status": "SPECIFIED"}
        code, reply, err = _export(self.write("vacuum.json", document), self.temp / "vacuum")
        self.assertEqual((code, err, reply["status"], reply["glasses"]["written"]), (1, "", "REFUSED", 0))
        self.assertEqual([p.name for p in (self.temp / "vacuum").iterdir()], ["loss-log.json"])

    def test_a_file_the_reader_reads_otherwise_is_not_kept(self):
        real = ea._codes()

        def other(sources, **options):
            catalog = real["read"](sources, **options)
            changed = catalog.material("INFRARED_CAF2").model_copy(update={"dispersion": catalog.material("HOYA_LAC7").dispersion})
            return type("Catalog", (), {"material": lambda self, mid: changed if mid == "INFRARED_CAF2" else catalog.material(mid)})()

        with patch.object(ea, "_codes", return_value={**real, "read": other}):
            code, reply, err = _export(DATA / "5000548a.json", self.temp / "other")
        self.assertEqual((code, err, reply["status"]), (1, "", "REFUSED"))
        self.assertEqual(reply["refused"]["shown"], [{"code": "AGF_READ_BACK_DIFFERENT", "where": "INFRARED_CAF2",
                                                      "field": "dispersion"}])
        self.assertFalse((self.temp / "other" / ea.AGF_NAME).exists())
        log = json.loads((self.temp / "other" / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual(log["read_back"]["status"], "DIFFERENT")

    def test_an_invalid_project_exits_4(self):
        code, reply, err = _export(self.write("bad.json", {"schema": "opensci.project"}), self.temp / "bad")
        self.assertEqual((code, reply), (4, None))
        self.assertEqual(json.loads(err)["error"]["code"], "PROJECT_INVALID")


if __name__ == "__main__":
    unittest.main()
