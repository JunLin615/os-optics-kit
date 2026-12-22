"""Bind grouped and locked-focus samples to their requests. Check saved evidence without re-running the Engine."""

from __future__ import annotations

import json

from .. import workflow_common as wc
from . import evaluators

KEY = "result_binding_sha256"
# A session may attach a separate full run later. Its attachment and timing do not change the measurement.
_TRANSIENT = {KEY, "sample_dir", "run_dir", "kept_run", "attempts", "timing", "worker", "seconds", "peak_memory_bytes"}


def _check(ok, sid, message):
    if not ok:
        raise wc.WorkflowError("STUDY_UNVERIFIED", f"{sid}: {message}", sample_id=sid)


def locked_focus(request):
    """Recognize a locked-focus request or plan entry, including an independent draw."""
    plan = (request.get("labels") or {}).get("compensation_plan")
    return isinstance(plan, dict) and "conditions" in plan


def required(request):
    """Bind grouped draws, locked-focus units and the nominal of a new study of either kind."""
    labels = request["labels"]
    return bool(labels.get("physical_sha256") or locked_focus(request)
                or (labels.get("role") == "nominal" and labels.get("bind_result")))


def verify_record(request, record, folder):
    """Check retained evidence, including pre-binding nominals, without creating or changing records."""
    sid = request["sample_id"]
    if required(request) or KEY in record:
        verify_result_binding(request, record, folder)
        _check(all(record.get(k) == v for k, v in request["labels"].items()), sid,
               "sample labels differ from the planned request")
    elif (request["labels"].get("role") == "nominal" and not record.get("error")
          and record.get("evaluator") in evaluators.MODES):
        # Older nominal requests carried no binding. Their original Project and input hashes remain available.
        base = wc.read_json(folder.parent.parent / "study.json").get("base_project") or {}
        actual = record.get("identity") or {}
        _check(all(not base.get(k) or base[k] == actual.get(v)
                   for k, v in (("project_hash", "project_hash"), ("engine_input_hash", "input_hash"))),
               sid, "nominal Engine identity differs from the base Project")


def _verify_execution(folder, request, stage, full):
    """Check the Engine's actual Project identity when it is available, before publishing sample.json."""
    from os_optics.local import load_project

    from . import store

    if full:
        saved = store.verified_run(folder, request)
        _check(all(stage.get(k) == saved[k] for k in ("identity", "status", "execution", "outcome", "targets")),
               request["sample_id"], "Engine run differs from its recorded observations")
    else:
        _check(stage["identity"]["project_hash"] == load_project(request["project"]).content_hash(),
               request["sample_id"], "Engine result belongs to a different Project")


def _stage_files(folder, request, stage, full, writing):
    sid = request["sample_id"]
    data = (folder / "project.json").read_bytes()
    digest = wc.sha256_bytes(data)
    _check(digest == stage.get("project_file_sha256", digest), sid, "saved Project file differs")
    if request["project"] is not None:
        _check(wc.canonical_digest(json.loads(data)) == wc.canonical_digest(request["project"]), sid,
               "saved Project differs from the request")
    if writing:
        _verify_execution(folder, request, stage, full)
    if not full:
        return [digest]
    # Only read fixed filenames. The binding covers the original, verified manifest.
    run = folder / "run"
    manifest = (run / "manifest.json").read_bytes()
    if not writing:
        hashes = {f["name"]: f["sha256"] for f in json.loads(manifest)["files"]}
        for name in ("project.json", "engine_request.json", "simulation_result.json", "local_validation.json"):
            _check(hashes.get(name) == wc.sha256_file(run / name), sid, f"run/{name} differs from the manifest")
    return [digest, wc.sha256_bytes(manifest)]


def _digest(request, record, folder, *, writing):
    measured = {k: v for k, v in record.items() if k not in _TRANSIENT}
    artifacts = {}
    if not record.get("error") and record.get("evaluator") in evaluators.MODES:
        full = evaluators.MODES[record["evaluator"]] == "run_project" and request["outputs"]["run_directory"]
        artifacts["as_built"] = _stage_files(folder, request, record, full, writing)
        block = record.get("compensation") or {}
        final = block.get("compensated")
        if final:
            project = None
            if writing:
                from . import compensation

                plan = request["labels"][compensation.PLAN_LABEL]
                offsets = {key: c["offset"] for key, c in block["compensators"].items()}
                project = compensation.compensated_document(request["project"], plan["compensators"], offsets)
            artifacts["compensated"] = _stage_files(folder / "compensated", {**request, "project": project},
                                                    final, full, writing)
    return wc.canonical_digest({"request": request["request_hash"], "record": measured, "files": artifacts})


def bind_result(request, record, folder):
    """Called only when completing an original evaluation, never when reaggregating or exporting."""
    record[KEY] = _digest(request, record, folder, writing=True)


def verify_result_binding(request, record, folder):
    """A missing binding is unverified. Do not issue a new one from untrusted saved results."""
    sid = request["sample_id"]
    _check(record.get(KEY), sid, "missing result binding. Resume the original study to reevaluate this sample")
    try:
        expected = _digest(request, record, folder, writing=False)
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise wc.WorkflowError("STUDY_UNVERIFIED", f"{sid}: unreadable saved Engine evidence: {exc}") from exc
    _check(record[KEY] == expected, sid, "result binding differs from the request, measurements or files")
