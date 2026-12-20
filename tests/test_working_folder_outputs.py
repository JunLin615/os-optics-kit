"""Kit defaults of a process bound to a working folder (round 9, Decision 1: ``DSH_OSO_DESIGN_DIR``).

* The embedded Viewer's workspace (and so its descriptor ``.os-optics/run/viewer.json``) is the bound workspace for an
  input inside it: a Project in ``<ws>/designs/<folder>/main`` never starts a ``.os-optics`` store in that folder.
* ``import-prescription`` writes its default output into the working folder when the source lies outside it (a user
  input elsewhere in the workspace); a source inside the folder, an unbound process and an explicit ``--out`` keep
  their paths.

Synthetic folders; the prescription reader is a stub (no Engine).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.workflow_fixtures import TempDir, invoke, requires_engine

from os_optics_kit import cli, design_scope as ds, import_prescription as tool
from os_optics_kit.viewer import endpoint

A = "d-aaaaaaaaaaaa"


class BoundCase(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(TempDir())
        saved = {name: os.environ.get(name) for name in ds.BINDING_ENVS}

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
        self.folder = self.ws / "designs" / "lens-a-aaaa" / "variants" / "wide"
        self.folder.mkdir(parents=True)

    def bind(self, folder: Path | None = None) -> None:
        os.environ[ds.DESIGN_ENV] = A
        os.environ[ds.WORKSPACE_ENV] = str(self.ws)
        os.environ[ds.VARIANT_ENV] = "wide"
        if folder is not None:
            os.environ[ds.DIR_ENV] = str(folder)


class ViewerWorkspaceTests(BoundCase):
    def test_a_bound_input_in_a_working_folder_takes_the_bound_workspace(self):
        project = self.folder / "p.json"
        project.write_text("{}", encoding="utf-8")
        run = self.folder / "runs" / "r1"
        run.mkdir(parents=True)
        self.assertEqual(endpoint.workspace_of(project), self.folder, "unbound: the folder, as before")
        self.bind(self.folder)
        for path in (project, run, self.ws / "p.json"):
            with self.subTest(path=path):
                self.assertEqual(endpoint.workspace_of(path), self.ws.resolve())
        launch = endpoint.EmbeddedLaunch(endpoint_file=None, parent_origins=("dsh-app://app",))
        launch.resolve(project, None)
        self.assertEqual(launch.endpoint_file, self.ws.resolve() / ".os-optics" / "run" / "viewer.json")
        # an input outside the bound workspace keeps the unbound rule
        outside = self.tmp / "elsewhere" / "q.json"
        outside.parent.mkdir()
        outside.write_text("{}", encoding="utf-8")
        self.assertEqual(endpoint.workspace_of(outside), outside.parent)

    def test_a_malformed_binding_keeps_the_unbound_rule(self):
        project = self.folder / "p.json"
        project.write_text("{}", encoding="utf-8")
        os.environ[ds.DESIGN_ENV] = "Not A Design"
        self.assertEqual(endpoint.workspace_of(project), self.folder)


class StubProject:
    def payload(self):
        return {"schema": "opensci.project", "project_schema_version": "2.0", "components": []}


SOURCE = "RDM\nEND\n"


class ImportDefaultTests(BoundCase):
    def call(self, source: Path, *args: str):
        with patch.object(tool, "_import_project", return_value=StubProject()), \
                patch.object(tool, "_read_project", return_value=StubProject()):
            return invoke(cli.main, ["import-prescription", str(source), *args])

    def test_a_user_input_elsewhere_in_the_workspace_imports_into_the_working_folder(self):
        inputs = self.ws / "inputs"
        inputs.mkdir()
        source = inputs / "singlet.seq"
        source.write_text(SOURCE, encoding="utf-8")
        self.bind(self.folder)
        code, reply, err = self.call(source)
        self.assertEqual((code, err), (0, ""), reply)
        self.assertEqual(Path(reply["project"]), self.folder / "singlet.project.json")
        self.assertTrue((self.folder / "singlet.project.json").is_file())
        self.assertEqual(sorted(p.name for p in inputs.iterdir()), ["singlet.seq"], "the input folder is untouched")

    @requires_engine  # a folder of sources is read through the Engine's importers (ENGINE_NOT_INSTALLED without it)
    def test_a_source_directory_outside_the_folder(self):
        sources = self.ws / "inputs" / "lenses"
        sources.mkdir(parents=True)
        (sources / "alpha.seq").write_text(SOURCE, encoding="utf-8")
        self.bind(self.folder)
        code, reply, err = self.call(sources)
        self.assertEqual((code, err, reply["status"]), (0, "", "IMPORTED"))
        self.assertEqual(Path(reply["index"]), self.folder / "lenses-projects" / tool.INDEX_NAME)
        self.assertFalse((self.ws / "inputs" / "lenses-projects").exists())

    def test_inside_the_folder_unbound_and_explicit_out_keep_their_paths(self):
        inside = self.folder / "imports" / "singlet.seq"
        inside.parent.mkdir()
        inside.write_text(SOURCE, encoding="utf-8")
        self.bind(self.folder)
        code, reply, _err = self.call(inside)
        self.assertEqual((code, Path(reply["project"])), (0, inside.with_suffix(".project.json")))
        other = self.ws / "inputs" / "explicit.seq"
        other.parent.mkdir()
        other.write_text(SOURCE, encoding="utf-8")
        target = self.ws / "inputs" / "chosen.json"
        code, reply, _err = self.call(other, "--out", str(target))
        self.assertEqual((code, Path(reply["project"])), (0, target))
        self.bind(None)  # a host that predates working folders: no DIR, the old default
        os.environ.pop(ds.DIR_ENV, None)
        code, reply, _err = self.call(other)
        self.assertEqual((code, Path(reply["project"])), (0, other.with_suffix(".project.json")))
        for name in ds.BINDING_ENVS:
            os.environ.pop(name, None)
        (other.with_suffix(".project.json")).unlink()
        code, reply, _err = self.call(other)
        self.assertEqual((code, Path(reply["project"])), (0, other.with_suffix(".project.json")))
        self.assertEqual(json.loads(other.with_suffix(".project.json").read_text(encoding="utf-8"))["components"], [])


if __name__ == "__main__":
    unittest.main()
