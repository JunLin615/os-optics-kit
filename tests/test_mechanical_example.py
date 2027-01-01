"""Generate the example offline. The external CAD checks are separate."""

import json
import math

import pytest

from os_optics_kit.mechanical.example import create_example


def test_example_optics_and_station_inputs(tmp_path):
    pytest.importorskip("os_optics.local", reason="the example run needs the Engine")
    out = tmp_path / "示例 cell"
    create_example(out)

    def read(name):
        return json.loads((out / name).read_text(encoding="utf-8"))

    # The Engine may add a WARNING that bounds the light the lens rim takes from the Gaussian tails.
    assert read("run/local_validation.json")["validation_status"] in ("PASS", "WARNING")
    rays = read("run/ray_data.json")["paths"]
    assert len(rays) == 1 and rays[0]["termination"] == "DETECTED"
    scene = read("scene.json")
    assert scene["frame"] == dict(origin=[0, 0, 20], x=[0, 0, 1], z=[0, 1, 0])
    before, after = read("before.json"), read("after.json")
    assert before["parts"]["iris"]["parameters"].pop("bore") == 2.5
    assert after["parts"]["iris"]["parameters"].pop("bore") == 5
    assert before == after
    assert set(scene["roles"]) == {part["id"] for part in after["instances"]}
    assert read("hardware_request.json")["args"]["item"]["designation"] == "M3x0.5"
    assert [part["id"] for part in after["instances"] if part["part"] == "M3"] == ["bolt_L", "bolt_R"]

    for case, x in ((scene, 13), (read("travel.json"), 10)):
        assert case["positions"] == {"baffle": x}
        moves = [check for check in case["requirements"]["checks"] if check["kind"] == "path"]
        assert {move["right"] for move in moves} == {"bolt_L", "bolt_R"}
        assert all(move["start"] == {"baffle": 18} and move["end"] == case["positions"] for move in moves)

    # Check the optical sample spans both openings at the upstream baffle plane.
    # Actual thickness and obstruction require the posed CAD checks.
    def radius(sample):
        start, end = sample["points_mm"][-2:]
        t = (scene["positions"]["baffle"] - start[0]) / (end[0] - start[0])
        assert 0 < t < 1
        return math.hypot(*(a + t * (b - a) for a, b in zip(start[1:], end[1:], strict=True)))

    assert radius(rays[0]["chief"]) < 1e-10
    assert 2.5 < max(map(radius, rays[0]["pupil"]["rays"])) < 5
    with pytest.raises(FileExistsError):
        create_example(out)
