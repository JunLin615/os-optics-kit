"""The lens starting-point workflow (#46): workflows/lens-starting-point.md and its subpages.

Always: the pages are a valid workflow reference of the optical-design skill (front matter, sections, budget, LF,
vendor-neutral, links that resolve and reach every subpage), every quoted ``os-optics-lens`` command uses a
subcommand from a fixed list run against os-optics-lens ``main`` while writing them, every quoted ``os-optics-kit``
command exists, and scripts/lens_workflow_smoke.py refuses an existing output directory.

With os-optics-lens and the engine importable, scripts/lens_workflow_smoke.py runs the worked example end to end on
the installed collection (about 20 s). Without them that test skips; ``OS_OPTICS_KIT_REQUIRE_LENS=1`` makes the skip a
failure.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from os_optics_kit import _frontmatter as fm
from os_optics_kit import skills
from os_optics_kit.cli import COMMANDS

from workflow_fixtures import ROOT

ENTRY = ROOT / "skills" / "optical-design"
PAGE = ENTRY / "workflows" / "lens-starting-point.md"
SUBPAGES = ("brief.md", "example.md", "reference-layout.md", "start-design.md")
SCRIPT = ROOT / "scripts" / "lens_workflow_smoke.py"
#: the os-optics-lens subcommands the pages may quote: each was run while writing them (os-optics-lens main 8c911d8e)
LENS_SUBCOMMANDS = {"info", "facets", "fields", "search", "compare", "inspect", "project", "help"}
#: a command at the start of a code line or code span: global options, then the subcommand
LENS_COMMAND = re.compile(r"^os-optics-lens((?:\s+--[a-z-]+(?:\s+(?!-)\S+)?)*)\s+([a-z][a-z-]*)")
KIT_COMMAND = re.compile(r"^os-optics-kit\s+([a-z][a-z-]*)")
FENCE = re.compile(r"^\s*```")
SPAN = re.compile(r"`([^`\n]+)`")
REQUIRE_LENS = os.environ.get("OS_OPTICS_KIT_REQUIRE_LENS") == "1"
HAS_LENS = all(importlib.util.find_spec(name) is not None for name in ("os_optics_lens", "os_optics"))


def _pages():
    return [PAGE, *(PAGE.with_suffix("") / name for name in SUBPAGES)]


def _code(text):
    """The code of a page: every line of its fenced blocks and every inline code span, stripped."""
    code, fenced = [], False
    for line in text.split("\n"):
        if FENCE.match(line):
            fenced = not fenced
        elif fenced:
            code.append(line.strip())
        else:
            code += [span.strip() for span in SPAN.findall(line)]
    return code


def _relative(path):
    return path.relative_to(ENTRY).as_posix()


class LensWorkflowPages(unittest.TestCase):
    def test_reference_page_is_a_valid_workflow(self):
        reference, problems = skills.check_reference(PAGE)
        self.assertEqual(problems, [])
        self.assertEqual(reference["name"], "lens-starting-point")
        self.assertEqual(reference["kind"], "workflow")
        self.assertEqual(reference["command"], "none")
        self.assertEqual(reference["requires"], "os-optics-lens; os-optics>=0.15,<0.16")
        self.assertEqual(reference["version"], "0.1.0")
        self.assertEqual(reference["pages"], [f"workflows/lens-starting-point/{name}" for name in SUBPAGES])

    def test_every_page_is_lf_utf8_within_budget_and_vendor_neutral(self):
        for path in _pages():
            with self.subTest(page=_relative(path)):
                data = path.read_bytes()
                self.assertNotIn(b"\r", data)
                text = data.decode("utf-8")
                self.assertLessEqual(fm.token_estimate(text), skills.PAGE_BUDGET)
                for term in skills.HOST_TERMS:
                    self.assertIsNone(re.search(rf"\b{re.escape(term)}\b", text), term)

    def test_links_resolve_and_reach_every_subpage_from_the_entry(self):
        links = {}
        for path in _pages():
            tokens = [t for t in skills.LINK.findall(path.read_text(encoding="utf-8")) if skills._is_link_token(t)]
            for token in tokens:
                self.assertTrue((ENTRY / token).is_file(), f"{_relative(path)} links {token}")
            links[_relative(path)] = set(tokens)
        self.assertLessEqual({f"workflows/lens-starting-point/{name}" for name in SUBPAGES},
                             links["workflows/lens-starting-point.md"])
        entry_links = set(skills.LINK.findall((ENTRY / "SKILL.md").read_text(encoding="utf-8")))
        entry_links |= set(skills.LINK.findall((ENTRY / "commands.md").read_text(encoding="utf-8")))
        self.assertIn("workflows/lens-starting-point.md", entry_links)

    def test_quoted_commands_are_verified(self):
        lens, kit = [], []
        for path in _pages():
            for line in _code(path.read_text(encoding="utf-8")):
                lens += [(path.name, m.group(2)) for m in LENS_COMMAND.finditer(line)]
                kit += [(path.name, m.group(1)) for m in KIT_COMMAND.finditer(line)]
        self.assertGreaterEqual(len(lens), 10)
        self.assertEqual([c for c in lens if c[1] not in LENS_SUBCOMMANDS], [])
        self.assertEqual([c for c in kit if c[1] not in COMMANDS], [])
        self.assertLessEqual({"search", "compare", "inspect", "project", "fields"}, {c[1] for c in lens})

    def test_smoke_script_refuses_an_existing_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run([sys.executable, str(SCRIPT), tmp], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 4, done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertEqual(json.loads(done.stderr)["error"]["code"], "OUTPUT_EXISTS")


class LensWorkflowExample(unittest.TestCase):
    def setUp(self):
        if not HAS_LENS:
            if REQUIRE_LENS:
                self.fail("os-optics-lens and os-optics are required (OS_OPTICS_KIT_REQUIRE_LENS=1)")
            self.skipTest("os-optics-lens or os-optics is not installed")

    def test_worked_example_runs_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "example"
            done = subprocess.run([sys.executable, str(SCRIPT), str(out)], capture_output=True, text=True,
                                  check=False, timeout=900)
            self.assertTrue((out / "transcript.jsonl").is_file())
            self.assertTrue((out / "work.source.json").is_file())
        self.assertEqual(done.returncode, 0, done.stdout[-2000:] + done.stderr[-2000:])
        summary = json.loads(done.stdout)
        self.assertEqual(summary["status"], "OK")
        self.assertEqual(summary["failures"], [])
        self.assertTrue(summary["lens_snapshot"]["id"])
        self.assertIn("retrofocus-35-f1", summary["starting_point"]["listed"])
        sha = summary["sha256"]
        self.assertEqual(len({sha["record"], sha["written"], sha["file"]}), 1)
        self.assertEqual(summary["baseline"]["check"], "ACCEPTED")
        self.assertIs(summary["baseline"]["targets_declared"], False)
        self.assertTrue(summary["chosen"]["provenance_source"])
        self.assertIn("Objective", summary["targets"]["ids"])
        self.assertIn(summary["targets"]["assessed"].get("focus_d"), ("MET", "UNMET"))
        self.assertEqual(summary["reference"]["publication"], "US20250258361A1")


if __name__ == "__main__":
    unittest.main()
