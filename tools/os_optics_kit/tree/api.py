"""The design-tree operations (``os-optics-kit node ...`` calls these; one implementation).

Every function takes the keywords ``workspace`` and ``requirement`` and works on the tree ``store.open_tree`` chooses
from them: the requirement a host bound the process to; else the requirement ``requirement`` names (an id; None: the
workspace-wide tree of earlier kits); else the workspace's current requirement (``.os-optics/current.json``); else the
workspace-wide tree when it holds nodes; else, for ``commit`` and ``solution_start``, a requirement registered there
and then. Each raises ``workflow_common.WorkflowError`` with a stable code on refusal. Results are JSON-safe dicts
with ``status`` ``COMPLETED`` (``read_events`` returns a list, ``resolve`` a node id, ``schema`` and
``show(project=True)`` a document).
"""

from __future__ import annotations

import heapq
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Iterable, Sequence

from .. import _tempdir, design_scope
from .. import project_diff
from .. import workflow_common as wc
from . import criteria
from . import nodes as nd
from . import prescriptions
from . import repair as damage
from . import schemas
from . import solutions as sol
from . import store as st

PathLike = str | os.PathLike
#: ``requirement`` left out: the bound or current requirement (``store.open_tree``).
_UNSET: Any = st._FROM_ENV
#: Suffixes tried for a solution name that is taken (``NAME-2`` ... ``NAME-<this>``).
SUFFIX_LIMIT = 9999
_PREFIX = re.compile(r"[0-9a-f]{6,63}")
_WALK = re.compile(r"(.+?)~([0-9]*)")


# --------------------------------------------------------------------------------------------- resolution

def _split(ref: str) -> tuple[str, int]:
    match = _WALK.fullmatch(ref)
    if match is None:
        return ref, 0
    return match.group(1), int(match.group(2) or 1)


def _started_from(store: st.TreeStore, branch: str) -> str | None:
    """The stored node the record of solution ``branch`` says it starts from, None when it starts from the
    requirement or has no record."""
    node_id = ((sol.read_solution(store, branch) or {}).get("from") or {}).get("node")
    return node_id if isinstance(node_id, str) and store.has_node(node_id) else None


def _head(store: st.TreeStore) -> tuple[str | None, str | None]:
    """``(solution, node id)`` that ``HEAD`` means for this process: the line it works on, the one its next commit
    without ``--branch`` continues (``_commit_target``).

    A process a host bound to a solution (``store.variant``): that solution and its newest node, whatever the
    tree's ``refs/HEAD`` names (that file stays on the solution that got the tree's first node, for every
    conversation of the requirement). Outside a host, the workspace's current solution (``store.solution``) unless
    HEAD is detached. Any other process: the solution ``refs/HEAD`` names and its newest node; a detached HEAD:
    ``(None, node id)``; no HEAD: ``(None, None)``. A solution that has no node yet stands for the node it starts
    from (a bound working copy's base, ``DSH_OSO_DESIGN_BASE``, else its record's ``from``), and for nothing (None)
    when it starts from the requirement: never for another solution's history."""
    own = store.variant
    if own is None and store.solution is not None:
        raw = store.read_head()
        if raw is None or raw.startswith("ref: "):
            own = store.solution
    if own is not None:
        node_id = store.read_ref(own)
        if node_id is None:
            node_id = (_variant_base(store) if own == store.variant else None) or _started_from(store, own)
        return own, node_id
    branch, node_id = store.head()
    if branch is not None and node_id is None:
        node_id = _started_from(store, branch)
    return branch, node_id


def _base_node(store: st.TreeStore, base: str, ref: str) -> str:
    if base == "HEAD":
        branch, node_id = _head(store)
        if node_id is None:
            first = "record its first node with 'os-optics-kit node commit FILE'"
            raise wc.WorkflowError(
                "REF_NOT_FOUND", f"HEAD names no node yet: solution {branch!r} has no node; {first} (then HEAD is "
                "that node), or name a node of another solution ('os-optics-kit node status' lists the solutions "
                "and their newest nodes)" if branch else f"HEAD names no node yet: this tree has no node; {first}",
                ref=ref, **({"solution": branch} if branch else {}))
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
    raise wc.WorkflowError("REF_NOT_FOUND", f"{ref!r} is no solution, node id or unique node-id prefix (6 or more hex "
                           "characters); a label such as s1\u00b73 is not a reference: give the node_id that 'node "
                           "log SOLUTION' lists beside it (SOLUTION~N counts back from the solution's newest node)",
                           ref=ref)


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


def _open(workspace: PathLike | None, requirement: Any, *, create: bool | str = False,
          name: str | None = None, empty: bool = False) -> st.TreeStore:
    """The tree a command uses (``store.open_tree``). ``empty``: a read that has an answer for a registered
    requirement without a tree yet (nothing committed) gets its store as it is, nothing created."""
    return st.open_tree(workspace, create=create, requirement=requirement, name=name, empty=empty)


def resolve(ref: str, *, workspace: PathLike | None = None, requirement: Any = _UNSET) -> str:
    """The node id of ``ref``: ``HEAD``, a branch, a node id, a unique node-id prefix (>= 6 hex), each with an
    optional ``~N`` (N first parents back). A branch name wins over a prefix. ``HEAD`` is the newest node of the
    solution this process works on (``_head``): the solution a host bound it to, else the one the tree's HEAD
    names."""
    return _resolve(_open(workspace, requirement), ref)


def _expected(store: st.TreeStore, expect: str) -> str | None:
    return None if expect == "none" else _resolve(store, expect)


def _changed(branch: str, expected: str | None, actual: str | None) -> wc.WorkflowError:
    return wc.WorkflowError("REF_CHANGED", f"solution {branch!r} is at {actual or 'nothing (no node yet)'}, not at "
                            f"the expected {expected or 'nothing (no node yet)'}: another writer moved it; read it "
                            "again and retry", branch=branch,
                            expected=expected, actual=actual)


def _protect(store: st.TreeStore, branch: str, old: str | None) -> None:
    """A process a host bound to a solution (``store.variant``) writes that solution: moving another existing
    solution of the requirement is refused. Called under the lock with the branch's current head ``old``."""
    if store.variant is not None and branch != store.variant and old is not None:
        raise wc.WorkflowError(
            "VARIANT_BASELINE_PROTECTED", f"you are bound to solution {store.variant!r} of requirement "
            f"{store.design}; {branch!r} is another solution: commit without --branch, or change solution with the "
            "host's `requirement` tool (action solution)", branch=branch, variant=store.variant,
            design=store.design)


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


def _project_name(loaded: nd.LoadedProject) -> str:
    """A name for a requirement started by this Project's first commit: the Project's own ``name`` or ``title`` when
    it has one, else its file stem (the folder's name for a file called ``project.json``)."""
    for key in ("name", "title"):
        value = loaded.payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    stem = loaded.path.stem
    return loaded.path.resolve().parent.name or stem if stem.lower() in ("project", "p") else stem


def solution_names(store: st.TreeStore) -> list[str]:
    """Every solution the tree's folders show: the stored records and the branches (sorted; no journal is read). A
    branch file that cannot be read is no reason to refuse: it is left out (``verify`` reports it)."""
    return sorted(set(sol.read_solutions(store)) | set(sol._branches(store)))


def solution_not_found(store: st.TreeStore, name: Any, known: Sequence[str] | None = None) -> wc.WorkflowError:
    known = solution_names(store) if known is None else list(known)
    listed = ", ".join(known[:20]) or "none yet"
    return wc.WorkflowError(
        "SOLUTION_NOT_FOUND", f"no solution {name!r} in this tree (it has: {listed}); 'os-optics-kit node solution "
        "list' shows them, 'os-optics-kit node solution start NAME' starts one", solution=name,
        solutions=known[:50])


def default_solution(store: st.TreeStore, known: Sequence[str] | None = None) -> str | None:
    """The solution a tree offers when none is named: the branch its HEAD names when that branch exists, else its
    only solution, else None."""
    known = solution_names(store) if known is None else list(known)
    try:
        head_branch, _node = store.head()
    except wc.WorkflowError:
        head_branch = None
    if head_branch is not None and head_branch in known:
        return head_branch
    return known[0] if len(known) == 1 else None


def _commit_target(store: st.TreeStore, branch: str | None, head_branch: str | None, head_node: str | None) -> str:
    """The solution a commit writes: ``branch``; else the variant a host bound the process to; else, outside a
    host, the workspace's current solution; else the branch HEAD names; else the tree's only solution; else, in a tree
    with no solution yet, ``s1``."""
    if branch is not None:
        return branch
    if store.variant is not None:
        return store.variant
    detached = head_branch is None and head_node is not None
    if store.solution is not None and not detached:
        return store.solution
    if head_branch is not None:
        return head_branch
    if detached:
        now = f" (the current solution is {store.solution!r})" if store.solution else ""
        raise wc.WorkflowError("HEAD_DETACHED", "HEAD is detached (it names a node, not a solution): give --branch"
                               f"{now}", head=head_node)
    known = solution_names(store)
    if not known:
        return sol.FIRST_SOLUTION
    if len(known) == 1:
        return known[0]
    raise wc.WorkflowError(
        "SOLUTION_REQUIRED", f"this tree has {len(known)} solutions ({', '.join(known[:20])}) and no current one: "
        "give --branch NAME (one of them, or a new name for a new solution)", solutions=known[:50])


def _suffixed(name: str) -> Iterable[str]:
    """``name``, then ``name-2``, ``name-3``, ... (the stem cut so that every candidate is a valid branch name)."""
    yield name
    for number in range(2, SUFFIX_LIMIT + 1):
        suffix = f"-{number}"
        candidate = name[:63 - len(suffix)].rstrip("._-") + suffix
        if st.branch_problem(candidate) is None:
            yield candidate


def _publish_record(store: st.TreeStore, record: dict) -> bool:
    """Publish a solution record no-clobber; whether it is this writer's now (it was created, or it replaced a file
    that was no valid record). False: a valid record of that name was there first."""
    name = record["name"]

    def valid(data: bytes) -> bool:
        return sol.solution_valid(data, name)

    done = store.publish(store.solution_path(name), sol.solution_bytes(record), valid)
    return bool(done["created"] or done["repaired"])


def _claim(store: st.TreeStore, name: str, *, start: str | None, title: str | None, origin: str) -> str:
    """Publish the record of a new solution under ``name``, or under the first free suffixed name when ``name`` is
    taken (a record or a branch has it, or another writer publishes it at this moment); returns the name taken.
    The record's no-clobber publish is the claim, so two writers never get the same name: ``solution start`` calls
    this without the lock, a commit under it (no other commit can take the branch meanwhile)."""
    for candidate in _suffixed(name):
        if store.read_ref(candidate) is not None:
            continue
        if sol.read_solution(store, candidate) is not None:
            continue
        record = sol.solution_record(candidate, title=title, start=start, actor=st.provenance_actor(), origin=origin)
        if _publish_record(store, record):
            return candidate
    raise wc.WorkflowError("SOLUTION_NAME_TAKEN", f"{name!r} and its {SUFFIX_LIMIT - 1} suffixed names are all "
                           "taken: choose another solution name", solution=name)


def _set_current(store: st.TreeStore, solution: str, replaces: Sequence[str | None]) -> bool:
    """Make ``solution`` the workspace's current solution when ``current.json`` still names this tree's requirement
    and one of ``replaces`` as its solution; whether it is current afterwards. Never fails the caller's operation."""
    if not store.design:
        return False
    try:
        with design_scope.current_lock(store.workspace):
            chosen = design_scope.read_current(store.workspace)
            if chosen is None or chosen["requirement"] != store.design:
                return False
            if chosen["solution"] == solution:
                return True
            if chosen["solution"] not in replaces:
                return False
            design_scope.write_current(store.workspace, store.design, solution)
            return True
    except (wc.WorkflowError, OSError):
        return False


def _first_line(text: str | None, limit: int) -> str | None:
    lines = (text or "").strip().splitlines()
    return lines[0][:limit] if lines else None


def _node_mark(node_id: str, mark: str, on: bool, message: str | None) -> dict:
    return {"v": sol.MARK_VERSION, "kind": "node.mark", "node": node_id, "mark": mark, "on": on,
            "message": message, "actor": st.provenance_actor(), "at": st.timestamp()}


def _commit_marks(store: st.TreeStore, node_id: str, message: str | None, *, mark: bool, extra: Sequence[str],
                  prior: list[dict] | None, note_message: bool = False) -> None:
    """The marks of a commit somebody made on purpose; under the lock, after its provenance record. Such a commit
    makes its node a milestone by its provenance alone (``solutions`` module docstring), so a mark is written only
    where that would not say what was asked: ``mark`` true and the milestone was withdrawn before -> set again;
    ``mark`` false and the node was no milestone before this commit (``prior``: its earlier provenance records) ->
    withdrawn; each of ``extra`` (``delivery``, or an explicit ``milestone``) -> set. ``note_message``: the node
    was recorded earlier under another message (a run's), so this commit's message is kept on the milestone mark."""
    if mark and not extra and not note_message and not store.marks_path.exists():
        return
    found = sol.read_marks(store).marks(node_id)
    note = _first_line(message, sol.MESSAGE_MAX)
    explicit = found.get("milestone")
    if mark:
        withdrawn = explicit is not None and not explicit["on"]
        said = ("milestone" in extra or note_message) and note is not None and (explicit or {}).get("message") != note
        if withdrawn or said or ("milestone" in extra and explicit is None):
            store.append_mark(_node_mark(node_id, "milestone", True, note))
    elif explicit is None and (not prior or all(record.get("auto") is True for record in prior)):
        store.append_mark(_node_mark(node_id, "milestone", False, None))
    for name in extra:
        if name != "milestone" and not (found.get(name) or {}).get("on"):
            store.append_mark(_node_mark(node_id, name, True, note))


def _register_existing(store: st.TreeStore, name: str, found: sol.Lines, provenance: dict[str, list[dict]]) -> None:
    """Write the record of a solution that has nodes and no record (a branch of an earlier kit, or one made with
    ``node ref``), from what the tree shows of it (``solutions.solutions_of``): where it starts, when its first node
    was committed and by whom. Lock-free; never fails the commit."""
    try:
        info = sol.solutions_of(store, found=found).get(name)
        if info is None or info["registered"]:
            return
        first = info["node_ids"][0] if info["node_ids"] else None
        actor = next((record.get("actor") for record in provenance.get(first or "") or () if record.get("actor")),
                     None)
        record = sol.solution_record(name, title=None, start=(info["from"] or {}).get("node"), actor=actor,
                                     origin="commit", created_at=info["created_at"])
        if sol.solution_problem(record, name) is None:
            _publish_record(store, record)
    except (wc.WorkflowError, OSError, ValueError, KeyError, TypeError):
        return


def _placement(store: st.TreeStore, node_id: str, target: str, registered: bool,
               forked: str | None = None) -> dict:
    """``{"label", "milestone", "marks", "shared_with"}`` of a node just committed, read after the lock (lock-free),
    and the lazy registration of an unregistered solution. ``shared_with``: the solution the node was first
    committed on when that is another one than ``target`` (its label names that solution), else None. ``forked``:
    the node a new solution forked from by default; ``forked_from`` then names it and its solution. Never fails the
    commit: what cannot be read is None."""
    try:
        provenance = store.read_provenance()
        found = sol.lines(store, provenance=provenance)
        milestone, active = sol.node_marks(sol.read_marks(store), node_id, provenance.get(node_id))
        if not registered:
            _register_existing(store, target, found, provenance)
        owner = found.solution_of.get(node_id)
        return {"label": found.label(node_id), "milestone": milestone, "marks": active,
                "shared_with": owner if owner not in (None, target) else None,
                **({"forked_from": {"node": forked, "solution": found.solution_of.get(forked)}} if forked else {})}
    except (wc.WorkflowError, OSError, ValueError, KeyError, TypeError):
        return {"label": None, "milestone": None, "marks": None}


def _open_writer(workspace: PathLike | None, requirement: Any, *, name: str | None = None,
                 named: Sequence[str] = ()) -> st.TreeStore:
    """The tree a commit or a ``solution start`` writes, created when there is none yet (outside a host with its
    requirement, which is then the workspace's current one). ``named``: the refs the call must resolve (``--parent``,
    ``--expect-head``, ``--from``). A call that names a node cannot be the first write of a tree, so with any it
    creates nothing: where there is no tree it is refused with ``REF_NOT_FOUND`` for the first of them (and a
    workspace that has requirements but no current one with the ``TREE_NOT_FOUND`` that says how to choose)."""
    if not named:
        return _open(workspace, requirement, create="requirement", name=name)
    try:
        store = _open(workspace, requirement)
    except wc.WorkflowError as exc:
        if exc.code != "TREE_NOT_FOUND" or exc.details.get("requirements"):
            raise
        raise wc.WorkflowError(
            "REF_NOT_FOUND", f"{named[0]!r} names no node: this tree has no node yet. Leave the option that names "
            "it out (--parent, --expect-head, --from): the first commit of a tree has no parent", ref=named[0]) \
            from None
    store.init()  # idempotent: restores the folders an interrupted first init did not make
    return store


def _with_created(store: st.TreeStore, exc: wc.WorkflowError) -> wc.WorkflowError:
    """``exc``, saying also that this call started the workspace's requirement when it did (``store.created``): a
    refusal after that point would else leave a requirement nobody was told about."""
    created = store.created
    if not created or "requirement_created" in exc.details:
        return exc
    return wc.WorkflowError(
        exc.code, f"{exc}. This call started requirement {created['id']} ({created['name']!r}) for the workspace "
        "and made it the current one: the next commit continues there ('os-optics-kit requirement list' shows it)",
        **{**exc.details, "requirement_created": created})


def _bound_solutions(store: st.TreeStore, provenance: dict[str, list[dict]]) -> set[str]:
    """The solutions a host bound a conversation to (``DSH_OSO_DESIGN_VARIANT``): a commit to the solution, or its
    record, was made by a process bound to that very name."""
    names = {record["branch"] for records in provenance.values() for record in records
             if record.get("branch") and (record.get("actor") or {}).get("variant") == record["branch"]}
    names |= {name for name, record in sol.read_solutions(store).items()
              if (record.get("created_by") or {}).get("variant") == name}
    return names


def _refuse_anothers_solution(store: st.TreeStore, target: str) -> None:
    """A process a host bound to a requirement without a solution of its own (an earlier host: no
    ``DSH_OSO_DESIGN_VARIANT``) commits, by default, to the solution the tree's HEAD names or to its only solution.
    When that is a solution the host bound another conversation to, continuing it would put two writers on one
    solution with nobody told: refused, with the command that commits to a solution of this conversation's own."""
    provenance = store.read_provenance()
    bound = _bound_solutions(store, provenance)
    if target not in bound:
        return
    own = next((record["branch"] for records in reversed(list(provenance.values())) for record in reversed(records)
                if record.get("branch") and record["branch"] not in bound
                and not (record.get("actor") or {}).get("variant")), None)
    if own is None:
        own = next(name for name in _suffixed(st.DEFAULT_BRANCH) if name not in bound)
    raise wc.WorkflowError(
        "VARIANT_BASELINE_PROTECTED", f"this conversation is bound to requirement {store.design} without a solution "
        f"of its own, and the solution a commit would continue here, {target!r}, is the one the host bound another "
        f"conversation to. Commit to your own solution: 'os-optics-kit node commit FILE --branch {own}' (give "
        f"--branch {own} on every commit), or have the host bind this conversation to a solution (its "
        "`requirement` tool, action solution)", branch=target, solution=target, suggested=own, design=store.design)


def _refuse_lost_branch(store: st.TreeStore, target: str) -> None:
    """A commit that finds no branch for ``target`` starts the solution. When the journal or the provenance names
    stored nodes of that solution, its branch file was lost (damage, or a file removed by hand): starting again
    would cut those nodes out of the line without a word. Refused with the command that restores the branch.
    A tree that cannot be read for this check is not refused for it."""
    try:
        nodes = [node_id for node_id in sol.lines(store).nodes.get(target) or () if store.has_node(node_id)]
    except (wc.WorkflowError, OSError, ValueError, KeyError, TypeError):
        return
    # A rival can create the ref and journal its first commit between our initial ref read and lines().
    # If the ref now exists, the usual check under the writer lock settles the contested name.
    if nodes and store.read_ref(target) is None:
        last = nodes[-1]
        raise wc.WorkflowError(
            "SOLUTION_BRANCH_MISSING", f"solution {target!r} has {len(nodes)} stored node(s) but its branch file is "
            f"gone, so a commit would start it again and leave them behind. Restore the branch first: 'os-optics-kit "
            f"node ref {target} {last[:12]}' (its newest node), then commit again; 'os-optics-kit node verify' checks "
            "the rest of the tree", solution=target, branch=target, last=last, nodes=len(nodes))


def _recorded_already(existing: dict, offered: dict) -> bool:
    """Whether the node identity ``existing`` records everything the identity ``offered`` would, whatever their
    messages and parents: the same Project, Engine, catalog and resources, the metrics offered (or none offered) and
    every artifact offered."""
    if existing["project"]["hash"] != offered["project"]["hash"]:
        return False
    if any(existing.get(key) != offered.get(key) for key in ("engine", "catalog", "resources")):
        return False
    if "prescription" in offered and offered["prescription"] != existing.get("prescription"):
        return False
    if offered.get("metrics") is not None and offered["metrics"] != existing.get("metrics"):
        return False
    have = {(ref["role"], ref["sha256"], ref["name"]) for ref in existing.get("artifacts") or ()}
    return all((ref["role"], ref["sha256"], ref["name"]) in have for ref in offered.get("artifacts") or ())


def commit(project: PathLike, *, workspace: PathLike | None = None, branch: str | None = None,
           parents: Sequence[str] | None = None, message: str | None = None, metrics: PathLike | None = None,
           run: PathLike | None = None, artifacts: Iterable[Any] = (), expect_head: str | None = None,
           lock_wait_s: float | None = None, requirement: Any = _UNSET, auto: bool = False,
           kind: str | None = None, mark: bool = True, marks: Iterable[str] = (),
           link_attempt: tuple[PathLike, str, int] | None = None, prescription: PathLike | None = None,
           physical_parents: Iterable[str] = (), architecture: str | None = None) -> dict:
    """Record the Project file ``project`` as a node of a solution and move the solution's branch to it (one
    transaction).

    ``branch``: the solution (a solution and its branch are one thing). Default: the solution a host bound the
    process to; else, outside a host, the workspace's current solution; else the branch HEAD names (a detached HEAD
    refuses with ``HEAD_DETACHED``); else the tree's only solution; else, in a tree that has none yet, ``s1``. A
    process bound to a solution cannot move another existing one (``VARIANT_BASELINE_PROTECTED``), and a process
    bound to a requirement without a solution of its own (an earlier host) is refused the same way when its default
    is the solution the host bound another conversation to (the refusal names the ``--branch`` to give). A solution
    without a record is registered by the commit (``solutions/<name>.json``, origin ``commit``).
    ``parents``: None -> the solution's newest node; for a solution that has no node yet, the node its record says it
    starts from (a root when it starts from the requirement), and without a record the node ``HEAD`` means for this
    process (``_head``; the result then names it: ``forked_from``), else a root; ``[]`` (or ``["none"]``) -> a
    root; else refs. A call that names a node (a parent, ``expect_head``) never starts a tree: without one it is
    refused with ``REF_NOT_FOUND`` and creates nothing. ``metrics`` (a metrics file) and ``run`` (a saved run CURRENT for the
    Project) are exclusive. ``artifacts``: ``"ROLE=FILE"`` strings or ``(role, path)`` pairs.
    ``prescription`` archives one original file as-is. Its ``physical_parents`` are explicitly declared SHA-256
    digests, independent of the Project parents. ``architecture`` is a caller's label for the original.
    ``expect_head``: the branch head the caller expects (a ref, or ``"none"``: the branch must not exist), else
    ``REF_CHANGED``; by default (parents not given) the commit expects the branch where it read it. Repeating a commit
    of the same content on the same branch returns the existing node (``created`` and ``ref_updated`` false).

    The first commit of a new solution the caller named (``branch``) that finds its branch taken by another writer
    meanwhile is not refused (unless ``expect_head`` was given, or the name is the solution the host bound the
    process to): it takes the next free suffixed name (``NAME-2``, ...) and reports ``solution`` and
    ``renamed_from``; it becomes the workspace's current solution only while none is current. A commit to the
    default solution, and an automatic one, is never renamed: it gets ``REF_CHANGED`` and its retry continues the
    solution. A solution whose branch file is gone while its nodes are stored is not started again
    (``SOLUTION_BRANCH_MISSING``, with the ``node ref`` that restores it).

    A tree's HEAD names an existing solution: the commit that gives a tree its first node writes it, a HEAD naming a
    branch that does not exist moves to the committed solution (never by the commit of a process a host bound to a
    solution of its own, and not while it names a started solution), and outside a host HEAD follows the workspace's
    current solution.

    ``auto``: the Kit makes this commit by itself for a finished run or study (``kind``: ``run`` or ``study``); its
    provenance record says so and it writes no mark, so the node is no milestone. Any other commit makes its node a
    milestone unless ``mark`` is false; ``marks``: further marks to set (``delivery``).

    One state, one node: when the solution's newest node already records what this commit would (the same Project,
    Engine, catalog and resources, the metrics and artifacts offered, or none offered) under another message, an
    automatic commit returns that node, and a commit on purpose takes over a node that only automatic commits made
    so far: it returns it with ``adopted`` true and keeps its own message on the node's milestone mark. A node
    somebody committed on purpose is not taken over: another message there is another node, as before.

    Every successful commit (a repeat included) records who made it in the store's ``provenance.jsonl`` under the
    lock (``store`` module docstring): the host-attested actor, the branch and the ``run`` directory. With ``run``,
    the live attempt that published exactly that run (its end names the run directory and its current manifest, of
    this commit's requirement, or of none when the process has no host binding) is linked to the node (``node_id`` on its end record, the
    link the Viewer's tree source reads; never an attempt already linked to another node); ``linked_attempt`` names
    it (``<case>/<n>``), None when no attempt matched. ``link_attempt``: ``(channel, case, n)``, the attempt the
    caller knows published the run (a finished live run, a publication): that one is linked, when the run directory
    still holds the run committed, and no channel is searched (the search reads every end record of a channel).

    The result names the node (``node_id``, ``label``: ``<solution>·<ordinal>``, ``milestone``, ``marks``), its
    ``solution`` (also as ``branch``) and ``requirement`` (the id; None for the workspace-wide tree), and
    ``requirement_created`` (``{"id", "name", "created": True}``) when this commit started the requirement (a
    refusal after that point says so too, in its message and details). ``shared_with``: only when the node was first
    committed on another solution (the same state committed to a second one: its label names the first).
    ``criteria_changes``: only with the mark ``delivery`` (``mark``)."""
    from ..delivery.portfolio import guard_access

    guard_access("commit", workspace=workspace, requirement=requirement)
    if metrics is not None and run is not None:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "--metrics and --run are exclusive: give one source of metrics")
    if branch is not None:
        st.check_branch(branch)
    if message is not None and not isinstance(message, str):
        raise wc.WorkflowError("ARGUMENTS_INVALID", "the message is a string")
    extra_marks = list(dict.fromkeys(marks))
    unknown = [name for name in extra_marks if name not in sol.NODE_MARKS]
    if unknown:
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"unknown mark {unknown[0]!r}: one of "
                               f"{', '.join(sol.NODE_MARKS)}", marks=list(sol.NODE_MARKS))
    if kind is not None and (not auto or kind not in st.PROVENANCE_KINDS):
        raise wc.WorkflowError("ARGUMENTS_INVALID", "kind names what an automatic commit records (auto=True): one "
                               f"of {', '.join(st.PROVENANCE_KINDS)}", kinds=list(st.PROVENANCE_KINDS))
    if auto and extra_marks:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "an automatic commit sets no mark: mark the node afterwards "
                               "('os-optics-kit node mark REF delivery')")
    if not mark and "milestone" in extra_marks:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "--no-mark and --mark milestone contradict each other")
    parent_refs = None if parents is None else list(parents)
    if parent_refs is not None and "none" in parent_refs:
        if len(parent_refs) > 1:
            raise wc.WorkflowError("ARGUMENTS_INVALID", "--parent none (a root) excludes other parents")
        parent_refs = []
    extra = [_artifact_arg(item) for item in artifacts]
    source = None
    if prescription is not None:
        if any(item.role == "prescription" for item in extra):
            raise wc.WorkflowError("ARGUMENTS_INVALID", "use --prescription without another prescription artifact")
        original = nd.artifact_blob("prescription", prescription)
        source = prescriptions.prescription(original, physical_parents, architecture)
        extra.append(original)
    elif list(physical_parents) or architecture is not None:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "--physical-parent and --architecture require --prescription")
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

    named = [*(parent_refs or ()), *([expect_head] if expect_head not in (None, "none") else [])]
    store = _open_writer(workspace, requirement, name=_project_name(loaded), named=named)
    try:
        return _commit(store, loaded, found, metric_doc, evidence, engine, catalog, extra, branch=branch,
                       parent_refs=parent_refs, message=message, run=run, expect_head=expect_head,
                       lock_wait_s=lock_wait_s, auto=auto, kind=kind, mark=mark, extra_marks=extra_marks,
                       link_attempt=link_attempt, prescription=source)
    except wc.WorkflowError as exc:
        raise _with_created(store, exc) from None


def _commit(store: st.TreeStore, loaded: nd.LoadedProject, found: list, metric_doc: dict | None,
            evidence: list[nd.Blob], engine: dict, catalog: dict, extra: list[nd.Blob], *, branch: str | None,
            parent_refs: list[str] | None, message: str | None, run: PathLike | None, expect_head: str | None,
            lock_wait_s: float | None, auto: bool, kind: str | None, mark: bool, extra_marks: list[str],
            link_attempt: tuple[PathLike, str, int] | None = None, prescription: dict | None = None) -> dict:
    """``commit`` on the opened tree, its arguments checked and its Project and evidence loaded."""
    # the tree's own HEAD (not the line ``_head`` reads for this process): a new solution nobody started, committed
    # without a parent, forks from the node it names, as it always did
    head_branch, head_node = store.head()
    target = _commit_target(store, branch, head_branch, head_node)
    if branch is None and store.variant is None and store.design and design_scope.current() is not None:
        _refuse_anothers_solution(store, target)
    observed = store.read_ref(target)
    registered = sol.read_solution(store, target)
    defaulted = parent_refs is None  # the caller named no parent: the branch must still be where it is read here
    first_commit = observed is None
    if first_commit:
        _refuse_lost_branch(store, target)
    forked: str | None = None
    if defaulted and first_commit:
        # a variant's first commit continues the node its working copy started from (the binding's base, which the
        # host checked out into the working folder); a started solution continues the node its record names (a root
        # when it starts from the requirement), not whatever HEAD shows now
        base = _variant_base(store) if target == store.variant and branch is None else None
        if base is not None:
            parent_refs = [base]
        elif registered is not None:
            start = (registered.get("from") or {}).get("node")
            parent_refs = [start] if start else []
    if parent_refs is None:
        parent_ids = [observed] if observed is not None else ([head_node] if head_node is not None else [])
        if observed is None and head_node is not None:
            forked = head_node  # a new solution nobody started, no parent named: it forks from the node HEAD means
    else:
        parent_ids = list(dict.fromkeys(_resolve(store, ref) for ref in parent_refs))
    base_payload = None
    if parent_ids:
        try:
            base_payload = json.loads(store.read_object(store.read_node(parent_ids[0])["identity"]["project"]))
        except wc.WorkflowError as exc:
            # the branch moved on and a gc removed its old head meanwhile: report the move, not the removal
            if exc.code == "TREE_OBJECT_MISSING" and defaulted and observed is not None:
                current = store.read_ref(target)
                if current != observed:
                    raise _changed(target, observed, current) from None
            raise
    edit = nd.edit_block(parent_ids[0] if parent_ids else None, base_payload, loaded.payload, message)
    blobs = [*(blob for _entry, blob in found), *evidence, *extra]

    def identity_for(data: bytes) -> dict:
        return nd.identity_of(parents=parent_ids, project={"hash": loaded.project_hash, "sha256": wc.sha256_bytes(
            data), "size": len(data)}, edit=edit, metrics=metric_doc, engine=engine, catalog=catalog,
            artifacts=[blob.ref() for blob in blobs], resources=[entry for entry, _blob in found],
            prescription=prescription)

    def artifact_ok(blob: nd.Blob) -> Any:
        return lambda data: len(data) == len(blob.data) and wc.sha256_bytes(data) == blob.sha256

    def object_ok(data: bytes) -> bool:
        return data == loaded.data or nd.object_problem(data, loaded.project_hash) is None

    def finish(result: dict, recovered: dict, renamed_from: str | None = None) -> dict:
        """The result every successful commit returns: where the node is and what it is marked."""
        solution = result["branch"]
        if renamed_from is not None:
            result["renamed_from"] = renamed_from
        result.update({"solution": solution, "requirement": store.design or None,
                       **_placement(store, result["node_id"], solution, registered is not None or first_commit,
                                    forked if result["ref_updated"] else None)})
        if result.get("shared_with") is None:
            result.pop("shared_with", None)
        if "delivery" in extra_marks:
            result["criteria_changes"] = criteria.changes(store, result["node_id"])
        if store.created:
            result["requirement_created"] = store.created
        return _with_recovered(result, recovered)

    def settle(solution: str, node_id: str, renamed_from: str | None) -> None:
        """HEAD and the workspace's current solution after a commit; under the lock. Outside a host a commit to the
        current solution (or the first commit while no solution is current yet) keeps ``current.json`` and HEAD on
        that solution: both are decided here, under the tree's lock, from the ``current.json`` of this moment, so
        parallel first commits agree on one."""
        # a process a host bound to a solution of its own never moves an existing HEAD: the tree's HEAD stays the
        # line of the conversations that have no solution of their own (an earlier host's)
        store.settle_head(solution, node_id, move=store.variant is None)
        # a solution that got another name than asked for becomes current only while none is current: the solution
        # that kept the contested name stays the workspace's current one
        if store.current and store.variant is None and _set_current(store, solution, (None,)):
            value, wanted = store.read_head(), f"ref: refs/heads/{solution}"
            if value != wanted:
                store.transaction(st.HEAD_REF, value, wanted, {
                    "type": "head", "old": value, "new": wanted, "node_id": node_id,
                    "project_hash": store.project_hash(node_id)})

    def record(node_id: str, solution: str, note_message: bool = False) -> None:
        """Who committed, and the marks; under the lock."""
        prior = store.read_provenance().get(node_id) if not auto and not mark else None
        store.append_provenance(_provenance(store, node_id, solution, run, auto=auto, kind=kind))
        if not auto:
            _commit_marks(store, node_id, message, mark=mark, extra=extra_marks, prior=prior,
                          note_message=note_message)

    identity = identity_for(loaded.data)
    summary_of = {"workspace": store.workspace.as_posix(), "project_hash": loaded.project_hash}
    if defaulted and observed is not None:
        existing = store.read_node(observed)
        repeat = _same_content(existing["identity"], identity)
        adopted = False
        if not repeat and _recorded_already(existing["identity"], identity):
            # The solution's newest node records this very state under another message. An automatic commit adds
            # nothing to it (a run that changed nothing is no new node). A commit on purpose takes over a node that
            # only the Kit committed so far (a finished run's): it marks that node, with its message, instead of
            # recording the state a second time; the same commit again is its repeat (the node's milestone mark
            # carries its message). A node somebody committed on purpose is never taken over.
            mine = _first_line(message, sol.MESSAGE_MAX)
            said = sol.read_marks(store).marks(observed).get("milestone") or {}
            if auto or (mine is not None and said.get("on") and said.get("message") == mine):
                repeat = True
            elif sol.is_auto(store.read_provenance().get(observed)):
                repeat = adopted = True
        if repeat:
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
                    settle(target, observed, None)
                    record(observed, target, note_message=adopted)
            if current != observed:
                raise _changed(target, observed, current)
            return finish({
                **({"adopted": True} if adopted else {}),
                "status": "COMPLETED", "node_id": observed, "created": False, "ref_updated": False, "old": observed,
                "parents": same["parents"], "changes": len(same["edit"]["changes"]),
                "metrics": len(same["metrics"]["items"]) if same.get("metrics") else None,
                "artifacts": len(same["artifacts"]), "resources": len(same["resources"]), "seq": None,
                "linked_attempt": _link_attempt(store, run, evidence, observed, loaded.path,
                                                 link_attempt), "branch": target,
                **summary_of}, recovered)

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
    check = expect_head is not None or defaulted
    expected = _expected(store, expect_head) if expect_head is not None else observed
    start_node = parent_ids[0] if parent_ids else None
    # a new solution whose name another writer took meanwhile gets its own name. A name the caller pinned
    # (--expect-head) or the host bound (the variant) is never exchanged for another
    # a commit that named no solution (the default one), and one the Kit makes by itself for a finished run,
    # never starts a solution nobody asked for: it is refused with REF_CHANGED like any commit whose solution
    # moved, and its retry continues that solution (``live.record`` retries by itself)
    may_rename = first_commit and expect_head is None and target != store.variant and branch is not None \
        and not auto
    renamed_from: str | None = None
    with store.locked(lock_wait_s) as recovered:
        old = store.read_ref(target)
        taken = may_rename and old is not None and old != node_id
        # the same node committed by another writer meanwhile is this commit's repeat, not a change
        if not taken and check and old != expected and not (may_rename and old == node_id):
            raise _changed(target, expected, old)
        seq = None
        if taken or old != node_id:
            if not taken:
                _protect(store, target, old)
            under_lock = True  # a concurrent gc may have removed what was published before the lock
            publish_artifacts()
            if not store.object_path(loaded.project_hash).is_file():
                store.publish(store.object_path(loaded.project_hash), object_data, object_ok)
            if not store.node_path(node_id).is_file():
                store.publish(store.node_path(node_id), node_data, node_ok)
            for parent in parent_ids:
                store.require_closure(parent, ancestors=False)  # NODE_NOT_FOUND when a concurrent gc removed it
            # the record of a new solution is published here, under the lock and after every check that can refuse
            # the commit, so a refused commit leaves no record behind. The record is the claim on the name against a
            # 'solution start' (lock-free); the ref, read under this lock, is the claim against another commit
            if not taken and first_commit and registered is None:
                claim = sol.solution_record(target, title=None, start=start_node, actor=st.provenance_actor(),
                                            origin="commit")
                taken = not _publish_record(store, claim) and may_rename  # started by another writer meanwhile
            if taken:
                renamed_from = target
                target = _claim(store, renamed_from, start=start_node, title=None, origin="commit")
                old = None
            text = (message or "").strip().splitlines()
            seq = store.transaction(f"refs/heads/{target}", old, node_id, {
                "type": "commit", "branch": target, "old": old, "new": node_id, "node_id": node_id,
                "parents": parent_ids, "project_hash": loaded.project_hash,
                "summary": text[0][:200] if text else None, "changes": len(edit["changes"])})
        settle(target, node_id, renamed_from)
        record(node_id, target)
    result = {"status": "COMPLETED", "node_id": node_id, "created": created, "ref_updated": seq is not None,
              "old": old, "parents": parent_ids, "changes": len(edit["changes"]),
              "metrics": len(metric_doc["items"]) if metric_doc else None, "artifacts": len(identity["artifacts"]),
              "resources": len(identity["resources"]), "seq": seq,
              "linked_attempt": _link_attempt(store, run, evidence, node_id, loaded.path,
                                                link_attempt), "branch": target,
              **summary_of}
    return finish(result, recovered, renamed_from)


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


def _provenance(store: st.TreeStore, node_id: str, branch: str | None, run: PathLike | None, *, auto: bool = False,
                kind: str | None = None) -> dict:
    record = {"v": st.PROVENANCE_VERSION, "node": node_id, "branch": branch, "actor": st.provenance_actor(),
              "run": _run_path(store, run), "at": st.timestamp()}
    if auto:  # a commit the Kit made by itself (a finished run or study); a commit on purpose carries neither
        record["auto"] = True
        if kind is not None:
            record["kind"] = kind
    return record


def _link_attempt(store: st.TreeStore, run: PathLike | None, evidence: Sequence[nd.Blob], node_id: str,
                  project: Path, known: tuple[PathLike, str, int] | None = None) -> str | None:
    """Link the live attempt that published exactly the committed run to ``node_id`` (``commit``); its key, or None.
    ``known``: ``(channel, case, n)``, the attempt the caller names (no search). Never fails the commit: a channel
    that cannot be read or written links nothing."""
    manifest = next((blob for blob in evidence if blob.role == "run.manifest"), None)
    if run is None or manifest is None:
        return None
    try:
        from ..live import registry
        from ..live.channel import env_channel, file_identity, folder_channel, project_channel, workspace_channel

        run_dir = Path(run).resolve()
        identity = file_identity(run_dir / "manifest.json")
        if identity is None or identity.get("sha256") != manifest.sha256:
            return None  # the run directory holds another manifest now
        if known is not None:
            channel_dir, case_id, n = known
            return _write_link(Path(channel_dir), case_id, int(n), node_id)
        unbound = design_scope.current() is None
        # outside a host also the cache channel of the Project's folder: a run published before the workspace
        # existed (this commit may be what created it) went there
        channels = [env_channel(), workspace_channel(store.workspace) if store.design else None,
                    project_channel(project), project_channel(run_dir / "project.json"),
                    *((folder_channel(project), folder_channel(run_dir / "project.json")) if unbound else ())]
        for channel in dict.fromkeys(c.resolve() for c in channels if c is not None):
            for case_id in registry.list_case_ids(channel):
                for n in reversed(registry.attempt_numbers(channel, case_id)):
                    end = registry.read_end(channel, case_id, n)
                    if not isinstance(end, dict) or end.get("run_manifest") != identity:
                        continue
                    start = registry.read_attempt(channel, case_id, n) or {}
                    recorded = end.get("run_dir")
                    if not isinstance(recorded, str):
                        continue
                    if Path(recorded).resolve() != run_dir:  # else where it lies now: a moved or copied workspace
                        former = registry.former_workspace(channel, case_id, n, start, end)
                        if Path(registry.placed(recorded, former, channel)).resolve() != run_dir:
                            continue
                    design = start.get("design") if registry.valid_design(start.get("design")) else None
                    # another requirement's attempt is not this tree's. An attempt that names none is, when this
                    # process has no host binding: the run was published before the workspace had a requirement, or
                    # outside one, and this commit is what gives it a tree (the run directory and its manifest are
                    # the match; an attempt already linked to another node is never taken)
                    if design != store.design and not (design is None and unbound):
                        continue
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
            lock_wait_s: float | None = None, requirement: Any = _UNSET) -> dict:
    """Point ``branch`` at ``node`` (a ref). ``expect``: the head the caller expects (a ref, or ``"none"``: the
    branch must not exist), else ``REF_CHANGED``. A variant-bound process moves only its variant's branch
    (``VARIANT_BASELINE_PROTECTED``). A damaged branch file is replaced (this is the explicit choice ``verify`` with
    ``repair`` asks for when the records leave several possible nodes) and kept beside it (``kept``), except with
    ``expect``, which has nothing to compare with."""
    st.check_branch(branch)
    store = _open(workspace, requirement)
    node_id = _resolve(store, node)
    expected = _expected(store, expect) if expect is not None else None
    kept = None
    with store.locked(lock_wait_s, recover=False):
        valued = True
        if expect is None and store.ref_damaged(f"refs/heads/{branch}"):
            _protect(store, branch, node_id)
            store.require_closure(node_id)
            kept, valued = damage.choose(store, branch, node_id)
        recovered = store.recover()
        old = store.read_ref(branch) if valued else None
        if expect is not None and old != expected:
            raise _changed(branch, expected, old)
        seq = None
        if old != node_id:
            _protect(store, branch, old)
            store.require_closure(node_id)  # a concurrent gc may have removed it since it was resolved
            seq = store.transaction(f"refs/heads/{branch}", old, node_id, {
                "type": "ref", "branch": branch, "old": old, "new": node_id, "node_id": node_id,
                "project_hash": store.project_hash(node_id)})
    return _with_recovered({"status": "COMPLETED", "branch": branch, "old": old, "new": node_id, "node_id": node_id,
                            "ref_updated": seq is not None or kept is not None, "seq": seq,
                            **({"kept": kept} if kept else {}), "workspace": store.workspace.as_posix()}, recovered)


def _move_head(store: st.TreeStore, value: str, node_id: str, lock_wait_s: float | None) -> tuple[int | None, dict]:
    with store.locked(lock_wait_s) as recovered:
        old = store.read_head()
        if old == value:
            return None, recovered
        store.require_closure(node_id)  # a concurrent gc may have removed it since it was resolved
        return store.transaction(st.HEAD_REF, old, value, {
            "type": "head", "old": old, "new": value, "node_id": node_id,
            "project_hash": store.project_hash(node_id)}), recovered


# --------------------------------------------------------------------------------------------- read side

def _refs_of(store: st.TreeStore) -> dict[str, list[str]]:
    """``{node_id: [branch, ..., "HEAD"]}``."""
    out: dict[str, list[str]] = {}
    for name, node_id in store.branches().items():
        out.setdefault(node_id, []).append(name)
    _branch, head_node = _head(store)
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


def show(ref: str, *, project: bool = False, workspace: PathLike | None = None, requirement: Any = _UNSET) -> dict:
    """The node document with ``refs`` and ``verification``; ``project`` -> the Project payload instead."""
    store = _open(workspace, requirement)
    node_id = _resolve(store, ref)
    node = store.read_node(node_id)
    if project:
        return json.loads(_verified_object(store, node))
    return {"status": "COMPLETED", **node, "refs": _refs_of(store).get(node_id, []),
            "verification": _verification(store, node), "workspace": store.workspace.as_posix()}


def lineage(*, workspace: PathLike | None = None, requirement: Any = _UNSET) -> dict:
    """The verified original prescriptions of all stored nodes, including declarations of unavailable parents."""
    return prescriptions.stored_prescriptions(_open(workspace, requirement, empty=True))


def log(ref: str = "HEAD", *, all: bool = False, graph: bool = False, limit: int | None = None,
        workspace: PathLike | None = None, requirement: Any = _UNSET) -> dict:
    """Nodes reachable from ``ref`` (every ref with ``all``) over every parent, children before parents (ties: newer
    first, then node id). Each entry names the node (``label``: ``<solution>·<ordinal>``, None for a node of no
    solution), whether it is a milestone (``milestone``, ``marks``) and whether only the Kit committed it by itself
    (``auto``, ``kind``: ``run`` or ``study``; a finished run's node is one until somebody marks it). ``limit``: at
    most that many entries, the newest first; ``truncated`` then says how many more there are. ``graph`` adds
    ``edges`` ([child, parent]; with ``limit``, those between the entries listed), ``refs`` ({branch: node_id}) and
    ``head``.
    ``HEAD`` (the default) is the line this process works on (``_head``): the solution a host bound it to, else the
    one the tree's HEAD names; a solution without a node yet lists the line it starts from, and nothing when it
    starts from the requirement. A registered requirement that has no node yet lists nothing."""
    store = _open(workspace, requirement, empty=True)
    if all:
        starts = store.tips()
    elif ref == "HEAD" and _head(store)[1] is None:
        starts = []  # no node on this line yet: nothing to list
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
    if limit is not None and limit < 1:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "--limit is a positive number of nodes")
    truncated = max(0, len(order) - limit) if limit is not None else 0
    if truncated:
        order = order[:limit]
    refs = _refs_of(store)
    provenance = store.read_provenance()
    labels = sol.node_labels(store, provenance=provenance) if order else {}
    entries = []
    for node_id in order:
        identity = found[node_id]["identity"]
        named = labels.get(node_id) or {}
        kinds = [record.get("kind") for record in provenance.get(node_id) or () if record.get("auto")]
        entries.append({"node_id": node_id, "label": named.get("label"), "parents": identity["parents"],
                        "project_hash": identity["project"]["hash"], "message": identity["edit"].get("message"),
                        **({"prescription": identity["prescription"]} if "prescription" in identity else {}),
                        "t": found[node_id]["recorded"].get("t"), "refs": refs.get(node_id, []),
                        "milestone": bool(named.get("milestone")), "marks": named.get("marks") or [],
                        "auto": bool(named.get("auto")),
                        "kind": next((kind for kind in kinds if kind), None) if named.get("auto") else None,
                        "metrics": len(identity["metrics"]["items"]) if identity.get("metrics") else None})
    result: dict = {"status": "COMPLETED", "nodes": entries}
    if truncated:
        result["truncated"] = truncated
    if graph:
        head_branch, head_node = _head(store)
        listed = set(order)
        result["edges"] = [[node_id, parent] for node_id in order for parent in found[node_id]["identity"]["parents"]
                           if parent in listed]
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


def diff(a: str, b: str, *, metrics_only: bool = False, workspace: PathLike | None = None,
         requirement: Any = _UNSET) -> dict:
    """Project changes (with values), metric comparison and artifact changes from node ``a`` to node ``b``."""
    store = _open(workspace, requirement)
    id_a, id_b = _resolve(store, a), _resolve(store, b)
    node_a, node_b = store.read_node(id_a), store.read_node(id_b)
    result: dict = {"status": "COMPLETED", "a": id_a, "b": id_b,
                    "same_project": node_a["identity"]["project"]["hash"] == node_b["identity"]["project"]["hash"]}
    sources = [node["identity"].get("prescription") for node in (node_a, node_b)]
    if any(sources):
        result["prescriptions"] = {"a": sources[0], "b": sources[1],
                                   "same_bytes": sources[0]["sha256"] == sources[1]["sha256"] if all(sources) else None}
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
             workspace: PathLike | None = None, lock_wait_s: float | None = None,
             requirement: Any = _UNSET) -> dict:
    """Write the node's Project to ``out`` and its resources beside it, after verifying the node, its object and
    every artifact (evidence included); then (``move_head``) point HEAD at it: symbolic when ``ref`` is a branch
    (or HEAD), else detached. Never needs the original run directory. A process a host bound to a solution leaves
    the tree's HEAD alone (its own commits go to its solution whatever HEAD names; HEAD is the line of the
    conversations that have no solution of their own). Outside a host, checking out a solution of the workspace's
    current requirement also makes it the current solution (the next commit continues it)."""
    design_scope.guard_delivery("checkout", workspace=workspace, requirement=requirement)
    store = _open(workspace, requirement)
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
        if store.current and head_value.startswith("ref: refs/heads/"):
            _set_current(store, head_value[len("ref: refs/heads/"):], (store.solution, None))
    result["head"] = head_value
    result["workspace"] = store.workspace.as_posix()
    return result


#: Failing nodes ``verify`` lists in its bounded form (``failures_only``); ``failed`` and ``failures`` stay exact.
VERIFY_NODES = 50
_UNREADABLE = ("TREE_OBJECT_CORRUPT", "TREE_OBJECT_MISSING")


def _first_failure(item: dict) -> str:
    """The code of the first check a verified node fails (``verify``'s ``failures`` counts by it)."""
    if item.get("node") != "ok":
        return str(item.get("node"))
    if item.get("object") != "ok":
        return str(item.get("object"))
    for key in ("artifacts", "resources"):
        for check in item.get(key) or ():
            if not check.get("ok"):
                return str(check.get("code"))
    if not (item.get("metrics") or {}).get("ok", True):
        return "METRICS_NOT_BOUND"
    return "PARENT_MISSING"


def _verify_target(store: st.TreeStore, ref: Any, results: list[dict], ref_problems: list[dict]) -> list[str]:
    """The node ``verify REF`` checks, as a list (empty when what stands in the way was reported instead). A ref
    that names nothing is refused as everywhere (``REF_NOT_FOUND``, ``NODE_NOT_FOUND``, ``REF_AMBIGUOUS``); a branch
    file or HEAD that cannot be read, and a damaged or missing node on the ``~N`` walk, are findings: reported, not
    raised."""
    if not isinstance(ref, str) or not ref:
        raise wc.WorkflowError("REF_NOT_FOUND", f"{ref!r} is not a ref", ref=ref)
    base, steps = _split(ref)
    try:
        node_id = _base_node(store, base, ref)
    except wc.WorkflowError as exc:
        if exc.code != "TREE_OBJECT_CORRUPT" or exc.details.get("kind") != "ref":
            raise
        ref_problems.append({"code": exc.code, "ref": base, "message": str(exc), **exc.details})
        return []
    for step in range(steps):
        try:
            parents = store.read_node(node_id)["identity"]["parents"]
        except wc.WorkflowError as exc:
            if exc.code not in _UNREADABLE:
                raise
            results.append({"node_id": node_id, "ok": False, "node": exc.code})  # the walk ends at what it found
            return []
        if not parents:
            raise wc.WorkflowError("REF_NOT_FOUND", f"{ref!r} walks past the root {node_id} ({step} of {steps} "
                                   "first parents exist)", ref=ref)
        node_id = parents[0]
    return [node_id]


def _readable_refs(store: st.TreeStore, problems: list[dict]) -> tuple[dict[str, str], set[str]]:
    """``({branch: node id}, names of the branch files that cannot be read)``; each unreadable one is added to
    ``problems`` and the others are still read."""
    try:
        names = sorted(os.listdir(store.heads))
    except OSError:
        return {}, set()
    refs: dict[str, str] = {}
    damaged: set[str] = set()
    for name in names:
        if st.branch_problem(name) is not None:
            continue
        try:
            node_id = store.read_ref(name)
        except wc.WorkflowError as exc:
            problems.append({"code": exc.code, "ref": name, "message": str(exc), **exc.details})
            damaged.add(name)
            continue
        except OSError as exc:
            problems.append({"code": "TREE_OBJECT_CORRUPT", "ref": name, "kind": "ref", "actual": str(exc)})
            damaged.add(name)
            continue
        if node_id is not None:
            refs[name] = node_id
    return refs, damaged


def _lost_branches(known: dict[str, dict], stored: set[str], damaged: set[str], only: str | None) -> list[dict]:
    """A solution that has stored nodes and no branch (``SOLUTION_BRANCH_MISSING``): its branch file was lost, and
    a commit would start the solution again. A branch file that is there but damaged is reported as that."""
    problems = []
    for name, info in known.items():
        if (only is not None and name != only) or info["head"] is not None or name in damaged:
            continue
        nodes = [node_id for node_id in info["node_ids"] if node_id in stored]
        if nodes:
            problems.append({"code": "SOLUTION_BRANCH_MISSING", "ref": name, "solution": name, "last": nodes[-1],
                             "nodes": len(nodes), "message": f"solution {name!r} has {len(nodes)} stored node(s) "
                             f"and no branch; 'os-optics-kit node ref {name} {nodes[-1][:12]}' restores it at its "
                             "newest node"})
    return problems


def _repaired(workspace: PathLike | None, requirement: Any, lock_wait_s: float | None) -> dict:
    """Restore the damaged ``VERSION`` and refs of a tree where the records leave one possible content (``repair``)."""
    try:
        store, version = _open(workspace, requirement, empty=True), None
    except wc.WorkflowError as exc:
        if exc.code != "TREE_OBJECT_CORRUPT" or exc.details.get("kind") != "version":
            raise
        version = damage.version(st.locate(workspace, requirement), lock_wait_s)
        store = _open(workspace, requirement, empty=True)
    if not store.version_path.is_file():
        return {"restored": [], "undecided": []}  # nothing was committed yet
    found = damage.refs(store, lock_wait_s)
    return {**found, "restored": [*([version] if version else []), *found["restored"]]}


def verify(ref: str | None = None, *, solution: str | None = None, workspace: PathLike | None = None,
           engine: bool = True, failures_only: bool = False, requirement: Any = _UNSET, repair: bool = False,
           lock_wait_s: float | None = None) -> dict:
    """Verify one node (``ref``), one solution (``solution``) or the whole tree; never raises for what it finds (it
    reports it), and ``ok`` is false when anything is wrong. Only a ref or a solution name that names nothing is
    refused.

    Of every node it checks: the node document, its Project and every artifact and resource against their hashes,
    the binding of its metrics to its archived evidence, and that every parent is stored (``parents``). ``engine``:
    also re-read each object with the Engine (osc1), when the Engine is installed. A node (or a node on the ``~N``
    walk to it) that is damaged or missing is reported like any other (``"node": "TREE_OBJECT_CORRUPT"``).

    Of a solution: its nodes, its branch (a branch file that cannot be read, a branch naming a node that is not
    stored, and ``SOLUTION_BRANCH_MISSING``: stored nodes and no branch file, with the ``node ref`` that restores
    it) and its record (valid, and the node it starts from stored).

    Of the whole tree: every stored node, every branch and HEAD (``refs``), every solution record (``solutions``)
    and every mark (``marks``: a mark set on a node that is not stored, a status or title of a solution the tree
    does not have). HEAD: a HEAD file that cannot be read; ``HEAD_MISSING`` (the tree has branches and no HEAD);
    ``HEAD_DANGLING`` (HEAD names a branch that does not exist). A HEAD that names a started solution without a
    node yet is sound, and so is the ``main`` an earlier kit wrote into HEAD when it made the tree and nobody ever
    committed to: that one is listed under ``refs.notes`` (``HEAD_UNBORN``), not as a problem.

    ``notes`` (under ``refs`` and ``solutions``, only when there are any) are facts worth knowing that are no damage
    and leave ``ok`` alone: ``HEAD_UNBORN``, and ``SOLUTION_FROM_MISMATCH`` (a solution's record names another
    start than its first node has: a first commit named another parent; the readers follow the node).

    ``repair`` (whole tree only; the one form that writes): first restore a damaged ``VERSION``, branch file or HEAD
    whose content the records leave no doubt about, then verify. ``repair`` in the result lists what was ``restored``
    (``path``, ``value``, and where the damaged file is ``kept``) and what stays ``undecided`` (``message`` says how to
    decide it). No node, object, artifact or recorded event is changed.

    ``failures_only``: the bounded form ``os-optics-kit node verify`` prints: under ``nodes`` only nodes that have a
    problem, and at most ``VERIFY_NODES`` of them (``nodes_truncated`` then). ``checked`` and ``failed`` stay exact,
    and ``failures`` counts the failing nodes by the first check each fails, so a problem every node has (a lost
    ``objects/`` folder) reads as one line whatever the size of the tree."""
    if ref is not None and solution is not None:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "give a node (REF) or --solution NAME, not both")
    if repair and (ref is not None or solution is not None):
        raise wc.WorkflowError("ARGUMENTS_INVALID", "--repair works on the whole tree: leave REF and --solution out")
    repaired = _repaired(workspace, requirement, lock_wait_s) if repair else None
    store = _open(workspace, requirement, empty=True)
    scope = "node" if ref is not None else "solution" if solution is not None else "tree"
    stored = set(store.node_ids())
    ref_problems: list[dict] = []
    ref_notes: list[dict] = []
    solution_problems: list[dict] = []
    solution_notes: list[dict] = []
    mark_problems: list[dict] = []
    results: list[dict] = []
    found: sol.Lines | None = None
    if ref is not None:
        ids = _verify_target(store, ref, results, ref_problems)
    elif solution is not None:
        st.check_branch(solution)
        found = sol.lines(store)
        known = sol.solutions_of(store, found=found)
        if solution not in known:
            raise solution_not_found(store, solution, list(known))
        ids = [node_id for node_id in known[solution]["node_ids"] if node_id in stored]
        damaged: set[str] = set()
        try:
            head = store.read_ref(solution)  # the branch itself: a damaged file is a finding, not "no node yet"
        except wc.WorkflowError as exc:
            ref_problems.append({"code": exc.code, "ref": solution, "message": str(exc), **exc.details})
            head = None
            damaged.add(solution)
        if head is not None and head not in stored:
            ref_problems.append({"code": "TREE_OBJECT_MISSING", "ref": solution, "node_id": head})
        elif head is not None and head not in ids:
            ids.append(head)  # a branch pointed at a node of another line (node ref): verify what it names
        ref_problems += _lost_branches(known, stored, damaged, solution)
    else:
        ids = sorted(stored)
    for node_id in ids:
        try:
            node = store.read_node(node_id)
        except wc.WorkflowError as exc:
            results.append({"node_id": node_id, "ok": False, "node": exc.code})
            continue
        checked = _verification(store, node, engine=engine)
        absent = [parent for parent in node["identity"].get("parents") or () if parent not in stored]
        checked["parents"] = {"ok": not absent, "missing": absent}
        checked["ok"] = checked["ok"] and not absent
        results.append({"node_id": node_id, "node": "ok", **checked})
    if scope == "tree":
        found = sol.lines(store)
        known = sol.solutions_of(store, found=found)
        refs, damaged = _readable_refs(store, ref_problems)
        try:
            raw_head = store.read_head()
        except wc.WorkflowError as exc:
            ref_problems.append({"code": exc.code, "ref": "HEAD", "message": str(exc), **exc.details})
            raw_head = ""
        symbolic = raw_head is not None and raw_head.startswith("ref: refs/heads/")
        head_branch = raw_head[len("ref: refs/heads/"):] if raw_head and symbolic else None
        head_node = raw_head if raw_head and not symbolic else None
        for name, node_id in [*refs.items(), *([("HEAD", head_node)] if head_node else [])]:
            if node_id not in stored:
                ref_problems.append({"code": "TREE_OBJECT_MISSING", "ref": name, "node_id": node_id})
        if raw_head is None and refs:
            ref_problems.append({"code": "HEAD_MISSING", "ref": "HEAD", "message": "the tree has branches and no "
                                 "HEAD; the next commit writes it (it will name that commit's solution)"})
        elif head_branch is not None and head_branch not in refs and head_branch not in damaged and refs \
                and not store.started(head_branch):
            if head_branch == st.DEFAULT_BRANCH and not found.nodes.get(head_branch):
                # an earlier kit wrote HEAD -> main when it made the tree; every commit named another solution
                ref_notes.append({"code": "HEAD_UNBORN", "ref": "HEAD", "branch": head_branch, "message":
                                  f"HEAD names {head_branch!r}, which an earlier kit set when it made the tree and "
                                  "nobody committed to; nothing is damaged (a commit of a process that has no "
                                  f"solution of its own starts {head_branch!r}, any other commit leaves or moves "
                                  "HEAD)"})
            else:
                ref_problems.append({"code": "HEAD_DANGLING", "ref": "HEAD", "branch": head_branch, "message":
                                     f"HEAD names {head_branch!r}, which has no node; the next commit moves HEAD to "
                                     "its solution"})
        ref_problems += _lost_branches(known, stored, damaged, None)
    if scope != "node":
        solution_problems, solution_notes = _solution_problems(store, stored, only=solution, found=found)
    if scope == "tree":
        marks = sol.read_marks(store)
        names = set(sol.read_solutions(store)) | set(refs) | damaged | set(found.nodes if found else ())
        for node_id in marks.marked_nodes():
            if node_id not in stored:
                mark_problems.append({"code": "MARK_NODE_MISSING", "node_id": node_id,
                                      "marks": [m for m, r in marks.marks(node_id).items() if r["on"]]})
        for name in marks.named_solutions():
            if name not in names:
                mark_problems.append({"code": "MARK_SOLUTION_MISSING", "solution": name})
    ok = (all(item["ok"] for item in results) and not ref_problems and not solution_problems and not mark_problems)
    failing = [item for item in results if not item["ok"]]
    failures: dict[str, int] = {}
    for item in failing:
        code = _first_failure(item)
        failures[code] = failures.get(code, 0) + 1
    listed = failing[:VERIFY_NODES] if failures_only else results
    return {"status": "COMPLETED", "ok": ok, "scope": scope, "checked": len(results), "failed": len(failing),
            "failures": failures, "nodes": listed, "nodes_truncated": failures_only and len(failing) > len(listed),
            "refs": {"ok": not ref_problems, "problems": ref_problems, **({"notes": ref_notes} if ref_notes else {})},
            "solutions": {"ok": not solution_problems, "problems": solution_problems,
                          **({"notes": solution_notes} if solution_notes else {})},
            "marks": {"ok": not mark_problems, "problems": mark_problems},
            **({"repair": repaired} if repaired is not None else {}), "requirement": store.design or None, "workspace": store.workspace.as_posix()}


def _solution_problems(store: st.TreeStore, stored: set[str], *, only: str | None = None,
                       found: sol.Lines | None = None) -> tuple[list[dict], list[dict]]:
    """``(problems, notes)`` of the stored solution records (all, or the one of solution ``only``). Problems: a file
    that is no valid record of its name (``SOLUTION_RECORD_INVALID``), a record starting from a node that is not
    stored (``SOLUTION_FROM_MISSING``). Notes (no damage): a record whose ``from`` is not the first parent of the
    solution's first stored node (``SOLUTION_FROM_MISMATCH``: the first commit named another parent; a record is
    never rewritten, and the readers follow the node)."""
    problems: list[dict] = []
    notes: list[dict] = []
    try:
        names = sorted(os.listdir(store.solutions_dir))
    except OSError:
        return problems, notes
    for file_name in names:
        name = file_name[:-5] if file_name.endswith(".json") else None
        if only is not None and name != only:
            continue
        if name is None or st.branch_problem(name) is not None:
            if not file_name.startswith("."):
                problems.append({"code": "SOLUTION_RECORD_INVALID", "file": file_name, "field": "name"})
            continue
        try:
            record = json.loads((store._read(store.solution_path(name)) or b"").decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError, OSError):
            record = None
        field = sol.solution_problem(record, name)
        if field is not None:
            problems.append({"code": "SOLUTION_RECORD_INVALID", "solution": name, "field": field})
            continue
        start = (record.get("from") or {}).get("node")
        if start is not None and start not in stored:
            problems.append({"code": "SOLUTION_FROM_MISSING", "solution": name, "node_id": start})
        first = next((node_id for node_id in (found.nodes.get(name) if found else None) or ()
                      if node_id in stored), None)
        if first is not None:
            try:
                parents = store.read_node(first)["identity"]["parents"]
            except (wc.WorkflowError, KeyError, TypeError):
                continue  # reported with the node
            actual = parents[0] if parents else None
            if actual != start and first == (found.nodes[name][0] if found else None):
                notes.append({"code": "SOLUTION_FROM_MISMATCH", "solution": name, "record": start, "node": actual,
                              "first_node": first, "message": f"the record of {name!r} says it starts from "
                              f"{start or 'the requirement'}, its first node has parent "
                              f"{actual or 'none (a root)'}; 'node status' and the Viewer follow the node"})
    return problems, notes


# --------------------------------------------------------------------------------------------- solutions / marks

def _one_line(text: Any, what: str, limit: int) -> str:
    value = text.strip() if isinstance(text, str) else ""
    if not value or len(value) > limit or "\n" in value or "\r" in value:
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"{what} is one line of 1 to {limit} characters", limit=limit)
    return value


def _default_target(store: st.TreeStore) -> str | None:
    """The solution a commit without ``--branch`` writes in this tree now (``_commit_target``), None when it would
    be refused for lack of one."""
    try:
        return _commit_target(store, None, *store.head())
    except wc.WorkflowError:
        return None


def current_solution(store: st.TreeStore) -> str | None:
    """The solution this process works on, when one is set: the one a host bound it to; else, outside a host, the
    workspace's current solution; else the solution the tree's HEAD names (the workspace-wide tree of an earlier
    kit has no other pointer), else the tree's only solution."""
    return store.variant or store.solution or default_solution(store)


def solution_start(name: str, *, start: str | None = None, title: str | None = None,
                   workspace: PathLike | None = None, requirement: Any = _UNSET,
                   lock_wait_s: float | None = None) -> dict:
    """Start a solution: publish its record (``solutions`` module). ``start``: the node it starts from (a ref), or
    None / ``"requirement"``: the requirement itself (its first node has no parent). A name that is taken, by a
    record or a branch, or by another writer starting the same name at this moment, gets a suffix (``NAME-2``,
    ``NAME-3``, ...); nobody is refused. The solution's branch appears with its first commit, which continues
    ``start``. Creates the tree, and outside a host the requirement, when there is none yet (never when ``start``
    names a node: ``REF_NOT_FOUND``, nothing created).

    Outside a host the started solution becomes the one the next commit without ``--branch`` writes (``current``
    true): in the workspace's current requirement through ``current.json``; in the workspace-wide tree of an
    earlier kit, which has no such pointer, by pointing the tree's HEAD at it (``TreeStore.point_head``). Where it
    does not (``current`` false), ``next`` says where commits go and what to do: inside a host the conversation
    stays on the solution it is bound to (``bound``), and the host's ``requirement`` tool (action ``solution``)
    binds a conversation to the new one; a requirement that is not the workspace's current one is written by naming
    it.

    Returns ``{"solution": ACTUAL, "requested": NAME, "renamed": bool, "from": {"node": ID} | None, "title",
    "requirement": ID | None, "current": bool}``, with ``next`` (and ``bound``) when ``current`` is false."""
    st.check_branch(name)
    if title is not None:
        title = _one_line(title, "a solution's title", sol.TITLE_MAX)
    named = [] if start is None or start == "requirement" else [start]
    store = _open_writer(workspace, requirement, named=named)
    try:
        node_id = _resolve(store, start) if named else None
        actual = _claim(store, name, start=node_id, title=title, origin="start")
        current, bound, step = False, None, None
        commit_here = f"os-optics-kit node commit FILE --branch {actual}"
        if design_scope.current() is not None:
            bound = store.variant
            if bound is not None:
                step = (f"this conversation stays bound to solution {bound!r}: its commits keep going there, and a "
                        f"commit here with --branch {actual} is refused once {actual!r} has a node. To work on "
                        f"{actual!r}, use the host's `requirement` tool (action solution), which binds a "
                        "conversation to it")
            else:
                default = _default_target(store)
                step = (f"commits here still go to {repr(default) if default else 'the solution HEAD names'}: this "
                        f"conversation has no solution of its own. Commit to {actual!r} with '{commit_here}' (on "
                        "every commit), or bind the conversation to it with the host's `requirement` tool (action "
                        "solution)")
        elif store.current:
            current = _set_current(store, actual, (store.solution, None))
            if not current:
                step = (f"another command changed the workspace's current solution meanwhile; commit to {actual!r} "
                        f"with '{commit_here}'")
        elif store.design:
            step = (f"requirement {store.design} is not the workspace's current one, so a commit without options "
                    f"goes elsewhere; commit to {actual!r} with '{commit_here} --requirement {store.design}', or "
                    f"make it current first: 'os-optics-kit requirement use {store.design} --solution {actual}'")
        else:
            # the workspace-wide tree of an earlier kit: its HEAD is the only pointer a commit follows
            with store.locked(lock_wait_s):
                store.point_head(actual)
            current = design_scope.read_current(store.workspace) is None and bool(store.node_ids())
            if not current:
                step = (f"HEAD of the workspace-wide tree names {actual!r} now, but a commit without options uses "
                        f"the workspace's current requirement; commit to {actual!r} with '{commit_here} "
                        "--requirement none'")
    except wc.WorkflowError as exc:
        raise _with_created(store, exc) from None
    result = {"status": "COMPLETED", "solution": actual, "requested": name, "renamed": actual != name,
              "from": {"node": node_id} if node_id else None, "title": title, "requirement": store.design or None,
              "current": current, "workspace": store.workspace.as_posix()}
    if bound is not None:
        result["bound"] = bound
    if step is not None:
        result["next"] = step
    if store.created:
        result["requirement_created"] = store.created
    return result


def solution_list(*, workspace: PathLike | None = None, requirement: Any = _UNSET) -> dict:
    """Every solution of the tree, oldest first (stored records and, for a tree of an earlier kit, the solutions its
    branches and commits show): ``{"solutions": [{"name", "title", "status", "reason", "from": {"node", "solution"}
    | None, "head", "nodes", "registered", "created_at"}], "chosen", "current", "requirement"}``. ``nodes``: its
    stored nodes; ``current``: the solution this process works on, when one is set (``current_solution``: the bound
    solution, the workspace's current one, else the one the tree's HEAD names). A registered requirement that has
    no node yet lists none."""
    store = _open(workspace, requirement, empty=True)
    known = sol.solutions_of(store)
    stored = set(store.node_ids())
    marks = sol.read_marks(store)
    entries = [{"name": name, "title": info["title"], "status": info["status"], "reason": info["reason"],
                "from": info["from"], "head": info["head"],
                "nodes": sum(1 for node_id in info["node_ids"] if node_id in stored),
                "registered": info["registered"], "created_at": info["created_at"]} for name, info in known.items()]
    return {"status": "COMPLETED", "solutions": entries, "chosen": marks.chosen if marks.chosen in known else None,
            "current": current_solution(store), "requirement": store.design or None,
            "workspace": store.workspace.as_posix()}


def _known_solution(store: st.TreeStore, name: str) -> None:
    st.check_branch(name)
    known = solution_names(store)
    if name not in known:
        raise solution_not_found(store, name, known)


def solution_status(name: str, status: str, *, reason: str | None = None, workspace: PathLike | None = None,
                    lock_wait_s: float | None = None, requirement: Any = _UNSET) -> dict:
    """Record the status of a solution as a mark: ``active``, ``abandoned`` (``reason`` required: everything is kept,
    and why it was left is recorded) or ``chosen`` (at most one solution of a tree: choosing one makes an earlier
    chosen solution ``active`` again). Returns ``{"solution", "solution_status", "reason", "previous", "chosen"}``."""
    if status not in sol.STATUSES:
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"status {status!r}: one of {', '.join(sol.STATUSES)}",
                               statuses=list(sol.STATUSES))
    if reason is not None:
        reason = reason.strip()
        if not reason or len(reason) > sol.REASON_MAX:
            raise wc.WorkflowError("ARGUMENTS_INVALID", f"the reason has 1 to {sol.REASON_MAX} characters",
                                   limit=sol.REASON_MAX)
    if status == "abandoned" and reason is None:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "abandoning a solution needs --reason TEXT: say why it is left "
                               "(its nodes are all kept)", solution=name)
    store = _open(workspace, requirement)
    _known_solution(store, name)
    with store.locked(lock_wait_s) as recovered:
        before = sol.read_marks(store)
        previous = before.status(name)
        changed = previous != status or before.reason(name) != reason
        if changed:
            store.append_mark({"v": sol.MARK_VERSION, "kind": "solution.status", "solution": name, "status": status,
                               "reason": reason, "actor": st.provenance_actor(), "at": st.timestamp()})
        chosen = sol.read_marks(store).chosen
    return _with_recovered({"status": "COMPLETED", "solution": name, "solution_status": status, "reason": reason,
                            "previous": previous, "changed": changed, "chosen": chosen,
                            "requirement": store.design or None, "workspace": store.workspace.as_posix()}, recovered)


def solution_title(name: str, title: str, *, workspace: PathLike | None = None, lock_wait_s: float | None = None,
                   requirement: Any = _UNSET) -> dict:
    """Give a solution a title (a mark; its record is never rewritten). Returns ``{"solution", "title",
    "previous"}``."""
    title = _one_line(title, "a solution's title", sol.TITLE_MAX)
    store = _open(workspace, requirement)
    _known_solution(store, name)
    with store.locked(lock_wait_s) as recovered:
        previous = sol.read_marks(store).title(name) or (sol.read_solution(store, name) or {}).get("title")
        changed = previous != title
        if changed:
            store.append_mark({"v": sol.MARK_VERSION, "kind": "solution.title", "solution": name, "title": title,
                               "actor": st.provenance_actor(), "at": st.timestamp()})
    return _with_recovered({"status": "COMPLETED", "solution": name, "title": title, "previous": previous,
                            "changed": changed, "requirement": store.design or None,
                            "workspace": store.workspace.as_posix()}, recovered)


def mark(ref: str, name: str, *, on: bool = True, message: str | None = None, workspace: PathLike | None = None,
         lock_wait_s: float | None = None, requirement: Any = _UNSET) -> dict:
    """Set (``on``) or withdraw a mark of a node: ``milestone`` (worth a person's attention: a baseline, an accepted
    change) or ``delivery`` (what was delivered). A mark is a line appended to ``marks.jsonl``; the node is never
    rewritten. Returns ``{"node_id", "label", "mark", "on", "changed", "milestone", "marks"}`` (``marks``: the marks
    the node carries now); setting ``delivery`` also returns ``criteria_changes``: how what the node is judged by
    differs from what the requirement was first judged by (``criteria.changes``)."""
    if name not in sol.NODE_MARKS:
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"unknown mark {name!r}: one of {', '.join(sol.NODE_MARKS)}",
                               marks=list(sol.NODE_MARKS))
    note = None
    if message is not None:
        if not on:
            raise wc.WorkflowError("ARGUMENTS_INVALID", "a withdrawn mark carries no message")
        note = _first_line(message, sol.MESSAGE_MAX)
    store = _open(workspace, requirement)
    node_id = _resolve(store, ref)
    with store.locked(lock_wait_s) as recovered:
        provenance = store.read_provenance()
        _milestone, active = sol.node_marks(sol.read_marks(store), node_id, provenance.get(node_id))
        changed = (name in active) != on or (on and note is not None)
        if changed:
            store.append_mark(_node_mark(node_id, name, on, note))
        milestone, active = sol.node_marks(sol.read_marks(store), node_id, provenance.get(node_id))
    return _with_recovered({"status": "COMPLETED", "node_id": node_id,
                            "label": sol.lines(store, provenance=provenance).label(node_id), "mark": name, "on": on,
                            "changed": changed, "milestone": milestone, "marks": active,
                            **({"criteria_changes": criteria.changes(store, node_id)}
                               if on and name == "delivery" else {}),
                            "requirement": store.design or None, "workspace": store.workspace.as_posix()}, recovered)


def status(*, solution: str | None = None, workspace: PathLike | None = None, requirement: Any = _UNSET) -> dict:
    """The state of a requirement's tree in one bounded document (``solutions.overview``): the requirement, its
    solutions with status, newest node, milestones and metrics, and the runs in progress of each (``running``).
    ``solution``: only that solution under ``solutions`` (the counts stay the whole tree's), read in full whatever
    the document's bounds. A worker reads this instead of walking the log. A registered requirement that has no node
    yet answers with the requirement and no solution. ``current``: the solution this process works on
    (``current_solution``); a document cut to its bound of solutions still lists it.

    ``running`` of a solution: its runs in progress, newest first: ``[{"case", "attempt", "started_at",
    "conversation", "activity"}]`` (``conversation``: the conversation that started it, ``activity``: the analysis
    command of an analysis; each only when known), at most ``RUNNING_MAX``. ``running_attempts`` gives them all,
    also those that name the requirement and no solution (a run started before the requirement had one)."""
    store = _open(workspace, requirement, empty=True)
    if solution is not None:
        st.check_branch(solution)
    current = current_solution(store)
    document = sol.overview(store, only=solution, keep=[current])
    if solution is not None and not document["solutions"]:
        raise solution_not_found(store, solution)
    running = running_attempts(store)
    for entry in document["solutions"]:
        found = [item for item in running if item["solution"] == entry["name"]]
        entry["running"] = [_running_entry(item) for item in found[:RUNNING_MAX]]
    document["current"] = current
    return document


#: Runs in progress ``status`` lists for one solution (the newest).
RUNNING_MAX = 20


def _running_entry(item: dict) -> dict:
    entry = {"case": item["case"], "attempt": item["attempt"], "started_at": item["started_at"]}
    for key in ("conversation", "activity"):
        if item.get(key):
            entry[key] = item[key]
    return entry


def running_attempts(store: st.TreeStore) -> list[dict]:
    """The runs in progress of the tree's requirement, newest first: the attempts of the workspace's live channel
    that started, have not ended and still live (``live.registry.running_attempts``), and name this requirement.
    Each: ``{"case", "attempt", "started_at", "started_t", "solution", "conversation", "activity"}`` (``solution``
    None: the attempt names none; ``activity``: the analysis command, None for a run). The channels read: the
    workspace's own (``.os-optics/live``), the one the environment names, and the cache channel of the workspace
    folder when this kit keeps it. Lock-free; a channel that is missing or damaged gives no attempt, never an error.
    The workspace-wide tree (no requirement) has none."""
    if not store.design:
        return []
    try:
        from ..live import registry
        from ..live.channel import FOLDER_MARK, env_channel, folder_channel, workspace_channel

        channels = [env_channel(), workspace_channel(store.workspace)]
        kept = folder_channel(store.workspace / "project.json")
        if (kept / FOLDER_MARK).is_file():
            channels.append(kept)
        found: dict[tuple[str, str, int], dict] = {}
        for channel in dict.fromkeys(c.resolve() for c in channels if c is not None):
            for item in registry.running_attempts(channel, store.design):
                found.setdefault((channel.as_posix(), item["case"], item["attempt"]), item)
    except Exception:  # noqa: BLE001 - the live channel never fails a read of the tree
        return []
    return sorted(found.values(), key=lambda item: (item.get("started_t") or 0.0, item["case"], item["attempt"]),
                  reverse=True)


# --------------------------------------------------------------------------------------------- reproduce

#: What ``reproduce`` answers.
REPRODUCED, DIFFERENT, NOT_COMPARABLE = "REPRODUCED", "DIFFERENT", "NOT_COMPARABLE"
#: A reproduced value that is not EXACT (``workflow_common.target_value_use``) may differ by this much, relative to
#: the larger of the two values, or absolutely; an EXACT value must be equal.
REPRODUCE_REL_TOL = 1e-9
REPRODUCE_ABS_TOL = 1e-12
#: Metrics ``reproduce`` lists.
REPRODUCE_ITEMS = 200


def _private_folder(keep: PathLike | None) -> tuple[Path, bool]:
    """``(folder, temporary)``: ``keep`` (a new or empty folder, created) or a new temporary folder."""
    if keep is None:
        # not tempfile.mkdtemp: on Windows its folder cannot be written inside a host's sandbox (_tempdir)
        try:
            return Path(_tempdir.mkdtemp(prefix="os-optics-reproduce-")), True
        except (FileNotFoundError, PermissionError):  # no usable temporary directory (a read-only sandbox), or
            # one whose new folder the system refuses
            raise wc.WorkflowError(
                "WRITE_DENIED", "cannot create a temporary folder for the new run: no temporary directory can be "
                "written (permission denied, or none exists). This process may not write there (a read-only sandbox "
                "or a read-only folder); reading works as usual. --keep DIR runs it in a folder this process may "
                "write; under a read-only sandbox there is none until the host grants write access") from None
    folder = Path(keep)
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"--keep {folder.as_posix()} is not empty: name a new or an "
                               "empty folder (the node's Project and its new run are written there)",
                               path=folder.as_posix())
    folder.mkdir(parents=True, exist_ok=True)
    return folder, False


def _compared(recorded: dict | None, got: dict | None, exact_build: bool) -> dict:
    """One metric of a node and of its new run, compared (``reproduce``)."""
    old: dict = recorded or {}
    new: dict = got or {}
    a: Any = old.get("value")
    b: Any = new.get("value")
    kinds = old.get("value_kind"), new.get("value_kind")
    item: dict = {"id": old.get("id", new.get("id")), "metric": old.get("metric", new.get("metric")),
                  "unit": old.get("unit", new.get("unit")), "recorded": a, "got": b, "difference": None,
                  "relative_difference": None, "value_kind": kinds[0], "status": old.get("status"),
                  "got_status": new.get("status")}
    if not old or not new:
        item.update(rule="present", same=False)
    elif old.get("unit") != new.get("unit"):
        item.update(rule="unit", same=False, got_unit=new.get("unit"))
    elif not _number(a) or not _number(b):
        item.update(rule="value", same=a is None and b is None)
    else:
        item["difference"] = b - a
        scale = max(abs(a), abs(b))
        item["relative_difference"] = abs(b - a) / scale if scale > 0 else 0.0
        if exact_build and kinds == ("EXACT", "EXACT"):
            item.update(rule="exact", same=a == b)
        else:
            item.update(rule="tolerance", same=math.isclose(a, b, rel_tol=REPRODUCE_REL_TOL,
                                                             abs_tol=REPRODUCE_ABS_TOL))
    return item


def reproduce(ref: str, *, keep: PathLike | None = None, workspace: PathLike | None = None,
              requirement: Any = _UNSET) -> dict:
    """Run a node's design again and compare the result with the metrics the node records (for a reviewer).

    The node is checked out, verified, to a private folder (a temporary one, removed afterwards; ``keep``: a new or
    empty folder that stays, with the Project as ``project.json`` and the new run in ``run``), the Engine runs it
    there (``os-optics project run project.json --out-dir run``, the run ``node commit --run`` records), and every
    recorded metric is compared with the new run's target of the same id: an EXACT value must be equal, any other
    value may differ by ``REPRODUCE_REL_TOL`` relative (``tolerance`` in the result). Nothing is written to the tree
    or to the live channel.

    ``status``: ``REPRODUCED`` (every compared metric is the same), ``DIFFERENT`` (``items`` says which: ``recorded``,
    ``got``, ``difference``, ``relative_difference``, ``same``; also when the Engine does not finish the run this
    time) or ``NOT_COMPARABLE`` with a ``reason`` that says what to do: the node records no metrics, its metrics come
    from another Engine build or from other Engine input (another catalog release), it cannot be checked out (a
    resource or an object is missing), or none of its metrics is a target of the design."""
    design_scope.guard_delivery("reproduce", workspace=workspace, requirement=requirement)
    store = _open(workspace, requirement)
    node_id = _resolve(store, ref)
    node = store.read_node(node_id)
    identity = node["identity"]
    try:
        label = sol.lines(store).label(node_id)
    except (wc.WorkflowError, OSError, ValueError, KeyError, TypeError):
        label = None
    metrics = identity.get("metrics") or {}
    provenance = metrics.get("provenance") or {}
    recorded_items = {item["id"]: item for item in metrics.get("items") or () if isinstance(item, dict)
                      and isinstance(item.get("id"), str)}
    current_build = nd.engine_block()["build_id"]
    recorded_build = _metric_build(node)
    result: dict = {"status": NOT_COMPARABLE, "node_id": node_id, "label": label, "reason": None, "compared": 0,
                    "different": 0, "items": [],
                    "engine": {"build_id": current_build, "recorded_build_id": recorded_build},
                    "tolerance": {"relative": REPRODUCE_REL_TOL, "absolute": REPRODUCE_ABS_TOL,
                                  "applies_to": "values that are not EXACT; an EXACT value must be equal"},
                    "run": None, "kept": None, "requirement": store.design or None,
                    "workspace": store.workspace.as_posix()}

    def answer(status: str, reason: str | None) -> dict:
        result["status"], result["reason"] = status, reason
        return result

    short = node_id[:12]
    if not recorded_items:
        return answer(NOT_COMPARABLE, "this node records no metrics (it was committed without a run, or it is a "
                      "study's node), so there is "
                      f"nothing to compare a new run with. To give the design metrics: 'os-optics-kit node checkout "
                      f"{short} --out P.json', 'os-optics project run P.json --out-dir RUN', then 'os-optics-kit "
                      "node commit P.json --run RUN'")
    if recorded_build != current_build:
        return answer(NOT_COMPARABLE, f"the node's metrics were computed by Engine build {recorded_build}; the "
                      f"installed Engine is build {current_build}, and values of two builds are not compared. "
                      "Install that build to reproduce the node, or run the design with this build and commit the "
                      "run as a new node")
    folder, temporary = _private_folder(keep)
    try:
        project, run_dir = folder / "project.json", folder / "run"
        try:
            checkout(node_id, project, move_head=False, workspace=workspace, requirement=requirement)
        except wc.WorkflowError as exc:
            if exc.code not in ("RESOURCE_MISSING", "TREE_OBJECT_MISSING", "TREE_OBJECT_CORRUPT"):
                raise
            return answer(NOT_COMPARABLE, f"the node cannot be checked out ({exc.code}: {exc}). 'os-optics-kit node "
                          f"verify {short}' lists what is missing or damaged; a node whose files are gone cannot be "
                          "reproduced")
        environment = {key: value for key, value in os.environ.items() if key != "OS_OPTICS_KIT_LIVE_AUTO"}
        done = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(project), "--out-dir",
                               str(run_dir)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, env=environment)
        result["run"] = {"exit_code": done.returncode}
        if done.returncode not in (0, 1, 2, 3):
            result["run"]["stderr"] = done.stderr.strip()[-800:] or None
            return answer(DIFFERENT, f"the Engine did not finish a run of the node's design this time (exit code "
                          f"{done.returncode}), although the node records the result of one by the same build")
        try:
            got, _evidence = nd.run_metrics(nd.load_project_file(project), run_dir)
        except wc.WorkflowError as exc:
            return answer(NOT_COMPARABLE, f"the new run cannot be read as the run of this design ({exc.code}: "
                          f"{exc})")
        new = got["provenance"]
        result["run"].update({"result_hash": new.get("result_hash"),
                              "recorded_result_hash": provenance.get("result_hash"),
                              "engine_input_hash": new.get("engine_input_hash"),
                              "recorded_engine_input_hash": provenance.get("engine_input_hash"),
                              "catalog_version": new.get("catalog_version"),
                              "recorded_catalog_version": _metric_catalog(node)})
        stated = provenance.get("engine_input_hash")
        if stated is not None and new.get("engine_input_hash") != stated:
            return answer(NOT_COMPARABLE, "the Engine's input for this design is not what it was when the node was "
                          f"recorded (catalog release then: {_metric_catalog(node)}, now: "
                          f"{new.get('catalog_version')}), so the values are not compared. Install the catalog "
                          "release the node names, or run the design now and commit the run as a new node")
        got_items = {item["id"]: item for item in got["items"] if isinstance(item.get("id"), str)}
        from_run = provenance.get("source") == "run"
        items = []
        for metric_id in sorted(recorded_items):
            if metric_id not in got_items and not from_run:
                continue  # a metric of a metrics file that is no target of the design: the Engine does not compute it
            items.append(_compared(recorded_items[metric_id], got_items.get(metric_id), True))
        if from_run:  # a target the recorded run did not have (it cannot differ for one Project; reported if it does)
            items += [_compared(None, got_items[metric_id], True) for metric_id in sorted(got_items)
                      if metric_id not in recorded_items]
        result["compared"] = len(items)
        result["different"] = sum(1 for item in items if not item["same"])
        ordered = sorted(items, key=lambda item: item["same"])  # the different ones first
        result["items"] = ordered[:REPRODUCE_ITEMS]
        if not items:
            return answer(NOT_COMPARABLE, "none of the metrics this node records (from a metrics file) is a target "
                          "of its design, so the Engine computes nothing to compare them with")
        if result["different"]:
            return answer(DIFFERENT, f"{result['different']} of {len(items)} metrics differ from the recorded ones")
        return answer(REPRODUCED, None)
    finally:
        if temporary:
            shutil.rmtree(folder, ignore_errors=True)
        else:
            result["kept"] = folder.as_posix()


def gc(*, dry_run: bool = False, grace_s: float = 3600.0, workspace: PathLike | None = None,
       lock_wait_s: float | None = None, requirement: Any = _UNSET) -> dict:
    """Remove unreachable nodes, objects and artifacts and staging leftovers older than ``grace_s`` (see
    ``store.TreeStore.gc``); ``dry_run`` only reports."""
    if grace_s < 0:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "the grace period is not negative", grace_s=grace_s)
    return _open(workspace, requirement).gc(dry_run=dry_run, grace_s=grace_s, lock_wait_s=lock_wait_s)


def layout(chat_mode: str, *, reason: str | None = None, workspace: PathLike | None = None,
           lock_wait_s: float | None = None, requirement: Any = _UNSET) -> dict:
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
    store = _open(workspace, requirement, create=True)
    with store.locked(lock_wait_s) as recovered:
        seq = store.append_event({"type": "ui.layout", "chat_mode": chat_mode, "reason": reason})
    return _with_recovered({"status": "COMPLETED", "chat_mode": chat_mode, "seq": seq,
                            "workspace": store.workspace.as_posix()}, recovered)


def read_events(workspace: PathLike | None = None, after_seq: int = 0, *, requirement: Any = _UNSET) -> list[dict]:
    """Every complete journal event with ``seq > after_seq``, in seq order (unknown types skipped)."""
    return _open(workspace, requirement).read_events(after_seq)


def schema(name: str) -> dict:
    """A copy of the JSON Schema ``node``, ``event``, ``artifact`` or ``tree``."""
    return schemas.schema(name)
