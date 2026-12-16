---
name: design-tree
description: Record a design session in the workspace design tree: when to commit a node, artifacts before the commit, citing node ids, branching candidates, rollback with checkout, optimize --commit-best, and layout hints during long studies.
version: 0.1.0
command: os-optics-kit node
requires: os-optics>=0.17,<0.18
kind: workflow
---

# design-tree

## When to use

- Any multi-step design: the user gets a history of milestones with metrics and evidence, not one final file.
- Trying alternatives side by side, or going back to an earlier design.

## When not to use

- Each sample of a sweep or study: the study folder is its record (`tools/study.md`).
- Command details and refusals: `tools/node.md`.

## Inputs

**Commit a milestone**, not every edit: the baseline, each accepted design change, each optimization or tolerance
result, the delivered design. Order: write the Project, run it (`os-optics project run P.json --out-dir RUN`), write
any figures or reports, then `node commit P.json --run RUN --artifact ROLE=FILE -m "what changed and why"`. The
run must be current for the Project (`METRICS_STALE` otherwise). In `-m`, mark a threshold, ranking or shortlist you
chose as `assumed`, apart from the user's requirements. A Project target you add only to steer a search (an
optimize or sweep source) gets an id starting `assumed_` and stays out of the delivered Project, so it never
reads later as a user target.

**Cite** the returned `node_id` (12 hex characters are enough) next to every metric you quote, and in the final
report.

**Branch** for alternatives: `node commit Q.json --branch cand-a --parent main`. Compare with
`node diff main cand-a --metrics-only`. **Roll back** with `node checkout REF --out P.json`, edit, run, commit.

**Optimize** straight into the tree: `os-optics-kit optimize SPEC.json --out DIR --commit-best --branch opt`
reruns the best Project and commits it with its result archived.

**Long runs.** Before a study or optimization that takes minutes, `node layout floating --reason "..."` hints that
a workbench can float the conversation over the viewer; `node layout docked` when it is done. The hint changes no
design data and may be ignored.

## Outputs

- `.os-optics/` in the workspace; `node log --all --graph` shows the history; `events.jsonl` journals commits, ref
  moves and layout hints with a gap-free `seq`.

## Minimal example

```sh
os-optics project run P.json --out-dir run > run.json
os-optics-kit node commit P.json --branch main -m "baseline" --run run
os-optics-kit node layout floating --reason "optimizing L2 spacing"
os-optics-kit optimize studies/opt.json --out opt --commit-best --branch opt -m "L2 spacing"
os-optics-kit node layout docked
os-optics-kit node diff main opt --metrics-only
```

## Limits

- A node is not re-evaluated: metrics come from its run, pinned to the engine build and catalog.
- Keep the workspace on a local disk; `node gc` removes only unreachable data.

## Version

0.1.0: first version.
