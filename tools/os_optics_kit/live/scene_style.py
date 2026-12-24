"""How the Live page draws one design: as optics alone, or on a laboratory bench.

    CHANNEL/scene-styles/<case_key>.json    {"schema", "schema_version", "case_id", "setting", "set_at"}, atomic replace

``optical`` draws the lenses, stops, rays, planes and modelled equipment of the Project; ``bench`` adds the hardware
no Project declares (table, rail, posts, holders, source housings). ``auto``, the setting of a design nobody chose one
for, is one of the two, inferred from what the design says of itself (``infer``).

The setting is about the picture only. It lies beside the channel's design records, not among them, so writing it is no
activity of the case: it dates nothing, brings no archived case back, and no Project, hash, run or design node holds it.
A record that is missing or cannot be read is ``auto``.

``design_key`` names the design a Project file or run directory belongs to: its case, else the case its first run
without ``--case`` would open, so a design can be given a style before it has run. A case without a record of its own
takes the one its first Project file was given. Standard library only.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
from typing import Any

from .. import workflow_common as wc
from . import registry
from .channel import default_stream_id, design_stream_id, make_channel
from .registry import ChannelUnavailable, LiveRunError

STYLES = ("optical", "bench")
SETTINGS = ("auto", *STYLES)
FOLDER = "scene-styles"
SCHEMA = "os-optics-kit.live.scene-style"


# ---------------------------------------------------------------------------------------------------- the setting

def style_path(channel: str | Path, case_key: str) -> Path:
    return Path(channel) / FOLDER / f"{case_key}.json"


def read_setting(channel: str | Path, *case_keys: str) -> str:
    """The setting of the first of ``case_keys`` that has a readable record, else ``auto``."""
    for case_key in case_keys:
        try:
            doc = json.loads(style_path(channel, case_key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and doc.get("schema") == SCHEMA and doc.get("setting") in SETTINGS:
            return str(doc["setting"])
    return "auto"


def write_setting(channel: str | Path, case_key: str, setting: str) -> None:
    """Record the setting. Raises LiveRunError (SCENE_STYLE_INVALID) and ChannelUnavailable."""
    if setting not in SETTINGS:
        raise LiveRunError("SCENE_STYLE_INVALID", f"the scene style is one of {', '.join(SETTINGS)}",
                           style=setting, styles=list(SETTINGS))
    path = style_path(channel, case_key)
    try:
        make_channel(channel)
        path.parent.mkdir(exist_ok=True)
        wc.write_json_atomic(path, {"schema": SCHEMA, "schema_version": 1, "case_id": case_key, "setting": setting,
                                    "set_at": wc.utc_now()})
    except OSError as exc:
        raise ChannelUnavailable(f"{path.parent.as_posix()} cannot be written: {exc}") from None


# ------------------------------------------------------------------------------------------------ whose setting it is

def file_key(project_path: str | Path, design: str | None = None) -> str:
    """The case id a Project file gives its runs that name none (of the requirement ``design``, if any)."""
    return design_stream_id(project_path, design) if design else default_stream_id(project_path)


def case_keys(case_key: str, meta: dict[str, Any], versions: dict[str, dict[str, Any]]) -> tuple[str, ...]:
    """The records a case reads: its own, then the one its first Project file was given before the case existed."""
    first = min(versions.values(), key=lambda v: v.get("number") or 0, default={}).get("project")
    if not isinstance(first, str) or not Path(first).is_absolute():
        return (case_key,)
    design = meta.get("design")
    return case_key, file_key(first, design if isinstance(design, str) else None)


def project_file(path: str | Path) -> Path:
    """The Project of a Project file or of a run directory (the Engine's own copy)."""
    path = Path(path)
    return path / "project.json" if path.is_dir() else path


def design_key(channel: str | Path, path: str | Path) -> str:
    """The case of a Project file or a saved run directory: the one case holding its content, else the one its edit
    record started from, else the Project file's own (``live run`` without ``--case``)."""
    from . import capture

    path = Path(path).resolve()
    project = project_file(path)
    try:
        data = project.read_bytes()
    except OSError:
        return file_key(path)
    scope = capture.run_scope(path)
    solution = scope.solution if scope.design else None
    found = registry.cases_with_digest(channel, registry.document_digest(data), design=scope.design, solution=solution)
    if len(found) == 1:
        return found[0]
    changes = registry.edit_record(project, wc.sha256_bytes(data))
    return capture._undeclared_case(Path(channel), path, changes, scope.design, scope.solution)


# --------------------------------------------------------------------------------------------- what "auto" stands for

_BENCH_WORDS = re.compile(
    r"\bbench(?:es|top)?\b|\boptical tables?\b|\bbreadboards?\b|\blab(?:s|oratory|oratories)?\b|\bexperiment(?:s|al)?\b"
    r"|\binterferomet\w+|\bmichelson\b|\bmach[ -]zehnder\b|\bsagnac\b|\btwyman\b|\bfizeau\b"
    r"|光学平台|面包板|实验|干涉", re.IGNORECASE)
_LENS_WORDS = re.compile(
    r"\blens(?:es)?\b|\bobjectives?\b|\btelephotos?\b|\bzooms?\b|\beyepieces?\b|\btelescopes?\b|\bwide[ -]angle\b"
    r"|镜头|物镜|目镜|望远镜|变焦|广角", re.IGNORECASE)
_NEGATED = re.compile(r"(?:\b(?:no|not|without|instead of|rather than|never)\b[^.;,\n]{0,24}|[不无非没][^，。；\n]{0,5})$",
                      re.IGNORECASE)


def _said(words: re.Pattern[str], text: str) -> str | None:
    """The first of ``words`` that ``text`` says without negating it."""
    return next((m.group(0) for m in words.finditer(text) if not _NEGATED.search(text[:m.start()])), None)


def _axis(component: dict[str, Any]) -> tuple[float, float, float] | None:
    """The direction of a component's own z axis (the way a source emits, a mirror's normal)."""
    try:
        w, x, y, z = (float(v) for v in component["nominal_pose"]["quaternion_wxyz"])
    except (KeyError, TypeError, ValueError):
        return None
    return 2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)


def _folds(components: list[dict[str, Any]]) -> int:
    """How many separately placed mirrors stand oblique to the light's first direction (a folded free-space path); a
    mirror facing the beam, as in a coaxial telescope, folds nothing."""
    beam = next((axis for c in components if c.get("optical_role") == "source" and (axis := _axis(c))), None)
    if beam is None:
        return 0
    count = 0
    for component in components:
        normal = _axis(component) if component.get("optical_role") == "mirror" else None
        if normal is not None:
            angle = math.degrees(math.acos(min(1.0, abs(sum(a * b for a, b in zip(beam, normal))))))
            count += 5.0 < angle < 85.0
    return count


def _lens_prescription(project: dict[str, Any], components: list[dict[str, Any]]) -> bool:
    """Whether a lens of the Project is a prescription of several elements (one component of many members) that forms
    its light on an observation plane."""
    compound = {entry.get("model_id") for entry in project.get("optical_models") or [] if isinstance(entry, dict)
                and isinstance(entry.get("model"), dict) and len(entry["model"].get("members") or ()) > 1}
    return bool(project.get("observations")) and any(
        c.get("optical_role") == "lens" and c.get("optical_model_id") in compound for c in components)


def infer(project: Any, purpose: str = "") -> tuple[str, list[str]]:
    """``(style, reasons)``: what ``auto`` draws a design as. ``purpose``: what people called and asked of it (the
    case's title, the requirement's name and statement).

    Each piece of evidence weighs for one style; ``bench`` needs more than ``optical`` has, and more than one weak
    hint. A design that says nothing, or as much for both, is ``optical``."""
    project = project if isinstance(project, dict) else {}
    components = [c for c in project.get("components") or [] if isinstance(c, dict)]
    roles = [c.get("optical_role") for c in components]
    bench: list[tuple[int, str]] = []
    optical: list[tuple[int, str]] = []
    if project.get("design_intent") == "LAB_ASSEMBLY":
        bench.append((5, "the Project declares a laboratory assembly"))
    elif project.get("design_intent") == "OPTICAL_SYSTEM":
        optical.append((3, "the Project declares an optical system without laboratory mechanics"))
    if word := _said(_BENCH_WORDS, purpose):
        bench.append((3, f'its title or requirement says "{word}"'))
    if word := _said(_LENS_WORDS, purpose):
        optical.append((2, f'its title or requirement says "{word}"'))
    if "splitter" in roles:
        bench.append((2, "a beam splitter divides the path"))
    if folds := _folds(components):
        bench.append((min(folds, 2), "separately placed mirrors fold the path"))
    if equipment := sorted({"detector", "dump"} & {str(role) for role in roles}):
        bench.append((1, f"it models laboratory equipment ({', '.join(equipment)})"))
    if _lens_prescription(project, components):
        optical.append((2, "a lens prescription of several elements with an image plane"))
    for_bench, for_optical = (sum(weight for weight, _why in side) for side in (bench, optical))
    if for_bench > max(for_optical, 1):
        return "bench", [why for _weight, why in bench]
    return "optical", [why for _weight, why in optical] or ["no clear sign of a laboratory bench"]


def resolve(setting: str, project: Any, purpose: str = "") -> dict[str, Any]:
    """``{"setting", "style", "why"}``: the style a design is drawn in, and why when ``auto`` chose it."""
    style, why = infer(project, purpose) if setting == "auto" else (setting, ["chosen for this design"])
    return {"setting": setting, "style": style, "why": why}


def requirement_text(channel: str | Path, design: Any) -> str:
    """The name and statement of the requirement a case belongs to ("" when it has none or none can be read)."""
    from .. import design_scope

    if not isinstance(design, str):
        return ""
    doc = design_scope.read_design(Path(channel).parent.parent, design) or {}
    return "\n".join(text for text in (design_scope.requirement_name(doc), design_scope.requirement_statement(doc)) if text)


def read_project(path: str | Path | None) -> Any:
    """The Project document in ``path`` (None when there is none to read)."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")) if path is not None else None
    except (OSError, ValueError):
        return None


def purpose_of(channel: str | Path, meta: dict[str, Any]) -> str:
    """What people called a case and asked of it: its title and its requirement's name and statement."""
    return "\n".join(filter(None, (str(meta.get("title") or ""), requirement_text(channel, meta.get("design")))))


def describe(channel: str | Path, case_key: str, path: str | Path | None = None) -> dict[str, Any]:
    """``resolve`` for a design of the channel, with its ``case_id``. A case is judged by its current version; a
    design that has not run yet, by the Project of ``path`` (the file or run directory it was named by)."""
    meta = registry._case_meta(channel, case_key) or {}
    versions = registry.read_versions(channel, case_key)
    current = registry.read_current(channel, case_key)
    project: Path | None
    if current is not None:
        project = registry.case_dir(channel, case_key) / "versions" / f"{current['version_id']}.project.json"
    else:
        project = project_file(path) if path is not None else None
    setting = read_setting(channel, *case_keys(case_key, meta, versions))
    return {"case_id": case_key, **resolve(setting, read_project(project), purpose_of(channel, meta))}
