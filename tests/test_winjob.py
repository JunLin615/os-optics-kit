"""The Windows job object that ends a child with its parent (``_winjob``, kit#148).

``tests/test_live_channel.py`` checks the use: a killed ``live run`` takes its Engine with it on Windows."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from os_optics_kit import _winjob
from os_optics_kit.study.store import process_state

#: a child that starts a grandchild, writes the grandchild's id and waits (bounded, so no failure leaves it for good)
_PARENT = ("import subprocess, sys, time\n"
           "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
           "open(sys.argv[1] + '.tmp', 'w').write(str(child.pid))\n"
           "import os; os.replace(sys.argv[1] + '.tmp', sys.argv[1])\n"
           "time.sleep(120)\n")


def _gone(pid: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while process_state(pid)[0]:
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


class WinJobTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "elsewhere the run-directory lock is inherited instead")
    def test_no_job_off_windows(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        try:
            self.assertIsNone(_winjob.kill_with_this_process(proc))
        finally:
            proc.wait(timeout=30)

    @unittest.skipUnless(sys.platform == "win32", "a Windows job object")
    def test_closing_the_job_ends_the_child_and_what_it_started(self):
        with tempfile.TemporaryDirectory() as tmp:
            mark = Path(tmp) / "grandchild.pid"
            proc = subprocess.Popen([sys.executable, "-c", _PARENT, str(mark)])
            grandchild = None
            try:
                job = _winjob.kill_with_this_process(proc)
                self.assertIsNotNone(job)
                assert job is not None
                deadline = time.monotonic() + 60
                while not mark.is_file():
                    self.assertLess(time.monotonic(), deadline, "the child never started its own")
                    time.sleep(0.05)
                grandchild = int(mark.read_text(encoding="utf-8"))
                self.assertIsNone(proc.poll())
                job.close()
                job.close()  # once is enough; again is harmless
                proc.wait(timeout=15)
                self.assertTrue(_gone(grandchild), "a process the child started outlived the job")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=30)
                if grandchild is not None and process_state(grandchild)[0]:
                    os.kill(grandchild, 9)

    @unittest.skipUnless(sys.platform == "win32", "a Windows job object")
    def test_a_child_that_already_ended_is_harmless(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait(timeout=30)
        job = _winjob.kill_with_this_process(proc)  # a finished process may still join; either way nothing breaks
        if job is not None:
            job.close()

    def test_an_unforeseen_failure_leaves_the_child_on_its_own(self):
        """``ctypes.ArgumentError`` is no OSError: any failure returns None (the behaviour before the job) and frees
        a job made before it, rather than escaping before ``live run`` can stop its Engine."""
        import ctypes

        class Kernel32:
            def __init__(self):
                self.closed: list[int] = []

            def CreateJobObjectW(self, *_args):
                return 7

            def SetInformationJobObject(self, *_args):
                return 1

            def AssignProcessToJobObject(self, *_args):
                raise ctypes.ArgumentError("argument 2: wrong type")

            def CloseHandle(self, handle):
                self.closed.append(handle)
                return 1

        kernel32 = Kernel32()
        proc = mock.Mock(_handle=1)
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(_winjob, "_kernel32", return_value=kernel32), \
                mock.patch.object(_winjob, "_limits", return_value=ctypes.c_int(0)):
            self.assertIsNone(_winjob.kill_with_this_process(proc))
            self.assertEqual(kernel32.closed, [7])
            with mock.patch.object(_winjob, "_kernel32", side_effect=ctypes.ArgumentError("no kernel32")):
                self.assertIsNone(_winjob.kill_with_this_process(proc))


if __name__ == "__main__":
    unittest.main()
