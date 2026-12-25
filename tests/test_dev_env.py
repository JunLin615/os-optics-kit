"""scripts/dev_env.py: which source a development wheel is built from, and what it then requires (offline: no build)."""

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
import zipfile

from os_optics_kit import _engine
from scripts import dev_env


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                           "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True)
    return done.stdout.strip()


def repository(folder: Path, name: str, files: dict[str, str]) -> str:
    """A repository of a component with one commit; returns the commit."""
    for relative, text in {"pyproject.toml": f'[project]\nname = "{name}"\n', **files}.items():
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative).write_text(text, encoding="utf-8")
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", "--all")
    git(folder, "commit", "-q", "-m", "first")
    return git(folder, "rev-parse", "HEAD")


class DevEnv(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()  # its cleanup also removes Git's read-only object files on Windows
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.engine = self.tmp / "engine"
        self.version_file = self.engine / dev_env.VERSION_FILES["os-optics"][0]
        self.commit = repository(self.engine, "os-optics", {
            dev_env.VERSION_FILES["os-optics"][0]: '__version__ = "0.19.0"\n', "a.py": "a = 1\n"})
        self.new_scratch()

    def new_scratch(self):
        self.scratch = Path(tempfile.mkdtemp(prefix="scratch-", dir=self.tmp))

    def refused(self, code, call, *args):
        with self.assertRaises(dev_env.Refused) as caught:
            call(*args)
        self.assertEqual(caught.exception.code, code)
        return str(caught.exception)

    def test_uncommitted_changes_are_refused_or_recorded(self):
        clean = dev_env.named("os-optics", str(self.engine), False, self.scratch)
        self.assertEqual((clean.record["commit"], clean.suffix()), (self.commit, f"+git.{self.commit[:7]}"))
        self.assertNotIn("local_edits", clean.record)
        (self.engine / "a.py").write_text("a = 2\n", encoding="utf-8")
        (self.engine / "new.py").write_text("n = 1\n", encoding="utf-8")
        self.new_scratch()
        self.assertIn("a.py, new.py", self.refused("LOCAL_EDITS", dev_env.named, "os-optics", str(self.engine), False,
                                                   self.scratch))
        # a named commit does not read the working tree
        committed = dev_env.named("os-optics", f"{self.engine}@main", False, self.scratch).copy(self.tmp / "committed")
        self.assertEqual((committed / "a.py").read_text(encoding="utf-8"), "a = 1\n")
        self.assertFalse((committed / "new.py").exists())
        self.new_scratch()
        status, objects = git(self.engine, "status", "--porcelain"), git(self.engine, "count-objects")
        dirty = dev_env.named("os-optics", str(self.engine), True, self.scratch)
        self.assertEqual(dirty.record["local_edits"], ["a.py", "new.py"])
        self.assertEqual(dirty.suffix(), f"+git.{self.commit[:7]}.d{dirty.record['tree'][:7]}")
        self.assertEqual((dirty.copy(self.tmp / "dirty") / "a.py").read_text(encoding="utf-8"), "a = 2\n")
        # the checkout and its repository are only read
        self.assertEqual((git(self.engine, "status", "--porcelain"), git(self.engine, "count-objects")),
                         (status, objects))

    def test_an_all_digit_commit_gives_the_version_a_wheel_is_named_with(self):
        source = dev_env.Source("os-optics", self.engine, self.commit, {"commit": "0123456" + "a" * 33})
        self.assertEqual(source.suffix(), "+git.123456")

    def test_a_stated_version_is_written_in_its_normal_form(self):
        for text, normal in (("0.10.0", "0.10.0"), ("v0.10.0-rc1", "0.10.0rc1"), ("0.10.0+Git-012", "0.10.0+git.12")):
            self.assertEqual(dev_env.normal_version(text), normal)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = dev_env.main(["--engine", str(self.engine), "--version", "next", "--out", str(self.tmp / "out")])
        self.assertEqual((code, json.loads(err.getvalue())["error"]["code"]), (4, "VERSION_INVALID"))

    def test_a_run_removes_an_earlier_record_but_not_the_one_it_reads(self):
        record = self.tmp / dev_env.RECORD
        other = self.tmp / "sources.json"
        other.write_text("{}", encoding="utf-8")
        for sources, kept in ((record, True), (other, False)):
            record.write_text("{}", encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()) as err:
                code = dev_env.main(["--sources", str(sources), "--out", str(self.tmp), "--revision", "HEAD"])
            self.assertEqual((code, json.loads(err.getvalue())["error"]["code"]), (4, "SOURCE_MISSING"))
            self.assertEqual(record.exists(), kept)

    def test_the_indexes_of_the_kit_wheel_state_its_version(self):
        for name in dev_env.VERSION_FILES[dev_env.KIT]:
            (self.tmp / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dev_env.ROOT / name, self.tmp / name)
        dev_env.set_version(dev_env.KIT, self.tmp, "", "9.9.9")
        stated = {json.loads((self.tmp / name).read_text(encoding="utf-8"))["kit_version"]
                  for name in ("skills.json", "cases.json")}
        self.assertEqual(stated, {"9.9.9"})

    def test_a_source_that_is_not_there_is_refused(self):
        self.refused("REVISION_UNKNOWN", dev_env.named, "os-optics", f"{self.engine}@{'0' * 40}", False, self.scratch)
        self.refused("SOURCE_MISSING", dev_env.listed, "os-optics", {"commits": {}}, self.scratch)
        self.refused("SOURCES_INVALID", dev_env.listed, "os-optics", {"commits": {"os-optics": "main"}}, self.scratch)
        entry = {"commit": self.commit, "path": str(self.engine), "local_edits": ["a.py"], "tree": "0" * 40}
        self.refused("SOURCE_CHANGED", dev_env.listed, "os-optics", {"commits": {"os-optics": entry}}, self.scratch)
        other = dev_env.named("os-optics-lens", str(self.engine), False, self.scratch)
        self.assertIn("is os-optics, not os-optics-lens", self.refused("SOURCE_UNKNOWN", other.copy, self.tmp / "x"))

    def test_a_fetched_commit_comes_from_the_named_repository(self):
        git(self.engine, "config", "uploadpack.allowAnySHA1InWant", "true")
        document = {"commits": {"os-optics": {"repo": self.engine.as_uri(), "commit": self.commit}}}
        source = dev_env.listed("os-optics", document, self.scratch)
        folder = source.copy(self.tmp / "copy")
        dev_env.set_version("os-optics", folder, source.suffix())
        self.assertIn(f'"0.19.0+git.{self.commit[:7]}"',
                      (folder / dev_env.VERSION_FILES["os-optics"][0]).read_text(encoding="utf-8"))
        document["commits"]["os-optics"]["commit"] = "1" * 40
        self.new_scratch()
        self.refused("REVISION_UNKNOWN", dev_env.listed, "os-optics", document, self.scratch)

    def test_a_provided_wheel_must_have_its_recorded_digest(self):
        wheel = self.tmp / "os_optics-0.19.0+git.0123abc-py3-none-any.whl"
        with zipfile.ZipFile(wheel, "w") as archive:
            archive.writestr("os_optics-0.19.0+git.0123abc.dist-info/METADATA",
                             "Metadata-Version: 2.4\nName: os-optics\nVersion: 0.19.0+git.0123abc\n")
        entry = {"commit": self.commit, "path": str(wheel), "sha256": dev_env.mains_provenance.sha256(wheel)}
        document = {"builds": {"os-optics": entry}}
        self.assertEqual(dev_env.provided("os-optics", document, self.tmp)["version"], "0.19.0+git.0123abc")
        self.assertIsNone(dev_env.provided("os-optics-lens", document, self.tmp))
        for commits in ({"os-optics": "1" * 40}, {"os-optics": {"commit": "1" * 40}}):
            self.refused("SOURCES_INVALID", dev_env.provided, "os-optics", {**document, "commits": commits}, self.tmp)
        with wheel.open("ab") as handle:
            handle.write(b"x")
        out, err = io.StringIO(), io.StringIO()
        sources = self.tmp / "sources.json"
        sources.write_text(json.dumps(document), encoding="utf-8")
        with patch.object(dev_env, "kit_source"), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dev_env.main(["--sources", str(sources), "--out", str(self.tmp / "out")])
        self.assertEqual((code, json.loads(err.getvalue())["error"]["code"], out.getvalue()), (4, "WHEEL_CHANGED", ""))
        wheel.unlink()
        self.refused("WHEEL_MISSING", dev_env.provided, "os-optics", document, self.tmp)

    def test_the_published_range_stays_unless_it_excludes_the_engine(self):
        declared = "os-optics>=0.18,<0.19"
        for version, built in (("0.18.0+git.0123abc", declared), ("0.18.4", declared),
                               ("0.19.0+git.0123abc", "os-optics==0.19.0+git.0123abc"),
                               ("0.19.0.dev1", "os-optics==0.19.0.dev1")):
            with self.subTest(version=version):
                text = f'dependencies = ["{declared}", "ezdxf>=1.4,<2"]\n'
                (self.tmp / "pyproject.toml").write_text(text, encoding="utf-8")
                self.assertEqual(dev_env.require_engine(self.tmp, version), {"declared": declared, "built": built})
                self.assertEqual((self.tmp / "pyproject.toml").read_text(encoding="utf-8"),
                                 text.replace(declared, built))

    def test_the_kit_version_names_an_engine_outside_the_published_range(self):
        """Wheels of one Kit commit that differ in the Engine they require differ in version."""
        made = {}

        def build(name, folder, out, commit):
            version = dev_env.VERSION_LINE.search((folder / dev_env.VERSION_FILES[name][0]).read_text(encoding="utf-8"))
            made[name] = version["version"]
            return {"commit": commit, "version": version["version"]}

        def kit(engine, *options):
            self.version_file.write_text(f'__version__ = "{engine}"\n', encoding="utf-8")
            git(self.engine, "commit", "-qam", engine)
            with patch.object(dev_env, "build", side_effect=build), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(dev_env.main(["--engine", str(self.engine), "--revision", "HEAD", "--wheel-only",
                                               "--out", str(self.tmp / "out"), *options]), 0)
            return json.loads(out.getvalue())["builds"][dev_env.KIT]

        declared = kit("9.0.0")["requirement"]["declared"]
        plain = dev_env.Source(dev_env.KIT, dev_env.ROOT, "HEAD", {"commit": git(dev_env.ROOT, "rev-parse", "HEAD")}).suffix()
        seen = set()
        for engine in ("9.0.1", "9.0.2rc1"):
            built = kit(engine)
            self.assertEqual(built["requirement"]["built"], f"os-optics=={made[dev_env.ENGINE]}")
            self.assertTrue(built["version"].endswith(
                f"{plain}.engine.{made[dev_env.ENGINE].replace('+', '.')}"), built["version"])
            self.assertEqual(dev_env.normal_version(built["version"]), built["version"])
            seen.add(built["version"])
        self.assertEqual(len(seen), 2)
        self.assertEqual(kit("9.0.3", "--version", "1.2.3")["version"], "1.2.3")
        inside = kit(re.search(r">=([0-9.]+)", declared)[1] + ".7")  # an Engine the published range admits
        self.assertEqual(inside["requirement"]["built"], declared)
        self.assertTrue(inside["version"].endswith(plain), inside["version"])

    def test_stated_versions_give_a_pair_without_local_versions(self):
        (self.version_file).write_text('__version__ = "9.0.0"\n', encoding="utf-8")
        git(self.engine, "commit", "-qam", "an Engine outside the published range")
        made = {}

        def build(name, folder, out, commit):
            made[name] = {relative: (folder / relative).read_text(encoding="utf-8")
                          for relative in (*dev_env.VERSION_FILES[name], "pyproject.toml")}
            return {"commit": commit, "version": "9.0.0" if name == dev_env.ENGINE else "KIT"}

        argv = ["--engine", str(self.engine), "--revision", "HEAD", "--wheel-only", "--out", str(self.tmp / "out")]
        with patch.object(dev_env, "build", side_effect=build), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(dev_env.main([*argv, "--stated-versions"]), 0)
        record = json.loads(out.getvalue())["builds"][dev_env.KIT]
        self.assertEqual(record["requirement"]["built"], "os-optics==9.0.0")
        self.assertIn('"os-optics==9.0.0"', made[dev_env.KIT]["pyproject.toml"])
        self.assertNotIn("+git", "".join(text for files in made.values() for name, text in files.items()
                                         if name != "pyproject.toml"))
        for other in (["--working-tree"], ["--version", "1.0"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                dev_env.main(["--engine", str(self.engine), "--out", str(self.tmp / "out"), "--stated-versions", *other])

    def test_the_source_archive_is_recorded_with_its_digest(self):
        def build(argv, what, env):
            folder = Path(argv[argv.index("--outdir") + 1])
            folder.mkdir()
            (folder / "os_optics_kit-0.10.0.tar.gz").write_bytes(b"archive")

        with patch.object(dev_env, "run", side_effect=build):
            record = dev_env.build_sdist(self.scratch / "kit", self.tmp)
        self.assertEqual(record, {"file": "os_optics_kit-0.10.0.tar.gz",
                                  "sha256": hashlib.sha256(b"archive").hexdigest()})
        self.assertEqual((self.tmp / record["file"]).read_bytes(), b"archive")

    def test_the_kit_accepts_only_the_engine_its_build_requires(self):
        def supported(installed, requirement):
            with patch("importlib.metadata.requires", return_value=[requirement, "ezdxf<2,>=1.4"]):
                return _engine.engine_supported(installed)

        self.assertTrue(supported("0.99.0+git.0123abc", "os-optics==0.99.0+git.0123abc"))
        self.assertFalse(supported("0.99.0", "os-optics==0.99.0+git.0123abc"))
        self.assertFalse(supported("0.99.0", f"os-optics{_engine.ENGINE_REQUIREMENT}"))
        self.assertFalse(supported(None, "os-optics==0.99.0"))


if __name__ == "__main__":
    unittest.main()
