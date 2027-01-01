"""Lambertian source calibration is explicit, separate from any receiver integral or ray trace."""

import json
import math
import unittest

from os_optics_kit import cli
from os_optics_kit.observation import lambertian_source
from os_optics_kit.observation.views import view_metrics
from tests.workflow_fixtures import TempDir, invoke


class RadiometryTests(unittest.TestCase):
    def test_lambertian_rectangle_roundtrip_at_unit_transfer(self):
        specification = {
            "size_mm": [10, 4], "luminance_cd_m2": 1200,
            "spectrum": [{"wavelength_nm": 530, "relative_power": 3, "efficacy_lm_W": 580},
                         {"wavelength_nm": 670, "relative_power": 1, "efficacy_lm_W": 20}],
            "calibration": "example",
        }
        calibration = lambertian_source(**specification)
        self.assertAlmostEqual(calibration["weighted_efficacy_lm_W"], 440)
        self.assertAlmostEqual(calibration["luminous_flux_lm"], math.pi * 40e-6 * 1200)
        self.assertEqual(calibration["source"]["angular_law"], "LAMBERTIAN")
        lines = calibration["source"]["spectral_lines"]
        self.assertAlmostEqual(lines[0]["power_w"] / lines[1]["power_w"], 3)
        rows = [{"power_W": line["power_w"], "wavelength_nm": line["wavelength_nm"],
                 "u_mm": 0, "v_mm": 0, "direction_u": 0, "direction_v": 0, "direction_n": 1} for line in lines]
        result = view_metrics(rows, {"views": [{"kind": "cone", "axis": [0, 0, 1], "half_angle_deg": 90,
                                                "coordinates": "local"}], "region_mm": [-5, -2, 5, 2],
                                     "photometry": calibration["photometry"]})
        self.assertAlmostEqual(result["views"][0]["photometry"]["luminance_cd_m2"], 1200)
        with TempDir() as tmp:
            path = tmp / "emitter.json"
            path.write_text(json.dumps(specification), encoding="utf-8")
            code, data, err = invoke(cli.main, ["observe", "source", str(path)])
            self.assertEqual((code, data, err), (0, calibration, ""))

    def test_single_line_has_no_redundant_line_list(self):
        c = lambertian_source([1, 2], 50, [{"wavelength_nm": 545, "relative_power": 1, "efficacy_lm_W": 650}])
        self.assertEqual(c["source"]["wavelength_nm"], 545)
        self.assertEqual(c["photometry"]["calibration"], "assumed")
        self.assertNotIn("spectral_lines", c["source"])

    def test_unsupported_conversions_do_not_guess_a_spectrum(self):
        line = {"wavelength_nm": 500, "relative_power": 1, "efficacy_lm_W": 100}
        for items in ([], [line, line], [{"wavelength_nm": 500}], [dict(line, efficacy_lm_W=0)],
                      [dict(line, relative_power=-1)], [dict(line, wavelength_nm=False)]):
            with self.assertRaises(ValueError):
                lambertian_source([1, 2], 50, items)
