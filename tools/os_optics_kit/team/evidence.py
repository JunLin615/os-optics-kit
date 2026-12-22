"""Frozen review briefs and optional read-only views for a host to mount in separate workspaces.

The journal owns the manifest. Neither a new file nor a re-read extends an existing judgement.
The host chooses what goes into each input directory and enforces access to the resulting view.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
from typing import Any

from .. import workflow_common as wc
from .._tempdir import TemporaryDirectory
from .store import TeamStore


def _digest(path: Path) -> str:
    if _regular(path):
        raise wc.WorkflowError("REVIEW_INPUT_INVALID", "expected a file")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _regular(path: Path) -> bool:
    """A directory (True) or regular file (False). Refuse links, Windows junctions and special files."""
    info = path.lstat()
    if (not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))):
        return stat.S_ISDIR(info.st_mode)
    raise wc.WorkflowError("REVIEW_INPUT_INVALID", "review inputs must be ordinary files and folders",
                           path=path.as_posix())


def _inventory(folder: Path, *, copy_to: Path | None = None) -> dict[str, str]:
    """Recurse explicitly: an unreadable subdirectory must never silently vanish from a manifest."""
    found: dict[str, str] = {}
    stack = [folder]
    if not _regular(folder):
        raise wc.WorkflowError("REVIEW_INPUT_INVALID", "--inputs must name a directory")
    while stack:
        for path in sorted(stack.pop().iterdir()):
            if path.name.casefold() == ".os-optics":
                raise wc.WorkflowError("REVIEW_INPUT_INVALID", "do not include workspace records in review inputs")
            if _regular(path):
                stack.append(path)
                continue
            name = path.relative_to(folder).as_posix()
            if copy_to is not None:
                target = copy_to / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
                path = target
            found[name] = _digest(path)
    return found


def _source(store: TeamStore, inputs: str | Path) -> Path:
    path = Path(os.path.abspath(store.workspace / inputs))
    if (path == store.workspace or not path.is_relative_to(store.workspace)
            or any(p.casefold() == ".os-optics" for p in path.relative_to(store.workspace).parts)):
        raise wc.WorkflowError("REVIEW_INPUT_INVALID", "supply a dedicated input directory inside the workspace")
    current = store.workspace
    for part in path.relative_to(store.workspace).parts:
        current /= part
        if not _regular(current):
            raise wc.WorkflowError("REVIEW_INPUT_INVALID", "--inputs must name a directory")
    return current


def inputs_at(store: TeamStore, inputs: str | Path | None) -> dict | None:
    if inputs is None:
        return None
    try:
        folder = _source(store, inputs)
        return {"path": store.rel(folder), "files": _inventory(folder)}
    except OSError as exc:
        raise wc.WorkflowError("REVIEW_INPUT_INVALID", f"cannot read the review inputs: {exc}") from None


def freeze(store: TeamStore, folder: Path, stage: str, text: str, source: dict | None, *, scoped: bool) -> dict:
    """Publish one complete view. Only a successful journal append makes it part of the review."""
    brief = f"brief-{stage}.md"
    folder.mkdir(parents=True, exist_ok=True)
    if scoped:
        with TemporaryDirectory(dir=folder) as tmp:
            view = Path(tmp) / stage
            view.mkdir()
            if source is not None:
                copied = _inventory(_source(store, source["path"]), copy_to=view / "inputs")
                if copied != source["files"]:
                    raise wc.WorkflowError("REVIEW_INPUT_CHANGED", "review inputs changed during capture, retry")
            wc.write_text_atomic(view / brief, text, durable=True)
            # An interrupted attempt may have published a view before the journal append. Never reuse its files.
            target = folder / f"{stage}-{Path(tmp).name}"
            view.rename(target)
    else:
        target = folder
        wc.write_text_atomic(target / brief, text, durable=True)
    return {"brief": store.rel(target / brief), "sha256": wc.sha256_bytes(text.encode("utf-8")),
            "source": source, "view": store.rel(target) if scoped else None}


def recorded_packet(review: dict, event: dict, stage: str) -> dict:
    """Validate the recorded view before any reader opens its files. The journal fold reports corrupt entries."""
    packet = event["packet"]
    folder = Path(review["dir"])
    if (not re.fullmatch(r"R[1-9][0-9]*", review["id"]) or folder.anchor or ".." in folder.parts
            or folder.parts[-3:] != ("team", "reviews", review["id"])):
        raise ValueError("invalid review folder")
    if packet["view"] is not None:
        view = Path(packet["view"])
        if view.parent != folder or not view.name.startswith(stage + "-"):
            raise ValueError("invalid review view")
        folder = view
    if (packet["brief"] != (folder / f"brief-{stage}.md").as_posix()
            or not re.fullmatch("[0-9a-f]{64}", packet["sha256"])):
        raise ValueError("invalid review brief")
    source = packet["source"]
    if source is not None:
        if (packet["view"] is None or not isinstance(source["path"], str)
                or not isinstance(source["files"], dict)
                or not all(re.fullmatch("[0-9a-f]{64}", h) for h in source["files"].values())):
            raise ValueError("invalid input manifest")
    return packet


def visible(packet: dict) -> dict:
    """The exact allowlist for one stage, relative to the host's mount point, without the source directory."""
    files = {Path(packet["brief"]).name: packet["sha256"]}
    files.update({f"inputs/{k}": v for k, v in (packet["source"] or {}).get("files", {}).items()})
    return {"directory": packet["view"], "files": files}


def signature(review: dict, stage: str) -> str:
    """What this judgement covers. Bind the final to the initial judgement and to both complete briefs."""
    covered = {"id": review["id"], "basis": review["basis"], "initial": review["packets"]["initial"]}
    if stage == "final":
        covered.update(history=review["packets"]["history"], judgement=review["initial"]["sha256"])
    return wc.canonical_digest(covered)


def _changes(before: dict, after: dict) -> dict[str, list[str]]:
    return {"added": sorted(after.keys() - before.keys()), "missing": sorted(before.keys() - after.keys()),
            "changed": sorted(k for k in before.keys() & after.keys() if before[k] != after[k])}


def check(store: TeamStore, review: dict, *, compare: bool = False) -> dict:
    """Report damage to the reviewed bytes separately from later changes outside the frozen views."""
    damaged: list[str] = []
    drift: dict[str, Any] = {}
    packets = review["packets"]
    for stage, packet in packets.items():
        try:
            if packet["view"]:
                intact = _inventory(store.workspace / packet["view"]) == visible(packet)["files"]
            else:
                intact = _digest(store.workspace / packet["brief"]) == packet["sha256"]
        except (OSError, wc.WorkflowError):
            intact = False
        if not intact:
            damaged.append(f"{stage}-inputs")
        source = packet["source"]
        if compare and source is not None:
            try:
                current = _inventory(_source(store, source["path"]))
                changes = _changes(source["files"], current)
                if any(changes.values()):
                    drift[stage] = changes
            except (OSError, wc.WorkflowError):
                drift[stage] = {"unavailable": True}
    for stage in ("initial", "final"):
        submission = review[stage]
        if submission is None:
            continue
        try:
            intact = (_digest(store.workspace / submission["file"]) == submission.get("sha256")
                      and submission.get("scope_sha256") == signature(review, stage))
        except (OSError, KeyError, wc.WorkflowError):
            intact = False
        if not intact:
            damaged.append(f"{stage}-judgement")
    scoped = bool(packets.get("initial", {}).get("view"))
    state = ("invalid" if damaged else "changed" if drift else "briefs-only" if not scoped
             else "pending" if review["final"] is None else "unchanged")
    return {"input_state": state, "damaged": damaged, "changes": drift,
            "final_scope_sha256": (review["final"] or {}).get("scope_sha256")}


def require_intact(store: TeamStore, review: dict) -> None:
    if review["packets"]:
        result = check(store, review)
        if result["damaged"]:
            raise wc.WorkflowError("REVIEW_EVIDENCE_INVALID", "a frozen input or judgement changed or is missing",
                                   id=review["id"], damaged=result["damaged"])
