"""Scene registration in DESIGN mm, including rotated and repeated occurrences."""

from __future__ import annotations

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("os_optics.viewer.mechanical")
from os_optics.viewer.model import OPTICAL_VIEW, ViewerScene, view_document  # noqa: E402

from os_optics_kit.mechanical.geometry import registered_view  # noqa: E402
from os_optics_kit.optical_paths import _digest  # noqa: E402


def _seal(inputs):
    observation = inputs["reports"]["observation"]
    body = {k: v for k, v in observation.items() if k != "observation_id"}
    inputs["evidence"]["observation_id"] = observation["observation_id"] = "sha256:" + _digest(body)


@pytest.fixture
def inputs():
    frame = dict(origin=[10, 20, 30], x=[0, 1, 0], z=[1, 0, 0])
    packet = dict(units="mm", frame=frame, paths=[dict(id="edge", vertices_mm=[[1, 2, 0], [1, 2, 4]])])
    common = dict(units="mm", versions={}, assembly_id="A", pose_id="P", positions={"ring": 1})
    instances, observed = [], []
    # Design (1, 2, 1) maps to world (11, 21, 32). The assembly pose is already included.
    for name, u in (("ring", 11), ("ring-2", 19)):
        instance = dict(id=name, part="retainer", frame=dict(frame, origin=[u, 21, 32]))
        instances.append(instance)
        face = dict(first_vertex=0, vertex_count=4, first_triangle=0, triangle_count=2)
        observed.append(dict(**instance, design_id="D", faces=[face], triangle_faces=[0, 0],
                             vertices_mm=[[u, 21, 32], [u, 21, 33], [u, 20, 32], [u, 20, 33]],
                             triangles=[[2, 1, 3], [0, 1, 2]]))
    observation = dict(**common, schema="os-mech/observation/1", coordinates="world", winding="ccw_outward",
                       subject="assembly", instances=observed)
    assembly = dict(**common, instances=instances, checks=[], bom=[dict(part="retainer", design_id="D")])
    hit = dict(entry_mm=[11, 21, 32], exit_mm=[13, 21, 32], thickness_mm=2)
    event = dict(status="blocked", segment=0, instance="ring", intervals=[hit])
    paths = dict(**common, frame=frame, input_id="sha256:" + _digest(packet), query_id="Q",
                 roles={"ring": "obstacle", "ring-2": "reference"},
                 by_instance={"ring": dict(pairs=dict(blocked=1, unknown=0, clear=0))},
                 paths=[dict(id="edge", status="blocked", events=[event])])
    evidence = dict(scene_content_hash="optical", export_authorized=True, pose_id="P", assembly_id="A", query_id="Q")
    scene = ViewerScene(OPTICAL_VIEW, "PROJECT_DESIGN_FRAME", "demo", (), (), (), np.zeros(3), np.ones(3),
                        np.zeros(3), np.ones(3), identity=dict(scene_content_hash="optical"))
    reports = dict(assembly=assembly, paths=paths, observation=observation)
    inputs = dict(scene=scene, packet=packet, reports=reports, evidence=evidence,
                  occurrences={"ring": dict(occurrence_id="item-1", sku="retainer-A")})
    _seal(inputs)
    return inputs


def test_observed_world_mesh_and_hits_return_to_design_once(inputs):
    scene = registered_view(**inputs)
    assert inputs["scene"].parts == ()
    assert [p.part_id for p in scene.parts] == ["mech/part/ring", "mech/part/ring-2"]
    part, other = scene.parts
    assert part.sku == "retainer-A" and part.facts["mechanical"]["occurrence_id"] == "item-1"
    assert part.facts["highlighted"] and not other.facts["highlighted"]
    assert other.facts["mechanical"]["status"] == "unchecked"
    assert part.meshes[0].triangles.tolist() == [[2, 1, 3], [0, 1, 2]]
    assert other.meshes[0].positions[0].tolist() == [1, 2, 9]
    entry = scene.markers[0]
    assert entry.position.tolist() == part.meshes[0].positions[0].tolist() == [1, 2, 1]
    assert entry.facts["mechanical"]["thickness_mm"] == 2
    doc = view_document(scene)
    assert doc["beams"][0]["runs"] == [dict(role="MECH_PATH", points=[[1, 2, 0], [1, 2, 4]])]
    assert doc["beams"][1]["runs"] == [dict(role="MECH_CLIP", points=[[1, 2, 1], [1, 2, 3]])]


def test_unknown_probe_has_no_hit_marker_and_fit_failure_is_visible(inputs):
    paths = inputs["reports"]["paths"]
    row = paths["paths"][0]
    row["status"] = "unknown"
    row["events"][0].update(status="unknown", intervals=[])
    paths["by_instance"]["ring"]["pairs"].update(blocked=0, unknown=1)
    assert registered_view(**inputs).parts[0].facts["mechanical"]["status"] == "unknown"
    check = dict(id="fit", kind="clearance", status="fail", left="ring", right="ring-2", interference_mm3=1.2)
    inputs["reports"]["assembly"]["checks"].append(check)
    scene = registered_view(**inputs)
    assert not scene.markers and len(scene.beams) == 1
    for part in scene.parts:
        assert part.facts["highlighted"]
        assert part.facts["mechanical"]["checks"][0]["interference_mm3"] == 1.2


@pytest.mark.parametrize("change", ["units", "pose", "mesh", "index", "face", "packet", "instance", "export"])
def test_reject_stale_or_invalid_observation(inputs, change):
    observation = inputs["reports"]["observation"]
    part = observation["instances"][0]
    if change == "units":
        observation["units"] = "m"
    elif change == "pose":
        observation["pose_id"] = "other"
    elif change == "mesh":
        part["vertices_mm"][1][0] += 1
    elif change == "index":
        part["triangles"][0][-1] = -1
    elif change == "face":
        part["triangle_faces"][1] = 2
    elif change == "packet":
        inputs["packet"]["paths"][0]["vertices_mm"][0][0] += 1
    elif change == "instance":
        part["frame"] = dict(part["frame"], origin=[0, 0, 0])
    elif change == "export":
        inputs["evidence"]["export_authorized"] = False
    if change != "mesh":
        _seal(inputs)
    with pytest.raises(ValueError):
        registered_view(**inputs)
