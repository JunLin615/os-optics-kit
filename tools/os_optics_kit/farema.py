"""Process-scoped FAREMA research controls. No workspace discovery or writes to user settings.

The Harness reads the same flat JSON at launch. Only a user-supplied environment override opts in.
The design mode still governs user authority. The effective digest describes an assignment, never
proof that a particular reviewer ran or that the host enforced it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path

from . import workflow_common as wc

ENV = "OS_OPTICS_FAREMA"
HOST_ENV = "DSH_OSO_FAREMA"  # DSH permits only DSH_* keys in its per-execution shell contributors.
SCHEMA = "os-optics.farema.v1"
CHOICES = {"team_arch": ("off", "conventional_ma", "farema"),
           "mission_review": ("off", "full_history", "staged")}


@dataclass(frozen=True)
class Policy:
    unattended: bool = True
    team_arch: str = "farema"
    role_isolation: bool = True
    secretary_handoff: bool = True
    task_persistence: bool = True
    optical_review: bool = True
    mission_review: str = "staged"
    host_guard: bool = True
    method_inheritance: bool = True

    def effective(self) -> Policy:
        if self.team_arch == "farema":
            return self
        # The two controls keep their ordinary tools. Only conventional_ma also has generic delegation.
        return Policy(team_arch=self.team_arch, unattended=self.unattended, role_isolation=False,
                      secretary_handoff=False, task_persistence=False, optical_review=False, mission_review="off",
                      host_guard=False, method_inheritance=False)

    def allows(self, role: str) -> bool:
        return self.team_arch == "farema" and {
            "optical-staff": self.optical_review,
            "mission-staff": self.mission_review != "off",
            "secretary": self.secretary_handoff,
        }.get(role, True)

    def early_history(self, role: str) -> bool:
        # Timing of mission evidence is an independent intervention, even without host isolation.
        return (role == "mission-staff" and self.mission_review == "full_history"
                or role == "optical-staff" and not self.role_isolation)

    def guidance(self) -> str:
        lines = ["Work unattended. Resolve ordinary ambiguity and record assumptions." if self.unattended else
                 "The lead may consult the user when a choice requires their input."]
        if self.team_arch == "off":
            lines.append("Work alone. No LLM helpers or team protocol. Parallel numerical tools are available.")
        elif self.team_arch == "conventional_ma":
            lines.append("Use ordinary delegation, shared notes and technical checks. Skip the FAREMA team protocol.")
        else:
            lines.append("Use the design team as needed, subject to these controls.")
            if not self.role_isolation:
                lines.append("Roles share context. Follow the configured timing for mission inputs.")
            if not self.secretary_handoff:
                lines.append("No secretary or handoff notes.")
            if not self.task_persistence:
                lines.append("One instance per task. Do not resume a mandate with a successor.")
            if not self.optical_review:
                lines.append("Skip optical staff reviews.")
            if self.mission_review == "off":
                lines.append("Skip mission reviews.")
            elif self.mission_review == "full_history":
                lines.append("Mission staff see the full record from the start. Keep both judgements and the reread.")
            if not self.host_guard:
                lines.append("No automatic team reminders or corrective starts by the host.")
            if not self.method_inheritance:
                lines.append("Do not reuse private methods or skills.")
        lines.append("Keep the user's decisions, permissions and evidence rules. Report any unreviewed scope.")
        return " ".join(lines)


@dataclass(frozen=True)
class Experiment:
    requested: Policy
    active: bool

    @property
    def policy(self) -> Policy:
        return self.requested.effective()

    def receipt(self) -> dict:
        values = asdict(self.policy)
        return {"schema": SCHEMA, "requested": asdict(self.requested), "effective": values,
                "sha256": wc.canonical_digest(values)}

    def metadata(self) -> dict:
        return {"farema": self.receipt()} if self.active else {}


def require(enabled: bool, component: str) -> None:
    if not enabled:
        raise wc.WorkflowError("FAREMA_DISABLED", f"{component} is disabled for this experiment",
                               component=component)


def _unique(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"duplicate key {name!r}")
        result[name] = value
    return result


def parse(raw: str) -> Policy:
    """Strict booleans and enums. A typo must never turn a control into a treatment."""
    try:
        data = json.loads(raw.removeprefix("\ufeff"), object_pairs_hook=_unique)
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        defaults = asdict(Policy())
        for name, value in data.items():
            if name not in defaults:
                raise ValueError(f"unknown key {name!r}")
            if name in CHOICES:
                if value not in CHOICES[name]:
                    raise ValueError(f"{name} must be one of {', '.join(CHOICES[name])}")
            elif not isinstance(value, bool):
                raise ValueError(f"{name} must be true or false")
        return Policy(**data)
    except (ValueError, RecursionError) as exc:
        raise wc.WorkflowError("FAREMA_CONFIG_INVALID", f"invalid {ENV} configuration: {exc}") from None


def resolve() -> Experiment:
    raw = os.environ.get(ENV)
    host = os.environ.get(HOST_ENV)
    if host is not None:
        requested = parse(host)
        if raw is not None and parse(raw) != requested:
            raise wc.WorkflowError("FAREMA_PROFILE_MISMATCH", "the host assignment and process override disagree")
        return Experiment(requested, True)
    return Experiment(Policy(), False) if raw is None else Experiment(parse(raw), True)


def describe(config: str | None = None) -> dict:
    if config is None:
        trial = resolve()
        source = HOST_ENV if HOST_ENV in os.environ else ENV if trial.active else "default"
    else:
        try:
            data = Path(config).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise wc.WorkflowError("FAREMA_CONFIG_INVALID", f"cannot read {config}: {exc}") from None
        trial = Experiment(parse(data), False)
        source = "preview"
    return {"status": "COMPLETED", "source": source, "active": trial.active, "farema": trial.receipt(),
            "guidance": trial.policy.guidance()}


def delivery_capabilities(arm: str, assignment: dict) -> dict:
    """Rights for one opt-in delivery. Never infer the arm from a historical L0–L3 preset."""
    if arm not in ("B0", "B1", "Full"):
        raise wc.WorkflowError("DELIVERY_INVALID", "unsupported organization")
    policy = assignment.get("farema", {}).get("effective", {})
    arch = policy.get("team_arch", "farema")
    require(arm == "B0" or arch != "off" and (arm != "Full" or arch == "farema"), "delivery organization")
    posts = ["designer"] if arm == "B0" else ["lead", "lens-designer", "imaging-optimizer", "assembly-verifier"]
    return {"posts": posts, "owner": posts[0], "max_calls": 1 if arm == "B0" else 4,
            "parallel_jobs": True, "shared_history": arm != "B0", "reorganize": arm == "Full",
            "optical": arm == "Full" and policy.get("optical_review", True),
            "mission": arm == "Full" and policy.get("mission_review", "staged") == "staged"}
