"""``os-optics`` with a live feed for its ordinary runs, where a product asks for one.

    python -m os_optics_kit.live.auto ARGS        # what a product's ``os-optics`` command runs for ``os-optics ARGS``

Every command is the Engine's own, in this process, with its arguments, output and exit code untouched, except one:
``project run PROJECT --out-dir DIR [options]`` while the environment asks for a feed (``OS_OPTICS_KIT_LIVE_AUTO`` set
to anything but ``0``, ``false``, ``no`` or ``off``). That run goes through ``capture.run_stream``, as
``os-optics-kit live run PROJECT --out-dir DIR`` does: it is registered as an attempt before the Engine starts, its
progress records reach the live channel while it runs (the Live page's Activity and Rate, the beams on its stage), and
its end record names the run it wrote. What the caller reads is what ``os-optics project run`` prints: the Engine's
stdout, the Engine's stderr without its progress records, the Engine's exit code. The wrapper's own lines (the
``{"live": ...}`` identity, the ``{"warning": ...}`` records) are not printed.

One line is added, on stderr, and only for a run that belongs to a requirement (``record.resolve_scope``): when the
finished run became a node of its solution (``capture.run_stream``), ``{"node": {"node_id", "label", "solution",
"requirement", "created"}}`` names that node after the Engine's own stderr, so the caller can cite it without a
second command. Stdout is never touched: it is the Engine's, byte for byte.

A host that publishes finished runs afterwards (``live.adopt``) finds such a run already published (ALREADY).

The Kit's own ordinary runs take the same feed under the same request: ``edit --run`` (``fed_run``) and the runs its
commands start as ``os-optics project run`` processes (``engine_module``: ``cases``, the run after ``optimize``).

The feed never costs a run. Only a command line this module reads with certainty is wrapped: one Project, one
``--out-dir``, and options of ``project run`` it knows (``VALUE_OPTIONS``, ``FLAGS``). A caller that reads the
progress itself (``--progress text`` or ``json``), ``-o``, ``-h``, an abbreviated or newer option, or a second
positional leave the command to the Engine as given; ``--progress none`` and ``auto`` print no progress to a caller
that is not a terminal, so such a run is fed all the same. So does a
refusal of the feed before anything started (``LiveRunError``: a run directory another live run is writing, a
malformed design binding, ...) and a Kit that cannot find its Engine.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import os
import sys
from typing import IO, cast

__all__ = ["AUTO_ENV", "enabled", "engine_module", "fed_run", "main", "plan"]

#: Set by a product's environment to feed its ordinary runs into the live channel.
AUTO_ENV = "OS_OPTICS_KIT_LIVE_AUTO"
_OFF = frozenset({"", "0", "false", "no", "off"})
#: Options of ``os-optics project run`` that take one value and do not change what a live run is.
VALUE_OPTIONS = ("--out-dir", "--pattern-dir", "--status-contract", "--pupil-rays", "--ray-data", "--max-memory-mib",
                 "--max-artifact-mib", "--catalog", "--model-kind", "--configuration")
#: Its options without a value.
FLAGS = ("--no-preflight",)
#: ``--progress`` values with which the caller reads no progress records: the feed takes them instead.
SILENT_PROGRESS = ("none", "auto")


class _Discard:
    """A text stream that keeps nothing (the wrapper's own lines of a run the caller started as a plain run)."""

    def write(self, text: str) -> int:
        return len(text)

    def flush(self) -> None:
        pass


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the environment asks for a live feed of ordinary runs."""
    environ = os.environ if environ is None else environ
    return (environ.get(AUTO_ENV) or "").strip().lower() not in _OFF


def plan(argv: Sequence[str], environ: Mapping[str, str] | None = None) -> tuple[str, str, list[str]] | None:
    """``(project, out_dir, engine_args)`` when ``argv`` is a ``project run`` this module wraps (module docstring) and
    the environment asks for a feed; else None: the Engine runs ``argv`` as given."""
    if not enabled(environ) or len(argv) < 3 or argv[0] != "project" or argv[1] != "run":
        return None
    project: str | None = None
    out_dir: str | None = None
    engine_args: list[str] = []
    tokens = list(argv[2:])
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        name, equals, value = token.partition("=")
        if token.startswith("--") and equals and name in (*VALUE_OPTIONS, "--progress"):
            pass  # --option=value
        elif token in (*VALUE_OPTIONS, "--progress"):
            if index >= len(tokens):
                return None
            name, value = token, tokens[index]
            index += 1
        elif token in FLAGS:
            engine_args.append(token)
            continue
        elif token.startswith("-") or project is not None:
            return None  # another option (--progress, -o, -h, an abbreviation, a newer one) or a second positional
        else:
            project = token
            continue
        if name == "--progress":
            if value not in SILENT_PROGRESS:
                return None  # the caller reads the progress itself
        elif name != "--out-dir":
            engine_args += [name, value]
        elif out_dir is not None:
            return None
        else:
            out_dir = value
    if not project or not out_dir:
        return None
    return project, out_dir, engine_args


def _live(project: str, out_dir: str, engine_args: list[str], *, quiet: bool = False) -> int | None:
    """The Engine's exit code after a run with a live feed; None when the feed refused the run before anything started
    (or cannot be loaded): the Engine then runs the command as given. ``quiet``: the Engine's output is not printed
    either (a caller that reads the run directory)."""
    try:
        from .._engine import DependencyError
        from ..workflow_common import WorkflowError
        from .capture import run_stream
        from .registry import LiveRunError
    except Exception:  # noqa: BLE001 - a Kit that cannot load its live modules still leaves a working os-optics
        return None
    silent = cast("IO[str]", _Discard())
    printed = silent if quiet else None  # None: this process's own streams
    try:
        return run_stream(project, out_dir, engine_args=engine_args, require_base=False, notices=silent,
                          stdout=printed, stderr=printed,
                          node_out=silent if quiet else sys.stderr)
    except (LiveRunError, DependencyError, WorkflowError):
        return None


def fed_run(project: str | os.PathLike, out_dir: str | os.PathLike, engine_args: Sequence[str] = (),
            environ: Mapping[str, str] | None = None) -> int | None:
    """Run ``project`` into ``out_dir`` with a live feed, printing nothing, when the environment asks for one: the
    Engine's exit code (0-3: the run directory holds the run). None when no feed is asked for or the feed refused the
    run before anything started: the caller then runs the Engine its own way."""
    if not enabled(environ):
        return None
    return _live(os.fspath(project), os.fspath(out_dir), list(engine_args), quiet=True)


def engine_module(environ: Mapping[str, str] | None = None) -> str:
    """The module a Kit command starts for ``os-optics`` (``python -m MODULE ARGS``): this one while the environment
    asks for a feed, so that the ``project run`` it starts is fed; else the Engine's."""
    return __name__ if enabled(environ) else "os_optics"


def _engine(argv: list[str]) -> int:
    """The Engine's command line in this process."""
    from os_optics.cli import main as engine_main

    return engine_main(argv, prog="os-optics")


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    found = plan(argv)
    if found is not None:
        code = _live(*found)
        if code is not None:
            return code
    return _engine(argv)


if __name__ == "__main__":
    raise SystemExit(main())
