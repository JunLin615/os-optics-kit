"""Offline tests of the CI plan (scripts/ci_plan.py): the jobs a change selects and the run it accepts (no engine)."""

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

from scripts import ci_plan, changed_cases

ROOT = Path(__file__).resolve().parents[1]
KEYS = tuple(ci_plan.JOBS)
PROSE_PATHS = ("README.md", "CONTRIBUTING.md", "CHANGELOG.md", "docs/engine-alignment.md",
               ".github/pull_request_template.md", ".github/ISSUE_TEMPLATE/x.yml")
SHARED_PATHS = ("baseline.json", "pyproject.toml", ".gitattributes", ".github/workflows/ci.yml", "scripts/ci_plan.py",
                "scripts/changed_cases.py")
UNKNOWN_PATHS = ("new-top-level.toml", "conftest.py", "cases/README.md", ".github/actions/setup/action.yml",
                 "scripts/run.sh")


def _selected(result) -> set:
    return {key for key, runs in result["run"].items() if runs}


def _git_available() -> bool:
    return shutil.which("git") is not None


class RealRepositoryPlanTests(unittest.TestCase):
    """plan_paths + outputs on this checkout."""

    @classmethod
    def setUpClass(cls):
        cls.repo = ci_plan.Repository(ROOT)
        cls.groups = ci_plan.groups(cls.repo)
        cls.cases = sorted(changed_cases.existing_cases(ROOT))

    def plan(self, *paths, event="pull_request", base_texts=None):
        paths = list(paths)
        plan = ci_plan.plan_paths(paths, self.repo, event=event, base_texts=base_texts)
        return ci_plan.outputs(plan, self.repo, event=event, paths=paths)

    def group_of(self, rel):
        return [index + 1 for index, group in enumerate(self.groups) if rel in group]

    def files_of(self, result):
        return set(result["test_files"].split())

    def assert_everything(self, result):
        self.assertEqual(set(result["run"]), set(KEYS))
        self.assertTrue(all(result["run"].values()), result["run"])
        self.assertEqual(result["test_files"], "all")
        self.assertEqual(result["test_groups"], [index + 1 for index, group in enumerate(self.groups) if group])
        self.assertTrue(result["cases_all"])
        self.assertEqual(result["cases"], self.cases)

    def test_the_run_has_one_flag_per_job(self):
        self.assertEqual(set(self.plan("README.md")["run"]), set(KEYS))

    def test_ordinary_prose_selects_no_job(self):
        for paths in [[path] for path in PROSE_PATHS] + [list(PROSE_PATHS), []]:
            with self.subTest(paths=paths):
                result = self.plan(*paths)
                self.assertEqual(_selected(result), set())
                self.assertEqual(result["test_groups"], [])
                self.assertEqual(result["test_files"], "")
                self.assertFalse(result["cases_all"])
                self.assertEqual(result["cases"], [])

    def test_a_document_with_a_runnable_example_selects_the_test_that_runs_it(self):
        for path in ("docs/en/studies.md", "docs/zh-CN/studies.md"):
            with self.subTest(path=path):
                result = self.plan(path)
                self.assertEqual(_selected(result), {"unit", "engine", "tests"})
                self.assertEqual(result["test_files"], "tests/test_docs_examples.py")
                self.assertEqual(result["test_groups"], self.group_of("tests/test_docs_examples.py"))

    def test_a_document_holding_a_parsed_command_selects_its_reader(self):
        result = self.plan("docs/en/modulator.md")
        self.assertIn("unit", _selected(result))
        self.assertIn("tests", _selected(result))
        self.assertIn("tests/test_modulator_place.py", self.files_of(result))

    def test_a_command_the_base_held_selects_its_reader(self):
        # README.md holds no such command now; the base version of the file did (the command was removed).
        base = {"README.md": "Run `os-optics-kit modulator analyze cases/x` to check.\n"}
        result = self.plan("README.md", base_texts=base)
        self.assertEqual(_selected(result), {"unit", "engine", "tests"})
        self.assertEqual(result["test_files"], "tests/test_modulator_place.py")

    def test_one_test_file_selects_that_file_and_its_group(self):
        result = self.plan("tests/test_sfr.py")
        self.assertLessEqual({"lint", "unit", "repository", "engine", "tests"}, _selected(result))
        self.assertFalse(_selected(result) & {"types", "package", "cases", "browser", "dist", "mains"})
        self.assertEqual(result["test_files"], "tests/test_sfr.py")
        self.assertEqual(result["test_groups"], self.group_of("tests/test_sfr.py"))
        self.assertEqual(len(result["test_groups"]), 1)

    def test_a_browser_test_file_selects_the_browser_job_and_no_test_group(self):
        for path in sorted(ci_plan.BROWSER_TESTS):
            with self.subTest(path=path):
                result = self.plan(path)
                self.assertTrue(result["run"]["browser"])
                self.assertTrue(result["run"]["engine"])
                self.assertFalse(result["run"]["tests"])
                self.assertEqual(result["test_groups"], [])
                self.assertEqual(result["test_files"], "")

    def test_the_lens_workflow_test_selects_the_development_mains(self):
        result = self.plan("tests/test_lens_workflow.py")
        self.assertTrue(result["run"]["mains"])
        self.assertIn("tests/test_lens_workflow.py", self.files_of(result))

    def test_one_case_selects_that_case_and_its_readers(self):
        result = self.plan("cases/sonnar-telephoto-lens/expected.json")
        selected = _selected(result)
        self.assertLessEqual({"cases", "repository", "package", "engine", "unit"}, selected)
        self.assertFalse(selected & {"tools", "browser", "dist", "mains", "lint", "types"})
        self.assertFalse(result["cases_all"])
        self.assertEqual(result["cases"], ["sonnar-telephoto-lens"])
        self.assertNotEqual(result["test_files"], "all")
        readers = {rel for rel in ci_plan.CASE_READERS if (ROOT / rel).is_file()}
        self.assertTrue(readers)
        self.assertLessEqual(readers, self.files_of(result))
        self.assertLess(self.files_of(result), {rel for group in self.groups for rel in group})

    def test_the_presentation_demo_case_selects_the_browser_and_tools_jobs(self):
        result = self.plan("cases/beam-expander/expected.json")
        self.assertTrue(result["run"]["browser"])
        self.assertTrue(result["run"]["tools"])
        self.assertTrue(result["run"]["cases"])
        self.assertEqual(result["cases"], ["beam-expander"])
        self.assertNotEqual(result["test_files"], "all")

    def test_a_file_moved_between_cases_selects_both_cases(self):
        # git diff --no-renames lists a move as the deleted and the added path
        result = self.plan("cases/beam-expander/images/extra.png", "cases/ideal-lens-focus/images/extra.png")
        self.assertEqual(result["cases"], ["beam-expander", "ideal-lens-focus"])
        self.assertFalse(result["cases_all"])
        self.assertTrue(result["run"]["cases"])

    def test_a_deleted_case_is_not_verified(self):
        result = self.plan("cases/no-such-case-anymore/CASE.md")
        self.assertFalse(result["run"]["cases"])
        self.assertEqual(result["cases"], [])
        self.assertFalse(result["cases_all"])

    def test_a_deleted_test_file_is_dropped_from_the_test_files(self):
        result = self.plan("tests/test_sfr.py", "tests/test_removed_for_good.py")
        self.assertEqual(result["test_files"], "tests/test_sfr.py")
        alone = self.plan("tests/test_removed_for_good.py")
        self.assertEqual(alone["test_files"], "")
        self.assertEqual(alone["test_groups"], [])
        self.assertFalse(alone["run"]["tests"])
        self.assertFalse(alone["run"]["engine"])

    def test_a_leaf_kit_module_runs_the_suite_but_not_the_command_jobs_it_cannot_reach(self):
        result = self.plan("tools/os_optics_kit/sfr.py")
        selected = _selected(result)
        self.assertLessEqual({"lint", "types", "unit", "repository", "package", "engine", "tests", "tools"}, selected)
        self.assertFalse(selected & {"browser", "dist", "mains", "cases"})
        self.assertEqual(result["test_files"], "all")
        self.assertEqual(result["test_groups"], [index + 1 for index, group in enumerate(self.groups) if group])
        self.assertEqual(result["cases"], [])
        self.assertFalse(result["cases_all"])

    def test_a_presentation_module_selects_the_browser_job(self):
        result = self.plan("tools/os_optics_kit/present.py")
        self.assertTrue(result["run"]["browser"])
        self.assertTrue(result["run"]["tests"])

    def test_a_prescription_import_module_selects_the_distribution_job(self):
        result = self.plan("tools/os_optics_kit/import_prescription.py")
        self.assertTrue(result["run"]["dist"])
        self.assertTrue(result["run"]["package"])
        self.assertTrue(result["run"]["engine"])

    def test_a_module_cases_verify_uses_selects_every_case(self):
        modules = sorted(path for path in changed_cases.EVERY_CASE if path.startswith(ci_plan.PACKAGE))
        self.assertTrue(modules)
        for path in modules:
            with self.subTest(path=path):
                result = self.plan(path)
                self.assertTrue(result["run"]["cases"])
                self.assertTrue(result["cases_all"])
                self.assertEqual(result["cases"], self.cases)

    def test_a_viewer_asset_selects_the_browser_job_without_type_checks(self):
        for path in ("tools/os_optics_kit/viewer/assets/viewer.js", "tools/os_optics_kit/viewer/assets/engine-boot.js"):
            with self.subTest(path=path):
                result = self.plan(path)
                self.assertTrue(result["run"]["browser"])
                self.assertTrue(result["run"]["package"])
                self.assertFalse(result["run"]["types"])
                self.assertFalse(result["run"]["lint"])

    def test_shared_inputs_and_unknown_files_select_every_job_and_case(self):
        for path in SHARED_PATHS + UNKNOWN_PATHS:
            with self.subTest(path=path):
                self.assert_everything(self.plan(path))
                self.assert_everything(self.plan("README.md", path, "tests/test_sfr.py"))

    def test_a_change_that_cannot_be_listed_selects_everything(self):
        for event in ci_plan.EVENTS:
            with self.subTest(event=event):
                plan = ci_plan.plan_paths(None, self.repo, event=event)
                self.assert_everything(ci_plan.outputs(plan, self.repo, event=event, paths=None))

    def test_every_event_selects_alike(self):
        paths = ("cases/sonnar-telephoto-lens/expected.json", "tests/test_sfr.py")
        expected = self.plan(*paths)
        for event in ci_plan.EVENTS:
            with self.subTest(event=event):
                self.assertEqual(self.plan(*paths, event=event), expected)

    def test_the_lens_starting_point_inputs_select_the_development_mains(self):
        for path in ("scripts/lens_workflow_smoke.py", "skills/optical-design/workflows/lens-starting-point.md",
                     "skills/optical-design/workflows/lens-starting-point/example.md"):
            with self.subTest(path=path):
                self.assertTrue(self.plan(path)["run"]["mains"])
        self.assertIn("tests/test_lens_workflow.py", self.files_of(self.plan("scripts/lens_workflow_smoke.py")))

    def test_repository_scripts_select_the_jobs_that_run_them(self):
        dist_check = self.plan("scripts/check_dist.py")
        self.assertTrue(dist_check["run"]["package"])
        self.assertFalse(dist_check["run"]["dist"])
        prescription = self.plan("scripts/check_prescription_dist.py")
        self.assertLessEqual({"dist", "package", "engine", "lint", "repository"}, _selected(prescription))
        self.assertFalse(_selected(prescription) & {"browser", "mains", "cases"})

    def test_the_engine_gate_selects_every_engine_job_and_case(self):
        result = self.plan("scripts/engine_gate.py")
        self.assertLessEqual(set(ci_plan.ENGINE_JOBS) | {"engine"}, _selected(result))
        self.assertEqual(result["test_files"], "all")
        self.assertTrue(result["cases_all"])

    def test_the_alignment_runner_selects_the_jobs_that_build_it(self):
        for path in sorted(ci_plan.RUNNER):
            with self.subTest(path=path):
                result = self.plan(path)
                self.assertLessEqual({"engine", "tests", "tools", "cases", "browser"}, _selected(result))
                self.assertEqual(result["test_files"], "all")
                self.assertTrue(result["cases_all"])

    def test_a_skill_page_selects_the_skill_readers_and_the_package(self):
        result = self.plan("skills/optical-design/tools/modulator.md")
        self.assertTrue(result["run"]["package"])
        readers = {rel for rel in ci_plan.SKILL_READERS if (ROOT / rel).is_file()} - ci_plan.BROWSER_TESTS
        self.assertLessEqual(readers, self.files_of(result))
        self.assertNotEqual(result["test_files"], "all")

    def test_a_test_helper_selects_the_tests_that_import_it(self):
        result = self.plan("tests/workflow_fixtures.py")
        self.assertIn("tests/test_modulator_place.py", self.files_of(result))
        self.assertNotEqual(result["test_files"], "all")

    def test_a_conftest_under_tests_runs_every_test_and_the_browser_job(self):
        result = self.plan("tests/conftest.py")
        self.assertEqual(result["test_files"], "all")
        self.assertTrue(result["run"]["tests"] and result["run"]["browser"] and result["run"]["engine"])

    def test_a_package_data_file_selects_the_jobs_of_the_modules_that_read_it(self):
        # skill_history.json is read by skills.py only, which no prescription command imports.
        self.assertEqual(self.repo.readers_of("tools/os_optics_kit/skill_history.json"), ["skills"])
        result = self.plan("tools/os_optics_kit/skill_history.json")
        self.assertEqual(result["test_files"], "all")
        self.assertFalse(result["run"]["dist"])
        self.assertFalse(result["run"]["types"])


class TemporaryRepositoryPlanTests(unittest.TestCase):
    """plan_paths on a small repository built for the test."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for rel in ("tests/test_modulator_place.py", "tests/test_other.py"):
            self.write(rel, "def test_nothing():\n    pass\n")

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def plan(self, *paths, base_texts=None):
        repo = ci_plan.Repository(self.root)
        plan = ci_plan.plan_paths(list(paths), repo, base_texts=base_texts)
        return ci_plan.outputs(plan, repo, event="pull_request", paths=list(paths))

    def test_a_markdown_page_holding_a_parsed_command_selects_the_test_that_parses_it(self):
        self.write("docs/en/guide.md", "```bash\nos-optics-kit modulator analyze run --x 1\n```\n")
        self.write(".github/pull_request_template.md", "os-optics-kit modulator analyze run\n")
        for path in ("docs/en/guide.md", ".github/pull_request_template.md"):
            with self.subTest(path=path):
                result = self.plan(path)
                self.assertTrue(result["run"]["unit"])
                self.assertTrue(result["run"]["tests"])
                self.assertEqual(result["test_files"], "tests/test_modulator_place.py")
                self.assertEqual(result["test_groups"], [len(ci_plan.groups(ci_plan.Repository(self.root)))])

    def test_a_markdown_page_without_the_command_now_or_at_the_base_selects_nothing(self):
        self.write("docs/en/guide.md", "Prose only.\n")
        result = self.plan("docs/en/guide.md", base_texts={"docs/en/guide.md": "Still prose.\n"})
        self.assertEqual(_selected(result), set())
        removed = self.plan("docs/en/guide.md", base_texts={"docs/en/guide.md": "os-optics-kit modulator analyze x\n"})
        self.assertEqual(removed["test_files"], "tests/test_modulator_place.py")


class GroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = ci_plan.Repository(ROOT)
        cls.groups = ci_plan.groups(cls.repo)

    def test_every_collected_test_file_runs_in_exactly_one_place(self):
        files = self.repo.test_files()
        self.assertTrue(files)
        placed = [rel for group in self.groups for rel in group] + sorted(ci_plan.BROWSER_TESTS & set(files))
        self.assertEqual(sorted(placed), sorted(files))
        self.assertEqual(len(placed), len(set(placed)))
        self.assertEqual(len(self.groups), len(ci_plan.TEST_GROUPS) + 1)

    def test_pytest_args_for_a_whole_group_ignores_exactly_the_other_files(self):
        files = set(self.repo.test_files())
        for index, group in enumerate(self.groups):
            with self.subTest(group=index + 1):
                args = ci_plan.pytest_args(index + 1, "all", self.repo)
                ignored = {arg.removeprefix("--ignore=") for arg in args}
                self.assertTrue(all(arg.startswith("--ignore=") for arg in args))
                self.assertEqual(ignored, files - set(group))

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

    def test_the_pytest_args_command_fails_for_a_missing_group(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ci_plan.main(["pytest-args", "--group", str(len(self.groups) + 1)]), 1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ci_plan.main(["pytest-args", "--group", "1"]), 0)
        self.assertEqual(out.getvalue().split(), ci_plan.pytest_args(1, "all", self.repo))


class CodeQLTests(unittest.TestCase):
    def test_push_schedule_and_unlisted_changes_always_analyze(self):
        for language in ("python", "actions"):
            for event in ("push", "schedule", "merge_group"):
                with self.subTest(language=language, event=event):
                    self.assertTrue(ci_plan.codeql_needed(language, event, ["README.md"]))
            self.assertTrue(ci_plan.codeql_needed(language, "pull_request", None))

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
                self.assertEqual(ci_plan.main(["codeql", "--language", "python", "--event", "push"]), 0)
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
                self.assertTrue(all(json.loads(values["run"]).values()))
                self.assertEqual(values["test_files"], "all")
                self.assertEqual(values["cases_all"], "true")
                self.assertEqual(values["cases"].split(), sorted(changed_cases.existing_cases(ROOT)))
                versions = json.loads(values["python"])
                self.assertEqual(values["newest"], versions[-1])
                self.assertEqual(json.loads(values["test_groups"]), document["test_groups"])
                self.assertRegex(values["tree"], r"^[0-9a-f]{40,64}$")

    def test_an_empty_pull_request_diff_selects_no_job(self):
        values, document = self.plan("--event", "pull_request", "HEAD", "HEAD")
        self.assertEqual(document["paths"], [])
        self.assertFalse(any(json.loads(values["run"]).values()))
        self.assertEqual(json.loads(values["test_groups"]), [])
        self.assertEqual(values["test_files"], "")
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
