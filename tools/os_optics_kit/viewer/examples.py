"""Bundled examples the Viewer shows on request (the workbench's "See an example"; bridge ``os-optics.example.show``).

An example is a Kit case that ships with the Kit (wheel data or the source checkout), has a Project JSON and needs no
catalog download (its ``cases.json`` entry names no catalog). The set is derived from the case index, never listed
here; ``DEFAULT_EXAMPLE`` only names the one shown when the request names none. An example is computed on its first
request by the Engine into a private temporary directory that is removed at once; only its scene document and a short
summary stay in memory (the last ``CACHE_SIZE`` examples). Nothing is read from or written to the user's workspace and
no model is called.

Routes (GET/HEAD, in every mode; ``server.py``):

* ``/api/examples``: ``{v, default, examples: [{name, title, title_zh}]}``.
* ``/api/examples/<name>``: ``{v, name, title, title_zh, snapshot_id, requirement_outcome, targets}`` (computes it).
* ``/api/examples/<name>/scene``: its scene document (the Live stage's input, as ``/api/live/home/scene``).
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
import re
import shutil
import threading
from typing import Any

from .. import _tempdir
from ..live.scene_style import read_project, resolve
from .snapshot import SnapshotError, build_snapshot, resolve_target, run_explicit_local_evaluation

EXAMPLES_ROUTE = "/api/examples"
#: The example shown when a request names none: a catalog-free thin-lens focus that computes in well under a second.
DEFAULT_EXAMPLE = "ideal-lens-focus"
#: Computed examples kept in memory (a large lens case's scene document runs to megabytes).
CACHE_SIZE = 3
#: A case name as the case index writes it (cases.NAME_PATTERN is the authority; this only bounds what is looked up).
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_ZH_TITLE = re.compile(r"^#\s+(.+?)\s*$")


@dataclass(frozen=True)
class ExampleInfo:
    name: str
    title: str
    title_zh: str
    project: Path

    def public(self) -> dict[str, str]:
        return {"name": self.name, "title": self.title, "title_zh": self.title_zh}


@dataclass(frozen=True)
class BuiltExample:
    info: ExampleInfo
    summary: dict[str, Any]
    scene_document: dict[str, Any]


def _zh_title(case_dir: Path) -> str | None:
    try:
        with (case_dir / "README.zh-CN.md").open(encoding="utf-8") as handle:
            for line in handle:
                match = _ZH_TITLE.match(line)
                if match:
                    return match.group(1)
                if line.strip():
                    return None
    except OSError:
        return None
    return None


def available() -> dict[str, ExampleInfo]:
    """The bundled cases that can be shown as examples: in the index, catalog-free, with a Project JSON."""
    from .. import cases

    try:
        index = cases.load_index()
        root = cases.cases_root()
    except Exception:  # noqa: BLE001 - no index (a stripped install): no examples, never an error page
        return {}
    out: dict[str, ExampleInfo] = {}
    for entry in index.get("cases") or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        # "catalog": null is the index's statement that the case needs no catalog; a missing key is not
        if not isinstance(name, str) or not NAME.match(name) or "catalog" not in entry or entry["catalog"] is not None:
            continue
        project = root / name / "project.json"
        if not project.is_file():
            continue
        title = str(entry.get("title") or name)
        out[name] = ExampleInfo(name, title, _zh_title(root / name) or title, project)
    return out


def _targets(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    keep = ("target_id", "metric", "assessment", "value", "unit", "bounds")
    return [{k: t.get(k) for k in keep} for t in snapshot.get("targets") or [] if isinstance(t, dict)]


class ExampleLibrary:
    """The examples of one Viewer server: the set is read once, each example computed once (LRU of CACHE_SIZE)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._names: dict[str, ExampleInfo] | None = None
        self._built: OrderedDict[str, BuiltExample] = OrderedDict()

    def catalog(self) -> dict[str, ExampleInfo]:
        with self._lock:
            if self._names is None:
                self._names = available()
            return self._names

    def listing(self) -> dict[str, Any]:
        names = self.catalog()
        return {"v": 1, "default": DEFAULT_EXAMPLE if DEFAULT_EXAMPLE in names else next(iter(sorted(names)), None),
                "examples": [names[n].public() for n in sorted(names)]}

    def get(self, name: str) -> BuiltExample | None:
        """The computed example, None for a name that is no example; SnapshotError when it cannot be computed."""
        info = self.catalog().get(name) if NAME.match(name or "") else None
        if info is None:
            return None
        with self._lock:  # one computation at a time; a second request for the same example waits for the first
            hit = self._built.get(name)
            if hit is not None:
                self._built.move_to_end(name)
                return hit
            built = self._compute(info)
            self._built[name] = built
            while len(self._built) > CACHE_SIZE:
                self._built.popitem(last=False)
            return built

    @staticmethod
    def _compute(info: ExampleInfo) -> BuiltExample:
        temp = Path(_tempdir.mkdtemp(prefix="os-optics-kit-example-")).resolve()
        try:
            run_dir, project_hash = run_explicit_local_evaluation(info.project, temp)
            spec = replace(resolve_target(info.project), run_dir=run_dir, evaluation_mode="explicit_local_temp",
                           evaluated_project_hash=project_hash)
            built = build_snapshot(spec)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        if built.scene_document is None:
            raise SnapshotError("EXAMPLE_UNAVAILABLE", f"example {info.name!r} has no scene to show")
        snapshot = built.snapshot
        summary = {"v": 1, **info.public(), "snapshot_id": snapshot.get("snapshot_id"),
                   "requirement_outcome": (snapshot.get("target_summary") or {}).get("requirement_outcome"),
                   "targets": _targets(snapshot),
                   "scene_style": resolve("auto", read_project(info.project), info.title)}
        return BuiltExample(info, summary, built.scene_document)
