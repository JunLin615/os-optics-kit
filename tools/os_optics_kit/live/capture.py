"""Run ``os-optics project run --progress json`` as a child and copy its progress records into a live channel.

The agent-visible output is the Engine's: the child's stdout (the run summary JSON) with its names readable where the
stream can show them (``_output.readable``), its non-JSON stderr lines unchanged, and the exit code is the child's.
Only the JSON progress records on stderr are diverted, to the channel. Before the Engine starts, the run is
registered as an attempt of a version of a design case (``registry.py``) and one ``{"live": {...}}`` line on stderr
names that identity. The channel is a sidecar outside the run directory.

The Engine runs the bytes that were registered: a private copy of them in the Project's own folder (so its pattern
files resolve as they do for the Project), whose name is mapped back to the Project's in what the Engine prints. The
end record states whether the run directory holds a run of those bytes (``input_binding``). One live run at a time
writes a run directory (a per-user lock; RUN_DIR_BUSY).

The run records the conversation that published it (``session``, ``resolve_session``): ``--session``, else the
generic OS_OPTICS_KIT_LIVE_SESSION, else what an agent host gives every shell call (DSH_OSO_ROOT_SESSION_ID: the
top-level conversation, team helpers included; DSH_SESSION_ID: the calling agent's own session), else none.

A process a host bound to a design (``design_scope``: DSH_OSO_DESIGN_ID, ...) records the design and its working copy
(``design``, ``variant``) on the case, version and attempt, publishes into the bound workspace's own channel
(``channel.design_channel``) and, naming no case, takes a case of that design's own (``design_stream_id``).

Every run of a requirement also records its solution (``solution``, ``record.resolve_scope``); outside a host the
requirement is the current one of the workspace the Project lies in. When such a run finishes with a current result
of the bytes it registered (exit code 0-3, execution outcome COMPLETED or PARTIAL), it becomes a node of that
solution by itself (``record.run_node``): the attempt's end record gets the node's id (and the node's solution when
the attempt started before its requirement had one), and one ``{"node": {"node_id", "label", "solution",
"requirement", "created"}}`` line on stderr names it; stdout stays the Engine's summary, byte for byte as without a
requirement. A failed, cancelled or stale run is not committed. A run the design tree cannot record (a Project with
configurations, one that references files the tree cannot archive: ``record.unrecordable``) is not committed either,
without a warning: its end record says why once (``node_skipped``). A commit that is refused or fails never changes
the run: one NODE_NOT_RECORDED warning (also kept on the attempt's end record as ``node_warning``), the same exit
code.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import locale
import math
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import socket
import threading
import time
from typing import IO, Any, Sequence

from .._engine import require_engine
from .._filelock import open_lock
from ..study.store import _try_lock, _unlock, process_state
from . import registry
from .. import _output, _winjob, design_scope
from ..workflow_common import WorkflowError
from .channel import (channels_root, default_channel, default_label, default_stream_id, design_stream_id,
                      file_identity, keep_folder_channel, make_channel, run_dirs_lock_roots)
from .record import Scope, node_line, resolve_scope, run_node
from .registry import AttemptWriter, LiveRunError, Registration, valid_id

__all__ = ["LiveRunError", "default_channel", "default_stream_id", "run_stream"]


_NM_PER_UNIT = {"nm": 1.0, "um": 1e3, "mm": 1e6, "m": 1e9}
#: The seat (agent or worker) a run belongs to when ``--agent`` is not given: an orchestrator sets it once per worker.
AGENT_ENV = "OS_OPTICS_KIT_LIVE_AGENT"
#: Where the publishing conversation comes from when ``--session`` is not given, first set first: the kit's own
#: variable (any host or orchestrator), then the OS Optics host's top-level conversation (subagents roll up to it),
#: then the DeepSeek Harness's calling session.
SESSION_ENV = "OS_OPTICS_KIT_LIVE_SESSION"
SESSION_ENVS = (SESSION_ENV, "DSH_OSO_ROOT_SESSION_ID", "DSH_SESSION_ID")
NAME_MAX = 48
#: What a run that has a result to record ended with: the Engine's exit codes of a finished run and its execution
#: outcomes with a result (as ``adopt`` publishes them).
RESULT_EXIT_CODES = (0, 1, 2, 3)
RESULT_OUTCOMES = ("COMPLETED", "PARTIAL")
#: The ``os-optics-kit edit`` record beside a Project, when it describes exactly these bytes (``registry.edit_record``).
_changes = registry.edit_record


#: Seconds after which a private copy whose ``live run`` is gone is surely no longer read (the Engine reads its
#: Project once, at its start), so the next run beside it removes it.
STALE_COPY_S = 300.0


def _host_tag() -> str:
    return hashlib.sha256(socket.gethostname().encode("utf-8")).hexdigest()[:6]


def _sweep_copies(folder: str, stem: str, now: float | None = None) -> None:
    """Remove private copies a ``live run`` killed outright (SIGKILL, power loss) left beside the Project: written on
    this host, by a process that no longer lives, more than STALE_COPY_S ago. Another host's copies, or a running
    run's, are never touched. Total."""
    now = time.time() if now is None else now
    prefix = f".{stem}.live-{_host_tag()}-"
    try:
        names = [n for n in os.listdir(folder or ".") if n.startswith(prefix) and n.endswith(".json")]
    except OSError:
        return
    for name in names:
        pid_text = name[len(prefix):].split("-", 1)[0]
        path = os.path.join(folder, name)
        try:
            if not pid_text.isdigit() or now - os.stat(path).st_mtime < STALE_COPY_S:
                continue
            alive, _token = process_state(int(pid_text))
            if not alive:
                os.remove(path)
        except (OSError, ValueError):
            continue


def _private_copy(project: str, data: bytes) -> str:
    """Write ``data`` to a new file ``.<stem>.live-<host>-<pid>-<hex>.json`` beside the Project (created exclusively)
    and return its path in the form the Project was given, for the Engine to run: the Engine reads the registered
    bytes, and the Project's pattern files resolve from the same folder. The host and process in the name let a later
    run remove a copy a killed run left (``_sweep_copies``). Raises OSError when the folder takes no new file."""
    folder, name = os.path.split(project)
    stem = Path(name).stem
    _sweep_copies(folder, stem)
    for _ in range(3):
        copy = os.path.join(folder, f".{stem}.live-{_host_tag()}-{os.getpid()}-{secrets.token_hex(4)}.json")
        try:
            handle = open(copy, "xb")  # noqa: SIM115 - removed below when the write fails
        except FileExistsError:
            continue
        try:
            with handle:
                handle.write(data)
        except BaseException:
            with contextlib.suppress(OSError):
                os.remove(copy)
            raise
        return copy
    raise FileExistsError(f"no free private copy name beside {project}")


def _path_map(copy: str, project: str) -> list[tuple[bytes, bytes]]:
    """Byte replacements that turn the private copy's file name back into the Project's wherever the Engine prints
    it: as is (any folder form around it then reads as the Project's path as given), JSON-escaped, and in the
    encoding its output has: ``PYTHONIOENCODING``, else the locale's code page (GBK on a Chinese Windows, where
    file names are UTF-8), with the escapes stderr writes for a character that encoding does not hold, or what the
    error handler ``PYTHONIOENCODING`` names writes on stdout."""
    names = os.path.basename(copy), os.path.basename(project)
    forms = [[os.fsencode(name) for name in names], [json.dumps(name)[1:-1].encode("ascii") for name in names]]
    named, _, errors = os.environ.get("PYTHONIOENCODING", "").partition(":")
    for encoding, handler in ((named, "backslashreplace"), (named, errors or "strict"),
                              (locale.getencoding(), "backslashreplace")):
        with contextlib.suppress(LookupError, UnicodeError):  # none named, no such one, or one that cannot write it
            forms.append([name.encode(encoding, handler) for name in names])
    return list(dict.fromkeys((old, new) for old, new in forms))


def _mapped(data: bytes, pairs: list[tuple[bytes, bytes]]) -> bytes:
    for old, new in pairs:
        data = data.replace(old, new)
    return data


def _readable(data: bytes, stream: IO[str]) -> bytes:
    """The Engine's JSON summary with its names readable where ``stream`` can show them (``_output.readable``); output
    that is no single JSON document stays as it is."""
    try:
        text = data.decode("utf-8")
        json.loads(text)
        return _output.readable(text, stream).encode(getattr(stream, "encoding", None) or "utf-8")
    except (ValueError, LookupError):
        return data


def _engine_form_matches(run_bytes: bytes, data: bytes) -> bool:
    """Whether ``run_bytes`` (a run's ``project.json``) is the Engine's own form of the Project ``data``: the Engine
    writes the Project it parsed in its canonical form (defaults filled in, numbers as it holds them), so a Project
    written another way (``edit`` output, a hand-written file) is compared as the Engine reads it. False when the
    Engine cannot read ``data``: a run of it would not exist."""
    try:
        from os_optics.local import load_project

        return bool(json.loads(run_bytes.decode("utf-8")) == load_project(data).payload())
    except Exception:  # noqa: BLE001 - any failure is "not shown to be the same content"
        return False


def _input_binding(run_dir: Path, data: bytes, project_sha256: str) -> tuple[str | None, str]:
    """``(run_project_sha256, input_binding)`` of a run that wrote a new manifest: the sha256 of ``RUN/project.json``
    (None when it cannot be read) and "exact" when it holds the registered bytes or the Engine's form of them, else
    "changed"."""
    try:
        run_bytes = (run_dir / "project.json").read_bytes()
    except OSError:
        return None, "changed"
    run_sha = hashlib.sha256(run_bytes).hexdigest()
    if run_sha == project_sha256 or _engine_form_matches(run_bytes, data):
        return run_sha, "exact"
    return run_sha, "changed"


def _open_lock(path: Path) -> int:
    """A run-directory lock file opened (``open_lock``): a folder this process may not write is refused at once."""
    return open_lock(path, mode=0o600)


def _ignores_case(path: Path) -> bool:
    """Whether the file system names ``path`` the same in any case (Windows; macOS by default): the nearest existing
    folder whose name has letters is asked by its name in the other case."""
    if os.name == "nt":
        return True
    for folder in (path, *path.parents):
        other = folder.with_name(folder.name.swapcase()) if folder.name else folder
        if other != folder and folder.exists():
            with contextlib.suppress(OSError):
                return os.path.samefile(folder, other)
            return False
    return False


def _run_dir_lock(run_dir: Path) -> list[int]:
    """Take the locks of the run directory (``run-dirs/<hash>.lock`` in each of ``run_dirs_lock_roots``: beside the
    user's channels folder and in its workspace's channel folder, so it holds across channels and across a workspace
    created between two runs) and return their descriptors; release with ``_release``. RUN_DIR_BUSY while another
    live run, or the Engine a killed one left behind (``_run_engine``; POSIX: on Windows that Engine ends with it),
    holds one. A lock that cannot be taken for another reason (a folder the run may not write, as in an agent's
    sandboxed shell) is left out; with none, the run goes on without one (``input_binding`` still tells a result of
    other content)."""
    key = run_dir.as_posix()
    if _ignores_case(run_dir):
        key = key.lower()  # one folder, one lock, whatever the case of the path it was named by
    name = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32] + ".lock"
    held: list[int] = []
    for root in run_dirs_lock_roots(run_dir):
        path = root / name
        try:
            if root.parent != channels_root().parent:
                make_channel(root.parent)  # a workspace's channel folder is created private, as a channel is
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = _open_lock(path)
        except OSError:
            continue
        try:
            _try_lock(fd)
        except (BlockingIOError, PermissionError):  # held by another live run
            os.close(fd)
            _release(held)
            raise LiveRunError("RUN_DIR_BUSY", f"another live run is writing {run_dir.as_posix()}; give another "
                               "--out-dir", out_dir=run_dir.as_posix()) from None
        except OSError:
            os.close(fd)
            continue
        held.append(fd)
    return held


def _release(fds: list[int] | None) -> None:
    for fd in fds or ():
        with contextlib.suppress(OSError):
            _unlock(fd)
        with contextlib.suppress(OSError):
            os.close(fd)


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


def resolve_session(session: str | None,
                    environ: Any = None) -> tuple[str | None, str | None, dict[str, Any] | None]:
    """The conversation that publishes a run: ``(id, where it came from, warning)``. ``--session`` (refused when it is
    not an id: SESSION_INVALID), else the first of SESSION_ENVS that is set; a set value that is not an id is not
    recorded (a LIVE_SESSION_IGNORED warning) and none is; nothing set: none."""
    if session is not None:
        if not registry.valid_session(session):
            raise LiveRunError("SESSION_INVALID", f"--session must match {registry.SESSION_GRAMMAR}",
                               session=str(session)[:80])
        return session, "--session", None
    env = os.environ if environ is None else environ
    for name in SESSION_ENVS:
        value = (env.get(name) or "").strip()
        if not value:
            continue
        if registry.valid_session(value):
            return value, name, None
        return None, None, {"code": "LIVE_SESSION_IGNORED", "message": (
            f"${name} is not a conversation id ({registry.SESSION_GRAMMAR}); the run records no conversation"),
            "variable": name}
    return None, None, None


def resolve_design(environ: Any = None) -> design_scope.Binding | None:
    """The design binding of the environment (``design_scope.current``), or None; a malformed one is refused
    (DESIGN_ID_INVALID) as a LiveRunError."""
    try:
        return design_scope.current(environ)
    except WorkflowError as exc:
        raise LiveRunError(exc.code, str(exc), **getattr(exc, "details", {})) from None


def run_scope(project: str | Path | None, environ: Any = None) -> Scope:
    """The requirement and solution a run of ``project`` belongs to (``record.resolve_scope``); a malformed host
    binding is refused (DESIGN_ID_INVALID) as a LiveRunError."""
    try:
        return resolve_scope(project, environ)
    except WorkflowError as exc:
        raise LiveRunError(exc.code, str(exc), **getattr(exc, "details", {})) from None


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


#: What Windows reports of a process that Ctrl-C or Ctrl-Break ended before it could stop by itself.
STATUS_CONTROL_C_EXIT = 0xC000013A


def _exit_code(returncode: int) -> int:
    # A child killed by a signal reports -N; a shell reports 128 + N, which is also what sys.exit can carry.
    if returncode == STATUS_CONTROL_C_EXIT:
        return 130  # a cancelled run, as after Ctrl-C (and sys.exit cannot carry the number)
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


def _drain_stderr(pipe: IO[bytes], writer: AttemptWriter, stderr: IO[str],
                  pairs: list[tuple[bytes, bytes]] | None = None) -> None:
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
            _write_bytes(stderr, _mapped(raw, pairs or []))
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
        _output.print_json({"warning": {"code": code, "message": message, **details}}, stderr, separators=None)
    except (OSError, ValueError):
        pass


def _alias(value: Any, alias: Any, option: str, alias_option: str) -> Any:
    """The value of an option given by its name or by its older alias (both: they must agree)."""
    if value is not None and alias is not None and value != alias:
        raise LiveRunError("USAGE", f"{option} and {alias_option} name the same thing; give one of them",
                           option=option, value=value, alias=alias_option, alias_value=alias)
    return value if value is not None else alias


def _undeclared_case(channel_dir: Path, project_path: Path, changes: dict[str, Any] | None,
                     design: str | None = None, solution: str | None = None) -> str:
    """The case of a run that names none: the one case of the channel holding the version its edit record started
    from, else the old per-Project-file id (the Project's name and a short hash of its path). Bound to a design
    (``design``): only that design's cases are joined, and the per-file id is the design's own
    (``design_stream_id``). Of a solution (``solution``): one case per solution, so a file two solutions run keeps
    apart cases (each its own tab on the Live page): only cases that solution owns or nobody does
    (``registry.case_owner``: the solution of the run that created the case) are joined, and when the per-file case
    is another solution's this solution's per-file id is ``_solution_case``, ``design_stream_id(project,
    "<design>~<solution>")`` (the first solution keeps the file's case, so existing cases stay where they are). The
    owner is decided again under the case's lock when the run registers (``registry.register``'s ``solution_case``):
    two first runs of two solutions never share the case. Total."""
    base = (changes or {}).get("base_document_sha256")
    if isinstance(base, str):
        try:
            found = registry.cases_with_digest(channel_dir, base, design=design, solution=solution if design else None)
        except Exception:  # noqa: BLE001 - a channel that cannot be read only loses the lineage
            found = []
        if len(found) == 1:
            return found[0]
    if not design:
        return default_stream_id(project_path)
    case_id = design_stream_id(project_path, design)
    if solution is not None:
        try:
            owner = registry.case_owner(channel_dir, case_id)
        except Exception:  # noqa: BLE001 - a channel that cannot be read keeps the per-file id
            owner = None
        if owner not in (None, solution):
            return design_stream_id(project_path, f"{design}~{solution}")
    return case_id


def _solution_case(project_path: Path, case_id: str, design: str | None, solution: str | None) -> str | None:
    """The case a run of ``solution`` that named no case takes when the per-file case ``case_id`` turns out to be
    another solution's at registration (``registry.register``'s ``solution_case``); None for any other case."""
    if not design or solution is None or case_id != design_stream_id(project_path, design):
        return None
    return design_stream_id(project_path, f"{design}~{solution}")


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
    session: str | None = None,
    stream_id: str | None = None,
    project_name: str | None = None,
    engine_args: Sequence[str] = (),
    stdout: IO[str] | None = None,
    stderr: IO[str] | None = None,
    notices: IO[str] | None = None,
    node_out: IO[str] | None = None,
    require_base: bool = True,
) -> int:
    """Run the Project with a progress feed into the live channel; return the Engine's exit code.

    ``case`` is the design case the run belongs to (alias ``stream_id``; default: the case of the edit the Project
    came from when exactly one case holds its base, else an id from the Project's name and path); ``case_title`` its
    display name (alias ``project_name``; default on creation: the Project's folder for ``project.json``, else its
    file name). The run is an attempt of the version of its content: ``version`` names a new one, ``parent`` /
    ``parent_project`` / ``root`` declare its parent (default: the edit record's base, else the case's current
    version); it becomes the case's current version unless ``keep_current``. ``label`` is a short note of the
    run/version; ``agent`` the seat that started it (default: the ``OS_OPTICS_KIT_LIVE_AGENT`` environment variable,
    else none); ``session`` the conversation that publishes it (default: ``resolve_session`` from the environment),
    recorded on the attempt, a new version and a new case.

    The Engine runs a private copy of the bytes registered (``_private_copy``; LIVE_INPUT_UNPINNED when the
    Project's folder takes none, and the original file is run); the end record's ``input_binding`` says whether the
    run directory then holds a run of them (LIVE_INPUT_CHANGED when not).

    Raises ``LiveRunError`` for refused input (missing Project, bad ids or names, run directory and channel nested,
    a parent or version the case refuses, an edit record whose base is gone: BASE_NOT_REGISTERED (without
    ``require_base`` a warning, and the version's ancestry is ``unknown``: ``live.auto``), another live run writing the run directory: RUN_DIR_BUSY) before anything starts, and the kit's dependency error when the Engine
    is not installed. A channel that cannot be written never fails the run: a ``LIVE_CHANNEL_UNWRITABLE`` warning on
    stderr, and the run goes on without a broadcast.

    ``notices`` takes the wrapper's own lines (the ``{"live": ...}`` identity and the ``{"warning": ...}`` records)
    instead of ``stderr``, which then carries the Engine's stderr only (``live.auto``: the output of a plain
    ``os-optics project run``).

    A finished run of a requirement becomes a node of its solution (module docstring); ``node_out`` takes the
    ``{"node": ...}`` line that names it (default: ``stderr``; stdout is the Engine's alone)."""
    stdout = stdout if stdout is not None else sys.stdout
    stderr = stderr if stderr is not None else sys.stderr
    notices = notices if notices is not None else stderr
    node_out = node_out if node_out is not None else stderr
    project_path = Path(project).resolve()
    from .. import workflow_common as wc

    wc.refuse_unreadable(project_path, kind="file")  # a closed Project is READ_DENIED, not a missing one
    if not project_path.is_file():
        raise LiveRunError("INPUT_NOT_FOUND", f"Project file not found: {project_path.as_posix()}",
                           path=project_path.as_posix())
    run_dir = Path(out_dir).resolve()
    scope = run_scope(project_path)
    channel_dir = Path(channel).resolve() if channel is not None else default_channel(project_path)
    if _inside(run_dir, channel_dir) or _inside(channel_dir, run_dir):
        raise LiveRunError("CHANNEL_IN_RUN", "the live channel is a sidecar: --out-dir and the channel must not "
                           "contain one another", out_dir=run_dir.as_posix(), channel=channel_dir.as_posix())
    case = _alias(case, stream_id, "--case", "--stream-id")
    case_title = _alias(case_title, project_name, "--case-title", "--project-name")
    if case is not None and not valid_id(case):
        raise LiveRunError("CASE_ID_INVALID", "--case must match [a-z0-9][a-z0-9._-]{0,63}; --case-title takes a "
                           "display name in any language", case=case)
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
    session, _session_from, session_warning = resolve_session(session)
    require_engine()  # after the input checks, as the other commands do
    data = project_path.read_bytes()
    project_sha256 = hashlib.sha256(data).hexdigest()
    lock = _run_dir_lock(run_dir)  # RUN_DIR_BUSY: refused before anything is written
    copy: str | None = None
    try:
        budget, wavelengths = _project_facts(data)
        changes = _changes(project_path, project_sha256)
        design, variant = scope.design, scope.variant
        case_id = case if case is not None else _undeclared_case(channel_dir, project_path, changes, design,
                                                                 scope.solution)
        registration: Registration | None = None
        try:
            registration = registry.register(
                channel_dir, case_id, project_path, data, version=version, parent=parent,
                parent_project=parent_project, root=root, keep_current=keep_current, title=case_title,
                default_title=fitted_name(default_label(project_path)), label=label, agent=agent, changes=changes,
                session=session, design=design, variant=variant, solution=scope.solution,
                solution_case=None if case is not None else _solution_case(project_path, case_id, design,
                                                                           scope.solution),
                require_base=require_base)
            case_id = registration.case_id
        except LiveRunError:
            raise  # a refusal: nothing has started
        except Exception as exc:  # noqa: BLE001 - a channel that cannot be written or locked never stops a run
            _warn(notices, "LIVE_CHANNEL_UNWRITABLE", f"{type(exc).__name__}: {exc}", channel=channel_dir.as_posix())
        if registration is not None and channel is None:
            # Outside a workspace the default is the folder's cache channel: it stays the folder's channel when a
            # workspace is created around the folder later (the first `node commit`), as for the Viewer following it.
            with contextlib.suppress(OSError):
                keep_folder_channel(channel_dir, project_path)
        if session_warning is not None:
            _warn(notices, **session_warning)
        for warning in registration.warnings if registration is not None else ():
            _warn(notices, **warning)
        # The Engine runs the registered bytes: a private copy beside the Project, removed when the Engine exits.
        try:
            copy = _private_copy(str(project), data)
        except OSError as exc:
            _warn(notices, "LIVE_INPUT_UNPINNED", "the Project's folder takes no private copy, so the Engine reads the "
                  "file as it is when it starts; an edit before then is detected after the run",
                  project=project_path.as_posix(), reason=f"{type(exc).__name__}: {exc}")
        pairs = _path_map(copy, str(project)) if copy is not None else []
        engine_project = Path(copy).resolve() if copy is not None else project_path
        return _run_engine(
            project, out_dir, run_dir, channel_dir, case_id, registration, data, project_sha256, copy, pairs,
            engine_project, budget=budget, wavelengths=wavelengths, changes=changes, label=label, agent=agent,
            session=session, engine_args=engine_args, stdout=stdout, stderr=stderr, notices=notices,
            design=scope.fields(), scope=scope, node_out=node_out, lock=lock)
    finally:
        if copy is not None:
            with contextlib.suppress(OSError):
                os.remove(copy)
        _release(lock)


def _run_engine(project: str | Path, out_dir: str | Path, run_dir: Path, channel_dir: Path, case_id: str,
                registration: Registration | None, data: bytes, project_sha256: str, copy: str | None,
                pairs: list[tuple[bytes, bytes]], engine_project: Path, *, budget: Any, wavelengths: list[float],
                changes: dict[str, Any] | None, label: str | None, agent: str | None, engine_args: Sequence[str],
                stdout: IO[str], stderr: IO[str], session: str | None = None,
                design: dict[str, Any] | None = None, notices: IO[str] | None = None, scope: Scope | None = None,
                node_out: IO[str] | None = None, lock: Sequence[int] = ()) -> int:
    """Start the Engine on ``copy`` (else the Project as given), feed the attempt and end it, then record the run as
    a node of its solution when it has a result to record (``run_stream``). The private copy stays until
    ``run_stream`` removes it: the node is committed from it (the bytes that ran, with the Project's pattern files
    beside them), whatever the Project file holds by then. ``lock``: the run directory's (``_run_dir_lock``)."""
    notices = notices if notices is not None else stderr
    project_path = Path(project).resolve()
    manifest = run_dir / "manifest.json"
    manifest_before = file_identity(manifest)

    # The paths as given, so the summary the agent reads names them as `os-optics project run` would (the copy's
    # name is mapped back to the Project's).
    command = [sys.executable, "-m", "os_optics", "project", "run", copy if copy is not None else str(project),
               "--out-dir", str(out_dir), "--progress", "json", *engine_args]
    # POSIX: the child gets its own session so a terminal Ctrl-C reaches it once, through the handler below, not
    # twice (a second interrupt could cut the Engine's own cancellation short). Windows: the child stays in the
    # console group and receives Ctrl-C directly; the wrapper only waits.
    # The child also inherits the run directory's lock there: should this wrapper be killed, the Engine it leaves
    # behind keeps the directory busy until it ends. Windows has no such inheritance: there the Engine runs in a
    # kill-on-close job of this process (``_winjob``), so it ends with this wrapper, however the wrapper ends, and
    # the lock the wrapper held is released with no Engine left writing the directory (kit#148).
    popen_extra: dict[str, Any] = {"start_new_session": True, "pass_fds": tuple(lock)} if os.name != "nt" else {}
    # (the Engine's own monitor provider would feed this run a second time: the child is marked as fed)
    from .provider import FED_ENV

    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={**os.environ, FED_ENV: "1"}, **popen_extra)
    job: _winjob.Job | None = None
    writer = AttemptWriter(channel_dir, case_id, registration.version_id if registration else None)
    beater: _Beater | None = None
    returncode: int | None = None
    output = b""
    drain: threading.Thread | None = None
    previous: dict[int, Any] = {}
    run_project_sha256: str | None = None
    binding: str | None = None
    try:
        # Inside the try, so that the Engine is stopped (below) should this fail in a way it does not foresee.
        job = _winjob.kill_with_this_process(proc)
        if registration is not None:
            started_at, started_t = registry._stamp()
            _alive, token = process_state(os.getpid())
            writer.begin({
                "label": label,
                "agent": agent,
                "session": session,
                "project": project_path.as_posix(),
                "project_sha256": project_sha256,
                "document_sha256": registration.document_sha256,
                "engine_project": engine_project.as_posix(),  # what the Engine was given: the private copy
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
                **(design or {}),
            })
            if writer.error is not None:
                _warn(notices, "LIVE_CHANNEL_UNWRITABLE", writer.error, channel=channel_dir.as_posix())
            try:
                _output.print_json({"live": {
                    "case": case_id, "version": registration.version_id, "number": registration.number,
                    "parent": registration.parent, "parent_basis": registration.parent_basis,
                    "attempt": writer.attempt, "created": registration.created,
                    "registered_bases": registration.registered_bases, "session": session,
                    "channel": channel_dir.as_posix(), **(design or {})}}, notices, separators=None)
            except (OSError, ValueError):
                pass
            if writer.attempt is not None:  # claimed: it beats even when its events file could not be opened
                beater = _Beater(writer, registry.BEAT_S)
                beater.start()
        assert proc.stderr is not None and proc.stdout is not None
        drain = threading.Thread(target=_drain_stderr, args=(proc.stderr, writer, stderr, pairs),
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
        if job is not None:
            job.close()  # the Engine has ended: this ends what it may have left running in its job
        if drain is not None:
            drain.join(timeout=5)
        if beater is not None:
            beater.stop()
        # The attempt's result is the manifest it moved into place; an attempt that stopped early leaves the run
        # directory as it found it, and an earlier run there is not this attempt's result. That run must also be
        # of the registered bytes (the Engine's own copy in RUN/project.json): else it belongs to other content.
        manifest_after = file_identity(manifest)
        run_manifest = manifest_after if manifest_after != manifest_before else None
        if run_manifest is not None:
            run_project_sha256, binding = _input_binding(run_dir, data, project_sha256)
        writer.end(exit_code=_exit_code(returncode), run_dir=run_dir.as_posix(),
                   execution_outcome=_execution_outcome(output), run_manifest=run_manifest,
                   run_project_sha256=run_project_sha256, input_binding=binding)
    if binding == "changed":
        _warn(notices, "LIVE_INPUT_CHANGED", "the run directory holds a run of other Project content than the version "
              "this attempt registered (the file changed before the Engine read it, or another run wrote there); "
              "that result is not the version's", case_id=case_id, version=registration.version_id if registration else None,
              attempt=writer.attempt, project_sha256=project_sha256, run_project_sha256=run_project_sha256)
    printed = _readable(_mapped(output, pairs), stdout)
    _write_bytes(stdout, printed)
    code = _exit_code(returncode)
    if (scope is not None and scope.design and binding == "exact" and code in RESULT_EXIT_CODES
            and _execution_outcome(output) in RESULT_OUTCOMES):
        attempt = writer.attempt if registration is not None else None
        # the node is linked to this attempt directly (no search of the channel's history), and an unrecorded run's
        # hint names the Project file, not the private copy removed after the run
        found = run_node(copy if copy is not None else project_path, run_dir, scope, label=label,
                         original=project_path,
                         attempt=(channel_dir, case_id, attempt) if attempt is not None else None)
        node = found.get("node")
        if node is not None:
            if attempt is not None and found.get("linked_attempt") is None:
                _link_node(channel_dir, case_id, attempt, node["node_id"])  # a channel the commit did not look in
            if attempt is not None and scope.solution is None and node.get("solution"):
                # registered before its requirement had a solution: the end says which one the node went to
                with contextlib.suppress(Exception):
                    registry.amend_end(channel_dir, case_id, attempt, {"solution": node["solution"]})
            if node_out is stdout and printed and not printed.endswith(b"\n"):
                _write_bytes(stdout, b"\n")  # the line starts on a line of its own, after the summary
            node_line(node, node_out)
        elif found.get("warning") is not None:
            if attempt is not None:
                with contextlib.suppress(Exception):
                    registry.amend_end(channel_dir, case_id, attempt, {"node_warning": found["warning"]})
            _warn(notices, **found["warning"])
        elif found.get("skipped") is not None and attempt is not None:
            with contextlib.suppress(Exception):
                registry.amend_end(channel_dir, case_id, attempt, {"node_skipped": found["skipped"]})
    return code


def _link_node(channel_dir: Path, case_id: str, attempt: int, node_id: str) -> None:
    """Write the node's id on the attempt's end record (the link ``tree.commit`` makes for the channels it knows)."""
    try:
        from ..tree.api import _write_link

        _write_link(channel_dir, case_id, attempt, node_id)
    except Exception:  # noqa: BLE001 - a link that cannot be written never fails the run
        pass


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
    process ignores (SIGINT of a background job) stays ignored, as it is for the child. On Windows the child is sent
    Ctrl-C and Ctrl-Break (SIGBREAK) by the console itself; this process outlives them, to end the attempt and remove
    the private copy."""

    def forward(signum: int, _frame: Any) -> None:
        if os.name == "nt":
            return  # the console delivered Ctrl-C or Ctrl-Break to the child too; keep reading its output
        if proc.poll() is None:
            try:
                proc.send_signal(signum)
            except OSError:
                pass

    previous: dict[int, Any] = {}
    for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
        signum = getattr(signal, name, None)
        if signum is not None and signal.getsignal(signum) is not signal.SIG_IGN:
            previous[signum] = signal.signal(signum, forward)
    return previous
