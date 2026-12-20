"""The design binding a host passes to Kit commands (``design_scope``, os-optics-kit#193): the environment grammar,
the bound workspace, the design folder and the host's registrations. Pure standard library, synthetic data only."""

from __future__ import annotations

import json
import os
from pathlib import Path
import unittest

from tests.workflow_fixtures import TempDir

from os_optics_kit import design_scope as ds
from os_optics_kit import workflow_common as wc


def env(**values: str) -> dict:
    names = {"design": ds.DESIGN_ENV, "workspace": ds.WORKSPACE_ENV, "variant": ds.VARIANT_ENV,
             "base": ds.BASE_ENV, "source": ds.SOURCE_ENV}
    return {names[key]: value for key, value in values.items()}


class CurrentTests(unittest.TestCase):
    def refused(self, code: str, fn, *args, **kwargs) -> wc.WorkflowError:
        with self.assertRaises(wc.WorkflowError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return caught.exception

    def test_no_design_id_is_no_binding(self):
        self.assertIsNone(ds.current({}))
        self.assertIsNone(ds.current({ds.DESIGN_ENV: "  "}))
        # the other variables mean nothing without a design id (a host clears them all, a stale one is ignored)
        self.assertIsNone(ds.current(env(workspace="/tmp/x", variant="v1")))

    def test_a_full_binding(self):
        folder = Path(os.path.abspath("ws"))
        binding = ds.current(env(design="d-0123456789ab", workspace=str(folder), variant="v-alt",
                                 base="a" * 64, source="d-ffffffffffff@" + "b" * 12))
        self.assertEqual((binding.design, binding.workspace, binding.variant, binding.base),
                         ("d-0123456789ab", folder, "v-alt", "a" * 64))
        self.assertEqual((binding.source_design, binding.source_node), ("d-ffffffffffff", "b" * 12))
        self.assertEqual(binding.as_dict()["source"], {"design": "d-ffffffffffff", "node": "b" * 12})

    def test_a_malformed_binding_is_refused_never_ignored(self):
        for bad in (env(design="D-UPPER"), env(design="../x"), env(design="a/b"), env(design="-x"),
                    env(design="x" * 64), env(design="d-1", variant="Bad"), env(design="d-1", workspace="rel/dir"),
                    env(design="d-1", source="not a source")):
            with self.subTest(bad=bad):
                self.refused("DESIGN_ID_INVALID", ds.current, bad)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.root = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)

    def test_bound_workspace(self):
        ws, other = self.root / "ws", self.root / "other"
        ws.mkdir()
        other.mkdir()
        binding = ds.current(env(design="d-a", workspace=str(ws)))
        self.assertEqual(ds.bound_workspace(binding), ws)
        self.assertEqual(ds.bound_workspace(binding, ws), ws)
        with self.assertRaises(wc.WorkflowError) as caught:
            ds.bound_workspace(binding, other)
        self.assertEqual(caught.exception.code, "DESIGN_WORKSPACE_MISMATCH")
        unplaced = ds.current(env(design="d-a"))
        self.assertEqual(ds.bound_workspace(unplaced), Path.cwd())
        self.assertEqual(ds.bound_workspace(unplaced, other), other)

    def test_design_dir_and_registrations(self):
        ws = self.root / "ws"
        self.assertEqual(ds.design_dir(ws, "d-a"), ws / ".os-optics" / "designs" / "d-a")
        with self.assertRaises(wc.WorkflowError):
            ds.design_dir(ws, "../escape")
        self.assertEqual(ds.list_designs(ws), [])
        for design, created in (("d-b", "2026-12-17T10:00:00Z"), ("d-a", "2026-12-17T11:00:00Z")):
            folder = ds.design_dir(ws, design)
            folder.mkdir(parents=True)
            (folder / ds.DESIGN_FILE).write_text(json.dumps(
                {"schema": ds.DESIGN_SCHEMA, "v": 1, "id": design, "title": design.upper(), "spec": "s",
                 "created_at": created}), encoding="utf-8")
        # a folder without a valid registration is no design
        (ds.design_dir(ws, "d-c")).mkdir()
        (ds.design_dir(ws, "d-d")).mkdir()
        (ds.design_dir(ws, "d-d") / ds.DESIGN_FILE).write_text('{"schema": "os-optics.design", "id": "d-x"}')
        self.assertEqual([d["id"] for d in ds.list_designs(ws)], ["d-b", "d-a"])
        self.assertEqual(ds.read_design(ws, "d-a")["title"], "D-A")
        self.assertIsNone(ds.read_design(ws, "d-c"))
        self.assertIsNone(ds.read_design(ws, "d-d"))


if __name__ == "__main__":
    unittest.main()
