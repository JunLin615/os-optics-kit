"""The user's design mode: how far an agent organises a design on its own (os-optics-agent#12 team architecture).

``autonomous`` (自主设计, the default): the agent leads the work and decides per task how to organise it, working
alone on a short task and adopting the design-team architecture (``workflows/design-team.md``: team record,
helpers, independent reviews) when the work is long or hard. ``user-directed`` (用户主导): the agent follows the
user's direction and does not start the team architecture on its own; every tool, skill and ``team`` command stays
available when the user asks for it. In both modes the user's explicit request wins.

The mode is a user setting shared by every agent host: ``OS_OPTICS_DESIGN_MODE`` (a host's session override), else
``design_mode`` in the user settings file ``$OS_OPTICS_USER_SETTINGS`` (default ``~/.os-optics/settings.json``), else
``autonomous``. A value that is not a mode is ignored with a warning. The file keeps keys this module does not know;
a write is atomic, and of two writers at the same moment the last one wins.

In autonomous mode the work runs unattended (``UNATTENDED``): the agent settles ordinary ambiguity itself, records
its assumptions and never waits for an answer, while instructions the user sends at any time still win. A host may
also enforce this at runtime (OS Optics Agent, through OS Optics Harness, denies blocking questions to every agent
while the mode is autonomous).

The mode is for the agent that answers the user. A helper started from a ``team brief`` follows its brief, and every
helper brief says that nobody waits to answer the helper's questions.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import farema
from . import workflow_common as wc

AUTONOMOUS = "autonomous"
USER_DIRECTED = "user-directed"
MODES = (AUTONOMOUS, USER_DIRECTED)
DEFAULT = AUTONOMOUS
ENV_MODE = "OS_OPTICS_DESIGN_MODE"
ENV_SETTINGS = "OS_OPTICS_USER_SETTINGS"
SETTINGS_SCHEMA = "os-optics-kit.settings"
SETTINGS_VERSION = 1
KEY = "design_mode"
LENS_KEY = "lens_guidance"
ENV_LENS = "OS_OPTICS_LENS_GUIDANCE"
LENS_GUIDANCE = {
    "on": "Lens guidance on. Within your task, you may suggest or use os-optics-lens when helpful. Retrieval is optional.",
    "off": "Lens guidance off. Unless the user explicitly requests it, do not suggest, search or use "
           "os-optics-lens or its data, even indirectly via helpers.",
}


def lens_instruction(value: str) -> str:
    return (LENS_GUIDANCE[value] + " For an imaging brief you can always start with os-optics-kit skills show "
            "design-from-scratch or use a supplied Project or prescription. Honor a one-off request without "
            "changing preferences. Pass this guidance to any helpers.")


LABELS = {
    AUTONOMOUS: {"en": "Autonomous", "zh": "自主设计"},
    USER_DIRECTED: {"en": "User-Directed", "zh": "用户主导"},
}
#: How an agent in autonomous mode treats the user: nobody waits to answer, yet the user may step in at any time.
#: Shared by ``GUIDANCE`` and the team briefs (``team.api``).
UNATTENDED = (
    "Work unattended: nobody is waiting to answer. Do not stop to ask for confirmation, approval of a plan, strategy, "
    "result or next step, clarification or a choice, and do not wait for a reply. Settle ordinary ambiguity yourself: "
    "take the most reasonable reading, record it as an assumption and keep another reading open as a route when it "
    "matters. Resolve uncertainty by reasoning, the kit's tools, experiments or independent staff reviews; when a "
    "tool, helper or host capability is unavailable, adapt and go on. Difficulty, missing nonessential detail or an "
    "optimisation that did not reach a target is no reason to stop: call a target unreachable only with evidence that "
    "a stated limit cannot be met, and the work blocked only when an essential capability is missing with no "
    "substitute. Leave undone, and name in your final report, only what the user alone may authorise (publishing, "
    "spending, actions outside the design); never invent that authority or rewrite the user's requirements. "
    "Instructions the user sends at any time win."
)
#: Both modes: the agent's own numbers never pass for the user's (os-optics-agent#12, principle 15).
PROVENANCE = ("Label any threshold, tolerance, ranking or shortlist you chose as your assumption, never as the user's "
              "requirement.")
GUIDANCE = {
    AUTONOMOUS: (
        "Lead the design and finish it on your own. Decide per task how to organise it: work alone on a short task; "
        "for a long or hard one adopt the design team (os-optics-kit skills show design-team): record the "
        "requirement, delegate to helpers, have the route and criteria reviewed independently and keep trying new "
        "starts while a requirement of the user is unmet and the user has not stopped or redirected the task. "
        "Deliver once the requested outcome is supported: your own criteria and improvements do not hold it up "
        "(os-optics-kit skills show delivery-depth). The user's explicit "
        "instructions win. " + PROVENANCE + " " + UNATTENDED + " A helper working from a team brief follows its "
        "brief instead."
    ),
    USER_DIRECTED: (
        "Follow the user's direction. Do not start a team record, helpers or independent reviews on your own; "
        "suggest them when they would help and use them when the user asks (a team record the user started may be "
        "resumed). Ask the user when a choice is theirs. " + PROVENANCE + " Every tool, skill and team command "
        "stays available. A helper working from a team brief follows its brief instead."
    ),
}
#: Whether the user is expected to answer while the agent works.
INTERACTION = {AUTONOMOUS: "unattended", USER_DIRECTED: "interactive"}
_ALIASES = {
    "autonomous": AUTONOMOUS, "自主设计": AUTONOMOUS,
    "user-directed": USER_DIRECTED, "user_directed": USER_DIRECTED, "userdirected": USER_DIRECTED,
    "用户主导": USER_DIRECTED,
}


def normalize(value) -> str | None:
    """The mode ``value`` names (its English name in any case, with '-', '_' or a space, or its Chinese label), else
    None."""
    if not isinstance(value, str):
        return None
    word = value.strip()
    return _ALIASES.get(word.lower().replace(" ", "-"), _ALIASES.get(word))


def settings_path() -> Path:
    """The user settings file: ``$OS_OPTICS_USER_SETTINGS``, else ``~/.os-optics/settings.json``."""
    env = os.environ.get(ENV_SETTINGS)
    return Path(env).expanduser() if env and env.strip() else Path.home() / ".os-optics" / "settings.json"


def _read(path: Path) -> tuple[dict | None, str | None]:
    """``(document, warning)``: None and no warning for a missing file, None and a warning for an unreadable one."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None, None
    except UnicodeDecodeError:
        return None, f"{path.as_posix()} is not UTF-8 text; using the default"
    except OSError as exc:
        return None, f"cannot read {path.as_posix()}: {exc.strerror or exc}"
    try:
        document = json.loads(text) if text.strip() else {}
    except ValueError as exc:
        return None, f"{path.as_posix()} is not JSON ({exc}); using the default"
    if not isinstance(document, dict):
        return None, f"{path.as_posix()} is not a JSON object; using the default"
    return document, None


def _lens(document: dict, warnings: list[str]) -> tuple[str, str]:
    override = os.environ.get(ENV_LENS, "").strip().lower()
    if override:
        if override in LENS_GUIDANCE:
            return override, "env"
        warnings.append(f"{ENV_LENS} must be on or off, ignored")
    if LENS_KEY in document:
        value = document[LENS_KEY]
        if isinstance(value, str) and value in LENS_GUIDANCE:
            return value, "user"
        warnings.append(f"{LENS_KEY} must be on or off, using the default")
    return "on", "default"


def resolve() -> dict:
    """Resolve design mode and independent Lens guidance from one settings snapshot."""
    warnings: list[str] = []
    path = settings_path()
    document, warning = _read(path)
    if warning:
        warnings.append(warning)
    lens, source = _lens(document or {}, warnings)
    state = {"path": path.as_posix(), "warnings": warnings, LENS_KEY: lens, "lens_guidance_source": source}
    env = os.environ.get(ENV_MODE)
    if env is not None and env.strip():
        mode = normalize(env)
        if mode:
            return dict(state, mode=mode, source="env")
        warnings.append(f"{ENV_MODE}={env!r} is not a design mode ({', '.join(MODES)}); ignored")
    if document is not None and KEY in document:
        mode = normalize(document[KEY])
        if mode:
            return dict(state, mode=mode, source="user")
        warnings.append(f"{KEY}={document[KEY]!r} in {path.as_posix()} is not a design mode; using the default")
    return dict(state, mode=DEFAULT, source="default")


def current() -> str:
    """Just the mode in force."""
    return resolve()["mode"]


def describe(state: dict | None = None) -> dict:
    """The JSON report of ``state`` (default: ``resolve()``)."""
    state = state or resolve()
    mode = state["mode"]
    report = {"status": "COMPLETED", "mode": mode, "label": LABELS[mode], "source": state["source"],
              "settings": state["path"], "interaction": INTERACTION[mode], "guidance": GUIDANCE[mode]}
    trial = farema.resolve()
    if trial.active:
        report.update(trial.metadata())
        if mode == AUTONOMOUS:
            report["interaction"] = "unattended" if trial.policy.unattended else "interactive"
            report["guidance"] = trial.policy.guidance() + " " + PROVENANCE
    report[LENS_KEY] = state[LENS_KEY]
    report["lens_guidance_source"] = state["lens_guidance_source"]
    report["guidance"] += " " + lens_instruction(state[LENS_KEY])
    if state["source"] == "env":
        report["note"] = f"{ENV_MODE} overrides the saved setting for this session"
    if state["warnings"]:
        report["warnings"] = state["warnings"]
    return report


def _write(update) -> Path:
    path = settings_path()
    document, warning = _read(path)
    if warning:
        raise wc.WorkflowError("SETTINGS_UNREADABLE", f"{warning.split('; ')[0]}; fix or remove it first",
                               path=path.as_posix())
    schema, version = (document or {}).get("schema"), (document or {}).get("schema_version")
    if (schema is not None and schema != SETTINGS_SCHEMA) or \
            (isinstance(version, int) and not isinstance(version, bool) and version > SETTINGS_VERSION):
        raise wc.WorkflowError("SETTINGS_UNREADABLE", f"{path.as_posix()} is {schema!r} version {version!r}, not "
                               f"{SETTINGS_SCHEMA} {SETTINGS_VERSION}; it was left unchanged", path=path.as_posix())
    document = dict(document or {})
    update(document)
    document["schema"] = SETTINGS_SCHEMA
    document["schema_version"] = SETTINGS_VERSION
    try:
        wc.write_json_atomic(path, document)
    except OSError as exc:
        # the refusal names the settings file, not the staging file next to it that the system refused
        if isinstance(exc, PermissionError) or exc.errno in wc.WRITE_DENIED_ERRNOS:
            raise wc.write_denied(path, exc) from None
        if isinstance(exc, (FileExistsError, NotADirectoryError)):  # Windows: a file where a parent folder goes
            raise wc.WorkflowError("SETTINGS_UNREADABLE", f"cannot write {path.as_posix()}: a file stands where one "
                                   "of its folders goes; fix or remove it first", path=path.as_posix()) from None
        raise
    return path


def _with_note(report: dict, note: str) -> dict:
    """``report`` with ``note`` after the note it may already have."""
    return dict(report, note="; ".join(filter(None, (report.get("note"), note))))


def _after_override(report: dict, what: str) -> dict:
    """``report`` after a write while the host's override decides the mode: a note says when ``what`` applies."""
    if report["source"] != "env":
        return report
    return _with_note(report, f"{what} applies once {ENV_MODE} is unset")


def save(mode: str) -> dict:
    """Save ``mode`` (any spelling ``normalize`` accepts) as the user's setting; the report afterwards. Nothing is
    written when the file already holds that mode, nor for the default when nothing is saved (the default already
    applies then: no ``saved``, a ``note`` says so). While ``OS_OPTICS_DESIGN_MODE`` decides the mode, a ``note`` says
    that the saved mode applies once it is unset."""
    farema.resolve()  # reject invalid trials before changing the settings file
    chosen = normalize(mode)
    if chosen is None:
        raise wc.WorkflowError("ARGUMENTS_INVALID", f"design mode {mode!r}: one of {', '.join(MODES)} "
                               "(or 自主设计, 用户主导)", modes=list(MODES))
    document, warning = _read(settings_path())
    if warning is None and document is not None and normalize(document.get(KEY)) == chosen:
        return _after_override(dict(describe(), saved=chosen), f"the saved mode ({chosen})")
    if warning is None and (document is None or KEY not in document) and chosen == DEFAULT:
        report = describe()
        applies = f"applies once {ENV_MODE} is unset" if report["source"] == "env" else "already applies"
        return _with_note(report, f"nothing is saved, so {DEFAULT} (the default) {applies}; nothing was written")
    _write(lambda document: document.__setitem__(KEY, chosen))
    return _after_override(dict(describe(), saved=chosen), f"the saved mode ({chosen})")


def clear() -> dict:
    """Remove the saved setting (the default, autonomous, applies); the report afterwards. Refused, like ``save``,
    when the file exists but cannot be read. While ``OS_OPTICS_DESIGN_MODE`` decides the mode, a ``note`` says that
    the default applies once it is unset."""
    document, warning = _read(settings_path())
    farema.resolve()
    if warning or (document is not None and KEY in document):
        _write(lambda stored: stored.pop(KEY, None))
    return _after_override(describe(), f"the default ({DEFAULT})")


def save_lens(value: str) -> dict:
    """Change only the Lens guidance preference, preserving design mode and other settings."""
    farema.resolve()
    if value not in LENS_GUIDANCE:
        raise wc.WorkflowError("ARGUMENTS_INVALID", "Lens guidance must be on or off")
    _write(lambda document: document.__setitem__(LENS_KEY, value))
    report = dict(describe(), saved_lens_guidance=value)
    if report["lens_guidance_source"] == "env":
        return _with_note(report, f"{ENV_LENS} overrides Lens guidance for this session")
    return report
