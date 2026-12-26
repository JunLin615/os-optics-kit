"""The folders that hold the results of the configurations of a saved run."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _configurations(run: Path) -> list[dict[str, Any]] | None:
    """The configurations of a run of a Project with configurations (its manifest's entries), else ``None``."""
    from os_optics.local.configurations import is_configurations_manifest

    try:
        manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not is_configurations_manifest(manifest):
        return None
    return [entry for entry in manifest.get("configurations") or [] if isinstance(entry, dict)]


def configuration_runs(run: str | Path) -> list[tuple[dict[str, Any], Path | None]]:
    """The configurations a run of a Project with configurations holds: each manifest entry with its run directory
    (None: not written, the entry has its ``problems``); empty for any other run."""
    run = Path(run)
    return [(entry, None if entry.get("manifest_sha256") is None else _directory(run, entry))
            for entry in _configurations(run) or []]


def _directory(run: Path, entry: dict[str, Any]) -> Path:
    return run / str(entry.get("directory") or f"configurations/{entry.get('configuration_id')}")


def configuration_directory(run: str | Path, configuration: str | None = None) -> Path:
    """The run directory holding the results: ``run`` itself, or ``run/configurations/<id>`` of a run of a Project
    with configurations (``CONFIGURATION_REQUIRED`` without a ``configuration``, ``CONFIGURATION_UNKNOWN`` for one
    the run does not hold, also on an ordinary run)."""
    from . import workflow_common as wc

    run = Path(run)
    wc.refuse_unreadable(run, kind="dir")
    if not run.is_dir():
        raise wc.WorkflowError("RUN_UNREADABLE", f"{run} is not a run directory", run=run.as_posix())
    entries = _configurations(run)
    ids = [str(entry.get("configuration_id")) for entry in entries or []]
    wc.check_configuration(ids, configuration, what=f"the Project of run {run}", run=run.as_posix())
    if entries is None or configuration is None:
        return run
    entry = entries[ids.index(configuration)]
    if entry.get("manifest_sha256") is None:
        raise wc.WorkflowError("RUN_UNREADABLE", f"configuration {configuration} of {run} was not written",
                               run=run.as_posix(), configuration_id=configuration)
    return _directory(run, entry)


def configuration_of(run: str | Path) -> str | None:
    """The configuration whose results ``run`` holds when it is a directory in a run of a Project with configurations
    (``configuration_directory``), else ``None``."""
    run = Path(run).absolute()
    whole = run.parent.parent
    return next((str(entry.get("configuration_id")) for entry in _configurations(whole) or []
                 if _directory(whole, entry) == run), None)
