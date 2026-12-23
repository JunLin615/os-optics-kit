"""Build the presentation demo from the beam-expander case: real runs, MP4, a Chinese 4K build and the bundle.

python scripts/presentation_demo.py OUT_DIR

Runs in an environment with the Kit, the Engine, the `render` and `media` extras, Chrome and a Chinese font, with the
catalog release of baseline.json. It runs the case, swaps a lens, sweeps the other one and moves it (the runs), then
builds the presentation with animations in English, rebuilds it in Chinese at 3840x2160, and bundles the first. OUT_DIR
(new) keeps `talk/`, `talk-zh-4k/` and `talk-bundle.zip` to look at.

The presentation tests check each of these steps on small figures. This is the full-size acceptance of a change to the
rendering, layout, animation or gallery code: CI builds it for a pull request that changes that code, the demo itself
(this script, its step in ci.yml, the CJK font action) or what it runs (the case, the edit, sweep and present modules)
and for the one that prepares a release (scripts/ci_plan.py: PRESENTATION_SOURCES, DEMO_DEFINITION, DEMO_CASE,
DEMO_COMMANDS), and for no other.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "cases" / "beam-expander"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0]).resolve()
    results = out / "results"
    results.mkdir(parents=True)  # never into an earlier demo
    shutil.copy(CASE / "project.json", results)
    shutil.copytree(CASE / "studies", results / "studies")
    bin_dir = sysconfig.get_path("scripts")

    def run(folder: Path, program: str, *arguments: str, exits: tuple[int, ...] = (0,)) -> None:
        executable = shutil.which(program, path=bin_dir)
        if executable is None:
            raise SystemExit(f"{program} is not installed next to {sys.executable}")
        print("+", program, *arguments, flush=True)
        code = subprocess.run([executable, *arguments], cwd=folder, stdout=subprocess.DEVNULL).returncode
        if code not in exits:
            raise SystemExit(f"{program} {arguments[0]}: exit {code}, expected {' or '.join(map(str, exits))}")

    kit = "os-optics-kit"
    run(results, "os-optics", "project", "run", "project.json", "--out-dir", "run")
    # the swapped lens misses its target (exit 1): that run is the "before" of the demo
    run(results, kit, "edit", "project.json", "--edits", "studies/beam_expander_swap_l2.json", "--out", "swapped.json",
        "--run", "swapped-run", exits=(1,))
    run(results, kit, "sweep", "studies/beam_expander_l2_sweep.json", "--base", "swapped.json", "--out", "l2-sweep")
    run(results, kit, "edit", "swapped.json", "--edits", "studies/beam_expander_move_l2.json", "--out", "final.json",
        "--run", "final-run")
    run(out, kit, "present", "init", "results/swapped-run", "results/final-run", "results/l2-sweep", "--out", "talk",
        "--animate", "--labels", "L2 swapped,L2 moved,L2 position", "--title", "Beam expander: restoring collimation")
    run(out, kit, "present", "build", "talk/presentation.json", "--quiet")
    run(out, kit, "present", "build", "talk/presentation.json", "--out", "talk-zh-4k", "--quiet",
        "--set", "theme.language=zh-CN", "--set", "theme.background=light", "--set", "theme.font_scale=1.3",
        "--set", "theme.size=4k")
    run(out, kit, "present", "bundle", "talk", "--out", "talk-bundle.zip")
    for folder in (results, out / "talk" / ".cache", out / "talk-zh-4k" / ".cache"):
        shutil.rmtree(folder, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
