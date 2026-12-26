"""What a design-tree node records: the Project object, its relative resources, its metrics with provenance, the
Engine and catalog pins and the identity a node id is the digest of. The Engine is imported inside the functions.

* Object bytes are ``os_optics.optical_view.canonical_json_bytes(project.payload())`` (the bytes a run writes as
  ``RUN/project.json``); the object's name is ``ProjectDocumentV2.content_hash()`` (osc1).
* Resources: every component ``modulator_pattern`` of kind ``FILE`` names a file beside the Project file (the
  Engine's project-directory rule); it is archived as an artifact (role ``resource``) and listed in
  ``identity.resources``. Any other string member named like a file reference (``FILE_REFERENCE_KEYS`` or a key
  ending in ``FILE_REFERENCE_SUFFIXES``) is refused (``RESOURCE_UNSUPPORTED``) so a future reference is never
  silently dropped.
* Metrics come from a saved run that is CURRENT for the Project (``--run``; its manifest, validation record and
  result are archived as evidence) or from a metrics file stating the Project hash it was computed for
  (``--metrics``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
import json
import math
import os
import re
from pathlib import Path, PureWindowsPath
from typing import Any

from .. import project_diff
from .. import workflow_common as wc
from . import store as st

FILE_REFERENCE_KEYS = ("file_name", "file", "path", "uri", "url", "filename")
FILE_REFERENCE_SUFFIXES = ("_file", "_path", "_uri")
#: Run files archived as evidence of run metrics: (role, file name); a file the run lacks is skipped.
RUN_EVIDENCE = (("run.manifest", "manifest.json"), ("run.record", "local_validation.json"),
                ("run.result", "simulation_result.json"))
#: A value with a URL scheme (``https://...``, ``data:...``) names no file beside the Project.
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+:")
METRIC_ITEM_KEYS = ("id", "metric", "value", "unit", "bounds", "value_kind", "value_basis", "status", "assessment")


@dataclass
class Blob:
    """Bytes to archive as an artifact."""

    role: str
    name: str
    data: bytes = field(repr=False)

    @cached_property
    def sha256(self) -> str:  # hashed once (never again under the lock)
        return wc.sha256_bytes(self.data)

    @property
    def ext(self) -> str:
        return st.artifact_ext(self.name)

    def ref(self) -> dict:
        return {"role": self.role, "sha256": self.sha256, "size": len(self.data), "ext": self.ext, "name": self.name}


@dataclass
class LoadedProject:
    path: Path
    payload: dict
    data: bytes = field(repr=False)
    project_hash: str
    pinned_catalog: str | None


def engine_refusal(exc: Exception) -> wc.WorkflowError:
    """A ``WorkflowError`` carrying the Engine's own code and message (``LocalRunError``)."""
    problems = [p.as_dict() for p in getattr(exc, "problems", ()) or ()]
    code = problems[0]["code"] if problems and isinstance(problems[0].get("code"), str) else "PROJECT_INVALID"
    return wc.WorkflowError(code, f"the Engine refuses the Project: {exc}", problems=problems)


def load_project_file(path: str | os.PathLike) -> LoadedProject:
    """Load and canonicalize a Project file (an Engine refusal keeps the Engine's code)."""
    path = Path(path)
    wc.refuse_unreadable(path, kind="file")  # a closed input is READ_DENIED, not a missing one
    if not path.is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"no Project file {path.as_posix()}", path=path.as_posix())
    from os_optics.local import LocalRunError, load_project, pinned_catalog_version
    from os_optics.optical_view import canonical_json_bytes

    try:
        model = load_project(path)
        payload = model.payload()
        return LoadedProject(path, payload, canonical_json_bytes(payload), model.content_hash(),
                             pinned_catalog_version(model))
    except LocalRunError as exc:
        raise engine_refusal(exc) from None


def object_problem(data: bytes, project_hash: str) -> str | None:
    """Why object bytes are not the Project ``project_hash`` (the Engine re-reads them), or None."""
    from os_optics.local import LocalRunError, load_project

    try:
        json.loads(data.decode("utf-8"))
        actual = load_project(data).content_hash()
    except (UnicodeDecodeError, ValueError, TypeError, LocalRunError):
        return "not a valid Project"
    return None if actual == project_hash else f"osc1 {actual}"


def engine_available() -> bool:
    try:
        import os_optics.local  # noqa: F401
    except ImportError:
        return False
    return True


def plain_name(name: Any) -> bool:
    """A bare file name: no directory part, not '.' or '..', no drive or stream separator."""
    return (isinstance(name, str) and bool(name) and name not in (".", "..") and "/" not in name
            and "\\" not in name and ":" not in name and not PureWindowsPath(name).drive and Path(name).name == name)


def resources(payload: dict, base: Path) -> list[tuple[dict, Blob]]:
    """``[(identity.resources entry, Blob)]`` of the Project's FILE modulator patterns, read from ``base`` (the
    Project file's directory) and checked against the hashes the Project states."""
    out = []
    for index, component in enumerate(payload.get("components") or ()):
        pattern = component.get("modulator_pattern") if isinstance(component, dict) else None
        if not (isinstance(pattern, dict) and pattern.get("kind") == "FILE"):
            continue
        pointer = f"/components/{index}/modulator_pattern"
        name = pattern.get("file_name")
        if not isinstance(name, str) or not plain_name(name):
            raise wc.WorkflowError("RESOURCE_UNSUPPORTED", f"{pointer}/file_name must be a plain file name beside "
                                   f"the Project, not {name!r}", pointer=f"{pointer}/file_name", value=name)
        file = base / name
        if not file.is_file():
            raise wc.WorkflowError("RESOURCE_MISSING", f"{name} (the pattern file of {pointer}) is not in "
                                   f"{base.as_posix()}", path=name, pointer=pointer, base=base.as_posix())
        data = file.read_bytes()
        actual = wc.sha256_bytes(data)
        if pattern.get("sha256") != actual:
            raise wc.WorkflowError("RESOURCE_HASH_MISMATCH", f"{name} does not have the sha256 {pointer} states",
                                   path=name, pointer=pointer, expected=pattern.get("sha256"), actual=actual)
        out.append(({"path": name, "sha256": actual, "size": len(data), "kind": "modulator_pattern",
                     "pointer": pointer}, Blob("resource", name, data)))
    return sorted(out, key=lambda item: (item[0]["path"], item[0]["pointer"]))


def refuse_other_references(payload: dict, allowed: set[str]) -> None:
    """``RESOURCE_UNSUPPORTED`` for a string member named like a file reference other than the ``allowed``
    pointers (the FILE patterns' ``file_name``)."""
    stack: list[tuple[Any, str]] = [(payload, "")]
    while stack:
        value, pointer = stack.pop()
        if isinstance(value, dict):
            for key, item in value.items():
                here = f"{pointer}/{project_diff.escape(key)}"
                if (isinstance(item, str) and (key in FILE_REFERENCE_KEYS or key.endswith(FILE_REFERENCE_SUFFIXES))
                        and here not in allowed and not _URL.match(item)):
                    raise wc.WorkflowError(
                        "RESOURCE_UNSUPPORTED", f"{here} looks like a file reference the design tree cannot archive "
                        "(only FILE modulator patterns are archived as resources)", pointer=here, value=item)
                stack.append((item, here))
        elif isinstance(value, list):
            stack.extend((item, f"{pointer}/{index}") for index, item in enumerate(value))


def artifact_blob(role: str, path: str | os.PathLike) -> Blob:
    """A caller's ``--artifact ROLE=FILE``."""
    if not st.role_valid(role):
        raise wc.WorkflowError("ARTIFACT_ROLE_INVALID", f"invalid artifact role {role!r}: use 1-64 characters a-z, "
                               "0-9, '_', '.' or '-', starting with a letter", role=role)
    path = Path(path)
    wc.refuse_unreadable(path, kind="file")
    if not path.is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"no artifact file {path.as_posix()}", path=path.as_posix(),
                               role=role)
    return Blob(role, path.name, path.read_bytes())


def _finite(value: Any) -> Any:
    return value if not isinstance(value, float) or math.isfinite(value) else None


#: The Engine's record of a run that stopped before it completed (read with the run, as the Engine reads it).
RUN_STOPPED_FILE = "run_stopped.json"


def run_files(run_dir: Path) -> dict[str, bytes]:
    """The saved run's files, read once: ``manifest.json``, then the files it lists, the evidence files and
    ``run_stopped.json`` (the names the Engine's run-directory reader reads). Freshness, the summary, the metrics and
    the archived evidence are all taken from these bytes, so they are one generation of the run: a run replaced while
    it is read gives files that do not verify against the manifest read here, and is refused."""
    def unreadable(message: str) -> wc.WorkflowError:
        return wc.WorkflowError("RUN_NOT_READABLE", message, run_dir=run_dir.as_posix())

    try:
        manifest = (run_dir / "manifest.json").read_bytes()
    except FileNotFoundError:
        raise unreadable(f"{run_dir.as_posix()} is not a saved run directory (no manifest.json)") from None
    except OSError as exc:
        raise wc.denied_read(exc) or unreadable(f"cannot read {run_dir.as_posix()}/manifest.json: {exc}") from None
    try:
        document = json.loads(manifest)
    except (ValueError, RecursionError):
        raise unreadable(f"{run_dir.as_posix()}/manifest.json is not JSON") from None
    from os_optics.local.configurations import is_configurations_manifest

    if is_configurations_manifest(document):
        raise unreadable(f"{run_dir.as_posix()} is a run of a Project with configurations (one run directory per "
                         "configuration); the design tree takes the metrics of an ordinary run, or a metrics file")
    listed = document.get("files") if isinstance(document, dict) else None
    names = [entry.get("name") for entry in listed if isinstance(entry, dict)] if isinstance(listed, list) else []
    files = {"manifest.json": manifest}
    for name in (*names, *(name for _role, name in RUN_EVIDENCE), RUN_STOPPED_FILE):
        if not isinstance(name, str) or not plain_name(name) or name in files:
            continue
        try:
            files[name] = (run_dir / name).read_bytes()
        except FileNotFoundError:
            continue  # a listed file that is missing is the integrity check's to report
        except OSError as exc:
            raise wc.denied_read(exc) or unreadable(f"cannot read {run_dir.as_posix()}/{name}: {exc}") from None
    return files


def run_metrics(project: LoadedProject, run_dir: str | os.PathLike) -> tuple[dict, list[Blob]]:
    """Metrics and evidence of a saved run that is CURRENT for the Project (``METRICS_STALE`` otherwise).

    The Project is the one ``commit`` loaded (its canonical payload, never its file again), and the run is one read
    of its files (``run_files``): the freshness answer, the metric values, the provenance and the archived evidence
    bytes all describe that Project and that generation of the run. The run's identity is then checked once more
    from the summary of the same bytes; a disagreement refuses the run (``METRICS_STALE``) rather than mixing them."""
    run_dir = Path(run_dir)
    wc.refuse_unreadable(run_dir, kind="dir")  # a closed run is READ_DENIED, not a missing one
    if not run_dir.is_dir():
        raise wc.WorkflowError("RUN_NOT_READABLE", f"{run_dir.as_posix()} is not a saved run directory (no "
                               "manifest.json)", run_dir=run_dir.as_posix())
    files = run_files(run_dir)

    def unreadable(exc: Exception) -> wc.WorkflowError:
        return wc.WorkflowError("RUN_NOT_READABLE", f"cannot read the run {run_dir.as_posix()}: {exc}",
                                run_dir=run_dir.as_posix())

    try:
        fresh = wc.freshness(project.payload, files)
    except wc.WorkflowError:
        raise
    except Exception as exc:  # noqa: BLE001 - whatever the Engine cannot read
        raise unreadable(exc) from None
    run_block = fresh.get("run") or {}
    if fresh.get("freshness") != "CURRENT":
        raise wc.WorkflowError(
            "METRICS_STALE", f"the run {run_dir.as_posix()} is {fresh.get('freshness')} for the Project "
            f"({', '.join(fresh.get('reasons') or []) or 'no reason given'}); run the Project again",
            freshness=fresh.get("freshness"), reasons=fresh.get("reasons") or [],
            run_project_hash=run_block.get("project_hash"), project_hash=project.project_hash)
    try:
        _summary, fields = wc.read_saved_run(run_dir, require_integrity=True, files=files)
    except wc.WorkflowError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise unreadable(exc) from None
    identity = fields.get("identity") or {}
    current = fresh.get("current") or {}
    stated = {"project_hash": (project.project_hash, current.get("project_hash"), run_block.get("project_hash"),
                               identity.get("project_hash")),
              "engine_input_hash": (current.get("engine_input_hash"), run_block.get("engine_input_hash"),
                                    identity.get("input_hash"))}
    differing = [key for key, values in stated.items() if len(set(values)) != 1 or values[0] is None]
    if differing:
        raise wc.WorkflowError(
            "METRICS_STALE", f"the run {run_dir.as_posix()} does not state one identity for the committed Project "
            f"({', '.join(differing)} differ); run the Project again", freshness="HISTORICAL",
            reasons=["RUN_IDENTITY_MISMATCH"], run_project_hash=identity.get("project_hash"),
            project_hash=project.project_hash)
    items = []
    for target in fields.get("targets") or ():
        items.append({"id": target.get("id"), "metric": target.get("metric"), "value": _finite(target.get("value")),
                      "unit": target.get("unit"), "bounds": target.get("bounds"),
                      "value_kind": wc.target_value_use(target)["kind"], "value_basis": target.get("value_basis"),
                      "status": target.get("status"), "assessment": target.get("assessment")})
    evidence = [Blob(role, name, files[name]) for role, name in RUN_EVIDENCE if name in files]
    provenance = {"source": "run", "project_hash": project.project_hash,
                  "engine_input_hash": identity.get("input_hash"),
                  "engine_build_id": identity.get("engine_build_id") or run_block.get("engine_build_id"),
                  "engine_version": identity.get("engine_version"),
                  "catalog_version": identity.get("catalog_version"), "result_hash": identity.get("result_hash"),
                  "freshness": "CURRENT", "evidence": [blob.sha256 for blob in evidence]}
    return {"items": sorted(items, key=lambda item: str(item["id"])), "provenance": provenance}, evidence


def file_metrics(project: LoadedProject, path: str | os.PathLike) -> tuple[dict, Blob]:
    """Metrics of a metrics file (module docstring) computed for this Project (``METRICS_STALE`` otherwise)."""
    path = Path(path)
    wc.refuse_unreadable(path, kind="file")
    if not path.is_file():
        raise wc.WorkflowError("INPUT_NOT_FOUND", f"no metrics file {path.as_posix()}", path=path.as_posix())
    data = path.read_bytes()

    def invalid(message: str) -> wc.WorkflowError:
        return wc.WorkflowError("METRICS_INVALID", f"{path.as_posix()}: {message}", path=path.as_posix())

    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise invalid(f"not JSON ({exc})") from None
    if not isinstance(doc, dict):
        raise invalid("a metrics file is a JSON object {project_hash, metrics, ...}")
    stated = doc.get("project_hash")
    if not isinstance(stated, str) or not stated:
        raise invalid("project_hash (the osc1 hash of the Project the metrics were computed for) is required")
    if stated != project.project_hash:
        raise wc.WorkflowError("METRICS_STALE", f"{path.as_posix()} was computed for Project {stated}, not for the "
                               f"committed Project {project.project_hash}", freshness="HISTORICAL",
                               reasons=["PROJECT_CHANGED"], metrics_project_hash=stated,
                               project_hash=project.project_hash)
    raw = doc.get("metrics")
    if isinstance(raw, dict):
        entries = [{"id": key, **item} if isinstance(item, dict) else item for key, item in raw.items()]
    elif isinstance(raw, list):
        entries = raw
    else:
        raise invalid("metrics is a list of {id, value, ...} or an object {id: {value, ...}}")
    items, seen = [], set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"]:
            raise invalid("every metric is an object with a non-empty string id")
        value = entry.get("value")
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise invalid(f"metric {entry['id']!r}: value is a number or null")
        for key in ("metric", "unit", "value_kind", "status", "assessment"):
            if entry.get(key) is not None and not isinstance(entry[key], str):
                raise invalid(f"metric {entry['id']!r}: {key} is a string or null")
        if entry.get("bounds") is not None and not isinstance(entry["bounds"], dict):
            raise invalid(f"metric {entry['id']!r}: bounds is an object (e.g. {{\"max\": 0.03}}) or null")
        if entry["id"] in seen:
            raise invalid(f"metric {entry['id']!r} is listed twice")
        seen.add(entry["id"])
        items.append({key: _finite(entry.get(key)) for key in METRIC_ITEM_KEYS})
    blob = Blob("metrics", path.name, data)
    provenance = {"source": "file", "project_hash": stated,
                  **{key: doc.get(key) if isinstance(doc.get(key), str) else None
                     for key in ("engine_input_hash", "engine_build_id", "engine_version", "catalog_version",
                                 "result_hash")},
                  "freshness": "CURRENT", "evidence": [blob.sha256]}
    return {"items": sorted(items, key=lambda item: item["id"]), "provenance": provenance}, blob


def engine_block() -> dict:
    engine = wc.engine_identity()
    return {"version": engine["engine_version"], "build_id": engine["engine_build_id"]}


def catalog_block(pinned: str | None) -> dict:
    """The Project's pinned catalog release and the active one (never the network)."""
    try:
        active = wc.catalog_identity()
    except Exception:  # noqa: BLE001 - no catalog store: no active release
        active = {}
    available = bool(active.get("available"))
    return {"pinned_version": pinned, "active_version": active.get("catalog_version") if available else None,
            "active_sha256": active.get("sha256") if available else None}


def edit_block(base_id: str | None, base_payload: dict | None, payload: dict, message: str | None) -> dict:
    """``identity.edit``: the change from the first parent's Project (pointers and labels; no values)."""
    if base_id is None or base_payload is None:
        return {"message": message, "base": None, "changes": []}
    changes = [{"pointer": entry["pointer"], "path": entry["path"], "change": entry.get("change")}
               for entry in project_diff.diff(base_payload, payload)]
    return {"message": message, "base": base_id, "changes": changes}


def identity_of(*, parents: list[str], project: dict, edit: dict, metrics: dict | None, engine: dict, catalog: dict,
                artifacts: list[dict], resources: list[dict], prescription: dict | None = None) -> dict:
    """The JSON-safe identity (its canonical digest is the node id)."""
    unique = {(ref["role"], ref["sha256"], ref["name"]): ref for ref in artifacts}
    return wc.json_safe({"parents": list(parents), "project": project, "edit": edit, "metrics": metrics,
                         "engine": engine, "catalog": catalog,
                         **({"prescription": prescription} if prescription else {}),
                         "artifacts": [unique[key] for key in sorted(unique)],
                         "resources": sorted(resources, key=lambda ref: (ref["path"], ref["pointer"]))})


def node_document(identity: dict) -> dict:
    return {"schema": st.NODE_SCHEMA, "schema_version": 1, "node_id": wc.canonical_digest(identity),
            "identity": identity, "recorded": st.recorded_block()}


def node_bytes(document: dict) -> bytes:
    """The stored form of a node document: sorted keys, one-space indent, ASCII, final LF."""
    return (json.dumps(wc.json_safe(document), sort_keys=True, indent=1, ensure_ascii=True, allow_nan=False)
            + "\n").encode("ascii")
