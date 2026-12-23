"""One-shot seed commitment for a frozen pair of Projects and a common tolerance specification."""

from __future__ import annotations

import os
from pathlib import Path
import secrets

from .. import workflow_common as wc


def _check(condition, message):
    if not condition:
        raise wc.WorkflowError("HOLDOUT_INVALID", message)


def commit_holdout(projects, spec, development_seeds, path):
    """Validate inputs without sampling. Acquire the new file exclusively before choosing a seed."""
    from .. import tolerance_groups
    from . import compensation, locked_focus, parameters as params, tolerance_inputs
    from .tolerance_results import decision_criteria, source_conditions

    _check(len(projects) == 2 and all(isinstance(p, dict) for p in projects), "give two Project documents")
    _check(isinstance(spec, dict) and spec.get("cohort") == "holdout" and spec.get("physical_groups")
           and "seed" not in spec, "a holdout spec needs cohort=holdout and physical_groups, with no seed")
    _check(development_seeds and all(type(s) is int and s >= 0 for s in development_seeds),
           "declare the development seeds with --development-seed")
    identities = []
    for project in projects:
        normalized = tolerance_inputs.normalize_spec(spec, base=project, seed=0)
        params.check_base(project, normalized["parameters"])
        selected = params.selected_targets(project, normalized["targets"])
        units = params.target_units(project)
        plan = compensation.normalize(spec.get("compensation"), document=project, targets=list(units), units=units,
                                      parameter_names=[p["name"] for p in normalized["parameters"]])
        tolerance_groups.check_assessment_ops([normalized["parameters"], plan])
        basis = tolerance_groups.sampling_basis(normalized)
        criteria = decision_criteria(project, selected, plan, normalized["value_use"])
        sources = {c["name"]: source_conditions(locked_focus._condition_project(project, c))
                   for c in (plan or {}).get("conditions", [])}
        identities.append((tolerance_groups.basis_digest(basis), wc.canonical_digest(criteria), sources))
    _check(identities[0] == identities[1], "the two designs differ in physical groups, sources or acceptance rules")
    frozen = {"projects": [wc.canonical_digest(p) for p in projects], "spec_sha256": wc.canonical_digest(spec),
              "samples": spec["samples"], "criteria_sha256": identities[0][1],
              "development_seeds": sorted(set(development_seeds)), "created": wc.utc_now()}

    def freeze(seed):
        return {**frozen, "basis_sha256": tolerance_groups.basis_digest({**basis, "seed": seed})}

    return commit_seed(path, development_seeds, freeze)


def commit_seed(path, development_seeds, freeze):
    """Reserve the file before choosing a fresh seed and binding the caller's immutable inputs."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            seed = secrets.randbits(52)
            _check(seed not in development_seeds, "seed collision with a development batch")
            payload = {"frozen": freeze(seed), "seed": seed}
            document = {**payload, "commitment_sha256": wc.canonical_digest(payload)}
            stream.write(wc.json_text(document))
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError as exc:
        raise wc.WorkflowError("OUTPUT_EXISTS", "holdout commitment already exists; keep its seed") from exc
    wc.sync_directory(path.parent)
    return {"status": "COMPLETED", "path": path.as_posix(), **document}


def verify_commitment(results, path, expected=None):
    """Check ordered Projects for comparison, or membership of one Project for export."""
    cohorts = {r["physical"]["cohort"] for r in results}
    if cohorts == {"development"}:
        _check(path is None and expected is None, "a development study cannot use a holdout commitment")
        return None
    _check(cohorts == {"holdout"} and path is not None, "holdout results require --commitment and the same cohort")
    frozen, seed, digest = verify_seed(wc.read_json(path), expected)
    excluded = frozen.get("development_seeds")
    _check(type(seed) is int and seed >= 0 and isinstance(excluded, list) and excluded
           and all(type(s) is int and s >= 0 for s in excluded) and seed not in excluded,
           "invalid or reused holdout seed")
    projects = [r["project_sha256"] for r in results]
    _check(projects == frozen.get("projects") if len(projects) == 2 else projects[0] in frozen.get("projects", []),
           "the Project or reference order changed after commitment")
    for result in results:
        spec = result["spec"]
        _check(spec.get("cohort") == "holdout" and "seed" not in spec
               and frozen.get("spec_sha256") == wc.canonical_digest(spec)
               and len(result["pieces"]) == frozen.get("samples") == spec.get("samples")
               and result["physical"]["seed"] == seed
               and result["physical"]["basis_sha256"] == frozen.get("basis_sha256"),
               "study differs from the committed spec, size, physical groups or seed")
        _check(frozen.get("criteria_sha256") == wc.canonical_digest(result["criteria"]),
               "the acceptance rules changed after commitment")
        _check(isinstance(frozen.get("created"), str) and result["started"] >= frozen["created"],
               "the study predates the holdout commitment")
    return digest


def verify_seed(document, expected=None):
    """Verify a portable seed commitment against its own digest and an optional archived digest."""
    _check(isinstance(document, dict) and isinstance(document.get("frozen"), dict), "invalid holdout commitment")
    frozen, seed = document["frozen"], document.get("seed")
    digest = wc.canonical_digest({"frozen": frozen, "seed": seed})
    _check(digest == document.get("commitment_sha256") and expected in (None, digest),
           "the holdout commitment digest differs")
    return frozen, seed, digest
