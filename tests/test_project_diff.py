"""The structural diff shared by the edit change record and compare (#136): lists are opened, list elements are
matched by their *_id or by index, and pointers keep the index that set_optical_model_value takes."""

import copy
import json
import unittest

from tests.workflow_fixtures import ROOT, requires_engine

from os_optics_kit import compare_runs as cr
from os_optics_kit import project_diff as pd

ASPHERIC = ROOT / "cases" / "aspheric-lens" / "project.json"


def surface(surface_id, radius, vertex_z, asphere=None):
    item = {"surface_id": surface_id, "radius_mm": radius, "vertex_z_mm": vertex_z, "clear_radius_mm": "10",
            "status": "SPECIFIED", "traced": "TRANSMITTED"}
    if asphere is not None:
        item.update({"conic": "-1", "aspheric_coefficients": list(asphere)})
    return item


def model_entry(surfaces):
    return {"model_id": "L", "display_name": "lens", "model": {"model_kind": "SURFACE_SEQUENCE", "media": ["N-BK7"],
                                                               "surfaces": surfaces}}


def prescription(count=16):
    """One model holding ``count`` surfaces, each with four asphere coefficients (a lens-library prescription)."""
    return model_entry([surface(f"S{i + 1}", f"{50 + i}.123456789", f"{4 * i}.5",
                                [f"1.2345678e-0{5 + k}" for k in range(4)]) for i in range(count)])


def project_with(model):
    return {"schema": "opensci.project", "project_schema_version": "2.0", "components": [], "observations": [],
            "targets": [], "optical_models": [model]}


class DiffTests(unittest.TestCase):
    def test_one_member_of_an_id_matched_element(self):
        before = model_entry([surface("S1", "31.4", "0"), surface("S2", "47.8", "10.4")])
        after = copy.deepcopy(before)
        after["model"]["surfaces"][1]["radius_mm"] = "123.0"
        self.assertEqual(pd.diff(before, after), [{"path": "model.surfaces[S2].radius_mm",
                                                   "pointer": "/model/surfaces/1/radius_mm",
                                                   "before": "47.8", "after": "123.0"}])

    def test_one_asphere_coefficient_by_index(self):
        before = prescription(3)
        after = copy.deepcopy(before)
        after["model"]["surfaces"][2]["aspheric_coefficients"][1] = "2e-06"
        self.assertEqual(pd.diff(before, after), [{"path": "model.surfaces[S3].aspheric_coefficients[1]",
                                                   "pointer": "/model/surfaces/2/aspheric_coefficients/1",
                                                   "before": "1.2345678e-06", "after": "2e-06"}])

    def test_inserted_and_removed_surfaces_are_one_entry_each(self):
        before = prescription(3)
        after = copy.deepcopy(before)
        inserted = surface("S1b", "80", "2")
        after["model"]["surfaces"].insert(1, inserted)
        self.assertEqual(pd.diff(before, after), [{"path": "model.surfaces[S1b]", "pointer": "/model/surfaces/1",
                                                   "before": None, "after": inserted, "change": "added"}])
        removed = pd.diff(after, before)
        self.assertEqual([(f["pointer"], f["change"], f["after"]) for f in removed],
                         [("/model/surfaces/1", "removed", None)])

    def test_pointer_follows_the_index_after_an_insertion(self):
        before = prescription(3)
        after = copy.deepcopy(before)
        after["model"]["surfaces"].insert(0, surface("S0", "80", "-2"))
        after["model"]["surfaces"][3]["radius_mm"] = "99"
        fields = pd.diff(before, after)
        self.assertEqual([(f["path"], f["pointer"], f.get("change")) for f in fields],
                         [("model.surfaces[S0]", "/model/surfaces/0", "added"),
                          ("model.surfaces[S3].radius_mm", "/model/surfaces/3/radius_mm", None)])

    def test_reordered_elements_are_moved(self):
        before = model_entry([surface("S1", "1", "0"), surface("S2", "2", "1"), surface("S3", "3", "2")])
        after = copy.deepcopy(before)
        after["model"]["surfaces"].reverse()
        moved = {(f["path"], f["before"], f["after"]) for f in pd.diff(before, after) if f.get("change") == "moved"}
        self.assertEqual(moved, {("model.surfaces[S1]", 0, 2), ("model.surfaces[S3]", 2, 0)})

    def test_number_lists_by_index_and_length_changes(self):
        before = {"nominal_pose": {"position_mm": [0.0, 0.0, 100.0]}, "retained_dofs": []}
        after = {"nominal_pose": {"position_mm": [0.0, 0.0, 105.0, 1.0]},
                 "retained_dofs": [{"axis": "Tz", "control": "MANUAL"}]}
        self.assertEqual(pd.diff(before, after), [
            {"path": "nominal_pose.position_mm[2]", "pointer": "/nominal_pose/position_mm/2", "before": 100.0,
             "after": 105.0},
            {"path": "nominal_pose.position_mm[3]", "pointer": "/nominal_pose/position_mm/3", "before": None,
             "after": 1.0, "change": "added"},
            {"path": "retained_dofs[0]", "pointer": "/retained_dofs/0", "before": None,
             "after": {"axis": "Tz", "control": "MANUAL"}, "change": "added"}])

    def test_members_keep_their_dict_paths_and_integers_equal_floats(self):
        before = {"source_model": {"wavelength_nm": 780, "power_w": 0.001}}
        after = {"source_model": {"wavelength_nm": 780.0, "power_w": 0.002, "m2": 1.1}}
        self.assertEqual([(f["path"], f["before"], f["after"]) for f in pd.diff(before, after)],
                         [("source_model.m2", None, 1.1), ("source_model.power_w", 0.001, 0.002)])

    def test_rfc6901_escaping_and_id_key_choice(self):
        fields = pd.diff({"a/b~c": 1}, {"a/b~c": 2})
        self.assertEqual(fields[0]["pointer"], "/a~1b~0c")
        members = [{"member_id": "L1", "model_id": "X-L1"}, {"member_id": "L2", "model_id": "X-L2"}]
        self.assertEqual(pd.id_key("members", members), "member_id")
        self.assertIsNone(pd.id_key("surfaces", [{"surface_id": "S1"}, {"surface_id": "S1"}]))  # not unique

    def test_flatten_labels_are_the_diff_labels(self):
        before = prescription(2)
        after = copy.deepcopy(before)
        after["model"]["surfaces"][1]["conic"] = "-0.5"
        labels = pd.flatten(after, "", {})
        changed = pd.diff(before, after)[0]["path"]
        self.assertIn(f".{changed}", labels)
        self.assertEqual(labels[f".{changed}"], "-0.5")


class CompareInputTests(unittest.TestCase):
    def entries(self, *projects):
        out = []
        for index, project in enumerate(projects):
            elements, orders = {}, {}
            out.append({"label": f"r{index}", "run_dir": f"r{index}",
                        "inputs": cr.project_inputs(project, elements, orders), "elements": elements,
                        "orders": orders})
        return out

    def test_a_surface_change_is_one_scalar_input(self):
        base = project_with(prescription())
        edited = copy.deepcopy(base)
        edited["optical_models"][0]["model"]["surfaces"][6]["radius_mm"] = "70"
        differences = cr.input_differences(self.entries(base, edited))
        self.assertEqual(differences, [{"input": "model:L.model.surfaces[S7].radius_mm", "unit": "mm",
                                        "values": {"r0": "56.123456789", "r1": "70"}}])

    def test_an_inserted_surface_is_one_input(self):
        base = project_with(prescription(3))
        edited = copy.deepcopy(base)
        edited["optical_models"][0]["model"]["surfaces"].insert(1, surface("S1b", "80", "2"))
        differences = cr.input_differences(self.entries(base, edited))
        self.assertEqual([(d["input"], d["values"]["r0"]) for d in differences],
                         [("model:L.model.surfaces[S1b]", "<missing>")])
        self.assertEqual(differences[0]["values"]["r1"]["radius_mm"], "80")

    def test_reordered_surfaces_are_one_input(self):
        """A reorder leaves every element's label unchanged: compare names the list, not a corrupted run."""
        base = project_with(prescription(3))
        edited = copy.deepcopy(base)
        surfaces = edited["optical_models"][0]["model"]["surfaces"]
        surfaces[0], surfaces[1] = surfaces[1], surfaces[0]
        differences = cr.input_differences(self.entries(base, edited))
        self.assertEqual(differences, [{"input": "model:L.model.surfaces", "unit": None,
                                        "values": {"r0": ["S1", "S2", "S3"], "r1": ["S2", "S1", "S3"]}}])
        edited["optical_models"][0]["model"]["surfaces"].insert(1, surface("S1b", "80", "2"))
        self.assertEqual([d["input"] for d in cr.input_differences(self.entries(base, edited))],
                         ["model:L.model.surfaces[S1b]", "model:L.model.surfaces"])
        self.assertEqual(cr.input_differences(self.entries(base, copy.deepcopy(base))), [])

    def test_only_long_leaf_arrays_are_hashed(self):
        table = [[float(i), 1.5 + i * 1e-4] for i in range(40)]  # tabulated data: one hashed value
        project = project_with(prescription(16))
        project["model_materials"] = [{"material_id": "M", "dispersion": {"kind": "TABLE", "rows": table}}]
        inputs = cr.project_inputs(project)
        self.assertEqual(set(inputs["material:M.dispersion.rows"]), {"sha256", "length"})
        self.assertEqual(inputs["model:L.model.surfaces[S16].aspheric_coefficients[3]"], "1.2345678e-08")
        self.assertFalse(any(isinstance(v, dict) and "sha256" in v for k, v in inputs.items() if ".surfaces" in k))
        self.assertEqual(inputs["model:L.model.media[0]"], "N-BK7")


@requires_engine
class EditRecordTests(unittest.TestCase):
    """The reproduction of #136 on the aspheric-lens case, through apply_edits and compare."""

    @classmethod
    def setUpClass(cls):
        from os_optics_kit import edit_project as ep

        cls.ep = ep
        cls.doc = json.loads(ASPHERIC.read_text(encoding="utf-8"))

    def edit(self, document, ops):
        return self.ep.apply_edits(copy.deepcopy(document), ops, validate=False)

    def test_one_radius_is_one_field_in_the_record_and_in_compare(self):
        op = {"op": "set_optical_model_value", "model_id": "AS-L1", "path": "/surfaces/1/radius_mm", "value": 123.0}
        result = self.edit(self.doc, [op])
        record = result["record"]
        self.assertEqual(record["schema_version"], 2)
        self.assertEqual(record["changes"][0]["affected"], [{"kind": "optical_model", "id": "AS-L1", "fields": [
            {"path": "model.surfaces[S2].radius_mm", "pointer": "/model/surfaces/1/radius_mm",
             "before": "47.7668697037", "after": "123.0"}]}])
        a, b = cr.project_inputs(self.doc), cr.project_inputs(result["project"])
        self.assertEqual({k: (a.get(k), b.get(k)) for k in set(a) | set(b) if a.get(k) != b.get(k)},
                         {"model:AS-L1.model.surfaces[S2].radius_mm": ("47.7668697037", "123.0")})

    def test_one_asphere_coefficient(self):
        op = {"op": "set_optical_model_value", "model_id": "AS-L5", "path": "/surfaces/1/aspheric_coefficients/0",
              "value": 4e-6}
        fields = self.edit(self.doc, [op])["record"]["changes"][0]["affected"][0]["fields"]
        self.assertEqual([(f["pointer"], f["before"], f["after"]) for f in fields],
                         [("/model/surfaces/1/aspheric_coefficients/0", "0.00000431999214696", "4e-06")])

    def test_sensitivity_reads_model_members_from_the_record(self):
        from os_optics_kit.sensitivity_analysis import base_nominal

        ops = [{"op": "set_optical_model_value", "model_id": "AS-L1", "path": "/surfaces/0/radius_mm",
                "value": "$value"}]
        self.assertEqual(base_nominal(self.doc, {"name": "r", "unit": "mm", "ops": ops}), 31.3825470238)
        self.assertEqual(base_nominal(self.doc, {"name": "r", "unit": "um", "ops": ops}), 31382.5470238)
        coefficient = [{"op": "set_optical_model_value", "model_id": "AS-L1", "value": "$value",
                        "path": "/surfaces/0/aspheric_coefficients/0"}]
        self.assertEqual(base_nominal(self.doc, {"name": "a", "unit": None, "ops": coefficient}), 2.06374318835e-6)
        one = copy.deepcopy(self.doc)
        one["optical_models"][2]["model"]["surfaces"][0]["radius_mm"] = "1"  # equal to the first probe value
        self.assertEqual(base_nominal(one, {"name": "r", "unit": "mm", "ops": ops}), 1.0)

    def test_a_single_number_on_a_16_surface_prescription_stays_under_1_kb(self):
        document = project_with(prescription(16))
        op = {"op": "set_optical_model_value", "model_id": "L", "path": "/surfaces/9/radius_mm", "value": 61.5}
        record = self.edit(document, [op])["record"]
        self.assertEqual(len(record["changes"][0]["affected"][0]["fields"]), 1)
        self.assertLess(len(json.dumps(record["changes"])), 400)
        self.assertLess(len(json.dumps(record)), 1024)


if __name__ == "__main__":
    unittest.main()
