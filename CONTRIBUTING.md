# Contributing to os-optics-kit

os-optics-kit collects tools, engine-reproducible cases and an agent skill for
[OS Optics](https://github.com/JunLin615/os-optics). Contributions are welcome as pull requests to this
repository. You open them from your own fork with your own GitHub account, by hand or through your agent.

Engine problems (the `os-optics` commands, simulation results, the optical catalog) go to the
[os-optics issue tracker](https://github.com/JunLin615/os-optics/issues).

## Design for independent use and composition

Expose the full range of supported operations and make meaningful parameters selectable.
Let callers use each operation independently and combine compatible operations freely.
Keep application choices in optional, versioned presets. A study or competition can require
a particular workflow for its own results. General tools must remain usable without that preset.

Keep measurement, sampling, convergence checks, tolerance draws, focus search and acceptance
decisions independently usable. Require inputs only for the selected operations. For example,
a user can request a single pupil density without configuring a refinement study. A comparison
needs enough samples for its method. A nested grid algorithm may require specific spacing.
Apply each restriction only where its physical or mathematical justification holds.

Keep measured values, numerical evidence and acceptance decisions distinct. Record units,
settings and checks actually performed. Report unchecked convergence honestly and preserve
unknowns. A qualified sampling plan can support acceptance under a chosen policy without
claiming a convergence check on each new measurement.

A change to a shared tool passes review when all of these hold:

- Each operation runs with only its own inputs. A test uses one without the preset's other settings.
- A test runs a valid combination that differs from the preset, next to the preset itself.
- Every restriction that remains names its physical, mathematical or model reason. Study rules live in the preset.
- Python and the CLI give the same result where both exist.
- Defaults and saved records keep their results.
- No output reports a check, such as convergence, that the call did not make.

## Issues and pull requests

Write issues and pull requests in Chinese or English. An issue states:

- **Remaining work**: what is still to be done, in a few sentences. An optional **Background** section can
  explain why.
- **Where the work lives**: the tool, case, skill reference or presentation path the change touches, for example
  `tools/os_optics_kit/<module>.py`, `cases/<name>/` or `skills/optical-design/tools/<name>.md`.
- **Acceptance**, as the last section: checks anyone can run to see the work is done, such as a given input and
  its expected output, a command and its result, or a test that fails before the change and passes after it.

## What you can contribute

| Contribution | Lives in | Starts from |
| --- | --- | --- |
| Case: a design that runs on the verified engine and catalog, with its expected outcomes | `cases/<name>/` | `os-optics-kit contrib case` or [the case format](docs/case-format.md) |
| Tool: a shared helper, exposed as an `os-optics-kit` command | `tools/os_optics_kit/` | `os-optics-kit contrib tool` |
| Skill reference: the page an agent reads to use a tool or follow a workflow | `skills/optical-design/<area>/<name>.md` | `templates/reference.md` (`os-optics-kit contrib tool` for a tool) |
| Domain guide: how to approach a field of optical design with the kit's commands | `skills/optical-design/guides/<name>.md` | `templates/reference.md` and [Add a reference or a domain guide](#add-a-reference-or-a-domain-guide) |
| Documentation, fixes, CI | anywhere | an issue or a pull request |

A helper that only one case uses stays in that case's directory; tools never depend on cases.

## With an agent

The contribution commands do the preparation for you or your agent:

```bash
os-optics-kit contrib case my_design.json --name my-case --dry-run   # check and preview locally
os-optics-kit contrib case my_design.json --name my-case --open-pr  # fork, push and open the pull request
os-optics-kit contrib tool my_helper.py --name my-tool --dry-run
```

`contrib case` normalizes the Project, pins the engine and catalog versions, runs it once with `project run`
(which validates it), renders the system views with the engine (`os-optics view RUN --no-browser --snapshot DIR`;
no browser and no `render` extra), writes `CASE.md`, `README.md`, `README.zh-CN.md`, `images.json` and
`expected.json`, and produces a patch with a pull-request description. `--open-pr` uses your own `gh` login;
without it you get a bundle directory with the patch, which you can apply and push yourself. Step-by-step instructions, including what to tell your
agent, are in [Contributing with an agent](docs/contributing-with-an-agent.md).

## By hand

1. Fork the repository and create a branch.
2. Set up an environment. Without the engine it is the environment of the CI unit tests, and the tests that need
   the engine skip themselves:

   ```bash
   python -m venv .venv
   . .venv/bin/activate            # Windows: .venv\Scripts\activate
   python -m pip install --upgrade pip
   python -m pip install --no-deps -e .
   python -m pip install --group dev
   ```

   Add the published engine when a check you select runs it ([Choose the checks](#choose-the-checks)): `cases images`,
   `cases verify`, an engine example or the tests that skip without it.
   `python -m pip install "os-optics[protected]>=0.18,<0.19" matplotlib` installs it.

   To work with an Engine that is not released, name its source to `scripts/dev_env.py`
   ([Develop against an Engine source](docs/engine-alignment.md#develop-against-an-engine-source)).

3. Make the change. For a case, render and record its images with the engine (no browser needed):
   `os-optics-kit cases images my-case` writes the system views and `images.json` (a new case gets `iso`, plus
   `--section ALL --frame=scene` for a lens case; a recorded case gets its recorded views again, each with its
   recorded options); `os-optics-kit cases images my-case --figure images/X.png --script SCRIPT.py` records a
   figure drawn by a case script. Show exactly the recorded images in both READMEs, and keep the language line under
   each title (`English · [简体中文](README.zh-CN.md)` and `[English](README.md) · 简体中文`). Then regenerate the
   case index and the README case tables (`os-optics-kit cases index --write` and
   `python scripts/case_tables.py --write`, then commit `cases.json`, `README.md` and `README.zh-CN.md`) and run the
   checks your change selects ([Choose the checks](#choose-the-checks)): the tests of what you changed
   (`python -m pytest` with their files; without files for a broad change) and, from these, the ones that apply:

   ```bash
   python scripts/check_repo.py
   ruff check .
   mypy
   os-optics-kit skills index --check     # after changing skills/: --write, commit skills.json and skill_history.json
   os-optics-kit cases index --check      # after changing cases:  --write, then commit cases.json
   python scripts/case_tables.py --check  # after changing cases:  --write, then commit README.md and README.zh-CN.md
   os-optics-kit cases verify my-case     # for every case you added or changed
   ```

4. Commit, push to your fork and open a pull request.

For changes to `render` or `present` (presentation-grade figures; case images never use them), also install
`python -m pip install -e ".[render]"` and Chrome/Chromium, then run `python -m pytest tests/test_render_browser.py`.
The presentation tests (`tests/test_present*.py`) also draw Chinese figures and encode MP4: install `".[plot,render,media]"` and a CJK font (on Linux
`fonts-noto-cjk`; Windows and macOS include one). With `OS_OPTICS_KIT_REQUIRE_PRESENTATION=1` a missing
font, browser or encoder fails these tests instead of skipping them; `OS_OPTICS_KIT_REQUIRE_CJK_FONT=1` (set by the
CI Engine jobs) does so for the font alone. These catalog-free tests check actual PNG
pixels, camera matrices, labels and capture errors. They skip when optional dependencies are missing;
the CI job "Browser, viewer and presentation" runs them with those dependencies installed.

For changes to the Viewer's pages: a theme covers everything the page draws, its 3D and canvas content included, so
test the rendered pixels (a screenshot the test reads, as `tests/test_viewer_browser.py` does) in both Light and Dark;
art direction asked for one presentation use, such as the Live page's broadcast look, stays scoped to the theme it was
asked for.

## Choose the checks

Run the checks that read what you changed and the checks of the code that uses it (`rg -l FILE tests tools scripts`
finds that code). The whole test suite, every case or another repository's `main` is needed only when the change
reaches that far. What the checks may cost, where the broad ones run and what a new one has to state is in
[CI policy and budget](docs/ci-policy.md).

| You changed | Checks |
| --- | --- |
| Ordinary prose (`README.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, Markdown pages under `docs/`, comments) with no command, install line or example changed | None. Review the diff as text; no separate approval or sign-off. Give a `README.md` or `docs/en/` change the same meaning in its Simplified Chinese page. |
| A command, install line or code example in a document | Run it as written. `tests/test_documented_commands.py` parses every fenced `os-optics-kit` command without running it and compiles every fenced Python block; `tests/test_docs_examples.py` runs the Python block of `docs/en/studies.md` with the engine and requires the same block in `docs/zh-CN/studies.md`; `scripts/check_repo.py` checks pinned install lines. |
| A skill page under `skills/` (shipped in the wheel and indexed) | `os-optics-kit skills index --write`, then `--check`; run its example when you change it. |
| One case, `cases/NAME/` | `os-optics-kit cases verify NAME`, `cases index --check`, `python scripts/case_tables.py --check` and `python scripts/check_repo.py`. |
| Kit tool source under `tools/os_optics_kit/` | `ruff check .`, `mypy` and the tests of the module and of the commands that use it; the browser tests above for `render` or `present`. The tests of a module are the test files that import it, run a command that imports it or load a script that does (`python scripts/ci_plan.py paths FILE` lists them); a module that `cases verify` uses (listed under [In CI](docs/engine-alignment.md#in-ci)) also verifies every case. |
| The Engine baseline: `engine.verified_version` or `catalog` in `baseline.json` | The published Engine and catalog it names: `python scripts/check_alignment.py --out run-alignment` installs that Engine from PyPI, syncs that catalog and runs the alignment checks and every case (CI selects the same release for every Engine job); the records of cases whose outcome changes are updated ([Versions](#versions)); `python scripts/check_repo.py` (the baseline agrees with the package). A change of the supported range also installs the Kit wheel and source archive against it (`scripts/check_prescription_dist.py`, CI job "Kit distributions with the selected Engine"). |
| A cross-repository interface: Kit code that uses Engine functionality only on Engine `main`, or the lens starting-point workflow and the `os-optics-lens` commands it calls | The Engine jobs, which test Engine `main` for an ordinary pull request; for the lens workflow also "Development mains" (Kit, Engine and Lens `main` built from source). Other changes need no other repository's `main` and no Engine built from source. |
| CI, packaging or a repository script | The job or script it changes; `pyproject.toml` and the packaged data also the package build. |

Use the results that exist. A check that passed on the same tree and Engine, such as the pull request's CI run, is
not repeated by hand. A pull request is judged by the checks it selects: a failure the change cannot cause, such as a
browser start-up timeout in the browser job of a change to a case, is rerun or filed as an issue, not fixed in that pull
request. Checks guard what a program reads or a user copies; do not add approval records, checklists, recurring
evidence jobs or tests of the wording, order or history of guidance.

A job that takes more than 15 minutes, setup included, is a reason to look at it: remove obsolete or repeated work,
narrow it, or split it by measured cost. Heavy work stays in one job only when an indivisible operation takes longer
than 15 minutes. The limit is a diagnostic, not a timeout or a gate.

### What CI runs today

CI runs on a pull request when it is opened, updated or reopened (its current head, as GitHub's merge commit with
`main`) and on the push that merges it into `main`. The `main` ruleset admits changes only through pull requests, so
every push to `main` is a merge, squash or rebase of a pull request that passed the required checks; that run
selects by its own diff. Nothing runs on a schedule, by manual dispatch or for a merge queue; `release.yml` runs
only for a published GitHub release.

The first job of `ci.yml`, "Plan checks" (`scripts/ci_plan.py`), lists the files the change touches (`git diff
--name-only` from the base of the pull request or the push) and applies the table above to them: it
selects the jobs, the Engine test files and the cases the change reaches, and writes each selected job with the file
that selected it to its summary. `python scripts/ci_plan.py paths FILE...` shows the same selection for files you
name (`--base REV`, default `HEAD`, for Markdown, `baseline.json` and the Live profiles). In detail:

- A change to ordinary prose selects no job. In any Markdown page only changed code counts: a changed fenced line
  selects the unit job (`tests/test_documented_commands.py`), a changed install line the repository checks, a changed
  `os-optics-kit modulator analyze` line or `studies.md` example the Engine test that runs it; prose around code,
  case pages and skill pages run no Engine job (skill pages and case pages still run the repository checks).
- Live uses two profiles under `tools/os_optics_kit/viewer/assets/`. Edit `live-appearance.json` for optical scenes
  and `live-instruments.json` for charts, history and flow indicators. When only valid numeric gains change in
  either or both files, CI checks the profiles and both distributions and tests optical paths and instruments
  in Chrome in both themes with the selected Engine. A missing base, a structural change, an invalid value or
  any other changed file keeps the usual selection. For the focused browser checks, set
  `OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1` and run
  `python -m pytest tests/test_live_path_reveal_browser.py tests/test_live_instruments_browser.py`.
- A Kit module selects the test files that reach it within two imports (imports, the commands they run, the scripts
  they load), the jobs whose commands or checks import it and, for a module `cases verify` uses, every case. The push
  that merges the change runs the test files that reach it at any distance. A deleted or moved-away module selects
  the test files that still name it and those of the modules that still import it. A test file that passes completely
  without the Engine runs only in the unit job; one that takes an Engine skip mark or fixture from another test module
  counts as needing the Engine.
- The code of the Viewer's pages (`viewer/`, `live/`) selects every viewer test, Figure Studio's page the figure tests,
  the code that draws figures and presentations the presentation tests and the presentation demo. Any other module the
  pages use selects a smoke of them (`BROWSER_SMOKE` in the planner). The viewer tests visit a part of the combinations
  of frame size, theme and language; `OS_OPTICS_KIT_VIEWER_SWEEP=full` visits them all.
- A helper or script selects the test files that name it, directly or through a helper under `tests/` they import.
  A schema or fixture file under `docs/design-tree/` (any extension or none) selects the test files that name that
  directory in the same way; its Markdown is prose. Any other file under `docs/` that is not Markdown (a contract, an
  example, a fixture) runs the repository checks and selects the test files that name it or its folder (as a path or
  as joined segments) and those that name a script that reads it.
- The design tree, the modules it imports and the modules a design-tree test file (`tests/test_tree_*.py`) imports
  select those test files also on Windows, whether or not they need the Engine; so does a change to one of the files.
- `baseline.json` selects by field: `engine.verified_version` the published Engine for every Engine job, every test
  and every case; `catalog` the published Engine with the tools and case jobs, a smoke of the pages and every case; the
  other known fields the unit, repository and package jobs. A new field or a new newest Python selects every job.
- `pyproject.toml` selects by table: the development tools, `tool.ruff` and `tool.mypy` the jobs that read them, any
  other table every job.
- `ci.yml`, the planner, a file no rule knows, a push whose base commit is unknown and a change that cannot be listed
  select every job, every Engine test and every case. `_version.py`, which a release preparation changes, selects every
  state of the browser tests and the demo.
- A push to `main` selects by its diff in the same way, but does not repeat what the pull request showed on the same
  tree: it runs the unit, repository, package, Engine test, case and page smoke jobs.

The last job, "CI result", reads the plan and the result of every job: it fails when a selected job failed, was
cancelled or did not run, and when the plan itself did not succeed. A merge needs "CI result" and both CodeQL
analyses to pass on a branch that is up to date with `main`. A job the plan did not select is skipped and does not
block the merge. Prose is checked by review only: link, language-pair and changelog checks run with the next change
that selects them ([In CI](docs/engine-alignment.md#in-ci)).

| Job | Selected by |
| --- | --- |
| Lint (`ruff`) and types (`mypy`) | Python files; `mypy` for the Kit package |
| Unit tests without the engine, on each Python version in `baseline.json` | all changes except ordinary prose and tuning Live profile values alone, including `AGENT_GUIDE.md` and changed fenced code |
| "Repository, skills and cases": `scripts/check_repo.py` (Markdown links resolve, no file over 1 MiB and no image over 400 KiB, no run outputs, no machine-specific paths or secrets, JSON parses, `baseline.json` agrees with the package, English and Simplified Chinese pages come in pairs), `skills.json` and `cases.json` match the skill and the cases (`skills index --check` also validates every page, its links and its budget), and the README case tables match `cases.json` | every file except ordinary prose; also a document whose install line changed |
| "Build and install the package": wheel and source build, `twine check`, contents check, clean `--no-deps` install and command smoke test | the Kit package, cases, skills, templates and packaging files |
| "Engine candidate gate" and "Engine under test": select Engine `main` (built once into one wheel shared by every Engine job) or, for a change to the Engine baseline, the published release | any Engine job below |
| "Engine tests (group N)": the test suite with the Engine installed, in groups with one worker per core; a change that reaches only some test files runs those | a Kit module (the test files that reach it), a test file, or the files that mention a changed case, template, script or design-tree data file; only files with tests that need the Engine |
| "Engine tests on Windows (design tree)": the selected `tests/test_tree_*.py` files, including the 8-process x 300-commit stress, with the selected Engine installed by the same runner on `windows-latest` | the same rules as the Engine tests, for the design-tree test files, with or without tests that need the Engine |
| "Engine tools and pinned catalog": the tool workflows and catalog-dependent checks of the alignment runner | the Kit package, the runner, a case the runner reads |
| "Verify cases": `cases verify` of the changed cases, or of every case after a change they all depend on | a case, or a file `cases verify` depends on |
| "Browser, viewer and presentation (N of M)": render, viewer and presentation tests with Chrome, the MP4 encoder and the CJK font, in jobs of similar measured duration, and the presentation demo | the optical path and instrument checks for Live profile tuning; every viewer, figure or presentation test for a change to that code; the changed browser tests; a smoke for the other Kit modules the `edit`, `sweep`, `present`, `view` and `figure` commands import. The demo only for presentation code, its own script, CI step or font, the `beam-expander` case and the `edit`, `sweep` and `present` modules it runs, and a release preparation |
| "Kit distributions with the selected Engine": the built wheel and source archive installed in empty environments trace a `.zmx`, `.len` and `.seq` | the Kit modules `import-prescription` and `summary` import, `scripts/check_prescription_dist.py` |
| "Development mains": the Kit tree under test, os-optics `main` and os-optics-lens `main` built from source as wheels into one new environment run the complete lens starting-point example and its tests with no catalog service | the lens starting-point workflow, its smoke script and tests, and the Kit modules its commands import |
| CodeQL "Analyze (python)" and "Analyze (actions)" | on a pull request or push to `main` the analysis of a language runs when a file of that language (Python; workflows and actions) or `codeql.yml` changed, and otherwise reports success without analyzing |

Other operating systems (CI runs only the design-tree tests on Windows), a newer os-optics release as a candidate,
the optional checks and the released viewer are checked locally when a change needs them:
`python scripts/check_alignment.py` (`--engine VERSION|latest`, `--optional NAME|all`) and
`python scripts/released_viewer_check.py`.

Every Engine job installs the Engine the gate and "Engine under test" selected and checks its version and SHA-256
before running anything. See [Engine alignment](docs/engine-alignment.md#in-ci) for each job.

## Acceptance criteria

A case is accepted when:

- it follows [the case format](docs/case-format.md): `project.json`, `CASE.md` (at most 700 tokens), `README.md`,
  `README.zh-CN.md`, `expected.json` and `images.json`;
- `CASE.md` classifies it: one `class` (`lens`, `free-space` or `integrated-path`), one to three `domain` values,
  `provenance` and `publication` (with `source` for third-party material), and one to eight `tags` from
  `os-optics-kit cases vocabulary`;
- its images, at most five PNG files of at most 400 KiB each, are recorded in `images.json`: one to three system
  views rendered by the engine from the case's own run (`os-optics-kit cases images NAME`), with a lens section
  for a `lens` case, and at most three figures drawn by the case's own scripts; result tables are Markdown tables,
  never screenshots; `README.md` and `README.zh-CN.md` link each other and each show exactly the recorded images, a
  system view first;
- `os-optics-kit cases verify NAME` reproduces `expected.json` on the engine version and catalog release it
  declares, which are the ones in `baseline.json`;
- it shows something the collection does not show yet, and its README explains it in a few paragraphs;
- it contains only material you can publish under the MIT license: no private, supplier or customer data, no
  run directories or 3D scene files.

A tool is accepted when:

- more than one case or workflow can use it;
- it is a module of `tools/os_optics_kit/` with `main(argv) -> int`, registered in the command table, printing
  compact JSON and using the kit's exit codes;
- `os-optics-kit <command> --help` works without the engine installed (the engine is imported inside functions);
- it comes with a reference page of the same name, `skills/optical-design/tools/<name>.md` (at most 900 tokens),
  linked from `skills/optical-design/contributed.md` (the contributed-commands page that `commands.md` links under
  "Contributed commands"; `contributed-2.md`, ... continue it when it is full), and with tests under `tests/`.


## Add a reference or a domain guide

The kit is one agent skill, `optical-design`: `skills/optical-design/SKILL.md` is its entry and the only file named
`SKILL.md` in the repository, the wheel and an installation. Never add a second `SKILL.md`; every page is a
reference under the entry, in the folder of its kind:

| Kind | Page | Command |
| --- | --- | --- |
| `tool` | `skills/optical-design/tools/<name>.md` | `os-optics-kit <name>` |
| `workflow` | `skills/optical-design/workflows/<name>.md` | `none` or a kit command |
| `contribution` | `skills/optical-design/contrib/<name>.md` | `os-optics-kit contrib ...` |
| `guide` | `skills/optical-design/guides/<name>.md` | `none` or a kit command |

A reference follows `templates/reference.md`: flat front matter (`name` equal to the file stem, kebab-case, at most
40 characters and unique across the folders; `description` at most 300 characters; `version`; `command`;
`requires`; `kind`), then the sections When to use, When not to use, Inputs, Outputs, Minimal example, Limits and
Version, in this order; no host-specific API; at most 900 tokens (`ceil(characters / 4)`). Longer material goes
to free-form pages in `<area>/<name>/<page>.md`, each also at most 900 tokens. `os-optics-kit contrib tool` writes
`tools/<name>.md` and its line in `contributed.md` for a new tool.

A new domain guide (infrared design, for example) follows the same pattern:

1. Write `skills/optical-design/guides/<name>.md` from `templates/reference.md` with `kind: guide` and
   `command: none` (or the kit command the guide centres on), and optional subpages `guides/<name>/<page>.md`.
2. Link it from a "Domain guides" section of `skills/optical-design/commands.md` (add the section before
   "Contributed commands" when it is missing) with one line in the page's form (page — command — use), and
   link its subpages from the guide. The entry `SKILL.md` has little of its 900-token budget left: a route row
   there is only for a guide that warrants one, and only while the entry stays within budget. Links are backticked
   paths relative to the entry folder (`` `guides/<name>.md` ``, `` `tools/sweep.md` ``); every page must be
   reachable from `SKILL.md`.
3. Run `os-optics-kit skills index --write`, then `os-optics-kit skills index --check`, and commit `skills.json`
   and `tools/os_optics_kit/skill_history.json` with the pages.

A branch that still adds `skills/<name>/SKILL.md` as a separate skill moves its pages to
`skills/optical-design/guides/<name>.md` (and `guides/<name>/`) and its front matter to `kind: guide`;
`skills index --check` refuses a second `SKILL.md`.

## Versions

`baseline.json` records the os-optics range the kit supports, the os-optics version it was verified with, and
the catalog release (with its SHA-256) the cases run on. Every case declares the engine and catalog it was
verified with. When a new catalog release or engine version changes a case's outcome, the case is re-verified and
its `expected.json`, `CASE.md` and images (`os-optics-kit cases images NAME`) are updated in the same pull request
that moves `baseline.json`.
[Engine alignment](docs/engine-alignment.md) describes the checks behind this.

## Documentation follows the source

- `README.md`, `README.zh-CN.md`, `AGENT_GUIDE.md`, the guides under `docs/` and the skill pages describe the source
  on `main`. A feature pull request writes their final text once, in that pull request, in both languages where a
  language pair exists.
- Do not write release status ("unpublished", "last published", "release candidate", "not yet on PyPI"), copy the
  kit's own exact version into install commands, or add placeholder links whose only purpose is a later release
  update. A feature that uses another repository's interface that is on its `main` but not yet published links that
  repository's source and gives the source install it needs.
- Real version constraints live in `pyproject.toml` (kept equal to `_engine.py` and `baseline.json`) and the
  release configuration. Case records, consumer verification and fixture guards live in the cases, their checks
  and CI. A range or version written in the prose of these documents (everything but a skill page's front
  matter) is not compared with `baseline.json`; to name the supported engine range, point at the package metadata
  rather than copying it.
- Version histories are release notes, not release status: the `## Unreleased` section of `CHANGELOG.md` and an
  unreleased entry in a skill page's `## Version` section are stamped with the released version in the
  release-preparation pull request.
- Releases follow [Merge features and publish a release](docs/engine-alignment.md#merge-features-and-publish-a-release):
  the release runs the release workflow and confirms that it succeeded. The GitHub Release carries the release
  notes; a release needs no wording-only follow-up pull request.
- A stale version number in documentation is deleted rather than updated. A link that points at the wrong feature,
  or an example that does not run, is a defect worth an issue.

## Conduct and license

Participation follows the [Code of Conduct](CODE_OF_CONDUCT.md). Contributions are released under the
[MIT License](LICENSE). Security issues: see [SECURITY.md](SECURITY.md).
