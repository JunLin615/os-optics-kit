"""The lens starting-point workflow (#46): workflows/lens-starting-point.md and its subpages.

Always: the pages are a valid workflow reference of the optical-design skill (front matter, sections, budget, LF,
vendor-neutral, links that resolve and reach every subpage), every quoted ``os-optics-lens`` command uses a
subcommand from a fixed list run against os-optics-lens ``main`` while writing them, every quoted ``os-optics-kit``
command exists, and scripts/lens_workflow_smoke.py refuses an existing output directory. The smoke's expectations
agree with the pages (brief.md's request, example.md's and reference-layout.md's quoted facts), a moved STABLE fact
fails by name and a moved VOLATILE (collection) fact is only reported as drift.

With os-optics-lens and the engine importable, scripts/lens_workflow_smoke.py runs the worked example end to end on
the installed collection (about 20 s). Without them that test skips; ``OS_OPTICS_KIT_REQUIRE_LENS=1`` makes the skip a
failure.
"""

from __future__ import annotations

import copy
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
#: the os-optics-lens subcommands the pages may quote: each was run while writing them (os-optics-lens main ea522ed6)
LENS_SUBCOMMANDS = {"info", "facets", "fields", "search", "compare", "inspect", "project", "help"}
SUBCOMMAND = re.compile(r"[a-z][a-z-]*")
KIT_COMMAND = re.compile(r"^os-optics-kit\s+([a-z][a-z-]*)")
FENCE = re.compile(r"^\s*```")
SPAN = re.compile(r"`([^`\n]+)`")
REQUIRE_LENS = os.environ.get("OS_OPTICS_KIT_REQUIRE_LENS") == "1"
HAS_LENS = all(importlib.util.find_spec(name) is not None for name in ("os_optics_lens", "os_optics"))
JSON_BLOCK = re.compile(r"```json\n(.*?)```", re.S)


def _lens_subcommand(line):
    """The subcommand of an `os-optics-lens` command at the start of a code line or span (after its global options,
    each optionally followed by one value), or None. Token parsing, not a regular expression with nested repeats."""
    words = line.split()
    if not words or words[0] != "os-optics-lens":
        return None
    i = 1
    while i < len(words) and words[i].startswith("--"):
        i += 2 if i + 2 < len(words) and not words[i + 1].startswith("-") else 1
    return words[i] if i < len(words) and SUBCOMMAND.fullmatch(words[i]) else None


def _smoke():
    spec = importlib.util.spec_from_file_location("lens_workflow_smoke", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _passing(smoke):
    """Observed facts equal to every expectation of the smoke."""
    def value(expected):
        if isinstance(expected, smoke.Near):
            return expected.value
        if isinstance(expected, smoke.AtMost):
            return 0.0
        return copy.deepcopy(expected)
    return {name: value(expected) for name, expected in {**smoke.STABLE, **smoke.VOLATILE}.items()}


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
        self.assertEqual(reference["requires"], "os-optics-lens; os-optics>=0.18,<0.19")
        self.assertEqual(reference["version"], "0.1.1")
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
                subcommand = _lens_subcommand(line)
                lens += [(path.name, subcommand)] if subcommand else []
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


class LensWorkflowSmokeExpectations(unittest.TestCase):
    """The smoke's fact checks, without os-optics-lens: STABLE facts fail, VOLATILE facts drift."""

    @classmethod
    def setUpClass(cls):
        cls.smoke = _smoke()

    def test_expected_facts_pass_without_drift(self):
        self.assertEqual(self.smoke.assess(_passing(self.smoke)), ([], []))

    def test_a_moved_stable_fact_fails_by_name(self):
        moves = {"chosen.native_project_sha256": "0" * 64, "chosen.file_sha256": None,
                 "baseline.paraxial_efl_mm": 35.0045, "targets.focus_d": "UNMET", "targets.focus_d_value_mm": -0.06,
                 "starting_point.chosen_listed": False, "chosen.revision": 2, "reference.revision": 2,
                 "reference.entrance_pupil_f_number": 1.3034, "reference.native_project_sha256": "0" * 64,
                 "reference.publication": "US0000000A1", "reference.final_powered_vertex_to_sensor_mm": 18.77,
                 "chosen.provenance_type": "patent", "chosen.license_notices": ["LICENSE", "licenses/notice-01.txt"],
                 "lens.license_expression": None,
                 "reference.original_reference": {"type": "patent", "reference": "US20250258361A1"},
                 "reference.vertex_to_sensor_includes_cover_glass": True,
                 "baseline.field_points_error": None}
        for name, moved in moves.items():
            with self.subTest(fact=name):
                observed = _passing(self.smoke)
                observed[name] = moved
                failures, drift = self.smoke.assess(observed)
                self.assertEqual([f["fact"] for f in failures], [name])
                self.assertEqual(failures[0]["observed"], moved)
                self.assertEqual(drift, [])
        observed = _passing(self.smoke)
        del observed["reference.revision"]
        self.assertEqual([f["fact"] for f in self.smoke.assess(observed)[0]], ["reference.revision"])

    def test_tolerances_of_the_numeric_facts(self):
        observed = _passing(self.smoke)
        observed.update({"baseline.paraxial_efl_mm": 35.0027 + 9e-4, "targets.focus_d_value_mm": -0.0499})
        self.assertEqual(self.smoke.assess(observed)[0], [])
        observed["baseline.paraxial_efl_mm"] = True
        self.assertEqual([f["fact"] for f in self.smoke.assess(observed)[0]], ["baseline.paraxial_efl_mm"])

    def test_a_moved_collection_fact_is_drift_only(self):
        observed = _passing(self.smoke)
        observed["specification.total"] = {"evaluated": 950, "MATCH": 0, "UNCONFIRMED": 34, "DOES_NOT_MATCH": 916}
        observed["starting_point.chosen_position"] = 2
        observed["starting_point.chosen_outcome"] = "UNCONFIRMED"
        observed["lens_snapshot.id"] = "0123456789abcdef"
        observed["compare.first_order.total_track_mm"]["values"][1] = 99.0
        failures, drift = self.smoke.assess(observed)
        self.assertEqual(failures, [])
        self.assertEqual({d["fact"] for d in drift},
                         {"specification.total", "starting_point.chosen_position", "starting_point.chosen_outcome",
                          "lens_snapshot.id", "compare.first_order.total_track_mm"})
        position = next(d for d in drift if d["fact"] == "starting_point.chosen_position")
        self.assertEqual((position["expected"], position["observed"]), (1, 2))
        self.assertEqual(set(self.smoke.STABLE) & set(self.smoke.VOLATILE), set())

    def test_brief_request_is_the_smoke_request_with_the_hard_focal_length(self):
        text = (PAGE.with_suffix("") / "brief.md").read_text(encoding="utf-8")
        request = json.loads(JSON_BLOCK.search(text).group(1))
        expected = {k: v for k, v in self.smoke.STARTING_POINT.items() if k != "fields"}
        self.assertEqual(request, expected)
        self.assertIn({"id": "efl_hard", "fact": "first_order.effective_focal_length_mm", "op": "between_inclusive",
                       "value": [33, 37]}, request["constraints"])

    def test_example_quotes_the_smoke_expectations(self):
        text = (PAGE.with_suffix("") / "example.md").read_text(encoding="utf-8")
        flat = re.sub(r"\s+", " ", text)
        stable, volatile = self.smoke.STABLE, self.smoke.VOLATILE
        spec = volatile["specification.total"]
        start = volatile["starting_point.total"]
        quoted = [
            volatile["lens_snapshot.id"], str(volatile["lens_snapshot.records"]),
            f"`records: {volatile['image_circle_records']}`",
            "evaluated {evaluated}, MATCH {MATCH}, UNCONFIRMED {UNCONFIRMED}, DOES_NOT_MATCH {DOES_NOT_MATCH}".format(
                **spec),
            f"MATCH {start['MATCH']}, UNCONFIRMED {start['UNCONFIRMED']}, {start['hard_shortfall']} fail a hard limit",
            f"1 `{self.smoke.CHOSEN}` MATCH", f"2 `{volatile['starting_point.listed'][1]}` MATCH",
            f"6 `{volatile['starting_point.listed'][5]}` UNCONFIRMED",
            f"`{self.smoke.CHOSEN_SHA256[:8]}...{self.smoke.CHOSEN_SHA256[-5:]}`",
            f"`efl_mm` {stable['baseline.paraxial_efl_mm'].value}", f"revision {stable['chosen.revision']}",
            f"`{stable['baseline.field_points_error']}`", f"`{stable['targets.focus_d']}`, -0.0087 mm",
            f"`{volatile['compare.aperture.entrance_pupil_f_number']['values']}`".replace("None", "null"),
            f"`License-Expression` {stable['lens.license_expression']}", "drift", "fails"]
        for phrase in quoted:
            self.assertIn(phrase, flat)
        self.assertIn(" ".join(self.smoke.COMPARED), flat)
        self.assertNotIn("pancake-28-f2-trial", text)

    def test_reference_layout_quotes_the_stable_reference_facts(self):
        text = (PAGE.with_suffix("") / "reference-layout.md").read_text(encoding="utf-8")
        record = json.loads(JSON_BLOCK.search(text).group(1))
        stable = self.smoke.STABLE
        self.assertEqual(record["record"], self.smoke.REFERENCE)
        self.assertEqual(record["revision"], stable["reference.revision"])
        self.assertEqual(record["snapshot"], self.smoke.VOLATILE["lens_snapshot.id"])
        self.assertEqual(record["native_project_sha256"], self.smoke.REFERENCE_SHA256)
        rows = {row[0]: row[1:] for row in record["facts"]}
        for fact, (value, unit, basis, conditions) in rows.items():
            with self.subTest(fact=fact):
                self.assertTrue(stable[f"reference.{fact.split('.', 1)[1]}"].holds(value))
                self.assertTrue(unit and basis and conditions)
        back_focus = rows["first_order.final_powered_vertex_to_sensor_mm"]
        self.assertIs(stable["reference.vertex_to_sensor_includes_cover_glass"], False)
        self.assertIn("cover glass excluded", back_focus[3])
        self.assertIn("not comparable", " ".join(record["differences"]))


class LensWorkflowExample(unittest.TestCase):
    def setUp(self):
        if not HAS_LENS:
            if REQUIRE_LENS:
                self.fail("os-optics-lens and os-optics are required (OS_OPTICS_KIT_REQUIRE_LENS=1)")
            self.skipTest("os-optics-lens or os-optics is not installed")

    def test_worked_example_runs_end_to_end(self):
        smoke = _smoke()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "example"
            done = subprocess.run([sys.executable, str(SCRIPT), str(out)], capture_output=True, text=True,
                                  check=False, timeout=900)
            self.assertTrue((out / "transcript.jsonl").is_file())
            self.assertTrue((out / "work.source.json").is_file())
            source = json.loads((out / "work.source.json").read_text(encoding="utf-8"))
        self.assertEqual(done.returncode, 0, done.stdout[-2000:] + done.stderr[-2000:])
        self.assertEqual((source["record_id"], source["native_project_sha256"]), (smoke.CHOSEN, smoke.CHOSEN_SHA256))
        self.assertEqual((source["license"]["expression"], source["license"]["notices"]), ("MIT", ["LICENSE"]))
        summary = json.loads(done.stdout)
        self.assertEqual(summary["status"], "OK")
        self.assertEqual(summary["failures"], [])
        self.assertTrue(summary["lens_snapshot"]["id"])
        self.assertIn(smoke.CHOSEN, summary["starting_point"]["listed"])
        sha = summary["sha256"]
        self.assertEqual(len({sha["record"], sha["written"], sha["file"]}), 1)
        self.assertEqual(summary["baseline"]["check"], "ACCEPTED")
        self.assertIs(summary["baseline"]["targets_declared"], False)
        self.assertTrue(summary["chosen"]["provenance"]["reference"])
        self.assertEqual(summary["chosen"]["license"]["expression"], "MIT")
        self.assertIn("Objective", summary["targets"]["ids"])
        self.assertIn(summary["targets"]["assessed"].get("focus_d"), ("MET", "UNMET"))
        self.assertEqual(summary["reference"]["publication"], "US20250258361A1")
        self.assertEqual(summary["reference"]["original_reference"]["reference"], "US20250258361A1")
        self.assertEqual(summary["baseline"]["field_points_error"], "STOP_AMBIGUOUS")
        self.assertIsInstance(summary["drift"], list)
        for entry in summary["drift"]:
            self.assertIn(entry["fact"], smoke.VOLATILE)
            self.assertEqual(set(entry), {"fact", "expected", "observed"})


if __name__ == "__main__":
    unittest.main()
