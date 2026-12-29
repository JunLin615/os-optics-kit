"""OS Render mesh identities, transforms and illustrative finishes."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from os_optics_kit.mechanical.example import create_example
from os_optics_kit.render3d.scene import meshes

np = pytest.importorskip("numpy")
viewer = pytest.importorskip("os_optics.viewer")
from os_optics.viewer.model import ViewMesh, ViewPart  # noqa: E402


def test_actual_asphere_glass_and_visibility(tmp_path):
    create_example(tmp_path / "demo")
    scene = viewer.load_view(tmp_path / "demo/run")
    objects, records = meshes(scene, "product")
    _, engineering = meshes(scene, "engineering")
    assert list(records) == list(engineering)
    assert json.loads(json.dumps(records, allow_nan=False)) == records
    assert {r["part_id"] for r in records.values() if r["default_visible"]} == {"objective"}
    assert {r["part_id"] for r in engineering.values() if r["default_visible"]} == {"beam", "objective", "image"}
    faces = {}
    for obj in objects:
        key = obj["id"]
        record = records[key]
        part = next(p for p in scene.parts if p.part_id == record["part_id"])
        source = part.meshes[record["mesh_index"]]
        assert obj["vertices"] == source.positions.tolist()
        assert obj["triangles"] == source.triangles.tolist()
        if record["role"] == "optic_glass":
            assert obj["material"]["kind"] == "glass" and obj["material"]["smooth"]
            assert obj["material"]["ior"] == pytest.approx(1.52)
            assert engineering[key]["finish"]["alpha"] == source.alpha
            assert engineering[key]["finish"]["color"][0] == pytest.approx(((0.62 + 0.055) / 1.055) ** 2.4)
            faces[record["surface_id"]] = record["surface"]
            # The two faces point outwards along DESIGN X.
            a, b, c = source.positions[source.triangles.T]
            sign = -1 if source.surface_id == "S1" else 1
            assert (np.cross(b - a, c - a)[:, 0] * sign > 0).all()
    assert faces["S2"]["conic"] == pytest.approx(-2.309136)
    assert faces["S1"]["clear_radius_mm"] == 9.5
    assert any(r["role"] == "optic_edge" for r in records.values())
    with pytest.raises(ValueError, match="PROJECT_DESIGN_FRAME"):
        meshes(replace(scene, frame="ASSEMBLY_WORLD"), "product")


def test_compound_and_mechanical_identities():
    v = np.array([[5., 0, 0], [5, 1., 0], [5, 1, 1.], [5, 0, 1.]])
    t = np.array([[2, 3, 0], [0, 1, 2]])
    m = ViewMesh(v, t, (0.9, 0.4, 0.1), 1., "mechanical")
    data = dict(instance="ring", design_id="rev", observation_id="obs", status="blocked", role="obstacle")
    ring = ViewPart("mech/part/ring", "MECHANICAL", "ring", None, (m,), facts=dict(mechanical=data))
    lens = replace(m, material="optic_glass", surface_id="L2-S1", transmission=1.)
    surface = dict(surface_id="L2-S1", member_id="L2", medium_after="crown", aspheric_coefficients=[0.001])
    pair = ViewPart("pair", "OPTICAL_UNIT", "lenses", None, (lens,), surfaces=(surface,))
    scene = viewer.ViewerScene(viewer.OPTICAL_VIEW, "PROJECT_DESIGN_FRAME", "test", (ring, pair), (), (),
                               v.min(0), v.max(0), v.min(0), v.max(0))
    (obj, face), records = meshes(scene, "section")
    assert obj["instance"] == "ring" and obj["design_id"] == "rev"
    assert obj["triangles"] == t.tolist()
    assert records[obj["id"]]["mechanical"] == data
    assert records[face["id"]]["member_id"] == "L2"
    assert records[face["id"]]["surface"] == surface
    (_, glass), product = meshes(scene, "product")
    assert product[obj["id"]]["finish"]["kind"] == "metal"
    assert glass["material"]["ior"] == 1.5
    assert product[face["id"]]["viewer"]["ior"] is None
