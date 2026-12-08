"""``os-optics-kit live demo``: a live broadcast of real lens runs by several seats, in one command.

Usage:
  os-optics-kit live demo [--dest DIR] [--case NAME ... | --lenses N | --project P.json] [--seats N]
                          [--streams N] [--rounds N] [--max-heavy N] [--stagger-s S] [--gap-s S]
                          [--port PORT] [--no-open] [--exit-when-done]

Default: five lens cases of the kit, worked on at once by seats A1-A3. Each lens is one design case of the live
channel (one tab: sonnar, mwir, aspheric, achromat, zoom), and each run registers a version of it. A1 runs the Sonnar
telephoto as three branches of one design: the shipped design (d line) is the root version, the F and C lines are
versions whose parent is that root (``live run --parent``), and each line is edited once more on its own branch (a
lens radius or the image plane). The MWIR imager (refocused once), the aspheric lens (one run of ~3 min), an
achromatic objective (a focus sweep that goes back to an earlier version once, a branch) and a three-group zoom (35
to 105 mm, the variator and compensator moved as the case's zoom study solved them, one position run twice: a retry,
the same version's second attempt) are dealt to A2 and A3. Every run writes a new Project file
(DEST/projects/LENS/ID-N.json, an ``edit`` of an earlier one with its change record), so a design's identity is its
``--case``, never a file name. Each is an ordinary ``os-optics-kit live run --case ID`` into DEST/runs/ID/rN. At most
--max-heavy of the long runs (~1.2 GB and one CPU core each) run at once; the quick runs are spread between the long
results, so each result can be watched. The show takes 6-10 minutes.

--case NAME (repeatable; the first is A1's) or --lenses N (the first N of: sonnar-telephoto-lens,
midwave-infrared-imager, aspheric-lens, achromatic-imaging, three-group-zoom) choose the lenses from the kit's case
library; one lens is A1's alone. --project P.json broadcasts wavelength branches of your own Project instead (design
case "project").

The viewer keeps serving after the last run until Ctrl-C (``--exit-when-done`` stops it instead). Ctrl-C stops the
runs (the Engine records them as CANCELLED) and the viewer. Run the same command again to restart: a DEST the demo
wrote before (it holds ``.os-optics-kit-live-demo.json``) is cleared first; any other non-empty DEST is refused.

Stdout: one compact JSON record when the viewer is ready (its URL, the design cases with their seats, the workstreams)
and one when the runs have ended (per case, each run's version, parent, attempt number, exit code and outcome). Exit
codes: 0 every run ended (whatever its targets' outcome), 4 refused input, 130 Ctrl-C.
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

OWN_CASE = "project"  # the design case of a --project show
# The lenses of the ensemble, in their default order (--lenses N takes the first N).
#   id: the design case id (``live run --case``) and workstream id prefix; name: the case title; label: the first
#   run's note; heavy: a long run (one of --max-heavy slots); est: seconds, GB of one run on a desktop CPU.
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


def _radius_sites(document: dict[str, Any]) -> list[tuple[str, int, float]]:
    """One surface radius per lens element of the Project, ``(model_id, surface index, radius_mm)``, middle element
    first."""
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
    return [found[i] for i in middle_first]


def _radius_op(site: tuple[str, int, float], steps: int) -> dict[str, Any]:
    """The radius of ``site`` after ``steps`` gentle changes of 3 % each (an absolute value, as ``_refocus_op``)."""
    model_id, index, radius = site
    return {"op": "set_optical_model_value", "model_id": model_id, "path": f"/surfaces/{index}/radius_mm",
            "value": round(radius * 1.03 ** steps, 6)}


class _Branch:
    """What one variant has changed so far, relative to the base document. Every op the demo writes is an absolute
    setter applied to the branch's previous file, so this state alone decides the edited file's content: two states
    with the same ``key`` are the same Project (the same ``document_sha256``, the same version)."""

    def __init__(self, document: dict[str, Any], sites: list[tuple[str, int, float]]) -> None:
        self.document, self.sites = document, sites
        self.wavelength: float | None = None
        self.shift = 0.0  # mm along the first observation plane's normal
        self.steps = [0] * len(sites)  # radius changes per site

    def key(self) -> tuple[Any, ...]:
        return (self.wavelength, round(self.shift, 6) or 0.0, tuple(self.steps))

    def refocus(self, delta: float) -> list[dict[str, Any]]:
        op = _refocus_op(self.document, round(self.shift + delta, 6))
        if op is None:
            return []
        self.shift = round(self.shift + delta, 6)
        return [op]

    def bend(self, site: int) -> list[dict[str, Any]]:
        if not self.sites:
            return []
        site %= len(self.sites)
        self.steps[site] += 1
        return [_radius_op(self.sites[site], self.steps[site])]


def _merged(ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``ops`` with only the last setter of each target (a nudge replaces the round's own value)."""
    out: dict[tuple[Any, ...], dict[str, Any]] = {}
    for op in ops:
        target = (op["op"], op.get("observation_id"), op.get("model_id"), op.get("path"), op.get("instance_id"))
        out.pop(target, None)
        out[target] = op
    return list(out.values())


def plan_variants(document: dict[str, Any], streams: int, rounds: int) -> list[dict[str, Any]]:
    """The variants and their edits per round: ``[{"id", "label", "rounds": [ops or None, ...]}]``.

    Round 1 of each variant is a wavelength line of the visible spectrum (or the base design); every later round edits
    that variant again: a lens radius (the director eases toward that element) or the image plane (a refocus). Each
    round edits the variant's previous file, so a refocus moves on from the variant's own earlier shift. No two
    rounds of the plan are the same Project: one that would equal an earlier one (another branch, or this one) is
    moved further, so every round registers a version of its own with the parent the plan declares."""
    sources = _sources(document)
    sites = _radius_sites(document)
    variants = []
    lines = list(LINES) if sources else [LINES[0]]
    # the unedited first workstream runs the design's own wavelengths: named for the d line only when that is all it has
    own = {round(float(c["source_model"]["wavelength_nm"]), 1) for c in document.get("components", [])
           if isinstance(c.get("source_model"), dict) and isinstance(c["source_model"].get("wavelength_nm"), (int, float))}
    if own != {587.6}:
        lines[0] = (LINES[0][0], "design", None)
    while len(lines) < streams:
        lines.append((f"focus-{len(lines)}", f"focus {len(lines)}", None))
    seen: set[tuple[Any, ...]] = set()

    def distinct(branch: _Branch, ops: list[dict[str, Any]], at: int) -> list[dict[str, Any]] | None:
        # a guard, not the plan: the edits above already differ; nudge the image plane (or, without one, a radius)
        for _ in range(64):
            if branch.key() not in seen:
                break
            ops = ops + (branch.refocus(0.05) or branch.bend(at))
        seen.add(branch.key())
        return _merged(ops) or None

    for index, (stream_id, label, wavelength) in enumerate(lines[:streams]):
        branch = _Branch(document, sites)
        first: list[dict[str, Any]] = []
        if wavelength is not None:
            first = [{"op": "set_source_model", "instance_id": s, "changes": {"wavelength_nm": wavelength}}
                     for s in sources]
            if own != {round(wavelength, 1)}:
                branch.wavelength = wavelength
        elif stream_id.startswith("focus"):
            first = branch.refocus(-0.15 * index)
        rounds_ops = [distinct(branch, first, index)]
        for r in range(1, rounds):
            if (index + r) % 2 == 1 and sites:
                ops = branch.bend(index + r)
            else:
                ops = branch.refocus((0.2 if index % 2 else -0.2) * r)
            rounds_ops.append(distinct(branch, ops, index + r))
        variants.append({"id": stream_id, "label": label, "rounds": rounds_ops})
    return variants


def _sweep_shifts(attempts: int) -> list[float]:
    """The focus sweep's defocus per attempt in mm: alternating sides, a shrinking step, ending on the design focus."""
    return [0.0 if attempts == 1 else round(FOCUS_SWEEP_MM * (attempts - 1 - k) / (attempts - 1) * (-1) ** k, 3)
            for k in range(attempts)]


def _focus_sweep(document: dict[str, Any], attempts: int) -> list[list[dict[str, Any]] | None]:
    """Defocus to alternating sides with a shrinking step, ending on the design focus (+1.2, -0.96, ..., 0 mm)."""
    out: list[list[dict[str, Any]] | None] = []
    for shift in _sweep_shifts(attempts):
        op = _refocus_op(document, shift)
        out.append([op] if op else None)
    return out


def _zoom_picks(attempts: int) -> list[tuple[float, float, float]]:
    return [ZOOM_MM[round(k * (len(ZOOM_MM) - 1) / max(1, attempts - 1))] for k in range(attempts)]


def _zoom_series(document: dict[str, Any], attempts: int) -> list[list[dict[str, Any]] | None]:
    """Zoom from 35 to 105 mm: the variator (G2) and compensator (G3) move to the solved positions."""
    found = {c.get("instance_id"): (c.get("nominal_pose") or {}).get("position_mm") for c in document["components"]}
    poses: dict[str, list[Any]] = {g: p for g, p in found.items() if g in ("G2", "G3") and isinstance(p, list)}
    if len(poses) != 2:
        return [None] * attempts
    return [[{"op": "set_component_pose", "instance_id": group, "position_mm": [x, *poses[group][1:]]}
             for group, x in (("G2", v), ("G3", c))] for _efl, v, c in _zoom_picks(attempts)]


def _step(ops: list[dict[str, Any]] | None, label: str, base: int, parent: Any = None,
          retry: bool = False) -> dict[str, Any]:
    """One run of a workstream. ``base``: the index of this workstream's earlier step whose Project file is edited
    (or, with ``retry``, run again unchanged), -1 for the lens's own Project. ``parent``: None (declare nothing: the
    edit record or the case's current version decides), ``"root"`` (``--root``) or ``[workstream id, step index]``
    (``--parent`` = the version that step registered)."""
    return {"ops": ops, "label": label, "base": base, "parent": parent, "retry": retry}


def lens_workstreams(case: str | None, document: dict[str, Any], streams: int,
                     rounds: int) -> list[dict[str, Any]]:
    """A lens's workstreams: ``[{"id", "case_id", "label", "attempts": [step, ...], "heavy"}]`` (steps: ``_step``).

    ``case`` None (a --project) and the Sonnar: wavelength lines (``plan_variants``) as branches of one design case:
    the first line's first run is the root version, every other line starts from it (``--parent``) and each line's
    later runs continue its own branch (``--parent`` = the line's previous version: the case's current version moves
    between parallel branches, so a branch names its parent). The other lenses run in series: the first run declares
    ``--root`` (it starts the design case: else the lens's shipped file, the base its edit records, would be
    registered as a version before it), the later ones declare nothing (each new file's edit record names its
    parent): MWIR the design, then refocused; aspheric one run; achromat a focus
    sweep of 2 + 2 x ``rounds`` runs whose last goes back to the version before the previous one (an explicit branch);
    zoom 35 to 105 mm in 1 + 2 x ``rounds`` positions with the second position run twice (a retry: the same file, a
    second attempt of the same version)."""
    spec = LENSES.get(case or "", {})
    case_id = spec.get("id", OWN_CASE)
    quick = 2 + 2 * rounds
    if case is None or case == DEFAULT_CASE:
        variants = plan_variants(document, streams, rounds)
        ids = [f"{case_id}-{v['id'].split('-')[0]}" if case else v["id"] for v in variants]
        out = []
        for index, variant in enumerate(variants):
            steps = [_step(ops, variant["label"], r - 1,
                           [ids[index], r - 1] if r else ("root" if index == 0 else [ids[0], 0]))
                     for r, ops in enumerate(variant["rounds"])]
            out.append({"id": ids[index], "case_id": case_id, "label": variant["label"], "attempts": steps,
                        "heavy": True})
        return out
    if case == "midwave-infrared-imager":
        steps = [_step(None, spec["label"], -1)]
        for r in range(1, rounds):
            op = _refocus_op(document, 0.1 * r)
            steps.append(_step([op] if op else None, f"refocus +{0.1 * r:.1f} mm", r - 1))
    elif case == "aspheric-lens":
        steps = [_step(None, spec["label"], -1)]
    elif case == "achromatic-imaging":
        shifts = _sweep_shifts(quick)
        steps = [_step(ops, f"defocus {shift:+.2f} mm" if shift else "design focus", k - 1)
                 for k, (ops, shift) in enumerate(zip(_focus_sweep(document, quick), shifts))]
        back = quick - 3  # the last run starts again from the version before the previous one
        steps[-1].update(base=back, parent=["achromat", back])  # labelled with that version's id when it runs
    elif case == "three-group-zoom":
        picks = _zoom_picks(quick - 1)
        steps = [_step(ops, f"{efl:g} mm", k - 1)
                 for k, (ops, (efl, _v, _c)) in enumerate(zip(_zoom_series(document, quick - 1), picks))]
        steps.insert(2, _step(None, f"{picks[1][0]:g} mm, retry", 1, retry=True))
        for k in range(3, len(steps)):
            steps[k]["base"] = k - 1 if k > 3 else 1  # the step after the retry edits the retried file
    else:
        raise DemoError("UNKNOWN_CASE", f"no demo plan for case {case!r}")
    steps[0]["parent"] = "root"  # the shipped file is the base of the first edit, not a version of the case
    return [{"id": case_id, "case_id": case_id, "label": spec["label"], "attempts": steps, "heavy": spec["heavy"]}]


def plan_show(lenses: list[tuple[str | None, str, dict[str, Any]]], *, seats: int = 3, streams: int = 3,
              rounds: int = 2, stagger_s: float = 10.0, gap_s: float = 25.0) -> list[dict[str, Any]]:
    """Every workstream of the show with its seat and timing (no Engine needed).

    ``lenses``: ``[(case or None, title, document)]``, the first is the lead lens. Seats: the lead lens's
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
            plan.append({**ws, "seat": seat, "case": case, "title": name, "lens": index,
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
    """Seat -> the design cases it works on, in plan order."""
    table: dict[str, list[str]] = {}
    for ws in plan:
        cases = table.setdefault(ws["seat"], [])
        if ws["case_id"] not in cases:
            cases.append(ws["case_id"])
    return dict(sorted(table.items(), key=lambda item: int(item[0][1:])))


def case_table(plan: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The design cases of the show: ``[{"case", "title", "agent", "runs"}]`` in plan order."""
    table: dict[str, dict[str, Any]] = {}
    for ws in plan:
        entry = table.setdefault(ws["case_id"], {"case": ws["case_id"], "title": ws["title"], "agent": ws["seat"],
                                                 "runs": 0})
        entry["runs"] += len(ws["attempts"])
    return list(table.values())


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


def _identity(log: Path) -> dict[str, Any]:
    """The ``{"live": {...}}`` line ``live run`` writes on stderr once its version is registered (empty when absent:
    an unwritable channel, a refusal). Total."""
    try:
        lines = log.read_bytes().decode("utf-8", "replace").splitlines()
    except OSError:
        return {}
    for line in lines:
        if line.startswith('{"live"'):
            try:
                doc = json.loads(line)
            except ValueError:
                continue
            if isinstance(doc, dict) and isinstance(doc.get("live"), dict):
                return doc["live"]
    return {}


def _document_digest(project: Path) -> str | None:
    """The content identity a version records (``document_sha256``, ``registry.document_digest``); None when the
    file cannot be read."""
    from .registry import document_digest

    try:
        return document_digest(project.read_bytes())
    except OSError:
        return None


def _registered_version(channel: Path, case_id: str, project: Path) -> str | None:
    """The version of ``case_id`` that holds ``project``'s content (the lowest-numbered one, as ``live run`` reuses
    it), read from the channel's registry; None while there is none. Total: a registry being written reads as
    missing."""
    digest = _document_digest(project)
    if digest is None:
        return None
    try:
        from . import registry

        versions = registry.read_versions(channel, case_id)
        found = [(v.get("number"), v.get("version_id")) for v in versions.values()
                 if isinstance(v, dict) and v.get("document_sha256") == digest and isinstance(v.get("number"), int)]
    except Exception:  # noqa: BLE001 - the demo then runs that step without declaring a parent
        return None
    return min(found)[1] if found else None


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
    """Runs one workstream's steps in turn: edit, find the declared parent version, wait for a slot, ``live run``,
    wait for its end, pause."""

    PARENT_POLL_S = 0.25

    def __init__(self, ws: dict[str, Any], base: Path, dest: Path, show: _Show,
                 peers: dict[str, _Workstream] | None = None) -> None:
        super().__init__(name=f"live-demo-{ws['id']}", daemon=True)
        self.ws, self.base, self.dest, self.show = ws, base, dest, show
        self.peers = peers if peers is not None else {}
        self.results: list[dict[str, Any]] = []
        self.proc: subprocess.Popen | None = None
        self.error: str | None = None
        self.ran = 0
        self.files: list[Path] = []  # the Project file of each step written so far

    @property
    def channel(self) -> Path:
        return self.dest / "channel"

    def file_of(self, index: int) -> Path:
        """Step ``index``'s Project file, ``projects/LENS/ID-N.json`` for the N-th file the workstream writes (a retry
        writes none: it runs its base step's file again); the lens's own Project for -1."""
        steps = self.ws["attempts"]
        while index >= 0 and steps[index]["retry"]:
            index = steps[index]["base"]
        written = sum(1 for step in steps[:index + 1] if not step["retry"])
        return self.base if index < 0 else self.base.parent / f"{self.ws['id']}-{written}.json"

    def run(self) -> None:
        try:
            self._steps()
        finally:
            if self.ws["heavy"]:
                self.show.forfeit(len(self.ws["attempts"]) - self.ran)

    def _parent_version(self, parent: list[Any]) -> str | None:
        """The version id step ``parent = [workstream, index]`` registered. Another workstream's step is waited for
        (it may not have started yet) until it is registered or that workstream has ended; None when it never was
        (the run then declares no parent)."""
        ws_id, index = parent
        if ws_id == self.ws["id"]:
            for result in self.results:
                if result["step"] == index + 1 and result.get("version"):
                    return result["version"]
            return _registered_version(self.channel, self.ws["case_id"], self.file_of(index))
        producer = self.peers.get(ws_id)
        if producer is None:
            return None
        project = producer.file_of(index)
        while not self.show.stop.is_set():
            ended = producer.ident is not None and not producer.is_alive()  # started and done (read first)
            found = _registered_version(self.channel, self.ws["case_id"], project) if project.is_file() else None
            if found or ended:
                return found
            self.show.stop.wait(self.PARENT_POLL_S)
        return None

    def _steps(self) -> None:
        ws, stop = self.ws, self.show.stop
        sid = ws["id"]
        if stop.wait(ws["delay_s"]):
            return
        for number, step in enumerate(ws["attempts"], start=1):
            project = self.file_of(number - 1)
            if not step["retry"]:
                try:
                    _write_variant(self.file_of(step["base"]), step["ops"], project)
                except Exception as exc:  # noqa: BLE001 - one variant that the Engine refuses must not stop the others
                    self.error = f"{type(exc).__name__}: {exc}"
                    return
            declared: list[str] = []
            label = step["label"]
            if step["parent"] == "root":
                declared = ["--root"]
            elif step["parent"]:
                version = self._parent_version(step["parent"])
                if stop.is_set():
                    return
                declared = ["--parent", version] if version else []
                if version and step["parent"] != [sid, number - 2] and step["parent"][0] == sid:
                    label = f"{label}, from {version}"  # a branch back to an earlier version of this line
            run_dir = self.dest / "runs" / sid / f"r{number}"
            run_dir.parent.mkdir(parents=True, exist_ok=True)
            summary = run_dir.parent / f"r{number}.summary.json"
            log = self.dest / "logs" / f"{sid}-r{number}.log"
            command = _kit("live", "run", str(project), "--out-dir", str(run_dir), "--channel", str(self.channel),
                           "--case", ws["case_id"], "--case-title", ws["title"], *declared, "--label", label,
                           "--agent", ws["seat"])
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
            live = _identity(log)
            self.results.append({"step": number, "project": project.name, "label": label,
                                 "version": live.get("version"), "number": live.get("number"),
                                 "parent": live.get("parent"), "parent_basis": live.get("parent_basis"),
                                 "attempt": live.get("attempt"), "created": live.get("created"),
                                 "exit_code": code, **_outcome(summary), "start_s": started,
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


def ended_cases(plan: list[dict[str, Any]], streams: list[_Workstream]) -> list[dict[str, Any]]:
    """RUNS_ENDED per design case: ``case_table`` with ``runs`` = every run of its workstreams (``workstream``,
    ``step``, ``version``, ``parent``, ``attempt``, exit code and outcome), in attempt order (runs without one last)."""
    out = case_table(plan)
    for entry in out:
        runs = [{"workstream": s.ws["id"], **r} for s in streams if s.ws["case_id"] == entry["case"]
                for r in s.results]
        entry["runs"] = sorted(runs, key=lambda r: (not isinstance(r.get("attempt"), int), r.get("attempt") or 0,
                                                    r["start_s"]))
    return out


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
        peers: dict[str, _Workstream] = {}
        streams = [_Workstream(ws, bases[ws["case"]], dest, show, peers) for ws in plan]
        peers.update((stream.ws["id"], stream) for stream in streams)
        _print({"status": "READY", "url": ready.get("url"), "dest": dest.as_posix(),
                "channel": (dest / "channel").as_posix(), "cases": case_table(plan), "seats": seat_table(plan),
                "max_heavy": args.max_heavy,
                "streams": [{"id": w["id"], "case": w["case_id"], "seat": w["seat"], "title": w["title"],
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
                "cases": ended_cases(plan, streams),
                "streams": [{"id": s.ws["id"], "case": s.ws["case_id"], "seat": s.ws["seat"], "runs": s.results,
                             "error": s.error} for s in streams]})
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
