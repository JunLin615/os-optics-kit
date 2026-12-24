"""``os-optics-kit barrel``: a barrel generated around coaxial lenses, and the light it takes, both with the real Engine.

The two-lens bench: two biconvex singlets (outer radius 12.7 mm, clear radius 11.5 mm) at z = 0 and 30 mm, collimated fields
launched into a declared entrance pupil at the first lens, and an image plane at 55 mm."""

from __future__ import annotations

import copy
import importlib.util
import json
import math

import lens_export_fixtures as fx
import pytest

pytest.importorskip("os_optics")

from os_optics_kit import barrel_tool, workflow_common as wc
from os_optics_kit.barrel import compare as compare_module, derive, envelope, wall
from os_optics_kit.cad import mechanics
from os_optics_kit.viewer.snapshot import build_snapshot, resolve_target

WAVELENGTH = 587.5618
RAYS = 48
GLASS_RADIUS = 12.7


def field(name: str, angle_deg: float, *, back: float = 40.0, waist: float = 3.0) -> dict:
    """A collimated field through the first lens's vertex, tilted about X by ``angle_deg``."""

    out = fx.source()
    out["instance_id"] = out["custom_part"]["custom_part_key"] = name
    out["source_model"]["waist_radius_mm"] = waist
    a = math.radians(angle_deg)
    out["nominal_pose"] = {"position_mm": [0.0, -back * math.sin(a), -back * math.cos(a)],
                           "quaternion_wxyz": [math.cos(a / 2), -math.sin(a / 2), 0.0, 0.0]}
    return out


def pupil(diameter: float) -> dict:
    return {"kind": "ENTRANCE_PUPIL_DIAMETER", "value": diameter, "object_conjugate": "INFINITE", "entrance_pupil_z_mm": 0.0,
            "primary_wavelength_nm": WAVELENGTH}


def two_lenses(*sources: dict, aperture: float | None = 12.0) -> dict:
    project = fx.project([*sources, fx.component("L1", "L1", 0.0), fx.component("L2", "L2", 30.0)],
                         [fx.biconvex("L1"), fx.biconvex("L2")], [fx.observation("image", 55.0, 60.0)])
    if aperture is not None:
        project["system_aperture"] = pupil(aperture)
    return project


def with_stop(project: dict) -> dict:
    """An aperture stop of radius 5 mm (plate radius 12 mm) between the lenses."""

    project["optical_models"].append(fx.stop_model("STOP", "5", "12"))
    project["components"].append(fx.component("STOP", "STOP", 17.0, role="aperture"))
    return project


def unit(*sources: dict, aperture: float | None = 12.0) -> dict:
    """The same two lenses as members of one compound unit (envelope radius 13 mm, -0.5 to 36 mm)."""

    objective = {"model_id": "OBJ", "display_name": "Objective", "model": {
        "model_kind": "COMPOUND", "model_version": "1",
        "envelope": {"kind": "CYLINDER", "diameter_mm": "26", "z_min_mm": "-0.5", "z_max_mm": "36", "status": "NOMINAL"},
        "members": [{"member_id": m, "model_id": f"OBJ-{m}", "pose": {"position_mm": [0, 0, z], "quaternion_wxyz": [1, 0, 0, 0]}}
                    for m, z in (("L1", 0.0), ("L2", 30.0))]}}
    project = fx.project([*sources, fx.component("OBJ", "OBJ", 0.0)], [objective, fx.biconvex("OBJ-L1"), fx.biconvex("OBJ-L2")],
                         [fx.observation("image", 55.0, 60.0)])
    if aperture is not None:
        project["system_aperture"] = pupil(aperture)
    return project


def house(project: dict, *lenses: str, **options) -> tuple[dict, dict]:
    configuration = options.pop("configuration", None)
    return derive.generate(project, derive.Options(lenses=lenses or ("L1", "L2"), **{"facet_error": 0.05, **options}),
                           configuration=configuration)


def compared(housed: dict, **options) -> dict[str, dict]:
    """The comparison's only line, per source."""

    report = compare_module.compare(housed, **{"rays": RAYS, **options})
    return {f["source_id"]: f["wavelengths"][0] for f in report["fields"]}


def run(capsys, *argv) -> tuple[int, dict]:
    code = barrel_tool.main([str(a) for a in argv])
    out = capsys.readouterr()
    return code, json.loads(out.out or out.err)


def save(path, document):
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


# ------------------------------------------------------------------------------------------------------ acceptance 1

def test_a_generous_bore_leaves_the_light_unchanged_and_the_source_project_untouched(tmp_path, capsys):
    source = save(tmp_path / "lens.json", two_lenses(field("AXIS", 0), field("F10", 10)))
    before = source.read_bytes()
    housed_path = tmp_path / "housed.json"
    code, made = run(capsys, "generate", source, "--lens", "L1", "--lens", "L2", "--bore-radius", "20", "--facet-error", "0.05",
                     "--out", housed_path, "--report", tmp_path / "barrel.json")
    assert (code, made["status"]) == (0, "GENERATED")
    assert source.read_bytes() == before

    housed, project = json.loads(housed_path.read_text()), json.loads(before)
    assert derive.without(housed, derive.find(housed)) == project
    assert wc.check(derive.without(housed, derive.find(housed)))["engine_input_hash"] == wc.check(project)["engine_input_hash"]

    code, _ = run(capsys, "compare", housed_path, "--project", source, "--rays", RAYS, "--out", tmp_path / "compare.json")
    report = json.loads((tmp_path / "compare.json").read_text())
    assert (code, report["status"]) == (0, "COMPARED")
    for row in report["fields"]:
        line = row["wavelengths"][0]
        assert line["bare_fraction"] > 0.9
        assert line["housed_power_W"] == pytest.approx(line["bare_power_W"], rel=1e-12)
        assert line["lost_fraction"] == pytest.approx(0.0, abs=1e-12)
        assert line["pupil"]["housed"] == line["pupil"]["bare"]
        assert "blocked_by" not in line


# ------------------------------------------------------------------------------------------------------ acceptance 2

def test_a_front_lip_clips_the_off_axis_field_only_and_widening_it_restores_the_light():
    project = two_lenses(field("AXIS", 0), field("F20", 20), aperture=12.0)
    # the lip stands 12 to 11 mm before the pupil: 20 deg moves the 6 mm bundle by 4.4 mm there
    tight = compared(house(project, front_extension=12.0, front_lip=(7.0, 1.0))[0])
    wide = compared(house(project, front_extension=12.0, front_lip=(11.0, 1.0))[0])
    assert tight["AXIS"]["lost_fraction"] == 0.0 and tight["AXIS"]["classes"]["newly_blocked"] == 0
    off = tight["F20"]
    assert off["lost_fraction"] > 0.1
    # the clipped rays are those the geometry says: beyond 7 mm of the axis where they cross the lip's two faces
    shift = [z * math.tan(math.radians(20.0)) for z in (12.0, 11.0)]
    expected = [p for p in _pupil_points(RAYS, 6.0) if max(math.hypot(p[0], p[1] - s) for s in shift) > 7.0]
    assert off["classes"]["newly_blocked"] == len(expected)
    assert {b["part_id"] for b in off["blocked_by"]} == {"BARREL"}
    assert {b["zone"] for b in off["blocked_by"]} <= {"front_face", "front_lip", "front_lip_face"}
    assert sum(b["fraction"] for b in off["blocked_by"]) == pytest.approx(off["lost_fraction"], rel=1e-9)
    assert off["pupil"]["housed"]["y"][0] > off["pupil"]["bare"]["y"][0]  # the side the light comes from is cut
    assert wide["F20"]["lost_fraction"] == 0.0
    assert wide["F20"]["bare_fraction"] == off["bare_fraction"]  # the same bare trace


def _pupil_points(count: int, radius: float) -> list[tuple[float, float]]:
    return [(radius * math.sqrt(s) * math.cos(a), radius * math.sqrt(s) * math.sin(a)) for s, a in compare_module._disc(count)]


# ------------------------------------------------------------------------------------------------------ acceptance 3

@pytest.mark.parametrize("build, lenses", [(two_lenses, ("L1", "L2")), (unit, ("OBJ",))])
def test_a_ray_that_meets_the_wall_between_the_lenses_is_absorbed_there(build, lenses):
    housed, report = house(build(field("F35", 35), aperture=6.0), *lenses)
    line = compared(housed)["F35"]
    between = [b for b in line["blocked_by"] if b["zone"] == "bore"]
    assert between and between[0]["rays"] > 0
    assert 5.0 < between[0]["z_mm"][0] and between[0]["z_mm"][1] < 33.0  # behind the first lens
    # without the barrel these rays passed beside the second lens and still reached the plane
    assert line["classes"]["bypassing_blocked"] > 0
    assert line["housed_fraction"] < line["bare_fraction"]
    if lenses == ("OBJ",):
        assert report["units"][0]["envelope_radius_mm"] == 13.0
        assert [e["element_id"] for e in report["elements"]] == ["OBJ/L1", "OBJ/L2"]


# ------------------------------------------------------------------------------------------------------ acceptance 4

def refusal(project: dict, *lenses: str, **options) -> wc.WorkflowError:
    before = copy.deepcopy(project)
    with pytest.raises(wc.WorkflowError) as caught:
        house(project, *lenses, **options)
    assert project == before
    return caught.value


def test_a_bore_smaller_than_the_glass_is_refused_with_the_radius_it_needs(tmp_path, capsys):
    project = two_lenses(field("AXIS", 0))
    error = refusal(project, bore_radius=((None, 12.0),))  # larger than the clear radius (11.5), smaller than the glass
    assert error.code == "BORE_INSIDE_GLASS" and "12.7" in str(error)
    out = tmp_path / "housed.json"
    code, answer = run(capsys, "generate", save(tmp_path / "p.json", project), "--lens", "L1", "--bore-radius", "12", "--out", out)
    assert (code, answer["error"]["code"]) == (4, "BORE_INSIDE_GLASS") and not out.exists()
    _, report = house(project, bore_radius=((None, GLASS_RADIUS),))
    assert report["dimensions"]["radial_clearance_mm"] == {"L1": 0.0, "L2": 0.0}
    assert "clearance_mm" not in report["assumptions"]


def test_layouts_a_barrel_cannot_house_are_refused():
    decentred = two_lenses(field("AXIS", 0))
    decentred["components"][2]["nominal_pose"]["position_mm"] = [0.5, 0.0, 30.0]
    assert refusal(decentred).code == "LAYOUT_NOT_COAXIAL"
    tilted = two_lenses(field("AXIS", 0))
    tilted["components"][2]["nominal_pose"]["quaternion_wxyz"] = [math.cos(0.01), math.sin(0.01), 0.0, 0.0]
    assert refusal(tilted).code == "LAYOUT_NOT_COAXIAL"
    assert refusal(two_lenses(field("AXIS", 0)), "L9").code == "ELEMENT_NOT_FOUND"
    assert refusal(two_lenses(field("AXIS", 0)), "AXIS").code == "ELEMENT_NOT_FOUND"
    mirrored = two_lenses(field("AXIS", 0))
    mirrored["optical_models"][1]["model"]["surfaces"][1]["traced"] = "REFLECTED"
    assert refusal(mirrored).code in ("LAYOUT_UNSUPPORTED", "PROJECT_INVALID")
    assert refusal(unit(field("AXIS", 0)), "OBJ", baffles=((15.0, 12.0, 1.0),)).code == "RING_MEETS_ELEMENT"
    assert refusal(two_lenses(field("AXIS", 0)), baffles=((2.0, 10.0, 1.0),)).code == "RING_MEETS_ELEMENT"
    assert refusal(two_lenses(field("AXIS", 0)), facet_error=1e-5).code == "FACET_LIMIT"
    zoom = fx.configured_project()
    assert refusal(zoom, "L1", configuration="nowhere").code == "CONFIGURATION_UNKNOWN"


def test_a_part_already_in_the_way_is_refused_by_the_engine_and_an_earlier_housing_is_flagged():
    project = two_lenses(field("AXIS", 0))
    project["optical_models"].append(fx.stop_model("PLATE", "5", "30"))
    project["components"].append(fx.component("PLATE", "PLATE", 17.0, role="aperture"))
    assert refusal(project).code == "PROJECT_REJECTED"  # its rim stands in the wall
    inner, _ = house(two_lenses(field("AXIS", 0)), "L1", back_extension=1.0, name="INNER", facet_error=0.5)
    _, report = house(inner, "L2", front_extension=28.0, bore_radius=((None, 18.0),), name="OUTER", facet_error=0.5)
    assert [w["code"] for w in report["warnings"] if w["element_id"] == "INNER"] == ["EXISTING_HOUSING"]
    assert [w["code"] for w in report["warnings"] if w["element_id"] == "L1"] == ["ELEMENT_NOT_LISTED"]


# ------------------------------------------------------------------------------------------------------ acceptance 5

def test_a_saved_housed_project_is_retraced_with_its_barrel_whatever_a_view_shows(tmp_path):
    housed, _ = house(two_lenses(field("F20", 20)), front_extension=12.0, front_lip=(7.0, 1.0))
    path = save(tmp_path / "housed.json", housed)
    saved = path.read_bytes()
    first = compared(housed)["F20"]
    assert first["classes"]["newly_blocked"] > 0

    # run it and draw the run: a view hides parts of its own scene, never of the Project
    assert wc.run_sample(json.loads(saved), tmp_path / "run")["outcome"] != "ERROR"
    snapshot = build_snapshot(resolve_target(tmp_path / "run" / "run"))
    assert "BARREL" in json.dumps(snapshot.scene_document)

    # both Live scene styles, where this Kit has them
    if importlib.util.find_spec("os_optics_kit.live.scene_style") is not None:
        from os_optics_kit.live import scene_style

        channel = tmp_path / "live"
        for style in ("optical", "bench"):
            scene_style.write_setting(channel, scene_style.design_key(channel, path), style)
            assert compared(json.loads(path.read_text()))["F20"] == first

    assert path.read_bytes() == saved
    assert compared(json.loads((tmp_path / "run" / "project.json").read_text()))["F20"] == first


# ------------------------------------------------------------------------------------------------------ the wall itself

@pytest.mark.parametrize("facet_error", [0.3, 0.05, 0.01])
def test_no_facet_stands_inside_the_stated_bore_and_none_farther_outside_than_stated(facet_error):
    _, report = house(two_lenses(field("AXIS", 0)), style="stepped", bore_radius=(("L2", 14.0),), facet_error=facet_error,
                      front_lip=(9.0, 1.0), baffles=((15.0, 10.0, 0.5),))
    steps = [wall.Step(s["zone"], *s["z_mm"], s["radius_mm"]) for s in report["dimensions"]["bore"]]
    outer, n = report["dimensions"]["outer_radius_mm"], report["geometry"]["facets_around"]
    mesh, zones = wall.build(steps, outer, n)
    assert report["geometry"]["wall_excess_mm"] <= facet_error * 1.01
    seen = set()
    for t, triangle in enumerate(mesh.triangles):
        zone = zones[t // (2 * n)]
        seen.add(zone.name)
        corners = [mesh.vertices[v] for v in triangle]
        assert all(zone.z_mm[0] - 1e-9 <= c[2] <= zone.z_mm[1] + 1e-9 for c in corners)
        if zone.radius_mm[0] == zone.radius_mm[1]:
            nearest = min(math.hypot(*(a + (b - a) * s / 20 for a, b in zip(p[:2], q[:2], strict=True)))
                          for p in corners for q in corners for s in range(21))
            assert nearest >= zone.radius_mm[0]
            assert max(math.hypot(*c[:2]) for c in corners) <= zone.radius_mm[0] + report["geometry"]["wall_excess_mm"]
    assert {"front_lip", "front_lip_face", "baffle_1", "baffle_1_face", "bore_L1", "bore_L2", "outer_wall"} <= seen


def test_neighbouring_bores_of_one_radius_are_one_wall():
    _, report = house(two_lenses(field("AXIS", 0)), style="stepped")
    assert [s["zone"] for s in report["dimensions"]["bore"]] == ["bore_L1+L2"]


def test_the_engine_stops_a_ray_just_outside_the_bore_and_passes_one_just_inside():
    from os_optics.local import trace_system_pupil

    housed, report = house(two_lenses(field("AXIS", 0), aperture=2.0), front_extension=5.0, front_lip=(9.0, 1.0))
    excess = report["geometry"]["wall_excess_mm"]
    angles = [2.0 * math.pi * k / 7 for k in range(7)]
    rays = trace_system_pupil(housed, source_id="AXIS", pupil_coordinates=[
        (r * math.cos(a), r * math.sin(a)) for a in angles for r in (9.0 - 1e-5, 9.0 + excess + 1e-5)])["rays"]
    ends = [r["paths"][0]["termination_surface_id"] or "" for r in rays]
    assert not any(e.startswith("BARREL/") for e in ends[::2])
    assert all(e.startswith("BARREL/") for e in ends[1::2])


def test_dimensions_come_from_the_glass_and_not_from_the_clear_aperture():
    _, report = house(two_lenses(field("AXIS", 0)), clearance=0.25)
    assert [(e["outer_radius_mm"], e["clear_radius_mm"]) for e in report["elements"]] == [(12.7, 11.5)] * 2
    assert report["dimensions"]["bore"][0]["radius_mm"] == pytest.approx(12.95, abs=1e-9)
    assert min(report["dimensions"]["radial_clearance_mm"].values()) >= 0.25 - 1e-9


# ------------------------------------------------------------------------------------------------------ the common launch

def test_a_beam_without_a_declared_pupil_is_sampled_by_its_power_and_does_not_depend_on_where_the_lens_points():
    along_z = two_lenses(field("AXIS", 0, waist=6.0), aperture=None)
    lip = {"front_lip": (4.0, 1.0)}
    line = compared(house(along_z, **lip)[0], rays=100)["AXIS"]
    assert line["housed_fraction"] / line["bare_fraction"] == pytest.approx(1.0 - math.exp(-2.0 * (4.0 / 6.0) ** 2), abs=0.03)
    turned = copy.deepcopy(along_z)
    turn = compare_module._placed(turned, envelope.Frame((3.0, -7.0, 11.0), (0.5, -0.5, 0.5, -0.5)))
    other = compared(house(turn, **lip)[0], rays=100)["AXIS"]
    assert other["classes"] == line["classes"]
    assert other["housed_fraction"] == pytest.approx(line["housed_fraction"], rel=1e-9)


def test_a_stated_beam_diameter_fills_the_opening_a_thin_probe_beam_does_not_test():
    housed, _ = house(two_lenses(field("AXIS", 0, waist=0.5), aperture=None), front_lip=(8.0, 1.0))
    assert compared(housed)["AXIS"]["lost_fraction"] == 0.0
    line = compared(housed, beam_diameter=20.0)["AXIS"]
    outside = sum(math.hypot(*p) > 8.0 for p in _pupil_points(RAYS, 10.0))
    assert line["classes"]["newly_blocked"] == outside > 0
    declared, _ = house(two_lenses(field("AXIS", 0)))
    with pytest.raises(wc.WorkflowError, match="system_aperture"):
        compared(declared, beam_diameter=20.0)


def test_a_pupil_that_follows_the_stop_is_resolved_without_the_barrel_and_used_on_both_sides():
    project = with_stop(two_lenses(field("F20", 20)))
    project["system_aperture"] = {"kind": "FLOAT_BY_STOP", "object_conjugate": "INFINITE", "primary_wavelength_nm": WAVELENGTH,
                                  "stop_surface_id": "STOP/stop"}
    housed, _ = house(project, "L1", "STOP", "L2")
    report = compare_module.compare(housed, rays=RAYS)
    assert report["fields"][0]["launch"]["declared"] == "FLOAT_BY_STOP"
    assert report["status"] == "COMPARED"
    assert housed["system_aperture"] == project["system_aperture"]


def test_a_plane_before_the_last_wall_does_not_hide_what_that_wall_takes():
    project = two_lenses(field("AXIS", 0), aperture=16.0)
    project["observations"] += [fx.observation("within", 36.5, 20.0), fx.observation("between", 18.0, 20.0)]
    ring = {"back_extension": 3.0, "back_lip": (1.0, 1.0)}
    one = compare_module.compare(house(project, **ring)[0], rays=RAYS)
    assert one["fields"][0]["monitors"] == ["image"]  # "within" stands between the last lens and the lip
    assert one["fields"][0]["wavelengths"][0]["lost_fraction"] > 0.1
    two, _ = house(house(project, "L1", name="FIRST")[0], "L2", name="SECOND", **ring)
    pair = compare_module.compare(two, rays=RAYS)
    assert pair["fields"][0]["monitors"] == ["image"]
    assert pair["fields"][0]["wavelengths"][0]["lost_fraction"] == one["fields"][0]["wavelengths"][0]["lost_fraction"]
    # a plane named by the user is measured where it stands: every ray reached it before the lip
    named = compared(house(project, **ring)[0], monitors=["within"])["AXIS"]
    assert named["lost_fraction"] == 0.0 and "blocked_by" not in named


def test_unpolarized_light_is_counted_ray_by_ray():
    lines = []
    for polarization in ({"kind": "LINEAR", "angle_deg": 0.0}, {"kind": "UNPOLARIZED"}):
        project = two_lenses(field("AXIS", 0))
        project["components"][0]["source_model"]["polarization"] = polarization
        lines.append(compared(house(project, front_lip=(4.0, 1.0))[0])["AXIS"])
    assert lines[0]["classes"] == lines[1]["classes"]
    blocked = [sum(b["rays"] for b in line["blocked_by"]) for line in lines]
    assert blocked[0] == blocked[1] == lines[0]["classes"]["newly_blocked"] > 0
    assert lines[1]["lost_fraction"] == pytest.approx(lines[0]["lost_fraction"], rel=1e-9)


def test_a_diverging_beam_with_a_continuous_spectrum_is_not_taken_for_a_parallel_one():
    project = two_lenses(field("WIDE", 0, waist=0.01), aperture=None)
    model = project["components"][0]["source_model"]
    del model["wavelength_nm"]
    model["spectral_density"] = {"shape": {"kind": "GAUSSIAN", "center_nm": 590.0, "fwhm_nm": 10.0},
                                 "band_nm": [570.0, 610.0], "line_count": 2}
    report = compare_module.compare(house(project)[0], rays=8)
    assert [(f["status"], f["code"]) for f in report["fields"]] == [("UNAVAILABLE", "PUPIL_NOT_DECLARED")]


@pytest.mark.parametrize("facing, lip", [(1.0, "back"), (-1.0, "front")])
def test_light_turned_onto_the_lens_by_a_mirror_is_counted_behind_the_lens(facing, lip):
    """The source shines along +Z and a mirror turns the light towards -X; the lens's own axis is +X (against it) or -X."""

    half = math.sqrt(0.5)
    mirror = fx.sequence("FOLD", "Fold mirror", [fx.surface("S1", "0", clear="20")], [], edge="22")
    mirror["model"]["surfaces"][0]["traced"] = "REFLECTED"
    project = fx.project([field("AXIS", 0), fx.component("FOLD", "FOLD", 0.0, role="mirror"), fx.component("L1", "L1", 0.0)],
                         [mirror, fx.biconvex("L1")], [fx.observation("image", 0.0, 60.0), fx.observation("before", 0.0, 60.0)])
    a = math.radians(135.0) / 2.0  # the mirror's normal: (-1, 0, -1) / sqrt 2
    project["components"][1]["nominal_pose"]["quaternion_wxyz"] = [math.cos(a), 0.0, -math.sin(a), 0.0]
    project["components"][2]["nominal_pose"] = {"position_mm": [-45.0, 0.0, 0.0], "quaternion_wxyz": [half, 0.0, facing * half, 0.0]}
    for plane, x in zip(project["observations"], (-90.0, -30.0), strict=True):
        plane["pose"] = {"position_mm": [x, 0.0, 0.0], "quaternion_wxyz": [half, 0.0, -half, 0.0]}
    project["system_aperture"] = {**pupil(12.0), "entrance_pupil_z_mm": -20.0}
    housed, _ = house(project, "L1", **{f"{lip}_extension": 5.0, f"{lip}_lip": (4.0, 1.0)})
    report = compare_module.compare(housed, rays=RAYS)
    assert report["fields"][0]["monitors"] == ["image"]
    line = report["fields"][0]["wavelengths"][0]
    assert line["classes"]["newly_blocked"] == sum(math.hypot(*p) > 4.0 for p in _pupil_points(RAYS, 6.0))
    assert [b["zone"] for b in line["blocked_by"]] == [f"{lip}_face"]


def test_different_launches_are_never_compared(monkeypatch):
    import os_optics.local as local

    real, calls = local.trace_system_pupil, []

    def shifted(*args, **kwargs):
        answer = real(*args, **kwargs)
        calls.append(1)
        if len(calls) == 2:
            answer["rays"][3]["origin_mm"][0] += 1e-9
        return answer

    monkeypatch.setattr(local, "trace_system_pupil", shifted)
    with pytest.raises(wc.WorkflowError) as caught:
        compared(house(two_lenses(field("AXIS", 0)))[0], rays=8)
    assert caught.value.code == "LAUNCH_MISMATCH"


def test_what_was_not_measured_is_absent_and_not_zero():
    emitter = field("EMITTER", 0)
    emitter["source_model"] = {"model_kind": "EXTENDED_EMITTER", "wavelength_nm": WAVELENGTH, "power_w": 0.1,
                               "emitting_surface": {"shape": "DISC", "diameter_mm": 0.2}, "angular_law": "LAMBERTIAN",
                               "sampling": {"sample_count": 64, "seed": 1}}
    inside = field("INSIDE", 0, back=1.0)
    housed, made = house(two_lenses(field("AXIS", 0), emitter, inside, aperture=None))
    assert "SOURCE_INSIDE_BARREL" in {w["code"] for w in made["warnings"]}
    report = compare_module.compare(housed, rays=8)
    rows = {f["source_id"]: f for f in report["fields"]}
    assert report["status"] == "INCOMPLETE"
    assert rows["AXIS"]["status"] == "COMPARED"
    for name, code in (("EMITTER", "SOURCE_UNSUPPORTED"), ("INSIDE", "LAUNCH_INSIDE_BARREL")):
        assert rows[name]["code"] == code
        assert set(rows[name]) == {"source_id", "status", "code", "message"}


def test_an_unfinished_ray_leaves_the_fractions_out(monkeypatch):
    import os_optics.local as local

    real = local.trace_system_pupil

    def cut_short(*args, **kwargs):
        answer = real(*args, **kwargs)
        answer["rays"][0]["paths"][0]["termination"] = "TRACE_BUDGET"
        return answer

    monkeypatch.setattr(local, "trace_system_pupil", cut_short)
    line = compared(house(two_lenses(field("AXIS", 0)))[0], rays=8)["AXIS"]
    assert line["classes"]["unresolved"] == 1
    assert not {"bare_fraction", "housed_fraction", "lost_fraction"} & set(line)


def test_the_engine_still_behaves_as_the_report_says_of_what_it_leaves_out():
    """When one of these changes, the report's ``unavailable`` list is out of date."""

    from os_optics.local import EvaluationSession, json_api, lower_project
    from os_optics.results import RadiometryError, relative_illumination

    project = with_stop(two_lenses(field("AXIS", 0, waist=6.0), aperture=None))
    housed, _ = house(project, "L1", "STOP", "L2", front_lip=(4.0, 1.0), facet_error=0.5)
    powers = [EvaluationSession().evaluate(p, outputs=("readings",)).result.observations[0].total_power_W for p in (project, housed)]
    assert powers[0] == powers[1]  # though the lip cuts a third of the beam

    illumination = {"radii_mm": [5.0], "spectrum": [(WAVELENGTH, 1.0)], "half_angle_deg": 30.0}
    assert relative_illumination(lower_project(project).request, "image", **illumination)["samples"]
    with pytest.raises(RadiometryError) as caught:
        relative_illumination(lower_project(housed).request, "image", **illumination)
    assert caught.value.code == "RADIOMETRY_OUT_OF_SCOPE"

    imaging = {"schema_version": "1.0", "observation_id": "image", "spectrum": [{"wavelength_nm": WAVELENGTH, "weight": 1.0}],
               "reference_wavelength_nm": WAVELENGTH, "optical_axis": [0, 0, 1], "azimuth_axis": [1, 0, 0],
               "fields": [{"field_id": "F0", "angle_deg": 0.0, "azimuth_deg": 0.0}], "frequencies_cyc_per_mm": [10.0],
               "pupil_samples": [16]}
    areas = [json_api.sensor_imaging(p, imaging)["fields"][0]["traces"][0]["colours"][0]["clear_area_mm2"] for p in (project, housed)]
    assert areas[1] < areas[0]


def test_an_image_f_number_still_resolves_beside_a_barrel():
    from os_optics.local import system_aperture_analysis

    project = two_lenses(field("AXIS", 0))
    project["system_aperture"] = {"kind": "IMAGE_F_NUMBER", "value": 4.0, "object_conjugate": "INFINITE",
                                  "entrance_pupil_z_mm": 0.0, "primary_wavelength_nm": WAVELENGTH}
    housed, _ = house(project, facet_error=0.5)
    radii = [system_aperture_analysis(p, source_id="AXIS")["entrance_pupil_radius_mm"] for p in (project, housed)]
    assert radii[0] == radii[1]


# ------------------------------------------------------------------------------------------------------ regeneration, staleness

def test_generating_again_replaces_the_earlier_barrel():
    first, _ = house(two_lenses(field("AXIS", 0)))
    second, report = house(first, wall=3.0)
    assert report["replaced"] == ["BARREL"]
    assert [b.instance_id for b in derive.find(second)] == ["BARREL"]
    assert second == house(two_lenses(field("AXIS", 0)), wall=3.0)[0]
    renamed, report = house(first, name="TUBE")
    assert report["replaced"] == ["BARREL"] and [b.instance_id for b in derive.find(renamed)] == ["TUBE"]
    assert refusal(two_lenses(field("AXIS", 0)), name="L2").code == "NAME_IN_USE"


def test_a_changed_prescription_or_configuration_makes_the_barrel_stale(tmp_path, capsys):
    source = fx.configured_project()
    housed, report = house(source, "L1", "L2", configuration="far")
    assert report["configuration_id"] == "far"
    barrel = derive.find(housed)[0]
    assert derive.state(housed, barrel, source)["status"] == "CURRENT"

    lens = copy.deepcopy(source)
    next(m for m in lens["optical_models"] if m["model_id"] == "L1")["model"]["surfaces"][0]["radius_mm"] = "51"
    assert [r["code"] for r in derive.state(housed, barrel, lens)["reasons"]] == ["PRESCRIPTION_CHANGED"]

    moved = copy.deepcopy(source)
    moved["configurations"][1]["component_poses"][0]["nominal_pose"]["position_mm"][2] += 1.0
    assert [r["code"] for r in derive.state(housed, barrel, moved)["reasons"]] == ["PRESCRIPTION_CHANGED"]
    moved["configurations"].pop()
    assert [r["code"] for r in derive.state(housed, barrel, moved)["reasons"]] == ["CONFIGURATION_CHANGED"]

    elsewhere = copy.deepcopy(source)
    elsewhere["observations"][0]["pose"]["position_mm"][2] += 1.0
    answer = derive.state(housed, barrel, elsewhere)
    assert (answer["status"], answer["source_changed_elsewhere"]) == ("CURRENT", True)

    edited = copy.deepcopy(housed)
    next(c for c in edited["components"] if c["instance_id"] == "L2")["nominal_pose"]["position_mm"][2] += 0.25
    path = save(tmp_path / "housed.json", edited)
    code, answer = run(capsys, "check", path)
    assert (code, answer["status"]) == (2, "STALE")
    code, answer = run(capsys, "compare", path, "--out", tmp_path / "c.json")
    assert (code, answer["error"]["code"]) == (4, "BARREL_STALE") and not (tmp_path / "c.json").exists()

    shifted = copy.deepcopy(housed)
    next(c for c in shifted["components"] if c["instance_id"] == "BARREL")["nominal_pose"]["position_mm"][2] += 0.25
    assert [r["code"] for r in derive.state(shifted, barrel)["reasons"]] == ["BARREL_EDITED"]


def test_the_opaque_material_is_the_cad_importers():
    housed, _ = house(two_lenses(field("AXIS", 0)))
    assert mechanics.opaque_material() in housed["model_materials"]
