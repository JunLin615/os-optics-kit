"""Route-specific use of existing optimization terms and DFX evidence.

A declaration reuses the team's origin, source and layer vocabulary. Only a named
route can opt into a rule. No profile or journal is read by an ordinary solve.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
import math
from pathlib import Path
from typing import Any

from . import workflow_common as wc
from .dfx import evaluate as ev, metrics, profile as pf
from .team import api as team


def _invalid(path: str, message: str) -> wc.WorkflowError:
    return wc.WorkflowError("SPEC_INVALID", f"policy.{path}: {message}", path=f"policy.{path}")


def _object(value: Any, path: str, keys: tuple[str, ...] | None = None) -> dict:
    if not isinstance(value, dict) or not all(isinstance(k, str) and k.strip() for k in value):
        raise _invalid(path, "expected an object with non-empty names")
    if keys is not None and (extra := set(value) - set(keys)):
        raise _invalid(path, f"unexpected keys {sorted(extra)}")
    return value


def _names(value: Any, path: str) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(s, str) and s.strip() for s in value):
        raise _invalid(path, "expected a non-empty list of names")
    if len(set(value)) != len(value):
        raise _invalid(path, "duplicate names")
    return value


def _declaration(item: Any, path: str, *, dfx: bool = False) -> None:
    fields = ("origin", "source", "layer", "routes")
    _object(item, path, fields + (("use", "scale", "weight") if dfx else ()))
    if item.get("origin") not in team.ORIGINS or item.get("layer") not in team.LAYERS:
        raise _invalid(path, f"origin must be one of {team.ORIGINS} and layer one of {team.LAYERS}")
    if not isinstance(item.get("source"), str) or not item["source"].strip():
        raise _invalid(path, "source must cite a ledger entry or a stated basis")
    _names(item.get("routes"), path + ".routes")
    if dfx:
        use = item.setdefault("use", "diagnostic")
        if use not in ("diagnostic", "soft", "hard", "acceptance"):
            raise _invalid(path, "use must be diagnostic, soft, hard or acceptance")
        if item["layer"] == "diagnostic" and use != "diagnostic":
            raise _invalid(path, "diagnostic evidence cannot affect a decision")
        if use == "acceptance" and item["layer"] != "final":
            raise _invalid(path, "unit acceptance needs a final criterion")
        for key in ("scale", "weight"):
            if key in item:
                if use not in ("soft", "hard") or (key == "weight" and use != "soft"):
                    raise _invalid(path, f"{key} does not apply to {use}")
                v = item[key]
                if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v <= 0:
                    raise _invalid(path, f"{key} must be a positive finite number")


def _layer(value: Any, spec_dir: Path | None, path: str = "policy.dfx.profile") -> pf.Layer:
    if isinstance(value, dict):
        # Use the same decimal and validation path as a DFX profile file.
        document = pf.parse_json(wc.canonical_json(value).encode(), "inline")
        return pf.Layer(document, "inline", wc.canonical_digest(value))
    if isinstance(value, str) and value in pf.BUNDLED:
        return pf.bundled_layer(value)
    if isinstance(value, str) and value.strip() and spec_dir is not None:
        return pf.read_layer(spec_dir / value)
    raise wc.WorkflowError("SPEC_INVALID", f"{path}: give an inline profile or a bundled name (files need a spec "
                           "directory)", path=path)


def freeze_profile(dfx: dict, spec_dir: Path | None, inputs: list[Path] | None, *, path: str) -> pf.EffectiveProfile:
    """The effective profile of ``dfx`` (``profile``, ``overlays``), its layers written into ``dfx`` inline so that the
    spec replays by itself. ``path``: where ``dfx`` is in the spec."""

    if not isinstance(dfx.get("overlays", []), list):
        raise wc.WorkflowError("SPEC_INVALID", f"{path}.overlays: give a list of profile overlays",
                               path=f"{path}.overlays")
    layers = [_layer(v, spec_dir, f"{path}.profile") for v in (dfx.get("profile", pf.DEFAULT_PROFILE),
                                                               *dfx.get("overlays", []))]
    profile = pf.build(layers)
    if inputs is not None:
        inputs.extend(layer.path for layer in layers if layer.path is not None)
    normalized = [pf.normalize(layer.document) for layer in layers]
    dfx.update(profile=normalized[0], overlays=normalized[1:])
    return profile


def load_policy(raw: Any, *, spec_dir: Path | None = None, inputs: list[Path] | None = None) -> Policy:
    """Validate an explicit policy. Freeze each DFX layer in the replayable spec."""
    data = copy.deepcopy(_object(raw, "root", ("route", "terms", "dfx")))
    if not isinstance(data.get("route"), str) or not data["route"].strip():
        raise _invalid("route", "give the route name")
    terms = _object(data.get("terms", {}), "terms")
    for name, item in terms.items():
        _declaration(item, f"terms.{name}")
    if "dfx" in data:
        dfx = _object(data["dfx"], "dfx", ("profile", "overlays", "rules", "lenses", "process"))
        if "lenses" in dfx:
            _names(dfx["lenses"], "dfx.lenses")
        if "process" in dfx and not isinstance(dfx["process"], str):
            raise _invalid("dfx.process", "give a process id")
        rules = _object(dfx.get("rules"), "dfx.rules")
        if not rules:
            raise _invalid("dfx.rules", "select at least one rule")
        for rule_id, item in rules.items():
            _declaration(item, f"dfx.rules.{rule_id}", dfx=True)
        profile = freeze_profile(dfx, spec_dir, inputs, path="policy.dfx")
        ev.check_selection(profile, ev.Selection(rules=tuple(rules), process=dfx.get("process")))
    elif not terms:
        raise _invalid("root", "declare terms or DFX rules")
    return Policy(data)


@dataclass(frozen=True)
class Policy:
    """A compiled route. Only JSON fields participate in worker identity."""
    document: dict

    @property
    def route(self) -> str:
        return self.document["route"]

    def as_dict(self) -> dict:
        return copy.deepcopy(self.document)

    @cached_property
    def profile(self) -> pf.EffectiveProfile:
        dfx = self.document["dfx"]
        return pf.build([_layer(v, None) for v in (dfx["profile"], *dfx["overlays"])])

    @cached_property
    def rules(self) -> dict[str, dict]:
        return {k: v for k, v in self.document.get("dfx", {}).get("rules", {}).items() if self.route in v["routes"]}

    @property
    def acceptance_enabled(self) -> bool:
        return any(r["use"] == "acceptance" for r in self.rules.values())

    def active(self, name: str) -> bool:
        item = self.document.get("terms", {}).get(name)
        return item is None or (self.route in item["routes"] and item["layer"] != "diagnostic")

    def check_names(self, names: list[str]) -> None:
        if len(names) != len(set(names)):
            raise _invalid("terms", "the declared names must be unique")
        if "terms" in self.document and set(names) != set(self.document["terms"]):
            raise _invalid("terms", "name every declared objective and constraint or workflow target exactly once")

    def optimize_terms(self, objectives: list[dict], constraints: list[dict]) -> tuple[list[dict], list[dict]]:
        """Keep inactive sources out of the Engine request. DFX uses ordinary solver rows."""
        names = [item["name"] for item in (*objectives, *constraints)]
        self.check_names(names)
        selected = [o for o in objectives if self.active(o["name"])]
        gates = [c for c in constraints if self.active(c["name"])]
        for rule_id, rule in self.rules.items():
            name = f"dfx:{rule_id}"
            if name in names:
                raise _invalid("terms", f"{name} is reserved for this DFX rule")
            term = {"name": name, "source": {"dfx": rule_id}, "scale": rule.get("scale", 1.0)}
            if rule["use"] == "soft":
                selected.append({**term, "weight": rule.get("weight", 1.0)})
            elif rule["use"] == "hard":
                gates.append({**term, "minimum": 0.0})
        return selected, gates

    def basis(self) -> dict:
        """The sources and actual routing decisions, including explicitly excluded terms."""
        return {"route": self.route, "digest": wc.canonical_digest(self.document),
                "terms": {k: {**v, "active": self.active(k)} for k, v in self.document.get("terms", {}).items()},
                "rules": {k: {**v, "active": k in self.rules}
                          for k, v in self.document.get("dfx", {}).get("rules", {}).items()},
                **({"profile": self.profile.as_report(), "notices": self.profile.notices()} if "dfx" in self.document
                   else {})}

    def _measure(self, project: dict, ids: tuple[str, ...]) -> dict:
        from .cad import lens_source
        from .dfx.command import collect
        from .dfx.inputs import Inputs

        dfx = self.document["dfx"]
        profile = self.profile
        families = tuple(dict.fromkeys(profile.by_id("rules")[key]["family"] for key in ids))
        selection = ev.Selection(families=families, families_default=False, rules=ids, process=dfx.get("process"))
        lenses = lens_source.read_selection(Path("candidate.json"), dfx.get("lenses", []),
                                            all_lenses=True, document=project)
        measurements = collect(Inputs({}, project, lenses), profile, families)
        return ev.evaluate(measurements, profile, selection)

    def _check(self, project: dict, use: str) -> dict:
        ids = tuple(k for k, r in self.rules.items() if r["use"] == use)
        checks: dict[str, dict] = {}
        try:
            report = self._measure(project, ids)
            coverage = {r["rule_id"]: r for r in report["coverage"]["rules"]}
            for key in ids:
                rows = [row for row in report["rows"] if row["rule_id"] == key]
                checks[key] = {**_assess(rows, coverage[key], self.profile), "use": use}
        except Exception as exc:
            # A refused measurement is evidence even when the optical solve is valid.
            # Diagnostics must never make a candidate infeasible.
            error = {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}
            checks = {k: {"outcome": "UNKNOWN", "use": use, "margin": None, "error": error,
                          "reason": "DFX_UNAVAILABLE", "rows": []} for k in ids}
        return checks

    def _evaluate(self, project: dict, uses: tuple[str, ...]) -> dict:
        # Collect diagnostics separately: even a completely refused diagnostic
        # family cannot turn another rule into an unavailable hard gate.
        result: dict[str, Any] = {"route": self.route, "checks": {}}
        for use in uses:
            if any(r["use"] == use for r in self.rules.values()):
                result["checks"].update(self._check(project, use))
        if result["checks"]:
            result["profile_digest"] = self.profile.effective_digest
        return result

    def evaluate_candidate(self, project: dict) -> dict:
        """Read only the candidate's requested rules. Never evaluate unit acceptance here."""
        evidence = self._evaluate(project, ("diagnostic", "soft", "hard"))
        for check in evidence["checks"].values():
            if check["use"] == "soft":
                # Only proved shortfalls contribute loss. Missing data remain
                # visible and cannot turn the soft term into a feasibility gate.
                margin = check["margin"]
                check["loss"] = max(0.0, -margin) if margin is not None else 0.0
                check["skipped"] = margin is None
        return evidence

    def evaluate_unit(self, project: dict) -> dict:
        """Screen the actual as-built or compensated Project, after any focus choice."""
        evidence = self._evaluate(project, ("diagnostic", "acceptance"))
        states = [c["outcome"] for c in evidence["checks"].values() if c["use"] == "acceptance"]
        evidence["outcome"] = ("FAIL" if "FAIL" in states else "UNKNOWN" if "UNKNOWN" in states else
                               "PASS" if states else None)
        return evidence


def record_route(result: dict, *, workspace: Path | None = None) -> dict:
    """Explicitly append a decision to an existing team route. Never change its status."""
    policy = result.get("policy")
    if not policy or "selection" not in policy:
        raise _invalid("route", "give an optimize result with an explicit policy")
    note = {"policy_sha256": policy["digest"], "spec_as_run_sha256": result["identity"]["spec_as_run_sha256"],
            "selection": policy["selection"], "feasible_count": result["feasible_count"],
            "infeasible_reasons": result["infeasible_reasons"], "status": result["status"],
            "sources": {group: {k: v["source"] for k, v in policy[group].items() if v["active"]}
                        for group in ("terms", "rules")}}
    return team.route_note(policy["route"], wc.canonical_json(note), workspace=workspace)


def _assess(rows: list[dict], coverage: dict, profile: pf.EffectiveProfile) -> dict:
    """Use DFX's exact comparison. A margin is in the metric unit, positive inside the limit."""
    selected = [row for row in rows if row["outcome"] != "NOT_APPLICABLE"]
    failed = [row for row in selected if row["outcome"] in ("FAIL", "ADVISORY")]
    unknown = [row for row in selected if row["outcome"] in ("MANUAL_REVIEW", "NOT_EVALUATED")]
    outcome = "FAIL" if failed else "UNKNOWN" if unknown or not selected else "PASS"
    margin = None
    if outcome != "UNKNOWN":
        margin = min(_margin(row, profile) for row in (failed or selected))
    return {"outcome": outcome, "margin": margin, "coverage": coverage,
            "unit": metrics.catalog()[coverage["metric"]].unit,
            "status": ev.worst(row["status"] for row in rows),
            "rows": [{k: row[k] for k in ("subject", "metric", "limit", "outcome", "reason", "status", "profile")}
                     for row in rows]}


def _margin(row: dict, profile: pf.EffectiveProfile) -> float:
    metric, limit = row["metric"], row["limit"]
    threshold = ev.limit_value(profile.by_id("limits")[limit["limit_id"]], metrics.catalog()[metric["id"]])
    above = limit["comparator"].startswith(">")
    passed = row["outcome"] == "PASS"
    # For a bounded measure, use only the distance proved by the deciding endpoint.
    value = metric["value"] if metric["state"] == "EXACT" else metric["lower" if above == passed else "upper"]
    distance = Fraction(value) - threshold
    margin = float(distance if above else -distance)
    if not math.isfinite(margin):
        raise ValueError("DFX margin outside the numeric range")
    # A strict inequality fails at equality even though its numeric distance is zero.
    return -math.ulp(1.0) if margin == 0 and not passed else margin
