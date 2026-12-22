"""Exercise the Windows process boundary without an executable, a solver or a shell."""

from contextlib import contextmanager
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from os_optics_kit import interop, workflow_common as wc, zos_jobs


@pytest.fixture
def native(tmp_path, monkeypatch):
    monkeypatch.setattr(zos_jobs, "sys", SimpleNamespace(platform="win32", executable=sys.executable))
    monkeypatch.setattr(zos_jobs, "_lock_path", lambda: tmp_path / "test.lock")
    bridge = tmp_path / "local bridge.EXE"
    bridge.write_bytes(b"placeholder")
    (tmp_path / "lens.zmx").write_bytes(b"lens")
    job = SimpleNamespace(
        bridge=bridge, calls=[], tamper=None,
        spec=dict(code="one", model="lens.zmx", version="build-A", settings={"angles": [0., 15.], "wave": 1}),
        probe=dict(mode="Server", licensed=True, version="build-A"),
        readback=dict(settings={"angles": [0, 15], "wave": 1}, values={"RELI": 0}),
    )

    def fake_popen(command, **options):
        folder = Path(options["cwd"])
        job.calls.append(command)
        assert options["shell"] is False
        assert command == [str((folder / "adapter.exe").resolve()), interop.sha256_file(folder / "request.json")]
        assert (folder / "adapter.exe").read_bytes() == bridge.read_bytes()
        request = wc.read_json(folder / "request.json")
        assert request["files"]["adapter.exe"] == interop.sha256_file(bridge)
        options["stdout"].write(b"synthetic worker")
        wc.write_json(folder / "probe.json", job.probe)
        if request.get("probe_only"):
            assert "model" not in request and len(request["files"]) == 1
        else:
            assert (folder / request["model"]).read_bytes() == b"lens"
            wc.write_json(folder / "readback.json", job.readback)
        if job.tamper:
            (folder / job.tamper).write_bytes(b"changed")
        return SimpleNamespace(wait=lambda timeout: 0, poll=lambda: 0)

    monkeypatch.setattr(zos_jobs.subprocess, "Popen", fake_popen)
    return job


def launch(native, root, folder="current", *, probe=False, replay=None):
    spec = {"code": "one"} if probe else native.spec
    return zos_jobs.run(spec, root, native.bridge, root / folder, probe_only=probe, replay=replay)


def test_stages_only_the_explicit_executable_and_keeps_replays_separate(native, tmp_path):
    probe = launch(native, tmp_path, "build check", probe=True)
    assert probe["probe"] == native.probe and not (tmp_path / "build check" / "readback.json").exists()
    first = launch(native, tmp_path, "run with spaces")
    second = launch(native, tmp_path, "retry", replay=first["record"])
    assert second["attempt"] == 2 and second["request_hash"] == first["request_hash"]
    # Numeric JSON 0 and 0.0 denote the same setting even when written by different runtimes.
    assert wc.read_json(second["record"])["status"] == "COMPLETED"
    with pytest.raises(wc.WorkflowError, match="changed"):
        launch(native, tmp_path, "cross-purpose", replay=probe["record"])
    native.bridge = native.bridge.rename(tmp_path / "bridge.py")
    with pytest.raises(wc.WorkflowError, match="changed"):
        launch(native, tmp_path, "cross-format", replay=first["record"])
    assert len(native.calls) == 3


@pytest.mark.parametrize(("change", "error"), [
    (dict(licensed=1), "ZOS_PROBE_INVALID"), (dict(licensed="true"), "ZOS_PROBE_INVALID"),
    (dict(licensed=False), "ZOS_PROBE_INVALID"), (dict(mode="Plugin"), "ZOS_PROBE_INVALID"),
    (dict(mode=1), "ZOS_PROBE_INVALID"), (dict(version=" "), "ZOS_PROBE_INVALID"),
    (dict(version=123), "ZOS_PROBE_INVALID"), (dict(version="build-B"), "ZOS_VERSION_MISMATCH"),
])
def test_exit_zero_cannot_override_the_probe(native, tmp_path, change, error):
    native.probe.update(change)
    with pytest.raises(wc.WorkflowError) as exc:
        launch(native, tmp_path)
    assert exc.value.code == error
    receipt = wc.read_json(tmp_path / "current" / "one.run.json")
    assert receipt["status"] == "FAILED" and receipt["worker_exit"] == 0 and receipt["exit"] == 4


@pytest.mark.parametrize(("change", "error"), [
    (dict(values={}), "ZOS_READBACK_INVALID"), (dict(values={"RELI": None}), "ZOS_READBACK_INVALID"),
    (dict(values="ok"), "ZOS_READBACK_INVALID"), (dict(settings={}), "ZOS_READBACK_MISMATCH"),
    (dict(settings={"angles": [0, 15], "wave": True}), "ZOS_READBACK_MISMATCH"),
    (dict(settings={"angles": [0, 14], "wave": 1}), "ZOS_READBACK_MISMATCH"),
])
def test_exit_zero_requires_measurements_at_the_requested_settings(native, tmp_path, change, error):
    native.readback.update(change)
    with pytest.raises(wc.WorkflowError) as exc:
        launch(native, tmp_path)
    assert exc.value.code == error


@pytest.mark.parametrize("filename", ["adapter.exe", "model.zmx", "request.json"])
def test_tampering_in_the_queue_prevents_launch_and_mutation_in_the_worker_fails(native, tmp_path, monkeypatch, filename):
    @contextmanager
    def delayed(wait_s):
        (tmp_path / "waiting" / filename).write_bytes(b"changed")
        yield

    with monkeypatch.context() as patch:
        patch.setattr(zos_jobs, "_exclusive", delayed)
        with pytest.raises(wc.WorkflowError, match="staged input"):
            launch(native, tmp_path, "waiting")
    assert not native.calls
    native.tamper = filename
    with pytest.raises(wc.WorkflowError, match="staged input"):
        launch(native, tmp_path, "running")
    assert len(native.calls) == 1


@pytest.mark.parametrize("filename", ["probe.json", "readback.json"])
def test_old_output_in_the_queue_prevents_launch(native, tmp_path, monkeypatch, filename):
    @contextmanager
    def delayed(wait_s):
        (tmp_path / "current" / filename).write_bytes(b"{}")
        yield

    monkeypatch.setattr(zos_jobs, "_exclusive", delayed)
    with pytest.raises(wc.WorkflowError) as exc:
        launch(native, tmp_path)
    assert exc.value.code == "ZOS_OUTPUT_EXISTS" and not native.calls


@pytest.mark.parametrize(("filename", "error"), [
    ("probe.json", "ZOS_PROBE_INVALID"), ("readback.json", "ZOS_READBACK_INVALID"),
])
def test_invalid_output_is_a_failure_with_a_retained_log(native, tmp_path, filename, error):
    native.tamper = filename
    with pytest.raises(wc.WorkflowError) as exc:
        launch(native, tmp_path)
    assert exc.value.code == error
    assert (tmp_path / "current" / filename).read_bytes() == b"changed"
    assert exc.value.details["worker_log"].read_bytes() == b"synthetic worker"


def test_executable_is_windows_only_and_cannot_choose_other_input_types(native, tmp_path):
    native.spec["model"] = "lens.txt"
    with pytest.raises(ValueError, match="model"):
        launch(native, tmp_path)
    native.spec["model"] = "lens.zmx"
    native.spec["probe_only"] = True
    with pytest.raises(ValueError, match="expected"):
        launch(native, tmp_path)
    del native.spec["probe_only"]
    zos_jobs.sys.platform = "linux"
    with pytest.raises(ValueError, match="Windows"):
        launch(native, tmp_path)
    native.bridge = tmp_path / "adapter.cmd"
    with pytest.raises(ValueError, match="bridge"):
        launch(native, tmp_path, probe=True)
    assert not native.calls


@pytest.mark.parametrize("values", [
    {"RELI": None, "unit": "1", "sampling_actual": 80, "zero_reported": False},
    {"RELI": "UNKNOWN"}, {"RELI": False}, {"RELI": -.1}, {"RELI": .6, "unit": "%"},
    {"RELI": .6, "zero_reported": True}, {"unit": "1", "sampling_actual": 80},
])
def test_metadata_and_invalid_reli_are_not_measurements(native, tmp_path, values):
    native.readback["values"] = values
    with pytest.raises(wc.WorkflowError) as exc:
        launch(native, tmp_path)
    assert exc.value.code == "ZOS_READBACK_INVALID"
    assert wc.read_json(tmp_path / "current" / "readback.json")["values"] == values
