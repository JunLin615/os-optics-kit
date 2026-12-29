"""Finite path identity, independent of the display extension and probe occlusion."""

import json
import os
import subprocess
from types import SimpleNamespace as NS

import pytest

np = pytest.importorskip("numpy")
model = pytest.importorskip("os_optics.viewer.model")
read_png = pytest.importorskip("os_optics.viewer.png").read_png
rays = pytest.importorskip("os_optics_kit.render3d.rays")


def _scene():
    chief = np.array([[-4., 0., 0.], [0., 0., 0.], [3., 0., 0.]])
    pupil = chief + [0., 1., 1.]
    source = NS(path_id="beam#0", source_element_id="laser", chief_ray=NS(points_mm=chief, ray_index=0),
                pupil_rays=[NS(points_mm=pupil, ray_index=96)])
    optical = model.ViewBeam("beam#0", (.1, .4, .8), 500.,
                       (("PRIMARY", chief[:2]), ("REFERENCE", chief[1:]),
                        ("PUPIL", pupil[:2]), ("SECONDARY_PUPIL", pupil[1:])),
                       extensions=(("PUPIL", np.array([pupil[-1], [5., 1., 1.]])),))
    probe = dict(path_id="beam#0/96", status="blocked")
    span = np.array([[1., 1., 1.], [2., 1., 1.]])
    detail = dict(probe, instance="baffle", segment=1, thickness_mm=1., entry_mm=span[0].tolist(), exit_mm=span[1].tolist())
    path = model.ViewBeam("mech/path/beam#0/96", (0., .6, .6), 500., (("MECH_PATH", pupil),), facts={"mechanical": probe})
    clip = model.ViewBeam("mech/clip/0", (.9, 0., .1), 500., (("MECH_CLIP", span),), facts={"mechanical": detail})
    marker = model.ViewMarker("mech/entry/0", "MECHANICAL", "entry", span[0], facts=clip.facts)
    return NS(beams=[optical, path, clip], markers=[marker], source_scene=NS(beam_paths=[source]))


def test_selected_rays_only_and_no_nonphysical_segments():
    scene = _scene()
    selected = rays._select(scene, "viewer", ())
    rows = [row for row, _, _ in selected["paths"]]
    assert [(r["role"], r["ray_index"], r["first_segment"], r["count"]) for r in rows] == [
        ("PRIMARY", 0, 0, 1), ("PUPIL", 96, 0, 1), ("SECONDARY_PUPIL", 96, 1, 1)]
    assert not selected["clips"]
    assert len(rays._select(scene, "chief", ("beam#0",))["paths"]) == 1
    with pytest.raises(ValueError, match="no finite"):
        rays._select(scene, "viewer", ("beam#0", "beam#0/96"))
    scene.source_scene.beam_paths[0].chief_ray.points_mm = np.zeros((3, 3))
    with pytest.raises(ValueError, match="differs"):
        rays._select(scene, "viewer", ())


def test_checked_rows_keep_original_segment_and_no_extra_rays():
    selected = rays._select(_scene(), "checked", ("beam#0/96",))
    assert len(selected["paths"]) == len(selected["clips"]) == 1
    row, points, _ = selected["clips"][0]
    assert row["first_segment"] == 1
    assert row["mechanical"]["instance"] == "baffle"
    assert row["path_id"] == "beam#0/96"
    assert points.tolist() == [[1., 1., 1.], [2., 1., 1.]]


@pytest.mark.skipif("OS_OPTICS_KIT_TEST_RENDERER" not in os.environ, reason="needs an external OS Render CLI")
def test_registered_layers_and_picks(tmp_path):
    # Deliberately omit frame depth. Neither transparent first hits nor a cut plane should cull rays.
    def call(request):
        proc = subprocess.run([os.environ["OS_OPTICS_KIT_TEST_RENDERER"], "serve"], cwd=tmp_path, text=True,
                              input=json.dumps(request) + "\n", capture_output=True, timeout=60, check=True)
        result = json.loads(proc.stdout)
        assert result.get("status") != "error", result
        return result

    camera = dict(eye=[0, 0, 12], target=[0, 0, 0], up=[0, 1, 0], span=10.1, perspective=False)
    (tmp_path / "frame").mkdir()
    np.save(tmp_path / "frame/rgb.npy", np.full((101, 101, 3), 225, dtype=np.uint8))
    info = rays.overlay(_scene(), tmp_path, camera, (101, 101), rays="checked", paths=("beam#0/96",), call=call)
    assert info["visible_entry_markers"] == 1
    assert info["paths"]["segments"] == 2 and info["clips"]["segments"] == 1
    assert read_png((tmp_path / "overlay.png").read_bytes())[40, 65, 1] == 0
    assert rays.pick_path(tmp_path, 65, 40, layer="paths", call=call)["record"]["source_segment"] == 1
    hit = rays.pick_path(tmp_path, 65, 40, layer="clips", call=call)
    assert hit["record"]["mechanical"]["thickness_mm"] == 1.
    assert hit["record"]["path_id"] == "beam#0/96"
    assert hit["sample_mm"] == pytest.approx([1.5, 1., 1.])
    (tmp_path / "clips/rows.json").write_text("[]")
    with pytest.raises(ValueError, match="differs"):
        rays.pick_path(tmp_path, 65, 40, layer="clips", call=call)
