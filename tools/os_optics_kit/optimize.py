"""Bounded local optimization of a Project from a JSON spec: the best feasible Project, its measured performance and the
history that reproduces the search.

Usage:
  os-optics-kit optimize SPEC.json --out DIR [--method trf|slsqp] [--max-evaluations N] [--workers N] [--overwrite]
                         [--commit-best [--branch SOLUTION] [-m MSG] [--workspace DIR]]

SPEC.json (schema ``os-optics-kit.optimize-spec`` v1; every field but ``project``, ``variables`` and an objective or
constraint is optional):

  description       what is optimized and why (text)
  project           the base Project: a path relative to SPEC.json, or the Project object itself
  configuration     the configuration to optimize, for a Project that declares configurations (flattened first)
  variables[]       {name, unit?, ops, bounds: [lo, hi], nominal?, scale?}: ops are edit-op templates of
                    ``os-optics-kit edit`` (including set_optical_model_value) with "$value" = the variable's value in
                    ``unit``; nominal omitted: read from the field the ops write in the base Project (0 for transform
                    ops); scale (default 1, in ``unit``): the variable's step unit for the solver
  objectives[]      {name, source, goal?, scale?, weight?}: drive a quantity toward ``goal`` (scaled, weighted)
  constraints[]     {name, source, minimum?, maximum?, scale?}: a quantity's limits; ``margin`` > 0 inside
                    sources: {"target": ID}, {"rays": {"target": ID}} (share of a spot target's pupil rays that
                    arrive), {"paraxial": {components, wavelength_nm, quantity}}, {"solids": {quantity, component?,
                    member?}}, {"mtf": {observation, frequency_cyc_per_mm, ...}} (constraints only)
  policy            optional route, term sources and DFX rules (diagnostic unless explicitly activated)
  aggregation       sum_squares (default) | sum_abs | max_abs: how objective errors combine
  value_use         exact (default) | reported;  imaging: the imaging request of MTF constraints
  invalid_residual  residual of an invalid candidate (default 1000);  ray_loss: infeasible (default) | report
  active_margin     a constraint is active when |margin| <= this (default 1e-3, in constraint scales)
  solver            {method: trf | slsqp, max_evaluations (default 200), max_iterations?, tolerances: {ftol, xtol,
                    gtol}, diff_step (default 1e-3 variable scales), difference: central | forward,
                    x_scale: variables | jac, workers (default 1; --workers overrides it), lagged?: {sources:
                    [kind, ...], refresh_every (required, >= 1)}}
  robust            optional {metric, weight, tolerance: {cohort: development, parameters, samples, seed, ...},
                    shortlist?, audit?}: add a fixed-sample development loss to the solver and directly recheck the
                    start, shortlist and discarded candidates before selection. No holdout enters this command.
  verify            {ops?, imaging?, tolerances?: {relative, absolute}}: re-evaluate the best candidate in a fresh
                    session (reproduction within the tolerances, default 1e-9 relative and 1e-12 absolute), then with
                    ``ops`` (e.g. set_compute_budget with denser pupil sampling) and ``imaging`` overrides applied
  geometry          optional {profile?, overlays?, process?}: a DFX profile (bundled name, file or inline) whose limits
                    on wall thickness and air gaps are reported in ``best.geometry``; they never change the search

The best candidate's thinnest glass and closest air gaps are always measured (``best.geometry``,
``os_optics_kit.dfx.clearance``; with ``robust`` also every directly reviewed candidate's), once per promoted candidate
and never at a search step. The findings do not change the selection, the status or the exit code.

The whole spec is checked before any evaluation: an unknown key, a source the adapter does not read, MTF as an
objective, trf with an aggregation other than sum_squares, a nominal outside its bounds or ambiguous
(NOMINAL_AMBIGUOUS), an op that cannot be applied at the nominals, an observation, component or member the Project of
the start does not have, an imaging request the Engine does not accept or trf tolerances that are all below machine
epsilon is refused (SPEC_INVALID with ``path``; exit 4). Each candidate is evaluated by
``os_optics_kit.study.evaluation_adapter`` on one Engine session; the solvers are ``os_optics_kit.study.solvers``
(trf: SciPy least_squares on the residual vector; slsqp: SciPy SLSQP with every constraint margin >= 0).

Workers: with --workers N > 1 the finite-difference probes of each Jacobian are evaluated on min(N, 2 x variables)
spawned worker processes (``os_optics_kit.study.probe_pool``; one numerical-library thread each), each building the
problem and its Engine session once from DIR/spec.json; the start and the steps stay in this process. The history
and result are the same for every N except the ``seconds`` of each evaluation and the timing counts. N above the
logical CPUs is refused (BUDGET_INVALID). ``workers`` is how the search runs, not what it computes: it is not written
to spec.json or ``settings``; ``counts`` records ``workers``, ``parallel_seconds`` (wall time of the probe batches) and
``pool`` (null with one worker; else its size, start-up, per-worker start-up, build and first-evaluation seconds,
batches, fallbacks and respawns).

Lagged rows (opt-in, solver.lagged): at a Jacobian, the sources of the listed kinds (target, mtf, paraxial, solids,
rays) are not computed at the probes; their rows are reused from the last full Jacobian, which is the first one and
then every refresh_every-th (``os_optics_kit.study.solvers``). The start, the steps and the solver's last point are
evaluated in full; best, closest, feasible_count and infeasible_reasons come from full evaluations only; a convergence
on a lagged Jacobian is confirmed on a full one before it is CONVERGED. A lagged history line has ``lagged: [kinds]``
(its skipped values, margins and residuals null); result.json adds ``counts.lagged`` and
``termination.last_jacobian_lagged``. Refused (SPEC_INVALID, path solver.lagged...): a kind nothing reads, under slsqp
a kind an objective reads, under trf every residual row lagged, a missing refresh_every.

DIR (new or empty, else OUTPUT_EXISTS unless --overwrite):
  spec.json          the spec as run: defaults filled in, nominals resolved, the base Project inlined (it runs again
                     with this command)
  history.jsonl      one line per physical evaluation (finite-difference probes included), written as it runs
  result.json        schema os-optics-kit.optimize v1: status, termination, counts, variables (nominal and where it
                     was read), best, start, closest (without a
                     feasible candidate: the valid one nearest to feasible), feasible_count, infeasible_reasons,
                     verification, identity
  best-project.json  the best feasible Project (only when one exists)
  best-run/          with --commit-best: ``os-optics project run`` of best-project.json, the commit's evidence

--commit-best records best-project.json in the design tree (``os-optics-kit node commit``) as a node of SOLUTION
(default: the bound or current solution, else the solution HEAD names) with the metrics of best-run/ and result.json archived as the ``optimize-result`` artifact.
stdout then carries ``commit``: the commit's node_id, branch, created and seq, or ``{"error": {code, message}}`` when
the run or the commit is refused (the optimization's own status and exit are unchanged; a COMMIT_BEST_FAILED warning
line goes to stderr); with no feasible best, ``{"skipped": "NO_FEASIBLE"}``. An invalid --branch is refused before
the search.

Status / exit: CONVERGED 0 (the solver converged; best feasible Project written), NO_FEASIBLE 1 (no feasible
candidate; no best-project.json, every candidate's margins in history.jsonl), STOPPED 2 (budget, iteration cap or a
solver stop with a feasible best), INTERRUPTED 130 (Ctrl-C; files written so far kept), errors 4 (JSON on stderr:
BAD_ARGUMENT, SPEC_INVALID, NOMINAL_AMBIGUOUS, CONFIGURATION_REQUIRED, CONFIGURATION_UNKNOWN, PROJECT_REJECTED,
OUTPUT_EXISTS, ...).
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any, Callable

from . import _output, pattern_files, workflow_common as wc
from .study import solvers
from .study.solvers import Settings, SettingsError, solve

PROG = "os-optics-kit optimize"
SPEC_SCHEMA = "os-optics-kit.optimize-spec"
RESULT_SCHEMA = "os-optics-kit.optimize"
SCHEMA_VERSION = 1
SPEC_KEYS = ("schema", "schema_version", "description", "project", "configuration", "variables", "objectives",
             "constraints", "aggregation", "value_use", "imaging", "invalid_residual", "ray_loss", "active_margin",
             "solver", "verify", "policy", "robust", "geometry")
VARIABLE_KEYS = ("name", "unit", "ops", "bounds", "nominal", "scale")
OBJECTIVE_KEYS = ("name", "source", "goal", "scale", "weight")
CONSTRAINT_KEYS = ("name", "source", "minimum", "maximum", "scale")
SOLVER_KEYS = ("method", "max_evaluations", "max_iterations", "tolerances", "diff_step", "difference", "x_scale",
               "workers", "lagged")
LAGGED_KEYS = ("sources", "refresh_every")
TOLERANCE_KEYS = ("ftol", "xtol", "gtol")
GEOMETRY_KEYS = ("profile", "overlays", "process")
VERIFY_KEYS = ("ops", "imaging", "tolerances")
DEFAULT_ACTIVE_MARGIN = 1e-3
DEFAULT_REPRODUCTION = {"relative": 1e-9, "absolute": 1e-12}
FILES = ("spec.json", "history.jsonl", "result.json", "best-project.json", "best-run")
STATUSES = ("CONVERGED", "STOPPED", "NO_FEASIBLE", "INTERRUPTED")
EXIT_CODES = {**wc.WORKFLOW_EXIT_CODES, "CONVERGED": 0, "STOPPED": 2, "NO_FEASIBLE": 1,
              "INTERRUPTED": wc.INTERRUPTED_EXIT}


def _invalid(message: str, path: str, **details: Any) -> wc.WorkflowError:
    return wc.WorkflowError("SPEC_INVALID", f"{path}: {message}", path=path, **details)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _object(value: Any, path: str, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _invalid("must be an object", path)
    unknown = sorted(set(value) - set(keys))
    if unknown:
        raise _invalid(f"unknown key(s) {', '.join(unknown)}; known: {', '.join(keys)}", path, unknown=unknown)
    return value


def _numbers(item: dict[str, Any], path: str, names: tuple[str, ...]) -> None:
    for name in names:
        if item.get(name) is not None and not _number(item[name]):
            raise _invalid("must be a finite number", f"{path}.{name}")


# --------------------------------------------------------------------------------------------- spec

def _base_identity(document: dict[str, Any], pattern_dir: Path | None = None) -> dict[str, Any]:
    """The Engine's check of the base Project: ``project_hash``, ``engine_input_hash``, ``catalog_version``; refuses a
    Project the Engine does not accept (PROJECT_REJECTED). ``pattern_dir``: the folder of its modulator pattern
    files."""
    checked = wc.check(document, pattern_dir)
    if not checked.get("ok"):
        raise wc.WorkflowError("PROJECT_REJECTED", "os-optics refused the base Project; nothing was evaluated",
                               problems=(checked.get("error") or {}).get("problems", []))
    return {key: checked.get(key) for key in ("project_hash", "engine_input_hash", "catalog_version")}


def _project(spec: dict[str, Any], spec_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """The base Project document and where it came from."""
    given = spec.get("project")
    if isinstance(given, dict):
        return copy.deepcopy(given), {"source": "inline", "file": None}
    if not isinstance(given, str) or not given:
        raise _invalid("give the base Project: a path relative to the spec file, or the Project object", "project")
    path = Path(os.path.normpath(spec_dir / given))
    try:
        document = wc.read_json(path)
    except (OSError, ValueError) as exc:
        raise _invalid(f"cannot read {path.as_posix()}: {exc}", "project") from None
    if not isinstance(document, dict):
        raise _invalid(f"{path.as_posix()} is not a Project object", "project")
    return document, {"source": "file", "file": path.as_posix(), "sha256": wc.sha256_file(path)}


def _variable(item: Any, index: int, base: dict[str, Any] | None) -> dict[str, Any]:
    from .study.parameters import common_parameter, quantity

    path = f"variables[{index}]"
    _object(item, path, VARIABLE_KEYS)
    try:  # the parameter rules of sensitivity and tolerance: name, unit, ops with "$value", nominal from the base
        resolved = common_parameter(item, index, base=base)
    except wc.WorkflowError as exc:
        raise wc.WorkflowError(exc.code, str(exc).replace(f"parameters[{index}]", path), **{**exc.details,
                                                                                            "path": path}) from None
    bounds = item.get("bounds")
    if not isinstance(bounds, list) or len(bounds) != 2:
        raise _invalid("must be [low, high]", f"{path}.bounds")
    low, high = (quantity(b, resolved["unit"], f"{path}.bounds") for b in bounds)
    if not low < high:
        raise _invalid("low must be below high", f"{path}.bounds")
    scale = item.get("scale", 1.0)
    if not (_number(scale) and scale > 0):
        raise _invalid("must be a positive finite number", f"{path}.scale")
    if not low <= resolved["nominal"] <= high:
        raise _invalid(f"the nominal {resolved['nominal']:.12g} ({resolved['nominal_source']}) lies outside the bounds "
                       f"[{low:g}, {high:g}]", f"{path}.nominal", nominal=resolved["nominal"],
                       nominal_source=resolved["nominal_source"])
    return {**resolved, "bounds": [low, high], "scale": float(scale)}


def _items(spec: dict[str, Any], key: str, keys: tuple[str, ...], numbers: tuple[str, ...]) -> list[dict[str, Any]]:
    items = spec.get(key) or []
    if not isinstance(items, list):
        raise _invalid("must be a list", key)
    for index, item in enumerate(items):
        _object(item, f"{key}[{index}]", keys)
        if not isinstance(item.get("name"), str) or not item["name"]:
            raise _invalid("needs a name", f"{key}[{index}]")
        if "source" not in item:
            raise _invalid("needs a source", f"{key}[{index}]")
        _numbers(item, f"{key}[{index}]", numbers)
    return items


def _lagged(value: Any) -> solvers.Lagged:
    """``solver.lagged`` checked: ``sources`` (distinct source kinds) and ``refresh_every`` (required, >= 1)."""
    from .study.evaluation_adapter import SOURCE_KINDS

    item = _object(value, "solver.lagged", LAGGED_KEYS)
    sources = item.get("sources")
    if not isinstance(sources, list) or not sources or not all(isinstance(kind, str) for kind in sources):
        raise _invalid(f"must be a non-empty list of source kinds ({', '.join(SOURCE_KINDS)})", "solver.lagged.sources")
    unknown = [kind for kind in sources if kind not in SOURCE_KINDS]
    if unknown:
        raise _invalid(f"unknown source kind(s) {', '.join(unknown)}; known: {', '.join(SOURCE_KINDS)}",
                       "solver.lagged.sources", unknown=unknown)
    if len(set(sources)) != len(sources):
        raise _invalid("lists a source kind twice", "solver.lagged.sources")
    if "refresh_every" not in item:
        raise _invalid("is required: the number of Jacobians from one full Jacobian to the next (1: every Jacobian "
                       "full)", "solver.lagged.refresh_every")
    every = item["refresh_every"]
    if isinstance(every, bool) or not isinstance(every, int) or every < 1:
        raise _invalid("must be an integer >= 1", "solver.lagged.refresh_every")
    return solvers.Lagged(tuple(sources), every)


def _settings(spec: dict[str, Any], method: str | None, max_evaluations: int | None,
              workers: int | None = None) -> Settings:
    solver = _object(spec.get("solver") or {}, "solver", SOLVER_KEYS)
    tolerances = _object(solver.get("tolerances") or {}, "solver.tolerances", TOLERANCE_KEYS)
    values = {k: solver[k] for k in ("method", "max_evaluations", "max_iterations", "diff_step", "difference",
                                      "x_scale", "workers") if solver.get(k) is not None}
    if solver.get("lagged") is not None:
        values["lagged"] = _lagged(solver["lagged"])
    values.update({k: tolerances[k] for k in TOLERANCE_KEYS if tolerances.get(k) is not None})
    if method is not None:
        values["method"] = method
    if max_evaluations is not None:
        values["max_evaluations"] = max_evaluations
    if workers is not None:
        values["workers"] = workers
    try:
        return Settings(**values)
    except SettingsError as exc:
        raise _invalid(str(exc), f"solver.{exc.path}" if exc.path else "solver") from None


def _start_project(base: dict[str, Any], variables: list[dict[str, Any]], edit: Callable[..., Any]) -> dict[str, Any]:
    """The Project of the start: every variable's ops applied at its nominal, in order."""
    from .sweep_parameters import substitute

    document = base
    for index, variable in enumerate(variables):
        try:
            document = edit(document, substitute(copy.deepcopy(variable["ops"]), variable["nominal"], variable["unit"]))
        except Exception as exc:  # noqa: BLE001 - an op the edit refuses fails for every candidate
            raise _invalid(f"the ops cannot be applied at the nominal {variable['nominal']:.12g}: {exc}",
                           f"variables[{index}].ops", variable=variable["name"],
                           error=getattr(exc, "as_dict", lambda: None)()) from None
    return document


def _member_ids(document: dict[str, Any], component: dict[str, Any]) -> list[str] | None:
    """The member ids of a component's declared COMPOUND model as the solid check names them (one per array cell), empty
    for another declared model; ``None`` when the Project does not state the model (a catalog unit)."""
    from os_optics.project_document import parse_project_document

    try:
        models = parse_project_document(copy.deepcopy(document)).optical_models or ()
    except ValueError:  # an invalid Project: the Engine's check of the base Project states its problems
        return None
    model = next((m.model for m in models if m.model_id == component.get("optical_model_id")), None)
    if model is None:
        return None
    return [cell for member in getattr(model, "members", None) or () for cell in member.cell_ids()]


def _check_references(document: dict[str, Any], items: dict[str, list[dict[str, Any]]], active: set[str]) -> None:
    """Refuse an active objective or constraint whose source names an observation, component or member that ``document``
    (the start's Project) does not have."""
    components = {c.get("instance_id"): c for c in document.get("components") or [] if isinstance(c, dict)}
    observations = [o.get("observation_id") for o in document.get("observations") or [] if isinstance(o, dict)]

    def known(value: Any, ids: Any, what: str, path: str) -> None:
        if value not in ids:
            raise _invalid(f"the Project has no {what} {value!r}", path, known=sorted(str(i) for i in ids)[:50])

    for group, terms in items.items():
        for index, term in enumerate(terms):
            if term["name"] not in active:
                continue
            kind, spec = next(iter(term["source"].items()))
            path = f"{group}[{index}].source.{kind}"
            if kind == "mtf":
                known(spec["observation"], observations, "observation", f"{path}.observation")
            elif kind == "paraxial":
                for at, component in enumerate(spec["components"]):
                    known(component, components, "component", f"{path}.components[{at}]")
                if "source_id" in spec:
                    known(spec["source_id"], components, "source", f"{path}.source_id")
            elif kind == "solids":
                if "component" in spec:
                    known(spec["component"], components, "component", f"{path}.component")
                if "member" in spec:
                    chosen = [components[spec["component"]]] if "component" in spec else list(components.values())
                    members = [_member_ids(document, component) for component in chosen]
                    if None not in members:
                        known(spec["member"], {m for ids in members for m in ids or ()}, "member", f"{path}.member")


def _check_imaging(problem: Any, imaging: dict[str, Any], path: str) -> None:
    """Refuse an ``imaging`` object the Engine's request does not accept, as each MTF constraint asks for it."""
    from dataclasses import replace

    observations = problem.mtf_observations()
    if not imaging and not observations:
        return
    try:
        from os_optics.contracts.imaging import ImagingRequestV1
    except ImportError:  # no Engine: only its own request model can judge the object
        return

    asked = replace(problem, imaging=imaging)
    for observation in observations or [None]:
        try:
            request = asked.imaging_request(observation)
            lines = [spec.get("wavelength_nm") for spec in asked.mtf_specs(observation)]
            if "wavelengths_nm" not in request and lines and None not in lines:
                request["wavelengths_nm"] = sorted(set(lines))  # the search asks for the run's lines nearest to them
            ImagingRequestV1.model_validate(request)
        except (TypeError, ValueError) as exc:
            errors = getattr(exc, "errors", None)
            problems = [f"{'.'.join(str(p) for p in e['loc']) or 'request'}: {e['msg']}" for e in errors()] if errors \
                else [str(exc)]
            raise _invalid(f"the Engine does not accept the imaging request: {'; '.join(problems)}", path) from None


def _verify(spec: dict[str, Any], base: dict[str, Any], edit: Callable[..., Any]) -> dict[str, Any]:
    verify = _object(spec.get("verify") or {}, "verify", VERIFY_KEYS)
    ops = verify.get("ops") or []
    if not isinstance(ops, list):
        raise _invalid("must be a list of edit ops", "verify.ops")
    if ops:
        try:
            edit(base, copy.deepcopy(ops))
        except Exception as exc:  # noqa: BLE001 - an op the edit refuses on the base Project
            raise _invalid(f"the ops cannot be applied: {exc}", "verify.ops",
                           error=getattr(exc, "as_dict", lambda: None)()) from None
    imaging = verify.get("imaging") or {}
    if not isinstance(imaging, dict):
        raise _invalid("must be an imaging request object", "verify.imaging")
    tolerances = _object(verify.get("tolerances") or {}, "verify.tolerances", ("relative", "absolute"))
    for key in ("relative", "absolute"):
        if key in tolerances and not (_number(tolerances[key]) and tolerances[key] >= 0):
            raise _invalid("must be a finite number >= 0", f"verify.tolerances.{key}")
    return {"ops": ops, "imaging": imaging, "tolerances": {**DEFAULT_REPRODUCTION, **tolerances}}


def _geometry_limits(value: Any, spec_dir: Path, inputs: list[Path]) -> tuple[dict[str, Any], Any]:
    """The ``geometry`` block as run (its profile inlined) and the effective profile."""
    from .constraint_policy import freeze_profile
    from .dfx import clearance, evaluate

    block = copy.deepcopy(_object(value, "geometry", GEOMETRY_KEYS))
    profile = freeze_profile(block, spec_dir, inputs, path="geometry")
    if not clearance.rules(profile):
        raise _invalid(f"the profile {profile.profile_id} has no enabled rule on {', '.join(clearance.METRICS)}",
                       "geometry.profile")
    process = block.get("process")
    if process is not None and not isinstance(process, str):
        raise _invalid("give a process id", "geometry.process")
    evaluate.check_selection(profile, evaluate.Selection(process=process))
    return block, profile


def _geometry(loaded: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    """The walls and air gaps of a promoted candidate. A check that cannot be made is reported, never raised."""
    try:
        from .dfx import clearance

        block = loaded["spec"].get("geometry") or {}
        return clearance.check(project, profile=loaded.get("geometry_profile"), process=block.get("process"))
    except Exception as exc:
        from .result_summary import located

        return {"status": "UNRESOLVED", "error": located({"code": getattr(exc, "code", type(exc).__name__),
                                                          "message": str(exc)}, exc)}


def load_spec(spec: Any, *, spec_dir: str | Path | None = None, method: str | None = None,
              max_evaluations: int | None = None, edit: Callable[..., Any] | None = None,
              workers: int | None = None) -> dict[str, Any]:
    """The validated spec, resolved: ``{"spec": <spec as run>, "problem": Problem, "settings": Settings, "verify",
    "base": <base Project>, "project": <its origin>, "pattern_dir": <the folder of its modulator pattern files>,
    "spec_sha256"}``. ``spec``: a path or the parsed object
    (relative paths then resolve against ``spec_dir``, default the working directory). Raises ``WorkflowError``
    before any evaluation (module docstring)."""
    from .study import evaluation_adapter as ea

    if isinstance(spec, (str, Path)):
        path = Path(spec)
        try:
            raw = path.read_bytes()
            document = json.loads(raw)
        except (OSError, ValueError) as exc:
            raise (wc.denied_read(exc) if isinstance(exc, OSError) else None) or \
                wc.WorkflowError("SPEC_INVALID", f"cannot read {path.as_posix()}: {exc}", path="") from None
        spec_dir, digest = path.parent, wc.sha256_bytes(raw)
    else:
        document, digest = copy.deepcopy(spec), None
        spec_dir = Path(spec_dir or ".")
    document = _object(document, "spec", SPEC_KEYS)
    if document.get("schema", SPEC_SCHEMA) != SPEC_SCHEMA or document.get("schema_version", 1) != SCHEMA_VERSION:
        raise _invalid(f"this command reads {SPEC_SCHEMA} v{SCHEMA_VERSION}", "schema")
    if "description" in document and not isinstance(document["description"], str):
        raise _invalid("must be text", "description")
    base, origin = _project(document, Path(spec_dir))
    pattern_dir = Path(origin["file"]).parent if origin["file"] else Path(spec_dir)
    base = wc.configured(base, document.get("configuration"), option='"configuration" in the spec',
                         path="configuration")
    variables = document.get("variables")
    if not isinstance(variables, list) or not variables:
        raise _invalid("give at least one variable", "variables")
    resolved = [_variable(item, index, base if edit is None else None) for index, item in enumerate(variables)]
    objectives = _items(document, "objectives", OBJECTIVE_KEYS, ("goal", "scale", "weight"))
    constraints = _items(document, "constraints", CONSTRAINT_KEYS, ("minimum", "maximum", "scale"))
    for key in ("invalid_residual", "active_margin"):
        if key in document and not (_number(document[key]) and document[key] > 0):
            raise _invalid("must be a positive finite number", key)
    imaging = document.get("imaging") or {}
    if not isinstance(imaging, dict):
        raise _invalid("must be an imaging request object", "imaging")
    settings = _settings(document, method, max_evaluations, workers)
    policy = None
    policy_inputs: list[Path] = []
    active_objectives, active_constraints = objectives, constraints
    if "policy" in document:
        from .constraint_policy import load_policy

        policy = load_policy(document["policy"], spec_dir=spec_dir, inputs=policy_inputs)
        active_objectives, active_constraints = policy.optimize_terms(objectives, constraints)
    try:
        problem = ea.Problem(
            project=base, policy=policy,
            variables=[ea.Variable(v["name"], v["ops"], tuple(v["bounds"]), nominal=v["nominal"], scale=v["scale"],
                                   unit=v["unit"]) for v in resolved],
            objectives=[ea.Objective(o["name"], o["source"], **{k: o[k] for k in ("goal", "scale", "weight") if k in o})
                        for o in active_objectives],
            constraints=[ea.Constraint(c["name"], c["source"], **{k: c[k] for k in ("minimum", "maximum", "scale")
                                                                   if k in c}) for c in active_constraints],
            aggregation=document.get("aggregation", "sum_squares"), imaging=imaging,
            invalid_residual=document.get("invalid_residual", ea.DEFAULT_INVALID_RESIDUAL),
            value_use=wc.value_use_setting(document.get("value_use")), ray_loss=document.get("ray_loss", "infeasible"))
    except ea.ProblemError as exc:
        raise wc.WorkflowError("SPEC_INVALID", str(exc), path="problem") from None
    if settings.method == "trf" and problem.aggregation != "sum_squares":
        raise _invalid("trf solves the residuals' sum of squares (dls_compatible): use aggregation sum_squares, or "
                       "method slsqp", "solver.method", method="trf", aggregation=problem.aggregation)
    verify = _verify(document, base, edit or _apply_ops)
    run_spec = {"schema": SPEC_SCHEMA, "schema_version": SCHEMA_VERSION, "description": document.get("description", ""),
                "project": base, "configuration": None,  # the Project inlined is the configured one
                "variables": [{"name": v["name"], "unit": v["unit"], "ops": v["ops"], "bounds": v["bounds"],
                               "nominal": v["nominal"], "scale": v["scale"]} for v in resolved],
                "objectives": objectives, "constraints": constraints, "aggregation": problem.aggregation,
                "value_use": problem.value_use, "imaging": imaging, "invalid_residual": problem.invalid_residual,
                "ray_loss": problem.ray_loss, "active_margin": document.get("active_margin", DEFAULT_ACTIVE_MARGIN),
                "solver": settings.as_dict(), "verify": verify}
    if policy is not None:
        run_spec["policy"] = policy.as_dict()
    geometry_profile = None
    if "geometry" in document:
        run_spec["geometry"], geometry_profile = _geometry_limits(document["geometry"], Path(spec_dir), policy_inputs)
    run_spec["solver"]["tolerances"] = {k: run_spec["solver"].pop(k) for k in TOLERANCE_KEYS}
    variables_used = [{"name": v["name"], "unit": v["unit"], "bounds": v["bounds"], "scale": v["scale"],
                       "nominal": v["nominal"], "nominal_source": v["nominal_source"]} for v in resolved]
    if "robust" in document:
        from dataclasses import replace
        from .study import robust

        compiled = robust.compile_spec(document["robust"], problem, verify, pattern_dir)
        if compiled is not None:
            problem = replace(problem, robust=compiled)
            derived = ("table", "sample_sha256", "basis_sha256", "conditions_sha256")
            run_spec["robust"] = {k: v for k, v in compiled.items() if k not in derived}
    refusal = solvers.lag_refusal(problem, settings)
    if refusal is not None:
        raise _invalid(refusal, "solver.lagged.sources", method=settings.method)
    _check_references(_start_project(base, resolved, edit or _apply_ops),
                      {"objectives": objectives, "constraints": constraints}, {t.name for t in problem.sourced()})
    _check_imaging(problem, imaging, "imaging")
    _check_imaging(problem, {**imaging, **verify["imaging"]}, "verify.imaging")
    return {"spec": run_spec, "problem": problem, "settings": settings, "verify": verify, "base": base,
            "project": {**origin, "configuration": document.get("configuration")}, "pattern_dir": pattern_dir,
            "spec_sha256": digest,
            "active_margin": run_spec["active_margin"], "variables": variables_used,
            "geometry_profile": geometry_profile, **({"policy_inputs": policy_inputs} if policy_inputs else {})}


def _apply_ops(document: dict[str, Any], ops: list[dict[str, Any]]) -> dict[str, Any]:
    from .edit_project import apply_edits

    return apply_edits(document, ops, validate=False)["project"]


# --------------------------------------------------------------------------------------------- result

def _conditions(entry: dict[str, Any], targets: dict[Any, dict[str, Any]]) -> dict[str, Any]:
    """Where an objective's or constraint's number was measured: target, plane, source, wavelength, quantity."""
    source = entry.get("source") or {}
    out: dict[str, Any] = {"source_kind": next(iter(source), None)}
    target = source.get("target") or (source.get("rays") or {}).get("target")
    if target is not None:
        declared = targets.get(target) or {}
        out.update(target=target, metric=declared.get("metric"),
                   observation_id=declared.get("observation_id"), source_id=declared.get("source_id"),
                   wavelength_nm=declared.get("wavelength_nm"))
    for key in ("quantity_id", "source_id", "field_id", "wavelength_nm", "binding", "pupil_rays_launched",
                "pupil_rays_arrived"):
        if entry.get(key) is not None:
            out[key] = entry[key]
    if "paraxial" in source:
        out.update(components=source["paraxial"]["components"], wavelength_nm=source["paraxial"]["wavelength_nm"])
    return out


def candidate_summary(record: solvers.EvaluationRecord, problem: Any, active_margin: float) -> dict[str, Any]:
    """The facts of one evaluated candidate for ``result.json``: values, margins, active constraints, the worst
    residual with its conditions, ray loss, the reason of an invalid candidate and the identity of its numbers."""
    result = record.result
    targets = {t.get("target_id"): t for t in problem.project.get("targets") or [] if isinstance(t, dict)}
    entries = [*result.objectives, *result.constraints]
    if result.robust:
        entries.insert(len(result.objectives), {"source": {"robust": result.robust["metric"]},
                                                "value": result.robust.get("value")})
    worst = None
    if result.valid and result.residuals:
        at = max(range(len(result.residuals)), key=lambda i: (abs(result.residuals[i]), -i))
        worst = {"name": result.residual_names[at], "residual": result.residuals[at],
                 "value": entries[at].get("value") if at < len(entries) else None,
                 "conditions": _conditions(entries[at], targets) if at < len(entries) else None}
    identity = result.identity or {}
    return {
        **({"robust": result.robust} if result.robust else {}),
        "index": record.index, "role": record.role, "candidate": record.x, "valid": result.valid,
        "feasible": result.feasible, "objective": result.objective, "residual_objective": result.residual_objective,
        "objectives": [{"name": o["name"], "value": o["value"], "goal": o["goal"], "scaled_error": o["scaled_error"],
                        "value_kind": o.get("value_kind"), "conditions": _conditions(o, targets)}
                       for o in result.objectives],
        "constraints": [{"name": c["name"], "value": c["value"], "minimum": c["minimum"], "maximum": c["maximum"],
                         "margin": c["margin"], "satisfied": c["satisfied"],
                         "active": abs(c["margin"]) <= active_margin, "value_kind": c.get("value_kind"),
                         "conditions": _conditions(c, targets)} for c in result.constraints],
        "active_constraints": [c["name"] for c in result.constraints if abs(c["margin"]) <= active_margin],
        "worst_residual": worst, "infeasible": list(result.infeasible), "ray_loss": result.ray_loss,
        "reason": result.reason,
        **({"policy": result.policy} if result.policy is not None else {}),
        "identity": {k: identity.get(k) for k in ("project_hash", "engine_input_hash", "result_hash")}}


def history_line(record: solvers.EvaluationRecord) -> dict[str, Any]:
    """One ``history.jsonl`` line: a physical evaluation (cached repeats are not lines); a lagged probe's line adds
    ``lagged`` (the source kinds it did not compute; their values, margins and residuals are null)."""
    result = record.result
    reason = result.reason or {}
    return {**({"robust": result.robust} if result.robust else {}),
            "index": record.index, "role": record.role, "candidate": record.x, "valid": result.valid,
            "feasible": result.feasible, "objective": result.objective,
            "residual_objective": result.residual_objective,
            "objectives": {o["name"]: o["value"] for o in result.objectives},
            "constraints": {c["name"]: {"value": c["value"], "margin": c["margin"], "satisfied": c["satisfied"]}
                            for c in result.constraints},
            "residuals": dict(zip(result.residual_names, result.residuals)),
            "infeasible": list(result.infeasible),
            "rays_lost": sum(e["pupil_rays_lost"] for e in result.ray_loss),
            "reason": reason.get("code"), "reason_message": reason.get("message"),
            "seconds": round(record.seconds, 6), "cache_hit": False,
            "engine_input_hash": (result.identity or {}).get("engine_input_hash"),
            "result_hash": (result.identity or {}).get("result_hash"),
            **({"policy": result.policy} if result.policy is not None else {}),
            **({"lagged": list(record.lagged)} if record.lagged else {})}


def infeasible_reasons(records: list[solvers.EvaluationRecord]) -> dict[str, int]:
    """Counts of why evaluated candidates are not feasible: an invalid candidate's reason code, a valid one's
    ``infeasible`` codes, ``FEASIBILITY_UNDETERMINED`` when a constraint is not established."""
    counts: dict[str, int] = {}
    for record in records:
        result = record.result
        if not result.valid:
            codes = [(result.reason or {}).get("code") or "INVALID"]
        elif result.feasible is True:
            continue
        else:
            codes = list(result.infeasible) or ["FEASIBILITY_UNDETERMINED"]
        for code in codes:
            counts[code] = counts.get(code, 0) + 1
    return dict(sorted(counts.items()))


def _readings(result: Any) -> dict[str, float | None]:
    """Every number of a candidate a reproduction compares: values, margins, residuals, objective."""
    out: dict[str, float | None] = {"objective": result.objective, "residual_objective": result.residual_objective}
    if result.robust:
        for row in result.robust["rows"]:
            sample = f"sample:{row['sample_id']}:{row['outcome']}"
            out[sample] = row.get("loss", 0.0)
            for condition in row.get("conditions", []):
                prefix = f"{sample}:{condition['name']}"
                out[f"{prefix}:focus_mm"] = condition["focus_mm"]
                for component in condition["components"]:
                    if component["use"] != "diagnostic":
                        out[f"{prefix}:{component['target']}:{component['outcome']}"] = component["value"]
    for o in result.objectives:
        out[f"objective:{o['name']}"] = o["value"]
    for c in result.constraints:
        out[f"constraint:{c['name']}"] = c["value"]
        out[f"margin:{c['name']}"] = c["margin"]
    out.update({f"residual:{n}": r for n, r in zip(result.residual_names, result.residuals)})
    return out


def _compare(before: dict[str, float | None], after: dict[str, float | None], tolerances: dict[str, float]) -> dict:
    worst_abs, worst_rel, outside = 0.0, 0.0, []
    for key in before:
        a, b = before[key], after.get(key)
        if a is None or b is None:
            if a != b:
                outside.append(key)
            continue
        difference = abs(b - a)
        worst_abs = max(worst_abs, difference)
        worst_rel = max(worst_rel, difference / abs(a) if a else (0.0 if difference == 0 else math.inf))
        if difference > tolerances["absolute"] + tolerances["relative"] * abs(a):
            outside.append(key)
    return {"max_abs_difference": worst_abs, "max_rel_difference": worst_rel, "outside_tolerance": outside,
            "within_tolerance": not outside}


def _same_problem(problem: Any, project: dict[str, Any], imaging: dict[str, Any] | None = None) -> Any:
    """``problem`` on a fixed ``project``: no variables, the same objectives, constraints and rules."""
    from dataclasses import replace

    return replace(problem, project=project, variables=[], imaging=problem.imaging if imaging is None else imaging)


def _verification(loaded: dict[str, Any], project: dict[str, Any], best: solvers.EvaluationRecord,
                  session_factory: Callable[[], Any], adapter_options: dict[str, Any]) -> dict[str, Any]:
    """Compare a JSON round trip of the candidate in a fresh session. A nominal solve then runs any dense check.
    A robust solve has already applied that check to the full shortlist before asking for reproduction."""
    from .study import evaluation_adapter as ea

    problem, verify = loaded["problem"], loaded["verify"]
    started = time.perf_counter()
    again = ea.Adapter(_same_problem(problem, project), session=session_factory(), **adapter_options).evaluate({})
    before = _readings(best.result)
    comparison = _compare(before, _readings(again), verify["tolerances"])
    same = {k: (best.result.identity or {}).get(k) == (again.identity or {}).get(k)
            for k in ("engine_input_hash", "result_hash")}
    if best.result.robust:
        for key in ("domain_sha256", "sample_sha256"):
            same[key] = best.result.robust[key] == (again.robust or {}).get(key)
        keys = ("sample_id", "engine_input_hash", "request_hash", "focus_input_hashes", "plan_sha256")
        same["sample_inputs"] = ([[row.get(k) for k in keys] for row in best.result.robust["rows"]] ==
                                 [[row.get(k) for k in keys] for row in (again.robust or {}).get("rows", [])])
        if not all(same.values()):
            comparison["within_tolerance"] = False
    reproduction = {"project_file": "best-project.json", "fresh_session": True, "tolerances": verify["tolerances"],
                    "valid": again.valid, "feasible": again.feasible, "identity_equal": same, **comparison,
                    "status": "REPRODUCED" if comparison["within_tolerance"] and again.feasible is True else "MISMATCH",
                    "seconds": round(time.perf_counter() - started, 3)}
    out: dict[str, Any] = {"reproduction": reproduction, "dense": None, "evaluations": 1}
    if not verify["ops"] and not verify["imaging"]:
        return out
    started = time.perf_counter()
    edit = adapter_options.get("edit") or _apply_ops
    dense_project = edit(project, copy.deepcopy(verify["ops"])) if verify["ops"] else project
    dense = ea.Adapter(_same_problem(problem, dense_project, {**problem.imaging, **verify["imaging"]}),
                       session=session_factory(), **adapter_options).evaluate({})
    after = _readings(dense)
    changes = []
    for key, value in before.items():
        if key.startswith(("objective:", "constraint:", "margin:")) or key == "objective":
            new = after.get(key)
            changes.append({"quantity": key, "before": value, "after": new,
                            "difference": None if value is None or new is None else new - value})
    out["dense"] = {"ops": verify["ops"], "imaging": verify["imaging"], "valid": dense.valid,
                    "reason": dense.reason, "feasible_before": best.result.feasible, "feasible_after": dense.feasible,
                    "feasibility_changed": dense.feasible != best.result.feasible, "changes": changes,
                    "infeasible": list(dense.infeasible), "ray_loss": dense.ray_loss,
                    "identity": {k: (dense.identity or {}).get(k) for k in ("project_hash", "engine_input_hash",
                                                                          "result_hash")},
                    "seconds": round(time.perf_counter() - started, 3)}
    out["evaluations"] = 2
    return out


def _review(loaded: dict, adapter: Any, full: list[solvers.EvaluationRecord],
            session_factory: Callable[[], Any], adapter_options: dict) -> tuple:
    """Directly compare candidates on the same development table. A proxy never competes against a direct score."""
    from dataclasses import replace
    from .study import evaluation_adapter as ea, robust

    problem, verify = loaded["problem"], loaded["verify"]
    options = problem.robust
    problem = replace(problem, robust={**options, "verify_imaging": verify["imaging"]})
    spec = options["tolerance"]
    imaging = {**problem.imaging, **verify["imaging"]}
    edit = adapter_options.get("edit") or _apply_ops
    proxy_best = solvers.best(full)
    checks: dict[int, dict] = {}
    projects: dict[int, dict] = {}
    reviewed: list[solvers.EvaluationRecord] = []
    report: dict[str, Any] = {
        "cohort": "development", "metric": options["metric"], "weight": options["weight"],
        "seed": spec["seed"], "samples": spec["samples"], "sample_sha256": options["sample_sha256"],
        "conditions_sha256": options["conditions_sha256"],
        "sample_table": options["table"], "proxy_best_index": proxy_best.index if proxy_best else None,
        **({"basis_sha256": options["basis_sha256"]} if "basis_sha256" in options else {}),
        "proxy_feasible_count": sum(r.result.feasible is True for r in full),
        "direct": {"ops": verify["ops"], "imaging": imaging}, "holdout": "NOT_EVALUATED",
        "selected_index": None, "locked_project_sha256": None, "decision": "NO_FEASIBLE",
        "reproductions": 0, "reviews": [],
    }
    domain = next((r.result.robust["domain_sha256"] for r in full if r.result.valid), None)
    for role, proxy in robust.review_queue(full, options):
        started = time.perf_counter()
        check: dict[str, Any] = {"role": role, "index": proxy.index, "proxy": history_line(proxy)}
        checks[proxy.index] = check
        report["reviews"].append(check)
        try:
            project = adapter.candidate(proxy.x)
            if verify["ops"]:
                project = edit(project, copy.deepcopy(verify["ops"]))
            direct = ea.Adapter(_same_problem(problem, project, imaging), session=session_factory(), **adapter_options)
        except (ea._Refused, ea.ProblemError, wc.WorkflowError) as exc:
            check["error"] = exc.reason if isinstance(exc, ea._Refused) else {"message": str(exc)}
            continue
        result = direct.evaluate({})
        if result.valid:
            assert result.robust is not None
            measured = result.robust["domain_sha256"]
            if domain is None:
                domain = measured
            if measured != domain or (proxy.result.valid and measured != proxy.result.robust["domain_sha256"]):
                direct._invalid(result, {"code": "DOMAIN_MISMATCH", "stage": "direct",
                                         "message": "engine, units or measured conditions changed"})
        record = replace(proxy, result=result, seconds=time.perf_counter() - started)
        reviewed.append(record)
        check.update(direct=history_line(record), feasibility_changed=proxy.result.feasible != result.feasible)
        if result.valid and result.feasible is True:
            projects[record.index] = project
            check["geometry"] = _geometry(loaded, project)
    report["direct_evaluations"] = len(reviewed)
    report["domain_sha256"] = domain
    verification = None
    # Reproduce a JSON round trip before publishing anything. If it fails, the next directly measured point may win.
    while (chosen := solvers.best(reviewed)) is not None:
        project = json.loads(wc.json_text(projects[chosen.index]))
        rerun = {**loaded, "problem": _same_problem(problem, project, imaging),
                 "verify": {**verify, "ops": [], "imaging": {}}}
        verification = _verification(rerun, project, chosen, session_factory, adapter_options)
        report["reproductions"] += 1
        reproduced = verification["reproduction"]
        checks[chosen.index]["reproduction"] = reproduced
        if reproduced["status"] == "REPRODUCED":
            role = checks[chosen.index]["role"]
            report.update(selected_index=chosen.index, locked_project_sha256=wc.canonical_digest(project),
                          decision={"parent": "PARENT_RETAINED", "audit": "AUDIT_RECOVERED",
                                    "shortlist": "DIRECT_SELECTED"}[role])
            return chosen, project, reviewed, report, verification
        reproduced["project_file"] = None
        chosen.result.valid = False
        chosen.result.feasible = None
        chosen.result.reason = {"code": "REPRODUCTION_MISMATCH", "stage": "direct",
                                "message": "the directly measured candidate did not reproduce"}
    return None, None, reviewed, report, verification


def _pool_plan(loaded: dict[str, Any], session_factory: Callable[[], Any] | None,
               adapter_options: dict[str, Any]) -> tuple[int, dict[str, str | None]]:
    """The probe pool's size (1: no pool) and the ``module:name`` of the functions its workers load; refuses, before
    anything is evaluated or written, more workers than logical CPUs (``BUDGET_INVALID``) and functions the workers
    cannot import (``BAD_ARGUMENT``). The pool has at most one worker per probe of a Jacobian (2 x variables)."""
    workers = loaded["settings"].workers
    if workers == 1:
        return 1, {}
    from .study import probe_pool, resources

    resources.ResourceBudget.resolve(workers)
    refs = {"session_factory": probe_pool.reference(session_factory, "session_factory"),
            **{key: probe_pool.reference(adapter_options.get(key), f"adapter_options[{key!r}]")
               for key in ("edit", "paraxial")}}
    return min(workers, 2 * len(loaded["problem"].variables)), refs


def _status(outcome: solvers.SolveOutcome, chosen: solvers.EvaluationRecord | None) -> str:
    if outcome.reason == "INTERRUPTED":
        return "INTERRUPTED"
    if chosen is None:
        return "NO_FEASIBLE"
    # CONVERGED only where the solver converged on a feasible point; a feasible best found elsewhere is STOPPED
    return "CONVERGED" if outcome.converged else "STOPPED"


def run(spec: Any, out_dir: str | Path, *, spec_dir: str | Path | None = None, method: str | None = None,
        max_evaluations: int | None = None, overwrite: bool = False, session: Any = None,
        session_factory: Callable[[], Any] | None = None,
        adapter_options: dict[str, Any] | None = None, workers: int | None = None) -> dict[str, Any]:
    """Validate ``spec``, search, verify the best candidate and write DIR (module docstring); returns ``result.json``.

    ``session``: the Engine session of the search (default: a new ``EvaluationSession``); ``session_factory``: makes
    the fresh sessions of the verification and of the probe workers (default: ``EvaluationSession``);
    ``adapter_options``: ``edit`` / ``paraxial`` functions passed to every
    :class:`~os_optics_kit.study.evaluation_adapter.Adapter`; ``workers``: probe worker processes (overrides
    ``solver.workers``; default 1). With more than one worker, ``session_factory``, ``edit`` and ``paraxial`` must be
    module-level functions or classes the workers can import (``BAD_ARGUMENT`` otherwise), and a script calling this
    must guard its entry point with ``if __name__ == "__main__":``."""
    from .study import evaluation_adapter as ea

    adapter_options = dict(adapter_options or {})
    out = Path(out_dir)
    loaded = load_spec(spec, spec_dir=spec_dir, method=method, max_evaluations=max_evaluations,
                       edit=adapter_options.get("edit"), workers=workers)
    pool_size, refs = _pool_plan(loaded, session_factory, adapter_options)
    base_identity = _base_identity(loaded["base"], loaded["pattern_dir"])
    inputs = (Path(spec) if isinstance(spec, (str, Path)) else None, loaded["project"].get("file"),
              *loaded.get("policy_inputs", ()))
    wc.prepare_output(out, overwrite, FILES, keep=inputs)  # a stale best-project.json must not outlive a rerun
    # beside spec.json and best-project.json, where the sessions below read them
    pattern_files.carry(loaded["base"], loaded["pattern_dir"], out, overwrite=True)
    if session_factory is None:
        def session_factory() -> Any:
            from os_optics.local import EvaluationSession

            return EvaluationSession(pattern_dir=out)
    problem, settings = loaded["problem"], loaded["settings"]
    adapter = ea.Adapter(problem, session=session if session is not None else session_factory(), **adapter_options)
    wc.write_json(out / "spec.json", loaded["spec"])
    history = out / "history.jsonl"
    pool = None
    with open(history, "w", encoding="utf-8", newline="\n") as handle:
        def record(entry: solvers.EvaluationRecord) -> None:
            handle.write(json.dumps(wc.json_safe(history_line(entry)), ensure_ascii=True, allow_nan=False,
                                    separators=(",", ":")) + "\n")
            handle.flush()

        try:
            if pool_size > 1:
                from .study.probe_pool import ProbePool, problem_digest

                pool = ProbePool(pool_size, out / "spec.json", digest=problem_digest(problem), refs=refs,
                                 fallback=adapter.evaluate)
                pool.start()  # the workers start while this process evaluates the start
            outcome = solve(adapter, settings, record, executor=pool)
        finally:
            if pool is not None:
                pool.close()  # before the verification, which runs here as without workers
    records = outcome.evaluations
    full = [r for r in records if not r.lagged]  # every record without solver.lagged
    review, selected_project = None, None
    verification, best = None, None
    if problem.robust is None:
        chosen = solvers.best(records)
    else:
        chosen = None
        if outcome.reason != "INTERRUPTED":
            try:
                chosen, selected_project, full, review, verification = _review(
                    loaded, adapter, full, session_factory, adapter_options)
            except KeyboardInterrupt:
                outcome.reason, outcome.message = "INTERRUPTED", "interrupted during direct recheck (Ctrl-C)"
    status = _status(outcome, chosen)
    if review and status == "CONVERGED" and review["selected_index"] != review["proxy_best_index"]:
        status = "STOPPED"  # the proxy's convergence does not establish convergence at another point
    if chosen is not None:
        best = candidate_summary(chosen, problem, loaded["active_margin"])
        best["project_file"] = "best-project.json"
        wc.write_json(out / "best-project.json", selected_project if review else adapter.candidate(chosen.x))
        if status != "INTERRUPTED" and not review:
            try:
                verification = _verification(loaded, wc.read_json(out / "best-project.json"), chosen,
                                             session_factory, adapter_options)
                best["geometry"] = _geometry(loaded, wc.read_json(out / "best-project.json"))
            except KeyboardInterrupt:
                status = "INTERRUPTED"
        if review:
            best["geometry"] = next(c["geometry"] for c in review["reviews"] if c["index"] == chosen.index)
    start = candidate_summary(full[0], problem, loaded["active_margin"]) if full and full[0].role == "start" else None
    nearest = None if chosen is not None else solvers.closest(full)
    first = (records[0].result.identity or {}) if records else {}
    roles: dict[str, int] = {}
    for r in records:
        roles[r.role] = roles.get(r.role, 0) + 1
    termination = {"reason": outcome.reason, "method": outcome.method, "solver_message": outcome.message,
                   "solver_status": outcome.status, "solver_x": outcome.solver_x,
                   "solver_index": outcome.solver_record.index if outcome.solver_record is not None else None}
    if outcome.lag is not None:
        termination["last_jacobian_lagged"] = outcome.lag["last_jacobian_lagged"]
    result = {
        **({"robust": review} if review else {}),
        "schema": RESULT_SCHEMA, "schema_version": SCHEMA_VERSION, "status": status,
        "description": loaded["spec"]["description"],
        "termination": termination,
        "counts": {"evaluations": len(records), "by_role": dict(sorted(roles.items())),
                   "cache_hits": outcome.cache_hits, "iterations": outcome.iterations,
                   "solver_calls": outcome.solver_calls, "max_evaluations": settings.max_evaluations,
                   "seconds": round(outcome.seconds, 3),
                   "verification_evaluations": (review["direct_evaluations"] + review["reproductions"] if review
                                                else 0 if verification is None else verification["evaluations"]),
                   "workers": settings.workers, "parallel_seconds": round(outcome.parallel_seconds, 3),
                   "pool": None if pool is None else pool.report(),
                   **({} if outcome.lag is None else {"lagged": {k: v for k, v in outcome.lag.items()
                                                                 if k not in ("log", "last_jacobian_lagged")}})},
        "variables": loaded["variables"],
        **({"policy": {**problem.policy.basis(), "selection": {
            "criterion": "lowest objective among feasible full evaluations, earliest on a tie",
            "index": chosen.index if chosen else None, "aggregation": problem.aggregation,
            "objectives": [o.name for o in problem.objectives], "constraints": [c.name for c in problem.constraints]}}}
           if problem.policy is not None else {}),
        "best": best, "start": start,
        "closest": None if nearest is None else candidate_summary(nearest, problem, loaded["active_margin"]),
        "feasible_count": sum(1 for r in full if r.result.valid and r.result.feasible is True),
        "infeasible_reasons": infeasible_reasons(full),
        "verification": verification,
        "settings": loaded["spec"]["solver"],
        "identity": {"engine_version": first.get("engine_version"), "engine_build_id": first.get("engine_build_id"),
                     "catalog_version": base_identity.get("catalog_version"),
                     "base_project_hash": base_identity.get("project_hash"),
                     "base_engine_input_hash": base_identity.get("engine_input_hash"),
                     "start_reproduces_base": first.get("project_hash") == base_identity.get("project_hash")
                     if first else None,
                     "spec_sha256": loaded["spec_sha256"], "spec_as_run_sha256": wc.sha256_file(out / "spec.json"),
                     "project": loaded["project"]},
        "files": {"spec": "spec.json", "history": "history.jsonl", "best_project": None if best is None
                  else "best-project.json"},
    }
    wc.write_json(out / "result.json", result)
    return result


def _start_facts(start: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the search began from, beside ``best``: an infeasible start may have a lower objective than the best."""
    if start is None:
        return None
    lost = [f"{r['target']} {r['pupil_rays_lost']} of {r['pupil_rays_launched']}" for r in start["ray_loss"]
            if r.get("pupil_rays_lost")]
    return {"feasible": start["feasible"], "objective": start["objective"],
            "infeasible": start["infeasible"] if start["valid"] else [(start["reason"] or {}).get("code") or "INVALID"],
            **({"next": f"the start already loses pupil rays ({'; '.join(lost)}): narrow the beam to the aperture, or set "
                        "\"ray_loss\": \"report\" and bound the loss with rays constraints"}
               if "RAYS_LOST" in start["infeasible"] else {})}


def summary(result: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    """The compact stdout document of the CLI: status, why it stopped, counts, the key facts of the start and best."""
    best = result.get("best")
    verification = result.get("verification") or {}
    reproduction = verification.get("reproduction") or {}
    dense = verification.get("dense") or {}
    return {
        **({"robust": {k: result["robust"][k] for k in ("cohort", "samples", "metric", "decision", "holdout")}}
           if result.get("robust") else {}),
        "status": result["status"], "out": out_dir.as_posix(), "termination": result["termination"]["reason"],
        **({"route": result["policy"]["route"]} if "policy" in result else {}),
        "solver_message": result["termination"]["solver_message"],
        "evaluations": result["counts"]["evaluations"], "cache_hits": result["counts"]["cache_hits"],
        "seconds": result["counts"]["seconds"], "feasible_count": result["feasible_count"],
        "infeasible_reasons": result["infeasible_reasons"], "start": _start_facts(result.get("start")),
        "best": None if best is None else {
            "candidate": best["candidate"], "objective": best["objective"],
            "active_constraints": best["active_constraints"],
            "worst_residual": None if best["worst_residual"] is None else {
                k: best["worst_residual"][k] for k in ("name", "residual", "value")},
            **({"geometry": {k: best["geometry"].get(k) for k in ("status", "minimum_wall", "minimum_air_gap")}}
               if "geometry" in best else {}),
            "reproduction": reproduction.get("status"),
            "dense_feasible": dense.get("feasible_after") if dense else None},
        "closest": None if not result.get("closest") else {
            "candidate": result["closest"]["candidate"],
            "margins": {c["name"]: c["margin"] for c in result["closest"]["constraints"]},
            "infeasible": result["closest"]["infeasible"]},
        "files": {k: None if v is None else (out_dir / v).as_posix() for k, v in result["files"].items()}}


# --------------------------------------------------------------------------------------------- design tree

def commit_best(result: dict[str, Any], out_dir: str | Path, *, branch: str | None = None,
                message: str | None = None, workspace: str | Path | None = None) -> dict[str, Any]:
    """Run DIR/best-project.json into DIR/best-run and commit it to the design tree (``--commit-best``): the commit's
    ``node_id``, ``branch``, ``created`` and ``seq``; ``{"skipped": "NO_FEASIBLE"}`` without a best; ``{"error"}``
    when the Engine run or the commit is refused (never raised: the optimization's result stands)."""
    from . import cases, tree

    out = Path(out_dir)
    if result.get("best") is None:
        return {"skipped": "NO_FEASIBLE"}
    project, run_dir = out / "best-project.json", out / "best-run"
    try:
        if run_dir.exists():
            shutil.rmtree(run_dir)
        # without the live feed (as ``node reproduce`` runs): a run through it would be committed by itself as an
        # automatic node, and the commit below, the study's node, would become a second node, its child
        environment = {key: value for key, value in os.environ.items() if key != "OS_OPTICS_KIT_LIVE_AUTO"}
        code, document, stderr = cases.run_project(project, run_dir, environment)
        if code not in (0, 1, 2, 3):
            problems = (document or {}).get("problems") if isinstance(document, dict) else None
            return {"error": {"code": "ENGINE_RUN_FAILED", "message": f"os-optics project run of best-project.json "
                              f"exited {code}", "stderr": stderr or None, "problems": problems}}
        text = message or f"optimize: best candidate ({result.get('status')})"
        # the node of this study: the run of its best Project, with the study's result (also under the role every
        # study's result has on its node)
        done = tree.commit(project, workspace=workspace, branch=branch, message=text, run=run_dir,
                           artifacts=[("optimize-result", out / "result.json"),
                                      ("study.result", out / "result.json")])
    except (wc.WorkflowError, cases.CaseError) as exc:
        details = exc.as_dict() if isinstance(exc, wc.WorkflowError) else {"code": exc.code, "message": str(exc)}
        return {"error": details}
    except OSError as exc:
        return {"error": {"code": "COMMIT_IO_ERROR", "message": str(exc)}}
    return {key: done.get(key) for key in ("node_id", "branch", "created", "ref_updated", "seq", "workspace")}


# --------------------------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = wc.ArgumentParser(prog=PROG, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", type=Path, help="optimize spec (os-optics-kit.optimize-spec v1)")
    parser.add_argument("--out", type=Path, required=True, help="output directory (new or empty)")
    parser.add_argument("--method", choices=solvers.METHODS, help="solver (overrides the spec's solver.method)")
    parser.add_argument("--max-evaluations", type=int, help="evaluation budget (overrides solver.max_evaluations)")
    parser.add_argument("--workers", type=int, help="worker processes for the finite-difference probes (overrides "
                        "solver.workers; default 1: in this process)")
    parser.add_argument("--overwrite", action="store_true", help="replace the files of an earlier run in --out")

    parser.add_argument("--record-route", action="store_true",
                        help="append the policy and selection to the existing team route named by policy.route")
    parser.add_argument("--commit-best", action="store_true", help="record best-project.json in the workspace "
                        "design tree (node commit) with the metrics of a fresh run of it")
    parser.add_argument("--branch", metavar="SOLUTION", help="with --commit-best: the solution to write (default: "
                        "the bound or current solution, else the solution HEAD names)")
    parser.add_argument("-m", "--message", metavar="MSG", help="with --commit-best: the node's message")
    parser.add_argument("--workspace", type=Path, metavar="DIR", help="the directory holding "
                        ".os-optics/ (default: the nearest of the current directory and its ancestors)")

    def workflow() -> dict[str, Any]:
        args = parser.parse_args(argv)
        if not args.commit_best and (args.branch or args.message):
            raise wc.WorkflowError("ARGUMENTS_INVALID", "--branch and --message need --commit-best")
        if args.workspace and not (args.record_route or args.commit_best):
            raise wc.WorkflowError("ARGUMENTS_INVALID", "--workspace needs --commit-best or --record-route")
        if args.branch is not None:  # refused before the search, not after it
            from .tree import store as tree_store

            tree_store.check_branch(args.branch)
        if args.workspace is not None and not args.workspace.is_dir():
            raise wc.WorkflowError("ARGUMENTS_INVALID", f"--workspace {args.workspace} is not a directory")
        result = run(args.spec, args.out, method=args.method, max_evaluations=args.max_evaluations,
                     overwrite=args.overwrite, workers=args.workers)
        document = summary(result, args.out)
        if args.record_route:
            from .constraint_policy import record_route

            try:
                document["route_note"] = record_route(result, workspace=args.workspace)
            except wc.WorkflowError as exc:
                document["route_note"] = {"error": exc.as_dict()}
                _output.print_json({"warning": {"code": "ROUTE_NOTE_FAILED", "message": str(exc)}}, sys.stderr,
                                   separators=None)
        if args.commit_best:
            document["commit"] = commit_best(result, args.out, branch=args.branch, message=args.message,
                                             workspace=args.workspace)
            if "error" in document["commit"]:  # the optimization's exit stands; say on stderr that no node was made
                _output.print_json({"warning": {"code": "COMMIT_BEST_FAILED", **document["commit"]["error"]}},
                                   sys.stderr, default=str)
        if not args.commit_best or "node_id" not in document["commit"]:
            from .study import node as study_node

            # a finished study is one design-tree node (--commit-best made it, when it committed)
            study_node.record_optimize(args.out, result, document)
        return document

    return wc.emit(lambda: wc.refuse_denied_output(workflow), EXIT_CODES)


__all__ = ["EXIT_CODES", "RESULT_SCHEMA", "SPEC_SCHEMA", "STATUSES", "candidate_summary", "commit_best", "history_line",
           "infeasible_reasons", "load_spec", "main", "run", "solve", "summary"]
