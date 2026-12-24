"""The modulator pattern files of a Project: NumPy ``.npy`` arrays a component binds by file name and SHA-256.

A component names them in ``modulator_pattern`` (a ``FILE`` pattern, and the ``subpixel_fields`` of any pattern); the
Engine reads them beside the Project file. A command that evaluates a Project from memory or writes it to another folder
finds them here, in the folder of the Project it was given, and places them beside what it writes."""

from __future__ import annotations

import filecmp
import os
from pathlib import Path
import re
import shutil
from typing import Any
import uuid

from . import workflow_common as wc

MISSING, MISMATCH = "MODULATOR_PATTERN_MISSING", "MODULATOR_PATTERN_HASH_MISMATCH"
#: The names the Project contract allows: a bare ``.npy`` name.
_FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.npy")


def references(document) -> list[tuple[Any, str, str]]:
    """``[(component id, file name, sha256)]`` of every pattern file ``document`` binds. A malformed reference is left
    out: the Engine refuses the Project that states it."""
    found = []
    for component in _objects(document, "components"):
        pattern = component.get("modulator_pattern")
        stated = [pattern] if isinstance(pattern, dict) and pattern.get("kind") == "FILE" else []
        for item in (*stated, *_objects(pattern, "subpixel_fields")):
            name, sha256 = item.get("file_name"), item.get("sha256")
            if isinstance(name, str) and _FILE_NAME.fullmatch(name) and isinstance(sha256, str):
                found.append((component.get("instance_id"), name, sha256))
    return found


def _objects(document, key) -> list[dict]:
    """The objects in the list ``document[key]``; none where the document has another form."""
    items = document.get(key) if isinstance(document, dict) else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def find(document, directory) -> tuple[dict[str, Path], list[dict]]:
    """``({file name: path}, problems)`` of the pattern files ``document`` binds, looked for in ``directory``. A file
    that is not there, or has another SHA-256 than the Project states, is a problem in the Engine's form and with its
    code, naming the component, the file and the directory."""
    folder = Path(directory)
    files: dict[str, Path] = {}
    problems = []
    for component, name, sha256 in references(document):
        path, where = folder / name, f"component {component}"
        if not path.is_file():
            problems.append({"code": MISSING, "location": where, "message":
                             f"the pattern file {name!r} is not in {folder.resolve().as_posix()}: put it there, beside "
                             "the Project that names it"})
            continue
        actual = wc.sha256_file(path)
        if actual != sha256:
            problems.append({"code": MISMATCH, "location": where, "message":
                             f"the pattern file {name!r} in {folder.resolve().as_posix()} has SHA-256 {actual}; the "
                             f"Project states {sha256}: restore the file, or bind the new one with 'os-optics-kit "
                             "modulator set-pattern'"})
            continue
        files[name] = path
    return files, problems


def _same(source: Path, target: Path) -> bool:
    return target.is_file() and (os.path.samefile(source, target) or filecmp.cmp(source, target, shallow=False))


def place(files, directory, *, overwrite=False) -> None:
    """Copy ``files`` (``{file name: path}``) into ``directory``. A file already there with the same bytes is kept; one
    with other bytes is refused (``OUTPUT_EXISTS``, nothing is copied) unless ``overwrite``."""
    folder = Path(directory)
    pending = [(source, folder / name) for name, source in (files or {}).items() if not _same(source, folder / name)]
    for _source, target in pending:
        if target.exists() and not overwrite:
            raise wc.WorkflowError("OUTPUT_EXISTS", f"{target.as_posix()} exists with other content than the pattern "
                                   "file of this name the Project binds; choose another folder, or use --overwrite to "
                                   "replace it", out=target.as_posix())
    folder.mkdir(parents=True, exist_ok=True)
    for source, target in pending:
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            shutil.copyfile(source, temporary)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


def carry(document, source_dir, directory, *, overwrite=False) -> None:
    """``place`` beside ``document``, written in ``directory``, the pattern files it binds in ``source_dir`` (None: the
    Project came without a folder, so there is nothing to carry)."""
    if source_dir is not None:
        place(find(document, source_dir)[0], directory, overwrite=overwrite)
