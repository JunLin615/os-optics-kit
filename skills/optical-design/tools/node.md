---
name: node
description: Record design milestones in the workspace design tree (.os-optics/): commit a Project with run metrics and evidence on a branch, list, show, diff and check out nodes from any process; compare-and-swap refs, gc, JSON Schemas.
version: 0.2.0
command: os-optics-kit node
requires: os-optics>=0.16,<0.17
kind: tool
---

# node

## When to use

- Keep a baseline and candidate designs with their metrics: `node commit P.json --branch B --run RUN`.
- Compare candidates or check one out later, in a new process: `node diff A B`, `node checkout REF --out P.json`.

## When not to use

- Comparing two runs without recording them: `tools/compare.md`. Editing: `tools/edit.md`.
- Parameter studies: `tools/study.md`; each sample is not a node.

## Inputs

- `commit P.json [--branch B] [--parent REF|none]... [-m MSG] [--run RUN | --metrics M.json]
  [--artifact ROLE=FILE]... [--expect-head ID]`: parent defaults to the branch head; the run must be current for
  P (`METRICS_STALE`); M.json: `{"project_hash", "metrics": [{id, value, unit, bounds, value_kind}]}`.
- A FILE modulator pattern is read beside P and archived (`RESOURCE_MISSING`, `RESOURCE_UNSUPPORTED`).
- REF: `HEAD`, branch, node ID or 6+ hex prefix, `~N` (first parents). Branches: lowercase `[a-z0-9._-]`.
- `log [REF] [--all] [--graph]`, `show REF [--project]`, `diff A B [--metrics-only]`,
  `checkout REF --out P.json [--overwrite]`, `ref BRANCH NODE [--expect OLD|none]`, `gc [--dry-run] [--grace 1h]`,
  `layout docked|floating|minimized [--reason TEXT]` (a `ui.layout` hint for a workbench; no ref changes),
  `schema tree|node|event|artifact`; all take `--workspace DIR` (default: nearest `.os-optics/` upward).

## Outputs

- `.os-optics/`: immutable `objects/`, `nodes/`, `artifacts/`; `refs/heads/B`, `refs/HEAD`; `events.jsonl`
  (`seq` gap-free; rotated at 8 MiB; types `commit`, `ref`, `head`,
  `gc`, `ui.layout`). The ref write makes a commit visible.
- commit: `node_id`, `created`, `ref_updated`, `old`, `parents`, `changes`, `metrics`, `seq`; the same commit again
  returns the same `node_id`. Node: parents, Project hash, `edit.changes` (RFC 6901 pointers), metrics with
  provenance (evidence: archived run files), Engine and catalog pins, artifacts, resources.
- diff: Project changes with values; metrics `comparable` only for the same Engine build and catalog, `delta` for
  EXACT pairs. checkout: verifies object and evidence, writes P.json and its resources beside it, moves `HEAD`.
- Exit 0; 4 refused (`{"error"}` on stderr): `REF_CHANGED`, `TREE_OBJECT_CORRUPT`, `TREE_OBJECT_MISSING`,
  `TREE_LOCK_BUSY`, `TREE_LOCK_UNAVAILABLE`, `OUTPUT_EXISTS`, ...

## Minimal example

```sh
os-optics project run P.json --out-dir run
os-optics-kit node commit P.json --branch main -m "baseline" --run run
os-optics project run Q.json --out-dir run-q
os-optics-kit node commit Q.json --branch cand-a --parent main -m "radius" --run run-q
os-optics-kit node diff main cand-a --metrics-only
os-optics-kit node checkout cand-a --out picked/project.json
```

## Limits

- Keep the workspace on a local disk: a share without byte locks is refused (`TREE_LOCK_UNAVAILABLE`).
- Metrics come from a run or a file; a node is not re-evaluated. Node IDs pin the Engine build and catalog.
- Guide: `docs/en/design-tree.md`; schemas and fixture: `docs/design-tree/` in the kit repository.

## Version

0.2.0: `layout` journals `ui.layout` hints. Workflow: `workflows/design-tree.md`.
0.1.0: first version.
