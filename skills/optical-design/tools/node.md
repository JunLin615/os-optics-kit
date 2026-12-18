---
name: node
description: Record designs as nodes of a requirement's design tree - commit a Project with run metrics and evidence on a solution, mark milestones, read the requirement's state in one document, verify, diff and check out nodes.
version: 0.3.0
command: os-optics-kit node
requires: os-optics>=0.17,<0.18
kind: tool
---

# node

## When to use

- Keep a baseline and candidate designs with their metrics: `node commit P.json --branch S --run RUN`.
- The state of the requirement (solutions, milestones, metrics) in one call: `node status`.
- Compare or check out later: `node diff A B`, `node checkout REF --out P.json`.

## When not to use

- Comparing two runs without recording them: `tools/compare.md`.
- Parameter studies: `tools/study.md`; each sample is not a node.

## Inputs

- `commit P.json [--branch S] [--parent REF|none]... [-m MSG] [--run RUN | --metrics M.json]
  [--artifact ROLE=FILE]... [--expect-head ID] [--no-mark] [--mark delivery]`: S is the solution (default: the
  bound or current one, else `HEAD`'s; a tree's first is `s1`); parent: its newest node; the run must be current
  for P (`METRICS_STALE`); M.json: `{"project_hash", "metrics": [{id, value, unit, bounds}]}`.
- A FILE modulator pattern is read beside P and archived (`RESOURCE_MISSING`, `RESOURCE_UNSUPPORTED`).
- REF: `HEAD`, solution, node ID or 6+ hex prefix, `~N`. Names: lowercase `[a-z0-9._-]`.
- Solutions, marks, `status`, `verify`: `tools/node/solutions.md`.
- `log [REF] [--all] [--graph]`, `show REF [--project]`, `diff A B [--metrics-only]`,
  `checkout REF --out P.json [--overwrite]`, `ref BRANCH NODE [--expect OLD|none]`, `gc [--dry-run] [--grace 1h]`,
  `layout docked|floating|minimized [--reason TEXT]`, `schema tree|node|event|artifact`.
- All take `--workspace DIR`, `--requirement ID|none`. Tree used: the host's binding, else `--requirement`, else
  the current requirement (`tools/requirement.md`), else the old workspace-wide `.os-optics/` tree when it holds
  nodes; with none, the first `commit` starts a requirement (`requirement_created`).

## Outputs

- `.os-optics/designs/<id>/`: immutable `objects/`, `nodes/`, `artifacts/`, `solutions/`; `refs/heads/S`,
  `refs/HEAD`; `events.jsonl` (`seq` gap-free); `marks.jsonl`.
- commit: `node_id`, `label` (`S·n`), `solution`, `requirement`, `created`, `ref_updated`, `parents`, `changes`,
  `metrics`, `milestone`, `marks`, `seq`; the same commit again returns the same `node_id`. A new solution whose
  name another writer took gets `NAME-2` (`renamed_from`). The node is a milestone unless `--no-mark`.
- diff: Project changes with values; metrics `comparable` only for one Engine build and catalog. checkout:
  verifies object and evidence, writes P.json and its resources, moves `HEAD`.
- Exit 0; 4 refused (`{"error"}` on stderr): `REF_CHANGED`, `TREE_NOT_FOUND`, `TREE_OBJECT_CORRUPT`, ...

## Minimal example

```sh
os-optics project run P.json --out-dir run
os-optics-kit node commit P.json -m "baseline" --run run
os-optics-kit node commit Q.json --branch cand-a --parent s1 -m "radius"
os-optics-kit node diff s1 cand-a --metrics-only
os-optics-kit node status
```

## Limits

- Keep the workspace on a local disk: a share without byte locks is refused (`TREE_LOCK_UNAVAILABLE`).
- Metrics come from a run or a file; a node is not re-evaluated. Node IDs pin the Engine build and catalog.
- Guide: `docs/en/design-tree.md`; schemas: `docs/design-tree/`.

## Version

0.3.0: requirements, solutions, marks, `status`, `verify`. Workflow: `workflows/design-tree.md`.
0.2.0: `layout`. 0.1.0: first version.
