# node: verify and reproduce

Two checks of the record. Neither changes the tree (`verify --repair` does).

## Verify: is the record intact?

```sh
os-optics-kit node verify
os-optics-kit node verify asphere~1 --no-engine
os-optics-kit node verify --solution asphere
```

- No argument: every node, solution and mark of the requirement. `REF`: one node. `--solution NAME`: one
  solution. `--no-engine`: hashes only, faster. `--all-nodes`: list every node, not only damaged ones.
- It checks every Project and archived file against its hash, the metrics against their evidence, that every
  parent is stored, that every solution starts from a stored node, and that every mark names a stored node.
- Intact: `{"ok":true,"scope":"tree","checked":12,"failed":0,"nodes":[],...}`, exit 0.
- `ok` false, exit 1: a finding, not a refused command. `nodes[]` lists damaged nodes (at most 50,
  `nodes_truncated`); `failures` counts them by code. `refs`, `solutions` and `marks` hold `problems[]`, each
  with a `code`; `notes[]` there (`HEAD_UNBORN`, `SOLUTION_FROM_MISMATCH`) are no damage:

| Code | It means | Do next |
| --- | --- | --- |
| `TREE_OBJECT_CORRUPT` with `kind` `ref` | a branch or HEAD file is damaged | once, `node verify --repair` (`tools/node/repair.md`) |
| `TREE_OBJECT_MISSING`, other `TREE_OBJECT_CORRUPT` | a stored file is gone or changed | do not build on that node; continue from an intact one; tell the user |
| `HEAD_DANGLING`, `HEAD_MISSING` | the tree points at a solution with no node, or has no HEAD | nothing: the next commit repairs it |
| `SOLUTION_BRANCH_MISSING` | a solution's nodes are stored, its branch file is lost | once, the `node ref` its `message` names |
| `SOLUTION_FROM_MISSING` | the node a solution started from is gone | its own nodes still read; say so |
| `SOLUTION_RECORD_INVALID` | a solution's record cannot be read | report it; the solution still reads from its commits |
| `MARK_NODE_MISSING`, `MARK_SOLUTION_MISSING` | a mark names a node or solution that is gone | report it |

Verify when you take over a requirement somebody else worked on, and before delivery.

## Reproduce: does the design still give these numbers?

```sh
os-optics-kit node reproduce asphere
os-optics-kit node reproduce 3f9a2c --keep check-3f9a2c
```

It checks the node out to a private folder, runs the Engine on it and compares each recorded metric with the
new run's. `--keep DIR` (new or empty) keeps `DIR/project.json` and `DIR/run`. Read `status` in the answer:

| `status` | Exit | It means | Do next |
| --- | --- | --- | --- |
| `REPRODUCED` | 0 | the new run gives the recorded values | cite the node |
| `DIFFERENT` | 1 | `different` metrics differ, or the Engine did not finish this time | do not cite the recorded values; report `recorded` and `got`; find the cause with `--keep DIR` |
| `NOT_COMPARABLE` | 0 | nothing to compare: `reason` says why (no metrics, as for a study's node; another Engine build or catalog; files gone) | not a failure. Do what `reason` says once; do not repeat `reproduce` |

- `items[]`, differing ones first: `id`, `recorded`, `got`, `difference`, `relative_difference`, `rule`, `same`.
- A value the Engine states as `EXACT` must be equal; any other is compared within `tolerance` (in the answer).
- It needs a folder it may write (the private one, or `--keep DIR`); where this process may not write, it
  refuses with `WRITE_DENIED` (`workflows/design-tree/refusals.md`).
- A reviewer reproduces the nodes a report cites; do it yourself for the node you deliver.
