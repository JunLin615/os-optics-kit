"""A finished study is one node of the design tree (plan item P4.5): the study's Project with the study's result
summary as an artifact of role ``study.result``, committed by the command itself, only for a Project that belongs to
a requirement, and never at the study's expense. The samples of a study are never nodes.

Real, small studies of the catalog-free expander through the commands' own ``main``; ``zoom`` and ``optimize`` are
recorded from the files they write (their own tests run them)."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shlex
from unittest import mock

import pytest

from os_optics_kit import design_scope, optimize, tree
from os_optics_kit import sensitivity_analysis as sa
from os_optics_kit import study_tool
from os_optics_kit import sweep_parameters as sp
from os_optics_kit import tolerance_study as ts
from os_optics_kit import workflow_common as wc
from os_optics_kit.live import record as live_record
from os_optics_kit.study import node as study_node
from os_optics_kit.tree import solutions as sol
from os_optics_kit.tree import store as st
from tests import tree_fixtures as tf
from tests.workflow_fixtures import HAS_ENGINE, invoke

pytestmark = pytest.mark.skipif(not HAS_ENGINE, reason="os-optics (the engine) is not installed")

DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")
L2_AXIAL = [{"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
             "translation_mm": [0, 0, "$value"]}]
SWEEP = {"base_project": "base.json", "max_evaluations": 2,
         "parameters": [{"name": "l2_x", "unit": "mm", "values": [200.0, 202.0],
                         "ops": [{"op": "set_component_pose", "instance_id": "L2", "position_mm": ["$value", 0, 0]}]}]}
TOLERANCE = {"base_project": "base.json", "targets": ["spot_radius"], "samples": 3, "seed": 7, "max_evaluations": 4,
             "parameters": [{"name": "l2_axial", "unit": "mm", "ops": L2_AXIAL,
                             "distribution": {"kind": "uniform", "low": -0.1, "high": 0.1}}]}
ROLE = live_record.STUDY_RESULT_ROLE
SENSITIVITY = {"base_project": "base.json", "targets": ["spot_radius"],
               "parameters": [{"name": "l2_axial", "unit": "mm", "steps": [0.1], "ops": L2_AXIAL}]}


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    for name in (*DESIGN_ENVS, "OS_OPTICS_KIT_LIVE_AUTO", "OS_OPTICS_KIT_LIVE_CHANNEL", "DSH_SESSION_ID",
                 "DSH_OSO_ROOT_SESSION_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))


def _workspace(tmp_path: Path, name: str = "ws", *, requirement: bool = True) -> tuple[Path, str | None]:
    """A workspace holding ``base.json`` (the expander) and, with ``requirement``, a current requirement."""
    ws = tmp_path / name
    ws.mkdir()
    design = None
    if requirement:
        design = design_scope.create_requirement(ws, name="Beam expander")["id"]
        design_scope.write_current(ws, design, None)
    tf.write_json(ws / "base.json", tf.radius_project(12.5))
    return ws, design


def _spec(ws: Path, name: str, spec: dict) -> Path:
    return tf.write_json(ws / f"{name}.spec.json", spec)


def _the_node(ws: Path, design: str, node: dict) -> tuple[dict, dict]:
    """``(identity, provenance record)`` of the one node ``node`` names, checked as a study's node."""
    assert set(node) == set(live_record.NODE_KEYS) and node["requirement"] == design, node
    store = st.open_store(ws, design=design)
    identity = store.read_node(node["node_id"])["identity"]
    [made] = store.read_provenance()[node["node_id"]]
    assert (made["auto"], made["kind"]) == (True, "study")
    label = sol.node_labels(store)[node["node_id"]]
    assert (label["milestone"], label["auto"]) == (False, True) and not store.marks_path.exists()
    return identity, made


def test_a_finished_sweep_is_one_node_with_its_summary(tmp_path):
    ws, design = _workspace(tmp_path)
    code, document, err = invoke(sp.main, [str(_spec(ws, "sweep", SWEEP)), "--out", str(ws / "sweep")])
    assert code == 0, err
    node = document["node"]
    assert (node["label"], node["solution"], node["created"]) == ("s1\u00b71", "s1", True)
    identity, _made = _the_node(ws, design, node)
    assert identity["project"]["hash"] == tf.project_facts(ws / "base.json")["hash"]  # the Project the study analysed
    assert identity["metrics"] is None and identity["edit"]["message"] == "Sweep: 2 samples"
    [artifact] = identity["artifacts"]
    assert (artifact["role"], artifact["name"]) == (ROLE, "summary.json")
    store = st.open_store(ws, design=design)
    archived = json.loads(store.read_artifact(artifact))
    assert archived == wc.read_json(ws / "sweep" / "summary.json") and len(archived["rows"]) == 2
    assert store.node_ids() == [node["node_id"]]  # two samples ran: neither is a node
    assert tree.verify(workspace=ws)["ok"] is True


def test_a_planned_study_is_recorded_when_it_has_run(tmp_path):
    """``--plan-only`` records nothing; ``study run`` of that plan finishes the study and records it."""
    ws, design = _workspace(tmp_path)
    code, document, err = invoke(sp.main, [str(_spec(ws, "sweep", SWEEP)), "--out", str(ws / "sweep"),
                                           "--plan-only"])
    assert code == 0 and document["status"] == "PLANNED" and "node" not in document, err
    assert not (ws / ".os-optics" / "designs" / design / "nodes").exists()
    code, document, err = invoke(study_tool.main, ["run", str(ws / "sweep")])
    assert code == 0, err
    identity, _made = _the_node(ws, design, document["node"])
    assert identity["edit"]["message"] == "Sweep: 2 samples"
    assert [ref["role"] for ref in identity["artifacts"]] == [ROLE]


def test_tolerance_and_sensitivity_studies_follow_on_the_same_solution(tmp_path):
    ws, design = _workspace(tmp_path)
    code, document, err = invoke(ts.main, [str(_spec(ws, "tolerance", TOLERANCE)), "--out", str(ws / "tol"),
                                           "--no-plots", "--no-report"])
    assert code == 0, err
    first = document["node"]
    identity, _made = _the_node(ws, design, first)
    assert identity["edit"]["message"] == "Tolerance study: 3 samples" and identity["parents"] == []
    code, document, err = invoke(sa.main, [str(_spec(ws, "sensitivity", SENSITIVITY)), "--out", str(ws / "sens"),
                                           "--no-plots", "--no-report"])
    assert code == 0, err
    second = document["node"]
    identity, _made = _the_node(ws, design, second)
    # the same Project, another study: another node, on the same solution, after the first
    assert (second["label"], second["solution"]) == ("s1\u00b72", "s1") and identity["parents"] == [first["node_id"]]
    assert identity["edit"]["message"].startswith("Sensitivity study")
    assert identity["project"]["hash"] == tf.project_facts(ws / "base.json")["hash"]
    assert len(st.open_store(ws, design=design).node_ids()) == 2


def test_a_study_of_no_requirement_records_nothing_and_starts_none(tmp_path):
    ws, _design = _workspace(tmp_path, requirement=False)
    code, document, err = invoke(sp.main, [str(_spec(ws, "sweep", SWEEP)), "--out", str(ws / "sweep")])
    assert code == 0 and "node" not in document and "warning" not in err, err
    assert not (ws / ".os-optics").exists()


def test_a_commit_that_fails_never_fails_the_study(tmp_path):
    ws, design = _workspace(tmp_path)
    busy = wc.WorkflowError("TREE_LOCK_BUSY", "another process held the lock for more than 15 s; try again")
    with mock.patch("os_optics_kit.tree.commit", side_effect=busy):
        code, document, err = invoke(sp.main, [str(_spec(ws, "sweep", SWEEP)), "--out", str(ws / "sweep")])
    assert code == 0 and document["status"] == "COMPLETED" and "node" not in document
    [warning] = [json.loads(line)["warning"] for line in err.splitlines() if line.startswith('{"warning"')]
    assert (warning["code"], warning["reason"]) == (live_record.NOT_RECORDED, "TREE_LOCK_BUSY")
    assert "the sweep study finished, but it was not recorded" in warning["message"]
    # the hint names the real files and records no milestone (second review)
    summary = (ws / "sweep" / "summary.json").resolve().as_posix()
    assert f"node commit {(ws / 'base.json').resolve().as_posix()} --artifact study.result={summary}" \
        in warning["message"] and warning["message"].endswith("--no-mark'")
    assert (ws / "sweep" / "summary.json").is_file()


def test_a_base_project_edited_during_the_study_is_not_recorded_as_what_was_analysed(tmp_path, capsys):
    ws, design = _workspace(tmp_path)
    summary = sp.run_sweep(SWEEP, ws / "sweep", base=wc.read_json(ws / "base.json"), base_path=ws / "base.json")
    tf.write_json(ws / "base.json", tf.radius_project(10.0))  # edited after the study read it
    document = study_node.record_planned(ws / "sweep", sp.compact(summary))
    assert "node" not in document
    warning = json.loads(capsys.readouterr().err)["warning"]
    assert (warning["code"], warning["reason"]) == (live_record.NOT_RECORDED, "BASE_PROJECT_CHANGED")
    assert not (ws / ".os-optics" / "designs" / design / "nodes").exists()
    # and a study that never had a requirement says nothing at all
    other, _none = _workspace(tmp_path, "other", requirement=False)
    summary = sp.run_sweep(SWEEP, other / "sweep", base=wc.read_json(other / "base.json"),
                           base_path=other / "base.json")
    tf.write_json(other / "base.json", tf.radius_project(10.0))
    assert "node" not in study_node.record_planned(other / "sweep", sp.compact(summary))
    assert capsys.readouterr().err == ""


def test_a_large_summary_is_archived_without_its_long_lists(tmp_path, monkeypatch):
    ws, design = _workspace(tmp_path)
    summary = {"status": "COMPLETED", "kind": "sweep-summary", "counts": {"requested": 500},
               "rows": [{"sample_id": f"s{i:04d}", "value": i} for i in range(500)], "targets": ["a", "b"]}
    folder = ws / "study"
    folder.mkdir()
    wc.write_json(folder / "summary.json", summary)
    monkeypatch.setattr(study_node, "RESULT_MAX_BYTES", 2000)
    document = study_node.record("sweep", ws / "base.json", folder / "summary.json", {"status": "COMPLETED"},
                                 message="Sweep: 500 samples")
    identity, _made = _the_node(ws, design, document["node"])
    [artifact] = identity["artifacts"]
    archived = json.loads(st.open_store(ws, design=design).read_artifact(artifact))
    assert "rows" not in archived and archived["lists_left_out"] == {"rows": 500}
    assert archived["targets"] == ["a", "b"] and archived["counts"] == {"requested": 500}
    assert artifact["name"] == "summary.json" and artifact["size"] < 2000


def test_zoom_and_optimize_record_the_project_they_wrote(tmp_path):
    """``zoom``: OUT/project.json with OUT/trajectory.json. ``optimize``: OUT/best-project.json with OUT/result.json;
    without a feasible design, the base Project it read, when that file still holds it."""
    ws, design = _workspace(tmp_path)
    zoom = ws / "zoom"
    tf.write_json(zoom / "project.json", tf.radius_project(11.0))
    trajectory = {"status": "PASS", "samples": [{"efl_mm": 50}, {"efl_mm": 75}, {"efl_mm": 100}]}
    wc.write_json(zoom / "trajectory.json", trajectory)
    document = study_node.record_zoom(zoom, trajectory, {"status": "PASS"})
    identity, _made = _the_node(ws, design, document["node"])
    assert identity["edit"]["message"] == "Zoom study: 3 focal lengths"
    assert [(ref["role"], ref["name"]) for ref in identity["artifacts"]] == [(ROLE, "trajectory.json")]
    assert identity["project"]["hash"] == tf.project_facts(zoom / "project.json")["hash"]
    assert "node" not in study_node.record_zoom(zoom, {"status": "CANCELLED"}, {"status": "CANCELLED"})

    out = ws / "opt"
    tf.write_json(out / "best-project.json", tf.radius_project(9.0))
    result = {"status": "CONVERGED", "best": {"candidate": 4}, "counts": {"evaluations": 31}}
    wc.write_json(out / "result.json", result)
    document = study_node.record_optimize(out, result, {"status": "CONVERGED"})
    identity, _made = _the_node(ws, design, document["node"])
    assert identity["edit"]["message"] == "Optimization: best of 31 evaluations"
    assert identity["project"]["hash"] == tf.project_facts(out / "best-project.json")["hash"]
    assert [(ref["role"], ref["name"]) for ref in identity["artifacts"]] == [(ROLE, "result.json")]
    # no feasible design: the base Project, as long as the file is what the optimization read
    source = {"source": "file", "file": (ws / "base.json").as_posix(), "sha256": wc.sha256_file(ws / "base.json")}
    result = {"status": "NO_FEASIBLE", "best": None, "counts": {"evaluations": 12}, "identity": {"project": source}}
    wc.write_json(out / "result.json", result)
    document = study_node.record_optimize(out, result, {"status": "NO_FEASIBLE"})
    identity, _made = _the_node(ws, design, document["node"])
    assert identity["edit"]["message"] == "Optimization: no feasible design in 12 evaluations"
    assert identity["project"]["hash"] == tf.project_facts(ws / "base.json")["hash"]
    tf.write_json(ws / "base.json", tf.radius_project(8.0))
    assert "node" not in study_node.record_optimize(out, result, {"status": "NO_FEASIBLE"})
    assert len(st.open_store(ws, design=design).node_ids()) == 3


def test_optimize_commit_best_makes_the_studys_node_and_no_second_one(tmp_path, monkeypatch):
    """``--commit-best`` commits the run of the best Project on purpose, with the study's result under the role every
    study's node has; the command then records no node of its own. Without it, the command records the study."""
    out = tmp_path / "opt"
    result = {"status": "CONVERGED", "best": {"candidate": 1}, "termination": {"reason": "x", "solver_message": None},
              "counts": {"evaluations": 3, "cache_hits": 0, "seconds": 0.1}, "feasible_count": 1,
              "infeasible_reasons": {}, "files": {"spec": "spec.json"}}
    result["best"].update({"objective": 1.0, "active_constraints": [], "worst_residual": None})
    monkeypatch.setattr(optimize, "run", lambda *a, **k: result)
    recorded = []
    monkeypatch.setattr(study_node, "record_optimize", lambda out_dir, res, doc: recorded.append(Path(out_dir)) or doc)
    committed = {"node_id": "ab" * 32, "branch": "s1", "created": True, "ref_updated": True, "seq": 1,
                 "workspace": "ws"}
    monkeypatch.setattr(optimize, "commit_best", lambda *a, **k: dict(committed))
    spec = tmp_path / "spec.json"
    spec.write_text("{}", encoding="utf-8")
    code, document, _err = invoke(optimize.main, [str(spec), "--out", str(out), "--commit-best"])
    assert code == 0 and document["commit"] == committed and recorded == []
    monkeypatch.setattr(optimize, "commit_best", lambda *a, **k: {"error": {"code": "REF_CHANGED", "message": "m"}})
    code, document, _err = invoke(optimize.main, [str(spec), "--out", str(out), "--commit-best"])
    assert code == 0 and recorded == [out]  # the commit was refused: the study is recorded by the command
    code, document, _err = invoke(optimize.main, [str(spec), "--out", str(out)])
    assert code == 0 and recorded == [out, out]


# ------------------------------------------------------------------------------------------- the second review

def test_commit_best_inside_the_app_makes_one_node(tmp_path, monkeypatch):
    """Second review: with the live feed on (always inside the app) the run of the best Project was committed by
    itself as an automatic node, and the commit on purpose made a second node, its child."""
    ws, design = _workspace(tmp_path)
    monkeypatch.chdir(ws)
    monkeypatch.setenv("OS_OPTICS_KIT_LIVE_AUTO", "1")
    out = ws / "opt"
    tf.write_json(out / "best-project.json", tf.radius_project(12.7))
    wc.write_json(out / "result.json", {"status": "CONVERGED", "best": {"candidate": 3}})
    done = optimize.commit_best({"best": {"candidate": 3}, "status": "CONVERGED"}, out)
    assert done.get("node_id") and done["created"] is True, done
    store = st.open_store(ws, design=design)
    assert store.node_ids() == [done["node_id"]]
    identity = store.read_node(done["node_id"])["identity"]
    assert identity["parents"] == [] and ROLE in {ref["role"] for ref in identity["artifacts"]}
    assert sol.node_labels(store)[done["node_id"]]["milestone"] is True


def test_a_planned_study_run_from_another_folder_is_recorded(tmp_path, monkeypatch):
    """Second review: study.json names the base Project as given when the study was planned (relative to that
    folder); `study run` started from another folder found nothing, or another file of that name, and recorded
    nothing without a word. The base Project is found where the study was planned; when it is gone, a warning says
    so and how to record the study."""
    ws, design = _workspace(tmp_path)
    monkeypatch.chdir(ws)
    _spec(ws, "sweep", SWEEP)
    for name in ("sw2", "sw3", "sw4"):
        code, document, err = invoke(sp.main, ["sweep.spec.json", "--out", name, "--plan-only"])
        assert code == 0 and document["status"] == "PLANNED", err
    assert wc.read_json(ws / "sw2" / "study.json")["base_project"]["file"] == "base.json"
    monkeypatch.chdir(tmp_path)
    code, document, err = invoke(study_tool.main, ["run", "ws/sw2"])
    assert code == 0 and document["status"] == "COMPLETED", err
    first = document["node"]
    identity, _made = _the_node(ws, design, first)
    assert identity["project"]["hash"] == tf.project_facts(ws / "base.json")["hash"]
    # another file of the same name in the folder the command runs in is not the study's base Project
    tf.write_json(tmp_path / "base.json", tf.radius_project(30.0))
    code, document, err = invoke(study_tool.main, ["run", "ws/sw3"])
    assert code == 0 and '"warning"' not in err, err
    identity, _made = _the_node(ws, design, document["node"])
    assert identity["project"]["hash"] == tf.project_facts(ws / "base.json")["hash"]
    recorded = len(st.open_store(ws, design=design).node_ids())
    # the base Project is gone: not recorded, and the warning says why and how to record the study
    (ws / "base.json").rename(ws / "renamed.json")
    (tmp_path / "base.json").unlink()
    code, document, err = invoke(study_tool.main, ["run", "ws/sw4"])
    assert code == 0 and "node" not in document
    [warning] = [json.loads(line)["warning"] for line in err.splitlines() if line.startswith('{"warning"')]
    assert (warning["code"], warning["reason"]) == (live_record.NOT_RECORDED, "BASE_PROJECT_NOT_FOUND")
    assert "'base.json'" in warning["message"] and "node commit" in warning["message"]
    assert (ws / "sw4" / "summary.json").resolve().as_posix() in warning["message"]
    assert len(st.open_store(ws, design=design).node_ids()) == recorded
    # the command, followed as printed from the folder `study run` ran in, records the study on its requirement
    hint = re.search(r"run '([^']*)'", warning["message"]).group(1)
    words = shlex.split(hint.replace("PROJECT.json", (ws / "renamed.json").resolve().as_posix()))
    assert words[:3] == ["os-optics-kit", "node", "commit"], hint
    from os_optics_kit import cli

    code, document, err = invoke(cli.main, words[1:])
    assert code == 0, err
    assert len(st.open_store(ws, design=design).node_ids()) == recorded + 1
    assert not (tmp_path / ".os-optics").exists()  # no stray requirement where the command ran


def test_a_tolerance_study_records_its_yield_goal_and_a_delivery_compares_it(tmp_path):
    ws, design = _workspace(tmp_path)
    first = {**TOLERANCE, "yield_goal": {"pass_fraction": 0.95, "stage": "as_built"}}
    code, document, err = invoke(ts.main, [str(_spec(ws, "tol-a", first)), "--out", str(ws / "tol-a"),
                                           "--no-plots", "--no-report"])
    assert code in (0, 1), err
    summary = json.loads((ws / "tol-a" / "summary.json").read_text(encoding="utf-8"))
    assert {k: summary["yield_goal"][k] for k in ("pass_fraction", "stage")} == {"pass_fraction": 0.95,
                                                                                 "stage": "as_built"}
    assert document["yield_goal"] == summary["yield_goal"]
    lowered = {**TOLERANCE, "yield_goal": {"pass_fraction": 0.5}}
    code, document, err = invoke(ts.main, [str(_spec(ws, "tol-b", lowered)), "--out", str(ws / "tol-b"),
                                           "--no-plots", "--no-report"])
    assert code in (0, 1), err
    found = tree.mark(document["node"]["node_id"], "delivery", workspace=ws, requirement=design)["criteria_changes"]
    [row] = found["studies"]
    assert row["changes"] == [{"path": "yield_goal.pass_fraction", "before": 0.95, "after": 0.5}]
    result = row["original_result"]["yields"]["as_built"]
    assert (result["samples"], row["original_result"]["node_id"]) == (3, document["node"]["node_id"])
    assert result["status"] in ("FAIL", "UNKNOWN")  # three samples cannot show 95 %


@pytest.mark.parametrize("goal, problem", [({"pass_fraction": 0}, "above 0"), ({"pass_fraction": 1.5}, "above 0"),
                                           ({"pass_fraction": 0.9, "stage": "compensated"}, "needs compensation"),
                                           ({"fraction": 0.9}, "pass_fraction required")])
def test_a_yield_goal_is_refused_before_any_run(tmp_path, goal, problem):
    ws, _design = _workspace(tmp_path, requirement=False)
    code, _document, err = invoke(ts.main, [str(_spec(ws, "tol", {**TOLERANCE, "yield_goal": goal})), "--out",
                                            str(ws / "tol"), "--no-plots", "--no-report"])
    assert code == 4 and "SPEC_INVALID" in err and problem in err, err
    assert not (ws / "tol").exists()
