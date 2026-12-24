"""The distribution check installs the selected Engine (#109): pip's install of each Kit distribution is constrained
to the candidate wheel or to exactly the selected published release, and the installed Engine must have the selected
version and SHA-256; without a selection it installs from the Kit's range."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts import check_prescription_dist as dist

SHA = "69cda8ae734f74335b696b0a2d64a3489adce75946e5d4627cd74f39a738765c"  # os_optics-0.15.0-py3-none-any.whl
NEWER_SHA = "b" * 64


def pip_item(name, version, *, requested, url, sha256=SHA):
    archive = {"hashes": {"sha256": sha256}} if sha256 else {}
    return {"metadata": {"name": name, "version": version}, "requested": requested,
            "download_info": {"url": url, "archive_info": archive}}


class FakePip:
    """A stand-in for the venv's commands: `pip install --report` writes the report the resolver would."""

    def __init__(self, engine_version="0.15.0", engine_sha256=SHA, *, engine_url=None, engine_requested=False):
        self.engine = pip_item("os-optics", engine_version, requested=engine_requested, sha256=engine_sha256,
                               url=engine_url or f"https://files.pythonhosted.org/aa/os_optics-{engine_version}-py3-"
                                                 "none-any.whl")
        self.calls = []
        self.constraint = None

    def __call__(self, command, *args, json_output=False):
        self.calls.append([command, *args])
        if "install" in args:
            if "--constraint" in args:
                self.constraint = Path(args[args.index("--constraint") + 1]).read_text("utf-8")
            kit = pip_item("os-optics-kit", "0.6.0", requested=True, url=Path(args[-1]).as_uri(), sha256="c" * 64)
            report = Path(args[args.index("--report") + 1])
            report.write_text(json.dumps({"version": "1", "install": [kit, self.engine]}), encoding="utf-8")


class InstallTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.archive = self.work / "os_optics_kit-0.6.0-py3-none-any.whl"

    def install(self, pip, engine_wheel=None, version=None, sha256=None):
        return dist.install(pip, self.work, self.archive, engine_wheel, version, sha256)

    def test_the_published_release_is_pinned_to_exactly_the_selected_version(self):
        # the release path: no wheel, so the constraint is the exact release, never the Kit's range
        pip = FakePip()
        kit, engine = self.install(pip, version="0.15.0", sha256=SHA)
        self.assertEqual(pip.constraint, "os-optics==0.15.0\n")
        self.assertEqual((kit["metadata"]["version"], engine["metadata"]["version"]), ("0.6.0", "0.15.0"))
        # the Engine is a constraint, not a requirement: pip still installs it through the Kit's dependency metadata
        self.assertEqual(pip.calls[0][-1], str(self.archive))
        self.assertNotIn("os-optics==0.15.0", pip.calls[0])

    def test_a_newer_release_of_the_range_fails(self):
        # #109: baseline selects 0.15.0, the index already has 0.15.1 in >=0.15,<0.16
        with self.assertRaisesRegex(RuntimeError, r"pip installed os-optics 0\.15\.1, the selected Engine is 0\.15\.0"):
            self.install(FakePip("0.15.1", NEWER_SHA), version="0.15.0", sha256=SHA)

    def test_another_artifact_of_the_selected_version_fails(self):
        with self.assertRaisesRegex(RuntimeError, f"SHA-256 {NEWER_SHA}, the selected Engine has {SHA}"):
            self.install(FakePip("0.15.0", NEWER_SHA), version="0.15.0", sha256=SHA)

    def test_an_install_report_without_a_digest_fails_a_pinned_digest(self):
        with self.assertRaisesRegex(RuntimeError, f"SHA-256 unknown, the selected Engine has {SHA}"):
            self.install(FakePip("0.15.0", None), version="0.15.0", sha256=SHA)

    def test_the_legacy_hash_field_is_read(self):
        pip = FakePip()
        pip.engine["download_info"]["archive_info"] = {"hash": f"sha256={SHA}"}
        self.install(pip, version="0.15.0", sha256=SHA)

    def test_without_a_selection_pip_resolves_the_kit_range(self):
        # standalone callers: what a user gets from the range, any version, no constraint
        pip = FakePip("0.15.1", NEWER_SHA)
        _, engine = self.install(pip)
        self.assertIsNone(pip.constraint)
        self.assertNotIn("--constraint", pip.calls[0])
        self.assertEqual(engine["metadata"]["version"], "0.15.1")

    def test_the_candidate_wheel_is_pinned_by_its_file_and_digest(self):
        wheel = self.work / "os_optics-0.16.0.dev0-py3-none-any.whl"
        wheel.write_bytes(b"candidate")
        digest = hashlib.sha256(b"candidate").hexdigest()
        pip = FakePip("0.16.0.dev0", digest, engine_url=wheel.as_uri())
        self.install(pip, engine_wheel=wheel, version="0.16.0.dev0", sha256=digest)
        self.assertEqual(pip.constraint, f"os-optics @ {wheel.as_uri()}\n")
        # a published release sharing the version is another artifact
        with self.assertRaisesRegex(RuntimeError, "different Engine artifact than the supplied candidate wheel"):
            self.install(FakePip("0.16.0.dev0", SHA), engine_wheel=wheel, version="0.16.0.dev0", sha256=digest)

    def test_a_candidate_wheel_of_another_version_fails(self):
        wheel = self.work / "os_optics-0.16.0.dev0-py3-none-any.whl"
        wheel.write_bytes(b"candidate")
        digest = hashlib.sha256(b"candidate").hexdigest()
        with self.assertRaisesRegex(RuntimeError, r"os-optics 0\.16\.0\.dev0, the selected Engine is 0\.15\.0"):
            self.install(FakePip("0.16.0.dev0", digest, engine_url=wheel.as_uri()), engine_wheel=wheel,
                         version="0.15.0", sha256=digest)

    def test_a_release_that_the_index_does_not_list_yet_is_tried_again(self):
        refusal = subprocess.CalledProcessError(1, "pip")

        def late(pip, refusals):
            def run(*args, **options):
                if "install" in args and refusals:
                    refusals.pop()
                    raise refusal
                return pip(*args, **options)
            return run

        with mock.patch.object(dist.time, "sleep") as sleep:
            _, engine = self.install(late(FakePip(), [1]), version="0.15.0", sha256=SHA)
            self.assertEqual((engine["metadata"]["version"], sleep.call_count), ("0.15.0", 1))
            # still missing after the last wait: pip's own failure
            with self.assertRaises(subprocess.CalledProcessError):
                self.install(late(FakePip(), [1] * 3), version="0.15.0", sha256=SHA)
            self.assertEqual(sleep.call_count, 3)
            # the Kit's own range is not a release that was just selected
            with self.assertRaises(subprocess.CalledProcessError):
                self.install(late(FakePip(), [1]))
            self.assertEqual(sleep.call_count, 3)

    def test_the_distribution_check_installs_with_the_selection(self):
        # the traced environment is the one install() pinned: check_distribution hands the selection on
        class Installed(Exception):
            pass

        with mock.patch.object(dist.venv, "EnvBuilder"), \
                mock.patch.object(dist, "install", side_effect=Installed) as install:
            with self.assertRaises(Installed):
                dist.check_distribution(self.archive, self.work, None, self.work, "0.15.0", SHA)
        self.assertEqual(install.call_args.args[2:], (self.archive, None, "0.15.0", SHA))

    def test_the_engine_must_come_through_the_kit_metadata(self):
        with self.assertRaisesRegex(RuntimeError, "dependency metadata"):
            self.install(FakePip(engine_requested=True), version="0.15.0", sha256=SHA)


class ArgumentTests(unittest.TestCase):
    def error(self, *argv):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised, \
                mock.patch.object(dist, "check_distribution") as check:
            dist.main(["--dist", "dist", "--fixtures", "fixtures", *argv])
        self.assertEqual(raised.exception.code, 2)
        check.assert_not_called()
        return stderr.getvalue()

    def test_a_selection_without_a_digest_fails(self):
        # CI passes the gate's digest; an empty one must not fall back to the version alone
        self.assertIn("64 lower-case hexadecimal", self.error("--engine-version", "0.15.0", "--engine-sha256", ""))

    def test_malformed_values_fail(self):
        self.assertIn("release version", self.error("--engine-version", ">=0.15", "--engine-sha256", SHA))
        self.assertIn("release version", self.error("--engine-version", "", "--engine-sha256", SHA))
        self.assertIn("64 lower-case", self.error("--engine-version", "0.15.0", "--engine-sha256", SHA.upper()))

    def test_a_digest_needs_something_it_belongs_to(self):
        self.assertIn("needs --engine-version or --engine-wheel", self.error("--engine-sha256", SHA))

    def test_a_wheel_that_is_not_the_selected_artifact_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            wheel = Path(directory) / "os_optics-0.16.0.dev0-py3-none-any.whl"
            wheel.write_bytes(b"candidate")
            self.assertIn("differs from --engine-sha256", self.error("--engine-wheel", str(wheel),
                                                                     "--engine-sha256", SHA))

    def test_each_distribution_gets_the_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("os_optics_kit-0.6.0-py3-none-any.whl", "os_optics_kit-0.6.0.tar.gz"):
                (root / name).touch()
            with mock.patch.object(dist, "check_distribution") as check:
                dist.main(["--dist", directory, "--fixtures", "fixtures", "--engine-version", "0.15.0",
                           "--engine-sha256", SHA])
        self.assertEqual([call.args[0].name for call in check.call_args_list],
                         ["os_optics_kit-0.6.0-py3-none-any.whl", "os_optics_kit-0.6.0.tar.gz"])
        for call in check.call_args_list:
            self.assertEqual((call.args[2], *call.args[4:]), (None, "0.15.0", SHA))


if __name__ == "__main__":
    unittest.main()
