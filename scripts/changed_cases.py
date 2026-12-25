"""Cases to verify for a change: the cases it touches, or every case. A requested CI run verifies every case.

python scripts/changed_cases.py --event pull_request BASE HEAD
python scripts/changed_cases.py --event push BASE HEAD

A pull request and a push select alike: every case directory with a file changed by
``git diff BASE...HEAD`` (a deleted case is not selected), or every case when the change touches a file that
``cases verify`` or this selection depends on (EVERY_CASE). A change that cannot be listed (a push without BASE and
HEAD, an all-zero BASE, or a commit ``git diff`` does not know) selects every case. Writes
``all=true|false``, ``cases=name name ...`` and ``tree=SHA`` (the checked-out tree) to $GITHUB_OUTPUT when set, and
prints one compact JSON document.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import subprocess

ROOT = Path(__file__).resolve().parents[1]
# A change to any of these files can change the result of `cases verify` for every case, or which cases CI verifies:
# the selection (this file and ci_plan.py, which computes it in CI) and the step summary, the engine engine_gate.py
# selects, the environment and catalog store check_alignment.py builds for the step (with the default requirements),
# the command path `python -m os_optics_kit cases verify` takes to its exit code (__main__.py, __init__.py,
# _version.py, cli.py) and the modules cases.py imports, directly or through another of them (modulator_place.py,
# modulator.py and workflow_common.py regenerate the modulator pattern files a case binds, which pattern_files.py
# resolves; workflow_common.py imports result_summary.py (which checks design_scope.py before reading a run, and finds
# the results of one configuration with run_configurations.py) and _filelock.py; _output.py prints the results;
# _tempdir.py makes the folders cases.py and modulator_place.py write in; cli.py
# runs _mplconfig.py before every command).
EVERY_CASE = frozenset({
    "baseline.json",
    "pyproject.toml",
    "alignment-checks.json",
    ".github/workflows/ci.yml",
    "scripts/changed_cases.py",
    "scripts/ci_plan.py",
    "scripts/verified_tree.py",
    "scripts/check_alignment.py",
    "scripts/engine_gate.py",
    "scripts/requirements-alignment.txt",
    "tools/os_optics_kit/__init__.py",
    "tools/os_optics_kit/__main__.py",
    "tools/os_optics_kit/_version.py",
    "tools/os_optics_kit/cli.py",
    "tools/os_optics_kit/cases.py",
    "tools/os_optics_kit/case_taxonomy.py",
    "tools/os_optics_kit/_engine.py",
    "tools/os_optics_kit/_frontmatter.py",
    "tools/os_optics_kit/_output.py",
    "tools/os_optics_kit/_resources.py",
    "tools/os_optics_kit/modulator_place.py",
    "tools/os_optics_kit/modulator.py",
    "tools/os_optics_kit/pattern_files.py",
    "tools/os_optics_kit/workflow_common.py",
    "tools/os_optics_kit/result_summary.py",
    "tools/os_optics_kit/run_configurations.py",
    "tools/os_optics_kit/design_scope.py",
    "tools/os_optics_kit/_filelock.py",
    "tools/os_optics_kit/_tempdir.py",
    "tools/os_optics_kit/_mplconfig.py",
})
EVENTS = ("pull_request", "push")


def select_cases(paths: list[str] | None, existing: set[str], *, event: str = "pull_request") -> dict:
    """The cases to verify for ``event``, given the changed ``paths`` (None: unknown) and the existing cases.

    Every event selects by ``paths`` alike; ``event`` is only validated.
    """
    if event not in EVENTS:
        raise ValueError(f"unknown event {event!r}; expected one of {', '.join(EVENTS)}")
    if paths is None or any(path in EVERY_CASE for path in paths):
        return {"all": True, "cases": sorted(existing)}
    names = set()
    for path in paths:
        parts = PurePosixPath(path).parts
        if len(parts) >= 3 and parts[0] == "cases" and parts[1] in existing:
            names.add(parts[1])
    return {"all": False, "cases": sorted(names)}


def existing_cases(root: Path) -> set[str]:
    cases = root / "cases"
    return {path.name for path in cases.iterdir() if path.is_dir() and (path / "CASE.md").is_file()} \
        if cases.is_dir() else set()


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True, text=True).stdout


def _changed_paths(base: str, head: str) -> list[str]:
    # --no-renames: a file moved out of a case also selects the case it left.
    return [path for path in _git("diff", "--name-only", "--no-renames", "-z", f"{base}...{head}").split("\0") if path]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--event", choices=EVENTS, default="pull_request")
    parser.add_argument("base", nargs="?", help="base commit (the pull request base, or the commit before a push)")
    parser.add_argument("head", nargs="?", help="head commit")
    args = parser.parse_args(argv)
    paths: list[str] | None
    if args.event == "pull_request":
        if not (args.base and args.head):
            parser.error("a pull request needs BASE and HEAD")
        paths = _changed_paths(args.base, args.head)
    elif not (args.base and args.head) or set(args.base) == {"0"}:
        paths = None  # a new branch or no base: the change cannot be listed
    else:
        try:
            paths = _changed_paths(args.base, args.head)
        except subprocess.CalledProcessError:
            paths = None  # a commit git does not know (a force-push, a shallow clone)
    result = select_cases(paths, existing_cases(ROOT), event=args.event)
    result["tree"] = _git("rev-parse", "HEAD^{tree}").strip()
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"all={'true' if result['all'] else 'false'}\ncases={' '.join(result['cases'])}\n"
                         f"tree={result['tree']}\n")
    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
