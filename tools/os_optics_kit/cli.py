"""``os-optics-kit``: one command for the tools, the case collection and the optical-design agent skill.

Every subcommand is a module of this package with ``main(argv) -> int``; it is imported only when it runs, so
``os-optics-kit --help``, ``skills`` and ``cases list`` work without importing the engine.
"""

from __future__ import annotations

import difflib
import importlib
import os
import sys
import time

from . import _output
from ._version import __version__


def _engine_refusal(exc: BaseException) -> dict | None:
    """A structured refusal when ``exc`` comes from a missing or unsupported engine, else None.

    An engine older than the kit's requirement lacks APIs the kit calls; whatever that raises (``ImportError``,
    ``AttributeError``, ...) becomes ENGINE_UNSUPPORTED naming the required range, the installed version and the
    upgrade command, so no traceback reaches the user."""
    from . import _engine

    known = _engine.dependency_error(exc)
    installed = _engine.engine_version()
    if known is not None and known.get("code") != "ENGINE_UNSUPPORTED":
        return known
    if installed is None or _engine.engine_supported(installed):
        return known
    requirement = f"{_engine.ENGINE_DISTRIBUTION}{_engine.ENGINE_REQUIREMENT}"
    upgrade = f'python -m pip install --upgrade "{requirement}"'
    return {"code": "ENGINE_UNSUPPORTED",
            "message": f"this kit requires {requirement}; installed: {_engine.ENGINE_DISTRIBUTION} {installed}. "
                       f"Upgrade with: {upgrade}",
            "requirement": requirement, "installed": installed, "upgrade": upgrade}

#: The analyses that show on the Live page while they run, with the request or a Live channel (``live.activity``).
_FED = ("field-points", "optimize", "tolerance", "sensitivity", "sweep")


def _live_feed(name: str, rest: list[str]):
    """The live feed of an analysis command as a context manager (its value: the feed, or None); for every other
    command, and whenever the feed cannot be made, a context that does nothing."""
    import contextlib

    if name in _FED:
        try:
            from .live import activity

            return activity.command_feed(name, rest)  # on with the request or a Live channel for the work
        except Exception:  # noqa: BLE001 - the feed is never a reason for a command not to run
            pass
    return contextlib.nullcontext()


#: The commands whose work may import matplotlib, in this process or in the worker processes they start: only these
#: get a matplotlib folder this process may write (``_mplconfig.prepare``), so that no other command makes one
#: (``tests/test_mplconfig.py`` checks the list against the modules' imports). ``export`` is not one: of its
#: subcommands only ``manufacturing --pdf`` draws, and it prepares itself (``export_manufacturing._pdf_module``).
MATPLOTLIB_COMMANDS = frozenset({"plot", "sensitivity", "tolerance", "measurements", "sfr", "study", "image", "mtf",
                                 "present"})


# subcommand: (module, one-line summary). Keep in step with skills.json (each tool has a reference page
# skills/optical-design/tools/<command>.md).
COMMANDS: dict[str, tuple[str, str]] = {
    "summary": ("result_summary", "compact JSON summary of a run directory, with an exit code per outcome"),
    "edit": ("edit_project", "describe a Project's objects and apply edits by ID, atomically"),
    "sweep": ("sweep_parameters", "run a parameter sweep from a JSON spec, one saved run per sample"),
    "compare": ("compare_runs", "compare saved runs by target and plane ID, with freshness"),
    "plot": ("plot_results", "plot sweep targets, power distribution, bars and histograms (needs the plot extra)"),
    "report": ("build_report", "assemble a Markdown/JSON report from a study directory"),
    "sensitivity": ("sensitivity_analysis", "one-at-a-time sensitivity of selected targets"),
    "tolerance": ("tolerance_study", "seeded tolerance sampling under declared distributions"),
    "candidates": ("catalog_candidates", "rank catalog products for a requirement"),
    "measurements": ("analyze_measurements", "clean, fit and reference-normalize detector CSV data"),
    "fans": ("ray_fans", "ray fans: transverse/longitudinal aberration and OPD per field and wavelength"),
    "field": ("field_aberrations", "field curvature and distortion per field and wavelength"),
    "sfr": ("sfr", "slanted-edge SFR (ISO 12233 e-SFR) of an image, optionally beside a design MTF"),
    "study": ("study_tool", "run, resume, inspect and aggregate planned studies, in parallel worker processes"),
    "image": ("image_simulation", "simulate an angular scene with field-dependent geometric PSFs"),
    "mtf": ("mtf", "optical MTF curves of a run's imaging analysis: CSV, JSON and one figure per line"),
    "field-points": (
        "field_points",
        "turned-source field points of a Project: chief-ray hit, angle and MTF at a fixed plane",
    ),
    "optimize": (
        "optimize",
        "bounded optimization of a Project from a JSON spec, with history and the best feasible Project",
    ),
    "observe": (
        "observation.command",
        "finite emitters, mirror arrays and off-axis receivers: placement, paths, image quality, views and searches",
    ),
    "architecture": ("architecture", "build and recover lens starting points under a first-order budget"),
    "materials": ("materials", "discover local native materials and check wavelength coverage"),
    "zos": ("zos", "audit saved OpticStudio illumination and MTF reports or run a local bridge"),
    "zoom": ("zoom_study", "two moving groups' positions per focal length with the focus held on a fixed image plane"),
    "render3d": ("render3d", "inspect verified optics, measured paths and CAD or make Studio stills with OS Render"),
    "render": (
        "render_views",
        "render reproducible 3D figures with camera angles, roll and framing",
    ),
    "present": (
        "present",
        "presentation material from saved results: themed figures, comparisons, animations, gallery, bundle",
    ),
    "view": (
        "viewer_tool",
        "local read-only live viewer for a native Project JSON or saved run directory",
    ),
    "live": (
        "live_tool",
        "opt-in live telemetry: run a Project with a progress feed for 'view --live'; a demo broadcast",
    ),
    "import-prescription": ("import_prescription", "convert .zmx, .seq, .len or camera JSON to a native Project"),
    "export": (
        "export_tool",
        "a .zmx subset of the system and its check, a manufacturing table or a tolerance report",
    ),
    "modulator": ("modulator", "generic SLM/DMD profiles and drive patterns (.npy + SHA-256) for MODULATOR devices"),
    "cad": ("cad_tool", "import STEP, IGES or STL parts: optics as exact surfaces, mechanics as opaque facets"),
    "barrel": ("barrel_tool", "opt-in: put an absorbing barrel around coaxial lenses and measure the light it takes"),
    "optical-paths": ("optical_paths", "export finite traced ray paths, branches and coverage for assembly probes"),
    "mechanical": ("mechanical", "check finite rays, CAD fit and motion with OS Mech and inspect registered 3D views"),
    "dfx": ("dfx_tool", "opt-in DFM/DFA/DFT screening of a Project against a capability profile; read-only"),
    "jobs": ("numerical_jobs.command", "run numerical commands under one measured CPU budget, with receipts"),
    "node": ("node_tool", "design tree: commit Projects as nodes of a solution, mark, status, verify, diff, check out"),
    "requirement": ("requirement_tool", "the workspace's requirements outside a host: list, new, use, set"),
    "team": ("team_tool", "design team record: mission ledger, routes, tasks, role briefs, independent reviews, "
                          "private skills"),
    "mode": ("mode_tool", "design mode, Lens guidance and FAREMA controls"),
    "cases": ("cases", "list, show, copy and verify the engine-reproducible cases"),
    "skills": ("skills", "show and install the vendor-neutral optical-design agent skill and its references"),
    "contrib": ("contrib", "prepare a case or tool contribution as a PR-ready patch or bundle"),
    "figure": ("figure", "editable optical sections: paper SVG/PNG, article art, video layers and a local editor"),
}


def _usage() -> str:
    width = max(len(name) for name in COMMANDS)
    lines = [
        f"usage: os-optics-kit <command> [args]   (os-optics-kit {__version__})",
        "",
        "Tools, cases and an agent skill for OS Optics. 'os-optics-kit <command> --help' for details;",
        "'os-optics-kit skills show' prints the optical-design skill an agent reads first.",
        "",
        "commands:",
    ]
    lines += [f"  {name.ljust(width)}  {summary}" for name, (_, summary) in COMMANDS.items()]
    return "\n".join(lines)


def _unknown_command(name: str) -> str:
    """The refusal of a mistyped command: the commands it resembles, else all of them with the reason last."""
    refusal = f"os-optics-kit: unknown command {name!r}"
    near = difflib.get_close_matches(name.lower(), COMMANDS)
    if not near:
        return f"{_usage()}\n\n{refusal}"
    return f"{refusal}; did you mean {' or '.join(near)}? 'os-optics-kit --help' lists the commands"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["help"] and len(args) > 1:  # "help sweep" is "sweep --help"
        args = [args[1], "--help"]
    if not args or args[0] in ("-h", "--help", "help"):
        print(_usage())
        _command_record("--help", [], 0, 0.0)
        return 0
    if args[0] in ("-V", "--version"):
        print(f"os-optics-kit {__version__}")
        return 0
    name, rest = args[0], args[1:]
    if name not in COMMANDS:
        print(_unknown_command(name), file=sys.stderr)
        return 4
    # Check the current delivery before a reviewer can read a path, run an analysis or
    # switch workspaces. Portfolio events also have their own, narrower review rights.
    if (os.environ.get("DSH_SESSION_ID") and "OS_OPTICS_REVIEW_DIR" not in os.environ
            and not (name == "node" and rest[:2] == ["portfolio", "event"])):
        from .delivery.portfolio import guard_access
        from .workflow_common import WorkflowError

        try:
            guard_access(name)
        except WorkflowError as exc:
            _output.print_json({"error": exc.as_dict()}, sys.stderr, separators=None)
            return 4
    if name in MATPLOTLIB_COMMANDS:
        from . import _mplconfig

        _mplconfig.prepare()  # before any module imports matplotlib: a font cache folder this process may write
    module = importlib.import_module(f".{COMMANDS[name][0]}", __package__)
    program = sys.argv[0] if sys.argv else None
    # argparse's default prog: a parser without an explicit prog shows "os-optics-kit NAME" in its usage
    sys.argv[:1] = [f"os-optics-kit {name}"]
    started = time.monotonic()
    code = 1
    try:
        with _live_feed(name, rest) as feed:
            result = module.main(rest)
            if feed is not None:  # the command's own verdict: 0 to 3 are results, anything else a failure
                feed.close(0 if int(result or 0) in (0, 1, 2, 3) else 1)
        code = int(result or 0)
    except SystemExit as exc:  # a subcommand's argparse --help / usage exit
        code = 0 if exc.code is None else exc.code if isinstance(exc.code, int) else 4
        return code
    except Exception as exc:
        refusal = _engine_refusal(exc)
        if refusal is None:
            raise
        _output.print_json({"error": refusal}, sys.stderr, separators=None)
        code = 4
        return 4
    finally:
        sys.argv[:1] = [program] if program is not None else []
        _command_record(name, rest, code, time.monotonic() - started)
    return code


def _command_record(name: str, rest: list[str], code: int, duration_s: float) -> None:
    """The command as a command record of the Live channel, where there is one and it published no attempt
    (``live.provider.kit_command``); never a reason for the command to fail."""
    try:
        from .live.provider import kit_command

        kit_command(name, rest, code, duration_s)
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    raise SystemExit(main())
