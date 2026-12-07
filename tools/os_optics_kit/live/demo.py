"""``os-optics-kit live demo``: a live broadcast of concurrent real runs of a lens case, in one command.

Usage:
  os-optics-kit live demo [--dest DIR] [--streams N] [--rounds N] [--stagger-s S] [--gap-s S]
                          [--project P.json] [--port PORT] [--no-open] [--exit-when-done]

The demo copies a lens case (default ``sonnar-telephoto-lens``) into DEST, writes real variants of it with the kit's
``edit`` (one change record per variant), opens ``os-optics-kit view PROJECT --live`` on DEST/channel and starts one
``os-optics-kit live run`` per variant, a few seconds apart, so the runs overlap: every variant is a stream with its own
tab. When a stream's run ends, the next round edits that variant once more (a lens radius or the image plane) and
runs it again in the same tab. Each run is an ordinary Engine run into its own directory (DEST/runs/STREAM/aN).

The viewer keeps serving after the last run until Ctrl-C (``--exit-when-done`` stops it instead). Ctrl-C stops the
runs (the Engine records them as CANCELLED) and the viewer. Run the same command again to restart: a DEST the demo
wrote before (it holds ``.os-optics-kit-live-demo.json``) is cleared first; any other non-empty DEST is refused.

Stdout: one compact JSON record when the viewer is ready (its URL, the streams) and one when the runs have ended.
Exit codes: 0 every run ended (whatever its targets' outcome), 4 refused input, 130 Ctrl-C.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any

from ..result_summary import ArgumentParser, ERROR_EXIT, error_document, exit_status

PROG = "os-optics-kit live demo"
DEFAULT_CASE = "sonnar-telephoto-lens"
MARKER = ".os-optics-kit-live-demo.json"
MANAGED = ("projects", "runs", "channel", "logs", MARKER)
INTERRUPTED_EXIT = 130
# Fraunhofer lines: each variant's colour on screen is the colour of its wavelength.
LINES = (("d-line", "d 587.6 nm", None), ("f-line", "F 486.1 nm", 486.1327), ("c-line", "C 656.3 nm", 656.2725))


class DemoError(Exception):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), **self.details}


def build_parser() -> argparse.ArgumentParser:
    parser = ArgumentParser(prog=PROG, description=__doc__.split("\n")[0] if __doc__ else "",
                            formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("--dest", type=Path, default=Path("os-optics-live-demo"),
                        help="demo directory: variants, runs, live channel and logs (default ./os-optics-live-demo)")
    parser.add_argument("--project", type=Path, default=None,
                        help=f"a lens Project to broadcast instead of the {DEFAULT_CASE} case")
    parser.add_argument("--streams", type=int, default=3, help="concurrent variants, 1 to 4 (default 3)")
    parser.add_argument("--rounds", type=int, default=2, help="runs per variant, 1 to 3 (default 2)")
    parser.add_argument("--stagger-s", type=float, default=10.0, help="seconds between the first runs' starts")
    parser.add_argument("--gap-s", type=float, default=12.0,
                        help="seconds between a variant's result and its next, edited run")
    parser.add_argument("--port", type=int, default=0, help="viewer port on 127.0.0.1 (default: a free port)")
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    parser.add_argument("--exit-when-done", action="store_true", help="stop the viewer when the last run has ended")
    return parser


# ------------------------------------------------------------------------------------------------ variants

def _rotate(q: list[float], v: tuple[float, float, float]) -> list[float]:
    w, x, y, z = q
    n = math.sqrt(w * w + x * x + y * y + z * z) or 1.0
    w, x, y, z = w / n, x / n, y / n, z / n
    vx, vy, vz = v
    tx, ty, tz = 2 * (y * vz - z * vy), 2 * (z * vx - x * vz), 2 * (x * vy - y * vx)
    return [vx + w * tx + (y * tz - z * ty), vy + w * ty + (z * tx - x * tz), vz + w * tz + (x * ty - y * tx)]


def _sources(document: dict[str, Any]) -> list[str]:
    return [c["instance_id"] for c in document.get("components", [])
            if isinstance(c.get("source_model"), dict) and "wavelength_nm" in c["source_model"]]


def _refocus_op(document: dict[str, Any], shift_mm: float) -> dict[str, Any] | None:
    """Move the first observation plane along its normal (its local +Z) by ``shift_mm``."""
    for obs in document.get("observations", []):
        pose = obs.get("pose") or {}
        if "position_mm" in pose and not obs.get("device_instance_id"):
            normal = _rotate(pose.get("quaternion_wxyz") or [1.0, 0.0, 0.0, 0.0], (0.0, 0.0, 1.0))
            position = [float(p) + shift_mm * n for p, n in zip(pose["position_mm"], normal)]
            return {"op": "set_observation_pose", "observation_id": obs["observation_id"],
                    "position_mm": [round(p, 6) for p in position]}
    return None


def _radius_ops(document: dict[str, Any]) -> list[dict[str, Any]]:
    """One gentle radius change per lens element of the Project, middle element first."""
    found = []
    for model in document.get("optical_models", []):
        surfaces = (model.get("model") or {}).get("surfaces") or []
        for index, surface in enumerate(surfaces):
            try:
                radius = float(surface.get("radius_mm"))
            except (TypeError, ValueError):
                continue
            if math.isfinite(radius) and abs(radius) > 1.0:
                found.append((model["model_id"], index, radius))
                break
    middle_first = sorted(range(len(found)), key=lambda i: abs(i - len(found) // 2))
    return [{"op": "set_optical_model_value", "model_id": found[i][0], "path": f"/surfaces/{found[i][1]}/radius_mm",
             "value": round(found[i][2] * 1.03, 6)} for i in middle_first]


def plan_variants(document: dict[str, Any], streams: int, rounds: int) -> list[dict[str, Any]]:
    """The variants and their edits per round: ``[{"id", "label", "rounds": [ops or None, ...]}]``.

    Round 1 of each variant is a wavelength line of the visible spectrum (or the base design); every later round edits
    that variant again: a lens radius (the director eases toward that element) or the image plane (a refocus)."""
    sources = _sources(document)
    radius = _radius_ops(document)
    variants = []
    lines = list(LINES) if sources else [LINES[0]]
    while len(lines) < streams:
        lines.append((f"focus-{len(lines)}", f"focus {len(lines)}", None))
    for index, (stream_id, label, wavelength) in enumerate(lines[:streams]):
        first: list[dict[str, Any]] | None = None
        if wavelength is not None:
            first = [{"op": "set_source_model", "instance_id": s, "changes": {"wavelength_nm": wavelength}}
                     for s in sources]
        elif stream_id.startswith("focus"):
            op = _refocus_op(document, -0.15 * index)
            first = [op] if op else None
        later: list[list[dict[str, Any]] | None] = []
        for r in range(1, rounds):
            if (index + r) % 2 == 1 and radius:
                later.append([radius[(index + r) % len(radius)]])
            else:
                op = _refocus_op(document, (0.2 if index % 2 else -0.2) * r)
                later.append([op] if op else None)
        variants.append({"id": stream_id, "label": label, "rounds": [first, *later]})
    return variants


# ------------------------------------------------------------------------------------------------ workspace

def _prepare_dest(dest: Path) -> None:
    if dest.exists() and not dest.is_dir():
        raise DemoError("OUTPUT_EXISTS", f"{dest} is a file", dest=dest.as_posix())
    if dest.is_dir() and any(dest.iterdir()):
        if not (dest / MARKER).is_file():
            raise DemoError("OUTPUT_EXISTS", f"{dest} is not empty and was not written by the demo; choose --dest",
                            dest=dest.as_posix())
        for name in MANAGED:
            path = dest / name
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
    dest.mkdir(parents=True, exist_ok=True)
    (dest / MARKER).write_text(json.dumps({"schema": "os-optics-kit.live.demo", "schema_version": 1}) + "\n",
                               encoding="utf-8")


def _copy_source(project: Path | None, projects: Path) -> Path:
    """The base Project in DEST/projects, with the files beside it that it may read (a prescription, a CSV)."""
    if project is None:
        from ..cases import case_dir

        source = case_dir(DEFAULT_CASE) / "project.json"
    else:
        source = project.resolve()
        if not source.is_file():
            raise DemoError("NOT_FOUND", f"no Project file {project}", project=project.as_posix())
    projects.mkdir(parents=True, exist_ok=True)
    for sibling in source.parent.iterdir():
        if sibling.is_file() and sibling.suffix.lower() in (".json", ".csv") and sibling.name != source.name:
            shutil.copy2(sibling, projects / sibling.name)
    base = projects / "base.json"
    shutil.copy2(source, base)
    return base


def _write_variant(base: Path, ops: list[dict[str, Any]] | None, out: Path) -> None:
    if not ops:
        shutil.copy2(base, out)
        return
    from ..edit_project import edit_file

    edit_file(base, ops, out)


# ------------------------------------------------------------------------------------------------ processes

def _kit(*args: str) -> list[str]:
    return [sys.executable, "-m", "os_optics_kit", *args]


def _start_viewer(project: Path, channel: Path, port: int, no_open: bool, log: Path,
                  holder: list[subprocess.Popen]) -> dict:
    """Start the viewer (kept in ``holder`` at once, so a stop while it starts still stops it) and read its URL."""
    command = _kit("view", str(project), "--live", "--channel", str(channel), "--port", str(port))
    if no_open:
        command.append("--no-open")
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=log.open("ab"), text=True, encoding="utf-8")
    holder.append(proc)
    assert proc.stdout is not None
    line = proc.stdout.readline()
    try:
        ready = json.loads(line)
    except ValueError:
        proc.wait(timeout=10)
        raise DemoError("VIEWER_FAILED", f"the viewer did not start; see {log}", log=log.as_posix()) from None
    # Keep reading the viewer's stdout so it never blocks on a full pipe.
    threading.Thread(target=proc.stdout.read, daemon=True).start()
    return ready


class _Stream(threading.Thread):
    """Runs one variant's rounds in turn: edit, ``live run``, wait for its end, pause, edit again."""

    def __init__(self, variant: dict[str, Any], base: Path, dest: Path, delay: float, gap: float,
                 stop: threading.Event) -> None:
        super().__init__(name=f"live-demo-{variant['id']}", daemon=True)
        self.variant, self.base, self.dest, self.delay, self.gap, self.stop = variant, base, dest, delay, gap, stop
        self.results: list[dict[str, Any]] = []
        self.proc: subprocess.Popen | None = None
        self.error: str | None = None

    def run(self) -> None:
        sid = self.variant["id"]
        previous = self.base
        if self.stop.wait(self.delay):
            return
        for number, ops in enumerate(self.variant["rounds"], start=1):
            project = self.dest / "projects" / f"{sid}-{number}.json"
            try:
                _write_variant(previous, ops, project)
            except Exception as exc:  # noqa: BLE001 - one variant that the Engine refuses must not stop the others
                self.error = f"{type(exc).__name__}: {exc}"
                return
            previous = project
            run_dir = self.dest / "runs" / sid / f"a{number}"
            run_dir.parent.mkdir(parents=True, exist_ok=True)
            summary = run_dir.parent / f"a{number}.summary.json"
            log = self.dest / "logs" / f"{sid}-a{number}.log"
            command = _kit("live", "run", str(project), "--out-dir", str(run_dir), "--channel",
                           str(self.dest / "channel"), "--stream-id", sid, "--label", self.variant["label"])
            with summary.open("wb") as out, log.open("wb") as err:
                self.proc = subprocess.Popen(command, stdout=out, stderr=err)
                code = self.proc.wait()
            self.results.append({"attempt": number, "exit_code": code, "run_dir": run_dir.as_posix()})
            if code == INTERRUPTED_EXIT or self.stop.is_set():
                return
            if number < len(self.variant["rounds"]) and self.stop.wait(self.gap):
                return

    def terminate(self) -> None:
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass


def _stop_on_signals() -> None:
    """SIGTERM and SIGHUP (a closed terminal) stop the demo as Ctrl-C does, so its runs and viewer stop too."""

    def interrupt(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    if threading.current_thread() is not threading.main_thread():
        return
    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        signum = getattr(signal, name, None)
        if signum is not None:
            signal.signal(signum, interrupt)


def _stop_all(streams: list[_Stream], viewer: subprocess.Popen | None, stop: threading.Event) -> None:
    stop.set()
    deadline = time.monotonic() + 5.0  # Ctrl-C reached the runs too: let them record CANCELLED first
    for stream in streams:
        stream.join(timeout=max(0.0, deadline - time.monotonic()))
        stream.terminate()
    for stream in streams:
        stream.join(timeout=5.0)
    if viewer is not None and viewer.poll() is None:
        viewer.terminate()
        try:
            viewer.wait(timeout=10.0)
        except subprocess.TimeoutExpired:
            viewer.kill()


def _print(record: dict[str, Any]) -> None:
    print(json.dumps(record, ensure_ascii=True, separators=(",", ":")), flush=True)


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return exit_status(exc)
    streams: list[_Stream] = []
    viewers: list[subprocess.Popen] = []
    stop = threading.Event()
    try:
        _stop_on_signals()
        if not 1 <= args.streams <= 4:
            raise DemoError("USAGE", "--streams must be 1 to 4")
        if not 1 <= args.rounds <= 3:
            raise DemoError("USAGE", "--rounds must be 1 to 3")
        if not (0 <= args.port <= 65535) or args.stagger_s < 0 or args.gap_s < 0:
            raise DemoError("USAGE", "--port must be 0 to 65535 and --stagger-s/--gap-s not negative")
        from .._engine import require_engine

        require_engine()
        dest = args.dest.resolve()
        _prepare_dest(dest)
        (dest / "logs").mkdir()
        base = _copy_source(args.project, dest / "projects")
        variants = plan_variants(json.loads(base.read_text(encoding="utf-8")), args.streams, args.rounds)
        ready = _start_viewer(base, dest / "channel", args.port, args.no_open, dest / "logs" / "viewer.log", viewers)
        viewer = viewers[0]
        for index, variant in enumerate(variants):
            streams.append(_Stream(variant, base, dest, index * args.stagger_s, args.gap_s, stop))
        _print({"status": "READY", "url": ready.get("url"), "dest": dest.as_posix(),
                "channel": (dest / "channel").as_posix(),
                "streams": [{"id": v["id"], "label": v["label"], "runs": len(v["rounds"])} for v in variants]})
        for stream in streams:
            stream.start()
        while any(stream.is_alive() for stream in streams):
            time.sleep(0.5)
            if viewer.poll() is not None:
                raise DemoError("VIEWER_STOPPED", "the viewer stopped; see logs/viewer.log")
        _print({"status": "RUNS_ENDED", "url": ready.get("url"),
                "streams": [{"id": s.variant["id"], "runs": s.results, "error": s.error} for s in streams]})
        if not args.exit_when_done:
            while viewer.poll() is None:
                time.sleep(0.5)
        return 0
    except KeyboardInterrupt:
        return INTERRUPTED_EXIT
    except Exception as exc:  # noqa: BLE001
        error = exc.as_dict() if hasattr(exc, "as_dict") else error_document(exc)
        print(json.dumps({"error": error}, ensure_ascii=True, separators=(",", ":")), file=sys.stderr, flush=True)
        return ERROR_EXIT
    finally:
        _stop_all(streams, viewers[0] if viewers else None, stop)
