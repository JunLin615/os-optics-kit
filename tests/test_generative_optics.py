"""Index mapping and physical stop conventions for generative_optical_design."""

from decimal import Decimal
import math
from types import SimpleNamespace
import unittest

from os_optics_kit._generative_optics import WEIGHTS, materials, physical_stop
from tests.workflow_fixtures import requires_engine


class GenerativeOpticsTests(unittest.TestCase):
    @requires_engine
    def test_inline_samples_keep_source_names_and_order_by_wavelength(self):
        row = {"glass": "Demo crown", "nd": Decimal("1.51"), "nC": Decimal("1.5"), "nF": Decimal("1.5234567890123457")}
        other = dict(row, glass="GLASS-1", nd=Decimal("1.512"))
        glasses, mapping = materials((row, other, row))
        self.assertEqual([m.display_name for m in glasses], ["Demo crown", "GLASS-1"])
        self.assertEqual([m.name for m in glasses], ["GLASS-2", "GLASS-1"])
        self.assertEqual(mapping[0], {"id": "GLASS-2", "glass": "Demo crown", "nd": "1.51",
                                      "nC": "1.5", "nF": "1.5234567890123457"})
        self.assertEqual(mapping[0], mapping[2])
        law = glasses[0].dispersion
        self.assertEqual(law.wavelength_nm, tuple(map(Decimal, ("486.1327", "587.5618", "656.2725"))))
        self.assertEqual(law.refractive_index, tuple(map(Decimal, ("1.5234567890123457", "1.51", "1.5"))))
        self.assertEqual(WEIGHTS, (1, 2, 1))

    @requires_engine
    def test_reject_conflicting_or_reserved_glass_names(self):
        row = {"glass": "CROWN", "nd": Decimal("1.51"), "nF": Decimal("1.52"), "nC": Decimal("1.5")}
        with self.assertRaisesRegex(ValueError, "conflicting.*CROWN"):
            materials((row, dict(row, nC=Decimal("1.501"))))
        for name in ("AIR", "VACUUM"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "reserved"):
                materials((dict(row, glass=name),))

    def test_physical_stop_uses_front_group_and_applies_scale_once(self):
        geometry = SimpleNamespace(scale=0.5, efl_mm=40.0, source={"f_number": Decimal(2)}, stop_height_ratio=-0.75,
                                   surfaces=[SimpleNamespace(thickness_mm=t) for t in (5, 4, 2)], stop_index=2)
        radius, report = physical_stop(geometry, None)
        self.assertEqual(radius, Decimal("7.5"))
        self.assertEqual(report, {"method": "paraxial_estimate", "z_mm": 9, "radius_mm": 7.5,
                                  "source_radius_mm": 15, "entrance_radius_mm": 10, "stop_height_ratio": -0.75})
        geometry.stop_height_ratio = 0
        with self.assertRaisesRegex(ValueError, "--stop-radius-mm"):
            physical_stop(geometry, None)
        radius, report = physical_stop(geometry, 12)
        self.assertEqual(radius, 6)
        self.assertEqual(report, {"method": "override", "z_mm": 9, "radius_mm": 6, "source_radius_mm": 12})
        for invalid in (0, -1, math.inf, math.nan, True):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "finite positive"):
                physical_stop(geometry, invalid)
