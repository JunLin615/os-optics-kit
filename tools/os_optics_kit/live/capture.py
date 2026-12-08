"""Run ``os-optics project run --progress json`` as a child and copy its progress records into a live channel.

The agent-visible output is the Engine's: the child's stdout (the run summary JSON) is passed through unchanged, its
non-JSON stderr lines too, and the exit code is the child's. Only the JSON progress records on stderr are diverted,
to the channel. Before the Engine starts, the run is registered as an attempt of a version of a design case
(``registry.py``) and one ``{"live": {...}}`` line on stderr names that identity. The channel is a sidecar outside
the run directory.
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
import socket
import threading
from typing import IO, Any, Sequence

from .._engine import require_engine
from ..study.store import process_state
from . import registry
from .channel import default_channel, default_label, default_stream_id, file_identity
from .registry import AttemptWriter, LiveRunError, Registration, valid_id

__all__ = ["LiveRunError", "default_channel", "default_stream_id", "run_stream"]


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
    """The ``os-optics-kit edit`` record beside the Project, only when it describes exactly these Project bytes:
    ``{"file", "ops", "targets", "base_document_sha256"}`` (the last names the content the edit started from, so the
    registry can link the version to its parent).

    Total: whatever the file holds, the answer is a record or None, never an error that would refuse the run."""
    record_path = project.with_name(project.stem + ".changes.json")
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        output = record.get("output") if isinstance(record, dict) else None
        if not isinstance(output, dict) or output.get("sha256") != project_sha256:
            return None
        base = record.get("base")
        base_digest = base.get("document_sha256") if isinstance(base, dict) else None
        return {"file": record_path.as_posix(), "ops": record.get("ops"),
                "targets": _change_targets(record.get("ops")),
                "base_document_sha256": base_digest if isinstance(base_digest, str) else None}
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


def _drain_stderr(pipe: IO[bytes], writer: AttemptWriter, stderr: IO[str]) -> None:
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


def _warn(stderr: IO[str], code: str, message: str, **details: Any) -> None:
    try:
        print(json.dumps({"warning": {"code": code, "message": message, **details}}), file=stderr, flush=True)
    except (OSError, ValueError):
        pass


def _alias(value: Any, alias: Any, option: str, alias_option: str) -> Any:
    """The value of an option given by its name or by its older alias (both: they must agree)."""
    if value is not None and alias is not None and value != alias:
        raise LiveRunError("USAGE", f"{option} and {alias_option} name the same thing; give one of them",
                           option=option, value=value, alias=alias_option, alias_value=alias)
    return value if value is not None else alias


def _undeclared_case(channel_dir: Path, project_path: Path, changes: dict[str, Any] | None) -> str:
    """The case of a run that names none: the one case of the channel holding the version its edit record started
    from, else the old per-Project-file id (the Project's name and a short hash of its path). Total."""
    base = (changes or {}).get("base_document_sha256")
    if isinstance(base, str):
        try:
            found = registry.cases_with_digest(channel_dir, base)
        except Exception:  # noqa: BLE001 - a channel that cannot be read only loses the lineage
            found = []
        if len(found) == 1:
            return found[0]
    return default_stream_id(project_path)


class _Beater:
    """Replaces the attempt's heartbeat now and every ``interval`` seconds from a daemon thread until stopped."""

    def __init__(self, writer: AttemptWriter, interval: float) -> None:
        self.writer = writer
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="os-optics-kit-live-beat", daemon=True)

    def start(self) -> None:
        self.writer.beat()
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.writer.beat()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5)


def run_stream(
    project: str | Path,
    out_dir: str | Path,
    *,
    channel: str | Path | None = None,
    case: str | None = None,
    case_title: str | None = None,
    version: str | None = None,
    parent: str | None = None,
    parent_project: str | Path | None = None,
    root: bool = False,
    keep_current: bool = False,
    label: str | None = None,
    agent: str | None = None,
    stream_id: str | None = None,
    project_name: str | None = None,
    engine_args: Sequence[str] = (),
    stdout: IO[str] | None = None,
    stderr: IO[str] | None = None,
) -> int:
    """Run the Project with a progress feed into the live channel; return the Engine's exit code.

    ``case`` is the design case the run belongs to (alias ``stream_id``; default: the case of the edit the Project
    came from when exactly one case holds its base, else an id from the Project's name and path); ``case_title`` its
    display name (alias ``project_name``; default on creation: the Project's folder for ``project.json``, else its
    file name). The run is an attempt of the version of its content: ``version`` names a new one, ``parent`` /
    ``parent_project`` / ``root`` declare its parent (default: the edit record's base, else the case's current
    version); it becomes the case's current version unless ``keep_current``. ``label`` is a short note of the
    run/version; ``agent`` the seat that started it (default: the ``OS_OPTICS_KIT_LIVE_AGENT`` environment variable,
    else none).

    Raises ``LiveRunError`` for refused input (missing Project, bad ids or names, run directory and channel nested,
    a parent or version the case refuses) before anything starts, and the kit's dependency error when the Engine is
    not installed. A channel that cannot be written never fails the run: a ``LIVE_CHANNEL_UNWRITABLE`` warning on
    stderr, and the run goes on without a broadcast."""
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
    case = _alias(case, stream_id, "--case", "--stream-id")
    case_title = _alias(case_title, project_name, "--case-title", "--project-name")
    if case is not None and not valid_id(case):
        raise LiveRunError("CASE_ID_INVALID", "--case must match [a-z0-9][a-z0-9._-]{0,63}", case=case)
    for option, value in (("--version", version), ("--parent", parent)):
        if (refusal := registry.version_id_error(option, value)) is not None:
            raise refusal
    if sum((parent is not None, parent_project is not None, bool(root))) > 1:
        raise LiveRunError("USAGE", "give at most one of --parent, --parent-project and --root")
    if parent_project is not None and not Path(parent_project).is_file():
        missing = Path(parent_project).resolve().as_posix()
        raise LiveRunError("PARENT_NOT_FOUND", f"--parent-project file not found: {missing}",
                           parent_project=missing)
    label = clean_name(label, "--label")
    if agent is not None:
        agent = clean_name(agent, "--agent")
    elif (os.environ.get(AGENT_ENV) or "").strip():
        agent = fitted_name(os.environ[AGENT_ENV])
    case_title = clean_name(case_title, "--case-title")
    require_engine()  # after the input checks, as the other commands do
    data = project_path.read_bytes()
    project_sha256 = hashlib.sha256(data).hexdigest()
    budget, wavelengths = _project_facts(data)
    changes = _changes(project_path, project_sha256)
    case_id = case if case is not None else _undeclared_case(channel_dir, project_path, changes)
    registration: Registration | None = None
    try:
        registration = registry.register(
            channel_dir, case_id, project_path, data, version=version, parent=parent, parent_project=parent_project,
            root=root, keep_current=keep_current, title=case_title,
            default_title=fitted_name(default_label(project_path)), label=label, agent=agent, changes=changes)
    except LiveRunError:
        raise  # a refusal: nothing has started
    except Exception as exc:  # noqa: BLE001 - a channel that cannot be written or locked never stops a run
        _warn(stderr, "LIVE_CHANNEL_UNWRITABLE", f"{type(exc).__name__}: {exc}", channel=channel_dir.as_posix())
    for warning in registration.warnings if registration is not None else ():
        _warn(stderr, **warning)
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
    writer = AttemptWriter(channel_dir, case_id, registration.version_id if registration else None)
    beater: _Beater | None = None
    returncode: int | None = None
    output = b""
    drain: threading.Thread | None = None
    previous: dict[int, Any] = {}
    try:
        if registration is not None:
            started_at, started_t = registry._stamp()
            _alive, token = process_state(os.getpid())
            writer.begin({
                "label": label,
                "agent": agent,
                "project": project_path.as_posix(),
                "project_sha256": project_sha256,
                "document_sha256": registration.document_sha256,
                "run_dir": run_dir.as_posix(),
                "started_at": started_at,
                "started_t": started_t,
                "pid": proc.pid,
                "wrapper_pid": os.getpid(),
                "host": socket.gethostname(),
                "process_namespace": registry.process_namespace(),  # where wrapper_pid names this process
                "process_started": token,
                "compute_budget": budget,
                "wavelengths_nm": wavelengths,
                "changes": changes,
                "engine_args": list(engine_args),
            })
            if writer.error is not None:
                _warn(stderr, "LIVE_CHANNEL_UNWRITABLE", writer.error, channel=channel_dir.as_posix())
            try:
                print(json.dumps({"live": {
                    "case": case_id, "version": registration.version_id, "number": registration.number,
                    "parent": registration.parent, "parent_basis": registration.parent_basis,
                    "attempt": writer.attempt, "created": registration.created,
                    "channel": channel_dir.as_posix()}}), file=stderr, flush=True)
            except (OSError, ValueError):
                pass
            if writer.attempt is not None:  # claimed: it beats even when its events file could not be opened
                beater = _Beater(writer, registry.BEAT_S)
                beater.start()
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
        if beater is not None:
            beater.stop()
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
