"""Isolate one trusted ZOS-API adapter, including retries, in a fresh working directory."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

from . import _filelock, interop, workflow_common as wc
from ._tempdir import private_mkdir
from .zos import count, name, number


def _now():
    return datetime.now(timezone.utc).isoformat()


def _lock_path():
    # Every kit caller for this account contends for the same lock, even in
    # unrelated output trees. As elsewhere in the kit the file is never removed.
    return Path.home() / ".os-optics-kit" / "zos.lock"


@contextmanager
def _exclusive(wait_s):
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait_s
    fd = _filelock.open_lock(path, budget_s=wait_s, mode=0o600)
    try:
        while True:
            try:
                _filelock.try_lock(fd)
                break
            except (BlockingIOError, PermissionError):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise wc.WorkflowError("ZOS_BUSY", "timed out waiting for the standalone session") from None
                time.sleep(min(remaining, 0.05))
        try:
            yield
        finally:
            _filelock.unlock(fd)
    finally:
        os.close(fd)


def _stop(worker):
    """Address only the private worker and its children, never a solver by name."""
    if worker.poll() is not None:
        return
    try:
        if os.name == "nt":
            taskkill = Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"
            subprocess.run([str(taskkill), "/PID", str(worker.pid), "/T", "/F"], timeout=10,
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(worker.pid, signal.SIGKILL)
    finally:
        if worker.poll() is None:
            worker.kill()
        worker.wait()


def _execute(out, timeout_s, request_sha256):
    worker = Path(__file__).with_name("_zos_worker.py")
    with (out / "worker.log").open("xb") as log:
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-u", str(worker.resolve()), request_sha256], cwd=out,
            stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, start_new_session=os.name != "nt",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            return process.wait(timeout=timeout_s)
        finally:
            _stop(process)


def _worker_output(out, name, record_path):
    """A native library can terminate the worker with exit zero before Python writes its result."""
    path = out / f"{name}.json"
    try:
        return wc.read_json(path)
    except FileNotFoundError:
        log = out / "worker.log"
        raise wc.WorkflowError(f"ZOS_{name.upper()}_MISSING",
                               f"standalone worker exited with 0 without producing {path.name}. See {log}",
                               record=record_path, worker_log=log, worker_exit=0) from None


def _fingerprint(request):
    return sha256(json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _previous(path, request_hash, out):
    if out.resolve().is_relative_to(path.resolve().parent):
        raise ValueError("replay needs an output outside the previous attempt")
    record = wc.read_json(path)
    if record.get("exit") is None or not record.get("end"):
        raise ValueError("the previous attempt has no recorded end")
    request = wc.read_json(path.parent / "request.json")
    if record["request_hash"] != request_hash or _fingerprint(request) != request_hash or record["code"] != request["code"]:
        raise wc.WorkflowError("ZOS_IDENTITY_CHANGED", "the model, settings, bridge or version changed")
    if any(interop.sha256_file(path.parent / key) != expected for key, expected in request["files"].items()):
        raise wc.WorkflowError("ZOS_IDENTITY_CHANGED", "archived input bytes changed")
    return count(record["attempt"], "attempt") + 1, interop.sha256_file(path)


def run(spec, root, bridge, out, *, replay=None, timeout_s=600, wait_s=600, probe_only=False):
    """Acquire a per-user OS lock and run only an explicitly supplied adapter."""
    timeout_s = number(timeout_s, "timeout_s", positive=True)
    wait_s = number(wait_s, "wait_s", positive=True)
    expected = {"code"} if probe_only else {"code", "model", "version", "settings"}
    if set(spec) != expected:
        raise ValueError("expected " + ", ".join(sorted(expected)))
    code = spec["code"]
    if not isinstance(code, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", code):
        raise ValueError("invalid job code")
    if Path(bridge).suffix.lower() != ".py":
        raise ValueError("expected a trusted .py bridge")
    inputs = {"adapter.py": Path(bridge).read_bytes()}
    if probe_only:
        request = dict(code=code, probe_only=True)
    else:
        model = Path(root) / spec["model"]
        if model.suffix.lower() not in (".zos", ".zmx"):
            raise ValueError("expected a .zos or .zmx model")
        if not isinstance(spec["settings"], dict) or not spec["settings"]:
            raise ValueError("declare settings to check against the bridge readback")
        filename = "model" + model.suffix.lower()
        inputs[filename] = model.read_bytes()
        request = dict(code=code, version=name(spec["version"], "version"), settings=spec["settings"], model=filename)
    request["files"] = {key: sha256(data).hexdigest() for key, data in inputs.items()}
    request_hash = _fingerprint(request)
    out = Path(out)
    attempt, previous = _previous(Path(replay), request_hash, out) if replay else (1, None)
    try:
        private_mkdir(out, parents=True)
    except FileExistsError:
        raise wc.WorkflowError("OUTPUT_EXISTS", f"{out} already exists") from None
    record_path = out / f"{code}.run.json"
    for key, data in inputs.items():
        (out / key).write_bytes(data)
    wc.write_json(out / "request.json", request)
    request_sha256 = interop.sha256_file(out / "request.json")
    record = dict(code=code, attempt=attempt, previous_record_sha256=previous, request_hash=request_hash,
                  environment=interop.environment("os-optics-kit"), timeout_s=timeout_s, wait_s=wait_s,
                  status="QUEUED", queued=_now(), start=None, end=None, wall_s=None, exit=None)
    wc.write_json_atomic(record_path, record)
    queued = time.monotonic()
    try:
        with _exclusive(wait_s):
            started = time.monotonic()
            record.update(start=_now(), status="RUNNING", queue_s=started - queued)
            wc.write_json_atomic(record_path, record)
            try:
                exit_code = _execute(out, timeout_s, request_sha256)
                record.update(worker_exit=exit_code, exit=exit_code)
                if exit_code:
                    raise wc.WorkflowError("ZOS_FAILED", f"standalone worker exited with {exit_code}", record=record_path)
                if _fingerprint(wc.read_json(out / "request.json")) != request_hash or any(
                    interop.sha256_file(out / key) != expected for key, expected in request["files"].items()
                ):
                    raise wc.WorkflowError("ZOS_IDENTITY_CHANGED", "worker inputs changed during execution")
                probe = _worker_output(out, "probe", record_path)
                if not probe_only:
                    readback = _worker_output(out, "readback", record_path)
                    if _fingerprint(readback["settings"]) != _fingerprint(request["settings"]):
                        raise wc.WorkflowError("ZOS_READBACK_MISMATCH", "settings differ from the request",
                                               record=record_path)
                record.update(status="COMPLETED")
            finally:
                record.update(end=_now(), wall_s=time.monotonic() - started)
    except subprocess.TimeoutExpired:
        record.update(status="TIMED_OUT", exit=124)
        raise wc.WorkflowError("ZOS_TIMEOUT", "standalone worker exceeded timeout", record=record_path) from None
    except BaseException as exc:
        record.update(status="FAILED", error=wc.error_document(exc), exit=record["exit"] or 4)
        raise
    finally:
        if record["end"] is None:
            record["end"] = _now()
        if record["start"] is None:
            record.update(start=record["end"], wall_s=0.0, queue_s=time.monotonic() - queued)
        for path in sorted(out.iterdir()):
            if path.name not in inputs and path != record_path and path.is_file() and not path.is_symlink():
                record.setdefault("artifacts", {})[path.name] = interop.sha256_file(path)
        wc.write_json_atomic(record_path, record)
    return {"status": "COMPLETED", "record": record_path, "attempt": attempt, "request_hash": request_hash,
            "probe": probe}
