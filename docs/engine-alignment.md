# Engine alignment

How os-optics-kit stays aligned with the os-optics engine and the optical catalog, and the checks that show it.

## Versions

| Item | Where | Rule |
| --- | --- | --- |
| Kit version | `tools/os_optics_kit/_version.py`, `baseline.json` `kit_version` | Independent semantic version of os-optics-kit; a release tag `vX.Y.Z` must name it |
| Supported engine | `pyproject.toml` dependency, `baseline.json` `engine.requirement` | One engine minor series, e.g. `>=0.13,<0.14`; both files state the same range |
| Verified engine | `baseline.json` `engine.verified_version` | Last published Engine used for full case verification. While testing a new minor, `candidate_version` selects the Engine inside the supported range. |
| Catalog snapshot | `baseline.json` `catalog` | The public catalog release the cases run on, with its schema version and SHA-256 |
| Case baseline | each case's `CASE.md` (`engine`, `catalog`) and `expected.json` | The engine and catalog the case was verified with, and its verified execution outcome and target assessments |
| CI Python versions | `baseline.json` `python` | Oldest supported and newest; the CI matrices read this list |

`python scripts/check_repo.py` fails when `baseline.json`, `pyproject.toml` and `_version.py` disagree, when a
file under `cases/` (README install lines, requirement files) pins `os-optics==` / `os-optics-kit==` to anything
other than the baseline, when an engine range in an input a program reads (`pyproject.toml`, `skills.json`, the
front matter of a skill page, a requirement file, a case's JSON, TOML or text file, the package source under
`tools/`) differs from `engine.requirement`, or when `CHANGELOG.md` has no section for `kit_version` as its newest
release. It does not compare prose with `baseline.json`, a range written out in it included: the README,
`AGENT_GUIDE.md`, `CONTRIBUTING.md`, the guides and the bodies of the skill pages describe the source and are
written once in the feature pull request
([Documentation follows the source](../CONTRIBUTING.md#documentation-follows-the-source)).

A kit release supports one engine minor series. When a new engine minor is released, a reviewed pull request moves
the range, the verified version and, if the cases need it, the catalog snapshot; then the kit gets a new release.

### Development and release tracks

Development and release are separate tracks.

- **Development** aligns GitHub `main` with `main`. Kit, Engine and, for the workflows that use it, Lens
  (`os-optics-lens`) are built from their `origin/main` source in isolated environments. The CI job "Development
  mains" does exactly that for a change that reaches the lens starting-point workflow: the Kit tree under test, Engine
  `main` and Lens `main`, each built as a wheel into one new environment, run the lens starting-point workflow,
  independent of the engine gate, PyPI, tags and the catalog service ([In CI](#in-ci)). It checks the interface the
  lens workflow uses across the three repositories; other Kit changes need no Lens and no local build of another
  repository's `main` ([Choose the checks](../CONTRIBUTING.md#choose-the-checks)). The CI Engine jobs test a wheel
  built from Engine `main` for ordinary pull requests; a change to the verified Engine or catalog baseline uses the
  published Engine instead. When catalog data is needed, a development check uses a catalog fixture from the
  Engine checkout or the pinned snapshot of `baseline.json` (below). A development check never pins or downgrades a
  package to a published PyPI version to pass, and never takes the live online catalog as its acceptance baseline.
- **Release**: the PyPI packages, the official website and the online catalog form their own coordinated release
  and deployment track, run by the maintainers. `os-optics-lens` is on PyPI as its own release; the Kit does
  not depend on it. The runner's PyPI modes (the default from `baseline.json`, `--engine VERSION`, `--engine latest`)
  and the release-baseline path of CI check published packages for that track. See
  [Merge features and publish a release](#merge-features-and-publish-a-release).

### Develop against an Engine source

`scripts/dev_env.py` builds an environment with this Kit and the Engine source you name, whatever version that source
states. It needs no edit of `pyproject.toml`, `baseline.json` or a version, and it is not a release check.

```bash
python scripts/dev_env.py --engine ../os-optics --out run-dev                  # the commit of a checkout
python scripts/dev_env.py --engine main --lens main --out run-dev              # GitHub main, with Lens
python scripts/dev_env.py --engine ../os-optics --working-tree --out run-dev   # with uncommitted changes
python scripts/dev_env.py --sources sources.json --out run-dev                 # commits and wheels already selected
run-dev/venv/bin/os-optics-kit cases verify ideal-lens-focus --out run-dev-case
```

Each package is built from a copy of its source with a local version such as `0.18.0+git.0123abc`. When that Engine
lies outside the published range, the Kit wheel requires exactly that Engine version instead, and the Kit accepts that
Engine only; `pip check` passes either way. `run-dev/os-optics-kit.build.json` records the commits, the uncommitted
files, the wheels with their SHA-256 and both requirements. A source that is missing, has changed or has uncommitted
changes you did not ask for is refused; a published package never replaces it.

Run the command again after a change (`--venv DIR` updates an environment you keep), or run the code of the checkout in
that environment with `PYTHONPATH=tools`. For the checks and cases of the alignment runner, pass it the two wheels:

```bash
python scripts/check_alignment.py --development --engine-wheel run-dev/os_optics-VERSION-py3-none-any.whl \
  --kit-wheel run-dev/os_optics_kit-VERSION-py3-none-any.whl --only kit-cli --out run-dev-checks
```

`baseline.json` and the case records keep naming the published Engine and catalog they were verified with: they are
the record of a verification, not the choice of a development Engine.

### When a development build changes the input hash

A new Engine request schema can change the input hashes of unchanged Projects before the package version
changes. Build the Engine wheel from its merged commit and [verify the cases](#verify-against-a-local-engine-wheel).
Check `baseline_checks.outcome` and `baseline_checks.image_run` separately. Regenerate each affected case with
`os-optics-kit cases images NAME` in a checkout using that wheel. Omitting view options replays the original
cameras, sections and sizes. That command keeps existing figures. Redraw them separately with the scripts
named in `images.json` and [record any changed figures](case-format.md#updating-cases). Check the new image
records with `os-optics-kit cases index --check` and `os-optics-kit cases verify --all`. Keep the recorded
assessments when they still agree.

Record the Engine commit and build identity in the Kit pull request. Leave `engine.verified_version` at the
verified public release on this track. To reproduce an earlier release, use that Kit release's case files
and its paired Engine. The two pairs can have the same package versions and different image run identities.

## Deterministic catalog snapshot

Cases and catalog tests never use "whatever release is current". The runner prepares the snapshot in
`baseline.json` explicitly, in an isolated store (`OPENSCI_CATALOG_DIR` inside the output directory), with
automatic checks off (`OPENSCI_CATALOG_CHECK_INTERVAL=0`):

- CI: `os-optics catalog sync --release VERSION` from the public catalog service, then `catalog status` must
  report that release as active with the SHA-256 from `baseline.json`.
- Offline or local: `--catalog-file RELEASE.json` imports a release file after checking its SHA-256.

A different release can be checked with `--catalog-release VERSION --catalog-sha256 DIGEST` (or a file plus
`--catalog-sha256`) without changing `baseline.json`.

## Run the checks

Without `--engine` or `--engine-wheel`, the runner follows `scripts/engine_gate.py`. It selects
`engine.candidate_version` from `baseline.json` when set, otherwise `engine.verified_version`. It checks that
exact version against `engine.requirement` using `packaging` or the copy bundled with pip. A mismatch stops the
run before installation. If the candidate is unavailable on PyPI, pass its local wheel with `--engine-wheel`.
The report keeps `engine.verified_version` as `baseline_version` and records the selected version as `candidate_version`.

The runner creates a fresh environment in the output directory, installs the engine and the kit there, prepares
the catalog and runs the checks in `alignment-checks.json`.

```bash
python scripts/check_alignment.py --out run-alignment                     # candidate if set, else verified
python scripts/check_alignment.py --engine latest --out run-latest        # newest engine release
python scripts/check_alignment.py --engine 0.13.0 --out run-0130          # an exact release
python scripts/check_alignment.py --engine-wheel os_optics-X.Y.Z-py3-none-any.whl \
  --catalog-file public_optical_catalog.json --out run-local              # before a release is on PyPI
python scripts/check_alignment.py --kit-wheel dist/os_optics_kit-0.4.0-py3-none-any.whl --out run-kit-wheel
python scripts/check_alignment.py --optional all --out run-full           # include the optional checks
python scripts/check_alignment.py --only spec-be-report --out run-flow    # one check and what it needs
python scripts/check_alignment.py --skip cases-verify --out run-no-cases  # leave a check out
python scripts/check_alignment.py --setup-only --out run-setup            # environment and catalog, no check
```

Every output directory must be new. The engine comes from PyPI unless `--engine-wheel` is given; the kit comes
from this checkout (installed, not editable) unless `--kit-wheel` is given. The kit is installed with `--no-deps`,
so the engine under test stays installed even outside the supported range; `dependency-consistency` (`pip check`)
then reports the mismatch. The runner removes `PYTHONPATH`/`PYTHONHOME`, disables user site-packages and checks
that `os_optics` and `os_optics_kit` are the requested versions and load from the new environment.

`--setup-only` creates the environment and prepares the pinned catalog, then stops: a later command (such as
`cases verify` with the environment's Python) uses them. It cannot be combined with `--only`, `--skip` or
`--optional`.

A local engine wheel is recorded as `engine_source.mode = local-wheel`, `publication_verified = false`: it shows
the kit works with that build, not that the release on PyPI does.

### Default checks

- `achromatic-imaging-compute`, `achromatic-imaging-study`: the native three-colour imaging run of the
  achromatic-imaging case, then its sensitivity and tolerance studies; `focus-requirement-compute`,
  `focus-requirement-study`: the two lens placements of the focus-requirement case, then its placement sweeps.
- `kit-cli`, `summary-missing-run`: the installed command and its JSON error contract.
- `offline-tests`: the whole test suite before the catalog is prepared (catalog tests skip themselves).
- `beam-summary`, `saved-run-summary`: a catalog beam expander run and its saved-result summary.
- `catalog-tests`: the catalog-dependent test classes with `OS_OPTICS_KIT_REQUIRE_CATALOG=1`, so a missing
  catalog fails them instead of skipping.
- `cases-verify`: `os-optics-kit cases verify --all` (CI verifies the cases in its own job, "Verify cases", see
  [In CI](#in-ci)).
- The design workflows of the expansion-focus, polarization-control and mirror-alignment cases, one parameter
  sweep, one sensitivity and one tolerance study, and the catalog tool chain (candidates, edit, sweep, move,
  compare, plot, report) of the beam-expander studies.
- `tolerance-polarization-workers`: the tolerance study in two worker processes; `study-resume`: `study run
  --resume` of the completed tolerance study. Both checks assert that the command completes; equality with the
  serial study, sample reuse, design workflows and the benchmark with two workers are asserted by
  `tests/test_study.py`, `tests/test_study_tools.py` and `tests/test_study_workers.py` in `offline-tests`.

Optional checks (full workflow studies, seed verification, external-tool cases with their own pinned
requirements) run with `--optional NAME` or `--optional all`. A check with a `requirements` file runs in its own
environment with the engine, the kit and that file. pip resolves an `os-optics-kit` requirement of that file from
PyPI before the kit under test replaces it, so a case that pins the kit version being prepared runs once that
version is published.

### Add a check

Add an object to `checks` in `alignment-checks.json`; checks run in list order.

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | required | Unique lower-case name (`[a-z0-9-]`); also the log file name |
| `argv` | required | Command starting with `{python}`; paths relative to the repository root |
| `description` | none | One line |
| `expected_exit` | `0` | Exit code that counts as success (an unmet target is `1`, a refusal `4`) |
| `expected_status` | none | String or list; stdout must be one JSON document whose `status_field` has one of these values |
| `status_field` | `"status"` | Key read for `expected_status` |
| `json_error` | `false` | Success requires empty stdout and a JSON `error` object on stderr |
| `needs_catalog` | `false` | Prepare the catalog snapshot first; skipped when that fails |
| `needs` | `[]` | Earlier checks that must pass first |
| `requirements` | none | Requirements file for a separate environment |
| `requires_python` | none | Minimum Python, e.g. `"3.12"`; skipped with that reason on an older interpreter |
| `optional` | `false` | Run only when selected with `--optional` |
| `timeout` | `180` | Seconds |
| `env` | `{}` | Extra environment variables |

Placeholders: `{python}`, `{runs}` (`OUTPUT/runs`) and `{out}` (`OUTPUT`). Step names of the runner itself
(`install-engine`, `install-kit`, `catalog-sync`, ...) are reserved. `tests/test_alignment_check.py` validates the
list.

## Read the result

The command prints a compact JSON status and the report path; exit `0` means every executed check passed.

| Evidence | Contents |
| --- | --- |
| `report.json` | Requested, resolved and installed engine versions, engine and kit sources with SHA-256, Python, catalog source, check selection, and every check with category, status, command, exit codes, error and log paths |
| `environment.json` | Installed versions and locations, Python and platform |
| `logs/` | stdout and stderr of every installation and command |
| `runs/` | Outputs of the checks |

`python scripts/report_alignment.py run-alignment/report.json` renders the Markdown summary, including a command
that reproduces the run. Failures carry a category:

- `package_api`: installation, import, changed APIs or outputs, failed tests, unexpected outcomes.
- `catalog_network`: the catalog service could not deliver the release (`CATALOG_SERVICE_UNREACHABLE`,
  `CATALOG_RELEASE_NOT_FOUND`, transport errors, ...). This is not an engine regression.
- `catalog_data`: the release cannot be used or is not the expected one (`CATALOG_INTEGRITY_FAILED`, a different
  SHA-256 or active release, product or model codes such as `EXAMPLE_UNAVAILABLE`). A refused query
  (`CATALOG_QUERY_INVALID`) or an unsupported model kind is `package_api`.
- `setup`: the baseline, the check list, version discovery or environment creation failed.

A check that could not run is `SKIPPED` with the category of the check that blocked it and `blocked_by`.

## In CI

The job "Plan checks" (`scripts/ci_plan.py`) of `.github/workflows/ci.yml` selects, from the files a pull request or
the push that merges it into `main` changes, the jobs, Engine test files and cases below; "CI result" accepts the
run only when every selected job succeeded ([What CI runs today](../CONTRIBUTING.md#what-ci-runs-today)). Which
results a change needs is in [Choose the checks](../CONTRIBUTING.md#choose-the-checks). `ci.yml` runs only for pull
requests and for the push that merges one into `main`; nothing runs on a schedule, by manual dispatch or for a merge
queue. The cost the jobs are designed for is in [CI policy and budget](ci-policy.md).

- **Development mains** (job `development-mains` of `.github/workflows/ci.yml`, check "Development mains (Kit,
  Engine and Lens built from source)") runs when the change reaches the lens starting-point workflow: the workflow
  pages, `scripts/lens_workflow_smoke.py`, `scripts/mains_provenance.py`, `tests/test_lens_workflow.py` and the Kit
  modules that the `field-points` and `edit` commands import (or a change that selects every job). It checks out the Kit tree under test (on a pull request GitHub's merge commit of the pull request into `main`; on a
  push the `main` commit), `JunLin615/os-optics` `main` and `JunLin615/os-optics-lens` `main`, builds each as a wheel
  (`python -m build --wheel`) and installs the three wheel files together into one new environment; only third-party
  dependencies come from the package index. It never reads the engine gate or `baseline.json`'s engine selection,
  never installs an OpenSci package from PyPI and uses no tag or release. `scripts/mains_provenance.py` then records
  the three commit SHAs (and, for a merge commit, its base and pull-request-head parents) with each wheel's file name,
  version and SHA-256 in the job summary and `run-mains/sources.json`, and fails unless each of the three
  distributions in the environment was installed from that very wheel (PEP 610 `direct_url.json`: the `file://` URL
  and the SHA-256). The environment then runs `scripts/lens_workflow_smoke.py`, the complete worked example of
  `workflows/lens-starting-point.md` (20 commands of `os-optics-lens`, `os-optics` and `os-optics-kit`), with an
  empty catalog store, `OPENSCI_CATALOG_CHECK_INTERVAL=0` and a catalog service URL nothing listens on
  (`http://127.0.0.1:9`), and fails when the store is no longer empty afterwards, so the example can neither use nor
  fetch the online catalog. The smoke fails, naming the fact, when a command fails or a fact tied to a fixed record
  revision moves: the chosen record is no longer listed, or its native Project SHA-256, its paraxial EFL, its focus
  target (no longer `MET`) or the reference record's revision or publication changed. Facts that depend on the
  collection, such as the snapshot, search totals and a record's rank, are only reported as drift. Then
  `tests/test_lens_workflow.py` runs in the same environment with `OS_OPTICS_KIT_REQUIRE_LENS=1`. The artifact
  `development-mains` keeps `run-mains/` (`sources.json`, `lens-workflow.json`, `lens-workflow/` with every
  command's output and `transcript.jsonl`, the test report), also when a step fails. No other job installs Lens.
- **Engine jobs** of `ci.yml` check ordinary Kit pull requests and pushes to `main` against a wheel built from
  Engine `main`, also when a compatible Engine is already on PyPI. A change to the verified Engine or catalog baseline
  selects the published Engine and its release-tag fixtures instead. "Engine candidate gate" reads `baseline.json`;
  "Engine under test" checks out Engine once (`main`, or the release tag), records the commit and, for `main`, builds
  one wheel, shared with every Engine job as the artifact `engine-wheel` with its SHA-256. Each job below except
  "Kit distributions" installs that wheel (or the published version, from PyPI) into a new environment with the
  alignment runner and fails unless `scripts/engine_gate.py installed` finds exactly the selected version and
  SHA-256; the step "Installed engine" writes both to the job summary. "Kit distributions" compares the same
  version and SHA-256 with pip's install report (`scripts/check_prescription_dist.py`). A selection without a SHA-256 fails rather
  than comparing the version alone (`ENGINE_SHA256_MISSING`): the gate refuses a published release the index lists
  without one, and the check fails on an empty digest.
  - "Engine tests (group N)": the runner's check `offline-tests` (the test suite with an empty catalog store,
    catalog tests skip themselves) on one group of test files (`--ignore`, and `--deselect` for a class another
    group runs), with one pytest worker per core. `TEST_GROUPS` in `scripts/ci_plan.py` assigns files, or single
    classes of a long file, to groups by measured duration; the last group holds every other file, so each test runs in
    exactly one group and a new file needs no entry. The tests in `SERIAL_TESTS`, which load every core or hold processes
    to short limits, run alone afterwards. A change runs the groups holding the test files it reaches (for a Kit module:
    the files that import it, run a command that imports it or load a script that does; on a pull request within two
    imports), with only those files, and only files with tests that need the Engine (the others pass completely in the
    unit job).
  - "Engine tests on Windows (design tree)": the same runner check `offline-tests` on `windows-latest` with the
    selected Engine, for the selected `tests/test_tree_*.py` files (the design-tree store, its crash recovery and the
    8-process x 300-commit stress), so the store's locking, no-clobber publication and atomic replacement are tested
    on Windows as well as in the Linux groups.
  - "Engine tools and pinned catalog": every other default check of the runner with the pinned catalog
    (`--skip offline-tests,cases-verify`), such as the catalog-dependent tests, the tool workflows and the installed
    command, with the report in the artifact `engine-checks`.
  - "Verify cases": the runner's environment and catalog store (`--setup-only`), then the selected cases in one step,
    `os-optics-kit cases verify ... --jobs 4`. The step writes `cases-verify.json` and one summary line (cases and
    MATCH/MISMATCH/ERROR counts, or why nothing was verified); any case that is not MATCH fails the job. The step
    fails on a non-zero `cases verify` exit code and also when the exit code is 0 but `cases-verify.json` is missing
    or its status is not MATCH.
  - "Browser, viewer and presentation": the render, local viewer and presentation tests (`tests/test_render_browser.py`,
    `tests/test_viewer_browser.py`, `tests/test_present*.py`; no test group runs them) with Chrome, the MP4 encoder
    and the CJK font required rather than skipped (`OS_OPTICS_KIT_REQUIRE_VIEWER_BROWSER=1`,
    `OS_OPTICS_KIT_REQUIRE_PRESENTATION=1`). `browser_shards` in `scripts/ci_plan.py` packs the selected tests into jobs
    by measured duration, one test at a time in each. A job keeps its test report, and the pages, screenshots and logs
    when it fails. A change to the presentation code, to the demo itself (its script, its step, its font) or to what it
    runs (the case, the `edit`, `sweep` and `present` modules) and a release preparation also build the presentation
    demo from the beam-expander case (`scripts/presentation_demo.py`, artifact `presentation-demo`).
  - "Kit distributions with the selected Engine": installs the built Kit wheel and source archive (from "Build and
    install the package") in separate empty environments and traces a real `.zmx`, `.len` and `.seq` through the
    installed commands. For each archive, pip installs the Engine through the Kit's dependency metadata, held to the
    selected Engine by a constraint: the shared wheel, or for a published release exactly `os-optics==VERSION`, so a
    newer release of the Kit's range on PyPI is not installed. The job fails unless pip's install report has the
    selected version and SHA-256 (`--engine-version`, `--engine-sha256`). Run without these options, the script
    tests what pip takes from the Kit's range.
  - Case selection (`scripts/changed_cases.py`, for pull requests and pushes alike): the case
    directories the diff touches outside their Markdown pages, which `cases verify` does not read (a deleted case is
    not verified), or every case when it changes a file that
    `cases verify` or the selection depends on: `engine.verified_version` or `catalog` in `baseline.json`,
    `pyproject.toml`, `alignment-checks.json`,
    `.github/workflows/ci.yml`, `scripts/ci_plan.py`, `scripts/changed_cases.py`, `scripts/verified_tree.py`,
    `scripts/check_alignment.py`, `scripts/engine_gate.py` and `scripts/requirements-alignment.txt` (they select the
    engine and build the step's environment and catalog store), and `__init__.py`, `__main__.py`, `_version.py`,
    `cli.py` (the command's entry point and exit code), `cases.py`, `case_taxonomy.py`, `_engine.py`,
    `_frontmatter.py`, `_resources.py`, `result_summary.py`, `_filelock.py`, `_tempdir.py`, `_mplconfig.py`, and
    `modulator_place.py`, `modulator.py`, `workflow_common.py` (they regenerate the modulator pattern files a case
    binds) under `tools/os_optics_kit/`. A push whose base commit is unknown, or whose diff cannot be listed,
    verifies every case.
  - Once per tree (`scripts/verified_tree.py`), only when the Engine is the published release (a change to the Engine
    baseline and the push that merges it), not for a wheel built from Engine `main`: a run that verified every case
    with every case MATCH uploads the artifact `cases-verified-TREE` (TREE is `git rev-parse HEAD^{tree}` of the
    checked-out commit; for a pull request that is the merge commit, the tree `main` gets when the up-to-date pull
    request merges). Before verifying every case, a push to `main` looks for that artifact with
    the job's read-only token (`actions: read`) and skips verification, naming the verifying run in its summary, only
    when the artifact is not expired, comes from a run of this repository (not a fork), and its record names the same
    tree, every case MATCH, and the engine under test and catalog SHA-256 of `baseline.json`. Anything else, an API or
    download error included, means the cases are verified.
- **Local checks beyond CI**: no workflow runs on a schedule. Another operating system, another Python version of
  `baseline.json` (the runner uses the interpreter that runs it), a newer engine release on PyPI as a candidate
  (`--engine latest` or `--engine VERSION`; `python scripts/engine_release.py --candidate latest` tells whether one is
  newer than the verified engine) and the optional checks (`--optional NAME|all`) are runs of
  `python scripts/check_alignment.py` on a maintainer's machine when a change needs them
  ([Run the checks](#run-the-checks)). `python scripts/report_alignment.py REPORT...` renders their reports.

- **Release** (`.github/workflows/release.yml`, only for a published GitHub release):
  refuses a tag whose commit is not on `main`, runs `check_repo.py` (including the changelog section of the
  version), fails when `engine.verified_version` is not on PyPI (`python scripts/engine_release.py
  --require-published`), then builds and checks the wheel and the source archive before publishing them.

No workflow writes issues. A maintainer may run `python scripts/report_alignment.py --publish REPORT...` locally
(with `GH_TOKEN` or `GITHUB_TOKEN` and `--repository OWNER/NAME`) to open one issue per new observation: a new
unverified engine release or a new failure pattern. Identical observations (same version, status and failed checks)
share one issue, open or closed, so a repeated run opens none.

## Update after a new engine or catalog release

1. Run the runner against the new release (`--engine VERSION`, or `--catalog-release VERSION --catalog-sha256
   DIGEST` for a new catalog). Resolve `package_api` and `catalog_data` failures; a `SKIPPED` check has not passed.
2. Re-verify every case on the new baseline. A case whose outcome changes gets a new `expected.json`, its
   `CASE.md` `engine`/`catalog` fields and, if they changed, new images.
3. In one reviewed pull request, update `baseline.json` (and the `pyproject.toml` range for a new engine minor),
   the cases, the indexes (`os-optics-kit cases index --write`) and every file `check_repo.py` reports. Guides are
   not re-stamped with the new version.
4. Release the kit with a new version once the pull request is merged.

A new engine minor moves the supported range; the next section is that procedure in full.

## Move the kit to a new engine minor

A Kit release supports one Engine minor. Feature PRs can merge into both repositories throughout development. When Kit needs new Engine functionality, merge the Engine change first and let Kit CI build the current Engine `main`. Keep `engine.verified_version` at the last verified public release until release preparation.

### Files that move together

| Group | Files | Kept equal by |
| --- | --- | --- |
| Engine requirement | `pyproject.toml` (the `os-optics` dependency), `tools/os_optics_kit/_engine.py` (`ENGINE_REQUIREMENT`), `baseline.json` (`engine.requirement`, `engine.verified_version`) | `check_repo.py` (`baseline`) |
| Kit version | `tools/os_optics_kit/_version.py`, `baseline.json` `kit_version`, a new `CHANGELOG.md` section, `cases.json` and `skills.json` (`cases index --write`, `skills index --write`) | `check_repo.py` (`baseline`, `changelog`), `cases index --check`, `skills index --check` |
| Skill references | the `requires:` line of every reference page under `skills/optical-design/` that needs the engine, the `compatibility:` line of `SKILL.md`, and `skills.json` (`skills index --write`) | `skills index --check`, `check_repo.py` (`ranges`) |
| Ranges a program reads | recovery messages and docstrings under `tools/`, the engine line of the case requirement files | `check_repo.py` (`ranges`) |
| Exact pins | case READMEs and case requirement files that pin `os-optics==` or `os-optics-kit==` | `check_repo.py` (`pins`) |
| Cases | each case's `CASE.md` (`engine`, the baseline sentence), `expected.json`, the verified-with lines of its READMEs, recorded data that names the engine build, images whose outcome changed | `cases verify --all` |
| Tests | tests that state the requirement or skip with it | the test suite |

Guides are not in this list. `README.md`, `README.zh-CN.md`, `AGENT_GUIDE.md`, `CONTRIBUTING.md`, the guides under
`docs/` and the bodies of the skill pages have no release step: no check compares a range or version in them with
`baseline.json`, and the README points at the package metadata instead of copying the supported range. A version
they name as an example, a provenance or a feature's first engine ("the numbers below come from os-optics 0.14.0",
"os-optics 0.15 or newer, the first engine with the `MODULATOR` model") stays as written. A version or range that no
longer holds, such as a copied supported range after the range moved, is corrected, pointed at the package metadata
or deleted in an ordinary pull request, not as a release step.

A new engine minor can change every engine input hash: runs made with the previous minor then read as not current,
and the changelog section says so ("run the Project again").

### Verify against a local engine wheel

Before the engine release is on PyPI, verify the branch against the engine's wheel:

```bash
python scripts/check_alignment.py --engine-wheel os_optics-X.Y.Z-py3-none-any.whl \
  --catalog-file RELEASE.json --out run-local
python scripts/check_alignment.py --engine-wheel os_optics-X.Y.Z-py3-none-any.whl \
  --catalog-file RELEASE.json --only cases-verify --out run-local-cases
```

The report records `engine_source.mode = local-wheel` and `publication_verified = false`: evidence that the kit
works with that build, not with the published release. Re-verify every case on it and commit the outcomes that
changed with the pull request.

### Merge features and publish a release

1. Merge reviewed features into the two `main` branches as their CI passes. If a new Engine minor is needed, set the Kit dependency range and `candidate_version` in the development PR. Multiple features can accumulate for one release.
2. At the release window, select the Engine and Kit commits to ship. Publish Engine first if the Kit needs a new Engine release. A Kit-only release can use an existing compatible Engine.
3. In a release-preparation PR, set `engine.verified_version` to the published version, clear `candidate_version`, stamp the unreleased version-history entries, and update the verified case records and indexes. When this PR moves `engine.verified_version` or the `catalog` in `baseline.json`, its CI tests the Kit against that published Engine: it resolves the public Engine wheel, checks its identity and runs all cases. Otherwise its CI tests Engine `main`, as for any PR. CI also installs the Kit wheel and source archive in clean environments. Merge the baseline update after these checks pass.
4. Tag the selected Kit release commit on `main` and publish its GitHub Release. That starts the release workflow, which runs its built-in checks (**Release** under [In CI](#in-ci)) and publishes; confirm that the run succeeded. The release repeats no integration testing. Ordinary merges leave the public packages at their previous versions. Guides already describe the released source, so a release needs no wording-only follow-up pull request.

### Study evaluation

The study executor evaluates every sample through a replaceable evaluator; today's evaluator runs each sample as
one complete engine run. The kit's study evaluator adopts the engine's session-based evaluation (one evaluation
session per worker that keeps the loaded catalog and compiled elements between samples, and can evaluate only the
selected targets and what they read) in the kit release that moves the supported range to the engine minor that
offers it. The kit uses an engine interface only in a release whose required engine range offers it.
