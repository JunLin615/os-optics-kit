"""Development mains: which Kit, Engine and Lens sources a run used, and that the environment holds their wheels.

python scripts/mains_provenance.py --kit . --engine mains/engine --lens mains/lens \
    --wheel KIT.whl --wheel ENGINE.whl --wheel LENS.whl --out sources.json [--summary FILE]

Run it with the Python of the environment under test (the "Development mains" CI job runs it with its fresh
environment). For each source checkout it records the commit SHA and tree SHA (`git rev-parse`); for the Kit it also
records the parents of its commit (on a pull request the checkout is GitHub's merge commit: base, then pull-request
head). For each wheel it records the file name, version and SHA-256, and checks that this Python's environment holds
that distribution installed from that very file: the version matches and the PEP 610 `direct_url.json` names the
wheel's `file://` URL with the same SHA-256. A distribution installed from an index (PyPI) has no such record and fails.

Writes the JSON document to --out and to stdout, appends a Markdown table to --summary (the job summary). Exit 0 when
every check holds, 1 when one fails (the document lists `problems`), 4 when the request is refused (a missing wheel or
checkout, an unrecognised wheel name; JSON error on stderr). Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys

#: wheel distribution name (normalised, as in the file name) -> (source role, distribution name)
WHEELS = {"os_optics_kit": ("kit", "os-optics-kit"), "os_optics": ("engine", "os-optics"),
          "os_optics_lens": ("lens", "os-optics-lens")}
ROLES = ("kit", "engine", "lens")
WHEEL_NAME = re.compile(r"^(?P<name>[A-Za-z0-9_]+)-(?P<version>[^-]+)-[^-]+-[^-]+-[^-]+\.whl$")
EXIT_OK, EXIT_FAILED, EXIT_REFUSED = 0, 1, 4


class Refused(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def git(checkout: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise Refused("CHECKOUT_UNREADABLE", f"git {' '.join(args)} failed in {checkout}: {done.stderr.strip()}")
    return done.stdout.strip()


def source(checkout: Path, parents: bool = False) -> dict:
    """``commit`` and ``tree`` of a checkout (and the commit's ``parents`` when asked)."""
    if not checkout.is_dir():
        raise Refused("CHECKOUT_MISSING", f"{checkout} is not a directory")
    found = {"commit": git(checkout, "rev-parse", "HEAD"), "tree": git(checkout, "rev-parse", "HEAD^{tree}")}
    if parents:
        found["parents"] = git(checkout, "log", "-1", "--format=%P", "HEAD").split()
    return found


def wheel(path: Path) -> dict:
    """``role``, ``distribution``, ``file``, ``version``, ``sha256`` and ``url`` of one wheel file."""
    if not path.is_file():
        raise Refused("WHEEL_MISSING", f"{path} is not a file")
    match = WHEEL_NAME.match(path.name)
    if not match or match["name"] not in WHEELS:
        raise Refused("WHEEL_UNKNOWN", f"{path.name} is not a wheel of {', '.join(sorted(WHEELS))}")
    role, distribution = WHEELS[match["name"]]
    # the URL pip records for a file requirement: absolute and normalised, symbolic links kept
    absolute = Path(os.path.normpath(os.path.abspath(path)))
    return {"role": role, "distribution": distribution, "file": path.name, "version": match["version"],
            "sha256": sha256(absolute), "url": absolute.as_uri()}


def installed(distribution: str) -> dict | None:
    """``version`` and parsed ``direct_url`` of an installed distribution, None when it is not installed."""
    try:
        found = importlib.metadata.distribution(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None
    text = found.read_text("direct_url.json")
    try:
        direct = json.loads(text) if text else None
    except ValueError:
        direct = None
    return {"version": found.version, "direct_url": direct}


def problems_of(expected: dict, found: dict | None) -> list[str]:
    """Why the installed distribution is not the wheel ``expected`` (empty when it is)."""
    name = expected["distribution"]
    if found is None:
        return [f"{name} is not installed in {sys.prefix}"]
    problems = []
    if found["version"] != expected["version"]:
        problems.append(f"{name} {found['version']} is installed, the wheel is {expected['version']}")
    direct = found.get("direct_url")
    if not isinstance(direct, dict):
        return problems + [f"{name} was not installed from a file (no direct_url.json): an index installed it"]
    if direct.get("url") != expected["url"]:
        problems.append(f"{name} was installed from {direct.get('url')}, not {expected['url']}")
    archive = direct.get("archive_info") if isinstance(direct.get("archive_info"), dict) else {}
    hashes = archive.get("hashes") if isinstance(archive.get("hashes"), dict) else {}
    digest = hashes.get("sha256") or (archive.get("hash") or "").removeprefix("sha256=")
    if digest != expected["sha256"]:
        problems.append(f"{name} was installed from an archive with SHA-256 {digest or None}, "
                        f"the wheel has {expected['sha256']}")
    return problems


def summary_lines(document: dict) -> list[str]:
    lines = ["### Development mains (built from source)", "",
             "| Source | Commit | Wheel | Wheel SHA-256 | Installed from that wheel |", "| --- | --- | --- | --- | --- |"]
    for role in ROLES:
        commit = document["sources"][role]["commit"]
        built = document["wheels"].get(role, {})
        lines.append(f"| {role} | `{commit}` | `{built.get('file')}` | `{built.get('sha256')}` | "
                     f"{'yes' if built.get('installed') else 'NO'} |")
    parents = document["sources"]["kit"].get("parents", [])
    if len(parents) == 2:
        lines += ["", f"Kit merge commit parents: base `{parents[0]}`, pull-request head `{parents[1]}`."]
    for problem in document["problems"]:
        lines.append(f"- FAILED: {problem}")
    return lines + [""]


def build(kit: Path, engine: Path, lens: Path, wheels: list[Path]) -> dict:
    sources = {"kit": source(kit, parents=True), "engine": source(engine), "lens": source(lens)}
    described = [wheel(path) for path in wheels]
    by_role: dict[str, dict] = {}
    for item in described:
        if item["role"] in by_role:
            raise Refused("WHEEL_DUPLICATE", f"two wheels of {item['distribution']}")
        by_role[item["role"]] = item
    missing = [role for role in ROLES if role not in by_role]
    if missing:
        raise Refused("WHEEL_MISSING", f"no wheel for {', '.join(missing)}")
    problems = []
    for role in ROLES:
        found = problems_of(by_role[role], installed(by_role[role]["distribution"]))
        by_role[role]["installed"] = not found
        problems += found
    return {"status": "FAILED" if problems else "OK", "python": sys.version.split()[0], "prefix": sys.prefix,
            "sources": sources, "wheels": by_role, "problems": problems}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="mains_provenance.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--kit", type=Path, required=True, help="the Kit checkout")
    parser.add_argument("--engine", type=Path, required=True, help="the os-optics checkout")
    parser.add_argument("--lens", type=Path, required=True, help="the os-optics-lens checkout")
    parser.add_argument("--wheel", type=Path, action="append", required=True, help="a built wheel (one per source)")
    parser.add_argument("--out", type=Path, required=True, help="write the JSON document here")
    parser.add_argument("--summary", type=Path, help="append a Markdown table to this file")
    args = parser.parse_args(argv)
    try:
        document = build(args.kit, args.engine, args.lens, args.wheel)
    except Refused as exc:
        print(json.dumps({"error": {"code": exc.code, "message": str(exc)}}), file=sys.stderr)
        return EXIT_REFUSED
    text = json.dumps(document, indent=2) + "\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(text, end="")
    if args.summary:
        with args.summary.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(summary_lines(document)) + "\n")
    return EXIT_FAILED if document["problems"] else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
