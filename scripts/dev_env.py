"""Development environment: this Kit with the Engine (and Lens) source you choose, whatever version they state.

python scripts/dev_env.py --engine ../os-optics --out run-dev              # that checkout's commit
python scripts/dev_env.py --engine main --out run-dev                      # a branch, tag or full commit id on GitHub
python scripts/dev_env.py --engine ../os-optics@BRANCH --lens main --out run-dev
python scripts/dev_env.py --sources sources.json --out run-dev             # the sources and wheels another tool chose
python scripts/dev_env.py --engine main --out run-dev --wheel-only         # only the wheels
python scripts/dev_env.py --engine ../os-optics --working-tree --out run-dev   # with uncommitted changes

Nothing here changes a tracked file, a version or baseline.json, and nothing here is a release check. Each source is
copied from its commit into a temporary folder and built there with the version ``X.Y.Z+git.COMMIT`` (``.dTREE`` added
for uncommitted changes, which are taken only with ``--working-tree``). The Kit's published range ``os-optics>=A,<B``
stays in the Kit wheel when it admits the Engine; otherwise the copy requires exactly that Engine
(``os-optics==VERSION``), so pip resolves and checks the installation as usual and the Kit accepts that one Engine.
The Kit's version then names it too (``X.Y.Z+git.COMMIT.engine.VERSION``, with ``.`` for the ``+`` of that version):
wheels of one commit that require different Engines have different versions and file names.

The environment (``OUT/venv``, or ``--venv DIR``, which may be an earlier one) must hold exactly the selected wheels
and pass ``pip check``. A source that cannot be read and a wheel that differs from its recorded SHA-256 are refused;
a published package never takes their place.

``--sources`` reads JSON ``{"commits": {NAME: {"repo", "commit", "path", "local_edits", "tree"} or COMMIT},
"builds": {NAME: {"commit", "sha256", "path"}}}``: a build with a ``path`` is installed as it is, otherwise the
commit is built. ``--lens`` without a source takes Lens from it. Its ``os-optics-kit`` commit is used unless
``--revision`` or ``--working-tree`` says otherwise.

CI builds the pair for its Engine jobs with ``--stated-versions``: no ``+git.COMMIT``, so the tests and the case format
see release versions, and the commits and SHA-256 alone identify the builds. ``--sdist`` adds the Kit's source archive,
built from the same copy as its wheel.

Prints one JSON document in the same form, with the environment, and writes it to ``OUT/os-optics-kit.build.json``.
Exit 0 when all of it holds, 1 when a build, the installation or a check of it fails, 4 when an input is refused (JSON
error on stderr). Needs git, pip and the package index for third-party packages, and `build` for --sdist; standard
library only.
"""

from __future__ import annotations

import argparse
from email.parser import HeaderParser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile

try:
    from scripts import engine_gate, mains_provenance
except ImportError:  # run as a script: scripts/ is on sys.path
    import engine_gate
    import mains_provenance
Refused = mains_provenance.Refused

ROOT = Path(__file__).resolve().parents[1]
KIT, ENGINE, LENS = "os-optics-kit", "os-optics", "os-optics-lens"
REPO = "https://github.com/JunLin615/{}.git"
RECORD = f"{KIT}.build.json"
#: the files that state each version, and the line that does
VERSION_FILES = {KIT: ("tools/os_optics_kit/_version.py", "skills.json", "cases.json"),
                 ENGINE: ("src/os_optics/_version.py",), LENS: ("pyproject.toml", "src/os_optics_lens/__init__.py")}
VERSION_LINE = re.compile(r"^(?P<lead>(?:__version__|version) = |  \"kit_version\": )\"(?P<version>[^\"]+)\"", re.M)
ENGINE_RANGE = re.compile(r"\"os-optics(?P<range>[<>=!~][^\"]*)\"")
COMMIT = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")


class Failed(Exception):
    """A build, an installation or a check of it did not succeed."""


def run(argv: list, what: str, env: dict | None = None) -> str:
    """stdout of a command; ``Failed`` with the end of its output otherwise."""
    done = subprocess.run([str(item) for item in argv], capture_output=True, text=True, check=False, env=env)
    if done.returncode != 0:
        raise Failed(f"{what} failed (exit {done.returncode}):\n{(done.stdout + done.stderr).strip()[-3000:]}")
    return done.stdout


def clean_env() -> dict:
    """The environment for pip and the interpreters: nothing outside the new environment is importable."""
    return {**{key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}},
            "PYTHONNOUSERSITE": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}


# ------------------------------------------------------------------------------------------------ sources

class Source:
    """One selected source: the Git tree to build and where it came from (``record``, an entry of ``commits``)."""

    def __init__(self, name: str, repository: Path, tree: str, record: dict, env: dict | None = None):
        self.name, self.repository, self.tree, self.record, self.env = name, repository, tree, record, env

    def suffix(self) -> str:
        """The local version, in the normal form a wheel is named with: an all-digit part is a number (PEP 440)."""
        commit = self.record["commit"][:7]
        edits = f".d{self.record['tree'][:7]}" if self.record.get("local_edits") else ""
        return f"+git.{int(commit) if commit.isdecimal() else commit}{edits}"

    def copy(self, folder: Path) -> Path:
        """The source's files in a new folder, checked to be this component."""
        packed = folder.with_suffix(".tar")
        run(["git", "-C", self.repository, "archive", "--format=tar", "-o", packed, self.tree],
            f"git archive of {self.name}", self.env)
        with tarfile.open(packed) as archive:
            archive.extractall(folder, filter="data")
        packed.unlink()
        try:
            stated = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))["project"]["name"]
        except (OSError, ValueError, KeyError) as exc:
            raise Refused("SOURCE_UNKNOWN", f"the selected source is not {self.name}: no readable pyproject.toml "
                                            f"({exc})") from None
        if stated != self.name:
            raise Refused("SOURCE_UNKNOWN", f"the selected source is {stated}, not {self.name}")
        return folder


def at_commit(name: str, repository: Path, revision: str, record: dict) -> Source:
    """The source at a revision that ``repository`` holds; its working tree is not read."""
    if not repository.is_dir():
        raise Refused("CHECKOUT_MISSING", f"{name}: {repository} is not a directory")
    try:
        commit = mains_provenance.git(repository, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}")
    except Refused:
        raise Refused("REVISION_UNKNOWN", f"{name}: {repository} has no commit {revision}") from None
    return Source(name, repository, commit, {"repo": REPO.format(name), **record, "commit": commit})


def edited(name: str, checkout: Path, scratch: Path) -> Source:
    """The working tree of a checkout as a Git tree, written with an index and objects of our own, so the
    checkout's repository is only read. ``local_edits`` is empty when the tree is HEAD's."""
    head = at_commit(name, checkout, "HEAD", {"from": "checkout", "path": str(checkout)})
    objects = scratch / f"{name}-objects"
    objects.mkdir()
    env = {**os.environ, "GIT_INDEX_FILE": str(scratch / f"{name}-index"), "GIT_OBJECT_DIRECTORY": str(objects),
           "GIT_ALTERNATE_OBJECT_DIRECTORIES": mains_provenance.git(
               checkout, "rev-parse", "--path-format=absolute", "--git-path", "objects")}

    def git(*args: str) -> str:
        return run(["git", "-C", checkout, *args], f"git {args[0]} in {checkout}", env)

    git("read-tree", "HEAD")
    git("add", "--all")
    tree = git("write-tree").strip()
    names = [item for item in git("diff-tree", "-r", "-z", "--name-only", "HEAD", tree).split("\0") if item]
    return Source(name, checkout, tree, {**head.record, "tree": tree, "local_edits": names}, env)


def from_checkout(name: str, checkout: Path, working_tree: bool, scratch: Path) -> Source:
    """A checkout's commit; with uncommitted changes only when ``working_tree`` asks for them."""
    source = edited(name, checkout, scratch)
    names = source.record["local_edits"]
    if not names:
        return at_commit(name, checkout, "HEAD", {"from": "checkout", "path": str(checkout)})
    if not working_tree:
        shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        raise Refused("LOCAL_EDITS", f"{name}: {checkout} has uncommitted changes ({shown}); take them with "
                                     "--working-tree, or name a commit (PATH@REVISION; for the Kit --revision)")
    return source


def fetched(name: str, repo: str, revision: str, scratch: Path) -> Source:
    """A revision fetched from a repository into a temporary clone."""
    clone = scratch / f"{name}-clone"
    run(["git", "init", "-q", "--bare", clone], "git init")
    done = subprocess.run(["git", "-C", str(clone), "fetch", "-q", "--depth", "1", "--", repo, revision],
                          capture_output=True, text=True, check=False, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if done.returncode != 0:
        raise Refused("REVISION_UNKNOWN", f"{name}: {revision!r} is neither a local checkout nor a branch, tag or "
                                          f"full commit id that {repo} serves: {done.stderr.strip()[-500:]}")
    return at_commit(name, clone, "FETCH_HEAD", {"repo": repo, "from": revision})


def named(name: str, text: str, working_tree: bool, scratch: Path) -> Source:
    """``--engine`` / ``--lens``: a checkout, PATH@REVISION, or a revision of the component's GitHub repository."""
    if Path(text).is_dir():
        return from_checkout(name, Path(text).resolve(), working_tree, scratch)
    path, at, revision = text.rpartition("@")
    if at and Path(path).is_dir():
        return at_commit(name, Path(path).resolve(), revision, {"from": revision, "path": str(Path(path).resolve())})
    return fetched(name, REPO.format(name), text, scratch)


def listed(name: str, document: dict, scratch: Path) -> Source:
    """The source of a component from the ``commits`` of a ``--sources`` file."""
    entry = (document.get("commits") or {}).get(name)
    entry = {"commit": entry} if isinstance(entry, str) else entry
    if not isinstance(entry, dict):
        raise Refused("SOURCE_MISSING", f"--sources names no {name}")
    commit, path = entry.get("commit"), entry.get("path")
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise Refused("SOURCES_INVALID", f"{name}: commit {commit!r} is not a full commit id")
    if entry.get("local_edits"):
        if not path:
            raise Refused("SOURCES_INVALID", f"{name}: local_edits without the path of the checkout")
        source = edited(name, Path(path), scratch)
        if (source.record["commit"], source.tree) != (commit, entry.get("tree")):
            raise Refused("SOURCE_CHANGED", f"{name}: {path} changed since --sources was written")
        return source
    if path:
        return at_commit(name, Path(path), commit, {"repo": entry.get("repo") or REPO.format(name),
                                                    "from": entry.get("from") or "sources", "path": str(path)})
    return fetched(name, entry.get("repo") or REPO.format(name), commit, scratch)


# ------------------------------------------------------------------------------------------------ wheels

def metadata(wheel: Path) -> tuple[str, str, list[str]]:
    """Name, version and requirements of a wheel, as pip reads them."""
    try:
        with zipfile.ZipFile(wheel) as archive:
            member = next(item for item in archive.namelist() if item.endswith(".dist-info/METADATA"))
            fields = HeaderParser().parsestr(archive.read(member).decode("utf-8"))
    except (OSError, zipfile.BadZipFile, StopIteration) as exc:
        raise Refused("WHEEL_INVALID", f"{wheel.name}: {type(exc).__name__}: {exc}") from None
    return fields["Name"], fields["Version"], fields.get_all("Requires-Dist") or []


def described(name: str, wheel: Path, commit: str | None) -> dict:
    """An entry of ``builds``."""
    stated, version, _requires = metadata(wheel)
    if stated != name:
        raise Refused("WHEEL_UNKNOWN", f"{wheel.name} is a wheel of {stated}, not {name}")
    return {"commit": commit, "version": version, "wheel": wheel.name, "sha256": mains_provenance.sha256(wheel),
            "path": str(wheel)}


def provided(name: str, document: dict, folder: Path) -> dict | None:
    """The wheel a ``--sources`` file gives for a component, checked against its SHA-256; None without one."""
    entry = (document.get("builds") or {}).get(name)
    if not isinstance(entry, dict) or not entry.get("path"):
        return None
    path = Path(os.path.abspath(folder / entry["path"]))
    if not path.is_file():
        raise Refused("WHEEL_MISSING", f"{name}: {path} is not a file")
    if not SHA256.fullmatch(str(entry.get("sha256"))):
        raise Refused("SOURCES_INVALID", f"{name}: the build of --sources has no SHA-256")
    if mains_provenance.sha256(path) != entry["sha256"]:
        raise Refused("WHEEL_CHANGED", f"{name}: {path.name} does not have the SHA-256 {entry['sha256']} of --sources")
    commit = entry.get("commit")
    source = (document.get("commits") or {}).get(name, commit)
    source = source.get("commit") if isinstance(source, dict) else source
    if not COMMIT.fullmatch(str(commit)) or source != commit:
        raise Refused("SOURCES_INVALID", f"{name}: --sources gives a wheel of commit {commit} for commit {source}")
    return described(name, path, commit)


def normal_version(text: str) -> str:
    """A version in its normal form (PEP 440), the one a wheel is named with; refused when it is no version."""
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError:  # pip vendors packaging
        from pip._vendor.packaging.version import InvalidVersion, Version  # type: ignore[no-redef]
    try:
        return str(Version(text))
    except InvalidVersion:
        raise Refused("VERSION_INVALID", f"--version {text!r} is not a version (PEP 440)") from None


def set_version(name: str, folder: Path, suffix: str, version: str | None = None) -> None:
    """State the build's version in a copy: the source's version and ``suffix``, or ``version`` instead of both."""
    for relative in VERSION_FILES[name]:
        path = folder / relative
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        text, count = VERSION_LINE.subn(lambda m: f'{m["lead"]}"{version or m["version"] + suffix}"', text)
        if count != 1:
            raise Refused("VERSION_UNREADABLE", f"{name}: {relative} states {count or 'no'} versions")
        path.write_text(text, encoding="utf-8", newline="\n")


def require_engine(folder: Path, engine_version: str) -> dict:
    """Make the Kit copy's Engine requirement admit ``engine_version``: the published range when it does, else
    exactly that version. Returns what the source declares and what the wheel states."""
    path = folder / "pyproject.toml"
    text = path.read_text(encoding="utf-8")
    ranges = ENGINE_RANGE.findall(text)
    if len(ranges) != 1:
        raise Refused("REQUIREMENT_UNREADABLE", f"pyproject.toml states {len(ranges)} os-optics requirements")
    declared = built = ENGINE + ranges[0]
    if not engine_gate._specifier_set(ranges[0]).contains(engine_version, prereleases=True):
        built = f"{ENGINE}=={engine_version}"
        path.write_text(ENGINE_RANGE.sub(f'"{built}"', text), encoding="utf-8", newline="\n")
    return {"declared": declared, "built": built}


def build(name: str, folder: Path, out: Path, commit: str) -> dict:
    """Build a copy's wheel into ``out``."""
    fresh = folder.parent / f"{name}-wheel"
    run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", fresh, folder], f"the {name} build",
        clean_env())
    wheels = list(fresh.glob("*.whl"))
    if len(wheels) != 1:
        raise Failed(f"the {name} build made {len(wheels)} wheels")
    return described(name, Path(shutil.copy2(wheels[0], out)), commit)


def build_sdist(folder: Path, out: Path) -> dict:
    """Build the Kit copy's source archive into ``out``."""
    fresh = folder.parent / f"{KIT}-sdist"
    run([sys.executable, "-m", "build", "--sdist", "--outdir", fresh, folder], f"the {KIT} source archive", clean_env())
    archive, = fresh.iterdir()
    shutil.copy2(archive, out)
    return {"file": archive.name, "sha256": mains_provenance.sha256(archive)}


# ------------------------------------------------------------------------------------------------ environment

VERIFY = """
import json, sys
sys.path.insert(0, sys.argv[1])
import mains_provenance as mains
wheels = [mains.wheel(mains.Path(path)) for path in sys.argv[2:]]
problems = [problem for item in wheels for problem in mains.problems_of(item, mains.installed(item["distribution"]))]
import os_optics, os_optics_kit
print(json.dumps(problems))
"""


def install(venv: Path, wheels: list[str]) -> dict:
    """Install the wheels together into ``venv`` with pip's own resolution, then check what it holds."""
    env = clean_env()
    if venv.exists() and any(venv.iterdir()) and not (venv / "pyvenv.cfg").is_file():
        raise Refused("VENV_INVALID", f"{venv} is neither empty nor a virtual environment")
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        run([sys.executable, "-m", "venv", venv], "creating the environment", env)
    # An earlier selection does not stay, whatever its version.
    run([python, "-m", "pip", "uninstall", "--yes", KIT, ENGINE, LENS], "pip uninstall", env)
    run([python, "-m", "pip", "install", *wheels], "pip install", env)
    run([python, "-m", "pip", "check"], "pip check", env)
    problems = json.loads(run([python, "-c", VERIFY, Path(mains_provenance.__file__).parent, *wheels],
                              "importing the installed packages", env))
    if problems:
        raise Failed("the environment does not hold the selected wheels: " + "; ".join(problems))
    return {"python": str(python), "pip_check": "ok"}


# ------------------------------------------------------------------------------------------------ command

def read_sources(path: Path) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refused("SOURCES_INVALID", f"{path}: {exc}") from None
    if not isinstance(document, dict):
        raise Refused("SOURCES_INVALID", f"{path}: expected a JSON object")
    return document


def kit_source(args: argparse.Namespace, document: dict, scratch: Path) -> Source:
    if args.revision:
        return at_commit(KIT, ROOT, args.revision, {"from": args.revision, "path": str(ROOT)})
    if not args.working_tree and KIT in (document.get("commits") or {}):
        return listed(KIT, document, scratch)
    return from_checkout(KIT, ROOT, args.working_tree, scratch)


def develop(args: argparse.Namespace, scratch: Path) -> dict:
    version = normal_version(args.version) if args.version is not None else None
    document = read_sources(args.sources) if args.sources else {}
    commits: dict[str, dict] = {}
    builds: dict[str, dict] = {}
    # Every source is selected and read before the first build.
    sources = {KIT: kit_source(args, document, scratch)}
    for name, text in ((ENGINE, args.engine), (LENS, args.lens)):
        if name == LENS and text is None:
            continue
        wheel = None if text else provided(name, document, args.sources.parent)
        if wheel:
            entry = (document.get("commits") or {}).get(name)
            commits[name] = entry if isinstance(entry, dict) else {"repo": REPO.format(name), "commit": wheel["commit"]}
            builds[name] = wheel
        else:
            sources[name] = named(name, text, args.working_tree, scratch) if text else listed(name, document, scratch)
    folders = {name: source.copy(scratch / name) for name, source in sources.items()}

    def suffix(name: str) -> str:
        return "" if args.stated_versions else sources[name].suffix()

    def make(name: str) -> dict:
        commits[name] = sources[name].record
        return build(name, folders[name], args.out, sources[name].record["commit"])

    for name in sources:
        if name != KIT:
            set_version(name, folders[name], suffix(name))
            builds[name] = make(name)
    requirement = require_engine(folders[KIT], builds[ENGINE]["version"])
    kit_suffix = suffix(KIT)
    if kit_suffix and requirement["built"] != requirement["declared"]:
        kit_suffix += ".engine." + re.sub(r"[^0-9a-z]+", ".", builds[ENGINE]["version"])
    set_version(KIT, folders[KIT], kit_suffix, version)
    builds[KIT] = {**make(KIT), "requirement": requirement}
    if args.sdist:
        builds[KIT]["sdist"] = build_sdist(folders[KIT], args.out)

    result: dict = {"commits": commits, "builds": builds}
    if not args.wheel_only:
        result["environment"] = install(args.venv or args.out / "venv", [item["path"] for item in builds.values()])
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine", metavar="SOURCE", help="the os-optics source: a checkout, PATH@REVISION, or a "
                        "branch, tag or full commit id of its GitHub repository")
    parser.add_argument("--lens", metavar="SOURCE", nargs="?", const="",
                        help="also install os-optics-lens from this source (without SOURCE: the one --sources names)")
    parser.add_argument("--sources", type=Path, help="JSON file with the selected commits and wheels")
    parser.add_argument("--out", type=Path, required=True, help="folder for the wheels, the record and the environment")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--venv", type=Path, help="the environment to create or update (default: OUT/venv)")
    where.add_argument("--wheel-only", action="store_true", help="build the wheels, install nothing")
    parser.add_argument("--sdist", action="store_true", help="also build the Kit's source archive")
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--revision", help="the Kit commit to build (default: HEAD of this checkout)")
    what.add_argument("--working-tree", action="store_true",
                      help="take the uncommitted changes of this checkout and of those --engine and --lens name")
    named = parser.add_mutually_exclusive_group()
    named.add_argument("--version", help="the Kit wheel's whole version, instead of X.Y.Z+git.COMMIT"
                       "[.engine.VERSION]")
    named.add_argument("--stated-versions", action="store_true", help="build with the versions the sources state")
    args = parser.parse_args(argv)
    if args.stated_versions and args.working_tree:
        parser.error("--stated-versions cannot name uncommitted changes; leave out --working-tree")
    if not args.engine and not args.sources:
        parser.error("name the Engine source with --engine or --sources")
    if args.lens == "" and not args.sources:
        parser.error("--lens without a source needs --sources")
    args.out = Path(os.path.abspath(args.out))
    args.venv = Path(os.path.abspath(args.venv)) if args.venv else None
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        record = args.out / RECORD
        if not (args.sources and record.exists() and record.samefile(args.sources)):
            record.unlink(missing_ok=True)  # a run that fails leaves no earlier record, except the one it was given
        with tempfile.TemporaryDirectory(prefix="kit-dev-") as scratch:
            document = develop(args, Path(scratch))
    except (Refused, Failed) as exc:
        code = getattr(exc, "code", "DEV_ENV_FAILED")
        print(json.dumps({"error": {"code": code, "message": str(exc)}}), file=sys.stderr)
        return 4 if isinstance(exc, Refused) else 1
    text = json.dumps(document, indent=2) + "\n"
    record.write_text(text, encoding="utf-8", newline="\n")
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
