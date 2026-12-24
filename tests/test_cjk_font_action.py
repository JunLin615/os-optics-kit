"""The CI step that installs the Chinese font (.github/actions/cjk-font/install.sh), with stand-ins for sudo, apt-get,
dpkg and fc-list: a cached package is installed only when it is the expected one."""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

ACTION = Path(__file__).resolve().parents[1] / ".github/actions/cjk-font"
SCRIPT = ACTION / "install.sh"
GOOD, OTHER = b"the published package", b"another package"
STUBS = {
    "sudo": 'exec "$@"',
    "timeout": 'shift 2\nexec "$@"',
    "fc-list": 'echo "Noto Sans CJK SC"',
    "dpkg": 'cat "$2" > "$STATE/installed"',
    "apt-get": '[ "$1" = download ] || exit 0\n[ -f "$STATE/archive.deb" ] || exit 1\n'
               'cp "$STATE/archive.deb" fonts-noto-cjk_2_all.deb',
}


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("bash"), "the step runs on Linux")
class InstallFontTests(unittest.TestCase):
    def install(self, *, cached: bytes | None, archive: bytes | None):
        """(exit code, installed bytes or None, output) with this package in the cache and this one in the archive."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for name in ("bin", "cache"):
                (base / name).mkdir()
            for name, body in STUBS.items():
                stub = base / "bin" / name
                stub.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
                stub.chmod(0o755)
            if cached is not None:
                (base / "cache" / "fonts-noto-cjk_1_all.deb").write_bytes(cached)
            if archive is not None:
                (base / "archive.deb").write_bytes(archive)
            env = dict(os.environ, PATH=f"{base / 'bin'}{os.pathsep}{os.environ['PATH']}", STATE=str(base))
            done = subprocess.run(["bash", str(SCRIPT), str(base / "cache"), hashlib.sha256(GOOD).hexdigest()],
                                  env=env, capture_output=True, text=True, timeout=60)
            installed = base / "installed"
            return done.returncode, installed.read_bytes() if installed.exists() else None, done.stdout

    def test_the_expected_cached_package_is_installed_without_a_download(self):
        self.assertEqual(self.install(cached=GOOD, archive=None), (0, GOOD, ""))

    def test_another_cached_package_is_replaced_from_the_archive(self):
        self.assertEqual(self.install(cached=OTHER, archive=GOOD), (0, GOOD, ""))

    def test_another_cached_package_is_never_installed(self):
        code, installed, _output = self.install(cached=OTHER, archive=None)
        self.assertEqual((code, installed), (1, None))

    def test_a_newer_package_of_the_archive_is_installed_and_reported(self):
        code, installed, output = self.install(cached=None, archive=OTHER)
        self.assertEqual((code, installed), (0, OTHER))
        self.assertIn(hashlib.sha256(OTHER).hexdigest(), output)

    def test_a_new_digest_starts_a_new_cache(self):
        # a saved cache is never replaced: under the same name the package of the old digest would stay in it, and every
        # run would download the new one
        text = (ACTION / "action.yml").read_text(encoding="utf-8")
        step = textwrap.dedent(re.search(r"id: package\n.*?run: \|\n(.*?)\n    - ", text, re.DOTALL).group(1))
        digest = re.search(r"\b[0-9a-f]{64}\b", text).group()

        def outputs(script):
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "output"
                subprocess.run(["bash", "-euc", script], env=dict(os.environ, GITHUB_OUTPUT=str(out)), check=True, timeout=60)
                return dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines())

        old, new = outputs(step), outputs(step.replace(digest, "0" * 64))
        self.assertEqual((old["sha256"], new["sha256"]), (digest, "0" * 64))
        self.assertNotEqual(old["key"], new["key"])


if __name__ == "__main__":
    unittest.main()
