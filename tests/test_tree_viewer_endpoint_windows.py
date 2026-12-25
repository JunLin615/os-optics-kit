"""Windows: the embedded Viewer's endpoint descriptor gets an owner-only ACL and reads back (#143 B1).

Named test_tree_* so that scripts/ci_plan.py routes it to the Windows job with the other design-tree tests: the
descriptor lives in the workspace's .os-optics/run/ and its protection is Windows-specific code that no other job
runs. Other systems skip it; tests/test_viewer_embed.py covers the POSIX path.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

if sys.platform == "win32":
    from os_optics_kit.viewer import embed, endpoint


@unittest.skipUnless(sys.platform == "win32", "Windows ACL path")
class WindowsDescriptorTests(unittest.TestCase):
    def test_default_descriptor_is_published_private_and_read_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            instance_id, secret = endpoint.new_identity()
            config = embed.EmbedConfig(instance_id=instance_id, workspace=str(ws), secret=secret)
            descriptor = endpoint.build_descriptor(port=54321, config=config, tree_root=None, channel=None,
                                                   started_at=endpoint.utc_now())
            path = endpoint.default_endpoint_file(ws)
            endpoint.protect_dir(path.parent, managed=True)
            endpoint.publish(path, descriptor)
            read = endpoint.read_descriptor(path)
            self.assertIsNotNone(read)
            assert read is not None
            self.assertEqual(read["instance_id"], instance_id)
            self.assertEqual(read["secret"], descriptor["secret"])
            self.assertTrue(endpoint.retract(path, instance_id))
            self.assertFalse(path.exists())


#: A stand-in for icacls: bytes that are neither UTF-8 nor the ANSI code page (the GBK words of a Chinese Windows are
#: not UTF-8 either), on stdout and on stderr, then the exit code given.
FAKE_ICACLS = "import sys; sys.stdout.buffer.write(b'\\xff\\x80 ok'); sys.stderr.buffer.write(b'\\xff denied'); " \
              "raise SystemExit(int(sys.argv[1]))"


@unittest.skipUnless(sys.platform == "win32", "Windows ACL path")
class SystemProgramOutputTests(unittest.TestCase):
    """The Viewer-log ``UnicodeDecodeError`` (kit live round, plan E). Failed before: ``icacls`` was read as text, so
    in Python's UTF-8 mode (the app's runtime) its answer in the console's code page raised ``UnicodeDecodeError`` in
    subprocess's reader threads, printed into the Viewer's log at every start."""

    def protect(self, exit_code: int):
        real = subprocess.run
        raised: list[BaseException] = []
        hook = threading.excepthook

        def run(argv, **kwargs):
            return real([sys.executable, "-c", FAKE_ICACLS, str(exit_code)], **kwargs)

        threading.excepthook = lambda args: raised.append(args.exc_value)
        try:
            with tempfile.TemporaryDirectory() as tmp, mock.patch.object(endpoint.subprocess, "run", run):
                folder = Path(tmp) / "run"
                os.mkdir(folder)
                try:
                    endpoint._protect_windows(folder)
                    return None, raised
                except OSError as exc:
                    return exc, raised
        finally:
            threading.excepthook = hook

    def test_a_system_programs_answer_in_another_code_page_is_read(self):
        error, raised = self.protect(0)
        self.assertEqual((error, raised), (None, []))

    def test_a_workspace_with_a_chinese_name_in_utf8_mode(self):
        """The real icacls, in a child in UTF-8 mode, on a folder whose name is Chinese: icacls echoes the path in
        the ANSI code page (on a Chinese Windows GBK, whose 光 starts with 0xb9 as in the Viewer's log)."""
        tools = Path(__file__).resolve().parents[1] / "tools"
        script = ("import os, pathlib, sys\n"
                  "from os_optics_kit.viewer import endpoint\n"
                  "folder = pathlib.Path(sys.argv[1]) / '光学 test' / 'run'\n"
                  "os.makedirs(folder)\n"
                  "endpoint._protect_windows(folder)\n"
                  "print(endpoint._path_acl_problem(folder, protected=True))\n")
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run([sys.executable, "-X", "utf8", "-c", script, tmp], capture_output=True,
                                  timeout=120, env={**os.environ, "PYTHONPATH": str(tools)})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), b"None")
        self.assertNotIn(b"UnicodeDecodeError", done.stderr)
        self.assertNotIn(b"Traceback", done.stderr)

    def test_its_refusal_keeps_its_words(self):
        error, raised = self.protect(5)
        self.assertEqual(raised, [])
        self.assertIsInstance(error, OSError)
        self.assertIn("icacls failed (5): ", str(error))
        self.assertIn("denied", str(error))


@unittest.skipUnless(sys.platform == "win32", "Windows connects to a closed loopback port slowly")
class StaleDescriptorTests(unittest.TestCase):
    """kit#197 item 1 on Windows itself: connecting to a closed loopback port takes about 2 s there before it is
    refused, so a stale descriptor (its Viewer ended, its port closed) is told by its process first, and a port that
    refused once is not asked again within one start."""

    def descriptor(self, pid: int) -> dict:
        import socket

        with socket.socket() as sock:  # a port nobody listens on any more
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        instance_id, secret = endpoint.new_identity()
        config = embed.EmbedConfig(instance_id=instance_id, workspace="C:/ws", secret=secret)
        return dict(endpoint.build_descriptor(port=port, config=config, tree_root=None, channel=None,
                                              started_at=endpoint.utc_now()), pid=pid)

    def test_the_descriptor_of_an_ended_viewer_is_told_by_its_process(self):
        ended = subprocess.Popen([sys.executable, "-c", "pass"])
        ended.wait(timeout=30)
        started = time.monotonic()
        self.assertFalse(endpoint.probe(self.descriptor(ended.pid)))
        self.assertLess(time.monotonic() - started, 1.0)

    def test_a_refused_port_is_asked_once(self):
        descriptor, refused = self.descriptor(os.getpid()), set()  # a live process: the port is asked
        self.assertFalse(endpoint.probe(descriptor, refused=refused))
        self.assertEqual(refused, {descriptor["instance_id"]})
        started = time.monotonic()
        self.assertFalse(endpoint.probe(descriptor, refused=refused))
        self.assertLess(time.monotonic() - started, 0.1)


#: A folder on a drive that keeps no access control (exFAT, FAT32), where a test machine has one (the probe runs of
#: kit#197 item 4 mount an exFAT disk image); the tests that need one skip without it.
NO_ACL_DRIVE = os.environ.get("OS_OPTICS_KIT_TEST_NO_ACL_DIR")


@unittest.skipUnless(sys.platform == "win32", "Windows ACL path")
class DriveWithoutAccessControlTests(unittest.TestCase):
    """kit#197 item 4: a workspace on a drive that keeps no ACL gets no private descriptor folder there; the refusal
    says so and names the way round (--endpoint-file in a new folder on NTFS)."""

    def test_an_ntfs_folder_keeps_access_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(endpoint._volume_without_acls(Path(tmp)))

    def test_the_refusal_names_the_way_round(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(endpoint, "_volume_without_acls", return_value="exFAT"), \
                mock.patch.object(endpoint, "_protect_windows", side_effect=AssertionError("no icacls")):
            with self.assertRaises(endpoint.SnapshotError) as caught:
                endpoint.protect_dir(endpoint.default_endpoint_file(Path(tmp)).parent, managed=True)
        self.assertEqual(caught.exception.code, "EMBED_ENDPOINT_UNPROTECTED")
        self.assertIn("(exFAT) keeps no access control", str(caught.exception))
        self.assertIn("--endpoint-file", str(caught.exception))

    @unittest.skipUnless(NO_ACL_DRIVE, "no drive without access control on this machine")
    def test_a_real_drive_without_access_control(self):
        assert NO_ACL_DRIVE is not None
        workspace = Path(tempfile.mkdtemp(dir=NO_ACL_DRIVE))
        self.assertIsNotNone(endpoint._volume_without_acls(workspace))
        with self.assertRaises(endpoint.SnapshotError) as caught:
            endpoint.protect_dir(endpoint.default_endpoint_file(workspace).parent, managed=True)
        self.assertIn("keeps no access control", str(caught.exception))
        with tempfile.TemporaryDirectory() as tmp:  # the way round: a new folder on NTFS
            folder = Path(tmp) / "viewer-endpoint"
            endpoint.protect_dir(folder, managed=False)
            self.assertIsNone(endpoint._path_acl_problem(folder, protected=True))


if __name__ == "__main__":
    unittest.main()
