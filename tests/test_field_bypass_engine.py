"""A field whose chief ray passes beside a lens, on an engine run.

The ideal f = 100 mm lens of the ideal-lens-focus case (at x = 10 mm) is followed by a small ideal lens, f = 200 mm and
3 mm in radius, 50 mm behind it. Collimated sources aimed through the centre of the first lens cross the plane of the
second at 50 tan(angle): 1.75 mm at 2 deg (through the lens) and 7.03 mm at 8 deg (beside it, and still on the image
plane). Focal length of the pair: 1 / (1/100 + 1/200 - 50 / (100 * 200)) = 80 mm, back focal distance 40 mm.
"""

from __future__ import annotations

import contextlib
import io
import json
import math

import pytest

pytest.importorskip("os_optics")

from os_optics_kit import field_aberrations, mtf, ray_fans
from tests.test_field_aberrations_stop_engine import ROOT, run

ANGLES = {"AXIS": 0.0, "NEAR": 2.0, "WIDE": 8.0}
LENS_X, SMALL_X, IMAGE_X = 10.0, 60.0, 100.0


def bypass_project(angles: dict[str, float] = ANGLES) -> dict:
    project = json.loads((ROOT / "cases/ideal-lens-focus/project.json").read_text(encoding="utf-8"))
    project["targets"] = []
    source, lens = project["components"]
    small = json.loads(json.dumps(lens))
    small.update(instance_id="SMALL", optical_model_id="ideal-small")
    small["nominal_pose"]["position_mm"][0] = SMALL_X
    model = json.loads(json.dumps(project["optical_models"][0]))
    model["model_id"] = "ideal-small"
    model["design_geometry"]["diameter_mm"] = "6"
    model["model"].update(focal_length_mm="200", clear_radius_mm="3", edge_radius_mm="3")
    project["optical_models"].append(model)
    sources = []
    for name, angle in angles.items():
        item = json.loads(json.dumps(source))
        half, turn = math.radians(angle) / 2, item["nominal_pose"]["quaternion_wxyz"]
        w, x, y, z = turn  # turned about design Z, after the pose that points the source along +X
        c, s = math.cos(half), math.sin(half)
        item["nominal_pose"] = {"position_mm": [0.0, -LENS_X * math.tan(math.radians(angle)), 20.0],
                                "quaternion_wxyz": [c * w - s * z, c * x - s * y, c * y + s * x, c * z + s * w]}
        item["instance_id"] = name
        item["source_model"]["waist_radius_mm"] = 0.2
        sources.append(item)
    project["components"] = [lens, small, *sources]
    plane = project["observations"][0]
    plane["aperture"]["radius_mm"] = 30.0
    plane["pose"]["position_mm"][0] = IMAGE_X
    return project


@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    return run(tmp_path_factory.mktemp("bypass"), "run", bypass_project())


def rows(document: dict) -> dict[str, dict]:
    return {row["source_id"]: row for row in document["fields"]}


def test_a_field_beside_a_lens_has_no_distortion_or_focus(saved):
    document = field_aberrations.build(saved, "focus")
    found = rows(document)
    assert found["NEAR"]["chief_ray_path"] == {"status": "AS_ON_AXIS", "missed": [], "other": []}
    assert found["NEAR"]["distortion_pct"] is not None
    wide = found["WIDE"]
    assert wide["chief_ray_path"]["status"] == "CHIEF_RAY_PATH_DIFFERS"
    assert [step.split("/")[0] for step in wide["chief_ray_path"]["missed"]] == ["SMALL"]
    assert wide["image_height_mm"] == pytest.approx((IMAGE_X - LENS_X) * math.tan(math.radians(8.0)), abs=1e-9)
    for value, reason in (("distortion_pct", "distortion_reason"), ("tangential_focus_mm", "tangential_focus_reason"),
                          ("sagittal_focus_mm", "sagittal_focus_reason")):
        assert wide[value] is None
        assert wide[reason].startswith("CHIEF_RAY_PATH_DIFFERS") and "SMALL/" in wide[reason]


def test_other_paths_are_reported_on_request(saved):
    wide = rows(field_aberrations.build(saved, "focus", allow_other_paths=True))["WIDE"]
    assert wide["chief_ray_path"]["status"] == "CHIEF_RAY_PATH_DIFFERS"
    # the first lens alone: straight through its centre to the plane, focused 10 mm behind it
    assert wide["distortion_pct"] is not None
    assert wide["tangential_focus_mm"] is not None and wide["tangential_focus_mm"] > 5.0


def test_the_commands_name_the_field(saved, tmp_path):
    for command, name in ((field_aberrations.main, "field.json"), (ray_fans.main, "fans.json")):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            assert command([str(saved), "--monitor", "focus", "--out", str(tmp_path / name)]) == 0
        assert json.loads(stdout.getvalue())["path_differs"] == ["WIDE#0"]


def test_fans_keep_the_path_and_say_that_it_differs(saved):
    paths = {path["source_id"]: path for path in ray_fans.build(saved, "focus")["paths"]}
    assert paths["AXIS"]["chief_ray_path"]["status"] == paths["NEAR"]["chief_ray_path"]["status"] == "AS_ON_AXIS"
    assert paths["WIDE"]["chief_ray_path"]["status"] == "CHIEF_RAY_PATH_DIFFERS"
    assert paths["WIDE"]["fans"]["tangential"]


def test_mtf_names_the_line(saved, tmp_path):
    summary = mtf.analyse(tmp_path / "mtf", run=saved, monitor="focus", figures=False,
                          request={"frequencies_cyc_per_mm": [5.0], "fields": ["AXIS", "WIDE"]})
    assert summary["path_differs"] == ["WIDE#0"]
    alone = mtf.analyse(tmp_path / "alone", imaging=tmp_path / "mtf" / "imaging.json", figures=False)
    assert "path_differs" not in alone
    report = json.loads((tmp_path / "alone" / "mtf.json").read_text(encoding="utf-8"))
    assert {line["chief_ray_path"]["status"] for line in report["lines"]} == {"NOT_CHECKED"}


def test_without_an_on_axis_field_nothing_is_claimed(tmp_path):
    fields = {name: ANGLES[name] for name in ("NEAR", "WIDE")}
    paths = ray_fans.build(run(tmp_path, "off-axis", bypass_project(fields)), "focus")["paths"]
    assert {path["chief_ray_path"]["status"] for path in paths} == {"NOT_CHECKED"}


def arrival(path_id: str, uv: list[float], *steps: str, wavelength: float = 532.0) -> dict:
    return {"crossing_index": 0, "uv_mm": uv, "lineage": list(steps),
            "beam": {"path_id": path_id, "wavelength_nm": wavelength}}


def test_every_arm_on_the_axis_is_a_reference():
    left, right = ("BS/s:transmission", "M1/s:reflect"), ("BS/s:reflect", "M2/s:reflect")
    routes = ray_fans.chief_ray_routes([
        arrival("A#0", [0.0, 0.0], *left), arrival("A#0.1", [0.0, 0.0], *right),
        arrival("B#0", [1.0, 0.0], *left), arrival("B#0.1", [1.0, 0.0], *right),
        arrival("C#0", [2.0, 0.0], "BS/s:transmission"), arrival("D#0", [2.0, 0.0], *left, wavelength=633.0)])
    assert {key: route["status"] for key, route in routes.items()} == {
        "A#0": "AS_ON_AXIS", "A#0.1": "AS_ON_AXIS", "B#0": "AS_ON_AXIS", "B#0.1": "AS_ON_AXIS",
        "C#0": "CHIEF_RAY_PATH_DIFFERS", "D#0": "NOT_CHECKED"}
    assert routes["C#0"]["missed"] == ["M1/s:reflect"]
