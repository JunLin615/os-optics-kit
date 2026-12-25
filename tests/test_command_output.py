"""What the commands print, for people and for programs: paths and names as readable text where the stream can show
them and as JSON escapes where it cannot, and one code (``BAD_ARGUMENT``) for a command line a parser does not accept."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from tests.workflow_fixtures import ROOT, TempDir, invoke

from os_optics_kit import _output, cli
from os_optics_kit import cases as C
from os_optics_kit import workflow_common as wc

NAME = "运行/镜头 é µm"
#: What JSON must keep whatever the stream: text beyond the basic plane, a Windows path that looks like an escape,
#: characters that are no text (a line separator, a terminal control) and a byte of a name that is not UTF-8.
TEXTS = (NAME, "\U0001d11e", r"C:\u4e2d\new", "a\u2028b", "\x9b31m", "\udcff", '"\\', "\x00\t")


class Terminal(io.TextIOWrapper):
    def isatty(self):
        return True


def printed(encoding, document, kind=io.TextIOWrapper) -> bytes:
    raw = io.BytesIO()
    stream = kind(raw, encoding=encoding, newline="\n")
    _output.print_json(document, stream)
    return raw.getvalue()


class ReadableTests(unittest.TestCase):
    def test_every_stream_gets_the_same_document(self):
        for encoding in ("utf-8", "gbk", "ascii", "latin-1"):
            for kind in (io.TextIOWrapper, Terminal):
                with self.subTest(encoding=encoding, terminal=kind is Terminal):
                    data = printed(encoding, {"path": list(TEXTS), NAME: 1}, kind)
                    self.assertEqual(json.loads(data.decode(encoding)), {"path": list(TEXTS), NAME: 1})
                    self.assertEqual(len(data.decode(encoding).splitlines()), 1)

    def test_a_name_is_readable_where_the_stream_can_show_it(self):
        self.assertIn(NAME, printed("utf-8", [NAME]).decode("utf-8"))
        self.assertIn("运行/镜头", printed("gbk", [NAME], Terminal).decode("gbk"))
        self.assertIn("é", printed("latin-1", [NAME], Terminal).decode("latin-1"))
        memory = io.StringIO()
        _output.print_json([NAME], memory)
        self.assertIn(NAME, memory.getvalue())

    def test_a_pipe_in_another_encoding_gets_ascii(self):
        """Its reader is a program that may expect UTF-8."""
        for encoding in ("gbk", "ascii", "latin-1"):
            self.assertTrue(printed(encoding, [NAME]).isascii(), encoding)

    def test_ascii_text_is_unchanged(self):
        text = json.dumps({"a": [1.0, "\x00", r"C:\users"], "b": None}, indent=1)
        self.assertEqual(_output.readable(text), text)

    def test_the_pages_printed_as_utf8_keep_every_name(self):
        raw = io.BytesIO()
        with mock.patch.object(sys, "stdout", io.TextIOWrapper(raw, encoding="gbk")):
            _output.emit(list(TEXTS))
            self.assertEqual(json.loads(raw.getvalue().decode("utf-8")), list(TEXTS))


class CommandTests(unittest.TestCase):
    def test_paths_in_results_and_refusals(self):
        """In a process of its own: a result on stdout and a refusal on stderr, for a UTF-8, a GBK and a C-locale
        reader."""
        for encoding, readable in (("utf-8", True), ("gbk", False), ("ascii", False)):
            with self.subTest(encoding=encoding), TempDir() as tmp:
                env = {**os.environ, "PYTHONPATH": str(ROOT / "tools"), "PYTHONIOENCODING": encoding}

                def kit(*argv, env=env):
                    return subprocess.run([sys.executable, "-m", "os_optics_kit", *argv], capture_output=True, env=env,
                                          timeout=60, cwd=tmp)

                channel = Path(tmp).resolve() / "频道"
                channel.mkdir()
                done = kit("live", "case", "list", "--channel", str(channel))
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(done.stdout.decode(encoding))["channel"], channel.as_posix())
                self.assertEqual("频道" in done.stdout.decode(encoding), readable)
                done = kit("figure", "缺失.json", "--out", "输出")
                self.assertEqual(done.returncode, wc.ERROR_EXIT)
                self.assertIn("缺失.json", json.loads(done.stderr.decode(encoding))["error"]["message"])
                self.assertEqual("缺失.json" in done.stderr.decode(encoding), readable)

    def test_a_saved_file_keeps_its_bytes(self):
        with TempDir() as tmp:
            path = wc.write_json(Path(tmp) / "a.json", {"name": NAME})
            self.assertTrue(path.read_bytes().isascii())


class UsageCodeTests(unittest.TestCase):
    #: The commands whose first word is a kind with a parser of its own.
    WITH = {"contrib": ["case"], "live": ["run"]}

    def test_an_unknown_option_has_one_code(self):
        extra = [("contrib", ["tool"]), ("live", ["demo"])]
        for command, words in [(name, self.WITH.get(name, [])) for name in cli.COMMANDS] + extra:
            with self.subTest(command, words=words):
                code, out, err = invoke(cli.main, [command, *words, "--no-such-option"])
                error = (out or json.loads(err.strip().splitlines()[-1]))["error"]
                self.assertEqual((code, error["code"]), (wc.ERROR_EXIT, "BAD_ARGUMENT"))
                self.assertNotEqual(error["message"], "invalid arguments")

    def test_a_missing_or_impossible_option_has_the_same_code(self):
        """What a command checks after its parser: it needs an option for this use, or cannot take the value."""
        measure = ["measurements", "x.csv", "--out", "o", "--x", "a", "--signal", "b", "--background", "c", "--x-unit",
                   "mW", "--signal-unit", "V"]
        for argv, named in ((["plot", "sweep", "x"], "--y"), (["edit", "x.json"], "--edits"),
                            ([*measure, "--maximum-rmse", "-1"], "maximum-rmse"),
                            ([*measure, "--reference", "r"], "reference-unit")):
            with self.subTest(argv[0], option=named):
                code, _, err = invoke(cli.main, argv)
                error = json.loads(err.strip().splitlines()[-1])["error"]
                self.assertEqual((code, error["code"]), (wc.ERROR_EXIT, "BAD_ARGUMENT"))
                self.assertIn(named, error["message"])

    def test_a_usage_error_is_still_a_value_error(self):
        """Python callers of a command's parser caught ``ValueError``."""
        with self.assertRaises(ValueError) as caught:
            wc.ArgumentParser(prog="x").parse_args(["--no-such-option"])
        self.assertEqual(caught.exception.code, "BAD_ARGUMENT")


class VerifyStatusTests(unittest.TestCase):
    def test_a_case_that_could_not_be_compared_is_no_mismatch(self):
        for results, status in ((("MATCH", "ERROR"), "ERROR"), (("ERROR", "MISMATCH"), "MISMATCH"),
                                (("MATCH", "MATCH"), "MATCH")):
            found = iter(results)
            with self.subTest(results), TempDir() as tmp, \
                    mock.patch.object(C, "engine_command"), mock.patch.object(C, "case_dir"), \
                    mock.patch.object(C, "verify_case", lambda name, *a, **k: {"name": name, "result": next(found)}):
                code, document, _ = invoke(C.main, ["verify", "one", "two", "--out", str(tmp)])
                self.assertEqual((code, document["status"]), (0 if status == "MATCH" else 1, status))


if __name__ == "__main__":
    unittest.main()
