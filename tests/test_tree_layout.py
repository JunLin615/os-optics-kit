"""ui.layout hints in the design-tree journal (#138, B1 event following): ``node layout`` and ``tree.layout``.

A layout event is journaled under the workspace lock with the next gap-free seq, conforms to the published event
schema, changes no ref and is returned by ``read_events``; an unknown mode or a long reason is refused. Engine-free.
"""

from __future__ import annotations

import json
import os
import unittest

from tests import tree_fixtures as tf

from tests.workflow_fixtures import requires_engine

from os_optics_kit import tree
from os_optics_kit import workflow_common as wc


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self._scratch = tf.Scratch()
        self.tmp = self._scratch.__enter__()
        self.addCleanup(self._scratch.__exit__, None, None, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.addCleanup(os.environ.pop, "SOURCE_DATE_EPOCH", None)

    def test_layout_events_are_journaled_in_seq_order_and_change_no_ref(self):
        first = tree.layout("floating", reason="tolerance study, about 10 minutes", workspace=self.ws)
        second = tree.layout("docked", workspace=self.ws)
        self.assertEqual((first["seq"], second["seq"]), (1, 2))
        self.assertEqual(first["chat_mode"], "floating")
        events = tree.read_events(self.ws)
        self.assertEqual([(e["type"], e["chat_mode"], e["seq"]) for e in events],
                         [("ui.layout", "floating", 1), ("ui.layout", "docked", 2)])
        self.assertEqual(events[0]["reason"], "tolerance study, about 10 minutes")
        self.assertIsNone(events[1]["reason"])
        self.assertEqual(tree.read_events(self.ws, after_seq=1), events[1:])
        self.assertFalse((tf.store_dir(self.ws) / "refs" / "heads").exists() and
                         any((tf.store_dir(self.ws) / "refs" / "heads").iterdir()))
        schema = tree.schema("event")
        for event in events:
            tf.assert_conforms(self, event, schema, f"seq {event['seq']}")

    def test_refusals(self):
        for mode in ("big", "", None):
            with self.subTest(mode=mode), self.assertRaises(wc.WorkflowError) as caught:
                tree.layout(mode, workspace=self.ws)
            self.assertEqual(caught.exception.code, "ARGUMENTS_INVALID")
        for reason in ("x" * 201, "two\nlines"):
            with self.subTest(reason=reason[:8]), self.assertRaises(wc.WorkflowError) as caught:
                tree.layout("minimized", reason=reason, workspace=self.ws)
            self.assertEqual(caught.exception.code, "ARGUMENTS_INVALID")
        self.assertFalse(tf.store_dir(self.ws).exists(), "nothing written")

    def test_cli(self):
        code, out, err = tf.run_node("layout", "minimized", "--reason", "sweep", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual((out["status"], out["chat_mode"], out["seq"]), ("COMPLETED", "minimized", 1))
        code, _out, err = tf.run_node("layout", "sideways", workspace=self.ws)
        self.assertEqual(code, 4, err)
        line = (tf.store_dir(self.ws) / "events.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(line), 1)
        self.assertEqual(json.loads(line[0])["type"], "ui.layout")


if __name__ == "__main__":
    unittest.main()


@requires_engine
class LayoutWithCommitsTests(LayoutTests):
    def test_layout_events_interleave_with_commits_gap_free(self):
        project = tf.write_json(self.tmp / "in" / "p.json", tf.radius_project(12.5))
        wide = tf.wide  # the workspace-wide tree, by name (tree_fixtures module docstring)
        wide.commit(str(project), workspace=self.ws, branch="main", message="baseline")
        wide.layout("floating", reason="study", workspace=self.ws)
        other = tf.write_json(self.tmp / "in" / "q.json", tf.radius_project(13.0))
        wide.commit(str(other), workspace=self.ws, branch="main", message="radius")
        tree.layout("docked", workspace=self.ws)  # found by its nodes, as before requirements
        events = tf.check_consistent(self.ws)
        self.assertEqual([(e["seq"], e["type"]) for e in events],
                         [(1, "commit"), (2, "ui.layout"), (3, "commit"), (4, "ui.layout")])
