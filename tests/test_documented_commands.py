"""Every documented `os-optics-kit` command parses and every Python example compiles (no engine; nothing runs).

A reader copies these from the Markdown pages. Each Kit command module parses its arguments before it does any work,
so the parse is checked by stopping right after it: a misspelt option or a broken line continuation fails here.
Usage synopses (`[--option]`) are not examples and are skipped.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import shlex
import unittest
from unittest.mock import patch

from os_optics_kit import cli
from scripts.check_repo import repository_files
from scripts.ci_plan import _code, _code_lines
from tests.workflow_fixtures import ROOT

COMMAND = re.compile(r"^\s*(?:\$\s*)?(?:os-optics-kit|python3?\s+-m\s+os_optics_kit)\s+(.*)$")
SHELL = ("|", "&&", "||", ";", ">", ">>", "2>", "&")


class Parsed(BaseException):
    """Raised right after the outermost parse_args: the command parsed and nothing else ran."""


def documented(kind):
    """(file, text) of every Kit command (kind "command") or Python block (kind "python") in a fenced block."""
    for name in repository_files(ROOT):
        if not name.endswith(".md"):
            continue
        text = (ROOT / name).read_text(encoding="utf-8")
        if kind == "python":
            yield from ((name, body) for info, body in _code(text) if info.split()[:1] == ["python"])
            continue
        for info, line in _code_lines(text):  # an inline span names a command in prose; examples are fenced
            match = COMMAND.match(line) if info != "`" else None
            if match:
                yield name, match.group(1)


def argv_of(command):
    words = shlex.split(re.sub(r"(^|\s)#.*$", "", command))
    for index, word in enumerate(words):
        if word in SHELL or word.startswith((">", "2>")):
            return words[:index]
    return words


def parse(argv):
    """None when the command parses; otherwise what the command printed."""
    original = argparse.ArgumentParser.parse_args
    depth = [0]

    def parse_args(self, args=None, namespace=None):
        depth[0] += 1
        try:
            result = original(self, args, namespace)
        finally:
            depth[0] -= 1
        if depth[0] == 0:
            raise Parsed
        return result

    out = io.StringIO()
    with patch.object(argparse.ArgumentParser, "parse_args", parse_args), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = cli.main(argv)
        except Parsed:
            return None
        except SystemExit as exc:
            code = exc.code
    if code == 0 and "--help" in argv:
        return None
    return f"exit {code}: {out.getvalue().strip()[:400]}"


class DocumentedCommandTests(unittest.TestCase):
    def test_every_documented_kit_command_parses(self):
        commands = [(name, command) for name, command in documented("command") if " [" not in command]
        self.assertGreater(len(commands), 100)
        for name, command in commands:
            with self.subTest(file=name, command=command):
                self.assertIsNone(parse(argv_of(command)))

    def test_every_python_example_compiles(self):
        blocks = list(documented("python"))
        self.assertTrue(blocks)
        for name, body in blocks:
            with self.subTest(file=name, block=body.splitlines()[0] if body else ""):
                compile(body, name, "exec")


if __name__ == "__main__":
    unittest.main()
