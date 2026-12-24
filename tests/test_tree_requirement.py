"""Requirements outside a host (plan P1.3, P2.6): the registration's ``name`` / ``requirement`` / ``revisions`` with
their fallbacks, ``.os-optics/current.json``, which tree a command uses without a host binding, the requirement a
first commit starts, and ``os-optics-kit requirement list|new|use|set`` (refused inside a host where the host owns
the registration)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import unittest

from tests import tree_fixtures as tf
from tests.workflow_fixtures import TempDir, invoke, requires_engine

from os_optics_kit import design_scope as ds, node_tool, requirement_tool, tree
from os_optics_kit import workflow_common as wc
from os_optics_kit.tree import store as st


def files_of(folder: Path) -> dict[str, str]:
    """``{relative path: sha256}`` of every file under ``folder`` except lock files (a lock is opened, never
    written)."""
    return {path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(folder.rglob("*")) if path.is_file() and path.name not in ("lock", "current.lock")}


def adopt(staging: Path, workspace: Path, design: str) -> None:
    """Move a hand-made store (``tf.Synthetic(staging)``) into the folder of requirement ``design``."""
    target = ds.design_dir(workspace, design)
    target.mkdir(parents=True, exist_ok=True)
    for entry in tf.store_dir(staging).iterdir():
        shutil.move(str(entry), str(target / entry.name))


class RequirementCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        saved = {name: os.environ.get(name) for name in (*ds.BINDING_ENVS, "SOURCE_DATE_EPOCH", "DSH_SESSION_ID",
                                                         "DSH_OSO_ROOT_SESSION_ID")}
        self.addCleanup(lambda: [os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)
                                 for n, v in saved.items()])
        for name in saved:
            os.environ.pop(name, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()

    @contextlib.contextmanager
    def bound(self, design: str, *, variant: str | None = None):
        os.environ[ds.DESIGN_ENV] = design
        os.environ[ds.WORKSPACE_ENV] = str(self.ws)
        if variant is not None:
            os.environ[ds.VARIANT_ENV] = variant
        try:
            yield
        finally:
            for name in ds.BINDING_ENVS:
                os.environ.pop(name, None)

    def refused(self, code: str, fn, *args, **kwargs) -> wc.WorkflowError:
        with self.assertRaises(wc.WorkflowError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return caught.exception

    def project(self, name: str, radius_mm: float = 12.5) -> Path:
        return tf.write_json(self.tmp / "in" / f"{name}.json", tf.radius_project(radius_mm))

    def current(self) -> dict | None:
        path = self.ws / ".os-optics" / "current.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def synthetic_requirement(self, name: str = "Synthetic", labels=("n1", "n2")) -> tuple[str, list[str]]:
        """A registered requirement whose tree holds engine-free nodes on ``main`` (a tree of an earlier kit)."""
        record = ds.create_requirement(self.ws, name=name)
        staging = self.tmp / f"staging-{record['id']}"
        synthetic = tf.Synthetic(staging)
        ids = synthetic.chain(len(labels))
        tf.write_ref(staging, "main", ids[-1])
        adopt(staging, self.ws, record["id"])
        return record["id"], ids


# --------------------------------------------------------------------------------------------- the record (P1.3)

class RecordReaderTests(RequirementCase):
    def test_name_and_statement_fall_back_to_title_and_spec(self):
        old = {"schema": ds.DESIGN_SCHEMA, "v": 1, "id": "d-aaaaaaaaaaaa", "title": "50 mm F1.4 portrait lens",
               "spec": "f = 50 mm, F/1.4, full frame", "created_at": "2026-12-01T00:00:00Z",
               "updated_at": "2026-12-02T00:00:00Z", "created_by": {"root": "r1"}, "source": None}
        view = ds.requirement_view(old)
        self.assertEqual((view["id"], view["name"], view["statement"], view["revisions"]),
                         ("d-aaaaaaaaaaaa", "50 mm F1.4 portrait lens", "f = 50 mm, F/1.4, full frame", []))
        self.assertEqual((view["created_at"], view["updated_at"]), ("2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z"))
        new = {**old, "name": "Portrait lens", "requirement": "A 50 mm F/1.4 lens for full frame.\nMTF50 > 40 lp/mm.",
               "revisions": [{"at": "2026-12-02T00:00:00Z", "requirement": "A 50 mm lens."}, {"at": 3}, "x",
                             {"at": "2026-12-03T00:00:00Z"}]}
        view = ds.requirement_view(new)
        self.assertEqual((view["name"], view["statement"]),
                         ("Portrait lens", "A 50 mm F/1.4 lens for full frame.\nMTF50 > 40 lp/mm."))
        self.assertEqual(view["revisions"], [{"at": "2026-12-02T00:00:00Z", "requirement": "A 50 mm lens."}],
                         "entries of another shape are skipped")
        # empty new fields do not hide the old ones; nothing at all reads as empty strings
        self.assertEqual(ds.requirement_name({**old, "name": "  "}), "50 mm F1.4 portrait lens")
        self.assertEqual(ds.requirement_statement({**old, "requirement": ""}), "f = 50 mm, F/1.4, full frame")
        self.assertEqual(ds.requirement_view({"id": "d-x"})["name"], "")
        self.assertEqual(ds.requirement_view({"id": "d-x", "created_at": "t"})["updated_at"], "t")

    def test_a_kit_registration_reads_for_an_older_reader_too(self):
        os.environ["SOURCE_DATE_EPOCH"] = "1767225600"
        record = ds.create_requirement(self.ws, name="2x beam expander",
                                       statement="780 nm, 3 mm input.\n" + "Shortest length. " * 30)
        self.assertRegex(record["id"], r"^d-[0-9a-f]{12}$")
        stored = ds.read_design(self.ws, record["id"])
        self.assertEqual(stored, record)
        self.assertEqual((stored["schema"], stored["v"], stored["source"]), (ds.DESIGN_SCHEMA, 1, None))
        self.assertEqual(stored["created_by"], {"root": "kit"})
        self.assertNotIn("workdir", stored)
        self.assertEqual((stored["title"], stored["created_at"]), ("2x beam expander", "2026-01-01T00:00:00Z"))
        self.assertEqual(len(stored["spec"]), 300)
        self.assertNotIn("\n", stored["spec"])
        self.assertTrue(stored["requirement"].startswith("780 nm, 3 mm input.\nShortest"))
        self.assertEqual([doc["id"] for doc in ds.list_designs(self.ws)], [record["id"]])
        os.environ["DSH_SESSION_ID"] = "ses_1"
        self.assertEqual(ds.create_requirement(self.ws, name="b")["created_by"], {"root": "ses_1"})

    def test_names_and_statements_are_bounded_not_cut(self):
        error = self.refused("ARGUMENTS_INVALID", ds.create_requirement, self.ws, name="x" * 61)
        self.assertEqual((error.details["chars"], error.details["limit"]), (61, 60))
        self.refused("ARGUMENTS_INVALID", ds.create_requirement, self.ws, name="two\nlines")
        self.refused("ARGUMENTS_INVALID", ds.create_requirement, self.ws, name="  ")
        self.refused("ARGUMENTS_INVALID", ds.create_requirement, self.ws, name="ok", statement="s" * 4001)
        self.assertEqual(ds.list_designs(self.ws), [], "a refused registration leaves nothing behind")
        self.assertEqual(len(ds.create_requirement(self.ws, name="n" * 60, statement="s" * 4000)["requirement"]), 4000)
        self.assertEqual(ds.default_name("A long first line " * 10 + "\nsecond"), ("A long first line " * 10)[:60].strip())
        self.assertEqual(ds.default_name(""), "Requirement")


# --------------------------------------------------------------------------------------------- the commands

class RequirementCommandTests(RequirementCase):
    def run_tool(self, *args) -> tuple[int, dict | None, str]:
        code, out, err = invoke(requirement_tool.main, [*args, "--workspace", str(self.ws)])
        return code, out, err

    def test_new_use_set_list(self):
        code, out, err = self.run_tool("list")
        self.assertEqual(code, 0, err)
        self.assertEqual((out["requirements"], out["current"], out["history"]), ([], None, None))

        os.environ["SOURCE_DATE_EPOCH"] = "1767225600"  # the list is oldest first
        code, first, err = self.run_tool("new", "--name", "Beam expander", "--statement", "780 nm, 2x")
        os.environ["SOURCE_DATE_EPOCH"] = "1767225660"
        self.assertEqual(code, 0, err)
        a = first["requirement"]["id"]
        self.assertEqual((first["requirement"]["name"], first["requirement"]["statement"],
                          first["requirement"]["created"], first["solution"]), ("Beam expander", "780 nm, 2x", True, None))
        self.assertEqual(self.current()["requirement"], a)
        self.assertEqual((self.current()["schema"], self.current()["v"], self.current()["solution"]),
                         ("os-optics-kit.current", 1, None))

        statement = self.tmp / "statement.txt"
        statement.write_text("Collimate a fibre output.\nNA 0.12.\n", encoding="utf-8")
        code, second, err = self.run_tool("new", "--name", "Collimator", "--statement-file", str(statement),
                                          "--solution", "catalog")
        self.assertEqual(code, 0, err)
        b = second["requirement"]["id"]
        self.assertEqual((second["solution"], second["requirement"]["statement"]),
                         ("catalog", "Collimate a fibre output.\nNA 0.12."))
        self.assertEqual((self.current()["requirement"], self.current()["solution"]), (b, "catalog"))
        self.assertTrue((ds.design_dir(self.ws, b) / "solutions" / "catalog.json").is_file())

        code, out, err = self.run_tool("list")
        self.assertEqual(code, 0, err)
        self.assertEqual([(r["id"], r["name"], r["current"], r["solutions"], r["nodes"]) for r in out["requirements"]],
                         [(a, "Beam expander", False, 0, 0), (b, "Collimator", True, 1, 0)])
        self.assertEqual(out["current"], {"requirement": b, "solution": "catalog",
                                          "updated_at": self.current()["updated_at"], "bound": False})

        code, out, err = self.run_tool("use", a)
        self.assertEqual(code, 0, err)
        self.assertEqual((out["requirement"]["id"], out["solution"], self.current()["requirement"]), (a, None, a))
        code, out, err = self.run_tool("use", b)
        self.assertEqual((code, out["solution"]), (0, "catalog"), "its only solution")
        code, _out, err = self.run_tool("use", "d-000000000000")
        self.assertEqual(code, 4)
        error = json.loads(err)["error"]
        self.assertEqual(error["code"], "REQUIREMENT_NOT_FOUND")
        self.assertEqual([r["id"] for r in error["requirements"]], [a, b])
        self.assertIn("requirement use ID", error["message"])
        code, _out, err = self.run_tool("use", a, "--solution", "nope")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "SOLUTION_NOT_FOUND"))
        self.assertEqual(self.current()["requirement"], b, "a refused use changes nothing")

    def test_set_keeps_the_earlier_statement_as_a_dated_revision(self):
        os.environ["SOURCE_DATE_EPOCH"] = "1767225600"
        made = requirement_tool.new("Expander", statement="v1", workspace=self.ws)["requirement"]["id"]
        os.environ["SOURCE_DATE_EPOCH"] = "1767225660"
        done = requirement_tool.set_requirement(name="2x expander", statement="v2", workspace=self.ws)
        self.assertEqual((done["requirement"]["name"], done["requirement"]["statement"], done["changed"],
                          done["revisions"]), ("2x expander", "v2", True, 1))
        record = ds.read_design(self.ws, made)
        self.assertEqual(record["revisions"], [{"at": "2026-01-01T00:01:00Z", "requirement": "v1", "by": "assistant"}])
        self.assertEqual((record["title"], record["spec"], record["updated_at"], record["created_at"]),
                         ("2x expander", "v2", "2026-01-01T00:01:00Z", "2026-01-01T00:00:00Z"))
        # the same values again change nothing; only a changed statement adds a revision
        again = requirement_tool.set_requirement(made, name="2x expander", statement="v2", workspace=self.ws)
        self.assertEqual((again["changed"], again["revisions"]), (False, 1))
        self.assertEqual(requirement_tool.set_requirement(made, name="Expander", workspace=self.ws)["revisions"], 1)
        for index in range(3, 26):
            requirement_tool.set_requirement(made, statement=f"v{index}", workspace=self.ws)
        record = ds.read_design(self.ws, made)
        self.assertEqual(len(record["revisions"]), 20, "the newest 20 earlier statements are kept")
        self.assertEqual([record["revisions"][0]["requirement"], record["revisions"][-1]["requirement"]],
                         ["v5", "v24"])
        self.assertEqual(ds.requirement_statement(record), "v25")
        self.refused("ARGUMENTS_INVALID", requirement_tool.set_requirement, made, workspace=self.ws)
        self.refused("ARGUMENTS_INVALID", requirement_tool.set_requirement, made, statement="a",
                     statement_file=self.tmp / "f", workspace=self.ws)
        self.refused("REQUIREMENT_NOT_FOUND", requirement_tool.set_requirement, "d-000000000000", name="x",
                     workspace=self.ws)

    def test_the_record_says_who_changed_the_statement_and_keeps_the_first_one(self):
        code, out, err = self.run_tool("new", "--name", "Expander", "--statement", "v1", "--by", "user")
        self.assertEqual(code, 0, err)
        made = out["requirement"]["id"]
        self.assertEqual(self.run_tool("set", "--statement", "v2")[0], 0)
        self.assertEqual(self.run_tool("set", "--statement", "v3", "--by", "user")[0], 0)
        view = ds.requirement_view(ds.read_design(self.ws, made))
        self.assertEqual([(r["requirement"], r["by"]) for r in view["revisions"]], [("v1", "assistant"), ("v2", "user")])
        for index in range(4, 40):
            requirement_tool.set_requirement(made, statement=f"v{index}", workspace=self.ws)
        view = ds.requirement_view(ds.read_design(self.ws, made))
        self.assertEqual((len(view["revisions"]), view["revisions"][0]["requirement"]), (20, "v19"))
        self.assertEqual(view["original"], {"requirement": "v1", "by": "user"})
        self.refused("ARGUMENTS_INVALID", requirement_tool.set_requirement, made, statement="x", by="somebody",
                     workspace=self.ws)

    def test_a_statement_that_was_empty_or_cleared_keeps_the_right_author(self):
        made = requirement_tool.new("Expander", workspace=self.ws)["requirement"]["id"]
        self.assertNotIn("original", ds.read_design(self.ws, made), "nothing was stated yet")
        requirement_tool.set_requirement(made, statement="v1", by="user", workspace=self.ws)
        record = ds.read_design(self.ws, made)
        self.assertEqual((record["original"], record["revisions"]), ({"requirement": "v1", "by": "user"}, []))
        requirement_tool.set_requirement(made, statement="", by="user", workspace=self.ws)
        requirement_tool.set_requirement(made, statement="v2", workspace=self.ws)
        record = ds.read_design(self.ws, made)
        self.assertEqual([(r["requirement"], r["by"]) for r in record["revisions"]], [("v1", "user"), ("", "assistant")])
        self.assertEqual(record["original"]["requirement"], "v1")

    def test_an_earlier_record_is_given_no_author_and_no_guessed_original(self):
        made = requirement_tool.new("Expander", statement="now", workspace=self.ws)["requirement"]["id"]
        path = ds.design_dir(self.ws, made) / "design.json"

        def earlier(count: int) -> dict:
            record = json.loads(path.read_text(encoding="utf-8"))
            record.pop("original", None)
            record.update(requirement="now", revisions=[{"at": "2026-12-02T00:00:00Z", "requirement": f"old {i}"}
                                                        for i in range(count)])
            path.write_text(json.dumps(record), encoding="utf-8")
            return record

        self.assertEqual(ds.requirement_original(earlier(0)), {"requirement": "now"})
        self.assertEqual(ds.requirement_original({**earlier(2), "revisions": ["damaged"]}), None)
        self.assertEqual(ds.requirement_original(earlier(2)), {"requirement": "old 0"})
        requirement_tool.set_requirement(made, name="Renamed", workspace=self.ws)
        self.assertNotIn("original", ds.read_design(self.ws, made), "a new name leaves the statements alone")
        requirement_tool.set_requirement(made, statement="next", workspace=self.ws)
        record = ds.read_design(self.ws, made)
        self.assertEqual(record["original"], {"requirement": "old 0"})
        self.assertEqual([r.get("by") for r in record["revisions"]], [None, None, "assistant"])
        # with 20 revisions the first statement may be gone already: none is claimed, then or later
        self.assertIsNone(ds.requirement_original(earlier(20)))
        requirement_tool.set_requirement(made, statement="next", workspace=self.ws)
        self.assertNotIn("original", ds.read_design(self.ws, made))

    def test_a_revision_that_cannot_be_read_is_kept_and_no_later_statement_becomes_the_first(self):
        made = requirement_tool.new("Expander", statement="now", workspace=self.ws)["requirement"]["id"]
        path = ds.design_dir(self.ws, made) / "design.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        del record["original"]
        earlier = ["damaged", {"at": "2026-12-02T00:00:00Z", "requirement": "older", "by": "user", "session": "s-1"}]
        path.write_text(json.dumps({**record, "revisions": earlier}), encoding="utf-8")
        for statement in ("next", "last"):
            requirement_tool.set_requirement(made, statement=statement, workspace=self.ws)
        record = ds.read_design(self.ws, made)
        self.assertEqual(record["revisions"][:2], earlier)
        self.assertEqual([r["requirement"] for r in ds.requirement_revisions(record)], ["older", "now", "next"])
        self.assertNotIn("original", record)
        self.assertIsNone(ds.requirement_original(record))

    def test_set_keeps_what_a_host_wrote(self):
        """A registration the host wrote (``workdir``, its own ``created_by``, no ``name``) keeps every member the
        Kit does not edit."""
        design = "d-aaaaaaaaaaaa"
        host = {"schema": ds.DESIGN_SCHEMA, "v": 1, "id": design, "title": "cut-off first message", "spec": "spec",
                "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z",
                "created_by": {"root": "ses_root"}, "source": None, "workdir": "designs/cut-off"}
        folder = ds.design_dir(self.ws, design)
        folder.mkdir(parents=True)
        (folder / "design.json").write_text(json.dumps(host), encoding="utf-8")
        self.refused("REQUIREMENT_NOT_FOUND", requirement_tool.set_requirement, name="x", workspace=self.ws)
        done = requirement_tool.set_requirement(design, name="Portrait lens", workspace=self.ws)
        self.assertEqual(done["requirement"]["statement"], "spec", "the old spec still reads as the statement")
        record = ds.read_design(self.ws, design)
        self.assertEqual({key: record[key] for key in ("workdir", "created_by", "source", "created_at", "spec")},
                         {key: host[key] for key in ("workdir", "created_by", "source", "created_at", "spec")})
        self.assertEqual((record["name"], record["title"]), ("Portrait lens", "Portrait lens"))
        self.assertNotIn("requirement", record)
        requirement_tool.set_requirement(design, statement="A 50 mm F/1.4 lens.", workspace=self.ws)
        record = ds.read_design(self.ws, design)
        self.assertEqual(record["revisions"][-1]["requirement"], "spec")
        self.assertEqual(record["requirement"], "A 50 mm F/1.4 lens.")

    def test_inside_a_host_the_host_owns_the_registration(self):
        design, _ids = self.synthetic_requirement("Host made")
        before = files_of(self.ws)
        with self.bound(design, variant="v1"):
            for args in (["new", "--name", "x"], ["use", design], ["set", "--name", "y"]):
                code, out, err = invoke(requirement_tool.main, args)
                self.assertEqual((code, out), (4, None), args)
                error = json.loads(err)["error"]
                self.assertEqual(error["code"], "REQUIREMENT_HOST_OWNED", args)
                self.assertIn("requirement` tool", error["message"])
            code, out, err = invoke(requirement_tool.main, ["list"])
            self.assertEqual(code, 0, err)
            listed = out
            self.assertEqual(listed["current"], {"requirement": design, "solution": "v1", "bound": True})
            self.assertEqual([(r["id"], r["current"], r["nodes"]) for r in listed["requirements"]], [(design, True, 2)])
            # the tree a bound command uses is the binding's; another requirement cannot be named
            self.refused("REQUIREMENT_HOST_OWNED", tree.log, requirement="d-bbbbbbbbbbbb")
            self.refused("REQUIREMENT_HOST_OWNED", tree.log, requirement=None)
            self.assertEqual(len(tree.log("main", requirement=design)["nodes"]), 2)
            self.refused("REQUIREMENT_HOST_OWNED", ds.create_requirement, self.ws, name="x")
            self.refused("REQUIREMENT_HOST_OWNED", ds.update_requirement, self.ws, design, name="x")
        self.assertEqual(files_of(self.ws), before, "nothing was written, current.json included")
        self.assertIsNone(self.current())


# --------------------------------------------------------------------------------------------- which tree (2.5)

class TreeChoiceTests(RequirementCase):
    def test_the_workspace_is_found_from_a_folder_below_it(self):
        nested = self.ws / "work" / "deep"
        nested.mkdir(parents=True)
        with contextlib.chdir(nested):
            self.assertEqual(ds.unbound_workspace(), nested.resolve(), "no marker: the current directory")
            (self.ws / ".os-optics" / "designs").mkdir(parents=True)
            self.assertEqual(ds.unbound_workspace(), self.ws)
            shutil.rmtree(self.ws / ".os-optics")
            design = ds.create_requirement(self.ws, name="r")["id"]
            ds.write_current(self.ws, design, None)
            shutil.rmtree(self.ws / ".os-optics" / "designs")
            self.assertEqual(ds.unbound_workspace(), self.ws, "current.json alone marks it")
            shutil.rmtree(self.ws / ".os-optics")
            tf.make_store(self.ws)
            self.assertEqual(ds.unbound_workspace(), self.ws, "a workspace-wide tree marks it, as before")
            self.assertEqual(ds.unbound_workspace(self.tmp), self.tmp, "--workspace is taken as given")

    def test_reads_refuse_without_a_tree_and_name_the_next_step(self):
        error = self.refused("TREE_NOT_FOUND", tree.log, workspace=self.ws)
        self.assertIn("node commit", str(error))
        for call in (lambda: tree.status(workspace=self.ws), lambda: tree.solution_list(workspace=self.ws),
                     lambda: tree.verify(workspace=self.ws), lambda: tree.show("HEAD", workspace=self.ws)):
            self.refused("TREE_NOT_FOUND", call)
        self.assertFalse((self.ws / ".os-optics").exists(), "a refused read creates nothing")
        a, _ = self.synthetic_requirement("A")
        error = self.refused("TREE_NOT_FOUND", tree.log, workspace=self.ws)
        self.assertIn("requirement use ID", str(error))
        self.assertEqual(error.details["requirements"], [{"id": a, "name": "A"}])
        self.assertEqual(len(tree.log("main", workspace=self.ws, requirement=a)["nodes"]), 2)
        error = self.refused("REQUIREMENT_NOT_FOUND", tree.log, workspace=self.ws, requirement="d-000000000000")
        self.assertEqual(error.details["requirements"], [{"id": a, "name": "A"}])
        code, _out, err = invoke(node_tool.main, ["log", "--workspace", str(self.ws), "--requirement", "nope"])
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "REQUIREMENT_NOT_FOUND"))

    def test_current_json_chooses_the_tree_and_a_stale_one_chooses_nothing(self):
        a, a_ids = self.synthetic_requirement("A")
        b, b_ids = self.synthetic_requirement("B", labels=("m1", "m2", "m3"))
        ds.write_current(self.ws, a, "main")
        store = st.open_tree(self.ws)
        self.assertEqual((store.design, store.solution, store.current, store.created), (a, "main", True, None))
        self.assertEqual(tree.resolve("main", workspace=self.ws), a_ids[-1])
        other = st.open_tree(self.ws, requirement=b)
        self.assertEqual((other.design, other.solution, other.current), (b, None, False))
        self.assertEqual(tree.resolve("main", workspace=self.ws, requirement=b), b_ids[-1])
        code, out, err = invoke(node_tool.main, ["log", "main", "--workspace", str(self.ws), "--requirement", b])
        self.assertEqual((code, len(out["nodes"])), (0, 3), err)
        # a pointer at a requirement that is not registered, or a file of another shape, chooses nothing
        path = self.ws / ".os-optics" / "current.json"
        for text in ('{"schema":"os-optics-kit.current","v":1,"requirement":"d-000000000000","solution":null}',
                     '{"schema":"other","v":1,"requirement":"%s"}' % a, "not json", "[]"):
            path.write_text(text, encoding="utf-8")
            self.assertIsNone(ds.read_current(self.ws), text)
            self.refused("TREE_NOT_FOUND", tree.log, workspace=self.ws)
        path.write_text(json.dumps({"schema": "os-optics-kit.current", "v": 1, "requirement": a,
                                    "solution": "Not A Name"}), encoding="utf-8")
        self.assertEqual(ds.read_current(self.ws)["solution"], None, "an unusable solution name is no solution")

    def test_a_workspace_wide_tree_with_nodes_keeps_being_used_and_reads_write_nothing(self):
        legacy = tf.Synthetic(self.ws)
        ids = legacy.chain(3)
        tf.write_ref(self.ws, "main", ids[-1])
        before = files_of(self.ws)
        store = st.open_tree(self.ws)
        self.assertEqual((store.design, store.root, store.current), (None, self.ws / ".os-optics", False))
        self.assertEqual([n["node_id"] for n in tree.log(workspace=self.ws)["nodes"]], ids[::-1])
        listed = tree.solution_list(workspace=self.ws)
        self.assertEqual((listed["requirement"], [s["name"] for s in listed["solutions"]]), (None, ["main"]))
        self.assertIsNone(tree.status(workspace=self.ws)["requirement"])
        self.assertIs(tree.verify(workspace=self.ws, engine=False)["ok"], True)
        code, out, err = invoke(requirement_tool.main, ["list", "--workspace", str(self.ws)])
        self.assertEqual((code, out["history"]), (0, {"nodes": 3}), err)
        self.assertEqual(files_of(self.ws), before, "no read rewrote or added a file")
        self.assertFalse((self.ws / ".os-optics" / "designs").exists())
        self.assertFalse((self.ws / ".os-optics" / "current.json").exists())
        # once a requirement is current it wins; the workspace-wide tree is still there by name
        made = requirement_tool.new("R", workspace=self.ws)["requirement"]["id"]
        self.assertEqual(st.open_tree(self.ws, create=True).design, made)
        self.assertEqual(tree.resolve("main", workspace=self.ws, requirement=None), ids[-1])

    @requires_engine
    def test_a_commit_into_a_workspace_wide_tree_with_nodes_stays_there(self):
        first = tree.commit(str(self.project("base")), workspace=self.ws, requirement=None, branch="main",
                            message="the workspace-wide tree, by name")
        self.assertEqual((first["requirement"], first["solution"], first["branch"]), (None, "main", "main"))
        self.assertNotIn("requirement_created", first)
        self.assertEqual(tf.read_ref(self.ws, "main"), first["node_id"])
        second = tree.commit(str(self.project("edit", 11.0)), workspace=self.ws, message="unchanged default")
        self.assertEqual((second["requirement"], second["branch"], second["parents"]),
                         (None, "main", [first["node_id"]]))
        self.assertEqual(tf.read_ref(self.ws, "main"), second["node_id"])
        self.assertFalse((self.ws / ".os-optics" / "designs").exists())
        self.assertIsNone(self.current())
        tf.check_consistent(self.ws)


@requires_engine
class FirstWriteTests(RequirementCase):
    def test_the_first_commit_starts_a_requirement_and_its_first_solution(self):
        project = tf.write_json(self.ws / "expander-2x.json", tf.radius_project())
        nested = self.ws / "notes"
        nested.mkdir()
        with contextlib.chdir(self.ws):
            code, out, err = invoke(node_tool.main, ["commit", "expander-2x.json", "-m", "baseline"])
        self.assertEqual(code, 0, err)
        made = out
        design = made["requirement"]
        self.assertRegex(design, r"^d-[0-9a-f]{12}$")
        self.assertEqual(made["requirement_created"], {"id": design, "name": "expander-2x", "created": True})
        self.assertEqual((made["solution"], made["branch"], made["label"], made["parents"], made["seq"]),
                         ("s1", "s1", "s1\u00b71", [], 1))
        self.assertEqual((made["milestone"], made["marks"]), (True, ["milestone"]))
        root = ds.design_dir(self.ws, design)
        record = ds.read_design(self.ws, design)
        self.assertEqual((ds.requirement_name(record), ds.requirement_statement(record)), ("expander-2x", ""))
        self.assertEqual((root / "refs" / "HEAD").read_text(encoding="ascii"), "ref: refs/heads/s1\n")
        self.assertEqual(sorted(p.name for p in (root / "refs" / "heads").iterdir()), ["s1"], "no main")
        self.assertEqual((self.current()["requirement"], self.current()["solution"]), (design, "s1"))
        self.assertFalse((self.ws / ".os-optics" / "VERSION").exists(), "the workspace-wide tree is not created")
        self.assertFalse((self.ws / ".os-optics" / "events.jsonl").exists())

        # the next commit, from a folder below, continues the same requirement and solution
        tf.write_json(nested / "edit.json", tf.radius_project(11.0))
        with contextlib.chdir(nested):
            code, out, err = invoke(node_tool.main, ["commit", "edit.json", "-m", "narrower"])
        self.assertEqual(code, 0, err)
        second = out
        self.assertEqual((second["requirement"], second["solution"], second["parents"], second["label"]),
                         (design, "s1", [made["node_id"]], "s1\u00b72"))
        self.assertNotIn("requirement_created", second)
        self.assertEqual(len(ds.list_designs(self.ws)), 1)
        self.assertIs(tree.verify(workspace=self.ws)["ok"], True)
        self.assertEqual(project.name, "expander-2x.json")

    def test_the_first_solution_takes_the_name_given(self):
        made = tree.commit(str(self.project("project")), workspace=self.ws, branch="galilean", message="base")
        self.assertEqual((made["solution"], made["label"]), ("galilean", "galilean\u00b71"))
        self.assertEqual(made["requirement_created"]["name"], "in", "a file called project.json: its folder's name")
        root = ds.design_dir(self.ws, made["requirement"])
        self.assertEqual((root / "refs" / "HEAD").read_text(encoding="ascii"), "ref: refs/heads/galilean\n")
        self.assertEqual(self.current()["solution"], "galilean")
        # a refused first commit (a Project the Engine cannot read) registers nothing
        other = self.tmp / "other"
        other.mkdir()
        bad = tf.write_json(self.tmp / "bad.json", {"schema": "opensci.project"})
        with self.assertRaises(wc.WorkflowError):
            tree.commit(str(bad), workspace=other)
        self.assertFalse((other / ".os-optics").exists())

    def test_an_empty_workspace_wide_tree_is_no_history(self):
        """The launcher creates an empty workspace-wide tree for every Viewer it starts: it holds no node, so it does
        not capture the first commit, and stays as it was."""
        tf.make_store(self.ws)
        self.assertEqual(tree.log(workspace=self.ws)["nodes"], [], "reads of the empty tree work as before")
        before = files_of(self.ws / ".os-optics")
        made = tree.commit(str(self.project("base")), workspace=self.ws, message="base")
        self.assertRegex(made["requirement"], r"^d-")
        after = files_of(self.ws / ".os-optics")
        self.assertEqual({k: v for k, v in after.items() if not k.startswith(("designs/", "current."))}, before)
        self.assertEqual(len(tree.log(workspace=self.ws)["nodes"]), 1)

    def test_head_follows_the_current_solution_and_checkout_chooses_it(self):
        base = tree.commit(str(self.project("base")), workspace=self.ws, message="base")
        design = base["requirement"]
        root = ds.design_dir(self.ws, design)
        started = tree.solution_start("asphere", start="s1", workspace=self.ws)
        self.assertEqual((started["solution"], started["current"], started["from"]),
                         ("asphere", True, {"node": base["node_id"]}))
        self.assertEqual(self.current()["solution"], "asphere")
        self.assertEqual((root / "refs" / "HEAD").read_text(encoding="ascii"), "ref: refs/heads/s1\n",
                         "HEAD names an existing solution: 'asphere' has no node yet")
        edit = tree.commit(str(self.project("edit", 11.0)), workspace=self.ws, message="asphere 1")
        self.assertEqual((edit["solution"], edit["parents"], edit["label"]),
                         ("asphere", [base["node_id"]], "asphere\u00b71"))
        self.assertEqual((root / "refs" / "HEAD").read_text(encoding="ascii"), "ref: refs/heads/asphere\n")
        self.assertEqual(tree.resolve("HEAD", workspace=self.ws), edit["node_id"])
        # a commit to another solution by name is a one-off: neither HEAD nor the current solution moves
        side = tree.commit(str(self.project("side", 9.0)), workspace=self.ws, branch="s1", message="s1 again")
        self.assertEqual(side["parents"], [base["node_id"]])
        self.assertEqual((self.current()["solution"], tree.resolve("HEAD", workspace=self.ws)),
                         ("asphere", edit["node_id"]))
        # checking a solution out makes it current; a detached checkout asks for the solution by name
        out = self.tmp / "out" / "p.json"
        self.assertEqual(tree.checkout("s1", out, workspace=self.ws)["head"], "ref: refs/heads/s1")
        self.assertEqual(self.current()["solution"], "s1")
        tree.checkout(base["node_id"], out, overwrite=True, workspace=self.ws)
        error = self.refused("HEAD_DETACHED", tree.commit, str(self.project("late", 8.0)), workspace=self.ws)
        self.assertIn("--branch", str(error))
        self.assertIn("'s1'", str(error))
        late = tree.commit(str(self.project("late", 8.0)), workspace=self.ws, branch="s1", message="by name")
        self.assertEqual(late["parents"], [side["node_id"]])
        self.assertEqual((root / "refs" / "HEAD").read_text(encoding="ascii"), "ref: refs/heads/s1\n")

    def test_a_requirement_by_name_and_two_requirements_side_by_side(self):
        a = tree.commit(str(self.project("a")), workspace=self.ws, message="a")
        b_id = requirement_tool.new("Second", workspace=self.ws)["requirement"]["id"]
        b = tree.commit(str(self.project("b", 10.0)), workspace=self.ws, message="b")
        self.assertEqual((b["requirement"], b["parents"], b["label"]), (b_id, [], "s1\u00b71"))
        again = tree.commit(str(self.project("a2", 9.0)), workspace=self.ws, requirement=a["requirement"],
                            message="a2")
        self.assertEqual((again["requirement"], again["parents"]), (a["requirement"], [a["node_id"]]))
        self.assertEqual(self.current()["requirement"], b_id, "naming a requirement does not switch the current one")
        code, out, err = invoke(node_tool.main, ["status", "--workspace", str(self.ws), "--requirement",
                                                 a["requirement"]])
        self.assertEqual(code, 0, err)
        self.assertEqual(out["counts"], {"nodes": 2, "solutions": 1, "milestones": 2})
        self.assertEqual(tree.status(workspace=self.ws)["counts"]["nodes"], 1)
        self.assertEqual(tree.status(workspace=self.ws)["requirement"]["name"], "Second")

    def test_a_bound_commit_is_placed_by_the_host_and_touches_no_current_json(self):
        design = "d-aaaaaaaaaaaa"
        with self.bound(design, variant="catalog"):
            made = tree.commit(str(self.project("base")), message="base")
        self.assertEqual((made["requirement"], made["solution"]), (design, "catalog"))
        self.assertNotIn("requirement_created", made)
        root = ds.design_dir(self.ws, design)
        self.assertEqual((root / "refs" / "HEAD").read_text(encoding="ascii"), "ref: refs/heads/catalog\n")
        self.assertTrue((root / "solutions" / "catalog.json").is_file())
        self.assertIsNone(self.current())
        self.assertFalse((self.ws / ".os-optics" / "current.lock").exists())
        self.assertFalse((self.ws / ".os-optics" / "VERSION").exists())


if __name__ == "__main__":
    unittest.main()
