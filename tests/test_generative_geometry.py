"""Analytic plane and cemented examples for the spherical camera JSON reader."""

from decimal import Decimal
import hashlib
import json

import pytest

from os_optics_kit._generative_geometry import read_geometry


@pytest.fixture
def lens():
    # Only the rear sphere has power. The d-line focal distance is -R / (n - 1).
    return {
        "focal_length": 100, "f_number": 5, "half_field_deg": 12, "back_focus": 99.99, "layout": "AB |",
        "sequence": [
            {"radius_front": None, "radius_back": None, "thickness": 3, "cemented_to_next": True,
             "glass": "A", "nd": 1.6, "nF": 1.61, "nC": 1.59},
            {"radius_front": None, "radius_back": -50, "thickness": 4, "air_after": 10,
             "glass": "B", "nd": 1.5, "nF": 1.51, "nC": 1.49},
            {"stop": True},
        ],
        "clear_semi_diam_mm": [[14, 13], [13, 12]],
    }


def test_joint_planes_air_and_trailing_stop(tmp_path, lens):
    path = tmp_path / "camera.json"
    path.write_text(json.dumps(lens), encoding="utf-8")
    train = read_geometry(path, scale=1.25)
    assert train.source_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert train.source["back_focus"] == Decimal("99.99")
    assert train.elements[1]["radius_back"] == -50
    assert train.stop_index == 3
    assert [face.element_index for face in train.surfaces] == [0, 1, None, None]
    assert [face.radius_mm for face in train.surfaces] == [None, None, Decimal("-62.50"), None]
    assert [face.semi_diameter_mm for face in train.surfaces] == [17.5, 16.25, 15, None]
    assert [face.thickness_mm for face in train.surfaces] == [3.75, 5, 12.5, 112.5]
    assert train.efl_mm == train.bfl_mm == 125
    assert train.stop_height_ratio == pytest.approx(0.9)


@pytest.mark.parametrize(("change", "problem"), [
    (lambda d: d["sequence"].pop(), "one standalone stop"),
    (lambda d: d["sequence"].append({"stop": True}), "one standalone stop"),
    (lambda d: d["sequence"][-1].update(stop=1), "one standalone stop"),
    (lambda d: d["sequence"][-1].update(radius=10), "unsupported fields.*radius"),
    (lambda d: d["sequence"][0].update(radius_back=30), "cemented.*radius_back"),
    (lambda d: d["sequence"][0].update(air_after=0), "cemented_to_next"),
    (lambda d: d["sequence"][1].update(cemented_to_next=True), "cemented_to_next"),
    (lambda d: d["sequence"][0].update(cemented_to_next="true"), "cemented_to_next"),
    (lambda d: d["sequence"][1].pop("air_after"), "air_after"),
    (lambda d: d["sequence"][0].pop("radius_front"), "null for a plane"),
    (lambda d: d["sequence"][0].update(radius_front=0), "radius_front"),
    (lambda d: d["sequence"][0].update(asph_front=[1, 2]), "unsupported fields.*asph_front"),
    (lambda d: d["sequence"][0].update(glass=""), "glass"),
    (lambda d: d["sequence"][0].update(nd=True), "nd"),
    (lambda d: d["sequence"][0].pop("nF"), "nF"),
    (lambda d: d["sequence"][1].update(radius_back=None), "positive d-line EFL"),
    (lambda d: d["sequence"][1].update(air_after=101), "paraxial focus"),
    (lambda d: d["clear_semi_diam_mm"].pop(), "pair per lens"),
    (lambda d: d["clear_semi_diam_mm"][0].pop(), "front, back"),
    (lambda d: d.update(clear_semi_diam_mm=[[14, 11], [13, 12]]), "cemented.*clear_semi_diam_mm"),
    (lambda d: d.update(clear_semi_diam_mm=[[14, 13], [13, 55]]), "exceeds the sphere"),
    (lambda d: d.update(f_number=-1), "f_number"),
    (lambda d: d.update(half_field_deg=90), "half_field_deg"),
    (lambda d: d.update(units="inch"), "units of mm"),
    (lambda d: d.update(layout="A B |"), "layout conflicts"),
])
def test_ambiguous_or_unsupported_input(tmp_path, lens, change, problem):
    change(lens)
    path = tmp_path / "camera.json"
    path.write_text(json.dumps(lens), encoding="utf-8")
    with pytest.raises(ValueError, match=problem):
        read_geometry(path)


@pytest.mark.parametrize("scale", [0, -1, float("inf"), float("nan"), True])
def test_invalid_scale(tmp_path, scale):
    with pytest.raises(ValueError, match="scale"):
        read_geometry(tmp_path / "camera.json", scale=scale)
