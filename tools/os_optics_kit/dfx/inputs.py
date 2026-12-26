"""Reading the inputs of ``dfx check``: the Project (from a file, a saved run directory or an assembly plan revision),
its lens elements (``cad.lens_source.read_selection``), the run's freshness, the assembly plan facts (``dfa.load_plan``),
the requirements file and the lens spec. Nothing here writes; every input is only read.

``SOURCE`` kinds:

* ``PROJECT``: a Project JSON file;
* ``RUN``: a saved run directory (its ``project.json``); with ``--project P`` the checker checks P and records the
  run's freshness against P (without it, the run's own Project and the run's integrity);
* ``PLAN``: an assembly plan directory: the Project its head revision (or ``--plan-revision N``) binds; the DFA family
  then uses that plan revision.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from . import incidence

PROJECT, RUN, PLAN = "PROJECT", "RUN", "PLAN"
RUN_PROJECT_FILE = "project.json"
RAY_FILE = "ray_data.json"


@dataclass(frozen=True)
class Inputs:
    """Everything ``dfx check`` read: ``source`` ``{name, kind, sha256}``, the checked Project ``document``, the
    lens ``selection`` (``lens_source.Selection``), the run freshness record (``None`` unless the source is a run)
    and the run's recorded ``rays`` (``incidence.RunRays``),
    the plan facts (``dfa.PlanFacts`` or ``None``), the requirements document and the lens spec (``None`` when not
    given), with the names and hashes of the files they came from. ``notices``: entries of either file that were written
    for another lens (``cad.part_ids``)."""

    source: dict
    document: dict
    selection: Any
    run: dict | None = None
    rays: incidence.RunRays = field(default_factory=incidence.RunRays)
    plan: Any = None
    requirements: Any = None
    requirements_file: dict | None = None
    spec: Any = None
    spec_file: dict | None = None
    notices: tuple[str, ...] = ()

    def record(self) -> dict[str, Any]:
        """The report's ``inputs`` block (JSON-safe; file names, never absolute paths)."""

        selection = self.selection
        project = dict(selection.project)
        plan = None
        if self.plan is not None:
            plan = self.plan.as_dict() if hasattr(self.plan, "as_dict") else dict(self.plan)
        return {
            "source": dict(self.source),
            "project": {key: project.get(key) for key in ("name", "sha256", "configuration", "catalog_version")},
            "run": self.run,
            "plan": plan,
            "spec": self.spec_file,
            "requirements": self.requirements_file,
            "elements": {"selected": [part.element_id for part in selection.parts],
                         "problems": [{"element_id": p.element_id, "code": p.code, "message": p.message}
                                      for p in selection.problems]},
        }


def requested_lenses(values: Sequence[str] | None) -> list[str]:
    """``--lens`` values, repeatable or comma-separated, without duplicates (empty: every lens)."""

    out: list[str] = []
    for value in values or []:
        for item in str(value).split(","):
            item = item.strip()
            if item and item not in out:
                out.append(item)
    return out


def is_plan_dir(path: Path) -> bool:
    """Whether ``path`` looks like an assembly plan directory (its journal or head copy), without the Engine."""

    return path.is_dir() and ((path / "history.jsonl").is_file() or (path / "plan.json").is_file()) \
        and (path / "revisions").is_dir()


def source_kind(path: Path) -> str:
    """PROJECT, RUN or PLAN; ``SOURCE_UNREADABLE`` for anything else (``READ_DENIED`` for a path this process may not
    read)."""

    wc.refuse_unreadable(path)
    if path.is_file():
        return PROJECT
    if path.is_dir():
        if (path / RUN_PROJECT_FILE).is_file():
            return RUN
        if is_plan_dir(path):
            return PLAN
        raise wc.WorkflowError("SOURCE_UNREADABLE", f"{path.name} is a directory that is neither a saved run (no "
                               f"{RUN_PROJECT_FILE}) nor an assembly plan (no revisions/)", source=path.name)
    raise wc.WorkflowError("SOURCE_UNREADABLE", f"{path.name} does not exist", source=path.name)


def input_paths(args: Any) -> tuple[list[Path], list[Path]]:
    """``(files, directories)`` the command reads, from its arguments alone (no Engine): the output may replace none
    of the files and may not be, or lie inside, any of the directories."""

    files: list[Path] = []
    dirs: list[Path] = []
    candidates = [args.source, getattr(args, "project", None), getattr(args, "catalog", None),
                  getattr(args, "plan", None), getattr(args, "requirements", None), getattr(args, "spec", None),
                  getattr(args, "profile", None), *(getattr(args, "overlay", None) or []),
                  *(getattr(args, "packs", None) or [])]
    for item in candidates:
        if item is None:
            continue
        path = Path(item)
        if path.is_dir():
            dirs.append(path)
        elif path.exists():
            files.append(path)
    return files, dirs


def check_output_location(out: Path, dirs: Sequence[Path]) -> None:
    """Refuse (``OUTPUT_IS_INPUT``) an output directory that is an input directory or lies inside one."""

    resolved = Path(out).resolve()
    for directory in dirs:
        root = Path(directory).resolve()
        if resolved == root or root in resolved.parents:
            raise wc.WorkflowError("OUTPUT_IS_INPUT", f"--out {Path(out).as_posix()} is or lies inside the input "
                                   f"directory {root.name}; inputs are never modified: choose another --out",
                                   out=Path(out).as_posix(), input=root.name)


def _plan_source(plan_dir: Path, revision: int | None) -> tuple[Any, dict, str, str]:
    """The plan facts of a plan SOURCE (``dfa.load_plan``, which verifies the directory and writes nothing) and the
    Project its revision binds: ``(facts, document, file name, sha256 of the file's bytes)``."""

    from os_optics.assembly_plan.directory import PROJECTS_DIR

    from . import dfa

    facts = dfa.load_plan(plan_dir, revision)
    document = dict(facts.project_document)
    path = Path(plan_dir) / PROJECTS_DIR / f"{facts.project_hash}.json"
    try:
        sha256 = wc.sha256_file(path)
    except OSError as exc:
        raise wc.WorkflowError("PLAN_UNREADABLE", f"{plan_dir.name}: the bound Project {path.name} cannot be read: "
                               f"{exc.strerror or exc}", plan=plan_dir.name) from None
    return facts.compared_with(document), document, f"{Path(plan_dir).name}/{PROJECTS_DIR}/{path.name}", sha256


def _file_record(path: Path, loaded: Any) -> dict[str, Any]:
    name = getattr(loaded, "name", None) or path.name
    sha256 = getattr(loaded, "sha256", None) or wc.sha256_file(path)
    return {"name": name, "sha256": sha256}


def load(args: Any, *, families: Sequence[str] = ("DFM", "DFA", "DFT")) -> Inputs:
    """Read every input named by the ``dfx check`` arguments (module docstring). ``families``: the selected families
    (the requirements and the lens spec are read whatever they are, so a bad file is refused alike)."""

    from ..cad import lens_source, lens_spec, part_ids

    source = Path(args.source)
    kind = source_kind(source)
    project_arg = getattr(args, "project", None)
    plan_arg = getattr(args, "plan", None)
    revision = getattr(args, "plan_revision", None)
    if project_arg is not None and kind != RUN:
        raise wc.WorkflowError("BAD_ARGUMENT", "--project applies to a saved run directory SOURCE (the run's "
                               "freshness is recorded against it)", source=source.name)
    if plan_arg is not None and kind == PLAN:
        raise wc.WorkflowError("BAD_ARGUMENT", "SOURCE is already an assembly plan; --plan names a plan for a "
                               "Project or run SOURCE", source=source.name)
    if revision is not None and plan_arg is None and kind != PLAN:
        raise wc.WorkflowError("BAD_ARGUMENT", "--plan-revision needs an assembly plan (--plan, or a plan SOURCE)")
    if revision is not None and (isinstance(revision, bool) or int(revision) < 1):
        raise wc.WorkflowError("BAD_ARGUMENT", "--plan-revision is a revision number, 1 or more")
    lenses = requested_lenses(getattr(args, "lens", None))
    options: dict[str, Any] = {"configuration": getattr(args, "configuration", None),
                               "catalog": getattr(args, "catalog", None), "all_lenses": True}

    run: dict[str, Any] | None = None
    rays = incidence.RunRays()
    plan: Any = None
    source_record: dict[str, Any]
    if kind == PLAN:
        plan, document, project_name, project_sha = _plan_source(source, revision)
        selection = lens_source.read_selection(source, lenses, document=document, **options)
        project = dict(selection.project, name=project_name, sha256=project_sha)
        selection = _with_project(selection, project)
        source_record = {"name": source.name, "kind": PLAN, "sha256": project_sha}
    elif kind == RUN:
        checked = Path(project_arg) if project_arg is not None else source
        selection = lens_source.read_selection(checked, lenses, **options)
        if project_arg is not None:
            document = _read_project(Path(project_arg))
        else:
            document = _read_project(source / RUN_PROJECT_FILE)
        try:
            fresh = wc.freshness(document, source)
        except wc.WorkflowError:
            raise
        except Exception as exc:  # noqa: BLE001 - the Engine's run reader refuses a directory that is not a run
            raise wc.WorkflowError("RUN_UNREADABLE", f"{source.name} is not a readable saved run: {exc}",
                                   source=source.name) from None
        run = {"freshness": fresh.get("freshness"), "reasons": list(fresh.get("reasons") or []),
               "checked_against": "PROJECT" if project_arg is not None else "RUN_PROJECT"}
        if fresh.get("problems"):
            run["problems"] = list(fresh["problems"])
        rays = _run_rays(source, document, run, getattr(args, "configuration", None))
        run_sha = wc.sha256_file(source / RUN_PROJECT_FILE)
        source_record = {"name": source.name, "kind": RUN, "sha256": run_sha}
    else:
        selection = lens_source.read_selection(source, lenses, **options)
        document = _read_project(source)
        source_record = {"name": source.name, "kind": PROJECT, "sha256": selection.project.get("sha256")}
    if plan_arg is not None:
        from . import dfa

        plan = dfa.load_plan(Path(plan_arg), revision, project=document)

    notices: list[str] = []
    spec = spec_file = None
    if getattr(args, "spec", None) is not None:
        spec_path = Path(args.spec)
        spec = lens_spec.load_spec(spec_path)
        notices += part_ids.notices(spec, selection, selection.element_ids)
        lens_spec.check_part_keys(spec, selection.lens_ids)
        spec_file = _file_record(spec_path, spec)
    requirements = requirements_file = None
    if getattr(args, "requirements", None) is not None:
        from . import requirements as req

        req_path = Path(args.requirements)
        requirements = req.load_requirements(req_path)
        notices += part_ids.notices(requirements, selection, selection.element_ids)
        req.check_part_keys(requirements, selection.lens_ids)
        requirements_file = _file_record(req_path, requirements)
    return Inputs(source=source_record, document=document, selection=selection, run=run, rays=rays, plan=plan,
                  requirements=requirements, requirements_file=requirements_file, spec=spec, spec_file=spec_file,
                  notices=tuple(notices))


def _run_rays(run_dir: Path, document: dict, record: dict, configuration: str | None) -> incidence.RunRays:
    """The ray document of the saved run ``run_dir`` for the checked Project ``document`` (``record``: its freshness), or
    of the run's part for ``configuration``. Only a run that is CURRENT tells the angles of the Project's surfaces."""

    directory, name = run_dir, run_dir.name
    if configuration is not None:
        directory, name = run_dir / "configurations" / configuration, f"{run_dir.name}, configuration {configuration}"
        if not directory.is_dir():
            return incidence.RunRays(reason="CONFIGURATION_NOT_RUN", message=f"The saved run {run_dir.name} did not run "
                                     f"configuration {configuration}.")
        record = wc.freshness(wc.configured(document, configuration), directory)
    if record["freshness"] != "CURRENT":
        why = ", ".join(str(r) for r in record["reasons"]) or record["freshness"]
        return incidence.RunRays(reason="RUN_NOT_CURRENT", message=f"The saved run {name} is not current for the checked "
                                 f"Project ({why}): run the Project again.")
    try:
        found = wc.read_json(directory / RAY_FILE)
    except (OSError, ValueError):
        return incidence.RunRays(reason="NO_RAY_DATA", message=f"The saved run {name} holds no readable {RAY_FILE}.")
    if found.get("status") != "TRACED":
        return incidence.RunRays(reason="RUN_NOT_TRACED", message=f"The saved run {name} traced no rays: "
                                 f"{found.get('message') or found.get('status')}.")
    sources = tuple(str(c["instance_id"]) for c in document.get("components") or () if c.get("optical_role") == "source")
    return incidence.RunRays(found, sources=sources)


def _read_project(path: Path) -> dict:
    try:
        document = wc.read_json(path)
    except (OSError, ValueError) as exc:
        raise (wc.denied_read(exc) if isinstance(exc, OSError) else None) or \
            wc.WorkflowError("PROJECT_UNREADABLE", f"{path.name}: {exc}", source=path.name) from None
    if not isinstance(document, dict):
        raise wc.WorkflowError("PROJECT_UNREADABLE", f"{path.name} is not a JSON Project object", source=path.name)
    return document


def _with_project(selection: Any, project: dict) -> Any:
    from dataclasses import replace

    return replace(selection, project=project)
