"""``os-optics-kit node reproduce REF`` (plan item P5.7): run a node's design again in a private folder and compare
the result with the metrics the node records. Real Engine runs of a small catalog-free Project.

The three answers and their exit codes: REPRODUCED (0), DIFFERENT (1, with the items) and NOT_COMPARABLE (0, with a
reason that says what to do); that nothing is written to the tree; and ``--keep``."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile

import pytest

from os_optics_kit import design_scope
from os_optics_kit.tree import api as tree_api
from tests import tree_fixtures as tf
from tests.workflow_fixtures import HAS_ENGINE

pytestmark = pytest.mark.skipif(not HAS_ENGINE, reason="os-optics (the engine) is not installed")

DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")


@pytest.fixture(autouse=True)
def _unbound(monkeypatch):
    for name in (*DESIGN_ENVS, "OS_OPTICS_KIT_LIVE_AUTO", "OS_OPTICS_KIT_LIVE_CHANNEL"):
        monkeypatch.delenv(name, raising=False)


def _snapshot(root: Path) -> dict[str, str]:
    """Every file under ``root`` (but the lock file, which any reader may touch) with the digest of its bytes."""
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file() and path.name != "lock"}


@pytest.fixture(scope="module")
def tree_ws(tmp_path_factory):
    """A workspace with one requirement and, on solution ``s1``, a node of a real run; then nodes whose metrics come
    from metrics files (a wrong value, another Engine build, a metric that is no target) and one without metrics:
    ``(ws, {name: node id}, the Engine's build id)``."""
    import os

    saved = {name: os.environ.pop(name) for name in DESIGN_ENVS if name in os.environ}
    try:
        ws = tmp_path_factory.mktemp("reproduce") / "ws"
        ws.mkdir()
        design = design_scope.create_requirement(ws, name="Beam expander")["id"]
        design_scope.write_current(ws, design, None)
        project = tf.write_json(ws / "p.json", tf.radius_project(12.5))
        run = tf.run_project(project, ws / "runs" / "r1")
        nodes = {"run": tree_api.commit(project, run=run, message="baseline", workspace=ws)["node_id"]}
        build = tree_api.show(nodes["run"], workspace=ws)["identity"]["engine"]["build_id"]
        facts = tf.project_facts(project)
        recorded = tree_api.show(nodes["run"], workspace=ws)["identity"]["metrics"]["items"]
        spot = next(item for item in recorded if item["id"] == "spot_radius")

        def from_file(name: str, items: list, branch: str, **extra) -> str:
            metrics = tf.metrics_file(ws / f"{name}.metrics.json", facts["hash"], items, **extra)
            return tree_api.commit(project, metrics=metrics, message=name, branch=branch, parents=["none"],
                                   workspace=ws)["node_id"]

        nodes["wrong"] = from_file("wrong", [
            {"id": "spot_radius", "value": spot["value"] * 2, "unit": "mm", "value_kind": "EXACT"},
            {"id": "expanded_radius", "value": 1.5, "unit": "um"},
            {"id": "note", "value": 1.0}], "wrong")
        nodes["close"] = from_file("close", [
            {"id": "spot_radius", "value": spot["value"] * (1 + 1e-12), "unit": "mm", "value_kind": "BOUNDED"}],
            "close")
        nodes["other-build"] = from_file("other-build", [{"id": "spot_radius", "value": 1.0, "unit": "mm"}],
                                         "other-build", engine_build_id="0.0.1+another")
        nodes["no-target"] = from_file("no-target", [{"id": "mass_g", "value": 12.0, "unit": "g"}], "no-target")
        nodes["bare"] = tree_api.commit(project, message="no metrics", branch="bare", parents=["none"],
                                        workspace=ws)["node_id"]
        yield ws, nodes, build
    finally:
        os.environ.update(saved)


def test_a_node_of_a_run_reproduces_and_nothing_is_written(tree_ws):
    ws, nodes, build = tree_ws
    before = _snapshot(ws / ".os-optics")
    temporary = set(Path(tempfile.gettempdir()).glob("os-optics-reproduce-*"))
    found = tree_api.reproduce("s1", workspace=ws)
    assert found["status"] == "REPRODUCED" and found["reason"] is None, found
    assert (found["node_id"], found["label"]) == (nodes["run"], "s1\u00b71")
    assert (found["compared"], found["different"]) == (3, 0)
    assert all(item["same"] and item["rule"] == "exact" and item["difference"] == 0 for item in found["items"])
    assert {item["id"] for item in found["items"]} == {"expanded_radius", "spot_radius", "waist_on_plane"}
    assert found["engine"] == {"build_id": build, "recorded_build_id": build}
    assert found["run"]["exit_code"] in (0, 1, 2, 3)
    assert found["run"]["result_hash"] == found["run"]["recorded_result_hash"] is not None
    assert found["kept"] is None and found["tolerance"]["relative"] == tree_api.REPRODUCE_REL_TOL
    assert _snapshot(ws / ".os-optics") == before                    # the tree is as it was, to the byte
    assert set(Path(tempfile.gettempdir()).glob("os-optics-reproduce-*")) == temporary  # and the folder is gone
    assert not (ws / ".os-optics" / "live").exists()                  # no live record of the reproduction either


def test_a_different_value_is_reported_with_the_items_and_exit_code_1(tree_ws, tmp_path):
    ws, nodes, _build = tree_ws
    code, out, err = tf.run_node("reproduce", nodes["wrong"][:12], "--keep", tmp_path / "kept", workspace=ws,
                                 requirement=None, timeout=600)
    assert code == 1, err
    assert out["status"] == "DIFFERENT" and "2 of 2 metrics differ" in out["reason"], out
    items = {item["id"]: item for item in out["items"]}
    assert set(items) == {"spot_radius", "expanded_radius"}  # 'note' is no target: nothing to compare it with
    spot = items["spot_radius"]
    assert spot["rule"] == "exact" and spot["same"] is False
    assert spot["recorded"] == pytest.approx(2 * spot["got"]) and spot["difference"] == pytest.approx(-spot["got"])
    assert spot["relative_difference"] == pytest.approx(0.5)
    assert (items["expanded_radius"]["rule"], items["expanded_radius"]["got_unit"]) == ("unit", "mm")
    # --keep: the checked-out Project and the new run stay
    kept = Path(out["kept"])
    assert kept == (tmp_path / "kept") and (kept / "project.json").is_file() and (kept / "run" / "manifest.json").is_file()
    assert tf.project_facts(kept / "project.json")["hash"] == tf.project_facts(ws / "p.json")["hash"]
    # a folder that holds something is refused before anything runs
    code, _out, err = tf.run_node("reproduce", nodes["wrong"], "--keep", kept, workspace=ws, requirement=None)
    assert code == 4 and tf.error_of(err)["code"] == "ARGUMENTS_INVALID"


def test_a_value_that_is_not_exact_may_differ_within_the_tolerance(tree_ws):
    ws, nodes, _build = tree_ws
    found = tree_api.reproduce(nodes["close"], workspace=ws)
    [item] = found["items"]
    assert found["status"] == "REPRODUCED" and item["rule"] == "tolerance" and item["same"] is True, found
    assert 0 < item["relative_difference"] < tree_api.REPRODUCE_REL_TOL


@pytest.mark.parametrize("name, words", [
    ("bare", ("records no metrics", "node commit P.json --run RUN")),
    ("other-build", ("0.0.1+another", "Install that build")),
    ("no-target", ("none of the metrics", "target")),
])
def test_what_cannot_be_compared_says_why_and_what_to_do(tree_ws, name, words):
    ws, nodes, _build = tree_ws
    code, out, err = tf.run_node("reproduce", nodes[name], workspace=ws, requirement=None, timeout=600)
    assert code == 0, err
    assert out["status"] == "NOT_COMPARABLE" and out["items"] == [] and out["compared"] == 0, out
    for word in words:
        assert word in out["reason"], out["reason"]
    assert (out["run"] is None) == (name != "no-target")  # only a node that could be compared is run at all


def test_a_node_whose_files_are_gone_cannot_be_reproduced(tree_ws, tmp_path):
    """A resource the node needs is missing from the store: no run, and the reason names ``node verify``."""
    _ws, _nodes, build = tree_ws
    ws = tmp_path / "ws"
    ws.mkdir()
    design = design_scope.create_requirement(ws, name="DMD")["id"]
    design_scope.write_current(ws, design, None)
    project, facts = tf.dmd_project(ws / "dmd")
    hash_ = tf.project_facts(project)["hash"]
    metrics = tf.metrics_file(ws / "m.json", hash_, [{"id": "any", "value": 1.0}])
    node = tree_api.commit(project, metrics=metrics, workspace=ws)["node_id"]
    stored = ws / ".os-optics" / "designs" / design / "artifacts" / facts["sha256"][:2] / f"{facts['sha256']}.npy"
    stored.unlink()
    found = tree_api.reproduce(node, workspace=ws)
    assert found["status"] == "NOT_COMPARABLE" and found["run"] is None, found
    assert "RESOURCE_MISSING" in found["reason"] and f"node verify {node[:12]}" in found["reason"]
    assert found["engine"]["build_id"] == build


def test_reproduce_reads_any_ref_and_refuses_an_unknown_one(tree_ws):
    ws, nodes, _build = tree_ws
    code, _out, err = tf.run_node("reproduce", "nothing-here", workspace=ws, requirement=None)
    assert code == 4 and tf.error_of(err)["code"] == "REF_NOT_FOUND"
    assert json.dumps(tree_api.reproduce(nodes["bare"][:8], workspace=ws))  # a prefix, and a JSON-safe document
