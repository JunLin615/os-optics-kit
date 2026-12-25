"""Figures of systems a bench has besides centred lenses: folded, off-axis, pierced and diffractive ones."""
from __future__ import annotations

import base64
import copy
import json
import math
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from os_optics_kit import figure
from tests.test_figure_cli import put
from tests.test_figure_output_browser import download, offline
from tests.test_figure_output_browser import executable as executable  # fixture

CASE = Path(__file__).resolve().parents[1] / "cases"
FOLD = json.loads((CASE / "mirror-alignment" / "project.json").read_text(encoding="utf-8"))


def pose(position, normal):
    """Local +Z along ``normal``, a direction in the XY plane."""
    half = math.atan2(normal[1], normal[0]) / 2
    r = math.sqrt(.5)
    # Rz(angle) after Ry(90 deg)
    return {"position_mm": [float(v) for v in position],
            "quaternion_wxyz": [r * math.cos(half), -r * math.sin(half), r * math.cos(half), r * math.sin(half)]}


def component(name, role, position, normal, **extra):
    return {"instance_id": name, "optical_role": role, "nominal_pose": pose(position, normal),
            "custom_part": {"custom_part_key": name.lower(), "description": name},
            "selected_parameters": [], "retained_dofs": [], **extra}


def source(position, direction, waist=1.0, nm=632.8):
    return component("SRC", "source", position, direction, source_model={
        "model_kind": "GAUSSIAN_BEAM", "wavelength_nm": nm, "power_w": .001, "waist_radius_mm": waist,
        "waist_position_mm": 0.0, "m2": 1.0, "polarization": {"kind": "LINEAR", "angle_deg": 0.0}})


def mirror(model_id, edge=12.7, clear=11.43, **face):
    entry = copy.deepcopy(FOLD["optical_models"][0])
    if "radius_mm" in face:
        entry.pop("design_geometry")
    else:
        entry["design_geometry"]["diameter_mm"] = str(2 * edge)
    entry.update(model_id=model_id, display_name=model_id)
    entry["model"]["edge_radius_mm"] = str(edge)
    entry["model"]["surfaces"][0].update(clear_radius_mm=str(clear), **face)
    return entry


GRATING = {"model_id": "GR", "display_name": "600 lines per mm", "model": {
    "model_kind": "DIFFRACTION_GRATING", "model_version": "1", "mode": "REFLECTION", "status": "DESIGN_BASIS",
    "line_density_per_mm": "600", "orders": [0, 1], "clear_half_widths_mm": ["12.5", "12.5"],
    "edge_half_widths_mm": ["12.5", "12.5"], "grating_vector_angle_deg": "90"}}


def project(components, screen, models):
    position, direction = screen
    return {"schema": "opensci.project", "project_schema_version": "2.0", "components": components, "targets": [],
            "materials": [], "optical_models": models, "model_coatings": FOLD["model_coatings"],
            "observations": [{"observation_id": "screen", "pose": pose(position, direction), "absorbing": True,
                              "medium": "air", "aperture": {"shape": "circle", "radius_mm": 12.0, "obstruction_radius_mm": 0.0,
                                                            "center_offset_mm": [0.0, 0.0]}}]}


def unit(degrees):
    return [math.cos(math.radians(degrees)), math.sin(math.radians(degrees)), 0.0]


def bench():
    """+X, +Y, +X again and then on along +Y: longer in Y than in X."""
    return project(
        [source([0, 0, 0], unit(0), nm=587.722065),
         component("M1", "mirror", [40, 0, 0], unit(135), optical_model_id="FM"),
         component("M2", "mirror", [40, 200, 0], unit(-45), optical_model_id="FM"),
         component("M3", "mirror", [100, 200, 0], unit(135), optical_model_id="FM")],
        ([100, 260, 0], unit(90)), [mirror("FM")])


def drawn(tmp_path, document, *options, name="figure"):
    out = tmp_path / name
    assert figure.main([str(put(tmp_path / f"{name}.json", document)), "--evaluate", "--out", str(out),
                        "--format", "svg", *options]) == 0
    return out


def groups(out, stem="paper"):
    root = ET.parse(out / f"{stem}.svg").getroot()
    return {el.attrib["id"]: el for el in root.iter() if "id" in el.attrib}


def texts(out):
    return ["".join(el.itertext()) for el in ET.parse(out / "paper.svg").getroot().iter()
            if el.tag.endswith("}text")]


def centres(page, count):
    return page.evaluate("""n => Array.from({length:n}, (_, i) => {
        const r = document.getElementById('fig-1-element-'+(i+1)).getBoundingClientRect();
        return [(r.left+r.right)/2, (r.top+r.bottom)/2];
    })""", count)


def test_a_bench_is_drawn_as_seen_from_above(executable, tmp_path):
    """Its longer Y runs across the page. A left turn on the table is a left turn in the figure."""
    src = put(tmp_path / "bench.json", bench())
    out = tmp_path / "editor"
    assert figure.main([str(src), "--evaluate", "--out", str(out), "--format", "html"]) == 0
    with offline(executable, out / "figure.html") as page:
        page.set_viewport_size({"width": 1250, "height": 880})
        a, b, c = centres(page, 3)
        # M1 -> M2 -> M3 turns right on the table (+Y, then +X). The page's y axis points down.
        assert (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) > 0
        assert abs(b[0] - a[0]) > abs(b[1] - a[1])
        page.locator("#lock-frame").check()
        page.locator("#label").fill("first fold")
        page.locator("#label").press("Enter")
        page.locator('[data-label="0"]').drag_to(page.locator("#artboard"), target_position={"x": 240, "y": 65})
        layout = json.loads(download(page, "#save-layout"))
        assert layout["labels"][0]["at"]
        page.locator("#layout-file").set_input_files(put(tmp_path / "saved.json", layout))
        assert json.loads(download(page, "#save-layout")) == layout

        # A layout saved when this cut was still drawn from below: names and frame hold, positions are found again.
        old = {k: v for k, v in layout.items() if k != "vertical"}
        x0, y0, x1, y1 = layout["frame_mm"][0]
        old["frame_mm"] = [[x0, -y1, x1, -y0]]
        page.locator("#layout-file").set_input_files(put(tmp_path / "older.json", old))
        page.locator('[data-label="0"]').filter(has_text="first fold").wait_for()
        restored = json.loads(download(page, "#save-layout"))
        assert restored["labels"][0] == {**layout["labels"][0], "at": None}
        assert restored["frame_mm"][0] == pytest.approx(layout["frame_mm"][0])


def test_the_legend_shows_a_readable_wavelength(executable, tmp_path):
    out = drawn(tmp_path, bench(), "--browser", executable)
    assert "λ = 587.72 nm" in texts(out)


def test_off_axis_curved_mirror_and_grating(executable, tmp_path):
    """Neither a lens nor a flat: the light turns on the drawn faces."""
    model = mirror("CM", radius_mm="-200")
    m1, on = unit(0), unit(180 - 16)
    face = [on[0] - m1[0], on[1] - m1[1]]
    grating = [100 + 90 * on[0], 90 * on[1], 0]
    normal = unit(180 - 16 + 180 + 25)
    tangent = [-normal[1], normal[0]]
    out_t = on[0] * tangent[0] + on[1] * tangent[1]
    zero = [out_t * tangent[0] + math.sqrt(1 - out_t**2) * normal[0],
            out_t * tangent[1] + math.sqrt(1 - out_t**2) * normal[1], 0]
    screen = [grating[0] + 80 * zero[0], grating[1] + 80 * zero[1], 0]
    document = project([source([0, 0, 0], m1), component("M1", "mirror", [100, 0, 0], face, optical_model_id="CM"),
                        component("G1", "other_optical", grating, normal, optical_model_id="GR")],
                       (screen, zero), [model, GRATING])
    out = drawn(tmp_path, document, "--browser", executable)
    assert {"fig-1-element-1", "fig-1-element-2"} <= set(groups(out))
    assert "G1" in texts(out)


def test_pierced_mirror_leaves_its_hole_open(executable, tmp_path):
    """The light goes through the hole of the first mirror and turns on the second."""
    holes = [{"radius_mm": "4", "center_mm": ["0", "0"]}]
    document = project([source([0, 0, 0], unit(0), waist=.8),
                        component("M1", "mirror", [60, 0, 0], unit(180), optical_model_id="HM"),
                        component("M2", "mirror", [120, 0, 0], unit(135), optical_model_id="FM")],
                       ([120, 60, 0], unit(90)), [mirror("HM", 14, 12.7, holes=holes), mirror("FM")])
    out = drawn(tmp_path, document, "--format", "html", name="page")
    with offline(executable, out / "figure.html") as page:
        page.set_viewport_size({"width": 1250, "height": 880})
        inside, solid = page.evaluate("""() => {
            const first = document.getElementById('fig-1-element-1');
            const box = first.getBoundingClientRect(), x = (box.left+box.right)/2, y = (box.top+box.bottom)/2;
            const hit = (px, py) => Array.from(first.querySelectorAll('path')).some(p => {
                const m = p.getScreenCTM().inverse(), q = new DOMPoint(px, py).matrixTransform(m);
                return p.getAttribute('fill') !== 'none' && p.isPointInFill(q);
            });
            return [hit(x, y), hit(x, box.top+box.height*.15)];
        }""")
        assert (inside, solid) == (False, True)


def test_an_obstructed_telescope_shows_its_image_plane(executable, tmp_path):
    """The chief ray ends on the back of the secondary. The light around it is focused on the image."""
    document = project([source([0, 0, 0], unit(0), waist=9),
                        component("M1", "mirror", [200, 0, 0], unit(180), optical_model_id="PM"),
                        component("M2", "mirror", [100, 0, 0], unit(45), optical_model_id="SM")],
                       ([100, 50, 0], unit(90)), [mirror("PM", 14, 12.7, radius_mm="300"), mirror("SM", 6, 5)])
    out = drawn(tmp_path, document, "--browser", executable)
    record = json.loads((out / "manifest.json").read_bytes())["sources"][0]["outputs"][0]
    assert record["omitted"] == [] and "screen" in texts(out)


def test_marker_only_detector_is_named_not_refused(executable, tmp_path):
    """The Engine marks a detector without a declared shape by a cross. There is no body to cut."""
    document = bench()
    document["components"].append(component("DET", "detector", [100, 260, 0], unit(-90)))
    document["observations"][0]["device_instance_id"] = "DET"
    out = drawn(tmp_path, document, "--browser", executable)
    record = json.loads((out / "manifest.json").read_bytes())["sources"][0]["outputs"][0]
    assert record["omitted"] == ["DET"]
    assert "fig-1-element-3" in groups(out) and "fig-1-element-4" not in groups(out)


def _size(scene):
    return sum(len(m[key]) for part in scene["parts"] for m in part["meshes"]
               for key in ("positions", "indices", "normals") if key in m)


def test_facets_away_from_the_section_change_nothing(executable, tmp_path, monkeypatch):
    """A one metre lens has millions of them. The browser gets those the section crosses, for the same drawing."""
    document = json.loads((CASE / "achromatic-imaging" / "project.json").read_text(encoding="utf-8"))
    counts, trim = [], figure._cut_only

    def counted(scene):
        small = trim(scene)
        counts.append((_size(small), _size(scene)))
        return small

    monkeypatch.setattr(figure, "_cut_only", counted)
    less = drawn(tmp_path, document, "--browser", executable, name="less")
    monkeypatch.setattr(figure, "_cut_only", lambda scene: scene)
    full = drawn(tmp_path, document, "--browser", executable, name="full")
    assert counts and all(small < whole / 5 for small, whole in counts)
    assert (less / "paper.svg").read_bytes() == (full / "paper.svg").read_bytes()


def test_a_path_off_the_design_planes_keeps_every_facet():
    """Half a micrometre of drift gives an oblique cut, whose facets lie elsewhere than those of the XY plane."""
    def pack(values, kind):
        return base64.b64encode(np.array(values, kind).tobytes()).decode("ascii")

    def scene(drift):
        # One facet across the plane and one 4 mm above it.
        mesh = {"material": "mirror_face", "indices": pack([0, 1, 2, 3, 4, 5], "<u4"),
                "positions": pack([[40, y, z] for z in (0, 5) for y, z in ((-1, z - 1), (1, z - 1), (0, z + 1))], "<f4")}
        points = [[0, 0, 0], [40, 0, 0], [40, 30, drift]]
        return {"beams": [{"runs": [{"role": "PRIMARY", "points": points}]}],
                "parts": [{"id": "M", "meshes": [mesh]}]}

    flat, drifting = scene(0), scene(.0005)
    assert _size(figure._cut_only(flat)) < _size(flat)
    assert figure._cut_only(drifting) == drifting
