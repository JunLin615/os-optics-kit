"""The actual review scope is immutable, even when the source folders and the team keep changing."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

from os_optics_kit import design_scope, node_tool, tree
from os_optics_kit.team import api
from os_optics_kit.team.store import TeamStore

from tests.test_team import LEAD, TeamCase, staff
from tests.workflow_fixtures import invoke


class ReviewInputTests(TeamCase):
    def setUp(self):
        super().setUp()
        self.init()
        self.blind = self.ws / "neutral"
        self.reveal = self.ws / "disclosed"
        (self.blind / "raw").mkdir(parents=True)
        self.reveal.mkdir()
        (self.blind / "raw" / "a.bin").write_bytes(b"\x00\xff\r\n")
        (self.reveal / "key.csv").write_bytes(b"A,design-1\r\n")
        api.ledger_add("criterion", "PRIVATE-THRESHOLD", workspace=self.ws)
        self.first = self.write("my-first.md", "needs more samples")
        self.last = self.write("my-final.md", "more samples were provided")

    def opened(self):
        return api.review_start("mission", inputs=self.blind, workspace=self.ws)

    def test_frozen_views_detect_late_files_and_do_not_rewrite_history(self):
        code, start, error = self.cli("review", "start", "mission", "--inputs", "neutral")
        self.assertEqual(code, 0, error)
        self.assertTrue(self.opened()["reused"])
        self.assertNotIn(str(self.ws), start["prompt"])
        rid = start["id"]
        view = self.ws / start["visible"]["directory"]
        self.assertEqual(set(start["visible"]["files"]), {"brief-initial.md", "inputs/raw/a.bin"})
        self.assertEqual((view / "inputs/raw/a.bin").read_bytes(), b"\x00\xff\r\n")
        self.assertNotIn("PRIVATE-THRESHOLD", (self.ws / start["path"]).read_text(encoding="utf-8"))
        self.refused("INITIAL_JUDGEMENT_MISSING", api.review_history, rid, inputs=self.reveal, workspace=self.ws)
        initial = api.review_submit(rid, self.first, stage="initial", workspace=self.ws)
        self.refused("HISTORY_NOT_READ", api.review_submit, rid, self.last, stage="final", workspace=self.ws)
        code, history, error = self.cli("review", "history", rid, "--inputs", "disclosed")
        self.assertEqual(code, 0, error)
        self.assertEqual(set(history["visible"]["files"]), {"brief-history.md", "inputs/key.csv"})
        history_path = self.ws / history["path"]
        frozen = history_path.read_bytes()
        self.assertIn(b"PRIVATE-THRESHOLD", frozen)
        signed = api.review_submit(rid, self.last, stage="final", workspace=self.ws)
        self.assertNotEqual(initial["scope_sha256"], signed["scope_sha256"])
        self.assertEqual(api.review_audit(rid, workspace=self.ws)["input_state"], "unchanged")
        delivery = self.ws / "delivery"
        delivery.mkdir()
        (delivery / "key.csv").write_bytes(b"A,design-1\r\n")
        (delivery / "final.csv").write_bytes(b"new")
        code, compared, error = self.cli("review", "audit", rid, "--compare", "delivery")
        self.assertEqual(code, 0, error)
        self.assertEqual(compared["outside_scope"], ["final.csv"])
        self.assertEqual(compared["input_state"], "unchanged")
        self.assertEqual(compared["final_scope_sha256"], signed["scope_sha256"])

        api.ledger_add("view", "new information", workspace=self.ws)
        (self.reveal / "final.csv").write_bytes(b"late")
        (self.reveal / "key.csv").write_bytes(b"B,design-2")
        (self.blind / "raw/a.bin").unlink()
        self.refused("REVIEW_INPUTS_FROZEN", api.review_history, rid, inputs=self.reveal, workspace=self.ws)
        self.assertEqual(api.review_history(rid, workspace=self.ws), history)
        self.assertEqual(frozen, history_path.read_bytes())
        self.refused("REVIEW_STAGE_SUBMITTED", api.review_submit, rid, self.last, stage="final", workspace=self.ws)
        code, audit, error = self.cli("review", "audit", rid)
        self.assertEqual(code, 0, error)
        self.assertEqual(audit["input_state"], "changed")
        self.assertEqual(audit["changes"]["initial"]["missing"], ["raw/a.bin"])
        self.assertEqual(audit["changes"]["history"]["added"], ["final.csv"])
        self.assertEqual(audit["changes"]["history"]["changed"], ["key.csv"])
        self.assertEqual(audit["final_scope_sha256"], signed["scope_sha256"])
        self.assertNotIn("final.csv", json.dumps(audit["stages"]))
        self.assertEqual(api.status(workspace=self.ws)["observations"]["reviews"][0]["input_state"], "changed")

    def test_missing_or_replaced_brief_and_changed_view_are_refused(self):
        start = self.opened()
        initial_dir = self.ws / start["visible"]["directory"]
        extra = initial_dir / "other-review.md"
        extra.write_text("not an input", encoding="utf-8")
        self.refused("REVIEW_EVIDENCE_INVALID", api.review_submit, "R1", self.first, stage="initial", workspace=self.ws)
        extra.unlink()
        api.review_submit("R1", self.first, stage="initial", workspace=self.ws)
        history = api.review_history("R1", workspace=self.ws)
        path = self.ws / history["path"]
        path.unlink()
        self.refused("REVIEW_EVIDENCE_INVALID", api.review_submit, "R1", self.last, stage="final", workspace=self.ws)
        self.refused("REVIEW_EVIDENCE_INVALID", api.review_history, "R1", workspace=self.ws)
        self.assertEqual(api.review_audit("R1", workspace=self.ws)["damaged"], ["history-inputs"])
        path.write_text("substitute", encoding="utf-8")
        self.refused("REVIEW_EVIDENCE_INVALID", api.review_submit, "R1", self.last, stage="final", workspace=self.ws)

    def test_broker_is_limited_to_this_review_and_its_own_inbox(self):
        with self.as_agent("lead-1", **LEAD):
            start = self.opened()
            api.review_start("optical", inputs=self.blind, workspace=self.ws)
        broker = {design_scope.REVIEW_DIR_ENV: start["review_dir"]}
        inbox = Path(start["review_dir"]) / "inbox"
        inbox.mkdir()
        for stage in ("initial", "final"):
            (inbox / f"{stage}.md").write_text("review", encoding="utf-8")
        with self.as_agent("st-1", **staff("st-1")), patch.dict(os.environ, broker):
            for fn, ids in [(api.status, ()), (api.ledger_list, ()), (api.brief, ("lead",)),
                            (api.review_audit, ("R1",)), (api.review_history, ("R2",)), (tree.log, ())]:
                self.refused("REVIEW_ACCESS_DENIED", fn, *ids, workspace=self.ws)
            for code, _, error in [self.cli("ledger", "list"), self.cli("review", "audit", "R1"),
                                   invoke(node_tool.main, ["commit", "unreadable.json"])]:
                self.assertEqual(code, 4)
                self.assertEqual(json.loads(error)["error"]["code"], "REVIEW_ACCESS_DENIED")
            self.refused("INITIAL_JUDGEMENT_MISSING", api.review_history, "R1", workspace=self.ws)
            self.refused("REVIEW_ACCESS_DENIED", api.review_submit, "R1", self.first, stage="initial", workspace=self.ws)
            api.review_submit("R1", inbox / "initial.md", stage="initial", workspace=self.ws)
            self.refused("REVIEW_ACCESS_DENIED", api.review_history, "R1", inputs=self.reveal, workspace=self.ws)
        with self.as_agent("lead-1", **LEAD):
            released = api.review_history("R1", inputs=self.reveal, workspace=self.ws)
        with self.as_agent("st-1", **staff("st-1")), patch.dict(os.environ, broker):
            self.refused("HISTORY_NOT_READ", api.review_submit, "R1", inbox / "final.md", stage="final", workspace=self.ws)
            self.assertEqual(released, api.review_history("R1", workspace=self.ws))
            submitted = api.review_submit("R1", inbox / "final.md", stage="final", workspace=self.ws)
        self.assertIs(api.status(workspace=self.ws)["observations"]["reviews"][0]["independent"], True)
        (self.ws / submitted["file"]).write_text("overwritten", encoding="utf-8")
        self.assertEqual(api.review_audit("R1", workspace=self.ws)["damaged"], ["final-judgement"])

    def test_only_explicit_inputs_are_scoped_and_pending_retries_match_their_bytes(self):
        one = self.opened()
        (self.blind / "extra.csv").write_bytes(b"late")
        two = self.opened()
        self.assertNotEqual(one["id"], two["id"])
        api.ledger_add("criterion", "new metric", workspace=self.ws)
        self.assertNotEqual(two["id"], self.opened()["id"])
        for bad in (".", ".os-optics", self.ws.parent, "absent", self.first):
            self.refused("REVIEW_INPUT_INVALID", api.review_start, "mission", inputs=bad, workspace=self.ws)
        plain = api.review_start("mission", workspace=self.ws)["id"]
        self.assertEqual(api.review_audit(plain, workspace=self.ws)["input_state"], "briefs-only")
        store = TeamStore(self.ws)
        with store.locked():
            store.append({"type": "review", "action": "start", "id": "R5", "kind": "optical",
                          "dir": ".os-optics/team/reviews/R5", "sequence": 2})
        self.assertEqual(api.review_audit("R5", workspace=self.ws)["input_state"], "untracked")

    def test_tree_moves_during_capture_count_against_the_review(self):
        state = {"branches": {}, "seq": 1, "commit_seqs": [1], "commit_branches": [(1, "s1")],
                 "head_branch": "s1", "commit_projects": {1: "a" * 64}}
        basis = {"branch": "s1", "node": "1" * 64, "project_hash": "a" * 64}

        def read_basis(_store):
            state.update(seq=2, commit_seqs=[1, 2], commit_branches=[(1, "s1"), (2, "s1")],
                         commit_projects={1: "a" * 64, 2: "b" * 64})
            return basis

        with patch.object(api, "_tree", return_value=state), patch.object(api, "_basis", side_effect=read_basis):
            self.opened()
            review, = api.status(workspace=self.ws)["observations"]["reviews"]
        self.assertEqual(review["project_changes_since_start"], 1)

    def test_a_recorded_path_cannot_redirect_a_reader_outside_the_view(self):
        self.opened()
        store = TeamStore(self.ws)
        events = store.events()
        events[-1]["packet"]["brief"] = "other/brief-initial.md"
        self.refused("TEAM_JOURNAL_CORRUPT", api.fold, events)

    def test_links_cannot_expose_files_outside_the_view(self):
        link = self.blind / "link"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(self.reveal), str(link))
        else:
            link.symlink_to(self.reveal, target_is_directory=True)
        self.refused("REVIEW_INPUT_INVALID", self.opened)
