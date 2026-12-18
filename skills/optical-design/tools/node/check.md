# node: verify and reproduce

Two checks of the record. Neither changes the tree.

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
- `ok` false, exit 1: a finding, not a refused command. `nodes[]` lists each damaged node; `refs`,
  `solutions` and `marks` hold `problems[]`, each with a `code`:

| Code | It means | Do next |
| --- | --- | --- |
| `TREE_OBJECT_MISSING`, `TREE_OBJECT_CORRUPT` | a stored file is gone or changed | do not build on that node; continue from an intact one; tell the user |
| `HEAD_DANGLING` | the tree points at a solution with no node | nothing: the next commit repairs it |
| `SOLUTION_FROM_MISSING` | the node a solution started from is gone | its own nodes still read; say so |
| `SOLUTION_RECORD_INVALID` | a solution's record cannot be read | report it; the solution still reads from its commits |
| `MARK_NODE_MISSING`, `MARK_SOLUTION_MISSING` | a mark names a node or solution that is gone | report it |

Verify when you take over a requirement somebody else worked on, and before delivery.

## Reproduce: does the design still give these numbers?

`os-optics-kit node reproduce REF` checks the node out to a private folder, runs the Engine on it and compares
the target metrics with the recorded ones. `--keep DIR` keeps that folder (the Project and the new run) for you
to read. It answers one of:

| Answer | It means | Do next |
| --- | --- | --- |
| `REPRODUCED` | the new run gives the recorded values | cite the node |
| `DIFFERENT` | a metric differs; the answer lists the items | do not cite the recorded values; report both and find the cause (`--keep DIR`) |
| `NOT_COMPARABLE` | the node has no metrics, or another Engine build recorded it | not a failure: say it could not be compared; for current numbers, check the node out, run it and commit |

Values the Engine states as exact are compared exactly within one Engine build; otherwise a relative tolerance
is used, and the answer states it. A reviewer reproduces the nodes a report cites; do it yourself for the node
you deliver.
