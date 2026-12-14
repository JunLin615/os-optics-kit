"""Autonomous design mode runs unattended (os-optics-agent#12 follow-up): nobody waits to answer, yet the user may
step in at any time.

``os-optics-kit mode`` reports ``interaction`` and, in autonomous mode, guidance that forbids waiting for a human
answer while keeping user instructions, genuine authorisation boundaries and the user's requirements intact. Every
helper brief (commander, secretary, staff, reviews) says nobody waits to answer, in either mode; the lead's brief
says so in autonomous mode only. No skill page, role card or autonomous guidance tells an agent to stop and ask the
user, except where the line is for user-directed mode or a genuine authorisation boundary (publishing under the
user's GitHub account).
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import unittest

from tests.workflow_fixtures import TempDir

from os_optics_kit import design_mode, skills
from os_optics_kit.team import api

ROOT = Path(__file__).resolve().parents[1]
REQUEST = "Design a 4x beam expander for 633 nm, 1 mm input beam, RMS wavefront error under 0.05 waves.\n"

#: phrases that make a design wait for a human answer
BLOCKING = re.compile(r"\bask(s|ing)? (the |your )?user\b|confirm with the user|wait(s|ing)? for (the |a )?(user|reply|"
                      r"answer|human)|\buser'?s? (approval|confirmation)\b|until the user|ask the user to",
                      re.IGNORECASE)
NEGATED = re.compile(r"\b(not|never|no|nobody)\b|n't", re.IGNORECASE)


def blocking(text: str) -> str | None:
    """The first phrase in ``text`` that would make an agent wait for a human, ignoring negated ones ("do not wait
    for a reply") within the same sentence; else None."""
    for match in BLOCKING.finditer(text):
        before = re.split(r"[.;:!?]", text[max(0, match.start() - 40):match.start()])[-1]
        if not NEGATED.search(before):
            return match.group(0)
    return None


#: (page, the line's distinguishing words): asks that are for user-directed mode or a genuine authorisation boundary
ALLOWED = {
    ("contrib/contrib-case.md", "publishes under the user's GitHub account"),
    ("contrib/contrib-tool.md", "publishes under the user's GitHub account"),
    ("workflows/mission-review.md", "`user-directed`"),
    ("tools/mode.md", "`user-directed`"),
}


def _env(test: unittest.TestCase, **values):
    for key in ("OS_OPTICS_USER_SETTINGS", "OS_OPTICS_DESIGN_MODE"):
        old = os.environ.get(key)
        test.addCleanup(os.environ.pop, key, None) if old is None else test.addCleanup(os.environ.__setitem__, key, old)
        os.environ.pop(key, None)
    os.environ.update(values)


class ModeReportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.ws = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        _env(self, OS_OPTICS_USER_SETTINGS=str(self.ws / "settings.json"))

    def test_autonomous_is_unattended_and_keeps_the_user_in_charge(self):
        report = design_mode.describe()
        self.assertEqual((report["mode"], report["interaction"]), ("autonomous", "unattended"))
        guidance = report["guidance"]
        for words in ("nobody is waiting to answer", "do not wait for a reply", "record it as an assumption",
                      "adapt and go on", "no reason to stop", "Instructions the user sends at any time win",
                      "never invent that authority", "only what the user alone may authorise"):
            self.assertIn(words.lower(), guidance.lower())
        self.assertIsNone(blocking(guidance), guidance)

    def test_user_directed_stays_interactive(self):
        os.environ["OS_OPTICS_DESIGN_MODE"] = "user-directed"
        report = design_mode.describe()
        self.assertEqual((report["mode"], report["interaction"]), ("user-directed", "interactive"))
        self.assertIn("Ask the user when a choice is theirs", report["guidance"])
        self.assertNotIn("unattended", report["guidance"].lower())


class BriefTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.ws = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        _env(self, OS_OPTICS_USER_SETTINGS=str(self.ws / "settings.json"), OS_OPTICS_USER_SKILLS=str(self.ws / "us"))
        (self.ws / "request.md").write_text(REQUEST, encoding="utf-8")
        api.init(brief=self.ws / "request.md", workspace=self.ws)
        api.task_open("gal", mandate="drive galilean to the goal", workspace=self.ws)

    def helper_briefs(self) -> dict[str, str]:
        out = {}
        for role, task in (("tactical-commander", "gal"), ("secretary", None), ("optical-staff", None)):
            out[role] = (self.ws / api.brief(role, task=task, workspace=self.ws)["path"]).read_text(encoding="utf-8")
        for kind in ("optical", "mission"):
            out[kind + "-review"] = (self.ws / api.review_start(kind, workspace=self.ws)["path"]).read_text(
                encoding="utf-8")
        return out

    def lead_brief(self) -> str:
        return (self.ws / api.brief("lead", workspace=self.ws)["path"]).read_text(encoding="utf-8")

    def test_every_helper_brief_says_nobody_waits_to_answer_in_both_modes(self):
        for mode in ("autonomous", "user-directed"):
            os.environ["OS_OPTICS_DESIGN_MODE"] = mode
            for role, text in self.helper_briefs().items():
                with self.subTest(mode=mode, role=role):
                    self.assertIn("## Working unattended", text)
                    self.assertIn("not the user, not the lead", text)
                    self.assertIsNone(blocking(text), role)

    def test_the_lead_works_unattended_only_in_autonomous_mode(self):
        os.environ["OS_OPTICS_DESIGN_MODE"] = "autonomous"
        text = self.lead_brief()
        self.assertIn("## Working unattended (design mode autonomous)", text)
        self.assertIn(design_mode.UNATTENDED, text)
        self.assertIn("team ledger add assumption", text)
        os.environ["OS_OPTICS_DESIGN_MODE"] = "user-directed"
        self.assertNotIn("Working unattended", self.lead_brief())

    def test_the_review_brief_still_ends_with_its_submission_steps(self):
        text = self.helper_briefs()["mission-review"]
        self.assertLess(text.index("## Working unattended"), text.index("## Submitting"))


class NoBlockingGuidanceTests(unittest.TestCase):
    """A regression lint: guidance never tells an agent to stop and wait for the user outside the allowed lines."""

    def pages(self):
        skill = ROOT / skills.ENTRY_DIR
        for path in sorted(skill.rglob("*.md")):
            yield path.relative_to(skill).as_posix(), path.read_text(encoding="utf-8")
        for row in api.role_list()["roles"]:
            yield "role " + row["name"], api.role_show(row["name"])["card"]
        yield "guidance autonomous", design_mode.GUIDANCE[design_mode.AUTONOMOUS]

    def test_no_page_waits_for_the_user(self):
        found = []
        for name, text in self.pages():
            for line in text.splitlines():
                if blocking(line) and not any(page == name and words in line for page, words in ALLOWED):
                    found.append(f"{name}: {line.strip()}")
        self.assertEqual(found, [])

    def test_the_allowed_asks_still_exist(self):
        # a stale allowance would hide a regression elsewhere on the page
        pages = dict(self.pages())
        for page, words in ALLOWED:
            with self.subTest(page=page):
                self.assertTrue(any(blocking(line) and words in line for line in pages[page].splitlines()))

    def test_the_lint_catches_blocking_phrases(self):
        for text in ("Ask the user when the goal is unclear.", "or ask the user to start it",
                     "Wait for the user's reply before optimising.", "Get the user's approval of the plan.",
                     "Stop until the user answers."):
            self.assertIsNotNone(blocking(text), text)
        self.assertIsNone(blocking("Do not wait for a reply."))


if __name__ == "__main__":
    unittest.main()
