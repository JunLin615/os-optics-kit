"""Thin walls and air gaps as findings (``dfx.clearance``, ``dfx.air_gaps``) on lenses whose minimum is known."""

from __future__ import annotations

import importlib.util
import json
import math

import pytest

from os_optics_kit.dfx import profile as pf
from os_optics_kit import workflow_common as wc
from tests import lens_export_fixtures as fx

pytestmark = pytest.mark.skipif(importlib.util.find_spec("os_optics") is None, reason="os_optics is not importable")

R_MIN = math.sqrt(2)


def wall_profile(wall: str, gap: str) -> dict:
    """An inline profile that limits the smallest wall and the smallest air gap (mm)."""

    def rule(rule_id, family, metric):
        return {"rule_id": rule_id, "family": family, "metric": metric, "comparator": ">=", "title": rule_id}

    def limit(limit_id, rule_id, value):
        return {"limit_id": limit_id, "rule_id": rule_id, "value": value, "unit": "mm", "policy": "ADVISORY",
                "basis": "CONVENTION", "source_refs": ["S"]}

    return {"schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "BASE", "profile_id": "shop",
            "profile_version": "1", "status": "PUBLIC_SCREENING", "title": "Shop", "statement": "Test limits.",
            "sources": [{"source_id": "S", "title": "Shop rule", "evidence_type": "CONVENTION"}], "processes": [], "methods": [], "vendor": {"name": None, "site": None},
            "rules": [rule("WALL", "DFM", "min_thickness_mm"), rule("GAP", "DFA", "min_air_gap_mm")],
            "limits": [limit("WALL-1", "WALL", wall), limit("GAP-1", "GAP", gap)]}


def effective(wall: str, gap: str) -> pf.EffectiveProfile:
    document = pf.parse_json(wc.canonical_json(wall_profile(wall, gap)).encode(), "inline")
    return pf.build([pf.Layer(document, "inline", "0")])


def two_surfaces(centre: str) -> dict:
    """Front ``-0.1 min(r^2, 1)`` (flat beyond its own edge at 1), back ``centre - 0.2 r^2 + 0.05 r^4``: for r >= 1 the
    glass is ``centre - 0.1 + 0.05 (r^2 - 2)^2`` thick, smallest at ``r = sqrt(2)`` inside the outline (r = 2)."""

    return fx.sequence("L1", "Interior minimum", [
        fx.surface("S1", "0", clear="1", radius="-5", conic="-1", edge_radius_mm="1"),
        fx.surface("S2", centre, clear="2", radius="-2.5", conic="-1", aspheric_coefficients=["0.05"]),
    ], ["N-BK7"], edge="2")


def lens(model_id: str, front: str | None, back: str | None, *, thickness="3", edge="5", **own) -> dict:
    def face(surface_id, z, radius):
        return fx.surface(surface_id, z, clear="4", radius=radius, **own.get(surface_id, {}))

    return fx.sequence(model_id, model_id, [face("S1", "0", front), face("S2", thickness, back)], ["N-BK7"], edge=edge)


def check(components, models, **options):
    from os_optics_kit.dfx import clearance

    document = fx.project([fx.source(), *components], models, [fx.observation("image", 200.0)])
    return clearance.check(document, **options)


def pair(z: float, first: dict, second: dict, **options):
    return check([fx.component("A", "A", 0.0), fx.component("B", "B", z)], [first, second], **options)


# ------------------------------------------------------------------------------------- the analytic two-surface lens

def one_wall(centre: str, **options):
    return check([fx.component("L1", "L1", 0.0)], [two_surfaces(centre)], **options)


def test_surfaces_that_cross_between_centre_and_edge_are_a_geometry_error():
    report = one_wall("0.09", profile=effective("0.05", "0.05"))
    (finding,) = report["findings"]
    assert report["status"] == finding["status"] == "GEOMETRY_ERROR"
    assert (finding["check"], finding["element_ids"], finding["surface_ids"]) == ("GLASS_WALL", ["L1"], ["S1", "S2"])
    assert finding["minimum_mm"] == pytest.approx(-0.01, abs=1e-12) and finding["unit"] == "mm"
    assert finding["location"]["r_mm"] == pytest.approx(R_MIN, abs=1e-6)
    assert finding["location"]["region"] == "INTERIOR"
    assert finding["centre_mm"] == 0.09 and finding["edge_mm"] == pytest.approx(0.19)  # both look sound


def test_a_wall_thinner_than_centre_and_edge_is_found_and_a_process_limit_stays_its_own_reason():
    plain = one_wall("0.100001")
    (finding,) = plain["findings"]
    assert finding["minimum_mm"] == pytest.approx(1e-6, abs=1e-12)
    assert 0 < finding["bound_mm"] <= finding["minimum_mm"] and finding["tight"]
    assert finding["status"] == "WARNING" and "limits" not in finding and plain["profile"] is None
    assert [r["code"] for r in finding["reasons"]] == ["KNIFE_EDGE"]

    limited = one_wall("0.100001", profile=effective("0.05", "0.05"))
    (finding,) = limited["findings"]
    assert finding["status"] == "LIMIT_NOT_MET"
    assert {r["code"]: r["status"] for r in finding["reasons"]} == {"KNIFE_EDGE": "WARNING", "WALL": "LIMIT_NOT_MET"}
    (row,) = finding["limits"]
    assert row["outcome"] == "ADVISORY" and row["limit"]["value"] == "0.05" and row["limit"]["unit"] == "mm"
    assert limited["profile"]["profile_id"] == "shop"


def test_a_sound_wall_has_no_finding_and_still_states_its_minimum():
    for options in ({}, {"profile": effective("0.05", "0.05")}):
        report = one_wall("0.16", **options)
        assert report["status"] == "OK" and report["findings"] == []
        assert report["minimum_wall"]["minimum_mm"] == pytest.approx(0.06)
        assert report["minimum_wall"]["location"]["r_mm"] == pytest.approx(R_MIN, abs=1e-6)


# ------------------------------------------------------------------------------------- air gaps

def test_the_smallest_air_gap_of_two_components_is_found_at_the_rim():
    # A's concave back (R 20) reaches toward B's flat front: the gap is smallest where the outlines end
    sag = 20 - math.sqrt(400 - 25)
    report = pair(3 + sag + 0.02, lens("A", None, "20"), lens("B", None, None), profile=effective("0.05", "0.05"))
    (finding,) = report["findings"]
    assert finding["check"] == "AIR_GAP" and finding["status"] == "LIMIT_NOT_MET"
    assert finding["element_ids"] == ["A", "B"] and finding["surface_ids"] == ["S2", "S1"]
    assert finding["minimum_mm"] == pytest.approx(0.02, abs=1e-9)
    assert finding["location"] == {"r_mm": 5.0, "region": "RIM"}
    assert report["minimum_air_gap"]["subject"] == finding["subject"] == "A/S2+B/S1"


@pytest.mark.parametrize("quaternion", [[0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]])
def test_a_reversed_lens_is_measured_from_its_facing_surface(quaternion):
    turned = fx.component("B", "B", 10.0)
    turned["nominal_pose"]["quaternion_wxyz"] = quaternion  # B's S2 (vertex at z = 10 - 3) now faces A
    report = check([fx.component("A", "A", 0.0), turned], [lens("A", None, None), lens("B", None, "-20")])
    # S2 is convex toward A: the gap is smallest between the vertices
    gap = report["minimum_air_gap"]
    assert gap["surface_ids"] == ["S2", "S2"] and gap["location"] == {"r_mm": 0.0, "region": "VERTEX"}
    assert gap["minimum_mm"] == pytest.approx(4.0, abs=1e-12)


def test_a_gap_smallest_between_axis_and_rim_is_found():
    first, second = lens("A", None, None, edge="2"), two_surfaces("3")
    second = {**second, "model_id": "B"}
    second["model"]["surfaces"][0].update(  # the analytic profile as a front face: smallest height at r = sqrt(2)
        radius_mm="-2.5", conic="-1", aspheric_coefficients=["0.05"], edge_radius_mm="2", clear_radius_mm="2")
    first["model"]["surfaces"][0]["clear_radius_mm"] = first["model"]["surfaces"][1]["clear_radius_mm"] = "2"
    gap = pair(3.25, first, second)["minimum_air_gap"]
    assert gap["minimum_mm"] == pytest.approx(0.05, abs=1e-12)
    assert gap["location"]["region"] == "INTERIOR" and gap["location"]["r_mm"] == pytest.approx(R_MIN, abs=1e-6)


def test_contact_and_crossing_are_not_a_thin_gap():
    contact = pair(3.0, lens("A", None, None), lens("B", None, None))
    assert contact["findings"][0]["check"] == "AIR_GAP"
    assert "CONTACT" in [r["code"] for r in contact["findings"][0]["reasons"]]
    crossing = pair(3.05, lens("A", None, "20"), lens("B", None, None))
    assert crossing["status"] == "GEOMETRY_ERROR"
    assert "SURFACES_CROSS" in [r["code"] for r in crossing["findings"][0]["reasons"]]


def test_a_cemented_contact_is_listed_apart_and_its_group_has_no_air_gap():
    report = check([fx.component("D1", "D1", 0.0)], [fx.sequence("D1", "Doublet", [
        fx.surface("S1", "0", clear="4", radius="40"), fx.surface("S2", "3", clear="4", radius="-40"),
        fx.surface("S3", "5", clear="4")], ["N-BK7", "F2"], edge="5")])
    assert report["cemented"] == ["D1:G1+D1:G2"] and report["findings"] == []
    assert report["checked"] == {"walls": 2, "air_gaps": 0}


def test_an_air_gap_inside_one_sequence_is_measured():
    report = check([fx.component("P", "P", 0.0)], [fx.sequence("P", "Air spaced", [
        fx.surface("S1", "0", clear="4"), fx.surface("S2", "3", clear="4"), fx.surface("S3", "3.02", clear="4"),
        fx.surface("S4", "6", clear="4")], ["N-BK7", "AIR", "F2"], edge="5")], profile=effective("0.05", "0.05"))
    (finding,) = report["findings"]
    assert finding["subject"] == "P/S2+P/S3" and finding["bound_mm"] == pytest.approx(0.02, abs=1e-9)


def placed(model_id: str, position, axis=(1.0, 0.0, 0.0), degrees: float = 0.0, *, role: str = "lens") -> dict:
    component = fx.component(model_id, model_id, 0.0, role=role)
    half = math.radians(degrees) / 2
    component["nominal_pose"] = {"position_mm": list(position),
                                 "quaternion_wxyz": [math.cos(half), *(math.sin(half) * a for a in axis)]}
    return component


def mirror(model_id: str, *, radius: str = "8", behind: str | None = None) -> dict:
    """A flat mirror (reflecting toward its +Z), with a substrate reaching to ``behind`` when stated."""

    model = fx.sequence(model_id, model_id, [fx.surface("S1", "0", clear=str(float(radius) - 1), traced="REFLECTED")], [], edge=radius)
    model["model"]["approximations"] = ["EDGE_AS_OPAQUE_RIM", "IDEAL_SURFACE_FIGURE", "NOMINAL_PRESCRIPTION",
                                        "TRANSMITTED_LIGHT_NOT_TRACED"]
    model["frame"] = {"nominal_propagation": "REFLECTED_ABOUT_+Z", "optical_axis": "+Z",
                      "origin": "REFLECTING_FACE_CENTER", "reference_axis": "FACE_NORMAL",
                      "symmetry": "ROTATIONAL_ABOUT_LOCAL_Z"}
    if behind is not None:
        model["design_geometry"] = {"kind": "CYLINDER", "diameter_mm": str(2 * float(radius)), "z_min_mm": behind,
                                    "z_max_mm": "0", "status": "NOMINAL"}
    return model


def test_a_tilted_neighbour_is_measured_and_a_limit_on_it_is_decided():
    def tilted(z):
        return check([placed("A", (0, 0, 0)), placed("B", (0, 0, z), degrees=1.0)],
                     [lens("A", None, None), lens("B", None, None)], profile=effective("0.05", "0.05"))

    drop = 5 * math.sin(math.radians(1.0))  # B's rim comes this far toward A
    gap = tilted(10.0)["minimum_air_gap"]
    assert gap["status"] == "OK" and gap["measured"] == "SHORTEST_DISTANCE"
    assert gap["minimum_mm"] == pytest.approx(7.0 - drop, abs=1e-6)
    assert 0 <= gap["uncertainty_mm"] <= 1e-6 and gap["bound_mm"] <= 7.0 - drop
    first, second = gap["points_mm"]
    assert first[2] == pytest.approx(3.0, abs=1e-9) and second[2] == pytest.approx(10.0 - drop, abs=1e-6)
    (finding,) = tilted(3.09)["findings"]  # the rim clears A by 0.003 mm
    assert finding["status"] == "LIMIT_NOT_MET" and finding["subject"] == "A/S2+B/S1"
    assert finding["minimum_mm"] == pytest.approx(0.09 - drop, abs=1e-6)
    (crossing,) = tilted(3.05)["findings"]
    assert crossing["status"] == "GEOMETRY_ERROR"
    assert "BODIES_OVERLAP" in [r["code"] for r in crossing["reasons"]] and crossing["minimum_mm"] == 0


def test_a_gap_below_the_resolution_is_neither_a_contact_nor_a_gap():
    def codes(gap):
        """A's convex back (R 20) inside B's concave front (R 21), 0.1 mm off its axis: ``gap`` apart about 6 degrees
        from the axis."""

        z = 3 - 20 + 21 - math.sqrt((1 - gap) ** 2 - 0.1 ** 2)
        report = check([placed("A", (0, 0, 0)), placed("B", (0.1, 0, z))], [lens("A", None, "-20"), lens("B", "-21", None)])
        assert report["minimum_air_gap"]["minimum_mm"] == pytest.approx(max(gap, 0), abs=1e-8)
        return {r["code"]: r["status"] for f in report["findings"] for r in f["reasons"] if r.get("source") != "ENGINE"}

    assert codes(3e-7) == {"NOT_TIGHT": "UNRESOLVED"}
    assert codes(0.0) == {"CONTACT": "WARNING"}
    assert codes(-3e-7) == {"BODIES_OVERLAP": "GEOMETRY_ERROR"}
    assert codes(3e-5) == {}


def test_a_decentred_neighbour_agrees_with_the_coaxial_measure_as_the_shift_vanishes():
    # A's back is convex (R -20), B's front flat: the gap is at A's vertex, whichever way it is measured
    first, second = lens("A", None, "-20"), lens("B", None, None)
    coaxial = pair(3.25, first, second)["minimum_air_gap"]
    shifted = check([placed("A", (0, 0, 0)), placed("B", (0.5, 0, 3.25))], [first, second])["minimum_air_gap"]
    assert (coaxial["measured"], shifted["measured"]) == ("ALONG_AXIS", "SHORTEST_DISTANCE")
    assert shifted["minimum_mm"] == pytest.approx(coaxial["minimum_mm"], abs=1e-6)
    assert coaxial["points_mm"] == [[0, 0, 3], [0, 0, 3.25]]
    assert shifted["points_mm"][0] == pytest.approx([0, 0, 3], abs=1e-3)


def folded(gap: float, **mirror_options) -> dict:
    """A along +z, a mirror at 45 degrees at z = 20, and B in the arm along +y, its nearest rim ``gap`` from A's wall."""

    return check([placed("A", (0, 0, 5)), placed("M", (0, 0, 20), degrees=135.0, role="mirror"),
                  placed("B", (0, 5 + gap, 20), degrees=-90.0)],
                 [lens("A", None, None), mirror("M", **mirror_options), lens("B", None, None, edge="14")],
                 profile=effective("0.05", "0.05"))


def test_the_closest_optics_of_a_folded_path_are_found_across_its_arms():
    report = folded(0.02, radius="4")
    gap = report["minimum_air_gap"]
    assert gap["subject"] == "A+B" and gap["element_ids"] == ["A", "B"] and gap["surface_ids"] == []
    assert gap["minimum_mm"] == pytest.approx(0.02, abs=1e-6) and gap["status"] == "LIMIT_NOT_MET"
    assert gap["points_mm"][0][1] == pytest.approx(5, abs=1e-6) and gap["points_mm"][1][1] == pytest.approx(5.02, abs=1e-6)
    assert report["checked"]["air_gaps"] == 3 and report["not_measured"] == []


def test_a_mirror_and_its_substrate_are_neighbours():
    # the 45 degree face holds the line (0, y, 20 - y): A's rim (0, 5, 8) is 7 / sqrt(2) from it
    bare = folded(5.0)["minimum_air_gap"]
    assert bare["subject"] in ("A/S2+M/S1", "B/S1+M/S1")
    behind = check([placed("M", (0, 0, 0)), placed("A", (0, 0, -9.0), degrees=2.0)],
                   [mirror("M", behind="-5"), lens("A", None, None)])["minimum_air_gap"]
    assert behind["subject"] == "A/S2+M/substrate"
    c, s = math.cos(math.radians(2)), math.sin(math.radians(2))
    assert behind["minimum_mm"] == pytest.approx(-5 - (-9 + 3 * c + 5 * s), abs=1e-6)


def test_a_coaxial_mirror_is_measured_along_the_axis():
    turned = placed("M", (0, 0, 10), degrees=180.0, role="mirror")
    gap = check([placed("A", (0, 0, 0)), turned], [lens("A", None, "-20"), mirror("M")])["minimum_air_gap"]
    assert gap["measured"] == "ALONG_AXIS" and gap["minimum_mm"] == pytest.approx(7.0, abs=1e-12)


def test_bodies_on_one_axis_are_no_pair_across_a_third():
    report = check([fx.component(i, i, z) for i, z in (("A", 0.0), ("B", 3.5), ("C", 7.0))],
                   [lens(i, None, None) for i in "ABC"])
    assert report["checked"]["air_gaps"] == 2


def test_rims_that_come_close_around_a_smaller_lens_are_found():
    # A and C curve toward each other (R 12, sag s at their rims), B stands between them and reaches to r = 2 only
    s = 12 - math.sqrt(12 ** 2 - 10 ** 2)
    small = lens("B", None, None, thickness="1", edge="2")
    for face in small["model"]["surfaces"]:
        face["clear_radius_mm"] = "1.5"
    report = check([placed("A", (0, 0, 0)), placed("B", (0, 0, 4)), placed("C", (0, 0, 3 + 2 * s + 0.01))],
                   [lens("A", None, "12", edge="10"), small, lens("C", "-12", None, edge="10")],
                   profile=effective("0.05", "0.05"))
    gap = report["minimum_air_gap"]
    assert gap["subject"] == "A+C" and gap["minimum_mm"] == pytest.approx(0.01, abs=1e-6)
    assert gap["status"] == "LIMIT_NOT_MET" and report["checked"]["air_gaps"] == 3


def test_an_overlap_does_not_meet_a_limit_of_zero():
    report = check([placed("A", (0, 0, 0)), placed("B", (0, 0, 3.05), degrees=1.0)],
                   [lens("A", None, None), lens("B", None, None)], profile=effective("0.05", "0"))
    (finding,) = report["findings"]
    assert [r["outcome"] for r in finding["limits"]] == ["NOT_EVALUATED"] and finding["status"] == "GEOMETRY_ERROR"


def test_an_optic_without_a_measured_gap_is_named():
    report = check([placed("A", (0, 0, 0)), placed("STOP", (0, 0, 10), role="aperture")],
                   [lens("A", None, None), fx.stop_model("STOP", "3", "8")])
    assert report["minimum_air_gap"] is None and report["not_measured"] == ["STOP"]


def test_a_surface_the_search_does_not_describe_is_unresolved():
    report_ = fx.unsupported_project()
    from os_optics_kit.dfx import clearance

    report = clearance.check(report_)
    assert report["status"] == "UNRESOLVED"
    assert {f["subject"] for f in report["findings"]} >= {"Z1", "TR1", "L1/S2+Z1/S1"}
    assert report["minimum_wall"]["subject"] == "L1"


# ------------------------------------------------------------------------------------- the command

def test_the_command_prints_the_same_report(tmp_path, capsys):
    from os_optics_kit import dfx_tool
    from os_optics_kit.dfx import clearance

    document = fx.project([fx.source(), placed("A", (0, 0, 0)), placed("B", (0, 0, 3.09), degrees=1.0)],
                          [lens("A", None, None), lens("B", None, None)], [fx.observation("image", 200.0)])
    path = tmp_path / "design.json"
    path.write_text(json.dumps(document))
    assert dfx_tool.main(["geometry", str(path)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] == "REPORTED" and printed["project"]["name"] == "design.json"
    assert printed["geometry"] == json.loads(json.dumps(clearance.check(document)))
    limits = tmp_path / "shop.json"
    limits.write_text(json.dumps(wall_profile("0.05", "0.05")))
    assert dfx_tool.main(["geometry", str(path), "--profile", str(limits)]) == 0
    assert json.loads(capsys.readouterr().out)["geometry"]["status"] == "LIMIT_NOT_MET"
    assert dfx_tool.main(["geometry", str(path), "--process", "X"]) == 4
