"""The design tree (A1): a workspace-local, content-addressed history of Projects with branches, metrics and archived
evidence, in ``.os-optics/`` (``store.py`` documents the layout and the recovery model).

Usage (Python; ``os-optics-kit node ...`` is the same API)::

    from os_optics_kit import tree
    done = tree.commit("P.json", branch="main", message="baseline", run="RUN")
    tree.diff("main~1", "main")["project"]["changes"]
    tree.checkout("main", "out/P.json")

Every function takes the keyword ``workspace`` (default: the nearest directory holding ``.os-optics/VERSION``, else
the current directory) and raises ``workflow_common.WorkflowError`` with a stable code on refusal. ``store`` is
engine-free; ``nodes`` and the operations that load or verify a Project import the Engine inside functions.
"""

from __future__ import annotations

from .api import checkout, commit, diff, gc, layout, log, read_events, resolve, schema, set_ref, show, verify
from .store import ROTATE_BYTES, SCHEMA_VERSION, STORE_DIR, TreeStore, open_store

__all__ = ["commit", "checkout", "diff", "log", "show", "resolve", "set_ref", "gc", "layout", "verify", "read_events",
           "schema", "open_store", "TreeStore", "STORE_DIR", "SCHEMA_VERSION", "ROTATE_BYTES"]
