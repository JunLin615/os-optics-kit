# Agent guide

Install `python -m pip install "os-optics[protected]" os-optics-kit` (Python 3.11+).
See the [os-optics AGENT_GUIDE](https://github.com/JunLin615/os-optics/blob/main/AGENT_GUIDE.md).

## Load the skill

`os-optics-kit skills install --dest SKILLS_DIR [--only a,b] [--dry-run]` installs one skill,
`SKILLS_DIR/optical-design/`: `SKILL.md` routes to references (`tools/NAME.md`, ...);
read one before its command. `skills show [NAME [PAGE]]` prints the entry, a reference or a subpage;
`skills list` the index.

## Route by task

| Task | Reference / command |
| --- | --- |
| Start from a worked design | `run-case`: `cases list --class lens`, `cases copy NAME --dest .`, `cases verify NAME` |
| Case images / system view (no browser) | `os-optics view RUN --no-browser --snapshot DIR --views iso`; lens: `--section ALL`; kit checkout: `cases images NAME` |
| Lens starting point | `workflows/lens-starting-point.md`: `os-optics-lens search`, `compare`/`inspect`, `project ID --out P.json` |
| Import .zmx, .seq or .len | `import-prescription FILE [--out P.json]` (FILE or a directory: `import-index.csv`, report) |
| CAD: STEP, IGES, STL; lens parts | `cad import FILE`; `cad export P.json --lens ID --out D` |
| DFM, DFA, DFT | `dfx check P.json` |
| Read a run's outcome | `summary RUN` |
| Live read-only viewer | `view PATH` (`--run DIR`, `--evaluate`); follows edits |
| Discover IDs, units, axes; edit by ID | `edit P.json --describe --ids ID`; `edit P.json --edits OPS.json --out NEW.json --run RUN` |
| Explore a parameter grid | `sweep SPEC.json --base P.json --out STUDY` |
| What an edit changed | `compare RUN_A RUN_B --project P.json --out CMP` |
| Design tree; team work | `node commit P.json --run RUN`; `node diff`; `workflows/design-team.md` |
| The user's design mode | `mode` (autonomous: team when needed; user-directed: follow the user); `mode set MODE` |
| Plots and a report | `plot sweep STUDY --y target:ID`; `report STUDY --project CURRENT.json` |
| Presentation 3D figures (Chrome) | `render RUN --out FIGURES --camera 55,22 --background transparent` |
| Presentation material | `present init RUN STUDY --out DIR` (`RUN_A RUN_B --labels A,B`, `--animate`); `present build DIR/presentation.json [--set theme.language=zh-CN]`; `present list`/`bundle`/`settings` |
| Sensitivity, tolerance, optimization | `sensitivity`, `tolerance` or `optimize` `SPEC.json --out DIR` |
| Zoom positions, fixed image plane | `zoom SPEC.json --out DIR [--study]` |
| Parallel, resumable runs | `sweep SPEC.json --out S --workers 4`; `study run S --resume`; `study candidates P1.json P2.json --out C` |
| Catalog parts | `candidates --category ... --wavelength-nm ...` |
| Detector CSV data | `measurements DATA.csv --x ... --signal ... --out DIR` |
| Slanted-edge SFR vs design MTF | `sfr IMG --roi X,Y,W,H --out DIR`; `--design imaging.json --pixel-pitch-um P` |
| Image simulation | `image simulate --help` |
| SLM: LCOS or DMD | `modulator place`/`analyze`; LCOS cell physics (os-optics-lc): `skills show modulator lcos-dmd.md` |
| Optical MTF per line | `mtf RUN --monitor P --out DIR` |
| Field points, CRA, MTF | `field-points P.json --plane ID --angles-deg 0,5 --out DIR` |

Prefix commands with `os-optics-kit`, `--help` for options.
`render`/`present` need `os-optics-kit[render]` and Chrome.
[Workflow recipes](docs/workflow-recipes.md) list specs, outputs and errors.

## What the outputs state

A run states separate facts: `outcome.execution` (`COMPLETED`, or `PARTIAL` with the budgets it reached), each
quantity's state (a `BOUNDED` quantity is an interval), each target's assessment (`MET`, `UNMET`, `INDETERMINATE`,
`NOT_APPLICABLE`) and `integrity` (files match their hashes). A Project without targets assesses no requirement.

A sample's class (`PASS`, `FAIL`, `OUT_OF_MODEL`, `UNKNOWN`, `NOT_APPLICABLE`, `ERROR`) follows
its selected targets' assessments; a `PARTIAL` run did not complete and is never `PASS` or
`NOT_APPLICABLE` (`UNKNOWN` when its targets are met or none is selected). A study table holds every
requested sample; target values have a `value_kind`. `objective_valid` and
`feasible` are separate; `NO_FEASIBLE`: no sample meets the constraints. `pass_fraction` divides by all
samples, `pass_fraction_among_evaluable` by PASS + FAIL; tolerance fractions count simulated samples.

`compare` and `os-optics results freshness RUN --project P` report `CURRENT`, `HISTORICAL` or
`UNDETERMINED` with reasons (`PHYSICS_CHANGED`, ...); a historical result describes the earlier design.

Exit codes: 0 completed or PASS; 1 FAIL, `NO_FEASIBLE`, `NO_MATCH` or a case mismatch; 2 UNKNOWN or
`INCOMPLETE`; 3 OUT_OF_MODEL, or any `PARTIAL` run; 4 refused input (JSON error on stderr); 130
cancelled (`study run DIR --resume` continues). Stdout is compact JSON; details stay in files.

## Inputs and recovery

Establish wavelength (nm), power (W), Gaussian 1/e² intensity radius and positions (mm), object IDs,
poses and the user's target bounds. Coordinates are right-handed; quaternions are
`[w, x, y, z]`. Read `local_axes` before moving along a local axis.

Inputs are never modified; an existing output is refused (`OUTPUT_EXISTS`) unless `--overwrite`. Invalid edits fail
atomically; identical `edit` returns `already_applied`; `--expect-base-hash` guards the base. `max_evaluations` caps
runs; Project budget caps each run. Size `--workers N` from a pilot (`skills show study recipe.md`) with
`--time-limit-s`/`--max-memory-mib`; workers x threads <= CPUs.

## Contribute a case

`skills show contrib-case`, then `contrib case P.json --name NAME --class lens --domain imaging --tags mtf
--dry-run` runs the engine, renders the views browser-free, writes the case, `cases.json` and README tables.
By hand: `cases images NAME` records the views both READMEs show; `cases index --write`,
`python scripts/case_tables.py --write`, `cases index --check`. Values: `cases vocabulary`.
`--open-pr` opens the PR from the user's account, else a bundle holds the patch.
A helper script: `contrib-tool`. See [contributing with an agent](docs/contributing-with-an-agent.md).
