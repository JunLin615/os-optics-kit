"""Figures of systems a bench has besides centred lenses: folded, off-axis, pierced and diffractive ones."""
from __future__ import annotations

import base64
import copy
import json
import math
from pathlib import Path
import shlex
from xml.etree import ElementTree as ET

import pytest

from os_optics_kit import cli, figure
from tests import lens_export_fixtures as lenses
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
    np = pytest.importorskip("numpy")  # the cut is computed with numpy, installed with os-optics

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


def strokes(out, group):
    """Colour, dash pattern, dash offset and points of each line in a group of the drawing."""
    return [(el.get("stroke"), el.get("stroke-dasharray"), el.get("stroke-dashoffset"), el.get("d"))
            for el in groups(out)[group].iter() if el.tag.endswith("}path") and el.get("fill") == "none"]


def test_wavelengths_on_one_path_all_show(executable, tmp_path):
    """The wavelengths of an achromat share their path. Drawn over one another only the last colour was visible."""
    document = json.loads((CASE / "achromatic-imaging" / "project.json").read_text(encoding="utf-8"))
    out = drawn(tmp_path, document, "--wavelength-nm", "all", "--browser", executable)
    wave_colours = {line[0] for i in (1, 2, 3) for line in strokes(out, f"fig-1-fan-{i}")}
    assert len(wave_colours) == 3
    chief = [line for line in strokes(out, "fig-1-trace") if line[1] and line[0] in wave_colours]
    by_path = {}
    for colour, _dash, offset, d in chief:
        by_path.setdefault(d, set()).add((colour, offset))
    # On a leg common to all three, each colour has its own turn.
    assert any({c for c, _ in turns} == wave_colours and len({o for _, o in turns}) == 3 for turns in by_path.values())
    # One wavelength alone keeps its solid line.
    single = drawn(tmp_path, document, "--wavelength-nm", "587.5618", "--browser", executable, name="single")
    assert all(dash is None for _c, dash, _o, _d in strokes(single, "fig-1-trace"))


def oblique(name, angle_deg, axis, nm=float(lenses.WAVELENGTH_NM)):
    """A collimated beam through the origin, tilted about X (axis 1) or Y (axis 2)."""
    beam = lenses.source()
    beam["instance_id"] = beam["custom_part"]["custom_part_key"] = name
    beam["source_model"]["wavelength_nm"] = nm
    half = math.radians(angle_deg) / 2
    turn = [math.cos(half), 0.0, 0.0, 0.0]
    turn[axis] = math.sin(half)
    across = math.sin(2 * half) * (1 if axis == 1 else -1)
    position = [0.0, 0.0, -40 * math.cos(2 * half)]
    position[2 - axis] = 40 * across
    beam["nominal_pose"] = {"position_mm": position, "quaternion_wxyz": turn}
    return beam


def doublet(sources):
    return lenses.project([*sources, lenses.component("OBJ", "D1", 0.0)], [lenses.cemented_doublet("D1")],
                          [lenses.observation("image", 95.0, 20.0)])


def test_wavelengths_of_an_oblique_field_all_show_behind_the_lens(executable, tmp_path):
    """There the chief rays part by less than a stroke, and the last colour used to hide the others."""
    waves = [486.1327, 587.5618, 656.2725]
    out = drawn(tmp_path, doublet([oblique(f"F{i}", 6, 1, nm) for i, nm in enumerate(waves)]),
                "--wavelength-nm", "all", "--browser", executable)
    lines = strokes(out, "fig-1-paths")
    legs = {}
    for colour, dash, offset, d in lines:
        assert dash
        start = tuple(round(float(v)) for v in d[1:].split("L")[0].split())
        legs.setdefault(start, set()).add((colour, offset))
    assert len(legs) == 4  # to the lens, through its two glasses and to the image
    assert all(len({c for c, _ in turns}) == len({o for _, o in turns}) == 3 for turns in legs.values())


def test_the_3d_view_named_for_a_system_along_z_can_be_drawn(executable, tmp_path, capsys):
    """Fields across X and Y share no plane, and their axis is the renderer's default up direction."""
    from os_optics.local import run_optical_project

    fields = [oblique(f"F{axis}{'ab'[angle > 0]}", angle, axis) for axis in (1, 2) for angle in (-6, 6)]
    run = tmp_path / "run"
    run_optical_project(doublet(fields), output_dir=run)
    capsys.readouterr()
    assert figure.main([str(run), "--out", str(tmp_path / "none"), "--browser", executable]) == 4
    command = shlex.split(json.loads(capsys.readouterr().err)["error"]["recovery"].partition(": ")[2])
    command[command.index("DIR")] = str(tmp_path / "views")
    assert cli.main([*command[1:], "--html-only"]) == 0


def test_a_system_without_a_section_is_sent_to_the_3d_view(executable, tmp_path, capsys):
    """A periscope turns the light out of the table. The refusal names a command that draws it."""
    from os_optics.local import run_optical_project

    def tilted(name, position, quaternion):
        part = component(name, "mirror", position, unit(0), optical_model_id="FM")
        part["nominal_pose"]["quaternion_wxyz"] = quaternion
        return part

    s, c = math.sin(math.pi / 8), math.cos(math.pi / 8)
    document = project([source([0, 0, 0], unit(0)), tilted("M1", [60, 0, 0], [c, 0, -s, 0]),
                        tilted("M2", [60, 0, 80], [s, -c, 0, 0])], ([60, 60, 80], unit(90)), [mirror("FM")])
    run = tmp_path / "a run"
    run_optical_project(document, output_dir=run)
    capsys.readouterr()
    assert figure.main([str(run), "--out", str(tmp_path / "none"), "--browser", executable]) == 4
    error = json.loads(capsys.readouterr().err)["error"]
    assert error["code"] == "FIGURE_FAILED" and "Page.evaluate" not in error["message"]
    command = shlex.split(error["recovery"].partition(": ")[2])
    assert command[:3] == ["os-optics-kit", "render", run.as_posix()]
    command[command.index("DIR")] = str(tmp_path / "views")
    assert cli.main([*command[1:], "--html-only"]) == 0


def train(names, step, start):
    """Lenses on one axis along Z."""
    return lenses.project([lenses.source(start)] + [lenses.component(n, "L1", step * i) for i, n in enumerate(names)],
                          [lenses.biconvex()], [lenses.observation("detector", step * len(names))])


def test_names_of_many_elements_are_kept_where_they_fit(executable, tmp_path):
    names = [f"LENS-{i:02d}" for i in range(1, 10)]
    wide = drawn(tmp_path, train(names, 60, -60), "--format", "both", "--editor", "--browser", executable, name="wide")
    assert set(names) <= set(texts(wide))
    with offline(executable, wide / "figure.html") as page:
        assert page.locator("#label").input_value() == names[0]
    tight = drawn(tmp_path, train(names, 9, -30), "--width-mm", "90", "--browser", executable, name="tight")
    assert "L1" in texts(tight) and not set(names) & set(texts(tight))


def test_a_label_moved_by_hand_leaves_the_other_names(executable, tmp_path):
    """The names were given up for numbers as soon as one label lay far from its element or on a ray."""
    names = [f"LENS-{i:02d}" for i in range(1, 10)]
    out = tmp_path / "editor"
    assert figure.main([str(put(tmp_path / "train.json", train(names, 60, -60))), "--evaluate", "--out", str(out),
                        "--format", "html"]) == 0
    with offline(executable, out / "figure.html") as page:
        page.set_viewport_size({"width": 1250, "height": 880})
        page.locator('[data-label="0"]').drag_to(page.locator("#artboard"), target_position={"x": 240, "y": 65})
        assert json.loads(download(page, "#save-layout"))["labels"][0]["at"]
        shown = download(page, "#save-svg").decode()
        assert all(f">{name}</text>" in shown for name in names)


def test_a_pair_names_its_elements_alike(executable, tmp_path):
    """In one section every other lens is low, and its name does not fit between its neighbours."""
    def lens(model_id, half_height, thickness):
        clear = ("9", str(half_height - 1))
        return lenses.sequence(model_id, model_id, [lenses.surface("S1", "0", clear=clear, radius="60"),
                                                    lenses.surface("S2", str(thickness), clear=clear)],
                               ["N-BK7"], edge=("10", str(half_height)))

    names = [f"RELAY-L-{i:02d}" for i in range(1, 10)]
    parts = [lenses.component(name, "LOW", 14 * i + 4.5) if i % 2 else lenses.component(name, "HIGH", 14 * i)
             for i, name in enumerate(names)]
    document = lenses.project([lenses.source(-20), *parts], [lens("HIGH", 10, 11), lens("LOW", 3, 2)],
                              [lenses.observation("detector", 135)])
    out = drawn(tmp_path, document, "--plane", "paired", "--font-percent", "120", "--browser", executable)
    shown = [{"".join(el.itertext()) for el in groups(out)[f"fig-{side}-labels"].iter() if el.tag.endswith("}text")}
             for side in (1, 2)]
    assert shown[0] == shown[1]


def test_a_long_object_space_is_shortened_on_request(executable, tmp_path):
    """The lenses get the width the incoming light took, and the choice stays with the layout and the editor."""
    document = train(["L-A", "L-B", "L-C"], 12, -900)

    def width(out, stem="paper"):
        numbers = [float(v) for el in groups(out, stem)["fig-1-element-1"].iter() if el.get("d")
                   for v in el.get("d").replace("M", " ").replace("L", " ").replace("Z", " ").split()]
        return max(numbers[::2]) - min(numbers[::2])

    whole = drawn(tmp_path, document, "--browser", executable, name="whole")
    out = drawn(tmp_path, document, "--input-mm", "40", "--lock-frame", "--editor", "--browser", executable, name="short")
    assert width(out) > 5 * width(whole)
    layout = json.loads((out / "paper.layout.json").read_bytes())
    assert layout["input_mm"] == 40
    x0, _y0, x1, _y1 = layout["frame_mm"][0]
    assert -40.1 <= x0 < -30 and x1 < 60
    again = drawn(tmp_path, document, "--layout", str(out / "paper.layout.json"), "--browser", executable, name="again")
    assert (again / "paper.svg").read_bytes() == (out / "paper.svg").read_bytes()
    pair = drawn(tmp_path, document, "--input-mm", "40", "--plane", "paired", "--browser", executable, name="pair")
    assert width(pair) > 5 * width(whole)
    with offline(executable, out / "figure.html") as page:
        page.set_viewport_size({"width": 1250, "height": 880})
        assert page.locator("#input-mm").input_value() == "40"
        page.locator("#input-mm").fill("")
        page.locator("#input-mm").press("Enter")
        assert json.loads(download(page, "#save-layout"))["input_mm"] is None
        assert download(page, "#save-svg").decode().endswith((whole / "paper.svg").read_text(encoding="utf-8"))
