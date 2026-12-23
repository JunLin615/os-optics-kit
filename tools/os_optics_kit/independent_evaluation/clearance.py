"""What a native Project may carry into an evaluation: its physics, and no word about where it came from.

``check_cleared`` runs on every submitted Project before a reader sees it and before anything is copied. ``clear``
prepares one at the export: it writes neutral text into the descriptive fields and drops the search targets. Names
that refer to other parts stay as they are, so a name with a study word is refused and has to be changed at the source.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from ..study.requests import valid_sample_id
from .contract import FOREIGN, check_json, foreign_word, refuse

#: Also no field of a Project.
ORIGIN = FOREIGN | frozenset(("agent", "agents", "author", "authors", "lineage", "parent", "parents", "session",
                              "sessions"))


def _origin(name: str, value: Any, where: str) -> bool:
    """Whether a field states where the Project came from. The number that a source, a screen or a rough surface
    draws its rays from is physics and called ``seed``. Every other field about a seed is not."""
    draws = bool(where) and name == "seed" and (value is None or type(value) is int)
    return foreign_word(name, ORIGIN) or not draws and foreign_word(name, frozenset(("seed", "seeds")))


def _foreign(value: Any, where: str) -> str | None:
    """The first field or text that names the study, as a path. The text itself is not repeated."""
    if isinstance(value, dict):
        for key, item in value.items():
            path = f"{where}.{key}" if where else key
            found = path if _origin(key, item, where) else _foreign(item, path)
            if found:
                return found
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found = _foreign(item, f"{where}[{i}]")
            if found:
                return found
    elif isinstance(value, str) and foreign_word(value):
        return where
    return None


def check_cleared(project: dict, key: str) -> None:
    """``INPUT_NOT_CLEARED`` for a Project with study bookkeeping in a field name or in any text."""
    check_json(project, "the Project")
    field = _foreign(project, "")
    if field:
        raise refuse("INPUT_NOT_CLEARED", "a Project carries study bookkeeping; clear it at the export", key=key,
                     field=field)


def clear(project: dict) -> dict:
    """A copy with neutral descriptions and no targets. The Engine must still lower it to the same calculation.

    A Project the Engine refuses stays refused: whether that is a physical failure is the evaluation's to say.
    """
    check_json(project, "the Project")
    result = deepcopy(project)
    if "targets" in result:
        result["targets"] = []
    before = deepcopy(result)
    for i, component in enumerate(result.get("components", []), 1):
        if isinstance(component.get("custom_part"), dict):
            component["custom_part"] = {"custom_part_key": f"part-{i}", "description": f"Component {i}"}
    for i, model in enumerate(result.get("optical_models", []), 1):
        if "display_name" in model:
            model["display_name"] = f"Model {i}"
    for i, state in enumerate(result.get("configurations") or [], 1):
        if "label" in state:
            state["label"] = f"State {i}"
    check_cleared(result, "project")
    old, new = wc.check(before), wc.check(result)
    if (bool(old.get("ok")), old.get("engine_input_hash")) != (bool(new.get("ok")), new.get("engine_input_hash")):
        raise refuse("CLEARANCE_FAILED", "the Engine does not read the cleared Project as the same calculation",
                     problems=new.get("error"))
    return result


def write_cleared(project: str | Path, key: str, out: str | Path) -> dict:
    """``clear`` a Project file into ``<out>/<key>/project.json``. An existing prescription is not replaced."""
    if not valid_sample_id(key) or foreign_word(key):
        raise refuse("BAD_ARGUMENT", "a prescription key is an opaque lower-case name")
    document = wc.read_json(project)
    if not isinstance(document, dict):
        raise refuse("INPUT_INVALID", "a Project is a JSON object", key=key)
    result = clear(document)
    folder = wc.prepare_output(Path(out) / key, False)
    return {"key": key, "project_sha256": wc.sha256_file(wc.write_json(folder / "project.json", result))}
