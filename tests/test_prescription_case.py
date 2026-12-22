"""Round-trip a small, synthetic five-line camera case through the public prescription adapter."""

from dataclasses import replace
from decimal import Decimal
import hashlib
import json
import math
import unittest
from unittest.mock import patch

from os_optics_kit import import_prescription as tool
from os_optics_kit.prescription_inputs import read_mapping
from tests.workflow_fixtures import TempDir, invoke, requires_engine


def camera():
    def surface(label, kind, z, c=0, material="AIR", radius=3):
        return {"id": label, "type": kind, "z": z, "c": c, "k": 0, "a": [], "sd": radius, "mat": material,
                "n": [1] * 5 if material == "AIR" else [1.53, 1.52, 1.51, 1.5, 1.49]}

    front = surface("front", "lens", 7, 0.05, "DEMO")
    front.update(k=-0.4, a=[1e-6, 0, 0, 0, 0, 0, 0, -1e-24], profile_end=3.1, edge=3.4)
    return {
        "units": "mm", "half_angle": 5, "image_z": 24.5,
        "focus": {"inf": 0, "100": 0.16, "1000": 0.018, "2000": 0.008, "5000": 0.003},
        "surfaces": [front, surface("rear", "lens", 9, -0.05), surface("iris", "stop", 12, radius=1),
                     surface("window", "cover", 20, material="DEMO"), surface("exit", "cover", 20.4)],
        "note": "Metadata stays outside the native Project.",
    }


class CaseTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(TempDir())
        self.path = self.root / "rx.json"
        self.out = self.root / "project.json"
        self.write(camera())

    def write(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def call(self, key="inf", *extra):
        return invoke(tool.main, [str(self.path), "--out", str(self.out), "--rx-focus", key, "--overwrite", *extra])

    def refusal(self, expected, *args):
        self.out.write_bytes(b"earlier project")
        code, reply, err = self.call(*args)
        self.assertEqual((code, reply), (4, None), err)
        self.assertEqual(self.out.read_bytes(), b"earlier project")
        error = json.loads(err)["error"]
        self.assertEqual(error["code"], expected, error)
        return error

    def require_adapter(self):
        from os_optics.prescription import project

        if not hasattr(project, "project_from_prescription"):
            self.skipTest("needs project_from_prescription")

    def test_json_inputs_reject_ambiguous_mapping_or_numbers(self):
        for raw in (b'{"a":1,"a":2}', b'{"x":{"inf":0,"inf":1}}', b'{"n":NaN}', b'[]'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                read_mapping(raw)
        self.assertEqual(read_mapping(b'{"c":0.01234567890123456789}')["c"], Decimal("0.01234567890123456789"))

    def test_explicit_only_and_no_external_material_override(self):
        self.assertEqual(tool.sources(self.root), [])
        self.refusal("OPTIONS_INVALID", "inf", "--unknown-glass", "refuse")
        self.refusal("OPTIONS_INVALID", "inf", "--catalog", str(self.path))
        code, _, err = invoke(tool.main, [str(self.root), "--rx-focus", "100"])
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "OPTIONS_INVALID"))

    @requires_engine
    def test_all_states_check_original_quantities_and_probe_conventions(self):
        from os_optics import prescription
        from os_optics.local import load_project, trace_system_pupil
        from os_optics.prescription import project

        if not hasattr(project, "project_from_prescription"):
            self.refusal("ENGINE_UNSUPPORTED")
            return
        hashes = set()
        for key, shift in camera()["focus"].items():
            code, reply, err = self.call(key)
            self.assertEqual(code, 0, err)
            native = load_project(self.out)
            audit = reply["audit"]
            self.assertEqual(audit["project_hash"], native.content_hash())
            reader = audit["reader"]
            self.assertEqual(reader["source_sha256"], hashlib.sha256(self.path.read_bytes()).hexdigest())
            self.assertTrue(any(row["code"] == "MECHANICAL_RIM_NOT_MODELLED" for row in reader["warnings"]))
            self.assertEqual(reader["case"]["selected_focus"], key)
            self.assertEqual(reader["case"]["other_source_fields"], ["note"])
            self.assertEqual(reader["case"]["readback"]["surfaces_checked"], 5)
            self.assertEqual(reader["case"]["cover"], ["window", "exit"])
            self.assertEqual(reader["case"]["focus_offsets_mm"][key], str(shift))
            table, _ = prescription.extract_surface_table(native)
            self.assertEqual(table.stop_index, 2)
            self.assertEqual(table.surfaces[0].aspheric_mm[-1], Decimal("-1e-24"))
            self.assertEqual(table.surfaces[0].profile_radius_mm, Decimal("3.1"))
            self.assertEqual(table.surfaces[0].clear_semi_diameter_mm, Decimal(3))
            self.assertEqual(table.materials[0].material_id, "DEMO")
            for face, expected in zip(table.surfaces, (2, 3, 8 + shift, 0.4, 4.1), strict=True):
                self.assertAlmostEqual(float(face.thickness_mm), expected)
            self.assertEqual(table.origin_z_mm, 0)
            self.assertEqual(table.object_distance_mm, None if key == "inf" else Decimal(key))
            expected_field = 5 if key == "inf" else -int(key) * math.tan(math.radians(5))
            self.assertAlmostEqual(float(table.fields[1][1]), expected_field)
            traced = trace_system_pupil(native, source_id="SRC1", wavelength_nm=546,
                                        pupil_coordinates=((0, 0), (0, 0.5), (0, -0.5)))
            axis, up, down = (ray["observations"][0]["v_mm"] for ray in traced["rays"])
            self.assertAlmostEqual(axis, 0)
            self.assertNotAlmostEqual(up, 0)
            self.assertAlmostEqual(up, -down)
            if hasattr(prescription, "prescription_identity"):
                hash_value = audit["identities"][0]["prescription_hash"]
                self.assertTrue(hash_value)
                self.assertNotEqual(hash_value, native.content_hash())
                hashes.add(hash_value)
        if hasattr(prescription, "prescription_identity"):
            self.assertEqual(len(hashes), 5)

    @requires_engine
    def test_plate_radius_and_independent_profile_without_a_stated_outer_rim(self):
        self.require_adapter()
        data = camera()
        del data["surfaces"][0]["edge"]
        data["surfaces"][2]["edge"] = 1.4
        self.write(data)
        code, reply, err = self.call("inf", "--require-full-rims")
        self.assertEqual(code, 0, err)
        lens, stop, _ = reply["audit"]["reader"]["members"]
        self.assertEqual(stop["edge_radius_mm"], "1.4")
        self.assertIsNone(lens["profiled_edges"][0]["mechanical_semi_diameter_mm"])

    @requires_engine
    def test_strict_rim_refusal_identifies_the_source_face(self):
        self.require_adapter()
        error = self.refusal("PRESCRIPTION_IMPORT_INVALID", "inf", "--require-full-rims")
        self.assertIn("front", [p["location"]["surface"] for p in error["problems"]])

    @requires_engine
    def test_invalid_units_focus_surface_and_material_do_not_publish(self):
        self.require_adapter()
        self.refusal("CASE_INVALID", "150")
        for change in (lambda d: d.update(units="cm"), lambda d: d["focus"].update(inf=0.1),
                       lambda d: d.update(pressure_pa=False), lambda d: d["surfaces"][0].update(c="0.1"),
                       lambda d: d.update(pressure_pa=101325), lambda d: d["surfaces"][0].update(tilt_deg=1),
                       lambda d: d["focus"].update({"100.0": 0.1}), lambda d: d["surfaces"][0].update(sd=False),
                       lambda d: d["surfaces"][2].update(id="front"), lambda d: d["surfaces"][2].update(type="lens"),
                       lambda d: d["surfaces"][0].update(edge=2), lambda d: d["surfaces"][3].update(n=[1.7] * 5),
                       lambda d: d["surfaces"][0].update(n=[1.5]), lambda d: d["surfaces"][4].update(c=0.01),
                       lambda d: d["surfaces"][1].update(z=6), lambda d: d["surfaces"][2].update(n=[1.2] * 5)):
            data = camera()
            change(data)
            self.write(data)
            self.refusal("CASE_INVALID")

    @requires_engine
    def test_readback_catches_a_lost_tiny_term_before_overwrite(self):
        self.require_adapter()
        from os_optics import prescription

        extract = prescription.extract_surface_table

        def without_a18(payload):
            table, entries = extract(payload)
            front, *rest = table.surfaces
            front = replace(front, aspheric_mm=front.aspheric_mm[:-1])
            return replace(table, surfaces=(front, *rest)), entries

        with patch.object(prescription, "extract_surface_table", side_effect=without_a18):
            error = self.refusal("READBACK_DIFFERS")
        self.assertEqual(error["differences"][0]["field"], "front.A4+")
