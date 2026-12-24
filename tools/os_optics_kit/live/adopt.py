"""Publish a finished ordinary run (``os-optics project run --out-dir RUN``) into the live channel, without running it
again: the run becomes an attempt of its Project's version exactly as a ``live run`` attempt would be (registration,
start document, end record naming the run's manifest), so the viewer verifies it (pending, then verified) and an
embedded Live page shows it as the conversation's (and design's) result.

    python -m os_optics_kit.live.adopt RUN_DIR [--project P.json]

prints one JSON line ``{"status": "PUBLISHED" | "ALREADY" | "SKIPPED", "reason"?, "case"?, "attempt"?, "design"?,
"node"?, "node_warning"?}`` and exits 0 for all three (2 for a usage error only). ``adopt_run`` returns the same
document and never raises: a host calls it after every run that finished, and a publication can never fail that run.

A run that completed but missed a target (``os-optics project run`` exit 1, or 2 for an undetermined target, under the
requirements status contract) is a result like any other: it is published, and its end record carries the exit code
of its manifest's ``validation_status`` (FAIL: 1, UNKNOWN: 2), so the missed target shows. Whether a run's exit code
makes it a candidate is the caller's choice; eligibility here is the run directory's own evidence (below).

Only an eligible run is published; every other one is SKIPPED with its reason:

    no-manifest        RUN_DIR holds no readable run manifest (a run that did not finish, or not a run directory)
    inconsistent       the manifest does not list exactly one Project, or RUN_DIR/project.json is not that Project
    no-scene           the run wrote no optical scene (nothing to show)
    failed, cancelled  the Engine's execution outcome (simulation_result.json) is FAILED or CANCELLED (another one
                       that is not COMPLETED or PARTIAL: its name in lower case)
    no-outcome         the run states no execution outcome
    stale              the run is not of the Project's current content (``--project`` changed since the run)
    foreign            bound to a design: RUN_DIR (or the Project) lies outside the bound workspace, or RUN_DIR lies
                       outside the binding's working folder (``DSH_OSO_DESIGN_DIR``: another working copy's run)
    scratch            RUN_DIR lies inside a ``.os-optics`` store folder (the Kit's own working files)
    busy               another publication or ``live run`` holds RUN_DIR for longer than BUSY_WAIT_S
    channel            the live channel cannot be written
    refused:<CODE>     the channel refused the registration (an invalid binding, a finished design, ...)

Idempotent by the manifest's identity (``channel.file_identity``: digest, size and time): a run already published, by
an earlier adoption or by the ``live run`` that wrote it, is ALREADY with its case and attempt. A later run in the same
RUN_DIR moves a new manifest into place and is a new publication.

Provenance as ``live run`` takes it: the conversation (``capture.resolve_session``), the seat (OS_OPTICS_KIT_LIVE_AGENT)
and the design binding (``design_scope``: design, variant; the channel is then the bound workspace's). The channel is the one
``live run`` would use (OS_OPTICS_KIT_LIVE_CHANNEL, else the bound workspace's, else the Project's), and the case the
one ``live run`` of the same Project would join (``capture._undeclared_case``). Without ``--project`` the run's own
``project.json`` is registered as the Project.

A published run of a requirement (``record.resolve_scope``: the binding, else the current requirement of the
workspace the Project lies in) also becomes a node of its solution, as a ``live run`` of it does
(``record.run_node``): ``node`` then names it (``{"node_id", "label", "solution", "requirement", "created"}``) and the
attempt's end record links it; ``node_warning`` says why a run was not recorded (the publication stands). A run found
published already is recorded only when its attempt links no node yet. The node is committed by the process whose own
environment carries the requirement (the command line; ``adopt_run`` given another ``environ`` publishes only).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Mapping

from . import registry
from .channel import CHANNEL_ENV, default_label, design_channel, file_identity, project_channel

ADOPT_SCHEMA = "os-optics-kit.live.adopt"
#: How long a publication waits for another one (or a ``live run``) holding the run directory.
BUSY_WAIT_S = 5.0
#: Execution outcomes of a run that has a result to show (the Engine's ExecutionOutcome).
RESULT_OUTCOMES = ("COMPLETED", "PARTIAL")
#: ``status.validation_status`` of the manifest -> the exit code ``os-optics project run`` gave (cli_exit EXIT_CODES).
_EXIT_CODES = {"PASS": 0, "WARNING": 0, "NOT_APPLICABLE": 0, "FAIL": 1, "UNKNOWN": 2, "OUT_OF_MODEL_SCOPE": 3}


def _skipped(reason: str, **extra: Any) -> dict[str, Any]:
    return {"status": "SKIPPED", "reason": reason, **extra}


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def _listed(manifest: dict[str, Any], role: str) -> list[dict[str, Any]]:
    files = manifest.get("files")
    return [f for f in files if isinstance(f, dict) and f.get("role") == role] if isinstance(files, list) else []


def _outcome(run_dir: Path, manifest: dict[str, Any]) -> str | None:
    """The Engine's execution outcome of the run (``simulation_result.json``: ``outcome.execution.outcome``)."""
    names = [name for f in _listed(manifest, "simulation_result") if isinstance(name := f.get("name"), str)]
    for name in names or ["simulation_result.json"]:
        if "/" in name or "\\" in name:
            continue
        try:
            doc = json.loads((run_dir / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for holder in (doc, doc.get("outcome") if isinstance(doc, dict) else None):
            execution = holder.get("execution") if isinstance(holder, dict) else None
            value = execution.get("outcome") if isinstance(execution, dict) else None
            if isinstance(value, str):
                return value
    return None


def _has_scene(run_dir: Path, manifest: dict[str, Any]) -> bool:
    names = [name for f in _listed(manifest, "optical_scene") if isinstance(name := f.get("name"), str)]
    return any("/" not in n and "\\" not in n and (run_dir / n).is_file() for n in names) or \
        (run_dir / "optical_scene.json").is_file()


def _published(channel: Path, run_dir: Path, identity: dict[str, Any]) -> tuple[str, int, dict[str, Any]] | None:
    """``(case_id, attempt, start document)`` of an attempt whose end names exactly this manifest of this run
    directory: published already (by an adoption or by the ``live run`` that wrote it). An end record is written
    after its run's manifest, so only the end files not older than this one are read."""
    for case_id, n in registry.ends_since(channel, identity["mtime_ns"]):
        end = registry.read_end(channel, case_id, n)
        if not isinstance(end, dict) or end.get("run_manifest") != identity:
            continue
        doc = registry.read_attempt(channel, case_id, n) or {}
        try:
            recorded = registry.placed(end.get("run_dir"),
                                       registry.former_workspace(channel, case_id, n, doc, end), channel)
            same = isinstance(recorded, str) and Path(recorded).resolve() == run_dir
        except (OSError, ValueError):
            same = False
        if same and registry.read_case(channel, case_id) is not None:
            return case_id, n, doc
    return None


def _first_mtime(run_dir: Path, manifest: dict[str, Any]) -> float | None:
    times = []
    for entry in manifest.get("files") or []:
        name = entry.get("name") if isinstance(entry, dict) else None
        if isinstance(name, str) and "/" not in name and "\\" not in name:
            with contextlib.suppress(OSError):
                times.append((run_dir / name).stat().st_mtime)
    return min(times) if times else None


def adopt_run(run_dir: str | os.PathLike, project: str | os.PathLike | None = None, *,
              environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Publish the finished run in ``run_dir`` (module docstring); ``project`` is the Project file it ran (None: the
    run's own copy). Returns ``{"status": "PUBLISHED" | "ALREADY" | "SKIPPED", ...}``; never raises."""
    try:
        return _adopt(Path(run_dir), Path(project) if project is not None else None,
                      os.environ if environ is None else environ)
    except Exception as exc:  # noqa: BLE001 - a publication never fails the run it publishes
        return _skipped("error", error=f"{type(exc).__name__}: {str(exc)[:200]}")


def _adopt(run_dir: Path, project: Path | None, env: Mapping[str, str]) -> dict[str, Any]:
    from .. import design_scope
    from ..workflow_common import WorkflowError
    from . import capture, record

    try:
        binding = design_scope.current(env)
    except WorkflowError as exc:
        return _skipped(f"refused:{exc.code}")
    run_dir = run_dir.resolve()
    manifest_path = run_dir / "manifest.json"
    identity, manifest_bytes = registry._read_identified(manifest_path)
    try:
        manifest = json.loads((manifest_bytes or b"").decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        manifest = None
    if identity is None or not isinstance(manifest, dict):
        return _skipped("no-manifest")
    if any(part == ".os-optics" for part in run_dir.parts):
        return _skipped("scratch")
    project_path = project.resolve() if project is not None else run_dir / "project.json"
    try:
        scope = record.resolve_scope(project_path, env)
    except WorkflowError as exc:
        return _skipped(f"refused:{exc.code}")
    design = scope.design
    if binding is not None:
        workspace = design_scope.bound_workspace(binding).resolve()
        if not _inside(run_dir, workspace) or (project is not None and not _inside(project_path, workspace)):
            return _skipped("foreign", design=binding.design)
        # a working copy publishes its own runs only (its Project may be any file of the workspace: a user input)
        if binding.dir is not None and not _inside(run_dir, binding.dir.resolve()):
            return _skipped("foreign", design=binding.design)
    tagged = {"design": design} if design else {}
    try:
        run_bytes = (run_dir / "project.json").read_bytes()
    except OSError:
        return _skipped("inconsistent", **tagged)
    run_sha = hashlib.sha256(run_bytes).hexdigest()
    if registry._listed_project_sha256(manifest_bytes) != run_sha:
        return _skipped("inconsistent", **tagged)
    if not _has_scene(run_dir, manifest):
        return _skipped("no-scene", **tagged)
    outcome = _outcome(run_dir, manifest)
    if outcome is None:
        return _skipped("no-outcome", **tagged)
    if outcome not in RESULT_OUTCOMES:
        return _skipped(outcome.lower()[:40], **tagged)
    try:
        data = project_path.read_bytes() if project is not None else run_bytes
    except OSError:
        return _skipped("stale", **tagged)
    project_sha256 = hashlib.sha256(data).hexdigest()
    if run_sha != project_sha256 and not capture._engine_form_matches(run_bytes, data):
        return _skipped("stale", **tagged)  # the Project changed since this run: not its current result
    configured = (env.get(CHANNEL_ENV) or "").strip()
    channel = Path(configured).expanduser().resolve() if configured else (
        design_channel(env) or project_channel(project_path))
    lock = _wait_lock(run_dir)
    if lock is None:
        return _skipped("busy", **tagged)
    try:
        if file_identity(manifest_path) != identity:
            return _skipped("busy", **tagged)  # a new run moved in meanwhile: that run is published on its own
        try:
            found = _published(channel, run_dir, identity)
        except OSError:
            found = None
        if found is not None:
            case_id, n, doc = found
            recorded = doc.get("design") if registry.valid_design(doc.get("design")) else None
            result = {"status": "ALREADY", "case": case_id, "attempt": n,
                      **({"design": recorded} if recorded else {})}
            end = registry.read_end(channel, case_id, n) or {}
            if recorded == design and not isinstance(end.get("node_id"), str):
                result.update(_record(channel, case_id, n, project_path, run_dir, scope, env))
            return result
        result = _publish(channel, run_dir, project_path, data, project_sha256, run_sha, identity, manifest, outcome,
                          env, scope)
        if result["status"] == "PUBLISHED":
            result.update(_record(channel, result["case"], result["attempt"], project_path, run_dir, scope, env))
        return result
    finally:
        capture._release(lock)


def _record(channel: Path, case_id: str, n: int, project_path: Path, run_dir: Path, scope: Any,
            env: Mapping[str, str]) -> dict[str, Any]:
    """Record the published run as a node of its solution (module docstring): ``{"node": {...}}``,
    ``{"node_warning": {...}}`` or ``{}``. Total."""
    from . import capture, record

    if not scope.design or env is not os.environ:
        return {}
    found = record.run_node(project_path, run_dir, scope, attempt=(channel, case_id, n))  # linked without a search
    node = found.get("node")
    if node is not None:
        if found.get("linked_attempt") is None:
            capture._link_node(channel, case_id, n, node["node_id"])
        if scope.solution is None and node.get("solution"):
            # published before its requirement had a solution: the end says which one the node went to
            with contextlib.suppress(Exception):
                registry.amend_end(channel, case_id, n, {"solution": node["solution"]})
        return {"node": node}
    if found.get("warning") is not None:
        with contextlib.suppress(Exception):
            registry.amend_end(channel, case_id, n, {"node_warning": found["warning"]})
        return {"node_warning": found["warning"]}
    if found.get("skipped") is not None:
        with contextlib.suppress(Exception):
            registry.amend_end(channel, case_id, n, {"node_skipped": found["skipped"]})
    return {}


def _wait_lock(run_dir: Path) -> list[int] | None:
    from . import capture

    deadline = time.monotonic() + BUSY_WAIT_S
    while True:
        try:
            return capture._run_dir_lock(run_dir)
        except registry.LiveRunError:
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.1)


def _publish(channel: Path, run_dir: Path, project_path: Path, data: bytes, project_sha256: str, run_sha: str,
             identity: dict[str, Any], manifest: dict[str, Any], outcome: str, env: Mapping[str, str],
             scope: Any) -> dict[str, Any]:
    from . import capture

    design, variant = scope.design, scope.variant
    tagged = {"design": design} if design else {}
    session, _from, _warning = capture.resolve_session(None, env)
    agent_value = (env.get(capture.AGENT_ENV) or "").strip()
    agent = capture.fitted_name(agent_value) if agent_value else None
    changes = registry.edit_record(project_path, project_sha256)
    case_id = capture._undeclared_case(channel, project_path, changes, design, scope.solution)
    budget, wavelengths = capture._project_facts(data)
    try:
        registration = registry.register(
            channel, case_id, project_path, data, default_title=capture.fitted_name(default_label(project_path)),
            agent=agent, changes=changes, session=session, design=design, variant=variant,
            solution=scope.solution,
            solution_case=capture._solution_case(project_path, case_id, design, scope.solution), require_base=False)
        case_id = registration.case_id
    except registry.LiveRunError as exc:
        return _skipped(f"refused:{exc.code}", **tagged)
    except (registry.ChannelUnavailable, OSError):
        return _skipped("channel", **tagged)
    writer = registry.AttemptWriter(channel, case_id, registration.version_id)
    started_t = _first_mtime(run_dir, manifest)
    started_at, started_t = registry._stamp(started_t)
    recorded = manifest.get("status")
    status: dict[str, Any] = recorded if isinstance(recorded, dict) else {}
    n = writer.begin({
        "label": None, "agent": agent, "session": session, "project": project_path.as_posix(),
        "project_sha256": project_sha256, "document_sha256": registration.document_sha256,
        "engine_project": project_path.as_posix(), "run_dir": run_dir.as_posix(), "started_at": started_at,
        "started_t": started_t, "compute_budget": budget, "wavelengths_nm": wavelengths, "changes": changes,
        "engine_args": [], "adopted": True, **scope.fields()})
    if n is None:
        return _skipped("channel", **tagged)
    writer.end(exit_code=_EXIT_CODES.get(str(status.get("validation_status")), 0), run_dir=run_dir.as_posix(),
               execution_outcome=outcome, run_manifest=identity, run_project_sha256=run_sha, input_binding="exact",
               finished_t=identity["mtime_ns"] / 1e9)
    if writer.error is not None:
        return _skipped("channel", **tagged)
    return {"status": "PUBLISHED", "case": case_id, "attempt": n, **tagged}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        print(json.dumps({"error": {"code": "USAGE", "message": message}}), file=sys.stderr, flush=True)
        raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="python -m os_optics_kit.live.adopt",
                     description="Publish a finished 'os-optics project run' into the live channel (one JSON line).")
    parser.add_argument("run_dir", metavar="RUN_DIR", type=Path, help="the run's --out-dir")
    parser.add_argument("--project", type=Path, default=None, help="the Project file the run ran")
    args = parser.parse_args(argv)
    result = adopt_run(args.run_dir, args.project)
    sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
