"""The design team record (issue os-optics-agent#12): ``os-optics-kit team``, engine-free except where marked.

The user's requirement is recorded verbatim once and never rewritten; user-owned entries are superseded only by
user-owned entries with a source; facts need evidence and methods need conditions and evidence strength; a stopped
route is not reported as infeasible; briefs are written by the kit from the record (a commander's carries its
mandate and the last handoff); a review's first stage withholds the team's criteria, views and rankings and the
second stage is refused until the first judgement is in; status reports observations, not thresholds; private
skills keep provenance, never overwrite and never shadow the public skill. Every role card is host-neutral.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import unittest

from tests import tree_fixtures as tf
from tests.workflow_fixtures import TempDir, invoke, requires_engine

from os_optics_kit import _frontmatter as fm, cli, skills, team_tool
from os_optics_kit import workflow_common as wc
from os_optics_kit.team import api
from os_optics_kit.team.store import ACTOR_ENV, TeamStore

REQUEST = "Design a 4x beam expander for 633 nm, 1 mm input beam, RMS wavefront error under 0.05 waves.\n"


class TeamCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.ws = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        for key in ("OS_OPTICS_USER_SKILLS", "SOURCE_DATE_EPOCH", "OS_OPTICS_USER_SETTINGS", "OS_OPTICS_DESIGN_MODE",
                    *ACTOR_ENV.values()):
            self.addCleanup(os.environ.pop, key, None) if key not in os.environ else \
                self.addCleanup(os.environ.__setitem__, key, os.environ[key])
        os.environ["OS_OPTICS_USER_SKILLS"] = str(self.ws / "user-skills")
        os.environ["OS_OPTICS_USER_SETTINGS"] = str(self.ws / "user-settings.json")
        os.environ.pop("OS_OPTICS_DESIGN_MODE", None)
        for variable in ACTOR_ENV.values():  # the host's attestation is per test (``as_agent``), never inherited
            os.environ.pop(variable, None)

    def write(self, name: str, text: str) -> Path:
        path = self.ws / name
        path.write_text(text, encoding="utf-8")
        return path

    def init(self):
        return api.init(brief=self.write("request.md", REQUEST), workspace=self.ws)

    def refused(self, code: str, fn, *args, **kwargs) -> wc.WorkflowError:
        with self.assertRaises(wc.WorkflowError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return caught.exception

    def cli(self, *argv):
        return invoke(team_tool.main, [*argv, "--workspace", str(self.ws)])

    @contextlib.contextmanager
    def as_agent(self, session: str | None, **facts: str):
        """Run as the agent the host attests (``DSH_SESSION_ID`` and ``DSH_OSO_*``); None: a host that attests none."""
        saved = {v: os.environ.get(v) for v in ACTOR_ENV.values()}
        for variable in ACTOR_ENV.values():
            os.environ.pop(variable, None)
        if session is not None:
            os.environ[ACTOR_ENV["session"]] = session
            for field, value in facts.items():
                os.environ[ACTOR_ENV[field]] = value
        try:
            yield
        finally:
            for variable, value in saved.items():
                if value is None:
                    os.environ.pop(variable, None)
                else:
                    os.environ[variable] = value


class RequirementAndLedgerTests(TeamCase):
    def test_hand_edited_journal_is_refused_not_misread(self):
        self.init()
        api.route_open("kep", intent="two positive groups", workspace=self.ws)
        journal = self.ws / ".os-optics" / "team" / "journal.jsonl"
        lines = journal.read_text(encoding="utf-8").splitlines()
        event = json.loads(lines[1])
        del event["name"]
        journal.write_text(lines[0] + "\n" + json.dumps(event) + "\n", encoding="utf-8")
        error = self.refused("TEAM_JOURNAL_CORRUPT", api.status, workspace=self.ws)
        self.assertEqual((error.details or {}).get("seq"), 2)
        journal.write_text(lines[1] + "\n", encoding="utf-8")
        self.refused("TEAM_JOURNAL_CORRUPT", api.status, workspace=self.ws)
        for broken in ({"text": None}, {"origin": 3}):
            ledger = json.loads(lines[0])
            ledger.update(broken)
            journal.write_text(json.dumps(ledger) + "\n", encoding="utf-8")
            self.refused("TEAM_JOURNAL_CORRUPT", api.brief, "lead", workspace=self.ws)
        journal.write_text(lines[0] + "\n" + json.dumps({**event, "name": "kep", "action": "jump"}) + "\n",
                           encoding="utf-8")
        self.refused("TEAM_JOURNAL_CORRUPT", api.status, workspace=self.ws)
        journal.write_text(lines[0] + "\nnot json\n", encoding="utf-8")
        self.refused("TEAM_JOURNAL_CORRUPT", api.status, workspace=self.ws)

    def test_team_records_cannot_claim_the_users_origin(self):
        self.init()
        for origin in ("user", "external"):
            self.refused("ARGUMENTS_INVALID", api.ledger_add, "criterion", "WFE < 0.05", origin=origin, source="mail",
                         workspace=self.ws)

    def test_old_mac_line_endings_keep_the_archive_readable(self):
        path = self.ws / "request.md"
        path.write_bytes(b"line one\rline two\r\nline three\n")
        api.init(brief=path, workspace=self.ws)
        text = (self.ws / api.review_start("mission", workspace=self.ws)["path"]).read_text(encoding="utf-8")
        self.assertIn("> line one\n> line two\n> line three", text)

    def test_requirement_is_verbatim_and_recorded_once(self):
        self.refused("TEAM_NOT_FOUND", api.status, workspace=self.ws)
        result = self.init()
        self.assertEqual(result["id"], "L1")
        store = TeamStore(self.ws)
        entry = api.fold(store.events())["requirement"]
        self.assertEqual(store.read_archived(entry["file"]), REQUEST)
        self.refused("REQUIREMENT_EXISTS", api.init, text="something else", workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.ledger_add, "requirement", "x", workspace=self.ws)

    def test_user_records_are_protected(self):
        self.init()
        self.refused("SOURCE_REQUIRED", api.ledger_add, "user-change", "allow 150 mm", workspace=self.ws)
        change = api.ledger_add("user-change", "allow 150 mm length", source="user, chat", workspace=self.ws)
        criterion = api.ledger_add("criterion", "RMS WFE at 633 nm", layer="final", workspace=self.ws)
        self.refused("REQUIREMENT_IMMUTABLE", api.ledger_add, "criterion", "x", supersedes="L1", workspace=self.ws)
        self.refused("USER_RECORD_PROTECTED", api.ledger_add, "assumption", "length is soft",
                     supersedes=change["id"], workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.ledger_add, "constraint", "x", origin="internal", workspace=self.ws)
        newer = api.ledger_add("user-change", "allow 160 mm", source="user, mail", supersedes=change["id"],
                               workspace=self.ws)
        revised = api.ledger_add("criterion", "RMS WFE over the field", layer="final", supersedes=criterion["id"],
                                 workspace=self.ws)
        self.refused("ENTRY_SUPERSEDED", api.ledger_add, "criterion", "x", supersedes=criterion["id"],
                     workspace=self.ws)
        current = {e["id"] for e in api.ledger_list(workspace=self.ws)["entries"]}
        self.assertEqual(current, {"L1", newer["id"], revised["id"]})
        every = api.ledger_list(all=True, workspace=self.ws)["entries"]
        self.assertEqual(len(every), 5)
        old = next(e for e in every if e["id"] == criterion["id"])
        self.assertEqual(old["superseded_by"], revised["id"])

    def test_facts_need_evidence_and_methods_need_conditions(self):
        self.init()
        self.refused("EVIDENCE_REQUIRED", api.ledger_add, "fact", "L2 limits the WFE", workspace=self.ws)
        api.ledger_add("fact", "spot 3 um", evidence=["1a2b3c4d5e6f"], layer="proxy", workspace=self.ws)
        api.ledger_add("view", "L2 bending limits the WFE", by="optical-staff", workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.ledger_add, "method", "start Galilean", workspace=self.ws)
        method = api.ledger_add("method", "start Galilean from paraxial", conditions="low power",
                                strength="paired", counterexamples=["fails at f/2"], workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.ledger_add, "method", "x", conditions="c", strength="proven",
                     workspace=self.ws)
        entry = api.ledger_list(["method"], workspace=self.ws)["entries"][0]
        self.assertEqual((entry["id"], entry["strength"], entry["counterexamples"]),
                         (method["id"], "paired", ["fails at f/2"]))

    def test_journal_is_gap_free_and_survives_a_cut_line(self):
        self.init()
        api.ledger_add("assumption", "paraxial is enough to start", workspace=self.ws)
        journal = self.ws / ".os-optics" / "team" / "journal.jsonl"
        with journal.open("a", encoding="utf-8") as handle:
            handle.write('{"seq": 3, "type": "led')
        self.assertEqual([e["seq"] for e in TeamStore(self.ws).events()], [1, 2])
        api.ledger_add("assumption", "glass from the catalog", workspace=self.ws)
        self.assertEqual([e["seq"] for e in TeamStore(self.ws).events()], [1, 2, 3])
        for line in journal.read_text(encoding="utf-8").splitlines():
            self.assertEqual(json.loads(line)["schema"], "os-optics-kit.team.event")


class RouteTaskBriefTests(TeamCase):
    def test_routes_and_stopping_is_not_infeasibility(self):
        self.init()
        api.route_open("galilean", intent="negative first group", workspace=self.ws)
        self.refused("ROUTE_EXISTS", api.route_open, "galilean", intent="x", workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.route_set, "galilean", status="infeasible", reason="x",
                     workspace=self.ws)
        result = api.route_set("galilean", status="stopped", reason="WFE plateau", workspace=self.ws)
        self.assertIn("not prove", result["note"])
        api.route_note("galilean", "tried 3 starts", spent="12 runs", workspace=self.ws)
        status = api.status(workspace=self.ws)
        self.assertEqual(status["observations"]["routes"]["stopped"], ["galilean"])
        self.assertEqual(status["design_mode"], "autonomous")
        os.environ["OS_OPTICS_DESIGN_MODE"] = "用户主导"
        self.assertEqual(api.status(workspace=self.ws)["design_mode"], "user-directed")
        os.environ["OS_OPTICS_DESIGN_MODE"] = "turbo"
        status = api.status(workspace=self.ws)
        self.assertEqual(status["design_mode"], "autonomous")
        self.assertTrue(any("OS_OPTICS_DESIGN_MODE" in n for n in status["notes"]))
        os.environ.pop("OS_OPTICS_DESIGN_MODE")
        (self.ws / "user-settings.json").write_bytes('{"design_mode": "用户主导"}'.encode("gbk"))
        self.assertEqual(api.status(workspace=self.ws)["design_mode"], "autonomous", "an unreadable file is a note")
        self.assertTrue(any("not proofs of infeasibility" in n for n in status["notes"]))
        self.assertEqual(status["observations"]["requirements_in_force"],
                         {"requirement": 1, "user-change": 0, "constraint": 0, "criterion": 0})

    def test_core_optimisation_guidance_reaches_the_right_briefs(self):
        self.init()
        mandate = "Optimise Galilean WFE within 2 hours. Return best node and cost at target or limit."
        api.task_open("gal-opt", mandate=mandate, workspace=self.ws)

        def brief(*args):
            code, out, err = self.cli("brief", *args)
            self.assertEqual(code, 0, err)
            return " ".join((self.ws / out["path"]).read_text(encoding="utf-8").split())

        lead = brief("lead")
        commander = brief("tactical-commander", "--task", "gal-opt")
        for text in (lead, commander):
            self.assertIn(mandate, text)
        self.assertIn("give each coupled route a commander", lead)
        self.assertIn("Work alone on routine requests", lead)
        self.assertIn("separate commanders in parallel", lead)
        self.assertIn("Decide design concurrency separately from heavy solves", lead)
        self.assertIn("without waiting for every route", lead)
        self.assertIn("your own solution and records", commander)
        self.assertIn("Inspect raw evidence", lead)
        self.assertIn("costs, open choices and node IDs", commander)
        self.assertNotIn("give each coupled route a commander", commander)

    def test_commander_brief_carries_mandate_and_handoff(self):
        self.init()
        api.ledger_add("criterion", "RMS WFE under 0.05 waves", layer="final", workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.brief, "tactical-commander", workspace=self.ws)
        api.task_open("gal-opt", mandate="drive galilean to the WFE goal", workspace=self.ws)
        api.task_mandate("gal-opt", "also keep length under 120 mm", workspace=self.ws)
        api.task_instance("gal-opt", "c1", phase="start", workspace=self.ws)
        api.task_handoff("gal-opt", self.write("h.md", "best 0.07 waves at node abc; next: aspherise L2\n"),
                         instance="c1", workspace=self.ws)
        api.task_instance("gal-opt", "c1", phase="end", reason="context full", workspace=self.ws)
        result = api.brief("tactical-commander", task="gal-opt", workspace=self.ws)
        text = (self.ws / result["path"]).read_text(encoding="utf-8")
        for needle in ("# Tactical commander", REQUEST.strip(), "drive galilean", "also keep length",
                       "aspherise L2", "RMS WFE under 0.05 waves"):
            self.assertIn(needle, text)
        self.assertEqual(result["prompt"], f"Read {(self.ws / result['path']).as_posix()} and follow it. "
                                           f"Work in {self.ws.as_posix()}.")
        self.assertEqual(result["tokens"], fm.token_estimate(text))
        api.task_close("gal-opt", "reached 0.045 waves", workspace=self.ws)
        self.refused("TASK_CLOSED", api.task_handoff, "gal-opt", self.ws / "h.md", workspace=self.ws)

    def test_briefs_get_their_own_files_and_staff_stay_independent(self):
        self.init()
        api.ledger_add("criterion", "SECRET-CRITERION", layer="final", workspace=self.ws)
        api.ledger_add("view", "SECRET-VIEW", workspace=self.ws)
        api.task_open("a", mandate="route a", workspace=self.ws)
        api.task_open("b", mandate="route b", workspace=self.ws)
        paths = {api.brief("tactical-commander", task=t, workspace=self.ws)["path"] for t in ("a", "b", "a")}
        paths |= {api.brief("lead", workspace=self.ws)["path"] for _ in range(2)}
        self.assertEqual(len(paths), 5, paths)
        self.refused("USE_REVIEW_START", api.brief, "mission-staff", workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.brief, "lead", task="a", workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.brief, "optical-staff", task="a", workspace=self.ws)
        staff = api.brief("optical-staff", focus="is route a sound?", workspace=self.ws)
        text = (self.ws / staff["path"]).read_text(encoding="utf-8")
        self.assertIn("is route a sound?", text)
        for secret in ("SECRET-CRITERION", "SECRET-VIEW"):
            self.assertNotIn(secret, text)
        self.assertIn("criterion", staff["withheld"])
        with contextlib.chdir(self.ws):
            out = api.brief("lead", out="rel/lead.md", workspace=self.ws)
        self.assertEqual(out["path"], "rel/lead.md")
        self.assertTrue((self.ws / "rel" / "lead.md").is_file())

    def test_lead_and_secretary_briefs_show_the_team_state(self):
        self.init()
        api.route_open("kep", intent="two positive groups", workspace=self.ws)
        api.ledger_add("strategy", "explore kep before aspheres", workspace=self.ws)
        for role in ("lead", "secretary"):
            text = (self.ws / api.brief(role, workspace=self.ws)["path"]).read_text(encoding="utf-8")
            self.assertIn("explore kep before aspheres", text)
            self.assertIn("two positive groups", text)


class ReviewTests(TeamCase):
    def setUp(self):
        super().setUp()
        self.init()
        api.ledger_add("constraint", "length under 120 mm", source="user, chat", workspace=self.ws)
        api.ledger_add("criterion", "SECRET-CRITERION spot under 2 um", layer="proxy", workspace=self.ws)
        api.ledger_add("view", "SECRET-VIEW L2 is the culprit", workspace=self.ws)
        api.ledger_add("strategy", "SECRET-STRATEGY push kep", workspace=self.ws)
        api.route_open("kep", intent="ROUTE-INTENT two positive groups", workspace=self.ws)
        api.route_set("kep", status="paused", reason="SECRET-REASON slow", workspace=self.ws)

    def test_mission_review_starts_blank_and_history_waits(self):
        result = api.review_start("mission", workspace=self.ws)
        self.assertEqual(result["id"], "R1")
        self.assertTrue({"criterion", "view", "strategy", "metrics", "routes"} <= set(result["withheld"]))
        text = (self.ws / result["path"]).read_text(encoding="utf-8")
        self.assertIn(REQUEST.strip(), text)
        self.assertIn("length under 120 mm", text)
        for secret in ("SECRET-", "ROUTE-INTENT"):
            self.assertNotIn(secret, text)
        self.refused("INITIAL_JUDGEMENT_MISSING", api.review_history, "R1", workspace=self.ws)
        self.refused("INITIAL_JUDGEMENT_MISSING", api.review_submit, "R1", self.write("f.md", "final"),
                     stage="final", workspace=self.ws)
        api.review_submit("R1", self.write("i.md", "the goal is a short expander"), stage="initial",
                          workspace=self.ws)
        lines = len(TeamStore(self.ws).events())
        again = api.review_submit("R1", self.ws / "i.md", stage="initial", workspace=self.ws)
        self.assertEqual((again["repeated"], again["seq"], len(TeamStore(self.ws).events())), (True, lines, lines))
        self.refused("REVIEW_STAGE_SUBMITTED", api.review_submit, "R1", self.write("i.md", "another text"),
                     stage="initial", workspace=self.ws)
        history = (self.ws / api.review_history("R1", workspace=self.ws)["path"]).read_text(encoding="utf-8")
        for secret in ("SECRET-CRITERION", "SECRET-VIEW", "SECRET-STRATEGY", "SECRET-REASON"):
            self.assertIn(secret, history)
        api.review_submit("R1", self.ws / "f.md", stage="final", workspace=self.ws)
        last = api.status(workspace=self.ws)["observations"]["last_review"]["mission"]
        self.assertEqual(last, {"id": "R1", "stage": "final"})

    def test_optical_review_sees_routes_but_not_views(self):
        result = api.review_start("optical", focus="is kep worth more?", workspace=self.ws)
        text = (self.ws / result["path"]).read_text(encoding="utf-8")
        self.assertIn("ROUTE-INTENT", text)
        self.assertIn("is kep worth more?", text)
        for secret in ("SECRET-VIEW", "SECRET-STRATEGY", "SECRET-REASON"):
            self.assertNotIn(secret, text)

    def test_mission_stage_one_points_at_no_commit_messages(self):
        text = (self.ws / api.review_start("mission", workspace=self.ws)["path"]).read_text(encoding="utf-8")
        self.assertNotIn("node log", text)
        self.refused("ARGUMENTS_INVALID", api.review_start, "mission", focus="   ", workspace=self.ws)
        self.assertFalse((self.ws / ".os-optics" / "team" / "reviews" / "R2").exists())

    def test_mission_focus_waits_for_the_second_stage(self):
        result = api.review_start("mission", focus="LEAD-FOCUS", workspace=self.ws)
        text = (self.ws / result["path"]).read_text(encoding="utf-8")
        self.assertNotIn("LEAD-FOCUS", text)
        self.assertIn("focus", result["withheld"])
        api.review_submit(result["id"], self.write("i.md", "first\n"), stage="initial", workspace=self.ws)
        history = api.review_history(result["id"], workspace=self.ws)
        self.assertIn("LEAD-FOCUS", (self.ws / history["path"]).read_text(encoding="utf-8"))

    def test_cli_review_flow(self):
        code, out, err = self.cli("review", "start", "mission")
        self.assertEqual(code, 0, err)
        code, _, err = self.cli("review", "history", out["id"])
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(err)["error"]["code"], "INITIAL_JUDGEMENT_MISSING")


LEAD = {"root": "lead-1", "preset": "os-optics-lead", "context": "root"}


def staff(name: str, context: str = "fresh") -> dict:
    return {"root": "lead-1", "parent": "lead-1", "preset": "os-optics-staff", "name": name, "context": context}


class ReviewCase(TeamCase):
    """A team record started by the root lead ``lead-1``, and a review run by attested agents."""

    def setUp(self):
        super().setUp()
        with self.as_agent("lead-1", **LEAD):
            self.init()

    def review(self, rid: str) -> dict:
        reviews = api.status(workspace=self.ws)["observations"]["reviews"]
        return next(r for r in reviews if r["id"] == rid)

    def run_review(self, kind: str, *, starter=("lead-1", LEAD), initial=("st-1", staff("st-1")), reader=None,
                   final=None) -> str:
        with self.as_agent(starter[0], **starter[1]):
            rid = api.review_start(kind, workspace=self.ws)["id"]
        with self.as_agent(initial[0], **initial[1]):
            api.review_submit(rid, self.write(f"{rid}-initial.md", f"first of {rid}"), stage="initial", workspace=self.ws)
        reader, final = reader or initial, final or initial
        with self.as_agent(reader[0], **reader[1]):
            api.review_history(rid, workspace=self.ws)
        with self.as_agent(final[0], **final[1]):
            api.review_submit(rid, self.write(f"{rid}-final.md", f"second of {rid}"), stage="final", workspace=self.ws)
        return rid


class SharedFolderTests(ReviewCase):
    """Reviewers that work in one folder, or in another folder than the workspace."""

    def test_one_judgement_never_counts_for_two_reviews(self):
        """Both reviewers wrote initial.md in one folder, and the second submit recorded the first one's text."""
        with self.as_agent("lead-1", **LEAD):
            optical, mission = (api.review_start(kind, workspace=self.ws)["id"] for kind in ("optical", "mission"))
        with self.as_agent("st-1", **staff("st-1")):
            shared = self.write("initial.md", "the optical judgement")
            first = api.review_submit(optical, shared, stage="initial", workspace=self.ws)
        with self.as_agent("st-2", **staff("st-2")):
            error = self.refused("REVIEW_JUDGEMENT_DUPLICATE", api.review_submit, mission, shared, stage="initial",
                                 workspace=self.ws)
            self.assertEqual((error.details["review"], error.details["review_stage"]), (optical, "initial"))
            self.assertIn(f"{mission}-initial.md", str(error))
            self.assertEqual(self.review(mission)["stage"], "pending")
            self.refused("REVIEW_STAGE_SUBMITTED", api.review_submit, optical, shared, stage="initial",
                         workspace=self.ws)  # another writer's same text is no retry
            api.review_submit(mission, self.write(f"{mission}-initial.md", "the mission judgement"), stage="initial",
                              workspace=self.ws)
        with self.as_agent("st-1", **staff("st-1")):
            again = api.review_submit(optical, shared, stage="initial", workspace=self.ws)
            self.assertEqual(again, {**first, "repeated": True})
            # the final judgement may confirm the first one word for word
            api.review_history(optical, workspace=self.ws)
            api.review_submit(optical, shared, stage="final", workspace=self.ws)

    def test_the_prompt_opens_the_brief_from_any_folder(self):
        elsewhere = self.ws / "elsewhere"
        elsewhere.mkdir()
        with self.as_agent("lead-1", **LEAD):
            prompts = [api.brief("secretary", workspace=self.ws)]
            prompts += [api.review_start("optical", workspace=self.ws) for _ in range(2)]  # opened, then reused
        self.assertTrue(prompts[2]["reused"])
        with self.as_agent("st-1", **staff("st-1")):
            api.review_submit("R1", self.write("R1-initial.md", "first"), stage="initial", workspace=self.ws)
            prompts.append(api.review_history("R1", workspace=self.ws))
        for result in prompts:
            named = result["prompt"].removeprefix("Read ").split(".md", 1)[0] + ".md"
            self.assertFalse(Path(result["path"]).is_absolute(), "the machine-readable path stays as it was")
            self.assertEqual((elsewhere / named).read_bytes(), (self.ws / result["path"]).read_bytes())


class ReviewIdentityTests(ReviewCase):
    """Who did a task or a review is the host's attestation on every journal event; status reports, without
    thresholds, whether each review was independent (os-optics-agent#12 principles 1, 13 and 15)."""

    def test_every_event_carries_the_attested_actor_and_only_then(self):
        with self.as_agent("cmd-1", root="lead-1", parent="lead-1", preset="os-optics-commander", name="kep",
                           context="fresh"):
            api.route_open("kep", intent="two positive groups", workspace=self.ws)
        with self.as_agent(None):
            api.ledger_add("assumption", "BK7 only", workspace=self.ws)
        events = TeamStore(self.ws).events()
        self.assertEqual(events[0]["actor"], {"session": "lead-1", **LEAD})
        self.assertEqual(events[1]["actor"], {"session": "cmd-1", "root": "lead-1", "parent": "lead-1",
                                              "preset": "os-optics-commander", "name": "kep", "context": "fresh"})
        self.assertNotIn("actor", events[2])
        # an empty session id attests nothing
        with self.as_agent("  ", preset="os-optics-staff"):
            api.ledger_add("assumption", "N-SF11 allowed", workspace=self.ws)
        self.assertNotIn("actor", TeamStore(self.ws).events()[-1])

    def test_a_fresh_staff_review_is_independent(self):
        rid = self.run_review("optical")
        facts = self.review(rid)
        self.assertEqual(facts["independent"], True, facts)
        self.assertEqual(facts["problems"], [])
        self.assertEqual(facts["sequence"], "start>initial>history>final")
        self.assertEqual(facts["started_by"]["session"], "lead-1")
        self.assertEqual(facts["reviewer"], {"session": "st-1", "root": "lead-1", "preset": "os-optics-staff",
                                             "context": "fresh", "name": "st-1"})
        self.assertEqual(facts["stage"], "final")
        self.assertEqual(facts["commits_since_start"], 0)
        # the lead's own look at the stage-two records is not part of the review
        with self.as_agent("lead-1", **LEAD):
            api.review_history(rid, workspace=self.ws)
        self.assertEqual(self.review(rid)["independent"], True)
        # last_review keeps its shape
        self.assertEqual(api.status(workspace=self.ws)["observations"]["last_review"]["optical"],
                         {"id": rid, "stage": "final"})

    def test_self_review_is_accepted_but_never_independent(self):
        rid = self.run_review("mission", initial=("lead-1", LEAD))
        facts = self.review(rid)
        self.assertIs(facts["independent"], False)
        self.assertIn("self-review", facts["problems"])

    def test_a_forked_reviewer_inherits_the_leads_context(self):
        rid = self.run_review("optical", initial=("fk-1", staff("fk-1", context="fork")))
        facts = self.review(rid)
        self.assertIs(facts["independent"], False)
        self.assertEqual(facts["problems"], ["inherited-context"])

    def test_a_changed_reviewer_is_reported(self):
        rid = self.run_review("optical", reader=("st-2", staff("st-2")), final=("st-2", staff("st-2")))
        facts = self.review(rid)
        self.assertIs(facts["independent"], False)
        self.assertEqual(facts["problems"], ["reviewer-changed"])

    def test_the_final_judgement_waits_for_the_reviewers_own_history_read(self):
        with self.as_agent("lead-1", **LEAD):
            rid = api.review_start("mission", workspace=self.ws)["id"]
        with self.as_agent("st-1", **staff("st-1")):
            api.review_submit(rid, self.write("i.md", "first"), stage="initial", workspace=self.ws)
            self.refused("HISTORY_NOT_READ", api.review_submit, rid, self.write("f.md", "final"), stage="final",
                         workspace=self.ws)
        with self.as_agent("lead-1", **LEAD):  # the lead reading the records is not the reviewer reading them
            api.review_history(rid, workspace=self.ws)
        with self.as_agent("st-1", **staff("st-1")):
            self.refused("HISTORY_NOT_READ", api.review_submit, rid, self.ws / "f.md", stage="final",
                         workspace=self.ws)
            api.review_history(rid, workspace=self.ws)
            api.review_history(rid, workspace=self.ws)  # a re-read journals nothing new
            api.review_submit(rid, self.ws / "f.md", stage="final", workspace=self.ws)
        reads = [e for e in TeamStore(self.ws).events() if e["type"] == "review-history"]
        self.assertEqual([e["actor"]["session"] for e in reads], ["lead-1", "st-1"])
        self.assertEqual(self.review(rid)["independent"], True)

    def test_an_unattested_review_is_neither_independent_nor_dependent(self):
        with self.as_agent(None):
            rid = self.run_review("optical", starter=(None, {}), initial=(None, {}))
        facts = self.review(rid)
        self.assertIsNone(facts["independent"])
        self.assertEqual(facts["problems"], ["unattested"])
        self.assertIsNone(facts["reviewer"])

    def test_a_review_started_by_an_older_kit_keeps_its_rules(self):
        store = TeamStore(self.ws)
        folder = store.root / "reviews" / "R1"
        folder.mkdir(parents=True)
        (folder / "brief-initial.md").write_text("brief\n", encoding="utf-8")
        with store.locked():
            store.append({"type": "review", "action": "start", "id": "R1", "kind": "optical",
                          "dir": store.rel(folder), "tree_seq": 0})
        with self.as_agent("st-1", **staff("st-1")):
            api.review_submit("R1", self.write("i.md", "first"), stage="initial", workspace=self.ws)
            api.review_submit("R1", self.write("f.md", "final"), stage="final", workspace=self.ws)
        facts = self.review("R1")
        self.assertIn("history-not-read", facts["problems"])
        self.assertIs(facts["independent"], False)

    def test_a_retried_review_start_reuses_the_pending_review(self):
        first = api.review_start("optical", focus="is kep worth more?", workspace=self.ws)
        lines = len(TeamStore(self.ws).events())
        again = api.review_start("optical", focus="is kep worth more?", workspace=self.ws)
        self.assertEqual((again["id"], again["path"], again["prompt"], again["reused"]),
                         (first["id"], first["path"], first["prompt"], True))
        self.assertFalse(first["reused"])
        self.assertEqual(len(TeamStore(self.ws).events()), lines, "a reused review appends nothing")
        # another question, another kind, or a review already under way: a new review
        self.assertNotEqual(api.review_start("optical", workspace=self.ws)["id"], first["id"])
        self.assertNotEqual(api.review_start("mission", focus="is kep worth more?", workspace=self.ws)["id"],
                            first["id"])
        api.review_submit(first["id"], self.write("i.md", "first"), stage="initial", workspace=self.ws)
        self.assertNotEqual(api.review_start("optical", focus="is kep worth more?", workspace=self.ws)["id"],
                            first["id"])

    def test_the_new_event_type_is_skipped_by_older_readers(self):
        """An older kit checks only the event types it knows (ledger, route, task, review) and skips the rest, so a
        journal with review-history events stays readable there; a new action of a known type would not be."""
        self.run_review("optical")
        events = TeamStore(self.ws).events()
        added = {e["type"] for e in events} - {"ledger", "route", "task", "review"}
        self.assertEqual(added, {"review-history"})
        review_actions = {e["action"] for e in events if e["type"] == "review"}
        self.assertEqual(review_actions, {"start", "submit"})

    def test_cli_review_flow_reports_reuse_and_history_refusal(self):
        code, out, err = self.cli("review", "start", "optical")
        self.assertEqual(code, 0, err)
        self.assertIs(out["reused"], False)
        code, again, err = self.cli("review", "start", "optical")
        self.assertEqual((code, again["id"], again["reused"]), (0, out["id"], True), err)
        code, _, err = self.cli("review", "submit", out["id"], "--stage", "initial", str(self.write("i.md", "x")))
        self.assertEqual(code, 0, err)
        code, _, err = self.cli("review", "submit", out["id"], "--stage", "final", str(self.write("f.md", "y")))
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(err)["error"]["code"], "HISTORY_NOT_READ")
        code, status, err = self.cli("status")
        self.assertEqual(code, 0, err)
        self.assertEqual(status["observations"]["reviews"][0]["sequence"], "start>initial")


class ReviewProvenanceTests(ReviewCase):
    """Independence needs evidence of who reviewed and for which mandate (os-optics-agent#12 principles 13 and 15):
    a fresh os-optics-staff agent the host started in the opener's conversation, whose journal holds nothing but its
    review, for a mandate nobody changed since. Each counterexample from the owner's reproduction is here."""

    def both(self, **kwargs) -> tuple[dict, dict]:
        optical = self.run_review("optical", **kwargs)
        mission = self.run_review("mission", **kwargs)
        return self.review(optical), self.review(mission)

    def test_two_fresh_staff_reviews_are_independent_for_the_current_mandate(self):
        optical = self.review(self.run_review("optical", initial=("st-1", staff("st-1"))))
        mission = self.review(self.run_review("mission", initial=("st-2", staff("st-2"))))
        for facts in (optical, mission):
            self.assertIs(facts["independent"], True, facts)
            self.assertEqual(facts["problems"], [])
            self.assertEqual((facts["mandate_changes_since_start"], facts["mandate_changes"]), (0, []))

    def test_the_lead_reviewing_itself_is_never_independent(self):
        optical, mission = self.both(initial=("lead-1", LEAD))
        for facts in (optical, mission):
            self.assertIs(facts["independent"], False)
            self.assertIn("self-review", facts["problems"])
            self.assertIn("not-staff-reviewer", facts["problems"])

    def test_another_conversation_is_not_an_independent_reviewer(self):
        """Counterexample 1: another root lead (lead-2) wrote both reviews of lead-1's design. Standalone it cannot
        submit to lead-1's review at all (#193: REQUIREMENT_FOREIGN); two conversations bound to one design share its
        record, and there it is never an independent reviewer."""
        with self.as_agent("lead-1", **LEAD):
            rid = api.review_start("optical", workspace=self.ws)["id"]
        with self.as_agent("lead-2", **{**LEAD, "root": "lead-2"}):
            self.refused("REQUIREMENT_FOREIGN", api.review_submit, rid, self.write("x.md", "first"), stage="initial",
                         workspace=self.ws)
        bound = {"design": "d-cccccccccccc"}
        lead_1 = ("lead-1", {**LEAD, **bound})
        with self.as_agent(lead_1[0], **lead_1[1]):
            self.init()
            optical, mission = self.both(starter=lead_1, initial=("lead-2", {**LEAD, "root": "lead-2", **bound}))
            for facts in (optical, mission):
                self.assertIs(facts["independent"], False, facts)
                for problem in ("not-staff-reviewer", "other-conversation", "context-not-fresh"):
                    self.assertIn(problem, facts["problems"])
            self.assertIn("reviewer-not-fresh", mission["problems"])
            # a staff agent of another conversation is not either, even when fresh there
            facts = self.review(self.run_review("optical", starter=lead_1,
                                                initial=("st-x", {**staff("st-x"), "root": "lead-2", **bound})))
            self.assertEqual((facts["independent"], facts["problems"]), (False, ["other-conversation"]))

    def test_a_commander_is_not_an_independent_reviewer(self):
        """Counterexample 2: an executor (a tactical commander) wrote both reviews."""
        optical, mission = self.both(initial=("cmd", {**staff("cmd"), "preset": "os-optics-commander"}))
        self.assertEqual((optical["independent"], optical["problems"]), (False, ["not-staff-reviewer"]))
        self.assertEqual((mission["independent"], mission["problems"]),
                         (False, ["not-staff-reviewer", "reviewer-not-fresh"]))

    def test_a_reviewer_reused_for_the_second_review_is_not_fresh(self):
        """Counterexample 3: st-1 finished the optical review (it read the history) and then wrote the mission one."""
        optical, mission = self.both(initial=("st-1", staff("st-1")))
        self.assertIs(optical["independent"], True, "its own review stays independent")
        self.assertEqual((mission["independent"], mission["problems"]), (False, ["reviewer-not-fresh"]))

    def test_a_reviewer_with_earlier_journal_work_is_not_fresh(self):
        # a staff agent that worked for the team before (a fact, a task step) is not a blank start
        with self.as_agent("st-3", **staff("st-3")):
            api.ledger_add("fact", "the kep route reached 0.04 waves", evidence=["node abc"], workspace=self.ws)
        facts = self.review(self.run_review("optical", initial=("st-3", staff("st-3"))))
        self.assertEqual((facts["independent"], facts["problems"]), (False, ["reviewer-not-fresh"]))
        # nor is one that read another review's stage-two records before its own first judgement
        with self.as_agent("lead-1", **LEAD):
            first = api.review_start("optical", workspace=self.ws)["id"]
            second = api.review_start("mission", workspace=self.ws)["id"]
        with self.as_agent("st-4", **staff("st-4")):
            api.review_submit(first, self.write("a.md", "first"), stage="initial", workspace=self.ws)
        with self.as_agent("st-5", **staff("st-5")):
            api.review_history(first, workspace=self.ws)
            api.review_submit(second, self.write("b.md", "another first"), stage="initial", workspace=self.ws)
        self.assertIn("reviewer-not-fresh", self.review(second)["problems"])
        # st-5's read of the first review is not part of it: st-4 is still its only, fresh writer
        self.assertEqual((self.review(first)["independent"], self.review(first)["problems"]), (True, []))

    def test_a_new_requirement_makes_earlier_reviews_stale(self):
        """Counterexample 4: after two valid reviews, another lead records a user change. The reviews keep their
        independence (who reviewed) but no longer cover the current mandate."""
        rids = [self.run_review("optical", initial=("st-1", staff("st-1"))),
                self.run_review("mission", initial=("st-2", staff("st-2")))]
        with self.as_agent("lead-2", **{**LEAD, "root": "lead-2"}):
            change = api.ledger_add("user-change", "Replace the 4x goal with 12x and use a different wavelength.",
                                    source="synthetic spec update", workspace=self.ws)["id"]
        for rid in rids:
            facts = self.review(rid)
            self.assertIs(facts["independent"], True)
            self.assertEqual((facts["mandate_changes_since_start"], facts["mandate_changes"]), (1, [change]))
            self.assertEqual(facts["commits_since_start"], 0)
        compact = api.status(workspace=self.ws)["observations"]
        self.assertEqual(compact["mandate_changes_since_review"], {"optical": 1, "mission": 1})
        self.assertEqual(compact["commits_since_review"], {"optical": 0, "mission": 0}, "commits stay commits")
        with self.as_agent("lead-1", **LEAD):
            api.review_start("mission", workspace=self.ws)
        self.assertEqual(api.status(workspace=self.ws)["observations"]["mandate_changes_since_review"],
                         {"optical": 1, "mission": 0}, "counted since the last review of each kind")

    def test_what_counts_as_a_mandate_change(self):
        with self.as_agent("lead-1", **LEAD):
            criterion = api.ledger_add("criterion", "RMS WFE at 633 nm", workspace=self.ws)["id"]
        rid = self.run_review("optical")
        with self.as_agent("lead-1", **LEAD):
            # the team's working records do not change what the design must achieve
            api.ledger_add("assumption", "N-BK7 only", workspace=self.ws)
            api.ledger_add("view", "kep is easier to build", workspace=self.ws)
            api.route_open("kep", intent="two positive groups", workspace=self.ws)
            self.assertEqual(self.review(rid)["mandate_changes"], [])
            # a constraint, a criterion, or any entry that replaces one does
            dropped = api.ledger_add("assumption", "WFE no longer graded", supersedes=criterion,
                                     workspace=self.ws)["id"]
            constraint = api.ledger_add("constraint", "max length 80 mm", source="supplier", workspace=self.ws)["id"]
        self.assertEqual(self.review(rid)["mandate_changes"], [dropped, constraint])

    def test_the_host_run_review_contract_counts_as_independent(self):
        """Lane B's shape: for an autonomous lead that ignored the team checkpoint, the OS Optics host runs `team init
        --text` (no record yet) and `team review start optical` with the lead's attested identity, then starts a fresh
        os-optics-staff child of the lead with the kit's verbatim prompt; the child does all three steps."""
        ws = self.ws / "host-run"
        ws.mkdir()
        lead = ("lead-9", {"root": "lead-9", "preset": "os-optics-lead", "context": "root"})
        child = ("st-9", {"root": "lead-9", "parent": "lead-9", "preset": "os-optics-staff", "name": "reviewer",
                          "context": "fresh"})

        def run(*argv):
            code, out, err = invoke(team_tool.main, [*argv, "--workspace", str(ws)])
            self.assertEqual(code, 0, err)
            return out

        with self.as_agent(lead[0], **lead[1]):
            run("init", "--text", "Design a 4x beam expander for 633 nm.")
            run("route", "open", "kep", "--intent", "two positive groups")  # the lead's own work before it
            started = run("review", "start", "optical")
        self.assertTrue(started["prompt"].startswith("Read "))
        with self.as_agent(child[0], **child[1]):
            run("review", "submit", started["id"], "--stage", "initial", str(self.write("h-i.md", "first")))
            run("review", "history", started["id"])
            run("review", "submit", started["id"], "--stage", "final", str(self.write("h-f.md", "second")))
        with self.as_agent(lead[0], **lead[1]):  # the lead goes on and reads the outcome of the review
            run("review", "history", started["id"])
            facts = run("status")["observations"]["reviews"][0]
        self.assertEqual((facts["independent"], facts["problems"], facts["sequence"]),
                         (True, [], "start>initial>history>final"))
        self.assertEqual(facts["started_by"]["session"], "lead-9")
        self.assertEqual(facts["mandate_changes_since_start"], 0)

    def test_a_commander_may_open_a_review_for_a_fresh_staff_reviewer(self):
        rid = self.run_review("optical", starter=("cmd-1", {"root": "lead-1", "parent": "lead-1",
                                                           "preset": "os-optics-commander", "context": "fresh"}),
                              initial=("st-6", {**staff("st-6"), "parent": "cmd-1"}))
        self.assertEqual((self.review(rid)["independent"], self.review(rid)["problems"]), (True, []))

    def test_a_continuing_lead_keeps_the_reviews_of_the_same_design(self):
        """A rewound or resumed lead (its own conversation id) that continues the same design (bound to it: standalone
        another conversation id gets REQUIREMENT_FOREIGN), with no design commit and no mandate change, keeps the
        reviews: its own work and reads do not touch who reviewed."""
        bound = {"design": "d-cccccccccccc"}
        lead_1 = ("lead-1", {**LEAD, **bound})
        with self.as_agent(lead_1[0], **lead_1[1]):
            self.init()
            rids = [self.run_review("optical", starter=lead_1, initial=("st-1", {**staff("st-1"), **bound})),
                    self.run_review("mission", starter=lead_1, initial=("st-2", {**staff("st-2"), **bound}))]
        with self.as_agent("lead-1r", **{**LEAD, "root": "lead-1r", **bound}):
            api.ledger_add("assumption", "N-BK7 only", workspace=self.ws)
            api.route_open("kep", intent="two positive groups", workspace=self.ws)
            for rid in rids:
                api.review_history(rid, workspace=self.ws)
            for rid in rids:
                facts = self.review(rid)
                self.assertEqual((facts["independent"], facts["problems"], facts["mandate_changes_since_start"]),
                                 (True, [], 0))

    def test_an_older_journal_without_the_needed_facts_never_claims_independence(self):
        """Events from a host that attested only the session (or an older Kit's journal) lack the preset, context and
        conversation: the review is not independent-true, and stays readable."""
        with self.as_agent("lead-1"):
            rid = api.review_start("optical", workspace=self.ws)["id"]
        with self.as_agent("st-1"):
            api.review_submit(rid, self.write("i.md", "first"), stage="initial", workspace=self.ws)
            api.review_history(rid, workspace=self.ws)
            api.review_submit(rid, self.write("f.md", "second"), stage="final", workspace=self.ws)
        facts = self.review(rid)
        self.assertEqual((facts["independent"], facts["problems"]), (None, ["attestation-incomplete"]))
        # a journal line written by hand with an actor of unknown shape is unattested, not independent
        store = TeamStore(self.ws)
        with store.locked():
            store.append({"type": "review", "action": "start", "id": "R2", "kind": "mission",
                          "dir": ".os-optics/team/reviews/R2", "tree_seq": 0, "sequence": 2,
                          "actor": {"session": 7}})
        self.assertIsNone(self.review("R2")["independent"])

    def test_status_names_the_conversation_that_opened_a_review(self):
        """A delivery record decides which conversation a review belongs to: status reports the attested root of the
        opener and the reviewer, and invents none for an actor attested without it."""
        facts = self.review(self.run_review("optical", initial=("st-1", staff("st-1"))))
        self.assertEqual(facts["started_by"], {"session": "lead-1", **LEAD})
        self.assertEqual(facts["reviewer"], {"session": "st-1", "root": "lead-1", "preset": "os-optics-staff",
                                             "context": "fresh", "name": "st-1"})
        with self.as_agent("lead-1"):
            rid = api.review_start("mission", workspace=self.ws)["id"]
        self.assertEqual(self.review(rid)["started_by"], {"session": "lead-1"})

    def test_a_retry_reuses_only_its_own_conversations_pending_review(self):
        """A restarted lead or a helper of the same conversation gets the pending review. Another conversation in the
        shared workspace (the host's verbatim focus) gets no review of this requirement at all (#193: it would read
        lead-1's request as its own); two conversations of one bound design each open their own
        (test_team_design)."""
        focus = "Conversation lead-2 asks for an independent assessment of a new 12x system at a different wavelength."
        with self.as_agent("lead-1", **LEAD):
            first = api.review_start("optical", focus=focus, workspace=self.ws)
        with self.as_agent("cmd-1", root="lead-1", parent="lead-1", preset="os-optics-commander", context="fresh"):
            self.assertEqual(api.review_start("optical", focus=focus, workspace=self.ws)["id"], first["id"])
        with self.as_agent("lead-2", **{**LEAD, "root": "lead-2"}):
            self.refused("REQUIREMENT_FOREIGN", api.review_start, "optical", focus=focus, workspace=self.ws)
        with self.as_agent("lead-1", **LEAD):
            self.assertEqual(api.review_start("optical", focus=focus, workspace=self.ws)["id"], first["id"])
        self.assertEqual([r["id"] for r in api.status(workspace=self.ws)["observations"]["reviews"]], [first["id"]])

    def test_a_pending_review_claims_nothing(self):
        with self.as_agent("lead-1", **LEAD):
            rid = api.review_start("optical", workspace=self.ws)["id"]
        facts = self.review(rid)
        self.assertEqual((facts["stage"], facts["independent"], facts["problems"]), ("pending", None, []))


class TreeStatusTests(TeamCase):
    def test_branch_heads_reach_briefs_without_the_engine(self):
        synthetic = tf.Synthetic(self.ws)
        node = synthetic.node("baseline", message="paraxial start")
        tf.write_ref(self.ws, "main", node)
        self.init()
        status = api.status(workspace=self.ws)["observations"]
        self.assertEqual(status["branches_without_route"], ["main"])
        text = (self.ws / api.review_start("mission", workspace=self.ws)["path"]).read_text(encoding="utf-8")
        self.assertIn("`main` at node", text)
        self.assertNotIn("paraxial start", text, "commit messages carry the team's views")
        text = (self.ws / api.review_start("optical", workspace=self.ws)["path"]).read_text(encoding="utf-8")
        self.assertIn("paraxial start", text)

    def test_briefs_call_a_line_of_work_a_solution(self):
        """What a reader of a brief works on is a solution; "branch" stays an option name (``route open --branch``)
        and a record field, and no brief says it."""
        synthetic = tf.Synthetic(self.ws)
        tf.write_ref(self.ws, "main", synthetic.node("baseline", message="paraxial start"))
        self.init()
        api.route_open("kep", intent="two positive groups", branch="kep-a", workspace=self.ws)
        api.task_open("drive", mandate="drive kep to the goal", workspace=self.ws)
        results = {"mission": api.review_start("mission", workspace=self.ws),
                   "optical": api.review_start("optical", workspace=self.ws),
                   "lead": api.brief("lead", workspace=self.ws), "secretary": api.brief("secretary", workspace=self.ws),
                   "commander": api.brief("tactical-commander", task="drive", workspace=self.ws)}
        texts = {name: (self.ws / result["path"]).read_text(encoding="utf-8") for name, result in results.items()}
        self.assertIn("The newest node of each solution, without the team's metrics, rankings or commit messages:\n\n"
                      "- `main` at node", texts["mission"])
        self.assertIn("The newest node of each solution, with its metrics:\n\n- `main` at node", texts["optical"])
        for name in ("lead", "secretary", "commander"):
            self.assertIn("The newest node of each solution:\n\n- `main` at node", texts[name], name)
        for name in ("optical", "lead", "secretary"):
            self.assertIn("`kep` (active, solution `kep-a`): two positive groups", texts[name], name)
        for name, text in texts.items():
            self.assertNotIn("Branch heads", text, name)
            self.assertNotIn("branch `", text, name)

    @requires_engine
    def test_commits_since_review_and_newest_route(self):
        project = tf.write_json(self.ws / "p.json", tf.radius_project())
        self.init()
        self.assertEqual(tf.run_node("commit", str(project), "--branch", "main", "-m", "base",
                                     workspace=self.ws)[0], 0)
        api.review_start("optical", workspace=self.ws)
        api.route_open("wide", intent="wider plane", workspace=self.ws)
        project2 = tf.write_json(self.ws / "q.json", tf.radius_project(radius_mm=13.0))
        self.assertEqual(tf.run_node("commit", str(project2), "--branch", "main", "-m", "wider",
                                     workspace=self.ws)[0], 0)
        observations = api.status(workspace=self.ws)["observations"]
        self.assertEqual(observations["design_commits"], 2)
        self.assertEqual(observations["commits_since_review"]["optical"], 1)
        self.assertEqual(observations["commits_since_newest_route"], 1)


class SkillTests(TeamCase):
    def test_private_skills_keep_provenance_and_never_overwrite(self):
        self.init()
        method = api.ledger_add("method", "Galilean from paraxial, then bend L2", conditions="visible, low power",
                                strength="observed", evidence=["1a2b3c"], counterexamples=["f/2"],
                                workspace=self.ws)
        self.refused("SKILL_NAME_RESERVED", api.skill_new, "optical-design", scope="task", description="x",
                     method="y", workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.skill_new, "Bad_Name", scope="task", description="x", method="y",
                     workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.skill_new, "con", scope="task", description="x", method="y",
                     workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.skill_new, "tip", scope="task", description="Use when: f/2",
                     method="y", workspace=self.ws)
        for device in ("com0", "lpt0", "con"):
            self.refused("ARGUMENTS_INVALID", api.skill_new, device, scope="task", description="Use when slow",
                         method="y", workspace=self.ws)
        for bad in ("yes", "2026-12-13", "a\tb", "x # y", "~"):
            self.refused("ARGUMENTS_INVALID", api.skill_new, "tip", scope="task", description=bad, method="y",
                         workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.skill_show, "../x", workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", api.skill_promote, "../x", to="user", workspace=self.ws)
        made = api.skill_new("galilean-start", scope="task", description="Galilean start",
                             from_entries=[method["id"]], workspace=self.ws)
        text = Path(made["path"]).read_text(encoding="utf-8")
        fields, body = fm.split(text)
        self.assertEqual(fields, {"name": "galilean-start", "description": "Galilean start"})
        for needle in ("visible, low power", "strength observed", "1a2b3c", "f/2", "## Provenance"):
            self.assertIn(needle, body)
        self.refused("SKILL_EXISTS", api.skill_new, "galilean-start", scope="task", description="x", method="y",
                     workspace=self.ws)
        api.skill_promote("galilean-start", to="project", workspace=self.ws)
        promoted = api.skill_promote("galilean-start", to="user", workspace=self.ws)
        self.assertTrue(Path(promoted["path"]).is_relative_to(self.ws / "user-skills"))
        self.refused("SKILL_EXISTS", api.skill_promote, "galilean-start", to="user", workspace=self.ws)
        scopes = [row["scope"] for row in api.skill_list(workspace=self.ws)["skills"]]
        self.assertEqual(scopes, ["task", "project", "user"])
        self.assertTrue((self.ws / ".os-optics" / "skills" / "galilean-start" / "SKILL.md").is_file())
        self.assertEqual(api.skill_show("galilean-start", scope="user", workspace=self.ws)["scope"], "user")

    def test_user_and_project_skills_need_no_team(self):
        made = api.skill_new("quick-tip", scope="project", description="a tip", method="do x first",
                             workspace=self.ws)
        self.assertTrue(Path(made["path"]).is_file())
        self.assertFalse((self.ws / ".os-optics" / "team" / "journal.jsonl").exists())


class RoleAndCommandTests(unittest.TestCase):
    def test_role_cards_are_host_neutral_and_small(self):
        for row in api.role_list()["roles"]:
            with self.subTest(role=row["name"]):
                card = api.role_show(row["name"])["card"]
                self.assertLessEqual(fm.token_estimate(card), 900)
                for term in skills.HOST_TERMS:
                    self.assertNotIn(term, card)

    def test_command_is_registered_and_documented(self):
        self.assertEqual(cli.COMMANDS["team"][0], "team_tool")
        page = Path(skills.__file__).resolve().parents[2] / "skills" / "optical-design" / "tools" / "team.md"
        if page.is_file():  # a checkout; an installed wheel has the page under _data
            self.assertIn("os-optics-kit team", page.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
