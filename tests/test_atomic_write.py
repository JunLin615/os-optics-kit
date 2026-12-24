"""The kit's one atomic text writer, ``workflow_common.write_text_atomic`` (#135), and ``atomic_output`` under it for
writers that need a file name (#142): concurrent writers, a target held open for a moment on Windows, and no temporary
file left behind by any failure."""

from pathlib import Path
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

from os_optics_kit import workflow_common as wc
from os_optics_kit.study import store


class AtomicWriteTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)
        self.target = self.root / "out" / "doc.json"

    def leftovers(self):
        return sorted(p.name for p in self.target.parent.iterdir() if p.name != self.target.name)

    def test_one_implementation(self):
        self.assertIs(store.write_text_atomic, wc.write_text_atomic)
        self.assertIs(store.write_json_atomic, wc.write_json_atomic)

    def test_text_lf_utf8_and_return_value(self):
        written = wc.write_text_atomic(str(self.target), "a\nb\u00b5\n")
        self.assertEqual(written, self.target)
        self.assertIsInstance(written, Path)
        self.assertEqual(self.target.read_bytes(), "a\nb\u00b5\n".encode("utf-8"))
        self.assertEqual(wc.write_json_atomic(self.target, {"x": 1}), self.target)
        self.assertEqual(self.target.read_bytes(), wc.json_text({"x": 1}).encode("ascii"))
        self.assertEqual(self.leftovers(), [])

    def test_concurrent_threads_never_collide(self):
        lines = {f'{{"w": {i}, "n": {j}}}\n' for i in range(8) for j in range(100)}
        errors = []

        def work(i):
            for j in range(100):
                try:
                    wc.write_text_atomic(self.target, f'{{"w": {i}, "n": {j}}}\n')
                except Exception as exc:  # noqa: BLE001 - every failure is the finding
                    errors.append(repr(exc))

        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertIn(self.target.read_text(encoding="utf-8"), lines)  # one complete line of one writer
        self.assertEqual(self.leftovers(), [])

    def test_target_held_open_for_a_moment(self):
        """On Windows an open handle refuses the move until it closes; elsewhere the move simply succeeds."""
        wc.write_text_atomic(self.target, "{}\n")
        handle = open(self.target, "rb")
        timer = threading.Timer(0.3, handle.close)
        timer.start()
        self.addCleanup(handle.close)
        self.addCleanup(timer.cancel)
        wc.write_text_atomic(self.target, '{"x": 1}\n')
        self.assertEqual(self.target.read_bytes(), b'{"x": 1}\n')
        self.assertEqual(self.leftovers(), [])

    @unittest.skipUnless(sys.platform == "win32", "an open handle blocks the move only on Windows")
    def test_target_held_open_past_the_retry_budget(self):
        wc.write_text_atomic(self.target, "{}\n")
        with open(self.target, "rb"), mock.patch.object(wc, "REPLACE_ATTEMPTS", 3), \
                mock.patch.object(wc, "REPLACE_PAUSE_S", 0.01):
            with self.assertRaises(PermissionError):
                wc.write_text_atomic(self.target, '{"x": 1}\n')
        self.assertEqual(self.target.read_bytes(), b"{}\n")
        self.assertEqual(self.leftovers(), [])

    def test_refused_move_raises_after_every_attempt_and_cleans_up(self):
        wc.write_text_atomic(self.target, "{}\n")
        calls = []

        def refuse(src, dst):
            calls.append(Path(src))
            self.assertTrue(Path(src).is_file())
            raise PermissionError(13, "Access is denied", str(dst))

        with mock.patch.object(wc.os, "replace", refuse), mock.patch.object(wc.time, "sleep") as sleep:
            with self.assertRaises(PermissionError):
                wc.write_text_atomic(self.target, '{"x": 1}\n')
        self.assertEqual(len(calls), wc.REPLACE_ATTEMPTS)
        self.assertEqual(len(set(calls)), 1)
        self.assertEqual(sleep.call_count, wc.REPLACE_ATTEMPTS - 1)
        self.assertEqual(self.target.read_bytes(), b"{}\n")
        self.assertEqual(self.leftovers(), [])

    def test_other_move_errors_are_not_retried_and_clean_up(self):
        with mock.patch.object(wc.os, "replace", side_effect=IsADirectoryError(21, "Is a directory")) as replace:
            with self.assertRaises(IsADirectoryError):
                wc.write_text_atomic(self.target, "{}\n")
        self.assertEqual(replace.call_count, 1)
        self.assertEqual(self.leftovers(), [])

    def test_interruption_while_waiting_cleans_up(self):
        with mock.patch.object(wc.os, "replace", side_effect=PermissionError(13, "Access is denied")), \
                mock.patch.object(wc.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                wc.write_text_atomic(self.target, "{}\n")
        self.assertEqual(self.leftovers(), [])

    def test_failed_write_leaves_no_temporary_file(self):
        wc.write_text_atomic(self.target, "{}\n")
        with self.assertRaises(UnicodeEncodeError):  # a lone surrogate cannot be written as UTF-8
            wc.write_text_atomic(self.target, "half \ud800 written\n")
        self.assertEqual(self.target.read_bytes(), b"{}\n")
        self.assertEqual(self.leftovers(), [])

    def test_temporary_names_are_unique_per_call(self):
        seen = []
        real = os.replace

        def record(src, dst):
            seen.append(Path(src).name)
            real(src, dst)

        with mock.patch.object(wc.os, "replace", record):
            for _ in range(3):
                wc.write_text_atomic(self.target, "{}\n")
        self.assertEqual(len(set(seen)), 3)
        for name in seen:
            self.assertTrue(name.startswith(f".{self.target.name}.{os.getpid()}-") and name.endswith(".tmp"), name)

    def test_output_by_file_name(self):
        for text in (b"first", b"second"):
            with wc.atomic_output(self.target, ".png") as tmp:
                self.assertEqual((tmp.parent, tmp.suffix), (self.target.parent, ".png"))
                tmp.write_bytes(text)
            self.assertEqual(self.target.read_bytes(), text)
        with self.assertRaises(RuntimeError), wc.atomic_output(self.target, ".png") as tmp:
            tmp.write_bytes(b"half")
            raise RuntimeError("the encoder stopped")
        self.assertEqual(self.target.read_bytes(), b"second")
        self.assertEqual(self.leftovers(), [])

    def test_output_by_file_name_waits_for_a_target_held_open(self):
        wc.write_text_atomic(self.target, "{}\n")
        real, calls = os.replace, []

        def refuse_twice(src, dst):
            calls.append(src)
            if len(calls) < 3:
                raise PermissionError(13, "Access is denied", str(dst))
            real(src, dst)

        with mock.patch.object(wc.os, "replace", refuse_twice), mock.patch.object(wc.time, "sleep"):
            with wc.atomic_output(self.target) as tmp:
                tmp.write_bytes(b"new")
        self.assertEqual((len(calls), self.target.read_bytes()), (3, b"new"))
        self.assertEqual(self.leftovers(), [])

    def test_a_folder_at_the_target_is_not_waited_for(self):
        self.target.mkdir(parents=True)
        with mock.patch.object(wc.os, "replace", side_effect=PermissionError(13, "Access is denied")) as replace, \
                mock.patch.object(wc.time, "sleep") as sleep, self.assertRaises(PermissionError):
            wc.write_text_atomic(self.target, "{}\n")
        self.assertEqual((replace.call_count, sleep.call_count), (1, 0))
        self.assertEqual(self.leftovers(), [])


if __name__ == "__main__":
    unittest.main()
