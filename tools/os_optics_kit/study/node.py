"""A finished study is one node of the design tree.

When ``sweep``, ``sensitivity``, ``tolerance``, ``zoom``, ``optimize`` or ``study run`` finishes a study of a Project
that belongs to a requirement (``live.record.resolve_scope``: a host's binding, else the current requirement of the
workspace the Project lies in), the command records it by itself: one node on the Project's solution, holding the
study's Project and the study's result summary as an artifact of role ``study.result`` (``live.record.study_node``;
provenance ``auto`` / ``kind: study``, no mark). The samples of a study are never nodes: the study's folder is their
record.

    sweep, sensitivity, tolerance, study run   the base Project the study analysed, with STUDY_DIR/summary.json
    zoom                                       the Project it wrote (OUT/project.json), with OUT/trajectory.json
    optimize                                   the best Project it wrote (OUT/best-project.json; else the base
                                               Project), with OUT/result.json

``optimize --commit-best`` runs the best Project and commits that run on purpose; that node is the study's (it carries
the result under ``study.result`` too) and no second one is made. A run of the best Project made later is a node of
its own, as every finished run is.

The command's own document gains ``node`` (``{"node_id", "label", "solution", "requirement", "created"}``) when a
node was recorded. Nothing here ever fails a study: a study of no requirement, a planned or cancelled one, a study
whose Project is no file (a builder) records nothing, silently; a commit that is refused or fails prints one
``{"warning": {"code": "NODE_NOT_RECORDED", ...}}`` line on stderr and the study's result and exit code stand.

A result summary larger than ``RESULT_MAX_BYTES`` is archived without its long lists (the per-sample rows: the
study's folder holds them), with their lengths under ``lists_left_out``.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Iterator

from .. import _tempdir
from .. import workflow_common as wc

__all__ = ["RESULT_MAX_BYTES", "UNFINISHED", "record", "record_optimize", "record_planned", "record_zoom"]

#: A study's result summary is archived whole up to this size, else without its long lists.
RESULT_MAX_BYTES = 2 * 1024 * 1024
#: Lists longer than this are left out of a summary that is too large.
LIST_MAX = 20
#: Statuses of a study command that did not finish a study (planned only, sample set only, cancelled, interrupted).
UNFINISHED = ("PLANNED", "DRAWN", "CANCELLED", "INTERRUPTED", "NO_RESULT")
_LABELS = {"sweep": "Sweep", "sensitivity": "Sensitivity study", "tolerance": "Tolerance study",
           "candidates": "Candidate comparison", "zoom": "Zoom study", "optimize": "Optimization", "study": "Study"}
#: The kind a planned study's ``study.json`` records -> the study's short name here.
_PLANNED_KINDS = {"opensci-example.parameter-sweep": "sweep", "opensci-example.sensitivity": "sensitivity",
                  "opensci-example.tolerance-study": "tolerance", "os-optics-kit.candidate-study": "candidates"}


def _warn(warning: dict[str, Any]) -> None:
    with contextlib.suppress(OSError, ValueError):
        print(json.dumps({"warning": warning}, separators=(",", ":"), default=str), file=sys.stderr, flush=True)


@contextlib.contextmanager
def _bounded(result_file: Path) -> Iterator[Path]:
    """``result_file``, or a copy without its long lists when it is larger than ``RESULT_MAX_BYTES`` (a temporary
    file of the same name, removed afterwards)."""
    if result_file.stat().st_size <= RESULT_MAX_BYTES:
        yield result_file
        return
    document = wc.read_json(result_file)
    left_out = {}
    if isinstance(document, dict):
        for key, value in list(document.items()):
            if isinstance(value, list) and len(value) > LIST_MAX:
                left_out[key] = len(value)
                del document[key]
        document["lists_left_out"] = left_out
        document["lists_left_out_note"] = ("this summary is the study's own without its long lists; the study's "
                                           "folder holds them")
    with _tempdir.TemporaryDirectory(prefix="os-optics-study-") as folder:
        reduced = Path(folder) / result_file.name
        wc.write_json(reduced, document)
        yield reduced


def record(kind: str, project: str | os.PathLike | None, result_file: str | os.PathLike, document: dict[str, Any], *,
           message: str | None = None) -> dict[str, Any]:
    """Record a finished study as one node (module docstring) and name it in ``document`` (``node``), which is
    returned. ``project``: the study's Project file (None, or a file that is not there: nothing is recorded);
    ``result_file``: its result summary. Total."""
    try:
        if project is None or not Path(project).is_file() or not Path(result_file).is_file():
            return document
        from ..live import record as live_record

        with _bounded(Path(result_file)) as summary:
            found = live_record.study_node(project, summary, kind=kind, message=message or _LABELS.get(kind),
                                           shown_result=result_file)
    except Exception as exc:  # noqa: BLE001 - recording a study never fails the study
        from ..live.record import study_hint, warning_of

        found = {"warning": warning_of(exc, f"the {kind} study", study_hint(None, project or "PROJECT.json",
                                                                             result_file))}
    if found.get("node") is not None:
        document["node"] = found["node"]
    elif found.get("warning") is not None:
        _warn(found["warning"])
    return document


def _samples(summary: dict[str, Any]) -> str:
    requested = (summary.get("counts") or {}).get("requested") if isinstance(summary.get("counts"), dict) else None
    return f": {requested} samples" if isinstance(requested, int) and not isinstance(requested, bool) else ""


#: How many folders above a study's folder are searched for its base Project (``_base_candidates``).
BASE_SEARCH_DEPTH = 8


def _base_candidates(study_dir: Path, named: str) -> list[Path]:
    """Where the base Project ``named`` (``study.json`` ``base_project.file``: the path as given when the study was
    planned, usually relative to the folder the planning command ran in) may be: as given (from the current folder),
    beside the study, and in the folders above the study's (the planning command's folder holds the study's folder
    when ``--out`` was relative to it). In that order, each once."""
    given = Path(named)
    if given.is_absolute():
        return [given]
    places = [given, study_dir / given]
    try:
        above = list(study_dir.resolve().parents)[:BASE_SEARCH_DEPTH]
    except (OSError, RuntimeError):
        above = []
    places += [folder / given for folder in above]
    out: dict[str, Path] = {}
    for place in places:
        try:
            out.setdefault(str(place.resolve()), place)
        except (OSError, RuntimeError):
            continue
    return list(out.values())


def record_planned(study_dir: str | os.PathLike, document: dict[str, Any]) -> dict[str, Any]:
    """Record the finished, aggregated study in ``study_dir`` (a sweep, sensitivity or tolerance study, also one that
    ``study run`` executed): its base Project file (``study.json`` ``base_project.file``, ``_base_candidates``: the
    first that still holds what the study analysed) with ``summary.json``. ``document``: the command's own document
    (its ``status`` says whether the study finished), which is returned. A base Project that is no file, or a file
    that no longer holds what the study analysed, records nothing; when the study belongs to a requirement a warning
    says why (``BASE_PROJECT_CHANGED``, ``BASE_PROJECT_NOT_FOUND``). Total."""
    try:
        if not isinstance(document, dict) or document.get("status") in UNFINISHED:
            return document
        study_dir = Path(study_dir)
        study = wc.read_json(study_dir / "study.json")
        kind = _PLANNED_KINDS.get(str(study.get("kind")), "study")
        base = study.get("base_project") or {}
        named = base.get("file")
        if not isinstance(named, str) or not named:
            return document
        stated = base.get("document_sha256")
        found = [path for path in _base_candidates(study_dir, named) if path.is_file()]
        project = next((path for path in found if not isinstance(stated, str)
                        or wc.canonical_digest(wc.in_configuration(wc.read_json(path), base.get("configuration")))
                        == stated), None)
        if project is None:
            from ..live import record as live_record

            # only a study that would have been recorded warns: its base Project's, or its own folder's, requirement
            scope = live_record.resolve_scope(study_dir / "study.json")
            ours = scope.design
            if found:
                if ours or live_record.resolve_scope(found[0]).design:
                    _warn({"code": live_record.NOT_RECORDED, "reason": "BASE_PROJECT_CHANGED",
                           "message": f"the {kind} study finished, but it was not recorded in the design tree: "
                                      f"{found[0].as_posix()} no longer holds the Project the study analysed (it "
                                      "was edited meanwhile). The study's result is not affected"})
            elif ours:
                # the study's own scope: the command records it on the study's requirement wherever it is run
                hint = live_record.study_hint(scope, "PROJECT.json", study_dir / "summary.json", placeholder=True)
                _warn({"code": live_record.NOT_RECORDED, "reason": "BASE_PROJECT_NOT_FOUND",
                       "message": f"the {kind} study finished, but it was not recorded in the design tree: its base "
                                  f"Project {named!r} (named as the study was planned) is found neither from "
                                  f"{Path.cwd().as_posix()} nor beside the study or in a folder above it. The "
                                  f"study's result is not affected; to record it, run '{hint}', PROJECT.json "
                                  "replaced by the base Project file"})
            return document
        summary = wc.read_json(study_dir / "summary.json")
        message = f"{_LABELS[kind]}{_samples(summary if isinstance(summary, dict) else {})}"
    except Exception:  # noqa: BLE001 - a study folder that cannot be read records nothing
        return document
    return record(kind, project, study_dir / "summary.json", document, message=message)


def record_zoom(out: str | os.PathLike, trajectory: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    """Record a finished zoom study: the Project it wrote (``OUT/project.json``) with ``OUT/trajectory.json``."""
    try:
        if trajectory.get("status") in UNFINISHED:
            return document
        count = len(trajectory.get("samples") or ())
        message = f"{_LABELS['zoom']}: {count} focal lengths"
        out = Path(out)
    except Exception:  # noqa: BLE001
        return document
    return record("zoom", out / "project.json", out / "trajectory.json", document, message=message)


def record_optimize(out: str | os.PathLike, result: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    """Record a finished optimization: the best Project it wrote (``OUT/best-project.json``), else the base Project
    file when it still holds what was optimized, with ``OUT/result.json``."""
    try:
        if result.get("status") in UNFINISHED:
            return document
        out = Path(out)
        evaluations = (result.get("counts") or {}).get("evaluations")
        if result.get("best") is not None:
            project: Path | None = out / "best-project.json"
            message = f"{_LABELS['optimize']}: best of {evaluations} evaluations"
        else:
            source = ((result.get("identity") or {}).get("project") or {})
            named = source.get("file")
            project = Path(named) if isinstance(named, str) and named else None
            if project is not None and (not project.is_file() or wc.sha256_file(project) != source.get("sha256")):
                project = None
            message = f"{_LABELS['optimize']}: no feasible design in {evaluations} evaluations"
    except Exception:  # noqa: BLE001
        return document
    return record("optimize", project, out / "result.json", document, message=message)
