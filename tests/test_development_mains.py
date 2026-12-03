"""The "Development mains" CI job and scripts/mains_provenance.py (offline: no engine, no lens, no network).

The job checks GitHub main to main: the Kit tree under test, os-optics main and os-optics-lens main, each built from
source as a wheel into one new environment, run the lens starting-point workflow example. It must never depend on the
engine gate, a PyPI release, a tag or a catalog service, must run on pull requests, pushes to main and the merge queue,
and the release-baseline engine job must no longer install Lens into its environment.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import mains_provenance

ROOT = Path(__file__).resolve().parents[1]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
JOB = "development-mains"


def job(name):
    match = re.search(rf"(?ms)^  {re.escape(name)}:\n.*?(?=^  [\w-]+:\n|\Z)", CI)
    assert match, name
    return match.group(0)


def steps(job_text):
    """Every step of a job, as text, from its "- " line to the next."""
    body = job_text[job_text.index("\n    steps:\n"):]
    return re.findall(r"(?ms)^      - .*?(?=^      - |\Z)", body)


def step(job_text, name):
    found = [s for s in steps(job_text) if re.search(rf"(?m)^      - name: {re.escape(name)}$", s)]
    assert len(found) == 1, name
    return found[0]


class DevelopmentMainsJob(unittest.TestCase):
    def setUp(self):
        self.job = job(JOB)

    def test_runs_on_pull_requests_pushes_to_main_and_the_merge_queue(self):
        triggers = CI[CI.index("\non:\n"):CI.index("\npermissions:")]
        self.assertIn("\n  pull_request:\n  push:\n    branches: [main]\n  merge_group:\n", triggers)
        header = self.job.split("\n    steps:")[0]
        # no job-level condition anywhere in the job, and no step whose failure would leave the check green
        self.assertNotRegex(self.job, r"(?m)^    if:")
        self.assertNotIn("continue-on-error", self.job)
        self.assertIn("    name: Development mains (Kit, Engine and Lens built from source)\n", header)
        self.assertIn("    needs: setup\n", header)
        # nothing in the job is gated on the event: the pull request and main run the same check
        self.assertNotIn("github.event_name", self.job)

    def test_independent_of_the_engine_gate_releases_tags_and_the_catalog_service(self):
        code = "\n".join(line for line in self.job.splitlines() if not line.lstrip().startswith("#"))
        for text in ("engine-gate", "engine_gate", "baseline.json", "check_alignment", "verified_version",
                     "candidate_version", "format('v", "tags/", "PIP_INDEX_URL", "${{ secrets", "opensci-optics.com",
                     "--catalog", "catalog sync", "catalog-sync"):
            with self.subTest(text=text):
                self.assertNotIn(text, code)
        # no OpenSci distribution is ever named as an index requirement: only wheel files are installed
        for line in self.job.splitlines():
            if "pip install" in line:
                with self.subTest(line=line.strip()):
                    self.assertNotRegex(line, r"pip install[^\n]*\bos-optics")
                    self.assertNotIn("--no-deps", line)

    def test_three_sources_on_main_built_as_wheels_into_a_new_environment(self):
        checkouts = [s for s in steps(self.job) if "uses: actions/checkout@" in s]
        self.assertEqual(len(checkouts), 3)
        kit, engine, lens = checkouts
        # the Kit is the tree under test (the default ref: merge commit, main on push), with its merge parents
        self.assertNotIn("repository:", kit)
        self.assertNotIn("ref:", kit)
        self.assertIn("path: kit\n", kit)
        self.assertIn("fetch-depth: 2\n", kit)
        for text, repository, path in ((engine, "JunLin615/os-optics", "engine"),
                                       (lens, "JunLin615/os-optics-lens", "lens")):
            with self.subTest(repository=repository):
                self.assertIn(f"repository: {repository}\n", text)
                self.assertRegex(text, r"\n +ref: main\n")
                self.assertIn(f"path: {path}\n", text)
        built = step(self.job, "Build the Kit, Engine and Lens wheels from their checkouts")
        self.assertIn("for source in kit engine lens; do", built)
        self.assertIn('python -m build --wheel --outdir "$RUNNER_TEMP/mains-wheels/$source" "$source"', built)
        self.assertIn('test "${#wheels[@]}" -eq 1', built)
        install = step(self.job, "Install the three wheels into a new environment")
        self.assertIn('python -m venv "$MAINS_ENV"', install)
        self.assertIn('"$MAINS_ENV/bin/python" -m pip install "$RUNNER_TEMP"/mains-wheels/{kit,engine,lens}/*.whl',
                      install)
        self.assertIn("MAINS_ENV: ${{ github.workspace }}/mains-env", self.job)

    def test_the_three_commits_are_recorded_and_the_environment_is_checked_before_the_example(self):
        record = re.sub(r"\\\n\s+", "", step(
            self.job, "Record the three commits and check the environment holds exactly those wheels"))
        self.assertIn('"$MAINS_ENV/bin/python" kit/scripts/mains_provenance.py --kit kit --engine engine --lens lens',
                      record)
        for source in ("kit", "engine", "lens"):
            self.assertIn(f'--wheel "$RUNNER_TEMP"/mains-wheels/{source}/*.whl', record)
        self.assertIn('--summary "$GITHUB_STEP_SUMMARY"', record)
        self.assertNotIn("if:", record)  # a failed check stops the job before the example
        names = [re.search(r"(?m)^      - name: (.*)$", s) for s in steps(self.job)]
        order = [m.group(1) for m in names if m]
        self.assertLess(order.index("Record the three commits and check the environment holds exactly those wheels"),
                        order.index("Lens starting-point workflow example, with no catalog service"))

    def test_the_complete_example_runs_with_no_catalog_service(self):
        example = step(self.job, "Lens starting-point workflow example, with no catalog service")
        self.assertIn("id: example\n", example)
        self.assertNotIn("    if:", example)
        self.assertIn('"$MAINS_ENV/bin/python" kit/scripts/lens_workflow_smoke.py "$MAINS_RUN/lens-workflow"', example)
        # no pipe (no pipefail in the default shell): the smoke's exit code stays the step's
        self.assertIn('> "$MAINS_RUN/lens-workflow.json" || status=$?', example)
        self.assertIn('exit "$status"', example)
        self.assertNotRegex(example, r"lens_workflow_smoke\.py[^\n]*\|")
        tests = step(self.job, "Lens workflow tests in the same environment")
        self.assertIn('OS_OPTICS_KIT_REQUIRE_LENS: "1"', tests)
        self.assertIn('"$MAINS_ENV/bin/python" -m pytest tests/test_lens_workflow.py', tests)
        for text in (example, tests):
            self.assertIn("OPENSCI_CATALOG_DIR: ${{ runner.temp }}/mains-catalog", text)
            self.assertIn('OPENSCI_CATALOG_CHECK_INTERVAL: "0"', text)
            self.assertIn("OPENSCI_CATALOG_URL: http://127.0.0.1:9", text)
            self.assertIn("OPENSCI_API_URL: http://127.0.0.1:9", text)
        # the store starts empty and must stay empty: the example does not need a catalog release
        self.assertIn('mkdir -p "$OPENSCI_CATALOG_DIR"', example)
        self.assertIn('find "$OPENSCI_CATALOG_DIR" -type f -print -quit', example)
        upload = step(self.job, "Preserve the sources, transcript and every command's output")
        self.assertIn("if: ${{ !cancelled() }}", upload)
        self.assertIn("name: development-mains", upload)
        self.assertIn("path: run-mains/", upload)

    def test_the_release_gated_engine_job_no_longer_installs_lens(self):
        engine = job("engine")
        for text in ("os-optics-lens", "paired-lens", "lens_workflow_smoke", "lens-wheel", "lens-workflow"):
            with self.subTest(text=text):
                self.assertNotIn(text, engine)
        self.assertEqual(CI.count("scripts/lens_workflow_smoke.py"), 1)
        self.assertEqual(CI.count("repository: JunLin615/os-optics-lens"), 1)
        # the required check keeps its name and the gate still selects its engine
        self.assertIn("    name: Engine checks (published os-optics)\n", engine)
        self.assertIn("needs: [setup, package, engine-gate]", engine)


def _git_repository(path: Path, parents: int = 1) -> list[str]:
    """A repository at ``path`` whose HEAD has ``parents`` parents (2: a merge commit); returns the commits."""
    def run(*args):
        return subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    path.mkdir()
    run("init", "-q", "-b", "main")
    run("config", "user.email", "test@example.invalid")
    run("config", "user.name", "Test")
    run("config", "commit.gpgsign", "false")
    (path / "a.txt").write_text("a\n")
    run("add", "a.txt")
    run("commit", "-q", "-m", "a")
    if parents == 2:
        run("checkout", "-q", "-b", "side")
        (path / "b.txt").write_text("b\n")
        run("add", "b.txt")
        run("commit", "-q", "-m", "b")
        run("checkout", "-q", "main")
        (path / "c.txt").write_text("c\n")
        run("add", "c.txt")
        run("commit", "-q", "-m", "c")
        run("merge", "-q", "--no-ff", "-m", "merge", "side")
    return [run("rev-parse", "HEAD"), run("log", "-1", "--format=%P")]


class MainsProvenance(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.wheels = {}
        for name, version in (("os_optics_kit", "0.6.0"), ("os_optics", "0.15.0"), ("os_optics_lens", "0.1.0")):
            path = self.tmp / f"{name}-{version}-py3-none-any.whl"
            path.write_bytes(f"wheel {name}".encode())
            self.wheels[name] = path

    def described(self, name):
        return mains_provenance.wheel(self.wheels[name])

    def installed_from(self, name, **changes):
        expected = self.described(name)
        found = {"version": expected["version"],
                 "direct_url": {"url": expected["url"], "archive_info": {
                     "hash": f"sha256={expected['sha256']}", "hashes": {"sha256": expected["sha256"]}}}}
        found.update(changes)
        return found

    def test_wheel_names_versions_and_digests(self):
        kit = self.described("os_optics_kit")
        self.assertEqual((kit["role"], kit["distribution"], kit["version"]), ("kit", "os-optics-kit", "0.6.0"))
        self.assertEqual(kit["sha256"], hashlib.sha256(b"wheel os_optics_kit").hexdigest())
        self.assertTrue(kit["url"].startswith("file://"))
        # as pip records it: a symbolic link on the way is kept, not resolved
        link = self.tmp / "link"
        link.symlink_to(self.tmp, target_is_directory=True)
        linked = mains_provenance.wheel(link / self.wheels["os_optics_kit"].name)
        self.assertEqual(linked["url"], (link / self.wheels["os_optics_kit"].name).as_uri())
        self.assertEqual(linked["sha256"], kit["sha256"])
        self.assertEqual(self.described("os_optics")["role"], "engine")
        self.assertEqual(self.described("os_optics_lens")["distribution"], "os-optics-lens")
        other = self.tmp / "numpy-2.3.0-cp314-cp314-linux_x86_64.whl"
        other.write_bytes(b"x")
        for path, code in ((other, "WHEEL_UNKNOWN"), (self.tmp / "missing.whl", "WHEEL_MISSING")):
            with self.subTest(code=code), self.assertRaises(mains_provenance.Refused) as caught:
                mains_provenance.wheel(path)
            self.assertEqual(caught.exception.code, code)

    def test_an_install_from_that_wheel_passes_and_anything_else_fails(self):
        expected = self.described("os_optics")
        self.assertEqual(mains_provenance.problems_of(expected, self.installed_from("os_optics")), [])
        # pip's older direct_url.json form carries only "hash"
        only_hash = self.installed_from("os_optics")
        del only_hash["direct_url"]["archive_info"]["hashes"]
        self.assertEqual(mains_provenance.problems_of(expected, only_hash), [])
        cases = {
            "not installed": None,
            "from an index": {"version": "0.15.0", "direct_url": None},
            "another version": self.installed_from("os_optics", version="0.14.0"),
            "another file": self.installed_from("os_optics", direct_url={
                "url": "file:///elsewhere/os_optics-0.15.0-py3-none-any.whl",
                "archive_info": {"hashes": {"sha256": expected["sha256"]}}}),
            "another digest": self.installed_from("os_optics", direct_url={
                "url": expected["url"], "archive_info": {"hashes": {"sha256": "0" * 64}}}),
            "an editable checkout": self.installed_from("os_optics", direct_url={
                "url": "file:///src/os-optics", "dir_info": {"editable": True}}),
        }
        for label, found in cases.items():
            with self.subTest(label):
                problems = mains_provenance.problems_of(expected, found)
                self.assertTrue(problems)
                self.assertTrue(all("os-optics" in p for p in problems))

    def test_main_records_three_commits_and_the_merge_parents(self):
        kit_commit, kit_parents = _git_repository(self.tmp / "kit", parents=2)
        engine_commit, _ = _git_repository(self.tmp / "engine")
        lens_commit, _ = _git_repository(self.tmp / "lens")
        installed = {self.described(name)["distribution"]: self.installed_from(name) for name in self.wheels}
        out, summary = self.tmp / "out" / "sources.json", self.tmp / "summary.md"
        argv = ["--kit", str(self.tmp / "kit"), "--engine", str(self.tmp / "engine"), "--lens", str(self.tmp / "lens"),
                *(item for path in self.wheels.values() for item in ("--wheel", str(path))),
                "--out", str(out), "--summary", str(summary)]
        with patch.object(mains_provenance, "installed", installed.get), \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(mains_provenance.main(argv), 0)
        document = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(stdout.getvalue()), document)
        self.assertEqual(document["status"], "OK")
        self.assertEqual({role: document["sources"][role]["commit"] for role in ("kit", "engine", "lens")},
                         {"kit": kit_commit, "engine": engine_commit, "lens": lens_commit})
        self.assertEqual(document["sources"]["kit"]["parents"], kit_parents.split())
        self.assertEqual(len(document["sources"]["kit"]["parents"]), 2)
        self.assertTrue(all(document["wheels"][role]["installed"] for role in ("kit", "engine", "lens")))
        table = summary.read_text(encoding="utf-8")
        for commit in (kit_commit, engine_commit, lens_commit, *kit_parents.split()):
            self.assertIn(commit, table)
        # one distribution from an index: exit 1, named
        installed["os-optics-lens"] = {"version": "0.1.0", "direct_url": None}
        out.unlink()
        with patch.object(mains_provenance, "installed", installed.get), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mains_provenance.main(argv), 1)
        document = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(document["status"], "FAILED")
        self.assertFalse(document["wheels"]["lens"]["installed"])
        self.assertIn("os-optics-lens", " ".join(document["problems"]))

    def test_refusals(self):
        for repo in ("kit", "engine", "lens"):
            _git_repository(self.tmp / repo)
        base = ["--kit", str(self.tmp / "kit"), "--engine", str(self.tmp / "engine"), "--lens", str(self.tmp / "lens"),
                "--out", str(self.tmp / "x.json")]
        wheels = [item for path in self.wheels.values() for item in ("--wheel", str(path))]
        cases = {
            "WHEEL_MISSING": base + wheels[:4],
            "WHEEL_DUPLICATE": base + wheels + wheels[:2],
            "CHECKOUT_MISSING": [*base[:4], "--lens", str(self.tmp / "nowhere"), *base[6:], *wheels],
            "CHECKOUT_UNREADABLE": [*base[:4], "--lens", str(self.tmp), *base[6:], *wheels],
        }
        for code, argv in cases.items():
            with self.subTest(code=code), contextlib.redirect_stderr(io.StringIO()) as stderr, \
                    contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(mains_provenance.main(argv), 4)
            self.assertEqual(json.loads(stderr.getvalue())["error"]["code"], code)
            self.assertEqual(stdout.getvalue(), "")
        self.assertFalse((self.tmp / "x.json").exists())


if __name__ == "__main__":
    unittest.main()
