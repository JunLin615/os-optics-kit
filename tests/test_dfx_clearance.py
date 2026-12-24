"""Thin walls and air gaps as findings (``dfx.clearance``, ``dfx.air_gaps``) on lenses whose minimum is known."""

from __future__ import annotations

import importlib.util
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


def test_a_tilted_neighbour_is_bounded_and_close_up_it_is_unresolved_not_sound():
    def tilted(z):
        second = fx.component("B", "B", z)
        half = math.radians(1.0) / 2
        second["nominal_pose"]["quaternion_wxyz"] = [math.cos(half), math.sin(half), 0.0, 0.0]
        return check([fx.component("A", "A", 0.0), second], [lens("A", None, None), lens("B", None, None)],
                     profile=effective("0.05", "0.05"))

    far = tilted(10.0)
    assert far["status"] == "OK"
    exact = 7.0 - 5 * math.sin(math.radians(1.0))  # B's rim toward A
    assert exact - 1e-6 <= far["minimum_air_gap"]["bound_mm"] <= exact
    near = tilted(3.09)  # the rim clears A's plane by 0.003 mm: positive, below the limit, bounds cannot decide it
    (finding,) = near["findings"]
    assert finding["status"] == "UNRESOLVED" and finding["reasons"][0]["code"] == "BOUNDARY_UNRESOLVED"


def test_a_surface_the_search_does_not_describe_is_unresolved():
    report_ = fx.unsupported_project()
    from os_optics_kit.dfx import clearance

    report = clearance.check(report_)
    assert report["status"] == "UNRESOLVED"
    assert {f["subject"] for f in report["findings"]} >= {"Z1", "TR1", "L1/S2+Z1/S1"}
    assert report["minimum_wall"]["subject"] == "L1"
