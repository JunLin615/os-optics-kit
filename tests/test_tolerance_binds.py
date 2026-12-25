"""``binds`` of tolerance and sensitivity parameters: validation, the study specs that carry it, and the inference
rules of ``tolerance_binds.infer`` on a small Project (no Engine)."""

import copy
import math
import unittest

from os_optics_kit import sensitivity_analysis as sa, tolerance_binds as tb, tolerance_study as ts
from os_optics_kit import workflow_common as wc

#: quaternion [w, x, y, z] that turns local +Z onto design +X (local X -> design Y, local Y -> design Z)
TURNED = [0.5, 0.5, 0.5, 0.5]
PROJECT = {
    "components": [
        {"instance_id": "SRC", "optical_role": "source", "nominal_pose": {"position_mm": [-50.0, 0.0, 0.0],
                                                                         "quaternion_wxyz": TURNED}},
        {"instance_id": "L1", "optical_role": "lens", "optical_model_id": "doublet",
         "nominal_pose": {"position_mm": [0.0, 0.0, 0.0], "quaternion_wxyz": TURNED}},
        {"instance_id": "L2", "optical_role": "lens", "optical_model_id": "shared",
         "nominal_pose": {"position_mm": [80.0, 0.0, 0.0], "quaternion_wxyz": TURNED}},
        {"instance_id": "L3", "optical_role": "lens", "optical_model_id": "shared",
         "nominal_pose": {"position_mm": [120.0, 0.0, 0.0], "quaternion_wxyz": TURNED}},
    ],
    "observations": [{"observation_id": "image", "pose": {"position_mm": [200.0, 0.0, 0.0], "quaternion_wxyz": TURNED}},
                     {"observation_id": "on_L1", "device_instance_id": "L1", "pose": {"position_mm": [0, 0, 1]}}],
    "optical_models": [
        {"model_id": "doublet", "model": {"model_kind": "SURFACE_SEQUENCE", "surfaces": [
            {"surface_id": "F", "radius_mm": "40"}, {"surface_id": "C", "radius_mm": "-30"}, {"radius_mm": "-90"}]}},
        {"model_id": "shared", "model": {"model_kind": "IDEAL_THIN_LENS", "focal_length_mm": "100"}},
    ],
}


def move(ids, *, translation=None, rotation=None, frame=None, pivot=None):
    op = {"op": "transform", "selector": {"ids": ids}}
    if translation is not None:
        op["translation_mm"] = translation
    if rotation is not None:
        op["rotation"] = rotation
    if frame is not None:
        op["frame"] = frame
    if pivot is not None:
        op["pivot"] = pivot
    return op


def model_value(model_id, path):
    return {"op": "set_optical_model_value", "model_id": model_id, "path": path, "value": "$value"}


class ValidationTests(unittest.TestCase):
    def test_a_valid_binding_is_normalized_with_an_optional_surface(self):
        self.assertEqual(tb.validate({"element": "L1", "field": "axial"}, "p"),
                         {"element": "L1", "surface": None, "field": "axial"})
        self.assertEqual(tb.validate({"element": "L1", "surface": "S2", "field": "R"}, "p"),
                         {"element": "L1", "surface": "S2", "field": "R"})
        self.assertIsNone(tb.validate(None, "p"))

    def test_invalid_bindings_are_refused_with_the_callers_code(self):
        for raw in ("L1", {"element": "L1"}, {"element": "", "field": "R"}, {"element": "L1", "field": 3},
                    {"element": "L1", "field": "R", "surface": ""}, {"element": "L1", "field": "R", "side": "a"}):
            with self.subTest(raw=raw), self.assertRaises(wc.WorkflowError) as caught:
                tb.validate(raw, "p", code="BINDS_INVALID")
            self.assertEqual(caught.exception.code, "BINDS_INVALID")

    def test_a_binding_is_checked_against_the_project(self):
        tb.check_against({"element": "L1", "surface": "C", "field": "R"}, "p", PROJECT)
        tb.check_against({"element": "image", "surface": None, "field": "axial"}, "p", PROJECT)
        for binds in ({"element": "L9", "surface": None, "field": "axial"},
                      {"element": "L1", "surface": "S9", "field": "R"}):
            with self.subTest(binds=binds), self.assertRaises(wc.WorkflowError) as caught:
                tb.check_against(binds, "p", PROJECT)
            self.assertEqual(caught.exception.code, "BINDS_INVALID")


def compound_project(*, second="glass-2"):
    """A unit ``OBJ`` of two lenses ``M1`` (``glass-1``) and ``M2`` (``second``) beside the elements of ``PROJECT``."""
    def lens(model_id):
        return {"model_id": model_id, "model": {"model_kind": "SURFACE_SEQUENCE", "surfaces": [
            {"surface_id": "F", "radius_mm": "40"}, {"surface_id": "B", "radius_mm": "-30"}]}}

    project = copy.deepcopy(PROJECT)
    project["components"].append({"instance_id": "OBJ", "optical_role": "lens", "optical_model_id": "unit"})
    project["optical_models"] += [{"model_id": "unit", "model": {"model_kind": "COMPOUND", "members": [
        {"member_id": "M1", "model_id": "glass-1"}, {"member_id": "M2", "model_id": second}]}}, lens("glass-1"),
        lens("glass-2")]
    return project


class MemberTests(unittest.TestCase):
    """The surfaces of a lens record: its one component is a compound unit whose members hold them."""

    PARAMETER = {"name": "R", "ops": [model_value("glass-1", "/surfaces/1/radius_mm")]}
    BINDS = {"element": "OBJ/M1", "surface": "B", "field": "R"}

    def test_a_surface_of_a_member_is_bound_to_the_member_for_a_report(self):
        result = tb.binding(self.PARAMETER, compound_project(), members=True)
        self.assertEqual((result["binds"], result["source"]), (self.BINDS, "inferred"))
        self.assertIsNone(tb.binding(self.PARAMETER, compound_project())["binds"])  # what a study records is unchanged

    def test_a_model_of_two_members_needs_a_stated_binding(self):
        result = tb.binding(self.PARAMETER, compound_project(second="glass-1"), members=True)
        self.assertIsNone(result["binds"])
        self.assertIn("(OBJ/M1, OBJ/M2)", result["reason"])

    def test_a_member_and_its_surface_can_be_stated(self):
        stated = {**self.PARAMETER, "binds": self.BINDS}
        self.assertEqual(tb.binding(stated, compound_project())["binds"], self.BINDS)
        for binds in ({**self.BINDS, "element": "OBJ/M9"}, {**self.BINDS, "surface": "X"}):
            with self.subTest(binds=binds), self.assertRaises(wc.WorkflowError):
                tb.binding({**stated, "binds": binds}, compound_project())


class StudySpecTests(unittest.TestCase):
    PARAMETER = {"name": "L1_axial", "unit": "mm", "nominal": 0,
                 "ops": [move(["L1"], translation=[0, 0, "$value"], frame={"component": "L1"})],
                 "distribution": {"kind": "uniform", "low": -0.1, "high": 0.1}}

    def test_binds_is_carried_only_when_given(self):
        plain = sa.common_parameter(self.PARAMETER, 0)
        self.assertNotIn("binds", plain)
        stated = sa.common_parameter({**self.PARAMETER, "binds": {"element": "L1", "field": "axial"}}, 0)
        self.assertEqual(stated["binds"], {"element": "L1", "surface": None, "field": "axial"})
        normalized = ts.normalize_spec({"parameters": [self.PARAMETER], "samples": 2, "seed": 1})
        self.assertNotIn("binds", normalized["parameters"][0])

    def test_an_invalid_binds_refuses_the_spec(self):
        for normalize in (lambda p: ts.normalize_spec({"parameters": [p], "samples": 2, "seed": 1}),
                          lambda p: sa.normalize_spec({"parameters": [p]})):
            with self.assertRaises(wc.WorkflowError) as caught:
                normalize({**self.PARAMETER, "binds": {"element": "L1"}})
            self.assertEqual(caught.exception.code, "SPEC_INVALID")


class InferenceTests(unittest.TestCase):
    def bound(self, ops, project=PROJECT):
        result = tb.infer(ops, project)
        self.assertIsNotNone(result["binds"], result.get("reason"))
        return result["binds"]

    def unbound(self, ops, project=PROJECT):
        result = tb.infer(ops, project)
        self.assertIsNone(result["binds"])
        return result["reason"]

    def test_an_optical_model_member_names_the_surface_and_field(self):
        self.assertEqual(self.bound([model_value("doublet", "/surfaces/1/radius_mm")]),
                         {"element": "L1", "surface": "C", "field": "R"})
        self.assertEqual(self.bound([model_value("doublet", "/surfaces/2/radius_mm")]),
                         {"element": "L1", "surface": "S3", "field": "R"})  # an entry without surface_id
        self.assertEqual(self.bound([model_value("doublet", "/surfaces/0/aspheric_coefficients/1")])["field"],
                         "aspheric_coefficient[1]")
        self.assertEqual(self.bound([model_value("doublet", "/surfaces/1/vertex_z_mm")])["field"], "vertex_z")
        self.assertEqual(self.bound([model_value("doublet", "/surfaces/0/conic")])["field"], "conic")

    def test_an_optical_model_needs_one_component_and_the_project(self):
        self.assertIn("2 components (L2, L3)", self.unbound([model_value("shared", "/focal_length_mm")]))
        self.assertIn("needs the Project", self.unbound([model_value("doublet", "/surfaces/1/radius_mm")], None))

    def test_a_translation_in_the_elements_own_frame_needs_no_project(self):
        for index, field in enumerate(("decentre_x", "decentre_y", "axial")):
            vector = [0, 0, 0]
            vector[index] = "$value"
            ops = [move(["L1"], translation=vector, frame={"component": "L1"})]
            self.assertEqual(self.bound(ops, None), {"element": "L1", "surface": None, "field": field})

    def test_a_design_frame_translation_is_mapped_onto_the_elements_axes(self):
        self.assertEqual(self.bound([move(["L1"], translation=["$value", 0, 0])])["field"], "axial")
        self.assertEqual(self.bound([move(["L1"], translation=[0, "$value", 0], frame="design")])["field"],
                         "decentre_x")
        self.assertEqual(self.bound([move(["image"], translation=[0, 0, {"$value": {"scale": 2}}])])["field"],
                         "decentre_y")
        self.assertIn("needs the Project", self.unbound([move(["L1"], translation=["$value", 0, 0])], None))

    def test_a_translation_that_mixes_axes_is_unbound(self):
        tilted = copy.deepcopy(PROJECT)
        tilted["components"][1]["nominal_pose"]["quaternion_wxyz"] = [math.cos(0.1), 0.0, math.sin(0.1), 0.0]
        self.assertIn("not along one of its own axes",
                      self.unbound([move(["L1"], translation=["$value", 0, 0])], tilted))
        self.assertIn("mixes axes", self.unbound([move(["L1"], translation=["$value", "$value", 0])]))

    def test_a_rotation_about_the_elements_origin_is_a_tilt(self):
        about_y = {"axis": [0, 1, 0], "angle_deg": "$value"}
        own = {"component": "L2"}
        self.assertEqual(self.bound([move(["L2"], rotation=about_y, frame=own, pivot=own)], None)["field"], "tilt_y")
        self.assertEqual(self.bound([move(["L2"], rotation=about_y, frame=own)], None)["field"], "tilt_y")
        self.assertEqual(self.bound([move(["L2"], rotation={"axis": [0, 0, 2], "angle_deg": "$value"}, frame=own)],
                                    None)["field"], "roll")
        # design-frame rotation about design Y (local X) through the element: tilt_x
        self.assertEqual(self.bound([move(["L2"], rotation=about_y, pivot={"component": "L2"})])["field"], "tilt_x")

    def test_a_rotation_about_another_point_is_unbound(self):
        about_y = {"axis": [0, 1, 0], "angle_deg": "$value"}
        reason = self.unbound([move(["L2"], rotation=about_y)])  # design frame origin, L2 sits at x = 80
        self.assertIn("other than its origin", reason)
        self.assertIn("other than its origin", self.unbound([move(["L2"], rotation=about_y,
                                                                 pivot={"component": "L1"})]))
        # the design origin is L1's own position: a tilt
        self.assertEqual(self.bound([move(["L1"], rotation=about_y)])["field"], "tilt_x")

    def test_other_ops_and_selections_are_unbound_with_a_reason(self):
        self.assertIn("one element by id", self.unbound([move(["L1", "L2"], translation=[0, 0, "$value"])]))
        self.assertIn("does not perturb", self.unbound([{"op": "set_target", "target_id": "t",
                                                         "changes": {"maximum": "$value"}}]))
        self.assertIn("build function", self.unbound([]))
        self.assertIn("several fields", self.unbound([model_value("doublet", "/surfaces/0/radius_mm"),
                                                      model_value("doublet", "/surfaces/1/radius_mm")]))
        self.assertIn("attached plane", self.unbound([move(["on_L1"], translation=["$value", 0, 0])]))

    def test_identical_bindings_of_several_ops_bind_once(self):
        ops = [move(["L1"], translation=[0, 0, "$value"], frame={"component": "L1"}),
               {"op": "set_component_pose", "instance_id": "L1", "position_mm": ["$value", 0, 0]}]
        self.assertEqual(self.bound(ops), {"element": "L1", "surface": None, "field": "axial"})

    def test_a_source_change_names_its_field_without_the_unit(self):
        op = {"op": "set_source_model", "instance_id": "SRC", "changes": {"waist_radius_mm": "$value"}}
        self.assertEqual(self.bound([op], None), {"element": "SRC", "surface": None, "field": "waist_radius"})

    def test_a_stated_binding_wins_and_is_checked(self):
        parameter = {"name": "p", "ops": [move(["L1", "L2"], translation=[0, 0, "$value"])],
                     "binds": {"element": "L2", "field": "axial"}}
        self.assertEqual(tb.binding(parameter, PROJECT)["source"], "spec")
        with self.assertRaises(wc.WorkflowError):
            tb.binding({**parameter, "binds": {"element": "L7", "field": "axial"}}, PROJECT)
        self.assertEqual(tb.binding({**parameter, "binds": None}, PROJECT)["source"], None)


if __name__ == "__main__":
    unittest.main()
