"""The Host's seeder of a working folder (round 9, Decision 1): ``python -m os_optics_kit.design_seed --workspace WS
--design ID --node NODE --out-dir DIR`` writes a design-tree node's Project (and its resources) into the folder,
verified like ``node checkout``, never moves a HEAD or a branch and never overwrites other content. Synthetic
workspaces in temporary folders; the commits use the Engine.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from tests import tree_fixtures as tf
from tests.workflow_fixtures import TempDir, invoke, requires_engine, requires_numpy

from os_optics_kit import design_scope as ds, design_seed, tree
from os_optics_kit.team.store import ACTOR_ENV

A, B = "d-aaaaaaaaaaaa", "d-bbbbbbbbbbbb"


class SeedCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        saved = {name: os.environ.get(name) for name in (*ds.BINDING_ENVS, *ACTOR_ENV.values())}

        def restore():
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

        self.addCleanup(restore)
        for name in saved:
            os.environ.pop(name, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()

    def bind(self, design: str | None, variant: str | None = None, folder: Path | None = None) -> None:
        for name in ds.BINDING_ENVS:
            os.environ.pop(name, None)
        if design is not None:
            os.environ[ds.DESIGN_ENV] = design
            os.environ[ds.WORKSPACE_ENV] = str(self.ws)
            if variant:
                os.environ[ds.VARIANT_ENV] = variant
            if folder is not None:
                os.environ[ds.DIR_ENV] = str(folder)

    def tree_state(self, design: str) -> dict:
        """Every ref file and the journal of ``design``'s tree (a seed changes none of them)."""
        root = ds.design_dir(self.ws, design)
        files = [*(root / "refs").rglob("*"), root / "events.jsonl"]
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in files if p.is_file()}

    def seed_main(self, *args: str) -> tuple[int, dict]:
        code, out, _err = invoke(design_seed.main, list(args))
        return code, out

    def args(self, node: str, out_dir: Path, design: str = A) -> list[str]:
        return ["--workspace", str(self.ws), "--design", design, "--node", node, "--out-dir", str(out_dir)]


@requires_engine
class SeedTests(SeedCase):
    def setUp(self):
        super().setUp()
        self.base_project = tf.write_json(self.tmp / "in" / "p.json", tf.radius_project())
        self.wide_project = tf.write_json(self.tmp / "in" / "wide.json", tf.radius_project(radius_mm=13.0))
        self.bind(A)
        self.base = tree.commit(str(self.base_project), message="A base")
        self.bind(A, variant="wide")
        self.wide = tree.commit(str(self.wide_project), message="A wide")
        self.bind(None)

    def test_head_of_a_design_seeds_a_folder(self):
        before = self.tree_state(A)
        folder = self.ws / "designs" / "a" / "variants" / "v1"
        code, out = self.seed_main(*self.args("HEAD", folder))
        self.assertEqual(code, 0, out)
        target = folder / "project.json"
        self.assertEqual(out, {"status": "COMPLETED", "project": target.as_posix(), "files": [target.as_posix()],
                               "node": self.base["node_id"]})
        self.assertEqual(target.read_bytes(), tf.project_facts(self.base_project)["bytes"])
        self.assertEqual(self.tree_state(A), before, "no HEAD, branch or journal change")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["project.json"])

    def test_a_branch_a_node_id_and_a_prefix(self):
        for ref, expected in (("wide", self.wide), (self.base["node_id"], self.base), (self.wide["node_id"][:10],
                                                                                       self.wide)):
            with self.subTest(ref=ref):
                folder = self.tmp / "out" / ref[:12]
                result = design_seed.seed(self.ws, A, ref, folder)
                self.assertEqual(result["node"], expected["node_id"])
                self.assertEqual(Path(result["project"]).read_bytes(),
                                 tf.project_facts(self.wide_project if expected is self.wide
                                                  else self.base_project)["bytes"])

    def test_the_callers_binding_never_chooses_the_store(self):
        """The Host may run the seeder with a binding of another design, a variant and a folder: ``--design`` alone
        names the tree, and the binding is the caller's again afterwards."""
        other = self.tmp / "elsewhere"
        self.bind(B, variant="x", folder=self.ws / "designs" / "b" / "variants" / "x")
        environment = {name: os.environ.get(name) for name in ds.BINDING_ENVS}
        result = design_seed.seed(self.ws, A, "HEAD", other)
        self.assertEqual(result["node"], self.base["node_id"])
        self.assertEqual({name: os.environ.get(name) for name in ds.BINDING_ENVS}, environment)
        self.assertFalse(ds.design_dir(self.ws, B).exists(), "nothing written for the caller's design")

    def test_a_repeat_keeps_the_same_bytes_and_other_content_is_refused(self):
        folder = self.tmp / "copy"
        first = design_seed.seed(self.ws, A, "HEAD", folder)
        again = design_seed.seed(self.ws, A, "HEAD", folder)
        self.assertEqual(first, again)
        edited = b'{"edited": true}\n'
        (folder / "project.json").write_bytes(edited)
        code, out = self.seed_main(*self.args("wide", folder))
        self.assertEqual((code, out["status"], out["error"]["code"]), (1, "FAILED", "OUTPUT_EXISTS"))
        self.assertTrue(out["error"]["message"])
        self.assertEqual((folder / "project.json").read_bytes(), edited, "never overwritten")

    def test_refusals(self):
        folder = self.tmp / "nothing"
        for args, expected in ((self.args("0123456789ab", folder), "REF_NOT_FOUND"),
                               (self.args("HEAD", folder, design=B), "TREE_NOT_FOUND"),
                               (self.args("HEAD", folder, design="Not An Id"), "DESIGN_ID_INVALID"),
                               (["--workspace", "relative", "--design", A, "--node", "HEAD", "--out-dir", str(folder)],
                                "ARGUMENTS_INVALID"),
                               (["--design", A], "ARGUMENTS_INVALID")):
            with self.subTest(expected=expected):
                code, out = self.seed_main(*args)
                self.assertEqual((code, out["status"], out["error"]["code"]), (1, "FAILED", expected), out)
                self.assertEqual(set(out["error"]), {"code", "message"})
        self.assertFalse(folder.exists())

    def test_a_corrupt_object_is_refused(self):
        node = json.loads((ds.design_dir(self.ws, A) / "nodes" / f"{self.base['node_id']}.json")
                          .read_text(encoding="utf-8"))
        project_hash = node["identity"]["project"]["hash"]
        obj = ds.design_dir(self.ws, A) / "objects" / project_hash[:2] / f"{project_hash}.json"
        obj.write_bytes(b'{"tampered": 1}\n')
        code, out = self.seed_main(*self.args(self.base["node_id"], self.tmp / "bad"))
        self.assertEqual((code, out["status"], out["error"]["code"]), (1, "FAILED", "TREE_OBJECT_CORRUPT"), out)
        self.assertFalse((self.tmp / "bad" / "project.json").exists())

    def test_as_a_module_in_its_own_process(self):
        folder = self.ws / "designs" / "a" / "main"
        done = subprocess.run([sys.executable, "-m", "os_optics_kit.design_seed", *self.args("HEAD", folder)],
                              capture_output=True, text=True, timeout=300, env=tf.child_env(), cwd=str(self.tmp),
                              stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = done.stdout.splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["node"], self.base["node_id"])
        self.assertFalse((folder / ".os-optics").exists(), "no store inside a working folder")


@requires_engine
@requires_numpy
class SeedResourceTests(SeedCase):
    def test_resources_are_written_beside_the_project(self):
        project, facts = tf.dmd_project(self.tmp / "dmd")
        self.bind(A)
        committed = tree.commit(str(project), message="dmd")
        self.bind(None)
        folder = self.tmp / "seeded"
        result = design_seed.seed(self.ws, A, "HEAD", folder)
        self.assertEqual(result["node"], committed["node_id"])
        self.assertEqual(result["files"], [(folder / "project.json").as_posix(),
                                           (folder / tf.PATTERN_NAME).as_posix()])
        self.assertEqual((folder / tf.PATTERN_NAME).read_bytes(), facts["pattern"])


if __name__ == "__main__":
    unittest.main()
