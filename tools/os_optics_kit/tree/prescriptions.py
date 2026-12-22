"""Prescription bytes and declared ancestry, independent of Project edits and reusable methods."""

from __future__ import annotations

from collections import defaultdict
import os
from pathlib import Path
import re
from typing import Iterable

from .. import workflow_common as wc
from . import nodes as nd
from . import store as st


def prescription(blob: nd.Blob, parents: Iterable[str], architecture: str | None) -> dict:
    """Only an explicit byte digest is a physical parent. A Project parent is a separate relation."""
    if architecture is not None:
        if (not isinstance(architecture, str) or not architecture.strip() or len(architecture) > 200
                or not architecture.isprintable()):
            raise wc.WorkflowError("ARGUMENTS_INVALID", "architecture needs a one-line label of at most 200 characters")
        architecture = architecture.strip()
    if not isinstance(parents, Iterable) or isinstance(parents, (str, bytes, dict)):
        raise wc.WorkflowError("ARGUMENTS_INVALID", "provide a collection of physical parent digests")
    checked: set[str] = set()
    for parent in parents:
        if not isinstance(parent, str) or not re.fullmatch("[a-f0-9]{64}", parent) or parent == blob.sha256:
            raise wc.WorkflowError("ARGUMENTS_INVALID", "a physical parent is a different prescription's SHA-256",
                                   parent=parent)
        checked.add(parent)
    return {"sha256": blob.sha256, "architecture": architecture, "parents": sorted(checked)}


def _summary(records: list[dict]) -> dict:
    labels: dict[str, set[str]] = defaultdict(set)
    for record in records:
        known = labels[record["sha256"]]
        if record["architecture"] is not None:
            known.add(record["architecture"])
    edges = sorted({(r["sha256"], p) for r in records for p in r["parents"]})
    return {"status": "COMPLETED", "files": len(records), "unique_prescriptions": len(labels),
            "architecture_labels": sorted({label for group in labels.values() for label in group}),
            "unclassified": sorted(h for h, values in labels.items() if not values),
            "conflicting_labels": {h: sorted(values) for h, values in labels.items() if len(values) > 1},
            "records": records,
            "edges": [{"child_sha256": h, "parent_sha256": p,
                       "parent_state": "indexed" if p in labels else "missing"} for h, p in edges]}


def audit_prescriptions(records: Iterable[dict]) -> dict:
    """Verify a local inventory before migration. One row per source path, optionally pinning the expected sha256.
    An adapter supplies only path, sha256, architecture and parents. Other project fields have no effect here."""
    found: dict[Path, dict] = {}
    for row in records:
        if not isinstance(row, dict) or not isinstance(row.get("path"), (str, Path)):
            raise wc.WorkflowError("ARGUMENTS_INVALID", "a prescription record needs a file path")
        path = Path(row["path"])
        blob = nd.artifact_blob("prescription", path)
        if "sha256" in row and row["sha256"] != blob.sha256:
            raise wc.WorkflowError("PRESCRIPTION_MISMATCH", "the source bytes have changed", path=path.as_posix(),
                                   expected=row["sha256"], actual=blob.sha256)
        source = prescription(blob, row.get("parents", ()), row.get("architecture"))
        key = Path(os.path.abspath(path))
        if key in found and found[key] != source:
            raise wc.WorkflowError("ARGUMENTS_INVALID", "conflicting records for one file", path=path.as_posix())
        found[key] = source
    return _summary([{"path": path.as_posix(), **source} for path, source in found.items()])


def stored_prescriptions(store: st.TreeStore) -> dict:
    """Count node-to-file references in the tree, after verifying the bytes each one cites."""
    rows = []
    for node_id in sorted(store.node_ids()):
        identity = store.read_node(node_id)["identity"]
        source = identity.get("prescription")
        if source is None:
            continue
        match = next((ref for ref in identity["artifacts"] if ref["role"] == "prescription"
                      and ref["sha256"] == source["sha256"]), None)
        if not match:
            raise wc.WorkflowError("TREE_OBJECT_CORRUPT", "prescription has no matching artifact", node_id=node_id)
        store.read_blob("artifact", store.artifact_path(match["sha256"], match["ext"]), match["sha256"], match["size"])
        rows.append({"node_id": node_id, "name": match["name"], **source})
    return _summary(rows)
