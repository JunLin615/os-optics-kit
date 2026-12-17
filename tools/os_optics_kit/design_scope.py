"""The design a host bound the current process to: which design's records a command reads and writes.

A host (the OS Optics workbench) registers every design and binds each conversation to one. It passes the binding to
the commands it runs in the environment (``DSH_*`` names, the only ones a DSH shell contributor may set):

    DSH_OSO_DESIGN_ID         the design's stable id (``DESIGN_ID``); unset: no binding, the workspace-wide stores
    DSH_OSO_DESIGN_WORKSPACE  the absolute workspace folder that holds the design (``<workspace>/.os-optics/designs/<id>``)
    DSH_OSO_DESIGN_VARIANT    the working copy (a branch of the design's tree) this agent writes; unset: the design's
    DSH_OSO_DESIGN_BASE       the node the variant started from (a node id), informative
    DSH_OSO_DESIGN_SOURCE     ``<design_id>[@<node_id>]`` a derived design was made from (provenance only, never a target)
    DSH_OSO_DESIGN_DIR        the absolute working folder of the working copy (``<workspace>/designs/<folder>/main`` or
                              ``.../variants/<variant>``): where its project files, runs, pending records and deliverable
                              go by default (``data_root``); unset: the workspace itself, as before bindings

Layout of a bound design (the same layout as the workspace-wide stores, one level down; the live channel stays the
workspace's own ``.os-optics/live``, its records name the design):

    <workspace>/.os-optics/designs/<id>/design.json   the host's registration (``DESIGN_SCHEMA``), read-only here
    <workspace>/.os-optics/designs/<id>/VERSION ...    the design's tree (tree/store.py layout)
    <workspace>/.os-optics/designs/<id>/team/          the design's team store (team/store.py layout)

The workspace-wide ``.os-optics/VERSION`` tree and ``.os-optics/team`` of earlier kits are unscoped history: a bound
command never writes them and never reads them as its own design's.

The values are the host's word, like the team's actor: they keep honest agents apart, they are not a security boundary.
Pure standard library.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping

from .workflow_common import WorkflowError

DESIGN_ENV = "DSH_OSO_DESIGN_ID"
WORKSPACE_ENV = "DSH_OSO_DESIGN_WORKSPACE"
VARIANT_ENV = "DSH_OSO_DESIGN_VARIANT"
BASE_ENV = "DSH_OSO_DESIGN_BASE"
SOURCE_ENV = "DSH_OSO_DESIGN_SOURCE"
DIR_ENV = "DSH_OSO_DESIGN_DIR"
#: Every variable of a binding (a host clears them all for an unbound call).
BINDING_ENVS = (DESIGN_ENV, WORKSPACE_ENV, VARIANT_ENV, BASE_ENV, SOURCE_ENV, DIR_ENV)

STORE_DIR = ".os-optics"
DESIGNS_DIR = "designs"
DESIGN_FILE = "design.json"
DESIGN_SCHEMA = "os-optics.design"
#: A design id and a variant name (the tree's branch grammar).
DESIGN_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
_SOURCE = re.compile(r"([a-z0-9][a-z0-9._-]{0,62})(?:@([0-9a-f]{6,64}))?")


@dataclass(frozen=True)
class Binding:
    """The design this process is bound to (``current``)."""

    design: str
    workspace: Path | None
    variant: str | None = None
    base: str | None = None
    source_design: str | None = None
    source_node: str | None = None
    #: The working copy's own folder (``DIR_ENV``), absolute; None on a host that predates working folders.
    dir: Path | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"design": self.design}
        if self.workspace is not None:
            out["workspace"] = self.workspace.as_posix()
        if self.variant:
            out["variant"] = self.variant
        if self.base:
            out["base"] = self.base
        if self.source_design:
            out["source"] = {"design": self.source_design, **({"node": self.source_node} if self.source_node else {})}
        if self.dir is not None:
            out["dir"] = self.dir.as_posix()
        return out


def _value(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name)
    return value.strip() if isinstance(value, str) and value.strip() else None


def current(environ: Mapping[str, str] | None = None) -> Binding | None:
    """The binding in the environment, or None when no design id is set. A malformed value is refused
    (``DESIGN_ID_INVALID``), never ignored: an unreadable binding must not fall back to the workspace-wide stores."""
    env = os.environ if environ is None else environ
    design = _value(env, DESIGN_ENV)
    if design is None:
        return None
    if not DESIGN_ID.fullmatch(design):
        raise WorkflowError("DESIGN_ID_INVALID", f"{DESIGN_ENV}={design!r} is not a design id "
                            "([a-z0-9][a-z0-9._-]{0,62})", variable=DESIGN_ENV)
    variant = _value(env, VARIANT_ENV)
    if variant is not None and not DESIGN_ID.fullmatch(variant):
        raise WorkflowError("DESIGN_ID_INVALID", f"{VARIANT_ENV}={variant!r} is not a branch name",
                            variable=VARIANT_ENV)
    workspace = _value(env, WORKSPACE_ENV)
    if workspace is not None and not Path(workspace).is_absolute():
        raise WorkflowError("DESIGN_ID_INVALID", f"{WORKSPACE_ENV} must be an absolute folder", variable=WORKSPACE_ENV)
    source_design = source_node = None
    source = _value(env, SOURCE_ENV)
    if source is not None:
        match = _SOURCE.fullmatch(source)
        if match is None:
            raise WorkflowError("DESIGN_ID_INVALID", f"{SOURCE_ENV}={source!r} is not <design>[@<node>]",
                                variable=SOURCE_ENV)
        source_design, source_node = match.group(1), match.group(2)
    folder = _value(env, DIR_ENV)
    if folder is not None:
        if not Path(folder).is_absolute():
            raise WorkflowError("DESIGN_ID_INVALID", f"{DIR_ENV} must be an absolute folder", variable=DIR_ENV)
        if workspace is not None and not _inside(Path(folder), Path(workspace)):
            raise WorkflowError("DESIGN_ID_INVALID", f"{DIR_ENV} must be a folder inside {WORKSPACE_ENV}",
                                variable=DIR_ENV)
    return Binding(design=design, workspace=Path(workspace) if workspace else None, variant=variant,
                   base=_value(env, BASE_ENV), source_design=source_design, source_node=source_node,
                   dir=Path(folder) if folder else None)


def _inside(child: Path, parent: Path) -> bool:
    """Whether ``child`` is ``parent`` or below it (lexically, case-insensitive where the platform is)."""
    a = os.path.normcase(os.path.abspath(child))
    b = os.path.normcase(os.path.abspath(parent))
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)


def data_root(binding: Binding | None, fallback: str | os.PathLike) -> Path:
    """Where a command's default outputs go (project files, ``results/``, pending records, ``deliverable/``): the
    binding's working folder (``DIR_ENV``) when the host gave one, else ``fallback`` (the workspace: unbound, or a
    host that predates working folders)."""
    if binding is not None and binding.dir is not None:
        return binding.dir
    return Path(fallback)


def _same_folder(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def bound_workspace(binding: Binding, explicit: str | os.PathLike | None = None) -> Path:
    """The workspace a bound command uses: ``explicit`` (``--workspace``), else the binding's, else the current
    directory. An explicit folder other than the binding's is refused (``DESIGN_WORKSPACE_MISMATCH``): a bound agent
    never writes another workspace's design by pointing a command elsewhere."""
    if explicit is not None:
        folder = Path(explicit)
        if binding.workspace is not None and not _same_folder(folder, binding.workspace):
            raise WorkflowError("DESIGN_WORKSPACE_MISMATCH", f"design {binding.design} lives in "
                                f"{binding.workspace.as_posix()}, not {folder.as_posix()}", design=binding.design,
                                workspace=binding.workspace.as_posix())
        return folder
    return binding.workspace if binding.workspace is not None else Path.cwd()


def design_dir(workspace: str | os.PathLike, design: str) -> Path:
    """``<workspace>/.os-optics/designs/<design>``: the design's tree root and the parent of its team store."""
    if not DESIGN_ID.fullmatch(design):
        raise WorkflowError("DESIGN_ID_INVALID", f"{design!r} is not a design id")
    return Path(workspace) / STORE_DIR / DESIGNS_DIR / design


def read_design(workspace: str | os.PathLike, design: str) -> dict[str, Any] | None:
    """The host's registration of a design (``design.json``), or None when absent or unreadable."""
    try:
        doc = json.loads((design_dir(workspace, design) / DESIGN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, WorkflowError):
        return None
    if not isinstance(doc, dict) or doc.get("schema") != DESIGN_SCHEMA or doc.get("id") != design:
        return None
    return doc


def list_designs(workspace: str | os.PathLike) -> list[dict[str, Any]]:
    """Every registered design of a workspace (``read_design``), oldest first; folders without a valid registration
    are skipped."""
    root = Path(workspace) / STORE_DIR / DESIGNS_DIR
    try:
        names = sorted(entry.name for entry in root.iterdir() if entry.is_dir() and DESIGN_ID.fullmatch(entry.name))
    except OSError:
        return []
    docs = [doc for doc in (read_design(workspace, name) for name in names) if doc is not None]
    return sorted(docs, key=lambda doc: (str(doc.get("created_at") or ""), str(doc["id"])))
