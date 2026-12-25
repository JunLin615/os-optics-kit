"""The committed design-tree fixture (#137 spec section 12): ``docs/design-tree/fixture/.os-optics`` and
``docs/design-tree/fixture-index.json``, as a consumer reads them.

Three named branches, 20 nodes with parent links, metrics with provenance that are comparable between at least two
nodes, archived run evidence that verifies (``tree.verify``) without the source run, a node with a relative FILE
resource that checkout restores, every node/event/VERSION conforming to the published schemas, and no machine path,
host or user name in any committed file. The fixture is copied to a temporary workspace first, so no test writes
into the repository.
"""

from __future__ import annotations

import getpass
import json
import re
import shutil
import socket
import unittest

from tests import tree_fixtures as tf
from tests.workflow_fixtures import requires_engine

from os_optics_kit import tree

FIXTURE = tf.ROOT / "docs" / "design-tree" / "fixture"
INDEX = tf.ROOT / "docs" / "design-tree" / "fixture-index.json"


#: The characters that set a host or user name apart where a file records it: a path separator, a ``user@host``
#: address, a quoted or assigned value.
_NAME_DELIMITERS = "/\\@\"'=:"


def names_machine(text: str, name: str) -> bool:
    """Whether ``text`` records ``name`` as a host or user name: as a whole token (no letter, digit or ``_`` beside
    it) next to a path separator, an ``@``, a quote, ``=`` or ``:``, or at either end of the text, or before a dot
    and a domain label (``host.local``). The same letters as a word of prose -- the user ``root`` and the Engine's
    "square root of" -- are no record of this machine."""

    for match in re.finditer(re.escape(name), text):
        before = text[match.start() - 1] if match.start() else ""
        after = text[match.end():match.end() + 2]
        if (before and (before.isalnum() or before == "_")) or (after[:1] and (after[0].isalnum() or after[0] == "_")):
            continue
        if not before or not after or before in _NAME_DELIMITERS or after[0] in _NAME_DELIMITERS \
                or (after[0] == "." and after[1:].isalnum()):
            return True
    return False


def schemas() -> dict:
    """The published snapshots when they exist, else the API's schemas."""
    out = {}
    for name in tf.SCHEMA_NAMES:
        out[name] = tf.published_schema(name) or (tree.schema(name) if tree is not None else None)
    return out


def hex_strings(value):
    if isinstance(value, str):
        if tf.HEX64.match(value):
            yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from hex_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from hex_strings(item)


class FixtureFilesTests(unittest.TestCase):
    """Engine-free: what a consumer reads with nothing but a JSON parser."""

    @classmethod
    def setUpClass(cls):
        cls.ws = FIXTURE
        cls.nodes = {p.stem: tf.valid_node_file(cls.ws, p.stem) for p in (FIXTURE / tf.STORE / "nodes").glob("*.json")}
        cls.index = json.loads(INDEX.read_bytes())

    def test_three_branches_twenty_nodes_with_parents(self):
        refs = tf.branches(self.ws)
        self.assertEqual(len(refs), 3, refs)
        self.assertEqual(len(self.nodes), 20)
        reachable = set()
        for node_id in refs.values():
            reachable |= tf.closure(self.ws, node_id)
        self.assertEqual(reachable, set(self.nodes), "every fixture node is reachable from a branch")
        with_parents = [n for n in self.nodes.values() if n["identity"]["parents"]]
        self.assertGreaterEqual(len(with_parents), 17)
        for document in self.nodes.values():
            for parent in document["identity"]["parents"]:
                self.assertIn(parent, self.nodes)
            if document["identity"]["parents"]:
                self.assertEqual(document["identity"]["edit"]["base"], document["identity"]["parents"][0])
        tf.check_consistent(self.ws)

    def test_blobs_match_their_hashes(self):
        for node_id in self.nodes:
            tf.check_node_blobs(self.ws, node_id)

    def test_metrics_provenance_and_evidence(self):
        measured = {i: n for i, n in self.nodes.items() if n["identity"]["metrics"]}
        self.assertGreaterEqual(len(measured), 2)
        for node_id, document in measured.items():
            provenance = document["identity"]["metrics"]["provenance"]
            self.assertEqual(provenance["project_hash"], document["identity"]["project"]["hash"], node_id)
            self.assertEqual(provenance["freshness"], "CURRENT")
            artifacts = {a["sha256"] for a in document["identity"]["artifacts"]}
            self.assertTrue(set(provenance["evidence"]) <= artifacts, node_id)
        from_runs = [n for n in measured.values() if n["identity"]["metrics"]["provenance"]["source"] == "run"]
        self.assertTrue(from_runs, "archived run evidence")
        roles = {a["role"] for n in from_runs for a in n["identity"]["artifacts"]}
        self.assertTrue({"run.manifest", "run.record", "run.result"} <= roles, roles)

    def test_a_node_with_a_relative_resource(self):
        resources = [r for n in self.nodes.values() for r in n["identity"]["resources"]]
        self.assertTrue(resources, "one Project with a FILE modulator pattern")
        for resource in resources:
            self.assertNotIn("/", resource["path"])
            self.assertNotIn("\\", resource["path"])
            self.assertEqual(resource["kind"], "modulator_pattern")

    def test_documents_conform_to_the_published_schemas(self):
        found = schemas()
        self.assertTrue(all(v is not None for v in found.values()), "the published schemas are committed")
        tf.assert_conforms(self, json.loads((FIXTURE / tf.STORE / "VERSION").read_bytes()), found["tree"], "VERSION")
        for node_id, document in self.nodes.items():
            tf.assert_conforms(self, document, found["node"], node_id)
            for artifact in document["identity"]["artifacts"]:
                tf.assert_conforms(self, artifact, found["artifact"], f"{node_id} artifact")
        events = tf.raw_events(self.ws)
        self.assertTrue(events)
        for event in events:
            tf.assert_conforms(self, event, found["event"], f"event {event['seq']}")
        commits = {e["node_id"] for e in events if e["type"] == "commit"}
        self.assertTrue(commits <= set(self.nodes))

    def test_index_names_fixture_data(self):
        known = set(self.nodes)
        for document in self.nodes.values():
            identity = document["identity"]
            known |= {identity["project"]["hash"], identity["project"]["sha256"]}
            known |= {a["sha256"] for a in identity["artifacts"]}
        stray = sorted(set(hex_strings(self.index)) - known)
        self.assertEqual(stray, [], "the index names only nodes, Projects and artifacts of the fixture")
        node_ids = set(hex_strings(self.index)) & set(self.nodes)
        self.assertTrue(node_ids, "the index labels nodes")
        # The index's shape is the generator's (spec: "labels -> node ids, branches, expected counts"): check what it
        # states against the store.
        labels = self.index.get("nodes")
        if isinstance(labels, dict):
            ids = {label: entry["node_id"] if isinstance(entry, dict) else entry for label, entry in labels.items()}
            self.assertEqual(sorted(ids.values()), sorted(self.nodes), "the index labels every node")
            for label, entry in labels.items():
                if isinstance(entry, dict) and isinstance(entry.get("parents"), list):
                    parents = [ids.get(p, p) for p in entry["parents"]]
                    self.assertEqual(parents, self.nodes[ids[label]]["identity"]["parents"], label)
            for name in ("branches", "branch_heads"):
                if isinstance(self.index.get(name), dict):
                    heads = {b: ids.get(v, v) for b, v in self.index[name].items()}
                    self.assertEqual(heads, tf.branches(self.ws), name)
        counts = self.index.get("counts") or {}
        if "nodes" in counts:
            self.assertEqual(counts["nodes"], 20)
        if "branches" in counts:
            self.assertEqual(counts["branches"], 3)
        if "events" in counts:
            self.assertEqual(counts["events"], len(tf.raw_events(self.ws)))

    def test_no_machine_paths_hosts_or_users(self):
        needles = [re.compile(p) for p in (r"/home/", r"/Users/", r"/tmp/", r"[A-Za-z]:\\\\", r"[A-Za-z]:/",
                                           r"/private/var/", r"\\\\Users\\\\")]
        names = {socket.gethostname()}
        try:
            names.add(getpass.getuser())
        except Exception:  # noqa: BLE001 - no user name on this machine
            pass
        names = {n for n in names if n and len(n) >= 3}
        files = [p for p in (FIXTURE / tf.STORE).rglob("*") if p.is_file()] + [INDEX]
        for path in files:
            if path.suffix in (".npy",) or path.name == "lock":
                continue
            text = path.read_bytes().decode("utf-8", errors="replace")
            for needle in needles:
                self.assertIsNone(needle.search(text), f"{path.relative_to(tf.ROOT)}: {needle.pattern}")
            for name in names:
                self.assertFalse(names_machine(text, name), f"{path.relative_to(tf.ROOT)} names this machine or user "
                                                            f"{name!r}")
        for node_id, document in self.nodes.items():
            self.assertEqual((document["recorded"]["host"], document["recorded"]["pid"]), (None, None), node_id)
        self.assertFalse((FIXTURE / tf.STORE / "tmp" / "intent.json").exists())


class MachineNameTests(unittest.TestCase):
    def test_a_name_recorded_as_a_path_address_or_value_is_found(self):
        for text in ("/home/" + "root/ws", "C:" + "\\Users\\root\\ws", "root@lab-box", '{"user": "root"}', "user=root",
                     "host: lab-box.local", "root"):
            name = "lab-box" if "lab-box" in text and "root" not in text else "root"
            self.assertTrue(names_machine(text, name), text)

    def test_the_same_letters_as_a_word_or_part_of_one_are_not(self):
        for text in ("the square root of their number", "the square roots", "tree_root", "rooted", '"root_cause"',
                     "the root.", "uproot"):
            self.assertFalse(names_machine(text, "root"), text)


@requires_engine
class FixtureEngineTests(unittest.TestCase):
    def setUp(self):
        self._scratch = tf.Scratch()
        self.tmp = self._scratch.__enter__()
        self.addCleanup(self._scratch.__exit__, None, None, None)
        self.ws = self.tmp / "ws"
        shutil.copytree(FIXTURE, self.ws)
        self.nodes = {p.stem: tf.read_node(self.ws, p.stem) for p in (self.ws / tf.STORE / "nodes").glob("*.json")}

    def test_every_node_verifies(self):
        for node_id in self.nodes:
            with self.subTest(node_id):
                shown = tree.show(node_id, workspace=self.ws)
                self.assertIs(shown["verification"]["ok"], True, shown["verification"])
                result = tree.verify(node_id, workspace=self.ws)
                if isinstance(result, dict) and "ok" in result:
                    self.assertIs(result["ok"], True, result)
        result = tree.verify(workspace=self.ws)
        if isinstance(result, dict) and "ok" in result:
            self.assertIs(result["ok"], True, result)

    def test_metrics_are_comparable_between_two_nodes(self):
        measured = sorted(i for i, n in self.nodes.items() if n["identity"]["metrics"])
        comparable = []
        for i, a in enumerate(measured):
            for b in measured[i + 1:]:
                metrics = tree.diff(a, b, metrics_only=True, workspace=self.ws)["metrics"]
                if metrics["comparable"]:
                    comparable.append((a, b, metrics))
        self.assertTrue(comparable, "at least two fixture nodes have comparable metrics")
        _a, _b, metrics = comparable[0]
        self.assertTrue(any(item.get("delta") is not None for item in metrics["items"]), metrics)

    def test_checkout_restores_the_resource(self):
        (node_id, document), = [(i, n) for i, n in self.nodes.items() if n["identity"]["resources"]][:1]
        out = self.tmp / "out" / "project.json"
        result = tree.checkout(node_id, out, move_head=False, workspace=self.ws)
        self.assertEqual(result["project_hash"], document["identity"]["project"]["hash"])
        for resource in document["identity"]["resources"]:
            data = (out.parent / resource["path"]).read_bytes()
            self.assertEqual(tf.sha256(data), resource["sha256"])
        self.assertEqual(tf.project_facts(out)["hash"], document["identity"]["project"]["hash"])

    def test_log_and_cli_read_the_fixture(self):
        log = tree.log(all=True, graph=True, workspace=self.ws)
        self.assertEqual(len(log["nodes"]), 20)
        self.assertEqual(len(log["refs"]), 3)
        code, out, err = tf.run_node("log", "--all", workspace=self.ws)
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(n["node_id"] for n in out["nodes"]), sorted(self.nodes))

    def test_unchanged_copy(self):
        """Reading the fixture does not change it (the copy still equals the committed files, but the lock)."""
        tree.log(all=True, workspace=self.ws)
        for path in (FIXTURE / tf.STORE).rglob("*"):
            if path.is_file() and path.name != "lock":
                copy = self.ws / path.relative_to(FIXTURE)
                self.assertEqual(copy.read_bytes(), path.read_bytes(), path.name)


if __name__ == "__main__":
    unittest.main()
