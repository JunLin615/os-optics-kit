"""Seed a working folder from a design-tree node: the Host's seeder of a new working copy (internal, not a CLI command).

    python -m os_optics_kit.design_seed --workspace WS --design ID --node NODE --out-dir DIR

The OS Optics Host creates a working copy's folder (``design_scope.DIR_ENV``: ``<ws>/designs/<folder>/main`` or
``.../variants/<variant>``) and seeds it once: a variant from its base node, a derived design from its source node.
This writes the node's Project as ``DIR/project.json`` (nodes record no Project file name) and its resources beside
it, verified exactly like ``node checkout`` (the node, its object and every artifact, evidence included). It never
moves a HEAD or a branch and never overwrites a file with other content (``OUTPUT_EXISTS``); a file that already holds
the same bytes is kept, so a repeated seed is harmless.

``--design ID`` names the design whose tree is read (``<ws>/.os-optics/designs/<id>``), whatever binding the
environment carries; ``--node`` is a node id, a unique prefix, a branch or ``HEAD`` (the design's HEAD node), with an
optional ``~N``.

Stdout: one JSON object, ``{"status": "COMPLETED", "project": "<abs path>", "files": [<abs paths>], "node": "<id>"}``
(exit 0) or ``{"status": "FAILED", "error": {"code", "message"}}`` (exit 1, also for a usage error).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Iterator

from . import design_scope
from .workflow_common import WorkflowError

PROJECT_NAME = "project.json"


@contextlib.contextmanager
def _design_store(workspace: Path, design: str) -> Iterator[None]:
    """Run the tree API on ``design``'s own tree with no working copy (no variant): the binding variables are set to
    exactly that for the duration, then restored. The tree API reads the binding from the environment; this keeps a
    caller's binding (another design, a variant, a folder) from choosing the store or the branch."""
    saved = {name: os.environ.get(name) for name in design_scope.BINDING_ENVS}
    try:
        for name in design_scope.BINDING_ENVS:
            os.environ.pop(name, None)
        os.environ[design_scope.DESIGN_ENV] = design
        os.environ[design_scope.WORKSPACE_ENV] = str(workspace)
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def seed(workspace: str | os.PathLike, design: str, node: str, out_dir: str | os.PathLike) -> dict[str, Any]:
    """Write node ``node`` of design ``design`` into ``out_dir`` (module docstring); raises ``WorkflowError``."""
    from .tree import api as tree_api

    workspace = Path(workspace)
    if not workspace.is_absolute():
        raise WorkflowError("ARGUMENTS_INVALID", "--workspace must be an absolute folder")
    if not workspace.is_dir():
        raise WorkflowError("INPUT_MISSING", f"{workspace.as_posix()} is not a folder", path=workspace.as_posix())
    design_scope.design_dir(workspace, design)  # DESIGN_ID_INVALID
    if not isinstance(node, str) or not node.strip():
        raise WorkflowError("ARGUMENTS_INVALID", "--node names a node (an id, a branch or HEAD)")
    folder = Path(os.path.abspath(out_dir))
    if folder.exists() and not folder.is_dir():
        raise WorkflowError("OUTPUT_EXISTS", f"{folder.as_posix()} exists and is not a folder", path=folder.as_posix())
    target = folder / PROJECT_NAME
    with _design_store(workspace, design):
        result = tree_api.checkout(node.strip(), target, overwrite=False, move_head=False, workspace=workspace)
    files = [target, *(folder / entry["path"] for entry in result.get("resources") or ())]
    return {"status": "COMPLETED", "project": target.as_posix(), "files": [path.as_posix() for path in files],
            "node": result["node_id"]}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise WorkflowError("ARGUMENTS_INVALID", message)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="python -m os_optics_kit.design_seed", add_help=False,
                     description="Seed a working folder from a design-tree node (one JSON line).")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--design", required=True)
    parser.add_argument("--node", required=True)
    parser.add_argument("--out-dir", required=True)
    try:
        args = parser.parse_args(argv)
        result, code = seed(args.workspace, args.design, args.node, args.out_dir), 0
    except WorkflowError as exc:
        result, code = {"status": "FAILED", "error": {"code": exc.code, "message": str(exc)}}, 1
    except Exception as exc:  # noqa: BLE001 - the Host reads one JSON line, never a traceback
        result = {"status": "FAILED", "error": {"code": "SEED_FAILED", "message": f"{type(exc).__name__}: {exc}"}}
        code = 1
    sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
