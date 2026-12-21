"""The team's own thresholds, rankings and shortlists never reach a later instance as the user's requirements
(os-optics-agent#12, principle 15 and the 2026-12-13 practice comment, items 1 and 4).

Every brief labels the lead's mandates, the team's criteria, the open tasks and a predecessor's handoff note as the
team's revisable views, apart from the mission inputs (the user's words); a user-directed lead routes the choices
that are the user's to the user instead of settling them as team assumptions; ``team skill new --from`` packages
methods and carries criteria and assumptions only as labelled context. What must survive is asserted too: the
user's request verbatim and immutable, origin rules, helpers working unattended in both modes, the autonomous lead's
unattended section, and the guidance's evaluator and permission limits.
"""

from __future__ import annotations

import os
from pathlib import Path
import unittest

from tests.test_team import REQUEST, TeamCase

from os_optics_kit import _frontmatter as fm, design_mode
from os_optics_kit.team import api

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "optical-design"
#: a number the lead chose: the user's request says nothing about length
LEAD_LIMIT = "also keep length under 120 mm"
HANDOFF = "top 3: A, B, C; Keplerian ruled out at length > 120 mm\n"


class BriefProvenanceTests(TeamCase):
    def setUp(self):
        super().setUp()
        self.init()
        api.task_open("gal", mandate="drive galilean to the goal", workspace=self.ws)
        api.task_mandate("gal", LEAD_LIMIT, workspace=self.ws)
        api.task_handoff("gal", self.write("h.md", HANDOFF), workspace=self.ws)

    def brief(self, role, task=None):
        return (self.ws / api.brief(role, task=task, workspace=self.ws)["path"]).read_text(encoding="utf-8")

    def test_a_mandate_is_labelled_the_leads_before_its_text(self):
        for role in ("tactical-commander", "secretary"):
            with self.subTest(role=role):
                text = self.brief(role, "gal")
                label = text.index(api.MANDATE_LABEL)
                self.assertIn("not the user's", api.MANDATE_LABEL)
                self.assertIn("not a requirement", api.MANDATE_LABEL)
                self.assertLess(label, text.index(LEAD_LIMIT))
                self.assertLess(text.index("## Mission inputs"), label)  # the user's words come first, unlabelled

    def test_a_handoff_is_orientation_not_requirements(self):
        text = self.brief("tactical-commander", "gal")
        head = text.index("## Handoff from the previous instance")
        label = text.index(api.HANDOFF_LABEL, head)
        self.assertLess(label, text.index("Keplerian ruled out", head))
        for words in ("rankings, shortlists, thresholds", "not the user's requirements",
                      "not proof of infeasibility", "Take facts from the ledger, the design tree and the runs"):
            self.assertIn(words, api.HANDOFF_LABEL)

    def test_the_lead_brief_labels_criteria_and_open_tasks_as_the_teams(self):
        api.ledger_add("criterion", "length under 120 mm", workspace=self.ws)
        text = self.brief("lead")
        self.assertIn(f"Criteria, assumptions and strategies in force ({api.TEAM_VIEWS}):", text)
        tasks = text.index("## Open tasks")
        self.assertLess(text.index("not the user's requirements", tasks), text.index(LEAD_LIMIT, tasks))
        self.assertIn("[L2 criterion, origin internal] length under 120 mm", text)

    def test_a_user_directed_lead_routes_the_users_choices_to_the_user(self):
        os.environ["OS_OPTICS_DESIGN_MODE"] = "user-directed"
        text = self.brief("lead")
        self.assertIn(api.LEAD_USER_DIRECTED.rstrip(), text)
        for words in ("including those your helpers return as open, go to the user",
                      "do not settle them as team assumptions", "the user's explicit decisions win"):
            self.assertIn(words, text)
        self.assertNotIn("Working unattended", text)
        os.environ["OS_OPTICS_DESIGN_MODE"] = "autonomous"
        text = self.brief("lead")
        self.assertNotIn("design mode user-directed", text)
        self.assertIn("## Working unattended (design mode autonomous)", text)  # kept
        self.assertIn(design_mode.UNATTENDED, text)

    def test_helpers_still_work_unattended_and_return_open_choices_in_both_modes(self):
        for mode in ("autonomous", "user-directed"):
            os.environ["OS_OPTICS_DESIGN_MODE"] = mode
            text = self.brief("tactical-commander", "gal")
            with self.subTest(mode=mode):
                self.assertIn(api.HELPER_UNATTENDED.rstrip(), text)
                self.assertIn("Choices that are not yours go into your result for the lead", text)

    def test_the_users_request_stays_verbatim_and_immutable(self):
        for role, task in (("lead", None), ("tactical-commander", "gal"), ("secretary", "gal")):
            with self.subTest(role=role):
                self.assertIn("> " + REQUEST.strip(), self.brief(role, task))
        self.refused("REQUIREMENT_EXISTS", api.init, text="another request", workspace=self.ws)
        self.refused("REQUIREMENT_IMMUTABLE", api.ledger_add, "user-change", "x", source="chat",
                     supersedes="L1", workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.ledger_add, "criterion", "x", origin="user", source="me",
                     workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.ledger_add, "user-change", "x", origin="internal", workspace=self.ws)


class SkillFromEntriesTests(TeamCase):
    def setUp(self):
        super().setUp()
        self.init()
        self.criterion = api.ledger_add("criterion", "length under 120 mm", workspace=self.ws)["id"]
        self.assumption = api.ledger_add("assumption", "a 5 mm lens edge is enough", workspace=self.ws)["id"]
        self.method = api.ledger_add("method", "Galilean from paraxial, then bend L2", conditions="visible",
                                     strength="paired", evidence=["1a2b3c"], workspace=self.ws)["id"]

    def test_internal_entries_alone_are_not_packaged_as_a_method(self):
        for scope in ("task", "project", "user"):
            with self.subTest(scope=scope):
                error = self.refused("METHOD_REQUIRED", api.skill_new, f"tip-{scope}", scope=scope,
                                     description="A tip", from_entries=[self.criterion, self.assumption],
                                     workspace=self.ws)
                self.assertEqual(error.details["kinds"], ["assumption", "criterion"])
        self.refused("METHOD_REQUIRED", api.skill_new, "req", scope="user", description="A tip",
                     from_entries=["L1"], workspace=self.ws)  # the user's requirement is not a method either
        self.assertFalse((self.ws / "user-skills").exists())

    def test_context_entries_are_labelled_and_kept_out_of_the_method(self):
        made = api.skill_new("galilean-start", scope="user", description="Galilean start",
                             from_entries=[self.method, self.criterion], workspace=self.ws)
        _, body = fm.split(Path(made["path"]).read_text(encoding="utf-8"))
        method = body.split("## Method", 1)[1].split("## ", 1)[0]
        self.assertIn("Galilean from paraxial, then bend L2", method)
        self.assertNotIn("length under 120 mm", method)
        context = body.split("## Context from the source project", 1)[1].split("## Provenance", 1)[0]
        self.assertIn("none of them is a requirement in a project that uses this skill", context)
        self.assertIn(f"[{self.criterion} criterion, origin internal] length under 120 mm", context)
        self.assertIn(f"{self.criterion} criterion, origin internal", body.split("## Evidence", 1)[1])
        self.assertIn("not a requirement in any project", body.split("## Provenance", 1)[1])

    def test_a_written_method_still_works_without_entries(self):
        made = api.skill_new("quick-tip", scope="project", description="a tip", method="do x first",
                             workspace=self.ws)
        text = Path(made["path"]).read_text(encoding="utf-8")
        self.assertIn("do x first", text)
        self.assertNotIn("## Context from the source project", text)


class GuidanceProvenanceTests(unittest.TestCase):
    def test_both_modes_label_the_agents_own_numbers_and_keep_their_limits(self):
        for mode, guidance in design_mode.GUIDANCE.items():
            with self.subTest(mode=mode):
                self.assertIn(design_mode.PROVENANCE, guidance)
        autonomous = design_mode.GUIDANCE[design_mode.AUTONOMOUS]
        # kit#216: only the user's own unmet requirements keep the work going; the agent's criteria do not
        self.assertIn("while a requirement of the user is unmet and the user has not stopped or redirected the task",
                      autonomous)
        self.assertIn("Deliver once the requested outcome is supported", autonomous)
        self.assertIn("skills show delivery-depth", autonomous)
        for words in ("The user's explicit instructions win", "never invent that authority",
                      "rewrite the user's requirements", "only with evidence that a stated limit cannot be met"):
            self.assertIn(words, autonomous)
        self.assertIn("Ask the user when a choice is theirs", design_mode.GUIDANCE[design_mode.USER_DIRECTED])

    def test_role_cards_keep_exploring_only_until_the_user_stops_and_mark_whose_limits(self):
        lead = api.role_show("lead")["card"]
        lead_words = " ".join(lead.split())
        self.assertIn("While a requirement of the user is unmet and they have not stopped or redirected the task",
                      lead_words)
        self.assertIn("do not hold up delivery once the requested outcome is supported", lead_words)
        self.assertIn("never passed off as requirements", lead)
        commander = " ".join(api.role_show("tactical-commander")["card"].split())
        self.assertIn("mark the user's limits apart from the lead's and yours", commander)
        self.assertNotIn("tried and ruled out", commander)
        self.assertIn("You do not change the mandate", commander)  # the lead's authority is kept

    def test_skill_pages(self):
        def page(path):
            return " ".join((SKILL / path).read_text(encoding="utf-8").split())

        team = page("workflows/design-team.md")
        self.assertIn("While a requirement of the user is unmet and they have not stopped or redirected the task",
                      team)
        self.assertIn("Your own criteria do not hold up delivery (`workflows/delivery-depth.md`)", team)
        self.assertNotIn("never stop", team)
        self.assertNotIn("endless", team)
        self.assertIn("the user's words are never rewritten", team)
        # kit#216 acceptance (S3): a criterion the agent proposed is fixed before results; a revision is reported
        depth = page("workflows/delivery-depth.md")
        self.assertIn("fix each, with its basis, before you judge results", depth)
        self.assertIn("report with its old value, new value and reason", depth)
        self.assertIn("never changes what is delivered without the user's word", depth)
        self.assertIn("the criteria you revised, what each review covered", depth)
        hosts = page("workflows/design-team/hosts.md")
        self.assertIn("not a security sandbox", hosts)
        self.assertNotIn("OS Optics Agent can:", hosts)
        brief = page("workflows/lens-starting-point/brief.md")
        self.assertIn("source (`user` or `assumed`; an assumed limit is a check after retrieval)", brief)
        self.assertIn("its source (`user` or `assumed`)", page("workflows/lens-starting-point.md"))
        mode = page("tools/mode.md")
        self.assertIn("In both modes the user's explicit decisions win", mode)
        self.assertIn("label your own thresholds, rankings and shortlists as assumptions", mode)


if __name__ == "__main__":
    unittest.main()
