"""The design tree (A1): a workspace-local, content-addressed history of Projects with branches, metrics and archived
evidence, in ``.os-optics/`` (``store.py`` documents the layout and the recovery model).

Usage (Python; ``os-optics-kit node ...`` is the same API)::

    from os_optics_kit import tree
    done = tree.commit("P.json", branch="s1", message="baseline", run="RUN")
    tree.diff("s1~1", "s1")["project"]["changes"]
    tree.checkout("s1", "out/P.json")
    tree.status()["solutions"]

A tree belongs to a requirement (``.os-optics/designs/<id>/``); the workspace-wide tree of earlier kits
(``.os-optics/`` itself) keeps working. Every function takes the keywords ``workspace`` and ``requirement`` and
works on the tree ``store.open_tree`` chooses from them (a host's binding, else the workspace's current
requirement), and raises ``workflow_common.WorkflowError`` with a stable code on refusal. ``store`` and
``solutions`` (solution records, marks and the read-only views of a tree) are engine-free; ``nodes`` and the
operations that load or verify a Project import the Engine inside functions.
"""

from __future__ import annotations

from .api import (checkout, commit, diff, gc, layout, lineage, log, mark, read_events, resolve, schema, set_ref, show,
                  solution_list, solution_start, solution_status, solution_title, status, verify)
from .prescriptions import audit_prescriptions
from .store import ROTATE_BYTES, SCHEMA_VERSION, STORE_DIR, TreeStore, open_store, open_tree

__all__ = ["commit", "checkout", "diff", "log", "show", "resolve", "set_ref", "gc", "layout", "verify", "read_events",
           "lineage", "audit_prescriptions", "schema", "mark", "status", "solution_start", "solution_list", "solution_status", "solution_title",
           "open_store", "open_tree", "TreeStore", "STORE_DIR", "SCHEMA_VERSION", "ROTATE_BYTES"]
