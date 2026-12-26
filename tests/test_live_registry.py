"""The design-case registry of the live channel (``live/registry.py``) and ``os-optics-kit live case``: registration
and its refusals, lineage, concurrent writers (threads and processes), interrupted writers, liveness, the CLI
documents and the streams earlier kits wrote. No Engine needed (``live run`` uses the stand-in of
test_live_channel.py)."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
import unittest
from unittest import mock

from os_optics_kit import live_tool
from os_optics_kit.live import capture, hub, registry
from os_optics_kit.live.channel import CHANNEL_ENV, ChannelWriter, default_stream_id, file_identity
from os_optics_kit.live.follow import ChannelFollower
from os_optics_kit.study.store import process_state
from tests.test_live_channel import RUN_LIVE_TOOL, fake_env
from tests.workflow_fixtures import ROOT, TempDir, invoke, requires_engine

#: A registration and one attempt in a child process, started when the file ``go`` appears.
WORKER = textwrap.dedent('''
    import json, os, sys, time
    from pathlib import Path
    from os_optics_kit.live import registry
    channel, case_id, project, ready, go = sys.argv[1:6]
    Path(ready).write_text("1")
    while not os.path.exists(go):
        time.sleep(0.002)
    reg = registry.register(channel, case_id, project, Path(project).read_bytes(), agent="P")
    writer = registry.AttemptWriter(channel, case_id, reg.version_id)
    n = writer.begin({"wrapper_pid": os.getpid(), "host": "elsewhere"})
    writer.end(exit_code=0, run_dir="/r", execution_outcome=None)
    print(json.dumps({"version": reg.version_id, "number": reg.number, "attempt": n,
                      "digest": reg.document_sha256}))
''')

#: Holds a case's registry lock until killed.
HOLDER = textwrap.dedent('''
    import sys, time
    from pathlib import Path
    from os_optics_kit.live import registry
    with registry._case_lock(Path(sys.argv[1])):
        print("locked", flush=True)
        time.sleep(600)
''')


def _child_env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), env.get("PYTHONPATH", "")])
    env.pop(CHANNEL_ENV, None)
    return env


def _write(folder: Path, name: str, document) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _lens(n: int, **extra) -> dict:
    return {"schema": "opensci.project", "components": [{"instance_id": "L1", "radius": n}], **extra}


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _register(channel: Path, path: Path, case_id: str = "lens", **kwargs) -> registry.Registration:
    return registry.register(channel, case_id, path, path.read_bytes(), **kwargs)


def _edit(base: Path, name: str, document: dict, *, base_file: str | None = None,
          base_digest: str | None = None, folder: Path | None = None, output_file: str | None = None) -> Path:
    """An edited Project with the parts of the record ``os-optics-kit edit`` writes beside it that the registry reads
    (``base.document_sha256``, ``base.file``, ``output.sha256``)."""
    folder = base.parent if folder is None else folder
    out = _write(folder, name, document)
    digest = base_digest if base_digest is not None else registry.document_digest(base.read_bytes())
    record = {"kind": "os-optics-kit.edit", "ops": [{"op": "set_optical_model_value", "model_id": "L1",
                                                    "path": "/radius", "value": 0}],
              "base": {"document_sha256": digest, "file": base_file if base_file is not None else base.as_posix()},
              "output": {"sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
                         **({"file": output_file} if output_file is not None else {})}}
    _write(folder, f"{Path(name).stem}.changes.json", record)
    return out


def _register_edit(channel: Path, path: Path, case_id: str = "lens", **kwargs) -> registry.Registration:
    """``register`` as ``live run`` calls it: with the edit record beside the Project."""
    data = path.read_bytes()
    changes = registry.edit_record(path, hashlib.sha256(data).hexdigest())
    return registry.register(channel, case_id, path, data, changes=changes, **kwargs)


def _files(folder: Path) -> dict:
    """Every file under ``folder`` with its bytes: what a refusal must leave as it was."""
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(folder.rglob("*"))
            if path.is_file()}


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _assert_whole(test: unittest.TestCase, folder: Path) -> None:
    """Every document of a case reads whole and no temporary file is left behind (Project copies are exact bytes)."""
    for path in folder.rglob("*"):
        test.assertFalse(path.name.startswith("."), path)
        if path.suffix == ".json" and not path.name.endswith(".project.json"):
            test.assertIsInstance(_read(path), dict, path)


def _cli(argv: list[str], env: dict | None = None) -> tuple[int, object, str]:
    out, err = io.StringIO(), io.StringIO()
    with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err), \
            mock.patch.dict(os.environ, env if env is not None else {CHANNEL_ENV: ""}):
        code = live_tool.main(argv)
    text = out.getvalue()
    return code, json.loads(text) if text else None, err.getvalue()


class RegistrationTests(unittest.TestCase):
    def test_serial_versions_retry_and_current(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            first = _write(projects, "sonnar-1.json", _lens(1))
            reg = _register(channel, first, default_title="Sonnar", agent="A1", label="start")
            self.assertEqual((reg.version_id, reg.number, reg.parent, reg.parent_basis, reg.created,
                              reg.current_moved, reg.warnings), ("v1", 1, None, "root", True, True, []))
            folder = channel / "designs" / "lens"
            case = _read(folder / "case.json")
            self.assertEqual((case["schema"], case["schema_version"], case["title"], case["created_by"]),
                             (registry.CASE_SCHEMA, 1, "Sonnar", "A1"))
            self.assertTrue(case["created_at"].endswith("Z"))
            record = _read(folder / "versions" / "v1.json")
            self.assertEqual(record["document_sha256"], registry.document_digest(first.read_bytes()))
            self.assertEqual(record["project_sha256"], hashlib.sha256(first.read_bytes()).hexdigest())
            self.assertEqual((record["project"], record["project_copy"], record["label"], record["agent"]),
                             (first.as_posix(), "versions/v1.project.json", "start", "A1"))
            self.assertEqual((folder / "versions" / "v1.project.json").read_bytes(), first.read_bytes())
            # The next revision, in a new file, is v2 of the same case; its parent is the current version.
            second = _write(projects, "sonnar-2.json", _lens(2))
            reg = _register(channel, second)
            self.assertEqual((reg.version_id, reg.parent, reg.parent_basis), ("v2", "v1", "current"))
            self.assertEqual(registry.read_current(channel, "lens")["version_id"], "v2")
            # Running v1's content again (any file name, any formatting) is another attempt of v1, not a new version.
            again = projects / "copy.json"
            again.write_text(json.dumps(_lens(1), indent=4), encoding="utf-8")
            reg = _register(channel, again)
            self.assertEqual((reg.version_id, reg.created, reg.parent, reg.current_moved), ("v1", False, None, True))
            self.assertEqual(registry.read_current(channel, "lens")["reason"], "run")
            reg = _register(channel, again)  # the same command repeated registers nothing new
            self.assertEqual((reg.version_id, reg.created, reg.current_moved), ("v1", False, False))
            self.assertEqual(list(registry.read_versions(channel, "lens")), ["v1", "v2"])
            # A title given later renames the case; a run without one leaves it.
            _register(channel, second, title="Sonnar f/2.4")
            _register(channel, second, default_title="ignored")
            self.assertEqual(registry.read_case(channel, "lens")["title"], "Sonnar f/2.4")
            # Not a JSON object: its raw bytes are its identity.
            raw = projects / "odd.json"
            raw.write_bytes(b"\xff not json")
            self.assertEqual(_register(channel, raw).version_id, "v3")
            self.assertEqual(registry.document_digest(b"\xff not json"), hashlib.sha256(b"\xff not json").hexdigest())
            _assert_whole(self, folder)

    def test_explicit_parents_versions_and_branches(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            base = _write(projects, "base.json", _lens(1))
            _register(channel, base)
            f_line = _register(channel, _write(projects, "f.json", _lens(2)), keep_current=True)
            self.assertEqual((f_line.version_id, f_line.parent, f_line.current_moved), ("v2", "v1", False))
            self.assertEqual(registry.read_current(channel, "lens")["version_id"], "v1")  # kept
            # An explicit parent by id or by number; by the content of a Project file.
            c_line = _register(channel, _write(projects, "c.json", _lens(3)), parent="v2", version="c-line")
            self.assertEqual((c_line.version_id, c_line.number, c_line.parent, c_line.parent_basis),
                             ("c-line", 3, "v2", "explicit"))
            by_number = _register(channel, _write(projects, "c2.json", _lens(4)), parent="v3")
            self.assertEqual((by_number.version_id, by_number.parent), ("v4", "c-line"))
            by_file = _register(channel, _write(projects, "d.json", _lens(5)), parent_project=projects / "f.json")
            self.assertEqual((by_file.version_id, by_file.parent, by_file.parent_basis), ("v5", "v2", "explicit"))
            root = _register(channel, _write(projects, "r.json", _lens(6)), root=True)
            self.assertEqual((root.parent, root.parent_basis), (None, "root"))
            # Automatic ids skip an id given by hand.
            _register(channel, _write(projects, "x.json", _lens(7)), version="v8")
            self.assertEqual(_register(channel, _write(projects, "y.json", _lens(8))).version_id, "v9")
            # A named version that exists with this content is reused; the same name with other content refused.
            self.assertFalse(_register(channel, projects / "c.json", version="c-line").created)
            numbers = [v["number"] for v in registry.read_versions(channel, "lens").values()]
            self.assertEqual(numbers, sorted(set(numbers)))

    def test_refusals_change_nothing(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            one = _write(projects, "one.json", _lens(1))
            two = _write(projects, "two.json", _lens(2))
            # A parent declared in a case that does not exist: refused without creating the case.
            for kwargs in ({"parent": "v1"}, {"parent_project": one}):
                with self.assertRaises(registry.LiveRunError) as caught:
                    _register(channel, two, **kwargs)
                self.assertEqual((caught.exception.code, caught.exception.details["versions"]),
                                 ("PARENT_NOT_FOUND", []))
            self.assertFalse((channel / "designs" / "lens").exists())
            _register(channel, one)
            folder = channel / "designs" / "lens"
            before = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))
            cases = [
                ({"parent": "v7"}, "PARENT_NOT_FOUND", {"parent": "v7", "versions": ["v1"]}),
                ({"parent_project": _write(projects, "other.json", _lens(9))}, "PARENT_NOT_FOUND",
                 {"parent_project": (projects / "other.json").as_posix(),
                  "document_sha256": registry.document_digest((projects / "other.json").read_bytes())}),
                ({"version": "v1"}, "VERSION_CONFLICT", {"version": "v1"}),
                ({"version": "v2", "parent": "v2"}, "PARENT_IS_SELF", {"version": "v2"}),
                ({"root": True, "parent": "v1"}, "USAGE", {}),
                ({"root": True, "parent_project": one}, "USAGE", {}),
                ({"version": "V2"}, "VERSION_ID_INVALID", {"option": "--version"}),
            ]
            for kwargs, code, details in cases:
                with self.subTest(code=code, kwargs=kwargs), self.assertRaises(registry.LiveRunError) as caught:
                    _register(channel, two, **kwargs)
                self.assertEqual(caught.exception.code, code)
                for key, value in details.items():
                    self.assertEqual(caught.exception.details[key], value, key)
            with self.assertRaises(registry.LiveRunError) as caught:
                _register(channel, two, case_id="Bad/Id")
            self.assertEqual(caught.exception.code, "CASE_ID_INVALID")
            self.assertEqual(sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")), before)
            self.assertEqual(registry.read_current(channel, "lens")["version_id"], "v1")

    def test_no_version_id_ends_in_project(self):
        """``versions/<id>.project.json`` is the Project copy of version <id>: a version ``<id>.project`` would write
        its record over that copy and could never be listed, so such ids are refused wherever a version is named."""
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            _register(channel, _write(projects, "one.json", _lens(1)))
            folder = channel / "designs" / "lens"
            copy = (folder / "versions" / "v1.project.json").read_bytes()
            for kwargs in ({"version": "v1.project"}, {"parent": "v1.project"}):
                with self.subTest(kwargs=kwargs), self.assertRaises(registry.LiveRunError) as caught:
                    _register(channel, _write(projects, "two.json", _lens(2)), **kwargs)
                self.assertEqual(caught.exception.code, "VERSION_ID_INVALID")
                self.assertIn("not ending in .project", str(caught.exception))
            with self.assertRaises(registry.LiveRunError) as caught:
                registry.set_current(channel, "lens", "v1.project")
            self.assertEqual(caught.exception.code, "VERSION_ID_INVALID")
            self.assertEqual((folder / "versions" / "v1.project.json").read_bytes(), copy)
            self.assertEqual(sorted(p.name for p in (folder / "versions").iterdir()), ["v1.json", "v1.project.json"])
            self.assertFalse(registry.valid_version_id("v1.project"))
            self.assertTrue(registry.valid_version_id("v1.projects"))
            # A channel an earlier build of this kit let write such a record: the viewer lists the versions the CLI
            # lists (the record is a Project copy's name, never a version).
            record = {**_read(folder / "versions" / "v1.json"), "version_id": "v1.project", "number": 2}
            (folder / "versions" / "v1.project.json").write_text(json.dumps(record), encoding="utf-8")
            follower = ChannelFollower(channel)
            follower.poll()
            self.assertEqual(list(follower.cases["lens"].versions), list(registry.read_versions(channel, "lens")))
            self.assertEqual(list(registry.read_versions(channel, "lens")), ["v1"])

    def test_parent_mismatch_warns_only_for_declared_parents(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            _register(channel, _write(projects, "a.json", _lens(1)))
            _register(channel, _write(projects, "b.json", _lens(2)))  # v2, parent v1
            _register(channel, _write(projects, "c.json", _lens(3)), root=True)  # v3, the current version
            # b's content again, derived from the current pointer (v3): an attempt of v2, no warning.
            self.assertEqual(_register(channel, projects / "b.json").warnings, [])
            # Declared otherwise: the existing version stays as it is, the run is another attempt of it, a warning.
            for kwargs in ({"parent": "v3"}, {"parent_project": projects / "c.json"}, {"root": True}):
                reg = _register(channel, projects / "b.json", **kwargs)
                self.assertEqual((reg.version_id, reg.parent, reg.created), ("v2", "v1", False))
                [warning] = reg.warnings
                self.assertEqual((warning["code"], warning["recorded_parent"]), ("PARENT_MISMATCH", "v1"))
            self.assertEqual(_register(channel, projects / "b.json", parent="v1").warnings, [])

    def test_set_current(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            _register(channel, _write(projects, "a.json", _lens(1)))
            _register(channel, _write(projects, "b.json", _lens(2)))
            self.assertEqual(registry.set_current(channel, "lens", "v1", "A2"),
                             {"case_id": "lens", "current": "v1", "previous": "v2"})
            current = registry.read_current(channel, "lens")
            self.assertEqual((current["version_id"], current["by"], current["reason"]), ("v1", "A2", "set"))
            # The next run without a declared parent continues from the version set.
            self.assertEqual(_register(channel, _write(projects, "c.json", _lens(3))).parent, "v1")
            for args, code in ((("lens", "v9"), "VERSION_NOT_FOUND"), (("lens", "../x"), "VERSION_NOT_FOUND"),
                               (("nope", "v1"), "CASE_NOT_FOUND"), (("~old", "v1"), "CASE_NOT_FOUND")):
                with self.subTest(args=args), self.assertRaises(registry.LiveRunError) as caught:
                    registry.set_current(channel, *args)
                self.assertEqual(caught.exception.code, code)
            self.assertFalse((channel / "designs" / "nope").exists())


class ConcurrencyTests(unittest.TestCase):
    def test_concurrent_registrations_threads_and_processes(self):
        """8 processes and 8 threads register 5 contents (most of them several times) into one case at once."""
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            files = [_write(projects, f"p{i}.json", _lens(i % 5)) for i in range(16)]
            go = tmp / "go"
            procs = [subprocess.Popen([sys.executable, "-c", WORKER, str(channel), "lens", str(files[i]),
                                       str(tmp / f"ready-{i}"), str(go)], stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True, env=_child_env()) for i in range(8)]
            try:
                deadline = time.monotonic() + 60
                while not all((tmp / f"ready-{i}").exists() for i in range(8)):
                    self.assertLess(time.monotonic(), deadline, "the workers never started")
                    time.sleep(0.01)
                results: list[dict] = []
                errors: list[BaseException] = []
                gate = threading.Barrier(9)

                def thread_worker(path: Path) -> None:
                    try:
                        gate.wait(timeout=30)
                        reg = _register(channel, path, agent="T")
                        writer = registry.AttemptWriter(channel, "lens", reg.version_id)
                        n = writer.begin({"wrapper_pid": os.getpid(), "host": "elsewhere"})
                        writer.end(exit_code=0, run_dir="/r", execution_outcome=None)
                        results.append({"version": reg.version_id, "number": reg.number, "attempt": n,
                                        "digest": reg.document_sha256})
                    except BaseException as exc:  # noqa: BLE001 - reported below
                        errors.append(exc)

                threads = [threading.Thread(target=thread_worker, args=(files[i],)) for i in range(8, 16)]
                for thread in threads:
                    thread.start()
                go.write_text("1", encoding="utf-8")
                gate.wait(timeout=30)
                for thread in threads:
                    thread.join(timeout=60)
                for proc in procs:
                    out, err = proc.communicate(timeout=60)
                    self.assertEqual(proc.returncode, 0, err)
                    results.append(json.loads(out))
            finally:
                for proc in procs:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 16)
            versions = registry.read_versions(channel, "lens")
            # one version per content, numbers 1..5 never shared, every run told the version of its content
            self.assertEqual(len(versions), 5)
            self.assertEqual(sorted(v["number"] for v in versions.values()), [1, 2, 3, 4, 5])
            self.assertEqual(len({v["document_sha256"] for v in versions.values()}), 5)
            for result in results:
                self.assertEqual(versions[result["version"]]["document_sha256"], result["digest"])
                self.assertEqual(versions[result["version"]]["number"], result["number"])
            # every attempt number claimed once
            self.assertEqual(sorted(r["attempt"] for r in results), list(range(1, 17)))
            self.assertEqual(registry.attempt_numbers(channel, "lens"), list(range(1, 17)))
            self.assertIn(registry.read_current(channel, "lens")["version_id"], versions)
            # parents name existing versions and the tree has no cycle
            for record in versions.values():
                seen, node = set(), record
                while node["parent"] is not None:
                    self.assertNotIn(node["version_id"], seen)
                    seen.add(node["version_id"])
                    node = versions[node["parent"]]
            _assert_whole(self, channel / "designs" / "lens")

    def test_concurrent_attempt_claims(self):
        with TempDir() as channel:
            claimed: list[int | None] = []
            gate = threading.Barrier(12)

            def claim() -> None:
                gate.wait(timeout=30)
                writer = registry.AttemptWriter(channel, "lens", "v1")
                claimed.append(writer.begin({"wrapper_pid": os.getpid()}))

            threads = [threading.Thread(target=claim) for _ in range(12)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
            self.assertEqual(sorted(claimed), list(range(1, 13)))
            for n in claimed:
                self.assertEqual(registry.read_attempt(channel, "lens", n)["attempt"], n)
            _assert_whole(self, channel / "designs" / "lens")

    def test_claims_without_hard_links(self):
        with TempDir() as channel:
            with mock.patch("os.link", side_effect=OSError(1, "Operation not permitted")):
                writers = [registry.AttemptWriter(channel, "lens", "v1") for _ in range(3)]
                self.assertEqual([w.begin({"wrapper_pid": 1}) for w in writers], [1, 2, 3])
            self.assertEqual(registry.read_attempt(channel, "lens", 3)["version_id"], "v1")
            _assert_whole(self, channel / "designs" / "lens")
            # A half-written claim (exclusive create, the writer stopped mid-write) reads as "not there yet".
            (channel / "designs" / "lens" / "attempts" / "4.json").write_text('{"schema": "os-optics', "utf-8")
            self.assertIsNone(registry.read_attempt(channel, "lens", 4))
            self.assertEqual([a["attempt"] for a in registry.case_attempts(channel, "lens")], [1, 2, 3])
            self.assertEqual(registry.AttemptWriter(channel, "lens").begin({}), 5)

    def test_a_lock_held_by_a_killed_process_is_released(self):
        with TempDir() as tmp:
            channel = tmp / "channel"
            project = _write(tmp / "projects", "a.json", _lens(1))
            folder = channel / "designs" / "lens"
            folder.mkdir(parents=True)
            holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(folder)], stdout=subprocess.PIPE,
                                      text=True, env=_child_env())
            try:
                self.assertEqual(holder.stdout.readline().strip(), "locked")
                with mock.patch.object(registry, "LOCK_WAIT_S", 0.3):
                    started = time.monotonic()
                    with self.assertRaises(registry.ChannelUnavailable):
                        _register(channel, project)
                    self.assertLess(time.monotonic() - started, 5)
                    # live run: the busy lock is a channel error, so the run goes on without a broadcast
                    out, err = io.StringIO(), io.StringIO()
                    with mock.patch.dict(os.environ, fake_env(tmp, "ok")), \
                            mock.patch("os_optics_kit.live.capture.require_engine"):
                        code = capture.run_stream(project, tmp / "run", channel=channel, case="lens", stdout=out,
                                                  stderr=err)
                    self.assertEqual((code, json.loads(out.getvalue())["status"]), (1, "FAIL"))
                    self.assertEqual(json.loads(err.getvalue().splitlines()[0])["warning"]["code"],
                                     "LIVE_CHANNEL_UNWRITABLE")
                    self.assertEqual(registry.attempt_numbers(channel, "lens"), [])
            finally:
                holder.kill()  # SIGKILL / TerminateProcess: no cleanup runs, the OS drops the lock
                holder.wait()
                holder.stdout.close()
            reg = _register(channel, project)
            self.assertEqual((reg.version_id, reg.created), ("v1", True))


class LivenessTests(unittest.TestCase):
    NOW = 1_000_000.0

    def _status(self, doc, end=None, beat=None, host="here", namespace="ns-here"):
        return registry.attempt_status(doc, end, beat, now=self.NOW, host=host, namespace=namespace)

    def test_ended(self):
        for code, status in ((0, "finished"), (3, "finished"), (130, "cancelled"), (4, "failed"), (1, "finished"),
                             (143, "failed"), (None, "failed"), (True, "failed")):
            self.assertEqual(self._status({}, {"exit_code": code}),
                             {"status": status, "liveness": None, "lost_reason": None}, code)

    def test_heartbeats_of_another_host(self):
        doc = {"schema": registry.ATTEMPT_SCHEMA, "host": "elsewhere", "wrapper_pid": 1, "started_t": self.NOW - 5}
        self.assertEqual(self._status(doc)["liveness"], "starting")
        self.assertEqual(self._status(doc, beat={"t": self.NOW - 1})["liveness"], "alive")
        self.assertEqual(self._status(doc, beat={"t": self.NOW - registry.LATE_S - 1}),
                         {"status": "running", "liveness": "late", "lost_reason": None})
        self.assertEqual(self._status(doc, beat={"t": self.NOW - registry.LOST_S - 1}),
                         {"status": "lost", "liveness": None, "lost_reason": "no-heartbeat"})
        self.assertEqual(self._status({**doc, "started_t": self.NOW - 100})["status"], "lost")
        self.assertEqual(self._status({**doc, "started_t": None})["status"], "lost")

    def test_the_wrapper_process_on_this_host(self):
        here = socket.gethostname()
        _alive, token = process_state(os.getpid())
        doc = {"schema": registry.ATTEMPT_SCHEMA, "host": here, "wrapper_pid": os.getpid(),
               "process_started": token, "process_namespace": "ns-here", "started_t": self.NOW}
        self.assertEqual(self._status(doc, beat={"t": self.NOW}, host=here)["status"], "running")
        # a process that reuses the id is not the wrapper; a wrapper that is gone is lost at once
        if token is not None:
            self.assertEqual(self._status({**doc, "process_started": token + 1}, beat={"t": self.NOW}, host=here),
                             {"status": "lost", "liveness": None, "lost_reason": "process-gone"})
        self.assertEqual(self._status({**doc, "wrapper_pid": _dead_pid()}, beat={"t": self.NOW}, host=here)
                         ["lost_reason"], "process-gone")

    def test_a_wrapper_in_another_process_namespace(self):
        """The same host name in another PID namespace or boot (WSL beside Windows, a sandbox, a container sharing
        the host name): its pid names nothing here, so the attempt is judged by its heartbeat alone; so is one whose
        start names no namespace."""
        here, dead = socket.gethostname(), _dead_pid()
        doc = {"schema": registry.ATTEMPT_SCHEMA, "host": here, "wrapper_pid": dead, "process_started": None,
               "process_namespace": "ns-here", "started_t": self.NOW - 1}
        self.assertEqual(self._status(doc, beat={"t": self.NOW - 1}, host=here)["lost_reason"], "process-gone")
        for other in ({**doc, "process_namespace": "ns-there"}, {**doc, "process_namespace": None},
                      {key: value for key, value in doc.items() if key != "process_namespace"}):
            with self.subTest(namespace=other.get("process_namespace", "absent")):
                self.assertEqual(self._status(other, beat={"t": self.NOW - 1}, host=here),
                                 {"status": "running", "liveness": "alive", "lost_reason": None})
                self.assertEqual(self._status(other, beat={"t": self.NOW - registry.LOST_S - 1}, host=here),
                                 {"status": "lost", "liveness": None, "lost_reason": "no-heartbeat"})

    def test_the_namespace_is_recorded_with_the_attempt(self):
        namespace = registry.process_namespace()
        if sys.platform.startswith("linux") and namespace is not None:
            self.assertRegex(namespace, r"^linux:pid:\[[0-9]+\]:[0-9a-f-]+$")
        elif not sys.platform.startswith("linux"):
            self.assertEqual(namespace, sys.platform)
        with TempDir() as channel:
            writer = registry.AttemptWriter(channel, "lens", "v1")
            self.assertEqual(writer.begin({"wrapper_pid": os.getpid()}), 1)
            self.assertEqual(registry.read_attempt(channel, "lens", 1)["process_namespace"], namespace)
            given = registry.AttemptWriter(channel, "lens", "v1")
            self.assertEqual(given.begin({"process_namespace": "ns-given"}), 2)
            self.assertEqual(registry.read_attempt(channel, "lens", 2)["process_namespace"], "ns-given")

    def test_legacy_attempts(self):
        legacy = {"schema": "os-optics-kit.live.stream", "pid": os.getpid()}
        self.assertEqual(self._status(legacy), {"status": "running", "liveness": "unverified", "lost_reason": None})
        self.assertEqual(self._status({**legacy, "pid": _dead_pid()})["lost_reason"], "process-gone")
        self.assertEqual(self._status({"schema": "os-optics-kit.live.stream"})["status"], "lost")

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_killed_live_run_is_lost(self):
        with TempDir() as tmp:
            project, channel = _write(tmp / "bench", "project.json", _lens(1)), tmp / "channel"
            proc = subprocess.Popen([sys.executable, "-c", RUN_LIVE_TOOL, "run", str(project), "--out-dir",
                                     str(tmp / "run"), "--channel", str(channel), "--case", "lens"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=fake_env(tmp, "wait"))
            events = channel / "designs" / "lens" / "attempts" / "events-1.jsonl"
            try:
                deadline = time.monotonic() + 30
                while not (events.is_file() and events.read_text(encoding="utf-8").count("\n") >= 2):
                    self.assertLess(time.monotonic(), deadline, "the run never reached its wait")
                    time.sleep(0.05)
                [entry] = registry.case_attempts(channel, "lens")
                self.assertEqual((entry["status"], entry["liveness"]), ("running", "alive"))
                self.assertIsNotNone(registry.read_beat(channel, "lens", 1))
            finally:
                proc.kill()  # the wrapper dies without writing its end
                proc.wait()
                doc = registry.read_attempt(channel, "lens", 1)
                if doc is not None:
                    try:
                        os.kill(doc["pid"], signal.SIGKILL)  # its Engine child, in its own session, is not left
                    except OSError:
                        pass
            # The Engine holds the run directory's lock it inherited (kit#148): SIGKILL is sent, not waited for, and
            # that Engine is no child of this process to wait on, so the retry waits for the lock to be free.
            with mock.patch.dict(os.environ, fake_env(tmp, "ok")):
                deadline = time.monotonic() + 30
                while True:
                    try:
                        capture._release(capture._run_dir_lock(tmp / "run"))
                        break
                    except capture.LiveRunError:
                        self.assertLess(time.monotonic(), deadline, "the killed run's Engine kept the directory busy")
                        time.sleep(0.05)
            [entry] = registry.case_attempts(channel, "lens")
            self.assertEqual((entry["status"], entry["lost_reason"]), ("lost", "process-gone"))
            self.assertIsNone(registry.read_end(channel, "lens", 1))
            # the next run of the same content is a retry: attempt 2 of v1, and attempt 1 is superseded
            with mock.patch.dict(os.environ, fake_env(tmp, "ok")), \
                    mock.patch("os_optics_kit.live.capture.require_engine"):
                capture.run_stream(project, tmp / "run", channel=channel, case="lens", stdout=io.StringIO(),
                                   stderr=io.StringIO())
            first, second = registry.case_attempts(channel, "lens")
            self.assertEqual((first["superseded"], second["version_id"], second["status"]), (True, "v1", "finished"))

    def test_an_end_written_meanwhile_wins_over_lost(self):
        with TempDir() as channel:
            writer = registry.AttemptWriter(channel, "lens", "v1")
            writer.begin({"host": "elsewhere", "wrapper_pid": 1, "started_t": 0.0})
            real = registry.read_end
            calls = []

            def read_end(*args):
                calls.append(args)
                if len(calls) == 1:
                    return None  # the end is written just after this first read
                writer.end(exit_code=0, run_dir="/r", execution_outcome="COMPLETED")
                return real(*args)

            with mock.patch.object(registry, "read_end", side_effect=read_end):
                [entry] = registry.case_attempts(channel, "lens")
            self.assertEqual(entry["status"], "finished")


class LineageThroughLiveRunTests(unittest.TestCase):
    """``live run`` end to end with the stand-in Engine: edit-record lineage, undeclared cases, the stderr line."""

    def _run(self, tmp: Path, project: Path, *argv: str) -> tuple[int, dict | None, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, fake_env(tmp, "ok")), mock.patch("sys.stdout", out), \
                mock.patch("sys.stderr", err), mock.patch("os_optics_kit.live.capture.require_engine"):
            code = live_tool.main(["run", str(project), "--out-dir", str(tmp / "runs" / project.stem),
                                   "--channel", str(tmp / "channel"), *argv])
        lines = [json.loads(line) for line in err.getvalue().splitlines() if line.startswith("{")]
        live = next((line["live"] for line in lines if "live" in line), None)
        return code, live, err.getvalue()

    @staticmethod
    def _edited(base: Path, name: str, document: dict) -> Path:
        """An edited Project with the record ``os-optics-kit edit`` writes beside it (the parts the registry reads)."""
        out = _write(base.parent, name, document)
        record = {"kind": "os-optics-kit.edit", "ops": [{"op": "set_optical_model_value", "model_id": "L1",
                                                        "path": "/radius", "value": document["components"][0]}],
                  "base": {"document_sha256": registry.document_digest(base.read_bytes())},
                  "output": {"sha256": hashlib.sha256(out.read_bytes()).hexdigest()}}
        _write(base.parent, f"{Path(name).stem}.changes.json", record)
        return out

    def test_edit_record_lineage_and_undeclared_cases(self):
        with TempDir() as tmp:
            projects = tmp / "projects"
            v1 = _write(projects, "lens-1.json", _lens(1))
            code, live, _err = self._run(tmp, v1, "--case", "lens", "--case-title", "Lens", "--agent", "A1")
            self.assertEqual((code, live["version"], live["parent_basis"], live["attempt"]), (1, "v1", "root", 1))
            other = _write(projects, "other.json", _lens(50))
            self.assertEqual(self._run(tmp, other, "--case", "lens", "--root")[1]["version"], "v2")  # current: v2
            # The edit record names v1 as the base: the parent is v1, not the current v2.
            v3 = self._edited(v1, "lens-2.json", _lens(2))
            code, live, _err = self._run(tmp, v3, "--case", "lens")
            self.assertEqual((live["version"], live["parent"], live["parent_basis"], live["created"]),
                             ("v3", "v1", "edit-record", True))
            changes = registry.read_versions(tmp / "channel", "lens")["v3"]["changes"]
            self.assertEqual((changes["base_document_sha256"], changes["targets"]),
                             (registry.document_digest(v1.read_bytes()), ["L1"]))
            # A client that names no case: its edit's base belongs to exactly one case, so it joins that case.
            v4 = self._edited(v3, "lens-3.json", _lens(3))
            code, live, _err = self._run(tmp, v4)
            self.assertEqual((live["case"], live["version"], live["parent"]), ("lens", "v4", "v3"))
            # No record: the old per-Project-file id, as earlier kits did (one case per Project file).
            lone = _write(projects, "lone.json", _lens(70))
            code, live, _err = self._run(tmp, lone)
            self.assertEqual((live["case"], live["version"]), (default_stream_id(lone), "v1"))
            # A retry: the same file again is attempt 2 of the same version.
            code, live, _err = self._run(tmp, lone)
            self.assertEqual((live["version"], live["attempt"], live["created"]), ("v1", 2, False))

    @requires_engine
    def test_an_edit_of_an_unregistered_base_through_the_cli(self):
        """The review's repro: A is v1 (current) of case c; B is a Project never run there; C is ``os-optics-kit
        edit B``. C's parent is B (registered as a base version), not the current v1. An edit of a base that is gone
        refuses, and declared ancestry recovers."""
        from os_optics_kit import cli

        with TempDir() as tmp:
            projects = tmp / "projects"
            projects.mkdir()
            source = json.loads((ROOT / "cases" / "ideal-lens-focus" / "project.json").read_text(encoding="utf-8"))

            def lens(nm: float, name: str) -> Path:
                document = json.loads(json.dumps(source))
                document["components"][0]["source_model"]["wavelength_nm"] = nm
                return _write(projects, name, document)

            def edit(base: Path, nm: float, name: str) -> Path:
                ops = _write(tmp, f"ops-{name}", [{"op": "set_source_model", "instance_id": "SRC",
                                                    "changes": {"wavelength_nm": nm}}])
                code, _out, err = invoke(cli.main, ["edit", str(base), "--edits", str(ops),
                                                    "--out", str(projects / name)])
                self.assertEqual(code, 0, err)
                return projects / name

            a = lens(532.0, "A.json")
            code, live, _err = self._run(tmp, a, "--case", "c")
            self.assertEqual((live["version"], live["parent_basis"], live["registered_bases"]), ("v1", "root", []))
            b = lens(600.0, "B.json")
            c = edit(b, 633.0, "C.json")
            code, live, err = self._run(tmp, c, "--case", "c")
            self.assertEqual((code, live["version"], live["parent"], live["parent_basis"], live["registered_bases"]),
                             (1, "v3", "v2", "edit-record", ["v2"]))
            warnings = [json.loads(x)["warning"] for x in err.splitlines() if x.startswith('{"warning"')]
            self.assertIn(("BASE_REGISTERED", ["v2"]),
                          [(w["code"], w.get("registered_bases")) for w in warnings])
            channel = tmp / "channel"
            versions = registry.read_versions(channel, "c")
            self.assertEqual((versions["v2"]["registered_as"], versions["v2"]["parent"],
                              versions["v2"]["parent_basis"], versions["v2"]["project"]),
                             ("base", None, "root", b.resolve().as_posix()))
            self.assertEqual(registry.read_current(channel, "c")["version_id"], "v3")
            # an edit of a base that is gone (or holds other content now): refused, nothing written
            e = lens(610.0, "E.json")
            d1, d2 = edit(e, 640.0, "D1.json"), edit(e, 650.0, "D2.json")
            before = _files(channel)
            for change in ("delete", "modify"):
                if change == "delete":
                    e.unlink()
                else:
                    lens(611.0, "E.json")
                with self.subTest(change=change):
                    status, live, err = self._run(tmp, d1, "--case", "c")
                    self.assertEqual((status, live), (4, None))
                    error = json.loads(err)["error"]
                    self.assertEqual((error["code"], error["base_file"], error["versions"]),
                                     ("BASE_NOT_REGISTERED", e.as_posix(), ["v1", "v2", "v3"]))
                    self.assertEqual(_files(channel), before)
                    self.assertFalse((tmp / "runs" / "D1").exists())
            code, live, _err = self._run(tmp, d1, "--case", "c", "--root")
            self.assertEqual((code, live["version"], live["parent"], live["parent_basis"]), (1, "v4", None, "root"))
            code, live, _err = self._run(tmp, d2, "--case", "c", "--parent", "v1")
            self.assertEqual((code, live["version"], live["parent"], live["parent_basis"]),
                             (1, "v5", "v1", "explicit"))
            # a further edit of the registered base links to it; a Project without a record follows current
            code, live, _err = self._run(tmp, edit(b, 700.0, "F.json"), "--case", "c")
            self.assertEqual((live["version"], live["parent"], live["registered_bases"]), ("v6", "v2", []))
            code, live, _err = self._run(tmp, lens(710.0, "G.json"), "--case", "c")
            self.assertEqual((live["version"], live["parent"], live["parent_basis"]), ("v7", "v6", "current"))
            # an edit of an edit, neither base registered: both registered, oldest first
            x = lens(720.0, "X.json")
            z = edit(edit(x, 730.0, "Y.json"), 740.0, "Z.json")
            code, live, _err = self._run(tmp, z, "--case", "c")
            self.assertEqual((live["version"], live["parent"], live["registered_bases"]), ("v10", "v9", ["v8", "v9"]))
            versions = registry.read_versions(channel, "c")
            self.assertEqual((versions["v8"]["parent_basis"], versions["v9"]["parent"]), ("root", "v8"))

    def test_refusals_through_the_cli_start_nothing(self):
        with TempDir() as tmp:
            projects = tmp / "projects"
            one = _write(projects, "one.json", _lens(1))
            self._run(tmp, one, "--case", "lens")
            two = _write(projects, "two.json", _lens(2))
            for argv, code in ((["--parent", "v9"], "PARENT_NOT_FOUND"),
                               (["--parent-project", str(_write(projects, "x.json", _lens(9)))], "PARENT_NOT_FOUND"),
                               (["--version", "v1"], "VERSION_CONFLICT"),
                               (["--version", "b", "--parent", "b"], "PARENT_IS_SELF"),
                               (["--root", "--parent", "v1"], "USAGE")):
                with self.subTest(code=code):
                    status, live, err = self._run(tmp, two, "--case", "lens", *argv)
                    self.assertEqual((status, live), (4, None))
                    self.assertEqual(json.loads(err)["error"]["code"], code)
            self.assertFalse((tmp / "runs" / "two").exists())
            self.assertEqual(registry.attempt_numbers(tmp / "channel", "lens"), [1])
            # a parent in another case: the case is not created
            status, _live, err = self._run(tmp, two, "--case", "fresh", "--parent", "v1")
            self.assertEqual((status, json.loads(err)["error"]["code"]), (4, "PARENT_NOT_FOUND"))
            self.assertFalse((tmp / "channel" / "designs" / "fresh").exists())
            # and the parent-mismatch warning is a warning line, the run goes on
            status, live, err = self._run(tmp, one, "--case", "lens", "--root", "--label", "again")
            self.assertEqual((status, live["version"]), (1, "v1"))
            self.assertNotIn("PARENT_MISMATCH", err)  # v1 is a root: declaring --root agrees
            three = _write(projects, "three.json", _lens(3))
            self._run(tmp, three, "--case", "lens", "--root")
            status, live, err = self._run(tmp, three, "--case", "lens", "--parent", "v1")
            self.assertEqual((status, live["version"], live["parent"]), (1, "v2", None))
            self.assertIn('"PARENT_MISMATCH"', err)


class CaseDocumentTests(unittest.TestCase):
    def _channel(self, tmp: Path) -> Path:
        """lens: v1 (root, CURRENT) with children v2 (two attempts) and v3; v4 under v2. zoom: one version."""
        channel, projects = tmp / "channel", tmp / "projects"
        _register(channel, _write(projects, "a.json", _lens(1)), default_title="Lens", agent="A1")
        _register(channel, _write(projects, "b.json", _lens(2)), label="thinner")
        _register(channel, _write(projects, "c.json", _lens(3)), parent="v1")
        _register(channel, _write(projects, "d.json", _lens(4)), parent="v2")
        registry.set_current(channel, "lens", "v1")
        run = tmp / "run"
        run.mkdir()
        (run / "manifest.json").write_text("{}", encoding="utf-8")
        now = time.time()
        for version_id, end in (("v2", 1), ("v2", None), ("v1", 0), ("v4", None)):
            writer = registry.AttemptWriter(channel, "lens", version_id)
            writer.begin({"agent": "A2" if version_id == "v4" else "A1", "label": None, "host": "elsewhere",
                          "wrapper_pid": 1, "started_at": "2026-01-01T00:00:00.000Z", "started_t": now,
                          "run_dir": run.as_posix()})
            writer.beat()
            if end is not None:
                writer.end(exit_code=end, run_dir=run.as_posix(), execution_outcome="COMPLETED",
                           run_manifest=file_identity(run / "manifest.json") if end == 0 else None)
        time.sleep(0.01)
        _register(channel, _write(projects, "z.json", _lens(9)), case_id="zoom", default_title="Zoom")
        return channel

    def test_case_tree(self):
        with TempDir() as tmp:
            channel = self._channel(tmp)
            document = registry.case_tree(channel, "lens")
            self.assertEqual(document["tree"], [
                "v1 · root · a3 finished 0 · CURRENT",
                "├─ v2 thinner · current · a1 finished 1, a2 running",
                "│  └─ v4 · explicit · a4 running",
                "└─ v3 · explicit",
            ])
            case = document["case"]
            self.assertEqual((case["case_key"], case["legacy"], case["title"], case["created_by"]),
                             ("lens", False, "Lens", "A1"))
            self.assertEqual((case["current"]["version_id"], case["current"]["number"], case["current"]["reason"]),
                             ("v1", 1, "set"))
            rows = {row["version_id"]: row for row in case["versions"]}
            self.assertEqual(list(rows), ["v1", "v2", "v3", "v4"])
            self.assertEqual((rows["v1"]["children"], rows["v2"]["children"]), (["v2", "v3"], ["v4"]))
            attempt = rows["v1"]["attempts"][0]
            self.assertEqual((attempt["attempt_key"], attempt["status"], attempt["result"], attempt["exit_code"]),
                             ("lens/3", "finished", "recorded", 0))
            self.assertEqual([a["result"] for a in rows["v2"]["attempts"]], ["none", "none"])
            self.assertEqual(case["unversioned_attempts"], [])
            # another run moved into the run directory: the attempt's result is no longer there
            time.sleep(0.01)
            (tmp / "run" / "manifest.json").write_text('{"other": 1}', encoding="utf-8")
            v1 = registry.case_tree(channel, "lens")["case"]["versions"][0]
            self.assertEqual(v1["attempts"][0]["result"], "replaced")
            self.assertIsNone(registry.case_tree(channel, "nope"))
            self.assertIsNone(registry.case_tree(channel, "~nope"))

    def test_a_deep_serial_chain(self):
        """A serial chain is as deep as it is long: drawn without recursion (Python's limit is about 1000 frames)."""
        depth = 1500
        with TempDir() as tmp:
            channel = tmp / "channel"
            _register(channel, _write(tmp / "projects", "a.json", _lens(1)))
            folder = channel / "designs" / "lens" / "versions"
            record = _read(folder / "v1.json")
            for number in range(2, depth + 1):  # written directly: registering each would take half a minute
                _write(folder, f"v{number}.json", {**record, "version_id": f"v{number}", "number": number,
                                                   "parent": f"v{number - 1}", "parent_basis": "current"})
            registry.set_current(channel, "lens", f"v{depth}")
            tree = registry.case_tree(channel, "lens")["tree"]
            self.assertEqual(len(tree), depth)
            self.assertEqual(tree[:3], ["v1 · root", "└─ v2 · current", "   └─ v3 · current"])
            self.assertEqual(tree[-1], "   " * (depth - 2) + f"└─ v{depth} · current · CURRENT")
            code, shown, _err = _cli(["case", "show", "lens", "--channel", str(channel)])
            self.assertEqual((code, len(shown["tree"])), (0, depth))

    def test_superseded_retry(self):
        with TempDir() as tmp:
            channel = self._channel(tmp)
            writer = registry.AttemptWriter(channel, "lens", "v4")  # a retry of v4 while attempt 4 still runs
            writer.begin({"host": "elsewhere", "wrapper_pid": 1, "started_t": time.time()})
            entries = {a["attempt"]: a for a in registry.case_attempts(channel, "lens")}
            self.assertEqual((entries[4]["superseded"], entries[5]["superseded"], entries[2]["superseded"]),
                             (True, False, False))
            self.assertIn("a4 running superseded", registry.case_tree(channel, "lens")["tree"][2])

    def test_case_list(self):
        with TempDir() as tmp:
            channel = self._channel(tmp)
            document = registry.case_list(channel)
            self.assertEqual(document["channel"], channel.as_posix())
            lens, zoom = document["cases"]
            self.assertEqual((lens["case_key"], lens["title"], lens["current"], lens["versions"], lens["attempts"],
                              lens["running"], lens["agents"]),
                             ("lens", "Lens", {"version_id": "v1", "number": 1}, 4, 4, 2, ["A2", "A1"]))
            self.assertEqual(lens["latest"], {"attempt": 4, "version_id": "v4", "status": "running",
                                              "started_at": "2026-01-01T00:00:00.000Z", "finished_at": None,
                                              "result": "none"})
            self.assertEqual((zoom["case_key"], zoom["attempts"], zoom["latest"], zoom["current"]["version_id"]),
                             ("zoom", 0, None, "v1"))
            # archived as the viewer archives it: no file of the case newer than RETENTION_S
            self.assertEqual([c["archived"] for c in document["cases"]], [False, False])
            stale = time.time() - registry.RETENTION_S - 60
            for path in registry.case_folders(channel, "zoom"):
                for each in path.iterdir():
                    os.utime(each, (stale, stale))
            self.assertEqual([(c["case_key"], c["archived"]) for c in registry.case_list(channel)["cases"]],
                             [("lens", False), ("zoom", True)])
            self.assertFalse(registry.case_list(channel, now=stale + 60)["cases"][1]["archived"])
            # the hub archives with the same rule and the same constant
            self.assertIs(hub.RETENTION_S, registry.RETENTION_S)

    def test_cli_documents(self):
        with TempDir() as tmp:
            channel = self._channel(tmp)
            code, listing, _err = _cli(["case", "list", "--channel", str(channel)])
            self.assertEqual((code, [c["case_key"] for c in listing["cases"]]), (0, ["lens", "zoom"]))
            # the environment names the channel when no option does
            code, listing, _err = _cli(["case", "list"], {CHANNEL_ENV: str(channel)})
            self.assertEqual((code, len(listing["cases"])), (0, 2))
            # --project: the channel `live run` uses for that Project (here: the environment's)
            code, shown, _err = _cli(["case", "show", "lens", "--project", str(tmp / "projects" / "a.json")],
                                     {CHANNEL_ENV: str(channel)})
            self.assertEqual((code, shown["case"]["case_id"], len(shown["tree"])), (0, "lens", 4))
            code, done, _err = _cli(["case", "current", "lens", "v4", "--channel", str(channel), "--agent", "A9"])
            self.assertEqual((code, done), (0, {"case_id": "lens", "current": "v4", "previous": "v1"}))
            self.assertEqual(registry.read_current(channel, "lens")["by"], "A9")
            for argv, code_expected in ((["case", "show", "nope", "--channel", str(channel)], "CASE_NOT_FOUND"),
                                        (["case", "current", "nope", "v1", "--channel", str(channel)],
                                         "CASE_NOT_FOUND"),
                                        (["case", "current", "lens", "v99", "--channel", str(channel)],
                                         "VERSION_NOT_FOUND"),
                                        (["case", "list"], "USAGE"),
                                        (["case"], "USAGE"),
                                        (["case", "list", "--channel", str(channel), "--project", "p.json"], "USAGE")):
                with self.subTest(argv=argv):
                    code, out, err = _cli(argv)
                    self.assertEqual((code, out), (4, None))
                    self.assertEqual(json.loads(err)["error"]["code"], code_expected)


class BaseRegistrationTests(unittest.TestCase):
    """An edit record names the content its Project was edited from. The case holds it: that version is the parent.
    It does not, but the base file still holds it: the base is registered as a version first. Neither: refused
    (BASE_NOT_REGISTERED), never the current version (that ancestry would be false)."""

    def test_an_unregistered_base_is_registered_first(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            _register(channel, _write(projects, "a.json", _lens(1)), agent="A1")  # v1, current
            base = _write(projects, "b.json", _lens(2))  # never run in this case
            edited = _edit(base, "c.json", _lens(3))
            reg = _register_edit(channel, edited, agent="A2")
            self.assertEqual((reg.version_id, reg.parent, reg.parent_basis, reg.created, reg.registered_bases),
                             ("v3", "v2", "edit-record", True, ["v2"]))
            [warning] = reg.warnings
            self.assertEqual((warning["code"], warning["registered_bases"], warning["base_files"]),
                             ("BASE_REGISTERED", ["v2"], [base.resolve().as_posix()]))
            versions = registry.read_versions(channel, "lens")
            v2 = versions["v2"]
            self.assertEqual((v2["registered_as"], v2["parent"], v2["parent_basis"], v2["label"], v2["agent"],
                              v2["project"], v2["changes"]),
                             ("base", None, "root", None, "A2", base.resolve().as_posix(), None))
            self.assertEqual(v2["document_sha256"], registry.document_digest(base.read_bytes()))
            folder = channel / "designs" / "lens"
            self.assertEqual((folder / "versions" / "v2.project.json").read_bytes(), base.read_bytes())
            self.assertNotIn("registered_as", versions["v3"])
            self.assertEqual(versions["v3"]["changes"]["base_file"], base.as_posix())
            # a base has no attempt and never moves the current pointer; the run's own version does
            self.assertEqual(registry.attempt_numbers(channel, "lens"), [])
            self.assertEqual(registry.read_current(channel, "lens")["version_id"], "v3")
            self.assertEqual(registry.case_tree(channel, "lens")["tree"],
                             ["v1 · root", "v2 · root · base", "└─ v3 · edit-record · CURRENT"])
            _assert_whole(self, folder)
            # a retry of the edited content needs no base, even once the base file is gone
            base.unlink()
            again = _register_edit(channel, edited)
            self.assertEqual((again.version_id, again.created, again.registered_bases, again.warnings),
                             ("v3", False, [], []))
            # a later edit of the registered base links to it directly
            second = _edit(_write(projects, "b.json", _lens(2)), "d.json", _lens(4))
            reg = _register_edit(channel, second)
            self.assertEqual((reg.version_id, reg.parent, reg.parent_basis, reg.registered_bases),
                             ("v4", "v2", "edit-record", []))

    def test_bases_of_bases(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            first = _write(projects, "a.json", _lens(1))
            _register(channel, first)  # v1
            # an edit of an edit, neither base registered: both are, oldest first, each linked to its own base
            x = _write(projects, "x.json", _lens(10))
            y = _edit(x, "y.json", _lens(11))
            z = _edit(y, "z.json", _lens(12))
            reg = _register_edit(channel, z)
            versions = registry.read_versions(channel, "lens")
            self.assertEqual((reg.version_id, reg.parent, reg.registered_bases), ("v4", "v3", ["v2", "v3"]))
            self.assertEqual([(v, versions[v]["parent"], versions[v]["parent_basis"]) for v in ("v2", "v3")],
                             [("v2", None, "root"), ("v3", "v2", "edit-record")])
            self.assertEqual(versions["v3"]["changes"]["base_document_sha256"], versions["v2"]["document_sha256"])
            # a base edited from a version of the case links to that version
            s1 = _edit(first, "s.json", _lens(20))
            s2 = _edit(s1, "s2.json", _lens(21))
            reg = _register_edit(channel, s2)
            versions = registry.read_versions(channel, "lens")
            self.assertEqual((reg.parent, reg.registered_bases), ("v5", ["v5"]))
            self.assertEqual((versions["v5"]["parent"], versions["v5"]["parent_basis"]), ("v1", "edit-record"))
            # a base whose own base is gone: registered, its parent unknown (derived from content not available)
            p = _write(projects, "p.json", _lens(30))
            q = _edit(p, "q.json", _lens(31))
            r = _edit(q, "r.json", _lens(32))
            p.unlink()
            reg = _register_edit(channel, r)
            versions = registry.read_versions(channel, "lens")
            [base_id] = reg.registered_bases
            self.assertEqual((versions[base_id]["parent"], versions[base_id]["parent_basis"]), (None, "unknown"))
            self.assertIn(f"{base_id} · unknown · base", registry.case_tree(channel, "lens")["tree"])
            # a cycle of records (k says it came from l, l from k): followed once, never forever
            k_doc, l_doc = _lens(40), _lens(41)
            k_path, l_path = projects / "k.json", projects / "l.json"
            k = _edit(_write(projects, "l.json", l_doc), "k.json", k_doc)
            _edit(k, "l.json", l_doc)
            self.assertEqual(registry.edit_record(l_path, hashlib.sha256(l_path.read_bytes()).hexdigest())
                             ["base_document_sha256"], registry.document_digest(k_path.read_bytes()))
            j = _edit(k, "j.json", _lens(42))
            reg = _register_edit(channel, j)
            versions = registry.read_versions(channel, "lens")
            older, newer = reg.registered_bases
            self.assertEqual((versions[newer]["project"], versions[newer]["parent"]), (k.resolve().as_posix(), older))
            self.assertEqual((versions[older]["project"], versions[older]["parent"],
                              versions[older]["parent_basis"]), (l_path.resolve().as_posix(), None, "unknown"))

    def test_the_depth_is_bounded(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            chain = [_write(projects, "e0.json", _lens(100))]
            for i in range(1, 21):
                chain.append(_edit(chain[-1], f"e{i}.json", _lens(100 + i)))
            reg = _register_edit(channel, chain[-1])
            self.assertEqual(len(reg.registered_bases), registry.BASE_DEPTH)
            versions = registry.read_versions(channel, "lens")
            oldest = versions[reg.registered_bases[0]]
            self.assertEqual((oldest["project"], oldest["parent"], oldest["parent_basis"]),
                             (chain[20 - registry.BASE_DEPTH].resolve().as_posix(), None, "unknown"))
            self.assertEqual(reg.parent, reg.registered_bases[-1])

    def test_no_op_edits_and_the_ordinary_default(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            _register(channel, _write(projects, "a.json", _lens(1)))
            # no edit record: the current version, as before
            reg = _register_edit(channel, _write(projects, "b.json", _lens(2)))
            self.assertEqual((reg.version_id, reg.parent, reg.parent_basis), ("v2", "v1", "current"))
            # a record whose base is this very content (a no-op edit): as if there were none, even with its base gone
            same = _lens(3)
            noop = _edit(_write(projects, "gone.json", same), "c.json", same)
            (projects / "gone.json").unlink()
            reg = _register_edit(channel, noop)
            self.assertEqual((reg.version_id, reg.parent, reg.parent_basis, reg.registered_bases),
                             ("v3", "v2", "current", []))
            # a declared parent wins over the edit record (whose base is gone)
            base = _write(projects, "gone2.json", _lens(4))
            edited = _edit(base, "d.json", _lens(5))
            base.unlink()
            reg = _register_edit(channel, edited, parent="v1")
            self.assertEqual((reg.parent, reg.parent_basis, reg.registered_bases), ("v1", "explicit", []))

    def test_a_base_that_is_gone_refuses_and_writes_nothing(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            _register(channel, _write(projects, "a.json", _lens(1)))
            base = _write(projects, "b.json", _lens(2))
            edited = _edit(base, "c.json", _lens(3))
            other = _edit(base, "c2.json", _lens(4))
            digest = registry.document_digest(base.read_bytes())
            folder = channel / "designs" / "lens"
            before = _files(folder)
            for change in ("delete", "modify"):
                if change == "delete":
                    base.unlink()
                else:
                    _write(projects, "b.json", _lens(99))  # the file now holds other content
                with self.subTest(change=change), self.assertRaises(registry.LiveRunError) as caught:
                    _register_edit(channel, edited)
                error = caught.exception.as_dict()
                self.assertEqual((error["code"], error["case_id"], error["base_document_sha256"],
                                  error["base_file"], error["versions"]),
                                 ("BASE_NOT_REGISTERED", "lens", digest, base.as_posix(), ["v1"]))
                self.assertIn("--parent VERSION or --parent-project FILE, or start a new root with --root",
                              error["message"])
                self.assertEqual(_files(folder), before)
            # declared ancestry recovers
            reg = _register_edit(channel, edited, root=True)
            self.assertEqual((reg.version_id, reg.parent, reg.parent_basis), ("v2", None, "root"))
            reg = _register_edit(channel, other, parent="v1")
            self.assertEqual((reg.version_id, reg.parent, reg.parent_basis), ("v3", "v1", "explicit"))
            # a new case is refused without being created
            with self.assertRaises(registry.LiveRunError) as caught:
                _register_edit(channel, edited, case_id="fresh")
            self.assertEqual((caught.exception.code, caught.exception.details["versions"]),
                             ("BASE_NOT_REGISTERED", []))
            self.assertFalse((channel / "designs" / "fresh").exists())

    def test_a_run_nobody_can_be_asked_about_is_registered_without_a_parent(self):
        """kit#205: an ordinary run (fed or published by itself) whose edit's base is gone still gets its version. Its
        ancestry is unknown, never the current version, and a retry finds the same version."""
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            _register(channel, _write(projects, "a.json", _lens(1)))
            base = _write(projects, "b.json", _lens(2))
            edited = _edit(base, "c.json", _lens(3))
            base.unlink()
            for case_id, version in (("lens", "v2"), ("fresh", "v1")):
                with self.subTest(case=case_id):
                    reg = _register_edit(channel, edited, case_id=case_id, require_base=False)
                    self.assertEqual((reg.version_id, reg.parent, reg.parent_basis, reg.created),
                                     (version, None, "unknown", True))
                    [warning] = reg.warnings
                    self.assertEqual((warning["code"], warning["base_file"]), ("BASE_NOT_REGISTERED", base.as_posix()))
                    again = _register_edit(channel, edited, case_id=case_id, require_base=False)
                    self.assertEqual((again.version_id, again.parent_basis, again.created, again.warnings),
                                     (version, "unknown", False, []))

    def test_a_relative_base_file_resolves_beside_the_record(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            _register(channel, _write(projects, "a.json", _lens(1)))
            base = _write(projects, "b.json", _lens(2))
            edited = _edit(base, "c.json", _lens(3), base_file="b.json")  # as `edit b.json ...` run in projects/
            elsewhere = tmp / "elsewhere"
            elsewhere.mkdir()
            cwd = os.getcwd()
            os.chdir(elsewhere)
            try:
                reg = _register_edit(channel, edited)
            finally:
                os.chdir(cwd)
            self.assertEqual((reg.parent, reg.registered_bases), ("v2", ["v2"]))
            self.assertEqual(registry.read_versions(channel, "lens")["v2"]["project"], base.resolve().as_posix())


    def test_a_relative_base_file_resolves_against_the_folder_the_edit_ran_in(self):
        """`edit bases/b.json --out projects/sub/c.json` run in the parent folder, then `live run c.json` run in
        projects/sub: base.file is relative to where the edit ran, which its relative output name tells."""
        with TempDir() as tmp:
            channel = tmp / "channel"
            _register(channel, _write(tmp / "projects" / "sub", "a.json", _lens(1)))
            base = _write(tmp / "bases", "b.json", _lens(2))
            edited = _edit(base, "c.json", _lens(3), base_file="bases/b.json", folder=tmp / "projects" / "sub",
                           output_file="projects/sub/c.json")
            cwd = os.getcwd()
            os.chdir(tmp / "projects" / "sub")
            try:
                reg = _register_edit(channel, edited)
            finally:
                os.chdir(cwd)
            self.assertEqual((reg.parent, reg.parent_basis, reg.registered_bases), ("v2", "edit-record", ["v2"]))
            self.assertEqual(registry.read_versions(channel, "lens")["v2"]["project"], base.resolve().as_posix())


class ResultStateTests(unittest.TestCase):
    """An attempt's result is its version's only while the run directory holds the manifest it wrote, of the bytes
    it registered: "recorded", else "replaced", "other-input" or "none" (``registry.result_state``)."""

    @staticmethod
    def _run_dir(run: Path, project: bytes, listed: bytes | None = None) -> dict:
        """A run directory as the Engine writes it (project.json and a manifest naming it); its manifest identity."""
        run.mkdir(parents=True, exist_ok=True)
        (run / "project.json").write_bytes(project)
        sha = hashlib.sha256(project if listed is None else listed).hexdigest()
        (run / "manifest.json").write_text(json.dumps({"t": time.time_ns(), "files": [
            {"name": "project.json", "role": "project", "sha256": sha}]}), encoding="utf-8")
        return file_identity(run / "manifest.json")

    def test_result_states(self):
        with TempDir() as tmp:
            run = tmp / "run"
            registered = b'{"a": 1}'
            sha = hashlib.sha256(registered).hexdigest()
            doc = {"schema": registry.ATTEMPT_SCHEMA, "project_sha256": sha}
            end = {"run_manifest": self._run_dir(run, registered), "run_project_sha256": sha,
                   "input_binding": "exact"}

            def state(end_doc=end, attempt=doc):
                return registry.result_state(end_doc, run.as_posix(), attempt)

            self.assertEqual(state(), "recorded")
            self.assertEqual(state({**end, "run_manifest": None}), "none")
            self.assertEqual(state({**end, "input_binding": "changed"}), "other-input")
            # project.json replaced under the same manifest
            (run / "project.json").write_bytes(b'{"a": 2}')
            self.assertEqual(state(), "other-input")
            (run / "project.json").write_bytes(registered)
            self.assertEqual(state(), "recorded")
            # a manifest whose project entry names other content
            end = {**end, "run_manifest": self._run_dir(run, registered, listed=b'{"a": 2}')}
            self.assertEqual(state(end), "other-input")
            # the Engine's own form of the registered Project (not its bytes) is bound by run_project_sha256
            engine_form = b'{\n  "a": 1.0\n}\n'
            end = {"run_manifest": self._run_dir(run, engine_form),
                   "run_project_sha256": hashlib.sha256(engine_form).hexdigest(), "input_binding": "exact"}
            self.assertEqual(state(end), "recorded")
            # without the end's check (an attempt of the first version of this layout) the raw bytes are the measure
            self.assertEqual(state({"run_manifest": end["run_manifest"]}), "other-input")
            # a legacy stream's attempt: its raw project_sha256 is not compared, its manifest alone decides
            legacy = {"schema": "os-optics-kit.live.stream", "project_sha256": sha}
            self.assertEqual(state({"run_manifest": end["run_manifest"]}, legacy), "recorded")
            # another run moved in: replaced, whatever its binding said
            self._run_dir(run, registered)
            self.assertEqual(state({**end, "input_binding": "changed"}), "replaced")

    def test_case_show_and_list_name_other_input(self):
        with TempDir() as tmp:
            channel, run = tmp / "channel", tmp / "run"
            project = _write(tmp / "projects", "a.json", _lens(1))
            reg = _register(channel, project)
            registered = project.read_bytes()
            identity = self._run_dir(run, registered)
            for binding in ("exact", "changed"):
                writer = registry.AttemptWriter(channel, "lens", reg.version_id)
                writer.begin({"project_sha256": hashlib.sha256(registered).hexdigest(), "run_dir": run.as_posix(),
                              "host": "elsewhere", "wrapper_pid": 1, "started_t": time.time()})
                writer.end(exit_code=0, run_dir=run.as_posix(), execution_outcome="COMPLETED", run_manifest=identity,
                           run_project_sha256=hashlib.sha256(registered).hexdigest(), input_binding=binding)
            attempts = registry.case_tree(channel, "lens")["case"]["versions"][0]["attempts"]
            self.assertEqual([a["result"] for a in attempts], ["recorded", "other-input"])
            self.assertEqual(registry.case_list(channel)["cases"][0]["latest"]["result"], "other-input")
            self.assertEqual(registry.case_tree(channel, "lens")["tree"],
                             ["v1 · root · a1 finished 0, a2 finished 0 other-input · CURRENT"])
            code, shown, _err = _cli(["case", "show", "lens", "--channel", str(channel)])
            self.assertEqual((code, [a["result"] for a in shown["case"]["versions"][0]["attempts"]]),
                             (0, ["recorded", "other-input"]))


class LegacyStreamTests(unittest.TestCase):
    def test_streams_of_earlier_kits_read_as_cases(self):
        with TempDir() as tmp:
            channel = tmp / "channel"
            run = tmp / "run"
            run.mkdir()
            (run / "manifest.json").write_text("{}", encoding="utf-8")
            first = ChannelWriter(channel, "bench-abc123")
            first.begin({"label": "bench", "agent": "A1", "project_name": "Bench", "project": "/p/project.json",
                         "run_dir": run.as_posix(), "started_at": "2026-01-01T00:00:00.000Z", "pid": _dead_pid()})
            first.event({"event": "progress"})
            first.end(exit_code=0, run_dir=run.as_posix(), execution_outcome="COMPLETED",
                      run_manifest=file_identity(run / "manifest.json"))
            second = ChannelWriter(channel, "bench-abc123")
            second.begin({"label": "bench", "agent": "A1", "project_name": "Bench", "project": "/p/project.json",
                          "run_dir": "/elsewhere", "started_at": "2026-01-01T00:01:00.000Z", "pid": os.getpid()})
            gone = ChannelWriter(channel, "gone")
            gone.begin({"started_at": "2025-12-31T00:00:00.000Z", "pid": _dead_pid()})
            self.assertEqual(registry.legacy_stream_ids(channel), ["bench-abc123", "gone"])
            self.assertEqual(registry.legacy_attempt_numbers(channel, "bench-abc123"), [1, 2])
            # attempt 1 holds what its end record says; attempt 2 the stream document's full metadata
            earlier = registry.legacy_attempt(channel, "bench-abc123", 1)
            self.assertEqual((earlier["run_dir"], earlier["agent"], earlier.get("pid")), (run.as_posix(), "A1", None))
            self.assertEqual(registry.legacy_attempt(channel, "bench-abc123", 2)["pid"], os.getpid())
            document = registry.case_tree(channel, "~bench-abc123")
            case = document["case"]
            self.assertEqual((case["case_key"], case["case_id"], case["legacy"], case["title"], case["created_by"],
                              case["versions"], case["current"]),
                             ("~bench-abc123", "bench-abc123", True, "Bench", "A1", [], None))
            a1, a2 = case["unversioned_attempts"]
            self.assertEqual((a1["attempt_key"], a1["status"], a1["result"], a1["version_id"]),
                             ("~bench-abc123/1", "finished", "recorded", None))
            self.assertEqual((a2["status"], a2["liveness"]), ("running", "unverified"))  # its Engine pid lives
            self.assertEqual(document["tree"], ["a1 finished 0", "a2 running"])
            [gone_attempt] = registry.case_attempts(channel, "~gone")
            self.assertEqual((gone_attempt["status"], gone_attempt["lost_reason"]), ("lost", "process-gone"))
            # listed with the cases this kit writes, oldest first
            _register(channel, _write(tmp / "projects", "a.json", _lens(1)))
            keys = [c["case_key"] for c in registry.case_list(channel)["cases"]]
            self.assertEqual(keys, ["~gone", "~bench-abc123", "lens"])
            # live case show finds a legacy stream by its plain id too
            code, shown, _err = _cli(["case", "show", "bench-abc123", "--channel", str(channel)])
            self.assertEqual((code, shown["case"]["case_key"]), (0, "~bench-abc123"))
            # nothing of the new layout was written into streams/
            self.assertEqual(sorted(p.name for p in (channel / "streams").iterdir()), ["bench-abc123", "gone"])

    def test_readers_are_total(self):
        with TempDir() as channel:
            folder = channel / "designs" / "lens"
            (folder / "versions").mkdir(parents=True)
            (folder / "attempts").mkdir()
            (folder / "case.json").write_text('{"schema": "os-optics-kit.live.ca', encoding="utf-8")
            self.assertEqual(registry.list_case_ids(channel), [])  # a case being created is not there yet
            (folder / "case.json").write_text(json.dumps({"schema": registry.CASE_SCHEMA, "case_id": "lens"}),
                                              encoding="utf-8")
            (folder / "versions" / "v1.json").write_text("[]", encoding="utf-8")
            (folder / "versions" / "v2.json").write_text(json.dumps({"schema": registry.VERSION_SCHEMA,
                                                                     "case_id": "lens", "version_id": "v1"}), "utf-8")
            (folder / "current.json").write_text("{", encoding="utf-8")
            (folder / "attempts" / "beat-1.json").write_text("{}", encoding="utf-8")
            (folder / "attempts" / "events-x.jsonl").write_text("", encoding="utf-8")
            (folder / "attempts" / "end-2.json").write_text(json.dumps({"schema": "os-optics-kit.live.end",
                                                                       "attempt": 2, "exit_code": 0}), "utf-8")
            (channel / "designs" / "Bad").mkdir()
            self.assertEqual(registry.list_case_ids(channel), ["lens"])
            self.assertEqual((registry.read_versions(channel, "lens"), registry.read_current(channel, "lens")),
                             ({}, None))
            self.assertIsNone(registry.read_beat(channel, "lens", 1))
            self.assertEqual(registry.attempt_numbers(channel, "lens"), [2])
            [entry] = registry.case_attempts(channel, "lens")  # an end without its start document still shows
            self.assertEqual((entry["attempt"], entry["status"]), (2, "finished"))
            # an id on disk is never given out again, even when its record cannot be read
            project = _write(channel.parent / f"{channel.name}-p", "a.json", _lens(1))
            try:
                self.assertEqual(_register(channel, project).version_id, "v3")
            finally:
                for path in project.parent.iterdir():
                    path.unlink()
                project.parent.rmdir()
            for reader in (registry.read_versions, registry.read_current, registry.read_case,
                           registry.attempt_numbers, registry.legacy_attempt_numbers):
                self.assertFalse(reader(channel, "../x"))



class PublisherSessionTests(unittest.TestCase):
    """The conversation that publishes a run (``session``): where ``live run`` takes it from, where it is recorded,
    what the documents show, and the CURRENT_FROM_OTHER_SESSION warning when a run continues another conversation's
    design without declaring it."""

    #: no host variable of the shell running the tests leaks into these runs
    CLEAR = {name: "" for name in capture.SESSION_ENVS}

    def _run(self, tmp: Path, project: Path, *argv: str, env: dict | None = None) -> tuple[int, dict | None, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {**fake_env(tmp, "ok"), **self.CLEAR, **(env or {})}), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err), \
                mock.patch("os_optics_kit.live.capture.require_engine"):
            code = live_tool.main(["run", str(project), "--out-dir", str(tmp / "runs" / project.stem),
                                   "--channel", str(tmp / "channel"), *argv])
        lines = [json.loads(line) for line in err.getvalue().splitlines() if line.startswith("{")]
        live = next((line["live"] for line in lines if "live" in line), None)
        return code, live, err.getvalue()

    def test_precedence_option_kit_variable_host_root_then_own_session(self):
        full = {"OS_OPTICS_KIT_LIVE_SESSION": "kit-s", "DSH_OSO_ROOT_SESSION_ID": "session-root",
                "DSH_SESSION_ID": "session-child"}
        self.assertEqual(capture.resolve_session("opt-1", full)[:2], ("opt-1", "--session"))
        self.assertEqual(capture.resolve_session(None, full)[:2], ("kit-s", "OS_OPTICS_KIT_LIVE_SESSION"))
        no_kit = {**full, "OS_OPTICS_KIT_LIVE_SESSION": " "}
        self.assertEqual(capture.resolve_session(None, no_kit)[:2], ("session-root", "DSH_OSO_ROOT_SESSION_ID"))
        self.assertEqual(capture.resolve_session(None, {"DSH_SESSION_ID": "session-child"})[:2],
                         ("session-child", "DSH_SESSION_ID"))
        self.assertEqual(capture.resolve_session(None, {}), (None, None, None))
        # a value that is not an id: refused as an option, not recorded (with a warning) from the environment
        with self.assertRaises(capture.LiveRunError) as refused:
            capture.resolve_session("two words", {})
        self.assertEqual(refused.exception.code, "SESSION_INVALID")
        session, where, warning = capture.resolve_session(None, {"DSH_OSO_ROOT_SESSION_ID": "x" * 200})
        self.assertEqual((session, where, warning["code"], warning["variable"]),
                         (None, None, "LIVE_SESSION_IGNORED", "DSH_OSO_ROOT_SESSION_ID"))

    def test_recorded_on_attempt_version_case_and_shown_by_the_documents(self):
        with TempDir() as tmp:
            channel, projects = tmp / "channel", tmp / "projects"
            one = _write(projects, "one.json", _lens(1))
            # the host's top-level conversation, not the calling helper's own session
            code, live, err = self._run(tmp, one, "--case", "lens", env={
                "DSH_OSO_ROOT_SESSION_ID": "session-a", "DSH_SESSION_ID": "session-a-helper"})
            # (the stand-in Engine ends as a run with unmet targets: exit 1)
            self.assertEqual((code, live["session"], live["version"]), (1, "session-a", "v1"), err)
            folder = channel / "designs" / "lens"
            self.assertEqual(_read(folder / "attempts" / "1.json")["session"], "session-a")
            self.assertEqual(_read(folder / "versions" / "v1.json")["session"], "session-a")
            self.assertEqual(_read(folder / "case.json")["created_session"], "session-a")
            # another conversation retries the same content: its attempt is its own, the version and case stay A's
            code, live, err = self._run(tmp, one, "--case", "lens", "--session", "session-b")
            self.assertEqual((code, live["session"], live["version"], live["attempt"]), (1, "session-b", "v1", 2), err)
            self.assertEqual(_read(folder / "versions" / "v1.json")["session"], "session-a")
            # outside any conversation: none recorded
            code, live, err = self._run(tmp, one, "--case", "lens")
            self.assertEqual((code, live["session"]), (1, None), err)
            self.assertIsNone(_read(folder / "attempts" / "3.json")["session"])
            listed = registry.case_list(channel)["cases"][0]
            self.assertEqual((listed["sessions"], listed["created_session"]), (["session-b", "session-a"], "session-a"))
            entries = registry.case_attempts(channel, "lens")
            self.assertEqual([e["session"] for e in entries], ["session-a", "session-b", None])
            tree = registry.case_tree(channel, "lens")["case"]
            self.assertEqual((tree["created_session"], tree["versions"][0]["session"]), ("session-a", "session-a"))
            # the hub's state: per attempt, per version and per case
            doc = hub._Case(tail=mock.Mock(case_key="lens", case_id="lens", legacy=False, order=0, created_t=1.0,
                                           meta=_read(folder / "case.json"),
                                           versions=registry.read_versions(channel, "lens"), current=None))
            for n in (1, 2, 3):
                doc.attempts[n] = mock.Mock(n=n, started_t=float(n), doc=_read(folder / "attempts" / f"{n}.json"))
            shown = doc.as_dict(with_attempts=False)
            self.assertEqual((shown["sessions"], shown["created_session"], shown["versions"][0]["session"]),
                             (["session-b", "session-a"], "session-a", "session-a"))
            # a refused --session starts nothing
            code, live, err = self._run(tmp, one, "--case", "lens", "--session", "no spaces")
            self.assertEqual((code, live, json.loads(err)["error"]["code"]), (4, None, "SESSION_INVALID"))
            self.assertEqual(registry.attempt_numbers(channel, "lens"), [1, 2, 3])

    def test_records_without_a_session_read_as_none(self):
        with TempDir() as tmp:
            channel = tmp / "channel"
            reg = _register(channel, _write(tmp / "p", "a.json", _lens(1)))
            writer = registry.AttemptWriter(channel, "lens", reg.version_id)
            writer.begin({"host": "elsewhere", "wrapper_pid": 1, "started_t": time.time()})
            [entry] = registry.case_attempts(channel, "lens")
            listed = registry.case_list(channel)["cases"][0]
            self.assertEqual((entry["session"], listed["sessions"], listed["created_session"]), (None, [], None))
            self.assertNotIn("x", registry.read_versions(channel, "lens")["v1"].get("session") or "")
            with self.assertRaises(registry.LiveRunError):
                _register(channel, _write(tmp / "p", "b.json", _lens(2)), session="bad id")

    def test_continuing_another_conversations_current_version_warns_but_registers(self):
        with TempDir() as tmp:
            projects = tmp / "projects"
            a = _write(projects, "project.json", _lens(1))
            code, live, err = self._run(tmp, a, "--session", "session-a")
            self.assertEqual(code, 1, err)
            case = live["case"]
            # B writes a different design to the same path, names no case and no parent: it joins A's case on A's
            # current version, as before, and is told so
            a.write_text(json.dumps(_lens(2)), encoding="utf-8")
            code, live, err = self._run(tmp, a, "--session", "session-b")
            warnings = [w for w in (json.loads(x)["warning"] for x in err.splitlines() if x.startswith('{"warning"'))
                        if w["code"] != "W"]  # (the stand-in Engine's own warning)
            self.assertEqual((code, live["case"], live["version"], live["parent"], live["parent_basis"]),
                             (1, case, "v2", "v1", "current"), err)
            self.assertEqual([(w["code"], w["parent"], w["parent_session"]) for w in warnings],
                             [("CURRENT_FROM_OTHER_SESSION", "v1", "session-a")])
            # the same conversation continuing its own design, or a declared parent, is not warned about
            a.write_text(json.dumps(_lens(3)), encoding="utf-8")
            code, live, err = self._run(tmp, a, "--session", "session-b")
            self.assertEqual((code, live["version"]), (1, "v3"))
            self.assertNotIn("CURRENT_FROM_OTHER_SESSION", err)
            a.write_text(json.dumps(_lens(4)), encoding="utf-8")
            code, live, err = self._run(tmp, a, "--session", "session-c", "--parent", "v3")
            self.assertEqual((code, live["parent_basis"]), (1, "explicit"))
            self.assertNotIn("CURRENT_FROM_OTHER_SESSION", err)
            # a separate design in its own case: no lineage to anyone
            b = _write(tmp / "other", "project.json", _lens(9))
            code, live, err = self._run(tmp, b, "--case", "b-design", "--session", "session-b")
            self.assertEqual((code, live["case"], live["parent"], live["parent_basis"]), (1, "b-design", None, "root"))
            self.assertNotIn("CURRENT_FROM_OTHER_SESSION", err)


if __name__ == "__main__":
    unittest.main()
