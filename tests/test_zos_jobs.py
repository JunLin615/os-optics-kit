"""Exercise the real lock, worker and failure artifacts against a private synthetic system."""

import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

from os_optics_kit import interop, workflow_common as wc, zos, zos_jobs


BRIDGE = """
from pathlib import Path
import time

class System:
    def LoadFile(self, model, save):
        assert not save and Path(model).read_bytes() == b'lens'
        self.SystemFile = model
        Path('opened').touch()
        return True

    def GetCurrentStatus(self):
        return ''

class Application:
    Mode = 'Server'
    IsValidLicenseForAPI = True
    OpticStudioVersion = 'test-build'
    PrimarySystem = System()

    def CloseApplication(self):
        Path('closed').touch()

class connection:
    def CreateNewApplication(self):
        return Application()

    def ConnectAsExtension(self, *args):
        raise AssertionError('must never attach')

def measure(system, settings):
    mode = Path.cwd().name
    if mode == 'failure':
        Path('partial.txt').write_text('missing FFT')
        raise RuntimeError('incomplete export')
    if mode == 'timeout':
        time.sleep(20)
    if mode == 'first':
        while not Path('../release').exists():
            time.sleep(.02)
    if mode == 'second':
        assert Path('../first/closed').is_file()
    return dict(settings={'grid': 64 if mode == 'mismatch' else 128}, values={'reading': 0})
"""


@pytest.fixture
def job(tmp_path, monkeypatch):
    monkeypatch.setattr(zos_jobs, "_lock_path", lambda: tmp_path / "test.lock")
    (tmp_path / "lens.zmx").write_bytes(b"lens")
    (tmp_path / "local.py").write_text(BRIDGE, encoding="utf-8")
    spec = dict(code="worker-1", model="lens.zmx", version="test-build", settings={"grid": 128})
    wc.write_json(tmp_path / "job.json", spec)
    return spec


def launch(root, job, target, **kw):
    return zos_jobs.run(job, root, root / "local.py", root / target, **kw)


def test_replay_keeps_failure_and_refuses_changed_conditions(job, tmp_path):
    with pytest.raises(wc.WorkflowError, match="exited"):
        launch(tmp_path, job, "failure")
    previous = tmp_path / "failure" / "worker-1.run.json"
    old = previous.read_bytes()
    first = json.loads(old)
    assert first["exit"] and first["status"] == "FAILED" and first["wall_s"] > 0
    assert (previous.parent / "closed").exists()
    assert "partial.txt" in first["artifacts"]
    assert b"incomplete export" in (previous.parent / "worker.log").read_bytes()
    assert (previous.parent / "partial.txt").read_text() == "missing FFT"
    second = launch(tmp_path, job, "retry", replay=previous)
    final = wc.read_json(second["record"])
    assert final["attempt"] == 2 and final["exit"] == 0
    assert first["request_hash"] == final["request_hash"]
    assert previous.read_bytes() == old and interop.sha256_file(previous) == final["previous_record_sha256"]
    assert wc.read_json(tmp_path / "retry" / "probe.json") == dict(licensed=True, version="test-build", mode="Server")
    assert not (tmp_path / "retry" / "partial.txt").exists()
    with pytest.raises(wc.WorkflowError, match="exists"):
        launch(tmp_path, job, "retry")
    with pytest.raises(ValueError, match="outside"):
        launch(tmp_path, job, "failure/again", replay=previous)
    for changes in ({"version": "new"}, {"settings": {"grid": 32}}):
        with pytest.raises(wc.WorkflowError, match="changed"):
            launch(tmp_path, {**job, **changes}, "third", replay=previous)
    (tmp_path / "lens.zmx").write_bytes(b"different model")
    with pytest.raises(wc.WorkflowError, match="changed"):
        launch(tmp_path, job, "third", replay=previous)
    assert not (tmp_path / "third").exists()
    (tmp_path / "lens.zmx").write_bytes(b"lens")
    (previous.parent / "model.zmx").write_bytes(b"corrupt")
    with pytest.raises(wc.WorkflowError, match="archived input"):
        launch(tmp_path, job, "third", replay=previous)


@pytest.mark.parametrize(("old", "new", "closed"), [
    ("'Server'", "'Interactive'", False), ("'test-build'", "'other'", True), ("= True", "= False", True),
    ("= True", "= 'false'", True), ("= True", "= 1", True),
])
def test_no_gui_takeover_and_probe_before_loading(job, tmp_path, old, new, closed):
    (tmp_path / "local.py").write_text(BRIDGE.replace(old, new), encoding="utf-8")
    with pytest.raises(wc.WorkflowError):
        launch(tmp_path, job, "probe")
    out = tmp_path / "probe"
    assert (out / "probe.json").exists()
    assert not (out / "opened").exists()
    assert (out / "closed").exists() == closed


@pytest.mark.parametrize(("action", "missing", "code"), [
    ("probe", "probe", "ZOS_PROBE_MISSING"), ("run", "readback", "ZOS_READBACK_MISSING"),
])
def test_zero_worker_exit_without_result_is_a_failed_job(job, tmp_path, capsys, action, missing, code):
    stop = "print('open error')\nraise SystemExit(0)\n"
    if action == "run":
        stop = BRIDGE + "\ndef measure(system, settings):\n    " + stop.replace("\n", "\n    ")
    bridge = tmp_path / "local.py"
    bridge.write_text(stop, encoding="utf-8")
    out = tmp_path / "job"
    args = ["probe", "--code", job["code"]] if action == "probe" else ["run", str(tmp_path / "job.json")]
    assert zos.main([*args, "--bridge", str(bridge), "--out", str(out)]) == 4
    error = json.loads(capsys.readouterr().err)["error"]
    log = out / "worker.log"
    assert error["code"] == code and Path(error["worker_log"]) == log
    assert "worker.log" in error["message"] and f"{missing}.json" in error["message"]
    assert log.read_text().strip() == "open error" and not (out / f"{missing}.json").exists()
    record = wc.read_json(error["record"])
    assert record["status"] == "FAILED" and record["exit"] == 4 and record["worker_exit"] == 0
    assert record["error"]["code"] == code and record["artifacts"]["worker.log"] == interop.sha256_file(log)
    assert (out / "probe.json").exists() == (action == "run")


def test_readback_and_timeout_are_failures_with_retained_artifacts(job, tmp_path, capsys):
    code = zos.main(["run", str(tmp_path / "job.json"), "--bridge", str(tmp_path / "local.py"),
                     "--out", str(tmp_path / "mismatch")])
    assert code == 4 and json.loads(capsys.readouterr().err)["error"]["code"] == "ZOS_READBACK_MISMATCH"
    assert wc.read_json(tmp_path / "mismatch" / "worker-1.run.json")["exit"] != 0
    assert wc.read_json(tmp_path / "mismatch" / "readback.json")["settings"] == {"grid": 64}
    with pytest.raises(wc.WorkflowError, match="timeout"):
        launch(tmp_path, job, "timeout", timeout_s=.4)
    previous = tmp_path / "timeout" / "worker-1.run.json"
    assert wc.read_json(previous)["status"] == "TIMED_OUT"
    assert launch(tmp_path, job, "recovered", replay=previous)["attempt"] == 2


def test_another_process_waits_for_the_standalone_session(job, tmp_path):
    runner = """
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from os_optics_kit import workflow_common as wc, zos_jobs
zos_jobs._lock_path = lambda: Path.cwd() / "test.lock"
zos_jobs.run(wc.read_json("job.json"), Path.cwd(), Path("local.py"), "first", timeout_s=15)
"""
    first = subprocess.Popen([sys.executable, "-c", runner, str(Path(zos_jobs.__file__).parents[1])], cwd=tmp_path)
    try:
        end = time.monotonic() + 10
        while not (tmp_path / "first" / "opened").exists() and first.poll() is None and time.monotonic() < end:
            time.sleep(.02)
        assert (tmp_path / "first" / "opened").exists()
        with pytest.raises(wc.WorkflowError, match="waiting"):
            launch(tmp_path, job, "busy", wait_s=.1)
        assert not (tmp_path / "busy" / "opened").exists()
        busy = wc.read_json(tmp_path / "busy" / "worker-1.run.json")
        assert busy["start"] == busy["end"] and busy["wall_s"] == 0 and busy["queue_s"] > 0
        from threading import Thread

        def release_after_queueing():
            while not (tmp_path / "second" / "worker-1.run.json").exists() and time.monotonic() < end:
                time.sleep(.02)
            time.sleep(.25)
            (tmp_path / "release").touch()

        release = Thread(target=release_after_queueing)
        release.start()
        try:
            second = launch(tmp_path, job, "second", wait_s=10)
        finally:
            release.join()
        receipt = wc.read_json(second["record"])
        assert receipt["queue_s"] > .1
        assert first.wait(timeout=10) == 0
        assert wc.read_json(tmp_path / "first" / "worker-1.run.json")["end"] <= receipt["start"]
    finally:
        (tmp_path / "release").touch()
        assert first.wait(timeout=20) == 0


@pytest.mark.parametrize(("old", "new"), [
    ("mode = Path.cwd().name", "system.SystemFile = 'adapter.py'\n    mode = Path.cwd().name"),
    ("return True", "return 'false'"),
])
def test_measurement_requires_a_loaded_and_unchanged_lens(job, tmp_path, old, new):
    changed = BRIDGE.replace(old, new)
    (tmp_path / "local.py").write_text(changed, encoding="utf-8")
    with pytest.raises(wc.WorkflowError, match="exited"):
        launch(tmp_path, job, "switched")
    out = tmp_path / "switched"
    assert (out / "closed").exists()
    assert wc.read_json(out / "worker-1.run.json")["status"] == "FAILED"
