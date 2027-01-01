# Agent guide

Install `python -m pip install "os-optics[protected]" os-optics-kit` (Python 3.11+).
See the [os-optics AGENT_GUIDE](https://github.com/JunLin615/os-optics/blob/main/AGENT_GUIDE.md).

## Load the skill

`os-optics-kit skills install --dest SKILLS_DIR [--only a,b] [--dry-run]` adds
`SKILLS_DIR/optical-design/`. Read each command's reference via `SKILL.md`,
`skills list` or `skills show [NAME [PAGE]]`.

Run `os-optics-kit mode` and `os-optics-kit materials`. Pass guidance to helpers.
With Lens off, skip suggestions, search and use of Lens data unless requested.

## Route by task

| Task | Reference / command |
| --- | --- |
| Worked design | `run-case`, `cases list --class lens`, `cases copy NAME --dest .`, `cases verify NAME` |
| Case images / system view (no browser) | `os-optics view RUN --no-browser --snapshot DIR --views iso`; lens: `--section ALL`; kit checkout: `cases images NAME` |
| Brief or no match | `workflows/design-from-scratch.md` |
| Optional Lens (on or requested) | `workflows/lens-starting-point.md`: `os-optics-lens search`, `compare`/`inspect`, `project ID --out P.json` |
| Import .zmx, .seq or .len | `import-prescription FILE [--out P.json]` (FILE or a directory: `import-index.csv`, report) |
| CAD: STEP, IGES, STL; lens parts | `cad import FILE`; `cad export P.json --lens ID --out D` |
| Ray segments, branches, coverage | `tools/optical-paths.md` |
| Obstruction, fit | `tools/mechanical.md`, [OS Mech views](docs/en/mechanical.md) |
| DFM, DFA, DFT | `dfx check P.json` |
| Outcome | `summary RUN` |
| Live read-only view | `view PATH` (`--run DIR`, `--evaluate`) |
| IDs, units, axes, edits | `edit P.json --describe --ids ID`, `edit P.json --edits OPS.json --out NEW.json --run RUN` |
| Grid | `sweep SPEC.json --base P.json --out STUDY` |
| Changes | `compare RUN_A RUN_B --project P.json --out CMP` |
| Design tree; team work | `node status`; `node commit P.json --run RUN`; `workflows/design-team.md` |
| Plots and a report | `plot sweep STUDY --y target:ID`; `report STUDY --project CURRENT.json` |
| Presentation 3D figures (Chrome) | `render RUN --out FIGURES --camera 55,22 --background transparent` |
| Local OS Render stills and picks | `tools/render3d.md` for [section, product and matched views](docs/en/render3d.md) with explicit export consent |
| Presentation material | `present init RUN STUDY --out DIR` (`RUN_A RUN_B --labels A,B`, `--animate`); `present build DIR/presentation.json [--set theme.language=zh-CN]`; `present list`/`bundle`/`settings` |
| Sensitivity, tolerance, optimization | `sensitivity`, `tolerance` or `optimize` `SPEC.json --out DIR` |
| Zoom positions, fixed image plane | `zoom SPEC.json --out DIR [--study]` |
| Parallel, resumable runs | `sweep SPEC.json --out S --workers 4`; `study run S --resume`; `study candidates P1.json P2.json --out C` |
| Catalog parts | `candidates --category ... --wavelength-nm ...` |
| Detector CSV data | `measurements DATA.csv --x ... --signal ... --out DIR` |
| Slanted-edge SFR vs design MTF | `sfr IMG --roi X,Y,W,H --out DIR`; `--design imaging.json --pixel-pitch-um P` |
| [Finite sources, arrays, views](docs/en/observations.md) | `observe catalog`, `observe example channels --out Q.json`, `observe run Q.json` |
| Image simulation | `image simulate --help` |
| SLM: LCOS or DMD | `modulator place`/`analyze`; LCOS cell physics (os-optics-lc): `skills show modulator lcos-dmd.md` |
| MTF; ray fans; distortion | `mtf RUN --monitor P --out DIR`; `fans`, `field` |
| Field points, CRA, MTF | `field-points P.json --plane ID --angles-deg 0,5 --out DIR` |

Prefix commands with `os-optics-kit`, `--help` for options.
`render`/`present` need `os-optics-kit[render]` and Chrome.
[Workflow recipes](docs/workflow-recipes.md) list specs, outputs and errors.

## What the outputs state

`outcome.execution` records `COMPLETED` or `PARTIAL` and budget hits. `BOUNDED` means an interval.
Targets can be `MET`, `UNMET`, `INDETERMINATE` or `NOT_APPLICABLE`. No targets means none assessed.
`integrity` checks file hashes.

Studies list all requested samples and target `value_kind`. Selected targets determine
`PASS`, `FAIL`, `OUT_OF_MODEL`, `UNKNOWN`, `NOT_APPLICABLE` or `ERROR`. `PARTIAL` precludes `PASS` and
`NOT_APPLICABLE` (met or no selected targets give `UNKNOWN`). Check both `objective_valid` and
`feasible`. `NO_FEASIBLE` means none meets constraints. `pass_fraction` uses all samples,
`pass_fraction_among_evaluable` uses PASS + FAIL. Tolerance counts simulations.

`compare` and `os-optics results freshness RUN --project P` explain `CURRENT`, `HISTORICAL`
(earlier design) or `UNDETERMINED`.

Exit 0 means completion or PASS, 1 FAIL, `NO_FEASIBLE`, `NO_MATCH` or case mismatch, 2 UNKNOWN or
`INCOMPLETE`, 3 OUT_OF_MODEL or any `PARTIAL` run, 4 refused input (JSON on stderr) or no evaluated
candidate (`NO_RESULT`), 130 cancellation (`study run DIR --resume`). Stdout gives compact JSON.
Files hold details.

## Inputs and recovery

Establish wavelength (nm), power (W), Gaussian 1/e² intensity radius and positions (mm), poses, object IDs
and target bounds. Coordinates are right-handed; quaternions are
`[w, x, y, z]`. Read `local_axes` before moving along a local axis.

Inputs are never modified; an existing output is refused (`OUTPUT_EXISTS`) unless `--overwrite`. Invalid edits fail
atomically; identical `edit` returns `already_applied`; `--expect-base-hash` guards the base. `max_evaluations` caps
runs; Project budget caps each run. Size `--workers N` from a pilot (`skills show study recipe.md`) with
`--time-limit-s`/`--max-memory-mib`; workers x threads <= CPUs.

## Contribute a case

Use `skills show contrib-case` or `skills show contrib-tool`. Preview with `--dry-run`.
`--open-pr` publishes from the user's account. See [contributing with an agent](docs/contributing-with-an-agent.md).
