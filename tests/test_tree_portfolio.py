"""Run delivery on real native Projects, including recovery and rejected requests."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from os_optics_kit import tree, workflow_common as wc
from os_optics_kit.delivery import Portfolio, replay
from os_optics_kit.delivery.native import anonymous_project, checked, physical_key
from scripts import delivery_replay
from tests.workflow_fixtures import ENGINE_MISSING, HAS_ENGINE, ROOT

pytestmark = pytest.mark.skipif(not HAS_ENGINE, reason=ENGINE_MISSING)
PROJECT = ROOT / "cases/achromatic-imaging/project.json"


def commit(workspace: Path, delta=0, **kwargs) -> str:
    p = wc.read_json(PROJECT)
    p["observations"][0]["pose"]["position_mm"][0] += delta
    path = wc.write_json(workspace / f"lens-{delta}.json", p)
    return tree.commit(path, workspace=workspace, mark=False, **kwargs)["node_id"]


def refuse(code, fn, *args, **kwargs):
    with pytest.raises(wc.WorkflowError) as info:
        fn(*args, **kwargs)
    assert info.value.code == code, info.value.as_dict()
    return info.value.details


@pytest.mark.parametrize("interface", ["python", "cli"])
def test_full_delivery_without_team(tmp_path, monkeypatch, interface):
    monkeypatch.setenv("OS_OPTICS_FAREMA", '{"team_arch":"off"}')
    result = delivery_replay.run(tmp_path, interface=interface)
    assert result["sizes"] == {"0": 1, "50": 20, "100": 1}
    assert result["projects"] == 22
    assert result["receipts"] == 7 and result["spent_us"] == 700000
    package = tmp_path / "closed"
    ledger = wc.read_json(package / "ledger.json")
    joined = wc.read_json(package / "membership.json")
    assert [e["reason"] for e in ledger["events"] if not e["accepted"]] == ["REVISION_CHANGED"]
    checked_view = replay(ledger, head=result["head"])
    from os_optics_kit.study import study_budget
    budget = study_budget(delivery=ledger)
    assert budget["attempts"] == 7 and budget["remaining_us"] == 300000
    refuse("BAD_ARGUMENT", study_budget, delivery=ledger, receipts=[{}])
    assert checked_view["versions"] == joined["versions"]
    assert checked_view["snapshots"] == joined["snapshots"]
    replacements = [r for r in checked_view["timeline"] if r["action"] == "replace"]
    assert replacements[0]["replaced"] == joined["versions"][0]["keys"][0]
    assert replacements[0]["key"] == replacements[1]["replaced"]
    assert replacements[1]["key"] == checked_view["keys"][0]
    assert set(joined["snapshots"]["50"]["keys"]).isdisjoint(checked_view["keys"])
    assert all("role" not in row and "node_id" not in row for row in joined["versions"])
    for file in (package / "prescriptions").glob("*/project.json"):
        doc = wc.read_json(file)
        assert not doc["targets"] and checked(doc)[0]["ok"]
    assert not list((tmp_path / "search").rglob("team"))


def test_equal_spend_empty_history_authority_and_atomicity(tmp_path):
    first = commit(tmp_path)
    second = commit(tmp_path, 1)
    p = Portfolio(workspace=tmp_path, instance="writer")
    issued = p.init(first, task="a", capacity=1, budget_us=100)
    seed = issued["after"][0]
    other = Portfolio(workspace=tmp_path, instance="someone")
    refuse("DELIVERY_DENIED", other.close, expect=0, spent_us=0)
    refuse("PORTFOLIO_FULL", p.add, second, expect=0, spent_us=0)
    refuse("DUPLICATE_PRESCRIPTION", p.replace, seed, first, expect=0, spent_us=0)
    assert p.list()["revision"] == 0
    assert p.snapshot()["snapshots"]["100"]["state"] == "unknown"
    added = p.replace(seed, second, expect=0, spent_us=0)
    key = added["after"][0]
    removed = p.remove(key, expect=1, spent_us=25)
    assert removed["before"] == [key] and not removed["after"]
    assert p.list()["historical"] == sorted((key, seed))
    refuse("SPEND_INVALID", p.restore, seed, expect=2, spent_us=22)
    refuse("SPEND_INVALID", p.restore, seed, expect=2, spent_us=100)
    refuse("CAUSE_MISSING", p.restore, seed, expect=2, spent_us=50, causes=("e" * 64,))
    restored = p.restore(seed, expect=2, spent_us=50, causes=(added["id"],))
    assert restored["causes"] == [added["id"]]
    p.replace(seed, second, expect=3, spent_us=50)
    p.close(expect=4, spent_us=51)
    refuse("DELIVERY_CLOSED", p.remove, key, expect=5, spent_us=51)
    views = p.snapshot(10, 25, 50, 75, 100)["snapshots"]
    assert views["0"]["keys"] == [seed] and views["10"]["keys"] == [key]
    assert views["25"]["state"] == "empty" and views["25"]["keys"] == []
    assert views["50"]["keys"] == [key] and views["50"]["seq"] != restored["seq"]
    assert views["75"] == views["100"]
    assert all(e["before"] == e["after"] for e in p.ledger()["events"] if not e["accepted"])


def test_stale_concurrent_writers_and_interruption(tmp_path):
    root, a, b = (commit(tmp_path, x) for x in range(3))
    p = Portfolio(workspace=tmp_path)
    seed = p.init(root, task="trial", capacity=1, budget_us=10)["after"][0]

    def worker(ref):
        try:
            Portfolio(workspace=tmp_path).replace(seed, ref, expect=0, spent_us=2)
        except wc.WorkflowError as exc:
            return exc.code
        return "COMMITTED"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(worker, (a, b))) == ["COMMITTED", "REVISION_CHANGED"]
    assert p.list()["revision"] == 1
    before = p.ledger()
    with patch("os.replace", side_effect=KeyboardInterrupt), pytest.raises(KeyboardInterrupt):
        p.close(expect=1, spent_us=3)
    assert p.ledger() == before and p.list()["stop"] is None
    p.close(expect=1, spent_us=3)
    for corrupt in ("gap", "truncate", "previous", "role", "after", "spent_us", "instance", "id"):
        copy = p.ledger()
        if corrupt == "gap":
            del copy["events"][1]
        elif corrupt == "truncate":
            copy["events"].pop()
        else:
            copy["events"][1][corrupt] = "tampered"
        refuse("DELIVERY_CORRUPT", replay, copy)
    refuse("DELIVERY_CORRUPT", replay, p.ledger(), head=before["head"])


def test_unmarked_removed_nodes_ancestry_and_notices_survive_gc(tmp_path):
    notice = tmp_path / "NOTICE"
    notice.write_text("Synthetic attribution", encoding="utf-8")
    original = commit(tmp_path, artifacts=[f"notice={notice}"])
    candidate = commit(tmp_path, 1)
    p = Portfolio(workspace=tmp_path)
    key = p.init(candidate, task="test", capacity=1, budget_us=10)["after"][0]
    p.remove(key, expect=0, spent_us=1)
    tree.set_ref("s1", original, workspace=tmp_path)
    tree.gc(workspace=tmp_path, grace_s=0)
    p.restore(key, expect=1, spent_us=2)
    p.close(expect=2, spent_us=4)
    p.export(tmp_path / "closed", projects=True)
    exported = tmp_path / "closed/prescriptions" / key
    assert (exported / ("notice-" + wc.sha256_file(notice))).read_bytes() == notice.read_bytes()
    assert tree.show(candidate, workspace=tmp_path)["verification"]["ok"]
    stored = tree.open_tree(tmp_path)
    stored.object_path(p.list()["members"][0]["project_hash"]).write_bytes(b"{}")
    refuse("TREE_OBJECT_CORRUPT", p.export, tmp_path / "corrupt")


def test_metadata_aliases_and_physical_identity(tmp_path):
    ref = commit(tmp_path)
    p = Portfolio(workspace=tmp_path)
    key = p.init(ref, task="test", capacity=2, budget_us=9)["after"][0]
    src = wc.read_json(PROJECT)
    src["compute_budget"]["max_paths"] *= 2
    src["targets"] = []
    src["optical_models"][0]["display_name"] = "alternative"
    pose = src["observations"][0]["pose"]
    pose["quaternion_wxyz"] = [-x for x in pose["quaternion_wxyz"]]
    alias = tree.commit(wc.write_json(tmp_path / "other.json", src), workspace=tmp_path)
    refuse("DUPLICATE_PRESCRIPTION", p.add, alias["node_id"], expect=0, spent_us=2)
    base = checked(src)[0]["project"]
    anonymous = anonymous_project(base)
    anonymous["components"].reverse()
    anonymous["model_materials"].reverse()
    assert physical_key(anonymous, None) == key
    for change in ("glass", "radius", "stop", "aperture", "sensor", "configuration"):
        doc = json.loads(json.dumps(base))
        surface = doc["optical_models"][0]["model"]["surfaces"][0]
        if change == "glass":
            doc["model_materials"][0]["dispersion"]["b"][0] = "1.03965"
        elif change == "radius":
            surface["radius_mm"] = "32.732"
        elif change == "stop":
            doc["system_aperture"] = {"kind": "FLOAT_BY_STOP", "object_conjugate": "INFINITE",
                                      "stop_surface_id": "OBJ/S2", "primary_wavelength_nm": 587.56}
        elif change == "aperture":
            surface["clear_radius_mm"] = "2.9"
        elif change == "sensor":
            doc["observations"][0]["pose"]["position_mm"][0] += 1
        else:
            doc["configurations"] = [{"configuration_id": "A", "observation_poses": [
                {"observation_id": "image", "pose": {"position_mm": [77, 0, 0], "quaternion_wxyz": [.5] * 4}}]}]
        assert physical_key(doc, None) != key
    broken = {"components": [], "observations": [], "targets": [], "materials": [],
              "schema": "opensci.project", "project_schema_version": "2.0"}
    refuse("PROJECT_INCOMPLETE", checked, broken)
    refuse("CATALOG_UNPINNED", checked, {"components": [{"product": {}}]})
    with patch.dict(os.environ, DSH_SESSION_ID="bound"):
        refuse("DELIVERY_DENIED", Portfolio, workspace=tmp_path, instance="local")


def test_same_physical_lens_on_two_cuts_keeps_both_lineages(tmp_path):
    first, second = tmp_path / "A", tmp_path / "B"
    first.write_text("Attribution A", encoding="utf-8")
    second.write_text("Attribution B", encoding="utf-8")
    a = commit(tmp_path, artifacts=[f"notice={first}"])
    b = commit(tmp_path, parents=[], artifacts=[f"notice={second}"])
    assert a != b
    client = Portfolio(workspace=tmp_path)
    key = client.init(a, task="reissue", capacity=1, budget_us=10)["after"][0]
    client.remove(key, expect=0, spent_us=2)
    assert client.add(b, expect=1, spent_us=3)["after"] == [key]
    client.close(expect=2, spent_us=4)
    client.export(tmp_path / "combined", projects=True)
    folder = tmp_path / "combined/prescriptions" / key
    assert {p.read_bytes() for p in folder.glob("notice-*")} == {first.read_bytes(), second.read_bytes()}


def test_stop_plate_geometry_survives_model_id_normalization():
    keys = set()
    for half_width in ("0.05", "0.2"):
        doc = wc.read_json(ROOT / "docs/farema/optics/probe.json")
        doc["optical_models"][0]["design_geometry"] = {
            "kind": "CYLINDER", "diameter_mm": "3", "z_min_mm": "-" + half_width,
            "z_max_mm": half_width, "status": "NOMINAL"}
        native = checked(doc)[0]["project"]
        key = physical_key(native, None)
        assert key == physical_key(anonymous_project(native), None)
        keys.add(key)
    assert len(keys) == 2


def test_catalog_fact_provenance_cannot_occupy_a_second_slot(tmp_path):
    original = ROOT / "docs/farema/optics/probe.json"
    project = wc.read_json(original)
    first = tree.commit(original, workspace=tmp_path)["node_id"]
    band = project["optical_models"][1]["model"]["valid_band_nm"]
    assert band["status"] == "DERIVED"
    band["status"] = "SPECIFIED"
    other = tree.commit(wc.write_json(tmp_path / "specified.json", project), workspace=tmp_path)["node_id"]
    assert other != first
    client = Portfolio(workspace=tmp_path)
    issued = client.init(first, task="doublet", capacity=2, budget_us=5)
    refuse("DUPLICATE_PRESCRIPTION", client.add, other, expect=0, spent_us=1)
    band.update(min_nm="486.13", max_nm="656.27")
    narrow = tree.commit(wc.write_json(tmp_path / "narrow.json", project), workspace=tmp_path)["node_id"]
    refuse("DUPLICATE_PRESCRIPTION", client.add, narrow, expect=0, spent_us=1)
    assert client.list()["keys"] == issued["after"]
