---
name: node
description: The design tree of a requirement - record a Project with its run's metrics and evidence as a node of a solution, mark milestones and the delivery, read the requirement's state in one document, verify, reproduce, compare and check out nodes.
version: 0.3.0
command: os-optics-kit node
requires: os-optics>=0.17,<0.18
kind: tool
---

# node

## When to use

- The state of a requirement in one call: `node status`.
- Record a design with the metrics of its run: `node commit P.json --run RUN -m MSG`.
- Solutions, milestones: `tools/node/solutions.md`. Checks: `tools/node/check.md`. Run nodes:
  `tools/node/runs.md`.
- Compare or go back: `node diff A B`, `node checkout REF --out P.json`.

## When not to use

- What to do in which order: `workflows/design-tree.md`.
- Comparing two runs without recording them: `tools/compare.md`. Samples of a study: `tools/study.md`.

## Inputs

- `commit P.json [--branch S] [--parent REF|none]... [-m MSG] [--run RUN | --metrics M.json]
  [--artifact ROLE=FILE]... [--expect-head ID] [--no-mark] [--mark delivery]`. S is the solution (`--solution`
  is the same option); default: the current one; a new tree's first is `s1`. Parent: the solution's newest
  node. The run must be current for P. M.json: `{"project_hash", "metrics": [{id, value, unit, bounds}]}`. A
  FILE modulator pattern is read beside P and archived.
- REF: a solution (its newest node), a node id or 6+ hex of it, `HEAD`; `~N`: N parents back. Not a label.
- `log [REF] [--all] [--graph]`, `show REF [--project]`, `diff A B [--metrics-only]`,
  `checkout REF --out P.json [--overwrite]`, `ref BRANCH NODE [--expect OLD|none]`, `gc [--dry-run] [--grace 1h]`,
  `layout docked|floating|minimized [--reason TEXT]`, `schema tree|node|event|artifact`.
- All take `--workspace DIR` and `--requirement ID|none`. The tree used: the requirement the host bound the
  conversation to; else `--requirement`; else the workspace's current one (`tools/requirement.md`); else the
  workspace-wide tree of an earlier kit when it holds nodes (`none` names it). With none of these, the first
  `commit` starts a requirement (`requirement_created`).

## Outputs

- One JSON document on stdout, exit 0. Refused: `{"error":{"code","message"}}` on stderr, exit 4, nothing
  written; every code's next step: `workflows/design-tree/refusals.md`.
- commit: `node_id`, `label` (`s1·3`: third node of `s1`), `solution`, `requirement`, `created`, `parents`,
  `changes`, `metrics`, `milestone`, `marks`. The same commit again returns the same node (`created` false).
  `adopted`: it took over the node a finished run had recorded. `renamed_from`: another writer took the new
  solution's name; yours is `solution`.
- diff: Project changes with values; metrics `comparable` only within one Engine build and catalog.
  checkout: verifies the node, writes P.json and its resources, makes its solution current.
- Files: `.os-optics/designs/<id>/`; never edit them.

## Minimal example

```sh
os-optics project run P.json --out-dir run
os-optics-kit node commit P.json -m "baseline" --run run
os-optics-kit node commit Q.json --branch cand-a --parent s1 -m "radius"
os-optics-kit node diff s1 cand-a --metrics-only
os-optics-kit node status
```

## Limits

- Keep the workspace on a local disk.
- A node keeps its run's metrics and is not re-evaluated (`reproduce` recomputes). Ids pin Engine and catalog.
- Guide: `docs/en/design-tree.md`; schemas: `docs/design-tree/`.

## Version

0.3.0: requirements, solutions, marks, `status`, `verify`, `reproduce`. 0.2.0: `layout`. 0.1.0: first version.
