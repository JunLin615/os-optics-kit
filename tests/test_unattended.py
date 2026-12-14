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

#: phrases that make a design wait for a human
BLOCKING = re.compile(
    r"\bask(s|ing)? (the |your |them\b)(user\b)?|\bask them\b|confirm with the user|check with the user|"
    r"wait(s|ing)? (for|on) (the |a |their )?(user|reply|answer|human|approval|go-ahead|confirmation)|"
    r"await(s|ing)? (the user|approval|confirmation|a reply)|\buser'?s? (approval|confirmation|go-ahead)\b|"
    r"until the user|let the user (choose|decide|pick)|stop and ask|ask the user to",
    re.IGNORECASE)
#: a negation that directly governs the blocking verb ("do not wait for a reply", "never ask the user")
NEGATED = re.compile(r"(\b(not|never|no need to)|n't)\s+(stop to\s+|stop and\s+)?$", re.IGNORECASE)


def blocking(text: str) -> str | None:
    """The first phrase in ``text`` (line breaks read as spaces) that would make an agent wait for a human, ignoring
    one directly negated ("do not wait for a reply", "never ask the user"); else None."""
    flat = re.sub(r"\s+", " ", text)
    for match in BLOCKING.finditer(flat):
        if not NEGATED.search(flat[max(0, match.start() - 30):match.start()]):
            return match.group(0)
    return None


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.;!?])\s+|\n\s*\n|\n\s*[-|*#]", re.sub(r"[ \t]*\n[ \t]*(?![-|*#\n])", " ", text))
            if part.strip()]


#: (page, the exact blocking sentence's distinguishing words): asks for user-directed mode or a genuine authorisation
#: boundary (publishing under the user's GitHub account)
ALLOWED = {
    ("contrib/contrib-case.md", "publishes under the user's GitHub account: confirm with the user first"),
    ("contrib/contrib-tool.md", "publishes under the user's GitHub account: confirm with the user first"),
    ("workflows/mission-review.md", "in `user-directed`, ask the user."),
    ("tools/mode.md", "In `user-directed`, ask the user when a choice is theirs."),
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

    def test_the_lead_brief_never_waits_for_the_user(self):
        os.environ["OS_OPTICS_DESIGN_MODE"] = "autonomous"
        self.assertIsNone(blocking(self.lead_brief()))

    def test_the_review_history_adds_no_section_on_working_unattended(self):
        os.environ["OS_OPTICS_DESIGN_MODE"] = "autonomous"
        rid = api.review_start("mission", workspace=self.ws)["id"]
        (self.ws / "initial.md").write_text("the goal is a short expander\n", encoding="utf-8")
        api.review_submit(rid, self.ws / "initial.md", stage="initial", workspace=self.ws)
        text = (self.ws / api.review_history(rid, workspace=self.ws)["path"]).read_text(encoding="utf-8")
        self.assertNotIn("Working unattended", text)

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
            for sentence in _sentences(text):
                if blocking(sentence) and not any(page == name and words in sentence for page, words in ALLOWED):
                    found.append(f"{name}: {sentence}")
        self.assertEqual(found, [])

    def test_the_allowed_asks_still_exist(self):
        # a stale allowance would hide a regression elsewhere on the page
        pages = dict(self.pages())
        for page, words in ALLOWED:
            with self.subTest(page=page):
                self.assertTrue(any(blocking(sentence) and words in sentence for sentence in _sentences(pages[page])))

    def test_the_lint_catches_blocking_phrases(self):
        for text in ("Ask the user when the goal is unclear.", "or ask the user to start it",
                     "Wait for the user's reply before optimising.", "Get the user's approval of the plan.",
                     "Stop until the user answers.", "When a tool is not available, ask the user to install it.",
                     "If no reviewer is available, ask the user.", "If unsure, ask the\nuser.",
                     "Check with the user first.", "Let the user choose the glass.", "Await approval of the plan.",
                     "Get the user's go-ahead.", "Stop and ask.", "Ask them which route to take."):
            self.assertIsNotNone(blocking(text), text)
        for text in ("Do not wait for a reply.", "Never ask the user.", "Do not stop to ask for confirmation.",
                     "don't wait for their reply"):
            self.assertIsNone(blocking(text), text)


if __name__ == "__main__":
    unittest.main()
