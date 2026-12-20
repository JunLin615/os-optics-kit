"""Commit provenance (round 9, decision 3): every ``node commit`` records who made it in its tree's
``provenance.jsonl`` (the host-attested actor, the branch, the ``--run`` directory), a ``--run`` commit links the live
attempt that published exactly that run, and the Viewer's conversation scope (and Inspect) reads a node's conversation
from that record alone: never from a Project's name or hash. Nodes without a record (older trees, unattested commits)
are unowned: shown in the design and workspace scopes, never in a conversation's."""

from __future__ import annotations

import json
import os
from pathlib import Path
import unittest

from tests import tree_fixtures as tf
from tests.workflow_fixtures import TempDir, requires_engine

from os_optics_kit import design_scope as ds, tree
from os_optics_kit.tree import store as st
from os_optics_kit.viewer.tree_source import HISTORY, Scope, ScopedTrees, TreeSource

A, B, C = "d-aaaaaaaaaaaa", "d-bbbbbbbbbbbb", "d-cccccccccccc"
ACTOR_VARS = ("DSH_SESSION_ID", "DSH_OSO_ROOT_SESSION_ID", "DSH_OSO_PARENT_SESSION_ID", "DSH_OSO_PRESET",
              "DSH_OSO_AGENT_NAME", "DSH_OSO_CONTEXT")
ENV_VARS = (*ds.BINDING_ENVS, *ACTOR_VARS, "OS_OPTICS_KIT_LIVE_CHANNEL", "OS_OPTICS_KIT_LIVE_SESSION",
            "OS_OPTICS_KIT_LIVE_AGENT", "XDG_CACHE_HOME", "LOCALAPPDATA", "SOURCE_DATE_EPOCH")


def scope(kind: str, design: str | None = None, session: str | None = None, lineage=()) -> Scope:
    params = {"scope": [kind]}
    if design:
        params["design"] = [design]
    if session:
        params["session"] = [session]
    if lineage:
        params["lineage"] = list(lineage)
    return Scope.from_query(params)


def shown(doc: dict) -> dict[str, set[str]]:
    """store -> node ids a scope document lists."""
    return {group["store"]: {node["node_id"] for node in group.get("nodes") or []} for group in doc["groups"]}


class ProvenanceCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        saved = {name: os.environ.get(name) for name in ENV_VARS}
        self.addCleanup(lambda: [os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)
                                 for n, v in saved.items()])
        for name in ENV_VARS:
            os.environ.pop(name, None)
        os.environ["XDG_CACHE_HOME"] = os.environ["LOCALAPPDATA"] = str(self.tmp / "user-cache")
        self.ws = (self.tmp / "ws").resolve()
        self.ws.mkdir()

    def env(self, design: str | None, *, session: str | None = None, root: str | None = None,
            variant: str | None = None, name: str | None = None, preset: str | None = None) -> dict:
        values = {name_: None for name_ in (*ds.BINDING_ENVS, *ACTOR_VARS)}
        if design is not None:
            values.update({ds.DESIGN_ENV: design, ds.WORKSPACE_ENV: str(self.ws)})
            if variant is not None:
                values[ds.VARIANT_ENV] = variant
        if session is not None:
            values["DSH_SESSION_ID"] = session
            values["DSH_OSO_ROOT_SESSION_ID"] = root
            values["DSH_OSO_AGENT_NAME"] = name
            values["DSH_OSO_PRESET"] = preset
        return values

    def as_(self, design: str | None, **actor):
        """Set the environment of one process (binding and host attestation) for the following in-process calls."""
        for key, value in self.env(design, **actor).items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def register(self, design: str, title: str) -> None:
        folder = ds.design_dir(self.ws, design)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "design.json").write_text(json.dumps({
            "schema": "os-optics.design", "v": 1, "id": design, "title": title, "spec": title,
            "created_at": f"2026-12-17T00:00:0{len(list(folder.parent.iterdir()))}Z", "updated_at": None,
            "created_by": {"root": "conversation-x"}, "source": None}), encoding="utf-8")

    def project(self, name: str, radius_mm: float = 12.5) -> Path:
        return tf.write_json(self.ws / name / "project.json", tf.radius_project(radius_mm=radius_mm))

    def records(self, design: str | None) -> list[dict]:
        root = ds.design_dir(self.ws, design) if design else self.ws / st.STORE_DIR
        path = root / st.PROVENANCE_FILE
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def trees(self) -> tuple[TreeSource, ScopedTrees]:
        base = TreeSource(self.ws, poll_interval=60)
        scoped = ScopedTrees(base)
        self.addCleanup(base.close)
        self.addCleanup(scoped.close)
        return base, scoped

    def legacy(self) -> list[str]:
        """Older, unowned nodes of the workspace's own tree (no provenance): its unscoped history."""
        synthetic = tf.Synthetic(self.ws)
        ids = synthetic.chain(2, label="old")
        tf.write_ref(self.ws, "main", ids[-1])
        return ids


# --------------------------------------------------------------------------------------------- the store

class StoreTests(ProvenanceCase):
    def test_append_cuts_an_unfinished_line_and_the_reader_skips_what_it_cannot_use(self):
        store = st.open_store(self.ws, create=True, design=None)
        good = {"v": 1, "node": "a" * 64, "branch": "main", "actor": {"session": "s1", "root": "r1"}, "run": None,
                "at": "2026-12-17T00:00:00Z"}
        with store.locked():
            store.append_provenance(good)
        with open(store.provenance_path, "ab") as handle:  # a writer cut short, and lines of no use
            handle.write(b'{"v": 1, "node": "bbbb')
        with store.locked():
            store.append_provenance({**good, "node": "c" * 64, "actor": None})
        lines = store.provenance_path.read_bytes().split(b"\n")
        self.assertEqual(len(lines), 3, lines)  # two complete lines and the final empty part: the cut line is gone
        with open(store.provenance_path, "ab") as handle:
            handle.write(b'not json\n{"v": 2, "node": "' + b"d" * 64 + b'"}\n[1]\n{"v": 1, "node": "short"}\n')
        found = store.read_provenance()
        self.assertEqual(sorted(found), ["a" * 64, "c" * 64])
        self.assertEqual(found["a" * 64][0]["actor"], {"session": "s1", "root": "r1"})
        self.assertIsNone(found["c" * 64][0]["actor"])

    def test_no_file_reads_as_no_records(self):
        self.assertEqual(st.read_provenance_file(self.ws / "nothing.jsonl"), {})


# --------------------------------------------------------------------------------------------- commit

@requires_engine
class CommitTests(ProvenanceCase):
    def test_a_bound_commit_records_its_actor_branch_and_no_run(self):
        self.register(A, "Alpha")
        self.as_(A, session="helper-1", root="conv-a", name="lens-staff", preset="staff")
        made = tree.commit(str(self.project("alpha")), message="A base")
        self.assertIsNone(made["linked_attempt"])
        [record] = self.records(A)
        self.assertEqual(record["node"], made["node_id"])
        self.assertEqual((record["v"], record["branch"], record["run"]), (1, "s1", None))
        self.assertEqual(record["actor"], {"session": "helper-1", "root": "conv-a", "preset": "staff",
                                           "name": "lens-staff", "design": A})
        self.assertFalse((self.ws / st.STORE_DIR / st.PROVENANCE_FILE).exists())  # not the workspace-wide tree
        # the design's event journal is unchanged in shape: no provenance there (a workbench tails it)
        events = (ds.design_dir(self.ws, A) / "events.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("actor", events)

    def test_a_commit_with_run_records_the_run_and_links_the_attempt_that_published_it(self):
        from os_optics_kit.live import adopt, registry
        from os_optics_kit.live.channel import workspace_channel

        self.register(B, "Beta")
        project = self.project("beta")
        run = tf.run_project(project, self.ws / "beta" / "output")
        env = {**os.environ, **{k: v for k, v in self.env(B, session="conv-b", root="conv-b").items() if v}}
        published = adopt.adopt_run(run, project, environ=env)
        self.assertEqual(published["status"], "PUBLISHED", published)
        self.as_(B, session="conv-b", root="conv-b")
        made = tree.commit(str(project), run=str(run), message="B")
        channel = workspace_channel(self.ws)
        key = f"{published['case']}/{published['attempt']}"
        self.assertEqual(made["linked_attempt"], key)
        end = registry.read_end(channel, published["case"], published["attempt"])
        self.assertEqual(end["node_id"], made["node_id"])
        [record] = self.records(B)
        self.assertEqual((record["run"], record["actor"]["root"]), ("beta/output", "conv-b"))
        # another node of the same run (a new message) never takes the attempt's link
        again = tree.commit(str(project), run=str(run), message="B again", branch="other")
        self.assertIsNone(again["linked_attempt"])
        self.assertEqual(registry.read_end(channel, published["case"], published["attempt"])["node_id"],
                         made["node_id"])
        # an attempt of another design is never linked by this design's commit
        self.register(C, "Gamma")
        self.as_(C, session="conv-c", root="conv-c")
        other = tree.commit(str(project), run=str(run), message="C")
        self.assertIsNone(other["linked_attempt"])
        self.assertEqual(self.records(C)[0]["run"], "beta/output")
        # a Viewer's live hub (started after the commit) gives the tree source the attempt that links the node
        from os_optics_kit.live.hub import LiveHub
        from os_optics_kit.viewer import ViewerSession, resolve_target

        home = ViewerSession(resolve_target(str(project)), poll_interval=60)
        self.addCleanup(home.close)
        hub = LiveHub(channel, home, stream_poll_interval=60)
        self.addCleanup(hub.close)
        hub._plan_locked = lambda: None  # no session builds: only what the hub reads
        hub.poll_once()
        linked = hub.node_attempts(made["node_id"])
        self.assertEqual([(a["attempt_key"], a["design"], Path(a["run_dir"]).resolve()) for a in linked],
                         [(key, B, run.resolve())])

    def test_the_cli_commit_of_a_bound_conversation_is_in_its_conversation_scope(self):
        """The case Codex reported: after B's run, ``node commit beta/project.json --run beta/output -m B`` of a bound
        conversation gave 1 design node and 0 conversation nodes."""
        self.register(B, "Beta")
        project = self.project("beta")
        tf.run_project(project, self.ws / "beta" / "output")
        code, out, err = tf.run_node("commit", "beta/project.json", "--run", "beta/output", "-m", "B", cwd=self.ws,
                                     env=self.env(B, session="conv-b", root="conv-b"), requirement=None)
        self.assertEqual(code, 0, err)
        st.open_store(self.ws, create=True, design=None)
        _base, scoped = self.trees()
        self.assertEqual(shown(scoped.document(scope("design", B))), {B: {out["node_id"]}})
        self.assertEqual(shown(scoped.document(scope("conversation", session="conv-b"))), {B: {out["node_id"]}})
        self.assertEqual(shown(scoped.document(scope("conversation", session="conv-x"))), {})

    def test_an_unbound_commit_records_in_the_workspace_tree_and_an_unattested_one_is_unowned(self):
        self.as_(None, session="conv-u", root="conv-u")
        first = tree.commit(str(self.project("plain")), workspace=self.ws, requirement=None, message="unbound")
        self.as_(None)
        second = tree.commit(str(self.project("plain", 13.0)), workspace=self.ws, message="unattested")
        records = self.records(None)
        self.assertEqual([(r["node"], (r["actor"] or {}).get("root")) for r in records],
                         [(first["node_id"], "conv-u"), (second["node_id"], None)])
        _base, scoped = self.trees()
        self.assertEqual(shown(scoped.document(scope("conversation", session="conv-u"))), {HISTORY: {first["node_id"]}})
        self.assertIn(second["node_id"], shown(scoped.document(scope("workspace")))[HISTORY])


# --------------------------------------------------------------------------------------------- scopes and Inspect

@requires_engine
class ScopeTests(ProvenanceCase):
    def build(self) -> dict:
        """Design A: a baseline by conversation A (a helper of it commits one more), a variant by conversation A2;
        design B (unrelated) by conversation B; design C by conversation B with A's exact Project content; older
        unowned nodes in the workspace's own tree."""
        old = self.legacy()
        for design, title in ((A, "Alpha"), (B, "Beta"), (C, "Gamma")):
            self.register(design, title)
        self.as_(A, session="conv-a", root="conv-a")
        a1 = tree.commit(str(self.project("alpha")), message="A base")["node_id"]
        self.as_(A, session="helper-a", root="conv-a", name="staff-1", preset="staff")
        a2 = tree.commit(str(self.project("alpha", 13.0)), message="A wider")["node_id"]
        self.as_(A, session="conv-a2", root="conv-a2", variant="wide")
        a3 = tree.commit(str(self.project("alpha", 14.0)), parents=[a2], message="A2 variant")["node_id"]
        self.as_(B, session="conv-b", root="conv-b")
        b1 = tree.commit(str(self.project("beta", 20.0)), message="B")["node_id"]
        self.as_(C, session="conv-b", root="conv-b")
        c1 = tree.commit(str(self.project("alpha")), message="A base")["node_id"]  # A's bytes and message, in C
        self.as_(None)
        return {"old": old, "a1": a1, "a2": a2, "a3": a3, "b1": b1, "c1": c1}

    def test_scopes_switch_between_design_conversation_and_workspace(self):
        n = self.build()
        # content-addressed: A's first node and C's are the same id in two trees; only provenance tells them apart
        self.assertEqual(n["a1"], n["c1"])
        _base, scoped = self.trees()
        self.assertEqual(shown(scoped.document(scope("design", A))), {A: {n["a1"], n["a2"], n["a3"]}})
        self.assertEqual(shown(scoped.document(scope("design", B))), {B: {n["b1"]}})
        # conversation A: its own commits and its helper's (the same root), not A2's variant, not C's identical content
        conv_a = scope("conversation", A, session="conv-a")
        self.assertEqual(shown(scoped.document(conv_a)), {A: {n["a1"], n["a2"]}})
        self.assertEqual(shown(scoped.document(scope("conversation", session="conv-a2"))), {A: {n["a3"]}})
        self.assertEqual(shown(scoped.document(scope("conversation", session="conv-b"))),
                         {B: {n["b1"]}, C: {n["c1"]}})
        # a conversation rewound from A (its lineage) sees A's
        self.assertEqual(shown(scoped.document(scope("conversation", session="conv-a3", lineage=["conv-a"]))),
                         {A: {n["a1"], n["a2"]}})
        # the older unowned nodes: in the workspace scope, in nobody's conversation
        workspace = shown(scoped.document(scope("workspace")))
        self.assertEqual(workspace[HISTORY], set(n["old"]))
        self.assertEqual(workspace[C], {n["c1"]})
        for session in ("conv-a", "conv-a2", "conv-b", "conversation-x"):
            doc = scoped.document(scope("conversation", session=session))
            self.assertFalse(set(n["old"]) & set().union(*shown(doc).values()), session)
        self.assertEqual(shown(scoped.document(scope("conversation"))), {})  # no session named: nothing
        # allowed(): the routes refuse another conversation's node
        self.assertTrue(scoped.allowed(conv_a, A, n["a1"]))
        self.assertFalse(scoped.allowed(conv_a, A, n["a3"]))
        self.assertFalse(scoped.allowed(conv_a, C, n["c1"]))
        self.assertFalse(scoped.allowed(conv_a, HISTORY, n["old"][0]))

    def test_a_repeat_by_another_conversation_is_recorded_and_moves_the_fingerprint(self):
        n = self.build()
        _base, scoped = self.trees()
        before = scoped.document(scope("design", A))
        self.as_(A, session="conv-a2", root="conv-a2")
        again = tree.commit(str(self.project("alpha", 13.0)), message="A wider")
        self.as_(None)
        self.assertEqual((again["node_id"], again["created"]), (n["a2"], False))
        after = scoped.document(scope("design", A))
        self.assertNotEqual(before["fingerprint"], after["fingerprint"])
        self.assertEqual(shown(scoped.document(scope("conversation", session="conv-a2"))), {A: {n["a2"], n["a3"]}})

    def test_inspect_names_the_recorded_conversation_or_none(self):
        n = self.build()
        base, scoped = self.trees()
        source_a = scoped.source(A)
        summary = source_a.summary(n["a2"])
        self.assertEqual(summary["conversations"], ["conv-a"])
        node_doc = source_a.node(n["a2"])
        self.assertEqual(node_doc["provenance"]["conversations"], ["conv-a"])
        self.assertEqual([r["actor"]["name"] for r in node_doc["provenance"]["records"]], ["staff-1"])
        envelope = source_a.envelope(source_a.view(n["a2"]), {})
        self.assertEqual(envelope["tree"]["provenance"]["conversations"], ["conv-a"])
        old = base.envelope(base.view(n["old"][0]), {})
        self.assertEqual(old["tree"]["provenance"], {"conversations": [], "records": []})
        self.assertEqual(base.summary(n["old"][0])["conversations"], [])

    def test_reopen_reads_the_same_scopes_in_a_new_process(self):
        n = self.build()
        script = """
import json, sys
from os_optics_kit.viewer.tree_source import Scope, ScopedTrees, TreeSource
base = TreeSource(sys.argv[1], poll_interval=60)
scoped = ScopedTrees(base)
out = {}
for session in ("conv-a", "conv-a2", "conv-b"):
    doc = scoped.document(Scope.from_query({"scope": ["conversation"], "session": [session]}))
    out[session] = {g["store"]: sorted(x["node_id"] for x in g["nodes"]) for g in doc["groups"]}
node = scoped.source(sys.argv[2]).node(sys.argv[3])
out["inspect"] = node["provenance"]["conversations"]
scoped.close(); base.close()
print(json.dumps(out))
"""
        done = tf.run_python(script, self.ws, A, n["a1"], env={k: None for k in ENV_VARS if k.startswith("DSH_")})
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        self.assertEqual(out["conv-a"], {A: sorted([n["a1"], n["a2"]])})
        self.assertEqual(out["conv-a2"], {A: [n["a3"]]})
        self.assertEqual(out["conv-b"], {B: [n["b1"]], C: [n["c1"]]})
        self.assertEqual(out["inspect"], ["conv-a"])



def _port() -> int:
    """A free local port in 41000-41999 (clear of the ranges other services on a shared host use)."""
    import socket

    for port in range(41000, 42000):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise unittest.SkipTest("no free port in 41000-41999")


@requires_engine
def test_inspect_shows_the_recorded_conversation_over_http_and_in_the_browser(tmp_path, monkeypatch):
    """The Inspect page of a node (``/audit?node=<id>@<design>`` with the scope key): its envelope carries the
    node's recorded provenance; the page's details name "this conversation" for the scope's own commit and say "No
    recorded conversation" for an unowned node; a conversation's scope never serves another conversation's node."""
    import urllib.error
    import urllib.request

    from tests import test_viewer_browser as vb

    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    ws = (tmp_path / "ws").resolve()
    case = ProvenanceCase("run")
    case.tmp, case.ws = tmp_path, ws
    ws.mkdir()
    case.register(A, "Alpha")
    for key, value in case.env(A, session="helper-a", root="conv-a", name="staff-1").items():
        monkeypatch.setenv(key, value) if value is not None else monkeypatch.delenv(key, raising=False)
    owned = tree.commit(str(case.project("alpha")), message="A base")["node_id"]
    for key in (*ds.BINDING_ENVS, *ACTOR_VARS):
        monkeypatch.delenv(key, raising=False)
    unowned = tree.commit(str(case.project("plain", 13.0)), workspace=ws, requirement=None,
                          message="unattested")["node_id"]
    with vb._live_server(ws / ".os-optics" / "live", tree=ws, port=_port()) as server:
        def get(path: str) -> tuple[int, dict]:
            try:
                with urllib.request.urlopen(server.url.rstrip("/") + path, timeout=60) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read())

        own_q = f"node={owned}@{A}&scope=conversation&session=conv-a"
        status, env = get(f"/api/snapshot?{own_q}")
        assert status == 200 and env["tree"]["provenance"]["conversations"] == ["conv-a"], env.get("error")
        status, refused = get(f"/api/snapshot?node={owned}@{A}&scope=conversation&session=conv-b")
        assert status == 404 and refused["error"]["code"] == "NOT_IN_SCOPE", refused
        status, env = get(f"/api/snapshot?node={unowned}&scope=workspace")
        assert status == 200 and env["tree"]["provenance"]["conversations"] == [], env.get("error")
        assert [r["actor"] for r in env["tree"]["provenance"]["records"]] == [None]  # recorded, unattested
        status, refused = get(f"/api/snapshot?node={unowned}&scope=conversation&session=conv-a")
        assert status == 404 and refused["error"]["code"] == "NOT_IN_SCOPE", refused

        browser_path = vb._live_browser_path()
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page = browser.new_page(locale="en-US")
                row = "[data-detail=conversation]"
                for query, expected in ((own_q, "this conversation · conv-a · staff-1"),
                                        (f"node={owned}@{A}&scope=design&design={A}",
                                         "another conversation · conv-a · staff-1"),
                                        (f"node={unowned}&scope=workspace", "No recorded conversation")):
                    page.goto(f"{server.url.rstrip('/')}/audit?{query}", wait_until="load")
                    page.wait_for_function(f"() => !!document.querySelector({row!r})", timeout=60000)
                    assert page.text_content(row) == expected, (query, page.text_content(row))
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
