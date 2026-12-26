"""Seed or check the skill install history, tools/os_optics_kit/skill_history.json, from Git.

``os-optics-kit skills install`` replaces or removes a file of an earlier install only when the kit wrote it: its
LF-normalised SHA-256 is one the kit shipped for that path. The history records those hashes:

- ``legacy``: every blob ever committed under ``skills/<name>/`` on REV (the kit <= 0.6.0 layout, one skill folder
  per name; ``<name>`` is never ``optical-design``), keyed ``<name>/<file>``;
- ``entry``: every version of each file of the one skill folder ``skills/optical-design/``, keyed by its path in
  that folder: the blobs committed on REV plus the working tree's current files.

The result is the union with the file's current content (nothing is dropped) unless ``--fresh``.
``os-optics-kit skills index --write`` keeps ``entry`` current as pages change.

  python scripts/skill_history.py --write [--rev origin/main] [--fresh]   (re)write the history
  python scripts/skill_history.py --check [--rev origin/main]             exit 1 when --write would change it

When it is current (kit#358): ``--check`` answers CURRENT only right after a ``--write`` on the same REV. Every merged
pull request adds commits, and ``skills index --write`` records only the pages as they are in the working tree: the
versions a page had in a pull request's intermediate commits, and pages added and removed again (the short-lived
``skills/infrared-design/`` files), are on ``main`` and not in the history until the next ``--write``. So on ``main``
``--check`` reports STALE by design, and nothing runs it there. What every change must keep current is checked by
``os-optics-kit skills index --check`` (CI): the history holds every page of the working tree. A ``--write`` adds the
rest, so that ``skills install`` also recognises a page that an install from one of those commits wrote; a
release-preparation pull request is the natural place for it.

Needs git; standard library plus the kit package (imported from tools/).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from os_optics_kit import skills  # noqa: E402

PREFIX = "skills/"
ENTRY_PREFIX = f"{PREFIX}{skills.ENTRY_NAME}/"


def _git(repo, *args, data=None):
    done = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True, check=False)
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def committed_blobs(repo, rev):
    """``{(path, blob id)}`` of every file under skills/ in every commit of ``rev`` that touched skills/."""
    commits = _git(repo, "rev-list", rev, "--", "skills").decode().split()
    blobs = set()
    for commit in commits:
        for line in _git(repo, "ls-tree", "-r", "-z", commit, "--", "skills").split(b"\0"):
            if not line:
                continue
            meta, path = line.split(b"\t", 1)
            _mode, kind, blob = meta.decode().split()
            if kind == "blob":
                blobs.add((path.decode("utf-8"), blob))
    return blobs


def read_blobs(repo, ids):
    """``{blob id: bytes}`` through one ``git cat-file --batch``."""
    ids = sorted(set(ids))
    if not ids:
        return {}
    out = _git(repo, "cat-file", "--batch", data=("\n".join(ids) + "\n").encode())
    contents, offset = {}, 0
    for blob in ids:
        header_end = out.index(b"\n", offset)
        name, _kind, size = out[offset:header_end].decode().split()
        start = header_end + 1
        contents[name] = out[start:start + int(size)]
        offset = start + int(size) + 1
    return contents


def collect(repo, rev, root=ROOT):
    """``(legacy, entry)`` maps ``{key: {sha256, ...}}`` from REV's history and the working tree's skill folder."""
    blobs = committed_blobs(repo, rev)
    contents = read_blobs(repo, [blob for _path, blob in blobs])
    legacy: dict[str, set] = {}
    entry: dict[str, set] = {}
    for path, blob in blobs:
        digest = skills.lf_sha256(contents[blob])
        if path.startswith(ENTRY_PREFIX):
            entry.setdefault(path[len(ENTRY_PREFIX):], set()).add(digest)
        else:
            parts = path[len(PREFIX):].split("/", 1)
            if len(parts) == 2 and parts[1]:
                legacy.setdefault(path[len(PREFIX):], set()).add(digest)
    folder = Path(root) / skills.ENTRY_DIR
    if folder.is_dir():
        for relative in skills._walk(folder)[0]:
            entry.setdefault(relative, set()).add(skills.lf_sha256((folder / relative).read_bytes()))
    return legacy, entry


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python scripts/skill_history.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="write the history file")
    mode.add_argument("--check", action="store_true", help="exit 1 when --write would change the history file")
    parser.add_argument("--rev", default="origin/main", help="the Git revision whose history is walked")
    parser.add_argument("--repo", default=str(ROOT), help="the kit checkout (default: this one)")
    parser.add_argument("--fresh", action="store_true", help="do not keep hashes of the current history file")
    args = parser.parse_args(argv)
    repo = Path(args.repo)
    path = repo / "tools" / "os_optics_kit" / skills.HISTORY_FILE
    current = path.read_text(encoding="utf-8") if path.is_file() else None
    base = skills.empty_history() if args.fresh or current is None else skills.load_history(path)
    legacy, entry = collect(repo, args.rev, root=repo)
    text = skills.history_text(skills.merge_history(base, legacy=legacy, entry=entry))
    history = json.loads(text)
    summary = {"path": path.relative_to(repo).as_posix(), "rev": args.rev,
               "legacy_names": len(skills.legacy_names(history)), "legacy_files": len(history["legacy"]),
               "entry_files": len(history["entry"])}
    if args.check:
        status = "CURRENT" if current == text else "STALE"
        print(json.dumps({"status": status, **summary}, separators=(",", ":")))
        return 0 if status == "CURRENT" else 1
    if current != text:
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    print(json.dumps({"status": "WRITTEN" if current != text else "UNCHANGED", **summary}, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
