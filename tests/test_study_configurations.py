"""Studies of a Project that declares configurations: a sweep, a sensitivity and a tolerance study take the
``configuration`` of their spec, and a saved result of one configuration is compared with that configuration.

Real, small studies of the catalog-free expander through the commands' own ``main``."""

from __future__ import annotations

import pytest

from os_optics_kit import compare_runs as cr, edit_project
from os_optics_kit import export_tool
from os_optics_kit import sensitivity_analysis as sa
from os_optics_kit import sweep_parameters as sp
from os_optics_kit import tolerance_study as ts
from os_optics_kit import workflow_common as wc
from os_optics_kit.study import node as study_node
from tests import tree_fixtures as tf
from tests.workflow_fixtures import HAS_ENGINE, invoke

pytestmark = pytest.mark.skipif(not HAS_ENGINE, reason="os-optics (the engine) is not installed")

L2_AXIAL = [{"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
             "translation_mm": [0, 0, "$value"]}]
PARAMETER = {"name": "l2_axial", "unit": "mm", "ops": L2_AXIAL}
SPECS = {
    "sweep": (sp, [], {"parameters": [{**PARAMETER, "values": [0, 0.5]}]}),
    "sensitivity": (sa, ["--no-plots", "--no-report"], {"parameters": [{**PARAMETER, "steps": [0.1]}]}),
    "tolerance": (ts, ["--no-plots", "--no-report"], {
        "samples": 2, "seed": 7,
        "parameters": [{**PARAMETER, "distribution": {"kind": "uniform", "low": -0.1, "high": 0.1}}]}),
}


@pytest.fixture
def folder(tmp_path):
    """``base.json``: the expander with its second lens at two places, ``near`` (as designed) and ``far``."""
    project = tf.radius_project()
    lens = next(c for c in project["components"] if c["instance_id"] == "L2")
    x, y, z = lens["nominal_pose"]["position_mm"]
    far = {**lens["nominal_pose"], "position_mm": [x + 5.0, y, z]}
    project["configurations"] = [
        {"configuration_id": "near", "component_poses": [{"instance_id": "L2", "nominal_pose": lens["nominal_pose"]}]},
        {"configuration_id": "far", "component_poses": [{"instance_id": "L2", "nominal_pose": far}]}]
    tf.write_json(tmp_path / "base.json", project)
    return tmp_path


def _run(folder, name, **keys):
    tool, options, spec = SPECS[name]
    tf.write_json(folder / "spec.json", {"base_project": "base.json", **spec, **keys})
    return invoke(tool.main, [str(folder / "spec.json"), "--out", str(folder / name), *options])


@pytest.mark.parametrize("name", list(SPECS))
def test_a_study_evaluates_the_configuration_its_spec_names(folder, name):
    code, document, err = _run(folder, name, configuration="far")
    assert document is not None and document["counts"]["by_outcome"]["ERROR"] == 0, err
    study = wc.read_json(folder / name / "study.json")
    project = wc.read_json(folder / "base.json")
    far = wc.configured(project, "far")
    assert study["base_project"]["configuration"] == "far"
    assert study["base_project"]["document_sha256"] == wc.canonical_digest(far)
    nominal = wc.read_json(min((folder / name / "samples").iterdir()) / "project.json")  # the unchanged one
    lens = next(c for c in nominal["components"] if c["instance_id"] == "L2")
    assert lens["nominal_pose"] == project["configurations"][1]["component_poses"][0]["nominal_pose"]
    assert cr.study_freshness(study, [], folder / "base.json")["freshness"] == "CURRENT"


@pytest.mark.parametrize("name", list(SPECS))
@pytest.mark.parametrize(("keys", "expected"), [({}, "CONFIGURATION_REQUIRED"),
                                                ({"configuration": "tele"}, "CONFIGURATION_UNKNOWN")])
def test_a_study_without_a_declared_configuration_is_refused_before_any_run(folder, name, keys, expected):
    code, document, err = _run(folder, name, **keys)
    assert code == 4 and document is None and expected in err and "near, far" in err
    assert not (folder / name).exists()


def test_a_finished_study_finds_the_project_it_studied_by_its_configuration(folder, monkeypatch):
    recorded = []
    monkeypatch.setattr(study_node, "record", lambda kind, project, *args, **kw: recorded.append(project))
    _run(folder, "sweep", configuration="far")
    assert recorded == [folder / "base.json"]


def test_the_tolerance_report_takes_the_project_that_was_studied(folder):
    """The command asks for the study's base Project: the file with every configuration, not only a sample's copy."""
    _run(folder, "tolerance", configuration="far")

    def export(name):
        return invoke(export_tool.main, ["tolerance-report", str(folder / "base.json"), "--tolerance",
                                         str(folder / "tolerance"), "--out", str(folder / name)])
    code, document, err = export("report")
    assert code == 0, err
    assert document["status"] == "EXPORTED"
    project = wc.read_json(folder / "base.json")
    project["configurations"][1]["component_poses"][0]["nominal_pose"]["position_mm"][0] += 1.0
    tf.write_json(folder / "base.json", project)
    code, _, err = export("changed")
    assert code == 4 and "PROJECT_MISMATCH" in err


def test_comparing_a_run_with_configurations_names_the_runs_to_compare(folder):
    tf.run_project(folder / "base.json", folder / "run")
    code, document, err = invoke(cr.main, [str(folder / "run")])
    near, far = ((folder / "run" / "configurations" / c).as_posix() for c in ("near", "far"))
    assert code == 4 and document is None and "CONFIGURATIONS_RUN" in err
    assert f"compare {near} {far}" in err
    assert invoke(cr.main, [near, far])[0] == 0


def test_an_edited_project_with_configurations_runs_each_of_them(folder):
    """`edit --run` gives every configuration's result; the least favourable one decides the status and the exit code."""
    tf.write_json(folder / "edits.json", [{"op": "set_source_model", "instance_id": "SRC",
                                           "changes": {"power_w": 0.002}}])
    command = [str(folder / "base.json"), "--edits", str(folder / "edits.json"), "--out", str(folder / "edited.json"),
               "--run", str(folder / "edited")]
    code, document, err = invoke(edit_project.main, command)
    assert document is not None, err
    rows = {row["configuration_id"]: row for row in document["run"]["configurations"]}
    assert list(rows) == ["near", "far"]
    for name, row in rows.items():
        saved = wc.read_saved_run(folder / "edited" / "configurations" / name)[1]
        assert (row["outcome"], row["targets"]) == (saved["outcome"], saved["targets"])
    assert {row["outcome"] for row in rows.values()} == {"PASS", "FAIL"}
    assert (code, document["status"], document["run"]["outcome"]) == (1, "FAIL", "FAIL")
    again = invoke(edit_project.main, command)[1]
    assert again["status"] == "FAIL" and again["run"]["reused"]


def test_the_run_of_one_configuration_is_current_for_its_project(folder):
    tf.run_project(folder / "base.json", folder / "run")
    runs = [folder / "run" / "configurations" / c for c in ("near", "far")]
    document = cr.compare(runs, project=folder / "base.json")
    assert [r["freshness"]["freshness"] for r in document["runs"]] == ["CURRENT", "CURRENT"]
    project = wc.read_json(folder / "base.json")
    project["configurations"][1]["component_poses"][0]["nominal_pose"]["position_mm"][0] += 1.0
    changed = cr.compare(runs, project=project)
    assert [r["freshness"]["freshness"] for r in changed["runs"]] == ["CURRENT", "HISTORICAL"]
