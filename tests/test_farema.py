"""Experimental FAREMA settings must change behaviour, without changing what counts as evidence."""

import json
import os
from pathlib import Path
from unittest.mock import patch

from os_optics_kit import cli, design_mode, farema
from os_optics_kit.team import api
from os_optics_kit.team.store import TeamStore
from tests.test_team import LEAD, TeamCase, staff
from tests.workflow_fixtures import invoke


# Shared with the Harness tests. A digest is of the sorted *effective* JSON, without whitespace.
DIGESTS = [
    "820938d946a424aae2e20e58d80d12fad85bb5e1cb7117627ac2da2c34ba6fc1",
    "f7d08a297b69b44143a9a8247ef342671f8799e434a7dcb623f424b350bf4cd4",
    "b1c5f87bc5a1af22f7a188333684f95d8286363fd5eb5300f317d9db86087a1a",
    "b2042860f1e72d431981dce0a658b897604ee67913818df50286291059b79c4b"
]


class ExperimentTests(TeamCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ))
        os.environ.pop(farema.ENV, None)
        os.environ.pop(farema.HOST_ENV, None)

    def choose(self, **values):
        os.environ[farema.ENV] = json.dumps(values)
        return farema.resolve().receipt()

    def text(self, result):
        return (self.ws / result["path"]).read_text(encoding="utf-8")

    def test_default_and_four_groups_match_the_host(self):
        self.assertNotIn("farema", design_mode.describe())
        self.assertFalse(farema.describe()["active"])
        default = farema.describe()["farema"]["effective"]
        self.assertEqual(default, {"team_arch": "farema", "mission_review": "staged", "unattended": True,
                                   "task_persistence": True, "method_inheritance": True, "host_guard": True,
                                   "role_isolation": True, "optical_review": True, "secretary_handoff": True})
        for i, name in enumerate(("off", "conventional_ma", "farema", "farema")):
            receipt = self.choose(team_arch=name, mission_review="full_history" if i == 3 else "staged")
            path = Path(__file__).resolve().parents[1] / "docs" / "farema" / f"L{i}.json"
            self.assertEqual(farema.describe(str(path))["farema"], receipt)
            code, report, _ = invoke(cli.main, ["mode", "farema"])
            self.assertEqual((code, report["active"], report["farema"]), (0, True, receipt))
            self.assertEqual(receipt["sha256"], DIGESTS[i])
            self.assertEqual(design_mode.describe()["farema"], receipt)
            self.assertEqual(receipt["effective"]["unattended"], True)
            if i < 2:
                self.assertTrue(receipt["requested"]["host_guard"])
                self.assertFalse(receipt["effective"]["host_guard"])
                self.assertEqual(receipt["effective"]["mission_review"], "off")
                self.assertEqual(api.role_list()["roles"], [])
                self.refused("FAREMA_DISABLED", self.init)
                self.assertFalse((self.ws / ".os-optics").exists())
        self.assertEqual(receipt["effective"], dict(default, mission_review="full_history"))

    def test_host_snapshot_survives_a_filtered_shell_and_rejects_drift(self):
        expected = self.choose(mission_review="full_history")
        os.environ[farema.HOST_ENV] = json.dumps(expected["requested"])
        self.assertEqual(farema.describe()["farema"], expected)
        del os.environ[farema.ENV]
        self.assertEqual(farema.describe()["source"], farema.HOST_ENV)
        self.assertEqual(self.init()["farema"], expected)
        os.environ[farema.ENV] = "{}"
        self.refused("FAREMA_PROFILE_MISMATCH", api.review_start, "mission", workspace=self.ws)
        self.refused("FAREMA_PROFILE_MISMATCH", design_mode.describe)

    def test_preview_is_read_only_and_independent_of_the_launch(self):
        active = self.choose(optical_review=False)
        path = self.write("preview.json", '\ufeff{"mission_review":"full_history"}')
        code, out, _ = invoke(cli.main, ["mode", "farema", "--config", str(path)])
        self.assertEqual((code, out["source"], out["active"]), (0, "preview", False))
        self.assertEqual(out["farema"]["sha256"], DIGESTS[3])
        self.assertEqual(farema.describe()["farema"], active)
        self.assertFalse(design_mode.settings_path().exists())

    def test_malformed_input_must_not_silently_enable_an_arm(self):
        for invalid in ("", "null", "[]", '{"host_guard":0}', '{"host_guard":null}', '{"role_isolation":"false"}',
                        '{"team_arch":"single"}', '{"mission_review":true}', '{"team_arch":{}}', '{"team_arhc":"off"}',
                        '{"host_guard":true,"host_gu\\u0061rd":false}', '{"__proto__":true}', "{"):
            with self.subTest(invalid=invalid):
                os.environ[farema.ENV] = invalid
                code, _, err = invoke(cli.main, ["mode", "set", "user-directed"])
                self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "FAREMA_CONFIG_INVALID"))
                self.refused("FAREMA_CONFIG_INVALID", self.init)
        self.assertFalse(design_mode.settings_path().exists())

    def test_host_guard_is_separate_from_questions_and_review_protocol(self):
        self.choose(host_guard=False)
        self.assertEqual(design_mode.describe()["interaction"], "unattended")
        self.init()
        self.assertIn("criterion", api.review_start("mission", workspace=self.ws)["withheld"])
        self.assertEqual(api.review_start("optical", workspace=self.ws)["kind"], "optical")

    def test_interactive_lead_keeps_the_architecture_and_user_control(self):
        self.choose(unattended=False)
        self.init()
        self.assertEqual(design_mode.describe()["interaction"], "interactive")
        self.assertIn("Interactive lead", self.text(api.brief("lead", workspace=self.ws)))
        self.assertIn("Working unattended", self.text(api.brief("secretary", workspace=self.ws)))
        self.choose(unattended=True)
        os.environ[design_mode.ENV_MODE] = "user-directed"
        self.assertEqual(design_mode.describe()["interaction"], "interactive")

    def test_no_trial_switch_or_reuse_in_place(self):
        receipt = self.choose(mission_review="staged")
        self.init()
        review = api.review_start("mission", workspace=self.ws)
        store = TeamStore(self.ws)
        first = store.events()[0]
        self.assertEqual(first["farema"], receipt)
        before = store.journal.read_bytes()
        self.choose(mission_review="full_history")
        self.refused("FAREMA_PROFILE_MISMATCH", api.review_start, "mission", workspace=self.ws)
        self.refused("FAREMA_PROFILE_MISMATCH", api.review_submit, review["id"], self.write("a.md", "test"),
                     stage="initial", workspace=self.ws)
        del os.environ[farema.ENV]
        self.refused("FAREMA_PROFILE_MISMATCH", api.ledger_add, "view", "wrong arm", workspace=self.ws)
        self.assertEqual(before, store.journal.read_bytes())
        self.choose()
        self.assertTrue(api.review_start("mission", workspace=self.ws)["reused"])

    def test_optical_and_mission_can_be_disabled_separately(self):
        for kind in ("optical", "mission"):
            ws = self.ws / kind
            ws.mkdir()
            self.choose(**{kind + "_review": False if kind == "optical" else "off"})
            api.init(text="request", workspace=ws)
            self.refused("FAREMA_DISABLED", api.review_start, kind, workspace=ws)
            self.refused("FAREMA_DISABLED", api.brief, kind + "-staff", workspace=ws)
            self.refused("FAREMA_DISABLED", api.task_open, "x", role=kind + "-staff", mandate="x", workspace=ws)
            self.assertNotIn(kind + "-staff", [r["name"] for r in api.role_list()["roles"]])
            other = "optical" if kind == "mission" else "mission"
            self.assertEqual(api.review_start(other, workspace=ws)["id"], "R1")
            self.assertIsNone(api.status(workspace=ws)["observations"]["last_review"][kind])

    def test_full_history_discloses_the_record_not_a_second_vote_or_self_attestation(self):
        receipt = self.choose(mission_review="full_history")
        with self.as_agent("lead-1", **LEAD):
            self.init()
            old = api.ledger_add("criterion", "ORIGINAL", layer="proxy", workspace=self.ws)
            api.ledger_add("criterion", "REVISED", layer="proxy", supersedes=old["id"], workspace=self.ws)
            api.route_open("cheap", intent="ROUTE", workspace=self.ws)
            api.route_note("cheap", "RATIONALE", workspace=self.ws)
            r = api.review_start("mission", focus="FOCUS", workspace=self.ws)
            retry = api.review_start("mission", focus="FOCUS", workspace=self.ws)
            for result in (r, retry):
                self.assertEqual(result["withheld"], [])
                self.assertTrue(result["history_at_start"])
                text = self.text(result)
                for marker in ("ORIGINAL", "REVISED", "FOCUS", "RATIONALE", "superseded by"):
                    self.assertIn(marker, text)
                self.assertNotIn("almost blank", text)
                self.assertNotIn("<!--", text)
            self.assertTrue(retry["reused"])
            lead = self.text(api.brief("lead", workspace=self.ws))
            for kind in ("mission", "optical"):
                self.assertIn(f"review start {kind}", lead)
            self.assertNotIn("<!--", lead)
            optical = api.review_start("optical", workspace=self.ws)
            self.assertIn("criterion", optical["withheld"])
            self.assertNotIn("ORIGINAL", self.text(optical))
        with self.as_agent("st-1", **staff("st-1")):
            answer = self.write("answer.md", "judgement")
            self.refused("INITIAL_JUDGEMENT_MISSING", api.review_history, "R1", workspace=self.ws)
            api.review_submit("R1", answer, stage="initial", workspace=self.ws)
            self.refused("HISTORY_NOT_READ", api.review_submit, "R1", answer, stage="final", workspace=self.ws)
            self.assertIn("ORIGINAL", self.text(api.review_history("R1", workspace=self.ws)))
            api.review_submit("R1", answer, stage="final", workspace=self.ws)
        with self.as_agent("lead-1", **LEAD):
            facts = api.status(workspace=self.ws)["observations"]["reviews"][0]
            self.assertTrue(facts["independent"])
            self.assertTrue(facts["history_at_start"])
            audit = api.review_audit("R1", workspace=self.ws)
            self.assertEqual(audit["stages"]["initial"]["farema_sha256"], receipt["sha256"])
            self.assertEqual(audit["farema"], receipt)
            self.assertEqual(audit["input_state"], "briefs-only")

    def test_explicit_view_keeps_its_manifest(self):
        self.choose(mission_review="full_history")
        self.init()
        api.ledger_add("view", "INTERNAL VIEW", workspace=self.ws)
        inputs = self.ws / "input"
        inputs.mkdir()
        (inputs / "raw.txt").write_text("evidence", encoding="utf-8")
        r = api.review_start("mission", inputs=inputs, workspace=self.ws)
        self.assertIn("INTERNAL VIEW", self.text(r))
        self.assertEqual(set(r["visible"]["files"]), {"brief-initial.md", "inputs/raw.txt"})
        api.review_submit("R1", self.write("i.md", "first"), stage="initial", workspace=self.ws)
        self.refused("REVIEW_INPUT_INVALID", api.review_history, "R1", inputs=inputs, workspace=self.ws)
        self.assertIn("visible", api.review_history("R1", workspace=self.ws))

    def test_unisolated_optics_and_staged_mission_are_distinct_axes(self):
        self.choose(role_isolation=False)
        self.init()
        api.ledger_add("view", "RECORD", workspace=self.ws)
        self.assertIn("RECORD", self.text(api.review_start("optical", workspace=self.ws)))
        self.assertNotIn("RECORD", self.text(api.review_start("mission", workspace=self.ws)))

    def test_no_secretary_or_handoff_but_a_successor_can_use_the_mandate(self):
        self.choose(secretary_handoff=False)
        self.init()
        api.task_open("a", mandate="measured", workspace=self.ws)
        self.refused("FAREMA_DISABLED", api.brief, "secretary", workspace=self.ws)
        self.refused("FAREMA_DISABLED", api.task_handoff, "a", self.write("x", "secret"), workspace=self.ws)
        api.task_instance("a", "first", phase="end", workspace=self.ws)
        api.task_instance("a", "second", phase="start", workspace=self.ws)
        text = self.text(api.brief("tactical-commander", task="a", workspace=self.ws))
        self.assertIn("measured", text)
        self.assertNotIn("team task handoff", text)

    def test_nonpersistent_task_keeps_its_evidence_only(self):
        self.choose(task_persistence=False)
        self.init()
        api.task_open("a", mandate="go", workspace=self.ws)
        api.task_instance("a", "one", phase="start", workspace=self.ws)
        api.task_handoff("a", self.write("x", "secret"), workspace=self.ws)
        self.assertNotIn("secret", self.text(api.brief("tactical-commander", task="a", workspace=self.ws)))
        api.task_instance("a", "one", phase="end", workspace=self.ws)
        self.refused("FAREMA_DISABLED", api.task_instance, "a", "two", phase="start", workspace=self.ws)
        self.refused("FAREMA_DISABLED", api.brief, "tactical-commander", task="a", workspace=self.ws)
        api.task_close("a", "done", workspace=self.ws)
        self.assertTrue(any(e.get("action") == "handoff" for e in TeamStore(self.ws).events()))

    def test_method_entry_can_be_archived_without_reuse_or_promotion(self):
        self.choose(method_inheritance=False)
        self.init()
        api.ledger_add("method", "PRIVATE", conditions="one", strength="observed", workspace=self.ws)
        self.assertEqual(api.ledger_list(["method"], all=True, workspace=self.ws)["entries"], [])
        self.assertNotIn("PRIVATE", self.text(api.brief("lead", workspace=self.ws)))
        api.review_start("mission", workspace=self.ws)
        api.review_submit("R1", self.write("f.md", "answer"), stage="initial", workspace=self.ws)
        self.assertNotIn("PRIVATE", self.text(api.review_history("R1", workspace=self.ws)))
        self.refused("FAREMA_DISABLED", api.skill_list, workspace=self.ws)
        self.refused("FAREMA_DISABLED", api.skill_show, "foo", scope="user", workspace=self.ws)
        self.refused("FAREMA_DISABLED", api.skill_promote, "foo", to="user", workspace=self.ws)
        self.assertTrue(any(e.get("text") == "PRIVATE" for e in TeamStore(self.ws).events()))
