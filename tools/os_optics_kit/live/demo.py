"""``os-optics-kit live demo``: a live broadcast of real lens runs by several seats, in one command.

Usage:
  os-optics-kit live demo [--dest DIR] [--case NAME ... | --lenses N | --project P.json] [--seats N]
                          [--streams N] [--rounds N] [--max-heavy N] [--stagger-s S] [--gap-s S]
                          [--port PORT] [--no-open] [--exit-when-done]

Default: five lens cases of the kit, worked on at once by seats A1-A3. A1 runs the Sonnar telephoto as three
wavelength lines (d, F, C), each edited once more (a lens radius or the image plane); the MWIR imager (refocused
once), the aspheric lens (one run of ~3 min), an achromatic objective (a focus sweep) and a three-group zoom (35 to
105 mm, the variator and compensator moved as the case's zoom study solved them) are dealt to A2 and A3. The first
run of a lens is the case as shipped or an ``edit`` of it, every later attempt an ``edit`` of the previous one (with
its change record); each is an ordinary ``os-optics-kit live run`` into
DEST/runs/STREAM/aN. At most --max-heavy of the long runs (~1.2 GB and one CPU core each) run at once; the quick
attempts are spread between the long results, so each result can be watched. The show takes 6-10 minutes.

--case NAME (repeatable; the first is A1's) or --lenses N (the first N of: sonnar-telephoto-lens,
midwave-infrared-imager, aspheric-lens, achromatic-imaging, three-group-zoom) choose the lenses; one lens is A1's
alone. --project P.json broadcasts wavelength variants of your own Project instead.

The viewer keeps serving after the last run until Ctrl-C (``--exit-when-done`` stops it instead). Ctrl-C stops the
runs (the Engine records them as CANCELLED) and the viewer. Run the same command again to restart: a DEST the demo
wrote before (it holds ``.os-optics-kit-live-demo.json``) is cleared first; any other non-empty DEST is refused.

Stdout: one compact JSON record when the viewer is ready (its URL, seats and streams) and one when the runs have
ended (each attempt's exit code and outcome). Exit codes: 0 every run ended (whatever its targets' outcome), 4 refused
input, 130 Ctrl-C.
"""

from __future__ import annotations

import argparse
import itertools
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
REVEAL_S = 18.0  # the page needs about this long to show one result; quick runs never land closer together
IDLE_GAPS = 3.0  # no result for this many --gap-s: the next quick attempt may run ahead of the long runs

# The lenses of the ensemble, in their default order (--lenses N takes the first N).
#   id: stream id prefix; heavy: a long run (one of --max-heavy slots); est: seconds, GB of one run on a desktop CPU.
LENSES: dict[str, dict[str, Any]] = {
    "sonnar-telephoto-lens": {"id": "sonnar", "name": "Sonnar telephoto", "heavy": True, "est": (85, 1.3)},
    "midwave-infrared-imager": {"id": "mwir", "name": "MWIR imager", "label": "3-5 µm", "heavy": True,
                                "est": (110, 1.1)},
    "aspheric-lens": {"id": "aspheric", "name": "Aspheric f/3.5", "label": "25° field", "heavy": True,
                      "est": (160, 1.0)},
    "achromatic-imaging": {"id": "achromat", "name": "Achromatic objective", "label": "focus sweep", "heavy": False,
                           "est": (3, 0.2)},
    "three-group-zoom": {"id": "zoom", "name": "Three-group zoom", "label": "zoom 35-105", "heavy": False,
                         "est": (3, 0.2)},
}
DEFAULT_CASES = tuple(LENSES)
# The three-group zoom's variator (G2) and compensator (G3) positions along the axis in mm per focal length in mm,
# with G1 fixed and the image plane held at 200 mm: the case's zoom study (studies/zoom.json, run with os-optics-kit zoom)
# (os-optics 0.15.0; 35, 70 and 105 mm are the study's anchors).
ZOOM_MM = ((35.0, 26.632265, 124.702155), (40.0, 30.965121, 123.976747), (50.0, 37.867966, 123.223305),
           (60.0, 43.333333, 123.333333), (70.0, 47.933078, 124.255258), (80.0, 51.937473, 125.916630),
           (90.0, 55.460606, 128.190908), (100.0, 58.541020, 130.901699), (105.0, 59.920530, 132.360927))
FOCUS_SWEEP_MM = 1.2  # the achromat's first defocus; the sweep closes in on the design focus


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
                        help="demo directory: Projects, runs, live channel and logs (default ./os-optics-live-demo)")
    parser.add_argument("--case", action="append", default=None, metavar="NAME",
                        help="a lens case to run (repeatable; the first is seat A1's)")
    parser.add_argument("--lenses", type=int, default=None, help="the first N lens cases, 1 to 5 (default 5)")
    parser.add_argument("--project", type=Path, default=None,
                        help="broadcast wavelength variants of this lens Project instead of the cases")
    parser.add_argument("--seats", type=int, default=3, help="seats (workers) A1..AN, 1 to 8 (default 3)")
    parser.add_argument("--streams", type=int, default=3,
                        help="workstreams of the Sonnar or --project (its wavelength lines), 1 to 4 (default 3)")
    parser.add_argument("--rounds", type=int, default=2,
                        help="runs per workstream of a long lens, 1 to 3 (default 2); a quick lens runs 2+2N")
    parser.add_argument("--max-heavy", type=int, default=4,
                        help="long runs at once, 1 to 8 (default 4; ~1.2 GB and one CPU core each)")
    parser.add_argument("--stagger-s", type=float, default=10.0, help="seconds between the first runs' starts (long runs start at least 18 s apart)")
    parser.add_argument("--gap-s", type=float, default=25.0,
                        help="seconds between a workstream's result and its next, edited run (a quick lens: twice)")
    parser.add_argument("--port", type=int, default=0, help="viewer port on 127.0.0.1 (default: a free port)")
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    parser.add_argument("--exit-when-done", action="store_true", help="stop the viewer when the last run has ended")
    return parser


# ------------------------------------------------------------------------------------------------ edits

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
    """Move the first observation plane along its normal (its local +Z) by ``shift_mm`` from where ``document`` has
    it (an absolute position, so applying it to an edited copy gives the same plane)."""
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
    # the unedited first workstream runs the design's own wavelengths: named for the d line only when that is all it has
    own = {round(float(c["source_model"]["wavelength_nm"]), 1) for c in document.get("components", [])
           if isinstance(c.get("source_model"), dict) and isinstance(c["source_model"].get("wavelength_nm"), (int, float))}
    if own != {587.6}:
        lines[0] = (LINES[0][0], "design", None)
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


def _focus_sweep(document: dict[str, Any], attempts: int) -> list[list[dict[str, Any]] | None]:
    """Defocus to alternating sides with a shrinking step, ending on the design focus (+1.2, -0.96, ..., 0 mm)."""
    out: list[list[dict[str, Any]] | None] = []
    for k in range(attempts):
        shift = 0.0 if attempts == 1 else FOCUS_SWEEP_MM * (attempts - 1 - k) / (attempts - 1) * (-1) ** k
        op = _refocus_op(document, round(shift, 3))
        out.append([op] if op else None)
    return out


def _zoom_series(document: dict[str, Any], attempts: int) -> list[list[dict[str, Any]] | None]:
    """Zoom from 35 to 105 mm: the variator (G2) and compensator (G3) move to the solved positions."""
    found = {c.get("instance_id"): (c.get("nominal_pose") or {}).get("position_mm") for c in document["components"]}
    poses: dict[str, list[Any]] = {g: p for g, p in found.items() if g in ("G2", "G3") and isinstance(p, list)}
    if len(poses) != 2:
        return [None] * attempts
    picks = [ZOOM_MM[round(k * (len(ZOOM_MM) - 1) / max(1, attempts - 1))] for k in range(attempts)]
    return [[{"op": "set_component_pose", "instance_id": group, "position_mm": [x, *poses[group][1:]]}
             for group, x in (("G2", v), ("G3", c))] for _efl, v, c in picks]


def lens_workstreams(case: str | None, document: dict[str, Any], streams: int,
                     rounds: int) -> list[dict[str, Any]]:
    """A lens's workstreams: ``[{"id", "label", "attempts": [ops or None, ...], "heavy"}]``.

    ``case`` None (a --project) and the Sonnar: wavelength lines (``plan_variants``). MWIR: the design, then refocused.
    Aspheric: one run. Achromat: a focus sweep, zoom: 35 to 105 mm, each 2 + 2 x ``rounds`` attempts."""
    spec = LENSES.get(case or "", {})
    prefix = spec.get("id")
    quick = 2 + 2 * rounds
    if case is None or case == DEFAULT_CASE:
        return [{"id": f"{prefix}-{v['id'].split('-')[0]}" if prefix else v["id"], "label": v["label"],
                 "attempts": v["rounds"], "heavy": True} for v in plan_variants(document, streams, rounds)]
    if case == "midwave-infrared-imager":
        later = [_refocus_op(document, 0.1 * r) for r in range(1, rounds)]
        attempts = [None, *[[op] if op else None for op in later]]
    elif case == "aspheric-lens":
        attempts = [None]
    elif case == "achromatic-imaging":
        attempts = _focus_sweep(document, quick)
    elif case == "three-group-zoom":
        attempts = _zoom_series(document, quick)
    else:
        raise DemoError("UNKNOWN_CASE", f"no demo plan for case {case!r}")
    return [{"id": prefix, "label": spec["label"], "attempts": attempts, "heavy": spec["heavy"]}]


def plan_show(lenses: list[tuple[str | None, str, dict[str, Any]]], *, seats: int = 3, streams: int = 3,
              rounds: int = 2, stagger_s: float = 10.0, gap_s: float = 25.0) -> list[dict[str, Any]]:
    """Every workstream of the show with its seat and timing (no Engine needed).

    ``lenses``: ``[(case or None, project name, document)]``, the first is the lead lens. Seats: the lead lens's
    workstreams are A1's; the other lenses are dealt in turn to A2..AN (A1 when ``seats`` is 1). Starts: the long
    workstreams ``stagger_s`` apart (the lead's first two, then the others' longest first, then the lead's others;
    at most --max-heavy run at once, the rest wait for a slot), the quick lenses in between. Gaps: ``gap_s`` after a
    long run's result, twice that after a quick one's. A quick series is spread over the whole show, however fast the
    host: its attempt i also waits until ``after_heavy[i]`` long runs have ended (``i - 1`` of its ``n - 1`` steps)
    or no result has come for a while."""
    plan: list[dict[str, Any]] = []
    others = [f"A{n}" for n in range(2, seats + 1)] or ["A1"]
    for index, (case, name, document) in enumerate(lenses):
        seat = "A1" if index == 0 else others[(index - 1) % len(others)]
        for ws in lens_workstreams(case, document, streams, rounds):
            plan.append({**ws, "seat": seat, "case": case, "project_name": name, "lens": index,
                         "est_s": LENSES.get(case or "", {}).get("est", (90, 1.3))[0]})
    heavy = [w for w in plan if w["heavy"]]
    lead = [w for w in heavy if w["lens"] == 0]
    order = lead[:2] + sorted((w for w in heavy if w["lens"] != 0), key=lambda w: -w["est_s"]) + lead[2:]
    for k, ws in enumerate(order):
        ws["delay_s"] = k * stagger_s
        ws["gap_s"] = gap_s
    heavy_runs = sum(len(w["attempts"]) for w in heavy)
    for k, ws in enumerate(w for w in plan if not w["heavy"]):
        ws["delay_s"] = (0.5 + 2 * k) * stagger_s
        ws["gap_s"] = 2 * gap_s
        n = len(ws["attempts"])
        ws["after_heavy"] = [heavy_runs * max(0, i - 1) // max(1, n - 1) for i in range(n)]
    for ws in heavy:
        ws["after_heavy"] = [0] * len(ws["attempts"])
    return plan


def seat_table(plan: list[dict[str, Any]]) -> dict[str, list[str]]:
    table: dict[str, list[str]] = {}
    for ws in plan:
        table.setdefault(ws["seat"], []).append(ws["id"])
    return dict(sorted(table.items(), key=lambda item: int(item[0][1:])))


def choose_lenses(cases: list[str] | None, lenses: int | None, project: Path | None) -> list[str | None]:
    """The lens cases of the show (None for --project), validated."""
    if project is not None and (cases or lenses is not None):
        raise DemoError("USAGE", "--project runs one Project; leave out --case and --lenses")
    if cases and lenses is not None:
        raise DemoError("USAGE", "choose the lenses with --case or --lenses, not both")
    if project is not None:
        return [None]
    if lenses is not None:
        if not 1 <= lenses <= len(DEFAULT_CASES):
            raise DemoError("USAGE", f"--lenses must be 1 to {len(DEFAULT_CASES)}")
        return list(DEFAULT_CASES[:lenses])
    if not cases:
        return list(DEFAULT_CASES)
    unknown = [c for c in cases if c not in LENSES]
    if unknown:
        raise DemoError("UNKNOWN_CASE", f"no demo lens {unknown[0]!r}; choose from: {', '.join(DEFAULT_CASES)}",
                        case=unknown[0], cases=list(DEFAULT_CASES))
    if len(set(cases)) != len(cases):
        raise DemoError("USAGE", "each --case may be given once")
    return list(cases)


def _validate(args: argparse.Namespace) -> None:
    for name, low, high in (("seats", 1, 8), ("streams", 1, 4), ("rounds", 1, 3), ("max_heavy", 1, 8)):
        value = getattr(args, name)
        if not low <= value <= high:
            raise DemoError("USAGE", f"--{name.replace('_', '-')} must be {low} to {high}")
    if not (0 <= args.port <= 65535):
        raise DemoError("USAGE", "--port must be 0 to 65535")
    for name in ("stagger_s", "gap_s"):
        value = getattr(args, name)
        if not (math.isfinite(value) and 0 <= value <= 3600):
            raise DemoError("USAGE", f"--{name.replace('_', '-')} must be 0 to 3600 seconds")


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


def _source_project(case: str | None, project: Path | None) -> Path:
    if case is None:
        assert project is not None
        source = project.resolve()
        if not source.is_file():
            raise DemoError("NOT_FOUND", f"no Project file {project}", project=project.as_posix())
        return source
    from ..cases import case_dir

    return case_dir(case) / "project.json"


def _project_name(case: str | None, source: Path) -> str:
    if case is not None:
        return LENSES[case]["name"]
    from .channel import default_label

    return " ".join(default_label(source).split())[:48] or "Project"


def _copy_source(source: Path, folder: Path) -> Path:
    """The base Project in its own folder of DEST/projects, with the files beside it it may read (a prescription)."""
    folder.mkdir(parents=True, exist_ok=True)
    for sibling in source.parent.iterdir():
        if sibling.is_file() and sibling.suffix.lower() in (".json", ".csv") and sibling.name != source.name:
            shutil.copy2(sibling, folder / sibling.name)
    base = folder / source.name
    shutil.copy2(source, base)
    return base


def _write_variant(base: Path, ops: list[dict[str, Any]] | None, out: Path) -> None:
    if not ops:
        shutil.copy2(base, out)
        return
    from ..edit_project import edit_file

    edit_file(base, ops, out)


def _outcome(summary: Path) -> dict[str, Any]:
    """Status and targets met of a run's summary JSON (empty when it holds none)."""
    try:
        doc = json.loads(summary.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    req: dict[str, Any] = doc["requirements"] if isinstance(doc.get("requirements"), dict) else {}
    met, unmet = len(req.get("met") or []), len(req.get("unmet") or [])
    others = len(req.get("indeterminate") or []) + len(req.get("not_applicable") or [])
    out: dict[str, Any] = {"status": doc.get("status")}
    if met + unmet + others:
        out["met"] = f"{met}/{met + unmet + others}"
    return out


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


class _Show:
    """Shared pacing: FIFO slots for the long runs, and a reveal gate that keeps quick results apart."""

    def __init__(self, max_heavy: int, reveal_s: float, stop: threading.Event, idle_s: float = math.inf) -> None:
        self.max_heavy, self.reveal_s, self.stop, self.idle_s = max_heavy, reveal_s, stop, idle_s
        self.cond = threading.Condition()
        self.queue: list[tuple[float, float, int]] = []
        self._tickets = itertools.count()
        self.heavy = 0
        self.heavy_done = 0  # long runs ended (or given up: a workstream that stopped early)
        self.quiet_until = 0.0
        self.next_heavy = 0.0  # long runs start a reveal apart, so two of one length never end together
        self.start()

    def start(self) -> None:
        self.t0 = self.last_result = time.monotonic()

    def now(self) -> float:
        return round(time.monotonic() - self.t0, 1)

    def acquire(self, heavy: bool, after_heavy: int = 0, est_s: float = 0.0) -> bool:
        """Wait for a long-run slot (the longest waiting run first, then first come, first served: the show ends
        sooner), or for ``after_heavy`` long runs to end (or no result for ``idle_s``) and then the reveal gate;
        False when stopped."""
        ticket = (-est_s, time.monotonic(), next(self._tickets))  # longest first, then first come; never a tie
        with self.cond:
            if heavy:
                self.queue.append(ticket)
            try:
                while not self.stop.is_set():
                    wait = 0.5
                    if heavy and min(self.queue) is ticket and self.heavy < self.max_heavy:
                        wait = self.next_heavy - time.monotonic()
                        if wait <= 0:
                            self.heavy += 1
                            self.next_heavy = time.monotonic() + self.reveal_s
                            return True
                    due = self.heavy_done >= after_heavy or time.monotonic() - self.last_result >= self.idle_s
                    if not heavy and due:
                        wait = self.quiet_until - time.monotonic()
                        if wait <= 0:
                            self.quiet_until = time.monotonic() + self.reveal_s
                            return True
                    self.cond.wait(timeout=min(0.5, wait))
                return False
            finally:
                if heavy and ticket in self.queue:
                    self.queue.remove(ticket)
                self.cond.notify_all()

    def release(self, heavy: bool) -> None:
        with self.cond:
            if heavy:
                self.heavy -= 1
                self.heavy_done += 1
            self.last_result = time.monotonic()
            self.quiet_until = max(self.quiet_until, self.last_result + self.reveal_s)
            self.cond.notify_all()

    def forfeit(self, runs: int) -> None:
        """Long runs a stopped workstream will never run count as ended, so no quick series waits on them."""
        with self.cond:
            self.heavy_done += runs
            self.cond.notify_all()


class _Workstream(threading.Thread):
    """Runs one workstream's attempts in turn: edit, wait for a slot, ``live run``, wait for its end, pause."""

    def __init__(self, ws: dict[str, Any], base: Path, dest: Path, show: _Show) -> None:
        super().__init__(name=f"live-demo-{ws['id']}", daemon=True)
        self.ws, self.base, self.dest, self.show = ws, base, dest, show
        self.results: list[dict[str, Any]] = []
        self.proc: subprocess.Popen | None = None
        self.error: str | None = None
        self.ran = 0

    def run(self) -> None:
        try:
            self._attempts()
        finally:
            if self.ws["heavy"]:
                self.show.forfeit(len(self.ws["attempts"]) - self.ran)

    def _attempts(self) -> None:
        ws, stop = self.ws, self.show.stop
        sid = ws["id"]
        previous = self.base
        if stop.wait(ws["delay_s"]):
            return
        for number, ops in enumerate(ws["attempts"], start=1):
            project = self.base.parent / f"{sid}-{number}.json"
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
                           str(self.dest / "channel"), "--stream-id", sid, "--label", ws["label"],
                           "--agent", ws["seat"], "--project-name", ws["project_name"])
            if not self.show.acquire(ws["heavy"], ws["after_heavy"][number - 1], ws["est_s"]):
                return
            started = self.show.now()
            try:
                with summary.open("wb") as out, log.open("wb") as err:
                    self.proc = subprocess.Popen(command, stdout=out, stderr=err)
                    code = self.proc.wait()
            finally:
                self.ran += 1
                self.show.release(ws["heavy"])
            self.results.append({"attempt": number, "exit_code": code, **_outcome(summary), "start_s": started,
                                 "end_s": self.show.now(), "run_dir": run_dir.as_posix()})
            if code == INTERRUPTED_EXIT or stop.is_set():
                return
            if number < len(ws["attempts"]) and stop.wait(ws["gap_s"]):
                return

    def terminate(self) -> None:
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass


def _stop_on_signals() -> dict[int, Any]:
    """SIGTERM and SIGHUP (a closed terminal) stop the demo as Ctrl-C does, so its runs and viewer stop too.

    Returns the handlers it replaced (restored when the demo returns)."""

    def interrupt(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    previous: dict[int, Any] = {}
    if threading.current_thread() is not threading.main_thread():
        return previous
    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        signum = getattr(signal, name, None)
        if signum is not None:
            previous[signum] = signal.signal(signum, interrupt)
    return previous


def _hold_signals() -> dict[int, Any]:
    """While the demo stops, a repeated Ctrl-C or SIGTERM is ignored: the stop is bounded (about 20 s at most) and
    must finish, or the viewer and runs outlive it. Returns the handlers it replaced."""

    held: dict[int, Any] = {}
    if threading.current_thread() is not threading.main_thread():
        return held
    for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
        signum = getattr(signal, name, None)
        if signum is not None:
            held[signum] = signal.signal(signum, signal.SIG_IGN)
    return held


def _stop_all(streams: list[_Workstream], viewer: subprocess.Popen | None, stop: threading.Event) -> None:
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
    except ValueError as exc:  # a usage error
        print(json.dumps({"error": {"code": "USAGE", "message": str(exc)}}, ensure_ascii=True,
                         separators=(",", ":")), file=sys.stderr, flush=True)
        return ERROR_EXIT
    streams: list[_Workstream] = []
    viewers: list[subprocess.Popen] = []
    stop = threading.Event()
    handlers: dict[int, Any] = {}
    try:
        _validate(args)
        cases = choose_lenses(args.case, args.lenses, args.project)
        handlers = _stop_on_signals()
        from .._engine import require_engine

        require_engine()
        dest = args.dest.resolve()
        sources = [(case, _source_project(case, args.project)) for case in cases]
        _prepare_dest(dest)
        (dest / "logs").mkdir()
        lenses, bases = [], {}
        for case, source in sources:
            base = _copy_source(source, dest / "projects" / (case or "project"))
            bases[case] = base
            lenses.append((case, _project_name(case, source), json.loads(base.read_text(encoding="utf-8"))))
        plan = plan_show(lenses, seats=args.seats, streams=args.streams, rounds=args.rounds,
                         stagger_s=args.stagger_s, gap_s=args.gap_s)
        ready = _start_viewer(bases[cases[0]], dest / "channel", args.port, args.no_open,
                              dest / "logs" / "viewer.log", viewers)
        viewer = viewers[0]
        show = _Show(args.max_heavy, min(REVEAL_S, args.gap_s), stop, idle_s=IDLE_GAPS * args.gap_s)
        streams = [_Workstream(ws, bases[ws["case"]], dest, show) for ws in plan]
        _print({"status": "READY", "url": ready.get("url"), "dest": dest.as_posix(),
                "channel": (dest / "channel").as_posix(), "seats": seat_table(plan), "max_heavy": args.max_heavy,
                "streams": [{"id": w["id"], "seat": w["seat"], "project_name": w["project_name"],
                             "label": w["label"], "runs": len(w["attempts"]), "heavy": w["heavy"],
                             "start_s": w["delay_s"]} for w in plan]})
        show.start()
        for stream in streams:
            stream.start()
        while any(stream.is_alive() for stream in streams):
            time.sleep(0.5)
            if viewer.poll() is not None:
                raise DemoError("VIEWER_STOPPED", "the viewer stopped; see logs/viewer.log")
        _print({"status": "RUNS_ENDED", "url": ready.get("url"), "elapsed_s": show.now(),
                "streams": [{"id": s.ws["id"], "seat": s.ws["seat"], "runs": s.results, "error": s.error}
                            for s in streams]})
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
        held = _hold_signals()
        try:
            _stop_all(streams, viewers[0] if viewers else None, stop)
        finally:
            for signum, handler in held.items():
                signal.signal(signum, handlers.get(signum, handler))
