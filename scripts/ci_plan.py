"""CI plan: which jobs of .github/workflows/ci.yml a change calls for, and whether a run is accepted.

The workflow runs on request: its suites choose among JOBS, and each selected job runs all its tests.

python scripts/ci_plan.py plan --event pull_request BASE HEAD    # the plan for a diff (push: see LANDING_JOBS)
python scripts/ci_plan.py paths [--base REV] PATH [PATH ...]      # the plan for changed paths (vs HEAD), as JSON
python scripts/ci_plan.py pytest-args --group N [--files all|"tests/test_a.py tests/test_b.py"]
python scripts/ci_plan.py pytest-args --files "tests/test_a.py tests/test_b.py"   # exactly these files (Windows job)
python scripts/ci_plan.py pytest-args [--group N --files ...] --part parallel|serial   # SERIAL_TESTS apart
python scripts/ci_plan.py codeql --language python|actions --event EVENT BASE HEAD
python scripts/ci_plan.py result                                  # the "CI result" job: NEEDS and RUN from the env

``plan`` lists the files ``git diff --name-only --no-renames BASE...HEAD`` changes (a moved file counts on both
sides, a deleted file too) and selects the jobs that read them (CONTRIBUTING.md, "Choose the checks"): a file's
consumers are the tests, alignment checks and jobs that name it, the commands that import a changed Kit module, and
the cases `cases verify` checks. A change to the Viewer's pages runs every viewer test; one that only reaches them
through other modules runs a browser smoke (BROWSER_SMOKE). Ordinary prose selects no job. A file no rule knows, a
shared input (the verified Engine, the package metadata, the CI definition) and a change that cannot be listed (no base, an
unknown base commit) select every job and every case. Writes ``python``, ``newest``, ``run`` (job key -> true/false,
JSON), ``test_groups``, ``test_files``, ``windows_files``, ``browser_shards`` (JSON), ``demo``, ``full_sweep``,
``cases_all``, ``cases``, ``tree`` and ``appearance_only`` to $GITHUB_OUTPUT and the reasons to $GITHUB_STEP_SUMMARY.

``result`` accepts the run only when "Plan checks" succeeded and every job the plan selected succeeded: a selected job
that is missing, skipped, cancelled or failed fails it, and so does any job that failed. Standard library only: the
plan and result jobs use the runner's Python without installing anything.
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
from collections import Counter
import sys
import tomllib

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

# The installed-Engine test suite runs in len(TEST_GROUPS) + 1 jobs, each with one pytest worker per runner core
# (--dist loadscope: a class, with its setUpClass, stays on one worker): one job per tuple and a last one with every other
# test file, so each test runs in exactly one group and a new test file joins the last. An entry FILE::CLASS runs that class
# there and the rest of the file in the group that lists the file (else the last group). Runner speed differs up to
# twofold between the jobs of one run, so the group sizes come from a fit over the eight group jobs of runs 51888091363,
# 51890669314, 51890735185 and 51892757713: a file's test seconds (summed over the job's four workers) are its own time
# times its job's speed. This group held about 1680 s and the last 2790 s before eight files of short classes moved
# here (test_cad_export_drawing, test_cad_export_step, test_dfx_incidence, test_evaluation_adapter, test_export_compare,
# test_field_points_engine, test_study and test_viewer_embed; about 550 s): each now holds about 2230 s. The last group
# runs more tests alone; the classes of 100 to 200 s here (a class, or a file's tests outside classes, stays on one
# worker) leave this group's workers less even. No file holds more than a fifth of either group.
TEST_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "tests/test_ray_fans_engine.py",
        "tests/test_field_aberrations_engine.py",
        "tests/test_field_aberrations_known_mapping_engine.py",
        "tests/test_field_aberrations_refractive_engine.py",
        "tests/test_field_aberrations_stop_engine.py",
        "tests/test_field_points_engine.py",
        "tests/test_cad_export.py",
        "tests/test_cad_export_drawing.py",
        "tests/test_cad_export_step.py",
        "tests/test_contrib_engine.py",
        "tests/test_dfx_incidence.py",
        "tests/test_evaluation_adapter.py",
        "tests/test_export_compare.py",
        "tests/test_live_demo.py",
        "tests/test_live_run_node.py",
        "tests/test_optimize.py",
        "tests/test_study.py",
        "tests/test_study_session.py",
        "tests/test_tolerance_compensation.py",
        "tests/test_tree_commands.py",
        "tests/test_tree_portfolio.py",
        "tests/test_tree_recovery.py",
        "tests/test_viewer_embed.py",
        "tests/test_zoom_engine.py",
    ),
)
# Tests that load every core themselves, or hold real processes to limits of about a second: they run after the parallel
# tests of their job, alone (FILE, or a node id).
SERIAL_TESTS = (
    "tests/test_tree_stress.py",
    "tests/test_tree_parallel.py",
    "tests/test_live_viewer.py::LiveViewerTests::test_channel_to_page_order_gaps_ends_and_routes",
    "tests/test_viewer_tree.py::TreeViewerTests::test_tree_events_on_the_sse_stream_and_live_state",
    "tests/test_tolerance_compensation.py::test_worker_time_stop_allows_every_engine_run_of_a_compensated_sample",
    "tests/test_tolerance_compensation.py::test_trial_stopped_by_its_time_limit_keeps_the_as_built_result",
    "tests/test_tolerance_compensation.py::test_engine_worker_time_stop_counts_every_engine_run_of_a_sample",
    # a 200 ms elapsed-time limit that must not run out before the job is admitted (run 51446271051 under 4 workers)
    "tests/test_numerical_jobs.py::test_a_job_reconciled_after_the_elapsed_limit_counts_there_only_if_it_ended_before",
)
# The browser jobs run these with Chrome, the MP4 encoder and the CJK font required; no test group runs them (there they
# would only skip). Every tests/*_browser.py file belongs to one suite.
VIEWER_TESTS = (
    "tests/test_viewer_browser.py",
    "tests/test_viewer_classic_theme_browser.py",
    "tests/test_viewer_inspect_browser.py",
    "tests/test_live_workspace_browser.py",
    "tests/test_live_scope_browser.py",
    "tests/test_live_design_scope_browser.py",
    "tests/test_live_requirement_page_browser.py",
    "tests/test_live_history_browser.py",
    "tests/test_live_recovery_browser.py",
    "tests/test_live_result_card_browser.py",
    "tests/test_live_scene_style_browser.py",
    "tests/test_live_path_reveal_browser.py",
    "tests/test_live_instruments_browser.py",
    "tests/test_figure_browser.py",
    "tests/test_figure_output_browser.py",
    "tests/test_figure_systems_browser.py",
)
PRESENTATION_TESTS = (
    "tests/test_render_browser.py",
    "tests/test_present.py",
    "tests/test_present_gallery.py",
    "tests/test_present_compose.py",
    "tests/test_present_animate.py",
)
BROWSER_TESTS = frozenset(VIEWER_TESTS + PRESENTATION_TESTS)
FIGURE_TESTS = ("tests/test_figure_browser.py", "tests/test_figure_output_browser.py",
                "tests/test_figure_systems_browser.py")
LIVE_PROFILE_TESTS = ("tests/test_live_path_reveal_browser.py", "tests/test_live_instruments_browser.py")
# What a change that only reaches the pages through other modules runs: real runs, the design tree, both pages, the
# embedding proof, the drawn light, a figure export, a rendered view and a composed figure. A change to the pages
# themselves (VIEWER_SOURCES, PRESENTATION_SOURCES) runs its whole suite. Hosted seconds.
BROWSER_SMOKE = {
    "tests/test_live_path_reveal_browser.py": 5,
    "tests/test_live_instruments_browser.py": 1,
    "tests/test_figure_output_browser.py": 9,
    "tests/test_viewer_browser.py::test_delayed_valid_scene_preserves_newer_waiting_warning_and_recovers": 6,
    "tests/test_viewer_browser.py::test_canonical_engine_view_redirect_renders_exact_requested_revision": 2,
    "tests/test_viewer_browser.py::test_live_parallel_branch_result_on_the_case_on_air_is_revealed_and_lands": 18,
    "tests/test_viewer_browser.py::test_live_design_tree_run_and_archived_sources_in_both_pages": 13,
    "tests/test_viewer_browser.py::test_embedded_viewer_answers_only_its_parent_and_only_after_the_proof": 5,
    "tests/test_live_requirement_page_browser.py::"
    "test_a_requirement_recorded_by_real_runs_reads_on_its_tabs_its_tree_and_its_card": 42,
    "tests/test_render_browser.py::test_applied_camera_angles_roll_and_visible_labels": 7,
    "tests/test_present_compose.py::PresentBuildTests": 54,
}
# Hosted seconds of the browser files (run 51391358330; the sweeps at their ordinary states), to pack the selected
# tests into jobs of about SHARD_SECONDS. A long file is split by the tests listed as FILE::TEST; FILE alone is the rest of
# it. A file missing here counts UNMEASURED_SECONDS. The full sweep (OS_OPTICS_KIT_VIEWER_SWEEP=full, which every
# requested `full` or `browser` run sets) packed from these took 415 to 577 s of pytest per job in run 51884165853, the
# longest job 812 s with the demo: well inside the 40-minute job timeout, so it needs no table of its own.
SHARD_SECONDS = 540
UNMEASURED_SECONDS = 30
BROWSER_SECONDS = {
    "tests/test_viewer_browser.py": 356,
    "tests/test_viewer_browser.py::test_live_stage_draws_real_benches_legibly_in_both_themes": 137,
    "tests/test_viewer_browser.py::test_live_brand_corner_reserves_the_upper_left_and_opens_links_in_new_tabs": 53,
    "tests/test_viewer_browser.py::"
    "test_live_page_embedded_shows_a_bundled_example_only_after_the_proof_and_returns_to_the_project": 52,
    "tests/test_viewer_browser.py::test_live_camera_direction_toggles_between_directed_and_fixed_wide": 43,
    "tests/test_viewer_browser.py::test_live_page_preference_controls_screenshots_narrow_and_wide": 41,
    "tests/test_viewer_browser.py::test_released_viewer_check_writes_its_evidence_into_a_fresh_directory": 40,
    "tests/test_viewer_browser.py::test_live_page_embedded_follows_the_host_theme_and_never_stores_it": 40,
    "tests/test_viewer_browser.py::"
    "test_live_archived_case_is_browsed_from_the_earlier_picker_and_never_aired_by_auto": 36,
    "tests/test_viewer_browser.py::test_live_stage_theme_holds_at_device_scale_and_css_zoom": 33,
    "tests/test_viewer_browser.py::"
    "test_live_page_theme_follows_the_system_keeps_a_choice_and_carries_it_to_the_classic_page": 32,
    "tests/test_live_workspace_browser.py": 220,
    "tests/test_live_workspace_browser.py::"
    "test_workspace_is_the_embedded_default_and_fits_every_frame_theme_language_and_bench": 150,
    "tests/test_live_workspace_browser.py::test_workspace_and_presentation_read_at_the_workbench_panes": 75,
    "tests/test_live_requirement_page_browser.py": 193,
    "tests/test_viewer_inspect_browser.py": 164,
    "tests/test_live_design_scope_browser.py": 134,
    "tests/test_live_history_browser.py": 82,
    "tests/test_live_scope_browser.py": 76,
    "tests/test_viewer_classic_theme_browser.py": 60,
    "tests/test_figure_browser.py": 41,
    "tests/test_figure_output_browser.py": 9,
    "tests/test_figure_systems_browser.py": 10,
    "tests/test_live_path_reveal_browser.py": 5,
    "tests/test_live_result_card_browser.py": 50,
    "tests/test_live_instruments_browser.py": 1,
    "tests/test_present_compose.py": 103,
    "tests/test_render_browser.py": 28,
    "tests/test_present_animate.py": 13,
    "tests/test_present_gallery.py": 10,
    "tests/test_present.py": 9,
}
# The code of the Viewer's pages and of what they show live (paths under the package): every viewer test.
VIEWER_SOURCES = ("viewer/", "live/", "viewer_tool.py", "live_tool.py")
# Figure Studio's own page and command: the figure tests and the smoke. Its entry on the other pages (figure-entry.css,
# figure-launcher.js) is part of those pages.
FIGURE_SOURCES = frozenset({"figure.py"} | {f"viewer/assets/{name}" for name in (
    "figure.html", "figure.css", "figure.js", "figure-geometry.js", "figure-labels.js", "figure-paths.js",
    "figure-render.js", "figure-section.js", "figure-state.js")})
# Rendered views, composed figures, animations and the gallery: every presentation test and the presentation demo.
PRESENTATION_SOURCES = frozenset({
    "render_views.py", "present.py", "presentation.py", "compose_figures.py", "animate.py", "gallery.py",
    "plot_results.py", "prescription_figures.py"})
# HTML, CSS, JavaScript and data of the pages, and what a test that reads them through the server names.
PAGE_FILES = PACKAGE + "viewer/assets/"
PAGE_READERS = re.compile(r"\bassets\b|(?:import|from) [^\n]*\bviewer\b|os_optics_kit\.viewer|\bview(?:er_tool)?['\"]")
DEMO = "scripts/presentation_demo.py"
# The demo's own definition (its step in ci.yml and the font of its Chinese 4K build), besides DEMO: a change to one builds
# it, so the pull request that changes how it is built shows that it still builds.
DEMO_DEFINITION = (".github/workflows/ci.yml", ".github/actions/cjk-font/")
# What the demo runs: the beam-expander case (its project and studies; the swapped lens must miss its target) through
# these Kit commands (their own modules; what they import selects the browser smoke, not the demo).
DEMO_CASE = "cases/beam-expander/"
DEMO_COMMANDS = ("edit", "sweep", "present")
# The version moves in the pull request that prepares a release: the browser tests visit every state of their sweeps
# (OS_OPTICS_KIT_VIEWER_SWEEP=full) and the demo is built.
RELEASE_PREPARATION = PACKAGE + "_version.py"
# The Windows job runs these (pytest file patterns) with the selected Engine, with or without a test that needs the
# Engine: the design tree's file locks, atomic replaces, crash recovery and multi-process stress behave differently on
# Windows. A change to the design tree, to a module it imports or to the command line that runs it (WINDOWS_COMMANDS)
# selects those that reach it, a change to any other Kit module only those that import it; Linux runs every test file a
# change reaches in the unit job and the Engine test groups.
WINDOWS_TESTS = ("tests/test_tree_*.py",)
WINDOWS_PACKAGE = "tree"
WINDOWS_COMMANDS = ("__main__", "cli", "node_tool")
# How many imports may lie between a changed Kit module and the modules a test imports or the commands it runs for a
# "pull_request" plan to run that test. A "push" plan runs every test file that reaches the change, at any distance.
NEAR = 2
# The jobs of a "push" plan, for a change that already passed its "pull_request" plan: it widens the Engine tests to
# every file that reaches the change and keeps a smoke of the pages. A diff that cannot be listed selects everything. No
# workflow asks for either plan (ci.yml runs whole suites on request): `plan` and `paths` print them for a local choice.
LANDING_JOBS = frozenset({"unit", "repository", "package", "engine", "tests", "cases", "browser"})
# The live feed of an analysis is off unless asked for, swallows its own failures and has its own tests: what it imports
# is not part of what a command needs to give its result.
OPTIONAL_FEED = frozenset({"live.activity", "live.auto", "live.provider"})
# Files of a case no browser test reads (the case's records and published images).
CASE_RECORDS = ("images.json", "expected.json", "images/")
BROWSER_COMMANDS = ("edit", "sweep", "present", "view", "figure")
# The distribution job traces prescriptions through these commands of both installed distributions and screens the
# imported Project with the packaged DFX profile.
DIST_COMMANDS = ("import-prescription", "summary", "dfx")
# Development mains: the lens starting-point example (scripts/lens_workflow_smoke.py runs these Kit commands) and
# tests/test_lens_workflow.py.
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
    ".gitattributes", ".github/workflows/ci.yml", "scripts/ci_plan.py",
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
    "scripts/dev_env.py": ("dist", "mains"),
    "scripts/changed_cases.py": ("cases",),
    "scripts/verified_tree.py": ("cases",),
    "scripts/lens_workflow_smoke.py": ("mains",),
    "scripts/mains_provenance.py": ("mains",),
}
# pyproject.toml by table: what reads a table when only it changes. Any other change selects every job.
PYPROJECT_TABLES: dict[str, tuple[str, ...]] = {
    "dependency-groups": ("lint", "types", "unit", "package"),  # the development tools of these jobs
    "tool.ruff": ("lint",),
    "tool.mypy": ("types",),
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
        self.windows: set[str] | None = set()  # None: every Windows test file
        self.browser: set[str] = set()  # browser test files, and node ids of the smoke
        self.cases_all = False
        self.appearance_only = False
        self.demo = False  # build the presentation demo
        self.full_sweep = False  # every state of the viewer tests' sweeps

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
        self.windows = None
        self.add("tests", reason)

    def add_browser(self, entries, reason: str) -> None:
        entries = set(entries)
        if entries:
            self.browser |= entries
            self.add("browser", reason)

    def everything(self, reason: str) -> None:
        self.appearance_only = False
        for key in JOBS:
            self.add(key, reason)
        self.all_tests(reason)
        self.add_browser(BROWSER_TESTS, reason)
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
        self._source_facts: dict[str, tuple[set[str], set[str], set[str], bool]] = {}
        self._reach: dict[str, set[str]] = {}
        self._tests: list[str] | None = None
        self._needs_engine: dict[str, bool] = {}
        self._roots: dict[str, set[str]] = {}
        self._near: dict[tuple[str, int], set[str]] = {}

    def text(self, rel: str) -> str:
        if rel not in self._texts:
            try:
                self._texts[rel] = (self.root / rel).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                self._texts[rel] = ""
        return self._texts[rel]

    def test_files(self) -> list[str]:
        """Every file pytest collects under tests/ (test_*.py and *_test.py)."""
        if self._tests is not None:
            return list(self._tests)
        tests = self.root / "tests"
        found = {path for pattern in ("test_*.py", "*_test.py") for path in tests.rglob(pattern)
                 if not any(part.startswith(".") or part == "__pycache__" for part in path.relative_to(tests).parts)}
        self._tests = sorted(path.relative_to(self.root).as_posix() for path in found)
        return list(self._tests)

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
            graph[module] = self._imports(_walk(text), package) | (_named_modules(text) - {module})
        self._graph = graph
        return graph

    def imports_of(self, rel: str) -> set[str]:
        """The Kit modules a file outside the package imports (absolute imports, at any level)."""
        return self._facts(rel)[0]

    def _facts(self, rel: str) -> tuple[set[str], set[str], set[str], bool]:
        """Of a Python file outside the package: the Kit modules it imports, its string constants, the files its imports
        may name (next to it, or under tests/ and scripts/), and whether it iterates COMMANDS."""
        if rel not in self._source_facts:
            nodes = _walk(self.text(rel))
            here = PurePosixPath(rel).parent.as_posix()
            files, iterates = set(), False
            for node in nodes:
                names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                         else [node.module or ""] + [f"{node.module}.{alias.name}" if node.module else alias.name
                                                      for alias in node.names] if isinstance(node, ast.ImportFrom) else [])
                for name in names:
                    parts = name.split(".")
                    files |= {f"{here}/{parts[-1]}.py", "/".join(parts) + ".py"}
                iterates = iterates or isinstance(node, (ast.For, ast.comprehension)) and any(
                    isinstance(part, (ast.Attribute, ast.Name)) and "COMMANDS" in (getattr(part, "attr", None),
                                                                                  getattr(part, "id", None))
                    for part in ast.walk(node.iter))
            strings = {node.value for node in nodes if isinstance(node, ast.Constant) and isinstance(node.value, str)}
            self._source_facts[rel] = self._imports(nodes, ""), strings, files, iterates
        return self._source_facts[rel]

    @staticmethod
    def _imports(nodes: list[ast.AST], package: str) -> set[str]:
        found = set()
        for node in nodes:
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

    def closure(self, roots, *, feed: bool = True) -> set[str]:
        """Modules the roots import, transitively, with every parent package; without ``feed`` not what the optional
        live feed (OPTIONAL_FEED) imports."""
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
                    if feed or name not in OPTIONAL_FEED:
                        pending.extend(graph[name])
        return seen | {""}

    def needs_engine(self, rel: str) -> bool:
        """Does the test file hold a test that needs the Engine or the catalog (it skips without them)? Its own text
        names a marker, or it imports from another module under tests/ a name whose definition there does (a skip mark
        such as ``engine = pytest.mark.skipif(not HAS_ENGINE, ...)``, a fixture that needs the Engine)."""
        if rel not in self._needs_engine:
            self._needs_engine[rel] = bool(ENGINE_MARKERS.search(self.text(rel))) or any(
                self._engine_name(module, name, set()) for module, name in _test_imports(self.text(rel)))
        return self._needs_engine[rel]

    def _engine_name(self, rel: str, name: str, seen: set) -> bool:
        """Does ``name``, as ``rel`` (a module under tests/) defines or imports it, name an Engine marker?"""
        if (rel, name) in seen:
            return False
        seen.add((rel, name))
        text = self.text(rel)
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return False
        for node in tree.body:
            targets = ([node.name] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                       else [t.id for t in node.targets if isinstance(t, ast.Name)] if isinstance(node, ast.Assign)
                       else [node.target.id] if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                       else [])
            if name in targets and ENGINE_MARKERS.search(ast.get_source_segment(text, node) or ""):
                return True
        return any(self._engine_name(module, imported, seen)
                   for module, imported in _test_imports(text) if imported == name)

    def tests_reaching(self, modules, *, distance: int | None = None) -> set[str]:
        """The test files that reach any of the modules, within ``distance`` imports when given (the browser jobs run
        their own)."""
        modules = set(modules)
        return {rel for rel in self.test_files() if rel not in BROWSER_TESTS and modules & (
            self.reach(rel) if distance is None else self.near(rel, distance))}

    def near(self, rel: str, distance: int) -> set[str]:
        """The Kit modules at most ``distance`` imports away from what the file names (``roots``). The command line itself
        runs one command: of what cli.py imports, only its direct imports count."""
        if (rel, distance) not in self._near:
            graph = self.graph()

            def modules(names):
                return {name for name in names if name in graph} | {
                    parent for parent in (name.rpartition(".")[0] for name in names) if parent in graph}

            found = current = modules(self.roots(rel))
            for _ in range(distance):
                current = modules({name for module in current - {"cli", "__main__"} for name in graph[module]}) - found
                found = found | current
            if found & {"cli", "__main__"}:
                found = found | modules(graph["cli"])
            self._near[rel, distance] = found | {""}
        return self._near[rel, distance]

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
        """The Kit modules a test, helper or script reaches: its ``roots`` and what they import, transitively."""
        if rel not in self._reach:
            self._reach[rel] = self.closure(self.roots(rel))
        return self._reach[rel]

    def roots(self, rel: str) -> set[str]:
        """The Kit modules a test, helper or script names: what it imports, also inside code strings (`-c`); the
        commands it runs through the CLI (a command name among its strings, every command when it iterates COMMANDS);
        every module when it walks the package's files; and those of the helpers it imports and the scripts it loads or
        runs by path or by name."""
        if rel in self._roots:
            return self._roots[rel]
        self._roots[rel] = set()  # a cycle adds nothing
        imports, strings, imported_files, iterates_commands = self._facts(rel)
        roots = imports | {name for value in strings for name in _named_modules(value)}
        commands = self.commands()
        runs_cli = roots & {"cli", "__main__"} or any("os_optics_kit" in value or "os-optics-kit" in value
                                                     for value in strings)
        if runs_cli:
            roots |= {"cli", "__main__"} | {commands[word] for value in strings for word in _WORD.findall(value)
                                             if word in commands}
            if iterates_commands:
                roots |= set(commands.values())  # it runs every command
        if runs_cli and strings & {"*.py", "**/*.py"}:  # it reads or copies every module of the package
            roots |= set(self.graph())
        files = set(imported_files)
        python = self.python_files()
        for value in strings:  # files loaded or run by path ("cases/x/workflow.py", "workflow.py") or case scripts by name
            name = value.lstrip("./")
            if value.endswith(".py"):
                files |= {path for path in python if path == name or path.endswith("/" + name)}
                roots |= {module for path in self.package_files() if path.endswith("/" + name)
                          for module in [self.module_of(path)] if module is not None}
            elif _STEM.fullmatch(value):
                files |= {path for path in python if path.startswith("cases/") and path.endswith(f"/{value}.py")}
        roots = {root for root in roots if root is not None}
        for other in sorted(files & set(python) - {rel}):
            if PurePosixPath(other).name.startswith("test_") and other.startswith("tests/"):
                # a helper taken from another test file: what it imports, not what that file's tests run
                roots |= self.imports_of(other)
            else:
                roots |= self.roots(other)
        self._roots[rel] = roots
        return roots

    def package_files(self) -> list[str]:
        return [f"{PACKAGE}{module.replace('.', '/') or '__init__'}.py" for module in self.graph()] + [
            path.relative_to(self.root).as_posix() for path in (self.root / PACKAGE).rglob("__init__.py")]

    def command_closure(self, commands, *, feed: bool = True) -> set[str]:
        """The modules the given commands reach through the CLI and their imports."""
        key = (tuple(commands), feed)
        if key not in self._closures:
            table = self.commands()
            self._closures[key] = self.closure(
                {"cli", "__main__"} | {table.get(name) for name in commands} - {None}, feed=feed)
        return self._closures[key]

    def windows_readers(self, modules: set[str], reaching: set[str]) -> set[str]:
        """The Windows tests a change to the Kit modules runs, of the test files that reach it (WINDOWS_TESTS)."""
        graph = self.graph()
        tree = {module for module in graph if module == WINDOWS_PACKAGE or module.startswith(WINDOWS_PACKAGE + ".")}
        tree |= {name for module in set(tree) for name in graph[module]} | set(WINDOWS_COMMANDS)
        tests = reaching & set(self.windows_tests())
        return tests if modules & tree else {rel for rel in tests if modules & self.imports_of(rel)}


_WORD = re.compile(r"[A-Za-z][\w-]*")
_STEM = re.compile(r"[a-z][a-z0-9_]*")
_MODULE_NAME = re.compile(r"\bos_optics_kit((?:\.\w+)*)")


def _test_imports(source: str) -> list[tuple[str, str]]:
    """(file, name) for each name a source imports from a module under tests/ (``from tests.x import a``, ``from x
    import a`` beside it)."""
    found = []
    for node in _walk(source):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            parts = node.module.split(".")
            if parts[0] == "tests" and len(parts) > 1:
                parts = parts[1:]
            elif len(parts) > 1 or parts[0] in ("os_optics_kit", "scripts"):
                continue
            found += [(f"tests/{'/'.join(parts)}.py", alias.name) for alias in node.names]
    return found


def _walk(source: str) -> list[ast.AST]:
    """Every syntax node of a Python source (none when it does not parse)."""
    try:
        return list(ast.walk(ast.parse(source)))
    except SyntaxError:
        return []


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
    distance = NEAR if event == "pull_request" else None
    base_texts = base_texts or {}
    # Any additional file, missing base, invalid entry or structural edit keeps the usual coverage.
    if paths and set(paths) <= LIVE_PROFILES and all(
        not (repo.root / path).is_symlink() and _appearance_values_only(path, base_texts.get(path), repo.text(path))
        for path in paths
    ):
        plan.appearance_only = True
        reason = ", ".join(paths) + " (values only: Live rays and instruments in Chrome)"
        for key in ("repository", "package"):
            plan.add(key, reason)
        plan.add_browser(LIVE_PROFILE_TESTS, reason)
        return plan
    case_names = existing_cases(repo.root)
    tests_available = set(repo.test_files())
    for path in paths:
        pure = PurePosixPath(path)
        top = pure.parts[0] if pure.parts else ""
        why = path
        if path.startswith(DEMO_DEFINITION) or path.startswith(DEMO_CASE) and pure.suffix != ".md" and not (
                PurePosixPath(*pure.parts[2:]).as_posix().startswith(CASE_RECORDS)):
            _demo(plan, why)
        if path in SHARED:
            plan.everything(why)
            continue
        if path.endswith(".py"):
            plan.add("lint", why)
        if path == "pyproject.toml":
            _pyproject(plan, repo.text(path), base_texts.get(path), why)
            continue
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
            if plan.windows is not None:
                plan.windows |= readers & set(repo.windows_tests())
            plan.add_tests(readers - BROWSER_TESTS, why)
            plan.add_browser(readers & BROWSER_TESTS, why)
            continue
        if top == "docs" and not markdown:  # data next to the prose: contracts, examples, fixtures
            plan.add("repository", why)
            _doc_data(plan, repo, path, why)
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
            for key in ("tests", "tools", "cases"):
                plan.add(key, why)
            plan.all_tests(why)
            plan.add_browser(BROWSER_SMOKE, why)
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
                if key == "browser":
                    plan.add_browser(BROWSER_SMOKE, why)
                elif key != "windows":  # selected by its test files, below
                    plan.add(key, why)
            if path == DEMO:
                plan.demo = True
                plan.add_browser(PRESENTATION_TESTS, why)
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
                plan.add_browser(BROWSER_TESTS, why)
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
            if not PurePosixPath(*pure.parts[2:]).as_posix().startswith(CASE_RECORDS):
                plan.add_browser(repo.mentions([f"cases/{name}", f'"{name}"']) & BROWSER_TESTS, why)
            continue
        if top == "skills":
            plan.add("package", why)
            if not markdown:
                relative = PurePosixPath(*pure.parts[2:]).as_posix() if len(pure.parts) > 2 else pure.name
                readers = repo.mentions([relative, pure.name]) | set(SKILL_READERS)
                plan.add_tests(readers - BROWSER_TESTS, why)
                plan.add_browser(readers & BROWSER_TESTS, why)
            if any(path == prefix or (prefix.endswith("/") and path.startswith(prefix)) for prefix in MAINS_INPUTS):
                plan.add("mains", why)
            continue
        if top == "templates" or path in ("skills.json", "cases.json"):
            plan.add("package", why)
            readers = repo.mentions([pure.name, "templates", "contrib"] if top == "templates" else [pure.name])
            plan.add_tests(readers - BROWSER_TESTS, why)
            plan.add_browser(readers & BROWSER_TESTS, why)
            continue
        if path.startswith(PACKAGE):
            modules = repo.readers_of(path) or [repo.module_of(path)]
            if path.endswith(".py"):
                plan.add("types", why)
            plan.add("package", why)
            # Deleted or moved away (a .py file the checkout no longer has): no module of the checkout is it any more,
            # so nothing reaches it through the import graph. What still imports it stands in for it, and the test files
            # that still name it are selected: they fail where the unit job may skip them before the import.
            gone = set(modules) if path.endswith(".py") and not (repo.root / path).exists() else set()
            importers = {module for module, names in repo.graph().items() if gone & names}
            named = {rel for rel in repo.test_files() if gone & repo.roots(rel)} if gone else set()
            affected = set(modules) | importers
            if DYNAMIC & affected:  # loaded by a name no import states: every consumer
                plan.all_tests(why)
                plan.add("tools", why)
            else:
                reaching = repo.tests_reaching(affected, distance=distance) | (named - BROWSER_TESTS)
                page_file = path.startswith(PAGE_FILES)
                if page_file:  # the server hands these files out; no Python code runs them
                    reaching = {rel for rel in reaching if PAGE_READERS.search(repo.text(rel)) or pure.name in repo.text(rel)}
                plan.add_tests(reaching, why)
                if plan.windows is not None and not page_file:
                    plan.windows |= repo.windows_readers(affected, reaching) | named & set(repo.windows_tests())
                if not page_file and affected & repo.check_reach():
                    plan.add("tools", why)
            if path in EVERY_CASE:
                plan.add("cases", why)
                plan.cases_all = True
            plan.add_browser(named & BROWSER_TESTS, why)
            _package_browser(plan, repo, path, affected, why)
            commands = repo.commands()
            if affected & {commands[name] for name in DEMO_COMMANDS if name in commands}:
                _demo(plan, why)
            if affected & repo.command_closure(DIST_COMMANDS, feed=False):
                plan.add("dist", why)
            if affected & repo.command_closure(MAINS_COMMANDS, feed=False):
                plan.add("mains", why)
            continue
        plan.everything(why)  # no rule knows this file
    return plan


def _demo(plan: Plan, why: str) -> None:
    """Build the presentation demo; it runs in the first browser job, so at least the smoke runs."""
    plan.demo = True
    plan.add_browser(BROWSER_SMOKE, why + " (the presentation demo)")


def _doc_data(plan: Plan, repo: Repository, path: str, why: str) -> None:
    """A file under docs/ that is not Markdown (a published contract, an example, a fixture): the test files that name
    it or its folder, as a path or as joined segments (ROOT / "docs" / "examples" / "dfx"), directly or through a helper
    under tests/, and those that name a script under scripts/ that reads it, with that script's jobs."""
    pure = PurePosixPath(path)
    names = [path] + ([pure.parent.as_posix()] if len(pure.parts) > 2 else [])
    patterns = [re.compile(r"\s*/\s*".join(rf"""['"]{re.escape(part)}['"]""" for part in PurePosixPath(name).parts))
                for name in names]
    readers = repo.readers(names, patterns)
    for script in repo.python_files():
        text = repo.text(script)
        if script.startswith("scripts/") and (any(name in text for name in names)
                                              or any(pattern.search(text) for pattern in patterns)):
            readers |= repo.readers(*_names(script))
            for key in SCRIPT_JOBS.get(script, ()):
                if key == "browser":
                    plan.add_browser(BROWSER_SMOKE, why)
                elif key != "windows":
                    plan.add(key, why)
    if readers:
        plan.add("unit", why)
    plan.add_tests(readers - BROWSER_TESTS, why)
    if plan.windows is not None:
        plan.windows |= readers & set(repo.windows_tests())
    plan.add_browser(readers & BROWSER_TESTS, why)


def _package_browser(plan: Plan, repo: Repository, path: str, modules: set[str], why: str) -> None:
    """The browser tests a changed file of the package runs: the whole suite of the pages or figures it is part of, the
    smoke when they only reach it."""
    relative = path[len(PACKAGE):]
    if path == RELEASE_PREPARATION:
        plan.full_sweep = plan.demo = True
        plan.add_browser(BROWSER_TESTS, why + " (release preparation)")
        return
    if relative in FIGURE_SOURCES:
        plan.add_browser({*FIGURE_TESTS, *BROWSER_SMOKE}, why)
    elif relative.startswith(VIEWER_SOURCES):
        plan.add_browser({*VIEWER_TESTS, *BROWSER_SMOKE}, why)
    if relative in PRESENTATION_SOURCES:
        plan.demo = True
        plan.add_browser({*PRESENTATION_TESTS, *BROWSER_SMOKE}, why)
    if modules & (repo.command_closure(BROWSER_COMMANDS) | repo.closure(
            name for rel in VIEWER_TESTS for name in repo.imports_of(rel))):
        plan.add_browser(BROWSER_SMOKE, why)


def _pyproject(plan: Plan, text: str, base_text: str | None, why: str) -> None:
    """Select by the tables that changed (PYPROJECT_TABLES); a missing base or any other table selects every job."""
    try:
        head, base = tomllib.loads(text), tomllib.loads(base_text or "")
    except tomllib.TOMLDecodeError:
        head = base = {}
    changed = set()
    for table in PYPROJECT_TABLES:
        parts = table.split(".")
        found = []
        for document in (head, base):
            for part in parts[:-1]:
                document = document.get(part) or {}
            found.append(document.pop(parts[-1], None))
        if found[0] != found[1]:
            changed.add(table)
    if not base or head != base:
        plan.everything(why)
        return
    for table in sorted(changed):
        for key in PYPROJECT_TABLES[table] + ("repository",):
            plan.add(key, f"{why}: {table}")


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
            if key == "browser":  # another Engine draws other pages; another catalog feeds the same ones
                plan.add_browser(BROWSER_TESTS if "tests" in BASELINE_FIELDS[field] else BROWSER_SMOKE, reason)
            else:
                plan.add(key, reason)
        if "tests" in BASELINE_FIELDS[field]:
            plan.all_tests(reason)
        if "cases" in BASELINE_FIELDS[field]:
            plan.cases_all = True


def _test_file(plan: Plan, repo: Repository, path: str, why: str) -> None:
    if path in BROWSER_TESTS:  # and the browser tests that use it as their library
        plan.add_browser({path} | (repo.mentions(*_names(path)) & BROWSER_TESTS), why)
    else:
        plan.add_tests([path], why)
        if plan.windows is not None:
            plan.windows |= {path} & set(repo.windows_tests())
    if path in repo.default_check_argv():
        plan.add("tools", why)
    if path in MAINS_INPUTS:
        plan.add("mains", why)


def _by_mention(plan: Plan, repo: Repository, path: str, why: str) -> None:
    """A helper, fixture or script: the tests that name it, and the jobs whose checks name it."""
    pure = PurePosixPath(path)
    readers = repo.readers(*_names(path))
    plan.add_tests(readers - BROWSER_TESTS, why)
    if plan.windows is not None:
        plan.windows |= readers & set(repo.windows_tests())
    plan.add_browser(readers & BROWSER_TESTS, why)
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


def _file(entry: str) -> str:
    return entry.split("::")[0]


def browser_shards(plan: Plan, repo: Repository) -> list[dict]:
    """The browser jobs of a plan: the selected tests, a long file split by its tests in BROWSER_SECONDS, packed longest
    first into the fewest jobs of about SHARD_SECONDS. ``tests`` holds the pytest arguments of the job."""
    files = {entry for entry in plan.browser if "::" not in entry and entry in repo.test_files()}
    split = {entry for entry in BROWSER_SECONDS if "::" in entry and _file(entry) in files}
    seconds = {entry: BROWSER_SECONDS.get(entry, UNMEASURED_SECONDS) for entry in files | split}
    seconds |= {entry: BROWSER_SMOKE.get(entry, UNMEASURED_SECONDS) for entry in plan.browser
                if "::" in entry and _file(entry) not in files}
    if not seconds:
        return []
    jobs: list[list[str]] = [[] for _ in range(math.ceil(sum(seconds.values()) / SHARD_SECONDS))]
    for entry in sorted(seconds, key=lambda entry: (-seconds[entry], entry)):
        min(jobs, key=lambda job: sum(seconds[other] for other in job)).append(entry)
    found = []
    for index, job in enumerate(sorted(jobs, key=lambda job: min(job)), 1):
        whole = {entry for entry in job if "::" not in entry}
        arguments = sorted(whole) + sorted(entry for entry in job if "::" in entry and _file(entry) not in whole)
        arguments += [f"--deselect={entry}" for entry in sorted(split - set(job)) if _file(entry) in whole]
        found.append({"name": f"{index} of {len(jobs)}", "tests": " ".join(arguments),
                      "seconds": sum(seconds[entry] for entry in job)})
    return found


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
    if event == "push" and paths is not None:
        jobs = {key: reason for key, reason in jobs.items() if key in LANDING_JOBS}
        if plan.browser and not plan.appearance_only:
            plan.browser = set(BROWSER_SMOKE)
        plan.windows, plan.demo, plan.full_sweep = set(), False, False
    # The Windows job runs every selected Windows test file, also one that passes without the Engine (no unit job
    # runs on Windows).
    windows = [rel for rel in repo.windows_tests() if plan.windows is None or rel in plan.windows]
    if windows and "tests" in jobs:
        jobs.setdefault("windows", jobs["tests"])
    else:
        jobs.pop("windows", None)
    if jobs.keys() & ENGINE_JOBS:
        jobs.setdefault("engine", next(jobs[key] for key in JOBS if key in jobs and key in ENGINE_JOBS))
    if "dist" in jobs:
        jobs.setdefault("package", jobs["dist"])
    shards = browser_shards(plan, repo)
    if not shards:
        jobs.pop("browser", None)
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
        # baseline.json (by field), pyproject.toml (by table) and case Markdown (`cases verify` does not read it) were
        # judged above
        cases = select_cases([path for path in paths or [] if path not in ("baseline.json", "pyproject.toml") and not (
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
        "browser_shards": shards,
        "demo": plan.demo and bool(shards),
        "full_sweep": plan.full_sweep,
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
        if base and (path.endswith(".md") or path in ("baseline.json", "pyproject.toml") or path in LIVE_PROFILES):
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
        if key == "browser" and runs:
            extra = [text for on, text in ((result["full_sweep"], "every state"), (result["demo"], "demo")) if on]
            detail += f" ({'; '.join([job['tests'] for job in result['browser_shards']] + extra)})"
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
                             f"browser_shards={json.dumps(result['browser_shards'], separators=(',', ':'))}\n"
                             f"demo={json.dumps(result['demo'])}\n"
                             f"full_sweep={json.dumps(result['full_sweep'])}\n"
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


def serial_args(group: int | None, files: str, repo: Repository | None = None) -> list[str]:
    """The SERIAL_TESTS of one group's selected files (every one without a group: the unit job), to run alone after the
    parallel tests."""
    repo = repo or Repository()
    if group is None:
        return list(SERIAL_TESTS)
    ignored = {arg.removeprefix("--ignore=") for arg in pytest_args(group, files, repo)}
    return [entry for entry in SERIAL_TESTS if _file(entry) in repo.test_files() and _file(entry) not in ignored]


def parallel_args(group: int | None, files: str, repo: Repository | None = None) -> list[str]:
    """``pytest_args`` without the SERIAL_TESTS; empty when nothing else is selected."""
    repo = repo or Repository()
    args = pytest_args(group, files, repo) if group is not None else []
    alone = {entry for entry in SERIAL_TESTS if "::" not in entry}
    left = set(repo.test_files()) - alone - {arg.removeprefix("--ignore=") for arg in args}
    if not left:
        return []
    ignored = sorted(alone - {arg.removeprefix("--ignore=") for arg in args})
    return args + [f"--ignore={rel}" for rel in ignored] + [
        f"--deselect={entry}" for entry in SERIAL_TESTS if "::" in entry and _file(entry) in left]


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
    choose = {"serial": serial_args, "parallel": parallel_args, None: pytest_args}[args.part]
    try:
        print(" ".join(choose(args.group, args.files)))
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
    pytest.add_argument("--part", choices=("parallel", "serial"), help="the tests to run with parallel workers, or the "
                                                                      "SERIAL_TESTS to run alone after them")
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
