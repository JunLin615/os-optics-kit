"""Nested comparisons of a whole batch on existing evidence. No evaluations and no access to sealed tables.

One fine reading supplies its coarser grids, so each grid must contain the coarser one. ``comparison`` compares any two
separately measured settings of one assembly without that condition.
"""
from __future__ import annotations

from decimal import Decimal

from ... import workflow_common as wc
from ..pairing import paired_counts
from .assemblies import sample_id, verify_table
from .focus import _check_position, offsets, qualify, resolve
from .measurement import producer
from .profile import needs, require, unchecked, with_settings

SCHEMA = "os-optics-kit.focus-batch.v1"


def _check_batch(profile: dict, data: dict, namespace: str, n: int) -> str:
    table = data["batch"]
    verify_table(profile, table)
    require(data["schema"] == SCHEMA and table["namespace"] == namespace and data["n"] == n,
            f"expected {namespace} at n={n}")
    identities = {}
    source = data["producer"]
    require(producer(**source) == source, "unknown producer")
    sig = wc.canonical_digest(profile)
    moves = set(offsets(profile["half_stroke_um"], n))
    for design in data["designs"]:
        nominal = design["nominal"]
        _check_position(nominal, profile)
        key = nominal["key"]
        require(key not in identities and nominal["sample_id"] == "nominal" and nominal["shift_mm"] == 0
                and nominal["profile_sha256"] == sig and nominal["producer"] == source, "wrong nominal identity")
        identities[key] = {k: nominal[k] for k in ("outcome", "min_mtf", "ttl_mm", "rear_mm", "assembly_sha256", "catalog")}
        require(design["ordinals"] == nominal["ordinals"], "nominal ordinal map differs")
        identities[key]["ordinals"] = nominal["ordinals"]
        seen = set()
        assemblies = set()
        for unit in design["units"]:
            sample = sample_id(table, unit["unit"])
            positions = unit["positions"]
            require(sample not in seen and len(positions) == len(moves) and
                    {pos["shift_mm"] for pos in positions} == moves, "missing or repeated commands or unit")
            seen.add(sample)
            assembly = positions[0]["assembly_sha256"]
            require(assembly and assembly not in assemblies, "reused assembly identity")
            assemblies.add(assembly)
            for row in positions:
                require(row["key"] == key and row["sample_id"] == sample and row["producer"] == source and
                        row["ordinals"] == nominal["ordinals"] and row["catalog"] == nominal["catalog"] and
                        row["assembly_sha256"] == assembly and row["profile_sha256"] == sig
                        and row.get("settings") == nominal.get("settings"), "unpaired reading")
        require(len(seen) == table["count"], "comparison requires every paired unit")
    require(len(identities) == profile["grid"].get("designs", len(identities)) > 0, "wrong number of distinct development designs")
    return wc.canonical_digest({"producer": source, "designs": identities})


def _compare(profile: dict, data: dict, n: int) -> dict:
    from ..pairing import transition

    grid, table = profile["grid"], data["batch"]
    reports = {}
    for design in data["designs"]:
        left, right = {}, {}
        reasons, differences, unresolved = {}, {}, []
        moves = set(offsets(profile["half_stroke_um"], n))
        for unit in design["units"]:
            rows = unit["positions"]
            coarse = resolve(profile, [r for r in rows if r["shift_mm"] in moves], n)
            fine = resolve(profile, rows, data["n"])
            key = coarse["sample_id"]
            left[key], right[key] = coarse, fine
            if ("UNKNOWN" in (coarse["optimum"], fine["optimum"]) or
                    transition(coarse["outcome"], fine["outcome"]) == "unknown"):
                unresolved.append(key)
            elif "INFEASIBLE" in (coarse["optimum"], fine["optimum"]):
                reasons[key] = {"coarse": coarse["reasons"], "fine": fine["reasons"],
                                "jointly_infeasible": coarse["optimum"] == fine["optimum"] == "INFEASIBLE"}
            else:
                differences[key] = abs(Decimal(str(coarse["best_mtf"])) - Decimal(str(fine["best_mtf"])))
        counts = paired_counts({k: r["outcome"] for k, r in left.items()}, {k: r["outcome"] for k, r in right.items()})
        within = sum(d <= Decimal(str(grid["mtf_tolerance"])) for d in differences.values())
        issues = []
        if unresolved:
            issues.append("UNRESOLVED")
        if not differences:
            issues.append("NO_COMPARABLE_MTF")
        elif within < Decimal(str(grid["fraction"])) * len(differences):
            issues.append("MTF_DIFFERENCES")
        if counts["gain"] + counts["loss"] > grid["max_disagreements"]:
            issues.append("PASS_DISAGREEMENTS")
        nominal = design["nominal"]
        if nominal["outcome"] == "UNKNOWN":
            issues.append("UNRESOLVED")
        qualification = {}
        if table["namespace"] == "validation":
            for label, units in (("coarse", left), ("fine", right)):
                qualification[label] = qualify(profile, nominal, list(units.values()), table)
            for name in ("count_gate", "joint"):
                a, b = (q[name] for q in qualification.values())
                if "UNKNOWN" in (a, b):
                    issues.append("UNRESOLVED")
                elif a != b:
                    issues.append(name.upper() + "_FLIP")
        reports[nominal["key"]] = {"counts": counts, "within": within, "comparable": len(differences),
                                   "differences": {k: float(v) for k, v in differences.items()}, "infeasible": reasons,
                                   "unresolved": unresolved, "issues": sorted(set(issues)), "qualification": qualification}
    return {"n": n, "reference": data["n"], "batch_sha256": wc.canonical_digest(table), "designs": reports,
            "agrees": all(not r["issues"] for r in reports.values())}


def calibrate(profile: dict, development: dict, validations: tuple[dict, ...] = ()) -> dict:
    """Reconstruct the entire escalation history, validating smallest eligible n on fresh data."""
    needs(profile, "a comparison of focus grids", "grid", "half_stroke_um", *(("min_passes",) if validations else ()))
    grid = profile["grid"]
    ladder = [*grid["steps"], grid["reference"]]
    identity = _check_batch(profile, development, "development", grid["reference"])
    reports = [_compare(profile, development, n) for n in grid["steps"]]
    result: dict = {"schema": "os-optics-kit.grid-comparison.v1", "profile_sha256": wc.canonical_digest(profile),
                    "designs_sha256": identity, "producer": development["producer"], "development": reports,
                    "validation": [], "state": "REVIEW", "n": None}
    labels = [unchecked(with_settings(profile, d["nominal"].get("settings"))) for d in development["designs"]]
    result.update(next((label for label in labels if label), {}))
    eligible = [report["n"] for report in reports if report["agrees"]]
    if any("UNRESOLVED" in r["issues"] for report in reports for r in report["designs"].values()):
        eligible = []
    names: set[str] = set()
    seeds: set[int] = set()
    for data in validations:
        require(eligible and result["state"] != "COMPARED", "no further validation authorized by comparison history")
        n = eligible.pop(0)
        require(_check_batch(profile, data, "validation", ladder[ladder.index(n) + 1]) == identity, "designs or nominal inputs changed")
        table = data["batch"]
        require(table["name"] not in names and table["seed"] not in seeds, "escalation requires fresh validation draws")
        names.add(table["name"])
        seeds.add(table["seed"])
        report = _compare(profile, data, n)
        result["validation"].append(report)
        if report["agrees"]:
            result.update(state="COMPARED", n=n)
        elif any("UNRESOLVED" in r["issues"] for r in report["designs"].values()):
            eligible = []
    if result["state"] == "REVIEW" and eligible:
        result.update(state="VALIDATE", n=eligible[0])
    return result
