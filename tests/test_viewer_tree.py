"""``os-optics-kit view --tree``: the #137 design tree in both viewer pages (#143, design-tree source).

The shared fixture (``docs/design-tree/fixture``: three branches, 20 nodes) through ``/api/tree/*``; the render sources
of a node in their order (a matching run, hash-verified archived viewer artifacts, a labeled Project preview) and
their fallbacks; ``tree`` events on ``/api/events`` with ``tree_seq`` and the resync cases (rotation, reset); tree
state in ``/api/live/state``; ``/audit?node=<id>``; and that nothing here ever writes the store or moves a ref."""

from __future__ import annotations

import gzip
import hashlib
import http.client
import json
import os
from pathlib import Path
import queue
import shutil
import stat
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from os_optics_kit import tree
from os_optics_kit.live import registry
from os_optics_kit.tree import store as st
from os_optics_kit.live.channel import file_identity
from os_optics_kit.viewer import LocalViewerServer, ViewerSession, resolve_target
from os_optics_kit.viewer import tree_source as ts
from os_optics_kit.viewer.snapshot import TargetSpec
from os_optics_kit.viewer.watcher import ViewerState
from tests.test_live_viewer import _Case
from tests.test_viewer import _http_get_bytes, _http_get_status_json, _SSEClient
from tests.tree_fixtures import ROTATE_ENV, Synthetic, canonical_digest, write_ref
from tests.workflow_fixtures import KIT, ROOT, TempDir, quiet_environment, requires_engine

FIXTURE = ROOT / "docs" / "design-tree" / "fixture"
INDEX = json.loads((ROOT / "docs" / "design-tree" / "fixture-index.json").read_text(encoding="utf-8"))
HOME_PROJECT = ROOT / "cases" / "ideal-lens-focus" / "project.json"
LATENCY_S = 1.0


def _child_env() -> dict[str, str]:
    """This checkout's kit first on the child's path (a child started in another folder)."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), *[p for p in [env.get("PYTHONPATH")] if p]])
    return env


def _id(label: str) -> str:
    return INDEX["nodes"][label]["node_id"]


def _store_digest(workspace: Path) -> dict[str, str]:
    """Every file of the workspace's ``.os-optics`` with its sha256 (a read-only check)."""
    root = Path(workspace) / ".os-optics"
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def _commit_event(store: st.TreeStore, node_id: str, old: str | None, branch: str = "main") -> int:
    """A commit journaled as ``node commit`` journals one (engine-free: the node is already stored)."""
    with store.locked():
        return store.transaction(f"refs/heads/{branch}", old, node_id, {
            "type": "commit", "branch": branch, "old": old, "new": node_id, "node_id": node_id,
            "parents": [old] if old else [], "summary": None, "changes": 0})


def _raw_node(workspace: Path, identity: dict) -> str:
    """A node file written by hand (its id the identity's digest, as the store requires), whatever the identity holds."""
    node_id = canonical_digest(identity)
    path = Path(workspace) / ".os-optics" / "nodes" / f"{node_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": "os-optics-kit.tree.node", "schema_version": 1, "node_id": node_id,
                                "identity": identity, "recorded": {"t": "2026-12-11T00:00:00Z"}}), encoding="utf-8")
    return node_id


def _malformed_identities(good: str) -> dict[str, dict]:
    """Node identities that pass the store's digest check but break the fields the viewer reads: a path-escaping
    artifact sha256, an artifact ext outside the store's rule, a Project without its sha256, fields of the wrong type."""
    project = {"hash": "b" * 64, "sha256": "c" * 64, "size": 10}
    base = {"parents": [good], "project": project, "edit": {"message": "bad", "changes": []}, "metrics": None,
            "artifacts": [], "resources": []}
    art = {"role": "viewer_scene_json", "sha256": "d" * 64, "size": 2, "ext": "json", "name": "scene.json"}
    return {
        "escaping-sha": {**base, "artifacts": [{**art, "sha256": "../../../../" + "d" * 52}]},
        "escaping-ext": {**base, "artifacts": [{**art, "ext": "json/../../../x"}]},
        "no-project-sha": {**base, "project": {"hash": "b" * 64}},
        "project-list": {**base, "project": ["b" * 64]},
        "message-number": {**base, "edit": {"message": 5, "changes": []}},
        "parents-string": {**base, "parents": good},
        # roles reach a response header: CR/LF, non-ASCII or none at all is refused like any other broken field
        "role-crlf": {**base, "artifacts": [{**art, "role": "viewer_scene_json\r\nSet-Cookie: x=1"}]},
        "role-non-ascii": {**base, "artifacts": [{**art, "role": "sc\u00e8ne"}]},
        "role-missing": {**base, "artifacts": [{k: v for k, v in art.items() if k != "role"}]},
    }


def _closed(sub: queue.Queue) -> bool | None:
    """True when the stream got its end (``None``), else None (nothing or only state events)."""
    while True:
        try:
            item = sub.get_nowait()
        except queue.Empty:
            return None
        if item is None:
            return True


def _drain(sub: queue.Queue) -> list[dict]:
    out = []
    while True:
        try:
            item = sub.get_nowait()
        except queue.Empty:
            return out
        if item is not None and item[0] == "tree":
            out.append(item[1])


class TreeReadTests(unittest.TestCase):
    """Engine-free: bounded reads, gzip, archived snapshot shapes, the fixture's state and node pages, events."""

    def test_bounded_read_checks_size_hash_and_limit(self):
        with TempDir() as tmp:
            path = tmp / "a.json"
            path.write_bytes(b"{}" * 10)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(ts.bounded_read(path, limit=100, sha256=digest, size=20), b"{}" * 10)
            for kwargs, code, status in ((dict(limit=19), "ARTIFACT_TOO_LARGE", 413),
                                         (dict(limit=100, sha256="0" * 64), "ARTIFACT_CORRUPT", 422),
                                         (dict(limit=100, size=21), "ARTIFACT_CORRUPT", 422)):
                with self.assertRaises(ts.TreeSourceError) as caught:
                    ts.bounded_read(path, **kwargs)
                self.assertEqual((caught.exception.code, caught.exception.status), (code, status), kwargs)
            with self.assertRaises(ts.TreeSourceError) as caught:
                ts.bounded_read(tmp / "missing.json", limit=100)
            self.assertEqual(caught.exception.code, "ARTIFACT_MISSING")
            # only regular files are read: a folder, and a FIFO (which must never block the reader)
            (tmp / "folder.json").mkdir()
            specials = [tmp / "folder.json"]
            if hasattr(os, "mkfifo"):
                os.mkfifo(tmp / "fifo.json")
                self.assertTrue(stat.S_ISFIFO(os.stat(tmp / "fifo.json").st_mode))
                specials.append(tmp / "fifo.json")
            for special in specials:
                outcome: list = []

                def read(target=special) -> None:
                    try:
                        ts.bounded_read(target, limit=100)
                    except ts.TreeSourceError as exc:
                        outcome.append((exc.code, exc.status))

                reader = threading.Thread(target=read, daemon=True)
                reader.start()
                reader.join(5)
                self.assertFalse(reader.is_alive(), f"{special.name}: the read blocked")
                self.assertEqual(outcome, [("ARTIFACT_UNREADABLE", 422)], special.name)

    def test_gzip_decoding_is_bounded_and_checked(self):
        body = json.dumps({"x": list(range(1000))}).encode()
        packed = gzip.compress(body)
        self.assertEqual(ts.decode(packed, gzip=True), body)
        self.assertEqual(ts.decode(body, gzip=False), body)
        self.assertTrue(ts.gzip_encoded({"ext": "gz", "name": "scene.json.gz"}))
        self.assertFalse(ts.gzip_encoded({"ext": "json", "name": "scene.json"}))
        # a multi-member file (members concatenated) decodes to its members in order, as gzip.decompress does,
        # within the same limit for all members together; a truncated second member is corrupt
        tail = gzip.compress(b"tail")
        self.assertEqual(ts.decode(packed + tail, gzip=True), gzip.decompress(packed + tail))
        self.assertEqual(ts.decode(packed + tail + packed, gzip=True), body + b"tail" + body)
        with mock.patch.object(ts, "_CHUNK", 7):
            self.assertEqual(ts.decode(tail + packed, gzip=True), b"tail" + body)
        for data, limit, code in ((packed + packed, len(body) + 10, "ARTIFACT_TOO_LARGE"),
                                  (packed + tail[:-3], 10 ** 6, "ARTIFACT_CORRUPT"),
                                  (packed + tail + b"\x1f", 10 ** 6, "ARTIFACT_CORRUPT")):
            with self.assertRaises(ts.TreeSourceError) as caught:
                ts.decode(data, gzip=True, limit=limit)
            self.assertEqual(caught.exception.code, code)
        bomb = gzip.compress(b"\0" * (4 * 1024 * 1024))  # a few KB that inflate to 4 MiB
        for data, limit, code in ((bomb, 1024 * 1024, "ARTIFACT_TOO_LARGE"), (packed[:-12], 10 ** 6, "ARTIFACT_CORRUPT"),
                                  (packed + b"junk", 10 ** 6, "ARTIFACT_CORRUPT"), (b"not gzip", 10 ** 6,
                                                                                    "ARTIFACT_CORRUPT")):
            with self.assertRaises(ts.TreeSourceError) as caught:
                ts.decode(data, gzip=True, limit=limit)
            self.assertEqual(caught.exception.code, code)
        # small output chunks: every byte comes out, whatever the chunk boundaries
        with mock.patch.object(ts, "_CHUNK", 7):
            self.assertEqual(ts.decode(packed, gzip=True), body)
            self.assertEqual(ts.decode(bomb, gzip=True, limit=8 * 1024 * 1024), b"\0" * (4 * 1024 * 1024))

        class Inflater:
            """Every input byte consumed by the first call while output is still pending: not a truncated stream."""

            def __init__(self, tail: bytes) -> None:
                self.calls, self.eof, self.unconsumed_tail, self.unused_data, self.tail = 0, False, b"", b"", tail

            def decompress(self, data: bytes, max_length: int) -> bytes:
                self.calls += 1
                if self.calls == 1:
                    return b"ab"
                if self.calls == 2:
                    self.eof = bool(self.tail)
                    return self.tail
                raise AssertionError("called after the end")

        with mock.patch.object(ts.zlib, "decompressobj", lambda **_kw: Inflater(b"cd")):
            self.assertEqual(ts.decode(b"x", gzip=True), b"abcd")
        with mock.patch.object(ts.zlib, "decompressobj", lambda **_kw: Inflater(b"")):
            with self.assertRaises(ts.TreeSourceError) as caught:
                ts.decode(b"x", gzip=True)
            self.assertEqual(caught.exception.code, "ARTIFACT_CORRUPT")

    def test_archived_snapshot_shapes(self):
        snap = {"snapshot_id": "rev-1-x", "scene": {}}
        self.assertIs(ts.snapshot_of(snap), snap)
        self.assertIs(ts.snapshot_of({"schema": "s", "snapshot": snap}), snap)
        self.assertIs(ts.snapshot_of({"snapshot": None, "last_valid_snapshot": snap}), snap)
        for bad in (None, [], {"snapshot": {"snapshot_id": 1}}, {"snapshot_id": "x"}):
            self.assertIsNone(ts.snapshot_of(bad))

    def test_fixture_state_nodes_and_refs(self):
        """The shared fixture: three branches and 20 nodes, pages by commit seq, branch filters; nothing written."""
        before = _store_digest(FIXTURE)
        source = ts.TreeSource(FIXTURE)
        try:
            state = source.state()
            self.assertEqual(state["schema"], ts.TREE_STATE_SCHEMA)
            self.assertEqual((state["tree_seq"], state["node_count"], state["problems"]), (23, 20, []))
            self.assertEqual(state["refs"], INDEX["branch_heads"])
            self.assertEqual({b["name"]: b["nodes"] for b in state["branches"]}, {"main": 8, "cand-a": 9, "cand-b": 9})
            self.assertEqual(state["head"], {"branch": "main", "node_id": INDEX["branch_heads"]["main"],
                                             "detached": False})
            page = source.nodes()
            ids = {n["node_id"] for n in page["nodes"]}
            self.assertEqual(ids, {entry["node_id"] for entry in INDEX["nodes"].values()})
            self.assertEqual(len(page["nodes"]), 20)
            self.assertFalse(page["more"])
            m01 = next(n for n in page["nodes"] if n["node_id"] == _id("m01"))
            self.assertEqual((m01["seq"], m01["commit_branch"], m01["parents"]), (1, "main", []))
            self.assertEqual(sorted(m01["branches"]), ["HEAD", "cand-a", "cand-b", "main"])
            self.assertEqual(m01["links"]["audit"], f"/audit?node={_id('m01')}")
            self.assertIsNone(next(n for n in page["nodes"] if n["node_id"] == _id("m07"))["metrics"])
            self.assertEqual(next(n for n in page["nodes"] if n["node_id"] == _id("m08"))["refs"], ["main", "HEAD"])
            # pages: after_seq and limit, continued by next_after_seq, never twice the same node
            seen, after = [], 0
            while True:
                part = source.nodes(after_seq=after, limit=6)
                seen += [n["node_id"] for n in part["nodes"]]
                self.assertTrue(all(n["seq"] > after for n in part["nodes"]))
                if not part["more"]:
                    break
                after = part["next_after_seq"]
            self.assertEqual(sorted(seen), sorted(ids))
            self.assertEqual(len(seen), 20)
            for branch, labels in (("main", [f"m0{i}" for i in range(1, 9)]),
                                   ("cand-b", ["m01", "m02", "m03", *[f"b0{i}" for i in range(1, 7)]])):
                got = {n["node_id"] for n in source.nodes(branch=branch)["nodes"]}
                self.assertEqual(got, {_id(label) for label in labels}, branch)
            for bad in ("nope", "../main", "HEAD"):
                with self.assertRaises(ts.TreeSourceError) as caught:
                    source.nodes(branch=bad)
                self.assertEqual(caught.exception.code, "BRANCH_NOT_FOUND")
            with self.assertRaises(ts.TreeSourceError) as caught:
                source.read_node("0" * 64)
            self.assertEqual((caught.exception.code, caught.exception.status), ("NODE_NOT_FOUND", 404))
            data, ref = source.artifact(INDEX["nodes"]["m01"] and source.read_node(_id("m01"))["identity"]
                                        ["artifacts"][0]["sha256"])
            self.assertEqual(hashlib.sha256(data).hexdigest(), ref["sha256"])
            with self.assertRaises(ts.TreeSourceError):
                source.artifact("f" * 64)
        finally:
            source.close()
        self.assertEqual(_store_digest(FIXTURE), before)

    def test_journal_changes_rotation_and_reset(self):
        """New events reach subscribers as a contiguous from_seq -> tree_seq chain; a rotation and a journal that
        goes back (reset) ask the client to resync; the state is re-read from the store either way."""
        with TempDir() as tmp:
            syn = Synthetic(tmp)
            ids = syn.chain(6)
            tree.set_ref("main", ids[0], workspace=tmp)
            older = tmp / "older"
            shutil.copytree(tmp / ".os-optics", older)
            source = ts.TreeSource(tmp, poll_interval=60)
            sub: queue.Queue = queue.Queue()
            source.subscribe(sub)
            try:
                self.assertEqual(source.tree_seq, 1)
                tree.set_ref("main", ids[1], workspace=tmp)
                tree.set_ref("main", ids[2], workspace=tmp)
                source.poll_once()
                message, refs_resync = _drain(sub)
                # the nodes the ref moved to were added by no commit: nodes?after_seq= would miss them -> resync
                self.assertEqual((refs_resync["kind"], refs_resync["reason"], refs_resync["tree_seq"]),
                                 ("resync", "refs", 3))
                self.assertEqual((message["kind"], message["from_seq"], message["tree_seq"]), ("events", 1, 3))
                self.assertEqual([e["seq"] for e in message["events"]], [2, 3])
                self.assertEqual(message["refs"], {"main": ids[2]})
                listed = source.nodes(after_seq=0)["nodes"]  # ref events add no commit seq: listed first, seq None
                self.assertEqual([(n["node_id"], n["seq"]) for n in listed], [(i, None) for i in ids[:3]])
                self.assertEqual(source.nodes(after_seq=1)["nodes"], [])
                self.assertEqual(source.state()["node_count"], 3)
                os.environ[ROTATE_ENV] = "64"
                try:
                    tree.set_ref("main", ids[3], workspace=tmp)
                    tree.set_ref("main", ids[4], workspace=tmp)
                finally:
                    os.environ.pop(ROTATE_ENV, None)
                source.poll_once()
                got = _drain(sub)
                self.assertEqual([m["kind"] for m in got], ["events", "resync"])
                self.assertEqual((got[0]["from_seq"], got[0]["tree_seq"]), (3, 5))
                self.assertEqual((got[1]["reason"], got[1]["tree_seq"]), ("rotation", 5))
                self.assertGreater(source.state()["rotated_segments"], 0)
                source.poll_once()
                self.assertEqual(_drain(sub), [])  # nothing new: nothing sent
                # a journal that goes back (a workspace restored from an older copy): resync from the state
                shutil.rmtree(tmp / ".os-optics")
                shutil.copytree(older, tmp / ".os-optics")
                source.poll_once()
                (reset,) = _drain(sub)
                self.assertEqual(reset["kind"], "resync")
                self.assertEqual(reset["reason"], "reset")
                self.assertEqual(reset["tree_seq"], source.state()["tree_seq"])
                self.assertEqual((reset["tree_seq"], source.state()["refs"]), (1, {"main": ids[0]}))
                self.assertEqual(source.hello()["tree_seq"], reset["tree_seq"])
            finally:
                source.close()
            self.assertIsNone(sub.get_nowait())  # closing ends the subscribers' streams

    def test_nodes_reachable_again_seq_gaps_and_unknown_types(self):
        """A branch moved back and then forward to its old tip: the nodes reachable again reach the client (a
        ``refs`` resync, then the full re-read lists each once); a commit alone needs none; an event type this viewer
        does not know is no gap; a seq gap is a ``gap`` resync."""
        with TempDir() as tmp:
            syn = Synthetic(tmp)
            ids = syn.chain(4)
            store = st.open_store(tmp)
            for index in range(3):
                _commit_event(store, ids[index], ids[index - 1] if index else None)
            source = ts.TreeSource(tmp, poll_interval=60)
            self.addCleanup(source.close)
            sub: queue.Queue = queue.Queue()
            source.subscribe(sub)
            self.assertEqual((source.tree_seq, source.state()["node_count"]), (3, 3))

            tree.set_ref("main", ids[0], workspace=tmp)  # back: fewer nodes reachable, the events say enough
            source.poll_once()
            (back,) = _drain(sub)
            self.assertEqual((back["kind"], back["from_seq"], back["tree_seq"], back["refs"]),
                             ("events", 3, 4, {"main": ids[0]}))
            self.assertEqual(source.state()["node_count"], 1)

            tree.set_ref("main", ids[2], workspace=tmp)  # forward to the old tip: ids[1] and ids[2] are back
            source.poll_once()
            forward, resync = _drain(sub)
            self.assertEqual((forward["kind"], forward["from_seq"], forward["tree_seq"]), ("events", 4, 5))
            self.assertEqual((resync["kind"], resync["reason"], resync["tree_seq"]), ("resync", "refs", 5))
            self.assertEqual(source.nodes(after_seq=4)["nodes"], [])  # what an incremental read would have seen
            full = [(n["node_id"], n["seq"]) for n in source.nodes()["nodes"]]
            self.assertEqual(full, [(ids[0], 1), (ids[1], 2), (ids[2], 3)])

            _commit_event(store, ids[3], ids[2])  # a commit adds its own node: no resync
            source.poll_once()
            (commit,) = _drain(sub)
            self.assertEqual((commit["kind"], commit["from_seq"], commit["tree_seq"]), ("events", 5, 6))
            self.assertEqual([n["node_id"] for n in source.nodes(after_seq=5)["nodes"]], [ids[3]])

            with store.locked():
                store.append_event({"type": "future.kind"})  # skipped by the reader: still contiguous
            source.poll_once()
            (unknown,) = _drain(sub)
            self.assertEqual((unknown["kind"], unknown["from_seq"], unknown["tree_seq"], unknown["events"]),
                             ("events", 6, 7, []))

            with store.locked():  # seq 8 never written: a gap the client cannot follow
                store._append(store.event(store.last_seq() + 2, {"type": "ui.layout"}))
            source.poll_once()
            gapped, gap = _drain(sub)
            self.assertEqual((gapped["kind"], gapped["from_seq"], gapped["tree_seq"]), ("events", 7, 9))
            self.assertEqual((gap["kind"], gap["reason"], gap["tree_seq"]), ("resync", "gap", 9))
            source.poll_once()
            self.assertEqual(_drain(sub), [])

    def test_unsequenced_nodes_are_paged(self):
        """``limit`` holds for nodes no commit added too: ``next_offset`` pages them, then ``next_after_seq``."""
        with TempDir() as tmp:
            syn = Synthetic(tmp)
            ids = syn.chain(5)
            tree.set_ref("main", ids[2], workspace=tmp)  # seq 1: ids[0..2] reachable, no commit names them
            store = st.open_store(tmp)
            _commit_event(store, ids[3], ids[2])  # seq 2
            _commit_event(store, ids[4], ids[3])  # seq 3
            source = ts.TreeSource(tmp, poll_interval=60)
            self.addCleanup(source.close)
            pages, after, offset = [], 0, 0
            while True:
                page = source.nodes(after_seq=after, offset=offset, limit=2)
                pages.append(([n["node_id"] for n in page["nodes"]], page["more"], page["next_after_seq"],
                              page["next_offset"]))
                if not page["more"]:
                    break
                after, offset = page["next_after_seq"], page["next_offset"]
            self.assertEqual(pages, [([ids[0], ids[1]], True, 0, 2), ([ids[2], ids[3]], True, 2, 0),
                                     ([ids[4]], False, 3, 0)])
            self.assertEqual(len(source.nodes(limit=1)["nodes"]), 1)

    def test_a_commit_during_the_full_reload_is_sequenced(self):
        """A commit that lands while the source reads the store from scratch: the seq is the last event read, so the
        next poll reads that commit and the node gets its seq (never past it, leaving the node unsequenced)."""
        with TempDir() as tmp:
            syn = Synthetic(tmp)
            ids = syn.chain(3)
            store = st.open_store(tmp)
            _commit_event(store, ids[0], None)
            source = ts.TreeSource(tmp, poll_interval=60)
            self.addCleanup(source.close)
            sub: queue.Queue = queue.Queue()
            source.subscribe(sub)
            real_read = source.read_journal
            landed: list[str] = []

            def read_then_commit(after_seq: int):
                found = real_read(after_seq)
                if after_seq == 0 and not landed:  # the full reload's read: a commit lands right after it
                    landed.append(ids[1])
                    _commit_event(store, ids[1], ids[0])
                return found

            with mock.patch.object(source, "read_journal", read_then_commit), \
                    mock.patch.object(source.store, "last_seq", side_effect=AssertionError("seq from the events read")):
                source._reload()
            self.assertEqual(landed, [ids[1]])
            self.assertEqual(source.tree_seq, 1)  # not 2: that event was not read
            source.poll_once()
            (event,) = _drain(sub)
            self.assertEqual((event["kind"], event["from_seq"], event["tree_seq"]), ("events", 1, 2))
            listed = {n["node_id"]: n["seq"] for n in source.nodes()["nodes"]}
            self.assertEqual(listed, {ids[0]: 1, ids[1]: 2})
            self.assertEqual([n["node_id"] for n in source.nodes(after_seq=1)["nodes"]], [ids[1]])

    def test_views_an_open_page_follows_are_never_evicted(self):
        """``node_views`` is a soft limit: only views no SSE stream follows are evicted (least recently used first),
        so more open ``/audit?node=`` pages than the limit keep their streams and a detail fetch evicts none of
        them; once a page closes, its view may go."""
        with TempDir() as tmp:
            syn = Synthetic(tmp)
            ids = syn.chain(5)
            tree.set_ref("main", ids[-1], workspace=tmp)
            source = ts.TreeSource(tmp, poll_interval=60, node_views=2)
            self.addCleanup(source.close)

            def resolve(node_id, node, key, candidates):
                return ts.NodeView(node_id, "preview", ViewerState(), key=key, label="test", candidates=candidates)

            with mock.patch.object(source, "_resolve", resolve):
                views, subs = [], []
                for node_id in ids[:3]:  # three pages open, one after another, limit two
                    views.append(source.view(node_id))
                    subs.append(views[-1].state.subscribe())
                for _round in range(3):  # detail fetches of every node: no view a page follows is ever closed
                    for node_id in ids:
                        source.view(node_id)
                self.assertFalse(any(view.closed for view in views))
                self.assertTrue(all(_closed(sub) is None for sub in subs))
                self.assertTrue(all(source.find_view(node_id) is view for node_id, view in zip(ids, views)))
                self.assertEqual(len(source._views), 4)  # the three followed and the one fetched last
                self.assertIsNone(source.find_view(ids[3]))  # an unfollowed view still goes
                for view, sub in zip(views, subs):
                    view.state.unsubscribe(sub)
                source.view(ids[3])  # nobody follows them now: back to the limit, least recently used first
                self.assertEqual(set(source._views), {ids[3], ids[4]})
                self.assertTrue(all(view.closed for view in views))

    def test_artifact_index_follows_the_node_ids(self):
        """The artifact index is rebuilt when the set of nodes changes, even at the same node count."""
        with TempDir() as tmp:
            syn = Synthetic(tmp)
            (root,) = syn.chain(1)
            first = syn.artifact(b"first", name="first.txt")
            second = syn.artifact(b"second", name="second.txt")
            one = syn.node("one", [root], artifacts=[first])
            tree.set_ref("main", one, workspace=tmp)
            source = ts.TreeSource(tmp, poll_interval=60)
            self.addCleanup(source.close)
            self.assertEqual(source.artifact(first["sha256"])[0], b"first")
            with self.assertRaises(ts.TreeSourceError):
                source.artifact(second["sha256"])
            # the same count of nodes, another set: node one replaced by node two
            (Path(tmp) / ".os-optics" / "nodes" / f"{one}.json").unlink()
            two = syn.node("two", [root], artifacts=[second])
            self.assertEqual(len(st.open_store(tmp).node_ids()), 2)
            self.assertEqual(source.artifact(second["sha256"])[0], b"second")
            with self.assertRaises(ts.TreeSourceError):
                source.artifact(first["sha256"])
            self.assertNotEqual(one, two)

    def test_an_artifact_is_served_before_a_big_tree_was_read(self):
        """While a big tree's node files wait for the background reader, an artifact request reads and checks the node
        that names it and no other. An artifact that no node names stays refused, also when a node's text holds its
        hash, and so does one named only by a damaged node."""
        with TempDir() as tmp:
            syn = Synthetic(tmp)
            named = [syn.artifact(f"artifact {i}".encode(), name=f"{i}.txt") for i in range(12)]
            unnamed = syn.artifact(b"no node names this", name="unnamed.txt")
            mentioned = syn.artifact(b"a message mentions this", name="mentioned.txt")
            lost = syn.artifact(b"a damaged node names this", name="lost.txt")
            store, parent, ids = st.open_store(tmp), None, []
            for index, ref in enumerate(named):
                node_id = syn.node(f"n{index}", [parent] if parent else [], artifacts=[ref],
                                   message=f"see {mentioned['sha256']}" if index == 5 else None)
                _commit_event(store, node_id, parent)
                parent = node_id
                ids.append(node_id)
            damaged = Path(tmp) / ".os-optics" / "nodes" / f"{syn.node('damaged', ids[:1], artifacts=[lost])}.json"
            damaged.write_text(damaged.read_text(encoding="utf-8").replace("damaged", "changed"), encoding="utf-8")
            with mock.patch.object(ts, "LAZY_NODES", 4), mock.patch.object(ts.TreeSource, "_read_pending"):
                source = ts.TreeSource(tmp, poll_interval=60)
                self.addCleanup(source.close)
                self.assertEqual(source.pending_nodes(), 12)
                data, ref = source.artifact(named[7]["sha256"])
                self.assertEqual((data, ref["name"]), (b"artifact 7", "7.txt"))
                self.assertEqual(source.artifact(named[7]["sha256"])[0], b"artifact 7")
                self.assertEqual(source.pending_nodes(), 11)
                self.assertEqual(source.artifact(named[0]["sha256"])[0], b"artifact 0")
                self.assertEqual(source.pending_nodes(), 10)
                # a client that read the node: no other node file is opened
                source.read_node(ids[3])
                with mock.patch.object(source.store, "_read", side_effect=AssertionError("a node file was read")):
                    self.assertEqual(source.artifact(named[3]["sha256"])[0], b"artifact 3")
                for ref in (unnamed, mentioned, lost, {"sha256": "f" * 64}):
                    with self.assertRaises(ts.TreeSourceError) as caught:
                        source.artifact(ref["sha256"])
                    self.assertEqual((caught.exception.code, caught.exception.status), ("ARTIFACT_NOT_FOUND", 404), ref)

    def test_a_temporary_folder_exists_only_from_the_first_preview_to_the_end(self):
        """A viewer that is killed cannot remove its folder, so one that shows no preview has none."""
        made: list[Path] = []
        real = ts._tempdir.mkdtemp

        def mkdtemp(*args, **kwargs):
            made.append(Path(real(*args, **kwargs)))
            return str(made[-1])

        with mock.patch.object(ts._tempdir, "mkdtemp", mkdtemp):
            source = ts.TreeSource(FIXTURE, poll_interval=60)
            self.addCleanup(source.close)
            source.nodes()
            self.assertEqual(made, [])
            view = source.view(_id("m02"))
            self.assertEqual(view.render()["source"], "preview")
            root, folder = made
            self.assertEqual(folder.resolve().parent, root.resolve())
            owner = json.loads((root / ts.PREVIEW_OWNER).read_text(encoding="utf-8"))  # whose it is (sweep_previews)
            self.assertEqual(owner["pid"], os.getpid())
            self.assertFalse(ts._owner_ended(owner))
            source.close()
            self.assertFalse(root.exists())
            with self.assertRaises(ts.TreeSourceError) as caught:
                source._preview_folder(_id("m02"))
            self.assertEqual((caught.exception.code, len(made)), ("VIEWER_CLOSING", 2))

    def test_the_preview_folders_of_viewers_that_ended_are_swept(self):
        """kit#197 item 6: a Viewer ended without its close() (TerminateProcess, SIGKILL) leaves its folder for the next
        tree Viewer to remove; a running Viewer's, another machine's or process namespace's (a container sharing the
        temporary folder and host name) and an unrelated folder stay, and an older Kit's folder (no owner record, or
        one that names no namespace) goes only when it has not changed for a week."""
        ended = subprocess.Popen([sys.executable, "-c", "pass"])
        ended.wait(timeout=30)
        with TempDir() as tmp:
            def folder(name: str, owner: dict | None = None, age: float = 0.0) -> Path:
                path = tmp / name
                (path / "abc-1").mkdir(parents=True)
                if owner is not None:
                    (path / ts.PREVIEW_OWNER).write_text(json.dumps(owner), encoding="utf-8")
                stamp = time.time() - age
                for item in (path / "abc-1", *( [path / ts.PREVIEW_OWNER] if owner is not None else []), path):
                    os.utime(item, (stamp, stamp))
                return path

            host = ts.socket.gethostname()
            here = ts._preview_owner()
            space = here.get("process_namespace")
            dead = folder(ts.PREVIEW_PREFIX + "dead", {"pid": ended.pid, "started": None, "host": host,
                                                       "process_namespace": space})
            # another container's (same host name, same temporary folder): its ids are not this one's
            neighbour = folder(ts.PREVIEW_PREFIX + "neighbour", {"pid": ended.pid, "started": None, "host": host,
                                                                 "process_namespace": f"{space}-other"})
            # a record of an earlier build of this Kit, which named no namespace: judged by its age
            unnamed = {"pid": ended.pid, "started": None, "host": host}
            unnamed_old = folder(ts.PREVIEW_PREFIX + "unnamed-old", unnamed, age=ts.LEGACY_PREVIEW_AGE_S + 60)
            unnamed_fresh = folder(ts.PREVIEW_PREFIX + "unnamed-fresh", unnamed, age=60)
            # an idle older-Kit Viewer that still runs keeps its folder, however old (its id is known and running)
            idle = folder(ts.PREVIEW_PREFIX + "idle", {k: v for k, v in here.items() if k != "process_namespace"},
                          age=ts.LEGACY_PREVIEW_AGE_S + 60)
            # a namespace this Kit could not read (no /proc): null, judged as an older Kit's (age, process gone)
            null_old = folder(ts.PREVIEW_PREFIX + "null-old", {**unnamed, "process_namespace": None},
                              age=ts.LEGACY_PREVIEW_AGE_S + 60)
            null_running = folder(ts.PREVIEW_PREFIX + "null-running", {**here, "process_namespace": None},
                                  age=ts.LEGACY_PREVIEW_AGE_S + 60)
            reused = folder(ts.PREVIEW_PREFIX + "reused", {**here, "started": -1})  # this id, another process
            live = folder(ts.PREVIEW_PREFIX + "live", here)
            remote = folder(ts.PREVIEW_PREFIX + "remote", {"pid": ended.pid, "started": None, "host": host + "-x"},
                            age=30 * 86400)
            old = folder(ts.PREVIEW_PREFIX + "old", age=ts.LEGACY_PREVIEW_AGE_S + 60)
            fresh = folder(ts.PREVIEW_PREFIX + "fresh", age=60)
            other = folder("someone-else-old", age=30 * 86400)
            broken = folder(ts.PREVIEW_PREFIX + "broken")
            (broken / ts.PREVIEW_OWNER).write_text("{", encoding="utf-8")
            removed = ts.sweep_previews(tmp)
            gone = ({dead, old, unnamed_old, null_old} if space is not None else {old, unnamed_old, null_old}) \
                | ({reused} if here["started"] is not None and space is not None else set())
            self.assertEqual(set(removed), gone)
            for path in (dead, neighbour, unnamed_old, unnamed_fresh, idle, null_old, null_running, reused, live, remote,
                         old, fresh, other, broken):
                self.assertEqual(path.exists(), path not in gone, path.name)
            self.assertEqual(ts.sweep_previews(tmp / "missing"), [])

    def test_an_unknown_namespace_is_left_out_of_the_owner_record(self):
        """Failed before: without /proc the record said ``"process_namespace": null`` and its folder was never swept."""
        with mock.patch("os_optics_kit.live.registry.process_namespace", return_value=None):
            owner = ts._preview_owner()
        self.assertNotIn("process_namespace", owner)
        self.assertEqual(owner["pid"], os.getpid())

    def test_a_killed_viewer_leaves_its_preview_folder_to_the_next_one(self):
        """kit#197 item 6, end to end: a process ended by TerminateProcess (SIGKILL elsewhere) after it showed a
        preview; the next tree Viewer to start removes the folder."""
        code = ("import sys, time\nfrom os_optics_kit.viewer import tree_source as ts\n"
                "source = ts.TreeSource(sys.argv[1], poll_interval=60)\nsource.view(sys.argv[2])\n"
                "print(source._temp_root, flush=True)\ntime.sleep(120)\n")
        env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "tools"), os.environ.get("PYTHONPATH", "")])}
        proc = subprocess.Popen([sys.executable, "-c", code, str(FIXTURE), _id("m02")], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=env)
        try:
            line = proc.stdout.readline().strip() if proc.stdout else ""
            if not line:
                proc.kill()
                self.fail(proc.communicate(timeout=30)[1])
            root = Path(line)
            self.assertTrue((root / ts.PREVIEW_OWNER).is_file())
            self.assertNotIn(root, ts.sweep_previews(root.parent))  # running: kept
            self.assertTrue(root.is_dir())
        finally:
            proc.kill()
            proc.communicate(timeout=30)
        deadline = time.monotonic() + 15
        while root.exists() and time.monotonic() < deadline:  # the process may take a moment to be gone
            ts.sweep_previews(root.parent)
            time.sleep(0.1)
        self.assertFalse(root.exists())

    def test_malformed_nodes_are_refused_before_any_path_is_built(self):
        """Nodes whose identity passes the digest check but breaks the fields read here: TREE_OBJECT_CORRUPT (422),
        left out of ``nodes``, never a path outside the store; archived decodes run one at a time."""
        with TempDir() as tmp:
            syn = Synthetic(tmp)
            (good,) = syn.chain(1)
            tree.set_ref("main", good, workspace=tmp)
            bad = {label: _raw_node(tmp, identity) for label, identity in _malformed_identities(good).items()}
            for label, node_id in bad.items():
                write_ref(tmp, label, node_id)
            # A Windows CRLF would make the ref itself corrupt before the viewer reaches the malformed node.
            self.assertEqual(st.open_store(tmp).branches(), {"main": good, **bad})
            source = ts.TreeSource(tmp, poll_interval=60)
            self.addCleanup(source.close)
            self.assertEqual([n["node_id"] for n in source.nodes()["nodes"]], [good])
            problems = source.state()["problems"]
            for label, node_id in bad.items():
                self.assertIn(f"TREE_OBJECT_CORRUPT: {node_id}", problems, label)
                with self.assertRaises(ts.TreeSourceError) as caught:
                    source.read_node(node_id)
                self.assertEqual((caught.exception.code, caught.exception.status), ("TREE_OBJECT_CORRUPT", 422),
                                 label)
                with self.assertRaises(ts.TreeSourceError):
                    source.view(node_id)
            # the archived reader on such a document as given (not through read_node): no path is built from it
            escaping = _malformed_identities(good)
            for label in ("escaping-sha", "escaping-ext"):
                doc = {"identity": {**escaping[label], "artifacts": [
                    {**escaping[label]["artifacts"][0], "role": role} for role in ("viewer_scene_json",
                                                                                   "viewer_snapshot_json")]}}
                self.assertEqual(source.archived_documents(doc), "TREE_OBJECT_CORRUPT", label)
            with self.assertRaises(ts.TreeSourceError):
                source.artifact("d" * 64)  # only a corrupt node names it: not served
            # one archived decode at a time
            scene = syn.artifact(b'{"identity": {}}', role="viewer_scene_json", ext="json", name="scene.json")
            snap = syn.artifact(b"{}", role="viewer_snapshot_json", ext="json", name="snapshot.json")
            archived = syn.node("archived", [good], artifacts=[scene, snap])
            node = source.read_node(archived)
            done: list = []
            with ts._DECODE_LOCK:
                worker = threading.Thread(target=lambda: done.append(source.archived_documents(node)), daemon=True)
                worker.start()
                worker.join(0.5)
                self.assertTrue(worker.is_alive())  # waits for the decode in progress
            worker.join(10)
            self.assertEqual(done, ["ARCHIVE_INVALID"])


def _run_engine(project: Path, run_dir: Path) -> Path:
    from os_optics.local import json_api

    reply = json_api.run_project(str(project), output_dir=str(run_dir))
    assert reply.get("ok"), reply
    return run_dir


def _attempt(run_dir: Path, key: str = "case/1", finished_t: float | None = None) -> dict:
    """A linked attempt as ``LiveHub.node_attempts`` gives it: ended, its end naming the run's manifest."""
    data = (run_dir / "project.json").read_bytes()
    return {"attempt_key": key, "status": "finished", "result_state": "verified", "run_dir": run_dir.as_posix(),
            "end": {"run_manifest": file_identity(run_dir / "manifest.json"), "input_binding": "exact",
                    "exit_code": 0}, "finished_t": finished_t or time.time(),
            "bound_sha256": hashlib.sha256(data).hexdigest(), "bound_document": registry.document_digest(data)}


def build_viewer_workspace(tmp: Path) -> dict:
    """A copy of the shared fixture in ``tmp / "ws"`` with one more branch, ``viewer``: the main head's Project
    committed with its run (``run_dir``) and the run's archived viewer artifacts (scene plain, snapshot
    gzip-compressed); and ``bad-archive``: m01's Project with those same artifacts (they state another Project).
    Returns ``ws``, ``node``, ``bad``, ``run_dir``, ``other_run`` (a run of m01) and ``scene_hash``. Needs the Engine."""
    tmp = Path(tmp)
    ws = tmp / "ws"
    shutil.copytree(FIXTURE, ws)
    project = tmp / "m08" / "project.json"
    tree.checkout("main", project, move_head=False, workspace=ws)
    run_dir = _run_engine(project, tmp / "run")
    session = ViewerSession(TargetSpec(kind="project", input_path=run_dir / "project.json",
                                       project_path=run_dir / "project.json", run_dir=run_dir))
    try:
        built = session.load_initial()
        envelope = session.state.envelope({})
    finally:
        session.close()
    assert built.snapshot["result_mode"] == "computed_run", built.snapshot["result_mode"]
    (tmp / "scene.json").write_text(json.dumps(built.scene_document), encoding="utf-8")
    (tmp / "snapshot.json.gz").write_bytes(gzip.compress(json.dumps(envelope).encode("utf-8")))
    artifacts = [("viewer_scene_json", tmp / "scene.json"), ("viewer_snapshot_json", tmp / "snapshot.json.gz")]
    node = tree.commit(project, workspace=ws, branch="viewer", parents=["main"], run=run_dir,
                       message="main head with archived viewer evidence", artifacts=artifacts)["node_id"]
    m01 = tmp / "m01" / "project.json"
    tree.checkout(_id("m01"), m01, move_head=False, workspace=ws)
    bad = tree.commit(m01, workspace=ws, branch="bad-archive", parents=[_id("m01")],
                      message="m01 with another Project's viewer evidence", artifacts=artifacts)["node_id"]
    return {"ws": ws, "node": node, "bad": bad, "run_dir": run_dir, "other_run": _run_engine(m01, tmp / "run-m01"),
            "scene_hash": built.scene_document["identity"]["scene_content_hash"]}


@requires_engine
class TreeViewerTests(unittest.TestCase):
    """The workspace of ``build_viewer_workspace``."""

    @classmethod
    def setUpClass(cls):
        quiet_environment()
        cls._tmp = TempDir()
        cls.tmp = cls._tmp.__enter__()
        built = build_viewer_workspace(cls.tmp)
        cls.ws, cls.node, cls.bad = built["ws"], built["node"], built["bad"]
        cls.run_dir, cls.other_run, cls.scene_hash = built["run_dir"], built["other_run"], built["scene_hash"]

    @classmethod
    def tearDownClass(cls):
        cls._tmp.__exit__(None, None, None)

    def _source(self, workspace: Path, attempts: dict[str, list[dict]] | None = None) -> ts.TreeSource:
        found = attempts if attempts is not None else {}
        source = ts.TreeSource(workspace, attempts=lambda node_id: list(found.get(node_id, [])))
        self.addCleanup(source.close)
        return source

    def _copy(self) -> Path:
        dst = Path(self.tmp) / f"ws-{time.monotonic_ns()}"
        shutil.copytree(self.ws, dst)
        return dst

    def test_render_sources_in_order_with_fallbacks(self):
        """A matching run is computed evidence; a removed, replaced or mismatched run falls back to the verified
        archive; an archive of another Project, a corrupt archive or no archive falls back to the labeled preview."""
        run_copy = Path(self.tmp) / "run-copy"
        shutil.copytree(self.run_dir, run_copy)
        links = {self.node: [_attempt(run_copy)]}
        source = self._source(self.ws, links)

        view = source.view(self.node)
        render = view.render()
        self.assertEqual((render["source"], render["result_mode"], render["status"]), ("run", "computed_run", "ok"))
        self.assertEqual(render["run_dir"], run_copy.as_posix())
        self.assertIs(source.view(self.node), view)  # pinned while it holds
        snap = view.snapshot()
        self.assertEqual(snap["identity"]["project_hash"], source.read_node(self.node)["identity"]["project"]["hash"])
        self.assertEqual(snap["scene"]["scene_content_hash"], self.scene_hash)

        # replaced: another run written into the directory (a new manifest) -> the archive
        shutil.rmtree(run_copy)
        shutil.copytree(self.other_run, run_copy)
        self.assertTrue(view.stale())
        archived = source.view(self.node)
        self.assertTrue(view.closed)
        render = archived.render()
        self.assertEqual(render["source"], "archived")
        self.assertEqual([t["code"] for t in render["tried"]], ["RUN_NOT_BOUND"])
        snap = archived.snapshot()
        self.assertEqual(snap["snapshot_id"], f"tree-{self.node[:16]}-{snap['source']['tree_node']['snapshot_sha256'][:12]}")
        self.assertEqual(snap["scene"]["engine_view_url"], f"/engine-view/{snap['snapshot_id']}/")
        self.assertEqual(snap["scene"]["scene_content_hash"], self.scene_hash)
        self.assertIn("TREE_ARCHIVED_EVIDENCE", [n["code"] for n in snap["notices"]])
        built = source.find_cached(snap["snapshot_id"])
        self.assertEqual(built.scene_document["identity"]["scene_content_hash"], self.scene_hash)

        # a run of another Project that its attempt does own (bound): the run is not the node's -> the archive
        links[self.node] = [_attempt(run_copy)]
        render = source.view(self.node).render()
        self.assertEqual(render["source"], "archived")
        self.assertEqual([t["code"] for t in render["tried"]], ["RUN_REPLACED"])

        # removed
        shutil.rmtree(run_copy)
        self.assertEqual(source.view(self.node).render()["source"], "archived")

        # an archive stating another Project; a node with a Project only (m07: no metrics, no evidence)
        for node_id, code in ((self.bad, "ARCHIVE_PROJECT_MISMATCH"), (_id("m07"), "NO_ARCHIVED_VIEW")):
            preview = source.view(node_id)
            render = preview.render()
            self.assertEqual((render["source"], render["result_mode"]), ("preview", "geometry_preview"), node_id)
            self.assertEqual([t["code"] for t in render["tried"]], ["NO_LINKED_RUN", code])
            envelope = source.envelope(preview, {})
            self.assertIn("TREE_GEOMETRY_PREVIEW", [n["code"] for n in envelope["snapshot"]["notices"]])
            self.assertEqual(envelope["tree"]["render"]["label"], "Project geometry preview (not a computed result)")
            self.assertFalse(envelope["snapshot"]["is_computed_result"])

        # a corrupt archived artifact is never used
        ws = self._copy()
        node = source.read_node(self.node)
        ref = next(r for r in node["identity"]["artifacts"] if r["role"] == "viewer_snapshot_json")
        path = ws / ".os-optics" / "artifacts" / ref["sha256"][:2] / f"{ref['sha256']}.{ref['ext']}"
        self.assertEqual(ref["ext"], "gz")
        data = bytearray(path.read_bytes())
        data[len(data) // 2] ^= 0xFF
        path.write_bytes(bytes(data))
        render = self._source(ws).view(self.node).render()
        self.assertEqual((render["source"], [t["code"] for t in render["tried"]]),
                         ("preview", ["NO_LINKED_RUN", "ARTIFACT_CORRUPT"]))

    def test_poller_drops_views_and_a_linked_end_upgrades_to_the_run(self):
        """The poller only drops views that no longer hold (it never builds one, nor waits on the build lock); an
        archived view becomes the run once a linked attempt ends, and a replaced run falls back again."""
        run_copy = Path(self.tmp) / f"run-upgrade-{time.monotonic_ns()}"
        shutil.copytree(self.run_dir, run_copy)
        links: dict[str, list[dict]] = {}
        source = self._source(self.ws, links)
        archived = source.view(self.node)
        self.assertEqual(archived.render()["source"], "archived")
        source._check_views()
        self.assertIs(source.find_view(self.node), archived)  # nothing changed: kept

        links[self.node] = [_attempt(run_copy)]  # a linked attempt ended
        checker = threading.Thread(target=source._check_views, daemon=True)
        with source._build_lock:  # a long build elsewhere does not hold the poller back
            checker.start()
            checker.join(5)
            self.assertFalse(checker.is_alive())
        self.assertTrue(archived.closed)
        self.assertIsNone(source.find_view(self.node))  # dropped, not rebuilt
        upgraded = source.view(self.node)
        self.assertEqual(upgraded.render()["source"], "run")

        shutil.rmtree(run_copy)
        shutil.copytree(self.other_run, run_copy)
        source._check_views()
        self.assertTrue(upgraded.closed)
        self.assertIsNone(source.find_view(self.node))
        self.assertEqual(source.view(self.node).render()["source"], "archived")

    def test_without_tree_node_links_are_refused(self):
        """A viewer started without ``--tree``: ``/audit?node=``, ``?node=`` on the classic page's reads and
        ``/api/tree/*`` are 404 TREE_NOT_ENABLED, never the home session; the ordinary routes are unchanged."""
        channel = Path(self.tmp) / f"channel-plain-{time.monotonic_ns()}"
        with ViewerSession(resolve_target(HOME_PROJECT), poll_interval=0.2) as session:
            session.load_initial()
            for live in (None, channel):
                with LocalViewerServer(session, port=0, live_channel=live) as server:
                    for path in (f"audit?node={self.node}", f"api/snapshot?node={self.node}", "api/snapshot?node=",
                                 f"api/events?node={self.node}", "api/tree/state", f"api/tree/node/{self.node}"):
                        status, body, _ = _http_get_status_json(server.url + path)
                        self.assertEqual((status, body["error"]["code"]), (404, "TREE_NOT_ENABLED"), (live, path))
                    status, envelope, _ = _http_get_status_json(server.url + "api/snapshot")
                    self.assertEqual(status, 200)
                    self.assertNotIn("tree", envelope)

    def test_malformed_node_over_http(self):
        """A node that breaks the fields the viewer reads is 422 TREE_OBJECT_CORRUPT on every route that names it;
        the connection stays answered and the other nodes are listed."""
        ws = self._copy()
        bad = {label: _raw_node(ws, identity) for label, identity in _malformed_identities(_id("m01")).items()}
        for label, node_id in bad.items():
            write_ref(ws, label, node_id)
        with ViewerSession(resolve_target(HOME_PROJECT), poll_interval=0.2) as session:
            session.load_initial()
            with LocalViewerServer(session, port=0, tree=ws) as server:
                for label, node_id in bad.items():
                    for path in (f"api/tree/node/{node_id}", f"api/tree/node/{node_id}/snapshot",
                                 f"api/snapshot?node={node_id}"):
                        status, body, _ = _http_get_status_json(server.url + path)
                        self.assertEqual((status, body["error"]["code"]), (422, "TREE_OBJECT_CORRUPT"),
                                         (label, path))
                status, page, _ = _http_get_status_json(f"{server.url}api/tree/nodes")
                self.assertEqual(status, 200)
                self.assertEqual(len(page["nodes"]), 22)
                self.assertFalse(set(bad.values()) & {n["node_id"] for n in page["nodes"]})

    def test_http_routes_audit_link_and_read_only(self):
        """``/api/tree/*``, the node's pinned scene and envelope, ``/audit?node=``; GET/HEAD only; the store, its
        refs and HEAD are unchanged by any of it."""
        ws = self._copy()
        before = _store_digest(ws)
        with ViewerSession(resolve_target(HOME_PROJECT), poll_interval=0.2) as session:
            session.load_initial()
            with LocalViewerServer(session, port=0, tree=ws) as server:
                url = server.url
                info = server.startup_info()
                self.assertEqual(info["tree"]["workspace"], ws.resolve().as_posix())
                self.assertEqual(info["endpoints"]["tree_state"], f"{url}api/tree/state")
                status, state, _ = _http_get_status_json(f"{url}api/tree/state")
                self.assertEqual((status, state["node_count"], len(state["refs"])), (200, 22, 5))
                status, refs, _ = _http_get_status_json(f"{url}api/tree/refs")
                self.assertEqual(refs["refs"]["viewer"], self.node)
                status, page, _ = _http_get_status_json(f"{url}api/tree/nodes?branch=main&limit=3")
                self.assertEqual((status, len(page["nodes"]), page["more"], page["next_after_seq"]), (200, 3, True, 3))
                for path, code in (("api/tree/nodes?limit=-1", 400), ("api/tree/nodes?after_seq=x", 400),
                                   ("api/tree/nodes?branch=nope", 404), ("api/tree/node/xyz", 404),
                                   (f"api/tree/node/{'0' * 64}", 404), (f"api/tree/node/{'0' * 64}/scene", 404),
                                   (f"api/tree/artifact/{'0' * 64}", 404), ("api/tree/other", 404),
                                   (f"api/snapshot?node={'0' * 64}", 404)):
                    status, body, _ = _http_get_status_json(url + path)
                    self.assertEqual(status, code, (path, body))

                status, doc, _ = _http_get_status_json(f"{url}api/tree/node/{self.node}")
                self.assertEqual(status, 200)
                self.assertEqual((doc["node_id"], doc["render"]["source"]), (self.node, "archived"))
                self.assertEqual(doc["run_status"], {"state": "none", "attempts": []})
                self.assertEqual(doc["summary"]["refs"], ["viewer"])
                self.assertEqual(doc["links"]["audit"], f"/audit?node={self.node}")
                status, envelope, headers = _http_get_status_json(f"{url}api/tree/node/{self.node}/snapshot")
                self.assertEqual((status, headers["x-tree-render-source"]), (200, "archived"))
                snapshot_id = envelope["snapshot"]["snapshot_id"]
                self.assertEqual(headers["x-viewer-snapshot-id"], snapshot_id)
                # the classic page's reads of /audit?node=<id>: the same envelope and scene
                status, again, _ = _http_get_status_json(f"{url}api/snapshot?node={self.node}")
                self.assertEqual((status, again["snapshot"]["snapshot_id"], again["tree"]["node_id"]),
                                 (200, snapshot_id, self.node))
                self.assertTrue(again["server"]["instance_id"].endswith(f"tree.{self.node[:16]}.1"))
                status, html, headers = _http_get_bytes(f"{url}audit?node={self.node}")
                self.assertEqual(status, 200)
                self.assertIn(b"OS Optics Local Viewer", html)
                status, scene, headers = _http_get_status_json(
                    f"{url}api/tree/node/{self.node}/scene?snapshot_id={snapshot_id}")
                self.assertEqual((status, scene["identity"]["scene_content_hash"]), (200, self.scene_hash))
                status, _body, _ = _http_get_status_json(f"{url}api/tree/node/{self.node}/scene?snapshot_id=rev-9-x")
                self.assertEqual(status, 409)
                status, frame_doc, _ = _http_get_status_json(f"{url}engine-view/{snapshot_id}/view.json")
                self.assertEqual((status, frame_doc["identity"]["scene_content_hash"]), (200, self.scene_hash))
                status, _doc, _ = _http_get_status_json(f"{url}api/scene-document?snapshot_id={snapshot_id}")
                self.assertEqual(status, 200)
                # a history node's preview, then the node's events stream
                status, preview, _ = _http_get_status_json(f"{url}api/snapshot?node={_id('m02')}")
                self.assertEqual((status, preview["tree"]["render"]["source"]), (200, "preview"))
                sse = _SSEClient(server.host, server.port, f"/api/events?node={_id('m02')}")
                try:
                    name, data = sse.events.get(timeout=10)
                    self.assertEqual((name, data["snapshot_id"]), ("state", preview["snapshot"]["snapshot_id"]))
                finally:
                    sse.close()
                # an artifact by sha256: verified bytes
                ref = next(r for r in doc["node"]["identity"]["artifacts"] if r["role"] == "viewer_snapshot_json")
                status, raw, headers = _http_get_bytes(f"{url}api/tree/artifact/{ref['sha256']}")
                self.assertEqual((status, headers["content-type"], headers["x-tree-artifact-role"]),
                                 (200, "application/gzip", "viewer_snapshot_json"))
                self.assertEqual(hashlib.sha256(raw).hexdigest(), ref["sha256"])
                # a role outside the store's rule (should one ever get past the node checks) is never a header
                real_artifact = server.tree_source.artifact
                for role in ("x\r\nSet-Cookie: injected=1", "sc\u00e8ne", None):
                    def crafted(sha256, role=role):
                        data, found = real_artifact(sha256)
                        return data, {**found, "role": role}
                    with mock.patch.object(server.tree_source, "artifact", crafted):
                        status, raw, headers = _http_get_bytes(f"{url}api/tree/artifact/{ref['sha256']}")
                    self.assertEqual(status, 200, repr(role))
                    self.assertNotIn("x-tree-artifact-role", headers, repr(role))
                    self.assertNotIn("set-cookie", headers, repr(role))
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), ref["sha256"])
                # GET/HEAD only
                for method in ("POST", "PUT", "DELETE", "PATCH"):
                    conn = http.client.HTTPConnection(server.host, server.port, timeout=10)
                    conn.request(method, f"/api/tree/node/{self.node}", body=b"{}")
                    self.assertEqual(conn.getresponse().status, 405, method)
                    conn.close()
                conn = http.client.HTTPConnection(server.host, server.port, timeout=10)
                conn.request("HEAD", "/api/tree/state")
                response = conn.getresponse()
                self.assertEqual((response.status, response.read()), (200, b""))
                conn.close()
        self.assertEqual(_store_digest(ws), before)

    def test_tree_events_on_the_sse_stream_and_live_state(self):
        """A commit reaches ``/api/events`` as a ``tree`` event within about a second; ``/api/live/state`` holds the
        tree's state; a linked live attempt's run is the node's computed evidence and its run status; a node
        selected before the commit keeps its view."""
        ws = self._copy()
        channel = Path(self.tmp) / f"channel-{time.monotonic_ns()}"
        case = _Case(channel, "alpha", title="Alpha")
        run_dir = Path(self.tmp) / f"run-live-{time.monotonic_ns()}"
        shutil.copytree(self.run_dir, run_dir)
        project = run_dir / "project.json"
        case.version("v1", 1, project.read_bytes())
        case.attempt(1, "v1", project=project, run_dir=run_dir, node_id=self.node)
        case.end(1, "v1", run_dir, recorded=True)
        with ViewerSession(resolve_target(HOME_PROJECT), poll_interval=0.2) as session:
            session.load_initial()
            session.start()
            with LocalViewerServer(session, port=0, heartbeat_interval=2.0, live_channel=channel,
                                   stream_poll_interval=0.2, tree=ws) as server:
                sse = _SSEClient(server.host, server.port, "/api/events")
                self.addCleanup(sse.close)
                self.assertEqual(sse.events.get(timeout=10)[0], "state")
                name, hello = sse.events.get(timeout=10)
                self.assertEqual((name, hello["kind"], hello["tree_seq"]), ("tree", "hello", 25))
                deadline = time.monotonic() + 30
                while True:
                    status, live_state, _ = _http_get_status_json(f"{server.url}api/live/state")
                    attempts = [a for c in live_state["cases"] for a in c.get("attempts", [])]
                    if attempts and attempts[0]["end"] is not None or time.monotonic() > deadline:
                        break
                    time.sleep(0.1)
                self.assertEqual(live_state["tree"]["tree_seq"], 25)
                self.assertEqual(attempts[0]["node_id"], self.node)
                status, doc, _ = _http_get_status_json(f"{server.url}api/tree/node/{self.node}")
                self.assertEqual((doc["render"]["source"], doc["render"]["run_dir"]), ("run", run_dir.as_posix()))
                self.assertEqual(doc["run_status"]["state"], "finished")
                self.assertEqual([a["attempt_key"] for a in doc["run_status"]["attempts"]], ["alpha/1"])
                pinned = _http_get_status_json(f"{server.url}api/snapshot?node={_id('m03')}")[1]
                pinned_id = pinned["snapshot"]["snapshot_id"]

                edited = Path(self.tmp) / f"edit-{time.monotonic_ns()}" / "project.json"
                tree.checkout(_id("a06"), edited, move_head=False, workspace=ws)
                document = json.loads(edited.read_text(encoding="utf-8"))
                document["observations"][0]["pose"]["position_mm"][0] += 1.0
                edited.write_text(json.dumps(document, indent=1), encoding="utf-8")
                committed_at = time.monotonic()
                done = tree.commit(edited, workspace=ws, branch="cand-a", message="focus plane +1 mm")
                while True:
                    name, message = sse.events.get(timeout=10)
                    if name == "tree" and message["kind"] == "events":
                        break
                self.assertLess(time.monotonic() - committed_at, LATENCY_S + 0.5)
                self.assertEqual((message["from_seq"], message["tree_seq"]), (25, done["seq"]))
                self.assertEqual([e["node_id"] for e in message["events"]], [done["node_id"]])
                self.assertEqual(message["refs"]["cand-a"], done["node_id"])
                page = _http_get_status_json(f"{server.url}api/tree/nodes?after_seq=25")[1]
                self.assertEqual([n["node_id"] for n in page["nodes"]], [done["node_id"]])
                self.assertEqual(page["nodes"][0]["parents"], [_id("a06")])
                status, live_state, _ = _http_get_status_json(f"{server.url}api/live/state")
                self.assertEqual(live_state["tree"]["tree_seq"], done["seq"])
                self.assertEqual(live_state["tree"]["node_count"], 23)
                again = _http_get_status_json(f"{server.url}api/snapshot?node={_id('m03')}")[1]
                self.assertEqual(again["snapshot"]["snapshot_id"], pinned_id)

    def test_view_tree_command(self):
        with TempDir() as tmp:
            empty = tmp / "empty"
            empty.mkdir()
            for extra, code in ((["--tree", str(empty)], "TREE_NOT_FOUND"), (["--once", "--tree"], "USAGE")):
                done = subprocess.run([sys.executable, *KIT, "view", str(HOME_PROJECT), "--no-open", *extra],
                                      capture_output=True, text=True, timeout=120, cwd=str(tmp), env=_child_env())
                self.assertEqual(done.returncode, 4, done.stderr)
                self.assertEqual(json.loads(done.stderr.strip().splitlines()[-1])["error"]["code"], code, done.stderr)
            # --tree with no DIR: the nearest store from PATH's folder
            project = Path(self.tmp) / "m08" / "project.json"
            nested = tmp / "ws"
            shutil.copytree(FIXTURE, nested)
            (nested / "designs").mkdir()
            shutil.copy(project, nested / "designs" / "project.json")
            proc = subprocess.Popen([sys.executable, *KIT, "view", str(nested / "designs" / "project.json"),
                                     "--no-open", "--tree"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    env=_child_env())
            try:
                line = proc.stdout.readline()
                record = json.loads(line)
                self.assertEqual(record["tree"]["workspace"], nested.resolve().as_posix())
                self.assertEqual(record["tree"]["tree_seq"], 23)
                status, state, _ = _http_get_status_json(record["endpoints"]["tree_state"])
                self.assertEqual((status, state["node_count"]), (200, 20))
            finally:
                proc.terminate()
                proc.communicate(timeout=30)


class RenderSourceLabelsTranslatedTests(unittest.TestCase):
    """The inspector shows the render source's label through LT(), so every label needs a Chinese entry."""

    def test_every_render_source_label_has_a_chinese_entry(self) -> None:
        from os_optics_kit.viewer import tree_source

        assets = Path(tree_source.__file__).resolve().parent / "assets"
        i18n = (assets / "live-i18n.js").read_text(encoding="utf-8")
        for source in ("run", "archived", "preview"):
            label = tree_source._project_label(source)
            self.assertIn("'" + label + "':", i18n, msg=label)
        tree_js = (assets / "live-tree.js").read_text(encoding="utf-8")
        self.assertIn("what: LT(render.label", tree_js)


class ViewerListenBacklogTests(unittest.TestCase):
    """Windows refuses connections once the listen backlog is full; a page opens about a dozen requests at once."""

    def test_backlog_is_well_above_socketservers_default(self) -> None:
        from os_optics_kit.viewer import server as server_module

        self.assertGreaterEqual(server_module._ViewerHTTPServer.request_queue_size, 64)


if __name__ == "__main__":
    unittest.main()
