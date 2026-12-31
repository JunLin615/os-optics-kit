"""Independent imports, continuous geometry and paired mechanics. The optical probe is original."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import math

import pytest

from os_optics_kit import geometry3d as geo, workflow_common as wc
from os_optics_kit.delivery.native import physical_key
from os_optics_kit.study.imaging import dimensions, fields, import_prescription, prepare, task_profile
from os_optics_kit.study.imaging.assemblies import (
    assemble, batch, commit_sealed, sample_id, sealed_batch, shifted, standard,
)
from os_optics_kit.study.imaging.geometry import geometry
from os_optics_kit.study.imaging.prescription import layout
from os_optics_kit.study.imaging.profile import POSITION_LIMITS, check_profile
from tests.workflow_fixtures import ENGINE_MISSING, HAS_ENGINE, ROOT, catalog_available

PROFILES = ROOT / "docs/farema/optics-v0.3.json"
PROBE = ROOT / "docs/farema/optics/probe.json"
VERSION = "2026-10-28.1"
engine = pytest.mark.skipif(not HAS_ENGINE, reason=ENGINE_MISSING)


def fixture():
    doc, catalog = wc.read_json(PROBE), {"version": VERSION}
    return {"project": doc, "key": physical_key(doc, catalog), "catalog": catalog,
            "profile": task_profile(PROFILES, "wide-angle")}


def need_snapshot(version):
    from os_optics import catalog

    if not catalog_available():
        pytest.skip("local public catalog unavailable")
    try:
        catalog.release_bytes(version)
    except catalog.CatalogError:
        pytest.skip(f"documented public snapshot {version} unavailable")


@pytest.mark.parametrize("name,f0,height,stroke,frequency", [
    ("wide-angle", 16, 21.63, 120, 50), ("fast-compact", 4, 2.90, 12, 200), ("compact-telephoto", 300, 21.63, 300, 40)])
def test_provisional_profiles(name, f0, height, stroke, frequency):
    p = task_profile(PROFILES, name)
    points = fields(p)
    assert (p["f0_mm"], p["height_mm"], p["half_stroke_um"], p["frequency_cyc_per_mm"]) == (f0, height, stroke, frequency)
    assert p["temperature_c"] == 20 and p["min_passes"] == 52 and p["pupil_samples"] == [129, 257, 513]
    assert len(points) == 33 and points[0]["direction"] == [0, 0, 1]
    assert [f["azimuth_deg"] for f in points[-4:]] == [0, 90, 180, 270]
    for field in points:
        assert math.isclose(math.hypot(*field["direction"]), 1)
        assert field["theta_rad"] == math.atan(field["r"] * height / f0)
    for changes in ({"f0_mm": True}, {"base_min_mtf": math.nan}, {"incident_weights": [1]}, {"image_sign": 0},
                    {"min_passes": 129}, {"sigma": {}}, {"grid": {**p["grid"], "reference": 100}}):
        with pytest.raises(wc.WorkflowError):
            check_profile({**p, **changes})


@engine
def test_two_importers_and_native_agree_on_all_supported_gates():
    from os_optics.local import json_api
    from os_optics_kit.study.imaging.measurement import evaluate
    from scripts.common_plane_fixture import FIXTURE, SYNTHETIC, measured

    need_snapshot(VERSION)
    p = fixture()["profile"]
    p.update(FIXTURE["profile_overrides"])
    imported = [import_prescription(PROBE.with_suffix(ext), p, VERSION) for ext in (".seq", ".zmx", ".json")]
    # Both importers describe one physical lens. Their model validity ranges remain distinct in
    # the native inputs, so the narrower permission cannot silently authorize another wavelength.
    assert len({d["key"] for d in imported}) == 1
    assert imported[0]["project_hash"] != imported[1]["project_hash"]
    wider = {**p, "wavelengths_nm": [480, *p["wavelengths_nm"][1:]]}
    with pytest.raises(wc.WorkflowError, match="prescription band"):
        prepare(imported[1]["project"], wider, VERSION)
    records = []
    for design in imported:
        doc = design["project"]
        bodies, sensor = layout(doc)
        g = geometry(doc, p)
        assert g["outcome"] == "PASS" and g["clearances"]["air/L2"]["value_mm"] == 2
        assert dimensions(doc) == {"ttl_mm": "25.5", "rear_mm": "18"}
        assert sensor["pose"]["position_mm"] == [0, 0, 26.5]
        assert bodies[1][1]["media"] == ["N-BK7", "F2"]
        assert [float(c) for c in bodies[1][1]["surfaces"][0]["aspheric_coefficients"]] == [
            1e-6, -1e-9, 1e-12, -1e-15, 1e-18, -1e-21, 1e-24]
        lines = doc["components"][0]["source_model"]["spectral_lines"]
        assert [line["wavelength_nm"] for line in lines] == p["wavelengths_nm"]
        assert [line["power_w"] * 1000 for line in lines] == p["incident_weights"]
        first_order = json_api.paraxial_analysis(doc, {"components": ["L1", "L2"], "wavelength_nm": 587.56})
        assert first_order["system"]["efl_mm"] == pytest.approx(22.274863314354427, abs=1e-8)
        # Use identical artificial imaging data to compare every gate independently of the solver.
        result = evaluate(assemble(design), 0, SYNTHETIC, measured)
        assert result["outcome"] == "PASS" and len(result["gates"]) == len(g["gates"]) + 1 + 2 + 33 * 4
        # The importers report different model validity ranges. Both cover the requested wavelengths.
        records.append(([(c["nominal_pose"], {k: v for k, v in m.items() if k != "valid_band_nm"})
                         for c, m in bodies], design["catalog"], sensor, g, doc["system_aperture"], lines,
                        result["gates"], result["min_mtf"], result["limiting"]))
    assert records[0] == records[1] == records[2]
    forged = deepcopy(imported[0]["project"])
    forged["model_materials"][0]["dispersion"]["b"][0] = "1.3"
    with pytest.raises(wc.WorkflowError, match="catalog material"):
        prepare(forged, p, VERSION)
    for extra in ({"absorption_coefficient_per_mm": "0.5"},
                  {"scattering_coefficient_per_mm": "0.25", "anisotropy_g": "0.1"}):
        altered = deepcopy(imported[0]["project"])
        altered["model_materials"][0].update(extra)
        with pytest.raises(wc.WorkflowError, match="catalog material"):
            prepare(altered, p, VERSION)
    vacuum = deepcopy(imported[0]["project"])
    vacuum["environment"]["pressure_pa"] = "0"
    with pytest.raises(wc.WorkflowError, match="positive-pressure air"):
        prepare(vacuum, p, VERSION)
    with pytest.raises(wc.WorkflowError, match="temperature"):
        prepare(imported[0]["project"], {**p, "temperature_c": 21}, VERSION)


@engine
def test_import_losses_do_not_fill_a_second_delivery_slot(tmp_path, monkeypatch):
    from os_optics_kit import tree
    from os_optics_kit.delivery import Portfolio
    from scripts.common_plane_fixture import FIXTURE

    monkeypatch.delenv("DSH_SESSION_ID", raising=False)
    need_snapshot(VERSION)
    profile = {**fixture()["profile"], **FIXTURE["profile_overrides"]}
    imported = import_prescription(PROBE.with_suffix(".seq"), profile, VERSION)
    native = import_prescription(PROBE, profile, VERSION)

    def commit(name, project):
        path = wc.write_json(tmp_path / name, project)
        return tree.commit(path, workspace=tmp_path)["node_id"]

    seed = commit("imported.json", imported["project"])
    portfolio = Portfolio(workspace=tmp_path)
    portfolio.init(seed, capacity=2)
    with pytest.raises(wc.WorkflowError) as error:
        portfolio.add(commit("native.json", native["project"]), expect=0)
    assert error.value.code == "DUPLICATE_PRESCRIPTION"
    assert portfolio.list()["members"][0]["project_hash"] == imported["project_hash"]
    assert imported["project_hash"] != native["project_hash"]
    out = tmp_path / "queue"
    assert portfolio.export(out, projects=True)["projects"] == 1
    exported = wc.read_json(out / "prescriptions" / native["key"] / "project.json")
    assert exported.get("prescription_import_losses") == imported["project"].get("prescription_import_losses")

    moved = deepcopy(imported["project"])
    moved["observations"][0]["pose"]["position_mm"][2] += 0.01
    portfolio.add(commit("moved.json", moved), expect=0)
    assert portfolio.export(tmp_path / "pair", projects=True)["projects"] == 2


@engine
@pytest.mark.parametrize("alias,material", [("PMMA", "PMMA_SULTANOVA2009"), ("E48R", "ZEONEX-E48R_SULTANOVA2009")])
def test_permitted_polymer_from_extended_snapshot(tmp_path, alias, material):
    version = "2026-12-03.1"
    need_snapshot(version)
    path = tmp_path / "polymer.zmx"
    path.write_text(PROBE.with_suffix(".zmx").read_text().replace("GLAS N-BK7", "GLAS " + alias))
    design = import_prescription(path, fixture()["profile"], version)
    assert material in design["catalog"]["materials"]
    assert geometry(design["project"], design["profile"])["outcome"] == "PASS"


def test_draw_keys_pair_across_order_workers_and_missing_components(tmp_path):
    design = fixture()
    p = design["profile"]
    table = batch(p, "development", "first", 7)
    assert table["count"] == 32
    expected = [assemble(design, table, i) for i in range(5)]
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda i: assemble(design, table, i), reversed(range(5)))) == expected[::-1]
    variant = deepcopy(design)
    variant["project"]["components"].reverse()
    variant["project"]["optical_models"].reverse()
    assert assemble(variant, table, 0)["errors"] == expected[0]["errors"]
    # Remove the first group and keep its slot empty. The second group's variates must not move.
    variant["project"]["components"] = [c for c in variant["project"]["components"] if c["instance_id"] != "L1"]
    variant["key"] = physical_key(variant["project"], variant["catalog"])
    other = assemble(variant, table, 0, ordinals={"L2": 2})
    assert other["sample_id"] == expected[0]["sample_id"] and other["assembly_sha256"] != expected[0]["assembly_sha256"]
    assert other["errors"] == [e for e in expected[0]["errors"] if e["ordinal"] != 1]
    path = tmp_path / "evaluator.json"
    commitment = commit_sealed(p, "first", path, [7])
    sealed = sealed_batch(p, wc.read_json(path), commitment["commitment_sha256"])
    assert sealed["count"] == 128
    assert len({assemble(design, b, 0)["sample_id"] for b in (table, batch(p, "validation", "first", 7),
                                                             batch(p, "search", "first", 7, count=1), sealed)}) == 4
    with pytest.raises(wc.WorkflowError):
        commit_sealed(p, "first", path, [7])
    with pytest.raises(wc.WorkflowError):
        sealed_batch(p, {**wc.read_json(path), "seed": 7}, commitment["commitment_sha256"])
    with pytest.raises(wc.WorkflowError):
        batch(p, "sealed", "first", 7)
    with pytest.raises(wc.WorkflowError):
        assemble(design, table, 32)
    with pytest.raises(wc.WorkflowError):
        assemble(design, {**table, "profile_sha256": "1" * 64}, 0)


def stop_at_first_vertex():
    d = fixture()
    stop, lens = d["project"]["components"][1:3]
    assert stop["instance_id"] == "STOP" and lens["instance_id"] == "L1"
    stop["nominal_pose"]["position_mm"] = list(lens["nominal_pose"]["position_mm"])
    d["key"] = physical_key(d["project"], d["catalog"])
    return d


@engine
def test_a_stop_at_the_first_vertex_never_fails_for_its_order_alone():
    d = stop_at_first_vertex()
    table = batch(d["profile"], "development", "front-stop", 1)
    before = []
    for unit in range(12):
        a = assemble(d, table, unit)
        stop, lens = (c["nominal_pose"]["position_mm"][2] for c in a["project"]["components"][1:3])
        before.append(stop > lens)
        assert a["order"] == ["STOP", "L1", "L2"]
        result = geometry(a["project"], d["profile"], order=a["order"])
        assert result["gates"]["order"] == "PASS" and result["outcome"] == "PASS"
    assert any(before) and not all(before)
    # Refracting groups that pass each other remain a failure.
    assert geometry(a["project"], d["profile"], order=["STOP", "L2", "L1"])["gates"]["order"] == "FAIL"


def test_component_list_order_never_selects_the_side_of_a_coincident_stop():
    d = stop_at_first_vertex()
    swapped = deepcopy(d)
    parts = swapped["project"]["components"]
    parts[1], parts[2] = parts[2], parts[1]
    swapped["key"] = physical_key(swapped["project"], swapped["catalog"])
    assert swapped["key"] == d["key"]
    table = batch(d["profile"], "development", "front-stop", 1)
    for unit in range(4):
        a, b = (assemble(x, table, unit) for x in (d, swapped))
        assert a["order"] == b["order"] and a["errors"] == b["errors"]
        assert (a["ttl_mm"], a["rear_mm"]) == (b["ttl_mm"], b["rear_mm"])
        assert {c["instance_id"]: c["nominal_pose"] for c in a["project"]["components"]} == {
            c["instance_id"]: c["nominal_pose"] for c in b["project"]["components"]}


def test_conditioned_gaussian_is_neither_clamped_nor_rescaled():
    from statistics import NormalDist

    t = batch(fixture()["profile"], "search", "test", 99, count=2048)
    z = [standard(sample_id(t, i), "tilt_rad", 1, 0, "x") for i in range(2048)]
    assert -3 < min(z) < -2.6 < 2.6 < max(z) < 3
    assert abs(sum(z) / len(z)) < 0.06
    normal = NormalDist()
    for i in range(10):
        key = [sample_id(t, i), "tilt_rad", 1, 0, "x"]
        u = (int(wc.canonical_digest(key)[:13], 16) + 0.5) / (1 << 52)
        assert (normal.cdf(z[i]) - normal.cdf(-3)) / (normal.cdf(3) - normal.cdf(-3)) == pytest.approx(u, abs=1e-15)


@engine
def test_signed_shared_curvature_absolute_sensor_and_tilted_clearance():
    from os_optics.local import json_api

    design = fixture()
    p = design["profile"]
    nominal = assemble(design)
    assert shifted(nominal, 0.01)["observations"][0]["pose"]["position_mm"][2] == 26.51
    unit = assemble(design, batch(p, "development", "first", 7), 0)
    errors = {(e["error"], e["ordinal"], e["member"], e["axis"]): e["delta"] for e in unit["errors"]}
    assert len(errors) == len(unit["errors"]) == 18
    assert len([k for k in errors if k[0] == "radius_fraction"]) == 4
    assert len([k for k in errors if k[0] == "air_mm"]) == 2
    doc = unit["project"]
    assert json_api.check_project(doc)["ok"]
    bodies, sensor = layout(doc)
    doublet = bodies[1][1]["surfaces"]
    assert float(doublet[1]["radius_mm"]) == pytest.approx(-25 * (1 + errors["radius_fraction", 1, 2, "r"]))
    dt = sum(errors["thickness_mm", 1, i, "z"] for i in (1, 2))
    assert float(doublet[-1]["vertex_z_mm"]) == pytest.approx(3.5 + dt)
    z = bodies[2][0]["nominal_pose"]["position_mm"][2]
    assert z == pytest.approx(6.5 + dt + sum(errors["air_mm", i, 0, "z"] for i in (0, 1)))
    assert sensor["pose"]["position_mm"][2] == pytest.approx(26.5 + errors["sensor_mm", 0, 0, "z"])
    for i in (1, 2):
        pose = bodies[i][0]["nominal_pose"]
        assert pose["position_mm"][:2] == [errors["decenter_mm", i, 0, a] for a in "xy"]
        assert all(pose["quaternion_wxyz"])
    moved = shifted(unit, .12)
    assert moved["components"] == doc["components"]
    assert geometry(doc, p)["clearances"]["air/L2"]["method"] == "SEPARATING_PLANES"
    for length, value in dimensions(moved).items():
        assert float(value) - float(unit[length]) == pytest.approx(.12, abs=1e-13)
    assert dimensions(design["project"]) == {"ttl_mm": "25.5", "rear_mm": "18"}


@engine
def test_a_tilted_pair_of_nested_faces_proves_the_gap_between_them():
    """The Z ranges of two nested faces come closer than the faces do. A tilt must not hide a proven gap."""
    design = fixture()
    p = {**design["profile"], "min_air_mm": 1.9}
    doc = design["project"]
    front, back = (next(m["model"]["surfaces"] for m in doc["optical_models"] if m["model_id"] == "prescription-" + name)
                   for name in ("L1", "L2"))
    front[-1]["radius_mm"] = back[0]["radius_mm"] = "10"
    # Equal spheres 2 mm apart along Z, with rims that reach 0.29 mm behind their vertices.
    doc["components"][-1]["nominal_pose"].update(position_mm=[.01, 0, 6.5], quaternion_wxyz=geo.axis_angle((0, 1, 0), .0004))
    result = geometry(doc, p)
    gap = result["clearances"]["air/L2"]
    assert result["gates"]["air/L2"] == "PASS" and 1.9 < gap["lower_mm"] < 2
    # Without a limit in reach the cheap bound is enough. A limit above the real gap is never proven.
    assert geometry(doc, {**p, "min_air_mm": 1})["clearances"]["air/L2"]["method"] == "SEPARATING_PLANES"
    assert geometry(doc, {**p, "min_air_mm": 2.01})["gates"]["air/L2"] == "UNKNOWN"


@engine
def test_continuous_asphere_rejects_interior_witness_and_engine_finds_overlap():
    design = fixture()
    doc, p = design["project"], design["profile"]
    p["min_glass_mm"] = .5
    front = doc["optical_models"][-1]["model"]["surfaces"][0]
    front["aspheric_coefficients"] = ["0.36", "-0.0625"]
    g = geometry(doc, p)
    assert g["outcome"] == g["gates"]["glass/L2"] == "FAIL"
    wall = g["clearances"]["glass/L2"]
    assert min(wall["centre_mm"], wall["edge_mm"]) > 1.9
    assert wall["value_mm"] == pytest.approx(.18239072, abs=1e-7)
    assert wall["region"] == "INTERIOR" and 1.96 < wall["r_mm"] < 1.97
    # Mechanical overlap independent of the ray solver.
    doc = fixture()["project"]
    doc["components"][-1]["nominal_pose"]["position_mm"][2] = 4.25
    g = geometry(doc, p)
    assert g["gates"]["solids"] == "FAIL"
    assert "OPTICAL_BODIES_OVERLAP" in [i["code"] for i in g["solids"]["issues"]]
    assert g["rear_mm"] == "20.25"
    doc = fixture()["project"]
    doc["observations"][0]["pose"]["position_mm"][2] = 20.5
    p["min_air_mm"] = 2
    assert geometry(doc, p)["outcome"] == "PASS"  # two exact equalities
    p["min_air_mm"] = 2.0001
    assert geometry(doc, p)["gates"]["air/L2"] == "FAIL"
    doc["components"][-1]["nominal_pose"]["position_mm"][2] = 6.6
    p["min_air_mm"] = 2.1
    assert geometry(doc, p)["gates"]["air/L2"] == "PASS"
    del doc["components"][1]
    with pytest.raises(wc.WorkflowError, match="aperture stop"):
        layout(doc)


@engine
def test_air_and_detector_interior_clearances_cannot_be_replaced_by_vertex_gaps():
    d = fixture()
    doc, p = d["project"], d["profile"]
    # The first group's back is flat. Its axial air gap and edge both exceed 1.9 mm.
    del doc["optical_models"][1]["model"]["surfaces"][-1]["radius_mm"]
    doc["optical_models"][2]["model"]["surfaces"][0].update(
        radius_mm="-40", aspheric_coefficients=["-0.36", "0.0625"])
    p["min_air_mm"] = .5
    g = geometry(doc, p)
    air = g["clearances"]["air/L2"]
    assert g["gates"]["air/L2"] == "FAIL" and air["region"] == "INTERIOR"
    assert air["value_mm"] == pytest.approx(.18239072, abs=1e-7)
    doc = fixture()["project"]
    doc["observations"][0]["pose"]["position_mm"][2] = 21.5
    doc["optical_models"][2]["model"]["surfaces"][-1].update(
        radius_mm="40", aspheric_coefficients=["0.36", "-0.0625"])
    g = geometry(doc, p)
    rear = g["clearances"]["rear_surface"]
    assert g["gates"]["rear"] == "PASS" and g["rear_mm"] == "13"
    assert g["gates"]["rear_surface"] == g["outcome"] == "FAIL" and rear["region"] == "INTERIOR"
    assert rear["value_mm"] == pytest.approx(11.18239072, abs=1e-7)


@pytest.mark.parametrize("extra", [{"sag": {}}, {"cylinder_axis": "X"}, {"linear_sag_coefficient": "0.001"},
                                    {"aspheric_coefficients": ["0"] * 8}])
def test_unsupported_surface_never_enters_the_radial_checker(extra):
    doc = fixture()["project"]
    doc["optical_models"][-1]["model"]["surfaces"][0].update(extra)
    with pytest.raises(wc.WorkflowError) as exc:
        layout(doc)
    assert exc.value.code == "IMAGING_UNSUPPORTED"

@engine
def test_attachment_is_local_to_the_component_and_a_named_iris_is_only_one_stop():
    from os_optics import local
    from os_optics_kit.delivery.native import anonymous_project, checked

    need_snapshot(VERSION)
    p = fixture()["profile"]
    doc = wc.read_json(PROBE)
    doc["observations"][0]["device_instance_id"] = "L2"
    native = local.load_project(checked(doc)[0]["project"])
    assert native.observation_design_pose(native.observations[0]).position_mm[2] == 33
    with pytest.raises(wc.WorkflowError, match="fixed planar") as error:
        prepare(doc, p, VERSION)
    assert error.value.code == "IMAGING_UNSUPPORTED"
    with pytest.raises(wc.WorkflowError, match="attached detectors"):
        anonymous_project(doc)
    swapped = deepcopy(doc)
    swapped["components"][2]["instance_id"], swapped["components"][3]["instance_id"] = "L2", "L1"
    assert physical_key(swapped, None) != physical_key(doc, None)

    doc = wc.read_json(PROBE)
    doc["system_aperture"] = {"kind": "FLOAT_BY_STOP", "stop_surface_id": "STOP/stop",
                              "object_conjugate": "INFINITE", "primary_wavelength_nm": 587.56}
    d = prepare(doc, p, VERSION)
    anonymous = anonymous_project(d["project"])
    assert anonymous["system_aperture"]["stop_surface_id"] == "C1/stop"
    assert prepare(anonymous, p, VERSION)["key"] == d["key"]
    doc["system_aperture"]["stop_surface_id"] = "L1/S1"
    with pytest.raises(wc.WorkflowError, match="aperture stop"):
        layout(doc)


@engine
def test_the_glass_limit_decides_on_the_nominal_lens_and_not_on_its_units():
    """Protocol v0.4: the manufacturing grade follows the nominal prescription. A thickness error of a unit must not
    fail a design exactly at the limit, and a design below the limit stays refused."""
    from os_optics_kit.study.imaging.measurement import evaluate
    from scripts.common_plane_fixture import FIXTURE, SYNTHETIC, measured

    design = fixture()
    design["profile"].update(FIXTURE["profile_overrides"], min_glass_mm=.45)
    surfaces = next(m["model"]["surfaces"] for m in design["project"]["optical_models"]
                    if m["model_id"] == "prescription-L2")
    surfaces[0]["radius_mm"], surfaces[1]["vertex_z_mm"] = "-40", "0.45"  # thinnest on the axis
    design["key"] = physical_key(design["project"], design["catalog"])
    nominal = evaluate(assemble(design), 0, SYNTHETIC, measured)
    assert nominal["gates"]["glass/L2"] == "PASS"
    table = batch(design["profile"], "validation", "glass", 5)
    walls = []
    for unit in range(6):
        row = evaluate(assemble(design, table, unit), 0, SYNTHETIC, measured)
        assert "glass/L2" not in row["gates"] and row["reason"] != "glass/L2"
        assert row["gates"]["solids"] == "PASS" and "air/L2" in row["gates"]
        walls.append(row["geometry"]["clearances"]["glass/L2"]["value_mm"])
    assert min(walls) < .45 < max(walls)
    design["profile"]["min_glass_mm"] = .46
    assert evaluate(assemble(design), 0, SYNTHETIC, measured)["reason"] == "glass/L2"


@engine
def test_a_glass_limit_alone_accepts_no_unit():
    from os_optics_kit.study.imaging.focus import focus, qualify
    from os_optics_kit.study.imaging.measurement import evaluate
    from scripts.common_plane_fixture import FIXTURE, SYNTHETIC, measured

    design = fixture()
    p = design["profile"] = {k: v for k, v in design["profile"].items() if k not in POSITION_LIMITS}
    p.update({k: v for k, v in FIXTURE["profile_overrides"].items() if k not in POSITION_LIMITS}, min_glass_mm=.45,
             samples={**p["samples"], "validation": 3}, min_passes=2)
    table = batch(p, "validation", "glass", 5)

    def results():
        nominal = evaluate(assemble(design), 0, SYNTHETIC, measured)
        return nominal, [focus(assemble(design, table, i), 1, SYNTHETIC, measured) for i in range(3)]

    nominal, units = results()
    assert nominal["outcome"] == "PASS" and {u["outcome"] for u in units} == {"NOT_ASSESSED"}
    with pytest.raises(wc.WorkflowError, match="at least one limit that every unit is judged on"):
        qualify(p, nominal, units, table)
    p["min_air_mm"] = .1
    table = batch(p, "validation", "glass", 5)
    nominal, units = results()
    assert {u["outcome"] for u in units} == {"PASS"} and qualify(p, nominal, units, table)["passed"] == 3
