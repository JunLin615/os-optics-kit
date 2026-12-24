"""Runs record the solution they belong to (plan item P4.1), and a workspace that only has requirements has its own
live channel.

``live run`` against the stand-in Engine of test_live_channel.py (no Engine needed): what the attempt's start record,
the version and the case carry under a host binding and outside a host, what the hub publishes of it, and where the
channel of such a workspace is. The stand-in's Projects are no Projects the Engine can read, so a run that belongs
to a requirement here is never recorded as a node: that it is then *not* failed by it is asserted too
(tests/test_live_run_node.py runs the real thing)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import queue
from unittest import mock

import pytest

from os_optics_kit import design_scope
from os_optics_kit.live import capture, hub, record, registry
from os_optics_kit.live.channel import (CHANNEL_ENV, default_channel, design_stream_id, folder_workspace,
                                        project_channel, run_dirs_lock_roots, store_workspace, workspace_channel)
from os_optics_kit.live.follow import ChannelFollower
from os_optics_kit.tree import api as tree_api
from tests.test_live_channel import _project, fake_env

DESIGN_ENVS = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
               "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")
D_A = "d-0a0a0a0a0a0a"
NODE = "ab" * 32


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    for name in (*capture.SESSION_ENVS, *DESIGN_ENVS, CHANNEL_ENV, "OS_OPTICS_KIT_LIVE_AGENT",
                 "OS_OPTICS_KIT_LIVE_AUTO"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-cache"))


def _bound(ws: Path, design: str = D_A, **extra: str) -> dict:
    return {"DSH_OSO_DESIGN_ID": design, "DSH_OSO_DESIGN_WORKSPACE": str(ws), **extra}


def _run(tmp: Path, project: Path, out: str = "r1", env: dict | None = None, mode: str = "ok", **options):
    """``run_stream`` of ``project`` with the stand-in Engine: ``(exit code, stdout, the JSON lines of stderr)``."""
    stdout, stderr = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, {**fake_env(tmp, mode), **(env or {})}), \
            mock.patch("os_optics_kit.live.capture.require_engine"):
        code = capture.run_stream(project, project.parent / "runs" / out, stdout=stdout, stderr=stderr, **options)
    lines = [json.loads(line) for line in stderr.getvalue().splitlines() if line.startswith("{")]
    return code, stdout.getvalue(), lines


def _live(lines: list[dict]) -> dict:
    return next(line["live"] for line in lines if "live" in line)


def _warnings(lines: list[dict], code: str) -> list[dict]:
    return [line["warning"] for line in lines if line.get("warning", {}).get("code") == code]


def _records(channel: Path, case: str, n: int = 1) -> tuple[dict, dict, dict]:
    start = registry.read_attempt(channel, case, n)
    version = registry.read_versions(channel, case)[start["version_id"]]
    return start, version, registry.read_case(channel, case)


def _requirement(ws: Path, solution: str | None = None, name: str = "Beam expander") -> str:
    ws.mkdir(parents=True, exist_ok=True)
    record_ = design_scope.create_requirement(ws, name=name)
    design_scope.write_current(ws, record_["id"], solution)
    return record_["id"]


# ------------------------------------------------------------------------------------------- under a host binding

def test_a_bound_working_copy_records_its_variant_as_the_solution(tmp_path):
    ws = tmp_path / "ws"
    project = _project(ws)
    code, _out, lines = _run(tmp_path, project, env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b2"))
    assert code == 1
    live = _live(lines)
    assert (live["design"], live["variant"], live["solution"]) == (D_A, "b2", "b2"), live
    channel = ws / ".os-optics" / "live"
    for doc in _records(channel, live["case"]):
        assert (doc["design"], doc["variant"], doc["solution"]) == (D_A, "b2", "b2"), doc


def test_a_binding_without_a_working_copy_records_what_the_tree_resolves(tmp_path, monkeypatch):
    """The branch HEAD names, else the tree's only solution, else none."""
    ws = tmp_path / "ws"
    project = _project(ws)
    for name, value in _bound(ws).items():
        monkeypatch.setenv(name, value)
    assert record.resolve_scope(project).solution is None  # no tree yet
    tree_api.solution_start("asphere")
    scope = record.resolve_scope(project)
    assert (scope.design, scope.variant, scope.solution, scope.bound) == (D_A, None, "asphere", True)
    code, _out, lines = _run(tmp_path, project)
    live = _live(lines)
    assert code == 1 and live["solution"] == "asphere" and "variant" not in live, live
    start, version, case = _records(ws / ".os-optics" / "live", live["case"])
    assert start["solution"] == version["solution"] == case["solution"] == "asphere"
    assert "variant" not in start
    tree_api.solution_start("doublet")  # two solutions and no HEAD: the tree offers none
    assert record.resolve_scope(project).solution is None
    code, _out, lines = _run(tmp_path, project, out="r2")
    assert "solution" not in _live(lines)
    assert "solution" not in registry.read_attempt(ws / ".os-optics" / "live", live["case"], 2)
    # a HEAD that names one of them decides
    store = tree_api.st.open_store(ws)
    store.refs.mkdir(parents=True, exist_ok=True)
    (store.heads / "doublet").write_bytes(f"{NODE}\n".encode("ascii"))
    store.head_path.write_bytes(b"ref: refs/heads/doublet\n")
    assert record.resolve_scope(project).solution == "doublet"


def test_a_malformed_binding_is_refused_before_anything_starts(tmp_path):
    project = _project(tmp_path / "ws")
    with pytest.raises(capture.LiveRunError) as refused:
        _run(tmp_path, project, env={"DSH_OSO_DESIGN_ID": "Not An Id"})
    assert refused.value.code == "DESIGN_ID_INVALID"
    assert not (project.parent / "runs").exists()


# ------------------------------------------------------------------------------------------- outside a host

def test_outside_a_host_the_workspaces_current_requirement_and_solution_are_recorded(tmp_path):
    ws = tmp_path / "ws"
    design = _requirement(ws, "s1")
    project = _project(ws)
    assert default_channel(project) == workspace_channel(ws).resolve()
    code, _out, lines = _run(tmp_path, project)
    live = _live(lines)
    assert code == 1
    assert (live["design"], live["solution"]) == (design, "s1") and "variant" not in live, live
    assert Path(live["channel"]) == (ws / ".os-optics" / "live").resolve()
    assert live["case"] == design_stream_id(project, design)  # the requirement's own case, as under a binding
    for doc in _records(ws / ".os-optics" / "live", live["case"]):
        assert (doc["design"], doc["solution"]) == (design, "s1") and "variant" not in doc, doc
    # the documents of 'live case' show it too
    [entry] = registry.case_attempts(ws / ".os-optics" / "live", live["case"])
    assert (entry["design"], entry["solution"]) == (design, "s1")


def test_a_requirement_without_a_solution_yet_records_none(tmp_path):
    ws = tmp_path / "ws"
    design = _requirement(ws)
    project = _project(ws)
    _code, _out, lines = _run(tmp_path, project)
    live = _live(lines)
    assert live["design"] == design and "solution" not in live


def test_a_workspace_without_a_current_requirement_records_none(tmp_path):
    """Requirements registered, none current (and, apart, a workspace-wide tree of an earlier kit): unscoped, as
    before, and nothing is registered or created by the run."""
    ws = tmp_path / "ws"
    ws.mkdir()
    design_scope.create_requirement(ws, name="One")
    project = _project(ws)
    _code, out, lines = _run(tmp_path, project)
    live = _live(lines)
    assert "design" not in live and "solution" not in live
    assert Path(live["channel"]) == (ws / ".os-optics" / "live").resolve()  # the workspace's channel all the same
    assert '"node"' not in out and not _warnings(lines, record.NOT_RECORDED)
    assert len(design_scope.list_designs(ws)) == 1 and design_scope.read_current(ws) is None
    assert not (ws / ".os-optics" / "VERSION").exists()


def test_the_projects_own_workspace_decides_not_the_working_directory(tmp_path, monkeypatch):
    inside = tmp_path / "inside"
    _requirement(inside, "s1")
    outside = _project(tmp_path / "elsewhere")
    monkeypatch.chdir(inside)
    assert record.resolve_scope(outside) == record.Scope()
    _code, _out, lines = _run(tmp_path, outside)
    assert "design" not in _live(lines)
    # and from anywhere, a Project of the workspace belongs to its current requirement
    monkeypatch.chdir(tmp_path)
    assert record.resolve_scope(_project(inside)).solution == "s1"
    # a file inside a store folder is the Kit's own working file
    assert record.resolve_scope(inside / ".os-optics" / "tmp" / "p.json") == record.Scope()


def test_a_run_that_cannot_be_recorded_keeps_its_exit_code_and_warns_once(tmp_path):
    """The stand-in's Project is nothing the Engine reads, so the commit of the finished run is refused: the run's
    exit code and summary stand, one warning names what happened, and the attempt's end record keeps it."""
    ws = tmp_path / "ws"
    _requirement(ws, "s1")
    project = _project(ws)
    code, out, lines = _run(tmp_path, project)
    assert code == 1 and json.loads(out)["status"] == "FAIL"  # stdout: the run's summary, and only that
    [warning] = _warnings(lines, record.NOT_RECORDED)
    assert warning["message"].startswith("the run finished, but it was not recorded in the design tree")
    live = _live(lines)
    end = registry.read_end(ws / ".os-optics" / "live", live["case"], 1)
    assert end["exit_code"] == 1 and end["node_warning"]["code"] == record.NOT_RECORDED and "node_id" not in end
    assert not (ws / ".os-optics" / "designs" / live["design"] / "nodes").exists()


@pytest.mark.parametrize("why", ["cancelled", "stale"])
def test_a_run_without_a_current_result_is_not_offered_to_the_tree(tmp_path, why):
    ws = tmp_path / "ws"
    _requirement(ws, "s1")
    project = _project(ws)
    with mock.patch("os_optics_kit.live.capture.run_node") as run_node:
        if why == "cancelled":
            release = tmp_path / "release"
            release.write_text("go", encoding="utf-8")
            code, _out, lines = _run(tmp_path, project, mode="hold", env={"FAKE_ENGINE_RELEASE": str(release)})
            assert code == 130
        else:  # the run directory holds a run of other content than the attempt registered
            with mock.patch("os_optics_kit.live.capture._input_binding", return_value=("0" * 64, "changed")):
                code, _out, lines = _run(tmp_path, project)
            assert code == 1 and _warnings(lines, "LIVE_INPUT_CHANGED")
    run_node.assert_not_called()
    assert not _warnings(lines, record.NOT_RECORDED)


# ------------------------------------------------------------------------------------------- the hub

def _shown(channel: Path, case_key: str) -> dict:
    follower = ChannelFollower(channel)
    follower.poll()
    tail = follower.cases[case_key]
    case = hub._Case(tail)
    for n, attempt in tail.attempts.items():
        case.attempts[n] = hub._Attempt(case_key, n, attempt)
    return case.as_dict()


def test_the_hub_publishes_the_solution_of_every_case_version_and_attempt(tmp_path):
    ws = tmp_path / "ws"
    project = _project(ws)
    _code, _out, lines = _run(tmp_path, project, env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b2"))
    case_key = _live(lines)["case"]
    shown = _shown(ws / ".os-optics" / "live", case_key)
    assert (shown["solution"], shown["solutions"]) == ("b2", ["b2"])
    assert [version["solution"] for version in shown["versions"]] == ["b2"]
    assert [attempt["solution"] for attempt in shown["attempts"]] == ["b2"]
    # a run that names its case on another solution: the case follows its newest attempt, the version stays
    _run(tmp_path, project, out="r2", env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b3"), case=case_key)
    shown = _shown(ws / ".os-optics" / "live", case_key)
    assert (shown["solution"], shown["solutions"]) == ("b3", ["b3", "b2"])
    assert [attempt["solution"] for attempt in shown["attempts"]] == ["b2", "b3"]
    assert [version["solution"] for version in shown["versions"]] == ["b2"]


def test_one_file_run_by_two_solutions_is_one_case_per_solution(tmp_path):
    """A run that names no case joins only a case whose attempts name its solution or none; the file's per-file case
    stays the first solution's (existing cases stay where they are), and another solution's runs of the file get a
    case of their own (``design_stream_id(project, "<design>~<solution>")``), each a tab of its own on the page."""
    ws = tmp_path / "ws"
    channel = ws / ".os-optics" / "live"
    project = _project(ws)
    _code, _out, lines = _run(tmp_path, project, env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b2"))
    first = _live(lines)["case"]
    assert first == design_stream_id(project, D_A)
    _code, _out, lines = _run(tmp_path, project, out="r2", env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b3"))
    second = _live(lines)["case"]
    assert second == design_stream_id(project, f"{D_A}~b3") != first
    _code, _out, lines = _run(tmp_path, project, out="r3", env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b2"))
    assert _live(lines)["case"] == first  # b2 keeps its case
    _code, _out, lines = _run(tmp_path, project, out="r4", env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b3"))
    assert _live(lines)["case"] == second
    assert registry.case_solutions(channel, first) == {"b2"} and registry.case_solutions(channel, second) == {"b3"}
    assert _shown(channel, first)["solutions"] == ["b2"] and _shown(channel, second)["solutions"] == ["b3"]
    # the edit lineage: an edit of a version of b2's case joins it on b2 only
    digest = registry.document_digest(project.read_bytes())
    edited = ws / "bench" / "edited.json"
    changes = {"base_document_sha256": digest}
    assert registry.cases_with_digest(channel, digest, design=D_A) == sorted([first, second])
    assert registry.cases_with_digest(channel, digest, design=D_A, solution="b2") == [first]
    assert capture._undeclared_case(channel, edited, changes, D_A, "b2") == first
    assert capture._undeclared_case(channel, edited, changes, D_A, "b3") == second
    assert capture._undeclared_case(channel, edited, changes, D_A, "b4") == design_stream_id(edited, D_A)
    assert capture._undeclared_case(channel, edited, changes, D_A) == design_stream_id(edited, D_A)  # two: ambiguous
    # a case none of whose attempts names a solution is anybody's (a run registered before its requirement had one)
    _run(tmp_path, project, out="r5", env=_bound(ws, "d-0b0b0b0b0b0b"))
    other = design_stream_id(project, "d-0b0b0b0b0b0b")
    assert registry.case_solutions(channel, other) == set()
    assert capture._undeclared_case(channel, project, None, "d-0b0b0b0b0b0b", "s1") == other


def test_the_first_solution_keeps_a_file_case_another_solution_also_ran(tmp_path):
    """A per-file case belongs to the solution that created it (``case.json``), not to whichever solutions its
    attempts name: a case two solutions ran (an earlier commit's, or one a run named with ``--case``) stays its
    owner's, and the other solution's runs of the file get their own case. A case an earlier commit wrote without an
    owner belongs to the solution of its oldest attempt that names one."""
    ws = tmp_path / "ws"
    channel = ws / ".os-optics" / "live"
    project = _project(ws)
    first = design_stream_id(project, D_A)
    _run(tmp_path, project, env=_bound(ws, DSH_OSO_DESIGN_VARIANT="s1"))
    _run(tmp_path, project, out="r2", env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b2"), case=first)  # a mixed case
    assert registry.case_solutions(channel, first) == {"s1", "b2"}
    _code, _out, lines = _run(tmp_path, project, out="r3", env=_bound(ws, DSH_OSO_DESIGN_VARIANT="s1"))
    assert _live(lines)["case"] == first  # the owner keeps it
    assert registry.case_owner(channel, first) == "s1"
    _code, _out, lines = _run(tmp_path, project, out="r4", env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b2"))
    assert _live(lines)["case"] == design_stream_id(project, f"{D_A}~b2")
    # a case written without an owner: the oldest attempt that names a solution decides
    case_file = channel / "designs" / first / "case.json"
    doc = json.loads(case_file.read_text(encoding="utf-8"))
    del doc["solution"]
    case_file.write_text(json.dumps(doc), encoding="utf-8")
    assert registry.case_owner(channel, first) == "s1"
    _code, _out, lines = _run(tmp_path, project, out="r5", env=_bound(ws, DSH_OSO_DESIGN_VARIANT="s1"))
    assert _live(lines)["case"] == first
    assert capture._undeclared_case(channel, project, None, D_A, "b2") == design_stream_id(project, f"{D_A}~b2")


def test_two_first_runs_of_two_solutions_on_one_file_never_share_its_case(tmp_path):
    """The owner is decided when the case is created, under its lock: a run of b2 that chose the file's case before
    a run of s1 created it registers in b2's own case, and nothing of it is written into s1's."""
    ws = tmp_path / "ws"
    channel = ws / ".os-optics" / "live"
    project = _project(ws)
    first = design_stream_id(project, D_A)
    real = capture._undeclared_case

    def racing(*args, **kwargs):
        chosen = real(*args, **kwargs)
        assert chosen == first  # nothing on disk yet
        registry.register(channel, chosen, project, project.read_bytes(), design=D_A, solution="s1")  # s1 is first
        return chosen

    with mock.patch.object(capture, "_undeclared_case", side_effect=racing):
        _code, _out, lines = _run(tmp_path, project, env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b2"))
    live = _live(lines)
    assert live["case"] == design_stream_id(project, f"{D_A}~b2") != first
    assert registry.read_attempt(channel, live["case"], 1)["solution"] == "b2"
    assert registry.case_owner(channel, first) == "s1" and registry.attempt_numbers(channel, first) == []
    assert list(registry.read_versions(channel, first)) == ["v1"]


def test_the_first_solution_that_runs_a_case_without_an_owner_takes_it(tmp_path):
    """kit#206: a file's case was created before the requirement had a solution, and its first attempt is still
    running (no end record). The first run of a solution then owns the case, so another solution gets its own."""
    ws = tmp_path / "ws"
    channel = ws / ".os-optics" / "live"
    project = _project(ws)
    first = design_stream_id(project, D_A)
    registry.register(channel, first, project, project.read_bytes(), title="Kept title", design=D_A)
    registry.AttemptWriter(channel, first, "v1").begin({"design": D_A, "run_dir": (tmp_path / "r0").as_posix()})
    assert registry.case_owner(channel, first) is None
    registry.register(channel, first, project, project.read_bytes(), design=D_A, solution="s1")  # it runs now too
    assert registry.case_owner(channel, first) == "s1"
    assert registry.read_case(channel, first)["title"] == "Kept title"
    _code, _out, lines = _run(tmp_path, project, env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b2"))
    assert _live(lines)["case"] == design_stream_id(project, f"{D_A}~b2") != first
    assert registry.case_owner(channel, first) == "s1"


def test_an_edit_of_another_solutions_version_keeps_its_lineage_when_the_base_file_changed(tmp_path):
    """The review's sequence: s1 runs model.json (X); b2 edits it into b2.json; model.json is rewritten (Y); b2 runs
    b2.json. The edit's base X is a version of s1's case only, which b2 does not join, and the base file no longer
    holds X: b2's new case registers a copy of s1's version as its base (``copied_from``), and the run is its child
    (the run is recorded, not refused BASE_NOT_REGISTERED)."""
    from tests.test_live_registry import _edit

    ws = tmp_path / "ws"
    channel = ws / ".os-optics" / "live"
    model = _project(ws, "model.json")
    _code, _out, lines = _run(tmp_path, model, env=_bound(ws, DSH_OSO_DESIGN_VARIANT="s1"))
    first = _live(lines)["case"]
    x = registry.document_digest(model.read_bytes())
    document = json.loads(model.read_text(encoding="utf-8"))
    document["compute_budget"] = {"max_paths": 32}
    b2 = _edit(model, "b2.json", document)
    document["compute_budget"] = {"max_paths": 16}
    model.write_text(json.dumps(document), encoding="utf-8")  # Y: the base file no longer holds X
    code, _out, lines = _run(tmp_path, b2, out="r2", env=_bound(ws, DSH_OSO_DESIGN_VARIANT="b2"))
    assert not [line for line in lines if "error" in line], lines
    live = _live(lines)
    assert live["case"] == design_stream_id(b2, D_A) != first and live["solution"] == "b2"
    assert (live["version"], live["parent"], live["parent_basis"], live["registered_bases"]) == (
        "v2", "v1", "edit-record", ["v1"])
    base = registry.read_versions(channel, live["case"])["v1"]
    assert (base["registered_as"], base["parent"], base["parent_basis"], base["document_sha256"]) == (
        "base", None, "other-case", x)
    assert base["copied_from"] == {"case_id": first, "version_id": "v1"} and base["solution"] == "b2"
    [warning] = _warnings(lines, "BASE_REGISTERED")
    assert warning["copied_from"] == [{"case_id": first, "version_id": "v1"}] and first in warning["message"]
    assert registry.read_attempt(channel, live["case"], 1)["version_id"] == "v2"
    assert registry.case_owner(channel, live["case"]) == "b2"
    assert list(registry.read_versions(channel, first)) == ["v1"]  # s1's case is untouched


def test_records_that_name_no_solution_read_as_none_and_an_earlier_kits_variant_as_its_solution(tmp_path):
    channel = tmp_path / "channel"
    project = _project(tmp_path / "ws")
    _run(tmp_path, project, channel=channel, case="plain")
    shown = _shown(channel, "plain")
    assert (shown["solution"], shown["solutions"], shown["design"]) == (None, [], None)
    assert shown["versions"][0]["solution"] is None and shown["attempts"][0]["solution"] is None
    # records as a kit before solutions wrote them for a bound working copy: design and variant only
    data = project.read_bytes()
    registration = registry.register(channel, "older", project, data, design=D_A, variant="b2")
    writer = registry.AttemptWriter(channel, "older", registration.version_id)
    writer.begin({"design": D_A, "variant": "b2", "started_t": 1.0})
    writer.end(exit_code=0, run_dir="/nowhere", execution_outcome="COMPLETED")
    shown = _shown(channel, "older")
    assert shown["solution"] == "b2" and shown["attempts"][0]["solution"] == "b2"
    assert shown["versions"][0]["solution"] == "b2"
    assert registry.solution_of({"design": D_A}) is None and registry.solution_of({"solution": "x"}) is None


def test_a_node_linked_after_the_end_was_read_reaches_the_reader(tmp_path):
    """The commit of a run writes the node's id on the attempt's end record after the end: the follower reads a
    changed end record again while it is recent (``refresh_ends``), once."""
    channel = tmp_path / "channel"
    project = _project(tmp_path / "ws")
    _run(tmp_path, project, channel=channel, case="lens")
    follower = ChannelFollower(channel)
    follower.poll()
    attempt = follower.cases["lens"].attempts[1]
    assert attempt.end is not None and "node_id" not in attempt.end
    assert follower.refresh_ends(600.0) == []
    assert tree_api._write_link(channel, "lens", 1, NODE) == "lens/1"
    [(case_key, n, end)] = follower.refresh_ends(600.0)
    assert (case_key, n, end["node_id"]) == ("lens", 1, NODE) and attempt.end is end
    assert follower.refresh_ends(600.0) == []
    shown = hub._Attempt("lens", 1, attempt)
    shown.end = attempt.end
    assert shown.node_id == NODE
    # an end record written long ago is not watched (a channel's history costs nothing)
    _run(tmp_path, project, out="r2", channel=channel, case="lens")
    end_file = channel / "designs" / "lens" / "attempts" / "end-2.json"
    os.utime(end_file, (end_file.stat().st_atime - 3600, end_file.stat().st_mtime - 3600))
    old = ChannelFollower(channel)
    old.poll()
    assert old.refresh_ends(600.0) == []
    tree_api._write_link(channel, "lens", 2, NODE)
    assert old.refresh_ends(600.0) == []
    # a note on the end record never replaces what it holds
    assert registry.amend_end(channel, "lens", 2, {"node_id": "cd" * 32, "node_warning": {"code": "X"}}) is True
    amended = registry.read_end(channel, "lens", 2)
    assert amended["node_id"] == NODE and amended["node_warning"] == {"code": "X"}
    assert registry.amend_end(channel, "lens", 9, {"x": 1}) is False


def test_the_hub_passes_a_late_link_on_as_an_attempt_message(tmp_path):
    """A page that saw the attempt end learns the node it became: one ``attempt`` message carrying ``node_id``."""
    channel = tmp_path / "channel"
    _run(tmp_path, _project(tmp_path / "ws"), channel=channel, case="lens")
    home = mock.Mock()
    home.state.subscribe.return_value = queue.Queue()
    home.state.envelope.return_value = {}
    live = hub.LiveHub(channel, home)
    try:
        live._plan_locked = lambda: None  # no session builds: only what the hub reads
        live.poll_once()
        assert live.node_attempts(NODE) == [] and live.case_doc("lens")["attempts"][0]["node_id"] is None
        page: queue.Queue = queue.Queue()
        live.subscribe(page)
        tree_api._write_link(channel, "lens", 1, NODE)
        live._liveness_at = 0.0  # the next poll does its once-a-second part
        live.poll_once()
        messages = []
        while not page.empty():
            messages.append(page.get_nowait()[1])
        [message] = [m for m in messages if m["kind"] == "attempt"]
        assert (message["case_key"], message["attempt"], message["data"]["node_id"]) == ("lens", 1, NODE)
        assert [item["attempt"] for item in live.node_attempts(NODE)] == [1]
        live._liveness_at = 0.0
        live.poll_once()
        assert page.empty()  # said once
    finally:
        live.close()


# ------------------------------------------------------------------------------------------- the channel's workspace

def test_a_workspace_that_only_has_requirements_has_its_own_channel(tmp_path):
    """No workspace-wide tree (``.os-optics/VERSION``): ``.os-optics/designs/`` or ``.os-optics/current.json`` make
    the folder a workspace all the same (``design_scope.is_workspace``), for the channel and the run-directory lock."""
    plain = tmp_path / "plain"
    assert folder_workspace(_project(plain).parent) is None
    assert project_channel(plain / "bench" / "project.json").parent.name == "live"  # the user's cache channel
    assert plain not in project_channel(plain / "bench" / "project.json").parents
    for marker in ("designs", "current", "version"):
        ws = tmp_path / marker
        project = _project(ws)
        store = ws / ".os-optics"
        if marker == "designs":
            design_scope.create_requirement(ws, name="One")
        elif marker == "current":
            store.mkdir()
            (store / "current.json").write_text("{}", encoding="utf-8")  # even one that names nothing
        else:
            store.mkdir()
            (store / "VERSION").write_text('{"schema":"os-optics-kit.tree","schema_version":1}\n', encoding="utf-8")
        assert design_scope.is_workspace(ws)
        assert folder_workspace(project.parent) == ws.resolve() == store_workspace(project)
        assert project_channel(project) == ws.resolve() / ".os-optics" / "live"
        assert ws.resolve() / ".os-optics" / "live" / "run-dirs" in run_dirs_lock_roots(ws / "bench" / "runs" / "r1")


def test_a_requirement_only_workspace_gets_its_live_feed(tmp_path):
    """The run's records land in the workspace's own channel, where a reader of that workspace finds them with their
    progress records."""
    ws = tmp_path / "ws"
    design = _requirement(ws, "s1")
    assert not (ws / ".os-optics" / "VERSION").exists()
    project = _project(ws)
    _run(tmp_path, project)
    channel = default_channel(ws / "bench" / "another.json")  # what a Viewer of any Project of the workspace reads
    assert channel == (ws / ".os-optics" / "live").resolve()
    follower = ChannelFollower(channel)
    events = follower.poll()
    kinds = [event["kind"] for event in events]
    assert kinds.count("progress") >= 3 and kinds[-1] == "end", kinds
    [case] = follower.cases.values()
    assert case.meta["design"] == design and case.meta["solution"] == "s1"
    # a folder that had the cache channel before it became a workspace keeps it (nothing is split in two)
    early = tmp_path / "early"
    first = _project(early)
    _code, _out, lines = _run(tmp_path, first)
    cache = Path(_live(lines)["channel"])
    assert early.resolve() not in cache.parents
    _requirement(early, "s1")
    assert default_channel(first) == cache


# ------------------------------------------------------------------------------------------- a working copy's own work

def test_a_bound_working_copy_records_its_own_work_only(tmp_path, monkeypatch):
    """What ``adopt`` publishes for a binding is what becomes a node of it: a run inside the bound workspace, and
    inside the working copy's folder when the host gave one; a study of a Project of the workspace. The Kit's own
    runs elsewhere (a case verification in a temporary folder) are no nodes of the requirement."""
    ws = tmp_path / "ws"
    folder = ws / "designs" / "expander" / "b2"
    folder.mkdir(parents=True)
    env = {**_bound(ws, DSH_OSO_DESIGN_VARIANT="b2"), "DSH_OSO_DESIGN_DIR": str(folder)}
    scope = record.resolve_scope(None, env)
    assert (scope.bound, scope.dir, scope.solution) == (True, folder, "b2")
    assert record.own_work(scope, run_dir=folder / "runs" / "r1")
    assert not record.own_work(scope, run_dir=ws / "designs" / "expander" / "main" / "runs" / "r1")
    assert not record.own_work(scope, run_dir=tmp_path / "elsewhere" / "r1")
    assert record.own_work(scope, project=ws / "inputs" / "p.json")
    assert not record.own_work(scope, project=tmp_path / "elsewhere" / "p.json")
    no_folder = record.resolve_scope(None, _bound(ws, DSH_OSO_DESIGN_VARIANT="b2"))  # a host without working folders
    assert record.own_work(no_folder, run_dir=ws / "anywhere" / "r1")
    assert not record.own_work(no_folder, run_dir=tmp_path / "elsewhere" / "r1")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    result = tmp_path / "elsewhere" / "summary.json"
    result.parent.mkdir()
    result.write_text("{}", encoding="utf-8")
    with mock.patch("os_optics_kit.tree.commit") as commit:
        assert record.run_node(folder / "p.json", tmp_path / "elsewhere" / "r1", scope) == {}
        assert record.study_node(tmp_path / "elsewhere" / "p.json", result, kind="sweep") == {}
    commit.assert_not_called()
    # outside a host, every run of the workspace's current requirement is its own, wherever it was written
    unbound = record.Scope("d-0c0c0c0c0c0c", None, "s1", ws, False)
    assert record.own_work(unbound, run_dir=tmp_path / "elsewhere" / "r1", project=tmp_path / "elsewhere" / "p.json")
