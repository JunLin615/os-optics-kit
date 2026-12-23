# CI policy and budget

What the checks of this repository may cost, what a new check has to state, and when to look at the numbers again.
Which checks a change needs is in [Choose the checks](../CONTRIBUTING.md#choose-the-checks); what each job does is in
[Engine alignment](engine-alignment.md#in-ci). `scripts/ci_plan.py` holds the selection.

## Budget

| Pull request | First feedback to last required check | Runner minutes per revision |
| --- | --- | --- |
| Ordinary | median within 5 minutes, 90 % within 10 minutes | median at most 20, aim for 15 |
| Documentation only | 2 minutes | the planner, "CI result" and the two CodeQL checks |

These are goals for the design of the checks. They are never a timeout, a condition for merging or a reason to drop
coverage a change needs. Where a goal and a check that catches real errors conflict, keep the check and record the
exception below.

## Exceptions

| Change | Why it costs more |
| --- | --- |
| The Viewer's pages (`viewer/`, `live/`) | Every viewer test in Chrome, in parallel jobs of about nine test minutes. Each regression of the pages so far was seen by one test in one state (a theme, a language, a frame size). |
| Figure and presentation code | The figure or presentation tests in Chrome; presentation code also builds the full-size demo once. |
| The design tree and shared study code | Most Engine test files, and the design-tree tests on Windows. |
| `ci.yml`, the planner, package dependencies, the verified Engine, a file no rule knows, a change that cannot be listed | Every job: the change can reach anything, or its reach is unknown. |
| The pull request that prepares a release (`_version.py`) | Every job, every state of the viewer tests and the demo. |

## Rules

- Select by what a change reaches. Prose runs nothing; an unknown file or an incomplete diff runs everything.
- "CI result", "Analyze (python)" and "Analyze (actions)" always report. A selected job that failed, was cancelled or
  did not run fails "CI result"; so does a failed plan.
- Remove repeated work before adding jobs. Every job pays about a minute and a half for its environment, so split only
  work that is longer than the wait it saves.
- The run after a merge does not repeat the pull request, whose tree is the one that lands. It runs the Engine tests at
  any distance from the change and a smoke of the pages.
- A pull request that adds a recurring job or a slow test states its runner minutes, what it catches that nothing else
  does, which changes run it and how often, and the cost it replaces.
- A pull request that narrows a check names where the check still runs and what triggers it (next section).
- Failures keep their evidence: the test reports always, the pages, screenshots and logs of a browser job when it fails.

## Where the broad checks run

| Check | Runs | By hand |
| --- | --- | --- |
| Engine tests more than two imports away from a changed module | after the merge | `python -m pytest FILES` |
| Every combination of frame size, theme, language and bench of the viewer tests | release preparation | `OS_OPTICS_KIT_VIEWER_SWEEP=full` with the viewer tests |
| The presentation demo: animations, 4K figures in Chinese and the bundle from real runs | a change to the code that draws them, to the demo itself (its script, its step in `ci.yml`, the CJK font action) or to what it runs (the `beam-expander` case, the `edit`, `sweep` and `present` modules), release preparation | `python scripts/presentation_demo.py OUT_DIR` |
| Every viewer, figure and presentation test | a change to their code, the verified Engine or the CI definition, release preparation | `python -m pytest tests/test_viewer_browser.py ...` |
| Design-tree tests on Windows | a change to the design tree, what it imports or those tests | on a Windows machine, `python -m pytest tests/test_tree_store.py ...` |

Run the broad check yourself when a change could break it and the selection leaves it out, and report the result in the
pull request. A local result adds to the required checks; it does not replace them.

## Measure

Use the records GitHub Actions keeps (`gh run list`, `gh api repos/OWNER/REPO/actions/runs/ID/jobs`), offline. No job
measures CI.

- Keep documentation, ordinary, exception, Engine-baseline and release changes apart.
- Feedback time: from the creation of the first workflow run of a revision to the completion of its last required check,
  queues included. Report the median and the nearest-rank 90th percentile of the revisions that passed at the first
  attempt, how many there were, and the share that needed another attempt.
- Runner minutes: the sum of the durations of all jobs of the revision, parallel ones included, over all workflows. They
  are not billed minutes.
- Per merged pull request, separately: all revisions and attempts with the run after the merge, the part spent on
  superseded or cancelled runs, and new failures on `main`.
- With few samples, give their number and keep the budget as provisional.

## Drift

Look at the numbers when a release is prepared, and when the 90th percentile of ordinary pull requests is over its goal
two weeks in a row. Look for the slowest steps, for work that is repeated, and for regressions that reached `main`. Then
tune the selection, or restore the check that would have caught the regression, and update the exceptions above.

The browser jobs are packed from measured seconds (`BROWSER_SECONDS` in `scripts/ci_plan.py`); update them from the
"browser-tests" reports when a job runs much longer than the others.
