"""Run ``os-optics project run --progress json`` as a child and copy its progress records into a live channel.

The agent-visible output is the Engine's: the child's stdout (the run summary JSON) is passed through unchanged, its
non-JSON stderr lines too, and the exit code is the child's. Only the JSON progress records on stderr are diverted,
to the channel, and nothing is printed about them. The channel is a sidecar outside the run directory.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
from typing import IO, Any, Sequence

from .._engine import require_engine
from .channel import (ChannelWriter, default_channel, default_label, default_stream_id, file_identity, utc_now,
                      valid_stream_id)

__all__ = ["LiveRunError", "default_channel", "default_stream_id", "run_stream"]


class LiveRunError(ValueError):
    """Refused input (exit 4): nothing was started."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), **self.details}


_NM_PER_UNIT = {"nm": 1.0, "um": 1e3, "mm": 1e6, "m": 1e9}
#: The seat (agent or worker) a run belongs to when ``--agent`` is not given: an orchestrator sets it once per worker.
AGENT_ENV = "OS_OPTICS_KIT_LIVE_AGENT"
NAME_MAX = 48
_ID_KEYS = ("instance_id", "observation_id", "target_id", "model_id")
_SELECTOR_KEYS = ("ids", "instances", "groups")


def _change_targets(ops: Any) -> list[str]:
    """The object ids an edit names, in order of first mention: what the broadcast eases toward."""
    found: list[str] = []
    for op in ops if isinstance(ops, list) else []:
        if not isinstance(op, dict):
            continue
        values: list[Any] = [op.get(key) for key in _ID_KEYS]
        selector = op.get("selector")
        if isinstance(selector, dict):
            for key in _SELECTOR_KEYS:
                items = selector.get(key)
                values += items if isinstance(items, list) else [items]
        for value in values:
            if isinstance(value, str) and value and value not in found:
                found.append(value)
    return found


def _changes(project: Path, project_sha256: str) -> dict[str, Any] | None:
    """The ``os-optics-kit edit`` record beside the Project, only when it describes exactly these Project bytes.

    Total: whatever the file holds, the answer is a record or None, never an error that would refuse the run."""
    record_path = project.with_name(project.stem + ".changes.json")
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        output = record.get("output") if isinstance(record, dict) else None
        if not isinstance(output, dict) or output.get("sha256") != project_sha256:
            return None
        return {"file": record_path.as_posix(), "ops": record.get("ops"),
                "targets": _change_targets(record.get("ops"))}
    except Exception:  # noqa: BLE001 - a sidecar never stops a run
        return None


def _project_facts(data: bytes) -> tuple[Any, list[float]]:
    """The Project's compute budget and its sources' distinct wavelengths (the broadcast colours a stream by them).

    Total: an unreadable or unusual Project gives (None, []); the Engine reports what is wrong with it."""
    try:
        return _read_project_facts(data)
    except Exception:  # noqa: BLE001 - these facts only colour the broadcast; they never stop a run
        return None, []


def _read_project_facts(data: bytes) -> tuple[Any, list[float]]:
    try:
        document = json.loads(data.decode("utf-8"))
    except ValueError:
        return None, []
    if not isinstance(document, dict):
        return None, []
    wavelengths: list[float] = []
    for component in document.get("components") or []:
        model = component.get("source_model") if isinstance(component, dict) else None
        value: Any = model.get("wavelength_nm") if isinstance(model, dict) else None
        unit = value.get("unit", "nm") if isinstance(value, dict) else "nm"
        scale = _NM_PER_UNIT.get(unit) if isinstance(unit, str) else None
        try:
            number = round(float(value["value"] if isinstance(value, dict) else value) * (scale or math.nan), 6)
        except (TypeError, ValueError, KeyError):
            continue
        if math.isfinite(number) and number not in wavelengths:
            wavelengths.append(number)
    return document.get("compute_budget"), wavelengths


def clean_name(value: str | None, option: str) -> str | None:
    """A short display name: whitespace collapsed, 1 to NAME_MAX printable characters; None stays None."""
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text or len(text) > NAME_MAX or not text.isprintable():
        raise LiveRunError("NAME_INVALID", f"{option} must be 1 to {NAME_MAX} printable characters",
                           option=option, value=str(value)[:80])
    return text


def fitted_name(value: str) -> str:
    """A default display name made to fit (a long folder name, an odd character): never refused, cut to NAME_MAX."""
    text = " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())
    if len(text) > NAME_MAX:
        text = text[:NAME_MAX - 1].rstrip() + "\u2026"
    return text or "Project"


def _inside(path: Path, other: Path) -> bool:
    return path == other or other in path.parents


def _exit_code(returncode: int) -> int:
    # A child killed by a signal reports -N; a shell reports 128 + N, which is also what sys.exit can carry.
    return 128 - returncode if returncode < 0 else returncode


def _write_bytes(stream: IO[str], data: bytes) -> None:
    buffer = getattr(stream, "buffer", None)
    if buffer is not None:
        stream.flush()
        buffer.write(data)
        buffer.flush()
    else:
        stream.write(data.decode("utf-8", errors="replace"))
        stream.flush()


def _drain_stderr(pipe: IO[bytes], writer: ChannelWriter, stderr: IO[str]) -> None:
    for raw in iter(pipe.readline, b""):
        record = None
        stripped = raw.strip()
        if stripped.startswith(b"{"):
            try:
                record = json.loads(stripped.decode("utf-8"))
            except ValueError:
                record = None
        # Only progress records go to the channel; any other JSON (an Engine error document) stays on stderr.
        if isinstance(record, dict) and isinstance(record.get("event"), str) and "phase" in record:
            writer.event(record)
            continue
        try:
            _write_bytes(stderr, raw)
        except (OSError, ValueError):
            pass  # a closed stderr must not stop the drain: the child would block on a full pipe


def _execution_outcome(stdout: bytes) -> str | None:
    """The summary's execution outcome; a stopped run's summary states it only under ``outcome.execution``."""
    try:
        summary = json.loads(stdout.decode("utf-8"))
    except ValueError:
        return None
    if not isinstance(summary, dict):
        return None
    for holder in (summary, summary.get("outcome")):
        execution = holder.get("execution") if isinstance(holder, dict) else None
        outcome = execution.get("outcome") if isinstance(execution, dict) else None
        if isinstance(outcome, str):
            return outcome
    return None


def run_stream(
    project: str | Path,
    out_dir: str | Path,
    *,
    channel: str | Path | None = None,
    stream_id: str | None = None,
    label: str | None = None,
    agent: str | None = None,
    project_name: str | None = None,
    engine_args: Sequence[str] = (),
    stdout: IO[str] | None = None,
    stderr: IO[str] | None = None,
) -> int:
    """Run the Project with a progress feed into the live channel; return the Engine's exit code.

    Raises ``LiveRunError`` for refused input (missing Project, bad stream id, run directory and channel nested) and
    the kit's dependency error when the Engine is not installed. ``agent`` names the seat (an agent or worker) that
    started the run (default: the ``OS_OPTICS_KIT_LIVE_AGENT`` environment variable, else none); ``project_name``
    the Project the stream works on (default: the Project's folder for ``project.json``, else its file name)."""
    stdout = stdout if stdout is not None else sys.stdout
    stderr = stderr if stderr is not None else sys.stderr
    project_path = Path(project).resolve()
    if not project_path.is_file():
        raise LiveRunError("INPUT_NOT_FOUND", f"Project file not found: {project_path.as_posix()}",
                           path=project_path.as_posix())
    run_dir = Path(out_dir).resolve()
    channel_dir = Path(channel).resolve() if channel is not None else default_channel(project_path)
    if _inside(run_dir, channel_dir) or _inside(channel_dir, run_dir):
        raise LiveRunError("CHANNEL_IN_RUN", "the live channel is a sidecar: --out-dir and the channel must not "
                           "contain one another", out_dir=run_dir.as_posix(), channel=channel_dir.as_posix())
    stream_id = stream_id if stream_id is not None else default_stream_id(project_path)
    if not valid_stream_id(stream_id):
        raise LiveRunError("STREAM_ID_INVALID", "--stream-id must match [a-z0-9][a-z0-9._-]{0,63}",
                           stream_id=stream_id)
    label = clean_name(label, "--label")
    if agent is not None:
        agent = clean_name(agent, "--agent")
    elif (os.environ.get(AGENT_ENV) or "").strip():
        agent = fitted_name(os.environ[AGENT_ENV])
    project_name = (clean_name(project_name, "--project-name") if project_name is not None
                    else fitted_name(default_label(project_path)))
    require_engine()  # after the input checks, as the other commands do
    data = project_path.read_bytes()
    project_sha256 = hashlib.sha256(data).hexdigest()
    budget, wavelengths = _project_facts(data)
    changes = _changes(project_path, project_sha256)
    manifest = run_dir / "manifest.json"
    manifest_before = file_identity(manifest)

    # The paths as given, so the summary the agent reads names them as `os-optics project run` would.
    command = [sys.executable, "-m", "os_optics", "project", "run", str(project), "--out-dir", str(out_dir),
               "--progress", "json", *engine_args]
    # POSIX: the child gets its own session so a terminal Ctrl-C reaches it once, through the handler below, not
    # twice (a second interrupt could cut the Engine's own cancellation short). Windows: the child stays in the
    # console group and receives Ctrl-C directly; the wrapper only waits.
    popen_extra: dict[str, Any] = {"start_new_session": True} if os.name != "nt" else {}
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **popen_extra)
    writer = ChannelWriter(channel_dir, stream_id)
    returncode: int | None = None
    output = b""
    drain: threading.Thread | None = None
    previous: dict[int, Any] = {}
    try:
        writer.begin({
            "label": label if label is not None else project_name,
            "agent": agent,
            "project_name": project_name,
            "project": project_path.as_posix(),
            "project_sha256": project_sha256,
            "run_dir": run_dir.as_posix(),
            "started_at": utc_now(),
            "pid": proc.pid,
            "compute_budget": budget,
            "wavelengths_nm": wavelengths,
            "changes": changes,
            "engine_args": list(engine_args),
        })
        if writer.error is not None:
            print(json.dumps({"warning": {"code": "LIVE_CHANNEL_UNWRITABLE", "message": writer.error,
                                          "channel": channel_dir.as_posix()}}), file=stderr, flush=True)
        assert proc.stderr is not None and proc.stdout is not None
        drain = threading.Thread(target=_drain_stderr, args=(proc.stderr, writer, stderr),
                                 name="os-optics-kit-live-stderr", daemon=True)
        drain.start()
        if threading.current_thread() is threading.main_thread():
            previous = _forward_signals(proc)
        output = proc.stdout.read()
        returncode = proc.wait()
        drain.join()
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
        if returncode is None:
            # The wrapper itself failed: stop the child the way Ctrl-C would rather than leave it running unseen.
            _interrupt(proc)
            try:
                returncode = proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                returncode = proc.wait()
        if drain is not None:
            drain.join(timeout=5)
        # The attempt's result is the manifest it moved into place; an attempt that stopped early leaves the run
        # directory as it found it, and an earlier run there is not this attempt's result.
        manifest_after = file_identity(manifest)
        writer.end(exit_code=_exit_code(returncode), run_dir=run_dir.as_posix(),
                   execution_outcome=_execution_outcome(output),
                   run_manifest=manifest_after if manifest_after != manifest_before else None)
    _write_bytes(stdout, output)
    return _exit_code(returncode)


def _interrupt(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            proc.send_signal(signal.SIGINT)
    except OSError:
        pass


def _forward_signals(proc: subprocess.Popen[bytes]) -> dict[int, Any]:
    """Pass SIGINT, SIGTERM and SIGHUP on to the child unchanged, so it stops as a plain run would: Ctrl-C makes
    the Engine record CANCELLED and exit 130, SIGTERM ends it as it ends `os-optics project run`. A signal this
    process ignores (SIGINT of a background job) stays ignored, as it is for the child."""

    def forward(signum: int, _frame: Any) -> None:
        if os.name == "nt":
            return  # the console delivered Ctrl-C to the child too; keep reading its output
        if proc.poll() is None:
            try:
                proc.send_signal(signum)
            except OSError:
                pass

    previous: dict[int, Any] = {}
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        signum = getattr(signal, name, None)
        if signum is not None and signal.getsignal(signum) is not signal.SIG_IGN:
            previous[signum] = signal.signal(signum, forward)
    return previous
