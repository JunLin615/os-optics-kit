"""The design-tree operations (``os-optics-kit node ...`` calls these; one implementation).

Every function takes the keyword ``workspace`` (default: the nearest directory holding ``.os-optics/VERSION``, else
the current directory) and raises ``workflow_common.WorkflowError`` with a stable code on refusal. Results are
JSON-safe dicts with ``status`` ``COMPLETED`` (``read_events`` returns a list, ``resolve`` a node id, ``schema`` and
``show(project=True)`` a document).
"""

from __future__ import annotations

import heapq
import json
import os
from pathlib import Path
import re
from typing import Any, Iterable, Sequence

from .. import design_scope
from .. import project_diff
from .. import workflow_common as wc
from . import nodes as nd
from . import schemas
from . import store as st

PathLike = str | os.PathLike
_PREFIX = re.compile(r"[0-9a-f]{6,63}")
_WALK = re.compile(r"(.+?)~([0-9]*)")


# --------------------------------------------------------------------------------------------- resolution

def _split(ref: str) -> tuple[str, int]:
    match = _WALK.fullmatch(ref)
    if match is None:
        return ref, 0
    return match.group(1), int(match.group(2) or 1)


def _base_node(store: st.TreeStore, base: str, ref: str) -> str:
    if base == "HEAD":
        branch, node_id = store.head()
        if node_id is None:
            raise wc.WorkflowError("REF_NOT_FOUND", f"HEAD has no node yet (branch {branch!r} has no commit)"
                                   if branch else "HEAD does not exist", ref=ref)
        return node_id
    if st.branch_problem(base) is None:
        node_id = store.read_ref(base)
        if node_id is not None:
            return node_id
    if st.HEX64.fullmatch(base):
        if store.has_node(base):
            return base
        raise wc.WorkflowError("NODE_NOT_FOUND", f"no node {base} in the design tree", ref=ref, node_id=base)
    if _PREFIX.fullmatch(base):
        candidates = [node_id for node_id in store.node_ids() if node_id.startswith(base)]
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            raise wc.WorkflowError("REF_AMBIGUOUS", f"{base} is the prefix of {len(candidates)} nodes; give more "
                                   "characters", ref=ref, candidates=candidates[:20])
    raise wc.WorkflowError("REF_NOT_FOUND", f"{ref!r} is no branch, node id or unique node-id prefix (6 or more hex "
                           "characters)", ref=ref)


def _resolve(store: st.TreeStore, ref: Any) -> str:
    if not isinstance(ref, str) or not ref:
        raise wc.WorkflowError("REF_NOT_FOUND", f"{ref!r} is not a ref", ref=ref)
    base, steps = _split(ref)
    node_id = _base_node(store, base, ref)
    store.read_node(node_id)
    for step in range(steps):
        parents = store.read_node(node_id)["identity"]["parents"]
        if not parents:
            raise wc.WorkflowError("REF_NOT_FOUND", f"{ref!r} walks past the root {node_id} ({step} of {steps} "
                                   "first parents exist)", ref=ref)
        node_id = parents[0]
        store.read_node(node_id)
    return node_id


def resolve(ref: str, *, workspace: PathLike | None = None) -> str:
    """The node id of ``ref``: ``HEAD``, a branch, a node id, a unique node-id prefix (>= 6 hex), each with an
    optional ``~N`` (N first parents back). A branch name wins over a prefix."""
    return _resolve(st.open_store(workspace), ref)


def _expected(store: st.TreeStore, expect: str) -> str | None:
    return None if expect == "none" else _resolve(store, expect)


def _changed(branch: str, expected: str | None, actual: str | None) -> wc.WorkflowError:
    return wc.WorkflowError("REF_CHANGED", f"branch {branch!r} is at {actual or 'nothing (absent)'}, not at the "
                            f"expected {expected or 'nothing (absent)'}; read it again and retry", branch=branch,
                            expected=expected, actual=actual)


def _protect(store: st.TreeStore, branch: str, old: str | None) -> None:
    """A variant-bound process (``store.variant``) writes its own branch: moving another existing branch of the design
    (the baseline others work from) is refused. Called under the lock with the branch's current head ``old``."""
    if store.variant is not None and branch != store.variant and old is not None:
        raise wc.WorkflowError("VARIANT_BASELINE_PROTECTED", f"this agent works on variant {store.variant!r} of "
                               f"design {store.design}: branch {branch!r} is another working copy's or the design's "
                               f"baseline; commit to {store.variant!r} (the default) instead", branch=branch,
                               variant=store.variant, design=store.design)


def _with_recovered(result: dict, recovered: dict) -> dict:
    if recovered:
        result["recovered"] = recovered
    return result


# --------------------------------------------------------------------------------------------- commit

def _artifact_arg(item: Any) -> nd.Blob:
    if isinstance(item, str):
        role, sep, path = item.partition("=")
        if not sep or not path:
            raise wc.WorkflowError("ARGUMENTS_INVALID", f"an artifact is ROLE=FILE, not {item!r}", artifact=item)
        return nd.artifact_blob(role, path)
    role, path = item
    return nd.artifact_blob(role, path)


def _same_content(a: dict, b: dict) -> bool:
    """Equal identities apart from ``parents`` and the edit's base and changes (the message must match)."""
    def strip(identity: dict) -> dict:
        return {key: value for key, value in identity.items() if key not in ("parents", "edit")}

    return strip(a) == strip(b) and (a.get("edit") or {}).get("message") == (b.get("edit") or {}).get("message")


def commit(project: PathLike, *, workspace: PathLike | None = None, branch: str | None = None,
           parents: Sequence[str] | None = None, message: str | None = None, metrics: PathLike | None = None,
           run: PathLike | None = None, artifacts: Iterable[Any] = (), expect_head: str | None = None,
           lock_wait_s: float | None = None) -> dict:
    """Record the Project file ``project`` as a node and move a branch to it (one transaction).

    ``branch``: the target (default the variant a host bound the process to, else the branch HEAD names; a detached
    HEAD refuses with ``HEAD_DETACHED``); a variant-bound process cannot move another existing branch
    (``VARIANT_BASELINE_PROTECTED``).
    ``parents``: None -> the branch's head, else HEAD's node, else a root; ``[]`` (or ``["none"]``) -> a root; else
    refs. ``metrics`` (a metrics file) and ``run`` (a saved run CURRENT for the Project) are exclusive.
    ``artifacts``: ``"ROLE=FILE"`` strings or ``(role, path)`` pairs. ``expect_head``: the branch head the caller
    expects (a ref, or ``"none"``: the branch must not exist), else ``REF_CHANGED``; by default (parents not
    given) the commit expects the branch where it read it, absent included. Repeating a commit of the same content on the
    same branch returns the existing node (``created`` and ``ref_updated`` false).

    Every successful commit (a repeat included) records who made it in the store's ``provenance.jsonl`` under the
    lock (``store`` module docstring): the host-attested actor, the branch and the ``run`` directory. With ``run``,
    the live attempt that published exactly that run (its end names the run directory and its current manifest, of
    this commit's design, or of no design when unbound) is linked to the node (``node_id`` on its end record, the
    link the Viewer's tree source reads; never an attempt already linked to another node); ``linked_attempt`` names
    it (``<case>/<n>``), None when no attempt matched."""
    if metrics is not None and run is not None:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "--metrics and --run are exclusive: give one source of metrics")
    if branch is not None:
        st.check_branch(branch)
    if message is not None and not isinstance(message, str):
        raise wc.WorkflowError("ARGUMENTS_INVALID", "the message is a string")
    parent_refs = None if parents is None else list(parents)
    if parent_refs is not None and "none" in parent_refs:
        if len(parent_refs) > 1:
            raise wc.WorkflowError("ARGUMENTS_INVALID", "--parent none (a root) excludes other parents")
        parent_refs = []
    extra = [_artifact_arg(item) for item in artifacts]
    loaded = nd.load_project_file(project)
    found = nd.resources(loaded.payload, loaded.path.parent)
    nd.refuse_other_references(loaded.payload, {f"{entry['pointer']}/file_name" for entry, _blob in found})
    metric_doc: dict | None = None
    evidence: list[nd.Blob] = []
    if run is not None:
        metric_doc, evidence = nd.run_metrics(loaded, run)
    elif metrics is not None:
        metric_doc, blob = nd.file_metrics(loaded, metrics)
        evidence = [blob]
    engine, catalog = nd.engine_block(), nd.catalog_block(loaded.pinned_catalog)

    store = st.open_store(workspace, create=True)
    head_branch, head_node = store.head()
    target = branch or store.variant or head_branch
    if target is None:
        raise wc.WorkflowError("HEAD_DETACHED", "HEAD is detached (it names a node, not a branch): give --branch",
                               head=head_node)
    observed = store.read_ref(target)
    if parent_refs is None and observed is None and target == store.variant and branch is None:
        # a variant's first commit continues the node its working copy started from (the binding's base, which the
        # host checked out into the working folder), not whatever HEAD shows now
        base = _variant_base(store)
        if base is not None:
            parent_refs = [base]
    if parent_refs is None:
        parent_ids = [observed] if observed is not None else ([head_node] if head_node is not None else [])
    else:
        parent_ids = list(dict.fromkeys(_resolve(store, ref) for ref in parent_refs))
    base_payload = None
    if parent_ids:
        try:
            base_payload = json.loads(store.read_object(store.read_node(parent_ids[0])["identity"]["project"]))
        except wc.WorkflowError as exc:
            # the branch moved on and a gc removed its old head meanwhile: report the move, not the removal
            if exc.code == "TREE_OBJECT_MISSING" and parent_refs is None and observed is not None:
                current = store.read_ref(target)
                if current != observed:
                    raise _changed(target, observed, current) from None
            raise
    edit = nd.edit_block(parent_ids[0] if parent_ids else None, base_payload, loaded.payload, message)
    blobs = [*(blob for _entry, blob in found), *evidence, *extra]

    def identity_for(data: bytes) -> dict:
        return nd.identity_of(parents=parent_ids, project={"hash": loaded.project_hash, "sha256": wc.sha256_bytes(
            data), "size": len(data)}, edit=edit, metrics=metric_doc, engine=engine, catalog=catalog,
            artifacts=[blob.ref() for blob in blobs], resources=[entry for entry, _blob in found])

    def artifact_ok(blob: nd.Blob) -> Any:
        return lambda data: len(data) == len(blob.data) and wc.sha256_bytes(data) == blob.sha256

    def object_ok(data: bytes) -> bool:
        return data == loaded.data or nd.object_problem(data, loaded.project_hash) is None

    identity = identity_for(loaded.data)
    summary_of = {"branch": target, "workspace": store.workspace.as_posix(), "project_hash": loaded.project_hash}
    if parent_refs is None and observed is not None:
        existing = store.read_node(observed)
        if _same_content(existing["identity"], identity):
            same = existing["identity"]
            for blob in blobs:  # a blob lost since (deleted by hand) is restored from this commit's bytes
                path = store.artifact_path(blob.sha256, blob.ext)
                if not path.is_file():
                    store.publish(path, blob.data, artifact_ok(blob))
            if not store.object_path(loaded.project_hash).is_file() and same["project"] == identity["project"]:
                store.publish(store.object_path(loaded.project_hash), loaded.data, object_ok)
            # The branch already names this node, but the commit that moved it may have stopped after its ref write
            # (no event yet): the lock's recovery completes that transaction before this repeat reports success, and
            # the branch is read again under the lock (a writer may have moved it since it was read above).
            with store.locked(lock_wait_s) as recovered:
                current = store.read_ref(target)
                if current == observed:
                    store.append_provenance(_provenance(store, observed, target, run))
            if current != observed:
                raise _changed(target, observed, current)
            return _with_recovered({
                "status": "COMPLETED", "node_id": observed, "created": False, "ref_updated": False, "old": observed,
                "parents": same["parents"], "changes": len(same["edit"]["changes"]),
                "metrics": len(same["metrics"]["items"]) if same.get("metrics") else None,
                "artifacts": len(same["artifacts"]), "resources": len(same["resources"]), "seq": None,
                "linked_attempt": _link_attempt(store, run, evidence, observed, loaded.path), **summary_of}, recovered)

    def publish_artifacts() -> None:
        for blob in blobs:
            path = store.artifact_path(blob.sha256, blob.ext)
            if not under_lock or not path.is_file():
                store.publish(path, blob.data, artifact_ok(blob))

    under_lock = False
    publish_artifacts()
    st.crash_point("after-publish-artifacts")
    object_data = store.publish(store.object_path(loaded.project_hash), loaded.data, object_ok)["data"]
    if object_data != loaded.data:  # an equal Project stored by another serialization: record the stored bytes
        identity = identity_for(object_data)
    st.crash_point("after-publish-object")
    document = nd.node_document(identity)
    node_id = document["node_id"]
    node_data = nd.node_bytes(document)

    def node_ok(data: bytes) -> bool:
        return st.node_problem(data, node_id) is None

    created = store.publish(store.node_path(node_id), node_data, node_ok)["created"]
    st.crash_point("after-publish-node")

    # defaulted parents: the branch must still be where it was read (absent included: two first commits of a new
    # branch cannot both create it)
    check = expect_head is not None or parent_refs is None
    expected = _expected(store, expect_head) if expect_head is not None else observed
    with store.locked(lock_wait_s) as recovered:
        old = store.read_ref(target)
        if check and old != expected:
            raise _changed(target, expected, old)
        seq = None
        if old != node_id:
            _protect(store, target, old)
            under_lock = True  # a concurrent gc may have removed what was published before the lock
            publish_artifacts()
            if not store.object_path(loaded.project_hash).is_file():
                store.publish(store.object_path(loaded.project_hash), object_data, object_ok)
            if not store.node_path(node_id).is_file():
                store.publish(store.node_path(node_id), node_data, node_ok)
            for parent in parent_ids:
                store.require_closure(parent, ancestors=False)  # NODE_NOT_FOUND when a concurrent gc removed it
            text = (message or "").strip().splitlines()
            seq = store.transaction(f"refs/heads/{target}", old, node_id, {
                "type": "commit", "branch": target, "old": old, "new": node_id, "node_id": node_id,
                "parents": parent_ids, "project_hash": loaded.project_hash,
                "summary": text[0][:200] if text else None, "changes": len(edit["changes"])})
        store.append_provenance(_provenance(store, node_id, target, run))
    result = {"status": "COMPLETED", "node_id": node_id, "created": created, "ref_updated": seq is not None,
              "old": old, "parents": parent_ids, "changes": len(edit["changes"]),
              "metrics": len(metric_doc["items"]) if metric_doc else None, "artifacts": len(identity["artifacts"]),
              "resources": len(identity["resources"]), "seq": seq,
              "linked_attempt": _link_attempt(store, run, evidence, node_id, loaded.path), **summary_of}
    return _with_recovered(result, recovered)


# --------------------------------------------------------------------------------------------- provenance

def _run_path(store: st.TreeStore, run: PathLike | None) -> str | None:
    """The run directory as a provenance record names it: workspace-relative POSIX (absolute outside it)."""
    if run is None:
        return None
    resolved = Path(run).resolve()
    try:
        return resolved.relative_to(store.workspace.resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def _provenance(store: st.TreeStore, node_id: str, branch: str | None, run: PathLike | None) -> dict:
    return {"v": st.PROVENANCE_VERSION, "node": node_id, "branch": branch, "actor": st.provenance_actor(),
            "run": _run_path(store, run), "at": st.timestamp()}


def _link_attempt(store: st.TreeStore, run: PathLike | None, evidence: Sequence[nd.Blob], node_id: str,
                  project: Path) -> str | None:
    """Link the live attempt that published exactly the committed run to ``node_id`` (``commit``); its key, or None.
    Never fails the commit: a channel that cannot be read or written links nothing."""
    manifest = next((blob for blob in evidence if blob.role == "run.manifest"), None)
    if run is None or manifest is None:
        return None
    try:
        from ..live import registry
        from ..live.channel import env_channel, file_identity, project_channel, workspace_channel

        run_dir = Path(run).resolve()
        identity = file_identity(run_dir / "manifest.json")
        if identity is None or identity.get("sha256") != manifest.sha256:
            return None  # the run directory holds another manifest now
        channels = [env_channel(), workspace_channel(store.workspace) if store.design else None,
                    project_channel(project), project_channel(run_dir / "project.json")]
        for channel in dict.fromkeys(c.resolve() for c in channels if c is not None):
            for case_id in registry.list_case_ids(channel):
                for n in reversed(registry.attempt_numbers(channel, case_id)):
                    end = registry.read_end(channel, case_id, n)
                    if not isinstance(end, dict) or end.get("run_manifest") != identity:
                        continue
                    if not (isinstance(end.get("run_dir"), str) and Path(end["run_dir"]).resolve() == run_dir):
                        continue
                    start = registry.read_attempt(channel, case_id, n) or {}
                    design = start.get("design") if registry.valid_design(start.get("design")) else None
                    if design != store.design:
                        continue  # another design's attempt (or an unbound one for a bound commit): not this tree's
                    return _write_link(channel, case_id, n, node_id)
    except (OSError, ValueError, wc.WorkflowError):  # registry.ChannelUnavailable is an OSError: the commit stands
        return None
    return None


def _write_link(channel: Path, case_id: str, n: int, node_id: str) -> str | None:
    """Add ``node_id`` to attempt ``n``'s end record (atomic replace, under the case's lock), unless it links a
    node already (an attempt links one node: the first commit of its run)."""
    from ..live import registry

    with registry._case_lock(registry.case_dir(channel, case_id)):
        end = registry.read_end(channel, case_id, n)
        if not isinstance(end, dict):
            return None
        linked = end.get("node_id")
        if linked is None:
            wc.write_json_atomic(registry.case_dir(channel, case_id) / "attempts" / f"end-{n}.json",
                                 {**end, "node_id": node_id})
        elif linked != node_id:
            return None
    return f"{case_id}/{n}"


# --------------------------------------------------------------------------------------------- refs / HEAD

def set_ref(branch: str, node: str, *, expect: str | None = None, workspace: PathLike | None = None,
            lock_wait_s: float | None = None) -> dict:
    """Point ``branch`` at ``node`` (a ref). ``expect``: the head the caller expects (a ref, or ``"none"``: the
    branch must not exist), else ``REF_CHANGED``. A variant-bound process moves only its variant's branch
    (``VARIANT_BASELINE_PROTECTED``)."""
    st.check_branch(branch)
    store = st.open_store(workspace)
    node_id = _resolve(store, node)
    expected = _expected(store, expect) if expect is not None else None
    with store.locked(lock_wait_s) as recovered:
        old = store.read_ref(branch)
        if expect is not None and old != expected:
            raise _changed(branch, expected, old)
        seq = None
        if old != node_id:
            _protect(store, branch, old)
            store.require_closure(node_id)  # a concurrent gc may have removed it since it was resolved
            seq = store.transaction(f"refs/heads/{branch}", old, node_id, {
                "type": "ref", "branch": branch, "old": old, "new": node_id, "node_id": node_id})
    return _with_recovered({"status": "COMPLETED", "branch": branch, "old": old, "new": node_id, "node_id": node_id,
                            "ref_updated": seq is not None, "seq": seq, "workspace": store.workspace.as_posix()},
                           recovered)


def _move_head(store: st.TreeStore, value: str, node_id: str, lock_wait_s: float | None) -> tuple[int | None, dict]:
    with store.locked(lock_wait_s) as recovered:
        old = store.read_head()
        if old == value:
            return None, recovered
        store.require_closure(node_id)  # a concurrent gc may have removed it since it was resolved
        return store.transaction(st.HEAD_REF, old, value, {"type": "head", "old": old, "new": value,
                                                           "node_id": node_id}), recovered


# --------------------------------------------------------------------------------------------- read side

def _refs_of(store: st.TreeStore) -> dict[str, list[str]]:
    """``{node_id: [branch, ..., "HEAD"]}``."""
    out: dict[str, list[str]] = {}
    for name, node_id in store.branches().items():
        out.setdefault(node_id, []).append(name)
    _branch, head_node = store.head()
    if head_node is not None:
        out.setdefault(head_node, []).append("HEAD")
    return out


def _resource_path(store: st.TreeStore, resource: dict) -> Path:
    return store.artifact_path(resource["sha256"], st.artifact_ext(resource["path"]))


def _verification(store: st.TreeStore, node: dict, *, engine: bool = True) -> dict:
    """Re-hash everything ``node`` references; never raises for a missing or corrupt blob (it is reported)."""
    identity = node["identity"]
    project = identity["project"]
    try:
        data = store.read_object(project)
        problem = nd.object_problem(data, project["hash"]) if engine and nd.engine_available() else None
        state = "ok" if problem is None else "TREE_OBJECT_CORRUPT"
    except wc.WorkflowError as exc:
        state = exc.code

    def check(kind: str, path: Path, sha256: str, size: Any) -> dict:
        try:
            store.read_blob(kind, path, sha256, size)
            return {"ok": True}
        except wc.WorkflowError as exc:
            return {"ok": False, "code": exc.code}

    artifacts = [{"role": ref["role"], "sha256": ref["sha256"],
                  **check("artifact", store.artifact_path(ref["sha256"], ref["ext"]), ref["sha256"], ref.get("size"))}
                 for ref in identity.get("artifacts") or ()]
    resources = [{"path": ref["path"], "sha256": ref["sha256"],
                  **check("artifact", _resource_path(store, ref), ref["sha256"], ref.get("size"))}
                 for ref in identity.get("resources") or ()]
    metrics = _metrics_binding(store, identity)
    ok = state == "ok" and all(item["ok"] for item in (*artifacts, *resources)) and metrics["ok"]
    return {"ok": ok, "object": state, "artifacts": artifacts, "resources": resources, "metrics": metrics}


def _member(document: Any, *keys: str) -> Any:
    """``document[k1][k2]...`` when every level is an object, else None (archived JSON of any shape)."""
    for key in keys:
        if not isinstance(document, dict):
            return None
        document = document.get(key)
    return document


def _digest(value: Any) -> Any:
    """The digest of an Engine hash record (``{"digest": ...}``) or the value itself."""
    return value.get("digest") if isinstance(value, dict) else value


#: Evidence a commit always archives, by provenance source: (role, file name; None: any name).
_REQUIRED_EVIDENCE = {"run": (("run.manifest", "manifest.json"), ("run.record", "local_validation.json")),
                      "file": (("metrics", None),)}


def _metrics_binding(store: st.TreeStore, identity: dict) -> dict:
    """Whether the node's metrics belong to its Project and to its archived evidence (engine-free; never raises; a
    missing or corrupt evidence blob is reported by the artifact checks, not here). The provenance must name the
    node's Project and list evidence the node archives; for a run, the archived manifest and record must both be
    there and state that Project, the record the provenance's Engine input and result hashes, and the manifest must
    list the archived record and result by their SHA-256 (one generation of one run); for a metrics file, the
    archived file must state the node's Project."""
    metrics = identity.get("metrics")
    if not metrics:
        return {"ok": True, "problems": []}
    provenance = metrics.get("provenance") if isinstance(metrics, dict) else None
    provenance = provenance if isinstance(provenance, dict) else {}
    project_hash = identity["project"]["hash"]
    source = provenance.get("source")
    problems: list[str] = []
    if provenance.get("project_hash") != project_hash:
        problems.append(f"the metrics were computed for Project {provenance.get('project_hash')}, not for the "
                        f"node's Project {project_hash}")
    evidence = provenance.get("evidence")
    evidence = {d for d in evidence if isinstance(d, str)} if isinstance(evidence, list) else set()
    artifacts = [ref for ref in identity.get("artifacts") or () if isinstance(ref, dict)]
    missing = evidence - {ref.get("sha256") for ref in artifacts}
    if missing:
        problems.append(f"evidence {', '.join(sorted(missing))} is not an artifact of the node")
    # an evidence artifact is the one with its role, its run file name and a digest the provenance lists (a caller's
    # --artifact may reuse a role)
    names: dict[str, str | None] = dict(nd.RUN_EVIDENCE) if source == "run" else {"metrics": None}
    refs: dict[str, dict] = {}
    for ref in artifacts:
        role = ref.get("role")
        if (isinstance(role, str) and role in names and ref.get("sha256") in evidence and role not in refs
                and (names[role] is None or ref.get("name") == names[role])):
            refs[role] = ref
    for role, name in _REQUIRED_EVIDENCE.get(source if isinstance(source, str) else "", ()):
        if role not in refs:
            problems.append(f"the {source} metrics lack their archived {name or 'metrics file'} (role {role})")

    def document(role: str) -> Any:
        ref = refs.get(role)
        if ref is None:
            return None
        try:
            parsed = json.loads(store.read_artifact(ref))
        except wc.WorkflowError:
            return None  # reported by the artifact checks
        except (UnicodeDecodeError, ValueError, RecursionError):
            parsed = None
        if not isinstance(parsed, dict):
            problems.append(f"the archived {role} is not a JSON object")
            return None
        return parsed

    if source == "run":
        manifest, record = document("run.manifest"), document("run.record")
        if manifest is not None:
            listed_files = manifest.get("files")
            listed = {entry.get("name"): entry.get("sha256") for entry in listed_files
                      if isinstance(entry, dict) and isinstance(entry.get("name"), str)} \
                if isinstance(listed_files, list) else {}
            for role, name in nd.RUN_EVIDENCE:
                if role in refs and role != "run.manifest" and listed.get(name) != refs[role]["sha256"]:
                    problems.append(f"the archived {name} is not the one the archived manifest.json lists")
            stated = _digest(_member(manifest, "project", "project_hash"))
            if stated != project_hash:
                problems.append(f"the archived manifest.json states project_hash {stated}, not {project_hash}")
        if record is not None:
            stated_hashes = {
                "project_hash": (_digest(_member(record, "project", "project_hash")), project_hash),
                "engine_input_hash": (_digest(record.get("input_hash")), provenance.get("engine_input_hash")),
                "result_hash": (_digest(record.get("result_hash")), provenance.get("result_hash"))}
            for key, (archived, recorded) in stated_hashes.items():
                if recorded is not None and archived != recorded:
                    problems.append(f"the archived local_validation.json states {key} {archived}, not {recorded}")
    elif source == "file":
        stated_file = document("metrics")
        if stated_file is not None and stated_file.get("project_hash") != project_hash:
            problems.append(f"the archived metrics file states Project {stated_file.get('project_hash')}, not the "
                            f"node's Project {project_hash}")
    else:
        problems.append(f"unknown metrics source {source!r}")
    return {"ok": not problems, "problems": problems}


def _verified_object(store: st.TreeStore, node: dict) -> bytes:
    """The node's object bytes, checked by sha256 and by the Engine (osc1)."""
    project = node["identity"]["project"]
    data = store.read_object(project)
    problem = nd.object_problem(data, project["hash"])
    if problem is not None:
        raise st.corrupt("object", store.rel(store.object_path(project["hash"])), f"osc1 {project['hash']}", problem)
    return data


def show(ref: str, *, project: bool = False, workspace: PathLike | None = None) -> dict:
    """The node document with ``refs`` and ``verification``; ``project`` -> the Project payload instead."""
    store = st.open_store(workspace)
    node_id = _resolve(store, ref)
    node = store.read_node(node_id)
    if project:
        return json.loads(_verified_object(store, node))
    return {"status": "COMPLETED", **node, "refs": _refs_of(store).get(node_id, []),
            "verification": _verification(store, node), "workspace": store.workspace.as_posix()}


def log(ref: str = "HEAD", *, all: bool = False, graph: bool = False,
        workspace: PathLike | None = None) -> dict:
    """Nodes reachable from ``ref`` (every ref with ``all``) over every parent, children before parents (ties: newer
    first, then node id). ``graph`` adds ``edges`` ([child, parent]), ``refs`` ({branch: node_id}) and ``head``."""
    store = st.open_store(workspace)
    if all:
        starts = store.tips()
    elif ref == "HEAD" and store.head()[1] is None:
        starts = []  # an unborn HEAD: nothing to list yet
    else:
        starts = [_resolve(store, ref)]
    found = {node_id: store.read_node(node_id) for node_id in store.ancestry(starts)}
    children = dict.fromkeys(found, 0)
    for node in found.values():
        for parent in node["identity"]["parents"]:
            children[parent] += 1

    def key(node_id: str) -> tuple[float, str]:
        return -st.parse_timestamp(found[node_id]["recorded"].get("t")), node_id

    ready = [key(node_id) for node_id, count in children.items() if count == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        node_id = heapq.heappop(ready)[1]
        order.append(node_id)
        for parent in found[node_id]["identity"]["parents"]:
            children[parent] -= 1
            if children[parent] == 0:
                heapq.heappush(ready, key(parent))
    refs = _refs_of(store)
    entries = []
    for node_id in order:
        identity = found[node_id]["identity"]
        entries.append({"node_id": node_id, "parents": identity["parents"], "project_hash": identity["project"]["hash"],
                        "message": identity["edit"].get("message"), "t": found[node_id]["recorded"].get("t"),
                        "refs": refs.get(node_id, []),
                        "metrics": len(identity["metrics"]["items"]) if identity.get("metrics") else None})
    result: dict = {"status": "COMPLETED", "nodes": entries}
    if graph:
        head_branch, head_node = store.head()
        result["edges"] = [[node_id, parent] for node_id in order for parent in found[node_id]["identity"]["parents"]]
        result["refs"] = store.branches()
        result["head"] = {"branch": head_branch, "node_id": head_node}
    result["workspace"] = store.workspace.as_posix()
    return result


def _metric_build(node: dict) -> Any:
    provenance = (node["identity"].get("metrics") or {}).get("provenance") or {}
    return provenance.get("engine_build_id") or (node["identity"].get("engine") or {}).get("build_id")


def _metric_catalog(node: dict) -> Any:
    """The catalog release the metrics were computed with: a run's own ``catalog_version`` (null: no catalog), else
    the metrics file's, else the node's pinned or active release."""
    identity = node["identity"]
    provenance = (identity.get("metrics") or {}).get("provenance") or {}
    if provenance.get("source") == "run":
        return provenance.get("catalog_version")
    catalog = identity.get("catalog") or {}
    return provenance.get("catalog_version") or catalog.get("pinned_version") or catalog.get("active_version")


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def diff(a: str, b: str, *, metrics_only: bool = False, workspace: PathLike | None = None) -> dict:
    """Project changes (with values), metric comparison and artifact changes from node ``a`` to node ``b``."""
    store = st.open_store(workspace)
    id_a, id_b = _resolve(store, a), _resolve(store, b)
    node_a, node_b = store.read_node(id_a), store.read_node(id_b)
    result: dict = {"status": "COMPLETED", "a": id_a, "b": id_b,
                    "same_project": node_a["identity"]["project"]["hash"] == node_b["identity"]["project"]["hash"]}
    if not metrics_only:
        payload_a = json.loads(store.read_object(node_a["identity"]["project"]))
        payload_b = json.loads(store.read_object(node_b["identity"]["project"]))
        result["project"] = {"changes": project_diff.diff(payload_a, payload_b)}
    metrics_a, metrics_b = node_a["identity"].get("metrics"), node_b["identity"].get("metrics")
    reasons = []
    if not metrics_a or not metrics_b:
        reasons.append("NO_METRICS")
    else:
        if _metric_build(node_a) != _metric_build(node_b):
            reasons.append("ENGINE_BUILD_DIFFERS")
        if _metric_catalog(node_a) != _metric_catalog(node_b):
            reasons.append("CATALOG_DIFFERS")
    comparable = not reasons
    items_a = {item["id"]: item for item in (metrics_a or {}).get("items") or ()}
    items_b = {item["id"]: item for item in (metrics_b or {}).get("items") or ()}
    items = []
    for metric_id in sorted(set(items_a) | set(items_b), key=str):
        left, right = items_a.get(metric_id) or {}, items_b.get(metric_id) or {}
        unit_a, unit_b = left.get("unit"), right.get("unit")
        same_unit = metric_id in items_a and metric_id in items_b and unit_a == unit_b
        usable = (comparable and same_unit and left.get("value_kind") == "EXACT" and right.get("value_kind") == "EXACT"
                  and _number(left.get("value")) and _number(right.get("value")))
        items.append({"id": metric_id, "unit": unit_a if same_unit else None, "unit_a": unit_a, "unit_b": unit_b,
                      "a": left.get("value"), "b": right.get("value"), "value_kind_a": left.get("value_kind"),
                      "value_kind_b": right.get("value_kind"),
                      "delta": right["value"] - left["value"] if usable else None, "comparable": usable})
    result["metrics"] = {"comparable": comparable, "reasons": reasons, "items": items}
    refs_a = {(ref["role"], ref["sha256"]): ref for ref in node_a["identity"].get("artifacts") or ()}
    refs_b = {(ref["role"], ref["sha256"]): ref for ref in node_b["identity"].get("artifacts") or ()}
    result["artifacts"] = {"added": [refs_b[key] for key in sorted(set(refs_b) - set(refs_a))],
                           "removed": [refs_a[key] for key in sorted(set(refs_a) - set(refs_b))]}
    result["workspace"] = store.workspace.as_posix()
    return result


def _variant_base(store: st.TreeStore) -> str | None:
    """The node a variant-bound process's working copy started from (``DSH_OSO_DESIGN_BASE``), when it names a node
    of this store; None otherwise (no base, or one this design's tree does not hold: the caller keeps its default)."""
    try:
        binding = design_scope.current()
    except wc.WorkflowError:
        return None
    if binding is None or not binding.base or binding.variant != store.variant:
        return None
    try:
        node_id = _resolve(store, binding.base)
        store.read_node(node_id)
    except wc.WorkflowError:
        return None
    return node_id


def checkout(ref: str, out: PathLike, *, overwrite: bool = False, move_head: bool = True,
             workspace: PathLike | None = None, lock_wait_s: float | None = None) -> dict:
    """Write the node's Project to ``out`` and its resources beside it, after verifying the node, its object and
    every artifact (evidence included); then (``move_head``) point HEAD at it: symbolic when ``ref`` is a branch
    (or HEAD), else detached. Never needs the original run directory. A variant-bound process leaves HEAD alone (the
    design's HEAD is the baseline others commit to; the variant's own commits go to its branch anyway)."""
    store = st.open_store(workspace)
    node_id = _resolve(store, ref)
    node = store.read_node(node_id)
    identity = node["identity"]
    data = _verified_object(store, node)
    resources = identity.get("resources") or []
    written: dict[Path, bytes] = {}
    resource_shas = set()
    for resource in resources:
        if not nd.plain_name(resource.get("path")):
            raise st.corrupt("node", store.rel(store.node_path(node_id)), "a plain resource file name",
                             repr(resource.get("path")))
        path = _resource_path(store, resource)
        try:
            blob = store.read_blob("artifact", path, resource["sha256"], resource.get("size"))
        except wc.WorkflowError as exc:
            if exc.code != "TREE_OBJECT_MISSING":
                raise
            raise wc.WorkflowError("RESOURCE_MISSING", f"the stored copy of resource {resource['path']} is missing "
                                   f"({store.rel(path)})", path=resource["path"], sha256=resource["sha256"]) from None
        resource_shas.add(resource["sha256"])
        written[Path(out).parent / resource["path"]] = blob
    evidence = set(((identity.get("metrics") or {}).get("provenance") or {}).get("evidence") or ())
    verified = 0
    for artifact in identity.get("artifacts") or ():
        if artifact["role"] == "resource" and artifact["sha256"] in resource_shas:
            continue
        store.read_artifact(artifact)
        verified += artifact["sha256"] in evidence
    out = Path(out)
    for path in written:
        if path == out or os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(out)):
            raise wc.WorkflowError("ARGUMENTS_INVALID", f"--out {out.as_posix()} is the file name of the node's "
                                   f"resource {path.name}, written beside the Project: choose another name",
                                   out=out.as_posix(), resource=path.name)
    targets = {out: data, **written}
    for path, content in targets.items():
        if path.exists() and not overwrite:
            try:
                same = path.read_bytes() == content
            except OSError:
                same = False
            if not same:
                raise wc.WorkflowError("OUTPUT_EXISTS", f"{path.as_posix()} exists with other content; pass "
                                       "--overwrite to replace it", path=path.as_posix())
    for path, content in targets.items():
        if path.is_file() and path.read_bytes() == content:
            continue
        if path == out:
            wc.write_text_atomic(out, content.decode("utf-8"))
        else:
            store.write_bytes(path, content)
    head_value = None
    result: dict = {"status": "COMPLETED", "node_id": node_id, "project_hash": identity["project"]["hash"],
                    "out": out.as_posix(), "resources": [{"path": r["path"], "sha256": r["sha256"]} for r in resources],
                    "evidence": {"verified": verified}}
    if move_head and store.variant is None:
        base, steps = _split(ref)
        current = store.read_head()
        if steps == 0 and base == "HEAD" and current is not None and current.startswith("ref: "):
            head_value = current
        elif steps == 0 and base != "HEAD" and st.branch_problem(base) is None and store.read_ref(base) == node_id:
            head_value = f"ref: refs/heads/{base}"
        else:
            head_value = node_id
        seq, recovered = _move_head(store, head_value, node_id, lock_wait_s)
        result["seq"] = seq
        _with_recovered(result, recovered)
    result["head"] = head_value
    result["workspace"] = store.workspace.as_posix()
    return result


def verify(ref: str | None = None, *, workspace: PathLike | None = None, engine: bool = True) -> dict:
    """Verify one node (``ref``) or every stored node and every ref; never raises for what it finds (it reports
    it). ``engine``: also re-read each object with the Engine (osc1), when the Engine is installed."""
    store = st.open_store(workspace)
    ids = [_resolve(store, ref)] if ref is not None else store.node_ids()
    results = []
    for node_id in ids:
        try:
            node = store.read_node(node_id)
        except wc.WorkflowError as exc:
            results.append({"node_id": node_id, "ok": False, "node": exc.code})
            continue
        results.append({"node_id": node_id, "node": "ok", **_verification(store, node, engine=engine)})
    problems = []
    if ref is None:
        try:
            refs = store.branches()
            head_branch, head_node = store.head()
        except wc.WorkflowError as exc:
            problems.append({"code": exc.code, **exc.details})
            refs, head_node = {}, None
        for name, node_id in [*refs.items(), *([("HEAD", head_node)] if head_node else [])]:
            if not store.has_node(node_id):
                problems.append({"code": "TREE_OBJECT_MISSING", "ref": name, "node_id": node_id})
    ok = all(item["ok"] for item in results) and not problems
    return {"status": "COMPLETED", "ok": ok, "checked": len(results), "nodes": results,
            "refs": {"ok": not problems, "problems": problems}, "workspace": store.workspace.as_posix()}


def gc(*, dry_run: bool = False, grace_s: float = 3600.0, workspace: PathLike | None = None,
       lock_wait_s: float | None = None) -> dict:
    """Remove unreachable nodes, objects and artifacts and staging leftovers older than ``grace_s`` (see
    ``store.TreeStore.gc``); ``dry_run`` only reports."""
    if grace_s < 0:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "the grace period is not negative", grace_s=grace_s)
    return st.open_store(workspace).gc(dry_run=dry_run, grace_s=grace_s, lock_wait_s=lock_wait_s)


def layout(chat_mode: str, *, reason: str | None = None, workspace: PathLike | None = None,
           lock_wait_s: float | None = None) -> dict:
    """Journal a ``ui.layout`` event: a hint that a workbench showing this workspace's conversation should switch to
    ``chat_mode`` (``docked``, ``floating`` or ``minimized``), e.g. ``floating`` before a long study and ``docked``
    after it. It changes no ref; a workbench may ignore it and the user's own choice wins. Creates the store. A bound
    process (design mode) journals it in its design's tree, ``.os-optics/designs/<id>/events.jsonl``, never in the
    workspace-wide ``.os-optics/events.jsonl``: a workbench follows the journal of the design its conversation is bound
    to."""
    if chat_mode not in st.CHAT_MODES:
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"chat mode {chat_mode!r}: one of {', '.join(st.CHAT_MODES)}",
                               chat_mode=chat_mode, chat_modes=list(st.CHAT_MODES))
    if reason is not None and (not isinstance(reason, str) or len(reason) > 200 or "\n" in reason):
        raise wc.WorkflowError("ARGUMENTS_INVALID", "the reason is one line of at most 200 characters")
    store = st.open_store(workspace, create=True)
    with store.locked(lock_wait_s) as recovered:
        seq = store.append_event({"type": "ui.layout", "chat_mode": chat_mode, "reason": reason})
    return _with_recovered({"status": "COMPLETED", "chat_mode": chat_mode, "seq": seq,
                            "workspace": store.workspace.as_posix()}, recovered)


def read_events(workspace: PathLike | None = None, after_seq: int = 0) -> list[dict]:
    """Every complete journal event with ``seq > after_seq``, in seq order (unknown types skipped)."""
    return st.open_store(workspace).read_events(after_seq)


def schema(name: str) -> dict:
    """A copy of the JSON Schema ``node``, ``event``, ``artifact`` or ``tree``."""
    return schemas.schema(name)
