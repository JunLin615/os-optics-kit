"""Plan registration using two occurrences of one optical catalog product, offline."""

import json
from pathlib import Path

import pytest

pytest.importorskip("os_optics.assembly_plan")
from os_optics.assembly_plan import build_revision, derive_plan  # noqa: E402

from os_optics_kit.mechanical.bindings import bind_occurrences, plan_frames  # noqa: E402
from tests import dfx_fixtures_dfa as fx  # noqa: E402


@pytest.fixture(scope="module")
def revision():
    catalog = json.loads((Path(__file__).parent / "data/prescription/zoom/catalog.json").read_text(encoding="utf-8"))
    project = fx.lens_train_x()
    for key in ("optical_models", "model_materials", "model_coatings"):
        project.pop(key)
    for component in project["components"][1:]:
        component.pop("custom_part")
        component.pop("optical_model_id")
        component.update(optical_role="window", product=dict(catalog_version=catalog["catalog_version"],
                                                            optical_sku="OS-OPT-TEST-ZOOM-PLATE"))
    return derive_plan(project, mechanical=[fx.mechanical_bytes()], catalog=catalog).revision


def _inputs(revision):
    plan = revision.payload()
    frames = plan_frames(plan)
    mapping = {"first": "opt-1", "second": "opt-2"}
    instances = [dict(id=k, part="plate", frame=frames["items"][v]) for k, v in reversed(mapping.items())]
    return dict(spec=dict(plan=plan, occurrences=mapping), instances=instances, frame=frames["frame"],
                project_hash=revision.bindings.project.project_hash.digest)


def test_registered_occurrences(revision):
    inputs = _inputs(revision)
    first = inputs["instances"][1]["frame"]
    assert first["origin"] == inputs["frame"]["origin"]
    assert first["x"] == [0, 1, 0]
    assert first["z"] == [1, 0, 0]
    result = bind_occurrences(**inputs)
    assert result["status"] == revision.status.state.value
    assert result["content_digest"] == revision.content_digest
    assert result["mechanical"][0]["sha256"] == revision.bindings.mechanical[0].sha256
    assert result["run_binding"] == "unbound"
    a, b = (result["occurrences"][name] for name in ("first", "second"))
    assert a["sku"] == b["sku"] == "OS-OPT-TEST-ZOOM-PLATE"
    assert (a["design_instance_id"], b["design_instance_id"]) == ("L1", "L2")
    assert (a["occurrence_id"], b["occurrence_id"]) == ("opt-1", "opt-2")
    assert revision.payload() == inputs["spec"]["plan"]


def test_swapped_or_ambiguous(revision):
    inputs = _inputs(revision)
    mapping = inputs["spec"]["occurrences"]
    mapping.update(first="opt-2", second="opt-1")
    with pytest.raises(ValueError, match="instance first"):
        bind_occurrences(**inputs)
    mapping.update(first="opt-1")
    with pytest.raises(ValueError, match="repeated plan occurrence"):
        bind_occurrences(**inputs)
    mapping.update(second="OS-OPT-TEST-ZOOM-PLATE")
    with pytest.raises(ValueError, match="unknown or unplaced"):
        bind_occurrences(**inputs)
    inputs["instances"].append(inputs["instances"][0])
    with pytest.raises(ValueError, match="duplicate posed instance"):
        bind_occurrences(**inputs)


def test_stale_or_unregistered(revision):
    inputs = _inputs(revision)
    with pytest.raises(ValueError, match="configurations"):
        bind_occurrences(**inputs, configuration_id="other")
    with pytest.raises(ValueError, match="Projects"):
        bind_occurrences(**{**inputs, "project_hash": "0" * 64})
    inputs["instances"][0]["frame"]["origin"][2] += 0.001
    with pytest.raises(ValueError, match="instance second"):
        bind_occurrences(**inputs)
    inputs["frame"]["x"] = [0, -1, 0]
    with pytest.raises(ValueError, match="optical path"):
        bind_occurrences(**inputs)
    inputs["spec"]["plan"]["frame"]["translation_mm"][0] += 10
    with pytest.raises(ValueError, match="content_digest"):
        bind_occurrences(**inputs)


def test_rotated_path_and_validation_record(revision):
    # A synthetic content revision tests rotation of DESIGN axes and the run pin independently.
    content = revision.content()
    content["frame"]["yaw_deg"] = 90
    content["bindings"]["optics_run"] = dict(
        project_hash=content["bindings"]["project"]["project_hash"],
        local_validation_hash=dict(profile="osc1", subject="local_validation_record", digest="a" * 64))
    bound = build_revision(content, findings=revision.findings, status=revision.status, checked_with=revision.checked_with)
    inputs = _inputs(bound)
    assert inputs["frame"]["x"] == pytest.approx([0, 1, 0])
    assert bind_occurrences(**inputs)["run_binding"] == "unchecked"
    assert bind_occurrences(**inputs, validation_hash="a" * 64)["run_binding"] == "matched"
    with pytest.raises(ValueError, match="validation record"):
        bind_occurrences(**inputs, validation_hash="b" * 64)
