"""scripts/mains_provenance.py: the Kit, Engine and Lens commits a development-mains run used, and the check that
the environment holds exactly their wheels (offline: no engine, no lens, no network)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import mains_provenance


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
