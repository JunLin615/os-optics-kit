"""Camera correspondence to the Engine raster, with Render's pixel-centre convention."""

import math

import pytest

np = pytest.importorskip("numpy")
from os_optics_kit.render3d.camera import camera, section_clip, validate_camera  # noqa: E402

model = pytest.importorskip("os_optics.viewer.model")
raster = pytest.importorskip("os_optics.viewer.raster")

SIZE = (961, 540)


@pytest.fixture
def scene():
    points = np.array([[0, -2., 3.], [31, 2, -3], [14, 2, 2], [5, 1, 1]])
    mesh = model.ViewMesh(points, np.array([[0, 1, 2], [1, 2, 3]]), (.2, .3, .4), 1., "body")
    lens = model.ViewPart("lens", "OPTICAL_UNIT", "lens", None, (mesh,),
                          facts={"position_mm": [0, 1, 0]}, surfaces=({"surface_id": "S1"},))
    lo, hi = lens.bounds
    return model.ViewerScene(model.OPTICAL_VIEW, "PROJECT_DESIGN_FRAME", "lens", (lens,), (), (),
                             lo, hi, lo, hi, camera_axis=(0., 0., 1.))


def _project(cam, points):
    width, height = SIZE
    forward = np.subtract(cam["target"], cam["eye"])
    distance = np.linalg.norm(forward)
    forward /= distance
    right = np.cross(forward, cam["up"])
    screen = (points - cam["eye"]) @ np.array([right, -np.cross(right, forward)]).T
    if cam["perspective"]:
        screen *= distance / ((points - cam["eye"]) @ forward)[:, None]
    return screen * height / cam["span"] + [width / 2 - .5, height / 2 - .5]


@pytest.mark.parametrize("view", ["iso", "front", "path_horizontal", "beam_axis"])
def test_registered_landmarks(scene, view):
    cam = camera(scene, [], style="engineering", size=SIZE, view=view)
    points = scene.parts[0].meshes[0].positions
    engine = raster.make_camera(scene, view, *SIZE).project(points)[:, :2] / raster.SUPERSAMPLE
    np.testing.assert_allclose(_project(cam, points) + .5, engine, atol=1e-9)


def test_section(scene):
    cam = camera(scene, [], style="section", size=SIZE, view="front")
    normal_x, normal_y, normal_z, limit = section_clip(cam, 2)
    assert (normal_x, normal_y, normal_z, limit) == pytest.approx((0., -1., 0., 1.))
    # The design axis runs along +Z. The default section puts it left to right.
    auto = camera(scene, [], style="section", size=SIZE)
    a, b = _project(auto, np.array([[0., 0., 0.], [0., 0., 1.]]))
    assert a[0] < b[0] and a[1] == pytest.approx(b[1])


def test_product_and_focus(scene):
    points = scene.parts[0].meshes[0].positions
    params = dict(style="product", size=SIZE, angles=(105, 20, 10), perspective=True)
    cam = camera(scene, [{"vertices": points.tolist()}], **params)
    focused = camera(scene, [], focus="lens", zoom=2, **params)
    assert focused["span"] == pytest.approx(cam["span"] / 2)
    assert focused["eye"] == cam["eye"]
    screen = _project(cam, points)
    assert (screen >= 0).all() and (screen < SIZE).all()
    angle = math.atan(cam["span"] / (2 * math.dist(cam["eye"], cam["target"])))
    assert math.degrees(2 * angle) == pytest.approx(model.PERSPECTIVE_FOV_DEG)


def test_refuse_ambiguous_camera(scene):
    params = dict(style="engineering", size=SIZE)
    with pytest.raises(ValueError, match="view or angles"):
        camera(scene, [], view="iso", angles=(0., 1.), **params)
    with pytest.raises(ValueError, match="no part"):
        camera(scene, [], focus="absent", **params)
    cam = camera(scene, [], **params)
    assert validate_camera(cam) == cam
    for changes in ({"extra": True}, {"span": math.nan}, {"up": [0, 0, 0]}, {"target": cam["eye"]}):
        with pytest.raises(ValueError):
            validate_camera({**cam, **changes})
