"""Run delivery on real native Projects, including recovery and rejected requests."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest

from os_optics_kit import cli, tree, workflow_common as wc
from os_optics_kit.delivery import Portfolio, replay
from os_optics_kit.delivery import identity
from os_optics_kit.delivery.native import anonymous_project, checked, physical_key
from scripts import delivery_replay
from tests.workflow_fixtures import ENGINE_MISSING, HAS_ENGINE, ROOT

pytestmark = pytest.mark.skipif(not HAS_ENGINE, reason=ENGINE_MISSING)
PROJECT = ROOT / "cases/achromatic-imaging/project.json"


@pytest.fixture(autouse=True)
def outside_a_host(monkeypatch):
    """These tests name their own instances. A session of the host that runs them must not bind them."""
    monkeypatch.delenv("DSH_SESSION_ID", raising=False)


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


def test_ten_slots_in_python_the_command_line_and_a_new_process(tmp_path):
    """A lost halfway design stays at its own cut. An emptied set has no members, an open cut has no evidence yet."""
    example = ROOT / "docs/farema/delivery-v0.4.json"
    runs = {i: delivery_replay.run(tmp_path / i, interface=i, example=example) for i in ("python", "cli")}
    one, other = runs.values()
    assert one["members"] == other["members"] == wc.read_json(example)["expect"]
    assert one["sizes"] == {"0": 1, "10": 0, "50": 10, "100": 10} and one["revision"] == other["revision"] == 16
    assert set(one["members"]["50"]) - set(one["members"]["100"]) == {"halfway"}
    # A new process rebuilds the same view from the files alone, in the workspace and from the export.
    for name, args in (("list", ["list", "--workspace", str(tmp_path / "python/search")]),
                       ("replay", ["replay", str(tmp_path / "python/closed/ledger.json"), "--head", one["head"]])):
        done = subprocess.run([sys.executable, "-m", "os_optics_kit", "node", "portfolio", *args],
                              capture_output=True, text=True, check=True)
        here = (Portfolio(workspace=tmp_path / "python/search").list() if name == "list"
                else replay(wc.read_json(tmp_path / "python/closed/ledger.json")))
        assert json.loads(done.stdout) == json.loads(wc.canonical_json(here))
    keys = [wc.read_json(tmp_path / i / "synthetic-labels.json") for i in runs]
    assert keys[0] == keys[1]


def test_equal_spend_empty_history_authority_and_atomicity(tmp_path):
    first = commit(tmp_path)
    second = commit(tmp_path, 1)
    p = Portfolio(workspace=tmp_path, instance="writer")
    issued = p.init(first, task="a", capacity=1, budget_us=100)
    seed = issued["after"][0]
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


def test_export_keeps_issued_keys_when_the_reader_computes_a_different_key(tmp_path):
    node = commit(tmp_path)
    client = Portfolio(workspace=tmp_path)
    with patch("os_optics_kit.delivery.native.physical_key", return_value="a" * 64):
        client.init(node, capacity=1)
    original = client.path.read_bytes()
    out = tmp_path / "export"
    with pytest.raises(wc.WorkflowError, match="physical key differs") as info:
        client.export(out, projects=True)
    assert info.value.code == "PROJECT_CHANGED"
    assert not out.exists()
    assert client.path.read_bytes() == original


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


def test_the_declared_approximations_belong_to_the_key_because_the_engine_traces_by_them():
    """Only the opaque rim changes what the Engine traces. The key covers the whole declared list, as saved keys do."""
    from os_optics.local import json_api

    project = wc.read_json(ROOT / "docs/farema/optics/probe.json")

    def without(name):
        doc = deepcopy(project)
        for item in doc["optical_models"]:
            if "approximations" in item["model"]:
                item["model"]["approximations"].remove(name)
        return json_api.check_project(doc)["engine_input_hash"], physical_key(doc, None)

    traced, key = json_api.check_project(project)["engine_input_hash"], physical_key(project, None)
    rim, note = without("EDGE_AS_OPAQUE_RIM"), without("IDEAL_SURFACE_FIGURE")
    assert rim[0] != traced and note[0] == traced
    assert len({key, rim[1], note[1]}) == 3


def case(name):
    return wc.read_json(ROOT / f"cases/{name}/project.json")


def renamed(value, names):
    """Replace whole strings, and the parts of a stop reference such as OBJ/L2-S1."""
    if isinstance(value, dict):
        return {k: renamed(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [renamed(v, names) for v in value]
    if isinstance(value, str) and "/" in value:
        part, face = value.split("/", 1)
        member, dash, surface = face.rpartition("-")
        return f"{names.get(part, part)}/{names.get(member, member)}{dash}{surface}"
    return names.get(value, value) if isinstance(value, str) else value


LISTS = ("components", "observations", "optical_models", "model_materials", "model_coatings", "configurations")


def reversed_lists(doc):
    return {k: v[::-1] if k in LISTS else v for k, v in doc.items()}


@pytest.mark.parametrize("name", ["sonnar-telephoto-lens", "achromatic-imaging", "three-group-zoom",
                                  "cylindrical-light-sheet", "midwave-infrared-imager"])
def test_local_names_and_list_order_never_make_a_second_lens(name):
    doc = case(name)
    ids = {item[key] for table, key in zip(LISTS, ("instance_id", "observation_id", "model_id", "material_id",
                                                   "coating_id", "configuration_id")) for item in doc.get(table) or []}
    ids |= {m["member_id"] for u in doc.get("optical_models") or [] for m in u["model"].get("members", [])}
    # Reverse the alphabetical order too: the Engine sorts some of its lists by local ID.
    names = {old: f"Q{len(ids) - i:03}" for i, old in enumerate(sorted(ids))}
    doc["targets"] = []
    alias = reversed_lists(renamed(doc, names))
    for unit in alias.get("optical_models") or []:
        unit["model"].get("members", []).reverse()
    key = physical_key(doc, None)
    assert physical_key(alias, None) == key
    assert physical_key(checked(alias)[0]["project"], None) == key


def test_unused_definitions_and_stated_defaults_do_not_count():
    from os_optics import local

    doc = case("achromatic-imaging")
    key = physical_key(doc, None)
    spare = deepcopy(doc)
    spare["model_materials"].append({**doc["model_materials"][0], "material_id": "SPARE", "valid_band_nm": {
        "min_nm": "500", "max_nm": "600", "status": "SPECIFIED"}})
    spare["optical_models"].append({"model_id": "spare", "model": {
        **doc["optical_models"][0]["model"], "media": ["SPARE", "SPARE"],
        "valid_band_nm": {"min_nm": "500", "max_nm": "600", "status": "SPECIFIED"}}})
    assert checked(spare)[0]["ok"] and physical_key(spare, None) == key
    assert physical_key({**doc, "design_intent": "LAB_ASSEMBLY"}, None) == key
    assert physical_key({**doc, "design_intent": "OPTICAL_SYSTEM"}, None) != key
    bare = {k: v for k, v in doc.items() if k != "environment"}
    default = local.load_project(bare).effective_environment.model_dump(mode="json")
    assert physical_key(bare, None) == physical_key({**bare, "environment": default}, None) != key


def test_physically_different_projects_keep_different_keys():
    doc = case("achromatic-imaging")
    lens = doc["components"][1]
    twin = deepcopy(lens)
    twin.update(instance_id="TWIN")
    twin["nominal_pose"]["position_mm"] = [20.0, 0.0, 0.0]
    doc["components"].append(twin)
    pair = physical_key(doc, None)

    def changed(edit):
        other = deepcopy(doc)
        edit(other)
        return physical_key(other, None)

    def stop(surface):
        aperture = {"kind": "FLOAT_BY_STOP", "object_conjugate": "INFINITE", "primary_wavelength_nm": 587.56,
                    "stop_surface_id": surface}
        return lambda d: d.update(system_aperture=aperture)

    def state(**poses):
        return {"configuration_id": "-".join(poses), "component_poses": [
            {"instance_id": k, "nominal_pose": {**lens["nominal_pose"], "position_mm": [x, 0.0, 0.0]}}
            for k, x in poses.items()]}

    keys = [pair, changed(lambda d: d["components"].pop()),
            changed(lambda d: d["components"][2]["nominal_pose"].update(position_mm=[21.0, 0.0, 0.0])),
            *(changed(stop(s)) for s in ("OBJ/S1", "OBJ/S2", "TWIN/S1")),
            *(changed(lambda d, c=c: d["observations"][0].update(device_instance_id=c)) for c in ("OBJ", "TWIN", "SRC")),
            *(changed(lambda d, s=s: d.update(configurations=s)) for s in (
                [state(OBJ=1.0)], [state(TWIN=1.0)], [state(OBJ=1.0, TWIN=30.0)], [state(OBJ=1.0), state(TWIN=30.0)]))]
    assert len(set(keys)) == len(keys)
    # Coincident sources differ only in what the configurations do to them.
    doc["components"].append({**deepcopy(doc["components"][0]), "instance_id": "SRC2"})
    one = changed(lambda d: d.update(configurations=[state(SRC=-20.0), {**state(SRC=-30.0), "configuration_id": "b"}]))
    both = changed(lambda d: d.update(configurations=[state(SRC=-20.0), state(SRC2=-30.0)]))
    swapped = changed(lambda d: d.update(configurations=[state(SRC2=-20.0), state(SRC=-30.0)]))
    assert one != both == swapped


def test_stop_inside_a_compound_and_the_listed_order_it_depends_on():
    from os_optics.local.system_aperture import system_aperture_analysis

    doc = case("sonnar-telephoto-lens")
    doc["targets"] = []
    doc["system_aperture"] = {"kind": "FLOAT_BY_STOP", "object_conjugate": "INFINITE",
                              "primary_wavelength_nm": 587.56, "stop_surface_id": "SN/L4-S1"}
    key = physical_key(doc, None)
    assert physical_key(renamed(doc, {"SN": "Z", "L4": "A4", "L5": "Z5"}), None) == key
    for other in ("SN/L4-S2", "SN/L3-S1"):
        changed = {**doc, "system_aperture": {**doc["system_aperture"], "stop_surface_id": other}}
        assert physical_key(changed, None) != key
    # The Engine follows the optics in listed order to image a floating stop.
    probe = wc.read_json(ROOT / "docs/farema/optics/probe.json")
    probe["system_aperture"] = {**doc["system_aperture"], "stop_surface_id": "L2/S1"}
    other = reversed_lists(probe)
    source = next(c["instance_id"] for c in probe["components"] if c["optical_role"] == "source")
    pupils = [system_aperture_analysis(d, source_id=source)["entrance_pupil_radius_mm"] for d in (probe, other)]
    assert abs(pupils[0] - pupils[1]) > .1 and physical_key(probe, None) != physical_key(other, None)


def test_key_without_the_engine_and_every_reference_the_engine_declares():
    from os_optics.local import ProjectDocumentV2

    probe = wc.read_json(ROOT / "docs/farema/optics/probe.json")
    key = physical_key(probe, None)
    bare = {k: v for k, v in probe.items() if k != "environment"}
    with patch.dict(sys.modules, {"os_optics": None}):
        assert physical_key(probe, None) == key
        refuse("ENGINE_NOT_INSTALLED", physical_key, bare, None)
    refuse("PROJECT_INCOMPLETE", physical_key, {**probe, "components": [{}]}, None)
    # A new Engine field that names a local object needs a decision here, or renaming would change the key.
    fields = {k for d in ProjectDocumentV2.model_json_schema()["$defs"].values() for k in d.get("properties", {})
              if k.endswith(("_id", "_ids")) or k in ("media", "medium") or k.startswith("medium_")}
    known = {*identity.MEDIA, *identity.PARTS, *identity.COATINGS, "observation_id", "optical_model_id", "model_id",
             "member_id", "configuration_id", "stop_surface_id"}
    outside = {"surface_id", "port_id", "option_id", "target_id", "source_id", "source_id_b", "configuration_ids"}
    assert fields <= known | outside, fields - known - outside


@pytest.mark.parametrize(("kind", "collection", "side"), [
    ("SURFACE_SET", "surfaces", "back_coating_id"), ("FACET_SOLID", "facet_groups", "outside_coating_id"),
])
def test_opposite_mirror_coating_identity_follows_its_definition(kind, collection, side):
    def key(name="BACK", r="0.3", swap=False):
        front, back = (name, "FRONT") if swap else ("FRONT", name)
        face = {"coating_id": front, side: back, "reflective_side": "BOTH"}
        data = {"optical_models": [{"model_id": "mirror", "model": {"model_kind": kind, collection: [face]}}],
                "model_coatings": [{"coating_id": "FRONT", "bands": [{"reflectance": "0.9"}]},
                                   {"coating_id": name, "bands": [{"reflectance": r}]}]}
        return identity._definitions(data, ordered=False)[1]["mirror"]

    assert key() == key(name="RENAMED")
    assert key() != key(r="0.4")
    assert key() != key(swap=True)


def test_manual_overrun_closes_with_the_true_reading_and_cuts_at_the_allowance(tmp_path):
    first, second = commit(tmp_path), commit(tmp_path, 1)
    p = Portfolio(workspace=tmp_path)
    seed = p.init(first, task="manual", capacity=2, budget_us=100)["after"][0]
    both = p.add(second, expect=0, spent_us=60)["after"]
    for spent in (100, 130):
        refuse("SPEND_INVALID", p.remove, seed, expect=1, spent_us=spent)
    refuse("SPEND_INVALID", p.close, expect=1, spent_us=59)
    refuse("SPEND_INVALID", p.close, expect=1)
    assert p.close(expect=1, spent_us=130)["stop"] == "closed"
    p.export(tmp_path / "closed")
    joined = wc.read_json(tmp_path / "closed/membership.json")
    assert (joined["spent_us"], joined["stop_spent"]) == (130, 100)
    assert joined["snapshots"]["50"]["keys"] == [seed] and joined["snapshots"]["100"]["keys"] == both
    assert replay(p.ledger())["snapshots"] == joined["snapshots"]


def test_open_cut_at_the_current_reading_is_not_settled(tmp_path):
    first, second = commit(tmp_path), commit(tmp_path, 1)
    p = Portfolio(workspace=tmp_path)
    seed = p.init(first, capacity=2, budget_us=100)["after"][0]
    both = p.add(second, expect=0, spent_us=50)["after"]
    views = p.snapshot(0, 49, 50)["snapshots"]
    assert views["0"]["keys"] == views["49"]["keys"] == [seed]
    assert views["50"] == {"state": "unknown", "keys": None}
    p.remove(seed, expect=1, spent_us=50)
    p.close(expect=2, spent_us=50)
    assert p.snapshot(50)["snapshots"]["50"]["keys"] == both[1:]


@pytest.mark.parametrize("interface", ["python", "cli"])
def test_editable_set_without_capacity_budget_or_cuts(tmp_path, capsys, interface):
    refs = [commit(tmp_path, x) for x in range(3)]
    p = Portfolio(workspace=tmp_path)

    def run(action, *refs, **options):
        if interface == "python":
            return getattr(p, action)(*refs, **options)
        flags = [str(v) for k, item in options.items() for v in (
            [f"--{k}"] if item is True else [f"--{k}", item])]
        assert cli.main(["node", "portfolio", action, *refs, *flags, "--workspace", str(tmp_path)]) == 0
        return json.loads(capsys.readouterr().out)

    seed = run("init", refs[0])["after"][0]
    run("add", refs[1], expect=0)
    run("remove", seed, expect=1)
    run("add", refs[2], expect=2)
    state = run("list")
    assert len(state["keys"]) == 2 and state["capacity"] is None and state["budget_us"] is None
    out = run("export", out=str(tmp_path / "open"), projects=True)
    assert out["projects"] == 2 and out["snapshots"] == {} and run("snapshot")["snapshots"] == {}
    refuse("BUDGET_MISSING", p.snapshot, 50)
    run("restore", seed, expect=3)
    assert len(run("list")["keys"]) == 3 and run("close", expect=4)["stop"] == "closed"
    view = replay(p.ledger())
    assert len(view["versions"]) == 6 and view["cpu_intervals"] == [] and view["stop_spent"] == 0


def test_budget_and_capacity_are_independent_options(tmp_path):
    refs = [commit(tmp_path / "a", x) for x in range(2)]
    limited = Portfolio(workspace=tmp_path / "a")
    limited.init(refs[0], capacity=1)
    refuse("PORTFOLIO_FULL", limited.add, refs[1], expect=0)
    # A reading can still be recorded, and it still cannot run backwards.
    limited.remove(limited.list()["keys"][0], expect=0, spent_us=10)
    refuse("SPEND_INVALID", limited.add, refs[1], expect=1, spent_us=9)
    refs = [commit(tmp_path / "b", x) for x in range(2)]
    metered = Portfolio(workspace=tmp_path / "b")
    refuse("BUDGET_MISSING", metered.init, refs[0], host="meter", meter="synthetic")
    metered.init(refs[0], budget_us=10)
    refuse("SPEND_INVALID", metered.add, refs[1], expect=0)
    refuse("DELIVERY_OPEN", metered.export, tmp_path / "early")
    assert len(metered.add(refs[1], expect=0, spent_us=1)["after"]) == 2


def test_an_edit_under_a_host_takes_the_reading_of_its_receipts(tmp_path):
    refs = [commit(tmp_path, x) for x in range(2)]
    host, lead = Portfolio(workspace=tmp_path, instance="meter"), Portfolio(workspace=tmp_path, instance="one")
    root = lead.init(refs[0], budget_us=100, host="meter", meter="synthetic")
    decision = lead.event("decision", {"decision": "try"}, causes=(root["id"],))
    sha = "a" * 64
    lead.event("job", {"job": "j", "kind": "optics", "input_sha256": sha}, causes=(decision["id"],))
    seen = lead.list()["spent_us"]

    def receipt(cpu, status):
        host.event("receipt", {"run_id": lead.list()["run_id"], "job": "j", "attempt": 1, "execution": "x", "wall_us": cpu,
                               "input_sha256": sha, "status": status, "verified": True, "started_us": 1, "user_us": cpu,
                               "system_us": 0})

    receipt(30, "running")
    refuse("SPEND_INVALID", lead.add, refs[1], expect=0, spent_us=seen)  # the job ran on after this reading
    added = lead.add(refs[1], expect=0)
    assert added["spent_us"] == 30 and len(added["after"]) == 2
    refuse("REVISION_CHANGED", lead.remove, added["after"][0], expect=0)
    receipt(100, "failed")
    refuse("DELIVERY_CLOSED", lead.remove, added["after"][0], expect=1)  # the budget still ends every edit
    assert replay(lead.ledger())["versions"][-1]["spent"] == 30
