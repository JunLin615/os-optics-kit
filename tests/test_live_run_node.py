"""Every finished run of a requirement becomes a node of its solution without a second command (plan items P4.2 and
P5.9): ``os-optics-kit live run``, the wrapped ``os-optics project run`` (``live.auto``) and a plain run the host
publishes afterwards (``live.adopt``), each exactly once; the line that names the node; and what is never committed.

Real Engine runs of a small catalog-free Project in temporary folders (the user's cache is a temporary folder too);
the byte-for-byte test of the wrapper's stdout uses the stand-in Engine of test_live_channel.py."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
from unittest import mock

import pytest

from os_optics_kit import design_scope, tree
from os_optics_kit.live import auto, capture, record, registry
from os_optics_kit.live.channel import CHANNEL_ENV
from os_optics_kit.tree import solutions as sol
from os_optics_kit.tree import store as st
from os_optics_kit.workflow_common import WorkflowError
from tests import tree_fixtures as tf
from tests.test_live_channel import _project as stand_in_project, fake_env
from tests.workflow_fixtures import ENGINE_MISSING, HAS_ENGINE, KIT, ROOT

DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")
D_A = "d-0a0a0a0a0a0a"
NODE_KEYS = {"node_id", "label", "solution", "requirement", "created"}


#: the tests that commit a real Project: the tree loads it with the Engine (stand-in runs included)
needs_engine = pytest.mark.skipif(not HAS_ENGINE, reason=ENGINE_MISSING)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    for name in (*capture.SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, "OS_OPTICS_KIT_LIVE_AGENT", auto.AUTO_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))


def _workspace(tmp_path: Path, name: str = "ws", *, requirement: bool = True) -> tuple[Path, str | None, Path]:
    """A workspace with a current requirement (no solution yet) and a Project: ``(ws, requirement id, project)``."""
    ws = tmp_path / name
    ws.mkdir()
    design = None
    if requirement:
        design = design_scope.create_requirement(ws, name="Beam expander")["id"]
        design_scope.write_current(ws, design, None)
    return ws, design, tf.write_json(ws / "p.json", tf.radius_project(12.5))


def _run(project: Path, out: str, **options) -> tuple[int, str, list[dict]]:
    """``run_stream`` in this process: ``(exit code, stdout, the JSON lines of stderr)``."""
    pytest.importorskip("os_optics")
    stdout, stderr = io.StringIO(), io.StringIO()
    code = capture.run_stream(project, project.parent / "runs" / out, stdout=stdout, stderr=stderr, **options)
    return code, stdout.getvalue(), [json.loads(line) for line in stderr.getvalue().splitlines()
                                     if line.startswith("{")]


def _node_of(out: str, lines: list[dict]) -> tuple[dict, str]:
    """``(the node the run's stderr names, stdout)``: stdout is the Engine's summary alone (decision D-a)."""
    [document] = [line for line in lines if "node" in line]
    assert set(document) == {"node"} and set(document["node"]) == NODE_KEYS, document
    assert '"node"' not in out
    return document["node"], out


def _node_line(text: str) -> tuple[dict, str]:
    """``(the node of the last line, the text before it)``."""
    body, _newline, last = text.rstrip("\n").rpartition("\n")
    document = json.loads(last)
    assert set(document) == {"node"} and set(document["node"]) == NODE_KEYS, document
    return document["node"], body


def _store(ws: Path, design: str) -> st.TreeStore:
    return st.open_store(ws, design=design)


def _child_env(**extra: str) -> dict:
    env = {key: value for key, value in os.environ.items() if key not in DESIGN_ENVS}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), str(ROOT), env.get("PYTHONPATH", "")])
    return {**env, **extra}


# ------------------------------------------------------------------------------------------- live run

@needs_engine
def test_a_finished_run_becomes_a_node_of_its_solution(tmp_path):
    ws, design, project = _workspace(tmp_path)
    code, out, lines = _run(project, "r1")
    assert code in (0, 1, 2, 3)
    node, summary = _node_of(out, lines)
    assert json.loads(summary)["status"]  # the run's own summary comes first, whole
    assert (node["label"], node["solution"], node["requirement"], node["created"]) == ("s1\u00b71", "s1", design, True)
    assert not [line for line in lines if "warning" in line]
    # the node: the run's metrics and evidence, a root of the requirement's first solution
    shown = tree.show(node["node_id"], workspace=ws)
    assert shown["identity"]["parents"] == [] and len(shown["identity"]["metrics"]["items"]) == 3
    assert {ref["role"] for ref in shown["identity"]["artifacts"]} == {"run.manifest", "run.record", "run.result"}
    assert shown["verification"]["ok"] is True
    # committed by the Kit itself: its provenance says so, and it is no milestone
    store = _store(ws, design)
    [made] = store.read_provenance()[node["node_id"]]
    assert (made["auto"], made["kind"], made["branch"], made["run"]) == (True, "run", "s1", "runs/r1")
    label = sol.node_labels(store)[node["node_id"]]
    assert (label["milestone"], label["auto"], label["marks"]) == (False, True, [])
    assert not store.marks_path.exists()
    assert design_scope.read_current(ws)["solution"] == "s1"
    # the attempt links the node; it started before the requirement had a solution, so its start names none and its
    # end the solution the node went to
    channel = ws / ".os-optics" / "live"
    [case] = registry.list_case_ids(channel)
    start, end = registry.read_attempt(channel, case, 1), registry.read_end(channel, case, 1)
    assert start["design"] == design and "solution" not in start
    assert end["node_id"] == node["node_id"] and "node_warning" not in end and end["solution"] == "s1"
    assert sorted(path.name for path in ws.iterdir()) == [".os-optics", "p.json", "runs"]  # the private copy is gone

    # the same content again: the same node, nothing new in the tree
    code, out, lines = _run(project, "r2")
    again, _summary = _node_of(out, lines)
    assert again == {**node, "created": False}
    assert store.node_ids() == [node["node_id"]]
    assert registry.read_attempt(channel, case, 2)["solution"] == "s1"
    assert registry.read_end(channel, case, 2)["node_id"] == node["node_id"]
    assert "solution" not in registry.read_end(channel, case, 2), "its start names it already"

    # a changed design: the next node of the solution, its parent the newest one
    tf.write_json(project, tf.radius_project(10.0))
    code, out, lines = _run(project, "r3", label="smaller aperture")
    second, _summary = _node_of(out, lines)
    assert (second["label"], second["created"]) == ("s1\u00b72", True)
    shown = tree.show(second["node_id"], workspace=ws)
    assert shown["identity"]["parents"] == [node["node_id"]]
    assert shown["identity"]["edit"]["message"] == "smaller aperture"  # the run's own note, when it has one
    document = tree.status(workspace=ws)
    [solution] = document["solutions"]
    assert (solution["nodes"], solution["milestone_count"], solution["head"]) == (2, 0, second["node_id"])

    # committing that state on purpose marks the node the run made instead of recording it twice
    kept = tree.commit(project, run=ws / "runs" / "r3", message="accepted: 10 mm", workspace=ws)
    assert (kept["node_id"], kept.get("adopted"), kept["milestone"]) == (second["node_id"], True, True)
    assert len(store.node_ids()) == 2

    # a Viewer's hub gives the tree the attempts that link each node, with the solution they belong to
    from os_optics_kit.live.hub import LiveHub
    from os_optics_kit.viewer import ViewerSession, resolve_target

    home = ViewerSession(resolve_target(str(project)), poll_interval=60)
    hub = LiveHub(channel, home, stream_poll_interval=60)
    try:
        hub._plan_locked = lambda: None  # no session builds: only what the hub reads
        hub.poll_once()
        linked = {item["attempt"]: item for item in hub.node_attempts(node["node_id"])}
        assert sorted(linked) == [1, 2] and linked[2]["solution"] == "s1" and linked[1]["design"] == design
        assert linked[1]["solution"] == "s1", "the first attempt is grouped by the solution its node went to"
        assert [item["attempt"] for item in hub.node_attempts(second["node_id"])] == [3]
        shown = hub.case_doc(case)
        assert (shown["solution"], shown["solutions"], shown["design"]) == ("s1", ["s1"], design)
        assert [attempt["node_id"] for attempt in shown["attempts"]] == [node["node_id"]] * 2 + [second["node_id"]]
    finally:
        hub.close()
        home.close()


def test_the_command_prints_the_node_on_stderr(tmp_path):
    """D-a: `live run` names the node on stderr; its stdout is the Engine's summary, one JSON document."""
    pytest.importorskip("os_optics")
    ws, design, _project = _workspace(tmp_path)
    done = subprocess.run([sys.executable, *KIT, "live", "run", "p.json", "--out-dir", "runs/cli"], cwd=ws,
                          capture_output=True, text=True, encoding="utf-8", timeout=600, env=_child_env(),
                          stdin=subprocess.DEVNULL)
    assert done.returncode in (0, 1, 2, 3), done.stderr[-2000:]
    assert json.loads(done.stdout)["status"] and '"node"' not in done.stdout
    node, _before = _node_line(done.stderr)
    assert node["requirement"] == design and node["created"] is True
    assert '"live"' in done.stderr
    code, status, err = tf.run_node("status", workspace=ws, requirement=None)
    assert code == 0 and status["solutions"][0]["last"]["node_id"] == node["node_id"], err


@needs_engine
def test_a_commit_that_fails_never_fails_the_run(tmp_path):
    ws, design, project = _workspace(tmp_path)
    busy = WorkflowError("TREE_LOCK_BUSY", "another process held the lock for more than 15 s; try again")
    with mock.patch("os_optics_kit.tree.commit", side_effect=busy) as commit:
        code, out, lines = _run(project, "r1")
    assert commit.call_count == 1 and commit.call_args.kwargs["auto"] is True
    assert code in (0, 1, 2, 3) and json.loads(out)["status"]  # the summary alone: no node line
    [warning] = [line["warning"] for line in lines if "warning" in line]
    assert (warning["code"], warning["reason"]) == (record.NOT_RECORDED, "TREE_LOCK_BUSY")
    assert "not recorded in the design tree" in warning["message"] and "node commit" in warning["message"]
    channel = ws / ".os-optics" / "live"
    [case] = registry.list_case_ids(channel)
    end = registry.read_end(channel, case, 1)
    assert end["exit_code"] == code and end["node_warning"] == warning and "node_id" not in end
    assert not (ws / ".os-optics" / "designs" / design / "nodes").exists()


@needs_engine
def test_two_runs_of_one_solution_finishing_together_are_both_recorded(tmp_path):
    """The second commit finds the solution moved by the first (REF_CHANGED): it is made again, after it."""
    ws, design, project = _workspace(tmp_path)
    scope = record.resolve_scope(project)
    moved = WorkflowError("REF_CHANGED", "branch 's1' is at another node; read it again and retry")
    answer = {"node_id": "ab" * 32, "label": "s1\u00b72", "solution": "s1", "requirement": design, "created": True,
              "linked_attempt": None}
    with mock.patch("os_optics_kit.tree.commit", side_effect=[moved, moved, answer]) as commit:
        found = record.run_node(project, ws / "runs" / "r1", scope)
    assert commit.call_count == 3 and found["node"]["label"] == "s1\u00b72"
    with mock.patch("os_optics_kit.tree.commit", side_effect=moved) as commit:
        found = record.run_node(project, ws / "runs" / "r1", scope)
    assert commit.call_count == record.AUTO_TRIES and found["warning"]["reason"] == "REF_CHANGED"


@needs_engine
def test_a_run_of_no_requirement_is_not_committed_and_starts_none(tmp_path):
    """A workspace of an earlier kit (a workspace-wide tree, no requirement): the run is published as before, and
    nothing is committed or registered by it."""
    ws, _design, project = _workspace(tmp_path, requirement=False)
    tf.make_store(ws)
    code, out, lines = _run(project, "r1")
    assert code in (0, 1, 2, 3) and json.loads(out)["status"]
    assert not [line for line in lines if "warning" in line]
    assert not (ws / ".os-optics" / "designs").exists() and not (ws / ".os-optics" / "current.json").exists()
    assert list((ws / ".os-optics" / "nodes").iterdir()) == []
    channel = ws / ".os-optics" / "live"
    [case] = registry.list_case_ids(channel)
    assert "design" not in registry.read_attempt(channel, case, 1)


@needs_engine
def test_a_run_the_engine_refuses_is_not_committed(tmp_path):
    ws, design, project = _workspace(tmp_path)
    document = json.loads(project.read_text(encoding="utf-8"))
    document["components"] = "not a list"
    project.write_text(json.dumps(document), encoding="utf-8")
    with mock.patch("os_optics_kit.live.capture.run_node") as run_node:
        code, out, lines = _run(project, "r1")
    assert code not in (0, 1, 2, 3)
    run_node.assert_not_called()
    assert '"node"' not in out and not [line for line in lines if "warning" in line]


@needs_engine
def test_a_bound_working_copy_commits_to_its_own_solution(tmp_path, monkeypatch):
    ws, _design, project = _workspace(tmp_path, requirement=False)
    for name, value in {"DSH_OSO_DESIGN_ID": D_A, "DSH_OSO_DESIGN_WORKSPACE": str(ws),
                        "DSH_OSO_DESIGN_VARIANT": "b2", "DSH_OSO_ROOT_SESSION_ID": "conversation-a",
                        "DSH_SESSION_ID": "conversation-a"}.items():
        monkeypatch.setenv(name, value)
    code, out, lines = _run(project, "r1")
    node, _summary = _node_of(out, lines)
    assert (node["label"], node["solution"], node["requirement"]) == ("b2\u00b71", "b2", D_A)
    store = _store(ws, D_A)
    assert store.read_ref("b2") == node["node_id"] and store.head() == ("b2", node["node_id"])
    [made] = store.read_provenance()[node["node_id"]]
    assert made["auto"] is True and made["actor"]["root"] == "conversation-a"
    channel = ws / ".os-optics" / "live"
    [case] = registry.list_case_ids(channel)
    assert registry.read_attempt(channel, case, 1)["solution"] == "b2"
    assert registry.read_end(channel, case, 1)["node_id"] == node["node_id"]
    assert not (ws / ".os-optics" / "VERSION").exists()  # the workspace-wide tree is never written


# ------------------------------------------------------------------------------------------- the os-optics wrapper

#: A run nobody feeds: an Engine with monitor providers would otherwise hand it to the Kit's provider wherever the
#: workspace's channel exists (``live.provider``).
NOBODY_FEEDS = {"OS_OPTICS_MONITOR_PROVIDERS": "0"}


def _wrapper(argv: list[str], cwd: Path, **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "os_optics_kit.live.auto", *argv], cwd=cwd, capture_output=True,
                          timeout=600, env=_child_env(**extra), stdin=subprocess.DEVNULL)


def _adopt(argv: list[str], cwd: Path) -> dict:
    done = subprocess.run([sys.executable, "-m", "os_optics_kit.live.adopt", *argv], cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", timeout=600, env=_child_env(), stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def test_the_wrapped_run_and_the_hosts_publication_record_each_run_exactly_once(tmp_path):
    """``os-optics project run`` through the wrapper: the node line on stderr, stdout the Engine's summary alone; the
    host's publication of that run afterwards finds it recorded. A plain run the host publishes is recorded by the
    publication, once."""
    pytest.importorskip("os_optics")
    ws, design, project = _workspace(tmp_path)
    plain = _wrapper(["project", "run", "p.json", "--out-dir", "runs/before"], ws, **NOBODY_FEEDS)  # the Engine's own
    assert plain.returncode in (0, 1, 2, 3), plain.stderr[-2000:]
    store = _store(ws, design) if (ws / ".os-optics" / "designs" / design / "VERSION").is_file() else None
    assert store is None  # nothing was recorded by a run nobody published

    fed = _wrapper(["project", "run", "p.json", "--out-dir", "runs/fed"], ws, **{auto.AUTO_ENV: "1"})
    assert fed.returncode == plain.returncode, fed.stderr[-2000:]
    assert sorted(json.loads(fed.stdout)) == sorted(json.loads(plain.stdout))  # one JSON document: the summary
    assert b'"node"' not in fed.stdout
    stderr = fed.stderr.decode("utf-8")
    assert stderr.startswith(plain.stderr.decode("utf-8"))  # the Engine's own stderr, then the one line
    node, engine_stderr = _node_line(stderr) if "\n" in stderr.rstrip("\n") else (json.loads(stderr)["node"], "")
    assert engine_stderr.strip() == plain.stderr.decode("utf-8").strip()
    assert (node["label"], node["requirement"], node["created"]) == ("s1\u00b71", design, True)
    store = _store(ws, design)
    assert store.node_ids() == [node["node_id"]]

    # the host publishes every run a shell call wrote: this one is published, and recorded, already
    already = _adopt(["runs/fed", "--project", "p.json"], ws)
    assert already["status"] == "ALREADY" and "node" not in already and "node_warning" not in already, already
    assert store.node_ids() == [node["node_id"]]

    # the plain run of before is published now: it is the same content, so the same node, and its attempt links it
    first = _adopt(["runs/before", "--project", "p.json"], ws)
    assert first["status"] == "PUBLISHED" and first["node"] == {**node, "created": False}, first
    channel = ws / ".os-optics" / "live"
    assert registry.read_end(channel, first["case"], first["attempt"])["node_id"] == node["node_id"]

    # a plain run of a changed design, published by the host: recorded by the publication, once
    tf.write_json(project, tf.radius_project(10.0))
    changed = _wrapper(["project", "run", "p.json", "--out-dir", "runs/changed"], ws, **NOBODY_FEEDS)
    assert changed.returncode in (0, 1, 2, 3)
    published = _adopt(["runs/changed", "--project", "p.json"], ws)
    assert published["status"] == "PUBLISHED" and published["design"] == design, published
    assert (published["node"]["label"], published["node"]["created"]) == ("s1\u00b72", True)
    again = _adopt(["runs/changed", "--project", "p.json"], ws)
    assert again["status"] == "ALREADY" and "node" not in again, again
    assert len(store.node_ids()) == 2
    [made] = store.read_provenance()[published["node"]["node_id"]]
    assert (made["auto"], made["kind"], made["run"]) == (True, "run", "runs/changed")


#: ``live.auto`` in a child with the Engine check passed (the stand-in Engine is not a real one) and the commit of a
#: finished run replaced by a fixed answer: what the wrapper prints, byte for byte.
WRAPPER = textwrap.dedent('''
    import sys
    from unittest import mock
    from os_optics_kit.live import auto
    node = {"node_id": "ab" * 32, "label": "s1\\u00b71", "solution": "s1", "requirement": "d-0a0a0a0a0a0a",
            "created": True}
    with mock.patch("os_optics_kit.live.capture.require_engine"), \\
            mock.patch("os_optics_kit.live.capture.run_node", return_value={"node": node, "linked_attempt": None}):
        raise SystemExit(auto.main(sys.argv[1:]))
''')


def test_the_wrapper_leaves_stdout_byte_for_byte_untouched(tmp_path):
    """The same command line in a workspace with a current requirement and in one without, and the stand-in Engine
    run directly: one stdout, to the byte. The node's line is on stderr only."""
    argv = ["project", "run", "bench/project.json", "--out-dir", "runs/r1"]
    outputs = {}
    for name in ("with", "without"):
        ws = tmp_path / name
        stand_in_project(ws)
        if name == "with":
            design_scope.write_current(ws, design_scope.create_requirement(ws, name="Beam expander")["id"], "s1")
        env = {**fake_env(tmp_path, "ok"), auto.AUTO_ENV: "1"}
        outputs[name] = subprocess.run([sys.executable, "-c", WRAPPER, *argv], cwd=ws, capture_output=True,
                                       timeout=300, env=env, stdin=subprocess.DEVNULL)
        assert outputs[name].returncode == 1, outputs[name].stderr[-2000:]
    direct_ws = tmp_path / "direct"
    stand_in_project(direct_ws)
    direct = subprocess.run([sys.executable, "-m", "os_optics", *argv, "--progress", "json"], cwd=direct_ws,
                            capture_output=True, timeout=300, env=fake_env(tmp_path, "ok"),
                            stdin=subprocess.DEVNULL)
    assert outputs["with"].stdout == outputs["without"].stdout == direct.stdout and direct.stdout
    with_lines = outputs["with"].stderr.decode("utf-8").splitlines()
    assert with_lines[:-1] == outputs["without"].stderr.decode("utf-8").splitlines()
    assert json.loads(with_lines[-1])["node"]["node_id"] == "ab" * 32
    assert b'"node"' not in outputs["without"].stderr and b'"live"' not in outputs["with"].stderr


#: ``os-optics-kit live run`` in a child with the stand-in Engine and the commit of a finished run replaced by a fixed
#: answer (as ``WRAPPER``).
LIVE_RUN = textwrap.dedent('''
    import sys
    from unittest import mock
    from os_optics_kit import live_tool
    node = {"node_id": "ab" * 32, "label": "s1\\u00b71", "solution": "s1", "requirement": "d-0a0a0a0a0a0a",
            "created": True}
    with mock.patch("os_optics_kit.live.capture.require_engine"), \\
            mock.patch("os_optics_kit.live.capture.run_node", return_value={"node": node, "linked_attempt": None}):
        raise SystemExit(live_tool.main(sys.argv[1:]))
''')


def test_live_run_stdout_is_the_same_with_and_without_a_requirement(tmp_path):
    """D-a: the node line of `live run` goes to stderr, so stdout of a run of a requirement is byte for byte what it
    is without one."""
    argv = ["run", "bench/project.json", "--out-dir", "runs/r1"]
    outputs = {}
    for name in ("with", "without"):
        ws = tmp_path / name
        stand_in_project(ws)
        if name == "with":
            design_scope.write_current(ws, design_scope.create_requirement(ws, name="Beam expander")["id"], "s1")
        outputs[name] = subprocess.run([sys.executable, "-c", LIVE_RUN, *argv], cwd=ws, capture_output=True,
                                       timeout=300, env=fake_env(tmp_path, "ok"), stdin=subprocess.DEVNULL)
        assert outputs[name].returncode == 1, outputs[name].stderr[-2000:]
    assert outputs["with"].stdout == outputs["without"].stdout and outputs["with"].stdout
    assert b'"node"' not in outputs["with"].stdout
    node_lines = [line for line in outputs["with"].stderr.decode("utf-8").splitlines() if line.startswith('{"node"')]
    assert [json.loads(line)["node"]["node_id"] for line in node_lines] == ["ab" * 32]
    assert b'"node"' not in outputs["without"].stderr


@needs_engine
def test_a_run_the_tree_cannot_record_is_skipped_quietly(tmp_path):
    """A run of a Project with configurations (a zoom output) is no node: no warning on any run, one reason on the
    attempt's end record."""
    ws, design, project = _workspace(tmp_path)
    run_dir = ws / "runs" / "zoom"
    run_dir.mkdir(parents=True)
    from os_optics.local.configurations import CONFIGURATIONS_RUN_SCHEMA

    (run_dir / "manifest.json").write_text(json.dumps({"schema": CONFIGURATIONS_RUN_SCHEMA}), encoding="utf-8")
    with mock.patch("os_optics_kit.tree.commit") as commit:
        found = record.run_node(project, run_dir, record.resolve_scope(project))
    commit.assert_not_called()
    assert found["skipped"]["reason"] == "CONFIGURATIONS" and "warning" not in found
    skipped = {"reason": "CONFIGURATIONS", "message": "a run of a Project with configurations is not recorded"}
    with mock.patch("os_optics_kit.live.capture.run_node", return_value={"skipped": skipped}):
        code, out, lines = _run(project, "r1")
    assert code in (0, 1, 2, 3) and json.loads(out)["status"]
    assert not [line for line in lines if "warning" in line or "node" in line]
    channel = ws / ".os-optics" / "live"
    [case] = registry.list_case_ids(channel)
    end = registry.read_end(channel, case, 1)
    assert end["node_skipped"] == skipped and "node_warning" not in end and "node_id" not in end
    assert not (ws / ".os-optics" / "designs" / design / "nodes").exists()


# ------------------------------------------------------------------------------------------- the second review

def test_two_first_runs_of_a_new_solution_finishing_together_stay_on_one_solution(tmp_path, monkeypatch):
    """Second review: the second of two first runs of a fresh requirement found 's1' taken meanwhile and claimed a
    solution nobody asked for ('s1-2'), which then became the current one. It is made again after the first now."""
    pytest.importorskip("os_optics")
    ws, design, _project = _workspace(tmp_path)
    qa = tf.write_json(ws / "qa.json", tf.radius_project(14.0))
    qb = tf.write_json(ws / "qb.json", tf.radius_project(15.0))
    ra, rb = tf.run_project(qa, ws / "runs" / "a"), tf.run_project(qb, ws / "runs" / "b")
    scope_a, scope_b = record.resolve_scope(qa), record.resolve_scope(qb)
    assert scope_a.solution is scope_b.solution is None
    real, done = st.crash_point, {}

    def first_finishes_meanwhile(name: str) -> None:
        real(name)
        if name == "after-publish-node" and "a" not in done:  # B read 'no s1' and is about to take the lock
            done["a"] = record.run_node(qa, ra, scope_a)

    monkeypatch.setattr(st, "crash_point", first_finishes_meanwhile)
    second = record.run_node(qb, rb, scope_b)
    monkeypatch.setattr(st, "crash_point", real)
    first = done["a"]
    assert (first["node"]["label"], second["node"]["label"]) == ("s1\u00b71", "s1\u00b72"), (first, second)
    store = _store(ws, design)
    assert store.branches() == {"s1": second["node"]["node_id"]}
    assert store.read_node(second["node"]["node_id"])["identity"]["parents"] == [first["node"]["node_id"]]
    assert design_scope.read_current(ws)["solution"] == "s1"
    assert not (store.root / "solutions" / "s1-2.json").exists()


@needs_engine
def test_a_case_verification_of_a_bound_process_is_no_node_of_its_solution(tmp_path, monkeypatch):
    """Second review: inside the app (bound, live feed on) `cases verify --out` inside the workspace committed the
    library's case Projects as automatic nodes of the conversation's solution. A run of a Project outside the bound
    workspace is no node, wherever its run directory is."""
    ws, _design, project = _workspace(tmp_path, requirement=False)
    library = tf.write_json(tmp_path / "kit" / "cases" / "beam-expander" / "project.json", tf.radius_project(11.0))
    for name, value in {"DSH_OSO_DESIGN_ID": D_A, "DSH_OSO_DESIGN_WORKSPACE": str(ws),
                        "DSH_OSO_DESIGN_VARIANT": "main"}.items():
        monkeypatch.setenv(name, value)
    code, out, lines = _run(project, "r1")
    own, _summary = _node_of(out, lines)
    pytest.importorskip("os_optics")
    stdout, stderr = io.StringIO(), io.StringIO()
    case_code = capture.run_stream(library, ws / "runs" / "cases" / "beam-expander" / "run", stdout=stdout,
                                   stderr=stderr)
    assert case_code in (0, 1, 2, 3) and json.loads(stdout.getvalue())["status"]
    assert '"node"' not in stderr.getvalue() and '"warning"' not in stderr.getvalue(), stderr.getvalue()
    assert _store(ws, D_A).node_ids() == [own["node_id"]]


@needs_engine
def test_a_finished_run_links_its_attempt_without_reading_the_channels_history(tmp_path, monkeypatch):
    """Second review: the automatic commit of every run read every end record of the workspace channel to find its
    own attempt (seconds per run in a used workspace). The attempt the run itself wrote is linked directly."""
    ws, design, project = _workspace(tmp_path)
    _run(project, "r0")
    channel = ws / ".os-optics" / "live"
    [case] = registry.list_case_ids(channel)
    source = registry.case_dir(channel, case)
    for index in range(12):  # an earlier history: cases that sort before the run's own, three ended attempts each
        target = source.parent / f"a{index:04d}"
        shutil.copytree(source, target)
        document = json.loads((target / "case.json").read_text(encoding="utf-8"))
        (target / "case.json").write_text(json.dumps({**document, "case_id": target.name}), encoding="utf-8")
        start = json.loads((target / "attempts" / "1.json").read_text(encoding="utf-8"))
        end = json.loads((target / "attempts" / "end-1.json").read_text(encoding="utf-8"))
        end.pop("node_id", None)
        for n in (1, 2, 3):
            (target / "attempts" / f"{n}.json").write_text(json.dumps({**start, "attempt": n}), encoding="utf-8")
            (target / "attempts" / f"end-{n}.json").write_text(json.dumps(
                {**end, "attempt": n, "run_dir": (ws / "runs" / f"old{index}-{n}").as_posix()}), encoding="utf-8")
    assert len(registry.list_case_ids(channel)) == 13
    from os_optics_kit.tree import api

    reads, inside = [], []
    real_read_end, real_link = registry.read_end, api._link_attempt

    def counted_read_end(*args, **kwargs):
        if inside:
            reads.append(args[1:3])
        return real_read_end(*args, **kwargs)

    def watched_link(*args, **kwargs):
        inside.append(True)
        try:
            return real_link(*args, **kwargs)
        finally:
            inside.pop()

    monkeypatch.setattr(registry, "read_end", counted_read_end)
    monkeypatch.setattr(api, "_link_attempt", watched_link)
    tf.write_json(project, tf.radius_project(13.0))
    code, out, lines = _run(project, "r1")
    node, _summary = _node_of(out, lines)
    assert node["label"] == "s1\u00b72"
    assert len(reads) <= 2, f"the link read {len(reads)} end records"
    [mine] = [n for n in registry.attempt_numbers(channel, case) if n > 1]
    assert real_read_end(channel, case, mine)["node_id"] == node["node_id"]


@needs_engine
def test_the_hint_of_an_unrecorded_run_records_it_as_the_automatic_commit_would(tmp_path):
    """Second review: the NODE_NOT_RECORDED hint named placeholders and made the node a milestone. It names the
    Project file (not the run's private copy), the run, the workspace, requirement and solution, and --no-mark."""
    ws, design, project = _workspace(tmp_path)
    _run(project, "r0")  # s1 exists and is current
    tf.write_json(project, tf.radius_project(13.0))
    busy = WorkflowError("TREE_LOCK_BUSY", "another process held the lock for more than 15 s; try again")
    with mock.patch("os_optics_kit.tree.commit", side_effect=busy):
        code, out, lines = _run(project, "r1")
    [warning] = [line["warning"] for line in lines if "warning" in line]
    hint = warning["message"].rsplit("run '", 1)[1].rstrip("'")
    words = hint.split(" ")
    assert words[:4] == ["os-optics-kit", "node", "commit", project.resolve().as_posix()], hint
    assert words[4:] == ["--run", (ws / "runs" / "r1").resolve().as_posix(), "--workspace", ws.resolve().as_posix(),
                         "--requirement", design, "--branch", "s1", "--no-mark"], hint
    from os_optics_kit import node_tool
    from tests.workflow_fixtures import invoke

    done, result, err = invoke(node_tool.main, words[2:])
    assert done == 0, err
    store = _store(ws, design)
    label = sol.node_labels(store)[result["node_id"]]
    assert (label["label"], label["milestone"]) == ("s1\u00b72", False)


@needs_engine
def test_an_interrupt_during_the_automatic_commit_keeps_the_runs_exit_code(tmp_path):
    """kit#201: Ctrl-C after the summary was printed. The run stands; one warning says that it was not recorded and
    how to record it, and the attempt's end record keeps it."""
    ws, design, project = _workspace(tmp_path)
    expected, _out, _lines = _run(project, "r0")
    tf.write_json(project, tf.radius_project(13.0))
    with mock.patch("os_optics_kit.tree.commit", side_effect=KeyboardInterrupt):
        code, out, lines = _run(project, "r1")
    assert code == expected and json.loads(out)
    [warning] = [line["warning"] for line in lines if "warning" in line]
    assert (warning["code"], warning["reason"]) == ("NODE_NOT_RECORDED", "INTERRUPTED"), warning
    assert "node commit" in warning["message"]
    assert not [line for line in lines if "node" in line]
