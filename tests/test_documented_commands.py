"""Documented Kit commands and, when available, Engine assembly commands parse. Python examples compile.

A reader copies these from the Markdown pages. Each Kit command module parses its arguments before it does any work,
so the parse is checked by stopping right after it: a misspelt option or a broken line continuation fails here.
Partial snippets (a `[--option]` synopsis, `...`, a `<placeholder>`) are not runnable as written and are skipped.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import shlex
import unittest
from unittest.mock import patch

from os_optics_kit import cli
from scripts.check_repo import repository_files
from scripts.ci_plan import _code, _code_lines
from tests.workflow_fixtures import ROOT, requires_engine

COMMAND = re.compile(r"^\s*(?:\$\s*)?(?:os-optics-kit|python3?\s+-m\s+os_optics_kit)\s+(.*)$")
SHELL = ("|", "&&", "||", ";", ">", ">>", "2>", "&")
PARTIAL = re.compile(r" \[|\.\.\.|<[^<>\s]+>")
ASSEMBLY = ROOT / "skills" / "optical-design" / "guides" / "optomechanical-assembly"


class Parsed(BaseException):
    """Raised right after the outermost parse_args: the command parsed and nothing else ran."""


def commands_in(text):
    """The copyable Kit commands of one page: fenced, continuations joined, partial snippets skipped."""
    for info, line in _code_lines(text):  # an inline span names a command in prose; examples are fenced
        match = COMMAND.match(line) if info != "`" else None
        if match and not PARTIAL.search(match.group(1)):
            yield match.group(1)


def documented(kind):
    """(file, text) of every Kit command (kind "command") or Python block (kind "python") in a fenced block."""
    for name in repository_files(ROOT):
        if not name.endswith(".md"):
            continue
        text = (ROOT / name).read_text(encoding="utf-8")
        if kind == "python":
            yield from ((name, body) for info, body in _code(text) if info.split()[:1] == ["python"])
        else:
            yield from ((name, command) for command in commands_in(text))


def argv_of(command):
    words = shlex.split(re.sub(r"(^|\s)#.*$", "", command))
    for index, word in enumerate(words):
        if word in SHELL or word.startswith((">", "2>")):
            return words[:index]
    return words


def assembly_example(topic):
    text = (ASSEMBLY / f"{topic}.md").read_text(encoding="utf-8")
    example, = [json.loads(block) for kind, block in _code(text) if kind == "json"]
    return example


def parse(argv, main=cli.main):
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
            code = main(argv)
        except Parsed:
            return None
        except SystemExit as exc:
            code = exc.code
    if code == 0 and "--help" in argv:
        return None
    return f"exit {code}: {out.getvalue().strip()[:400]}"


class DocumentedCommandTests(unittest.TestCase):
    def test_extraction_takes_fenced_commands_and_skips_partial_snippets(self):
        page = (
            "Run `os-optics-kit catalog sync` in prose.\n\n"
            "```bash\n"
            "os-optics-kit catalog status \\\n"
            "  --json\n"
            "os-optics-kit catalog sync [--force]\n"
            "os-optics-kit case run <case-id>\n"
            "os-optics-kit case run ...\n"
            "```\n"
        )
        self.assertEqual(list(commands_in(page)), ["catalog status --json"])
        self.assertEqual(argv_of("catalog status --json | jq . # note"), ["catalog", "status", "--json"])

    def test_documented_kit_commands_parse(self):
        for name, command in documented("command"):
            with self.subTest(file=name, command=command):
                self.assertIsNone(parse(argv_of(command)))

    @requires_engine
    def test_assembly_guide_commands_parse(self):
        from os_optics.cli import main

        # Some supported Engine builds predate the optional composition commands.
        help_error = parse(["assembly", "plan", "compose", "--help"], main)
        if help_error and "invalid choice: 'compose'" in help_error:
            self.skipTest("This Engine lacks assembly plan compose")
        self.assertIsNone(help_error)
        from os_optics.assembly_plan import EditRequestV1

        for page in [ASSEMBLY.with_suffix(".md"), *sorted(ASSEMBLY.glob("*.md"))]:
            examples = [line.removeprefix("os-optics ") for _, line in _code_lines(page.read_text(encoding="utf-8"))
                        if line.startswith("os-optics ")]
            with self.subTest(page=page):
                self.assertTrue(examples)
            for command in examples:
                with self.subTest(page=page, command=command):
                    self.assertIsNone(parse(argv_of(command), main))

        # Parsing --ops checks only a filename. Validate the actual ordered operation list too.
        request = EditRequestV1.model_validate({"ops": assembly_example("board")})
        self.assertEqual([action.op for action in request.ops], ["set_board", "set_frame"])

    def test_assembly_examples_match_the_board_and_receiver_geometry(self):
        board, frame = assembly_example("board")
        self.assertEqual(frame["translation_mm"], [150, 150, 125])
        # The solve example must be a complete plan-bound request, including its screen group.
        request = assembly_example("replan")
        self.assertEqual(request["board_sku"], board["opensci_sku"])
        self.assertTrue(request["base_digest"])
        self.assertIs(request["check_receivers"], True)
        self.assertIs(request["check_openings"], True)
        panel, = request["groups"]
        self.assertIs(panel["require_board"], True)
        screen, = panel["choices"]
        self.assertTrue(screen["observation"])
        self.assertIn("PROJECT_SCREEN", screen["approve"])
        self.assertNotIn("STANDALONE_SPOT", screen["approve"])

        camera = assembly_example("receivers")
        width, height, depth = camera["size_mm"]
        self.assertEqual([*camera["offset_uv_mm"], depth + camera["spacer_mm"]], [0, 0, 17])
        active_width, active_height = camera["active_size_mm"]
        self.assertLessEqual(active_width, width)
        self.assertLessEqual(active_height, height)

    def test_python_examples_compile(self):
        for name, body in documented("python"):
            with self.subTest(file=name, block=body.splitlines()[0] if body else ""):
                compile(body, name, "exec")


if __name__ == "__main__":
    unittest.main()
