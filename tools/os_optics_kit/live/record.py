"""Which requirement and solution a run belongs to, and the node a finished run or study becomes.

A run belongs to a requirement in one of two ways (``resolve_scope``):

* a host bound the process (``design_scope.current``: ``DSH_OSO_DESIGN_*``): the bound requirement, in the bound
  workspace; its solution is the bound working copy (``DSH_OSO_DESIGN_VARIANT``), else the solution the requirement's
  tree offers (the branch its HEAD names, else its only solution, else none yet);
* no binding: the Project lies in a workspace (the nearest folder from its own upward that holds a workspace's
  records, ``design_scope.is_workspace``) whose ``.os-optics/current.json`` names a registered requirement: that
  requirement, and its current solution (else what its tree offers). The Project's own place decides, not the
  directory the command was started in: the run's records then lie in that workspace's live channel, beside the
  tree they name.

Any other run belongs to no requirement: its records name none, and nothing is committed for it. A requirement is
never created here (``tree.commit`` would start one in a fresh workspace: only a commit somebody asks for does that).

A bound working copy records its own work only (``own_work``, the rule ``adopt`` publishes by): a run of a Project
inside the bound workspace whose run directory lies inside the bound workspace too, and inside the working copy's
folder when the host gave one (``DSH_OSO_DESIGN_DIR``); a study whose Project lies inside the bound workspace. A run
or study of anything else a bound process makes (the Kit's own case verification, of the library's Projects, also
with ``--out`` inside the workspace; a Project of another place) is shown on the live channel as before and is no
node of the requirement.

A finished run with a current result is committed to its solution by itself (``run_node``): the node's parent is the
solution's newest node, the run's evidence is archived, its provenance says ``auto`` / ``kind: run``, and no mark is
set, so the node is no milestone until somebody marks it. The same content again is the same node; two runs of one
solution that finish at the same moment are both recorded, one after the other. A finished study is one node
(``study_node``): the study's Project with the study's result summary as an artifact (role ``study.result``),
provenance ``auto`` / ``kind: study``; its samples are never nodes. Neither ever fails what it records: ``run_node``
and ``study_node`` return what happened and raise nothing.

Some runs the design tree cannot record as a node, whatever happens around them (``unrecordable``): a run of a
Project with configurations (one run directory per configuration: a zoom study's output Project is one), and a run of
a Project that references files the tree cannot archive (only FILE modulator patterns are archived). Such a run is not
committed and warns about nothing: ``run_node`` returns ``{"skipped": {"reason", "message"}}`` once, which the
attempt's end record keeps as ``node_skipped``.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import IO, Any, Mapping

from .. import _output, design_scope
from ..workflow_common import WorkflowError
from .registry import design_fields

__all__ = ["AUTO_LOCK_WAIT_S", "NODE_KEYS", "NOT_RECORDED", "STUDY_RESULT_ROLE", "Scope", "node_line", "own_work",
           "resolve_scope", "run_hint", "run_node", "study_hint", "study_node", "unrecordable", "warning_of"]

#: Seconds an automatic commit waits for the tree's lock (a commit holds it for a moment; the run is over, and its
#: caller is waiting for the command to return).
AUTO_LOCK_WAIT_S = 15.0
#: Times an automatic commit is made again when another writer moved the solution meanwhile (``REF_CHANGED``).
AUTO_TRIES = 4
#: The members of the ``{"node": {...}}`` line a run prints for the node it became.
NODE_KEYS = ("node_id", "label", "solution", "requirement", "created")
#: The artifact role of a study's result summary on its node.
STUDY_RESULT_ROLE = "study.result"
#: The code of the warning for a finished run or study that could not be recorded.
NOT_RECORDED = "NODE_NOT_RECORDED"


@dataclass(frozen=True)
class Scope:
    """The requirement a run belongs to (``resolve_scope``); ``design`` None: none."""

    design: str | None = None
    #: the working copy a host bound the process to (only under a binding)
    variant: str | None = None
    solution: str | None = None
    workspace: Path | None = None
    #: a host binding (the environment carries it); False: the workspace's current requirement
    bound: bool = False
    #: the bound working copy's own folder (``DSH_OSO_DESIGN_DIR``), when the host gave one
    dir: Path | None = None

    def fields(self) -> dict[str, Any]:
        """``{"design", "variant", "solution"}``: the members a live record carries (``registry.design_fields``)."""
        return design_fields(self.design, self.variant, self.solution)


def _tree_solution(workspace: Path, design: str) -> str | None:
    """The solution the requirement's tree offers when none is named: the branch its HEAD names, else its only
    solution, else None (no tree yet, several solutions and no HEAD, or a tree that cannot be read)."""
    try:
        from ..tree import api
        from ..tree import store as st

        # Without the delivery check: only a branch name is read, and a refusal would be recorded as the actor's attempt.
        return api.default_solution(st.TreeStore._resolved(workspace, design=design))
    except Exception:  # noqa: BLE001 - a tree that cannot be read names no solution; the run goes on
        return None


def resolve_scope(project: str | os.PathLike | None, environ: Mapping[str, str] | None = None) -> Scope:
    """The requirement and solution a run of ``project`` belongs to (module docstring). A malformed host binding is
    refused (``design_scope.current``: ``DESIGN_ID_INVALID``, a ``WorkflowError``); everything else is total."""
    binding = design_scope.current(environ)
    if binding is not None:
        workspace = design_scope.bound_workspace(binding)
        solution = binding.variant or _tree_solution(workspace, binding.design)
        return Scope(binding.design, binding.variant, solution, workspace, True, binding.dir)
    if project is None:
        return Scope()
    try:
        from .channel import folder_workspace

        path = Path(project).resolve()
        if any(part == design_scope.STORE_DIR for part in path.parts):
            return Scope()  # a file inside a store folder is the Kit's own working file
        workspace_found = folder_workspace(path.parent)
        chosen = design_scope.read_current(workspace_found) if workspace_found is not None else None
    except (OSError, ValueError, RuntimeError):
        return Scope()
    if workspace_found is None or chosen is None:
        return Scope()
    design = chosen["requirement"]
    return Scope(design, None, chosen["solution"] or _tree_solution(workspace_found, design), workspace_found, False)


def _inside(path: str | os.PathLike, folder: Path) -> bool:
    resolved, parent = Path(path).resolve(), folder.resolve()
    return resolved == parent or parent in resolved.parents


def own_work(scope: Scope, *, project: str | os.PathLike | None = None,
             run_dir: str | os.PathLike | None = None) -> bool:
    """Whether a run (its Project ``project`` and ``run_dir``) or a study's Project (``project``) is the scope's own
    work (module docstring). Outside a host everything of the workspace's current requirement is."""
    if not scope.bound or scope.workspace is None:
        return True
    try:
        if project is not None and not _inside(project, scope.workspace):
            return False
        if run_dir is not None:
            if not _inside(run_dir, scope.workspace):
                return False
            if scope.dir is not None and not _inside(run_dir, scope.dir):
                return False
    except (OSError, ValueError, RuntimeError):
        return False
    return True


def _commit(project: Path, scope: Scope, **arguments: Any) -> dict[str, Any]:
    """``tree.commit`` of ``project`` into the scope's requirement and solution, automatically (never creating a
    requirement: an unbound commit names the requirement it resolved). A bound scope is the one of this process's
    own environment (``tree.commit`` reads the binding there)."""
    from .. import tree

    where: dict[str, Any] = {}
    if not scope.bound:
        where = {"workspace": scope.workspace, "requirement": scope.design}
    # a bound working copy commits to its own branch by default (and continues the node it started from), and a
    # process bound without one to what the tree offers it (a commit refuses the solution another conversation was
    # bound to); a run outside a host commits to the solution it was registered under, wherever the current one
    # moved meanwhile
    if scope.solution and not scope.bound:
        where["branch"] = scope.solution
    for attempt in range(1, AUTO_TRIES + 1):
        try:
            return tree.commit(project, auto=True, lock_wait_s=AUTO_LOCK_WAIT_S, **where, **arguments)
        except WorkflowError as exc:
            # another run of the same solution was recorded between this commit's read of the solution's newest
            # node and its turn: this one follows it (what a run records does not depend on its parent)
            if exc.code != "REF_CHANGED" or attempt == AUTO_TRIES:
                raise
    raise AssertionError("unreachable")


def _node(result: Mapping[str, Any]) -> dict[str, Any]:
    return {key: result.get(key) for key in NODE_KEYS}


#: How to record by hand what was not recorded automatically, when the paths are not known (``run_hint`` and
#: ``study_hint`` name the real ones).
RUN_HINT = "os-optics-kit node commit PROJECT.json --run RUN_DIR --no-mark"
STUDY_HINT = "os-optics-kit node commit PROJECT.json --artifact study.result=SUMMARY.json --no-mark"


def _argument(text: str) -> str:
    """``text`` as one shell word: quoted when it holds a space or a shell character."""
    plain = all(char.isalnum() or char in "-_./:=+@,\\" for char in text)
    return text if plain and text else '"' + text.replace('"', '\\"') + '"'


def _hint(scope: Scope | None, project: str | os.PathLike, evidence: list[str], *, placeholder: bool = False) -> str:
    """The ``node commit`` that records by hand what the automatic commit would have recorded: the same Project and
    evidence, on the same solution (outside a host the workspace, requirement and solution are named; a bound
    process commits to its own by default), and no milestone (``--no-mark``), as an automatic node is none.
    ``placeholder``: ``project`` is a word for the reader to replace (``PROJECT.json``), given as it is."""
    named = str(project) if placeholder else _argument(Path(project).resolve().as_posix())
    words = ["os-optics-kit", "node", "commit", named, *evidence]
    if scope is not None and not scope.bound and scope.workspace is not None and scope.design:
        words += ["--workspace", _argument(Path(scope.workspace).resolve().as_posix()), "--requirement", scope.design]
        if scope.solution:
            words += ["--branch", scope.solution]
    return " ".join([*words, "--no-mark"])


def run_hint(scope: Scope | None, project: str | os.PathLike, run_dir: str | os.PathLike) -> str:
    """How to record the run of ``project`` in ``run_dir`` by hand (``_hint``)."""
    return _hint(scope, project, ["--run", _argument(Path(run_dir).resolve().as_posix())])


def study_hint(scope: Scope | None, project: str | os.PathLike, result_file: str | os.PathLike, *,
               placeholder: bool = False) -> str:
    """How to record the study of ``project`` with its result summary ``result_file`` by hand (``_hint``)."""
    summary = Path(result_file).resolve().as_posix()
    return _hint(scope, project, ["--artifact", _argument(f"{STUDY_RESULT_ROLE}={summary}")],
                 placeholder=placeholder)


def warning_of(exc: BaseException, what: str, hint: str = RUN_HINT) -> dict[str, Any]:
    """The warning for a finished run or study (``what``) that was not recorded: what happened, and what to do
    (``hint``: the command that records it by hand, ``run_hint`` / ``study_hint``)."""
    code = getattr(exc, "code", None)
    reason = (str(exc) or type(exc).__name__).rstrip(". ")
    return {"code": NOT_RECORDED,
            "message": f"{what} finished, but it was not recorded in the design tree: {reason}. Its result is not "
                       f"affected; to record it, run '{hint}'",
            "reason": code if isinstance(code, str) else type(exc).__name__}


def unrecordable(project: str | os.PathLike, run_dir: str | os.PathLike) -> dict[str, str] | None:
    """Why the design tree can never record this run as a node (module docstring), None when it can (or when that
    cannot be told: the commit then says what is wrong). ``{"reason": "CONFIGURATIONS" | "RESOURCE_UNSUPPORTED",
    "message"}``."""
    try:
        manifest = json.loads((Path(run_dir) / "manifest.json").read_bytes())
        from os_optics.local.configurations import is_configurations_manifest

        if is_configurations_manifest(manifest):
            return {"reason": "CONFIGURATIONS", "message": "a run of a Project with configurations (one run directory "
                    "per configuration) is not recorded as a node; the design tree records ordinary runs"}
    except Exception:  # noqa: BLE001 - not known to be unrecordable: the commit decides
        pass
    try:
        from ..tree import nodes as nd

        loaded = nd.load_project_file(project)
        found = nd.resources(loaded.payload, loaded.path.parent)
        nd.refuse_other_references(loaded.payload, {f"{entry['pointer']}/file_name" for entry, _blob in found})
    except WorkflowError as exc:
        if exc.code == "RESOURCE_UNSUPPORTED":
            return {"reason": exc.code, "message": f"not recorded as a node: {str(exc).rstrip('. ')}"}
    except Exception:  # noqa: BLE001 - the commit decides
        pass
    return None


def run_node(project: str | os.PathLike, run_dir: str | os.PathLike, scope: Scope, *,
             label: str | None = None, original: str | os.PathLike | None = None,
             attempt: tuple[Path, str, int] | None = None) -> dict[str, Any]:
    """Commit a finished run to its solution (module docstring). ``project``: the Project file that ran (its
    pattern files beside it); ``run_dir``: the run, CURRENT for it; ``original``: the Project file the warning's
    hint names (default ``project``; the live run's private copy is gone by then); ``attempt``: ``(channel, case,
    n)``, the live attempt that published the run, which the node is linked to without a search of the channel
    (``tree.commit`` ``link_attempt``). Returns ``{"node": {"node_id", "label", "solution", "requirement",
    "created"}, "linked_attempt"}``; ``{"warning": {...}}`` when the commit was refused or failed; ``{"skipped":
    {...}}`` for a run the tree cannot record (``unrecordable``); ``{}`` when the run belongs to no requirement or is
    not the bound working copy's own (``own_work``: the Project and the run directory). Never raises."""
    if not scope.design or not own_work(scope, project=project, run_dir=run_dir):
        return {}
    skipped = unrecordable(project, run_dir)
    if skipped is not None:
        return {"skipped": skipped}
    try:
        result = _commit(Path(project), scope, run=Path(run_dir), kind="run", message=label,
                         **({"link_attempt": attempt} if attempt is not None else {}))
    except Exception as exc:  # noqa: BLE001 - recording a run never fails the run
        return {"warning": warning_of(exc, "the run", run_hint(scope, original or project, run_dir))}
    except KeyboardInterrupt:  # Ctrl-C after the run finished: the run and its exit code stand
        return {"warning": warning_of(WorkflowError("INTERRUPTED", "it was interrupted"), "the run",
                                      run_hint(scope, original or project, run_dir))}
    return {"node": _node(result), "linked_attempt": result.get("linked_attempt")}


def study_node(project: str | os.PathLike, result_file: str | os.PathLike, *, kind: str,
               message: str | None = None, shown_result: str | os.PathLike | None = None) -> dict[str, Any]:
    """Commit a finished study as one node of its Project's solution: ``project`` (the Project the study is about)
    with ``result_file`` (the study's result summary) as an artifact of role ``study.result``. ``kind``: the study
    (``sweep``, ``tolerance``, ...), for the message when none is given; ``shown_result``: the summary the warning's
    hint names (default ``result_file``). Returns as ``run_node``; never raises."""
    scope: Scope | None = None
    try:
        scope = resolve_scope(project)
        if not scope.design or not own_work(scope, project=project):
            return {}
        result = _commit(Path(project), scope, kind="study", message=message or f"{kind} study",
                         artifacts=[(STUDY_RESULT_ROLE, Path(result_file))])
    except Exception as exc:  # noqa: BLE001 - recording a study never fails the study
        hint = study_hint(scope, project, shown_result or result_file)
        return {"warning": warning_of(exc, f"the {kind} study", hint)}
    return {"node": _node(result)}


def node_line(node: Mapping[str, Any], stream: IO[str] | None) -> None:
    """Print ``{"node": {...}}`` as one line on ``stream``; a closed or missing stream prints nothing."""
    if stream is None:
        return
    try:
        _output.print_json({"node": dict(node)}, stream, separators=None)
    except (OSError, ValueError):
        pass
