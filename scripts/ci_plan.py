"""CI plan: which jobs of .github/workflows/ci.yml a change selects, and whether a run is accepted.

python scripts/ci_plan.py plan --event pull_request BASE HEAD    # the "Plan checks" job (also push)
python scripts/ci_plan.py paths [--base REV] PATH [PATH ...]      # the plan for changed paths (vs HEAD), as JSON
python scripts/ci_plan.py pytest-args --group N [--files all|"tests/test_a.py tests/test_b.py"]
python scripts/ci_plan.py pytest-args --files "tests/test_a.py tests/test_b.py"   # exactly these files (Windows job)
python scripts/ci_plan.py codeql --language python|actions --event EVENT BASE HEAD
python scripts/ci_plan.py result                                  # the "CI result" job: NEEDS and RUN from the env

``plan`` lists the files ``git diff --name-only --no-renames BASE...HEAD`` changes (a moved file counts on both
sides, a deleted file too) and selects the jobs that read them (CONTRIBUTING.md, "Choose the checks"): a file's
consumers are the tests, alignment checks and jobs that name it, the commands that import a changed Kit module, and
the cases `cases verify` checks. Ordinary prose selects no job. A file no rule knows, a shared input (the Engine
baseline, pyproject.toml, the CI definition) and a change that cannot be listed (no base, an unknown base commit)
select every job and every case. Writes ``python``, ``newest``, ``run`` (job key -> true/false, JSON), ``test_groups``,
``test_files``, ``windows_files``, ``cases_all``, ``cases`` and ``tree``, with ``appearance_only`` to $GITHUB_OUTPUT
and the reasons to $GITHUB_STEP_SUMMARY.

``result`` accepts the run only when "Plan checks" succeeded and every job the plan selected succeeded: a selected job
that is missing, skipped, cancelled or failed fails it, and so does any job that failed. Standard library only: the
plan and result jobs use the runner's Python without installing anything.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
from collections import Counter
import sys

try:
    from scripts.changed_cases import EVERY_CASE, existing_cases, select_cases
except ImportError:  # run as a script: scripts/ is on sys.path
    from changed_cases import EVERY_CASE, existing_cases, select_cases  # type: ignore[no-redef]

ROOT = Path(__file__).resolve().parents[1]
EVENTS = ("pull_request", "push")
PACKAGE = "tools/os_optics_kit/"
LIVE_APPEARANCE = PACKAGE + "viewer/assets/live-appearance.json"
LIVE_INSTRUMENTS = PACKAGE + "viewer/assets/live-instruments.json"
LIVE_PROFILES = frozenset({LIVE_APPEARANCE, LIVE_INSTRUMENTS})

# Plan keys and the ci.yml jobs each runs. "engine" is the gate plus the one Engine every Engine job installs.
JOBS = {
    "lint": ("ruff",),
    "types": ("mypy",),
    "unit": ("tests",),
    "repository": ("repository",),
    "package": ("package",),
    "engine": ("engine-gate", "engine"),
    "tests": ("engine-tests",),
    "windows": ("engine-windows",),
    "tools": ("engine-tools",),
    "cases": ("engine-cases",),
    "browser": ("engine-browser",),
    "dist": ("engine-dist",),
    "mains": ("development-mains",),
}
ENGINE_JOBS = frozenset({"tests", "windows", "tools", "cases", "browser", "dist"})

# The installed-Engine test suite runs in len(TEST_GROUPS) + 1 jobs: one per tuple and a last group with every other
# test file, so each test runs in exactly one group; a new test file joins the last group. An entry FILE::CLASS runs
# that class there and the rest of the file in the group that lists the file (else the last group). Assigned from the
# hosted durations of run 47382214806 (Engine 0.15): RayFansOfARealLensTurnedAboutItsAxis is 117 s of the 604 s of
# test_ray_fans_engine.py, which a whole-file split could not shorten; about 486 s, 440 s and 506 s. The design-tree
# stress (8 processes x 300 commits, an estimated 1-3 min, not yet measured on a hosted runner) joins the shortest.
TEST_GROUPS: tuple[tuple[str, ...], ...] = (
    ("tests/test_ray_fans_engine.py",),
    (
        "tests/test_field_aberrations_refractive_engine.py",
        "tests/test_field_aberrations_known_mapping_engine.py",
        "tests/test_ray_fans_engine.py::RayFansOfARealLensTurnedAboutItsAxis",
        "tests/test_tree_stress.py",
    ),
)
# The browser job runs these with Chrome, the MP4 encoder and the CJK font required; no test group runs them (there they
# would only skip). Every tests/*_browser.py file belongs here, and the job's pytest steps name each of them.
BROWSER_TESTS = frozenset({
    "tests/test_figure_browser.py",
    "tests/test_figure_output_browser.py",
    "tests/test_render_browser.py",
    "tests/test_viewer_browser.py",
    "tests/test_viewer_classic_theme_browser.py",
    "tests/test_live_workspace_browser.py",
    "tests/test_live_scope_browser.py",
    "tests/test_live_design_scope_browser.py",
    "tests/test_live_requirement_page_browser.py",
    "tests/test_live_history_browser.py",
    "tests/test_live_path_reveal_browser.py",
    "tests/test_live_instruments_browser.py",
    "tests/test_viewer_inspect_browser.py",
    "tests/test_present.py",
    "tests/test_present_gallery.py",
    "tests/test_present_compose.py",
    "tests/test_present_animate.py",
})
# The Windows job runs these (pytest file patterns) with the selected Engine whenever the plan selects one of them,
# with or without a test that needs the Engine: the design tree's file locks, atomic replaces, crash recovery and
# multi-process stress behave differently on Windows. Linux runs them in the unit job and the Engine test groups.
WINDOWS_TESTS = ("tests/test_tree_*.py",)
# Other inputs of the browser job: the presentation demo copies this case and runs these commands.
BROWSER_INPUTS = ("cases/beam-expander/",)
BROWSER_COMMANDS = ("edit", "sweep", "present", "view", "figure")
# The distribution job traces prescriptions through these commands of both installed distributions and screens the
# imported Project with the packaged DFX profile.
DIST_COMMANDS = ("import-prescription", "summary", "dfx")
# Development mains: the lens starting-point example (scripts/lens_workflow_smoke.py) and tests/test_lens_workflow.py.
MAINS_COMMANDS = ("field-points", "edit")
MAINS_INPUTS = (
    "scripts/lens_workflow_smoke.py",
    "scripts/mains_provenance.py",
    "tests/test_lens_workflow.py",
    "skills/optical-design/workflows/lens-starting-point.md",
    "skills/optical-design/workflows/lens-starting-point/",
)
# A test file that names one of these has tests that skip in the unit job (no Engine, catalog, Lens, NumPy, SciPy or
# Matplotlib there); the Engine jobs install them. A file without one passes completely in the unit job.
ENGINE_MARKERS = re.compile(
    r"\bHAS_(?:ENGINE|NUMPY|SCIPY|MATPLOTLIB|LENS|PIL)\w*|\brequires_(?:engine|numpy|scipy|matplotlib|lens)\w*"
    r"|ENGINE_MISSING|engine_supported|catalog_available|importorskip"
    r"|find_spec\(\s*['\"](?:os_optics(?!_kit)|numpy|scipy|matplotlib|PIL|imageio)"
    r"|\b(?:import|from) (?:os_optics(?!_kit)|numpy|scipy|matplotlib)\b")
# Kit modules loaded by a name no import states (importlib): a change to one runs every consumer.
DYNAMIC: frozenset[str] = frozenset()
# Tests that read every case (or the case index) rather than one case by name.
CASE_READERS = (
    "tests/test_cases.py", "tests/test_case_images.py", "tests/test_case_tables.py",
    "tests/test_workflow_examples.py", "tests/test_modulator_place.py", "tests/test_repo_checks.py",
)
# Tests that read every skill page.
SKILL_READERS = (
    "tests/test_skills.py", "tests/test_skill_routing.py", "tests/test_cli.py", "tests/test_contrib.py",
    "tests/test_modulator_place.py", "tests/test_guidance.py",
)

# A change to one of these reaches every job.
SHARED = frozenset({
    "pyproject.toml", ".gitattributes", ".github/workflows/ci.yml", "scripts/ci_plan.py",
    "scripts/changed_cases.py",  # the planner imports it
})
# The alignment runner and what it installs: every job that builds the runner's environment.
RUNNER = frozenset({"alignment-checks.json", "scripts/check_alignment.py", "scripts/requirements-alignment.txt"})
# Repository scripts and the jobs that run them (their tests are found by name).
SCRIPT_JOBS = {
    "scripts/check_repo.py": ("repository",),
    "scripts/case_tables.py": ("repository",),
    "scripts/check_dist.py": ("package",),
    "scripts/check_prescription_dist.py": ("dist",),
    "scripts/report_alignment.py": ("tools",),
    "scripts/engine_gate.py": tuple(sorted(ENGINE_JOBS)),
    "scripts/changed_cases.py": ("cases",),
    "scripts/verified_tree.py": ("cases",),
    "scripts/lens_workflow_smoke.py": ("mains",),
    "scripts/mains_provenance.py": ("mains",),
}
# Ordinary prose and files no check reads: no job.
PROSE = frozenset({
    "README.md", "README.zh-CN.md", "CONTRIBUTING.md", "CHANGELOG.md", "CODE_OF_CONDUCT.md", "SECURITY.md",
    ".github/pull_request_template.md", ".github/CODEOWNERS", ".github/dependabot.yml",
})
PROSE_DIRS = ("docs/", ".github/ISSUE_TEMPLATE/")
# Data under docs/ that tests read (published schemas and a fixture workspace, any extension or none): its Markdown is
# prose; every other file selects the tests that name the directory (directly or through a helper they import).
DOC_DATA = {"docs/design-tree/": "design-tree"}
DOC_DATA_FIXTURES = ("docs/design-tree/fixture/",)
# Documents with a runnable example, and the test that runs it.
DOC_EXAMPLES = {
    "docs/en/studies.md": "tests/test_docs_examples.py",
    "docs/zh-CN/studies.md": "tests/test_docs_examples.py",
}
# A changed Markdown code line starting with this command is read by the test that runs such lines with the Engine.
COMMAND_LINES = {"os-optics-kit modulator analyze": "tests/test_modulator_place.py"}
# Documented Kit commands and Python examples (tests/test_documented_commands.py parses and compiles every one) and
# install lines (scripts/check_repo.py checks pins and retired names).
KIT_COMMAND = ("os-optics-kit ", "python -m os_optics_kit ")
INSTALL = re.compile(r"\b(?:pip|uv)\b.*\binstall\b|\buv add\b")
# The fields of baseline.json and the jobs that read them when only that field changes (scripts/engine_gate.py
# selects the published Engine when engine.verified_version or catalog moves). Any other change selects every job.
BASELINE_CHECKS = ("unit", "repository", "package")
BASELINE_FIELDS: dict[str, tuple[str, ...]] = {
    "schema": (), "schema_version": (), "kit_version": (), "python": (),
    "engine.distribution": (), "engine.requirement": (), "engine.candidate_version": (),
    "engine.verified_version": ("tests", "tools", "cases", "browser", "dist"),
    "catalog": ("tools", "cases", "browser"),
}


class Plan:
    """The jobs, Engine test files and cases a set of changed paths selects, with one reason per job."""

    def __init__(self):
        self.jobs: dict[str, str] = {}
        self.tests: set[str] | None = set()  # None: every test file
        self.cases_all = False
        self.appearance_only = False
        self.reasons_cases: list[str] = []

    def add(self, key: str, reason: str) -> None:
        self.jobs.setdefault(key, reason)

    def add_tests(self, files, reason: str) -> None:
        files = set(files)
        if not files:
            return
        if self.tests is not None:
            self.tests |= files
        self.add("tests", reason)

    def all_tests(self, reason: str) -> None:
        self.tests = None
        self.add("tests", reason)

    def everything(self, reason: str) -> None:
        self.appearance_only = False
        for key in JOBS:
            self.add(key, reason)
        self.all_tests(reason)
        self.cases_all = True


class Repository:
    """Read-only facts of the checkout the plan needs: test files and their text, checks, imports, commands."""

    def __init__(self, root: Path = ROOT):
        self.root = root
        self._texts: dict[str, str] = {}
        self._graph: dict[str, set[str]] | None = None
        self._closures: dict[tuple, set[str]] = {}
        self._python: list[str] | None = None
        self._checks: set[str] | None = None
        self._import_cache: dict[str, set[str]] = {}
        self._reach: dict[str, set[str]] = {}

    def text(self, rel: str) -> str:
        if rel not in self._texts:
            try:
                self._texts[rel] = (self.root / rel).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                self._texts[rel] = ""
        return self._texts[rel]

    def test_files(self) -> list[str]:
        """Every file pytest collects under tests/ (test_*.py and *_test.py)."""
        tests = self.root / "tests"
        found = {path for pattern in ("test_*.py", "*_test.py") for path in tests.rglob(pattern)
                 if not any(part.startswith(".") or part == "__pycache__" for part in path.relative_to(tests).parts)}
        return sorted(path.relative_to(self.root).as_posix() for path in found)

    def mentions(self, tokens, patterns=()) -> set[str]:
        """Test files whose text holds any of the tokens or matches any of the patterns."""
        tokens = [token for token in tokens if token]
        return {rel for rel in self.test_files()
                if any(token in self.text(rel) for token in tokens)
                or any(pattern.search(self.text(rel)) for pattern in patterns)}

    def readers(self, tokens, patterns=()) -> set[str]:
        """Test files that name any of the tokens or patterns, directly or through a helper module under tests/
        (not a test file, not conftest.py) that names them and that they import or name."""
        found = self.mentions(tokens, patterns)
        tests = set(self.test_files())
        tokens = [token for token in tokens if token]
        for helper in self.python_files():
            if not helper.startswith("tests/") or helper in tests or PurePosixPath(helper).name == "conftest.py":
                continue
            text = self.text(helper)
            if any(token in text for token in tokens) or any(pattern.search(text) for pattern in patterns):
                found |= self.mentions(*_names(helper))
        return found

    def windows_tests(self) -> list[str]:
        """The test files the Windows job runs (WINDOWS_TESTS)."""
        return [rel for rel in self.test_files() if any(PurePosixPath(rel).match(pattern) for pattern in WINDOWS_TESTS)]

    def default_check_argv(self) -> str:
        try:
            checks = json.loads(self.text("alignment-checks.json"))["checks"]
        except (ValueError, KeyError, TypeError):
            return ""
        return "\n".join(" ".join(check.get("argv", [])) for check in checks if not check.get("optional"))

    def commands(self) -> dict[str, str]:
        """cli.COMMANDS: command name -> module, read from the source."""
        try:
            tree = ast.parse(self.text(PACKAGE + "cli.py"))
        except SyntaxError:
            return {}
        for node in ast.walk(tree):
            target = node.target if isinstance(node, ast.AnnAssign) else (
                node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None)
            if isinstance(target, ast.Name) and target.id == "COMMANDS" and isinstance(node.value, ast.Dict):
                try:
                    value = ast.literal_eval(node.value)
                except ValueError:
                    return {}
                return {name: module for name, (module, _summary) in value.items()}
        return {}

    def module_of(self, rel: str) -> str | None:
        """The dotted module (relative to os_optics_kit) a package file belongs to; "" for the package itself."""
        if not rel.startswith(PACKAGE):
            return None
        parts = list(PurePosixPath(rel[len(PACKAGE):]).parts)
        if rel.endswith(".py"):
            parts = parts[:-1] if parts[-1] == "__init__.py" else parts[:-1] + [parts[-1][:-3]]
            return ".".join(parts)
        # A data file belongs to the innermost package that holds it (viewer/assets/viewer.js -> viewer).
        graph = self.graph()
        parts = parts[:-1]
        while parts and ".".join(parts) not in graph:
            parts = parts[:-1]
        return ".".join(parts)

    def readers_of(self, rel: str) -> list[str]:
        """For a data file directly in the package root: the modules whose source names it (empty: unknown)."""
        if rel.endswith(".py") or self.module_of(rel) != "":
            return []
        name = PurePosixPath(rel).name
        return sorted(module for module in self.graph()
                      if name in self.text(PACKAGE + (module.replace(".", "/") + ".py" if module else "__init__.py")))

    def graph(self) -> dict[str, set[str]]:
        """Package-internal imports, module- and function-level: module -> modules it imports (with parents)."""
        if self._graph is not None:
            return self._graph
        graph: dict[str, set[str]] = {}
        for path in sorted((self.root / PACKAGE).rglob("*.py")):
            rel = path.relative_to(self.root).as_posix()
            module = self.module_of(rel)
            assert module is not None
            package = module if path.name == "__init__.py" else module.rpartition(".")[0]
            text = self.text(rel)  # imports, and modules loaded by a name in a string (workers, evaluators)
            graph[module] = self._imports(text, package) | (_named_modules(text) - {module})
        self._graph = graph
        return graph

    def imports_of(self, rel: str) -> set[str]:
        """The Kit modules a file outside the package imports (absolute imports, at any level)."""
        if rel not in self._import_cache:
            self._import_cache[rel] = self._imports(self.text(rel), "")
        return self._import_cache[rel]

    @staticmethod
    def _imports(source: str, package: str) -> set[str]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return set()
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {alias.name[len("os_optics_kit."):] for alias in node.names
                          if alias.name.startswith("os_optics_kit.")}
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = package.split(".") if package else []
                    base = base[:len(base) - (node.level - 1)] if node.level > 1 else base
                    prefix = ".".join(base + ([node.module] if node.module else []))
                elif node.module and (node.module == "os_optics_kit" or node.module.startswith("os_optics_kit.")):
                    prefix = node.module[len("os_optics_kit."):] if node.module != "os_optics_kit" else ""
                else:
                    continue
                if prefix:
                    found.add(prefix)
                found |= {f"{prefix}.{alias.name}" if prefix else alias.name for alias in node.names}
        return found

    def closure(self, roots) -> set[str]:
        """Modules the roots import, transitively, with every parent package."""
        graph = self.graph()
        seen: set[str] = set()
        pending = [root for root in roots if root is not None]
        while pending:
            module = pending.pop()
            parts = module.split(".")
            for size in range(1, len(parts) + 1):
                name = ".".join(parts[:size])
                if name in graph and name not in seen:
                    seen.add(name)
                    pending.extend(graph[name])
        return seen | {""}

    def needs_engine(self, rel: str) -> bool:
        """Does the test file hold a test that needs the Engine or the catalog (it skips without them)?"""
        return bool(ENGINE_MARKERS.search(self.text(rel)))

    def tests_reaching(self, modules) -> set[str]:
        """The test files that reach any of the modules (the browser job runs its own)."""
        modules = set(modules)
        return {rel for rel in self.test_files() if rel not in BROWSER_TESTS and self.reach(rel) & modules}

    def check_reach(self) -> set[str]:
        """The modules the default alignment checks of the tools job reach (not offline-tests or cases-verify)."""
        if self._checks is None:
            reached: set[str] = set()
            try:
                checks = json.loads(self.text("alignment-checks.json"))["checks"]
            except (ValueError, KeyError, TypeError):
                checks = None
            if checks is None:
                self._checks = set(self.graph()) | {""}  # unreadable: every module
                return self._checks
            commands = self.commands()
            for check in checks:
                if check.get("optional") or check.get("name") in ("offline-tests", "cases-verify"):
                    continue
                argv = [word for word in check.get("argv", []) if not word.startswith("{")]
                if argv[:2] == ["-m", "os_optics_kit"]:
                    reached |= self.closure({"cli", "__main__", commands.get(argv[2], "") if len(argv) > 2 else ""})
                elif argv[:2] == ["-m", "pytest"]:
                    for word in argv[2:]:
                        if word.startswith("tests/"):
                            reached |= self.reach(word.split("::")[0])
                elif argv[:1] == ["-m"] and len(argv) > 1:
                    reached |= self.reach(argv[1].replace(".", "/") + ".py")
                elif argv and argv[0].endswith(".py"):
                    reached |= self.reach(argv[0])
            self._checks = reached
        return self._checks

    def python_files(self) -> list[str]:
        """The repository's Python files outside the package: tests, their helpers, scripts and case scripts."""
        if self._python is None:
            self._python = sorted(path.relative_to(self.root).as_posix()
                                  for top in ("tests", "scripts", "cases") for path in (self.root / top).rglob("*.py")
                                  if "__pycache__" not in path.parts)
        return self._python

    def reach(self, rel: str) -> set[str]:
        """The Kit modules a test, helper or script reaches (transitively): what it imports, also inside code strings
        (`-c`); the commands it runs through the CLI (a command name among its strings, every command when it
        iterates COMMANDS); every module when it walks the package's files; the helpers it imports and the scripts it
        loads or runs by path or by name."""
        if rel in self._reach:
            return self._reach[rel]
        self._reach[rel] = set()  # a cycle adds nothing
        text = self.text(rel)
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = ast.parse("")
        strings = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        roots = self.imports_of(rel) | {name for value in strings for name in _named_modules(value)}
        commands = self.commands()
        runs_cli = roots & {"cli", "__main__"} or any("os_optics_kit" in value or "os-optics-kit" in value
                                                     for value in strings)
        if runs_cli:
            roots |= {"cli", "__main__"} | {commands[word] for value in strings for word in _WORD.findall(value)
                                             if word in commands}
            if any(isinstance(node, (ast.For, ast.comprehension)) and any(
                    isinstance(part, (ast.Attribute, ast.Name)) and "COMMANDS" in (getattr(part, "attr", None),
                                                                                  getattr(part, "id", None))
                    for part in ast.walk(node.iter)) for node in ast.walk(tree)):
                roots |= set(commands.values())  # it runs every command
        if runs_cli and strings & {"*.py", "**/*.py"}:  # it reads or copies every module of the package
            roots |= set(self.graph())
        files = set()
        here = PurePosixPath(rel).parent
        for node in ast.walk(tree):  # helpers next to the file or under tests/ and scripts/
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] + [f"{node.module}.{alias.name}" if node.module else alias.name
                                                  for alias in node.names] if isinstance(node, ast.ImportFrom) else [])
            for name in names:
                parts = name.split(".")
                files |= {(here / f"{parts[-1]}.py").as_posix(), "/".join(parts) + ".py"}
        python = self.python_files()
        for value in strings:  # files loaded or run by path ("cases/x/workflow.py", "workflow.py") or case scripts by name
            name = value.lstrip("./")
            if value.endswith(".py"):
                files |= {path for path in python if path == name or path.endswith("/" + name)}
                roots |= {module for path in self.package_files() if path.endswith("/" + name)
                          for module in [self.module_of(path)] if module is not None}
            elif _STEM.fullmatch(value):
                files |= {path for path in python if path.startswith("cases/") and PurePosixPath(path).stem == value}
        reached = self.closure(roots)
        for other in sorted(files & set(python) - {rel}):
            if PurePosixPath(other).name.startswith("test_") and other.startswith("tests/"):
                # a helper taken from another test file: what it imports, not what that file's tests run
                reached |= self.closure(self.imports_of(other))
            else:
                reached |= self.reach(other)
        self._reach[rel] = reached
        return reached

    def package_files(self) -> list[str]:
        return [f"{PACKAGE}{module.replace('.', '/') or '__init__'}.py" for module in self.graph()] + [
            path.relative_to(self.root).as_posix() for path in (self.root / PACKAGE).rglob("__init__.py")]

    def command_closure(self, commands, tests=()) -> set[str]:
        """The modules the given commands and test files reach through the CLI and their imports."""
        key = (tuple(commands), tuple(tests))
        if key not in self._closures:
            table = self.commands()
            roots = {"cli", "__main__"} | {table.get(name) for name in commands} - {None}
            closure = self.closure(roots)
            for rel in tests:
                closure |= self.reach(rel)
            self._closures[key] = closure
        return self._closures[key]


_WORD = re.compile(r"[A-Za-z][\w-]*")
_STEM = re.compile(r"[a-z][a-z0-9_]*")
_MODULE_NAME = re.compile(r"\bos_optics_kit((?:\.\w+)*)")


def _named_modules(text: str) -> set[str]:
    """Kit modules a string names: an import in a code string, "os_optics_kit.study.evaluators:run_project" (a
    worker or evaluator loaded by name). "" is the package."""
    return {match.group(1).lstrip(".") for match in _MODULE_NAME.finditer(text)}


def _names(path: str) -> tuple[list[str], list[re.Pattern]]:
    """Ways a test names a file: its path or file name, and for a module under scripts/ or tests/ an import."""
    pure = PurePosixPath(path)
    tokens, patterns = [path, pure.name], []
    if pure.suffix == ".py" and pure.parts[0] in ("scripts", "tests"):
        tokens.append(f"{pure.parts[0]}.{pure.stem}")
        patterns.append(re.compile(rf"(?m)^\s*(?:from|import)\s[^\n]*\b{re.escape(pure.stem)}\b"))
    return tokens, patterns


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_SPAN = re.compile(r"`([^`\n]+)`")


def _code(text: str) -> list[tuple[str, str]]:
    """The copyable parts of a Markdown text: (info string, body) of each fenced block, ("`", text) of each span."""
    found, block, fence, info = [], [], None, ""
    for line in text.splitlines():
        match = _FENCE.match(line)
        if fence is None:
            if match:
                fence, info, block = match.group(1), match.group(2).strip(), []
            else:
                found.extend(("`", span) for span in _SPAN.findall(line))
        elif match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) and not match.group(2).strip():
            found.append((info, "\n".join(block)))
            fence = None
        else:
            block.append(line)
    if fence is not None:
        found.append((info, "\n".join(block)))
    return found


def _code_lines(text: str) -> list[tuple[str, str]]:
    """(info string, logical line) of every fenced line, continuations joined, and ("`", text) of every span."""
    found = []
    for info, body in _code(text):
        if info == "`":
            found.append((info, body))
            continue
        pending = ""
        for line in body.splitlines():
            line = f"{pending} {line.strip()}" if pending else line.strip()
            if line.endswith("\\"):
                pending = line[:-1].strip()
                continue
            pending = ""
            if line:
                found.append((info, line))
        if pending:
            found.append((info, pending))
    return found


def changed_code(text: str, base_text: str | None) -> list[tuple[str, str]]:
    """The code lines and spans a Markdown change adds or removes; a file with no known base counts all of them.
    Prose around them selects nothing."""
    head, base = Counter(_code_lines(text)), Counter(_code_lines(base_text or ""))
    return sorted(((head - base) + (base - head)).elements())


def _examples(plan: Plan, path: str, code: list[tuple[str, str]], why: str) -> None:
    """Route the changed code of a Markdown file to the checks that read or run such code."""
    lines = [line.removeprefix("$ ").strip() for _info, line in code]
    if any(info != "`" for info, _line in code):  # a fenced example: Kit commands parse, Python compiles
        plan.add("unit", why + " (a changed example: tests/test_documented_commands.py)")
    for needle, test in COMMAND_LINES.items():
        if any(line.startswith(needle) for line in lines):
            plan.add("unit", why)
            plan.add_tests([test], why)
    if path in DOC_EXAMPLES and any(info.split()[:1] == ["python"] for info, _line in code):
        plan.add("unit", why)
        plan.add_tests([DOC_EXAMPLES[path]], why)
    if any(INSTALL.search(line) for line in lines):
        plan.add("repository", why + " (an install line: pins and retired names)")


def _appearance_values_only(path: str, old: str | None, new: str) -> bool:
    """Require both revisions to satisfy the exact same Live schema, including numeric ranges."""
    if not old or path not in LIVE_PROFILES:
        return False
    # Only planning a profile change needs the validator. CI result runs from a sparse checkout.
    try:
        from scripts import check_repo
    except ImportError:  # run as a script
        import check_repo
    problems = check_repo.Problems()
    try:
        before = check_repo.read_live_profile(path, old, problems)
        after = check_repo.read_live_profile(path, new, problems)
    except (ValueError, RecursionError):
        return False
    return not problems.items and before != after


def plan_paths(paths, repo: Repository | None = None, *, event: str = "pull_request", base_texts=None) -> Plan:
    """Select the jobs for the changed ``paths``; ``None`` (the change could not be listed) selects everything."""
    repo = repo or Repository()
    plan = Plan()
    if paths is None:
        plan.everything("the change could not be listed")
        return plan
    base_texts = base_texts or {}
    # Any additional file, missing base, invalid entry or structural edit keeps the usual coverage.
    if paths and set(paths) <= LIVE_PROFILES and all(
        not (repo.root / path).is_symlink() and _appearance_values_only(path, base_texts.get(path), repo.text(path))
        for path in paths
    ):
        plan.appearance_only = True
        for key in ("repository", "package", "browser"):
            plan.add(key, ", ".join(paths) + " (values only: Live rays and instruments in Chrome)")
        return plan
    browser_closure = None
    case_names = existing_cases(repo.root)
    tests_available = set(repo.test_files())
    for path in paths:
        pure = PurePosixPath(path)
        top = pure.parts[0] if pure.parts else ""
        why = path
        if path in SHARED:
            plan.everything(why)
            continue
        if path.endswith(".py"):
            plan.add("lint", why)
        if path == "baseline.json":
            _baseline(plan, repo.text(path), base_texts.get(path), why)
            continue
        markdown = pure.suffix == ".md"
        if markdown:
            _examples(plan, path, changed_code(repo.text(path), base_texts.get(path)), why)
        data = next((token for prefix, token in DOC_DATA.items() if path.startswith(prefix)), None)
        # read by tests and by the repository checks (paths, JSON); Markdown is prose there except inside a stored
        # fixture (byte-addressed artifacts that happen to be .md)
        if data is not None and (not markdown or path.startswith(DOC_DATA_FIXTURES)):
            plan.add("repository", why)
            plan.add("unit", why)
            readers = repo.readers([data])
            plan.add_tests(readers - BROWSER_TESTS, why)
            if readers & BROWSER_TESTS:
                plan.add("browser", why)
            continue
        if path in PROSE or path.startswith(PROSE_DIRS):
            continue
        if path == "AGENT_GUIDE.md":  # its token budget and anchors are tested
            plan.add("unit", why)
            continue
        # Everything below is read by the repository checks (sizes, paths, secrets, JSON, links) and the unit tests.
        plan.add("repository", why)
        plan.add("unit", why)
        if path in RUNNER:
            for key in ("tests", "tools", "cases", "browser"):
                plan.add(key, why)
            plan.all_tests(why)
            plan.cases_all = True
            continue
        if top == ".github":
            if pure.parts[1:2] == ("workflows",):
                continue  # the workflow's own triggers run it; the unit tests read every workflow
            plan.everything(why)
            continue
        if path in ("LICENSE", ".gitignore"):
            plan.add("package", why)
            continue
        if top == "scripts":
            if path not in SCRIPT_JOBS and not path.endswith(".py"):
                plan.everything(why)
                continue
            for key in SCRIPT_JOBS.get(path, ()):
                plan.add(key, why)
            if path in EVERY_CASE:
                plan.add("cases", why)
                plan.cases_all = True
            if path == "scripts/engine_gate.py":
                plan.all_tests(why)
                plan.cases_all = True
            _by_mention(plan, repo, path, why)
            continue
        if top == "tests":
            if pure.name == "conftest.py":  # pytest loads it for every test below it
                plan.all_tests(why)
                plan.add("browser", why)
                continue
            if path in tests_available or pure.name.startswith("test_"):
                _test_file(plan, repo, path, why)
            else:
                _by_mention(plan, repo, path, why)
            continue
        if top == "cases":
            plan.add("package", why)
            name = pure.parts[1] if len(pure.parts) > 2 else None
            if name is None:
                plan.everything(why)
                continue
            if markdown:  # CASE.md and the READMEs: the case index and repository checks, not `cases verify`
                continue
            selected = select_cases([path], case_names, event=event)
            if selected["cases"]:
                plan.add("cases", why)
            plan.add_tests(repo.mentions([f"cases/{name}", f'"{name}"', f"'{name}'"]) | set(CASE_READERS), why)
            if f"cases/{name}/" in repo.default_check_argv():
                plan.add("tools", why)
            if any(path.startswith(prefix) for prefix in BROWSER_INPUTS) or repo.mentions(
                    [f"cases/{name}", f'"{name}"']) & BROWSER_TESTS:
                plan.add("browser", why)
            continue
        if top == "skills":
            plan.add("package", why)
            if not markdown:
                relative = PurePosixPath(*pure.parts[2:]).as_posix() if len(pure.parts) > 2 else pure.name
                readers = repo.mentions([relative, pure.name]) | set(SKILL_READERS)
                plan.add_tests(readers - BROWSER_TESTS, why)
                if readers & BROWSER_TESTS:
                    plan.add("browser", why)
            if any(path == prefix or (prefix.endswith("/") and path.startswith(prefix)) for prefix in MAINS_INPUTS):
                plan.add("mains", why)
            continue
        if top == "templates" or path in ("skills.json", "cases.json"):
            plan.add("package", why)
            readers = repo.mentions([pure.name, "templates", "contrib"] if top == "templates" else [pure.name])
            plan.add_tests(readers - BROWSER_TESTS, why)
            if readers & BROWSER_TESTS:
                plan.add("browser", why)
            continue
        if path.startswith(PACKAGE):
            modules = repo.readers_of(path) or [repo.module_of(path)]
            if path.endswith(".py"):
                plan.add("types", why)
            plan.add("package", why)
            if DYNAMIC & set(modules):  # loaded by a name no import states: every consumer
                plan.all_tests(why)
                plan.add("tools", why)
            else:
                plan.add_tests(repo.tests_reaching(modules), why)
                if set(modules) & repo.check_reach():
                    plan.add("tools", why)
            if path in EVERY_CASE:
                plan.add("cases", why)
                plan.cases_all = True
            if browser_closure is None:
                browser_closure = repo.command_closure(BROWSER_COMMANDS, sorted(BROWSER_TESTS))
            if set(modules) & browser_closure:
                plan.add("browser", why)
            if set(modules) & repo.command_closure(DIST_COMMANDS):
                plan.add("dist", why)
            if set(modules) & repo.command_closure(MAINS_COMMANDS, ["tests/test_lens_workflow.py"]):
                plan.add("mains", why)
            continue
        plan.everything(why)  # no rule knows this file
    return plan


def _fields(document) -> dict[str, object] | None:
    """baseline.json by field: engine.* one by one, catalog as one object (as the gate compares it), python and the
    newest Python (every job's interpreter) apart; None when it is not the known shape."""
    if not isinstance(document, dict) or not isinstance(document.get("engine"), dict) or not isinstance(
            document.get("catalog"), dict) or not isinstance(document.get("python"), list) or not document["python"]:
        return None
    fields = {key: value for key, value in document.items() if key != "engine"}
    fields.update({f"engine.{key}": value for key, value in document["engine"].items()})
    fields["python.newest"] = document["python"][-1]
    return fields


def _baseline(plan: Plan, text: str, base_text: str | None, why: str) -> None:
    try:
        head, base = _fields(json.loads(text)), _fields(json.loads(base_text or ""))
    except ValueError:
        head = base = None
    changed = None if head is None or base is None else {
        key for key in head.keys() | base.keys() if head.get(key) != base.get(key)}
    if changed is None or changed - set(BASELINE_FIELDS):  # unknown shape or field, the newest Python: everything
        plan.everything(why)
        return
    for field in sorted(changed):
        reason = f"{why}: {field}"
        for key in BASELINE_CHECKS + BASELINE_FIELDS[field]:
            plan.add(key, reason)
        if "tests" in BASELINE_FIELDS[field]:
            plan.all_tests(reason)
        if "cases" in BASELINE_FIELDS[field]:
            plan.cases_all = True


def _test_file(plan: Plan, repo: Repository, path: str, why: str) -> None:
    if path in BROWSER_TESTS:
        plan.add("browser", why)
    else:
        plan.add_tests([path], why)
    if path in repo.default_check_argv():
        plan.add("tools", why)
    if path in MAINS_INPUTS:
        plan.add("mains", why)


def _by_mention(plan: Plan, repo: Repository, path: str, why: str) -> None:
    """A helper, fixture or script: the tests that name it, and the jobs whose checks name it."""
    pure = PurePosixPath(path)
    readers = repo.readers(*_names(path))
    plan.add_tests(readers - BROWSER_TESTS, why)
    if readers & BROWSER_TESTS:
        plan.add("browser", why)
    argv = repo.default_check_argv()
    if path in argv or (pure.suffix == ".py" and f"{pure.parts[0]}.{pure.stem}" in argv):
        plan.add("tools", why)
    if path in MAINS_INPUTS:
        plan.add("mains", why)


def group_entries(repo: Repository) -> list[list[str]]:
    """The installed-Engine test groups as entries (FILE or FILE::CLASS): TEST_GROUPS, then every other test file
    except the browser job's (a file split by class whose rest no group lists also goes there)."""
    files = [rel for rel in repo.test_files() if rel not in BROWSER_TESTS]
    named = [[entry for entry in group if entry.split("::")[0] in files] for group in TEST_GROUPS]
    whole = {entry for group in TEST_GROUPS for entry in group if "::" not in entry}
    return named + [[rel for rel in files if rel not in whole]]


def groups(repo: Repository) -> list[list[str]]:
    """The test files each group runs (all or part of each)."""
    return [sorted({entry.split("::")[0] for entry in group}) for group in group_entries(repo)]


def _top_level_nodes(repo: Repository, rel: str) -> list[str]:
    """The node ids pytest collects at the top of a test file: its classes and test functions."""
    try:
        tree = ast.parse(repo.text(rel))
    except SyntaxError:
        return []
    return [f"{rel}::{node.name}" for node in tree.body if isinstance(node, ast.ClassDef) or (
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"))]


def outputs(plan: Plan, repo: Repository, *, event: str, paths) -> dict:
    jobs = dict(plan.jobs)
    # The Windows job runs every selected Windows test file, also one that passes without the Engine (no unit job
    # runs on Windows).
    windows = [rel for rel in repo.windows_tests() if plan.tests is None or rel in plan.tests]
    if windows and "tests" in jobs:
        jobs.setdefault("windows", jobs["tests"])
    else:
        jobs.pop("windows", None)
    if jobs.keys() & ENGINE_JOBS:
        jobs.setdefault("engine", next(jobs[key] for key in JOBS if key in jobs and key in ENGINE_JOBS))
    if "dist" in jobs:
        jobs.setdefault("package", jobs["dist"])
    all_groups = groups(repo)
    if plan.tests is None:
        test_files = "all"
        selected_groups = [index + 1 for index, group in enumerate(all_groups) if group]
    else:
        # A file with no test that needs the Engine runs in the unit job already.
        existing = {rel for group in all_groups for rel in group if repo.needs_engine(rel)}
        chosen = sorted(plan.tests & existing)
        test_files = " ".join(chosen)
        selected_groups = [index + 1 for index, group in enumerate(all_groups) if set(group) & set(chosen)]
    if not selected_groups:
        jobs.pop("tests", None)
        if not jobs.keys() & ENGINE_JOBS:
            jobs.pop("engine", None)
    case_names = existing_cases(repo.root)
    if plan.cases_all:
        cases = {"all": True, "cases": sorted(case_names)}
    else:
        # baseline.json and case Markdown were judged above (by field; not read by `cases verify`)
        cases = select_cases([path for path in paths or [] if path != "baseline.json" and not (
            path.startswith("cases/") and path.endswith(".md"))], case_names, event=event)
    if "cases" in jobs and not cases["all"] and not cases["cases"]:
        jobs.pop("cases")
        if not jobs.keys() & ENGINE_JOBS:
            jobs.pop("engine", None)
    if cases["all"] or cases["cases"]:
        jobs.setdefault("cases", "cases changed")
        jobs.setdefault("engine", jobs["cases"])
    return {
        "run": {key: key in jobs for key in JOBS},
        "appearance_only": plan.appearance_only,
        "reasons": {key: jobs[key] for key in JOBS if key in jobs},
        "test_groups": selected_groups,
        "test_files": test_files,
        "windows_files": " ".join(windows),
        "cases_all": cases["all"],
        "cases": cases["cases"],
    }


# ----------------------------------------------------------------------------------------------- git


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True, text=True).stdout


def changed_paths(root: Path, base: str | None, head: str | None) -> list[str] | None:
    """The paths ``git diff --no-renames BASE...HEAD`` names, or None when the change cannot be listed."""
    if not base or not head or set(base) == {"0"}:
        return None
    try:
        out = _git(root, "diff", "--name-only", "--no-renames", "-z", f"{base}...{head}")
    except (subprocess.CalledProcessError, OSError):
        return None
    return [path for path in out.split("\0") if path]


def _base_texts(root: Path, base: str | None, paths) -> dict:
    texts = {}
    for path in paths or ():
        if base and (path.endswith(".md") or path == "baseline.json" or path in LIVE_PROFILES):
            try:
                texts[path] = _git(root, "show", f"{base}:{path}")
            except (subprocess.CalledProcessError, OSError, UnicodeDecodeError):
                pass
    return texts


def _append(variable: str, text: str) -> None:
    target = os.environ.get(variable)
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text)


# ----------------------------------------------------------------------------------------------- commands


def summary_table(result: dict, paths) -> str:
    lines = ["### Plan checks", "",
             (f"{len(paths)} changed files (CONTRIBUTING.md, \"Choose the checks\")" if paths is not None
              else "The change could not be listed: every job runs"), "",
             "| Job | Runs | Because of |", "| --- | --- | --- |"]
    for key, jobs in JOBS.items():
        runs = result["run"][key]
        detail = result["reasons"].get(key, "")
        if key == "tests" and runs:
            detail += f" (groups {', '.join(map(str, result['test_groups']))}; files: {result['test_files'] or '-'})"
        if key == "windows" and runs:
            detail += f" (files: {result['windows_files']})"
        if key == "cases" and runs:
            detail += " (all)" if result["cases_all"] else f" ({' '.join(result['cases'])})"
        lines.append(f"| {', '.join(jobs)} | {'yes' if runs else 'no'} | {detail.replace('|', '/')} |")
    return "\n".join(lines) + "\n"


def command_plan(args) -> int:
    repo = Repository()
    paths = changed_paths(repo.root, args.base, args.head)
    if args.event == "pull_request" and paths is None:
        print("::error::a pull request diff could not be listed; selecting every job")
    plan = plan_paths(paths, repo, event=args.event, base_texts=_base_texts(repo.root, args.base, paths))
    result = outputs(plan, repo, event=args.event, paths=paths)
    baseline = json.loads(repo.text("baseline.json"))
    versions = baseline["python"]
    tree = _git(repo.root, "rev-parse", "HEAD^{tree}").strip()
    _append("GITHUB_OUTPUT", f"python={json.dumps(versions)}\nnewest={versions[-1]}\n"
                             f"run={json.dumps(result['run'], separators=(',', ':'))}\n"
                             f"appearance_only={json.dumps(result['appearance_only'])}\n"
                             f"test_groups={json.dumps(result['test_groups'])}\n"
                             f"test_files={result['test_files']}\n"
                             f"windows_files={result['windows_files']}\n"
                             f"cases_all={'true' if result['cases_all'] else 'false'}\n"
                             f"cases={' '.join(result['cases'])}\ntree={tree}\n")
    _append("GITHUB_STEP_SUMMARY", summary_table(result, paths))
    print(json.dumps({"paths": paths, **result, "tree": tree}, separators=(",", ":")))
    return 0


def command_paths(args) -> int:
    repo = Repository()
    base_texts = _base_texts(repo.root, args.base, args.paths) if args.base else None
    result = outputs(plan_paths(args.paths, repo, event=args.event, base_texts=base_texts), repo, event=args.event,
                     paths=args.paths)
    print(json.dumps(result, indent=1))
    return 0


def pytest_args(group: int | None, files: str, repo: Repository | None = None) -> list[str]:
    """--ignore and --deselect options that leave exactly the selected tests of one group for ``pytest tests``; with
    no group, --ignore options that leave exactly the listed test files (the Windows job)."""
    repo = repo or Repository()
    if group is None:
        keep = set(files.split()) & set(repo.test_files())
        if files.strip() == "all" or not keep:
            raise ValueError("without --group, --files must name existing test files")
        return [f"--ignore={rel}" for rel in repo.test_files() if rel not in keep]
    entries = group_entries(repo)
    if not 1 <= group <= len(entries):
        raise ValueError(f"group {group} does not exist; there are {len(entries)}")
    mine = entries[group - 1]
    keep = {entry.split("::")[0] for entry in mine}
    if files.strip() != "all":
        keep &= set(files.split())
    if not keep:
        raise ValueError(f"group {group} has none of the selected test files")
    args = [f"--ignore={rel}" for rel in repo.test_files() if rel not in keep]
    elsewhere = {entry for index, group_ in enumerate(entries) if index != group - 1 for entry in group_ if "::" in entry}
    for rel in sorted(keep):
        if rel in mine:  # the whole file but the classes other groups run
            args += [f"--deselect={node}" for node in sorted(elsewhere) if node.startswith(rel + "::")]
        else:  # only the listed classes
            args += [f"--deselect={node}" for node in _top_level_nodes(repo, rel) if node not in mine]
    return args


def command_pytest_args(args) -> int:
    try:
        print(" ".join(pytest_args(args.group, args.files)))
    except ValueError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    return 0


def codeql_needed(language: str, event: str, paths) -> bool:
    """Pull requests and pushes analyze a language their diff touches; another event or an unknown diff, always."""
    if event not in ("pull_request", "push") or paths is None:
        return True
    if any(path == ".github/workflows/codeql.yml" for path in paths):
        return True
    if language == "python":
        return any(path.endswith((".py", ".pyi")) for path in paths)
    return any(path.startswith(".github/workflows/") or PurePosixPath(path).name in ("action.yml", "action.yaml")
               for path in paths)


def command_codeql(args) -> int:
    paths = changed_paths(ROOT, args.base, args.head) if args.event in ("pull_request", "push") else None
    needed = codeql_needed(args.language, args.event, paths)
    _append("GITHUB_OUTPUT", f"analyze={'true' if needed else 'false'}\n")
    if not needed:
        _append("GITHUB_STEP_SUMMARY", f"No {args.language} file changed: nothing new to analyze for "
                                       f"{args.language}; the last analysis of main stands.\n")
    print(json.dumps({"language": args.language, "analyze": needed}))
    return 0


def problems(needs: dict, run) -> list[str]:
    """Why the run cannot be accepted (an empty list accepts it)."""
    found = []
    plan = (needs.get("plan") or {}).get("result")
    if plan != "success":
        return [f"plan: {plan or 'missing'} (expected success); nothing can be accepted without a plan"]
    if not isinstance(run, dict) or set(run) != set(JOBS):
        return [f"plan: unreadable selection {run!r}"]
    known = {job for jobs in JOBS.values() for job in jobs} | {"plan"}
    for key, jobs in JOBS.items():
        for job in jobs:
            result = (needs.get(job) or {}).get("result")
            if run[key] and result != "success":
                found.append(f"{job}: {result or 'missing'} (selected; expected success)")
            elif not run[key] and result not in ("skipped", "success", None):
                found.append(f"{job}: {result} (not selected)")
    for job, value in needs.items():
        if job not in known and (value or {}).get("result") not in ("success", "skipped"):
            found.append(f"{job}: {(value or {}).get('result')}")
    return found


def command_result(_args) -> int:
    try:
        needs = json.loads(os.environ.get("NEEDS") or "{}")
    except ValueError:
        needs = {}
    try:
        run = json.loads(os.environ.get("RUN") or "null")
    except ValueError:
        run = None
    found = problems(needs, run)
    rows = [f"| {job} | {(value or {}).get('result')} |" for job, value in sorted(needs.items())]
    status = "accepted" if not found else "not accepted"
    _append("GITHUB_STEP_SUMMARY", "\n".join([f"### CI result: {status}", "", "| Job | Result |", "| --- | --- |",
                                              *rows, ""] + [f"- {problem}" for problem in found]) + "\n")
    for problem in found:
        print(f"::error title=CI_NOT_ACCEPTED::{problem}")
    print(json.dumps({"accepted": not found, "problems": found}, separators=(",", ":")))
    return 1 if found else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="select the jobs from the changed files (the Plan checks job)")
    plan.add_argument("--event", choices=EVENTS, required=True)
    plan.add_argument("base", nargs="?")
    plan.add_argument("head", nargs="?")
    paths = sub.add_parser("paths", help="the plan for these changed paths")
    paths.add_argument("--event", choices=EVENTS, default="pull_request")
    paths.add_argument("--base", default="HEAD", help="compare Markdown, baseline.json and Live profiles with "
                                                     "this revision ('' for none: all their code counts)")
    paths.add_argument("paths", nargs="*")
    pytest = sub.add_parser("pytest-args", help="--ignore options for one installed-Engine test group, or for "
                                                "exactly the listed test files (no --group)")
    pytest.add_argument("--group", type=int)
    pytest.add_argument("--files", default="all", help="'all' or the selected test files, space-separated")
    codeql = sub.add_parser("codeql", help="does this pull request or push need this CodeQL language analysed?")
    codeql.add_argument("--language", choices=("python", "actions"), required=True)
    codeql.add_argument("--event", required=True)
    codeql.add_argument("base", nargs="?")
    codeql.add_argument("head", nargs="?")
    sub.add_parser("result", help="accept the run (the CI result job; NEEDS and RUN in the environment)")
    args = parser.parse_args(argv)
    return {"plan": command_plan, "paths": command_paths, "pytest-args": command_pytest_args,
            "codeql": command_codeql, "result": command_result}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
