"""The saved physical offsets must survive the whole ordered edit list."""

import pytest

from os_optics_kit import tolerance_study as ts, workflow_common as wc
from tests.workflow_fixtures import BEAM_ALONG_X, by_id, expander, requires_engine


def _spec(**ops):
    parameters = [{"name": name, "unit": "deg" if "rotation" in op else "mm", "ops": [op]}
                  for name, op in ops.items()]
    return {"samples": 2, "seed": 42, "parameters": parameters, "physical_groups": [
        {"id": p["name"], "kind": "shared", "limit": 0.005, "distribution": {"kind": "uniform"},
         "channels": {"value": [p["name"]]}} for p in parameters]}


def _move(axis):
    vector = [0, 0, 0]
    vector[axis] = "$value"
    return {"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
            "translation_mm": vector}


def _tilt():
    return {"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
            "rotation": {"axis": [1, 0, 0], "angle_deg": "$value"}}


def _set_x():
    return {"op": "set_component_pose", "instance_id": "L2", "position_mm": [200, "$value", 0]}


@requires_engine
@pytest.mark.parametrize("case", ["shared", "same-channel", "radial", "rotation", "two-absolute"])
def test_overwrite_refused_before_writing_a_plan(tmp_path, case):
    spec = _spec(z=_move(2), x=_set_x())
    field = "position_mm"
    if case == "same-channel":
        group = spec["physical_groups"].pop()
        group["channels"]["value"].append("z")
        spec["physical_groups"] = [group]
    elif case == "radial":
        spec = _spec(x=_move(0), y=_move(1), z={**_set_x(), "position_mm": ["$value", 0, 0]})
        spec["physical_groups"][0].update(id="xy", kind="radial", channels={"x": ["x"], "y": ["y"]})
        spec["physical_groups"].pop(1)
    elif case == "rotation":
        spec = _spec(tilt=_tilt(), x=_set_x())
        field = "quaternion_wxyz"
        spec["parameters"][1]["ops"][0][field] = list(BEAM_ALONG_X)
    elif case == "two-absolute":
        spec["parameters"][0]["ops"] = [{**_set_x(), "position_mm": ["$value", 0, 0]}]
    with pytest.raises(wc.WorkflowError, match=f"overwrites.*{field}") as caught:
        ts.plan_tolerance(spec, tmp_path / "plan", base=expander())
    assert caught.value.code == "SPEC_INVALID"
    assert not (tmp_path / "plan").exists()


@pytest.mark.parametrize("setter", [
    {"op": "set_observation_pose", "observation_id": "focus", "position_mm": [400, "$value", 0]},
    {"op": "set_observation", "observation_id": "focus", "changes": {
        "pose": {"position_mm": [400, "$value", 0], "quaternion_wxyz": list(BEAM_ALONG_X)}}},
    {"op": "set_value", "address": "/observations/focus/pose/position_mm", "value": [400, "$value", 0]},
])
def test_plane_position_overwrite_without_a_project(setter):
    move = {"op": "transform", "selector": {"ids": ["focus"]}, "translation_mm": ["$value", 0, 0]}
    with pytest.raises(wc.WorkflowError, match="overwrites.*position_mm"):
        ts.normalize_spec(_spec(z=move, x=setter))


@requires_engine
def test_addressed_coordinates_only_replace_the_component_they_name(tmp_path):
    z = {"op": "set_value", "address": "components/L2/nominal_pose/position_mm/0", "value": "$value"}
    spec = _spec(z=z, x=_set_x())
    spec["parameters"][0].pop("unit")  # set_value writes raw Project numbers
    with pytest.raises(wc.WorkflowError, match="overwrites.*position_mm"):
        ts.plan_tolerance(spec, tmp_path / "refused", base=expander())
    spec["parameters"][1].pop("unit")
    spec["parameters"][1]["ops"] = [{**z, "address": "components/L2/nominal_pose/position_mm/1"}]
    ts.plan_tolerance(spec, tmp_path / "distinct", base=expander())
    spec["parameters"][1]["ops"] = [z]
    with pytest.raises(wc.WorkflowError, match="overwrites.*position_mm"):
        ts.normalize_spec(spec)
    # L2 local Z is design X. An indexed design X assignment erases Z but leaves local Y intact.
    for axis in (1, 2):
        spec["parameters"][0].update(unit="mm", ops=[_move(axis)])
        if axis == 1:
            ts.plan_tolerance(spec, tmp_path / "orthogonal", base=expander())
        else:
            with pytest.raises(wc.WorkflowError, match="overwrites.*position_mm"):
                ts.plan_tolerance(spec, tmp_path / "axial", base=expander())


def test_multi_element_move_cannot_hide_a_pose_conflict_without_a_project():
    move = {**_move(2), "selector": {"ids": ["L1", "L2"]}}
    with pytest.raises(wc.WorkflowError, match="one element"):
        ts.normalize_spec(_spec(z=move, x=_set_x()))


@requires_engine
def test_absolute_first_then_relative_preserves_both_and_read_checks_parameter_order(tmp_path):
    ts.plan_tolerance(_spec(x=_set_x(), z=_move(2)), tmp_path, base=expander())
    for row in ts.read_physical_samples(tmp_path)["samples"]:
        document = wc.read_json(tmp_path / "requests" / f"{row['sample_id']}.json")["project"]
        pose = by_id(document["components"], "instance_id", "L2")["nominal_pose"]
        assert pose["position_mm"] == pytest.approx([200 + row["offsets"]["z"], row["offsets"]["x"], 0], abs=1e-12)
    study = wc.read_json(tmp_path / "study.json")
    study["normalized"]["parameters"].reverse()
    wc.write_json(tmp_path / "study.json", study)
    with pytest.raises(wc.WorkflowError, match="overwrites.*position_mm") as caught:
        ts.read_physical_samples(tmp_path)
    assert caught.value.code == "SAMPLES_INVALID"


def test_only_the_supplied_pose_vector_on_the_same_element_can_overwrite_a_draw():
    ts.normalize_spec(_spec(tilt=_tilt(), x=_set_x()))
    ts.normalize_spec(_spec(z=_move(2), x={**_set_x(), "instance_id": "L3"}))
    spec = _spec(z=_move(2), x=_set_x())
    spec.pop("physical_groups")
    for p in spec["parameters"]:
        p["distribution"] = {"kind": "uniform", "low": -1, "high": 1}
    assert "physical_groups" not in ts.normalize_spec(spec)
