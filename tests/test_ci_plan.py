"""Offline tests of the CI plan (scripts/ci_plan.py): the jobs a change selects and the run it accepts (no engine)."""

import ast
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import ci_plan, changed_cases, check_repo

ROOT = Path(__file__).resolve().parents[1]
KEYS = tuple(ci_plan.JOBS)
PROSE_PATHS = ("README.md", "CONTRIBUTING.md", "CHANGELOG.md", "docs/engine-alignment.md",
               ".github/pull_request_template.md", ".github/ISSUE_TEMPLATE/x.yml")
UNKNOWN_PATHS = ("new-top-level.toml", "conftest.py", "cases/README.md", ".github/actions/setup/action.yml",
                 "scripts/run.sh", "pyproject.toml")
# Spelled apart so that this file itself neither needs the Engine nor names the data directory for the planner.
ENGINE_MARKER = "requires_" "engine"
DOC_DATA, DOC_DATA_NAME = next(iter(ci_plan.DOC_DATA.items()))


def _selected(result) -> set:
    return {key for key, runs in result["run"].items() if runs}


def _git_available() -> bool:
    return shutil.which("git") is not None


def _repository_with(files: dict) -> "ci_plan.Repository":
    """This checkout plus the given files (path -> text): test files, helpers and scripts the planner then sees."""
    repo = ci_plan.Repository(ROOT)
    tests = ci_plan.Repository.test_files(repo)
    python = ci_plan.Repository.python_files(repo)
    added = [rel for rel in files if rel.startswith("tests/") and Path(rel).name.startswith("test_")]
    repo.test_files = lambda: sorted(set(tests) | set(added))
    repo.python_files = lambda: sorted(set(python) | {rel for rel in files if rel.endswith(".py")})
    repo._texts.update(files)
    return repo


class PlanTests(unittest.TestCase):
    """plan_paths + outputs on this checkout: what a change selects."""

    @classmethod
    def setUpClass(cls):
        cls.repo = ci_plan.Repository(ROOT)
        cls.groups = ci_plan.groups(cls.repo)

    def plan(self, *paths, base_texts=None, event="pull_request"):
        paths = list(paths)
        plan = ci_plan.plan_paths(paths, self.repo, event=event, base_texts=base_texts)
        return ci_plan.outputs(plan, self.repo, event=event, paths=paths)

    def files_of(self, result):
        return set(result["test_files"].split())

    def browser_of(self, result):
        """The browser test files a plan runs whole (in one job or several), and the nodes it runs of others."""
        arguments = " ".join(job["tests"] for job in result["browser_shards"]).split()
        chosen = {entry for entry in arguments if not entry.startswith("--")}
        files = {entry for entry in chosen if "::" not in entry}
        return files, {entry for entry in chosen if entry.split("::")[0] not in files}

    def assert_everything(self, result, repo=None):
        """Every job, every Engine test and every case; the Windows job whenever there is a Windows test file."""
        windows = (repo or self.repo).windows_tests()
        self.assertTrue(all(runs for key, runs in result["run"].items() if key != "windows"), result["run"])
        self.assertEqual(result["run"]["windows"], bool(windows))
        self.assertEqual(result["windows_files"].split(), windows)
        self.assertEqual(result["test_files"], "all")
        self.assertTrue(result["cases_all"])
        self.assertEqual(self.browser_of(result), (set(ci_plan.BROWSER_TESTS), set()))

    def test_only_numeric_appearance_tuning_selects_the_short_browser_run(self):
        scene, instruments = ci_plan.LIVE_APPEARANCE, ci_plan.LIVE_INSTRUMENTS
        self.assertEqual(ci_plan.LIVE_PROFILES, set(check_repo.LIVE_PROFILES))
        base = {path: self.repo.text(path) for path in ci_plan.LIVE_PROFILES}
        updated = {}
        for path, key in ((scene, "axis"), (instruments, "grid")):
            data = json.loads(base[path])
            data["dark"][key] = 0.9 if data["dark"][key] != 0.9 else 1
            updated[path] = json.dumps(data)
        with patch.dict(self.repo._texts, updated):
            for paths in ([scene], [instruments], [instruments, scene]):
                for event in ci_plan.EVENTS:
                    with self.subTest(paths=paths, event=event):
                        plan = ci_plan.plan_paths(paths, self.repo, event=event, base_texts=base)
                        result = ci_plan.outputs(plan, self.repo, event=event, paths=paths)
                        self.assertTrue(result["appearance_only"])
                        self.assertEqual(_selected(result), {"repository", "package", "engine", "browser"})
                        self.assertFalse(result["test_files"] or result["windows_files"] or result["cases"])
                        self.assertEqual(self.browser_of(result), (set(ci_plan.LIVE_PROFILE_TESTS), set()))
                        self.assertTrue(ci_plan.problems(_needs(result["run"], engine_browser="skipped"), result["run"]))
                        plan.everything("forced full run")
                        self.assertFalse(plan.appearance_only)
            # A mixed change, a missing base or a structural change to either file keeps normal coverage.
            for result in (self.plan(scene, instruments, scene.replace(".json", ".js"), base_texts=base),
                           self.plan(scene, instruments, base_texts={scene: base[scene]}),
                           self.plan(scene, instruments, base_texts={**base, scene: base[scene].replace("axis", "other")})):
                self.assertFalse(result["appearance_only"])
                self.assertTrue({"unit", "browser", "engine"} <= _selected(result))
            self.assert_everything(self.plan(scene, instruments, "scripts/ci_plan.py", base_texts=base))

    def test_appearance_shortcut_refuses_schema_changes_and_invalid_data(self):
        for path in ci_plan.LIVE_PROFILES:
            data = json.loads(self.repo.text(path))
            old = json.dumps(data)
            key = next(iter(data["light"]))
            for text in ("", "null", old, json.dumps(dict(data, version=2)), old.replace(key, "unknown"),
                         old.replace('"version": 1', '"version": 2, "version": 1'),
                         *(json.dumps(dict(data, light={**data["light"], key: v}))
                           for v in (True, None, float("nan"), float("inf"), "red", 99))):
                with self.subTest(path=path, text=text):
                    self.assertFalse(ci_plan._appearance_values_only(path, old, text))
                    self.assertFalse(ci_plan._appearance_values_only(path, text, old))

    def test_ordinary_prose_selects_no_job(self):
        unchanged_code = {path: self.repo.text(path) for path in PROSE_PATHS}  # prose edits around the same code
        self.assertEqual(_selected(self.plan(*PROSE_PATHS, base_texts=unchanged_code)), set())
        self.assertEqual(_selected(self.plan()), set())

    def test_shared_inputs_unknown_files_and_an_unlisted_change_select_everything(self):
        for path in sorted(ci_plan.SHARED) + list(UNKNOWN_PATHS):
            with self.subTest(path=path):
                self.assert_everything(self.plan(path))
        plan = ci_plan.plan_paths(None, self.repo)
        self.assert_everything(ci_plan.outputs(plan, self.repo, event="push", paths=None))

    def test_a_kit_module_selects_the_engine_tests_near_it_and_after_the_merge_every_one_that_reaches_it(self):
        """A pull request runs at least every test file that imports a changed module or a module importing it; the push
        that merges it, every test file that reaches it. A file that passes without the Engine runs in the unit job."""
        graph = self.repo.graph()
        tests = [rel for rel in self.repo.test_files() if rel not in ci_plan.BROWSER_TESTS and self.repo.needs_engine(rel)]
        imports = {rel: self.repo.imports_of(rel) & set(graph) for rel in tests}
        reached = {rel: self.repo.closure(imports[rel]) for rel in tests}
        for path in sorted((ROOT / ci_plan.PACKAGE).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            module = self.repo.module_of(rel)
            near = {test for test in tests if module in imports[test] | {
                name for direct in imports[test] - {"cli", "__main__"} for name in graph[direct]}}
            reaching = {test for test in tests if module in reached[test]}
            for event, expected in (("pull_request", near), ("push", reaching)):
                with self.subTest(module=rel, event=event):
                    result = self.plan(rel, event=event)
                    self.assertTrue(result["test_files"] == "all" or expected <= self.files_of(result),
                                    expected - self.files_of(result))

    def test_a_change_to_the_pages_runs_every_viewer_test(self):
        """Each file below once broke a page in a state that only one viewer test visited."""
        assets = ci_plan.PAGE_FILES
        for name in ("figure-entry.css", "live-history.js", "live-tree.js", "live.css", "live-scene.js"):
            with self.subTest(file=name):
                self.assertTrue((ROOT / assets / name).is_file())
                files, _nodes = self.browser_of(self.plan(assets + name))
                self.assertLessEqual(set(ci_plan.VIEWER_TESTS), files)

    def test_a_change_that_only_reaches_the_pages_runs_the_smoke(self):
        smoke = {entry for entry in ci_plan.BROWSER_SMOKE if "::" not in entry}, {
            entry for entry in ci_plan.BROWSER_SMOKE if "::" in entry}
        result = self.plan("tools/os_optics_kit/workflow_common.py")
        self.assertEqual(self.browser_of(result), smoke)
        self.assertFalse(result["demo"] or result["full_sweep"])
        self.assertFalse(self.plan("tools/os_optics_kit/optical_design/skill_history.json")["demo"])

    def test_figure_and_presentation_code_runs_its_own_suite_and_the_demo_only_there(self):
        figure = self.plan(ci_plan.PAGE_FILES + "figure.js")
        self.assertLessEqual(set(ci_plan.FIGURE_TESTS), self.browser_of(figure)[0])
        self.assertFalse(figure["demo"])
        for name in sorted(ci_plan.PRESENTATION_SOURCES):
            with self.subTest(file=name):
                self.assertTrue((ROOT / ci_plan.PACKAGE / name).is_file())
                result = self.plan(ci_plan.PACKAGE + name)
                self.assertLessEqual(set(ci_plan.PRESENTATION_TESTS), self.browser_of(result)[0])
                self.assertTrue(result["demo"])
        self.assertTrue(self.plan(ci_plan.DEMO)["demo"])
        # the demo's step and its font: the change that alters how the demo is built builds it
        for path in (".github/workflows/ci.yml", ".github/actions/cjk-font/install.sh",
                     ".github/actions/cjk-font/action.yml"):
            with self.subTest(path=path):
                self.assertTrue((ROOT / path).is_file())
                self.assertTrue(self.plan(path)["demo"])
        # what the demo runs: the beam-expander case and the modules of the commands it calls (not their imports)
        commands = self.repo.commands()
        for path in (f"{ci_plan.DEMO_CASE}project.json", f"{ci_plan.DEMO_CASE}studies/beam_expander_swap_l2.json",
                     *(f"{ci_plan.PACKAGE}{commands[name].replace('.', '/')}.py" for name in ci_plan.DEMO_COMMANDS)):
            with self.subTest(path=path):
                self.assertTrue((ROOT / path).is_file())
                result = self.plan(path)
                self.assertTrue(result["demo"] and result["browser_shards"])
        for path in ("scripts/ci_plan.py", "unknown.bin", ".github/workflows/codeql.yml", f"{ci_plan.DEMO_CASE}CASE.md",
                     f"{ci_plan.DEMO_CASE}expected.json", "tools/os_optics_kit/workflow_common.py"):
            with self.subTest(path=path):
                self.assertFalse(self.plan(path)["demo"])

    def test_a_release_preparation_visits_every_state_and_builds_the_demo(self):
        result = self.plan(ci_plan.RELEASE_PREPARATION)
        self.assertEqual(self.browser_of(result), (set(ci_plan.BROWSER_TESTS), set()))
        self.assertTrue(result["full_sweep"] and result["demo"])

    def test_a_merge_runs_the_landing_jobs_with_a_smoke_of_the_pages(self):
        for path in (ci_plan.PAGE_FILES + "live.css", "scripts/ci_plan.py", "tools/os_optics_kit/tree/store.py"):
            with self.subTest(path=path):
                landing, pull = self.plan(path, event="push"), self.plan(path)
                self.assertLessEqual(_selected(landing), ci_plan.LANDING_JOBS)
                self.assertLessEqual(_selected(landing), _selected(pull))
                self.assertEqual(sorted(entry for job in landing["browser_shards"] for entry in job["tests"].split()),
                                 sorted(ci_plan.BROWSER_SMOKE))
                self.assertFalse(landing["demo"] or landing["full_sweep"] or landing["windows_files"])

    def test_pyproject_selects_by_the_tables_that_changed(self):
        base = self.repo.text("pyproject.toml")
        for edit, expected in (
                (("[dependency-groups]\n", "[dependency-groups]\nother = []\n"),
                 {"lint", "types", "unit", "package", "repository"}),
                (("[tool.ruff]\n", "[tool.ruff]\npreview = true\n"), {"lint", "repository"}),
                (("[tool.mypy]\n", "[tool.mypy]\nverbosity = 1\n"), {"types", "repository"})):
            text = base.replace(*edit)
            with self.subTest(edit=edit[0]), patch.dict(self.repo._texts, {"pyproject.toml": text}):
                self.assertNotEqual(text, base)
                self.assertEqual(_selected(self.plan("pyproject.toml", base_texts={"pyproject.toml": base})), expected)
        for text in (base.replace("[project]\n", "[project]\nother = 1\n"), "not toml ="):
            with self.subTest(text=text[:20]), patch.dict(self.repo._texts, {"pyproject.toml": text}):
                self.assert_everything(self.plan("pyproject.toml", base_texts={"pyproject.toml": base}))

    def test_an_isolated_module_runs_its_tests_not_the_whole_suite(self):
        result = self.plan("tools/os_optics_kit/sfr.py")
        self.assertIn("tests/test_sfr.py", self.files_of(result))
        self.assertNotIn("tests/test_ray_fans_engine.py", self.files_of(result))
        self.assertFalse(result["cases_all"] or result["cases"])

    def test_the_distribution_job_follows_the_kit_commands_it_runs(self):
        """A change to the module of a Kit command that scripts/check_prescription_dist.py runs on the installed
        distributions, or to the data packaged with it, selects the distribution job; a module none of them reaches
        does not."""
        tree = ast.parse(self.repo.text("scripts/check_prescription_dist.py"))
        commands = {call.args[1].value for call in ast.walk(tree) if isinstance(call, ast.Call) and len(call.args) > 1
                    and all(isinstance(arg, ast.Constant) for arg in call.args[:2])
                    and call.args[0].value == "os-optics-kit"}
        table = self.repo.commands()
        self.assertTrue(commands)
        self.assertLessEqual(commands, set(table))
        for command in sorted(commands):
            path = f"{ci_plan.PACKAGE}{table[command].replace('.', '/')}.py"
            with self.subTest(command=command, path=path):
                self.assertTrue(self.plan(path)["run"]["dist"])
        for path in sorted((ROOT / ci_plan.PACKAGE / "dfx" / "data").rglob("*.*")):
            rel = path.relative_to(ROOT).as_posix()
            with self.subTest(path=rel):
                self.assertTrue(self.plan(rel)["run"]["dist"])
        self.assertFalse(self.plan("tools/os_optics_kit/sfr.py")["run"]["dist"])

    def test_a_file_that_passes_without_the_engine_runs_only_in_the_unit_job(self):
        result = self.plan("tests/test_skills.py")
        self.assertIn("unit", _selected(result))
        self.assertNotIn("tests", _selected(result))

    def test_markdown_selects_by_its_changed_code_not_its_prose(self):
        page = "docs/en/studies.md"
        text = "# Studies\n\nSome prose.\n\n```python\nvalue = 1\n```\n"
        prose = text.replace("Some prose.", "Some prose. A new sentence.")
        self.assertEqual(ci_plan.changed_code(prose, text), [])
        example = text.replace("value = 1", "value = 2")
        with patch.object(self.repo, "text", lambda rel: example if rel == page else ci_plan.Repository.text(self.repo, rel)):
            result = self.plan(page, base_texts={page: text})
        self.assertEqual(self.files_of(result), {"tests/test_docs_examples.py"})
        with patch.object(self.repo, "text", lambda rel: prose if rel == page else ci_plan.Repository.text(self.repo, rel)):
            self.assertEqual(_selected(self.plan(page, base_texts={page: text})), set())

    def test_a_windows_test_file_runs_on_windows_also_without_the_engine(self):
        """A selected Windows test file runs in the Windows job (with the Engine job it needs) whether or not it has a
        test that needs the Engine; on Linux an Engine-free file runs only in the unit job."""
        free, engine = "tests/test_tree_zz_store_probe.py", "tests/test_tree_zz_commands_probe.py"
        repo = _repository_with({free: "def test_lock():\n    pass\n",
                                 engine: f"from workflow_fixtures import {ENGINE_MARKER}\n\n\n"
                                         f"@{ENGINE_MARKER}\ndef test_commit():\n    pass\n"})
        for path, linux in ((free, False), (engine, True)):
            with self.subTest(path=path):
                result = ci_plan.outputs(ci_plan.plan_paths([path], repo), repo, event="pull_request", paths=[path])
                self.assertTrue(result["run"]["windows"] and result["run"]["engine"] and result["run"]["unit"])
                self.assertEqual(result["windows_files"], path)
                self.assertEqual(result["run"]["tests"], linux)
                self.assertEqual(path in result["test_files"].split(), linux)
        self.assertIn(free, [entry for group in ci_plan.groups(repo) for entry in group])
        everything = ci_plan.outputs(ci_plan.plan_paths(["scripts/ci_plan.py"], repo), repo, event="pull_request",
                                     paths=["scripts/ci_plan.py"])
        self.assert_everything(everything, repo)
        self.assertEqual(everything["windows_files"].split(), sorted(repo.windows_tests()))
        self.assertIn(free, everything["windows_files"].split())

    def test_a_test_file_whose_engine_mark_comes_from_another_test_module_needs_the_engine(self):
        """A test file can skip without the Engine through a mark or fixture it imports from another module under tests/
        (``from tests.test_x import engine``); it then runs in the Engine jobs like one that names a marker itself."""
        helper, user, chained, plain = ("tests/test_zz_marks_probe.py", "tests/test_zz_marked_probe.py",
                                        "tests/test_zz_chained_probe.py", "tests/test_zz_plain_probe.py")
        repo = _repository_with({
            helper: "import pytest\nfrom tests.workflow_fixtures import HAS_" "ENGINE\n\n"
                    "engine = pytest.mark.skipif(not HAS_" "ENGINE, reason='no engine')\nVERSION = 1\n",
            user: "from os_optics_kit import sfr\nfrom tests.test_zz_marks_probe import engine\n\n\n"
                  "@engine\ndef test_a():\n    pass\n",
            chained: "from os_optics_kit import sfr\nfrom tests.test_zz_marked_probe import engine\n\n\n"
                     "@engine\ndef test_b():\n    pass\n",
            plain: "from os_optics_kit import sfr\nfrom tests.test_zz_marks_probe import VERSION\n\n\n"
                   "def test_c():\n    pass\n"})
        self.assertTrue(repo.needs_engine(user) and repo.needs_engine(chained))
        self.assertFalse(repo.needs_engine(plain))
        path = f"{ci_plan.PACKAGE}sfr.py"
        result = ci_plan.outputs(ci_plan.plan_paths([path], repo), repo, event="pull_request", paths=[path])
        self.assertLessEqual({user, chained}, set(result["test_files"].split()))
        self.assertNotIn(plain, result["test_files"].split())
        # in this checkout: the imaging studies take their skip mark from tests/test_study_assemblies.py
        for rel in ("tests/test_study_imaging_focus.py", "tests/test_study_common_plane.py"):
            with self.subTest(rel=rel):
                self.assertTrue((ROOT / rel).is_file())
                self.assertTrue(self.repo.needs_engine(rel))

    def test_a_deleted_or_moved_module_selects_the_tests_that_still_import_it(self):
        """A module the checkout no longer has (deleted, or the old side of a move) is in no import graph: the test files
        that still name it are selected, also ones the unit job skips before the import, and so are the tests of what
        still imports it."""
        gone = f"{ci_plan.PACKAGE}zz_gone_module.py"
        probe, tree_probe = "tests/test_zz_gone_probe.py", "tests/test_tree_zz_gone_probe.py"
        text = (f"import pytest\n\npytest.importorskip('os_optics')  # {ENGINE_MARKER}\n"
                "from os_optics_kit import zz_gone_module\n\n\ndef test_x():\n    pass\n")
        repo = _repository_with({probe: text, tree_probe: text})
        self.assertFalse((ROOT / gone).exists())
        result = ci_plan.outputs(ci_plan.plan_paths([gone], repo), repo, event="pull_request", paths=[gone])
        self.assertTrue(result["run"]["tests"] and result["run"]["unit"] and result["run"]["types"])
        self.assertLessEqual({probe, tree_probe}, set(result["test_files"].split()))
        self.assertIn(tree_probe, result["windows_files"].split())
        # sfr.py as if deleted: its own tests and those of the modules that import it
        sfr = f"{ci_plan.PACKAGE}sfr.py"
        importers = {module for module, names in self.repo.graph().items() if "sfr" in names}
        exists = Path.exists
        with patch.object(Path, "exists", lambda path: path != ROOT / sfr and exists(path)):
            deleted = self.plan(sfr)
        self.assertIn("tests/test_sfr.py", self.files_of(deleted))
        self.assertLessEqual(self.repo.tests_reaching(importers, distance=ci_plan.NEAR) - ci_plan.BROWSER_TESTS
                             - {rel for rel in self.repo.test_files() if not self.repo.needs_engine(rel)},
                             self.files_of(deleted))

    def test_a_kit_module_selects_the_windows_tests_that_reach_it(self):
        """The design tree, what it imports and what a Windows test imports select those tests; a module further away does
        not, and nor does a page."""
        probe = "tests/test_tree_zz_probe.py"
        repo = _repository_with({probe: f"from os_optics_kit import workflow_common  # {ENGINE_MARKER}\n\n\n"
                                        "def test_x():\n    pass\n"})
        for path in (f"{ci_plan.PACKAGE}workflow_common.py", "tools/os_optics_kit/tree/store.py"):
            with self.subTest(path=path):
                reached = ci_plan.outputs(ci_plan.plan_paths([path], repo), repo, event="pull_request", paths=[path])
                self.assertTrue(reached["run"]["windows"])
                self.assertEqual(probe in reached["windows_files"].split(), path.endswith("workflow_common.py"))
        for path in ("tools/os_optics_kit/sfr.py", "tests/test_sfr.py", "README.md",
                     ci_plan.PAGE_FILES + "live-tree.js"):
            with self.subTest(path=path):
                result = ci_plan.outputs(ci_plan.plan_paths([path], repo), repo, event="pull_request", paths=[path])
                self.assertFalse(result["run"]["windows"])
                self.assertEqual(result["windows_files"], "")

    def test_only_the_design_tree_and_what_runs_it_select_every_windows_test_that_reaches_them(self):
        """Another module the CLI can load selects the Windows tests that import it, and none when none does."""
        user, other = "tests/test_tree_zz_user_probe.py", "tests/test_tree_zz_other_probe.py"
        text = ("from os_optics_kit import {}\nfrom os_optics_kit.tree import store\n"
                "RUN = ['-m', 'os_optics_kit', 'node', '--reason', 'a clearer view']\n")  # 'view' is a command too
        repo = _repository_with({user: text.format("viewer_tool"), other: text.format("cli")})

        def windows(path):
            result = ci_plan.outputs(ci_plan.plan_paths([path], repo), repo, event="pull_request", paths=[path])
            return set(result["windows_files"].split())

        for name in ("tree/store.py", "tree/nodes.py", "node_tool.py", "_filelock.py", "workflow_common.py",
                     "project_diff.py", "cli.py", "__main__.py"):
            with self.subTest(module=name):
                self.assertTrue((ROOT / ci_plan.PACKAGE / name).is_file())
                self.assertLessEqual({user, other}, windows(ci_plan.PACKAGE + name))
        self.assertIn(user, windows(f"{ci_plan.PACKAGE}viewer_tool.py"))
        self.assertNotIn(other, windows(f"{ci_plan.PACKAGE}viewer_tool.py"))
        for name in ("sweep_parameters.py", "gallery.py", "sfr.py"):
            with self.subTest(module=name):
                self.assertTrue((ROOT / ci_plan.PACKAGE / name).is_file())
                self.assertEqual(windows(ci_plan.PACKAGE + name), set())

    def test_other_data_under_docs_selects_the_tests_and_scripts_that_read_it(self):
        """A file under docs/ that is not Markdown (a contract, an example, a fixture) is read by tests: the test files
        that name it or its folder, as a path or as joined segments, and those that name a script reading it."""
        path_reader, segments_reader, script_reader, other = (
            "tests/test_zz_contract_probe.py", "tests/test_zz_example_probe.py", "tests/test_zz_replay_probe.py",
            "tests/test_zz_unrelated_probe.py")
        script = "scripts/zz_replay_probe.py"
        repo = _repository_with({
            path_reader: f"V = ROOT / 'docs/zz-contracts/v1.json'  # {ENGINE_MARKER}\n\n\ndef test_a():\n    pass\n",
            segments_reader: f'E = ROOT / "docs" / "zz-examples" / "dfx"  # {ENGINE_MARKER}\n\n\ndef test_b():\n    pass\n',
            script: "FIXTURE = ROOT / 'docs/zz-contracts/delivery.json'\n",
            script_reader: f"SCRIPT = 'scripts/zz_replay_probe.py'  # {ENGINE_MARKER}\n\n\ndef test_c():\n    pass\n",
            other: f"# {ENGINE_MARKER}\ndef test_z():\n    pass\n"})
        for path, reader in (("docs/zz-contracts/v1.json", path_reader),
                             ("docs/zz-examples/dfx/project.json", segments_reader),
                             ("docs/zz-contracts/delivery.json", script_reader)):
            with self.subTest(path=path):
                result = ci_plan.outputs(ci_plan.plan_paths([path], repo), repo, event="pull_request", paths=[path])
                self.assertTrue(result["run"]["repository"] and result["run"]["unit"] and result["run"]["tests"])
                self.assertIn(reader, result["test_files"].split())
                self.assertNotIn(other, result["test_files"].split())
        # nothing names it: the repository checks only (sizes, paths, JSON), no test
        nothing = "docs/" + "zz-nothing/x.json"  # (joined here, so that this file does not name it)
        lonely = ci_plan.outputs(ci_plan.plan_paths([nothing], repo), repo, event="pull_request", paths=[nothing])
        self.assertEqual(_selected(lonely), {"repository"})
        # in this checkout: the contracts and examples the tests read
        for path, reader in (("docs/farema/L1.json", "tests/test_farema.py"),
                             ("docs/examples/dfx/project.json", "tests/test_dfx_acceptance.py")):
            with self.subTest(path=path):
                self.assertTrue((ROOT / path).is_file())
                result = self.plan(path)
                self.assertTrue(result["run"]["unit"])
                self.assertTrue(reader in self.files_of(result) or not self.repo.needs_engine(reader), reader)

    def test_design_tree_data_under_docs_selects_the_tests_that_read_it(self):
        """A fixture or schema file under the design tree's data directory in docs/ (any extension or none) selects
        the tests that name the directory, also through a helper they import; its Markdown stays prose."""
        direct, through, other = ("tests/test_tree_zz_fixture_probe.py", "tests/test_tree_zz_schema_probe.py",
                                  "tests/test_zz_unrelated_probe.py")
        repo = _repository_with({
            direct: f"FIXTURE = '{DOC_DATA}fixture'\n\n\ndef test_x():\n    pass\n",
            "tests/zz_tree_helper_probe.py": f"from pathlib import Path\nSCHEMAS = Path('docs') / '{DOC_DATA_NAME}'\n",
            through: "from zz_tree_helper_probe import SCHEMAS\n\n\ndef test_y():\n    pass\n",
            other: "def test_z():\n    pass\n"})
        for path in (f"{DOC_DATA}schemas/node.schema.json", f"{DOC_DATA}fixture/.os-optics/VERSION",
                     f"{DOC_DATA}fixture/.os-optics/refs/heads/main", f"{DOC_DATA}fixture/.os-optics/events/000001.jsonl",
                     f"{DOC_DATA}fixture-index.json", f"{DOC_DATA}fixture/.os-optics/artifacts/ab/{'a' * 64}.md"):
            with self.subTest(path=path):
                result = ci_plan.outputs(ci_plan.plan_paths([path], repo), repo, event="pull_request", paths=[path])
                self.assertTrue(result["run"]["repository"] and result["run"]["unit"] and result["run"]["windows"])
                self.assertTrue({direct, through} <= set(result["windows_files"].split()))
                self.assertNotIn(other, result["windows_files"].split())
        readme = f"{DOC_DATA}README.md"
        prose = ci_plan.outputs(ci_plan.plan_paths([readme], repo, base_texts={readme: ""}), repo,
                                event="pull_request", paths=[readme])
        self.assertFalse(prose["run"]["windows"] or prose["run"]["tests"] or prose["run"]["repository"])

    def test_a_script_selects_the_tests_that_load_it_through_a_helper(self):
        script, probe = "scripts/zz_fixture_probe.py", "tests/test_tree_zz_script_probe.py"
        repo = _repository_with({
            script: "print('fixture')\n",
            "tests/zz_script_helper_probe.py": "GENERATOR = 'scripts/zz_fixture_probe.py'\n",
            probe: "import zz_script_helper_probe\n\n\ndef test_x():\n    pass\n"})
        result = ci_plan.outputs(ci_plan.plan_paths([script], repo), repo, event="pull_request", paths=[script])
        self.assertTrue(result["run"]["windows"])
        self.assertEqual(result["windows_files"], probe)

    def test_the_baseline_selects_by_the_fields_that_changed(self):
        base = json.loads(self.repo.text("baseline.json"))

        def changed(edit):
            head = json.loads(json.dumps(base))
            edit(head)
            text = json.dumps(head, indent=2)
            with patch.object(self.repo, "text", lambda rel: text if rel == "baseline.json"
                              else ci_plan.Repository.text(self.repo, rel)):
                return self.plan("baseline.json", base_texts={"baseline.json": json.dumps(base, indent=2)})

        catalog = changed(lambda d: d["catalog"].update(version="2099-01-01.1"))
        self.assertTrue(catalog["cases_all"] and catalog["run"]["tools"])
        self.assertFalse(catalog["run"]["tests"] or catalog["run"]["mains"] or catalog["run"]["lint"])
        self.assertTrue(catalog["run"]["browser"])
        engine = changed(lambda d: d["engine"].update(verified_version="9.9.9"))
        self.assertEqual(engine["test_files"], "all")
        self.assertEqual(self.browser_of(engine)[0], set(ci_plan.BROWSER_TESTS))
        self.assertFalse(engine["run"]["mains"])
        self.assertEqual(_selected(changed(lambda d: d.update(kit_version="9.9.9"))), {"unit", "repository", "package"})
        self.assert_everything(changed(lambda d: d.update(python=[*d["python"][:-1], "3.99"])))
        self.assert_everything(changed(lambda d: d.update(new_field=1)))


class GroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = ci_plan.Repository(ROOT)
        cls.groups = ci_plan.groups(cls.repo)

    def test_every_test_runs_in_exactly_one_place(self):
        """Each top-level class or test function of every test file runs in one group, or in the browser job."""
        files = self.repo.test_files()
        nodes = {node for rel in files for node in ci_plan._top_level_nodes(self.repo, rel)}
        placed = [node for rel in sorted(ci_plan.BROWSER_TESTS & set(files))
                  for node in ci_plan._top_level_nodes(self.repo, rel)]
        for index in range(len(self.groups)):
            args = ci_plan.pytest_args(index + 1, "all", self.repo)
            ignored = {arg.removeprefix("--ignore=") for arg in args if arg.startswith("--ignore=")}
            deselected = {arg.removeprefix("--deselect=") for arg in args if arg.startswith("--deselect=")}
            placed += [node for rel in files if rel not in ignored
                       for node in ci_plan._top_level_nodes(self.repo, rel) if node not in deselected]
        self.assertEqual(sorted(placed), sorted(nodes))
        self.assertEqual(len(self.groups), len(ci_plan.TEST_GROUPS) + 1)

    def test_every_browser_test_file_belongs_to_a_browser_suite(self):
        """A *_browser.py test needs Chrome: an Engine test group would only skip it (and report green)."""
        files = set(self.repo.test_files())
        self.assertLessEqual({rel for rel in files if rel.endswith("_browser.py")}, ci_plan.BROWSER_TESTS)
        self.assertLessEqual(ci_plan.BROWSER_TESTS, files)

    def test_the_browser_jobs_run_each_selected_test_once(self):
        """However the selected tests are packed into jobs, pytest runs each top-level test of a selected file, and each
        selected node, in exactly one of them."""
        for name, entries in (("every test", ci_plan.BROWSER_TESTS), ("smoke", ci_plan.BROWSER_SMOKE),
                              ("viewer and smoke", {*ci_plan.VIEWER_TESTS, *ci_plan.BROWSER_SMOKE}),
                              ("one file", ["tests/test_viewer_browser.py"])):
            with self.subTest(selection=name):
                plan = ci_plan.Plan()
                plan.add_browser(entries, name)
                files = {entry for entry in entries if "::" not in entry}
                expected = {node for rel in files for node in ci_plan._top_level_nodes(self.repo, rel)} | {
                    entry for entry in entries if "::" in entry}
                ran = []
                for job in ci_plan.browser_shards(plan, self.repo):
                    arguments = job["tests"].split()
                    # pytest deselects every node id that starts with the given one
                    skipped = tuple(arg.removeprefix("--deselect=") for arg in arguments if arg.startswith("--deselect="))
                    for entry in arguments:
                        if "::" in entry and not entry.startswith("--"):
                            ran.append(entry)
                        elif not entry.startswith("--"):
                            ran += [node for node in ci_plan._top_level_nodes(self.repo, entry)
                                    if not (skipped and node.startswith(skipped))]
                self.assertEqual(sorted(ran), sorted(expected))

    def test_the_tests_named_one_by_one_exist(self):
        for entry in {*ci_plan.BROWSER_SMOKE, *ci_plan.BROWSER_SECONDS, *ci_plan.SERIAL_TESTS}:
            with self.subTest(entry=entry):
                rel, _, node = entry.partition("::")
                self.assertIn(rel, self.repo.test_files())
                for part in filter(None, node.split("::")):
                    self.assertRegex(self.repo.text(rel), rf"(?m)^\s*(?:async )?(?:def|class) {part}\b")

    def test_tests_that_run_alone_run_once_and_not_beside_others(self):
        """The parallel and the serial command of a job together run what the group holds, each test once."""
        everything = set(self.repo.test_files())
        alone = {entry.split("::")[0] for entry in ci_plan.SERIAL_TESTS}
        serial = []
        for group in range(1, len(self.groups) + 1):
            whole = {arg for arg in ci_plan.pytest_args(group, "all", self.repo)}
            parallel = set(ci_plan.parallel_args(group, "all", self.repo))
            mine = ci_plan.serial_args(group, "all", self.repo)
            self.assertEqual({arg.partition("=")[2] for arg in parallel - whole}, set(mine))
            self.assertLessEqual(whole, parallel)
            serial += mine
        self.assertEqual(sorted(serial), sorted(ci_plan.SERIAL_TESTS))
        # the unit job, with no group
        self.assertEqual({arg.partition("=")[2] for arg in ci_plan.parallel_args(None, "all", self.repo)},
                         set(ci_plan.serial_args(None, "all", self.repo)))
        # a selection without any of them, and one that holds nothing else
        last, plain = len(self.groups), sorted(set(self.groups[-1]) - alone)[0]
        self.assertEqual(ci_plan.serial_args(last, plain, self.repo), [])
        self.assertEqual({arg.partition("=")[2] for arg in ci_plan.parallel_args(last, plain, self.repo)},
                         everything - {plain})
        only = "tests/test_tree_stress.py"
        self.assertEqual(ci_plan.parallel_args(last, only, self.repo), [])
        self.assertEqual(ci_plan.serial_args(last, only, self.repo), [only])

    def test_a_class_named_in_a_group_exists(self):
        for entry in (entry for group in ci_plan.TEST_GROUPS for entry in group if "::" in entry):
            with self.subTest(entry=entry):
                self.assertIn(entry, ci_plan._top_level_nodes(self.repo, entry.split("::")[0]))

    def test_pytest_args_with_files_keeps_only_those_of_the_group(self):
        last = len(self.groups)
        chosen = sorted(self.groups[-1])[:2]
        other = self.groups[0][0]
        args = ci_plan.pytest_args(last, " ".join(chosen + [other]), self.repo)
        kept = set(self.repo.test_files()) - {arg.removeprefix("--ignore=") for arg in args}
        self.assertEqual(kept, set(chosen))

    def test_pytest_args_rejects_an_empty_selection_and_a_missing_group(self):
        with self.assertRaises(ValueError):
            ci_plan.pytest_args(1, " ".join(self.groups[-1]), self.repo)
        with self.assertRaises(ValueError):
            ci_plan.pytest_args(1, "", self.repo)
        for group in (0, len(self.groups) + 1, -1):
            with self.subTest(group=group), self.assertRaises(ValueError):
                ci_plan.pytest_args(group, "all", self.repo)

    def test_pytest_args_without_a_group_keeps_exactly_the_listed_files(self):
        chosen = sorted(self.repo.test_files())[:2]
        args = ci_plan.pytest_args(None, " ".join(chosen + ["tests/test_no_such_file.py"]), self.repo)
        self.assertTrue(all(arg.startswith("--ignore=") for arg in args))
        self.assertEqual(set(self.repo.test_files()) - {arg.removeprefix("--ignore=") for arg in args}, set(chosen))
        for files in ("all", "", "tests/test_no_such_file.py"):
            with self.subTest(files=files), self.assertRaises(ValueError):
                ci_plan.pytest_args(None, files, self.repo)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ci_plan.main(["pytest-args"]), 1)

    def test_the_pytest_args_command_fails_for_a_missing_group(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ci_plan.main(["pytest-args", "--group", str(len(self.groups) + 1)]), 1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ci_plan.main(["pytest-args", "--group", "1"]), 0)
        self.assertEqual(out.getvalue().split(), ci_plan.pytest_args(1, "all", self.repo))


class CodeQLTests(unittest.TestCase):
    def test_an_unlisted_diff_or_another_event_always_analyzes(self):
        for language in ("python", "actions"):
            for event in ("pull_request", "push"):
                with self.subTest(language=language, event=event):
                    self.assertTrue(ci_plan.codeql_needed(language, event, None))
            with self.subTest(language=language, event="merge_group"):
                self.assertTrue(ci_plan.codeql_needed(language, "merge_group", ["README.md"]))

    def test_a_push_selects_like_a_pull_request(self):
        self.assertFalse(ci_plan.codeql_needed("python", "push", ["README.md"]))
        self.assertTrue(ci_plan.codeql_needed("python", "push", ["tools/os_optics_kit/sfr.py"]))

    def test_a_pull_request_analyzes_python_only_for_python_files(self):
        self.assertTrue(ci_plan.codeql_needed("python", "pull_request", ["README.md", "tools/os_optics_kit/sfr.py"]))
        self.assertTrue(ci_plan.codeql_needed("python", "pull_request", ["tools/os_optics_kit/stub.pyi"]))
        self.assertFalse(ci_plan.codeql_needed("python", "pull_request", ["README.md", ".github/workflows/ci.yml"]))
        self.assertFalse(ci_plan.codeql_needed("python", "pull_request", []))

    def test_a_pull_request_analyzes_actions_only_for_workflows_and_actions(self):
        self.assertTrue(ci_plan.codeql_needed("actions", "pull_request", [".github/workflows/ci.yml"]))
        self.assertTrue(ci_plan.codeql_needed("actions", "pull_request", [".github/actions/setup/action.yml"]))
        self.assertTrue(ci_plan.codeql_needed("actions", "pull_request", ["action.yaml"]))
        self.assertFalse(ci_plan.codeql_needed("actions", "pull_request", ["tools/os_optics_kit/sfr.py"]))

    def test_a_change_to_the_codeql_workflow_analyzes_both_languages(self):
        for language in ("python", "actions"):
            with self.subTest(language=language):
                self.assertTrue(ci_plan.codeql_needed(language, "pull_request", [".github/workflows/codeql.yml"]))

    def test_the_codeql_command_writes_its_decision(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "output"
            with patch.dict(os.environ, {"GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": ""}), \
                    contextlib.redirect_stdout(io.StringIO()):
                # an all-zero base (a new branch) has no listable diff, so the push analyzes
                self.assertEqual(ci_plan.main(["codeql", "--language", "python", "--event", "push", "0" * 40,
                                               "HEAD"]), 0)
            self.assertEqual(output.read_text(encoding="utf-8"), "analyze=true\n")


def _needs(run, result="success", **overrides):
    needs = {"plan": {"result": "success", "outputs": {}}}
    for key, jobs in ci_plan.JOBS.items():
        for job in jobs:
            needs[job] = {"result": result if run[key] else "skipped", "outputs": {}}
    for job, value in overrides.items():
        if value is None:
            needs.pop(job.replace("_", "-"), None)
        else:
            needs[job.replace("_", "-")] = {"result": value, "outputs": {}}
    return needs


class ProblemsTests(unittest.TestCase):
    selection = {key: key in ("lint", "unit", "repository", "engine", "tests") for key in ci_plan.JOBS}

    def assert_names(self, found, job):
        self.assertTrue(any(problem.startswith(f"{job}:") for problem in found), found)

    def test_selected_jobs_that_succeeded_and_unselected_skipped_jobs_are_accepted(self):
        self.assertEqual(ci_plan.problems(_needs(self.selection), self.selection), [])
        everything = dict.fromkeys(ci_plan.JOBS, True)
        self.assertEqual(ci_plan.problems(_needs(everything), everything), [])
        nothing = dict.fromkeys(ci_plan.JOBS, False)
        self.assertEqual(ci_plan.problems(_needs(nothing), nothing), [])

    def test_an_unselected_job_that_ran_and_succeeded_is_accepted(self):
        self.assertEqual(ci_plan.problems(_needs(self.selection, package="success"), self.selection), [])

    def test_a_plan_that_did_not_succeed_rejects_the_run(self):
        for result in ("failure", "cancelled", "skipped", None):
            with self.subTest(result=result):
                needs = _needs(self.selection)
                if result is None:
                    needs.pop("plan")
                else:
                    needs["plan"]["result"] = result
                found = ci_plan.problems(needs, self.selection)
                self.assertTrue(found)
                self.assert_names(found, "plan")

    def test_an_unreadable_selection_rejects_the_run(self):
        missing_key = {key: value for key, value in self.selection.items() if key != "mains"}
        extra_key = dict(self.selection, other=True)
        for run in (None, "", [], {}, missing_key, extra_key):
            with self.subTest(run=run):
                found = ci_plan.problems(_needs(self.selection), run)
                self.assertTrue(found)
                self.assert_names(found, "plan")

    def test_a_selected_job_that_did_not_succeed_rejects_the_run(self):
        for job in ("ruff", "tests", "repository", "engine-gate", "engine", "engine-tests"):
            for result in ("skipped", "cancelled", "failure", None):
                with self.subTest(job=job, result=result):
                    needs = _needs(self.selection, **{job: result})
                    found = ci_plan.problems(needs, self.selection)
                    self.assertTrue(found)
                    self.assert_names(found, job)

    def test_an_unselected_job_that_failed_rejects_the_run(self):
        for job in ("engine-browser", "package", "development-mains"):
            for result in ("failure", "cancelled"):
                with self.subTest(job=job, result=result):
                    found = ci_plan.problems(_needs(self.selection, **{job: result}), self.selection)
                    self.assertTrue(found)
                    self.assert_names(found, job)

    def test_another_job_that_failed_rejects_the_run(self):
        needs = _needs(self.selection)
        needs["extra-job"] = {"result": "failure"}
        self.assert_names(ci_plan.problems(needs, self.selection), "extra-job")
        needs["extra-job"] = {"result": "skipped"}
        self.assertEqual(ci_plan.problems(needs, self.selection), [])

    def test_the_windows_job_is_required_when_selected(self):
        run = dict(self.selection, windows=True)
        self.assertEqual(ci_plan.problems(_needs(run), run), [])
        for result in ("skipped", "cancelled", "failure", None):
            with self.subTest(result=result):
                self.assert_names(ci_plan.problems(_needs(run, engine_windows=result), run), "engine-windows")
        self.assert_names(ci_plan.problems(_needs(self.selection, engine_windows="failure"), self.selection),
                          "engine-windows")

    def test_the_combined_result_of_a_matrix_job(self):
        # GitHub reports one result for a matrix job: failure when any of its runs failed.
        run = dict(self.selection)
        self.assertEqual(ci_plan.problems(_needs(run, engine_tests="success"), run), [])
        for result in ("failure", "cancelled", "skipped"):
            with self.subTest(result=result):
                self.assert_names(ci_plan.problems(_needs(run, engine_tests=result), run), "engine-tests")

    def test_every_problem_is_reported(self):
        found = ci_plan.problems(_needs(self.selection, ruff="failure", tests="cancelled", package="failure"), self.selection)
        for job in ("ruff", "tests", "package"):
            self.assert_names(found, job)


class ResultCommandTests(unittest.TestCase):
    selection = {key: key in ("unit", "repository") for key in ci_plan.JOBS}

    def result(self, needs, run):
        with tempfile.TemporaryDirectory() as folder:
            summary, output = Path(folder) / "summary.md", Path(folder) / "output"
            env = {"NEEDS": needs if isinstance(needs, str) else json.dumps(needs),
                   "RUN": run if isinstance(run, str) else json.dumps(run),
                   "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(output)}
            out = io.StringIO()
            with patch.dict(os.environ, env), contextlib.redirect_stdout(out):
                code = ci_plan.main(["result"])
            self.assertTrue(summary.read_text(encoding="utf-8").strip())
        document = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(document["accepted"], code == 0)
        self.assertEqual(document["accepted"], not document["problems"])
        return code

    def test_an_accepted_run_exits_zero(self):
        self.assertEqual(self.result(_needs(self.selection), self.selection), 0)

    def test_a_rejected_run_exits_one(self):
        self.assertEqual(self.result(_needs(self.selection, repository="failure"), self.selection), 1)
        self.assertEqual(self.result(_needs(self.selection, tests="skipped"), self.selection), 1)

    def test_an_unreadable_environment_exits_one(self):
        self.assertEqual(self.result("not json", self.selection), 1)
        self.assertEqual(self.result(_needs(self.selection), "not json"), 1)
        self.assertEqual(self.result(_needs(self.selection), ""), 1)


@unittest.skipUnless(_git_available(), "git is not installed")
class ChangedPathsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.org",
                               "-c", "commit.gpgsign=false", *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_a_change_that_cannot_be_listed_is_none(self):
        self.write("README.md", "x\n")
        head = self.commit("first")
        for base in (None, "", "0" * 40, "f" * 40, "no-such-ref"):
            with self.subTest(base=base):
                self.assertIsNone(ci_plan.changed_paths(self.root, base, head))
        self.assertIsNone(ci_plan.changed_paths(self.root, head, None))

    def test_a_move_lists_both_sides_and_a_deletion_its_path(self):
        self.write("cases/a/data.json", '{"value": 1, "padding": "' + "x" * 200 + '"}\n')
        self.write("tests/test_old.py", "def test_x():\n    pass\n")
        self.write("README.md", "x\n")
        base = self.commit("base")
        (self.root / "cases/b").mkdir()
        self.git("mv", "cases/a/data.json", "cases/b/data.json")
        self.git("rm", "-q", "tests/test_old.py")
        self.write("docs/en/new page.md", "y\n")
        head = self.commit("move")
        self.assertEqual(sorted(ci_plan.changed_paths(self.root, base, head)),
                         ["cases/a/data.json", "cases/b/data.json", "docs/en/new page.md", "tests/test_old.py"])
        self.assertEqual(ci_plan.changed_paths(self.root, head, head), [])

    def test_the_diff_starts_at_the_merge_base(self):
        self.write("README.md", "x\n")
        start = self.commit("start")
        self.write("main-only.txt", "m\n")
        base = self.commit("main moves on")
        self.git("checkout", "-q", "-b", "topic", start)
        self.write("topic.txt", "t\n")
        head = self.commit("topic")
        self.assertEqual(ci_plan.changed_paths(self.root, base, head), ["topic.txt"])


@unittest.skipUnless(_git_available() and (ROOT / ".git").exists(), "needs git and a git checkout")
class PlanCommandTests(unittest.TestCase):
    """main(["plan", ...]) on this checkout: the outputs the jobs read."""

    def plan(self, *argv):
        with tempfile.TemporaryDirectory() as folder:
            output, summary = Path(folder) / "output", Path(folder) / "summary.md"
            out = io.StringIO()
            with patch.dict(os.environ, {"GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(summary)}), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(ci_plan.main(["plan", *argv]), 0)
            values = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
            self.assertTrue(summary.read_text(encoding="utf-8").strip())
        return values, json.loads(out.getvalue().strip().splitlines()[-1])

    def test_an_unlisted_push_selects_every_job(self):
        for base in ([], ["0" * 40, "HEAD"]):
            with self.subTest(base=base):
                values, document = self.plan("--event", "push", *base)
                self.assertIsNone(document["paths"])
                self.assertEqual(values["appearance_only"], "false")
                run = json.loads(values["run"])
                self.assertTrue(all(runs for key, runs in run.items() if key != "windows"))
                self.assertEqual(run["windows"], bool(values["windows_files"]))
                self.assertEqual(values["windows_files"].split(), ci_plan.Repository(ROOT).windows_tests())
                self.assertEqual(values["test_files"], "all")
                self.assertEqual(values["cases_all"], "true")
                self.assertEqual(values["cases"].split(), sorted(changed_cases.existing_cases(ROOT)))
                versions = json.loads(values["python"])
                self.assertEqual(values["newest"], versions[-1])
                self.assertEqual(json.loads(values["test_groups"]), document["test_groups"])
                self.assertEqual(json.loads(values["browser_shards"]), document["browser_shards"])
                self.assertEqual((values["demo"], values["full_sweep"]), ("false", "false"))
                self.assertRegex(values["tree"], r"^[0-9a-f]{40,64}$")

    def test_an_empty_pull_request_diff_selects_no_job(self):
        values, document = self.plan("--event", "pull_request", "HEAD", "HEAD")
        self.assertEqual(document["paths"], [])
        self.assertFalse(any(json.loads(values["run"]).values()))
        self.assertEqual(json.loads(values["test_groups"]), [])
        self.assertEqual(json.loads(values["browser_shards"]), [])
        self.assertEqual(values["test_files"], "")
        self.assertEqual(values["windows_files"], "")
        self.assertEqual(values["cases_all"], "false")
        self.assertEqual(values["cases"], "")

    def test_the_paths_command_prints_the_plan(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ci_plan.main(["paths", "README.md", "tests/test_sfr.py"]), 0)
        document = json.loads(out.getvalue())
        self.assertEqual(document["test_files"], "tests/test_sfr.py")
        self.assertTrue(document["run"]["tests"])
        self.assertFalse(document["run"]["cases"])


if __name__ == "__main__":
    unittest.main()
